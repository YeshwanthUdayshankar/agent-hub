/**
 * Super-Agent Level 1, Level 2 & Level 3 End-to-End UI Journey Verification & Screenshot Capture.
 *
 * Runs against a live Agent Hub instance (default http://127.0.0.1:8765), exercises:
 *   - Journey 11: Unified Human Attention Inbox + Kernel-Enforced Immutable Mandates
 *   - Journey 12: 1-Click Live Sandbox Self-Test + Honey-Repo Red-Team Gauntlet + Skill A/B Ablation
 *   - Journey 13: Always-On Event Router + Pass-Through PR Thread Subscriptions + Runtime MCP Rug-Pull Guard
 *
 * Captures clean screenshots under docs/journeys/screenshots/ and asserts 0 console/page/HTTP errors.
 */

import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(__dirname, "..", "..");
const shotsDir = resolve(repoRoot, "docs", "journeys", "screenshots");
mkdirSync(shotsDir, { recursive: true });

const require = createRequire(resolve(repoRoot, "web", "package.json"));
const { chromium } = require("playwright-core");

const BASE = process.env.AGENT_HUB_URL || "http://127.0.0.1:8765";

const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH || "/usr/bin/google-chrome",
  headless: true,
  args: ["--no-sandbox", "--disable-gpu"],
});

const page = await browser.newPage({ viewport: { width: 1440, height: 920 } });
const consoleErrors = [];
const pageErrors = [];
const failedRequests = [];

page.on("console", (msg) => {
  if (msg.type() === "error") consoleErrors.push(msg.text());
});
page.on("pageerror", (err) => pageErrors.push(String(err)));
page.on("response", (res) => {
  if (res.status() >= 400 && !res.url().includes("favicon")) {
    failedRequests.push(`${res.status()} ${res.url()}`);
  }
});

// Ensure backend is healthy
for (let i = 0; i < 20; i++) {
  try {
    const r = await fetch(`${BASE}/api/health`);
    if (r.ok) break;
  } catch {
    // wait
  }
  await new Promise((r) => setTimeout(r, 400));
}

const sessionRes = await fetch(`${BASE}/api/session`);
const { csrf_token } = await sessionRes.json();
const authHeaders = { "Content-Type": "application/json", "X-Agent-Hub-Token": csrf_token };

// --- JOURNEY 11: Attention Inbox & Immutable Mandates ---
console.log("Journey 11: Unified Human Attention Inbox & Immutable Mandates...");
await page.goto(`${BASE}/#/inbox`, { waitUntil: "networkidle" });
await page.waitForSelector("text=Human Attention Inbox", { timeout: 10000 });
await page.waitForTimeout(400);
await page.screenshot({ path: resolve(shotsDir, "11a-attention-inbox.png") });
console.log("  ✓ Captured 11a-attention-inbox.png");

await page.getByRole("button", { name: /Run Anything/i }).click();
await page.waitForSelector("text=Sandbox Policy", { timeout: 10000 });
await page.getByText(/Sandbox Policy & Network Allowlist Details/i).click();
await page.waitForSelector("text=Immutable Execution Mandate", { timeout: 10000 });
await page.waitForTimeout(300);
await page.screenshot({ path: resolve(shotsDir, "11b-immutable-mandate-controls.png") });
console.log("  ✓ Captured 11b-immutable-mandate-controls.png");
await page.getByRole("button", { name: /^Cancel$/i }).click();

// --- JOURNEY 12: Live Sandbox Self-Test, Red-Team Gauntlet & Skill A/B Ablation ---
console.log("Journey 12: Live Sandbox Self-Test & Skill A/B Ablation...");
await page.goto(`${BASE}/#/security`, { waitUntil: "networkidle" });
await page.waitForSelector("text=Sandbox Self-Test", { timeout: 10000 });
await page.getByRole("button", { name: /Run Sandbox Self-Test/i }).click();
await page.waitForSelector("text=ALL CONTROLS VERIFIED", { timeout: 30000 });
await page.waitForTimeout(350);
await page.screenshot({ path: resolve(shotsDir, "12a-sandbox-selftest-and-gauntlet.png") });
console.log("  ✓ Captured 12a-sandbox-selftest-and-gauntlet.png");

await page.getByRole("button", { name: /A\/B Arena/i }).first().click();
await page.waitForSelector("text=Skill A/B Ablation", { timeout: 10000 });
await page.getByRole("button", { name: /Skill A\/B Ablation/i }).click();
await page.waitForTimeout(350);
await page.screenshot({ path: resolve(shotsDir, "12b-skill-ab-ablation.png") });
console.log("  ✓ Captured 12b-skill-ab-ablation.png");

