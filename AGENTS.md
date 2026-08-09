# AGENTS.md

## Project Overview

BTL Project is a local FastAPI + SQLite web app for analysing personal Telegram Desktop `result.json` exports. The frontend is static HTML/CSS/JS served by FastAPI.

Core principles:
- Keep analysis local by default.
- Never expose `.env`, API keys, SQLite data, or raw private exports.
- LLM calls must be explicit user actions, never automatic.
- LLM payloads must remain anonymized/lightweight.
- Avoid categorical relationship/personality judgements in prompts and UI copy.

## Repository Layout

- `app/main.py` - FastAPI routes and app wiring.
- `app/db.py` - SQLite schema and settings helpers.
- `app/telegram_parser.py` - Telegram export parsing.
- `app/metrics.py` - chat metrics and summaries.
- `app/profile.py` - digital profile metrics.
- `app/preprocess.py` - anonymization and LLM message preparation.
- `app/llm.py` - OpenAI-compatible and Gemini calls.
- `app/annotations.py` - annotation validation/hash helpers.
- `app/cache.py` - cache TTL helpers.
- `app/prompts/` - LLM system prompts.
- `frontend/` - static UI.
- `tests/` - API and unit tests.
- `scripts/http_smoke.py` - smoke test against a running app.
- `config.json` - thresholds, TTL, LLM limits, allowed models.

## Do Not Commit

These are intentionally ignored and must stay out of Git:
- `.env`
- `data/`
- `*.sqlite`, `*.db`
- `__pycache__/`
- `.pytest_cache/`
- `.ruff_cache/`

Before commits, inspect:

```bash
git status --short
git diff --cached --name-only
git grep --cached -n -E "(sk-[A-Za-z0-9]|AIza[0-9A-Za-z_-]|LLM_API_KEY=.+)"
```

Placeholders like `LLM_API_KEY=...` in docs and fake test keys are acceptable. Real keys are not.

## Development Commands

Run checks before handing off meaningful changes:

```bash
python -m ruff check .
node --check frontend/app.js
python -m pytest
```

Run Docker smoke locally:

```bash
docker compose up --build -d
python scripts/http_smoke.py --base-url http://localhost:8000
```

App URL:

```text
http://localhost:8000
```

## Backend Guidelines

- Prefer small, direct route handlers and helper functions.
- Keep SQLite schema changes explicit in `app/db.py`.
- Invalidate related cache when messages, annotations, profile inputs, LLM settings, or config-affecting metrics change.
- Return safe errors to the UI. Do not leak provider response bodies if they may contain keys or sensitive data.
- If adding LLM-related behavior, update cache keys/hashes where relevant.
- If adding metrics, update tests and report/export sections when useful.

## Frontend Guidelines

- The frontend is plain HTML/CSS/JS; do not add a build system unless explicitly requested.
- Keep theme support via CSS variables in `frontend/styles.css`.
- Keep dark and light themes readable and high-contrast.
- Store browser-only preferences in `localStorage`.
- Do not show raw message text by default in preview features.
- Prefer neutral UX copy: metrics are observations, not verdicts.

## LLM Rules

- LLM requests happen only from explicit button/API actions.
- Default payload preview masks message text.
- Existing API keys are write-only in UI settings and must not be returned.
- Gemini uses native `generateContent`; OpenAI-compatible providers use `/chat/completions`.
- New providers must not break existing tests and must keep safe error redaction.

## Git/GitHub

- Commit only intentional files.
- Do not amend or force-push unless the user explicitly asks or history rewrite is required.
- If rewriting history to remove sensitive/private files, verify with:

```bash
git log --oneline --all -- <path>
git ls-tree -r origin/main --name-only
```

## CI Notes

GitHub Actions runs:
- `ruff check .`
- `pytest`
- Docker build/start
- `scripts/http_smoke.py`

The Docker smoke job creates an empty `.env` before `docker compose up` because compose expects the file.
