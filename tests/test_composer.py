import json

import pytest

from app.composer import compose_cached
from app.llm.base import LLMProvider


class FakeProvider(LLMProvider):
    """Returns a fresh, non-deterministic body each call so tests can prove
    compose_cached (not incidental determinism) is what makes repeats stable."""

    def __init__(self, responses: list[dict]):
        self._responses = list(responses)
        self.calls = 0

    @property
    def name(self) -> str:
        return "fake"

    async def complete_json(self, *, system, user, json_schema, schema_name, max_tokens) -> str:
        self.calls += 1
        idx = min(self.calls - 1, len(self._responses) - 1)
        return json.dumps(self._responses[idx])


async def test_compose_cached_memoizes_on_exact_input(sample_category, sample_merchant, sample_trigger):
    provider = FakeProvider(
        [
            {"body": "First draft, call number one", "cta": "open_ended", "rationale": "r1"},
            {"body": "SECOND CALL WOULD BE DIFFERENT", "cta": "open_ended", "rationale": "r2"},
        ]
    )

    first = await compose_cached(
        category=sample_category,
        merchant=sample_merchant,
        trigger=sample_trigger,
        customer=None,
        previously_sent_bodies=[],
        provider=provider,
    )
    second = await compose_cached(
        category=sample_category,
        merchant=sample_merchant,
        trigger=sample_trigger,
        customer=None,
        previously_sent_bodies=[],
        provider=provider,
    )

    assert first == second
    assert provider.calls == 1  # second call was served from cache, never hit the provider


async def test_compose_cached_different_input_bypasses_cache(sample_category, sample_merchant, sample_trigger):
    provider = FakeProvider([{"body": "draft one", "cta": "open_ended", "rationale": "r1"}])
    result_a = await compose_cached(
        category=sample_category, merchant=sample_merchant, trigger=sample_trigger,
        customer=None, previously_sent_bodies=[], provider=provider,
    )
    other_trigger = dict(sample_trigger, id="trg_other", suppression_key="different:key")
    result_b = await compose_cached(
        category=sample_category, merchant=sample_merchant, trigger=other_trigger,
        customer=None, previously_sent_bodies=[], provider=provider,
    )
    assert provider.calls == 2
    assert result_a["body"] == result_b["body"] == "draft one"  # same content, different cache entries


async def test_compose_retries_once_on_validation_failure_then_succeeds(sample_category, sample_merchant, sample_trigger):
    provider = FakeProvider(
        [
            {"body": "This is 100% safe and guaranteed", "cta": "open_ended", "rationale": "bad, has taboo word"},
            {"body": "A clean second draft with no taboo words", "cta": "open_ended", "rationale": "fixed"},
        ]
    )
    result = await compose_cached(
        category=sample_category, merchant=sample_merchant, trigger=sample_trigger,
        customer=None, previously_sent_bodies=[], provider=provider,
    )
    assert provider.calls == 2
    assert result["body"] == "A clean second draft with no taboo words"


async def test_compose_falls_back_after_exhausting_retries(sample_category, sample_merchant, sample_trigger):
    bad_response = {"body": "This is 100% safe and guaranteed", "cta": "open_ended", "rationale": "still bad"}
    provider = FakeProvider([bad_response, bad_response])
    result = await compose_cached(
        category=sample_category, merchant=sample_merchant, trigger=sample_trigger,
        customer=None, previously_sent_bodies=[], provider=provider,
    )
    assert provider.calls == 2
    assert "Fallback composer" in result["rationale"]


async def test_compose_uses_fallback_directly_when_no_provider(sample_category, sample_merchant, sample_trigger):
    result = await compose_cached(
        category=sample_category, merchant=sample_merchant, trigger=sample_trigger,
        customer=None, previously_sent_bodies=[], provider=None,
    )
    assert "Fallback composer" in result["rationale"]
