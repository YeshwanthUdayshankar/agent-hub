import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "../..");
const venvCli = path.join(repoRoot, ".venv/bin/agent-hub");
const PORT = 18766;
const BASE_URL = `http://127.0.0.1:${PORT}`;
const OUT_BASE = path.join(repoRoot, "docs/journeys/screenshots");

function findChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
  ].filter(Boolean);
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  throw new Error("No Chromium/Chrome executable found. Set CHROME_PATH.");
}

function makeGitRepo(dir, files) {
  fs.mkdirSync(dir, { recursive: true });
  for (const [rel, content] of Object.entries(files)) {
    const full = path.join(dir, rel);
    fs.mkdirSync(path.dirname(full), { recursive: true });
    fs.writeFileSync(full, content, "utf-8");
  }
  execFileSync("git", ["init", "-q"], { cwd: dir });
  execFileSync("git", ["config", "user.email", "demo@example.com"], { cwd: dir });
  execFileSync("git", ["config", "user.name", "Demo User"], { cwd: dir });
  execFileSync("git", ["add", "."], { cwd: dir });
  execFileSync("git", ["commit", "-q", "-m", "initial commit"], { cwd: dir });
}

async function waitForHealth(url, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(`${url}/api/health`);
      if (res.ok) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`Server did not become healthy at ${url} within ${timeoutMs}ms`);
}

async function snapFullPage(page, journeyDir, filename) {
  await page.waitForTimeout(250);
  const dir = path.join(OUT_BASE, journeyDir);
  fs.mkdirSync(dir, { recursive: true });
  // Expand any fixed-height inner viewports only temporarily if needed? Keep fullPage true so header + banners + panels + composer are all captured!
  await page.screenshot({ path: path.join(dir, filename), fullPage: true });
  console.log(`  📸 ${journeyDir}/${filename}`);
}

async function snapFullModal(page, journeyDir, filename) {
  await page.waitForTimeout(250);
  const dir = path.join(OUT_BASE, journeyDir);
  fs.mkdirSync(dir, { recursive: true });
  // Temporarily expand modal scroll container so EVERY input field is captured uncropped
  const modalBox = page.locator("div.fixed.inset-0 > div").first();
  await modalBox.evaluate((el) => {
    el.dataset._origStyle = el.getAttribute("style") || "";
    const scrollers = el.querySelectorAll("[class*='max-h-']");
    scrollers.forEach((s) => {
      s.dataset._origMaxH = s.style.maxHeight;
      s.dataset._origOverflow = s.style.overflow;
      s.style.maxHeight = "none";
      s.style.overflow = "visible";
    });
  });
  // Ensure viewport is tall enough to fit the entire expanded modal cleanly
  const box = await modalBox.boundingBox();
  const origVp = page.viewportSize();
  if (box && origVp && box.height + 80 > origVp.height) {
    await page.setViewportSize({ width: origVp.width, height: Math.ceil(box.height + 100) });
    await page.waitForTimeout(150);
  }
  await modalBox.screenshot({ path: path.join(dir, filename) });
  // Restore viewport and styles
  if (origVp) {
    await page.setViewportSize(origVp);
  }
  await modalBox.evaluate((el) => {
    const scrollers = el.querySelectorAll("[class*='max-h-']");
    scrollers.forEach((s) => {
      s.style.maxHeight = s.dataset._origMaxH || "";
      s.style.overflow = s.dataset._origOverflow || "";
    });
  });
  console.log(`  📸 ${journeyDir}/${filename} (full modal)`);
}

