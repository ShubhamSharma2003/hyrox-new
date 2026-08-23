from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_healthz():
    r = client.get("/v1/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert set(body["contexts_loaded"]) == {"category", "merchant", "customer", "trigger"}


def test_metadata_has_required_fields():
    r = client.get("/v1/metadata")
    assert r.status_code == 200
    body = r.json()
    for key in ("team_name", "team_members", "model", "approach", "contact_email", "version", "submitted_at"):
        assert key in body


def _push(scope, cid, payload, version=1):
    return client.post(
        "/v1/context",
        json={"scope": scope, "context_id": cid, "version": version, "payload": payload, "delivered_at": "2026-04-26T10:00:00Z"},
    )


def test_context_push_idempotent_and_versioned(sample_category):
    r1 = _push("category", "dentists", sample_category, version=1)
    assert r1.status_code == 200 and r1.json()["accepted"] is True

    r2 = _push("category", "dentists", sample_category, version=1)
    assert r2.status_code == 200 and r2.json()["accepted"] is True  # re-post same version, no-op success

    r3 = _push("category", "dentists", {**sample_category, "extra": True}, version=0)
    assert r3.status_code == 409
    assert r3.json()["reason"] == "stale_version"


def test_context_push_invalid_scope():
    r = client.post(
        "/v1/context",
        json={"scope": "not_a_scope", "context_id": "x", "version": 1, "payload": {}, "delivered_at": "2026-04-26T10:00:00Z"},
    )
    assert r.status_code == 400
    assert r.json()["reason"] == "invalid_scope"


def test_tick_composes_a_grounded_action(sample_category, sample_merchant, sample_trigger):
    _push("category", "dentists", sample_category)
    _push("merchant", sample_merchant["merchant_id"], sample_merchant)
    _push("trigger", sample_trigger["id"], sample_trigger)

    r = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": [sample_trigger["id"]]})
    assert r.status_code == 200
    actions = r.json()["actions"]
    assert len(actions) == 1
    action = actions[0]
    assert action["merchant_id"] == sample_merchant["merchant_id"]
    assert action["trigger_id"] == sample_trigger["id"]
    assert action["send_as"] == "vera"
    assert action["suppression_key"] == sample_trigger["suppression_key"]
    assert action["body"]
    assert action["cta"] in {"binary_yes_stop", "open_ended", "none"}


def test_tick_does_not_resend_same_suppression_key_twice(sample_category, sample_merchant, sample_trigger):
    _push("category", "dentists", sample_category)
    _push("merchant", sample_merchant["merchant_id"], sample_merchant)
    _push("trigger", sample_trigger["id"], sample_trigger)

    r1 = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": [sample_trigger["id"]]})
    assert len(r1.json()["actions"]) == 1

    r2 = client.post("/v1/tick", json={"now": "2026-04-26T10:35:00Z", "available_triggers": [sample_trigger["id"]]})
    assert len(r2.json()["actions"]) == 0  # already sent — suppressed


def test_tick_sends_at_most_one_message_per_merchant(sample_category, sample_merchant, sample_trigger):
    """Two messages to the same merchant inside one 5-minute tick reads as spam;
    the highest-urgency trigger wins and the other stays eligible later."""
    _push("category", "dentists", sample_category)
    _push("merchant", sample_merchant["merchant_id"], sample_merchant)

    low = dict(sample_trigger, id="trg_low", urgency=1, suppression_key="low:key")
    high = dict(sample_trigger, id="trg_high", urgency=5, kind="renewal_due", suppression_key="high:key")
    _push("trigger", low["id"], low)
    _push("trigger", high["id"], high)

    r = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": [low["id"], high["id"]]})
    actions = r.json()["actions"]
    assert len(actions) == 1
    assert actions[0]["trigger_id"] == "trg_high"  # urgency 5 beat urgency 1

    # The dropped trigger was never suppressed, so it can still go out later.
    r2 = client.post("/v1/tick", json={"now": "2026-04-26T10:35:00Z", "available_triggers": [low["id"]]})
    assert len(r2.json()["actions"]) == 1


def test_tick_never_exceeds_the_20_action_cap(sample_category, sample_merchant, sample_trigger):
    _push("category", "dentists", sample_category)
    trigger_ids = []
    for i in range(25):
        merchant = dict(sample_merchant, merchant_id=f"m_{i:03d}")
        _push("merchant", merchant["merchant_id"], merchant)
        trigger = dict(sample_trigger, id=f"trg_{i:03d}", merchant_id=merchant["merchant_id"],
                       suppression_key=f"key:{i}")
        _push("trigger", trigger["id"], trigger)
        trigger_ids.append(trigger["id"])

    r = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": trigger_ids})
    assert len(r.json()["actions"]) <= 20


def test_tick_skips_expired_triggers(sample_category, sample_merchant, sample_trigger):
    _push("category", "dentists", sample_category)
    _push("merchant", sample_merchant["merchant_id"], sample_merchant)
    expired = dict(sample_trigger, id="trg_expired", expires_at="2026-01-01T00:00:00Z")
    _push("trigger", expired["id"], expired)

    r = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": [expired["id"]]})
    assert r.json()["actions"] == []


def test_tick_with_unknown_trigger_returns_empty_actions():
    r = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": ["trg_does_not_exist"]})
    assert r.status_code == 200
    assert r.json()["actions"] == []


def test_reply_end_to_end_customer_facing(sample_customer, sample_merchant, sample_category):
    _push("category", "dentists", sample_category)
    _push("merchant", sample_merchant["merchant_id"], sample_merchant)
    _push("customer", sample_customer["customer_id"], sample_customer)

    r = client.post(
        "/v1/reply",
        json={
            "conversation_id": "conv_customer_1",
            "merchant_id": sample_merchant["merchant_id"],
            "customer_id": sample_customer["customer_id"],
            "from_role": "customer",
            "message": "Thank you for contacting us! Our team will respond shortly.",
            "received_at": "2026-04-26T10:45:00Z",
            "turn_number": 2,
        },
    )
    assert r.status_code == 200
    assert r.json()["action"] == "send"  # first strike -> lightweight nudge, not an immediate end


def test_teardown_clears_state(sample_category):
    _push("category", "dentists", sample_category)
    assert client.get("/v1/healthz").json()["contexts_loaded"]["category"] == 1
    r = client.post("/v1/teardown")
    assert r.status_code == 200
    assert client.get("/v1/healthz").json()["contexts_loaded"]["category"] == 0


def test_reply_response_omits_null_fields(sample_category, sample_merchant):
    """The official harness reads optional fields as `data.get("body", "")`,
    whose default only applies to ABSENT keys. A present-but-null `body`
    returns None and crashes its `.lower()` call (judge_simulator.py 576/751/
    786), failing the scenario even when ending was the right call. So an
    `end`/`wait` must omit `body` rather than send null."""
    _push("category", "dentists", sample_category)
    _push("merchant", sample_merchant["merchant_id"], sample_merchant)

    r = client.post(
        "/v1/reply",
        json={
            "conversation_id": "conv_null_check",
            "merchant_id": sample_merchant["merchant_id"],
            "from_role": "merchant",
            "message": "Stop messaging me. This is useless spam.",
            "turn_number": 2,
        },
    )
    assert r.status_code == 200
    payload = r.json()
    assert None not in payload.values()
    # Emulate the harness's exact access pattern: this must not raise.
    payload.get("body", "").lower()


def test_tick_actions_omit_null_fields(sample_category, sample_merchant, sample_trigger):
    _push("category", "dentists", sample_category)
    _push("merchant", sample_merchant["merchant_id"], sample_merchant)
    _push("trigger", sample_trigger["id"], sample_trigger)

    r = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": [sample_trigger["id"]]})
    assert r.status_code == 200
    actions = r.json()["actions"]
    assert actions, "expected at least one composed action"
    for action in actions:
        assert None not in action.values()
        action.get("body", "").lower()
