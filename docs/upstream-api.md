# Command Code CLI — HTTP API Reference

Extracted from `command-code@1.93.6` (`dist/cli.mjs`), the bundle behind
`~/.nvm/versions/node/v24.21.0/bin/cmd` (a symlink to `dist/index.mjs`).

Everything below is read from the shipped bundle — route literals, the transport
(`createNodeTransport`), and the header builders (`buildCommandAuthHeaders`,
`buildCommandApiHeaders`).

---

## 1. Base URLs

```js
Wn = {
  prod:    "https://api.commandcode.ai",
  staging: "https://staging-api.commandcode.ai",
  local:   "http://localhost:9090"   // + PORT_OFFSET / .commandcode/dev-ports.json
}
```

| Selector | Effect |
|---|---|
| `COMMANDCODE_API_ENV=prod\|staging\|local` | picks the base URL |
| `--staging` / `--local` flags | same, flags win over env |
| `COMMANDCODE_API_URL` | full custom base URL override (`customApiUrl`) |
| `COMMANDCODE_SANDBOX=true` | sandbox routing |
| `CMD_LOCAL_ONLY=1` / `localOnly` config | **all** HTTP is refused (throws instead of sending) |

Default is `prod`. The browser-facing studio host is separate:

```js
Co = {
  prod:    "https://commandcode.ai",
  staging: "https://staging.commandcode.ai",
  local:   "http://localhost:3000"
}
```

**Note:** there is no `/v1` prefix on the RPC surface. Routes are `/alpha/...`,
`/beta/...`, `/provider/...` appended directly to the base URL
(`joinUrl` = baseUrl + route, trailing slash normalized).

---

## 2. Authentication

Order of resolution (`getCommandAuthKey`):

1. `COMMAND_CODE_API_KEY` environment variable
2. `~/.commandcode/auth.json` → `apiKey` field
   - env variants: `auth.local.json`, `auth.staging.json`
   - fields: `apiKey`, `userId`, `userName`, `keyName`, `authenticatedAt`

Credential is sent as `Authorization: Bearer <apiKey>`.

OAuth providers add `x-oauth-token: Bearer <token>` + `x-oauth-provider`.
Providers: `anthropic`, `github-copilot`, `codex`, `command-code`.

Login flow (`cmd login`) opens
`<studio>/studio/auth/cli?callback=http://127.0.0.1:<port>/callback&state=<state>&mode=redirect`
and validates the resulting key with `GET /alpha/whoami`.

---

## 3. Headers

All names come from this constant map:

```js
mb = {
  OAUTH_TOKEN:         "x-oauth-token",
  OAUTH_PROVIDER:      "x-oauth-provider",
  PROJECT_SLUG:        "x-project-slug",
  TASTE_LEARNING:      "x-taste-learning",
  CLI_ENVIRONMENT:     "x-cli-environment",
  CLI_VERSION:         "x-command-code-version",
  CLI_SURFACE:         "x-cli-surface",
  OSS_PRIMARY_PROVIDER:"x-oss-primary-provider",
  SESSION_ID:          "x-session-id",
  CMD_ZDR:             "x-cmd-zdr"
}
```

### 3.1 Session headers — `buildCommandAuthHeaders`

Used for every conversation/session request (harness transport → `commandAuthHeaders`).

```js
{
  "Content-Type": "application/json",
  "User-Agent": "cli",
  "x-command-code-version": "1.93.6",
  "x-cli-environment": "production",      // production | staging | local
  "x-cli-surface": "cli",                 // only when set: cli | rpc | acp
  "x-project-slug": "<current dir name>",
  "x-taste-learning": "true",             // "true" | "false"
  "x-session-id": "<session uuid>",
  "Authorization": "Bearer <apiKey>",     // only if key exists
  "x-oss-primary-provider": "<env>",      // only if OSS_PRIMARY_PROVIDER set
  "x-cmd-zdr": "1",                       // only if CMD_ZDR=1
  "x-oauth-token": "Bearer <token>",      // only for OAuth providers
  "x-oauth-provider": "anthropic"         // only for OAuth providers
}
```

### 3.2 Generic API client headers — `buildCommandApiHeaders`

Used by `createApiClient` (usage, billing, artifacts, share, lifecycle, etc.).

