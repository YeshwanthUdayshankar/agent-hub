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
from agent_hub.scanner import scan_workspace
from agent_hub.server import create_app

app = typer.Typer(
    name="agent-hub",
    help="Local-first multi-repo control plane UI for AI agents, skills, and CLI engines.",
    no_args_is_help=True,
)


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
    )
    if no_watch:
        cfg.watch_filesystem = False
    typer.echo(f"Agent Hub v{__version__} listening on http://{cfg.host}:{cfg.port}")
    typer.echo(f"Scanning roots: {', '.join(str(r) for r in cfg.roots)}")
    fastapi_app = create_app(cfg)
    uvicorn.run(fastapi_app, host=cfg.host, port=cfg.port, log_level="info")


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
) -> None:
    """Check environment, detected coding CLIs, and local Langfuse connectivity."""
    cfg = load_config(roots=root if root else None, ensure_dirs=False)
    typer.echo(f"Agent Hub v{__version__}")
    typer.echo(f"Config dir : {cfg.config_dir}")
    typer.echo(f"Data dir   : {cfg.data_dir}")
    typer.echo(f"Roots      : {', '.join(str(r) for r in cfg.roots)}")
    typer.echo("\nCoding Agent CLIs:")
    for r in detect_coding_clis(cfg):
        status = f"FOUND ({r.executable})" if r.available else "not found"
        ver = f" — {r.version}" if r.version else ""
        typer.echo(f"  - {r.id:10s}: {status}{ver}")
    lf_ok = asyncio.run(check_langfuse_reachable(cfg.langfuse_base_url))
    typer.echo(
        f"\nLangfuse   : {cfg.langfuse_base_url} ({'reachable' if lf_ok else 'not reachable'})"
    )


if __name__ == "__main__":
    app()
