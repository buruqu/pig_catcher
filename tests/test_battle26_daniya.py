"""Battle26 达妮娅两形态、终结和回响的跨回合结算。"""

from copy import deepcopy

import pytest

from pig_catcher.domain import battle, daniya_battle, daniya_resonance, daniya_v26
from pig_catcher.domain.battle_catalog import fighter_form_moves, fighter_moves


def new_game(*, level=0, version=26):
    return battle.new_state(
        [{"fighter_id": k, "level": level} for k in ("daniya", "gojo")], seed="daniya-test", version=version
    )


def record(state, suffix, *, side=0, copy=False):
    player = state["sides"][side]
    version = state["version"]
    level = player["snapshot"]["level"]
    if side == 0 or copy:
        pool = fighter_form_moves("daniya", player["daniya_form"] or "staging", version, level=level)
    else:
        pool = fighter_moves("gojo", version, level=level)
    move = next(m for m in pool if m.move_id.endswith(suffix))
    turn = player["turn"]
    turn.update(raw=turn["draws"] + 1, effective=turn["draws"] + 1, pending=1, done=False, v23_draw_contexts=[None])
    event = battle.apply_move(
        player, move, seed="daniya-test", round_number=state["round"], side=side, version=version, copy_context=copy
    )
    event.update(side=side, round=state["round"], fighter_id=player["snapshot"]["fighter_id"])
    turn["events"].append(event)
    return event


def attack(player, *, rounds=2, particles=3):
    player.update(daniya_form="disillusion", daniya_disillusion_rounds=rounds, daniya_particles=particles)


def fix_draws(monkeypatch, *, domain="hit", loser=0, injury="heavy"):
    old_choose, old_randbelow = battle.choose, battle.randbelow

    def choose(seed, key, wheel, **kwargs):
        if ":domain:solo:" in key:
            return domain, 0
        if key.endswith(":injury"):
            return injury, 0
        return old_choose(seed, key, wheel, **kwargs)

    def randbelow(seed, key, upper, **kwargs):
        if key.endswith(":winner"):
            return upper - 1 if loser == 0 else 0
        return old_randbelow(seed, key, upper, **kwargs)

    monkeypatch.setattr(battle, "choose", choose)
    monkeypatch.setattr(battle, "randbelow", randbelow)


def test_daniya_legacy_catalog_and_replay_are_frozen():
    old = new_game(version=25)
    old_event = record(old, "-domain")
    assert old_event["daniya_v19"] and old_event["daniya_particle_after"] * 2 == 1
    assert "daniya_disillusion_rounds" not in old["sides"][0]
    assert battle.dumps(old) == battle.dumps(battle.loads(battle.dumps(old)))
    assert [m.move_id for m in fighter_moves("daniya", 26)] == [m.move_id for m in fighter_moves("daniya", 25)]
    assert all(not m.loan and not m.draws for m in fighter_moves("daniya", 26))
    assert all("永久" not in m.description for m in fighter_moves("daniya", 26))


def test_frozen_juejue_mimic_keeps_daniya_functionality():
    def mimic(version):
        state = battle.new_state(
            [{"fighter_id": k, "level": 0} for k in ("juejue", "daniya")], seed="mimic", version=version
        )
        player = state["sides"][0]
        source = next(m for m in fighter_moves("daniya", 25) if m.move_id == "daniya-disillusion-flawless")
        move = next(m for m in fighter_moves("juejue", version) if m.move_id == "virtual-mimic")
        event = battle.apply_move(
            player,
            move,
            seed="mimic",
            round_number=1,
            side=0,
            version=version,
            consume_pending=False,
            mimic_override={
                "source_fighter_id": "daniya",
                "source_move_id": source.move_id,
                "source_tags": source.tags,
                "opponent_reduction": 35,
            },
        )
        return event["opponent_reduction"], event["opponent_next_debt"], event["opponent_exhaust_bonus_units"]

    assert mimic(26) == mimic(25)
    assert mimic(26)[1:] == (3, 5)


