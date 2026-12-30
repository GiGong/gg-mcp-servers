"""Population statistics over collected snapshots.

The sample is the operator's own list of names, not an official ranking, and
every response says how large it is and how old.
"""

from __future__ import annotations

import collections
import re
import statistics
from typing import Any, Iterable

from .armory import COMBAT_STATS, INFUSION_EFFECT, POLISH_EFFECT
from .fields import compact, epoch_to_kst, kst_iso
from .snapshots import SnapshotStore

ASPECTS = (
    "summary",
    "build",
    "arkpassive",
    "engravings",
    "skills",
    "gems",
    "stats",
    "accessories",
    "arkgrid",
    "equipment",
)

_RE_EFFECT = re.compile(r"^(.+?)\s*\+\s*([\d.,]+%?)$")


def _dist(values: Iterable[float | None]) -> dict[str, float] | None:
    data = sorted(v for v in values if v is not None)
    if not data:
        return None
    if len(data) == 1:
        return {"n": 1, "median": data[0]}
    q1, q2, q3 = statistics.quantiles(data, n=4, method="inclusive")
    return {
        "n": len(data),
        "min": data[0],
        "p25": round(q1, 2),
        "median": round(q2, 2),
        "p75": round(q3, 2),
        "max": data[-1],
    }


def _share(counter: collections.Counter, n: int, top: int) -> list[dict[str, Any]]:
    return [
        {"value": value, "count": count, "pct": round(count / n * 100, 1)}
        for value, count in counter.most_common(top)
    ]


def _split_effect(line: str) -> tuple[str, str]:
    match = _RE_EFFECT.match(line)
    return (match.group(1), match.group(2)) if match else (line, "")


def no_data(classes_collected: dict[str, int]) -> dict[str, Any]:
    return {
        "error": True,
        "kind": "no_data",
        "message": (
            "No collected snapshots match. Add names to the rankers file and run "
            "`gg-mcp-lostark collect`."
        ),
        "classes_collected": classes_collected,
    }


def build_stats(
    store: SnapshotStore,
    *,
    aspect: str,
    character_class: str | None,
    min_item_level: float | None = None,
    build: str | None = None,
    max_age_days: float | None = 30,
    top: int = 10,
) -> dict[str, Any]:
    if aspect not in ASPECTS:
        raise ValueError(f"aspect must be one of {ASPECTS}")
    rows = store.latest(
        character_class=character_class,
        min_item_level=min_item_level,
        max_age_days=max_age_days,
        build=build,
    )
    if not rows:
        return no_data(store.classes())

    docs = [doc for doc, _ in rows]
    n = len(docs)
    body = _ASPECT_FUNCS[aspect](docs, n, top)
    oldest, newest = min(f for _, f in rows), max(f for _, f in rows)
    return compact(
        {
            "as_of_kst": kst_iso(),
            "aspect": aspect,
            "filters": compact(
                {
                    "class": character_class,
                    "min_item_level": min_item_level,
                    "build": build,
                    "max_age_days": max_age_days,
                }
            ),
            "sample": {
                "n": n,
                "oldest_snapshot_kst": epoch_to_kst(oldest),
                "newest_snapshot_kst": epoch_to_kst(newest),
                "note": (
                    "Sample = names listed in the rankers file and collected locally; not an "
                    "official ranking. Small samples swing widely."
                ),
            },
            **body,
        }
    )


def _summary(docs, n, top):
    profiles = [d.get("profile") or {} for d in docs]
    return {
        "item_level": _dist(p.get("item_level") for p in profiles),
        "combat_power": _dist(p.get("combat_power") for p in profiles),
        "builds": _share(collections.Counter(p.get("build") or "?" for p in profiles), n, top),
    }


def _build(docs, n, top):
    return {
        "builds": _share(
            collections.Counter((d.get("profile") or {}).get("build") or "?" for d in docs), n, top
        )
    }


def _arkpassive(docs, n, top):
    styles: collections.Counter = collections.Counter()
    points: dict[str, list[float]] = collections.defaultdict(list)
    for doc in docs:
        block = doc.get("arkpassive") or {}
        for name, value in (block.get("points") or {}).items():
            points[name].append(value)
        styles.update(s.get("name") for s in block.get("styles") or [] if s.get("learned"))
    return {"points": {k: _dist(v) for k, v in points.items()}, "styles": _share(styles, n, top * 2)}


def _engravings(docs, n, top):
    picks: collections.Counter = collections.Counter()
    detail: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for doc in docs:
        for e in doc.get("engravings") or []:
            if isinstance(e, dict):
                picks[e.get("name")] += 1
                detail[e.get("name")][f"{e.get('grade')} Lv{e.get('level')}"] += 1
    return {
        "engravings": [
            {**row, "grades": dict(detail[row["value"]].most_common(4))}
            for row in _share(picks, n, top)
        ]
    }


