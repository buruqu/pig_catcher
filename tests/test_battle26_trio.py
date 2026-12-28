"""Battle 26 的原生三套战斗盘、派生结算与旧档边界。"""

from copy import deepcopy

import pytest

from pig_catcher.domain import battle, firefly_battle, xixi_battle
from pig_catcher.domain.battle_catalog import fighter_form_moves, fighter_moves
from pig_catcher.domain.models import CommandIdentity, ScopeKey
from pig_catcher.services import battle_views

IDENTITY = CommandIdentity(ScopeKey("qq", "1092931381"), "trio26", "test-user", "对战验收员")


def state(left, right="gojo", *, level=0, version=26):
    return battle.new_state(
        [{"fighter_id": left, "level": level}, {"fighter_id": right, "level": 0}],
        seed="trio", version=version,
    )


def play(current, move_id, side=0, **kwargs):
    p = current["sides"][side]
    snap = p["snapshot"]
    p["turn"].update(raw=1, effective=1, pending=1, done=False, v23_draw_contexts=[None])
    moves = fighter_moves(snap["fighter_id"], current["version"], level=snap["level"])
    move = next(move for move in moves if move.move_id == move_id)
    event = battle.apply_move(
        p, move, side=side, round_number=current["round"], version=current["version"], **kwargs,
    )
    event.update(side=side, round=current["round"], fighter_id=snap["fighter_id"])
    battle._apply_firefly_event_context(current, side, event)
    p["turn"]["events"].append(event)
    return event


def finish(current):
    for player in current["sides"]:
        player["turn"].update(done=True, pending=0, v23_draw_contexts=[])
    return battle.resolve_round(current, "trio")


@pytest.mark.parametrize("fighter_id", ["march-seven", "xixi", "firefly"])
def test_new_rosters_keep_old_slots_draw_weights_and_names(fighter_id):
    old = fighter_moves(fighter_id, 25)
    slots = [(m.move_id, m.name, m.resolved_draw_weight_units) for m in old]
    for level in range(6):
        new = fighter_moves(fighter_id, 26, level=level)
        assert [(m.move_id, m.name, m.resolved_draw_weight_units) for m in new] == slots
        assert new != old
    assert fighter_moves(fighter_id, 25) == old


@pytest.mark.parametrize("growth", [0, 8, 32])
def test_xixi_fixed_mark_bonus_does_not_multiply_growth(growth):
    current = state("xixi")
    p = current["sides"][0]
    p["xixi_overload_bonus"] = growth
    assert play(current, "xixi-surge")["gain"] == 11
    marked = play(current, "xixi-overload")
    assert marked["gain"] == 20 + growth + 18
    assert marked["xixi"]["mark_bonus"] == 18
    assert play(current, "xixi-overload")["gain"] == 20 + growth
    legacy, _ = xixi_battle.local_move(
        {"snapshot": {"fighter_id": "xixi"}, "xixi_mark": 1, "xixi_overload_bonus": growth, "turn": {}},
        "xixi-overload", 18, 1, version=25,
    )
    assert legacy == (18 + growth) * 2


def test_xixi_prison_mark_once_and_no_emperor_equipment():
    current = state("xixi")
    play(current, "xixi-surge")
    prison = play(current, "xixi-prison")
    assert prison["xixi"]["auto_overload"] and prison["opponent_next_debt"] == 1
    auto = play(current, "xixi-overload", automatic=True)
    assert auto["gain"] == 20 and "mark_bonus" not in auto["xixi"]
    assert not any("xixi-equipment" in m.tags for m in fighter_form_moves("xixi", "xixi-emperor", 26))


def test_xixi_hourglass_retracts_unplayed_preview_bonus_without_legacy_multiplier():
    current = state("xixi")
    p = current["sides"][0]
    attack = play(current, "xixi-attack")
    p["turn"]["pending"] = 4
    xixi_battle.finalize_turn(p, version=26)
    assert attack["gain"] == 13 + 6
    play(current, "xixi-hourglass")
    xixi_battle.finalize_turn(p, version=26)
    assert attack["gain"] == 13 + 1.5
    snapshot = deepcopy(p)
    xixi_battle.finalize_turn(p, version=26)
    assert snapshot == p


def test_firefly_combo_awards_one_entry_bonus_and_preserves_replay():
    current = state("firefly")
    assert play(current, "firefly-crimson-cocoon")["gain"] == 24
    skyfire = play(current, "sam-skyfire-bombardment")
    assert skyfire["gain"] == 44 + 20 + 20 and skyfire["opponent_reduction"] == 20
    assert skyfire["firefly_next_sam_bonus_used"] == 20
    followup = play(current, "sam-ignite-star-sea")
    assert followup["firefly_fuel_after"] == 0 and followup["firefly_sam_rounds_remaining"] == 3
    play(current, "blue", side=1)
    replay = battle.loads(battle.dumps(current))
    first = finish(current)
    second = finish(replay)
    assert first["winner"] == second["winner"] and first["carryover"] == second["carryover"]
    for result in (first, second):
        events = result["before"][0]["turn"]["events"]
        assert [e.get("firefly_entry_bonus", 0) for e in events] == [0, 8, 0]
        assert events[1]["gain"] == 92
        assert "firefly_entry_pending" not in result["before"][0]