def test_native_charges_have_round_and_storage_limits_and_no_copy_grants():
    state = new_game()
    player, enemy = state["sides"]
    for suffix in ("world-work", "curtain", "timer", "flawless"):
        record(state, suffix)
    assert player["daniya_particles"] == 3
    assert player["daniya_permanent_reduction"] == 0
    player["turn"] = battle.fresh_turn()
    player["daniya_particles"] = 5
    record(state, "world-work")
    assert player["daniya_particles"] == 6
    record(state, "world-work", side=1, copy=True)
    assert enemy["daniya_particles"] == 0
    player["turn"] = battle.fresh_turn()
    player["turn"]["daniya_world_effects_disabled"] = True
    player["daniya_particles"] = 0
    record(state, "curtain")
    assert player["daniya_particles"] == 0


@pytest.mark.parametrize("suffix,cost,after", [("curtain", 2, "light"), ("flawless", 1, "light"), ("lie", 0, "none")])
def test_guard_once_even_when_read_twice(suffix, cost, after):
    state = new_game()
    player = state["sides"][0]
    player["daniya_particles"] = 2
    record(state, suffix)
    actual, fact = daniya_battle.reduce_injury(player, "heavy", version=26)
    assert (actual, fact["particle_cost"]) == (after, cost)
    assert player["daniya_particles"] == 3 - cost
    restored = battle.loads(battle.dumps(player))
    repeated, _ = daniya_battle.reduce_injury(restored, "heavy", version=26)
    assert repeated == after and restored["daniya_particles"] == 3 - cost


def test_only_one_exhaustion_save_no_second_protection_or_attack_guard():
    state = new_game()
    player = state["sides"][0]
    player["daniya_particles"] = 5
    record(state, "lie")
    result, fact = daniya_battle.reduce_injury(player, "exhausted", version=26)
    assert result == "heavy" and fact["exhaust_cost"] == 4 and player["daniya_particles"] == 2
    player["turn"] = battle.fresh_turn()
    player["daniya_particles"] = 6
    assert daniya_battle.reduce_injury(player, "exhausted", version=26)[0] == "exhausted"
    attack(player, particles=6)
    player["daniya_exhaust_guard_used"] = False
    for injury in ("light", "heavy", "exhausted"):
        assert daniya_battle.reduce_injury(player, injury, version=26) == (injury, None)


@pytest.mark.parametrize(
    "outcome,particles,loser,expected",
    [
        ("hit", 1, 0, 2),
        ("simple-domain", 0, 0, 0),
        ("simple-domain", 5, 1, 2),
        ("simple-domain", 5, 0, 0),
    ],
)
def test_damage_before_switch_and_no_domain_multipliers(monkeypatch, outcome, particles, loser, expected):
    fix_draws(monkeypatch, domain=outcome, loser=loser)
    state = new_game()
    player = state["sides"][0]
    player["daniya_particles"] = particles
    event = record(state, "domain")
    record(state, "blue", side=1)
    result = battle.resolve_round(state, "daniya-test")
    assert player["daniya_disillusion_rounds"] == expected
    assert player["daniya_form"] == ("disillusion" if expected else "staging")
    assert player["next_action_bonus"] == 0
    if outcome == "hit":
        assert result["before"][0]["weight"] == event["gain"] + 5
        assert result["injury_effective"] == "light"
        assert player["daniya_particles"] == 0


def test_attack_threat_is_once_per_round_and_cannot_extend_attack(monkeypatch):
    fix_draws(monkeypatch, loser=1)
    state = new_game()
    player, enemy = state["sides"]
    attack(player, particles=5)
    record(state, "timer")
    record(state, "timer")
    record(state, "domain")
    record(state, "domain")
    record(state, "blue", side=1)
    result = battle.resolve_round(state, "daniya-test")
    assert result["injury_modifiers"]["daniya_current_delta_units"] == 10
    assert sum(e["opponent_reduction"] for e in result["before"][0]["turn"]["events"]) == 12
    assert player["daniya_particles"] == 4 and player["daniya_disillusion_rounds"] == 1
    assert not enemy["injury_exhaust_bonus_units"]
    assert "daniya_current_delta_units" not in battle._dynamic_injury_wheel(state, 1)[1]


