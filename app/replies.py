"""Customer reply (ticket 11; spec story 34). Runs after the end state is final.

The cheap model writes the wording; it may NOT write any number. Everything with a digit (amount,
SGR number, invoice, product code, rule quote) is a {placeholder} that code fills from the database.
Checked by code: a digit outside a placeholder, an unknown placeholder, or a missing required one ->
one retry with the error -> code's own template. AI down -> the template. The customer always hears back.

Rejections (by code or by staff) are written by code's template only, no AI call: two AI failures (F5, F9)
were invented reasons in rejection replies. Every reply ends with one fixed sign-off added by code, and
control characters are removed before a reply is saved (F9; OWASP Top 10 for LLM Applications,
"Improper Output Handling").
"""
import re
import unicodedata

from app import ai, db

# Verbatim from docs/S1_ASSA_RETURNS_SOURCES.md (ASSA ABLOY NZ pages). Warranty quotes there are
# fragments, so warranty rejections use the reason code built ("outside the 36-month Yale warranty").
QUOTES = {
    "R1": "All PTO (Purchase to Order) and MTO (Made to Order) items are non-returnable.",
    "R2": "Products purchased from our Clearance Specials section are sold on a non-returnable basis and "
          "cannot be exchanged or refunded for change of mind. This does not affect your rights under the "
          "Consumer Guarantees Act 1993",
    "R3": "please notify your Sales Representative or our Customer Service team within 30 days of receiving "
          "your order.",
    "R9": "All goods must be returned within 14 days of the original order being placed.",
    "R12": "Special Orders are non-returnable.",
    "X1": "Batteries are not covered by the Warranty.",
}

PLACEHOLDERS = {"customer", "product", "invoice", "sgr_number", "credit", "rule_quote"}
BASIC = {"customer", "product", "invoice"}
# Only what fits each end state may be used (failure F4: the rule text leaked into a repair reply).
ALLOWED = {"REFUNDED": BASIC | {"sgr_number", "credit"}, "REJECTED": BASIC | {"rule_quote"},
           "CLOSED_REPAIR_REPLACE": BASIC, "EXPIRED": BASIC, "FAILED": {"customer"}, "REJECTED_INVALID": set()}
REQUIRED = {"REFUNDED": {"sgr_number", "credit"}, "REJECTED": {"rule_quote"}}
CODE_ONLY = {"REJECTED"}             # end states whose reply is never written by the AI (F5, F9)

# ASSA ABLOY NZ returns policy R3 names who customers contact; the sign-off wording is config, no source.
CONTACT = "If you have questions, please contact your Sales Representative or our Customer Service team."
SIGN_OFF = "Kind regards,\nASSA ABLOY New Zealand"

# Code's own reply per end state: the fallback, and the stand-in AI's answer in stub mode.
TEMPLATES = {
    "REFUNDED": "Hello {customer}, your claim for {product} on invoice {invoice} is approved. Your SGR number "
                "is {sgr_number} and a credit of {credit} has been raised. Please return the goods in their "
                "original condition and quote the SGR number.",
    "REJECTED": "Hello {customer}, thank you for your claim for {product} on invoice {invoice}. We're sorry, "
                "we can't accept it. {rule_quote} " + CONTACT,
    "CLOSED_REPAIR_REPLACE": "Hello {customer}, our team has reviewed your warranty claim for {product} on "
                             "invoice {invoice}. We will repair or replace the product and will contact you "
                             "with the next steps.",
    "EXPIRED": "Hello {customer}, your claim for {product} could not be reviewed in time and has been closed. "
               "Please contact your Sales Representative or our Customer Service team and we will reopen it.",
    "FAILED": "Hello {customer}, we could not finish processing your claim because one of our systems was "
              "unavailable. Nothing has been credited yet. Our team will follow up with you.",
    "REJECTED_INVALID": "Hello, we could not match this request to a customer account, so it was not processed. "
                        "Please contact your Sales Representative or our Customer Service team.",
}

KIND = {"damaged_or_incorrect": "a damaged, incorrect or oversupplied delivery",
        "missing": "goods missing from a delivery", "change_of_mind": "a change-of-mind return",
        "warranty_fault": "a warranty claim for a product that failed in use", "unclear": "an unclear claim"}

MEANING = {
    "REFUNDED": "the claim is approved; an SGR number was issued and a credit raised",
    "REJECTED": "the claim is not accepted; quote the rule that applies",
    "CLOSED_REPAIR_REPLACE": "staff accepted the warranty claim and will repair or replace the product",
    "EXPIRED": "nobody reviewed the claim in time, so it was closed; the customer can ask to reopen it",
    "FAILED": "a system was down, the claim could not be finished, nothing was credited yet",
    "REJECTED_INVALID": "the request could not be matched to a customer account",
}

