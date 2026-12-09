"""Run workspace (spec "Run workspace"): each run works in its own git copy of s3_fixture/.

The copy and every git command are done by code, never by the AI.
"""
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

from app import config
from app.s3agent import tools

IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", ".ruff_cache", "*.mp4")
GIT_ID = ["-c", "user.name=s3-agent", "-c", "user.email=s3-agent@localhost"]


def path(run_id) -> Path:
    return Path(config.S3_WORK_ROOT) / str(run_id)


def _git(ws, *args):
    return subprocess.run(["git", *GIT_ID, *args], cwd=ws, capture_output=True, text=True, check=True).stdout


def remove(ws):
    """Delete a workspace. Git marks its object files read-only, which Windows refuses to delete as-is."""
    def _writable(fn, p, _):
        os.chmod(p, stat.S_IWRITE)
        fn(p)
    if Path(ws).exists():
        shutil.rmtree(ws, onerror=_writable)


def create(run_id) -> Path:
    ws = path(run_id)
    remove(ws)
    shutil.copytree(config.S3_FIXTURE, ws, ignore=IGNORE)
    _git(ws, "init", "-q", "-b", "main")
    exclude = ["__pycache__/", ".pytest_cache/", ".ruff_cache/", "*.mp4", "*.png"]   # run output, not code
    (ws / ".git" / "info" / "exclude").write_text("\n".join(exclude) + "\n")
    _git(ws, "add", "-A")
    _git(ws, "commit", "-q", "-m", "initial copy of s3_fixture")
    # lint baseline of the untouched copy: a change must not add findings
    found, _ = tools.lint_findings(ws)
    (ws / ".git" / "s3_lint_baseline").write_text(json.dumps(found or []))
    return ws


def diff(ws) -> str:
    """Everything the run changed since the initial copy, new files included."""
    _git(ws, "add", "-A", "--intent-to-add")
    return _git(ws, "diff")


def commit_on_branch(ws, branch, message) -> str:
    """Wrap-up: everything the run changed becomes one commit on a new branch. Returns the commit id."""
    _git(ws, "checkout", "-q", "-b", branch)
    _git(ws, "add", "-A")
    _git(ws, "commit", "-q", "-m", message)
    return _git(ws, "rev-parse", "HEAD").strip()
