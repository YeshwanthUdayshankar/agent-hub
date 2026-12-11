from __future__ import annotations

from pathlib import Path

import pytest

from agent_hub import server as server_mod
from agent_hub.models import SecurityCapabilities
from agent_hub.runner.sandbox import _sbpl_quote, build_sandbox_plan, build_seatbelt_profile


def test_find_web_dist_prefers_bundled_wheel_ui_when_repo_dist_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_pkg_dir = tmp_path / "site-packages" / "agent_hub"
    fake_server_py = fake_pkg_dir / "server.py"
    bundled_ui = fake_pkg_dir / "_web_dist"
    bundled_ui.mkdir(parents=True)
    (bundled_ui / "index.html").write_text("<!doctype html><title>Bundled</title>", encoding="utf-8")
    fake_server_py.write_text("# stub", encoding="utf-8")

    monkeypatch.setattr(server_mod, "__file__", str(fake_server_py))
    monkeypatch.chdir(tmp_path)

    found = server_mod._find_web_dist()
    assert found == bundled_ui


def test_macos_seatbelt_safe_sandbox_and_airgapped_profiles(tmp_path: Path) -> None:
    cwd = tmp_path / "worktree"
    target = tmp_path / "repo"
    art = tmp_path / "artifacts"
    run_dir = tmp_path / "run_01"
    skill_dir = tmp_path / "skills" / "audit"
    for d in (cwd, target, art, run_dir, skill_dir):
        d.mkdir(parents=True)

    mac_caps = SecurityCapabilities(
        platform="darwin",
        bwrap_available=False,
        bwrap_works=False,
        strace_available=False,
        strace_works=False,
        seatbelt_available=True,
        seatbelt_works=True,
        recommended_backend="seatbelt",
    )

    plan = build_sandbox_plan(
        argv=["/usr/bin/python3", "check.py"],
        cwd=cwd,
        target_path=target,
        worktree_path=cwd,
        artifact_dir=art,
        run_dir=run_dir,
        extra_ro_dirs=[skill_dir],
        full_env={
            "PATH": "/usr/bin:/bin",
            "AWS_SECRET_ACCESS_KEY": "must-not-leak",
            "ALLOWED_KEY": "ok-val",
        },
        explicit_profile_keys={"ALLOWED_KEY"},
        security_profile="safe_sandbox",
        network_policy="allowlist",
        network_allowlist=["api.anthropic.com"],
        scrub_env=True,
        cli_auth_passthrough=False,
        runner_cli=None,
        adapter="cli-engine",
        exec_mode="stream",
        tcp_proxy_port=49152,
        capabilities_override=mac_caps,
    )

    assert plan.sandbox_backend == "seatbelt"
    assert plan.uses_tcp_proxy is True
    assert plan.wrapped_argv[0].endswith("sandbox-exec")
    assert plan.wrapped_argv[1] == "-f"
    profile_file = Path(plan.wrapped_argv[2])
    assert profile_file.is_file()
    sbpl = profile_file.read_text(encoding="utf-8")

    assert "(deny file-write*)" in sbpl
    assert _sbpl_quote(str(cwd.resolve())) in sbpl
    assert _sbpl_quote(str(art.resolve())) in sbpl
    assert ".ssh" in sbpl and ".aws" in sbpl and ".gnupg" in sbpl and "Keychains" in sbpl
    assert "(deny network-outbound)" in sbpl
    assert '(allow network-outbound (remote ip "localhost:49152"))' in sbpl
    assert "AWS_SECRET_ACCESS_KEY" not in plan.env
    assert plan.env["ALLOWED_KEY"] == "ok-val"
    assert plan.env["HTTPS_PROXY"] == "http://127.0.0.1:49152"

    # Air-gapped macOS profile must enforce (deny network*)
    air_sbpl = build_seatbelt_profile(
        cwd=cwd,
        target_path=target,
        worktree_path=cwd,
        artifact_dir=art,
        ephemeral_home=run_dir / "sandbox_home",
        real_home=tmp_path / "fake_home",
        extra_ro_dirs=[skill_dir],
        extra_rw_dirs=None,
        cli_auth_dirs=[],
        network_policy="none",
        tcp_proxy_port=None,
    )
    assert "(deny network*)" in air_sbpl
    assert "(deny file-write*)" in air_sbpl


