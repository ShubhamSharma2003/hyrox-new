# Vera Message Engine — magicpin AI Challenge submission

A stateful HTTP bot that implements the `compose(category, merchant, trigger, customer?)`
contract from `challenge-brief.md`, exposed over the 5-endpoint API defined in
`challenge-testing-brief.md`.

## Approach

```
Judge Harness  ──HTTP/JSON──►  FastAPI (app/main.py)
                                    │
                    ┌───────────────┼────────────────┐
                    ▼               ▼                ▼
            /v1/context      /v1/tick           /v1/reply
           (ContextStore)   (pick triggers,    (auto-reply / hostile /
                              dedup, compose)    intent-transition floors,
                                    │             then compose)
                                    ▼
                          app/composer.py
                    (prompt build → LLM call →
                     validate → retry → fallback)
                                    │
                        ┌───────────┴───────────┐
                        ▼                       ▼
                 app/llm/*Provider      app/fallback.py
                 (OpenAI / Anthropic,   (deterministic template,
                  JSON-schema output)    used on any LLM failure)
```

- **Context layer** (`app/store.py`): plain dicts behind a lock, versioned and
  idempotent per `(scope, context_id)`, exactly as specified — no database, so
  nothing to misconfigure during a 60-minute test window.
- **Composer** (`app/composer.py`, `app/prompts.py`): builds a prompt from the
  four context layers plus a *trigger-kind framing hint* (a lookup table with
  a generic fallback — the FAQ is explicit that "the exam is fresh scenarios",
  so the composer must work for a trigger kind it's never seen, not just the
  ones in the seed dataset). Output is constrained to a JSON schema
  (`response_format` on OpenAI, `output_config.format` on Anthropic) so there's
  no free-text parsing to get wrong.
- **Validation + retry** (`app/validation.py`): checks the rubric's explicit
  penalty conditions — empty body, invalid CTA, taboo vocabulary for the
  category, exact repetition — before a message ships. One corrective retry
  with the specific failure fed back to the model; if that also fails, or the
  LLM call itself errors or times out, `app/fallback.py`'s deterministic
  template composer takes over so the bot never returns an empty or malformed
  response.
- **Conversation handling** (`app/conversation.py`): a hybrid design. A small
  set of *deterministic floors* always hold regardless of what the model
  decides — never a third attempt at a canned-auto-reply loop, always end
  after a second hostile message, never end on an explicit "yes", never repeat
  a sent body — implemented in plain code so they can't be reasoned away by a
  prompt that handles a novel scenario badly. Everything else (wording, tone,
  how to advance after a commitment) is the LLM's call, steered by heuristic
  flags computed alongside the floors.

  Strikes are counted **per merchant, not per conversation**. A WhatsApp
  Business auto-responder is a property of the phone number, so the same
  canned text arriving under a fresh `conversation_id` is the same
  auto-responder — and that is exactly what the official harness sends
  (`conv_auto_1..4`). Per-conversation counters would reset patience every
  turn and nudge a robot forever.
- **Tick composition runs concurrently** with a wall-clock cap
  (`TICK_BUDGET_SECONDS`) so a slow trigger can't starve the rest of the tick
  or blow the client timeout, and is capped at **one message per merchant per
  tick** — the FAQ permits more, but two messages on one phone inside a
  five-minute tick reads as spam, and restraint is explicitly rewarded.

## Determinism, without relying on temperature

The brief asks for `compose()` to be deterministic and suggests
`temperature=0`. That alone can't carry the guarantee any more: the newer
reasoning models reject `temperature` outright (Claude's 5-family removed
sampling controls entirely; OpenAI's o-series and gpt-5 accept only the
default), and even at temperature 0 sampling is not a contractual guarantee of
identical output.

So `temperature=0` is still sent wherever the model accepts it — it reduces
drift and costs nothing — but the actual guarantee lives one layer up:
`compose_cached()` memoizes on a canonical hash of the exact four-context
input, so calling `compose()` twice with byte-identical inputs returns
byte-identical output regardless of what the model would have sampled. This is
verified in `tests/test_composer.py` with a fake provider that deliberately
returns *different* content on each call — the test proves the cache, not
incidental model stability.

## Tradeoffs

