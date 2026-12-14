"""Model catalog tests: upstream fetch, ETag revalidation, fallbacks."""

from __future__ import annotations

import json

import httpx
import pytest

from app.catalog import CATALOG_PATH, ModelCatalog, _parse_catalog, _to_openai_model


class FakeSettings:
    cli_version = "1.96.2"
    api_env = "prod"


def _catalog_payload(models: list[dict], ttl: int = 900) -> dict:
    return {
        "catalogVersion": "abc123",
        "object": "list",
        "refreshAfterSeconds": ttl,
        "schemaVersion": 1,
        "roles": {"default": "m1"},
        "data": models,
    }


SAMPLE_MODELS = [
    {
        "id": "claude-sonnet-5-5",
        "name": "Claude Sonnet 5.5",
        "display": {"label": "Claude Sonnet 5.5", "group": "Anthropic", "description": "best combo"},
        "context_length": 1000000,
        "maxOutputTokens": 65536,
        "owned_by": "command-code",
        "category": "opensource",
        "reasoningEfforts": ["low", "high"],
        "pricing": {"inputCost": 2, "outputCost": 10},
    },
    {
        "id": "deepseek/deepseek-v4.1-flash",
        "name": "DeepSeek v4.1 Flash",
        "display": {"label": "DeepSeek v4.1 Flash"},
        "context_length": 1000000,
        "owned_by": "command-code",
    },
]


def _make_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_to_openai_model_maps_fields():
    entry = _to_openai_model(SAMPLE_MODELS[0])
    assert entry["id"] == "claude-sonnet-5-5"
    assert entry["object"] == "model"
    assert entry["owned_by"] == "command-code"
    assert entry["context_window"] == 1000000
    assert entry["max_output_tokens"] == 65536
    assert entry["group"] == "Anthropic"
    assert entry["reasoning_efforts"] == ["low", "high"]
    assert entry["pricing"]["outputCost"] == 10


def test_parse_catalog_reads_ttl_and_version():
    models, ttl, version = _parse_catalog(_catalog_payload(SAMPLE_MODELS, ttl=120))
    assert len(models) == 2
    assert ttl == 120
    assert version == "abc123"


def test_parse_catalog_tolerates_garbage():
    assert _parse_catalog(None) == ([], 900.0, None)
    assert _parse_catalog({"data": "nope"})[0] == []
    models, ttl, _ = _parse_catalog({"data": [{"no_id": 1}, {"id": "ok"}]})
    assert [m["id"] for m in models] == ["ok"]
    assert ttl == 900.0


@pytest.mark.asyncio
async def test_fetches_all_models_from_upstream():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        return httpx.Response(
            200,
            json=_catalog_payload(SAMPLE_MODELS),
            headers={"etag": '"etag-1"'},
        )

    async with _make_client(handler) as client:
        catalog = ModelCatalog(
            base_url="https://api.example",
            settings=FakeSettings(),
            client=client,
            fallback_model="fallback-model",
        )
        models = await catalog.get()

    assert len(models) == 2
    assert {m["id"] for m in models} == {"claude-sonnet-5-5", "deepseek/deepseek-v4.1-flash"}
    assert catalog.source == "upstream"
    assert seen["url"].endswith(CATALOG_PATH)
    # command-code@1.96.x sends only accept + if-none-match to the catalog.
    assert seen["headers"]["accept"] == "application/json"
    assert "x-command-code-version" not in seen["headers"]
    assert "x-cli-environment" not in seen["headers"]
    assert seen["headers"]["user-agent"] != "cli"


@pytest.mark.asyncio
async def test_second_call_is_cached():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json=_catalog_payload(SAMPLE_MODELS))

    async with _make_client(handler) as client:
        catalog = ModelCatalog(
            base_url="https://api.example",
            settings=FakeSettings(),
            client=client,
            fallback_model="fb",
        )
        await catalog.get()
        await catalog.get()

    assert calls["n"] == 1  # served from memory


@pytest.mark.asyncio
async def test_force_bypasses_cache():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json=_catalog_payload(SAMPLE_MODELS))

    async with _make_client(handler) as client:
        catalog = ModelCatalog(
            base_url="https://api.example",
            settings=FakeSettings(),
            client=client,
            fallback_model="fb",
        )
        await catalog.get()
        await catalog.get(force=True)

    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_etag_304_keeps_previous_models():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                200, json=_catalog_payload(SAMPLE_MODELS), headers={"etag": '"abc"'}
            )
        # second call must send if-none-match and get 304
        assert request.headers.get("if-none-match") == '"abc"'
        return httpx.Response(304)

    async with _make_client(handler) as client:
        catalog = ModelCatalog(
            base_url="https://api.example",
            settings=FakeSettings(),
            client=client,
            fallback_model="fb",
        )
        first = await catalog.get()
        second = await catalog.get(force=True)

    assert len(first) == 2
    assert len(second) == 2  # unchanged, not wiped


@pytest.mark.asyncio
async def test_falls_back_to_disk_cache(tmp_path):
    cache_file = tmp_path / "catalog.json"
    cache_file.write_text(json.dumps({"body": _catalog_payload(SAMPLE_MODELS)}))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    async with _make_client(handler) as client:
        catalog = ModelCatalog(
            base_url="https://api.example",
            settings=FakeSettings(),
            client=client,
            cache_dir=str(tmp_path),
            fallback_model="fb",
        )
        models = await catalog.get()

    assert len(models) == 2
    assert catalog.source == "disk"


@pytest.mark.asyncio
async def test_falls_back_to_default_model_when_all_else_fails(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network")

    async with _make_client(handler) as client:
        catalog = ModelCatalog(
            base_url="https://api.example",
            settings=FakeSettings(),
            client=client,
            cache_dir=str(tmp_path),
            fallback_model="only-model",
        )
        models = await catalog.get()

    assert [m["id"] for m in models] == ["only-model"]
    assert catalog.source == "fallback"


@pytest.mark.asyncio
async def test_network_failure_keeps_existing_models():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json=_catalog_payload(SAMPLE_MODELS))
        raise httpx.ConnectError("down")

    async with _make_client(handler) as client:
        catalog = ModelCatalog(
            base_url="https://api.example",
            settings=FakeSettings(),
            client=client,
            fallback_model="fb",
        )
        await catalog.get()
        models = await catalog.get(force=True)

    assert len(models) == 2  # stale data beats no data
