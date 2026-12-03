#!/usr/bin/env python3
"""Minimal Merchant-of-Record (Polar.sh / Dodo Payments) webhook server that auto-issues
offline-verifiable Ed25519 `AHPRO-...` license keys on successful checkout.

Run locally or deploy to Fly.io / Railway / Render:
    AGENT_HUB_SIGNING_SEED_HEX=<64-hex-seed> \
    AGENT_HUB_WEBHOOK_SECRET=<whsec_...> \
    uvicorn scripts.license_webhook_server:app --host 0.0.0.0 --port 8787
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from agent_hub.licensing import LicenseTier, ed25519_public_key, issue_license_key

TIER_BY_PRODUCT_HINT: dict[str, tuple[LicenseTier, int, int]] = {
    # keyword -> (tier, seats, validity_days)
    "founding": ("founding_pro", 1, 365),
    "team": ("team", 10, 365),
    "enterprise": ("enterprise", 25, 365),
    "annual": ("pro", 1, 365),
    "monthly": ("pro", 1, 35),
    "pro": ("pro", 1, 365),
}


def verify_webhook_hmac(
    raw_body: bytes,
    *,
    secret: str,
    signature_header: str,
    webhook_id: str | None = None,
    webhook_timestamp: str | None = None,
) -> bool:
    """Verify Standard Webhooks (Polar.sh / Dodo Payments) or raw hex HMAC-SHA256 signatures."""
    if not secret or not signature_header:
        return False

    # Format A: Standard Webhooks ("v1,<base64sig>" over "{id}.{ts}.{body}")
    if webhook_id and webhook_timestamp and "v1," in signature_header:
        signed_payload = f"{webhook_id}.{webhook_timestamp}.".encode() + raw_body
        key_bytes = (
            base64.b64decode(secret.removeprefix("whsec_"))
            if secret.startswith("whsec_")
            else secret.encode("utf-8")
        )
        expected = base64.b64encode(hmac.new(key_bytes, signed_payload, hashlib.sha256).digest()).decode("ascii")
        for token in signature_header.split():
            if token.startswith("v1,") and hmac.compare_digest(token[3:], expected):
                return True
        return False

    # Format B: Direct HMAC-SHA256 hex digest (optional "sha256=" prefix)
    clean_sig = signature_header.strip().removeprefix("sha256=").lower()
    expected_hex = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest().lower()
    return hmac.compare_digest(clean_sig, expected_hex)


def parse_order_event(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize Polar.sh or Dodo Payments paid-order payloads into `(order_id, email, name, tier, seats, days)`."""
    ev_type = str(payload.get("type") or payload.get("event") or "").lower()
    paid_events = {
        "order.paid",
        "order.created",
        "subscription.active",
        "subscription.created",
        "payment.succeeded",
    }
    if ev_type and ev_type not in paid_events:
        return None

    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
    product = data.get("product") if isinstance(data.get("product"), dict) else {}
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}

    email = str(
        customer.get("email")
        or data.get("customer_email")
        or data.get("email")
        or ""
    ).strip()
    if not email:
        return None

    name = str(customer.get("name") or data.get("customer_name") or "").strip()
    order_id = str(data.get("id") or data.get("payment_id") or data.get("order_id") or "order")
    hint_blob = " ".join(
        [
            str(metadata.get("tier") or ""),
            str(product.get("name") or ""),
            str(data.get("product_name") or ""),
            str(data.get("plan") or ""),
        ]
    ).lower()

    tier: LicenseTier = "pro"
    seats = 1
    days = 365
    for kw, (t, s, d) in TIER_BY_PRODUCT_HINT.items():
        if kw in hint_blob:
            tier, seats, days = t, s, d
            break

    if metadata.get("seats"):
        try:
            seats = max(1, int(metadata["seats"]))
        except (TypeError, ValueError):
            pass

    return {
        "order_id": order_id,
        "email": email,
        "name": name,
        "tier": tier,
        "seats": seats,
        "days": days,
    }


def create_webhook_app(
    *,
    signing_seed_hex: str | None = None,
    webhook_secret: str | None = None,
    ledger_path: Path | None = None,
) -> FastAPI:
    wapp = FastAPI(title="Agent Hub License Webhook", version="1.0.0")

    @wapp.get("/health")
    async def health() -> dict[str, Any]:
        seed_hex = (signing_seed_hex or os.environ.get("AGENT_HUB_SIGNING_SEED_HEX") or "").strip()
        pub_hex = ed25519_public_key(bytes.fromhex(seed_hex)).hex() if len(seed_hex) == 64 else None
        return {"status": "ok", "signing_configured": bool(pub_hex), "public_key_hex": pub_hex}

    @wapp.post("/webhooks/checkout")
    async def checkout_webhook(request: Request) -> dict[str, Any]:
        raw_body = await request.body()
        secret = (webhook_secret or os.environ.get("AGENT_HUB_WEBHOOK_SECRET") or "").strip()
        seed_hex = (signing_seed_hex or os.environ.get("AGENT_HUB_SIGNING_SEED_HEX") or "").strip()
        if not secret or len(seed_hex) != 64:
            raise HTTPException(status_code=503, detail="Webhook secret or Ed25519 signing seed not configured.")

        sig = (
            request.headers.get("webhook-signature")
            or request.headers.get("x-dodo-signature")
            or request.headers.get("x-hub-signature-256")
            or ""
        )
        ok = verify_webhook_hmac(
            raw_body,
            secret=secret,
            signature_header=sig,
            webhook_id=request.headers.get("webhook-id"),
            webhook_timestamp=request.headers.get("webhook-timestamp"),
        )
        if not ok:
            raise HTTPException(status_code=401, detail="Invalid webhook signature.")

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

        order = parse_order_event(payload)
        if order is None:
            return {"ignored": True}

        exp = (datetime.now(UTC) + timedelta(days=order["days"])).isoformat()
        key = issue_license_key(
            bytes.fromhex(seed_hex),
            tier=order["tier"],
            holder_email=order["email"],
            holder_name=order["name"],
            seats=order["seats"],
            expires_at=exp,
            license_id=f"lic_{order['order_id'][:12]}",
        )

        record = {
            "issued_at": datetime.now(UTC).isoformat(),
            "order_id": order["order_id"],
            "email": order["email"],
            "tier": order["tier"],
            "seats": order["seats"],
            "expires_at": exp,
            "license_key": key,
        }
        out_path = ledger_path or Path(os.environ.get("AGENT_HUB_ISSUED_LEDGER", "issued_licenses.jsonl"))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

        return {
            "issued": True,
            "order_id": order["order_id"],
            "tier": order["tier"],
            "email": order["email"],
            "expires_at": exp,
            "license_key": key,
        }

    return wapp


app = create_webhook_app()
