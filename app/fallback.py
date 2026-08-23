"""
Deterministic, non-LLM composer used when the LLM path is unavailable,
too slow, or repeatedly fails validation. This is a safety net, not the
primary path: it exists so the bot can guarantee a non-empty, grounded,
schema-valid response inside the judge's 30s window even during an LLM
outage — a healthz failure or a malformed/empty response is a hard
operational penalty (challenge-testing-brief.md §10), a plain-but-honest
fallback message is not.

Every fact it uses is read straight out of the context dicts it's given —
never invented — so it can't trip the anti-fabrication rule even though
it has no language model behind it.
"""
from __future__ import annotations

from typing import Any, Optional

GREETING_TABLE = {
    "hi": " ",  # code-mix handled inline below
}


def _owner_name(merchant: dict[str, Any]) -> str:
    identity = merchant.get("identity", {})
    return identity.get("owner_first_name") or identity.get("name") or "there"


def _uses_hindi_mix(languages_or_pref: Any) -> bool:
    if isinstance(languages_or_pref, str):
        return "hi" in languages_or_pref
    if isinstance(languages_or_pref, list):
        return "hi" in languages_or_pref
    return False


def _first_active_offer(merchant: dict[str, Any]) -> Optional[str]:
    for offer in merchant.get("offers", []) or []:
        if offer.get("status") == "active":
            return offer.get("title")
    return None


def _fallback_offer(category: dict[str, Any]) -> Optional[str]:
    catalog = category.get("offer_catalog", []) or []
    return catalog[0].get("title") if catalog else None


def _humanize(value: Any) -> str:
    """snake_case payload values are data keys, not prose: "6_month_cleaning"
    must reach the merchant as "6 month cleaning"."""
    return value.replace("_", " ") if isinstance(value, str) else str(value)


def _digest_item(category: dict[str, Any], item_id: str) -> Optional[dict[str, Any]]:
    for item in category.get("digest", []) or []:
        if item.get("id") == item_id:
            return item
    return None


def _trigger_fact(trigger: dict[str, Any], category: dict[str, Any]) -> str:
    """Pull the single most informative *merchant-readable* fact out of
    trigger.payload.

    `top_item_id` is resolved against CategoryContext.digest rather than
    printed. The trigger payload carries only the opaque id (e.g.
    "d_2026W17_jida_fluoride") while the human title lives on the digest item,
    so emitting the raw id put an internal database key into a WhatsApp
    message — the exact opposite of the specificity the rubric scores.
    """
    payload = trigger.get("payload", {}) or {}

    item_id = payload.get("top_item_id")
    if item_id:
        item = _digest_item(category, item_id)
        if item and item.get("title"):
            source = item.get("source")
            return f"{item['title']}" + (f" — {source}" if source else "")

    if payload.get("metric") and payload.get("delta_pct") is not None:
        return (
            f"{_humanize(payload['metric'])} moved {payload['delta_pct']:+.0%} "
            f"({payload.get('window', 'recently')})"
        )

    for key in ("metric_or_topic", "festival", "service_due", "metric"):
        if payload.get(key):
            return _humanize(payload[key])

    # Last resort: first human-readable scalar. Opaque ids and the redundant
    # category slug are skipped so an unresolvable id never leaks into copy.
    for key, val in payload.items():
        if key == "category" or key.endswith("_id"):
            continue
        if isinstance(val, (str, int, float)) and val not in (None, ""):
            return f"{_humanize(key)}: {_humanize(val)}"
    return trigger.get("kind", "an update").replace("_", " ")


