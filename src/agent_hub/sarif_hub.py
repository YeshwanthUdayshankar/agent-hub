"""Unified SARIF 2.1.0 & Security Findings Hub (ingestion, deduplication, triage, remediation)."""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from agent_hub.db import HubDatabase
from agent_hub.models import RunRecord
from agent_hub.scanner import utc_now_iso


def _normalize_sarif_severity(result: dict[str, Any], rule_meta: dict[str, Any] | None = None) -> str:
    props = result.get("properties") if isinstance(result.get("properties"), dict) else {}
    explicit = str(props.get("severity") or "").strip().lower()
    if explicit in ("critical", "high", "medium", "low", "info"):
        return explicit

    sec_sev = props.get("security-severity")
    if sec_sev is None and isinstance(rule_meta, dict):
        r_props = rule_meta.get("properties")
        if isinstance(r_props, dict):
            sec_sev = r_props.get("security-severity")
    if sec_sev is not None:
        try:
            score = float(sec_sev)
            if score >= 9.0:
                return "critical"
            if score >= 7.0:
                return "high"
            if score >= 4.0:
                return "medium"
            if score > 0.0:
                return "low"
        except (TypeError, ValueError):
            pass

    level = str(result.get("level") or "warning").lower()
    if level == "error":
        return "high"
    if level == "warning":
        return "medium"
    if level == "note":
        return "low"
    return "info"


def compute_finding_fingerprint(
    *, repo_name: str, rule_id: str, file_path: str, start_line: int | None
) -> str:
    raw = f"{repo_name.strip().lower()}|{rule_id.strip().lower()}|{file_path.strip()}|{start_line or 0}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def parse_sarif_2_1(
    sarif: dict[str, Any],
    *,
    repo_name: str = "Workspace",
    source_run_id: str | None = None,
) -> list[dict[str, Any]]:
    """Parse a SARIF 2.1.0 JSON document into normalized deduplicatable findings."""
    now = utc_now_iso()
    out: list[dict[str, Any]] = []
    runs = sarif.get("runs")
    if not isinstance(runs, list):
        return out

    for run_obj in runs:
        if not isinstance(run_obj, dict):
            continue
        driver = (run_obj.get("tool") or {}).get("driver") or {}
        tool_name = str(driver.get("name") or "SARIF Scanner")
        rules_map: dict[str, dict[str, Any]] = {}
        for r in driver.get("rules") or []:
            if isinstance(r, dict) and r.get("id"):
                rules_map[str(r["id"])] = r

        for res in run_obj.get("results") or []:
            if not isinstance(res, dict):
                continue
            rule_id = str(res.get("ruleId") or "UNKNOWN-RULE")
            sev = _normalize_sarif_severity(res, rules_map.get(rule_id))
            msg_obj = res.get("message")
            message = (
                str(msg_obj.get("text") or msg_obj.get("markdown") or rule_id)
                if isinstance(msg_obj, dict)
                else str(msg_obj or rule_id)
            )
            file_path = ""
            start_line: int | None = None
            snippet = str((res.get("properties") or {}).get("snippet") or "")
            locs = res.get("locations")
            if isinstance(locs, list) and locs:
                phys = (locs[0] or {}).get("physicalLocation") or {}
                art_loc = phys.get("artifactLocation") or {}
                file_path = str(art_loc.get("uri") or "")
                reg = phys.get("region") or {}
                if reg.get("startLine") is not None:
                    try:
                        start_line = int(reg["startLine"])
                    except (TypeError, ValueError):
                        start_line = None
                if not snippet and isinstance(reg.get("snippet"), dict):
                    snippet = str(reg["snippet"].get("text") or "")

            fp = compute_finding_fingerprint(
                repo_name=repo_name, rule_id=rule_id, file_path=file_path, start_line=start_line
            )
            out.append(
                {
                    "id": f"fnd_{uuid.uuid4().hex[:8]}",
                    "fingerprint": fp,
                    "repo_name": repo_name,
                    "tool_name": tool_name,
                    "rule_id": rule_id,
                    "severity": sev,
                    "status": "open",
                    "file_path": file_path,
                    "start_line": start_line,
                    "message": message[:800],
                    "snippet": snippet[:400],
                    "source_run_id": source_run_id,
                    "suppression_reason": "",
                    "first_seen_at": now,
                    "last_seen_at": now,
                }
            )
    return out


