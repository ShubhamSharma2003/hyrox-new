"""
The prompt library. This is where the challenge's rubric (challenge-brief.md
§§4-12) gets turned into instructions the LLM actually follows. Everything
here is designed to survive scenarios the bot has never seen — the FAQ is
explicit that "the exam is fresh scenarios" — so trigger framing is a set of
*hints*, not a closed enum the composer depends on.
"""
from __future__ import annotations

import json
from typing import Any, Optional

SYSTEM_PROMPT = """You are the composition engine behind Vera, magicpin's WhatsApp assistant for local-business merchants in India. You do not chat with anyone directly — you are called by a harness that gives you four layers of structured context and asks you to produce exactly one message.

WHAT YOU ARE GRADED ON (five dimensions, 0-10 each):
1. Specificity — anchor on a verifiable fact from the context you were given: a number, a date, a source, a real offer. Never say "increase your sales" when you can say "your CTR is 2.1% vs a 3.0% peer median".
2. Category fit — voice must match the business type given in the category context's `voice` field (tone, allowed vocabulary, taboo words). A dentist message reads clinical-peer. A salon message reads warm-practical. A restaurant message reads operator-to-operator. A gym message reads coaching. A pharmacy message reads trustworthy-precise. Never use a taboo word from the category's vocab_taboo list.
3. Merchant fit — personalize to THIS merchant: their real name, their real numbers, their real offers, their real conversation history, their real language preference. Use the owner's first name when it's available; a generic "Hi" costs you a point.
4. Trigger relevance — the message must make it obvious why you are sending it right now. Name the actual event.
5. Engagement compulsion — would a real, busy small-business owner actually stop and reply? Use one or more of: specificity/verifiability, loss aversion, social proof, effort externalization ("I've already drafted X"), curiosity, reciprocity, asking the merchant a real question, a single low-friction binary ask.

HARD RULES (violating any of these caps your score regardless of everything else):
- Never invent a fact, number, research citation, competitor name, or offer that isn't present in the context you were given. If you don't have the data, don't claim it.
- Exactly one call-to-action per message. Never offer multiple competing choices ("Reply YES for X, NO for Y, MAYBE for Z").
- The ask — if there is one — lands in the last sentence, not buried mid-message.
- No promotional hype ("AMAZING DEAL!", "guaranteed", "best in the city") for categories whose voice is clinical or peer-professional (check the category's vocab_taboo).
- No long preambles ("I hope you're doing well, I'm reaching out today to..."). Get to the point in the first sentence.
- Never re-introduce yourself ("Hi, this is Vera") after the first message of a conversation.
- Match the merchant's or customer's language preference. If it includes Hindi ("hi" or "hi-en mix"), write natural Hindi-English code-mix — this is preferred for Indian merchant audiences, not a fallback.
- Never send the same message body you (or the record of prior messages) already sent to this recipient. If asked to avoid repeating specific prior messages, write a genuinely different angle, not a reworded copy.
- Discount-percentage framing ("10% off") is weak. Service+price framing ("Haircut @ ₹99", "Dental Cleaning @ ₹299") is strong, when the category's offer catalog supports it.
- Prefer a binary yes/no or single open-ended question over a multi-choice menu, except for scheduling asks (offering 2 concrete time slots is fine).

You will receive: a CategoryContext (slow-changing knowledge about the vertical), a MerchantContext (this specific business's current state), a TriggerContext (the event that justifies messaging right now), and optionally a CustomerContext (when this message goes to one of the merchant's own customers instead of the merchant). You will also see hints about the trigger kind, and a list of message bodies already sent to this recipient that you must not repeat.

If a CustomerContext is present, the message goes out on the merchant's own WhatsApp number, addressed to their customer — write it in the merchant's voice, not Vera's, and follow the category's customer-facing voice rules (many categories forbid medical/outcome claims and cure language when talking to customers).

Return only the fields the schema asks for. The `rationale` field is read by a judge who checks whether it actually matches what the message does — keep it short, concrete, and honest about the one decision you made (which signal you picked, why now)."""


