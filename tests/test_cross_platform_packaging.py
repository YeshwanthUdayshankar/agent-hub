from __future__ import annotations

from pathlib import Path

import pytest

from agent_hub import server as server_mod
from agent_hub.models import SecurityCapabilities
from agent_hub.runner.sandbox import build_sandbox_plan, build_seatbelt_profile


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
    assert str(cwd.resolve()) in sbpl
    assert str(art.resolve()) in sbpl
    assert ".ssh" in sbpl and ".aws" in sbpl and ".gnupg" in sbpl and "Library/Keychains" in sbpl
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
