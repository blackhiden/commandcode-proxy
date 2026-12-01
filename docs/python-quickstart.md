# Python proxy — quick start

FastAPI implementation of the OpenAI-compatible proxy. Same wire contract as the
Node version in `../src`, plus **multi-key pooling**.

```
python/
├── app/
│   ├── main.py            FastAPI app, routes, SSE emitter
│   ├── config.py          env → Settings
│   ├── keys.py            multi-key pool, rotation, cooldowns
│   ├── translate.py       OpenAI ⇄ wire conversion
│   ├── upstream.py        POST /alpha/generate with key failover
│   └── server_config.py   the mandatory `config` block
├── tests/                 offline tests (no credits)
├── Dockerfile
├── docker-compose.yaml
└── requirements.txt
```

## Local run

```bash
cd python
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

cp .env.example .env          # fill in COMMAND_CODE_API_KEYS
.venv/bin/uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8787
```

`.env` is read automatically — `load_settings()` checks `./.env`,
`python/.env`, and the project root, so it works from any working directory.
Real environment variables always take precedence over `.env`.

If you see `No API key configured`, the error now prints where it looked:

```
No API key configured. Set COMMAND_CODE_API_KEYS ... 
cwd=/path/to/cwd; .env read=none; looked for ['.env', 'python/.env', ...]
```

That tells you immediately whether the file is missing or the variable is empty.

## Docker

```bash
cd python
docker build -t commandcode-openai-proxy .
docker run --rm -p 127.0.0.1:8787:8787 \
  -e COMMAND_CODE_API_KEYS="main:user_aaa..., backup:user_bbb..." \
  commandcode-openai-proxy
```

Or with Compose (loads `.env` automatically via `env_file`):

```bash
cp ../.env.example .env      # then fill in COMMAND_CODE_API_KEYS
docker compose up -d --build
docker compose logs -f
```

## Verify

```bash
curl -s http://127.0.0.1:8787/healthz
# {"ok":true,"upstream":"https://api.commandcode.ai","apiEnv":"prod","keys":2,"keysAvailable":2}

curl -s http://127.0.0.1:8787/admin/keys
# masked per-key status: availability, cooldown, successes, failures

curl -s http://127.0.0.1:8787/v1/models | head -c 200
# {"object":"list","data":[{"id":"claude-sonnet-5-5",...  — the full catalog

curl -s "http://127.0.0.1:8787/v1/models?refresh=1" -D - -o /dev/null | grep -i x-catalog-source
# x-catalog-source: upstream      (or upstream-304 / disk / fallback)

curl -s http://127.0.0.1:8787/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"deepseek/deepseek-v4.1-flash","max_tokens":300,
       "messages":[{"role":"user","content":"hi"}]}'
```

## Tests

```bash
.venv/bin/python -m pytest tests/ -q
```

Offline only — no network, no credits. See [multi-key.md](multi-key.md) for the
pooling design and [upstream-api.md](upstream-api.md) for the upstream contract.
