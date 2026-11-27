from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import logging
import os
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from agent_hub.config import HubConfig
from agent_hub.models import AssetInfo, AssetScope, EngineDefinition, RepoInfo

logger = logging.getLogger(__name__)

INSTRUCTION_FILENAMES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def stable_id(prefix: str, key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}_{digest}"


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse optional YAML frontmatter delimited by --- lines."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return {}, text
    fm_raw = "".join(lines[1:end_idx])
    body = "".join(lines[end_idx + 1 :]).lstrip("\r\n")
    try:
        parsed = yaml.safe_load(fm_raw)
        if not isinstance(parsed, dict):
            parsed = {}
    except yaml.YAMLError:
        parsed = {}
    return parsed, body


def hash_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def hash_directory(directory: Path) -> str | None:
    if not directory.exists():
        return None
    if directory.is_file():
        return hash_file(directory)
    hasher = hashlib.sha256()
    try:
        for root, dirs, files in os.walk(directory):
            dirs[:] = sorted(d for d in dirs if d not in (".git", "__pycache__", "node_modules"))
            for fname in sorted(files):
                fpath = Path(root) / fname
                rel = fpath.relative_to(directory).as_posix()
                hasher.update(rel.encode("utf-8"))
                hasher.update(b"\0")
                try:
                    hasher.update(fpath.read_bytes())
                except OSError:
                    continue
                hasher.update(b"\0")
        return hasher.hexdigest()
    except OSError:
        return None


def _run_git(repo_path: Path, args: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_path), *args],
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _detect_stack(repo_path: Path) -> list[str]:
    markers = [
        ("Python", ("pyproject.toml", "requirements.txt", "setup.py")),
        ("Node/TS", ("package.json", "tsconfig.json")),
        ("Go", ("go.mod",)),
        ("Rust", ("Cargo.toml",)),
        ("Docker", ("Dockerfile", "docker-compose.yml", "docker-compose.yaml")),
        ("Kubernetes", ("k8s", "helm", "Chart.yaml")),
    ]
    found: list[str] = []
    for label, filenames in markers:
        if any((repo_path / f).exists() for f in filenames):
            found.append(label)
    return found


def _readme_excerpt(repo_path: Path) -> str | None:
    for name in ("README.md", "readme.md", "README.txt"):
        p = repo_path / name
        if p.is_file():
            try:
                lines = [ln.strip() for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines()]
                paragraphs = [ln for ln in lines if ln and not ln.startswith("#") and not ln.startswith("[![")]
                if paragraphs:
                    return paragraphs[0][:280]
            except OSError:
                return None
    return None


def _is_ignored(path: Path, ignore_dirs: set[str], ignore_globs: list[str]) -> bool:
    parts = set(path.parts)
    if parts & ignore_dirs:
        return True
    posix = path.as_posix()
    for pat in ignore_globs:
        if fnmatch.fnmatch(posix, pat):
            return True
    return False


def _symlink_info(path: Path) -> tuple[str | None, bool]:
    """Return (symlink_target, is_broken) if path or its immediate skill dir is a symlink."""
    if path.is_symlink():
        try:
            resolved = path.resolve(strict=True)
            return str(resolved), False
        except OSError:
            return os.readlink(path), True
    return None, False


def _scan_skill_dir(
    skill_dir: Path,
    *,
    repo_id: str | None,
    repo_name: str | None,
    scope: AssetScope,
    now: str,
) -> AssetInfo | None:
    skill_md = skill_dir / "SKILL.md"
    sym_target, sym_broken = _symlink_info(skill_dir)
    if sym_broken:
        return AssetInfo(
            id=stable_id("skill", str(skill_dir)),
            kind="skill",
            name=skill_dir.name,
            description="(Broken symlink)",
            repo_id=repo_id,
            repo_name=repo_name,
            scope=scope,
            path=str(skill_dir),
            symlink_target=sym_target,
            symlink_broken=True,
            metadata={"entry_file": str(skill_md)},
            last_scanned_at=now,
        )
    if not skill_md.is_file():
        return None
    try:
        text = skill_md.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    fm, body = parse_frontmatter(text)
    name = str(fm.get("name") or skill_dir.name)
    desc = str(fm.get("description") or "")
    if not desc:
        first_lines = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        desc = first_lines[0][:240] if first_lines else ""

    subfolders = [
        d.name for d in sorted(skill_dir.iterdir()) if d.is_dir() and d.name not in ("__pycache__", ".git")
    ]
    return AssetInfo(
        id=stable_id("skill", str(skill_dir)),
        kind="skill",
        name=name,
        description=desc,
        repo_id=repo_id,
        repo_name=repo_name,
        scope=scope,
        path=str(skill_dir),
        content_sha256=hash_directory(skill_dir),
        symlink_target=sym_target,
        symlink_broken=False,
        metadata={
            "entry_file": str(skill_md),
            "frontmatter": fm,
            "subfolders": subfolders,
        },
        last_scanned_at=now,
    )


