from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.control_plane.llm_governor import parse_agy_usage_output
from agent_hub.models import ControlPlaneQuotaPolicyRecord
from agent_hub.server import create_app


def test_parse_agy_usage_output_extracts_tightest_window() -> None:
    sample = (
        "[agy-route] tier=low | gemini=42.0% 3p=100.0%\n"
        "Gemini Models\tWeekly Limit Remaining\t42%\t2026-12-13T00:28:30Z\n"
        "Gemini Models\tFive Hour Limit Remaining\t53%\t2026-12-11T20:08:49Z\n"
        "Claude and GPT models\tWeekly Limit Remaining\t100%\t\n"
        "Claude and GPT models\tFive Hour Limit Remaining\t100%\t\n"
    )
    parsed = parse_agy_usage_output(sample)
    assert parsed is not None
    assert parsed["remaining_pct"] == 42.0
    assert parsed["reset_at"] == "2026-12-13T00:28:30Z"
    assert "Gemini 7d: 42%" in parsed["label"]
    assert "Gemini 5h: 53%" in parsed["label"]
    assert len(parsed["windows"]) == 4

    assert parse_agy_usage_output("no usage rows here") is None


@pytest.mark.asyncio
async def test_control_plane_orchestrator_quotas_goals_agents_and_upgrades(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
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
            # 1. Overview bootstraps always-on conductor, specialist agents, and core goals
            ov = (await client.get("/api/control-plane")).json()
            assert ov["state"]["enabled"] is True
            assert ov["state"]["soft_reserve_pct"] == 25.0
            assert ov["state"]["hard_reserve_pct"] == 15.0
            agent_roles = {a["role"] for a in ov["agents"]}
            assert {"conductor", "llm_governor", "app_upgrader", "reliability"}.issubset(agent_roles)
            goal_slugs = {g["slug"] for g in ov["goals"]}
            assert {"preserve-llm-quota", "maintain-reliability", "evolve-agent-hub"}.issubset(goal_slugs)

            # 2. Manual heartbeat executes deterministic probes ($0 tokens) and increments tick_count
            tick_res = await client.post("/api/control-plane/tick")
            assert tick_res.status_code == 200, tick_res.text
            tick_data = tick_res.json()
            assert tick_data["state"]["tick_count"] >= 1
            assert len(tick_data["decisions"]) >= 2

            # 3. LLM Quota Governor: soft-reroute at <= 25% and hard-reserve block/failover at <= 15%
            cp = app.state.control_plane
            await cp.db.upsert_control_plane_quota(
                ControlPlaneQuotaPolicyRecord(
                    brain_id="api:anthropic",
                    provider="anthropic",
                    display_name="Anthropic Claude",
                    daily_token_limit=100_000,
                    tokens_used_24h=80_000,  # 20% remaining -> soft_reroute (<= 25%)
                    soft_reserve_pct=25.0,
                    hard_reserve_pct=15.0,
                    effective_remaining_pct=20.0,
                    state="soft_reroute",
                )
            )
            await cp.db.upsert_control_plane_quota(
                ControlPlaneQuotaPolicyRecord(
                    brain_id="api:openai",
                    provider="openai",
                    display_name="OpenAI",
                    daily_token_limit=100_000,
                    tokens_used_24h=92_000,  # 8% remaining -> hard_reserved (<= 15%)
                    soft_reserve_pct=25.0,
                    hard_reserve_pct=15.0,
                    effective_remaining_pct=8.0,
                    state="hard_reserved",
                )
            )
            await cp.db.upsert_control_plane_quota(
                ControlPlaneQuotaPolicyRecord(
                    brain_id="api:ollama",
                    provider="ollama",
                    display_name="Ollama Local",
                    effective_remaining_pct=100.0,
                    state="unlimited",
                )
            )

            # 3a. Soft-reroute shifts api:anthropic -> api:ollama
            chk_soft = (
                await client.post(
                    "/api/control-plane/quotas/check",
                    json={
                        "brain_id": "api:anthropic",
                        "candidate_brain_ids": ["api:anthropic", "api:openai", "api:ollama"],
                        "priority": "background",
                        "allow_reroute": True,
                    },
                )
            ).json()
            assert chk_soft["allowed"] is True
            assert chk_soft["rerouted"] is True
            assert chk_soft["selected_brain_id"] == "api:ollama"
            assert chk_soft["state"] == "soft_reroute"

            # 3b. Hard-reserved fails over when healthy alternative exists
            chk_hard_failover = (
                await client.post(
                    "/api/control-plane/quotas/check",
                    json={
                        "brain_id": "api:openai",
                        "candidate_brain_ids": ["api:openai", "api:ollama"],
                        "priority": "background",
                        "allow_reroute": True,
                    },
                )
            ).json()
            assert chk_hard_failover["allowed"] is True
            assert chk_hard_failover["rerouted"] is True
            assert chk_hard_failover["selected_brain_id"] == "api:ollama"

            # 3c. Hard-reserved BLOCKS background call when NO healthy alternative exists
            chk_hard_block = (
                await client.post(
                    "/api/control-plane/quotas/check",
                    json={
                        "brain_id": "api:openai",
                        "candidate_brain_ids": ["api:openai"],
                        "priority": "background",
                        "allow_reroute": True,
                    },
                )
            ).json()
            assert chk_hard_block["allowed"] is False
            assert chk_hard_block["selected_brain_id"] is None
            assert "hard reserve" in chk_hard_block["reason"].lower()

            # 3d. Explicit interactive manual override is still allowed with a warning
            chk_interactive = (
                await client.post(
                    "/api/control-plane/quotas/check",
                    json={
                        "brain_id": "api:openai",
                        "candidate_brain_ids": ["api:openai"],
                        "priority": "interactive",
                        "allow_reroute": False,
                    },
                )
            ).json()
            assert chk_interactive["allowed"] is True
            assert chk_interactive["selected_brain_id"] == "api:openai"

            # 3e. Update quota guardrails via PUT
            upd_q = (
                await client.put(
                    "/api/control-plane/quotas/api:openai",
                    json={"daily_token_limit": 2_000_000, "soft_reserve_pct": 30.0, "hard_reserve_pct": 10.0},
                )
            ).json()
            assert upd_q["daily_token_limit"] == 2_000_000
            assert upd_q["state"] == "healthy"

            # 4. Expandable Core Goals CRUD + protection for built-in core goals
            g_create = await client.post(
                "/api/control-plane/goals",
                json={
                    "title": "Monitor nightly dependency CVEs",
                    "description": "Watch repo SBOM tags for new critical CVEs.",
                    "category": "security",
                    "priority": 25,
                },
            )
            assert g_create.status_code == 200, g_create.text
            gid = g_create.json()["id"]

            g_patch = await client.patch(
                f"/api/control-plane/goals/{gid}",
                json={"status": "paused", "priority": 15},
            )
            assert g_patch.status_code == 200
            assert g_patch.json()["status"] == "paused"
            assert g_patch.json()["priority"] == 15

            # Core goal cannot be deleted
            del_core = await client.delete("/api/control-plane/goals/cpg_preserve_llm_quota")
            assert del_core.status_code == 400
            # Custom goal can be deleted
            del_custom = await client.delete(f"/api/control-plane/goals/{gid}")
            assert del_custom.status_code == 200 and del_custom.json()["deleted"] is True

            # 5. Spawn custom Specialist Agent & toggle enabled
            ag_res = await client.post(
                "/api/control-plane/agents",
                json={
                    "name": "CVE Watchtower Agent",
                    "role": "custom",
                    "description": "Monitors SBOM dependencies for critical advisories.",
                    "brain_preference": "local-first",
                    "capabilities": ["sbom_scan", "cve_triage"],
                },
            )
            assert ag_res.status_code == 200, ag_res.text
            ag_id = ag_res.json()["id"]
            ag_upd = await client.patch(f"/api/control-plane/agents/{ag_id}", json={"enabled": False})
            assert ag_upd.status_code == 200 and ag_upd.json()["enabled"] is False

            # 6. App Upgrade Proposal surfaces in Human Attention Inbox and can be resolved
            up_res = await client.post(
                "/api/control-plane/upgrades",
                json={
                    "title": "Add OpenRouter credit balance polling",
                    "objective": "Poll OpenRouter /api/v1/credits in LLMGovernor and add regression tests.",
                    "launch_campaign": False,
                },
            )
            assert up_res.status_code == 200, up_res.text
            up = up_res.json()
            assert up["action_kind"] == "upgrade_proposal"
            assert up["status"] == "pending_approval"
            assert up["worktree_branch"].startswith("agent-hub/cp-upgrade-")

            inbox = (await client.get("/api/attention/inbox")).json()
            assert any(it["kind"] == "control_plane_upgrade" and it["subject_id"] == up["id"] for it in inbox["items"])

            res_up = await client.post(
                f"/api/control-plane/actions/{up['id']}/resolve",
                json={"decision": "approved", "notes": "Verified and ready to merge."},
            )
            assert res_up.status_code == 200
            assert res_up.json()["status"] == "approved"

            # 7. Pause & Resume conductor
            paused = (await client.post("/api/control-plane/pause")).json()
            assert paused["paused"] is True and paused["status"] == "paused"
            resumed = (await client.post("/api/control-plane/resume")).json()
            assert resumed["paused"] is False and resumed["status"] == "running"
