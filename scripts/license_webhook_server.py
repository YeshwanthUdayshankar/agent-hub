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
import urllib.error
import urllib.request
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
        candidate_keys: list[bytes] = []
        for prefix in ("whsec_", "polar_whs_"):
            if secret.startswith(prefix):
                raw_b64 = secret.removeprefix(prefix)
                padded = raw_b64 + ("=" * (-len(raw_b64) % 4))
                try:
                    candidate_keys.append(base64.b64decode(padded, validate=True))
                except ValueError:
                    pass
        utf8_key = secret.encode("utf-8")
        if utf8_key not in candidate_keys:
            candidate_keys.append(utf8_key)
        tokens = [tok[3:] for tok in signature_header.split() if tok.startswith("v1,")]
        for key_bytes in candidate_keys:
            expected = base64.b64encode(
                hmac.new(key_bytes, signed_payload, hashlib.sha256).digest()
            ).decode("ascii")
            if any(hmac.compare_digest(tok_sig, expected) for tok_sig in tokens):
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


def send_license_email(
    *,
    to_email: str,
    holder_name: str,
    tier: str,
    license_key: str,
    expires_at: str,
    resend_api_key: str | None = None,
    from_email: str | None = None,
) -> tuple[bool, str]:
    """Send the issued AHPRO-... license key via Resend (stdlib HTTP, zero extra deps).

    No-ops cleanly when RESEND_API_KEY is unset so local tests & dry-runs succeed without email creds.
    """
    api_key = (resend_api_key or os.environ.get("RESEND_API_KEY") or "").strip()
    if not api_key:
        return False, "RESEND_API_KEY not configured"
    sender = (from_email or os.environ.get("AGENT_HUB_FROM_EMAIL") or "Agent Hub <licenses@agent-hub.dev>").strip()
    greeting = f"Hi {holder_name}," if holder_name else "Hi there,"
    text_body = (
        f"{greeting}\n\n"
        f"Thank you for supporting Agent Hub ({tier})!\n\n"
        f"Your offline-verifiable Ed25519 license key (valid until {expires_at[:10]}):\n\n"
        f"{license_key}\n\n"
        "How to activate (100% offline, zero phone-home):\n"
        "1. Run: uvx agent-hub-local serve --root ~/projects\n"
        "2. Open http://127.0.0.1:8765/#/settings -> License & Plan\n"
        "3. Paste your AHPRO-... key and click Activate.\n\n"
        "— Agent Hub\n"
    )
    payload = json.dumps(
        {
            "from": sender,
            "to": [to_email],
            "subject": f"Your Agent Hub {tier.replace('_', ' ').title()} License Key",
            "text": text_body,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        return False, str(exc)[:240]


def _find_existing_order(ledger_path: Path, order_id: str) -> dict[str, Any] | None:
    if not ledger_path.is_file():
        return None
    latest: dict[str, Any] | None = None
    try:
        for line in ledger_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("order_id") == order_id:
                latest = rec
    except Exception:
        return latest
    return latest


def create_webhook_app(
    *,
    signing_seed_hex: str | None = None,
    webhook_secret: str | None = None,
    ledger_path: Path | None = None,
    resend_api_key: str | None = None,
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
            or request.headers.get("x-polar-signature")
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

        out_path = ledger_path or Path(os.environ.get("AGENT_HUB_ISSUED_LEDGER", "issued_licenses.jsonl"))
        existing = _find_existing_order(out_path, order["order_id"])
        if existing is not None:
            prev_sent = bool(existing.get("email_sent"))
            email_sent = prev_sent
            if not prev_sent:
                email_sent, email_note = send_license_email(
                    to_email=existing["email"],
                    holder_name=order["name"],
                    tier=existing["tier"],
                    license_key=existing["license_key"],
                    expires_at=existing["expires_at"],
                    resend_api_key=resend_api_key,
                )
                if email_sent:
                    replay_rec = dict(existing)
                    replay_rec["email_sent"] = True
                    replay_rec["email_note"] = email_note
                    replay_rec["replayed_at"] = datetime.now(UTC).isoformat()
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    with out_path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(replay_rec) + "\n")
            return {
                "issued": True,
                "duplicate": True,
                "order_id": existing["order_id"],
                "tier": existing["tier"],
                "email": existing["email"],
                "expires_at": existing["expires_at"],
                "license_key": existing["license_key"],
                "email_sent": email_sent,
            }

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

        email_sent, email_note = send_license_email(
            to_email=order["email"],
            holder_name=order["name"],
            tier=order["tier"],
            license_key=key,
            expires_at=exp,
            resend_api_key=resend_api_key,
        )

        record = {
            "issued_at": datetime.now(UTC).isoformat(),
            "order_id": order["order_id"],
            "email": order["email"],
            "tier": order["tier"],
            "seats": order["seats"],
            "expires_at": exp,
            "license_key": key,
            "email_sent": email_sent,
            "email_note": email_note,
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

        return {
            "issued": True,
            "duplicate": False,
            "order_id": order["order_id"],
            "tier": order["tier"],
            "email": order["email"],
            "expires_at": exp,
            "license_key": key,
            "email_sent": email_sent,
        }

    return wapp


app = create_webhook_app()
