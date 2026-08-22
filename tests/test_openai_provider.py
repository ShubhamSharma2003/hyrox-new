"""Tests for the OpenAI provider's per-model adaptation.

These matter because the failure they guard against is silent: if the provider
can't satisfy a model's parameter constraints, every call 400s, the composer
falls back to templates, and the bot scores badly without ever erroring
visibly. All tests use a stubbed client — no API key or network needed.
"""
import json

import httpx
import pytest
from openai import BadRequestError, NotFoundError

from app.llm.base import LLMError
from app.llm.openai_provider import OpenAIProvider

SCHEMA = {
    "type": "object",
    "properties": {"body": {"type": "string"}},
    "required": ["body"],
    "additionalProperties": False,
}
GOOD_JSON = json.dumps({"body": "hello"})


def _error(cls, msg):
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    status = 404 if cls is NotFoundError else 400
    response = httpx.Response(status, request=request, json={"error": {"message": msg}})
    return cls(msg, response=response, body={"error": {"message": msg}})


class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)
        self.finish_reason = "stop"


class _Response:
    def __init__(self, content):
        self.choices = [_Choice(content)]


class _StubCompletions:
    """Raises each queued error in turn, then returns `final`."""

    def __init__(self, errors, final=GOOD_JSON):
        self.errors = list(errors)
        self.final = final
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.errors:
            raise self.errors.pop(0)
        return _Response(self.final)


def _provider(stub, model="gpt-4o", effort=None):
    p = OpenAIProvider(api_key="test", model=model, timeout_seconds=5, effort=effort)
    p._client.chat.completions = stub  # noqa: SLF001 - test seam
    return p


async def _call(provider):
    return await provider.complete_json(
        system="sys", user="usr", json_schema=SCHEMA, schema_name="s", max_tokens=100
    )


async def test_happy_path_uses_max_tokens_and_temperature_zero():
    stub = _StubCompletions([])
    result = await _call(_provider(stub))
    assert json.loads(result) == {"body": "hello"}
    assert stub.calls[0]["max_tokens"] == 100
    assert stub.calls[0]["temperature"] == 0
    assert stub.calls[0]["response_format"]["type"] == "json_schema"


async def test_switches_to_max_completion_tokens_when_rejected():
    """Reasoning models require max_completion_tokens."""
    stub = _StubCompletions([
        _error(BadRequestError, "Unsupported parameter: 'max_tokens' is not supported with this "
                                "model. Use 'max_completion_tokens' instead."),
    ])
    await _call(_provider(stub, model="o3"))
    assert len(stub.calls) == 2
    assert "max_tokens" not in stub.calls[1]
    assert stub.calls[1]["max_completion_tokens"] == 100


async def test_drops_temperature_when_rejected():
    stub = _StubCompletions([
        _error(BadRequestError, "Unsupported value: 'temperature' does not support 0 with this model."),
    ])
    await _call(_provider(stub, model="o3"))
    assert "temperature" not in stub.calls[1]


async def test_drops_reasoning_effort_when_rejected():
    stub = _StubCompletions([
        _error(BadRequestError, "Unrecognized request argument supplied: reasoning_effort"),
    ])
    await _call(_provider(stub, model="gpt-4o", effort="medium"))
    assert stub.calls[0]["reasoning_effort"] == "medium"
    assert "reasoning_effort" not in stub.calls[1]


async def test_downgrades_structured_output_then_prompts_for_json():
    """Older models reject json_schema, then json_object."""
    stub = _StubCompletions([
        _error(BadRequestError, "Invalid parameter: 'response_format' of type 'json_schema' is not supported."),
        _error(BadRequestError, "Invalid parameter: 'response_format' of type 'json_object' is not supported."),
    ])
    await _call(_provider(stub, model="gpt-4-turbo"))
    assert stub.calls[0]["response_format"]["type"] == "json_schema"
    assert stub.calls[1]["response_format"] == {"type": "json_object"}
    # Final attempt drops response_format entirely and inlines the schema.
    assert "response_format" not in stub.calls[2]
    assert "body" in stub.calls[2]["messages"][1]["content"]


async def test_adaptations_are_remembered_across_calls():
    """The constraint discovery must cost one round of retries, not one per call."""
    stub = _StubCompletions([
        _error(BadRequestError, "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."),
    ])
    provider = _provider(stub, model="o3")
    await _call(provider)
    assert len(stub.calls) == 2

    stub.calls.clear()
    await _call(provider)
    assert len(stub.calls) == 1  # no re-discovery
    assert "max_completion_tokens" in stub.calls[0]


async def test_unrecognized_400_is_not_retried_forever():
    stub = _StubCompletions([_error(BadRequestError, "Something entirely unexpected went wrong")])
    with pytest.raises(LLMError, match="rejected the request"):
        await _call(_provider(stub))
    assert len(stub.calls) == 1  # gave up immediately rather than looping


async def test_missing_model_gives_an_actionable_error():
    stub = _StubCompletions([_error(NotFoundError, "The model 'claude-opus-5' does not exist")])
    with pytest.raises(LLMError, match="LLM_MODEL"):
        await _call(_provider(stub, model="claude-opus-5"))


async def test_strips_markdown_fence_in_prompt_only_mode():
    stub = _StubCompletions([], final="```json\n{\"body\": \"fenced\"}\n```")
    result = await _call(_provider(stub))
    assert json.loads(result) == {"body": "fenced"}


async def test_empty_content_raises_llm_error():
    stub = _StubCompletions([], final="")
    with pytest.raises(LLMError, match="empty content"):
        await _call(_provider(stub))


async def test_non_json_content_raises_llm_error():
    stub = _StubCompletions([], final="I'm afraid I can't do that.")
    with pytest.raises(LLMError, match="non-JSON"):
        await _call(_provider(stub))
