#!/usr/bin/env python3
"""Build a self-contained Agent Hub wheel (with bundled React/Vite UI) and sdist.

Usage:
    python3 scripts/build_release.py [--skip-npm-install] [--keep-staged-ui]

The resulting wheel in `dist/` bundles `web/dist` under `agent_hub/_web_dist/` so
users can run `uvx agent-hub-local serve` or `pipx install agent-hub-local` without Node.js.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "web"
WEB_DIST = WEB_DIR / "dist"
STAGED_UI = ROOT / "src" / "agent_hub" / "_web_dist"
DIST_DIR = ROOT / "dist"


def _run(cmd: list[str], *, cwd: Path = ROOT) -> None:
    resolved = shutil.which(cmd[0]) or cmd[0]
    print(f"+ {' '.join(cmd)}")
    subprocess.run([resolved, *cmd[1:]], cwd=str(cwd), check=True)


def _verify_wheel(wheel_path: Path) -> None:
    with zipfile.ZipFile(wheel_path, "r") as zf:
        names = set(zf.namelist())
    required = "agent_hub/_web_dist/index.html"
    if required not in names:
        raise RuntimeError(f"Wheel {wheel_path.name} is missing {required}!")
    asset_count = sum(1 for n in names if n.startswith("agent_hub/_web_dist/assets/"))
    if asset_count < 2:
        raise RuntimeError(f"Wheel {wheel_path.name} has too few bundled UI assets ({asset_count}).")
    print(f"Verified {wheel_path.name}: bundled UI index.html + {asset_count} asset file(s).")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build self-contained Agent Hub PyPI wheel & sdist.")
    parser.add_argument("--skip-npm-install", action="store_true", help="Skip `npm ci` when node_modules exists.")
    parser.add_argument("--keep-staged-ui", action="store_true", help="Keep src/agent_hub/_web_dist after build.")
    args = parser.parse_args()

    if not args.skip_npm_install or not (WEB_DIR / "node_modules").is_dir():
        _run(["npm", "ci"], cwd=WEB_DIR)
    _run(["npm", "run", "build"], cwd=WEB_DIR)

    if not (WEB_DIST / "index.html").is_file():
        raise RuntimeError(f"Frontend build failed: {WEB_DIST / 'index.html'} not found.")

    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)

    try:
        if STAGED_UI.exists():
            shutil.rmtree(STAGED_UI)
        shutil.copytree(WEB_DIST, STAGED_UI)

        uv_bin = shutil.which("uv")
        if uv_bin:
            _run([uv_bin, "build", "--wheel", "--sdist"])
        else:
            _run([sys.executable, "-m", "build"])

        wheels = sorted(DIST_DIR.glob("agent_hub_local-*.whl"))
        if not wheels:
            raise RuntimeError("No wheel produced in dist/.")
        for whl in wheels:
            _verify_wheel(whl)
        return 0
    finally:
        if not args.keep_staged_ui and STAGED_UI.exists():
            shutil.rmtree(STAGED_UI)


if __name__ == "__main__":
    raise SystemExit(main())