```js
{
  "Content-Type": "application/json",
  "x-cli-environment": "production",
  "x-cli-surface": "cli",           // conditional
  "Authorization": "Bearer <key>",  // conditional
  "traceparent": "00-<traceId>-<spanId>-01",   // conditional
  ...callerHeaders,                 // spread before UA so callers can override
  "User-Agent": "cli",
  "x-command-code-version": "1.93.6",
  "x-cmd-zdr": "1"                  // conditional
}
```

### 3.3 Transport-level headers — `createNodeTransport`

Applied last, beneath the resolved header set:

```js
{
  "content-type": "application/json",   // omitted for multipart (FormData sets boundary)
  ...defaultHeaders,
  ...(await headers()),                 // 3.1 or 3.2
  ...perCallHeaders
}
```

### 3.4 Other headers seen on the wire

| Header | Where |
|---|---|
| `accept: application/json` | models catalog, notices, telemetry relay |
| `if-none-match: "<version>"` | `GET /provider/v1/models` (ETag revalidation) |
| `if-none-match: <etag>` | `GET /provider/v1/notices` |
| `accept: text/event-stream` | `/alpha/sandbox/stream/:id` |
| `last-event-id: <n>` | sandbox SSE reconnect |
| `x-cmd-span-receipt` | **response** header, read back as span receipt |
| `x-cmd-telemetry-identity: off` | OTLP exporter, when identity relay disabled |
| `x-opencode-session` | only when base URL host is `opencode.ai` |
| `X-Api-Key` / `x-api-key` | BYOK `anthropic-messages` wire only |

### 3.5 User-Agent detail

The Command Code API gets the literal string **`cli`** (`pb = "cli"`), not a
versioned UA. BYOK providers get `command-code/<cliVersion>`
(`byokUserAgent`), and `clientIdentityHeaders` will *not* inject a UA if the
caller already supplied a `user-agent`.

---

## 4. Endpoints

### 4.1 Inference

#### `POST /alpha/generate` — main chat turn (stream)

The core call. Streams one JSON object per line (NDJSON, **not** SSE).

```json
{
  "config": { },
  "memory": null,
  "taste": null,
  "skills": null,
  "permissionMode": "standard",
  "threadId": "uuid-or-omitted",
  "mode": "standard",
  "promptCache": "off",
  "subagent": { "toolCallId": "…", "agentType": "explore" },
  "params": {
    "model": "claude-sonnet-4-5",
    "messages": [
      { "role": "user", "content": [{ "type": "text", "text": "hi" }] },
      { "role": "assistant", "content": [
          { "type": "text", "text": "…" },
          { "type": "reasoning", "text": "…" },
          { "type": "tool-call", "toolCallId": "t1", "toolName": "read_file", "input": { } }
      ]},
      { "role": "tool", "content": [
          { "type": "tool-result", "toolCallId": "t1", "toolName": "read_file",
            "output": { "type": "text", "value": "…" } }
      ]},
      { "role": "user", "content": [
          { "type": "image", "image": "data:image/png;base64,…", "mimeType": "image/png" }
      ]}
    ],
    "tools": [
      { "name": "read_file", "description": "…", "input_schema": { } }
    ],
    "system": [
      { "type": "text", "text": "…", "cache_control": { "type": "ephemeral" } }
    ],
    "max_tokens": 64000,
    "stream": true,
    "temperature": 0.2,
    "reasoning_effort": "high"
  }
}
```

- `permissionMode` is normalized: `bypass` → `auto-accept`; `plan`/`auto-accept` pass through; anything else → `standard`.
- `mode` may also be `custom-agent` (sub-agent runs).
- `messages` are re-serialized by `toWireMessages` — tool results become `role: "tool"`, thinking becomes `type: "reasoning"`.
- `system` entries are joined with `\n`; entries marked cacheable get `cache_control: {type: "ephemeral"}`.

**Stream event types** (parsed by `consumeStream`):
`text-delta`, `reasoning-start`, `reasoning-delta`, `reasoning-end`,
`tool-call`, `tool-result`, `finish` (carries `totalUsage`), `abort`.

**Retries:** up to 6 attempts (`is = 5`) when `rawFinishReason === "pause_turn"`.

#### `POST /alpha/agent/generate` — generate an agent definition

```json
{ "description": "…", "model": "<modelId>" }
```

Headers here are minimal: only `x-session-id` and OAuth pair.

#### `POST /provider/v1/systemone` — system-one model call

```json
{ "model": "jev", "…": "passthrough request" }
```

---

### 4.2 Account & billing