- **Effort level (`LLM_EFFORT=medium` by default)**: composing a short
  WhatsApp message doesn't need `high`/`xhigh` reasoning depth, and the
  harness's tight per-call budget rewards latency headroom over marginal
  quality gains from deeper thinking. Raise it via env if you want to trade
  latency for quality.
- **`send_as`, `suppression_key`, `conversation_id` and the template metadata
  are computed in code** (`app/derive.py`), not asked of the LLM. All are
  deterministic given the inputs (customer present → `merchant_on_behalf`;
  suppression key is already on the trigger) — asking a model to reproduce a
  field it can only copy is pure hallucination surface with no upside. The
  same helpers back both `/v1/tick` and `bot.py`'s `compose()`, so the two
  can't drift.
- **In-memory state, no database.** The testing brief explicitly allows this
  ("storing in memory is fine; just don't restart between calls") and it
  removes an entire class of deployment failure for a 60-minute test window.
  The tradeoff is that a process restart loses all context — acceptable here,
  wrong for a real production Vera.
- **Two LLM providers, not seven.** `judge_simulator.py` supports seven for
  judge-side flexibility; the bot only needs one good one plus a fallback.
  OpenAI is the default (`LLM_PROVIDER=openai`); Anthropic is a one-line env
  change if a key or quota issue comes up mid-test.
- **The OpenAI provider discovers each model's parameter constraints at
  runtime** rather than carrying a model→parameters table. OpenAI's
  chat-completions parameters are not uniform: reasoning models (o-series,
  gpt-5) reject `temperature` and require `max_completion_tokens`, while older
  models predate `json_schema` structured outputs. A hardcoded table would be
  wrong the moment a new model ships, and the failure is silent — every call
  400s, the composer quietly falls back to templates, and the bot writes
  generic messages for a whole judged window without erroring. So the provider
  starts with the richest request and, on a 400 naming a parameter, adapts and
  retries; the adaptation is remembered, so discovery costs a couple of calls
  once at startup and nothing after. Covered by `tests/test_openai_provider.py`.
- **The fallback composer is deliberately plain, not clever.** Its job is to
  guarantee a grounded, non-fabricated, schema-valid response inside the time
  budget when the LLM path fails — not to score well on its own. It only
  activates on genuine LLM failure/timeout or exhausted validation retries.

## What additional context would have helped most

- **A real send/no-send outcome signal.** The rubric scores message quality
  but the hardest real product decision — *should Vera message at all this
  tick* — has no ground truth to learn against; `restraint is rewarded, spam
  is penalized` (FAQ) is qualitative. A few labeled "don't send" triggers in
  the dataset would sharpen that judgment call.
- **Cross-merchant conversation examples for the same trigger kind at
  different urgency levels** — the case studies are excellent but single-shot;
  seeing the same `perf_dip` at urgency 2 vs. urgency 4 would make the
  urgency-to-tone mapping less of a guess.

## Deliverables map (challenge-brief.md §7)

| Deliverable | Where |
|---|---|
| §7.1 `bot.py` — `compose(category, merchant, trigger, customer)` | `bot.py` (also re-exports `app`, so `uvicorn bot:app` works per testing-brief §7) |
| §7.2 `submission.jsonl` — 30 lines, one per canonical test pair | `submission.jsonl`, regenerated by `scripts/build_submission.py` |
| §7.3 `README.md` — approach, tradeoffs, what context would have helped | this file |
| §7.4 `conversation_handlers.py` — optional multi-turn `respond()` | `conversation_handlers.py` |

## Timeout budget — sized for the simulator, not the brief

The testing brief documents a 30s per-call timeout, but the official local
harness (`judge_simulator.py`) constructs its client with a **15s** timeout on
`/v1/tick` and `/v1/reply`. A bot tuned to the 30s figure fails the dry run the
challenge page tells you to pass. Defaults here are `LLM_TIMEOUT_SECONDS=12`
and `TICK_BUDGET_SECONDS=13`, leaving headroom under 15s for the fallback path
and serialization. Both are env-configurable if the real harness proves looser.

Concurrent LLM calls are bounded by `LLM_MAX_CONCURRENCY` (default 6). A tick
can carry up to 20 triggers; firing 20 completions at once every five minutes
for an hour invites provider 429s and costs whole ticks to backoff, so
concurrency is capped in exchange for a little latency.

