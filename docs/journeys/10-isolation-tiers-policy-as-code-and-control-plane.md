# Journey 10: Control Plane Overview, Tier-4 MicroVM Run Modal & Policy-as-Code

This walkthrough showcases the **Overview** analytics & local-model cost savings dashboard, the **Run Anything** modal with **Tier 1–4 Isolation Backend** selection, and the **Runners & Config** governance controls (**Policy-as-Code `policy.yaml`**, Monthly Spend Caps, and Offline Ed25519 Licensing).

---

## Step 1 — Overview Dashboard, Cost Tracking & Local-Model Savings

Open **Overview (`#/dashboard` or `#/overview`)** to see discovered repositories, skills, agents, CLI engines, recent runs, detected agent runtimes, and the **Cost, Token Usage & Local-Model Savings** strip (tracking both actual spend and estimated dollars saved via local Ollama models, with CSV export).

![Overview Dashboard and Local-Model Savings](screenshots/10-isolation-tiers-and-policy-as-code/01-overview-cost-and-savings.png)

---

## Step 2 — Run Anything Modal with Tier 1–4 Sandbox Backend Selector

Clicking **Run Anything** and expanding **Sandbox Policy & Network Allowlist Details** auto-scrolls the isolation settings cleanly into view:
- **Security Profile:** `Safe Sandbox`, `Air-Gapped`, `Monitored`, or `Unrestricted`
- **Sandbox Isolation Backend (Tier 1–4):** `Auto (bwrap)`, `Linux Bubblewrap (bwrap)`, `Docker Container`, or `Tier-4 MicroVM (gvisor-kvm)`
- **Allowed Outbound Domains** (enforced via `--unshare-net` allowlist proxy)
- **Scoped CLI auth passthrough** toggle (never exposes `~/.ssh`, `~/.aws`, or host D-Bus keyring)

![Run Modal with Expanded Tier 1-4 Sandbox Details](screenshots/10-isolation-tiers-and-policy-as-code/02-run-modal-tier4-microvm.png)

---

## Step 3 — Runners & Config: Env Profiles, Model Brains, Offline License & Policy-as-Code

Open **Runners & Config (`#/settings`)** to manage multi-folder workspace roots, mode-`0600` Named Local Env Profiles (keys only—secret values are never persisted in SQLite or rendered in the UI), OS autostart service status, available Cloud/Local/CLI Model Brains, Monthly Spend Budget, Offline Ed25519 License activation (`AHPRO-...`), and **Policy-as-Code Guardrails (`policy.yaml`)** enforced live across runs and goals.

![Runners & Config with Policy-as-Code and Offline License](screenshots/10-isolation-tiers-and-policy-as-code/03-settings-policy-as-code-and-license.png)
