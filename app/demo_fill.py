"""Ticket 20: fill the system with realistic traffic before a demo, so staff see a real queue.

Sends the 12 answer-key claims (docs/S1_TEST_CASES.md, group A: 12 different customers) through the same
workflow a live claim uses. By the answer key, cases 7-11 end up waiting for staff; the rest finish on their own.
Rerun-safe: each claim has a fixed Idempotency-Key, so a second run adds nothing.
Run: python -m app.demo_fill   (uses DATABASE_URL and AI_MODE like the app; infra/deploy.sh runs it on Azure)
"""
import uuid

from app import db, workflow
from evals.runner import A_CASES


def fill():
    for case in sorted(A_CASES):
        customer, message = A_CASES[case][0], A_CASES[case][1]
        run_id, created = db.create_run(str(uuid.uuid4()), f"demo-fill-case-{case}", customer, message)
        if created:
            workflow.run(run_id, customer, message)
    return len(A_CASES)


if __name__ == "__main__":
    print(f"filled {fill()} claims")
