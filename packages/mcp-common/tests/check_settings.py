#!/usr/bin/env python
"""Checks for the mcp-common settings: no server should start in an unsafe shape.

Covers the loopback URL check, a plain-http OAuth issuer on a look-alike host,
and AUTH_MODE=none on a public bind. No server, network or credentials needed.

    .venv/bin/python packages/mcp-common/tests/check_settings.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mcp_common.settings import ConfigError, is_loopback_http, load_server_settings  # noqa: E402

PASS = "\033[32m PASS\033[0m"
FAIL = "\033[31m FAIL\033[0m"

LOOKS_LOCAL = [
    "http://localhost.example.com",
    "http://127.0.0.1.example.com",
    "http://localhost@evil.example",
    "https://localhost",
    "http://evil.example/http://localhost",
    "http://evil.example\\@localhost",
    "http://localhost#@evil.example",
    "http://localhost:abc",
    "http://user@localhost:8000",
    "http://localhost/?next=x",
]
LOCAL = ["http://127.0.0.1:8000", "http://localhost:8000", "http://[::1]:8000"]

KEYS = (
    "AUTH_MODE",
    "MCP_HOST",
    "AUTH_NONE_ALLOW_REMOTE",
    "MCP_PUBLIC_URL",
    "OAUTH_PASSPHRASE",
    "OAUTH_SIGNING_SECRET",
)
OAUTH = {
    "AUTH_MODE": "oauth",
    "OAUTH_PASSPHRASE": "p" * 20,
    "OAUTH_SIGNING_SECRET": "s" * 20,
}

_failures = 0


def check(label: str, ok: bool, detail: object = "") -> None:
    global _failures
    if not ok:
        _failures += 1
    print(f"{PASS if ok else FAIL}  {label}" + (f" — {detail}" if detail and not ok else ""))


def starts(server_dir: Path, **env: str) -> bool:
    """Whether the settings load with exactly these variables set."""
    for key in KEYS:
        os.environ.pop(key, None)
    os.environ.update(env)
    try:
        load_server_settings("probe", server_dir, default_port=8000)
        return True
    except ConfigError:
        return False


def main() -> int:
    print("== loopback URLs")
    wrong = [u for u in LOOKS_LOCAL if is_loopback_http(u)]
    check("look-alike URLs are not loopback", not wrong, wrong)
    wrong = [u for u in LOCAL if not is_loopback_http(u)]
    check("real loopback URLs are", not wrong, wrong)

    with tempfile.TemporaryDirectory() as tmp:
        server_dir = Path(tmp) / "servers" / "probe"

        print("== OAuth issuer")
        check(
            "plain http on a look-alike host refused",
            not starts(server_dir, MCP_PUBLIC_URL="http://localhost.example.com", **OAUTH),
        )
        check(
            "plain http on loopback allowed",
            starts(server_dir, MCP_PUBLIC_URL="http://127.0.0.1:8000", **OAUTH),
        )

        print("== AUTH_MODE=none")
        for host in ("0.0.0.0", "::", ""):
            check(f"refused on MCP_HOST={host!r}", not starts(server_dir, AUTH_MODE="none", MCP_HOST=host))
        check("allowed on 127.0.0.1", starts(server_dir, AUTH_MODE="none", MCP_HOST="127.0.0.1"))
        check(
            "allowed on 0.0.0.0 with AUTH_NONE_ALLOW_REMOTE=true",
            starts(server_dir, AUTH_MODE="none", MCP_HOST="0.0.0.0", AUTH_NONE_ALLOW_REMOTE="true"),
        )

    print()
    print("all passed" if _failures == 0 else f"{_failures} failed")
    return 1 if _failures else 0


if __name__ == "__main__":
    sys.exit(main())
