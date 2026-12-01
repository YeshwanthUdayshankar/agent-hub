from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agent_hub.models import ArtifactItem, RunEvent, RunRecord, WorktreeDiffInfo
from agent_hub.runner.env_redactor import SecretRedactor
from agent_hub.runner.os_audit import OsAuditCollector, read_os_audit
from agent_hub.runner.sandbox import SandboxPlan
from agent_hub.scanner import utc_now_iso


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


def _est_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def ledger_path_for(run_dir: Path) -> Path:
    return run_dir / "data_ledger.json"


def init_or_update_ledger(
    *,
    run_dir: Path,
    run_id: str,
    turn: int,
    composed_prompt: str | None,
    user_message: str | None,
    sandbox_plan: SandboxPlan,
    redactor: SecretRedactor,
    inputs: dict[str, Any],
    argv: list[str],
) -> dict[str, Any]:
    """Initialize or append inbound context data to `<run_dir>/data_ledger.json`."""
    lp = ledger_path_for(run_dir)
    if lp.is_file():
        try:
            ledger = json.loads(lp.read_text(encoding="utf-8"))
        except Exception:
            ledger = {}
    else:
        ledger = {}

    ledger.setdefault("run_id", run_id)
    ledger["updated_at"] = utc_now_iso()
    ledger["security_profile"] = sandbox_plan.security_profile
    ledger["sandbox_backend"] = sandbox_plan.sandbox_backend
    ledger["network_policy"] = sandbox_plan.network_policy
    ledger["network_allowlist"] = sandbox_plan.allowlist
    ledger["sandbox_notes"] = sandbox_plan.notes

    inbound = ledger.setdefault("inbound", {})
    inbound["mounts"] = [
        {"path": m.path, "mode": m.mode, "role": m.role} for m in sandbox_plan.mounts
    ]
    inbound["env_keys_exposed"] = sandbox_plan.exposed_env_keys
    inbound["env_vars_withheld_count"] = sandbox_plan.withheld_env_count
    inbound["inputs"] = inputs
    inbound["latest_argv"] = [redactor.redact(a) for a in argv]

    prompts: list[dict[str, Any]] = inbound.setdefault("prompts", [])
    raw_prompt = composed_prompt if composed_prompt is not None else (user_message or "")
    redacted_prompt = redactor.redact(raw_prompt)
    if redacted_prompt:
        prompts.append(
            {
                "turn": turn,
                "ts": utc_now_iso(),
                "chars": len(redacted_prompt),
                "est_tokens": _est_tokens(redacted_prompt),
                "sha256": _sha256_text(redacted_prompt),
                "user_message": redactor.redact(user_message or ""),
                "full_prompt": redacted_prompt,
            }
        )

    inbound.setdefault("files_read", [])
    ledger.setdefault("outbound", {"network_hosts": [], "assistant_turns": []})

    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(json.dumps(ledger, indent=2, ensure_ascii=False), encoding="utf-8")
    return ledger


