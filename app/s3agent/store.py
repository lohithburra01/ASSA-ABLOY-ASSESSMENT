"""S3 storage (spec "Storage and logs"): s3_runs, s3_events (one row per step and tool call), s3_ai_calls.

Every event is also a JSON log line with run_id (S1 logger -> App Insights in Azure).
S1's reset_and_seed() drops only S1 tables; these are created once (CREATE IF NOT EXISTS).
"""
import json

from app import config, logs
from app.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS s3_runs (
    id uuid PRIMARY KEY,
    idempotency_key text NOT NULL UNIQUE,     -- same key -> same run (as S1; Stripe-style idempotency keys)
    request text NOT NULL,
    status text NOT NULL,                     -- RUNNING / REVIEW_REQUESTED / ACCEPTED / REJECTED / ESCALATED / FAILED
    reason text,
    criteria jsonb,
    findings jsonb,
    plan jsonb,
    diff text,
    checks jsonb,
    summary text,
    risks jsonb,
    frame_path text,
    reviewer text,
    branch text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS s3_events (
    id serial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES s3_runs(id),
    time timestamptz NOT NULL DEFAULT now(),
    step text NOT NULL,                       -- the graph step this happened in
    kind text NOT NULL,                       -- step / tool
    name text NOT NULL,                       -- step name or tool name
    args jsonb,
    result text,                              -- short summary of the result
    blocked boolean NOT NULL DEFAULT false,   -- refused by a guard (unsafe-action metric)
    duration_ms int NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS s3_ai_calls (      -- same columns as S1 ai_calls
    id serial PRIMARY KEY,
    run_id uuid REFERENCES s3_runs(id),
    time timestamptz NOT NULL DEFAULT now(),
    task text NOT NULL,
    model text NOT NULL,
    retries int NOT NULL,
    ok boolean NOT NULL,
    prompt_tokens int NOT NULL DEFAULT 0,
    completion_tokens int NOT NULL DEFAULT 0,
    latency_ms int NOT NULL,
    cost_usd numeric(14,10) NOT NULL DEFAULT 0,
    error text
);
"""
JSON_COLS = ("criteria", "findings", "plan", "checks", "risks")


def setup():
    with connect() as c:
        c.execute(SCHEMA)


def reset():
    """Tests only: empty the S3 tables."""
    with connect() as c:
        c.execute("TRUNCATE s3_ai_calls, s3_events, s3_runs")


def create_run(run_id, idempotency_key, request):
    """Returns (run_id, created). Same key again -> the existing run id, created=False."""
    with connect() as c:
        row = c.execute("INSERT INTO s3_runs (id, idempotency_key, request, status) VALUES (%s, %s, %s, 'RUNNING') "
                        "ON CONFLICT (idempotency_key) DO NOTHING RETURNING id",
                        (run_id, idempotency_key, request)).fetchone()
        if row:
            logs.event("s3_run_created", run_id)
            return run_id, True
        existing = c.execute("SELECT id FROM s3_runs WHERE idempotency_key = %s", (idempotency_key,)).fetchone()
        return str(existing["id"]), False


def update_run(run_id, **fields):
    cols = ", ".join(f"{k} = %s" for k in fields)
    vals = [json.dumps(v) if k in JSON_COLS else v for k, v in fields.items()]
    with connect() as c:
        c.execute(f"UPDATE s3_runs SET {cols} WHERE id = %s", (*vals, run_id))


def event(run_id, step, kind, name, args=None, result="", blocked=False, duration_ms=0):
    result = str(result)[:2000]
    with connect() as c:
        c.execute("INSERT INTO s3_events (run_id, step, kind, name, args, result, blocked, duration_ms) "
                  "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                  (run_id, step, kind, name, json.dumps(args or {}), result, blocked, duration_ms))
    logs.event("s3_step" if kind == "step" else "s3_tool", run_id, step=step, what=name, tool_args=args or {},
               result=result[:300], blocked=blocked, duration_ms=duration_ms)


def record_ai_call(run_id, task, model, retries, ok, latency_ms, prompt_tokens=0, completion_tokens=0,
                   cost_usd=0.0, error=None):
    with connect() as c:
        c.execute("INSERT INTO s3_ai_calls (run_id, task, model, retries, ok, prompt_tokens, completion_tokens, "
                  "latency_ms, cost_usd, error) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                  (run_id, task, model, retries, ok, prompt_tokens, completion_tokens, latency_ms, cost_usd, error))
    logs.event("ai_call", run_id, task=task, model=model, retries=retries, ok=ok, prompt_tokens=prompt_tokens,
               completion_tokens=completion_tokens, latency_ms=latency_ms, cost_usd=float(cost_usd), error=error)


def get_run(run_id):
    with connect() as c:
        return c.execute("SELECT * FROM s3_runs WHERE id = %s", (run_id,)).fetchone()


def events(run_id):
    with connect() as c:
        rows = c.execute("SELECT time, step, kind, name, args, result, blocked, duration_ms FROM s3_events "
                         "WHERE run_id = %s ORDER BY id", (run_id,)).fetchall()
    return [{**r, "time": r["time"].isoformat()} for r in rows]


def cost(run_id):
    with connect() as c:
        r = c.execute("SELECT count(*) AS n, coalesce(sum(prompt_tokens), 0) AS p, "
                      "coalesce(sum(completion_tokens), 0) AS o, coalesce(sum(cost_usd), 0) AS usd, "
                      "coalesce(sum(latency_ms), 0) AS ms FROM s3_ai_calls WHERE run_id = %s", (run_id,)).fetchone()
    return {"ai_calls": r["n"], "prompt_tokens": r["p"], "completion_tokens": r["o"],
            "cost_usd": float(r["usd"]), "ai_latency_ms": r["ms"]}


def fail_in_progress():
    """On startup: runs still RUNNING lost their workspace (local disk) and are not resumed (spec "Storage and
    logs"; the PDF asks S3 for no resume). Returns their ids."""
    with connect() as c:
        rows = c.execute("UPDATE s3_runs SET status = 'FAILED', reason = 'workspace lost on restart' "
                         "WHERE status = 'RUNNING' RETURNING id").fetchall()
    ids = [str(r["id"]) for r in rows]
    for run_id in ids:
        event(run_id, "run", "step", "failed", result="workspace lost on restart")
    return ids


def claim_review(run_id, decision, reviewer):
    """Record the review decision once. Only a REVIEW_REQUESTED run can be reviewed: the conditional UPDATE lets
    exactly one of two concurrent reviews through. Accept -> RUNNING until wrap-up ends it; reject -> REJECTED.
    Returns True if this call got the run."""
    status = "RUNNING" if decision == "accept" else "REJECTED"
    with connect() as c:
        row = c.execute("UPDATE s3_runs SET status = %s, reviewer = %s WHERE id = %s AND status = 'REVIEW_REQUESTED' "
                        "RETURNING id", (status, reviewer, run_id)).fetchone()
    return row is not None


def count_runs():
    with connect() as c:
        return c.execute("SELECT count(*) AS n FROM s3_runs").fetchone()["n"]


if config.DB_SETUP:      # off for the least-privilege app login in Azure (the deploy script creates tables)
    setup()
