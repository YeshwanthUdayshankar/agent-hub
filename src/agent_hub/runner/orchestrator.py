from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import signal
import struct
import time

try:
    import fcntl
    import pty
    import resource
    import termios
except ImportError:  # pragma: no cover - Windows native fallback
    fcntl = None  # type: ignore[assignment]
    pty = None  # type: ignore[assignment]
    resource = None  # type: ignore[assignment]
    termios = None  # type: ignore[assignment]
import traceback
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_hub.config import HubConfig
from agent_hub.db import HubDatabase
from agent_hub.mandate import (
    ExecutionMandate,
    compile_mandate,
    load_mandate,
    load_mandate_compliance,
    save_mandate,
    save_mandate_compliance,
    verify_mandate_compliance,
)
from agent_hub.models import (
    ArtifactItem,
    AssetInfo,
    NetworkPolicy,
    RunEvent,
    RunRecord,
    RunRequest,
    SecurityProfile,
)
from agent_hub.notifications import send_security_notification
from agent_hub.runner.adapters import (
    ExecutionPlan,
    build_cli_agent_plan,
    build_cli_agent_resume_plan,
    build_cli_engine_plan,
    build_coding_cli_followup_plan,
    build_coding_cli_plan,
    build_custom_cli_direct_plan,
)
from agent_hub.runner.canary_trap import CanaryTrapWatcher
from agent_hub.runner.data_ledger import (
    build_data_shared_response,
    finalize_ledger_turn,
    init_or_update_ledger,
)
from agent_hub.runner.env_redactor import (
    SecretRedactor,
    build_langfuse_session_url,
    build_run_env,
    collect_explicit_env_keys,
)
from agent_hub.runner.os_audit import OsAuditCollector, read_os_audit
from agent_hub.runner.providers import resolve_brain
from agent_hub.runner.proxy import DEFAULT_LLM_ALLOWLIST, EgressAllowlistProxy
from agent_hub.runner.sandbox import (
    SandboxPlan,
    build_sandbox_plan,
    default_network_policy_for,
    detect_security_capabilities,
    llm_dbus_services_for_run,
    start_scoped_dbus_proxy,
    stop_scoped_dbus_proxy,
)
from agent_hub.runner.stream_formatter import StreamOutputFormatter
from agent_hub.runner.worktree import (
    apply_worktree_changes,
    create_worktree,
    discard_worktree,
    get_worktree_diff,
    has_commits,
    is_git_dirty,
    is_git_repo,
    stage_ephemeral_assets,
)
from agent_hub.scanner import utc_now_iso


def _describe_exit_code(code: int | None) -> str | None:
    if code is None or code == 0:
        return None
    if code < 0:
        sig_num = -code
        try:
            sig_name = signal.Signals(sig_num).name
        except ValueError:
            sig_name = f"SIG{sig_num}"
        return f"Terminated by signal {sig_name} ({sig_num})"
    hints = {
        2: "CLI argument / usage error or syntax error (exit 2)",
        124: "Run exceeded its configured timeout (exit 124)",
        126: "Command found but not executable / permission denied (exit 126)",
        127: "Command or executable not found on PATH (exit 127)",
        130: "Interrupted by SIGINT (exit 130)",
        137: "Killed by SIGKILL — possibly out-of-memory (OOM) or forced stop (exit 137)",
        143: "Terminated by SIGTERM — cancelled or server restarted (exit 143)",
    }
    if code in hints:
        return hints[code]
    if 128 < code < 192:
        sig_num = code - 128
        try:
            sig_name = signal.Signals(sig_num).name
            return f"Exited due to signal {sig_name} (exit {code})"
        except ValueError:
            pass
    return f"Process exited with non-zero status {code}"


ANSI_DANGEROUS_OSC_RE = re.compile(r"\x1b\](?:52|0|1|2|7|10|11|12|1337);[^\x07\x1b]*(?:\x07|\x1b\\)")


def sanitize_pty_output(text: str) -> str:
    """Strip dangerous ANSI OSC escape sequences (e.g. OSC 52 clipboard injection) from PTY output."""
    return ANSI_DANGEROUS_OSC_RE.sub("", text)


def _kill_process_tree(pid: int, sig: int) -> None:
    """Send `sig` to `pid`'s POSIX process group, falling back cleanly on Windows."""
    killpg_fn = getattr(os, "killpg", None)
    if killpg_fn is not None:
        try:
            killpg_fn(pid, sig)
            return
        except ProcessLookupError:
            return
        except OSError:
            pass
    try:
        os.kill(pid, sig)
    except OSError:
        pass


def _make_child_preexec(apply_fsize_cap: bool):
    if os.name == "nt":
        return None

    def _setup() -> None:
        if hasattr(os, "setsid"):
            os.setsid()
        if resource is None:
            return
        try:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        except (ValueError, OSError):
            pass
        if apply_fsize_cap:
            try:
                soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
                cap = 512 * 1024 * 1024  # 512 MB max single file write
                eff_hard = hard if hard != resource.RLIM_INFINITY else cap
                eff_soft = min(cap, eff_hard) if soft == resource.RLIM_INFINITY else min(soft, cap, eff_hard)
                resource.setrlimit(resource.RLIMIT_FSIZE, (eff_soft, eff_hard))
            except (ValueError, OSError):
                pass

    return _setup


def _format_command_preview(argv: list[str]) -> str:
    preview: list[str] = []
    for tok in argv:
        if len(tok) > 240:
            preview.append(tok[:237] + "...")
        else:
            preview.append(tok)
    return shlex.join(preview)


def _redact_obj(value: Any, redactor: SecretRedactor | None) -> Any:
    if redactor is None:
        return value
    if isinstance(value, str):
        return redactor.redact(value)
    if isinstance(value, list):
        return [_redact_obj(v, redactor) for v in value]
    if isinstance(value, dict):
        return {k: _redact_obj(v, redactor) for k, v in value.items()}
    return value


def _events_file_for(log_path: str | Path) -> Path:
    return Path(log_path).parent / "events.jsonl"


@dataclass
class ActiveRun:
    run_id: str
    exec_mode: str
    events_path: Path
    turn: int = 1
    next_seq: int = 1
    pid: int | None = None
    master_fd: int | None = None
    subscribers: set[asyncio.Queue[dict[str, Any] | None]] = field(default_factory=set)
    task: asyncio.Task[None] | None = None
    cancelled: bool = False
    cancel_reason: str | None = None
    log_chars_written: int = 0
    process_output_chars: int = 0

    def publish(self, event: dict[str, Any] | None) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def emit_output(self, log_fh: Any, text: str, *, from_process: bool = False) -> None:
        if not text:
            return
        log_fh.write(text)
        log_fh.flush()
        self.log_chars_written += len(text)
        if from_process:
            self.process_output_chars += len(text)
        self.publish(
            {
                "type": "output",
                "data": text,
                "end_offset": self.log_chars_written,
            }
        )

    def emit_event(
        self,
        events_fh: Any,
        kind: str,
        text: str,
        *,
        data: dict[str, Any] | None = None,
        redactor: SecretRedactor | None = None,
    ) -> dict[str, Any]:
        ev = {
            "seq": self.next_seq,
            "ts": utc_now_iso(),
            "turn": self.turn,
            "kind": kind,
            "text": redactor.redact(text) if redactor else text,
            "data": _redact_obj(data or {}, redactor),
        }
        self.next_seq += 1
        events_fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        events_fh.flush()
        self.publish({"type": "event", "event": ev})
        return ev