def test_container_sandbox_fallback_for_docker_and_podman(tmp_path: Path) -> None:
    cwd = tmp_path / "worktree"
    target = tmp_path / "repo"
    art = tmp_path / "artifacts"
    run_dir = tmp_path / "run_02"
    skill_dir = tmp_path / "skills" / "sec"
    for d in (cwd, target, art, run_dir, skill_dir):
        d.mkdir(parents=True)

    win_caps = SecurityCapabilities(
        platform="windows",
        bwrap_available=False,
        bwrap_works=False,
        strace_available=False,
        strace_works=False,
        docker_available=True,
        container_runtime="docker",
        seatbelt_available=False,
        seatbelt_works=False,
        recommended_backend="docker",
    )

    air_plan = build_sandbox_plan(
        argv=["python3", "scan.py"],
        cwd=cwd,
        target_path=target,
        worktree_path=cwd,
        artifact_dir=art,
        run_dir=run_dir,
        extra_ro_dirs=[skill_dir],
        full_env={"PATH": "/usr/bin", "SECRET_TOKEN": "hidden", "SAFE_VAR": "1"},
        explicit_profile_keys={"SAFE_VAR"},
        security_profile="airgapped",
        network_policy="none",
        network_allowlist=None,
        scrub_env=True,
        cli_auth_passthrough=False,
        runner_cli=None,
        adapter="cli-engine",
        exec_mode="stream",
        container_image="python:3.12-slim",
        capabilities_override=win_caps,
    )

    assert air_plan.sandbox_backend == "docker"
    assert air_plan.trace_read_fd is None and air_plan.trace_write_fd is None
    assert air_plan.wrapped_argv[:3] == ["docker", "run", "--rm"]
    assert "--cap-drop=ALL" in air_plan.wrapped_argv
    assert "--security-opt=no-new-privileges" in air_plan.wrapped_argv
    assert "--read-only" in air_plan.wrapped_argv
    assert "--network=none" in air_plan.wrapped_argv
    assert f"{skill_dir.resolve()}:{skill_dir.resolve()}:ro" in air_plan.wrapped_argv
    assert f"{cwd.resolve()}:{cwd.resolve()}:rw" in air_plan.wrapped_argv
    assert "SAFE_VAR=1" in air_plan.wrapped_argv
    assert not any("SECRET_TOKEN" in tok for tok in air_plan.wrapped_argv)
    assert air_plan.wrapped_argv[-3:] == ["python:3.12-slim", "python3", "scan.py"]

    # Safe sandbox with proxy routes through host.docker.internal
    net_plan = build_sandbox_plan(
        argv=["python3", "scan.py"],
        cwd=cwd,
        target_path=target,
        worktree_path=cwd,
        artifact_dir=art,
        run_dir=run_dir,
        extra_ro_dirs=[],
        full_env={"PATH": "/usr/bin"},
        explicit_profile_keys=set(),
        security_profile="safe_sandbox",
        network_policy="allowlist",
        network_allowlist=["api.openai.com"],
        scrub_env=True,
        cli_auth_passthrough=False,
        runner_cli=None,
        adapter="cli-engine",
        exec_mode="stream",
        tcp_proxy_port=51234,
        container_image="python:3.12-slim",
        capabilities_override=win_caps,
    )
    assert net_plan.sandbox_backend == "docker"
    assert net_plan.uses_tcp_proxy is True
    assert "--add-host=host.docker.internal:host-gateway" in net_plan.wrapped_argv
    assert "HTTPS_PROXY=http://host.docker.internal:51234" in net_plan.wrapped_argv


