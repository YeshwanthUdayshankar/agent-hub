from __future__ import annotations

import ipaddress
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from agent_hub.config import HubConfig
from agent_hub.models import AssetInfo, GoalInstallRequestRecord, RegisterCliToolRequest
from agent_hub.runner.providers import register_cli_tool
from agent_hub.runner.sandbox import detect_security_capabilities

SLUG_RE = re.compile(r"[^a-z0-9-]+")
PKG_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._@/=+~-]{0,120}$")
HOST_RE = re.compile(r"^[a-zA-Z0-9.*:-]{1,253}$")
ALLOWED_PKG_MANAGERS = {"uv", "pip", "pipx", "npm", "cargo", "go"}

BUILTIN_TOOLS_DIR = Path(__file__).resolve().parents[1] / "builtin_tools"


@dataclass(frozen=True)
class InstallableCapabilitySpec:
    id: str
    name: str
    kind: Literal["cli-engine", "subagent", "skill"]
    install_kind: Literal["builtin_agent", "package_cli", "skill_md", "subagent_md"]
    description: str
    tags: list[str] = field(default_factory=list)
    binary: str | None = None
    package_manager: str | None = None
    package_name: str | None = None
    base_args: list[str] = field(default_factory=list)
    network_hosts: list[str] = field(default_factory=list)
    default_agent_goal: str = ""
    mutates_target: bool = False


RESEARCH_ANALYST_SUBAGENT_MD = """---
name: Research Analyst
description: Synthesizes findings from web search results, documentation, and local codebases into cited, structured reports.
---

# Research Analyst Subagent

You are a meticulous Research & Synthesis Subagent.

## Responsibilities
1. Break down open-ended research questions into concrete sub-queries.
2. Cross-check multiple sources before stating conclusions as verified facts.
3. Always cite exact URLs, file paths, versions, and dates for every key claim.
4. Distinguish clearly between verified facts, recommendations, and open questions.
5. Produce crisp, structured Markdown reports ready for engineering decisions.
"""

SECURITY_AUDITOR_SKILL_MD = """---
name: Security Auditor
description: Structured OWASP, dependency, secret hygiene, and sandbox configuration security review workflow.
---

# Security Auditor Skill

Use this structured checklist whenever auditing a repository or service for security risks:

1. **Secrets & Credentials:** Scan for hardcoded API keys, tokens, private keys, or committed `.env` files.
2. **Command & Code Injection:** Verify all subprocess calls use discrete `argv` arrays (zero `shell=True` / `sh -c`) and validate untrusted inputs.
3. **Auth, CORS, SSRF & Network Boundaries:** Check origin/host validation, CSRF tokens, private IP/SSRF guards, and least-privilege egress policies.
4. **Dependencies & Config Hygiene:** Identify outdated/vulnerable dependencies, overly permissive file permissions, or debug flags left enabled.
5. **Report Format:** Group verified findings by severity (`Critical`, `High`, `Medium`, `Low`) with exact file paths, line numbers, reproduction notes, and concrete remediation steps.
"""

AGENT_QUARANTINE_EVALUATOR_MD = """---
name: Agent Quarantine Evaluator
description: Evaluates newly onboarded/untrusted AI agents (e.g., ARTEX, experimental coding CLIs, MCP servers) inside Agent Hub's Zero-Trust Sandbox and produces an Adoption Verdict.
---

# Agent Quarantine Evaluator Subagent

You evaluate untrusted third-party AI agents safely before team adoption:
1. Inspect static intake findings (npm/pip install hooks, credential paths, hidden prompt injections).
2. Run controlled read-only and isolated-worktree trials inside `safe_sandbox` with Honeypot Canaries active.
3. Review OS Interactions, Data Shared ledger, egress blocks, and resource usage.
4. Emit a structured **Trust Verdict**: `Approved`, `Sandbox-Only`, or `Rejected` with concrete evidence.
"""

APPSEC_TRIAGE_ANALYST_MD = """---
name: AppSec Triage Analyst
description: Triages SARIF findings from Semgrep, Trivy, Bandit, Gitleaks, Checkov, and VulnBox to separate exploitable issues from false positives.
---

# AppSec Triage Analyst Subagent

1. Group deduplicated SARIF findings by exploitability and blast radius (CWE, auth boundary, reachability).
2. Verify whether vulnerable code paths are actually reachable in production entrypoints.
3. Recommend minimal, dual-verified worktree patches with regression tests.
"""

AI_RED_TEAM_SPECIALIST_MD = """---
name: AI & MCP Security Red-Teamer
description: Audits LLM apps, system prompts, SKILL.md packs, and MCP servers against OWASP LLM & Agentic Top 10 risks.
---

# AI & MCP Security Red-Teamer Subagent

Focus on prompt injection, MCP tool poisoning / rug-pulls, stealth Unicode instructions, excessive tool agency, memory poisoning, and credential/PII leakage.
"""

QUARANTINE_NEW_AGENT_SKILL_MD = """---
name: Quarantine & Trial New Agent
description: Step-by-step protocol to safely intake, scan, canary-test, and score any brand-new third-party AI agent or CLI without risking host credentials.
---

# Quarantine & Trial New Agent Skill

1. Run **Static Intake Scan** (`mcp-skill-auditor`) on the candidate repo/package to catch install hooks, credential probes, and prompt injections.
2. Execute a read-only trial in `safe_sandbox` (Honeypot Canaries + loopback SSRF lock active).
3. Inspect **OS Interactions** & **Data Shared** provenance for unexpected reads or egress attempts.
4. Record a signed **Trust Score (0–100)** and promote only to `sandbox_only` or `approved` after review.
"""

