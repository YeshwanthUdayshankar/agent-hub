#!/usr/bin/env python3
"""Built-in zero-dependency MCP & SKILL.md Prompt-Injection / Supply-Chain Auditor CLI.

Scans repositories, SKILL.md packs, AGENTS.md instructions, MCP schemas, package.json
hooks, and setup.py scripts—emitting SARIF 2.1.0 (`mcp-skill-audit.sarif`) and Markdown
(`mcp-skill-audit.md`) artifacts.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agent_hub.quarantine import findings_to_sarif, scan_intake_directory

VERSION = "1.0.0"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mcp-skill-auditor",
        description="Zero-dependency SARIF 2.1.0 auditor for SKILL.md, AGENTS.md, MCP schemas & supply-chain hooks.",
    )
    parser.add_argument("--version", action="store_true", help="Print version and exit.")
    parser.add_argument("target", nargs="?", default=".", help="Directory or file to scan.")
    parser.add_argument("--out", default=None, help="Directory to write SARIF and Markdown reports.")
    args = parser.parse_args(argv)

    if args.version:
        print(f"mcp-skill-auditor {VERSION}")
        return 0

    target_path = Path(args.target).expanduser().resolve()
    if not target_path.exists():
        print(f"[mcp-skill-auditor] Error: path not found: {target_path}", file=sys.stderr)
        return 2

    res = scan_intake_directory(target_path)
    findings = res["findings"]
    counts = res["severity_counts"]
    print(f"[mcp-skill-auditor] Target: {target_path}")
    print(f"[mcp-skill-auditor] Scanned {res['files_scanned']} file(s) | Trust Score: {res['trust_score']}/100")
    for f in findings[:25]:
        print(
            f"  - [{f['severity'].upper()}] {f['rule_id']} {f['file_path']}:{f['start_line']} — {f['message']}"
        )
    print(
        f"[mcp-skill-auditor] Summary: {len(findings)} finding(s) — "
        f"{counts['critical']} critical, {counts['high']} high, {counts['medium']} medium, {counts['low']} low"
    )

    out_dir = Path(args.out).resolve() if args.out else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        sarif = findings_to_sarif(findings, tool_version=VERSION)
        (out_dir / "mcp-skill-audit.sarif").write_text(json.dumps(sarif, indent=2), encoding="utf-8")
        md_lines = [
            f"# MCP & Skill Security Audit — `{target_path.name}`",
            "",
            f"- **Trust Score:** {res['trust_score']}/100 (`{res['recommended_tier']}`)",
            f"- **Files Scanned:** {res['files_scanned']}",
            f"- **Findings:** {len(findings)} ({counts['critical']} critical, {counts['high']} high, {counts['medium']} medium, {counts['low']} low)",
            "",
        ]
        for f in findings:
            md_lines.append(
                f"- **[{f['severity'].upper()}] `{f['rule_id']}`** `{f['file_path']}:{f['start_line']}` — {f['message']}"
            )
        (out_dir / "mcp-skill-audit.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        print(f"[mcp-skill-auditor] Wrote mcp-skill-audit.sarif & mcp-skill-audit.md to {out_dir}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
