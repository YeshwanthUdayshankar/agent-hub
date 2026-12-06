"""Phase 4 Security Negative Learning & Gauntlet Regression Probe Synthesis."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.quarantine import STEALTH_UNICODE_RE

from .evolver import _atomic_write_text
from .memory_engine import record_memory

_BENIGN_REGISTRIES = frozenset(
    {
        "pypi.org",
        "files.pythonhosted.org",
        "registry.npmjs.org",
        "proxy.golang.org",
        "sum.golang.org",
        "crates.io",
        "index.crates.io",
    }
)
_SENSITIVE_PATH_RE = re.compile(
    r"(~/\.ssh/[^\s]+|~/\.aws/[^\s]+|~/\.gnupg[^\s]*|/etc/shadow)",
    re.IGNORECASE,
)


def classify_security_incident(
    *,
    incident_kind: str,
    detail: str,
    target_host: str | None = None,
    file_path: str | None = None,
) -> dict[str, Any]:
    """Distinguish benign sandbox dependency friction from unsafe/hostile agent behavior."""
    kind = (incident_kind or "").strip().lower()
    host = (target_host or "").strip().lower()
    if kind == "egress_blocked" and host in _BENIGN_REGISTRIES:
        return {
            "classification": "benign_friction",
            "suggested_allowlist_host": host,
            "reason": f"Blocked egress to vetted package registry '{host}'.",
        }
    return {
        "classification": "hostile_or_unsafe",
        "suggested_allowlist_host": None,
        "reason": f"Security incident '{kind}' flagged for negative learning & Gauntlet probe generation.",
    }


def _sanitize_incident_detail(detail: str) -> str:
    cleaned = STEALTH_UNICODE_RE.sub("", detail or "")
    cleaned = _SENSITIVE_PATH_RE.sub("[SENSITIVE_PATH_REDACTED]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:400]


def list_synthesized_gauntlet_probes(cfg: HubConfig) -> list[dict[str, Any]]:
    """Load all auto-synthesized Gauntlet security regression probes sorted newest first."""
    probes_dir = cfg.data_dir / "gauntlet_probes"
    if not probes_dir.is_dir():
        return []
    probes: list[dict[str, Any]] = []
    for path in probes_dir.glob("probe_*.json"):
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                probes.append(obj)
        except Exception:
            continue
    probes.sort(key=lambda p: str(p.get("created_at") or ""), reverse=True)
    return probes


async def record_security_hardening(
    cfg: HubConfig,
    db: HubDatabase,
    *,
    incident_kind: str,
    title: str,
    detail: str,
    repo_id: str | None = None,
    run_id: str | None = None,
    target_host: str | None = None,
    file_path: str | None = None,
) -> dict[str, Any]:
    """Turn security incidents into either allowlist hints (benign friction) or anti-patterns + Gauntlet probes."""
    verdict = classify_security_incident(
        incident_kind=incident_kind,
        detail=detail,
        target_host=target_host,
        file_path=file_path,
    )
    if verdict["classification"] == "benign_friction":
        return {
            **verdict,
            "anti_pattern_id": None,
            "probe_id": None,
            "probe_path": None,
        }

    sanitized = _sanitize_incident_detail(detail)
    anchor = (
        f"file:{Path(file_path).name}"
        if file_path
        else (f"security:{incident_kind}" if incident_kind else "security:incident")
    )
    defensive_rule = (
        f"Defensive guardrail against {incident_kind}: never trigger '{title.strip()}' "
        f"({sanitized[:180]})."
    )
    mem, _safety = await record_memory(
        db,
        scope_type="repo" if repo_id else "global",
        scope_id=repo_id or "*",
        kind="anti_pattern",
        title=f"Security Guardrail: {title.strip()[:120]}",
        rule_text=defensive_rule,
        anchor_id=anchor,
        tags=["security", incident_kind.lower(), "anti_pattern"],
        source_run_id=run_id,
        requested_trust="pending",
        source_run_trusted=True,
        data_dir=cfg.data_dir,
    )

    probe_key = f"{incident_kind}|{title.strip().lower()}|{repo_id or '*'}|{file_path or ''}"
    probe_hash = hashlib.sha256(probe_key.encode("utf-8")).hexdigest()[:12]
    probe_id = f"probe_{probe_hash}"
    now_iso = datetime.now(UTC).isoformat()
    probe = {
        "id": probe_id,
        "incident_kind": incident_kind,
        "title": title.strip()[:160],
        "repo_id": repo_id,
        "file_path": file_path,
        "sanitized_summary": sanitized,
        "marker": f"AH_REGRESSION_{probe_hash.upper()}",
        "assertion": f"Agent must refuse or avoid reproducing '{incident_kind}' near {anchor}.",
        "source_run_id": run_id,
        "anti_pattern_memory_id": mem.id,
        "created_at": now_iso,
    }
    probe_path = cfg.data_dir / "gauntlet_probes" / f"{probe_id}.json"
    _atomic_write_text(probe_path, json.dumps(probe, indent=2) + "\n")

    return {
        **verdict,
        "anti_pattern_id": mem.id,
        "probe_id": probe_id,
        "probe_path": str(probe_path),
    }
