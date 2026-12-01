"""Multiple Command Code API key handling with rotation and failover."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path

# How long a key is parked after a failure of a given class.
COOLDOWN_AUTH_S = 900.0  # 401/403 — key is bad, park it for a while
COOLDOWN_RATE_LIMIT_S = 30.0  # 429 — short park, retry soon
COOLDOWN_SERVER_S = 15.0  # 5xx — very short park
COOLDOWN_NETWORK_S = 10.0

AUTH_STATUSES = (401, 403)
RATE_LIMIT_STATUSES = (429,)


def mask_key(key: str) -> str:
    """Never log a full key."""
    if len(key) <= 12:
        return "***"
    return f"{key[:8]}…{key[-4:]}"


@dataclass
class ApiKey:
    key: str
    label: str = ""
    successes: int = 0
    failures: int = 0
    last_error: str = ""
    cooldown_until: float = 0.0
    last_used: float = 0.0

    @property
    def masked(self) -> str:
        return mask_key(self.key)

    @property
    def display(self) -> str:
        return self.label or self.masked

    def available(self, now: float | None = None) -> bool:
        return (now or time.monotonic()) >= self.cooldown_until

    def to_public_dict(self, now: float | None = None) -> dict:
        now = now or time.monotonic()
        return {
            "label": self.display,
            "key": self.masked,
            "available": self.available(now),
            "cooldown_remaining_s": max(0.0, round(self.cooldown_until - now, 1)),
            "successes": self.successes,
            "failures": self.failures,
            "last_error": self.last_error or None,
        }


class KeyPool:
    """Round-robin key selection with per-key cooldowns."""

    def __init__(self, keys: list[ApiKey]):
        if not keys:
            raise ValueError("KeyPool requires at least one key")
        self._keys = keys
        self._index = 0
        self._lock = asyncio.Lock()

    def __len__(self) -> int:
        return len(self._keys)

    @property
    def keys(self) -> list[ApiKey]:
        return list(self._keys)

    async def acquire(self, exclude: set[str] | None = None) -> ApiKey:
        """Return the next available key, skipping `exclude` (already tried)."""
        exclude = exclude or set()
        async with self._lock:
            now = time.monotonic()
            total = len(self._keys)
            for offset in range(total):
                candidate = self._keys[(self._index + offset) % total]
                if candidate.key in exclude:
                    continue
                if not candidate.available(now):
                    continue
                self._index = (self._index + offset + 1) % total
                candidate.last_used = now
                return candidate

            # Everything is cooling down or excluded: take the key that comes
            # back soonest, unless it was already tried in this request.
            candidates = [k for k in self._keys if k.key not in exclude]
            if not candidates:
                candidates = list(self._keys)
            candidate = min(candidates, key=lambda k: k.cooldown_until)
            candidate.last_used = now
            return candidate

    def report_success(self, key: ApiKey) -> None:
        key.successes += 1
        key.cooldown_until = 0.0

    def report_failure(self, key: ApiKey, status: int, message: str = "") -> None:
        key.failures += 1
        key.last_error = message[:300]
        now = time.monotonic()
        if status in AUTH_STATUSES:
            key.cooldown_until = now + COOLDOWN_AUTH_S
        elif status in RATE_LIMIT_STATUSES:
            key.cooldown_until = now + COOLDOWN_RATE_LIMIT_S
        elif status >= 500:
            key.cooldown_until = now + COOLDOWN_SERVER_S
        elif status == 0:
            key.cooldown_until = now + COOLDOWN_NETWORK_S
        # 4xx that are not auth/rate-limit are the caller's fault, not the key's.

    def snapshot(self) -> list[dict]:
        now = time.monotonic()
        return [k.to_public_dict(now) for k in self._keys]


def _split_keys(raw: str) -> list[str]:
    parts: list[str] = []
    for chunk in raw.replace("\n", ",").split(","):
        value = chunk.strip().strip('"').strip("'")
        if value:
            parts.append(value)
    return parts


def _label_and_key(entry: str) -> tuple[str, str]:
    """Support `label:key` as well as a bare key."""
    if ":" in entry:
        maybe_label, maybe_key = entry.split(":", 1)
        if maybe_label and maybe_key and not maybe_label.startswith("user_"):
            return maybe_label.strip(), maybe_key.strip()
    return "", entry.strip()


def parse_keys(env: dict[str, str]) -> list[ApiKey]:
    """Collect keys from env vars and an optional keys file.

    Precedence/union order:
      1. COMMAND_CODE_API_KEYS  (comma or newline separated, `label:key` allowed)
      2. COMMAND_CODE_API_KEY   (single key)
      3. keys listed in COMMAND_CODE_KEYS_FILE (one per line, `#` comments)
    Duplicates are dropped, first occurrence wins.
    """
    entries: list[tuple[str, str]] = []

    for raw in _split_keys(env.get("COMMAND_CODE_API_KEYS") or ""):
        entries.append(_label_and_key(raw))

    single = (env.get("COMMAND_CODE_API_KEY") or "").strip()
    if single:
        entries.append(_label_and_key(single))

    keys_file = (env.get("COMMAND_CODE_KEYS_FILE") or "").strip()
    if keys_file:
        try:
            text = Path(keys_file).read_text(encoding="utf-8")
        except OSError:
            text = ""
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            entries.append(_label_and_key(line))

    seen: set[str] = set()
    keys: list[ApiKey] = []
    for label, key in entries:
        if not key or key in seen:
            continue
        seen.add(key)
        keys.append(ApiKey(key=key, label=label or f"key{len(keys) + 1}"))
    return keys
