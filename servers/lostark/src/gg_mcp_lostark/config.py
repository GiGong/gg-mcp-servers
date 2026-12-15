"""Configuration loading.

The API key is read only from .env or the environment and is never logged.
The MCP, auth and logging settings come from mcp_common.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from mcp_common import ConfigError, ServerSettings, load_env, load_server_settings, resolve_path

__all__ = ["ConfigError", "Settings", "load_settings"]

# servers/<name>/src/gg_mcp_lostark/config.py -> servers/<name>
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Official endpoint and quota, from the developer portal's getting-started page.
API_BASE_URL = "https://developer-lostark.game.onstove.com"
API_MAX_PER_MINUTE = 100


def _expand(value: str) -> Path:
    return resolve_path(value, PROJECT_ROOT)


@dataclass(frozen=True)
class Settings(ServerSettings):
    # --- Lost Ark API ---
    api_key: str
    rate_limit_per_min: int
    timeout: float
    max_wait_sec: float

    # --- local data ---
    data_dir: Path
    rankers_file: Path
    snapshot_db: Path
    collect_rate_limit_per_min: int
    collect_reserve: int

    def masked_api_key(self) -> str:
        """Every JWT starts with the same header bytes, so only the length is shown."""
        return f"<jwt, {len(self.api_key)} chars>"


def _rate(name: str, default: int) -> int:
    rate = int(os.getenv(name, str(default)))
    if rate <= 0:
        raise ConfigError(f"{name} must be > 0")
    if rate > API_MAX_PER_MINUTE:
        raise ConfigError(
            f"{name}={rate} exceeds the Lost Ark API limit ({API_MAX_PER_MINUTE}/min)."
        )
    return rate


def load_settings(env_file: Path | str | None = None, *, for_server: bool = True) -> Settings:
    """Load settings. `for_server=False` skips the auth checks for CLI tools."""
    load_env(PROJECT_ROOT, env_file)

    api_key = os.getenv("LOSTARK_API_KEY", "").strip()
    if api_key.lower().startswith("bearer "):
        raise ConfigError("LOSTARK_API_KEY must be the bare JWT, without 'bearer '.")
    if not api_key:
        raise ConfigError(
            "LOSTARK_API_KEY is not set. Copy .env.example to .env and fill it in."
        )

    common = load_server_settings(
        "gg-mcp-lostark", PROJECT_ROOT, default_port=8001, check_auth=for_server
    )

    collect_reserve = int(os.getenv("LOSTARK_COLLECT_RESERVE", "30"))
    if not 0 <= collect_reserve < API_MAX_PER_MINUTE:
        raise ConfigError("LOSTARK_COLLECT_RESERVE must be between 0 and 99")

    return Settings(
        **common.common_fields(),
        api_key=api_key,
        rate_limit_per_min=_rate("LOSTARK_RATE_LIMIT_PER_MIN", 90),
        timeout=float(os.getenv("LOSTARK_TIMEOUT", "15")),
        max_wait_sec=float(os.getenv("LOSTARK_MAX_WAIT_SEC", "15")),
        data_dir=PROJECT_ROOT / "data",
        rankers_file=_expand(os.getenv("LOSTARK_RANKERS_FILE", "local/rankers.txt")),
        snapshot_db=_expand(os.getenv("LOSTARK_SNAPSHOT_DB", "local/snapshots.sqlite3")),
        collect_rate_limit_per_min=_rate("LOSTARK_COLLECT_RATE_LIMIT_PER_MIN", 50),
        collect_reserve=collect_reserve,
    )