SYSTEM = """You write short, polite replies from ASSA ABLOY New Zealand to customers about their return or
warranty claim. 2 to 4 sentences, plain English. Start with "Hello" and the customer placeholder if allowed.

You must NOT write any number, date, price, percentage, code or invoice number yourself.
Write these placeholders instead, exactly, and code fills them in:
{allowed}
Required in this reply: {required}
If {{rule_quote}} is allowed, it is a complete sentence: put it on its own, never inside another sentence.
For a rejection, {{rule_quote}} IS the reason: do not state any other reason or policy of your own
(failure F5: "we cannot accept change-of-mind returns" was invented; those are accepted within the time limit).
Describe the claim as the kind given in the situation (e.g. don't call a change-of-mind return a warranty claim).
Do not promise anything that isn't in the situation. Do not end with a sign-off (no "regards", no
company name at the end): code adds it. Reply with the text only."""


def check(text: str, state: str):
    """None if the reply is safe to send, else what is wrong (given back to the model on the retry)."""
    if re.search(r"\d", re.sub(r"\{\w+\}", "", text)):
        return "it contains a digit outside a placeholder"
    names = set(re.findall(r"\{(\w+)\}", text))
    if names - ALLOWED[state]:
        return f"unknown or not allowed here: {sorted(names - ALLOWED[state])}"
    missing = REQUIRED.get(state, set()) - names
    if missing:
        return f"missing required placeholder(s): {', '.join('{' + m + '}' for m in sorted(missing))}"
    return None


def values(run, history) -> dict:
    """Every number in the reply comes from here (the database), never from the model."""
    claim = db.claim_details(run["id"])
    quote = " ".join(QUOTES[c] for c in (run["outcome_source"] or "").split("; ") if c in QUOTES)
    if run["review_action"] == "reject":
        quote = "Our team reviewed your claim and was not able to accept it."
    elif quote:
        quote = f'Our terms say: "{quote}"'          # a whole sentence, placed on its own (failure F4)
    else:
        decide = [h["reason"] for h in history          # the step that set the outcome row (decide, or
                  if h["step"] in ("decide", "credit") and h["row"] == run["outcome_row"]]   # credit's re-check)
        quote = f"Reason: the claim is {decide[-1]}." if decide else ""
    return {
        "customer": claim["customer_name"] or "there",
        "product": claim["product"] or "your goods",
        "invoice": str(claim["invoice_id"]) if claim["invoice_id"] else "(not identified)",
        "sgr_number": run["sgr_number"] or "",
        "credit": f"${float(run['outcome_amount']):,.2f} NZD" if run["outcome_amount"] is not None else "",
        "rule_quote": quote,
    }


def clean(text: str) -> str:
    """No control characters (Unicode Cc) except newline; no sign-off of the AI's own (code adds one).
    Only a sign-off in the last two lines is cut ("Best regards,\\nASSA ABLOY New Zealand"), never
    "with regards to" in the middle of the text."""
    text = "".join(ch for ch in text if ch == "\n" or unicodedata.category(ch) != "Cc")
    return re.sub(r"\n\s*(kind |best |warm |warmest )?regards\b[^\n]*(\n[^\n]*)?\s*\Z", "", text, flags=re.I)


def fill(text: str, vals: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1), m.group(0)), text)


def write(run_id: str) -> str:
    run, history = db.get_run(run_id)
    state = run["state"]
    template = TEMPLATES[state]
    if run["invoice_id"] is None:      # no invoice found: don't print "on invoice (not identified)" (seen live)
        template = template.replace(" on invoice {invoice}", "")
    allowed = ", ".join("{" + p + "}" for p in sorted(ALLOWED[state])) or "none"
    required = ", ".join("{" + p + "}" for p in sorted(REQUIRED.get(state, ()))) or "none"
    kind = KIND.get(db.claim_details(run_id)["claim_type"] or "", "a claim")
    messages = [{"role": "system", "content": SYSTEM.format(allowed=allowed, required=required)},
                {"role": "user", "content": f"Kind of claim: {kind}. Situation: {MEANING[state]}."}]
    text, by, refused = template, "template", []
    try:
        for attempt in range(0 if state in CODE_ONLY else 2):     # first try + one retry; none for rejections
            draft = clean(ai.complete(run_id, "reply", messages, mock_response=template).choices[0].message.content
                          or "")
            problem = check(draft, state)
            if problem is None:
                text, by = draft, "AI"
                break
            refused.append(problem)
            messages += [{"role": "assistant", "content": draft},
                         {"role": "user", "content": f"Not usable: {problem}. Write it again."}]
    except ai.AIUnavailable:
        refused.append("AI unavailable")               # the template still goes out
    reply = re.sub(r"\.\.(\s|$)", r".\1", fill(text, values(run, history))).strip()   # "warranty.." -> "warranty."
    reply = f"{clean(reply)}\n\n{SIGN_OFF}"     # F9: a control char once came from this line's own regex
    db.save_reply(run_id, reply)
    why = f" (AI drafts refused: {'; '.join(refused)})" if by == "template" and refused else ""
    if state in CODE_ONLY:
        by, why = "code", " (rejections are never written by the AI)"
    db.record_step(run_id, "reply", f"reply written by {by}{why}")
    return reply
