"""Tests for Option A Control-Plane Separation, Goal/Category Attention Consolidation, and Router Burst Coalescing."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.models import (
    GoalCampaignRecord,
    GoalInstallRequestRecord,
    GoalIntentRecord,
    RunRecord,
)
from agent_hub.scanner import utc_now_iso
from agent_hub.server import create_app


@pytest.mark.asyncio
async def test_goal_consolidation_rolls_up_gates_installs_runs_and_sarif_into_single_goal_stack(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    repo = ws / "payments-api"
    repo.mkdir(parents=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-b", "main", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=str(repo), check=True)
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)

    cfg = load_config(
        roots=[ws], data_dir=tmp_path / "data", config_dir=tmp_path / "cfg", include_global_dirs=False
    )
    cfg.watch_filesystem = False
    app = create_app(cfg)

    async with app.router.lifespan_context(app):
        db = app.state.db
        repos = await db.list_repos()
        assert len(repos) == 1
        repo_id = repos[0].id
        now = utc_now_iso()

        # 1. Create a noisy Goal Campaign with 1 plan gate + 3 proposed installs + 1 awaiting-input run + 3 SARIF findings
        goal_id = "goal_noisy_payments"
        await db.create_goal(
            GoalCampaignRecord(
                id=goal_id,
                title="Harden Payments Checkout Flow",
                goal_prompt="Audit and harden payment endpoints.",
                status="awaiting_replan",
                target_repo_ids=[repo_id],
                planner_summary="Replan needed after initial scan.",
                created_at=now,
                updated_at=now,
            )
        )

        for idx, pkg in enumerate(["semgrep", "bandit", "pip-audit"], start=1):
            await db.add_goal_install_request(
                GoalInstallRequestRecord(
                    id=f"inst_{idx}",
                    campaign_id=goal_id,
                    name=f"Install {pkg}",
                    package_name=pkg,
                    vetted=True,
                    reason=f"Need {pkg} for security verification",
                    command_preview=f"uv tool install {pkg}",
                    status="proposed",
                    created_at=now,
                )
            )

        run_input_id = "run_worker_reply"
        run_scan_id = "run_worker_scanner"
        for rid, st, prompt in [
            (run_input_id, "awaiting_input", "Should we enforce strict webhook timestamp tolerance?"),
            (run_scan_id, "failed", None),
        ]:
            rdir = cfg.runs_dir / rid
            rdir.mkdir(parents=True, exist_ok=True)
            await db.create_run(
                RunRecord(
                    id=rid,
                    asset_name=f"Worker {rid}",
                    adapter="coding-cli",
                    target_repo_id=repo_id,
                    target_path=str(repo),
                    isolation_mode="direct",
                    exec_mode="stream",
                    status=st,
                    log_path=str(rdir / "run.log"),
                    artifact_dir=str(rdir / "artifacts"),
                    awaiting_input_prompt=prompt,
                    exit_code=-9 if rid == run_scan_id else None,
                    security_alerts_count=2 if rid == run_scan_id else 0,
                    started_at=now,
                    finished_at=now if rid == run_scan_id else None,
                )
            )

        await db.add_goal_intent(
            GoalIntentRecord(
                id="intent_1",
                campaign_id=goal_id,
                seq=1,
                title="Clarify webhook policy",
                objective="Check tolerance",
                anchor="webhook",
                dedup_key="dk_1",
                status="running",
                run_id=run_input_id,
                created_at=now,
            )
        )
        await db.add_goal_intent(
            GoalIntentRecord(
                id="intent_2",
                campaign_id=goal_id,
                seq=2,
                title="Run static security suite",
                objective="Scan repo",
                anchor="sarif",
                dedup_key="dk_2",
                status="failed",
                run_id=run_scan_id,
                created_at=now,
            )
        )

        for fidx in range(3):
            await db.upsert_security_finding(
                {
                    "id": f"sf_goal_{fidx}",
                    "fingerprint": f"fp_goal_{fidx}",
                    "repo_name": "payments-api",
                    "tool_name": "semgrep",
                    "rule_id": f"PAY-SEC-{fidx}",
                    "severity": "critical" if fidx == 0 else "high",
                    "status": "open",
                    "file_path": f"src/pay_{fidx}.py",
                    "start_line": 10 + fidx,
                    "message": "Unsanitized payment metadata",
                    "snippet": "",
                    "source_run_id": run_scan_id,
                    "first_seen_at": now,
                    "last_seen_at": now,
                }
            )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            sess = (await client.get("/api/session")).json()
            hdr = {"X-Agent-Hub-Token": sess["csrf_token"]}

            inbox = (await client.get("/api/attention/inbox")).json()
            # 1 goal_approval + 3 install_approval + 1 run_input + 1 canary_kill + 3 sarif = 9 total decisions
            assert inbox["total_decisions"] == 9
            # All 9 decisions belong to the same Goal Campaign -> consolidated into 1 single Goal Stack!
            assert inbox["total_groups"] == 1
            grp = inbox["groups"][0]
            assert grp["group_key"] == f"goal:{goal_id}"
            assert grp["group_kind"] == "goal"
            assert grp["goal_id"] == goal_id
            assert grp["highest_priority"] == "critical"
            assert grp["item_count"] == 9

            # Batch acknowledge the canary incident via item_ids
            ack_res = await client.post(
                "/api/attention/acknowledge",
                json={"item_ids": [f"canary_kill:{run_scan_id}"]},
                headers=hdr,
            )
            assert ack_res.status_code == 200, ack_res.text
            assert f"canary_kill:{run_scan_id}" in ack_res.json()["acknowledged_ids"]

            inbox_after = (await client.get("/api/attention/inbox")).json()
            assert inbox_after["total_decisions"] == 8
            assert inbox_after["total_groups"] == 1


@pytest.mark.asyncio
async def test_event_router_coalesces_bursts_and_prevents_duplicate_sarif_inbox_cards(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    repo = ws / "core-service"
    repo.mkdir(parents=True)
    (repo / "main.py").write_text("a = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-b", "main", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=str(repo), check=True)
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)

    cfg = load_config(
        roots=[ws], data_dir=tmp_path / "data", config_dir=tmp_path / "cfg", include_global_dirs=False
    )
    cfg.watch_filesystem = False
    app = create_app(cfg)

    async with app.router.lifespan_context(app):
        db = app.state.db
        now = utc_now_iso()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            sess = (await client.get("/api/session")).json()
            hdr = {"X-Agent-Hub-Token": sess["csrf_token"]}

            # Initialize watcher baseline
            base_scan = (await client.post("/api/router/scan", headers=hdr)).json()
            assert base_scan["initialized_baseline"] is True

            # 1. Burst of 4 actionable commits on main -> coalesces into 1 pending Mandate Ticket
            ticket_ids: set[str] = set()
            for idx in range(4):
                resp = await client.post(
                    "/api/router/events",
                    json={
                        "kind": "git_commit",
                        "repo_name": "core-service",
                        "branch": "main",
                        "title": f"feat: auth change #{idx + 1}",
                        "body": f"Commit burst #{idx + 1}",
                        "severity": "high",
                    },
                    headers=hdr,
                )
                assert resp.status_code == 200
                body = resp.json()
                assert body["event"]["disposition"] == "ticket_issued"
                assert body["ticket"] is not None
                ticket_ids.add(body["ticket"]["id"])
                if idx > 0:
                    assert body["coalesced"] is True

            assert len(ticket_ids) == 1
            router_summary = (await client.get("/api/router")).json()
            assert router_summary["stats"]["tickets_pending"] == 1
            assert router_summary["tickets"][0]["occurrence_count"] == 4
            assert len(router_summary["event_groups"]) == 1
            assert router_summary["event_groups"][0]["count"] == 4

            # 2. Insert 4 new High/Critical SARIF findings and run /api/router/scan
            for fidx in range(4):
                await db.upsert_security_finding(
                    {
                        "id": f"sf_burst_{fidx}",
                        "fingerprint": f"fp_burst_{fidx}",
                        "repo_name": "core-service",
                        "tool_name": "semgrep",
                        "rule_id": f"SQLI-{fidx}",
                        "severity": "critical",
                        "status": "open",
                        "file_path": f"db_{fidx}.py",
                        "start_line": 20 + fidx,
                        "message": "Raw SQL string interpolation",
                        "snippet": "",
                        "source_run_id": None,
                        "first_seen_at": now,
                        "last_seen_at": now,
                    }
                )

            delta_scan = (await client.post("/api/router/scan", headers=hdr)).json()
            assert delta_scan["new_events_count"] == 4

            # All 4 SARIF regressions coalesce into 1 sarif_regression Mandate Ticket,
            # AND raw sarif:<id> cards are suppressed in Attention Inbox so zero findings double-render!
            inbox = (await client.get("/api/attention/inbox")).json()
            sarif_raw_cards = [
                it for it in inbox["items"] if it["meta"].get("alert_subtype") == "sarif_finding"
            ]
            assert sarif_raw_cards == [], f"Expected covered SARIF findings to be deduped, got {sarif_raw_cards}"

            router_ticket_cards = [it for it in inbox["items"] if it["kind"] == "router_ticket"]
            # 1 coalesced git_commit ticket (x4) + 1 coalesced sarif_regression ticket (x4) = 2 tickets total
            assert len(router_ticket_cards) == 2
            sarif_tkt_card = next(
                it for it in router_ticket_cards if it["meta"].get("event_kind") == "sarif_regression"
            )
            assert sarif_tkt_card["meta"]["occurrence_count"] == 4
            assert len(sarif_tkt_card["meta"]["finding_ids"]) == 4
            # Both tickets target core-service in category 'approvals' -> 1 consolidated Repo Category group!
            assert inbox["total_groups"] == 1
            assert inbox["groups"][0]["group_key"] == "repo:core-service:approvals"
            assert inbox["groups"][0]["item_count"] == 2
            assert inbox["groups"][0]["total_occurrences"] == 8
