"""给玩家看的获取条件。直接沿用抓猪的节日窗口、模板和联动奖池。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .christmas import CHRISTMAS_END, CHRISTMAS_START, SANTA_CHANCE, SANTA_PIG_ID
from .food_lottery import HINA_PIG_TEMPLATE_ID, LOTTERY_PRIZES
from .mid_autumn import (
    MID_AUTUMN_CATCH_UP_CHANCE,
    MID_AUTUMN_END,
    MID_AUTUMN_PIG_IDS,
    MID_AUTUMN_START,
)
from .mirror_food import MATCHA_PIG_NAMES
from .mirrors import MIRRORS
from .sp_bands import SP_BY_NAME
from .special_content import KFC_PIG_TEMPLATE_ID, is_crazy_thursday
from .tour_catalog import THEMES_BY_ID

if TYPE_CHECKING:
    from ..services.gameplay import CatalogEntry


@dataclass(frozen=True, slots=True)
class PigSource:
    label: str
    condition: str
    action: str
    tip: str = ""


def _festival(santa: bool, now: datetime) -> PigSource:
    start, end = (CHRISTMAS_START, CHRISTMAS_END) if santa else (MID_AUTUMN_START, MID_AUTUMN_END)
    dates = f"北京时间 {start:%Y.%m.%d} 至 {end - timedelta(days=1):%m.%d}"
    if now < start:
        return PigSource("尚未开始", f"{dates} 开放普通抓猪。", "/抓猪状态")
    if now >= end:
        return PigSource(
            "活动已结束", f"{dates} 曾开放，当前普通抓猪不会出现。", "/道具背包", "若有猪猪自选券，可在背包查看用法。"
        )
    chance = SANTA_CHANCE if santa else MID_AUTUMN_CATCH_UP_CHANCE
    target = "圣诞老人猪" if santa else "三只中秋猪中的一只"
    return PigSource("节日限定", f"普通抓到五星时，有 {chance:.0%} 的概率获得{target}。", "/抓猪", dates)


def source_for(
    entry: CatalogEntry,
    *,
    now: datetime,
    tour_enabled: bool = True,
    catching_enabled: bool = True,
) -> PigSource:
    if not entry.is_public and not entry.discovered:
        return PigSource("尚未发现", "本群专属猪，获得后可查看详情。", "/抓猪" if catching_enabled else "")
    if not catching_enabled:
        return PigSource("抓猪已关闭", "本群当前未开放普通抓猪。", "/猪猪图鉴")
    if entry.collection_id == "mirror" and entry.template_id.startswith("pig-mirror-"):
        spec = MIRRORS.get(entry.template_id.removeprefix("pig-mirror-"))
        if spec and spec.key == "alice":
            return PigSource(
                "萝莉奇镜", spec.condition, "/抓猪状态",
                "正常抓猪即可，不能用线索追踪。每次直接抓到赠送存档点苏打冻，首次捕获解锁装扮。",
            )
        if spec:
            extra = (
                "其他时段不能点名报时猪。"
                if spec.key == "clock" else f"其他天气发 /抓猪 {spec.name}，用 1 件追踪，概率 0.08%。"
            )
            return PigSource(
                "奇镜猪猪",
                spec.condition,
                f"/猪猪派遣 自动 {spec.route}",
                f"符合条件时发 /抓猪，概率 0.03%。有{spec.clue}自动用 1 件，概率升至 0.15%。{extra}",
            )
    if entry.collection_id == "sp" and entry.display_name in SP_BY_NAME:
        band = THEMES_BY_ID[SP_BY_NAME[entry.display_name].band].band_name
        if not tour_enabled:
            return PigSource("巡演已关闭", "暂时不能通过巡演新增机会，已攒的机会保留。", "/猪猪图鉴 SP")
        return PigSource(
            "SP 乐队",
            f"{band} 三站各有至少 3 位不同成员，总评 A 及以上得 5 次邂逅机会。",
            f"/猪猪巡演 自动 {band}",
            "发 /猪猪巡演 确认 跑完三站。轮到本团时，正常抓猪就有机会额外遇到。",
        )
    if entry.template_id == SANTA_PIG_ID or entry.template_id in MID_AUTUMN_PIG_IDS:
        return _festival(entry.template_id == SANTA_PIG_ID, now)
    if entry.template_id == KFC_PIG_TEMPLATE_ID:
        active = is_crazy_thursday(now, timezone_name="Asia/Shanghai")
        return PigSource(
            "今日可抓" if active else "等到周四",
            "北京时间每周四全天，普通抓猪有机会遇到。",
            "/抓猪" if active else "/道具背包",
            "" if active else "其他日期可查看是否有猪猪自选券。",
        )
    if entry.template_id == HINA_PIG_TEMPLATE_ID:
        weight = next(p.weight for p in LOTTERY_PRIZES if p.prize_id == "hina-guest")
        chance = weight / sum(p.weight for p in LOTTERY_PRIZES)
        return PigSource(
            "乐队联动",
            "普通抓到五星时有机会遇到冰川日菜的天才猪。",
            "/抓猪",
            f"吃「熠～噜猪绿芯小猪派」也有 {chance:.2%} 的概率获得。",
        )
    if entry.rarity == 6 and entry.template_id.endswith(("-xixi", "-daniya")):
        return PigSource(
            "群专属",
            "在本群抓到六星时有机会遇到。",
            "/抓猪",
            "吃粑粑柑后，下次抓到西西猪和达妮娅猪的概率各为 50%。生日蛋糕会各送一只。",
        )
    if entry.rarity == 5 and entry.display_name in MATCHA_PIG_NAMES:
        return PigSource(
            "联动可遇",
            "普通抓到五星时有机会遇到。",
            "/抓猪",
            "吃翠玉抹茶芭菲后有 10 次专属机会。抽到五星时，只会出现抹茶猪咪、黄瓜猪或墨提斯猪。",
        )
    if entry.collection_name:
        return PigSource(
            "联动可遇",
            f"普通抓到{entry.rarity}星时，有机会遇到{entry.collection_name}的这只猪。",
            "/抓猪",
            "吃猪猪白菜炖粉条，下次普通抓猪必出联动猪，具体成员随机。",
        )
    return PigSource(
        "常驻" if entry.is_public else "群专属", f"在本群普通抓到{entry.rarity}星时，有机会遇到这只猪。", "/抓猪"
    )
