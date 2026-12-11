"""Deterministic, Zero-Execution Asset Fingerprinting, Tagging & SBOM Extraction.

Phase 1 of Agent Hub's Continuous Asset Tagging & Threat Watchtower:
- Extracts structured tags (`lang:*`, `framework:*`, `runtime:*`, `infra:*`, `surface:*`,
  `posture:*`, `ai:*`) and normalized Package URLs (PURLs) across:
    1. Tracked code repositories (Python, Node/TS, Go, Rust, Docker/OCI, GitHub Actions, K8s/SPIRE/Terraform)
    2. Tracked AI assets (`SKILL.md` skills, subagents, instructions, CLI engines)
    3. Registered MCP servers (`stdio`/`http`, npm/PyPI package PURLs, pinning status)
- Strictly read-only & static: NEVER executes repo code, hooks, or package managers.
- Enforces file size caps and excludes private/local packages cleanly for privacy-safe Phase 2 OSV lookups.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from agent_hub import __version__
from agent_hub.models import (
    AssetInfo,
    InventoryComponentRecord,
    InventoryEcosystem,
    InventoryTagCategory,
    InventoryTagRecord,
    McpServerRecord,
    RepoInfo,
)

MAX_MANIFEST_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap per lockfile/manifest
MAX_SKILL_BYTES = 64 * 1024  # 64 KiB cap for markdown skill analysis
MAX_WALK_FILES = 500
MAX_WALK_DEPTH = 3
MAX_LOCKFILE_TRANSITIVE = 400

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    "target",
    ".next",
    ".nuxt",
    ".tox",
    ".eggs",
    "vendor",
}

EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".sh": "shell",
    ".bash": "shell",
    ".tf": "terraform",
    ".java": "java",
    ".rb": "ruby",
}

PYTHON_FRAMEWORKS: dict[str, str] = {
    "fastapi": "framework:fastapi",
    "flask": "framework:flask",
    "django": "framework:django",
    "starlette": "framework:starlette",
    "pydantic": "framework:pydantic",
    "langchain": "framework:langchain",
    "langchain-core": "framework:langchain",
    "langgraph": "framework:langgraph",
    "mcp": "surface:mcp",
    "fastmcp": "surface:mcp",
    "uvicorn": "surface:web-api",
    "torch": "framework:pytorch",
    "transformers": "framework:transformers",
    "temporalio": "framework:temporal",
    "playwright": "framework:playwright",
    "sqlalchemy": "framework:sqlalchemy",
    "celery": "framework:celery",
}

NPM_FRAMEWORKS: dict[str, str] = {
    "react": "framework:react",
    "next": "framework:nextjs",
    "vue": "framework:vue",
    "svelte": "framework:svelte",
    "vite": "framework:vite",
    "express": "framework:express",
    "fastify": "framework:fastify",
    "tailwindcss": "framework:tailwind",
    "typescript": "lang:typescript",
    "playwright": "framework:playwright",
    "playwright-core": "framework:playwright",
    "@modelcontextprotocol/sdk": "surface:mcp",
}

GO_FRAMEWORKS: dict[str, str] = {
    "go.temporal.io/sdk": "framework:temporal",
    "github.com/gin-gonic/gin": "framework:gin",
    "github.com/labstack/echo": "framework:echo",
    "google.golang.org/grpc": "framework:grpc",
    "github.com/spf13/cobra": "framework:cobra",
    "k8s.io/client-go": "infra:kubernetes",
}

_PEP508_RE = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(?:(==|>=|<=|~=|!=|>|<)\s*([A-Za-z0-9.*+_-]+))?"
)
_TAG_CLEAN_RE = re.compile(r"[^a-z0-9:._/-]+")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def normalize_tag(raw: str) -> str:
    cleaned = _TAG_CLEAN_RE.sub("-", raw.strip().lower()).strip("-:/")
    return cleaned[:64]


def infer_tag_category(tag: str) -> InventoryTagCategory:
    prefix = tag.split(":", 1)[0] if ":" in tag else ""
    if prefix in ("lang", "framework", "runtime", "infra", "surface", "posture", "ai"):
        return prefix  # type: ignore[return-value]
    return "custom"


def build_purl(ecosystem: InventoryEcosystem, name: str, version: str = "") -> str:
    clean_name = name.strip()
    clean_ver = version.strip().lstrip("^~>=<! ")
    if ecosystem == "pypi":
        encoded = quote(clean_name.lower().replace("_", "-"), safe="/@")
    elif ecosystem == "npm":
        encoded = quote(clean_name, safe="/@")
    else:
        encoded = quote(clean_name, safe="/@.-_")
    if clean_ver:
        return f"pkg:{ecosystem}/{encoded}@{quote(clean_ver, safe='.-_+')}"
    return f"pkg:{ecosystem}/{encoded}"


def _comp_id(subject_kind: str, subject_id: str, purl: str, source_file: str) -> str:
    raw = f"{subject_kind}|{subject_id}|{purl}|{source_file}"
    return "cmp_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _safe_read_text(path: Path, max_bytes: int = MAX_MANIFEST_BYTES) -> str | None:
    try:
        if not path.is_file():
            return None
        if path.stat().st_size > max_bytes:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _is_private_package(
    name: str,
    *,
    self_names: set[str],
    private_prefixes: list[str] | None = None,
    raw_spec: str = "",
) -> bool:
    low = name.strip().lower().replace("_", "-")
    if low in self_names:
        return True
    low_spec = raw_spec.strip().lower()
    if any(low_spec.startswith(p) for p in ("file:", "link:", "workspace:", "path:", ".", "/")):
        return True
    if " @ file://" in low_spec or " @ git+" in low_spec:
        return True
    for pref in private_prefixes or []:
        p = pref.strip().lower().rstrip("*")
        if p and low.startswith(p):
            return True
    return False


def _clean_npm_version(raw: str) -> str:
    s = raw.strip()
    if s in ("*", "latest", "next", ""):
        return ""
    if s.startswith(("file:", "link:", "workspace:", "git+", "http://", "https://", "github:")):
        return ""
    # Handle ranges like "^18.3.1", "~5.4.0", ">=1.2.3 <2.0.0"
    m = re.search(r"(\d+\.\d+(?:\.\d+)?(?:-[A-Za-z0-9.-]+)?)", s)
    return m.group(1) if m else ""


def _parse_python_manifests(
    root: Path,
    subject_id: str,
    subject_name: str,
    tags: set[str],
    comps: dict[str, InventoryComponentRecord],
    self_names: set[str],
    private_prefixes: list[str],
    now_iso: str,
) -> None:
    def _add(
        name: str,
        version: str,
        is_direct: bool,
        source_file: str,
        raw_spec: str = "",
        is_locked: bool = False,
    ) -> None:
        norm = name.strip().lower().replace("_", "-")
        if not norm:
            return
        if norm in PYTHON_FRAMEWORKS:
            tags.add(PYTHON_FRAMEWORKS[norm])
        if norm in ("fastapi", "flask", "django", "starlette", "uvicorn", "aiohttp"):
            tags.add("surface:web-api")
        is_priv = _is_private_package(norm, self_names=self_names, private_prefixes=private_prefixes, raw_spec=raw_spec)
        purl = build_purl("pypi", norm, version)
        key = f"pypi:{norm}"
        existing = comps.get(key)
        # Prefer locked exact version over manifest lower-bound/range, while preserving is_direct=True
        if existing is not None:
            if version and (is_locked or not existing.version):
                existing.version = version
                existing.purl = purl
                existing.source_file = source_file
            if is_direct:
                existing.is_direct = True
            return
        comps[key] = InventoryComponentRecord(
            id=_comp_id("repo", subject_id, purl, source_file),
            subject_kind="repo",
            subject_id=subject_id,
            subject_name=subject_name,
            ecosystem="pypi",
            name=norm,
            version=version,
            purl=purl,
            is_direct=is_direct,
            is_private=is_priv,
            source_file=source_file,
            detected_at=now_iso,
        )

    # 1. pyproject.toml
    pyproject = root / "pyproject.toml"
    txt = _safe_read_text(pyproject)
    if txt:
        tags.add("lang:python")
        try:
            data = tomllib.loads(txt)
        except Exception:
            data = {}
        proj = data.get("project") if isinstance(data.get("project"), dict) else {}
        pname = str(proj.get("name") or "").strip().lower().replace("_", "-")
        if pname:
            self_names.add(pname)
        req_py = str(proj.get("requires-python") or "").strip()
        m_py = re.search(r"(\d+\.\d+)", req_py)
        if m_py:
            tags.add(f"runtime:python-{m_py.group(1)}")
        dep_lists: list[str] = []
        if isinstance(proj.get("dependencies"), list):
            dep_lists.extend(str(d) for d in proj["dependencies"])
        opt = proj.get("optional-dependencies")
        if isinstance(opt, dict):
            for grp in opt.values():
                if isinstance(grp, list):
                    dep_lists.extend(str(d) for d in grp)
        for spec in dep_lists:
            m = _PEP508_RE.match(spec)
            if m:
                ver = m.group(3) or "" if (m.group(2) == "==") else (m.group(3) or "")
                _add(m.group(1), ver, True, "pyproject.toml", raw_spec=spec)

    # 2. requirements*.txt
    for req_name in ("requirements.txt", "requirements-dev.txt", "requirements-prod.txt"):
        rtxt = _safe_read_text(root / req_name)
        if not rtxt:
            continue
        tags.add("lang:python")
        for raw_ln in rtxt.splitlines():
            ln = raw_ln.split("#", 1)[0].strip()
            if not ln or ln.startswith(("-", "--")):
                continue
            m = _PEP508_RE.match(ln)
            if m:
                _add(m.group(1), m.group(3) or "", True, req_name, raw_spec=ln)

    # 3. uv.lock / poetry.lock (exact pinned versions!)
    for lock_name in ("uv.lock", "poetry.lock"):
        ltxt = _safe_read_text(root / lock_name)
        if not ltxt:
            continue
        tags.add("lang:python")
        tags.add("posture:has-lockfile")
        try:
            ldata = tomllib.loads(ltxt)
        except Exception:
            continue
        pkgs = ldata.get("package")
        if isinstance(pkgs, list):
            added_trans = 0
            for pkg in pkgs:
                if not isinstance(pkg, dict):
                    continue
                nm = str(pkg.get("name") or "").strip()
                ver = str(pkg.get("version") or "").strip()
                if not nm:
                    continue
                norm = nm.lower().replace("_", "-")
                is_already_direct = f"pypi:{norm}" in comps and comps[f"pypi:{norm}"].is_direct
                if not is_already_direct:
                    if added_trans >= MAX_LOCKFILE_TRANSITIVE:
                        continue
                    added_trans += 1
                _add(nm, ver, is_already_direct, lock_name, is_locked=True)


def _parse_node_manifests(
    root: Path,
    subject_id: str,
    subject_name: str,
    tags: set[str],
    comps: dict[str, InventoryComponentRecord],
    self_names: set[str],
    private_prefixes: list[str],
    now_iso: str,
) -> None:
    def _add(
        name: str,
        version: str,
        is_direct: bool,
        source_file: str,
        raw_spec: str = "",
        is_locked: bool = False,
    ) -> None:
        clean = name.strip()
        if not clean:
            return
        if clean in NPM_FRAMEWORKS:
            tags.add(NPM_FRAMEWORKS[clean])
        if clean in ("express", "fastify", "next", "hono", "koa"):
            tags.add("surface:web-api")
        is_priv = _is_private_package(clean, self_names=self_names, private_prefixes=private_prefixes, raw_spec=raw_spec)
        purl = build_purl("npm", clean, version)
        key = f"npm:{clean}"
        existing = comps.get(key)
        if existing is not None:
            if version and (is_locked or not existing.version):
                existing.version = version
                existing.purl = purl
                existing.source_file = source_file
            if is_direct:
                existing.is_direct = True
            return
        comps[key] = InventoryComponentRecord(
            id=_comp_id("repo", subject_id, purl, source_file),
            subject_kind="repo",
            subject_id=subject_id,
            subject_name=subject_name,
            ecosystem="npm",
            name=clean,
            version=version,
            purl=purl,
            is_direct=is_direct,
            is_private=is_priv,
            source_file=source_file,
            detected_at=now_iso,
        )

    for rel_dir in ("", "web", "frontend", "client", "app"):
        sub = root / rel_dir if rel_dir else root
        pkg_path = sub / "package.json"
        txt = _safe_read_text(pkg_path)
        if not txt:
            continue
        rel_pkg = f"{rel_dir}/package.json" if rel_dir else "package.json"
        tags.add("lang:javascript")
        try:
            data = json.loads(txt)
        except json.JSONDecodeError:
            continue
        if isinstance(data.get("name"), str) and data["name"].strip():
            self_names.add(data["name"].strip().lower())
        for sec in ("dependencies", "devDependencies"):
            deps = data.get(sec)
            if isinstance(deps, dict):
                for nm, raw_v in deps.items():
                    _add(str(nm), _clean_npm_version(str(raw_v)), True, rel_pkg, raw_spec=str(raw_v))

        # Exact versions from package-lock.json (npm v2/v3 `packages` map)
        lock_path = sub / "package-lock.json"
        ltxt = _safe_read_text(lock_path)
        if ltxt:
            tags.add("posture:has-lockfile")
            rel_lock = f"{rel_dir}/package-lock.json" if rel_dir else "package-lock.json"
            try:
                ldata = json.loads(ltxt)
            except json.JSONDecodeError:
                ldata = {}
            packages_map = ldata.get("packages")
            if isinstance(packages_map, dict):
                added_trans = 0
                for pkg_key, meta in packages_map.items():
                    if not pkg_key or not isinstance(meta, dict):
                        continue
                    if "node_modules/" not in pkg_key:
                        continue
                    nm = pkg_key.rsplit("node_modules/", 1)[-1]
                    ver = str(meta.get("version") or "").strip()
                    if not nm or not ver:
                        continue
                    is_already_direct = f"npm:{nm}" in comps and comps[f"npm:{nm}"].is_direct
                    if not is_already_direct:
                        if added_trans >= MAX_LOCKFILE_TRANSITIVE:
                            continue
                        added_trans += 1
                    _add(nm, ver, is_already_direct, rel_lock, is_locked=True)
        elif (sub / "pnpm-lock.yaml").is_file() or (sub / "yarn.lock").is_file():
            tags.add("posture:has-lockfile")


def _parse_go_and_rust(
    root: Path,
    subject_id: str,
    subject_name: str,
    tags: set[str],
    comps: dict[str, InventoryComponentRecord],
    self_names: set[str],
    private_prefixes: list[str],
    now_iso: str,
) -> None:
    # Go: go.mod
    gomod = _safe_read_text(root / "go.mod")
    if gomod:
        tags.add("lang:go")
        if (root / "go.sum").is_file():
            tags.add("posture:has-lockfile")
        in_block = False
        for raw_ln in gomod.splitlines():
            ln = raw_ln.split("//", 1)[0].strip()
            if not ln:
                continue
            if ln.startswith("module "):
                self_names.add(ln.split(None, 1)[1].strip().lower())
                continue
            if ln.startswith("go "):
                m_go = re.search(r"(\d+\.\d+)", ln)
                if m_go:
                    tags.add(f"runtime:go-{m_go.group(1)}")
                continue
            if ln.startswith("require ("):
                in_block = True
                continue
            if in_block and ln == ")":
                in_block = False
                continue
            if ln.startswith("require ") and "(" not in ln:
                parts = ln[len("require "):].strip().split()
            elif in_block:
                parts = ln.split()
            else:
                continue
            if len(parts) >= 2:
                mod, ver = parts[0], parts[1]
                is_indirect = "// indirect" in raw_ln
                if mod in GO_FRAMEWORKS:
                    tags.add(GO_FRAMEWORKS[mod])
                if any(k in mod for k in ("gin-gonic", "labstack/echo", "gorilla/mux", "net/http")):
                    tags.add("surface:web-api")
                purl = build_purl("golang", mod, ver)
                comps[f"golang:{mod}"] = InventoryComponentRecord(
                    id=_comp_id("repo", subject_id, purl, "go.mod"),
                    subject_kind="repo",
                    subject_id=subject_id,
                    subject_name=subject_name,
                    ecosystem="golang",
                    name=mod,
                    version=ver,
                    purl=purl,
                    is_direct=not is_indirect,
                    is_private=_is_private_package(mod, self_names=self_names, private_prefixes=private_prefixes),
                    source_file="go.mod",
                    detected_at=now_iso,
                )

    # Rust: Cargo.toml / Cargo.lock
    cargo = _safe_read_text(root / "Cargo.toml")
    if cargo:
        tags.add("lang:rust")
        if (root / "Cargo.lock").is_file():
            tags.add("posture:has-lockfile")
        try:
            cdata = tomllib.loads(cargo)
        except Exception:
            cdata = {}
        pkg_meta = cdata.get("package") if isinstance(cdata.get("package"), dict) else {}
        if isinstance(pkg_meta.get("name"), str):
            self_names.add(pkg_meta["name"].strip().lower())
        deps = cdata.get("dependencies")
        if isinstance(deps, dict):
            for nm, spec in deps.items():
                ver = spec if isinstance(spec, str) else (str(spec.get("version") or "") if isinstance(spec, dict) else "")
                clean_v = _clean_npm_version(ver)
                purl = build_purl("cargo", str(nm), clean_v)
                comps[f"cargo:{nm}"] = InventoryComponentRecord(
                    id=_comp_id("repo", subject_id, purl, "Cargo.toml"),
                    subject_kind="repo",
                    subject_id=subject_id,
                    subject_name=subject_name,
                    ecosystem="cargo",
                    name=str(nm),
                    version=clean_v,
                    purl=purl,
                    is_direct=True,
                    is_private=_is_private_package(str(nm), self_names=self_names, private_prefixes=private_prefixes),
                    source_file="Cargo.toml",
                    detected_at=now_iso,
                )


def _parse_infra_and_ci(
    root: Path,
    subject_id: str,
    subject_name: str,
    tags: set[str],
    comps: dict[str, InventoryComponentRecord],
    now_iso: str,
) -> None:
    # Dockerfiles -> infra:docker + OCI base images
    for df_name in ("Dockerfile", "Dockerfile.dev", "Dockerfile.prod"):
        dtxt = _safe_read_text(root / df_name)
        if not dtxt:
            continue
        tags.add("infra:docker")
        tags.add("surface:container")
        for m in re.finditer(r"^\s*FROM\s+(?:--platform=\S+\s+)?([A-Za-z0-9._/-]+)(?::([A-Za-z0-9._-]+))?", dtxt, re.MULTILINE | re.IGNORECASE):
            img, tag = m.group(1), m.group(2) or "latest"
            if img.lower() == "scratch":
                continue
            purl = build_purl("oci", img, tag)
            comps[f"oci:{img}:{tag}"] = InventoryComponentRecord(
                id=_comp_id("repo", subject_id, purl, df_name),
                subject_kind="repo",
                subject_id=subject_id,
                subject_name=subject_name,
                ecosystem="oci",
                name=img,
                version=tag,
                purl=purl,
                is_direct=True,
                is_private=False,
                source_file=df_name,
                detected_at=now_iso,
            )

    if any((root / fn).is_file() for fn in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")):
        tags.add("infra:docker")

    # GitHub Actions workflows -> ci:github-actions + `uses: owner/action@ref`
    wf_dir = root / ".github" / "workflows"
    if wf_dir.is_dir():
        tags.add("ci:github-actions")
        tags.add("posture:has-ci")
        for wf in sorted(wf_dir.glob("*.y*ml"))[:25]:
            wtxt = _safe_read_text(wf, max_bytes=256 * 1024)
            if not wtxt:
                continue
            rel_wf = f".github/workflows/{wf.name}"
            for m in re.finditer(r"uses:\s*['\"]?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?)@([A-Za-z0-9._/-]+)['\"]?", wtxt):
                action, ref = m.group(1), m.group(2)
                purl = build_purl("github-actions", action, ref)
                comps[f"gha:{action}@{ref}"] = InventoryComponentRecord(
                    id=_comp_id("repo", subject_id, purl, rel_wf),
                    subject_kind="repo",
                    subject_id=subject_id,
                    subject_name=subject_name,
                    ecosystem="github-actions",
                    name=action,
                    version=ref,
                    purl=purl,
                    is_direct=True,
                    is_private=False,
                    source_file=rel_wf,
                    detected_at=now_iso,
                )

    # Kubernetes / Helm / Terraform / Security posture files
    if any((root / d).is_dir() for d in ("k8s", "kubernetes", "helm", "charts")) or (root / "Chart.yaml").is_file():
        tags.add("infra:kubernetes")
    if "spire" in root.name.lower() or (root / "spire").is_dir():
        tags.add("infra:spire")
    if any((root / d).is_dir() for d in ("tests", "test", "__tests__")):
        tags.add("posture:has-tests")
    if (root / "SECURITY.md").is_file():
        tags.add("posture:has-security-md")
    if (root / "site" / "index.html").is_file():
        tags.add("surface:public-site")


def fingerprint_repo(
    repo: RepoInfo,
    *,
    private_prefixes: list[str] | None = None,
    now_iso: str | None = None,
) -> tuple[list[InventoryTagRecord], list[InventoryComponentRecord]]:
    """Deterministically extract tags and PURL software components from a repository."""
    ts = now_iso or _utc_now()
    root = Path(repo.path)
    if not root.is_dir():
        return [], []

    tags: set[str] = set()
    comps: dict[str, InventoryComponentRecord] = {}
    self_names: set[str] = {repo.name.strip().lower().replace("_", "-")}
    priv_pref = list(private_prefixes or [])

    # Depth-bounded file extension sweep (fast & strictly read-only)
    seen_files = 0
    for cur_root, dirs, files in os.walk(root):
        rel = Path(cur_root).relative_to(root)
        depth = len(rel.parts) if str(rel) != "." else 0
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".git")]
        if depth >= MAX_WALK_DEPTH:
            dirs[:] = []
        for fn in files:
            seen_files += 1
            if seen_files > MAX_WALK_FILES:
                break
            ext = Path(fn).suffix.lower()
            if ext in EXT_TO_LANG:
                lang = EXT_TO_LANG[ext]
                tags.add(f"infra:{lang}" if lang == "terraform" else f"lang:{lang}")
            if fn.endswith((".yaml", ".yml")) and any(k in cur_root.lower() for k in ("k8s", "kube", "helm", "manifest")):
                tags.add("infra:kubernetes")
        if seen_files > MAX_WALK_FILES:
            break

    _parse_python_manifests(root, repo.id, repo.name, tags, comps, self_names, priv_pref, ts)
    _parse_node_manifests(root, repo.id, repo.name, tags, comps, self_names, priv_pref, ts)
    _parse_go_and_rust(root, repo.id, repo.name, tags, comps, self_names, priv_pref, ts)
    _parse_infra_and_ci(root, repo.id, repo.name, tags, comps, ts)

    tag_records = [
        InventoryTagRecord(
            subject_kind="repo",
            subject_id=repo.id,
            tag=t,
            category=infer_tag_category(t),
            source="auto",
            created_at=ts,
        )
        for t in sorted(tags)
    ]
    return tag_records, list(comps.values())


def fingerprint_asset(
    asset: AssetInfo,
    *,
    now_iso: str | None = None,
) -> tuple[list[InventoryTagRecord], list[InventoryComponentRecord]]:
    """Deterministically tag a tracked AI asset (skill, subagent, instruction, cli-engine)."""
    ts = now_iso or _utc_now()
    tags: set[str] = {f"ai:{asset.kind}"}
    comps: list[InventoryComponentRecord] = []

    if asset.scope == "global":
        tags.add("posture:global-scope")

    if asset.kind == "cli-engine":
        meta = asset.metadata or {}
        if meta.get("mutates_target"):
            tags.add("surface:mutating")
        else:
            tags.add("posture:read-only")
        for t in meta.get("tags") or []:
            nt = normalize_tag(str(t))
            if nt:
                tags.add(f"ai:{nt}" if ":" not in nt else nt)
        cmd = meta.get("command")
        bin_name = ""
        if isinstance(cmd, list) and cmd:
            bin_name = Path(str(cmd[0])).name
        elif isinstance(cmd, str) and cmd.strip():
            bin_name = Path(cmd.strip().split()[0]).name
        if bin_name:
            purl = build_purl("cli", bin_name)
            comps.append(
                InventoryComponentRecord(
                    id=_comp_id("asset", asset.id, purl, asset.path),
                    subject_kind="asset",
                    subject_id=asset.id,
                    subject_name=asset.name,
                    ecosystem="cli",
                    name=bin_name,
                    version="",
                    purl=purl,
                    is_direct=True,
                    is_private=False,
                    source_file=Path(asset.path).name,
                    detected_at=ts,
                )
            )
    else:
        # Markdown-backed skill / subagent / instruction
        p = Path(asset.path)
        md_file = p / "SKILL.md" if p.is_dir() and (p / "SKILL.md").is_file() else p
        txt = _safe_read_text(md_file, max_bytes=MAX_SKILL_BYTES)
        if txt:
            low = txt.lower()
            if any(k in low for k in ("bash", "shell", "subprocess", "run_command", "curl ", "| sh")):
                tags.add("surface:shell-exec")
            if any(k in low for k in ("https://", "http://", "fetch", "webhook", "api.")):
                tags.add("surface:network")
            if any(k in low for k in ("sarif", "cve", "vuln", "security", "audit", "pentest", "bandit", "semgrep")):
                tags.add("ai:security")
            if any(k in low for k in ("git commit", "git push", "pull request", "worktree")):
                tags.add("surface:git-ops")

    tag_records = [
        InventoryTagRecord(
            subject_kind="asset",
            subject_id=asset.id,
            tag=t,
            category=infer_tag_category(t),
            source="auto",
            created_at=ts,
        )
        for t in sorted(tags)
    ]
    return tag_records, comps


def fingerprint_mcp_server(
    srv: McpServerRecord,
    *,
    now_iso: str | None = None,
) -> tuple[list[InventoryTagRecord], list[InventoryComponentRecord]]:
    """Deterministically tag a registered MCP server and extract npm/PyPI package PURL if launched via npx/uvx."""
    ts = now_iso or _utc_now()
    tags: set[str] = {"ai:mcp", f"surface:mcp-{srv.transport}"}
    comps: list[InventoryComponentRecord] = []

    if srv.network_allowlist or srv.transport == "http":
        tags.add("surface:network")

    # Inspect command for npx / uvx / python -m package references
    cmd = [str(x) for x in (srv.command or [])]
    if cmd:
        launcher = Path(cmd[0]).name.lower()
        pkg_arg = next((a for a in cmd[1:] if a and not a.startswith("-")), None)
        if launcher in ("npx", "pnpx", "bunx") and pkg_arg:
            # e.g. @modelcontextprotocol/server-github@0.6.2
            if "@" in pkg_arg[1:]:
                nm, ver = pkg_arg.rsplit("@", 1)
            else:
                nm, ver = pkg_arg, ""
            purl = build_purl("npm", nm, ver)
            comps.append(
                InventoryComponentRecord(
                    id=_comp_id("mcp", srv.id, purl, "mcp_config"),
                    subject_kind="mcp",
                    subject_id=srv.id,
                    subject_name=srv.name,
                    ecosystem="npm",
                    name=nm,
                    version=ver,
                    purl=purl,
                    is_direct=True,
                    is_private=False,
                    source_file="mcp_servers",
                    detected_at=ts,
                )
            )
        elif launcher in ("uvx", "pipx") and pkg_arg:
            m = _PEP508_RE.match(pkg_arg)
            if m:
                nm = m.group(1).lower().replace("_", "-")
                ver = m.group(3) or ""
                purl = build_purl("pypi", nm, ver)
                comps.append(
                    InventoryComponentRecord(
                        id=_comp_id("mcp", srv.id, purl, "mcp_config"),
                        subject_kind="mcp",
                        subject_id=srv.id,
                        subject_name=srv.name,
                        ecosystem="pypi",
                        name=nm,
                        version=ver,
                        purl=purl,
                        is_direct=True,
                        is_private=False,
                        source_file="mcp_servers",
                        detected_at=ts,
                    )
                )

    tag_records = [
        InventoryTagRecord(
            subject_kind="mcp",
            subject_id=srv.id,
            tag=t,
            category=infer_tag_category(t),
            source="auto",
            created_at=ts,
        )
        for t in sorted(tags)
    ]
    return tag_records, comps


def fingerprint_workspace(
    repos: list[RepoInfo],
    assets: list[AssetInfo],
    mcp_servers: list[McpServerRecord] | None = None,
    *,
    private_prefixes: list[str] | None = None,
) -> tuple[list[InventoryTagRecord], list[InventoryComponentRecord]]:
    """Run deterministic tagging & component extraction across all repos, assets, and MCP servers."""
    ts = _utc_now()
    all_tags: list[InventoryTagRecord] = []
    all_comps: list[InventoryComponentRecord] = []
    for repo in repos:
        t, c = fingerprint_repo(repo, private_prefixes=private_prefixes, now_iso=ts)
        all_tags.extend(t)
        all_comps.extend(c)
    for asset in assets:
        t, c = fingerprint_asset(asset, now_iso=ts)
        all_tags.extend(t)
        all_comps.extend(c)
    for srv in mcp_servers or []:
        t, c = fingerprint_mcp_server(srv, now_iso=ts)
        all_tags.extend(t)
        all_comps.extend(c)
    return all_tags, all_comps


def build_cyclonedx_sbom(
    components: list[InventoryComponentRecord],
    *,
    scope_name: str = "agent-hub-workspace",
) -> dict[str, Any]:
    """Export inventory components in standard CycloneDX 1.5 JSON format."""
    cdx_comps: list[dict[str, Any]] = []
    seen_purls: set[str] = set()
    for c in components:
        if c.purl in seen_purls:
            continue
        seen_purls.add(c.purl)
        entry: dict[str, Any] = {
            "type": "container" if c.ecosystem == "oci" else "library",
            "name": c.name,
            "purl": c.purl,
            "properties": [
                {"name": "agent-hub:subject_kind", "value": c.subject_kind},
                {"name": "agent-hub:subject_name", "value": c.subject_name},
                {"name": "agent-hub:ecosystem", "value": c.ecosystem},
                {"name": "agent-hub:direct", "value": "true" if c.is_direct else "false"},
                {"name": "agent-hub:private", "value": "true" if c.is_private else "false"},
            ],
        }
        if c.version:
            entry["version"] = c.version
        cdx_comps.append(entry)

    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": _utc_now(),
            "tools": [{"vendor": "Agent Hub", "name": "inventory-tagger", "version": __version__}],
            "component": {"type": "application", "name": scope_name},
        },
        "components": cdx_comps,
    }