def _skills(docs, n, top):
    usage: collections.Counter = collections.Counter()
    levels: dict[str, list[int]] = collections.defaultdict(list)
    tripods: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for doc in docs:
        for s in doc.get("skills") or []:
            if not isinstance(s, dict):
                continue
            name = s.get("name")
            usage[name] += 1
            levels[name].append(s.get("level") or 0)
            combo = " / ".join(t.get("name", "") for t in s.get("tripods") or [])
            if combo:
                tripods[name][combo] += 1
    rows = []
    for name, count in usage.most_common(top * 2):
        rows.append(
            compact(
                {
                    "skill": name,
                    "pct": round(count / n * 100, 1),
                    "median_level": statistics.median(levels[name]),
                    "tripods": _share(tripods[name], count, 3),
                }
            )
        )
    return {"skills": rows}


def _gems(docs, n, top):
    per_skill: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    levels: collections.Counter = collections.Counter()
    for doc in docs:
        for g in (doc.get("gems") or {}).get("gems") or []:
            label = f"{g.get('level')}레벨 {g.get('kind')}"
            levels[label] += 1
            if g.get("skill"):
                per_skill[g["skill"]][g.get("slot")] += 1
    skills = sorted(
        (
            {
                "skill": skill,
                "pct_by_slot": {slot: round(c / n * 100, 1) for slot, c in slots.most_common()},
            }
            for skill, slots in per_skill.items()
        ),
        key=lambda r: -sum(r["pct_by_slot"].values()),
    )
    return {
        "gems_per_character": round(sum(levels.values()) / n, 1),
        "levels": [{"gem": k, "avg_per_character": round(v / n, 2)} for k, v in levels.most_common(top)],
        "skills": skills[: top * 2],
    }


def _stats(docs, n, top):
    values: dict[str, list[float]] = collections.defaultdict(list)
    for doc in docs:
        for s in (doc.get("stats") or {}).get("stats") or []:
            if s.get("type") in COMBAT_STATS:
                values[s["type"]].append(s.get("value"))
    return {"combat_stats": {k: _dist(v) for k, v in values.items()}}


def _effects(items: list[dict[str, Any]], key: str, top: int) -> dict[str, Any]:
    """How often each effect appears among the pieces that have any.

    One piece can roll the same effect more than once; it still counts once.
    """
    holders: collections.Counter = collections.Counter()
    values: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    rolled = 0
    for item in items:
        body = (item.get("effects") or {}).get(key) or []
        rolled += bool(body)
        pairs = [_split_effect(line) for line in body]
        holders.update({name for name, _ in pairs})
        for name, value in pairs:
            if value:
                values[name][value] += 1
    return {
        "pieces": len(items),
        "pieces_with_effects": rolled,
        "effects": [
            {
                "effect": name,
                "pct_of_pieces_with_effects": round(count / rolled * 100, 1),
                "values": dict(values[name].most_common(4)),
            }
            for name, count in holders.most_common(top)
        ],
    }


def _pieces(docs, section: str) -> list[dict[str, Any]]:
    return [item for doc in docs for item in doc.get(section) or []]


def _accessories(docs, n, top):
    items = _pieces(docs, "accessories")
    by_slot: dict[str, list] = collections.defaultdict(list)
    for item in items:
        by_slot[item.get("slot")].append(item.get("infusion"))
    return {
        "infusion_by_slot": {slot: _dist(v) for slot, v in by_slot.items()},
        "polish": _dist(i.get("polish") or 0 for i in items),
        "infusion_effects": _effects(items, INFUSION_EFFECT, top),
        "polish_effects": _effects(items, POLISH_EFFECT, top),
    }


def _arkgrid(docs, n, top):
    per_slot: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for doc in docs:
        for core in (doc.get("arkgrid") or {}).get("cores") or []:
            slot = f"{core.get('order')}의 {core.get('celestial')}"
            per_slot[slot][f"{core.get('core')} ({core.get('grade')})"] += 1
    return {"cores": {slot: _share(counter, n, 4) for slot, counter in per_slot.items()}}


def _equipment(docs, n, top):
    items = _pieces(docs, "equipment")
    by_slot: dict[str, list] = collections.defaultdict(list)
    for item in items:
        by_slot[item.get("slot")].append(item.get("refine"))
    return {
        "refine_by_slot": {slot: _dist(v) for slot, v in by_slot.items()},
        "polish": _dist(i.get("polish") or 0 for i in items),
        "polish_effects": _effects(items, POLISH_EFFECT, top),
    }


_ASPECT_FUNCS = {
    "summary": _summary,
    "build": _build,
    "arkpassive": _arkpassive,
    "engravings": _engravings,
    "skills": _skills,
    "gems": _gems,
    "stats": _stats,
    "accessories": _accessories,
    "arkgrid": _arkgrid,
    "equipment": _equipment,
}
