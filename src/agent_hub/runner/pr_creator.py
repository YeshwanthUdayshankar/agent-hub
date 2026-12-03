"""1-Click Worktree -> GitHub / GitLab Pull Request generator with Security & Provenance Scorecard."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from agent_hub.runner.worktree import (
    _git,
    _is_ephemeral_relpath,
    _load_ephemeral_prefixes,
    get_worktree_diff,
)


class CreatePrRequest(BaseModel):
    repo_id: str | None = None
    title: str | None = None
    body_md: str | None = None
    base_branch: str | None = None
    commit_message: str | None = None
    draft: bool = False
    dry_run: bool = True


class CreatePrResponse(BaseModel):
    dry_run: bool
    provider: Literal["github", "gitlab", "generic"] = "generic"
    repo_name: str
    branch: str
    base_branch: str
    remote_url: str | None = None
    title: str
    body_md: str
    changed_files: list[str] = Field(default_factory=list)
    gh_available: bool = False
    glab_available: bool = False
    committed: bool = False
    pushed: bool = False
    pr_url: str | None = None
    compare_url: str | None = None
    commands: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def _detect_remote_info(repo_path: Path) -> tuple[str | None, Literal["github", "gitlab", "generic"], str | None]:
    """Return `(remote_url, provider, https_base_url)` for `origin`."""
    proc = _git(repo_path, ["remote", "get-url", "origin"], check=False)
    url = proc.stdout.strip() if proc.returncode == 0 else ""
    if not url:
        return None, "generic", None

    https_base: str | None = None
    m_ssh = re.match(r"^git@([^:]+):(.+?)(?:\.git)?$", url)
    m_https = re.match(r"^https?://([^/]+)/(.+?)(?:\.git)?$", url)
    host = ""
    slug = ""
    if m_ssh:
        host, slug = m_ssh.group(1).lower(), m_ssh.group(2).strip("/")
        https_base = f"https://{host}/{slug}"
    elif m_https:
        host, slug = m_https.group(1).lower(), m_https.group(2).strip("/")
        https_base = f"https://{host}/{slug}"

    if "github" in host:
        return url, "github", https_base
    if "gitlab" in host:
        return url, "gitlab", https_base
    return url, "generic", https_base


def _detect_base_branch(target_repo: Path) -> str:
    # Try origin/HEAD symbolic-ref first, then current branch of target repo, else main
    sym = _git(target_repo, ["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], check=False)
    if sym.returncode == 0 and sym.stdout.strip():
        return sym.stdout.strip().removeprefix("origin/")
    cur = _git(target_repo, ["rev-parse", "--abbrev-ref", "HEAD"], check=False)
    if cur.returncode == 0 and cur.stdout.strip() and cur.stdout.strip() != "HEAD":
        return cur.stdout.strip()
    return "main"


def render_provenance_pr_body(
    *,
    summary: str,
    changed_files: list[str],
    security_profile: str | None = None,
    sandbox_backend: str | None = None,
    alerts_count: int = 0,
    blocked_count: int = 0,
    outbound_hosts: list[str] | None = None,
    report_excerpt: str | None = None,
    source_label: str = "Agent Hub",
) -> str:
    lines: list[str] = [
        "## Summary",
        summary.strip() or "Automated changes prepared in an isolated Agent Hub Git worktree.",
        "",
    ]
    if report_excerpt:
        lines.extend(
            [
                "## Synthesized Report",
                report_excerpt.strip()[:1800],
                "",
            ]
        )

    lines.append(f"## Changed Files ({len(changed_files)})")
    for f in changed_files[:40]:
        lines.append(f"- `{f}`")
    if len(changed_files) > 40:
        lines.append(f"- *...and {len(changed_files) - 40} more file(s)*")
    lines.append("")

    hosts_str = ", ".join(f"`{h}`" for h in (outbound_hosts or [])[:8]) or "None"
    lines.extend(
        [
            "## Agent Hub Security & Provenance Scorecard",
            "| Control | Result |",
            "|---|---|",
            f"| Source | {source_label} |",
            f"| Security Profile | `{security_profile or 'safe_sandbox'}` |",
            f"| OS Sandbox Backend | `{sandbox_backend or 'bwrap'}` |",
            f"| OS Audit Alerts | **{alerts_count}** |",
            f"| Blocked Actions | **{blocked_count}** |",
            f"| Outbound Hosts Contacted | {hosts_str} |",
            "",
            "_Generated locally by [Agent Hub](https://github.com/YeshwanthUdayshankar/agent-hub) — human-reviewed worktree PR._",
        ]
    )
    return "\n".join(lines) + "\n"


def _ensure_git_identity(wt_path: Path) -> list[str]:
    """Return extra `-c` git flags if the repo has no user.name / user.email configured."""
    extra: list[str] = []
    name_proc = _git(wt_path, ["config", "user.name"], check=False)
    if name_proc.returncode != 0 or not name_proc.stdout.strip():
        extra.extend(["-c", "user.name=Agent Hub"])
    email_proc = _git(wt_path, ["config", "user.email"], check=False)
    if email_proc.returncode != 0 or not email_proc.stdout.strip():
        extra.extend(["-c", "user.email=agent-hub@local"])
    return extra


def create_or_preview_worktree_pr(
    *,
    run_or_goal_id: str,
    repo_name: str,
    target_repo: Path,
    worktree_path: Path,
    branch: str,
    default_title: str,
    default_body_md: str,
    req: CreatePrRequest,
) -> CreatePrResponse:
    if not worktree_path.is_dir():
        raise FileNotFoundError(f"Worktree directory not found: {worktree_path}")

    diff_info = get_worktree_diff(run_or_goal_id, worktree_path, branch)
    changed_files = list(diff_info.files)
    remote_url, provider, https_base = _detect_remote_info(target_repo)
    base_branch = (req.base_branch or "").strip() or _detect_base_branch(target_repo)
    title = (req.title or "").strip() or default_title
    body_md = (req.body_md or "").strip() or default_body_md
    gh_bin = shutil.which("gh")
    glab_bin = shutil.which("glab")

    compare_url: str | None = None
    if https_base:
        if provider == "github":
            compare_url = f"{https_base}/compare/{base_branch}...{branch}?expand=1"
        elif provider == "gitlab":
            compare_url = f"{https_base}/-/merge_requests/new?merge_request[source_branch]={branch}&merge_request[target_branch]={base_branch}"

    commands = [
        f"git -C {worktree_path} push -u origin {branch}",
        (
            f'gh pr create --base {base_branch} --head {branch} --title "{title}"'
            + (" --draft" if req.draft else "")
            if provider == "github"
            else f'glab mr create --target-branch {base_branch} --source-branch {branch} --title "{title}"'
            if provider == "gitlab"
            else f"# Open a Pull Request comparing {base_branch} <- {branch}"
        ),
    ]
    notes: list[str] = []
    if not remote_url:
        notes.append("No git 'origin' remote configured on this repository.")

    if req.dry_run:
        return CreatePrResponse(
            dry_run=True,
            provider=provider,
            repo_name=repo_name,
            branch=branch,
            base_branch=base_branch,
            remote_url=remote_url,
            title=title,
            body_md=body_md,
            changed_files=changed_files,
            gh_available=bool(gh_bin),
            glab_available=bool(glab_bin),
            compare_url=compare_url,
            commands=commands,
            notes=notes,
        )

    if not remote_url:
        raise ValueError("Cannot push PR: repository has no 'origin' git remote configured.")

    # 1. Stage and commit non-ephemeral changes inside the isolated worktree branch
    committed = False
    ephemeral_prefixes = _load_ephemeral_prefixes(worktree_path)
    stage_files = [f for f in changed_files if not _is_ephemeral_relpath(f, ephemeral_prefixes)]
    if stage_files:
        _git(worktree_path, ["add", "--", *stage_files])
        id_flags = _ensure_git_identity(worktree_path)
        commit_msg = (req.commit_message or "").strip() or title
        _git(worktree_path, [*id_flags, "commit", "-m", commit_msg])
        committed = True

    # 2. Push isolated worktree branch to origin
    _git(worktree_path, ["push", "-u", "origin", branch], allow_network_auth=True)
    pushed = True

    # 3. Create PR via gh / glab CLI if available
    pr_url: str | None = None
    if provider == "github" and gh_bin:
        gh_cmd = [
            gh_bin,
            "pr",
            "create",
            "--base",
            base_branch,
            "--head",
            branch,
            "--title",
            title,
            "--body",
            body_md,
        ]
        if req.draft:
            gh_cmd.append("--draft")
        proc = subprocess.run(gh_cmd, cwd=str(worktree_path), capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            out_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
            pr_url = out_lines[-1] if out_lines else compare_url
        else:
            notes.append(f"Branch pushed, but `gh pr create` returned an error: {proc.stderr.strip() or proc.stdout.strip()}")
    elif provider == "gitlab" and glab_bin:
        glab_cmd = [
            glab_bin,
            "mr",
            "create",
            "--target-branch",
            base_branch,
            "--source-branch",
            branch,
            "--title",
            title,
            "--description",
            body_md,
            "--yes",
        ]
        if req.draft:
            glab_cmd.append("--draft")
        proc = subprocess.run(glab_cmd, cwd=str(worktree_path), capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            for ln in proc.stdout.splitlines():
                if "http" in ln:
                    pr_url = ln.strip()
                    break
        else:
            notes.append(f"Branch pushed, but `glab mr create` returned an error: {proc.stderr.strip() or proc.stdout.strip()}")
    else:
        notes.append("Branch pushed to origin. Open the compare URL to finalize the Pull Request.")

    return CreatePrResponse(
        dry_run=False,
        provider=provider,
        repo_name=repo_name,
        branch=branch,
        base_branch=base_branch,
        remote_url=remote_url,
        title=title,
        body_md=body_md,
        changed_files=changed_files,
        gh_available=bool(gh_bin),
        glab_available=bool(glab_bin),
        committed=committed,
        pushed=pushed,
        pr_url=pr_url,
        compare_url=compare_url,
        commands=commands,
        notes=notes,
    )


def summarize_hosts_from_ledger(ledger: dict[str, Any] | None) -> list[str]:
    if not isinstance(ledger, dict):
        return []
    outbound = ledger.get("outbound")
    if not isinstance(outbound, dict):
        return []
    hosts = outbound.get("outbound_hosts")
    if not isinstance(hosts, list):
        return []
    return [str(h.get("host")) for h in hosts if isinstance(h, dict) and h.get("host")]
