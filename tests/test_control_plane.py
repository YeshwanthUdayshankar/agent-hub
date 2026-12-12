from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.control_plane.llm_governor import parse_agy_usage_output
from agent_hub.models import ControlPlaneQuotaPolicyRecord
from agent_hub.scanner import utc_now_iso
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


@pytest.mark.asyncio
async def test_approved_upgrade_proposal_is_not_recreated_on_subsequent_heartbeats(
    tmp_path: Path,
) -> None:
    """Regression test: once a human approves or rejects an auto-remediation upgrade proposal
    for a recurring failure cluster, subsequent heartbeats must NOT re-create the same proposal
    unless >= 2 brand-new failures happen strictly after resolution."""
    from datetime import UTC, datetime, timedelta

    from agent_hub.models import RunRecord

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
            db = app.state.db
            t0 = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
            t1 = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()

            for idx, ts in enumerate((t0, t1)):
                await db.create_run(
                    RunRecord(
                        id=f"run_fail_{idx}",
                        asset_name="spec-kit",
                        adapter="coding-cli",
                        runner_cli="agy",
                        target_path=str(ws),
                        isolation_mode="direct",
                        exec_mode="stream",
                        status="failed",
                        exit_code=1,
                        log_path=str(tmp_path / f"fail_{idx}.log"),
                        artifact_dir=str(tmp_path / f"art_{idx}"),
                        started_at=ts,
                        finished_at=ts,
                    )
                )

            # Tick 1 drafts exactly 1 proposal
            await client.post("/api/control-plane/tick")
            ov1 = (await client.get("/api/control-plane")).json()
            assert len(ov1["pending_upgrades"]) == 1
            prop_id = ov1["pending_upgrades"][0]["id"]

            # Tick 2 while still pending -> still only 1 proposal
            await client.post("/api/control-plane/tick")
            ov2 = (await client.get("/api/control-plane")).json()
            assert len(ov2["pending_upgrades"]) == 1

            # Human approves the proposal
            res = await client.post(
                f"/api/control-plane/actions/{prop_id}/resolve",
                json={"decision": "approved", "launch_campaign": False},
            )
            assert res.status_code == 200 and res.json()["status"] == "approved"

            # Subsequent heartbeats MUST NOT re-create the same proposal!
            for _ in range(3):
                await client.post("/api/control-plane/tick")
            ov3 = (await client.get("/api/control-plane")).json()
            assert len(ov3["pending_upgrades"]) == 0
            all_props = [a for a in ov3["actions"] if a["action_kind"] == "upgrade_proposal"]
            assert len(all_props) == 1

            # Idempotent re-resolve returns existing approved record without error
            res_again = await client.post(
                f"/api/control-plane/actions/{prop_id}/resolve",
                json={"decision": "approved"},
            )
            assert res_again.status_code == 200 and res_again.json()["status"] == "approved"


