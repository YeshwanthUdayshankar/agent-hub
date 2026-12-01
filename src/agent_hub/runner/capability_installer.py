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

SLUG_RE = re.compile(r"[^a-z0-9-]+")
PKG_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._@/+-]{0,120}$")
HOST_RE = re.compile(r"^[a-zA-Z0-9.*:-]{1,253}$")
ALLOWED_PKG_MANAGERS = {"uv", "pip", "pipx", "npm", "cargo", "go"}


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


WEB_SEARCH_AGENT_SCRIPT = '''#!{python_exe}
"""Built-in Agent Hub Web Search & Fetch Agent CLI (zero external dependencies)."""
from __future__ import annotations

import argparse
import html
import ipaddress
import json
import os
import re
import socket
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser

USER_AGENT = "AgentHub-WebSearchAgent/1.0 (+https://localhost)"


class _DDGParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_title = False
        self._in_snippet = False
        self._cur_title: list[str] = []
        self._cur_url = ""
        self._cur_snippet: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        if tag == "a" and "result__a" in cls:
            self._in_title = True
            self._cur_title = []
            href = attr_map.get("href") or ""
            # Unwrap DuckDuckGo uddg redirect URL if present
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            self._cur_url = qs.get("uddg", [href])[0]
        elif tag in ("a", "div", "span") and "result__snippet" in cls:
            self._in_snippet = True
            self._cur_snippet = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title:
            self._in_title = False
            title = html.unescape("".join(self._cur_title)).strip()
            if title or self._cur_url:
                self.results.append({"title": title, "url": self._cur_url, "snippet": ""})
        elif tag in ("a", "div", "span") and self._in_snippet:
            self._in_snippet = False
            snippet = html.unescape("".join(self._cur_snippet)).strip()
            if self.results and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self.chunks.append("\\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "svg") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0:
            txt = data.strip()
            if txt:
                self.chunks.append(txt + " ")


def _check_public_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Only http/https URLs are supported, got: {parsed.scheme!r}")
    host = parsed.hostname or ""
    if not host:
        raise ValueError("URL is missing hostname")
    if host.lower() in ("localhost", "ip6-localhost") or host.endswith(".local"):
        raise ValueError(f"Blocked loopback/local host for SSRF safety: {host}")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                raise ValueError(f"Blocked non-public IP address ({ip}) for SSRF safety")
    except socket.gaierror:
        pass
    return url


def _search_tavily(query: str, max_results: int, api_key: str) -> list[dict[str, str]]:
    payload = json.dumps({
        "api_key": api_key,
        "query": query,
        "max_results": max_results,
        "include_answer": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    return [
        {
            "title": str(r.get("title") or ""),
            "url": str(r.get("url") or ""),
            "snippet": str(r.get("content") or "")[:500],
        }
        for r in (data.get("results") or [])[:max_results]
    ]


def _search_brave(query: str, max_results: int, api_key: str) -> list[dict[str, str]]:
    qs = urllib.parse.urlencode({"q": query, "count": max_results})
    req = urllib.request.Request(
        f"https://api.search.brave.com/res/v1/web/search?{qs}",
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": api_key,
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    web_res = (data.get("web") or {}).get("results") or []
    return [
        {
            "title": str(r.get("title") or ""),
            "url": str(r.get("url") or ""),
            "snippet": str(r.get("description") or "")[:500],
        }
        for r in web_res[:max_results]
    ]


def _search_ddg(query: str, max_results: int) -> list[dict[str, str]]:
    data = urllib.parse.urlencode({"q": query}).encode("utf-8")
    req = urllib.request.Request(
        "https://html.duckduckgo.com/html/",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw_html = resp.read(512 * 1024).decode("utf-8", errors="replace")
    parser = _DDGParser()
    parser.feed(raw_html)
    return parser.results[:max_results]


def cmd_search(args: argparse.Namespace) -> int:
    query = " ".join(args.query).strip()
    if not query:
        print("Error: search query cannot be empty", file=sys.stderr)
        return 2
    max_results = max(1, min(20, args.max))
    tavily_key = os.environ.get("TAVILY_API_KEY", "").strip()
    brave_key = os.environ.get("BRAVE_API_KEY", "").strip()
    provider = "duckduckgo"
    try:
        if tavily_key:
            provider = "tavily"
            results = _search_tavily(query, max_results, tavily_key)
        elif brave_key:
            provider = "brave"
            results = _search_brave(query, max_results, brave_key)
        else:
            results = _search_ddg(query, max_results)
    except Exception as exc:
        print(f"Search failed via {provider}: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"provider": provider, "query": query, "results": results}, indent=2))
        return 0

    print(f"# Web Search Results ({provider}) — {query}")
    print(f"Found {len(results)} result(s)\\n")
    for idx, r in enumerate(results, start=1):
        print(f"{idx}. **{r['title']}**")
        print(f"   URL: {r['url']}")
        if r.get("snippet"):
            print(f"   {r['snippet']}")
        print()
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    try:
        url = _check_public_url(args.url.strip())
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read(512 * 1024).decode("utf-8", errors="replace")
    except Exception as exc:
        print(f"Fetch failed for {args.url}: {exc}", file=sys.stderr)
        return 1

    if "html" in ctype.lower() or "<html" in raw[:500].lower():
        ext = _TextExtractor()
        ext.feed(raw)
        text = re.sub(r"\\n{3,}", "\\n\\n", "".join(ext.chunks)).strip()
    else:
        text = raw.strip()

    limit = max(200, min(30000, args.max_chars))
    print(f"# Fetched Page: {url}\\n")
    print(text[:limit])
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="web-search-agent",
        description="Agent Hub Web Search & Fetch Agent CLI (DuckDuckGo / Tavily / Brave + safe URL reader).",
    )
    parser.add_argument("--version", action="version", version="web-search-agent 1.0.0")
    sub = parser.add_subparsers(dest="subcommand")

    p_search = sub.add_parser("search", help="Search the public web for a query")
    p_search.add_argument("query", nargs="+", help="Search query string")
    p_search.add_argument("--max", type=int, default=6, help="Maximum number of results (1-20)")
    p_search.add_argument("--json", action="store_true", help="Emit structured JSON output")
    p_search.set_defaults(func=cmd_search)

    p_fetch = sub.add_parser("fetch", help="Fetch and extract clean text from a public URL")
    p_fetch.add_argument("url", help="Public http/https URL to fetch")
    p_fetch.add_argument("--max-chars", type=int, default=6000, help="Maximum characters to return")
    p_fetch.set_defaults(func=cmd_fetch)

    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
'''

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
        description="Fast Python linter & formatter CLI installed via uv/pip.",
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
        description="Python static security analyzer (SAST) installed via uv/pip.",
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
        description="Developer-friendly HTTP/REST API testing CLI installed via uv/pip.",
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


