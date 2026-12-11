from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import yaml

from agent_hub.config import HubConfig
from agent_hub.models import (
    AssetInfo,
    EngineDefinition,
    ExecMode,
    IsolationMode,
    RunnerAdapterInfo,
    RunRequest,
)
from agent_hub.scanner import parse_frontmatter

PLACEHOLDER_RE = re.compile(r"\{\{([a-zA-Z0-9_.-]+)\}\}")


@dataclass
class ExecutionPlan:
    asset_name: str
    adapter: str
    runner_cli: str | None
    cwd: Path
    command_argv: list[str]
    exec_mode: ExecMode
    isolation_mode: IsolationMode
    load_engine_dotenv: bool = False
    load_target_dotenv: bool = False
    engine_cwd: Path | None = None
    timeout_seconds: int = 1800
    stream_format: str = "text"
    keep_session_open: bool = False
    initial_prompt_display: str = ""
    composed_prompt: str | None = None
    extra_ro_dirs: list[Path] = field(default_factory=list)
    extra_rw_dirs: list[Path] = field(default_factory=list)
    extra_allowlist_hosts: list[str] = field(default_factory=list)
    extra_explicit_env_keys: set[str] = field(default_factory=set)
    run_mode: str = "direct"
    brain_id: str | None = None
    cli_command: str | None = None
    resolved_inputs: dict[str, Any] = field(default_factory=dict)


class RunnerAdapter(Protocol):
    id: str

    def detect_availability(self) -> list[RunnerAdapterInfo]: ...


@dataclass
class CliDriverSpec:
    id: str
    name: str
    binary: str
    stream_args: list[str]
    pty_args: list[str]
    auto_approve_args: list[str] = field(default_factory=list)
    resume_args: list[str] = field(default_factory=list)
    add_dir_flag: str | None = None
    model_flag: str | None = None
    version_args: list[str] = field(default_factory=lambda: ["--version"])
    stream_format: str = "text"


DEFAULT_CLI_DRIVERS: list[CliDriverSpec] = [
    CliDriverSpec(
        id="agy",
        name="Antigravity CLI (agy)",
        binary="agy",
        stream_args=["--output-format", "stream-json", "-p", "{{prompt}}"],
        pty_args=["-i", "{{prompt}}"],
        auto_approve_args=["--dangerously-skip-permissions"],
        resume_args=["--conversation", "{{session_id}}"],
        add_dir_flag="--add-dir",
        model_flag="--model",
        stream_format="stream-json",
    ),
    CliDriverSpec(
        id="gemini",
        name="Gemini CLI",
        binary="gemini",
        stream_args=["-o", "stream-json", "-p", "{{prompt}}"],
        pty_args=["-i", "{{prompt}}"],
        auto_approve_args=["--yolo"],
        resume_args=["--resume", "{{session_id}}"],
        add_dir_flag="--include-directories",
        model_flag="--model",
        stream_format="stream-json",
    ),
    CliDriverSpec(
        id="claude",
        name="Claude Code",
        binary="claude",
        stream_args=["--verbose", "--output-format", "stream-json", "-p", "{{prompt}}"],
        pty_args=["{{prompt}}"],
        auto_approve_args=["--dangerously-skip-permissions"],
        resume_args=["--resume", "{{session_id}}"],
        add_dir_flag="--add-dir",
        model_flag="--model",
        stream_format="stream-json",
    ),
    CliDriverSpec(
        id="codex",
        name="OpenAI Codex CLI",
        binary="codex",
        stream_args=["exec", "{{prompt}}"],
        pty_args=[],
        auto_approve_args=["--full-auto"],
        model_flag="--model",
    ),
    CliDriverSpec(
        id="opencode",
        name="OpenCode",
        binary="opencode",
        stream_args=["run", "{{prompt}}"],
        pty_args=[],
        model_flag="--model",
    ),
]


def load_cli_drivers(config: HubConfig) -> list[CliDriverSpec]:
    drivers = {d.id: d for d in DEFAULT_CLI_DRIVERS}
    if config.runners_config_path.is_file():
        try:
            raw = yaml.safe_load(config.runners_config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("coding_clis"), list):
                for item in raw["coding_clis"]:
                    if not isinstance(item, dict) or "id" not in item or "binary" not in item:
                        continue
                    drivers[item["id"]] = CliDriverSpec(
                        id=str(item["id"]),
                        name=str(item.get("name", item["id"])),
                        binary=str(item["binary"]),
                        stream_args=[str(a) for a in item.get("stream_args", ["{{prompt}}"])],
                        pty_args=[str(a) for a in item.get("pty_args", [])],
                        auto_approve_args=[str(a) for a in item.get("auto_approve_args", [])],
                        resume_args=[str(a) for a in item.get("resume_args", [])],
                        add_dir_flag=str(item["add_dir_flag"]) if item.get("add_dir_flag") else None,
                        model_flag=str(item["model_flag"]) if item.get("model_flag") else None,
                        version_args=[str(a) for a in item.get("version_args", ["--version"])],
                        stream_format=str(item.get("stream_format", "text")),
                    )
        except (OSError, yaml.YAMLError):
            pass
    return list(drivers.values())


_CODING_CLI_CACHE: dict[tuple[str, str, float], tuple[float, list[RunnerAdapterInfo]]] = {}
_CODING_CLI_CACHE_TTL_SEC = 30.0


