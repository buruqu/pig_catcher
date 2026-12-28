"""十团六星应援甜品。沿用已有美食效果，独立于普通料理池和 SP 概率。"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .food_effects import (
    CATCH_DUPLICATION_CHANCE,
    CATCH_REWARD_BONUS,
    COOK_SERVING_BONUS,
    EXTRA_CATCHES,
    NEXT_CATCH_QUALITY,
    NEXT_COOK_QUALITY,
    NEXT_FIVE_SIX_STAR_CATCH,
    NEXT_SIX_STAR_COOK_BONUS,
    NEXT_SIX_STAR_COOK_DUPLICATE,
    SIX_STAR_COOK_FAILURE_RETURN,
    resolve_food_effect,
)
from .sp_bands import SP_BANDS


@dataclass(frozen=True, slots=True)
class SPDessert:
    band: str
    name: str
    effect_id: str
    params: dict

    @property
    def template_id(self) -> str:
        return f"food-sp-{self.band}"

    @property
    def image_relpath(self) -> str:
        return f"sp_art/{self.band}/dish.png"

    @property
    def description(self) -> str:
        return resolve_food_effect(self.effect_id, self.params).summary


SP_DESSERTS = {
    d.band: d
    for d in (
        SPDessert("poppin", "星之奇迹草莓挞", NEXT_CATCH_QUALITY, {"uses": 3, "multiplier": 3}),
        SPDessert(
            "afterglow",
            "绯红落日樱桃派",
            NEXT_FIVE_SIX_STAR_CATCH,
            {"five_star_bonus_percent": 20, "six_star_bonus_percent": 10},
        ),
        SPDessert("pastel", "闪耀偶像蜜桃芭菲", COOK_SERVING_BONUS, {"uses": 5, "multiplier": 1.6}),
        SPDessert("roselia", "苍蓝蔷薇蓝莓慕斯", NEXT_SIX_STAR_COOK_BONUS, {"bonus_percent": 25}),
        SPDessert("hhw", "世界微笑布丁", CATCH_REWARD_BONUS, {"uses": 5, "coin_bonus": 50, "experience_multiplier": 2}),
        SPDessert("morfonica", "蝶梦幻想琥珀糖", NEXT_COOK_QUALITY, {"uses": 3, "shift_percent": 25}),
        SPDessert("ras", "极限音爆黑巧方糕", CATCH_DUPLICATION_CHANCE, {"uses": 3, "chance_percent": 50}),
        SPDessert("mygo", "迷星企鹅蓝盐冰淇淋", EXTRA_CATCHES, {"count": 5}),
        SPDessert(
            "mujica", "终幕人偶红丝绒蛋糕", SIX_STAR_COOK_FAILURE_RETURN, {"uses": 1, "return_chance_percent": 100}
        ),
        SPDessert("yumemita", "无限梦境彩虹可丽饼", NEXT_SIX_STAR_COOK_DUPLICATE, {}),
    )
}
DESSERT_BY_NAME = {d.name: d for d in SP_DESSERTS.values()}
DESSERT_BY_TEMPLATE = {d.template_id: d for d in SP_DESSERTS.values()}


def dessert_week(now_ms: int) -> str:
    day = datetime.fromtimestamp(now_ms / 1000, timezone(timedelta(hours=8))).date()
    return (day - timedelta(days=day.weekday())).isoformat()


def touring_sp(band: str, stages: list[dict]) -> str:
    """只有连续三站以同一只本团 SP 正式参演才有周赠资格，普通同名角色和客串均不算。"""
    spec = SP_BANDS.get(band)
    if not spec or len(stages) != 3:
        return ""
    appearances = [
        {
            m["pig_instance_id"]
            for m in stage["members"]
            if m["template_id"] == spec.template_id and m["name"] == spec.pig_name and m["rarity"] == 6
        }
        for stage in stages
    ]
    return min(set.intersection(*appearances), default="")