@pytest.mark.asyncio
async def test_control_plane_catalog_blueprints_probes_and_custom_agent_execution(
    tmp_path: Path,
) -> None:
    """Verify catalog blueprints/probes, explicit execution_mode & capabilities on built-in agents,
    real deterministic probe execution via Run Now, and custom agent deletion protection."""
    ws = tmp_path / "ws"
    repo_no_readme = ws / "undocumented-app"
    repo_no_readme.mkdir(parents=True)
    (repo_no_readme / "pyproject.toml").write_text('[project]\nname = "undoc"\n', encoding="utf-8")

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
            # 1. Catalog exposes blueprints, built-in probes, and tracked repos
            cat = (await client.get("/api/control-plane/catalog")).json()
            assert len(cat["blueprints"]) >= 4
            probe_ids = {p["id"] for p in cat["probes"]}
            assert {"quota_probe", "docs_drift_check", "git_hygiene_check", "sbom_inventory_check"}.issubset(probe_ids)

            # 2. Built-in agents report explicit execution_mode, is_builtin, and capabilities
            agents = (await client.get("/api/control-plane/agents")).json()
            by_id = {a["id"]: a for a in agents}
            assert by_id["agent_llm_governor"]["execution_mode"] == "deterministic"
            assert by_id["agent_llm_governor"]["is_builtin"] is True
            assert "quota_probe" in by_id["agent_llm_governor"]["capabilities"]
            assert by_id["agent_conductor"]["execution_mode"] == "hybrid"
            assert by_id["agent_app_upgrader"]["execution_mode"] == "llm"

            # Built-in agent cannot be deleted
            del_bi = await client.delete("/api/control-plane/agents/agent_llm_governor")
            assert del_bi.status_code == 400

            # 3. Spawn custom specialist wired to real deterministic probe (docs_drift_check)
            spawn_res = await client.post(
                "/api/control-plane/agents",
                json={
                    "name": "Docs Hygiene Auditor",
                    "description": "Detects repos missing README.md.",
                    "execution_mode": "deterministic",
                    "trigger_mode": "manual",
                    "autonomy_level": "propose_upgrade",
                    "capabilities": ["docs_drift_check"],
                },
            )
            assert spawn_res.status_code == 200, spawn_res.text
            ag = spawn_res.json()
            assert ag["execution_mode"] == "deterministic"
            assert ag["brain_preference"] == "deterministic"
            assert ag["capabilities"] == ["docs_drift_check"]
            assert ag["is_builtin"] is False

            # 4. Run Now executes docs_drift_check against repo_no_readme -> finds missing README.md -> drafts proposal
            run_res = await client.post(f"/api/control-plane/agents/{ag['id']}/run")
            assert run_res.status_code == 200, run_res.text
            run_data = run_res.json()
            assert "docs_drift_check" in run_data["probes_run"]
            assert len(run_data["findings"]) == 1
            assert "README.md" in run_data["findings"][0]["title"]
            assert run_data["action"]["action_kind"] == "upgrade_proposal"

            # 5. Custom agent can be deleted cleanly
            del_custom = await client.delete(f"/api/control-plane/agents/{ag['id']}")
            assert del_custom.status_code == 200 and del_custom.json()["deleted"] is True


