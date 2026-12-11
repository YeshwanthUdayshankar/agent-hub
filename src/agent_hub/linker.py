from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import yaml

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.models import (
    AssetInfo,
    AssetLinkInfo,
    AttachAssetRequest,
    BootstrapRepoRequest,
    TargetConvention,
)
from agent_hub.scanner import hash_directory, hash_file, utc_now_iso

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")


class SecurityError(ValueError):
    """Raised when an operation attempts to escape configured workspace boundaries."""


def ensure_within_roots(target: Path, allowed_roots: list[Path]) -> Path:
    """Resolve target path and guarantee it sits inside at least one allowed root."""
    # Check lexical normalization first for symlinks we are about to create/delete
    normalized = Path(os.path.normpath(str(target.expanduser())))
    for root in allowed_roots:
        resolved_root = root.resolve()
        try:
            normalized.relative_to(resolved_root)
            return normalized
        except ValueError:
            continue
        try:
            target.resolve().relative_to(resolved_root)
            return target.resolve()
        except ValueError:
            continue
    raise SecurityError(f"Path '{target}' is outside configured workspace boundaries")


def _target_destinations(
    base_dir: Path,
    asset: AssetInfo,
    convention: TargetConvention,
    is_global: bool = False,
) -> list[Path]:
    """Compute target filesystem path(s) for attaching a skill or subagent."""
    dests: list[Path] = []
    if asset.kind == "skill":
        folder_name = Path(asset.path).name
        if is_global:
            # For global dirs, caller passes ~/.agents or ~/.claude directly
            dests.append(base_dir / "skills" / folder_name)
        else:
            if convention in ("agents", "both"):
                dests.append(base_dir / ".agents" / "skills" / folder_name)
            if convention in ("claude", "both"):
                dests.append(base_dir / ".claude" / "skills" / folder_name)
    elif asset.kind == "subagent":
        filename = Path(asset.path).name
        if is_global:
            dests.append(base_dir / "agents" / filename)
        else:
            if convention in ("agents", "both"):
                dests.append(base_dir / ".agents" / "agents" / filename)
            if convention in ("claude", "both"):
                dests.append(base_dir / ".claude" / "agents" / filename)
    else:
        raise ValueError(f"Asset kind '{asset.kind}' cannot be attached across repos")
    return dests


def _install_one(
    source_path: Path,
    dest_path: Path,
    mode: str,
    overwrite: bool,
) -> str | None:
    if dest_path.exists() or dest_path.is_symlink():
        if not overwrite:
            raise FileExistsError(f"Target already exists: {dest_path}")
        if dest_path.is_symlink() or dest_path.is_file():
            dest_path.unlink()
        else:
            shutil.rmtree(dest_path)

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "symlink":
        os.symlink(str(source_path.resolve()), str(dest_path))
        return None
    if mode == "copy":
        if source_path.is_dir():
            shutil.copytree(
                source_path,
                dest_path,
                ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"),
            )
            return hash_directory(dest_path)
        shutil.copy2(source_path, dest_path)
        return hash_file(dest_path)
    raise ValueError(f"Unsupported link mode: {mode}")


async def attach_asset(
    config: HubConfig,
    db: HubDatabase,
    asset: AssetInfo,
    req: AttachAssetRequest,
) -> list[AssetLinkInfo]:
    if asset.kind not in ("skill", "subagent"):
        raise ValueError("Only skills and subagents can be attached to target repositories")

    source_path = Path(asset.path)
    if not source_path.exists():
        raise FileNotFoundError(f"Source asset path does not exist: {source_path}")

    allowed = config.allowed_write_roots()
    created: list[AssetLinkInfo] = []
    now = utc_now_iso()

    targets: list[tuple[Path, str | None, bool]] = []
    for repo_id in req.target_repo_ids:
        repo = await db.get_repo(repo_id)
        if repo is None:
            raise FileNotFoundError(f"Target repo not found: {repo_id}")
        targets.append((Path(repo.path), repo.id, False))

    if req.attach_global:
        if req.convention in ("agents", "both"):
            targets.append((Path.home() / ".agents", None, True))
        if req.convention in ("claude", "both"):
            targets.append((Path.home() / ".claude", None, True))

    for base_dir, target_repo_id, is_global in targets:
        dests = _target_destinations(base_dir, asset, req.convention, is_global=is_global)
        for dest in dests:
            safe_dest = ensure_within_roots(dest, allowed)
            if safe_dest.resolve() == source_path.resolve():
                continue
            copied_sha = _install_one(source_path, safe_dest, req.mode, req.overwrite)
            link = AssetLinkInfo(
                id=f"lnk_{uuid.uuid4().hex[:12]}",
                source_asset_id=asset.id,
                source_path=str(source_path),
                target_repo_id=target_repo_id,
                target_path=str(safe_dest),
                mode=req.mode,
                copied_sha256=copied_sha,
                drift_status="in_sync",
                created_at=now,
            )
            await db.upsert_link(link)
            created.append(link)
    return created


async def sync_link(config: HubConfig, db: HubDatabase, link_id: str) -> AssetLinkInfo:
    link = await db.get_link(link_id)
    if link is None:
        raise FileNotFoundError(f"Link not found: {link_id}")
    if link.mode != "copy":
        return link
    allowed = config.allowed_write_roots()
    safe_target = ensure_within_roots(Path(link.target_path), allowed)
    source_path = Path(link.source_path)
    if not source_path.exists():
        raise FileNotFoundError(f"Source asset no longer exists: {source_path}")
    new_sha = _install_one(source_path, safe_target, "copy", overwrite=True)
    updated = link.model_copy(update={"copied_sha256": new_sha, "drift_status": "in_sync"})
    await db.upsert_link(updated)
    return updated


