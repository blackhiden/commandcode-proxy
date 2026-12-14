"""Offline tests: key pool + translation. No network, no credits."""

from __future__ import annotations

import json

import httpx
import pytest

from app.keys import ApiKey, KeyPool, mask_key, parse_keys
from app.translate import (
    BadRequest,
    build_upstream_body,
    convert_messages,
    convert_system,
    convert_tools,
    map_finish_reason,
    map_usage,
)
from app.upstream import build_headers, open_generate


class FakeSettings:
    default_model = "deepseek/deepseek-v4.1-flash"
    model_map = {"gpt-4o": "claude-sonnet-5-5"}
    max_tokens_default = 64000
    base_url = "https://api.example"
    api_env = "prod"
    cli_version = "1.96.2"
    cli_surface = "cli"
    taste_learning = True
    cmd_zdr = False
    oss_primary_provider = ""
    project_slug = "proj"


SERVER_CONFIG = {
    "workingDir": "/tmp/x",
    "date": "2026-12-01",
    "environment": "linux",
    "structure": ["src"],
    "isGitRepo": False,
    "currentBranch": "",
    "mainBranch": "",
    "gitStatus": "",
    "recentCommits": [],
}


# ── keys ────────────────────────────────────────────────────────────


def test_mask_key_hides_secret():
    masked = mask_key("user_1234567890abcdefXYZ")
    assert masked.startswith("user_123")
    assert masked.endswith("XYZ")
    assert "567890" not in masked


def test_parse_keys_supports_multiple_sources():
    keys = parse_keys(
        {
            "COMMAND_CODE_API_KEYS": "alpha:user_aaa, beta:user_bbb",
            "COMMAND_CODE_API_KEY": "user_ccc",
        }
    )
    assert [k.key for k in keys] == ["user_aaa", "user_bbb", "user_ccc"]
    assert keys[0].label == "alpha"


def test_parse_keys_dedupes():
    keys = parse_keys(
        {
            "COMMAND_CODE_API_KEYS": "user_same,user_same",
            "COMMAND_CODE_API_KEY": "user_same",
        }
    )
    assert len(keys) == 1


def test_parse_keys_newline_separated():
    keys = parse_keys({"COMMAND_CODE_API_KEYS": "user_a\nuser_b\n\nuser_c"})
    assert len(keys) == 3


def test_parse_keys_from_file(tmp_path):
    keys_file = tmp_path / "keys.txt"
    keys_file.write_text("# comment\nuser_file1\n\nlabel:user_file2\n")
    keys = parse_keys({"COMMAND_CODE_KEYS_FILE": str(keys_file)})
    assert [k.key for k in keys] == ["user_file1", "user_file2"]


@pytest.mark.asyncio
async def test_pool_round_robin():
    pool = KeyPool([ApiKey(key="k1"), ApiKey(key="k2")])
    first = await pool.acquire()
    second = await pool.acquire()
    assert {first.key, second.key} == {"k1", "k2"}


@pytest.mark.asyncio
async def test_pool_skips_cooling_keys():
    pool = KeyPool([ApiKey(key="k1"), ApiKey(key="k2")])
    k1 = pool.keys[0]
    pool.report_failure(k1, 401, "unauthorized")
    # k1 is parked, so repeated acquires must return k2
    for _ in range(3):
        assert (await pool.acquire()).key == "k2"


@pytest.mark.asyncio
async def test_pool_auth_failure_cools_longer_than_rate_limit():
    from app.keys import COOLDOWN_AUTH_S, COOLDOWN_RATE_LIMIT_S

    assert COOLDOWN_AUTH_S > COOLDOWN_RATE_LIMIT_S


@pytest.mark.asyncio
async def test_pool_success_clears_cooldown():
    pool = KeyPool([ApiKey(key="k1")])
    key = pool.keys[0]
    pool.report_failure(key, 429, "slow down")
    assert not key.available()
    pool.report_success(key)
    assert key.available()


@pytest.mark.asyncio
async def test_pool_excludes_tried_keys():
    pool = KeyPool([ApiKey(key="k1"), ApiKey(key="k2")])
    first = await pool.acquire()
    second = await pool.acquire(exclude={first.key})
    assert second.key != first.key


def test_pool_requires_a_key():
    with pytest.raises(ValueError):
        KeyPool([])


# ── translation ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_system_lifted_out_of_messages():
    messages, system = await convert_messages(
        [
            {"role": "system", "content": "be terse"},
            {"role": "developer", "content": "also short"},
            {"role": "user", "content": "hi"},
        ]
    )
    assert system == ["be terse", "also short"]
    assert len(messages) == 1
    assert messages[0]["role"] == "user"


@pytest.mark.asyncio
async def test_tool_calls_and_results_round_trip():
    messages, _ = await convert_messages(
        [
            {"role": "user", "content": "read it"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": '{"file_path":"/a"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "contents"},
        ]
    )
    assistant = next(m for m in messages if m["role"] == "assistant")
    assert assistant["content"][0]["type"] == "tool-call"
    assert assistant["content"][0]["input"] == {"file_path": "/a"}

    tool = next(m for m in messages if m["role"] == "tool")
    result = tool["content"][0]
    assert result["toolName"] == "read_file"
    assert result["output"]["value"] == "contents"


@pytest.mark.asyncio
async def test_image_data_url_inlined():
    messages, _ = await convert_messages(
        [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "look"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            }
        ]
    )
    image = messages[0]["content"][1]
    assert image["type"] == "image"
    assert image["mimeType"] == "image/png"
    assert image["image"].startswith("data:image/png;base64,")


