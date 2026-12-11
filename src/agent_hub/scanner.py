from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tomllib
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
SKIP_AUTO_CLI_NAMES = {"agent-hub"}
SKIP_AUTO_SUBCOMMANDS = {
    "mcp",
    "ui",
    "serve",
    "server",
    "install-completion",
    "show-completion",
    "help",
}
REPO_ARG_SUBCOMMANDS = {
    "scan",
    "remediate",
    "profile",
    "probe",
    "triage",
    "audit",
    "check",
    "analyze",
    "analyse",
    "fix",
    "lint",
    "verify-patch",
    "sync-advisories",
}
RICH_CMD_ROW_RE = re.compile(r"^[│|]\s+([a-z][a-z0-9_-]{1,30})\s{2,}(.+?)\s*[│|]?$")
PLAIN_CMD_ROW_RE = re.compile(r"^\s{2,4}([a-z][a-z0-9_-]{1,30})\s{2,}(.+)$")
OPTION_ROW_RE = re.compile(
    r"^[│|\s]*(\*?)\s*(--[a-z][a-z0-9-]{1,40})(?:(?:\s+-[a-zA-Z])?(?:\s+(--no-[a-z0-9-]+))?)?(?:\s+(<[^>]+>|[A-Z][A-Z0-9_]+))?(?:\s+(.+?))?\s*[│|]?$"
)
ARG_ROW_RE = re.compile(
    r"^[│|\s]*(\*?)\s+([a-zA-Z][a-zA-Z0-9_-]{0,30})\s+(<[^>]+>|[A-Z][A-Z0-9_]+)?(?:\s*(.+?))?\s*[│|]?$"
)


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


