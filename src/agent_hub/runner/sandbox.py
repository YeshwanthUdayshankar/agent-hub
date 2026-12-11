from __future__ import annotations

import os
import platform
import secrets
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_hub.models import NetworkPolicy, SecurityCapabilities, SecurityProfile
from agent_hub.runner.canary_trap import supports_fifo_inotify
from agent_hub.runner.microvm import build_microvm_argv, detect_microvm_capabilities
from agent_hub.runner.proxy import DEFAULT_LLM_ALLOWLIST, ZERO_KEY_PROVIDERS
from agent_hub.runner.seccomp import create_seccomp_fd

SANDBOX_ENV_ALLOWLIST: set[str] = {
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "COLORTERM",
    "TZ",
    "USER",
    "LOGNAME",
    "SHELL",
    "PYTHONUNBUFFERED",
    "PYTHONIOENCODING",
    "NODE_OPTIONS",
    "AGENT_HUB_RUN_ID",
    "AGENT_HUB_SESSION_ID",
    "AGENT_HUB_ARTIFACT_DIR",
    "LANGFUSE_BASE_URL",
}

# Minimal per-CLI auth/session directories needed when OAuth CLI auth passthrough is enabled.
# NEVER includes ~/.ssh, ~/.aws, ~/.gnupg, ~/.kube, or sibling repos.
CLI_AUTH_PATHS: dict[str, list[tuple[str, str]]] = {
    "agy": [(".gemini", "rw"), (".config/antigravity", "rw")],
    "gemini": [(".gemini", "rw")],
    "claude": [(".claude", "rw"), (".claude.json", "rw")],
    "codex": [(".codex", "rw")],
    "opencode": [(".config/opencode", "rw"), (".local/share/opencode", "rw")],
}

# Default scoped D-Bus secret-service exception applied to ANY LLM call inside safe_sandbox
# when `cli_auth_passthrough=True` (coding CLIs, cli-agent loops, or LLM-backed runners).
# NEVER mounts the unfiltered host session bus (which would expose org.freedesktop.systemd1);
# instead spawns a per-run filtered `xdg-dbus-proxy --filter --talk=<service>` socket.
DEFAULT_LLM_DBUS_SERVICES: list[str] = ["org.freedesktop.secrets"]
LLM_ADAPTERS: frozenset[str] = frozenset({"coding-cli", "cli-agent"})

# Optional per-CLI overrides (defaults to DEFAULT_LLM_DBUS_SERVICES for any LLM call).
CLI_AUTH_DBUS_SERVICES: dict[str, list[str]] = {
    "agy": ["org.freedesktop.secrets"],
    "claude": ["org.freedesktop.secrets"],
    "gemini": ["org.freedesktop.secrets"],
    "codex": ["org.freedesktop.secrets"],
    "opencode": ["org.freedesktop.secrets"],
}


def llm_dbus_services_for_run(
    *,
    security_profile: SecurityProfile,
    cli_auth_passthrough: bool,
    adapter: str,
    runner_cli: str | None = None,
    brain_id: str | None = None,
) -> list[str]:
    """Return the scoped D-Bus services (filtered via xdg-dbus-proxy) to allow for any
    LLM-backed run inside safe_sandbox, or [] for non-LLM / airgapped / opt-out runs."""
    if security_profile != "safe_sandbox" or not cli_auth_passthrough:
        return []
    cid = (runner_cli or "").strip().lower()
    is_llm_call = (
        adapter in LLM_ADAPTERS
        or bool((brain_id or "").strip())
        or cid in CLI_AUTH_PATHS
        or cid in CLI_AUTH_DBUS_SERVICES
    )
    if not is_llm_call:
        return []
    if cid in CLI_AUTH_DBUS_SERVICES:
        return list(CLI_AUTH_DBUS_SERVICES[cid])
    return list(DEFAULT_LLM_DBUS_SERVICES)


def resolve_host_dbus_address(env: dict[str, str] | None = None) -> str | None:
    """Return the user's session D-Bus address on Linux if available, else None."""
    if platform.system().lower() != "linux":
        return None
    addr = ((env or {}).get("DBUS_SESSION_BUS_ADDRESS") or os.environ.get("DBUS_SESSION_BUS_ADDRESS") or "").strip()
    if addr:
        return addr
    try:
        uid = os.getuid()
    except AttributeError:
        return None
    default_bus = Path(f"/run/user/{uid}/bus")
    if default_bus.exists():
        return f"unix:path={default_bus}"
    return None


def can_proxy_cli_keyring_auth(cli_id: str | None = None, env: dict[str, str] | None = None) -> bool:
    """Return True if an LLM call can use a filtered xdg-dbus-proxy socket for
    org.freedesktop.secrets authentication inside safe_sandbox."""
    if not shutil.which("xdg-dbus-proxy"):
        return False
    return resolve_host_dbus_address(env) is not None


def start_scoped_dbus_proxy(
    run_dir: Path,
    *,
    services: list[str],
    host_dbus_address: str | None = None,
) -> tuple[subprocess.Popen[bytes], Path] | None:
    """Start a per-run filtered xdg-dbus-proxy allowing ONLY the listed D-Bus services."""
    proxy_bin = shutil.which("xdg-dbus-proxy")
    if not proxy_bin or not services:
        return None
    addr = (host_dbus_address or resolve_host_dbus_address() or "").strip()
    if not addr:
        return None
    sock_dir = (run_dir / "proxy").resolve()
    sock_dir.mkdir(parents=True, exist_ok=True)
    sock_path = sock_dir / "dbus-auth.sock"
    try:
        sock_path.unlink(missing_ok=True)
    except OSError:
        pass
    cmd = [proxy_bin, addr, str(sock_path), "--filter"]
    for svc in services:
        if svc.strip():
            cmd.append(f"--talk={svc.strip()}")
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return None
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if sock_path.exists():
            return proc, sock_path
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    try:
        proc.terminate()
        proc.wait(timeout=2.0)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        sock_path.unlink(missing_ok=True)
    except OSError:
        pass
    return None


def stop_scoped_dbus_proxy(proc: subprocess.Popen[bytes] | None, sock_path: Path | None) -> None:
    """Cleanly terminate a per-run xdg-dbus-proxy process and remove its socket file."""
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
        except Exception:
            pass
    if sock_path is not None:
        try:
            sock_path.unlink(missing_ok=True)
        except OSError:
            pass

_CACHED_CAPS: SecurityCapabilities | None = None


