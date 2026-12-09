"""Postgres access: schema, seed data (docs/S1_TEST_CASES.md 'Sample data'), and run records."""
from contextlib import contextmanager
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Json

from app import logs
from app.config import DATABASE_URL

SCHEMA = """
DROP TABLE IF EXISTS claim_lines, ai_calls, payments, run_history, runs, order_items, orders,
    invoice_lines, invoices, customers CASCADE;
DROP SEQUENCE IF EXISTS sgr_numbers;
CREATE SEQUENCE sgr_numbers START 1;   -- SGR number = our own counter (format: config, no source)
CREATE TABLE customers (id text PRIMARY KEY, name text NOT NULL);
CREATE TABLE invoices (
    id int PRIMARY KEY,
    customer_id text NOT NULL REFERENCES customers(id),
    ordered_at timestamptz NOT NULL,   -- R9 counts 14 days from here; warranty runs from here (W1-W10)
    delivered_at timestamptz,          -- NULL = not delivered; R3 counts 30 days from here
    credited boolean NOT NULL DEFAULT false
);
CREATE TABLE invoice_lines (
    id int PRIMARY KEY,
    invoice_id int NOT NULL REFERENCES invoices(id),
    product text NOT NULL,
    brand text NOT NULL,
    family text NOT NULL,
    quantity int NOT NULL,
    unit_price numeric(10,2) NOT NULL,          -- NZD, synthetic
    made_to_order boolean NOT NULL DEFAULT false,  -- R1, R12
    clearance boolean NOT NULL DEFAULT false       -- R2
);
CREATE TABLE runs (
    id uuid PRIMARY KEY,
    idempotency_key text NOT NULL UNIQUE,   -- the DB itself blocks duplicates (S1.8; Stripe-style idempotency keys)
    customer_id text NOT NULL,
    message text NOT NULL,
    state text NOT NULL,
    outcome_row int,
    outcome_amount numeric(10,2),
    verified_amount numeric(10,2),  -- credit the code verified from the invoice when staff review (B11); NULL = none
    outcome_source text,
    sgr_number text,
    invoice_id int,              -- the invoice code checked (for the reply), NULL if none
    claim_type text,
    product text,
    reply text,                  -- the customer reply (ticket 11)
    ai_summary text,             -- the AI's own summary of the claim (for staff and the judge, ticket 14)
    review_deadline timestamptz,
    review_action text,          -- credit / reject / repair_replace, set once by staff
    reviewed_by text,
    reviewed_at timestamptz,     -- when staff decided (trust ticket 06 export)
    review_note text,            -- why staff decided (trust ticket 05); staff + audit only, never the customer
    checks jsonb,                -- every rule-table check, in order, ending at the deciding row (trust ticket 04)
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE run_history (
    id serial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    time timestamptz NOT NULL,
    step text NOT NULL,
    reason text NOT NULL,
    row int,
    source text                  -- rule source code (R3, W4, X1 ...), docs/S1_ASSA_RETURNS_SOURCES.md
);
CREATE TABLE ai_calls (          -- one row per model call attempt (PDF L3)
    id serial PRIMARY KEY,
    run_id uuid REFERENCES runs(id),
    time timestamptz NOT NULL DEFAULT now(),
    task text NOT NULL,              -- investigate / reply / judge
    model text NOT NULL,
    retries int NOT NULL,            -- 0 on the first attempt
    ok boolean NOT NULL,
    prompt_tokens int NOT NULL DEFAULT 0,
    completion_tokens int NOT NULL DEFAULT 0,
    latency_ms int NOT NULL,
    cost_usd numeric(14,10) NOT NULL DEFAULT 0,
    error text
);
CREATE TABLE payments (          -- fake credit service's ledger: one row per credit raised
    id serial PRIMARY KEY,
    run_id uuid NOT NULL UNIQUE REFERENCES runs(id),   -- run id = idempotency key: one credit per run
    amount numeric(10,2) NOT NULL
);
CREATE TABLE claim_lines (       -- the invoice lines a claim covers, written once code has verified them (B13)
    run_id uuid NOT NULL REFERENCES runs(id),
    invoice_id int NOT NULL REFERENCES invoices(id),
    line_id int NOT NULL REFERENCES invoice_lines(id),
    quantity int NOT NULL,
    PRIMARY KEY (run_id, line_id)
);
"""

