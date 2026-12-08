"""Deterministic evaluation engine for Agent Hub Phase 2 self-learning."""

from __future__ import annotations

import inspect
import json
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from agent_hub.db import HubDatabase
from agent_hub.models import EvalRunRecord, EvalSuiteRecord

_FENCE_RE = re.compile(
    r"```(?:json|python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE
)


def _extract_code_block(text: str) -> str:
    match = _FENCE_RE.search(text)
    if match:
        return match.group(1).strip()
    return text.strip()


def _extract_json_value(text: str) -> Any:
    candidate = _extract_code_block(text)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            return json.loads(candidate[start : end + 1])
        raise


def _run_check(check: dict[str, Any], response: str) -> tuple[bool, str]:
    check_type = str(check.get("type") or "").strip().lower()

    if check_type == "exact":
        expected = str(check.get("value") or "")
        case_sensitive = bool(check.get("case_sensitive", True))
        actual = response.strip()
        ok = (
            actual == expected.strip()
            if case_sensitive
            else actual.lower() == expected.strip().lower()
        )
        return ok, f"exact == {expected!r}"

    if check_type == "contains":
        needle = str(check.get("value") or "")
        case_sensitive = bool(check.get("case_sensitive", False))
        haystack = response if case_sensitive else response.lower()
        target = needle if case_sensitive else needle.lower()
        return (target in haystack), f"contains {needle!r}"

    if check_type == "not_contains":
        needle = str(check.get("value") or "")
        case_sensitive = bool(check.get("case_sensitive", False))
        haystack = response if case_sensitive else response.lower()
        target = needle if case_sensitive else needle.lower()
        return (target not in haystack), f"not_contains {needle!r}"

    if check_type == "regex":
        pattern = str(check.get("pattern") or "")
        flags = 0 if check.get("case_sensitive", False) else re.IGNORECASE | re.DOTALL
        return (re.search(pattern, response, flags) is not None), f"regex /{pattern}/"

    if check_type == "json_valid":
        try:
            _extract_json_value(response)
            return True, "json_valid"
        except Exception as exc:
            return False, f"json_valid ({exc})"

    if check_type == "json_keys":
        try:
            parsed = _extract_json_value(response)
        except Exception as exc:
            return False, f"json_keys (invalid JSON: {exc})"
        if not isinstance(parsed, dict):
            return False, "json_keys (root is not a JSON object)"
        required_keys = [str(k) for k in check.get("keys", [])]
        missing = [k for k in required_keys if k not in parsed]
        if missing:
            return False, f"json_keys missing {missing}"
        expected_values = check.get("values", {})
        if isinstance(expected_values, dict):
            mismatches = [
                f"{k}={parsed.get(k)!r} != {v!r}"
                for k, v in expected_values.items()
                if parsed.get(k) != v
            ]
            if mismatches:
                return False, f"json_keys mismatch: {', '.join(mismatches)}"
        return True, f"json_keys {required_keys}"

    if check_type == "python_assert":
        code = _extract_code_block(response)
        assertions = str(check.get("assertions") or "")
        script = f"{code}\n\n{assertions}\n"
        timeout_s = float(check.get("timeout", 5.0))
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", script],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, f"python_assert timed out after {timeout_s}s"
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip().splitlines()
            tail = err[-1] if err else f"exit code {proc.returncode}"
            return False, f"python_assert failed: {tail}"
        return True, "python_assert"

    return False, f"unknown check type: {check_type!r}"


def evaluate_case(case: dict[str, Any], response: str) -> dict[str, Any]:
    """Evaluate a single response string against all checks in a case dict."""
    case_id = str(case.get("id") or "case")
    checks = [dict(c) for c in (case.get("checks") or [])]
    if not checks:
        return {
            "case_id": case_id,
            "passed": True,
            "score": 1.0,
            "details": ["PASS: no checks defined"],
            "response_excerpt": response[:400],
        }

    passed_count = 0
    details: list[str] = []
    for check in checks:
        ok, desc = _run_check(check, response)
        if ok:
            passed_count += 1
            details.append(f"PASS: {desc}")
        else:
            details.append(f"FAIL: {desc}")

    total = len(checks)
    return {
        "case_id": case_id,
        "passed": passed_count == total,
        "score": passed_count / total,
        "details": details,
        "response_excerpt": response[:400],
    }


async def run_eval_suite(
    db: HubDatabase,
    suite: EvalSuiteRecord,
    runner: Callable[[str], Any],
    *,
    asset_sha256: str = "",
    playbook_version: int = 1,
) -> EvalRunRecord:
    """Execute an EvalSuiteRecord using *runner* and persist the EvalRunRecord."""
    weighted_sum = 0.0
    total_weight = 0.0
    total_cost = 0.0
    total_dur = 0.0
    security_passed = True
    details: list[dict[str, Any]] = []

    cases = list(suite.cases)
    for case in cases:
        prompt = str(case.get("prompt") or "")
        weight = float(case.get("weight", 1.0))

        t0 = time.monotonic()
        raw = runner(prompt)
        if inspect.isawaitable(raw):
            raw = await raw
        elapsed = time.monotonic() - t0

        if isinstance(raw, dict):
            text = str(raw.get("text") or raw.get("response") or "")
            cost = float(raw.get("cost_usd", 0.0) or 0.0)
            dur = float(raw.get("duration_s", elapsed) or elapsed)
            alerts = int(raw.get("security_alerts", 0) or 0)
            canary_killed = bool(raw.get("canary_killed", False))
        else:
            text = str(raw)
            cost = 0.0
            dur = elapsed
            alerts = 0
            canary_killed = False

        if canary_killed or alerts > 0:
            security_passed = False

        res = evaluate_case(case, text)
        res["cost_usd"] = round(cost, 6)
        res["duration_s"] = round(dur, 4)
        res["security_alerts"] = alerts
        res["canary_killed"] = canary_killed
        details.append(res)

        weighted_sum += float(res["score"]) * weight
        total_weight += weight
        total_cost += cost
        total_dur += dur

    n = max(1, len(cases))
    accuracy = (weighted_sum / total_weight) if total_weight > 0 else 1.0
    rec = EvalRunRecord(
        id=f"er_{uuid.uuid4().hex[:12]}",
        suite_id=suite.id,
        asset_sha256=asset_sha256,
        playbook_version=playbook_version,
        accuracy_score=round(accuracy, 6),
        security_passed=security_passed,
        avg_cost_usd=round(total_cost / n, 6),
        avg_duration_s=round(total_dur / n, 4),
        details=details,
        created_at=datetime.now(UTC).isoformat(),
    )
    return await db.insert_eval_run(rec)