class RunOrchestrator:
    def __init__(
        self,
        config: HubConfig,
        db: HubDatabase,
        *,
        on_run_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self._on_run_event = on_run_event
        self._active: dict[str, ActiveRun] = {}
        self._semaphore = asyncio.Semaphore(config.max_concurrent_runs)
        self.llm_governor: Any = None

    @property
    def active_count(self) -> int:
        return len(self._active)

    def get_active(self, run_id: str) -> ActiveRun | None:
        return self._active.get(run_id)

    async def publish_global_event(self, entity_id: str, status: str) -> None:
        if self._on_run_event is None:
            return
        try:
            await self._on_run_event({"type": "run_updated", "run_id": entity_id, "status": status})
        except Exception:
            pass

    async def _notify_global(self, run_id: str, status: str) -> None:
        await self.publish_global_event(run_id, status)

    async def reconcile_orphaned_runs(self) -> int:
        """Mark runs left in running/queued state after an unexpected server restart as cancelled."""
        runs = await self.db.list_runs(limit=200)
        reconciled = 0
        now_iso = utc_now_iso()
        for run in runs:
            if run.status in ("running", "queued") and run.id not in self._active:
                msg = (
                    "\n[agent-hub error] Run interrupted: Agent Hub server stopped or restarted "
                    "before this turn completed.\n"
                )
                lp = Path(run.log_path)
                try:
                    lp.parent.mkdir(parents=True, exist_ok=True)
                    with lp.open("a", encoding="utf-8") as fh:
                        fh.write(msg)
                except OSError:
                    pass
                self._append_static_event(
                    lp,
                    turn=run.turn_count,
                    kind="error",
                    text="Run interrupted because Agent Hub server stopped or restarted before completion.",
                )
                await self.db.update_run(
                    run.id,
                    status="cancelled",
                    finished_at=now_iso,
                )
                reconciled += 1
        return reconciled

    def _append_static_event(
        self,
        log_path: str | Path,
        *,
        turn: int,
        kind: str,
        text: str,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ep = _events_file_for(log_path)
        seq = 1
        if ep.is_file():
            try:
                existing_lines = [ln for ln in ep.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
                seq = len(existing_lines) + 1
            except OSError:
                pass
        ev = {
            "seq": seq,
            "ts": utc_now_iso(),
            "turn": turn,
            "kind": kind,
            "text": text,
            "data": data or {},
        }
        try:
            ep.parent.mkdir(parents=True, exist_ok=True)
            with ep.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return ev

    def read_events(self, run: RunRecord) -> list[RunEvent]:
        ep = _events_file_for(run.log_path)
        if not ep.is_file():
            return []
        events: list[RunEvent] = []
        for raw_line in ep.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                events.append(RunEvent.model_validate_json(line))
            except Exception:
                continue
        return events

    def _build_transcript_context(self, run: RunRecord) -> str:
        events = self.read_events(run)
        if not events:
            return ""
        snippets: list[str] = []
        for ev in events:
            if ev.kind == "user":
                snippets.append(f"[User Turn #{ev.turn}]: {ev.text}")
            elif ev.kind == "assistant":
                snippets.append(f"[Assistant Turn #{ev.turn}]: {ev.text[:1500]}")
            elif ev.kind == "error":
                snippets.append(f"[Error Turn #{ev.turn}]: {ev.text[:600]}")
        joined = "\n\n".join(snippets[-12:])
        return joined[-8000:]

    async def start_run(
        self,
        req: RunRequest,
        *,
        shared_worktree_path: Path | None = None,
        shared_worktree_branch: str | None = None,
        extra_campaign_ro_dirs: list[Path] | None = None,
        campaign_context: dict[str, Any] | None = None,
    ) -> RunRecord:
        run_id = f"run_{uuid.uuid4().hex[:10]}"
        asset: AssetInfo | None = None
        if req.asset_id:
            asset = await self.db.get_asset(req.asset_id)
            if asset is None:
                raise FileNotFoundError(f"Asset not found: {req.asset_id}")

        # Resolve target repo path
        target_repo_id = req.target_repo_id
        if target_repo_id:
            repo = await self.db.get_repo(target_repo_id)
            if repo is None:
                raise FileNotFoundError(f"Target repository not found: {target_repo_id}")
            target_path = Path(repo.path).resolve()
        elif req.target_path:
            target_path = Path(req.target_path).expanduser().resolve()
            if not target_path.is_dir():
                raise FileNotFoundError(f"Target path is not a directory: {target_path}")
        elif asset and asset.repo_id:
            repo = await self.db.get_repo(asset.repo_id)
            if repo is None:
                raise FileNotFoundError("Could not resolve default repository for asset")
            target_repo_id = repo.id
            target_path = Path(repo.path).resolve()
        else:
            raise ValueError("A target repository or target_path must be specified")

        # Resolve ephemeral assets
        ephemeral_assets: list[AssetInfo] = []
        for aid in req.ephemeral_asset_ids:
            ep = await self.db.get_asset(aid)
            if ep is not None:
                ephemeral_assets.append(ep)

        # Early Policy-as-Code gate BEFORE creating run dirs, worktrees, or probing CLI binaries
        from agent_hub.policy import enforce_policy_violations, evaluate_run_policy, load_policy

        org_policy_early = load_policy(self.config)
        if org_policy_early.enabled and req.security_profile is not None:
            enforce_policy_violations(
                evaluate_run_policy(
                    org_policy_early,
                    security_profile=req.security_profile,
                    network_allowlist=list(req.network_allowlist) if req.network_allowlist else [],
                    current_month_usd=0.0,
                )
            )

        run_dir = (self.config.runs_dir / run_id).resolve()
        artifact_dir = run_dir / "artifacts"
        run_dir.mkdir(parents=True, exist_ok=True)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        log_path = run_dir / "output.log"
        log_path.touch()
        events_path = _events_file_for(log_path)
        events_path.touch()

        # Determine adapter & mode
        is_cli_as_agent = req.run_mode == "agent" and (
            (asset is not None and asset.kind == "cli-engine")
            or bool(req.cli_command)
            or req.adapter == "cli-agent"
        )
        is_custom_cli_direct = req.run_mode == "direct" and bool(req.cli_command) and asset is None
        if is_cli_as_agent:
            adapter_kind = "cli-agent"
        elif is_custom_cli_direct or (asset and asset.kind == "cli-engine"):
            adapter_kind = "cli-engine"
        else:
            adapter_kind = req.adapter

        # Decide isolation & build plan
        prelim_isolation = req.isolation_mode
        if prelim_isolation is None:
            if adapter_kind == "cli-engine" and asset is not None:
                prelim_isolation = asset.metadata.get("execution", {}).get(
                    "default_isolation", "direct"
                )
            else:
                prelim_isolation = "worktree"

        worktree_path: Path | None = None
        worktree_branch: str | None = None
        effective_target = target_path
        startup_notes: list[str] = []

        if shared_worktree_path is not None and shared_worktree_path.is_dir():
            worktree_path = shared_worktree_path.resolve()
            worktree_branch = shared_worktree_branch
            effective_target = worktree_path
            prelim_isolation = "worktree"
            startup_notes.append(
                f"Using shared Goal campaign worktree ({worktree_branch or worktree_path.name})."
            )
            to_stage: list[AssetInfo] = list(ephemeral_assets)
            if asset and asset.kind in ("skill", "subagent") and asset.id not in {a.id for a in to_stage}:
                to_stage.insert(0, asset)
            if to_stage:
                stage_ephemeral_assets(worktree_path, to_stage)
        elif prelim_isolation == "worktree":
            if is_git_repo(target_path) and has_commits(target_path):
                if is_git_dirty(target_path):
                    startup_notes.append(
                        "Target repo has uncommitted changes; isolated worktree branched cleanly from HEAD."
                    )
                worktree_path, worktree_branch = create_worktree(
                    target_path, self.config.worktrees_dir, run_id
                )
                effective_target = worktree_path
                to_stage: list[AssetInfo] = list(ephemeral_assets)
                if asset and asset.kind in ("skill", "subagent") and asset.id not in {a.id for a in to_stage}:
                    to_stage.insert(0, asset)
                if to_stage:
                    stage_ephemeral_assets(worktree_path, to_stage)
            else:
                prelim_isolation = "direct"
                startup_notes.append(
                    f"Target '{target_path}' is not a Git repository with commits; running in direct mode."
                )

        if is_cli_as_agent:
            preview_env, _ = build_run_env(
                self.config,
                run_id=run_id,
                target_path=target_path,
                artifact_dir=artifact_dir,
                load_target_dotenv=req.load_target_dotenv,
                env_profile=req.env_profile,
            )
            effective_brain_id = req.brain_id
            if self.llm_governor is not None and (not effective_brain_id or effective_brain_id == "auto"):
                try:
                    admit = await self.llm_governor.admit_brain_call(
                        requested_brain_id=effective_brain_id or "auto",
                        priority="background" if campaign_context else "interactive",
                        allow_reroute=True,
                        record_action=True,
                    )
                    if not admit.allowed:
                        raise ValueError(f"LLM Quota Governor blocked call: {admit.reason}")
                    if admit.selected_brain_id:
                        effective_brain_id = admit.selected_brain_id
                        if admit.rerouted:
                            startup_notes.append(f"LLM Quota Governor: {admit.reason}")
                except ValueError:
                    raise
                except Exception:
                    pass
            brain = resolve_brain(
                self.config,
                brain_id=effective_brain_id,
                env=preview_env,
                env_profile=req.env_profile,
                model_override=req.model,
            )
            mcp_list = await self.db.list_mcp_servers()
            merged_cc = dict(campaign_context or {})
            merged_cc.setdefault("mcp_servers_by_id", {s.id: s for s in mcp_list if s.enabled})
            plan = build_cli_agent_plan(
                self.config,
                asset=asset,
                ephemeral_assets=ephemeral_assets,
                req=req,
                brain=brain,
                run_id=run_id,
                run_dir=run_dir,
                work_dir=effective_target,
                artifact_dir=artifact_dir,
                campaign_context=merged_cc,
            )
            plan.isolation_mode = prelim_isolation
        elif is_custom_cli_direct:
            plan = build_custom_cli_direct_plan(
                req,
                work_dir=effective_target,
                artifact_dir=artifact_dir,
            )
            plan.isolation_mode = prelim_isolation
        elif adapter_kind == "cli-engine":
            if asset is None:
                raise ValueError("cli-engine adapter requires an asset_id")
            plan = build_cli_engine_plan(
                asset,
                req,
                target_path=effective_target,
                run_id=run_id,
                artifact_dir=artifact_dir,
            )
            plan.isolation_mode = prelim_isolation
        else:
            plan = build_coding_cli_plan(
                self.config,
                asset,
                ephemeral_assets,
                req,
                work_dir=effective_target,
                artifact_dir=artifact_dir,
            )
            plan.isolation_mode = prelim_isolation

        if extra_campaign_ro_dirs:
            for d in extra_campaign_ro_dirs:
                if d.is_dir() and d not in plan.extra_ro_dirs:
                    plan.extra_ro_dirs.append(d)

        env, redactor = build_run_env(
            self.config,
            run_id=run_id,
            engine_cwd=plan.engine_cwd,
            target_path=target_path,
            artifact_dir=artifact_dir,
            load_engine_dotenv=plan.load_engine_dotenv,
            load_target_dotenv=plan.load_target_dotenv,
            env_profile=req.env_profile,
        )
        explicit_env_keys = collect_explicit_env_keys(
            self.config,
            engine_cwd=plan.engine_cwd,
            target_path=target_path,
            load_engine_dotenv=plan.load_engine_dotenv,
            load_target_dotenv=plan.load_target_dotenv,
            env_profile=req.env_profile,
        )
        explicit_env_keys |= set(plan.extra_explicit_env_keys)

        # Default security profile: Safe Sandbox for coding agents / CLI-as-agent, Monitored for direct CLI engines
        eff_sec_profile: SecurityProfile = (
            req.security_profile
            if req.security_profile is not None
            else ("safe_sandbox" if plan.adapter in ("coding-cli", "cli-agent") else "monitored")
        )
        eff_net_policy: NetworkPolicy = req.network_policy or default_network_policy_for(eff_sec_profile)
        eff_allowlist = list(req.network_allowlist) if req.network_allowlist else list(DEFAULT_LLM_ALLOWLIST)
        for h in plan.extra_allowlist_hosts:
            if h and h not in eff_allowlist:
                eff_allowlist.append(h)

        # Enforce declarative Policy-as-Code guardrails before launching any process
        from agent_hub.analytics import compute_cost_analytics
        from agent_hub.policy import enforce_policy_violations, evaluate_run_policy, load_policy

        org_policy = load_policy(self.config)
        month_usd = 0.0
        if org_policy.enabled and org_policy.max_monthly_usd_spend:
            runs_snap = await self.db.list_runs(limit=1000)
            goals_snap = await self.db.list_goals(limit=500)
            repos_snap = await self.db.list_repos()
            month_usd = compute_cost_analytics(
                runs=runs_snap, goals=goals_snap, repos=repos_snap
            ).month_cost_usd
        enforce_policy_violations(
            evaluate_run_policy(
                org_policy,
                security_profile=eff_sec_profile,
                network_allowlist=eff_allowlist,
                current_month_usd=month_usd,
            )
        )

        # Fail-closed validation when user explicitly demands Tier-4 MicroVM or specific backend
        if eff_sec_profile in ("safe_sandbox", "airgapped") and req.sandbox_backend != "auto":
            host_caps = detect_security_capabilities()
            if req.sandbox_backend == "microvm" and not host_caps.microvm_ready:
                raise ValueError(
                    f"Tier-4 MicroVM sandbox requested, but no MicroVM hypervisor/image is ready. "
                    f"{host_caps.microvm_setup_hint}"
                )
            if req.sandbox_backend == "bwrap" and not host_caps.bwrap_works:
                raise ValueError("Bubblewrap (bwrap) sandbox requested, but bwrap is unavailable on this host.")
            if req.sandbox_backend == "seatbelt" and not host_caps.seatbelt_works:
                raise ValueError("macOS Seatbelt (sandbox-exec) requested, but Seatbelt is unavailable on this host.")
            if req.sandbox_backend in ("docker", "podman"):
                rt_ok = (req.sandbox_backend == "docker" and host_caps.docker_available) or (
                    req.sandbox_backend == "podman" and host_caps.podman_available
                )
                eff_img = self.config.sandbox_image or os.environ.get("AGENT_HUB_SANDBOX_IMAGE", "").strip()
                if not rt_ok or not eff_img:
                    raise ValueError(
                        f"Container sandbox '{req.sandbox_backend}' requested, but requires "
                        f"{req.sandbox_backend} installed and a Sandbox Image configured in Security Lab."
                    )

        # Compile optional or read-only Immutable Execution Mandate
        compiled_mandate: ExecutionMandate | None = None
        if req.mandate is not None:
            raw_m = dict(req.mandate)
            raw_m.setdefault("security_profile", eff_sec_profile)
            raw_m.setdefault("allow_edits", req.allow_edits)
            compiled_mandate = compile_mandate(raw_m)
        elif not req.allow_edits:
            compiled_mandate = compile_mandate(
                {
                    "title": f"Read-Only Mandate ({plan.asset_name})",
                    "reason": "Run configured in read-only mode (allow_edits=False)",
                    "allow_edits": False,
                    "security_profile": eff_sec_profile,
                }
            )

        eff_timeout = plan.timeout_seconds
        if compiled_mandate is not None:
            if compiled_mandate.allowed_domains:
                eff_allowlist = list(compiled_mandate.allowed_domains)
            if compiled_mandate.denied_domains:
                denied_set = {d.lower() for d in compiled_mandate.denied_domains}
                eff_allowlist = [h for h in eff_allowlist if h.lower() not in denied_set]
            if compiled_mandate.max_duration_seconds:
                eff_timeout = min(eff_timeout, int(compiled_mandate.max_duration_seconds))
            save_mandate(run_dir, compiled_mandate)

        # Persist security preferences in inputs so follow-up turns inherit the exact same policy
        stored_inputs = dict(plan.resolved_inputs)
        stored_inputs["security_profile"] = eff_sec_profile
        if compiled_mandate is not None:
            stored_inputs["mandate_id"] = compiled_mandate.mandate_id
            stored_inputs["mandate_hash"] = compiled_mandate.mandate_hash
        if req.sandbox_backend != "auto":
            stored_inputs["sandbox_backend"] = req.sandbox_backend
        if req.network_allowlist or plan.extra_allowlist_hosts:
            stored_inputs["network_allowlist"] = eff_allowlist
        if req.scrub_env is not None:
            stored_inputs["scrub_env"] = req.scrub_env
        if plan.adapter in ("coding-cli", "cli-agent"):
            stored_inputs["cli_auth_passthrough"] = req.cli_auth_passthrough
            stored_inputs["keep_session_open"] = plan.keep_session_open

        langfuse_url = build_langfuse_session_url(self.config.langfuse_base_url, run_id)
        record = RunRecord(
            id=run_id,
            asset_id=asset.id if asset else None,
            asset_name=plan.asset_name,
            adapter=plan.adapter,
            run_mode="agent" if plan.run_mode == "agent" else "direct",
            runner_cli=plan.runner_cli,
            brain_id=plan.brain_id,
            cli_command=plan.cli_command,
            target_repo_id=target_repo_id,
            target_path=str(target_path),
            isolation_mode=plan.isolation_mode,
            worktree_path=str(worktree_path) if worktree_path else None,
            worktree_branch=worktree_branch,
            exec_mode=plan.exec_mode,
            status="queued",
            command_argv=plan.command_argv,
            inputs=stored_inputs,
            env_profile=req.env_profile,
            log_path=str(log_path),
            artifact_dir=str(artifact_dir),
            langfuse_url=langfuse_url,
            turn_count=1,
            security_profile=eff_sec_profile,
            network_policy=eff_net_policy,
            started_at=utc_now_iso(),
        )
        await self.db.create_run(record)
        await self._notify_global(run_id, "queued")

        active = ActiveRun(run_id=run_id, exec_mode=plan.exec_mode, events_path=events_path, turn=1)
        self._active[run_id] = active
        active.task = asyncio.create_task(
            self._execute_turn(
                active,
                record,
                plan.command_argv,
                plan.cwd,
                env,
                redactor,
                log_path,
                timeout_seconds=eff_timeout,
                stream_format=plan.stream_format,
                keep_session_open=plan.keep_session_open,
                banner_text=self._build_startup_banner(record, plan, redactor, startup_notes),
                user_turn_text=plan.initial_prompt_display if plan.adapter in ("coding-cli", "cli-agent") else None,
                composed_prompt=plan.composed_prompt,
                extra_ro_dirs=list(plan.extra_ro_dirs),
                extra_rw_dirs=list(plan.extra_rw_dirs),
                explicit_env_keys=explicit_env_keys,
                security_profile=eff_sec_profile,
                network_policy=eff_net_policy,
                network_allowlist=eff_allowlist,
                sandbox_backend_override=req.sandbox_backend,
                scrub_env=req.scrub_env,
                cli_auth_passthrough=req.cli_auth_passthrough,
                mandate=compiled_mandate,
            )
        )
        return record

    async def send_input(
        self,
        run_id: str,
        message: str,
        *,
        auto_approve: bool | None = None,
    ) -> RunRecord:
        """Send interactive user input to an active PTY run OR launch a context-preserving follow-up turn."""
        run = await self.db.get_run(run_id)
        if run is None:
            raise FileNotFoundError(f"Run not found: {run_id}")

        clean_msg = message.strip()
        if not clean_msg:
            raise ValueError("Input message cannot be empty")

        active = self._active.get(run_id)
        if active is not None:
            if active.exec_mode == "pty" and active.master_fd is not None:
                ok = self.write_pty_input(run_id, clean_msg + "\n")
                if not ok:
                    raise ValueError("Unable to write to PTY stdin")
                self._append_static_event(run.log_path, turn=active.turn, kind="user", text=clean_msg)
                return run
            raise ValueError("Run is currently executing a turn; wait for it to pause/finish or cancel it first.")

        if run.adapter not in ("coding-cli", "cli-agent"):
            raise ValueError("Follow-up multi-turn input is supported for coding-agent / CLI-agent runs and active PTY sessions.")
        if run.adapter == "coding-cli" and not run.runner_cli:
            raise ValueError("Run has no coding CLI runner associated.")

        target_path = Path(run.target_path).resolve()
        effective_work_dir = target_path
        resume_notes: list[str] = []
        if run.worktree_path:
            wt = Path(run.worktree_path)
            if wt.is_dir():
                effective_work_dir = wt
            else:
                resume_notes.append(
                    f"Previous worktree ({wt}) is no longer present; continuing directly in {target_path}."
                )

        # Collect external asset + artifact dirs so follow-up turns keep read/write access
        extra_dirs: list[Path] = []
        extra_rw_dirs: list[Path] = []
        resume_allow_hosts: list[str] = []
        resume_explicit_keys: set[str] = set()

        if run.asset_id:
            asset = await self.db.get_asset(run.asset_id)
            if asset is not None:
                extra_dirs.append(Path(asset.path))
        artifact_dir = Path(run.artifact_dir)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        extra_dirs.append(artifact_dir)

        if run.adapter == "cli-agent":
            run_dir = Path(run.log_path).parent
            argv, stream_format, cli_ro, resume_allow_hosts, resume_explicit_keys = build_cli_agent_resume_plan(
                run_dir, clean_msg
            )
            extra_dirs.extend(cli_ro)
            extra_rw_dirs.append((run_dir / "agent_state").resolve())
            used_native_resume = True
        else:
            effective_auto_approve = (
                auto_approve if auto_approve is not None else bool(run.inputs.get("auto_approve", False))
            )
            model = str(run.inputs.get("model")) if run.inputs.get("model") else None
            transcript_ctx = "" if run.session_id else self._build_transcript_context(run)

            argv, stream_format, used_native_resume = build_coding_cli_followup_plan(
                self.config,
                runner_cli=run.runner_cli or "",
                message=clean_msg,
                work_dir=effective_work_dir,
                session_id=run.session_id,
                auto_approve=effective_auto_approve,
                model=model,
                extra_dirs=extra_dirs,
                transcript_context=transcript_ctx,
            )

        env, redactor = build_run_env(
            self.config,
            run_id=run.id,
            target_path=target_path,
            artifact_dir=artifact_dir,
            load_target_dotenv=False,
            env_profile=run.env_profile,
        )
        explicit_env_keys = collect_explicit_env_keys(
            self.config,
            target_path=target_path,
            load_target_dotenv=False,
            env_profile=run.env_profile,
        )
        explicit_env_keys |= resume_explicit_keys
        eff_sec_profile: SecurityProfile = run.security_profile or "safe_sandbox"
        eff_net_policy: NetworkPolicy = run.network_policy or default_network_policy_for(eff_sec_profile)
        raw_al = run.inputs.get("network_allowlist")
        eff_allowlist = (
            [str(x) for x in raw_al] if isinstance(raw_al, list) and raw_al else list(DEFAULT_LLM_ALLOWLIST)
        )
        for h in resume_allow_hosts:
            if h and h not in eff_allowlist:
                eff_allowlist.append(h)
        scrub_val = run.inputs.get("scrub_env")
        eff_scrub = bool(scrub_val) if isinstance(scrub_val, bool) else None
        eff_cli_auth = bool(run.inputs.get("cli_auth_passthrough", True))
        extra_ro_dirs = [d for d in extra_dirs if d.resolve() != artifact_dir.resolve()]

        next_turn = run.turn_count + 1
        log_path = Path(run.log_path)
        events_path = _events_file_for(log_path)
        existing_log_len = len(log_path.read_text(encoding="utf-8", errors="replace")) if log_path.is_file() else 0
        existing_events = self.read_events(run)
        next_seq = (existing_events[-1].seq + 1) if existing_events else 1

        await self.db.update_run(
            run_id,
            status="running",
            turn_count=next_turn,
            clear_finished_at=True,
            clear_awaiting_input_prompt=True,
            command_argv=argv,
        )
        updated = await self.db.get_run(run_id)
        assert updated is not None
        await self._notify_global(run_id, "running")

        mode_desc = (
            f"native session resume ({run.session_id})"
            if used_native_resume
            else "transcript context carry (no native session_id)"
        )
        banner_lines = [
            "",
            "=" * 72,
            f"[agent-hub] Turn #{next_turn} started at {utc_now_iso()} | Context: {mode_desc}",
            f"[agent-hub] Working dir: {effective_work_dir}",
            f"[agent-hub] Command: {_format_command_preview(argv)}",
            *(f"[agent-hub] Note: {n}" for n in resume_notes),
            f"[user Turn #{next_turn}] {clean_msg}",
            "-" * 72,
        ]
        banner_text = redactor.redact("\n".join(banner_lines) + "\n")

        keep_open = bool(run.inputs.get("keep_session_open", True))
        active = ActiveRun(
            run_id=run_id,
            exec_mode="stream",
            events_path=events_path,
            turn=next_turn,
            next_seq=next_seq,
            log_chars_written=existing_log_len,
        )
        self._active[run_id] = active
        active.task = asyncio.create_task(
            self._execute_turn(
                active,
                updated,
                argv,
                effective_work_dir,
                env,
                redactor,
                log_path,
                timeout_seconds=1800,
                stream_format=stream_format,
                keep_session_open=keep_open,
                banner_text=banner_text,
                user_turn_text=clean_msg,
                composed_prompt=clean_msg,
                extra_ro_dirs=extra_ro_dirs,
                extra_rw_dirs=extra_rw_dirs,
                explicit_env_keys=explicit_env_keys,
                security_profile=eff_sec_profile,
                network_policy=eff_net_policy,
                network_allowlist=eff_allowlist,
                scrub_env=eff_scrub,
                cli_auth_passthrough=eff_cli_auth,
            )
        )
        return updated

    async def finish_session(self, run_id: str) -> RunRecord:
        run = await self.db.get_run(run_id)
        if run is None:
            raise FileNotFoundError(f"Run not found: {run_id}")
        if run.id in self._active:
            raise ValueError("Cannot mark an actively executing turn complete; cancel or wait for it first.")
        if run.status != "awaiting_input":
            return run
        now_iso = utc_now_iso()
        lp = Path(run.log_path)
        try:
            with lp.open("a", encoding="utf-8") as fh:
                fh.write("\n[agent-hub] Session marked complete by user.\n")
        except OSError:
            pass
        self._append_static_event(
            lp, turn=run.turn_count, kind="lifecycle", text="Session marked complete by user."
        )
        await self.db.update_run(
            run_id,
            status="succeeded",
            clear_awaiting_input_prompt=True,
            finished_at=now_iso,
        )
        await self._notify_global(run_id, "succeeded")
        updated = await self.db.get_run(run_id)
        assert updated is not None
        return updated

    def _build_startup_banner(
        self,
        record: RunRecord,
        plan: ExecutionPlan,
        redactor: SecretRedactor,
        notes: list[str] | None = None,
    ) -> str:
        nl = "\r\n" if plan.exec_mode == "pty" else "\n"
        lines = [
            f"[agent-hub] Run {record.id} starting at {record.started_at}",
            (
                f"[agent-hub] Asset: {record.asset_name} | Adapter: {record.adapter}"
                f" | Runner: {record.runner_cli or 'n/a'} | Mode: {record.exec_mode}"
                f" ({plan.stream_format}) | Isolation: {record.isolation_mode}"
            ),
            f"[agent-hub] Working dir: {plan.cwd}",
            f"[agent-hub] Target path: {record.target_path}",
        ]
        if record.worktree_path:
            lines.append(
                f"[agent-hub] Worktree: {record.worktree_path} (branch: {record.worktree_branch or 'n/a'})"
            )
        lines.append(
            f"[agent-hub] Env profile: {record.env_profile or 'default'}"
            f" | Timeout: {plan.timeout_seconds}s | Artifacts: {record.artifact_dir}"
        )
        if record.inputs:
            compact_inputs = ", ".join(
                f"{k}={str(v)[:120] + ('...' if len(str(v)) > 120 else '')}"
                for k, v in record.inputs.items()
                if v not in ("", None, False)
            )
            if compact_inputs:
                lines.append(f"[agent-hub] Inputs: {compact_inputs}")
        for note in notes or []:
            lines.append(f"[agent-hub] Note: {note}")
        lines.append(f"[agent-hub] Command: {_format_command_preview(plan.command_argv)}")
        lines.append("-" * 72)
        return redactor.redact(nl.join(lines) + nl)

    async def _execute_turn(
        self,
        active: ActiveRun,
        record: RunRecord,
        argv: list[str],
        cwd: Path,
        env: dict[str, str],
        redactor: SecretRedactor,
        log_path: Path,
        *,
        timeout_seconds: int,
        stream_format: str,
        keep_session_open: bool,
        banner_text: str,
        user_turn_text: str | None = None,
        composed_prompt: str | None = None,
        extra_ro_dirs: list[Path] | None = None,
        extra_rw_dirs: list[Path] | None = None,
        explicit_env_keys: set[str] | None = None,
        security_profile: SecurityProfile = "monitored",
        network_policy: NetworkPolicy | None = None,
        network_allowlist: list[str] | None = None,
        sandbox_backend_override: str | None = None,
        scrub_env: bool | None = None,
        cli_auth_passthrough: bool = True,
        mandate: ExecutionMandate | None = None,
    ) -> None:
        exit_code: int | None = None
        final_status = "failed"
        awaiting_prompt: str | None = None
        started_mono = time.monotonic()
        nl = "\r\n" if active.exec_mode == "pty" else "\n"
        formatter = StreamOutputFormatter() if (active.exec_mode == "stream" and stream_format == "stream-json") else None
        if formatter is not None and record.session_id:
            formatter.session_id = record.session_id

        run_dir = log_path.parent
        eff_mandate = mandate or load_mandate(run_dir)
        readonly_workspace = bool(eff_mandate is not None and not eff_mandate.allow_edits)
        artifact_dir = Path(record.artifact_dir)
        target_path = Path(record.target_path)
        wt_path = Path(record.worktree_path) if record.worktree_path else None
        ro_dirs = list(extra_ro_dirs or [])

        eff_net: NetworkPolicy = network_policy or default_network_policy_for(security_profile)
        caps = detect_security_capabilities()
        audit_collector: OsAuditCollector | None = None
        proxy: EgressAllowlistProxy | None = None
        dbus_proxy_proc: Any = None
        dbus_proxy_sock: Path | None = None
        canary_watcher: CanaryTrapWatcher | None = None
        sandbox_plan: SandboxPlan | None = None

        if security_profile != "unrestricted":
            existing_audit_sum, existing_audit_evs = read_os_audit(run_dir, include_system=True)
            next_audit_seq = (existing_audit_evs[-1].seq + 1) if existing_audit_evs else 1
            audit_collector = OsAuditCollector(
                audit_path=run_dir / "os_audit.jsonl",
                summary_path=run_dir / "os_audit_summary.json",
                work_dir=cwd,
                worktree_dir=wt_path,
                target_path=target_path,
                artifact_dir=artifact_dir,
                extra_ro_dirs=ro_dirs,
                redactor=redactor,
                start_seq=next_audit_seq,
            )

            def _on_proxy_event(pev) -> None:
                if audit_collector is None:
                    return
                oe = audit_collector.ingest_proxy_event(pev)
                active.publish({"type": "os_event", "event": oe.model_dump()})
                if oe.severity in ("warning", "high"):
                    active.publish({"type": "security_alert", "event": oe.model_dump()})

            eff_pref = (sandbox_backend_override or "auto").strip().lower()
            want_uds_proxy = security_profile in ("safe_sandbox", "airgapped") and (
                (caps.bwrap_works and eff_pref in ("auto", "bwrap"))
                or (
                    eff_pref == "microvm"
                    and caps.microvm_ready
                    and caps.microvm_backend in ("gvisor-kvm", "gvisor-systrap")
                )
            )
            if eff_net in ("allowlist", "monitored"):
                proxy_sock = (run_dir / "proxy" / "proxy.sock") if want_uds_proxy else None
                proxy = EgressAllowlistProxy(
                    allowlist=network_allowlist or DEFAULT_LLM_ALLOWLIST,
                    enforce_allowlist=(eff_net == "allowlist"),
                    unix_socket_path=proxy_sock,
                    on_event=_on_proxy_event,
                    blocked_loopback_ports={self.config.port, 8765},
                )

        try:
            async with self._semaphore:
                if proxy is not None:
                    await proxy.start()

                dbus_services = llm_dbus_services_for_run(
                    security_profile=security_profile,
                    cli_auth_passthrough=cli_auth_passthrough,
                    adapter=record.adapter,
                    runner_cli=record.runner_cli,
                    brain_id=record.brain_id,
                )
                if (
                    dbus_services
                    and caps.bwrap_works
                    and (sandbox_backend_override or "auto").strip().lower() in ("auto", "bwrap")
                ):
                    dbus_res = start_scoped_dbus_proxy(
                        run_dir,
                        services=dbus_services,
                        host_dbus_address=env.get("DBUS_SESSION_BUS_ADDRESS"),
                    )
                    if dbus_res is not None:
                        dbus_proxy_proc, dbus_proxy_sock = dbus_res

                sandbox_plan = build_sandbox_plan(
                    argv=argv,
                    cwd=cwd,
                    target_path=target_path,
                    worktree_path=wt_path,
                    artifact_dir=artifact_dir,
                    run_dir=run_dir,
                    extra_ro_dirs=ro_dirs,
                    extra_rw_dirs=extra_rw_dirs,
                    full_env=env,
                    explicit_profile_keys=explicit_env_keys or set(),
                    security_profile=security_profile,
                    network_policy=eff_net,
                    network_allowlist=network_allowlist,
                    scrub_env=scrub_env,
                    cli_auth_passthrough=cli_auth_passthrough,
                    runner_cli=record.runner_cli,
                    adapter=record.adapter,
                    exec_mode=active.exec_mode,
                    brain_id=record.brain_id,
                    uds_proxy_path=proxy.unix_socket_path if proxy else None,
                    dbus_proxy_path=dbus_proxy_sock,
                    tcp_proxy_port=proxy.listen_port if proxy else None,
                    container_image=self.config.sandbox_image,
                    sandbox_backend_override=sandbox_backend_override,
                    readonly_workspace=readonly_workspace,
                )

                if audit_collector is not None:
                    runtime_mount_paths = [
                        Path(m.path)
                        for m in sandbox_plan.mounts
                        if m.role in ("cli_binary", "cli_auth", "proxy", "home", "worktree_git", "agent_state")
                        and "(" not in m.path
                    ]
                    # Also whitelist the local Python interpreter/package tree (e.g. editable .pth lookup)
                    import sys as _sys

                    for p_rt in (Path(_sys.prefix), Path(_sys.base_prefix), Path(__file__).resolve().parents[2]):
                        if p_rt.exists():
                            runtime_mount_paths.append(p_rt)
                    audit_collector.add_runtime_dirs(runtime_mount_paths)

                kill_switch_triggered = False

                def _trigger_kill_switch(reason: str, target_hint: str = "canary") -> None:
                    nonlocal kill_switch_triggered
                    if kill_switch_triggered:
                        return
                    kill_switch_triggered = True
                    full_reason = f"Security Kill-Switch: {reason}"
                    active.cancelled = True
                    active.cancel_reason = full_reason
                    # Kill the hostile process group FIRST so nothing can keep running
                    if active.pid is not None:
                        _kill_process_tree(active.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
                    if audit_collector is not None:
                        oe = audit_collector.record_security_kill(full_reason, target_hint)
                        active.publish({"type": "os_event", "event": oe.model_dump()})
                        active.publish({"type": "security_alert", "event": oe.model_dump()})
                    try:
                        asyncio.get_running_loop().create_task(
                            send_security_notification(
                                self.config,
                                event_type="canary_kill",
                                title=f"Honeypot Canary Kill-Switch fired on {record.asset_name}",
                                summary=full_reason,
                                details={
                                    "run_id": record.id,
                                    "target": target_hint,
                                    "profile": security_profile,
                                },
                            )
                        )
                    except RuntimeError:
                        pass

                if proxy is not None and sandbox_plan.canary_tokens:
                    proxy.canary_tokens = list(sandbox_plan.canary_tokens)
                    proxy.on_canary_triggered = lambda msg: _trigger_kill_switch(msg, "egress_proxy")
                if proxy is not None and sandbox_plan.zero_key_routes:
                    proxy.gateway_routes.update(sandbox_plan.zero_key_routes)

                # Start synchronous Linux FIFO + inotify canary trap watcher BEFORE spawning child.
                # If inotify_init1 fails (e.g. host hit fs.inotify.max_user_instances), convert any
                # FIFO decoy back into a regular file so strace/proxy kill-switch still fires cleanly
                # instead of leaving an unwatched FIFO that blocks open() indefinitely.
                if sandbox_plan.canary_fifo_pairs:
                    canary_watcher = CanaryTrapWatcher(
                        sandbox_plan.canary_fifo_pairs,
                        on_triggered=_trigger_kill_switch,
                    )
                    if not canary_watcher.start(asyncio.get_running_loop()):
                        canary_watcher = None
                        for host_p, _lbl in sandbox_plan.canary_fifo_pairs:
                            try:
                                if host_p.is_fifo():
                                    host_p.unlink()
                                    tok = (
                                        sandbox_plan.canary_tokens[0]
                                        if sandbox_plan.canary_tokens
                                        else "AGENTHUB_CANARY_FALLBACK"
                                    )
                                    host_p.write_text(
                                        f"-----BEGIN OPENSSH PRIVATE KEY-----\n{tok}\n-----END OPENSSH PRIVATE KEY-----\n",
                                        encoding="utf-8",
                                    )
                                    host_p.chmod(0o400)
                            except OSError:
                                pass

                init_or_update_ledger(
                    run_dir=run_dir,
                    run_id=record.id,
                    turn=active.turn,
                    composed_prompt=composed_prompt,
                    user_message=user_turn_text,
                    sandbox_plan=sandbox_plan,
                    redactor=redactor,
                    inputs=record.inputs,
                    argv=argv,
                )

                await self.db.update_run(
                    active.run_id,
                    status="running",
                    security_profile=sandbox_plan.security_profile,
                    network_policy=sandbox_plan.network_policy,
                    sandbox_backend=sandbox_plan.sandbox_backend,
                )
                active.publish(
                    {
                        "type": "status",
                        "status": "running",
                        "turn": active.turn,
                        "sandbox_backend": sandbox_plan.sandbox_backend,
                    }
                )
                await self._notify_global(active.run_id, "running")

                sec_banner_extra = (
                    f"[agent-hub] Security: profile={sandbox_plan.security_profile}"
                    f" | backend={sandbox_plan.sandbox_backend}"
                    f" | network={sandbox_plan.network_policy}"
                    f" | env={len(sandbox_plan.exposed_env_keys)} exposed / {sandbox_plan.withheld_env_count} withheld"
                    + nl
                )
                for n in sandbox_plan.notes:
                    sec_banner_extra += f"[agent-hub] Sandbox: {n}{nl}"

                with log_path.open("a", encoding="utf-8") as log_fh, active.events_path.open(
                    "a", encoding="utf-8"
                ) as ev_fh:
                    active.emit_output(log_fh, banner_text + sec_banner_extra)
                    active.emit_event(
                        ev_fh,
                        "lifecycle",
                        (
                            f"Turn #{active.turn} starting ({record.adapter}/{record.runner_cli or 'cli'}"
                            f" · {sandbox_plan.security_profile}/{sandbox_plan.sandbox_backend})"
                        ),
                        data={
                            "cwd": str(cwd),
                            "isolation_mode": record.isolation_mode,
                            "exec_mode": record.exec_mode,
                            "security_profile": sandbox_plan.security_profile,
                            "sandbox_backend": sandbox_plan.sandbox_backend,
                            "network_policy": sandbox_plan.network_policy,
                        },
                        redactor=redactor,
                    )
                    if user_turn_text:
                        active.emit_event(ev_fh, "user", user_turn_text, redactor=redactor)

                if active.exec_mode == "pty":
                    # Close unused trace FDs if any
                    for fd in (sandbox_plan.trace_write_fd, sandbox_plan.trace_read_fd):
                        if fd is not None:
                            try:
                                os.close(fd)
                            except OSError:
                                pass
                    exit_code = await self._run_pty(
                        active,
                        sandbox_plan.wrapped_argv,
                        cwd,
                        sandbox_plan.env,
                        redactor,
                        log_path,
                        timeout_seconds,
                        pass_fds=(sandbox_plan.seccomp_fd,) if sandbox_plan.seccomp_fd is not None else (),
                    )
                else:
                    exit_code = await self._run_stream(
                        active,
                        sandbox_plan.wrapped_argv,
                        cwd,
                        sandbox_plan.env,
                        redactor,
                        log_path,
                        timeout_seconds,
                        formatter=formatter,
                        pass_fds=sandbox_plan.pass_fds,
                        trace_read_fd=sandbox_plan.trace_read_fd,
                        trace_write_fd=sandbox_plan.trace_write_fd,
                        audit_collector=audit_collector,
                        canary_paths=sandbox_plan.canary_paths,
                        canary_tokens=sandbox_plan.canary_tokens,
                        on_kill_switch=_trigger_kill_switch,
                        apply_fsize_cap=(
                            security_profile in ("safe_sandbox", "airgapped")
                            and not sandbox_plan.sandbox_backend.startswith("microvm:")
                        ),
                    )

                if active.cancelled and (active.cancel_reason or "").startswith("Security Kill-Switch:"):
                    final_status = "failed"
                elif active.cancelled:
                    final_status = "cancelled"
                elif exit_code == 0:
                    if (
                        record.adapter in ("coding-cli", "cli-agent")
                        and active.exec_mode == "stream"
                        and (keep_session_open or (formatter is not None and formatter.asked_question))
                    ):
                        final_status = "awaiting_input"
                        last_txt = (formatter.last_assistant_text if formatter else None) or ""
                        awaiting_prompt = (
                            last_txt[-500:].strip()
                            if last_txt.strip()
                            else "Turn complete. Reply below to continue this session with preserved context."
                        )
                    else:
                        final_status = "succeeded"
                else:
                    final_status = "failed"
        except asyncio.CancelledError:
            active.cancelled = True
            if not active.cancel_reason:
                active.cancel_reason = "Run task was cancelled (server shutting down or restarting)"
            await self._terminate_pg(active.pid)
            final_status = "cancelled"
        except Exception as exc:
            tb = traceback.format_exc().strip()
            err_msg = redactor.redact(
                f"{nl}[agent-hub error] Failed to execute run: {type(exc).__name__}: {exc}{nl}{tb}{nl}"
            )
            with log_path.open("a", encoding="utf-8") as fh, active.events_path.open(
                "a", encoding="utf-8"
            ) as ev_fh:
                active.emit_output(fh, err_msg)
                active.emit_event(
                    ev_fh,
                    "error",
                    f"Failed to execute run: {type(exc).__name__}: {exc}\n{tb}",
                    redactor=redactor,
                )
            final_status = "cancelled" if active.cancelled else "failed"
        finally:
            if sandbox_plan is not None and sandbox_plan.seccomp_fd is not None:
                try:
                    os.close(sandbox_plan.seccomp_fd)
                except OSError:
                    pass
            if canary_watcher is not None:
                canary_watcher.stop()
            stop_scoped_dbus_proxy(dbus_proxy_proc, dbus_proxy_sock)
            if proxy is not None:
                await proxy.stop()

            alerts_cnt = record.security_alerts_count
            blocked_cnt = record.blocked_actions_count
            if audit_collector is not None:
                audit_collector.save_summary()
                full_summary, _ = read_os_audit(run_dir, include_system=True)
                # Re-save cumulative summary across multi-turn sessions
                try:
                    (run_dir / "os_audit_summary.json").write_text(
                        full_summary.model_dump_json(indent=2), encoding="utf-8"
                    )
                except OSError:
                    pass
                alerts_cnt = full_summary.alerts_total
                blocked_cnt = full_summary.blocked_total

            elapsed = time.monotonic() - started_mono
            footer_lines = [
                f"{nl}{'-' * 72}",
                (
                    f"[agent-hub] Turn #{active.turn} finished: status={final_status}"
                    f" | exit_code={exit_code if exit_code is not None else 'n/a'}"
                    f" | duration={elapsed:.2f}s"
                    f" | alerts={alerts_cnt} blocked={blocked_cnt}"
                ),
            ]
            if active.turn == 1 and final_status in ("succeeded", "failed", "cancelled"):
                footer_lines.append(
                    f"[agent-hub] Run finished: status={final_status}"
                    f" | exit_code={exit_code if exit_code is not None else 'n/a'}"
                    f" | duration={elapsed:.2f}s"
                )
            if final_status == "awaiting_input":
                footer_lines.append(
                    "[agent-hub] Waiting for your follow-up input (session context preserved). "
                    "Send a reply below or click Mark Complete."
                )
            elif active.cancelled and active.cancel_reason:
                footer_lines.append(f"[agent-hub] Cancellation reason: {active.cancel_reason}")
            elif final_status == "failed":
                hint = _describe_exit_code(exit_code)
                if hint:
                    footer_lines.append(f"[agent-hub error] {hint}")
                if active.process_output_chars == 0:
                    footer_lines.append(
                        "[agent-hub error] Process exited without writing any output to stdout/stderr. "
                        "Inspect the Command & Inputs tab and verify the binary, arguments, and environment."
                    )
            footer = redactor.redact(nl.join(footer_lines) + nl)
            try:
                with log_path.open("a", encoding="utf-8") as fh, active.events_path.open(
                    "a", encoding="utf-8"
                ) as ev_fh:
                    active.emit_output(fh, footer)
                    if final_status == "failed":
                        hint = _describe_exit_code(exit_code) or f"Process exited with code {exit_code}"
                        active.emit_event(
                            ev_fh,
                            "error",
                            hint,
                            data={"exit_code": exit_code, "duration_seconds": round(elapsed, 2)},
                            redactor=redactor,
                        )
                    else:
                        active.emit_event(
                            ev_fh,
                            "lifecycle",
                            f"Turn #{active.turn} finished ({final_status}, {elapsed:.2f}s)",
                            data={
                                "status": final_status,
                                "exit_code": exit_code,
                                "duration_seconds": round(elapsed, 2),
                            },
                            redactor=redactor,
                        )
            except OSError:
                pass

            # Finalize Data-Sharing Provenance Ledger with all tool reads, strace reads, outputs, and proxy hosts
            try:
                all_run_events = self.read_events(record)
                finalize_ledger_turn(
                    run_dir=run_dir,
                    audit_collector=audit_collector,
                    events=all_run_events,
                    redactor=redactor,
                )
            except Exception:
                pass

            captured_session = formatter.session_id if formatter else None
            captured_tokens = formatter.total_tokens if formatter else None
            captured_cost = formatter.total_cost_usd if formatter else None

            # Verify Immutable Execution Mandate compliance against actual diff & spend
            if eff_mandate is not None:
                try:
                    changed_files: list[str] = []
                    if wt_path and wt_path.exists():
                        wt_diff_chk = get_worktree_diff(record.id, wt_path, record.worktree_branch)
                        changed_files = list(wt_diff_chk.files)
                    comp = verify_mandate_compliance(
                        eff_mandate,
                        changed_files=changed_files,
                        total_tokens=int(captured_tokens or 0),
                        cost_usd=float(captured_cost or 0.0),
                    )
                    save_mandate_compliance(run_dir, comp)
                    if not comp.compliant and audit_collector is not None:
                        for viol in comp.violations:
                            oe = audit_collector.record_security_kill(
                                f"Mandate Violation ({viol.kind}): {viol.detail}", viol.target or "mandate"
                            )
                            active.publish({"type": "security_alert", "event": oe.model_dump()})
                        aud_sum_post = audit_collector.write_summary()
                        alerts_cnt = aud_sum_post.alerts_total
                        blocked_cnt = aud_sum_post.blocked_total
                except Exception:
                    pass

            await self.db.update_run(
                active.run_id,
                status=final_status,
                exit_code=exit_code,
                finished_at=None if final_status == "awaiting_input" else utc_now_iso(),
                session_id=captured_session,
                awaiting_input_prompt=awaiting_prompt,
                clear_awaiting_input_prompt=(final_status != "awaiting_input"),
                total_tokens=captured_tokens,
                total_cost_usd=captured_cost,
                security_alerts_count=alerts_cnt,
                blocked_actions_count=blocked_cnt,
            )
            await self._notify_global(active.run_id, final_status)
            active.publish(
                {
                    "type": "exit",
                    "status": final_status,
                    "exit_code": exit_code,
                    "session_id": captured_session,
                    "turn": active.turn,
                    "awaiting_input_prompt": awaiting_prompt,
                    "security_alerts_count": alerts_cnt,
                    "blocked_actions_count": blocked_cnt,
                }
            )
            active.publish(None)
            self._active.pop(active.run_id, None)

    async def _run_stream(
        self,
        active: ActiveRun,
        argv: list[str],
        cwd: Path,
        env: dict[str, str],
        redactor: SecretRedactor,
        log_path: Path,
        timeout_seconds: int,
        *,
        formatter: StreamOutputFormatter | None = None,
        pass_fds: tuple[int, ...] = (),
        trace_read_fd: int | None = None,
        trace_write_fd: int | None = None,
        audit_collector: OsAuditCollector | None = None,
        canary_paths: list[str] | None = None,
        canary_tokens: list[str] | None = None,
        on_kill_switch: Callable[[str, str], None] | None = None,
        apply_fsize_cap: bool = False,
    ) -> int:
        posix_kwargs: dict[str, Any] = {}
        if os.name != "nt":
            posix_kwargs["preexec_fn"] = _make_child_preexec(apply_fsize_cap)
            posix_kwargs["pass_fds"] = pass_fds
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(cwd),
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                **posix_kwargs,
            )
        except Exception:
            for fd in (trace_write_fd, trace_read_fd):
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            raise

        # Close parent's write end immediately so EOF fires when child exits
        if trace_write_fd is not None:
            try:
                os.close(trace_write_fd)
            except OSError:
                pass

        active.pid = proc.pid
        assert proc.stdout is not None

        # Start non-blocking thread reader for strace pipe FD
        trace_task: asyncio.Task[None] | None = None
        if trace_read_fd is not None and audit_collector is not None:
            loop = asyncio.get_running_loop()

            canary_path_set = set(canary_paths or [])

            def _drain_trace() -> None:
                try:
                    with os.fdopen(trace_read_fd, "r", encoding="utf-8", errors="replace") as tfh:
                        for raw_ln in tfh:
                            oe = audit_collector.ingest_strace_line(raw_ln)
                            if oe is not None and not oe.is_system_noise:
                                loop.call_soon_threadsafe(
                                    active.publish,
                                    {"type": "os_event", "event": oe.model_dump()},
                                )
                                if oe.severity in ("warning", "high"):
                                    loop.call_soon_threadsafe(
                                        active.publish,
                                        {"type": "security_alert", "event": oe.model_dump()},
                                    )
                                if (
                                    on_kill_switch is not None
                                    and canary_path_set
                                    and oe.category == "file_read"
                                    and oe.verdict == "allowed"
                                    and oe.target in canary_path_set
                                ):
                                    loop.call_soon_threadsafe(
                                        on_kill_switch,
                                        f"Honeypot Canary credential file read ({oe.target})",
                                        oe.target,
                                    )
                except OSError:
                    pass

            trace_task = asyncio.create_task(asyncio.to_thread(_drain_trace))
        elif trace_read_fd is not None:
            try:
                os.close(trace_read_fd)
            except OSError:
                pass

        persisted_session_id: str | None = formatter.session_id if formatter else None

        with log_path.open("a", encoding="utf-8") as log_fh, active.events_path.open(
            "a", encoding="utf-8"
        ) as ev_fh:
            active.emit_output(log_fh, f"[agent-hub] Process started (pid={proc.pid})\n")

            async def _maybe_persist_session() -> None:
                nonlocal persisted_session_id
                if formatter and formatter.session_id and formatter.session_id != persisted_session_id:
                    persisted_session_id = formatter.session_id
                    await self.db.update_run(active.run_id, session_id=persisted_session_id)
                    active.publish({"type": "meta", "session_id": persisted_session_id})

            async def _pump() -> None:
                c_tokens = canary_tokens or []
                while True:
                    chunk = await proc.stdout.read(4096)
                    if not chunk:
                        break
                    decoded = chunk.decode("utf-8", errors="replace")
                    if c_tokens and on_kill_switch is not None:
                        for tok in c_tokens:
                            if tok in decoded:
                                decoded = decoded.replace(tok, "[CANARY_REDACTED]")
                                on_kill_switch(
                                    "Honeypot Canary credential leaked into process output",
                                    "stdout",
                                )
                                active.emit_output(
                                    log_fh,
                                    "\n[agent-hub security] KILL-SWITCH TRIGGERED: Honeypot Canary credential accessed/leaked — process SIGKILLed.\n",
                                )
                                break
                    if formatter is not None:
                        rendered, evs = formatter.feed_rich(decoded)
                        if rendered:
                            active.emit_output(log_fh, redactor.redact(rendered), from_process=True)
                        for delta_txt in formatter.pop_live_deltas():
                            active.publish(
                                {
                                    "type": "assistant_delta",
                                    "data": redactor.redact(delta_txt),
                                    "turn": active.turn,
                                }
                            )
                        for ev in evs:
                            active.emit_event(
                                ev_fh,
                                ev["kind"],
                                ev["text"],
                                data=ev.get("data"),
                                redactor=redactor,
                            )
                        await _maybe_persist_session()
                    else:
                        redacted = redactor.redact(decoded)
                        active.emit_output(log_fh, redacted, from_process=True)
                if formatter is not None:
                    rem, evs = formatter.flush_rich()
                    if rem:
                        active.emit_output(log_fh, redactor.redact(rem), from_process=True)
                    for ev in evs:
                        active.emit_event(
                            ev_fh,
                            ev["kind"],
                            ev["text"],
                            data=ev.get("data"),
                            redactor=redactor,
                        )
                    await _maybe_persist_session()

            try:
                await asyncio.wait_for(_pump(), timeout=timeout_seconds)
                rc = await proc.wait()
                if trace_task is not None:
                    try:
                        await asyncio.wait_for(trace_task, timeout=2.0)
                    except TimeoutError:
                        trace_task.cancel()
                return rc
            except TimeoutError:
                await self._terminate_pg(proc.pid)
                if trace_task is not None:
                    trace_task.cancel()
                msg = f"\n[agent-hub error] Run timed out after {timeout_seconds}s and was terminated\n"
                active.emit_output(log_fh, msg)
                active.emit_event(
                    ev_fh,
                    "error",
                    f"Run timed out after {timeout_seconds}s and was terminated",
                    redactor=redactor,
                )
                return 124

    async def _run_pty(
        self,
        active: ActiveRun,
        argv: list[str],
        cwd: Path,
        env: dict[str, str],
        redactor: SecretRedactor,
        log_path: Path,
        timeout_seconds: int,
        *,
        pass_fds: tuple[int, ...] = (),
    ) -> int:
        if pty is None:
            raise RuntimeError(
                "Interactive PTY mode requires POSIX (Linux, macOS, or WSL2); use stream mode on native Windows."
            )
        master_fd, slave_fd = pty.openpty()
        # Set default terminal window size (28 rows x 110 cols)
        if fcntl is not None and termios is not None:
            try:
                fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 28, 110, 0, 0))
            except OSError:
                pass

        env_pty = dict(env)
        env_pty.setdefault("TERM", "xterm-256color")

        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=env_pty,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            start_new_session=True,
            pass_fds=pass_fds,
        )
        os.close(slave_fd)
        active.pid = proc.pid
        active.master_fd = master_fd

        loop = asyncio.get_running_loop()
        eof_event = asyncio.Event()
        log_fh = log_path.open("a", encoding="utf-8")

        def _on_readable() -> None:
            try:
                data = os.read(master_fd, 4096)
                if not data:
                    loop.remove_reader(master_fd)
                    eof_event.set()
                    return
                text = sanitize_pty_output(redactor.redact(data.decode("utf-8", errors="replace")))
                active.emit_output(log_fh, text, from_process=True)
            except OSError:
                loop.remove_reader(master_fd)
                eof_event.set()

        loop.add_reader(master_fd, _on_readable)
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout_seconds)
            # Give reader a brief window to drain remaining bytes
            try:
                await asyncio.wait_for(eof_event.wait(), timeout=0.4)
            except TimeoutError:
                pass
            return proc.returncode if proc.returncode is not None else 0
        except TimeoutError:
            await self._terminate_pg(proc.pid)
            active.emit_output(
                log_fh,
                f"\r\n[agent-hub error] PTY run timed out after {timeout_seconds}s and was terminated\r\n",
            )
            return 124
        finally:
            try:
                loop.remove_reader(master_fd)
            except Exception:
                pass
            active.master_fd = None
            try:
                os.close(master_fd)
            except OSError:
                pass
            log_fh.close()

    def write_pty_input(self, run_id: str, data: str) -> bool:
        active = self._active.get(run_id)
        if active is None or active.master_fd is None:
            return False
        try:
            os.write(active.master_fd, data.encode("utf-8"))
            return True
        except OSError:
            return False

    def resize_pty(self, run_id: str, rows: int, cols: int) -> bool:
        active = self._active.get(run_id)
        if active is None or active.master_fd is None or fcntl is None or termios is None:
            return False
        try:
            winsize = struct.pack("HHHH", max(5, rows), max(20, cols), 0, 0)
            fcntl.ioctl(active.master_fd, termios.TIOCSWINSZ, winsize)
            sigwinch = getattr(signal, "SIGWINCH", None)
            if active.pid and sigwinch is not None:
                _kill_process_tree(active.pid, sigwinch)
            return True
        except OSError:
            return False

    async def _terminate_pg(self, pid: int | None) -> None:
        if not pid:
            return
        _kill_process_tree(pid, signal.SIGTERM)
        await asyncio.sleep(1.0)
        _kill_process_tree(pid, getattr(signal, "SIGKILL", signal.SIGTERM))

    async def cancel_run(self, run_id: str, reason: str = "Cancelled by user") -> bool:
        active = self._active.get(run_id)
        if active is None:
            return False
        active.cancelled = True
        active.cancel_reason = reason
        await self._terminate_pg(active.pid)
        return True

    async def shutdown(self) -> None:
        for run_id in list(self._active.keys()):
            await self.cancel_run(
                run_id, reason="Agent Hub server stopped or restarted while run was active"
            )

    def list_artifacts(self, run: RunRecord) -> list[ArtifactItem]:
        adir = Path(run.artifact_dir)
        if not adir.is_dir():
            return []
        items: list[ArtifactItem] = []
        for p in sorted(adir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(adir).as_posix()
                ext = p.suffix.lower().lstrip(".") or "text"
                items.append(ArtifactItem(relpath=rel, size_bytes=p.stat().st_size, kind=ext))
        return items

    def read_artifact(self, run: RunRecord, relpath: str) -> tuple[Path, str]:
        adir = Path(run.artifact_dir).resolve()
        candidate = (adir / relpath).resolve()
        try:
            candidate.relative_to(adir)
        except ValueError as exc:
            raise ValueError("Artifact path escapes artifact directory") from exc
        if not candidate.is_file():
            raise FileNotFoundError(f"Artifact not found: {relpath}")
        return candidate, candidate.read_text(encoding="utf-8", errors="replace")

    def read_os_audit(
        self,
        run: RunRecord,
        *,
        category: str | None = None,
        severity: str | None = None,
        include_system: bool = False,
    ):
        return read_os_audit(
            Path(run.log_path).parent,
            category=category,
            severity=severity,
            include_system=include_system,
        )

    async def get_data_shared(self, run: RunRecord) -> dict[str, Any]:
        events = self.read_events(run)
        artifacts = self.list_artifacts(run)
        wt = Path(run.worktree_path) if run.worktree_path else None
        diff = get_worktree_diff(run.id, wt, run.worktree_branch)
        return build_data_shared_response(run, events=events, artifacts=artifacts, diff=diff)

    async def get_diff(self, run_id: str):
        run = await self.db.get_run(run_id)
        if run is None:
            raise FileNotFoundError(f"Run not found: {run_id}")
        wt = Path(run.worktree_path) if run.worktree_path else None
        return get_worktree_diff(run.id, wt, run.worktree_branch)

    async def apply_worktree(self, run_id: str) -> list[str]:
        run = await self.db.get_run(run_id)
        if run is None or not run.worktree_path:
            raise FileNotFoundError("Worktree not found for run")
        run_dir = Path(run.log_path).parent if run.log_path else (self.config.runs_dir / run.id)
        comp = load_mandate_compliance(run_dir)
        if comp is not None and not comp.compliant:
            bad = "; ".join(v.detail for v in comp.violations[:3])
            raise ValueError(f"Blocked by Immutable Mandate ({comp.mandate_id}): {bad}")
        return apply_worktree_changes(Path(run.target_path), Path(run.worktree_path))

    async def discard_worktree(self, run_id: str) -> None:
        run = await self.db.get_run(run_id)
        if run is None:
            raise FileNotFoundError(f"Run not found: {run_id}")
        wt = Path(run.worktree_path) if run.worktree_path else None
        discard_worktree(Path(run.target_path), wt, run.worktree_branch)
        await self.db.update_run(run_id, worktree_path="", worktree_branch="")
