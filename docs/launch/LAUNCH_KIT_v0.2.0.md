# Agent Hub v0.2.0 — Public Launch Copy & Release Kit (HITL Drafts)

> **HITL Policy:** Per `AGENTS.md` §3, none of these drafts are posted autonomously. Review, tweak any personal tone, and publish manually after the Render/Fly license webhook is live.

- **Landing & Pricing:** https://yeshwanthudayshankar.github.io/agent-hub/
- **GitHub Repository:** https://github.com/YeshwanthUdayshankar/agent-hub
- **PyPI (`uvx` 1-liner):** `uvx agent-hub-local serve --root ~/projects`
- **GHCR Container (Public):** `docker pull ghcr.io/yeshwanthudayshankar/agent-hub:latest`
- **Demo Video Artifact:** `dist/demo/agent-hub-v0.2.0-demo.mp4` (re-recordable anytime via `npm --prefix web run record:demo`)

---

## 1. GitHub Release `v0.2.0` Notes

**Title:** `Agent Hub v0.2.0 — 4-Tier OS Sandbox, Immutable Mandates, Security Lab & Self-Learning Engine`

```markdown
Agent Hub v0.2.0 is our first public PyPI + GHCR release: a local-first, sandboxed goal runner and multi-repo control plane for AI coding agents (`claude`, `gemini`, `codex`, `agy`, `opencode`, local Ollama), `SKILL.md` skills, CLI engines, and MCP servers.

### Quickstart (Zero Config, Loopback-Only)
```bash
uvx agent-hub-local serve --root ~/projects
# Open http://127.0.0.1:8765
```

Or via Docker:
```bash
docker run --rm -p 127.0.0.1:8765:8765 -v ~/projects:/workspace:ro ghcr.io/yeshwanthudayshankar/agent-hub:latest
```

### Highlights in v0.2.0
- **4-Tier OS & MicroVM Sandbox:** Linux `bwrap --unshare-net` + 22-syscall cBPF `seccomp` filter + synchronous FIFO/`inotify` Honeypot Canary `SIGKILL` traps + Zero-Key HTTP-to-HTTPS LLM Reverse Gateway + `strace` provenance; macOS Seatbelt (`sandbox-exec`); Docker/Podman; gVisor/Firecracker/Lima MicroVMs.
- **Kernel-Enforced Immutable Execution Mandates:** Bind-mount protected paths read-only (`--ro-bind` / `EROFS`), enforce post-turn glob write compliance before any worktree diff can be applied, and export Ed25519 Signed Audit Bundles.
- **Zero-Trust Security Lab (`#/security`):** Third-party `SKILL.md` Snippet Auditor, Agent Quarantine Lab with Trust Scorecards, Multi-Agent & Skill A/B Ablation Arena, Runtime MCP Tool-Poisoning ("Rug-Pull") Guard, and Unified SARIF 2.1.0 Findings Hub.
- **Dual-Graph Goal Orchestrator & Attention Inbox:** Strategist Planner -> human permission gates -> isolated git worktree Workers -> Verifier -> 1-click GitHub/GitLab PR with Security Scorecard.
- **5-Phase Self-Learning Lab (`#/learning`):** Scoped engineering rule memory, deterministic eval suites, human-gated `SKILL.md` evolution proposals with 1-click Rollback, contextual-bandit brain routing, and incident-to-guardrail synthesis.
- **100% Offline Ed25519 Commercial Tiers:** Pure-Python RFC 8032 `AHPRO-...` license verification (`<2ms`, zero phone-home calls).
```

---

## 2. Show HN Draft

**Title:** `Show HN: Agent Hub – Local-first OS sandbox and multi-repo control plane for AI coding agents`
**URL:** `https://github.com/YeshwanthUdayshankar/agent-hub`

