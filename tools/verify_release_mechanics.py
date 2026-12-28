"""在正式目录定义上校验概率、经济与跨群配对，不连接机器人或玩家数据库。"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pig_catcher.config.model import EconomySection  # noqa: E402
from pig_catcher.domain.economy import (  # noqa: E402
    adjusted_cooking_weights,
    build_store_products,
    generate_food_attributes,
)
from pig_catcher.domain.feasts import discounted_price  # noqa: E402
from pig_catcher.domain.food_effects import (  # noqa: E402
    CATCH_EFFECT_IDS,
    COOK_EFFECT_IDS,
    ActiveFoodEffect,
    apply_catch_effects,
    apply_cooking_effects,
    resolve_food_effect,
)
from pig_catcher.domain.food_lottery import LOTTERY_PRIZES, choose_lottery_prize  # noqa: E402
from pig_catcher.domain.food_templates import is_zero_value_food  # noqa: E402
from pig_catcher.domain.gameplay import (  # noqa: E402
    CATCH_COIN_REWARDS,
    ITEM_DEFINITIONS,
    generate_pig_attributes,
)
from pig_catcher.domain.mirror_food import HISTORY_MIRROR_CATCH, mirrored_history_weights  # noqa: E402
from pig_catcher.domain.rules import BASE_CATCH_WEIGHTS, catch_weights, choose_rarity  # noqa: E402
from pig_catcher.domain.xixi_feast import XIXI_STAR_CHEESE_LOTTERY, choose_star_cheese_prize  # noqa: E402
from pig_catcher.version import RULESET_VERSION  # noqa: E402


def validate_distribution(weights) -> None:
    if not all(math.isfinite(value) and value >= 0 for value in weights) or not math.isclose(sum(weights), 100):
        raise ValueError(f"概率分布异常 {weights}")


def inspect_catalog() -> dict:
    entries = json.loads((ROOT / "catalogs/formal/pig-and-food-definitions.json").read_text(encoding="utf-8"))[
        "entries"
    ]
    foods = {entry["template_id"]: entry for entry in entries if entry["kind"] == "food"}
    pigs = [entry for entry in entries if entry["kind"] == "pig"]
    pairs = defaultdict(set)
    effects = Counter()
    simulated = 0
    for row in pigs:
        scope = row.get("group_scope_id")
        if row["rarity"] == 6:
            recipe = foods[row["paired_food_template_id"]]
            if not scope or scope != recipe["group_scope_id"] or recipe["rarity"] != 6:
                raise ValueError(f"跨群或缺失配对 {row['template_id']}")
            pairs[scope].add(recipe["template_id"])
        elif scope:
            raise ValueError("非六星猪不应绑定群")
    for row in foods.values():
        values = []
        for pct in (0, 0.5, 1):
            food = generate_food_attributes(
                rarity=row["rarity"],
                template_id=row["template_id"],
                source_weight=12,
                source_weight_percentile=pct,
                portion_roll=0.5,
                recipe_tags=tuple(row["recipe_tags"]),
            )
            if (food.official_value == 0) != is_zero_value_food(row["recipe_tags"]):
                raise ValueError(f"奖励菜售价异常 {row['template_id']}")
            values.append(food.official_value)
        if values != sorted(values):
            raise ValueError("菜品价值随重量下降")
        if not row.get("effect_id"):
            continue
        kind = row["effect_id"]
        grant = resolve_food_effect(kind, row.get("effect_params", {}))
        if kind == XIXI_STAR_CHEESE_LOTTERY and grant.params != {"pool_version": 2}:
            raise ValueError(f"星酪模板未启用新版奖池 {row['template_id']}")
        effects[kind] += 1
        params = grant.params.copy()
        if kind == HISTORY_MIRROR_CATCH:
            params.update(fixed_weights=mirrored_history_weights([1, 1, 2, 3, 3, 3, 4, 5, 5, 6]))
        active = ActiveFoodEffect("fixture", kind, params, grant.granted_uses, 0, "", "", row["rarity"])
        if kind in CATCH_EFFECT_IDS:
            for roll in (0.0, 0.499999, 0.5, 0.999999):
                result = apply_catch_effects(BASE_CATCH_WEIGHTS, [active], random_value=lambda r=roll: r)
                validate_distribution(result.weights)
                simulated += 1
        if kind in COOK_EFFECT_IDS:
            for rarity in range(1, 7):
                base = adjusted_cooking_weights(
                    rarity,
                    size_percentile=0.5,
                    weight_percentile=0.5,
                    cookware_level=10,
                    player_level=21,
                    chef_spice=False,
                )
                result = apply_cooking_effects(base, [active], source_rarity=rarity)
                validate_distribution(result.weights)
                if rarity < 6 and result.weights[5]:
                    raise ValueError(f"低星原料产出六星 {kind}")
                simulated += 1
    return dict(
        pigs=len(pigs),
        foods=len(foods),
        paired_six_per_scope=sorted(map(len, pairs.values())),
        effect_templates=effects.total(),
        effect_types=len(effects),
        applications=simulated,
        effects=effects,
    )


def probability_audit(seed: int, samples: int) -> dict:
    cases = {}
    for item, level in product(("", "lucky-whistle", "super-lucky-whistle", "star-pig-radar"), (1, 21)):
        weights = catch_weights(item_id=item, player_level=level, feed_level=0 if level == 1 else 10)
        validate_distribution(weights)
        rng = random.Random(seed)
        counts = Counter(choose_rarity(weights, rng.random()) for _ in range(samples))
        observed = [counts[star] for star in range(1, 7)]
        for count, expected in zip(observed, weights, strict=True):
            p = expected / 100
            if abs(count - samples * p) > 6 * math.sqrt(samples * p * (1 - p)) + 1e-6:
                raise ValueError(f"抓猪抽样超出六倍标准差 {item} {level} {weights} {observed}")
        coin = sum(weight * CATCH_COIN_REWARDS[star] / 100 for star, weight in enumerate(weights, 1))
        cases[f"{item or 'base'}-Lv{level}"] = dict(weights=weights, counts=observed, expected_direct_coin=coin)
    # 每个十万分之一的整数权重区间取中点，覆盖绿芯派、旧四档及新五档星酪。
    grid = 100_000
    pie = Counter(choose_lottery_prize((i + 0.5) / grid).prize_id for i in range(grid))
    legacy_cheese = Counter(choose_star_cheese_prize((i + 0.5) / grid, pool_version=1) for i in range(grid))
    cheese = Counter(choose_star_cheese_prize((i + 0.5) / grid, pool_version=2) for i in range(grid))
    if pie != {prize.prize_id: prize.weight for prize in LOTTERY_PRIZES}:
        raise ValueError("绿芯派奖池分支不完整")
    if legacy_cheese != {
        "five-star": 15000,
        "daniya-peach": 40000,
        "xixi-mandarin": 40000,
        "daniya-birthday-cake": 5000,
    }:
        raise ValueError("旧版星酪分布不符")
    if cheese != {
        "five-star": 30000,
        "daniya-peach": 30000,
        "xixi-mandarin": 30000,
        "daniya-birthday-cake": 5000,
        "other-six-star": 5000,
    }:
        raise ValueError("新版星酪分布不符")
    return dict(samples_per_case=samples, seed=seed, cases=cases, pie=pie, cheese=cheese, legacy_cheese=legacy_cheese)


def economy_audit() -> dict:
    cfg = EconomySection()
    for level in range(11):
        products = build_store_products(
            feed_level=level,
            cookware_level=level,
            feed_prices=cfg.feed_upgrade_prices,
            cookware_prices=cfg.cookware_upgrade_prices,
        )
        if len({p.product_id for p in products}) != len(ITEM_DEFINITIONS) + 2:
            raise ValueError("商城物品缺失或编号冲突")
        for item in products:
            if (item.unit_price == 0) != (item.product_type == "upgrade" and level == 10):
                raise ValueError("商城升级价格异常")
            if discounted_price(item.unit_price) != math.ceil(item.unit_price * 88 / 100):
                raise ValueError("月栖折扣异常")
    ranges = {}
    for rarity in range(1, 7):
        values = [
            generate_pig_attributes(
                rarity=rarity,
                length_min=5,
                length_max=100,
                weight_min=3,
                weight_max=50,
                fat_profile="balanced",
                random_values=(point,) * 5,
            ).official_value
            for point in (0, 0.5, 0.999999)
        ]
        if min(values) <= 0 or values != sorted(values):
            raise ValueError(f"抓猪价值异常 {rarity}")
        ranges[rarity] = values
    return dict(
        pig_values=ranges,
        store_items=len(ITEM_DEFINITIONS),
        feed_price_total=sum(cfg.feed_upgrade_prices),
        cookware_price_total=sum(cfg.cookware_upgrade_prices),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=20261214)
    parser.add_argument("--samples", type=int, default=100_000)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("样本数必须为正")
    data = dict(
        ruleset=RULESET_VERSION,
        catalog=inspect_catalog(),
        economy=economy_audit(),
        probability=probability_audit(args.seed, args.samples),
    )
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(data["catalog"], data["economy"], "抓猪抽样", args.samples * len(data["probability"]["cases"]))


if __name__ == "__main__":
    main()
