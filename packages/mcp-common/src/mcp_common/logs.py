"""Logging setup with secrets masked at format time.

Secrets can reach a log through many paths, so rather than scrubbing at every
call site this masks once, immediately before anything is written. Every server
gets the same base rules; a server adds the names and shapes of its own secrets.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
from collections.abc import Iterable
from pathlib import Path

# Loggers that come with their own console handlers. setup_logging() routes
# them through the root logger so they reach LOG_FILE, masked.
LIBRARY_LOGGERS = ("fastmcp", "uvicorn", "uvicorn.error", "uvicorn.access")

# Key names whose values are masked in JSON, dict or key=value form.
BASE_SECRET_KEYS = (
    "access_token",
    "refresh_token",
    "bearer_token",
    "authorization",
    "passphrase",
    "signing_secret",
    "client_secret",
)


class Redactor:
    """Masks secrets in text. `extra_keys` and `extra_patterns` add server-specific rules."""

    def __init__(
        self,
        extra_keys: Iterable[str] = (),
        extra_patterns: Iterable[tuple[re.Pattern[str], str]] = (),
    ) -> None:
        keys = "|".join(re.escape(k) for k in (*BASE_SECRET_KEYS, *extra_keys))
        self._rules: list[tuple[re.Pattern[str], str]] = [
            # Bearer tokens
            (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.I), r"\1<REDACTED>"),
            # Keys, secrets and tokens in JSON or dict form
            (
                re.compile(
                    rf'(["\']?(?:{keys})["\']?\s*[:=]\s*["\']?)([^\s,"\'}}\]]+)', re.I
                ),
                r"\1<REDACTED>",
            ),
            *extra_patterns,
        ]

    def __call__(self, text: str) -> str:
        for pattern, replacement in self._rules:
            text = pattern.sub(replacement, text)
        return text


class RedactingFilter(logging.Filter):
    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self._redact = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        redacted = self._redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def setup_logging(
    level: str = "INFO",
    log_file: Path | None = None,
    redactor: Redactor | None = None,
    *,
    console: bool = True,
) -> None:
    """Log to the console, and to a rotating file (5 MB x 5) when `log_file` is set.

    Covers the server's own records and those of the libraries in LIBRARY_LOGGERS.
    `console=False` drops the console copy; it is ignored without a `log_file`,
    which would leave no log at all.
    """
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s :: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
    masking = RedactingFilter(redactor or Redactor())

    if console or log_file is None:
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        stream.addFilter(masking)
        root.addHandler(stream)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        rotating = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=5_000_000, backupCount=5, encoding="utf-8"
        )
        rotating.setFormatter(formatter)
        rotating.addFilter(masking)
        root.addHandler(rotating)

    # FastMCP and uvicorn print through console handlers of their own, which
    # would skip LOG_FILE and the masking above. Send their records to the
    # handlers set up here instead. (serve() also stops uvicorn from installing
    # its handlers in the first place.)
    for name in LIBRARY_LOGGERS:
        library = logging.getLogger(name)
        for handler in list(library.handlers):
            library.removeHandler(handler)
        library.propagate = True
        library.setLevel(logging.NOTSET)

    # httpx logs full URLs at INFO, which would expose query strings.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
