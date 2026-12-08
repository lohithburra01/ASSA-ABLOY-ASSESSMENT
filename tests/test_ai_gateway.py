"""Ticket 08: AI gateway and cost (PDF C2, L1-L3; retries). No network: LiteLLM's mock_response.

Every model call goes through app.ai.complete(); the model comes from config only; each attempt is a
usage row (model, tokens, latency, retries, cost). Case 18 (AI down) is in the API test at the bottom.
"""
from fastapi.testclient import TestClient

from app import ai, config, credit_service, db
from app.main import app

MSG = [{"role": "user", "content": "hi"}]
CASE1 = {"customer_id": "C1",
         "message": "Invoice 5001: one of the two DC200 closers arrived with a cracked arm. Please send an SGR."}


def setup_function():
    db.reset_and_seed()
    ai.reset()
    credit_service.reset()


def a_run():
    run_id, _ = db.create_run("00000000-0000-0000-0000-000000000001", "k-ai", "C1", "x")
    return run_id


def test_model_comes_from_config_and_every_call_is_recorded_with_its_cost(monkeypatch):
    run_id = a_run()
    monkeypatch.setattr(config, "MODELS", {**config.MODELS, "investigate": "openrouter/openai/gpt-4o-mini"})
    ai.complete(run_id, "investigate", MSG, mock_response="ok")
    monkeypatch.setattr(config, "MODELS", {**config.MODELS, "investigate": "openrouter/openai/gpt-4o"})
    ai.complete(run_id, "investigate", MSG, mock_response="ok")

    calls = db.ai_calls(run_id)
    assert [c["model"] for c in calls] == ["openrouter/openai/gpt-4o-mini", "openrouter/openai/gpt-4o"]
    first = calls[0]
    assert (first["task"], first["ok"], first["retries"]) == ("investigate", True, 0)
    assert (first["prompt_tokens"], first["completion_tokens"]) == (10, 20)   # LiteLLM mock usage
    assert first["latency_ms"] >= 0
    # price per token from OpenRouter's model list (config): 10 x $0.15/M + 20 x $0.60/M
    assert first["cost_usd"] == 0.0000135
    # the strong model costs more for the same tokens: 10 x $2.50/M + 20 x $10/M
    assert calls[1]["cost_usd"] == 0.000225
    assert db.ai_usage(run_id)["cost_usd"] == 0.0002385


def test_ai_down_twice_then_up_retries_and_records_each_attempt(monkeypatch):
    monkeypatch.setattr(config, "BACKOFF_BASE_SECONDS", 0)
    monkeypatch.setattr(config, "AI_DOWN_TIMES", 2)
    run_id = a_run()
    r = ai.complete(run_id, "investigate", MSG, mock_response="ok")
    assert r.choices[0].message.content == "ok"
    calls = db.ai_calls(run_id)
    assert [(c["ok"], c["retries"]) for c in calls] == [(False, 0), (False, 1), (True, 2)]
    assert calls[0]["cost_usd"] == 0 and calls[0]["error"]
    assert db.ai_usage(run_id)["calls"] == 3


def test_case18_ai_down_ends_failed_after_3_attempts_and_credit_is_never_called(monkeypatch):
    monkeypatch.setattr(config, "BACKOFF_BASE_SECONDS", 0)
    monkeypatch.setattr(config, "AI_DOWN_TIMES", -1)     # -1 = always down
    client = TestClient(app)
    run_id = client.post("/refund-requests", json=CASE1, headers={"Idempotency-Key": "k-18"}).json()["run_id"]

    s = client.get(f"/refund-requests/{run_id}").json()
    assert s["state"] == "FAILED"
    assert [h["step"] for h in s["history"]] == ["validate", "investigate", "reply"]
    assert "3 attempts" in s["history"][1]["reason"]
    investigate = [c for c in db.ai_calls(run_id) if c["task"] == "investigate"]
    assert len(investigate) == 3 and not any(c["ok"] for c in investigate)
    assert s["reply"]          # the reply model is down too, so code's template went out (ticket 11)
    assert credit_service.calls == 0
    assert db.payments_for(run_id) == []


def test_status_shows_the_ai_cost_of_the_run():
    client = TestClient(app)
    run_id = client.post("/refund-requests", json=CASE1, headers={"Idempotency-Key": "k-1"}).json()["run_id"]
    usage = client.get(f"/refund-requests/{run_id}").json()["ai_usage"]
    assert usage["calls"] == 2 and usage["failed_calls"] == 0     # investigate + reply
    assert usage["cost_usd"] > 0
    assert usage["by_model"] == {config.MODELS["investigate"]: usage["cost_usd"]}
