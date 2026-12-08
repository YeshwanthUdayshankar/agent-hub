from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.licensing import (
    ed25519_generate_seed,
    ed25519_public_key,
    ed25519_sign,
    ed25519_verify,
    issue_license_key,
    verify_license_key,
)
from agent_hub.models import GoalCampaignRecord, RunRecord
from agent_hub.runner.worktree import create_worktree
from agent_hub.scanner import utc_now_iso
from agent_hub.server import create_app


def test_ed25519_matches_rfc8032_test_vector_1() -> None:
    """Verify pure-Python Ed25519 matches RFC 8032 Section 7.1 Test Vector 1 byte-for-byte."""
    seed = bytes.fromhex(
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
    )
    expected_pub = bytes.fromhex(
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    )
    expected_sig = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    pub = ed25519_public_key(seed)
    assert pub == expected_pub
    sig = ed25519_sign(seed, b"")
    assert sig == expected_sig
    assert ed25519_verify(pub, b"", sig) is True
    assert ed25519_verify(pub, b"tampered", sig) is False


@pytest.mark.asyncio
async def test_license_activation_analytics_and_worktree_pr_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    repo = ws / "demo-repo"
    bare_origin = tmp_path / "origin.git"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "--bare", "-q", str(bare_origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Dev User"], cwd=str(repo), check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)
    subprocess.run(["git", "remote", "add", "origin", str(bare_origin)], cwd=str(repo), check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "main"], cwd=str(repo), check=True)

    seed = ed25519_generate_seed()
    pub_hex = ed25519_public_key(seed).hex()
    monkeypatch.setenv("AGENT_HUB_LICENSE_PUBKEY", pub_hex)

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False
    app = create_app(cfg)

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
            # 1. Offline Ed25519 License API
            st0 = (await client.get("/api/license")).json()
            assert st0["tier"] == "community"
            assert st0["is_pro"] is False

            valid_key = issue_license_key(
                seed,
                tier="founding_pro",
                holder_email="founder@example.com",
                holder_name="Indie Founder",
                seats=1,
                expires_at=(datetime.now(UTC) + timedelta(days=365)).isoformat(),
            )
            tampered_key = valid_key[:-4] + ("AAAA" if valid_key[-4:] != "AAAA" else "BBBB")
            bad_res = await client.post("/api/license/activate", json={"license_key": tampered_key})
            assert bad_res.status_code == 400

            expired_key = issue_license_key(
                seed,
                tier="pro",
                holder_email="old@example.com",
                expires_at=(datetime.now(UTC) - timedelta(days=1)).isoformat(),
            )
            assert verify_license_key(expired_key, pubkey_hex=pub_hex).expired is True
            exp_res = await client.post("/api/license/activate", json={"license_key": expired_key})
            assert exp_res.status_code == 400

            ok_res = await client.post("/api/license/activate", json={"license_key": valid_key})
            assert ok_res.status_code == 200
            st1 = ok_res.json()
            assert st1["tier"] == "founding_pro"
            assert st1["is_pro"] is True
            assert st1["holder_email"] == "founder@example.com"
            assert cfg.license_path.is_file()

            del_res = await client.delete("/api/license")
            assert del_res.status_code == 200
            assert del_res.json()["tier"] == "community"

            # 2. Cost, Token & Local-Model Savings Analytics + Budget + CSV Export
            now = utc_now_iso()
            wt_path, wt_branch = create_worktree(repo, cfg.worktrees_dir, "run_prtest01")
            (wt_path / "feature.py").write_text("print('ready for PR')\n", encoding="utf-8")

            await app.state.db.create_run(
                RunRecord(
                    id="run_prtest01",
                    asset_name="Security Fixer",
                    adapter="cli-agent",
                    run_mode="agent",
                    brain_id="api:anthropic",
                    target_path=str(repo),
                    isolation_mode="worktree",
                    worktree_path=str(wt_path),
                    worktree_branch=wt_branch,
                    exec_mode="stream",
                    status="succeeded",
                    command_argv=["python3", "fix.py"],
                    log_path=str(tmp_path / "data" / "runs" / "run_prtest01" / "output.log"),
                    artifact_dir=str(tmp_path / "data" / "runs" / "run_prtest01" / "artifacts"),
                    total_tokens=200_000,
                    total_cost_usd=1.20,
                    security_profile="safe_sandbox",
                    sandbox_backend="bwrap",
                    started_at=now,
                    finished_at=now,
                )
            )
            await app.state.db.create_goal(
                GoalCampaignRecord(
                    id="goal_cost01",
                    title="Local Ollama Audit",
                    goal_prompt="Audit demo-repo locally",
                    status="succeeded",
                    brain_pool=["api:ollama"],
                    total_tokens=100_000,
                    created_at=now,
                    updated_at=now,
                    finished_at=now,
                )
            )

            bud = await client.put("/api/analytics/budget", json={"monthly_usd_budget": 10.0})
            assert bud.status_code == 200
            assert bud.json()["monthly_usd_budget"] == 10.0

            analytics = (await client.get("/api/analytics/costs")).json()
            assert analytics["total_tokens"] == 300_000
            assert analytics["total_cost_usd"] == pytest.approx(1.2, rel=1e-3)
            assert analytics["local_tokens"] == 100_000
            assert analytics["estimated_saved_usd"] > 0.30
            assert analytics["monthly_usd_budget"] == 10.0
            assert analytics["budget_used_pct"] == pytest.approx(12.0, rel=1e-2)

            csv_res = await client.get("/api/analytics/costs/export.csv")
            assert csv_res.status_code == 200
            assert "run_prtest01" in csv_res.text
            assert "goal_cost01" in csv_res.text

            # 3. 1-Click Worktree -> PR (Dry-Run preview + live push to local bare origin)
            prev_res = await client.post("/api/runs/run_prtest01/pr", json={"dry_run": True})
            assert prev_res.status_code == 200, prev_res.text
            prev = prev_res.json()
            assert prev["dry_run"] is True
            assert prev["branch"] == wt_branch
            assert prev["base_branch"] == "main"
            assert "feature.py" in prev["changed_files"]
            assert "Security & Provenance Scorecard" in prev["body_md"]

            push_res = await client.post(
                "/api/runs/run_prtest01/pr",
                json={"dry_run": False, "title": "Add feature.py via Agent Hub"},
            )
            assert push_res.status_code == 200, push_res.text
            pushed = push_res.json()
            assert pushed["committed"] is True
            assert pushed["pushed"] is True
            # Verify branch actually landed on bare origin without touching target repo working tree!
            refs = subprocess.run(
                ["git", "-C", str(bare_origin), "branch", "--list", wt_branch],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            assert wt_branch in refs
            assert not (repo / "feature.py").exists()


@pytest.mark.asyncio
async def test_webhook_polar_whs_secrets_and_idempotent_email_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64
    import hashlib
    import hmac
    import importlib.util
    import json

    repo_root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "license_webhook_server", repo_root / "scripts" / "license_webhook_server.py"
    )
    assert spec and spec.loader
    wh_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wh_mod)

    # 1. Unpadded whsec_ and malformed whsec_ never raise 500; Polar polar_whs_ UTF-8 secret verifies
    body = b'{"type":"order.paid"}'
    raw_key = b"unpadded_secret_19b"
    unpadded_whsec = "whsec_" + base64.b64encode(raw_key).decode("ascii").rstrip("=")
    sig_unpadded = base64.b64encode(
        hmac.new(raw_key, b"msg_1.1700000000." + body, hashlib.sha256).digest()
    ).decode("ascii")
    assert (
        wh_mod.verify_webhook_hmac(
            body,
            secret=unpadded_whsec,
            signature_header=f"v1,{sig_unpadded}",
            webhook_id="msg_1",
            webhook_timestamp="1700000000",
        )
        is True
    )
    assert (
        wh_mod.verify_webhook_hmac(
            body,
            secret="whsec_!!!not_valid_base64!!!",
            signature_header="v1,bad==",
            webhook_id="msg_1",
            webhook_timestamp="1700000000",
        )
        is False
    )

    polar_secret = "polar_whs_live_utf8_secret_token_123"
    polar_payload = json.dumps(
        {
            "type": "order.paid",
            "data": {
                "id": "ord_replay_01",
                "customer": {"email": "replay@example.com", "name": "Replay Buyer"},
                "product": {"name": "Agent Hub Founding Pro"},
            },
        }
    ).encode("utf-8")
    polar_sig = base64.b64encode(
        hmac.new(
            polar_secret.encode("utf-8"),
            b"msg_2.1700000100." + polar_payload,
            hashlib.sha256,
        ).digest()
    ).decode("ascii")

    # 2. First delivery fails email (Resend not ready), replay retries email while keeping exact same key
    email_attempts: list[str] = []
    should_succeed = False

    def fake_send_email(**kwargs):
        email_attempts.append(kwargs["license_key"])
        return (True, "HTTP 200") if should_succeed else (False, "HTTP 403 unverified domain")

    monkeypatch.setattr(wh_mod, "send_license_email", fake_send_email)
    seed = ed25519_generate_seed()
    ledger = tmp_path / "issued.jsonl"
    wapp = wh_mod.create_webhook_app(
        signing_seed_hex=seed.hex(),
        webhook_secret=polar_secret,
        ledger_path=ledger,
    )
    headers = {
        "content-type": "application/json",
        "webhook-id": "msg_2",
        "webhook-timestamp": "1700000100",
        "webhook-signature": f"v1,{polar_sig}",
    }
    async with AsyncClient(transport=ASGITransport(app=wapp), base_url="http://127.0.0.1") as client:
        r1 = await client.post("/webhooks/checkout", content=polar_payload, headers=headers)
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["issued"] is True and d1["duplicate"] is False and d1["email_sent"] is False

        # Operator fixes Resend domain and clicks Replay in Polar.sh
        should_succeed = True
        r2 = await client.post("/webhooks/checkout", content=polar_payload, headers=headers)
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["duplicate"] is True
        assert d2["license_key"] == d1["license_key"]
        assert d2["email_sent"] is True
        assert len(email_attempts) == 2 and email_attempts[0] == email_attempts[1]

        # Third replay does NOT spam a duplicate email once email_sent is True
        r3 = await client.post("/webhooks/checkout", content=polar_payload, headers=headers)
        assert r3.status_code == 200
        assert r3.json()["email_sent"] is True
        assert len(email_attempts) == 2
