"""Offline-verifiable RFC 8032 Ed25519 licensing engine for Agent Hub Pro / Team tiers.

Zero third-party crypto dependencies: implements pure-Python RFC 8032 Ed25519
signature verification & signing so air-gapped / local-first machines validate
license keys in <2ms without phoning home.

Key format:
    AHPRO-<base64url(canonical_json_payload)>.<base64url(64_byte_ed25519_sig)>
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from agent_hub.config import HubConfig

LicenseTier = Literal["community", "pro", "founding_pro", "team", "enterprise"]

# Default public key (32-byte Ed25519 public key, hex-encoded).
# Override via AGENT_HUB_LICENSE_PUBKEY env var for self-issued / rotated keys.
DEFAULT_LICENSE_PUBKEY_HEX = (
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
)

TIER_FEATURES: dict[LicenseTier, list[str]] = {
    "community": [
        "local_control_plane",
        "goal_orchestrator",
        "safe_sandbox",
        "mcp_bridge",
        "cost_summary",
    ],
    "pro": [
        "local_control_plane",
        "goal_orchestrator",
        "safe_sandbox",
        "mcp_bridge",
        "cost_summary",
        "cost_csv_export",
        "monthly_usd_budget",
        "worktree_pr_creator",
        "encrypted_checkpoint_sync",
    ],
    "founding_pro": [
        "local_control_plane",
        "goal_orchestrator",
        "safe_sandbox",
        "mcp_bridge",
        "cost_summary",
        "cost_csv_export",
        "monthly_usd_budget",
        "worktree_pr_creator",
        "encrypted_checkpoint_sync",
        "founding_member_badge",
    ],
    "team": [
        "local_control_plane",
        "goal_orchestrator",
        "safe_sandbox",
        "mcp_bridge",
        "cost_summary",
        "cost_csv_export",
        "monthly_usd_budget",
        "worktree_pr_creator",
        "encrypted_checkpoint_sync",
        "policy_as_code",
        "signed_audit_bundles",
        "multi_seat_team",
    ],
    "enterprise": [
        "local_control_plane",
        "goal_orchestrator",
        "safe_sandbox",
        "mcp_bridge",
        "cost_summary",
        "cost_csv_export",
        "monthly_usd_budget",
        "worktree_pr_creator",
        "encrypted_checkpoint_sync",
        "policy_as_code",
        "signed_audit_bundles",
        "multi_seat_team",
        "sso_scim",
        "siem_export",
    ],
}

# ---------------------------------------------------------------------------
# Pure-Python RFC 8032 Ed25519 (twisted Edwards curve over GF(2^255 - 19))
# ---------------------------------------------------------------------------
_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _sha512(data: bytes) -> bytes:
    return hashlib.sha512(data).digest()


def _recover_x(y: int, sign: int) -> int | None:
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = (x * _I) % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_BY = (4 * pow(5, _P - 2, _P)) % _P
_BX = _recover_x(_BY, 0)
assert _BX is not None
_B = (_BX, _BY, 1, (_BX * _BY) % _P)
_NEUTRAL = (0, 1, 1, 0)


def _point_add(
    p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (2 * _D * t1 * t2) % _P
    d = (2 * z1 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    return ((e * f) % _P, (g * h) % _P, (f * g) % _P, (e * h) % _P)


def _point_mul(s: int, pt: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    res = _NEUTRAL
    cur = pt
    while s > 0:
        if s & 1:
            res = _point_add(res, cur)
        cur = _point_add(cur, cur)
        s >>= 1
    return res


def _point_encode(pt: tuple[int, int, int, int]) -> bytes:
    x, y, z, _t = pt
    zi = pow(z, _P - 2, _P)
    x = (x * zi) % _P
    y = (y * zi) % _P
    enc = y | ((x & 1) << 255)
    return enc.to_bytes(32, "little")


def _point_decode(data: bytes) -> tuple[int, int, int, int] | None:
    if len(data) != 32:
        return None
    n = int.from_bytes(data, "little")
    sign = (n >> 255) & 1
    y = n & ((1 << 255) - 1)
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, (x * y) % _P)


def _point_equal(p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]) -> bool:
    x1, y1, z1, _ = p1
    x2, y2, z2, _ = p2
    return (x1 * z2 - x2 * z1) % _P == 0 and (y1 * z2 - y2 * z1) % _P == 0


def _clamp_scalar(digest_prefix: bytes) -> int:
    arr = bytearray(digest_prefix[:32])
    arr[0] &= 248
    arr[31] &= 127
    arr[31] |= 64
    return int.from_bytes(arr, "little")


def ed25519_generate_seed() -> bytes:
    return secrets.token_bytes(32)


def ed25519_public_key(seed: bytes) -> bytes:
    if len(seed) != 32:
        raise ValueError("Ed25519 seed must be exactly 32 bytes")
    h = _sha512(seed)
    a = _clamp_scalar(h)
    return _point_encode(_point_mul(a, _B))


def ed25519_sign(seed: bytes, message: bytes) -> bytes:
    if len(seed) != 32:
        raise ValueError("Ed25519 seed must be exactly 32 bytes")
    h = _sha512(seed)
    a = _clamp_scalar(h)
    prefix = h[32:]
    pub = _point_encode(_point_mul(a, _B))
    r = int.from_bytes(_sha512(prefix + message), "little") % _L
    r_enc = _point_encode(_point_mul(r, _B))
    k = int.from_bytes(_sha512(r_enc + pub + message), "little") % _L
    s = (r + k * a) % _L
    return r_enc + s.to_bytes(32, "little")


def ed25519_verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    if len(public_key) != 32 or len(signature) != 64:
        return False
    a_pt = _point_decode(public_key)
    r_pt = _point_decode(signature[:32])
    if a_pt is None or r_pt is None:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    k = int.from_bytes(_sha512(signature[:32] + public_key + message), "little") % _L
    lhs = _point_mul(s, _B)
    rhs = _point_add(r_pt, _point_mul(k, a_pt))
    return _point_equal(lhs, rhs)


# ---------------------------------------------------------------------------
# License Key Issuing, Parsing & Offline Verification
# ---------------------------------------------------------------------------


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


class LicenseStatus(BaseModel):
    tier: LicenseTier = "community"
    plan_label: str = "Community (MIT)"
    is_pro: bool = False
    valid: bool = True
    license_id: str | None = None
    holder_name: str | None = None
    holder_email: str | None = None
    seats: int = 1
    issued_at: str | None = None
    expires_at: str | None = None
    expired: bool = False
    features: list[str] = Field(default_factory=lambda: list(TIER_FEATURES["community"]))
    license_file: str | None = None
    error: str | None = None


def _active_pubkey_bytes(pubkey_hex: str | None = None) -> bytes:
    raw_hex = (pubkey_hex or os.environ.get("AGENT_HUB_LICENSE_PUBKEY") or DEFAULT_LICENSE_PUBKEY_HEX).strip()
    try:
        key = bytes.fromhex(raw_hex)
    except ValueError as exc:
        raise ValueError("Invalid Ed25519 public key hex") from exc
    if len(key) != 32:
        raise ValueError("Ed25519 public key must be 32 bytes (64 hex chars)")
    return key


def issue_license_key(
    seed: bytes,
    *,
    tier: LicenseTier = "pro",
    holder_email: str,
    holder_name: str = "",
    seats: int = 1,
    expires_at: str | None = None,
    license_id: str | None = None,
) -> str:
    """Sign and emit a portable offline-verifiable `AHPRO-...` license key."""
    payload: dict[str, Any] = {
        "v": 1,
        "id": license_id or f"lic_{secrets.token_hex(6)}",
        "tier": tier,
        "email": holder_email.strip(),
        "name": holder_name.strip(),
        "seats": max(1, int(seats)),
        "iat": datetime.now(UTC).isoformat(),
    }
    if expires_at:
        payload["exp"] = expires_at
    canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = ed25519_sign(seed, canonical)
    return f"AHPRO-{_b64u_encode(canonical)}.{_b64u_encode(sig)}"


def verify_license_key(
    license_key: str,
    *,
    pubkey_hex: str | None = None,
    now: datetime | None = None,
) -> LicenseStatus:
    """Verify an `AHPRO-...` license key completely offline."""
    cleaned = license_key.strip()
    if not cleaned.startswith("AHPRO-") or "." not in cleaned:
        raise ValueError("Invalid license key format (expected AHPRO-<payload>.<signature>).")
    body = cleaned[len("AHPRO-") :]
    payload_b64, sig_b64 = body.split(".", 1)
    try:
        payload_bytes = _b64u_decode(payload_b64)
        sig_bytes = _b64u_decode(sig_b64)
    except Exception as exc:
        raise ValueError("Malformed base64 encoding in license key.") from exc

    pub = _active_pubkey_bytes(pubkey_hex)
    if not ed25519_verify(pub, payload_bytes, sig_bytes):
        raise ValueError("License key signature verification failed.")

    try:
        data = json.loads(payload_bytes.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Payload must be a JSON object.")
    except Exception as exc:
        raise ValueError("Corrupted license payload JSON.") from exc

    tier_raw = str(data.get("tier") or "pro")
    tier: LicenseTier = tier_raw if tier_raw in TIER_FEATURES else "pro"  # type: ignore[assignment]
    expires_at = str(data["exp"]) if data.get("exp") else None
    expired = False
    if expires_at:
        try:
            exp_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=UTC)
            ref_now = now or datetime.now(UTC)
            expired = ref_now > exp_dt
        except ValueError:
            expired = True

    labels: dict[LicenseTier, str] = {
        "community": "Community (MIT)",
        "pro": "Indie Pro",
        "founding_pro": "Founding Member Pro",
        "team": "Team",
        "enterprise": "Enterprise",
    }
    is_pro = (tier != "community") and not expired
    effective_tier: LicenseTier = tier if is_pro else "community"

    return LicenseStatus(
        tier=tier,
        plan_label=labels[tier],
        is_pro=is_pro,
        valid=not expired,
        license_id=str(data.get("id") or "") or None,
        holder_name=str(data.get("name") or "") or None,
        holder_email=str(data.get("email") or "") or None,
        seats=max(1, int(data.get("seats") or 1)),
        issued_at=str(data.get("iat") or "") or None,
        expires_at=expires_at,
        expired=expired,
        features=list(TIER_FEATURES[effective_tier]),
        error="License key has expired; reverted to Community (MIT) tier." if expired else None,
    )


def get_license_status(cfg: HubConfig, *, pubkey_hex: str | None = None) -> LicenseStatus:
    """Read and validate the active local license key (defaults gracefully to Community MIT)."""
    lic_path: Path = cfg.license_path
    if not lic_path.is_file():
        return LicenseStatus(license_file=str(lic_path))
    try:
        raw = lic_path.read_text(encoding="utf-8").strip()
        if not raw:
            return LicenseStatus(license_file=str(lic_path))
        st = verify_license_key(raw, pubkey_hex=pubkey_hex)
        st.license_file = str(lic_path)
        return st
    except Exception as exc:
        return LicenseStatus(
            tier="community",
            plan_label="Community (MIT)",
            is_pro=False,
            valid=False,
            license_file=str(lic_path),
            error=f"Saved license key is invalid: {exc}",
        )


def activate_license_key(
    cfg: HubConfig, license_key: str, *, pubkey_hex: str | None = None
) -> LicenseStatus:
    """Validate and persist a signed license key with mode-0600 permissions."""
    st = verify_license_key(license_key, pubkey_hex=pubkey_hex)
    if st.expired:
        raise ValueError("Cannot activate an expired license key.")
    cfg.config_dir.mkdir(parents=True, exist_ok=True)
    lic_path = cfg.license_path
    lic_path.write_text(license_key.strip() + "\n", encoding="utf-8")
    try:
        os.chmod(lic_path, 0o600)
    except OSError:
        pass
    st.license_file = str(lic_path)
    return st


def deactivate_license_key(cfg: HubConfig) -> LicenseStatus:
    lic_path = cfg.license_path
    if lic_path.is_file():
        lic_path.unlink()
    return LicenseStatus(license_file=str(lic_path))
