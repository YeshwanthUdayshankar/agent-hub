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
    config_file_path: Path | None = None
    onboarding_completed: bool = True
    roots_managed_in_ui: bool = False
    host: str = "127.0.0.1"
    port: int = 8765
    max_concurrent_runs: int = 4
    langfuse_base_url: str | None = None
    watch_filesystem: bool = True
    monthly_usd_budget: float | None = None
    sandbox_image: str | None = None
    strict_csrf: bool = False

    @property
    def effective_config_path(self) -> Path:
        return self.config_file_path or (self.config_dir / "config.yaml")

    @property
    def needs_onboarding(self) -> bool:
        return (not self.onboarding_completed) or len(self.roots) == 0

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
    def cloned_repos_dir(self) -> Path:
        return self.data_dir / "repos"

    @property
    def env_profiles_dir(self) -> Path:
        return self.config_dir / "env-profiles"

    @property
    def runners_config_path(self) -> Path:
        return self.config_dir / "runners.yaml"

    @property
    def providers_config_path(self) -> Path:
        return self.config_dir / "providers.yaml"

    @property
    def user_engines_dir(self) -> Path:
        return self.config_dir / "engines"

    @property
    def license_path(self) -> Path:
        return self.config_dir / "license.key"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.worktrees_dir.mkdir(parents=True, exist_ok=True)
        self.cloned_repos_dir.mkdir(parents=True, exist_ok=True)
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


def save_config(cfg: HubConfig) -> Path:
    """Persist workspace roots and user preferences to config.yaml cleanly."""
    target = cfg.effective_config_path
    target.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if target.is_file():
        try:
            loaded = yaml.safe_load(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, yaml.YAMLError):
            existing = {}

    existing["roots"] = [str(r.expanduser().resolve()) for r in cfg.roots]
    existing["include_global_dirs"] = bool(cfg.include_global_dirs)
    existing["onboarding_completed"] = bool(cfg.onboarding_completed)
    existing["roots_managed_in_ui"] = bool(cfg.roots_managed_in_ui)
    existing.setdefault("host", cfg.host)
    existing.setdefault("port", cfg.port)
    existing.setdefault("max_concurrent_runs", cfg.max_concurrent_runs)
    if cfg.langfuse_base_url:
        existing.setdefault("langfuse_base_url", cfg.langfuse_base_url)
    existing.setdefault("watch_filesystem", cfg.watch_filesystem)
    if cfg.monthly_usd_budget is not None:
        existing["monthly_usd_budget"] = float(cfg.monthly_usd_budget)
    elif "monthly_usd_budget" in existing:
        existing.pop("monthly_usd_budget", None)
    if cfg.sandbox_image:
        existing["sandbox_image"] = cfg.sandbox_image
    elif "sandbox_image" in existing:
        existing.pop("sandbox_image", None)

    target.write_text(yaml.safe_dump(existing, sort_keys=False), encoding="utf-8")
    return target


def suggest_workspace_dirs(existing_roots: list[Path]) -> list[str]:
    """Suggest common existing local project directories not already monitored."""
    home = Path.home()
    candidates = [
        home / "projects",
        home / "Projects",
        home / "code",
        home / "Code",
        home / "dev",
        home / "Dev",
        home / "workspace",
        home / "workspaces",
        home / "repos",
        home / "src",
        home / "work",
        Path.cwd(),
    ]
    existing_resolved = {r.expanduser().resolve() for r in existing_roots}
    suggestions: list[str] = []
    seen: set[Path] = set()
    for c in candidates:
        try:
            resolved = c.expanduser().resolve()
        except OSError:
            continue
        if resolved in existing_resolved or resolved in seen or resolved == home.resolve():
            continue
        if resolved.is_dir():
            seen.add(resolved)
            suggestions.append(str(resolved))
    return suggestions[:8]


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
    prefer_saved_roots: bool = False,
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
    config_existed = False
    if cfg_path.is_file():
        config_existed = True
        loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded

    saved_ui_roots = bool(raw.get("roots_managed_in_ui", False)) and isinstance(raw.get("roots"), list)
    env_roots_raw = os.environ.get("AGENT_HUB_ROOTS", "").strip()
    explicit_roots_supplied = bool(roots) or bool(env_roots_raw) or (config_existed and isinstance(raw.get("roots"), list) and len(raw.get("roots", [])) > 0)

    if prefer_saved_roots and saved_ui_roots:
        raw_roots = raw.get("roots")
    elif roots is not None:
        raw_roots = roots
    elif raw.get("roots") is not None:
        raw_roots = raw.get("roots")
    elif env_roots_raw:
        raw_roots = [p for p in env_roots_raw.split(os.pathsep) if p.strip()]
    else:
        raw_roots = [Path.cwd()]

    parsed_roots: list[Path] = []
    seen_roots: set[Path] = set()
    for p in raw_roots or []:
        rp = Path(p).expanduser().resolve()
        if rp not in seen_roots:
            seen_roots.add(rp)
            parsed_roots.append(rp)

    if "onboarding_completed" in raw:
        onboarding_completed = bool(raw["onboarding_completed"])
    else:
        onboarding_completed = explicit_roots_supplied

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
        config_file_path=cfg_path,
        onboarding_completed=onboarding_completed,
        roots_managed_in_ui=bool(raw.get("roots_managed_in_ui", False)),
        host=host or str(raw.get("host", "127.0.0.1")),
        port=int(port or raw.get("port", 8765)),
        max_concurrent_runs=int(raw.get("max_concurrent_runs", 4)),
        langfuse_base_url=lf_url,
        watch_filesystem=bool(raw.get("watch_filesystem", True)),
        monthly_usd_budget=(
            float(raw["monthly_usd_budget"])
            if raw.get("monthly_usd_budget") is not None
            else None
        ),
        sandbox_image=(
            os.environ.get("AGENT_HUB_SANDBOX_IMAGE", "").strip()
            or (str(raw["sandbox_image"]).strip() if raw.get("sandbox_image") else None)
            or None
        ),
        strict_csrf=(
            os.environ.get("AGENT_HUB_STRICT_CSRF", "").strip().lower() in ("1", "true", "yes")
            or bool(raw.get("strict_csrf", False))
        ),
    )
    if ensure_dirs:
        cfg.ensure_dirs()
    return cfg
