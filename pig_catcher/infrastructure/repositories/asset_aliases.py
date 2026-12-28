"""把本群持有物的简称和收藏号还原为原有选择器，先消歧再判断能否操作。"""

from __future__ import annotations

import re

from ...domain.character_aliases import character_pigs
from ...domain.errors import AmbiguousFoodSelectorError, AmbiguousPigSelectorError
from ...domain.models import AssetSelector
from ..database import DatabaseSession

_BARE_CODE = re.compile(r"[A-Za-z0-9]{8}")
_EDITION = re.compile(r"[0-9]{8}")
_DOTS = str.maketrans("", "", "·・･•∙‧⋅")


def _compact(text: str) -> str:
    return "".join(text.translate(_DOTS).split()).casefold()


async def resolve_owned_selector(
    session: DatabaseSession, *, player_id: str, selector: AssetSelector, pig: bool,
) -> AssetSelector:
    """精确名保留自动选择逻辑。简称本身不等于显式指定编号，也不能绕过收藏保护。"""

    table = "pig_instances" if pig else "food_instances"
    held = "instance.owner_player_id = ? AND instance.state IN ('active', 'locked-for-trade')"
    code = selector.short_code
    bare_code = code is None and _BARE_CODE.fullmatch(selector.name) is not None
    roles = character_pigs(selector.name) if pig else None
    if bare_code and roles is not None:
        # Tsukushi 等罗马名也正好八位。持有相同旧编号时仍按编号定位。
        bare_code = await session.fetch_one(
            f"SELECT 1 FROM pig_instances AS instance WHERE {held} AND instance.short_code COLLATE NOCASE = ?",
            (player_id, selector.name),
        ) is not None
    conditions = [held]
    parameters: list[object] = [player_id]
    if bare_code:
        code = selector.name.upper()
    else:
        token = _compact(selector.name)
        if not token:
            return selector
        # 只读持有的不同名字。尚未过滤占用、锁定与收藏，避免简称悄悄落到另一只身上。
        names = [
            str(row[0]) for row in await session.fetch_all(
                f"SELECT DISTINCT display_name_snapshot FROM {table} AS instance WHERE {held}", (player_id,)
            )
        ]
        if selector.name in names:
            matches = [selector.name]
        else:
            compact = [(name, _compact(name)) for name in names]
            matches = [name for name, key in compact if key == token]
            if not matches:
                # 称呼等值命中后禁止退回任意子串，例如“灯”不应误选灯笼照月猪。
                matches = (
                    [name for name in names if name in roles]
                    if roles is not None else [name for name, key in compact if token in key]
                )
        if not matches:
            return selector
        if code is None and len(matches) == 1 and _compact(matches[0]) == token:
            return AssetSelector(name=matches[0])
        conditions.append("instance.display_name_snapshot IN (" + ",".join("?" for _ in matches) + ")")
        parameters.extend(matches)

    edition = "ed.edition_number" if pig else "NULL"
    join = (
        "LEFT JOIN pig_editions AS ed ON ed.pig_instance_id=instance.pig_instance_id "
        "AND ed.scope_id=instance.scope_id" if pig else ""
    )
    if code is not None:
        by_code = "instance.short_code COLLATE NOCASE = ?"
        parameters.append(code)
        if pig and _EDITION.fullmatch(code):
            by_code += " OR ed.edition_number = ?"
            parameters.append(int(code))
        conditions.append(f"({by_code})")

    rows = await session.fetch_all(
        f"""
        SELECT instance.display_name_snapshot AS name, instance.short_code, {edition} AS edition
        FROM {table} AS instance {join}
        WHERE {" AND ".join(conditions)}
        ORDER BY name, edition, instance.short_code
        LIMIT 9
        """,
        parameters,
    )
    if not rows:
        return selector
    if len(rows) > 1:
        choices = []
        for row in rows[:8]:
            number = f"{row['edition']:08d}" if row["edition"] is not None else row["short_code"]
            choices.append(f"{row['name']}#{number}")
        if len(rows) > 8:
            choices.append("还有更多，请补充名称缩小范围。")
        message = "匹配到多只猪猪" if pig else "匹配到多份美食"
        error = AmbiguousPigSelectorError if pig else AmbiguousFoodSelectorError
        raise error(f"{message}，请复制其中一个完整名称和编号重试。\n" + "\n".join(choices))
    return AssetSelector(name=rows[0]["name"], short_code=rows[0]["short_code"] if code else None)
