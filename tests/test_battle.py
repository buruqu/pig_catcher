"""隔离SQLite下完整对战、资源账本、保护、重启、并发及战利品集成验收。"""

from __future__ import annotations

import asyncio
import sqlite3
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import timedelta
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

import pytest

from pig_catcher.commands.battle import BattleRequest, parse_battle_request
from pig_catcher.config.model import CatchingSection
from pig_catcher.domain.battle import apply_move, dumps, loads, new_state, resolve_round
from pig_catcher.domain.battle_catalog import (
    ACTION_TTL_MS,
    ASAMU_MOVES,
    ASAMU_PIG_TEMPLATE_IDS,
    DANIYA_PIG_TEMPLATE_IDS,
    FIGHTERS_BY_ID,
    JUEJUE_FORM_VIRTUAL,
    JUEJUE_PIG_TEMPLATE_IDS,
    JUEJUE_VIRTUAL_MOVES,
    BattleError,
)
from pig_catcher.domain.errors import (
    AssetStateConflictError,
    CatchCooldownError,
    DailyCatchLimitError,
    ReceiptConflictError,
)
from pig_catcher.domain.models import CommandIdentity, ScopeKey
from pig_catcher.domain.special_content import GOJO_PIG_TEMPLATE_ID, SUKUNA_PIG_TEMPLATE_ID
from pig_catcher.infrastructure.database import PigCatcherDatabase
from pig_catcher.infrastructure.repositories.activity_locks import require_unoccupied
from pig_catcher.infrastructure.repositories.dispatch import iso_ms, timestamp_ms
from pig_catcher.infrastructure.repositories.economy import EconomyRepository
from pig_catcher.infrastructure.repositories.framework import FrameworkRepository
from pig_catcher.infrastructure.repositories.restrictions import GIFT_TRANSFER_BAN, RestrictionRepository
from pig_catcher.services.administration import AdministrationService
from pig_catcher.services.battle import BattleService
from pig_catcher.services.gameplay import GameplayService

from .test_dispatch import NOW, seed_pigs
from .test_economy import _food_entry
from .test_gameplay import MutableClock, _database_with_catalog, _pig_entry


@dataclass
class BattleWorld:
    db: PigCatcherDatabase
    clock: MutableClock
    service: BattleService
    a: CommandIdentity
    b: CommandIdentity

    async def send(self, text="", section="profile", *, actor=None, mid=None, service=None):
        identity = replace(actor or self.a, message_id=mid or uuid4().hex)
        return await (service or self.service).execute(identity, parse_battle_request(text, section=section))

    async def invite(self, *, actor=None, target=None, mid=None, service=None):
        return await (service or self.service).execute(
            replace(actor or self.a, message_id=mid or uuid4().hex),
            BattleRequest("invite", {"target_user_id": (target or self.b).user_id}),
        )

    async def assign(self, actor=None, name="宿傩猪"):
        await self.send("设置 " + name, actor=actor)
        await self.send("确认", actor=actor)

    async def start(self):
        await self.invite()
        return await self.send("接受", "challenge", actor=self.b)

    async def match(self):
        return dict(await self.db.fetch_one("SELECT * FROM battle_matches ORDER BY sequence DESC LIMIT 1"))

    async def fight(self, *, already_started=False):
        if not already_started:
            await self.start()
        for _ in range(200):
            match = await self.match()
            state = loads(match["state_json"])
            if state["status"] == "completed":
                return match
            for index, actor in enumerate((self.a, self.b)):
                match = await self.match()
                current = loads(match["state_json"])
                if current["status"] != "active" or current["round"] != state["round"]:
                    break
                turn = current["sides"][index]["turn"]
                if turn["raw"] is None:
                    await self.send(section="count", actor=actor)
                elif not turn["done"]:
                    await self.send(section="move", actor=actor)
                elif all(item["turn"]["done"] for item in current["sides"]):
                    # 兼容热更新前已停在 /会赢的 阶段，以及贷款把出招数扣到0的回合。
                    await self.send(section="move", actor=actor)
        raise AssertionError("fixture match did not end in 200 actions")

    async def fund(self, actor=None):
        identity = actor or self.a
        async with self.db.transaction() as session:
            await EconomyRepository().apply_currency_change(
                session,
                player_id=identity.player_id,
                scope_id=identity.scope.value,
                amount=100000,
                reason_code="test",
                reason_text="fixture",
                source_object_type="test",
                source_object_id=uuid4().hex,
                ledger_entry_id=uuid4().hex,
                idempotency_key=uuid4().hex,
                now=iso_ms(timestamp_ms(self.clock.now())),
            )


