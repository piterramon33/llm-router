"""Claude through the official Anthropic SDK.

The key is read from the environment by the SDK (``ANTHROPIC_API_KEY``, or an ``ant auth
login`` profile). This module never reads, prints or logs it.

Server-side refusal fallbacks are deliberately not enabled: a fallback would answer with a
different model than the one under test. A refusal is recorded as ``refused`` and counted
as a failure of that call.
"""

from __future__ import annotations

import time
from typing import Any

from .base import ClientUnavailable, Completion, Request

try:  # Optional dependency: pip install "llm-router[claude]"
    import anthropic
except ImportError:  # pragma: no cover - exercised only without the extra
    anthropic = None  # type: ignore[assignment]

_USAGE_FIELDS = (
    "input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"
)


def _usage(message: Any) -> dict[str, int]:
    usage = getattr(message, "usage", None)
    if usage is None:
        return {}
    counts = {name: getattr(usage, name, None) for name in _USAGE_FIELDS}
    return {name: int(value) for name, value in counts.items() if isinstance(value, int)}


class AnthropicClient:
    provider = "anthropic"

    def __init__(self, client: Any | None = None, max_retries: int = 2) -> None:
        if client is None:
            if anthropic is None:
                raise ClientUnavailable(
                    'The Claude client needs the Anthropic SDK: pip install "llm-router[claude]"'
                )
            client = anthropic.Anthropic(max_retries=max_retries)
        self.client = client

    def _params(self, request: Request) -> dict[str, Any]:
        output_config: dict[str, Any] = {}
        if request.effort:
            output_config["effort"] = request.effort
        if request.json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.json_schema}
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            # The system prompt (instructions + handbook) is the same for every question, so
            # it is cached; later calls read it at the cache-read price.
            "system": [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": [{"role": "user", "content": request.user}],
        }
        if output_config:
            params["output_config"] = output_config
        return params

    def complete(self, request: Request) -> Completion:
        started = time.perf_counter()
        try:
            message = self.client.messages.create(**self._params(request))
        except Exception as exc:
            if anthropic is None or not isinstance(exc, anthropic.APIError):
                raise
            # These fail on every call: stop the run instead of recording one error per question.
            if isinstance(exc, anthropic.AuthenticationError):
                raise ClientUnavailable(
                    "Claude API credentials were rejected. Check ANTHROPIC_API_KEY."
                ) from exc
            if isinstance(exc, anthropic.PermissionDeniedError):
                raise ClientUnavailable(
                    f"The credentials lack permission for '{request.model}'."
                ) from exc
            if isinstance(exc, anthropic.NotFoundError):
                raise ClientUnavailable(f"Model '{request.model}' was not found.") from exc
            if isinstance(exc, anthropic.BadRequestError):
                raise ClientUnavailable(f"Claude API rejected the request: {exc.message}") from exc
            if isinstance(exc, anthropic.RateLimitError):
                reason = "Rate limited after the SDK's retries."
            elif isinstance(exc, anthropic.APIStatusError):
                reason = f"Claude API error (HTTP {exc.status_code})."
            elif isinstance(exc, anthropic.APIConnectionError):
                reason = "Could not reach the Claude API."
            else:
                reason = f"Claude API error: {type(exc).__name__}."
            return Completion(
                text="", status="error", model=request.model, error=reason,
                latency_ms=(time.perf_counter() - started) * 1000.0,
            )

        latency_ms = (time.perf_counter() - started) * 1000.0
        text = "".join(
            block.text for block in message.content if getattr(block, "type", None) == "text"
        )
        stop_reason = getattr(message, "stop_reason", None)
        status = {
            "refusal": "refused",
            "max_tokens": "truncated",
            "schema_enforcement_failed": "error",
        }.get(stop_reason or "", "ok")
        return Completion(
            text=text,
            status=status,
            model=getattr(message, "model", None) or request.model,
            stop_reason=stop_reason,
            usage=_usage(message),
            latency_ms=latency_ms,
            error="Output did not match the schema." if status == "error" else None,
        )