| Method | Route | Notes |
|---|---|---|
| `GET` | `/alpha/whoami` | Used for API-key validation at login |
| `GET` | `/alpha/whoami?limits=1` | Usage view, includes org/limits |
| `GET` | `/alpha/billing/credits?orgId=…` | Credits + plan |
| `GET` | `/alpha/billing/subscriptions?orgId=…` | Subscription state |
| `GET` | `/alpha/usage/summary?orgId=…&since=…` | Usage summary |
| `GET` | `/alpha/namespaces` | User namespaces |

Query params are built with `URLSearchParams`; `null`/`undefined` are dropped.

---

### 4.3 Model catalog & notices

| Method | Route | Headers |
|---|---|---|
| `GET` | `/provider/v1/models?view=client` | `accept: application/json`, `if-none-match: "<catalogVersion>"` |
| `GET` | `/provider/v1/notices` | `accept: application/json`, `if-none-match: <etag>` |

Both return `304` when unchanged. Catalog polling uses `retry-after` on
`429`/`503` and backs off exponentially. Disable with
`CMD_DISABLE_REMOTE_MODEL_CATALOG=1`; notices with `CMD_DISABLE_NOTICES=1`.

---

### 4.4 Tools

#### `POST /alpha/web-search`

```json
{
  "query": "…",
  "numResults": 5,
  "allowedDomains": ["example.com"],
  "blockedDomains": ["spam.example"]
}
```

`allowedDomains` and `blockedDomains` are mutually exclusive.

#### `POST /alpha/web-fetch`

```json
{ "url": "https://…", "format": "markdown" }
```

`format` ∈ `markdown | text | html`. Client-side SSRF guard blocks private
and loopback hosts before sending.

---

### 4.5 Artifacts

Artifact IDs match `/^[a-z0-9]{16}$/`. Body max 2 MiB.

| Method | Route | Body |
|---|---|---|
| `POST` | `/alpha/artifacts` | `{ "title": "…", "html": "…", "visibility": "private" }` |
| `GET` | `/alpha/artifacts` | — (returns `{artifacts:[…]}`) |
| `POST` | `/alpha/artifacts/{id}/versions` | `{ "html": "…", "title": "…", "visibility": "…" }` |
| `POST` | `/alpha/artifacts/{id}/update` | same (returns `{artifact}`) |
| `DELETE` | `/alpha/artifacts/{id}` | — |

`visibility` ∈ `private | public`.

---

### 4.6 Session sharing

```http
POST   /alpha/share/create   { "sessionId": "…", "messages": [ … ] }
POST   /alpha/share/append   { "sessionId": "…", "secret": "…", "message": { … } }
DELETE /alpha/share/delete   { "sessionId": "…", "secret": "…" }
```

`DELETE` here carries a JSON body (the transport supports it).

---

### 4.7 Taste packages

| Method | Route | Auth |
|---|---|---|
| `GET` | `/beta/taste/packages` | `Authorization: Bearer <key>` |
| `POST` | `/beta/taste/packages/{namespace}` | multipart (`postMultipart`) |
| `GET` | `/beta/taste/packages/{namespace}/{packageName}/download` | `Authorization: Bearer <key>` |
| `GET` | `/internal/profile/{login}/packages/{packageName}/download` | public, no auth |

The multipart upload sends `Authorization` as its only header; transport omits
`content-type` so `FormData` can set the boundary.

---

### 4.8 Cloud sandbox

| Method | Route | Body |
|---|---|---|
| `POST` | `/alpha/sandbox/start` | `{ "repoUrl": "…", "prompt": "…", "mode": "rpc", "baseBranch"?: "…", "model"?: "…", "effort"?: "…" }` |
| `GET` | `/alpha/sandbox/sessions` | — |
| `GET` | `/alpha/sandbox/status/{id}` | — |
| `POST` | `/alpha/sandbox/stop/{id}` | `{}` |
| `POST` | `/alpha/sandbox/continue/{id}` | `{ "prompt": "…", "mode"?, "model"?, "effort"?, "restart"?: true }` |
| `POST` | `/alpha/sandbox/input/{id}` | JSON-RPC frame |
| `GET` | `/alpha/sandbox/transcript/{id}` | — |
| `GET` | `/alpha/sandbox/history/{id}?turns=n` | — |
| `GET` | `/alpha/sandbox/stream/{id}` | SSE (`accept: text/event-stream`, optional `last-event-id`) |

`stream` reconnects up to 3 times with 1 s delay, then falls back to polling
every 3 s for up to 180 s.

---