# All synthetic (PDF F7). Copied from the answer key, docs/S1_TEST_CASES.md "Sample data".
CUSTOMERS = {
    "C1": "Southern Locksmiths Ltd", "C2": "Harbour Doors & Hardware",
    "C3": "Kiwi Lock Installers", "C4": "Canterbury Commercial Fitouts",
    "C5": "J. Smith", "C6": "Waikato Security Supplies",
    "C7": "Wellington Access Control", "C8": "Auckland Fire Doors",
    "C9": "Bay Locksmiths", "C10": "Northland Builders",
    "C11": "Otago Hardware", "C12": "Nelson Door Services",
}

# (customer, invoice, ordered, delivered, credited, [(line, product, brand, family, qty, NZD price, flags)])
SEED = [
    ("C1", 5001, "2026-12-02", "2026-12-04", False,
     [(1, "ASSA ABLOY DC200 door closer EN2-4", "ASSA ABLOY", "closer", 2, 265, {})]),
    ("C2", 5006, "2026-11-03", "2026-11-05", False,
     [(2, "Lockwood 001 double cylinder deadlatch", "Lockwood", "deadlatch", 1, 145, {})]),
    ("C2", 5007, "2026-12-03", "2026-12-05", False,
     [(3, "ASSA ABLOY CY110 euro double cylinder, keyed different", "ASSA ABLOY", "cylinder", 4, 91, {})]),
    ("C3", 5002, "2026-11-17", "2026-11-19", False,
     [(4, "Lockwood 002 single cylinder deadlatch", "Lockwood", "deadlatch", 1, 120, {})]),
    ("C4", 5004, "2026-12-01", "2026-12-06", False,
     [(5, "ASSA ABLOY CY110 euro double cylinder, master-keyed", "ASSA ABLOY", "cylinder", 6, 102,
       {"made_to_order": True})]),
    ("C5", 5005, "2022-11-10", "2022-11-14", False,
     [(6, "Yale Unity Slim smart lock", "Yale", "smart_lock", 1, 450, {})]),
    ("C6", 5003, "2026-11-28", "2026-12-01", True,
     [(7, "Lockwood 001 double cylinder deadlatch", "Lockwood", "deadlatch", 1, 145, {})]),
    ("C7", 5013, "2026-09-08", "2026-09-10", False,
     [(8, "Trimec ES2000 monitored electric strike", "Trimec", "electric_strike", 1, 310, {})]),
    ("C8", 5014, "2026-12-04", "2026-12-06", False,
     [(9, "ASSA ABLOY J-883TD double panic bolt touch bar 900mm", "ASSA ABLOY", "exit_device", 1, 1478, {})]),
    ("C9", 5008, "2026-12-01", "2026-12-04", False,
     [(10, "ABLOY PL362 high security padlock", "ABLOY", "padlock", 10, 216, {})]),
    ("C10", 5009, "2026-12-01", "2026-12-03", False,
     [(11, "ASSA ABLOY DC300 door closer EN3-6", "ASSA ABLOY", "closer", 1, 339, {})]),
    ("C10", 5010, "2026-12-03", "2026-12-05", False,
     [(12, "ASSA ABLOY DC300 door closer EN3-6", "ASSA ABLOY", "closer", 1, 339, {})]),
    ("C11", 5011, "2026-12-01", "2026-12-04", False,
     [(13, "Lockwood 002 single cylinder deadlatch", "Lockwood", "deadlatch", 2, 120, {})]),
    ("C12", 5015, "2026-12-05", "2026-12-07", False,
     [(14, "Lockwood Synergy 3574 mortice lock", "Lockwood", "mortice_lock", 1, 260, {})]),
]


def connect():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, autocommit=True)


