"""Tamper-evident, Ed25519 cryptographically signed Audit Bundles for Runs & Goal Campaigns.

Produces self-contained `agent-hub.audit-bundle.v1` JSON evidence packs combining
execution metadata, OS Interactions, Data-Shared provenance, approval trails, and
worktree diffs—each hashed with SHA-256 and signed with a local mode-0600 Ed25519 key.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agent_hub.config import HubConfig
from agent_hub.licensing import (
    ed25519_generate_seed,
    ed25519_public_key,
    ed25519_sign,
    ed25519_verify,
)


def _canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _sha256_hex(obj: Any) -> str:
    return hashlib.sha256(_canonical_json_bytes(obj)).hexdigest()


def load_or_create_audit_signing_seed(cfg: HubConfig) -> tuple[bytes, bytes]:
    """Return `(seed_32b, pubkey_32b)` stored with mode 0600 at `config_dir/audit-signing.key`."""
    key_path: Path = cfg.config_dir / "audit-signing.key"
    if key_path.is_file():
        raw = key_path.read_text(encoding="utf-8").strip()
        if len(raw) == 64:
            seed = bytes.fromhex(raw)
            return seed, ed25519_public_key(seed)

    cfg.config_dir.mkdir(parents=True, exist_ok=True)
    seed = ed25519_generate_seed()
    key_path.write_text(seed.hex() + "\n", encoding="utf-8")
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return seed, ed25519_public_key(seed)


def _to_json_plain(obj: Any) -> Any:
    """Convert Pydantic models / Paths / arbitrary objects into pure JSON primitives before hashing."""
    return json.loads(
        json.dumps(
            obj,
            default=lambda o: o.model_dump() if hasattr(o, "model_dump") else str(o),
        )
    )


def build_signed_audit_bundle(
    cfg: HubConfig,
    *,
    subject_kind: Literal["run", "goal", "ephemeral_audit", "gauntlet", "evolution_proposal"],
    subject_id: str,
    sections: dict[str, Any],
) -> dict[str, Any]:
    """Hash every evidence section with SHA-256 and sign the canonical manifest with Ed25519."""
    seed, pub = load_or_create_audit_signing_seed(cfg)
    plain_sections: dict[str, Any] = _to_json_plain(sections)
    section_hashes = {name: _sha256_hex(content) for name, content in sorted(plain_sections.items())}
    manifest: dict[str, Any] = {
        "schema_version": "agent-hub.audit-bundle.v1",
        "subject_kind": subject_kind,
        "subject_id": subject_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "hash_algorithm": "sha256",
        "signature_algorithm": "ed25519",
        "signer_pubkey_hex": pub.hex(),
        "section_hashes": section_hashes,
    }
    sig = ed25519_sign(seed, _canonical_json_bytes(manifest))
    return {
        "manifest": manifest,
        "signature_hex": sig.hex(),
        "sections": plain_sections,
    }


def verify_signed_audit_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Verify Ed25519 signature and per-section SHA-256 digests of an audit bundle."""
    errors: list[str] = []
    manifest = bundle.get("manifest")
    sig_hex = str(bundle.get("signature_hex") or "").strip()
    sections = bundle.get("sections")

    if not isinstance(manifest, dict) or not isinstance(sections, dict):
        return {
            "valid": False,
            "signature_valid": False,
            "sections_verified": [],
            "tampered_sections": [],
            "errors": ["Bundle must contain 'manifest' and 'sections' objects."],
        }

    pub_hex = str(manifest.get("signer_pubkey_hex") or "").strip()
    signature_valid = False
    try:
        pub = bytes.fromhex(pub_hex)
        sig = bytes.fromhex(sig_hex)
        signature_valid = ed25519_verify(pub, _canonical_json_bytes(manifest), sig)
        if not signature_valid:
            errors.append("Ed25519 manifest signature verification failed (manifest tampered).")
    except Exception as exc:
        errors.append(f"Invalid signature or public key encoding: {exc}")

    expected_hashes = manifest.get("section_hashes")
    sections_verified: list[str] = []
    tampered_sections: list[str] = []
    if not isinstance(expected_hashes, dict):
        errors.append("Manifest missing 'section_hashes'.")
    else:
        for name, expected_h in expected_hashes.items():
            if name not in sections:
                tampered_sections.append(name)
                errors.append(f"Missing section '{name}'.")
                continue
            actual_h = _sha256_hex(sections[name])
            if actual_h == expected_h:
                sections_verified.append(name)
            else:
                tampered_sections.append(name)
                errors.append(f"Section '{name}' SHA-256 mismatch (content tampered).")
        for extra_name in sections:
            if extra_name not in expected_hashes:
                tampered_sections.append(extra_name)
                errors.append(f"Unexpected unsigned section '{extra_name}'.")

    valid = signature_valid and not tampered_sections and not errors
    return {
        "valid": valid,
        "signature_valid": signature_valid,
        "subject_kind": manifest.get("subject_kind"),
        "subject_id": manifest.get("subject_id"),
        "signer_pubkey_hex": pub_hex,
        "generated_at": manifest.get("generated_at"),
        "sections_verified": sections_verified,
        "tampered_sections": tampered_sections,
        "errors": errors,
    }
