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


def test_fallback_never_leaks_opaque_digest_id_into_copy(sample_category, sample_merchant, sample_trigger):
    """trigger.payload carries only `top_item_id`; the merchant-readable title
    lives on the CategoryContext digest item. Printing the raw id put an
    internal database key into a WhatsApp message."""
    result = fallback_compose(sample_category, sample_merchant, sample_trigger, None)
    assert "d_001" not in result["body"]
    assert "3-month recall beats 6-month" in result["body"]


def test_fallback_falls_back_to_kind_when_digest_id_unresolvable(sample_category, sample_merchant, sample_trigger):
    """An injected trigger can reference a digest item we were never sent.
    That must degrade to the trigger kind, never to the bare id."""
    sample_trigger["payload"] = {"category": "dentists", "top_item_id": "d_never_pushed"}
    result = fallback_compose(sample_category, sample_merchant, sample_trigger, None)
    assert "d_never_pushed" not in result["body"]
    assert result["body"]


def test_fallback_humanizes_snake_case_payload_values(sample_category, sample_merchant, sample_trigger):
    sample_trigger["kind"] = "recall_due"
    sample_trigger["payload"] = {"service_due": "6_month_cleaning"}
    result = fallback_compose(sample_category, sample_merchant, sample_trigger, None)
    assert "6 month cleaning" in result["body"]
    assert "6_month_cleaning" not in result["body"]


def test_fallback_formats_metric_movement(sample_category, sample_merchant, sample_trigger):
    sample_trigger["kind"] = "perf_dip"
    sample_trigger["payload"] = {"metric": "calls", "delta_pct": -0.5, "window": "7d"}
    result = fallback_compose(sample_category, sample_merchant, sample_trigger, None)
    assert "calls moved -50%" in result["body"]
    assert "7d" in result["body"]
