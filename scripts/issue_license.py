#!/usr/bin/env python3
"""Issue offline-verifiable Ed25519 license keys for Agent Hub Indie Pro / Team.

Examples:
    # 1. Generate a brand-new Ed25519 signing keypair (keep seed secret!)
    python3 scripts/issue_license.py keygen

    # 2. Issue a Founding Member Pro key (valid 1 year)
    python3 scripts/issue_license.py sign \
      --seed-hex <64-hex-char-private-seed> \
      --tier founding_pro \
      --email alice@example.com \
      --name "Alice Dev" \
      --days 365
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta

from agent_hub.licensing import (
    ed25519_generate_seed,
    ed25519_public_key,
    issue_license_key,
    verify_license_key,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Agent Hub offline Ed25519 license issuer.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("keygen", help="Generate a new 32-byte Ed25519 seed and public key.")

    sign_p = sub.add_parser("sign", help="Sign a new AHPRO-... license key.")
    sign_p.add_argument("--seed-hex", required=True, help="64-hex-char Ed25519 private seed.")
    sign_p.add_argument(
        "--tier",
        default="pro",
        choices=["pro", "founding_pro", "team", "enterprise"],
    )
    sign_p.add_argument("--email", required=True)
    sign_p.add_argument("--name", default="")
    sign_p.add_argument("--seats", type=int, default=1)
    sign_p.add_argument("--days", type=int, default=365, help="Validity window in days (0 = perpetual).")

    args = parser.parse_args()
    if args.cmd == "keygen":
        seed = ed25519_generate_seed()
        pub = ed25519_public_key(seed)
        print(f"PRIVATE_SEED_HEX={seed.hex()}")
        print(f"PUBLIC_KEY_HEX={pub.hex()}")
        return 0

    seed = bytes.fromhex(args.seed_hex.strip())
    pub = ed25519_public_key(seed)
    exp = (
        (datetime.now(UTC) + timedelta(days=args.days)).isoformat()
        if args.days and args.days > 0
        else None
    )
    key = issue_license_key(
        seed,
        tier=args.tier,
        holder_email=args.email,
        holder_name=args.name,
        seats=args.seats,
        expires_at=exp,
    )
    # Self-verify immediately
    st = verify_license_key(key, pubkey_hex=pub.hex())
    print(f"PUBLIC_KEY_HEX={pub.hex()}")
    print(f"LICENSE_ID={st.license_id}")
    print(f"TIER={st.tier} ({st.plan_label}) | EXPIRES={st.expires_at or 'never'}")
    print(f"LICENSE_KEY={key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