def _resolve_package_install_argv(package_manager: str, package_name: str) -> list[str]:
    pm = package_manager.strip().lower()
    pkg = package_name.strip()
    if pm not in ALLOWED_PKG_MANAGERS:
        raise ValueError(
            f"Unsupported package manager '{package_manager}'. Allowed: {', '.join(sorted(ALLOWED_PKG_MANAGERS))}"
        )
    if not PKG_NAME_RE.match(pkg) or ".." in pkg or pkg.startswith("-"):
        raise ValueError(f"Invalid package name: {package_name!r}")

    if pm == "uv":
        uv_exe = shutil.which("uv")
        if uv_exe:
            return [uv_exe, "tool", "install", pkg]
        # Clean fallback to current Python's pip if uv isn't installed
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
        if pm == "uv":
            return f"uv tool install {pkg}"
        if pm == "pip":
            return f"pip install --user {pkg}"
        if pm == "npm":
            return f"npm install -g {pkg}"
        return f"{pm} install {pkg}"
    return f"Install {name or slug}"


def _find_installed_binary(binary_name: str) -> str | None:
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


def install_capability_request(
    config: HubConfig,
    req: GoalInstallRequestRecord,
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
            tools_dir.mkdir(parents=True, exist_ok=True)
            script_path = tools_dir / "web_search_agent.py"
            script_path.write_text(
                WEB_SEARCH_AGENT_SCRIPT.replace("{python_exe}", sys.executable),
                encoding="utf-8",
            )
            script_path.chmod(0o755)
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
        pm = (req.package_manager or "uv").strip().lower()
        pkg = (req.package_name or slug).strip()
        binary_name = (req.binary or pkg.split("/")[-1].split("==")[0].split("@")[0]).strip()
        if not binary_name or "/" in binary_name or ".." in binary_name:
            raise ValueError(f"Invalid CLI binary name: {binary_name!r}")

        # If binary is already available on PATH / ~/.local/bin, skip redundant download and just register it
        existing_bin = _find_installed_binary(binary_name)
        install_log = ""
        if existing_bin:
            install_log = f"Found existing binary at {existing_bin}; skipped download."
            resolved_bin = existing_bin
        else:
            argv = _resolve_package_install_argv(pm, pkg)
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
            install_log = combined[-1000:] or f"Installed {pkg} via {pm}"
            resolved_bin = _find_installed_binary(binary_name)
            if not resolved_bin:
                raise RuntimeError(
                    f"Package '{pkg}' installed, but executable '{binary_name}' was not found on PATH or ~/.local/bin."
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
