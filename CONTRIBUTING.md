# Contributing

## Setup

```bash
cd python
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
cp .env.example .env   # fill in COMMAND_CODE_API_KEY
```

## Run

```bash
.venv/bin/python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8787
# or
docker compose up --build
```

## Tests

```bash
.venv/bin/python -m pytest -q
```

Tests are offline (mock transports); they do not spend credits.

## Conventions

- Python 3.10+, type hints, `from __future__ import annotations`.
- Keep the OpenAI surface stable; translate at the boundary.
- Do not add dependencies without a clear need.
- Update `README.md`, `docs/`, and `session.md` with behavior changes.
- Never commit `.env` or API keys.

## Commits

Use short imperative subjects, e.g. `fix(upstream): send x-cli-surface`.
