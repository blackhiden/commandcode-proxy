# Specification

## Purpose

Expose Command Code's `/v1/generate` as an OpenAI-compatible API.

## Endpoints

| Method | Path | Behavior |
|---|---|---|
| `GET` | `/healthz`, `/` | liveness + key counts |
| `GET` | `/v1/models` | full upstream catalog, `?refresh=1` forces |
| `GET` | `/admin/keys` | masked key pool |
| `POST` | `/v1/chat/completions` | streaming or aggregated |

## Upstream contract (command-code@1.96.x)

- Route: `POST /v1/generate`.
- Headers: `Content-Type`, `User-Agent: cli`,
  `x-command-code-version`, `x-cli-environment`, `x-cli-surface`,
  `x-project-slug`, `x-taste-learning`, `x-session-id`, `Authorization`,
  optional `x-oss-primary-provider`, optional `x-cmd-zdr`.
- Body: `config`, `memory`, `taste`, `skills`, `permissionMode`, `threadId`,
  `params`.
- `params`: `model`, `messages`, `tools`, `system`, `max_tokens`, `stream`,
  optional `temperature`, optional `reasoning_effort`.

## Requirements

- `COMMANDCODE_CLI_VERSION` must be ≥ `1.96.0`; default `1.96.2`.
- `config` is mandatory and rebuilt from `PROXY_WORKING_DIR`.
- `max_tokens` defaults to `MAX_TOKENS_DEFAULT` (64000).
- Keys rotate on 401/403/429/5xx; auth failures cool longer than rate limits.
- `PROXY_API_KEY`, when set, must be at least 16 characters.

## Acceptance criteria

- `pytest -q` passes.
- A live completion returns `finish_reason: "stop"` and non-empty content.
- `/v1/models` returns the upstream catalog or a documented fallback.
- The wire request matches the 1.96.x header/body contract.
