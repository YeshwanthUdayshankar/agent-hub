#!/usr/bin/env python3
"""Generate `Formula/agent-hub.rb` from `pyproject.toml`, `uv.lock`, and PyPI wheel metadata.

Uses pre-built Python 3.12 wheel resources (`using: :nounzip`) so `brew install` completes
in seconds offline inside Homebrew's Seatbelt sandbox without requiring Rust or Node.js.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tomllib
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = REPO_ROOT / "Formula" / "agent-hub.rb"

# Verified PyPI wheel fallbacks so formula generation also works offline.
KNOWN_PYPI_WHEELS: dict[str, tuple[str, str]] = {
    "0.3.0": (
        "https://files.pythonhosted.org/packages/40/5a/7d3e2989b27587f3cdf81a8e8e4e947b6c25decbdb3f692e10fbe0a185df/agent_hub_local-0.3.0-py3-none-any.whl",
        "ca0f94d4d5f41e19a8c88a0901f712e5dd4f41abee64854faf4ec106a99f4a4c",
    ),
    "0.2.0": (
        "https://files.pythonhosted.org/packages/b8/a9/7bd00fea0bd2913d4e30ac401a213ca7f977bd785aeb88c655b70799f3b6/agent_hub_local-0.2.0-py3-none-any.whl",
        "155bf9619dd48bc1c132a07b340bf8107ecee7705afe9381bb55267bdb389c7d",
    ),
}


def resolve_pypi_wheel(package_name: str, version: str) -> tuple[str, str]:
    url = f"https://pypi.org/pypi/{package_name}/{version}/json"
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for item in data.get("urls", []):
            if item.get("packagetype") == "bdist_wheel" and item["filename"].endswith("py3-none-any.whl"):
                return item["url"], item["digests"]["sha256"]
    except Exception:
        if version in KNOWN_PYPI_WHEELS:
            return KNOWN_PYPI_WHEELS[version]
        raise
    if version in KNOWN_PYPI_WHEELS:
        return KNOWN_PYPI_WHEELS[version]
    raise RuntimeError(f"Could not find py3-none-any.whl on PyPI for {package_name}=={version}")


def exported_runtime_packages(repo_root: Path) -> list[str]:
    out = subprocess.check_output(
        ["uv", "export", "--no-dev", "--no-hashes", "--no-emit-project"],
        cwd=str(repo_root),
        text=True,
    )
    names: list[str] = []
    # `watchfiles` is an optional `uvicorn[standard]` dev-reload extra (Agent Hub uses `watchdog`
    # and never passes `reload=True`), and its PyPI macOS wheel omits `-headerpad_max_install_names`,
    # triggering Homebrew's `MachO::HeaderPadError` during Cellar dylib relocation.
    skip_optional = {"watchfiles"}
    for line in out.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "sys_platform == 'win32'" in s:
            continue
        pkg = s.split("==")[0].strip()
        if pkg in skip_optional:
            continue
        names.append(pkg)
    return sorted(set(names))


def _abi_ok(filename: str) -> bool:
    return (
        "-cp312-cp312-" in filename
        or "-abi3-" in filename
        or "-py3-none-" in filename
        or "-py2.py3-none-" in filename
    )


def _pick_platform_wheel(wheels: list[dict[str, Any]], target: str) -> tuple[str, str]:
    candidates = [
        (w["url"], w["hash"].removeprefix("sha256:"), w["url"].rsplit("/", 1)[-1])
        for w in wheels
        if _abi_ok(w["url"].rsplit("/", 1)[-1])
    ]
    if target == "macos_arm64":
        for url, sha, fn in candidates:
            if "macosx_" in fn and fn.endswith("_arm64.whl"):
                return url, sha
        for url, sha, fn in candidates:
            if "macosx_" in fn and fn.endswith("_universal2.whl"):
                return url, sha
    elif target == "macos_x86_64":
        for url, sha, fn in candidates:
            if "macosx_" in fn and fn.endswith("_x86_64.whl"):
                return url, sha
        for url, sha, fn in candidates:
            if "macosx_" in fn and fn.endswith("_universal2.whl"):
                return url, sha
    elif target == "linux_x86_64":
        for url, sha, fn in candidates:
            if "manylinux" in fn and "x86_64" in fn and "musllinux" not in fn:
                return url, sha
    elif target == "linux_aarch64":
        for url, sha, fn in candidates:
            if "manylinux" in fn and "aarch64" in fn and "musllinux" not in fn:
                return url, sha
    raise RuntimeError(f"No matching Python 3.12 wheel for target={target} in {[c[2] for c in candidates]}")


def _format_resource(name: str, url: str, sha256: str, indent: int) -> str:
    pad = " " * indent
    return "\n".join(
        [
            f'{pad}resource "{name}" do',
            f'{pad}  url "{url}", using: :nounzip',
            f'{pad}  sha256 "{sha256}"',
            f"{pad}end",
        ]
    )


def render_formula(
    *,
    repo_root: Path = REPO_ROOT,
    wheel_url: str | None = None,
    wheel_sha256: str | None = None,
    version_override: str | None = None,
) -> str:
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    pkg_name = pyproject["project"]["name"]
    version = version_override or pyproject["project"]["version"]
    if not wheel_url or not wheel_sha256:
        wheel_url, wheel_sha256 = resolve_pypi_wheel(pkg_name, version)

    lock = tomllib.loads((repo_root / "uv.lock").read_text(encoding="utf-8"))
    by_name = {p["name"]: p for p in lock["package"]}
    runtime_pkgs = exported_runtime_packages(repo_root)

    universal_resources: list[tuple[str, str, str]] = []
    plat_resources: dict[str, list[tuple[str, str, str]]] = {
        "macos_arm64": [],
        "macos_x86_64": [],
        "linux_x86_64": [],
        "linux_aarch64": [],
    }

    for name in runtime_pkgs:
        wheels = by_name[name].get("wheels", [])
        any_wheel = next(
            (
                (w["url"], w["hash"].removeprefix("sha256:"))
                for w in wheels
                if w["url"].endswith("none-any.whl")
            ),
            None,
        )
        if any_wheel is not None:
            universal_resources.append((name, any_wheel[0], any_wheel[1]))
        else:
            for target in plat_resources:
                u, s = _pick_platform_wheel(wheels, target)
                plat_resources[target].append((name, u, s))

    lines: list[str] = [
        "class AgentHub < Formula",
        '  desc "Local-first, sandboxed goal runner and control plane for AI coding agents"',
        '  homepage "https://github.com/YeshwanthUdayshankar/agent-hub"',
        f'  url "{wheel_url}", using: :nounzip',
        f'  version "{version}"',
        f'  sha256 "{wheel_sha256}"',
        '  license "MIT"',
        "",
        '  depends_on "python@3.12"',
        "",
    ]

    for name, u, s in universal_resources:
        lines.append(_format_resource(name, u, s, 2))
        lines.append("")

    lines.append("  on_macos do")
    lines.append("    on_arm do")
    for name, u, s in plat_resources["macos_arm64"]:
        lines.append(_format_resource(name, u, s, 6))
    lines.append("    end")
    lines.append("    on_intel do")
    for name, u, s in plat_resources["macos_x86_64"]:
        lines.append(_format_resource(name, u, s, 6))
    lines.append("    end")
    lines.append("  end")
    lines.append("")

    lines.append("  on_linux do")
    lines.append("    on_arm do")
    for name, u, s in plat_resources["linux_aarch64"]:
        lines.append(_format_resource(name, u, s, 6))
    lines.append("    end")
    lines.append("    on_intel do")
    for name, u, s in plat_resources["linux_x86_64"]:
        lines.append(_format_resource(name, u, s, 6))
    lines.append("    end")
    lines.append("  end")
    lines.append("")

    lines.extend(
        [
            "  def install",
            '    py = Formula["python@3.12"].opt_bin/"python3.12"',
            '    system py, "-m", "venv", libexec',
            '    wheelhouse = buildpath/"wheelhouse"',
            "    wheelhouse.mkpath",
            '    Pathname.glob(buildpath/"*.whl").each { |whl| cp whl, wheelhouse }',
            "    resources.each { |r| r.stage(wheelhouse) }",
            '    wheels = Pathname.glob(wheelhouse/"*.whl")',
            '    system libexec/"bin/pip", "install", "--no-deps", "--no-index", "--no-compile", *wheels',
            '    bin.install_symlink libexec/"bin/agent-hub"',
            '    bin.install_symlink libexec/"bin/agent-hub-local"',
            "  end",
            "",
            "  test do",
            '    assert_match "Agent Hub v#{version}", shell_output("#{bin}/agent-hub doctor --root #{testpath}")',
            '    assert_match "repos", shell_output("#{bin}/agent-hub scan --root #{testpath} --json")',
            "  end",
            "end",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Homebrew Formula/agent-hub.rb")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--wheel-url", default=None)
    parser.add_argument("--wheel-sha256", default=None)
    args = parser.parse_args()

    formula = render_formula(wheel_url=args.wheel_url, wheel_sha256=args.wheel_sha256)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(formula, encoding="utf-8")
    print(f"Wrote Homebrew formula ({len(formula)} bytes) -> {args.output}")


if __name__ == "__main__":
    main()
