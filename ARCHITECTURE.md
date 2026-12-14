# Architecture

`commandcode-openai-proxy` is a FastAPI service that exposes an OpenAI-compatible
surface (`/v1/models`, `/v1/chat/completions`) in front of Command Code's
`POST /v1/generate` NDJSON stream.

## Components

| Module | Responsibility |
|---|---|
| `app/main.py` | FastAPI app, routes, SSE/JSON response shaping, client auth |
| `app/config.py` | `.env` loading, `Settings`, base URLs, validation |
| `app/keys.py` | API-key parsing, rotation, cooldowns, masking |
| `app/translate.py` | OpenAI ↔ Command Code message/tool/system translation |
| `app/server_config.py` | Builds and caches the mandatory `config` block |
| `app/upstream.py` | Upstream headers, key failover, NDJSON event translation |
| `app/catalog.py` | Model catalog fetch, ETag revalidation, disk fallback |

## Request flow

1. Client calls `POST /v1/chat/completions`.
2. `main.py` validates the proxy key, parses JSON, and calls
   `build_upstream_body()`.
3. `translate.py` converts messages/tools/system and resolves the model.
4. `server_config.py` supplies the cached `config` block.
5. `upstream.py` picks a key from the pool, builds the 1.96.x headers, adds
   `threadId`, and posts to `/v1/generate`.
6. `translate_events()` turns NDJSON events into text/reasoning/tool/finish
   events.
7. `main.py` emits OpenAI SSE chunks or an aggregated JSON completion.

## State

- `KeyPool` is process-local; cooldowns are in memory.
- `ServerConfigCache` caches the git/workspace block for
  `SERVER_CONFIG_TTL_MS`.
- `ModelCatalog` caches models in memory, revalidates with ETag, and falls back
  to the CLI disk cache.

## Dependencies

FastAPI, uvicorn, httpx. No database, no external queue.

## Security

- Optional `PROXY_API_KEY` bearer auth for clients.
- Upstream keys are never returned; `/admin/keys` masks them.
- Non-HTTPS upstreams are refused unless loopback.
- Request bodies are capped at 32 MiB.
