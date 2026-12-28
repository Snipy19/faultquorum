"""
LLM HELPER - Retry logic + Concurrency throttling
------------------------------------------------------
Purpose: provide exponential retry handling and concurrency throttling for Groq.
Only a limited number of calls reach the API at once; additional calls wait in
the queue to reduce rate-limit pressure during large investigator fan-outs.
"""

import time
import threading
import logging
from groq import APIConnectionError, APIStatusError
from utils.telemetry import record_llm_attempt

# At most three Groq calls run concurrently; additional calls wait in the queue.
_llm_semaphore = threading.Semaphore(3)
_logger = logging.getLogger("incident_response")


def invoke_with_retry(
    llm,
    prompt: str,
    max_retries: int = 3,
    base_delay: float = 1.0,
    telemetry_id: str | None = None,
):
    """
    llm: ChatGroq instance
    prompt: prompt to send
    max_retries: total attempts, including the first call
    base_delay: initial retry delay in seconds
    """
    # Hold the semaphore across retries so a rate-limited call does not allow
    # a large queued run to overwhelm the provider while backing off.
    with _llm_semaphore:
        for attempt in range(max_retries):
            started = time.perf_counter()
            try:
                response = llm.invoke(prompt)
                duration_ms = round((time.perf_counter() - started) * 1000, 1)
                usage = _usage_metadata(response)
                model = _model_name(llm)
                record_llm_attempt(
                    telemetry_id,
                    attempt=attempt + 1,
                    duration_ms=duration_ms,
                    usage=usage,
                    success=True,
                    model=model,
                )
                usage_fields = " ".join(
                    f"{key}={value}" for key, value in usage.items()
                )
                _logger.info(
                    "llm_call_completed attempt=%s duration_ms=%.1f%s",
                    attempt + 1,
                    duration_ms,
                    f" {usage_fields}" if usage_fields else "",
                )
                return response
            except (APIConnectionError, APIStatusError) as e:
                duration_ms = round((time.perf_counter() - started) * 1000, 1)
                record_llm_attempt(
                    telemetry_id,
                    attempt=attempt + 1,
                    duration_ms=duration_ms,
                    usage={},
                    success=False,
                    model=_model_name(llm),
                )
                transient = isinstance(e, APIConnectionError) or (
                    e.status_code in {408, 409, 429} or e.status_code >= 500
                )
                if not transient or attempt == max_retries - 1:
                    _logger.warning(
                        "llm_call_failed attempt=%s duration_ms=%.1f error=%s",
                        attempt + 1,
                        duration_ms,
                        type(e).__name__,
                    )
                    raise

                wait_time = base_delay * (2 ** attempt)
                if isinstance(e, APIStatusError) and e.status_code == 429:
                    retry_after = e.response.headers.get("retry-after")
                    if retry_after is not None:
                        try:
                            cooldown = float(retry_after)
                        except ValueError:
                            cooldown = 0
                        # Avoid holding the staging worker through a long quota reset.
                        if cooldown > 30:
                            raise
                        wait_time = max(wait_time, cooldown)
                _logger.warning(
                    "llm_call_retry attempt=%s duration_ms=%.1f error=%s "
                    "backoff_seconds=%.1f max_retries=%s",
                    attempt + 1,
                    duration_ms,
                    type(e).__name__,
                    wait_time,
                    max_retries,
                )
                time.sleep(wait_time)


def _usage_metadata(response) -> dict[str, int]:
    """Return provider-reported token counts only when the response supplies them."""
    metadata = getattr(response, "response_metadata", None)
    usage = metadata.get("token_usage") if isinstance(metadata, dict) else None
    usage = usage or (metadata.get("usage") if isinstance(metadata, dict) else None)
    usage = usage or getattr(response, "usage_metadata", None)
    if not isinstance(usage, dict):
        return {}
    aliases = {
        "prompt_tokens": ("prompt_tokens", "input_tokens"),
        "completion_tokens": ("completion_tokens", "output_tokens"),
        "total_tokens": ("total_tokens",),
    }
    result = {}
    for target, sources in aliases.items():
        for source in sources:
            value = usage.get(source)
            if isinstance(value, int) and value >= 0:
                result[target] = value
                break
    return result


def _model_name(llm) -> str | None:
    """Read the actual configured provider model without introducing a fallback."""
    value = getattr(llm, "model_name", None) or getattr(llm, "model", None)
    return value.strip() if isinstance(value, str) and value.strip() else None
