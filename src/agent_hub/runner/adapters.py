from __future__ import annotations

import re
import shlex
import shutil
import subprocess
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


def detect_coding_clis(config: HubConfig) -> list[RunnerAdapterInfo]:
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
    engine_cwd = Path(engine.cwd).expanduser().resolve()

    return ExecutionPlan(
        asset_name=engine.name,
        adapter="cli-engine",
        runner_cli=argv[0],
        cwd=engine_cwd,
        command_argv=argv,
        exec_mode=exec_mode,
        isolation_mode=isolation_mode,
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


def _collect_extra_dirs(
    asset: AssetInfo | None,
    ephemeral_assets: list[AssetInfo],
    *,
    work_dir: Path,
    artifact_dir: Path | None = None,
) -> list[Path]:
    """Collect external directories (skills, subagents, instructions, artifacts) to expose via --add-dir."""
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
    for ep in ephemeral_assets:
        _add(Path(ep.path))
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