def test_firefly_defer_entry_if_first_attack_cancelled_and_no_refresh():
    current = state("firefly")
    bomb = play(current, "sam-skyfire-bombardment")
    play(current, "sam-bottom-fire-slash")
    play(current, "defense", side=1)
    result = finish(current)
    events = result["before"][0]["turn"]["events"]
    assert bomb["firefly_entered_sam"]
    assert [e.get("firefly_entry_bonus", 0) for e in events] == [0, 8]
    assert events[0]["balance"]["effective_gain_after_interactions"] == 0


def test_firefly_entry_consumed_only_on_real_attack_and_not_on_echo_or_replay():
    current = state("firefly")
    first = play(current, "sam-skyfire-bombardment")
    first["xixi_ignored"] = True
    play(current, "firefly-crimson-cocoon")
    firefly_battle.settle_entry_bonus(current, [{}, {}], remaining=battle._remaining_event_gain)
    player = current["sides"][0]
    assert player["firefly_entry_pending"]
    second = play(current, "sam-ignite-star-sea")
    assert not second["firefly_entered_sam"]
    firefly_battle.settle_entry_bonus(current, [{}, {}], remaining=battle._remaining_event_gain)
    assert second["firefly_entry_bonus"] == 8
    saved = deepcopy(player)
    firefly_battle.settle_entry_bonus(current, [{}, {}], remaining=battle._remaining_event_gain)
    assert player == saved


def test_firefly_v25_unchanged_after_v26():
    current = state("firefly", version=25)
    assert play(current, "firefly-crimson-cocoon")["gain"] == 22
    skyfire = play(current, "sam-skyfire-bombardment")
    assert skyfire["gain"] == 78
    assert skyfire["firefly_next_sam_bonus_used"] == 10
    assert "firefly_entry_pending" not in current["sides"][0]


@pytest.mark.parametrize("level", range(6))
def test_march_counter_boost_once_per_round_only_on_real_absorption(level):
    current = state("march-seven", level=level)
    play(current, "march-shield")
    for _ in range(3):
        play(current, "blue", side=1)
    result = finish(current)
    facts = result["interactions"]["march_seven"]
    assert [f["absorbed"] for f in facts if f["kind"] == "shield-absorb"] == [8, 8, 2]
    counters = [f for f in facts if f["kind"] == "counter"]
    assert [f["first_counter_bonus"] for f in counters] == [level * 2, 0]
    assert [f["gain"] for f in counters] == [25 + level * 3, 25 + level]
    assert result["before"][0]["march"]["shield"] == 0


def test_march_does_not_counter_zero_contribution_and_pays_explicit_sword_followup():
    current = state("march-seven", right="sukuna")
    for move in ("march-tea", "march-hero", "march-sword", "march-sword", "march-sword", "march-sword"):
        play(current, move)
    play(current, "loan", side=1)
    result = finish(current)
    facts = result["interactions"]["march_seven"]
    assert not any(f["kind"] == "counter" for f in facts)
    assert [f["gain"] for f in facts if f["kind"] == "teacher-followup"] == [30]
    segments = [f["gain"] for f in facts if f["kind"] == "sword-segment"]
    assert 5 <= len(segments) <= 8 and set(segments) == {20}


@pytest.mark.parametrize(
    ("fighter_id", "expected", "obsolete"),
    [
        ("xixi", ("胜率权重+25", "消耗标记额外+18"), ("标记本招数值翻倍", "胜率+12。")),
        ("firefly", ("自己+65、对手-25", "首个有效萨姆攻击+8", "每层令萨姆技能额外+10"),
         ("飞萤之火选萨姆技+12", "焦土陨击的+12")),
        ("march-seven", ("首次+40，第二次+30", "每段+25", "自己+45，每消耗1点忆质再+5"),
         ("基础+12×", "本源威力", "额外+3仅")),
    ],
)
def test_level_five_cards_match_live_skill_values(fighter_id, expected, obsolete):
    card = battle_views.wheels(IDENTITY, fighter_id, 5)
    content = "\n".join([card.banner, *card.hints, *(
        row.value + row.note for panel in card.panels for row in panel.rows
    )])
    assert all(text in content for text in expected)
    assert not any(text in content for text in obsolete)


def test_trio_battle_notes_use_amounts_from_committed_facts():
    current = state("xixi")
    play(current, "xixi-surge")
    overloaded = play(current, "xixi-overload")
    assert "消耗标记额外+18" in battle_views.move_line(overloaded, version=26).note
    current = state("firefly")
    play(current, "sam-skyfire-bombardment")
    play(current, "blue", 1)
    skyfire = finish(current)["before"][0]["turn"]["events"][0]
    assert "变身首击+8" in battle_views.move_line(skyfire, version=26).note
    current = state("march-seven", level=5)
    play(current, "march-shield")
    play(current, "blue", 1)
    panel = battle_views._march_round_panel(finish(current), ["左", "右"])
    assert any("首次耗盾反击额外+10" in row.note and row.value == "+40" for row in panel.rows)
