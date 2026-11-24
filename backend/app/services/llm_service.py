"""
Shared LLM client — reads NVIDIA / Groq / OpenAI config from environment.

All LLM I/O runs in a dedicated thread pool (_llm_executor) so it NEVER
blocks the FastAPI async event loop or other sync request threads.

Usage:
  - Sync callers: call_llm(prompt) — runs in thread pool, safe from any context
  - Async callers: await call_llm_async(prompt) — awaits thread pool result

Config (set in .env):
  LLM_PROVIDER       = custom | groq | openai
  LLM_API_KEY        = nvapi-...  (primary — NVIDIA NIM)
  LLM_BASE_URL       = https://integrate.api.nvidia.com/v1
  LLM_MODEL          = nvidia/nemotron-3-ultra-550b-a55b

  OPENROUTER_API_KEY = sk-or-v1-...  (secondary fallback)
  OPENROUTER_MODEL   = openai/gpt-4o  (optional, defaults to gpt-4o)

Fallback logic:
  After LLM_FALLBACK_THRESHOLD consecutive primary failures (timeout / empty
  JSON / 429 / HTTP error), every call is transparently re-routed to OpenRouter
  for LLM_FALLBACK_COOLDOWN_SEC seconds, then primary is retried again.
"""

import asyncio
import os
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)


def _log_ai_usage(
    *,
    caller: str | None,
    model: str | None,
    messages: list[dict],
    response_json: dict | None,
    error: str | None,
    latency_ms: float,
) -> None:
    """Persist one row to ai_usage_logs. Runs in the LLM thread — never raises."""
    try:
        from app.db.session import SessionLocal
        from app.db.models_ai_log import AIUsageLog

        system_text = next(
            (m.get("content") for m in messages if m.get("role") == "system"), None
        )
        user_text = next(
            (m.get("content") for m in reversed(messages) if m.get("role") == "user"), None
        )

        response_text: str | None = None
        finish_reason: str | None = None
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        total_tokens: int | None = None

        if response_json:
            try:
                choice = response_json["choices"][0]
                response_text = (choice.get("message") or {}).get("content")
                finish_reason = choice.get("finish_reason")
            except Exception:
                pass
            usage = response_json.get("usage") or {}
            prompt_tokens = usage.get("prompt_tokens")
            completion_tokens = usage.get("completion_tokens")
            total_tokens = usage.get("total_tokens")

        db = SessionLocal()
        try:
            row = AIUsageLog(
                caller=caller,
                model=model,
                system_prompt=(system_text or "")[:4000] if system_text else None,
                user_prompt=(user_text or "")[:8000] if user_text else None,
                response_text=(response_text or "")[:8000] if response_text else None,
                finish_reason=finish_reason or ("error" if error else None),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                latency_ms=round(latency_ms, 1),
                error=(error or "")[:2000] if error else None,
            )
            db.add(row)
            db.commit()
        finally:
            db.close()
    except Exception as _log_err:
        logger.debug("AI usage log write failed: %s", _log_err)

# --- Dedicated thread pool for LLM calls (isolated from main app threads) ---
_LLM_POOL_SIZE = int(os.getenv("LLM_THREAD_POOL_SIZE", "6"))
_llm_executor = ThreadPoolExecutor(max_workers=_LLM_POOL_SIZE, thread_name_prefix="llm")

