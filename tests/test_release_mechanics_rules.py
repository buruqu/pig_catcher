"""正式规则的概率、道具、效果队列与对战版本不变量。"""

from __future__ import annotations

import math
from dataclasses import replace
from itertools import product

import pytest

from pig_catcher.domain import battle, battle_balance
from pig_catcher.domain.battle_catalog import BATTLE_VERSION, FIGHTERS_BY_ID, fighter_form_moves, fighter_moves
from pig_catcher.domain.economy import adjusted_cooking_weights
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.domain.food_effects import (
    GROUP_WINDOW_HIGH_STAR_BOOST,
    NEXT_COOK_QUALITY,
    NEXT_EXTREME_FIVE_STAR_COOK,
    NEXT_SIX_STAR_COOK,
    NEXT_SIX_STAR_COOK_BONUS,
    NEXT_STACKABLE_SIX_STAR_COOK_BONUS,
    ActiveFoodEffect,
    ActiveGroupFoodEffect,
    FoodEffectError,
    apply_cooking_effects,
    apply_group_catch_effects,
    apply_group_hidden_boost,
)
from pig_catcher.domain.gameplay import veteran_benefits
from pig_catcher.domain.rules import BASE_CATCH_WEIGHTS, catch_weights, choose_rarity, normalize_weights


def ingredient(rarity, item_id="", *, level=1, cookware=0, percentile=0.5):
    return adjusted_cooking_weights(
        rarity,
        size_percentile=percentile,
        weight_percentile=percentile,
        cookware_level=cookware,
        player_level=level,
        chef_spice=False,
        item_id=item_id,
    )


def effect(key, kind, **params):
    return ActiveFoodEffect(key, kind, params, 1, 0, "", "2026-12-14")


def ribs():
    return ActiveGroupFoodEffect(
        "first",
        GROUP_WINDOW_HIGH_STAR_BOOST,
        dict(
            coin_per_player=1007,
            dedicated_catches=10,
            five_star_multiplier=1.007,
            six_star_multiplier=1.007,
            hidden_five_star_multiplier=10.04,
            hidden_six_star_multiplier=10.04,
            hidden_boost_chance_percent=10,
            source_label="糖醋排骨",
        ),
        10,
        0,
        "private-id",
        "甲",
        "",
        "",
        "",
    )


def test_exhausted_sugar_ribs_cannot_hide_an_equally_strong_fresh_grant():
    first = ribs()
    second = replace(first, group_effect_entry_id="second", source_display_name="乙")
    prior = apply_group_catch_effects(BASE_CATCH_WEIGHTS, [first, second])
    assert prior.dedicated_entry_id == "first"
    actual = apply_group_catch_effects(BASE_CATCH_WEIGHTS, [replace(first, consumed_uses=10), second])
    assert actual.dedicated_entry_id == "second"
    assert actual.source_display_name == "乙"
    assert actual.weights == prior.weights
    assert "private-id" not in "".join(actual.summaries)
    exhausted = apply_group_catch_effects(BASE_CATCH_WEIGHTS, [replace(first, consumed_uses=10)])
    assert exhausted.weights == prior.weights
    assert exhausted.dedicated_entry_id == ""


def test_sugar_ribs_hidden_multiplier_replaces_base_without_stacking():
    group = [ribs()]
    selected = apply_group_catch_effects(BASE_CATCH_WEIGHTS, group)
    burst = apply_group_hidden_boost(selected, group, roll=0.099999)
    assert burst.hidden_boost_triggered
    assert burst.weights[5] == pytest.approx(10.04 / (95 + 5 * 10.04) * 100)
    assert not apply_group_hidden_boost(selected, group, roll=0.10).hidden_boost_triggered
    with pytest.raises(FoodEffectError):
        apply_group_hidden_boost(selected, group, roll=math.nan)


@pytest.mark.parametrize(
    "kind,params",
    [
        (NEXT_COOK_QUALITY, {"shift_percent": 10}),
        (NEXT_EXTREME_FIVE_STAR_COOK, {"five_star_percent": 85}),
    ],
)
def test_lid_and_five_star_source_keep_impossible_quality_bonus(kind, params):
    queued = effect("next", kind, **params)
    base = ingredient(5, "no-downgrade-lid")
    assert base == (0, 0, 0, 0, 100, 0)
    result = apply_cooking_effects(base, [queued], source_rarity=5)
    assert not result.consumed_entry_ids and result.skipped_summaries
    assert result.weights == base
    later = apply_cooking_effects(ingredient(3), [queued], source_rarity=3)
    assert later.consumed_entry_ids == ("next",)
    assert later.weights[5] == 0


def test_six_star_bonus_layers_and_exclusive_override():
    base = ingredient(6, "super-chef-spice")
    queue = [effect("bonus", NEXT_SIX_STAR_COOK_BONUS, bonus_percent=15)]
    queue += [effect(f"stack{k}", NEXT_STACKABLE_SIX_STAR_COOK_BONUS, bonus_percent=1, max_stacks=5) for k in range(6)]
    stacked = apply_cooking_effects(base, queue, source_rarity=6)
    assert stacked.weights == (0, 0, 0, 0, 60, 40)
    assert len(stacked.consumed_entry_ids) == 6
    assert "stack5" not in stacked.consumed_entry_ids
    queue.append(effect("dedicated", NEXT_SIX_STAR_COOK, six_star_percent=60))
    exclusive = apply_cooking_effects(base, queue, source_rarity=6)
    assert exclusive.weights == (0, 0, 0, 0, 40, 60)
    assert exclusive.consumed_entry_ids == ("dedicated",)