@pytest.fixture
async def world(tmp_path: Path):
    entries = [_pig_entry(f"star-{star}", rarity=star, group_id="100" if star == 6 else None) for star in range(1, 7)]
    entries.extend(
        [
            _pig_entry(SUKUNA_PIG_TEMPLATE_ID, rarity=5, display_name="宿傩猪"),
            _pig_entry(GOJO_PIG_TEMPLATE_ID, rarity=5, display_name="五条猪"),
            _pig_entry(ASAMU_PIG_TEMPLATE_IDS[0], rarity=5, display_name="阿萨姆猪"),
            _pig_entry(DANIYA_PIG_TEMPLATE_IDS[0], rarity=5, display_name="达妮娅猪"),
            _pig_entry(JUEJUE_PIG_TEMPLATE_IDS[0], rarity=5, display_name="撅撅猪"),
        ]
    )
    db = await _database_with_catalog(tmp_path, [*entries, _food_entry(5)])
    a = CommandIdentity(ScopeKey("qq", "100"), "s100", "200", "挑战者", "fixture", "对战测试群")
    b = replace(a, user_id="201", display_name="应战者")
    for person, template in ((a, SUKUNA_PIG_TEMPLATE_ID), (b, GOJO_PIG_TEMPLATE_ID)):
        await seed_pigs(db, person, template_id=template, count=2)
    await seed_pigs(db, a, template_id=ASAMU_PIG_TEMPLATE_IDS[0], count=1)
    await seed_pigs(db, b, template_id=DANIYA_PIG_TEMPLATE_IDS[0], count=1)
    await seed_pigs(db, a, template_id=JUEJUE_PIG_TEMPLATE_IDS[0], count=1)
    clock = MutableClock(NOW)
    w = BattleWorld(
        db,
        clock,
        BattleService(
            db, clock=clock, seed_factory=lambda: "battle-integration", catching=CatchingSection(cooldown_seconds=0)
        ),
        a,
        b,
    )
    await w.assign(a)
    await w.assign(b, "五条猪")
    try:
        yield w
    finally:
        await db.close()


async def test_full_battle_and_three_normal_catches_auto_deliver_to_winner(world):
    match = await world.fight()
    assert match["status"] == "completed"
    assert len(await world.db.fetch_all("SELECT * FROM battle_daily_uses")) == 2
    assert not await world.db.fetch_all("SELECT * FROM asset_occupancies WHERE purpose='battle'")
    state = loads(match["state_json"])
    winner, loser = (world.a, world.b) if state["winner"] == 0 else (world.b, world.a)
    assert f"{winner.display_name} 获胜" in (await world.send(section="status")).view.banner
    assert (await world.db.fetch_one("SELECT recipient_id FROM battle_loot"))[0] == winner.player_id
    for ordinal in range(1, 4):
        identity = replace(loser, message_id=f"loot-{ordinal}")
        result = await world.service.execute_pending_loot(identity)
        assert result is not None
        assert f"{3 - ordinal}/3" in result.view.text()
        assert "最终概率" in result.view.text() and winner.display_name in result.view.text()
        repeated = await world.service.execute_pending_loot(identity)
        assert repeated is not None
        assert repeated.receipt.receipt_id == result.receipt.receipt_id
    deliveries = await world.db.fetch_all(
        "SELECT p.* FROM battle_loot_deliveries d JOIN pig_instances p USING(pig_instance_id)"
    )
    assert len(deliveries) == 3 and all(row["owner_player_id"] == winner.player_id for row in deliveries)
    assert (await world.db.fetch_one("SELECT used FROM battle_loot"))[0] == 3
    catch_receipts = await world.db.fetch_one(
        "SELECT COUNT(*) FROM command_receipts WHERE command_name='pig-catcher.catch'"
    )
    assert catch_receipts[0] == 3
    assert (await world.db.fetch_one("SELECT SUM(coin_balance) FROM players"))[0] == 0
    assert (await world.db.fetch_one("SELECT SUM(experience) FROM players"))[0] == 0
    facts = await world.db.fetch_all(
        "SELECT * FROM activity_facts WHERE source_type='battle' AND subevent_id LIKE 'loot:%'"
    )
    assert len(facts) == 6 and all(loads(row["payload_json"])["battle_id"] == match["battle_id"] for row in facts)
    assert await world.service.execute_pending_loot(replace(loser, message_id="loot-sixth")) is None
    with pytest.raises(BattleError, match="没有待交付"):
        await world.send(section="loot", actor=loser)
    assert await world.db.fetch_all("PRAGMA foreign_key_check") == []
    assert [r[0] for r in await world.db.fetch_all("PRAGMA integrity_check")] == ["ok"]


async def test_auto_loot_does_not_replace_an_existing_normal_catch_receipt(world):
    normal = GameplayService(world.db, world.service.catching, clock=world.clock)
    before: dict[str, str] = {}
    for actor in (world.a, world.b):
        identity = replace(actor, message_id="ordinary-before-battle")
        before[actor.player_id] = (await normal.catch(identity)).receipt.receipt_id
    await world.fight()
    grant = await world.db.fetch_one("SELECT * FROM battle_loot")
    loser = world.a if grant["actor_id"] == world.a.player_id else world.b
    identity = replace(loser, message_id="ordinary-before-battle")
    assert await world.service.execute_pending_loot(identity) is None
    assert (await normal.catch(identity)).receipt.receipt_id == before[loser.player_id]
    assert (await world.db.fetch_one("SELECT used FROM battle_loot"))[0] == 0


