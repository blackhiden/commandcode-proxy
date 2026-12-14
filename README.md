# command-code openai proxy

OpenAI-compatible HTTP proxy in front of Command Code's `POST /v1/generate`.
Two implementations:

| | Language | Location | Notes |
|---|---|---|---|
| Node | ESM, zero deps | `../src` | original; still targets the pre-1.96 `/alpha/generate` contract |
| Python | FastAPI | `./app` | **multi-key pooling**, aligned with `command-code@1.96.x` |

## Documentation

- [Quick start](docs/python-quickstart.md) — run locally or in Docker
- [Docker](docs/docker.md) — image design, compose, hardening
- [Multi-key pooling](docs/multi-key.md) — rotation, cooldowns, `/admin/keys`
- [Upstream API](docs/upstream-api.md) — the extracted Command Code wire contract

## Endpoints

| Method | Path | Notes |
|---|---|---|
| `GET` | `/healthz`, `/` | liveness, key counts |
| `GET` | `/v1/models` | **full upstream catalog** (123 models), `?refresh=1` forces a refetch |
| `GET` | `/admin/keys` | masked key pool status |
| `POST` | `/v1/chat/completions` | `stream: true` or `false` |

### Model catalog

`GET /v1/models` proxies `GET /provider/v1/models?view=client` on the upstream,
so you see every model your account can use — not just `DEFAULT_MODEL`.

Resolution chain: in-memory cache → upstream (ETag revalidated, honouring
`refreshAfterSeconds`, 900 s) → local CLI disk cache → `DEFAULT_MODEL`.

The `X-Catalog-Source` response header reports which path was taken:
`upstream`, `upstream-304`, `disk`, or `fallback`. If the upstream is briefly
unreachable, the last known list keeps being served rather than collapsing to a
single model.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `COMMAND_CODE_API_KEYS` | — | multiple keys, `label:key` or bare, comma/newline |
| `COMMAND_CODE_API_KEY` | — | single key |
| `COMMAND_CODE_KEYS_FILE` | — | file of keys, one per line |
| `PROXY_API_KEY` | empty | require this as client `Bearer` token |
| `HOST` / `PORT` | `127.0.0.1` / `8787` | Docker sets `0.0.0.0` internally |
| `COMMANDCODE_API_ENV` | `prod` | `prod` / `staging` / `local` |
| `COMMANDCODE_API_URL` | — | full upstream override |
| `COMMANDCODE_CLI_VERSION` | `1.96.2` | `x-command-code-version` (upstream requires ≥ 1.96.0) |
| `COMMANDCODE_CLI_SURFACE` | `cli` | `x-cli-surface` |
| `COMMANDCODE_TASTE_LEARNING` | `true` | `x-taste-learning` |
| `CMD_ZDR` | unset | sends `x-cmd-zdr: 1` when set to `1` |
| `OSS_PRIMARY_PROVIDER` | unset | sends `x-oss-primary-provider` when set |
| `COMMANDCODE_PROJECT_SLUG` | cwd basename | `x-project-slug` |
| `PROXY_WORKING_DIR` | cwd | dir described in the `config` block |
| `SERVER_CONFIG_TTL_MS` | `30000` | config-block cache TTL |
| `MAX_TOKENS_DEFAULT` | `64000` | when client omits max tokens |
| `REQUEST_TIMEOUT_MS` | `300000` | upstream timeout |
| `DEFAULT_MODEL` | empty | used when client omits `model` |
| `MODEL_MAP` | empty | JSON alias map, e.g. `{"gpt-4o":"claude-sonnet-5-5"}` |
| `COMMANDCODE_CACHE_DIR` | `~/.commandcode/cache/model-catalog/v1` | `/v1/models` source |

## Three gotchas

**The CLI version is enforced.** The upstream rejects
`x-command-code-version` below `1.96.0` with `403 upgrade_required`. The default
is `1.96.2`; override `COMMANDCODE_CLI_VERSION` only if the upstream accepts it.

**`max_tokens` includes reasoning.** With `max_tokens: 40` a thinking model
returns `content:null`, `finish_reason:"length"`, `completion_tokens:40` — all
spent reasoning. Use a few hundred tokens for visible output.

**`config` is mandatory.** The upstream rejects requests without
`workingDir`, `date`, `environment`, `structure`, `isGitRepo`, `currentBranch`,
`mainBranch`, `gitStatus`, `recentCommits`. The proxy builds it from
`PROXY_WORKING_DIR` and caches it for `SERVER_CONFIG_TTL_MS`.
