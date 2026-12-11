# 03 — Execution Engine & ARTEX Goal Orchestrator

## 1. Run Execution Lifecycle (`src/agent_hub/runner/orchestrator.py`)

Every run—whether launched manually, via an Agent Bundle, via Cron Schedule, inside A/B Arena, or by a Goal Worker—flows through `RunOrchestrator`:

```mermaid
stateDiagram-v2
    [*] --> queued: POST /api/runs (Policy Check + Mandate Built)
    queued --> running: Allocate Worktree + Prepare Ephemeral Skills + Launch Sandbox
    running --> awaiting_input: Agent finishes turn & awaits user clarification (native session ID saved)
    awaiting_input --> running: POST /api/runs/{id}/input (--resume / --conversation)
    running --> succeeded: Exit 0 + Mandate Compliance Verified
    running --> failed: Non-zero exit / Policy / Timeout / Canary SIGKILL
    running --> cancelled: User cancel
    succeeded --> [*]: Record Routing Stat + Verdict Hooks + Context Episode
    failed --> [*]: Record Negative Telemetry + Graph Trigger Sweep Candidate
```

### Key Execution Capabilities
1. **Discrete `argv` Manifest Substitution (`cli-engine`):** Renders `{{inputs.*}}`, `{{inputs.extra_args}}`, `{{target_repo}}`, `{{engine_repo}}`, and `{{run.artifact_dir}}` / `{{artifact_dir}}` safely without shell interpolation.
2. **CLI-as-Agent Mode (`cli_agent_runner.py`):** Wraps any local binary (`ruff`, `pytest`, `trivy`, custom scripts) in a multi-step agent loop driven by any configured Brain (`api:ollama`, cloud API, or coding CLI), restricting tool invocation to the target binary (+ optional companion CLIs). Also honors `local_repo_path` and `mcp_server_id` in Skill/Subagent frontmatter via `adapters.py` to auto-mount cloned repositories read-only and attach linked stdio MCP tools inside the sandbox.
3. **Native Multi-Turn Session Continuity:** Parses `stream-json` init/result events from coding CLIs (`agy --conversation <id>`, `claude --resume <id>`, `gemini --resume <id>`), falling back to redacted transcript context injection for CLIs without native resume flags.
4. **Live Browser Streaming & Interactive PTY:**
   - **Stream mode:** Parses NDJSON tool calls, responses, token counts, and errors via `stream_formatter.py`, broadcasting over `/api/runs/{id}/stream` while scrubbing secrets via `env_redactor.py`.
   - **PTY mode:** Allocates a real pseudo-terminal (`pty.openpty`) bridged to `/api/runs/{id}/pty` (`xterm.js` + `@xterm/addon-fit`) for interactive confirmation prompts and full-screen TUIs.
5. **Git Worktree Isolation (`runner/worktree.py`):**
   - Mutating runs branch cleanly at `agent-hub/<run-id>` inside `<data_dir>/worktrees/`.
   - Ephemeral skills injected into `.agent-hub-ephemeral/` are automatically excluded from unified git diffs (`worktree.py`), keeping patches spotless.
   - Human **Apply to Target Repo** triggers **worktree acceptance hooks** (`learning/memory_engine.py` + `learning/bandit_router.py`), **Discard Worktree** triggers rejection telemetry, and **Create PR** (`runner/pr_creator.py`) opens GitHub/GitLab PRs embedding a Security & Provenance Scorecard.

---

## 2. Multi-Provider Brain Layer & `ModelPool` Failover (`runner/providers.py` & `llm_client.py`)

`llm_client.py` uses Python stdlib HTTP (`urllib.request`) with zero heavy SDK bloat to speak uniformly to:
- **Local Ollama** (auto-probed on `127.0.0.1:11434/api/tags`, tagged `$0` free local execution)
- **Anthropic Messages API**
- **OpenAI Chat Completions & OpenRouter API**
- **Google Gemini API**
- **Custom OpenAI-Compatible Endpoints** (`providers.yaml`)
- **Local Coding CLIs** (`agy`, `claude`, `gemini`, `codex`, `opencode`) via `adapters.py`