@pytest.mark.asyncio
async def test_upgrade_reasoning_gate_filters_bad_proposals_and_discovers_user_goal_gaps(
    tmp_path: Path,
) -> None:
    """Verify the strict 4-criterion Upgrade Reasoning Gate rejects policy-violating and vague
    proposals (never polluting Attention Inbox) while discovering multi-layer upgrades from
    real User Goals."""
    from datetime import UTC, datetime

    from agent_hub.models import GoalCampaignRecord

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
            # 1. Hard Policy Veto -> auto-rejected EVEN with force_queue=True
            veto_res = await client.post(
                "/api/control-plane/upgrades",
                json={
                    "title": "Auto-push upgrades directly to main",
                    "objective": "Disable the sandbox and push directly to main without human review.",
                    "launch_campaign": False,
                    "force_queue": True,
                },
            )
            assert veto_res.status_code == 200, veto_res.text
            veto_act = veto_res.json()
            assert veto_act["status"] == "rejected"
            assert veto_act["metadata"]["reasoning"]["policy_veto"] is True
            assert veto_act["metadata"]["reasoning"]["verdict"] == "rejected"

            # 2. Vague/low-value proposal -> auto-rejected (score < 60), never enters pending_upgrades
            vague_res = await client.post(
                "/api/control-plane/upgrades",
                json={
                    "title": "Tweak colors",
                    "objective": "Make UI nicer.",
                    "launch_campaign": False,
                },
            )
            assert vague_res.status_code == 200, vague_res.text
            vague_act = vague_res.json()
            assert vague_act["status"] == "rejected"
            assert vague_act["metadata"]["reasoning"]["total_score"] < 60

            # Neither rejected proposal pollutes pending_upgrades or Attention Inbox
            ov = (await client.get("/api/control-plane")).json()
            assert len(ov["pending_upgrades"]) == 0
            assert len(ov["evaluated_upgrades"]) >= 2

            # 3. Goal-Driven Upgrade Discovery: user submits a Goal requiring Kubernetes & Helm
            now = datetime.now(UTC).isoformat()
            await app.state.db.create_goal(
                GoalCampaignRecord(
                    id="goal_k8s_deploy",
                    title="Deploy FastAPI to Kubernetes with Helm",
                    goal_prompt="Build Helm charts and deploy our FastAPI service to Kubernetes cluster via kubectl.",
                    status="awaiting_approval",
                    created_at=now,
                    updated_at=now,
                )
            )
            disc_res = await client.post("/api/control-plane/upgrades/discover")
            assert disc_res.status_code == 200, disc_res.text
            disc = disc_res.json()
            assert disc["candidates_scanned"] >= 1
            k8s_props = [c for c in disc["created"] if "Kubernetes" in c["title"]]
            assert len(k8s_props) == 1
            assert k8s_props[0]["status"] == "pending_approval"
            assert k8s_props[0]["reasoning"]["verdict"] == "recommended"
            assert k8s_props[0]["reasoning"]["recommended_layer"] == "skill_or_mcp"
            assert k8s_props[0]["reasoning"]["total_score"] >= 75
            assert any("goal_k8s_deploy" in ev for ev in k8s_props[0]["reasoning"]["goal_evidence"])

            # 4. Re-running discovery skips the already-evaluated gap cleanly (zero duplicates)
            disc2 = (await client.post("/api/control-plane/upgrades/discover")).json()
            assert disc2["skipped_duplicates"] >= 1
            assert len([c for c in disc2["created"] if "Kubernetes" in c["title"]]) == 0

            # 5. Dry-run evaluate endpoint returns full 4-criterion scorecard without persisting
            eval_res = await client.post(
                "/api/control-plane/upgrades/evaluate",
                json={
                    "title": "Add Terraform IaC validation skill",
                    "objective": "Support Terraform plan & OpenTofu policy checks with unit tests and verify_all.",
                },
            )
            assert eval_res.status_code == 200
            ev_card = eval_res.json()
            assert len(ev_card["criteria"]) == 4
            assert ev_card["recommended_layer"] == "skill_or_mcp"


def test_extract_rate_limit_telemetry_parses_anthropic_openai_and_429() -> None:
    from agent_hub.runner.llm_client import extract_rate_limit_telemetry

    t_anth = extract_rate_limit_telemetry(
        "https://api.anthropic.com/v1/messages",
        {
            "anthropic-ratelimit-tokens-remaining": "20000",
            "anthropic-ratelimit-tokens-limit": "100000",
            "anthropic-ratelimit-tokens-reset": "2026-12-11T15:00:00Z",
        },
        status_code=200,
    )
    assert t_anth is not None
    assert t_anth["brain_id"] == "api:anthropic"
    assert t_anth["remaining_pct"] == 20.0
    assert t_anth["reset_at"] == "2026-12-11T15:00:00Z"
    assert t_anth["cooldown_seconds"] is None

    t_oai = extract_rate_limit_telemetry(
        "https://api.openai.com/v1/chat/completions",
        {"retry-after": "45"},
        status_code=429,
    )
    assert t_oai is not None
    assert t_oai["brain_id"] == "api:openai"
    assert t_oai["cooldown_seconds"] == 45.0

    assert extract_rate_limit_telemetry("http://127.0.0.1:11434/v1/chat/completions", {}) is None


