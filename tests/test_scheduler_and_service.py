from __future__ import annotations

import asyncio
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent_hub.config import load_config
from agent_hub.scheduler import CronSchedule
from agent_hub.server import create_app
from agent_hub.service import render_launchd_plist, render_systemd_unit


def _make_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(path), check=True)
    (path / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(path), check=True)


def test_cron_schedule_parsing_and_next_after() -> None:
    base = datetime(2026, 11, 27, 8, 10, tzinfo=UTC)  # Friday

    c1 = CronSchedule("*/15 * * * *")
    assert c1.next_after(base) == datetime(2026, 11, 27, 8, 15, tzinfo=UTC)

    c2 = CronSchedule("0 9 * * 1-5")
    assert c2.next_after(base) == datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
    # After Friday 09:00 -> jumps to Monday 09:00
    assert c2.next_after(datetime(2026, 11, 27, 9, 0, tzinfo=UTC)) == datetime(
        2026, 11, 30, 9, 0, tzinfo=UTC
    )

    c3 = CronSchedule("@daily")
    assert c3.next_after(base) == datetime(2026, 11, 28, 0, 0, tzinfo=UTC)

    c4 = CronSchedule("0 12 * * 7")  # Sunday via 7
    nxt = c4.next_after(base)
    assert nxt.weekday() == 6 and nxt.hour == 12 and nxt.minute == 0

    with pytest.raises(ValueError):
        CronSchedule("invalid cron")
    with pytest.raises(ValueError):
        CronSchedule("99 * * * *")


def test_service_unit_rendering(tmp_path: Path) -> None:
    cfg = load_config(
        roots=[tmp_path],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        host="127.0.0.1",
        port=8765,
        include_global_dirs=False,
    )
    systemd_text = render_systemd_unit(cfg, no_watch=True)
    assert "[Service]" in systemd_text
    assert "WantedBy=default.target" in systemd_text
    assert "Restart=on-failure" in systemd_text
    assert "--root" in systemd_text
    assert "--no-watch" in systemd_text

    plist_text = render_launchd_plist(cfg)
    assert "<key>RunAtLoad</key>" in plist_text
    assert "<key>KeepAlive</key>" in plist_text
    assert "com.agent-hub.server" in plist_text


@pytest.mark.asyncio
async def test_scheduler_api_and_automatic_tick_execution(tmp_path: Path) -> None:
    ws = tmp_path / "projects"
    eng_repo = ws / "sched-engine"
    _make_git_repo(eng_repo)
    (eng_repo / "ping.py").write_text("print('SCHEDULED_PING_OK')\n", encoding="utf-8")
    (eng_repo / "agent-hub.yaml").write_text(
        f"""
schema_version: 1
engines:
  - id: ping-engine
    name: Ping Engine
    cwd: "{{{{engine_repo}}}}"
    command: ["{sys.executable}", "ping.py"]
    execution:
      mode: stream
      default_isolation: direct
""",
        encoding="utf-8",
    )

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False

    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            token = (await client.get("/api/session")).json()["csrf_token"]
            headers = {"Origin": "http://127.0.0.1:8765", "X-Agent-Hub-Token": token}

            # Preview valid & invalid cron
            prev_ok = await client.post(
                "/api/schedules/preview", headers=headers, json={"cron_expr": "0 9 * * *"}
            )
            assert prev_ok.status_code == 200 and len(prev_ok.json()["upcoming"]) == 3
            prev_bad = await client.post(
                "/api/schedules/preview", headers=headers, json={"cron_expr": "bad"}
            )
            assert prev_bad.status_code == 400

            repos = (await client.get("/api/repos")).json()
            assets = (await client.get("/api/assets?kind=cli-engine")).json()

            # Creating a schedule without template_id must fail validation
            missing_tpl = await client.post(
                "/api/schedules",
                headers=headers,
                json={"name": "No Template", "cron_expr": "@hourly"},
            )
            assert missing_tpl.status_code == 422

            # Create template first, then create schedule bound to it
            tpl = (
                await client.post(
                    "/api/templates",
                    headers=headers,
                    json={
                        "name": "Ping Template",
                        "asset_id": assets[0]["id"],
                        "adapter": "cli-engine",
                        "target_repo_id": repos[0]["id"],
                        "isolation_mode": "direct",
                    },
                )
            ).json()

            create_resp = await client.post(
                "/api/schedules",
                headers=headers,
                json={
                    "name": "Hourly Ping",
                    "cron_expr": "@hourly",
                    "enabled": True,
                    "template_id": tpl["id"],
                },
            )
            assert create_resp.status_code == 200
            sched = create_resp.json()
            sched_id = sched["id"]
            assert sched["enabled"] is True and sched["next_run_at"] is not None
            assert sched["template_id"] == tpl["id"]

            # Cannot delete template while schedule still references it
            blocked_del = await client.delete(f"/api/templates/{tpl['id']}", headers=headers)
            assert blocked_del.status_code == 409

            # Simulate time advancing past next_run_at and trigger tick_once
            due_future = datetime.fromisoformat(sched["next_run_at"]) + timedelta(seconds=10)
            launched = await app.state.scheduler.tick_once(now=due_future)
            assert len(launched) == 1
            run_id = launched[0].id

            for _ in range(50):
                r = await app.state.db.get_run(run_id)
                if r and r.status in ("succeeded", "failed"):
                    break
                await asyncio.sleep(0.05)

            r = await app.state.db.get_run(run_id)
            assert r is not None and r.status == "succeeded"
            assert "SCHEDULED_PING_OK" in Path(r.log_path).read_text(encoding="utf-8")

            updated = await app.state.db.get_schedule(sched_id)
            assert updated is not None and updated.run_count == 1 and updated.last_run_id == run_id

            # Toggle pause -> tick_once must NOT launch
            toggled = (await client.post(f"/api/schedules/{sched_id}/toggle", headers=headers)).json()
            assert toggled["enabled"] is False
            assert await app.state.scheduler.tick_once(now=due_future + timedelta(hours=2)) == []

            # Run Now works even when paused
            manual = (await client.post(f"/api/schedules/{sched_id}/run-now", headers=headers)).json()
            assert manual["id"] != run_id

            # Delete schedule
            del_resp = await client.delete(f"/api/schedules/{sched_id}", headers=headers)
            assert del_resp.status_code == 200
            assert (await client.get("/api/schedules")).json() == []


