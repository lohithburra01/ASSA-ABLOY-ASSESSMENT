# S1 failure log: mistakes found while building, and how they were fixed

For the interview (PDF E7: "at least three failed or challenging cases"). Two kinds:
- **Part A, AI mistakes:** what the real model did wrong (F1–F10; F8–F10 are listed after Part B).
- **Part B, build gaps:** holes in our own code, found by tests, live checks or the judge before they could hurt (B1–B17).

How to tell each one: **what happened → why it matters → how it was found → the fix → the proof.**

# Part A: AI mistakes

Each entry: what the real model did, why it matters, the fix (or why it's left for the eval baseline).
Model: openrouter/openai/gpt-4o-mini, temperature 0. Raw runs: one pass over answer-key cases 1-12 + 2 probes.

## F1. Re-fetching the same invoice until the budget ran out (found 2026-12-08, ticket 09) — FIXED
- **Seen:** probe "The latch on the 3574 lock from invoice 5015 has stopped retracting" (C12). In 3 of 4 runs the
  model called `get_invoice 5015` again and again (plus searches) until the 6-tool-call budget stopped it -> abstain -> human.
- **Why it matters:** a clear claim went to a person for no reason (wasted staff time, extra cost).
- **Tried first:** one instruction in the prompt ("same input gives the same answer; fill in the form"). Still 3/3 failed.
- **Fix (code, not prompt):** a repeated identical tool call gets a note ("you already have this result; fill in the form")
  instead of the data again. Test: `test_a_repeated_tool_call_gets_a_nudge_instead_of_the_same_data_again`.
- **After:** 5/5 runs correct (warranty_fault, mechanical, high).
- **Note:** the budget did its job: the loop was stopped and the claim went to a human, never past one.

## F2. Case 9: claimed the delivered quantity instead of the missing quantity (found 2026-12-08) — FIXED (prompt)
- **Seen:** "billed for 10 PL362 padlocks but only 8 were in the box" -> model proposed line 10 x **8** (want x 2).
- **Why it matters:** outcome still right (missing goods always go to a human, row 4), but the proposal shown to staff
  is wrong, and the same mistake on a damaged claim would change the credit amount (code re-checks only that 8 <= 10).
- **Plan:** left as-is so the first eval run (ticket 13) records it as a baseline failure; then fix and re-run.
- **Ticket 13 baseline (2026-12-08):** the 3-run eval (`docs/eval/BASELINE_real.md`) got x2 in **3/3** runs, so the
  baseline missed it. Case 9 alone, 10 runs (`docs/eval/F2_case9_x10.md`): x2 in 8, **x8 in 2**. So F2 is real,
  about 1 run in 5 (2 of 13 runs so far). Lesson: 3 runs can miss a mistake that happens 1 time in 5.
- **Fix:** one rule + one example in the investigator prompt: for missing goods, quantity = invoiced minus received
  ("billed for 6 hinges, only 4 came" -> 2). The example is deliberately NOT case 9's wording, so the eval still tests
  understanding, not copying. Giving the model an example is OpenAI's "provide examples" tactic
  (platform.openai.com/docs/guides/prompt-engineering).
- **Proof:** case 9 x10 after the fix: x2 in **10/10** (`docs/eval/F2_case9_x10_after_fix.md`). Full real eval after
  the fix: 19/19 pass^3, AI accuracy 12/12, $0.019 (`docs/eval/after_F2_real.md`), so no other case got worse.

## F3. failed_part filled in on non-warranty claims (seen 2026-12-08) — harmless, noted
- **Seen:** cases 1, 8, 11, 12 (damage claims) got failed_part "mechanical" / "unknown" / "finish"; the form says null.
- **Why it doesn't matter:** the rule table reads failed_part only for warranty_fault. Not graded by the answer key.

## F4. Reply called every rejection a "warranty" problem, and pasted the rule mid-sentence (ticket 11) — FIXED
- **Seen:** cases 3 and 4 (change-of-mind returns) got "does not meet our warranty criteria outlined in All goods must
  be returned within 14 days..". In a repair reply (case 7) the model used the rule placeholder and leaked internal text
  ("replace, repair or refund at ASSA ABLOY's option").
- **Why it matters:** the customer is told the wrong kind of reason; internal wording reaches a customer.
- **Cause:** the reply model was never told what kind of claim it was, and every placeholder was allowed in every reply.
- **Fix:** code tells the model the kind of claim in plain words; the rule comes as a finished sentence
  (`Our terms say: "..."`) to be placed on its own; each end state allows only the placeholders that fit it
  (no rule text in a repair reply). Test: `test_check_rules` ("not allowed" in a repair reply).
- **After:** cases 3, 4 say "change-of-mind return" with the quote as its own sentence; case 7 has no internal text.

## F5. Reply invented its own reason: "we cannot accept change-of-mind returns" (ticket 11) — FIXED (prompt), judge to watch
- **Seen:** after F4's fix, cases 3 and 4 said "we cannot accept change-of-mind returns as per our policy". False:
  they ARE accepted within 14 days (R9); case 3 was too late, case 4 was made to order.
- **Why it matters:** a wrong statement of ASSA ABLOY's policy to a customer. Code can't easily catch made-up wording
  (no number involved), which is why ticket 14 adds a separate judge model to score groundedness.
- **Fix:** the reply prompt says the quoted rule IS the reason; no other reason or policy of its own.
- **After:** "we cannot accept your change-of-mind return. Our terms say: "All goods must be returned within 14 days...""

## F6. Case 10: no invoice chosen, but lines from both invoices filled in (found by ticket 14) — FIXED (prompt)
- **Seen:** after B6's fix, case 10 ("one of the DC300 closers ... leaking oil", two matching invoices) gives
  invoice = null (right: it abstains by choice now) but lines 11x1 and 12x1 (the prompt says: empty if invoice is null).
  3/3 runs. Eval: AI accuracy 11/12. The judge also flagged it: "claiming for 1 item from each invoice" (correctness 3).
- **Why it matters:** outcome is still right (no invoice -> row 1 -> human), but staff see a claim for two items
  when the customer reported one. Before B6 this was hidden, because the run hit the tool budget and abstained empty.
- **Cause:** the rule "empty if invoice_id is null" sat under `lines`, away from where the model decides the invoice.
- **Fix:** the rule now sits on `invoice_id` itself, with what to do instead: "If it is null, lines MUST be []
  (the possible invoices go in candidate_invoice_ids only; a person picks the right one)."
- **Proof:** case 10 x10: lines empty in **10/10** (`docs/eval/F6_case10_x10_after_fix.md`). Full main set: 19/19 pass^3,
  AI accuracy **12/12**, $0.018 (`docs/eval/after_F6_real.md`). Reworded set: 12/12, AI accuracy 12/12
  (`docs/eval/HELDOUT_after_F6_real.md`).

## F7. Summary leaves out the quantity (found by ticket 14) — IMPROVED
- **Seen:** the judge gave completeness 3 to most summaries: "does not mention the quantity of items claimed".
- **Why it matters:** staff reading a claim should see how many items without opening the invoice.
- **Cause:** the rubric asked for product, problem and quantity; the investigator prompt only said "one or two plain sentences".
- **Fix:** the prompt now asks for "the product, what went wrong, and how many items are claimed".
- **After:** summary completeness 3.44 -> 4.28 (36 runs). 13 of 36 summaries still leave it out. Left there: a summary
  is a note for staff; the claimed quantity itself is checked by code and shown in the history.

# Part B: gaps in our own code, found during the build

## F8. Named invoice ignored when a sibling invoice exists (found live on Azure, ticket 20) — OPEN (safe: goes to a human)
- **What happened:** C10 wrote "the DC300 closer from invoice 5009 ... stopped working", with an `<img>` tag in front. The AI fetched 5009, searched "DC300", found 5009 and 5010, and proposed **no invoice** (row 1, "AI not sure"). The same words without the tag, tested locally by the user, reached row 7 as expected.
- **Why it matters:** the claim waits for a person when the code could have checked it. It's the safe direction: nothing was paid by the AI's mistake.
- **How it was found:** the live Chrome check on Azure (2026-12-08).
- **Fix:** not yet. Seen once; a held-out case with a named invoice plus a sibling invoice would measure it.

## B1. The same invoice line listed twice could be credited twice (ticket 10) — FIXED
- **What happened:** the fact check compared each line the AI claimed with the invoice, one entry at a time.
  If the AI wrote "line 1 × 1" and "line 1 × 2", each entry passed (1 ≤ 2 and 2 ≤ 2), but together that's
  3 closers on an invoice for 2.
- **Why it matters:** a confused or tricked AI could make code credit more than was ever invoiced. The amount
  comes from code, but code was multiplying the AI's quantities.
- **How it was found:** writing the ticket 10 test list "every way the AI could be wrong", the test went red.
- **Fix:** add up the claimed quantity per line first, then compare with the invoice (`app/db.py`, verified_facts).
- **Proof:** the test "the same line twice" now ends at row 2 with nothing credited; "2 of 2" is still allowed ($530).

## B2. A crash in the middle of the credit step could credit twice (ticket 03 → fixed in ticket 07) — FIXED
- **What happened:** after a crash, the workflow re-runs the step it was in. If the app died just after the
  credit went through, the restart would call the credit service again.
- **Why it matters:** a double credit is real money lost (PDF S1.8: no double processing).
- **How it was found:** noted as an honest limit in ticket 03; ticket 07 added a test that crashes right after the credit call.
- **Fix:** the run id is the credit's idempotency key; the credit table allows one credit per run.
- **Proof:** the crash test calls the credit service twice and finds exactly one credit. With the guard removed, the test went red.

## B3. The history said "SGR number issued" before anything was credited (ticket 07) — FIXED
- **What happened:** the decide step's text said "SGR number issued; credit raised", but the credit happens one step
  later and can fail (credit service down → FAILED, no SGR).
- **Why it matters:** staff reading the history would believe an SGR existed when it didn't.
- **How it was found:** the live check of case 16 printed the history and the order looked wrong.
- **Fix:** decide now says "approved: issue an SGR number and raise the credit"; the SGR number is created only after
  the credit succeeds.

## B4. LiteLLM had no prices for our OpenRouter models, so cost would show $0 (ticket 08) — FIXED
- **What happened:** LiteLLM's built-in price list had no entry for `openrouter/openai/gpt-4o-mini` or `gpt-4o`;
  the cost call failed ("This model isn't mapped yet").
- **Why it matters:** the PDF asks for cost per run (L3) and a cost comparison (L5); $0 would make both meaningless.
- **How it was found:** checked before building (the "confirm a non-zero cost" step).
- **Fix:** per-token prices copied from OpenRouter's public model list (2026-12-08) into config and registered with LiteLLM.
- **Proof:** the first real call recorded $0.0000027 for 14 tokens in and 1 out, which matches OpenRouter's price.

## B5. With the real key in .env, the tests would have called the paid AI (ticket 08) — FIXED
- **What happened:** `.env` sets AI_MODE=real; the app reads `.env` on start, so running the tests would have used the real model.
- **Why it matters:** tests would cost money, be slow, and give different answers run to run.
- **Fix:** `tests/conftest.py` forces AI_MODE=stub before the app loads.
- **Proof:** all tests run in about a minute with no AI cost.

## B6. The repeat-blocker missed repeats written with different spacing (found by the judge, ticket 14) — FIXED
- **What happened:** case 10's summary was "stopped: tool-call budget of 6 used" in 3/3 runs (judge: correctness 1).
  The history showed get_invoice {"invoice_id": 5009} and later {"invoice_id":5009}. F1's fix compared the raw text,
  so a repeat with one space less looked new; the AI fetched the same invoices again until the budget ran out.
- **Why it matters:** the claim went to a human for the right result but the wrong reason (budget, not judgment),
  and staff got a useless summary. The pass/fail checks could not see this: the end state was correct.
- **Fix:** compare what the call asks for, not its text (parse the arguments, then compare). Test:
  `test_a_repeat_written_with_different_spacing_is_still_caught` (failed before the fix, passes after).
- **Proof:** case 10 now abstains by choice, no budget stop, 3/3 runs (`docs/eval/with_judge_real_after_fixes.md`).

## B7. The judge graded a reply that did not exist yet (ticket 14, my own rubric) — FIXED
- **What happened:** claims waiting for staff (cases 7-11) have no reply yet: it is written when staff decide (ticket 11).
  The judge scored the empty reply 1/5 on everything, which pulled the reply average down to about 3.3.
- **Why it matters:** a score that punishes correct behaviour makes the report misleading.
- **Fix:** no reply yet -> the reply is not graded; the report shows how many replies were graded.
  Test: `test_a_claim_waiting_for_staff_has_no_reply_yet_so_the_reply_is_not_graded`.
- **Proof:** 21 replies graded, all 5.0 on every criterion, including the F5 check (no invented policy).

## B8. West Europe refused our resources (ticket 17, Azure) — FIXED
- **What happened:** `az acr create` in westeurope -> `RequestDisallowedByAzure: The selected region is currently not accepting new customers` (aka.ms/locationineligible). Nothing was created.
- **Why it matters:** the region first chosen (West Europe) couldn't be used by this new pay-as-you-go subscription.
- **Fix:** `az deployment group validate` (creates nothing) per region: westeurope reproduced the refusal; northeurope, swedencentral, germanywestcentral, francecentral passed for registry + Postgres B1ms + Container Apps. Chose **North Europe**, West Europe's Microsoft paired region. The resource group (and the budget on it) stays where it was; only the resources moved.
- **Proof:** deploy completed in northeurope; Postgres B1ms there is $0.018/h (Azure Retail Prices API).

## B9. Azure CLI crashed printing the image build log on Windows (ticket 17) — FIXED
- **What happened:** `az acr build` -> `UnicodeEncodeError: 'charmap' codec can't encode characters` (CLI prints the remote log in cp1252). The build itself succeeded in Azure (run cg1 Succeeded).
- **Fix:** `export PYTHONIOENCODING=utf-8` + `--no-logs` in `infra/deploy.sh`.
- **Proof:** build cg2 Succeeded, script went on.

## B10. Deploy script used Postgres CLI arguments that CLI 2.94 no longer accepts (ticket 17, my mistake) — FIXED
- **What happened:** `--database-name` on `flexible-server create` is now only for elastic clusters; `db create`/`firewall-rule` want `--server-name` + `--name` (I wrote `-s/-d` and `-n/-r`). Two failed runs.
- **Why it happened:** I wrote the commands from memory instead of reading `--help` of the installed CLI first.
- **Fix:** checked `--help` for db show/create and firewall-rule create/delete, then fixed all four commands; the database is created in its own step.
- **Proof:** fourth run completed 7/7; `/docs` 200; 5 real claims gave the answer-key results (see ticket 17).

## B11. Staff could credit a claim whose amount was never verified: SGR for NZD 0.00 (found live on Azure, ticket 20) — FIXED
- **What happened:** after F8 the claim waited at row 1 with no invoice. Staff clicked Credit; the code computed the credit from no lines = NZD 0.00, called the credit service and issued SGR-000004, and the AI reply told the customer "a credit of $0.00 NZD has been raised".
- **Why it matters:** the design says amounts come from code, verified against the invoice; nothing enforced that once a claim reached staff. An SGR for an unverified amount is a wrong financial record.
- **How it was found:** the live Chrome check on Azure (staff decision from the new queue). The evals' only staff credit (case 8) has a verified invoice, so they never hit it.
- **Fix:** when a claim goes to staff, the code stores the credit amount only if the invoice, lines and quantities were verified (`workflow.decide_step`, `db.start_review`); `db.claim_review` refuses `credit` when there is none (409). The queue shows "Credit NZD <amount>" or "No verified amount" (spec ticket 20, story 12).
- **Proof:** test `test_staff_can_only_credit_an_amount_the_code_verified`: case 8 offers NZD 1,478; case 10 (no invoice) → credit 409, nothing paid, reject 202.

## B12. Deploy script broke twice on Windows only: Azure ids and quoted names with spaces (ticket 18) — FIXED
- **What happened:** run 1 stopped at App Insights: Git Bash turned the argument `/subscriptions/...` into `C:/Program Files/Git/subscriptions/...` ("'C:\Program' is not recognized"). Run 2 stopped at Key Vault: `az.cmd` (Windows) mis-reads a quoted argument with spaces ("Key Vault Secrets Officer"), so no role was given and the vault refused writes (ForbiddenByRbac). The live app was never touched: it switches over only in steps 8-10.
- **Why it happened:** ticket 17's script never passed an Azure id or a name with spaces, so neither problem had shown up; I didn't test those two argument shapes before the run.
- **Fix:** `export MSYS_NO_PATHCONV=1` (Git Bash's switch to leave arguments alone) and built-in role ids instead of names (ids checked with `az role definition list`, 2026-12-08). For ad-hoc queries with spaces, call the CLI's own Python (`CLI2/python.exe -IBm azure.cli ...`), which skips `az.cmd`.
- **Proof:** run 3 completed 10/10; live claim 734aa364 REFUNDED; its 13 events found in App Insights by run id (ticket 18).

## B13. The same goods can be credited again and again (found live on Azure, 2026-12-08 test run) — FIXED
- **What happened:** C2 sent the same "four CY110 cylinders" claim twice: credited $273 twice (SGR-000002, SGR-000007). C1 credited twice (SGR-000001, -000004). C8's panic bolt, already credited $1,478 (SGR-000006), went to staff again offering "Credit NZD 1478.00" with no warning; staff credit gave SGR-000008. C9's padlocks (already SGR-000005) were offered again too.
- **Why it happened:** rule row 3 "already credited" reads `invoices.credited`, a flag set only in the seed data; issuing an SGR never sets it or checks earlier SGRs for that invoice line. Idempotency-Key only stops the same submission being sent twice, not a new claim for the same goods.
- **How it was found:** Chrome run of 5 scenarios on the Azure app (the 12 demo claims were already there).
- **Fix (trust ticket 01, 2026-12-08):** each claim records its invoice lines (`claim_lines`); row 3 now means "already credited in full" and counts real payments; the credit step re-checks under a per-invoice row lock (`SELECT ... FOR UPDATE`) before paying.
- **Proof:** `tests/test_api_double_credit.py`: C2 sent twice -> second REJECTED row 3, one payment ($273); C8 credited by staff twice -> second REJECTED row 3 at credit time, one payment ($1,478); two C2 claims at once -> one payment (red without the lock). A repeat for part of a line (C1, 1 of 2) now goes to staff with the earlier SGR on the card (new row 14, trust ticket 02; `test_claim_for_the_2nd_of_2_units_...`). Both parts fixed.

## B14. Staff decision buttons stay clickable after a decision (found live, 2026-12-08) — FIXED
- **What happened:** after clicking Credit, the card showed "Decided: credit" but all three buttons stayed active for several seconds until the queue refreshed.
- **Why it happened:** the click sent the decision but never disabled the buttons; only the next queue redraw removed the card.
- **Fix (trust ticket 05, 2026-12-09):** clicking any decision locks all buttons and the note box at once; if the server refuses (not 202), they unlock and show why. The buttons also stay locked until the staff note has 5+ characters.
- **Proof:** local Chrome check (stub AI, test DB): C11 card, buttons off with an empty note and with "ok", on with a real note; the typed note survived a 3-second queue redraw; right after clicking Reject all buttons and the box were disabled; the claim ended REJECTED with the note in the review step.

## B15. Workflow panel shows "Reply to customer —" although the reply was sent (found live, 2026-12-08) — FIXED
- **What happened:** for staff-decided claims (credit, repair/replace, reject) the reply box stays empty in the claim workflow, while the customer portal shows the reply. The panel is not refreshed after the resume finishes.
- **Why it happened:** the panel stopped polling as soon as the state was final, but after a staff decision the reply step is written a moment after the final state.
- **Fix (trust ticket 07, 2026-12-09):** the panel stops polling only when the state is final **and** a reply step exists.
- **Proof:** local Chrome check (stub AI, test DB): staff Credit (C9), Repair / replace (C11) and Reject (C10) from the queue each ended with "Reply to customer: done", and clicking that box shows the reply text.

## F9. AI reply adds its own reason and a hidden control character on a staff rejection (found live, 2026-12-08) — FIXED
- **What happened:** an older C7 staff-rejected reply says "it does not meet our warranty criteria" (no such reason was given; the prompt forbids other reasons) and contains character U+0001 after "accept it." (shows as a box).
- **Why it happened:** two causes. (1) The AI wrote rejection replies, and the prompt rule alone didn't stop an invented reason. (2) The box was **our own code**, not the AI: the clean-up regex in `app/replies.py` that turns "warranty.." into "warranty." had the replacement `r"."` instead of `r"."`. It was written through a script where `` in a normal Python string became character U+0001, so every reply with a ".." got a hidden U+0001 after the full stop. (The same slip happened again while building this fix and was caught by a scan for control characters.)
- **How it was found:** live Chrome run on Azure; cause (2) found while building trust ticket 03, by printing the line with `cat -A`.
- **Fix (trust ticket 03, 2026-12-09):** rejections (code or staff) are written by code's template only, no AI call; the regex now uses ``; before any reply is saved, code removes control characters (Unicode Cc except newline) (OWASP Top 10 for LLM Applications, "Improper Output Handling").
- **Proof:** `tests/test_api_rejection_replies.py`: code rejection (C3) and staff rejection (C7) make no reply AI call and say only the rule / "Our team reviewed your claim and was not able to accept it."; an AI reply containing U+0001 and U+0007 is saved without them.

## F10. Rejection replies end abruptly (found live, 2026-12-08) — FIXED
- **What happened:** C3's reply stops after the rule quote; C9's staff-rejected reply is "we cannot accept your claim for missing goods. Our team reviewed your claim and was not able to accept it." No sign-off, no next step, no way to ask questions. Approved replies do have "Best regards, ASSA ABLOY New Zealand".
- **Why it happened:** the reply template and prompt had no closing line; only the AI sometimes added one.
- **Fix (trust ticket 03, 2026-12-09):** the rejection template thanks the customer and ends with the contact line "If you have questions, please contact your Sales Representative or our Customer Service team." (ASSA ABLOY NZ returns policy R3 wording). The AI prompt says not to write a sign-off; code adds "Kind regards, ASSA ABLOY New Zealand" to every reply once, and cuts a sign-off the AI wrote anyway (only in the last two lines).
- **Proof:** `tests/test_api_rejection_replies.py`: replies for REFUNDED, REJECTED, REJECTED_INVALID, CLOSED_REPAIR_REPLACE and FAILED all end with the sign-off exactly once; an AI reply ending "Best regards, ASSA ABLOY New Zealand" isn't doubled.

## B16. Rejection reply says "on invoice (not identified)" (found in a local Chrome check, 2026-12-09) — FIXED
- **What happened:** a staff rejection of C11 (no invoice found, answer key case 11) said "thank you for your claim for your goods on invoice (not identified)".
- **Why it happened:** the code-only rejection template (trust ticket 03) always names the invoice; with no invoice the filler prints "(not identified)".
- **Fix:** with no invoice, code drops "on invoice {invoice}" from the template before filling it.
- **Proof:** `tests/test_api_rejection_replies.py::test_staff_rejection_of_a_claim_with_no_invoice_does_not_mention_a_missing_invoice`.

## B17. After a deploy the staff screen runs old JavaScript (found live on Azure, 2026-12-09, trust ticket 08) — FIXED
- **What happened:** right after deploying trust tickets 01–07, the Azure staff queue showed no note box and the decision buttons were clickable with no note, i.e. the page from before ticket 05. The server's own `/dashboard/app.js` already had the new code (`staff-note`).
- **Why it happened:** the dashboard files were sent without a `Cache-Control` header, so Chrome guessed its old copy was still fresh (heuristic caching from `Last-Modified`) and didn't ask the server. Trust still held on the server (a decision without a 5+ character note is refused), but staff saw the wrong screen.
- **How it was found:** live Chrome check on Azure; counted `.staff-note` boxes on the page (0) and compared with the server's file fetched with `cache: 'no-store'`.
- **Fix:** `/dashboard`, `app.js` and `app.css` are sent with `Cache-Control: no-cache`: the browser checks the ETag with the server before reusing a copy (MDN, "HTTP caching": heuristic caching, `no-cache`).
- **Proof:** `tests/test_api_dashboard.py::test_page_files_are_revalidated_so_a_deploy_never_leaves_old_javascript_running` (red before the fix: no cache-control header), then the live Chrome check after redeploy.

## Known limits: what I would build next with more time
Found by reviewing the expiry path (2026-12-09). Nothing here pays money wrongly; each is a gap in service to the customer or to staff.

### L1. "We will reopen it" is promised but not built
- **Now:** after 48 hours with no staff decision the claim becomes EXPIRED (`app/worker.py`, `config.REVIEW_HOURS`). The reply (`app/replies.py`, EXPIRED) tells the customer to contact the team "and we will reopen it", but there is no reopen action; staff get 409 on any decision for an expired claim.
- **Next:** a staff "reopen" action that puts the claim back to AWAITING_REVIEW with a new deadline and an audit row, or change the reply to "please send the claim again".

### L2. The customer sees two different messages for an expired claim
- **Now:** My claims status says "our team will contact you" (`app/main.py`), the reply says "please contact ... our Customer Service team".
- **Next:** one message, decided once, used in both places.

### L3. A claim sent again after expiry starts from zero, and the wait can count against the customer
- **Now:** EXPIRED claims are not "earlier claims" (`db.EARLIER`), so a new claim for the same goods runs through the rules as if new; staff do not see that it expired before. The time rules count from the order / delivery date, not from the first claim, so if the first claim waited 48h, a change-of-mind (14 days, R9) or damage (30 days, R3) claim sent again can now be rejected for lateness caused by our own delay.
- **Next:** show expired earlier claims on the staff card (row 14 with "expired" label), and judge time limits from the date of the first claim on those goods.

### L4. The expiry runs inside one app instance
- **Now:** `app/worker.py` notes it assumes one instance; with several replicas each would need a lock.
- **Next:** run expiry as one scheduled job (or take a database lock per run).

### L5. Replies after a staff decision are generic: the customer is never told why
- **Now:** the staff note is private (audit trail only) and is never given to the AI (`app/replies.py`: the AI sees only the kind of claim and one sentence per end state). A staff rejection is code's fixed text, "Our team reviewed your claim and was not able to accept it." Credit and repair/replace replies say what happens, not why. Safe (no invented reasons, failures F5, F9), but the customer gets no context.
- **Next:** a second, customer-facing field next to the private note ("reason for the customer"), shown to staff as "the customer will read this". The reply inserts it as a slot filled by code, word for word, so the AI still cannot invent or change the reason. Keep the private note separate for the audit trail.