FINISHED = ("REFUNDED", "REJECTED", "REJECTED_INVALID", "AWAITING_REVIEW", "FAILED", "EXPIRED",
            "CLOSED_REPAIR_REPLACE")


def reset_and_seed():
    with connect() as c:
        c.execute(SCHEMA)
        for table in ("checkpoints", "checkpoint_writes", "checkpoint_blobs"):  # LangGraph's saved progress
            if c.execute("SELECT to_regclass(%s) AS t", (table,)).fetchone()["t"]:
                c.execute(f"TRUNCATE {table}")
        for cust, name in CUSTOMERS.items():
            c.execute("INSERT INTO customers VALUES (%s, %s)", (cust, name))
        for cust, inv, ordered, delivered, credited, lines in SEED:
            c.execute("INSERT INTO invoices VALUES (%s, %s, %s, %s, %s)",
                      (inv, cust, f"{ordered}T12:00:00+00:00", delivered and f"{delivered}T12:00:00+00:00", credited))
            for line, product, brand, family, qty, price, flags in lines:
                c.execute("INSERT INTO invoice_lines VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                          (line, inv, product, brand, family, qty, price,
                           flags.get("made_to_order", False), flags.get("clearance", False)))


def grant_app_user(user: str, password: str):
    """Ticket 18 (REQUIREMENTS D2; AZ "principle of least privilege"): the login the app uses in Azure.

    It may read, add and update rows and draw SGR numbers; it may not create, alter, drop or empty tables,
    nor delete rows, so claim history can't be erased through the app. Run as admin after reset_and_seed()
    and after LangGraph's tables exist; rerun-safe. PostgreSQL 15+ already gives PUBLIC no CREATE on schema
    public (PostgreSQL 15 release notes), so the user has no way to create tables.
    """
    from psycopg import sql
    with connect() as c:
        exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,)).fetchone()
        verb = "ALTER" if exists else "CREATE"
        c.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(user), sql.Literal(password)))
        dbname = c.execute("SELECT current_database() AS d").fetchone()["d"]
        u = sql.Identifier(user)
        c.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(dbname), u))
        c.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(u))
        c.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO {}").format(u))
        c.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(u))


def create_run(run_id, idempotency_key, customer_id, message):
    """Returns (run_id, created). Same key again -> the existing run id, created=False."""
    with connect() as c:
        row = c.execute("INSERT INTO runs (id, idempotency_key, customer_id, message, state) "
                        "VALUES (%s, %s, %s, %s, 'RECEIVED') "
                        "ON CONFLICT (idempotency_key) DO NOTHING RETURNING id",
                        (run_id, idempotency_key, customer_id, message)).fetchone()
        if row:
            logs.event("run_created", run_id, customer_id=customer_id)
            return run_id, True
        existing = c.execute("SELECT id FROM runs WHERE idempotency_key = %s", (idempotency_key,)).fetchone()
        return str(existing["id"]), False


def unfinished_runs():
    """Runs that stopped mid-way (e.g. the app was killed). AWAITING_REVIEW waits for staff, not for us."""
    with connect() as c:
        rows = c.execute("SELECT id FROM runs WHERE state <> ALL(%s) "
                         "OR (state = 'AWAITING_REVIEW' AND review_action IS NOT NULL) ORDER BY created_at",
                         (list(FINISHED),)).fetchall()
    return [str(r["id"]) for r in rows]


def customer_exists(customer_id):
    with connect() as c:
        return c.execute("SELECT 1 FROM customers WHERE id = %s", (customer_id,)).fetchone() is not None


def run_count():
    with connect() as c:
        return c.execute("SELECT count(*) AS n FROM runs").fetchone()["n"]


def record_step(run_id, step, reason, row=None, state=None, source=None):
    with connect() as c:
        c.execute("INSERT INTO run_history (run_id, time, step, reason, row, source) "
                  "VALUES (%s, %s, %s, %s, %s, %s)",
                  (run_id, datetime.now(timezone.utc), step, reason, row, source))
        if state:
            c.execute("UPDATE runs SET state = %s WHERE id = %s", (state, run_id))
    logs.event("step", run_id, step=step, reason=reason, row=row, source=source, state=state)


