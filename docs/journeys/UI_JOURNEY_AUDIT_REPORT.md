# UI Journeys Audit Report — Errors, Performance & UX Improvements

**Date:** 2026-12-04  
**Scope:** End-to-end automated Playwright audit across all **15 routes**, **8 nested subtabs** (Security Lab & Event Router), **13 visual journeys**, and **2 viewports** (`1440×920` and `1280×800`) against the live `http://127.0.0.1:8765` Agent Hub control plane.

---

## Baseline Health Summary

| Check | Result Before Fixes |
|---|---|
| Console Errors / Warnings | `0` errors, `0` warnings |
| Uncaught Page Errors | `0` |
| HTTP 4xx / 5xx Responses | `0` |
| Horizontal Overflow (`1440×920` & `1280×800`) | `0` routes overflowing |
| Functional / Performance / UX Findings Identified | **7 concrete issues** (documented & fixed below) |

---

## Documented Findings & Resolutions

| # | Severity | Area | Finding Observed | Fix Implemented |
|---|---|---|---|---|
| **1** | **High (Perf)** | `GET /api/attention/inbox` & `/api/health` | `build_attention_inbox()` invoked `get_worktree_diff()` (synchronous `git` subprocess) directly on the FastAPI asyncio event loop for every run, stalling `/api/attention/inbox` to **1,586 ms** and blocking 13 concurrent initial-load API calls to **~1,180 ms**. | Offloaded `get_worktree_diff()` to `asyncio.to_thread` (running concurrently for up to the 12 most recent active worktrees) and offloaded sync CLI/service probes in `/api/health` to `asyncio.to_thread`. |
| **2** | **High (UX Gap)** | MCP Rug-Pull Guard (`#/router`) | Empty state instructed users to *"Add one under Runners & Config"*, but no UI form existed to register an external MCP server without using `curl`/API. | Added a full inline **+ Register MCP Server** form (`stdio` argv or `http` URL) directly inside the **MCP Rug-Pull Guard** tab that immediately discovers and SHA-256 pins tools. |
| **3** | **Medium (UX)** | Attention Inbox (`#/inbox`) | (a) Truncated `awaiting_input_prompt` started mid-word (`ub/runs/run_4fdbd154a2/artifacts)...`). (b) Historical Canary `SIGKILL` and Mandate Violation incidents could not be acknowledged/dismissed after review, making Inbox Zero unreachable. | (a) Normalized prompt excerpts in `attention.py` to strip partial leading path/word fragments cleanly. (b) Added persistent `POST /api/attention/acknowledge` (`attention_ack.json`) and a 1-click **Acknowledge** button on security incidents. |
| **4** | **Medium (UX)** | Pass-Through PR Subscriptions (`#/router`) | (a) Backend stored `recent_deliveries` on each subscription, but the UI never displayed the delivery timeline. (b) The 5-column bind form clipped long Goal titles on narrow screens and lacked field labels. (c) Pass-Through delivery skipped `"succeeded"` goals. | (a) Added an inline delivery timeline showing timestamp, author, event kind, and delivery mode. (b) Rebuilt the bind form with clear labels in a clean responsive 2-row grid. (c) Included `"succeeded"` in Goal Pass-Through continuation statuses. |
| **5** | **Medium (UI Bug)** | Skill A/B Ablation (`#/security`) | In **Skill A/B Ablation** mode with `api:ollama` selected, an orange tip still warned about `cli:agy` OAuth keyring isolation because hidden state `candB` defaulted to `cli:agy`. | Scoped the `cli:agy` keyring tip to only check `candB` when `arenaMode === "agents"`. |
| **6** | **Low (UX)** | Live Sandbox Self-Test (`#/security`) | Running the Live Sandbox Self-Test showed **two** stacked green success banners simultaneously (the rich 3-card verification panel plus a redundant green notice toast). | Removed the redundant notice toast when the rich 3-card `Live Sandbox Self-Test` panel renders. |
| **7** | **Low (UX)** | Event Router (`#/router`) & Sidebar | (a) Simulate / Ingest Event required manual typing with no 1-click sample presets. (b) Recent Event Dispositions sat below the fold. (c) The sidebar **Event Router** nav item had no live badge for pending Mandate Tickets / open MCP alerts. | (a) Added 3 1-click preset buttons (*Noise `[skip ci]`*, *Actionable Commit*, *Critical SARIF*) inside Simulate Event. (b) Added a live WebSocket-updated count badge on the **Event Router** sidebar item. |

---

## Post-Fix Verification Results

| Metric | Before Fixes | After Fixes |
|---|---|---|
| `GET /api/attention/inbox` & concurrent load stalls | 14 endpoints >1s (`/api/attention/inbox`: **1,586 ms**) | **0 event-loop stalls** (all non-probe endpoints sub-second; 0 slow APIs on warm load) |
| Broken / mid-word Attention Inbox summaries | `1` (`ub/runs/run_4fdbd154a2/artifacts)...`) | **`0`** |
| Register MCP Server doable 100% in UI | No (`hasMcpUi: false`) | **Yes** (`+ Register MCP Server` inline in `#/router`) |
| Historical security alerts dismissible to Inbox Zero | No | **Yes** (`POST /api/attention/acknowledge` + UI button) |
| Automated Backend (`pytest`) | 60/60 | **60/60 passed** |
| Automated Playwright E2E (`test:ui`) | 18/18 | **18/18 passed** |
| Live Visual Journeys 11–13 (`capture-super-agent-journeys.mjs`) | Passed | **Passed (0 console/page/HTTP errors, 0 overflows at 1440×920 & 1280×800)** |

---

## Follow-Up Audit: Phase 5 Learning Lab & 23-Flow Multi-Viewport Sweep (2026-12-05)

**Scope:** Added `#/learning` (`LearningLabView.tsx`), `#/inbox` `learning_proposal` controls, full Flow 23 interactive coverage, and an automated viewport sweep across all **13 top-level sidebar routes** at **`1440×900`** and **`1280×800`**.

| Item | Finding Observed | Fix Implemented & Verified |
|---|---|---|
| **Hash Synchronization (`App.tsx`)** | Clicking sidebar navigation buttons updated React state (`section`) without syncing `window.location.hash`, breaking reload bookmarking for direct views such as `#/learning`. | Synced `window.history.replaceState(null, "", \`#/${item.id}\`)` on sidebar navigation and added `"learning-lab"` / `"playbooks"` aliases. |
| **Learning Lab End-to-End Parity (`LearningLabView.tsx`)** | Users could inspect Eval Suites, Episodes, Leases, Coverage, and Gauntlet probes, but lacked inline UI forms for drafting new Skill Proposals, creating Eval Suites, and recording Security Incidents without REST/MCP calls. | Added **Recent Learning Episodes** table, **+ Draft Skill Proposal** form, **+ New Eval Suite** + expandable Run History, **+ Record Security Incident** form, **Active Work Leases & Coverage** cards, `<code>policy.yaml</code>` typography fix, and underperforming-route warnings. |
| **Playwright 23-Flow E2E & Overflow Sweep (`web/e2e/ui.e2e.mjs`)** | — | **23/23 UI flows passed** (duration 17s, `0` uncaught page errors, `0` console errors, `0` HTTP `>= 400` responses, `0` horizontal overflows across all 13 routes at `1440×900` and `1280×800`). |
