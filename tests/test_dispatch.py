"""派遣纯规则、原子奖励、占用、重启和所有关键操作的隔离离线验收。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from pig_catcher.commands.dispatch import DispatchRequest, parse_dispatch_request
from pig_catcher.config.model import CookingSection, EconomySection, RankingSection, TradingSection
from pig_catcher.domain.dispatch import (
    MATERIAL_SCALE,
    REGIONS_BY_ID,
    SPECIALTIES,
    DispatchError,
    block_yield,
    encounter_options,
    exploration_step,
    normalized_attribute,
    proficiency,
    random_at,
    safe_display_name,
    specialties,
    team_bonus,
    team_slots,
)
from pig_catcher.domain.enums import AssetKind
from pig_catcher.domain.errors import AssetStateConflictError, MigrationError
from pig_catcher.domain.models import AssetSelector, CommandIdentity, ScopeKey
from pig_catcher.infrastructure.database import PigCatcherDatabase
from pig_catcher.infrastructure.migrations import MIGRATIONS
from pig_catcher.infrastructure.repositories import EconomyRepository, FrameworkRepository, GameplayRepository
from pig_catcher.infrastructure.repositories.dispatch import DispatchRepository, iso_ms, timestamp_ms
from pig_catcher.infrastructure.repositories.materials import MaterialRepository
from pig_catcher.services.dispatch import DispatchService
from pig_catcher.services.economy import EconomyService
from pig_catcher.services.social import SocialService

from .test_gameplay import MutableClock, _database_with_catalog, _pig_entry

NOW = datetime(2026, 8, 27, 0, 0, tzinfo=UTC)
SAFE_SEED = next(
    f"safe-{i}" for i in range(1000) if all(random_at(f"safe-{i}", b, "encounter") >= 0.1 for b in range(1, 7))
)


@dataclass
class World:
    db: PigCatcherDatabase
    clock: MutableClock
    service: DispatchService
    identity: CommandIdentity

    async def send(self, text: str = "", section: str = "dispatch", *, message_id: str | None = None):
        return await self.service.execute(
            replace(self.identity, message_id=message_id or uuid4().hex), parse_dispatch_request(text, section=section)
        )

    async def team(self, slot: int = 1, names: str = "1星测试猪、1星测试猪、1星测试猪") -> None:
        await self.send(f"编队 {slot} {names}")
        await self.send("确认")

    async def start(self, route: str = "青草近郊", hours: int = 4, slot: int = 1, tool: str = "") -> dict:
        await self.send(f"出发 {slot} {route} {hours}小时 {tool}".strip())
        result = await self.send("确认")
        row = await self.db.fetch_one(
            "SELECT * FROM dispatch_trips WHERE player_id=? AND slot=? ORDER BY sequence DESC LIMIT 1",
            (self.identity.player_id, slot),
        )
        assert result.receipt is not None and row is not None
        return dict(row)

    async def advance(self, hours: float) -> None:
        self.clock.value += timedelta(hours=hours)
        await self.send()

    async def hold_tool(self, tool_id: str) -> None:
        async with self.db.transaction() as session:
            await session.execute("INSERT INTO dispatch_tools VALUES(?,?,1)", (self.identity.player_id, tool_id))

    async def material(self, key: str, quantity: int) -> None:
        async with self.db.transaction() as session:
            await MaterialRepository().change(
                session,
                player_id=self.identity.player_id,
                scope_id=self.identity.scope.value,
                material_id=key,
                delta_units=quantity * MATERIAL_SCALE,
                source_kind="test-seed",
                source_id="fixture",
                entry_key=uuid4().hex,
                now=iso_ms(timestamp_ms(self.clock.now())),
            )


async def seed_pigs(
    db: PigCatcherDatabase,
    identity: CommandIdentity,
    *,
    template_id: str = "low",
    count: int = 9,
    value: int = 100,
    now: datetime = NOW,
) -> list[str]:
    ids = []
    async with db.transaction() as session:
        at = iso_ms(timestamp_ms(now))
        await FrameworkRepository().touch_identity(session, identity=identity, now=at)
        template = await session.fetch_one("SELECT * FROM pig_templates WHERE template_id=?", (template_id,))
        assert template is not None
        for i in range(count):
            pig_id = uuid4().hex
            ids.append(pig_id)
            await GameplayRepository().insert_pig_instance(
                session,
                values={
                    "pig_instance_id": pig_id,
                    "short_code": uuid4().hex[:8].upper(),
                    "scope_id": identity.scope.value,
                    "owner_player_id": identity.player_id,
                    "template_id": template_id,
                    "template_version": 1,
                    "rarity": template["rarity"],
                    "display_name_snapshot": template["display_name"],
                    "size_value": 50,
                    "size_percentile": 0.5,
                    "weight_value": 70,
                    "weight_percentile": 0.5,
                    "fat_ratio": 1,
                    "official_value": value + i,
                    "ruleset_version": 32,
                    "random_snapshot_json": "{}",
                    "acquired_at": at,
                    "updated_at": at,
                },
            )
    return ids


@pytest.fixture
async def world(tmp_path: Path):
    db = await _database_with_catalog(
        tmp_path,
        [
            _pig_entry("low", rarity=1),
            _pig_entry("medium", rarity=3),
            _pig_entry("high", rarity=5),
            _pig_entry("six", rarity=6, group_id="100"),
        ],
    )
    identity = CommandIdentity(ScopeKey("qq", "100"), "stream-100", "200", "远行测试员", "fixture", "测试群")
    await seed_pigs(db, identity)
    clock = MutableClock(NOW)
    service = DispatchService(db, clock=clock, seed_factory=lambda: SAFE_SEED)
    async with db.transaction() as session:
        await EconomyRepository().apply_currency_change(
            session,
            player_id=identity.player_id,
            scope_id=identity.scope.value,
            amount=10000,
            reason_code="fixture",
            reason_text="离线测试",
            source_object_type="test",
            source_object_id="seed",
            ledger_entry_id=uuid4().hex,
            idempotency_key="seed",
            now=iso_ms(timestamp_ms(NOW)),
        )
    yield World(db, clock, service, identity)
    await db.close()


def test_formal_specialties_cover_all_pigs_and_low_star_templates():
    path = Path(__file__).resolve().parents[1] / "catalogs/formal/pig-and-food-definitions.json"
    pigs = [entry for entry in json.loads(path.read_text(encoding="utf-8"))["entries"] if entry["kind"] == "pig"]
    assert set(SPECIALTIES) == {entry["template_id"] for entry in pigs}
    assert len(pigs) == 257 and sum(entry["rarity"] <= 3 for entry in pigs) == 91
    assert specialties("future-unknown-template") == ("后勤",)


@pytest.mark.parametrize("count,ratio", [(1, 4), (2, 7), (3, 10)])
@pytest.mark.parametrize("bonus", [0, 25_000, 175_000, 300_000])
def test_fixed_point_yield_scales_members_and_never_rounds_up(count, ratio, bonus):
    main, supplies = block_yield(count, bonus)
    assert main == 6 * ratio * (1_000_000 + bonus)
    assert supplies == 2 * ratio * (1_000_000 + bonus)
    assert 6 * main == sum(block_yield(count, bonus)[0] for _ in range(6))


@pytest.mark.parametrize("hours,level", [(0, 0), (11, 0), (12, 1), (36, 2), (72, 3), (120, 4), (192, 5), (500, 5)])
def test_proficiency_thresholds(hours, level):
    assert proficiency(hours) == level


def test_attribute_neutral_and_team_rules():
    assert normalized_attribute(10, 10, 10) == 0.5
    assert normalized_attribute(float("nan"), 1, 2) == 0.5
    assert normalized_attribute(100, 1, 2) == 1
    assert normalized_attribute(None, 1, 2) == 0.5
    members = [
        {"pig_instance_id": str(i), "rarity": 1, "tags": ["搬运", "采掘"], "size_q": 1, "weight_q": 1, "proficiency": 5}
        for i in range(3)
    ]
    assert sum(team_bonus(members, REGIONS_BY_ID["echo-mine"]).values()) == 300_000
    with pytest.raises(DispatchError):
        team_bonus([{**m, "rarity": 5} for m in members], REGIONS_BY_ID["grassland"])
    with pytest.raises(DispatchError):
        team_bonus([members[0], members[0]], REGIONS_BY_ID["grassland"])
    assert [team_slots(h * 3600) for h in (0, 11, 12, 71, 72)] == [1, 1, 2, 2, 3]


def test_auto_dispatch_parser_uses_balanced_default_and_accepts_duration():
    default = parse_dispatch_request("自动 回声矿洞")
    assert default.action == "auto"
    assert default.args == {
        "region_id": "echo-mine",
        "hours": 8,
        "tool_id": "",
        "tool_options": {},
    }
    assert parse_dispatch_request("智能 风铃林地 12小时").args["hours"] == 12


def test_exploration_fraction_and_tenth_pity():
    fraction, misses = 0, 0
    for _ in range(9):
        fraction, misses, hit, forced = exploration_step(fraction, 3, misses, 0.99)
        assert not hit and not forced
    assert exploration_step(0, 3, misses, 0.99) == (0, 0, True, True)
    assert exploration_step(0, 1, 0, 0.01) == (4, 0, False, False)
    assert exploration_step(8, 1, 0, 0.01) == (2, 0, True, False)
    assert exploration_step(0, 3, 0, 0.1) == (0, 1, False, False)


@pytest.mark.parametrize(
    "text,section",
    [
        ("出发 1 青草近郊 6", "dispatch"),
        ("编队 1 a、a、a、a", "dispatch"),
        ("出发 1 青草近郊 4 整理箱 旅行补给 0 机关零件", "dispatch"),
        ("转换 旅行补给 训练矿石 1", "bag"),
        ("转换 训练矿石 训练矿石 1", "bag"),
        ("制作 区域地图 0", "bag"),
        ("召回 0", "dispatch"),
        ("是", "dispatch"),
        ("999999999999999", "journal"),
    ],
)
def test_parser_rejects_ambiguous_and_unsafe_input(text, section):
    with pytest.raises(DispatchError):
        parse_dispatch_request(text, section=section)


async def test_auto_dispatch_selects_best_idle_team_and_needs_only_one_confirmation(world: World):
    favorite = await world.db.fetch_one(
        "SELECT pig_instance_id FROM pig_instances WHERE owner_player_id=? ORDER BY official_value LIMIT 1",
        (world.identity.player_id,),
    )
    async with world.db.transaction() as session:
        await session.execute("UPDATE pig_instances SET is_favorite=1 WHERE pig_instance_id=?", (favorite[0],))
    preview = await world.send("自动 回声矿洞")
    assert "自动配队" in preview.view.title and "只需确认这一次" in preview.view.text()
    assert "矿洞邮戳" in preview.view.text() and "猪币费用：40" in preview.view.text()
    assert "预计返程奖励：180 猪币" in preview.view.text()
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM dispatch_teams"))[0] == 0
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM dispatch_trips"))[0] == 0

    result = await world.send("确认", message_id="auto-dispatch-confirm")
    assert result.receipt is not None and "出发啦" in result.view.title
    trip = await world.db.fetch_one("SELECT * FROM dispatch_trips")
    snapshot = json.loads(trip["snapshot_json"])
    assert snapshot["automatic"] is True
    assert snapshot["region_id"] == "echo-mine" and snapshot["hours"] == 8
    assert len(snapshot["members"]) == 3
    assert favorite[0] not in {member["pig_instance_id"] for member in snapshot["members"]}
    team_ids = json.loads((await world.db.fetch_one("SELECT member_ids_json FROM dispatch_teams"))[0])
    assert team_ids == [member["pig_instance_id"] for member in snapshot["members"]]


async def test_complete_trip_is_atomic_persistent_and_no_gameplay_effects_consumed(world: World):
    await world.team()
    before = dict(
        await world.db.fetch_one("SELECT * FROM player_statistics WHERE player_id=?", (world.identity.player_id,))
    )
    trip = await world.start("回声矿洞", 8)
    assert len(await world.db.fetch_all("SELECT * FROM asset_occupancies")) == 3
    await world.advance(8)
    async with world.db.transaction(immediate=False) as session:
        balances = await MaterialRepository().balances(session, world.identity.player_id)
        assert await MaterialRepository().reconcile(session) == []
    assert balances == {}
    assert await world.db.fetch_all("SELECT * FROM asset_occupancies") == []
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 10_000 - 40 + 180
    assert (await world.db.fetch_one("SELECT SUM(amount) FROM currency_ledger"))[0] == 10_140
    assert (
        dict(await world.db.fetch_one("SELECT * FROM player_statistics WHERE player_id=?", (world.identity.player_id,)))
        == before
    )
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM pig_instances WHERE state='active'"))[0] == 9
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM command_receipts WHERE catch_quota_cost<>0"))[0] == 0
    result = await world.send(trip["trip_id"], "journal")
    assert "平安归来" in result.view.title and len(result.view.pigs) == 3
    assert "群友ID" not in result.view.text()
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM activity_facts WHERE source_id=?", (trip["trip_id"],)))[
        0
    ] == 4


async def test_preview_confirmation_expiry_and_changed_favorite(world: World):
    await world.send("编队 1 1星测试猪")
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM dispatch_teams"))[0] == 0
    world.clock.value += timedelta(minutes=2)
    assert "已过期" in (await world.send("确认")).view.title
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM dispatch_teams"))[0] == 0
    await world.team(names="1星测试猪")
    await world.send("出发 1 青草近郊 4")
    team = await world.db.fetch_one("SELECT * FROM dispatch_teams")
    pig_id = json.loads(team["member_ids_json"])[0]
    async with world.db.transaction() as session:
        await session.execute("UPDATE pig_instances SET is_favorite=1 WHERE pig_instance_id=?", (pig_id,))
    with pytest.raises(DispatchError, match="变化"):
        await world.send("确认")
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM dispatch_trips"))[0] == 0
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 10000
    await world.send("取消")
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM dispatch_pending"))[0] == 0


async def test_same_message_and_concurrent_confirm_charge_once(world: World):
    await world.team()
    await world.send("出发 1 回声矿洞 4")
    result1, result2 = await asyncio.gather(
        world.send("确认", message_id="confirm-once"), world.send("确认", message_id="confirm-once")
    )
    assert result1.receipt.receipt_id == result2.receipt.receipt_id
    assert result1.view == result2.view
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM dispatch_trips"))[0] == 1
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 9980
    await world.advance(4)
    first = await world.send("返程", message_id="return-once")
    ledger = await world.db.fetch_all("SELECT * FROM currency_ledger")
    await world.send("返程", message_id="return-once")
    assert len(await world.db.fetch_all("SELECT * FROM currency_ledger")) == len(ledger)
    assert len(first.view.panels) == 1
    assert not (await world.send("返程")).view.panels


async def test_restart_replay_keeps_random_and_return_coins(world: World):
    await world.team()
    trip = await world.start(hours=24)
    await world.advance(8)
    saved = await world.db.fetch_one("SELECT progress_json,random_seed FROM dispatch_trips")
    await world.db.close()
    await world.db.open()
    world.service = DispatchService(world.db, clock=world.clock, seed_factory=lambda: "must-not-reroll")
    await world.send()
    assert tuple(await world.db.fetch_one("SELECT progress_json,random_seed FROM dispatch_trips")) == tuple(saved)
    await world.advance(16)
    row = await world.db.fetch_one("SELECT * FROM dispatch_trips WHERE trip_id=?", (trip["trip_id"],))
    assert row["status"] == "completed" and row["processed_blocks"] == 6
    assert (await world.db.fetch_one("SELECT effective_seconds FROM dispatch_profiles"))[0] == 24 * 3600
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 10_564
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")


async def test_recall_keeps_full_blocks_does_not_refund_and_unlocks(world: World):
    await world.team()
    trip = await world.start("回声矿洞", 24)
    await world.advance(5)
    await world.send("召回 1")
    result = await world.send("确认")
    assert "已召回" in result.view.title
    row = await world.db.fetch_one("SELECT * FROM dispatch_trips WHERE trip_id=?", (trip["trip_id"],))
    assert row["processed_blocks"] == 1 and row["status"] == "recalled"
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 10_000 - 120 + 90
    assert await world.db.fetch_all("SELECT * FROM asset_occupancies") == []
    assert (await world.db.fetch_one("SELECT effective_seconds FROM dispatch_profiles"))[0] == 4 * 3600
    assert all(
        row["hours"] == 4 and row["normal_hours"] == 0
        for row in await world.db.fetch_all("SELECT * FROM dispatch_contributions")
    )


async def test_recall_before_first_block_loses_progress_but_no_pig(world: World):
    await world.team()
    await world.start()
    await world.advance(3.9)
    await world.send("召回 1")
    await world.send("确认")
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")
    assert not await world.db.fetch_all("SELECT * FROM asset_occupancies")
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM pig_instances WHERE state='active'"))[0] == 9


async def test_team_slot_union_shared_pity_and_no_early_unlock(world: World):
    await world.team()
    await world.start(hours=12)
    with pytest.raises(DispatchError, match="解锁"):
        await world.team(2)
    await world.advance(12)
    await world.start(hours=12)
    await world.team(2)
    await world.start(hours=12, slot=2)
    await world.advance(12)
    profile = await world.db.fetch_one("SELECT * FROM dispatch_profiles")
    assert profile["effective_seconds"] == 24 * 3600  # 不是36h
    assert len(await world.db.fetch_all("SELECT * FROM dispatch_trips")) == 3
    assert (await world.db.fetch_one("SELECT misses FROM dispatch_route_progress"))[0] == 9
    await world.start(hours=4)
    await world.advance(4)
    events = json.loads(
        (await world.db.fetch_one("SELECT progress_json FROM dispatch_trips ORDER BY sequence DESC LIMIT 1"))[0]
    )["events"]
    assert events[0]["forced"] is True


async def test_favorite_and_busy_selection_and_six_star_composition(world: World):
    rows = await world.db.fetch_all("SELECT * FROM pig_instances ORDER BY official_value")
    async with world.db.transaction() as session:
        await session.execute(
            "UPDATE pig_instances SET is_favorite=1 WHERE pig_instance_id=?", (rows[0]["pig_instance_id"],)
        )
    await world.team(names="1星测试猪")
    ids = json.loads((await world.db.fetch_one("SELECT member_ids_json FROM dispatch_teams"))[0])
    assert ids == [rows[1]["pig_instance_id"]]
    await world.team(names=f"1星测试猪#{rows[0]['short_code']}")
    await world.start()
    assert (
        await world.db.fetch_one(
            "SELECT is_favorite FROM pig_instances WHERE pig_instance_id=?", (rows[0]["pig_instance_id"],)
        )
    )[0] == 1
    await world.advance(4)
    await seed_pigs(world.db, world.identity, template_id="six", count=1, now=world.clock.now())
    await seed_pigs(world.db, world.identity, template_id="high", count=1, now=world.clock.now())
    with pytest.raises(DispatchError, match="低|1至3"):
        await world.team(names="6星测试猪")
    with pytest.raises(DispatchError):
        await world.team(names="6星测试猪、5星测试猪、1星测试猪")
    await world.team(names="6星测试猪、1星测试猪")
    await world.start()


async def test_retired_material_commands_are_informational_and_no_spend(world: World):
    for command in ("配方", "制作 区域地图 2", "制作 奇遇罗盘", "转换 机关零件 灵巧纤维 2"):
        first = await world.send(command, "bag", message_id=command)
        assert "/猪猪商城 派遣" in first.view.text()
        assert "已停用" in first.view.text()
        assert first.view == (await world.send(command, "bag", message_id=command)).view
    await world.team()
    for spec in ("区域地图 训练矿石", "整理箱 机关零件 5 灵巧纤维"):
        with pytest.raises(DispatchError, match="已停用"):
            await world.send("出发 1 回声矿洞 4小时 " + spec)
    assert not await world.db.fetch_all("SELECT * FROM dispatch_pending")
    assert not await world.db.fetch_all("SELECT * FROM dispatch_tools")
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 10_000


@pytest.mark.parametrize(("tool", "refund"), [("region-map", 460), ("sorting-box", 370)])
async def test_old_trip_converts_retired_tool_without_material_credit(world: World, tool, refund):
    await world.team()
    trip = await world.start()
    snapshot = dict(json.loads(trip["snapshot_json"]), definition_version=1, tool_id=tool)
    async with world.db.transaction() as session:
        await session.execute("UPDATE dispatch_trips SET snapshot_json=?", (json.dumps(snapshot),))
    await world.advance(4)
    await world.advance(4)
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 10_094 + refund
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM currency_ledger WHERE reason_code='material-retirement'"))[
        0
    ] == 1


@pytest.mark.parametrize(
    ("reward", "coins"),
    [
        ({"kind": "materials", "material_id": "training-ore", "quantity": 2}, 20),
        ({"kind": "notes", "material_id": "travel-notes", "quantity": 1}, 100),
        ({"kind": "recipe", "tool_id": "sorting-box", "name": "整理箱", "quantity": 1}, 370),
    ],
)
async def test_old_pending_choice_converts_once_and_journal_matches_actual_reward(world: World, reward, coins):
    await world.team()
    trip = await world.start()
    await world.advance(4)
    choice_id = f"{trip['trip_id']}-1"
    options = [dict(reward, story="岔路口"), {"kind": "story", "story": "另一条小路"}]
    event = {"choice_id": choice_id, "block": 1, "at_ms": trip["ends_ms"], "forced": False, "options": options}
    async with world.db.transaction() as session:
        row = await session.fetch_one("SELECT progress_json FROM dispatch_trips")
        state = dict(json.loads(row[0]), balances={}, events=[event])
        snapshot = dict(json.loads(trip["snapshot_json"]), definition_version=1)
        await session.execute(
            "UPDATE dispatch_trips SET snapshot_json=?,progress_json=?", (json.dumps(snapshot), json.dumps(state))
        )
        await session.execute(
            "INSERT INTO dispatch_choices(choice_id,player_id,scope_id,trip_id,options_json) VALUES(?,?,?,?,?)",
            (choice_id, trip["player_id"], trip["scope_id"], trip["trip_id"], json.dumps(options)),
        )
    assert f"猪币 ×{coins}" in (await world.send("", "encounters")).view.text()
    await world.send(f"{choice_id} 1", "encounters")
    await world.send(f"{choice_id} 2", "encounters")
    detail = (await world.send(trip["trip_id"], "journal")).view.text()
    assert f"猪币 ×{coins}" in detail and "候选1（已选）" in detail
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 10_094 + coins
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")
    assert not await world.db.fetch_all("SELECT * FROM dispatch_tools")


async def test_second_souvenir_earns_coins_once(world: World):
    await world.team()
    trip = await world.start()
    option = {"kind": "souvenir", "souvenir_id": "dispatch-souvenir-grassland-1", "name": "青草纪念品"}
    async with world.db.transaction() as session:
        repo = DispatchRepository()
        for index in (1, 1, 2, 2):
            await repo.award_event(session, trip, option, suffix=f"event:{index}", at_ms=trip["starts_ms"])
        with pytest.raises(DispatchError, match="不一致"):
            await repo.award_event(
                session, trip, {"kind": "coins", "coins": 90}, suffix="event:2", at_ms=trip["starts_ms"]
            )
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM dispatch_souvenirs"))[0] == 1
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 10_020
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")


@pytest.mark.parametrize("recalled", [True, False])
async def test_old_luggage_coupon_card_requires_natural_return(world: World, recalled):
    await world.team()
    trip = await world.start(hours=8)
    coupon = {"ticket_id": "dispatch-luggage", "name": "口袋行李券", "remaining": 0}
    snapshot = dict(json.loads(trip["snapshot_json"]), definition_version=1, coupon_uses=[coupon])
    async with world.db.transaction() as session:
        await session.execute("UPDATE dispatch_trips SET snapshot_json=?", (json.dumps(snapshot),))
    await world.advance(4 if recalled else 8)
    if recalled:
        await world.send("召回 1")
        result = await world.send("确认")
    else:
        result = await world.send("返程")
    assert ("旅行纪念卡" in result.view.text()) is not recalled
    assert ("旅行纪念卡" in (await world.send(trip["trip_id"], "journal")).view.text()) is not recalled
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")


async def test_compass_choice_is_persistent_not_blocking_and_auto_follows_preference(world: World):
    await world.hold_tool("encounter-compass")
    await world.team()
    async with world.db.transaction() as session:
        await session.execute(
            "INSERT INTO dispatch_route_progress VALUES(?,?,0,9)", (world.identity.player_id, "grassland")
        )
    trip = await world.start(tool="奇遇罗盘 2")
    await world.advance(4)
    choice = await world.db.fetch_one("SELECT * FROM dispatch_choices")
    assert choice is not None and choice["selected"] is None
    assert await world.db.fetch_all("SELECT * FROM asset_occupancies") == []
    options = json.loads(choice["options_json"])
    assert options[0]["kind"] != options[1]["kind"]
    await world.db.close()
    await world.db.open()
    assert "候选2" in (await world.send("", "encounters")).view.text()
    await world.start()
    assert (await world.db.fetch_one("SELECT selected FROM dispatch_choices"))[0] == 2
    before = len(await world.db.fetch_all("SELECT * FROM currency_ledger"))
    await world.send(f"{choice['choice_id']} 1", "encounters")
    assert len(await world.db.fetch_all("SELECT * FROM currency_ledger")) == before
    assert "已选" in (await world.send(trip["trip_id"], "journal")).view.text()


async def test_cross_group_and_other_player_cannot_confirm_view_or_claim(world: World):
    await world.team()
    trip = await world.start()
    for scope, user in (
        (ScopeKey("qq", "101"), "200"),
        (ScopeKey("qq-official", "100"), "200"),
        (ScopeKey("qq", "100"), "201"),
    ):
        other = replace(world.identity, scope=scope, user_id=user, message_id=uuid4().hex)
        with pytest.raises(DispatchError):
            await world.service.execute(other, DispatchRequest("confirm"))
        with pytest.raises(DispatchError):
            await world.service.execute(other, DispatchRequest("detail", {"trip_id": trip["trip_id"]}))
        assert "0 / 0" in (await world.service.execute(other, DispatchRequest("overview"))).view.text()


async def test_busy_pigs_excluded_before_automatic_and_batch_selection(world: World):
    await world.team()
    trip = await world.start()
    busy = {row["pig_instance_id"] for row in await world.db.fetch_all("SELECT * FROM asset_occupancies")}
    async with world.db.transaction() as session:
        game, economy = GameplayRepository(), EconomyRepository()
        rows = await game.find_active_pigs(
            session, player_id=world.identity.player_id, selector=AssetSelector("1星测试猪"), available_only=True
        )
        assert not busy.intersection(row["pig_instance_id"] for row in rows)
        rows = await game.list_cookable_pigs(
            session, player_id=world.identity.player_id, scope_id=world.identity.scope.value, rarity=None
        )
        assert len(rows) == 6
        chosen = await economy.cheapest_active_asset_id(
            session, player_id=world.identity.player_id, scope_id=world.identity.scope.value, asset_kind="pig"
        )
        assert chosen not in busy
        count, _ = await economy.batch_sell_low_rarity(
            session,
            player_id=world.identity.player_id,
            scope_id=world.identity.scope.value,
            asset_kind="pig",
            max_rarity=3,
            now=iso_ms(timestamp_ms(NOW)),
        )
        assert count == 6
    for pig_id in busy:
        async with world.db.transaction() as session:
            with pytest.raises(sqlite3.IntegrityError, match="活动"):
                await session.execute("UPDATE pig_instances SET state='sold' WHERE pig_instance_id=?", (pig_id,))
    assert trip["status"] == "traveling"


async def test_existing_sale_and_gift_reject_busy_but_auto_release_on_due(world: World):
    await world.team(names="1星测试猪")
    trip = await world.start()
    member = json.loads(trip["snapshot_json"])["members"][0]
    selector = f"{member['name']}#{member['short_code']}"
    economy = EconomyService(world.db, CookingSection(cook_cooldown_seconds=0), EconomySection(), clock=world.clock)
    with pytest.raises(AssetStateConflictError, match="派遣"):
        await economy.sell_pig(replace(world.identity, message_id="busy-sale"), selector)
    social = SocialService(world.db, TradingSection(), RankingSection(), clock=world.clock)
    other = replace(world.identity, user_id="201", display_name="收件人", message_id="other")
    with pytest.raises(AssetStateConflictError, match="派遣"):
        await social.gift(
            replace(world.identity, message_id="busy-gift"), other, asset_kind=AssetKind.PIG, selector_text=selector
        )
    world.clock.value += timedelta(hours=4)
    await economy.sell_pig(replace(world.identity, message_id="after-return-sale"), selector)
    assert (await world.db.fetch_one("SELECT status FROM dispatch_trips"))[0] == "completed"
    assert (
        await world.db.fetch_one(
            "SELECT state FROM pig_instances WHERE pig_instance_id=?", (member["pig_instance_id"],)
        )
    )[0] == "sold"


async def test_material_ledger_is_immutable_and_fraction_carries_across_credits(world: World):
    repo = MaterialRepository()
    async with world.db.transaction() as session:
        for i in range(6):
            await repo.change(
                session,
                player_id=world.identity.player_id,
                scope_id=world.identity.scope.value,
                material_id="training-ore",
                delta_units=2_400_000,
                source_kind="test-fraction",
                source_id="fixed",
                entry_key=f"part-{i}",
                now=iso_ms(timestamp_ms(NOW)),
            )
        assert await repo.reconcile(session) == []
    assert tuple(await world.db.fetch_one("SELECT quantity,remainder_units FROM material_balances")) == (1, 4_400_000)
    for sql in ("UPDATE material_ledger SET delta_units=999", "DELETE FROM material_ledger"):
        with pytest.raises(sqlite3.IntegrityError):
            async with world.db.transaction() as session:
                await session.execute(sql)


def test_safe_nickname_and_camera_prefers_unowned_without_probability_change():
    assert safe_display_name("A" * 32) == "未命名群友"
    assert safe_display_name("123456789") == "未命名群友"
    assert safe_display_name("撅撅") == "撅撅"
    region = REGIONS_BY_ID["grassland"]
    known = {f"dispatch-souvenir-grassland-{i}" for i in range(1, 4)}
    seed = next(
        str(i)
        for i in range(100)
        if encounter_options(region, str(i), 1, set(), camera=False, known=set())[0]["kind"] == "souvenir"
    )
    selected = encounter_options(region, seed, 1, set(), camera=True, known=known)[0]
    assert selected["souvenir_id"] == "dispatch-souvenir-grassland-4"


async def test_schema_36_migrates_to_dispatch_without_changing_existing_tables(tmp_path: Path, world: World):
    path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys=OFF")
    connection.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,name TEXT UNIQUE,applied_at TEXT)")
    for migration in MIGRATIONS:
        if migration.version > 36:
            break
        for statement in migration.statements:
            connection.execute(statement)
        connection.execute("INSERT INTO schema_migrations VALUES(?,?,?)", (migration.version, migration.name, "test"))
    connection.execute("PRAGMA user_version=36")
    original_rows = {}
    original_columns = {}
    for table in (
        "scopes",
        "players",
        "asset_manifest_imports",
        "pig_templates",
        "scope_pig_templates",
        "pig_instances",
        "currency_ledger",
    ):
        original_columns[table] = ",".join(f'"{r[1]}"' for r in connection.execute(f'PRAGMA table_info("{table}")'))
        rows = await world.db.fetch_all(f"SELECT {original_columns[table]} FROM {table} ORDER BY rowid")
        original_rows[table] = [tuple(row) for row in rows]
        if rows:
            placeholders = ",".join("?" for _ in rows[0])
            connection.executemany(f"INSERT INTO {table} VALUES({placeholders})", original_rows[table])
    assert len(original_rows["pig_instances"]) == 9
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    old_schema = dict(connection.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"))
    connection.commit()
    connection.close()
    db = PigCatcherDatabase(path)
    await db.open()
    from pig_catcher.version import SCHEMA_VERSION

    assert await db.schema_version() == SCHEMA_VERSION
    current = {
        row["name"]: row["sql"] for row in await db.fetch_all("SELECT name,sql FROM sqlite_master WHERE type='table'")
    }
    for name, value in old_schema.items():
        actual = current[name].replace(", display_tags_json TEXT NOT NULL DEFAULT '[]'", "")
        if name == "pig_instances":
            actual = actual.replace(", commemorative_code TEXT NOT NULL DEFAULT ''", "")
            assert not await db.fetch_all("SELECT 1 FROM pig_instances WHERE commemorative_code<>''")
        if name in {"pig_instances", "food_instances"}:
            # Schema42 only replaces historical code uniqueness with live-code
            # uniqueness; every column, CHECK and foreign key must still match.
            expected = value.replace(
                "short_code TEXT NOT NULL COLLATE NOCASE UNIQUE", "short_code TEXT NOT NULL COLLATE NOCASE"
            )
            assert "".join(actual.split()) == "".join(expected.split()), name
            index_name = f"idx_{name.split('_')[0]}_active_short_code"
            index = await db.fetch_one("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (index_name,))
            assert index is not None
            assert "CREATE UNIQUE INDEX" in index[0]
            assert "short_code COLLATE NOCASE" in index[0]
            assert "state IN ('active', 'locked-for-trade')" in index[0]
        elif name == "upgrades":
            assert "level BETWEEN 0 AND 10" in actual
        else:
            assert actual == value, name
    for table, rows in original_rows.items():
        assert [
            tuple(row) for row in await db.fetch_all(f"SELECT {original_columns[table]} FROM {table} ORDER BY rowid")
        ] == rows
    assert await db.fetch_all("PRAGMA foreign_key_check") == []
    assert await db.integrity_check() == ("ok",)
    await db.close()


async def test_late_claim_order_cannot_change_multi_team_pity_or_rewards(world: World, tmp_path: Path):
    await world.team()
    await world.start(hours=12)
    await world.advance(12)
    first = await world.start(hours=24)
    await world.team(2)
    second = await world.start(hours=24, slot=2)
    copy_path = tmp_path / "claim-order-copy.sqlite3"
    await world.db.backup_to(copy_path)
    second_db = PigCatcherDatabase(copy_path)
    await second_db.open()
    try:
        world.clock.value += timedelta(hours=30)
        other = DispatchService(second_db, clock=world.clock, seed_factory=lambda: "unused")
        await world.send(second["trip_id"], "journal")
        await other.execute(world.identity, DispatchRequest("detail", {"trip_id": first["trip_id"]}))
        for table in (
            "currency_ledger",
            "dispatch_route_progress",
            "dispatch_profiles",
            "activity_facts",
        ):
            a = [tuple(row) for row in await world.db.fetch_all(f"SELECT * FROM {table} ORDER BY rowid")]
            b = [tuple(row) for row in await second_db.fetch_all(f"SELECT * FROM {table} ORDER BY rowid")]
            assert a == b, table
        row = await world.db.fetch_one("SELECT progress_json FROM dispatch_trips WHERE trip_id=?", (first["trip_id"],))
        assert json.loads(row["progress_json"])["recorded_ms"] > first["ends_ms"]
    finally:
        await second_db.close()


async def test_staggered_teams_count_union_not_sum(world: World):
    await world.team()
    await world.start(hours=12)
    await world.advance(12)
    await world.start(hours=24)
    await world.advance(1)
    await world.team(2)
    await world.start(hours=24, slot=2)
    await world.advance(24)
    assert (await world.db.fetch_one("SELECT effective_seconds FROM dispatch_profiles"))[0] == 37 * 3600


async def test_duplicate_compass_selection_from_independent_connections_grants_once(world: World):
    await world.hold_tool("encounter-compass")
    await world.team()
    async with world.db.transaction() as session:
        await session.execute(
            "INSERT INTO dispatch_route_progress VALUES(?,?,0,9)", (world.identity.player_id, "grassland")
        )
    await world.start(tool="奇遇罗盘")
    await world.advance(4)
    choice = await world.db.fetch_one("SELECT choice_id FROM dispatch_choices")
    other_db = PigCatcherDatabase(world.db.path)
    await other_db.open()
    try:
        other = DispatchService(other_db, clock=world.clock)
        request = DispatchRequest("choose", {"choice_id": choice[0], "selected": 1})
        identity = replace(world.identity, message_id="one-choice")
        first, second = await asyncio.gather(world.service.execute(identity, request), other.execute(identity, request))
        assert first.receipt.receipt_id == second.receipt.receipt_id
        assert (await world.db.fetch_one("SELECT COUNT(*) FROM activity_facts WHERE subevent_id LIKE 'choice:%'"))[
            0
        ] == 1
    finally:
        await other_db.close()


async def test_departure_failure_after_debit_rolls_back_every_resource(world: World):
    await world.hold_tool("souvenir-camera")
    await world.team()
    await world.send("出发 1 回声矿洞 24小时 纪念相机")

    def broken_seed():
        raise RuntimeError("simulate crash after payment before trip insert")

    world.service.seed_factory = broken_seed
    with pytest.raises(RuntimeError, match="simulate crash"):
        await world.send("确认", message_id="crash-depart")
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 10000
    assert (await world.db.fetch_one("SELECT quantity FROM dispatch_tools"))[0] == 1
    assert not await world.db.fetch_all("SELECT * FROM dispatch_trips")
    assert not await world.db.fetch_all("SELECT * FROM asset_occupancies")
    world.service.seed_factory = lambda: SAFE_SEED
    await world.send("确认", message_id="crash-depart")
    assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 9880
    assert (await world.db.fetch_one("SELECT quantity FROM dispatch_tools"))[0] == 0


async def test_db_busy_retry_preserves_confirmation_and_cannot_half_depart(world: World):
    await world.team()
    await world.send("出发 1 回声矿洞 4小时")
    other_db = PigCatcherDatabase(world.db.path, busy_timeout_ms=20)
    await other_db.open()
    other = DispatchService(other_db, clock=world.clock)
    blocker = sqlite3.connect(world.db.path, isolation_level=None)
    try:
        blocker.execute("BEGIN IMMEDIATE")
        identity = replace(world.identity, message_id="busy-confirm")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            await other.execute(identity, DispatchRequest("confirm"))
        blocker.rollback()
        assert not await world.db.fetch_all("SELECT * FROM dispatch_trips")
        await other.execute(identity, DispatchRequest("confirm"))
        assert (await world.db.fetch_one("SELECT COUNT(*) FROM dispatch_trips"))[0] == 1
        assert (await world.db.fetch_one("SELECT coin_balance FROM players"))[0] == 9980
    finally:
        blocker.close()
        await other_db.close()


async def test_completed_pig_proficiency_transfers_but_personal_contribution_does_not(world: World):
    await world.team(names="1星测试猪")
    trip = await world.start(hours=24)
    member = json.loads(trip["snapshot_json"])["members"][0]
    await world.advance(24)
    detail = (await world.send(trip["trip_id"], "journal")).view
    assert "Lv.1" in detail.pigs[0].summary and "24h" in detail.pigs[0].summary
    recipient = replace(world.identity, user_id="201", display_name="接班旅行家", message_id="recipient")
    social = SocialService(world.db, TradingSection(), RankingSection(), clock=world.clock)
    await social.gift(
        replace(world.identity, message_id="travel-veteran-gift"),
        recipient,
        asset_kind=AssetKind.PIG,
        selector_text=f"{member['name']}#{member['short_code']}",
    )
    async with world.db.transaction(immediate=False) as session:
        transferred = await DispatchRepository().member(session, recipient.player_id, member["pig_instance_id"])
    assert transferred["proficiency"] == 1 and transferred["hours"] == 24
    assert (
        await world.db.fetch_one(
            "SELECT COUNT(*) FROM dispatch_contributions WHERE player_id=?", (recipient.player_id,)
        )
    )[0] == 0


async def test_historical_and_replayed_card_hides_revoked_six_star_media(world: World):
    await seed_pigs(world.db, world.identity, template_id="six", count=1)
    await world.team(names="6星测试猪、1星测试猪")
    await world.send("出发 1 青草近郊 4小时")
    first = await world.send("确认", message_id="six-depart")
    assert first.view.pigs[0].image_relpath
    trip = await world.db.fetch_one("SELECT trip_id FROM dispatch_trips")
    async with world.db.transaction() as session:
        await session.execute("UPDATE scope_pig_templates SET consent_status='revoked' WHERE template_id='six'")
    replay = await world.send("确认", message_id="six-depart")
    assert not replay.view.pigs[0].image_relpath
    detail = await world.send(trip[0], "journal")
    assert not detail.view.pigs[0].image_relpath


async def test_new_facts_separate_base_bonus_and_grant_once(world: World):
    await world.team()
    trip = await world.start("回声矿洞", 4)
    await world.advance(4)
    ledgers = await world.db.fetch_all(
        "SELECT amount FROM currency_ledger WHERE source_object_id=? AND reason_code='dispatch-return'",
        (trip["trip_id"],),
    )
    assert [r[0] for r in ledgers] == [90]
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")
    block = json.loads(
        (
            await world.db.fetch_one(
                "SELECT payload_json FROM activity_facts WHERE source_id=? AND subevent_id='block:1'",
                (trip["trip_id"],),
            )
        )[0]
    )
    assert block["base_primary_units"] + block["bonus_primary_units"] == block["primary_units"]
    assert block["base_primary_units"] + block["base_supply_units"] == 8 * MATERIAL_SCALE
    assert block["bonus_primary_units"] + block["bonus_supply_units"] == MATERIAL_SCALE
    assert "exploration_before" in block and "forced" in block
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM achievement_unlocks"))[0] == 0


async def test_same_pig_two_teams_can_never_depart_together(world: World):
    await world.team(names="1星测试猪")
    async with world.db.transaction() as session:
        await session.execute("UPDATE dispatch_profiles SET effective_seconds=43200")
    await world.team(2, "1星测试猪")
    await world.start(slot=1)
    with pytest.raises(DispatchError, match="派遣"):
        await world.start(slot=2)
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM asset_occupancies"))[0] == 1


@pytest.mark.parametrize(
    "scope",
    [
        ScopeKey("qq", "1092931381"),
        ScopeKey("qq", "237716658"),
        ScopeKey("qq-official", "5E5854406D0297D6FEAE696A13E3A339"),
        ScopeKey("qq-official", "9EA2810F378FBD7DC3219C56CEAB3520"),
    ],
)
async def test_all_four_target_group_scopes_use_same_dispatch_rules(world: World, scope):
    identity = replace(world.identity, scope=scope, message_id="new-group")
    await seed_pigs(world.db, identity, count=3)
    group = World(world.db, world.clock, world.service, identity)
    await group.team()
    await group.start()
    await group.advance(4)
    row = await world.db.fetch_one(
        "SELECT amount FROM currency_ledger WHERE player_id=? AND reason_code='dispatch-return'", (identity.player_id,)
    )
    assert row[0] == 94
    assert not await world.db.fetch_all(
        "SELECT * FROM currency_ledger WHERE player_id=? AND reason_code='dispatch-return'", (world.identity.player_id,)
    )


async def test_recall_confirmation_at_exact_return_time_keeps_normal_completion(world: World):
    await world.team()
    await world.start()
    await world.advance(4 - 1 / 60)
    await world.send("召回 1")
    await world.advance(1 / 60)
    result = await world.send("确认")
    assert "平安归来" in result.view.title
    assert (await world.db.fetch_one("SELECT status FROM dispatch_trips"))[0] == "completed"
    assert all(row[0] == 4 for row in await world.db.fetch_all("SELECT normal_hours FROM dispatch_contributions"))
    assert not await world.db.fetch_all("SELECT * FROM activity_facts WHERE subevent_id='recalled'")


async def test_pending_is_last_operation_only_and_old_receipt_cannot_replace_it(world: World):
    await world.send("编队 1 1星测试猪", message_id="first-preview")
    await world.send("编队 1 1星测试猪、1星测试猪")
    await world.send("编队 1 1星测试猪", message_id="first-preview")
    await world.send("确认")
    assert len(json.loads((await world.db.fetch_one("SELECT member_ids_json FROM dispatch_teams"))[0])) == 2


@pytest.mark.parametrize("operation", ["DELETE FROM activity_facts", "UPDATE activity_facts SET occurred_ms=0"])
async def test_dispatch_facts_cannot_be_changed_or_deleted(world: World, operation):
    await world.team()
    await world.start()
    with pytest.raises(sqlite3.IntegrityError, match="活动事实"):
        async with world.db.transaction() as session:
            await session.execute(operation)
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM activity_facts"))[0] == 1


async def test_occupancy_guards_owner_scope_and_physical_deletion(world: World):
    await world.team(names="1星测试猪")
    await world.start()
    other = replace(world.identity, scope=ScopeKey("qq", "different"), message_id="other-owner")
    await seed_pigs(world.db, other, count=1)
    for statement, args in (
        ("UPDATE asset_occupancies SET player_id=?", (other.player_id,)),
        ("UPDATE asset_occupancies SET scope_id=?", (other.scope.value,)),
        (
            "UPDATE pig_instances SET scope_id=? "
            "WHERE pig_instance_id IN (SELECT pig_instance_id FROM asset_occupancies)",
            (other.scope.value,),
        ),
        ("DELETE FROM pig_instances WHERE pig_instance_id IN (SELECT pig_instance_id FROM asset_occupancies)", ()),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            async with world.db.transaction() as session:
                await session.execute(statement, args)
    assert (await world.db.fetch_one("SELECT COUNT(*) FROM asset_occupancies"))[0] == 1


async def test_material_reconcile_finds_missing_balance_rows(world: World):
    await world.material("training-ore", 3)
    async with world.db.transaction() as session:
        await session.execute("DELETE FROM material_balances")  # 故障注入，不伪装修复为零余额。
        issues = await MaterialRepository().reconcile(session)
    assert len(issues) == 1 and issues[0]["total"] == 3 * MATERIAL_SCALE


async def test_current_schema_rejects_missing_dispatch_guard(world: World, tmp_path: Path):
    path = tmp_path / "missing-guard.sqlite3"
    await world.db.backup_to(path)
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TRIGGER occupied_pig_no_dispose")
    database = PigCatcherDatabase(path)
    with pytest.raises(MigrationError, match="活动占用"):
        await database.open()
    await database.close()


async def test_unread_returns_use_partial_index_not_full_history(world: World):
    plan = await world.db.fetch_all(
        "EXPLAIN QUERY PLAN SELECT * FROM dispatch_trips "
        "WHERE player_id=? AND status!='traveling' AND viewed=0 ORDER BY sequence LIMIT 3",
        (world.identity.player_id,),
    )
    assert any("idx_dispatch_unread_returns" in row["detail"] for row in plan)


def test_regions_have_distinct_authored_encounter_stories():
    for region in REGIONS_BY_ID.values():
        stories = {}
        for i in range(500):
            option = encounter_options(region, f"variety-{i}", 1, set(), camera=False, known=set())[0]
            stories[option["kind"]] = option["story"]
        assert len(stories) == len(set(stories.values())) == 5


async def test_encounter_reward_ledger_posts_at_return_but_keeps_travel_event_time(world: World):
    region = REGIONS_BY_ID["echo-mine"]
    seed = next(
        f"material-hit-{i}"
        for i in range(10_000)
        if random_at(f"material-hit-{i}", 1, "encounter") < 0.1
        and encounter_options(region, f"material-hit-{i}", 1, {"后勤"}, camera=False, known=set())[0]["kind"] == "coins"
    )
    world.service.seed_factory = lambda: seed
    await world.team()
    trip = await world.start("回声矿洞", 12)
    await world.advance(4)
    assert not await world.db.fetch_all("SELECT * FROM material_ledger")
    await world.advance(8)
    entries = await world.db.fetch_all(
        "SELECT created_at FROM currency_ledger WHERE source_object_id=? AND reason_code='dispatch-encounter'",
        (trip["trip_id"],),
    )
    assert entries and all(row[0] == iso_ms(trip["ends_ms"]) for row in entries)
    fact = await world.db.fetch_one(
        "SELECT occurred_ms,payload_json FROM activity_facts WHERE source_id=? AND subevent_id='event:1'",
        (trip["trip_id"],),
    )
    assert fact["occurred_ms"] == trip["starts_ms"] + 4 * 3600_000
    assert json.loads(fact["payload_json"])["credited_ms"] == trip["ends_ms"]
