"""2026 圣诞活动。只有抓取与出餐限时，库存大餐不设过期时间。"""

from datetime import datetime, timedelta, timezone

from .food_lottery import validated_roll

_BEIJING = timezone(timedelta(hours=8))
CHRISTMAS_START = datetime(2026, 12, 25, tzinfo=_BEIJING)
CHRISTMAS_END = datetime(2027, 1, 1, tzinfo=_BEIJING)
SANTA_PIG_ID = "pig-christmas-2026-santa"
FEAST_ID = "food-christmas-2026-feast"
FEAST_EFFECT = "christmas-feast-2026"
SANTA_CHANCE = 0.50
GIFT_WEIGHTS = ((4, 20), (5, 65), (6, 15))
COIN_PACKS = (1000, 2000, 3000, 5000)


def christmas_active(now: datetime) -> bool:
    if now.utcoffset() is None:
        raise ValueError("圣诞活动时间必须带时区")
    return CHRISTMAS_START <= now < CHRISTMAS_END


def santa_cooking(template_id: str, now: datetime) -> bool:
    return template_id == SANTA_PIG_ID and christmas_active(now)


def gift_kind(roll: float) -> str:
    value = validated_roll(roll)
    if value < 0.30:
        return "pig"
    if value < 0.60:
        return "food"
    return "item" if value < 0.80 else "coin"


def gift_rarity(roll: float, available: set[int]) -> int:
    """只在本群有合法素材的档位之间按比例分配。"""
    value = validated_roll(roll)
    total = sum(weight for star, weight in GIFT_WEIGHTS if star in available)
    cumulative = 0
    for star, weight in GIFT_WEIGHTS:
        if star in available:
            cumulative += weight
            if value < cumulative / total:
                return star
    raise ValueError("当前没有可用奖励档位")