def detect_coding_clis(
    config: HubConfig, *, force_refresh: bool = False
) -> list[RunnerAdapterInfo]:
    drivers_path = config.config_dir / "cli_drivers.yaml"
    try:
        drivers_mtime = drivers_path.stat().st_mtime if drivers_path.is_file() else 0.0
    except OSError:
        drivers_mtime = 0.0
    cache_key = (str(config.config_dir), os.environ.get("PATH", ""), drivers_mtime)
    now = time.monotonic()
    if not force_refresh:
        cached = _CODING_CLI_CACHE.get(cache_key)
        if cached is not None and (now - cached[0]) < _CODING_CLI_CACHE_TTL_SEC:
            return [item.model_copy() for item in cached[1]]

    results: list[RunnerAdapterInfo] = []
    for drv in load_cli_drivers(config):
        exe = shutil.which(drv.binary)
        version = None
        if exe:
            try:
                proc = subprocess.run(
                    [exe, *drv.version_args],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                    check=False,
                )
                out = (proc.stdout or proc.stderr).strip().splitlines()
                if out:
                    version = out[0][:80]
            except (OSError, subprocess.SubprocessError):
                pass
        results.append(
            RunnerAdapterInfo(
                id=drv.id,
                name=drv.name,
                kind="coding-cli",
                available=exe is not None,
                executable=exe,
                version=version,
                supports_pty=True,
                supports_stream=True,
            )
        )
    _CODING_CLI_CACHE[cache_key] = (now, [item.model_copy() for item in results])
    return results


def _render_token(token: str, context: dict[str, Any]) -> str:
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        cur: Any = context
        for part in key.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                raise ValueError(f"Unknown template variable '{{{{{key}}}}}'")
        if cur is None:
            return ""
        return str(cur)

    return PLACEHOLDER_RE.sub(_replace, token)


def build_cli_engine_plan(
    asset: AssetInfo,
    req: RunRequest,
    *,
    target_path: Path,
    run_id: str,
    artifact_dir: Path,
) -> ExecutionPlan:
    engine = EngineDefinition.model_validate(asset.metadata)
    validated_inputs: dict[str, Any] = {}

    for key, spec in engine.inputs.items():
        if key in req.inputs and req.inputs[key] not in (None, ""):
            val = req.inputs[key]
        elif spec.type == "repo" and not req.inputs.get(key):
            val = str(target_path)
        elif spec.default is not None:
            val = spec.default
        elif spec.required:
            raise ValueError(f"Missing required input '{key}' for engine '{engine.name}'")
        else:
            val = ""

        if spec.type == "enum" and val != "" and spec.values and str(val) not in spec.values:
            raise ValueError(f"Input '{key}' must be one of {spec.values}, got '{val}'")
        if spec.type == "integer" and val != "":
            val = int(val)
        if spec.type == "boolean":
            val = bool(val)
        validated_inputs[key] = val

    context = {
        "inputs": validated_inputs,
        "target_repo": str(target_path),
        "engine_repo": engine.cwd,
        "run": {
            "id": run_id,
            "artifact_dir": str(artifact_dir),
        },
    }

    argv: list[str] = []
    for tok in engine.command:
        if tok.strip() == "{{inputs.extra_args}}":
            extra_str = str(validated_inputs.get("extra_args") or "").strip()
            if extra_str:
                argv.extend(shlex.split(extra_str))
            continue
        rendered = _render_token(tok, context)
        if rendered != "":
            argv.append(rendered)

    if not argv:
        raise ValueError(f"Engine '{engine.id}' resolved to an empty command")

    exec_mode: ExecMode = req.exec_mode or engine.execution.mode
    isolation_mode: IsolationMode = req.isolation_mode or engine.execution.default_isolation
    rendered_cwd = _render_token(engine.cwd, context) if engine.cwd else str(target_path)
    engine_cwd = Path(rendered_cwd).expanduser().resolve()

    extra_ro: list[Path] = []
    if any("agent_hub." in a or "mcp_skill_auditor" in a or "web_search_agent" in a for a in argv):
        pkg_root = Path(__file__).resolve().parents[2]
        if pkg_root.is_dir():
            extra_ro.append(pkg_root)
        py_path = Path(sys.executable)
        if (py_path.parent.parent / "pyvenv.cfg").is_file():
            extra_ro.append(py_path.parent.parent)

    return ExecutionPlan(
        asset_name=engine.name,
        adapter="cli-engine",
        runner_cli=argv[0],
        cwd=engine_cwd,
        command_argv=argv,
        exec_mode=exec_mode,
        isolation_mode=isolation_mode,
        extra_ro_dirs=extra_ro,
        load_engine_dotenv=(
            req.load_engine_dotenv
            if req.load_engine_dotenv is not None
            else engine.env.load_engine_dotenv
        ),
        load_target_dotenv=req.load_target_dotenv or engine.env.load_target_dotenv,
        engine_cwd=engine_cwd,
        timeout_seconds=engine.execution.timeout_seconds,
        resolved_inputs=validated_inputs,
    )


