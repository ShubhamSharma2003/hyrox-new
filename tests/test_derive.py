from app.derive import derive_conversation_id, derive_send_as, derive_suppression_key, derive_template


def test_send_as_switches_on_customer_presence(sample_customer):
    assert derive_send_as(None) == "vera"
    assert derive_send_as(sample_customer) == "merchant_on_behalf"


def test_suppression_key_prefers_the_trigger_value(sample_trigger, sample_merchant):
    assert derive_suppression_key(sample_trigger, sample_merchant) == "research:dentists:2026-W17"


def test_suppression_key_synthesized_when_trigger_omits_it(sample_merchant):
    """Judge-injected triggers may not carry one; dedup must still work."""
    trigger = {"id": "trg_new", "kind": "perf_dip"}
    key = derive_suppression_key(trigger, sample_merchant)
    assert "perf_dip" in key
    assert sample_merchant["merchant_id"] in key


def test_conversation_id_is_decodable(sample_merchant, sample_trigger):
    conv_id = derive_conversation_id(sample_merchant, sample_trigger)
    assert sample_merchant["merchant_id"] in conv_id
    assert sample_trigger["id"] in conv_id


def test_template_merchant_facing(sample_merchant, sample_trigger):
    name, params = derive_template(sample_merchant, sample_trigger, None)
    assert name == "vera_research_digest_v1"
    assert params[0] == "Meera"  # owner first name for merchant-facing
    assert "Dr. Meera's Dental Clinic" in params


def test_template_customer_facing(sample_merchant, sample_trigger, sample_customer):
    name, params = derive_template(sample_merchant, sample_trigger, sample_customer)
    assert name.startswith("merchant_")
    assert params[0] == "Priya"  # customer name for customer-facing


def test_template_handles_sparse_identity(sample_trigger):
    name, params = derive_template({"merchant_id": "m_x", "identity": {}}, sample_trigger, None)
    assert name
    assert all(p for p in params)  # no empty-string params