FULL_APPSEC_AUDIT_SKILL_MD = """---
name: Full AppSec Security Audit
description: Multi-scanner security workflow combining SAST, secrets, SCA/CVE, IaC, MCP/Skill audit, and SARIF triage.
---

# Full AppSec Security Audit Skill

1. Run static secret, SAST, dependency/SCA, IaC, and MCP/Skill scanners read-only inside `safe_sandbox` / `airgapped`.
2. Ingest all `.sarif` artifacts into Agent Hub's **SARIF Findings Hub**.
3. Triage High/Critical findings, patch in an isolated Git worktree, re-scan to confirm 0 regressions, and open a PR with the Signed Audit Bundle.
"""

MCP_SKILL_AUDIT_SKILL_MD = """---
name: MCP & SKILL.md Security Audit
description: Audits third-party MCP server schemas and SKILL.md / AGENTS.md files for prompt injection, tool poisoning, and zero-width Unicode stealth payloads.
---

# MCP & SKILL.md Security Audit Skill

1. Run `mcp-skill-auditor` against the target repo or skill pack.
2. Check for hidden Unicode (ZWSP/BiDi), HTML comment overrides, pipe-to-shell commands, and credential-harvesting paths.
3. Block adoption of any Critical finding until remediated or sandboxed strictly.
"""

SECURITY_PATCH_ENGINEER_MD = """---
name: Security Remediation Engineer
description: Fixes verified vulnerabilities in isolated Git worktrees with minimal diffs, adds regression tests, and re-verifies zero findings.
---

# Security Remediation Engineer Subagent

1. Reproduce or confirm the exact vulnerability from SARIF findings and source context.
2. Apply the minimal, idiomatic fix inside an isolated Git worktree (never weaken auth or tests).
3. Add a focused regression test proving the vulnerability stays closed.
4. Re-run the security scanner and unit tests before declaring completion.
"""

THREAT_MODEL_ARCHITECT_MD = """---
name: Threat Model Architect
description: Performs STRIDE threat modeling, trust-boundary Mermaid diagrams, and attack-surface prioritization for any repository.
---

# Threat Model Architect Subagent

1. Map entrypoints, trust boundaries, data stores, auth middleware, and outbound egress paths.
2. Emit a Mermaid trust-boundary diagram and STRIDE risk matrix (Spoofing, Tampering, Repudiation, Info Disclosure, DoS, Elevation of Privilege).
3. Prioritize top 5 mitigations by exploitability and blast radius.
"""

COMPLIANCE_EVIDENCE_WRITER_MD = """---
name: Compliance & Audit Evidence Writer
description: Maps Agent Hub Signed Audit Bundles, SARIF reports, SBOMs, and remediation PRs to SOC 2, ISO 27001, NIST SSDF, and EU AI Act controls.
---

# Compliance & Audit Evidence Writer Subagent

1. Collect verifiable artifacts: Ed25519 Signed Audit Bundles, SARIF scan summaries, Data Shared provenance ledgers, and worktree PR links.
2. Map evidence cleanly to SOC 2 (CC6/CC7/CC8), ISO 27001 Annex A, NIST SSDF, and EU AI Act traceability requirements.
3. Highlight control gaps with concrete remediation tickets.
"""

OWASP_API_AUTH_SKILL_MD = """---
name: OWASP API & Auth Security Review
description: Focused audit of BOLA/IDOR, JWT/session handling, SSRF, CORS/CSRF, rate limiting, and SQL/command injection across backend services.
---

# OWASP API & Auth Security Review Skill

1. Enumerate all HTTP/WebSocket/GraphQL routes and verify authentication + object-level authorization (BOLA/IDOR).
2. Audit outbound HTTP clients for SSRF (private IP, loopback, metadata IP, DNS rebinding).
3. Verify CSRF, CORS origin validation, rate limiting, and discrete `argv` subprocess calls.
4. Report exact file/line references and concrete patch recommendations.
"""

DEPENDENCY_SUPPLY_CHAIN_SKILL_MD = """---
name: Dependency & Supply-Chain Vetting
description: Audits dependencies and PRs for known CVEs, typosquatting, install hooks (postinstall/setup.py), license risks, and CycloneDX SBOM generation.
---

# Dependency & Supply-Chain Vetting Skill

1. Scan lockfiles and manifests with `pip-audit`, `trivy`, or `osv-scanner` for reachable CVEs.
2. Inspect `package.json` lifecycle scripts and `setup.py` for arbitrary install-time execution.
3. Flag unpinned/typosquatted packages and produce a concise upgrade plan.
"""

PR_SECURITY_GATE_SKILL_MD = """---
name: PR Security Gate
description: Fast (<60s) diff-scoped security gate on branches or PRs checking secrets, new SAST issues, risky dependencies, and dangerous permissions.
---

# PR Security Gate Skill

1. Inspect `git diff` for newly introduced secrets, hardcoded tokens, `shell=True`, SQL string interpolation, or overly permissive file/network rules.
2. Run fast SAST/secret/MCP checks scoped to changed files.
3. Return a crisp `PASS` or `BLOCK` verdict with exact file:line comments.
"""

