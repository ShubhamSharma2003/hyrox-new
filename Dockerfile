FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ app/
# bot.py is the submission entry point (challenge-brief.md §7.1 compose() +
# challenge-testing-brief.md §7 `uvicorn bot:app`). It must be in the image —
# the docs tell operators to start the server with `uvicorn bot:app`.
COPY bot.py conversation_handlers.py ./

ENV PORT=8080
EXPOSE 8080

# Matches the documented start command exactly, so the container exercises the
# same entry point as a local run.
CMD ["sh", "-c", "uvicorn bot:app --host 0.0.0.0 --port ${PORT}"]
