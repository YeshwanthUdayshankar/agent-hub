from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

DEFAULT_IGNORE_DIRS: list[str] = [
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    "dist",
    "build",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".agent-hub",
    "worktrees",
    ".stfolder",
]

DEFAULT_IGNORE_GLOBS: list[str] = [
    "**/bundles/**",
    "**/.claude/worktrees/**",
    "**/external/**",
]


class HubConfig(BaseModel):
    roots: list[Path] = Field(default_factory=list)
    include_global_dirs: bool = True
    global_dirs: list[Path] = Field(default_factory=list)
    registry_dirs: list[Path] = Field(default_factory=list)
    ignore_dirs: list[str] = Field(default_factory=lambda: list(DEFAULT_IGNORE_DIRS))
    ignore_globs: list[str] = Field(default_factory=lambda: list(DEFAULT_IGNORE_GLOBS))
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".local" / "share" / "agent-hub")
    config_dir: Path = Field(default_factory=lambda: Path.home() / ".config" / "agent-hub")
    host: str = "127.0.0.1"
    port: int = 8765
    max_concurrent_runs: int = 4
    langfuse_base_url: str | None = None
    watch_filesystem: bool = True

    @property
    def db_path(self) -> Path:
        return self.data_dir / "hub.db"

    @property
    def runs_dir(self) -> Path:
        return self.data_dir / "runs"

    @property
    def worktrees_dir(self) -> Path:
        return self.data_dir / "worktrees"

    @property
    def env_profiles_dir(self) -> Path:
        return self.config_dir / "env-profiles"

    @property
    def runners_config_path(self) -> Path:
        return self.config_dir / "runners.yaml"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.worktrees_dir.mkdir(parents=True, exist_ok=True)
        self.config_dir.mkdir(parents=True, exist_ok=True)
        (self.config_dir / "engines").mkdir(parents=True, exist_ok=True)
        self.env_profiles_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.env_profiles_dir, 0o700)
        except OSError:
            pass

    def allowed_write_roots(self) -> list[Path]:
        allowed = [r.resolve() for r in self.roots]
        if self.include_global_dirs:
            allowed.extend(g.resolve() for g in self.global_dirs)
        return allowed


def _default_global_dirs() -> list[Path]:
    home = Path.home()
    return [home / ".agents", home / ".claude", home / ".gemini"]


def load_config(
    roots: list[str | Path] | None = None,
    config_file: str | Path | None = None,
    data_dir: str | Path | None = None,
    config_dir: str | Path | None = None,
    host: str | None = None,
    port: int | None = None,
    include_global_dirs: bool | None = None,
    langfuse_base_url: str | None = None,
    registry_dirs: list[str | Path] | None = None,
    ensure_dirs: bool = True,
) -> HubConfig:
    resolved_config_dir = Path(
        config_dir or os.environ.get("AGENT_HUB_CONFIG_DIR") or (Path.home() / ".config" / "agent-hub")
    ).expanduser()
    resolved_data_dir = Path(
        data_dir or os.environ.get("AGENT_HUB_DATA_DIR") or (Path.home() / ".local" / "share" / "agent-hub")
    ).expanduser()

    cfg_path = Path(
        config_file or os.environ.get("AGENT_HUB_CONFIG") or (resolved_config_dir / "config.yaml")
    ).expanduser()

    raw: dict[str, Any] = {}
    if cfg_path.is_file():
        loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded

    raw_roots = roots if roots is not None else raw.get("roots")
    if not raw_roots:
        env_roots = os.environ.get("AGENT_HUB_ROOTS", "").strip()
        if env_roots:
            raw_roots = [p for p in env_roots.split(os.pathsep) if p.strip()]
        else:
            raw_roots = [Path.cwd()]

    parsed_roots = [Path(p).expanduser().resolve() for p in raw_roots]

    inc_global = (
        include_global_dirs
        if include_global_dirs is not None
        else bool(raw.get("include_global_dirs", True))
    )
    raw_globals = raw.get("global_dirs")
    parsed_globals = (
        [Path(p).expanduser() for p in raw_globals] if raw_globals else _default_global_dirs()
    )

    parsed_registry_dirs: list[Path] = [resolved_config_dir / "engines"]
    if raw.get("registry_dirs"):
        parsed_registry_dirs.extend(Path(p).expanduser() for p in raw["registry_dirs"])
    if registry_dirs:
        parsed_registry_dirs.extend(Path(p).expanduser() for p in registry_dirs)

    lf_url = (
        langfuse_base_url
        or os.environ.get("LANGFUSE_BASE_URL")
        or raw.get("langfuse_base_url")
        or "http://127.0.0.1:3000"
    )

    cfg = HubConfig(
        roots=parsed_roots,
        include_global_dirs=inc_global,
        global_dirs=parsed_globals,
        registry_dirs=parsed_registry_dirs,
        ignore_dirs=list(raw.get("ignore_dirs", DEFAULT_IGNORE_DIRS)),
        ignore_globs=list(raw.get("ignore_globs", DEFAULT_IGNORE_GLOBS)),
        data_dir=resolved_data_dir,
        config_dir=resolved_config_dir,
        host=host or str(raw.get("host", "127.0.0.1")),
        port=int(port or raw.get("port", 8765)),
        max_concurrent_runs=int(raw.get("max_concurrent_runs", 4)),
        langfuse_base_url=lf_url,
        watch_filesystem=bool(raw.get("watch_filesystem", True)),
    )
    if ensure_dirs:
        cfg.ensure_dirs()
    return cfg
