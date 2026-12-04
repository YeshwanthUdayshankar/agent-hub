FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app \
    AGENT_HUB_ISSUED_LEDGER=/data/issued_licenses.jsonl

WORKDIR /app
RUN pip install --no-cache-dir "fastapi>=0.115.0" "uvicorn>=0.32.0" "pydantic>=2.9.0" "pyyaml>=6.0.2"

COPY src/agent_hub/licensing.py /app/src/agent_hub/licensing.py
COPY src/agent_hub/config.py /app/src/agent_hub/config.py
COPY src/agent_hub/__init__.py /app/src/agent_hub/__init__.py
COPY scripts/license_webhook_server.py /app/scripts/license_webhook_server.py

RUN useradd -m -u 10001 webhook && mkdir -p /data && chown -R webhook:webhook /data /app
USER webhook

EXPOSE 8787
CMD ["sh", "-c", "uvicorn scripts.license_webhook_server:app --host 0.0.0.0 --port ${PORT:-8787}"]
