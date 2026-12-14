# Code graph

## Modules

```text
app/main.py
├── app/config.py          Settings, load_settings
├── app/keys.py            KeyPool, parse_keys
├── app/server_config.py   ServerConfigCache
├── app/translate.py       build_upstream_body, map_*
├── app/upstream.py        open_generate, translate_events
└── app/catalog.py         ModelCatalog
```

## Key call paths

- `create_app()` → `load_settings()` → `parse_keys()` → `KeyPool()`
- `POST /v1/chat/completions` → `build_upstream_body()` →
  `open_generate()` → `translate_events()`
- `GET /v1/models` → `ModelCatalog.get()` → `_fetch()` → `_parse_catalog()`
- `GET /admin/keys` → `KeyPool.snapshot()`

## Data shapes

- OpenAI request: `messages`, `tools`, `max_tokens`, `temperature`,
  `reasoning_effort`, `stream`.
- Upstream body: `config`, `memory`, `taste`, `skills`, `permissionMode`,
  `threadId`, `params`.
- Upstream events: `text-delta`, `reasoning-delta`, `tool-call`, `finish`,
  `error`, `abort`.
