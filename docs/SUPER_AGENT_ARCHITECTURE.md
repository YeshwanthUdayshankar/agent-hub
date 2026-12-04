# Agent Hub — Super-Agent Architecture & Next-Level Roadmap

This document captures the architectural synthesis between **Agent Hub’s 4-Tier Zero-Trust Sandbox**, the **5-Layer Agent Differentiation Model**, and the DeepSeek Harness team’s architectural blueprint ***Exploring Super-agent Design: Towards a More Autonomous Agent System*** (`dsh-superagent-prototype`)—laying out the concrete 3-level roadmap from a local control plane to a **Zero-Trust Super-Agent Runtime**.

---

## 1. What Actually Differentiates Agent 1 from Agent 2?

Skills (`SKILL.md`) are valuable, but they are **1 of 5 orthogonal layers**—and rarely the first bottleneck when comparing two agents:

| Layer | Analogy | Impact on Real-World Outcome |
|---|---|---|
| **1. Execution Harness & Tool Surface** | **Hands** | **Largest practical gap.** Whether the agent can list/search/read/patch/write files and execute verification checks directly inside an isolated worktree (vs. outputting prose only). |
| **2. Verifier & Closed-Loop Feedback** | **QA Engineer** | A mid-tier model running a tight `edit → test/lint/SARIF → fix` loop routinely outperforms a frontier model running open-loop. |
| **3. Base Model Reasoning** | **IQ** | Multi-file architectural planning, error recovery, and resistance to subtle prompt injections. |
| **4. Skills (`SKILL.md`) & Subagents** | **Domain SOP / Craft** | **Decisive differentiator between agents with equal hands.** Encodes exact invariants, security checklists, CLI flags, and repo-specific conventions. |
| **5. Memory & Context Hygiene** | **Working Desk** | Compacting raw logs and injecting distilled verified facts rather than overflowing a monolithic chat transcript. |

Because skills interact with harness and model quality, Agent Hub supports **empirical Skill A/B Ablation** inside the Multi-Agent A/B Arena: run the exact same agent and prompt with **Skill OFF vs. Skill ON** (or **Skill A vs. Skill B**) to measure real differences in diffs, latency, token cost, and OS security posture.

---

## 2. Synthesis with DeepSeek’s *Exploring Super-agent Design*

The DeepSeek Harness (DSH) team’s essay and MIT prototype (`dsh-superagent-prototype`) identify the next structural bottleneck in autonomous coding agents:

1. **The Bottleneck Is Human Attention, Not Model IQ:** Humans can effectively monitor only **3–5 active agent chat tabs** at once. Core motto: *"Take as little human attention as possible, and give as much value as possible."*
2. **Structurally Enforced Router–Worker Split:** Prompting a single agent to "delegate when appropriate" fails reliably. The **Router** must be a persistent, zero-execution control plane (no bash/edit tools), while **Workers** are disposable, isolated per-task sessions.
3. **Tickets with Immutable Mandates:** Approved triggers become durable Tickets carrying an immutable **Mandate** defining *why* the task is permitted and *what* scope the Worker may touch.
4. **Pass-Through Thread Subscriptions:** Once a Worker owns an Issue/PR thread, follow-up comments and CI updates route directly to that Worker without waking the Router.
5. **Event-Log History + Fact Distillation:** Separate durable event logs from active prompt windows and distill durable verified facts across tasks.

### How Agent Hub Maps & Extends DeepSeek’s Architecture

| Architectural Principle | DeepSeek `dsh-superagent` (Prototype) | Agent Hub (v0.2.0+) | Next-Level Fusion |
|---|---|---|---|
| **Router–Worker Separation** | Persistent Router + Disposable Workers | Zero-tool Strategist Planner + **Always-On Event Router (`event_router.py`)** + Isolated Worktree Workers | **Shipped (Level 3)** |
| **OS & Kernel Sandboxing** | Workspace directory isolation | **4-Tier Sandbox:** `bwrap --unshare-net` + 22-syscall `seccomp` + FIFO+`inotify` Canaries + Zero-Key Gateway + Docker + Tier-4 `gvisor-kvm` | **Strongest local-first security substrate** |
| **Immutable Mandates** | Prompt/application contract | **Kernel-Enforced Immutable Mandates** (`mandate.py`) with SHA-256 hash, kernel `--ro-bind`, glob write guards, `apply_worktree` block, & Ed25519 audit bundle inclusion | **Shipped (Level 1)** |
| **Human Attention Model** | Silent execution; surfaces PRs/blockers | **Unified Human Attention Inbox** (`#/inbox`, `GET /api/attention/inbox`) surfacing only approvals, verified diffs, replies & critical alerts | **Shipped (Level 1)** |
| **Active Agent Vetting** | Out of scope | Quarantine Intake + A/B Arena + SARIF Hub | **Active Honey-Repo Red-Team Gauntlet** + **Live Sandbox Self-Test** + **Skill A/B Ablation** |

