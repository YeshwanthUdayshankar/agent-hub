# Journey 06: Side-by-Side Multi-Agent A/B Arena

This walkthrough shows how **Security Lab → A/B Arena** benchmarks two AI agents (`api:ollama` vs. `cli:claude`) head-to-head against the exact same repository (`payment-service`) and prompt inside parallel isolated Git worktrees under `Safe Sandbox` (`bwrap`).

---

## Step 1 — Configure Parallel A/B Arena Candidates

Select the target repository, **Candidate A** (`api:ollama`), **Candidate B** (`cli:claude`), security profile (**Safe Sandbox**), and isolation backend (**Auto / bwrap / Docker / Tier-4 MicroVM**), enter an identical task prompt, and click **Launch Parallel A/B Arena**.

![A/B Arena Match Builder Input](screenshots/06-multi-agent-ab-arena/01-input-arena-builder.png)

---

## Step 2 — Key Difference Delta Matrix & Side-by-Side Syntax-Colored Worktree Diffs

Once both sandboxed runs complete, Agent Hub computes a **Key Difference Comparison Matrix** across four dimensions (**Code Deliverable**, **Latency**, **Tokens & Cost**, and **OS Footprint & Risk**) and renders side-by-side unified Git diffs with 1-click **Pick Winner** and **Pick & Apply Diff**.

![A/B Arena Key Difference Matrix and Side-by-Side Diffs](screenshots/06-multi-agent-ab-arena/02-output-delta-matrix-and-side-by-side-diffs.png)

**Captured Comparison Output (`Quick Security Notes A/B`):**

| Dimension | `api:ollama` | `cli:claude` | Key Difference |
|---|---|---|---|
| **Code Deliverable** | No file edits (`0 files`) | `1 file(s) (+7/-0)` (`SECURITY_NOTES.md`) | Only `cli:claude` produced repo edits |
| **Latency** | `0.19s` | `0.17s` | Similar latency |
| **Tokens & Cost** | `2,085 tok · $0.0000` | `4,430 tok · $0.0184` | `api:ollama` saved `$0.0184` (Free local) |
| **OS Footprint & Risk** | `1 alert · 0 writes · 1 net` | `0 alerts · 1 write · 0 net` | Comparable OS footprint (`Canary Clean`) |
| **Composite Score** | `88/100` | **`96/100 (Top Score)`** | `cli:claude` recommended |

---

## Step 3 — Side-by-Side Response Comparison (`Compare Output`)

Clicking **Compare Output** switches the split pane from unified Git diffs to the agents' final text responses side-by-side—making it immediately obvious when one model only replies in prose while another modifies repository files.

![A/B Arena Side-by-Side Output Comparison](screenshots/06-multi-agent-ab-arena/03-output-side-by-side-responses.png)
