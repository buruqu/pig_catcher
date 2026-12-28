"""按当前玩家可见的图鉴查找获取方式，不读取任何未发现的私有图像。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime

from ..domain.character_aliases import character_pigs
from ..domain.errors import DomainValidationError
from ..domain.mirrors import MIRRORS
from ..domain.pig_sources import PigSource, source_for
from ..domain.tour_catalog import THEME_ALIASES, THEMES
from .gameplay import CatalogEntry, CatalogPage

GUIDE_HELP = (
    "【猪猪百科】按猪名、角色或乐队查获取条件\n"
    "/猪猪百科 日菜\n/猪猪百科 奇镜\n/猪猪百科 SP\n"
    "看还缺哪只 → /猪猪图鉴 未收集 第1页\n"
    "分开看 → /猪猪百科 SP 第2页"
)
_PAGE = re.compile(r"(?:^|\s+)第([0-9]{1,5})页$")
_PAGE_SIZE = 6
_MIRROR_IDS = {f"pig-mirror-{key}" for key in MIRRORS}


def _search_key(value: str) -> str:
    key = unicodedata.normalize("NFKC", value).casefold()
    return "".join(c for c in key if c.isalnum())


# 先比对完整的团名或团名简称。pp 也是 Poppin 和 Happy 中的连续字母。
_BAND_QUERIES = {
    _search_key(token): _search_key(theme.band_name)
    for theme in THEMES
    for token in (theme.theme_id, theme.band_name, *THEME_ALIASES[theme.theme_id])
}


def _match_rank(entry: CatalogEntry, key: str, roles: frozenset[str] | None) -> int:
    # 不把未发现的群专属模板、标签或描述作为搜索提示。
    if not (entry.is_public or entry.discovered):
        return 0
    name = _search_key(entry.display_name)
    if key == name:
        return 3
    if key == "sp":
        return 2 if entry.collection_id == "sp" else 0
    character = _search_key(entry.character_name)
    band = _search_key(entry.collection_name)
    if key in _BAND_QUERIES:
        return 2 if band == _BAND_QUERIES[key] else 0
    if roles is not None:
        return 2 if entry.display_name in roles else 0
    mirror_character = entry.collection_id == "mirror" and character and len(key) > 2
    if (band == "pastelpalettes" or mirror_character) and key.startswith("pp") and not key.startswith("ppp"):
        key = key[2:] or band
    if key in {name.removeprefix("sp"), character, band}:
        return 2
    if key in name or key in band or key in character:
        return 1
    if character and key.endswith("猪") and len(key) >= 2 and character.endswith(key[:-1]):
        return 1
    return 0


@dataclass(frozen=True, slots=True)
class GuideResult:
    page: CatalogPage
    sources: tuple[PigSource, ...]
    heading: str
    next_page: str

    @property
    def commands(self) -> str:
        actions = dict.fromkeys(source.action for source in self.sources if source.action)
        if self.next_page:
            actions[self.next_page] = None
        return "\n".join(actions)

    @property
    def text(self) -> str:
        lines = [f"【猪猪百科】{self.heading}"]
        for entry, info in zip(self.page.entries, self.sources, strict=True):
            lines.append(f"{entry.rarity}星 {entry.display_name} · {info.label}")
            lines.extend(s for s in (info.condition, info.tip, info.action) if s)
        if self.next_page:
            lines.append(self.next_page)
        return "\n".join(lines)


def lookup(
    page: CatalogPage,
    stage: CatalogPage,
    query: str,
    *,
    now: datetime,
    tour_enabled: bool,
    catching_enabled: bool,
    mirror: CatalogPage | None = None,
) -> GuideResult:
    query = " ".join(query.split())
    page_match = _PAGE.search(query)
    number = int(page_match[1]) if page_match else 1
    keyword = query[: page_match.start()].strip() if page_match else query
    key = _search_key(keyword)
    if not key or len(keyword) > 60 or number < 1:
        raise DomainValidationError("请填写猪名、角色名或乐队名，例如 /猪猪百科 日菜。")
    entries = [e for e in (*page.entries, *stage.entries) if e.collection_id != "mirror"]
    if mirror is not None:
        entries.extend(e for e in mirror.entries if e.collection_id == "mirror" and e.template_id in _MIRROR_IDS)
    roles = character_pigs(keyword)
    hits = [(rank, entry) for entry in entries if (rank := _match_rank(entry, key, roles))]
    if not hits:
        raise DomainValidationError("没找到可公开查询的猪猪。用 /猪猪图鉴 未收集 第1页 看看猪名。")
    if any(rank == 3 for rank, _ in hits):
        hits = [pair for pair in hits if pair[0] == 3]
    hits.sort(key=lambda pair: -pair[0])
    pages = (len(hits) + _PAGE_SIZE - 1) // _PAGE_SIZE
    if number > pages:
        raise DomainValidationError(f"本次查询共 {pages} 页。")
    start = (number - 1) * _PAGE_SIZE
    entries = tuple(e for _, e in hits[start : start + _PAGE_SIZE])
    sources = tuple(
        source_for(
            e,
            now=now,
            tour_enabled=tour_enabled,
            catching_enabled=catching_enabled,
        )
        for e in entries
    )
    heading = f"共 {len(hits)} 项" + (f" · 第 {number}/{pages} 页" if pages > 1 else "")
    return GuideResult(
        page=replace(page, entries=entries, total_count=len(hits), collections=()),
        sources=sources,
        heading=heading,
        next_page=f"/猪猪百科 {key} 第{number + 1}页" if number < pages else "",
    )
