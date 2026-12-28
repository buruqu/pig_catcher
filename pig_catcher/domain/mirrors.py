"""奇镜图鉴、三款线索猪与本群的游戏天气。时间以有效抓猪指令的时间为准。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zlib import crc32

BEIJING = timezone(timedelta(hours=8))
CLUE_CAP = 10
DAILY_CLUE_LIMIT = 5


@dataclass(frozen=True, slots=True)
class MirrorSpec:
    key: str
    name: str
    clue: str
    route: str
    condition: str
    description: str


CLUE_MIRRORS = {
    spec.key: spec
    for spec in (
        MirrorSpec(
            "clock", "报时猪", "黄铜发条", "废旧工坊",
            "仅限北京时间每天 09:47 和 21:47 各一分钟，抓到时自动报「现在是 9：47！」",
            "冰川日菜把怀表贴在耳边，认真听了半天。无论早晚，指针都停在 9:47。",
        ),
        MirrorSpec(
            "storm", "雷晶猪", "雷光石", "回声矿洞",
            "本群雷雨时可能遇到。其他天气可用雷光石点名追踪。",
            "一声闷雷滚进矿洞，头顶的紫色晶簇噼啪亮了起来。它吓得一缩，又装作没事。",
        ),
        MirrorSpec(
            "mist", "雾芽猪", "露珠瓶", "青草近郊",
            "本群起雾时可能遇到。其他天气可用露珠瓶点名追踪。",
            "鼻尖攒了一夜的露水，一声小小的喷嚏，头顶就冒出两片嫩芽。",
        ),
    )
}
MIRROR_BY_ROUTE = {spec.route: spec for spec in CLUE_MIRRORS.values()}
ALICE = MirrorSpec(
    "alice", "爱丽丝猪", "", "",
    "只在本群萝莉奇镜期间从普通六星中出现。自然开启占六星的 10%，苏打冻开启占 30%。",
    "它把掌机里的小小世界存了档。再抬头时，整个牧场都缩成了口袋大小。",
)
MIRRORS = {**CLUE_MIRRORS, ALICE.key: ALICE}
ALICE_DISH = "存档点苏打冻"
ALICE_FOOD_ID = "food-mirror-alice"
_PERIODS = (0, 9, 12, 19)
_WEATHER = (("晴", ""), ("起雾", "mist"), ("雷雨", "storm"))


def local_time(now: datetime) -> datetime:
    if now.tzinfo is None:
        raise ValueError("奇镜时钟必须带时区。")
    return now.astimezone(BEIJING)


def is_clock_minute(now: datetime) -> bool:
    local = local_time(now)
    return local.hour in (9, 21) and local.minute == 47


def _period(scope_id: str, local: datetime) -> tuple[int, int, int]:
    # 各群首档及轮换方向按群固定。四档轮换三种天气，每天能遇到两款天气猪，
    # 同一时间段连续三天也能轮到全部天气。无需持久化、补发或共享随机源。
    seed = crc32(scope_id.encode("utf-8"))
    direction = -1 if seed & 1 else 1
    slot = sum(local.hour >= hour for hour in _PERIODS) - 1
    phase = ((seed >> 1) + direction * (local.toordinal() * len(_PERIODS) + slot)) % len(_WEATHER)
    return phase, direction, _PERIODS[(slot + 1) % len(_PERIODS)]


def current_mirror(scope_id: str, now: datetime) -> str:
    if is_clock_minute(now):
        return "clock"
    phase, _, _ = _period(scope_id, local_time(now))
    return _WEATHER[phase][1]


def weather_label(scope_id: str, now: datetime) -> str:
    local = local_time(now)
    phase, direction, until = _period(scope_id, local)
    weather, key = _WEATHER[phase]
    if is_clock_minute(local):
        return f"{weather} · 报时猪出现至 {local.hour:02d}:48"
    if key:
        return f"{weather}至 {until:02d}:00 · 可遇{MIRRORS[key].name}"
    upcoming, target = _WEATHER[(phase + direction) % len(_WEATHER)]
    return f"{weather} · {until:02d}:00 {upcoming}，可遇{MIRRORS[target].name}"
