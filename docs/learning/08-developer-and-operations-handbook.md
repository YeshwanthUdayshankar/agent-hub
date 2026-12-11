# 08 — Developer & Operations Handbook

## 1. Installation & Running Modes

| Mode | Command | Notes |
|---|---|---|
| **Quick Launch (`uvx`, No Node)** | `uvx agent-hub-local serve --root /path/to/projects` | Serves bundled React UI from `agent_hub/_web_dist/` on `http://127.0.0.1:8765`. |
| **Homebrew (`Formula/agent-hub.rb`)** | `brew install local/agenthub/agent-hub` | Installs wheel-backed `agent-hub` / `agent-hub-local` CLI on macOS & Linux (see `README.md`). |
| **Development Mode (UI Hot Reload)** | Backend: `uv run agent-hub serve --root /path/to/projects --no-watch`<br>Frontend: `cd web && npm run dev` | FastAPI runs on `:8765`; Vite proxies API/WS calls from `:5173`. |
| **Docker (Loopback)** | `docker build -t agent-hub . && docker run --rm -p 127.0.0.1:8765:8765 -v /path/to/projects:/workspace -v agent-hub-data:/data agent-hub` | Multi-stage build bundling Vite assets. |
| **OS Startup Service** | `uv run agent-hub service install --root /path/to/projects` | Installs systemd user unit (Linux) or launchd LaunchAgent (macOS). |

---

## 2. Extending Agent Hub

### 2.1 Declaring a Standalone CLI Engine (`agent-hub.yaml`)
Drop an `agent-hub.yaml` file inside a repo (or `~/.config/agent-hub/engines/*.yaml`) to expose typed inputs (`repo`, `enum`, `string`, `boolean`, `integer`), worktree isolation, and execution mode (`stream` or `pty`). See [../MANIFEST_SPEC.md](../MANIFEST_SPEC.md) for the complete schema.

### 2.2 Adding Custom Skills & Eval Suites
- Skills follow `.agents/skills/<slug>/SKILL.md` (or `.claude/skills/<slug>/SKILL.md`) with YAML frontmatter (`name`, `description`).
- Attach an **Eval Suite** in `#/learning` (`Evolution & Skills -> New Eval Suite`) or `POST /api/learning/evals` using any combination of deterministic checks (`exact`, `contains`, `not_contains`, `regex`, `json_valid`, `json_keys`, `python_assert`).
- Drafted skills generated from recurring episodes (`POST /api/learning/skills/synthesize` or **Draft Skill Proposal** in `#/learning`) pass Poison Guard automatically and queue in `#/inbox` for 1-click approval & signed audit bundle export.

### 2.3 Connecting External Agents via MCP
External coding agents (`claude`, `agy`, `gemini`, `hermes`) can share Agent Hub's Goal Orchestrator and ARTEX Shared Graph:
- **Stdio transport:** Configure command `["agent-hub", "mcp"]` (optional `--url http://127.0.0.1:8765/api/mcp`; bridges stdio to the running local Agent Hub daemon).
- **HTTP transport:** Point JSON-RPC 2.0 requests to `POST http://127.0.0.1:8765/api/mcp`.
- Useful entry tools: `get_context_pack`, `claim_lease` / `release_lease`, `record_coverage`, `commit_fact`, `vote_memory`, `recommend_brain`, `create_goal`.

### 2.4 Enforcing Organization Guardrails (`~/.config/agent-hub/policy.yaml`)
Example production policy combining execution security and Phase 4 self-learning governance:

```yaml
enabled: true
forbid_unrestricted: true
require_sandbox_for_goals: true
forbid_unvetted_installs: true
require_human_approval_for_adaptive: true
max_goal_tokens_budget: 250000
max_monthly_usd_spend: 50.0
blocked_domains:
  - "*.pastebin.com"
  - "169.254.169.254"
learning:
  enabled: true
  auto_apply_lessons: false
  require_inbox_for_skills: true
  prefer_local_reflector: true
  monthly_usd_cap: 5.0
  min_eval_delta: 0.01
  block_learning_from_quarantine: true
```

---

## 3. Environment Variables Reference

