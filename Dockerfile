# Multi-stage Dockerfile for Agent Hub (self-contained UI + Linux bwrap/strace sandbox support)
FROM node:22-slim AS web-builder
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    XDG_CONFIG_HOME=/data/config \
    XDG_DATA_HOME=/data/share

RUN apt-get update && apt-get install -y --no-install-recommends \
      git \
      bubblewrap \
      strace \
      ca-certificates \
      curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/
COPY --from=web-builder /build/web/dist ./src/agent_hub/_web_dist

RUN pip install --no-cache-dir . \
    && useradd --create-home --shell /bin/bash agenthub \
    && mkdir -p /data/config /data/share /workspace \
    && chown -R agenthub:agenthub /data /workspace

USER agenthub
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8765/api/health || exit 1

# Bind 0.0.0.0 inside container; publish loopback-only on host:
#   docker run -p 127.0.0.1:8765:8765 -v /path/to/projects:/workspace -v agent-hub-data:/data ghcr.io/yeshwanthudayshankar/agent-hub:latest
ENTRYPOINT ["agent-hub"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8765", "--root", "/workspace", "--no-global"]
