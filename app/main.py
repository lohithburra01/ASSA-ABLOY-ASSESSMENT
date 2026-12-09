"""Request API: submit a return / warranty claim (ASSA ABLOY NZ), read its status. Open http://localhost:8000/docs to click through."""
import threading
import unicodedata
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal, Optional

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, StringConstraints

from app import config, db, logs, worker, workflow
from app.s3agent import api as s3_api

logs.start_app_insights()   # ticket 18: on only in Azure, where the connection string is set


@asynccontextmanager
async def lifespan(app):
    # on startup, carry on half-done runs (ticket 03); then keep expiring old reviews (ticket 04).
    threading.Thread(target=worker.loop, daemon=True).start()
    yield


app = FastAPI(title="Returns (SGR) and warranty claims, ASSA ABLOY NZ (S1)", lifespan=lifespan)
app.include_router(s3_api.router)   # S3 code agent (docs/specs/S3_SPEC.md "API")


class RefundRequest(BaseModel):
    customer_id: str = Field(min_length=1, max_length=50)
    message: str = Field(min_length=1, max_length=2000)  # 2000 = config, no source (spec)
    order_ref: Optional[str] = None   # PO or invoice number, if the customer gives one


@app.post("/refund-requests", status_code=202)
def submit(req: RefundRequest, background: BackgroundTasks,
           idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=200)):
    run_id, created = db.create_run(str(uuid.uuid4()), idempotency_key, req.customer_id, req.message)
    if created:  # a repeated key returns the first run and starts nothing new
        background.add_task(workflow.run, run_id, req.customer_id, req.message)
    return {"run_id": run_id}


def staff_identity(staff_id: Optional[str] = Header(None, alias="Staff-Id", min_length=1, max_length=50),
                   principal: Optional[str] = Header(None, alias="X-MS-CLIENT-PRINCIPAL-NAME", max_length=256)):
    """Who is acting as staff. On Azure only the platform's sign-in header counts; a typed Staff-Id is ignored."""
    if config.AUTH_MODE == "azure":
        if not principal:
            raise HTTPException(401, "sign in with Microsoft to act as staff")
        return principal
    if not staff_id:
        raise HTTPException(422, "Staff-Id header required (local mode)")
    return staff_id


def staff_reader(principal: Optional[str] = Header(None, alias="X-MS-CLIENT-PRINCIPAL-NAME", max_length=256)):
    """Staff-only reads (queue, full status): signed in on Azure; open in local mode."""
    if config.AUTH_MODE == "azure" and not principal:
        raise HTTPException(401, "sign in with Microsoft to see staff data")


class StaffDecision(BaseModel):
    action: Literal["credit", "reject", "repair_replace"]
    # Why staff decided, 1-2 lines (ServiceNow: an incident can't be resolved without "Resolution notes").
    # Kept for staff and the audit trail; never sent to the customer. Length limits: config, no source.
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)]


@app.post("/refund-requests/{run_id}/decision", status_code=202)
def staff_decision(run_id: uuid.UUID, body: StaffDecision, background: BackgroundTasks,
                   staff_id: str = Depends(staff_identity)):
    if db.get_run(str(run_id)) is None:
        raise HTTPException(404, "unknown run id")
    if not db.claim_review(str(run_id), body.action, staff_id, body.note):
        raise HTTPException(409, "run is not waiting for a staff decision, or (credit) the code verified no amount")
    background.add_task(workflow.resume, str(run_id))
    return {"run_id": str(run_id), "action": body.action}


# ---- ticket 20: demo dashboard ----------------------------------------------------------------
DASHBOARD = Path(__file__).resolve().parent / "dashboard"
# Only the app's own files may load or run (OWASP CSP cheat sheet); no inline script or style.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


def _page_file(name, media_type):
    # no-cache: the browser checks the ETag before reusing a copy, so a deploy never leaves old JS running
    # (MDN "HTTP caching": without Cache-Control browsers guess freshness from Last-Modified).
    return FileResponse(DASHBOARD / name, media_type=media_type,
                        headers={"Content-Security-Policy": CSP, "Cache-Control": "no-cache"})


@app.get("/dashboard", include_in_schema=False)
def dashboard_page():
    return _page_file("index.html", "text/html")


@app.get("/dashboard/app.js", include_in_schema=False)
def dashboard_js():
    return _page_file("app.js", "text/javascript")


@app.get("/dashboard/app.css", include_in_schema=False)
def dashboard_css():
    return _page_file("app.css", "text/css")


@app.get("/me")
def me(principal: Optional[str] = Header(None, alias="X-MS-CLIENT-PRINCIPAL-NAME", max_length=256)):
    """Who is using the page. Reads the identity Container Apps injects; its own /.auth/me needs a token store."""
    return {"mode": config.AUTH_MODE, "name": principal if config.AUTH_MODE == "azure" else None}


@app.get("/dashboard/data")
def dashboard_data():
    from app import dashboard_data as dd
    return dd.data()


@app.get("/staff/queue")
def staff_queue(_=Depends(staff_reader)):
    return [{"run_id": str(r["id"]), "customer_id": r["customer_id"], "customer_name": r["customer_name"],
             "message": r["message"], "ai_summary": r["ai_summary"],
             "row": r["outcome_row"], "source": r["outcome_source"],
             "credit_nzd": float(r["verified_amount"]) if r["verified_amount"] is not None else None,
             "waiting_since": r["created_at"].isoformat(),
             "review_deadline": r["review_deadline"].isoformat() if r["review_deadline"] else None,
             "earlier_claims": [{"sgr_number": e["sgr_number"], "state": e["state"], "date": e["created_at"].isoformat(),
                                 "credit_nzd": float(e["amount"]) if e["amount"] is not None else None}
                                for e in db.earlier_claims(str(r["id"]))]}
            for r in db.waiting_runs()]


