"""S3 API on the S1 app (spec "API"). On Azure every call is behind Microsoft sign-in."""
import uuid
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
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
            "risks": r["risks"] or [], "events": store.events(str(run_id)), "cost": store.cost(str(run_id))}