### 4.9 Telemetry & lifecycle

| Method | Route | Detail |
|---|---|---|
| `POST` | `/v1/telemetry/traces` | OTLP/HTTP trace export, `Authorization: Bearer <key>` |
| `POST` | `/alpha/fingerprint/record` | `{ "thumbmark": "<sha256>", "components": { … } }` |
| `POST` | `/alpha/lifecycle-events` | `{ "eventType": "…", "metadata": { … } }` |

Fingerprint components (all hashed with a salt): `machineIdHash`,
`macHashes[]`, `osUserHash`, `hostnameHash`, `gitEmailHash`, `platform`,
`arch`, `osRelease`, `cpuModel`, `cpuCount`, `memGiB`, `isContainer`,
`timezone`, `runtime: "cli"`, `collectorVersion`.

Telemetry is disabled by `DO_NOT_TRACK=1`, `localOnly`, or `telemetry: false`
in the config file. OTLP is additionally disabled by `OTEL_SDK_DISABLED=true`.

---

### 4.10 Third-party / non-API hosts

| Host / command | Purpose |
|---|---|
| `https://models.dev/api.json` | Catalog seed |
| `npm view command-code versions --json` | Update check (spawns npm) |
| `https://github.com` via `giget` | Skill / template installs |
| `https://discord.com/api/v10` | `/rc` remote control (`Authorization: Bot <token>`) |
| `https://api.telegram.org/bot<token>/<method>` | `/rc` remote control |
| BYOK base URLs | `api.anthropic.com`, `api.openai.com`, `openrouter.ai/api/v1`, `api.groq.com/openai/v1`, `api.mistral.ai/v1`, `api.x.ai/v1`, `api.together.xyz/v1`, `api.cerebras.ai/v1`, `api.deepinfra.com/v1/openai`, `api.perplexity.ai`, `ai-gateway.vercel.sh/v1`, `localhost:11434/v1` (Ollama), `127.0.0.1:1234/v1` (LM Studio) |

BYOK headers: `authorization: Bearer <key>` for OpenAI-family wire,
`x-api-key: <key>` for `anthropic-messages` wire, plus
`User-Agent: command-code/<version>`.

---

## 5. Errors & retries

Error body shape:

```json
{ "error": { "message": "…", "type": "…", "code": "…", "status": 429 } }
```

| Status | Error class |
|---|---|
| 400 | `BadRequestError` |
| 401 | `AuthenticationError` |
| 403 | `PermissionDeniedError` |
| 404 | `NotFoundError` |
| 409 | `ConflictError` |
| 422 | `UnprocessableEntityError` |
| 429 | `RateLimitError` |
| 5xx | `InternalServerError` |

Retryable statuses: **408, 429, 500–599**. Network failures map to
`APIConnectionError` with `status: 0` and `retryable: true`.

Request IDs come back in the `lb-request-id` response header. Mid-stream
failures are surfaced as `retryable: true, midStream: true`.

Notable error codes: `USAGE_EXCEEDED`, `INSUFFICIENT_CREDITS`,
`MODEL_NOT_AVAILABLE`, `PREMIUM_CREDITS_EXHAUSTED`, `SPEND_LIMIT_REACHED`,
`USAGE_LIMIT_REACHED`.

---

## 6. Minimal reproduction

```bash
: "${COMMAND_CODE_API_KEY:?set it}"
export COMMAND_CODE_API_KEY

SESSION=$(uuidgen)
SLUG=$(basename "$PWD")
VERSION=1.93.6

curl -N https://api.commandcode.ai/alpha/generate \
  -H "Content-Type: application/json" \
  -H "User-Agent: cli" \
  -H "Authorization: Bearer $COMMAND_CODE_API_KEY" \
  -H "x-command-code-version: $VERSION" \
  -H "x-cli-environment: production" \
  -H "x-session-id: $SESSION" \
  -H "x-project-slug: $SLUG" \
  -H "x-taste-learning: false" \
  -d '{
    "config": {},
    "memory": null, "taste": null, "skills": null,
    "permissionMode": "standard",
    "mode": "standard",
    "params": {
      "model": "<model-id>",
      "messages": [{"role":"user","content":[{"type":"text","text":"say hi"}]}],
      "tools": [],
      "system": "You are a helpful assistant.",
      "max_tokens": 1024,
      "stream": true
    }
  }'
```

For a plain non-streaming check, `GET /alpha/whoami` with the same
`Authorization` + `x-cli-environment` headers is enough.
