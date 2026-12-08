# Agent Hub v0.2.0 — Launch & Monetization Runbook

Everything already live vs. the exact steps to resume and finish live automated checkout & distribution.

---

## 1. Already Live & Verified

| Component | Status | Live URL / Reference |
|---|---|---|
| **PyPI Package (OIDC Trusted Publishing)** | Live (`v0.2.0`) | `https://pypi.org/project/agent-hub-local/` (`uvx agent-hub-local serve --root ~/projects`) |
| **GHCR Multi-Stage Docker Image** | Public & Live (`v0.2.0`, `0.2`, `latest`) | `ghcr.io/yeshwanthudayshankar/agent-hub:latest` (anonymous `docker pull` HTTP 200 verified) |
| **Static Launch Site (GitHub Pages, `$0/mo`)** | Live (`HTTPS`) | `https://yeshwanthudayshankar.github.io/agent-hub/` (auto-deploys on pushes to `site/**` via `.github/workflows/pages.yml`) |
| **Production Ed25519 Signing Keypair** | Generated & Verified | Public key `97e66cad3ea8c97c0126736204112cd1ac2b38f0aa1069ca1cbf5e2005112714` embedded in `src/agent_hub/licensing.py` (private seed stored offline in your password manager) |
| **Polar.sh Founding Pro Checkout Link** | Live & Wired into `site/index.html` | `https://buy.polar.sh/polar_cl_3VPIPiyR1PsjLu0kba01UOlSSJFi6h0xzsJJX0vsWwZ` |
| **License Webhook Container & Manifests** | Built & Smoke-Tested | `scripts/license_webhook_server.py`, `deploy/webhook/{Dockerfile,render.yaml,fly.toml}` |

---

## 2. Exact Steps to Finish (Resume Here)

### Step A — Make the GHCR Docker Package Public (Completed)
- [x] Verified public (`ghcr.io/yeshwanthudayshankar/agent-hub:latest` answers HTTP `200` on anonymous OCI manifest pull).

---

### Step B — Get a Free Resend API Key (2 min)
1. Sign up at **[resend.com](https://resend.com)** (Free tier: 3,000 emails/month).
2. Go to **API Keys → Create API Key** → copy `re_...`.
3. Sender address (`AGENT_HUB_FROM_EMAIL`):
   - **For testing to your own email:** `Agent Hub <onboarding@resend.dev>`
   - **For real customer emails:** Verify your own domain under **Resend → Domains** and use `Agent Hub <licenses@yourdomain.com>`.

---

### Step C — Deploy the License Webhook Server (3 min, `$0/mo`)
**Option 1 — Render (Web Service, Free tier, no Blueprint card requirement):**
1. Go to **[dashboard.render.com](https://dashboard.render.com)** → **New + → Web Service** (or retry Blueprint with `deploy/webhook/render.yaml` which now has `plan: free`).
2. Select **`YeshwanthUdayshankar/agent-hub`** and configure:
   - **Language / Runtime:** `Docker`
   - **Instance Type:** `Free ($0/month)`
   - **Dockerfile Path:** `./deploy/webhook/Dockerfile`
   - **Docker Build Context Directory:** `.`
   - **Health Check Path:** `/health`
3. Add Environment Variables:
   - `AGENT_HUB_SIGNING_SEED_HEX` = `<your 64-char Ed25519 PRIVATE_SEED_HEX from password manager>`
   - `AGENT_HUB_WEBHOOK_SECRET` = `temp_placeholder` *(replaced in Step D)*
   - `RESEND_API_KEY` = `<your re_... Resend key>`
   - `AGENT_HUB_FROM_EMAIL` = `Agent Hub <onboarding@resend.dev>` *(or your verified domain)*
4. Click **Deploy Web Service** and verify `https://<your-render-url>/health` returns:
   ```json
   {
     "status": "ok",
     "signing_configured": true,
     "public_key_hex": "97e66cad3ea8c97c0126736204112714"
   }
   ```

**Option 2 — Fly.io (alternative if you prefer CLI):**
```bash
fly launch --config deploy/webhook/fly.toml --dockerfile deploy/webhook/Dockerfile --no-deploy
fly secrets set \
  AGENT_HUB_SIGNING_SEED_HEX="<64-hex-private-seed>" \
  AGENT_HUB_WEBHOOK_SECRET="<whsec_from_polar>" \
  RESEND_API_KEY="<re_...>" \
  AGENT_HUB_FROM_EMAIL="Agent Hub <onboarding@resend.dev>"
fly deploy --config deploy/webhook/fly.toml --dockerfile deploy/webhook/Dockerfile
```

---

### Step D — Connect Polar.sh Webhook Back to Render (1 min)
1. Open **[polar.sh](https://polar.sh)** → **Settings → Webhooks → Add Endpoint**:
   - **URL:** `https://<your-render-url>/webhooks/checkout`
   - **Events:** check **`order.paid`** and **`subscription.active`**
   - Click **Create** and copy the generated secret (`whsec_...`).
2. Back in **Render → `agent-hub-license-webhook` → Environment**:
   - Update **`AGENT_HUB_WEBHOOK_SECRET`** with that `whsec_...` and click **Save Changes**.
3. Back in **Polar.sh → Webhooks → your endpoint**:
   - Send a test **`order.paid`** event and verify HTTP `200` with `"issued": true` and `"email_sent": true` in Render logs.

---

### Step E — Optional: Separate Indie Pro ($15/mo) Checkout Link & Custom Domain
- Currently both pricing buttons in `site/index.html` point to the live **Founding Pro ($79/yr)** Polar checkout link (`https://buy.polar.sh/polar_cl_3VPIPiyR1PsjLu0kba01UOlSSJFi6h0xzsJJX0vsWwZ`).
- Whenever you create a separate **Indie Pro ($15/mo)** checkout link in Polar, replace the second link in `site/index.html` and push to `main` (GitHub Pages updates automatically in ~15s).
- To attach a custom domain later, either add it under **GitHub Repo → Settings → Pages → Custom domain** or connect the repo to **Cloudflare Pages** (build output directory: `site`, build command: empty).

---

### Step F — Manual Offline License Key Issuance (Anytime, Without Webhook)
If you ever want to issue a license key manually (e.g., for Team pilots, comps, or invoices):
```bash
uv run python scripts/issue_license.py sign \
  --seed-hex "<your-64-hex-PRIVATE_SEED_HEX>" \
  --tier founding_pro \
  --email "buyer@example.com" \
  --name "Buyer Name" \
  --days 365
```
Tiers supported: `founding_pro`, `pro`, `team`, `enterprise` (`--days 0` for perpetual).

---

### Step G — Public Launch Distribution (Video & Drafts Ready for HITL Sign-Off)
- [x] **60s 1440x900 H.264 Demo Video Recorded:** `dist/demo/agent-hub-v0.2.0-demo.mp4` (re-recordable anytime via `npm --prefix web run record:demo`).
- [x] **Launch Copy & Release Kit Staged:** Review ready-to-paste drafts in **[docs/launch/LAUNCH_KIT_v0.2.0.md](launch/LAUNCH_KIT_v0.2.0.md)** (GitHub Release `v0.2.0`, Show HN, `r/LocalLLaMA`, `r/ClaudeAI`, `r/netsec`, X, LinkedIn).
- [ ] **Human Sign-Off & Publish:** Attach `dist/demo/agent-hub-v0.2.0-demo.mp4` and publish posts once Steps B–D (Render/Fly webhook + Polar.sh `order.paid` test) return `"issued": true, "email_sent": true`.
