from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from agent_hub.config import HubConfig
from agent_hub.models import BrainInfo, BrainsResponse, CliProbeResponse, RegisterCliToolRequest
from agent_hub.runner.adapters import detect_coding_clis
from agent_hub.runner.env_redactor import list_env_profiles, parse_dotenv

SHELL_META_RE = re.compile(r"[;&|`$<>\\\n\r]")
SLUG_RE = re.compile(r"[^a-z0-9_-]+")


@dataclass
class ResolvedBrain:
    id: str
    kind: str  # "coding-cli" | "model-api"
    provider: str  # "coding-cli" | "anthropic" | "openai" | "gemini" | "openrouter" | "openai-compat"
    name: str
    model: str | None = None
    base_url: str | None = None
    env_var: str | None = None
    api_host: str | None = None
    coding_cli_id: str | None = None
    api_key_required: bool = True


DEFAULT_MODEL_PROVIDERS: list[dict[str, Any]] = [
    {
        "id": "api:anthropic",
        "provider": "anthropic",
        "name": "Anthropic API",
        "base_url": "https://api.anthropic.com/v1/messages",
        "env_vars": ["ANTHROPIC_API_KEY"],
        "default_model": "claude-sonnet-4-5",
        "models": ["claude-sonnet-4-5", "claude-opus-4-5", "claude-3-7-sonnet-latest"],
        "api_key_required": True,
    },
    {
        "id": "api:openai",
        "provider": "openai",
        "name": "OpenAI API",
        "base_url": "https://api.openai.com/v1/chat/completions",
        "env_vars": ["OPENAI_API_KEY"],
        "default_model": "gpt-4.1",
        "models": ["gpt-4.1", "gpt-4.1-mini", "o4-mini"],
        "api_key_required": True,
    },
    {
        "id": "api:gemini",
        "provider": "gemini",
        "name": "Google Gemini API",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "env_vars": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "default_model": "gemini-2.5-pro",
        "models": ["gemini-2.5-pro", "gemini-2.5-flash"],
        "api_key_required": True,
    },
    {
        "id": "api:openrouter",
        "provider": "openrouter",
        "name": "OpenRouter API",
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "env_vars": ["OPENROUTER_API_KEY"],
        "default_model": "anthropic/claude-sonnet-4-5",
        "models": [
            "anthropic/claude-sonnet-4-5",
            "openai/gpt-4.1",
            "google/gemini-2.5-pro",
        ],
        "api_key_required": True,
    },
]


def _host_from_url(url: str | None) -> str | None:
    if not url:
        return None
    try:
        parsed = urlparse(url)
        return parsed.hostname
    except Exception:
        return None


