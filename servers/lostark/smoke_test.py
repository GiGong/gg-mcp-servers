#!/usr/bin/env python
"""Live verification against the Lost Ark API. Requires LOSTARK_API_KEY in .env.

    uv run python servers/lostark/smoke_test.py <character name>

Calls every tool once through an in-memory MCP client and checks that key
fields are populated. Uses roughly 10 requests of the 100-per-minute quota.
The character name is an argument so that no real name lives in the repository.
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "src"))
os.environ.setdefault("AUTH_MODE", "none")

from fastmcp import Client  # noqa: E402

from gg_mcp_lostark.config import load_settings  # noqa: E402
from gg_mcp_lostark.logging_setup import setup_logging  # noqa: E402
from gg_mcp_lostark.server import build_server  # noqa: E402

OK = "\033[32m OK \033[0m"
BAD = "\033[31mFAIL\033[0m"


def dig(payload: Any, path: str) -> Any:
    node = payload
    for part in path.split("."):
        if isinstance(node, list):
            node = node[int(part)] if part.isdigit() and int(part) < len(node) else None
        elif isinstance(node, dict):
            node = node.get(part)
        else:
            return None
    return node


async def main(name: str) -> int:
    setup_logging("WARNING")
    mcp, client = build_server(load_settings(for_server=False))
    failures = 0
    cases: list[tuple[str, dict[str, Any], list[str]]] = [
        ("character_overview", {"name": name}, ["character.item_level", "character.class", "equipment.0"]),
        ("character_detail", {"name": name, "sections": ["accessories", "skills", "gems"], "detail": "standard"}, ["accessories.0.infusion", "skills.0.name", "gems.summary"]),
        ("character_roster", {"name": name}, ["count", "servers"]),
        ("market_search", {"category": "성장 재료"}, ["items.0.name"]),
        ("market_prices", {"preset": "보석"}, ["items.0.unit_price.current_min"]),
        ("market_history", {"item": "10레벨 광휘의 보석"}, ["entries.0.summary.avg_7d"]),
        ("stats_builds", {"aspect": "summary"}, []),
    ]
    async with Client(mcp) as c:
        for tool, args, paths in cases:
            result = (await c.call_tool(tool, args)).structured_content or {}
            size = len(json.dumps(result, ensure_ascii=False))
            missing = [p for p in paths if dig(result, p) in (None, "", [])]
            failed = (result.get("error") and result.get("kind") != "no_data") or missing
            failures += bool(failed)
            detail = result.get("message") if result.get("error") else (f"missing {missing}" if missing else "")
            print(f"{BAD if failed else OK}  {tool:20} {size:6} chars  {detail}")
        quota = client.quota() or {}
        print(f"\nquota remaining: {quota.get('remaining')} (resets {quota.get('resets_at_kst')})")
    await client.aclose()
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(asyncio.run(main(sys.argv[1])))