## Repository layout

```
bot.py               submission entry point: compose() (brief §7.1) + app (testing-brief §7)
app/
  main.py            FastAPI endpoints (/v1/context, /tick, /reply, /healthz, /metadata, /teardown)
  config.py          env-driven settings
  schemas.py         pydantic request/response models, mirrors the testing brief exactly
  store.py           in-memory context store + conversation store
  composer.py        compose_cached() — the deterministic, validated, LLM-backed composer
  conversation.py    /v1/reply orchestration: floors + LLM-driven decisions
  validation.py      rubric-penalty checks + conversation heuristics (hostile/canned/commitment/wait)
  fallback.py        deterministic template composer (safety net)
  derive.py          fields computed from context, never asked of the LLM
                     (send_as, suppression_key, conversation_id, template)
  prompts.py         system prompt, trigger-kind framing hints, JSON schemas
  llm/               provider abstraction (OpenAI default, Anthropic optional)
conversation_handlers.py   optional standalone multi-turn demo (challenge-brief.md §7.4)
scripts/build_submission.py  generates submission.jsonl from the 30 canonical test pairs
scripts/harness_smoke.py     replays the official simulator's scenarios without an API key
dataset/             seed dataset + generate_dataset.py (provided by the challenge)
tests/               73 pytest tests, no LLM key required (LLM_PROVIDER=none)
```

## Running locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env   # fill in OPENAI_API_KEY (or set LLM_PROVIDER=none to run keyless)
export $(cat .env | xargs)

uvicorn bot:app --host 0.0.0.0 --port 8080
# (equivalent: uvicorn app.main:app — bot.py just re-exports the same app)
```

Health check: `curl localhost:8080/v1/healthz`

## Testing

```bash
pytest                 # 73 tests, runs with LLM_PROVIDER=none — no API key needed
```

`judge_simulator.py` exits at startup if no scorer API key is set, so it
can't be used to sanity-check endpoints before you have one. For that, a
no-key behavioural check replays the same four scenarios (same request
shapes, same `conv_auto_1..4` conversation-id pattern, same pass/fail
heuristics) with no scoring:

```bash
python3 scripts/harness_smoke.py                   # in-process
python3 scripts/harness_smoke.py https://your-bot  # against a deployment
```

Then run the real scored harness before submitting:

```bash
python3 dataset/generate_dataset.py --seed-dir dataset --out dataset/expanded
# edit judge_simulator.py: set LLM_PROVIDER / LLM_API_KEY / BOT_URL
python3 judge_simulator.py
```

## Generating submission.jsonl

```bash
python3 dataset/generate_dataset.py --seed-dir dataset --out dataset/expanded
python3 scripts/build_submission.py
```

The committed `submission.jsonl` was generated with `LLM_PROVIDER=none` (no
LLM key is available in this build environment) — every line is grounded in
real context data via the deterministic fallback composer, just without an
LLM's judgment on framing. Re-run the script with `ANTHROPIC_API_KEY` set for
submission-quality output; the composer, validation, and endpoints are
unchanged either way.

## Deploying

```bash
docker build -t vera-bot .
docker run -p 8080:8080 --env-file .env vera-bot
```

Or any Procfile-compatible host (Render/Railway/Fly): push this repo, set the
env vars from `.env.example`, and the `Procfile` starts uvicorn on `$PORT`.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/healthz` | liveness + loaded context counts |
| GET | `/v1/metadata` | team identity + model in use |
| POST | `/v1/context` | idempotent context push, versioned by `(scope, context_id)` |
| POST | `/v1/tick` | bot-initiated sends for the judge's active triggers |
| POST | `/v1/reply` | react to a merchant/customer reply: send / wait / end |
| POST | `/v1/teardown` | optional — wipes all in-memory state |

## Known limitations

- Fabrication detection is heuristic (taboo-word and repetition checks), not
  a full grounding verifier — a sufficiently subtle hallucinated number
  wouldn't be caught before sending.
- The fallback composer's "which fact to lead with" logic is simpler than the
  LLM path's — it activates rarely (LLM failure/timeout only) so this is an
  acceptable degradation, not the primary experience.
- No persistence layer: a process restart mid-test loses all context, per the
  testing brief's own allowance for in-memory state.