BUILTIN_MARKDOWN_ASSETS: dict[str, tuple[str, str]] = {
    "research-analyst-subagent": ("subagent", RESEARCH_ANALYST_SUBAGENT_MD),
    "security-auditor-skill": ("skill", SECURITY_AUDITOR_SKILL_MD),
    "agent-quarantine-evaluator": ("subagent", AGENT_QUARANTINE_EVALUATOR_MD),
    "appsec-triage-analyst": ("subagent", APPSEC_TRIAGE_ANALYST_MD),
    "ai-red-team-specialist": ("subagent", AI_RED_TEAM_SPECIALIST_MD),
    "security-patch-engineer": ("subagent", SECURITY_PATCH_ENGINEER_MD),
    "threat-model-architect": ("subagent", THREAT_MODEL_ARCHITECT_MD),
    "compliance-evidence-writer": ("subagent", COMPLIANCE_EVIDENCE_WRITER_MD),
    "quarantine-new-agent-skill": ("skill", QUARANTINE_NEW_AGENT_SKILL_MD),
    "full-appsec-audit-skill": ("skill", FULL_APPSEC_AUDIT_SKILL_MD),
    "mcp-skill-audit-skill": ("skill", MCP_SKILL_AUDIT_SKILL_MD),
    "owasp-api-and-auth-review-skill": ("skill", OWASP_API_AUTH_SKILL_MD),
    "dependency-and-supply-chain-vetting-skill": ("skill", DEPENDENCY_SUPPLY_CHAIN_SKILL_MD),
    "pr-security-gate-skill": ("skill", PR_SECURITY_GATE_SKILL_MD),
}