async def test_round_settles_after_both_moves_and_shows_every_action_for_both_fighters(world):
    await world.start()
    settled = None
    for side, actor in enumerate((world.a, world.b)):
        count_result = await world.send(section="count", actor=actor)
        assert count_result.view.fighters[side].count_wheel is not None
        assert not count_result.view.wheels
        while True:
            state = loads((await world.match())["state_json"])
            if state["round"] != 1 or state["status"] != "active":
                break
            if state["sides"][side]["turn"]["done"]:
                break
            move_result = await world.send(section="move", actor=actor)
            assert move_result.view.fighters[side].move_wheel is not None
            assert move_result.view.fighters[side].action_lines
            if move_result.view.title != "双方出招 · 回合结算":
                assert not move_result.view.wheels
            if move_result.view.title == "双方出招 · 回合结算":
                settled = move_result
                break
    assert settled is not None
    assert settled.view.title == "双方出招 · 回合结算"
    assert all(fighter.action_lines for fighter in settled.view.fighters)
    assert all(fighter.ready == "本回合已结算" for fighter in settled.view.fighters)
    stored_moves = await world.db.fetch_all(
        "SELECT side,COUNT(*) FROM battle_moves WHERE round_number=1 GROUP BY side ORDER BY side"
    )
    assert [len(fighter.action_lines) for fighter in settled.view.fighters] == [row[1] for row in stored_moves]
    assert len(await world.db.fetch_all("SELECT * FROM battle_rounds")) == 1
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM activity_facts WHERE subevent_id LIKE 'ready:%'"))[0] == 0


async def test_asamu_domain_copies_persist_two_moves_and_facts_with_exact_fraction(world):
    await world.assign(world.a, "阿萨姆猪")
    await world.assign(world.b, "达妮娅猪")
    await world.start()
    match = await world.match()
    state = loads(match["state_json"])
    assert [side["snapshot"]["fighter_id"] for side in state["sides"]] == ["asamu", "daniya"]

    # 复原已开局 Battle25 的冻结参数，确保新版服务仍可接续和结算旧账本。
    state = new_state([s["snapshot"] for s in state["sides"]], seed=match["random_seed"], version=25)
    setup_seed = "service-asamu-domain-setup"
    daniya_domain = next(
        move for move in FIGHTERS_BY_ID["daniya"].moves if move.move_id == "daniya-staging-domain"
    )
    for side, move in ((0, ASAMU_MOVES[-1]), (1, daniya_domain)):
        player = state["sides"][side]
        player["turn"].update(raw=1, effective=1, pending=1, done=False)
        event = apply_move(
            player,
            move,
            seed=setup_seed,
            round_number=state["round"],
            side=side,
            version=state["version"],
        )
        event.update(round=state["round"], side=side, fighter_id=player["snapshot"]["fighter_id"])
        player["turn"]["events"].append(deepcopy(event))
        player["turn"]["done"] = True

    # Battle25 的已知领域战样本。阿萨姆复制的帷幕终景先按精确值 20 × 2.8 计算，
    # 胜权取整为 56，而原始分数保存在校准记录，不能再按 Battle19 断言总值。
    seed = "service-asamu-domain-copy-44"

    async with world.db.transaction() as session:
        await session.execute(
            "UPDATE battle_matches SET definition_version=25,random_seed=?,state_json=? WHERE battle_id=?",
            (seed, dumps(state), match["battle_id"]),
        )

    result = await world.send(section="move", actor=world.a, mid="asamu-domain-copy-persistence")
    assert result.view.title == "双方出招 · 回合结算"

    move_rows = await world.db.fetch_all(
        "SELECT event_json FROM battle_moves WHERE battle_id=? AND round_number=1 ORDER BY ordinal",
        (match["battle_id"],),
    )
    stored_moves = [loads(row["event_json"]) for row in move_rows]
    assert len(stored_moves) == 2
    assert [event["copy_slot"] for event in stored_moves] == [1, 2]
    assert all(event["generated_by"] == "asamu-domain-copy" for event in stored_moves)

    fact_rows = await world.db.fetch_all(
        """SELECT player_id,payload_json FROM activity_facts
        WHERE source_type='battle' AND source_id=? AND subevent_id LIKE 'move:1:%'
        ORDER BY subevent_id""",
        (match["battle_id"],),
    )
    stored_facts = [loads(row["payload_json"]) for row in fact_rows]
    assert len(stored_facts) == 2
    assert all(row["player_id"] == world.a.player_id for row in fact_rows)
    assert stored_facts == stored_moves

    copied = next(
        event for event in stored_moves if event["source_move_id"] == "daniya-staging-curtain"
    )
    assert type(copied["gain"]) is int and copied["gain"] == 56
    fact = next(f for f in copied["balance_adjustments"] if f["stage"] == "move-gain")
    assert fact["gain_bps"] == 28000
    assert type(fact["raw"]) is Fraction and fact["raw"] == Fraction(20, 1)
    assert type(fact["effective"]) is Fraction and fact["effective"] == Fraction(56, 1)
    raw_copied = next(
        row["event_json"]
        for row, event in zip(move_rows, stored_moves, strict=True)
        if event["source_move_id"] == "daniya-staging-curtain"
    )
    assert '"$battle-fraction":["0x14","0x1"]' in raw_copied

    replay = await world.send(section="move", actor=world.a, mid="asamu-domain-copy-persistence")
    assert replay.receipt.receipt_id == result.receipt.receipt_id
    assert (
        await world.db.fetch_one(
            "SELECT COUNT(*) FROM battle_moves WHERE battle_id=? AND round_number=1",
            (match["battle_id"],),
        )
    )[0] == 2
    assert (
        await world.db.fetch_one(
            """SELECT COUNT(*) FROM activity_facts
            WHERE source_type='battle' AND source_id=? AND subevent_id LIKE 'move:1:%'""",
            (match["battle_id"],),
        )
        )[0] == 2


