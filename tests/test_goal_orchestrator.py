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
from agent_hub.server import create_app


def _make_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.email", "goal@example.com"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.name", "Goal Test"], cwd=str(path), check=True)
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
    print("tiny-lint 2.0.0")
    sys.exit(0)
if "--help" in args or "-h" in args:
    print("Usage: tiny_lint.py [check]")
    sys.exit(0)

p = Path("bad.py")
txt = p.read_text(encoding="utf-8") if p.is_file() else ""
if "TODO_FIX_ME" in txt:
    print("LINT_FINDING: bad.py contains TODO_FIX_ME")
    sys.exit(0)
print("LINT_CLEAN: 0 findings")
sys.exit(0)
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _start_429_server() -> tuple[ThreadingHTTPServer, int]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            body = json.dumps({"error": {"message": "Rate limit exceeded (simulated 429)"}}).encode("utf-8")
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


class _BrainTracker:
    def __init__(self) -> None:
        self.planner_calls = 0
        self.worker_calls = 0
        self.saw_sibling_trace = False


def _start_goal_brain_server(
    target_repo_id_box: list[str],
    engine_id: str,
) -> tuple[ThreadingHTTPServer, _BrainTracker, int]:
    tracker = _BrainTracker()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
            sys_msg = body["messages"][0]["content"] if body.get("messages") else ""
            has_tools = bool(body.get("tools"))

            # Branch A: Pure-reasoning Strategist Planner (no tools!)
            if not has_tools:
                tracker.planner_calls += 1
                if "waking up on a Dual-Graph" in sys_msg:
                    user_txt = body["messages"][-1]["content"]
                    if "Remaining active/queued approved intents: 0" in user_txt:
                        plan_json = {
                            "action": "complete",
                            "reasoning": "All planned lint and fix steps succeeded with verified facts.",
                            "final_report_md": (
                                "# Goal Achieved\n\n"
                                "1. Ran Tiny Lint and discovered `TODO_FIX_ME`.\n"
                                "2. Worker 2 searched sibling trace, patched `bad.py` -> `CLEAN_VALUE`, and verified `LINT_CLEAN`.\n"
                            ),
                        }
                    else:
                        plan_json = {
                            "action": "continue",
                            "reasoning": "Step 1 facts committed; proceeding to dependent Step 2.",
                        }
                else:
                    # Initial plan generation
                    repo_id = target_repo_id_box[0]
                    plan_json = {
                        "title": "Audit & Fix Target App",
                        "summary": "Step 1 runs Tiny Lint read-only; Step 2 searches sibling traces, fixes bad.py, and re-verifies.",
                        "intents": [
                            {
                                "id": "step_1",
                                "title": "Baseline Lint Scan",
                                "objective": "Run Tiny Lint read-only to identify findings.",
                                "anchor": "check:lint",
                                "depends_on": [],
                                "assigned_asset_id": engine_id,
                                "run_mode": "direct",
                                "target_repo_id": repo_id,
                                "allow_edits": False,
                            },
                            {
                                "id": "step_2",
                                "title": "Fix Findings & Verify",
                                "objective": "Search sibling trace for LINT_FINDING, patch bad.py, re-run Tiny Lint, and record fact.",
                                "anchor": "fix:lint",
                                "depends_on": ["step_1"],
                                "assigned_asset_id": engine_id,
                                "run_mode": "agent",
                                "target_repo_id": repo_id,
                                "allow_edits": True,
                            },
                        ],
                    }
                msg: dict[str, Any] = {"role": "assistant", "content": json.dumps(plan_json)}
            else:
                # Branch B: Isolated Tactician Worker (tool-calling loop)
                tracker.worker_calls += 1
                step = tracker.worker_calls
                # Check if sibling trace tool output arrived
                for m in body.get("messages") or []:
                    if m.get("role") == "tool" and "LINT_FINDING" in str(m.get("content") or ""):
                        tracker.saw_sibling_trace = True

                if step == 1:
                    msg = {
                        "role": "assistant",
                        "content": "Checking sibling traces first.",
                        "tool_calls": [
                            {
                                "id": "w_call_1",
                                "type": "function",
                                "function": {
                                    "name": "search_sibling_traces",
                                    "arguments": json.dumps({"query": "LINT_FINDING"}),
                                },
                            }
                        ],
                    }
                elif step == 2:
                    msg = {
                        "role": "assistant",
                        "content": "Patching bad.py based on sibling trace.",
                        "tool_calls": [
                            {
                                "id": "w_call_2",
                                "type": "function",
                                "function": {
                                    "name": "patch_file",
                                    "arguments": json.dumps(
                                        {"path": "bad.py", "old_text": "TODO_FIX_ME", "new_text": "CLEAN_VALUE"}
                                    ),
                                },
                            },
                            {
                                "id": "w_call_3",
                                "type": "function",
                                "function": {
                                    "name": "record_fact",
                                    "arguments": json.dumps(
                                        {
                                            "anchor": "fix:lint",
                                            "kind": "verified_fact",
                                            "title": "Patched bad.py cleanly",
                                            "detail": "Replaced TODO_FIX_ME with CLEAN_VALUE using sibling trace evidence.",
                                            "confidence": "high",
                                        }
                                    ),
                                },
                            },
                        ],
                    }
                elif step == 3:
                    msg = {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "w_call_4",
                                "type": "function",
                                "function": {"name": "run_cli", "arguments": json.dumps({"args": ["check"]})},
                            }
                        ],
                    }
                else:
                    msg = {
                        "role": "assistant",
                        "content": "Fixed bad.py and verified LINT_CLEAN.",
                    }

            resp = {
                "id": f"chatcmpl-goal-{tracker.planner_calls}-{tracker.worker_calls}",
                "object": "chat.completion",
                "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
            }
            payload = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, tracker, port


