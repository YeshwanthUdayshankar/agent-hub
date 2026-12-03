"""SSRF-hardened Security Notification Dispatcher (Slack, Discord, and Generic JSON Webhooks).

Stores configuration in `<config_dir>/notifications.yaml` (mode 0600; never persisted in SQLite,
and webhook URLs are always masked when returned over the API).
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import socket
import urllib.request
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel

from agent_hub.config import HubConfig
from agent_hub.scanner import utc_now_iso

NotificationFormat = Literal["slack", "discord", "generic"]
NotificationEventType = Literal["canary_kill", "critical_sarif", "goal_approval", "test"]


class NotificationConfig(BaseModel):
    enabled: bool = False
    webhook_url: str = ""
    format: NotificationFormat = "slack"
    notify_on_canary_kill: bool = True
    notify_on_critical_sarif: bool = True
    notify_on_goal_approval: bool = True
    allow_local_webhook: bool = False  # Strictly False by default (SSRF guard); True only for local tests


def notifications_config_path(cfg: HubConfig) -> Path:
    return (cfg.config_dir / "notifications.yaml").resolve()


def mask_webhook_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if not parsed.scheme or not parsed.netloc:
        return "***"
    tail = parsed.path[-6:] if len(parsed.path) > 8 else ""
    return f"{parsed.scheme}://{parsed.netloc}/***{tail}"


def load_notification_config(cfg: HubConfig) -> NotificationConfig:
    path = notifications_config_path(cfg)
    if not path.is_file():
        return NotificationConfig()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if isinstance(raw, dict):
            return NotificationConfig.model_validate(raw)
    except Exception:
        pass
    return NotificationConfig()


def save_notification_config(cfg: HubConfig, ncfg: NotificationConfig) -> Path:
    path = notifications_config_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(ncfg.model_dump(mode="json"), sort_keys=False),
        encoding="utf-8",
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def _validate_webhook_url(url: str, *, allow_local: bool = False) -> str:
    clean = (url or "").strip()
    if not clean:
        raise ValueError("Webhook URL is empty")
    parsed = urlparse(clean)
    if parsed.scheme not in ("https", "http"):
        raise ValueError("Webhook URL must use https:// (or http:// for local testing)")
    if parsed.scheme == "http" and not allow_local:
        raise ValueError("Webhook URL must use https:// (enable allow_local_webhook for local http endpoints)")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Webhook URL missing hostname")

    if not allow_local:
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError(f"Unable to resolve webhook host '{host}': {exc}") from exc
        for info in infos:
            ip = ipaddress.ip_address(str(info[4][0]).strip("[]"))
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                raise ValueError(f"SSRF guard blocked webhook target resolving to private/loopback IP {ip}")
    return clean


def format_notification_payload(
    fmt: NotificationFormat,
    *,
    event_type: NotificationEventType,
    title: str,
    summary: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    meta = details or {}
    badge = {
        "canary_kill": "CRITICAL SECURITY KILL-SWITCH",
        "critical_sarif": "HIGH/CRITICAL SARIF FINDING",
        "goal_approval": "GOAL APPROVAL REQUIRED",
        "test": "TEST ALERT",
    }.get(event_type, event_type.upper())

    if fmt == "slack":
        lines = [f"*[{badge}] {title}*", summary]
        for k, v in list(meta.items())[:8]:
            lines.append(f"• *{k}*: `{v}`")
        return {"text": "\n".join(lines)}

    if fmt == "discord":
        fields = [{"name": str(k), "value": f"`{v}`", "inline": True} for k, v in list(meta.items())[:8]]
        color = 0xEF4444 if event_type == "canary_kill" else 0xF59E0B if event_type == "critical_sarif" else 0x38BDF8
        return {
            "content": f"**[{badge}]** {title}",
            "embeds": [{"title": title, "description": summary, "color": color, "fields": fields}],
        }

    return {
        "source": "agent-hub",
        "event_type": event_type,
        "badge": badge,
        "title": title,
        "summary": summary,
        "details": meta,
        "timestamp": utc_now_iso(),
    }


def _post_json_sync(url: str, payload: dict[str, Any], timeout: float = 6.0) -> tuple[int, str]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "agent-hub-notifier/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status), resp.read(256).decode("utf-8", errors="replace")


async def send_security_notification(
    cfg: HubConfig,
    *,
    event_type: NotificationEventType,
    title: str,
    summary: str,
    details: dict[str, Any] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Dispatch a security alert if enabled for `event_type`. Never raises on delivery failure unless `force=True`."""
    ncfg = load_notification_config(cfg)
    if not force:
        if not ncfg.enabled or not ncfg.webhook_url.strip():
            return {"sent": False, "reason": "disabled"}
        if event_type == "canary_kill" and not ncfg.notify_on_canary_kill:
            return {"sent": False, "reason": "event_disabled"}
        if event_type == "critical_sarif" and not ncfg.notify_on_critical_sarif:
            return {"sent": False, "reason": "event_disabled"}
        if event_type == "goal_approval" and not ncfg.notify_on_goal_approval:
            return {"sent": False, "reason": "event_disabled"}

    try:
        valid_url = _validate_webhook_url(ncfg.webhook_url, allow_local=ncfg.allow_local_webhook)
        payload = format_notification_payload(
            ncfg.format, event_type=event_type, title=title, summary=summary, details=details
        )
        status, resp_tail = await asyncio.to_thread(_post_json_sync, valid_url, payload)
        return {"sent": True, "status_code": status, "response": resp_tail}
    except Exception as exc:
        if force:
            raise
        return {"sent": False, "error": str(exc)}