// --- JOURNEY 13: Event Router, Pass-Through PR Thread Subscriptions & MCP Rug-Pull Guard ---
console.log("Journey 13: Event Router, Pass-Through PR Subscriptions & MCP Rug-Pull Guard...");
await page.goto(`${BASE}/#/router`, { waitUntil: "networkidle" });
await page.waitForSelector("text=Super-Agent Event Router", { timeout: 10000 });
await page.getByRole("button", { name: /Scan Watchers Now/i }).click();
await page.waitForTimeout(400);

// Demonstrate 1) silent noise filtering and 2) actionable Mandate Ticket issuance via UI
await page.getByRole("button", { name: /Simulate \/ Ingest Event/i }).click();
await page.waitForSelector("text=Simulate / Ingest Inbound Event", { timeout: 5000 });

const titleInput = page.locator('input[placeholder*="Event title"]');
await titleInput.fill("docs: polish changelog [skip ci]");
await page.getByRole("button", { name: /^Ingest Event$/i }).click();
await page.waitForSelector("text=filtered_noise", { timeout: 10000 });

await titleInput.fill("feat: harden JWT signature verification middleware");
await page.locator('textarea[placeholder*="Event body"]').fill("Updated HMAC verification path in auth middleware.");
await page.getByRole("button", { name: /^Ingest Event$/i }).click();
await page.waitForSelector("text=ticket_issued", { timeout: 10000 });
await page.waitForTimeout(350);
await page.screenshot({ path: resolve(shotsDir, "13a-event-router-mandate-tickets.png") });
console.log("  ✓ Captured 13a-event-router-mandate-tickets.png");

// Pass-Through PR Thread Subscriptions tab
await page.getByRole("button", { name: /PR Thread Subscriptions/i }).click();
await page.waitForSelector("text=Bind Pass-Through PR", { timeout: 10000 });
await page.locator('input[placeholder*="PR URL or thread ref"]').fill("https://github.com/example/agent-hub/pull/42");
await page.locator('input[placeholder*="Worktree branch"]').fill("agent-hub/run_demo_pr42");
await page.locator("select").filter({ hasText: "Owner: Goal Campaign" }).selectOption("run");
await page.getByRole("button", { name: /Bind Thread Subscription/i }).click();
await page.waitForSelector("text=Pass-Through Thread Subscription registered", { timeout: 10000 });
await page.getByRole("button", { name: /Deliver Test Review Comment/i }).first().click();
await page.waitForSelector("text=1 message(s) routed directly", { timeout: 10000 });
await page.waitForTimeout(350);
await page.screenshot({ path: resolve(shotsDir, "13b-pass-through-pr-subscriptions.png") });
console.log("  ✓ Captured 13b-pass-through-pr-subscriptions.png");

// Runtime MCP Rug-Pull Guard tab
await page.getByRole("button", { name: /MCP Rug-Pull Guard/i }).click();
await page.waitForSelector("text=Run Live Rug-Pull Self-Test", { timeout: 10000 });
await page.getByRole("button", { name: /Run Live Rug-Pull Self-Test/i }).click();
await page.waitForSelector("text=Live MCP Rug-Pull Self-Test: PASSED", { timeout: 15000 });
await page.waitForTimeout(350);
await page.screenshot({ path: resolve(shotsDir, "13c-mcp-rug-pull-guard.png") });
console.log("  ✓ Captured 13c-mcp-rug-pull-guard.png");

// Tidy up synthetic demo subscription & ticket created during the visual journey
const rState = await (await fetch(`${BASE}/api/router`)).json();
for (const sub of rState.subscriptions || []) {
  if (sub.thread_ref === "https://github.com/example/agent-hub/pull/42") {
    await fetch(`${BASE}/api/router/subscriptions/${sub.id}`, { method: "DELETE", headers: authHeaders });
  }
}
for (const t of rState.tickets || []) {
  if (t.title.includes("harden JWT signature verification middleware") && t.status === "pending_approval") {
    await fetch(`${BASE}/api/router/tickets/${t.id}/dismiss`, { method: "POST", headers: authHeaders });
  }
}

await browser.close();

if (consoleErrors.length || pageErrors.length || failedRequests.length) {
  console.error("ERRORS DETECTED:", { consoleErrors, pageErrors, failedRequests });
  process.exit(1);
}

console.log("\nALL SUPER-AGENT LEVEL 1, 2 & 3 UI JOURNEYS PASSED WITH 0 ERRORS!");
