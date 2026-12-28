"""Battle26 水镜。用真实轮盘的固定抽签验证结算、恢复和旧局。"""

from copy import deepcopy
from math import ceil

import pytest

from pig_catcher.domain import battle, luoli_resources, mirror_battle
from pig_catcher.domain.battle_catalog import fighter_moves

SEED = "luoli-window-35"


def _new(left="luoli", right="gojo", version=26):
    return battle.new_state([{"fighter_id": pig, "level": 0} for pig in (left, right)], seed=SEED, version=version)


def _resume(state):
    return battle.loads(battle.dumps(state))


def _resolve(state, order=(0, 1)):
    for side in order:
        battle.roll_count(state, side, SEED)
        while not state["sides"][side]["turn"]["done"]:
            battle.play_chunk(state, side, SEED)
    return battle.resolve_round(state, SEED)


def _script(monkeypatch, state, plans, order=(0, 1)):
    original = battle.choose

    def fixed(seed, key, wheel, **kwargs):
        parts = key.split(":")
        if key.endswith(":count"):
            return plans[int(parts[1])][0], 0
        if len(parts) == 4 and parts[2] == "move":
            side = int(parts[1])
            move_id = plans[side][1][int(parts[3]) - 1]
            fighter = state["sides"][side]["snapshot"]["fighter_id"]
            moves = fighter_moves(fighter, state["version"])
            index = next(i for i, m in enumerate(moves) if m.move_id == move_id)
            assert dict(wheel)[index] > 0
            return index, 0
        if ":domain:solo:" in key:
            return "hit", 0
        if key.endswith(":injury"):
            return "light", 0
        return original(seed, key, wheel, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(battle, "choose", fixed)
        return _resolve(state, order)


def _settle(state):
    return mirror_battle.settle_round_resources(state, round_value=battle.round_victory, version=state["version"])


def test_v25_playback_still_uses_its_exact_original_rules():
    state = _new(version=25)
    result = _resolve(state)
    assert [p["weight"] for p in result["before"]] == [227, 3]
    assert [v["next_round_weight"] for v in result["carryover"]] == [116, 4]
    assert [p["luoli_bills"] for p in _resolve(_resume(state))["before"]] == [0, 16]


@pytest.mark.parametrize(("count", "charged", "saved"), [(1, 2, 1), (6, 10, 6), (7, 12, 0), (14, 12, 0)])
def test_bill_capacity_settlement_and_restart(count, charged, saved):
    state = _new()
    player, victim = state["sides"]
    victim["weight"] = 100
    player["turn"]["events"] = [{"ordinal": 1, "mirror": {"bills_generated": count}}]
    receipt = mirror_battle.apply_directed_transfers(state, set())
    assert victim["luoli_bills"] == min(7, count)
    assert mirror_battle.apply_directed_transfers(state, set()) == receipt
    records = _settle(state)
    state = _resume(state)
    assert mirror_battle.apply_directed_transfers(state, set()) == receipt
    assert _settle(state) == records
    victim = state["sides"][1]
    assert victim["weight"] == 100 - charged
    assert victim["luoli_bills"] == saved
    assert sum(b["count"] for b in victim["luoli_resource_batches"]["bills"]) == saved
    assert records[0]["bills_spent"] == (7 if count >= 7 else 0)
    victim["turn"] = mirror_battle.finish_round(victim, version=26)
    luoli_resources.start_round(victim, 2)
    state["round"] = 2
    if not saved:
        assert not _settle(state)


def test_full_old_inventory_is_not_refreshed_by_new_items():
    state = _new()
    actor = state["sides"][0]
    assert luoli_resources.add_limited(actor, "cucumbers", 9) == 5
    luoli_resources.add_limited(actor, "bills", 6)
    actor["turn"] = {}
    luoli_resources.start_round(actor, 2)
    assert not luoli_resources.add_limited(actor, "cucumbers", 3)
    assert luoli_resources.add_limited(actor, "bills", 3) == 1
    assert actor["luoli_resource_batches"]["bills"] == [{"round": 1, "count": 6}, {"round": 2, "count": 1}]
    luoli_resources.spend_bills(actor, 2)
    actor = _resume(actor)
    actor["turn"] = {}
    assert luoli_resources.start_round(actor, 3) == {"cucumbers": 5, "bills": 4}
    assert actor["luoli_bills"] == 1
    assert actor["luoli_cucumbers"] == 0


def test_protection_consumes_already_present_full_bill_and_ignores_new_directed_effects():
    state = _new()
    source, target = state["sides"]
    luoli_resources.add_limited(target, "bills", 7)
    source["turn"]["events"] = [{"ordinal": 1, "mirror": {"bills_generated": 2, "allergy": True}}]
    assert mirror_battle.apply_directed_transfers(state, {1})[0]["suppressed"]
    assert not mirror_battle.prepare_debts(state, [{}, {}], {1}, SEED, choose=None, cancel=None, version=26)
    fact, = _settle(state)
    assert fact["bills_spent"] == 7 and fact["protected"]
    assert not fact["temporary_delta"] and not target["luoli_bills"]
    assert not target["turn"].get("luoli_allergy")


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_sleep_chain_wake_once_no_debt_cancellation_and_no_temporary_carry(monkeypatch, order):
    state = _new()
    _script(monkeypatch, state, [(1, ["luoli-sleep"]), (1, ["blue"])], order)
    state = _resume(state)
    assert state["sides"][0]["turn"]["luoli_sleep_bonus"]
    moves = ["luoli-with-cat", "luoli-mutsumi-moko", "luoli-live", "luoli-live", "luoli-pet-cat", "luoli-parfait"]
    result = _script(monkeypatch, state, [(1, moves), (1, ["blue"])], order)
    own, other = result["before"]
    assert own["turn"]["effective"] == 2
    assert len(own["turn"]["events"]) == 6
    records = [x for x in result["interactions"]["mirror"] if x["kind"] == "luoli-v26-settlement"]
    assert records[0]["wake_ordinal"] == 3 and records[0]["wake_bonus"] == 12
    assert records[0]["cucumbers"] == 5 and records[0]["heart_bonus"] == 6
    assert records[1]["bills_spent"] == 7 and records[1]["allergy_penalty"] == 6
    assert [r["temporary_delta"] for r in records] == [33, -18]
    assert all(not e.get("luoli_debt_invalidated") for e in other["turn"]["events"])
    assert other["luoli_bills"] == 0
    for receipt, carry in zip(records, result["carryover"], strict=True):
        start = carry["round_start_weight"]
        assert carry["round_gain"] == receipt["before"] - start
        assert carry["next_round_weight"] == start + ceil((receipt["before"] - start) / 2)
    state = _resume(state)
    assert not state["sides"][0]["turn"]["luoli_sleep_bonus"]
    next_result = _script(monkeypatch, state, [(1, ["luoli-pet-cat"]), (1, ["blue"])], order)
    assert next_result["before"][0]["luoli_cucumbers"] == 5
    assert next_result["before"][1]["luoli_bills"] == 0
    assert state["sides"][0]["luoli_cucumbers"] == 0
    assert state["sides"][0]["turn"]["luoli_resource_expired"]["cucumbers"] == 5


def test_wake_without_effective_gain_and_floor_do_not_leave_a_residue():
    state = _new()
    target = state["sides"][0]
    target["weight"] = 3
    target["turn"].update(luoli_sleep_bonus=True, luoli_allergy=True, events=[
        {"ordinal": 1, "gain": 40, "numeric_base": True, "balance": {"effective_gain_after_interactions": 0}},
    ])
    fact, = _settle(state)
    assert fact["wake_bonus"] == 0
    assert fact["after"] == 1 and fact["temporary_delta"] == -2
    assert not mirror_battle.finish_round(target, version=26)["luoli_sleep_bonus"]


def test_food_bonus_and_moko_are_once_only_and_only_for_current_batch():
    state = _new()
    actor = state["sides"][0]
    for slug in ("mutsumi-moko", "mutsumi-moko", "soba", "parfait", "soba", "parfait"):
        mirror_battle.local_move(actor, "luoli-" + slug, 0, version=26)
    assert actor["luoli_cucumbers"] == 1
    fact, = _settle(state)
    assert fact["bonus_cucumbers"] == 2 and actor["luoli_cucumbers"] == 3
    actor["turn"] = {}
    state["round"] = 2
    luoli_resources.start_round(actor, 2)
    mirror_battle.local_move(actor, "luoli-mutsumi-moko", 0, version=26)
    second, = _settle(state)
    assert not second["bonus_cucumbers"] and actor["luoli_cucumbers"] == 3


def test_both_players_hold_separate_batches_and_replay_is_order_independent(monkeypatch):
    initial = _new("luoli", "luoli")
    plan = [(3, ["luoli-soba", "luoli-parfait", "luoli-live"]), (2, ["luoli-live", "luoli-live"])]
    first = _script(monkeypatch, deepcopy(initial), plan)
    second = _script(monkeypatch, _resume(initial), plan, (1, 0))
    assert first["carryover"] == second["carryover"]
    assert first["winner_weight_units"] == second["winner_weight_units"]
    assert [(p["luoli_cucumbers"], p["luoli_bills"]) for p in first["before"]] == [(4, 6), (5, 0)]


def test_miumiu_disturb_strongest_once_and_mimic_reads_effective_value(monkeypatch):
    state = _new("miumiu")
    first = ["miumiu-disturb", "miumiu-softening", "miumiu-disturb", "miumiu-mimic"]
    result = _script(monkeypatch, state, [(4, first), (1, ["unlimited-purple"])])
    own, enemy = result["before"]
    assert own["turn"]["events"][-1]["gain"] == enemy["turn"]["events"][0]["gain"]
    assert state["sides"][1]["turn"]["miumiu_disturb"] == 24
    state = _resume(state)
    result = _script(monkeypatch, state, [(1, ["miumiu-mimic"]), (2, ["red", "blue"])])
    own, enemy = result["before"]
    first, second = enemy["turn"]["events"]
    assert first["balance"]["effective_gain_after_interactions"] == first["gain"] - 24
    assert second["balance"]["effective_gain_after_interactions"] == second["gain"]
    assert own["turn"]["events"][0]["gain"] == max(first["gain"] - 24, second["gain"])
    assert not state["sides"][1]["turn"]["miumiu_disturb"]
