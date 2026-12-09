"""S3 API (spec "API"), served by app/s3_main.py. On Azure every call is behind Microsoft sign-in."""
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import config
from app.s3agent import agent, store


@asynccontextmanager
async def lifespan(_app):
    """App start = restart: in-progress runs end FAILED. FastAPI merges a router's lifespan into the app's."""
    store.fail_in_progress()
    yield


router = APIRouter(tags=["S3 code agent"], lifespan=lifespan)


def signed_in(principal: Optional[str] = Header(None, alias="X-MS-CLIENT-PRINCIPAL-NAME", max_length=256)):
    """Azure: the platform's sign-in header must be there. Local mode: open."""
    if config.AUTH_MODE == "azure" and not principal:
        raise HTTPException(401, "sign in with Microsoft")
    return principal


def reviewer_identity(reviewer: Optional[str] = Header(None, alias="Reviewer", min_length=1, max_length=100),
                      principal: Optional[str] = Header(None, alias="X-MS-CLIENT-PRINCIPAL-NAME", max_length=256)):
    """Who reviews (as S1 staff_identity). Azure: only the platform's sign-in header counts; locally: typed header."""
    if config.AUTH_MODE == "azure":
        if not principal:
            raise HTTPException(401, "sign in with Microsoft to review")
        return principal
    if not reviewer:
        raise HTTPException(422, "Reviewer header required (local mode)")
    return reviewer


class CodeChange(BaseModel):
    request: str = Field(min_length=1, max_length=4000)   # 4000 = config, no source


@router.post("/code-changes", status_code=202)
def submit(body: CodeChange, background: BackgroundTasks,
           idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=200),
           _=Depends(signed_in)):
    run_id, created = store.create_run(str(uuid.uuid4()), idempotency_key, body.request)
    if created:       # a repeated key returns the first run and starts nothing new
        background.add_task(agent.run, run_id, body.request)
    return {"run_id": run_id}


@router.get("/code-changes/{run_id}")
def status(run_id: uuid.UUID, _=Depends(signed_in)):
    r = store.get_run(str(run_id))
    if r is None:
        raise HTTPException(404, "unknown run id")
    return {"run_id": str(r["id"]), "status": r["status"], "reason": r["reason"], "request": r["request"],
            "criteria": r["criteria"] or [], "findings": r["findings"] or {}, "plan": r["plan"] or {},
            "diff": r["diff"] or "", "checks": r["checks"] or {}, "summary": r["summary"] or "",
            "risks": r["risks"] or [], "reviewer": r["reviewer"], "branch": r["branch"],
            "has_frame": bool(r["frame_path"]), "events": store.events(str(run_id)), "cost": store.cost(str(run_id))}


class ReviewDecision(BaseModel):
    decision: Literal["accept", "reject"]


@router.post("/code-changes/{run_id}/review")
def review(run_id: uuid.UUID, body: ReviewDecision, reviewer=Depends(reviewer_identity)):
    """Accept -> wrap-up (NOW.md + commit on s3/<run-id>); reject -> nothing committed. Only a REVIEW_REQUESTED run."""
    rid = str(run_id)
    if store.get_run(rid) is None:
        raise HTTPException(404, "unknown run id")
    if not store.claim_review(rid, body.decision, reviewer):
        raise HTTPException(409, "run is not waiting for review")
    store.event(rid, "review", "step", "review_decision", {"decision": body.decision, "reviewer": reviewer},
                result=f"{body.decision} by {reviewer}")
    if body.decision == "accept":
        agent.wrap_up(rid, reviewer)
    r = store.get_run(rid)
    return {"run_id": rid, "status": r["status"], "branch": r["branch"], "reason": r["reason"]}


@router.get("/code-changes/{run_id}/frame.png")
def frame(run_id: uuid.UUID, _=Depends(signed_in)):
    r = store.get_run(str(run_id))
    if r is None or not r["frame_path"] or not Path(r["frame_path"]).is_file():
        raise HTTPException(404, "no preview frame for this run")
    return FileResponse(r["frame_path"], media_type="image/png")
