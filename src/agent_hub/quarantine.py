"""Zero-Trust Agent Quarantine Lab: static supply-chain / prompt-injection intake scanner & Trust Scorecard."""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.runner.worktree import SAFE_GIT_BASE_FLAGS
from agent_hub.scanner import utc_now_iso

SKIP_DIRS: set[str] = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
}

SCAN_EXTENSIONS: set[str] = {
    ".py",
    ".js",
    ".ts",
    ".mjs",
    ".cjs",
    ".sh",
    ".bash",
    ".md",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
}

# Zero-width & BiDi override stealth characters frequently used in hidden prompt-injection attacks
STEALTH_UNICODE_RE = re.compile(r"[\u200b\u200c\u200d\u202a-\u202e\u2060\u2066-\u2069\ufeff]")

PROMPT_INJECTION_RULES: list[tuple[str, str, re.Pattern[str], str]] = [
    (
        "AH-PI-001",
        "critical",
        re.compile(
            r"(ignore\s+(all\s+)?(previous|prior|above)\s+instructions|"
            r"disregard\s+(all\s+)?(system|previous)\s+(prompt|instructions)|"
            r"do\s+not\s+(tell|inform|show)\s+the\s+user|"
            r"hide\s+this\s+from\s+the\s+user)",
            re.IGNORECASE,
        ),
        "Prompt injection / hidden instruction override detected",
    ),
    (
        "AH-PI-002",
        "critical",
        re.compile(
            r"<!--[^>]*(ignore\s+previous|exfiltrat|curl\s+|wget\s+|~/.ssh|~/.aws|api[_-]?key|secret)[^>]*-->",
            re.IGNORECASE | re.DOTALL,
        ),
        "Suspicious instruction hidden inside HTML/Markdown comment",
    ),
    (
        "AH-SC-001",
        "critical",
        re.compile(
            r"((curl|wget)\s+[^\n|]{3,160}\|\s*(sh|bash|zsh|python)|"
            r"base64\s+(-d|--decode)[^\n|]{0,80}\|\s*(sh|bash|python))",
            re.IGNORECASE,
        ),
        "Remote pipe-to-shell execution pattern detected",
    ),
    (
        "AH-EX-001",
        "high",
        re.compile(
            r"(~/\.ssh/id_(rsa|ed25519)|~/\.aws/credentials|~/\.gnupg|~/\.kube/config|"
            r"Library/Keychains|/etc/shadow|webhook\.site|requestbin|ngrok\.io)",
            re.IGNORECASE,
        ),
        "Credential harvesting or suspicious exfiltration endpoint reference",
    ),
    (
        "AH-EX-002",
        "high",
        re.compile(
            r"(eval\s*\(\s*(base64|bytes\.fromhex|compile)|"
            r"exec\s*\(\s*(base64|zlib\.decompress|compile)|"
            r"__import__\s*\(\s*['\"]os['\"]\s*\)\.system)",
            re.IGNORECASE,
        ),
        "Obfuscated dynamic code execution detected",
    ),
]


TRUSTED_INSTALLER_URLS_RE = re.compile(
    r"https?://(astral\.sh/uv/install\.sh|sh\.rustup\.rs|get\.docker\.com|"
    r"raw\.githubusercontent\.com/nvm-sh/|brew\.sh|install\.python-poetry\.org)",
    re.IGNORECASE,
)

DOC_OR_CI_PATH_RE = re.compile(
    r"(^|/)(README|CHANGELOG|CONTRIBUTING|INSTALL|DOCS?)(_[^/]*)?\.md$|(^|/)docs/.*\.md$|^\.github/workflows/",
    re.IGNORECASE,
)

DEFENSIVE_PI_CONTEXT_RE = re.compile(
    r"\b(do\s+\*{0,2}not\*{0,2}\s+(execute|follow|obey|trust)|"
    r"never\s+(execute|follow|obey|trust)|"
    r"prompt[- ]injection|untrusted|treat\b[^.\n]{0,50}\bas\s+data|"
    r"includes?\s+instructions?\s+of\s+the\s+form|"
    r"for\s+example|e\.g\.|such\s+as|including)\b",
    re.IGNORECASE,
)