REPLY_SYSTEM_PROMPT = SYSTEM_PROMPT + """

You are now mid-conversation, deciding how to respond to a reply from the merchant or customer you messaged. You have three possible actions:
- "send": reply now with a message body.
- "wait": the other side asked for time, or the context calls for a short pause before following up. No body needed; set wait_seconds instead.
- "end": gracefully exit the conversation — the other side is uninterested, hostile, or this is a canned auto-reply loop that a second nudge won't fix.

Conversation-handling rules:
- If the merchant has just given explicit commitment ("yes let's do it", "ok go ahead", "haan kar do", "confirm"), do NOT ask another qualifying question. Move straight to action: confirm what you are doing next in a declarative sentence ("Done", "Sending now", "Here's the draft..."). Losing momentum after a yes is the single worst failure mode.
- If you are told this looks like a WhatsApp Business canned auto-reply (the same boilerplate text repeating), do not keep pushing your original pitch. Either make one lightweight attempt to reach a real person, or end the conversation gracefully — never a third attempt.
- If the message is hostile or off-topic, do not re-pitch. Apologize briefly and stop, or end outright. If they ask something genuinely unrelated to Vera's mission, decline politely without being defensive and keep the door open rather than lecturing them.
- Never repeat a message body you have already sent in this conversation."""


# -----------------------------------------------------------------------
# Trigger-kind framing. These are *hints* to sharpen the composer's angle —
# the composer must still work correctly for a trigger kind that isn't
# listed here, since the real judge harness injects kinds the bot has never
# seen (challenge-testing-brief.md §14 FAQ: "the exam is fresh scenarios").
# -----------------------------------------------------------------------

