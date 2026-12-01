# Multi-key pooling

The proxy holds several Command Code API keys and rotates them, so one
exhausted or invalid key does not take the service down.

## Configuring keys

Three sources, unioned in this order. Duplicates are dropped, first wins.

| Source | Format |
|---|---|
| `COMMAND_CODE_API_KEYS` | `label:key,label2:key2` — comma **or** newline separated |
| `COMMAND_CODE_API_KEY` | a single bare key |
| `COMMAND_CODE_KEYS_FILE` | path to a file, one key per line, `#` comments, `label:key` allowed |

```bash
# inline
export COMMAND_CODE_API_KEYS="main:user_aaa...,backup:user_bbb..."

# or a file, better for secrets management
printf 'main:user_aaa...\nbackup:user_bbb...\n' > keys.txt
export COMMAND_CODE_KEYS_FILE=$PWD/keys.txt
```

Labels are cosmetic — they appear in `/admin/keys` instead of a masked key.

## Selection

Round-robin over available keys (`KeyPool.acquire`). A key is *available* when
its cooldown has expired. If every key is cooling down, the pool returns the one
that recovers soonest rather than failing outright.

## Failover

`open_generate` retries across keys, at most once per key:

| Upstream status | Behaviour |
|---|---|
| `401`, `403` | park the key, try the next |
| `429` | park briefly, try the next |
| `5xx` | park briefly, try the next |
| other `4xx` | **do not** retry — the request is wrong, not the key |

Cooldowns:

| Class | Duration |
|---|---|
| auth (401/403) | 900 s |
| rate limit (429) | 30 s |
| server (5xx) | 15 s |
| network / timeout | 10 s |

Any success resets that key's cooldown to zero.

## Why 403 is not treated as "auth" alone

The upstream reuses `403` for *model not recognized*, which is a request error
rather than a credential error. The proxy inspects the upstream `error.code`
(`BAD_REQUEST`, `FORBIDDEN`) and classifies those as `invalid_request_error` so
clients see the truth. It still parks the key on a real 403, because a genuine
permission failure means that key cannot serve this call.

## Observability

`GET /admin/keys` returns masked state — never raw keys:

```json
{"keys":[{"label":"primary","key":"user_4m7…uitF","available":true,
          "cooldown_remaining_s":0.0,"successes":2,"failures":0,"last_error":null},
         {"label":"bogus","key":"user_inv…aaaa","available":false,
          "cooldown_remaining_s":899.3,"successes":0,"failures":1,
          "last_error":"Invalid 'Authorization' header or token."}]}
```

This endpoint is guarded by `PROXY_API_KEY` when that is set. Bind the proxy to
loopback unless you have configured client auth.

## Verified behaviour

Run against the live API with one valid and one deliberately invalid key:

```
primary  successes=2  failures=0  available=true
bogus    successes=0  failures=1  available=false  cooldown=899.3s
         last_error="Invalid 'Authorization' header or token."
```

Both requests succeeded on the primary key after the bogus key was tried once
and parked.

## Limits

- Cooldowns live in process memory. Restarting the proxy resets them.
- There is no shared state across replicas — each instance pools independently.
- Keys are never written to disk by the proxy itself.
