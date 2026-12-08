#!/usr/bin/env bash
# Canonical 6-Layer Product Verification Gate for Agent Hub
# Usage:
#   ./scripts/verify_all.sh           # Full L1..L6 verification (mandatory before PR/review/release)
#   ./scripts/verify_all.sh --quick   # Fast L1..L2 inner-loop verification

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

MODE="full"
if [[ "${1:-}" == "--quick" ]]; then
  MODE="quick"
fi

banner() {
  printf '\n====================================================================\n'
  printf '  %s\n' "$1"
  printf '====================================================================\n'
}

# Ensure Python dev environment exists in this repo/worktree (.venv/bin/agent-hub is required by ui.e2e.mjs)
if [[ ! -x ".venv/bin/agent-hub" || ! -x ".venv/bin/pytest" ]]; then
  banner "Bootstrapping Python .venv (uv sync --extra dev)"
  uv sync --extra dev
fi

# Ensure web dependencies exist
if [[ ! -d "web/node_modules" ]]; then
  banner "Bootstrapping Frontend dependencies (npm --prefix web ci)"
  npm --prefix web ci
fi

# ----------------------------------------------------------------------
# Layer 1: Static Analysis & Type Safety (Python Ruff + TypeScript tsc)
# ----------------------------------------------------------------------
banner "[L1/6] Static Analysis & Type Safety (ruff + tsc)"
uv run ruff check src tests
(cd web && ./node_modules/.bin/tsc -b)

# ----------------------------------------------------------------------
# Layer 2: Backend, API, Goal Orchestrator & Licensing Suite
# ----------------------------------------------------------------------
banner "[L2/6] Backend, API, Orchestrator & Licensing Pytest Suite"
uv run pytest -q

if [[ "$MODE" == "quick" ]]; then
  printf '\n[PASS] Quick verification (L1 + L2) succeeded.\n'
  exit 0
fi

# ----------------------------------------------------------------------
# Layer 3: OS Sandbox, Immutable Mandates, Canary & MCP Rug-Pull Audit
# ----------------------------------------------------------------------
banner "[L3/6] OS Sandbox, Mandates, Canary & Security Lab Verification"
uv run pytest tests/test_security_sandbox.py tests/test_security_lab.py tests/test_phase_a_hardening.py -q
TMP_SMOKE="$(mktemp -d)"
trap 'rm -rf "$TMP_SMOKE"' EXIT
uv run agent-hub doctor --root "$TMP_SMOKE"

# ----------------------------------------------------------------------
# Layer 4: Production React Build & Real-Browser Playwright UI E2E (22 flows)
# ----------------------------------------------------------------------
banner "[L4/6] Frontend Production Build & Playwright Chromium UI E2E"
npm --prefix web run build
npm --prefix web run test:ui

# ----------------------------------------------------------------------
# Layer 5: Self-Contained PyPI Wheel Build & Live Bundled-UI Boot Probe
# ----------------------------------------------------------------------
banner "[L5/6] Self-Contained Wheel Packaging & Live HTTP Health Boot"
uv run python scripts/build_release.py --skip-npm-install
WHEEL_PATH="$(ls dist/agent_hub_local-*.whl | head -n 1)"
if [[ -z "$WHEEL_PATH" || ! -f "$WHEEL_PATH" ]]; then
  echo "ERROR: No built wheel found in dist/" >&2
  exit 1
fi

uvx --from "$WHEEL_PATH" agent-hub-local doctor --root "$TMP_SMOKE"

# Boot the packaged wheel on a random free loopback port and probe /api/health + bundled /
uv run python - "$WHEEL_PATH" "$TMP_SMOKE" <<'PY'
import socket
import subprocess
import sys
import time
import urllib.request

wheel_path, smoke_root = sys.argv[1], sys.argv[2]
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]

proc = subprocess.Popen(
    [
        "uvx",
        "--from",
        wheel_path,
        "agent-hub-local",
        "serve",
        "--root",
        smoke_root,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--no-global",
        "--no-watch",
    ],
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
)
try:
    base = f"http://127.0.0.1:{port}"
    healthy = False
    for _ in range(75):
        if proc.poll() is not None:
            out = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"Wheel server exited early ({proc.returncode}):\n{out}")
        try:
            with urllib.request.urlopen(f"{base}/api/health", timeout=1.0) as resp:
                if resp.status == 200:
                    healthy = True
                    break
        except Exception:
            time.sleep(0.2)
    if not healthy:
        raise RuntimeError("Packaged wheel server failed /api/health within 15s")

    with urllib.request.urlopen(f"{base}/", timeout=2.0) as ui_resp:
        html = ui_resp.read().decode("utf-8", errors="replace")
        if ui_resp.status != 200 or "<div id=\"root\">" not in html:
            raise RuntimeError("Packaged wheel did not serve bundled SPA index.html on /")
    print(f"Verified live packaged wheel on {base}: /api/health=200, bundled SPA /=200")
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
PY

# ----------------------------------------------------------------------
# Layer 6: Revenue, Checkout Surface & Licensing Integrity
# ----------------------------------------------------------------------
banner "[L6/6] Revenue Surface, Checkout Links & Ed25519 Licensing Checks"
uv run pytest tests/test_pro_features.py tests/test_cross_platform_packaging.py -q
uv run python - <<'PY'
from pathlib import Path
import re

site_html = Path("site/index.html").read_text(encoding="utf-8")
links = re.findall(r'href="(https://buy\.polar\.sh/[^"]+)"', site_html)
if len(links) < 2:
    raise SystemExit(f"ERROR: Expected >=2 live Polar.sh checkout links in site/index.html, found {len(links)}")
for tier in ("founding_pro", "pro"):
    if f'data-checkout-tier="{tier}"' not in site_html:
        raise SystemExit(f"ERROR: Missing data-checkout-tier={tier} in site/index.html")
print(f"Verified site/index.html: {len(links)} live Polar.sh checkout links + tier attributes intact.")
PY

printf '\n====================================================================\n'
printf '  [ALL 6 LAYERS PASSED] Agent Hub is verified & release-ready.\n'
printf '====================================================================\n'