_LLM_BASE = {
    "groq":   "https://api.groq.com/openai/v1",
    "openai": "https://api.openai.com/v1",
}

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq")
LLM_API_KEY  = (
    os.getenv("LLM_API_KEY")
    or os.getenv("GROQ_API_KEY")
    or os.getenv("OPENAI_API_KEY")
    or ""
)
LLM_BASE_URL = os.getenv("LLM_BASE_URL") or _LLM_BASE.get(LLM_PROVIDER, _LLM_BASE["groq"])
LLM_MODEL    = os.getenv("LLM_MODEL", "llama-3.1-8b-instant")
LLM_MODEL_FALLBACKS = [
    model.strip()
    for model in (os.getenv("LLM_MODEL_FALLBACKS", "") or "").split(",")
    if model.strip()
]
# Models that use reasoning tokens and need budget_tokens=0 to return text content
# Format: comma-separated substrings — any model whose ID contains one of these is a reasoning model
_REASONING_MODEL_SUBSTRINGS = [
    s.strip()
    for s in (os.getenv(
        "LLM_REASONING_MODEL_SUBSTRINGS",
        "nemotron-3-ultra,nemotron-3.5-super-vl,nemotron-3.5-lightning,nemotron-3-nano,"
        "nemotron-3-nano-omni,mistral-large-4,stepfun,gpt-oss"
    ) or "").split(",")
    if s.strip()
]


def _is_reasoning_model(model_name: str) -> bool:
    """Return True if this model hides output in reasoning tokens and needs budget_tokens=0."""
    lower = model_name.lower()
    return any(sub.lower() in lower for sub in _REASONING_MODEL_SUBSTRINGS)
LLM_MIN_INTERVAL_SEC = max(float(os.getenv("LLM_MIN_INTERVAL_SEC", "1.5") or 1.5), 0.0)
LLM_MAX_RETRIES = max(int(os.getenv("LLM_MAX_RETRIES", "3") or 3), 0)
LLM_RETRY_BASE_DELAY_SEC = max(float(os.getenv("LLM_RETRY_BASE_DELAY_SEC", "2.0") or 2.0), 0.1)
# Extra seconds added to future.result() timeout to absorb thread-pool queue wait time.
# With a 3-worker pool and a 9-agent pipeline, a job can wait up to ~3 * LLM_AGENT_TIMEOUT
# before a worker is free. Setting this to 120s covers the worst-case queue depth.
LLM_FUTURE_QUEUE_BUFFER_SEC = max(float(os.getenv("LLM_FUTURE_QUEUE_BUFFER_SEC", "120") or 120), 10.0)

# --- Secondary provider — OpenRouter (fallback when primary fails) ---
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")
OPENROUTER_MODEL_FALLBACKS = [
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-26b-a4b-it:free",
    "google/gemma-4-31b-it:free",
    "dots-studio/dots-3-note-preview:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "particle-ai/particle-1:free",
    "liquid/lfm-3-1.7b:free",
]

# --- Gemini provider ---
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
GEMINI_MODEL_FALLBACKS = [
    m.strip()
    for m in (os.getenv("GEMINI_MODEL_FALLBACKS", "gemini-3.5-flash-lite,gemini-3.8-flash") or "").split(",")
    if m.strip()
]

# --- Groq provider ---
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_MODEL = os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b")
GROQ_MODEL_FALLBACKS = [
    m.strip()
    for m in (os.getenv("GROQ_MODEL_FALLBACKS", "openai/gpt-oss-20b,openai/gpt-oss-120b") or "").split(",")
    if m.strip()
]

# After this many consecutive primary failures, switch to OpenRouter
LLM_FALLBACK_THRESHOLD = int(os.getenv("LLM_FALLBACK_THRESHOLD", "2"))
# Stay on OpenRouter for this many seconds before retrying primary
LLM_FALLBACK_COOLDOWN_SEC = float(os.getenv("LLM_FALLBACK_COOLDOWN_SEC", "120"))

# --- Primary failure tracker (separate from circuit breaker) ---
_primary_lock = threading.Lock()
_primary_consecutive_failures = 0
_primary_fallback_until = 0.0  # monotonic timestamp — use OpenRouter until this time


def _primary_should_fallback() -> bool:
    """Return True if we should skip primary and go straight to OpenRouter."""
    with _primary_lock:
        global _primary_consecutive_failures, _primary_fallback_until
        if _primary_fallback_until > 0 and time.monotonic() < _primary_fallback_until:
            return True
        # Cooldown expired — reset and retry primary
        if _primary_fallback_until > 0 and time.monotonic() >= _primary_fallback_until:
            _primary_consecutive_failures = 0
            _primary_fallback_until = 0.0
            logger.info("LLM: primary cooldown expired — retrying NVIDIA")
        return False