@pytest.mark.asyncio
async def test_goal_orchestrator_plan_approval_failover_dual_graph_and_trace_search(tmp_path: Path) -> None:
    srv_429, port_429 = _start_429_server()
    repo_id_box: list[str] = [""]
    srv_ok, tracker, port_ok = _start_goal_brain_server(repo_id_box, "engine_tiny-lint")
    try:
        ws = tmp_path / "ws"
        repo_path = ws / "target-app"
        _make_git_repo(repo_path)
        tools_dir = tmp_path / "tools"
        tools_dir.mkdir()
        tiny_lint = _make_tiny_linter(tools_dir)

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
                            "id": "primary-429",
                            "name": "Primary Rate-Limited Brain",
                            "provider": "openai-compat",
                            "base_url": f"http://127.0.0.1:{port_429}/v1/chat/completions",
                            "default_model": "primary-v1",
                            "env_var": "GOAL_TEST_KEY",
                            "api_key_required": True,
                        },
                        {
                            "id": "backup-ok",
                            "name": "Backup Healthy Brain",
                            "provider": "openai-compat",
                            "base_url": f"http://127.0.0.1:{port_ok}/v1/chat/completions",
                            "default_model": "backup-v1",
                            "env_var": "GOAL_TEST_KEY",
                            "api_key_required": True,
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )
        (cfg.env_profiles_dir / "goal-keys.env").write_text("GOAL_TEST_KEY=sk-goal-test-1234\n", encoding="utf-8")

        app = create_app(cfg)
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
                reg = await client.post(
                    "/api/cli-tools",
                    json={"name": "Tiny Lint", "binary": str(tiny_lint), "base_args": ["check"]},
                )
                assert reg.status_code == 200
                repos = (await client.get("/api/repos")).json()
                target = next(r for r in repos if r["name"] == "target-app")
                repo_id_box[0] = target["id"]

                # 1. Create Goal WITHOUT target_repo_ids -> Planner sees all repos/assets and fails over 429 -> backup!
                created = await client.post(
                    "/api/goals",
                    json={
                        "goal_prompt": "Audit target-app with Tiny Lint, fix issues, and verify clean.",
                        "brain_pool": ["api:primary-429", "api:backup-ok"],
                        "env_profile": "goal-keys",
                        "security_profile": "safe_sandbox",
                        "allow_edits": True,
                        "auto_approve_adaptive": False,
                    },
                )
                assert created.status_code == 200, created.text
                goal_id = created.json()["id"]

                # Wait for Planner to reach awaiting_approval
                detail: dict[str, Any] = {}
                for _ in range(80):
                    detail = (await client.get(f"/api/goals/{goal_id}")).json()
                    if detail["campaign"]["status"] in ("awaiting_approval", "failed"):
                        break
                    await asyncio.sleep(0.1)

                assert detail["campaign"]["status"] == "awaiting_approval", detail
                assert len(detail["intents"]) == 2
                # Verify ModelPool 429 failover event was logged & primary is on cooldown!
                assert any(ev["kind"] == "failover" for ev in detail["events"])
                pool_by_id = {b["id"]: b for b in detail["brain_pool_status"]}
                assert pool_by_id["api:primary-429"]["status"] == "cooldown"
                assert pool_by_id["api:backup-ok"]["status"] == "healthy"
                # Zero Worker runs should exist before user permission!
                assert all(it["run_id"] is None for it in detail["intents"])

                # 2. Edit Step 2 objective before approving
                step2 = detail["intents"][1]
                upd = await client.patch(
                    f"/api/goals/{goal_id}/intents/{step2['id']}",
                    json={"objective": step2["objective"] + " Confirm LINT_CLEAN."},
                )
                assert upd.status_code == 200

                # 3. Grant Permission -> Approve & Execute
                app_res = await client.post(f"/api/goals/{goal_id}/approve", json={})
                assert app_res.status_code == 200

                for _ in range(120):
                    detail = (await client.get(f"/api/goals/{goal_id}")).json()
                    if detail["campaign"]["status"] in ("succeeded", "failed", "cancelled"):
                        break
                    await asyncio.sleep(0.15)

                assert detail["campaign"]["status"] == "succeeded", detail
                assert all(it["status"] == "completed" for it in detail["intents"])
                assert "Goal Achieved" in detail["campaign"]["final_report_md"]
                # Verify Worker 2 actually read Worker 1's sibling trace!
                assert tracker.saw_sibling_trace is True
                # Verify explicit record_fact + distilled facts in Knowledge Graph!
                assert any(f["title"] == "Patched bad.py cleanly" for f in detail["facts"])

                # 4. Cross-Worker Trace Search API
                hits = (await client.get(f"/api/goals/{goal_id}/traces/search", params={"q": "LINT_FINDING"})).json()
                assert len(hits) >= 1

                # 5. Unified Campaign Worktree Diff + Apply
                assert len(detail["worktree_diffs"]) == 1
                assert detail["worktree_diffs"][0]["has_changes"] is True
                assert "CLEAN_VALUE" in detail["worktree_diffs"][0]["diff"]
                # Target repo untouched until explicit Apply!
                assert "TODO_FIX_ME" in (repo_path / "bad.py").read_text(encoding="utf-8")

                apply_res = await client.post(f"/api/goals/{goal_id}/worktree/apply")
                assert apply_res.status_code == 200
                assert "CLEAN_VALUE" in (repo_path / "bad.py").read_text(encoding="utf-8")
    finally:
        srv_429.shutdown()
        srv_429.server_close()
        srv_ok.shutdown()
        srv_ok.server_close()