def _extract_asset_linked_capability(asset: AssetInfo | None) -> tuple[Path | None, str | None]:
    """Extract optional `local_repo_path` and `mcp_server_id` from a Skill or Subagent's frontmatter."""
    if asset is None or asset.kind not in ("skill", "subagent"):
        return None, None
    p = Path(asset.path)
    md_path = (p / "SKILL.md") if (asset.kind == "skill" and p.is_dir()) else (p if p.is_file() else None)
    if md_path is None or not md_path.is_file():
        return None, None
    try:
        fm, _ = parse_frontmatter(md_path.read_text(encoding="utf-8", errors="ignore"))
    except OSError:
        return None, None
    raw_repo_path = str(fm.get("local_repo_path") or "").strip()
    linked_dir: Path | None = None
    if raw_repo_path:
        cand = Path(raw_repo_path).expanduser().resolve()
        if cand.is_dir():
            linked_dir = cand
    raw_mcp_id = str(fm.get("mcp_server_id") or "").strip() or None
    return linked_dir, raw_mcp_id


def _collect_extra_dirs(
    asset: AssetInfo | None,
    ephemeral_assets: list[AssetInfo],
    *,
    work_dir: Path,
    artifact_dir: Path | None = None,
) -> list[Path]:
    """Collect external directories (skills, subagents, instructions, cloned repos, artifacts) to expose via --add-dir."""
    dirs: list[Path] = []
    seen: set[Path] = {work_dir.resolve()}

    def _add(p: Path | None) -> None:
        if p is None:
            return
        resolved = p.resolve()
        if resolved.is_file():
            resolved = resolved.parent
        if not resolved.is_dir():
            return
        if resolved in seen:
            return
        # Skip if already inside work_dir
        try:
            resolved.relative_to(work_dir.resolve())
            return
        except ValueError:
            pass
        seen.add(resolved)
        dirs.append(resolved)

    if asset is not None:
        _add(Path(asset.path))
        linked_dir, _ = _extract_asset_linked_capability(asset)
        _add(linked_dir)
    for ep in ephemeral_assets:
        _add(Path(ep.path))
        ep_linked_dir, _ = _extract_asset_linked_capability(ep)
        _add(ep_linked_dir)
    if artifact_dir is not None:
        _add(artifact_dir)
    return dirs


def _compose_coding_prompt(
    asset: AssetInfo | None,
    ephemeral_assets: list[AssetInfo],
    user_prompt: str,
    *,
    artifact_dir: Path | None = None,
    interactive_session: bool = False,
) -> str:
    sections: list[str] = []
    if asset is not None and asset.kind == "subagent":
        p = Path(asset.path)
        if p.is_file():
            _, body = parse_frontmatter(p.read_text(encoding="utf-8", errors="ignore"))
            sections.append(f"Follow the subagent instructions for '{asset.name}':\n\n{body.strip()}")
    elif asset is not None and asset.kind == "skill":
        skill_md = Path(asset.path) / "SKILL.md"
        if skill_md.is_file():
            sections.append(
                f"Use the skill '{asset.name}' defined at {skill_md} (directory: {asset.path}) to perform this task. "
                "Read SKILL.md thoroughly before taking action."
            )
    elif asset is not None and asset.kind == "instruction":
        p = Path(asset.path)
        if p.is_file():
            body = p.read_text(encoding="utf-8", errors="ignore").strip()
            sections.append(
                f"Follow the repository instruction rules from '{asset.name}' ({p}):\n\n{body}"
            )

    if ephemeral_assets:
        lines = [
            f"- {a.name} ({a.kind}): {a.path}"
            for a in ephemeral_assets
        ]
        sections.append("Additional attached workspace assets available:\n" + "\n".join(lines))

    if artifact_dir is not None:
        sections.append(
            f"Run artifact output directory: {artifact_dir}\n"
            "Save any generated reports, patches, SARIF files, or deliverables into this directory "
            "so they appear in Agent Hub's Artifacts tab for inspection and download."
        )

    if interactive_session:
        sections.append(
            "Interactive session note: You are running inside an Agent Hub multi-turn session. "
            "If you need clarification, missing parameters, choices, or user confirmation before proceeding, "
            "ask clear, concise questions (with numbered options when helpful) in your response and stop. "
            "The user will reply directly in this session with your full conversation context preserved."
        )

    if user_prompt.strip():
        sections.append(f"Task:\n{user_prompt.strip()}")
    elif asset is not None:
        sections.append(f"Execute the '{asset.name}' workflow on this repository.")

    return "\n\n---\n\n".join(sections)


