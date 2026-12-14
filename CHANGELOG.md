# Changelog

## [Unreleased]

### Changed

- Align the upstream contract with `command-code@1.96.x`:
  - `POST /v1/generate` replaces `POST /alpha/generate`.
  - Default `COMMANDCODE_CLI_VERSION` is `1.96.2`; the upstream now rejects
    versions below `1.96.0` with `403 upgrade_required`.
  - `x-cli-surface: cli` is sent by default.
  - `x-taste-learning` defaults to `true` and is configurable.
  - `x-cmd-zdr: 1` is sent when `CMD_ZDR=1`.
  - `x-oss-primary-provider` is sent when `OSS_PRIMARY_PROVIDER` is set.
  - The request body carries `threadId` (the session id) and no longer sends
    `mode` for the main agent.
  - The model-catalog fetch sends only `accept` and `if-none-match`.

### Added

- `COMMANDCODE_CLI_SURFACE`, `COMMANDCODE_TASTE_LEARNING`, `CMD_ZDR`, and
  `OSS_PRIMARY_PROVIDER` configuration.
- Tests for the 1.96.x header set, conditional headers, `/v1/generate`, and
  `threadId`.

## [1.0.0]

- Initial FastAPI proxy with multi-key pooling, model catalog, and Docker
  support.
