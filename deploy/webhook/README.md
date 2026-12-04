# Deploying the Agent Hub License Webhook & Launch Site

## 1. Static Launch Site (`site/index.html`) — `$0/mo`
- **GitHub Pages (Auto-Deployed):** Enabled via `.github/workflows/pages.yml` on every push to `site/**`.
- **Cloudflare Pages (Optional Custom Domain):** Connect this GitHub repo in Cloudflare Pages with:
  - **Build command:** *(leave empty)*
  - **Build output directory:** `site`
- **Checkout Links:** Replace `#checkout-founding-pro` and `#checkout-pro` in `site/index.html` with your live Polar.sh or Dodo Payments checkout URLs.

## 2. License Webhook Server (`scripts/license_webhook_server.py`)
Receives signed Polar.sh or Dodo Payments order webhooks at `POST /webhooks/checkout`, verifies the HMAC signature, mints an offline-verifiable Ed25519 `AHPRO-...` key (idempotent by `order_id`), logs to `issued_licenses.jsonl`, and emails the buyer via Resend.

### Option A: Deploy to Render (Zero CLI)
1. In Render → **New → Blueprint** → select this repository and choose `deploy/webhook/render.yaml`.
2. Enter your secrets when prompted:
   - `AGENT_HUB_SIGNING_SEED_HEX` (your 64-char Ed25519 private seed)
   - `AGENT_HUB_WEBHOOK_SECRET` (`whsec_...` from Polar.sh or Dodo Payments)
   - `RESEND_API_KEY` (`re_...` from [resend.com](https://resend.com))

### Option B: Deploy to Fly.io
```bash
# Run from repo root
fly launch --config deploy/webhook/fly.toml --dockerfile deploy/webhook/Dockerfile --no-deploy
fly secrets set \
  AGENT_HUB_SIGNING_SEED_HEX="<64-hex-private-seed>" \
  AGENT_HUB_WEBHOOK_SECRET="<whsec_...>" \
  RESEND_API_KEY="<re_...>" \
  AGENT_HUB_FROM_EMAIL="Agent Hub <licenses@yourdomain.com>"
fly deploy --config deploy/webhook/fly.toml --dockerfile deploy/webhook/Dockerfile
```

### Step 3: Register Webhook URL in Polar.sh / Dodo Payments
- **Endpoint URL:** `https://<your-webhook-host>/webhooks/checkout`
- **Events:** `order.paid`, `subscription.active` (Polar.sh) or `payment.succeeded` (Dodo Payments)
- Verify health anytime at `GET https://<your-webhook-host>/health` (`signing_configured: true` + matching `public_key_hex`).
