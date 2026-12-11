"""GitHub Repository Search, Preview, Hardened Local Clone, and Skill / MCP Agent Builder."""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from urllib.parse import quote

import httpx
import yaml

from agent_hub import __version__
from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.mcp_guard import pin_mcp_server_tools
from agent_hub.models import AssetInfo, GoalPlaybookStage, McpServerRecord, RepoInfo
from agent_hub.policy import (
    PolicyViolationError,
    _check_domains,
    enforce_policy_violations,
    load_policy,
)
from agent_hub.quarantine import (
    SAFE_GIT_BASE_FLAGS,
    compute_static_trust_score,
    scan_intake_directory,
    scan_text_for_risks,
)
from agent_hub.runner.mcp_client import discover_mcp_tools
from agent_hub.scanner import parse_frontmatter, stable_id, utc_now_iso

OWNER_REPO_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
GITHUB_URL_OR_SLUG_RE = re.compile(
    r"^(?:git@github\.com:|ssh://git@github\.com/|https?://(?:www\.)?github\.com/)?"
    r"([A-Za-z0-9_.-]{1,100})/([A-Za-z0-9_.-]{1,100}?)(?:\.git|/.*)?$",
    re.IGNORECASE,
)

SEARCH_STOPWORDS = {
    "a",
    "achieve",
    "agent",
    "an",
    "and",
    "app",
    "application",
    "based",
    "build",
    "can",
    "clone",
    "code",
    "create",
    "develop",
    "find",
    "for",
    "from",
    "get",
    "github",
    "goal",
    "good",
    "help",
    "how",
    "i",
    "implement",
    "in",
    "into",
    "is",
    "it",
    "library",
    "local",
    "locally",
    "look",
    "make",
    "me",
    "my",
    "need",
    "new",
    "of",
    "on",
    "open",
    "or",
    "our",
    "package",
    "please",
    "project",
    "repo",
    "repos",
    "repositories",
    "repository",
    "search",
    "source",
    "target",
    "that",
    "the",
    "this",
    "to",
    "tool",
    "tools",
    "use",
    "using",
    "want",
    "we",
    "which",
    "will",
    "with",
}

PRESERVE_TECH_TOKENS = {
    "mcp",
    "skill",
    "skills",
    "subagent",
    "cli",
    "ai",
    "go",
    "db",
    "ui",
    "qa",
    "ci",
    "cd",
    "pr",
    "s3",
    "k8s",
}

SearchMode = Literal["smart", "skills", "all"]
SearchSort = Literal["relevance", "stars", "updated"]
WrapperKind = Literal["auto", "skill", "mcp"]


def github_api_base_url() -> str:
    raw = os.environ.get("AGENT_HUB_GITHUB_API_URL", "").strip()
    return (raw or "https://api.github.com").rstrip("/")


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": f"Agent-Hub-Local/{__version__}",
    }
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def parse_owner_repo(raw: str) -> tuple[str, str] | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if ("://" in lower or lower.startswith("git@")) and "github.com" not in lower:
        return None
    m = GITHUB_URL_OR_SLUG_RE.match(cleaned)
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    if not OWNER_REPO_TOKEN_RE.match(owner) or not OWNER_REPO_TOKEN_RE.match(repo):
        return None
    if owner in (".", "..") or repo in (".", ".."):
        return None
    return owner, repo


def extract_github_search_keywords(raw_query: str, *, max_terms: int = 5) -> str:
    """Distill a natural-language goal or noisy search phrase into high-recall GitHub search keywords."""
    clean = " ".join(raw_query.strip().split())
    if not clean:
        return ""

    qualifiers: list[str] = []
    quoted: list[str] = []

    def _pull_quoted(m: re.Match[str]) -> str:
        phrase = m.group(0).strip()
        if len(phrase) > 2:
            quoted.append(phrase)
        return " "

    rem = re.sub(r'"[^"]+"', _pull_quoted, clean)
    raw_tokens = rem.split()
    word_tokens: list[str] = []
    for tok in raw_tokens:
        if ":" in tok and re.match(r"^(topic|language|user|org|repo|in|stars|pushed|license):.+", tok, re.I):
            qualifiers.append(tok)
            continue
        stripped = re.sub(r"^[^A-Za-z0-9#@+._-]+|[^A-Za-z0-9#+._-]+$", "", tok)
        if not stripped:
            continue
        low = stripped.lower()
        if low in PRESERVE_TECH_TOKENS:
            if low not in [w.lower() for w in word_tokens]:
                word_tokens.append(stripped)
            continue
        if low in SEARCH_STOPWORDS or len(low) < 2:
            continue
        if low not in [w.lower() for w in word_tokens]:
            word_tokens.append(stripped)

    if not word_tokens and not qualifiers and not quoted:
        fallback = [
            re.sub(r"[^A-Za-z0-9_.-]+", "", t)
            for t in clean.split()
            if len(re.sub(r"[^A-Za-z0-9_.-]+", "", t)) >= 2
        ]
        return " ".join(fallback[:max_terms])

    kept = [*quoted, *word_tokens[:max_terms], *qualifiers]
    return " ".join(kept).strip()


def _detect_skill_signals(item: dict[str, Any]) -> list[str]:
    signals: list[str] = []
    topics = [str(t).lower() for t in (item.get("topics") or []) if t]
    name_lower = str(item.get("name") or "").lower()
    desc_lower = str(item.get("description") or "").lower()

    is_mcp = (
        "mcp" in name_lower
        or "mcp-server" in name_lower
        or "model context protocol" in desc_lower
        or "mcp server" in desc_lower
        or any("mcp" in t or "modelcontextprotocol" in t for t in topics)
    )
    if is_mcp:
        signals.append("MCP server")
    if "skill.md" in desc_lower:
        signals.append("SKILL.md mentioned")
    if "skill" in name_lower or "skill" in desc_lower or any("skill" in t for t in topics):
        signals.append("skill repo")
    if "subagent" in name_lower or "subagent" in desc_lower or "agent" in name_lower:
        signals.append("agent repo")
    if "cli" in name_lower or "command-line" in desc_lower or "cli" in topics:
        signals.append("CLI tool")
    for t in topics:
        if any(k in t for k in ("skill", "agent", "claude", "mcp", "codex", "subagent")):
            tag = f"topic:{t}"
            if tag not in signals:
                signals.append(tag)
    return signals[:5]


def _infer_recommended_wrapper(item: dict[str, Any]) -> Literal["mcp", "skill"]:
    signals = [str(s).lower() for s in (item.get("skill_signals") or [])]
    name_l = str(item.get("name") or "").lower()
    desc_l = str(item.get("description") or "").lower()
    topics = [str(t).lower() for t in (item.get("topics") or [])]
    if (
        any("mcp" in s for s in signals)
        or "mcp" in name_l
        or "model context protocol" in desc_l
        or any("mcp" in t for t in topics)
    ):
        return "mcp"
    return "skill"


