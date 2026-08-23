from app.validation import (
    contains_hostile_language,
    looks_like_canned_auto_reply,
    signals_explicit_commitment,
    signals_wants_time,
    validate_compose_output,
    validate_reply_output,
)


def test_valid_compose_output_passes(sample_category):
    result = validate_compose_output(
        {"body": "Dr. Meera, your CTR is 2.1%.", "cta": "open_ended", "rationale": "why"},
        category=sample_category,
        previously_sent_bodies=[],
    )
    assert result.ok


def test_empty_body_is_hard_error(sample_category):
    result = validate_compose_output(
        {"body": "   ", "cta": "open_ended", "rationale": "why"},
        category=sample_category,
        previously_sent_bodies=[],
    )
    assert not result.ok
    assert any("empty" in e for e in result.hard_errors)


def test_invalid_cta_is_hard_error(sample_category):
    result = validate_compose_output(
        {"body": "Hi", "cta": "multi_choice", "rationale": "why"},
        category=sample_category,
        previously_sent_bodies=[],
    )
    assert not result.ok


def test_taboo_vocabulary_is_hard_error(sample_category):
    result = validate_compose_output(
        {"body": "This treatment is 100% safe and guaranteed!", "cta": "none", "rationale": "why"},
        category=sample_category,
        previously_sent_bodies=[],
    )
    assert not result.ok
    assert any("taboo" in e.lower() for e in result.hard_errors)


def test_exact_repetition_is_hard_error(sample_category):
    result = validate_compose_output(
        {"body": "Hello there, want an update?", "cta": "open_ended", "rationale": "why"},
        category=sample_category,
        previously_sent_bodies=["hello there, want an update?"],
    )
    assert not result.ok


def test_reply_output_requires_body_when_sending():
    result = validate_reply_output({"action": "send", "body": "", "cta": "open_ended"}, previously_sent_bodies=[])
    assert not result.ok


def test_reply_wait_action_is_fine_without_body():
    result = validate_reply_output({"action": "wait", "wait_seconds": 1800}, previously_sent_bodies=[])
    assert result.ok


def test_hostile_language_detected():
    assert contains_hostile_language("Stop messaging me. This is useless spam.")
    assert not contains_hostile_language("Sounds good, tell me more")


def test_canned_auto_reply_detected():
    assert looks_like_canned_auto_reply("Thank you for contacting us! Our team will respond shortly.")
    assert not looks_like_canned_auto_reply("Yes, send me the abstract")


def test_commitment_detected():
    assert signals_explicit_commitment("Ok lets do it. Whats next?")
    assert signals_explicit_commitment("haan kar do")
    assert not signals_explicit_commitment("maybe later")


def test_wants_time_detected():
    assert signals_wants_time("I'm busy right now, call you back later")
    assert not signals_wants_time("Yes let's do it")


def test_commitment_detection_covers_real_accept_phrasings():
    """The brief's own canonical accept, a bare yes, Hindi accepts, and the
    "I want to join" intent named in challenge-brief.md §4 as production
    Vera's #2 failure mode. A substring-only marker list missed all of them,
    which left the never-end-on-a-yes floor in app.conversation unreachable."""
    for message in [
        "Yes, send me the abstract",
        "yes",
        "ok start it",
        "start it",
        "do it",
        "haan bhej do",
        "ha bhejo",
        "theek hai",
        "ji haan",
        "I want to join",
        "yes I want to join",
        "Mujhe magicpin judrna hai.",
        "sign me up",
    ]:
        assert signals_explicit_commitment(message), message


def test_commitment_detection_rejects_refusals_questions_and_deferrals():
    """Precision matters as much as recall: a false positive sends an
    action acknowledgement ("Done - drafting it now") to someone who asked a
    question or declined."""
    for message in [
        "not interested",
        "no thanks",
        "don't send this again",
        "stop messaging me",
        "nahi chahiye",
        "what do you mean",
        "do you have pricing?",
        "starting price?",
        "how much does it cost",
        "who is this",
        "is that a yes",
        "maybe later",
    ]:
        assert not signals_explicit_commitment(message), message


def test_deferral_outranks_affirmative_word():
    """"ok, call you back later" must stay a deferral so the wait floor in
    app.conversation still fires instead of an action acknowledgement."""
    assert not signals_explicit_commitment("ok, call you back later")
    assert not signals_explicit_commitment("sure, give me time")
