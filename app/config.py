"""Settings. Values marked 'config, no source' are our own choice (spec Implementation Decisions)."""
import os
import tempfile
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()   # .env holds OPENROUTER_API_KEY (never committed; template: .env.example)

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://refunds:refunds@localhost:5433/refunds")

# Fake clock (test switch): the answer key fixes the time so 'day 5' etc. stay true.
NOW = datetime.fromisoformat(os.environ.get("CLOCK_NOW", "2026-12-09T09:00:00+00:00"))

CLOCK_OFFSET_HOURS = float(os.environ.get("CLOCK_OFFSET_HOURS", "0"))  # test switch: move the fake clock forward (case 13)


def now():
    from datetime import timedelta
    return NOW + timedelta(hours=CLOCK_OFFSET_HOURS)


# Who is staff (ticket 20). "local": the typed Staff-Id header (tests, laptop). "azure": only the identity that
# Container Apps sign-in injects (X-MS-CLIENT-PRINCIPAL-NAME); Microsoft: "External requests aren't allowed to set
# these headers" (learn.microsoft.com/azure/container-apps/authentication). The deploy script sets "azure".
AUTH_MODE = os.environ.get("AUTH_MODE", "local")

# Ticket 18: in Azure the app's own database user may not create tables (least privilege, REQUIREMENTS D2),
# so the deploy script creates LangGraph's tables as admin and the app runs with DB_SETUP=0.
DB_SETUP = os.environ.get("DB_SETUP", "1") == "1"

REVIEW_HOURS = 48  # config, no source

CREDIT_LIMIT = 1000.0  # NZD; R4 "management approval is required for claims over $1,000"
RESTOCK_FEE = 0.25     # change of mind only; R9 "up to 25%" (using the cap = config choice)

# Test-only "stage crew" switch: the app dies just before this step. None = normal.
CRASH_BEFORE_STEP = os.environ.get("CRASH_BEFORE_STEP") or None
# Test-only: the app dies right after the credit service booked the credit (ticket 07).
CRASH_AFTER_CREDIT_CALL = os.environ.get("CRASH_AFTER_CREDIT_CALL") == "1"

# Credit calls (AWS Builders' Library "Timeouts, retries and backoff with jitter")
CREDIT_ATTEMPTS = 3
CREDIT_TIMEOUT_SECONDS = 10
BACKOFF_BASE_SECONDS = float(os.environ.get("BACKOFF_BASE_SECONDS", "1"))  # waits ~1s, then ~2s
# AI gateway (ticket 08). "stub" = LiteLLM mock answers, no network; "real" = OpenRouter (needs the key).
AI_MODE = os.environ.get("AI_MODE", "stub")
# Model per task (PDF C2: models in config). cheap + strong OpenAI pair via OpenRouter; both offer
# tools + structured outputs on OpenRouter's model list (checked 2026-12-08).
# Ticket 15 (PDF L4-L6): two named sets, same prompts and cases, only the models differ.
# baseline = strong model on every step; optimized = task routing, cheap model for investigate + reply.
# The judge stays the same in both so its scores compare.
# S3 code agent: one model on every step. gpt-6.1-sol: highest Artificial Analysis Coding Agent Index of the
# mid-price OpenAI models (52-54; 6.2 Sol 49, 6.1 Terra 48), and OpenAI's Terra launch post says "for the most
# complex coding tasks, GPT-6.1 Sol and GPT-6 Astra remain the better choice". $2/$10 per M on OpenRouter
# (2026-12-09); Astra is $8-10/$40-50. gpt-4o and gpt-4.1, tried first, ran out of tool calls (S3_FAILURE_LOG F3).
S3_MODEL = os.environ.get("S3_MODEL", "openrouter/openai/gpt-6.1-sol")
# S3 eval grader (evals/s3_judge.py): another model family than the agent ("evaluate with a different model",
# https://platform.claude.com/docs/en/test-and-evaluate/develop-tests) and a capable one ("Use the most capable
# model to grade if you can", https://developers.openai.com/api/docs/guides/evaluation-best-practices).
S3_JUDGE_MODEL = os.environ.get("S3_JUDGE_MODEL", "openrouter/anthropic/claude-opus-5.5")
MODEL_SETS = {
    "baseline": {"investigate": "openrouter/openai/gpt-4o", "reply": "openrouter/openai/gpt-4o",
                 "judge": "openrouter/openai/gpt-4o", "s3": S3_MODEL,
                 "s3_judge": S3_JUDGE_MODEL},
    "optimized": {"investigate": "openrouter/openai/gpt-4o-mini", "reply": "openrouter/openai/gpt-4o-mini",
                  "judge": "openrouter/openai/gpt-4o", "s3": S3_MODEL,
                 "s3_judge": S3_JUDGE_MODEL},
}
MODEL_SET = os.environ.get("MODEL_SET", "optimized")
MODELS = dict(MODEL_SETS[MODEL_SET])
# USD per token (input, output), from https://openrouter.ai/api/v1/models on 2026-12-08.
# LiteLLM's own price list has no entry for these OpenRouter ids, so we register them.
MODEL_PRICES = {
    "openrouter/openai/gpt-4o-mini": (0.15e-6, 0.60e-6),
    "openrouter/openai/gpt-4o": (2.50e-6, 10.00e-6),
    "openrouter/openai/gpt-4.1": (2.00e-6, 8.00e-6),
    "openrouter/openai/gpt-6.1-terra": (1.00e-6, 5.00e-6),
    "openrouter/openai/gpt-6.1-sol": (2.00e-6, 10.00e-6),
    "openrouter/anthropic/claude-opus-5.5": (4.00e-6, 20.00e-6),     # same list, 2026-12-09
}
AI_ATTEMPTS = 3            # AWS Builders' Library: retry with backoff + jitter
# Investigator budgets (spec story 32; IBM harness video): stop a runaway loop, then abstain -> human.
TOOL_CALL_BUDGET = 6               # spec config value, no source
INVESTIGATE_TOKEN_BUDGET = 20000   # config, no source: about 10x one normal investigation
AI_TIMEOUT_SECONDS = 10    # config, no source
AI_DOWN_TIMES = int(os.environ.get("AI_DOWN_TIMES", "0"))   # test switch: 0 up / N / -1 always

# Test-only switch for the fake credit service: 0 = up, N = down N times, -1 = always down
CREDIT_DOWN_TIMES = int(os.environ.get("CREDIT_DOWN_TIMES", "0"))

# ---- S3 code agent (docs/specs/S3_SPEC.md) ----
S3_FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "s3_fixture")
S3_WORK_ROOT = os.environ.get("S3_WORK_ROOT") or os.path.join(tempfile.gettempdir(), "s3")   # spec: /tmp/s3/<run-id>
S3_MAX_TOOL_CALLS = int(os.environ.get("S3_MAX_TOOL_CALLS", "12"))   # per step; config, no source
S3_CMD_TIMEOUT_SECONDS = int(os.environ.get("S3_CMD_TIMEOUT_SECONDS", "120"))  # config, no source: tests ~4 s
S3_AI_TIMEOUT_SECONDS = int(os.environ.get("S3_AI_TIMEOUT_SECONDS", "120"))  # config, no source: writing a module takes longer than a 10 s reply
S3_READ_MAX_LINES = 400   # read_file lines per call; config, no source (renderer is 1314 lines)
