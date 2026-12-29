"""Any OpenAI-compatible chat endpoint: Gemini (Google's OpenAI-compatible endpoint),
OpenRouter or a local server.

Configure with ``OPENAI_COMPAT_BASE_URL`` and ``OPENAI_COMPAT_API_KEY``. Prices for these
models are not in the verified table: add them with ``LLM_ROUTER_PRICES`` first, or the
gateway refuses the call because its cost could not be capped.

Not verified against a live endpoint: it is exercised in tests with a stub only.
"""

from __future__ import annotations

import os
import time
from typing import Any

from .base import ClientUnavailable, Completion, Request

try:  # Optional dependency: pip install "llm-router[openai]"
    import openai
except ImportError:  # pragma: no cover
    openai = None  # type: ignore[assignment]


class OpenAICompatClient:
    provider = "openai_compat"

    def __init__(self, client: Any | None = None, base_url: str | None = None) -> None:
        if client is None:
            if openai is None:
                raise ClientUnavailable(
                    'The OpenAI-compatible client needs: pip install "llm-router[openai]"'
                )
            base_url = base_url or os.environ.get("OPENAI_COMPAT_BASE_URL")
            api_key = os.environ.get("OPENAI_COMPAT_API_KEY")
            if not base_url or not api_key:
                raise ClientUnavailable(
                    "Set OPENAI_COMPAT_BASE_URL and OPENAI_COMPAT_API_KEY (see .env.example)."
                )
            client = openai.OpenAI(base_url=base_url, api_key=api_key)
        self.client = client

    def complete(self, request: Request) -> Completion:
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
        }
        if request.json_schema is not None:
            params["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": request.purpose, "schema": request.json_schema,
                                "strict": True},
            }
        if request.effort:
            params["reasoning_effort"] = request.effort
        started = time.perf_counter()
        try:
            response = self.client.chat.completions.create(**params)
        except Exception as exc:
            if openai is not None and isinstance(exc, openai.AuthenticationError):
                raise ClientUnavailable("The endpoint rejected OPENAI_COMPAT_API_KEY.") from exc
            if openai is not None and isinstance(exc, openai.APIError):
                return Completion(
                    text="", status="error", model=request.model,
                    error=f"Endpoint error: {type(exc).__name__}.",
                    latency_ms=(time.perf_counter() - started) * 1000.0,
                )
            raise
        latency_ms = (time.perf_counter() - started) * 1000.0
        choice = response.choices[0]
        finish = getattr(choice, "finish_reason", None)
        usage = getattr(response, "usage", None)
        counts: dict[str, int] = {}
        if usage is not None:
            counts["input_tokens"] = int(getattr(usage, "prompt_tokens", 0) or 0)
            counts["output_tokens"] = int(getattr(usage, "completion_tokens", 0) or 0)
        status = {"length": "truncated", "content_filter": "refused"}.get(finish or "", "ok")
        return Completion(
            text=choice.message.content or "",
            status=status,
            model=getattr(response, "model", None) or request.model,
            stop_reason=finish,
            usage=counts,
            latency_ms=latency_ms,
        )
