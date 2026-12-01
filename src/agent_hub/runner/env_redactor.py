from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import quote

import httpx

from agent_hub.config import HubConfig
from agent_hub.models import EnvProfileSummary

SECRET_KEY_HINT_RE = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|AUTH|CREDENTIAL|PRIVATE|BEARER)", re.IGNORECASE
)

TOKEN_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bsk-lf-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bpk-lf-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}"),
]


def parse_dotenv(path: Path) -> dict[str, str]:
    """Parse a .env file into key/value pairs without executing code."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if not key:
                continue
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            values[key] = val
    except OSError:
        return {}
    return values


def list_env_profiles(config: HubConfig) -> list[EnvProfileSummary]:
    profiles: list[EnvProfileSummary] = []
    if not config.env_profiles_dir.is_dir():
        return profiles
    for f in sorted(config.env_profiles_dir.glob("*.env")):
        parsed = parse_dotenv(f)
        profiles.append(
            EnvProfileSummary(name=f.stem, path=str(f), keys=sorted(parsed.keys()))
        )
    return profiles


class SecretRedactor:
    def __init__(self, secret_values: list[str] | None = None) -> None:
        # Only redact exact values of length >= 6 to avoid clobbering short strings like "1" or "true"
        unique = sorted(
            {v for v in (secret_values or []) if v and len(v) >= 6},
            key=len,
            reverse=True,
        )
        self._literals = unique

    def redact(self, text: str) -> str:
        if not text:
            return text
        out = text
        for literal in self._literals:
            if literal in out:
                out = out.replace(literal, "[REDACTED]")
        for pat in TOKEN_PATTERNS:
            if pat.groups >= 1:
                out = pat.sub(r"\1[REDACTED]", out)
            else:
                out = pat.sub("[REDACTED]", out)
        return out


def build_run_env(
    config: HubConfig,
    *,
    run_id: str,
    engine_cwd: Path | None = None,
    target_path: Path | None = None,
    artifact_dir: Path | None = None,
    load_engine_dotenv: bool = False,
    load_target_dotenv: bool = False,
    env_profile: str | None = None,
) -> tuple[dict[str, str], SecretRedactor]:
    """Assemble child process environment and corresponding secret redactor."""
    env = dict(os.environ)
    secret_values: list[str] = []

    # Collect existing secret-like shell values so accidental printing is redacted
    for k, v in env.items():
        if SECRET_KEY_HINT_RE.search(k) and len(v) >= 8:
            secret_values.append(v)

    def _merge_dotenv(path: Path) -> None:
        loaded = parse_dotenv(path)
        for k, v in loaded.items():
            env[k] = v
            if SECRET_KEY_HINT_RE.search(k) or len(v) >= 12:
                secret_values.append(v)

    if load_engine_dotenv and engine_cwd is not None:
        _merge_dotenv(engine_cwd / ".env")
    if load_target_dotenv and target_path is not None:
        _merge_dotenv(target_path / ".env")
    if env_profile:
        safe_name = Path(env_profile).name
        if safe_name != env_profile or "/" in env_profile or ".." in env_profile:
            raise ValueError(f"Invalid env profile name: {env_profile}")
        prof_path = config.env_profiles_dir / f"{safe_name}.env"
        if not prof_path.is_file():
            raise FileNotFoundError(f"Env profile not found: {env_profile}")
        _merge_dotenv(prof_path)

    env["AGENT_HUB_RUN_ID"] = run_id
    env["AGENT_HUB_SESSION_ID"] = f"agent-hub-{run_id}"
    if artifact_dir is not None:
        env["AGENT_HUB_ARTIFACT_DIR"] = str(artifact_dir)
    # Ensure Python CLI engines flush stdout/stderr immediately when piped
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if config.langfuse_base_url and "LANGFUSE_BASE_URL" not in env:
        env["LANGFUSE_BASE_URL"] = config.langfuse_base_url

    return env, SecretRedactor(secret_values)


def collect_explicit_env_keys(
    config: HubConfig,
    *,
    engine_cwd: Path | None = None,
    target_path: Path | None = None,
    load_engine_dotenv: bool = False,
    load_target_dotenv: bool = False,
    env_profile: str | None = None,
) -> set[str]:
    """Return env variable names explicitly loaded via .env files or named env profiles."""
    keys: set[str] = set()
    if load_engine_dotenv and engine_cwd is not None:
        keys.update(parse_dotenv(engine_cwd / ".env").keys())
    if load_target_dotenv and target_path is not None:
        keys.update(parse_dotenv(target_path / ".env").keys())
    if env_profile:
        safe_name = Path(env_profile).name
        if safe_name == env_profile and "/" not in env_profile and ".." not in env_profile:
            prof_path = config.env_profiles_dir / f"{safe_name}.env"
            keys.update(parse_dotenv(prof_path).keys())
    return keys


async def check_langfuse_reachable(base_url: str | None) -> bool:
    if not base_url:
        return False
    url = base_url.rstrip("/") + "/api/public/health"
    try:
        async with httpx.AsyncClient(timeout=1.2) as client:
            resp = await client.get(url)
            return resp.status_code == 200
    except Exception:
        return False


def build_langfuse_session_url(base_url: str | None, run_id: str) -> str | None:
    if not base_url:
        return None
    session_id = quote(f"agent-hub-{run_id}", safe="")
    return f"{base_url.rstrip('/')}/?sessionId={session_id}"
