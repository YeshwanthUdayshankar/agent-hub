# Journey 15 — Continuous Asset Tagging, CycloneDX SBOM & Threat Watchtower

This journey walks through **Agent Hub's Zero-Execution Asset Fingerprinting, Tagging, CycloneDX 1.5 SBOM Export, and Continuous Threat Watchtower**—covering every tracked repository, AI asset (`SKILL.md`, subagents, CLI engines), and registered MCP server.

---

## 1. Automatic Zero-Execution Asset Fingerprinting (`#/repos` & `#/library`)

Whenever Agent Hub scans your workspace roots (at startup, on file-watch changes, or via **Rescan**), `inventory_tagger.py` inspects every repository, AI asset, and MCP server **statically** (never executing repo scripts, build hooks, or package managers):
- Extracts structured tags (`lang:*`, `framework:*`, `runtime:*`, `infra:*`, `surface:*`, `posture:*`, `ai:*`) and normalized **Package URLs (PURLs)** from `pyproject.toml`, `uv.lock`, `requirements*.txt`, `package.json`, `package-lock.json`, `go.mod`, `Cargo.toml`, `Dockerfile`, `.github/workflows/*.yml`, and Kubernetes/Helm manifests.
- Displays color-coded tag chips directly on **Repositories** and **Repository Detail** views alongside asset counts and Git status.

![Repositories Grid & Tagging](../screenshots/02-repositories.png)

![Repository Detail View](../screenshots/03-repo-detail.png)

---

## 2. Inspecting SBOM Dependencies, Custom Tags & CycloneDX 1.5 Export

1. Open any repository in **Repositories** (`#/repos`) or any asset in **Library** (`#/library`) and click **Tags & SBOM** to open the **Inventory Drawer**.
2. Inspect auto-extracted technology tags alongside parsed dependency PURLs (`pkg:pypi/...`, `pkg:npm/...`, `pkg:golang/...`, `pkg:cargo/...`).
3. Add or remove **Custom Tags** (e.g., `tier:prod`, `owner:platform`, `compliance:soc2`) — persisted locally in SQLite and injected into the **Shared Context Pack** for downstream Goal Workers.
4. Export a standards-compliant **CycloneDX 1.5 JSON SBOM** via `GET /api/inventory/sbom` (workspace-wide or scoped to a single repository) for downstream compliance and vulnerability pipelines.

---

## 3. Continuous Threat Watchtower & Dedicated Remediation Scans

1. The **Threat Watchtower** (`src/agent_hub/threat_watchtower.py`) periodically matches tracked PURLs and tags against active vulnerability advisories (OSV.dev / GHSA / CVE feeds), skipping private/internal packages for privacy.
2. When a newly disclosed CVE matches a tracked repository or MCP server, Agent Hub:
   - Records a deduplicated **Threat Advisory** linked directly to the affected repos/assets.
   - Surfaces high-severity matches in the **Attention Inbox** (`#/inbox`) and **Security Lab** (`#/security`).
   - Allows triggering a **Dedicated Sandboxed Verification Scan** (e.g., `vulnbox` / `osv-scanner` inside `bwrap` `safe_sandbox`) to confirm reachability and generate a SARIF 2.1.0 + OpenVEX remediation report.
