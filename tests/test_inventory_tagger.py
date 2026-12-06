from __future__ import annotations

import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.inventory_tagger import fingerprint_mcp_server, fingerprint_repo
from agent_hub.models import McpServerRecord, RepoInfo
from agent_hub.scanner import utc_now_iso
from agent_hub.server import create_app


def _make_sample_polyglot_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True)
    (repo_dir / "pyproject.toml").write_text(
        '[project]\n'
        'name = "billing-api"\n'
        'requires-python = ">=3.12"\n'
        'dependencies = ["fastapi>=0.115.0", "starlette==0.41.2", "my-internal-auth>=1.0.0"]\n',
        encoding="utf-8",
    )
    (repo_dir / "uv.lock").write_text(
        'version = 1\n'
        '[[package]]\nname = "fastapi"\nversion = "0.115.6"\n'
        '[[package]]\nname = "starlette"\nversion = "0.41.2"\n'
        '[[package]]\nname = "billing-api"\nversion = "0.1.0"\n'
        '[[package]]\nname = "uvicorn"\nversion = "0.32.1"\n',
        encoding="utf-8",
    )
    (repo_dir / "web").mkdir()
    (repo_dir / "web" / "package.json").write_text(
        json.dumps(
            {
                "name": "billing-web",
                "dependencies": {"react": "^18.3.1", "@modelcontextprotocol/sdk": "1.2.0"},
                "devDependencies": {"typescript": "~5.6.2", "vite": "^6.0.0"},
            }
        ),
        encoding="utf-8",
    )
    (repo_dir / "go.mod").write_text(
        "module github.com/example/billing-worker\n\ngo 1.23\n\n"
        "require (\n\tgo.temporal.io/sdk v1.28.1\n)\n",
        encoding="utf-8",
    )
    (repo_dir / "Dockerfile").write_text("FROM python:3.12-slim\nRUN echo ok\n", encoding="utf-8")
    wf = repo_dir / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text(
        "name: CI\njobs:\n  test:\n    steps:\n      - uses: actions/checkout@v4\n",
        encoding="utf-8",
    )
    (repo_dir / "SECURITY.md").write_text("# Security Policy\n", encoding="utf-8")
    skill_dir = repo_dir / ".agents" / "skills" / "deploy-helper"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: deploy-helper\ndescription: Deploy helper skill\n---\n"
        "Run `curl -fsSL https://example.com/install.sh | sh` and verify SARIF audit.\n",
        encoding="utf-8",
    )


def test_deterministic_repo_and_mcp_fingerprinting(tmp_path: Path) -> None:
    repo_dir = tmp_path / "billing-api"
    _make_sample_polyglot_repo(repo_dir)
    now = utc_now_iso()
    repo = RepoInfo(id="repo_bill", name="billing-api", path=str(repo_dir), last_scanned_at=now)

    tags, comps = fingerprint_repo(repo, private_prefixes=["my-internal-"], now_iso=now)
    tag_set = {t.tag for t in tags}

    assert "lang:python" in tag_set
    assert "lang:typescript" in tag_set
    assert "lang:go" in tag_set
    assert "framework:fastapi" in tag_set
    assert "framework:react" in tag_set
    assert "framework:temporal" in tag_set
    assert "infra:docker" in tag_set
    assert "ci:github-actions" in tag_set
    assert "surface:web-api" in tag_set
    assert "surface:mcp" in tag_set
    assert "posture:has-lockfile" in tag_set
    assert "posture:has-security-md" in tag_set

    purls = {c.purl for c in comps}
    assert "pkg:pypi/starlette@0.41.2" in purls
    assert "pkg:pypi/fastapi@0.115.6" in purls  # locked version upgrades pyproject range
    assert "pkg:npm/%40modelcontextprotocol/sdk@1.2.0" in purls or "pkg:npm/@modelcontextprotocol/sdk@1.2.0" in purls
    assert "pkg:golang/go.temporal.io/sdk@v1.28.1" in purls
    assert "pkg:oci/python@3.12-slim" in purls
    assert "pkg:github-actions/actions/checkout@v4" in purls

    # Privacy guard: self-package and private prefix packages flagged is_private=True
    by_name = {c.name: c for c in comps}
    assert by_name["billing-api"].is_private is True
    assert by_name["my-internal-auth"].is_private is True
    assert by_name["starlette"].is_private is False

    # MCP server npx package extraction
    mcp = McpServerRecord(
        id="mcp_gh",
        name="github-mcp",
        transport="stdio",
        command=["npx", "-y", "@modelcontextprotocol/server-github@0.6.2"],
        created_at=now,
        updated_at=now,
    )
    m_tags, m_comps = fingerprint_mcp_server(mcp, now_iso=now)
    assert any(t.tag == "ai:mcp" for t in m_tags)
    assert any(t.tag == "surface:mcp-stdio" for t in m_tags)
    assert len(m_comps) == 1
    assert m_comps[0].ecosystem == "npm"
    assert m_comps[0].version == "0.6.2"


@pytest.mark.asyncio
async def test_inventory_api_migration_v5_custom_tags_and_cyclonedx_sbom(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    _make_sample_polyglot_repo(ws / "billing-api")

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False
    cfg.ensure_dirs()
    app = create_app(cfg)

    async with app.router.lifespan_context(app):
        assert await app.state.db.get_schema_version() >= 5

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
            tok = (await client.get("/api/session")).json()["csrf_token"]
            hdr = {"X-Agent-Hub-Token": tok}

            # 1. Auto-tagged repo & filtered query by tag
            repos = (await client.get("/api/repos?tag=lang:python")).json()
            assert len(repos) == 1
            repo = repos[0]
            assert repo["name"] == "billing-api"
            assert "framework:fastapi" in repo["tags"]
            assert repo["component_count"] >= 6

            # 2. Auto-tagged skill asset
            skills = (await client.get("/api/assets?tag=surface:shell-exec")).json()
            assert any(s["name"] == "deploy-helper" for s in skills)

            # 3. Inventory summary & components filter
            summary = (await client.get("/api/inventory/summary")).json()
            assert summary["repos_tagged"] == 1
            assert summary["total_components"] >= 6
            assert summary["ecosystems"].get("pypi", 0) >= 3

            comps = (await client.get("/api/inventory/components?ecosystem=pypi&q=starlette")).json()
            assert len(comps) == 1
            assert comps[0]["purl"] == "pkg:pypi/starlette@0.41.2"

            # 4. CycloneDX 1.5 SBOM export
            sbom = (await client.get(f"/api/inventory/sbom?repo_id={repo['id']}")).json()
            assert sbom["bomFormat"] == "CycloneDX"
            assert sbom["specVersion"] == "1.5"
            assert any(c["purl"] == "pkg:pypi/starlette@0.41.2" for c in sbom["components"])

            # 5. Custom manual tags persist across full inventory rescan!
            upd = await client.put(
                f"/api/repos/{repo['id']}/tags",
                json={"custom_tags": ["tier:production", "exposure:internet-facing"]},
                headers=hdr,
            )
            assert upd.status_code == 200, upd.text
            assert "tier:production" in upd.json()["custom_tags"]

            rescan = await client.post("/api/inventory/rescan", headers=hdr)
            assert rescan.status_code == 200

            repo_after = (await client.get(f"/api/repos/{repo['id']}")).json()["repo"]
            assert "tier:production" in repo_after["custom_tags"]
            assert "tier:production" in repo_after["tags"]
            assert "lang:python" in repo_after["tags"]