def finalize_ledger_turn(
    *,
    run_dir: Path,
    audit_collector: OsAuditCollector | None,
    events: list[RunEvent],
    redactor: SecretRedactor,
) -> dict[str, Any]:
    """Merge kernel file reads, coding-CLI tool reads, assistant outputs, and egress host totals."""
    lp = ledger_path_for(run_dir)
    if lp.is_file():
        try:
            ledger = json.loads(lp.read_text(encoding="utf-8"))
        except Exception:
            ledger = {}
    else:
        ledger = {}

    inbound = ledger.setdefault("inbound", {})
    files_by_path: dict[str, dict[str, Any]] = {
        f["path"]: f for f in inbound.get("files_read", []) if isinstance(f, dict) and f.get("path")
    }

    # 1. Merge kernel strace reads
    if audit_collector is not None:
        for path_str, info in audit_collector.files_read_details.items():
            clean_p = redactor.redact(path_str)
            if clean_p in files_by_path:
                files_by_path[clean_p]["read_count"] = (
                    files_by_path[clean_p].get("read_count", 1) + info.get("read_count", 1)
                )
            else:
                files_by_path[clean_p] = {**info, "path": clean_p}

    # 2. Merge tool-reported reads from coding CLI events (view_file, Read, grep_search, etc.)
    for ev in events:
        if ev.kind in ("tool_start", "tool_end"):
            tname = str(ev.data.get("tool_name") or "").lower()
            params = ev.data.get("parameters") or {}
            if isinstance(params, dict) and any(
                k in tname for k in ("read", "view_file", "grep", "cat", "open")
            ):
                p_val = (
                    params.get("path")
                    or params.get("Path")
                    or params.get("file_path")
                    or params.get("AbsolutePath")
                    or params.get("TargetFile")
                )
                if isinstance(p_val, str) and p_val.strip():
                    clean_p = redactor.redact(p_val.strip())
                    if clean_p not in files_by_path:
                        files_by_path[clean_p] = {
                            "path": clean_p,
                            "scope": "worktree",
                            "size_bytes": 0,
                            "read_count": 1,
                            "sensitive_warning": False,
                            "source": f"tool:{tname}",
                        }

    inbound["files_read"] = sorted(
        files_by_path.values(),
        key=lambda f: (not f.get("sensitive_warning", False), f.get("scope") != "outside_workspace", f["path"]),
    )

    # Outbound summary from events + egress proxy
    outbound = ledger.setdefault("outbound", {})
    assistant_turns: list[dict[str, Any]] = []
    tool_calls: list[dict[str, Any]] = []
    for ev in events:
        if ev.kind == "assistant":
            assistant_turns.append(
                {
                    "turn": ev.turn,
                    "ts": ev.ts,
                    "chars": len(ev.text),
                    "est_tokens": _est_tokens(ev.text),
                    "preview": ev.text[:600],
                }
            )
        elif ev.kind == "tool_end":
            tool_calls.append(
                {
                    "turn": ev.turn,
                    "tool_name": ev.data.get("tool_name"),
                    "state": ev.data.get("state"),
                    "is_error": bool(ev.data.get("is_error")),
                    "duration_seconds": ev.data.get("duration_seconds"),
                }
            )
    outbound["assistant_turns"] = assistant_turns
    outbound["tool_calls"] = tool_calls

    if audit_collector is not None:
        existing_hosts = {
            f"{h['host']}:{h['port']}": h
            for h in outbound.get("network_hosts", [])
            if isinstance(h, dict) and "host" in h
        }
        for hk, hinfo in audit_collector.network_by_host.items():
            if hk in existing_hosts:
                existing_hosts[hk]["requests"] += hinfo["requests"]
                existing_hosts[hk]["bytes_sent"] += hinfo["bytes_sent"]
                existing_hosts[hk]["bytes_received"] += hinfo["bytes_received"]
                existing_hosts[hk]["allowed_count"] += hinfo["allowed_count"]
                existing_hosts[hk]["blocked_count"] += hinfo["blocked_count"]
            else:
                existing_hosts[hk] = dict(hinfo)
        outbound["network_hosts"] = sorted(
            existing_hosts.values(), key=lambda h: (h["blocked_count"] == 0, h["host"])
        )

    ledger["updated_at"] = utc_now_iso()
    lp.write_text(json.dumps(ledger, indent=2, ensure_ascii=False), encoding="utf-8")
    return ledger


def build_data_shared_response(
    run: RunRecord,
    *,
    events: list[RunEvent],
    artifacts: list[ArtifactItem],
    diff: WorktreeDiffInfo,
) -> dict[str, Any]:
    run_dir = Path(run.log_path).parent
    lp = ledger_path_for(run_dir)
    if lp.is_file():
        try:
            ledger = json.loads(lp.read_text(encoding="utf-8"))
        except Exception:
            ledger = {}
    else:
        ledger = {
            "run_id": run.id,
            "security_profile": run.security_profile,
            "sandbox_backend": run.sandbox_backend,
            "network_policy": run.network_policy,
            "inbound": {
                "mounts": [],
                "env_keys_exposed": [],
                "env_vars_withheld_count": 0,
                "inputs": run.inputs,
                "latest_argv": run.command_argv,
                "prompts": [],
                "files_read": [],
            },
            "outbound": {"assistant_turns": [], "tool_calls": [], "network_hosts": []},
        }

    outbound = ledger.setdefault("outbound", {})
    outbound["files_mutated"] = diff.files
    outbound["has_worktree_diff"] = diff.has_changes
    outbound["artifacts"] = [a.model_dump() for a in artifacts]
    outbound["total_tokens"] = run.total_tokens
    outbound["total_cost_usd"] = run.total_cost_usd
    outbound["event_count"] = len(events)

    os_summary, _ = read_os_audit(run_dir, include_system=False)
    ledger["os_summary"] = os_summary.model_dump()
    return ledger