def build_coding_cli_plan(
    config: HubConfig,
    asset: AssetInfo | None,
    ephemeral_assets: list[AssetInfo],
    req: RunRequest,
    *,
    work_dir: Path,
    artifact_dir: Path | None = None,
) -> ExecutionPlan:
    drivers = {d.id: d for d in load_cli_drivers(config)}
    available = [info for info in detect_coding_clis(config) if info.available]

    chosen_id = req.runner_cli
    if not chosen_id:
        if not available:
            raise ValueError(
                "No coding agent CLI found on PATH (checked agy, gemini, claude, codex, opencode)"
            )
        chosen_id = available[0].id

    if chosen_id not in drivers:
        raise ValueError(f"Unknown coding CLI runner: '{chosen_id}'")
    drv = drivers[chosen_id]
    exe = shutil.which(drv.binary)
    if exe is None:
        raise ValueError(f"Coding CLI '{drv.binary}' is not installed or not on PATH")

    exec_mode: ExecMode = req.exec_mode or "stream"
    isolation_mode: IsolationMode = req.isolation_mode or "worktree"
    prompt = _compose_coding_prompt(
        asset,
        ephemeral_assets,
        req.prompt,
        artifact_dir=artifact_dir,
        interactive_session=bool(req.keep_session_open and exec_mode == "stream"),
    )

    template_args = drv.pty_args if exec_mode == "pty" else drv.stream_args
    # In PTY mode with an empty prompt, omit prompt flags so CLI opens a clean interactive REPL
    if exec_mode == "pty" and not prompt.strip():
        rendered_args: list[str] = []
    else:
        rendered_args = [_render_token(tok, {"prompt": prompt}) for tok in template_args]

    prefix_args: list[str] = []
    if req.auto_approve:
        prefix_args.extend(drv.auto_approve_args)
    if req.model and drv.model_flag:
        prefix_args.extend([drv.model_flag, req.model])
    extra_dirs = _collect_extra_dirs(
        asset, ephemeral_assets, work_dir=work_dir, artifact_dir=artifact_dir
    )
    if drv.add_dir_flag:
        for extra_dir in extra_dirs:
            prefix_args.extend([drv.add_dir_flag, str(extra_dir)])

    argv = [exe] + prefix_args + rendered_args

    resolved_inputs: dict[str, Any] = {
        "prompt": req.prompt,
        "runner_cli": drv.id,
        "auto_approve": req.auto_approve,
        "keep_session_open": req.keep_session_open,
    }
    if req.model:
        resolved_inputs["model"] = req.model

    # Exclude artifact_dir from extra_ro_dirs since artifact_dir is mounted RW
    extra_ro = [
        d for d in extra_dirs if artifact_dir is None or d.resolve() != artifact_dir.resolve()
    ]

    return ExecutionPlan(
        asset_name=asset.name if asset else f"Coding Task ({drv.id})",
        adapter="coding-cli",
        runner_cli=drv.id,
        cwd=work_dir,
        command_argv=argv,
        exec_mode=exec_mode,
        isolation_mode=isolation_mode,
        load_engine_dotenv=False,
        load_target_dotenv=req.load_target_dotenv,
        stream_format=drv.stream_format if exec_mode == "stream" else "text",
        keep_session_open=bool(req.keep_session_open and exec_mode == "stream"),
        initial_prompt_display=req.prompt.strip() or (f"Run {asset.name}" if asset else ""),
        composed_prompt=prompt,
        extra_ro_dirs=extra_ro,
        resolved_inputs=resolved_inputs,
    )


def build_coding_cli_followup_plan(
    config: HubConfig,
    *,
    runner_cli: str,
    message: str,
    work_dir: Path,
    session_id: str | None = None,
    auto_approve: bool = False,
    model: str | None = None,
    extra_dirs: list[Path] | None = None,
    transcript_context: str = "",
) -> tuple[list[str], str, bool]:
    """Build argv for a follow-up user turn on an existing coding-CLI run.

    Returns `(argv, stream_format, used_native_resume)`.
    """
    drivers = {d.id: d for d in load_cli_drivers(config)}
    if runner_cli not in drivers:
        raise ValueError(f"Unknown coding CLI runner: '{runner_cli}'")
    drv = drivers[runner_cli]
    exe = shutil.which(drv.binary)
    if exe is None:
        raise ValueError(f"Coding CLI '{drv.binary}' is not installed or not on PATH")

    prefix_args: list[str] = []
    if auto_approve:
        prefix_args.extend(drv.auto_approve_args)
    if model and drv.model_flag:
        prefix_args.extend([drv.model_flag, model])
    if drv.add_dir_flag and extra_dirs:
        seen: set[Path] = {work_dir.resolve()}
        for d in extra_dirs:
            res = d.resolve()
            if res.is_file():
                res = res.parent
            if res.is_dir() and res not in seen:
                seen.add(res)
                prefix_args.extend([drv.add_dir_flag, str(res)])

    used_native_resume = bool(session_id and drv.resume_args)
    if used_native_resume:
        resume_rendered = [_render_token(tok, {"session_id": session_id}) for tok in drv.resume_args]
        prefix_args.extend(resume_rendered)
        effective_prompt = message
    else:
        if transcript_context.strip():
            effective_prompt = (
                "Continue the previous Agent Hub session with the following prior context:\n\n"
                f"{transcript_context.strip()}\n\n---\n\n"
                f"User follow-up input:\n{message}"
            )
        else:
            effective_prompt = message

    rendered_args = [_render_token(tok, {"prompt": effective_prompt}) for tok in drv.stream_args]
    return [exe] + prefix_args + rendered_args, drv.stream_format, used_native_resume


