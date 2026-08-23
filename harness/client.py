"""
Shared client + timing utilities for the benchmark harness.

Talks to DigitalOcean Serverless Inference via the OpenAI-compatible API
(base_url overridable via DO_INFERENCE_BASE_URL, defaults to the URL given
in the exercise brief). Auth via DO_MODEL_ACCESS_KEY.

Includes a --dry-run path (DummyClient) used ONLY to validate the harness's
control flow (concurrency handling, file writing, percentile math) without
hitting the network. Dry-run output is written to files prefixed DRYRUN_ and
must never be used as evidence in the actual recommendation -- it uses
np.random latencies, not measured ones. See README for how real runs differ.
"""
from __future__ import annotations

import os
import time
import random
from dataclasses import dataclass, field
from typing import Optional

DEFAULT_BASE_URL = "https://inference.do-ai.run/v1"
DEFAULT_MODEL = "kimi-k2.6"


@dataclass
class RequestResult:
    request_id: str
    ok: bool
    ttft_s: Optional[float] = None       # time to first token (streaming)
    total_s: Optional[float] = None      # time to full completion
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None  # None if the API doesn't report it
    http_status: Optional[int] = None
    error: Optional[str] = None
    concurrency_level: int = 1
    input_length_category: Optional[str] = None
    target_output_category: Optional[str] = None
    started_at: float = field(default_factory=time.time)
    finish_reason: Optional[str] = None
    reasoning_chars: Optional[int] = None
    content_chars: Optional[int] = None
    truncated_no_content: Optional[bool] = None
    reasoning_tokens: Optional[int] = None


def make_real_client():
    from openai import OpenAI
    api_key = os.environ.get("DO_MODEL_ACCESS_KEY")
    if not api_key:
        raise SystemExit(
            "DO_MODEL_ACCESS_KEY is not set. Create a model access key in the "
            "DigitalOcean control panel (Inference -> Manage -> Create model "
            "access key), then: export DO_MODEL_ACCESS_KEY=your_key_here"
        )
    base_url = os.environ.get("DO_INFERENCE_BASE_URL", DEFAULT_BASE_URL)
    return OpenAI(base_url=base_url, api_key=api_key)


def list_models(client) -> list[str]:
    """Used by `discover` mode -- establish the real model slug rather than
    assume it. See brief: 'What is and is not available for this specific
    model, on this specific service, is something we expect you to
    establish rather than assume.'"""
    resp = client.models.list()
    return [m.id for m in resp.data]