def finish_run(run_id, state, row, amount=None, source=None):
    with connect() as c:
        c.execute("UPDATE runs SET state = %s, outcome_row = %s, outcome_amount = %s, "
                  "outcome_source = COALESCE(%s, outcome_source) WHERE id = %s",
                  (state, row, amount, source, run_id))


def issue_sgr(run_id):
    """Give the run an SGR number once (R5: nothing ships back before one). Format: config, no source."""
    with connect() as c:
        row = c.execute("UPDATE runs SET sgr_number = 'SGR-' || lpad(nextval('sgr_numbers')::text, 6, '0') "
                        "WHERE id = %s AND sgr_number IS NULL RETURNING sgr_number", (run_id,)).fetchone()
        if row:
            return row["sgr_number"]
        return c.execute("SELECT sgr_number FROM runs WHERE id = %s", (run_id,)).fetchone()["sgr_number"]


def get_run(run_id):
    with connect() as c:
        run = c.execute("SELECT * FROM runs WHERE id = %s", (run_id,)).fetchone()
        if run is None:
            return None
        history = c.execute("SELECT time, step, reason, row, source FROM run_history WHERE run_id = %s ORDER BY id",
                            (run_id,)).fetchall()
    return run, history


EARLIER = ("AWAITING_REVIEW", "REFUNDING", "REFUNDED", "CLOSED_REPAIR_REPLACE")   # rejected/failed/expired don't count


def _earlier_claims(c, lines, run_id):
    """Other claims on any of these invoice lines that are still live or were paid / repaired (row 14)."""
    return c.execute("SELECT DISTINCT r.id, r.sgr_number, COALESCE(r.outcome_amount, r.verified_amount) AS amount, "
                     "r.created_at, r.state FROM runs r JOIN claim_lines cl ON cl.run_id = r.id "
                     "WHERE cl.line_id = ANY(%s) AND r.id IS DISTINCT FROM %s AND r.state = ANY(%s) "
                     "ORDER BY r.created_at", (list(lines), run_id, list(EARLIER))).fetchall()


def earlier_claims(run_id):
    """For the staff queue: earlier claims on the lines this claim covers."""
    with connect() as c:
        lines = [r["line_id"] for r in c.execute("SELECT line_id FROM claim_lines WHERE run_id = %s",
                                                 (run_id,)).fetchall()]
        return _earlier_claims(c, lines, run_id) if lines else []


def _over_credited(c, inv, lines_by_id, claimed, run_id=None):
    """Row 3 (PDF S1.8): for some claimed line, quantity already credited + quantity claimed > quantity invoiced.

    Already credited = the lines of other claims that have a payment booked (the credit service's ledger,
    so a claim paid just before a crash counts too), or the whole line if the seed flag is set.
    """
    rows = c.execute("SELECT cl.line_id, sum(cl.quantity) AS q FROM claim_lines cl JOIN payments p "
                     "ON p.run_id = cl.run_id WHERE cl.line_id = ANY(%s) AND cl.run_id IS DISTINCT FROM %s "
                     "GROUP BY cl.line_id", (list(claimed), run_id)).fetchall()
    paid = {r["line_id"]: int(r["q"]) for r in rows}
    for line, q in claimed.items():
        invoiced = lines_by_id[line]["quantity"]
        done = invoiced if inv["credited"] else paid.get(line, 0)
        if done + q > invoiced:
            return True
    return False


