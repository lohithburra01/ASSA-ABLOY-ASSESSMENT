"""S3 code agent as its own app (spec "API"): only the S3 routes, no S1 routes and no S1 worker.

Run: `python -m uvicorn app.s3_main:app`. In Azure it is its own Container App (infra/deploy_s3.sh),
separate from S1's app, database and resources. On Azure every call is behind Microsoft sign-in.
"""
from typing import Optional

from fastapi import FastAPI, Header

from app import config, logs
from app.s3agent import api as s3_api

logs.start_app_insights()   # on only in Azure, where the connection string is set

app = FastAPI(title="S3 code and test agent")
app.include_router(s3_api.router)


@app.get("/me")
def me(principal: Optional[str] = Header(None, alias="X-MS-CLIENT-PRINCIPAL-NAME", max_length=256)):
    """Who the platform signed in (Azure); lets the CLI check its token before posting a request."""
    return {"mode": config.AUTH_MODE, "name": principal if config.AUTH_MODE == "azure" else None}
