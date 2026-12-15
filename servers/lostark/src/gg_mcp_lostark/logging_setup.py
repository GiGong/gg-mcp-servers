"""Logging setup. The API key and auth secrets are masked at format time.

The masking itself lives in mcp_common; this adds the Lost Ark key name and the
bare JWT shape the key has.
"""

from __future__ import annotations

import re
from pathlib import Path

from mcp_common import Redactor
from mcp_common import setup_logging as _setup_logging

REDACTOR = Redactor(
    extra_keys=("api_key",),
    extra_patterns=[
        # Bare JWTs (the Lost Ark API key is one)
        (re.compile(r"eyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}"), "<JWT>"),
    ],
)


def setup_logging(
    level: str = "INFO", log_file: Path | None = None, *, console: bool = True
) -> None:
    _setup_logging(level, log_file, REDACTOR, console=console)
