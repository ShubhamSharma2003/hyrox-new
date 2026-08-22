from app.store import ContextStore, ConversationStore, Turn


def test_push_new_context_accepted():
    store = ContextStore()
    accepted, reason, current = store.push("merchant", "m_1", 1, {"a": 1})
    assert accepted is True
    assert reason is None
    assert store.get("merchant", "m_1") == {"a": 1}


def test_repost_same_version_is_noop_success():
    store = ContextStore()
    store.push("merchant", "m_1", 3, {"a": 1})
    accepted, reason, current = store.push("merchant", "m_1", 3, {"a": 1})
    assert accepted is True
    assert reason is None


def test_higher_version_replaces_atomically():
    store = ContextStore()
    store.push("merchant", "m_1", 1, {"a": 1})
    accepted, _, _ = store.push("merchant", "m_1", 2, {"a": 2})
    assert accepted is True
    assert store.get("merchant", "m_1") == {"a": 2}


def test_stale_version_rejected():
    store = ContextStore()
    store.push("merchant", "m_1", 5, {"a": 1})
    accepted, reason, current_version = store.push("merchant", "m_1", 3, {"a": 2})
    assert accepted is False
    assert reason == "stale_version"
    assert current_version == 5
    # payload must not have been overwritten by the stale push
    assert store.get("merchant", "m_1") == {"a": 1}


def test_counts_by_scope():
    store = ContextStore()
    store.push("category", "dentists", 1, {})
    store.push("merchant", "m_1", 1, {})
    store.push("merchant", "m_2", 1, {})
    counts = store.counts()
    assert counts == {"category": 1, "merchant": 2, "customer": 0, "trigger": 0}


def test_conversation_store_anti_repetition_is_per_merchant():
    store = ConversationStore()
    store.record_sent_body("m_1", "Hello there")
    assert store.was_body_sent("m_1", "hello   there") is True  # normalized match
    assert store.was_body_sent("m_1", "Something else") is False
    assert store.was_body_sent("m_2", "Hello there") is False


def test_suppression_dedup():
    store = ConversationStore()
    assert store.is_suppressed("research:dentists:2026-W17") is False
    store.mark_suppressed("research:dentists:2026-W17")
    assert store.is_suppressed("research:dentists:2026-W17") is True


def test_conversation_turns_accumulate():
    store = ConversationStore()
    conv = store.get_or_create("conv_1", merchant_id="m_1")
    store.append_turn("conv_1", Turn(ts=0.0, role="bot", body="hi"))
    store.append_turn("conv_1", Turn(ts=1.0, role="merchant", body="hey"))
    assert [t.body for t in conv.turns] == ["hi", "hey"]
