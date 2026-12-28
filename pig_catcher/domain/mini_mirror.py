"""萝莉奇镜的群时段、普通六星占比和新抓小体型。"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from math import ceil

from .enums import Rarity
from .gameplay import PIG_BASE_VALUES, PigAttributes
from .mirrors import local_time

ALICE_TEMPLATE_ID = "pig-mirror-alice"
ALICE_SERIES = "mirror:alice"
MINI_LABEL = "奇镜小体型"


def natural_until(scope_id: str, now: datetime) -> datetime | None:
    """每群每档固定一次判定，换日和重启都不依赖玩家的抓取顺序。"""
    local = local_time(now)
    if local.hour not in (0, 9, 12, 19):
        return None
    start = local.replace(minute=0, second=0, microsecond=0)
    key = f"mini-mirror|{scope_id}|{start.isoformat()}".encode()
    return start + timedelta(hours=1) if int.from_bytes(sha256(key).digest(), "big") % 10 == 0 else None


@dataclass(frozen=True, slots=True)
class MiniStatus:
    now: datetime
    natural_until: datetime | None
    feast_until: datetime | None

    @property
    def until(self) -> datetime | None:
        return self.feast_until or self.natural_until

    @property
    def active(self) -> bool:
        return self.until is not None

    @property
    def rate_percent(self) -> int:
        return 30 if self.feast_until else 10 if self.natural_until else 0

    @property
    def label(self) -> str:
        until = self.until
        if not until:
            return "萝莉奇镜未开启 · 六星中爱丽丝 0%"
        remaining = ceil((until - self.now).total_seconds() / 60)
        return (
            f"萝莉奇镜 · 剩余 {remaining} 分钟 · 六星中爱丽丝 {self.rate_percent}%"
            + (" · 苏打冻加成" if self.feast_until else "")
        )


def shrink_pig(attrs: PigAttributes, rarity: Rarity) -> PigAttributes:
    """缩小物理尺寸，保留个体差异。小巧区间避开极限迷你成就线。"""
    size = round(0.12 + 0.19 * attrs.size_percentile, 6)
    weight = round(0.15 + 0.19 * attrs.weight_percentile, 6)
    return PigAttributes(
        size_value=round(12 + 12 * attrs.size_percentile, 6),
        weight_value=round(2 + 6 * attrs.weight_percentile, 6),
        size_percentile=size,
        weight_percentile=weight,
        fat_ratio=attrs.fat_ratio,
        official_value=round(PIG_BASE_VALUES[rarity] * (0.70 + 0.60 * size) * (0.70 + 0.70 * weight)),
    )
