"""Category catalog for the market (거래소).

The search API requires a numeric CategoryCode and answers 400 with an empty
body without one. The catalog from /markets/options maps the names a person
would use onto those codes. It changes only with game updates, so it is cached
for a day.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .cache import TTL_OPTIONS, TtlCache
from .client import LostarkClient, LostarkError


def norm(text: str) -> str:
    return "".join(str(text).split()).lower()


@dataclass(frozen=True)
class Category:
    code: int
    name: str
    parent_code: int | None = None
    parent_name: str | None = None

    @property
    def label(self) -> str:
        return f"{self.parent_name} > {self.name}" if self.parent_name else self.name

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "name": self.label}


def _categories(raw: dict[str, Any]) -> list[Category]:
    out: list[Category] = []
    for parent in raw.get("Categories") or []:
        parent_cat = Category(int(parent["Code"]), str(parent["CodeName"]))
        out.append(parent_cat)
        for sub in parent.get("Subs") or []:
            out.append(Category(int(sub["Code"]), str(sub["CodeName"]), parent_cat.code, parent_cat.name))
    return out


def _resolve_category(categories: list[Category], value: Any) -> Category:
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        code = int(value)
        for cat in categories:
            if cat.code == code:
                return cat
        raise LostarkError(
            f"Unknown market category code {code}.",
            kind="bad_request",
            candidates=[c.as_dict() for c in categories],
        )
    wanted = norm(str(value).split(">")[-1])
    exact = [c for c in categories if norm(c.name) == wanted]
    if len(exact) == 1:
        return exact[0]
    partial = exact or [c for c in categories if wanted in norm(c.name)]
    if len(partial) == 1:
        return partial[0]
    raise LostarkError(
        f"Category {value!r} is {'ambiguous' if partial else 'unknown'} in the market.",
        kind="bad_request",
        candidates=[c.as_dict() for c in (partial or categories)],
    )


class Catalog:
    def __init__(self, client: LostarkClient, cache: TtlCache) -> None:
        self._client = client
        self._cache = cache

    async def market_categories(self) -> list[Category]:
        fetched = await self._cache.get(
            "options:market", TTL_OPTIONS, lambda: self._client.get("/markets/options")
        )
        return _categories(fetched.value or {})

    async def market_category(self, value: Any) -> Category:
        return _resolve_category(await self.market_categories(), value)
