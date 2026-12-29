from types import SimpleNamespace

import pytest

from llm_router.clients.anthropic_client import AnthropicClient
from llm_router.clients.base import Request
from llm_router.clients.fake import FakeClient, declines
from llm_router.clients.openai_compat import OpenAICompatClient
from llm_router.prompts import answer_user


class StubMessages:
    def __init__(self, message):
        self.message = message
        self.params = None

    def create(self, **params):
        self.params = params
        return self.message


def _message(stop_reason="end_turn", text="Hello"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""),
                 SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        model="claude-haiku-5-5",
        usage=SimpleNamespace(input_tokens=10, output_tokens=20, cache_read_input_tokens=300,
                              cache_creation_input_tokens=0),
    )


def test_anthropic_request_shape_and_parsing():
    messages = StubMessages(_message())
    client = AnthropicClient(client=SimpleNamespace(messages=messages))
    request = Request(model="claude-haiku-5-5", system="SYS", user="Q", max_tokens=500,
                      effort="low", json_schema={"type": "object"})
    completion = client.complete(request)
    params = messages.params
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
    schema_format = {"type": "json_schema", "schema": {"type": "object"}}
    assert params["output_config"] == {"effort": "low", "format": schema_format}
    assert "thinking" not in params and "temperature" not in params
    assert completion.text == "Hello" and completion.status == "ok"
    assert completion.usage == {"input_tokens": 10, "output_tokens": 20,
                                "cache_read_input_tokens": 300, "cache_creation_input_tokens": 0}


@pytest.mark.parametrize(
    ("stop", "status"),
    [("refusal", "refused"), ("max_tokens", "truncated"), ("schema_enforcement_failed", "error")],
)
def test_anthropic_stop_reasons(stop, status):
    client = AnthropicClient(client=SimpleNamespace(messages=StubMessages(_message(stop))))
    completion = client.complete(Request(model="m", system="s", user="u", max_tokens=10))
    assert completion.status == status


def test_openai_compat_maps_usage():
    response = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="Hi"))],
        usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3), model="gemini-x",
    )
    completions = SimpleNamespace(create=lambda **params: response)
    stub = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    client = OpenAICompatClient(client=stub)
    completion = client.complete(Request(model="gemini-x", system="s", user="u", max_tokens=10))
    assert completion.usage == {"input_tokens": 7, "output_tokens": 3}
    assert completion.text == "Hi" and completion.model == "gemini-x"


def test_fake_is_deterministic_and_cheap_is_weaker(items):
    fake = FakeClient(items)

    def accuracy(model):
        right = 0
        for item in items:
            text = fake.complete(Request(model=model, system="s", user=answer_user(item.question),
                                         max_tokens=100)).text
            right += text == item.expected_answer
        return right / len(items)

    assert accuracy("fake-cheap") == accuracy("fake-cheap")
    assert accuracy("fake-cheap") < accuracy("fake-strong")


def test_reference_answers_of_refusal_items_count_as_declines(items):
    for item in items:
        if item.should_decline:
            assert declines(item.expected_answer), item.id
