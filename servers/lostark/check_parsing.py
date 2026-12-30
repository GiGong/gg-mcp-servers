#!/usr/bin/env python
"""Regression test for response parsing. No credentials, no network.

Runs every service against recorded API responses in fixtures/ (character
names, classes, skills, levels and other identifying values replaced with
test values; large sections trimmed) and checks the
behaviour found against the live API: label-based tooltip parsing, per-bundle
prices and null result lists.

    uv run python servers/lostark/check_parsing.py
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import pathlib
import sqlite3
import sys
import tempfile
import time
from typing import Any

from fastmcp import Client

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))

_TMP = pathlib.Path(tempfile.mkdtemp())
os.environ.update(
    {
        "LOSTARK_API_KEY": "FIXTURE-KEY",
        "AUTH_MODE": "none",
        "LOG_FILE": "",
        "LOG_LEVEL": "ERROR",
        "LOSTARK_SNAPSHOT_DB": str(_TMP / "snapshots.sqlite3"),
    }
)

from gg_mcp_lostark import fields, tooltip  # noqa: E402
from gg_mcp_lostark.armory import MAX_RESPONSE_CHARS, SECTIONS, Armory, ArmoryService  # noqa: E402
from gg_mcp_lostark.cache import TtlCache  # noqa: E402
from gg_mcp_lostark.catalog import Catalog  # noqa: E402
from gg_mcp_lostark.client import LostarkError  # noqa: E402
from gg_mcp_lostark.config import load_settings  # noqa: E402
from gg_mcp_lostark.market import MarketService  # noqa: E402
from gg_mcp_lostark.server import build_server  # noqa: E402
from gg_mcp_lostark.snapshots import SnapshotStore  # noqa: E402
from gg_mcp_lostark.stats import build_stats  # noqa: E402
from gg_mcp_lostark.throttle import MinuteQuota, QuotaExhausted  # noqa: E402

PASS = "\033[32m PASS\033[0m"
FAIL = "\033[31m FAIL\033[0m"
_failures = 0


def check(label: str, condition: bool, detail: Any = "") -> None:
    global _failures
    if not condition:
        _failures += 1
    suffix = f" — {detail}" if detail != "" and not condition else ""
    print(f"{PASS if condition else FAIL}  {label}{suffix}")


def fixture(name: str) -> Any:
    return json.loads((HERE / "fixtures" / f"{name}.json").read_text(encoding="utf-8"))


class FakeClient:
    """Routes calls to fixtures and records POST bodies."""

    def __init__(self) -> None:
        self.posts: list[tuple[str, dict]] = []
        self.calls = 0

    def quota(self) -> None:
        return None

    async def get(self, path: str, params: dict | None = None) -> Any:
        self.calls += 1
        if path == "/markets/options":
            return fixture("market_options")
        if path.startswith("/armories/characters/"):
            return fixture("armory") if "%ED%85%8C%EC%8A%A4%ED%8A%B8" in path else None
        if path.endswith("/siblings"):
            return fixture("siblings")
        if path.startswith("/markets/items/"):
            return fixture("market_history")
        raise AssertionError(f"unexpected GET {path}")

    async def post(self, path: str, body: dict) -> Any:
        self.calls += 1
        self.posts.append((path, body))
        if path == "/markets/items":
            data = fixture("market_search_logging")
            wanted = body.get("ItemName")
            if body.get("CategoryCode") != 90300 and body.get("CategoryCode") != 90000:
                return {"PageNo": 1, "PageSize": 10, "TotalCount": 0, "Items": None}
            if wanted:
                data["Items"] = [i for i in data["Items"] if wanted in i["Name"]]
            return data
        raise AssertionError(f"unexpected POST {path}")


def all_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in all_strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in all_strings(v)]
    return []


async def main() -> int:
    settings = load_settings(for_server=False)
    client = FakeClient()
    cache = TtlCache()
    catalog = Catalog(client, cache)  # type: ignore[arg-type]
    armory_svc = ArmoryService(client, cache)  # type: ignore[arg-type]
    market = MarketService(client, cache, catalog, settings.data_dir)  # type: ignore[arg-type]

    print("== fields / tooltip")
    check("clean strips tags and entities", fields.clean("<FONT COLOR='#fff'>A&amp;B</FONT><BR>C") == "A&B\nC")
    check("num parses thousands separators", fields.num("1,234.56") == 1234.56)
    check("tooltip parser survives junk", tooltip.parse("not json")[0].type == "Text" and tooltip.parse(None) == [])

    print("== armory")
    ov = await armory_svc.overview("테스트캐릭터")
    ch = ov.get("character", {})
    check("profile name", ch.get("name") == "테스트캐릭터", ch.get("name"))
    check("item level string -> float", ch.get("item_level") == 1700.0, ch.get("item_level"))
    check("combat power string -> float", ch.get("combat_power") == 1800.0, ch.get("combat_power"))
    check("build from ark passive title", ch.get("build") == "테스트 빌드", ch.get("build"))
    check("overview has no markup", not any("<" in s for s in all_strings(ov)))
    check("overview stays small", len(json.dumps(ov, ensure_ascii=False)) < 4000, len(json.dumps(ov, ensure_ascii=False)))
    check("weapon brief line", "무기 +20 연마5 (고대 Lv1700)" in ov.get("equipment", []), ov.get("equipment"))
    check(
        "necklace brief line",
        ov["accessories"][0] == "목걸이 위상7 연마3 (고대 Lv1700) | 스킬 위력 +0.10% · 스킬 위력 +0.20% · 스킬 피해 +0.10%",
        ov["accessories"][0],
    )
    check("gear outside both groups is still shown", ov.get("misc_equipment") == ["보주 테스트 보주 (유물)"], ov.get("misc_equipment"))
    check("combat stats lead, highest first", ov["combat_stats"].startswith("특화 1500 · 치명 600 · 신속 400 · 기량 70 · "), ov["combat_stats"])

    armory = Armory(fixture("armory"))
    weapon = armory.section("equipment", "standard", ["무기"])
    check("match filter keeps one slot", len(weapon) == 1, len(weapon))
    w = weapon[0]
    check(
        "weapon fields",
        (w.get("refine"), w.get("polish"), w.get("tier"), w.get("item_level")) == (20, 5, 4, 1700) and "infusion" not in w,
        w,
    )
    check("step number leaves the effect label", set(w["effects"]) == {"기본 효과", "재련 효과", "연마 효과"}, list(w["effects"]))
    check("weapon-only effect kept", w.get("extra") == {"테스트 무기 효과": ["테스트 효과 1단계"]}, w.get("extra"))
    gear = {g["slot"]: g for g in armory.section("equipment", "standard")}
    check("all eight refined slots", len(gear) == 8 and "견갑" in gear, list(gear))
    check("+0 is a refine step, not missing", gear["완갑"].get("refine") == 0, gear["완갑"])
    check("polish without effects keeps its step", gear["완갑"].get("polish") == 1 and "연마 효과" not in gear["완갑"]["effects"], gear["완갑"])

    infused = armory.section("accessories", "standard")
    check("accessories cover every infused slot", [a["slot"] for a in infused] == ["목걸이", "귀걸이", "귀걸이", "반지", "반지", "팔찌", "인장", "성물"], [a["slot"] for a in infused])
    neck = infused[0]
    check("necklace fields", (neck.get("infusion"), neck.get("polish")) == (7, 3) and "refine" not in neck, neck)
    check("infusion effects apart from the phase bonus", len(neck["effects"]["마력 주입 효과"]) == 3 and neck["effects"]["위상 기본 효과"] == ["기본 공격력 +0.10%"], neck["effects"])
    check("phase 1 puts its effects under the phase label", infused[1]["effects"].get("마력 주입 효과") == ["스킬 피해 +0.10%", "마법 방어력 +10"], infused[1]["effects"])
    check("phase 1 without effects", infused[3].get("infusion") == 1 and "마력 주입 효과" not in infused[3]["effects"], infused[3])

    engraving = armory.section("engravings", "standard")[0]
    check("engraving grade and levels", (engraving["grade"], engraving["level"], engraving["enhance_level"]) == ("유물", 4, 2), engraving)

    gems = armory.section("gems", "standard")
    check("gem summary sorts levels numerically", gems["summary"]["by_level"].startswith("11레벨 성휘") and gems["summary"]["count"] == 4, gems["summary"])
    gem = gems["gems"][1]
    check("gem reads the half of the tooltip for its slot", (gem["skill"], gem["slot"], gem["level"], gem["effects"]) == ("테스트 스킬 1", "가속", 9, ["재사용 대기시간 9% 감소"]), gem)
    check("bound gem flagged", [g.get("bound") for g in gems["gems"]] == [None, None, None, True], gems["gems"][-1])
    gemless = fixture("armory")
    for skill in gemless["ArmorySkills"]:
        skill["DamageGem"] = skill["HasteGem"] = None
    check("brief gems honour match", armory.section("gems", "brief", ["테스트 스킬 2"])["count"] == 1)
    numeric = fixture("armory")
    numeric["ArmorySkills"][0]["DamageGem"]["Level"] = 10
    check("gem level as a number still parses", Armory(numeric).section("gems")["gems"][0]["level"] == 10)
    check("no gems -> count 0", Armory(gemless).section("gems", "brief") == {"count": 0}, Armory(gemless).section("gems", "brief"))

    invested = armory.section("skills", "standard", None, True)
    everything = armory.section("skills", "standard", None, False)
    check("invested_only keeps level-1 skills that hold a gem", len(invested) == 3 and len(everything) == 4, (len(invested), len(everything)))
    check("skill lists its gems", invested[0].get("gems") == ["피해 10레벨 광휘", "가속 9레벨 광휘"], invested[0].get("gems"))
    full = armory.section("skills", "full", ["테스트 스킬 2"], True)[0]
    check("skill tooltip stops before next-level preview", not any("다음 스킬 레벨" in l for l in full["tooltip"]), full["tooltip"][-3:])
    check("tripod tier is 1-based", [t["tier"] for t in full["tripods"]] == [1, 2, 3], full["tripods"])

    ap = armory.section("arkpassive", "standard")
    check("ark passive points by stat", ap["points"] == {"치명": 12, "특화": 20, "신속": 0, "기량": 0}, ap["points"])
    check("ark passive style text", ap["styles"][0]["description"] == "테스트 효과가 10.0% 증가한다.", ap["styles"][0])
    ap_brief = armory.section("arkpassive", "brief")
    check("brief ark passive skips zeros and unlearned styles", (ap_brief["points"], ap_brief["styles"]) == ("치명 12 · 특화 20", "테스트 빌드 I · 테스트 스타일"), ap_brief)
    grid = armory.section("arkgrid", "standard")
    core = grid["cores"][0]
    active = {o["points"]: o["active"] for o in core["options"] if "points" in o}
    check("ark grid core split", (core["order"], core["celestial"], core["core"]) == ("질서", "해", "테스트 코어 1"), core["name"])
    check("ark grid option active by points", active.get(17) is True and active.get(18) is False, active)

    big = await armory_svc.detail("테스트캐릭터", list(SECTIONS), detail="full")
    check("full detail fits the response budget", len(json.dumps(big, ensure_ascii=False)) <= MAX_RESPONSE_CHARS + 2000)

    try:
        await armory_svc.overview("없는캐릭터")
        check("missing character (200 null) -> not_found", False)
    except LostarkError as exc:
        check("missing character (200 null) -> not_found", exc.kind == "not_found", exc.kind)

    roster = await armory_svc.roster("테스트캐릭터")
    rows = roster["servers"]["테스트서버"]
    check("roster sorted by item level", rows[0]["item_level"] >= rows[-1]["item_level"])
    check("roster marks queried character", any(r.get("queried") for r in rows))

    print("== market")
    search = await market.search(category="벌목 전리품")
    wood = next(i for i in search["items"] if i["name"] == "목재")
    check("bundle of 100 -> unit price", wood["bundle_count"] == 100 and wood["unit_price"]["current_min"] == wood["current_min_price"] / 100, wood)
    row, _ = await market.find("아비도스 목재")
    check("find by exact name across categories", row.get("name") == "아비도스 목재", row)
    try:
        await market.find("없는재료")
        check("unknown item -> not_found", False)
    except LostarkError as exc:
        check("unknown item -> not_found", exc.kind == "not_found", exc.kind)
    history = await market.history(6861013)
    days = history["entries"][0]["days"]
    check("history oldest first", days[0]["date"] < days[-1]["date"], (days[0]["date"], days[-1]["date"]))
    check("history summary present", history["entries"][0].get("summary", {}).get("days", 0) >= 13)

    print("== stats")
    store = SnapshotStore(settings.snapshot_db)
    doc = armory.snapshot_doc()
    store.save(doc, source="rankers")
    other = json.loads(json.dumps(doc))
    other["profile"]["name"] = "다른캐릭터"
    store.save(other, source="rankers")
    summary = build_stats(store, aspect="summary", character_class="테스트직업")
    check("stats over latest snapshot per name", summary.get("sample", {}).get("n") == 2, summary.get("sample"))
    skills = build_stats(store, aspect="skills", character_class="테스트직업")
    check("skill usage computed", skills.get("skills") and skills["skills"][0]["pct"] == 100.0, skills.get("skills", [])[:1])
    none = build_stats(store, aspect="summary", character_class="소서리스")
    check("empty sample reported, not invented", none.get("kind") == "no_data")
    store.close()
    reader = SnapshotStore(settings.snapshot_db, read_only=True)
    read = build_stats(reader, aspect="summary", character_class="테스트직업")
    check("read-only store reads", read.get("sample", {}).get("n") == 2, read.get("sample"))
    try:
        reader.save(doc, source="rankers")
        check("read-only store refuses writes", False)
    except sqlite3.OperationalError:
        check("read-only store refuses writes", True)
    reader.close()

    print("== throttle / cache")
    quota = MinuteQuota(2, max_wait=0.05)
    await quota.acquire()
    await quota.acquire()
    try:
        await quota.acquire()
        check("local window refuses past max_wait", False)
    except QuotaExhausted:
        check("local window refuses past max_wait", True)
    reserve = MinuteQuota(90, max_wait=0.05, reserve=10)
    reserve.observe(100, 5, time.time() + 30)
    try:
        await reserve.acquire()
        check("collector reserve respects server counter", False)
    except QuotaExhausted:
        check("collector reserve respects server counter", True)

    fetches = 0

    async def fetch() -> int:
        nonlocal fetches
        fetches += 1
        return fetches

    c = TtlCache(min_refresh_sec=0.2)
    await c.get("k", 60, fetch)
    hit = await c.get("k", 60, fetch)
    soon = await c.get("k", 60, fetch, refresh=True)
    await asyncio.sleep(0.25)
    later = await c.get("k", 60, fetch, refresh=True)
    check("cache hit within ttl", hit.hit and hit.value == 1)
    check("refresh within min interval suppressed", soon.refresh_suppressed and soon.value == 1)
    check("refresh after min interval refetches", not later.hit and later.value == 2)

    # Every tool only reads. openWorldHint is off only for tools that use local data.
    mcp, server_client = build_server(settings)
    listed = await mcp.list_tools()
    wrong = [
        t.name for t in listed
        if t.annotations is None or t.annotations.readOnlyHint is not True
        or t.annotations.openWorldHint is not (t.name not in {"stats_builds"})
    ]
    check(f"all {len(listed)} tools carry readOnlyHint and the right openWorldHint",
          bool(listed) and not wrong, ", ".join(wrong))
    await server_client.aclose()

    # The lists a model picks from must match what the code accepts.
    params = {t.name: t.parameters["properties"] for t in listed}
    check("character_detail offers exactly the known sections", params["character_detail"]["sections"]["items"]["enum"] == list(SECTIONS), params["character_detail"]["sections"])

    # stats_builds with nothing collected answers no_data and creates no file.
    missing = _TMP / "missing" / "snapshots.sqlite3"
    mcp, server_client = build_server(dataclasses.replace(settings, snapshot_db=missing))
    async with Client(mcp) as c:
        result = (await c.call_tool("stats_builds", {})).structured_content or {}
    check("stats_builds without a database answers no_data", result.get("kind") == "no_data", result)
    check("stats_builds without a database creates nothing", not missing.parent.exists())
    await server_client.aclose()

    # A file without the table (e.g. 0 bytes) is read as nothing collected, not an error.
    empty = _TMP / "empty.sqlite3"
    empty.touch()
    mcp, server_client = build_server(dataclasses.replace(settings, snapshot_db=empty))
    async with Client(mcp) as c:
        called = await c.call_tool("stats_builds", {}, raise_on_error=False)
    result = called.structured_content or {}
    check("stats_builds on an empty file answers no_data", not called.is_error and result.get("kind") == "no_data", result)
    check("stats_builds on an empty file leaves it untouched", empty.stat().st_size == 0)
    await server_client.aclose()

    print()
    print("all passed" if _failures == 0 else f"{_failures} failed")
    return 1 if _failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
