from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.runner.env_redactor import SecretRedactor, build_run_env
from agent_hub.server import create_app


def _make_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(path), check=True)
    (path / "hello.txt").write_text("hello world\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=str(path), check=True)


def test_secret_redactor_scrubs_env_and_token_patterns(tmp_path: Path) -> None:
    cfg = load_config(
        roots=[tmp_path],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    prof = cfg.env_profiles_dir / "prod.env"
    prof.write_text("MY_CUSTOM_API_KEY=supersecretvalue999\nPLAIN_FLAG=on\n", encoding="utf-8")

    env, redactor = build_run_env(cfg, run_id="run_test1", env_profile="prod")
    assert env["MY_CUSTOM_API_KEY"] == "supersecretvalue999"
    assert env["AGENT_HUB_RUN_ID"] == "run_test1"

    sample = (
        "Key=supersecretvalue999 "
        "OpenAI=sk-1234567890abcdefghij "
        "GH=ghp_1234567890abcdefghijklmno "
        "Auth=Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    )
    scrubbed = redactor.redact(sample)
    assert "supersecretvalue999" not in scrubbed
    assert "sk-1234567890" not in scrubbed
    assert "ghp_1234567890" not in scrubbed
    assert "eyJhbGciOiJIUzI1Ni" not in scrubbed
    assert "[REDACTED]" in scrubbed

    r2 = SecretRedactor(["short"])
    assert r2.redact("short") == "short"


def test_coding_cli_auto_approve_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_hub.models import RunRequest
    from agent_hub.runner import adapters

    cfg = load_config(
        roots=[tmp_path],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    monkeypatch.setattr(adapters.shutil, "which", lambda b: f"/usr/bin/{b}")

    plan_safe = adapters.build_coding_cli_plan(
        cfg, None, [], RunRequest(adapter="coding-cli", runner_cli="agy", prompt="hi"), work_dir=tmp_path
    )
    assert "--dangerously-skip-permissions" not in plan_safe.command_argv

    plan_agy = adapters.build_coding_cli_plan(
        cfg,
        None,
        [],
        RunRequest(adapter="coding-cli", runner_cli="agy", prompt="hi", auto_approve=True),
        work_dir=tmp_path,
    )
    assert "--dangerously-skip-permissions" in plan_agy.command_argv

    plan_gem = adapters.build_coding_cli_plan(
        cfg,
        None,
        [],
        RunRequest(adapter="coding-cli", runner_cli="gemini", prompt="hi", auto_approve=True),
        work_dir=tmp_path,
    )
    assert "--yolo" in plan_gem.command_argv

    plan_pty = adapters.build_coding_cli_plan(
        cfg,
        None,
        [],
        RunRequest(adapter="coding-cli", runner_cli="agy", prompt="audit repo", exec_mode="pty"),
        work_dir=tmp_path,
    )
    assert "-i" in plan_pty.command_argv and any("audit repo" in a for a in plan_pty.command_argv)

    plan_pty_empty = adapters.build_coding_cli_plan(
        cfg,
        None,
        [],
        RunRequest(adapter="coding-cli", runner_cli="agy", prompt="", exec_mode="pty"),
        work_dir=tmp_path,
    )
    assert plan_pty_empty.command_argv == ["/usr/bin/agy"]


@pytest.mark.asyncio
async def test_cli_engine_stream_artifacts_redaction_and_worktree_flow(tmp_path: Path) -> None:
    ws = tmp_path / "projects"
    target_repo = ws / "target-app"
    engine_repo = ws / "demo-engine"
    _make_git_repo(target_repo)
    _make_git_repo(engine_repo)

    # Engine script writes an artifact, prints a secret from env, and edits target repo when asked
    (engine_repo / "run_demo.py").write_text(
        """
import os, sys
from pathlib import Path

mode = sys.argv[1]
target = Path(sys.argv[2])
out_dir = Path(sys.argv[3])
print("Running demo in mode:", mode)
print("Secret leak attempt:", os.environ.get("DEMO_SECRET_TOKEN", ""))
(out_dir / "report.md").write_text("# Report\\nAll good\\n", encoding="utf-8")
if mode == "mutate":
    (target / "hello.txt").write_text("hello mutated world\\n", encoding="utf-8")
    (target / "added.txt").write_text("new file\\n", encoding="utf-8")
""",
        encoding="utf-8",
    )

    (engine_repo / "agent-hub.yaml").write_text(
        f"""
schema_version: 1
engines:
  - id: demo-runner
    name: Demo Runner
    description: Test engine
    cwd: "{{{{engine_repo}}}}"
    command:
      - "{sys.executable}"
      - "run_demo.py"
      - "{{{{inputs.mode}}}}"
      - "{{{{inputs.target_repo}}}}"
      - "{{{{run.artifact_dir}}}}"
    execution:
      mode: stream
      default_isolation: worktree
      mutates_target: true
    inputs:
      target_repo:
        type: repo
        required: true
      mode:
        type: enum
        values: [read, mutate]
        default: mutate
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
    (cfg.env_profiles_dir / "demo.env").write_text("DEMO_SECRET_TOKEN=topsecret_xyz_12345\n", encoding="utf-8")

    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            # Verify CSRF protection rejects forged browser Origin without token
            forged = await client.post(
                "/api/scan",
                headers={"Origin": "http://127.0.0.1:8765"},
            )
            assert forged.status_code == 403

            cross = await client.get(
                "/api/health",
                headers={"Origin": "https://evil.example.com"},
            )
            assert cross.status_code == 403

            # Fetch valid session token
            token = (await client.get("/api/session")).json()["csrf_token"]
            headers = {"Origin": "http://127.0.0.1:8765", "X-Agent-Hub-Token": token}

            repos = (await client.get("/api/repos")).json()
            target = next(r for r in repos if r["name"] == "target-app")
            assets = (await client.get("/api/assets?kind=cli-engine")).json()
            assert len(assets) == 1
            eng = assets[0]

            # Launch run in worktree isolation with env profile
            run_resp = await client.post(
                "/api/runs",
                headers=headers,
                json={
                    "asset_id": eng["id"],
                    "adapter": "cli-engine",
                    "target_repo_id": target["id"],
                    "inputs": {"mode": "mutate"},
                    "isolation_mode": "worktree",
                    "exec_mode": "stream",
                    "env_profile": "demo",
                },
            )
            assert run_resp.status_code == 200, run_resp.text
            run_id = run_resp.json()["id"]

            # Wait for completion
            for _ in range(50):
                detail = (await client.get(f"/api/runs/{run_id}")).json()
                if detail["run"]["status"] in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.1)

            assert detail["run"]["status"] == "succeeded"
            assert detail["run"]["exit_code"] == 0
            assert any(a["relpath"] == "report.md" for a in detail["artifacts"])

            # Verify secret redaction in persisted log
            log_text = (await client.get(f"/api/runs/{run_id}/log")).text
            assert "topsecret_xyz_12345" not in log_text
            assert "[REDACTED]" in log_text

            # Verify artifact read, single-file download, zip bundle download, and traversal blocked
            art = await client.get(f"/api/runs/{run_id}/artifacts/report.md")
            assert art.status_code == 200 and "# Report" in art.text
            art_dl = await client.get(f"/api/runs/{run_id}/artifacts/report.md?download=1")
            assert art_dl.status_code == 200
            assert "attachment" in art_dl.headers.get("content-disposition", "")
            assert "# Report" in art_dl.text

            import io
            import zipfile

            zip_resp = await client.get(f"/api/runs/{run_id}/artifacts-zip")
            assert zip_resp.status_code == 200
            assert zip_resp.headers.get("content-type") == "application/zip"
            with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
                assert "report.md" in zf.namelist()

            bad_art = await client.get(f"/api/runs/{run_id}/artifacts/../../hub.db")
            assert bad_art.status_code in (403, 404)

            # Verify target repo is UNTOUCHED before applying worktree
            assert (target_repo / "hello.txt").read_text(encoding="utf-8") == "hello world\n"
            assert not (target_repo / "added.txt").exists()

            # Check diff
            diff_resp = (await client.get(f"/api/runs/{run_id}/diff")).json()
            assert diff_resp["has_changes"] is True
            assert "hello mutated world" in diff_resp["diff"]
            assert "added.txt" in diff_resp["diff"]

            # Apply worktree changes back to target repo
            apply_resp = await client.post(f"/api/runs/{run_id}/worktree/apply", headers=headers)
            assert apply_resp.status_code == 200
            assert (target_repo / "hello.txt").read_text(encoding="utf-8") == "hello mutated world\n"
            assert (target_repo / "added.txt").read_text(encoding="utf-8") == "new file\n"

            # Discard worktree cleanly
            disc_resp = await client.post(f"/api/runs/{run_id}/worktree/discard", headers=headers)
            assert disc_resp.status_code == 200


@pytest.mark.asyncio
async def test_pty_interactive_run(tmp_path: Path) -> None:
    ws = tmp_path / "projects"
    repo = ws / "pty-repo"
    _make_git_repo(repo)

    (repo / "hitl.py").write_text(
        'ans = input("Approve? ")\nprint("DECISION=" + ans.strip())\n',
        encoding="utf-8",
    )
    (repo / "agent-hub.yaml").write_text(
        f"""
schema_version: 1
engines:
  - id: hitl-prompt
    name: HITL Prompt
    cwd: "{{{{engine_repo}}}}"
    command: ["{sys.executable}", "hitl.py"]
    execution:
      mode: pty
      default_isolation: direct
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
        orch = app.state.orchestrator
        assets = await app.state.db.list_assets(kind="cli-engine")
        repos = await app.state.db.list_repos()
        from agent_hub.models import RunRequest

        run = await orch.start_run(
            RunRequest(
                asset_id=assets[0].id,
                adapter="cli-engine",
                target_repo_id=repos[0].id,
                exec_mode="pty",
                isolation_mode="direct",
            )
        )
        # Wait for prompt, write interactive approval into PTY
        for _ in range(30):
            if orch.get_active(run.id) and orch.get_active(run.id).master_fd is not None:
                await asyncio.sleep(0.15)
                assert orch.write_pty_input(run.id, "yes\n") is True
                break
            await asyncio.sleep(0.05)

        for _ in range(50):
            cur = await app.state.db.get_run(run.id)
            if cur and cur.status in ("succeeded", "failed"):
                break
            await asyncio.sleep(0.1)

        cur = await app.state.db.get_run(run.id)
        assert cur is not None and cur.status == "succeeded"
        log_text = Path(cur.log_path).read_text(encoding="utf-8")
        assert "DECISION=yes" in log_text


def test_stream_output_formatter_formats_agy_claude_gemini_and_preserves_plain_errors() -> None:
    from agent_hub.runner.stream_formatter import StreamOutputFormatter

    fmt = StreamOutputFormatter()
    chunks = [
        '{"event":"init","conversation_id":"conv-1","init":{"cwd":"/repo","permission_mode":"always-proceed","tools":["a","b"]}}\n',
        '{"event":"step_update","step_update":{"step_index":0,"state":"DONE","step_type":"user_input"}}\n',
        '{"event":"step_update","step_update":{"step_index":2,"state":"ACTIVE","step_type":"tool","tool_name":"run_command","tool_info":{"name":"run_command","parameters":{"CommandLine":"pytest"}}}}\n',
        '{"event":"step_update","step_update":{"step_index":2,"state":"ERROR","step_type":"tool","tool_name":"run_command","duration_seconds":0.42,"tool_info":{"error":"exit status 1","output":"FAILED test_a.py"}}}\n',
        '{"event":"result","result":{"status":"FAILED","duration_seconds":1.25,"num_turns":1,"usage":{"input_tokens":100,"output_tokens":20,"total_tokens":120}}}\n',
        "error: interrupted\n",
    ]
    out = "".join(fmt.feed(c) for c in chunks) + fmt.flush()
    assert "[session] conversation=conv-1" in out
    assert "[tool #2 ▶] run_command" in out
    assert "[tool #2 ✗] run_command (ERROR, 0.42s)" in out
    assert "[error] exit status 1" in out
    assert "FAILED test_a.py" in out
    assert "[result] status=FAILED" in out
    assert "error: interrupted" in out


@pytest.mark.asyncio
async def test_failed_run_records_diagnostics_stderr_and_downloadable_log(tmp_path: Path) -> None:
    ws = tmp_path / "projects"
    repo = ws / "fail-engine"
    _make_git_repo(repo)

    (repo / "boom.py").write_text(
        'import sys\nprint("step 1 starting")\nprint("FatalError: missing config file", file=sys.stderr)\nsys.exit(2)\n',
        encoding="utf-8",
    )
    (repo / "agent-hub.yaml").write_text(
        f"""
schema_version: 1
engines:
  - id: fail-demo
    name: Failing Demo Engine
    cwd: "{{{{engine_repo}}}}"
    command: ["{sys.executable}", "boom.py"]
    execution:
      mode: stream
      default_isolation: direct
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
            token = (await client.get("/api/session")).json()["csrf_token"]
            headers = {"Origin": "http://127.0.0.1:8765", "X-Agent-Hub-Token": token}
            repos = (await client.get("/api/repos")).json()
            eng = (await client.get("/api/assets?kind=cli-engine")).json()[0]

            run_resp = await client.post(
                "/api/runs",
                headers=headers,
                json={
                    "asset_id": eng["id"],
                    "adapter": "cli-engine",
                    "target_repo_id": repos[0]["id"],
                    "isolation_mode": "direct",
                    "exec_mode": "stream",
                },
            )
            assert run_resp.status_code == 200
            run_id = run_resp.json()["id"]

            for _ in range(50):
                detail = (await client.get(f"/api/runs/{run_id}")).json()
                if detail["run"]["status"] in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.1)

            assert detail["run"]["status"] == "failed"
            assert detail["run"]["exit_code"] == 2

            log_resp = await client.get(f"/api/runs/{run_id}/log")
            assert log_resp.status_code == 200
            log_text = log_resp.text
            assert "[agent-hub] Run " in log_text
            assert "[agent-hub] Process started (pid=" in log_text
            assert "step 1 starting" in log_text
            assert "FatalError: missing config file" in log_text
            assert "[agent-hub] Run finished: status=failed | exit_code=2" in log_text
            assert "[agent-hub error] CLI argument / usage error or syntax error (exit 2)" in log_text

            dl_resp = await client.get(f"/api/runs/{run_id}/log?download=1")
            assert dl_resp.status_code == 200
            assert f'filename="{run_id}.log"' in dl_resp.headers.get("content-disposition", "")
            assert "FatalError: missing config file" in dl_resp.text