def _tcp_reachable(host: str, port: int, timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_ollama_models(base_host: str = "127.0.0.1", port: int = 11434) -> tuple[bool, list[str]]:
    if not _tcp_reachable(base_host, port, timeout=0.15):
        return False, []
    try:
        with urllib.request.urlopen(f"http://{base_host}:{port}/api/tags", timeout=0.4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            models = [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
            return True, models[:12]
    except Exception:
        return True, []


def _load_custom_providers(config: HubConfig) -> list[dict[str, Any]]:
    path = config.providers_config_path
    if not path.is_file():
        return []
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []
    if not isinstance(raw, dict):
        return []
    items = raw.get("providers")
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("id") or not item.get("base_url"):
            continue
        pid = str(item["id"]).strip()
        if not pid.startswith("api:"):
            pid = f"api:{pid}"
        env_var = item.get("env_var")
        out.append(
            {
                "id": pid,
                "provider": str(item.get("provider") or "openai-compat"),
                "name": str(item.get("name") or pid),
                "base_url": str(item["base_url"]).strip(),
                "env_vars": [str(env_var)] if env_var else [],
                "default_model": str(item.get("default_model") or item.get("model") or "default"),
                "models": [str(m) for m in (item.get("models") or []) if m],
                "api_key_required": bool(item.get("api_key_required", bool(env_var))),
            }
        )
    return out


def _load_profile_vars(config: HubConfig, profile_name: str | None) -> dict[str, str]:
    if not profile_name:
        return {}
    p = config.env_profiles_dir / f"{profile_name}.env"
    return parse_dotenv(p) if p.is_file() else {}


def _collect_profile_key_map(config: HubConfig, selected_profile: str | None = None) -> dict[str, str]:
    """Return map of ENV_KEY -> profile_name (keys only, never values)."""
    key_to_profile: dict[str, str] = {}
    if selected_profile:
        prof = _load_profile_vars(config, selected_profile)
        for k in prof:
            key_to_profile[k] = selected_profile
    for summary in list_env_profiles(config):
        for k in summary.keys:
            key_to_profile.setdefault(k, summary.name)
    return key_to_profile


def detect_brains(
    config: HubConfig,
    *,
    env: dict[str, str] | None = None,
    env_profile: str | None = None,
) -> BrainsResponse:
    """Detect all available brains (Coding CLIs + Cloud & Local Model APIs)."""
    check_env = dict(os.environ) if env is None else dict(env)
    if env_profile:
        check_env.update(_load_profile_vars(config, env_profile))
    profile_keys = _collect_profile_key_map(config, env_profile)

    brains: list[BrainInfo] = []

    # 1. Direct Cloud & Custom Model APIs
    provider_defs = list(DEFAULT_MODEL_PROVIDERS) + _load_custom_providers(config)

    # Check OPENAI_BASE_URL override (common for vLLM / LiteLLM / enterprise proxies)
    custom_oai_base = check_env.get("OPENAI_BASE_URL") or check_env.get("AGENT_HUB_LLM_BASE_URL")
    if custom_oai_base and not any(p["id"] == "api:custom-openai" for p in provider_defs):
        chat_url = custom_oai_base.rstrip("/")
        if not chat_url.endswith("/chat/completions"):
            chat_url = f"{chat_url}/chat/completions"
        provider_defs.append(
            {
                "id": "api:custom-openai",
                "provider": "openai-compat",
                "name": f"Custom OpenAI-Compatible ({_host_from_url(chat_url) or 'endpoint'})",
                "base_url": chat_url,
                "env_vars": ["OPENAI_API_KEY", "AGENT_HUB_LLM_API_KEY"],
                "default_model": check_env.get("AGENT_HUB_LLM_MODEL") or "default",
                "models": [check_env["AGENT_HUB_LLM_MODEL"]] if check_env.get("AGENT_HUB_LLM_MODEL") else [],
                "api_key_required": False,
            }
        )

    for pdef in provider_defs:
        env_vars: list[str] = list(pdef.get("env_vars") or [])
        primary_env = env_vars[0] if env_vars else None
        found_in_env = next((k for k in env_vars if check_env.get(k)), None)
        found_in_profile = next((k for k in env_vars if k in profile_keys), None)
        api_key_req = bool(pdef.get("api_key_required", True))
        base_url = str(pdef["base_url"])
        parsed_base = urlparse(base_url)
        host = _host_from_url(base_url)
        api_host_spec = (
            f"{host}:{parsed_base.port}"
            if (host and parsed_base.port and parsed_base.port not in (80, 443))
            else host
        )

        if found_in_env:
            avail = True
            reason = f"Ready ({found_in_env} configured)"
            active_env = found_in_env
        elif not api_key_req:
            # Verify local endpoint is actually reachable if loopback
            if host in ("127.0.0.1", "localhost"):
                parsed = urlparse(base_url)
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
                avail = _tcp_reachable(host, port)
                reason = "Ready (local endpoint reachable)" if avail else f"Offline ({host}:{port} not reachable)"
            else:
                avail = True
                reason = "Ready (custom endpoint)"
            active_env = primary_env
        elif found_in_profile:
            avail = True
            prof_name = profile_keys[found_in_profile]
            reason = f"Ready via env profile '{prof_name}' ({found_in_profile})"
            active_env = found_in_profile
        else:
            avail = False
            reason = f"Set {primary_env} in shell or an Env Profile" if primary_env else "Not configured"
            active_env = primary_env

        brains.append(
            BrainInfo(
                id=str(pdef["id"]),
                kind="model-api",
                provider=str(pdef["provider"]),
                name=str(pdef["name"]),
                available=avail,
                reason=reason,
                default_model=pdef.get("default_model"),
                models=list(pdef.get("models") or []),
                base_url=base_url,
                env_var=active_env,
                api_host=api_host_spec,
            )
        )

    # 2. Local OpenAI-compatible servers (only shown as available when reachable)
    ollama_url = check_env.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    ol_parsed = urlparse(ollama_url if "://" in ollama_url else f"http://{ollama_url}")
    ol_host = ol_parsed.hostname or "127.0.0.1"
    ol_port = ol_parsed.port or 11434
    ol_ok, ol_models = _probe_ollama_models(ol_host, ol_port)
    brains.append(
        BrainInfo(
            id="api:ollama",
            kind="model-api",
            provider="openai-compat",
            name="Ollama (Local OpenAI-Compatible)",
            available=ol_ok,
            reason=f"Reachable on {ol_host}:{ol_port} ({len(ol_models)} model(s))" if ol_ok else f"Not running on {ol_host}:{ol_port}",
            default_model=ol_models[0] if ol_models else "qwen2.5-coder:latest",
            models=ol_models or ["qwen2.5-coder:latest", "llama3.1:latest"],
            base_url=f"http://{ol_host}:{ol_port}/v1/chat/completions",
            env_var=None,
            api_host=f"{ol_host}:{ol_port}",
        )
    )

    # 3. Installed Coding Agent CLIs
    for cli in detect_coding_clis(config):
        brains.append(
            BrainInfo(
                id=f"cli:{cli.id}",
                kind="coding-cli",
                provider="coding-cli",
                name=f"{cli.name} (Coding CLI)",
                available=cli.available,
                reason=f"Installed ({cli.version or cli.executable})" if cli.available else "CLI binary not found on PATH",
                default_model=None,
                executable=cli.executable,
            )
        )

    # Recommend best available: prefer ready direct model APIs first (work seamlessly in Safe Sandbox without OS keyring),
    # then ready coding CLIs
    rec = next((b.id for b in brains if b.available and b.kind == "model-api"), None)
    if rec is None:
        rec = next((b.id for b in brains if b.available and b.kind == "coding-cli"), None)

    return BrainsResponse(brains=brains, recommended_brain_id=rec)


def resolve_brain(
    config: HubConfig,
    *,
    brain_id: str | None,
    env: dict[str, str],
    env_profile: str | None = None,
    model_override: str | None = None,
) -> ResolvedBrain:
    """Resolve `auto` or a specific brain ID into a concrete execution target."""
    resp = detect_brains(config, env=env, env_profile=env_profile)
    by_id = {b.id: b for b in resp.brains}

    chosen: BrainInfo | None = None
    req_id = (brain_id or "auto").strip()
    if req_id in ("", "auto"):
        if resp.recommended_brain_id and resp.recommended_brain_id in by_id:
            chosen = by_id[resp.recommended_brain_id]
        else:
            raise ValueError(
                "No available model brain detected. Configure an API key (ANTHROPIC_API_KEY, OPENAI_API_KEY, "
                "GEMINI_API_KEY, OPENROUTER_API_KEY) in an Env Profile, start a local OpenAI-compatible server, "
                "or install a coding CLI (agy, claude, gemini)."
            )
    else:
        chosen = by_id.get(req_id)
        if chosen is None and not req_id.startswith(("cli:", "api:")):
            chosen = by_id.get(f"cli:{req_id}") or by_id.get(f"api:{req_id}")
        if chosen is None:
            raise ValueError(f"Unknown model brain: {req_id}")

    if chosen.kind == "coding-cli":
        cli_id = chosen.id.split(":", 1)[1]
        if not chosen.available:
            raise ValueError(f"Selected coding CLI brain '{chosen.name}' is not installed on PATH.")
        return ResolvedBrain(
            id=chosen.id,
            kind="coding-cli",
            provider="coding-cli",
            name=chosen.name,
            model=model_override or chosen.default_model,
            coding_cli_id=cli_id,
            api_key_required=False,
        )

    # Direct model-api brain
    key_req = chosen.id not in ("api:ollama", "api:custom-openai")
    if chosen.env_var and not env.get(chosen.env_var):
        # Also auto-check alternative env vars (e.g. GOOGLE_API_KEY for gemini)
        alt_env = None
        if chosen.id == "api:gemini" and env.get("GOOGLE_API_KEY"):
            alt_env = "GOOGLE_API_KEY"
        if alt_env:
            env_var = alt_env
        elif key_req:
            # Check if the key lives in an env profile so we can give a clear actionable error
            prof_map = _collect_profile_key_map(config, env_profile)
            if chosen.env_var in prof_map:
                raise ValueError(
                    f"Brain '{chosen.name}' requires {chosen.env_var}, which is stored in Env Profile "
                    f"'{prof_map[chosen.env_var]}'. Select that Env Profile in Run Modal to grant access."
                )
            raise ValueError(
                f"Brain '{chosen.name}' requires {chosen.env_var} in the environment or selected Env Profile."
            )
        else:
            env_var = chosen.env_var
    else:
        env_var = chosen.env_var

    return ResolvedBrain(
        id=chosen.id,
        kind="model-api",
        provider=chosen.provider,
        name=chosen.name,
        model=model_override or chosen.default_model or "default",
        base_url=chosen.base_url,
        env_var=env_var,
        api_host=chosen.api_host,
        api_key_required=key_req,
    )


def validate_cli_binary(binary: str) -> Path:
    """Resolve and validate a local CLI binary name or path safely (no shell metacharacters)."""
    raw = binary.strip()
    if not raw or SHELL_META_RE.search(raw):
        raise ValueError(f"Invalid CLI binary name/path: {binary!r}")
    p = Path(raw).expanduser()
    if "/" in raw or p.is_absolute():
        resolved = p.resolve()
        if not resolved.is_file() or not os.access(resolved, os.X_OK):
            raise ValueError(f"CLI executable not found or not executable: {resolved}")
        return resolved
    found = shutil.which(raw)
    if not found:
        raise ValueError(f"CLI binary '{raw}' was not found on PATH")
    return Path(found).resolve()


def probe_cli_binary(binary: str, base_args: list[str] | None = None) -> CliProbeResponse:
    """Safely probe a local CLI binary's resolved path, version, and `--help` output."""
    try:
        exe = validate_cli_binary(binary)
    except ValueError as exc:
        return CliProbeResponse(binary=binary, available=False, error=str(exc))

    extra = [a for a in (base_args or []) if a and not SHELL_META_RE.search(a)]
    version: str | None = None
    help_text = ""

    # 1. Try --version (short timeout, never interactive)
    try:
        res_v = subprocess.run(
            [str(exe), *extra, "--version"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=2.5,
            check=False,
        )
        out_v = (res_v.stdout or res_v.stderr or "").strip()
        if out_v and res_v.returncode == 0:
            version = out_v.splitlines()[0][:140]
    except Exception:
        pass

    # 2. Try --help
    for flag in ("--help", "-h"):
        try:
            res_h = subprocess.run(
                [str(exe), *extra, flag],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=3.0,
                check=False,
            )
            combined = ((res_h.stdout or "") + "\n" + (res_h.stderr or "")).strip()
            if combined:
                help_text = combined[:3500]
                break
        except Exception:
            continue

    return CliProbeResponse(
        binary=binary,
        resolved_path=str(exe),
        available=True,
        version=version,
        help_text=help_text,
    )


def register_cli_tool(config: HubConfig, req: RegisterCliToolRequest) -> tuple[str, Path]:
    """Register any local CLI binary as a reusable Agent Hub CLI Engine in `~/.config/agent-hub/engines/`."""
    exe = validate_cli_binary(req.binary)
    clean_args = [a.strip() for a in req.base_args if a.strip()]
    for a in clean_args:
        if SHELL_META_RE.search(a):
            raise ValueError(f"Unsafe argument character in base_args: {a!r}")

    raw_slug = (req.id or req.name).strip().lower()
    slug = SLUG_RE.sub("-", raw_slug).strip("-") or "custom-cli"

    desc = req.description.strip()
    if not desc:
        desc = f"Registered local CLI tool ({exe.name}). Run directly or as a goal-driven agent."

    command = [str(exe), *clean_args, "{{inputs.args}}"]
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "engines": [
            {
                "id": slug,
                "name": req.name.strip(),
                "description": desc,
                "cwd": "{{target_repo}}",
                "command": command,
                "execution": {
                    "mode": "stream",
                    "default_isolation": req.default_isolation,
                    "mutates_target": bool(req.mutates_target),
                },
                "inputs": {
                    "target_repo": {
                        "type": "repo",
                        "label": "Target Repository",
                        "required": True,
                    },
                    "args": {
                        "type": "string",
                        "label": "Extra CLI Arguments (optional)",
                        "required": False,
                        "default": "",
                    },
                },
                "tags": ["registered-cli"],
            }
        ],
    }
    if req.default_agent_goal.strip():
        manifest["engines"][0]["tags"].append("agent-ready")

    engines_dir = config.user_engines_dir
    engines_dir.mkdir(parents=True, exist_ok=True)
    out_path = engines_dir / f"{slug}.yaml"
    out_path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return f"engine_{slug}", out_path


# ---------------------------------------------------------------------------
# ARTEX-Style Self-Healing ModelPool (Automatic 429 / Quota / Timeout Failover)
# ---------------------------------------------------------------------------


@dataclass
class _PoolEntry:
    brain: ResolvedBrain
    cooldown_until: float = 0.0
    cooldown_reason: str = ""
    fail_count: int = 0
    success_count: int = 0


class ModelPool:
    """Ordered pool of model brains with automatic exponential cooldown & failover on
    HTTP 429 rate-limits, auth expirations, 5xx errors, or timeouts."""

    def __init__(self, brains: list[ResolvedBrain]) -> None:
        self._entries: list[_PoolEntry] = [_PoolEntry(brain=b) for b in brains]
        self._by_id: dict[str, _PoolEntry] = {e.brain.id: e for e in self._entries}

    @property
    def brains(self) -> list[ResolvedBrain]:
        return [e.brain for e in self._entries]

    def is_healthy(self, brain_id: str) -> bool:
        entry = self._by_id.get(brain_id)
        if entry is None:
            return False
        return entry.cooldown_until <= time.monotonic()

    def next_healthy(self, *, prefer_kind: str | None = None) -> ResolvedBrain | None:
        if not self._entries:
            return None
        now = time.monotonic()
        ordered = list(self._entries)
        if prefer_kind:
            ordered.sort(key=lambda e: 0 if e.brain.kind == prefer_kind else 1)
        for entry in ordered:
            if entry.cooldown_until <= now:
                return entry.brain
        # All brains on cooldown: return the one whose cooldown expires soonest
        soonest = min(ordered, key=lambda e: e.cooldown_until)
        return soonest.brain

    def mark_healthy(self, brain_id: str) -> None:
        entry = self._by_id.get(brain_id)
        if entry is not None:
            entry.cooldown_until = 0.0
            entry.cooldown_reason = ""
            entry.fail_count = 0
            entry.success_count += 1

    def reorder_by_scores(self, score_by_brain_id: dict[str, float]) -> list[str]:
        """Reorder pool entries descending by empirical bandit score while preserving unscored order."""
        indexed = list(enumerate(self._entries))
        indexed.sort(
            key=lambda item: (
                0 if item[1].brain.id in score_by_brain_id else 1,
                -float(score_by_brain_id.get(item[1].brain.id, 0.0)),
                item[0],
            )
        )
        self._entries = [item[1] for item in indexed]
        return [e.brain.id for e in self._entries]

    def mark_failed(
        self,
        brain_id: str,
        reason: str,
        *,
        rate_limited: bool = False,
    ) -> tuple[ResolvedBrain | None, str]:
        entry = self._by_id.get(brain_id)
        if entry is not None:
            entry.fail_count += 1
            base_cd = 60.0 if rate_limited else 30.0
            cd = min(900.0, base_cd * (2 ** min(entry.fail_count - 1, 4)))
            entry.cooldown_until = time.monotonic() + cd
            entry.cooldown_reason = reason[:200]
        nxt = self.next_healthy()
        if nxt is not None and nxt.id != brain_id:
            return nxt, f"Brain '{brain_id}' placed on cooldown ({reason[:120]}); failing over to '{nxt.id}'."
        return nxt, f"Brain '{brain_id}' failed ({reason[:120]}); no healthy fallback brain available."

    def status_snapshot(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        out: list[dict[str, Any]] = []
        for e in self._entries:
            rem = max(0, int(round(e.cooldown_until - now)))
            out.append(
                {
                    "id": e.brain.id,
                    "name": e.brain.name,
                    "kind": e.brain.kind,
                    "provider": e.brain.provider,
                    "model": e.brain.model,
                    "status": "cooldown" if rem > 0 else "healthy",
                    "cooldown_remaining_s": rem,
                    "cooldown_reason": e.cooldown_reason if rem > 0 else "",
                    "success_count": e.success_count,
                    "fail_count": e.fail_count,
                }
            )
        return out


def resolve_brain_pool(
    config: HubConfig,
    *,
    brain_ids: list[str] | None,
    env: dict[str, str],
    env_profile: str | None = None,
    model_override: str | None = None,
) -> ModelPool:
    """Resolve an ordered ModelPool (preferring Direct Model APIs first, then Coding CLIs)."""
    resp = detect_brains(config, env=env, env_profile=env_profile)
    candidates = [b.strip() for b in (brain_ids or []) if b and b.strip() and b.strip() != "auto"]
    if not candidates:
        # Auto-populate: ready direct model APIs first (strict JSON + fast 429 failover), then ready coding CLIs
        api_ready = [b.id for b in resp.brains if b.available and b.kind == "model-api"]
        cli_ready = [b.id for b in resp.brains if b.available and b.kind == "coding-cli"]
        candidates = api_ready + cli_ready

    resolved: list[ResolvedBrain] = []
    seen: set[str] = set()
    for cid in candidates:
        if cid in seen:
            continue
        try:
            rb = resolve_brain(
                config,
                brain_id=cid,
                env=env,
                env_profile=env_profile,
                model_override=model_override if len(resolved) == 0 else None,
            )
            seen.add(rb.id)
            resolved.append(rb)
        except ValueError:
            continue

    return ModelPool(resolved)
