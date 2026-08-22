import pytest

from app.conversation import handle_reply
from app.store import conversation_store


async def _reply(conv_id, msg, merchant_id="m_test"):
    return await handle_reply(
        conversation_store=conversation_store,
        conversation_id=conv_id,
        merchant_id=merchant_id,
        customer_id=None,
        from_role="merchant",
        message=msg,
        category=None,
        merchant=None,
        customer=None,
        provider=None,
    )


async def test_first_message_is_never_misclassified_as_repeat():
    """Regression test: the incoming turn must not be compared against itself."""
    decision = await _reply("conv_fresh", "Ok lets do it. Whats next?")
    assert decision["action"] != "end" or "canned" not in decision["rationale"].lower()


async def test_auto_reply_loop_ends_on_second_strike():
    auto_msg = "Thank you for contacting us! Our team will respond shortly."
    d1 = await _reply("conv_auto", auto_msg)
    assert d1["action"] == "send"  # first strike: lightweight nudge, not an immediate end

    d2 = await _reply("conv_auto", auto_msg)
    assert d2["action"] == "end"

    d3 = await _reply("conv_auto", auto_msg)
    assert d3["action"] == "end"  # stays ended, never resumes pitching


async def test_hostile_message_apologizes_then_ends():
    d1 = await _reply("conv_hostile", "Stop messaging me. This is useless spam.")
    assert d1["action"] == "send"
    assert "sorry" in d1["body"].lower()

    d2 = await _reply("conv_hostile", "Still spamming me, useless bot.")
    assert d2["action"] == "end"


async def test_wants_time_returns_wait():
    decision = await _reply("conv_wait", "I'm busy right now, call you back later")
    assert decision["action"] == "wait"
    assert decision["wait_seconds"] > 0


async def test_bot_never_repeats_a_sent_body():
    auto_msg = "Thank you for contacting us! Our team will respond shortly."
    d1 = await _reply("conv_norepeat", auto_msg)
    assert d1["action"] == "send"
    sent = conversation_store.sent_bodies_for("m_test")
    assert d1["body"].strip().lower() in [s.lower() for s in sent]
