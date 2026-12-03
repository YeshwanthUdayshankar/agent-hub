# Journey 08: Unified SARIF 2.1.0 Findings Hub & 22-Item Security Arsenal

This walkthrough demonstrates how **Security Lab → SARIF Findings Hub** aggregates and deduplicates SARIF 2.1.0 findings across runs and ephemeral audits, and how **Security Arsenal** installs vetted scanners, subagents, and security skills inside isolated per-tool virtual environments.

---

## Step 1 — Unified SARIF 2.1.0 Ingestion & Triage (`Sync SARIF from Runs`)

Click **Sync SARIF from Runs** to scan run artifact directories and upsert deduplicated SARIF 2.1.0 findings into the triage queue. Each finding displays severity, rule ID, scanner name, repository, `file:line`, source snippet, **Suppress / Reopen**, and 1-click **Fix & Verify** (which creates an isolated remediation Goal Campaign).

![Unified SARIF 2.1.0 Findings Hub](screenshots/08-sarif-hub-and-security-arsenal/01-output-sarif-findings-hub.png)

**Captured Output (`GET /api/security/findings?status=open`):**
```json
{
  "summary": {
    "total": 3,
    "open_by_severity": { "critical": 0, "high": 0, "medium": 0, "low": 3, "info": 0 },
    "by_status": { "open": 3, "suppressed": 0, "fixed": 0 },
    "by_tool": { "Agent Hub MCP & Skill Security Auditor": 3 }
  },
  "findings": [
    {
      "repo_name": "untrusted-mcp-demo",
      "rule_id": "AH-SC-001",
      "severity": "low",
      "file_path": "README.md",
      "start_line": 3,
      "message": "Well-known upstream installer snippet in documentation/CI (review URL before running)"
    }
  ]
}
```

---

## Step 2 — 22-Item Vetted Security Arsenal

Switching to **Security Arsenal (2/22)** displays all 22 curated security capabilities—including **Semgrep**, **Gitleaks**, **Trivy**, **Google OSV-Scanner**, **Bandit**, **Checkov**, **pip-audit**, **Promptfoo**, **MCP & Skill Security Auditor**, 6 specialist Security Subagents, and 7 Security `SKILL.md` packs. Package installs run inside `bwrap` with isolated per-tool virtualenvs and cache directories (zero writes to host `~/.npm`, `~/.cache`, or system Python).

![22-Item Vetted Security Arsenal](screenshots/08-sarif-hub-and-security-arsenal/02-output-security-arsenal.png)
