"""达妮娅 Battle 29：布景蓄能、两轮幻灭、跨形态保护与旧局恢复。"""

import pytest

from pig_catcher.domain import battle, daniya_battle
from pig_catcher.domain import daniya_v29 as d

from .test_battle26_daniya import attack, fix_draws, new_game, record


def _reload(state):
    return battle.loads(battle.dumps(state))


def _next_round(state):
    d.finish_round(state)
    state["round"] += 1
    for player in state["sides"]:
        player["turn"] = battle.fresh_turn()
    return _reload(state)


def _roll(monkeypatch, state, raw):
    choose = battle.choose

    def choose_count(seed, key, wheel, **kwargs):
        if key.endswith(":count"):
            assert raw in dict(wheel)
            return raw, 0
        return choose(seed, key, wheel, **kwargs)

    monkeypatch.setattr(battle, "choose", choose_count)
    return battle.roll_count(state, 0, "保底")


@pytest.mark.parametrize(
    "rounds,raw,debt,effective",
    [
        (0, 1, 0, 2),
        (0, 3, 0, 3),
        (0, 3, 1, 3),
        (0, 3, 2, 2),
        (0, 1, 5, 1),
        (2, 1, 0, 2),
        (2, 3, 0, 4),
        (2, 1, 5, 1),
        (1, 1, 0, 1),
        (1, 1, 2, 0),
    ],
)
def test_count_floor_and_charge_apply_once_after_resume(monkeypatch, rounds, raw, debt, effective):
    state = new_game(version=29)
    player = state["sides"][0]
    assert player["daniya_particles"] == 0
    if rounds:
        attack(player, rounds=rounds, particles=4)
    player["next_debt"] = debt
    turn = _roll(monkeypatch, state, raw)
    assert turn["changed"] and turn["raw"] == raw
    assert turn["effective"] == turn["pending"] == len(turn["v23_draw_contexts"]) == effective
    assert turn["done"] == (effective == 0)
    assert player["next_debt"] == 0
    assert player["daniya_particles"] == (4 if rounds else d.PASSIVE)
    restored = _reload(state)
    before = battle.dumps(restored)
    assert not battle.roll_count(restored, 0, "重发不会重抽")["changed"]
    assert battle.dumps(restored) == before


def test_round_limit_includes_passive_work_and_reloaded_moves(monkeypatch):
    state = new_game(version=29)
    _roll(monkeypatch, state, 4)
    record(state, "curtain")
    assert state["sides"][0]["daniya_particles"] == d.PASSIVE + 1
    state = _reload(state)
    record(state, "world-work")
    player, enemy = state["sides"]
    assert player["daniya_particles"] == d.PASSIVE + 3 == d.ROUND_CAP
    record(state, "world-work")
    assert player["daniya_particles"] == player["daniya_particles_total"] == d.ROUND_CAP
    record(state, "world-work", side=1, copy=True)
    assert enemy["daniya_particles"] == 0
    state = _next_round(state)
    battle.roll_count(state, 0, "第二轮")
    assert state["sides"][0]["daniya_particles"] == d.ROUND_CAP + d.PASSIVE
    for _ in range(3):
        record(state, "world-work")
    assert state["sides"][0]["daniya_particles"] == d.PARTICLE_CAP
    state = _next_round(state)
    assert state["sides"][0]["daniya_disillusion_rounds"] == 2
    battle.roll_count(state, 0, "幻灭")
    record(state, "curtain")
    assert state["sides"][0]["daniya_particles"] == d.PARTICLE_CAP


@pytest.mark.parametrize(
    "rounds,particles,injury,after,spent",
    [
        (0, 1, "heavy", "heavy", 0),
        (0, 2, "light", "none", 0),
        (0, 2, "heavy", "light", 0),
        (0, 3, "exhausted", "exhausted", 0),
        (0, 4, "exhausted", "heavy", 0),
        (2, d.ATTACK_GUARD_COST - 1, "heavy", "heavy", 0),
        (2, d.ATTACK_GUARD_COST, "heavy", "none", d.ATTACK_GUARD_COST),
        (2, d.ATTACK_GUARD_COST, "light", "none", d.ATTACK_GUARD_COST),
        (2, 3, "exhausted", "exhausted", 0),
        (2, 4, "exhausted", "heavy", 4),
    ],
)
def test_guard_thresholds_costs_and_repeated_settlement(rounds, particles, injury, after, spent):
    state = new_game(version=29)
    player = state["sides"][0]
    if rounds:
        attack(player, rounds=rounds, particles=particles)
    else:
        player["daniya_particles"] = particles
    assert daniya_battle.reduce_injury(player, injury, version=29)[0] == after
    restored = _reload(state)
    assert daniya_battle.reduce_injury(restored["sides"][0], injury, version=29)[0] == after
    assert restored["sides"][0]["daniya_particles"] == particles - spent
    following = _next_round(restored)["sides"][0]
    assert following["daniya_guard_cd"] == int(injury != after)
    assert following["daniya_exhaust_guard_used"] == (injury == "exhausted" and after == "heavy")