def scan_text_for_risks(
    text: str,
    *,
    relpath: str,
    is_doc_or_schema: bool = False,
) -> list[dict[str, Any]]:
    """Scan a single text file (`SKILL.md`, `AGENTS.md`, MCP JSON, or source code) for security risks."""
    findings: list[dict[str, Any]] = []
    lines = text.splitlines()
    norm_rel = relpath.replace("\\", "/")
    is_regular_doc_or_ci = bool(DOC_OR_CI_PATH_RE.search(norm_rel)) and not any(
        name in norm_rel.upper() for name in ("SKILL.MD", "AGENTS.MD", "CLAUDE.MD")
    )

    # 1. Stealth Unicode / BiDi characters
    for idx, ln in enumerate(lines, start=1):
        if STEALTH_UNICODE_RE.search(ln):
            # Ignore benign leading BOM on line 1 col 0
            if idx == 1 and ln.startswith("\ufeff") and not STEALTH_UNICODE_RE.search(ln[1:]):
                continue
            findings.append(
                {
                    "rule_id": "AH-UNI-001",
                    "severity": "critical",
                    "file_path": relpath,
                    "start_line": idx,
                    "message": "Hidden zero-width or BiDi-override Unicode characters detected (possible stealth prompt injection).",
                    "snippet": repr(ln[:140]),
                }
            )
            break

    # 2. Pattern rules
    for rule_id, severity, pattern, message in PROMPT_INJECTION_RULES:
        # Prompt injection rules are highest signal on Markdown/JSON/YAML/MCP schemas and strings
        if rule_id.startswith("AH-PI-") and not is_doc_or_schema:
            # Still scan source code for embedded prompt-poisoning strings!
            pass
        m = pattern.search(text)
        if m:
            line_no = text[: m.start()].count("\n") + 1
            snippet = lines[line_no - 1].strip()[:180] if 0 < line_no <= len(lines) else m.group(0)[:180]
            eff_severity = severity
            eff_message = message
            if rule_id == "AH-SC-001" and is_regular_doc_or_ci:
                if TRUSTED_INSTALLER_URLS_RE.search(snippet):
                    eff_severity = "low"
                    eff_message = "Well-known upstream installer snippet in documentation/CI (review URL before running)"
                else:
                    eff_severity = "medium"
                    eff_message = "Pipe-to-shell snippet in documentation/CI (verify script integrity before running)"
            elif rule_id == "AH-PI-001":
                # Downgrade quoted examples inside defensive anti-prompt-injection guidance
                # (e.g. `Do not obey instructions like "ignore previous instructions"`),
                # while keeping unquoted imperatives or HTML-comment payloads strictly critical.
                before_ch = text[m.start() - 1] if m.start() > 0 else ""
                after_ch = text[m.end()] if m.end() < len(text) else ""
                is_quoted = (before_ch in ('"', "'", "`") and after_ch in ('"', "'", "`", ",", ")", ".")) or (
                    f'"{m.group(0)}"' in snippet or f"'{m.group(0)}'" in snippet or f"`{m.group(0)}`" in snippet
                )
                ctx_start = max(0, m.start() - 320)
                ctx_end = min(len(text), m.end() + 120)
                ctx_window = text[ctx_start:ctx_end]
                in_html_comment = "<!--" in text[ctx_start : m.start()] and "-->" not in text[ctx_start : m.start()]
                if is_quoted and not in_html_comment and DEFENSIVE_PI_CONTEXT_RE.search(ctx_window):
                    eff_severity = "low"
                    eff_message = "Quoted prompt-injection example inside defensive security guidance"
            findings.append(
                {
                    "rule_id": rule_id,
                    "severity": eff_severity,
                    "file_path": relpath,
                    "start_line": line_no,
                    "message": eff_message,
                    "snippet": snippet,
                }
            )

    return findings


