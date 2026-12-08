from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer
import uvicorn

from agent_hub import __version__
from agent_hub.config import load_config
from agent_hub.runner.adapters import detect_coding_clis
from agent_hub.runner.env_redactor import check_langfuse_reachable
from agent_hub.runner.sandbox import detect_security_capabilities
from agent_hub.scanner import scan_workspace
from agent_hub.server import create_app
from agent_hub.service import (
    get_service_status,
    install_service,
    render_service_unit,
    uninstall_service,
)

app = typer.Typer(
    name="agent-hub",
    help="Local-first multi-repo control plane UI for AI agents, skills, and CLI engines.",
    no_args_is_help=True,
)
service_app = typer.Typer(
    name="service",
    help="Install, inspect, or remove the OS autostart user service (systemd / launchd).",
    no_args_is_help=True,
)
app.add_typer(service_app, name="service")


@app.command()
def serve(
    root: list[Path] = typer.Option(
        [],
        "--root",
        "-r",
        help="Workspace root directory to scan (repeatable; defaults to config or current directory).",
    ),
    registry_dir: list[Path] = typer.Option(
        [],
        "--registry-dir",
        help="Additional directory containing central CLI engine YAML manifests.",
    ),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind address (loopback recommended)."),
    port: int = typer.Option(8765, "--port", "-p", help="HTTP port."),
    no_global: bool = typer.Option(
        False, "--no-global", help="Skip scanning ~/.agents, ~/.claude, and ~/.gemini."
    ),
    no_watch: bool = typer.Option(
        False, "--no-watch", help="Disable live filesystem watching (manual Rescan only)."
    ),
    config_file: Path | None = typer.Option(None, "--config", "-c", help="Path to config.yaml."),
) -> None:
    """Start the Agent Hub local web UI & API server."""
    cfg = load_config(
        roots=root if root else None,
        config_file=config_file,
        host=host,
        port=port,
        include_global_dirs=False if no_global else None,
        registry_dirs=registry_dir if registry_dir else None,
        prefer_saved_roots=True,
    )
    if no_watch:
        cfg.watch_filesystem = False
    typer.echo(f"Agent Hub v{__version__} listening on http://{cfg.host}:{cfg.port}")
    typer.echo(f"Scanning roots: {', '.join(str(r) for r in cfg.roots)}")
    fastapi_app = create_app(cfg)
    uvicorn.run(
        fastapi_app,
        host=cfg.host,
        port=cfg.port,
        log_level="info",
        timeout_graceful_shutdown=3,
    )


@app.command()
def scan(
    root: list[Path] = typer.Option([], "--root", "-r", help="Workspace root(s) to scan."),
    registry_dir: list[Path] = typer.Option([], "--registry-dir", help="Additional engine registry dir(s)."),
    no_global: bool = typer.Option(False, "--no-global", help="Skip global agent directories."),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON output."),
) -> None:
    """Scan configured workspaces and print discovered repos, skills, subagents, and engines."""
    cfg = load_config(
        roots=root if root else None,
        include_global_dirs=False if no_global else None,
        registry_dirs=registry_dir if registry_dir else None,
        ensure_dirs=False,
    )
    repos, assets = scan_workspace(cfg)
    if as_json:
        typer.echo(
            json.dumps(
                {
                    "repos": [r.model_dump() for r in repos],
                    "assets": [a.model_dump() for a in assets],
                },
                indent=2,
            )
        )
        return

    typer.echo(f"Discovered {len(repos)} repositories and {len(assets)} assets:")
    by_kind: dict[str, int] = {}
    for a in assets:
        by_kind[a.kind] = by_kind.get(a.kind, 0) + 1
    for kind, count in sorted(by_kind.items()):
        typer.echo(f"  - {kind}: {count}")


