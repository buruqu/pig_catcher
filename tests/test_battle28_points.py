"""Battle 28 的新局逐招点数与历史倍率结算边界。"""

from fractions import Fraction

import pytest

from pig_catcher.domain import battle, battle_balance
from pig_catcher.domain.battle_catalog import BATTLE_VERSION, FIGHTERS_BY_ID, fighter_form_moves, fighter_moves
from pig_catcher.services.battle_setup import upgrade_summary
from pig_catcher.services.battle_views import wheels

from .test_battle26_combos import IDENTITY


def _player(level=0, version=28, seed="2"):
    roster = [{"fighter_id": name, "level": level} for name in ("juejue", "luoli")]
    state = battle.new_state(roster, seed=seed, version=version)
    return battle.loads(battle.dumps(state))["sides"][0]


def _use(player, key, version=28, **kw):
    move = next(m for m in fighter_moves("juejue", version) if m.move_id == key)
    return battle.apply_move(player, move, version=version, consume_pending=False, **kw)


@pytest.mark.parametrize("level", range(6))
def test_all_new_games_use_direct_points_and_preserve_other_pigs(level):
    for fighter in FIGHTERS_BY_ID:
        for version in (28, BATTLE_VERSION):
            player = {"snapshot": {"fighter_id": fighter, "level": level}}
            battle_balance.freeze(player, version)
            assert player["balance_profile"]["direct_points"] and "gain_bps" not in player["balance_profile"]
            assert battle_balance.number(player, 100, version) == 100
        moves28 = fighter_moves(fighter, 28, level=level)
        if fighter != "juejue":
            assert moves28 == fighter_moves(fighter, 27, level=level)
        if fighter != "daniya":
            assert moves28 == fighter_moves(fighter, 29, level=level)
    old, new = _player(level, 27), _player(level)
    assert new["juejue_mimic_pool"] == old["juejue_mimic_pool"]
    assert battle_balance.bill_policy(new, 28) == battle_balance.bill_policy(old, 27)
    assert battle_balance.effective_cucumbers(new, 10, 28) == battle_balance.effective_cucumbers(old, 10, 27)
    assert battle_balance.number(old, 100, 27) == 103
    assert new["juejue_form"] == "time-sand"
    front = wheels(IDENTITY, "juejue", level).text()
    assert "×1.03" not in front and "本源" not in front
    if level < 5:
        assert f"塑型 +{15 + level} → +{16 + level}" in upgrade_summary({"fighter_id": "juejue", "level": level})
    for form, key, points in (
        ("time-sand", "sand-seal", 31), ("time-sand", "sand-domain", 26), ("virtual-sound", "chaos-domain", 21)
    ):
        move = next(m for m in fighter_form_moves("juejue", form, 28) if m.move_id == key)
        event = _use(new, key)
        assert move.gain == points and event["gain"] == points + level
        assert event["direct_points"] and "balance_adjustments" not in event
        assert f"{move.name}：胜利权重+{points + level}" in front


def test_copies_keep_source_points_and_cannot_unlock_native_tea_combo():
    new, old = _player(), _player(version=27)
    source = dict(source_fighter_id="gojo", source_move_id="blue", base=100, opponent_reduction=35)
    hit = _use(new, "virtual-mimic", mimic_override=source)
    assert (hit["gain"], hit["opponent_reduction"]) == (100, 35)
    historic = _use(old, "virtual-mimic", version=27, mimic_override=source)
    assert historic["balance"]["gain_bps"] == 10300 and historic["opponent_reduction"] == 36
    for _ in range(2):
        _use(new, "virtual-mimic", mimic_override=dict(
            source_fighter_id="asamu", source_move_id="sleep", source_tags=["asamu-sleep"], base=15
        ))
    assert new["asamu_future_gain_bonus"] == 10 and not new.get("asamu_prime_ready")


def test_combo_points_after_reload_and_unscaled_passive():
    player = _player()
    first = _use(player, "make-real")
    player = battle.loads(battle.dumps(player))
    assert [first["gain"], _use(player, "make-real")["gain"], _use(player, "make-real")["gain"]] == [12, 18, 23]
    player = _player(seed="1")
    assert player["juejue_form"] == "virtual-sound"
    event = _use(player, "chaos-domain", seed="passive")
    bonus = event["juejue_start_passive_bonus"]["gain"]
    assert 2 <= bonus <= 5 and event["gain"] == 21 + bonus
    player = _player()
    _use(player, "louder")
    assert _use(player, "sand-seal")["gain"] == 31 + 5


def test_guaranteed_acceleration_delay_and_zero_have_separate_points():
    player = _player()
    player["juejue_guaranteed"] = True
    accel = _use(player, "sand-accelerate", seed="15")
    player["juejue_guaranteed"] = True
    delay = _use(player, "sand-delay", seed="15")
    assert (accel["subwheel"]["tier"], accel["gain"]) == (3, 26)
    assert delay["subwheel"]["tier"] == 2 and delay["opponent_reduction"] == 10
    assert delay["relative_zero"]["gain"] == 41 and delay["gain"] == 56
    assert delay["relative_zero"]["wheel"] == ((True, 1), (False, 1))
    assert _use(player, "sand-delay")["relative_zero"] is None


def test_old_27_still_uses_frozen_values_after_reload():
    player = _player(version=27)
    hit = _use(player, "sand-seal", version=27)
    assert hit["special_base"] == 30
    assert hit["balance_adjustments"][0]["effective"] == Fraction(309, 10)
    assert "direct_points" not in hit and hit["balance"]["gain_bps"] == 10300