def _run_help_probe(cmd: list[str], cwd: Path) -> str:
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    env["TERM"] = "dumb"
    env["COLUMNS"] = "140"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    try:
        proc = subprocess.run(
            [*cmd, "--help"],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.0,
            check=False,
        )
        return (proc.stdout or proc.stderr or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _parse_help_subcommands(help_text: str) -> list[tuple[str, str]]:
    """Extract (subcommand, description) pairs from Typer/Rich, Click, or argparse --help text."""
    subcommands: list[tuple[str, str]] = []
    seen: set[str] = set()
    in_commands = False

    for raw_line in help_text.splitlines():
        line = raw_line.rstrip()
        lower = line.lower()
        if "commands" in lower and (
            line.strip().startswith("╭")
            or line.strip().endswith("commands:")
            or line.strip().startswith("commands:")
            or "─ commands ─" in lower
        ):
            in_commands = True
            continue
        if in_commands and (line.strip().startswith("╰") or (line.strip() and not line[0].isspace() and not line.strip().startswith(("│", "|")))):
            if "options" in lower or line.strip().startswith("╰"):
                in_commands = False
                continue

        if not in_commands:
            continue

        m = RICH_CMD_ROW_RE.match(line) or PLAIN_CMD_ROW_RE.match(line)
        if not m:
            continue
        cmd_name = m.group(1).strip()
        desc = m.group(2).strip().rstrip("│|").strip()
        if cmd_name.startswith("-") or cmd_name in seen or cmd_name in SKIP_AUTO_SUBCOMMANDS:
            continue
        seen.add(cmd_name)
        subcommands.append((cmd_name, desc))
    return subcommands


def _parse_subcommand_help(
    sub_name: str, sub_desc: str, sub_help: str
) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """Parse subcommand --help to extract:
    - takes_repo: whether a positional target repo path is expected
    - extra_pos_args: any other required positional args
    - required_options: list of required CLI options (--flag, type, description)
    - output_flag: '--out' or '--output-dir' if supported
    """
    takes_repo = False
    extra_pos_args: list[dict[str, Any]] = []
    required_options: list[dict[str, Any]] = []
    output_flag: str | None = None

    section: str | None = None
    last_opt: dict[str, Any] | None = None

    for raw_line in sub_help.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        lower = stripped.lower()

        if stripped.startswith("╭"):
            if "arguments" in lower:
                section = "arguments"
            elif "options" in lower:
                section = "options"
            else:
                section = None
            last_opt = None
            continue
        if stripped.startswith("╰"):
            section = None
            last_opt = None
            continue
        if lower in ("arguments:", "positional arguments:"):
            section = "arguments"
            last_opt = None
            continue
        if lower in ("options:", "optional arguments:"):
            section = "options"
            last_opt = None
            continue

        if section == "arguments":
            m = ARG_ROW_RE.match(line)
            if not m:
                continue
            star, arg_name, type_hint, desc = (
                m.group(1),
                m.group(2).strip(),
                (m.group(3) or "").strip(),
                (m.group(4) or "").strip().rstrip("│|").strip(),
            )
            low_arg = arg_name.lower()
            is_req = star == "*" or "[required]" in desc.lower()
            if low_arg in ("repo", "target", "target_repo", "repo_path", "repository", "project") or "<dir>" in type_hint.lower():
                takes_repo = True
            elif is_req:
                extra_pos_args.append(
                    {
                        "key": low_arg.replace("-", "_"),
                        "label": arg_name,
                        "type": "path" if any(t in type_hint.lower() for t in ("path", "file", "dir")) else "string",
                        "description": desc.replace("[required]", "").strip(),
                    }
                )

        elif section == "options":
            m = OPTION_ROW_RE.match(line)
            if m and m.group(2):
                star = m.group(1)
                flag = m.group(2)
                type_hint = (m.group(4) or "").strip()
                desc = (m.group(5) or "").strip().rstrip("│|").strip()

                if flag in ("--out", "--output-dir") and output_flag is None:
                    output_flag = flag

                is_req = star == "*" or "[required]" in desc.lower()
                opt_entry = {
                    "flag": flag,
                    "key": flag.lstrip("-").replace("-", "_"),
                    "type": (
                        "path"
                        if any(t in type_hint.lower() for t in ("path", "file", "dir"))
                        else "integer"
                        if "int" in type_hint.lower()
                        else "string"
                    ),
                    "description": desc.replace("[required]", "").strip(),
                    "required": is_req,
                }
                if is_req and flag not in ("--help", "--out", "--output-dir"):
                    required_options.append(opt_entry)
                    last_opt = opt_entry
                else:
                    last_opt = None
            elif last_opt is not None:
                # Continuation line for wrapped option description
                cont = stripped.strip("│|").strip()
                if cont and "[required]" in cont.lower():
                    cont = cont.replace("[required]", "").strip()
                if cont and not cont.startswith("-"):
                    last_opt["description"] = (last_opt["description"] + " " + cont).strip()

    # Fallback heuristic for non-Rich argparse/Click help text
    sub_help_low = sub_help.lower()
    if not takes_repo and not extra_pos_args:
        if (
            sub_name in REPO_ARG_SUBCOMMANDS
            or "target_repo" in sub_help_low
            or "repo_path" in sub_help_low
            or "{repo}" in sub_help_low
            or "<repo>" in sub_help_low
        ):
            takes_repo = True
    if output_flag is None:
        if "--out " in sub_help or "--out\t" in sub_help or "[--out" in sub_help:
            output_flag = "--out"
        elif "--output-dir" in sub_help:
            output_flag = "--output-dir"

    return takes_repo, extra_pos_args, required_options, output_flag


def _auto_detect_python_engines(
    repo_dir: Path,
    *,
    repo_id: str,
    repo_name: str,
    now: str,
) -> list[AssetInfo]:
    pyproject = repo_dir / "pyproject.toml"
    if not pyproject.is_file():
        return []
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []

    scripts: dict[str, str] = {}
    proj = data.get("project", {})
    if isinstance(proj, dict) and isinstance(proj.get("scripts"), dict):
        scripts.update({str(k): str(v) for k, v in proj["scripts"].items()})
    poetry = data.get("tool", {}).get("poetry", {}) if isinstance(data.get("tool"), dict) else {}
    if isinstance(poetry, dict) and isinstance(poetry.get("scripts"), dict):
        scripts.update({str(k): str(v) for k, v in poetry["scripts"].items()})

    if not scripts:
        return []

    project_desc = str(proj.get("description") or "") if isinstance(proj, dict) else ""
    results: list[AssetInfo] = []

    for script_name, target in scripts.items():
        if script_name in SKIP_AUTO_CLI_NAMES:
            continue
        low_name = script_name.lower()
        low_target = target.lower()
        if "mcp" in low_name or "mcp_server" in low_target or "mcp-server" in low_name:
            continue

        # Prefer installed repo virtualenv binary for fast offline execution (POSIX bin/ + Windows Scripts/)
        bin_candidates = [
            repo_dir / ".venv" / "Scripts" / f"{script_name}.exe",
            repo_dir / ".venv" / "Scripts" / f"{script_name}.cmd",
            repo_dir / ".venv" / "Scripts" / script_name,
            repo_dir / "venv" / "Scripts" / f"{script_name}.exe",
            repo_dir / "venv" / "Scripts" / script_name,
            repo_dir / ".venv" / "bin" / script_name,
            repo_dir / "venv" / "bin" / script_name,
        ]
        found_bin = next((cand for cand in bin_candidates if cand.is_file()), None)
        if found_bin is not None:
            if os.name == "nt" and found_bin.suffix.lower() not in (".exe", ".cmd", ".bat"):
                base_cmd = [sys.executable, str(found_bin)]
            else:
                base_cmd = [str(found_bin)]
            can_probe = True
        elif shutil.which("uv"):
            base_cmd = ["uv", "run", script_name]
            can_probe = False
        else:
            continue

        help_text = _run_help_probe(base_cmd, repo_dir) if can_probe else ""
        subcommands = _parse_help_subcommands(help_text) if help_text else []

        if subcommands:
            for sub_name, sub_desc in subcommands:
                sub_help = _run_help_probe([*base_cmd, sub_name], repo_dir) if can_probe else ""
                takes_repo, extra_pos_args, required_options, output_flag = _parse_subcommand_help(
                    sub_name, sub_desc, sub_help
                )
                is_interactive = any(
                    kw in (sub_desc + " " + sub_help).lower()
                    for kw in ("interactive", "terminal ui", "tui", "rich tui")
                )

                cmd_argv = [*base_cmd, sub_name]
                inputs: dict[str, Any] = {}
                if takes_repo:
                    cmd_argv.append("{{inputs.target_repo}}")
                    inputs["target_repo"] = {
                        "type": "repo",
                        "label": "Target Repository",
                        "required": True,
                    }
                for pos in extra_pos_args:
                    cmd_argv.append(f"{{{{inputs.{pos['key']}}}}}")
                    inputs[pos["key"]] = {
                        "type": pos["type"],
                        "label": pos["label"],
                        "description": pos["description"],
                        "required": True,
                    }
                for opt in required_options:
                    cmd_argv.extend([opt["flag"], f"{{{{inputs.{opt['key']}}}}}"])
                    inputs[opt["key"]] = {
                        "type": opt["type"],
                        "label": opt["flag"],
                        "description": opt["description"],
                        "required": True,
                    }
                if output_flag:
                    cmd_argv.extend([output_flag, "{{run.artifact_dir}}"])
                cmd_argv.append("{{inputs.extra_args}}")
                inputs["extra_args"] = {
                    "type": "string",
                    "label": "Extra CLI Arguments (optional)",
                    "description": "Additional flags passed safely as argv tokens",
                    "required": False,
                    "default": "",
                }

                eng_id = f"auto-{script_name}-{sub_name}"
                eng_def = EngineDefinition(
                    id=eng_id,
                    name=f"{script_name} {sub_name}",
                    description=sub_desc or project_desc or f"Auto-detected CLI subcommand from {repo_name}",
                    cwd=str(repo_dir.resolve()),
                    command=cmd_argv,
                    execution={
                        "mode": "pty" if is_interactive else "stream",
                        "default_isolation": "direct",
                        "mutates_target": False,
                        "timeout_seconds": 1800,
                    },
                    env={"load_engine_dotenv": True, "load_target_dotenv": False},
                    inputs=inputs,
                    artifacts=["**/*.md", "**/*.sarif", "**/*.patch", "**/*.json"] if output_flag else [],
                    source_manifest=str(pyproject),
                )
                meta = eng_def.model_dump()
                meta["auto_detected"] = True
                results.append(
                    AssetInfo(
                        id=f"engine_{eng_def.id}",
                        kind="cli-engine",
                        name=eng_def.name,
                        description=eng_def.description,
                        repo_id=repo_id,
                        repo_name=repo_name,
                        scope="repo",
                        path=str(pyproject),
                        content_sha256=hash_file(pyproject),
                        metadata=meta,
                        last_scanned_at=now,
                    )
                )
        else:
            eng_id = f"auto-{script_name}"
            eng_def = EngineDefinition(
                id=eng_id,
                name=script_name,
                description=project_desc or f"Auto-detected Python CLI from {repo_name}",
                cwd=str(repo_dir.resolve()),
                command=[*base_cmd, "{{inputs.target_repo}}", "{{inputs.extra_args}}"],
                execution={
                    "mode": "stream",
                    "default_isolation": "direct",
                    "mutates_target": False,
                    "timeout_seconds": 1800,
                },
                env={"load_engine_dotenv": True, "load_target_dotenv": False},
                inputs={
                    "target_repo": {
                        "type": "repo",
                        "label": "Target Repository",
                        "required": False,
                    },
                    "extra_args": {
                        "type": "string",
                        "label": "CLI Arguments (optional)",
                        "required": False,
                        "default": "",
                    },
                },
                source_manifest=str(pyproject),
            )
            meta = eng_def.model_dump()
            meta["auto_detected"] = True
            results.append(
                AssetInfo(
                    id=f"engine_{eng_def.id}",
                    kind="cli-engine",
                    name=eng_def.name,
                    description=eng_def.description,
                    repo_id=repo_id,
                    repo_name=repo_name,
                    scope="repo",
                    path=str(pyproject),
                    content_sha256=hash_file(pyproject),
                    metadata=meta,
                    last_scanned_at=now,
                )
            )
    return results


def _auto_detect_node_engines(
    repo_dir: Path,
    *,
    repo_id: str,
    repo_name: str,
    now: str,
) -> list[AssetInfo]:
    pkg_json = repo_dir / "package.json"
    if not pkg_json.is_file():
        return []
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict) or not data.get("bin"):
        return []

    raw_bin = data["bin"]
    bins: dict[str, str] = {}
    if isinstance(raw_bin, str):
        bins[str(data.get("name") or repo_name).split("/")[-1]] = raw_bin
    elif isinstance(raw_bin, dict):
        bins = {str(k): str(v) for k, v in raw_bin.items()}

    desc = str(data.get("description") or "")
    results: list[AssetInfo] = []
    for bin_name, rel_script in bins.items():
        if bin_name in SKIP_AUTO_CLI_NAMES or "mcp" in bin_name.lower():
            continue
        script_path = (repo_dir / rel_script).resolve()
        if not script_path.is_file():
            continue
        eng_id = f"auto-node-{bin_name}"
        eng_def = EngineDefinition(
            id=eng_id,
            name=bin_name,
            description=desc or f"Auto-detected Node.js CLI from {repo_name}",
            cwd=str(repo_dir.resolve()),
            command=["node", str(script_path), "{{inputs.target_repo}}", "{{inputs.extra_args}}"],
            execution={
                "mode": "stream",
                "default_isolation": "direct",
                "mutates_target": False,
                "timeout_seconds": 1800,
            },
            env={"load_engine_dotenv": True, "load_target_dotenv": False},
            inputs={
                "target_repo": {
                    "type": "repo",
                    "label": "Target Repository",
                    "required": False,
                },
                "extra_args": {
                    "type": "string",
                    "label": "CLI Arguments (optional)",
                    "required": False,
                    "default": "",
                },
            },
            source_manifest=str(pkg_json),
        )
        meta = eng_def.model_dump()
        meta["auto_detected"] = True
        results.append(
            AssetInfo(
                id=f"engine_{eng_def.id}",
                kind="cli-engine",
                name=eng_def.name,
                description=eng_def.description,
                repo_id=repo_id,
                repo_name=repo_name,
                scope="repo",
                path=str(pkg_json),
                content_sha256=hash_file(pkg_json),
                metadata=meta,
                last_scanned_at=now,
            )
        )
    return results


