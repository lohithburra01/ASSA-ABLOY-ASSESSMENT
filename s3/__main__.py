"""S3 CLI (spec "CLI"): `python -m s3` (a `>` prompt), `python -m s3 "<request>"` or `python -m s3 @request.md`.

Posts the request to the S3 API, prints each step and tool call as it happens, then the review block.
On REVIEW_REQUESTED it saves and opens the preview frame and asks `accept? y/n`; `show <run-id>` reprints a run.
Base URL: env S3_BASE_URL (default: the local server on port 8001). Local mode sends the OS user as `Reviewer`;
on Azure the server takes the reviewer from Microsoft sign-in instead: with env S3_SCOPE set (printed by
infra/deploy_s3.sh) the CLI asks the signed-in Azure CLI for an access token to that scope and sends it as
`Authorization: Bearer` (learn.microsoft.com/cli/azure/account#az-account-get-access-token). No token is stored.
"""
import argparse
import getpass
import os
import shutil
import subprocess
import sys
import time
import uuid

import httpx

BASE_URL = os.environ.get("S3_BASE_URL", "http://localhost:8001")
SCOPE = os.environ.get("S3_SCOPE")
FAILED_OUTPUT_LINES = 15   # config, no source
MAX_WAIT_SECONDS = 600     # config, no source: the spec's target is well inside 5 minutes
HTTP_TIMEOUT_SECONDS = 120  # config, no source: a busy small Azure replica answered a status call in 62 s (2026-12-09)


def bearer_headers(scope, run=subprocess.run):
    """{} locally; on Azure an Entra access token from `az account get-access-token --scope <scope>`."""
    if not scope:
        return {}
    az = shutil.which("az") or "az"   # az.cmd on Windows
    r = run([az, "account", "get-access-token", "--scope", scope, "--query", "accessToken", "-o", "tsv"],
            capture_output=True, text=True, check=False)
    if r.returncode != 0 or not r.stdout.strip():
        raise SystemExit(f"could not get a sign-in token (run `az login`): {r.stderr.strip()[:300]}")
    return {"Authorization": f"Bearer {r.stdout.strip()}"}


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
    proof = {p["criterion"]: p["test"] for p in (s.get("plan") or {}).get("test_per_criterion", [])}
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
    if s.get("reviewer"):
        print(f"\nReviewer: {s['reviewer']}")
    if s.get("branch"):
        print(f"Committed on branch {s['branch']}")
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


def _open(path):
    if hasattr(os, "startfile"):
        os.startfile(path)            # Windows: the default image viewer
    else:
        import webbrowser
        webbrowser.open(f"file://{os.path.abspath(path)}")


def review(client, s, ask, open_file):
    """Save + open the frame, ask accept y/n, send the decision. Returns the run's status afterwards."""
    run_id = s["run_id"]
    if s.get("has_frame"):
        path = f"s3_preview_{run_id}.png"
        with open(path, "wb") as f:
            f.write(client.get(f"/code-changes/{run_id}/frame.png").raise_for_status().content)
        print(f"\nPreview frame: {path}")
        open_file(path)
    answer = ""
    while answer not in ("y", "n"):
        answer = ask("accept? y/n ").strip().lower()
    r = client.post(f"/code-changes/{run_id}/review", json={"decision": "accept" if answer == "y" else "reject"},
                    headers={"Reviewer": getpass.getuser()}).raise_for_status().json()
    print(f"=== {r['status']} ===")
    if r.get("branch"):
        print(f"Committed on branch {r['branch']}")
    if r.get("reason"):
        print(f"Reason: {r['reason']}")
    return r["status"]


def run_request(client, text, poll_seconds, ask, open_file):
    """One request: post it, follow the steps, print the review block, ask accept y/n. Returns the end status."""
    if text.startswith("@"):
        with open(text[1:], encoding="utf-8") as f:
            text = f.read()
    r = client.post("/code-changes", json={"request": text}, headers={"Idempotency-Key": str(uuid.uuid4())})
    r.raise_for_status()
    run_id = r.json()["run_id"]
    print(f"run {run_id}")
    s = follow(client, run_id, poll_seconds)
    _print_review(s)
    return review(client, s, ask, open_file) if s["status"] == "REVIEW_REQUESTED" else s["status"]


def prompt_loop(client, poll_seconds, ask, open_file):
    """`python -m s3` with no request: a `>` prompt; each line is one request (a fresh run); empty line quits."""
    try:
        name = client.get("/me").raise_for_status().json().get("name")
    except httpx.HTTPError:
        name = None
    where = "Azure" if SCOPE else BASE_URL
    print(f"S3 code agent ({where})" + (f" - signed in as {name}" if name else ""))
    print("Type a change request. Empty line to quit.")
    while True:
        try:
            text = ask("> ").strip()
        except (EOFError, KeyboardInterrupt):
            text = ""
        if not text:
            return 0
        run_request(client, text, poll_seconds, ask, open_file)
        print()


def main(argv=None, client=None, poll_seconds=1.0, ask=input, open_file=_open):
    p = argparse.ArgumentParser(prog="python -m s3", description="Ask the S3 code agent for a change.")
    p.add_argument("request", nargs="*",
                   help='the request text, @file.md, or "show <run-id>"; none opens a prompt')
    a = p.parse_args(argv)
    client = client or httpx.Client(base_url=BASE_URL, timeout=HTTP_TIMEOUT_SECONDS, headers=bearer_headers(SCOPE))

    if not a.request:
        return prompt_loop(client, poll_seconds, ask, open_file)
    if a.request[0] == "show" and len(a.request) == 2:
        s = follow(client, a.request[1], poll_seconds)
        _print_review(s)
        status = review(client, s, ask, open_file) if s["status"] == "REVIEW_REQUESTED" else s["status"]
    else:
        status = run_request(client, " ".join(a.request), poll_seconds, ask, open_file)
    return 0 if status in ("ACCEPTED", "REJECTED") else 1


if __name__ == "__main__":
    sys.exit(main())
