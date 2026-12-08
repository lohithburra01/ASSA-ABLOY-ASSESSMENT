"""Background worker. On startup it carries on every run the last process left unfinished.

Then, every few seconds, it expires reviews nobody decided within 48h (PDF S1.7).
Note: this assumes one app instance; with several replicas each run would need a lock (ticket 15 notes).
"""
import time

from app import config, db, logs, replies, workflow

EXPIRY_CHECK_SECONDS = 5  # config, no source

log = logs.log   # JSON lines with run_id (ticket 12)


def resume_unfinished():
    for run_id in db.unfinished_runs():
        with logs.run_context(run_id):
            try:
                workflow.resume(run_id)
            except Exception:
                log.exception("resume failed")


def expire_reviews():
    ids = db.expire_reviews(config.now())
    for run_id in ids:          # expiry happens outside the graph, so the reply is written here
        with logs.run_context(run_id):
            try:
                replies.write(run_id)
            except Exception:
                log.exception("reply failed")
    return ids


def loop():
    resume_unfinished()
    while True:
        try:
            expire_reviews()
        except Exception:
            log.exception("expiry pass failed")
        time.sleep(EXPIRY_CHECK_SECONDS)