| Variable | Purpose |
|---|---|
| `AGENT_HUB_DATA_DIR` | Override SQLite (`hub.db`), worktrees, cloned repos, run logs, playbooks, and audit bundle storage path. |
| `AGENT_HUB_CONFIG_DIR` | Override `config.yaml`, `policy.yaml`, `env-profiles/`, and signing keys directory. |
| `AGENT_HUB_CONFIG` | Explicit path override for `config.yaml`. |
| `AGENT_HUB_ROOTS` | Path-separated (`:` on POSIX, `;` on Windows) fallback workspace roots when no CLI `--root` or `config.yaml` roots are set. |
| `AGENT_HUB_POLICY_FILE` | Explicit path override for `policy.yaml`. |
| `AGENT_HUB_STRICT_CSRF` | Set `1` to enforce `X-Agent-Hub-Token` CSRF validation strictly on every mutation. |
| `AGENT_HUB_LICENSE_PUBKEY` | Override the Ed25519 public key hex used to verify `AHPRO-...` offline license tokens. |
| `AGENT_HUB_GITHUB_API_URL` | Override GitHub REST API base URL for GitHub Enterprise or isolated testing. |
| `AGENT_HUB_GITHUB_CLONE_DIR` | Override target directory for hardened GitHub capability repository clones (defaults to `<data_dir>/repos`). |
| `GITHUB_TOKEN` / `GH_TOKEN` | Optional GitHub personal access token for higher search/preview API rate limits or private repositories. |
| `AGENT_HUB_SANDBOX_IMAGE` | OCI container image used when Tier-3 Docker/Podman isolation is enabled. |
| `AGENT_HUB_FIRECRACKER_KERNEL` / `_ROOTFS` | Paths enabling Tier-4 Firecracker KVM microVMs. |
| `AGENT_HUB_LIMA_INSTANCE` | Custom Lima VM instance name on macOS. |

---

## 4. Verification, Testing & Release Checks

```bash
# 0. Canonical 6-layer verification gate (L1-L2 quick or full L1-L6)
./scripts/verify_all.sh --quick
./scripts/verify_all.sh

# 1. Python lint & full backend suite
.venv/bin/python -m ruff check src tests
.venv/bin/python -m pytest -v

# 2. Targeted Self-Learning & Orchestrator suite (Phases 1-4 + Core)
.venv/bin/python -m pytest \
  tests/test_learning_phase1.py \
  tests/test_learning_phase2.py \
  tests/test_learning_phase3.py \
  tests/test_learning_phase4.py \
  tests/test_goal_orchestrator.py \
  tests/test_inventory_tagger.py \
  tests/test_runner_and_api.py \
  tests/test_phase1_phase2_architecture.py \
  tests/test_sprint3_sprint4.py -v

# 3. Frontend strict TypeScript + Vite production build
cd web && npm run build

# 4. Full 24-flow Playwright Chrome E2E + multi-viewport overflow audit
cd web && npm run test:ui

# 5. Build self-contained PyPI wheel bundling web/dist -> src/agent_hub/_web_dist/
uv run python scripts/build_release.py
```

---

## 5. Troubleshooting Quick Reference

| Symptom | Root Cause / Fix |
|---|---|
| `PolicyViolationError` (HTTP `403`) on run/skill synthesis | Active `policy.yaml` rule blocked an unrestricted profile, unvetted install, blocked egress domain, or disabled learning (`enabled: false`). Inspect `#/learning` -> `Security & Context Pack` or `#/settings`. |
| `Evolution proposal target file modified since baseline` (`400`) | Target file changed on disk after proposal creation (`base_sha256` drift check). Review diff or pass `force=true` only when safe. |
| MCP tool blocked with `HTTP 403` (`mcp_guard`) | Tool schema/description changed after SHA-256 pinning (rug-pull defense). Inspect diff under `#/router` -> **MCP Rug-Pull Guard** before re-pinning. |
| `No Chromium/Chrome executable found` in `test:ui` | Install Chromium/Chrome or set `CHROME_PATH=/path/to/chrome` and run outside restricted sandbox mounts. |
| `Sandbox backend 'microvm' requested without VM assets` (`400`) | Use **Enable Tier-4 gVisor KVM** inside `#/security` (Linux) or start Lima VM (macOS), or switch backend to `auto`. |
