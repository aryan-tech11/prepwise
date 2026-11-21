"""Gemini provider implementation (google-genai SDK).

Design goals:
- One consistent, configurable model (settings.GEMINI_CHAT_MODEL) with an
  explicit, verified fallback chain (settings.fallback_models_list()).
- The SDK's own long internal retries are disabled (attempts=1) so a 503 is not
  silently retried for tens of seconds. Our provider performs bounded,
  jittered backoff and then fails over to the next configured model.
- Never retry non-retryable errors (400/401/403/404) and never hammer a hard
  quota 429. Configuration errors are reported distinctly from outages.
- Streaming fails over only before the first token is emitted, so a partial
  answer is never duplicated.
"""
from __future__ import annotations

import logging
import random
import time
from typing import Iterator, List, Sequence

from config import settings
from providers.base import BaseProvider, LLMError

logger = logging.getLogger("prepwise.provider.gemini")

try:
    from google import genai
    from google.genai import types as genai_types

    _SDK_AVAILABLE = True
except Exception as exc:  # pragma: no cover - import guard
    genai = None  # type: ignore
    genai_types = None  # type: ignore
    _SDK_AVAILABLE = False
    logger.warning("google-genai SDK not importable: %s", exc)


# Map HTTP-ish status codes to user-facing messages.
_STATUS_MESSAGES = {
    400: "The AI request was rejected as invalid. Please rephrase or simplify your message.",
    401: "The AI provider rejected the credentials (invalid API key). Check GEMINI_API_KEY.",
    403: "Access to the AI provider was denied (permission or API restriction).",
    404: (
        "The configured AI model was not found or is no longer available. "
        "Check GEMINI_CHAT_MODEL / GEMINI_FALLBACK_MODELS in backend/.env."
    ),
    429: "The AI provider is rate-limiting requests or the quota is exhausted. Please wait and retry.",
    500: "The AI provider had an internal error.",
    502: "The AI provider returned an invalid/empty response.",
    503: "The AI provider is temporarily overloaded (503). Please try again shortly.",
    504: "The AI provider timed out (504). Please try again.",
}

# Errors that must never be retried (configuration / caller problems).
_NON_RETRYABLE = {400, 401, 403, 404}
# Errors that are transient and worth a bounded retry on the same model.
_RETRYABLE = {500, 502, 503, 504}


def _extract_status(exc: Exception) -> int:
    for attr in ("code", "status_code", "status"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    # google-genai may expose status via exc.response.status_code
    resp = getattr(exc, "response", None)
    code = getattr(resp, "status_code", None)
    if isinstance(code, int):
        return code
    # Fallback: scan the message text for a 3-digit HTTP status.
    text = str(exc)
    for code in (400, 401, 403, 404, 429, 500, 502, 503, 504):
        if str(code) in text:
            return code
    return 500


def _is_hard_quota(status: int, exc: Exception) -> bool:
    """True when a 429 reflects an exhausted quota (not a short burst limit)."""
    if status != 429:
        return False
    text = str(exc).lower()
    return "quota" in text or "resource_exhausted" in text or "exhausted" in text


def _retry_after_seconds(exc: Exception) -> float | None:
    """Best-effort read of a Retry-After header, if the SDK exposes it."""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None)
    if not headers:
        return None
    try:
        val = headers.get("retry-after") or headers.get("Retry-After")
        if val is not None:
            return max(0.0, float(val))
    except (TypeError, ValueError):
        return None
    return None