def build_custom_cli_direct_plan(
    req: RunRequest,
    *,
    work_dir: Path,
    artifact_dir: Path,
) -> ExecutionPlan:
    """Build a direct (non-agent) execution plan for an ad-hoc Custom Local CLI."""
    from agent_hub.runner.providers import SHELL_META_RE, validate_cli_binary

    if not req.cli_command:
        raise ValueError("cli_command is required for Custom Local CLI runs")
    exe = validate_cli_binary(req.cli_command)
    # Preserve virtualenv symlink path (e.g. `.venv/bin/python`) so Python finds `pyvenv.cfg` & site-packages
    raw_cmd_path = Path(req.cli_command).expanduser()
    if raw_cmd_path.is_absolute() and (raw_cmd_path.parent.parent / "pyvenv.cfg").is_file():
        exe_argv = str(raw_cmd_path)
    else:
        exe_argv = str(exe)
    extra_args = [a.strip() for a in req.cli_base_args if a.strip()]
    for a in extra_args:
        if SHELL_META_RE.search(a):
            raise ValueError(f"Unsafe character in CLI argument: {a!r}")
    ctx = {
        "target_repo": str(work_dir),
        "artifact_dir": str(artifact_dir),
    }
    rendered = [_render_token(a, ctx) for a in extra_args]
    argv = [exe_argv, *rendered]
    extra_ro: list[Path] = []
    if not str(exe).startswith(("/usr/", "/bin/", "/sbin/")):
        extra_ro.append(exe.parent)
    if exe_argv != str(exe):
        extra_ro.append(raw_cmd_path.parent.parent)
    if any("agent_hub." in a for a in extra_args):
        extra_ro.append(Path(__file__).resolve().parents[2])

    return ExecutionPlan(
        asset_name=f"CLI: {exe.name}",
        adapter="cli-engine",
        run_mode="direct",
        runner_cli=None,
        cli_command=str(exe),
        cwd=work_dir,
        command_argv=argv,
        exec_mode=req.exec_mode or "stream",
        isolation_mode=req.isolation_mode or "worktree",
        load_engine_dotenv=False,
        load_target_dotenv=req.load_target_dotenv,
        extra_ro_dirs=extra_ro,
        resolved_inputs={
            "cli_command": req.cli_command,
            "cli_base_args": req.cli_base_args,
            "run_mode": "direct",
        },
    )


def _resolve_engine_cli_entry(
    asset: AssetInfo,
    *,
    work_dir: Path,
    artifact_dir: Path,
) -> tuple[str, Path, list[str], Path, list[Path]]:
    """Extract (cli_name, executable, base_args, cli_cwd, extra_ro_dirs) from a cli-engine AssetInfo."""
    from agent_hub.runner.providers import validate_cli_binary

    engine_def = EngineDefinition.model_validate(asset.metadata)
    if not engine_def.command:
        raise ValueError(f"CLI Engine '{asset.name}' has an empty command")
    engine_cwd = Path(engine_def.cwd).expanduser().resolve() if engine_def.cwd else Path(asset.path).parent.resolve()
    if "{{target_repo}}" in str(engine_def.cwd or ""):
        engine_cwd = work_dir

    exe = validate_cli_binary(engine_def.command[0])
    # Preserve static leading args (e.g. `lint_repo.py` when argv[0] is `/usr/bin/python3`),
    # stopping before template-only dynamic input placeholders so the agent can pass arguments freely.
    base_args: list[str] = []
    for tok in engine_def.command[1:]:
        if "{{" in tok:
            if tok == "{{inputs.target_repo}}":
                base_args.append("{{target_repo}}")
            elif tok == "{{run.artifact_dir}}":
                base_args.append("{{artifact_dir}}")
            continue
        base_args.append(tok)

    ro_dirs: list[Path] = []
    if engine_cwd.is_dir() and engine_cwd != work_dir.resolve():
        ro_dirs.append(engine_cwd)
    if not str(exe).startswith(("/usr/", "/bin/", "/sbin/")):
        ro_dirs.append(exe.parent)

    return engine_def.id, exe, base_args, engine_cwd, ro_dirs


