"""Model clients behind one interface. See base.py."""

from __future__ import annotations

from ..golden import GoldenItem
from .base import ClientUnavailable, Completion, ModelClient, Request

PROVIDERS = ("fake", "anthropic", "openai_compat")


def make_client(provider: str, items: list[GoldenItem] | None = None) -> ModelClient:
    if provider == "fake":
        from .fake import FakeClient

        return FakeClient(items or [])
    if provider == "anthropic":
        from .anthropic_client import AnthropicClient

        return AnthropicClient()
    if provider == "openai_compat":
        from .openai_compat import OpenAICompatClient

        return OpenAICompatClient()
    raise ValueError(f"Unknown provider '{provider}'. Use one of {PROVIDERS}.")


__all__ = ["ClientUnavailable", "Completion", "ModelClient", "Request", "make_client"]