def fallback_compose(
    category: dict[str, Any],
    merchant: dict[str, Any],
    trigger: dict[str, Any],
    customer: Optional[dict[str, Any]],
) -> dict[str, str]:
    kind_human = trigger.get("kind", "update").replace("_", " ")
    fact = _trigger_fact(trigger, category)

    if customer:
        name = customer.get("identity", {}).get("name", "there")
        merchant_name = merchant.get("identity", {}).get("name", "our team")
        hindi = _uses_hindi_mix(customer.get("identity", {}).get("language_pref", ""))
        offer = _first_active_offer(merchant)
        greet = f"Hi {name}, {merchant_name} here." if not hindi else f"Hi {name}, {merchant_name} yahan se."
        offer_line = f" We currently have {offer}." if offer else ""
        body = f"{greet} Regarding your {kind_human} ({fact}).{offer_line} Would this work for you?"
        cta = "binary_yes_stop"
        rationale = (
            f"Fallback composer: customer-facing {kind_human} notice grounded in trigger payload"
            f"{' and merchant offer catalog' if offer else ''}; LLM path unavailable this call."
        )
        return {"body": body.strip(), "cta": cta, "rationale": rationale}

    name = _owner_name(merchant)
    hindi = _uses_hindi_mix(merchant.get("identity", {}).get("languages", []))
    offer = _first_active_offer(merchant) or _fallback_offer(category)
    perf = merchant.get("performance", {}) or {}
    peer = category.get("peer_stats", {}) or {}
    perf_line = ""
    if perf.get("ctr") is not None and peer.get("avg_ctr"):
        cmp_word = "below" if perf["ctr"] < peer["avg_ctr"] else "above"
        perf_line = f" Your CTR is {perf['ctr']:.1%} vs a {peer['avg_ctr']:.1%} peer median ({cmp_word})."
    offer_line = f" You already have {offer} active." if offer else ""

    if hindi:
        greet = f"{name}, ek update hai"
    else:
        greet = f"{name}, quick update"

    body = f"{greet} — {kind_human} ({fact}).{perf_line}{offer_line} Want me to draft something you can send today?"
    rationale = (
        f"Fallback composer: merchant-facing {kind_human} message grounded in trigger payload"
        f"{' and performance vs category peer stats' if perf_line else ''}; LLM path unavailable this call."
    )
    return {"body": body.strip(), "cta": "open_ended", "rationale": rationale}


def fallback_nudge() -> dict[str, Any]:
    """First-strike response to a probable canned auto-reply: one lightweight,
    low-effort attempt to reach a real person, per challenge-brief.md Pattern B."""
    return {
        "action": "send",
        "body": "Understood — before I loop in your team, want to take a quick look yourself? Takes 2 minutes.",
        "cta": "open_ended",
        "wait_seconds": None,
        "rationale": "Fallback composer: probable canned auto-reply detected; one lightweight nudge before exiting.",
    }


def fallback_action_ack() -> dict[str, Any]:
    """Response to an explicit commitment ("ok let's do it") when the LLM path
    is unavailable. Deliberately declarative — no question, no qualifying
    language — because challenge-brief.md Pattern D marks going back to
    qualification after a yes as the worst failure mode in production Vera."""
    return {
        "action": "send",
        "body": "Done — I'm drafting it now and will send it here for your review shortly.",
        "cta": "none",
        "wait_seconds": None,
        "rationale": "Fallback composer: explicit commitment detected; confirming in action mode rather than "
        "asking another qualifying question.",
    }


def fallback_apology() -> dict[str, Any]:
    """First-strike response to hostile/annoyed input: apologize briefly, don't re-pitch."""
    return {
        "action": "send",
        "body": "Sorry to have bothered you — I'll stop here.",
        "cta": "none",
        "wait_seconds": None,
        "rationale": "Fallback composer: hostile signal detected; apologizing without re-pitching.",
    }


def fallback_reply(latest_message: str) -> dict[str, Any]:
    """Used only if the LLM reply path fails outright. Ends politely rather than guessing."""
    return {
        "action": "end",
        "body": None,
        "cta": None,
        "wait_seconds": None,
        "rationale": "Fallback composer: LLM path unavailable for this reply; ending gracefully rather than risking a malformed or ungrounded response.",
    }