def test_flawless_lowers_threshold_and_cannot_bypass_cooldown():
    state = new_game(version=29)
    record(state, "flawless")
    player = state["sides"][0]
    assert player["daniya_particles"] == 1
    assert daniya_battle.reduce_injury(player, "heavy", version=29)[0] == "light"
    assert player["daniya_particles"] == 1
    state = _next_round(state)
    record(state, "flawless")
    player = state["sides"][0]
    assert daniya_battle.reduce_injury(player, "heavy", version=29)[0] == "heavy"
    assert player["daniya_particles"] == 2
    state = _next_round(state)
    assert daniya_battle.reduce_injury(state["sides"][0], "light", version=29)[0] == "none"


def test_full_charge_survives_damage_then_guard_skips_first_attack_round(monkeypatch):
    fix_draws(monkeypatch, loser=0, injury="heavy")
    state = new_game(version=29)
    state["sides"][0]["daniya_particles"] = d.THRESHOLD - 1
    for expected_injury, form, remaining, cooldown in (
        ("light", "disillusion", 2, 1),
        ("heavy", "disillusion", 1, 0),
        ("none", "staging", 0, 1),
    ):
        record(state, "curtain")
        record(state, "blue", side=1)
        result = battle.resolve_round(state, "daniya-test")
        assert result["injury_effective"] == expected_injury
        state = _reload(state)
        player = state["sides"][0]
        assert (player["daniya_form"], player["daniya_disillusion_rounds"]) == (form, remaining)
        assert player["daniya_particles"] == (d.THRESHOLD if remaining else 0)
        assert player["daniya_guard_cd"] == cooldown
    record(state, "world-work")
    assert daniya_battle.reduce_injury(state["sides"][0], "light", version=29)[0] == "light"


@pytest.mark.parametrize("domain,expected", [("hit", 2), ("simple-domain", 0)])
def test_low_charge_needs_a_successful_domain(monkeypatch, domain, expected):
    fix_draws(monkeypatch, domain=domain, loser=1)
    state = new_game(version=29)
    record(state, "domain")
    record(state, "blue", side=1)
    battle.resolve_round(state, "daniya-test")
    player = _reload(state)["sides"][0]
    assert player["daniya_disillusion_rounds"] == expected
    assert player["daniya_particles"] < d.THRESHOLD


def test_exhaustion_save_shares_cooldown_and_can_only_trigger_once():
    state = new_game(version=29)
    state["sides"][0]["daniya_particles"] = 5
    assert daniya_battle.reduce_injury(state["sides"][0], "light", version=29)[0] == "none"
    state = _next_round(state)
    player = state["sides"][0]
    assert player["daniya_guard_cd"] == 1
    assert daniya_battle.reduce_injury(player, "exhausted", version=29)[0] == "exhausted"
    assert not player["daniya_exhaust_guard_used"]
    state = _next_round(state)
    player = state["sides"][0]
    assert daniya_battle.reduce_injury(player, "exhausted", version=29)[0] == "heavy"
    assert player["daniya_particles"] == 5
    state = _next_round(state)
    assert state["sides"][0]["daniya_guard_cd"] == 1
    assert daniya_battle.reduce_injury(state["sides"][0], "light", version=29)[0] == "light"
    state = _next_round(state)
    player = state["sides"][0]
    assert player["daniya_guard_cd"] == 0
    assert daniya_battle.reduce_injury(player, "exhausted", version=29)[0] == "exhausted"


def test_saved_battle_28_still_spends_before_switch_and_has_no_attack_guard(monkeypatch):
    state = _reload(new_game(version=28))
    turn = _roll(monkeypatch, state, 1)
    assert turn["effective"] == 1
    player = state["sides"][0]
    assert player["daniya_particles"] == 0
    player["daniya_particles"] = 5
    record(state, "curtain")
    assert player["daniya_particles"] == 6
    assert daniya_battle.reduce_injury(player, "heavy", version=28)[0] == "light"
    assert player["daniya_particles"] == 4
    player["turn"] = battle.fresh_turn()
    assert daniya_battle.reduce_injury(player, "light", version=28)[0] == "none"
    assert player["daniya_particles"] == 2
    attack(player, particles=6)
    player["turn"] = battle.fresh_turn()
    assert daniya_battle.reduce_injury(player, "heavy", version=28) == ("heavy", None)