async def test_chaos_domain_auto_mimic_persists_one_move_and_fact_and_replays_idempotently(world):
    await world.assign(world.a, "撅撅猪")
    await world.start()
    match = await world.match()
    state = loads(match["state_json"])
    assert state["sides"][0]["snapshot"]["fighter_id"] == "juejue"

    caster, target = state["sides"]
    caster["juejue_form"] = JUEJUE_FORM_VIRTUAL
    caster["turn"].update(raw=1, effective=1, pending=1, done=False)
    chaos_move = next(move for move in JUEJUE_VIRTUAL_MOVES if move.move_id == "chaos-domain")
    chaos = apply_move(
        caster,
        chaos_move,
        seed="service-chaos-domain",
        round_number=state["round"],
        side=0,
        version=state["version"],
    )
    chaos.update(round=state["round"], side=0, fighter_id="juejue")
    caster["turn"]["events"].append(deepcopy(chaos))
    caster["turn"]["done"] = True
    target["turn"].update(raw=0, effective=0, pending=0, done=True)

    seed = None
    for index in range(100):
        candidate = f"service-chaos-auto-mimic-{index}"
        probe = resolve_round(deepcopy(state), candidate)
        domain = probe["interactions"]["domain"]
        if domain and domain["hit_side"] == 0:
            seed = candidate
            break
    assert seed is not None
    async with world.db.transaction() as session:
        await session.execute(
            "UPDATE battle_matches SET random_seed=?,state_json=? WHERE battle_id=?",
            (seed, dumps(state), match["battle_id"]),
        )

    message_id = "chaos-domain-auto-mimic-persistence"
    result = await world.send(section="move", actor=world.a, mid=message_id)
    assert result.view.title == "双方出招 · 回合结算"
    move_rows = await world.db.fetch_all(
        """SELECT side,ordinal,event_json FROM battle_moves
        WHERE battle_id=? AND round_number=1 ORDER BY side,ordinal""",
        (match["battle_id"],),
    )
    assert len(move_rows) == 1
    event = loads(move_rows[0]["event_json"])
    assert (move_rows[0]["side"], move_rows[0]["ordinal"]) == (0, event["ordinal"])
    assert event["ordinal"] > chaos["ordinal"]
    assert event["generated_by"] == "chaos-domain-auto-mimic"
    assert event["move_id"] == "virtual-mimic"

    fact_rows = await world.db.fetch_all(
        """SELECT player_id,subevent_id,payload_json FROM activity_facts
        WHERE source_type='battle' AND source_id=? AND subevent_id LIKE 'move:1:%'""",
        (match["battle_id"],),
    )
    assert len(fact_rows) == 1
    assert fact_rows[0]["player_id"] == world.a.player_id
    assert fact_rows[0]["subevent_id"] == f"move:1:{event['ordinal']}"
    assert loads(fact_rows[0]["payload_json"]) == event

    replay = await world.send(section="move", actor=world.a, mid=message_id)
    assert replay.receipt.receipt_id == result.receipt.receipt_id
    assert (
        await world.db.fetch_one(
            "SELECT COUNT(*) FROM battle_moves WHERE battle_id=? AND round_number=1",
            (match["battle_id"],),
        )
    )[0] == 1
    assert (
        await world.db.fetch_one(
            """SELECT COUNT(*) FROM activity_facts
            WHERE source_type='battle' AND source_id=? AND subevent_id LIKE 'move:1:%'""",
            (match["battle_id"],),
        )
    )[0] == 1