**First Comment (Founder Context):**
```text
Hi HN — I built Agent Hub (`uvx agent-hub-local serve --root ~/projects`) after realizing I had Claude Code, Gemini CLI, custom Python CLIs, MCP servers, and dozens of `SKILL.md` / `AGENTS.md` files scattered across 20+ repos—all running with full access to `~/.ssh`, `~/.aws`, and my main git working trees.

Existing agent wrappers either push your code through a cloud relay or rely on prompt-level "please don't touch production files" instructions. I wanted kernel-enforced boundaries on `127.0.0.1` without giving up local speed:

1. 4-tier local sandboxing: On Linux it wraps any CLI agent or MCP server in rootless `bwrap --unshare-net` + a 22-syscall cBPF `seccomp` filter + synchronous honeypot canary traps (`SIGKILL` before exfiltration) + a local reverse proxy that injects LLM API keys on the host side so the sandboxed child never sees raw secrets in `env` or `/proc`. (Falls back to Seatbelt on macOS, Docker/Podman, or gVisor/Firecracker/Lima.)
2. Immutable Execution Mandates: You can mark paths kernel read-only (`--ro-bind` -> `EROFS`) per run or per reusable Agent Bundle, and worktree diffs are blocked from applying if post-turn glob guards fail.
3. Zero-Trust Quarantine & MCP Rug-Pull Guard: Paste or clone an untrusted third-party `SKILL.md` / agent repo into Quarantine before letting it near real code, run A/B skill ablations across two isolated git worktrees, and pin MCP tool schemas at runtime so mid-session description mutations get blocked.
4. Self-Learning Lab: Captures verified repo rules and drafts `SKILL.md` improvements behind a human approval diff + eval gate (with 1-click rollback).

Core control plane, discovery, and Safe Sandbox are MIT licensed (`pipx` / `uvx agent-hub-local`, zero telemetry, zero phone-home). Governance extras (declarative `policy.yaml`, Ed25519 signed audit bundles, multi-repo PR automation) use an offline RFC 8032 Ed25519 key (`AHPRO-...`) verified locally in pure Python.

Happy to answer questions about Linux `bwrap`/`seccomp` quirks with Node & Python coding CLIs, MCP tool-poisoning defenses, or multi-repo skill drift!
```

---

## 3. Reddit Drafts

### A. `r/LocalLLaMA`
**Title:** `I built an MIT-licensed local control plane + OS sandbox (`bwrap`/Seatbelt) to run Ollama & CLI coding agents across multiple repos safely`

```markdown
If you run local models (Ollama / vLLM / llama.cpp) alongside CLI coding agents across multiple repositories, two pain points show up fast:
1. Smaller/quantized local models occasionally hallucinate destructive shell commands or drift outside target directories.
2. Measuring whether a new `SKILL.md` prompt or quantized model actually beats your baseline usually means ad-hoc manual testing.

I open-sourced **Agent Hub** (`agent-hub-local` on PyPI, MIT core) to solve both on `127.0.0.1`:
- **Built-in Local-Model Coding Harness & Zero-Key Sandbox:** Runs local Ollama or any CLI binary inside an isolated git worktree + Linux `bwrap` / macOS Seatbelt / Docker / gVisor sandbox with kernel `--ro-bind` mandates and honeypot canary traps.
- **A/B Arena & Skill Ablation:** Run Model A vs. Model B (or Same Model +/- a `SKILL.md`) in parallel worktrees, compare composite test/lint/security scores + USD saved vs. cloud APIs, and apply the winning diff in 1 click.
- **Contextual-Bandit Brain Router & Learning Lab:** Learns which task clusters succeed on local models vs. frontier APIs and proposes human-reviewed `SKILL.md` upgrades.

Try it in one command:
```bash
uvx agent-hub-local serve --root ~/projects
```
- Repo: https://github.com/YeshwanthUdayshankar/agent-hub
- Demo & architecture: https://yeshwanthudayshankar.github.io/agent-hub/
```

### B. `r/ClaudeAI`
**Title:** `Open-sourced a local control plane for Claude Code, SKILL.md files, subagents, and MCP servers — with git worktree isolation and MCP rug-pull protection`