def scan_workspace(config: HubConfig) -> tuple[list[RepoInfo], list[AssetInfo]]:
    now = utc_now_iso()
    ignore_dirs = set(config.ignore_dirs)
    ignore_globs = list(config.ignore_globs)

    repos: list[RepoInfo] = []
    assets: list[AssetInfo] = []
    seen_repo_paths: set[str] = set()
    seen_asset_paths: set[str] = set()
    engines_by_id: dict[str, AssetInfo] = {}

    repo_containers: list[tuple[Path, bool]] = [(r, True) for r in config.roots]
    if config.cloned_repos_dir.is_dir():
        repo_containers.append((config.cloned_repos_dir, False))

    for root, scan_root_assets in repo_containers:
        if not root.is_dir():
            continue

        if scan_root_assets:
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

    # Central config-installed Skills & Subagents (~/.config/agent-hub/skills & agents)
    # Always scanned even when include_global_dirs=False so Goal-installed capabilities are immediately discoverable.
    cfg_skills_dir = config.config_dir / "skills"
    if cfg_skills_dir.is_dir():
        for child in sorted(cfg_skills_dir.iterdir()):
            if child.name.startswith(".") or _is_ignored(child, ignore_dirs, ignore_globs):
                continue
            if child.is_dir() or child.is_symlink():
                key = str(child)
                if key not in seen_asset_paths:
                    asset = _scan_skill_dir(
                        child,
                        repo_id=None,
                        repo_name="Central Registry",
                        scope="global",
                        now=now,
                    )
                    if asset is not None:
                        seen_asset_paths.add(key)
                        assets.append(asset)
    cfg_agents_dir = config.config_dir / "agents"
    if cfg_agents_dir.is_dir():
        for child in sorted(cfg_agents_dir.iterdir()):
            if child.suffix.lower() != ".md":
                continue
            key = str(child)
            if key not in seen_asset_paths:
                asset = _scan_subagent_file(
                    child,
                    repo_id=None,
                    repo_name="Central Registry",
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

    # Auto-detect CLI engines from pyproject.toml / package.json for repos without explicit manifests
    explicit_repo_ids = {e.repo_id for e in engines_by_id.values() if e.repo_id}
    for repo in repos:
        if repo.id in explicit_repo_ids:
            continue
        repo_path = Path(repo.path)
        for eng in _auto_detect_python_engines(
            repo_path, repo_id=repo.id, repo_name=repo.name, now=now
        ):
            engines_by_id.setdefault(eng.id, eng)
        for eng in _auto_detect_node_engines(
            repo_path, repo_id=repo.id, repo_name=repo.name, now=now
        ):
            engines_by_id.setdefault(eng.id, eng)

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

    watch_roots = list(config.roots)
    if config.cloned_repos_dir.is_dir():
        watch_roots.append(config.cloned_repos_dir)
    for root in watch_roots:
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

    _add_skill_tree(config.config_dir / "skills")
    _add(config.config_dir / "agents")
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