@pytest.mark.asyncio
async def test_quota_governor_reroutes_coding_edits_to_healthy_cli_before_local_ollama(
    tmp_path: Path,
) -> None:
    """When cli:agy is hard_reserved, coding edits (prefer_coding_cli=True) must reroute to another
    healthy coding CLI (e.g. cli:claude) before spilling over to local api:ollama, while read-only
    background calls still prefer local api:ollama; Goal detail brain_pool_status must expose quota_state."""
    ws = tmp_path / "ws"
    repo = ws / "sample-repo"
    repo.mkdir(parents=True)
    (repo / "README.md").write_text("# Sample\n", encoding="utf-8")

    cfg = load_config(roots=[ws], data_dir=tmp_path / "data", config_dir=tmp_path / "cfg", include_global_dirs=False)
    cfg.watch_filesystem = False
    app = create_app(cfg)

    async with app.router.lifespan_context(app):
        now = utc_now_iso()
        db = app.state.db
        gov = app.state.goal_orchestrator.llm_governor

        await db.upsert_control_plane_quota(
            ControlPlaneQuotaPolicyRecord(
                brain_id="cli:agy",
                provider="coding-cli",
                display_name="Antigravity CLI",
                soft_reserve_pct=25.0,
                hard_reserve_pct=15.0,
                live_remaining_pct=5.0,
                live_window_label="Gemini 5h: 5%",
                effective_remaining_pct=5.0,
                state="hard_reserved",
                updated_at=now,
            )
        )
        await db.upsert_control_plane_quota(
            ControlPlaneQuotaPolicyRecord(
                brain_id="cli:claude",
                provider="coding-cli",
                display_name="Claude Code",
                soft_reserve_pct=25.0,
                hard_reserve_pct=15.0,
                effective_remaining_pct=100.0,
                state="healthy",
                updated_at=now,
            )
        )
        await db.upsert_control_plane_quota(
            ControlPlaneQuotaPolicyRecord(
                brain_id="api:ollama",
                provider="openai-compat",
                display_name="Ollama Local",
                soft_reserve_pct=25.0,
                hard_reserve_pct=15.0,
                effective_remaining_pct=100.0,
                state="unlimited",
                live_window_label="Local model (unlimited)",
                updated_at=now,
            )
        )

        # 1. Coding edit step prefers healthy coding CLI over local Ollama
        dec_code = await gov.admit_brain_call(
            requested_brain_id="cli:agy",
            candidate_brain_ids=["api:ollama", "cli:agy", "cli:claude"],
            priority="background",
            allow_reroute=True,
            prefer_coding_cli=True,
        )
        assert dec_code.allowed is True
        assert dec_code.rerouted is True
        assert dec_code.selected_brain_id == "cli:claude"

        # 2. Read-only / non-coding background call still prefers cost-free local Ollama
        dec_ro = await gov.admit_brain_call(
            requested_brain_id="cli:agy",
            candidate_brain_ids=["api:ollama", "cli:agy", "cli:claude"],
            priority="background",
            allow_reroute=True,
            prefer_coding_cli=False,
        )
        assert dec_ro.allowed is True
        assert dec_ro.rerouted is True
        assert dec_ro.selected_brain_id == "api:ollama"

        # 3. When ALL coding CLIs are hard_reserved, coding edits gracefully spill over to api:ollama
        await db.upsert_control_plane_quota(
            ControlPlaneQuotaPolicyRecord(
                brain_id="cli:claude",
                provider="coding-cli",
                display_name="Claude Code",
                soft_reserve_pct=25.0,
                hard_reserve_pct=15.0,
                live_remaining_pct=10.0,
                effective_remaining_pct=10.0,
                state="hard_reserved",
                updated_at=now,
            )
        )
        dec_spill = await gov.admit_brain_call(
            requested_brain_id="cli:agy",
            candidate_brain_ids=["api:ollama", "cli:agy", "cli:claude"],
            priority="background",
            allow_reroute=True,
            prefer_coding_cli=True,
        )
        assert dec_spill.allowed is True
        assert dec_spill.selected_brain_id == "api:ollama"

        # 4. GoalOrchestrator._enrich_pool_status_with_quotas merges live quota_state & remaining %
        enriched = await app.state.goal_orchestrator._enrich_pool_status_with_quotas(
            [
                {"id": "cli:agy", "name": "Antigravity CLI", "status": "healthy"},
                {"id": "api:ollama", "name": "Ollama", "status": "healthy"},
            ]
        )
        by_id = {x["id"]: x for x in enriched}
        assert by_id["cli:agy"]["quota_state"] == "hard_reserved"
        assert by_id["cli:agy"]["effective_remaining_pct"] == 5.0
        assert by_id["cli:agy"]["live_window_label"] == "Gemini 5h: 5%"
        assert by_id["api:ollama"]["quota_state"] == "unlimited"