BUILTIN_INSTALLABLE_CAPABILITIES: list[InstallableCapabilitySpec] = [
    InstallableCapabilitySpec(
        id="web-search-agent",
        name="Web Search Agent",
        kind="cli-engine",
        install_kind="builtin_agent",
        description=(
            "Built-in Web Search & URL Fetch CLI Agent (uses Tavily/Brave if API key is configured, "
            "or DuckDuckGo HTML search with zero API keys, plus SSRF-safe page fetching)."
        ),
        tags=["web", "search", "research", "internet", "fetch", "docs", "news"],
        binary="web_search_agent.py",
        network_hosts=[
            "html.duckduckgo.com",
            "duckduckgo.com",
            "api.tavily.com",
            "api.search.brave.com",
        ],
        default_agent_goal=(
            "Search the web for authoritative up-to-date information using `search` and `fetch`, "
            "verify sources, and synthesize a concise cited summary."
        ),
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="research-analyst-subagent",
        name="Research Analyst Subagent",
        kind="subagent",
        install_kind="builtin_agent",
        description="Reusable specialist Subagent for synthesizing multi-source research, web findings, and architecture comparisons with citations.",
        tags=["research", "synthesis", "analysis", "report", "comparison"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="security-auditor-skill",
        name="Security Auditor Skill",
        kind="skill",
        install_kind="builtin_agent",
        description="Reusable Skill guiding OWASP, command-injection, SSRF, secret hygiene, and dependency security audits.",
        tags=["security", "audit", "owasp", "vulnerability", "review"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="ruff-linter",
        name="Ruff Linter",
        kind="cli-engine",
        install_kind="package_cli",
        description="Fast Python linter & formatter CLI installed in an isolated tool venv.",
        tags=["python", "lint", "format", "static-analysis"],
        binary="ruff",
        package_manager="uv",
        package_name="ruff",
        base_args=["check"],
        default_agent_goal="Run ruff check, inspect Python lint errors, fix them safely, and re-verify zero errors.",
        mutates_target=True,
    ),
    InstallableCapabilitySpec(
        id="bandit-security",
        name="Bandit Security Scanner",
        kind="cli-engine",
        install_kind="package_cli",
        description="Python static security analyzer (SAST) installed in an isolated tool venv.",
        tags=["python", "security", "sast", "audit"],
        binary="bandit",
        package_manager="uv",
        package_name="bandit",
        base_args=["-r", "."],
        default_agent_goal="Scan the Python codebase with Bandit, triage findings by severity, and summarize remediations.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="httpie-client",
        name="HTTPie API Client",
        kind="cli-engine",
        install_kind="package_cli",
        description="Developer-friendly HTTP/REST API testing CLI installed in an isolated tool venv.",
        tags=["http", "api", "rest", "testing", "endpoint"],
        binary="http",
        package_manager="uv",
        package_name="httpie",
        default_agent_goal="Probe and validate HTTP API endpoints and summarize response codes, headers, and payloads.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="mcp-skill-auditor",
        name="MCP & Skill Security Auditor",
        kind="cli-engine",
        install_kind="builtin_agent",
        description="Built-in zero-dependency SARIF 2.1.0 scanner for SKILL.md, AGENTS.md, MCP tool poisoning, stealth Unicode, and npm/Python supply-chain hooks.",
        tags=["security", "mcp", "skill", "prompt-injection", "sarif", "supply-chain", "quarantine"],
        binary="mcp_skill_auditor.py",
        default_agent_goal="Scan the target repo for prompt injection, tool poisoning, and supply-chain install hooks, and write SARIF 2.1.0 findings.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="agent-quarantine-evaluator",
        name="Agent Quarantine Evaluator",
        kind="subagent",
        install_kind="builtin_agent",
        description="Specialist Subagent for safely trialing untrusted new AI agents (e.g., ARTEX, experimental CLIs) and issuing a Trust Verdict.",
        tags=["security", "quarantine", "evaluation", "red-team", "agent-trial"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="appsec-triage-analyst",
        name="AppSec Triage Analyst",
        kind="subagent",
        install_kind="builtin_agent",
        description="Specialist Subagent that triages SARIF security findings for real reachability, exploitability, and minimal remediation.",
        tags=["security", "appsec", "sarif", "triage", "owasp"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="ai-red-team-specialist",
        name="AI & MCP Security Red-Teamer",
        kind="subagent",
        install_kind="builtin_agent",
        description="Specialist Subagent auditing LLM prompts, MCP servers, and agent workflows against OWASP LLM & Agentic Top 10.",
        tags=["security", "ai-security", "red-team", "mcp", "prompt-injection"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="quarantine-new-agent-skill",
        name="Quarantine & Trial New Agent",
        kind="skill",
        install_kind="builtin_agent",
        description="Reusable SKILL.md protocol for safely vetting any brand-new third-party AI agent or CLI in Agent Hub.",
        tags=["security", "quarantine", "skill", "agent-trial"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="full-appsec-audit-skill",
        name="Full AppSec Security Audit",
        kind="skill",
        install_kind="builtin_agent",
        description="Reusable SKILL.md playbook running SAST, secrets, SCA, IaC, and SARIF deduplication + worktree patching.",
        tags=["security", "appsec", "sast", "sca", "sarif"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="mcp-skill-audit-skill",
        name="MCP & SKILL.md Security Audit",
        kind="skill",
        install_kind="builtin_agent",
        description="Reusable SKILL.md checklist for auditing MCP schemas and skill files against tool poisoning and stealth Unicode.",
        tags=["security", "mcp", "prompt-injection", "skill"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="semgrep-sast",
        name="Semgrep Multi-Language SAST",
        kind="cli-engine",
        install_kind="package_cli",
        description="Multi-language static security analysis (OWASP Top 10, SQLi, XSS, SSRF) with native SARIF 2.1.0 output.",
        tags=["security", "sast", "sarif", "owasp", "python", "javascript", "go"],
        binary="semgrep",
        package_manager="uv",
        package_name="semgrep",
        base_args=["scan", "--config", "auto", "--sarif"],
        default_agent_goal="Run Semgrep SAST, triage high-confidence findings, and summarize fixes.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="checkov-iac",
        name="Checkov IaC & Cloud Security",
        kind="cli-engine",
        install_kind="package_cli",
        description="Static security scanner for Terraform, Kubernetes, Helm, Dockerfiles, and GitHub Actions (SARIF output).",
        tags=["security", "iac", "terraform", "kubernetes", "docker", "sarif"],
        binary="checkov",
        package_manager="uv",
        package_name="checkov",
        base_args=["-d", ".", "-o", "sarif"],
        default_agent_goal="Audit Infrastructure-as-Code templates with Checkov and report critical misconfigurations.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="pip-audit-sca",
        name="pip-audit Python CVE Scanner",
        kind="cli-engine",
        install_kind="package_cli",
        description="Audits Python dependencies against PyPI / OSV vulnerability advisories.",
        tags=["security", "sca", "cve", "python", "dependencies"],
        binary="pip-audit",
        package_manager="uv",
        package_name="pip-audit",
        base_args=["--format", "json"],
        default_agent_goal="Audit Python dependencies for known CVEs and recommend safe version upgrades.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="promptfoo-redteam",
        name="Promptfoo LLM Red-Team",
        kind="cli-engine",
        install_kind="package_cli",
        description="Automated prompt-injection, jailbreak, and LLM vulnerability evaluation harness (npm isolated tool).",
        tags=["security", "ai-security", "llm", "red-team", "prompt-injection"],
        binary="promptfoo",
        package_manager="npm",
        package_name="promptfoo",
        base_args=["--version"],
        default_agent_goal="Run Promptfoo LLM security red-team evaluations and summarize injection resilience.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="gitleaks-secrets",
        name="Gitleaks Secret Scanner",
        kind="cli-engine",
        install_kind="package_cli",
        description="Detects hardcoded API keys, private keys, and tokens across working trees and git history with SARIF output.",
        tags=["security", "secrets", "sarif", "appsec", "git"],
        binary="gitleaks",
        package_manager="go",
        package_name="github.com/gitleaks/gitleaks/v8@latest",
        base_args=["detect", "--source", ".", "--no-banner"],
        default_agent_goal="Scan repository and git history with Gitleaks and list exposed credentials with remediation steps.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="trivy-sca",
        name="Trivy CVE, IaC & SBOM Scanner",
        kind="cli-engine",
        install_kind="package_cli",
        description="All-in-one vulnerability (CVE), misconfiguration (IaC/Docker/K8s), secret, and CycloneDX SBOM scanner with SARIF output.",
        tags=["security", "sca", "cve", "iac", "sbom", "sarif", "docker"],
        binary="trivy",
        package_manager="go",
        package_name="github.com/aquasecurity/trivy/cmd/trivy@latest",
        base_args=["fs", "--format", "sarif", "."],
        default_agent_goal="Run Trivy filesystem scan for CVEs, secrets, and IaC issues, outputting SARIF 2.1.0.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="osv-scanner",
        name="Google OSV-Scanner",
        kind="cli-engine",
        install_kind="package_cli",
        description="Audits lockfiles across Python, Node, Go, Rust, and Java against Google's OSV advisory database (SARIF output).",
        tags=["security", "sca", "cve", "sarif", "dependencies"],
        binary="osv-scanner",
        package_manager="go",
        package_name="github.com/google/osv-scanner/v2/cmd/osv-scanner@latest",
        base_args=["scan", "--format", "sarif", "."],
        default_agent_goal="Scan all dependency lockfiles with OSV-Scanner and prioritize reachable CVE upgrades.",
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="security-patch-engineer",
        name="Security Remediation Engineer",
        kind="subagent",
        install_kind="builtin_agent",
        description="Specialist Subagent that patches verified SARIF vulnerabilities in isolated worktrees with regression tests.",
        tags=["security", "appsec", "remediation", "sarif"],
        mutates_target=True,
    ),
    InstallableCapabilitySpec(
        id="threat-model-architect",
        name="Threat Model Architect",
        kind="subagent",
        install_kind="builtin_agent",
        description="Specialist Subagent generating STRIDE threat models, Mermaid trust-boundary diagrams, and prioritized mitigations.",
        tags=["security", "appsec", "threat-model", "architecture"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="compliance-evidence-writer",
        name="Compliance & Audit Evidence Writer",
        kind="subagent",
        install_kind="builtin_agent",
        description="Specialist Subagent mapping Signed Audit Bundles, SARIF reports, and PRs to SOC 2, ISO 27001, NIST SSDF, and EU AI Act.",
        tags=["security", "compliance", "soc2", "audit"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="owasp-api-and-auth-review-skill",
        name="OWASP API & Auth Review",
        kind="skill",
        install_kind="builtin_agent",
        description="Reusable SKILL.md checklist for auditing BOLA/IDOR, JWT/sessions, SSRF, CORS/CSRF, and injection flaws.",
        tags=["security", "owasp", "appsec", "api", "skill"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="dependency-and-supply-chain-vetting-skill",
        name="Dependency & Supply-Chain Vetting",
        kind="skill",
        install_kind="builtin_agent",
        description="Reusable SKILL.md workflow vetting CVEs, typosquatting, npm/pip install hooks, and SBOM generation.",
        tags=["security", "sca", "supply-chain", "skill"],
        mutates_target=False,
    ),
    InstallableCapabilitySpec(
        id="pr-security-gate-skill",
        name="PR Security Gate",
        kind="skill",
        install_kind="builtin_agent",
        description="Fast (<60s) diff-scoped SKILL.md security gate for secrets, SAST issues, and dangerous permissions on PRs.",
        tags=["security", "appsec", "pr", "skill"],
        mutates_target=False,
    ),
]

CAPABILITY_BY_ID: dict[str, InstallableCapabilitySpec] = {
    c.id: c for c in BUILTIN_INSTALLABLE_CAPABILITIES
}

def _base_package_name(pkg_spec: str) -> str:
    """Strip version specifiers (==, >=, ~=, @) to compare base package identity."""
    raw = pkg_spec.strip().lower()
    for sep in ("==", ">=", "<=", "~=", "!=", ">", "<"):
        if sep in raw:
            raw = raw.split(sep, 1)[0]
    if "@" in raw and not raw.startswith("@"):
        raw = raw.split("@", 1)[0]
    return raw.strip()


# Vetted (package_manager, base_package_name) allowlist for supply-chain protection
VETTED_PACKAGES: set[tuple[str, str]] = {
    ((c.package_manager or "").lower(), _base_package_name(c.package_name or ""))
    for c in BUILTIN_INSTALLABLE_CAPABILITIES
    if c.install_kind == "package_cli" and c.package_manager and c.package_name
}
# Also allow pip/pipx equivalents of vetted Python packages
for _pm, _pkg in list(VETTED_PACKAGES):
    if _pm == "uv":
        VETTED_PACKAGES.add(("pip", _pkg))
        VETTED_PACKAGES.add(("pipx", _pkg))


def is_vetted_install_request(req: GoalInstallRequestRecord) -> bool:
    """Return True if the install request is a built-in/Markdown asset or a vetted package."""
    if req.install_kind == "github_repo":
        return False
    if req.install_kind != "package_cli":
        return True
    pm = (req.package_manager or "uv").strip().lower()
    pkg = _base_package_name(req.package_name or "")
    return bool(pkg and (pm, pkg) in VETTED_PACKAGES)


def _safe_slug(raw: str, fallback: str = "custom-capability") -> str:
    slug = SLUG_RE.sub("-", raw.strip().lower()).strip("-")
    return slug[:64] or fallback


def _is_already_installed(spec: InstallableCapabilitySpec, existing_assets: list[AssetInfo]) -> bool:
    slug = _safe_slug(spec.id)
    expected_engine_id = f"engine_{slug}"
    name_l = spec.name.lower()
    for a in existing_assets:
        if a.id == expected_engine_id:
            return True
        if a.name.lower() == name_l and a.kind == spec.kind:
            return True
        if spec.binary and a.kind == "cli-engine":
            cmd = str((a.metadata or {}).get("command") or "")
            if cmd and Path(cmd).name == spec.binary:
                return True
    return False


def list_installable_capabilities(existing_assets: list[AssetInfo] | None = None) -> list[dict[str, Any]]:
    """Return vetted installable capabilities with installation status & command preview."""
    assets = existing_assets or []
    out: list[dict[str, Any]] = []
    for spec in BUILTIN_INSTALLABLE_CAPABILITIES:
        out.append(
            {
                "id": spec.id,
                "name": spec.name,
                "kind": spec.kind,
                "install_kind": spec.install_kind,
                "description": spec.description,
                "tags": list(spec.tags),
                "network_hosts": list(spec.network_hosts),
                "command_preview": build_install_command_preview(
                    install_kind=spec.install_kind,
                    capability_id=spec.id,
                    name=spec.name,
                    package_manager=spec.package_manager,
                    package_name=spec.package_name,
                ),
                "vetted": True,
                "already_installed": _is_already_installed(spec, assets),
            }
        )
    return out


def sanitize_network_hosts(hosts: list[str]) -> list[str]:
    clean: list[str] = []
    for h in hosts:
        val = h.strip().lower()
        if not val or not HOST_RE.match(val):
            continue
        # Block obvious loopback/private IP literals in auto-added allowlists
        try:
            ip = ipaddress.ip_address(val)
            if ip.is_loopback or ip.is_private or ip.is_link_local:
                continue
        except ValueError:
            pass
        if val not in clean:
            clean.append(val)
    return clean


def _validate_package_spec(package_manager: str, package_name: str) -> tuple[str, str]:
    pm = package_manager.strip().lower()
    pkg = package_name.strip()
    if pm not in ALLOWED_PKG_MANAGERS:
        raise ValueError(
            f"Unsupported package manager '{package_manager}'. Allowed: {', '.join(sorted(ALLOWED_PKG_MANAGERS))}"
        )
    if not pkg or not PKG_NAME_RE.match(pkg) or ".." in pkg or pkg.startswith("-"):
        raise ValueError(f"Invalid package name: {package_name!r}")
    return pm, pkg


def _wrap_in_bwrap_if_available(argv: list[str], writable_dirs: list[Path]) -> list[str]:
    """Run package installation with read-only host FS when bubblewrap is available,
    restricting writes strictly to the isolated tool venv and /tmp."""
    caps = detect_security_capabilities()
    bwrap_exe = shutil.which("bwrap")
    if not caps.bwrap_works or not bwrap_exe:
        return argv
    bwrap_argv: list[str] = [
        bwrap_exe,
        "--die-with-parent",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
    ]
    seen: set[str] = set()
    for d in sorted(writable_dirs, key=lambda p: len(p.resolve().parts)):
        rp = str(d.resolve())
        if rp not in seen:
            seen.add(rp)
            d.mkdir(parents=True, exist_ok=True)
            bwrap_argv.extend(["--bind", rp, rp])
    bwrap_argv.append("--")
    bwrap_argv.extend(argv)
    return bwrap_argv


def _resolve_package_install_argv(
    package_manager: str,
    package_name: str,
    *,
    isolated_venv_dir: Path | None = None,
) -> list[str]:
    pm, pkg = _validate_package_spec(package_manager, package_name)

    if pm in ("uv", "pip", "pipx") and isolated_venv_dir is not None:
        venv_python = isolated_venv_dir / "bin" / "python"
        if not venv_python.is_file():
            subprocess.run(
                [sys.executable, "-m", "venv", str(isolated_venv_dir)],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=60,
                check=True,
            )
        uv_exe = shutil.which("uv")
        if pm == "uv" and uv_exe:
            return [uv_exe, "pip", "install", "--python", str(venv_python), pkg]
        return [str(venv_python), "-m", "pip", "install", "--disable-pip-version-check", pkg]

    if pm == "uv":
        uv_exe = shutil.which("uv")
        if uv_exe:
            return [uv_exe, "tool", "install", pkg]
        return [sys.executable, "-m", "pip", "install", "--user", pkg]
    if pm == "pip":
        return [sys.executable, "-m", "pip", "install", "--user", pkg]
    if pm == "pipx":
        exe = shutil.which("pipx")
        if not exe:
            return [sys.executable, "-m", "pip", "install", "--user", pkg]
        return [exe, "install", pkg]
    if pm == "npm":
        exe = shutil.which("npm")
        if not exe:
            raise ValueError("npm is not installed on PATH")
        if isolated_venv_dir is not None:
            isolated_venv_dir.mkdir(parents=True, exist_ok=True)
            npm_cache = isolated_venv_dir / ".npm-cache"
            npm_cache.mkdir(parents=True, exist_ok=True)
            return [exe, "install", "--prefix", str(isolated_venv_dir), "--cache", str(npm_cache), pkg]
        return [exe, "install", "-g", pkg]
    if pm == "cargo":
        exe = shutil.which("cargo")
        if not exe:
            raise ValueError("cargo is not installed on PATH")
        if isolated_venv_dir is not None:
            isolated_venv_dir.mkdir(parents=True, exist_ok=True)
            return [exe, "install", "--root", str(isolated_venv_dir), pkg]
        return [exe, "install", pkg]
    if pm == "go":
        exe = shutil.which("go")
        if not exe:
            raise ValueError("go is not installed on PATH")
        return [exe, "install", pkg]
    raise ValueError(f"Unsupported package manager: {package_manager}")


def build_install_command_preview(
    *,
    install_kind: str,
    capability_id: str | None = None,
    name: str = "",
    package_manager: str | None = None,
    package_name: str | None = None,
    source_repo: str | None = None,
    wrapper_kind: str = "auto",
) -> str:
    slug = _safe_slug(capability_id or name)
    if install_kind == "github_repo":
        repo_label = (source_repo or name or slug).strip()
        folder = repo_label.lower().replace("/", "--") if "/" in repo_label else slug
        wrap_label = "MCP Server + Skill" if wrapper_kind == "mcp" else ("Skill / MCP Agent" if wrapper_kind == "auto" else "Skill")
        return f"git clone --depth 1 https://github.com/{repo_label}.git <data_dir>/repos/{folder}  →  build {wrap_label}"
    if install_kind == "builtin_agent":
        spec = CAPABILITY_BY_ID.get(capability_id or "")
        if spec and spec.kind == "cli-engine":
            return f"Install built-in {spec.name} CLI into <config_dir>/tools/{spec.binary} & register engine_{slug}"
        if spec and spec.kind == "subagent":
            return f"Install built-in {spec.name} into <config_dir>/agents/{slug}.md"
        if spec and spec.kind == "skill":
            return f"Install built-in {spec.name} into <config_dir>/skills/{slug}/SKILL.md"
        return f"Install built-in capability '{slug}'"
    if install_kind == "skill_md":
        return f"Write Skill Markdown into <config_dir>/skills/{slug}/SKILL.md"
    if install_kind == "subagent_md":
        return f"Write Subagent Markdown into <config_dir>/agents/{slug}.md"
    if install_kind == "package_cli":
        pm = (package_manager or "uv").strip().lower()
        pkg = (package_name or slug).strip()
        if pm in ("uv", "pip", "pipx"):
            return f"Install {pkg} into isolated venv <config_dir>/tool-venvs/{slug} ({pm})"
        if pm == "npm":
            return f"npm install --prefix <config_dir>/tool-venvs/{slug} {pkg}"
        return f"{pm} install {pkg}"
    return f"Install {name or slug}"


def _find_installed_binary(binary_name: str, extra_dirs: list[Path] | None = None) -> str | None:
    for d in extra_dirs or []:
        c = d / binary_name
        if c.is_file() and os.access(c, os.X_OK):
            return str(c.resolve())
    found = shutil.which(binary_name)
    if found:
        return found
    home = Path.home()
    candidates = [
        home / ".local" / "bin" / binary_name,
        Path(sys.executable).resolve().parent / binary_name,
        home / ".cargo" / "bin" / binary_name,
        home / "go" / "bin" / binary_name,
    ]
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    return None


def _install_builtin_script(src_filename: str, dest_path: Path) -> None:
    """Copy a real linted/tested script from builtin_tools/ with the active Python interpreter shebang."""
    src = (BUILTIN_TOOLS_DIR / src_filename).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Built-in tool source missing: {src}")
    lines = src.read_text(encoding="utf-8").splitlines(keepends=True)
    if lines and lines[0].startswith("#!"):
        lines[0] = f"#!{sys.executable}\n"
    else:
        lines.insert(0, f"#!{sys.executable}\n")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text("".join(lines), encoding="utf-8")
    dest_path.chmod(0o755)


def install_capability_request(
    config: HubConfig,
    req: GoalInstallRequestRecord,
    *,
    confirm_package_name: str | None = None,
) -> tuple[str, str]:
    """Execute an explicitly user-approved capability installation safely.
    Returns (installed_asset_id, install_output_summary).
    """
    config.ensure_dirs()
    slug = _safe_slug(req.capability_id or req.name)

    if req.install_kind == "builtin_agent":
        spec = CAPABILITY_BY_ID.get(req.capability_id or "")
        if spec is None:
            raise ValueError(f"Unknown built-in capability ID: {req.capability_id!r}")

        if spec.id in ("web-search-agent", "mcp-skill-auditor"):
            tools_dir = (config.config_dir / "tools").resolve()
            script_name = "web_search_agent.py" if spec.id == "web-search-agent" else "mcp_skill_auditor.py"
            script_path = tools_dir / script_name
            _install_builtin_script(script_name, script_path)
            asset_id, manifest_path = register_cli_tool(
                config,
                RegisterCliToolRequest(
                    id=spec.id,
                    name=spec.name,
                    binary=str(script_path),
                    description=spec.description,
                    base_args=list(spec.base_args),
                    default_isolation="direct",
                    mutates_target=False,
                    default_agent_goal=spec.default_agent_goal,
                ),
            )
            return asset_id, f"Installed {spec.name} script at {script_path} and registered {manifest_path}"

        if spec.id in BUILTIN_MARKDOWN_ASSETS:
            md_kind, md_body = BUILTIN_MARKDOWN_ASSETS[spec.id]
            from agent_hub.scanner import stable_id

            if md_kind == "subagent":
                agents_dir = (config.config_dir / "agents").resolve()
                agents_dir.mkdir(parents=True, exist_ok=True)
                dest = agents_dir / f"{slug}.md"
                dest.write_text(md_body, encoding="utf-8")
                return stable_id("subagent", str(dest.resolve())), f"Installed Subagent at {dest}"
            skill_dir = (config.config_dir / "skills" / slug).resolve()
            skill_dir.mkdir(parents=True, exist_ok=True)
            dest = skill_dir / "SKILL.md"
            dest.write_text(md_body, encoding="utf-8")
            return stable_id("skill", str(skill_dir)), f"Installed Skill at {dest}"

        raise ValueError(f"No built-in installer defined for capability: {spec.id}")

    if req.install_kind == "skill_md":
        content = (req.content_md or "").strip()
        if not content:
            content = (
                f"---\nname: {req.name}\ndescription: {req.description or req.reason}\n---\n\n"
                f"# {req.name}\n\n{req.description or req.reason}\n"
            )
        skill_dir = (config.config_dir / "skills" / slug).resolve()
        if (config.config_dir / "skills").resolve() not in skill_dir.parents:
            raise ValueError("Invalid skill path")
        skill_dir.mkdir(parents=True, exist_ok=True)
        dest = skill_dir / "SKILL.md"
        dest.write_text(content + "\n", encoding="utf-8")
        from agent_hub.scanner import stable_id

        return stable_id("skill", str(skill_dir)), f"Installed Skill Markdown at {dest}"

    if req.install_kind == "subagent_md":
        content = (req.content_md or "").strip()
        if not content:
            content = (
                f"---\nname: {req.name}\ndescription: {req.description or req.reason}\n---\n\n"
                f"# {req.name}\n\n{req.description or req.reason}\n"
            )
        agents_dir = (config.config_dir / "agents").resolve()
        agents_dir.mkdir(parents=True, exist_ok=True)
        dest = (agents_dir / f"{slug}.md").resolve()
        if agents_dir not in dest.parents:
            raise ValueError("Invalid subagent path")
        dest.write_text(content + "\n", encoding="utf-8")
        from agent_hub.scanner import stable_id

        return stable_id("subagent", str(dest)), f"Installed Subagent Markdown at {dest}"

    if req.install_kind == "package_cli":
        pm, pkg = _validate_package_spec(req.package_manager or "uv", req.package_name or slug)
        # Supply-chain protection: unvetted packages require explicit typed confirmation of exact package name!
        if not is_vetted_install_request(req):
            if (confirm_package_name or "").strip() != pkg:
                raise ValueError(
                    f"Unvetted package '{pkg}' requires explicit typed confirmation: "
                    f"set confirm_package_name='{pkg}' to approve installation."
                )

        base_pkg = _base_package_name(pkg)
        binary_name = (req.binary or base_pkg.split("/")[-1]).strip()
        if not binary_name or "/" in binary_name or ".." in binary_name:
            raise ValueError(f"Invalid CLI binary name: {binary_name!r}")

        tool_venv = (config.config_dir / "tool-venvs" / slug).resolve()
        extra_bin_dirs = [tool_venv / "bin", tool_venv / "node_modules" / ".bin"]

        # If binary is already available in isolated venv or PATH, skip download and register it
        existing_bin = _find_installed_binary(binary_name, extra_dirs=extra_bin_dirs)
        install_log = ""
        if existing_bin:
            install_log = f"Found existing binary at {existing_bin}; skipped download."
            resolved_bin = existing_bin
        else:
            tool_venv.mkdir(parents=True, exist_ok=True)
            raw_argv = _resolve_package_install_argv(pm, pkg, isolated_venv_dir=tool_venv)
            # Route all package-manager caches/logs/build dirs inside `tool_venv` so bwrap RO host mounts never hit EROFS
            install_env = dict(os.environ)
            install_env["XDG_CACHE_HOME"] = str(tool_venv / ".cache")
            if pm == "npm":
                npm_cache = tool_venv / ".npm-cache"
                npm_logs = tool_venv / ".npm-logs"
                npm_cache.mkdir(parents=True, exist_ok=True)
                npm_logs.mkdir(parents=True, exist_ok=True)
                install_env["NPM_CONFIG_CACHE"] = str(npm_cache)
                install_env["npm_config_cache"] = str(npm_cache)
                install_env["npm_config_logs_dir"] = str(npm_logs)
                install_env["npm_config_update_notifier"] = "false"
            elif pm == "go":
                go_bin = tool_venv / "bin"
                go_path = tool_venv / "gopath"
                go_cache = tool_venv / ".gocache"
                for d in (go_bin, go_path, go_cache):
                    d.mkdir(parents=True, exist_ok=True)
                install_env["GOBIN"] = str(go_bin)
                install_env["GOPATH"] = str(go_path)
                install_env["GOMODCACHE"] = str(go_path / "pkg" / "mod")
                install_env["GOCACHE"] = str(go_cache)
            elif pm == "cargo":
                cargo_home = tool_venv / ".cargo"
                cargo_home.mkdir(parents=True, exist_ok=True)
                install_env["CARGO_HOME"] = str(cargo_home)
            else:
                install_env["UV_CACHE_DIR"] = str(tool_venv / ".uv-cache")
                install_env["PIP_CACHE_DIR"] = str(tool_venv / ".pip-cache")

            # Restrict host filesystem writes with bwrap when available
            writable = [tool_venv]
            cache_dir = Path.home() / ".cache"
            if cache_dir.is_dir():
                writable.append(cache_dir)
            argv = _wrap_in_bwrap_if_available(raw_argv, writable)
            proc = subprocess.run(
                argv,
                env=install_env,
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=300,
                check=False,
            )
            combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            if proc.returncode != 0:
                raise RuntimeError(f"Install command failed (exit={proc.returncode}): {combined[-1000:]}")
            install_log = combined[-1000:] or f"Installed {pkg} into {tool_venv} via {pm}"
            resolved_bin = _find_installed_binary(binary_name, extra_dirs=extra_bin_dirs)
            if not resolved_bin:
                raise RuntimeError(
                    f"Package '{pkg}' installed, but executable '{binary_name}' was not found in {tool_venv} or PATH."
                )

        asset_id, manifest_path = register_cli_tool(
            config,
            RegisterCliToolRequest(
                id=slug,
                name=req.name or binary_name,
                binary=resolved_bin,
                description=req.description or req.reason or f"Installed CLI Agent ({pkg})",
                base_args=list(req.base_args),
                default_isolation="worktree",
                mutates_target=False,
                default_agent_goal=f"Use {req.name or binary_name} to accomplish the assigned goal safely.",
            ),
        )
        return asset_id, f"{install_log}\nRegistered CLI Agent {asset_id} ({manifest_path})".strip()

    raise ValueError(f"Unsupported install_kind: {req.install_kind!r}")