class GeminiProvider(BaseProvider):
    name = "gemini"

    def __init__(self):
        self._client = None
        if not _SDK_AVAILABLE:
            logger.error("Gemini SDK unavailable; provider disabled.")
            return
        if not settings.GEMINI_API_KEY:
            logger.error("GEMINI_API_KEY missing; Gemini provider disabled.")
            return
        try:
            http_options = genai_types.HttpOptions(
                timeout=settings.REQUEST_TIMEOUT_MS,
                # Disable SDK-internal retries; we control failover ourselves.
                retry_options={"attempts": max(1, settings.SDK_MAX_ATTEMPTS)},
            )
            self._client = genai.Client(
                api_key=settings.GEMINI_API_KEY, http_options=http_options
            )
            logger.info(
                "Gemini client initialised (chat=%s, fallbacks=%s, fast=%s, embed=%s, timeout=%sms)",
                settings.GEMINI_CHAT_MODEL,
                settings.fallback_models_list(),
                settings.GEMINI_FAST_MODEL,
                settings.GEMINI_EMBEDDING_MODEL,
                settings.REQUEST_TIMEOUT_MS,
            )
        except Exception as exc:  # pragma: no cover
            logger.error("Failed to initialise Gemini client: %s", exc)
            self._client = None

    @property
    def available(self) -> bool:
        return self._client is not None

    def _ensure_client(self):
        if self._client is None:
            raise LLMError(
                "AI provider is not configured. Set GEMINI_API_KEY in backend/.env.",
                status_code=503,
            )
        return self._client

    def _model_chain(self, primary: str) -> List[str]:
        """Primary model followed by the explicitly-configured fallbacks."""
        chain = [primary] if primary else []
        for m in settings.fallback_models_list():
            if m and m not in chain:
                chain.append(m)
        return chain

    def _backoff(self, attempt: int, exc: Exception) -> float:
        retry_after = _retry_after_seconds(exc)
        if retry_after is not None:
            return min(retry_after, 8.0)
        base = settings.RETRY_BASE_DELAY * (2 ** attempt)
        jitter = random.uniform(0, base * 0.4)
        return min(base + jitter, 8.0)

    def _classify(self, status: int, exc: Exception) -> tuple[bool, bool]:
        """Return (retry_same_model, fail_over).

        fail_over is always True here so that after retries (or immediately for
        config/hard-quota errors) we try the next model in the chain.
        """
        if status in _NON_RETRYABLE:
            return (False, True)
        if status == 429:
            if _is_hard_quota(status, exc):
                return (False, True)  # quota exhausted: move on now
            return (True, True)  # burst rate limit: brief retry, then failover
        if status in _RETRYABLE:
            return (True, True)
        return (False, True)

    def _call_with_retry(self, fn, *, model: str):
        """Execute fn(client, model) with bounded retries and model failover."""
        client = self._ensure_client()
        chain = self._model_chain(model)
        last_exc: Exception | None = None
        last_status: int = 500

        for attempt_model in chain:
            attempt = 0
            while True:
                try:
                    return fn(client, attempt_model)
                except Exception as exc:  # noqa: BLE001
                    status = _extract_status(exc)
                    last_exc, last_status = exc, status
                    retry_same, fail_over = self._classify(status, exc)
                    logger.warning(
                        "Gemini call failed (model=%s, status=%s, attempt=%s): %s",
                        attempt_model,
                        status,
                        attempt,
                        str(exc)[:280],
                    )
                    if retry_same and attempt < settings.MAX_RETRIES:
                        delay = self._backoff(attempt, exc)
                        time.sleep(delay)
                        attempt += 1
                        continue
                    # Stop retrying this model and try the next one (if any).
                    break

        status = last_status
        message = _STATUS_MESSAGES.get(
            status, "The AI provider request failed unexpectedly."
        )
        raise LLMError(
            message,
            status_code=status,
            retryable=status in _RETRYABLE or status == 429,
        )

    def generate(self, *, system: str, contents: str, model: str | None = None) -> str:
        model = model or settings.GEMINI_CHAT_MODEL

        def _do(client, mdl):
            resp = client.models.generate_content(
                model=mdl,
                contents=contents,
                config=genai_types.GenerateContentConfig(
                    system_instruction=system or None,
                    temperature=0.7,
                ),
            )
            text = getattr(resp, "text", None)
            if not text:
                raise LLMError(
                    "The AI provider returned an empty response.", status_code=502
                )
            return text

        return self._call_with_retry(_do, model=model)

    def stream(
        self, *, system: str, contents: str, model: str | None = None
    ) -> Iterator[str]:
        model = model or settings.GEMINI_CHAT_MODEL
        client = self._ensure_client()
        chain = self._model_chain(model)
        last_exc: Exception | None = None
        last_status: int = 500

        def _open(mdl):
            return client.models.generate_content_stream(
                model=mdl,
                contents=contents,
                config=genai_types.GenerateContentConfig(
                    system_instruction=system or None,
                    temperature=0.7,
                ),
            )

        for attempt_model in chain:
            attempt = 0
            while True:
                produced = False
                try:
                    iterator = _open(attempt_model)
                    # Force the first event to surface model/quota errors before
                    # we commit to this model (so failover is safe).
                    for event in iterator:
                        chunk = getattr(event, "text", None)
                        if chunk:
                            produced = True
                            yield chunk
                    if not produced:
                        raise LLMError(
                            "The AI provider returned an empty response.",
                            status_code=502,
                        )
                    return
                except LLMError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    status = _extract_status(exc)
                    last_exc, last_status = exc, status
                    logger.warning(
                        "Gemini stream failed (model=%s, status=%s, attempt=%s, produced=%s): %s",
                        attempt_model,
                        status,
                        attempt,
                        produced,
                        str(exc)[:280],
                    )
                    # If we already emitted tokens we cannot fail over without
                    # duplicating content; surface the error instead.
                    if produced:
                        raise LLMError(
                            _STATUS_MESSAGES.get(
                                status, "Streaming failed partway through."
                            ),
                            status_code=status,
                        ) from exc
                    retry_same, _ = self._classify(status, exc)
                    if retry_same and attempt < settings.MAX_RETRIES:
                        delay = self._backoff(attempt, exc)
                        time.sleep(delay)
                        attempt += 1
                        continue
                    break  # try next model

        status = last_status
        message = _STATUS_MESSAGES.get(
            status, "The AI provider request failed unexpectedly."
        )
        raise LLMError(
            message,
            status_code=status,
            retryable=status in _RETRYABLE or status == 429,
        )

    def embed(self, texts: Sequence[str]) -> List[List[float]]:
        client = self._ensure_client()
        clean = [t if (t and t.strip()) else " " for t in texts]

        def _do(client, mdl):
            return client.models.embed_content(
                model=mdl,
                contents=clean,
                config=genai_types.EmbedContentConfig(
                    task_type="RETRIEVAL_DOCUMENT",
                    output_dimensionality=768,
                ),
            )

        try:
            result = self._call_with_retry(
                _do, model=settings.GEMINI_EMBEDDING_MODEL
            )
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise LLMError(
                f"Embedding failed: {str(exc)[:200]}", status_code=500
            ) from exc

        return [list(e.values) for e in result.embeddings]

    def probe(self, model: str | None = None) -> dict:
        """Lightweight liveness/availability probe of the chat model chain.

        Returns structured info without raising, useful for /health diagnostics.
        """
        model = model or settings.GEMINI_CHAT_MODEL
        results = []
        for m in self._model_chain(model):
            t0 = time.time()
            try:
                resp = self._client.models.generate_content(
                    model=m,
                    contents="Reply with exactly: OK",
                    config=genai_types.GenerateContentConfig(
                        temperature=0, max_output_tokens=8
                    ),
                )
                results.append(
                    {
                        "model": m,
                        "ok": bool(getattr(resp, "text", None)),
                        "status": 200,
                        "latency_ms": round((time.time() - t0) * 1000),
                    }
                )
                break  # first working model is enough
            except Exception as exc:  # noqa: BLE001
                results.append(
                    {
                        "model": m,
                        "ok": False,
                        "status": _extract_status(exc),
                        "latency_ms": round((time.time() - t0) * 1000),
                        "error": str(exc)[:160],
                    }
                )
        return {"chat_model": model, "chain": results}


_provider: GeminiProvider | None = None


def get_provider() -> GeminiProvider:
    """Return a process-wide singleton provider instance."""
    global _provider
    if _provider is None:
        _provider = GeminiProvider()
    return _provider
