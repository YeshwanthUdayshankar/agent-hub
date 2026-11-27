from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agent_hub.config import load_config
from agent_hub.db import HubDatabase
from agent_hub.linker import (
    SecurityError,
    attach_asset,
    bootstrap_repo,
    ensure_within_roots,
    remove_link,
    sync_link,
    update_asset_content,
)
from agent_hub.models import AttachAssetRequest, BootstrapRepoRequest
from agent_hub.scanner import scan_workspace


def _make_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(path), check=True)
    (path / "README.md").write_text(f"# {path.name}\n\nSample repo description.\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(path), check=True)


@pytest.mark.asyncio
async def test_scan_discovers_all_asset_types_and_ignores_noise(tmp_path: Path) -> None:
    ws = tmp_path / "projects"
    ws.mkdir()

    # Repo A: skill pack + .claude/agents + AGENTS.md + noisy bundles/
    repo_a = ws / "repo-a"
    _make_git_repo(repo_a)
    (repo_a / "pyproject.toml").write_text('[project]\nname="repo-a"\n', encoding="utf-8")
    (repo_a / "AGENTS.md").write_text("# Repo A Rules\n\nAlways run pytest.\n", encoding="utf-8")

    # Depth-1 skill pack
    pack_skill = repo_a / "my-pack-skill"
    pack_skill.mkdir()
    (pack_skill / "SKILL.md").write_text(
        "---\nname: pack-skill\ndescription: Pack skill desc\n---\n\n# Pack Skill\n",
        encoding="utf-8",
    )

    # .claude/agents subagent
    agents_dir = repo_a / ".claude" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "reviewer.md").write_text(
        "---\nname: code-reviewer\ndescription: Reviews code\ntools: Read, Grep\n---\n\nReview carefully.\n",
        encoding="utf-8",
    )

    # Noisy bundles/ folder that must be ignored
    noisy = repo_a / "bundles" / "exp1" / "skills" / "ignored-skill"
    noisy.mkdir(parents=True)
    (noisy / "SKILL.md").write_text("---\nname: ignored\n---\n", encoding="utf-8")

    # Repo-local CLI engine manifest
    (repo_a / "agent-hub.yaml").write_text(
        """
schema_version: 1
engines:
  - id: echo-check
    name: Echo Check
    description: Prints target path
    cwd: "{{engine_repo}}"
    command: ["python3", "-c", "print('ok')"]
""",
        encoding="utf-8",
    )

    # Global dir
    global_agents = tmp_path / "global_agents"
    g_skill = global_agents / "skills" / "global-helper"
    g_skill.mkdir(parents=True)
    (g_skill / "SKILL.md").write_text(
        "---\nname: global-helper\ndescription: Global helper\n---\n", encoding="utf-8"
    )

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=True,
    )
    cfg.global_dirs = [global_agents]

    repos, assets = scan_workspace(cfg)
    assert len(repos) == 1
    assert repos[0].name == "repo-a"
    assert "Python" in repos[0].stack

    by_name = {a.name: a for a in assets}
    assert "pack-skill" in by_name and by_name["pack-skill"].kind == "skill"
    assert "code-reviewer" in by_name and by_name["code-reviewer"].kind == "subagent"
    assert "AGENTS.md" in by_name and by_name["AGENTS.md"].kind == "instruction"
    assert "Echo Check" in by_name and by_name["Echo Check"].kind == "cli-engine"
    assert "global-helper" in by_name and by_name["global-helper"].scope == "global"
    assert "ignored" not in by_name


