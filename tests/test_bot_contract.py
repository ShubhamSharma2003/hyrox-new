"""Tests for the two contracts bot.py must satisfy — challenge-brief.md §7.1's
compose() signature/return keys, and challenge-testing-brief.md §7's `bot:app`."""
import bot


def test_bot_exports_app_for_uvicorn():
    """`uvicorn bot:app` must work (challenge-testing-brief.md §7)."""
    assert bot.app is not None
    paths = {r.path for r in bot.app.routes if hasattr(r, "methods")}
    for required in ("/v1/healthz", "/v1/metadata", "/v1/context", "/v1/tick", "/v1/reply"):
        assert required in paths


def test_compose_returns_all_five_required_keys(sample_category, sample_merchant, sample_trigger):
    """challenge-brief.md §7.1: body, cta, send_as, suppression_key, rationale."""
    result = bot.compose(sample_category, sample_merchant, sample_trigger, None)
    assert set(result) == {"body", "cta", "send_as", "suppression_key", "rationale"}
    assert result["body"]
    assert result["cta"] in {"binary_yes_stop", "open_ended", "none"}
    assert result["send_as"] == "vera"
    assert result["suppression_key"] == sample_trigger["suppression_key"]


def test_compose_customer_facing_sets_merchant_on_behalf(
    sample_category, sample_merchant, sample_trigger, sample_customer
):
    result = bot.compose(sample_category, sample_merchant, sample_trigger, sample_customer)
    assert result["send_as"] == "merchant_on_behalf"


def test_compose_is_deterministic(sample_category, sample_merchant, sample_trigger):
    first = bot.compose(sample_category, sample_merchant, sample_trigger, None)
    second = bot.compose(sample_category, sample_merchant, sample_trigger, None)
    assert first == second


def test_compose_optional_customer_arg_defaults(sample_category, sample_merchant, sample_trigger):
    """The §7.1 signature has customer defaulting to None — callers may omit it."""
    result = bot.compose(sample_category, sample_merchant, sample_trigger)
    assert result["send_as"] == "vera"
