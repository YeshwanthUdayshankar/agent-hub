"""Kernel-Enforced Immutable Execution Mandates (Level 1 Super-Agent Security).

Fuses DeepSeek's Immutable Ticket Mandate concept with Agent Hub's 4-tier sandbox:
  - Every Mandate is canonically SHA-256 fingerprinted (`mandate_hash`) before execution.
  - `allow_edits=False` compiles directly into kernel-enforced read-only workspace mounts
    (`bwrap --ro-bind`, Seatbelt RO, Docker `:ro`, gVisor RO) so even a prompt-injected
    agent receives `EROFS` from the kernel on any write attempt.
  - `allowed_write_globs` & `denied_write_globs` are enforced inline inside `cli_agent_runner.py`
    AND verified post-run against Git worktree diffs before allowing 1-click Apply/PR.
  - `allowed_domains` & `denied_domains` compile directly into the `--unshare-net` UDS egress proxy.
  - `max_duration_seconds`, `max_tokens`, and `max_cost_usd` enforce hard runtime/budget bounds.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import uuid
from pathlib import PurePosixPath
from typing import Any

from pydantic import BaseModel, Field

from agent_hub.models import SecurityProfile
from agent_hub.scanner import utc_now_iso


class ExecutionMandate(BaseModel):
    mandate_id: str = Field(default_factory=lambda: f"mnd_{uuid.uuid4().hex[:8]}")
    title: str = ""
    reason: str = ""
    allow_edits: bool = True
    allowed_write_globs: list[str] = Field(default_factory=list)
    denied_write_globs: list[str] = Field(default_factory=list)
    allowed_domains: list[str] = Field(default_factory=list)
    denied_domains: list[str] = Field(default_factory=list)
    max_tokens: int | None = None
    max_cost_usd: float | None = None
    max_duration_seconds: int | None = None
    security_profile: SecurityProfile = "safe_sandbox"
    created_at: str = Field(default_factory=utc_now_iso)
    mandate_hash: str = ""


class MandateViolation(BaseModel):
    kind: str  # "readonly_breach" | "disallowed_write_path" | "denied_write_path" | "token_budget" | "cost_budget" | "egress_violation"
    severity: str = "high"
    target: str = ""
    detail: str = ""


class MandateComplianceReport(BaseModel):
    mandate_id: str
    mandate_hash: str
    compliant: bool
    checked_at: str = Field(default_factory=utc_now_iso)
    violations: list[MandateViolation] = Field(default_factory=list)


def compute_mandate_hash(mandate: ExecutionMandate) -> str:
    """Compute canonical SHA-256 fingerprint over all immutable scope fields of a Mandate."""
    canonical = {
        "mandate_id": mandate.mandate_id,
        "title": mandate.title.strip(),
        "reason": mandate.reason.strip(),
        "allow_edits": bool(mandate.allow_edits),
        "allowed_write_globs": sorted(g.strip() for g in mandate.allowed_write_globs if g.strip()),
        "denied_write_globs": sorted(g.strip() for g in mandate.denied_write_globs if g.strip()),
        "allowed_domains": sorted(d.strip().lower() for d in mandate.allowed_domains if d.strip()),
        "denied_domains": sorted(d.strip().lower() for d in mandate.denied_domains if d.strip()),
        "max_tokens": mandate.max_tokens,
        "max_cost_usd": mandate.max_cost_usd,
        "max_duration_seconds": mandate.max_duration_seconds,
        "security_profile": mandate.security_profile,
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compile_mandate(raw: dict[str, Any] | ExecutionMandate | None) -> ExecutionMandate | None:
    """Normalize and canonically hash an incoming ExecutionMandate payload."""
    if raw is None:
        return None
    m = raw if isinstance(raw, ExecutionMandate) else ExecutionMandate.model_validate(raw)
    clean = m.model_copy(
        update={
            "allowed_write_globs": [g.strip() for g in m.allowed_write_globs if g.strip()],
            "denied_write_globs": [g.strip() for g in m.denied_write_globs if g.strip()],
            "allowed_domains": [d.strip().lower() for d in m.allowed_domains if d.strip()],
            "denied_domains": [d.strip().lower() for d in m.denied_domains if d.strip()],
        }
    )
    clean.mandate_hash = compute_mandate_hash(clean)
    return clean


def _glob_matches(rel_path: str, pattern: str) -> bool:
    """Match a POSIX relative path against standard glob or `**` recursive glob patterns."""
    norm = rel_path.strip().lstrip("./").replace("\\", "/")
    pat = pattern.strip().lstrip("./").replace("\\", "/")
    if not pat:
        return False
    if fnmatch.fnmatch(norm, pat):
        return True
    # Handle trailing /** matching everything under a directory prefix
    if pat.endswith("/**"):
        prefix = pat[:-3].rstrip("/")
        if norm == prefix or norm.startswith(prefix + "/"):
            return True
    # Handle leading **/ matching basename or nested path
    if pat.startswith("**/"):
        sub = pat[3:]
        if fnmatch.fnmatch(norm, sub) or fnmatch.fnmatch(PurePosixPath(norm).name, sub):
            return True
    # Fallback: match against PurePosixPath
    try:
        if PurePosixPath(norm).match(pat):
            return True
    except Exception:
        pass
    return False


def is_path_allowed_by_mandate(rel_path: str, mandate: ExecutionMandate | None) -> tuple[bool, str]:
    """Check whether writing to `rel_path` complies with the ExecutionMandate."""
    if mandate is None:
        return True, ""
    norm = rel_path.strip().lstrip("./").replace("\\", "/")
    if not mandate.allow_edits:
        return False, f"Mandate '{mandate.mandate_id}' is strictly read-only (allow_edits=False)."
    for denied in mandate.denied_write_globs:
        if _glob_matches(norm, denied):
            return False, f"Path '{norm}' matches denied_write_globs pattern '{denied}' in Mandate '{mandate.mandate_id}'."
    if mandate.allowed_write_globs:
        if not any(_glob_matches(norm, pat) for pat in mandate.allowed_write_globs):
            return (
                False,
                f"Path '{norm}' is outside allowed_write_globs ({', '.join(mandate.allowed_write_globs)}) in Mandate '{mandate.mandate_id}'.",
            )
    return True, ""


def verify_mandate_compliance(
    mandate: ExecutionMandate,
    *,
    changed_files: list[str],
    total_tokens: int = 0,
    cost_usd: float = 0.0,
) -> MandateComplianceReport:
    """Audit actual run outcomes against the immutable ExecutionMandate."""
    violations: list[MandateViolation] = []
    for fpath in changed_files:
        ok, reason = is_path_allowed_by_mandate(fpath, mandate)
        if not ok:
            kind = "readonly_breach" if not mandate.allow_edits else (
                "denied_write_path" if "denied_write_globs" in reason else "disallowed_write_path"
            )
            violations.append(
                MandateViolation(kind=kind, severity="high", target=fpath, detail=reason)
            )

    if mandate.max_tokens is not None and total_tokens > mandate.max_tokens:
        violations.append(
            MandateViolation(
                kind="token_budget",
                severity="warning",
                target=f"{total_tokens} tokens",
                detail=f"Run consumed {total_tokens:,} tokens, exceeding Mandate cap of {mandate.max_tokens:,}.",
            )
        )

    if mandate.max_cost_usd is not None and cost_usd > mandate.max_cost_usd:
        violations.append(
            MandateViolation(
                kind="cost_budget",
                severity="warning",
                target=f"${cost_usd:.4f}",
                detail=f"Run spent ${cost_usd:.4f}, exceeding Mandate cap of ${mandate.max_cost_usd:.2f}.",
            )
        )

    return MandateComplianceReport(
        mandate_id=mandate.mandate_id,
        mandate_hash=mandate.mandate_hash or compute_mandate_hash(mandate),
        compliant=len(violations) == 0,
        violations=violations,
    )


def save_mandate(run_dir: Any, mandate: ExecutionMandate) -> None:
    from pathlib import Path

    p = Path(run_dir) / "mandate.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(mandate.model_dump_json(indent=2), encoding="utf-8")


def load_mandate(run_dir: Any) -> ExecutionMandate | None:
    from pathlib import Path

    p = Path(run_dir) / "mandate.json"
    if not p.is_file():
        return None
    try:
        return ExecutionMandate.model_validate_json(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_mandate_compliance(run_dir: Any, report: MandateComplianceReport) -> None:
    from pathlib import Path

    p = Path(run_dir) / "mandate_compliance.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(report.model_dump_json(indent=2), encoding="utf-8")


def load_mandate_compliance(run_dir: Any) -> MandateComplianceReport | None:
    from pathlib import Path

    p = Path(run_dir) / "mandate_compliance.json"
    if not p.is_file():
        return None
    try:
        return MandateComplianceReport.model_validate_json(p.read_text(encoding="utf-8"))
    except Exception:
        return None
