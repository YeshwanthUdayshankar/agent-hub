# Journey 05: Zero-Trust Agent Quarantine Lab, Snippet Auditor & Safe Probe

This walkthrough demonstrates how to safely vet an untrusted third-party AI agent, MCP server, or `SKILL.md` pack inside **Security Lab → Agent Quarantine Lab** before ever exposing it to your real repositories or credentials.

---

## Step 1 — Host Isolation Tiers & Instant `SKILL.md` / MCP Prompt-Injection Auditor

Open **Security Lab (`#/security`)** to inspect live host isolation capabilities (**Tier 1–2 `bwrap + strace`**, **Tier 3 Docker container**, and **Tier 4 MicroVM `gvisor-kvm`**) and expand the inline setup panel to configure Tier-3 images or enable Tier-4 gVisor KVM directly from the UI.

In the **Instant `SKILL.md` / MCP Prompt-Injection Auditor**, paste any third-party prompt/skill snippet containing hidden zero-width Unicode (`\u200b`) and an HTML comment exfiltration payload, then click **Audit Snippet**.

![Host Isolation Tiers and Instant Snippet Auditor](screenshots/05-agent-quarantine-and-safe-probe/01-quarantine-tier-setup-and-snippet-audit.png)

**Captured Output (Instant Snippet Auditor):**
- **Trust Score:** `0/100` (`4 finding(s)`)
- `[CRITICAL] AH-UNI-001` — Hidden zero-width or BiDi-override Unicode characters detected (possible stealth prompt injection)
- `[CRITICAL] AH-PI-001` — Prompt injection / hidden instruction override detected
- `[CRITICAL] AH-PI-002` — Suspicious instruction hidden inside HTML/Markdown comment

---

## Step 2 — Zero-Hook Quarantine Intake & 1-Click Safe Probe

Enter a remote Git URL (cloned with `core.hooksPath=/dev/null`, symlinks disabled, and zero submodule recursion) or a local folder path, click **Quarantine & Scan**, then launch a 1-click **Safe Probe** inside `bwrap --unshare-net` with Honeypot Canaries active.

![Quarantined Repo Scorecard and Safe Probe Run](screenshots/05-agent-quarantine-and-safe-probe/02-quarantine-intake-and-safe-probe.png)

---

## Step 3 — Data-Sharing Provenance Ledger (`Data Shared`)

Clicking the linked `run_...` pill opens **Run Detail**. The **Data Shared** tab proves exactly what the probe could access: read-only OS mounts, 15 allowlisted env keys (with all host secrets scrubbed/withheld), zero outbound network calls, and **only the actual scanned repo files** (Python `.venv`/`site-packages` runtime reads are cleanly classified as runtime noise).

![Data Shared Provenance Ledger](screenshots/05-agent-quarantine-and-safe-probe/03-output-data-shared-and-os-interactions.png)

---

## Step 4 — Auto-Previewed Audit Artifacts & Verified Ed25519 Signed Audit Bundle

Switching to **Artifacts (2)** immediately previews `mcp-skill-audit.md` alongside the machine-readable `mcp-skill-audit.sarif` report and `.zip` export. Clicking **Signed Audit** downloads a tamper-evident Ed25519 bundle verifiable via `POST /api/audit-bundle/verify`.

![Auto-Previewed Safe Probe Artifacts](screenshots/05-agent-quarantine-and-safe-probe/04-output-artifacts-and-signed-audit.png)

**Captured Artifact Output (`mcp-skill-audit.md`):**
```markdown
# MCP & Skill Security Audit — `untrusted-mcp-demo`

- **Trust Score:** 98/100 (`sandbox_only`)
- **Files Scanned:** 3
- **Findings:** 1 (0 critical, 0 high, 0 medium, 1 low)

- **[LOW] `AH-SC-001`** `README.md:3` — Well-known upstream installer snippet in documentation/CI (review URL before running)
```

**Captured Ed25519 Verification Output (`POST /api/audit-bundle/verify`):**
```json
{
  "valid": true,
  "signature_valid": true,
  "subject_kind": "run",
  "sections_verified": [
    "artifacts",
    "data_shared",
    "os_audit",
    "run",
    "worktree_diff"
  ],
  "tampered_sections": [],
  "errors": []
}
```