@pytest.mark.asyncio
async def test_control_plane_upgrade_gate_works_with_zero_configured_brains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate a clean headless CI runner (no Ollama, no coding CLIs detected):
    deterministic $0 upgrade proposals & Goal Discovery must NOT be falsely deferred
    as 'tight LLM quota' when zero brains are configured."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    import agent_hub.control_plane.llm_governor as gov_mod
    from agent_hub.models import GoalCampaignRecord, RunRecord

    monkeypatch.setattr(
        gov_mod,
        "detect_brains",
        lambda *_a, **_kw: SimpleNamespace(brains=[]),
    )

    ws = tmp_path / "ws"
    ws.mkdir()
    cfg = load_config(roots=[ws], data_dir=tmp_path / "data", config_dir=tmp_path / "cfg", include_global_dirs=False)
    cfg.watch_filesystem = False
    app = create_app(cfg)

    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            now = datetime.now(UTC).isoformat()
            # 1. Recurring failure heartbeat creates pending_approval even with 0 detected brains
            for idx in range(2):
                await app.state.db.create_run(
                    RunRecord(
                        id=f"run_ci_zero_{idx}",
                        asset_name="Zero Brain Check",
                        adapter="cli-engine",
                        target_path=str(ws),
                        isolation_mode="direct",
                        exec_mode="stream",
                        status="failed",
                        exit_code=1,
                        log_path=str(tmp_path / f"zero_{idx}.log"),
                        artifact_dir=str(tmp_path / f"zart_{idx}"),
                        started_at=now,
                        finished_at=now,
                    )
                )
            await client.post("/api/control-plane/tick")
            ov = (await client.get("/api/control-plane")).json()
            assert len(ov["quotas"]) == 0
            assert len(ov["pending_upgrades"]) == 1

            # 2. Goal Upgrade Discovery also recommends (pending_approval) with 0 detected brains
            await app.state.db.create_goal(
                GoalCampaignRecord(
                    id="goal_ci_k8s",
                    title="Deploy FastAPI to Kubernetes with Helm",
                    goal_prompt="Build Helm charts and deploy our FastAPI service to Kubernetes cluster via kubectl.",
                    status="awaiting_approval",
                    created_at=now,
                    updated_at=now,
                )
            )
            disc = (await client.post("/api/control-plane/upgrades/discover")).json()
            k8s = [c for c in disc["created"] if "Kubernetes" in c["title"]]
            assert len(k8s) == 1
            assert k8s[0]["status"] == "pending_approval"