def _primary_record_failure(reason: str) -> None:
    global _primary_consecutive_failures, _primary_fallback_until
    with _primary_lock:
        _primary_consecutive_failures += 1
        logger.warning(
            "LLM primary failure #%d: %s", _primary_consecutive_failures, reason
        )
        if _primary_consecutive_failures >= LLM_FALLBACK_THRESHOLD:
            _primary_fallback_until = time.monotonic() + LLM_FALLBACK_COOLDOWN_SEC
            logger.warning(
                "LLM: switching to OpenRouter fallback for %.0fs after %d primary failures",
                LLM_FALLBACK_COOLDOWN_SEC, _primary_consecutive_failures,
            )


def _primary_record_success() -> None:
    global _primary_consecutive_failures, _primary_fallback_until
    with _primary_lock:
        if _primary_consecutive_failures > 0:
            logger.info("LLM: primary recovered — resetting failure counter")
        _primary_consecutive_failures = 0
        _primary_fallback_until = 0.0


# --- Circuit breaker ---
_CIRCUIT_FAILURE_THRESHOLD = 10
_CIRCUIT_RECOVERY_SEC = 60.0
_circuit_failures = 0
_circuit_open_until = 0.0
_circuit_lock = threading.Lock()

# --- Rate limiter ---
_rate_limit_lock = threading.Lock()
_llm_next_request_at = 0.0


def _circuit_is_open() -> bool:
    if _circuit_failures < _CIRCUIT_FAILURE_THRESHOLD:
        return False
    return time.monotonic() < _circuit_open_until


def _circuit_record_success() -> None:
    global _circuit_failures
    with _circuit_lock:
        _circuit_failures = 0


def _circuit_record_failure() -> None:
    global _circuit_failures, _circuit_open_until
    with _circuit_lock:
        _circuit_failures += 1
        if _circuit_failures >= _CIRCUIT_FAILURE_THRESHOLD:
            _circuit_open_until = time.monotonic() + _CIRCUIT_RECOVERY_SEC
            logger.warning(
                "LLM circuit breaker OPEN — %d consecutive failures, pausing for %.0fs",
                _circuit_failures, _CIRCUIT_RECOVERY_SEC,
            )


def is_available() -> bool:
    """Return True if any LLM provider is configured and circuit is closed."""
    return bool(LLM_API_KEY or OPENROUTER_API_KEY or GEMINI_API_KEY or GROQ_API_KEY) and not _circuit_is_open()


def list_configured_models() -> list[dict]:
    """Return all configured provider/model combos for the playground UI."""
    models: list[dict] = []

    if LLM_API_KEY:
        for m in get_model_candidates():
            models.append({"id": f"primary::{m}", "provider": "Primary (NVIDIA/Custom)", "model": m})

    if OPENROUTER_API_KEY:
        for m in [OPENROUTER_MODEL] + OPENROUTER_MODEL_FALLBACKS:
            models.append({"id": f"openrouter::{m}", "provider": "OpenRouter", "model": m})

    if GEMINI_API_KEY:
        for m in [GEMINI_MODEL] + GEMINI_MODEL_FALLBACKS:
            models.append({"id": f"gemini::{m}", "provider": "Gemini", "model": m})

    if GROQ_API_KEY:
        for m in [GROQ_MODEL] + GROQ_MODEL_FALLBACKS:
            models.append({"id": f"groq::{m}", "provider": "Groq", "model": m})

    return models