async def remove_link(config: HubConfig, db: HubDatabase, link_id: str) -> None:
    link = await db.get_link(link_id)
    if link is None:
        raise FileNotFoundError(f"Link not found: {link_id}")
    allowed = config.allowed_write_roots()
    safe_target = ensure_within_roots(Path(link.target_path), allowed)
    if str(safe_target) == str(Path(link.source_path)):
        raise SecurityError("Refusing to delete canonical source asset")
    if safe_target.is_symlink() or safe_target.is_file():
        safe_target.unlink()
    elif safe_target.is_dir():
        shutil.rmtree(safe_target)
    await db.delete_link(link_id)


def _allowed_asset_edit_roots(config: HubConfig) -> list[Path]:
    return [
        *config.allowed_write_roots(),
        *config.registry_dirs,
        (config.config_dir / "skills").resolve(),
        (config.config_dir / "agents").resolve(),
    ]


def read_asset_content(config: HubConfig, asset: AssetInfo) -> tuple[Path, str]:
    target = Path(asset.path)
    if asset.kind == "skill":
        target = target / "SKILL.md"
    ensure_within_roots(target, _allowed_asset_edit_roots(config))
    return target, target.read_text(encoding="utf-8")


def update_asset_content(config: HubConfig, asset: AssetInfo, new_content: str) -> Path:
    target = Path(asset.path)
    if asset.kind == "skill":
        target = target / "SKILL.md"
    safe_target = ensure_within_roots(target, _allowed_asset_edit_roots(config))
    if asset.kind in ("skill", "subagent") and new_content.startswith("---"):
        lines = new_content.splitlines(keepends=True)
        end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end_idx is None:
            raise ValueError("Unclosed YAML frontmatter (missing closing '---')")
        fm_raw = "".join(lines[1:end_idx])
        parsed = yaml.safe_load(fm_raw)
        if parsed is not None and not isinstance(parsed, dict):
            raise ValueError("YAML frontmatter must be a mapping")
    elif asset.kind == "cli-engine":
        parsed = yaml.safe_load(new_content)
        if not isinstance(parsed, dict):
            raise ValueError("Engine manifest YAML must be a mapping")
    safe_target.write_text(new_content, encoding="utf-8")
    return safe_target


async def bootstrap_repo(
    config: HubConfig,
    db: HubDatabase,
    req: BootstrapRepoRequest,
) -> Path:
    if not SAFE_NAME_RE.match(req.name):
        raise ValueError("Repo name must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")

    if req.root_path:
        root = Path(req.root_path).expanduser().resolve()
        if root not in [r.resolve() for r in config.roots]:
            raise SecurityError(f"Root '{root}' is not in configured workspace roots")
    else:
        if not config.roots:
            raise ValueError("No workspace roots configured")
        root = config.roots[0].resolve()

    repo_dir = ensure_within_roots(root / req.name, [root])
    if repo_dir.exists():
        raise FileExistsError(f"Directory already exists: {repo_dir}")

    repo_dir.mkdir(parents=True, exist_ok=False)
    desc = req.description.strip() or f"{req.name} repository bootstrapped by Agent Hub."
    (repo_dir / "README.md").write_text(f"# {req.name}\n\n{desc}\n", encoding="utf-8")
    (repo_dir / ".gitignore").write_text(".venv/\n__pycache__/\nnode_modules/\n.env\n", encoding="utf-8")

    if req.template == "python-uv":
        (repo_dir / "pyproject.toml").write_text(
            f'[project]\nname = "{req.name}"\nversion = "0.1.0"\nrequires-python = ">=3.12"\ndependencies = []\n',
            encoding="utf-8",
        )
        pkg_name = req.name.replace("-", "_")
        (repo_dir / "src" / pkg_name).mkdir(parents=True, exist_ok=True)
        (repo_dir / "src" / pkg_name / "__init__.py").write_text("", encoding="utf-8")
    elif req.template == "node-ts":
        (repo_dir / "package.json").write_text(
            f'{{\n  "name": "{req.name}",\n  "version": "0.1.0",\n  "type": "module"\n}}\n',
            encoding="utf-8",
        )
        (repo_dir / "src").mkdir(exist_ok=True)
    elif req.template == "go":
        (repo_dir / "go.mod").write_text(f"module {req.name}\n\ngo 1.23\n", encoding="utf-8")

    if req.agents_md:
        (repo_dir / "AGENTS.md").write_text(req.agents_md, encoding="utf-8")
    else:
        (repo_dir / "AGENTS.md").write_text(
            f"# {req.name} — Agent Instructions\n\n- Follow repository conventions and run tests before committing.\n",
            encoding="utf-8",
        )

    # Attach chosen skills/subagents directly
    allowed = config.allowed_write_roots()
    now = utc_now_iso()
    for asset_id in req.attach_asset_ids:
        asset = await db.get_asset(asset_id)
        if asset is None or asset.kind not in ("skill", "subagent"):
            continue
        dests = _target_destinations(repo_dir, asset, req.attach_convention, is_global=False)
        for dest in dests:
            safe_dest = ensure_within_roots(dest, allowed)
            copied_sha = _install_one(Path(asset.path), safe_dest, req.attach_mode, overwrite=True)
            link = AssetLinkInfo(
                id=f"lnk_{uuid.uuid4().hex[:12]}",
                source_asset_id=asset.id,
                source_path=asset.path,
                target_repo_id=None,
                target_path=str(safe_dest),
                mode=req.attach_mode,
                copied_sha256=copied_sha,
                drift_status="in_sync",
                created_at=now,
            )
            await db.upsert_link(link)

    if req.init_git:
        subprocess.run(["git", "init", "-q"], cwd=str(repo_dir), check=False)

    return repo_dir
