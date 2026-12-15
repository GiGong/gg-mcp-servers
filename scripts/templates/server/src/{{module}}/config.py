"""Configuration loading.

Credentials are read only from .env or the environment and are never logged.
The MCP, auth and logging settings come from mcp_common.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mcp_common import ConfigError, ServerSettings, load_env, load_server_settings

__all__ = ["ConfigError", "Settings", "load_settings"]

# servers/<name>/src/{{module}}/config.py -> servers/<name>
PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings(ServerSettings):
    # Add this server's own settings here (API keys, limits) and read them in
    # load_settings below. Raise ConfigError for a missing or invalid value.
    pass


def load_settings(env_file: Path | str | None = None) -> Settings:
    load_env(PROJECT_ROOT, env_file)
    common = load_server_settings("{{package}}", PROJECT_ROOT, default_port={{port}})
    return Settings(**common.common_fields())
