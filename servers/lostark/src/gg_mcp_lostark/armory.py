"""Character data from the armory (전투정보실).

One call to /armories/characters/{name} returns every section, about 500 KB of
which most is tooltip markup. It is fetched once and cached; every view below
is cut from that cached copy, so drilling into detail costs no quota.

Detail levels:
  brief     one line per item
  standard  parsed fields
  full      standard plus the tooltip as plain-text lines
"""

from __future__ import annotations

import collections
import json
import re
from typing import Any

from . import tooltip
from .cache import TTL_ARMORY, TTL_ROSTER, TtlCache
from .client import LostarkClient, LostarkError, quote_name
from .fields import clean, compact, integer, kst_iso, lines, num

SECTIONS = (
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
)
DETAIL_LEVELS = ("brief", "standard", "full")

# Gear that is honed (재련), and gear that is infused (마력 주입). Everything else,
# such as 보주 or a slot added later, shows up under misc_equipment.
HONED_SLOTS = ("무기", "투구", "상의", "하의", "장갑", "견갑", "완갑", "허리띠")
INFUSED_SLOTS = ("목걸이", "귀걸이", "반지", "팔찌", "인장", "성물")
COMBAT_STATS = ("치명", "특화", "신속", "기량")

POLISH_EFFECT = "연마 효과"
INFUSION_EFFECT = "마력 주입 효과"

# Responses above this size are cut down rather than flooding the context.
MAX_RESPONSE_CHARS = 40_000

# The slot a gem sits in decides which half of its tooltip applies.
_GEM_SLOTS = (("DamageGem", "피해"), ("HasteGem", "가속"))

_RE_ITEM_LEVEL = re.compile(r"아이템 레벨\s*(\d+)")
_RE_TIER = re.compile(r"티어\s*(\d+)")
# "[연마] 5단계", "[마력 주입] 위상 7단계\n위상 기본 효과"
_RE_STEP_LABEL = re.compile(r"^\[(.+?)\]\s*(?:위상\s*)?(\d+)\s*단계(?:\s+(.+))?$")
_RE_LEVEL = re.compile(r"(\d+)")
_RE_GEM = re.compile(r"(\d+)레벨\s+(.+?)의 보석")
_RE_CORE = re.compile(r"^(질서|혼돈)의\s+(해|달|별)\s+코어\s*:\s*(.+)$")
_RE_CORE_OPTION = re.compile(r"^\[(\d+)P\]\s*(.+)$")


def _first_int(pattern: re.Pattern[str], *texts: Any) -> int | None:
    for text in texts:
        if text:
            match = pattern.search(str(text))
            if match:
                return int(match.group(1))
    return None


def _keep(keys: list[str | None], match: list[str] | None) -> bool:
    """Substring filter used by every list section."""
    if not match:
        return True
    needles = [m.strip() for m in match if m and m.strip()]
    if not needles:
        return True
    return any(needle in key for key in keys if key for needle in needles)


def _split_labels(parts: dict[str, list[str]]) -> tuple[dict[str, list[str]], dict[str, int]]:
    """Take the step out of labels like "[연마] 5단계".

    Returns the effects under stable names ("연마 효과") and the steps ({"연마": 5}).
    """
    effects: dict[str, list[str]] = {}
    steps: dict[str, int] = {}
    for label, body in parts.items():
        match = _RE_STEP_LABEL.match(label)
        if match:
            kind, step, rest = match.groups()
            steps[kind] = int(step)
            label = rest or f"{kind} 효과"
        if label and body:
            effects.setdefault(label, []).extend(body)
    return effects, steps


