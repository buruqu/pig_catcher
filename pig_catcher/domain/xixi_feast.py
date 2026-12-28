"""西西星酪及其专属奖励的固定规则。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .errors import FoodEffectError
from .food_lottery import validated_roll

XIXI_STAR_CHEESE_LOTTERY = "xixi-star-cheese-lottery"
XIXI_TARGETED_CATCH = "xixi-targeted-catch"
XIXI_SIX_STAR_COOK = "xixi-six-star-cook"
DANIYA_BIRTHDAY_FEAST = "daniya-birthday-feast"


_CHEESE_PRIZES = ("five-star", "daniya-peach", "xixi-mandarin", "daniya-birthday-cake", "other-six-star")
_CHEESE_WEIGHTS = {1: (15, 40, 40, 5, 0), 2: (30, 30, 30, 5, 5)}


def star_cheese_pool_version(params: Mapping[str, object]) -> int:
    """旧实例用空参数标识。只接受模板明确声明的新版奖池。"""
    if not params:
        return 1
    version = params.get("pool_version")
    if set(params) != {"pool_version"} or type(version) is not int or version != 2:
        raise FoodEffectError("西西昭日星酪的奖池参数无效，美食未消耗。")
    return version


def star_cheese_summary(params: Mapping[str, object]) -> str:
    five, peach, mandarin, cake, other = _CHEESE_WEIGHTS[star_cheese_pool_version(params)]
    extra = f"、{other}%其他常规六星菜（不含星酪）" if other else ""
    return (
        f"食用后独立抽取5件美食，每件{five}%随机五星菜、{peach}%水蜜桃、"
        f"{mandarin}%粑粑柑、{cake}%达妮娅的生日蛋糕{extra}。"
    )


def choose_star_cheese_prize(roll: float, *, pool_version: int = 1) -> str:
    value = validated_roll(roll)
    if type(pool_version) is not int or pool_version not in _CHEESE_WEIGHTS:
        raise FoodEffectError("西西昭日星酪的奖池版本无效。")
    cumulative = 0
    for prize, weight in zip(_CHEESE_PRIZES, _CHEESE_WEIGHTS[pool_version], strict=True):
        cumulative += weight
        if value < cumulative / 100:
            return prize
    raise FoodEffectError("星酪奖池没有覆盖当前随机落点。")


def scoped_template_id(scope_id: str, kind: str, suffix: str) -> str:
    try:
        platform, raw_id = scope_id.split(":", 1)
    except ValueError as exc:
        raise FoodEffectError("当前作用域不支持西西专属模板。") from exc
    if platform not in {"qq", "qq-official"} or not raw_id:
        raise FoodEffectError("当前作用域不支持西西专属模板。")
    prefix = "g" if platform == "qq" else "qo"
    return f"{kind}-{prefix}{raw_id.lower()}-{suffix}"


def targeted_catch_templates(
    templates: Sequence[Mapping[str, object]], scope_id: str, mode: str
) -> list[Mapping[str, object]]:
    if mode not in {"pair", "other-six"}:
        raise FoodEffectError("西西定向抓猪参数无效。")
    pair = {scoped_template_id(scope_id, "pig", name) for name in ("xixi", "daniya")}
    result = [
        row
        for row in templates
        if int(row["rarity"]) == 6
        and ((str(row["template_id"]) in pair) if mode == "pair" else (str(row["template_id"]) not in pair))
    ]
    if not result or (mode == "pair" and {str(row["template_id"]) for row in result} != pair):
        raise FoodEffectError("当前群缺少西西美食指定的有效六星猪，本次未消耗效果或次数。")
    return result