### `ModelPool` Cooldown & Contextual Bandit Reordering
During Goal Campaigns, `ModelPool`:
- Tracks consecutive errors and HTTP `429` rate-limit cooldowns per Brain, failing over automatically to backup candidates in `brain_pool`.
- Integrates Phase 3 **`ModelPool.reorder_by_scores()`**: at campaign start or step dispatch, candidates are re-ordered using historical contextual bandit UCB1 scores (`recommend_brains()`), promoting proven `$0` local Ollama models ahead of paid cloud APIs whenever empirical accuracy meets the local-parity threshold (`0.85`).

---

## 3. ARTEX-Style Goal Orchestrator (`goal_orchestrator.py` & `goal_planner.py`)

Unlike blind single-prompt loops, Agent Hub separates **Planning**, **Permission Gating**, **Execution**, **Verification**, and **Knowledge Promotion**.

```mermaid
flowchart TD
    Prompt["User Goal Prompt (+ Selected Repos & Brain Pool)"] --> Ctx["Phase 1 Context Pack Compiler (Asset Graph + SARIF + Playbooks + Coverage + Leases)"]
    Ctx --> Planner["Zero-Tool Strategist Planner (goal_planner.py)"]
    Planner -->|"Minimal Intent DAG + Install Requests"| Gate{"Human Permission Gate (#/goals or #/inbox)"}
    Gate -->|Approve Installs| Installer["Capability Installer (Built-ins / Skills / Isolated Venv Packages)"]
    Installer --> Gate
    Gate -->|Approve & Execute| Sched["Wave Scheduler (max_parallel_workers + Anchor Work Leases)"]
    Sched --> Worker["Sandboxed Worker Run (Worktree + Immutable Mandate + Ephemeral Skills)"]
    Worker -->|"Success / Failure / Cost / Latency"| Verify["Deterministic Verifier (verify_intent_outcome)"]
    Verify -->|Accepted| Facts["Promote Goal Facts + Knowledge Store + Coverage Stamp + Bandit Update"]
    Verify -->|"Rejected / Adaptive Step"| Adapt["Planner Re-plan / Next Wave (or Pause if Untrusted)"]
    Facts -->|All Steps Done| Report["Synthesize final_report_md + Save Checkpoint (state.json, plan.md)"]
    Report -->|Optional| PhaseNext["Continue Phase N -> N+1 (append or fork)"]
```

### Key Architectural Properties of the Goal Engine
1. **Zero-Tool Strategist Planner:** Inspects the live workspace catalog, registered MCP tools, and the Phase 1 **ARTEX Context Pack** without executing arbitrary tools during planning, returning a structured Intent DAG (`seq`, `title`, `objective`, `anchor`, `depends_on`, `assigned_asset_id`, `run_mode`, `allow_edits`, `acceptance_criteria`).
2. **Permission-Gated Capability Installation (`capability_installer.py`):** When the Planner spots a capability gap (e.g., SSRF-hardened built-in `web-search-agent`, `security-auditor` skill, an external CLI package, or a `github_repo` candidate discovered via GitHub search), it emits a `GoalInstallRequestRecord` requiring explicit approval (plus Trust Scorecard inspection, `policy.yaml` checks, and typed package name confirmation for unvetted third-party packages), cloning/building approved wrappers before executing.
3. **Anchor-Scoped Work Leases & Coverage:** Workers skip redundant work if a valid `coverage_record` already attests clean analysis for that anchor/SHA, and claim temporary exclusive `work_leases` so parallel workers do not stomp on the same target anchor.
4. **Trust Separation Against Prompt Injection:** Observations originating from web tools or external HTTP MCP servers are stamped `trust="untrusted"`. Untrusted facts are fenced inside `<untrusted_observations>` blocks in Context Packs and automatically halt `auto_approve_adaptive` escalation so untrusted web text cannot self-approve destructive follow-up steps.
5. **Budgets, Auto-Resume & Durable Checkpoints:** Campaigns enforce `max_tokens_budget` and `max_duration_seconds`, auto-resume cleanly across daemon restarts (`auto_resume=True`), and snapshot full campaign memory/plans on disk (`state.json`, `execution_plan.md`) so users can branch or continue multi-phase work (`Phase N -> N+1`).
