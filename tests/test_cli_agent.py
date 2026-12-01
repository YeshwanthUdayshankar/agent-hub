from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.runner.sandbox import detect_security_capabilities
from agent_hub.server import create_app


def _make_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.email", "cliagent@example.com"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.name", "CLI Agent Test"], cwd=str(path), check=True)
    (path / "bad.py").write_text("VALUE = 'TODO_FIX_ME'\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(path), check=True)


def _make_tiny_linter(path: Path) -> Path:
    script = path / "tiny_lint.py"
    script.write_text(
        f"""#!{sys.executable}
import sys
from pathlib import Path

args = sys.argv[1:]
if "--version" in args:
    print("tiny-lint 1.2.3")
    sys.exit(0)
if "--help" in args or "-h" in args:
    print("Usage: tiny_lint.py [check]  -- checks for TODO_FIX_ME in bad.py")
    sys.exit(0)

p = Path("bad.py")
if not p.is_file():
    print("OK: no bad.py")
    sys.exit(0)
txt = p.read_text(encoding="utf-8")
if "TODO_FIX_ME" in txt:
    print("LINT_ERR: bad.py:1 found TODO_FIX_ME")
    sys.exit(1)
print("LINT_OK: 0 errors")
sys.exit(0)
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


class _MockOpenAIState:
    def __init__(self) -> None:
        self.calls: int = 0
        self.received_bodies: list[dict[str, Any]] = []


def _start_mock_openai_server() -> tuple[ThreadingHTTPServer, _MockOpenAIState, int]:
    state = _MockOpenAIState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            body = json.loads(raw)
            state.received_bodies.append(body)
            state.calls += 1
            step = state.calls

            # Deterministic multi-step tool-calling script across Turn 1 & Turn 2
            if step == 1:
                msg = {
                    "role": "assistant",
                    "content": "Running the linter first.",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "run_cli", "arguments": json.dumps({"args": ["check"]})},
                        }
                    ],
                }
            elif step == 2:
                # Verify strict single-CLI allowlist rejects an unlisted binary ('bash')
                msg = {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_2_blocked",
                            "type": "function",
                            "function": {
                                "name": "run_cli",
                                "arguments": json.dumps({"cli_name": "bash", "args": ["-c", "id"]}),
                            },
                        },
                        {
                            "id": "call_2_read",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": json.dumps({"path": "bad.py"})},
                        },
                    ],
                }
            elif step == 3:
                msg = {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_3_ask",
                            "type": "function",
                            "function": {
                                "name": "ask_user",
                                "arguments": json.dumps(
                                    {"question": "Found TODO_FIX_ME in bad.py. Should I patch it and re-verify?"}
                                ),
                            },
                        }
                    ],
                }
            elif step == 4:
                # Turn 2 after user approves: patch bad.py
                msg = {
                    "role": "assistant",
                    "content": "Applying the approved fix.",
                    "tool_calls": [
                        {
                            "id": "call_4_patch",
                            "type": "function",
                            "function": {
                                "name": "patch_file",
                                "arguments": json.dumps(
                                    {
                                        "path": "bad.py",
                                        "old_text": "TODO_FIX_ME",
                                        "new_text": "CLEAN_VALUE",
                                    }
                                ),
                            },
                        }
                    ],
                }
            elif step == 5:
                # Re-run linter and write artifact
                msg = {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_5_recheck",
                            "type": "function",
                            "function": {"name": "run_cli", "arguments": json.dumps({"args": ["check"]})},
                        },
                        {
                            "id": "call_5_art",
                            "type": "function",
                            "function": {
                                "name": "write_artifact",
                                "arguments": json.dumps(
                                    {
                                        "filename": "lint-summary.md",
                                        "content": "# Lint Summary\nFixed bad.py and verified LINT_OK.\n",
                                    }
                                ),
                            },
                        },
                    ],
                }
            else:
                msg = {
                    "role": "assistant",
                    "content": "All done! Patched bad.py, re-ran tiny_lint.py (LINT_OK), and saved lint-summary.md.",
                }

            resp = {
                "id": f"chatcmpl-mock-{step}",
                "object": "chat.completion",
                "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 35, "total_tokens": 155},
            }
            payload = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, state, port


@pytest.mark.asyncio
async def test_brains_detection_probe_and_register_cli_tool(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    _make_git_repo(ws / "demo-repo")
    tool_dir = tmp_path / "tools"
    tool_dir.mkdir()
    tiny_lint = _make_tiny_linter(tool_dir)

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False
    cfg.ensure_dirs()
    (cfg.env_profiles_dir / "cloud-keys.env").write_text("OPENAI_API_KEY=sk-test-fake-123456\n", encoding="utf-8")

    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
            br = (await client.get("/api/brains")).json()
            ids = {b["id"]: b for b in br["brains"]}
            assert "api:openai" in ids
            assert ids["api:openai"]["available"] is True
            assert "cloud-keys" in ids["api:openai"]["reason"]

            probe = (
                await client.post("/api/cli-tools/probe", json={"binary": str(tiny_lint), "base_args": []})
            ).json()
            assert probe["available"] is True
            assert "tiny-lint 1.2.3" in (probe["version"] or "")
            assert "TODO_FIX_ME" in probe["help_text"]

            reg = await client.post(
                "/api/cli-tools",
                json={
                    "name": "Tiny Lint",
                    "binary": str(tiny_lint),
                    "description": "Custom registered linter",
                    "base_args": ["check"],
                },
            )
            assert reg.status_code == 200, reg.text
            reg_data = reg.json()
            assert reg_data["asset_id"] == "engine_tiny-lint"
            assert reg_data["asset"]["kind"] == "cli-engine"
            assert Path(reg_data["manifest_path"]).is_file()


@pytest.mark.asyncio
async def test_cli_as_agent_model_api_brain_multi_turn_in_safe_sandbox(tmp_path: Path) -> None:
    srv, mock_state, port = _start_mock_openai_server()
    try:
        ws = tmp_path / "ws"
        repo_path = ws / "target-app"
        _make_git_repo(repo_path)
        tool_dir = tmp_path / "tools"
        tool_dir.mkdir()
        tiny_lint = _make_tiny_linter(tool_dir)

        cfg = load_config(
            roots=[ws],
            data_dir=tmp_path / "data",
            config_dir=tmp_path / "cfg",
            include_global_dirs=False,
        )
        cfg.watch_filesystem = False
        cfg.ensure_dirs()
        cfg.providers_config_path.write_text(
            yaml.safe_dump(
                {
                    "providers": [
                        {
                            "id": "mock-oai",
                            "name": "Mock OpenAI Provider",
                            "provider": "openai-compat",
                            "base_url": f"http://127.0.0.1:{port}/v1/chat/completions",
                            "default_model": "mock-gpt-4.1",
                            "env_var": "MOCK_LLM_KEY",
                            "api_key_required": True,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        (cfg.env_profiles_dir / "mock-llm.env").write_text("MOCK_LLM_KEY=sk-mock-secret-9999\n", encoding="utf-8")

        app = create_app(cfg)
        caps = detect_security_capabilities()
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
                repos = (await client.get("/api/repos")).json()
                target = next(r for r in repos if r["name"] == "target-app")

                # Launch ad-hoc Custom Local CLI as an Agent with our mock Model API brain inside Safe Sandbox!
                r1 = await client.post(
                    "/api/runs",
                    json={
                        "adapter": "cli-agent",
                        "run_mode": "agent",
                        "brain_id": "api:mock-oai",
                        "cli_command": str(tiny_lint),
                        "target_repo_id": target["id"],
                        "prompt": "Lint target-app, ask before fixing, then fix and verify.",
                        "isolation_mode": "worktree",
                        "exec_mode": "stream",
                        "env_profile": "mock-llm",
                        "allow_edits": True,
                        "max_steps": 10,
                        "keep_session_open": True,
                        "security_profile": "safe_sandbox",
                    },
                )
                assert r1.status_code == 200, r1.text
                run_id = r1.json()["id"]

                detail: dict[str, Any] = {}
                for _ in range(80):
                    detail = (await client.get(f"/api/runs/{run_id}")).json()
                    if detail["run"]["status"] in ("awaiting_input", "failed", "succeeded"):
                        break
                    await asyncio.sleep(0.1)

                if detail["run"]["status"] != "awaiting_input":
                    log_txt = (await client.get(f"/api/runs/{run_id}/log")).text
                    pytest.fail(f"Expected awaiting_input on Turn 1, got {detail['run']['status']}:\n{log_txt[-3000:]}")

                assert detail["run"]["adapter"] == "cli-agent"
                assert detail["run"]["run_mode"] == "agent"
                assert detail["run"]["brain_id"] == "api:mock-oai"
                assert "Found TODO_FIX_ME" in (detail["run"]["awaiting_input_prompt"] or "")
                if caps.bwrap_works:
                    assert detail["run"]["sandbox_backend"] == "bwrap"

                # Verify Turn 1 system prompt included auto-probed `--help` AND blocked `bash` tool call!
                assert mock_state.calls == 3
                sys_msg = mock_state.received_bodies[0]["messages"][0]["content"]
                assert "TODO_FIX_ME" in sys_msg
                # Step 3 request messages should show blocked bash call output
                step3_tool_msgs = [m for m in mock_state.received_bodies[2]["messages"] if m.get("role") == "tool"]
                assert any("Blocked: CLI 'bash'" in m.get("content", "") for m in step3_tool_msgs)

                # Turn 2: Send user approval inline
                r2 = await client.post(
                    f"/api/runs/{run_id}/input",
                    json={"message": "Yes, fix bad.py and re-verify."},
                )
                assert r2.status_code == 200, r2.text

                for _ in range(80):
                    detail = (await client.get(f"/api/runs/{run_id}")).json()
                    if detail["run"]["turn_count"] == 2 and detail["run"]["status"] in (
                        "awaiting_input",
                        "succeeded",
                        "failed",
                    ):
                        break
                    await asyncio.sleep(0.1)

                assert detail["run"]["status"] in ("awaiting_input", "succeeded")
                assert detail["run"]["turn_count"] == 2

                # Finish session cleanly
                if detail["run"]["status"] == "awaiting_input":
                    fin = await client.post(f"/api/runs/{run_id}/finish")
                    assert fin.status_code == 200

                # Verify artifact, worktree diff (original repo untouched), and Data Shared ledger
                detail = (await client.get(f"/api/runs/{run_id}")).json()
                assert any(a["relpath"] == "lint-summary.md" for a in detail["artifacts"])
                diff = (await client.get(f"/api/runs/{run_id}/diff")).json()
                assert diff["has_changes"] is True
                assert "CLEAN_VALUE" in (diff.get("diff") or "")
                assert "TODO_FIX_ME" in (repo_path / "bad.py").read_text(encoding="utf-8")

                ds = (await client.get(f"/api/runs/{run_id}/data-shared")).json()
                assert len(ds["inbound"]["prompts"]) >= 2
                assert any(h["host"] == "127.0.0.1" for h in ds["outbound"]["network_hosts"])
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.asyncio
async def test_cli_as_agent_coding_cli_brain_wraps_registered_engine(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    _make_git_repo(ws / "demo-app")
    tool_dir = tmp_path / "tools"
    tool_dir.mkdir()
    tiny_lint = _make_tiny_linter(tool_dir)

    mock_bin = tmp_path / "mock-bin"
    mock_bin.mkdir()
    mock_cli = mock_bin / "mock_agy.py"
    mock_cli.write_text(
        f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
if "--version" in args:
    print("mock-agy 2.0")
    sys.exit(0)
prompt = ""
for i, a in enumerate(args):
    if a == "-p" and i + 1 < len(args):
        prompt = args[i + 1]
has_help = "TODO_FIX_ME" in prompt
has_cli = "tiny-lint" in prompt
msg = f"Coding CLI brain wrapped tiny-lint (has_help={{has_help}}, has_cli={{has_cli}})."
print(json.dumps({{"event": "init", "conversation_id": "conv-cli-wrap-1", "init": {{"cwd": os.getcwd()}}}}), flush=True)
print(json.dumps({{"event": "step_update", "step_update": {{"conversation_id": "conv-cli-wrap-1", "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": msg}}}}), flush=True)
print(json.dumps({{"event": "result", "result": {{"conversation_id": "conv-cli-wrap-1", "status": "SUCCESS", "response": msg, "num_turns": 1}}}}), flush=True)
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
    cfg.ensure_dirs()
    cfg.runners_config_path.write_text(
        f"""coding_clis:
  - id: mock-agy
    name: Mock AGY
    binary: "{mock_cli}"
    stream_args: ["--output-format", "stream-json", "-p", "{{{{prompt}}}}"]
    pty_args: ["-i", "{{{{prompt}}}}"]
    auto_approve_args: ["--dangerously-skip-permissions"]
    resume_args: ["--conversation", "{{{{session_id}}}}"]
    add_dir_flag: "--add-dir"
    stream_format: "stream-json"
""",
        encoding="utf-8",
    )

    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
            reg = await client.post(
                "/api/cli-tools",
                json={"name": "Tiny Lint", "binary": str(tiny_lint), "base_args": ["check"]},
            )
            assert reg.status_code == 200
            asset_id = reg.json()["asset_id"]
            repos = (await client.get("/api/repos")).json()
            target = next(r for r in repos if r["name"] == "demo-app")

            r = await client.post(
                "/api/runs",
                json={
                    "asset_id": asset_id,
                    "adapter": "cli-agent",
                    "run_mode": "agent",
                    "brain_id": "cli:mock-agy",
                    "target_repo_id": target["id"],
                    "prompt": "Run Tiny Lint and summarize any issues.",
                    "isolation_mode": "worktree",
                    "exec_mode": "stream",
                    "keep_session_open": False,
                    "security_profile": "safe_sandbox",
                },
            )
            assert r.status_code == 200, r.text
            run_id = r.json()["id"]

            detail: dict[str, Any] = {}
            for _ in range(60):
                detail = (await client.get(f"/api/runs/{run_id}")).json()
                if detail["run"]["status"] in ("succeeded", "awaiting_input", "failed"):
                    break
                await asyncio.sleep(0.1)

            assert detail["run"]["status"] in ("succeeded", "awaiting_input")
            assert detail["run"]["run_mode"] == "agent"
            assert detail["run"]["brain_id"] == "cli:mock-agy"
            log_txt = (await client.get(f"/api/runs/{run_id}/log")).text
            assert "has_help=True" in log_txt
            assert "has_cli=True" in log_txt
