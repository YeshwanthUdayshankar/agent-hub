"""Comprehensive tests for Phase 3 Adaptive Contextual Bandit Routing & Negative-Lift Pruning."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.learning import (
    build_context_pack,
    classify_task_cluster,
    find_negative_lift_candidates,
    recommend_brains,
    record_memory,
    record_routing_outcome,
    retire_negative_lift_memories,
)
from agent_hub.mcp_server import handle_mcp_jsonrpc
from agent_hub.runner.providers import ModelPool, ResolvedBrain
from agent_hub.server import create_app


def test_classify_task_cluster_and_model_pool_reorder() -> None:
    assert classify_task_cluster("Run semgrep security audit for SQLi") == "security_audit"
    assert classify_task_cluster("Run pytest and ruff lint checks") == "test_lint"
    assert classify_task_cluster("Fix failing traceback in login handler") == "bug_fix"
    assert classify_task_cluster("Refactor parser module cleanly") == "refactor"
    assert classify_task_cluster("Update Dockerfile and k8s manifest") == "infra_deploy"
    assert classify_task_cluster("Update README architecture docs") == "docs"
    assert classify_task_cluster("Brainstorm naming ideas") == "general"

    b1 = ResolvedBrain(id="cli-claude", name="Claude", kind="coding-cli", provider="claude")
    b2 = ResolvedBrain(id="ollama-qwen", name="Ollama", kind="model-api", provider="ollama")
    b3 = ResolvedBrain(id="cli-agy", name="Agy", kind="coding-cli", provider="agy")
    pool = ModelPool([b1, b2, b3])

    # Unscored b3 stays behind scored entries while keeping relative position
    new_order = pool.reorder_by_scores({"ollama-qwen": 2.0, "cli-claude": 1.0})
    assert new_order == ["ollama-qwen", "cli-claude", "cli-agy"]
    assert pool.next_healthy() is not None and pool.next_healthy().id == "ollama-qwen"


@pytest.mark.asyncio
async def test_bandit_routing_local_parity_and_negative_lift_pruning(tmp_path: Path) -> None:
    cfg = load_config(
        roots=[tmp_path],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False
    app = create_app(cfg)

    async with app.router.lifespan_context(app):
        db = app.state.db
        go = app.state.goal_orchestrator

        # 1. Cold start preserves candidate order and sets has_observations=False
        cold = await recommend_brains(
            db,
            task_text="Fix login bug in auth.py",
            candidate_brain_ids=["agy-carbon", "ollama-qwen3.5", "claude-opus"],
            repo_id="repo_auth",
        )
        assert cold["has_observations"] is False
        assert cold["local_parity_promoted"] is False
        assert cold["recommended_brain_id"] == "agy-carbon"

        # 2. Record outcomes: agy works at higher cost; claude hits security incident;
        #    ollama local achieves 3/3 (100% parity) at $0 cost -> should promote to #1!
        for _ in range(3):
            await record_routing_outcome(
                db,
                task_text="Fix traceback bug in auth handler",
                brain_id="agy-carbon",
                succeeded=True,
                repo_id="repo_auth",
                cost_usd=0.04,
                latency_s=8.0,
                human_verdict="applied",
            )
            await record_routing_outcome(
                db,
                task_text="Fix traceback bug in auth handler",
                brain_id="ollama-qwen3.5",
                succeeded=True,
                repo_id="repo_auth",
                cost_usd=0.0,
                latency_s=4.0,
                human_verdict="applied",
            )
        for _ in range(3):
            await record_routing_outcome(
                db,
                task_text="Fix traceback bug in auth handler",
                brain_id="claude-bad",
                succeeded=False,
                repo_id="repo_auth",
                security_incidents=1,
                cost_usd=0.08,
                latency_s=12.0,
            )

        rec = await recommend_brains(
            db,
            task_text="Debug crash in auth module",
            candidate_brain_ids=["agy-carbon", "claude-bad", "ollama-qwen3.5"],
            repo_id="repo_auth",
            local_parity_threshold=0.85,
        )
        assert rec["has_observations"] is True
        assert rec["local_parity_promoted"] is True
        assert rec["recommended_brain_id"] == "ollama-qwen3.5"
        assert rec["rankings"][-1]["brain_id"] == "claude-bad"

        # Rollup also works when queried globally without repo_id
        stats_global = await db.list_routing_stats(
            task_cluster="bug_fix", repo_id="*", brain_id="ollama-qwen3.5"
        )
        assert len(stats_global) == 1
        assert stats_global[0].trials == 3
        assert stats_global[0].avg_latency_s == pytest.approx(4.0)

        # 3. Negative-lift memory detection & retirement
        bad_mem, _ = await record_memory(
            db,
            scope_type="global",
            kind="lesson",
            title="Bad heuristic",
            rule_text="Always skip unit tests before committing.",
            requested_trust="trusted",
            data_dir=cfg.data_dir,
        )
        await db.vote_learning_memory(bad_mem.id, "harmful")
        await db.vote_learning_memory(bad_mem.id, "harmful")

        candidates = await find_negative_lift_candidates(db, min_votes=2, max_net_score=-1)
        assert any(m["id"] == bad_mem.id for m in candidates["negative_lift_memories"])
        assert any(r["brain_id"] == "claude-bad" for r in candidates["underperforming_routes"])

        retired = await retire_negative_lift_memories(db, [bad_mem.id])
        assert retired == [bad_mem.id]

        # Retired memory is excluded from build_context_pack
        pack = await build_context_pack(db, task="unit tests before committing")
        assert bad_mem.id not in pack["injected_memory_ids"]

        # 4. REST API + MCP tool integration
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
            tok = (await client.get("/api/session")).json()["csrf_token"]
            hdr = {"X-Agent-Hub-Token": tok}

            out_resp = await client.post(
                "/api/learning/routing/outcome",
                json={
                    "task_text": "Run pytest suite",
                    "brain_id": "agy-carbon",
                    "succeeded": True,
                    "cost_usd": 0.01,
                    "latency_s": 3.0,
                },
                headers=hdr,
            )
            assert out_resp.status_code == 200
            assert out_resp.json()["task_cluster"] == "test_lint"

            rec_resp = await client.post(
                "/api/learning/routing/recommend",
                json={
                    "task_text": "Fix bug in auth",
                    "repo_id": "repo_auth",
                    "candidate_brain_ids": ["agy-carbon", "ollama-qwen3.5"],
                },
                headers=hdr,
            )
            assert rec_resp.status_code == 200
            assert rec_resp.json()["recommended_brain_id"] == "ollama-qwen3.5"

            prune_cand = await client.get("/api/learning/pruning/candidates")
            assert prune_cand.status_code == 200
            assert len(prune_cand.json()["underperforming_routes"]) >= 1

        mcp_rec = await handle_mcp_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 20,
                "method": "tools/call",
                "params": {
                    "name": "recommend_brain",
                    "arguments": {
                        "task": "Fix auth crash",
                        "repo_id": "repo_auth",
                        "candidate_brain_ids": ["agy-carbon", "ollama-qwen3.5"],
                    },
                },
            },
            db=db,
            goal_orchestrator=go,
        )
        assert mcp_rec is not None
        assert json.loads(mcp_rec["result"]["content"][0]["text"])["recommended_brain_id"] == "ollama-qwen3.5"

        mcp_nl = await handle_mcp_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 21,
                "method": "tools/call",
                "params": {"name": "list_negative_lift", "arguments": {"min_votes": 2}},
            },
            db=db,
            goal_orchestrator=go,
        )
        assert mcp_nl is not None
        assert len(json.loads(mcp_nl["result"]["content"][0]["text"])["underperforming_routes"]) >= 1