# Plain words for customers (spec Implementation Decisions; code mapping, config, no source).
CUSTOMER_STATUS = {
    "AWAITING_REVIEW": "Our team is reviewing your claim",
    "REFUNDED": "Approved: credit issued",
    "CLOSED_REPAIR_REPLACE": "Approved: we'll repair or replace it",
    "REJECTED": "Declined", "REJECTED_INVALID": "Declined",       # the reply says why
    "FAILED": "We couldn't complete this automatically; our team will contact you",
    "EXPIRED": "We couldn't complete this automatically; our team will contact you",
}


def _customer_safe(run):
    """Only what a customer may see (story 32): built here so internal data never reaches the customer side."""
    credited = run["sgr_number"] is not None
    return {"run_id": str(run["id"]),
            "status": CUSTOMER_STATUS.get(run["state"], "We're checking your claim"),
            "sgr_number": run["sgr_number"],
            "credit_nzd": float(run["outcome_amount"]) if credited and run["outcome_amount"] is not None else None,
            "reply": run["reply"]}


@app.get("/refund-requests/{run_id}/customer")
def customer_view(run_id: uuid.UUID):
    found = db.get_run(str(run_id))
    if found is None:
        raise HTTPException(404, "unknown run id")
    return _customer_safe(found[0])


@app.get("/customers/{customer_id}/claims")
def my_claims(customer_id: str):
    """The customer's own claims ("My claims"). Demo: the customer picker stands in for a customer login."""
    return [{**_customer_safe(r), "message": r["message"], "sent": r["created_at"].isoformat()}
            for r in db.all_runs(customer_id)]


@app.get("/staff/claims")
def staff_all_claims(_=Depends(staff_reader)):
    """Staff "All claims": every customer, newest first (Jira Service Management agent-queue pattern)."""
    return [{"run_id": str(r["id"]), "customer_id": r["customer_id"], "customer_name": r["customer_name"],
             "message": r["message"], "state": r["state"], "row": r["outcome_row"], "source": r["outcome_source"],
             "sgr_number": r["sgr_number"], "sent": r["created_at"].isoformat()}
            for r in db.all_runs()]


# ---- trust ticket 06: staff decisions export ----------------------------------------------------
_MD_INLINE = str.maketrans({ch: "\\" + ch for ch in "\\`*_[]<>"})


def _md_text(text):
    """Customer / AI / staff text as one inert Markdown line: control characters and line breaks become spaces,
    inline markup characters get a backslash (CommonMark spec, "Backslash escapes")."""
    text = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in (text or ""))
    return " ".join(text.split()).translate(_MD_INLINE) or "(none)"


def _decision_md(r):
    when = r["reviewed_at"].strftime("%Y-%m-%d %H:%M UTC") if r["reviewed_at"] else "unknown"
    out = [f"## {when} · {r['customer_id']} · {r['review_action']}", "",
           f"- **Claim:** `{r['id']}` (sent {r['created_at'].strftime('%Y-%m-%d %H:%M UTC')}, now {r['state']})",
           f"- **Customer:** {r['customer_id']} {_md_text(r['customer_name'])}",
           f"- **Message:** {_md_text(r['message'])}",
           f"- **AI summary:** {_md_text(r['ai_summary'])}",
           f"- **Sent to staff by:** row {r['staff_row']} ({_md_text(r['staff_source'])}): {_md_text(r['staff_reason'])}",
           "- **Code's checks:**"]
    out += [f"  {i}. Row {c['row']}: {_md_text(c['question'])} → {_md_text(c['value'])}: **{c['answer']}** "
            f"({_md_text(c['source'])})" for i, c in enumerate(r["checks"] or [], 1)] or ["  (none recorded)"]
    out += [f"- **Staff action:** {r['review_action']}",
            f"- **Note:** {_md_text(r['review_note'])}",
            f"- **Decided by:** {_md_text(r['reviewed_by'])}", ""]
    return out


@app.get("/staff/decisions.md")
def staff_decisions_md(_=Depends(staff_reader)):
    """Every staff decision in one file, newest first: the data a later learning loop would read."""
    rows = db.staff_decisions()
    lines = ["# Staff decisions, ASSA ABLOY NZ returns and warranty claims", "",
             f"{len(rows)} staff decision(s), newest first. Internal: staff and audit only.", ""]
    for r in rows:
        lines += _decision_md(r)
    return Response("\n".join(lines), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="staff-decisions.md"'})


@app.get("/refund-requests/{run_id}")
def status(run_id: uuid.UUID, _=Depends(staff_reader)):
    found = db.get_run(str(run_id))
    if found is None:
        raise HTTPException(404, "unknown run id")
    run, history = found
    outcome = None
    if run["outcome_row"] is not None:
        outcome = {"row": run["outcome_row"], "source": run["outcome_source"],
                   "sgr_number": run["sgr_number"],
                   "credit_nzd": float(run["outcome_amount"]) if run["outcome_amount"] is not None else None}
    return {"run_id": str(run["id"]), "state": run["state"], "outcome": outcome,
            "ai_usage": db.ai_usage(str(run["id"])), "ai_summary": run["ai_summary"], "reply": run["reply"],
            "checks": run["checks"] or [],
            "review": ({"action": run["review_action"], "by": run["reviewed_by"], "note": run["review_note"]}
                       if run["review_action"] else None),
            "history": [{**h, "time": h["time"].isoformat()} for h in history]}
