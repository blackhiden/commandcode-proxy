# Docker

## Image design

Two-stage build on `python:3.12-slim`:

1. **builder** — creates `/opt/venv` and installs pinned wheels.
2. **runtime** — copies only the venv and `app/`. No compilers, no pip cache.

`git` is installed deliberately: the upstream validates a `config` block that
includes branch, status and recent commits for the working directory.

The container runs as uid 10002 (`ccproxy`). The name is not `proxy` because
Debian 13's base image already ships a `proxy` user at uid 10001 — using that
name makes `useradd` fail with exit 9.

## Build

```bash
cd python
docker build -t commandcode-openai-proxy:1.0.0 .
```

## Run

```bash
docker run --rm \
  -p 127.0.0.1:8787:8787 \
  -e COMMAND_CODE_API_KEYS="main:user_aaa...,backup:user_bbb..." \
  commandcode-openai-proxy:1.0.0
```

Notes:

- `HOST` defaults to `0.0.0.0` **inside** the container; the published port is
  pinned to `127.0.0.1` so it is not exposed to your network.
- `PORT` defaults to `8787`.
- Set `PROXY_API_KEY` (16+ chars) before exposing it anywhere non-local.

## How `.env` reaches the container

This is the trap that produces `No API key configured` even though `.env` is
populated.

Compose reads `.env` **for its own file interpolation only** (`${VAR}` inside
`docker-compose.yaml`). It does *not* inject those variables into the container.
The shipped `docker-compose.yaml` therefore declares `env_file`, which loads
**every** variable from `.env` automatically — no per-variable `environment:`
entries are needed:

```yaml
services:
  proxy:
    env_file:
      - path: .env
        required: false      # don't fail if the file is absent
```

Every line in `.env` then becomes a real environment variable inside the
container, which is what `app/config.py` reads via `os.environ`.

If both `env_file` and `environment` set the same key, `environment` wins.
This compose file uses `network_mode: host`, so `HOST=127.0.0.1` from `.env`
binds to the host's loopback and stays reachable locally. If you switch to
port mapping (`-p 127.0.0.1:8787:8787`) instead, override `HOST` to `0.0.0.0`
so the published port can reach the container.

Verify:

```bash
docker compose config | grep COMMAND_CODE_API_KEY   # resolved interpolation
docker exec ccproxy env | grep -c COMMAND_CODE      # present in container
curl -s localhost:8787/healthz                      # keys reported
curl -s localhost:8787/admin/keys                   # masked pool state
```

Inside the container there is no `.env` file (it is in `.dockerignore`), so the
file loader never applies there — environment variables are the only source,
which is the correct design for containers.

## Compose

```bash
cp ../.env.example .env
docker compose up -d --build
docker compose ps
```

`.env` is passed via `env_file` (already declared in the shipped
`docker-compose.yaml`), so secrets stay out of the image and out of
`docker run` history. `docker compose config` shows the resolved
`environment:` block, which is a quick way to confirm the file was picked up.

The service is hardened: `read_only: true`, `tmpfs: /tmp`,
`no-new-privileges:true`, and a loopback-only port binding.

## Healthcheck

Built into the image:

```dockerfile
HEALTHCHECK CMD python -c "... urlopen('/healthz') ..."
```

`docker inspect --format '{{.State.Health.Status}}' ccproxy` should reach
`healthy` about 10 s after start.

## Describing a real repo to the upstream

By default `workingDir` is `/app` inside the container, which is empty and not a
git repo. To give the model real workspace context, mount a directory and point
the proxy at it:

```yaml
services:
  proxy:
    volumes:
      - "${PWD}:/workspace:ro"
    working_dir: /workspace
    environment:
      PROXY_WORKING_DIR: /workspace
```

## Build cache

`requirements.txt` is copied before `app/`, so editing application code does not
reinstall dependencies.

## Verified

```
docker build                   → image built (sha256:33976af0…)
docker run (2 keys)            → health=healthy
GET  /healthz                  → {"ok":true,"keys":2,"keysAvailable":2}
POST /v1/chat/completions      → content:"container", finish_reason:"stop"
POST (stream:true)             → data: chunks … , usage reported
GET  /admin/keys               → bogus key parked 899s after a 401
```
