"""FastMCP server assembly, served over Streamable HTTP.

Every tool is read-only. The Lost Ark Open API offers nothing that changes game
state; the only writes anywhere are the local snapshot database, and only the
`collect` command writes to it.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from pydantic import Field

from mcp_common import build_auth, serve

from .armory import ArmoryService
from .cache import TtlCache
from .catalog import Catalog
from .client import LostarkClient, LostarkError
from .config import Settings, load_settings
from .logging_setup import setup_logging
from .market import MarketService
from .snapshots import SnapshotStore
from .stats import build_stats, no_data

logger = logging.getLogger(__name__)

# Tool annotations for clients deciding how much to confirm with the user.
# Every tool here only reads; openWorldHint marks a call to the external API.
READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}
READ_ONLY_LOCAL = {"readOnlyHint": True, "openWorldHint": False}  # local data only

SERVER_INSTRUCTIONS = """\
Read-only Lost Ark (KR) data from the official Lost Ark Open API.

Coverage
  - Characters: profile, gear, engravings, gems, skills, ark passive, ark grid,
    roster (other characters on the same account)
  - Market (거래소): growth materials, gems, infusion scrolls, engraving books
    and more, with current prices and 14-day history
  - Build statistics over a locally collected sample

How to work
  - Start with character_overview (about 2 KB). Then read only what you need
    with character_detail: pick sections, narrow with match=[...], and choose
    detail='brief' | 'standard' | 'full'. Detail calls reuse the cached
    character, so they cost no API quota.
  - For prices, use market_prices with exact names or a preset. Use
    market_search to browse a category or when the exact name is unknown.
  - The API allows 100 requests per minute. Prefer cached data; pass
    refresh=true only when the user needs the latest state. Responses with
    game data carry `cache.age_sec`, and most have `quota.remaining`.

Terms
  - refine = 재련 step (weapon, armour, 완갑, 허리띠). infusion = 마력 주입 phase,
    위상 (accessories, 팔찌, 인장, 성물). polish = 연마 step (any of these).
    One-line gear summaries read "+25 연마3" and "위상7 연마3".
  - A gem's effect depends on the skill slot it sits in: 피해 (damage) or
    가속 (cooldown).
  - The game changed with Lost Ark Part 2, and so did the API. Cards, skill
    runes, ability stones, gear quality and the auction house are not
    available. Say so when asked; do not fill them in from older knowledge.

How to read the responses
  - Market prices are per bundle (`bundle_count`, 1 to 100). Use `unit_price`
    for per-item comparisons.
  - Item level and combat power come from the character profile.
  - stats_builds uses names the operator collected, not an official ranking.
    Always report its sample size.
  - There is no guild, ranking or character-search API.
  - On failure a tool returns `error: true` with `kind` (not_found,
    rate_limited, maintenance, bad_request, ...). Report it; do not invent data.