def run_one_streaming(
    client, model: str, req: dict, concurrency_level: int = 1, reasoning_effort: Optional[str] = None
) -> RequestResult:
    """Streams the completion so we can capture true TTFT, and also records
    total completion time. This is the mode used for the 'response time'
    measurements, since it lets us report both TTFT and full-completion
    latency from a single call rather than guessing which one matters.

    IMPORTANT (found empirically 2026-08-23, not assumed): Kimi K2.6 is a
    reasoning model. By default it streams invisible `reasoning_content`
    tokens before any user-visible `content` tokens. TTFT is measured on
    `content` only (what the UI would actually show), matching how Draft
    Assist would render a stream -- so with default reasoning ON and a
    modest max_tokens budget (matching "a paragraph or two"), requests
    frequently exhaust the token budget mid-reasoning and return ZERO
    visible content (finish_reason="length"). `reasoning_effort="none"` is
    an OpenAI-compatible param this platform honors and disables the
    reasoning pass entirely; see docs/ASSUMPTIONS.md #6 for the full
    writeup of this finding and why it changes the recommendation."""
    t0 = time.perf_counter()
    result = RequestResult(
        request_id=req["id"],
        ok=False,
        concurrency_level=concurrency_level,
        input_length_category=req.get("input_length_category"),
        target_output_category=req.get("target_output_category"),
    )
    try:
        kwargs = dict(
            model=model,
            messages=req["messages"],
            max_tokens=req.get("max_tokens", 350),
            stream=True,
            stream_options={"include_usage": True},
        )
        if reasoning_effort:
            kwargs["reasoning_effort"] = reasoning_effort
        stream = client.chat.completions.create(**kwargs)
        first_token_t = None
        reasoning_chars = 0
        content_chars = 0
        finish_reason = None
        usage = None
        for chunk in stream:
            now = time.perf_counter()
            delta = chunk.choices[0].delta if chunk.choices else None
            if delta:
                if getattr(delta, "content", None):
                    if first_token_t is None:
                        first_token_t = now
                    content_chars += len(delta.content)
                if getattr(delta, "reasoning_content", None):
                    reasoning_chars += len(delta.reasoning_content)
            if chunk.choices and chunk.choices[0].finish_reason:
                finish_reason = chunk.choices[0].finish_reason
            if getattr(chunk, "usage", None):
                usage = chunk.usage
        t_end = time.perf_counter()

        result.ok = True
        result.ttft_s = (first_token_t - t0) if first_token_t else None
        result.total_s = t_end - t0
        result.finish_reason = finish_reason
        result.reasoning_chars = reasoning_chars
        result.content_chars = content_chars
        result.truncated_no_content = (content_chars == 0)
        if usage is not None:
            result.prompt_tokens = getattr(usage, "prompt_tokens", None)
            result.completion_tokens = getattr(usage, "completion_tokens", None)
            details = getattr(usage, "prompt_tokens_details", None)
            result.cached_tokens = getattr(details, "cached_tokens", None) if details else None
            ctd = getattr(usage, "completion_tokens_details", None)
            result.reasoning_tokens = getattr(ctd, "reasoning_tokens", None) if ctd else None
    except Exception as e:  # noqa: BLE001 -- we want to record ANY failure as data
        result.ok = False
        result.error = f"{type(e).__name__}: {e}"
        result.http_status = getattr(e, "status_code", None)
        result.total_s = time.perf_counter() - t0
    return result


# --------------------------------------------------------------------------
# Dry-run path: NEVER used for the actual submission's numbers. Exists so
# the harness's control flow (threading, percentile computation, file I/O)
# can be exercised and checked without network access.
# --------------------------------------------------------------------------
class DummyClient:
    def __init__(self, base_latency=0.6, jitter=0.4, error_rate=0.03, seed=0):
        self.base_latency = base_latency
        self.jitter = jitter
        self.error_rate = error_rate
        self.rng = random.Random(seed)


def run_one_dry(client: DummyClient, model: str, req: dict, concurrency_level: int = 1) -> RequestResult:
    t0 = time.perf_counter()
    result = RequestResult(
        request_id=req["id"],
        ok=False,
        concurrency_level=concurrency_level,
        input_length_category=req.get("input_length_category"),
        target_output_category=req.get("target_output_category"),
    )
    # simulate queueing: latency creeps up with concurrency level, purely so
    # the ramp-test plotting/percentile code has non-degenerate input to chew on.
    load_penalty = 0.02 * (concurrency_level ** 1.3)
    latency = max(0.05, client.rng.gauss(client.base_latency + load_penalty, client.jitter))
    ttft = max(0.02, latency * client.rng.uniform(0.15, 0.35))
    time.sleep(min(latency, 0.05))  # don't actually sleep the full fake latency in dry-run
    if client.rng.random() < client.error_rate:
        result.error = "DryRunSimulatedError: 429 rate limited"
        result.http_status = 429
        result.total_s = time.perf_counter() - t0
        return result
    result.ok = True
    result.ttft_s = ttft
    result.total_s = latency
    result.prompt_tokens = 1100 + client.rng.randint(-100, 400)
    result.completion_tokens = req.get("max_tokens", 350) // 2
    result.cached_tokens = int(result.prompt_tokens * 0.85) if concurrency_level > 0 else None
    return result
