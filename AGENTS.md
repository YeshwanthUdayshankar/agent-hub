# Agent Hub — Product & Engineering Contract

> Optional: run `cp .product/ENGINEERING_CONTRACT.md AGENTS.md` from your shell to expose this file as root `AGENTS.md` as well. All Product-OS profiles and the `product-ops` skill automatically read `.product/product.yaml` and `.product/ENGINEERING_CONTRACT.md`.

This repository is operated as a commercial open-core software product (`agent-hub-local` on PyPI, `ghcr.io/yeshwanthudayshankar/agent-hub`, and offline Ed25519 `AHPRO-...` commercial tiers). Machine-readable product metadata lives in `.product/product.yaml`.

---

## 1. Repository Map

```text
agent-hub/
├── .product/
│   ├── product.yaml               # Standardized Product-OS manifest (tiers, layers, HITL rules)
│   └── ENGINEERING_CONTRACT.md    # Layer test-sync & HITL rules
├── src/agent_hub/                 # Python 3.12+ FastAPI daemon, Goal Orchestrator, 4-tier sandbox, Ed25519 licensing
├── web/                           # React 18 + Vite + Tailwind v4 + xterm.js SPA
│   └── e2e/ui.e2e.mjs             # 22 real-browser Playwright E2E journeys against live FastAPI
├── site/index.html                # Zero-dependency public landing & Polar.sh pricing page (GitHub Pages)
├── scripts/
│   ├── verify_all.sh              # Canonical 6-layer verification gate (MUST pass before PR/review)
│   ├── build_release.py           # Stages web/dist -> agent_hub/_web_dist and builds PyPI wheel + sdist
│   ├── issue_license.py           # Offline RFC 8032 Ed25519 keygen & manual key issuer (HUMAN-ONLY)
│   └── license_webhook_server.py  # Polar.sh / Dodo Payments checkout -> Resend license fulfillment server
├── deploy/webhook/                # Render / Fly.io / Docker deployment manifests for license webhook
├── docs/                          # Architecture, requirements, launch runbook, monetization guide
└── tests/                         # Pytest behavioral, sandbox, security-lab, packaging, and Pro licensing suites
```

---

## 2. Mandatory Test-Sync & 6-Layer Verification Policy

**No code, UI, packaging, or pricing change is complete without updated tests and a clean `./scripts/verify_all.sh` run.**

1. **Update tests in the same change:**
   - **Backend / API / CLI / Orchestrator (`src/agent_hub/**`):** Add or update behavioral tests in `tests/test_*.py`.
   - **Sandbox / Mandates / Policy / MCP Guard:** Add regression tests in `tests/test_security_sandbox.py`, `tests/test_security_lab.py`, or `tests/test_phase_a_hardening.py`.
   - **Frontend UI / API response shapes (`web/src/**`):** Update or extend `web/e2e/ui.e2e.mjs` so real Chromium E2E exercises the changed UI path.
   - **Licensing / Webhook / Packaging (`licensing.py`, `scripts/*`, `pyproject.toml`, `Dockerfile`):** Update `tests/test_pro_features.py` or `tests/test_cross_platform_packaging.py`.
   - **User-visible flags, workflows, or tiers:** Update `README.md`, `docs/`, and (if pricing/features changed) `site/index.html` in the same branch.

2. **Run the canonical verification gate before requesting review:**
   ```bash
   # Inner-loop fast check while iterating (L1 lint/types + L2 pytest):
   ./scripts/verify_all.sh --quick

   # Mandatory full 6-layer pre-PR / pre-handoff verification:
   ./scripts/verify_all.sh
   ```

---

## 3. Hard Human-in-the-Loop (HITL) Boundaries

- **Outbound Customer Email:** NEVER send email directly. Inbound emails are triaged in read + draft-only mode (`email-inbox-triage`); save the calibrated reply as a Draft and place a card in Kanban `Blocked` with recipient, summary, risk, and draft ID for human approval.
- **Git `main` & Release Tags (`v*`):** Work strictly on feature/worktree branches (`agent-hub/<task-id>`). NEVER push directly to `main` and NEVER create/push `v*` tags (which trigger live PyPI + GHCR publishing).
- **License Signing & Billing Mutations:** NEVER generate, store, or request `AGENT_HUB_SIGNING_SEED_HEX` inside agent prompts, files, or Kanban metadata. Prepare the exact human command/checklist and block the Kanban task for the founder.
- **Public Posts & Security Advisories:** Draft release notes, Show HN/Reddit/X copy, or security advisories as markdown artifacts attached to the Kanban card; never publish externally without human sign-off.