@pytest.mark.asyncio
async def test_templates_crud_run_and_linked_schedule_propagation(tmp_path: Path) -> None:
    ws = tmp_path / "projects"
    eng_repo = ws / "param-engine"
    _make_git_repo(eng_repo)
    (eng_repo / "echo_flag.py").write_text(
        "import sys\nprint('FLAG=' + sys.argv[1])\n", encoding="utf-8"
    )
    (eng_repo / "agent-hub.yaml").write_text(
        f"""
schema_version: 1
engines:
  - id: flag-engine
    name: Flag Engine
    cwd: "{{{{engine_repo}}}}"
    command: ["{sys.executable}", "echo_flag.py", "{{{{inputs.tag}}}}"]
    execution:
      mode: stream
      default_isolation: direct
    inputs:
      tag:
        type: string
        default: v1
        required: true
""",
        encoding="utf-8",
    )

    cfg = load_config(
        roots=[ws],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "cfg",
        include_global_dirs=False,
    )
    cfg.watch_filesystem = False

    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            token = (await client.get("/api/session")).json()["csrf_token"]
            headers = {"Origin": "http://127.0.0.1:8765", "X-Agent-Hub-Token": token}
            repos = (await client.get("/api/repos")).json()
            assets = (await client.get("/api/assets?kind=cli-engine")).json()

            # 1. Create a reusable template
            tpl_resp = await client.post(
                "/api/templates",
                headers=headers,
                json={
                    "name": "Nightly Flag Preset",
                    "description": "Runs Flag Engine with preset tag",
                    "asset_id": assets[0]["id"],
                    "adapter": "cli-engine",
                    "target_repo_id": repos[0]["id"],
                    "inputs": {"tag": "preset-alpha"},
                    "isolation_mode": "direct",
                },
            )
            assert tpl_resp.status_code == 200
            tpl = tpl_resp.json()

            # 2. Run template directly via POST /api/templates/{id}/run
            run_resp = await client.post(f"/api/templates/{tpl['id']}/run", headers=headers, json={})
            assert run_resp.status_code == 200
            run1_id = run_resp.json()["id"]
            for _ in range(50):
                r = await app.state.db.get_run(run1_id)
                if r and r.status in ("succeeded", "failed"):
                    break
                await asyncio.sleep(0.05)
            assert "FLAG=preset-alpha" in Path((await app.state.db.get_run(run1_id)).log_path).read_text(encoding="utf-8")

            # 3. Create a schedule bound to template_id
            sch_resp = await client.post(
                "/api/schedules",
                headers=headers,
                json={
                    "name": "Daily Preset Schedule",
                    "cron_expr": "0 9 * * *",
                    "enabled": True,
                    "template_id": tpl["id"],
                },
            )
            assert sch_resp.status_code == 200
            sched = sch_resp.json()
            assert sched["template_id"] == tpl["id"]

            # 4. Update template parameter -> linked schedule automatically uses updated param!
            upd = await client.put(
                f"/api/templates/{tpl['id']}",
                headers=headers,
                json={"inputs": {"tag": "preset-beta"}},
            )
            assert upd.status_code == 200
            await app.state.db.update_schedule(sched["id"], inputs={})

            run2 = (await client.post(f"/api/schedules/{sched['id']}/run-now", headers=headers)).json()
            for _ in range(50):
                r = await app.state.db.get_run(run2["id"])
                if r and r.status in ("succeeded", "failed"):
                    break
                await asyncio.sleep(0.05)
            assert "FLAG=preset-beta" in Path((await app.state.db.get_run(run2["id"])).log_path).read_text(encoding="utf-8")

            # Delete schedule first, then template deletion succeeds
            assert (await client.delete(f"/api/schedules/{sched['id']}", headers=headers)).status_code == 200
            assert (await client.delete(f"/api/templates/{tpl['id']}", headers=headers)).status_code == 200
