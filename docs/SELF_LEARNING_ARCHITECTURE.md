# Agent Hub — Self-Learning & Continuous Evolution Architecture

This document specifies the architecture and implementation of **Agent Hub's self-learning, self-improving, and self-hardening control plane**. It composes **ACE** (structured evolving playbooks), **GEPA** (trace-reflective Pareto optimization), **Letta/Mem0** (tiered self-editing memory), **contextual bandit routing**, and **security-aware negative learning** directly on top of Agent Hub's existing primitives.

## Implementation Status Matrix

| Phase | Status | Implemented Modules & Surfaces | Tests |
| :--- | :--- | :--- | :--- |
| **Phase 1: Tiered Memory, Context Packs & Bidirectional MCP** | **Implemented** | `src/agent_hub/learning/{poison_guard,memory_engine,context_pack}.py`, `db.py` (`learning_memories`, `learning_episodes`, `coverage_records`, `work_leases`), `goal_planner.py`, `goal_orchestrator.py`, `mcp_server.py` (8 tools + 3 resources), `routers/learning.py`, `server.py` + `routers/security_lab.py` human verdict hooks | `tests/test_learning_phase1.py` |
| **Phase 2: Eval Suites, GEPA Pareto Evolution & Signed Rollback** | **Implemented** | `src/agent_hub/learning/{evaluator,evolver}.py`, `db.py` (`eval_suites`, `eval_runs`, `evolution_proposals`), `audit_bundle.py` (`evolution_proposal`), `attention.py` (`learning_proposal` cards), `routers/learning.py`, `mcp_server.py` (`list_evolution_proposals`) | `tests/test_learning_phase2.py` |
| **Phase 3: Adaptive Bandit Routing & Negative-Lift Pruning** | **Implemented** | `src/agent_hub/learning/bandit_router.py`, `db.py` (`routing_stats`), `ModelPool.reorder_by_scores()` (`runner/providers.py`), `goal_orchestrator.py`, `server.py` + `routers/security_lab.py`, `routers/learning.py`, `mcp_server.py` (`recommend_brain`, `list_negative_lift`) | `tests/test_learning_phase3.py` |
| **Phase 4: Auto-Skill Synthesis, Security Self-Hardening & Graph Events** | **Implemented** | `src/agent_hub/learning/{skill_synthesizer,security_hardener,event_bridge}.py`, `policy.py` (`LearningPolicy`), `event_router.py` (`graph_finding`, `failure_spike`, `skill_drift`), `evolver.py` new-file create/rollback, `routers/learning.py`, `mcp_server.py` (`synthesize_skill`, `record_security_incident`) | `tests/test_learning_phase4.py` |
| **Phase 5: Frontend Learning Lab UI (`#/learning` & `#/inbox` actions)** | **Implemented** | `web/src/components/LearningLabView.tsx`, `web/src/components/AttentionInboxView.tsx` (`learning_proposal` diff preview + Approve/Reject), `web/src/App.tsx` (`#/learning` route & nav badge), `web/src/api.ts`, `web/src/types.ts` | `npm run build` (`tsc -b && vite build`), `web/e2e/ui.e2e.mjs` (Flow #23) |

---

## 1. Baseline & Existing Primitives

Prior to Phases 1–5, Agent Hub's only cross-run persistence of learned knowledge was `_index_campaign_knowledge()` in `src/agent_hub/runner/goal_orchestrator.py`, which promotes `verified_fact`, `finding`, and `diff_summary` rows from `goal_facts` (`trust='trusted'`, `confidence='high'`) into `workspace_knowledge` (`src/agent_hub/db.py`), and injected the 15 most recent rows (`list_workspace_knowledge(limit=15)`).

Meanwhile, Agent Hub **already possessed** almost every subsystem required for closed-loop self-improvement:

| Existing Primitive | Module(s) | Role in Self-Learning Design |
| :--- | :--- | :--- |
| **Isolated Worktrees & Diffs** | `runner/worktree.py`, `runner/orchestrator.py` | Safe parallel execution of candidate `SKILL.md` / `AGENTS.md` / playbook mutations + human Accept/Discard signal |
| **Multi-Agent A/B Arena & Skill Ablation** | `arena.py`, `runner/orchestrator.py` | Built-in side-by-side execution, composite scoring (`_compute_composite_score`), winner selection, and Skill OFF vs. ON verification |
| **Goal Orchestrator & Dual-Graph Memory** | `runner/goal_orchestrator.py`, `runner/goal_planner.py` | Produces verifier outcomes, retry traces, `goal_facts`, and consumes retrieved context + routing recommendations |
| **Workspace Knowledge Table** | `db.py` (`workspace_knowledge`) | Seed storage ready to expand into tiered semantic, procedural, and episodic memory |
| **4-Tier Sandbox, Canaries & OS Audit** | `runner/sandbox.py`, `canary_trap.py`, `os_audit.py`, `proxy.py` | Supplies rich security telemetry (syscalls, egress blocks, canary kills) for negative learning |
| **Immutable Mandates & Attention Inbox** | `mandate.py`, `attention.py` | Enforces zero-mutation bounds during background evolution and gates every promoted change on human approval |
| **Quarantine, MCP Guard, SARIF & Gauntlet** | `quarantine.py`, `mcp_guard.py`, `sarif_hub.py`, `gauntlet.py` | Scans generated lessons/skills against prompt injection and grows red-team regression probes from real incidents |
| **Cross-Repo Linker & Drift Sync** | `linker.py` | Propagates approved skills across repositories via symlink/copy + SHA-256 drift detection |
| **Scheduler, Event Router, Analytics & Signed Bundles** | `scheduler.py`, `event_router.py`, `analytics.py`, `audit_bundle.py`, `policy.py` | Schedules overnight evolution within `policy.yaml` USD caps, triggers on failure spikes, tracks brain costs/savings, and signs rollouts with Ed25519 |

### Key Gaps Addressed by This Implementation
1. **Recency-only memory injection:** Fixed `limit=15` injection lacked task-relevance scoring, outcome voting (`helpful`/`harmful`), or scoping (`global` / `repo` / `skill` / `bundle`).
2. **Wasted human & verifier signals:** Clicking *Apply Worktree*, *Discard*, picking an *Arena Winner*, or replying in `awaiting_input` previously taught the system nothing for future runs.
3. **Static skills & instructions:** `SKILL.md`, subagents, and `AGENTS.md` did not evolve automatically from failing traces or A/B ablations.
4. **Static brain selection & `ModelPool` order:** Cost, success rate, and security telemetry recorded in `runs` and `analytics.py` did not dynamically adapt model/bundle selection.
5. **Untapped security feedback loop:** Real sandbox blocks, SARIF regressions, and MCP rug-pulls did not auto-generate new `gauntlet.py` probes or negative anti-patterns.

---

## 2. High-Level Closed-Loop Architecture

```mermaid
flowchart TD
    subgraph Execution["Existing Agent Hub Execution Surfaces"]
        Runs["Single & Multi-Turn CLI Runs"]
        Goals["Goal Orchestrator (DAG Workers + Verifier)"]
        Arena["A/B Arena & Skill Ablation"]
        Sec["Canary / OS Audit / Gauntlet / SARIF / MCP Guard"]
        Human["Human Signals (Apply/Discard Diff, Arena Winner, Inbox Replies)"]
    end

    subgraph Learning["Self-Learning Engine (src/agent_hub/learning/)"]
        Collector["1. Experience Collector (Traces, Diffs, Scores, Telemetry, Cost)"]
        Reflector["2. Multi-Signal Reflector (Lessons, Anti-Patterns, Skill Drafts)"]
        PoisonGuard["3. Memory Poisoning & Security Gate (Quarantine + Gauntlet + Policy)"]
        Memory["4. Tiered Playbook & Memory Store (Global / Repo / Skill / Bundle)"]
        Evolver["5. GEPA / Arena Evolution Lab (Pareto Candidates + Eval Suites)"]
        Router["6. Adaptive Bandit Router (Brain + Skill + Sandbox Selector)"]
    end

    subgraph Governance["Control Plane & Filesystem Source of Truth"]
        Inbox["Attention Inbox (#/inbox) — Diff + Scorecard Approval"]
        FS["Filesystem (SKILL.md, AGENTS.md, playbooks/*.md) + Linker Sync"]
        Planner["Goal Planner, Run Modal & ModelPool"]
        Audit["Ed25519 Signed Audit Bundle & Lossless Rollback"]
    end

    Runs & Goals & Arena & Sec & Human --> Collector
    Collector --> Reflector
    Collector --> Router
    Reflector --> PoisonGuard
    PoisonGuard --> Memory
    Memory --> Evolver
    Evolver -->|"Isolated Worktree + Eval + Gauntlet"| PoisonGuard
    PoisonGuard -->|"Verified Gain >= min_delta"| Inbox
    Inbox -->|"1-Click Approve"| FS
    Inbox -->|"Snapshot & Provenance"| Audit
    Memory & Router --> Planner
    FS -->|"Symlink / Copy Drift Sync"| Runs & Goals
```

---

## 3. Core Self-Learning Capabilities

### 3.1 Tiered, Scored Memory & Playbook Store
Upgrade `workspace_knowledge` into a **4-scope hierarchical store** (`learning_memories`) backed by human-readable Markdown mirrors on disk (`~/.config/agent-hub/playbooks/` and `<repo>/.agent-hub/playbook.md`) so the filesystem remains inspectable and rebuildable:

- **Four Memory Scopes:**
  1. `global`: User-wide engineering preferences, formatting mandates, and tool hygiene.
  2. `repo`: Repository-specific build/test commands, invariants, and architectural constraints (keyed by `repo_id`).
  3. `skill`: Pitfalls, flag edge cases, and preconditions tied to a specific `SKILL.md` / subagent asset.
  4. `bundle`: Brain/model-specific behavioral adaptations (e.g., strict `<tool_call>` formatting hints injected only when running local Ollama `qwen3.5-4b-64k` vs. frontier `agy`/Claude).
- **Three Memory Kinds:**
  - `fact`: Verified architectural truths (superset of current `goal_facts` promotion).
  - `lesson` / `anti_pattern`: ACE-style atomic rules carrying `helpful_count`, `harmful_count`, `evidence_run_ids`, `tags`, and time-decay weights.
  - `episode`: Compressed summary of past `runs` / `goal_campaigns` (task signature, assets used, outcome status, root cause, human verdict).
- **Hybrid Context Retrieval:**
  Replace `limit=15` with scored retrieval within a strict prompt token budget:
  $$\text{score}(m, q) = w_{\text{lex}}\,\text{BM25}(q, m) + w_{\text{emb}}\,\cos(e_q, e_m) + \text{clamp}\!\big(0.1 \cdot (h^+ - h^-), -0.5, +0.5\big) \cdot \text{decay}(\Delta t)$$
  Embeddings can optionally be computed locally (e.g., via Ollama) with graceful degradation to pure lexical/BM25 when disabled or air-gapped.

---

### 3.2 Multi-Signal Automatic Reflector
Terminal lifecycle hooks across `server.py`, `goal_orchestrator.py`, `routers/security_lab.py` (`arena.py`), and `learning/memory_engine.py` (`record_human_verdict`), paired with `learning/evolver.py`, `learning/skill_synthesizer.py`, and `learning/security_hardener.py`, convert normal usage into learning deltas without extra manual prompting:

| Signal Source | Trigger Event | Learning Action |
| :--- | :--- | :--- |
| **Worktree Apply / PR Created** | Human clicks *Apply to Target Repo* or *Create PR* | Cast `+1 helpful` vote on every memory/skill injected into that run; record positive episode. |
| **Worktree Discarded / Edited** | Human discards worktree or modifies files before applying | Run diff-comparison reflection (*agent diff vs. human expectation*) to extract corrective repo/global rules; vote `-1` if an injected lesson misled the run. |
| **Multi-Turn Corrections** | User replies in `awaiting_input` correcting direction or constraints | Distill the correction into a concise rule scoped to `repo` or `global` so the same instruction isn't repeated across sessions. |
| **A/B Arena Winner** | User selects `winner_run_id` in `arena_matches` | Perform **pairwise trajectory reflection** comparing winner vs. loser (diff quality, tool efficiency, security alerts) — substantially higher signal than scalar pass/fail. |
| **Verifier & Tool Failures** | `GoalIntent` fails verification, retries, or non-zero exit code | Extract actionable root-cause rule (e.g., `"Run uv run pytest instead of pytest in this repo"`). |

---

### 3.3 GEPA-Style Pareto `SKILL.md` & `AGENTS.md` Evolution Lab
Combine **GEPA (Genetic-Pareto trace reflection)** with Agent Hub's existing **A/B Arena** worktrees and **Skill A/B Ablation** to evolve `SKILL.md`, subagents, and `AGENTS.md` files safely:

1. **Repo & Asset Eval Suites (`eval_suites` / `.agent-hub/evals/*.yaml`):**
   - Author custom deterministic checks (`pytest`/`ruff`/`tsc`, `json_valid`, `json_keys`, `regex`, `python_assert`), **plus** auto-mined regression cases synthesized from past discarded/failed runs.
   - Include Agent Hub telemetry metrics in grading: SARIF new findings count (`0` required), `os_audit` alert count, Canary status, duration, and USD cost.
2. **Trace-Driven Delta Mutation (Preventing Context Collapse):**
   - Run the baseline asset across the eval suite inside `safe_sandbox` worktrees.
   - Feed full failing execution traces (stderr, tool outputs, verifier failures, security blocks) into a Reflector LLM to propose **structured incremental diffs** (add/edit/prune targeted instructions or skill steps) rather than rewriting the entire `SKILL.md` blindly.
3. **Parallel Arena Evaluation & Multi-Objective Pareto Archive:**
   - Evaluate 2–4 candidate mutations in parallel via `arena.py` worktrees.
   - Maintain a **Pareto frontier** (`evolution_proposals`) across orthogonal objectives instead of collapsing everything into one scalar:
     - **Accuracy** (eval pass rate + verifier score)
     - **Security Posture** (Canary/Mandate/OS-audit/Gauntlet score = 100%)
     - **Efficiency** (latency + USD cost — keeping e.g. a `$0` local Ollama-tuned variant alongside a frontier `agy`/Claude variant)
4. **Anti-Regression & Security Gate:**
   A candidate is eligible for promotion **only if**:
   $$\text{eval\_score}_{\text{candidate}} \ge \text{eval\_score}_{\text{baseline}} + \Delta_{\min} \quad\land\quad \text{security\_regressions} = 0$$

---

### 3.4 Automatic Skill Synthesis & Cross-Repo Fleet Propagation
Turn repeated multi-step problem solving into shared, audited skills across all indexed repos:

1. **Trajectory Pattern Miner (`learning/skill_synthesizer.py`):** Periodically clusters successful `goal_campaigns` and multi-turn `runs` by command sequences, files touched, and problem tags across repositories.
2. **Skill + Eval Drafting:** Drafts a candidate `SKILL.md` (with frontmatter, `when_to_use`, verification steps, and known pitfalls) plus a companion eval case.
3. **Empirical Skill A/B Ablation:** Automatically triggers Agent Hub's **Skill A/B Ablation** (`Skill OFF` vs. `Skill ON`) in `arena.py` to prove the synthesized skill yields measurable lift in accuracy, speed, or token efficiency.
4. **Fleet Sync via `linker.py`:** After `quarantine.py` static scanning and **Attention Inbox** approval, writes the skill to the central library and uses `linker.py` (symlink/copy + existing SHA-256 drift sync) to distribute updates across matching repositories.

---

### 3.5 Adaptive Brain / Bundle / `ModelPool` Routing (Contextual Bandits)
Use the empirical performance ledger already collected in `runs`, `arena_matches`, and `analytics.py` to continuously optimize execution routing (`learning/bandit_router.py`):

- **Feature Context Vector:** `(repo_language/tags, task_category, asset_ids, sandbox_tier, mandate_strictness)`.
- **Observed Multi-Objective Reward:** Weighted combination of `task_success`, `human_accept_diff`, `1 - cost_penalty`, `latency_score`, and hard zeroing on security/canary violations.
- **Thompson Sampling / UCB1 Policy Outputs:**
  1. **Run Modal & Goal Planner Advisors:** Recommend the highest-value `(brain, model, skill_bundle)` tuple before launch—automatically routing routine tasks to `$0` local Ollama models wherever empirical parity exceeds a configured threshold (e.g., `>= 90%`), reserving frontier quota (`agy` / Claude / Codex) for high-complexity intents.
  2. **Dynamic `ModelPool` Failover Ordering:** Re-rank fallback models on `429`/quota errors (`goal_orchestrator.py`) by historical success rate for that specific task cluster rather than a fixed static list.
  3. **Negative-Lift Asset Pruning:** Surface skills or lessons whose running ablation/outcome delta is `<= 0` for one-click retirement in `#/learning`.

---

### 3.6 Security-Aware Negative Learning & Self-Hardening
Convert Agent Hub's Zero-Trust runtime telemetry into durable defensive improvements without weakening isolation:

- **Telemetry Classification (`os_audit.py`, `proxy.py`, `mandate.py`, `canary_trap.py`):**
  - **Benign Sandbox Friction** (e.g., worker cleanly attempted to fetch `pypi.org` or `registry.npmjs.org` while fixing a dependency and was blocked by `safe_sandbox`) → Proposes a tightly scoped Mandate/Bundle allowlist suggestion in `#/inbox` rather than loosening defaults globally.
  - **Unsafe or Anomalous Behavior** (e.g., touching Honeypot canary paths, escaping write-glob mandates, attempting exfiltration) → Logs a high-severity `anti_pattern`, downgrades the asset/trial's trust score in `agent_trials`, and blocks promotion.
- **Automated Gauntlet Probe Synthesis (`gauntlet.py`):**
  Whenever `quarantine.py`, `mcp_guard.py` (schema rug-pull), or `sarif_hub.py` catches a novel prompt injection, poisoned MCP tool description, or recurring vulnerability pattern, synthesize a sanitized **regression probe** for `gauntlet.py` so every future skill/agent evolution is continuously tested against real-world incidents encountered on your machine.

---

### 3.7 Scheduled "Night-Shift" Evolution & Inbox Governance
Automate self-improvement asynchronously without surrendering human control:

- **Triggers:**
  - **Cron (`scheduler.py`):** Nightly or `@weekly` evolution jobs constrained by `policy.yaml` budget caps (or pinned to local Ollama / `agy` subscription quota for `$0` marginal cost).
  - **Event-Driven (`event_router.py`):** Emit an evolution ticket automatically when a skill's recent failure rate exceeds a threshold (e.g., 3 consecutive failures or a SARIF regression).
- **Mandatory Confinement:**
  Every background evolution job executes inside an isolated Git worktree under `safe_sandbox` and an **Immutable Execution Mandate** (`mandate.py`) permitting writes **only** to staged candidate files in the worktree—never production repositories or global `~/.agents/skills/` directly.
- **Unified Attention Inbox (`#/inbox`) Review:**
  Winning evolutions appear as structured **`learning_proposal`** cards showing:
  1. Unified diff of the `SKILL.md` / `AGENTS.md` / Playbook edit
  2. Before vs. After Eval, Arena, Cost/Savings, and Gauntlet scorecards
  3. Provenance links to the exact failed/winning runs that motivated the change
  4. **Approve & Apply**, **Reject (with feedback)**, or **1-Click Rollback** (backed by `audit_bundle.py` Ed25519 Signed Audit Bundles)

---

## 4. Implemented Data Schema, Backend Modules & UI Integration

### 4.1 SQLite Schema Additions (`src/agent_hub/db.py`)

```sql
-- 1. Scoped semantic facts, scored lessons, and anti-patterns (replaces/extends workspace_knowledge)
CREATE TABLE IF NOT EXISTS learning_memories (
  id TEXT PRIMARY KEY,
  scope_type TEXT NOT NULL,              -- 'global' | 'repo' | 'skill' | 'bundle'
  scope_id TEXT NOT NULL DEFAULT '*',    -- repo_id, asset_id, bundle_id, or '*'
  kind TEXT NOT NULL,                    -- 'fact' | 'lesson' | 'anti_pattern'
  title TEXT NOT NULL,
  rule_text TEXT NOT NULL,
  tags_json TEXT NOT NULL DEFAULT '[]',
  helpful_count INTEGER NOT NULL DEFAULT 0,
  harmful_count INTEGER NOT NULL DEFAULT 0,
  trust_status TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'trusted' | 'quarantined' | 'retired'
  source_run_ids_json TEXT NOT NULL DEFAULT '[]',
  embedding_blob BLOB,                   -- optional local vector embedding
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 2. Episodic trace summaries & human verdict linkage per run/campaign
CREATE TABLE IF NOT EXISTS learning_episodes (
  id TEXT PRIMARY KEY,
  run_id TEXT,
  campaign_id TEXT,
  repo_id TEXT,
  task_signature TEXT NOT NULL,
  injected_memory_ids_json TEXT NOT NULL DEFAULT '[]',
  outcome_status TEXT NOT NULL,
  human_verdict TEXT,                    -- 'applied' | 'discarded' | 'edited' | 'arena_winner' | 'arena_loser'
  reflection_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

-- 3. Eval suites & deterministic/gauntlet/arena run history
CREATE TABLE IF NOT EXISTS eval_suites (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  scope_type TEXT NOT NULL,              -- 'repo' | 'skill' | 'bundle' | 'global'
  scope_id TEXT NOT NULL,
  cases_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_runs (
  id TEXT PRIMARY KEY,
  suite_id TEXT NOT NULL,
  asset_sha256 TEXT NOT NULL,
  playbook_version INTEGER NOT NULL,
  accuracy_score REAL NOT NULL,
  security_passed INTEGER NOT NULL,      -- 1 = zero canary/mandate/gauntlet regressions
  avg_cost_usd REAL NOT NULL DEFAULT 0.0,
  avg_duration_s REAL NOT NULL DEFAULT 0.0,
  details_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

-- 4. Pending/promoted self-improvement proposals (surfaced in #/inbox & #/learning)
CREATE TABLE IF NOT EXISTS evolution_proposals (
  id TEXT PRIMARY KEY,
  target_kind TEXT NOT NULL,             -- 'skill' | 'agents_md' | 'playbook' | 'bundle' | 'mandate_allowlist'
  target_path TEXT NOT NULL,
  base_sha256 TEXT NOT NULL,
  diff_text TEXT NOT NULL,
  baseline_eval_id TEXT NOT NULL,
  candidate_eval_id TEXT NOT NULL,
  pareto_metrics_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending_review', -- 'pending_review' | 'approved' | 'rejected' | 'rolled_back'
  snapshot_path TEXT NOT NULL,
  audit_bundle_path TEXT,
  created_at TEXT NOT NULL,
  resolved_at TEXT
);

-- 5. Typed coverage records (prevents ARTEX "no issue found" false-negative traps)
CREATE TABLE IF NOT EXISTS coverage_records (
  id TEXT PRIMARY KEY,
  anchor_id TEXT NOT NULL,
  repo_id TEXT,
  tool_or_agent TEXT NOT NULL,
  ruleset TEXT NOT NULL DEFAULT '',
  git_sha TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'clean',
  evidence_run_id TEXT,
  expires_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 6. Mutual-exclusion multi-agent coordination leases
CREATE TABLE IF NOT EXISTS work_leases (
  id TEXT PRIMARY KEY,
  anchor_id TEXT UNIQUE NOT NULL,
  owner_agent TEXT NOT NULL,
  campaign_id TEXT,
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);

-- 7. Contextual bandit routing stats per (task_cluster, repo, asset, brain)
CREATE TABLE IF NOT EXISTS routing_stats (
  id TEXT PRIMARY KEY,
  task_cluster TEXT NOT NULL,
  repo_id TEXT NOT NULL DEFAULT '*',
  asset_id TEXT NOT NULL DEFAULT '*',
  brain_id TEXT NOT NULL,                -- provider + model identifier
  trials INTEGER NOT NULL DEFAULT 0,
  successes INTEGER NOT NULL DEFAULT 0,
  human_accepts INTEGER NOT NULL DEFAULT 0,
  human_rejects INTEGER NOT NULL DEFAULT 0,
  security_incidents INTEGER NOT NULL DEFAULT 0,
  avg_cost_usd REAL NOT NULL DEFAULT 0.0,
  avg_latency_s REAL NOT NULL DEFAULT 0.0,
  updated_at TEXT NOT NULL
);
```

### 4.2 Implemented Backend Layout, REST API & Bidirectional MCP Surface

- **Core package (`src/agent_hub/learning/`):**
  - `poison_guard.py` *(Implemented)* — Reuses `quarantine.scan_text_for_risks()` + stealth Unicode + canary/mandate/trust verification.
  - `memory_engine.py` *(Implemented)* — Scoped deduplicated CRUD, lexical relevance scoring (`tokenize`, `score_relevance`), disk Markdown mirrors (`<data_dir>/playbooks/*.md`), and `record_human_verdict()` votes.
  - `context_pack.py` *(Implemented)* — `build_context_pack()` merging `inventory_tags`, direct `inventory_components` (PURLs), open SARIF `security_findings`, ranked `learning_memories`, `workspace_knowledge`, `coverage_records`, `work_leases`, and recent `learning_episodes` under strict `token_budget` and `trust` fencing.
  - `evaluator.py` *(Implemented)* — Deterministic 7-check grader (`exact`, `contains`, `not_contains`, `regex`, `json_valid`, `json_keys`, subprocess `python3 -I` `python_assert`), weighted accuracy, `security_passed`, cost, and latency tracking.
  - `evolver.py` *(Implemented)* — GEPA Pareto `compute_pareto_frontier()` & `evolve_asset()`, target path confinement, concurrent SHA-256 drift detection, `approve_proposal()` with Ed25519 Signed Audit Bundles, `reject_proposal()`, and atomic `rollback_proposal()`.
  - `bandit_router.py` *(Implemented)* — Deterministic task clustering (`classify_task_cluster`), UCB1 + quality/security/cost/latency scoring (`score_routing_stat`), `$0` local-model parity promotion (`recommend_brains`), `ModelPool.reorder_by_scores()` integration, and negative-lift memory/route pruning (`find_negative_lift_candidates`, `retire_negative_lift_memories`).
  - `skill_synthesizer.py` *(Implemented)* — Recurring pattern miner (`mine_recurring_patterns`) and Poison-Guard-scanned `SKILL.md` + companion eval suite synthesis (`synthesize_skill_candidate`), supporting new-file inbox approval and clean deletion rollback.
  - `security_hardener.py` *(Implemented)* — Classifies sandbox/security incidents into benign registry friction (`benign_friction` allowlist hints) vs. unsafe/hostile behavior (`hostile_or_unsafe` sanitized defensive `anti_pattern` + Gauntlet regression probe JSON under `<data_dir>/gauntlet_probes/`).
  - `event_bridge.py` *(Implemented)* — `evaluate_graph_triggers()` emitting `failure_spike` and uncovered critical SARIF `graph_finding` events into `EventRouterService` to issue Mandate Tickets.
- **FastAPI Router (`src/agent_hub/routers/learning.py` — Implemented):**
  - Memories & Context Packs: `GET/POST /api/learning/memories`, `POST /api/learning/memories/{id}/vote|status`, `GET /api/learning/episodes`, `POST /api/learning/context-pack`
  - Coverage & Leases: `GET/POST /api/learning/coverage`, `GET /api/learning/leases`, `POST /api/learning/leases/claim`, `DELETE /api/learning/leases/{lease_id}`
  - Evals & Proposals: `GET/POST /api/learning/evals`, `GET /api/learning/evals/{suite_id}/runs`, `GET /api/learning/proposals`, `POST /api/learning/proposals/{id}/approve|reject|rollback`, `GET /api/learning/proposals/{id}/audit-bundle`
  - Routing & Pruning: `GET /api/learning/routing/stats`, `POST /api/learning/routing/outcome`, `POST /api/learning/routing/recommend`, `GET /api/learning/pruning/candidates`, `POST /api/learning/pruning/retire`
  - Phase 4 Automation & Hardening: `GET /api/learning/policy`, `GET /api/learning/skills/patterns`, `POST /api/learning/skills/synthesize`, `POST /api/learning/security/harden`, `GET /api/learning/security/probes`, `POST /api/learning/events/evaluate`
- **Bidirectional MCP Producer (`src/agent_hub/mcp_server.py` — Implemented):**
  - **Tools:** `get_context_pack`, `query_asset_graph`, `query_exploration`, `commit_fact` (Poison-Guard gated at `pending`), `record_coverage`, `claim_lease`, `release_lease`, `vote_memory`, `list_evolution_proposals`, `recommend_brain`, `list_negative_lift`, `synthesize_skill`, `record_security_incident` (alongside `list_capabilities`, `create_goal`, `get_goal`, `approve_goal`, `continue_goal`, `search_knowledge`).
  - **Resources (`resources/list`, `resources/read`):** `hub://context/workspace`, `hub://findings/open`, `hub://memories/trusted`.
- **Declarative Policy Controls (`~/.config/agent-hub/policy.yaml` — Implemented in `policy.py`):**
  ```yaml
  learning:
    enabled: true
    auto_apply_lessons: false
    require_inbox_for_skills: true
    prefer_local_reflector: true
    monthly_usd_cap: 5.00
    min_eval_delta: 0.01
    block_learning_from_quarantine: true
  ```

### 4.3 UI Integration (`web/src/` — Implemented Phase 5)
1. **Learning Lab (`web/src/components/LearningLabView.tsx`, routed at `#/learning` in `App.tsx`):**
   - **Memories & Playbooks:** Filter rules by scope (`global`, `repo`, `skill`, `bundle`) and trust (`trusted`, `pending`, `quarantined`, `retired`), search rules/tags, add scoped rules via Poison-Guard, upvote/downvote, promote/retire, and 1-click *Retire Flagged* for negative-lift memories.
   - **Evolution & Skills:** Inspect `evolution_proposals` with baseline vs. candidate accuracy deltas and Pareto badges, expand unified diffs, 1-click *Approve & Apply*, *Reject*, *Rollback*, download/inspect Ed25519 Signed Audit Bundles, and synthesize `SKILL.md` candidates from mined recurring episode patterns.
   - **Routing Intelligence:** Observed contextual bandit stats table (`task_cluster`, `brain_id`, `repo_id`, trials, success rate, human verdicts, security incidents, cost, latency) plus an interactive brain recommendation tester highlighting `$0` local parity promotion.
   - **Security & Context Pack:** Active `LearningPolicy` summary, ARTEX graph event trigger sweep, auto-synthesized Gauntlet regression probes list, and an interactive Context Pack compiler preview.
2. **Attention Inbox (`web/src/components/AttentionInboxView.tsx`, `#/inbox`):**
   Adds `learning_proposal` filter pill, unified diff preview, and 1-click *Approve & Apply*, *Reject*, and *Open Learning Lab* controls wired alongside Goal approvals and verified worktree diffs.

---

## 5. Security, Anti-Poisoning & Governance Invariants

Self-learning introduces a **persistent prompt-injection ("memory poisoning") attack surface** if untrusted agent output can rewrite future instructions. Agent Hub enforces four non-negotiable invariants:

1. **Zero Positive Learning from Untrusted Executions:** Any run from `agent_trials` (`quarantined`), Canary `SIGKILL`, Mandate violation, or `mcp_guard.py` rug-pull is strictly prohibited from creating `lesson`, `fact`, or `SKILL.md` candidates. Such runs emit **only** negative security telemetry and `gauntlet.py` regression probes.
2. **Mandatory Static Scan Before Storage or Review:** Every candidate lesson, rule, or synthesized `SKILL.md` must pass `quarantine.py`'s prompt-injection, credential-exfiltration, and hidden-Unicode checks before entering `learning_memories` or `evolution_proposals`.
3. **Kernel-Confined Evolution:** Overnight or event-triggered evolution runs strictly in `safe_sandbox` worktrees under an Immutable Execution Mandate (`mandate.py`) scoping writes exclusively to staged candidate files—never live repos or global skill folders.
4. **Atomic Rollback & Signed Provenance:** Every approved promotion snapshots the prior asset SHA-256 and embeds the proving `baseline_eval_id`, `candidate_eval_id`, and `diff_text` inside the Ed25519 Signed Audit Bundle (`audit_bundle.py`), enabling 1-click verified rollback.

---

## 6. Phased Rollout Roadmap

| Phase | Status | Deliverables | Primary User Value |
| :--- | :--- | :--- | :--- |
| **Phase 1: Tiered Memory + Context Packs + Bidirectional MCP** | **Implemented** | `learning_memories`, `learning_episodes`, `coverage_records`, `work_leases`, `poison_guard.py`, `memory_engine.py`, `context_pack.py`, Planner/Worker/Verdict wiring, & 8-tool / 3-resource MCP bus. | Agent stops repeating the same mistakes across runs and shares live workspace context across external agents (`agy`, Hermes, Claude Code). |
| **Phase 2: Eval Suites + GEPA Pareto Evolution + Signed Rollback** | **Implemented** | `eval_suites`/`eval_runs`/`evolution_proposals`, 7-check `evaluator.py`, GEPA Pareto `evolver.py`, `#/inbox` `learning_proposal` cards, Ed25519 Audit Bundles, & lossless rollback. | Existing `SKILL.md` and `AGENTS.md` assets measurably improve over time without silent regressions. |
| **Phase 3: Adaptive Bandit Routing + Negative-Lift Pruning** | **Implemented** | `routing_stats` + `bandit_router.py` wired into `ModelPool.reorder_by_scores()`, Goal Orchestrator, Worktree/Arena verdicts, local-parity promotion, negative-lift pruning, REST & MCP tools. | Higher success rates and automatic routing to `$0` local models wherever empirical quality matches frontier models. |
| **Phase 4: Auto-Skill Synthesis + Security Hardening + Graph Events** | **Implemented** | `skill_synthesizer.py`, `security_hardener.py` (anti-patterns + Gauntlet probes), `event_bridge.py` (`failure_spike` & `graph_finding` triggers -> `EventRouterService`), `LearningPolicy`, REST & MCP tools. | Recurring workflows auto-draft vetted skills; real incidents permanently harden Gauntlet & trigger router tickets. |
| **Phase 5: Frontend Learning Lab UI** | **Implemented** | `#/learning` (`LearningLabView.tsx`: Playbook Explorer, Pareto Evolution diff/approve/rollback/audit bundle, Skill Synthesizer, Bandit Routing Intelligence, Gauntlet Probes & Context Pack tester) + `#/inbox` `learning_proposal` controls (`AttentionInboxView.tsx`, `App.tsx`, `api.ts`, `types.ts`). | Zero-CLI visual inspection and 1-click governance of every learned asset, policy, and routing trend. |
