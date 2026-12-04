from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.licensing import ed25519_generate_seed, ed25519_public_key, verify_license_key
from agent_hub.models import GoalCampaignRecord, GoalInstallRequestRecord, RunRecord
from agent_hub.scanner import utc_now_iso
from agent_hub.server import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_webhook_module():
    spec = importlib.util.spec_from_file_location(
        "license_webhook_server", REPO_ROOT / "scripts" / "license_webhook_server.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.asyncio
async def test_checkout_webhook_verifies_hmac_and_issues_offline_ed25519_key(tmp_path: Path) -> None:
    wh_mod = _load_webhook_module()
    seed = ed25519_generate_seed()
    pub_hex = ed25519_public_key(seed).hex()
    raw_secret = b"test_webhook_signing_secret_bytes"
    whsec = "whsec_" + base64.b64encode(raw_secret).decode("ascii")
    ledger = tmp_path / "issued.jsonl"

    wapp = wh_mod.create_webhook_app(
        signing_seed_hex=seed.hex(),
        webhook_secret=whsec,
        ledger_path=ledger,
    )
    payload_bytes = json.dumps(
        {
            "type": "order.paid",
            "data": {
                "id": "ord_polar_991",
                "customer": {"email": "buyer@example.com", "name": "Founding Buyer"},
                "product": {"name": "Agent Hub Founding Pro Annual"},
            },
        }
    ).encode("utf-8")
    wh_id = "msg_001"
    wh_ts = "1764770000"
    sig_b64 = base64.b64encode(
        hmac.new(raw_secret, f"{wh_id}.{wh_ts}.".encode() + payload_bytes, hashlib.sha256).digest()
    ).decode("ascii")

    async with AsyncClient(transport=ASGITransport(app=wapp), base_url="http://127.0.0.1") as client:
        # Bad signature rejected
        bad = await client.post(
            "/webhooks/checkout",
            content=payload_bytes,
            headers={
                "content-type": "application/json",
                "webhook-id": wh_id,
                "webhook-timestamp": wh_ts,
                "webhook-signature": "v1,invalidSignature==",
            },
        )
        assert bad.status_code == 401

        # Valid Polar.sh Standard Webhooks signature issues verifiable Founding Pro key!
        ok = await client.post(
            "/webhooks/checkout",
            content=payload_bytes,
            headers={
                "content-type": "application/json",
                "webhook-id": wh_id,
                "webhook-timestamp": wh_ts,
                "webhook-signature": f"v1,{sig_b64}",
            },
        )
        assert ok.status_code == 200, ok.text
        data = ok.json()
        assert data["issued"] is True
        assert data["tier"] == "founding_pro"
        verified = verify_license_key(data["license_key"], pubkey_hex=pub_hex)
        assert verified.is_pro is True
        assert verified.tier == "founding_pro"
        assert verified.holder_email == "buyer@example.com"
        assert ledger.is_file() and "ord_polar_991" in ledger.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_policy_as_code_enforcement_and_signed_audit_bundles(tmp_path: Path) -> None:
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
            # 1. Save strict Policy-as-Code rules via API
            put_pol = await client.put(
                "/api/policy",
                json={
                    "enabled": True,
                    "forbid_unrestricted": True,
                    "require_sandbox_for_goals": True,
                    "forbid_unvetted_installs": True,
                    "require_human_approval_for_adaptive": True,
                    "max_goal_tokens_budget": 100000,
                    "max_monthly_usd_spend": 50.0,
                    "blocked_domains": ["*.pastebin.com", "webhook.site"],
                    "allowed_domains_only": [],
                },
            )
            assert put_pol.status_code == 200
            assert put_pol.json()["file_exists"] is True

            # Policy blocks unrestricted run (HTTP 403)
            bad_run = await client.post(
                "/api/runs",
                json={
                    "adapter": "coding-cli",
                    "target_path": str(ws),
                    "prompt": "hi",
                    "security_profile": "unrestricted",
                },
            )
            assert bad_run.status_code == 403
            assert "unrestricted" in bad_run.text.lower()

            # Policy blocks goal with forbidden domain or adaptive auto-approve (HTTP 403)
            bad_goal_dom = await client.post(
                "/api/goals",
                json={
                    "goal_prompt": "Test blocked domain",
                    "brain_pool": ["none"],
                    "security_profile": "safe_sandbox",
                    "network_allowlist": ["raw.pastebin.com"],
                },
            )
            assert bad_goal_dom.status_code == 403
            assert "pastebin.com" in bad_goal_dom.text

            bad_goal_adapt = await client.post(
                "/api/goals",
                json={
                    "goal_prompt": "Test auto-approve",
                    "brain_pool": ["none"],
                    "security_profile": "safe_sandbox",
                    "auto_approve_adaptive": True,
                },
            )
            assert bad_goal_adapt.status_code == 403

            # Policy blocks unvetted package install (HTTP 403)
            now = utc_now_iso()
            await app.state.db.create_goal(
                GoalCampaignRecord(
                    id="goal_pol01",
                    title="Policy Test Goal",
                    goal_prompt="Check policy",
                    status="awaiting_approval",
                    created_at=now,
                    updated_at=now,
                )
            )
            await app.state.db.add_goal_install_request(
                GoalInstallRequestRecord(
                    id="inst_unvet01",
                    campaign_id="goal_pol01",
                    phase=1,
                    name="Unvetted Pkg",
                    kind="cli-engine",
                    install_kind="package_cli",
                    vetted=False,
                    package_manager="pip",
                    package_name="some-random-pkg",
                    binary="some-random-pkg",
                    status="proposed",
                    created_at=now,
                )
            )
            bad_inst = await client.post(
                "/api/goals/goal_pol01/installs/inst_unvet01/approve",
                json={"confirm_package_name": "some-random-pkg"},
            )
            assert bad_inst.status_code == 403
            assert "unvetted" in bad_inst.text.lower()

            # 2. Tamper-Evident Signed Audit Bundles (Run & Goal)
            await app.state.db.create_run(
                RunRecord(
                    id="run_aud01",
                    asset_name="Audit Check",
                    adapter="cli-engine",
                    target_path=str(ws),
                    isolation_mode="direct",
                    exec_mode="stream",
                    status="succeeded",
                    command_argv=["python3", "--version"],
                    log_path=str(tmp_path / "data" / "runs" / "run_aud01" / "output.log"),
                    artifact_dir=str(tmp_path / "data" / "runs" / "run_aud01" / "artifacts"),
                    security_profile="safe_sandbox",
                    sandbox_backend="bwrap",
                    started_at=now,
                    finished_at=now,
                )
            )
            run_bundle = (await client.get("/api/runs/run_aud01/audit-bundle")).json()
            assert run_bundle["manifest"]["schema_version"] == "agent-hub.audit-bundle.v1"
            ver_ok = (await client.post("/api/audit-bundle/verify", json=run_bundle)).json()
            assert ver_ok["valid"] is True
            assert ver_ok["signature_valid"] is True
            assert "run" in ver_ok["sections_verified"]

            # Tamper with 1 field in `run` section -> verification MUST fail!
            tampered = copy.deepcopy(run_bundle)
            tampered["sections"]["run"]["security_alerts_count"] = 999
            ver_bad = (await client.post("/api/audit-bundle/verify", json=tampered)).json()
            assert ver_bad["valid"] is False
            assert "run" in ver_bad["tampered_sections"]

            # Goal audit bundle verifies cleanly too
            goal_bundle = (await client.get("/api/goals/goal_pol01/audit-bundle")).json()
            ver_goal = (await client.post("/api/audit-bundle/verify", json=goal_bundle)).json()
            assert ver_goal["valid"] is True
            assert "campaign" in ver_goal["sections_verified"]


def test_landing_site_is_clean_and_contains_install_and_pricing() -> None:
    html = (REPO_ROOT / "site" / "index.html").read_text(encoding="utf-8")
    assert "uvx agent-hub-local serve" in html
    assert "Founding Pro" in html
    assert "$79" in html
    assert "/home/" not in html and "/Users/" not in html