async def test_legacy_both_done_state_settles_on_next_move_without_reroll(world):
    await world.start()
    match = await world.match()
    state = loads(match["state_json"])
    for side in (0, 1):
        state["sides"][side]["turn"].update(raw=0, debt=0, effective=0, pending=0, done=True, ready=False)
    async with world.db.transaction() as session:
        await session.execute(
            "UPDATE battle_matches SET state_json=? WHERE battle_id=?",
            (dumps(state), match["battle_id"]),
        )
    result = await world.send(section="move", actor=world.a, mid="legacy-finish")
    assert result.view.title == "双方出招 · 回合结算"
    assert len(await world.db.fetch_all("SELECT * FROM battle_rounds")) == 1


async def test_confirm_binding_costs_all_levels_and_inherited_protection(world):
    await world.fund()
    for level in range(1, 6):
        await world.send("强化")
        result = await world.send("确认", mid=f"upgrade-{level}")
        await world.send("确认", mid=f"upgrade-{level}")
        assert f"+{level}" in result.view.text()
    assert (await world.db.fetch_one("SELECT coin_balance FROM players WHERE player_id=?", (world.a.player_id,)))[
        0
    ] == 100000 - 16600
    assert not await world.db.fetch_all("SELECT * FROM material_balances")
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")
    upgrades = await world.db.fetch_all("SELECT costs_json FROM battle_upgrades ORDER BY to_level")
    assert [loads(r[0]) for r in upgrades] == [{"coins": n} for n in (300, 800, 2000, 4500, 9000)]
    facts = await world.db.fetch_all("SELECT payload_json FROM activity_facts WHERE subevent_id='upgrade'")
    assert len(facts) == 5 and all(loads(r[0])["paid"] for r in facts)
    with pytest.raises(BattleError, match=r"强化\+5"):
        await world.send("强化")
    pig = await world.db.fetch_one("SELECT p.* FROM pig_instances p JOIN battle_training b USING(pig_instance_id)")
    async with world.db.transaction() as session:
        with pytest.raises(AssetStateConflictError, match="战斗保护"):
            await require_unoccupied(session, pig["pig_instance_id"])
    with pytest.raises(sqlite3.IntegrityError, match="战斗保护"):
        async with world.db.transaction() as session:
            await session.execute(
                "UPDATE pig_instances SET state='sold' WHERE pig_instance_id=?", (pig["pig_instance_id"],)
            )
    await world.send("解除保护")
    await world.send("确认")
    async with world.db.transaction() as session:
        await session.execute(
            "UPDATE pig_instances SET owner_player_id=? WHERE pig_instance_id=?",
            (world.b.player_id, pig["pig_instance_id"]),
        )
    protected = await world.db.fetch_one(
        "SELECT * FROM battle_protections WHERE pig_instance_id=?", (pig["pig_instance_id"],)
    )
    assert protected["player_id"] == world.b.player_id and protected["protected"] == 1
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM battle_upgrades WHERE player_id=?", (world.b.player_id,)))[
        0
    ] == 0
    assert (await world.db.fetch_one("SELECT level FROM battle_training"))[0] == 5


async def test_insufficient_coins_rolls_back_upgrade_and_all_resources(world):
    await world.send("强化")
    before = [tuple(r) for r in await world.db.fetch_all("SELECT * FROM currency_ledger")]
    with pytest.raises(BattleError, match="不足"):
        await world.send("确认")
    assert [tuple(r) for r in await world.db.fetch_all("SELECT * FROM currency_ledger")] == before
    assert not await world.db.fetch_all("SELECT * FROM battle_training")


async def test_old_material_preview_cannot_charge_coins(world):
    await world.fund()
    preview = await world.send("强化")
    assert "100000猪币" in preview.view.text() and "99700猪币" in preview.view.text()
    async with world.db.transaction() as session:
        await session.execute("UPDATE battle_pending SET payload_json=json_remove(payload_json,'$.costs')")
    with pytest.raises(BattleError, match="重新预览"):
        await world.send("确认")
    assert not await world.db.fetch_all("SELECT * FROM battle_upgrades")
    assert (await world.db.fetch_one("SELECT coin_balance FROM players WHERE player_id=?", (world.a.player_id,)))[
        0
    ] == 100000


async def temporary_invite(world):
    request = parse_battle_request(
        "自动 @应战者", section="challenge", target_user_id=world.b.user_id, target_name=world.b.display_name
    )
    return await world.service.execute(replace(world.a, message_id=uuid4().hex), request)