async function main() {
  const tmpBase = fs.mkdtempSync(path.join(os.tmpdir(), "agent-hub-journeys-"));
  const wsRoot = path.join(tmpBase, "projects");
  const dataDir = path.join(tmpBase, "data");
  const cfgDir = path.join(tmpBase, "config");
  fs.mkdirSync(wsRoot, { recursive: true });
  fs.mkdirSync(path.join(cfgDir, "env-profiles"), { recursive: true });
  fs.writeFileSync(
    path.join(cfgDir, "env-profiles", "staging-secrets.env"),
    "API_SECRET_TOKEN=super_secret_demo_token_98765\nSCAN_ENV=staging\n",
    "utf-8"
  );

  // Portable mock coding CLI for deterministic rich multi-turn output
  const mockStateDir = path.join(tmpBase, "mock-state");
  fs.mkdirSync(mockStateDir, { recursive: true });
  const mockAgy = path.join(tmpBase, "mock-agy");
  fs.writeFileSync(
    mockAgy,
    `#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
if "--version" in args:
    print("agy 1.5.18")
    sys.exit(0)

conv_id = None
prompt = ""
i = 0
while i < len(args):
    if args[i] == "--conversation" and i + 1 < len(args):
        conv_id = args[i + 1]
        i += 2
    elif args[i] == "-p" and i + 1 < len(args):
        prompt = args[i + 1]
        i += 2
    else:
        i += 1

state_dir = Path(${JSON.stringify(mockStateDir)})
if conv_id is None:
    conv_id = "conv-7f3a91c2-4b8e"
    (state_dir / f"{conv_id}.json").write_text(json.dumps({"turn1": prompt}), encoding="utf-8")
    print(json.dumps({"event": "init", "conversation_id": conv_id, "init": {"cwd": os.getcwd(), "permission_mode": "always-proceed", "tools": ["view_file", "grep_search", "run_command", "write_to_file"]}}), flush=True)
    print(json.dumps({"event": "step_update", "step_update": {"conversation_id": conv_id, "step_index": 1, "state": "ACTIVE", "step_type": "tool", "tool_name": "view_file", "tool_info": {"name": "view_file", "parameters": {"path": "app.py"}}}}), flush=True)
    print(json.dumps({"event": "step_update", "step_update": {"conversation_id": conv_id, "step_index": 1, "state": "DONE", "step_type": "tool", "tool_name": "view_file", "duration_seconds": 0.08, "tool_info": {"name": "view_file", "parameters": {"path": "app.py"}, "output": "def login(user, query):\\n    return db.execute(f'SELECT * FROM users WHERE name={query}')\\n"}}}), flush=True)
    msg = (
        "I inspected app.py using the sec-audit skill and found 1 high-severity SQL injection finding.\\n\\n"
        "Before modifying files, how would you like to proceed?\\n"
        "1. Patch app.py with parameterized queries AND generate security-report.md\\n"
        "2. Generate security-report.md only (read-only)"
    )
    print(json.dumps({"event": "step_update", "step_update": {"conversation_id": conv_id, "step_index": 2, "state": "DONE", "step_type": "agent_response", "text_delta": msg, "duration_seconds": 1.15, "usage": {"input_tokens": 1840, "output_tokens": 92, "thinking_tokens": 44, "total_tokens": 1932}}}), flush=True)
    print(json.dumps({"event": "result", "result": {"conversation_id": conv_id, "status": "SUCCESS", "response": msg, "duration_seconds": 1.32, "num_turns": 1, "usage": {"input_tokens": 1840, "output_tokens": 92, "thinking_tokens": 44, "total_tokens": 1932}}}), flush=True)
else:
    prev = json.loads((state_dir / f"{conv_id}.json").read_text(encoding="utf-8"))
    Path("app.py").write_text(
        "def login(user, query):\\n    return db.execute('SELECT * FROM users WHERE name = ?', (query,))\\n",
        encoding="utf-8",
    )
    art_dir = os.environ.get("AGENT_HUB_ARTIFACT_DIR")
    if art_dir:
        (Path(art_dir) / "security-report.md").write_text(
            "# Security Audit Report\\n\\n"
            "- **Finding:** SQL injection in app.py:login()\\n"
            "- **Remediation:** Replaced f-string interpolation with parameterized query\\n"
            f"- **User Instruction (Turn 2):** {prompt}\\n"
            "- **Status:** Patched in isolated worktree & ready for review\\n",
            encoding="utf-8",
        )
    print(json.dumps({"event": "init", "conversation_id": conv_id, "init": {"cwd": os.getcwd(), "permission_mode": "always-proceed", "tools": ["write_to_file"]}}), flush=True)
    print(json.dumps({"event": "step_update", "step_update": {"conversation_id": conv_id, "step_index": 3, "state": "ACTIVE", "step_type": "tool", "tool_name": "write_to_file", "tool_info": {"name": "write_to_file", "parameters": {"path": "app.py"}}}}), flush=True)
    print(json.dumps({"event": "step_update", "step_update": {"conversation_id": conv_id, "step_index": 3, "state": "DONE", "step_type": "tool", "tool_name": "write_to_file", "duration_seconds": 0.06, "tool_info": {"name": "write_to_file", "parameters": {"path": "app.py"}, "output": "Updated app.py with parameterized query."}}}), flush=True)
    has_skill = "sec-audit" in prev.get("turn1", "")
    msg = (
        f"Applied Option 1 based on your reply ('{prompt}') while retaining Turn 1 sec-audit context ({has_skill}):\\n"
        "- Patched app.py inside the isolated Git worktree\\n"
        "- Saved security-report.md to the run Artifacts directory\\n\\n"
        "Inspect Git Diff to apply the patch or Artifacts to download the report."
    )
    print(json.dumps({"event": "step_update", "step_update": {"conversation_id": conv_id, "step_index": 4, "state": "DONE", "step_type": "agent_response", "text_delta": msg, "duration_seconds": 0.94, "usage": {"input_tokens": 2310, "output_tokens": 86, "thinking_tokens": 30, "total_tokens": 2396}}}), flush=True)
    print(json.dumps({"event": "result", "result": {"conversation_id": conv_id, "status": "SUCCESS", "response": msg, "duration_seconds": 1.08, "num_turns": 2, "usage": {"input_tokens": 2310, "output_tokens": 86, "thinking_tokens": 30, "total_tokens": 2396}}}), flush=True)
`,
    "utf-8"
  );
  fs.chmodSync(mockAgy, 0o755);
  fs.writeFileSync(
    path.join(cfgDir, "runners.yaml"),
    `coding_clis:
  - id: agy
    name: Antigravity CLI (agy)
    binary: "${mockAgy}"
    stream_args: ["--output-format", "stream-json", "-p", "{{prompt}}"]
    pty_args: ["-i", "{{prompt}}"]
    auto_approve_args: ["--dangerously-skip-permissions"]
    resume_args: ["--conversation", "{{session_id}}"]
    add_dir_flag: "--add-dir"
    model_flag: "--model"
    stream_format: "stream-json"
`,
    "utf-8"
  );

  // Repos
  makeGitRepo(path.join(wsRoot, "security-skills"), {
    "README.md": "# Security Skills Pack\n\nReusable SKILL.md and subagent library.\n",
    "skills/sec-audit/SKILL.md":
      "---\nname: sec-audit\ndescription: Audits Python and Node repositories for injection, auth, and secret vulnerabilities.\n---\n\n# Security Audit Skill\n\nInspect source files, report findings, and confirm before applying patches.\n",
    ".claude/agents/code-reviewer.md":
      "---\nname: code-reviewer\ndescription: Reviews pull requests for correctness and security.\ntools: Read, Grep, Glob\n---\n\n# Code Reviewer\n\nInspect diffs thoroughly.\n",
  });

  makeGitRepo(path.join(wsRoot, "billing-api"), {
    "README.md": "# Billing API\n\nPython service handling customer invoices and login.\n",
    "pyproject.toml": '[project]\nname = "billing-api"\nversion = "1.0.0"\n',
    "AGENTS.md": "# Billing API Rules\n\nAlways use parameterized SQL queries and run pytest.\n",
    "app.py": "def login(user, query):\n    return db.execute(f'SELECT * FROM users WHERE name={query}')\n",
  });

  makeGitRepo(path.join(wsRoot, "scanner-engine"), {
    "README.md": "# Scanner CLI Engine\n\nStandalone security & quality CLI engine.\n",
    "pyproject.toml": '[project]\nname = "scanner-engine"\nversion = "0.2.0"\n',
    "run_scan.py": `
import os, sys
from pathlib import Path

target = Path(sys.argv[1])
out_dir = Path(sys.argv[2])
depth = sys.argv[3]
print(f"Scanning {target.name} (depth={depth}, env={os.environ.get('SCAN_ENV', 'default')})...")
print("Loaded credential check:", os.environ.get("API_SECRET_TOKEN", "none"))
(out_dir / "scan-report.md").write_text(
    f"# CLI Engine Scan Report\\n\\n- Target: {target.name}\\n- Depth: {depth}\\n- Result: PASS (1 note added)\\n",
    encoding="utf-8",
)
(out_dir / "findings.sarif.json").write_text('{"version": "2.1.0", "runs": []}\\n', encoding="utf-8")
(target / "SECURITY_SCAN.md").write_text(f"Scanned cleanly in {depth} mode.\\n", encoding="utf-8")
print("Scan completed successfully.")
`,
    "run_fail.py": `
import sys
print("Initializing strict policy check...")
print("Loading policy schema from target repo...")
print("FatalError: missing required policy key 'allowed_origins' in config.yaml", file=sys.stderr)
print("ValueError: policy validation aborted with 1 schema violation", file=sys.stderr)
sys.exit(2)
`,
    "run_pty.py": `
import sys
sys.stdout.write("Interactive Release Approval Gate\\r\\n")
sys.stdout.write("Target: billing-api (worktree ready)\\r\\n")
sys.stdout.write("Approve release promotion? [yes/no]: ")
sys.stdout.flush()
answer = input()
print(f"DECISION={answer.strip().upper()} -> Release gate recorded.")
`,
    "agent-hub.yaml": `
schema_version: 1
engines:
  - id: policy-scanner
    name: Policy Scanner Engine
    description: Runs automated policy checks, writes SARIF + Markdown artifacts, and updates target files in a worktree.
    cwd: "{{engine_repo}}"
    command:
      - "python3"
      - "run_scan.py"
      - "{{inputs.target_repo}}"
      - "{{run.artifact_dir}}"
      - "{{inputs.depth}}"
    execution:
      mode: stream
      default_isolation: worktree
      mutates_target: true
    inputs:
      target_repo:
        type: repo
        label: Target Repository
        required: true
      depth:
        type: enum
        label: Scan Depth
        values: [quick, standard, deep]
        default: deep

  - id: strict-policy-check
    name: Strict Policy Validator
    description: Validates policy schema and exits non-zero on violations.
    cwd: "{{engine_repo}}"
    command:
      - "python3"
      - "run_fail.py"
    execution:
      mode: stream
      default_isolation: direct
      mutates_target: false

  - id: release-hitl-gate
    name: Release Approval HITL Gate
    description: Interactive terminal approval workflow rendered via xterm.js.
    cwd: "{{engine_repo}}"
    command:
      - "python3"
      - "run_pty.py"
    execution:
      mode: pty
      default_isolation: direct
      mutates_target: false
`,
  });

  const serverProc = spawn(
    venvCli,
    ["serve", "--root", wsRoot, "--port", String(PORT), "--no-global", "--no-watch"],
    {
      env: {
        ...process.env,
        AGENT_HUB_DATA_DIR: dataDir,
        AGENT_HUB_CONFIG_DIR: cfgDir,
      },
      stdio: ["ignore", "pipe", "pipe"],
    }
  );

  let browser;
  try {
    await waitForHealth(BASE_URL);
    console.log("✓ Server ready at", BASE_URL);

    browser = await chromium.launch({
      executablePath: findChrome(),
      headless: true,
      args: ["--no-sandbox", "--disable-gpu"],
    });
    const context = await browser.newContext({ viewport: { width: 1440, height: 1050 } });
    const page = await context.newPage();

    await page.goto(BASE_URL, { waitUntil: "networkidle" });

    // =========================================================================
    // JOURNEY 1: Cross-Repo Skill + Multi-Turn User Input & Context Continuity
    // =========================================================================
    console.log("\n--- Journey 1: Cross-Repo Multi-Turn Skill ---");
    await page.getByRole("button", { name: /Run Anything/i }).click();
    await page.getByText("Run Agent / Skill / Engine").waitFor();

    const assetSel1 = page.locator("select", {
      has: page.locator("option", { hasText: "Freeform Coding Agent Task" }),
    });
    const skillVal = await assetSel1
      .locator("option", { hasText: "[skill] sec-audit" })
      .first()
      .getAttribute("value");
    await assetSel1.selectOption(skillVal);

    const repoSel1 = page.locator('label:text-is("Target Repository") + select').first();
    const billingVal = await repoSel1
      .locator("option", { hasText: "billing-api" })
      .first()
      .getAttribute("value");
    await repoSel1.selectOption(billingVal);

    await page
      .getByPlaceholder("Describe what the agent should do in the target repository...")
      .fill("Audit app.py for SQL injection and ask me how to proceed before editing.");
    await page
      .locator("label", { hasText: "Auto-approve tool permissions" })
      .locator('input[type="checkbox"]')
      .check();

    await snapFullModal(page, "01-cross-repo-multi-turn-skill", "01-input-run-modal.png");

    await page.getByRole("button", { name: "Launch Run" }).click();
    await page.locator("span.rounded-full", { hasText: /^awaiting input$/ }).waitFor({ timeout: 15000 });
    await page.getByText(/high-severity SQL injection finding/).first().waitFor();

    // Expand the view_file tool call so the reader sees the tool parameters & output, and type user reply
    await page.locator("button", { hasText: /view_file.*DONE/ }).first().click();
    await page
      .getByPlaceholder(/Answer the agent's question/i)
      .fill("Proceed with Option 1: patch app.py with parameterized queries and save security-report.md.");
    await snapFullPage(
      page,
      "01-cross-repo-multi-turn-skill",
      "02-output-turn1-awaiting-input-and-reply.png"
    );

    // Send Turn 2 reply
    await page.getByRole("button", { name: /Send Input/i }).click();
    await page.getByText(/Applied Option 1 based on your reply/).first().waitFor({ timeout: 15000 });
    await page.getByText("Turn 2").first().waitFor();
    await page.getByRole("button", { name: /Git Diff \(1\)/i }).waitFor();
    await page.getByRole("button", { name: /Artifacts \(1\)/i }).waitFor();
    await snapFullPage(page, "01-cross-repo-multi-turn-skill", "03-output-turn2-context-preserved.png");

    // Raw Log view
    await page.getByRole("button", { name: /Raw Log/i }).click();
    await snapFullPage(page, "01-cross-repo-multi-turn-skill", "04-output-raw-log.png");

    // Artifacts view
    await page.getByRole("button", { name: /Artifacts \(1\)/i }).click();
    await page.getByRole("button", { name: /security-report\.md/i }).click();
    await page.getByText(/Replaced f-string interpolation/).waitFor();
    await snapFullPage(page, "01-cross-repo-multi-turn-skill", "05-output-artifacts.png");

    // Git Diff view
    await page.getByRole("button", { name: /Git Diff \(1\)/i }).click();
    await page.getByText(/\+    return db\.execute/).waitFor();
    await snapFullPage(page, "01-cross-repo-multi-turn-skill", "06-output-git-diff.png");

    // Mark Complete
    await page.getByRole("button", { name: "Mark Complete" }).click();
    await page.locator("span.rounded-full", { hasText: /^succeeded$/ }).waitFor({ timeout: 10000 });

    // =========================================================================
    // JOURNEY 2: CLI Engine Inputs, Secret Redaction, Templates & Cron Schedules
    // =========================================================================
    console.log("\n--- Journey 2: CLI Engine, Templates & Cron Schedules ---");
    await page.getByRole("button", { name: /Run Anything/i }).click();
    const assetSel2 = page.locator("select", {
      has: page.locator("option", { hasText: "Freeform Coding Agent Task" }),
    });
    const scanEngVal = await assetSel2
      .locator("option", { hasText: "Policy Scanner Engine" })
      .first()
      .getAttribute("value");
    await assetSel2.selectOption(scanEngVal);

    const repoSel2 = page.locator('label:text-is("Target Repository") + select').first();
    await repoSel2.selectOption(billingVal);

    const envSel2 = page.locator("select", {
      has: page.locator("option", { hasText: "staging-secrets" }),
    });
    await envSel2.selectOption("staging-secrets");

    await snapFullModal(page, "02-cli-engine-templates-schedules", "01-input-cli-engine-run.png");

    await page.getByRole("button", { name: "Launch Run" }).click();
    await page.locator("span.rounded-full", { hasText: /^succeeded$/ }).waitFor({ timeout: 15000 });
    await page.getByText(/\[REDACTED\]/).first().waitFor();
    await snapFullPage(page, "02-cli-engine-templates-schedules", "02-output-redacted-log.png");

    await page.getByRole("button", { name: /Artifacts \(2\)/i }).click();
    await page.getByRole("button", { name: /scan-report\.md/i }).click();
    await page.getByText(/Result: PASS/).waitFor();
    await snapFullPage(page, "02-cli-engine-templates-schedules", "03-output-artifacts.png");

    await page.getByRole("button", { name: /Git Diff \(1\)/i }).click();
    await page.getByText(/\+Scanned cleanly in deep mode\./).waitFor();
    await snapFullPage(page, "02-cli-engine-templates-schedules", "04-output-worktree-diff.png");

    // Template creation input screen
    await page.locator("aside").getByRole("button", { name: /Templates/i }).click();
    await page.getByRole("button", { name: /New Template/i }).click();
    await page.getByText("Create Run Template").waitFor();
    await page.getByPlaceholder("VulnBox Deep Scan (simplify)").fill("Nightly Billing Policy Scan");
    const tplAssetSel = page.locator("select").nth(0);
    await tplAssetSel.selectOption(scanEngVal);
    const tplRepoSel = page.locator("select").nth(1);
    await tplRepoSel.selectOption(billingVal);
    await snapFullModal(page, "02-cli-engine-templates-schedules", "05-input-template-modal.png");
    await page.getByRole("button", { name: "Save Template" }).click();
    await page.getByText("Nightly Billing Policy Scan").waitFor();

    // Schedule creation input screen
    await page.getByRole("button", { name: /Schedule\.\.\./i }).first().click();
    await page.getByText("Create Scheduled Action").waitFor();
    await page.getByRole("button", { name: /Daily 09:00/i }).click();
    await page.getByText(/Next runs:/i).waitFor();
    await snapFullModal(page, "02-cli-engine-templates-schedules", "06-input-schedule-modal.png");
    await page.getByRole("button", { name: "Create Schedule" }).click();
    await page.getByText("Nightly Billing Policy Scan (Scheduled)").waitFor();
    await snapFullPage(page, "02-cli-engine-templates-schedules", "07-output-schedules.png");

    // =========================================================================
    // JOURNEY 3: Failed Run Diagnostics, Stderr Highlighting & Error Filtering
    // =========================================================================
    console.log("\n--- Journey 3: Failed Run Diagnostics ---");
    await page.getByRole("button", { name: /Run Anything/i }).click();
    const assetSel3 = page.locator("select", {
      has: page.locator("option", { hasText: "Freeform Coding Agent Task" }),
    });
    const failEngVal = await assetSel3
      .locator("option", { hasText: "Strict Policy Validator" })
      .first()
      .getAttribute("value");
    await assetSel3.selectOption(failEngVal);
    await snapFullModal(page, "03-failed-run-error-diagnostics", "01-input-failing-engine.png");

    await page.getByRole("button", { name: "Launch Run" }).click();
    await page.locator("span.rounded-full", { hasText: /^failed$/ }).waitFor({ timeout: 15000 });
    await page.getByText(/Run Failed \(exit code 2\)/).waitFor();
    await snapFullPage(page, "03-failed-run-error-diagnostics", "02-output-failed-full-log.png");

    await page.getByRole("button", { name: /Filter Errors/i }).click();
    await page.getByRole("button", { name: /Show Full Output/i }).waitFor();
    await snapFullPage(page, "03-failed-run-error-diagnostics", "03-output-errors-only.png");

    await page.getByRole("button", { name: /Command & Inputs/i }).first().click();
    await page.getByText("Resolved argv (latest turn)").waitFor();
    await snapFullPage(page, "03-failed-run-error-diagnostics", "04-output-command-inputs.png");

    // =========================================================================
    // JOURNEY 4: Cross-Repo Skill Sharing, Relationship Map & Interactive PTY
    // =========================================================================
    console.log("\n--- Journey 4: Cross-Repo Sharing & Interactive PTY ---");
    await page.locator("aside").getByRole("button", { name: /^Skills/i }).click();
    await page.getByRole("button", { name: /sec-audit/i }).first().click();
    await page.getByRole("button", { name: /Attach to Repos/i }).click();
    await page.getByText(/Attach “sec-audit” to Repos/i).waitFor();
    await page.getByRole("button", { name: /Copy \/ Pin/i }).click();
    await page.locator("label", { hasText: "billing-api" }).locator('input[type="checkbox"]').check();
    await snapFullModal(page, "04-cross-repo-sharing-and-pty", "01-input-attach-modal.png");

    await page.getByRole("button", { name: "Attach Asset" }).click();
    await page.getByText(/Attached Installations \(1\)/i).waitFor();
    await page.locator("aside").getByRole("button", { name: /Relationship Map/i }).click();
    await page.locator("button[data-node-id^='asset:']", { hasText: "sec-audit" }).first().click();
    await page.getByText(/Connections \(\d+\)/i).waitFor();
    await snapFullPage(page, "04-cross-repo-sharing-and-pty", "02-output-relationship-map.png");

    // Interactive PTY input + live keyboard response + Raw Log toggle
    await page.getByRole("button", { name: /Run Anything/i }).click();
    const assetSel4 = page.locator("select", {
      has: page.locator("option", { hasText: "Freeform Coding Agent Task" }),
    });
    const ptyEngVal = await assetSel4
      .locator("option", { hasText: "Release Approval HITL Gate" })
      .first()
      .getAttribute("value");
    await assetSel4.selectOption(ptyEngVal);
    await snapFullModal(page, "04-cross-repo-sharing-and-pty", "03-input-pty-run.png");

    await page.getByRole("button", { name: "Launch Run" }).click();
    await page.locator(".xterm-rows").getByText("Approve release promotion?").waitFor({ timeout: 10000 });
    await page.locator(".xterm-helper-textarea").focus();
    await page.keyboard.type("yes");
    await page.keyboard.press("Enter");
    await page.locator("span.rounded-full", { hasText: /^succeeded$/ }).waitFor({ timeout: 10000 });
    await snapFullPage(page, "04-cross-repo-sharing-and-pty", "04-output-pty-terminal.png");

    await page.getByRole("button", { name: /Raw Log/i }).click();
    await page.getByText(/DECISION=YES/).first().waitFor();
    await snapFullPage(page, "04-cross-repo-sharing-and-pty", "05-output-pty-raw-log.png");

    assert.ok(true);
    console.log("\n✓ ALL 4 JOURNEY CAPTURE SUITES COMPLETED SUCCESSFULLY!");
  } catch (err) {
    console.error("CAPTURE FAILED:", err);
    process.exitCode = 1;
  } finally {
    if (browser) await browser.close();
    serverProc.kill("SIGKILL");
    fs.rmSync(tmpBase, { recursive: true, force: true });
  }
}

main().finally(() => process.exit(process.exitCode ?? 0));