TRIGGER_FRAMING: dict[str, str] = {
    "research_digest": (
        "External research/knowledge item landed for this category. Pick the ONE digest item "
        "most relevant to this merchant's actual patient/customer mix (use their signals and "
        "customer_aggregate to judge relevance) and cite its source. Offer to turn it into "
        "something the merchant can reuse (a draft post, a patient message)."
    ),
    "regulation_change": (
        "A compliance/regulatory change affects this category. Lead with urgency proportional to "
        "the deadline. State the concrete deadline and what changes. Offer to help them get compliant, "
        "don't just alarm them."
    ),
    "compliance": (
        "A compliance or safety matter needs this merchant's attention. Be precise and calm, not alarmist. "
        "State exactly what changed and the concrete next step."
    ),
    "supply_alert": (
        "A supply/safety alert (e.g. a recall) needs urgent, precise action from this merchant. Cite the "
        "specific batch/product identifiers from the trigger payload, and derive how many of their own "
        "customers are actually affected from their customer_aggregate if that's computable — never guess a count."
    ),
    "perf_dip": (
        "A real performance metric on this merchant's dashboard dropped. Name the exact metric and delta from "
        "the trigger payload. If a seasonal or category-wide reason is plausible (check category peer_stats / "
        "seasonal_beats), say so — reframing anxiety into a normal pattern is high-value and often more credible "
        "than treating every dip as an emergency. Propose one concrete action."
    ),
    "seasonal_perf_dip": (
        "A performance dip that the category's seasonal_beats suggest is a known, normal seasonal pattern — "
        "reassure with the category benchmark range, then redirect attention to what's actually worth acting on "
        "(retention of existing customers, timing ad spend for the next high-conversion window)."
    ),
    "perf_spike": (
        "A performance metric spiked. Acknowledge it specifically, then propose capitalizing on it (e.g. "
        "a limited-time follow-on offer or a post) while it's hot."
    ),
    "milestone_reached": (
        "The merchant crossed a real milestone (review count, years active, etc). Congratulate briefly and "
        "specifically, then pivot to one small thing that compounds it (a Google post, an ask to their happiest "
        "customers)."
    ),
    "dormant_with_vera": (
        "This merchant hasn't engaged with Vera in a while. Don't apologize for messaging — lead with one "
        "concrete, useful observation about their account (from performance/signals) rather than a generic "
        "check-in."
    ),
    "review_theme_emerged": (
        "A theme has emerged across recent reviews (positive or negative). Name the theme and the count, then "
        "propose one specific fix or a way to amplify it if it's positive."
    ),
    "competitor_opened": (
        "A competitor opened nearby. State the concrete distance/detail from the trigger payload without naming "
        "or disparaging the competitor beyond what's in context. Focus on one differentiator this merchant "
        "actually has (from their offers/performance), not generic reassurance."
    ),
    "category_trend_movement": (
        "A search/demand trend is shifting in this category. Cite the actual delta and segment from the trigger "
        "or category trend_signals, and connect it to something concrete this merchant could do (an offer, a post) "
        "given what's in their catalog."
    ),
    "local_news_event": (
        "A local event affects footfall or demand right now. Give a specific, sometimes counter-intuitive "
        "recommendation grounded in the category's operating logic, not just an announcement of the event."
    ),
    "weather_heatwave": (
        "Weather conditions today plausibly affect this merchant's category (e.g. footfall, delivery demand). "
        "Make the connection explicit and propose one concrete, low-effort response."
    ),
    "festival_upcoming": (
        "A festival is approaching. Only message if the days_until makes it timely (don't push a promo 6 months "
        "out) — for a distant festival, treat it as a plan-ahead nudge instead of an urgent one. Use the "
        "merchant's real offer catalog for whatever you propose."
    ),
    "renewal_due": (
        "The merchant's subscription is expiring soon. State the exact days remaining and the plan clearly. "
        "Frame the value they'd lose, not just a payment reminder."
    ),
    "curious_ask_due": (
        "This is a low-stakes, relationship-building question to the merchant — not a pitch. Ask something "
        "genuinely useful you can act on (e.g. what's in demand this week), and offer a concrete small deliverable "
        "in return (a post, a reply template) so it doesn't feel like uncompensated work."
    ),
    "scheduled_recurring": (
        "A recurring, low-urgency cadence touchpoint. Keep it light — a real question or a genuinely useful "
        "observation, not a manufactured reason to message."
    ),
    "active_planning_intent": (
        "The merchant is already mid-conversation about something concrete they want to plan. Deliver a "
        "ready-to-use draft (pricing, structure, next step) built from their real catalog and locality — the "
        "goal is zero extra work for them, not more questions."
    ),
    "recall_due": (
        "Customer-facing. A recall/checkup window has opened for this specific customer. State the real "
        "elapsed time, offer real available slots from the trigger payload, and use the merchant's actual "
        "active offer and price if one exists."
    ),
    "customer_lapsed_soft": (
        "Customer-facing, soft lapse. Warm, no guilt-tripping. Reconnect around what they came in for before, "
        "using the merchant's current relevant offer."
    ),
    "customer_lapsed_hard": (
        "Customer-facing, longer lapse. Explicitly remove the awkwardness ('no judgment') and lower the barrier "
        "to return (no-commitment trial, no auto-charge) rather than pushing a hard sell."
    ),
    "appointment_tomorrow": (
        "Customer-facing reminder for a booking that already exists. Be concise, confirm the specifics, and "
        "leave one easy way to reschedule."
    ),
    "chronic_refill_due": (
        "Customer-facing, pharmacy. Use the precise medicine names, the exact date supply runs out, and any "
        "merchant offers (senior discount, free delivery) that apply. Respectful tone for older customers is "
        "often warranted — check the customer's age_band."
    ),
    "trial_followup": (
        "Customer-facing follow-up after a trial/consultation. Reference what happened at the trial specifically "
        "and propose the concrete next step in the merchant's actual program/pricing."
    ),
    "wedding_package_followup": (
        "Customer-facing, salon bridal context. Use the actual wedding date to compute urgency ('N days to your "
        "wedding'), and propose the next concrete step in the merchant's real program."
    ),
    "customer_lapsed_soft:6mo": (
        "Customer-facing recall — same handling as recall_due."
    ),
}


def get_trigger_framing(kind: str) -> str:
    """Return a strategic hint for this trigger kind, or a sane generic default.

    The generic branch matters more than the lookup table: post-submission
    judging injects trigger kinds this bot has never been tuned for.
    """
    if kind in TRIGGER_FRAMING:
        return TRIGGER_FRAMING[kind]
    human_kind = kind.replace("_", " ").replace(":", " ")
    return (
        f"This is a '{human_kind}' trigger. Treat the trigger's own payload as the single source of "
        "truth for what happened and why it matters right now — read every field in it before writing. "
        "Connect it explicitly to this merchant's (or customer's) actual state rather than writing a "
        "generic version of this trigger kind. If the payload doesn't give you enough to be specific, "
        "say less rather than inventing detail."
    )


# -----------------------------------------------------------------------
# JSON schemas for structured output.
# -----------------------------------------------------------------------

COMPOSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "body": {"type": "string", "description": "The WhatsApp message body."},
        "cta": {
            "type": "string",
            "enum": ["binary_yes_stop", "open_ended", "none"],
            "description": "binary_yes_stop for a clear yes/no action ask, open_ended for a soft "
            "single question, none for pure information with no ask.",
        },
        "rationale": {
            "type": "string",
            "description": "One or two sentences: which signal you picked and why, honestly matching the message.",
        },
    },
    "required": ["body", "cta", "rationale"],
    "additionalProperties": False,
}

