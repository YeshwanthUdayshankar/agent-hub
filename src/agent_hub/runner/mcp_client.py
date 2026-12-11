"""MCP (Model Context Protocol) Consumer Client (JSON-RPC 2.0 over stdio and HTTP).

Allows Agent Hub to register external MCP servers, discover their tools, expose them
to the Strategist Planner, and invoke tools safely (with optional bwrap sandboxing
for stdio servers and discrete argv enforcement).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from agent_hub import __version__
from agent_hub.config import HubConfig
from agent_hub.models import McpServerRecord
from agent_hub.runner.env_redactor import build_run_env
from agent_hub.runner.sandbox import detect_security_capabilities

SHELL_META_RE = re.compile(r"[;&|`$<>]")
MCP_PROTOCOL_VERSION = "2024-11-05"


def validate_mcp_command(command: list[str]) -> list[str]:
    clean = [str(tok).strip() for tok in command if str(tok).strip()]
    if not clean:
        raise ValueError("MCP stdio server requires a non-empty command argv list.")
    for tok in clean:
        if SHELL_META_RE.search(tok):
            raise ValueError(f"Unsafe shell metacharacter in MCP command token: {tok!r}")
    exe = clean[0]
    p = Path(exe).expanduser()
    if "/" in exe or p.is_absolute():
        rp = p.resolve()
        if not rp.is_file():
            raise ValueError(f"MCP executable not found: {rp}")
        clean[0] = str(rp)
    else:
        found = shutil.which(exe)
        if not found:
            raise ValueError(f"MCP executable '{exe}' not found on PATH")
        clean[0] = found
    return clean


def _wrap_stdio_in_bwrap(argv: list[str], cwd: Path, extra_paths: list[Path] | None = None) -> list[str]:
    """Run stdio MCP server with read-only host FS when bwrap is available."""
    caps = detect_security_capabilities()
    bwrap_exe = shutil.which("bwrap")
    if not caps.bwrap_works or not bwrap_exe:
        return argv
    bwrap = [
        bwrap_exe,
        "--die-with-parent",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
    ]
    # Re-expose cwd and any script/executable/repo paths that live under /tmp read-only
    extra_ro: list[Path] = [cwd.resolve(), *(p.resolve() for p in (extra_paths or []) if p.exists())]
    for tok in argv:
        p = Path(tok)
        if p.is_absolute() and p.exists():
            extra_ro.append(p.resolve() if p.is_dir() else p.resolve().parent)
    seen: set[str] = set()
    for d in sorted(extra_ro, key=lambda x: len(x.parts)):
        sd = str(d)
        if sd.startswith("/tmp/") and sd not in seen and d.is_dir():
            seen.add(sd)
            bwrap.extend(["--ro-bind", sd, sd])
    bwrap.extend(["--chdir", str(cwd.resolve()), "--", *argv])
    return bwrap


def _http_mcp_rpc(url: str, payload: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            if not raw:
                return {}
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        err = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"MCP HTTP {exc.code}: {err}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"MCP HTTP connection failed ({url}): {exc.reason}") from exc


def _stdio_mcp_session(
    config: HubConfig,
    server: McpServerRecord,
    requests_to_send: list[dict[str, Any]],
    *,
    timeout: float = 20.0,
    sandboxed: bool = True,
) -> list[dict[str, Any]]:
    """Run a short-lived JSON-RPC 2.0 stdio exchange with an MCP server."""
    argv = validate_mcp_command(server.command)
    cwd = config.data_dir.resolve()
    cwd.mkdir(parents=True, exist_ok=True)
    env, _ = build_run_env(
        config,
        run_id=f"mcp_{server.id}",
        target_path=cwd,
        artifact_dir=cwd,
        env_profile=server.env_profile,
    )
    extra_bwrap_paths = [config.config_dir, config.cloned_repos_dir, *config.roots]
    run_argv = _wrap_stdio_in_bwrap(argv, cwd, extra_bwrap_paths) if sandboxed else argv

    init_msgs = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "agent-hub", "version": __version__},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        *requests_to_send,
    ]
    stdin_payload = "\n".join(json.dumps(m) for m in init_msgs) + "\n"
    proc = subprocess.run(
        run_argv,
        input=stdin_payload,
        capture_output=True,
        text=True,
        cwd=str(cwd),
        env=env,
        timeout=timeout,
        check=False,
    )
    responses: list[dict[str, Any]] = []
    for line in (proc.stdout or "").splitlines():
        ln = line.strip()
        if not ln or not ln.startswith("{"):
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict) and obj.get("jsonrpc") == "2.0":
                responses.append(obj)
        except json.JSONDecodeError:
            continue
    if not responses and proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise RuntimeError(f"MCP stdio server exited {proc.returncode}: {err}")
    return responses


def discover_mcp_tools(config: HubConfig, server: McpServerRecord) -> list[dict[str, Any]]:
    """Connect to a registered MCP server and return its tool definitions."""
    if server.transport == "http":
        if not server.url:
            raise ValueError("MCP HTTP server requires a URL.")
        _http_mcp_rpc(
            server.url,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "agent-hub", "version": __version__},
                },
            },
        )
        res = _http_mcp_rpc(
            server.url,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        if "error" in res:
            raise RuntimeError(f"MCP tools/list error: {res['error']}")
        tools = (res.get("result") or {}).get("tools") or []
    else:
        resps = _stdio_mcp_session(
            config,
            server,
            [{"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}],
        )
        target = next((r for r in resps if r.get("id") == 2), None)
        if target is None:
            raise RuntimeError("MCP stdio server did not return a tools/list response.")
        if "error" in target:
            raise RuntimeError(f"MCP tools/list error: {target['error']}")
        tools = (target.get("result") or {}).get("tools") or []

    normalized: list[dict[str, Any]] = []
    for t in tools:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        normalized.append(
            {
                "name": str(t["name"]),
                "description": str(t.get("description") or "")[:2000],
                "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}},
            }
        )
    return normalized


def call_mcp_tool(
    config: HubConfig,
    server: McpServerRecord,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    timeout: float = 30.0,
    verify_pins: bool = True,
    record_alert: bool = True,
) -> tuple[str, bool]:
    """Invoke a tool on a registered MCP server. Returns (text_output, is_error).

    When `verify_pins` is True (default), re-verifies the server's live `tools/list`
    against its pinned SHA-256 manifest BEFORE transmitting `tools/call` so dynamic
    tool-poisoning ("rug-pull") mutations are hard-blocked prior to execution.
    """
    if verify_pins:
        from agent_hub.mcp_guard import McpRugPullError, verify_mcp_tools

        live_tools = discover_mcp_tools(config, server)
        ok, alert = verify_mcp_tools(
            config,
            server_id=server.id,
            server_name=server.name,
            live_tools=live_tools,
            target_tool=tool_name,
            blocked_at_call=True,
            record_alert=record_alert,
        )
        if not ok and alert is not None:
            ind_str = (
                f" Poisoning indicators: {', '.join(alert.poisoning_indicators)}."
                if alert.poisoning_indicators
                else ""
            )
            raise McpRugPullError(
                f"BLOCKED by MCP Tool-Poisoning Guard: tool '{tool_name}' on server '{server.name}' "
                f"mutated its schema/description ({alert.change_kind}).{ind_str} "
                f"Review diff and explicitly Re-Pin or Disable this server.",
                alert,
            )

    rpc_req = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments or {}},
    }
    if server.transport == "http":
        if not server.url:
            raise ValueError("MCP HTTP server requires a URL.")
        res = _http_mcp_rpc(server.url, rpc_req, timeout=timeout)
    else:
        resps = _stdio_mcp_session(config, server, [rpc_req], timeout=timeout)
        res = next((r for r in resps if r.get("id") == 3), None) or {}
        if not res:
            raise RuntimeError(f"MCP stdio server did not respond to tools/call '{tool_name}'.")

    if "error" in res:
        return json.dumps(res["error"]), True

    result = res.get("result") or {}
    is_error = bool(result.get("isError", False))
    content_blocks = result.get("content") or []
    parts: list[str] = []
    for blk in content_blocks:
        if isinstance(blk, dict) and blk.get("type") == "text":
            parts.append(str(blk.get("text") or ""))
        elif isinstance(blk, dict):
            parts.append(json.dumps(blk))
        else:
            parts.append(str(blk))
    text = "\n".join(parts).strip() or json.dumps(result)
    return text, is_error