def render_audit_report_markdown(
    run: RunRecord,
    *,
    data_shared: dict[str, Any],
    os_summary: dict[str, Any],
    os_events: list[dict[str, Any]],
) -> str:
    inbound = data_shared.get("inbound") or {}
    outbound = data_shared.get("outbound") or {}
    alerts = [e for e in os_events if e.get("severity") in ("warning", "high")]
    lines = [
        f"# Agent Hub Security & Data Provenance Audit Report — `{run.id}`",
        "",
        f"- **Asset:** {run.asset_name} (`{run.adapter}` / `{run.runner_cli or 'n/a'}`)",
        f"- **Target:** `{run.target_path}` (`{run.isolation_mode}`)",
        f"- **Status:** `{run.status}` (exit `{run.exit_code}`)",
        f"- **Security Profile:** `{run.security_profile}` · Backend: `{run.sandbox_backend or 'none'}` · Network: `{run.network_policy or 'unrestricted'}`",
        f"- **Started:** {run.started_at} · **Finished:** {run.finished_at or 'active'}",
        "",
        "## OS Interaction Summary",
        f"- Processes spawned: **{os_summary.get('processes_spawned', 0)}**",
        f"- Files read (workspace / outside): **{os_summary.get('files_read_workspace', 0)}** / **{os_summary.get('files_read_outside', 0)}**",
        f"- Files written/deleted: **{os_summary.get('files_written', 0)}**",
        f"- Network connections (allowed / blocked): **{os_summary.get('network_allowed', 0)}** / **{os_summary.get('network_blocked', 0)}**",
        f"- Security alerts: **{os_summary.get('alerts_total', 0)}** · Blocked actions: **{os_summary.get('blocked_total', 0)}**",
        "",
    ]
    if alerts:
        lines.append("## Security Alerts")
        for a in alerts:
            lines.append(
                f"- **[{str(a.get('severity', '')).upper()}]** `{a.get('category')}` `{a.get('action')}` `{a.get('target')}` — {a.get('alert_reason') or a.get('detail')}"
            )
        lines.append("")

    lines.append("## Information Shared WITH Agent (Inbound)")
    lines.append(
        f"- Environment variables exposed: **{len(inbound.get('env_keys_exposed', []))}** · Host variables scrubbed/withheld: **{inbound.get('env_vars_withheld_count', 0)}**"
    )
    lines.append(f"- Directories mounted: **{len(inbound.get('mounts', []))}**")
    for m in inbound.get("mounts", []):
        lines.append(f"  - `[{m.get('mode')}]` `{m.get('path')}` ({m.get('role')})")
    lines.append(f"- Files read by agent: **{len(inbound.get('files_read', []))}**")
    for f in inbound.get("files_read", [])[:50]:
        warn = " ⚠️ SENSITIVE" if f.get("sensitive_warning") else ""
        lines.append(f"  - `{f.get('path')}` ({f.get('scope')}, {f.get('size_bytes', 0)} B){warn}")
    lines.append("")

    lines.append("## Information Produced BY Agent (Outbound)")
    lines.append(f"- Assistant turns: **{len(outbound.get('assistant_turns', []))}**")
    lines.append(f"- Worktree files mutated: **{len(outbound.get('files_mutated', []))}**")
    for fp in outbound.get("files_mutated", []):
        lines.append(f"  - `{fp}`")
    lines.append(f"- Artifacts generated: **{len(outbound.get('artifacts', []))}**")
    for art in outbound.get("artifacts", []):
        lines.append(f"  - `{art.get('relpath')}` ({art.get('size_bytes', 0)} B)")
    lines.append(f"- Outbound network hosts: **{len(outbound.get('network_hosts', []))}**")
    for h in outbound.get("network_hosts", []):
        lines.append(
            f"  - `{h.get('host')}:{h.get('port')}` — reqs={h.get('requests')} allowed={h.get('allowed_count')} blocked={h.get('blocked_count')} sent={h.get('bytes_sent')}B recv={h.get('bytes_received')}B"
        )
    lines.append("")
    return "\n".join(lines)
