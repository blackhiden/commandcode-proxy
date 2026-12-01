"""Model catalog: fetch the full list from the upstream.

`GET /provider/v1/models?view=client` returns all models the account can see.
It needs no auth and advertises `refreshAfterSeconds` (900), plus an ETag for
cheap revalidation.

Resolution order for /v1/models:
  1. in-memory cache, if still fresh
  2. upstream fetch (ETag revalidation against the cached copy)
  3. on-disk CLI cache (~/.commandcode/cache/model-catalog/v1)
  4. DEFAULT_MODEL only, as a last resort
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger("ccproxy.catalog")

CATALOG_PATH = "/provider/v1/models?view=client"
DEFAULT_TTL_S = 900.0
MIN_RETRY_S = 60.0
FETCH_TIMEOUT_S = 10.0


def _to_openai_model(model: dict) -> dict:
    """Map an upstream catalog entry onto an OpenAI model object.

    OpenAI clients only require id/object/created/owned_by; the extra fields are
    additive and ignored by strict clients.
    """
    display = model.get("display") or {}
    entry: dict[str, Any] = {
        "id": model.get("id"),
        "object": "model",
        "created": int(time.time()),
        "owned_by": model.get("owned_by") or "command-code",
    }
    if display.get("label") or model.get("name"):
        entry["name"] = display.get("label") or model.get("name")
    if model.get("context_length"):
        entry["context_window"] = model["context_length"]
    if model.get("maxOutputTokens"):
        entry["max_output_tokens"] = model["maxOutputTokens"]
    if display.get("description"):
        entry["description"] = display["description"]
    if display.get("group"):
        entry["group"] = display["group"]
    if model.get("category"):
        entry["category"] = model["category"]
    if model.get("reasoningEfforts"):
        entry["reasoning_efforts"] = model["reasoningEfforts"]
    if isinstance(model.get("pricing"), dict):
        entry["pricing"] = model["pricing"]
    return entry


def _parse_catalog(payload: Any) -> tuple[list[dict], float, str | None]:
    """Return (models, ttl_seconds, catalog_version)."""
    if not isinstance(payload, dict):
        return [], DEFAULT_TTL_S, None
    data = payload.get("data")
    if isinstance(data, dict):
        data = data.get("models")
    if not isinstance(data, list):
        return [], DEFAULT_TTL_S, None
    models = [
        _to_openai_model(item)
        for item in data
        if isinstance(item, dict) and item.get("id")
    ]
    ttl = payload.get("refreshAfterSeconds")
    ttl = float(ttl) if isinstance(ttl, (int, float)) and ttl > 0 else DEFAULT_TTL_S
    return models, ttl, payload.get("catalogVersion")


def _read_disk_cache(cache_dir: str) -> list[dict]:
    directory = Path(cache_dir)
    try:
        files = sorted(directory.glob("*.json"))
    except OSError:
        return []
    if not files:
        return []
    try:
        payload = json.loads(files[-1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    body = payload.get("body") if isinstance(payload, dict) else None
    models, _ttl, _version = _parse_catalog(body if body is not None else payload)
    return models


class ModelCatalog:
    def __init__(
        self,
        *,
        base_url: str,
        settings: Any,
        client: httpx.AsyncClient,
        cache_dir: str = "",
        fallback_model: str = "",
    ):
        self._base_url = base_url.rstrip("/")
        self._settings = settings
        self._client = client
        self._cache_dir = cache_dir
        self._fallback_model = fallback_model

        self._models: list[dict] = []
        self._etag: str | None = None
        self._expires_at = 0.0
        self._retry_after = 0.0
        self._lock = asyncio.Lock()
        self._source = "none"

    @property
    def source(self) -> str:
        return self._source

    def _is_fresh(self) -> bool:
        return bool(self._models) and time.monotonic() < self._expires_at

    def _fallback(self) -> list[dict]:
        if self._fallback_model:
            return [
                {
                    "id": self._fallback_model,
                    "object": "model",
                    "created": int(time.time()),
                    "owned_by": "command-code",
                    "source": "fallback",
                }
            ]
        return []

    async def _fetch(self) -> tuple[list[dict], float, str | None, str | None]:
        """Return (models, ttl, etag, version). Empty models means no change."""
        headers = {
            "accept": "application/json",
            "User-Agent": "cli",
            "x-command-code-version": self._settings.cli_version,
            "x-cli-environment": "production"
            if self._settings.api_env == "prod"
            else self._settings.api_env,
        }
        if self._etag:
            headers["if-none-match"] = f'"{self._etag}"' if not self._etag.startswith('"') else self._etag

        response = await self._client.get(
            f"{self._base_url}{CATALOG_PATH}",
            headers=headers,
            timeout=FETCH_TIMEOUT_S,
        )

        if response.status_code == 304:
            return [], DEFAULT_TTL_S, self._etag, None
        if response.status_code != 200:
            raise httpx.HTTPStatusError(
                f"catalog returned {response.status_code}",
                request=response.request,
                response=response,
            )

        models, ttl, version = _parse_catalog(response.json())
        etag = response.headers.get("etag")
        if etag:
            etag = etag.strip('"')
        return models, ttl, etag, version

    async def get(self, *, force: bool = False) -> list[dict]:
        if not force and self._is_fresh():
            return self._models

        async with self._lock:
            if not force and self._is_fresh():
                return self._models

            now = time.monotonic()
            if not force and self._models and now < self._retry_after:
                return self._models

            try:
                models, ttl, etag, _version = await self._fetch()
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("model catalog fetch failed: %s", exc)
                if self._models:
                    # Keep serving what we have; retry soon rather than on every call.
                    self._expires_at = time.monotonic() + MIN_RETRY_S
                    return self._models
                disk = _read_disk_cache(self._cache_dir) if self._cache_dir else []
                if disk:
                    self._models = disk
                    self._source = "disk"
                    self._expires_at = time.monotonic() + MIN_RETRY_S
                    return self._models
                self._models = self._fallback()
                self._source = "fallback"
                self._expires_at = time.monotonic() + MIN_RETRY_S
                return self._models

            if models:
                self._models = models
                self._source = "upstream"
                if etag:
                    self._etag = etag
            elif self._models:
                # 304 Not Modified: content unchanged, just extend freshness.
                self._source = "upstream-304"
            else:
                disk = _read_disk_cache(self._cache_dir) if self._cache_dir else []
                self._models = disk or self._fallback()
                self._source = "disk" if disk else "fallback"

            self._expires_at = time.monotonic() + max(ttl, MIN_RETRY_S)
            self._retry_after = 0.0
            return self._models
