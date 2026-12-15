"""Logging setup. Credentials and account numbers are masked at format time.

The masking itself lives in mcp_common; this adds the KIS key names and the
account number shape.
"""

from __future__ import annotations

import re
from pathlib import Path

from mcp_common import Redactor
from mcp_common import setup_logging as _setup_logging

REDACTOR = Redactor(
    extra_keys=("appkey", "appsecret", "app_key", "app_secret", "secretkey", "secret_key", "auth_key"),
    extra_patterns=[
        # Korean brokerage account numbers (8 digits + 2 digits)
        (re.compile(r"\b(\d{4})\d{4}[- ]?(\d{2})\b"), r"\1****\2"),
    ],
)


def setup_logging(
    level: str = "INFO", log_file: Path | None = None, *, console: bool = True
) -> None:
    _setup_logging(level, log_file, REDACTOR, console=console)