"""

Section = Literal[
    "profile",
    "stats",
    "equipment",
    "accessories",
    "misc_equipment",
    "engravings",
    "gems",
    "skills",
    "arkpassive",
    "arkgrid",
    "avatars",
    "collectibles",
    "colosseums",
]
Aspect = Literal[
    "summary",
    "build",
    "arkpassive",
    "engravings",
    "skills",
    "gems",
    "stats",
    "accessories",
    "bracelet",
    "cards",
    "arkgrid",
    "equipment",
]

Refresh = Annotated[
    bool, Field(description="Bypass the cache and fetch fresh data. Costs API quota.")
]
CharacterName = Annotated[str, Field(description="Exact character name, e.g. 홍길동")]


def build_server(settings: Settings) -> tuple[FastMCP, LostarkClient]:
    client = LostarkClient(settings)
    cache = TtlCache()
    catalog = Catalog(client, cache)
    armory = ArmoryService(client, cache)
    market = MarketService(client, cache, catalog, settings.data_dir)

    async def run(factory, *args, **kwargs) -> dict[str, Any]:
        """Turn failures into structured results and attach the quota state."""
        try:
            result = await factory(*args, **kwargs)
        except LostarkError as exc:
            logger.warning("tool failed: %s (%s)", exc, exc.kind)
            result = exc.to_dict()
        except ValueError as exc:
            result = {"error": True, "kind": "invalid_argument", "message": str(exc)}
        quota = client.quota()
        if isinstance(result, dict) and quota:
            result["quota"] = quota
        return result

    auth = build_auth(settings)

    mcp: FastMCP = FastMCP(name="gg-mcp-lostark", instructions=SERVER_INSTRUCTIONS, auth=auth)

    # ---------------- characters ----------------

    @mcp.tool(annotations=READ_ONLY)
    async def character_overview(name: CharacterName, refresh: Refresh = False) -> dict[str, Any]:
        """One-screen summary of a character (about 2 KB).

        Class, item level, combat power, build, combat stats, ark passive, one
        line per gear piece, engravings, gem summary, ark grid cores and
        invested skills.
        Use character_detail to drill into any part.
        """
        return await run(armory.overview, name, refresh=refresh)

    @mcp.tool(annotations=READ_ONLY)
    async def character_detail(
        name: CharacterName,
        sections: Annotated[
            list[Section],
            Field(
                description=(
                    "Parts to return. equipment = weapon, armour, 완갑, 허리띠 (refined gear); "
                    "accessories = necklace, earrings, rings, 팔찌, 인장, 성물 (infused gear); "
                    "misc_equipment = 보주 and anything else."
                ),
                min_length=1,
            ),
        ],
        detail: Annotated[
            Literal["brief", "standard", "full"],
            Field(
                description="brief: one line per item. standard: parsed fields. "
                "full: standard plus tooltip text (large; combine with match)."
            ),
        ] = "standard",
        match: Annotated[
            list[str] | None,
            Field(
                description="Keep only items whose slot or name contains any of these, "
                "e.g. ['무기'], ['팔찌'], ['스킬 이름']"
            ),
        ] = None,
        invested_only: Annotated[
            bool, Field(description="skills: only skills with points, tripods or a gem")
        ] = True,
        refresh: Refresh = False,
    ) -> dict[str, Any]:
        """Selected parts of a character in chosen depth, cut from the cached character.

        Costs no API quota when the character was fetched in the last few minutes.
        """
        return await run(
            armory.detail,
            name,
            list(sections),
            detail=detail,
            match=match,
            invested_only=invested_only,
            refresh=refresh,
        )

    @mcp.tool(annotations=READ_ONLY)
    async def character_roster(name: CharacterName, refresh: Refresh = False) -> dict[str, Any]:
        """Every character on the same account, grouped by server, highest item level first."""
        return await run(armory.roster, name, refresh=refresh)

    # ---------------- market ----------------

    @mcp.tool(annotations=READ_ONLY)
    async def market_search(
        category: Annotated[
            str | int | None,
            Field(
                description="Category name or code, e.g. '성장 재료', '아크 그리드 재료', '보석', "
                "'주문서', '각인서', 50000. Omit to list categories."
            ),
        ] = None,
        query: Annotated[str | None, Field(description="Substring of the item name")] = None,
        grade: Annotated[str | None, Field(description="e.g. 희귀, 영웅, 전설, 유물")] = None,
        tier: Annotated[int | None, Field(description="Item tier, 2-4", ge=2, le=4)] = None,
        character_class: Annotated[str | None, Field(description="Class filter, e.g. 소서리스")] = None,
        sort: Annotated[
            Literal["GRADE", "YDAY_AVG_PRICE", "RECENT_PRICE", "CURRENT_MIN_PRICE"],
            Field(description="Sort key"),
        ] = "CURRENT_MIN_PRICE",
        order: Annotated[Literal["ASC", "DESC"], Field(description="Sort order")] = "ASC",
        pages: Annotated[int, Field(description="Pages of 10 to fetch (1 call each)", ge=1, le=5)] = 1,
        refresh: Refresh = False,
    ) -> dict[str, Any]:
        """Search the market (거래소). Prices are per bundle; see unit_price."""
        return await run(
            market.search,
            query=query,
            category=category,
            grade=grade,
            tier=tier,
            character_class=character_class,
            sort=sort,
            order=order,
            pages=pages,
            refresh=refresh,
        )

    @mcp.tool(
        annotations=READ_ONLY,
        description=(
            "Current prices for named items or a preset group, with per-unit prices. "
            f"Presets: {', '.join(market.presets()) or 'none'}."
        ),
    )
    async def market_prices(
        items: Annotated[
            list[str] | None,
            Field(description="Exact item names, e.g. ['10레벨 광휘의 보석', '루멘테르 융화 재료']. Max 20."),
        ] = None,
        preset: Annotated[
            str | None,
            Field(description="Preset name. Omit both arguments to list presets with descriptions."),
        ] = None,
        refresh: Refresh = False,
    ) -> dict[str, Any]:
        return await run(market.prices, items=items, preset=preset, refresh=refresh)

    @mcp.tool(annotations=READ_ONLY)
    async def market_history(
        item: Annotated[str | int, Field(description="Exact item name or numeric item id")],
        category: Annotated[
            str | int | None, Field(description="Optional category hint to speed up the name look-up")
        ] = None,
        refresh: Refresh = False,
    ) -> dict[str, Any]:
        """14 days of daily average price and trade count for a market item, oldest first."""
        return await run(market.history, item, category=category, refresh=refresh)

    # ---------------- statistics ----------------

    @mcp.tool(annotations=READ_ONLY_LOCAL)
    async def stats_builds(
        character_class: Annotated[str | None, Field(description="Class, e.g. 소서리스")] = None,
        aspect: Annotated[
            Aspect,
            Field(
                description="summary, build, arkpassive, engravings, skills, gems, stats, "
                "accessories, bracelet, cards, arkgrid, equipment"
            ),
        ] = "summary",
        min_item_level: Annotated[float | None, Field(description="Only characters at or above")] = None,
        build: Annotated[
            str | None, Field(description="Only this build (ark passive title), e.g. 점화")
        ] = None,
        max_age_days: Annotated[float | None, Field(description="Ignore older snapshots", gt=0)] = 30,
        top: Annotated[int, Field(description="Entries per list", ge=1, le=30)] = 10,
    ) -> dict[str, Any]:
        """Build statistics over locally collected characters (the operator's ranker list).

        Not an official ranking. Collected by `gg-mcp-lostark collect`; reports sample size.
        """

        async def compute() -> dict[str, Any]:
            # Read-only: a database that is missing or not yet set up means nothing
            # collected, not a file to create.
            try:
                store = SnapshotStore(settings.snapshot_db, read_only=True)
                try:
                    return build_stats(
                        store,
                        aspect=aspect,
                        character_class=character_class,
                        min_item_level=min_item_level,
                        build=build,
                        max_age_days=max_age_days,
                        top=top,
                    )
                finally:
                    store.close()
            except sqlite3.OperationalError as exc:
                logger.warning("snapshot db not readable at %s: %s", settings.snapshot_db, exc)
                return no_data({})

        return await run(compute)

    return mcp, client


def main() -> None:
    settings = load_settings()
    setup_logging(settings.log_level, settings.log_file, console=settings.log_console)

    logger.info(
        "starting gg-mcp-lostark | key=%s throttle=%d/min auth=%s bind=%s:%s%s",
        settings.masked_api_key(),
        settings.rate_limit_per_min,
        settings.auth_mode,
        settings.host,
        settings.port,
        settings.mcp_path,
    )

    mcp, _client = build_server(settings)

    serve(mcp, settings)
