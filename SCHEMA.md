# Schema

## Client → proxy: `POST /v1/chat/completions`

```json
{
  "model": "deepseek/deepseek-v4.1-flash",
  "messages": [{"role": "user", "content": "hi"}],
  "tools": [{"type": "function", "function": {"name": "f", "parameters": {}}}],
  "max_tokens": 1024,
  "temperature": 0.2,
  "reasoning_effort": "high",
  "stream": false
}
```

## Proxy → upstream: `POST /v1/generate`

```json
{
  "config": {
    "workingDir": "/path",
    "date": "2026-12-15",
    "environment": "linux",
    "structure": ["app", "tests"],
    "isGitRepo": true,
    "currentBranch": "main",
    "mainBranch": "main",
    "gitStatus": "Working tree clean",
    "recentCommits": ["abc123 subject"]
  },
  "memory": null,
  "taste": null,
  "skills": null,
  "permissionMode": "standard",
  "threadId": "<session uuid>",
  "params": {
    "model": "deepseek/deepseek-v4.1-flash",
    "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
    "tools": [],
    "system": [{"type": "text", "text": "...", "cache_control": {"type": "ephemeral"}}],
    "max_tokens": 1024,
    "stream": true,
    "temperature": 0.2,
    "reasoning_effort": "high"
  }
}
```

`mode` is omitted for the main agent. `promptCache` and `subagent` are optional.

## Upstream → proxy: NDJSON events

```json
{"type": "text-delta", "text": "hi"}
{"type": "reasoning-delta", "text": "..."}
{"type": "tool-call", "toolCallId": "t1", "toolName": "f", "input": {}}
{"type": "finish", "rawFinishReason": "end_turn", "totalUsage": {"inputTokens": 1, "outputTokens": 1}}
```

## Proxy → client: OpenAI

Streaming: `data: {"object":"chat.completion.chunk",...}\n\n`, then
`data: [DONE]\n\n`.

Non-streaming: `{"object":"chat.completion","choices":[...],"usage":{...}}`.

Errors: `{"error":{"message":"...","type":"...","param":null,"code":null}}`.