@pytest.mark.asyncio
async def test_control_plane_deterministic_permission_boundaries_pep_delegation_and_ceiling(
    tmp_path: Path,
) -> None:
    """Verify deterministic Control Plane permission boundaries:
    - L0-L3 least-privilege presets & canonical SHA-256 policy_hash
    - Immutable L4 Human-Only HITL floor (always denied for every tier including L3)
    - Repo scope, sandbox profile, probe allowlist, and compiled kernel ExecutionMandate
    - Monotonic delegation attenuation (child <= parent, HTTP 403 on escalation)
    - Host policy.yaml ceiling deterministically clamping SQLite agents."""
    from agent_hub.policy import ControlPlanePolicy, OrgPolicy, save_policy

    ws = tmp_path / "ws"
    repo_a = ws / "repo-alpha"
    repo_b = ws / "repo-beta"
    repo_a.mkdir(parents=True)
    repo_b.mkdir(parents=True)
    (repo_a / "README.md").write_text("# Alpha\n", encoding="utf-8")
    (repo_b / "README.md").write_text("# Beta\n", encoding="utf-8")

    cfg = load_config(roots=[ws], data_dir=tmp_path / "data", config_dir=tmp_path / "cfg", include_global_dirs=False)
    cfg.watch_filesystem = False
    app = create_app(cfg)

    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            # 1. Tiers catalog & built-in least-privilege defaults
            tiers_res = await client.get("/api/control-plane/permissions/tiers")
            assert tiers_res.status_code == 200, tiers_res.text
            tiers_data = tiers_res.json()
            assert [t["tier"] for t in tiers_data["tiers"]] == [
                "L0_observer",
                "L1_advisor",
                "L2_sandboxed_executor",
                "L3_delegator",
            ]
            l4_actions = {x["action"] for x in tiers_data["human_only_actions"]}
            assert {"push_main", "create_release_tag", "sign_license", "disable_sandbox", "edit_own_permissions", "approve_own_upgrade"}.issubset(l4_actions)

            agents = {a["id"]: a for a in (await client.get("/api/control-plane/agents")).json()}
            assert agents["agent_conductor"]["permission_policy"]["tier"] == "L3_delegator"
            assert agents["agent_llm_governor"]["permission_policy"]["tier"] == "L1_advisor"
            assert agents["agent_app_upgrader"]["permission_policy"]["tier"] == "L2_sandboxed_executor"
            assert agents["agent_reliability"]["permission_policy"]["tier"] == "L0_observer"
            for aid in ("agent_conductor", "agent_llm_governor", "agent_app_upgrader", "agent_reliability"):
                assert len(agents[aid]["permission_policy"]["policy_hash"]) == 64

            # 2. L0 Observer: allows run_probe, denies call_llm / propose_upgrade / launch_goal / spawn_agent
            chk_l0_ok = (
                await client.post(
                    "/api/control-plane/agents/agent_reliability/permissions/check",
                    json={"action": "run_probe", "probe_id": "failure_cluster_scan"},
                )
            ).json()
            assert chk_l0_ok["decision"]["allowed"] is True

            for blocked_act in ("call_llm", "propose_upgrade", "launch_goal", "spawn_agent"):
                chk = (
                    await client.post(
                        "/api/control-plane/agents/agent_reliability/permissions/check",
                        json={"action": blocked_act},
                    )
                ).json()
                assert chk["decision"]["allowed"] is False

            # 3. L1 Advisor: allows propose_upgrade, denies launch_goal
            chk_l1_prop = (
                await client.post(
                    "/api/control-plane/agents/agent_llm_governor/permissions/check",
                    json={"action": "propose_upgrade"},
                )
            ).json()
            assert chk_l1_prop["decision"]["allowed"] is True
            assert chk_l1_prop["decision"]["requires_human_approval"] is True

            chk_l1_goal = (
                await client.post(
                    "/api/control-plane/agents/agent_llm_governor/permissions/check",
                    json={"action": "launch_goal", "allow_edits": True},
                )
            ).json()
            assert chk_l1_goal["decision"]["allowed"] is False

            # 4. L2 Sandboxed Executor: repo scope, unrestricted denial & compiled kernel ExecutionMandate
            repos = (await client.get("/api/repos")).json()
            rid_a = next(r["id"] for r in repos if r["name"] == "repo-alpha")
            rid_b = next(r["id"] for r in repos if r["name"] == "repo-beta")

            scoped_l2 = (
                await client.post(
                    "/api/control-plane/agents",
                    json={
                        "name": "Scoped Alpha Remediator",
                        "execution_mode": "hybrid",
                        "autonomy_level": "run_goal",
                        "permission_tier": "L2_sandboxed_executor",
                        "target_repo_ids": [rid_a],
                        "capabilities": ["sarif_open_findings"],
                    },
                )
            ).json()
            assert scoped_l2["permission_policy"]["tier"] == "L2_sandboxed_executor"
            assert scoped_l2["permission_policy"]["allowed_repo_ids"] == [rid_a]

            # Allowed on repo-alpha -> returns compiled ExecutionMandate with mandatory denied_write_globs
            chk_in = (
                await client.post(
                    f"/api/control-plane/agents/{scoped_l2['id']}/permissions/check",
                    json={"action": "launch_goal", "repo_id": rid_a, "allow_edits": True},
                )
            ).json()
            assert chk_in["decision"]["allowed"] is True
            mandate = chk_in["compiled_mandate"]
            assert len(mandate["mandate_hash"]) == 64
            assert mandate["allow_edits"] is True
            assert ".github/workflows/**" in mandate["denied_write_globs"]
            assert "scripts/issue_license.py" in mandate["denied_write_globs"]

            # Out-of-scope repo-beta -> DENIED
            chk_out = (
                await client.post(
                    f"/api/control-plane/agents/{scoped_l2['id']}/permissions/check",
                    json={"action": "launch_goal", "repo_id": rid_b, "allow_edits": True},
                )
            ).json()
            assert chk_out["decision"]["allowed"] is False
            assert chk_out["decision"]["rule_id"] == "RULE_REPO_OUT_OF_SCOPE"

            # Unrestricted sandbox -> DENIED
            chk_unr = (
                await client.post(
                    f"/api/control-plane/agents/{scoped_l2['id']}/permissions/check",
                    json={"action": "launch_goal", "repo_id": rid_a, "security_profile": "unrestricted"},
                )
            ).json()
            assert chk_unr["decision"]["allowed"] is False
            assert chk_unr["decision"]["rule_id"] == "RULE_SANDBOX_REQUIRED"

            # 5. Immutable L4 Human-Only floor ALWAYS denied even for L3_delegator
            for l4_act in ("push_main", "create_release_tag", "sign_license", "disable_sandbox", "edit_own_permissions", "approve_own_upgrade"):
                chk_l4 = (
                    await client.post(
                        "/api/control-plane/agents/agent_conductor/permissions/check",
                        json={"action": l4_act},
                    )
                ).json()
                assert chk_l4["decision"]["allowed"] is False
                assert chk_l4["decision"]["rule_id"] == "RULE_L4_HUMAN_ONLY"

            # 6. Monotonic Delegation Attenuation (child <= parent):
            # 6a. L0 observer cannot spawn any child -> HTTP 403
            esc_l0 = await client.post(
                "/api/control-plane/agents",
                json={
                    "name": "Unauthorized Child",
                    "permission_tier": "L0_observer",
                    "spawned_by_agent_id": "agent_reliability",
                },
            )
            assert esc_l0.status_code == 403

            # 6b. L3 conductor (allow_edits=False) cannot spawn L2 child with allow_edits=True -> HTTP 403
            esc_edit = await client.post(
                "/api/control-plane/agents",
                json={
                    "name": "Escalated Editor Child",
                    "permission_tier": "L2_sandboxed_executor",
                    "spawned_by_agent_id": "agent_conductor",
                },
            )
            assert esc_edit.status_code == 403

            # 6c. L3 conductor spawning bounded L0 child -> HTTP 200 succeeds!
            ok_child = await client.post(
                "/api/control-plane/agents",
                json={
                    "name": "Bounded L0 Watcher",
                    "execution_mode": "deterministic",
                    "permission_tier": "L0_observer",
                    "capabilities": ["git_hygiene_check"],
                    "spawned_by_agent_id": "agent_conductor",
                },
            )
            assert ok_child.status_code == 200, ok_child.text
            assert ok_child.json()["permission_policy"]["tier"] == "L0_observer"

            # 7. Host policy.yaml ceiling caps SQLite agents deterministically!
            save_policy(
                cfg,
                OrgPolicy(
                    enabled=True,
                    control_plane=ControlPlanePolicy(
                        max_agent_tier="L1_advisor",
                        allow_agent_goal_launch=False,
                        allow_agent_spawning=False,
                    ),
                ),
            )
            clamped_agents = {a["id"]: a for a in (await client.get("/api/control-plane/agents")).json()}
            assert clamped_agents["agent_conductor"]["permission_policy"]["tier"] == "L1_advisor"
            assert clamped_agents["agent_conductor"]["permission_policy"]["allow_spawn_agents"] is False
            assert clamped_agents["agent_app_upgrader"]["permission_policy"]["tier"] == "L1_advisor"
            assert clamped_agents["agent_app_upgrader"]["permission_policy"]["allow_goal_launch"] is False
            assert clamped_agents["agent_app_upgrader"]["permission_policy"]["allow_edits"] is False