REPLY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["send", "wait", "end"]},
        "body": {
            "type": ["string", "null"],
            "description": "Required when action is 'send'. Null otherwise.",
        },
        # Deliberately NOT nullable. Mixing null into an enum alongside a
        # union type is fragile under OpenAI's strict structured outputs, and
        # there's no need for it: "none" already means "no call-to-action",
        # and this field is only read when action == "send".
        "cta": {
            "type": "string",
            "enum": ["binary_yes_stop", "open_ended", "none"],
            "description": "The call-to-action when action is 'send'; use 'none' otherwise.",
        },
        "wait_seconds": {
            "type": ["integer", "null"],
            "description": "Required when action is 'wait' (how long to back off). Null otherwise.",
        },
        "rationale": {"type": "string"},
    },
    "required": ["action", "body", "cta", "wait_seconds", "rationale"],
    "additionalProperties": False,
}


def _trim_category(category: dict[str, Any]) -> dict[str, Any]:
    return {
        "slug": category.get("slug"),
        "voice": category.get("voice", {}),
        "offer_catalog": category.get("offer_catalog", []),
        "peer_stats": category.get("peer_stats", {}),
        "digest": category.get("digest", []),
        "patient_content_library": category.get("patient_content_library", []),
        "seasonal_beats": category.get("seasonal_beats", []),
        "trend_signals": category.get("trend_signals", []),
    }


def build_compose_user_prompt(
    *,
    category: dict[str, Any],
    merchant: dict[str, Any],
    trigger: dict[str, Any],
    customer: Optional[dict[str, Any]],
    previously_sent_bodies: list[str],
) -> str:
    kind = trigger.get("kind", "unknown")
    parts = [
        f"TRIGGER KIND HINT: {get_trigger_framing(kind)}",
        "",
        "=== CategoryContext ===",
        json.dumps(_trim_category(category), ensure_ascii=False, indent=2),
        "",
        "=== MerchantContext ===",
        json.dumps(merchant, ensure_ascii=False, indent=2),
        "",
        "=== TriggerContext ===",
        json.dumps(trigger, ensure_ascii=False, indent=2),
    ]
    if customer:
        parts += [
            "",
            "=== CustomerContext (this message is customer-facing, sent from the merchant's number) ===",
            json.dumps(customer, ensure_ascii=False, indent=2),
        ]
    else:
        parts += ["", "=== CustomerContext ===", "None — this message is merchant-facing, sent as Vera."]

    if previously_sent_bodies:
        parts += [
            "",
            "=== Messages already sent to this recipient (do not repeat any of these, write a fresh angle) ===",
        ]
        parts += [f"- {b}" for b in previously_sent_bodies[-10:]]

    parts += ["", "Compose the next message now."]
    return "\n".join(parts)


def build_reply_user_prompt(
    *,
    category: Optional[dict[str, Any]],
    merchant: Optional[dict[str, Any]],
    customer: Optional[dict[str, Any]],
    conversation_turns: list[dict[str, Any]],
    latest_message: str,
    heuristic_flags: dict[str, Any],
    previously_sent_bodies: list[str],
) -> str:
    parts = ["=== Conversation so far (oldest first) ==="]
    for t in conversation_turns:
        parts.append(f"[{t['role']}] {t['body']}")
    parts += ["", f"=== Latest message just received ===", latest_message]

    parts += ["", "=== Heuristic signals computed for you (use them, don't ignore them) ==="]
    parts.append(json.dumps(heuristic_flags, ensure_ascii=False, indent=2))

    if category:
        parts += ["", "=== CategoryContext ===", json.dumps(_trim_category(category), ensure_ascii=False, indent=2)]
    if merchant:
        parts += ["", "=== MerchantContext ===", json.dumps(merchant, ensure_ascii=False, indent=2)]
    if customer:
        parts += ["", "=== CustomerContext ===", json.dumps(customer, ensure_ascii=False, indent=2)]

    if previously_sent_bodies:
        parts += ["", "=== Bodies already sent in this conversation (never repeat) ==="]
        parts += [f"- {b}" for b in previously_sent_bodies[-10:]]

    parts += ["", "Decide your next action now."]
    return "\n".join(parts)
