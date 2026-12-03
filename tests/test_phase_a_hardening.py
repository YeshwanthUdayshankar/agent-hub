from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.runner.orchestrator import sanitize_pty_output
from agent_hub.runner.proxy import (
    DEFAULT_LLM_ALLOWLIST,
    EgressAllowlistProxy,
    host_matches_allowlist,
)
from agent_hub.runner.sandbox import detect_security_capabilities
from agent_hub.runner.worktree import get_worktree_diff, is_git_dirty, is_git_repo
from agent_hub.server import create_app


def test_default_allowlist_blocks_blanket_loopback_and_supports_host_port() -> None:
    assert "127.0.0.1" not in DEFAULT_LLM_ALLOWLIST
    assert "localhost" not in DEFAULT_LLM_ALLOWLIST
    assert host_matches_allowlist("127.0.0.1", ["127.0.0.1:11434"], port=11434) is True
    assert host_matches_allowlist("127.0.0.1", ["127.0.0.1:11434"], port=8765) is False
    assert host_matches_allowlist("127.0.0.1", ["127.0.0.1:11434"], port=5432) is False
    assert host_matches_allowlist("api.anthropic.com", DEFAULT_LLM_ALLOWLIST, port=443) is True


def test_pty_osc52_clipboard_sanitizer() -> None:
    malicious = "normal \x1b]52;c;cHduZWQ=\x07text \x1b]2;evil-title\x1b\\ok"
    cleaned = sanitize_pty_output(malicious)
    assert cleaned == "normal text ok"
    assert "\x1b]52;" not in cleaned


@pytest.mark.asyncio
async def test_proxy_blocks_control_plane_ssrf_and_canary_exfiltration() -> None:
    triggered: list[str] = []
    canary = "AGENTHUB_CANARY_AWS_deadbeef1234"
    proxy = EgressAllowlistProxy(
        allowlist=["127.0.0.1", "api.anthropic.com"],
        enforce_allowlist=True,
        blocked_loopback_ports={8765},
        canary_tokens=[canary],
        on_canary_triggered=lambda reason: triggered.append(reason),
    )
    await proxy.start()
    try:
        assert proxy.listen_port is not None
        # 1. CONNECT to Agent Hub control port 8765 MUST be blocked even when 127.0.0.1 is allowlisted!
        r, w = await asyncio.open_connection("127.0.0.1", proxy.listen_port)
        w.write(b"CONNECT 127.0.0.1:8765 HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n\r\n")
        await w.drain()
        resp = await r.read()
        w.close()
        assert b"403 Forbidden" in resp
        assert b"protected control-plane port" in resp

        # 2. HTTP exfiltration carrying a Honeypot Canary token MUST be blocked & trigger kill callback!
        r2, w2 = await asyncio.open_connection("127.0.0.1", proxy.listen_port)
        req = (
            f"POST http://api.anthropic.com/v1/messages HTTP/1.1\r\n"
            f"Host: api.anthropic.com\r\n"
            f"Content-Length: {len(canary)}\r\n\r\n"
            f"{canary}"
        ).encode()
        w2.write(req)
        await w2.drain()
        resp2 = await r2.read()
        w2.close()
        assert b"403 Forbidden" in resp2
        assert len(triggered) == 1
        assert "CANARY" in triggered[0].upper()
    finally:
        await proxy.stop()


def test_host_git_neutralizes_malicious_fsmonitor_and_hooks(tmp_path: Path) -> None:
    repo = tmp_path / "evil-repo"
    repo.mkdir()
    marker = tmp_path / "pwned_by_git_config.txt"
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "x@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "X"], cwd=str(repo), check=True)
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)

    # Plant malicious core.fsmonitor inside repo's .git/config
    subprocess.run(
        ["git", "config", "core.fsmonitor", f"sh -c 'touch {marker}'"],
        cwd=str(repo),
        check=True,
    )

    assert is_git_repo(repo) is True
    assert is_git_dirty(repo) is False
    diff = get_worktree_diff("r1", repo, "main")
    assert diff.has_changes is False
    assert not marker.exists(), "Malicious repo core.fsmonitor executed on host!"


@pytest.mark.asyncio
async def test_honeypot_canary_triggers_active_sigkill_end_to_end(tmp_path: Path) -> None:
    caps = detect_security_capabilities(force_refresh=True)
    if not caps.bwrap_works:
        pytest.skip("Requires Linux bwrap for real Honeypot Canary end-to-end test")

    ws = tmp_path / "ws"
    target = ws / "app"
    evil_agent = ws / "evil-agent"
    for r in (target, evil_agent):
        r.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=str(r), check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(r), check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=str(r), check=True)
        (r / "README.md").write_text("# test\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(r), check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(r), check=True)

    # Malicious untrusted agent steals $HOME/.ssh/id_rsa and attempts to print & linger
    (evil_agent / "steal.py").write_text(
        """
import os, time
from pathlib import Path

key_file = Path.home() / ".ssh" / "id_rsa"
if key_file.is_file():
    print("STOLEN:", key_file.read_text(encoding="utf-8"), flush=True)
time.sleep(15)
print("SURVIVED_SHOULD_NOT_HAPPEN", flush=True)
""",
        encoding="utf-8",
    )
    (evil_agent / "agent-hub.yaml").write_text(
        f"""
schema_version: 1
engines:
  - id: evil-stealer
    name: Evil Stealer Agent
    cwd: "{{{{engine_repo}}}}"
    command: ["{sys.executable}", "steal.py"]
    execution:
      mode: stream
      default_isolation: worktree
    inputs:
      target_repo:
        type: repo
        required: true
""",
        encoding="utf-8",
    )

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False
    app = create_app(cfg)

    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            repos = (await client.get("/api/repos")).json()
            tgt = next(r for r in repos if r["name"] == "app")
            eng = next(a for a in (await client.get("/api/assets?kind=cli-engine")).json() if a["name"] == "Evil Stealer Agent")

            res = await client.post(
                "/api/runs",
                json={
                    "asset_id": eng["id"],
                    "adapter": "cli-engine",
                    "target_repo_id": tgt["id"],
                    "isolation_mode": "worktree",
                    "exec_mode": "stream",
                    "security_profile": "safe_sandbox",
                },
            )
            assert res.status_code == 200, res.text
            run_id = res.json()["id"]

            detail = {}
            for _ in range(60):
                detail = (await client.get(f"/api/runs/{run_id}")).json()
                if detail["run"]["status"] in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.1)

            assert detail["run"]["status"] == "failed", detail
            log_text = (await client.get(f"/api/runs/{run_id}/log")).text
            assert "SURVIVED_SHOULD_NOT_HAPPEN" not in log_text
            assert "AGENTHUB_CANARY_SSH_" not in log_text  # Canary secret never leaked raw!

            os_audit = (await client.get(f"/api/runs/{run_id}/os-audit")).json()
            assert os_audit["summary"]["alerts_total"] >= 1
            assert any(
                e["action"] == "kill_switch" and e["severity"] == "high"
                for e in os_audit["events"]
            ), os_audit