def _scan_subagent_file(
    agent_file: Path,
    *,
    repo_id: str | None,
    repo_name: str | None,
    scope: AssetScope,
    now: str,
) -> AssetInfo | None:
    sym_target, sym_broken = _symlink_info(agent_file)
    if sym_broken:
        return AssetInfo(
            id=stable_id("subagent", str(agent_file)),
            kind="subagent",
            name=agent_file.stem,
            description="(Broken symlink)",
            repo_id=repo_id,
            repo_name=repo_name,
            scope=scope,
            path=str(agent_file),
            symlink_target=sym_target,
            symlink_broken=True,
            metadata={},
            last_scanned_at=now,
        )
    if not agent_file.is_file():
        return None
    try:
        text = agent_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    fm, body = parse_frontmatter(text)
    name = str(fm.get("name") or agent_file.stem)
    desc = str(fm.get("description") or "")
    if not desc:
        first_lines = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        desc = first_lines[0][:240] if first_lines else ""

    raw_tools = fm.get("tools", [])
    if isinstance(raw_tools, str):
        tools = [t.strip() for t in raw_tools.split(",") if t.strip()]
    elif isinstance(raw_tools, list):
        tools = [str(t) for t in raw_tools]
    else:
        tools = []

    return AssetInfo(
        id=stable_id("subagent", str(agent_file)),
        kind="subagent",
        name=name,
        description=desc,
        repo_id=repo_id,
        repo_name=repo_name,
        scope=scope,
        path=str(agent_file),
        content_sha256=hash_file(agent_file),
        symlink_target=sym_target,
        symlink_broken=False,
        metadata={
            "frontmatter": fm,
            "tools": tools,
            "model": fm.get("model"),
        },
        last_scanned_at=now,
    )