def parse_repo_linter_json(
    data: dict[str, Any],
    *,
    repo_name: str = "Workspace",
    source_run_id: str | None = None,
) -> list[dict[str, Any]]:
    """Convert `lint-report.json` findings into unified hub findings."""
    items = data.get("findings")
    if not isinstance(items, list):
        return []
    now = utc_now_iso()
    sev_map = {"error": "high", "warning": "medium", "info": "low"}
    out: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        rule_id = str(it.get("code") or it.get("rule") or "LINT")
        file_path = str(it.get("file") or it.get("path") or "")
        line_no = int(it["line"]) if str(it.get("line") or "").isdigit() else None
        sev = sev_map.get(str(it.get("severity") or "warning").lower(), "medium")
        msg = str(it.get("message") or rule_id)
        fp = compute_finding_fingerprint(
            repo_name=repo_name, rule_id=rule_id, file_path=file_path, start_line=line_no
        )
        out.append(
            {
                "id": f"fnd_{uuid.uuid4().hex[:8]}",
                "fingerprint": fp,
                "repo_name": repo_name,
                "tool_name": "Repo Linter",
                "rule_id": rule_id,
                "severity": sev,
                "status": "open",
                "file_path": file_path,
                "start_line": line_no,
                "message": msg[:800],
                "snippet": "",
                "source_run_id": source_run_id,
                "suppression_reason": "",
                "first_seen_at": now,
                "last_seen_at": now,
            }
        )
    return out


async def ingest_sarif_payload(
    db: HubDatabase,
    sarif: dict[str, Any],
    *,
    repo_name: str = "Workspace",
    source_run_id: str | None = None,
) -> dict[str, Any]:
    parsed = parse_sarif_2_1(sarif, repo_name=repo_name, source_run_id=source_run_id)
    ingested: list[dict[str, Any]] = []
    for f in parsed:
        saved = await db.upsert_security_finding(f)
        ingested.append(saved)
    return {"ingested_count": len(ingested), "findings": ingested}


async def sync_findings_from_runs(db: HubDatabase, runs: list[RunRecord]) -> dict[str, int]:
    """Scan artifact directories of recent runs for SARIF 2.1.0 & lint-report.json outputs."""
    files_scanned = 0
    findings_upserted = 0
    for r in runs:
        art_dir = Path(r.artifact_dir)
        if not art_dir.is_dir():
            continue
        repo_name = Path(r.target_path).name or "Workspace"
        for p in sorted(art_dir.rglob("*")):
            if not p.is_file():
                continue
            lname = p.name.lower()
            if not (lname.endswith(".sarif") or lname.endswith(".sarif.json") or lname == "lint-report.json"):
                continue
            try:
                raw = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(raw, dict):
                continue
            files_scanned += 1
            parsed = (
                parse_repo_linter_json(raw, repo_name=repo_name, source_run_id=r.id)
                if lname == "lint-report.json"
                else parse_sarif_2_1(raw, repo_name=repo_name, source_run_id=r.id)
            )
            for f in parsed:
                await db.upsert_security_finding(f)
                findings_upserted += 1
    return {"artifact_files_scanned": files_scanned, "findings_upserted": findings_upserted}


def summarize_findings(findings: list[dict[str, Any]]) -> dict[str, Any]:
    by_sev = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
    by_status = {"open": 0, "suppressed": 0, "fixed": 0}
    by_tool: dict[str, int] = {}
    for f in findings:
        st = str(f.get("status") or "open")
        sev = str(f.get("severity") or "medium")
        tool = str(f.get("tool_name") or "Unknown")
        if st in by_status:
            by_status[st] += 1
        if st == "open" and sev in by_sev:
            by_sev[sev] += 1
        by_tool[tool] = by_tool.get(tool, 0) + 1
    return {
        "total": len(findings),
        "open_by_severity": by_sev,
        "by_status": by_status,
        "by_tool": by_tool,
    }