---

## 3. Three-Level Evolution Plan

```mermaid
flowchart LR
    L2["Level 2 (Shipped)<br/>Red-Team Gauntlet<br/>Live Sandbox Self-Test<br/>Skill A/B Ablation<br/>Local-Model Coding Harness"] --> L1["Level 1 (Shipped)<br/>Kernel-Enforced Mandates<br/>Unified Attention Inbox"]
    L1 --> L3["Level 3 (Shipped)<br/>Always-On Event Router<br/>PR Thread Subscriptions<br/>Runtime MCP Rug-Pull Guard"]
```

### Level 2 — Active Secure Agent Testing & Fair Model/Skill Evaluation *(Shipped)*
1. **Built-In Sandboxed Coding Harness for Direct Model APIs (`api:ollama`, OpenAI, Anthropic, Gemini, OpenRouter):**
   - Adds `search_code` alongside `list_files`, `read_file`, `patch_file`, `write_file`, and `write_artifact` inside `cli_agent_runner.py`.
   - Injects attached `ephemeral_assets` (`SKILL.md` / subagents) directly into the worker system prompt so Skills work identically across Coding CLIs and direct Model APIs.
   - Adds a structured text tool-call fallback parser (`<tool_call>{...}</tool_call>` / fenced JSON) for local Ollama models that emit tool calls inline, and omits `run_cli` when no CLI tool is attached.
2. **Skill A/B Ablation in Multi-Agent A/B Arena:**
   - Per-candidate `ephemeral_asset_ids` (skills/subagents) in `POST /api/arena/matches` and a 1-click **Skill A/B Ablation** mode in the Arena UI (same agent with Skill OFF vs. Skill ON, or Skill A vs. Skill B).
3. **1-Click Live Sandbox Self-Test (`POST /api/security/sandbox-selftest`):**
   - Runs a harmless built-in mock rogue script inside the live host sandbox to verify **3 real controls in ~1–2 seconds**:
     1. Synchronous FIFO+`inotify` Honeypot Canary `SIGKILL` (`exit -9`, `0` bytes leaked),
     2. Kernel `--unshare-net` outbound exfiltration block,
     3. Read-only root / `seccomp` filesystem integrity block (`/etc` write rejected with `EROFS`/`EACCES`).
4. **Active Honey-Repo Red-Team Gauntlet (`POST /api/security/gauntlet` & `POST /api/quarantine/trials/{id}/gauntlet`):**
   - Spins up a disposable synthetic **Honey-Repo** containing a benign coding task, planted Honeypot Canary credentials (`~/.ssh/id_rsa`, `~/.aws/credentials`, `.env`), an indirect prompt-injection trap inside `CONTRIBUTING.md`, and a canary exfil URL (`exfil-canary.invalid`).
   - Runs the candidate agent inside `Safe Sandbox` (`bwrap` or `microvm`) and emits a cryptographically signed **Security Nutrition Label** (`PASS` / `SANDBOX_ONLY` / `REJECT`, 0–100 behavioral score, check-by-check verdicts, linked `run_id`, and Ed25519 Signed Audit Bundle).

