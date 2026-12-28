"""只改数值：同一档位的新旧技能、轮盘、实际出招和旧邀请兼容。"""

from dataclasses import replace

import pytest

from pig_catcher.domain import battle, battle_v27
from pig_catcher.domain.battle_catalog import BATTLE_VERSION, FIGHTERS_BY_ID, fighter_form_moves, fighter_moves
from pig_catcher.services.battle_setup import upgrade_summary
from pig_catcher.services.battle_views import wheels

from .test_battle import world  # noqa: F401
from .test_battle26_combos import IDENTITY


@pytest.mark.parametrize("level", range(6))
def test_only_named_skill_points_change_and_all_tiers_match(level):
    changed = set()
    for name, definition in FIGHTERS_BY_ID.items():
        prior = fighter_moves(name, 26, level=level)
        current = fighter_moves(name, 27, level=level)
        if name == "juejue":
            assert current == prior
            continue
        assert current == fighter_moves(name, 28, level=level)
        if name == "daniya":
            assert current == tuple(
                move for form in definition.forms
                for move in fighter_form_moves(name, form.form_id, 27, level=level)
            )
        # 轮盘和强化只展示当前规则，旧局的点数按冻结版本单独核对。
        shown = {move.move_id: move for move in fighter_moves(name, level=level)}
        card = wheels(IDENTITY, name, level)
        lines = [row for panel in card.panels for row in panel.rows]
        for old, new in zip(prior, current, strict=True):
            if old.move_id not in battle_v27.POINTS or (name == "firefly" and level < 3):
                assert old == new
                continue
            changed.add(old.move_id)
            assert new.gain > old.gain > 0
            assert new.direction == "self" and new.gain_tenths is None
            assert replace(new, gain=old.gain, description=old.description) == old
            assert new.description == old.description.removeprefix(f"自身胜率+{old.gain}。")
            displayed = shown[new.move_id]
            assert any(line.label == displayed.name and f"自己+{displayed.gain + level}" in line.value.replace(" ", "")
                       for line in lines)
            if level:
                assert new.gain >= fighter_moves(name, 27, level=level - 1)[current.index(new)].gain
        if name in {"daniya", "asamu", "luoli", "miumiu"} and level < 5:
            first = shown[current[0].move_id]
            assert f"+{first.gain + level} →" in upgrade_summary({"fighter_id": name, "level": level})
    expected = set(battle_v27.POINTS)
    if level < 3:
        expected -= {key for key in expected if key.startswith(("firefly-", "sam-"))}
    assert changed == expected


@pytest.mark.parametrize("name,move_id,old_gain", [
    ("daniya", "daniya-staging-curtain", 56),
    ("luoli", "luoli-soba", 63),
    ("asamu", "asamu-bathe", 28),
    ("miumiu", "miumiu-observe", 43),
    ("firefly", "firefly-falling-sky", 72),
])
@pytest.mark.parametrize("level", [0, 5])
def test_actual_saved_turn_uses_original_version(name, move_id, old_gain, level):
    roster = [{"fighter_id": name, "level": level}, {"fighter_id": "juejue", "level": level}]
    saved = {}
    for version in (26, 27):
        state = battle.new_state(roster, seed="tier-check", version=version)
        saved[version] = battle.loads(battle.dumps(state))
    assert saved[26]["mimic_pool"] == saved[27]["mimic_pool"]
    for version in (27, 26):
        player = saved[version]["sides"][0]
        move = next(m for m in fighter_moves(name, version, level=level) if m.move_id == move_id)
        if not level and version == 26:
            assert move.gain == old_gain
        event = battle.apply_move(player, move, seed="tier-check", version=version, consume_pending=False)
        assert event["gain"] == move.gain + level
        assert "gain_bps" not in event["balance"]


@pytest.mark.parametrize("old_rule", (26, 27, 28))
async def test_existing_invite_retains_rule_and_pays_three_loot(world, old_rule):  # noqa: F811
    await world.invite()
    invited = await world.match()
    assert invited["definition_version"] == BATTLE_VERSION == 29
    snapshots = [p["snapshot"] for p in battle.loads(invited["state_json"])["sides"]]
    old = battle.new_state(snapshots, seed=invited["random_seed"], version=old_rule)
    async with world.db.transaction() as session:
        await session.execute(
            "UPDATE battle_matches SET definition_version=?,state_json=? WHERE battle_id=?",
            (old_rule, battle.dumps(old), invited["battle_id"]),
        )
    await world.send("接受", "challenge", actor=world.b)
    started = await world.match()
    assert battle.loads(started["state_json"])["version"] == old_rule
    done = await world.fight(already_started=True)
    assert done["definition_version"] == old_rule and done["status"] == "completed"
    assert (await world.db.fetch_one("SELECT total_uses FROM battle_loot"))[0] == 3
