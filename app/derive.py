"""
Fields that are *derived* from the four contexts rather than written by the
model: send_as, suppression_key, conversation_id, and the WhatsApp template
metadata.

These live in one place because two callers need identical results — the
running bot's /v1/tick (app/main.py) and the standalone compose() contract
in bot.py that challenge-brief.md §7.1 specifies. Asking an LLM to reproduce
a value it can only copy from the input is pure hallucination surface with
no upside, so none of this goes through the prompt.
"""
from __future__ import annotations

from typing import Any, Optional


def derive_send_as(customer: Optional[dict[str, Any]]) -> str:
    """'merchant_on_behalf' when the message goes to the merchant's own
    customer (sent from their WhatsApp number), 'vera' otherwise."""
    return "merchant_on_behalf" if customer else "vera"


def derive_suppression_key(trigger: dict[str, Any], merchant: dict[str, Any]) -> str:
    """Triggers carry their own suppression key; fall back to a stable
    synthetic one so dedup still works on an injected trigger that omits it."""
    explicit = trigger.get("suppression_key")
    if explicit:
        return explicit
    return f"{trigger.get('kind', 'trigger')}:{merchant.get('merchant_id', 'unknown')}:{trigger.get('id', '')}"


def derive_conversation_id(merchant: dict[str, Any], trigger: dict[str, Any]) -> str:
    """Decodable and resumable, which the case studies call out as preferable
    to an opaque UUID (examples/case-studies.md, cross-case pattern #8)."""
    return f"conv_{merchant.get('merchant_id', 'unknown')}_{trigger.get('id', 'trigger')}"


def derive_template(
    merchant: dict[str, Any], trigger: dict[str, Any], customer: Optional[dict[str, Any]]
) -> tuple[str, list[str]]:
    """A pre-approved-template name plus its {{1}}/{{2}}/{{3}} parameters, for
    the WhatsApp 24h-session rule in challenge-brief.md §5. We never call Meta,
    so the shape just has to be sensible and consistent: recipient name,
    business name, and the reason this message is going out."""
    identity = merchant.get("identity", {}) or {}
    business_name = identity.get("name", "")
    if customer:
        recipient = (customer.get("identity", {}) or {}).get("name", "")
        template_name = f"merchant_{trigger.get('kind', 'generic')}_v1"
    else:
        recipient = identity.get("owner_first_name") or business_name
        template_name = f"vera_{trigger.get('kind', 'generic')}_v1"

    reason = str(trigger.get("kind", "update")).replace("_", " ")
    params = [p for p in (recipient, business_name, reason) if p]
    return template_name, params
