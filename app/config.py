"""
Environment-driven configuration for the Vera bot.

Every knob a judge or operator might need to change lives here, read once at
process start. Nothing else in the app should call os.environ directly.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# .env.example tells operators to "copy to .env", so honour that here rather
# than making it a lie that silently costs a whole run: without this, a local
# .env holding OPENAI_API_KEY is ignored and the bot spends the entire test on
# the fallback composer while looking healthy. Real environment variables still
# win, so a deploy target that injects its own config (Render, Docker -e) is
# unaffected. Best-effort: a missing python-dotenv must never block boot.
def _load_dotenv() -> None:
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if not env_file.is_file():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(env_file, override=False)


_load_dotenv()


def _env_list(name: str, default: str) -> list[str]:
    raw = os.environ.get(name, default)
    return [x.strip() for x in raw.split(",") if x.strip()]


# Sensible default model per provider. Without this, switching LLM_PROVIDER
# without also setting LLM_MODEL would send one vendor's model id to the
# other vendor's API — every call 400s and the bot silently spends the whole
# test on the fallback composer, which is a very quiet way to score badly.
_DEFAULT_MODELS = {
    "anthropic": "claude-opus-5",
    "openai": "gpt-4o",
}


def _default_model(provider: str) -> str:
    return _DEFAULT_MODELS.get(provider, "gpt-4o")


def _resolve_model() -> str:
    provider = os.environ.get("LLM_PROVIDER", "openai").lower()
    explicit = os.environ.get("LLM_MODEL", "").strip()
    return explicit or _default_model(provider)


@dataclass(frozen=True)
class Settings:
    # --- LLM provider -------------------------------------------------
    # "anthropic" | "openai" | "none" (none = always use the deterministic
    # fallback composer; useful for tests / running with no API key at all).
    llm_provider: str = os.environ.get("LLM_PROVIDER", "openai").lower()
    llm_model: str = _resolve_model()
    # Reasoning depth. Maps to Anthropic's output_config.effort and OpenAI's
    # reasoning_effort; silently dropped for models that accept neither.
    llm_effort: str = os.environ.get("LLM_EFFORT", "medium")
    anthropic_api_key: str | None = os.environ.get("ANTHROPIC_API_KEY")
    openai_api_key: str | None = os.environ.get("OPENAI_API_KEY")
    # Hard ceiling per LLM call. The binding constraint is NOT the judge
    # harness's documented 30s (challenge-testing-brief.md §5) — it's the
    # official local harness, judge_simulator.py, whose BotClient uses a 15s
    # timeout on /v1/tick and /v1/reply. A bot tuned to the 30s figure fails
    # the dry run the challenge page tells you to pass. 12s leaves ~3s of
    # headroom under that 15s for our own fallback + serialization.
    llm_timeout_seconds: float = float(os.environ.get("LLM_TIMEOUT_SECONDS", "12"))
    llm_max_tokens: int = int(os.environ.get("LLM_MAX_TOKENS", "1024"))
    # Ceiling on simultaneous in-flight LLM calls. A single tick can carry up
    # to tick_action_cap (20) triggers; firing 20 concurrent completions every
    # 5 minutes for an hour is a good way to collect 429s from the provider
    # and lose whole ticks to rate-limit backoff. Bounding concurrency trades
    # a little latency for surviving the full 60-minute window.
    llm_max_concurrency: int = int(os.environ.get("LLM_MAX_CONCURRENCY", "6"))

    # --- Team / metadata -----------------------------------------------
    team_name: str = os.environ.get("TEAM_NAME", "Shubham Sharma")
    team_members: list[str] = field(default_factory=lambda: _env_list("TEAM_MEMBERS", "Shubham Sharma"))
    contact_email: str = os.environ.get("CONTACT_EMAIL", "sshubham.2003@gmail.com")
    bot_version: str = os.environ.get("BOT_VERSION", "1.0.0")
    approach: str = os.environ.get(
        "BOT_APPROACH",
        "Trigger-routed LLM composer over the 4-context framework, with a "
        "deterministic output cache, post-generation validation/repair loop, "
        "and a template-based fallback for outages.",
    )

    # --- Operational limits (mirrors the testing brief's contract) -----
    # Wall-clock cap on a whole /v1/tick, however many triggers it composes
    # concurrently. Same reasoning as llm_timeout_seconds: sized for
    # judge_simulator.py's 15s client timeout, not the brief's 30s.
    tick_budget_seconds: float = float(os.environ.get("TICK_BUDGET_SECONDS", "13"))
    request_timeout_seconds: float = 30.0
    context_payload_cap_bytes: int = 500_000
    tick_action_cap: int = 20
    max_requests_per_second: int = 10

    # --- Server -----------------------------------------------------
    port: int = int(os.environ.get("PORT", "8080"))


settings = Settings()