@pytest.mark.asyncio
async def test_symlink_copy_drift_sync_and_bootstrap(tmp_path: Path) -> None:
    ws = tmp_path / "projects"
    repo_a = ws / "repo-a"
    repo_b = ws / "repo-b"
    _make_git_repo(repo_a)
    _make_git_repo(repo_b)

    skill_dir = repo_a / "skills" / "sec-check"
    skill_dir.mkdir(parents=True)
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text("---\nname: sec-check\ndescription: Security check\n---\n\nInitial v1\n", encoding="utf-8")

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    db = HubDatabase(cfg.db_path)
    await db.connect()

    try:
        repos, assets = scan_workspace(cfg)
        await db.replace_catalog(repos, assets)

        repo_b_info = next(r for r in repos if r.name == "repo-b")
        skill = next(a for a in assets if a.name == "sec-check")

        # 1. Copy/Pin attach into repo-b (.agents)
        links = await attach_asset(
            cfg,
            db,
            skill,
            AttachAssetRequest(
                target_repo_ids=[repo_b_info.id],
                mode="copy",
                convention="agents",
            ),
        )
        assert len(links) == 1
        copied_path = Path(links[0].target_path)
        assert copied_path.is_dir() and not copied_path.is_symlink()

        # 2. Modify canonical source -> drift should become source_updated
        update_asset_content(
            cfg,
            skill,
            "---\nname: sec-check\ndescription: Security check\n---\n\nUpdated v2\n",
        )
        repos, assets = scan_workspace(cfg)
        await db.replace_catalog(repos, assets)
        listed = await db.list_assets(repo_id=repo_b_info.id, kind="skill")
        assert len(listed) == 1
        assert listed[0].drift_status == "source_updated"

        # 3. Sync link -> drift returns to in_sync and content updated
        await sync_link(cfg, db, links[0].id)
        assert "Updated v2" in (copied_path / "SKILL.md").read_text(encoding="utf-8")
        repos, assets = scan_workspace(cfg)
        await db.replace_catalog(repos, assets)
        listed = await db.list_assets(repo_id=repo_b_info.id, kind="skill")
        assert listed[0].drift_status == "in_sync"

        # 4. Remove link cleanly without touching source
        await remove_link(cfg, db, links[0].id)
        assert not copied_path.exists()
        assert skill_md.is_file()

        # 5. Bootstrap new repo with symlinked skill
        new_repo_dir = await bootstrap_repo(
            cfg,
            db,
            BootstrapRepoRequest(
                name="brand-new-app",
                template="python-uv",
                init_git=True,
                attach_asset_ids=[skill.id],
                attach_mode="symlink",
                attach_convention="both",
            ),
        )
        assert (new_repo_dir / "pyproject.toml").is_file()
        assert (new_repo_dir / "AGENTS.md").is_file()
        assert (new_repo_dir / ".agents" / "skills" / "sec-check").is_symlink()
        assert (new_repo_dir / ".claude" / "skills" / "sec-check").is_symlink()

        # 6. Path traversal rejection
        with pytest.raises(SecurityError):
            ensure_within_roots(ws / ".." / "outside", [ws])

        # 7. Invalid YAML frontmatter rejected
        with pytest.raises(ValueError):
            update_asset_content(cfg, skill, "---\nname: broken\nno closing fence")
    finally:
        await db.close()


def test_auto_detect_cli_engines_from_pyproject_and_package_json(tmp_path: Path) -> None:
    ws = tmp_path / "projects"

    # Python CLI repo with installed .venv/bin script exposing Rich-style subcommands
    py_repo = ws / "sec-tool"
    _make_git_repo(py_repo)
    (py_repo / "pyproject.toml").write_text(
        '[project]\nname = "sec-tool"\ndescription = "Auto security tool"\n'
        '[project.scripts]\nsec-tool = "sec_tool.cli:app"\nsec-mcp-server = "sec_tool.mcp:main"\n',
        encoding="utf-8",
    )
    bin_dir = py_repo / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    cli_bin = bin_dir / "sec-tool"
    cli_bin.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "if len(sys.argv) >= 2 and sys.argv[1] == 'scan':\n"
        "    print('╭─ Arguments ──────────────────────────────╮')\n"
        "    print('│ *  repo  <dir>  Target repo [required]   │')\n"
        "    print('╰──────────────────────────────────────────╯')\n"
        "    print('╭─ Options ────────────────────────────────╮')\n"
        "    print('│ *  --probe  <path>  Probe spec [required]│')\n"
        "    print('│    --out    <path>  Output dir           │')\n"
        "    print('╰──────────────────────────────────────────╯')\n"
        "elif len(sys.argv) >= 2 and sys.argv[1] == 'review':\n"
        "    print('Interactive terminal UI for reviewing findings')\n"
        "    print('╭─ Options ────────────────────────────────╮')\n"
        "    print('│ *  --reviewer -r <str> Reviewer [required]│')\n"
        "    print('╰──────────────────────────────────────────╯')\n"
        "else:\n"
        "    print('╭─ Commands ───────────────────────────╮')\n"
        "    print('│ scan    Scan a repository for bugs.  │')\n"
        "    print('│ review  Interactive terminal UI.     │')\n"
        "    print('│ mcp     Start stdio MCP server.      │')\n"
        "    print('╰──────────────────────────────────────╯')\n",
        encoding="utf-8",
    )
    cli_bin.chmod(0o755)

    # Node CLI repo with package.json "bin"
    node_repo = ws / "node-auditor"
    _make_git_repo(node_repo)
    (node_repo / "cli.js").write_text("console.log('ok');\n", encoding="utf-8")
    (node_repo / "package.json").write_text(
        '{"name": "node-auditor", "description": "Node audit CLI", "bin": {"node-audit": "cli.js"}}\n',
        encoding="utf-8",
    )

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    _, assets = scan_workspace(cfg)
    engines = {a.name: a for a in assets if a.kind == "cli-engine"}

    assert "sec-tool scan" in engines
    assert "sec-tool review" in engines
    assert "node-audit" in engines
    # MCP server scripts and mcp subcommands must be excluded
    assert all("mcp" not in name.lower() for name in engines)

    scan_meta = engines["sec-tool scan"].metadata
    assert scan_meta["auto_detected"] is True
    assert "--out" in scan_meta["command"]
    assert "--probe" in scan_meta["command"]
    assert "target_repo" in scan_meta["inputs"]
    assert scan_meta["inputs"]["probe"]["required"] is True
    assert scan_meta["inputs"]["probe"]["type"] == "path"

    review_meta = engines["sec-tool review"].metadata
    assert review_meta["execution"]["mode"] == "pty"
    assert "--reviewer" in review_meta["command"]
    assert review_meta["inputs"]["reviewer"]["required"] is True
