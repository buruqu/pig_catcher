"""新局逐招直值、苍赫、灶、期限和历史分支。"""

import pytest

from pig_catcher.domain import battle, battle_v26
from pig_catcher.domain.battle_catalog import FIGHTERS_BY_ID, fighter_moves
from pig_catcher.domain.models import CommandIdentity, ScopeKey
from pig_catcher.services.battle_setup import upgrade_summary
from pig_catcher.services.battle_views import move_line, wheels

from .test_battle26_luoli import _new, _resume, _script

IDENTITY = CommandIdentity(ScopeKey("qq", "fixture"), "stream", "player", "新局测试")


@pytest.mark.parametrize("level", range(6))
def test_juejue_original_pool_levels_and_direct_values(level):
    inputs = [{"fighter_id": key, "level": level} for key in ("juejue", "gojo")]
    old = battle.new_state(inputs, seed="old", version=25)
    new = battle.new_state(inputs, seed="new", version=26)
    assert old["mimic_pool"] == new["mimic_pool"]
    assert new["sides"][0]["balance_profile"]["gain_bps"] == 10300
    assert old["sides"][0]["juejue_mimic_pool"] == new["sides"][0]["juejue_mimic_pool"]
    assert fighter_moves("juejue", 25) == fighter_moves("juejue", 26, level=level)
    assert "gain_bps" not in new["sides"][1]["balance_profile"]
    for key in FIGHTERS_BY_ID:
        rendered = wheels(IDENTITY, key, level).text()
        assert "本源" not in rendered
        if level < 5:
            assert "本源" not in upgrade_summary({"level": level, "fighter_id": key})
    gojo = new["sides"][1]
    hit = battle.apply_move(gojo, fighter_moves("gojo", 25)[0], version=26, consume_pending=False)
    assert hit["gain"] == (57, 60, 63, 65, 68, 71)[level]
    assert "gain_bps" not in hit["balance"]
    assert "苍赫合流" in wheels(IDENTITY, "gojo", level).text()


@pytest.mark.parametrize("first,last", [("blue", "red"), ("red", "blue-fist")])
@pytest.mark.parametrize("purple", ["purple", "unlimited-purple"])
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_fusion_order_reload_and_single_charge(monkeypatch, first, last, purple, order):
    state = _new("gojo", "sukuna")
    _script(monkeypatch, state, [(1, [first]), (1, ["elbow"])], order)
    state = _resume(state)
    result = _script(monkeypatch, state, [(3, [last, purple, purple]), (1, ["elbow"])], order)
    hero = result["before"][0]
    events = hero["turn"]["events"]
    assert [e.get("combo_bonus", 0) for e in events] == [0, 32, 0]
    assert hero["weight"] == hero["round_start_weight"] + sum(e["gain"] for e in events) + 32
    assert not hero.get("gojo_fusion")
    line = move_line(events[1], version=26)
    assert "合流 +32" in line.note and "×1" not in line.note
    assert f"累计{int(events[1]['total']) + 32}" in line.value


def test_fusion_blocking_and_expiry(monkeypatch):
    state = _new("gojo", "gojo")
    _script(monkeypatch, state, [(2, ["blue", "blue"]), (1, ["red"])])
    assert not state["sides"][0].get("gojo_fusion")
    _script(monkeypatch, state, [(1, ["teleport"]), (1, ["red"])])
    assert not state["sides"][0].get("gojo_color")
    _script(monkeypatch, state, [(2, ["red", "blue"]), (1, ["red"])])
    assert state["sides"][0]["gojo_fusion"]
    state = _resume(state)
    result = _script(monkeypatch, state, [(1, ["purple"]), (1, ["defense"])])
    left = result["before"][0]
    assert not left.get("gojo_fusion")
    assert not left["turn"].get("combo_bonus")
    assert "被挡" in left["turn"]["events"][0]["combo_note"]
    assert "gojo_fusion_hit" not in left["turn"]
    assert "gojo_fusion_delta_units" not in result["injury_modifiers"]