def call_llm_with_provider(
    messages: list[dict[str, Any]],
    *,
    provider_id: str,
    model_name: str,
    max_tokens: int = 1500,
    temperature: float = 0.3,
    timeout: float = 30.0,
    caller: str | None = None,
) -> tuple[Optional[str], Optional[str]]:
    """
    Call a specific provider+model directly (for playground use).
    Returns (response_text, error).
    """
    provider_map = {
        "primary": (LLM_BASE_URL, LLM_API_KEY),
        "openrouter": (OPENROUTER_BASE_URL, OPENROUTER_API_KEY),
        "gemini": (GEMINI_BASE_URL, GEMINI_API_KEY),
        "groq": (GROQ_BASE_URL, GROQ_API_KEY),
    }
    base_url, api_key = provider_map.get(provider_id, (None, None))
    if not base_url or not api_key:
        return None, f"Provider '{provider_id}' is not configured"

    http_timeout = httpx.Timeout(connect=5.0, read=timeout, write=10.0, pool=5.0)
    with httpx.Client(timeout=http_timeout) as client:
        result_json, model_used, error = _call_provider(
            client, messages,
            base_url=base_url,
            api_key=api_key,
            model_candidates=[model_name],
            max_tokens=max_tokens,
            temperature=temperature,
            tools=None,
            tool_choice=None,
            caller=caller or f"playground::{provider_id}",
        )
    if not result_json:
        return None, error
    try:
        content = result_json["choices"][0]["message"].get("content", "")
        return (content or "").strip(), None
    except Exception as exc:
        return None, str(exc)


def get_model_candidates(preferred_model: str | None = None) -> list[str]:
    candidates: list[str] = []
    for model in [preferred_model, LLM_MODEL, *LLM_MODEL_FALLBACKS]:
        clean = str(model or "").strip()
        if clean and clean not in candidates:
            candidates.append(clean)
    return candidates or [LLM_MODEL]


def _wait_for_rate_limit() -> None:
    global _llm_next_request_at

    if LLM_MIN_INTERVAL_SEC <= 0:
        return

    with _rate_limit_lock:
        now = time.monotonic()
        wait_for = _llm_next_request_at - now
        _llm_next_request_at = max(now, _llm_next_request_at) + LLM_MIN_INTERVAL_SEC

    if wait_for > 0:
        time.sleep(wait_for)


def _retry_delay_seconds(response: httpx.Response, attempt: int) -> float:
    retry_after = (response.headers.get("Retry-After") or "").strip()
    if retry_after:
        try:
            return max(float(retry_after), LLM_RETRY_BASE_DELAY_SEC)
        except ValueError:
            pass
    return LLM_RETRY_BASE_DELAY_SEC * (2 ** max(0, attempt - 1))