def build_cli_agent_plan(
    config: HubConfig,
    *,
    asset: AssetInfo | None,
    ephemeral_assets: list[AssetInfo],
    req: RunRequest,
    brain: Any,
    run_id: str,
    run_dir: Path,
    work_dir: Path,
    artifact_dir: Path,
    campaign_context: dict[str, Any] | None = None,
) -> ExecutionPlan:
    """Build an agentic execution plan wrapping any CLI Engine or Custom Local CLI.

    Supports both:
      - `brain.kind == "model-api"`: built-in provider-agnostic tool-calling loop (`cli_agent_runner.py`)
      - `brain.kind == "coding-cli"`: delegates to an installed coding CLI (`agy`, `claude`, `gemini`, etc.)
    """
    from agent_hub.runner.providers import SHELL_META_RE, probe_cli_binary, validate_cli_binary

    extra_ro: list[Path] = []
    extra_read_roots: list[Path] = []
    linked_mcp_ids: list[str] = []
    allowed_clis: dict[str, dict[str, Any]] = {}

    for candidate_asset in [asset, *ephemeral_assets]:
        if candidate_asset is None:
            continue
        ap = Path(candidate_asset.path)
        if ap.exists():
            extra_ro.append(ap if ap.is_dir() else ap.parent)
        l_dir, l_mcp = _extract_asset_linked_capability(candidate_asset)
        if l_dir is not None and l_dir not in extra_read_roots:
            extra_read_roots.append(l_dir)
            extra_ro.append(l_dir)
        if l_mcp and l_mcp not in linked_mcp_ids:
            linked_mcp_ids.append(l_mcp)

    if asset is not None and asset.kind == "cli-engine":
        primary_name, primary_exe, primary_base_args, primary_cwd, eng_ro = _resolve_engine_cli_entry(
            asset, work_dir=work_dir, artifact_dir=artifact_dir
        )
        display_name = f"{asset.name} (Agent)"
        extra_ro.extend(eng_ro)
        # Probe help using the concrete script if argv[0] is python3 + script.py
        probe_base = [a for a in primary_base_args if "{{" not in a]
        probe_info = probe_cli_binary(str(primary_exe), probe_base[:1] if probe_base and primary_exe.name.startswith("python") else [])
        allowed_clis[primary_name] = {
            "executable": str(primary_exe),
            "base_args": primary_base_args,
            "cwd": str(primary_cwd),
            "description": asset.description or f"CLI Engine {asset.name}",
            "help_text": probe_info.help_text,
        }
        cli_cmd_display = " ".join([str(primary_exe), *probe_base])
    elif req.cli_command:
        primary_exe = validate_cli_binary(req.cli_command)
        primary_name = primary_exe.name
        display_name = f"{primary_name} (CLI Agent)"
        primary_base_args = [a.strip() for a in req.cli_base_args if a.strip()]
        for a in primary_base_args:
            if SHELL_META_RE.search(a):
                raise ValueError(f"Unsafe character in CLI argument: {a!r}")
        if not str(primary_exe).startswith(("/usr/", "/bin/", "/sbin/")):
            extra_ro.append(primary_exe.parent)
        probe_info = probe_cli_binary(str(primary_exe), primary_base_args)
        allowed_clis[primary_name] = {
            "executable": str(primary_exe),
            "base_args": primary_base_args,
            "cwd": str(work_dir),
            "description": f"Local CLI tool '{primary_name}'",
            "help_text": probe_info.help_text,
        }
        cli_cmd_display = " ".join([str(primary_exe), *primary_base_args])
    elif asset is not None and asset.kind in ("skill", "subagent", "instruction"):
        primary_name = asset.name
        display_name = f"{asset.name} (Agent)"
        asset_p = Path(asset.path)
        extra_ro.append(asset_p if asset_p.is_dir() else asset_p.parent)
        cli_cmd_display = f"{asset.kind}:{asset.name}"
    else:
        primary_name = "workspace"
        display_name = "Goal Worker Agent"
        cli_cmd_display = "workspace-agent"

    # Optional companion CLI allowlist (strict discrete argv, never sh -c)
    for comp in req.companion_clis:
        c_raw = comp.strip()
        if not c_raw:
            continue
        c_exe = validate_cli_binary(c_raw)
        c_name = c_exe.name
        if c_name not in allowed_clis:
            if not str(c_exe).startswith(("/usr/", "/bin/", "/sbin/")):
                extra_ro.append(c_exe.parent)
            allowed_clis[c_name] = {
                "executable": str(c_exe),
                "base_args": [],
                "cwd": str(work_dir),
                "description": f"Companion CLI '{c_name}'",
                "help_text": "",
            }

    goal_text = req.prompt.strip() or (
        f"Use '{primary_name}' to inspect this repository, summarize findings clearly, "
        "and save a concise report to the artifact directory."
    )
    edit_rule = (
        "You MAY edit files inside the isolated Git worktree to fix issues and re-run the CLI to verify."
        if req.allow_edits
        else "READ-ONLY ANALYSIS MODE: Do NOT modify any repository files. Only run the CLI, inspect files, and write reports to the artifact directory."
    )
    help_section = (
        f"CLI `--help` reference for `{primary_name}`:\n```\n{allowed_clis[primary_name]['help_text'][:2200]}\n```"
        if primary_name in allowed_clis and allowed_clis[primary_name].get("help_text")
        else f"Assigned capability: `{cli_cmd_display}`"
    )
    asset_guidance = ""
    if asset is not None and asset.kind == "skill":
        s_md = Path(asset.path) / "SKILL.md"
        if s_md.is_file():
            asset_guidance = f"Follow Skill '{asset.name}' ({s_md}):\n\n{s_md.read_text(encoding='utf-8', errors='ignore')[:4000]}"
    elif asset is not None and asset.kind in ("subagent", "instruction"):
        a_p = Path(asset.path)
        if a_p.is_file():
            _, body = parse_frontmatter(a_p.read_text(encoding="utf-8", errors="ignore"))
            asset_guidance = f"Follow {asset.kind} '{asset.name}':\n\n{body.strip()[:4000]}"
    companion_note = (
        f"Allowed companion CLIs: {', '.join(k for k in allowed_clis if k != primary_name)}."
        if len(allowed_clis) > 1
        else (
            f"Strict single-CLI mode: ONLY `{primary_name}` is permitted via run_cli."
            if allowed_clis
            else "No CLI binary attached; use file inspection, editing, artifact, fact, and trace tools."
        )
    )

    # Path A: Coding CLI Brain (claude / agy / gemini / codex)
    if brain.kind == "coding-cli":
        cli_prompt_sections = [
            f"You are operating in Agent Hub **CLI-as-Agent** mode wrapping the local CLI `{primary_name}` (`{cli_cmd_display}`).",
            edit_rule,
            companion_note,
            help_section,
            f"User Goal:\n{goal_text}",
        ]
        wrapped_req = req.model_copy(
            update={
                "runner_cli": brain.coding_cli_id,
                "model": brain.model or req.model,
                "prompt": "\n\n---\n\n".join(cli_prompt_sections),
                "keep_session_open": True if req.exec_mode != "pty" else False,
            }
        )
        # Pass asset=None so coding CLI doesn't try to read agent-hub.yaml as a SKILL.md
        plan = build_coding_cli_plan(
            config,
            None,
            ephemeral_assets,
            wrapped_req,
            work_dir=work_dir,
            artifact_dir=artifact_dir,
        )
        plan.asset_name = display_name
        plan.run_mode = "agent"
        plan.brain_id = brain.id
        plan.cli_command = cli_cmd_display
        plan.initial_prompt_display = goal_text
        for d in extra_ro:
            if d not in plan.extra_ro_dirs:
                plan.extra_ro_dirs.append(d)
        plan.resolved_inputs.update(
            {
                "run_mode": "agent",
                "brain_id": brain.id,
                "cli_command": cli_cmd_display,
                "allow_edits": req.allow_edits,
                "companion_clis": req.companion_clis,
            }
        )
        return plan

    # Path B: Built-in Provider-Agnostic Model API Brain (cli_agent_runner.py)
    agent_state_dir = (run_dir / "agent_state").resolve()
    agent_state_dir.mkdir(parents=True, exist_ok=True)
    spec_path = agent_state_dir / "spec.json"

    ephemeral_guidance_parts: list[str] = []
    for ep in ephemeral_assets:
        if ep.kind == "skill":
            ep_md = Path(ep.path) / "SKILL.md"
            if ep_md.is_file():
                ephemeral_guidance_parts.append(
                    f"Attached Skill '{ep.name}':\n\n{ep_md.read_text(encoding='utf-8', errors='ignore')[:4000]}"
                )
        elif ep.kind in ("subagent", "instruction"):
            ep_p = Path(ep.path)
            if ep_p.is_file():
                _, ep_body = parse_frontmatter(ep_p.read_text(encoding="utf-8", errors="ignore"))
                ephemeral_guidance_parts.append(
                    f"Attached {ep.kind} '{ep.name}':\n\n{ep_body.strip()[:4000]}"
                )
    ephemeral_guidance = "\n\n".join(ephemeral_guidance_parts)

    system_prompt = "\n\n".join(
        part
        for part in [
            "You are Agent Hub's sandboxed Worker Agent. Accomplish your assigned objective methodically using your tools.",
            f"Target workspace (isolated worktree): {work_dir}",
            f"Artifact output directory: {artifact_dir} (save reports/deliverables via write_artifact)",
            edit_rule,
            companion_note,
            asset_guidance,
            ephemeral_guidance,
            help_section,
            "Workflow guidelines:\n"
            "1. Start by inspecting workspace files with `list_files`, `search_code`, and `read_file` (or run the primary CLI tool via `run_cli` if attached).\n"
            "2. When the goal asks you to create or modify repository files and edits are allowed, you MUST invoke `write_file` or `patch_file` — do not merely print file contents in prose.\n"
            "3. If edits are allowed and a verification CLI is attached, re-run it after editing to verify the fix succeeded.\n"
            "4. Record verified discoveries/findings with `record_fact` when available, and check sibling logs with `search_sibling_traces` if needed.\n"
            "5. Save a clean summary report with `write_artifact` when helpful.\n"
            "6. When done, respond with a concise final summary.",
        ]
        if part
    )

    session_id = f"cliagent-{run_id}"
    cc = campaign_context or {}
    fallback_brains: list[dict[str, Any]] = list(cc.get("fallback_brains") or [])
    mcp_servers_spec: list[dict[str, Any]] = []
    raw_mcp_map: dict[str, Any] = cc.get("mcp_servers_by_id") or {}
    for mid in linked_mcp_ids:
        srv_obj = raw_mcp_map.get(mid)
        if srv_obj is None:
            continue
        srv_dict = srv_obj.model_dump() if hasattr(srv_obj, "model_dump") else dict(srv_obj)
        if srv_dict.get("transport") == "stdio" and srv_dict.get("command") and srv_dict.get("enabled", True):
            cmd_list = [str(tok) for tok in srv_dict["command"] if str(tok).strip()]
            for tok in cmd_list:
                tp = Path(tok)
                if tp.is_absolute() and tp.exists():
                    extra_ro.append(tp if tp.is_dir() else tp.parent)
            mcp_servers_spec.append(
                {
                    "id": str(srv_dict["id"]),
                    "name": str(srv_dict.get("name") or srv_dict["id"]),
                    "command": cmd_list,
                    "tools": list(srv_dict.get("tools") or []),
                }
            )
    mandate_dict = req.mandate if isinstance(req.mandate, dict) else {}
    mandate_allow_globs = [str(g) for g in (mandate_dict.get("allowed_write_globs") or []) if str(g).strip()]
    mandate_deny_globs = [str(g) for g in (mandate_dict.get("denied_write_globs") or []) if str(g).strip()]
    eff_allow_edits = bool(req.allow_edits and mandate_dict.get("allow_edits", True))

    spec_payload: dict[str, Any] = {
        "session_id": session_id,
        "brain_id": brain.id,
        "provider": brain.provider,
        "base_url": brain.base_url,
        "model": brain.model,
        "env_var": brain.env_var,
        "fallback_brains": fallback_brains,
        "work_dir": str(work_dir),
        "extra_read_roots": [str(p.resolve()) for p in extra_read_roots],
        "mcp_servers": mcp_servers_spec,
        "artifact_dir": str(artifact_dir),
        "allow_edits": eff_allow_edits,
        "allowed_write_globs": mandate_allow_globs,
        "denied_write_globs": mandate_deny_globs,
        "max_steps": int(req.max_steps),
        "primary_cli_name": primary_name,
        "allowed_clis": allowed_clis,
        "system_prompt": system_prompt,
        "goal_prompt": goal_text,
    }
    if cc.get("goal_campaign_id"):
        spec_payload["goal_campaign_id"] = str(cc["goal_campaign_id"])
    if cc.get("traces_dir"):
        spec_payload["traces_dir"] = str(cc["traces_dir"])
        tdir_p = Path(str(cc["traces_dir"]))
        if tdir_p.is_dir():
            extra_ro.append(tdir_p)
    spec_path.write_text(json.dumps(spec_payload, indent=2), encoding="utf-8")

    runner_script = Path(__file__).resolve().parent / "cli_agent_runner.py"
    runner_py = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable
    extra_ro.append(runner_script.parent)

    allow_hosts: list[str] = []
    if brain.api_host:
        allow_hosts.append(brain.api_host)
    explicit_keys: set[str] = set()
    if brain.env_var:
        explicit_keys.add(brain.env_var)
    for fb in fallback_brains:
        if fb.get("api_host") and fb["api_host"] not in allow_hosts:
            allow_hosts.append(str(fb["api_host"]))
        if fb.get("env_var"):
            explicit_keys.add(str(fb["env_var"]))

    # Deduplicate RO dirs
    dedup_ro: list[Path] = []
    seen_ro: set[Path] = set()
    for d in extra_ro:
        rd = d.resolve()
        if rd not in seen_ro and rd.is_dir():
            seen_ro.add(rd)
            dedup_ro.append(rd)

    return ExecutionPlan(
        asset_name=display_name,
        adapter="cli-agent",
        run_mode="agent",
        runner_cli=None,
        brain_id=brain.id,
        cli_command=cli_cmd_display,
        cwd=work_dir,
        command_argv=[runner_py, str(runner_script), "--spec", str(spec_path)],
        exec_mode="stream",
        isolation_mode=req.isolation_mode or "worktree",
        load_engine_dotenv=False,
        load_target_dotenv=req.load_target_dotenv,
        stream_format="stream-json",
        keep_session_open=bool(req.keep_session_open),
        initial_prompt_display=goal_text,
        composed_prompt=f"{system_prompt}\n\n---\n\nUser Goal:\n{goal_text}",
        extra_ro_dirs=dedup_ro,
        extra_rw_dirs=[agent_state_dir],
        extra_allowlist_hosts=allow_hosts,
        extra_explicit_env_keys=explicit_keys,
        resolved_inputs={
            "run_mode": "agent",
            "brain_id": brain.id,
            "model": brain.model,
            "cli_command": cli_cmd_display,
            "allow_edits": req.allow_edits,
            "max_steps": req.max_steps,
            "companion_clis": req.companion_clis,
            "prompt": goal_text,
        },
    )


