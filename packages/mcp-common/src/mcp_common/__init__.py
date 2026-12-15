"""Code every server in this repository shares.

Each server keeps its own API client, tools and settings. What is the same for
all of them lives here: reading the MCP and auth settings, choosing the
localauth provider, masking secrets in logs, and serving over HTTP with a
/healthz route.
"""

from .auth import build_auth
from .logs import Redactor, setup_logging
from .serve import serve
from .settings import ConfigError, ServerSettings, load_env, load_server_settings, resolve_path

__all__ = [
    "ConfigError",
    "Redactor",
    "ServerSettings",
    "build_auth",
    "load_env",
    "load_server_settings",
    "resolve_path",
    "serve",
    "setup_logging",
]
