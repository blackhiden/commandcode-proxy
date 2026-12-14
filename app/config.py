"""Configuration for the Command Code OpenAI proxy."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_URLS = {
    "prod": "https://api.commandcode.ai",
    "staging": "https://staging-api.commandcode.ai",
    "local": "http://localhost:9090",
}

# .env files are looked up relative to the working directory and to this file,
# so `uvicorn app.main:create_app` works no matter where it is launched from.
_ENV_CANDIDATES = (
    ".env",
    "python/.env",
    str(Path(__file__).resolve().parent.parent / ".env"),
    str(Path(__file__).resolve().parent.parent.parent / ".env"),
)


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def load_env_file(path: Path) -> dict[str, str]:
    """Minimal .env parser: KEY=value, # comments, optional quotes, `export`."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        values[key] = _strip_quotes(value.strip())
    return values


def load_env_files(explicit: str | None = None) -> list[str]:
    """Populate os.environ from .env files. Real env vars always win.

    Returns the list of files actually read, for diagnostics.
    """
    read: list[str] = []
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    for entry in _ENV_CANDIDATES:
        candidates.append(Path(entry))

    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not resolved.is_file() or str(resolved) in seen:
            continue
        seen.add(str(resolved))
        for key, value in load_env_file(resolved).items():
            # A value already present in the real environment takes precedence.
            if os.environ.get(key, "") == "" and value != "":
                os.environ[key] = value
        read.append(str(resolved))
    return read


@dataclass
class Settings:
    api_key: str = ""
    api_keys_raw: str = ""
    keys_file: str = ""
    proxy_api_key: str = ""
    base_url: str = BASE_URLS["prod"]
    api_env: str = "prod"
    cli_version: str = "1.96.2"
    cli_surface: str = "cli"
    taste_learning: bool = True
    cmd_zdr: bool = False
    oss_primary_provider: str = ""
    project_slug: str = ""
    default_model: str = ""
    model_map: dict[str, str] = field(default_factory=dict)
    max_tokens_default: int = 64000
    request_timeout_s: float = 300.0
    port: int = 8787
    host: str = "127.0.0.1"
    working_dir: str = ""
    server_config_ttl_s: float = 30.0
    cache_dir: str = ""
    log_level: str = "info"
    env_files_read: list[str] = field(default_factory=list)

    def has_any_key(self) -> bool:
        return bool(self.api_key or self.api_keys_raw or self.keys_file)

    def problems(self) -> list[str]:
        issues: list[str] = []
        if not self.has_any_key():
            issues.append(
                "No API key configured. Set COMMAND_CODE_API_KEYS "
                "(comma-separated, `label:key` allowed), COMMAND_CODE_API_KEY, "
                "or COMMAND_CODE_KEYS_FILE."
            )
            issues.append(
                f"cwd={os.getcwd()}; .env read={self.env_files_read or 'none'}; "
                f"looked for {list(_ENV_CANDIDATES)}"
            )
        if self.proxy_api_key and len(self.proxy_api_key) < 16:
            issues.append("PROXY_API_KEY should be at least 16 characters when set")
        try:
            from urllib.parse import urlparse

            parsed = urlparse(self.base_url)
            if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1"):
                issues.append(f"refusing non-HTTPS upstream: {self.base_url}")
        except Exception:
            issues.append(f"COMMANDCODE_API_URL is not a valid URL: {self.base_url}")
        return issues


def _positive_int(raw: str | None, fallback: int) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return fallback
    return value if value > 0 else fallback


def _parse_bool(raw: str | None, fallback: bool) -> bool:
    if raw is None:
        return fallback
    value = str(raw).strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return fallback


def _positive_float(raw: str | None, fallback: float) -> float:
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return fallback
    return value if value > 0 else fallback


def _parse_model_map(raw: str | None) -> dict[str, str]:
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {
        key: value.strip()
        for key, value in parsed.items()
        if isinstance(key, str) and isinstance(value, str) and value.strip()
    }


def load_settings(env: dict[str, str] | None = None, *, env_file: str | None = None) -> Settings:
    # Read .env before snapshotting, unless the caller supplied an explicit map.
    if env is None:
        env_files_read = load_env_files(env_file)
        env = dict(os.environ)
    else:
        env_files_read = []

    api_env = (env.get("COMMANDCODE_API_ENV") or "").strip().lower()
    if api_env not in ("prod", "staging", "local"):
        api_env = "prod"

    base_url = (env.get("COMMANDCODE_API_URL") or BASE_URLS[api_env]).rstrip("/")

    cwd = os.getcwd()
    working_dir = (env.get("PROXY_WORKING_DIR") or "").strip() or cwd

    cache_dir = (env.get("COMMANDCODE_CACHE_DIR") or "").strip() or str(
        Path.home() / ".commandcode" / "cache" / "model-catalog" / "v1"
    )

    return Settings(
        api_key=(env.get("COMMAND_CODE_API_KEY") or "").strip(),
        api_keys_raw=(env.get("COMMAND_CODE_API_KEYS") or "").strip(),
        keys_file=(env.get("COMMAND_CODE_KEYS_FILE") or "").strip(),
        proxy_api_key=(env.get("PROXY_API_KEY") or "").strip(),
        base_url=base_url,
        api_env=api_env,
        cli_version=(env.get("COMMANDCODE_CLI_VERSION") or "").strip() or "1.96.2",
        cli_surface=(env.get("COMMANDCODE_CLI_SURFACE") or "").strip() or "cli",
        taste_learning=_parse_bool(env.get("COMMANDCODE_TASTE_LEARNING"), True),
        cmd_zdr=(env.get("CMD_ZDR") or "").strip() == "1",
        oss_primary_provider=(env.get("OSS_PRIMARY_PROVIDER") or "").strip(),
        project_slug=(env.get("COMMANDCODE_PROJECT_SLUG") or "").strip() or Path(cwd).name,
        default_model=(env.get("DEFAULT_MODEL") or "").strip(),
        model_map=_parse_model_map(env.get("MODEL_MAP")),
        max_tokens_default=_positive_int(env.get("MAX_TOKENS_DEFAULT"), 64000),
        request_timeout_s=_positive_float(env.get("REQUEST_TIMEOUT_MS"), 300000.0) / 1000.0,
        port=_positive_int(env.get("PORT"), 8787),
        host=(env.get("HOST") or "127.0.0.1").strip(),
        working_dir=working_dir,
        server_config_ttl_s=_positive_float(env.get("SERVER_CONFIG_TTL_MS"), 30000.0) / 1000.0,
        cache_dir=cache_dir,
        log_level=(env.get("LOG_LEVEL") or "info").strip().lower(),
        env_files_read=env_files_read,
    )
