from conversation_handlers import ConversationState, respond


def test_standalone_respond_persists_strikes_across_calls():
    """Regression test: each respond() call rebuilds its own ConversationStore,
    so strike counters must round-trip through ConversationState explicitly —
    otherwise every call looks like a fresh conversation and the bot never
    escalates from nudge to end."""
    state = ConversationState(conversation_id="conv_demo_test", merchant_id="m_demo")
    auto_msg = "Thank you for contacting us! Our team will respond shortly."

    d1 = respond(state, auto_msg, provider=None)
    assert d1["action"] == "send"
    assert state.auto_reply_strikes == 1

    d2 = respond(state, auto_msg, provider=None)
    assert d2["action"] == "end"
    assert state.auto_reply_strikes == 2

    # state.turns captured both sides of the first exchange plus the second incoming message
    assert [t["role"] for t in state.turns] == ["merchant", "bot", "merchant"]