@pytest.mark.asyncio
async def test_goal_orchestrator_repo_free_standalone_goal(tmp_path: Path) -> None:
    """Goals with zero repositories execute cleanly in an isolated campaign workspace."""
    ws = tmp_path / "empty_ws"
    ws.mkdir()
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tiny_lint = _make_tiny_linter(tools_dir)

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False
    cfg.ensure_dirs()

    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
            reg = await client.post(
                "/api/cli-tools",
                json={"name": "Tiny Lint", "binary": str(tiny_lint), "base_args": ["check"]},
            )
            assert reg.status_code == 200
            assert (await client.get("/api/repos")).json() == []

            created = await client.post(
                "/api/goals",
                json={
                    "goal_prompt": "Run Tiny Lint in a standalone workspace and verify clean.",
                    "brain_pool": ["none"],
                    "security_profile": "safe_sandbox",
                    "allow_edits": False,
                },
            )
            assert created.status_code == 200, created.text
            goal_id = created.json()["id"]

            detail: dict[str, Any] = {}
            for _ in range(80):
                detail = (await client.get(f"/api/goals/{goal_id}")).json()
                if detail["campaign"]["status"] in ("awaiting_approval", "failed"):
                    break
                await asyncio.sleep(0.1)

            assert detail["campaign"]["status"] == "awaiting_approval", detail
            assert len(detail["intents"]) >= 1
            assert detail["intents"][0]["target_repo_id"] is None
            assert detail["intents"][0]["target_repo_name"] == "Isolated Workspace"

            app_res = await client.post(f"/api/goals/{goal_id}/approve", json={})
            assert app_res.status_code == 200

            for _ in range(100):
                detail = (await client.get(f"/api/goals/{goal_id}")).json()
                if detail["campaign"]["status"] in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.1)

            assert detail["campaign"]["status"] == "succeeded", detail
            assert detail["intents"][0]["status"] == "completed"
            assert detail["worktree_diffs"] == []

            # Verify automatic state.json, execution_plan.md & checkpoints persisted on disk!
            snap_path = Path(detail["campaign"]["snapshot_path"])
            assert snap_path.is_file()
            plan_md_path = snap_path.parent / "execution_plan.md"
            assert plan_md_path.is_file()
            assert len(detail["checkpoints"]) >= 1

            # Export full state JSON & portable Markdown execution plan via API
            state_res = await client.get(f"/api/goals/{goal_id}/state")
            assert state_res.status_code == 200
            state_json = state_res.json()
            assert state_json["schema_version"] == "agent-hub.goal-state.v1"
            assert len(state_json["intents"]) >= 1
            assert len(state_json["facts"]) >= 1

            plan_res = await client.get(f"/api/goals/{goal_id}/plan.md")
            assert plan_res.status_code == 200
            assert "Execution Plan" in plan_res.text

            # Manual named checkpoint
            cp_res = await client.post(
                f"/api/goals/{goal_id}/checkpoint", json={"label": "before-phase-2"}
            )
            assert cp_res.status_code == 200
            assert Path(cp_res.json()["snapshot_file"]).is_file()

            # Continue IN-PLACE (Phase 1 -> Phase 2) preserving all facts, plan history & traces
            cont_res = await client.post(
                f"/api/goals/{goal_id}/continue",
                json={
                    "next_goal_prompt": "Phase 2 follow-up: re-verify workspace with Tiny Lint.",
                    "mode": "append",
                    "allow_edits": False,
                },
            )
            assert cont_res.status_code == 200, cont_res.text
            assert cont_res.json()["phase"] == 2

            for _ in range(80):
                detail = (await client.get(f"/api/goals/{goal_id}")).json()
                if detail["campaign"]["status"] in ("awaiting_approval", "failed"):
                    break
                await asyncio.sleep(0.1)

            assert detail["campaign"]["status"] == "awaiting_approval", detail
            assert detail["campaign"]["phase"] == 2
            assert len(detail["campaign"]["goal_history"]) == 1
            assert any(it["phase"] == 1 and it["status"] == "completed" for it in detail["intents"])
            assert any(it["phase"] == 2 and it["status"] == "proposed" for it in detail["intents"])

            # Approve & execute Phase 2
            app2 = await client.post(f"/api/goals/{goal_id}/approve", json={})
            assert app2.status_code == 200
            for _ in range(100):
                detail = (await client.get(f"/api/goals/{goal_id}")).json()
                if detail["campaign"]["status"] in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.1)
            assert detail["campaign"]["status"] == "succeeded", detail
            assert all(it["status"] == "completed" for it in detail["intents"])
            phase2_facts_count = len(detail["facts"])
            assert phase2_facts_count >= 2

            # Fork into a brand-new chained Goal Campaign seeded with all saved state & traces!
            fork_res = await client.post(
                f"/api/goals/{goal_id}/continue",
                json={
                    "next_goal_prompt": "Phase 3 forked goal: confirm workspace stays clean.",
                    "mode": "fork",
                    "allow_edits": False,
                },
            )
            assert fork_res.status_code == 200, fork_res.text
            forked_id = fork_res.json()["id"]
            assert forked_id != goal_id
            assert fork_res.json()["parent_campaign_id"] == goal_id

            for _ in range(80):
                f_detail = (await client.get(f"/api/goals/{forked_id}")).json()
                if f_detail["campaign"]["status"] in ("awaiting_approval", "failed"):
                    break
                await asyncio.sleep(0.1)

            assert f_detail["campaign"]["status"] == "awaiting_approval", f_detail
            assert len(f_detail["facts"]) >= phase2_facts_count + 1
            assert len(f_detail["campaign"]["goal_history"]) == 2
            fork_traces = list((Path(f_detail["campaign"]["snapshot_path"]).parent / "traces").glob("parent_*.log"))
            assert len(fork_traces) >= 1


