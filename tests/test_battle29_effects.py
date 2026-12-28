"""Battle 29 的星蚀、现有控制、黑洞分支和普通伤势盘。"""

import pytest

from pig_catcher.domain import battle, daniya_resonance
from pig_catcher.domain import daniya_v29 as d
from pig_catcher.domain.battle_catalog import FIGHTERS_BY_ID, fighter_form_moves, fighter_moves

from .test_battle26_daniya import attack, fix_draws, new_game, record


def _finisher(state, kind):
    player = state["sides"][0]
    move = next(m for m in fighter_form_moves("daniya", "black-hole", 29) if m.move_id.endswith(kind))
    player["turn"].update(raw=1, effective=1, pending=1, done=False, v23_draw_contexts=[None])
    event = battle.apply_move(player, move, seed="daniya-test", round_number=state["round"], side=0, version=29)
    event.update(side=0, round=state["round"], fighter_id="daniya")
    player["turn"]["events"].append(event)
    assert player["turn"]["daniya_finisher_used"]
    return move


@pytest.mark.parametrize("kind", ["red-supergiant", "wolf-rayet", "iron-supernova", "eternal-end"])
def test_distinct_finishers_use_reserves_and_leave_no_enemy_debuff(monkeypatch, kind):
    fix_draws(monkeypatch, loser=1, injury="none")
    state = new_game(version=29)
    attack(state["sides"][0], rounds=1, particles=10)
    move = _finisher(state, kind)
    record(state, "blue", side=1)
    state = battle.loads(battle.dumps(state))
    result = battle.resolve_round(state, "daniya-test")
    event = result["before"][0]["turn"]["events"][0]
    assert event["daniya_stars_added"] == 1
    assert event["daniya_particle_after"] == (4 if kind == "red-supergiant" else 7)
    assert event["gain"] == move.gain + 75 + (36 if kind == "red-supergiant" else 0)
    assert event["daniya_finisher"]["kind"] == kind
    if kind == "wolf-rayet":
        wolf = next(e for e in result["interactions"]["cross_effects"] if e["source_side"] == 0)
        assert wolf["round_reduction"] == 40
    mod = result["injury_modifiers"]["daniya_v29"]
    iron = kind == "iron-supernova"
    assert mod["iron"] == iron
    assert mod["heavy_units"] == d.STAR_HEAVY_UNITS + (5 if iron else 0)
    assert mod["exhaust_units"] == d.STAR_EXHAUST_UNITS + (3 if iron else 0)
    assert mod["light_units"] == (-8 if iron else 0)
    assert state["sides"][0]["daniya_particles"] == (2 if kind == "eternal-end" else 0)
    assert state["sides"][0]["daniya_stars"] == 0
    assert "daniya_v29" not in battle._dynamic_injury_wheel(state, 1)[1]


def test_timer_utility_and_reload_cap_stars_during_attack(monkeypatch):
    fix_draws(monkeypatch, loser=1, injury="none")
    state = new_game(version=29)
    attack(state["sides"][0], particles=0)
    record(state, "timer")
    record(state, "timer")
    record(state, "blue", side=1)
    first = battle.resolve_round(state, "daniya-test")
    assert [e["daniya_stars_added"] for e in first["before"][0]["turn"]["events"]] == [2, 1]
    assert first["injury_modifiers"]["daniya_v29"]["stars"] == 3
    state = battle.loads(battle.dumps(state))
    assert "daniya_v29" not in battle._dynamic_injury_wheel(state, 1, for_recovery=True)[1]
    record(state, "lie")
    record(state, "timer")
    record(state, "blue", side=1)
    second = battle.resolve_round(state, "daniya-test")
    assert second["injury_modifiers"]["daniya_v29"]["stars"] == d.HIT_CAP
    assert [e["daniya_stars_added"] for e in second["before"][0]["turn"]["events"]] == [1, 0]
    assert state["sides"][0]["daniya_stars"] == 0


def test_staging_wheel_and_mirror_only_change_local_ordinary_wheel():
    state = battle.new_state([{"fighter_id": "daniya", "level": 0} for _ in range(2)], version=29)
    stage, attacker = state["sides"]
    attack(attacker)
    attacker["daniya_stars"] = 2
    wheel, mod = battle._dynamic_injury_wheel(state, 0)
    base, clean = battle._dynamic_injury_wheel(state, 0, for_recovery=True)
    assert "daniya_v29" not in clean
    assert mod["daniya_v29"]["staging"] and mod["daniya_v29"]["stars"] == 2
    assert dict(wheel)["heavy"] == dict(base)["heavy"] + 2 * d.STAR_HEAVY_UNITS - d.STAGING_HEAVY_UNITS
    assert dict(wheel)["exhausted"] == dict(base)["exhausted"] + 2 * d.STAR_EXHAUST_UNITS - d.STAGING_EXHAUST_UNITS
    assert stage["daniya_stars"] == 0


def test_disabled_and_copied_moves_do_not_mark_enemy(monkeypatch):
    fix_draws(monkeypatch, loser=1, injury="none")
    state = new_game(version=29)
    attack(state["sides"][0])
    record(state, "timer", copy=True)
    event = record(state, "curtain")
    event["effects_disabled"] = True
    record(state, "blue", side=1)
    result = battle.resolve_round(state, "daniya-test")
    assert "daniya_v29" not in result["injury_modifiers"]
    assert state["sides"][0]["daniya_stars"] == 0


def test_single_use_delight_respects_new_cap_and_never_spends_in_staging():
    state = new_game(version=29)
    player = state["sides"][0]
    player.update(daniya_particles=8, daniya_resonance_collapse_tokens=1)

    def choose(*args, **kwargs):
        return "delight", 0

    for _ in range(2):
        facts = daniya_resonance.draw(state, [1, 0], seed="test", choose=choose)
        assert "门槛" in facts[0]["text"]
    assert player["daniya_particles"] == 9


@pytest.mark.parametrize("level", range(6))
def test_move_catalog_changes_only_daniya_without_reweighting(level):
    for fighter in FIGHTERS_BY_ID:
        current = fighter_moves(fighter, 29, level=level)
        old = fighter_moves(fighter, 28, level=level)
        if fighter != "daniya":
            assert old == current
            continue
        assert [(m.move_id, m.draw_weight_units) for m in current] == [(m.move_id, m.draw_weight_units) for m in old]
        assert current == tuple(
            m
            for form in ("staging", "disillusion", "black-hole")
            for m in fighter_form_moves("daniya", form, 29, level=level)
        )
