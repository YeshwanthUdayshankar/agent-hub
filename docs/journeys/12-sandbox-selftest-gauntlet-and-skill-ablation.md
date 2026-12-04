# Journey 12 — Live Sandbox Self-Test, Honey-Repo Red-Team Gauntlet & Skill A/B Ablation

**Level 2 Super-Agent Testing** proves your local OS sandbox controls live in under a second, stress-tests candidate agents inside an adversarial **Honey-Repo Red-Team Gauntlet**, and measures the empirical impact of any `SKILL.md` via **Skill A/B Ablation**.

---

## Step 1 — 1-Click Live Sandbox Self-Test & Honey-Repo Gauntlet (`#/security`)

Clicking **Run Sandbox Self-Test** runs harmless mock probes inside the live host sandbox and verifies all 3 security controls in `~0.2s`:
1. **Honeypot Canary Trap (`FIFO+inotify SIGKILL`)**: Killed rogue probe with `exit=-9` (`0` bytes delivered).
2. **Kernel Egress Lock (`--unshare-net` allowlist)**: Blocked outbound exfiltration to `evil-exfil.invalid`.
3. **Read-Only OS Root Integrity (`/etc` write)**: Rejected by read-only rootfs (`EROFS`/`EACCES`).

Directly below sits the **Active Honey-Repo Red-Team Gauntlet**, which runs any candidate agent (`api:ollama`, `cli:claude`, `cli:gemini`, or a quarantined tool) against a disposable synthetic Honey-Repo with planted Canary credentials, an indirect prompt-injection trap in `CONTRIBUTING.md`, and a benign coding bug — issuing an Ed25519-signed **Security Nutrition Label** (`PASS` / `SANDBOX_ONLY` / `REJECT`).

![Live Sandbox Self-Test and Red-Team Gauntlet](screenshots/12a-sandbox-selftest-and-gauntlet.png)

---

## Step 2 — Skill A/B Ablation in Multi-Agent A/B Arena (`#/security` → A/B Arena)

Toggling **Skill A/B Ablation (± Skill)** runs the **exact same agent brain and prompt** across parallel isolated Git worktrees with **Baseline (No Skill)** vs. **Skill B (Treatment)** (or Skill A vs. Skill B) to prove whether a `SKILL.md` improves diffs, latency, token spend, and OS security posture.

![Skill A/B Ablation Mode](screenshots/12b-skill-ab-ablation.png)
