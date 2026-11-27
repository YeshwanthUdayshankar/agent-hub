from __future__ import annotations

import os
import platform
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from agent_hub.config import HubConfig
from agent_hub.models import ServiceStatusInfo

SYSTEMD_UNIT_NAME = "agent-hub.service"
LAUNCHD_LABEL = "com.agent-hub.server"


def _resolve_executable() -> list[str]:
    """Return the most reliable absolute command to launch agent-hub on OS startup."""
    # Prefer the sibling agent-hub entrypoint inside the active virtualenv
    venv_cli = Path(sys.executable).parent / "agent-hub"
    if venv_cli.is_file():
        return [str(venv_cli.resolve())]
    on_path = shutil.which("agent-hub")
    if on_path:
        return [str(Path(on_path).resolve())]
    return [str(Path(sys.executable).resolve()), "-m", "agent_hub.cli"]


def _build_serve_argv(config: HubConfig, *, no_global: bool = False, no_watch: bool = False) -> list[str]:
    argv = _resolve_executable() + ["serve"]
    for root in config.roots:
        argv.extend(["--root", str(root.resolve())])
    for reg in config.registry_dirs:
        default_reg = (config.config_dir / "engines").resolve()
        if reg.resolve() != default_reg:
            argv.extend(["--registry-dir", str(reg.resolve())])
    argv.extend(["--host", config.host, "--port", str(config.port)])
    if no_global or not config.include_global_dirs:
        argv.append("--no-global")
    if no_watch or not config.watch_filesystem:
        argv.append("--no-watch")
    return argv


def _systemd_unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT_NAME


