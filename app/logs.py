"""Run-id logs (ticket 12; spec story 46; PDF C9, D4).

One JSON line per event on stdout, each with run_id, so one claim can be followed end to end:
locally `python -m uvicorn ... | findstr <run_id>`. In Azure (ticket 18) the same events also go to
Application Insights through the Azure Monitor OpenTelemetry distro (Microsoft Learn: Azure Monitor OpenTelemetry), one row per event
in the `traces` table: `traces | where customDimensions.run_id == "<id>"`.

Events: run_created, step (mirrors run_history), ai_call (mirrors ai_calls), and errors.
"""
import contextlib
import contextvars
import json
import logging
import os
import sys
from datetime import datetime, timezone

_run = contextvars.ContextVar("run_id", default=None)


class _RunIdFilter(logging.Filter):
    """Lines logged inside run_context (e.g. an exception) get that run id, for every handler."""
    def filter(self, record):
        if not getattr(record, "run_id", None) and _run.get():
            record.run_id = _run.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record):
        line = {"time": datetime.now(timezone.utc).isoformat(), "level": record.levelname,
                "run_id": getattr(record, "run_id", None), "event": record.getMessage()}
        line.update({k: getattr(record, k) for k in getattr(record, "fields", ())})
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)
        return json.dumps(line, default=str)


log = logging.getLogger("claims")
log.setLevel(logging.INFO)
log.propagate = False
log.addFilter(_RunIdFilter())
if not log.handlers:
    _h = logging.StreamHandler(sys.stdout)
    _h.setFormatter(JsonFormatter())
    log.addHandler(_h)


def _flat(v):
    # OpenTelemetry keeps only str/int/float/bool attributes and drops the rest; nested values go as JSON text
    return v if isinstance(v, (str, int, float, bool)) else json.dumps(v, default=str)


def event(name: str, run_id=None, **fields):
    flat = {k: _flat(v) for k, v in fields.items() if v is not None}
    extra = {**flat, "fields": tuple(flat)}       # "fields" (names only) tells the JSON line what to print
    if run_id:
        extra["run_id"] = str(run_id)
    log.info(name, extra=extra)


configure_azure_monitor = None   # imported only in Azure (keeps tests and the laptop free of the exporter)


def start_app_insights() -> bool:
    """Send the `claims` events to Application Insights when Azure provides the connection string.

    Source: learn.microsoft.com/azure/azure-monitor/app/opentelemetry-enable?tabs=python
    (`configure_azure_monitor()` reads APPLICATIONINSIGHTS_CONNECTION_STRING; `logger_name` picks the logger).
    """
    global configure_azure_monitor
    if not os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING"):
        return False
    if configure_azure_monitor is None:
        from azure.monitor.opentelemetry import configure_azure_monitor
    configure_azure_monitor(logger_name="claims")
    return True


@contextlib.contextmanager
def run_context(run_id):
    """Lines logged inside (e.g. an exception) carry this run id."""
    token = _run.set(str(run_id))
    try:
        yield
    finally:
        _run.reset(token)
