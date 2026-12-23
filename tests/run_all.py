#!/usr/bin/env python
"""Run every offline check in the repository.

    uv run python tests/run_all.py

Runs packages/*/tests/check_*.py and servers/*/check_*.py one after another, each
in its own process. A new check that follows these names is picked up without
being listed anywhere. Keeps going after a failure, then repeats what failed and
why at the end, and exits 1. On GitHub Actions each check's output is folded and
failures also appear as annotations on the run page.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = ("packages/*/tests/check_*.py", "servers/*/check_*.py")
ON_ACTIONS = os.getenv("GITHUB_ACTIONS") == "true"

COLOR = re.compile(r"\x1b\[[0-9;]*m")
FAILED_ITEM = re.compile(r"\s*(FAIL|ISSUE)\s")
TAIL = 15  # lines shown when a check stops without naming a failed item


def run(path: Path) -> tuple[int, list[str]]:
    """Run one check, showing its output as it comes."""
    process = subprocess.Popen(
        [sys.executable, "-u", str(path)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    )
    assert process.stdout is not None
    lines = []
    for line in process.stdout:
        print(line, end="", flush=True)
        lines.append(COLOR.sub("", line).rstrip())
    return process.wait(), lines


def reasons(code: int, lines: list[str]) -> list[str]:
    """The failed items with their details, or the last lines after a crash."""
    found = []
    for i, line in enumerate(lines):
        if FAILED_ITEM.match(line):
            found.append(line.strip())
            if i + 1 < len(lines) and lines[i + 1].startswith("        "):
                found.append("  " + lines[i + 1].strip())
    if found and "Traceback (most recent call last):" not in lines:
        return found
    return found + [f"exit code {code}, last lines:"] + [line for line in lines if line][-TAIL:]


def annotate(name: str, why: list[str]) -> None:
    text = "\n".join(why).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::error file={name},title={name}::{text}")


def main() -> int:
    checks = [path for pattern in PATTERNS for path in sorted(ROOT.glob(pattern))]
    if not checks:
        print("no checks found", file=sys.stderr)
        return 1

    results = []
    for path in checks:
        name = path.relative_to(ROOT).as_posix()
        print(f"::group::{name}" if ON_ACTIONS else f"\n### {name}", flush=True)
        started = time.monotonic()
        code, lines = run(path)
        if ON_ACTIONS:
            print("::endgroup::")
        results.append((name, code, time.monotonic() - started, lines))

    failed = [(name, reasons(code, lines)) for name, code, _, lines in results if code != 0]
    for name, why in failed:
        print(f"\n### failed: {name}")
        print("\n".join(f"  {line}" for line in why))
        if ON_ACTIONS:
            annotate(name, why)

    print("\n### summary")
    for name, code, seconds, _ in results:
        print(f"{'ok  ' if code == 0 else 'FAIL'}  {seconds:5.1f}s  {name}")
    print(f"{len(results)} checks, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