def test_live_macos_seatbelt_kernel_enforcement() -> None:
    """Execute a real `sandbox-exec` process on macOS to verify Seatbelt blocks writes outside worktree."""
    import os
    import shutil
    import subprocess
    import sys
    import tempfile

    if sys.platform != "darwin" or shutil.which("sandbox-exec") is None:
        pytest.skip("Live Seatbelt execution check only runs on macOS hosts with sandbox-exec")

    # Seatbelt intentionally allows macOS scratch $TMPDIR (/private/var/folders), so place the
    # probe tree under Path.home() to test real user-directory write protection outside worktree.
    base = Path(tempfile.mkdtemp(prefix=".ah-seatbelt-probe-", dir=Path.home())).resolve()
    cwd = base / "worktree"
    target = base / "repo"
    art = base / "artifacts"
    run_dir = base / "run_mac_live"
    outside_file = base / "outside_forbidden.txt"
    inside_file = cwd / "inside_allowed.txt"
    for d in (cwd, target, art, run_dir):
        d.mkdir(parents=True)

    probe_script = "\n".join(
        [
            "import os, pathlib, sys",
            f"out_p = pathlib.Path({str(outside_file)!r})",
            f"in_p = pathlib.Path({str(inside_file)!r})",
            "in_p.write_text('ok', encoding='utf-8')",
            "assert 'AWS_SECRET_ACCESS_KEY' not in os.environ",
            "blocked = False",
            "try:",
            "    out_p.write_text('escaped', encoding='utf-8')",
            "except PermissionError:",
            "    blocked = True",
            "sys.exit(0 if blocked else 3)",
        ]
    )
    host_path = os.environ.get("PATH", "/usr/bin:/bin")
    plan = build_sandbox_plan(
        argv=[sys.executable, "-c", probe_script],
        cwd=cwd,
        target_path=target,
        worktree_path=cwd,
        artifact_dir=art,
        run_dir=run_dir,
        extra_ro_dirs=[],
        full_env={"PATH": host_path, "AWS_SECRET_ACCESS_KEY": "secret"},
        explicit_profile_keys=set(),
        security_profile="airgapped",
        network_policy="none",
        network_allowlist=None,
        scrub_env=True,
        cli_auth_passthrough=False,
        runner_cli=None,
        adapter="cli-engine",
        exec_mode="stream",
    )
    try:
        assert plan.sandbox_backend == "seatbelt"
        res = subprocess.run(
            plan.wrapped_argv,
            cwd=str(cwd),
            env={**plan.env, "PATH": host_path},
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert res.returncode == 0, f"Seatbelt live probe failed ({res.returncode}): {res.stderr}"
        assert inside_file.read_text(encoding="utf-8") == "ok"
        assert not outside_file.exists()
    finally:
        shutil.rmtree(base, ignore_errors=True)


@pytest.mark.asyncio
async def test_windows_native_orchestrator_fallbacks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Verify RunOrchestrator helpers degrade cleanly when POSIX modules/signals are absent on Windows."""
    from agent_hub.runner import orchestrator as orch_mod

    monkeypatch.setattr(orch_mod.os, "name", "nt", raising=False)
    assert orch_mod._make_child_preexec(apply_fsize_cap=True) is None

    killed: list[tuple[int, int]] = []
    monkeypatch.delattr(orch_mod.os, "killpg", raising=False)
    monkeypatch.setattr(orch_mod.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    orch_mod._kill_process_tree(4242, orch_mod.signal.SIGTERM)
    assert killed == [(4242, orch_mod.signal.SIGTERM)]

    monkeypatch.setattr(orch_mod, "pty", None)
    dummy_orch = object.__new__(orch_mod.RunOrchestrator)
    with pytest.raises(RuntimeError, match="Interactive PTY mode requires POSIX"):
        await dummy_orch._run_pty(
            active=None,  # type: ignore[arg-type]
            argv=["python", "-V"],
            cwd=tmp_path,
            env={},
            redactor=None,  # type: ignore[arg-type]
            log_path=tmp_path / "pty.log",
            timeout_seconds=5,
        )


def test_homebrew_formula_matches_pyproject_and_has_pinned_sha256s() -> None:
    import importlib.util
    import re
    import tomllib

    repo_root = Path(__file__).resolve().parents[1]
    formula_path = repo_root / "Formula" / "agent-hub.rb"
    assert formula_path.is_file(), "Formula/agent-hub.rb must exist"
    text = formula_path.read_text(encoding="utf-8")

    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    pyproject_ver = pyproject["project"]["version"]
    ver_m = re.search(r'^\s*version\s+"([^"]+)"', text, re.MULTILINE)
    assert ver_m is not None, "Formula/agent-hub.rb must declare a version"
    formula_ver = ver_m.group(1)
    # Formula pins the latest published PyPI wheel (<= pyproject.toml version during pre-publish bump)
    assert tuple(int(x) for x in formula_ver.split(".")) <= tuple(int(x) for x in pyproject_ver.split("."))
    assert "class AgentHub < Formula" in text
    assert 'depends_on "python@3.12"' in text

    urls = re.findall(r'url "(https://files\.pythonhosted\.org/[^"]+\.whl)", using: :nounzip', text)
    shas = re.findall(r'sha256 "([0-9a-f]{64})"', text)
    assert len(urls) >= 25
    assert len(urls) == len(shas), "Every wheel URL in Formula/agent-hub.rb must have a 64-hex sha256"

    # Generator output matches committed Formula/agent-hub.rb
    spec = importlib.util.spec_from_file_location(
        "generate_homebrew_formula", repo_root / "scripts" / "generate_homebrew_formula.py"
    )
    assert spec and spec.loader
    gen_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen_mod)
    rendered = gen_mod.render_formula(
        repo_root=repo_root, wheel_url=urls[0], wheel_sha256=shas[0], version_override=formula_ver
    )
    assert rendered == text
