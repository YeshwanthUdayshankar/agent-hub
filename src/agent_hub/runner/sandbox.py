from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from agent_hub.models import NetworkPolicy, SecurityCapabilities, SecurityProfile
from agent_hub.runner.proxy import DEFAULT_LLM_ALLOWLIST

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


def detect_security_capabilities(*, force_refresh: bool = False) -> SecurityCapabilities:
    global _CACHED_CAPS
    if _CACHED_CAPS is not None and not force_refresh:
        return _CACHED_CAPS
    plat = platform.system().lower()
    bwrap_bin = shutil.which("bwrap")
    strace_bin = shutil.which("strace")
    docker_bin = shutil.which("docker")
    seatbelt_bin = shutil.which("sandbox-exec") if plat == "darwin" else None
    bwrap_ok = _probe_bwrap() if bwrap_bin else False
    strace_ok = _probe_strace() if strace_bin else False
    _CACHED_CAPS = SecurityCapabilities(
        platform=plat,
        bwrap_available=bool(bwrap_bin),
        bwrap_works=bwrap_ok,
        strace_available=bool(strace_bin),
        strace_works=strace_ok,
        docker_available=bool(docker_bin),
        seatbelt_available=bool(seatbelt_bin),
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
    pass_fds: tuple[int, ...] = ()
    uses_uds_proxy: bool = False
    uses_tcp_proxy: bool = False
    ephemeral_home: Path | None = None
    notes: list[str] = field(default_factory=list)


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
    uds_proxy_path: Path | None = None,
    tcp_proxy_port: int | None = None,
) -> SandboxPlan:
    """Construct the concrete wrapped argv, mounts, env, and strace pipe FDs for a run."""
    caps = detect_security_capabilities()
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

    want_bwrap = security_profile in ("safe_sandbox", "airgapped")
    use_bwrap = want_bwrap and caps.bwrap_works
    if want_bwrap and not caps.bwrap_works:
        notes.append(
            "Bubblewrap (bwrap) namespace isolation is unavailable in this environment; "
            "falling back to host-monitored isolation (scrubbed env + worktree + allowlist proxy + OS audit)."
        )

    # Ephemeral sandbox HOME directory (never leaks host ~/.ssh, ~/.aws, etc.)
    ephemeral_home: Path | None = None
    if eff_scrub:
        ephemeral_home = (run_dir / "sandbox_home").resolve()
        for sub in ("", ".cache", ".config", ".local/share"):
            (ephemeral_home / sub).mkdir(parents=True, exist_ok=True)

    # When OAuth CLI auth passthrough is ON under bwrap, keep HOME as host home path
    # (backed by empty --tmpfs <host_home>) so CLI finds its selectively mounted ~/.claude or ~/.gemini
    real_home = Path.home().resolve()
    env_home_override: Path | None = ephemeral_home
    if use_bwrap and cli_auth_passthrough and adapter == "coding-cli" and runner_cli in CLI_AUTH_PATHS:
        env_home_override = None  # bwrap mounts empty tmpfs at real_home + selective CLI subdir

    child_env, exposed, withheld = scrub_environment(
        full_env,
        scrub=eff_scrub,
        explicit_profile_keys=explicit_profile_keys,
        ephemeral_home=env_home_override,
    )
    if use_bwrap and env_home_override is None:
        child_env["HOME"] = str(real_home)
        if not any(e["key"] == "HOME" for e in exposed):
            exposed.append({"key": "HOME", "source": "sandbox_tmpfs_home"})

    # Setup strace pipe FD when available and not interactive PTY (strace + PTY works too, keep clean for stream)
    trace_r: int | None = None
    trace_w: int | None = None
    pass_fds: tuple[int, ...] = ()
    inner_argv = list(argv)

    use_strace = caps.strace_works and exec_mode == "stream"
    if use_strace:
        trace_r, trace_w = os.pipe()
        os.set_inheritable(trace_w, True)
        pass_fds = (trace_w,)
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
        else:
            mounts.append(SandboxMount(path=f"{real_home} (empty tmpfs)", mode="rw", role="home"))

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

        # Mount working directory, worktree (if distinct, e.g. cli-engine), and artifact directory RW
        _add_mount(cwd, "rw", "worktree" if (worktree_path and cwd == worktree_path) else "target")
        if worktree_path is not None and worktree_path.resolve() != cwd.resolve():
            _add_mount(worktree_path, "rw", "worktree")
        _add_mount(artifact_dir, "rw", "artifact")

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
            bwrap_args.append(flag)
            bwrap_args.append(a)
            if b is not None:
                bwrap_args.append(b)

        # Namespace & privilege isolation
        bwrap_args.extend(["--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent", "--new-session"])
        bwrap_args.extend(["--cap-drop", "ALL"])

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

        bwrap_args.extend(["--chdir", str(cwd), "--"])
        wrapped_argv = bwrap_args + inner_argv
        backend = "bwrap"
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
        pass_fds=pass_fds,
        uses_uds_proxy=uses_uds_proxy,
        uses_tcp_proxy=uses_tcp_proxy,
        ephemeral_home=ephemeral_home,
        notes=notes,
    )