def _scan_instruction_file(
    inst_file: Path,
    *,
    repo_id: str | None,
    repo_name: str | None,
    scope: AssetScope,
    now: str,
) -> AssetInfo | None:
    if not inst_file.is_file():
        return None
    sym_target, sym_broken = _symlink_info(inst_file)
    try:
        text = inst_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    lines = text.splitlines()
    first = next((ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")), "")
    return AssetInfo(
        id=stable_id("instruction", str(inst_file)),
        kind="instruction",
        name=inst_file.name,
        description=first[:220],
        repo_id=repo_id,
        repo_name=repo_name,
        scope=scope,
        path=str(inst_file),
        content_sha256=hash_file(inst_file),
        symlink_target=sym_target,
        symlink_broken=sym_broken,
        metadata={"line_count": len(lines)},
        last_scanned_at=now,
    )


def _parse_engine_manifest(
    manifest_path: Path,
    *,
    repo_id: str | None,
    repo_name: str | None,
    scope: AssetScope,
    engine_repo_dir: Path | None,
    now: str,
) -> list[AssetInfo]:
    if not manifest_path.is_file():
        return []
    try:
        raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []
    if not isinstance(raw, dict):
        return []

    raw_engines = raw.get("engines")
    if raw_engines is None and "id" in raw and "command" in raw:
        raw_engines = [raw]
    if not isinstance(raw_engines, list):
        return []

    results: list[AssetInfo] = []
    for item in raw_engines:
        if not isinstance(item, dict):
            continue
        item_copy = dict(item)
        cwd_val = str(item_copy.get("cwd") or "{{engine_repo}}")
        if "{{engine_repo}}" in cwd_val:
            base = str(engine_repo_dir or manifest_path.parent)
            cwd_val = cwd_val.replace("{{engine_repo}}", base)
        item_copy["cwd"] = str(Path(cwd_val).expanduser())
        item_copy["source_manifest"] = str(manifest_path)
        try:
            engine_def = EngineDefinition.model_validate(item_copy)
        except Exception:
            continue
        results.append(
            AssetInfo(
                id=f"engine_{engine_def.id}",
                kind="cli-engine",
                name=engine_def.name,
                description=engine_def.description,
                repo_id=repo_id,
                repo_name=repo_name,
                scope=scope,
                path=str(manifest_path),
                content_sha256=hash_file(manifest_path),
                metadata=engine_def.model_dump(),
                last_scanned_at=now,
            )
        )
    return results


def _scan_container_for_skills_and_agents(
    container: Path,
    *,
    repo_id: str | None,
    repo_name: str | None,
    scope: AssetScope,
    ignore_dirs: set[str],
    ignore_globs: list[str],
    now: str,
    seen_paths: set[str],
    assets: list[AssetInfo],
) -> None:
    skill_roots = [
        container / ".agents" / "skills",
        container / ".claude" / "skills",
        container / "skills",
    ]
    for sroot in skill_roots:
        if sroot.is_dir():
            for child in sorted(sroot.iterdir()):
                if child.name.startswith("."):
                    continue
                if _is_ignored(child, ignore_dirs, ignore_globs):
                    continue
                if child.is_dir() or child.is_symlink():
                    key = str(child)
                    if key in seen_paths:
                        continue
                    asset = _scan_skill_dir(
                        child, repo_id=repo_id, repo_name=repo_name, scope=scope, now=now
                    )
                    if asset is not None:
                        seen_paths.add(key)
                        assets.append(asset)

    # Also detect depth-1 skill packs (e.g., psirt-agent-skills/<skill-name>/SKILL.md)
    if scope == "repo" and container.is_dir():
        for child in sorted(container.iterdir()):
            if child.name.startswith(".") or child.name in ("skills",):
                continue
            if _is_ignored(child, ignore_dirs, ignore_globs):
                continue
            if child.is_dir() and (child / "SKILL.md").is_file():
                key = str(child)
                if key not in seen_paths:
                    asset = _scan_skill_dir(
                        child, repo_id=repo_id, repo_name=repo_name, scope=scope, now=now
                    )
                    if asset is not None:
                        seen_paths.add(key)
                        assets.append(asset)

    agent_roots = [
        container / ".claude" / "agents",
        container / ".agents" / "agents",
    ]
    for aroot in agent_roots:
        if aroot.is_dir():
            for child in sorted(aroot.iterdir()):
                if child.suffix.lower() != ".md":
                    continue
                if _is_ignored(child, ignore_dirs, ignore_globs):
                    continue
                key = str(child)
                if key in seen_paths:
                    continue
                asset = _scan_subagent_file(
                    child, repo_id=repo_id, repo_name=repo_name, scope=scope, now=now
                )
                if asset is not None:
                    seen_paths.add(key)
                    assets.append(asset)

    for inst_name in INSTRUCTION_FILENAMES:
        inst_path = container / inst_name
        if inst_path.is_file():
            key = str(inst_path)
            if key not in seen_paths:
                asset = _scan_instruction_file(
                    inst_path, repo_id=repo_id, repo_name=repo_name, scope=scope, now=now
                )
                if asset is not None:
                    seen_paths.add(key)
                    assets.append(asset)


def scan_workspace(config: HubConfig) -> tuple[list[RepoInfo], list[AssetInfo]]:
    now = utc_now_iso()
    ignore_dirs = set(config.ignore_dirs)
    ignore_globs = list(config.ignore_globs)

    repos: list[RepoInfo] = []
    assets: list[AssetInfo] = []
    seen_repo_paths: set[str] = set()
    seen_asset_paths: set[str] = set()
    engines_by_id: dict[str, AssetInfo] = {}

    for root in config.roots:
        if not root.is_dir():
            continue

        # Workspace-level assets directly under root (e.g., <workspace-root>/.agents/skills)
        _scan_container_for_skills_and_agents(
            root,
            repo_id=None,
            repo_name=root.name,
            scope="workspace",
            ignore_dirs=ignore_dirs,
            ignore_globs=ignore_globs,
            now=now,
            seen_paths=seen_asset_paths,
            assets=assets,
        )

        # Direct child project directories
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            if child.name in ignore_dirs:
                continue
            resolved_str = str(child.resolve())
            if resolved_str in seen_repo_paths:
                continue
            seen_repo_paths.add(resolved_str)

            is_git = (child / ".git").exists()
            branch = _run_git(child, ["rev-parse", "--abbrev-ref", "HEAD"]) if is_git else None
            dirty_out = _run_git(child, ["status", "--porcelain"]) if is_git else ""
            remote = _run_git(child, ["remote", "get-url", "origin"]) if is_git else None

            repo_id = stable_id("repo", resolved_str)
            repo = RepoInfo(
                id=repo_id,
                name=child.name,
                path=resolved_str,
                is_git=is_git,
                git_branch=branch,
                git_dirty=bool(dirty_out),
                git_remote=remote,
                stack=_detect_stack(child),
                readme_excerpt=_readme_excerpt(child),
                last_scanned_at=now,
            )
            repos.append(repo)

            _scan_container_for_skills_and_agents(
                child,
                repo_id=repo_id,
                repo_name=child.name,
                scope="repo",
                ignore_dirs=ignore_dirs,
                ignore_globs=ignore_globs,
                now=now,
                seen_paths=seen_asset_paths,
                assets=assets,
            )

            # Repo-local agent-hub.yaml
            manifest = child / "agent-hub.yaml"
            if manifest.is_file():
                for eng in _parse_engine_manifest(
                    manifest,
                    repo_id=repo_id,
                    repo_name=child.name,
                    scope="repo",
                    engine_repo_dir=child,
                    now=now,
                ):
                    engines_by_id[eng.id] = eng

    # Global directories (~/.agents, ~/.claude, ~/.gemini)
    if config.include_global_dirs:
        for gdir in config.global_dirs:
            if not gdir.is_dir():
                continue
            # Handle skills/ and agents/ directly inside ~/.agents or ~/.claude
            for sub_skills in (gdir / "skills",):
                if sub_skills.is_dir():
                    for child in sorted(sub_skills.iterdir()):
                        if child.name.startswith("."):
                            continue
                        if child.is_dir() or child.is_symlink():
                            key = str(child)
                            if key not in seen_asset_paths:
                                asset = _scan_skill_dir(
                                    child,
                                    repo_id=None,
                                    repo_name=f"global ({gdir.name})",
                                    scope="global",
                                    now=now,
                                )
                                if asset is not None:
                                    seen_asset_paths.add(key)
                                    assets.append(asset)
            for sub_agents in (gdir / "agents",):
                if sub_agents.is_dir():
                    for child in sorted(sub_agents.iterdir()):
                        if child.suffix.lower() != ".md":
                            continue
                        key = str(child)
                        if key not in seen_asset_paths:
                            asset = _scan_subagent_file(
                                child,
                                repo_id=None,
                                repo_name=f"global ({gdir.name})",
                                scope="global",
                                now=now,
                            )
                            if asset is not None:
                                seen_asset_paths.add(key)
                                assets.append(asset)
            for inst_name in INSTRUCTION_FILENAMES:
                inst_path = gdir / inst_name
                if inst_path.is_file():
                    key = str(inst_path)
                    if key not in seen_asset_paths:
                        asset = _scan_instruction_file(
                            inst_path,
                            repo_id=None,
                            repo_name=f"global ({gdir.name})",
                            scope="global",
                            now=now,
                        )
                        if asset is not None:
                            seen_asset_paths.add(key)
                            assets.append(asset)

    # Central engine registry overrides (~/.config/agent-hub/engines/*.yaml, etc.)
    repo_by_path = {r.path: r for r in repos}
    for reg_dir in config.registry_dirs:
        if not reg_dir.is_dir():
            continue
        for yfile in sorted(reg_dir.glob("*.y*ml")):
            for eng in _parse_engine_manifest(
                yfile,
                repo_id=None,
                repo_name="Central Registry",
                scope="registry",
                engine_repo_dir=None,
                now=now,
            ):
                # Link to matching repo if cwd points inside a discovered repo
                cwd_str = str(Path(eng.metadata.get("cwd", "")).resolve())
                if cwd_str in repo_by_path:
                    matched = repo_by_path[cwd_str]
                    eng.repo_id = matched.id
                    eng.repo_name = matched.name
                engines_by_id[eng.id] = eng

    assets.extend(engines_by_id.values())
    return repos, assets


class _DebouncedHandler(FileSystemEventHandler):
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        callback: Callable[[], Any],
        ignore_dirs: set[str],
        debounce_seconds: float = 1.0,
    ) -> None:
        self.loop = loop
        self.callback = callback
        self.ignore_dirs = ignore_dirs
        self.debounce_seconds = debounce_seconds
        self._handle: asyncio.TimerHandle | None = None

    def on_any_event(self, event: Any) -> None:
        src = str(getattr(event, "src_path", ""))
        if not src:
            return
        parts = set(Path(src).parts)
        if parts & self.ignore_dirs:
            return
        # Only react to relevant files/dirs to keep CPU near zero
        name = Path(src).name
        if not (
            name in ("SKILL.md", "agent-hub.yaml", *INSTRUCTION_FILENAMES)
            or name.endswith(".md")
            or name.endswith(".yaml")
            or name.endswith(".yml")
            or getattr(event, "is_directory", False)
        ):
            return

        def _schedule() -> None:
            if self._handle is not None:
                self._handle.cancel()
            self._handle = self.loop.call_later(
                self.debounce_seconds, lambda: asyncio.create_task(self.callback())
            )

        self.loop.call_soon_threadsafe(_schedule)


def _collect_watch_dirs(config: HubConfig) -> list[Path]:
    """Collect only targeted agent/skill/repo directories to watch (never recursing into .venv/node_modules/.git)."""
    ignore_dirs = set(config.ignore_dirs)
    ignore_globs = list(config.ignore_globs)
    targets: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        if not p.is_dir():
            return
        try:
            key = str(p.resolve())
        except OSError:
            return
        if key not in seen:
            seen.add(key)
            targets.append(p)

    def _add_skill_tree(base: Path) -> None:
        if not base.is_dir():
            return
        _add(base)
        try:
            for sub in base.iterdir():
                if sub.is_dir() and not sub.name.startswith(".") and not _is_ignored(sub, ignore_dirs, ignore_globs):
                    _add(sub)
        except OSError:
            pass

    for root in config.roots:
        if not root.is_dir():
            continue
        _add(root)
        _add_skill_tree(root / ".agents" / "skills")
        _add(root / ".agents" / "agents")
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or child.name.startswith(".") or child.name in ignore_dirs:
                continue
            _add(child)
            for rel in (".agents", ".claude"):
                if (child / rel).is_dir():
                    _add(child / rel)
            for srel in (".agents/skills", ".claude/skills", "skills"):
                _add_skill_tree(child / srel)
            for arel in (".agents/agents", ".claude/agents"):
                _add(child / arel)
            # Depth-1 skill packs (e.g. repo/<skill>/SKILL.md)
            try:
                for sub in child.iterdir():
                    if sub.is_dir() and not sub.name.startswith(".") and (sub / "SKILL.md").is_file():
                        _add(sub)
            except OSError:
                pass

    if config.include_global_dirs:
        for gdir in config.global_dirs:
            if gdir.is_dir():
                _add(gdir)
                _add_skill_tree(gdir / "skills")
                _add(gdir / "agents")

    for reg in config.registry_dirs:
        _add(reg)

    return targets


class WorkspaceWatcher:
    def __init__(
        self,
        config: HubConfig,
        loop: asyncio.AbstractEventLoop,
        on_change: Callable[[], Any],
    ) -> None:
        self.config = config
        self.loop = loop
        self.on_change = on_change
        self._observer: Observer | None = None

    def start(self) -> None:
        if not self.config.watch_filesystem:
            return
        observer = Observer()
        handler = _DebouncedHandler(
            self.loop, self.on_change, set(self.config.ignore_dirs)
        )
        watch_dirs = _collect_watch_dirs(self.config)
        scheduled = 0
        for p in watch_dirs:
            try:
                observer.schedule(handler, str(p), recursive=False)
                scheduled += 1
            except OSError as exc:
                logger.warning("Skipping watch on %s: %s", p, exc)
                break
        if scheduled == 0:
            return
        observer.daemon = True
        try:
            observer.start()
            self._observer = observer
            logger.info("Watching %d targeted directories for agent/skill changes", scheduled)
        except OSError as exc:
            logger.warning(
                "Filesystem watcher disabled (%s). Use the Rescan button in the UI or increase fs.inotify.max_user_watches.",
                exc,
            )
            try:
                observer.stop()
            except Exception:
                pass
            self._observer = None

    def stop(self) -> None:
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=2.0)
            self._observer = None
