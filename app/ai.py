"""AI gateway: every model call in the app goes through complete() (PDF C2, L1-L3).

- The model for each task comes from config.MODELS only, so models swap without code changes.
- LiteLLM talks to OpenRouter; LiteLLM computes the cost from the per-token prices in config.
- Each attempt is a row in ai_calls: model, tokens, latency, retries, cost, error (L3).
- Retries: 3 attempts, backoff with jitter, 10s timeout (AWS Builders' Library, 'Timeouts, retries and backoff with jitter'), then AIUnavailable.

Stub mode (config.AI_MODE = "stub", the default) uses LiteLLM's mock_response: no network, no cost,
same code path. The switch config.AI_DOWN_TIMES fakes an outage (test switch): 0 up, N down N times, -1 always.
"""
import random
import time

import litellm

from app import config, db

# Prices are per token, from OpenRouter's public model list (config.MODEL_PRICES has the source).
litellm.register_model({m: {"input_cost_per_token": p[0], "output_cost_per_token": p[1],
                            "litellm_provider": "openrouter", "mode": "chat"}
                        for m, p in config.MODEL_PRICES.items()})

# Errors worth retrying: the provider is down, slow or rate-limiting. A bad request is not retried.
TRANSIENT = (litellm.ServiceUnavailableError, litellm.RateLimitError, litellm.Timeout,
             litellm.APIConnectionError, litellm.InternalServerError)


class AIUnavailable(Exception):
    """The model provider didn't answer after all attempts."""


_failed = 0


def reset():
    global _failed
    _failed = 0


def _outage(model):
    """Test switch: should this call fail as if the provider were down?"""
    global _failed
    down = config.AI_DOWN_TIMES
    if down == -1 or _failed < down:
        _failed += 1
        return litellm.ServiceUnavailableError(message="AI provider down (test switch)",
                                               llm_provider="openrouter", model=model)
    return None


def complete(run_id: str, task: str, messages: list, mock_response=None, mock_tool_calls=None, record=None,
             timeout=None, **kwargs):
    """Call the model configured for `task`. Returns LiteLLM's response; raises AIUnavailable.

    record: where each attempt is written (default S1's ai_calls; S3 passes its own table).
    mock_tool_calls: stub mode only, LiteLLM's fake tool calls (ignored with the real AI).
    timeout: seconds per attempt (default config.AI_TIMEOUT_SECONDS).
    """
    model = config.MODELS[task]
    record = record or db.record_ai_call
    if config.AI_MODE == "stub" and mock_tool_calls:
        kwargs["mock_tool_calls"] = mock_tool_calls
        mock_response = "" if mock_response is None else mock_response
    for attempt in range(1, config.AI_ATTEMPTS + 1):
        fake = _outage(model) or (mock_response if config.AI_MODE == "stub" else None)
        start = time.perf_counter()
        try:
            r = litellm.completion(model=model, messages=messages, temperature=0,   # repeatable answers (config, no source)
                                   timeout=timeout or config.AI_TIMEOUT_SECONDS, max_retries=0,  # we retry, so we can log it
                                   **({"mock_response": fake} if fake is not None else {}), **kwargs)
        except TRANSIENT as e:
            record(run_id, task, model, attempt - 1, ok=False, latency_ms=_ms(start), error=str(e)[:300])
            if attempt == config.AI_ATTEMPTS:
                raise AIUnavailable(f"gave up after {attempt} attempts: {type(e).__name__}") from e
            time.sleep(random.uniform(0, config.BACKOFF_BASE_SECONDS * 2 ** (attempt - 1)))
            continue
        record(run_id, task, model, attempt - 1, ok=True, latency_ms=_ms(start),
                          prompt_tokens=r.usage.prompt_tokens, completion_tokens=r.usage.completion_tokens,
                          cost_usd=litellm.completion_cost(completion_response=r, model=model))
        return r


def _ms(start):
    return int((time.perf_counter() - start) * 1000)