@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("winner", [0, 1])
@pytest.mark.parametrize("attack", ["purple", "unlimited-purple"])
def test_fusion_only_winner_pressures_once_and_clears(monkeypatch, side, winner, attack):
    state = _new("gojo", "gojo")
    plans = [(1, ["teleport"]), (1, ["teleport"])]
    plans[side] = (6, ["blue", "red", attack, "red", "blue-fist", attack])
    original = battle.randbelow

    def decide(seed, key, bound, **kwargs):
        if key.endswith(":winner"):
            return 0 if winner == 0 else bound - 1
        return original(seed, key, bound, **kwargs)

    monkeypatch.setattr(battle, "randbelow", decide)
    result = _script(monkeypatch, state, plans, order=(1, 0))
    assert result["winner"] == winner
    assert result["before"][side]["turn"]["combo_bonus"] == 64
    assert bool(result["injury_modifiers"].get("gojo_fusion_delta_units")) == (winner == side)
    expected = [57, 30, 8, 5] if winner == side else [65, 25, 5, 5]
    assert list(dict(result["injury_wheel"]).values()) == expected
    state = _resume(state)
    again = _script(monkeypatch, state, [(1, ["teleport"]), (1, ["teleport"])])
    assert "gojo_fusion_delta_units" not in again["injury_modifiers"]


@pytest.mark.parametrize("risk,expected", [(0, [57, 30, 8, 5]), (1, [17, 65, 13, 5]), (2, [2, 30, 63, 5])])
def test_fusion_ordinary_wheel_preserves_core_recovery_and_defense(risk, expected):
    state = _new("gojo", "miumiu")
    attacker, victim = state["sides"]
    victim["risk"] = risk
    original = battle._dynamic_injury_wheel(state, 1)
    attacker["turn"]["gojo_fusion_hit"] = True
    assert battle._dynamic_injury_wheel(state, 1, for_recovery=True) == original
    wheel, _ = battle._dynamic_injury_wheel(state, 1)
    assert dict(wheel) == dict(zip(("light", "heavy", "exhausted", "core"), expected, strict=True))
    victim["turn"]["luoli_sleep_hit"] = True
    wheel, modifiers = battle._dynamic_injury_wheel(state, 1)
    scale = modifiers["weight_scale"]
    assert dict(wheel)["heavy"] * 2 == expected[1] * scale
    assert dict(wheel)["exhausted"] * 2 == expected[2] * scale
    assert dict(wheel)["core"] == 5 * scale


def test_fusion_does_not_affect_fixed_injury_or_old_matches():
    from pig_catcher.domain.xixi_battle import XIXI_FORM_EMPEROR

    for version in (25, 26):
        state = _new("gojo", "xixi", version=version)
        if version == 26:
            state["sides"][1]["xixi_form"] = XIXI_FORM_EMPEROR
        original = battle._dynamic_injury_wheel(state, 1)
        state["sides"][0]["turn"]["gojo_fusion_hit"] = True
        assert battle._dynamic_injury_wheel(state, 1) == original


def test_cancelled_blue_does_not_charge(monkeypatch):
    state = _new("gojo", "gojo")
    result = _script(monkeypatch, state, [(3, ["blue", "red", "purple"]), (1, ["defense"])])
    left = result["before"][0]
    assert left.get("gojo_color") == "赫"
    assert not left["turn"].get("combo_bonus")


def test_slash_furnace_once(monkeypatch):
    result = _script(monkeypatch, _new("sukuna", "gojo"),
                     [(4, ["furnace", "cleave", "furnace", "furnace"]), (1, ["red"])])
    assert [e.get("combo_bonus", 0) for e in result["before"][0]["turn"]["events"]] == [0, 0, 8, 0]


def test_sleep_refresh_and_juejue_legacy():
    hero, other = _new("asamu", "juejue")["sides"]
    sleep, prime = fighter_moves("asamu")[2:4]
    for _ in range(2):
        battle.apply_move(hero, sleep, consume_pending=False)
    assert hero["asamu_future_gain_bonus"] == 5
    assert battle.apply_move(hero, prime, consume_pending=False)["asamu_future_gain"] == 15
    assert battle.apply_move(hero, prime, consume_pending=False)["asamu_future_gain"] == 5
    battle_v26.start_round(hero, 2)
    assert hero["asamu_future_gain_bonus"] == 5
    battle_v26.start_round(hero, 3)
    assert hero["asamu_future_gain_bonus"] == 0
    other["asamu_future_gain_bonus"] = 10
    battle_v26.start_round(other, 3)
    assert other["asamu_future_gain_bonus"] == 10


@pytest.mark.parametrize("level", range(6))
def test_caster_fallback_only_once(level):
    hero = _new("yilu", "gojo")["sides"][0]
    hero["snapshot"]["level"] = level
    skill = next(m for m in fighter_moves("yilu") if m.move_id == "yilu-caster")
    event = battle.apply_move(hero, skill, consume_pending=False)
    assert hero["yilu_markers"] == 4
    assert event["gain"] == level
    event = battle.apply_move(hero, skill, consume_pending=False)
    assert event["gain"] == battle_v26.CASTER[level] + level
