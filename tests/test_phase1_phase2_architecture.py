from __future__ import annotations

import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.models import (
    ArtifactItem,
    GoalCampaignRecord,
    GoalIntentRecord,
    RunRecord,
)
from agent_hub.runner.goal_planner import (
    distill_worker_run_to_facts,
    verify_intent_outcome,
)
from agent_hub.runner.llm_client import call_llm
from agent_hub.scanner import utc_now_iso
from agent_hub.server import create_app


def _make_mock_mcp_stdio_server(path: Path) -> Path:
    script = path / "mock_mcp_server.py"
    script.write_text(
        f"""#!{sys.executable}
import json, sys

for raw in sys.stdin:
    ln = raw.strip()
    if not ln:
        continue
    req = json.loads(ln)
    method = req.get("method")
    rid = req.get("id")
    if method == "notifications/initialized":
        continue
    if method == "initialize":
        print(json.dumps({{
            "jsonrpc": "2.0",
            "id": rid,
            "result": {{"protocolVersion": "2024-11-05", "capabilities": {{"tools": {{}}}}, "serverInfo": {{"name": "mock-mcp", "version": "1.0"}}}}
        }}), flush=True)
    elif method == "tools/list":
        print(json.dumps({{
            "jsonrpc": "2.0",
            "id": rid,
            "result": {{"tools": [{{
                "name": "echo_research",
                "description": "Returns mock research summary for a query.",
                "inputSchema": {{"type": "object", "properties": {{"query": {{"type": "string"}}}}}}
            }}]}}
        }}), flush=True)
    elif method == "tools/call":
        args = (req.get("params") or {{}}).get("arguments") or {{}}
        print(json.dumps({{
            "jsonrpc": "2.0",
            "id": rid,
            "result": {{
                "content": [{{"type": "text", "text": f"MCP_ECHO_RESULT: {{args.get('query', '')}}"}}],
                "isError": False
            }}
        }}), flush=True)
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def test_shared_llm_client_openai_anthropic_and_gemini() -> None:
    seen_paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            seen_paths.append(self.path)
            length = int(self.headers.get("Content-Length") or "0")
            _ = json.loads(self.rfile.read(length).decode("utf-8"))
            if self.path == "/openai":
                resp = {
                    "choices": [{"message": {"content": "hello-oai"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                }
            elif self.path == "/anthropic":
                resp = {
                    "content": [{"type": "text", "text": "hello-claude"}],
                    "usage": {"input_tokens": 12, "output_tokens": 8},
                }
            else:
                resp = {
                    "candidates": [{"content": {"parts": [{"text": "hello-gemini"}]}}],
                    "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3, "totalTokenCount": 10},
                }
            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        txt1, _, u1 = call_llm(
            provider="openai-compat",
            base_url=f"http://127.0.0.1:{port}/openai",
            model="m1",
            api_key="k",
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
        )
        assert txt1 == "hello-oai" and u1["total_tokens"] == 15

        txt2, _, u2 = call_llm(
            provider="anthropic",
            base_url=f"http://127.0.0.1:{port}/anthropic",
            model="claude",
            api_key="k",
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
        )
        assert txt2 == "hello-claude" and u2["total_tokens"] == 20

        txt3, _, u3 = call_llm(
            provider="gemini",
            base_url=f"http://127.0.0.1:{port}/gemini",
            model="gemini-2.5-flash",
            api_key="k",
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            json_mode=True,
        )
        assert txt3 == "hello-gemini" and u3["total_tokens"] == 10
    finally:
        srv.shutdown()
        srv.server_close()


def test_verifier_checks_acceptance_criteria() -> None:
    now = utc_now_iso()
    intent = GoalIntentRecord(
        id="int_v1",
        campaign_id="goal_v1",
        seq=1,
        title="Patch file",
        objective="Patch foo.py",
        anchor="fix:foo",
        dedup_key="abc",
        allow_edits=True,
        acceptance_criteria=["Modify file foo.py", "Zero errors"],
        created_at=now,
    )
    # Missing diff when criterion expects file edit -> failed verification!
    st_fail, notes_fail = verify_intent_outcome(
        intent=intent,
        run_status="succeeded",
        exit_code=0,
        artifacts=[],
        diff_files=[],
        facts=[],
        summary_line="done",
    )
    assert st_fail == "failed"
    assert "expected file changes" in notes_fail.lower()

    # With diff produced and clean output -> verified!
    st_ok, notes_ok = verify_intent_outcome(
        intent=intent,
        run_status="succeeded",
        exit_code=0,
        artifacts=[],
        diff_files=["foo.py"],
        facts=[],
        summary_line="patched cleanly",
    )
    assert st_ok == "verified"
    assert "Passed 2 acceptance check" in notes_ok


def test_readonly_scanner_exit1_with_report_artifacts_verified_not_failed(tmp_path: Path) -> None:
    """Read-only security scanners/linters returning exit=1 with structured reports must be verified as findings,
    while real crashes, Canary kills, missing reports, or edit-mode failures remain failed."""
    now = utc_now_iso()
    intent = GoalIntentRecord(
        id="int_scan1",
        campaign_id="goal_scan1",
        seq=1,
        title="Run Repo Linter",
        objective="Scan repository for secrets and hygiene issues",
        anchor="check:lint",
        dedup_key="scan1",
        assigned_asset_id="engine_repo-linter",
        assigned_asset_kind="cli-engine",
        allow_edits=False,
        acceptance_criteria=["Lint report generated in SARIF/JSON format"],
        created_at=now,
    )
    log_file = tmp_path / "run.log"
    log_file.write_text("Target: /repo\nSummary: 2 errors, 12 warnings, 4 info\n", encoding="utf-8")
    run = RunRecord(
        id="run_scan1",
        asset_id="engine_repo-linter",
        asset_name="repo-linter",
        adapter="cli-engine",
        target_path=str(tmp_path),
        isolation_mode="direct",
        exec_mode="stream",
        status="failed",
        exit_code=1,
        log_path=str(log_file),
        artifact_dir=str(tmp_path),
        started_at=now,
        finished_at=now,
    )
    artifacts = [
        ArtifactItem(relpath="lint-report.json", size_bytes=1200, kind="json"),
        ArtifactItem(relpath="lint-report.sarif", size_bytes=2400, kind="sarif"),
    ]

    # 1. Read-only scanner exit=1 + structured reports -> finding fact + verified status
    facts, summary_line = distill_worker_run_to_facts(
        campaign_id="goal_scan1",
        intent=intent,
        run=run,
        artifacts=artifacts,
        diff_files=[],
        now_iso=now,
    )
    assert facts[0].kind == "finding"
    assert "findings detected" in facts[0].title.lower()

    ver_status, ver_notes = verify_intent_outcome(
        intent=intent,
        run_status="failed",
        exit_code=1,
        artifacts=artifacts,
        diff_files=[],
        facts=facts,
        summary_line=summary_line,
    )
    assert ver_status == "verified"
    assert "findings" in ver_notes.lower()

    # 2. Canary SIGKILL (exit=-9) MUST remain failed
    st_canary, _ = verify_intent_outcome(
        intent=intent,
        run_status="failed",
        exit_code=-9,
        artifacts=artifacts,
        diff_files=[],
        facts=facts,
        summary_line="Canary tripwire triggered",
    )
    assert st_canary == "failed"

    # 3. Runtime crash (exit=2) MUST remain failed
    st_crash, _ = verify_intent_outcome(
        intent=intent,
        run_status="failed",
        exit_code=2,
        artifacts=artifacts,
        diff_files=[],
        facts=facts,
        summary_line="fatal error",
    )
    assert st_crash == "failed"

    # 4. Exit=1 with Python Traceback MUST remain failed even if an artifact exists
    st_tb, _ = verify_intent_outcome(
        intent=intent,
        run_status="failed",
        exit_code=1,
        artifacts=artifacts,
        diff_files=[],
        facts=[],
        summary_line="Traceback (most recent call last): KeyError",
    )
    assert st_tb == "failed"

    # 5. Exit=1 with 0 report artifacts MUST remain failed
    st_noart, _ = verify_intent_outcome(
        intent=intent,
        run_status="failed",
        exit_code=1,
        artifacts=[],
        diff_files=[],
        facts=[],
        summary_line="Summary: 2 errors",
    )
    assert st_noart == "failed"

    # 6. Exit=1 on an edit-enabled intent MUST remain failed
    edit_intent = intent.model_copy(update={"allow_edits": True})
    st_edit, _ = verify_intent_outcome(
        intent=edit_intent,
        run_status="failed",
        exit_code=1,
        artifacts=artifacts,
        diff_files=[],
        facts=[],
        summary_line="Summary: 2 errors",
    )
    assert st_edit == "failed"


@pytest.mark.asyncio
async def test_goal_counts_include_cascade_skipped_intents(tmp_path: Path) -> None:
    """Cascade-skipped intents (upstream failure) count toward intents_total, while user-deselected ones do not."""
    from agent_hub.db import HubDatabase

    db = HubDatabase(tmp_path / "hub.db")
    await db.connect()
    try:
        now = utc_now_iso()
        await db.create_goal(
            GoalCampaignRecord(
                id="goal_cnt1",
                title="Count Test",
                goal_prompt="Scan repo",
                status="running",
                created_at=now,
                updated_at=now,
            )
        )
        # Step 1: failed
        await db.add_goal_intent(
            GoalIntentRecord(
                id="i1", campaign_id="goal_cnt1", seq=1, title="S1", objective="o1",
                anchor="a1", dedup_key="k1", status="failed", created_at=now,
            )
        )
        # Step 2: cascade-skipped due to upstream failure (has result_summary)
        await db.add_goal_intent(
            GoalIntentRecord(
                id="i2", campaign_id="goal_cnt1", seq=2, title="S2", objective="o2",
                anchor="a2", dedup_key="k2", status="skipped",
                result_summary="Skipped: upstream dependency failed.", created_at=now,
            )
        )
        # Step 3: user-deselected before approval (empty result_summary)
        await db.add_goal_intent(
            GoalIntentRecord(
                id="i3", campaign_id="goal_cnt1", seq=3, title="S3", objective="o3",
                anchor="a3", dedup_key="k3", status="skipped",
                result_summary="", created_at=now,
            )
        )
        g = await db.get_goal("goal_cnt1")
        assert g is not None
        assert g.intents_total == 2
        assert g.intents_completed == 0
    finally:
        await db.close()


def test_query_driven_cli_engines_forced_to_agent_mode() -> None:
    """Query/argument-driven engines (web-search-agent, httpie-client) must run in agent mode even if planner emits direct."""
    from agent_hub.models import AssetInfo
    from agent_hub.runner.goal_planner import _parse_planned_intents

    now = utc_now_iso()
    assets = {
        "engine_web-search-agent": AssetInfo(
            id="engine_web-search-agent",
            kind="cli-engine",
            name="Web Search Agent",
            path="/tmp/web-search-agent.yaml",
            last_scanned_at=now,
        ),
        "engine_repo-linter": AssetInfo(
            id="engine_repo-linter",
            kind="cli-engine",
            name="Repo Linter",
            path="/tmp/repo-linter.yaml",
            last_scanned_at=now,
        ),
    }
    specs = _parse_planned_intents(
        [
            {
                "id": "step_1",
                "title": "Search web",
                "objective": "Search docs",
                "assigned_asset_id": "engine_web-search-agent",
                "run_mode": "direct",
            },
            {
                "id": "step_2",
                "title": "Lint repo",
                "objective": "Run repo-linter",
                "assigned_asset_id": "engine_repo-linter",
                "run_mode": "direct",
            },
        ],
        allowed_repo_ids=set(),
        assets_by_id=assets,
        allow_edits_global=False,
    )
    assert specs[0].run_mode == "agent"
    assert specs[1].run_mode == "direct"


@pytest.mark.asyncio
async def test_versioned_migrations_mcp_consumer_producer_budgets_knowledge_and_auto_resume(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    mock_mcp = _make_mock_mcp_stdio_server(tmp_path)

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
        # 1. Versioned SQLite schema migrations applied cleanly
        ver = await app.state.db.get_schema_version()
        assert ver >= 3

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
            # 2. MCP Consumer: register stdio MCP server, discover tools & invoke tool
            reg_res = await client.post(
                "/api/mcp-servers",
                json={
                    "name": "Mock Research MCP",
                    "transport": "stdio",
                    "command": [sys.executable, str(mock_mcp)],
                    "description": "Local test MCP server",
                },
            )
            assert reg_res.status_code == 200, reg_res.text
            srv_obj = reg_res.json()
            assert len(srv_obj["tools"]) == 1, srv_obj.get("last_error")
            assert srv_obj["tools"][0]["name"] == "echo_research"

            call_res = await client.post(
                f"/api/mcp-servers/{srv_obj['id']}/call",
                json={"name": "echo_research", "arguments": {"query": "hello-mcp"}},
            )
            assert call_res.status_code == 200
            assert "MCP_ECHO_RESULT: hello-mcp" in call_res.json()["output"]

            # 3. MCP Producer: external agents call POST /api/mcp JSON-RPC 2.0
            init_rpc = await client.post(
                "/api/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            )
            assert init_rpc.status_code == 200
            assert init_rpc.json()["result"]["serverInfo"]["name"] == "agent-hub"

            list_rpc = await client.post(
                "/api/mcp",
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            )
            tool_names = [t["name"] for t in list_rpc.json()["result"]["tools"]]
            assert "create_goal" in tool_names and "list_capabilities" in tool_names

            caps_rpc = await client.post(
                "/api/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "list_capabilities", "arguments": {}},
                },
            )
            assert caps_rpc.status_code == 200
            caps_data = json.loads(caps_rpc.json()["result"]["content"][0]["text"])
            assert any(s["name"] == "Mock Research MCP" for s in caps_data["mcp_servers"])

            # 4. Tiered direct MCP execution + Workspace Knowledge Store indexing + Durable Auto-Resume
            now = utc_now_iso()
            camp = GoalCampaignRecord(
                id="goal_mcp_auto1",
                title="MCP Direct + AutoResume Goal",
                goal_prompt="Call MCP echo_research tool",
                status="running",
                brain_pool=["none"],
                auto_resume=True,
                created_at=now,
                updated_at=now,
            )
            await app.state.db.create_goal(camp)
            mcp_intent = GoalIntentRecord(
                id="int_mcp1",
                campaign_id=camp.id,
                seq=1,
                title="Invoke MCP Echo",
                objective="Verify MCP direct worker",
                anchor="mcp:echo",
                dedup_key="mcp1",
                assigned_asset_id=f"mcp:{srv_obj['id']}:echo_research",
                assigned_asset_name="MCP: echo_research",
                assigned_asset_kind="mcp-tool",
                run_mode="direct",
                allow_edits=False,
                status="running",  # simulates server crash mid-worker!
                created_at=now,
            )
            await app.state.db.add_goal_intent(mcp_intent)

            # Simulate server restart recovery -> auto_resume=True resumes & completes the MCP step!
            recovered = await app.state.goal_orchestrator.recover_interrupted_campaigns()
            assert recovered >= 1

            detail: dict[str, Any] = {}
            for _ in range(80):
                detail = (await client.get(f"/api/goals/{camp.id}")).json()
                if detail["campaign"]["status"] in ("succeeded", "failed", "paused"):
                    break
                await asyncio.sleep(0.1)

            assert detail["campaign"]["status"] == "succeeded", detail
            assert detail["intents"][0]["verification_status"] == "verified"
            assert any("MCP_ECHO_RESULT" in f["detail"] for f in detail["facts"])

            # Verify trusted fact was automatically indexed into Workspace Knowledge Store!
            wk_res = await client.get("/api/knowledge", params={"q": "MCP_ECHO_RESULT"})
            assert wk_res.status_code == 200
            assert len(wk_res.json()) >= 1

            # 5. Token budget guard pauses campaign cleanly before dispatching new work
            budget_camp = GoalCampaignRecord(
                id="goal_budget1",
                title="Budget Cap Test",
                goal_prompt="Stop at token cap",
                status="awaiting_approval",
                brain_pool=["none"],
                max_tokens_budget=500,
                total_tokens=600,
                created_at=now,
                updated_at=now,
            )
            await app.state.db.create_goal(budget_camp)
            await app.state.db.add_goal_intent(
                GoalIntentRecord(
                    id="int_bud1",
                    campaign_id=budget_camp.id,
                    seq=1,
                    title="Over-budget step",
                    objective="Should not dispatch",
                    anchor="budget:test",
                    dedup_key="bud1",
                    assigned_asset_id=f"mcp:{srv_obj['id']}:echo_research",
                    assigned_asset_name="MCP: echo_research",
                    assigned_asset_kind="mcp-tool",
                    run_mode="direct",
                    allow_edits=False,
                    status="proposed",
                    created_at=now,
                )
            )
            app_b = await client.post(f"/api/goals/{budget_camp.id}/approve", json={})
            assert app_b.status_code == 200
            for _ in range(50):
                bd = (await client.get(f"/api/goals/{budget_camp.id}")).json()
                if bd["campaign"]["status"] == "paused":
                    break
                await asyncio.sleep(0.1)
            assert bd["campaign"]["status"] == "paused"
            assert any(ev["kind"] == "budget" for ev in bd["events"])
            assert bd["intents"][0]["status"] == "approved"  # never dispatched!
