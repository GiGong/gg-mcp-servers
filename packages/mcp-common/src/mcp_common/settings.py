"""MCP and auth settings that every server reads the same way.

A server's own settings class extends ServerSettings with its API keys and
limits. Credentials are read only from .env or the environment and never logged.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv

AUTH_MODES = ("oauth", "bearer", "both", "none")
MIN_BEARER_TOKEN_LENGTH = 32
MIN_OAUTH_SECRET_LENGTH = 16
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class ConfigError(RuntimeError):
    pass


def is_loopback_http(url: str) -> bool:
    """True for a plain http://host[:port][/path] URL on a loopback address.

    Anything a browser might read differently (userinfo, a backslash, a query
    or fragment, a malformed port) is refused rather than interpreted.
    """
    if "\\" in url:
        return False
    parsed = urlparse(url)
    try:
        _ = parsed.port  # raises on a malformed port
    except ValueError:
        return False
    return (
        parsed.scheme == "http"
        and parsed.hostname in LOOPBACK_HOSTS
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
        and "#" not in url
    )


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def resolve_path(value: str, base: Path) -> Path:
    """Expand ~ and resolve a relative path against `base`."""
    path = Path(os.path.expanduser(value))
    return (path if path.is_absolute() else base / path).resolve()


def load_env(server_dir: Path, env_file: Path | str | None = None) -> None:
    """Load servers/<name>/.env. Values already in the environment win."""
    load_dotenv(env_file or server_dir / ".env", override=False)


@dataclass(frozen=True)
class ServerSettings:
    name: str

    # --- MCP ---
    host: str
    port: int
    mcp_path: str
    public_url: str

    # --- auth ---
    auth_mode: str
    bearer_token: str
    oauth_passphrase: str
    oauth_signing_secret: str
    oauth_access_ttl: int
    oauth_refresh_ttl: int
    oauth_store: Path
    auth_page_label: str
    auth_page_subtitle: str

    # --- logging ---
    log_level: str
    log_file: Path | None
    log_console: bool

    def common_fields(self) -> dict[str, Any]:
        """The ServerSettings part, to pass into a subclass constructor."""
        return {f.name: getattr(self, f.name) for f in fields(ServerSettings)}


def load_server_settings(
    name: str,
    server_dir: Path,
    *,
    default_port: int,
    check_auth: bool = True,
) -> ServerSettings:
    """Read the MCP, auth and logging settings from the environment.

    `name` is the server's command name (gg-mcp-<domain>). `check_auth=False`
    skips the auth checks, for command-line tools that never serve.

    Relative paths resolve against the server folder, except LOG_FILE, which
    resolves against the repository root so every server logs into logs/.
    """
    repo_root = server_dir.parents[1]  # servers/<name> -> repository root
    auth_mode = os.getenv("AUTH_MODE", "oauth").strip().lower()
    if auth_mode not in AUTH_MODES:
        raise ConfigError(
            f"AUTH_MODE must be 'oauth', 'bearer', 'both' or 'none', got {auth_mode!r}"
        )

    bearer_token = os.getenv("MCP_BEARER_TOKEN", "").strip()
    if check_auth and auth_mode in {"bearer", "both"} and len(bearer_token) < MIN_BEARER_TOKEN_LENGTH:
        raise ConfigError(
            f"MCP_BEARER_TOKEN must be at least {MIN_BEARER_TOKEN_LENGTH} characters "
            f"when AUTH_MODE={auth_mode}."
        )

    passphrase = os.getenv("OAUTH_PASSPHRASE", "")
    signing_secret = os.getenv("OAUTH_SIGNING_SECRET", "")
    public_url = os.getenv("MCP_PUBLIC_URL", "").strip().rstrip("/")

    if check_auth and auth_mode in {"oauth", "both"}:
        if len(passphrase) < MIN_OAUTH_SECRET_LENGTH:
            raise ConfigError(
                f"OAUTH_PASSPHRASE must be at least {MIN_OAUTH_SECRET_LENGTH} characters "
                f"when AUTH_MODE={auth_mode}."
            )
        if len(signing_secret) < MIN_OAUTH_SECRET_LENGTH:
            raise ConfigError(
                f"OAUTH_SIGNING_SECRET must be at least {MIN_OAUTH_SECRET_LENGTH} characters "
                f"when AUTH_MODE={auth_mode}."
            )
        # Allow http on loopback so the OAuth flow can be exercised locally.
        if not public_url.startswith("https://") and not is_loopback_http(public_url):
            raise ConfigError(
                "MCP_PUBLIC_URL must be set to the server's public https:// URL "
                f"when AUTH_MODE={auth_mode}."
            )

    host = os.getenv("MCP_HOST", "127.0.0.1").strip()
    # A server with no auth must not listen beyond this machine by accident.
    # Inside a container the bind address is 0.0.0.0 even when the port is
    # published only on 127.0.0.1, so that case needs an explicit opt-in.
    allow_remote = _env_flag("AUTH_NONE_ALLOW_REMOTE")
    if check_auth and auth_mode == "none" and host not in LOOPBACK_HOSTS and not allow_remote:
        raise ConfigError(
            f"AUTH_MODE=none refuses to listen on MCP_HOST={host!r}. Use 127.0.0.1, "
            "localhost or ::1, or set AUTH_NONE_ALLOW_REMOTE=true if access is "
            "restricted another way."
        )

    log_file_raw = os.getenv("LOG_FILE", "").strip()
    log_file = resolve_path(log_file_raw, repo_root) if log_file_raw else None
    console_off = os.getenv("LOG_CONSOLE", "true").strip().lower() in {"0", "false", "no", "off"}

    return ServerSettings(
        name=name,
        host=host,
        port=int(os.getenv("MCP_PORT", str(default_port))),
        mcp_path=os.getenv("MCP_PATH", "/mcp"),
        public_url=public_url,
        auth_mode=auth_mode,
        bearer_token=bearer_token,
        oauth_passphrase=passphrase,
        oauth_signing_secret=signing_secret,
        oauth_access_ttl=int(os.getenv("OAUTH_ACCESS_TOKEN_TTL", "28800")),
        oauth_refresh_ttl=int(os.getenv("OAUTH_REFRESH_TOKEN_TTL", "2592000")),
        oauth_store=resolve_path(
            os.getenv("OAUTH_STORE", f"~/.cache/{name}/oauth-store.json"), server_dir
        ),
        # The login page is reachable without authentication, so the default
        # wording stays neutral. Operators override it in .env.
        auth_page_label=os.getenv("AUTH_PAGE_LABEL", "Private connector"),
        auth_page_subtitle=os.getenv("AUTH_PAGE_SUBTITLE", "Enter the passphrase to connect."),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        log_file=log_file,
        # Without a LOG_FILE the console is the only log, so it stays on.
        log_console=log_file is None or not console_off,
    )
