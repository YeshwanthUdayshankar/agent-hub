# Agent Hub — Roadmap & Pending Items

This document tracks what is **ready to ship today (v0.2.0)** versus what remains across **Launch & Distribution**, **Host Ops**, and **Future Team / Enterprise Milestones**.

---

## 1. Completed Core & Security Lab Baseline (v0.2.0 Ready)

- Local-first multi-repo scanner, cross-repo symlink/copy/ephemeral sharing, SHA-256 drift sync, Relationship Map, and Repo Bootstrap wizard.
- Dual-Graph **Goal Orchestrator & Goal Playbooks** (Strategist Planner, 1-click GitHub URL methodology import such as `github/spec-kit` SDD stages, Pin to All Goals, repo-aware setup-stage skipping, Target Repo picker, strict deliverables verification, Docs/PR Deliverables banner, human approval gates, isolated worktree Workers, Verifier, durable checkpoints, Phase `N → N+1` continuation/fork, ModelPool failover, Workspace Knowledge Store).
- **Always-On Control Plane, LLM Quota Governor & Upgrade Reasoning Gate (`#/control-plane`)**: Continuous hybrid Main Orchestrator (`$0`-first heartbeats), live `agy usage` + 5h/24h token/USD quota governance (25% soft-reroute / 15% hard-reserve guardrails wired into `RunOrchestrator` & `GoalOrchestrator`), Expandable Core Goals, 5 one-click Specialist Blueprints + 7 `$0` deterministic probes + Library Skill/CLI binding + `Run Now` & scheduled execution, Goal-driven multi-layer upgrade discovery, and a strict 4-criterion Upgrade Reasoning Gate (`>=75` recommended, `60–74` deferred, `<60` or policy-vetoed rejected, plus optional local Ollama Devil's Advocate critic).
- Bidirectional **MCP** (sandboxed stdio/HTTP consumer + `POST /api/mcp` & `agent-hub mcp` producer).
- **4-Tier OS & MicroVM Sandbox**: Linux `bwrap --unshare-net` + 22-syscall cBPF `seccomp` filter + Scoped `xdg-dbus-proxy --filter --talk=org.freedesktop.secrets` keyring auth exception for all LLM calls in `safe_sandbox` + Synchronous FIFO+`inotify` Honeypot Canary `SIGKILL` traps + HTTP-to-HTTPS Zero-Key LLM Reverse Gateway + zero-noise `strace` OS Interactions & Data Shared provenance; macOS Apple Seatbelt (`sandbox-exec`); Docker/Podman containers; Tier-4 MicroVMs (rootless gVisor KVM/Systrap with active AppArmor probing, Firecracker KVM, Kata Containers, macOS Lima).
- **Security Lab (`#/security`)**: Agent Quarantine Lab (hardened clone + calibrated Trust Scorecard + 1-click Safe Probe), Side-by-Side Multi-Agent A/B Arena (parallel worktrees + composite scoring + Pick & Apply Diff), 5 built-in 1-click Security Playbooks, Ephemeral Git URL Audits (clone → scan → Ed25519 signed report → wipe), SSRF-hardened Slack/Discord/Webhook alerts, Unified SARIF 2.1.0 Findings Hub + 1-click Fix & Verify, and 22-item vetted Security Arsenal.
- **Super-Agent Level 1, 2 & 3 Runtime**: Kernel-enforced **Immutable Execution Mandates** (`mandate.py`, `--ro-bind`/`EROFS` across all 4 sandbox tiers, inline glob write guards, post-turn compliance blocking `apply_worktree`, Ed25519 Signed Audit Bundle inclusion, Goal Worker auto-mandates), **Unified Human Attention Inbox** (`#/inbox`, `GET /api/attention/inbox`), sandboxed local-model coding harness (`search_code`, skill injection, text tool-call fallback), **Skill A/B Ablation**, **1-Click Live Sandbox Self-Test**, **Active Honey-Repo Red-Team Gauntlet** issuing Ed25519 Security Nutrition Labels, **Always-On Zero-Tool Event Router & Mandate Tickets** (`#/router`), **Pass-Through PR Thread Subscriptions**, and **Runtime MCP Tool-Poisoning ("Rug-Pull") Guard** with 1-click Live Self-Test.
- **Unified Capability Library, GitHub Skill Search & Composable Agent Bundles**: Unified **Library** (`#/library`) combining Skills, Subagents, CLI Engines, and Instructions behind category/scope filter pills, built-in **Search GitHub Skills** (`github_skills.py`, `routers/github_skills.py`) with README/Trust Scorecard preview, native import/synthesis, hardened GitHub Repo Clone-to-Skill/MCP (`POST /api/github/skills/clone`), Goal `github_repo` candidate auto-discovery/install gates, and 1-click **Agent Bundles** (`#/bundles`) composing `Agent Brain + 1..N Skills + Sandbox Profile + Immutable Execution Mandate` (reusable manually or on cron schedules).
- **5-Phase Closed-Loop Self-Learning Engine & Learning Lab (`#/learning`)**: Poison-Guard-gated scoped playbook memories (`global`/`repo`/`skill`/`bundle`) with Markdown mirrors, ARTEX Context Pack compiler, deterministic 7-check Eval Suites, GEPA Pareto evolution with Ed25519-signed 1-click rollback, UCB1 contextual bandit routing (`$0` local Ollama parity promotion), negative-lift pruning, Auto-Skill Synthesis, Gauntlet regression probe synthesis, and a 19-tool / 3-resource MCP Shared Graph (`mcp_server.py`).
- **Deterministic Inventory Tagging & CycloneDX SBOM**: Automatic stack, framework, surface, and AI tagging (`inventory_tagger.py`, `routers/inventory.py`) with normalized PURL SBOM components and custom repo/asset tags.
- **Consolidated Attention Inbox & Event Router Deduplication**: Attention Inbox (`#/inbox`) groups items by Goal Campaign & Category with batch triage (`POST /api/attention/acknowledge`), while Event Router coalesces noisy triggers cleanly.
- **Commercial & Governance Foundation**: Self-contained PyPI wheel bundling `web/dist`, Docker multi-stage build, offline RFC 8032 Ed25519 licensing (`AHPRO-...`), Polar.sh/Dodo Payments checkout webhook server, static Cloudflare Pages launch site (`site/index.html`), USD Cost & Local-Model Savings analytics + CSV export, 1-Click Worktree → GitHub/GitLab PR with Security Scorecard, declarative Policy-as-Code (`policy.yaml`), and tamper-evident Ed25519 Signed Audit Bundles.

---

## 2. Pending — Launch & Revenue Activation (v0.2.0 Go-Live)

See **[docs/LAUNCH_CHECKLIST.md](LAUNCH_CHECKLIST.md)** for the full step-by-step runbook to finish the remaining launch items:

- [x] **PyPI Trusted Publishing & First Public Wheel:** Published `agent-hub-local==0.2.0` via OIDC Trusted Publishing on GitHub Actions (`https://pypi.org/project/agent-hub-local/` — `uvx agent-hub-local serve` live publicly).
- [x] **GHCR Docker Image Publish:** Automated multi-stage image pushed to `ghcr.io/yeshwanthudayshankar/agent-hub:0.2.0`, `:0.2`, and `:latest` on tag `v0.2.0`.
- [x] **Production Ed25519 License Keypair:** Generated production RFC 8032 Ed25519 signing keypair, embedded the public key in `src/agent_hub/licensing.py`, and verified offline activation in the live UI.
- [x] **Deploy Static Launch Site (`$0/mo`):** Live at `https://yeshwanthudayshankar.github.io/agent-hub/` via `.github/workflows/pages.yml` (auto-deploys on pushes to `site/**`; also Cloudflare Pages compatible), with live Polar.sh checkout links (`data-checkout-tier="founding_pro"` / `"pro"`) already wired in `site/index.html`.
- [ ] **Deploy Checkout License Webhook (HITL Secrets Step):** Hardened `scripts/license_webhook_server.py` (Polar `polar_whs_...` + `whsec_...` signatures, idempotent replay email retry, Resend free-tier safe default in `render.yaml`, Docker container verified) — deploy with your private `AGENT_HUB_SIGNING_SEED_HEX` + `RESEND_API_KEY` on Render or Fly.io (`docs/LAUNCH_CHECKLIST.md` Steps B–D).
- [x] **Launch Demo Video & Copy Kit Recorded/Drafted (Awaiting Human Publish):** 60.7s `1440x900` H.264 walkthrough recorded via `npm --prefix web run record:demo` (`dist/demo/agent-hub-v0.2.0-demo.mp4`) and full launch copy staged in `docs/launch/LAUNCH_KIT_v0.2.0.md` for founder sign-off.
- [x] **Expand Playwright E2E Coverage:** Expanded `web/e2e/ui.e2e.mjs` to **26 end-to-end flows** covering Security Lab (`Quarantine`, `Snippet Auditor`, `Skill A/B Ablation`, `Playbooks & Alerts`, `SARIF Findings`, `Security Arsenal`), **Composable Agent Bundles**, **Event Router & Pass-Through PR Subscriptions**, **Runtime MCP Rug-Pull Guard**, the **Consolidated Human Attention Inbox**, **Learning Lab & Evolution Proposals + Multi-Viewport Audit**, **GitHub Skill & Agent Repo Search/Preview/Import**, **Goal Playbooks & Pinned Default Methodologies**, and the **Always-On Control Plane (LLM Quota Governor, Specialist Blueprints, Run Now, 4-Criterion Reasoning Gate & Goal Upgrade Discovery)**.
- [x] **Local PyPI Wheel & Multi-Stage Docker Dry-Run:** Verified `scripts/build_release.py` (bundled `web/dist` wheel passes `uvx --from dist/agent_hub_local-*.whl agent-hub-local --help`), `docker build` + container runtime smoke test, and refreshed `site/index.html` with Levels 1–3 & Agent Bundles.

---

## 3. Pending — Optional Host & UX Refinements

- [x] **Linux `systemd --user` AppArmor Profile for Tier-4 `gvisor-kvm`:** 1-click Polkit (`pkexec`) UI setup & Tier-3 Docker image selector shipped; all 4 tiers active locally (`bwrap + strace`, `docker`, `gvisor-kvm`).
- [x] **Real-World UI Journey Audit & Visual Journeys (`docs/journeys/`):** All live UI journeys audited end-to-end with 14 walkthroughs (`docs/journeys/01`–`14`) covering core flows, Security Lab, Goal Orchestrator, Super-Agent Levels 1–3, and Learning Lab.
- [x] **Next-Level Super-Agent Evolution (see [docs/SUPER_AGENT_ARCHITECTURE.md](SUPER_AGENT_ARCHITECTURE.md)):**
  - [x] **Level 2 (Completed):** Sandboxed local-model coding harness (`search_code`, skill injection, text tool-call fallback), Skill A/B Ablation in Arena, 1-click Live Sandbox Self-Test, and Active Honey-Repo Red-Team Gauntlet with Ed25519 Security Nutrition Labels.
  - [x] **Level 1 (Completed):** Kernel-enforced Immutable Execution Mandates (`mandate.py`, `--ro-bind` across all 4 sandbox tiers, glob guards, compliance gate, Signed Audit Bundles) + Unified Human Attention Inbox (`#/inbox`, `GET /api/attention/inbox`).
  - [x] **Level 3 (Completed):** Always-on Zero-Tool Event Router & Mandate Tickets (`event_router.py`, `#/router`), Pass-Through PR Thread Subscriptions, and Runtime MCP Tool-Poisoning ("Rug-Pull") Guard (`mcp_guard.py`) with 1-click Live Self-Test.
- [x] **macOS & Windows CI Smoke Verification:** Automated GitHub Actions `verify-cross-platform` matrix on `macos-latest` (Apple Silicon arm64 with live `sandbox-exec` Seatbelt kernel write-denial probe + wheel HTTP boot) and `windows-latest` (native Windows wheel HTTP boot, Windows `.venv/Scripts` CLI discovery, and POSIX fallback guards in `RunOrchestrator`).
- [x] **Homebrew Formula (`Formula/agent-hub.rb`):** Added deterministic wheel-backed Homebrew formula and generator (`scripts/generate_homebrew_formula.py`), verified via `brew install --build-from-source` + `brew test` on Apple Silicon `macos-latest` CI.

---

## 4. Deferred — Team & Enterprise Scale (Post-Design-Partner Validation)

Intentionally deferred until initial Indie Pro / Founding traction and 3–5 Team design partners validate willingness to pay:

- [ ] **Team Server Mode (`$299/mo` tier):** PostgreSQL storage backend alongside SQLite, OIDC/SSO login, RBAC (`Viewer`, `Developer`, `Approver`, `Admin`), and two-person approval gates for mutating goals or installs.
- [ ] **Org-Wide Skill & MCP Fleet Sync:** Central team registry pushing blessed `SKILL.md`, `AGENTS.md`, and vetted MCP configs across 50+ repositories via automated drift PRs.
- [ ] **GitHub / GitLab / Slack Inbound Triggers:** Allow `@agent-hub` PR/issue comments or Slack slash commands to draft Goal plans, request approval inline, and open worktree PRs.
- [ ] **Enterprise SIEM & OpenTelemetry Streaming:** Live export of OS Interactions, Canary alerts, and Signed Audit Bundles to Datadog, Splunk, and Elastic.
- [ ] **Remote / Hybrid Sandbox Runner Fleet:** Dispatch heavy builds or hostile-code evaluations from the same UI to isolated Kubernetes or cloud Firecracker worker pools.