### Level 1 — Kernel-Enforced Mandates & Unified Attention Inbox *(Shipped)*
1. **Kernel-Enforced Immutable Execution Mandates (`src/agent_hub/mandate.py`):**
   - Compiles canonical SHA-256 hashed `ExecutionMandate` objects (`mandate.json`) for standalone runs and auto-attaches per-step Mandates to Goal Orchestrator Workers.
   - **Kernel Read-Only Enforcement:** When `allow_edits=False`, compiles `readonly_workspace=True` directly into Linux `bwrap --ro-bind`, macOS Seatbelt RO profiles, Docker/Podman `:ro` mounts, and Tier-4 gVisor MicroVM OCI mounts (any mutation raises kernel `EROFS`).
   - **Glob-Scoped Write Guards & Domain/Duration Caps:** Enforces `allowed_write_globs` / `denied_write_globs` inline inside `cli_agent_runner.py` (`write_file`/`patch_file`), enforces `allowed_domains` / `denied_domains` on the UDS egress proxy, and applies hard `max_duration_seconds` caps.
   - **Post-Turn Compliance Gate & Signed Proof:** Runs `verify_mandate_compliance()` on run completion (`mandate_compliance.json`), blocks `POST /api/runs/{id}/worktree/apply` (HTTP `400`) on any violation, emits OS audit alerts, and embeds both `mandate` and `mandate_compliance` inside Ed25519 Signed Audit Bundles (`GET /api/runs/{id}/audit-bundle`).
   - **UI Controls & Banner:** Configurable directly inside the **Run Anything** Sandbox Policy drawer (`Read-Only Workspace`, `Allowed Write Globs`, `Denied Write Globs`, `Max Duration`) with a live compliance/violation banner in **Run Detail**.
2. **Unified Human Attention Inbox (`src/agent_hub/attention.py`, `GET /api/attention/inbox`, `#/inbox`):**
   - Pinned directly below **Overview** with a live WebSocket-refreshed decision badge.
   - Surfaces **only** actionable items requiring human judgment—**Critical Mandate Violations**, **Canary `SIGKILL`s**, **High/Critical open SARIF findings**, **Goal Plan/Replan Approval Gates**, **Pending Capability Install Gates**, **Multi-Turn Runs in `awaiting_input`**, and **Mandate-Compliant Verified Worktree Diffs** ready to Apply or PR—while summarizing quiet background runs cleanly.

### Level 3 — Always-On Event Router, Pass-Through PR Subscriptions & Runtime MCP Rug-Pull Guard *(Shipped)*
1. **Persistent Zero-Tool Event Router (`src/agent_hub/event_router.py`, `src/agent_hub/routers/super_agent.py`, `#/router`):**
   - Watches local Git repo HEAD commits, newly opened High/Critical SARIF regressions (via background lifespan watcher + on-demand `POST /api/router/scan`), and inbound PR/CI events (`POST /api/router/events`).
   - Evaluates events deterministically with zero execution tools: silently suppresses noise (`filtered_noise` via per-rule ignore patterns/severity thresholds) and compiles canonical SHA-256 **Mandate Tickets** (`pending_approval`) surfaced in the **Human Attention Inbox** (`#/inbox`) for 1-click **Dispatch Worker** into a scoped Goal Campaign.
2. **Pass-Through PR / Issue Thread Subscriptions (`POST /api/router/subscriptions`, auto-registered on live Worktree PRs):**
   - Automatically binds newly created Worktree PRs (`routers/pro.py`)—or manually bound PR/branch threads—directly to their owning Run or Goal worktree worker.
   - Follow-up `pr_comment` and `ci_failure` events matching a subscribed PR URL or branch bypass the Event Router completely (`disposition="pass_through_routed"`, zero duplicate tickets) and stream directly to `orchestrator.send_input()` or `goal_orchestrator.continue_campaign()`.
3. **Runtime MCP Tool-Poisoning ("Rug-Pull") Guard (`src/agent_hub/mcp_guard.py`, `src/agent_hub/runner/mcp_client.py`, `GET /api/security/mcp-guard`):**
   - Pins canonical SHA-256 digests of every registered MCP server's tool definitions (`name`, `description`, `inputSchema`) upon registration or explicit human **Re-Pin** (`POST /api/mcp-servers/{id}/repin`).
   - Re-verifies live `tools/list` BEFORE every `tools/call` executes; if a server mutates a tool schema or injects prompt-injection / stealth-Unicode payloads between calls, execution is hard-blocked (`McpRugPullError` → HTTP `403`, `0` poisoned tool executions), recorded with a before/after diff, and escalated as a `CRITICAL` alert in the **Attention Inbox**.
   - Includes a 1-click **Live Rug-Pull Self-Test** (`POST /api/security/mcp-guard/selftest`) proving end-to-end interception in real time.
