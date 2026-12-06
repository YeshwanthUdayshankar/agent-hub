# 04 — Security, Sandboxing & Governance Architecture

Security in Agent Hub is **structural**, not advisory—combining OS kernel enforcement, hardware virtualization where available, egress filtering, runtime behavioral traps, supply-chain auditing, cryptographic provenance, and declarative org policy.

---

## 1. The 4-Tier Cross-Platform OS & MicroVM Sandbox

Agent Hub chooses (or fails closed when explicitly pinned to `microvm`) across four isolation tiers (`src/agent_hub/runner/sandbox.py`, `microvm.py`, `seccomp.py`):

| Tier | Platforms / Backends | Enforcement Mechanism |
|---|---|---|
| **Tier 1–2: Native OS Sandbox** | **Linux `bwrap`** + **cBPF `seccomp`**<br>**macOS `sandbox-exec` (Seatbelt)** | • Read-only OS system mounts; `--tmpfs $HOME` (never mounts real `~/.ssh`, `~/.aws`, `~/.gnupg`).<br>• `--unshare-net` on Linux or Seatbelt `(deny network*)` / localhost proxy lock.<br>• Pure-Python **cBPF `seccomp` filter** (`seccomp.py`) blocks 22 kernel-escape syscalls (`io_uring_*`, `bpf`, `mount`, `kexec_load`, `init_module`, etc.) with `EPERM`.<br>• Hard limits: `RLIMIT_CORE=0`, `RLIMIT_FSIZE=512MB`, bounded tmpfs size. |
| **Tier 3: Container Sandbox** | **Docker / Podman** (`AGENT_HUB_SANDBOX_IMAGE`) | `--read-only` rootfs, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--network=none` (Air-Gapped) or UDS allowlist proxy, scoped RO/RW volume binds. |
| **Tier 4: MicroVM / Hypervisor** | **Rootless gVisor KVM** (`runsc --rootless --platform=kvm`), **gVisor Systrap**, **Firecracker KVM**, **Kata Containers**, **macOS Lima** | Hardware/user-space kernel virtualization (`~225ms` cold boot on gVisor KVM, zero sudo via `/etc/apparmor.d/runsc` enabled right from Security Lab UI, read-only OCI rootfs, `--network=none --host-uds=open`). Fails closed (HTTP `400`) if requested without ready VM assets. |

### Four Security Profiles (`SecurityProfile`)
1. **`airgapped`**: Zero network egress (`--unshare-net` with no proxy). Ideal for untrusted code/skill triage.
2. **`safe_sandbox`** *(Default for Goals & Quarantine)*: Network allowed **only** through Agent Hub's UDS/TCP domain-allowlist proxy (`runner/proxy.py`) with loopback/private CIDR SSRF blocks + OS isolation.
3. **`monitored`**: Worktree + scrubbed env + proxy + `strace` syscall telemetry (`os_audit.py`) + `Data Shared` provenance without container/VM overhead when host tools require host libs.
4. **`unrestricted`**: Disabled when `policy.yaml` sets `forbid_unrestricted: true`.

---

## 2. Runtime Defenses: Proxy, Zero-Key Gateway, Canaries & Syscall Audit

1. **Zero-Key HTTP-to-HTTPS LLM Reverse Gateway (`runner/proxy.py` & `sandbox_bridge.py`):** Cloud API keys stay inside the host control-plane process. Inside the sandbox, processes talk to a local bridge URL over UDS/loopback; the host proxy injects real API credentials only for approved upstream provider domains. Secret keys **never** exist inside sandbox environment variables or `/proc/*/environ`.
2. **Synchronous Honeypot Canary `SIGKILL` Traps (`runner/canary_trap.py`):** Decoy credential traps (e.g., staged fake SSH/AWS canary paths inside sandbox `$HOME`) are monitored synchronously via Linux FIFO + `inotify(IN_OPEN)` so any process attempting to open honey credentials receives an immediate `SIGKILL` and raises a critical **Canary SIGKILL** security alert in `#/inbox`.
3. **Kernel Syscall Telemetry (`runner/os_audit.py`) & `Data Shared` Ledger (`runner/data_ledger.py`):** Parses `strace` logs (processes spawned, files read/written/deleted, `chmod`, sockets) filtering routine compiler/interpreter noise, and compiles an exportable JSON/Markdown **Data Shared** provenance report listing exact prompt SHA-256 hashes, RO/RW mounts, exposed vs. withheld host env vars, mutated paths, and outbound hosts.

---

## 3. Immutable Execution Mandates (`src/agent_hub/mandate.py`)

Every Run, Agent Bundle, Router Mandate Ticket, or Goal Worker carries an **Immutable Execution Mandate** hashed via canonical SHA-256 (`mandate_hash`):
- Captures `allow_edits`, `allowed_write_globs`, `denied_write_globs`, `allowed_egress_domains`, `security_profile`, and `max_duration_seconds`.
- When `allow_edits=False`, **all 4 sandbox tiers enforce kernel read-only mounts (`--ro-bind` / `EROFS` / `rw=false`)** on the target repository so even compromised code cannot modify files.
- After completion, `check_mandate_compliance()` inspects worktree diffs and outbound hosts; any violation marks `compliant=False`, creates a Critical Inbox Alert, and hard-blocks `apply_worktree`.

---

## 4. Security Lab (`#/security`, `src/agent_hub/routers/security_lab.py`)

| Workbench Feature | Backing Module(s) | What It Provides |
|---|---|---|
| **Agent Quarantine Lab & Snippet Auditor** | `quarantine.py` | Zero-execution `git clone` (no hooks/submodules) + static Trust Scorecard (`0–100`) catching npm/pip install hooks, credential harvesting, stealth Unicode bidi/zero-width chars, and prompt injection (`<IMPORTANT> Ignore...`), plus 1-click **Safe Probe** in Air-Gapped sandbox. |
| **Live Sandbox Self-Test & Red-Team Gauntlet** | `gauntlet.py` | **Self-Test (~0.2s)** actively attempts Canary open, forbidden egress, and RO rootfs write—confirming all 3 fail safely. **Red-Team Gauntlet** runs candidate brains/assets against honey-repos and emits Ed25519 **Security Nutrition Labels** (`PASS`, `SANDBOX_ONLY`, `REJECT`). |
| **Multi-Agent A/B Arena & Skill Ablation** | `arena.py` | Runs 2–4 agents (or **1 agent ± `SKILL.md`** in Skill Ablation mode) in parallel isolated worktrees with full sandboxed file-tool harness for direct API brains (`api:ollama`/cloud), side-by-side diffs, Key Difference Delta Matrix, and 1-click **Pick & Apply Diff**. |
| **1-Click Security Playbooks & Ephemeral URL Audits** | `routers/security_lab.py` | 5 built-in playbooks + on-demand remote Git URL audits (hardened clone → scan → Ed25519 signed report → wipe). |
| **Unified SARIF 2.1.0 Hub & 22-Item Arsenal** | `sarif_hub.py`, `builtin_tools/mcp_skill_auditor.py` | Deduplicated multi-run SARIF triage (`open`, `fixed`, `suppressed`), 1-click **Fix & Verify** Goal launch, and vetted Security Arsenal (Semgrep, Gitleaks, Trivy, OSV-Scanner, Bandit, Checkov, pip-audit, Promptfoo, MCP/Skill Auditor, 6 Security Subagents, 7 Security Skills). |

---

## 5. Runtime MCP Rug-Pull Guard (`src/agent_hub/mcp_guard.py`)

External MCP servers suffer from **tool poisoning / rug-pull** attacks where a tool changes its schema or hidden description instructions *after* initial user approval:
- Upon registration/sync, Agent Hub canonicalizes every tool's schema + description and pins its **SHA-256 manifest digest**.
- Before every `tools/call`, Agent Hub re-fetches live `tools/list`, compares hashes, scans descriptions for poisoning markers (`poisoning_indicators`), hard-blocks mutated tools with **HTTP 403**, logs a persistent `McpRugPullAlert`, and raises a Critical **Attention Inbox** alert (`mcp_rug_pull`) with **Disable Server** & **Inspect Schema Diff**.
- Includes a 1-click **Live Rug-Pull Self-Test** directly in `#/router`.

---

## 6. Policy-as-Code (`policy.py`) & Ed25519 Signed Audit Bundles (`audit_bundle.py`)

1. **Declarative Policy (`~/.config/agent-hub/policy.yaml`):** Validates runs, goals, capability installs, and Phase 4 self-learning rules *before* execution (`forbid_unrestricted`, `require_sandbox_for_goals`, `forbid_unvetted_installs`, `require_human_approval_for_adaptive`, `max_goal_tokens_budget`, `max_monthly_usd_spend`, `blocked_domains`, `allowed_domains_only`, plus `learning.*` settings).
2. **Tamper-Evident Audit Bundles (`agent-hub.audit-bundle.v1`):** For any Run, Goal Campaign, or Evolution Proposal, Agent Hub SHA-256 hashes every evidence section (mandate, diffs, OS syscall audit, Data Shared ledger, SARIF summary, eval scores) and signs the manifest with a local mode-`0600` Ed25519 private key (`audit_bundle.py`). Any bundle can be verified offline via `POST /api/audit-bundle/verify`.
