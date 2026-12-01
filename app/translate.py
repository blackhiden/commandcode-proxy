"""OpenAI <-> Command Code wire translation."""

from __future__ import annotations

import base64
import json
import re
import uuid
from typing import Any, Iterable

EFFORTS = {"off", "low", "medium", "high", "xhigh", "max"}

DEFAULT_MAX_IMAGE_BYTES = 10 * 1024 * 1024
IMAGE_FETCH_TIMEOUT_S = 15.0

_DATA_URL = re.compile(r"^data:([^;,]+)?(;base64)?,(.*)$", re.DOTALL)


class BadRequest(Exception):
    status = 400
    type = "invalid_request_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def new_completion_id() -> str:
    return f"chatcmpl-{uuid.uuid4().hex[:24]}"


def new_session_id() -> str:
    return str(uuid.uuid4())


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def _parse_tool_arguments(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _decode_data_url(url: str) -> tuple[str, str, str] | None:
    match = _DATA_URL.match(url)
    if not match:
        return None
    mime = match.group(1) or "application/octet-stream"
    is_b64 = bool(match.group(2))
    payload = match.group(3) or ""
    if is_b64:
        data = payload
    else:
        data = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    return mime, data, f"data:{mime};base64,{data}"


async def _fetch_image(url: str, max_bytes: int) -> tuple[str, str]:
    import httpx

    async with httpx.AsyncClient(timeout=IMAGE_FETCH_TIMEOUT_S) as client:
        response = await client.get(url)
        response.raise_for_status()
        body = response.content
        if len(body) > max_bytes:
            raise BadRequest(f"image_url is {len(body)} bytes, over the {max_bytes} byte limit")
        mime = (response.headers.get("content-type") or "image/png").split(";")[0].strip()
        return mime, base64.b64encode(body).decode("ascii")


async def _image_part(image_url: Any, max_bytes: int) -> dict | None:
    if not isinstance(image_url, str) or not image_url:
        return None
    if image_url.startswith("data:"):
        decoded = _decode_data_url(image_url)
        if not decoded:
            raise BadRequest("malformed data URL in image_url")
        mime, _data, canonical = decoded
        return {"type": "image", "image": canonical, "mimeType": mime}
    if re.match(r"^https?://", image_url, re.IGNORECASE):
        mime, data = await _fetch_image(image_url, max_bytes)
        return {"type": "image", "image": f"data:{mime};base64,{data}", "mimeType": mime}
    raise BadRequest("image_url must be a data: or http(s): URL")


async def convert_messages(
    messages: Iterable[Any], *, max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES
) -> tuple[list[dict], list[str]]:
    system_parts: list[str] = []
    wire: list[dict] = []
    tool_names: dict[str, str] = {}
    pending_tool_results: list[dict] = []

    def flush_tool_results() -> None:
        nonlocal pending_tool_results
        if pending_tool_results:
            wire.append({"role": "tool", "content": pending_tool_results})
            pending_tool_results = []

    for message in messages:
        if not isinstance(message, dict):
            raise BadRequest("each message must be an object")
        role = message.get("role")

        if role in ("system", "developer"):
            text = _text_of(message.get("content"))
            if text.strip():
                system_parts.append(text)
            continue

        if role == "user":
            flush_tool_results()
            parts: list[dict] = []
            content = message.get("content")
            chunks = content if isinstance(content, list) else [{"type": "text", "text": str(content or "")}]
            for chunk in chunks:
                if not isinstance(chunk, dict):
                    continue
                kind = chunk.get("type")
                if kind == "text":
                    if chunk.get("text"):
                        parts.append({"type": "text", "text": chunk["text"]})
                elif kind == "image_url":
                    part = await _image_part((chunk.get("image_url") or {}).get("url"), max_image_bytes)
                    if part:
                        parts.append(part)
                elif kind in ("input_audio", "file"):
                    parts.append({"type": "text", "text": "[unsupported attachment omitted by proxy]"})
            if parts:
                wire.append({"role": "user", "content": parts})
            continue

        if role == "assistant":
            flush_tool_results()
            parts = []
            text = _text_of(message.get("content"))
            if text:
                parts.append({"type": "text", "text": text})

            reasoning = message.get("reasoning_content") or message.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                parts.append({"type": "reasoning", "text": reasoning})

            for call in message.get("tool_calls") or []:
                fn = (call or {}).get("function") or {}
                name = fn.get("name")
                if not name:
                    continue
                call_id = call.get("id") or f"call_{uuid.uuid4().hex[:24]}"
                tool_names[call_id] = name
                parts.append(
                    {
                        "type": "tool-call",
                        "toolCallId": call_id,
                        "toolName": name,
                        "input": _parse_tool_arguments(fn.get("arguments")),
                    }
                )
            if parts:
                wire.append({"role": "assistant", "content": parts})
            continue

        if role in ("tool", "function"):
            call_id = message.get("tool_call_id") or f"call_{uuid.uuid4().hex[:24]}"
            pending_tool_results.append(
                {
                    "type": "tool-result",
                    "toolCallId": call_id,
                    "toolName": tool_names.get(call_id) or message.get("name") or "unknown",
                    "output": {"type": "text", "value": _text_of(message.get("content"))},
                }
            )
            continue

        raise BadRequest(f"unsupported message role: {role!r}")

    flush_tool_results()
    return wire, system_parts


def convert_tools(tools: Any) -> list[dict]:
    if not isinstance(tools, list):
        return []
    out = []
    for tool in tools:
        if not isinstance(tool, dict) or tool.get("type") != "function":
            continue
        fn = tool.get("function") or {}
        if not fn.get("name"):
            continue
        out.append(
            {
                "name": fn["name"],
                "description": fn.get("description") or "",
                "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    return out


def convert_system(system_parts: list[str]) -> list[dict] | None:
    sections = [part for part in system_parts if isinstance(part, str) and part.strip()]
    if not sections:
        return None
    out = []
    last = len(sections) - 1
    for index, text in enumerate(sections):
        section = {"type": "text", "text": f"{text}\n" if index < last else text}
        if index == last:
            section["cache_control"] = {"type": "ephemeral"}
        out.append(section)
    return out


def resolve_model(requested: Any, default_model: str, model_map: dict[str, str]) -> str:
    model = requested.strip() if isinstance(requested, str) else ""
    if not model:
        if default_model:
            return default_model
        raise BadRequest("`model` is required")
    return model_map.get(model, model)


def map_effort(request: dict) -> str | None:
    explicit = request.get("reasoning_effort")
    if isinstance(explicit, str) and explicit in EFFORTS:
        return explicit
    reasoning = request.get("reasoning")
    if isinstance(reasoning, dict):
        effort = reasoning.get("effort")
        if isinstance(effort, str) and effort in EFFORTS:
            return effort
    if explicit == "minimal":
        return "low"
    return None


async def build_upstream_body(request: dict, settings: Any, server_config: dict) -> dict:
    if not isinstance(request, dict):
        raise BadRequest("request body must be a JSON object")
    messages = request.get("messages")
    if not isinstance(messages, list) or not messages:
        raise BadRequest("`messages` must be a non-empty array")

    wire_messages, system_parts = await convert_messages(messages)
    if not wire_messages:
        raise BadRequest("no convertible messages after system extraction")

    model = resolve_model(request.get("model"), settings.default_model, settings.model_map)
    tools = convert_tools(request.get("tools") or request.get("functions"))

    max_tokens = (
        request.get("max_completion_tokens")
        or request.get("max_tokens")
        or settings.max_tokens_default
    )
    try:
        max_tokens = int(max_tokens)
    except (TypeError, ValueError):
        raise BadRequest("`max_tokens` must be an integer") from None

    params: dict[str, Any] = {
        "model": model,
        "messages": wire_messages,
        "tools": tools,
        "max_tokens": max_tokens,
        "stream": True,
    }
    system = convert_system(system_parts)
    if system:
        params["system"] = system
    if isinstance(request.get("temperature"), (int, float)):
        params["temperature"] = request["temperature"]
    effort = map_effort(request)
    if effort:
        params["reasoning_effort"] = effort

    return {
        "config": server_config,
        "memory": None,
        "taste": None,
        "skills": None,
        "permissionMode": "standard",
        "mode": "agent",
        "params": params,
    }


def map_finish_reason(raw: Any) -> str:
    value = str(raw or "").lower()
    if value in ("tool_use", "tool-calls", "tool_calls"):
        return "tool_calls"
    if value in ("length", "max_tokens"):
        return "length"
    if value == "refusal":
        return "content_filter"
    return "stop"


def map_usage(usage: dict | None) -> dict:
    usage = usage or {}
    prompt = int(usage.get("inputTokens") or 0)
    completion = int(usage.get("outputTokens") or 0)
    cached = int(usage.get("cacheReadTokens") or 0)
    out = {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
    }
    if cached:
        out["prompt_tokens_details"] = {"cached_tokens": cached}
    return out