@pytest.mark.asyncio
async def test_goal_orchestrator_missing_web_search_agent_install_permission(tmp_path: Path) -> None:
    """When a goal requires a missing agent (e.g. Web Search Agent), Planner asks permission to install it first."""
    ws = tmp_path / "ws"
    ws.mkdir()

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False
    cfg.ensure_dirs()

    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
            # 1. Confirm Web Search Agent is listed as installable & NOT installed yet
            caps_res = await client.get("/api/capabilities/installable")
            assert caps_res.status_code == 200
            web_cap = next(c for c in caps_res.json() if c["id"] == "web-search-agent")
            assert web_cap["already_installed"] is False

            # 2. Submit a web-search goal -> Planner requests permission to install Web Search Agent
            created = await client.post(
                "/api/goals",
                json={
                    "goal_prompt": "Do a web search for FastAPI security best practices and summarize.",
                    "brain_pool": ["none"],
                    "security_profile": "safe_sandbox",
                    "allow_edits": False,
                },
            )
            assert created.status_code == 200, created.text
            goal_id = created.json()["id"]

            detail: dict[str, Any] = {}
            for _ in range(80):
                detail = (await client.get(f"/api/goals/{goal_id}")).json()
                if detail["campaign"]["status"] in ("awaiting_approval", "failed"):
                    break
                await asyncio.sleep(0.1)

            assert detail["campaign"]["status"] == "awaiting_approval", detail
            assert len(detail["install_requests"]) == 1
            inst = detail["install_requests"][0]
            assert inst["capability_id"] == "web-search-agent"
            assert inst["status"] == "proposed"
            assert "html.duckduckgo.com" in inst["network_hosts"]
            assert "pending install" in detail["intents"][0]["assigned_asset_name"].lower()

            # 3. Permission Gate enforcement: executing WITHOUT approving install must be blocked (HTTP 400)!
            blocked = await client.post(f"/api/goals/{goal_id}/approve", json={})
            assert blocked.status_code == 400
            assert not (cfg.config_dir / "tools" / "web_search_agent.py").exists()

            # 4. User explicitly clicks "Approve & Install"
            ok_inst = await client.post(f"/api/goals/{goal_id}/installs/{inst['id']}/approve")
            assert ok_inst.status_code == 200, ok_inst.text
            inst_done = ok_inst.json()
            assert inst_done["status"] == "installed"
            assert inst_done["installed_asset_id"] == "engine_web-search-agent"

            # Verify installed CLI script is real, executable, and responds cleanly to --version/--help
            script_path = cfg.config_dir / "tools" / "web_search_agent.py"
            assert script_path.is_file()
            ver = subprocess.run([str(script_path), "--version"], capture_output=True, text=True, check=True)
            assert "web-search-agent 1.0.0" in ver.stdout

            # Verify catalog rescan registered it immediately under /api/assets & /api/capabilities/installable
            assets = (await client.get("/api/assets")).json()
            assert any(a["id"] == "engine_web-search-agent" for a in assets)
            caps_after = (await client.get("/api/capabilities/installable")).json()
            web_cap_after = next(c for c in caps_after if c["id"] == "web-search-agent")
            assert web_cap_after["already_installed"] is True

            # Verify intent was re-bound & campaign network_allowlist updated with approved search hosts
            detail_after = (await client.get(f"/api/goals/{goal_id}")).json()
            assert detail_after["intents"][0]["assigned_asset_id"] == "engine_web-search-agent"
            assert detail_after["intents"][0]["assigned_asset_name"] == "Web Search Agent"
            assert "html.duckduckgo.com" in detail_after["campaign"]["network_allowlist"]

            # 5. Also verify reject flow works cleanly on a separate custom install request
            from agent_hub.models import GoalInstallRequestRecord
            from agent_hub.scanner import utc_now_iso

            custom_req = GoalInstallRequestRecord(
                id="inst_reject01",
                campaign_id=goal_id,
                phase=1,
                name="Optional Custom Skill",
                kind="skill",
                install_kind="skill_md",
                reason="Optional extra checklist",
                content_md="---\nname: Optional Custom Skill\n---\n# Checklist\n",
                status="proposed",
                created_at=utc_now_iso(),
            )
            await app.state.db.add_goal_install_request(custom_req)
            rej = await client.post(f"/api/goals/{goal_id}/installs/inst_reject01/reject")
            assert rej.status_code == 200
            assert rej.json()["status"] == "rejected"
