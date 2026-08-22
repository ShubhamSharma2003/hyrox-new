"""
Environment-driven configuration for the Vera bot.

Every knob a judge or operator might need to change lives here, read once at
process start. Nothing else in the app should call os.environ directly.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_list(name: str, default: str) -> list[str]:
    raw = os.environ.get(name, default)
    return [x.strip() for x in raw.split(",") if x.strip()]


@dataclass(frozen=True)
class Settings:
    # --- LLM provider -------------------------------------------------
    # "anthropic" | "openai" | "none" (none = always use the deterministic
    # fallback composer; useful for tests / running with no API key at all).
    llm_provider: str = os.environ.get("LLM_PROVIDER", "anthropic").lower()
    llm_model: str = os.environ.get("LLM_MODEL", "claude-opus-5")
    llm_effort: str = os.environ.get("LLM_EFFORT", "medium")
    anthropic_api_key: str | None = os.environ.get("ANTHROPIC_API_KEY")
    openai_api_key: str | None = os.environ.get("OPENAI_API_KEY")
    # Hard ceiling per LLM call. Kept well under the judge's 30s per-call
    # timeout so we always have time left to fall back to the deterministic
    # composer instead of timing out the whole request.
    llm_timeout_seconds: float = float(os.environ.get("LLM_TIMEOUT_SECONDS", "18"))
    llm_max_tokens: int = int(os.environ.get("LLM_MAX_TOKENS", "1024"))

    # --- Team / metadata -----------------------------------------------
    team_name: str = os.environ.get("TEAM_NAME", "Team Vera")
    team_members: list[str] = field(default_factory=lambda: _env_list("TEAM_MEMBERS", "Shubham Sharma"))
    contact_email: str = os.environ.get("CONTACT_EMAIL", "shubham.sharma@nexxbase.com")
    bot_version: str = os.environ.get("BOT_VERSION", "1.0.0")
    approach: str = os.environ.get(
        "BOT_APPROACH",
        "Trigger-routed LLM composer over the 4-context framework, with a "
        "deterministic output cache, post-generation validation/repair loop, "
        "and a template-based fallback for outages.",
    )

    # --- Operational limits (mirrors the testing brief's contract) -----
    request_timeout_seconds: float = 30.0
    context_payload_cap_bytes: int = 500_000
    tick_action_cap: int = 20
    max_requests_per_second: int = 10

    # --- Server -----------------------------------------------------
    port: int = int(os.environ.get("PORT", "8080"))


settings = Settings()
