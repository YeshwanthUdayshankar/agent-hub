# Engine Manifest Specification (`agent-hub.yaml`)

Standalone CLI agent engines are discovered and registered in three ways (highest precedence wins):

1. **Zero-config auto-detection / UI registration:** Agent Hub inspects `pyproject.toml` (`[project.scripts]` / `[tool.poetry.scripts]`) and `package.json` (`"bin"`), probes `--help` safely, or lets you register any binary via **+ Register Local CLI** (`POST /api/cli-tools`).
2. **Repo-local:** place `agent-hub.yaml` at the root of the engine's repository.
3. **Central registry (non-invasive):** place `*.yaml` files in `~/.config/agent-hub/engines/` (or pass `--registry-dir`). Central manifests override repo-local manifests with the same engine `id`.

## Schema

```yaml
schema_version: 1
engines:
  - id: my-security-scanner           # Unique engine identifier
    name: Security Scanner            # Display name in UI
    description: Runs sandboxed checks against a target repository.
    kind: cli-engine
    cwd: "{{engine_repo}}"            # Working dir (supports {{engine_repo}} or absolute path)
    command:                          # Discrete argv list (never passed to sh -c)
      - uv
      - run
      - my-scanner
      - scan
      - "{{inputs.target_repo}}"
      - --mode
      - "{{inputs.mode}}"
      - --out
      - "{{run.artifact_dir}}"
    execution:
      mode: stream                    # stream (default) | pty (interactive xterm.js terminal)
      default_isolation: direct       # direct | worktree
      mutates_target: false
      timeout_seconds: 1800
    env:
      load_engine_dotenv: true        # Optional: load <cwd>/.env
      load_target_dotenv: false       # Optional: load <target_repo>/.env
    inputs:
      target_repo:
        type: repo                    # repo | path | string | enum | boolean | integer
        label: Target Repository
        required: true
      mode:
        type: enum
        label: Scan Mode
        values: [quick, deep]
        default: quick
    artifacts:
      - "**/*.md"
      - "**/*.sarif"
      - "**/*.patch"
```

## Available Template Variables

| Variable | Description |
|---|---|
| `{{inputs.<key>}}` | Validated user input from the UI form |
| `{{inputs.extra_args}}` | Optional whitespace-split extra CLI arguments appended cleanly as discrete `argv` tokens (validated against shell metacharacters) |
| `{{target_repo}}` | Effective target repository path (worktree path when isolated) |
| `{{engine_repo}}` | Resolved `cwd` of the engine |
| `{{run.id}}` | Unique run identifier (`run_...`) |
| `{{run.artifact_dir}}` | Dedicated artifact directory for this run (surfaced in the UI Artifacts tab) |
| `{{artifact_dir}}` | Shorthand alias for `{{run.artifact_dir}}` |