@pytest.mark.parametrize("bad_weight", [math.nan, math.inf, -math.inf, -0.1])
def test_invalid_probability_cannot_settle(bad_weight):
    with pytest.raises(DomainValidationError):
        choose_rarity((bad_weight, 30, 17, 8, 4, 1), 0.1)


def test_normalization_cannot_produce_infinite_or_empty_weights():
    with pytest.raises(DomainValidationError):
        normalize_weights([1e308] * 6)
    assert normalize_weights([1e308] + [0] * 5) == (100, 0, 0, 0, 0, 0)


@pytest.mark.parametrize(
    "item,baseline",
    [
        ("", (40, 30, 17, 8, 4, 1)),
        ("lucky-whistle", (35, 27, 16, 12, 7, 3)),
        ("super-lucky-whistle", (29, 23, 15, 15, 12, 6)),
        ("star-pig-radar", (0, 0, 47, 30, 18, 5)),
    ],
)
def test_progression_and_group_boundaries(item, baseline):
    assert catch_weights(item_id=item) == baseline
    for level, feed in product(range(1, 23), range(11)):
        values = catch_weights(player_level=level, feed_level=feed, item_id=item)
        public = catch_weights(player_level=level, feed_level=feed, item_id=item, six_star_available=False)
        assert sum(values) == pytest.approx(100) and min(values) >= 0
        assert public[5] == 0 and public[4] == pytest.approx(values[4] + values[5])
        assert all(values[index] >= baseline[index] - 1e-10 for index in range(3, 6))
        if level == 22:
            assert values == catch_weights(player_level=21, feed_level=feed, item_id=item)


def test_non_six_star_cooking_and_veteran_caps():
    for rarity, pct, cookware, level, item in product(
        range(1, 6),
        (0, 0.5, 1),
        range(11),
        (1, 21, 61),
        ("", "chef-spice", "no-downgrade-lid", "ascension-stove-core"),
    ):
        result = ingredient(rarity, item, percentile=pct, cookware=cookware, level=level)
        assert result[5] == 0 and min(result) >= 0 and sum(result) == pytest.approx(100)
    for level, reward in zip((20, 21, 31, 41, 51, 61, 101), (0, 1000, 3000, 6000, 10000, 15000, 15000), strict=True):
        benefits = veteran_benefits(level)
        assert benefits.cumulative_coin_reward == reward and benefits.catch_coin_bonus == 0


def test_battle_profile_is_monotonic_and_frozen_in_saves():
    for fighter, definition in FIGHTERS_BY_ID.items():
        values = [battle_balance.configured_profile(fighter, 25, level)[0]["gain_bps"] for level in range(6)]
        assert values == sorted(values)
        for level in range(6):
            player = {"snapshot": {"fighter_id": fighter, "level": level}}
            battle_balance.freeze(player, 25)
            restored = battle.loads(battle.dumps(player))
            battle_balance.freeze(restored, 25)
            assert restored["balance_profile"]["gain_bps"] == values[level]
            assert restored == player
            profile, policy = battle_balance.configured_profile(fighter, 26, level)
            if fighter == "juejue":
                assert (profile, policy) == battle_balance.configured_profile(fighter, 25, level)
                assert profile["gain_bps"] == 10300
            else:
                assert profile["direct_points"] and "gain_bps" not in profile and policy is None
        for form in definition.forms or (None,):
            tiers = [
                fighter_form_moves(fighter, form.form_id, 26, level=level) if form
                else fighter_moves(fighter, 26, level=level)
                for level in range(6)
            ]
            assert tiers[0]
            if fighter == "juejue":
                assert all(moves == fighter_form_moves(fighter, form.form_id, 25) for moves in tiers)
            for skill in zip(*tiers, strict=True):
                assert len({move.move_id for move in skill}) == 1
                gains = [move.resolved_gain_tenths for move in skill]
                reductions = [move.resolved_opponent_reduction_tenths for move in skill]
                assert gains == sorted(gains), (fighter, skill[0].move_id, gains)
                assert reductions == sorted(reductions), (fighter, skill[0].move_id, reductions)
    for version in range(17, BATTLE_VERSION + 1):
        state = battle.new_state([{"fighter_id": "sukuna"}, {"fighter_id": "gojo"}], seed="save", version=version)
        battle.roll_count(state, 0, "save")
        recovered = battle.loads(battle.dumps(state))
        assert recovered["version"] == version
        for instance in (state, recovered):
            battle.roll_count(instance, 1, "save")
            for side in range(2):
                while not instance["sides"][side]["turn"]["done"]:
                    battle.play_chunk(instance, side, "save")
            battle.resolve_round(instance, "save")
        assert battle.dumps(recovered) == battle.dumps(state)
