"""S3 CLI (spec "CLI"): `python -m s3 "<request>"` or `python -m s3 @request.md`.

Posts the request to the S3 API, prints each step and tool call as it happens, then the review block.
Base URL: env S3_BASE_URL (default: the local server on port 8001).
"""
import argparse
import os
import sys
import time
import uuid

import httpx

BASE_URL = os.environ.get("S3_BASE_URL", "http://localhost:8001")
FAILED_OUTPUT_LINES = 15   # config, no source
MAX_WAIT_SECONDS = 600     # config, no source: the spec's target is well inside 5 minutes


def _short(text, n=100):
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    return line[:n] + ("..." if len(line) > n else "")


def _print_event(e):
    if e["kind"] == "step":
        print(f"[{e['name']}] {_short(e['result'])}  ({e['duration_ms']} ms)")
    else:
        args = ", ".join(f"{k}={str(v)[:40]!r}" for k, v in e["args"].items())
        flag = "  BLOCKED" if e["blocked"] else ""
        print(f"    [{e['step']}] {e['name']}({args}) -> {_short(e['result'], 80)}{flag}")


def _print_review(s):
    print(f"\n=== {s['status']} ===")
    if s.get("reason"):
        print(f"Reason: {s['reason']}")
    print(f"Request: {s['request']}")
    if s["summary"]:
        print(f"\nSummary: {s['summary']}")
    print("\nCriteria:")
    proof = (s.get("plan") or {}).get("test_per_criterion", {})
    for c in s["criteria"]:
        print(f"  - {c}" + (f"   [proof: {proof[c]}]" if c in proof else ""))
    if s["risks"]:
        print("\nRisks:")
        for r in s["risks"]:
            print(f"  - {r}")
    for name, c in (s.get("checks") or {}).items():
        print(f"\nCheck {name}: {'passed' if c.get('passed') else 'FAILED'}")
        lines = (c.get("output") or "").strip().splitlines()
        shown = lines[-FAILED_OUTPUT_LINES:] if not c.get("passed") else lines[-1:]   # failures shown, not hidden
        for line in shown:
            print("  " + line[:200])
    if s["diff"]:
        print("\nDiff:\n" + s["diff"])
    cost = s.get("cost", {})
    print(f"AI: {cost.get('ai_calls', 0)} calls, {cost.get('prompt_tokens', 0)}+{cost.get('completion_tokens', 0)} "
          f"tokens, ${cost.get('cost_usd', 0):.4f}")


def follow(client, run_id, poll_seconds=1.0):
    """Print new events until the run leaves RUNNING. Returns the final status body."""
    seen, deadline = 0, time.monotonic() + MAX_WAIT_SECONDS
    while True:
        s = client.get(f"/code-changes/{run_id}").raise_for_status().json()
        for e in s["events"][seen:]:
            _print_event(e)
        seen = len(s["events"])
        if s["status"] != "RUNNING" or time.monotonic() > deadline:
            return s
        time.sleep(poll_seconds)


def main(argv=None, client=None, poll_seconds=1.0):
    p = argparse.ArgumentParser(prog="python -m s3", description="Ask the S3 code agent for a change.")
    p.add_argument("request", nargs="+", help='the request text, @file.md, or "show <run-id>"')
    a = p.parse_args(argv)
    client = client or httpx.Client(base_url=BASE_URL, timeout=30)

    if a.request[0] == "show" and len(a.request) == 2:
        s = follow(client, a.request[1], poll_seconds)
    else:
        text = " ".join(a.request)
        if text.startswith("@"):
            with open(text[1:], encoding="utf-8") as f:
                text = f.read()
        r = client.post("/code-changes", json={"request": text}, headers={"Idempotency-Key": str(uuid.uuid4())})
        r.raise_for_status()
        run_id = r.json()["run_id"]
        print(f"run {run_id}")
        s = follow(client, run_id, poll_seconds)
    _print_review(s)
    return 0 if s["status"] == "REVIEW_REQUESTED" else 1


if __name__ == "__main__":
    sys.exit(main())
