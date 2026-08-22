from app.fallback import fallback_apology, fallback_compose, fallback_nudge, fallback_reply


def test_fallback_compose_merchant_facing_is_grounded(sample_category, sample_merchant, sample_trigger):
    result = fallback_compose(sample_category, sample_merchant, sample_trigger, None)
    assert result["body"]
    assert result["cta"] in {"binary_yes_stop", "open_ended", "none"}
    # Must use the merchant's real first name and real active offer, not invented facts.
    assert "Meera" in result["body"]
    assert "Dental Cleaning @ ₹299" in result["body"]
    # Must not invent a number that isn't in the context.
    assert "2.1%" in result["body"]  # from merchant.performance.ctr, present in context


def test_fallback_compose_customer_facing_is_grounded(sample_category, sample_merchant, sample_trigger, sample_customer):
    result = fallback_compose(sample_category, sample_merchant, sample_trigger, sample_customer)
    assert result["body"]
    assert "Priya" in result["body"]
    assert result["cta"] in {"binary_yes_stop", "open_ended", "none"}


def test_fallback_compose_never_crashes_on_sparse_merchant(sample_category, sample_trigger):
    sparse_merchant = {"merchant_id": "m_x", "identity": {}, "performance": {}, "offers": []}
    result = fallback_compose(sample_category, sparse_merchant, sample_trigger, None)
    assert result["body"]
    assert result["cta"] in {"binary_yes_stop", "open_ended", "none"}


def test_fallback_reply_ends_gracefully():
    result = fallback_reply("anything")
    assert result["action"] == "end"


def test_fallback_nudge_and_apology_shapes():
    nudge = fallback_nudge()
    assert nudge["action"] == "send"
    assert nudge["body"]

    apology = fallback_apology()
    assert apology["action"] == "send"
    assert apology["body"]
