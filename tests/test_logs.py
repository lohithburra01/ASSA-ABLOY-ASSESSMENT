"""Ticket 12: run-id logs (spec story 46; PDF C9, D4). One JSON line per event, each with run_id.

Lines go to stdout; in Azure, Container Apps sends stdout to Log Analytics / App Insights (ticket 18).
"""
import io
import json
import logging

from fastapi.testclient import TestClient

from app import db, logs
from app.main import app

CASE1 = {"customer_id": "C1",
         "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}
CASE3 = {"customer_id": "C3", "message": "Please take back the 002 deadlatch on invoice 5002."}


def setup_function():
    db.reset_and_seed()


def capture():
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(logs.JsonFormatter())
    logs.log.addHandler(h)
    return buf, h


def test_every_line_is_json_with_a_run_id_and_one_run_can_be_filtered_out():
    buf, h = capture()
    try:
        client = TestClient(app)
        r1 = client.post("/refund-requests", json=CASE1, headers={"Idempotency-Key": "k-1"}).json()["run_id"]
        r3 = client.post("/refund-requests", json=CASE3, headers={"Idempotency-Key": "k-3"}).json()["run_id"]
    finally:
        logs.log.removeHandler(h)

    lines = [json.loads(l) for l in buf.getvalue().splitlines()]
    assert lines and all(l["run_id"] in (r1, r3) for l in lines)     # every line carries its run id

    one = [l for l in lines if l["run_id"] == r1]                    # "filter by run id"
    steps = [l["step"] for l in one if l["event"] == "step"]
    history = [h["step"] for h in client.get(f"/refund-requests/{r1}").json()["history"]]
    assert steps == history                                          # the log tells the same story as the DB
    assert one[0]["event"] == "run_created"
    ai = [l for l in one if l["event"] == "ai_call"]
    assert {l["task"] for l in ai} == {"investigate", "reply"} and all("cost_usd" in l for l in ai)
    assert {"time", "level"} <= set(one[0])


def test_an_error_inside_a_run_is_logged_with_that_run_id():
    buf, h = capture()
    try:
        with logs.run_context("run-xyz"):
            try:
                raise RuntimeError("boom")
            except RuntimeError:
                logs.log.exception("resume failed")
    finally:
        logs.log.removeHandler(h)
    line = json.loads(buf.getvalue().splitlines()[-1])
    assert (line["run_id"], line["level"], line["event"]) == ("run-xyz", "ERROR", "resume failed")
    assert "RuntimeError: boom" in line["error"]


# Ticket 18: the same events go to Application Insights through OpenTelemetry (Microsoft Learn: Azure Monitor OpenTelemetry).
# OpenTelemetry keeps only str/int/float/bool (or lists of them) as attributes and drops the rest, so every
# field must arrive flat; App Insights shows them as customDimensions, e.g. customDimensions.run_id.
def otel_capture():
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
    exporter = InMemoryLogRecordExporter()
    provider = LoggerProvider()
    provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))
    h = LoggingHandler(logger_provider=provider)
    logs.log.addHandler(h)
    return exporter, h


def _attrs(exporter):
    return [dict(r.log_record.attributes) for r in exporter.get_finished_logs()]


def test_an_event_reaches_app_insights_with_run_id_and_every_field_kept():
    exporter, h = otel_capture()
    try:
        logs.event("step", "run-1", step="check", row=3, ok=True, state={"a": 1}, reason=None)
    finally:
        logs.log.removeHandler(h)
    a = _attrs(exporter)[-1]
    assert a["run_id"] == "run-1" and a["step"] == "check" and a["row"] == 3 and a["ok"] is True
    assert json.loads(a["state"]) == {"a": 1}              # nested values arrive as JSON text, not dropped
    assert "reason" not in a                                # empty values are left out, not sent as junk


def test_an_error_inside_a_run_reaches_app_insights_with_that_run_id():
    exporter, h = otel_capture()
    try:
        with logs.run_context("run-xyz"):
            try:
                raise RuntimeError("boom")
            except RuntimeError:
                logs.log.exception("resume failed")
    finally:
        logs.log.removeHandler(h)
    assert _attrs(exporter)[-1]["run_id"] == "run-xyz"


def test_app_insights_export_is_on_only_when_azure_gives_a_connection_string(monkeypatch):
    calls = []
    monkeypatch.setattr(logs, "configure_azure_monitor", lambda **kw: calls.append(kw), raising=False)
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    assert logs.start_app_insights() is False and calls == []          # laptop + tests: stdout only
    monkeypatch.setenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "InstrumentationKey=x")
    assert logs.start_app_insights() is True
    assert calls[0]["logger_name"] == "claims"                          # only our run-id events, not library noise