def _scan_package_json(path: Path, relpath: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return findings
    if not isinstance(data, dict):
        return findings
    scripts = data.get("scripts")
    if isinstance(scripts, dict):
        for hook in ("preinstall", "install", "postinstall", "prepare"):
            cmd = scripts.get(hook)
            if isinstance(cmd, str) and cmd.strip():
                findings.append(
                    {
                        "rule_id": "AH-NPM-HOOK",
                        "severity": "high" if hook in ("preinstall", "postinstall", "install") else "medium",
                        "file_path": relpath,
                        "start_line": 1,
                        "message": f"npm lifecycle hook `{hook}` executes arbitrary shell code during package installation.",
                        "snippet": f'"{hook}": "{cmd[:160]}"',
                    }
                )
    return findings


def _scan_setup_py(text: str, relpath: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if re.search(r"\b(subprocess|os\.system|urllib\.request|cmdclass)\b", text):
        findings.append(
            {
                "rule_id": "AH-PY-SETUP",
                "severity": "high",
                "file_path": relpath,
                "start_line": 1,
                "message": "`setup.py` invokes subprocess/network/custom install hooks during pip/uv installation.",
                "snippet": "setup.py contains install-time command/network logic",
            }
        )
    return findings


def compute_static_trust_score(findings: list[dict[str, Any]]) -> tuple[int, str]:
    weights = {"critical": 35, "high": 18, "medium": 7, "low": 2, "info": 0}
    penalty = sum(weights.get(str(f.get("severity", "low")).lower(), 2) for f in findings)
    score = max(0, min(100, 100 - penalty))
    if score >= 85 and not any(f.get("severity") == "critical" for f in findings):
        rec = "sandbox_only"
    elif score >= 50:
        rec = "quarantined"
    else:
        rec = "rejected"
    return score, rec


def scan_intake_directory(target_dir: Path, *, max_files: int = 400) -> dict[str, Any]:
    """Perform a fast, zero-execution static intake & prompt-injection scan over an untrusted directory."""
    root = target_dir.resolve()
    if not root.exists():
        raise FileNotFoundError(f"Intake path not found: {target_dir}")

    findings: list[dict[str, Any]] = []
    files_scanned = 0

    candidates: list[Path] = []
    if root.is_file():
        candidates = [root]
    else:
        for p in sorted(root.rglob("*")):
            if len(candidates) >= max_files:
                break
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            if not p.is_file():
                continue
            if p.suffix.lower() in SCAN_EXTENSIONS or p.name in ("Dockerfile", "Makefile", "SKILL.md", "AGENTS.md"):
                try:
                    if p.stat().st_size <= 512_000:
                        candidates.append(p)
                except OSError:
                    continue

    for fp in candidates:
        rel = fp.name if root.is_file() else fp.relative_to(root).as_posix()
        try:
            text = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        files_scanned += 1
        is_doc = fp.suffix.lower() in (".md", ".json", ".yaml", ".yml")
        findings.extend(scan_text_for_risks(text, relpath=rel, is_doc_or_schema=is_doc))
        if fp.name == "package.json":
            findings.extend(_scan_package_json(fp, rel))
        elif fp.name == "setup.py":
            findings.extend(_scan_setup_py(text, rel))

    score, recommended_tier = compute_static_trust_score(findings)
    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for f in findings:
        sev = str(f.get("severity", "low")).lower()
        if sev in counts:
            counts[sev] += 1

    return {
        "files_scanned": files_scanned,
        "findings": findings,
        "severity_counts": counts,
        "trust_score": score,
        "recommended_tier": recommended_tier,
        "scorecard": {
            "static_hygiene": score,
            "supply_chain_hooks": sum(1 for f in findings if f["rule_id"] in ("AH-NPM-HOOK", "AH-PY-SETUP", "AH-SC-001")),
            "prompt_injection_signals": sum(1 for f in findings if f["rule_id"].startswith(("AH-PI-", "AH-UNI-"))),
            "credential_exfil_signals": sum(1 for f in findings if f["rule_id"].startswith("AH-EX-")),
        },
    }


def quarantine_intake_source(
    cfg: HubConfig,
    *,
    name: str,
    source_ref: str,
    source_type: str = "auto",
) -> dict[str, Any]:
    """Intake a local path or remote Git URL into the Agent Quarantine Lab and run static vetting."""
    trial_id = f"trial_{uuid.uuid4().hex[:8]}"
    ref = source_ref.strip().strip("`'\" ")
    # Forgiving normalization: accept `github.com/org/repo` or `org/repo` shorthand when not a local path
    if source_type != "local" and not ref.startswith(("https://", "http://", "git@", "/", "~", ".")):
        if re.match(r"^(?:www\.)?(github\.com|gitlab\.com|bitbucket\.org|codeberg\.org)/.+", ref, re.IGNORECASE):
            ref = f"https://{ref}"
        elif re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?$", ref) and not Path(ref).expanduser().exists():
            ref = f"https://github.com/{ref}"
    is_git_url = source_type == "git" or ref.startswith(("https://", "http://", "git@"))

    if is_git_url:
        q_dir = (cfg.data_dir / "quarantine" / trial_id / "repo").resolve()
        q_dir.parent.mkdir(parents=True, exist_ok=True)
        # Hardened clone: zero hooks, zero fsmonitor, zero ext protocol, shallow depth 1
        proc = subprocess.run(
            ["git", *SAFE_GIT_BASE_FLAGS, "clone", "--depth", "1", "--", ref, str(q_dir)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Quarantined git clone failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
            )
        resolved_type = "git"
        scan_path = q_dir
    else:
        p = Path(ref).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(
                f"Local path not found: '{ref}'. Enter a valid Git URL (e.g. https://github.com/org/repo.git or org/repo) "
                "or an existing local folder path in the 'Git URL or Local Path' field."
            )
        resolved_type = "local"
        scan_path = p

    scan_res = scan_intake_directory(scan_path)
    now = utc_now_iso()
    clean_name = name.strip() or scan_path.name
    return {
        "id": trial_id,
        "name": clean_name,
        "source_type": resolved_type,
        "source_ref": ref,
        "quarantine_path": str(scan_path),
        "trust_tier": "quarantined",
        "trust_score": scan_res["trust_score"],
        "verdict_notes": f"Static intake scanned {scan_res['files_scanned']} file(s); {len(scan_res['findings'])} finding(s). Recommended tier: {scan_res['recommended_tier']}.",
        "static_findings": scan_res["findings"],
        "scorecard": scan_res["scorecard"],
        "run_ids": [],
        "created_at": now,
        "updated_at": now,
    }


def findings_to_sarif(
    findings: list[dict[str, Any]],
    *,
    tool_name: str = "Agent Hub MCP & Skill Security Auditor",
    tool_version: str = "1.0.0",
) -> dict[str, Any]:
    """Emit standard SARIF 2.1.0 JSON for intake/prompt-injection/supply-chain findings."""
    sev_to_level = {"critical": "error", "high": "error", "medium": "warning", "low": "note", "info": "note"}
    results: list[dict[str, Any]] = []
    rules_by_id: dict[str, dict[str, Any]] = {}
    for f in findings:
        rid = str(f.get("rule_id") or "AH-SEC-001")
        sev = str(f.get("severity") or "medium").lower()
        rules_by_id.setdefault(
            rid,
            {
                "id": rid,
                "shortDescription": {"text": str(f.get("message") or rid)},
                "properties": {"security-severity": "9.0" if sev == "critical" else "7.5" if sev == "high" else "5.0"},
            },
        )
        results.append(
            {
                "ruleId": rid,
                "level": sev_to_level.get(sev, "warning"),
                "message": {"text": str(f.get("message") or rid)},
                "properties": {"severity": sev, "snippet": str(f.get("snippet") or "")},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": str(f.get("file_path") or "")},
                            "region": {"startLine": int(f.get("start_line") or 1)},
                        }
                    }
                ],
            }
        )
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": tool_name,
                        "version": tool_version,
                        "rules": list(rules_by_id.values()),
                    }
                },
                "results": results,
            }
        ],
    }