def test_finisher_occupies_one_draw_even_across_reload_and_never_replaces_forced_slot(monkeypatch):
    fix_draws(monkeypatch, loser=1)
    state = new_game()
    player = state["sides"][0]
    attack(player, rounds=1, particles=6)
    player.update(daniya_finisher_entropy=True, heavy=True, risk=2)
    player["turn"].update(
        raw=3, effective=3, pending=3, done=False, forced_milk_dragon_count=1, v23_draw_contexts=[None] * 3
    )
    first = battle.play_chunk(state, 0, "daniya-test", chunk_size=1)[0]
    assert "daniya_finisher" not in first
    state = battle.loads(battle.dumps(state))
    second = battle.play_chunk(state, 0, "daniya-test", chunk_size=1)[0]
    assert second["move_id"].startswith("daniya-black-hole-")
    assert second["daniya_finisher"] == {"spent": 3, "extra": 3 * daniya_v26.FINISH_GAIN + daniya_v26.ENTROPY_GAIN}
    state = battle.loads(battle.dumps(state))
    third = battle.play_chunk(state, 0, "daniya-test", chunk_size=1)[0]
    assert third["move_id"].startswith("daniya-disillusion-")
    record(state, "blue", side=1)
    result = battle.resolve_round(state, "daniya-test")
    player = state["sides"][0]
    assert player["daniya_form"] == "staging" and player["daniya_particles"] == 0
    assert player["heavy"] and player["risk"] == 2
    assert not result["forced_round_defeat"] and not result["dual_elite"]


def test_empty_last_round_never_grants_free_attack(monkeypatch):
    fix_draws(monkeypatch)
    state = new_game()
    player = state["sides"][0]
    attack(player, rounds=1, particles=6)
    player["turn"].update(raw=1, effective=0, pending=0, done=True)
    record(state, "blue", side=1)
    result = battle.resolve_round(state, "daniya-test")
    assert result["before"][0]["turn"]["events"] == []
    assert result["injury_effective"] == "heavy"
    assert player["daniya_form"] == "staging" and player["daniya_particles"] == 0


@pytest.mark.parametrize("level", range(6))
def test_level_points_are_applied_once_and_attack_ready_consumes_once(level):
    state = new_game(level=level)
    player = state["sides"][0]
    attack(player, particles=4)
    record(state, "lie")
    record(state, "lie")
    assert player["daniya_particles"] == 3
    first = record(state, "knock")
    second = record(state, "knock")
    move = next(m for m in daniya_v26.moves_for("disillusion", level) if m.move_id.endswith("-knock"))
    assert first["gain"] == move.gain + level + 15
    assert second["gain"] == move.gain + level
    assert not player["daniya_attack_ready"]
    assert not player["daniya_permanent_reduction"]
    assert not player.get("daniya_unignorable_exhaust_units")


def test_attack_resonance_preserves_each_following_total():
    state = new_game()
    player = state["sides"][0]
    attack(player)
    events = [record(state, suffix) for suffix in ("collapse", "knock", "timer")]
    totals = [e["total"] for e in events]
    daniya_resonance.draw(state, [1, 0], seed="daniya-test", choose=lambda *a, **kw: ("anger", 0))
    assert [e["total"] for e in events] == [t + 10 for t in totals]
    assert events[-1]["total"] == player["weight"]
    assert events[0]["balance"]["effective_gain"] == events[0]["gain"]


@pytest.mark.parametrize("kind", ["joy", "delight", "anger", "sorrow", "entropy"])
def test_resonance_is_single_use_per_pair_and_no_persistent_buffs(kind):
    state = new_game()
    player = state["sides"][0]
    if kind in ("anger", "sorrow"):
        attack(player)
    event = record(state, "collapse")
    before = deepcopy(event)

    def select(seed, key, wheel, **kwargs):
        assert kind in dict(wheel)
        return kind, 0

    for _ in range(2):
        facts = daniya_resonance.draw(state, [1, 0], seed="daniya-test", choose=select)
        assert len(facts) == 1 and facts[0]["kind"] == kind
    assert player["daniya_resonance_collapse_tokens"] == player["daniya_resonance_domain_tokens"] == 0
    assert not player["daniya_resonances"] and not player["daniya_entropy_guard_used"]
    assert player["daniya_finisher_entropy"] == (kind == "entropy")
    assert event["gain"] - before["gain"] == (10 if kind == "anger" else 0)
    assert event["opponent_reduction"] - before["opponent_reduction"] == (8 if kind == "sorrow" else 0)
    assert not daniya_resonance.action_bonus(player)
    assert not daniya_resonance.enemy_action_debt(player)
