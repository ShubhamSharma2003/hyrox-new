# Deploying + submitting

Everything here takes about 20 minutes. You need two things I can't provide:
a working OpenAI API key, and an account on a hosting service.

---

## 1. Get a working OpenAI key (3 min)

1. platform.openai.com → **API keys** → *Create new secret key*
2. Copy it immediately — the dashboard shows it exactly once.
3. platform.openai.com → **Billing** → confirm a payment method exists.
   A project with no billing set up issues keys that authenticate as invalid.

Sanity-check it before deploying:

```bash
curl https://api.openai.com/v1/models -H "Authorization: Bearer sk-proj-YOURKEY"
```

A list of models means it works. `invalid_api_key` means it doesn't — fix that
before going further, or the bot will silently serve template messages.

---

## 2. Regenerate the 30 messages with a real model (5 min)

The committed `submission.jsonl` was produced by the fallback composer, because
no working key was available when it was generated. Every fact in it is real,
but the framing is mechanical and it will score poorly on the rubric's
*engagement compulsion* dimension.

Run this on your own machine so the key never leaves it:

```bash
git clone -b claude/ai-challenge-system-wydm63 https://github.com/ShubhamSharma2003/hyrox-new
cd hyrox-new
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python3 dataset/generate_dataset.py --seed-dir dataset --out dataset/expanded
export OPENAI_API_KEY=sk-proj-YOURKEY
python3 scripts/build_submission.py
```

Read a few lines of the regenerated `submission.jsonl`. They should now sound
like a person who knows the merchant's business, not a mail-merge. Commit it:

```bash
git add submission.jsonl && git commit -m "regenerate submission with live model" && git push
```

---

## 3. Deploy (5 min)

### Render — easiest, blueprint included

1. render.com → **New** → **Blueprint**
2. Connect the GitHub repo, select branch `claude/ai-challenge-system-wydm63`
3. Render reads `render.yaml` and prompts for `OPENAI_API_KEY` — paste it there.
   It is stored encrypted; it never touches git.
4. **Apply**. First build takes 2-4 minutes.

You get a URL like `https://vera-message-engine.onrender.com`.

> **The free plan sleeps.** Render free web services spin down after ~15
> minutes idle and take 30-60s to wake. The judge polls `/v1/healthz` every 60
> seconds and **three consecutive failures disqualify the run** — a cold start
> at the wrong moment can zero your score. Either switch to the Starter plan
> for the evaluation window, or keep it warm (below).

### Alternatives

- **Railway** — railway.app, deploy from repo, no sleep while trial credit lasts.
- **Fly.io** — `fly launch` picks up the `Dockerfile`; has an always-on option.
- **Any Docker host** — the `Dockerfile` and `Procfile` are both ready.

### Keeping a free instance warm

Set up a free cron ping (cron-job.org, UptimeRobot, or similar) hitting
`https://your-bot.onrender.com/v1/healthz` every 10 minutes. Cheaper than
upgrading, and enough to prevent the spin-down.

---

## 4. Verify before you submit (2 min)

Open in a browser — you should see `"status": "ok"`:

```
https://your-bot.onrender.com/v1/healthz
```

Then run the behavioural check against the live URL:

```bash
python3 scripts/harness_smoke.py https://your-bot.onrender.com
```

All three scenarios should pass. Then the real scored run:

```bash
# edit judge_simulator.py: set LLM_PROVIDER, LLM_API_KEY, and
# BOT_URL = "https://your-bot.onrender.com"
python3 judge_simulator.py
```

This prints a score out of 50 across the five rubric dimensions. This is the
one number nobody has seen yet. If anything scores below ~6, that dimension is
worth a prompt tweak in `app/prompts.py` before submitting.

---

## 5. Submit (2 min)

Go to **magicpin.com/vera/ai-challenge** → *Start journey* → Step 4.

The form asks for:

| Field | Value |
|---|---|
| Full name | your name |
| Email | your email |
| Phone number | your number |
| Submission URL | `https://your-bot.onrender.com` — the **base** URL, no `/v1` |
| LinkedIn | optional |

---

## 6. Leave it running

Scoring happens after submission, not during. **Do not shut the service down.**
Keep the OpenAI key funded — if it runs out of credit mid-test, every
composition silently falls back to templates.

You can submit more than once; later entries are judged on quality, not
recency, so a better bot later is fine.