def _call_provider(
    client: httpx.Client,
    messages: list[dict[str, Any]],
    *,
    base_url: str,
    api_key: str,
    model_candidates: list[str],
    max_tokens: int | None,
    temperature: float | None,
    tools: list[dict[str, Any]] | None,
    tool_choice: Any | None,
    caller: str | None,
) -> tuple[Optional[dict], Optional[str], Optional[str]]:
    """
    Try each model in model_candidates against base_url.
    Returns (response_json, model_used, error).
    """
    last_error: str | None = None
    for model_name in model_candidates:
        payload: dict[str, Any] = {"model": model_name, "messages": messages}
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if temperature is not None:
            payload["temperature"] = temperature
        if tools is not None:
            payload["tools"] = tools
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice
        # Reasoning models (nemotron-ultra, mistral-large-4, etc.) put all output
        # in hidden reasoning tokens when budget_tokens is unset, leaving content empty.
        # chat_template_kwargs thinking:disabled forces text content output.
        if _is_reasoning_model(model_name):
            payload["chat_template_kwargs"] = {"thinking": {"type": "disabled"}}
            payload.setdefault("max_tokens", 1500)

        t0 = time.monotonic()
        for attempt in range(1, LLM_MAX_RETRIES + 2):
            model_error: str | None = None
            try:
                _wait_for_rate_limit()
                t0 = time.monotonic()
                resp = client.post(
                    f"{base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                latency_ms = (time.monotonic() - t0) * 1000
                resp.raise_for_status()
                result_json = resp.json()
                # Treat empty/null content as a failure so we fall through
                content = None
                try:
                    content = result_json["choices"][0]["message"].get("content")
                except Exception:
                    pass
                # tool_calls responses have no text content — that's valid for function-calling
                finish_reason = ""
                try:
                    finish_reason = result_json["choices"][0].get("finish_reason", "") or ""
                except Exception:
                    pass
                has_tool_calls = bool(
                    (result_json.get("choices") or [{}])[0]
                    .get("message", {})
                    .get("tool_calls")
                )
                if not content and not has_tool_calls:
                    model_error = f"Empty content from model {model_name}"
                    last_error = model_error
                    logger.warning("LLM empty content from %s @ %s", model_name, base_url)
                    _log_ai_usage(
                        caller=caller, model=model_name, messages=messages,
                        response_json=result_json, error=model_error, latency_ms=latency_ms,
                    )
                    break
                _log_ai_usage(
                    caller=caller,
                    model=model_name,
                    messages=messages,
                    response_json=result_json,
                    error=None,
                    latency_ms=latency_ms,
                )
                return result_json, model_name, None
            except httpx.HTTPStatusError as e:
                latency_ms = (time.monotonic() - t0) * 1000
                if e.response.status_code == 429:
                    model_error = f"429 rate-limit on {model_name}"
                    last_error = model_error
                    if attempt <= LLM_MAX_RETRIES:
                        delay = _retry_delay_seconds(e.response, attempt)
                        logger.warning(
                            "LLM 429 on %s; retrying in %.1fs (%d/%d)",
                            model_name, delay, attempt, LLM_MAX_RETRIES,
                        )
                        time.sleep(delay)
                        continue
                    _log_ai_usage(
                        caller=caller, model=model_name, messages=messages,
                        response_json=None, error=model_error, latency_ms=latency_ms,
                    )
                    break
                model_error = f"HTTP {e.response.status_code} on {model_name}: {e.response.text[:200]}"
                last_error = model_error
                logger.warning("LLM HTTP error %s %s: %s", model_name, e.response.status_code, e.response.text[:200])
                _log_ai_usage(
                    caller=caller, model=model_name, messages=messages,
                    response_json=None, error=model_error, latency_ms=latency_ms,
                )
                if e.response.status_code == 401:
                    return None, None, last_error
                break  # break retry loop → continue to next model
            except (httpx.ReadTimeout, httpx.ConnectTimeout) as e:
                latency_ms = (time.monotonic() - t0) * 1000
                model_error = f"Timeout on {model_name}: {e}"
                last_error = model_error
                logger.warning("LLM timeout on %s: %s", model_name, e)
                _log_ai_usage(
                    caller=caller, model=model_name, messages=messages,
                    response_json=None, error=model_error, latency_ms=latency_ms,
                )
                break
            except Exception as e:
                latency_ms = (time.monotonic() - t0) * 1000
                model_error = str(e)
                last_error = model_error
                logger.warning("LLM call failed on %s: %s", model_name, e)
                _log_ai_usage(
                    caller=caller, model=model_name, messages=messages,
                    response_json=None, error=model_error, latency_ms=latency_ms,
                )
                break
    return None, None, last_error


def _do_chat_completion(
    messages: list[dict[str, Any]],
    *,
    max_tokens: int | None = None,
    temperature: float | None = None,
    timeout: float = 30.0,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: Any | None = None,
    preferred_model: str | None = None,
    caller: str | None = None,
) -> tuple[Optional[dict], Optional[str], Optional[str]]:
    """Internal: runs the actual HTTP call. Always executed inside _llm_executor."""
    if not LLM_API_KEY:
        return None, None, "LLM_API_KEY not configured"

    if _circuit_is_open():
        return None, None, "LLM circuit breaker is open (recent failures)"

    http_timeout = httpx.Timeout(connect=5.0, read=timeout, write=10.0, pool=5.0)
    use_fallback = _primary_should_fallback()

    with httpx.Client(timeout=http_timeout) as client:
        # ── Try primary (NVIDIA) unless we are in fallback cooldown ──────
        if not use_fallback:
            result_json, model_used, error = _call_provider(
                client,
                messages,
                base_url=LLM_BASE_URL,
                api_key=LLM_API_KEY,
                model_candidates=get_model_candidates(preferred_model),
                max_tokens=max_tokens,
                temperature=temperature,
                tools=tools,
                tool_choice=tool_choice,
                caller=caller,
            )
            if result_json:
                _primary_record_success()
                _circuit_record_success()
                return result_json, model_used, None
            # Primary failed — record and decide whether to try OpenRouter now
            _primary_record_failure(error or "unknown")
            logger.warning("LLM primary failed (%s) — trying OpenRouter fallback", error)

        # ── Try OpenRouter fallback ───────────────────────────────────────
        if OPENROUTER_API_KEY:
            or_candidates = [OPENROUTER_MODEL] + OPENROUTER_MODEL_FALLBACKS
            result_json, model_used, or_error = _call_provider(
                client,
                messages,
                base_url=OPENROUTER_BASE_URL,
                api_key=OPENROUTER_API_KEY,
                model_candidates=or_candidates,
                max_tokens=max_tokens,
                temperature=temperature,
                tools=tools,
                tool_choice=tool_choice,
                caller=f"{caller}[openrouter]" if caller else "openrouter",
            )
            if result_json:
                logger.info("LLM: OpenRouter fallback succeeded with %s", model_used)
                _circuit_record_success()
                return result_json, model_used, None
            last_error = or_error
        else:
            last_error = "OPENROUTER_API_KEY not configured"
            logger.warning("LLM: primary failed and OPENROUTER_API_KEY not set")

    _circuit_record_failure()
    return None, None, last_error


def request_chat_completion(
    messages: list[dict[str, Any]],
    *,
    max_tokens: int | None = None,
    temperature: float | None = None,
    timeout: float = 30.0,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: Any | None = None,
    preferred_model: str | None = None,
    caller: str | None = None,
) -> tuple[Optional[dict], Optional[str], Optional[str]]:
    """Make a chat completion request. Runs in dedicated LLM thread pool."""
    future = _llm_executor.submit(
        _do_chat_completion,
        messages,
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=timeout,
        tools=tools,
        tool_choice=tool_choice,
        preferred_model=preferred_model,
        caller=caller,
    )
    return future.result(timeout=timeout + LLM_FUTURE_QUEUE_BUFFER_SEC)


async def request_chat_completion_async(
    messages: list[dict[str, Any]],
    *,
    max_tokens: int | None = None,
    temperature: float | None = None,
    timeout: float = 30.0,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: Any | None = None,
    preferred_model: str | None = None,
    caller: str | None = None,
) -> tuple[Optional[dict], Optional[str], Optional[str]]:
    """Async version — awaits LLM thread pool without blocking the event loop."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        _llm_executor,
        partial(
            _do_chat_completion,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout,
            tools=tools,
            tool_choice=tool_choice,
            preferred_model=preferred_model,
            caller=caller,
        ),
    )


def call_llm(
    prompt: str,
    system_prompt: str = (
        "You are a financial market expert specialising in Indian equity markets (NSE/BSE). "
        "Always reply with valid JSON when asked."
    ),
    max_tokens: int = 1500,
    temperature: float = 0.1,
    timeout: float = 30.0,
    caller: str | None = None,
) -> Optional[str]:
    """
    Synchronous LLM call. Runs in dedicated thread pool — never blocks main thread.
    Returns response text or None on failure.
    """
    if not LLM_API_KEY:
        logger.debug("LLM_API_KEY not configured — skipping LLM call")
        return None

    if _circuit_is_open():
        logger.debug("LLM circuit breaker open — skipping call")
        return None

    response_json, model_used, error = request_chat_completion(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=timeout,
        caller=caller,
    )
    if not response_json:
        if error:
            logger.warning("LLM request failed across models %s: %s", get_model_candidates(), error)
        return None

    try:
        content = response_json["choices"][0]["message"].get("content")
        if content is None:
            logger.warning("LLM returned null content for model %s", model_used)
            return None
        return content.strip()
    except Exception as exc:
        logger.warning("LLM response parse failed for model %s: %s", model_used, exc)
        return None


async def call_llm_async(
    prompt: str,
    system_prompt: str = (
        "You are a financial market expert specialising in Indian equity markets (NSE/BSE). "
        "Always reply with valid JSON when asked."
    ),
    max_tokens: int = 1500,
    temperature: float = 0.1,
    timeout: float = 30.0,
    caller: str | None = None,
) -> Optional[str]:
    """
    Async LLM call — awaits dedicated thread pool, never blocks event loop.
    Use this from async route handlers.
    """

    if not LLM_API_KEY or _circuit_is_open():
        return None

    response_json, model_used, error = await request_chat_completion_async(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=timeout,
        caller=caller,
    )
    if not response_json:
        if error:
            logger.warning("LLM request failed across models %s: %s", get_model_candidates(), error)
        return None

    try:
        content = response_json["choices"][0]["message"].get("content")
        if content is None:
            logger.warning("LLM returned null content for model %s", model_used)
            return None
        return content.strip()
    except Exception as exc:
        logger.warning("LLM response parse failed for model %s: %s", model_used, exc)
        return None


def extract_json(text: str) -> Optional[dict]:
    """Extract the first JSON object from an LLM response string.
    
    Handles markdown code fences, nested objects/arrays, trailing commas,
    and truncated outputs (e.g. when LLM token limits are hit).
    """
    if not text:
        return None
    
    s = text.strip()

    # Strip markdown code fences if present
    if "```" in s:
        fence_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', s, re.IGNORECASE)
        if fence_match:
            candidate = fence_match.group(1).strip()
            if candidate.startswith('{'):
                s = candidate

    # 1. Direct parse attempt
    if s.startswith('{'):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # 2. Match braces to find complete JSON object
    start_idx = s.find('{')
    if start_idx == -1:
        return None

    depth = 0
    in_string = False
    escape_next = False

    for i, char in enumerate(s[start_idx:], start=start_idx):
        if escape_next:
            escape_next = False
            continue
        if char == '\\':
            escape_next = True
            continue
        if char == '"' and not escape_next:
            in_string = not in_string
            continue
        if in_string:
            continue
        if char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
            if depth == 0:
                json_str = s[start_idx:i + 1]
                try:
                    parsed = json.loads(json_str)
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    cleaned = re.sub(r',\s*([}\]])', r'\1', json_str)
                    try:
                        parsed = json.loads(cleaned)
                        if isinstance(parsed, dict):
                            return parsed
                    except json.JSONDecodeError:
                        pass
                break

    # 3. Fallback regex for simple complete object
    match = re.search(r'\{[^{}]*\}', s, re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # 4. Truncated JSON auto-repair (handles mid-generation cutoff)
    sub = s[start_idx:].strip()
    stack = []
    in_str = False
    esc = False
    for char in sub:
        if esc:
            esc = False
            continue
        if char == '\\':
            esc = True
            continue
        if char == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if char in ('{', '['):
            stack.append(char)
        elif char == '}':
            if stack and stack[-1] == '{':
                stack.pop()
        elif char == ']':
            if stack and stack[-1] == '[':
                stack.pop()

    repaired = sub
    if in_str:
        repaired += '"'

    repaired = re.sub(r',\s*"[^"]*"\s*:\s*$', '', repaired)
    repaired = re.sub(r',\s*"[^"]*"\s*$', '', repaired)
    repaired = re.sub(r',\s*$', '', repaired.strip())

    while stack:
        open_c = stack.pop()
        if open_c == '{':
            repaired += '}'
        elif open_c == '[':
            repaired += ']'

    repaired = re.sub(r',\s*([}\]])', r'\1', repaired)

    try:
        parsed = json.loads(repaired)
        if isinstance(parsed, dict):
            logger.info("extract_json: successfully auto-repaired truncated JSON")
            return parsed
    except Exception:
        pass

    return None
