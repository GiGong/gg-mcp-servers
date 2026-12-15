"""Configuration loading.

Credentials are read only from .env or the environment and are never logged.
The MCP, auth and logging settings come from mcp_common.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from mcp_common import ConfigError, ServerSettings, load_env, load_server_settings, resolve_path

__all__ = ["ConfigError", "Settings", "load_settings"]

# servers/<name>/src/gg_mcp_stocks/config.py -> servers/<name>
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Official KIS domains, taken from examples_llm/kis_auth.py in the KIS repo.
KIS_DOMAINS = {
    "real": "https://openapi.koreainvestment.com:9443",
    "demo": "https://openapivts.koreainvestment.com:29443",
}

# Official KIS rate ceilings, per app key. Configuration may not exceed these.
KIS_MAX_RATE = {"real": 20.0, "demo": 5.0}


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings(ServerSettings):
    # --- KIS ---
    kis_env: str
    kis_app_key: str
    kis_app_secret: str
    kis_base_url: str
    kis_token_cache: Path
    kis_rate_limit_per_sec: float
    kis_timeout: float
    overseas_realtime: bool

    # --- KRX Open API (optional; empty disables the cross-check) ---
    krx_auth_key: str

    @property
    def is_demo(self) -> bool:
        return self.kis_env == "demo"

    def masked_app_key(self) -> str:
        """Masked form for logs: first four characters only."""
        if len(self.kis_app_key) <= 4:
            return "****"
        return f"{self.kis_app_key[:4]}{'*' * 8}"


def load_settings(env_file: Path | str | None = None) -> Settings:
    load_env(PROJECT_ROOT, env_file)

    kis_env = os.getenv("KIS_ENV", "real").strip().lower()
    if kis_env not in KIS_DOMAINS:
        raise ConfigError(f"KIS_ENV must be one of {sorted(KIS_DOMAINS)}, got {kis_env!r}")

    app_key = os.getenv("KIS_APP_KEY", "").strip()
    app_secret = os.getenv("KIS_APP_SECRET", "").strip()
    if not app_key or not app_secret:
        raise ConfigError(
            "KIS_APP_KEY / KIS_APP_SECRET are not set. "
            "Copy .env.example to .env and fill them in."
        )

    rate = float(os.getenv("KIS_RATE_LIMIT_PER_SEC", "8"))
    ceiling = KIS_MAX_RATE[kis_env]
    if rate > ceiling:
        raise ConfigError(
            f"KIS_RATE_LIMIT_PER_SEC={rate} exceeds the KIS limit for "
            f"env={kis_env} ({ceiling}/s)."
        )
    if rate <= 0:
        raise ConfigError("KIS_RATE_LIMIT_PER_SEC must be > 0")

    common = load_server_settings("gg-mcp-stocks", PROJECT_ROOT, default_port=8000)

    return Settings(
        **common.common_fields(),
        kis_env=kis_env,
        kis_app_key=app_key,
        kis_app_secret=app_secret,
        kis_base_url=KIS_DOMAINS[kis_env],
        kis_token_cache=resolve_path(
            os.getenv("KIS_TOKEN_CACHE", "~/.cache/gg-mcp-stocks/token.json"), PROJECT_ROOT
        ),
        kis_rate_limit_per_sec=rate,
        kis_timeout=float(os.getenv("KIS_TIMEOUT", "10")),
        overseas_realtime=_get_bool("KIS_OVERSEAS_REALTIME", False),
        krx_auth_key=os.getenv("KRX_AUTH_KEY", "").strip(),
    )
