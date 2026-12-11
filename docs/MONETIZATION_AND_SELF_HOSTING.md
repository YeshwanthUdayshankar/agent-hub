# Agent Hub — Open-Core Packaging, Licensing & Operator Guide

This guide documents how to package Agent Hub for zero-Node distribution, operate the Policy-as-Code & Signed Audit Bundle workflows, deploy the static launch site, and issue offline Ed25519 license keys via Merchant-of-Record webhooks (Polar.sh / Dodo Payments).

---

## 1. Building & Publishing Self-Contained Releases

Published wheels bundle the compiled React/Vite UI inside `agent_hub/_web_dist/` so end users need only Python 3.12+ (no Node.js required):

```bash
# Build frontend + wheel + sdist and verify bundled index.html & assets
uv run python scripts/build_release.py

# Smoke-test the built wheel directly via uvx
uvx --from dist/agent_hub_local-*.whl agent-hub doctor
uvx --from dist/agent_hub_local-*.whl agent-hub serve --root /path/to/projects
```

Automated releases are configured in `.github/workflows/release.yml`:
- Every push / PR to `main` runs `ruff`, `pytest`, `scripts/build_release.py`, and a `uvx` wheel smoke test.
- Pushing a version tag (`git tag v0.2.0 && git push origin v0.2.0`) publishes to **PyPI** (Trusted Publishing) and builds/pushes the multi-stage **Docker** image to `ghcr.io`.

---

## 2. Offline Ed25519 Licensing (Zero Phone-Home)

Agent Hub's core local control plane is open source under **MIT**. Commercial Indie Pro / Founding Pro / Team keys use pure-Python RFC 8032 Ed25519 signatures verified locally in `<2ms` (`src/agent_hub/licensing.py`).

### Generate a Signing Keypair (Do Once — Keep Seed Secret)

```bash
uv run python scripts/issue_license.py keygen
# Outputs:
#   PRIVATE_SEED_HEX=<64-hex-char secret seed>
#   PUBLIC_KEY_HEX=<64-hex-char public key>
```

Embed `PUBLIC_KEY_HEX` into `DEFAULT_LICENSE_PUBKEY_HEX` in `src/agent_hub/licensing.py` (or override at runtime via `AGENT_HUB_LICENSE_PUBKEY`).

### Issue a Key Manually

```bash
uv run python scripts/issue_license.py sign \
  --seed-hex "$AGENT_HUB_SIGNING_SEED_HEX" \
  --tier founding_pro \
  --email customer@example.com \
  --name "Customer Name" \
  --days 365
```

### Automated Checkout Fulfillment (`scripts/license_webhook_server.py`)

Deploy `scripts/license_webhook_server.py` (on Fly.io, Railway, Render, or any VPS) and point your **Polar.sh** or **Dodo Payments** `order.paid` / `payment.succeeded` webhook to `POST /webhooks/checkout`:

```bash
AGENT_HUB_SIGNING_SEED_HEX="<64-hex-seed>" \
AGENT_HUB_WEBHOOK_SECRET="<whsec_...>" \
AGENT_HUB_ISSUED_LEDGER="./issued_licenses.jsonl" \
uvicorn scripts.license_webhook_server:app --host 0.0.0.0 --port 8787
```

The webhook server verifies HMAC-SHA256 / Standard Webhooks signatures, maps product hints (`founding`, `team`, `enterprise`, `annual`, `monthly`) to tier/seats/validity, signs an `AHPRO-...` license key offline, and logs it to `issued_licenses.jsonl`.

---

## 3. Deploying the Static Launch & Pricing Site (`site/index.html`)

`site/index.html` is a zero-dependency, single-file responsive landing & pricing page ready for **$0/mo hosting** on **GitHub Pages** (auto-deployed via `.github/workflows/pages.yml`), **Cloudflare Pages**, or **Vercel**:

1. `site/index.html` already includes configurable Polar.sh checkout links tagged with `data-checkout-tier="founding_pro"` and `data-checkout-tier="pro"` (`#checkout-founding-pro` / `#checkout-pro`)—update the `href` targets whenever you rotate or split Polar.sh / Dodo Payments checkout URLs.
2. Deploy via GitHub Pages (automatic on push to `main` touching `site/**`) or Cloudflare Pages (`wrangler pages deploy site`).

---

## 4. Policy-as-Code (`~/.config/agent-hub/policy.yaml`)

Configure guardrails via the **Runners & Config** UI or drop a YAML file at `~/.config/agent-hub/policy.yaml` (or point `AGENT_HUB_POLICY_FILE` to a repo-managed policy):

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
  - "webhook.site"
  - "*.ngrok.io"
allowed_domains_only: []
learning:
  enabled: true
  auto_apply_lessons: false
  require_inbox_for_skills: true
  prefer_local_reflector: true
  monthly_usd_cap: 5.0
  min_eval_delta: 0.01
  block_learning_from_quarantine: true
```

Violations return **HTTP 403 Forbidden** before any worker process, goal campaign, third-party package install, third-party `github_repo` clone, or learning promotion runs (`forbid_unvetted_installs` and `blocked_domains`/`allowed_domains_only` govern `github_repo` installs as well).

---

## 5. Tamper-Evident Signed Audit Bundles

Export a cryptographically signed evidence pack for any Run (`GET /api/runs/{id}/audit-bundle`), Goal Campaign (`GET /api/goals/{id}/audit-bundle`), or Evolution Proposal (`GET /api/learning/proposals/{id}/audit-bundle`):

```bash
# Download a signed Run or Goal audit bundle
curl -fsS "http://127.0.0.1:8765/api/goals/<goal_id>/audit-bundle?download=1" -o audit-bundle.json

# Verify SHA-256 section hashes & Ed25519 manifest signature
curl -fsS -X POST "http://127.0.0.1:8765/api/audit-bundle/verify" \
  -H "Content-Type: application/json" \
  --data-binary @audit-bundle.json
```

Any modification to a single byte of any section (`run`, `campaign`, `intents`, `os_audit`, `data_shared`, `facts`, `events`, `worktree_diff`) or the manifest causes verification to fail with exact tampered-section reporting.