class Armory:
    """A parsed view over one raw armory response."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self._gem_rows: list[dict[str, Any]] | None = None

    # ------------------------------------------------------------------
    # profile and stats
    # ------------------------------------------------------------------

    def _profile_raw(self) -> dict[str, Any]:
        return self.raw.get("ArmoryProfile") or {}

    @property
    def name(self) -> str | None:
        return self._profile_raw().get("CharacterName")

    @property
    def build(self) -> str | None:
        """The ark passive title, which names the build (e.g. "점화")."""
        return clean((self.raw.get("ArkPassive") or {}).get("Title"))

    def profile(self) -> dict[str, Any]:
        p = self._profile_raw()
        used, total = p.get("UsingSkillPoint"), p.get("TotalSkillPoint")
        return compact(
            {
                "name": p.get("CharacterName"),
                "server": p.get("ServerName"),
                "class": p.get("CharacterClassName"),
                "character_level": p.get("CharacterLevel"),
                "item_level": num(p.get("ItemAvgLevel")),
                "combat_power": num(p.get("CombatPower")),
                "build": self.build,
                "expedition_level": p.get("ExpeditionLevel"),
                "title": clean(p.get("Title")),
                "guild": compact({"name": p.get("GuildName"), "grade": p.get("GuildMemberGrade")})
                or None,
                "estate": compact({"name": p.get("TownName"), "level": p.get("TownLevel")}) or None,
                "skill_points": f"{used}/{total}" if used is not None else None,
                "honor_point": p.get("HonorPoint"),
            }
        )

    def _stats(self, detail: str) -> Any:
        stats = self._profile_raw().get("Stats") or []
        if detail == "brief":
            combat = [s for s in stats if s.get("Type") in COMBAT_STATS]
            combat.sort(key=lambda s: integer(s.get("Value")) or 0, reverse=True)
            others = [s for s in stats if s.get("Type") not in COMBAT_STATS]
            return " · ".join(f"{s['Type']} {integer(s.get('Value'))}" for s in combat + others)
        rows = []
        for s in stats:
            row: dict[str, Any] = {"type": s.get("Type"), "value": integer(s.get("Value"))}
            if detail == "full":
                row["tooltip"] = [line for t in s.get("Tooltip") or [] for line in lines(t)]
            rows.append(row)
        tendencies = [
            {"type": t.get("Type"), "point": t.get("Point"), "max": t.get("MaxPoint")}
            for t in self._profile_raw().get("Tendencies") or []
        ]
        return compact({"stats": rows, "tendencies": tendencies})

    # ------------------------------------------------------------------
    # equipment
    # ------------------------------------------------------------------

    def _equipment(self, slots: tuple[str, ...] | None, *, exclude: tuple[str, ...] = ()) -> list[dict]:
        items = self.raw.get("ArmoryEquipment") or []
        if slots is not None:
            return [i for i in items if i.get("Type") in slots]
        return [i for i in items if i.get("Type") not in exclude]

    @staticmethod
    def _gear(item: dict[str, Any], detail: str) -> dict[str, Any]:
        elements = tooltip.parse(item.get("Tooltip"))
        level_line = tooltip.title(elements).get("level_line")
        effects, steps = _split_labels(tooltip.part_boxes(elements))
        data = compact(
            {
                "slot": item.get("Type"),
                "name": clean(item.get("Name")),
                "grade": item.get("Grade"),
                "tier": _first_int(_RE_TIER, level_line),
                "item_level": _first_int(_RE_ITEM_LEVEL, level_line),
                # The API sends 0 for both on gear that cannot have them. Honed gear
                # has a tier even at +0; an infused piece starts at phase 1.
                "refine": item.get("EnhanceLevel") if item.get("EnhanceTier") else None,
                "infusion": item.get("EnchantLevel") or None,
                "polish": steps.get("연마"),
                "effects": effects,
                "extra": tooltip.indent_groups(elements),
            }
        )
        if detail == "full":
            data["tooltip"] = tooltip.flatten(elements)
        return data

    @staticmethod
    def _gear_line(data: dict[str, Any]) -> str:
        head = [data.get("slot")]
        if "refine" in data:
            head.append(f"+{data['refine']}")
        if "infusion" in data:
            head.append(f"위상{data['infusion']}")
        if "polish" in data:
            head.append(f"연마{data['polish']}")
        if "item_level" in data:
            head.append(f"({data.get('grade')} Lv{data['item_level']})")
        else:
            head.append(f"{data.get('name')} ({data.get('grade')})")
        infused = " · ".join(data.get("effects", {}).get(INFUSION_EFFECT, []))
        return " | ".join(x for x in (" ".join(str(h) for h in head), infused) if x)

    def _gear_section(
        self,
        detail: str,
        match: list[str] | None,
        slots: tuple[str, ...] | None = None,
        *,
        exclude: tuple[str, ...] = (),
    ) -> list[Any]:
        rows = [self._gear(item, detail) for item in self._equipment(slots, exclude=exclude)]
        rows = [r for r in rows if _keep([r.get("slot"), r.get("name")], match)]
        return [self._gear_line(r) for r in rows] if detail == "brief" else rows

    # ------------------------------------------------------------------
    # engravings, gems
    # ------------------------------------------------------------------

    def _engravings(self, detail: str, match: list[str] | None) -> list[Any]:
        out: list[Any] = []
        for e in (self.raw.get("ArmoryEngraving") or {}).get("Effects") or []:
            row = compact(
                {
                    "name": clean(e.get("Name")),
                    "grade": e.get("Grade"),
                    "level": e.get("Level"),
                    "enhance_level": e.get("EnhanceLevel"),
                    "description": clean(e.get("Description")) if detail != "brief" else None,
                }
            )
            if not _keep([row.get("name")], match):
                continue
            if detail == "brief":
                extra = f" (강화 {row['enhance_level']})" if row.get("enhance_level") else ""
                out.append(f"{row.get('name')} {row.get('grade')} Lv{row.get('level')}{extra}")
            else:
                out.append(row)
        return out

    def gem_rows(self) -> list[dict[str, Any]]:
        """Gems are listed on the skills that hold them, one per slot."""
        if self._gem_rows is not None:
            return self._gem_rows
        rows = []
        for skill in self.raw.get("ArmorySkills") or []:
            for key, slot in _GEM_SLOTS:
                gem = skill.get(key)
                if not gem:
                    continue
                name = clean(gem.get("Name")) or ""
                match = _RE_GEM.search(name)
                parts = tooltip.part_boxes(tooltip.parse(gem.get("Tooltip")))
                rows.append(
                    compact(
                        {
                            "skill": clean(skill.get("Name")),
                            "slot": slot,
                            "name": name,
                            "level": _first_int(_RE_LEVEL, gem.get("Level"), name),
                            "kind": match.group(2) if match else None,
                            "grade": gem.get("Grade"),
                            "bound": True if "(귀속)" in name else None,
                            "effects": parts.get(f"{slot} 슬롯 효과"),
                            "shared_effects": parts.get("슬롯 공용 효과"),
                            "_tooltip": gem.get("Tooltip"),
                        }
                    )
                )
        self._gem_rows = rows
        return rows

    def gems_by_skill(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = collections.defaultdict(list)
        for row in self.gem_rows():
            out[row.get("skill") or "?"].append(f"{row.get('slot')} {row.get('level')}레벨 {row.get('kind')}")
        return dict(out)

    def gem_summary(self) -> dict[str, Any]:
        return self._summarise_gems(self.gem_rows())

    @staticmethod
    def _summarise_gems(rows: list[dict[str, Any]]) -> dict[str, Any]:
        counts = collections.Counter((r.get("level") or 0, r.get("kind")) for r in rows)
        ordered = sorted(counts.items(), key=lambda kv: (kv[0][0], kv[0][1] or ""), reverse=True)
        slots = collections.Counter(r["slot"] for r in rows)
        return compact(
            {
                "count": len(rows),
                "by_level": " · ".join(f"{lvl}레벨 {kind} ×{n}" for (lvl, kind), n in ordered),
                "by_slot": " · ".join(f"{slot} {n}" for slot, n in slots.items()),
            }
        )

    def _gems(self, detail: str, match: list[str] | None) -> Any:
        kept = [r for r in self.gem_rows() if _keep([r.get("skill"), r.get("name")], match)]
        if detail == "brief":
            return self._summarise_gems(kept)
        rows = []
        for row in kept:
            data = {k: v for k, v in row.items() if not k.startswith("_")}
            if detail == "full":
                data["tooltip"] = tooltip.flatten(tooltip.parse(row.get("_tooltip")))
            rows.append(data)
        return compact({"summary": self.gem_summary(), "gems": rows})

    # ------------------------------------------------------------------
    # skills, ark passive, ark grid
    # ------------------------------------------------------------------

    def _skills(self, detail: str, match: list[str] | None, invested_only: bool) -> list[Any]:
        gems = self.gems_by_skill()
        out: list[Any] = []
        for skill in self.raw.get("ArmorySkills") or []:
            selected = [t for t in skill.get("Tripods") or [] if t.get("IsSelected")]
            level = skill.get("Level") or 0
            name = clean(skill.get("Name")) or ""
            if invested_only and not (level > 1 or selected or name in gems):
                continue
            if not _keep([name], match):
                continue
            tripods = [
                compact({"tier": (t.get("Tier") or 0) + 1, "slot": t.get("Slot"), "name": clean(t.get("Name"))})
                for t in selected
            ]
            if detail == "brief":
                bits = [f"{name} Lv{level}"]
                if tripods:
                    bits.append("/".join(t.get("name", "") for t in tripods))
                if name in gems:
                    bits.append("보석 " + ", ".join(gems[name]))
                out.append(" | ".join(bits))
                continue
            row = compact(
                {
                    "name": name,
                    "level": level,
                    "type": skill.get("Type"),
                    "skill_type": skill.get("SkillType") or None,
                    "tripods": tripods,
                    "gems": gems.get(name),
                }
            )
            if detail == "full":
                # Selected tripods and gem effects are already in the skill tooltip.
                row["tooltip"] = tooltip.flatten(tooltip.parse(skill.get("Tooltip")))
            out.append(row)
        return out

    def _arkpassive(self, detail: str, match: list[str] | None) -> Any:
        block = self.raw.get("ArkPassive") or {}
        points = {clean(s.get("Name")) or "?": s.get("Point") for s in block.get("Stats") or []}
        styles = []
        for style in block.get("Styles") or []:
            name = clean(style.get("Name"))
            if not _keep([name], match):
                continue
            elements = tooltip.parse(style.get("Tooltip"))
            styles.append(
                compact(
                    {
                        "name": name,
                        "learned": bool(style.get("IsLearned")),
                        "description": " ".join(tooltip.texts(elements)),
                    }
                )
            )
        if detail == "brief":
            return compact(
                {
                    "build": self.build,
                    "points": " · ".join(f"{k} {v}" for k, v in points.items() if v),
                    "styles": " · ".join(s.get("name", "") for s in styles if s["learned"]),
                }
            )
        return compact({"build": self.build, "points": points, "styles": styles})

    def _arkgrid(self, detail: str, match: list[str] | None) -> Any:
        block = self.raw.get("ArkGrid") or {}
        cores = []
        for slot in block.get("Slots") or []:
            name = clean(slot.get("Name")) or ""
            parsed = _RE_CORE.match(name)
            elements = tooltip.parse(slot.get("Tooltip"))
            parts = tooltip.part_boxes(elements)
            point = integer(slot.get("Point")) or 0
            if not _keep([name], match):
                continue
            core = compact(
                {
                    "index": slot.get("Index"),
                    "name": name,
                    "order": parsed.group(1) if parsed else None,
                    "celestial": parsed.group(2) if parsed else None,
                    "core": parsed.group(3) if parsed else None,
                    "grade": slot.get("Grade"),
                    "points": point,
                }
            )
            if detail != "brief":
                options = []
                for line in parts.get("코어 옵션", []):
                    opt = _RE_CORE_OPTION.match(line)
                    if opt:
                        need = int(opt.group(1))
                        options.append({"points": need, "effect": opt.group(2), "active": point >= need})
                    else:
                        options.append({"effect": line})
                gems = []
                for gem in slot.get("Gems") or []:
                    gem_elements = tooltip.parse(gem.get("Tooltip"))
                    gem_name = next(
                        (clean(e.value) for e in gem_elements if e.type == "NameTagBox"), None
                    )
                    gem_parts = tooltip.part_boxes(gem_elements)
                    gems.append(
                        compact(
                            {
                                "index": gem.get("Index"),
                                "name": gem_name,
                                "grade": gem.get("Grade"),
                                "active": gem.get("IsActive"),
                                "effects": " · ".join(gem_parts.get("젬 효과", [])) or None,
                            }
                        )
                    )
                core.update(
                    compact(
                        {
                            "willpower": " ".join(parts.get("코어 공급 의지력", [])) or None,
                            "options": options,
                            "condition": parts.get("코어 옵션 발동 조건"),
                            "gems": gems,
                        }
                    )
                )
                if detail == "full":
                    core["tooltip"] = tooltip.flatten(elements)
            cores.append(core)

        effects = [
            compact({"name": e.get("Name"), "level": e.get("Level"), "effect": clean(e.get("Tooltip"))})
            for e in block.get("Effects") or []
        ]
        if detail == "brief":
            return compact(
                {
                    "cores": [
                        f"{c.get('order')}의 {c.get('celestial')} · {c.get('core')} ({c.get('grade')} {c.get('points')}P)"
                        for c in cores
                    ],
                    "effects": " · ".join(f"{e.get('effect')} (Lv{e.get('level')})" for e in effects),
                }
            )
        return compact({"cores": cores, "effects": effects})

    # ------------------------------------------------------------------
    # cosmetic and misc sections
    # ------------------------------------------------------------------

    def _avatars(self, detail: str, match: list[str] | None) -> list[Any]:
        out: list[Any] = []
        for avatar in self.raw.get("ArmoryAvatars") or []:
            name = clean(avatar.get("Name"))
            if not _keep([avatar.get("Type"), name], match):
                continue
            if detail == "brief":
                out.append(f"{avatar.get('Type')} {name} ({avatar.get('Grade')})")
                continue
            row = compact(
                {
                    "slot": avatar.get("Type"),
                    "name": name,
                    "grade": avatar.get("Grade"),
                    "set": avatar.get("IsSet") or None,
                    "inner": avatar.get("IsInner") or None,
                }
            )
            if detail == "full":
                row["tooltip"] = tooltip.flatten(tooltip.parse(avatar.get("Tooltip")))
            out.append(row)
        return out

    def _collectibles(self, detail: str, match: list[str] | None) -> list[Any]:
        out: list[Any] = []
        for item in self.raw.get("Collectibles") or []:
            if not _keep([item.get("Type")], match):
                continue
            if detail == "brief":
                out.append(f"{item.get('Type')} {item.get('Point')}/{item.get('MaxPoint')}")
                continue
            row: dict[str, Any] = {
                "type": item.get("Type"),
                "point": item.get("Point"),
                "max": item.get("MaxPoint"),
            }
            if detail == "full":
                row["points"] = [
                    {"name": p.get("PointName"), "point": p.get("Point"), "max": p.get("MaxPoint")}
                    for p in item.get("CollectiblePoints") or []
                ]
            out.append(row)
        return out

    def _colosseums(self, detail: str) -> list[Any]:
        out: list[Any] = []
        for season in (self.raw.get("ColosseumInfo") or {}).get("Colosseums") or []:
            competitive = season.get("Competitive") or {}
            if detail == "brief":
                out.append(
                    f"{season.get('SeasonName')}: {competitive.get('RankName') or '-'} "
                    f"({competitive.get('VictoryCount', 0)}승/{competitive.get('PlayCount', 0)}전)"
                )
                continue
            modes = {}
            for key, value in season.items():
                if isinstance(value, dict):
                    modes[key] = {k: v for k, v in value.items() if not k.endswith("Icon")}
            out.append({"season": season.get("SeasonName"), **modes})
        return out

    # ------------------------------------------------------------------
    # assembled views
    # ------------------------------------------------------------------

    def section(
        self,
        name: str,
        detail: str = "standard",
        match: list[str] | None = None,
        invested_only: bool = True,
    ) -> Any:
        if name == "profile":
            return self.profile()
        if name == "stats":
            return self._stats(detail)
        if name == "equipment":
            return self._gear_section(detail, match, HONED_SLOTS)
        if name == "accessories":
            return self._gear_section(detail, match, INFUSED_SLOTS)
        if name == "misc_equipment":
            return self._gear_section(detail, match, exclude=HONED_SLOTS + INFUSED_SLOTS)
        if name == "engravings":
            return self._engravings(detail, match)
        if name == "gems":
            return self._gems(detail, match)
        if name == "skills":
            return self._skills(detail, match, invested_only)
        if name == "arkpassive":
            return self._arkpassive(detail, match)
        if name == "arkgrid":
            return self._arkgrid(detail, match)
        if name == "avatars":
            return self._avatars(detail, match)
        if name == "collectibles":
            return self._collectibles(detail, match)
        if name == "colosseums":
            return self._colosseums(detail)
        raise ValueError(f"unknown section {name!r}; choose from {', '.join(SECTIONS)}")

    def overview(self) -> dict[str, Any]:
        return compact(
            {
                "character": self.profile(),
                "combat_stats": self._stats("brief"),
                "ark_passive": self._arkpassive("brief", None),
                "equipment": self.section("equipment", "brief"),
                "accessories": self.section("accessories", "brief"),
                "misc_equipment": self.section("misc_equipment", "brief"),
                "engravings": self._engravings("brief", None),
                "gems": self.gem_summary(),
                "ark_grid": self._arkgrid("brief", None),
                "skills": [
                    s.split(" | ")[0] for s in self._skills("brief", None, invested_only=True)
                ],
            }
        )

    def snapshot_doc(self) -> dict[str, Any]:
        """Parsed sections stored by the collector for population statistics."""
        return {
            name: self.section(name, "standard", None, True)
            for name in (
                "profile",
                "stats",
                "equipment",
                "accessories",
                "engravings",
                "gems",
                "skills",
                "arkpassive",
                "arkgrid",
            )
        }


def _size(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False))


def _shrink(sections: dict[str, Any], limit: int) -> list[str]:
    """Halve the longest list section until the payload fits. Returns what was cut."""
    cut: list[str] = []
    while _size(sections) > limit:
        lists = [(k, v) for k, v in sections.items() if isinstance(v, list) and len(v) > 1]
        if not lists:
            break
        key, value = max(lists, key=lambda kv: _size(kv[1]))
        keep = max(1, len(value) // 2)
        sections[key] = value[:keep]
        cut.append(f"{key}: kept {keep} of {len(value)}")
    return cut


class ArmoryService:
    def __init__(self, client: LostarkClient, cache: TtlCache) -> None:
        self._client = client
        self._cache = cache

    async def load(self, name: str, *, refresh: bool = False) -> tuple[Armory, Any]:
        path = f"/armories/characters/{quote_name(name)}"

        async def fetch() -> Armory:
            raw = await self._client.get(path)
            if not raw:
                raise LostarkError(
                    f"No character named {name.strip()!r}.", kind="not_found", http_status=200, path=path
                )
            return Armory(raw)

        fetched = await self._cache.get(f"armory:{name.strip()}", TTL_ARMORY, fetch, refresh=refresh)
        return fetched.value, fetched

    async def overview(self, name: str, *, refresh: bool = False) -> dict[str, Any]:
        armory, fetched = await self.load(name, refresh=refresh)
        return {
            "as_of_kst": kst_iso(),
            "cache": fetched.meta(),
            **armory.overview(),
            "drill_down": (
                "character_detail(name, sections=[...], detail='brief'|'standard'|'full', "
                "match=[...]) reads any part in depth from the same cached data at no quota cost."
            ),
        }

    async def detail(
        self,
        name: str,
        sections: list[str],
        *,
        detail: str = "standard",
        match: list[str] | None = None,
        invested_only: bool = True,
        refresh: bool = False,
    ) -> dict[str, Any]:
        if detail not in DETAIL_LEVELS:
            raise ValueError(f"detail must be one of {DETAIL_LEVELS}")
        unknown = [s for s in sections if s not in SECTIONS]
        if unknown:
            raise ValueError(f"unknown sections {unknown}; choose from {', '.join(SECTIONS)}")
        if not sections:
            raise ValueError("pick at least one section")

        armory, fetched = await self.load(name, refresh=refresh)

        def build(level: str) -> dict[str, Any]:
            return {s: armory.section(s, level, match, invested_only) for s in sections}

        notices: list[str] = []
        body = build(detail)
        if detail == "full" and _size(body) > MAX_RESPONSE_CHARS:
            body = build("standard")
            notices.append(
                "detail='full' exceeded the response budget; returned 'standard'. "
                "Narrow with match=[...] or fewer sections to get full tooltips."
            )
        cut = _shrink(body, MAX_RESPONSE_CHARS)
        if cut:
            notices.append("Response trimmed to fit: " + "; ".join(cut) + ". Narrow with match=[...].")

        out = compact(
            {
                "name": armory.name,
                "as_of_kst": kst_iso(),
                "cache": fetched.meta(),
                "detail": detail,
                "match": match,
            }
        )
        # Sections stay even when empty, so "nothing matched" is visible.
        out.update(body)
        if notices:
            out["notices"] = notices
        return out

    async def roster(self, name: str, *, refresh: bool = False) -> dict[str, Any]:
        path = f"/characters/{quote_name(name)}/siblings"

        async def fetch() -> list[dict[str, Any]]:
            raw = await self._client.get(path)
            if not raw:
                raise LostarkError(
                    f"No character named {name.strip()!r}.", kind="not_found", http_status=200, path=path
                )
            return raw

        fetched = await self._cache.get(f"roster:{name.strip()}", TTL_ROSTER, fetch, refresh=refresh)
        servers: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in fetched.value:
            servers[row.get("ServerName") or "?"].append(
                compact(
                    {
                        "name": row.get("CharacterName"),
                        "class": row.get("CharacterClassName"),
                        "item_level": num(row.get("ItemAvgLevel")),
                        "character_level": row.get("CharacterLevel"),
                        "queried": True if row.get("CharacterName") == name.strip() else None,
                    }
                )
            )
        for rows in servers.values():
            rows.sort(key=lambda r: r.get("item_level") or 0, reverse=True)
        return {
            "as_of_kst": kst_iso(),
            "cache": fetched.meta(),
            "count": len(fetched.value),
            "servers": dict(servers),
            "note": (
                "Roster item levels can differ from the character profile by 0.01; "
                "character_overview has the authoritative value."
            ),
        }
