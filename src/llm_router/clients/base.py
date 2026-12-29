"""The one interface the router needs from a model provider.

A client turns a ``Request`` into a ``Completion``. It never decides routing, never prices a
call and never caches: the gateway (``llm_router.gateway``) does those, the same way for every
provider, so swapping Claude for an OpenAI-compatible endpoint or the offline fake changes
nothing else.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

# ok: a usable reply. refused: the model or its safety layer declined (an API refusal, not a
# graded "should decline"). truncated: hit max_tokens. error: the call failed.
STATUSES = ("ok", "refused", "truncated", "error")


class ClientUnavailable(RuntimeError):
    """The client cannot run at all (no SDK, rejected credentials, unknown model): stop the run
    instead of recording one error per question."""


@dataclass(frozen=True)
class Request:
    """One model call. Everything that changes the reply is part of ``cache_key``."""

    model: str
    system: str
    user: str
    max_tokens: int
    effort: str | None = None
    # JSON Schema for structured output, or None for free text.
    json_schema: dict[str, Any] | None = None
    # What the call is for (answer, self_check, judge). Stored, and part of the key.
    purpose: str = "answer"

    def cache_key(self, provider: str) -> str:
        payload = json.dumps({"provider": provider, **asdict(self)}, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class Completion:
    text: str
    status: str
    # The model that actually served the request (it can differ from the one asked for).
    model: str
    stop_reason: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0
    error: str | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Completion:
        return cls(**data)


class ModelClient(Protocol):
    provider: str

    def complete(self, request: Request) -> Completion: ...