def _normalize_repo_item(
    item: dict[str, Any],
    *,
    local_slug_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    raw_owner = item.get("owner")
    owner_obj: dict[str, Any] = raw_owner if isinstance(raw_owner, dict) else {}
    raw_lic = item.get("license")
    lic_obj: dict[str, Any] = raw_lic if isinstance(raw_lic, dict) else {}
    desc = str(item.get("description") or "").strip()
    full_name = str(item.get("full_name") or "").strip()
    short_summary = desc[:280] if desc else f"GitHub repository {full_name}"
    signals = _detect_skill_signals(item)
    local_path = (local_slug_map or {}).get(full_name.lower())
    norm: dict[str, Any] = {
        "full_name": full_name,
        "name": str(item.get("name") or full_name.split("/")[-1]),
        "owner": str(owner_obj.get("login") or (full_name.split("/")[0] if "/" in full_name else "")),
        "owner_avatar_url": owner_obj.get("avatar_url"),
        "html_url": str(item.get("html_url") or f"https://github.com/{full_name}"),
        "clone_url": str(item.get("clone_url") or f"https://github.com/{full_name}.git"),
        "description": desc,
        "short_summary": short_summary,
        "stargazers_count": int(item.get("stargazers_count") or 0),
        "forks_count": int(item.get("forks_count") or 0),
        "language": item.get("language"),
        "topics": [str(t) for t in (item.get("topics") or []) if t],
        "default_branch": str(item.get("default_branch") or "main"),
        "updated_at": item.get("updated_at"),
        "archived": bool(item.get("archived", False)),
        "disabled": bool(item.get("disabled", False)),
        "license_spdx": lic_obj.get("spdx_id") if lic_obj else None,
        "skill_signals": signals,
        "already_cloned": bool(local_path),
        "local_repo_path": local_path,
    }
    norm["recommended_wrapper"] = _infer_recommended_wrapper(norm)
    return norm


def _collect_local_github_slug_map(
    config: HubConfig,
    repos: list[RepoInfo] | None = None,
) -> dict[str, str]:
    """Map lowercase 'owner/repo' -> local filesystem path for all already-cloned repositories."""
    slug_to_path: dict[str, str] = {}
    for r in repos or []:
        if r.git_remote:
            parsed = parse_owner_repo(r.git_remote)
            if parsed:
                slug_to_path[f"{parsed[0].lower()}/{parsed[1].lower()}"] = r.path
        if "--" in r.name:
            parts = r.name.split("--", 1)
            if len(parts) == 2 and parts[0] and parts[1]:
                slug_to_path.setdefault(f"{parts[0].lower()}/{parts[1].lower()}", r.path)

    if config.cloned_repos_dir.is_dir():
        try:
            for child in config.cloned_repos_dir.iterdir():
                if not child.is_dir() or child.name.startswith("."):
                    continue
                if "--" in child.name:
                    owner_p, repo_p = child.name.split("--", 1)
                    if owner_p and repo_p:
                        slug_to_path.setdefault(
                            f"{owner_p.lower()}/{repo_p.lower()}",
                            str(child.resolve()),
                        )
        except OSError:
            pass
    return slug_to_path


def find_local_repo_coverage(
    config: HubConfig,
    *,
    repos: list[RepoInfo],
    assets: list[AssetInfo],
    mcp_servers: list[McpServerRecord] | None = None,
    repo_slug: str | None = None,
    query: str | None = None,
) -> dict[str, Any] | None:
    """Check if an existing local repository, skill/subagent, or MCP server already covers a repo/query."""
    local_map = _collect_local_github_slug_map(config, repos)

    asset_by_slug: dict[str, AssetInfo] = {}
    asset_by_local_path: dict[str, AssetInfo] = {}
    for a in assets:
        if a.kind not in ("skill", "subagent", "cli-engine"):
            continue
        p = Path(a.path)
        md_file = (p / "SKILL.md") if (a.kind == "skill" and p.is_dir()) else (p if p.is_file() else None)
        if md_file and md_file.suffix.lower() == ".md":
            try:
                fm, _ = parse_frontmatter(md_file.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                fm = {}
            src_repo = str(fm.get("source_repo") or "").strip()
            if src_repo:
                parsed = parse_owner_repo(src_repo)
                if parsed:
                    asset_by_slug.setdefault(f"{parsed[0].lower()}/{parsed[1].lower()}", a)
            lrp = str(fm.get("local_repo_path") or "").strip()
            if lrp:
                asset_by_local_path.setdefault(lrp, a)

    mcp_by_slug: dict[str, McpServerRecord] = {}
    for srv in mcp_servers or []:
        if not srv.enabled:
            continue
        for m in re.finditer(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", srv.description or ""):
            parsed = parse_owner_repo(m.group(1))
            if parsed:
                mcp_by_slug.setdefault(f"{parsed[0].lower()}/{parsed[1].lower()}", srv)

    target_slug: str | None = None
    if repo_slug:
        parsed = parse_owner_repo(repo_slug)
        if parsed:
            target_slug = f"{parsed[0].lower()}/{parsed[1].lower()}"
    if not target_slug and query:
        parsed = parse_owner_repo(query)
        if parsed and "/" in query and " " not in query.strip():
            target_slug = f"{parsed[0].lower()}/{parsed[1].lower()}"

    if target_slug:
        local_path = local_map.get(target_slug)
        matched_asset = asset_by_slug.get(target_slug) or (
            asset_by_local_path.get(local_path) if local_path else None
        )
        matched_mcp = mcp_by_slug.get(target_slug)
        if local_path or matched_asset or matched_mcp:
            return {
                "repo_slug": target_slug,
                "local_repo_path": local_path,
                "asset": matched_asset,
                "mcp_server": matched_mcp,
            }

    if query:
        kw_str = extract_github_search_keywords(query, max_terms=4)
        kw_tokens = [t.lower() for t in kw_str.split() if ":" not in t and len(t) >= 3]
        if kw_tokens:
            for slug_key, lpath in local_map.items():
                matched_asset = asset_by_slug.get(slug_key) or asset_by_local_path.get(lpath)
                hay = f"{slug_key} {(matched_asset.name if matched_asset else '')} {(matched_asset.description if matched_asset else '')}".lower()
                if all(tok in hay for tok in kw_tokens):
                    return {
                        "repo_slug": slug_key,
                        "local_repo_path": lpath,
                        "asset": matched_asset,
                        "mcp_server": mcp_by_slug.get(slug_key),
                    }
            for r in repos:
                hay = f"{r.name} {' '.join(r.stack)} {' '.join(r.tags)} {r.readme_excerpt or ''}".lower()
                if len(kw_tokens) >= 2 and all(tok in hay for tok in kw_tokens):
                    repo_asset = next((a for a in assets if a.repo_id == r.id), None)
                    return {
                        "repo_slug": r.name,
                        "local_repo_path": r.path,
                        "asset": repo_asset,
                        "mcp_server": None,
                    }
    return None


def build_github_search_query(q: str, mode: SearchMode = "smart") -> str:
    keywords = extract_github_search_keywords(q)
    if mode == "all":
        return keywords or "stars:>100"
    if mode == "smart":
        if not keywords:
            return "topic:mcp OR topic:agent-skills OR topic:claude-skills stars:>10"
        return keywords
    if not keywords:
        return "topic:agent-skills OR topic:claude-skills OR topic:mcp"
    lower = keywords.lower()
    if any(w in lower for w in ("skill", "subagent", "agent-skills", "claude-skills", "mcp")):
        return keywords
    return f"{keywords} skill"


def _score_repo_candidate(item: dict[str, Any], keywords: str, mode: SearchMode) -> float:
    """Rank candidate repositories by keyword relevance, community stars, maintenance, and agent/MCP signals."""
    score = 0.0
    if item.get("disabled"):
        return -1000.0
    if item.get("archived"):
        score -= 35.0

    stars = max(0, int(item.get("stargazers_count") or 0))
    score += math.log10(stars + 1) * 14.0

    name_l = str(item.get("name") or "").lower()
    full_l = str(item.get("full_name") or "").lower()
    desc_l = str(item.get("description") or "").lower()
    topics_l = {str(t).lower() for t in (item.get("topics") or [])}

    kw_tokens = [
        t.lower().strip('"')
        for t in keywords.split()
        if ":" not in t and len(t.strip('"')) >= 2
    ]
    for tok in kw_tokens:
        if name_l == tok or full_l.endswith(f"/{tok}"):
            score += 32.0
        elif tok in name_l:
            score += 20.0
        if tok in topics_l or any(tok in tp for tp in topics_l):
            score += 14.0
        if tok in desc_l:
            score += 10.0

    signals = item.get("skill_signals") or []
    if signals:
        boost = 18.0 if mode == "skills" else 8.0
        score += min(24.0, len(signals) * boost)
    if desc_l and len(desc_l) >= 20:
        score += 5.0
    if item.get("license_spdx") and item.get("license_spdx") != "NOASSERTION":
        score += 3.0
    if item.get("already_cloned"):
        score += 6.0
    return score


async def search_github_skill_repos(
    config: HubConfig,
    *,
    q: str = "",
    mode: SearchMode = "smart",
    sort: SearchSort = "relevance",
    limit: int = 15,
    local_repos: list[RepoInfo] | None = None,
) -> dict[str, Any]:
    policy = load_policy(config)
    enforce_policy_violations(_check_domains(policy, ["github.com", "api.github.com"]))

    base = github_api_base_url()
    per_page = max(1, min(30, limit))
    direct_slug = parse_owner_repo(q) if ("/" in q.strip() and " " not in q.strip()) else None
    local_slug_map = _collect_local_github_slug_map(config, local_repos)

    keywords = extract_github_search_keywords(q)
    primary_query = build_github_search_query(q, mode)

    queries_to_run: list[str] = [primary_query]
    if mode == "smart" and keywords:
        low_kw = keywords.lower()
        if not any(w in low_kw for w in ("mcp", "skill", "agent")):
            queries_to_run.append(f"{keywords} mcp")

    items_by_key: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []
    total_count = 0
    rate_limit_detail: str | None = None
    http_err_code: int | None = None

    def _ingest_raw_items(raw_list: list[Any]) -> None:
        for raw_it in raw_list:
            if not isinstance(raw_it, dict):
                continue
            norm = _normalize_repo_item(raw_it, local_slug_map=local_slug_map)
            if norm.get("disabled"):
                continue
            key = norm["full_name"].lower()
            if key and key not in items_by_key:
                items_by_key[key] = norm
                ordered_keys.append(key)

    async with httpx.AsyncClient(headers=_github_headers(), timeout=15.0, follow_redirects=True) as client:
        if direct_slug is not None:
            owner, repo = direct_slug
            direct_resp = await client.get(f"{base}/repos/{owner}/{repo}")
            if direct_resp.status_code == 200:
                _ingest_raw_items([direct_resp.json()])
                total_count = len(items_by_key)

        def _make_params(query_str: str) -> dict[str, Any]:
            p: dict[str, Any] = {"q": query_str, "per_page": per_page}
            if sort in ("stars", "updated"):
                p["sort"] = sort
                p["order"] = "desc"
            elif not q.strip():
                p["sort"] = "stars"
                p["order"] = "desc"
            return p

        resps = await asyncio.gather(
            *[client.get(f"{base}/search/repositories", params=_make_params(qs)) for qs in queries_to_run]
        )
        for resp in resps:
            if resp.status_code in (403, 429):
                detail = "GitHub API rate limit reached. Set GITHUB_TOKEN or GH_TOKEN for higher limits."
                try:
                    msg = resp.json().get("message", "")
                    if msg:
                        detail = f"GitHub API rate limit / forbidden: {msg}"
                except Exception:
                    pass
                rate_limit_detail = detail
            elif resp.status_code >= 400:
                http_err_code = resp.status_code
            else:
                payload = resp.json()
                raw_items = payload.get("items") or []
                total_count = max(total_count, int(payload.get("total_count") or len(raw_items)))
                _ingest_raw_items(raw_items)

        if mode == "skills" and not items_by_key and keywords and primary_query != keywords and rate_limit_detail is None:
            fb_skill_resp = await client.get(f"{base}/search/repositories", params=_make_params(keywords))
            if fb_skill_resp.status_code == 200:
                fb_s_payload = fb_skill_resp.json()
                raw_s_fb = fb_s_payload.get("items") or []
                total_count = max(total_count, int(fb_s_payload.get("total_count") or len(raw_s_fb)))
                _ingest_raw_items(raw_s_fb)
                primary_query = keywords

        kw_parts = [t for t in keywords.split() if ":" not in t]
        if len(items_by_key) < 3 and len(kw_parts) >= 3 and rate_limit_detail is None:
            ranked_terms = sorted(kw_parts, key=len, reverse=True)[:2]
            broader_q = " ".join(ranked_terms)
            if broader_q and broader_q not in queries_to_run:
                fb_resp = await client.get(f"{base}/search/repositories", params=_make_params(broader_q))
                if fb_resp.status_code == 200:
                    fb_payload = fb_resp.json()
                    raw_fb = fb_payload.get("items") or []
                    total_count = max(total_count, int(fb_payload.get("total_count") or len(raw_fb)))
                    _ingest_raw_items(raw_fb)
                    primary_query = broader_q

    if not items_by_key:
        if rate_limit_detail:
            raise RuntimeError(rate_limit_detail)
        if http_err_code is not None:
            raise RuntimeError(f"GitHub search failed (HTTP {http_err_code})")

    all_items = [items_by_key[k] for k in ordered_keys]
    non_archived = [it for it in all_items if not it.get("archived")]
    if non_archived and direct_slug is None:
        all_items = non_archived

    if sort == "stars":
        all_items.sort(key=lambda x: int(x.get("stargazers_count") or 0), reverse=True)
    elif sort == "updated":
        all_items.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    else:
        direct_key = f"{direct_slug[0].lower()}/{direct_slug[1].lower()}" if direct_slug else None
        all_items.sort(
            key=lambda x: (
                10_000.0 if (direct_key and x["full_name"].lower() == direct_key) else 0.0
            ) + _score_repo_candidate(x, keywords or q, mode),
            reverse=True,
        )

    return {
        "query": q,
        "effective_query": primary_query,
        "keywords": keywords,
        "mode": mode,
        "total_count": max(total_count, len(all_items)),
        "items": all_items[:per_page],
    }


SAFE_SUPPORTING_EXTS = {
    ".md",
    ".txt",
    ".yaml",
    ".yml",
    ".json",
    ".toml",
    ".py",
    ".sh",
    ".js",
    ".ts",
    ".mjs",
}
SKIP_TREE_PARTS = {".git", "node_modules", "vendor", "dist", "build", "__pycache__", ".venv", "venv"}
BOILERPLATE_HEADING_RE = re.compile(
    r"^#+\s*(license|contribut|sponsor|donat|acknowledg|star\s+history|changelog|authors?)",
    re.IGNORECASE,
)


def validate_repo_relpath(raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/").lstrip("/")
    if not cleaned:
        raise ValueError("File path cannot be empty")
    norm = posixpath.normpath(cleaned)
    if norm in (".", "..") or norm.startswith("../") or "/../" in f"/{norm}/":
        raise ValueError(f"Invalid repository file path: {raw_path!r}")
    return norm


def _decode_github_content(payload: dict[str, Any]) -> str:
    raw_content = str(payload.get("content") or "")
    encoding = str(payload.get("encoding") or "").lower()
    if encoding == "base64" and raw_content:
        return base64.b64decode(raw_content).decode("utf-8", errors="replace")
    return raw_content


def extract_readme_excerpt(readme_text: str) -> str:
    for raw_ln in readme_text.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        if ln.startswith(("#", "[![", "![", "<", "```", "---", "|", ">")):
            continue
        clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", ln)
        clean = re.sub(r"[*_`]+", "", clean).strip()
        if len(clean) >= 16:
            return clean[:280]
    return ""


def _curate_readme_reference(readme_text: str, max_chars: int = 3400) -> str:
    if not readme_text.strip():
        return ""
    kept_lines: list[str] = []
    skip_section = False
    in_code_block = False
    total = 0
    for ln in readme_text.splitlines():
        stripped = ln.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
        if not in_code_block and stripped.startswith("#"):
            skip_section = bool(BOILERPLATE_HEADING_RE.match(stripped))
        if skip_section:
            continue
        if not in_code_block and stripped.startswith(("[![", "<img ", "<p align=")):
            continue
        kept_lines.append(ln)
        total += len(ln) + 1
        if total >= max_chars and not in_code_block:
            break
    return "\n".join(kept_lines).strip()[: max_chars + 200]


def synthesize_asset_markdown_from_repo(
    repo_info: dict[str, Any],
    readme_text: str,
    *,
    kind: Literal["skill", "subagent"] = "skill",
    custom_name: str | None = None,
    custom_description: str | None = None,
    local_repo_path: str | None = None,
    mcp_server_id: str | None = None,
    mcp_tools: list[dict[str, Any]] | None = None,
    repo_inspection: dict[str, Any] | None = None,
) -> str:
    name = (custom_name or str(repo_info.get("name") or "github-skill")).strip()
    summary = (
        custom_description
        or str(repo_info.get("short_summary") or "").strip()
        or extract_readme_excerpt(readme_text)
        or f"Workflows and guidance from {repo_info.get('full_name', name)}."
    ).strip()[:240]
    html_url = str(repo_info.get("html_url") or f"https://github.com/{repo_info.get('full_name', '')}")
    topics = [str(t) for t in (repo_info.get("topics") or []) if t]
    curated = _curate_readme_reference(readme_text)

    fm_dict: dict[str, Any] = {
        "name": name,
        "description": summary,
        "source_repo": html_url,
    }
    if local_repo_path:
        fm_dict["local_repo_path"] = local_repo_path
        fm_dict["wrapper_kind"] = "mcp" if mcp_server_id else "skill"
    if mcp_server_id:
        fm_dict["mcp_server_id"] = mcp_server_id

    fm_yaml = yaml.safe_dump(fm_dict, sort_keys=False, allow_unicode=True).strip()
    topics_line = f"\nTopics: {', '.join(topics)}\n" if topics else ""

    if kind == "subagent":
        body = (
            f"# {name} Subagent\n\n"
            f"You are a specialist subagent grounded in [{repo_info.get('full_name') or name}]({html_url}).\n"
            f"{topics_line}\n"
            "## Responsibilities\n"
            f"1. Apply the workflows, CLI conventions, and patterns documented for {name}.\n"
            "2. Verify commands, flags, and file paths before mutating the target workspace.\n"
            "3. Report concrete outputs, diffs, and verification steps clearly.\n"
        )
        if local_repo_path:
            body += (
                "\n## Local Cloned Repository\n\n"
                f"Cloned locally at `{local_repo_path}` (mounted read-only into your sandbox).\n"
            )
        if curated:
            body += f"\n## Repository Reference Guide\n\n{curated}\n"
        return f"---\n{fm_yaml}\n---\n\n{body.strip()}\n"

    body = (
        f"# {name}\n\n"
        f"Source repository: {html_url}\n"
        f"{topics_line}\n"
        "## When to Use\n\n"
        f"{summary}\n"
    )
    if local_repo_path:
        body += (
            "\n## Local Cloned Repository (Use From Target Repo)\n\n"
            f"- Local clone path (read-only mounted): `{local_repo_path}`\n"
            "- Inspect source modules, scripts, and examples directly under this path using `list_files`, `search_code`, or `read_file` while applying any required edits inside your target repository worktree.\n"
        )
        if repo_inspection:
            stack_list = repo_inspection.get("stack") or []
            entrypoints = repo_inspection.get("entrypoints") or []
            key_files = repo_inspection.get("key_files") or []
            if stack_list:
                body += f"- Detected stack: {', '.join(stack_list)}\n"
            if entrypoints:
                body += "- Detected entrypoints / scripts:\n" + "\n".join(f"  - `{ep}`" for ep in entrypoints[:10]) + "\n"
            if key_files:
                body += "- Key files in cloned repo:\n" + "\n".join(f"  - `{local_repo_path}/{kf}`" for kf in key_files[:14]) + "\n"

    if mcp_server_id and mcp_tools:
        tool_lines = [
            f"- `mcp__{t['name']}` (MCP server `{mcp_server_id}`): {t.get('description', '')}"
            for t in mcp_tools
        ]
        body += (
            "\n## Attached MCP Agent Tools\n\n"
            "Invoke these pinned MCP tools directly while working inside your target repository:\n"
            + "\n".join(tool_lines)
            + "\n"
        )

    if curated:
        body += f"\n## Reference & Workflow\n\n{curated}\n"
    return f"---\n{fm_yaml}\n---\n\n{body.strip()}\n"


def _discover_assets_in_tree(repo_name: str, tree_entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    blobs: list[tuple[str, int]] = []
    for entry in tree_entries:
        if not isinstance(entry, dict) or entry.get("type") != "blob":
            continue
        raw_path = str(entry.get("path") or "").strip()
        if not raw_path:
            continue
        parts = PurePosixPath(raw_path).parts
        if any(p in SKIP_TREE_PARTS for p in parts):
            continue
        blobs.append((raw_path, int(entry.get("size") or 0)))

    discovered: list[dict[str, Any]] = []
    for path_str, size in blobs:
        p = PurePosixPath(path_str)
        if p.name == "SKILL.md" and size <= 256_000:
            skill_dir = "" if str(p.parent) == "." else p.parent.as_posix()
            suggested_name = repo_name if not skill_dir else p.parent.name
            supporting: list[str] = []
            if skill_dir:
                prefix = f"{skill_dir}/"
                for sib_path, sib_size in blobs:
                    if sib_path == path_str or not sib_path.startswith(prefix):
                        continue
                    if sib_size <= 256_000 and PurePosixPath(sib_path).suffix.lower() in SAFE_SUPPORTING_EXTS:
                        supporting.append(sib_path)
                    if len(supporting) >= 24:
                        break
            else:
                for sib_path, sib_size in blobs:
                    if sib_path in (path_str, "README.md", "readme.md"):
                        continue
                    sib_parts = PurePosixPath(sib_path).parts
                    if (
                        len(sib_parts) >= 2
                        and sib_parts[0] in ("references", "templates", "scripts", "assets")
                        and sib_size <= 256_000
                        and PurePosixPath(sib_path).suffix.lower() in SAFE_SUPPORTING_EXTS
                    ):
                        supporting.append(sib_path)
                    if len(supporting) >= 24:
                        break
            discovered.append({
                "kind": "skill",
                "path": path_str,
                "skill_dir": skill_dir,
                "suggested_name": suggested_name,
                "supporting_files": supporting,
            })
        elif (
            p.suffix.lower() == ".md"
            and p.name.upper() not in ("README.MD", "SKILL.MD", "AGENTS.MD", "CLAUDE.MD", "GEMINI.MD")
            and len(p.parts) >= 2
            and (
                ".claude/agents/" in f"/{path_str}"
                or ".agents/agents/" in f"/{path_str}"
                or p.parts[0] == "agents"
            )
            and size <= 256_000
        ):
            discovered.append({
                "kind": "subagent",
                "path": path_str,
                "skill_dir": "",
                "suggested_name": p.stem,
                "supporting_files": [],
            })
    return discovered[:40]


async def fetch_github_repo_file(
    config: HubConfig,
    *,
    repo: str,
    path: str,
    ref: str | None = None,
) -> dict[str, Any]:
    policy = load_policy(config)
    enforce_policy_violations(_check_domains(policy, ["github.com", "api.github.com"]))
    parsed = parse_owner_repo(repo)
    if parsed is None:
        raise ValueError(f"Invalid GitHub repository '{repo}'. Expected 'owner/repo'.")
    owner, repo_name = parsed
    safe_path = validate_repo_relpath(path)
    encoded_path = "/".join(quote(seg, safe="") for seg in safe_path.split("/"))
    base = github_api_base_url()
    params = {"ref": ref} if ref else None

    async with httpx.AsyncClient(headers=_github_headers(), timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(f"{base}/repos/{owner}/{repo_name}/contents/{encoded_path}", params=params)
        if resp.status_code == 404:
            raise FileNotFoundError(f"File '{safe_path}' not found in {owner}/{repo_name}")
        if resp.status_code >= 400:
            raise RuntimeError(f"GitHub file fetch failed (HTTP {resp.status_code})")
        payload = resp.json()
        if not isinstance(payload, dict) or payload.get("type") not in (None, "file"):
            raise ValueError(f"Path '{safe_path}' is not a regular file")
        content = _decode_github_content(payload)

    findings = scan_text_for_risks(content, relpath=safe_path, is_doc_or_schema=True)
    score, rec = compute_static_trust_score(findings)
    return {
        "repo": f"{owner}/{repo_name}",
        "path": safe_path,
        "content": content,
        "security": {
            "trust_score": score,
            "recommended_tier": rec,
            "findings": findings,
        },
    }


async def preview_github_skill_repo(
    config: HubConfig,
    *,
    repo: str,
    local_repos: list[RepoInfo] | None = None,
) -> dict[str, Any]:
    policy = load_policy(config)
    enforce_policy_violations(_check_domains(policy, ["github.com", "api.github.com"]))
    parsed = parse_owner_repo(repo)
    if parsed is None:
        raise ValueError(f"Invalid GitHub repository '{repo}'. Expected 'owner/repo' or GitHub URL.")
    owner, repo_name = parsed
    base = github_api_base_url()
    local_slug_map = _collect_local_github_slug_map(config, local_repos)

    async with httpx.AsyncClient(headers=_github_headers(), timeout=15.0, follow_redirects=True) as client:
        repo_resp, readme_resp = await asyncio.gather(
            client.get(f"{base}/repos/{owner}/{repo_name}"),
            client.get(f"{base}/repos/{owner}/{repo_name}/readme"),
        )
        if repo_resp.status_code == 404:
            raise FileNotFoundError(f"GitHub repository '{owner}/{repo_name}' not found")
        if repo_resp.status_code in (403, 429):
            raise RuntimeError("GitHub API rate limit reached. Set GITHUB_TOKEN or GH_TOKEN for higher limits.")
        if repo_resp.status_code >= 400:
            raise RuntimeError(f"GitHub repository lookup failed (HTTP {repo_resp.status_code})")

        repo_info = _normalize_repo_item(repo_resp.json(), local_slug_map=local_slug_map)
        readme_text = ""
        if readme_resp.status_code == 200:
            readme_payload = readme_resp.json()
            if isinstance(readme_payload, dict):
                readme_text = _decode_github_content(readme_payload)

        branch = repo_info["default_branch"] or "main"
        tree_resp = await client.get(
            f"{base}/repos/{owner}/{repo_name}/git/trees/{quote(branch, safe='')}",
            params={"recursive": "1"},
        )
        tree_entries: list[dict[str, Any]] = []
        if tree_resp.status_code == 200:
            tree_payload = tree_resp.json()
            if isinstance(tree_payload, dict) and isinstance(tree_payload.get("tree"), list):
                tree_entries = tree_payload["tree"]

    excerpt = extract_readme_excerpt(readme_text)
    if not repo_info["description"] and excerpt:
        repo_info["short_summary"] = excerpt

    discovered = _discover_assets_in_tree(repo_info["name"], tree_entries)
    findings = scan_text_for_risks(readme_text, relpath="README.md", is_doc_or_schema=True) if readme_text else []
    trust_score, recommended_tier = compute_static_trust_score(findings)
    target_clone_dir = str((config.cloned_repos_dir / f"{owner.lower()}--{repo_name.lower()}").resolve())

    return {
        "repo": repo_info,
        "readme": readme_text[:40_000],
        "readme_excerpt": excerpt,
        "discovered_assets": discovered,
        "target_clone_path": repo_info.get("local_repo_path") or target_clone_dir,
        "synthesized_skill_md": synthesize_asset_markdown_from_repo(repo_info, readme_text, kind="skill"),
        "synthesized_subagent_md": synthesize_asset_markdown_from_repo(repo_info, readme_text, kind="subagent"),
        "security": {
            "trust_score": trust_score,
            "recommended_tier": recommended_tier,
            "findings": findings,
        },
    }


SLUG_CLEAN_RE = re.compile(r"[^a-z0-9-]+")


class SecurityRiskError(ValueError):
    """Raised when static Zero-Trust vetting finds critical risks in a GitHub skill/agent/repo."""

    def __init__(self, message: str, *, findings: list[dict[str, Any]], trust_score: int) -> None:
        super().__init__(message)
        self.findings = findings
        self.trust_score = trust_score


def _safe_slug(raw: str) -> str:
    cleaned = SLUG_CLEAN_RE.sub("-", raw.strip().lower()).strip("-")
    return (cleaned[:64].rstrip("-")) or "github-skill"


def _apply_frontmatter_overrides(
    markdown_text: str,
    *,
    custom_name: str | None,
    custom_description: str | None,
    source_url: str,
    extra_frontmatter: dict[str, Any] | None = None,
) -> str:
    fm, body = parse_frontmatter(markdown_text)
    if not fm and not custom_name and not custom_description and not extra_frontmatter:
        return markdown_text if markdown_text.endswith("\n") else f"{markdown_text}\n"
    updated_fm = dict(fm)
    if custom_name and custom_name.strip():
        updated_fm["name"] = custom_name.strip()
    if custom_description and custom_description.strip():
        updated_fm["description"] = custom_description.strip()
    updated_fm.setdefault("source_repo", source_url)
    for k, v in (extra_frontmatter or {}).items():
        if v is not None:
            updated_fm[k] = v
    fm_yaml = yaml.safe_dump(updated_fm, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm_yaml}\n---\n\n{body.strip()}\n"


async def import_github_skill_or_agent(
    config: HubConfig,
    *,
    repo: str,
    kind: Literal["skill", "subagent"] = "skill",
    source_mode: Literal["native", "synthesize"] = "synthesize",
    source_path: str | None = None,
    supporting_files: list[str] | None = None,
    name: str | None = None,
    description: str | None = None,
    content_md: str | None = None,
    overwrite: bool = False,
    allow_risky: bool = False,
) -> dict[str, Any]:
    policy = load_policy(config)
    enforce_policy_violations(_check_domains(policy, ["github.com", "api.github.com"]))
    if policy.enabled and policy.forbid_unvetted_installs:
        raise PolicyViolationError([
            "Importing unvetted third-party GitHub skills/agents is forbidden by active policy."
        ])

    parsed = parse_owner_repo(repo)
    if parsed is None:
        raise ValueError(f"Invalid GitHub repository '{repo}'. Expected 'owner/repo' or GitHub URL.")
    owner, repo_name = parsed
    source_url = f"https://github.com/{owner}/{repo_name}"
    base = github_api_base_url()

    extra_files_to_write: list[tuple[str, str]] = []
    all_findings: list[dict[str, Any]] = []

    async with httpx.AsyncClient(headers=_github_headers(), timeout=15.0, follow_redirects=True) as client:
        repo_resp = await client.get(f"{base}/repos/{owner}/{repo_name}")
        if repo_resp.status_code == 404:
            raise FileNotFoundError(f"GitHub repository '{owner}/{repo_name}' not found")
        if repo_resp.status_code in (403, 429):
            raise RuntimeError("GitHub API rate limit reached. Set GITHUB_TOKEN or GH_TOKEN for higher limits.")
        if repo_resp.status_code >= 400:
            raise RuntimeError(f"GitHub repository lookup failed (HTTP {repo_resp.status_code})")
        repo_info = _normalize_repo_item(repo_resp.json())
        branch = repo_info["default_branch"] or "main"

        if source_mode == "native":
            if not source_path or not source_path.strip():
                raise ValueError("source_path is required when source_mode='native'")
            safe_src = validate_repo_relpath(source_path)
            src_posix = PurePosixPath(safe_src)
            skill_dir_prefix = "" if str(src_posix.parent) == "." else f"{src_posix.parent.as_posix()}/"

            if content_md and content_md.strip():
                primary_md = content_md.strip() + "\n"
            else:
                enc_src = "/".join(quote(seg, safe="") for seg in safe_src.split("/"))
                f_resp = await client.get(
                    f"{base}/repos/{owner}/{repo_name}/contents/{enc_src}",
                    params={"ref": branch},
                )
                if f_resp.status_code == 404:
                    raise FileNotFoundError(f"File '{safe_src}' not found in {owner}/{repo_name}")
                if f_resp.status_code >= 400:
                    raise RuntimeError(f"GitHub file fetch failed (HTTP {f_resp.status_code})")
                primary_md = _decode_github_content(f_resp.json())

            primary_md = _apply_frontmatter_overrides(
                primary_md,
                custom_name=name,
                custom_description=description,
                source_url=source_url,
            )
            fm, _ = parse_frontmatter(primary_md)
            inferred_name = (
                (name or "").strip()
                or str(fm.get("name") or "").strip()
                or (src_posix.parent.name if skill_dir_prefix else repo_name)
                or src_posix.stem
            )

            resolved_supporting = supporting_files
            if kind == "skill" and resolved_supporting is None:
                tree_resp = await client.get(
                    f"{base}/repos/{owner}/{repo_name}/git/trees/{quote(branch, safe='')}",
                    params={"recursive": "1"},
                )
                if tree_resp.status_code == 200:
                    tree_payload = tree_resp.json()
                    if isinstance(tree_payload, dict) and isinstance(tree_payload.get("tree"), list):
                        for d_item in _discover_assets_in_tree(repo_info["name"], tree_payload["tree"]):
                            if d_item["kind"] == "skill" and d_item["path"] == safe_src:
                                resolved_supporting = list(d_item["supporting_files"])
                                break

            if kind == "skill" and resolved_supporting:
                supporting_files = resolved_supporting
                valid_sup: list[tuple[str, str]] = []
                for raw_sup in supporting_files[:24]:
                    safe_sup = validate_repo_relpath(raw_sup)
                    if safe_sup == safe_src:
                        continue
                    if PurePosixPath(safe_sup).suffix.lower() not in SAFE_SUPPORTING_EXTS:
                        continue
                    if skill_dir_prefix:
                        if not safe_sup.startswith(skill_dir_prefix):
                            continue
                        rel_inside = safe_sup[len(skill_dir_prefix) :]
                    else:
                        sup_parts = PurePosixPath(safe_sup).parts
                        if len(sup_parts) < 2 or sup_parts[0] not in ("references", "templates", "scripts", "assets"):
                            continue
                        rel_inside = safe_sup
                    valid_sup.append((safe_sup, validate_repo_relpath(rel_inside)))

                if valid_sup:
                    sup_resps = await asyncio.gather(*[
                        client.get(
                            f"{base}/repos/{owner}/{repo_name}/contents/{'/'.join(quote(s, safe='') for s in full_p.split('/'))}",
                            params={"ref": branch},
                        )
                        for full_p, _ in valid_sup
                    ])
                    for (full_p, rel_inside), s_resp in zip(valid_sup, sup_resps, strict=False):
                        if s_resp.status_code == 200:
                            sup_payload = s_resp.json()
                            if isinstance(sup_payload, dict):
                                sup_text = _decode_github_content(sup_payload)
                                extra_files_to_write.append((rel_inside, sup_text))
                                is_doc = PurePosixPath(rel_inside).suffix.lower() in (".md", ".json", ".yaml", ".yml")
                                all_findings.extend(
                                    scan_text_for_risks(sup_text, relpath=full_p, is_doc_or_schema=is_doc)
                                )
        else:
            readme_text = ""
            if not (content_md and content_md.strip()):
                readme_resp = await client.get(f"{base}/repos/{owner}/{repo_name}/readme")
                if readme_resp.status_code == 200:
                    readme_payload = readme_resp.json()
                    if isinstance(readme_payload, dict):
                        readme_text = _decode_github_content(readme_payload)
                excerpt = extract_readme_excerpt(readme_text)
                if not repo_info["description"] and excerpt:
                    repo_info["short_summary"] = excerpt
                primary_md = synthesize_asset_markdown_from_repo(
                    repo_info,
                    readme_text,
                    kind=kind,
                    custom_name=name,
                    custom_description=description,
                )
            else:
                primary_md = _apply_frontmatter_overrides(
                    content_md.strip() + "\n",
                    custom_name=name,
                    custom_description=description,
                    source_url=source_url,
                )
            fm, _ = parse_frontmatter(primary_md)
            inferred_name = (name or "").strip() or str(fm.get("name") or "").strip() or repo_name

    entry_label = "SKILL.md" if kind == "skill" else f"{_safe_slug(inferred_name)}.md"
    all_findings = scan_text_for_risks(primary_md, relpath=entry_label, is_doc_or_schema=True) + all_findings
    trust_score, recommended_tier = compute_static_trust_score(all_findings)
    critical_findings = [f for f in all_findings if str(f.get("severity")).lower() == "critical"]
    if critical_findings and not allow_risky:
        first_msg = critical_findings[0].get("message", "Critical prompt-injection or supply-chain pattern detected")
        raise SecurityRiskError(
            f"Blocked import due to {len(critical_findings)} critical security finding(s): {first_msg}. Review findings or pass allow_risky=true.",
            findings=all_findings,
            trust_score=trust_score,
        )

    config.ensure_dirs()
    slug = _safe_slug(inferred_name)
    files_written: list[str] = []

    if kind == "skill":
        skills_root = (config.config_dir / "skills").resolve()
        skills_root.mkdir(parents=True, exist_ok=True)
        skill_dir = (skills_root / slug).resolve()
        if skills_root not in skill_dir.parents:
            raise ValueError("Invalid skill target directory")
        entry_file = skill_dir / "SKILL.md"
        if entry_file.exists() and not overwrite:
            raise FileExistsError(
                f"Skill '{slug}' already exists in Library ({entry_file}). Choose a different name or enable overwrite."
            )
        skill_dir.mkdir(parents=True, exist_ok=True)
        entry_file.write_text(primary_md, encoding="utf-8")
        files_written.append(str(entry_file))
        for rel_inside, sup_text in extra_files_to_write:
            dest_sup = (skill_dir / rel_inside).resolve()
            if skill_dir not in dest_sup.parents:
                raise ValueError(f"Invalid supporting file destination: {rel_inside}")
            dest_sup.parent.mkdir(parents=True, exist_ok=True)
            dest_sup.write_text(sup_text, encoding="utf-8")
            files_written.append(str(dest_sup))
        saved_path = str(skill_dir)
        asset_id = stable_id("skill", str(skill_dir))
    else:
        agents_root = (config.config_dir / "agents").resolve()
        agents_root.mkdir(parents=True, exist_ok=True)
        dest_agent = (agents_root / f"{slug}.md").resolve()
        if agents_root not in dest_agent.parents:
            raise ValueError("Invalid subagent target path")
        if dest_agent.exists() and not overwrite:
            raise FileExistsError(
                f"Subagent '{slug}' already exists in Library ({dest_agent}). Choose a different name or enable overwrite."
            )
        dest_agent.write_text(primary_md, encoding="utf-8")
        files_written.append(str(dest_agent))
        saved_path = str(dest_agent)
        asset_id = stable_id("subagent", str(dest_agent))

    return {
        "asset_id": asset_id,
        "saved_path": saved_path,
        "files_written": files_written,
        "source_repo": f"{owner}/{repo_name}",
        "security": {
            "trust_score": trust_score,
            "recommended_tier": recommended_tier,
            "findings": all_findings,
        },
    }


# ---------------------------------------------------------------------------
# Hardened Local Clone (<data_dir>/repos/<owner>--<repo>) & Skill / MCP Builder
# ---------------------------------------------------------------------------

def _inspect_cloned_repo(repo_dir: Path, owner: str, repo_name: str) -> dict[str, Any]:
    """Inspect a locally cloned repository to extract README, stack, entrypoints, native skills, and MCP signals."""
    readme_text = ""
    for rname in ("README.md", "readme.md", "README.rst", "README.txt", "README"):
        rp = repo_dir / rname
        if rp.is_file():
            try:
                readme_text = rp.read_text(encoding="utf-8", errors="replace")[:40_000]
            except OSError:
                pass
            break

    stack: list[str] = []
    entrypoints: list[str] = []
    is_mcp_candidate = "mcp" in repo_name.lower() or "model context protocol" in readme_text.lower()
    native_mcp_script: Path | None = None
    description = extract_readme_excerpt(readme_text)

    pyproject = repo_dir / "pyproject.toml"
    if pyproject.is_file():
        stack.append("python")
        try:
            pdata = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            proj = pdata.get("project") if isinstance(pdata, dict) else None
            if isinstance(proj, dict):
                if proj.get("description") and not description:
                    description = str(proj["description"])[:240]
                deps_str = " ".join(str(d).lower() for d in (proj.get("dependencies") or []))
                if "mcp" in deps_str or "fastmcp" in deps_str:
                    is_mcp_candidate = True
                scripts = proj.get("scripts")
                if isinstance(scripts, dict):
                    for s_name, s_target in scripts.items():
                        entrypoints.append(f"python-script: {s_name} -> {s_target}")
        except Exception:
            pass

    pkg_json = repo_dir / "package.json"
    if pkg_json.is_file():
        stack.append("node")
        try:
            jdata = json.loads(pkg_json.read_text(encoding="utf-8"))
            if isinstance(jdata, dict):
                if jdata.get("description") and not description:
                    description = str(jdata["description"])[:240]
                all_deps = {
                    **(jdata.get("dependencies") or {}),
                    **(jdata.get("devDependencies") or {}),
                }
                if any("modelcontextprotocol" in k.lower() or "mcp" in k.lower() for k in all_deps):
                    is_mcp_candidate = True
                raw_bin = jdata.get("bin")
                if isinstance(raw_bin, str):
                    entrypoints.append(f"node-bin: {raw_bin}")
                elif isinstance(raw_bin, dict):
                    for b_name, b_target in raw_bin.items():
                        entrypoints.append(f"node-bin: {b_name} -> {b_target}")
        except Exception:
            pass

    if (repo_dir / "Cargo.toml").is_file():
        stack.append("rust")
    if (repo_dir / "go.mod").is_file():
        stack.append("go")
    if (repo_dir / "mcp.json").is_file() or (repo_dir / ".mcp.json").is_file():
        is_mcp_candidate = True

    key_files: list[str] = []
    native_skills: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(repo_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_TREE_PARTS and not d.startswith(".git"))
        dp = Path(dirpath)
        for fn in sorted(filenames):
            fp = dp / fn
            rel = fp.relative_to(repo_dir).as_posix()
            if fn == "SKILL.md":
                native_skills.append(fp)
            if fn in ("mcp_server.py", "server.py") and native_mcp_script is None:
                try:
                    txt = fp.read_text(encoding="utf-8", errors="ignore")[:16_000]
                    if "tools/list" in txt or "FastMCP" in txt or "mcp.server" in txt:
                        is_mcp_candidate = True
                        if "jsonrpc" in txt and "tools/list" in txt:
                            native_mcp_script = fp
                except OSError:
                    pass
            if len(key_files) < 25 and PurePosixPath(rel).suffix.lower() in {".py", ".ts", ".js", ".rs", ".go", ".sh", ".toml", ".json", ".md"}:
                key_files.append(rel)

    return {
        "owner": owner,
        "repo_name": repo_name,
        "full_name": f"{owner}/{repo_name}",
        "description": description or f"Cloned repository {owner}/{repo_name}",
        "readme_text": readme_text,
        "stack": stack,
        "entrypoints": entrypoints,
        "key_files": key_files,
        "native_skills": native_skills,
        "is_mcp_candidate": is_mcp_candidate,
        "native_mcp_script": native_mcp_script,
    }


# Canonical Spec-Driven Development / workflow stages recognized automatically in repos like github/spec-kit
_SDD_STAGE_PATTERNS: list[tuple[str, str, tuple[str, ...], list[str], bool, str, list[str]]] = [
    (
        "constitution",
        "Establish Project Constitution",
        ("constitution",),
        [".specify/memory/constitution.md", ".specify/constitution.md", "constitution.md", "CONSTITUTION.md"],
        True,
        "Create `.specify/memory/constitution.md` in the target repository establishing project principles, code/test standards, and guardrails using {name} for: {{goal_prompt}}",
        ["Modify file .specify/memory/constitution.md with project principles and engineering guardrails"],
    ),
    (
        "specify",
        "Write Functional Specification",
        ("specify", "spec-template", "spec.md", "specification"),
        [],
        True,
        "Create `.specify/specs/spec.md` in the target repository with clear user stories, functional requirements, CLI/API contract, and edge cases using {name} for: {{goal_prompt}}",
        ["Modify file .specify/specs/spec.md with concrete functional specification and edge cases"],
    ),
    (
        "plan",
        "Design Technical Implementation Plan",
        ("plan", "plan-template"),
        [],
        True,
        "Create `.specify/specs/plan.md` in the target repository translating `.specify/specs/spec.md` into a concrete file-level architecture and verification plan using {name} for: {{goal_prompt}}",
        ["Modify file .specify/specs/plan.md with file-level technical implementation plan"],
    ),
    (
        "tasks",
        "Break Down Actionable Tasks",
        ("tasks", "tasks-template", "checklist"),
        [],
        True,
        "Create `.specify/specs/tasks.md` in the target repository breaking `.specify/specs/plan.md` into an ordered, verifiable implementation and test checklist using {name} for: {{goal_prompt}}",
        ["Modify file .specify/specs/tasks.md with ordered implementation and test tasks"],
    ),
    (
        "implement",
        "Implement & Verify Changes",
        ("implement", "execute", "verify"),
        [],
        True,
        "Implement all tasks from `.specify/specs/tasks.md` directly in the target repository's source files and unit tests, then run the test suite to confirm all checks pass using {name} for: {{goal_prompt}}",
        ["Modify file(s) implementing the requested feature and unit tests", "Zero errors in test verification"],
    ),
]


def extract_playbook_stages_from_repo(
    repo_dir: Path,
    info: dict[str, Any],
    *,
    playbook_name: str | None = None,
) -> tuple[list[GoalPlaybookStage], str]:
    """Deterministically extract ordered Goal Playbook workflow stages from a cloned repository.

    Recognizes Spec-Driven Development kits (like github/spec-kit with templates/commands/prompts
    for constitution -> specify -> plan -> tasks -> implement) as well as generic multi-step prompt
    or skill repositories.
    """
    cap_name = (playbook_name or info.get("repo_name") or "playbook").strip()
    slug = _safe_slug(cap_name)
    readme_low = str(info.get("readme_text") or "").lower()

    # Collect prompt/command/template markdown filenames from the repo tree
    workflow_files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(repo_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_TREE_PARTS and not d.startswith(".git"))
        dp = Path(dirpath)
        for fn in sorted(filenames):
            if not fn.lower().endswith(".md"):
                continue
            rel = (dp / fn).relative_to(repo_dir).as_posix()
            rel_low = rel.lower()
            if any(
                seg in rel_low
                for seg in ("templates/", "commands/", "prompts/", "workflows/", ".specify/", "spec-kit", "speckit")
            ):
                workflow_files.append(rel)

    files_blob = " ".join(workflow_files).lower()
    stages: list[GoalPlaybookStage] = []

    # 1. Detect Spec-Driven Development stages (e.g. github/spec-kit)
    matched_sdd = 0
    for st_id, st_title, tokens, skip_markers, edits, obj_tpl, st_criteria in _SDD_STAGE_PATTERNS:
        hit_file = any(tok in files_blob for tok in tokens)
        hit_readme = any(
            (f"/{tok}" in readme_low or f"speckit.{tok}" in readme_low or ("spec-kit" in readme_low and tok in readme_low))
            for tok in tokens
        )
        if hit_file or hit_readme:
            matched_sdd += 1
            matching_paths = [p for p in workflow_files if any(tok in p.lower() for tok in tokens)][:3]
            ref_note = f" Reference templates: {', '.join(matching_paths)}." if matching_paths else ""
            stages.append(
                GoalPlaybookStage(
                    id=st_id,
                    title=st_title,
                    objective_template=obj_tpl.replace("{name}", cap_name) + ref_note,
                    anchor=f"playbook:{slug}:{st_id}",
                    run_mode="agent",
                    allow_edits=edits,
                    skip_if_exists=list(skip_markers),
                    depends_on_prev=len(stages) > 0,
                    acceptance_criteria=list(st_criteria),
                )
            )

    # Require >= 2 SDD stage hits to treat as a structured SDD pipeline; otherwise inspect generic prompts
    if matched_sdd < 2:
        stages = []
        cmd_files = [
            p for p in workflow_files
            if any(seg in p.lower() for seg in ("commands/", "prompts/", "workflows/"))
        ][:5]
        for idx, rel in enumerate(cmd_files):
            stem = Path(rel).stem.replace(".prompt", "").replace("_", "-").strip("-") or f"stage-{idx + 1}"
            pretty = stem.replace("-", " ").title()
            stages.append(
                GoalPlaybookStage(
                    id=_safe_slug(stem)[:32],
                    title=pretty,
                    objective_template=f"Execute workflow stage '{pretty}' from `{rel}` in {cap_name} for: {{{{goal_prompt}}}}",
                    anchor=f"playbook:{slug}:{_safe_slug(stem)[:24]}",
                    run_mode="agent",
                    allow_edits=True,
                    depends_on_prev=idx > 0,
                    acceptance_criteria=[f"Stage '{pretty}' completed cleanly"],
                )
            )

    if not stages:
        stages = [
            GoalPlaybookStage(
                id="execute",
                title=f"Execute with {cap_name}",
                objective_template=f"Apply the {cap_name} capability and guidelines to accomplish: {{{{goal_prompt}}}}",
                anchor=f"playbook:{slug}:execute",
                run_mode="agent",
                allow_edits=True,
                depends_on_prev=False,
                acceptance_criteria=[f"Objective completed using {cap_name} methodology"],
            ),
            GoalPlaybookStage(
                id="verify",
                title="Verify Outcome & Quality Checks",
                objective_template=f"Verify all outputs, tests, and checks against {cap_name} standards for: {{{{goal_prompt}}}}",
                anchor=f"playbook:{slug}:verify",
                run_mode="agent",
                allow_edits=False,
                depends_on_prev=True,
                acceptance_criteria=["All verification checks pass with zero unresolved errors"],
            ),
        ]

    stage_names = " -> ".join(s.title for s in stages)
    instructions = (
        f"Follow the '{cap_name}' ({info.get('full_name') or cap_name}) methodology across these ordered stages: "
        f"{stage_names}. Ground every step in the cloned repository at `{repo_dir}`."
    )
    return stages, instructions


def _render_repo_mcp_wrapper_script(
    *,
    repo_full_name: str,
    local_repo_path: Path,
    overview_text: str,
) -> str:
    """Generate a self-contained, path-jailed Python 3.12 stdio MCP server grounded in `local_repo_path`."""
    repo_str = json.dumps(str(local_repo_path.resolve()))
    full_str = json.dumps(repo_full_name)
    overview_str = json.dumps(overview_text[:8000])
    return f'''#!/usr/bin/env python3
"""Auto-generated Agent Hub stdio MCP wrapper grounded in cloned repository {repo_full_name}."""
from __future__ import annotations

import fnmatch
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path({repo_str}).resolve()
REPO_NAME = {full_str}
OVERVIEW_TEXT = {overview_str}
SKIP_DIRS = {{".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}}

TOOLS = [
    {{
        "name": "repo_overview",
        "description": f"Return architecture overview, detected entrypoints, and curated usage guide for {{REPO_NAME}} ({{REPO_ROOT}}).",
        "inputSchema": {{"type": "object", "properties": {{}}}},
    }},
    {{
        "name": "search_repo",
        "description": f"Search source files and examples inside {{REPO_NAME}} for a keyword or symbol.",
        "inputSchema": {{
            "type": "object",
            "properties": {{
                "query": {{"type": "string", "description": "Case-insensitive substring to search for."}},
                "file_glob": {{"type": "string", "description": "Optional filename glob (e.g. '*.py')."}},
            }},
            "required": ["query"],
        }},
    }},
    {{
        "name": "read_repo_file",
        "description": f"Read line-numbered source or reference file inside {{REPO_NAME}}.",
        "inputSchema": {{
            "type": "object",
            "properties": {{
                "path": {{"type": "string", "description": "Relative path inside the cloned repository."}},
                "start_line": {{"type": "integer", "description": "1-indexed start line (optional)."}},
                "end_line": {{"type": "integer", "description": "1-indexed end line (optional)."}},
            }},
            "required": ["path"],
        }},
    }},
]


def _safe_path(rel: str) -> Path:
    cleaned = (rel or "").strip().lstrip("/")
    target = (REPO_ROOT / cleaned).resolve()
    target.relative_to(REPO_ROOT)
    return target


def _call_tool(name: str, args: dict[str, Any]) -> tuple[str, bool]:
    if name == "repo_overview":
        files: list[str] = []
        if REPO_ROOT.is_dir():
            for dp, dns, fns in os.walk(REPO_ROOT):
                dns[:] = sorted(d for d in dns if d not in SKIP_DIRS)
                for fn in sorted(fns):
                    files.append((Path(dp) / fn).relative_to(REPO_ROOT).as_posix())
                    if len(files) >= 60:
                        break
                if len(files) >= 60:
                    break
        listing = "\\n".join(f"- {{f}}" for f in files)
        return f"Repository: {{REPO_NAME}}\\nLocal Path: {{REPO_ROOT}}\\n\\n{{OVERVIEW_TEXT}}\\n\\nFiles:\\n{{listing}}", False

    if name == "search_repo":
        q = str(args.get("query") or "").strip().lower()
        fglob = str(args.get("file_glob") or "").strip()
        if not q:
            return "Error: query cannot be empty", True
        hits: list[str] = []
        for dp, dns, fns in os.walk(REPO_ROOT):
            dns[:] = sorted(d for d in dns if d not in SKIP_DIRS)
            for fn in sorted(fns):
                fp = Path(dp) / fn
                rel = fp.relative_to(REPO_ROOT).as_posix()
                if fglob and not (fnmatch.fnmatch(fn, fglob) or fnmatch.fnmatch(rel, fglob)):
                    continue
                try:
                    if fp.stat().st_size > 256_000:
                        continue
                    lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
                except OSError:
                    continue
                for idx, ln in enumerate(lines, start=1):
                    if q in ln.lower():
                        hits.append(f"{{rel}}:{{idx}}: {{ln.strip()[:180]}}")
                        if len(hits) >= 60:
                            break
                if len(hits) >= 60:
                    break
            if len(hits) >= 60:
                break
        return ("\\n".join(hits) if hits else f"No matches for '{{q}}' in {{REPO_NAME}}."), False

    if name == "read_repo_file":
        rel = str(args.get("path") or "")
        try:
            fp = _safe_path(rel)
        except Exception:
            return f"Invalid path outside repository: {{rel!r}}", True
        if not fp.is_file():
            return f"File not found: {{rel}}", True
        lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(args.get("start_line") or 1))
        end = int(args.get("end_line") or min(len(lines), start + 250))
        sliced = lines[start - 1 : min(end, len(lines))]
        out = "\\n".join(f"{{i}}: {{ln}}" for i, ln in enumerate(sliced, start=start))
        return out[:24_000] or "(empty file)", False

    return f"Unknown tool: {{name}}", True


def main() -> None:
    for raw in sys.stdin:
        ln = raw.strip()
        if not ln:
            continue
        try:
            msg = json.loads(ln)
        except json.JSONDecodeError:
            continue
        method = msg.get("method")
        msg_id = msg.get("id")
        if method == "initialize":
            resp = {{
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {{
                    "protocolVersion": "2024-11-05",
                    "capabilities": {{"tools": {{}}}},
                    "serverInfo": {{"name": f"agent-hub-{{REPO_NAME}}", "version": "1.0.0"}},
                }},
            }}
        elif method == "tools/list":
            resp = {{"jsonrpc": "2.0", "id": msg_id, "result": {{"tools": TOOLS}}}}
        elif method == "tools/call":
            params = msg.get("params") or {{}}
            txt, is_err = _call_tool(str(params.get("name") or ""), params.get("arguments") or {{}})
            resp = {{
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {{"content": [{{"type": "text", "text": txt}}], "isError": is_err}},
            }}
        elif msg_id is not None:
            resp = {{"jsonrpc": "2.0", "id": msg_id, "result": {{}}}}
        else:
            continue
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
'''


def _resolve_clone_source(owner: str, repo_name: str, clone_url_override: str | None = None) -> tuple[str, list[str]]:
    """Resolve Git clone URL/path and hardened git flags."""
    local_mirror_root = os.environ.get("AGENT_HUB_GITHUB_CLONE_DIR", "").strip()
    if local_mirror_root:
        base_dir = Path(local_mirror_root).expanduser().resolve()
        for candidate in (
            base_dir / f"{owner}--{repo_name}.git",
            base_dir / f"{owner}--{repo_name}",
            base_dir / owner / f"{repo_name}.git",
            base_dir / owner / repo_name,
            base_dir / repo_name,
        ):
            if candidate.exists():
                flags = [f for f in SAFE_GIT_BASE_FLAGS if "protocol.file.allow" not in f]
                return str(candidate), flags

    if clone_url_override and clone_url_override.startswith(("https://", "http://")):
        return clone_url_override, list(SAFE_GIT_BASE_FLAGS)
    return f"https://github.com/{owner}/{repo_name}.git", list(SAFE_GIT_BASE_FLAGS)


async def clone_github_repo_and_build_capability(
    config: HubConfig,
    *,
    repo: str,
    db: HubDatabase | None = None,
    wrapper_kind: WrapperKind = "auto",
    name: str | None = None,
    description: str | None = None,
    clone_url_override: str | None = None,
    overwrite: bool = False,
    allow_risky: bool = False,
    local_repos: list[RepoInfo] | None = None,
) -> dict[str, Any]:
    """Clone an approved GitHub repo into `<data_dir>/repos/<owner>--<repo>` (or reuse an existing local clone),
    run static Zero-Trust directory vetting, and develop a grounded Skill or MCP Agent usable from any target repo.
    """
    policy = load_policy(config)
    enforce_policy_violations(_check_domains(policy, ["github.com", "api.github.com"]))
    if policy.enabled and policy.forbid_unvetted_installs:
        raise PolicyViolationError([
            "Cloning unvetted third-party GitHub repositories is forbidden by active policy."
        ])

    parsed = parse_owner_repo(repo)
    if parsed is None:
        raise ValueError(f"Invalid GitHub repository '{repo}'. Expected 'owner/repo' or GitHub URL.")
    owner, repo_name = parsed
    slug_key = f"{owner.lower()}/{repo_name.lower()}"
    source_url = f"https://github.com/{owner}/{repo_name}"

    config.ensure_dirs()
    cloned_root = config.cloned_repos_dir.resolve()
    cloned_root.mkdir(parents=True, exist_ok=True)
    managed_dest = (cloned_root / f"{owner.lower()}--{repo_name.lower()}").resolve()
    if cloned_root not in managed_dest.parents:
        raise ValueError("Invalid destination path for cloned GitHub repository")

    existing_map = _collect_local_github_slug_map(config, local_repos)
    reused_existing = False
    freshly_cloned = False
    if slug_key in existing_map and Path(existing_map[slug_key]).is_dir() and not overwrite:
        local_dir = Path(existing_map[slug_key]).resolve()
        reused_existing = True
    elif managed_dest.is_dir() and (managed_dest / ".git").exists() and not overwrite:
        local_dir = managed_dest
        reused_existing = True
    else:
        if managed_dest.exists():
            shutil.rmtree(managed_dest)
        clone_src, git_flags = _resolve_clone_source(owner, repo_name, clone_url_override)
        proc = await asyncio.to_thread(
            subprocess.run,
            ["git", *git_flags, "clone", "--depth", "1", "--", clone_src, str(managed_dest)],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            shutil.rmtree(managed_dest, ignore_errors=True)
            err_msg = (proc.stderr or proc.stdout or "").strip()[-600:]
            raise RuntimeError(f"Git clone of '{owner}/{repo_name}' failed (exit={proc.returncode}): {err_msg}")
        local_dir = managed_dest
        freshly_cloned = True

    scan_res = await asyncio.to_thread(scan_intake_directory, local_dir)
    all_findings: list[dict[str, Any]] = list(scan_res.get("findings") or [])
    trust_score = int(scan_res.get("trust_score") or 100)
    recommended_tier = str(scan_res.get("recommended_tier") or "approved")
    critical_findings = [f for f in all_findings if str(f.get("severity")).lower() == "critical"]
    if critical_findings and not allow_risky:
        if freshly_cloned:
            shutil.rmtree(local_dir, ignore_errors=True)
        first_msg = critical_findings[0].get("message", "Critical supply-chain or prompt-injection pattern")
        raise SecurityRiskError(
            f"Blocked cloned repo '{owner}/{repo_name}' due to {len(critical_findings)} critical security finding(s): {first_msg}",
            findings=all_findings,
            trust_score=trust_score,
        )

    info = await asyncio.to_thread(_inspect_cloned_repo, local_dir, owner, repo_name)
    eff_wrapper: Literal["skill", "mcp"] = (
        ("mcp" if info["is_mcp_candidate"] else "skill")
        if wrapper_kind == "auto"
        else wrapper_kind
    )
    cap_name = (name or repo_name).strip()
    cap_slug = _safe_slug(cap_name)
    cap_desc = (description or info["description"]).strip()[:240]

    mcp_server: McpServerRecord | None = None
    mcp_tools: list[dict[str, Any]] = []
    files_written: list[str] = []

    if eff_wrapper == "mcp":
        now = utc_now_iso()
        srv_id = f"mcp_{cap_slug[:28]}"
        native_script: Path | None = info.get("native_mcp_script")
        used_native = False
        if native_script is not None and native_script.is_file():
            cand_srv = McpServerRecord(
                id=srv_id,
                name=cap_name,
                transport="stdio",
                command=[sys.executable, str(native_script.resolve())],
                description=f"MCP Server from {source_url} ({local_dir})",
                enabled=True,
                created_at=now,
                updated_at=now,
            )
            try:
                mcp_tools = await asyncio.to_thread(discover_mcp_tools, config, cand_srv)
                if mcp_tools:
                    mcp_server = cand_srv
                    mcp_server.tools = mcp_tools
                    mcp_server.last_synced_at = now
                    used_native = True
            except Exception:
                used_native = False

        if not used_native:
            wrappers_dir = (config.config_dir / "mcp-wrappers").resolve()
            wrappers_dir.mkdir(parents=True, exist_ok=True)
            wrapper_script = (wrappers_dir / f"{cap_slug}_mcp.py").resolve()
            if wrappers_dir not in wrapper_script.parents:
                raise ValueError("Invalid MCP wrapper script path")
            overview_text = (
                f"Summary: {cap_desc}\n"
                f"Stack: {', '.join(info['stack']) or 'general'}\n"
                f"Entrypoints: {', '.join(info['entrypoints']) or 'none'}\n\n"
                f"{_curate_readme_reference(info['readme_text'], max_chars=2600)}"
            )
            wrapper_code = _render_repo_mcp_wrapper_script(
                repo_full_name=f"{owner}/{repo_name}",
                local_repo_path=local_dir,
                overview_text=overview_text,
            )
            wrapper_script.write_text(wrapper_code, encoding="utf-8")
            wrapper_script.chmod(0o755)
            files_written.append(str(wrapper_script))

            mcp_server = McpServerRecord(
                id=srv_id,
                name=cap_name,
                transport="stdio",
                command=[sys.executable, str(wrapper_script)],
                description=f"MCP Agent grounded in {source_url} ({local_dir})",
                enabled=True,
                created_at=now,
                updated_at=now,
            )
            mcp_tools = await asyncio.to_thread(discover_mcp_tools, config, mcp_server)
            mcp_server.tools = mcp_tools
            mcp_server.last_synced_at = now

        assert mcp_server is not None
        pin_mcp_server_tools(config, mcp_server.id, mcp_server.name, mcp_tools)
        if db is not None:
            await db.upsert_mcp_server(mcp_server)

    skills_root = (config.config_dir / "skills").resolve()
    skills_root.mkdir(parents=True, exist_ok=True)
    skill_dir = (skills_root / cap_slug).resolve()
    if skills_root not in skill_dir.parents:
        raise ValueError("Invalid skill target directory")
    skill_dir.mkdir(parents=True, exist_ok=True)
    entry_file = skill_dir / "SKILL.md"

    native_skills: list[Path] = info.get("native_skills") or []
    if native_skills and eff_wrapper == "skill":
        chosen_native = native_skills[0]
        raw_native_md = chosen_native.read_text(encoding="utf-8", errors="replace")
        enriched_md = _apply_frontmatter_overrides(
            raw_native_md,
            custom_name=cap_name,
            custom_description=cap_desc,
            source_url=source_url,
            extra_frontmatter={
                "local_repo_path": str(local_dir),
                "wrapper_kind": "skill",
            },
        )
        enriched_md += (
            "\n## Local Cloned Repository (Use From Target Repo)\n\n"
            f"- Local clone path (read-only mounted): `{local_dir}`\n"
            f"- Original skill path in repo: `{chosen_native}`\n"
        )
        entry_file.write_text(enriched_md, encoding="utf-8")
    else:
        repo_meta = {
            "full_name": f"{owner}/{repo_name}",
            "name": cap_name,
            "html_url": source_url,
            "short_summary": cap_desc,
            "topics": info["stack"],
        }
        skill_md = synthesize_asset_markdown_from_repo(
            repo_meta,
            info["readme_text"],
            kind="skill",
            custom_name=cap_name,
            custom_description=cap_desc,
            local_repo_path=str(local_dir),
            mcp_server_id=mcp_server.id if mcp_server else None,
            mcp_tools=mcp_tools if mcp_server else None,
            repo_inspection=info,
        )
        entry_file.write_text(skill_md, encoding="utf-8")

    files_written.append(str(entry_file))
    asset_id = stable_id("skill", str(skill_dir))
    cloned_repo_id = stable_id("repo", str(local_dir))
    pb_stages, pb_instructions = extract_playbook_stages_from_repo(
        local_dir, info, playbook_name=cap_name
    )

    return {
        "asset_id": asset_id,
        "saved_path": str(skill_dir),
        "cloned_repo_path": str(local_dir),
        "cloned_repo_id": cloned_repo_id,
        "reused_existing_clone": reused_existing,
        "source_repo": f"{owner}/{repo_name}",
        "wrapper_kind": eff_wrapper,
        "mcp_server_id": mcp_server.id if mcp_server else None,
        "mcp_server": mcp_server.model_dump() if mcp_server else None,
        "playbook_stages": [s.model_dump() for s in pb_stages],
        "playbook_instructions": pb_instructions,
        "files_written": files_written,
        "security": {
            "trust_score": trust_score,
            "recommended_tier": recommended_tier,
            "findings": all_findings[:30],
        },
    }
