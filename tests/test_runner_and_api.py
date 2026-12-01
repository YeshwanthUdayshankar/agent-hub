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

    # Verify streaming ACTIVE text_delta chunks coalesce cleanly into one line and one assistant event
    fmt2 = StreamOutputFormatter()
    stream_chunks = [
        '{"event":"step_update","step_update":{"step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"Hello "}}\n',
        '{"event":"step_update","step_update":{"step_index":1,"state":"ACTIVE","step_type":"agent_response","text_delta":"world"}}\n',
        '{"event":"step_update","step_update":{"step_index":1,"state":"DONE","step_type":"agent_response","text_delta":"!\\n","duration_seconds":0.5,"usage":{"input_tokens":10,"output_tokens":5,"total_tokens":15}}}\n',
    ]
    all_log = []
    all_evs = []
    for c in stream_chunks:
        txt, evs = fmt2.feed_rich(c)
        all_log.append(txt)
        all_evs.extend(evs)
    rem_txt, rem_evs = fmt2.flush_rich()
    all_log.append(rem_txt)
    all_evs.extend(rem_evs)
    joined = "".join(all_log)
    assert "Hello world!\n" in joined
    assistant_evs = [e for e in all_evs if e["kind"] == "assistant"]
    assert len(assistant_evs) == 1
    assert assistant_evs[0]["text"] == "Hello world!"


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