def verified_facts(customer_id, invoice_id, lines, run_id=None):
    """Code re-checks the AI's proposal against the DB. Only this customer's invoices count.

    lines = [{"line_id": .., "quantity": ..}]. The amount is computed here, never taken from the AI.
    """
    with connect() as c:
        inv = c.execute("SELECT * FROM invoices WHERE id = %s AND customer_id = %s",
                        (invoice_id, customer_id)).fetchone()
        ids = [l["line_id"] for l in lines]
        rows = c.execute("SELECT * FROM invoice_lines WHERE invoice_id = %s AND id = ANY(%s) ORDER BY id",
                         (invoice_id, ids)).fetchall() if inv else []
        by_id = {r["id"]: r for r in rows}
        found = bool(lines) and len(by_id) == len(set(ids))
        claimed = {}   # the same line listed twice counts once, with the quantities added (ticket 10)
        for l in lines:
            claimed[l["line_id"]] = claimed.get(l["line_id"], 0) + l["quantity"]
        over = found and _over_credited(c, inv, by_id, claimed, run_id)
        earlier = found and bool(_earlier_claims(c, claimed, run_id))
    first = rows[0] if rows else {}
    return dict(
        invoice_found=inv is not None,
        lines_found=found,
        quantities_ok=found and all(q <= by_id[line]["quantity"] for line, q in claimed.items()),
        already_credited=over,
        earlier_claim=earlier,
        ordered_at=inv and inv["ordered_at"],
        delivered_at=inv and inv["delivered_at"],
        brand=first.get("brand", ""),
        family=first.get("family", ""),
        product=first.get("product", ""),
        made_to_order=any(r["made_to_order"] for r in rows),
        clearance=any(r["clearance"] for r in rows),
        gross=float(sum(by_id[l["line_id"]]["unit_price"] * l["quantity"] for l in lines)) if found else 0.0,
    )


@contextmanager
def credit_guard(run_id):
    """For the whole credit step: lock the claim's invoice row and yield True if paying would credit
    the same goods twice (row 3 again, at credit time). Two claims on one invoice credit one after the
    other, and the second sees the first one's payment (PostgreSQL docs: SELECT ... FOR UPDATE)."""
    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as c:   # one transaction until the block ends
        claimed = {r["line_id"]: r["quantity"] for r in
                   c.execute("SELECT line_id, quantity FROM claim_lines WHERE run_id = %s", (run_id,)).fetchall()}
        if not claimed:
            yield False
            return
        inv = c.execute("SELECT i.* FROM invoices i JOIN claim_lines cl ON cl.invoice_id = i.id "
                        "WHERE cl.run_id = %s LIMIT 1 FOR UPDATE OF i", (run_id,)).fetchone()
        rows = c.execute("SELECT * FROM invoice_lines WHERE id = ANY(%s)", (list(claimed),)).fetchall()
        yield _over_credited(c, inv, {r["id"]: r for r in rows}, claimed, run_id)


def save_claim_lines(run_id, invoice_id, lines):
    """Record the lines a claim covers (only after code verified invoice, lines and quantities)."""
    claimed = {}
    for l in lines:
        claimed[l["line_id"]] = claimed.get(l["line_id"], 0) + l["quantity"]
    with connect() as c:
        for line, q in claimed.items():
            c.execute("INSERT INTO claim_lines VALUES (%s, %s, %s, %s) ON CONFLICT (run_id, line_id) DO NOTHING",
                      (run_id, invoice_id, line, q))


def set_claim(run_id, invoice_id, product, claim_type):
    with connect() as c:
        c.execute("UPDATE runs SET invoice_id = %s, product = %s, claim_type = %s WHERE id = %s",
                  (invoice_id, product, claim_type, run_id))


def claim_details(run_id):
    with connect() as c:
        return c.execute("SELECT r.invoice_id, r.product, r.claim_type, cu.name AS customer_name FROM runs r "
                         "LEFT JOIN customers cu ON cu.id = r.customer_id WHERE r.id = %s", (run_id,)).fetchone()


def save_summary(run_id, summary):
    with connect() as c:
        c.execute("UPDATE runs SET ai_summary = %s WHERE id = %s", (summary, run_id))


def save_reply(run_id, reply):
    with connect() as c:
        c.execute("UPDATE runs SET reply = %s WHERE id = %s", (reply, run_id))


