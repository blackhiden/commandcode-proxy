"""Upstream client for POST /v1/generate, with key failover."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx

from .translate import new_session_id

GENERATE_PATH = "/v1/generate"


class UpstreamError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status: int = 502,
        type: str = "upstream_error",
        code: str | None = None,
        body: Any = None,
    ):
        super().__init__(message)
        self.message = message
        self.status = status
        self.type = type
        self.code = code
        self.body = body


def classify_status(status: int, upstream_code: str | None = None) -> str:
    code = upstream_code.upper() if isinstance(upstream_code, str) else None
    if code in ("BAD_REQUEST", "FORBIDDEN", "UNPROCESSABLE_ENTITY"):
        return "invalid_request_error"
    if status == 401:
        return "authentication_error"
    if status == 403:
        return "permission_error"
    if status == 429:
        return "rate_limit_error"
    if status in (400, 422):
        return "invalid_request_error"
    if status == 404:
        return "not_found_error"
    return "upstream_error"


def build_headers(settings: Any, api_key: str, session_id: str) -> dict[str, str]:
    """Mirror command-code@1.96.x `buildCommandAuthHeaders`."""
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "cli",
        "x-command-code-version": settings.cli_version,
        "x-cli-environment": "production" if settings.api_env == "prod" else settings.api_env,
        "x-project-slug": settings.project_slug,
        "x-taste-learning": "true" if settings.taste_learning else "false",
        "x-session-id": session_id,
    }
    if settings.cli_surface:
        headers["x-cli-surface"] = settings.cli_surface
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if settings.oss_primary_provider:
        headers["x-oss-primary-provider"] = settings.oss_primary_provider
    if settings.cmd_zdr:
        headers["x-cmd-zdr"] = "1"
    return headers


def _error_detail(raw: str) -> tuple[str, str | None, Any]:
    if not raw:
        return "upstream error", None, None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return raw[:500], None, None
    error = parsed.get("error") if isinstance(parsed, dict) else None
    if isinstance(error, dict):
        message = error.get("message") or raw[:500]
        return message, error.get("code"), parsed
    if isinstance(parsed, dict) and parsed.get("message"):
        return parsed["message"], parsed.get("code"), parsed
    return raw[:500], None, parsed


async def open_generate(
    *,
    settings: Any,
    client: httpx.AsyncClient,
    pool: Any,
    body: dict,
) -> tuple[httpx.Response, Any, str]:
    """Open the stream, failing over across keys.

    Returns (response, api_key_object, session_id). The caller owns closing
    the response.
    """
    url = f"{settings.base_url}{GENERATE_PATH}"
    session_id = new_session_id()
    # The CLI sends the session id as `threadId`; the upstream uses it to group
    # turns. Keep the header and body in sync.
    body = {**body, "threadId": session_id}
    tried: set[str] = set()
    last_error: UpstreamError | None = None

    attempts = max(1, len(pool))
    for _ in range(attempts):
        api_key = await pool.acquire(exclude=tried)
        tried.add(api_key.key)

        request = client.build_request(
            "POST",
            url,
            headers=build_headers(settings, api_key.key, session_id),
            content=json.dumps(body),
        )
        try:
            response = await client.send(request, stream=True)
        except httpx.TimeoutException:
            pool.report_failure(api_key, 0, "timeout")
            last_error = UpstreamError("upstream request timed out", status=504, type="timeout_error")
            continue
        except httpx.HTTPError as exc:
            pool.report_failure(api_key, 0, str(exc))
            last_error = UpstreamError(f"network error reaching {url}: {exc}", status=502)
            continue

        if response.is_success:
            pool.report_success(api_key)
            return response, api_key, session_id

        raw = (await response.aread()).decode("utf-8", "replace")
        await response.aclose()
        message, code, parsed = _error_detail(raw)
        pool.report_failure(api_key, response.status_code, message)

        last_error = UpstreamError(
            message,
            status=response.status_code,
            type=classify_status(response.status_code, code),
            code=code,
            body=parsed,
        )

        # Only auth/rate-limit/server problems are worth trying another key for.
        if response.status_code not in (401, 403, 429) and response.status_code < 500:
            raise last_error

    raise last_error or UpstreamError("all API keys failed", status=502)


async def iter_ndjson(response: httpx.Response) -> AsyncIterator[dict]:
    buffer = ""
    async for chunk in response.aiter_text():
        buffer += chunk
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.strip()
            if line:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    tail = buffer.strip()
    if tail:
        try:
            yield json.loads(tail)
        except ValueError:
            pass


async def translate_events(response: httpx.Response) -> AsyncIterator[dict]:
    """Yield text / reasoning / tool_call / finish events."""
    saw_finish = False
    aborted = False

    async for event in iter_ndjson(response):
        kind = event.get("type")

        if kind == "text-delta":
            text = event.get("text") or ""
            if text:
                yield {"kind": "text", "text": text}
            continue

        if kind == "reasoning-delta":
            text = event.get("text") or ""
            if text:
                yield {"kind": "reasoning", "text": text}
            continue

        if kind == "tool-call":
            name = event.get("toolName") or ""
            if not name:
                continue
            raw_input = event.get("input", event.get("args", {}))
            arguments = raw_input if isinstance(raw_input, str) else json.dumps(raw_input or {})
            yield {
                "kind": "tool_call",
                "id": event.get("toolCallId") or f"call_{new_session_id().replace('-', '')[:24]}",
                "name": name,
                "arguments": arguments,
            }
            continue

        if kind == "finish":
            saw_finish = True
            yield {
                "kind": "finish",
                "finishReason": event.get("rawFinishReason") or event.get("finishReason") or "end_turn",
                "usage": event.get("totalUsage") or {},
            }
            if event.get("rawFinishReason") == "pause_turn":
                continue
            return

        if kind == "error":
            error = event.get("error")
            if isinstance(error, str):
                raise UpstreamError(error, status=502)
            raise UpstreamError(
                (error or {}).get("message", "upstream stream error"),
                status=int((error or {}).get("statusCode") or 502),
            )

        if kind == "abort":
            aborted = True
            break

    if aborted:
        return
    if not saw_finish:
        raise UpstreamError(
            "upstream stream ended before a finish event; response was truncated",
            status=502,
        )
