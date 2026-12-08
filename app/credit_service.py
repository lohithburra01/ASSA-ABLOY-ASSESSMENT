"""Fake credit service and the client that calls it with retries (PDF S1.5, S1.Q2).

The fake stands in for ASSA ABLOY's finance system. It has a test switch, config.CREDIT_DOWN_TIMES:
0 = up, N = down for the first N calls, -1 = always down.

Idempotency: the run id is the credit's key. The service books a key once; the same key again
returns the first credit (Stripe-style idempotency keys). So a retry or a resume can't credit twice.
"""
import random
import time

from app import config, db


class CreditServiceDown(Exception):
    """The service didn't answer (down or timed out). Worth retrying."""


calls = 0          # how many times the fake was called (tests read this)
_failed = 0


def reset():
    global calls, _failed
    calls = _failed = 0


def fake_credit(key: str, amount: float, timeout: float) -> float:
    """One call to the fake service. A real HTTP client would pass `timeout` to the request."""
    global calls, _failed
    calls += 1
    down = config.CREDIT_DOWN_TIMES
    if down == -1 or _failed < down:
        _failed += 1
        raise CreditServiceDown("credit service down")
    return db.book_credit(key, amount)   # same key again -> the amount booked the first time


def credit_with_retries(run_id: str, amount: float, on_retry) -> float:
    """Up to config.CREDIT_ATTEMPTS calls. Between them, wait with exponential backoff and full jitter
    (AWS Builders' Library, 'Timeouts, retries and backoff with jitter'). Raises CreditServiceDown at the end.
    on_retry(attempt, error, wait) is called after each failed attempt that will be retried."""
    for attempt in range(1, config.CREDIT_ATTEMPTS + 1):
        try:
            return fake_credit(run_id, amount, timeout=config.CREDIT_TIMEOUT_SECONDS)
        except CreditServiceDown as e:
            if attempt == config.CREDIT_ATTEMPTS:
                raise
            wait = random.uniform(0, config.BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))  # ~1s, then ~2s
            on_retry(attempt, e, wait)
            time.sleep(wait)