def find_invoices(customer_id, product_text=""):
    """Investigator tool: this customer's invoices with a product name containing the text."""
    with connect() as c:
        rows = c.execute("SELECT i.id, i.ordered_at, i.delivered_at, l.product FROM invoices i "
                         "JOIN invoice_lines l ON l.invoice_id = i.id "
                         "WHERE i.customer_id = %s AND l.product ILIKE %s ORDER BY i.id, l.id",
                         (customer_id, f"%{product_text}%")).fetchall()
    out = {}
    for r in rows:
        inv = out.setdefault(r["id"], {"invoice_id": r["id"], "ordered": r["ordered_at"].date().isoformat(),
                                       "delivered": r["delivered_at"] and r["delivered_at"].date().isoformat(),
                                       "products": []})
        inv["products"].append(r["product"])
    return list(out.values())


def get_invoice(customer_id, invoice_id):
    """Investigator tool: one invoice of THIS customer, or None (another customer's looks the same as none)."""
    try:
        invoice_id = int(invoice_id)
    except (TypeError, ValueError):
        return None
    with connect() as c:
        inv = c.execute("SELECT * FROM invoices WHERE id = %s AND customer_id = %s",
                        (invoice_id, customer_id)).fetchone()
        if inv is None:
            return None
        lines = c.execute("SELECT id, product, quantity FROM invoice_lines WHERE invoice_id = %s ORDER BY id",
                          (invoice_id,)).fetchall()
    return {"invoice_id": inv["id"], "ordered": inv["ordered_at"].date().isoformat(),
            "delivered": inv["delivered_at"] and inv["delivered_at"].date().isoformat(),
            "lines": [{"line_id": l["id"], "product": l["product"], "quantity": l["quantity"]} for l in lines]}


def save_checks(run_id, checks):
    """The rule table's checks list (trust ticket 04), written by code; staff + audit only."""
    with connect() as c:
        c.execute("UPDATE runs SET checks = %s WHERE id = %s", (Json(checks), run_id))


def start_review(run_id, row, deadline, source=None, amount=None):
    """amount = the credit the code verified from the invoice, or None (then staff can't credit, B11)."""
    with connect() as c:
        c.execute("UPDATE runs SET state = 'AWAITING_REVIEW', outcome_row = %s, review_deadline = %s, "
                  "outcome_source = %s, verified_amount = %s WHERE id = %s", (row, deadline, source, amount, run_id))


def waiting_runs():
    """Ticket 20 staff queue: runs waiting for a staff decision, newest first."""
    with connect() as c:
        return c.execute("SELECT r.id, r.customer_id, cu.name AS customer_name, r.message, r.ai_summary, "
                         "r.outcome_row, r.outcome_source, r.verified_amount, r.review_deadline, r.created_at "
                         "FROM runs r LEFT JOIN customers cu ON cu.id = r.customer_id "
                         "WHERE r.state = 'AWAITING_REVIEW' AND r.review_action IS NULL "
                         "ORDER BY r.created_at DESC").fetchall()


def all_runs(customer_id=None, limit=200):
    """Ticket 20: every claim, newest first (staff "All claims"); one customer's only ("My claims")."""
    where, args = ("WHERE r.customer_id = %s", (customer_id, limit)) if customer_id else ("", (limit,))
    with connect() as c:
        return c.execute("SELECT r.id, r.customer_id, cu.name AS customer_name, r.message, r.state, r.outcome_row, "
                         "r.outcome_source, r.outcome_amount, r.sgr_number, r.reply, r.created_at "
                         f"FROM runs r LEFT JOIN customers cu ON cu.id = r.customer_id {where} "
                         "ORDER BY r.created_at DESC LIMIT %s", args).fetchall()


def claim_review(run_id, action, staff_id, note):
    """One atomic UPDATE: only a waiting, undecided run can be decided, and only once."""
    with connect() as c:
        return c.execute("UPDATE runs SET review_action = %s, reviewed_by = %s, review_note = %s, reviewed_at = now() "
                         "WHERE id = %s AND state = 'AWAITING_REVIEW' AND review_action IS NULL "
                         "AND (%s <> 'credit' OR verified_amount > 0) RETURNING id",   # B11: no unverified credit
                         (action, staff_id, note, run_id, action)).fetchone() is not None