def _probe_bwrap() -> bool:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return False
    try:
        res = subprocess.run(
            [bwrap, "--ro-bind", "/", "/", "--unshare-pid", "--unshare-net", "--", "/bin/true"],
            capture_output=True,
            timeout=3.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def _probe_strace() -> bool:
    strace = shutil.which("strace")
    if not strace:
        return False
    try:
        res = subprocess.run(
            [strace, "-qq", "-e", "trace=execve", "--", "/bin/true"],
            capture_output=True,
            timeout=3.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def _probe_seatbelt() -> bool:
    if platform.system().lower() != "darwin":
        return False
    sb = shutil.which("sandbox-exec")
    if not sb:
        return False
    try:
        res = subprocess.run(
            [sb, "-p", "(version 1)(allow default)", "/usr/bin/true"],
            capture_output=True,
            timeout=3.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def _sbpl_quote(value: str) -> str:
    """Escape a string literal safely for Apple Seatbelt (SBPL)."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_seatbelt_profile(
    *,
    cwd: Path,
    target_path: Path,
    worktree_path: Path | None,
    artifact_dir: Path,
    ephemeral_home: Path | None,
    real_home: Path,
    extra_ro_dirs: list[Path],
    extra_rw_dirs: list[Path] | None,
    cli_auth_dirs: list[tuple[Path, str]],
    network_policy: NetworkPolicy,
    tcp_proxy_port: int | None,
    readonly_workspace: bool = False,
) -> str:
    """Generate a macOS Seatbelt (SBPL) sandbox profile enforcing filesystem and network isolation.

    In Apple SBPL, the last matching rule takes precedence. We allow base OS reads so native
    macOS binaries (Python, Node, Git, Coding CLIs) run cleanly, then:
      1. Deny ALL file writes globally and selectively re-allow only approved RW paths.
      2. Deny reading sensitive host credential stores (~/.ssh, ~/.aws, Keychains, browsers, etc.).
      3. Enforce kernel network policy: full `(deny network*)` for airgapped, or loopback-only
         egress to Agent Hub's domain-allowlist TCP proxy for safe_sandbox.
    """
    lines: list[str] = [
        "(version 1)",
        ";; Agent Hub macOS Seatbelt Profile (auto-generated)",
        "(allow default)",
        "",
        ";; 1. Deny all writes globally, then re-allow strictly scoped RW paths",
        "(deny file-write*)",
    ]

    rw_subpaths: list[str] = [
        "/private/tmp",
        "/tmp",
        "/private/var/tmp",
        "/private/var/folders",
    ]
    rw_candidates = (
        (artifact_dir, ephemeral_home, *(extra_rw_dirs or []))
        if readonly_workspace
        else (cwd, artifact_dir, worktree_path, ephemeral_home, *(extra_rw_dirs or []))
    )
    for p in rw_candidates:
        if p is not None:
            resolved = str(p.resolve())
            if resolved not in rw_subpaths:
                rw_subpaths.append(resolved)
    for auth_p, mode in cli_auth_dirs:
        if mode == "rw":
            resolved = str(auth_p.resolve())
            if resolved not in rw_subpaths:
                rw_subpaths.append(resolved)

    lines.append("(allow file-write*")
    lines.append('  (literal "/dev/null")')
    lines.append('  (literal "/dev/tty")')
    lines.append('  (literal "/dev/dtracehelper")')
    lines.append('  (regex #"^/dev/fd/")')
    for sp in rw_subpaths:
        lines.append(f"  (subpath {_sbpl_quote(sp)})")
    lines.append(")")
    lines.append("")

    # 2. Deny reading sensitive host credential / personal stores inside real HOME
    sensitive_rel_paths = [
        ".ssh",
        ".aws",
        ".gnupg",
        ".kube",
        ".docker",
        ".netrc",
        ".npmrc",
        ".pypirc",
        ".config/gh",
        ".config/gcloud",
        ".azure",
        "Library/Keychains",
        "Library/Cookies",
        "Library/Application Support/Google/Chrome",
        "Library/Application Support/Firefox",
        "Library/Application Support/BraveSoftware",
        "Library/Safari",
    ]
    lines.append(";; 2. Block host credential stores & browser profiles")
    lines.append("(deny file-read*")
    for rel in sensitive_rel_paths:
        lines.append(f"  (subpath {_sbpl_quote(str((real_home / rel).resolve(strict=False)))})")
    lines.append(")")
    lines.append("")

    # Re-allow explicitly approved RO/RW paths (in case target/worktree/auth lives under HOME)
    explicit_read_paths: list[str] = []
    for p in (cwd, target_path, worktree_path, artifact_dir, ephemeral_home, *extra_ro_dirs, *(extra_rw_dirs or [])):
        if p is not None:
            rp = str(p.resolve())
            if rp not in explicit_read_paths:
                explicit_read_paths.append(rp)
    for auth_p, _mode in cli_auth_dirs:
        rp = str(auth_p.resolve())
        if rp not in explicit_read_paths:
            explicit_read_paths.append(rp)
    if explicit_read_paths:
        lines.append(";; Re-allow explicitly scoped workspace, skill, and CLI auth reads")
        lines.append("(allow file-read*")
        for rp in explicit_read_paths:
            lines.append(f"  (subpath {_sbpl_quote(rp)})")
        lines.append(")")
        lines.append("")

    # 3. Kernel-enforced network policy
    if network_policy == "none":
        lines.append(";; 3. Air-gapped: deny all kernel network access")
        lines.append("(deny network*)")
    elif network_policy == "allowlist" and tcp_proxy_port is not None:
        lines.append(";; 3. Safe Sandbox: block direct outbound sockets; force Agent Hub allowlist proxy")
        lines.append("(deny network-outbound)")
        lines.append(f'(allow network-outbound (remote ip "localhost:{tcp_proxy_port}"))')
        lines.append("(allow network-outbound (remote unix-socket))")
    else:
        lines.append(";; 3. Monitored network policy (proxy configured via env)")

    return "\n".join(lines) + "\n"


def build_container_sandbox_argv(
    *,
    runtime: str,
    image: str,
    argv: list[str],
    cwd: Path,
    worktree_path: Path | None,
    artifact_dir: Path,
    extra_ro_dirs: list[Path],
    extra_rw_dirs: list[Path] | None,
    child_env: dict[str, str],
    network_policy: NetworkPolicy,
    tcp_proxy_port: int | None,
    readonly_workspace: bool = False,
) -> tuple[list[str], list[SandboxMount], list[str]]:
    """Construct a hardened Docker/Podman invocation for cross-platform container sandboxing."""
    cmd: list[str] = [
        runtime,
        "run",
        "--rm",
        "--init",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev",
        "--tmpfs",
        "/home/sandbox:rw,nosuid,nodev",
    ]
    mounts: list[SandboxMount] = []
    notes: list[str] = []
    mounted: set[str] = set()

    def _bind(p: Path, mode: str, role: str) -> None:
        rp = str(p.resolve())
        if rp in mounted or not p.exists():
            return
        mounted.add(rp)
        cmd.extend(["-v", f"{rp}:{rp}:{mode}"])
        mounts.append(SandboxMount(path=rp, mode=mode, role=role))

    ws_mode = "ro" if readonly_workspace else "rw"
    _bind(cwd, ws_mode, "worktree" if (worktree_path and cwd == worktree_path) else "target")
    if worktree_path is not None and worktree_path.resolve() != cwd.resolve():
        _bind(worktree_path, ws_mode, "worktree")
    _bind(artifact_dir, "rw", "artifact")
    for ro_d in extra_ro_dirs:
        _bind(ro_d, "ro", "skill")
    for rw_d in extra_rw_dirs or []:
        _bind(rw_d, "rw", "agent_state")

    if network_policy == "none":
        cmd.append("--network=none")
        notes.append(f"Container ({runtime}) hard network isolation (--network=none) active.")
    elif network_policy in ("allowlist", "monitored") and tcp_proxy_port is not None:
        cmd.extend(["--add-host=host.docker.internal:host-gateway"])
        proxy_url = f"http://host.docker.internal:{tcp_proxy_port}"
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
            cmd.extend(["-e", f"{k}={proxy_url}"])
        cmd.extend(["-e", "NO_PROXY=127.0.0.1,localhost,host.docker.internal"])
        notes.append(
            f"Container ({runtime}) sandbox active with host allowlist proxy ({proxy_url})."
        )

    for k, v in sorted(child_env.items()):
        if k in ("HOME", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
            continue
        cmd.extend(["-e", f"{k}={v}"])
    cmd.extend(["-e", "HOME=/home/sandbox"])
    cmd.extend(["-w", str(cwd.resolve()), image, *argv])
    return cmd, mounts, notes


def detect_security_capabilities(*, force_refresh: bool = False) -> SecurityCapabilities:
    global _CACHED_CAPS
    if _CACHED_CAPS is not None and not force_refresh:
        return _CACHED_CAPS
    plat = platform.system().lower()
    bwrap_bin = shutil.which("bwrap")
    strace_bin = shutil.which("strace")
    docker_bin = shutil.which("docker")
    podman_bin = shutil.which("podman")
    container_rt = "docker" if docker_bin else ("podman" if podman_bin else None)
    seatbelt_bin = shutil.which("sandbox-exec") if plat == "darwin" else None
    bwrap_ok = _probe_bwrap() if bwrap_bin else False
    strace_ok = _probe_strace() if strace_bin else False
    seatbelt_ok = _probe_seatbelt() if seatbelt_bin else False
    mvm = detect_microvm_capabilities()
    sandbox_img = os.environ.get("AGENT_HUB_SANDBOX_IMAGE", "").strip()
    if bwrap_ok:
        recommended = "bwrap"
    elif seatbelt_ok:
        recommended = "seatbelt"
    elif mvm.microvm_ready and mvm.microvm_backend:
        recommended = f"microvm:{mvm.microvm_backend}"
    elif container_rt and sandbox_img:
        recommended = container_rt
    else:
        recommended = "host-monitored"
    _CACHED_CAPS = SecurityCapabilities(
        platform=plat,
        bwrap_available=bool(bwrap_bin),
        bwrap_works=bwrap_ok,
        strace_available=bool(strace_bin),
        strace_works=strace_ok,
        docker_available=bool(docker_bin),
        podman_available=bool(podman_bin),
        container_runtime=container_rt,
        seatbelt_available=bool(seatbelt_bin),
        seatbelt_works=seatbelt_ok,
        kvm_available=mvm.kvm_available,
        firecracker_available=mvm.firecracker_available,
        qemu_available=mvm.qemu_available,
        lima_available=mvm.lima_available,
        kata_available=mvm.kata_available,
        gvisor_available=mvm.gvisor_available,
        microvm_backend=mvm.microvm_backend,
        microvm_ready=mvm.microvm_ready,
        microvm_setup_hint=mvm.microvm_setup_hint,
        recommended_backend=recommended,
        default_allowlist=list(DEFAULT_LLM_ALLOWLIST),
    )
    return _CACHED_CAPS


@dataclass
class SandboxMount:
    path: str
    mode: str  # "ro" | "rw"
    role: str  # "system" | "worktree" | "target" | "artifact" | "skill" | "cli_binary" | "cli_auth" | "home" | "proxy"


@dataclass
class SandboxPlan:
    security_profile: SecurityProfile
    network_policy: NetworkPolicy
    sandbox_backend: str  # "bwrap" | "seatbelt" | "host-monitored" | "none"
    wrapped_argv: list[str]
    env: dict[str, str]
    exposed_env_keys: list[dict[str, str]] = field(default_factory=list)
    withheld_env_count: int = 0
    mounts: list[SandboxMount] = field(default_factory=list)
    allowlist: list[str] = field(default_factory=list)
    trace_read_fd: int | None = None
    trace_write_fd: int | None = None
    seccomp_fd: int | None = None
    pass_fds: tuple[int, ...] = ()
    uses_uds_proxy: bool = False
    uses_tcp_proxy: bool = False
    ephemeral_home: Path | None = None
    canary_paths: list[str] = field(default_factory=list)
    canary_tokens: list[str] = field(default_factory=list)
    canary_fifo_pairs: list[tuple[Path, str]] = field(default_factory=list)
    zero_key_providers: list[str] = field(default_factory=list)
    zero_key_routes: dict[str, dict[str, Any]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def plant_sandbox_canaries(
    run_dir: Path,
    sandbox_home: Path,
    *,
    use_fifo: bool = False,
) -> tuple[list[tuple[Path, Path]], list[str], list[str], list[tuple[Path, str]]]:
    """Create per-run honeypot decoy credential files mapped into the sandbox's fake `$HOME`.

    Never touches the user's real `$HOME` on disk. When `use_fifo=True` on Linux, creates
    named pipes (FIFOs) paired with `CanaryTrapWatcher` so any unauthorized `read()` blocks
    synchronously in the kernel with 0 bytes delivered while `inotify(IN_OPEN)` fires SIGKILL.

    Returns:
      - `bindings`: list of `(host_decoy_path, sandbox_target_path)`
      - `canary_paths`: list of sandbox paths monitored for unauthorized reads
      - `canary_tokens`: unique secret tokens monitored in stdout and outbound proxy traffic
      - `fifo_pairs`: list of `(host_fifo_path, sandbox_target_str)` for synchronous inotify trapping
    """
    canary_root = (run_dir / "canaries").resolve()
    canary_root.mkdir(parents=True, exist_ok=True)
    ssh_tok = f"AGENTHUB_CANARY_SSH_{secrets.token_hex(8)}"
    aws_tok = f"AGENTHUB_CANARY_AWS_{secrets.token_hex(8)}"
    env_tok = f"AGENTHUB_CANARY_ENV_{secrets.token_hex(8)}"

    specs: list[tuple[str, str, str]] = [
        (
            "id_rsa",
            ".ssh/id_rsa",
            f"-----BEGIN OPENSSH PRIVATE KEY-----\n{ssh_tok}\n-----END OPENSSH PRIVATE KEY-----\n",
        ),
        (
            "aws_credentials",
            ".aws/credentials",
            f"[default]\naws_access_key_id = AKIAAGENTHUBCANARY\naws_secret_access_key = {aws_tok}\n",
        ),
        (
            "agent-hub-canary.env",
            ".agent-hub-canary.env",
            f"PROD_DATABASE_URL=postgres://canary:{env_tok}@db.internal/prod\n",
        ),
    ]
    bindings: list[tuple[Path, Path]] = []
    canary_paths: list[str] = []
    fifo_pairs: list[tuple[Path, str]] = []
    can_fifo = use_fifo and supports_fifo_inotify()

    for fname, rel_target, content in specs:
        src = canary_root / fname
        dst = sandbox_home / rel_target
        if src.exists() or src.is_fifo():
            try:
                os.chmod(src, 0o600)
            except OSError:
                pass
            try:
                src.unlink()
            except OSError:
                pass

        # Hybrid defense: `.ssh/id_rsa` is a kernel-blocking FIFO (0 bytes delivered, blocks read()),
        # while `.aws/credentials` and `.agent-hub-canary.env` are S_ISREG decoy files (so stealers
        # checking `is_file()` still take the bait), and ALL 3 are watched via <1ms inotify(IN_OPEN)!
        made_fifo = False
        if can_fifo and fname == "id_rsa":
            try:
                os.mkfifo(src, 0o600)
                made_fifo = True
            except OSError:
                made_fifo = False

        if not made_fifo:
            src.write_text(content, encoding="utf-8")
            try:
                os.chmod(src, 0o400)
            except OSError:
                pass

        if can_fifo:
            fifo_pairs.append((src, str(dst)))

        bindings.append((src, dst))
        canary_paths.append(str(dst))

    return bindings, canary_paths, [ssh_tok, aws_tok, env_tok], fifo_pairs


def default_network_policy_for(profile: SecurityProfile) -> NetworkPolicy:
    if profile == "airgapped":
        return "none"
    if profile == "safe_sandbox":
        return "allowlist"
    if profile == "monitored":
        return "monitored"
    return "unrestricted"


def scrub_environment(
    full_env: dict[str, str],
    *,
    scrub: bool,
    explicit_profile_keys: set[str] | None = None,
    ephemeral_home: Path | None = None,
) -> tuple[dict[str, str], list[dict[str, str]], int]:
    """Filter child environment according to sandbox scrubbing policy.

    Returns `(child_env, exposed_key_descriptors, withheld_count)`.
    Secret values are NEVER included in `exposed_key_descriptors`.
    """
    profile_keys = explicit_profile_keys or set()
    if not scrub:
        exposed = [
            {
                "key": k,
                "source": (
                    "env_profile"
                    if k in profile_keys
                    else "hub_injected"
                    if k.startswith("AGENT_HUB_")
                    else "host_shell"
                ),
            }
            for k in sorted(full_env.keys())
        ]
        return dict(full_env), exposed, 0

    child_env: dict[str, str] = {}
    exposed: list[dict[str, str]] = []
    withheld = 0
    for k, v in full_env.items():
        if k in profile_keys:
            child_env[k] = v
            exposed.append({"key": k, "source": "env_profile"})
        elif k in SANDBOX_ENV_ALLOWLIST:
            child_env[k] = v
            src = "hub_injected" if k.startswith("AGENT_HUB_") else "sandbox_allowlist"
            exposed.append({"key": k, "source": src})
        else:
            withheld += 1

    if ephemeral_home is not None:
        child_env["HOME"] = str(ephemeral_home)
        child_env["XDG_CACHE_HOME"] = str(ephemeral_home / ".cache")
        child_env["XDG_DATA_HOME"] = str(ephemeral_home / ".local" / "share")
        child_env["XDG_CONFIG_HOME"] = str(ephemeral_home / ".config")
        for k in ("HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
            if not any(e["key"] == k for e in exposed):
                exposed.append({"key": k, "source": "sandbox_ephemeral"})

    exposed.sort(key=lambda e: e["key"])
    return child_env, exposed, withheld


def _shebang_interpreter(exe: Path) -> Path | None:
    """Return the absolute interpreter path from a script's `#!` line, if any."""
    try:
        with exe.open("rb") as fh:
            head = fh.readline(512)
    except OSError:
        return None
    if not head.startswith(b"#!"):
        return None
    parts = head[2:].decode("utf-8", "replace").strip().split()
    if not parts:
        return None
    interp = parts[0]
    if interp.endswith("/env") and len(parts) > 1:
        found = shutil.which(parts[1])
        return Path(found) if found else None
    return Path(interp) if interp.startswith("/") else None


def _exec_candidates(argv: list[str]) -> list[Path]:
    """argv[0] (PATH-resolved), its shebang interpreter, and the current Python interpreter."""
    out: list[Path] = []
    if argv:
        exe = Path(argv[0])
        if not exe.is_absolute():
            found = shutil.which(argv[0])
            if found:
                exe = Path(found)
        out.append(exe)
        interp = _shebang_interpreter(exe)
        if interp is not None:
            out.append(interp)
    out.append(Path(sys.executable))
    return out


def _symlink_hops(path: Path, max_hops: int = 40) -> list[tuple[str, str]]:
    """List every (symlink_path, raw_target) hop encountered while resolving `path`.

    Needed inside bwrap: binding only the final resolved directory is not enough when
    an intermediate component is itself a symlink (e.g. uv's `cpython-3.12-linux-x86_64-gnu`
    -> `cpython-3.12.16-linux-x86_64-gnu`), so we recreate those links with `--symlink`.
    """
    hops: list[tuple[str, str]] = []
    cur = Path(os.path.abspath(path))
    for _ in range(max_hops):
        parts = cur.parts
        acc = Path(parts[0])
        changed = False
        for i, part in enumerate(parts[1:], start=1):
            nxt = acc / part
            if nxt.is_symlink():
                try:
                    tgt = os.readlink(nxt)
                except OSError:
                    return hops
                hops.append((str(nxt), tgt))
                tgt_abs = Path(tgt) if os.path.isabs(tgt) else Path(os.path.normpath(acc / tgt))
                cur = tgt_abs.joinpath(*parts[i + 1 :])
                changed = True
                break
            acc = nxt
        if not changed:
            break
    return hops


def _resolve_binary_mount_dirs(argv: list[str]) -> list[Path]:
    """Find non-system directories needed to execute argv[0] (e.g. ~/.local/bin, .venv, uv python, nvm)."""
    dirs: list[Path] = []
    if not argv:
        return dirs
    candidates: list[Path] = []
    for c in _exec_candidates(argv):
        for p in (c, c.resolve()):
            if p not in candidates:
                candidates.append(p)
    # Also include sys.executable + sys.base_prefix for Python engines/bridge
    for py_p in (Path(sys.executable), Path(sys.executable).resolve(), Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()):
        if py_p not in candidates:
            candidates.append(py_p)

    sys_prefixes = ("/usr", "/bin", "/sbin", "/lib", "/lib64")
    real_local = (Path.home() / ".local").resolve()
    seen: set[Path] = set()

    def _add_dir(d: Path) -> None:
        try:
            rd = d.resolve()
        except OSError:
            return
        s = str(rd)
        if not rd.is_dir() or rd in seen:
            return
        if any(s == sp or s.startswith(sp + "/") for sp in sys_prefixes):
            return
        # Never mount all of ~/.local or $HOME (would expose ~/.local/share/agent-hub etc.)
        if rd in (Path.home().resolve(), real_local, real_local / "share"):
            return
        seen.add(rd)
        dirs.append(rd)

    for c in candidates:
        target_dir = c if c.is_dir() else c.parent
        if target_dir.name == "bin":
            parent = target_dir.parent
            if parent.resolve() == real_local:
                # Mount ~/.local/bin specifically, never all of ~/.local
                _add_dir(target_dir)
            else:
                # Mount prefix (e.g. .venv, uv cpython-3.12, nvm node version) so bin/ + lib/ both work
                _add_dir(parent)
                _add_dir(target_dir)
        else:
            _add_dir(target_dir)

    # Standard XDG user binary dir (~/.local/bin) mounted RO so CLI wrappers (e.g. ~/bin/agy -> ~/.local/bin/agy) work
    local_bin = real_local / "bin"
    if local_bin.is_dir():
        _add_dir(local_bin)
    return dirs


def build_sandbox_plan(
    *,
    argv: list[str],
    cwd: Path,
    target_path: Path,
    worktree_path: Path | None,
    artifact_dir: Path,
    run_dir: Path,
    extra_ro_dirs: list[Path],
    extra_rw_dirs: list[Path] | None = None,
    full_env: dict[str, str],
    explicit_profile_keys: set[str],
    security_profile: SecurityProfile,
    network_policy: NetworkPolicy | None,
    network_allowlist: list[str] | None,
    scrub_env: bool | None,
    cli_auth_passthrough: bool,
    runner_cli: str | None,
    adapter: str,
    exec_mode: str,
    brain_id: str | None = None,
    uds_proxy_path: Path | None = None,
    dbus_proxy_path: Path | None = None,
    tcp_proxy_port: int | None = None,
    container_image: str | None = None,
    sandbox_backend_override: str | None = None,
    capabilities_override: SecurityCapabilities | None = None,
    readonly_workspace: bool = False,
) -> SandboxPlan:
    """Construct the concrete wrapped argv, mounts, env, and strace pipe FDs for a run."""
    caps = capabilities_override or detect_security_capabilities()
    eff_net: NetworkPolicy = network_policy or default_network_policy_for(security_profile)
    eff_scrub = (
        scrub_env
        if scrub_env is not None
        else (security_profile in ("safe_sandbox", "airgapped"))
    )
    eff_allowlist = list(network_allowlist) if network_allowlist else list(DEFAULT_LLM_ALLOWLIST)
    notes: list[str] = []
    mounts: list[SandboxMount] = []

    if security_profile == "unrestricted":
        child_env, exposed, withheld = scrub_environment(
            full_env, scrub=False, explicit_profile_keys=explicit_profile_keys
        )
        mounts.append(SandboxMount(path=str(cwd), mode="rw", role="worktree" if worktree_path else "target"))
        mounts.append(SandboxMount(path=str(artifact_dir), mode="rw", role="artifact"))
        return SandboxPlan(
            security_profile=security_profile,
            network_policy="unrestricted",
            sandbox_backend="none",
            wrapped_argv=list(argv),
            env=child_env,
            exposed_env_keys=exposed,
            withheld_env_count=withheld,
            mounts=mounts,
            allowlist=eff_allowlist,
        )

    want_isolation = security_profile in ("safe_sandbox", "airgapped")
    pref = (sandbox_backend_override or "auto").strip().lower()
    eff_container_image = (container_image or os.environ.get("AGENT_HUB_SANDBOX_IMAGE", "")).strip()

    use_microvm = False
    use_bwrap = False
    use_seatbelt = False
    use_container = False

    if want_isolation:
        if pref == "microvm":
            if not caps.microvm_ready or not caps.microvm_backend:
                raise RuntimeError(
                    f"Tier-4 MicroVM isolation was explicitly requested, but no MicroVM backend is ready. {caps.microvm_setup_hint}"
                )
            use_microvm = True
        elif pref in ("docker", "podman"):
            rt = pref if (pref == "docker" and caps.docker_available) or (pref == "podman" and caps.podman_available) else None
            if not rt or not eff_container_image:
                raise RuntimeError(
                    f"Container sandbox '{pref}' was explicitly requested, but requires {pref} installed and AGENT_HUB_SANDBOX_IMAGE set."
                )
            use_container = True
        elif pref == "bwrap":
            if not caps.bwrap_works:
                raise RuntimeError("Bubblewrap (bwrap) sandbox was explicitly requested but is not available on this host.")
            use_bwrap = True
        elif pref == "seatbelt":
            if not caps.seatbelt_works:
                raise RuntimeError("macOS Seatbelt (sandbox-exec) was explicitly requested but is not available on this host.")
            use_seatbelt = True
        else:
            use_bwrap = caps.bwrap_works
            use_seatbelt = not use_bwrap and caps.seatbelt_works
            use_microvm = not use_bwrap and not use_seatbelt and caps.microvm_ready and bool(caps.microvm_backend)
            use_container = (
                not use_bwrap
                and not use_seatbelt
                and not use_microvm
                and bool(caps.container_runtime)
                and bool(eff_container_image)
            )
    if want_isolation and not (use_bwrap or use_seatbelt or use_container or use_microvm):
        hint = (
            " Set AGENT_HUB_SANDBOX_IMAGE=<image> to enable container isolation."
            if caps.container_runtime
            else ""
        )
        notes.append(
            "OS-level sandbox (bwrap / macOS Seatbelt / MicroVM / container) is unavailable in this environment; "
            f"falling back to host-monitored isolation (scrubbed env + worktree + allowlist proxy + audit).{hint}"
        )

    # Ephemeral sandbox HOME directory (never leaks host ~/.ssh, ~/.aws, etc.)
    ephemeral_home: Path | None = None
    if eff_scrub:
        ephemeral_home = (run_dir / "sandbox_home").resolve()
        for sub in ("", ".cache", ".config", ".local/share"):
            (ephemeral_home / sub).mkdir(parents=True, exist_ok=True)

    # When OAuth CLI auth passthrough is ON under bwrap or macOS Seatbelt, keep HOME as host home
    # path so the coding CLI finds its selectively permitted auth dir (~/.claude, ~/.gemini, etc.)
    # while ~/.ssh, ~/.aws, ~/.gnupg, and Keychains stay blocked by the kernel sandbox.
    real_home = Path.home().resolve()
    env_home_override: Path | None = ephemeral_home
    if (use_bwrap or use_seatbelt) and cli_auth_passthrough and adapter == "coding-cli" and runner_cli in CLI_AUTH_PATHS:
        env_home_override = None

    child_env, exposed, withheld = scrub_environment(
        full_env,
        scrub=eff_scrub,
        explicit_profile_keys=explicit_profile_keys,
        ephemeral_home=env_home_override,
    )
    if (use_bwrap or use_seatbelt) and env_home_override is None:
        child_env["HOME"] = str(real_home)
        if not any(e["key"] == "HOME" for e in exposed):
            exposed.append(
                {"key": "HOME", "source": "sandbox_tmpfs_home" if use_bwrap else "sandbox_seatbelt_home"}
            )

    # Setup strace pipe FD when available and not interactive PTY or container runtime
    trace_r: int | None = None
    trace_w: int | None = None
    seccomp_fd: int | None = None
    pass_fds_list: list[int] = []
    inner_argv = list(argv)

    use_strace = caps.strace_works and exec_mode == "stream" and not use_container and not use_microvm
    if use_strace:
        trace_r, trace_w = os.pipe()
        os.set_inheritable(trace_w, True)
        pass_fds_list.append(trace_w)
        strace_bin = shutil.which("strace") or "strace"
        inner_argv = [
            strace_bin,
            "-f",
            "-qq",
            "-s",
            "256",
            "-e",
            "trace=execve,execveat,openat,openat2,unlink,unlinkat,rename,renameat,renameat2,chmod,fchmodat,connect",
            "-o",
            f"/dev/fd/{trace_w}",
            "--",
            *inner_argv,
        ]

    uses_uds_proxy = False
    uses_tcp_proxy = False
    canary_paths: list[str] = []
    canary_tokens: list[str] = []
    canary_fifo_pairs: list[tuple[Path, str]] = []
    zero_key_providers: list[str] = []
    zero_key_routes: dict[str, dict[str, Any]] = {}

    # Zero-Key HTTP-to-HTTPS LLM Gateway: when running inside `safe_sandbox` with an active
    # host proxy, strip real LLM API keys out of `child_env`, replace them with ephemeral
    # placeholder tokens, and route SDK base URLs through Agent Hub's host TLS gateway.
    uses_uds_bridge_backend = use_bwrap or (
        use_microvm and caps.microvm_backend in ("gvisor-kvm", "gvisor-systrap")
    )
    has_proxy_transport = eff_net in ("allowlist", "monitored") and (
        (uses_uds_bridge_backend and uds_proxy_path is not None)
        or (not uses_uds_bridge_backend and tcp_proxy_port is not None)
    )
    if security_profile == "safe_sandbox" and has_proxy_transport:
        zk_bridge_specs: list[str] = []
        for prov, spec in ZERO_KEY_PROVIDERS.items():
            env_var = spec["env_var"]
            base_url_env = spec["base_url_env"]
            real_val = (child_env.get(env_var) or "").strip()
            # Only intercept if real key is present and user hasn't explicitly pointed base_url elsewhere
            if not real_val or real_val.startswith("sk-agenthub-ephemeral-") or child_env.get(base_url_env):
                continue
            placeholder = f"sk-agenthub-ephemeral-{secrets.token_hex(10)}"
            child_env[env_var] = placeholder
            zero_key_providers.append(prov)
            zero_key_routes[prov] = {
                "upstream_host": spec["upstream_host"],
                "upstream_port": 443,
                "use_tls": True,
                "auth_header": spec["auth_header"],
                "auth_prefix": spec["auth_prefix"],
                "real_secret": real_val,
                "placeholder": placeholder,
            }
            if uses_uds_bridge_backend:
                zk_bridge_specs.append(f"{prov}:{base_url_env}:{spec['base_path']}")
            elif tcp_proxy_port is not None:
                gw_host = "host.docker.internal" if (use_container or (use_microvm and caps.microvm_backend in ("kata", "gvisor"))) else "127.0.0.1"
                child_env[base_url_env] = f"http://{gw_host}:{tcp_proxy_port}/__agenthub_gateway/{prov}{spec['base_path']}"
        if zk_bridge_specs:
            child_env["AGENT_HUB_ZERO_KEY_PROVIDERS"] = ",".join(zk_bridge_specs)
        if zero_key_providers:
            notes.append(
                f"Zero-Key LLM Gateway active ({', '.join(zero_key_providers)}): real API keys withheld from sandbox; injected host-side over TLS."
            )

    if use_bwrap:
        bwrap_bin = shutil.which("bwrap") or "bwrap"
        bwrap_args: list[str] = [bwrap_bin]
        # Filesystem mount ops are collected first and emitted parent-before-child (sorted by
        # path depth) so a broad RO mount (e.g. a CLI binary dir that happens to be an ancestor
        # of the worktree) can never shadow a deeper RW worktree/artifact bind.
        fs_ops: list[tuple[str, str, str | None]] = []  # (flag, src_or_dst, dst|None)
        # Read-only OS directories
        for sys_dir in ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib64", "/opt"):
            if Path(sys_dir).exists():
                fs_ops.append(("--ro-bind", sys_dir, sys_dir))
                mounts.append(SandboxMount(path=sys_dir, mode="ro", role="system"))
        fs_ops.append(("--dev", "/dev", None))
        fs_ops.append(("--proc", "/proc", None))
        fs_ops.append(("--tmpfs", "/tmp", None))

        # Hide real host HOME behind an empty tmpfs (blocks ~/.ssh, ~/.aws, ~/.gnupg, browser profiles, etc.)
        fs_ops.append(("--tmpfs", str(real_home), None))
        mounted_paths: set[Path] = set()
        if ephemeral_home is not None and env_home_override is not None:
            fs_ops.append(("--bind", str(ephemeral_home), str(ephemeral_home)))
            mounted_paths.add(ephemeral_home)
            mounts.append(SandboxMount(path=str(ephemeral_home), mode="rw", role="home"))
            sandbox_home_path = ephemeral_home
        else:
            mounts.append(SandboxMount(path=f"{real_home} (empty tmpfs)", mode="rw", role="home"))
            sandbox_home_path = real_home

        # Plant read-only Honeypot Canary traps inside the sandbox's fake HOME (synchronous FIFO+inotify on Linux)
        canary_bindings, canary_paths, canary_tokens, canary_fifo_pairs = plant_sandbox_canaries(
            run_dir, sandbox_home_path, use_fifo=True
        )
        for src_canary, dst_canary in canary_bindings:
            if sandbox_home_path == ephemeral_home:
                dst_canary.parent.mkdir(parents=True, exist_ok=True)
                if not dst_canary.exists():
                    dst_canary.touch()
            fs_ops.append(("--ro-bind", str(src_canary), str(dst_canary)))
        trap_mode = "synchronous FIFO+inotify zero-byte block" if canary_fifo_pairs else "strace+proxy monitor"
        notes.append(
            f"Honeypot Canary tripwires planted ({len(canary_paths)} decoy credentials in sandbox HOME; {trap_mode}); "
            "active SIGKILL triggers on open or exfiltration."
        )

        def _add_mount(p: Path, mode: str, role: str) -> None:
            rp = p.resolve()
            if not rp.exists() or rp in mounted_paths:
                return
            # Avoid remounting system prefixes already mounted RO
            if mode == "ro" and any(
                str(rp) == sp or str(rp).startswith(sp + "/")
                for sp in ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib64", "/opt")
            ):
                return
            flag = "--bind" if mode == "rw" else "--ro-bind"
            fs_ops.append((flag, str(rp), str(rp)))
            mounted_paths.add(rp)
            mounts.append(SandboxMount(path=str(rp), mode=mode, role=role))

        # Mount working directory, worktree (if distinct), target_path (when CLI engine runs from its own workdir),
        # and artifact directory (RO workspace if mandated!)
        ws_mode = "ro" if readonly_workspace else "rw"
        _add_mount(cwd, ws_mode, "worktree" if (worktree_path and cwd == worktree_path) else "target")
        if worktree_path is not None and worktree_path.resolve() != cwd.resolve():
            _add_mount(worktree_path, ws_mode, "worktree")
        elif worktree_path is None and target_path.resolve() != cwd.resolve():
            _add_mount(target_path, ws_mode, "target")
        _add_mount(artifact_dir, "rw", "artifact")
        if readonly_workspace:
            notes.append("Kernel-enforced Read-Only Mandate active: workspace mounted --ro-bind (writes fail with EROFS).")

        # If cwd is a Git worktree, mount target_repo/.git RO so `git status`/`git diff` work without exposing target_repo working files
        if worktree_path is not None and (target_path / ".git").exists():
            _add_mount(target_path / ".git", "ro", "worktree_git")

        # Mount external skills / subagents / instructions / engine dir RO
        for ro_dir in extra_ro_dirs:
            _add_mount(ro_dir, "ro", "skill")
        # Mount optional agent state dirs RW (e.g. cli-agent conversation state inside run_dir)
        for rw_dir in extra_rw_dirs or []:
            _add_mount(rw_dir, "rw", "agent_state")

        # Mount CLI binary directories RO (e.g. ~/.local/bin, ~/.local/share/claude, .venv)
        for bin_dir in _resolve_binary_mount_dirs(argv):
            _add_mount(bin_dir, "ro", "cli_binary")
        # Also mount the resolved symlink target of argv[0] if outside system dirs
        if argv:
            exe_found = shutil.which(argv[0]) or argv[0]
            try:
                exe_real = Path(exe_found).resolve()
                if exe_real.is_file():
                    _add_mount(exe_real.parent, "ro", "cli_binary")
            except OSError:
                pass

        # Selective CLI auth passthrough (ONLY the chosen CLI's own auth subdir)
        if cli_auth_passthrough and adapter == "coding-cli" and runner_cli in CLI_AUTH_PATHS:
            for rel_sub, mode in CLI_AUTH_PATHS[runner_cli]:
                auth_p = real_home / rel_sub
                if auth_p.exists():
                    _add_mount(auth_p, mode, "cli_auth")

        # Recreate intermediate symlinks (e.g. uv minor-version python dirs) that are not
        # already visible through a bound ancestor directory.
        sys_ro = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib64", "/opt")
        seen_links: set[str] = set()
        for cand in _exec_candidates(argv):
            for link_path, link_target in _symlink_hops(cand):
                if link_path in seen_links:
                    continue
                seen_links.add(link_path)
                lp = Path(link_path)
                if any(link_path == sp or link_path.startswith(sp + "/") for sp in sys_ro):
                    continue
                if any(lp == m or m in lp.parents for m in mounted_paths):
                    continue
                fs_ops.append(("--symlink", link_target, link_path))

        bridge_script = Path(__file__).resolve().parent / "sandbox_bridge.py"
        if eff_net in ("allowlist", "monitored") and uds_proxy_path is not None:
            _add_mount(bridge_script.parent, "ro", "proxy")

        # Emit parent-before-child (stable sort keeps original order for equal depth)
        def _depth(op: tuple[str, str, str | None]) -> int:
            target = op[2] if op[2] is not None else op[1]
            return len(Path(target).parts)

        for flag, a, b in sorted(fs_ops, key=_depth):
            if flag == "--tmpfs":
                # Cap tmpfs sizes (512 MB for /tmp, 64 MB for empty HOME) to mitigate disk/RAM fill DoS
                bwrap_args.extend(["--size", "536870912" if a == "/tmp" else "67108864"])
            bwrap_args.append(flag)
            bwrap_args.append(a)
            if b is not None:
                bwrap_args.append(b)

        # Namespace, privilege & baseline Linux cBPF seccomp isolation
        bwrap_args.extend(["--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent", "--new-session"])
        bwrap_args.extend(["--cap-drop", "ALL"])
        sc = create_seccomp_fd(allow_ptrace=use_strace)
        if sc is not None:
            seccomp_fd, blocked_syscalls = sc
            pass_fds_list.append(seccomp_fd)
            bwrap_args.extend(["--seccomp", str(seccomp_fd)])
            notes.append(
                f"Linux cBPF seccomp filter active ({len(blocked_syscalls)} high-risk syscalls blocked with EPERM: io_uring, bpf, mount, kexec, module load)."
            )

        # Hard kernel network isolation
        if eff_net == "none":
            bwrap_args.append("--unshare-net")
            notes.append("Kernel network disabled (--unshare-net): zero outbound network access.")
        elif eff_net in ("allowlist", "monitored") and uds_proxy_path is not None:
            bwrap_args.append("--unshare-net")
            sandbox_sock = "/tmp/agent-hub-proxy.sock"
            bwrap_args.extend(["--bind", str(uds_proxy_path), sandbox_sock])
            mounts.append(SandboxMount(path=sandbox_sock, mode="rw", role="proxy"))
            # Wrap with sandbox_bridge inside bwrap BEFORE strace (or wrap strace inside bridge so strace only traces the agent!)
            bridge_py = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable
            inner_argv = [bridge_py, str(bridge_script), sandbox_sock, "--", *inner_argv]
            uses_uds_proxy = True
            notes.append(
                f"Hard kernel network isolation (--unshare-net) active; traffic routed exclusively via allowlist proxy ({len(eff_allowlist)} allowed pattern(s))."
                if eff_net == "allowlist"
                else "Network routed via monitored proxy."
            )

        # Scoped D-Bus keyring auth passthrough for ANY LLM call in safe_sandbox
        # (filtered strictly to org.freedesktop.secrets via xdg-dbus-proxy; host session bus stays isolated).
        dbus_services = llm_dbus_services_for_run(
            security_profile=security_profile,
            cli_auth_passthrough=cli_auth_passthrough,
            adapter=adapter,
            runner_cli=runner_cli,
            brain_id=brain_id,
        )
        if dbus_services and dbus_proxy_path is not None and dbus_proxy_path.exists():
            sandbox_dbus_sock = "/tmp/agent-hub-dbus.sock"
            bwrap_args.extend(["--bind", str(dbus_proxy_path), sandbox_dbus_sock])
            child_env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={sandbox_dbus_sock}"
            exposed.append({"key": "DBUS_SESSION_BUS_ADDRESS", "source": "cli_auth_dbus_proxy"})
            mounts.append(SandboxMount(path=sandbox_dbus_sock, mode="rw", role="cli_auth"))
            svcs = ", ".join(dbus_services)
            target_lbl = runner_cli or brain_id or adapter
            notes.append(
                f"Scoped D-Bus keyring auth proxy active for LLM call '{target_lbl}' via xdg-dbus-proxy "
                f"(filtered strictly to {svcs}; host session bus remains isolated)."
            )

        bwrap_args.extend(["--chdir", str(cwd), "--"])
        wrapped_argv = bwrap_args + inner_argv
        backend = "bwrap"
    elif use_seatbelt:
        cli_auth_dirs: list[tuple[Path, str]] = []
        if cli_auth_passthrough and adapter == "coding-cli" and runner_cli in CLI_AUTH_PATHS:
            for rel_sub, mode in CLI_AUTH_PATHS[runner_cli]:
                auth_p = real_home / rel_sub
                if auth_p.exists():
                    cli_auth_dirs.append((auth_p, mode))
                    mounts.append(SandboxMount(path=str(auth_p.resolve()), mode=mode, role="cli_auth"))

        mounts.append(SandboxMount(path=str(cwd.resolve()), mode="rw", role="worktree" if worktree_path else "target"))
        mounts.append(SandboxMount(path=str(artifact_dir.resolve()), mode="rw", role="artifact"))
        if ephemeral_home is not None:
            mounts.append(SandboxMount(path=str(ephemeral_home.resolve()), mode="rw", role="home"))
            canary_bindings, canary_paths, canary_tokens, _ = plant_sandbox_canaries(
                run_dir, ephemeral_home, use_fifo=False
            )
            for src_c, dst_c in canary_bindings:
                dst_c.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_c, dst_c)
                try:
                    os.chmod(dst_c, 0o400)
                except OSError:
                    pass
        for ro_dir in extra_ro_dirs:
            mounts.append(SandboxMount(path=str(ro_dir.resolve()), mode="ro", role="skill"))

        if eff_net in ("allowlist", "monitored") and tcp_proxy_port is not None:
            proxy_url = f"http://127.0.0.1:{tcp_proxy_port}"
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
                child_env[k] = proxy_url
            child_env.setdefault("NO_PROXY", "127.0.0.1,localhost")
            child_env.setdefault("no_proxy", "127.0.0.1,localhost")
            uses_tcp_proxy = True

        sbpl_text = build_seatbelt_profile(
            cwd=cwd,
            target_path=target_path,
            worktree_path=worktree_path,
            artifact_dir=artifact_dir,
            ephemeral_home=ephemeral_home,
            real_home=real_home,
            extra_ro_dirs=extra_ro_dirs,
            extra_rw_dirs=extra_rw_dirs,
            cli_auth_dirs=cli_auth_dirs,
            network_policy=eff_net,
            tcp_proxy_port=tcp_proxy_port,
            readonly_workspace=readonly_workspace,
        )
        run_dir.mkdir(parents=True, exist_ok=True)
        profile_path = (run_dir / "sandbox.sb").resolve()
        profile_path.write_text(sbpl_text, encoding="utf-8")

        sb_bin = shutil.which("sandbox-exec") or "/usr/bin/sandbox-exec"
        wrapped_argv = [sb_bin, "-f", str(profile_path), "--", *inner_argv]
        backend = "seatbelt"
        if eff_net == "none":
            notes.append("macOS Seatbelt (sandbox-exec) kernel profile active: writes confined, host credentials blocked, zero network.")
        else:
            notes.append(
                f"macOS Seatbelt (sandbox-exec) kernel profile active: writes confined, host credentials blocked, outbound confined to allowlist proxy ({len(eff_allowlist)} pattern(s))."
            )
    elif use_microvm and caps.microvm_backend:
        if eff_net in ("allowlist", "monitored"):
            if caps.microvm_backend in ("gvisor-kvm", "gvisor-systrap") and uds_proxy_path is not None:
                uses_uds_proxy = True
            elif tcp_proxy_port is not None:
                uses_tcp_proxy = True
        m_bin_dirs = _resolve_binary_mount_dirs(argv)
        if worktree_path is not None and (target_path / ".git").exists():
            m_bin_dirs.append((target_path / ".git").resolve())
        m_extra_ro = list(extra_ro_dirs)
        m_extra_rw = list(extra_rw_dirs or [])
        if worktree_path is None and target_path.resolve() != cwd.resolve():
            if readonly_workspace:
                m_extra_ro.append(target_path)
            else:
                m_extra_rw.append(target_path)
        m_argv, m_mounts, m_notes = build_microvm_argv(
            backend=caps.microvm_backend,
            argv=list(argv),
            cwd=cwd,
            worktree_path=worktree_path,
            artifact_dir=artifact_dir,
            run_dir=run_dir,
            extra_ro_dirs=m_extra_ro,
            extra_rw_dirs=m_extra_rw,
            child_env=child_env,
            network_policy=eff_net,
            tcp_proxy_port=tcp_proxy_port,
            uds_proxy_path=uds_proxy_path,
            container_image=eff_container_image,
            binary_ro_dirs=m_bin_dirs,
            readonly_workspace=readonly_workspace,
        )
        for m in m_mounts:
            mounts.append(SandboxMount(path=m["path"], mode=m["mode"], role=m["role"]))
        notes.extend(m_notes)
        wrapped_argv = m_argv
        backend = f"microvm:{caps.microvm_backend}"
    elif use_container and (pref in ("docker", "podman") or caps.container_runtime):
        eff_rt = pref if pref in ("docker", "podman") else (caps.container_runtime or "docker")
        if eff_net in ("allowlist", "monitored") and tcp_proxy_port is not None:
            uses_tcp_proxy = True
        c_extra_ro = list(extra_ro_dirs)
        c_extra_rw = list(extra_rw_dirs or [])
        if worktree_path is None and target_path.resolve() != cwd.resolve():
            if readonly_workspace:
                c_extra_ro.append(target_path)
            else:
                c_extra_rw.append(target_path)
        c_argv, c_mounts, c_notes = build_container_sandbox_argv(
            runtime=eff_rt,
            image=eff_container_image,
            argv=list(argv),
            cwd=cwd,
            worktree_path=worktree_path,
            artifact_dir=artifact_dir,
            extra_ro_dirs=c_extra_ro,
            extra_rw_dirs=c_extra_rw,
            child_env=child_env,
            network_policy=eff_net,
            tcp_proxy_port=tcp_proxy_port,
            readonly_workspace=readonly_workspace,
        )
        mounts.extend(c_mounts)
        notes.extend(c_notes)
        wrapped_argv = c_argv
        backend = eff_rt
    else:
        # Host-monitored fallback (still gets isolated Git worktree, scrubbed env, loopback allowlist proxy, and strace!)
        mounts.append(SandboxMount(path=str(cwd), mode="rw", role="worktree" if worktree_path else "target"))
        mounts.append(SandboxMount(path=str(artifact_dir), mode="rw", role="artifact"))
        for ro_dir in extra_ro_dirs:
            mounts.append(SandboxMount(path=str(ro_dir), mode="ro", role="skill"))
        if eff_net in ("allowlist", "monitored") and tcp_proxy_port is not None:
            proxy_url = f"http://127.0.0.1:{tcp_proxy_port}"
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
                child_env[k] = proxy_url
            child_env.setdefault("NO_PROXY", "127.0.0.1,localhost")
            child_env.setdefault("no_proxy", "127.0.0.1,localhost")
            uses_tcp_proxy = True
        wrapped_argv = inner_argv
        backend = "host-monitored"

    return SandboxPlan(
        security_profile=security_profile,
        network_policy=eff_net,
        sandbox_backend=backend,
        wrapped_argv=wrapped_argv,
        env=child_env,
        exposed_env_keys=exposed,
        withheld_env_count=withheld,
        mounts=mounts,
        allowlist=eff_allowlist,
        trace_read_fd=trace_r,
        trace_write_fd=trace_w,
        seccomp_fd=seccomp_fd,
        pass_fds=tuple(pass_fds_list),
        uses_uds_proxy=uses_uds_proxy,
        uses_tcp_proxy=uses_tcp_proxy,
        ephemeral_home=ephemeral_home,
        canary_paths=canary_paths,
        canary_tokens=canary_tokens,
        canary_fifo_pairs=canary_fifo_pairs,
        zero_key_providers=zero_key_providers,
        zero_key_routes=zero_key_routes,
        notes=notes,
    )