@pytest.mark.asyncio
async def test_cross_repo_skill_multi_turn_context_resume_and_orphan_reconciliation(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "projects"
    skill_repo = ws / "skill-hub"
    target_repo = ws / "app-target"
    _make_git_repo(skill_repo)
    _make_git_repo(target_repo)

    # Create a skill in skill-hub and an instruction file in app-target
    skill_dir = skill_repo / "skills" / "deep-review"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: deep-review\ndescription: Cross-repo code review skill\n---\n\n# Deep Review\nCheck everything.\n",
        encoding="utf-8",
    )
    (target_repo / "AGENTS.md").write_text("# Target Rules\nBe thorough.\n", encoding="utf-8")

    # Create a deterministic mock coding CLI that emits agy-style stream-json and stores session context on disk
    state_dir = tmp_path / "mock_cli_state"
    state_dir.mkdir(parents=True)
    mock_cli = tmp_path / "mock_agy.py"
    mock_cli.write_text(
        f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
if "--version" in args:
    print("mock-agy 1.0.0")
    sys.exit(0)

conv_id = None
prompt = ""
add_dirs = []
i = 0
while i < len(args):
    if args[i] == "--conversation" and i + 1 < len(args):
        conv_id = args[i + 1]
        i += 2
    elif args[i] == "-p" and i + 1 < len(args):
        prompt = args[i + 1]
        i += 2
    elif args[i] == "--add-dir" and i + 1 < len(args):
        add_dirs.append(args[i + 1])
        i += 2
    else:
        i += 1

# Persist mock session state in the run's artifact dir when available: it is RW and stable
# across turns even inside the bwrap Safe Sandbox (where host tmp paths are hidden/RO).
state_dir = Path(os.environ.get("AGENT_HUB_ARTIFACT_DIR") or {str(state_dir)!r}) / ".mock-session"
state_dir.mkdir(parents=True, exist_ok=True)
if conv_id is None:
    conv_id = "conv-mock-ctx-001"
    # Save Turn 1 state + verify --add-dir included skill_dir and artifact_dir
    (state_dir / f"{{conv_id}}.json").write_text(
        json.dumps({{"turn1_prompt": prompt, "add_dirs": add_dirs, "cwd": os.getcwd()}}),
        encoding="utf-8",
    )
    print(json.dumps({{"event": "init", "conversation_id": conv_id, "init": {{"cwd": os.getcwd(), "permission_mode": "always-proceed", "tools": ["run_command", "view_file"]}}}}), flush=True)
    print(json.dumps({{"event": "step_update", "step_update": {{"conversation_id": conv_id, "step_index": 1, "state": "ACTIVE", "step_type": "tool", "tool_name": "view_file", "tool_info": {{"name": "view_file", "parameters": {{"path": "hello.txt"}}}}}}}}), flush=True)
    print(json.dumps({{"event": "step_update", "step_update": {{"conversation_id": conv_id, "step_index": 1, "state": "DONE", "step_type": "tool", "tool_name": "view_file", "duration_seconds": 0.05, "tool_info": {{"name": "view_file", "output": "hello world"}}}}}}), flush=True)
    print(json.dumps({{"event": "step_update", "step_update": {{"conversation_id": conv_id, "step_index": 2, "state": "DONE", "step_type": "agent_response", "text_delta": "I inspected the repo. Which option should I apply: Option A or Option B?", "duration_seconds": 0.12, "usage": {{"input_tokens": 500, "output_tokens": 40, "total_tokens": 540}}}}}}), flush=True)
    print(json.dumps({{"event": "result", "result": {{"conversation_id": conv_id, "status": "SUCCESS", "response": "I inspected the repo. Which option should I apply: Option A or Option B?", "duration_seconds": 0.2, "num_turns": 1, "usage": {{"input_tokens": 500, "output_tokens": 40, "total_tokens": 540}}}}}}), flush=True)
else:
    prev = json.loads((state_dir / f"{{conv_id}}.json").read_text(encoding="utf-8"))
    if "FAIL_NOW" in prompt:
        print(json.dumps({{"event": "init", "conversation_id": conv_id, "init": {{"cwd": os.getcwd(), "permission_mode": "always-proceed", "tools": []}}}}), flush=True)
        print("Error: simulated mid-turn failure", file=sys.stderr, flush=True)
        sys.exit(1)
    # Write worktree change and artifact to prove same worktree + artifact_dir preserved
    Path("review-result.txt").write_text(f"Applied based on reply: {{prompt}}\\n", encoding="utf-8")
    art_dir = os.environ.get("AGENT_HUB_ARTIFACT_DIR")
    if art_dir:
        (Path(art_dir) / "summary.md").write_text(f"# Summary\\nReply={{prompt}}\\n", encoding="utf-8")
    remembered = "deep-review" in prev.get("turn1_prompt", "")
    print(json.dumps({{"event": "init", "conversation_id": conv_id, "init": {{"cwd": os.getcwd(), "permission_mode": "always-proceed", "tools": ["write_to_file"]}}}}), flush=True)
    reply_msg = f"Completed using your input ({{prompt}}). Remembered Turn 1 skill={{remembered}}. AddDirs={{len(prev.get('add_dirs', []))}}."
    print(json.dumps({{"event": "step_update", "step_update": {{"conversation_id": conv_id, "step_index": 3, "state": "DONE", "step_type": "agent_response", "text_delta": reply_msg, "duration_seconds": 0.15, "usage": {{"input_tokens": 700, "output_tokens": 60, "total_tokens": 760}}}}}}), flush=True)
    print(json.dumps({{"event": "result", "result": {{"conversation_id": conv_id, "status": "SUCCESS", "response": reply_msg, "duration_seconds": 0.2, "num_turns": 2, "usage": {{"input_tokens": 700, "output_tokens": 60, "total_tokens": 760}}}}}}), flush=True)
""",
        encoding="utf-8",
    )
    mock_cli.chmod(0o755)

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False
    cfg.runners_config_path.write_text(
        f"""
coding_clis:
  - id: mock-agy
    name: Mock AGY
    binary: "{mock_cli}"
    stream_args: ["--output-format", "stream-json", "-p", "{{{{prompt}}}}"]
    pty_args: ["-i", "{{{{prompt}}}}"]
    auto_approve_args: ["--dangerously-skip-permissions"]
    resume_args: ["--conversation", "{{{{session_id}}}}"]
    add_dir_flag: "--add-dir"
    model_flag: "--model"
    stream_format: "stream-json"
""",
        encoding="utf-8",
    )

    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            token = (await client.get("/api/session")).json()["csrf_token"]
            headers = {"Origin": "http://127.0.0.1:8765", "X-Agent-Hub-Token": token}

            repos = (await client.get("/api/repos")).json()
            target = next(r for r in repos if r["name"] == "app-target")
            skills = (await client.get("/api/assets?kind=skill")).json()
            skill = next(s for s in skills if s["name"] == "deep-review")

            # Turn 1: Run cross-repo skill from skill-hub against app-target in worktree
            r1 = await client.post(
                "/api/runs",
                headers=headers,
                json={
                    "asset_id": skill["id"],
                    "adapter": "coding-cli",
                    "runner_cli": "mock-agy",
                    "target_repo_id": target["id"],
                    "prompt": "Audit app-target and ask me before applying.",
                    "isolation_mode": "worktree",
                    "exec_mode": "stream",
                    "auto_approve": True,
                    "keep_session_open": True,
                },
            )
            assert r1.status_code == 200, r1.text
            run_id = r1.json()["id"]

            for _ in range(50):
                detail = (await client.get(f"/api/runs/{run_id}")).json()
                if detail["run"]["status"] == "awaiting_input":
                    break
                await asyncio.sleep(0.1)

            run_data = detail["run"]
            if run_data["status"] != "awaiting_input":
                log_txt = (await client.get(f"/api/runs/{run_id}/log")).text
                pytest.fail(f"Turn 1 did not await input: {run_data['status']}\n{log_txt[-4000:]}")
            assert run_data["session_id"] == "conv-mock-ctx-001"
            assert run_data["turn_count"] == 1
            assert run_data["total_tokens"] == 540
            assert "Option A or Option B" in (run_data["awaiting_input_prompt"] or "")
            assert "--add-dir" in run_data["command_argv"]

            # Structured events recorded
            events_t1 = (await client.get(f"/api/runs/{run_id}/events")).json()
            kinds = [e["kind"] for e in events_t1]
            assert "user" in kinds
            assert "session" in kinds
            assert "tool_start" in kinds
            assert "tool_end" in kinds
            assert "assistant" in kinds
            assert "result" in kinds

            # Turn 2: Simulate a mid-turn error and confirm error is recorded AND session stays resumable
            r_err = await client.post(
                f"/api/runs/{run_id}/input",
                headers=headers,
                json={"message": "FAIL_NOW", "auto_approve": True},
            )
            assert r_err.status_code == 200
            for _ in range(50):
                detail = (await client.get(f"/api/runs/{run_id}")).json()
                if detail["run"]["status"] == "failed":
                    break
                await asyncio.sleep(0.1)
            assert detail["run"]["status"] == "failed"
            assert detail["run"]["turn_count"] == 2
            assert detail["run"]["session_id"] == "conv-mock-ctx-001"
            log_err = (await client.get(f"/api/runs/{run_id}/log")).text
            assert "Error: simulated mid-turn failure" in log_err

            # Turn 3: Recover from error by replying with real choice -> native context preserved!
            r3 = await client.post(
                f"/api/runs/{run_id}/input",
                headers=headers,
                json={"message": "Use Option B", "auto_approve": True},
            )
            assert r3.status_code == 200
            for _ in range(50):
                detail = (await client.get(f"/api/runs/{run_id}")).json()
                if detail["run"]["status"] == "awaiting_input":
                    break
                await asyncio.sleep(0.1)

            assert detail["run"]["status"] == "awaiting_input"
            assert detail["run"]["turn_count"] == 3
            assert "--conversation" in detail["run"]["command_argv"]
            assert "conv-mock-ctx-001" in detail["run"]["command_argv"]
            log_t3 = (await client.get(f"/api/runs/{run_id}/log")).text
            assert "Remembered Turn 1 skill=True" in log_t3
            assert "Use Option B" in log_t3

            # Verify artifact written in Turn 3 AND worktree diff visible
            assert any(a["relpath"] == "summary.md" for a in detail["artifacts"])
            diff = (await client.get(f"/api/runs/{run_id}/diff")).json()
            assert diff["has_changes"] is True
            assert "review-result.txt" in diff["diff"]

            # Mark session complete
            fin = await client.post(f"/api/runs/{run_id}/finish", headers=headers)
            assert fin.status_code == 200
            assert fin.json()["status"] == "succeeded"

            # Verify orphan reconciliation catches stale running records
            await app.state.db.update_run(run_id, status="running", clear_finished_at=True)
            reconciled = await app.state.orchestrator.reconcile_orphaned_runs()
            assert reconciled == 1
            after_rec = (await client.get(f"/api/runs/{run_id}")).json()["run"]
            assert after_rec["status"] == "cancelled"
            assert "server stopped or restarted" in (await client.get(f"/api/runs/{run_id}/log")).text.lower()


@pytest.mark.asyncio
async def test_first_time_onboarding_and_multi_folder_workspace_management(tmp_path: Path) -> None:
    ws1 = tmp_path / "workspace-one"
    ws2 = tmp_path / "workspace-two"
    _make_git_repo(ws1 / "repo-alpha")
    _make_git_repo(ws2 / "repo-beta")
    skill_dir = ws2 / "repo-beta" / "skills" / "multi-root-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: multi-root-skill\ndescription: Skill inside second monitored root\n---\n\n# Multi Root\n",
        encoding="utf-8",
    )

    # First-time startup with no explicit roots and no config.yaml -> needs_onboarding=True
    cfg = load_config(
        roots=None,
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False
    assert cfg.needs_onboarding is True

    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            health = (await client.get("/api/health")).json()
            assert health["needs_onboarding"] is True

            ws_info = (await client.get("/api/workspace/config")).json()
            assert ws_info["needs_onboarding"] is True

            # Browse local directories under tmp_path
            browsed = (await client.get(f"/api/workspace/browse?path={tmp_path}")).json()
            names = [e["name"] for e in browsed["entries"]]
            assert "workspace-one" in names and "workspace-two" in names

            token = (await client.get("/api/session")).json()["csrf_token"]
            headers = {"Origin": "http://127.0.0.1:8765", "X-Agent-Hub-Token": token}

            # Reject missing directory cleanly
            bad = await client.put(
                "/api/workspace/roots",
                headers=headers,
                json={"roots": [str(tmp_path / "does-not-exist")]},
            )
            assert bad.status_code == 400

            # Save MULTIPLE monitored folders and verify live rescan across both roots
            upd = await client.put(
                "/api/workspace/roots",
                headers=headers,
                json={"roots": [str(ws1), str(ws2)], "include_global_dirs": False},
            )
            assert upd.status_code == 200, upd.text
            body = upd.json()
            assert body["workspace"]["needs_onboarding"] is False
            assert len(body["workspace"]["roots"]) == 2
            assert body["scan"]["repos"] == 2

            repos = (await client.get("/api/repos")).json()
            repo_names = {r["name"] for r in repos}
            assert repo_names == {"repo-alpha", "repo-beta"}

            skills = (await client.get("/api/assets?kind=skill")).json()
            assert any(s["name"] == "multi-root-skill" for s in skills)

            # Verify persistence across restarts via config.yaml
            reloaded = load_config(
                roots=[ws1],
                data_dir=tmp_path / "data",
                config_dir=tmp_path / "cfg",
                prefer_saved_roots=True,
                ensure_dirs=False,
            )
            assert reloaded.needs_onboarding is False
            assert {str(r) for r in reloaded.roots} == {str(ws1.resolve()), str(ws2.resolve())}