def staff_decisions(limit=1000):
    """Trust ticket 06 export: every staff-decided claim, newest decision first, with the row and source
    that sent it to staff (the 'decide' step; outcome_row can change later, e.g. a credit refused at row 3)."""
    with connect() as c:
        return c.execute("SELECT r.id, r.customer_id, cu.name AS customer_name, r.message, r.ai_summary, r.checks, "
                         "r.state, r.review_action, r.reviewed_by, r.review_note, r.reviewed_at, r.created_at, "
                         "d.row AS staff_row, d.source AS staff_source, d.reason AS staff_reason "
                         "FROM runs r LEFT JOIN customers cu ON cu.id = r.customer_id "
                         "LEFT JOIN LATERAL (SELECT row, source, reason FROM run_history h "
                         "  WHERE h.run_id = r.id AND h.step = 'decide' ORDER BY h.id DESC LIMIT 1) d ON true "
                         "WHERE r.review_action IS NOT NULL "
                         "ORDER BY r.reviewed_at DESC NULLS LAST, r.created_at DESC LIMIT %s", (limit,)).fetchall()


def expire_reviews(now):
    """Waiting, undecided runs past their deadline -> EXPIRED (PDF S1.7). Returns their ids."""
    with connect() as c:
        rows = c.execute("UPDATE runs SET state = 'EXPIRED' WHERE state = 'AWAITING_REVIEW' "
                         "AND review_action IS NULL AND review_deadline < %s RETURNING id", (now,)).fetchall()
    ids = [str(r["id"]) for r in rows]
    for run_id in ids:
        record_step(run_id, "expire", f"no staff decision within the deadline")
    return ids


def book_credit(run_id, amount):
    """The fake credit service's write. Same run id again -> nothing new; returns the booked amount."""
    with connect() as c:
        c.execute("INSERT INTO payments (run_id, amount) VALUES (%s, %s) ON CONFLICT (run_id) DO NOTHING",
                  (run_id, amount))
        return float(c.execute("SELECT amount FROM payments WHERE run_id = %s", (run_id,)).fetchone()["amount"])


def record_ai_call(run_id, task, model, retries, ok, latency_ms, prompt_tokens=0, completion_tokens=0,
                   cost_usd=0.0, error=None):
    with connect() as c:
        c.execute("INSERT INTO ai_calls (run_id, task, model, retries, ok, prompt_tokens, completion_tokens, "
                  "latency_ms, cost_usd, error) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                  (run_id, task, model, retries, ok, prompt_tokens, completion_tokens, latency_ms, cost_usd, error))
    logs.event("ai_call", run_id, task=task, model=model, retries=retries, ok=ok, prompt_tokens=prompt_tokens,
               completion_tokens=completion_tokens, latency_ms=latency_ms, cost_usd=float(cost_usd), error=error)


def ai_calls(run_id):
    with connect() as c:
        rows = c.execute("SELECT task, model, retries, ok, prompt_tokens, completion_tokens, latency_ms, "
                         "cost_usd, error FROM ai_calls WHERE run_id = %s ORDER BY id", (run_id,)).fetchall()
    return [{**r, "cost_usd": float(r["cost_usd"])} for r in rows]


def ai_usage(run_id):
    """Cost of one run, for the status endpoint and the eval report."""
    calls = ai_calls(run_id)
    by_model = {}
    for c in calls:
        by_model[c["model"]] = round(by_model.get(c["model"], 0) + c["cost_usd"], 10)
    return {"calls": len(calls), "failed_calls": sum(not c["ok"] for c in calls),
            "prompt_tokens": sum(c["prompt_tokens"] for c in calls),
            "completion_tokens": sum(c["completion_tokens"] for c in calls),
            "cost_usd": round(sum(c["cost_usd"] for c in calls), 10), "by_model": by_model}


def payments_for(run_id):
    with connect() as c:
        rows = c.execute("SELECT amount FROM payments WHERE run_id = %s ORDER BY id", (run_id,)).fetchall()
    return [float(r["amount"]) for r in rows]


if __name__ == "__main__":  # python -m app.db  -> wipe and reload the sample data
    reset_and_seed()
    print("seeded", len(SEED), "invoices")