```markdown
Been living inside Claude Code + `.claude/agents/` + `SKILL.md` across a bunch of repos and built a local-first dashboard & OS sandbox for managing it all on `127.0.0.1`: **Agent Hub**.

What it adds around Claude Code (and Gemini/Codex CLIs):
- **Multi-Repo Library & Drift Sync:** Auto-discovers every `SKILL.md`, `.claude/agents/*.md`, `CLAUDE.md`/`AGENTS.md`, and MCP config across your workspace folders, flags SHA-256 drift, and attaches skills across repos via symlink, pinned copy, or ephemeral per-run mount.
- **Zero-Key OS Sandbox + Worktrees:** Runs Claude Code in isolated git worktrees inside `bwrap` / macOS Seatbelt with kernel read-only `--ro-bind` mandates and secret redaction—so third-party skills or MCP servers can't read `~/.ssh` or mutate protected files.
- **Quarantine & Runtime MCP Rug-Pull Guard:** Audit third-party `SKILL.md` snippets for prompt injection and block MCP servers that silently mutate tool schemas mid-session.

One-liner to try locally (MIT open-core, zero cloud account):
`uvx agent-hub-local serve --root ~/projects`

GitHub: https://github.com/YeshwanthUdayshankar/agent-hub
```

### C. `r/netsec`
**Title:** `Agent Hub: Sandboxing AI coding agents & MCP servers with rootless bwrap, cBPF seccomp, synchronous canary traps, and runtime MCP schema pinning`

```markdown
Sharing an open-source project tackling the local attack surface of autonomous coding CLIs and third-party MCP servers (`SKILL.md` prompt injection, credential theft from `~/.ssh` / `~/.aws` / `/proc/self/environ`, and mid-session MCP tool-description rug-pulls).

**Architecture highlights (`src/agent_hub/`):**
- **4-Tier Isolation:** Rootless Linux `bwrap --unshare-net` + 22-syscall cBPF `seccomp` filter + macOS Seatbelt + rootless containers + gVisor/Firecracker MicroVMs.
- **Zero-Key Host Reverse Proxy:** Sandboxed agent processes receive synthetic placeholder tokens over a local UDS/loopback bridge; real API keys are injected only on the host side toward allowlisted TLS upstreams.
- **Synchronous Honeypot Canary Traps:** Decoy credential traps trigger immediate process-tree `SIGKILL` and provenance logging (`strace` syscall ledger).
- **Kernel Immutable Mandates & Signed Audit Bundles:** `--ro-bind` (`EROFS`) enforcement on protected paths + RFC 8032 Ed25519 signed execution & SARIF 2.1.0 audit bundles.
- **Runtime MCP Rug-Pull Guard:** Cryptographically pins approved MCP tool schemas and halts tool dispatch on unapproved schema/description drift.

Code & threat-model docs: https://github.com/YeshwanthUdayshankar/agent-hub
```

---

## 4. X / Twitter Thread & LinkedIn Post

### X / Twitter Launch Post (Attach `dist/demo/agent-hub-v0.2.0-demo.mp4`)
```text
AI coding agents have full shell access to ~/.ssh, ~/.aws, and your main git branch—and most third-party SKILL.md files & MCP servers run completely unsandboxed.

Today I'm open-sourcing Agent Hub v0.2.0: a local-first OS sandbox & multi-repo control plane for AI agents.

uvx agent-hub-local serve --root ~/projects

70s walkthrough below:
- Zero-Trust Quarantine & SKILL.md prompt-injection auditor
- Rootless bwrap + seccomp + canary SIGKILL traps + kernel --ro-bind mandates
- Runtime MCP Rug-Pull Guard
- Dual-Graph Goal Orchestrator + Skill A/B Arena
- Human-gated Self-Learning Lab + Ed25519 Signed Audit Bundles

100% local (127.0.0.1), MIT open-core, zero telemetry.

GitHub: https://github.com/YeshwanthUdayshankar/agent-hub
Site: https://yeshwanthudayshankar.github.io/agent-hub/
```

### LinkedIn Post (Attach `dist/demo/agent-hub-v0.2.0-demo.mp4`)
```text
Shipping Agent Hub v0.2.0 today — an open-core, local-first control plane and 4-tier OS sandbox for teams and builders running AI coding agents (Claude Code, Gemini CLI, Codex, local Ollama), SKILL.md playbooks, and MCP servers across multiple repositories.

Why build this?
Prompt rules don't stop a poisoned SKILL.md or mutated MCP tool from reading ~/.ssh or editing CI workflows. Agent Hub enforces boundaries at the OS level while keeping everything on 127.0.0.1:

- 4-Tier Sandbox (Linux bwrap + seccomp + canary traps, macOS Seatbelt, Docker, gVisor/Firecracker) with host-side Zero-Key credential injection
- Kernel-enforced Immutable Execution Mandates (--ro-bind) & Runtime MCP Rug-Pull Guard
- Multi-Agent & Skill A/B Arena across isolated git worktrees
- Human-gated Self-Learning Lab & tamper-evident Ed25519 Signed Audit Bundles

Try it in 10 seconds:
uvx agent-hub-local serve --root ~/projects

GitHub: https://github.com/YeshwanthUdayshankar/agent-hub
Landing page: https://yeshwanthudayshankar.github.io/agent-hub/
```

---

## 5. 70-Second Demo Video Storyboard (`dist/demo/agent-hub-v0.2.0-demo.mp4`)

| Timestamp | Screen / Flow | Lower-Third Caption / Voiceover Beat |
|---|---|---|
| `0:00–0:10` | Overview & Multi-Repo Inventory | Discover repos, `SKILL.md` skills, CLI agents & OS sandbox backends on `127.0.0.1`. |
| `0:10–0:24` | Security Lab -> Snippet Auditor & Quarantine | Catch prompt-injection exfiltration in third-party skills & quarantine untrusted repos read-only. |
| `0:24–0:36` | Event Router -> Live MCP Rug-Pull Self-Test | Detect & block mid-session MCP tool-poisoning ("rug-pull") mutations automatically. |
| `0:36–0:46` | Composable Agent Bundles | Combine Agent Brain + Skills + Kernel Read-Only (`--ro-bind`) Immutable Execution Mandate. |
| `0:46–0:58` | Dual-Graph Goal Orchestrator | Plan -> Human Permission Gate -> Isolated Worktree Execution -> Verified Final Report & Diff. |
| `0:58–1:10` | Self-Learning Lab & Ed25519 Audit Bundle | Review synthesized `SKILL.md` upgrades in Attention Inbox, approve diff, and inspect Signed Audit Bundle. |