def _launchd_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def render_systemd_unit(
    config: HubConfig,
    *,
    no_global: bool = False,
    no_watch: bool = False,
) -> str:
    argv = _build_serve_argv(config, no_global=no_global, no_watch=no_watch)
    exec_start = " ".join(shlex.quote(arg) for arg in argv)
    env_path = os.environ.get(
        "PATH", "/usr/local/bin:/usr/bin:/bin"
    )
    home_local_bin = str(Path.home() / ".local" / "bin")
    if home_local_bin not in env_path.split(os.pathsep):
        env_path = f"{home_local_bin}{os.pathsep}{env_path}"

    working_dir = str(Path(__file__).resolve().parents[2])
    return (
        "[Unit]\n"
        "Description=Agent Hub — Local Multi-Repo Agent & Skill Control Plane\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={working_dir}\n"
        f"Environment=PATH={env_path}\n"
        f"Environment=AGENT_HUB_CONFIG_DIR={config.config_dir}\n"
        f"Environment=AGENT_HUB_DATA_DIR={config.data_dir}\n"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "TimeoutStopSec=5\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def render_launchd_plist(
    config: HubConfig,
    *,
    no_global: bool = False,
    no_watch: bool = False,
) -> str:
    argv = _build_serve_argv(config, no_global=no_global, no_watch=no_watch)
    args_xml = "\n".join(f"    <string>{a}</string>" for a in argv)
    log_dir = config.data_dir / "logs"
    env_path = os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{LAUNCHD_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
{args_xml}
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>{env_path}</string>
    <key>AGENT_HUB_CONFIG_DIR</key>
    <string>{config.config_dir}</string>
    <key>AGENT_HUB_DATA_DIR</key>
    <string>{config.data_dir}</string>
  </dict>
  <key>StandardOutPath</key>
  <string>{log_dir / "agent-hub.out.log"}</string>
  <key>StandardErrorPath</key>
  <string>{log_dir / "agent-hub.err.log"}</string>
</dict>
</plist>
"""


def render_service_unit(
    config: HubConfig,
    *,
    no_global: bool = False,
    no_watch: bool = False,
) -> tuple[str, Path, str]:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "launchd", _launchd_plist_path(), render_launchd_plist(
            config, no_global=no_global, no_watch=no_watch
        )
    return "systemd", _systemd_unit_path(), render_systemd_unit(
        config, no_global=no_global, no_watch=no_watch
    )


def _run_cmd(args: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=10, check=False)
        out = (proc.stdout or proc.stderr).strip()
        return proc.returncode, out
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def get_service_status() -> ServiceStatusInfo:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        plist = _launchd_plist_path()
        installed = plist.is_file()
        code, _ = _run_cmd(["launchctl", "list", LAUNCHD_LABEL])
        running = code == 0
        return ServiceStatusInfo(
            platform="macos-launchd",
            unit_path=str(plist),
            installed=installed,
            enabled=installed,
            active=running,
            linger_enabled=None,
        )

    unit = _systemd_unit_path()
    installed = unit.is_file()
    enabled = False
    active = False
    linger_enabled: bool | None = None

    if installed and shutil.which("systemctl"):
        c1, out1 = _run_cmd(["systemctl", "--user", "is-enabled", SYSTEMD_UNIT_NAME])
        enabled = c1 == 0 or out1 == "enabled"
        c2, out2 = _run_cmd(["systemctl", "--user", "is-active", SYSTEMD_UNIT_NAME])
        active = c2 == 0 or out2 == "active"

    user = os.environ.get("USER", "")
    if user:
        linger_file = Path("/var/lib/systemd/linger") / user
        linger_enabled = linger_file.is_file()

    return ServiceStatusInfo(
        platform="linux-systemd-user",
        unit_path=str(unit),
        installed=installed,
        enabled=enabled,
        active=active,
        linger_enabled=linger_enabled,
    )


def install_service(
    config: HubConfig,
    *,
    no_global: bool = False,
    no_watch: bool = False,
    start_now: bool = True,
) -> tuple[ServiceStatusInfo, list[str]]:
    backend, unit_path, content = render_service_unit(
        config, no_global=no_global, no_watch=no_watch
    )
    notes: list[str] = []
    unit_path.parent.mkdir(parents=True, exist_ok=True)
    unit_path.write_text(content, encoding="utf-8")

    if backend == "launchd":
        (config.data_dir / "logs").mkdir(parents=True, exist_ok=True)
        _run_cmd(["launchctl", "unload", str(unit_path)])
        if start_now:
            code, out = _run_cmd(["launchctl", "load", "-w", str(unit_path)])
            if code != 0:
                notes.append(f"launchctl load warning: {out}")
    else:
        if shutil.which("systemctl"):
            c1, o1 = _run_cmd(["systemctl", "--user", "daemon-reload"])
            if c1 != 0:
                notes.append(f"systemctl daemon-reload warning: {o1}")
            enable_args = ["systemctl", "--user", "enable"]
            if start_now:
                enable_args.append("--now")
            enable_args.append(SYSTEMD_UNIT_NAME)
            c2, o2 = _run_cmd(enable_args)
            if c2 != 0:
                notes.append(f"systemctl enable warning: {o2}")
        else:
            notes.append("systemctl not found; unit file written without enabling.")

        # Enable boot-time startup even before user desktop login when possible
        user = os.environ.get("USER", "")
        if user and shutil.which("loginctl"):
            linger_file = Path("/var/lib/systemd/linger") / user
            if not linger_file.is_file():
                c3, _ = _run_cmd(["loginctl", "enable-linger", user])
                if c3 != 0:
                    notes.append(
                        f"To start Agent Hub at OS boot before login, run: sudo loginctl enable-linger {user}"
                    )

    return get_service_status(), notes


def uninstall_service() -> tuple[ServiceStatusInfo, list[str]]:
    sys_name = platform.system().lower()
    notes: list[str] = []
    if sys_name == "darwin":
        plist = _launchd_plist_path()
        if plist.is_file():
            _run_cmd(["launchctl", "unload", "-w", str(plist)])
            plist.unlink(missing_ok=True)
        else:
            notes.append("LaunchAgent plist was not installed.")
    else:
        unit = _systemd_unit_path()
        if shutil.which("systemctl"):
            _run_cmd(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT_NAME])
        if unit.is_file():
            unit.unlink(missing_ok=True)
            if shutil.which("systemctl"):
                _run_cmd(["systemctl", "--user", "daemon-reload"])
        else:
            notes.append("systemd user service was not installed.")
    return get_service_status(), notes
