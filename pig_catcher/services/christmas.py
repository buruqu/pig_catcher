"""与吃菜共用一次事务、一次扣菜和一份回执。发奖不计入抓猪或做菜次数。"""

from dataclasses import asdict
from datetime import datetime

from ..domain.christmas import COIN_PACKS, FEAST_EFFECT, SANTA_PIG_ID, gift_kind, gift_rarity
from ..domain.errors import FoodEffectError
from ..domain.food_lottery import LotteryPrize, validated_roll
from ..domain.food_templates import is_zero_value_food, template_recipe_tags
from ..domain.gameplay import ITEM_DEFINITIONS
from ..domain.mid_autumn import EXCLUSIVE_MOONCAKE_IDS, MID_AUTUMN_PIG_IDS
from ..domain.models import CommandIdentity
from ..domain.ports import RandomSource
from ..domain.special_content import KFC_PIG_TEMPLATE_ID, SOURCE_EXCLUSIVE_FOOD_TEMPLATE_IDS, is_crazy_thursday
from ..infrastructure.database import DatabaseSession
from ..infrastructure.repositories.economy import EconomyRepository
from ..infrastructure.repositories.gameplay import GameplayRepository
from .food_lottery import _grant_item


def _authorized(row):
    # 仓库已按本群过滤授权，这里再排除素材本身已撤权的记录。
    return row["consent_status"] == ("not-required" if row["scope_type"] == "common" else "granted")


async def _pools(session, scope_id, now, economy):
    excluded = MID_AUTUMN_PIG_IDS | {SANTA_PIG_ID}
    if not is_crazy_thursday(datetime.fromisoformat(now), timezone_name="Asia/Shanghai"):
        excluded = excluded | {KFC_PIG_TEMPLATE_ID}
    pigs = [
        p
        for p in await GameplayRepository().list_drawable_pig_templates(session, scope_id=scope_id)
        if p["rarity"] >= 4 and p["template_id"] not in excluded and _authorized(p)
    ]
    foods = []
    for star in (4, 5, 6):
        foods.extend(
            f
            for f in await economy.list_drawable_food_templates(session, scope_id=scope_id, rarity=star)
            if _authorized(f)
            and f["template_id"] not in SOURCE_EXCLUSIVE_FOOD_TEMPLATE_IDS | EXCLUSIVE_MOONCAKE_IDS
            and f["effect_id"] != FEAST_EFFECT
            and not is_zero_value_food(template_recipe_tags(f))
        )
    paired = {p["paired_food_template_id"] for p in pigs if p["rarity"] == 6}
    six_foods = {f["template_id"] for f in foods if f["rarity"] == 6} & paired
    pools = {
        "pig": [p for p in pigs if p["rarity"] != 6 or p["paired_food_template_id"] in six_foods],
        "food": [f for f in foods if f["rarity"] != 6 or f["template_id"] in six_foods],
    }
    if not all(pools.values()):
        raise FoodEffectError("本群缺少可用的四至六星猪猪或美食，圣诞大餐已保留。")
    return pools


async def grant_christmas_feast(
    session: DatabaseSession, *, identity: CommandIdentity, food_id: str, now: str, random_source: RandomSource
) -> dict:
    """前四份分属四类，后六份独立抽类别。同档优先送不同款，不跨群补货。"""

    def roll():
        return validated_roll(random_source.random())

    economy = EconomyRepository()
    pools = await _pools(session, identity.scope.value, now, economy)
    category_rolls = [roll() for _ in range(6)]
    kinds = ["pig", "food", "item", "coin", *(gift_kind(r) for r in category_rolls)]
    items, draws = [], []
    seen = set()
    coins = 0
    for ordinal, kind in enumerate(kinds, 1):
        draw = {"kind": kind, "grant_ordinal": ordinal}
        if kind in pools:
            pool = pools[kind]
            draw["rarity_roll"] = roll()
            star = gift_rarity(draw["rarity_roll"], {t["rarity"] for t in pool})
            tier = [t for t in pool if t["rarity"] == star]
            choices = [t for t in tier if t["template_id"] not in seen] or tier
            draw["template_roll"] = roll()
            template = choices[int(draw["template_roll"] * len(choices))]
            seen.add(template["template_id"])
            granted = await _grant_item(
                session,
                identity=identity,
                template=template,
                prize=LotteryPrize(FEAST_EFFECT, 0, kind, star, 1, "圣诞大餐"),
                snapshot={
                    **draw,
                    "source": FEAST_EFFECT,
                    "source_food_instance_id": food_id,
                    "gameplay_rewards_applied": False,
                    "statistics_incremented": False,
                },
                now=now,
                random_source=random_source,
            )
            items.append(asdict(granted))
        elif kind == "item":
            choices = [item for item in ITEM_DEFINITIONS if item.item_id not in seen] or ITEM_DEFINITIONS
            draw["item_roll"] = roll()
            item = choices[int(draw["item_roll"] * len(choices))]
            seen.add(item.item_id)
            after = await economy.add_item_inventory(
                session,
                player_id=identity.player_id,
                item_id=item.item_id,
                quantity=1,
                now=now,
            )
            items.append(
                {
                    "kind": kind,
                    "item_id": item.item_id,
                    "name": item.display_name,
                    "quantity": 1,
                    "balance_after": after,
                    "use_hint": "已存入道具背包",
                }
            )
        else:
            draw["coin_roll"] = roll()
            amount = COIN_PACKS[int(draw["coin_roll"] * len(COIN_PACKS))]
            coins += amount
            items.append({"kind": kind, "name": "猪币", "quantity": amount, "use_hint": "已计入余额"})
        draws.append(draw)
    return {
        "kind": FEAST_EFFECT,
        "items": items,
        "coins": coins,
        "draws": draws,
        "category_rolls": category_rolls,
        "summary": (
            f"拆出猪猪 {kinds.count('pig')} 只、美食 {kinds.count('food')} 份、"
            f"道具 {kinds.count('item')} 件和 {kinds.count('coin')} 袋猪币，共 {coins:,} 枚。"
        ),
    }
