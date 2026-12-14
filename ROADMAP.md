# Roadmap

## Current

- OpenAI-compatible `/v1/chat/completions` and `/v1/models`.
- Multi-key pooling with cooldowns and `/admin/keys`.
- Command Code 1.96.x wire contract (`/v1/generate`).

## Next

- Keep `COMMANDCODE_CLI_VERSION` current as the upstream raises its minimum.
- Add a live smoke test that asserts the 1.96.x header set.
- Document the Node implementation's alignment separately (it lives outside
  this Python project).

## Deferred

- `tool_choice` (not supported upstream).
- Per-conversation `config` caching (the CLI memoizes per process; the proxy
  uses a TTL).
- Response caching.
