from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from agent_hub.models import AssetInfo, WorktreeDiffInfo

EPHEMERAL_MARKER_FILE = "agent-hub-ephemeral.txt"


class WorktreeError(RuntimeError):
    """Raised when git worktree setup, diff, or apply fails."""


SAFE_GIT_BASE_FLAGS: tuple[str, ...] = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "protocol.ext.allow=never",
)
SAFE_GIT_NO_NET_FLAGS: tuple[str, ...] = (
    "-c",
    "core.sshCommand=/bin/false",
    "-c",
    "credential.helper=",
)


def _git(
    cwd: Path,
    args: list[str],
    *,
    check: bool = True,
    allow_network_auth: bool = False,
) -> subprocess.CompletedProcess[str]:
    flags = list(SAFE_GIT_BASE_FLAGS)
    if not allow_network_auth:
        flags.extend(SAFE_GIT_NO_NET_FLAGS)
    proc = subprocess.run(
        ["git", *flags, "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise WorktreeError(
            f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc


def _resolve_git_dir(work_dir: Path) -> Path | None:
    if not is_git_repo(work_dir):
        return None
    proc = _git(work_dir, ["rev-parse", "--git-dir"], check=False)
    if proc.returncode != 0:
        return None
    git_dir = Path(proc.stdout.strip())
    if not git_dir.is_absolute():
        git_dir = (work_dir / git_dir).resolve()
    return git_dir


def _load_ephemeral_prefixes(work_dir: Path) -> list[str]:
    git_dir = _resolve_git_dir(work_dir)
    if git_dir is None:
        return []
    marker = git_dir / EPHEMERAL_MARKER_FILE
    if not marker.is_file():
        return []
    try:
        return [
            ln.strip().rstrip("/")
            for ln in marker.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
    except OSError:
        return []


def _is_ephemeral_relpath(rel: str, prefixes: list[str]) -> bool:
    norm = rel.strip().strip('"').rstrip("/")
    for pref in prefixes:
        if norm == pref or norm.startswith(pref + "/"):
            return True
    return False


def is_git_repo(path: Path) -> bool:
    if not (path / ".git").exists():
        return False
    res = _git(path, ["rev-parse", "--is-inside-work-tree"], check=False)
    return res.returncode == 0 and res.stdout.strip() == "true"


def has_commits(path: Path) -> bool:
    res = _git(path, ["rev-parse", "--verify", "HEAD"], check=False)
    return res.returncode == 0


def is_git_dirty(path: Path) -> bool:
    if not is_git_repo(path):
        return False
    res = _git(path, ["status", "--porcelain"], check=False)
    return res.returncode == 0 and bool(res.stdout.strip())


def create_worktree(target_repo: Path, worktrees_dir: Path, run_id: str) -> tuple[Path, str]:
    if not is_git_repo(target_repo):
        raise WorktreeError(f"Target '{target_repo}' is not a Git repository")
    if not has_commits(target_repo):
        raise WorktreeError(f"Target repository '{target_repo}' has no commits yet; cannot create worktree")

    worktrees_dir.mkdir(parents=True, exist_ok=True)
    wt_path = (worktrees_dir / run_id).resolve()
    branch_name = f"agent-hub/{run_id}"
    _git(target_repo, ["worktree", "add", "-b", branch_name, str(wt_path), "HEAD"])
    return wt_path, branch_name


def stage_ephemeral_assets(work_dir: Path, assets: list[AssetInfo]) -> list[Path]:
    """Temporarily stage skills/subagents inside a worktree and record them so diff/apply ignores them."""
    staged: list[Path] = []
    staged_relpaths: list[str] = []
    for asset in assets:
        src = Path(asset.path)
        if not src.exists():
            continue
        if asset.kind == "skill":
            for rel_parent in (Path(".agents/skills"), Path(".claude/skills")):
                dest = work_dir / rel_parent / src.name
                if dest.exists() or dest.is_symlink():
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(str(src.resolve()), str(dest))
                staged.append(dest)
                staged_relpaths.append((rel_parent / src.name).as_posix())
        elif asset.kind == "subagent":
            for rel_parent in (Path(".claude/agents"), Path(".agents/agents")):
                dest = work_dir / rel_parent / src.name
                if dest.exists() or dest.is_symlink():
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(str(src.resolve()), str(dest))
                staged.append(dest)
                staged_relpaths.append((rel_parent / src.name).as_posix())

    if staged_relpaths:
        git_dir = _resolve_git_dir(work_dir)
        if git_dir is not None:
            marker = git_dir / EPHEMERAL_MARKER_FILE
            existing = set(_load_ephemeral_prefixes(work_dir))
            additions = [p for p in staged_relpaths if p not in existing]
            if additions:
                with marker.open("a", encoding="utf-8") as fh:
                    for entry in additions:
                        fh.write(f"{entry}\n")
    return staged


def get_worktree_diff(run_id: str, worktree_path: Path | None, branch: str | None) -> WorktreeDiffInfo:
    if worktree_path is None or not worktree_path.is_dir():
        return WorktreeDiffInfo(run_id=run_id, worktree_path=None, branch=branch)

    ephemeral_prefixes = _load_ephemeral_prefixes(worktree_path)

    status_proc = _git(worktree_path, ["status", "--porcelain", "--untracked-files=all"], check=False)
    status_lines = [ln for ln in status_proc.stdout.splitlines() if ln.strip()]
    changed_files: list[str] = []
    for ln in status_lines:
        rel = ln[3:].strip().strip('"')
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip().strip('"')
        if not _is_ephemeral_relpath(rel, ephemeral_prefixes):
            changed_files.append(rel)

    diff_proc = _git(worktree_path, ["diff", "HEAD"], check=False)
    diff_text = diff_proc.stdout

    # Include untracked files (excluding staged ephemeral assets) as synthetic unified diff blocks
    untracked = _git(worktree_path, ["ls-files", "--others", "--exclude-standard"], check=False)
    for rel in [ln.strip() for ln in untracked.stdout.splitlines() if ln.strip()]:
        if _is_ephemeral_relpath(rel, ephemeral_prefixes):
            continue
        fpath = worktree_path / rel
        if fpath.is_file() and not fpath.is_symlink() and fpath.stat().st_size <= 256_000:
            try:
                content = fpath.read_text(encoding="utf-8", errors="replace")
                lines = content.splitlines()
                body = "\n".join(f"+{ln}" for ln in lines)
                diff_text += (
                    f"\ndiff --git a/{rel} b/{rel}\n"
                    f"new file mode 100644\n"
                    f"--- /dev/null\n"
                    f"+++ b/{rel}\n"
                    f"@@ -0,0 +1,{len(lines)} @@\n"
                    f"{body}\n"
                )
            except OSError:
                continue

    return WorktreeDiffInfo(
        run_id=run_id,
        worktree_path=str(worktree_path),
        branch=branch,
        has_changes=bool(changed_files or diff_text.strip()),
        files=changed_files,
        diff=diff_text,
    )


def apply_worktree_changes(target_repo: Path, worktree_path: Path) -> list[str]:
    """Copy modified & new files from worktree back into target_repo safely (excluding ephemeral assets)."""
    if not worktree_path.is_dir():
        raise WorktreeError("Worktree no longer exists")
    if not target_repo.is_dir():
        raise WorktreeError("Target repository does not exist")

    ephemeral_prefixes = _load_ephemeral_prefixes(worktree_path)
    status_proc = _git(worktree_path, ["status", "--porcelain", "--untracked-files=all"])
    applied: list[str] = []
    for line in status_proc.stdout.splitlines():
        if not line.strip():
            continue
        code = line[:2]
        rel = line[3:].strip().strip('"')
        if " -> " in rel:
            old_rel, rel = [p.strip().strip('"') for p in rel.split(" -> ", 1)]
            if _is_ephemeral_relpath(rel, ephemeral_prefixes):
                continue
            old_target = target_repo / old_rel
            if old_target.exists():
                old_target.unlink()
        if _is_ephemeral_relpath(rel, ephemeral_prefixes):
            continue
        src = worktree_path / rel
        dst = target_repo / rel
        if "D" in code and not src.exists():
            if dst.exists():
                dst.unlink()
            applied.append(f"deleted: {rel}")
        elif src.is_file() and not src.is_symlink():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            applied.append(f"updated: {rel}")
    return applied


def discard_worktree(target_repo: Path, worktree_path: Path | None, branch: str | None) -> None:
    if worktree_path is not None and worktree_path.exists():
        _git(target_repo, ["worktree", "remove", "--force", str(worktree_path)], check=False)
        if worktree_path.exists():
            shutil.rmtree(worktree_path, ignore_errors=True)
    if branch:
        _git(target_repo, ["branch", "-D", branch], check=False)
