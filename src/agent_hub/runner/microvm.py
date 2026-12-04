"""Tier-4 Hardware-Virtualized MicroVM Sandbox Backend (Firecracker, Lima, Kata Containers, gVisor, QEMU-KVM).

Provides hardware-isolated guest kernels for evaluating adversarial or kernel-probing untrusted agents
beyond Linux namespaces (`bwrap`), macOS Seatbelt (`sandbox-exec`), or standard OCI containers.

Design principles:
  1. Honest capability detection: distinguishes between host virtualization hardware (`/dev/kvm` / HVF),
     installed hypervisor binaries, and actually configured ready guest images/instances.
  2. Fail-closed on explicit request: if a user explicitly selects `sandbox_backend="microvm"` and no
     Tier-4 backend is ready, raises a clear `RuntimeError` with OS-specific setup commands rather than
     silently downgrading to a shared-kernel sandbox.
  3. Zero shell interpolation: builds discrete `argv` arrays and deterministic Firecracker JSON configs.
"""

from __future__ import annotations

import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_hub.models import NetworkPolicy


def _find_runsc() -> str | None:
    found = shutil.which("runsc")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "runsc"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return str(local_bin)
    return None


@dataclass
class MicroVmCapabilities:
    kvm_available: bool = False
    firecracker_available: bool = False
    qemu_available: bool = False
    lima_available: bool = False
    kata_available: bool = False
    gvisor_available: bool = False
    microvm_backend: str | None = None  # "firecracker" | "gvisor-kvm" | "gvisor-systrap" | "lima" | "kata" | "gvisor"
    microvm_ready: bool = False
    microvm_setup_hint: str = ""