def build_cli_agent_resume_plan(run_dir: Path, message: str) -> tuple[list[str], str, list[Path], list[str], set[str]]:
    """Build argv + sandbox hints to resume an existing `cli-agent` multi-turn session."""
    spec_path = (run_dir / "agent_state" / "spec.json").resolve()
    if not spec_path.is_file():
        raise ValueError("CLI agent session spec not found for resume")
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    runner_script = Path(__file__).resolve().parent / "cli_agent_runner.py"
    runner_py = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable
    argv = [runner_py, str(runner_script), "--spec", str(spec_path), "--resume-message", message]

    ro_dirs: list[Path] = [runner_script.parent]
    for rroot in (spec.get("extra_read_roots") or []):
        rp = Path(str(rroot))
        if rp.is_dir():
            ro_dirs.append(rp)
    for msrv in (spec.get("mcp_servers") or []):
        for tok in (msrv.get("command") or []):
            tp = Path(str(tok))
            if tp.is_absolute() and tp.exists():
                ro_dirs.append(tp if tp.is_dir() else tp.parent)
    for entry in (spec.get("allowed_clis") or {}).values():
        exe = Path(str(entry.get("executable") or ""))
        if exe.is_file() and not str(exe).startswith(("/usr/", "/bin/", "/sbin/")):
            ro_dirs.append(exe.parent)
        cdir = Path(str(entry.get("cwd") or ""))
        if cdir.is_dir():
            ro_dirs.append(cdir)

    allow_hosts: list[str] = []
    base_url = spec.get("base_url")
    if base_url:
        from agent_hub.runner.providers import _host_from_url
        h = _host_from_url(str(base_url))
        if h:
            allow_hosts.append(h)

    explicit_keys: set[str] = set()
    if spec.get("env_var"):
        explicit_keys.add(str(spec["env_var"]))

    return argv, "stream-json", ro_dirs, allow_hosts, explicit_keys