@app.command()
def doctor(
    root: list[Path] = typer.Option([], "--root", "-r", help="Workspace root(s) to check."),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON output."),
) -> None:
    """Check environment, detected coding CLIs, and local Langfuse connectivity."""
    cfg = load_config(roots=root if root else None, ensure_dirs=False)
    clis = detect_coding_clis(cfg)
    lf_ok = asyncio.run(check_langfuse_reachable(cfg.langfuse_base_url))
    svc = get_service_status()
    caps = detect_security_capabilities(force_refresh=True)

    if as_json:
        typer.echo(
            json.dumps(
                {
                    "version": __version__,
                    "config_dir": str(cfg.config_dir),
                    "data_dir": str(cfg.data_dir),
                    "roots": [str(r) for r in cfg.roots],
                    "coding_clis": [
                        {
                            "id": r.id,
                            "available": r.available,
                            "executable": r.executable,
                            "version": r.version,
                        }
                        for r in clis
                    ],
                    "langfuse": {
                        "base_url": cfg.langfuse_base_url,
                        "reachable": bool(lf_ok),
                    },
                    "os_service": {
                        "platform": svc.platform,
                        "unit_path": svc.unit_path,
                        "installed": svc.installed,
                        "enabled": svc.enabled,
                        "active": svc.active,
                        "linger_enabled": svc.linger_enabled,
                    },
                    "sandbox": {
                        "recommended_backend": caps.recommended_backend,
                        "platform": caps.platform,
                        "bwrap_works": caps.bwrap_works,
                        "seatbelt_works": caps.seatbelt_works,
                        "container_runtime": caps.container_runtime,
                        "strace_works": caps.strace_works,
                    },
                },
                indent=2,
            )
        )
        return

    typer.echo(f"Agent Hub v{__version__}")
    typer.echo(f"Config dir : {cfg.config_dir}")
    typer.echo(f"Data dir   : {cfg.data_dir}")
    typer.echo(f"Roots      : {', '.join(str(r) for r in cfg.roots)}")
    typer.echo("\nCoding Agent CLIs:")
    for r in clis:
        status = f"FOUND ({r.executable})" if r.available else "not found"
        ver = f" — {r.version}" if r.version else ""
        typer.echo(f"  - {r.id:10s}: {status}{ver}")
    typer.echo(
        f"\nLangfuse   : {cfg.langfuse_base_url} ({'reachable' if lf_ok else 'not reachable'})"
    )
    typer.echo(
        f"OS Service : {svc.platform} — installed={svc.installed}, enabled={svc.enabled}, active={svc.active}"
    )
    typer.echo(
        f"Sandbox    : {caps.recommended_backend} (platform={caps.platform}, "
        f"bwrap={caps.bwrap_works}, seatbelt={caps.seatbelt_works}, "
        f"container={caps.container_runtime or 'none'}, strace={caps.strace_works})"
    )


@app.command()
def mcp(
    server_url: str = typer.Option(
        "http://127.0.0.1:8765/api/mcp",
        "--url",
        help="Local Agent Hub MCP HTTP endpoint URL.",
    ),
) -> None:
    """Run Agent Hub as a stdio MCP server (for Claude Code, agy, Gemini CLI, Cursor)."""
    from agent_hub.mcp_server import run_stdio_bridge

    raise typer.Exit(code=run_stdio_bridge(server_url=server_url))


@service_app.command("install")
def service_install(
    root: list[Path] = typer.Option(
        [],
        "--root",
        "-r",
        help="Workspace root directory to scan on boot (repeatable).",
    ),
    registry_dir: list[Path] = typer.Option([], "--registry-dir", help="Additional engine registry dir(s)."),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind address."),
    port: int = typer.Option(8765, "--port", "-p", help="HTTP port."),
    no_global: bool = typer.Option(False, "--no-global", help="Skip global agent directories."),
    no_watch: bool = typer.Option(False, "--no-watch", help="Disable live filesystem watcher."),
    no_start: bool = typer.Option(False, "--no-start", help="Install & enable without starting immediately."),
) -> None:
    """Install and enable Agent Hub as an OS startup user service (systemd --user / launchd)."""
    cfg = load_config(
        roots=root if root else None,
        host=host,
        port=port,
        include_global_dirs=False if no_global else None,
        registry_dirs=registry_dir if registry_dir else None,
    )
    status, notes = install_service(
        cfg, no_global=no_global, no_watch=no_watch, start_now=not no_start
    )
    typer.echo(f"Platform : {status.platform}")
    typer.echo(f"Unit     : {status.unit_path}")
    typer.echo(f"Installed: {status.installed} | Enabled: {status.enabled} | Active: {status.active}")
    if status.linger_enabled is not None:
        typer.echo(f"Boot linger (starts before login): {status.linger_enabled}")
    for note in notes:
        typer.echo(f"Note: {note}")


@service_app.command("uninstall")
def service_uninstall() -> None:
    """Stop, disable, and remove the OS startup user service."""
    status, notes = uninstall_service()
    typer.echo(f"Removed {status.platform} service ({status.unit_path}).")
    for note in notes:
        typer.echo(f"Note: {note}")


@service_app.command("status")
def service_status() -> None:
    """Show OS startup service installation and runtime status."""
    status = get_service_status()
    typer.echo(f"Platform : {status.platform}")
    typer.echo(f"Unit     : {status.unit_path}")
    typer.echo(f"Installed: {status.installed}")
    typer.echo(f"Enabled  : {status.enabled}")
    typer.echo(f"Active   : {status.active}")
    if status.linger_enabled is not None:
        typer.echo(f"Linger   : {status.linger_enabled}")


@service_app.command("print")
def service_print(
    root: list[Path] = typer.Option([], "--root", "-r", help="Workspace root(s)."),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind address."),
    port: int = typer.Option(8765, "--port", "-p", help="HTTP port."),
    no_global: bool = typer.Option(False, "--no-global", help="Skip global agent directories."),
    no_watch: bool = typer.Option(False, "--no-watch", help="Disable live filesystem watcher."),
) -> None:
    """Print the generated systemd / launchd unit definition without installing it."""
    cfg = load_config(
        roots=root if root else None,
        host=host,
        port=port,
        include_global_dirs=False if no_global else None,
        ensure_dirs=False,
    )
    _, _, content = render_service_unit(cfg, no_global=no_global, no_watch=no_watch)
    typer.echo(content)


if __name__ == "__main__":
    app()