async def test_temporary_battle_requires_consent_and_preserves_profiles_tools_coupons(world):
    async with world.db.transaction() as session:
        await session.execute("UPDATE battle_profiles SET pig_instance_id=NULL,tool_id='wristband'")
        await session.execute("UPDATE battle_protections SET protected=0")
        await session.execute(
            "INSERT INTO achievement_reward_inventory VALUES(?,'ticket','battle-banner',1,'seed')", (world.b.player_id,)
        )
        await session.execute(
            "INSERT INTO achievement_coupon_selection VALUES(?,'battle-visual','battle-banner','seed')",
            (world.b.player_id,),
        )
    with pytest.raises(BattleError, match="还没有设置战斗猪"):
        await world.invite()
    panel = (await world.send()).view
    assert "/战斗猪 设置 " in panel.text() and panel.pigs[0].short_code in panel.text()
    invitation = await temporary_invite(world)
    assert "临时选空闲非收藏猪" in invitation.view.text()
    assert not await world.db.fetch_all("SELECT * FROM battle_daily_uses")
    assert not await world.db.fetch_all("SELECT * FROM asset_occupancies")
    with pytest.raises(BattleError, match="受邀者"):
        await world.send("接受", "challenge")
    await world.send("接受", "challenge", actor=world.b, mid="accept-temporary")
    await world.send("接受", "challenge", actor=world.b, mid="accept-temporary")
    assert len(await world.db.fetch_all("SELECT * FROM battle_daily_uses")) == 2
    assert len(await world.db.fetch_all("SELECT * FROM asset_occupancies")) == 2
    assert not await world.db.fetch_all("SELECT * FROM battle_protections WHERE protected=1")
    assert not await world.db.fetch_all(
        "SELECT * FROM battle_profiles WHERE pig_instance_id IS NOT NULL OR tool_id!='wristband'"
    )
    assert (await world.db.fetch_one("SELECT quantity FROM achievement_reward_inventory"))[0] == 1
    assert await world.db.fetch_one("SELECT * FROM achievement_coupon_selection")
    assert all(not s["snapshot"]["tool_id"] for s in loads((await world.match())["state_json"])["sides"])
    with pytest.raises(BattleError, match="出招数"):
        await world.send(section="move")
    await world.send(section="count")
    await world.send(section="move")


async def test_temporary_battle_cannot_replace_candidate_without_new_consent(world):
    await temporary_invite(world)
    pig = loads((await world.match())["invitation_json"])[1]["pig_instance_id"]
    async with world.db.transaction() as session:
        await session.execute("UPDATE pig_instances SET is_favorite=1 WHERE pig_instance_id=?", (pig,))
    with pytest.raises(BattleError, match="重新邀请"):
        await world.send("接受", "challenge", actor=world.b)
    assert not await world.db.fetch_all("SELECT * FROM battle_daily_uses")
    assert not await world.db.fetch_all("SELECT * FROM asset_occupancies")


async def test_group_mutex_roles_daily_quota_and_scopes(world):
    await world.invite()
    assert not await world.db.fetch_all("SELECT * FROM battle_daily_uses")
    with pytest.raises(BattleError, match="本群已有"):
        await world.invite(actor=world.b, target=world.a)
    with pytest.raises(BattleError, match="受邀者"):
        await world.send("接受", "challenge")
    await world.send("接受", "challenge", actor=world.b, mid="accept-once")
    await world.send("接受", "challenge", actor=world.b, mid="accept-once")
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM battle_daily_uses"))[0] == 2
    outsider = replace(world.a, user_id="202", display_name="观众")
    assert (await world.send(section="status", actor=outsider)).view.fighters
    with pytest.raises(BattleError, match="只有本场双方"):
        await world.send(section="move", actor=outsider)
    with pytest.raises(BattleError, match="没有等待"):
        await world.send(section="count", actor=replace(world.a, scope=ScopeKey("qq.official.bot2", "100")))
    await world.fight(already_started=True)
    world.clock.value += timedelta(seconds=61)
    await world.fight()
    world.clock.value += timedelta(seconds=61)
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM battle_daily_second_uses"))[0] == 2
    with pytest.raises(BattleError, match="次数已用完"):
        await world.invite()
    # 同一天还能交换主动/应战身份；不是每人总共只能一场。
    await world.invite(actor=world.b, target=world.a)
    await world.send("接受", "challenge", actor=world.a)
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM battle_daily_uses"))[0] == 4


async def test_admin_generation_reset_reopens_both_roles_without_deleting_original_usage(world):
    await world.fight()
    world.clock.value += timedelta(seconds=61)
    await world.fight()
    world.clock.value += timedelta(seconds=61)
    with pytest.raises(BattleError, match="次数已用完"):
        await world.invite()
    admin = AdministrationService(
        world.db,
        refresh_hours=(0, 8, 16),
        timezone_name="Asia/Shanghai",
        clock=world.clock,
        id_factory=lambda: "battle-reset-audit",
    )
    reset = await admin.reset_battle_quota(
        replace(world.a, message_id="reset-all-battle-roles"),
        command_name="pig-catcher.admin-reset-battle-quota",
        all_players=True,
    )
    assert reset.affected_players == 2
    assert "主动比划 2 次、被比划 2 次" in reset.receipt.text_summary
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM battle_daily_uses"))[0] == 2
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM battle_daily_quota_state"))[0] == 2

    world.clock.value += timedelta(seconds=61)
    await world.invite()
    await world.send("接受", "challenge", actor=world.b)
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM battle_daily_reuses"))[0] == 2
    assert {
        row[0]
        for row in await world.db.fetch_all(
            "SELECT role FROM battle_daily_reuses WHERE generation=1"
        )
    } == {"initiator", "opponent"}


