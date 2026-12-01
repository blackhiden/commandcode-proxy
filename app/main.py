"""FastAPI application: OpenAI-compatible surface over /alpha/generate."""

from __future__ import annotations

import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .config import Settings, load_settings
from .keys import KeyPool, parse_keys
from .server_config import ServerConfigCache
from .translate import (
    BadRequest,
    build_upstream_body,
    map_finish_reason,
    map_usage,
    new_completion_id,
)
from .upstream import UpstreamError, open_generate, translate_events

log = logging.getLogger("ccproxy")

MAX_BODY_BYTES = 32 * 1024 * 1024


def _error(message: str, *, type: str = "invalid_request_error", code: str | None = None) -> dict:
    return {"error": {"message": message, "type": type, "param": None, "code": code}}


def _load_models(cache_dir: str, default_model: str) -> list[dict]:
    fallback = [{"id": default_model or "deepseek/deepseek-v4.1-flash", "owned_by": "command-code"}]
    directory = Path(cache_dir)
    try:
        files = sorted(directory.glob("*.json"))
    except OSError:
        return fallback
    if not files:
        return fallback
    try:
        parsed = json.loads(files[-1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback
    models = (parsed.get("body") or {}).get("data")
    if not isinstance(models, list) or not models:
        return fallback
    out = []
    for model in models:
        if not isinstance(model, dict) or not model.get("id"):
            continue
        entry = {
            "id": model["id"],
            "object": "model",
            "owned_by": model.get("owned_by") or "command-code",
        }
        if model.get("context_length"):
            entry["context_window"] = model["context_length"]
        out.append(entry)
    return out or fallback


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()

    problems = settings.problems()
    if problems:
        raise RuntimeError("invalid configuration:\n  - " + "\n  - ".join(problems))

    keys = parse_keys(
        {
            "COMMAND_CODE_API_KEYS": getattr(settings, "api_keys_raw", ""),
            "COMMAND_CODE_API_KEY": settings.api_key,
            "COMMAND_CODE_KEYS_FILE": getattr(settings, "keys_file", ""),
        }
    )
    pool = KeyPool(keys)
    server_config_cache = ServerConfigCache(settings.working_dir, settings.server_config_ttl_s)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        timeout = httpx.Timeout(settings.request_timeout_s, connect=15.0)
        limits = httpx.Limits(max_connections=200, max_keepalive_connections=50)
        app.state.client = httpx.AsyncClient(timeout=timeout, limits=limits)
        app.state.pool = pool
        app.state.settings = settings
        try:
            yield
        finally:
            await app.state.client.aclose()

    app = FastAPI(title="command-code openai proxy", version="1.0.0", lifespan=lifespan)

    def authorize(request: Request) -> bool:
        if not settings.proxy_api_key:
            return True
        header = request.headers.get("authorization") or ""
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        return token == settings.proxy_api_key

    @app.get("/healthz")
    @app.get("/")
    async def health() -> JSONResponse:
        return JSONResponse(
            {
                "ok": True,
                "upstream": settings.base_url,
                "apiEnv": settings.api_env,
                "keys": len(pool),
                "keysAvailable": sum(1 for k in pool.keys if k.available()),
            }
        )

    @app.get("/v1/models")
    async def models(request: Request) -> JSONResponse:
        if not authorize(request):
            return JSONResponse(_error("invalid proxy API key", type="authentication_error"), status_code=401)
        data = _load_models(settings.cache_dir, settings.default_model)
        return JSONResponse({"object": "list", "data": data})

    @app.get("/admin/keys")
    async def admin_keys(request: Request) -> JSONResponse:
        """Masked key pool status — never returns raw keys."""
        if not authorize(request):
            return JSONResponse(_error("invalid proxy API key", type="authentication_error"), status_code=401)
        return JSONResponse({"keys": pool.snapshot()})

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        if not authorize(request):
            return JSONResponse(_error("invalid proxy API key", type="authentication_error"), status_code=401)

        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            return JSONResponse(_error(f"request body exceeds {MAX_BODY_BYTES} bytes"), status_code=413)
        if not raw.strip():
            return JSONResponse(_error("request body is empty"), status_code=400)
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            return JSONResponse(_error(f"invalid JSON: {exc}"), status_code=400)

        try:
            server_config = await server_config_cache.get()
            body = await build_upstream_body(payload, settings, server_config)
        except BadRequest as exc:
            return JSONResponse(_error(str(exc)), status_code=400)

        wants_stream = payload.get("stream") is True
        client: httpx.AsyncClient = request.app.state.client

        try:
            upstream_response, api_key, _session = await open_generate(
                settings=settings,
                client=client,
                pool=pool,
                body=body,
            )
        except UpstreamError as exc:
            status = exc.status if 400 <= exc.status < 600 else 502
            return JSONResponse(_error(exc.message, type=exc.type, code=exc.code), status_code=status)

        if wants_stream:
            completion_id = new_completion_id()
            created = int(time.time())
            model_name = body["params"]["model"]

            async def event_stream():
                tool_index = 0
                role_sent = False
                try:
                    def ensure_role() -> str | None:
                        nonlocal role_sent
                        if role_sent:
                            return None
                        role_sent = True
                        return _sse(
                            {
                                "id": completion_id,
                                "object": "chat.completion.chunk",
                                "created": created,
                                "model": model_name,
                                "choices": [
                                    {"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}
                                ],
                            }
                        )

                    async for event in translate_events(upstream_response):
                        kind = event["kind"]
                        if kind == "text":
                            first = ensure_role()
                            if first:
                                yield first
                            yield _sse(
                                {
                                    "id": completion_id,
                                    "object": "chat.completion.chunk",
                                    "created": created,
                                    "model": model_name,
                                    "choices": [{"index": 0, "delta": {"content": event["text"]}, "finish_reason": None}],
                                }
                            )
                        elif kind == "reasoning":
                            first = ensure_role()
                            if first:
                                yield first
                            yield _sse(
                                {
                                    "id": completion_id,
                                    "object": "chat.completion.chunk",
                                    "created": created,
                                    "model": model_name,
                                    "choices": [
                                        {"index": 0, "delta": {"reasoning_content": event["text"]}, "finish_reason": None}
                                    ],
                                }
                            )
                        elif kind == "tool_call":
                            first = ensure_role()
                            if first:
                                yield first
                            yield _sse(
                                {
                                    "id": completion_id,
                                    "object": "chat.completion.chunk",
                                    "created": created,
                                    "model": model_name,
                                    "choices": [
                                        {
                                            "index": 0,
                                            "delta": {
                                                "tool_calls": [
                                                    {
                                                        "index": tool_index,
                                                        "id": event["id"],
                                                        "type": "function",
                                                        "function": {
                                                            "name": event["name"],
                                                            "arguments": event["arguments"],
                                                        },
                                                    }
                                                ]
                                            },
                                            "finish_reason": None,
                                        }
                                    ],
                                }
                            )
                            tool_index += 1
                        elif kind == "finish":
                            first = ensure_role()
                            if first:
                                yield first
                            chunk = {
                                "id": completion_id,
                                "object": "chat.completion.chunk",
                                "created": created,
                                "model": model_name,
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {},
                                        "finish_reason": map_finish_reason(event["finishReason"]),
                                    }
                                ],
                            }
                            if event.get("usage"):
                                chunk["usage"] = map_usage(event["usage"])
                            yield _sse(chunk)

                    yield "data: [DONE]\n\n"
                except UpstreamError as exc:
                    yield _sse(_error(exc.message, type=exc.type, code=exc.code))
                    yield "data: [DONE]\n\n"
                finally:
                    await upstream_response.aclose()

            return StreamingResponse(
                event_stream(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
            )

        # Non-streaming: aggregate the upstream stream.
        content_parts: list[str] = []
        tool_calls: list[dict] = []
        finish_reason = "stop"
        usage = None
        try:
            async for event in translate_events(upstream_response):
                kind = event["kind"]
                if kind == "text":
                    content_parts.append(event["text"])
                elif kind == "tool_call":
                    tool_calls.append(
                        {
                            "id": event["id"],
                            "type": "function",
                            "function": {"name": event["name"], "arguments": event["arguments"]},
                        }
                    )
                elif kind == "finish":
                    finish_reason = map_finish_reason(event["finishReason"])
                    if event.get("usage"):
                        usage = map_usage(event["usage"])
        except UpstreamError as exc:
            status = exc.status if 400 <= exc.status < 600 else 502
            return JSONResponse(_error(exc.message, type=exc.type, code=exc.code), status_code=status)
        finally:
            await upstream_response.aclose()

        message: dict[str, Any] = {
            "role": "assistant",
            "content": "".join(content_parts) or None,
        }
        if tool_calls:
            message["tool_calls"] = tool_calls

        return JSONResponse(
            {
                "id": new_completion_id(),
                "object": "chat.completion",
                "created": int(time.time()),
                "model": body["params"]["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
                "usage": usage or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            }
        )

    return app


app = None
if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    _settings = load_settings()
    uvicorn.run(create_app(_settings), host=_settings.host, port=_settings.port, log_level=_settings.log_level)