@pytest.mark.asyncio
async def test_bad_role_rejected():
    with pytest.raises(BadRequest):
        await convert_messages([{"role": "wizard", "content": "x"}])


def test_tools_converted_to_input_schema():
    tools = convert_tools(
        [
            {
                "type": "function",
                "function": {
                    "name": "f",
                    "description": "d",
                    "parameters": {"type": "object", "properties": {"a": {"type": "string"}}},
                },
            }
        ]
    )
    assert tools[0]["name"] == "f"
    assert tools[0]["input_schema"]["properties"]["a"]["type"] == "string"


def test_convert_system_marks_last_section_cacheable():
    sections = convert_system(["a", "b"])
    assert sections[0]["text"] == "a\n"
    assert sections[1]["text"] == "b"
    assert sections[1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in sections[0]


def test_convert_system_empty():
    assert convert_system([]) is None
    assert convert_system(["   "]) is None


@pytest.mark.asyncio
async def test_body_has_required_config_and_permission_mode():
    body = await build_upstream_body(
        {"model": "gpt-4o", "messages": [{"role": "user", "content": "hi"}]},
        FakeSettings(),
        SERVER_CONFIG,
    )
    assert body["permissionMode"] == "standard"
    assert "mode" not in body  # command-code@1.96.x omits it for the main agent
    assert body["config"]["workingDir"] == "/tmp/x"
    assert body["params"]["model"] == "claude-sonnet-5-5"  # alias applied
    assert body["params"]["stream"] is True
    assert body["params"]["max_tokens"] == 64000


@pytest.mark.asyncio
async def test_body_rejects_empty_messages():
    with pytest.raises(BadRequest):
        await build_upstream_body({"model": "m", "messages": []}, FakeSettings(), SERVER_CONFIG)


@pytest.mark.asyncio
async def test_max_completion_tokens_preferred():
    body = await build_upstream_body(
        {"model": "m", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 5,
         "max_completion_tokens": 99},
        FakeSettings(),
        SERVER_CONFIG,
    )
    assert body["params"]["max_tokens"] == 99


@pytest.mark.asyncio
async def test_minimal_effort_becomes_low():
    body = await build_upstream_body(
        {"model": "m", "messages": [{"role": "user", "content": "hi"}], "reasoning_effort": "minimal"},
        FakeSettings(),
        SERVER_CONFIG,
    )
    assert body["params"]["reasoning_effort"] == "low"


@pytest.mark.asyncio
async def test_unknown_effort_dropped():
    body = await build_upstream_body(
        {"model": "m", "messages": [{"role": "user", "content": "hi"}], "reasoning_effort": "bogus"},
        FakeSettings(),
        SERVER_CONFIG,
    )
    assert "reasoning_effort" not in body["params"]


def test_finish_reason_mapping():
    assert map_finish_reason("tool_use") == "tool_calls"
    assert map_finish_reason("tool-calls") == "tool_calls"
    assert map_finish_reason("max_tokens") == "length"
    assert map_finish_reason("length") == "length"
    assert map_finish_reason("refusal") == "content_filter"
    assert map_finish_reason("end_turn") == "stop"
    assert map_finish_reason(None) == "stop"


def test_usage_mapping_includes_cache():
    usage = map_usage({"inputTokens": 10, "outputTokens": 5, "cacheReadTokens": 7})
    assert usage["prompt_tokens"] == 10
    assert usage["completion_tokens"] == 5
    assert usage["total_tokens"] == 15
    assert usage["prompt_tokens_details"]["cached_tokens"] == 7


def test_usage_mapping_omits_cache_when_zero():
    usage = map_usage({"inputTokens": 1, "outputTokens": 1})
    assert "prompt_tokens_details" not in usage


# ── upstream headers / request shape ────────────────────────────────


def test_build_headers_matches_cli_196():
    headers = build_headers(FakeSettings(), "user_key", "sid-1")
    assert headers["User-Agent"] == "cli"
    assert headers["x-command-code-version"] == "1.96.2"
    assert headers["x-cli-environment"] == "production"
    assert headers["x-cli-surface"] == "cli"
    assert headers["x-taste-learning"] == "true"
    assert headers["x-session-id"] == "sid-1"
    assert headers["x-project-slug"] == "proj"
    assert headers["Authorization"] == "Bearer user_key"
    assert "x-cmd-zdr" not in headers
    assert "x-oss-primary-provider" not in headers


def test_build_headers_conditional_flags():
    settings = FakeSettings()
    settings.taste_learning = False
    settings.cmd_zdr = True
    settings.oss_primary_provider = "anthropic"

    headers = build_headers(settings, "", "sid-2")
    assert headers["x-taste-learning"] == "false"
    assert headers["x-cmd-zdr"] == "1"
    assert headers["x-oss-primary-provider"] == "anthropic"
    assert "Authorization" not in headers


@pytest.mark.asyncio
async def test_open_generate_uses_v1_route_and_thread_id():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=b'{"type":"finish","rawFinishReason":"end_turn"}\n')

    pool = KeyPool([ApiKey(key="k1")])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        response, _key, session_id = await open_generate(
            settings=FakeSettings(),
            client=client,
            pool=pool,
            body={
                "config": {},
                "params": {
                    "model": "m",
                    "messages": [],
                    "tools": [],
                    "max_tokens": 1,
                    "stream": True,
                },
            },
        )
        await response.aclose()

    assert seen["url"].endswith("/v1/generate")
    assert seen["headers"]["x-cli-surface"] == "cli"
    assert seen["headers"]["x-session-id"] == session_id
    assert seen["body"]["threadId"] == session_id