async def test_expiry_accept_day_and_no_non_natural_loot(world):
    world.clock.value = NOW.replace(hour=15, minute=59)
    await world.invite()
    world.clock.value += timedelta(minutes=2)
    await world.send("接受", "challenge", actor=world.b)
    assert (await world.db.fetch_one("SELECT accepted_day FROM battle_matches"))[0] == "2026-08-28"
    await world.send("认输", "challenge")
    await world.send("确认认输", "challenge")
    assert (await world.match())["status"] == "surrendered"
    assert not await world.db.fetch_all("SELECT * FROM battle_loot")
    assert not await world.db.fetch_all("SELECT * FROM asset_occupancies")
    await world.invite(actor=world.b, target=world.a)
    world.clock.value += timedelta(minutes=5)
    result = await world.send(section="status")
    assert "超时结束" in result.view.text()
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM battle_daily_uses"))[0] == 2


async def test_timeout_queries_do_not_extend_and_old_operations_release(world):
    await world.start()
    expires = (await world.match())["expires_ms"]
    world.clock.value += timedelta(minutes=5)
    await world.send(section="status")
    assert (await world.match())["expires_ms"] == expires
    await world.send(section="count", mid="count-one")
    extended = (await world.match())["expires_ms"]
    assert extended > expires
    world.clock.value += timedelta(minutes=1)
    await world.send(section="count", mid="count-two")
    await world.send(section="count", mid="count-one")
    assert (await world.match())["expires_ms"] == extended
    world.clock.value += timedelta(milliseconds=ACTION_TTL_MS)
    async with world.db.transaction() as session:
        await FrameworkRepository().touch_identity(
            session, identity=world.a, now=iso_ms(timestamp_ms(world.clock.now()))
        )
    assert (await world.match())["status"] == "expired"
    assert not await world.db.fetch_all("SELECT * FROM asset_occupancies")
    assert not await world.db.fetch_all("SELECT * FROM battle_loot")


async def test_duplicate_concurrent_accept_and_restart_resume(world):
    await world.invite()
    db2 = PigCatcherDatabase(world.db.path)
    await db2.open()
    other = BattleService(db2, clock=world.clock, catching=world.service.catching)
    try:
        results = await asyncio.gather(
            world.send("接受", "challenge", actor=world.b, mid="same-accept"),
            world.send("接受", "challenge", actor=world.b, mid="same-accept", service=other),
        )
        assert results[0].receipt.receipt_id == results[1].receipt.receipt_id
        await world.send(section="count", mid="same-count")
        initial = loads((await world.match())["state_json"])
        await world.send(section="count", mid="same-count", service=other)
        assert initial == loads((await world.match())["state_json"])
        await world.send(section="move", service=other, mid="same-moves")
        once = loads((await world.match())["state_json"])
        await world.send(section="move", mid="same-moves")
        assert once == loads((await world.match())["state_json"])
        assert (await world.db.fetch_one("SELECT COUNT(*) FROM battle_daily_uses"))[0] == 2
    finally:
        await db2.close()


async def test_tools_reserve_refund_and_actual_numeric_use(world):
    await world.fund()
    await world.fund(world.b)
    assert "/猪猪商城 对战" in (await world.send("制作 练习护腕 2")).view.text()
    assert "/猪猪商城 对战" in (await world.send("制作 应急绷带", actor=world.b)).view.text()
    assert not await world.db.fetch_all("SELECT * FROM battle_tools")
    assert (await world.db.fetch_one("SELECT SUM(coin_balance) FROM players"))[0] == 200000
    async with world.db.transaction() as session:
        for player, tool, quantity in ((world.a, "wristband", 2), (world.b, "bandage", 1)):
            await world.service.repo.tool_change(
                session,
                player.player_id,
                tool,
                quantity,
                reason="shop",
                source="fixture",
                key=tool,
                now_ms=timestamp_ms(world.clock.now()),
            )
    await world.send("器具 练习护腕")
    await world.send("器具 应急绷带", actor=world.b)
    await world.start()
    assert (await world.db.fetch_one("SELECT quantity FROM battle_tools WHERE player_id=?", (world.a.player_id,)))[
        0
    ] == 1
    with pytest.raises(BattleError, match="正在对战"):
        await world.send("强化")
    await world.send(section="count")
    await world.send(section="move")
    state = loads((await world.match())["state_json"])
    assert state["sides"][0]["tool_used"]
    await world.send("认输", "challenge")
    await world.send("确认认输", "challenge")
    assert (await world.db.fetch_one("SELECT quantity FROM battle_tools WHERE player_id=?", (world.b.player_id,)))[
        0
    ] == 1
    assert (await world.db.fetch_one("SELECT quantity FROM battle_tools WHERE player_id=?", (world.a.player_id,)))[
        0
    ] == 1


