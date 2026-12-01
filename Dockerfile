# syntax=docker/dockerfile:1

# ---- build stage: resolve wheels once, so runtime image stays slim ----
FROM python:3.12-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

COPY requirements.txt .
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

# ---- runtime ----
FROM python:3.12-slim AS runtime

LABEL org.opencontainers.image.title="commandcode-openai-proxy" \
      org.opencontainers.image.description="OpenAI-compatible proxy for Command Code /alpha/generate" \
      org.opencontainers.image.licenses="UNLICENSED"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    HOST=0.0.0.0 \
    PORT=8787

# git is required: the upstream validates a config block that includes
# branch / status / recent commits for the working directory.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Run unprivileged. The name is deliberately unique: Debian's base image
# already ships a `proxy` user at uid 10001.
RUN useradd --create-home --uid 10002 --shell /usr/sbin/nologin ccproxy

COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY app ./app

USER ccproxy

EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request,sys; \
url=f\"http://127.0.0.1:{os.environ.get('PORT','8787')}/healthz\"; \
sys.exit(0 if urllib.request.urlopen(url, timeout=4).status==200 else 1)"

CMD ["sh", "-c", "uvicorn app.main:create_app --factory --host \"$HOST\" --port \"$PORT\" --log-level \"${LOG_LEVEL:-info}\""]