def _probe_runsc(runsc_bin: str | None, platform_name: str) -> tuple[bool, str]:
    """Actively probe whether rootless `runsc` can actually start a sandbox on this host.

    Catches Ubuntu 24.04+/26.04 `kernel.apparmor_restrict_unprivileged_userns=1` blocks when
    `runsc` lacks an AppArmor `userns` profile (e.g. when running under systemd unconfined).
    """
    if not runsc_bin or platform.system().lower() != "linux":
        return False, ""
    try:
        res = subprocess.run(
            [runsc_bin, "--rootless", f"--platform={platform_name}", "--network=none", "do", "--", "/bin/true"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        if res.returncode == 0:
            return True, ""
        err = (res.stderr or res.stdout or "").strip()
        return False, err[:240]
    except Exception as exc:
        return False, str(exc)[:240]


def _docker_has_runtime(docker_bin: str | None, runtime_name: str) -> bool:
    if not docker_bin:
        return False
    try:
        res = subprocess.run(
            [docker_bin, "info", "--format", "{{json .Runtimes}}"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return False
        runtimes = json.loads(res.stdout)
        if isinstance(runtimes, dict):
            return any(runtime_name in k.lower() for k in runtimes.keys())
    except Exception:
        return False
    return False


def _lima_instance_ready(lima_bin: str | None, instance_name: str) -> bool:
    if not lima_bin:
        return False
    try:
        res = subprocess.run(
            [lima_bin, "list", "--json"],
            capture_output=True,
            text=True,
            timeout=4.0,
            check=False,
        )
        if res.returncode != 0:
            return False
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("name") == instance_name and str(obj.get("status", "")).lower() == "running":
                return True
    except Exception:
        return False
    return False


def detect_microvm_capabilities() -> MicroVmCapabilities:
    """Inspect host for Tier-4 hardware-virtualized MicroVM hypervisors and ready guest assets."""
    plat = platform.system().lower()
    kvm_path = Path("/dev/kvm")
    kvm_ok = kvm_path.exists() and os.access(kvm_path, os.R_OK | os.W_OK)

    fc_bin = shutil.which("firecracker")
    qemu_bin = shutil.which("qemu-system-x86_64") or shutil.which("qemu-system-aarch64")
    lima_bin = shutil.which("limactl")
    docker_bin = shutil.which("docker")
    kata_bin = shutil.which("kata-runtime") or shutil.which("containerd-shim-kata-v2")
    runsc_bin = _find_runsc()

    kata_ready = bool(kata_bin) or _docker_has_runtime(docker_bin, "kata")
    gvisor_ready = bool(runsc_bin) or _docker_has_runtime(docker_bin, "runsc")

    fc_kernel = os.environ.get("AGENT_HUB_FIRECRACKER_KERNEL", "").strip()
    fc_rootfs = os.environ.get("AGENT_HUB_FIRECRACKER_ROOTFS", "").strip()
    fc_ready = bool(
        fc_bin
        and kvm_ok
        and fc_kernel
        and fc_rootfs
        and Path(fc_kernel).is_file()
        and Path(fc_rootfs).is_file()
    )

    lima_instance = os.environ.get("AGENT_HUB_LIMA_INSTANCE", "agent-hub-vm").strip() or "agent-hub-vm"
    lima_ready = _lima_instance_ready(lima_bin, lima_instance)

    sandbox_img = os.environ.get("AGENT_HUB_SANDBOX_IMAGE", "").strip()
    kata_runnable = bool(docker_bin and kata_ready and sandbox_img)
    gvisor_docker_runnable = bool(docker_bin and _docker_has_runtime(docker_bin, "runsc") and sandbox_img)
    gvisor_plat = "kvm" if kvm_ok else "systrap"
    gvisor_rootless_runnable, runsc_probe_err = _probe_runsc(runsc_bin, gvisor_plat)

    backend: str | None = None
    ready = False
    if fc_ready:
        backend = "firecracker"
        ready = True
    elif gvisor_rootless_runnable:
        backend = f"gvisor-{gvisor_plat}"
        ready = True
    elif kata_runnable:
        backend = "kata"
        ready = True
    elif gvisor_docker_runnable:
        backend = "gvisor"
        ready = True
    elif lima_ready:
        backend = "lima"
        ready = True

    if ready:
        hint = f"Tier-4 MicroVM isolation ready via '{backend}'."
    elif runsc_bin and "permission denied" in runsc_probe_err.lower():
        hint = (
            f"gVisor `runsc` is installed ({runsc_bin}), but Ubuntu AppArmor restricted unprivileged userns "
            "(`kernel.apparmor_restrict_unprivileged_userns=1`). Click 'Enable gVisor KVM' below to authorize "
            "/etc/apparmor.d/runsc via your OS prompt (no terminal needed)."
        )
    elif plat == "darwin":
        hint = (
            "Install Lima (`brew install lima && limactl start --name=agent-hub-vm template://ubuntu-lts`) "
            "or set AGENT_HUB_LIMA_INSTANCE to an active Lima VM to enable Tier-4 MicroVM isolation on macOS."
        )
    elif kvm_ok:
        hint = (
            "Hardware KVM (/dev/kvm) is available! To enable zero-sudo Tier-4 MicroVM runs, install gVisor "
            "`runsc` into ~/.local/bin/runsc (rootless KVM Sentry), or install Firecracker and set "
            "AGENT_HUB_FIRECRACKER_KERNEL & AGENT_HUB_FIRECRACKER_ROOTFS."
        )
    else:
        hint = (
            "Install gVisor `runsc` (systrap/KVM), Firecracker + /dev/kvm, Kata Containers, or Lima "
            "to enable Tier-4 MicroVM isolation."
        )

    return MicroVmCapabilities(
        kvm_available=kvm_ok,
        firecracker_available=bool(fc_bin),
        qemu_available=bool(qemu_bin),
        lima_available=bool(lima_bin),
        kata_available=kata_ready,
        gvisor_available=gvisor_ready,
        microvm_backend=backend,
        microvm_ready=ready,
        microvm_setup_hint=hint,
    )


def build_firecracker_vm_config(
    *,
    kernel_path: Path,
    rootfs_path: Path,
    workspace_img_path: Path | None,
    vcpu_count: int = 2,
    mem_size_mib: int = 1024,
    vsock_uds_path: Path | None = None,
    network_policy: NetworkPolicy = "none",
    boot_args_extra: str = "",
) -> dict[str, Any]:
    """Generate a deterministic Firecracker MicroVM JSON configuration (no network device when airgapped)."""
    boot_args = "console=ttyS0 reboot=k panic=1 pci=off"
    if boot_args_extra.strip():
        boot_args = f"{boot_args} {boot_args_extra.strip()}"

    drives: list[dict[str, Any]] = [
        {
            "drive_id": "rootfs",
            "path_on_host": str(rootfs_path.resolve()),
            "is_root_device": True,
            "is_read_only": True,
        }
    ]
    if workspace_img_path is not None:
        drives.append(
            {
                "drive_id": "workspace",
                "path_on_host": str(workspace_img_path.resolve()),
                "is_root_device": False,
                "is_read_only": False,
            }
        )

    cfg: dict[str, Any] = {
        "boot-source": {
            "kernel_image_path": str(kernel_path.resolve()),
            "boot_args": boot_args,
        },
        "drives": drives,
        "machine-config": {
            "vcpu_count": max(1, min(8, int(vcpu_count))),
            "mem_size_mib": max(256, min(8192, int(mem_size_mib))),
            "smt": False,
        },
    }
    if network_policy != "none" and vsock_uds_path is not None:
        cfg["vsock"] = {
            "guest_cid": 3,
            "uds_path": str(vsock_uds_path.resolve()),
        }
    return cfg


def build_microvm_argv(
    *,
    backend: str,
    argv: list[str],
    cwd: Path,
    worktree_path: Path | None,
    artifact_dir: Path,
    run_dir: Path,
    extra_ro_dirs: list[Path],
    extra_rw_dirs: list[Path] | None,
    child_env: dict[str, str],
    network_policy: NetworkPolicy,
    tcp_proxy_port: int | None,
    uds_proxy_path: Path | None = None,
    container_image: str | None = None,
    binary_ro_dirs: list[Path] | None = None,
    readonly_workspace: bool = False,
) -> tuple[list[str], list[dict[str, str]], list[str]]:
    """Build concrete wrapped `argv`, mount descriptors, and audit notes for the chosen Tier-4 MicroVM backend."""
    mounts: list[dict[str, str]] = []
    notes: list[str] = []

    if backend in ("gvisor-kvm", "gvisor-systrap"):
        runsc_bin = _find_runsc()
        if not runsc_bin:
            raise RuntimeError("gVisor `runsc` binary not found in PATH or ~/.local/bin/runsc.")

        gvisor_platform = "kvm" if backend == "gvisor-kvm" else "systrap"
        run_dir.mkdir(parents=True, exist_ok=True)
        bundle = (run_dir / "oci_bundle").resolve()
        rootfs = bundle / "rootfs"
        state_dir = (run_dir / "runsc_state").resolve()
        rootfs.mkdir(parents=True, exist_ok=True)
        state_dir.mkdir(parents=True, exist_ok=True)

        for d in ("usr", "lib", "lib64", "bin", "sbin", "etc", "opt", "proc", "dev", "tmp", "home/sandbox"):
            (rootfs / d).mkdir(parents=True, exist_ok=True)

        oci_mounts: list[dict[str, Any]] = [
            {"destination": "/proc", "type": "proc", "source": "proc"},
            {"destination": "/tmp", "type": "tmpfs", "source": "tmpfs", "options": ["rw", "nosuid", "nodev"]},
            {"destination": "/home/sandbox", "type": "tmpfs", "source": "tmpfs", "options": ["rw", "nosuid", "nodev"]},
        ]
        seen_dests: set[str] = {"/proc", "/tmp", "/home/sandbox"}
        sys_prefixes = ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc", "/opt")
        for sd in sys_prefixes:
            if Path(sd).exists():
                oci_mounts.append({"destination": sd, "type": "bind", "source": sd, "options": ["rbind", "ro"]})
                seen_dests.add(sd)
                mounts.append({"path": sd, "mode": "ro", "role": "system"})

        def _bind_oci(p: Path, mode: str, role: str) -> None:
            rp = p.resolve()
            s = str(rp)
            if not rp.exists() or s in seen_dests:
                return
            if mode == "ro" and any(s == sp or s.startswith(sp + "/") for sp in sys_prefixes):
                return
            seen_dests.add(s)
            mp = rootfs / s.lstrip("/")
            if rp.is_dir():
                mp.mkdir(parents=True, exist_ok=True)
            else:
                mp.parent.mkdir(parents=True, exist_ok=True)
                mp.touch()
            oci_mounts.append({"destination": s, "type": "bind", "source": s, "options": ["rbind", mode]})
            mounts.append({"path": s, "mode": mode, "role": role})

        ws_mode = "ro" if readonly_workspace else "rw"
        _bind_oci(cwd, ws_mode, "worktree" if (worktree_path and cwd == worktree_path) else "target")
        if worktree_path is not None and worktree_path.resolve() != cwd.resolve():
            _bind_oci(worktree_path, ws_mode, "worktree")
        _bind_oci(artifact_dir, "rw", "artifact")
        if readonly_workspace:
            notes.append("Kernel-enforced Read-Only Mandate active inside Tier-4 MicroVM (workspace mounted RO).")
        for ro_d in extra_ro_dirs:
            _bind_oci(ro_d, "ro", "skill")
        for bin_d in binary_ro_dirs or []:
            _bind_oci(bin_d, "ro", "cli_binary")
        for rw_d in extra_rw_dirs or []:
            _bind_oci(rw_d, "rw", "agent_state")

        inner_args = list(argv)
        net_flags: list[str] = ["--network=none"]
        eff_env = dict(child_env)
        eff_env["HOME"] = "/home/sandbox"
        bridge_script = Path(__file__).resolve().parent / "sandbox_bridge.py"

        if network_policy in ("allowlist", "monitored") and uds_proxy_path is not None:
            _bind_oci(bridge_script.parent, "ro", "proxy")
            # Bind ONLY the dedicated proxy socket dir (never the whole run_dir) for --host-uds=open
            sock_dir = uds_proxy_path.parent.resolve()
            _bind_oci(sock_dir, "rw", "proxy")
            bridge_py = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable
            inner_args = [bridge_py, str(bridge_script), str(uds_proxy_path.resolve()), "--", *inner_args]
            net_flags = ["--network=none", "--host-uds=open"]
        elif network_policy in ("allowlist", "monitored") and tcp_proxy_port is not None:
            net_flags = ["--network=host"]
            proxy_url = f"http://127.0.0.1:{tcp_proxy_port}"
            for pk in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
                eff_env[pk] = proxy_url

        # Sort bind mounts parent-before-child so deeper RW mounts are never shadowed
        oci_mounts.sort(key=lambda m: len(Path(m["destination"]).parts))

        spec: dict[str, Any] = {
            "ociVersion": "1.0.2",
            "process": {
                "terminal": False,
                "user": {"uid": 0, "gid": 0},
                "args": inner_args,
                "env": [f"{k}={v}" for k, v in sorted(eff_env.items())],
                "cwd": str(cwd.resolve()),
            },
            "root": {"path": "rootfs", "readonly": True},
            "hostname": "agent-hub-microvm",
            "mounts": oci_mounts,
            "linux": {
                "namespaces": [{"type": "pid"}, {"type": "mount"}, {"type": "ipc"}, {"type": "uts"}],
            },
        }
        (bundle / "config.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
        cid = f"ah-{run_dir.name}-{secrets.token_hex(3)}"
        cmd = [
            runsc_bin,
            "--root",
            str(state_dir),
            "--rootless",
            f"--platform={gvisor_platform}",
            *net_flags,
            "run",
            "--bundle",
            str(bundle),
            cid,
        ]
        plat_desc = "Hardware KVM Sentry guest kernel (/dev/kvm)" if gvisor_platform == "kvm" else "gVisor Systrap user-space kernel"
        net_desc = (
            "hard zero-network (--network=none)"
            if network_policy == "none"
            else "hard --network=none + UDS allowlist proxy"
            if "--host-uds=open" in net_flags
            else "allowlist TCP proxy"
        )
        notes.append(f"Tier-4 gVisor MicroVM active ({plat_desc}, read-only rootfs, {net_desc}).")
        return cmd, mounts, notes

    if backend == "firecracker":
        fc_bin = shutil.which("firecracker") or "firecracker"
        kernel_p = Path(os.environ.get("AGENT_HUB_FIRECRACKER_KERNEL", "")).expanduser()
        rootfs_p = Path(os.environ.get("AGENT_HUB_FIRECRACKER_ROOTFS", "")).expanduser()
        if not kernel_p.is_file() or not rootfs_p.is_file():
            raise RuntimeError(
                "Firecracker MicroVM requires AGENT_HUB_FIRECRACKER_KERNEL and AGENT_HUB_FIRECRACKER_ROOTFS to exist."
            )
        run_dir.mkdir(parents=True, exist_ok=True)
        # Stage command specification file for guest init agent to execute
        cmd_spec_path = (run_dir / "microvm_cmd.json").resolve()
        cmd_spec_path.write_text(
            json.dumps({"cwd": str(cwd.resolve()), "argv": argv, "env_keys": sorted(child_env.keys())}, indent=2),
            encoding="utf-8",
        )
        vm_cfg = build_firecracker_vm_config(
            kernel_path=kernel_p,
            rootfs_path=rootfs_p,
            workspace_img_path=None,
            vsock_uds_path=uds_proxy_path if network_policy != "none" else None,
            network_policy=network_policy,
        )
        cfg_path = (run_dir / "firecracker-config.json").resolve()
        cfg_path.write_text(json.dumps(vm_cfg, indent=2), encoding="utf-8")
        mounts.append({"path": str(rootfs_p.resolve()), "mode": "ro", "role": "microvm_rootfs"})
        mounts.append({"path": str(cwd.resolve()), "mode": "rw", "role": "worktree" if worktree_path else "target"})
        notes.append(
            f"Tier-4 Firecracker KVM MicroVM active (separate guest kernel, 2 vCPU / 1024 MiB RAM, config={cfg_path.name})."
        )
        return [fc_bin, "--no-api", "--config-file", str(cfg_path)], mounts, notes

    if backend == "lima":
        lima_bin = shutil.which("limactl") or "limactl"
        instance = os.environ.get("AGENT_HUB_LIMA_INSTANCE", "agent-hub-vm").strip() or "agent-hub-vm"
        cmd: list[str] = [lima_bin, "shell", "--workdir", str(cwd.resolve()), instance, "--", "env"]
        for k, v in sorted(child_env.items()):
            if k in ("HOME", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                continue
            cmd.append(f"{k}={v}")
        if network_policy in ("allowlist", "monitored") and tcp_proxy_port is not None:
            proxy_url = f"http://host.lima.internal:{tcp_proxy_port}"
            for pk in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                cmd.append(f"{pk}={proxy_url}")
        cmd.extend(argv)
        mounts.append({"path": str(cwd.resolve()), "mode": "rw", "role": "worktree" if worktree_path else "target"})
        mounts.append({"path": str(artifact_dir.resolve()), "mode": "rw", "role": "artifact"})
        notes.append(f"Tier-4 Lima MicroVM active (instance='{instance}', isolated guest Linux kernel).")
        return cmd, mounts, notes

    if backend in ("kata", "gvisor"):
        docker_bin = shutil.which("docker") or "docker"
        image = (container_image or os.environ.get("AGENT_HUB_SANDBOX_IMAGE", "")).strip()
        if not image:
            raise RuntimeError(
                f"Tier-4 '{backend}' sandbox requires AGENT_HUB_SANDBOX_IMAGE=<image> to be configured."
            )
        oci_runtime = "kata" if backend == "kata" else "runsc"
        cmd = [
            docker_bin,
            "run",
            "--rm",
            "--init",
            f"--runtime={oci_runtime}",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--read-only",
            "--memory=2g",
            "--cpus=2",
            "--pids-limit=256",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=512m",
            "--tmpfs",
            "/home/sandbox:rw,nosuid,nodev,size=64m",
        ]
        seen: set[str] = set()

        def _bind(p: Path, mode: str, role: str) -> None:
            rp = str(p.resolve())
            if rp in seen or not p.exists():
                return
            seen.add(rp)
            cmd.extend(["-v", f"{rp}:{rp}:{mode}"])
            mounts.append({"path": rp, "mode": mode, "role": role})

        _bind(cwd, "rw", "worktree" if (worktree_path and cwd == worktree_path) else "target")
        if worktree_path is not None and worktree_path.resolve() != cwd.resolve():
            _bind(worktree_path, "rw", "worktree")
        _bind(artifact_dir, "rw", "artifact")
        for ro_d in extra_ro_dirs:
            _bind(ro_d, "ro", "skill")
        for rw_d in extra_rw_dirs or []:
            _bind(rw_d, "rw", "agent_state")

        if network_policy == "none":
            cmd.append("--network=none")
        elif network_policy in ("allowlist", "monitored") and tcp_proxy_port is not None:
            cmd.extend(["--add-host=host.docker.internal:host-gateway"])
            proxy_url = f"http://host.docker.internal:{tcp_proxy_port}"
            for pk in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
                cmd.extend(["-e", f"{pk}={proxy_url}"])
            cmd.extend(["-e", "NO_PROXY=127.0.0.1,localhost,host.docker.internal"])

        for k, v in sorted(child_env.items()):
            if k in ("HOME", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
                continue
            cmd.extend(["-e", f"{k}={v}"])
        cmd.extend(["-e", "HOME=/home/sandbox", "-w", str(cwd.resolve()), image, *argv])
        label = "Kata Containers KVM MicroVM" if backend == "kata" else "gVisor (runsc) User-Space Kernel"
        notes.append(f"Tier-4 {label} sandbox active (--runtime={oci_runtime}, 2 vCPU / 2 GiB RAM cap).")
        return cmd, mounts, notes

    raise RuntimeError(f"Unsupported Tier-4 MicroVM backend: {backend}")


GVISOR_APPARMOR_PROFILE = """abi <abi/4.0>,
include <tunables/global>

profile runsc /{usr/bin,home/*/.local/bin}/runsc flags=(unconfined) {
  userns,
  include if exists <local/runsc>
}
"""


def gvisor_apparmor_shell_snippet() -> str:
    return (
        "sudo tee /etc/apparmor.d/runsc >/dev/null <<'EOF'\n"
        + GVISOR_APPARMOR_PROFILE.strip()
        + "\nEOF\nsudo apparmor_parser -r /etc/apparmor.d/runsc"
    )


def can_gui_enable_gvisor() -> bool:
    """Return True if Linux desktop Polkit (`pkexec`) and `apparmor_parser` are available."""
    if platform.system().lower() != "linux":
        return False
    has_pkexec = bool(shutil.which("pkexec"))
    has_parser = bool(shutil.which("apparmor_parser") or Path("/usr/sbin/apparmor_parser").is_file())
    has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return has_pkexec and has_parser and has_display


def list_local_container_images(runtime: str | None = None) -> list[str]:
    """Return locally available Docker/Podman image tags for the UI Tier-3 sandbox picker."""
    rt = runtime or ("docker" if shutil.which("docker") else ("podman" if shutil.which("podman") else None))
    if not rt:
        return []
    try:
        res = subprocess.run(
            [rt, "images", "--format", "{{.Repository}}:{{.Tag}}"],
            capture_output=True,
            text=True,
            timeout=4.0,
            check=False,
        )
        if res.returncode != 0:
            return []
        images: list[str] = []
        for line in res.stdout.splitlines():
            tag = line.strip()
            if tag and "<none>" not in tag and tag not in images:
                images.append(tag)
        return images[:40]
    except Exception:
        return []


def ensure_runsc_installed() -> str:
    """Ensure `runsc` is available on PATH or in `~/.local/bin/runsc` (downloads Ubuntu pkg without root if needed)."""
    existing = _find_runsc()
    if existing:
        return existing
    if platform.system().lower() != "linux":
        raise RuntimeError("gVisor `runsc` is supported on Linux hosts only.")
    apt_get = shutil.which("apt-get")
    dpkg_deb = shutil.which("dpkg-deb")
    if not apt_get or not dpkg_deb:
        raise RuntimeError("`runsc` not found and apt-get/dpkg-deb unavailable for automatic download.")

    import tempfile

    with tempfile.TemporaryDirectory(prefix="agent_hub_runsc_") as td:
        td_path = Path(td)
        dl = subprocess.run(
            [apt_get, "download", "runsc"],
            cwd=str(td_path),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if dl.returncode != 0:
            raise RuntimeError(f"Failed to download runsc package: {dl.stderr.strip() or dl.stdout.strip()}")
        debs = list(td_path.glob("runsc_*.deb"))
        if not debs:
            raise RuntimeError("apt-get download did not produce a runsc .deb archive.")
        ext_dir = td_path / "extracted"
        ext_dir.mkdir()
        ex = subprocess.run(
            [dpkg_deb, "-x", str(debs[0]), str(ext_dir)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if ex.returncode != 0:
            raise RuntimeError(f"Failed to extract runsc archive: {ex.stderr.strip()}")
        bin_src = ext_dir / "usr" / "bin" / "runsc"
        if not bin_src.is_file():
            raise RuntimeError("Extracted runsc package did not contain /usr/bin/runsc.")
        dest = Path.home() / ".local" / "bin" / "runsc"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bin_src, dest)
        os.chmod(dest, 0o755)
        return str(dest)


def enable_gvisor_via_pkexec() -> dict[str, Any]:
    """Ensure `runsc` is installed and authorize `/etc/apparmor.d/runsc` via native OS Polkit GUI prompt."""
    runsc_bin = ensure_runsc_installed()
    kvm_ok = Path("/dev/kvm").exists() and os.access("/dev/kvm", os.R_OK | os.W_OK)
    gvisor_plat = "kvm" if kvm_ok else "systrap"
    already_ok, probe_err = _probe_runsc(runsc_bin, gvisor_plat)
    if already_ok:
        return {
            "enabled": True,
            "backend": f"gvisor-{gvisor_plat}",
            "runsc_path": runsc_bin,
            "message": f"Tier-4 gVisor ({gvisor_plat}) is already active and ready.",
        }

    pkexec_bin = shutil.which("pkexec")
    parser_bin = shutil.which("apparmor_parser") or (
        "/usr/sbin/apparmor_parser" if Path("/usr/sbin/apparmor_parser").is_file() else None
    )
    if not pkexec_bin or not parser_bin:
        raise RuntimeError(
            "Native OS Polkit (`pkexec`) or `apparmor_parser` is unavailable in this session. "
            "Use the Copy Command button to authorize /etc/apparmor.d/runsc manually."
        )

    import tempfile

    with tempfile.NamedTemporaryFile(
        "w", prefix="agent_hub_runsc_setup_", suffix=".py", delete=False, encoding="utf-8"
    ) as sf:
        sf.write(
            "import os, shutil, subprocess, sys\n"
            "src, dst, parser = sys.argv[1], '/etc/apparmor.d/runsc', sys.argv[2]\n"
            "shutil.copyfile(src, dst)\n"
            "os.chmod(dst, 0o644)\n"
            "raise SystemExit(subprocess.run([parser, '-r', dst], check=False).returncode)\n"
        )
        helper_script = Path(sf.name)
    with tempfile.NamedTemporaryFile(
        "w", prefix="agent_hub_runsc_aa_", suffix=".profile", delete=False, encoding="utf-8"
    ) as tf:
        tf.write(GVISOR_APPARMOR_PROFILE)
        tmp_profile = Path(tf.name)
    try:
        os.chmod(tmp_profile, 0o644)
        os.chmod(helper_script, 0o644)
        # Single atomic Polkit prompt using discrete argv (zero sh -c)
        py_bin = "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable
        res = subprocess.run(
            [pkexec_bin, py_bin, str(helper_script), str(tmp_profile), parser_bin],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if res.returncode != 0:
            err_msg = (res.stderr or res.stdout or "").strip()
            if res.returncode in (126, 127) or "dismissed" in err_msg.lower():
                raise RuntimeError("OS authentication dialog was cancelled.")
            raise RuntimeError(f"AppArmor authorization failed (exit {res.returncode}): {err_msg or probe_err}")
    finally:
        for p_tmp in (tmp_profile, helper_script):
            try:
                p_tmp.unlink(missing_ok=True)
            except OSError:
                pass

    now_ok, err2 = _probe_runsc(runsc_bin, gvisor_plat)
    if not now_ok:
        raise RuntimeError(f"Profile installed, but runsc probe still failed: {err2}")
    return {
        "enabled": True,
        "backend": f"gvisor-{gvisor_plat}",
        "runsc_path": runsc_bin,
        "message": f"Tier-4 MicroVM (gvisor-{gvisor_plat}) authorized and active!",
    }