async def test_blacklist_pauses_remaining_loot_and_no_normal_stats(world):
    await world.fight()
    grant = await world.db.fetch_one("SELECT * FROM battle_loot")
    loser = world.a if grant["actor_id"] == world.a.player_id else world.b
    async with world.db.transaction() as session:
        await RestrictionRepository().upsert_restriction(
            session,
            restriction_id="fixture-ban",
            player_id=grant["recipient_id"],
            restriction_type=GIFT_TRANSFER_BAN,
            limit_value=None,
            starts_at=iso_ms(timestamp_ms(NOW)),
            expires_at=None,
            reason="fixture",
            source="test",
            created_by="test",
            now=iso_ms(timestamp_ms(NOW)),
        )
    with pytest.raises(BattleError, match="限制"):
        await world.send(section="loot", actor=loser)
    assert (await world.db.fetch_one("SELECT used FROM battle_loot"))[0] == 0
    world.clock.value += timedelta(days=8)
    async with world.db.transaction() as session:
        await session.execute("DELETE FROM player_restrictions WHERE restriction_id='fixture-ban'")
    await world.send(section="loot", actor=loser)
    assert (await world.db.fetch_one("SELECT used FROM battle_loot"))[0] == 1


async def test_loot_uses_shared_cooldown_and_hard_cap_but_no_normal_quota(world):
    await world.fight()
    grant = await world.db.fetch_one("SELECT * FROM battle_loot")
    loser = world.a if grant["actor_id"] == world.a.player_id else world.b
    world.service.catching = CatchingSection(cooldown_seconds=20)
    await world.send(section="loot", actor=loser)
    with pytest.raises(CatchCooldownError):
        await world.send(section="loot", actor=loser)
    normal = GameplayService(world.db, world.service.catching, clock=world.clock)
    with pytest.raises(CatchCooldownError):
        await normal.catch(replace(loser, message_id="ordinary-cooldown"))
    world.clock.value += timedelta(seconds=21)
    async with world.db.transaction() as session:
        await RestrictionRepository().upsert_restriction(
            session,
            restriction_id="fixture-limit",
            player_id=loser.player_id,
            restriction_type="catch-window-limit",
            limit_value=1,
            starts_at=iso_ms(timestamp_ms(NOW)),
            expires_at=None,
            reason="fixture",
            source="test",
            created_by="test",
            now=iso_ms(timestamp_ms(NOW)),
        )
    with pytest.raises(DailyCatchLimitError):
        await world.send(section="loot", actor=loser)
    assert (await world.db.fetch_one("SELECT used FROM battle_loot"))[0] == 1


async def test_normal_quota_exhaustion_preserves_extra_catches_and_reverse_cooldown(world):
    await world.fight()
    grant = await world.db.fetch_one("SELECT * FROM battle_loot")
    loser = world.a if grant["actor_id"] == world.a.player_id else world.b
    normal = GameplayService(world.db, world.service.catching, clock=world.clock)
    for ordinal in range(5):
        await normal.catch(replace(loser, message_id=f"ordinary-{ordinal}"))
    with pytest.raises(DailyCatchLimitError):
        await normal.catch(replace(loser, message_id="ordinary-limit"))
    world.service.catching = CatchingSection(cooldown_seconds=20)
    with pytest.raises(CatchCooldownError):
        await world.send(section="loot", actor=loser)
    world.clock.value += timedelta(seconds=21)
    assert "2/3" in (await world.send(section="loot", actor=loser)).view.text()
    with pytest.raises(DailyCatchLimitError):
        await normal.catch(replace(loser, message_id="ordinary-still-limit"))


async def test_confirmation_timeout_and_changed_instance(world):
    await world.send("强化")
    world.clock.value += timedelta(seconds=121)
    assert "过期" in (await world.send("确认")).view.title
    assert not await world.db.fetch_all("SELECT * FROM battle_training")
    await world.invite()
    await world.send("器具 无", actor=world.b)
    with pytest.raises(BattleError, match="发生变化"):
        await world.send("接受", "challenge", actor=world.b)
    assert not await world.db.fetch_all("SELECT * FROM battle_daily_uses")
    await world.fund()
    await world.service.execute(
        replace(world.a, message_id="conflict"), BattleRequest("craft", {"tool_id": "wristband", "quantity": 1})
    )
    with pytest.raises(ReceiptConflictError):
        await world.service.execute(
            replace(world.a, message_id="conflict"), BattleRequest("craft", {"tool_id": "wristband", "quantity": 2})
        )
