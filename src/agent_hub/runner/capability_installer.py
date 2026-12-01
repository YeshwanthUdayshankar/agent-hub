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
]

CAPABILITY_BY_ID: dict[str, InstallableCapabilitySpec] = {
    c.id: c for c in BUILTIN_INSTALLABLE_CAPABILITIES
}

# Vetted (package_manager, base_package_name) allowlist for supply-chain protection
VETTED_PACKAGES: set[tuple[str, str]] = {
    ((c.package_manager or "").lower(), (c.package_name or "").lower())
    for c in BUILTIN_INSTALLABLE_CAPABILITIES
    if c.install_kind == "package_cli" and c.package_manager and c.package_name
}
# Also allow pip/pipx equivalents of vetted Python packages
for _pm, _pkg in list(VETTED_PACKAGES):
    if _pm == "uv":
        VETTED_PACKAGES.add(("pip", _pkg))
        VETTED_PACKAGES.add(("pipx", _pkg))


def _base_package_name(pkg_spec: str) -> str:
    """Strip version specifiers (==, >=, ~=, @) to compare base package identity."""
    raw = pkg_spec.strip().lower()
    for sep in ("==", ">=", "<=", "~=", "!=", ">", "<"):
        if sep in raw:
            raw = raw.split(sep, 1)[0]
    if "@" in raw and not raw.startswith("@"):
        raw = raw.split("@", 1)[0]
    return raw.strip()


def is_vetted_install_request(req: GoalInstallRequestRecord) -> bool:
    """Return True if the install request is a built-in/Markdown asset or a vetted package."""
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
            return [exe, "install", "--prefix", str(isolated_venv_dir), pkg]
        return [exe, "install", "-g", pkg]
    if pm == "cargo":
        exe = shutil.which("cargo")
        if not exe:
            raise ValueError("cargo is not installed on PATH")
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
) -> str:
    slug = _safe_slug(capability_id or name)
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

        if spec.id == "web-search-agent":
            tools_dir = (config.config_dir / "tools").resolve()
            script_path = tools_dir / "web_search_agent.py"
            _install_builtin_script("web_search_agent.py", script_path)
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
            return asset_id, f"Installed Web Search Agent script at {script_path} and registered {manifest_path}"

        if spec.id == "research-analyst-subagent":
            agents_dir = (config.config_dir / "agents").resolve()
            agents_dir.mkdir(parents=True, exist_ok=True)
            dest = agents_dir / f"{slug}.md"
            dest.write_text(RESEARCH_ANALYST_SUBAGENT_MD, encoding="utf-8")
            from agent_hub.scanner import stable_id

            return stable_id("subagent", str(dest.resolve())), f"Installed Subagent at {dest}"

        if spec.id == "security-auditor-skill":
            skill_dir = (config.config_dir / "skills" / slug).resolve()
            skill_dir.mkdir(parents=True, exist_ok=True)
            dest = skill_dir / "SKILL.md"
            dest.write_text(SECURITY_AUDITOR_SKILL_MD, encoding="utf-8")
            from agent_hub.scanner import stable_id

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
            raw_argv = _resolve_package_install_argv(pm, pkg, isolated_venv_dir=tool_venv)
            # Restrict host filesystem writes with bwrap when available
            writable = [tool_venv]
            cache_dir = Path.home() / ".cache"
            if cache_dir.is_dir():
                writable.append(cache_dir)
            argv = _wrap_in_bwrap_if_available(raw_argv, writable)
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=180,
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
