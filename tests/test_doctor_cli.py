from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import agent_hub.cli as cli_mod
from agent_hub import __version__
from agent_hub.models import RunnerAdapterInfo, SecurityCapabilities, ServiceStatusInfo

runner = CliRunner()


def _patch_doctor_dependencies(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    langfuse_reachable: bool = True,
    linger_enabled: bool | None = True,
    container_runtime: str | None = "docker",
) -> tuple[Path, Path]:
    cfg_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    monkeypatch.setenv("AGENT_HUB_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("AGENT_HUB_DATA_DIR", str(data_dir))
    monkeypatch.delenv("AGENT_HUB_CONFIG", raising=False)
    monkeypatch.delenv("AGENT_HUB_ROOTS", raising=False)
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://127.0.0.1:3000")

    async def _fake_check_langfuse(base_url: str | None) -> bool:
        return langfuse_reachable

    monkeypatch.setattr(cli_mod, "check_langfuse_reachable", _fake_check_langfuse)
    monkeypatch.setattr(
        cli_mod,
        "detect_coding_clis",
        lambda cfg: [
            RunnerAdapterInfo(
                id="claude",
                name="Claude Code",
                kind="coding-cli",
                available=True,
                executable="/usr/local/bin/claude",
                version="1.0.24",
            ),
            RunnerAdapterInfo(
                id="codex",
                name="Codex CLI",
                kind="coding-cli",
                available=False,
                executable=None,
                version=None,
            ),
        ],
    )
    monkeypatch.setattr(
        cli_mod,
        "get_service_status",
        lambda: ServiceStatusInfo(
            platform="linux-systemd",
            unit_path="/home/test/.config/systemd/user/agent-hub.service",
            installed=True,
            enabled=True,
            active=False,
            linger_enabled=linger_enabled,
        ),
    )
    monkeypatch.setattr(
        cli_mod,
        "detect_security_capabilities",
        lambda force_refresh=True: SecurityCapabilities(
            platform="linux",
            recommended_backend="bwrap",
            bwrap_works=True,
            seatbelt_works=False,
            container_runtime=container_runtime,
            strace_works=True,
        ),
    )
    return cfg_dir, data_dir


def test_doctor_json_emits_expected_schema(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    cfg_dir, data_dir = _patch_doctor_dependencies(
        monkeypatch, tmp_path, langfuse_reachable=True
    )

    result = runner.invoke(cli_mod.app, ["doctor", "--root", str(workspace_root), "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert result.stdout == json.dumps(payload, indent=2) + "\n"
    assert list(payload.keys()) == [
        "version",
        "config_dir",
        "data_dir",
        "roots",
        "coding_clis",
        "langfuse",
        "os_service",
        "sandbox",
    ]
    assert payload == {
        "version": __version__,
        "config_dir": str(cfg_dir),
        "data_dir": str(data_dir),
        "roots": [str(workspace_root.resolve())],
        "coding_clis": [
            {
                "id": "claude",
                "available": True,
                "executable": "/usr/local/bin/claude",
                "version": "1.0.24",
            },
            {
                "id": "codex",
                "available": False,
                "executable": None,
                "version": None,
            },
        ],
        "langfuse": {
            "base_url": "http://127.0.0.1:3000",
            "reachable": True,
        },
        "os_service": {
            "platform": "linux-systemd",
            "unit_path": "/home/test/.config/systemd/user/agent-hub.service",
            "installed": True,
            "enabled": True,
            "active": False,
            "linger_enabled": True,
        },
        "sandbox": {
            "recommended_backend": "bwrap",
            "platform": "linux",
            "bwrap_works": True,
            "seatbelt_works": False,
            "container_runtime": "docker",
            "strace_works": True,
        },
    }


def test_doctor_json_reflects_unreachable_langfuse(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    _patch_doctor_dependencies(
        monkeypatch,
        tmp_path,
        langfuse_reachable=False,
        linger_enabled=None,
        container_runtime=None,
    )

    result = runner.invoke(cli_mod.app, ["doctor", "--root", str(workspace_root), "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["langfuse"] == {
        "base_url": "http://127.0.0.1:3000",
        "reachable": False,
    }
    assert payload["os_service"]["linger_enabled"] is None
    assert payload["sandbox"]["container_runtime"] is None


def test_doctor_default_human_readable_output_unchanged(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    cfg_dir, data_dir = _patch_doctor_dependencies(
        monkeypatch, tmp_path, langfuse_reachable=False
    )

    result = runner.invoke(cli_mod.app, ["doctor", "--root", str(workspace_root)])

    assert result.exit_code == 0, result.output
    out = result.stdout
    assert f"Agent Hub v{__version__}" in out
    assert f"Config dir : {cfg_dir}" in out
    assert f"Data dir   : {data_dir}" in out
    assert f"Roots      : {workspace_root.resolve()}" in out
    assert "Coding Agent CLIs:" in out
    assert "claude" in out and "FOUND (/usr/local/bin/claude) — 1.0.24" in out
    assert "codex" in out and "not found" in out
    assert "Langfuse   : http://127.0.0.1:3000 (not reachable)" in out
    assert "OS Service : linux-systemd — installed=True, enabled=True, active=False" in out
    assert (
        "Sandbox    : bwrap (platform=linux, bwrap=True, seatbelt=False, "
        "container=docker, strace=True)"
    ) in out
