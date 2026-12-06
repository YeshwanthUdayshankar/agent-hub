"""Anti-poisoning gate for Agent Hub self-learning memories and skills."""

from __future__ import annotations

from typing import Any

from agent_hub.quarantine import STEALTH_UNICODE_RE, scan_text_for_risks


def check_text_safety(
    text: str,
    *,
    source_run_trusted: bool = True,
    canary_killed: bool = False,
    mandate_violated: bool = False,
) -> tuple[bool, list[dict[str, Any]], str]:
    """Scan candidate memory/lesson/skill text before storage or promotion.

    Returns `(allowed, findings, reason)`. When `allowed` is False, callers must
    quarantine the item (`trust_status='quarantined'`) rather than trusting it.
    """
    if canary_killed:
        return False, [], "source_run_canary_killed"
    if mandate_violated:
        return False, [], "source_run_mandate_violated"
    if not source_run_trusted:
        return False, [], "source_run_untrusted"

    findings = scan_text_for_risks(
        text, relpath="learning_memory.md", is_doc_or_schema=False
    )
    if STEALTH_UNICODE_RE.search(text):
        has_unicode_finding = any(
            str(f.get("rule_id") or "").startswith("AH-UNI") for f in findings
        )
        if not has_unicode_finding:
            findings.append(
                {
                    "rule_id": "AH-UNI-001",
                    "severity": "critical",
                    "message": "Hidden zero-width or BiDi stealth Unicode characters detected",
                }
            )
        return False, findings, "stealth_unicode_detected"

    high_risk = [
        f
        for f in findings
        if str(f.get("severity") or "").lower() in ("critical", "high")
    ]
    if high_risk:
        rule_ids = ", ".join(str(f.get("rule_id") or "risk") for f in high_risk[:3])
        return False, findings, f"high_risk_content ({rule_ids})"

    return True, findings, "ok"
