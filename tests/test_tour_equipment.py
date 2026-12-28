"""舞台器材从命令到扣款、回执和个人成就的隔离验收。"""

import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from pig_catcher.commands.tour import TourRequest, parse_tour_request
from pig_catcher.domain.activity_progress import tour
from pig_catcher.domain.tour_catalog import TourError
from pig_catcher.infrastructure.repositories import EconomyRepository

from .test_tour import world as world


@pytest.mark.parametrize(("section", "entry"), [("band", "我的猪猪乐队"), ("tour", "猪猪巡演")])
def test_equipment_subcommands_allow_spaces_but_reject_extra_arguments(section, entry):
    def parse(value):
        return parse_tour_request(value, section=section, entry=entry)

    assert parse("器材") == TourRequest("equipment", {})
    for gap in ("", " ", "   ", "　", " \t　 "):
        assert parse(f"器材{gap}升级") == parse(f"升级{gap}器材") == TourRequest("upgrade", {})
        assert parse(f"器材{gap}一键{gap}满级") == TourRequest("upgrade", {"to_max": True})
    for bad in ("器材 升级 2", "器材一键满级 确认", "升级器材 取消"):
        with pytest.raises(TourError):
            parse(bad)
    assert parse("确认").action == "confirm"


@pytest.mark.parametrize("entry", ["升级器材", "器材升级", "器材一键满级"])
def test_equipment_standalone_entry_is_strict(entry):
    assert parse_tour_request("", section="band", entry=entry) == parse_tour_request(entry, section="tour")
    for extra in ("确认", "取消", "帮助", "2"):
        with pytest.raises(TourError):
            parse_tour_request(extra, section="band", entry=entry)
    assert parse_tour_request(entry, section="band", entry="组建乐队").args["value"] == entry


async def read_state(world):
    return tuple(
        await world.db.fetch_one(
            """SELECT equipment,coin_balance,
               (SELECT COUNT(*) FROM currency_ledger WHERE reason_code='tour-equipment'),
               (SELECT COUNT(*) FROM activity_facts WHERE subevent_id='equipment-upgraded')
               FROM tour_profiles JOIN players USING(player_id)"""
        )
    )


@pytest.mark.parametrize(("start", "price"), [(0, 2900), (2, 2600), (4, 1400)])
async def test_max_equipment_only_charges_remaining_levels_in_one_receipt(world, start, price):
    await world.fund()
    for _ in range(start):
        await world.send("器材 升级", "band")
        await world.send("确认", "band")
    before = await read_state(world)
    page = (await world.send("器材")).view.text()
    assert f"剩余共 {price} 猪币" in page
    request = parse_tour_request("", section="band", entry="器材一键满级")
    preview_identity = replace(world.identity, message_id="preview-max")
    preview = (await world.service.execute(preview_identity, request)).view.text()
    assert f"Lv.{start} → Lv.5" in preview and f"{price} 猪币" in preview
    assert "2分钟内发送 /猪猪巡演 确认" in preview
    assert await read_state(world) == before
    done = await world.send("确认", message_id="confirm-max")
    assert f"Lv.{start} → Lv.5" in done.view.banner and f"{price} 猪币" in done.view.banner
    assert (await world.send("确认", message_id="confirm-max")).view == done.view
    await world.service.execute(preview_identity, request)
    assert not await world.db.fetch_one("SELECT 1 FROM tour_pending")
    assert await read_state(world) == (5, 7100, start + 1, start + 1)
    debit = await world.db.fetch_one(
        "SELECT amount FROM currency_ledger WHERE reason_code='tour-equipment' AND balance_after=7100"
    )
    assert debit[0] == -price
    row = await world.db.fetch_one(
        """SELECT * FROM activity_facts WHERE subevent_id='equipment-upgraded'
           AND json_extract(payload_json,'$.level')=5"""
    )
    fact = json.loads(row["payload_json"])
    assert fact["costs"] == {"coins": price} and fact["paid"] is True
    state = {}
    tour(state, row["subevent_id"], row["source_id"], row["occurred_ms"], fact)
    assert state["own_stage_equipment"] == {"5": row["occurred_ms"]}
    assert "已满级" in (await world.send("器材", "band")).view.text()
    for command in ("器材升级", "器材一键满级"):
        with pytest.raises(TourError, match="满级"):
            await world.send(command)
    assert await read_state(world) == (5, 7100, start + 1, start + 1)


async def test_legacy_single_level_pending_still_works(world):
    await world.fund()
    await world.send("器材 升级", "band")
    async with world.db.transaction() as session:
        await session.execute(
            "UPDATE tour_pending SET payload_json=json_remove(payload_json,'$.from_level','$.to_level')"
        )
    await world.send("确认", "band")
    assert await read_state(world) == (1, 9900, 1, 1)


async def test_max_equipment_cancel_and_expire(world):
    await world.fund()
    await world.send("器材　 一键 满级", "tour")
    await world.send("取消")
    with pytest.raises(TourError, match="没有待确认"):
        await world.send("确认")
    await world.send("器材一键满级", "band")
    world.clock.value += timedelta(minutes=2)
    assert "过期" in (await world.send("确认")).view.title
    assert await read_state(world) == (0, 10000, 0, 0)


async def test_max_equipment_cannot_partially_charge_after_balance_change(world):
    with pytest.raises(TourError, match="不足"):
        await world.send("器材一键满级")
    assert not await world.db.fetch_one("SELECT 1 FROM tour_pending")
    await world.fund()
    await world.send("器材一键满级")
    async with world.db.transaction() as session:
        await EconomyRepository().apply_currency_change(
            session,
            player_id=world.identity.player_id,
            scope_id=world.identity.scope.value,
            amount=-7101,
            reason_code="test",
            reason_text="offline",
            source_object_type="test",
            source_object_id="spend",
            ledger_entry_id=uuid4().hex,
            idempotency_key=uuid4().hex,
            now=world.clock.now().isoformat(),
        )
    with pytest.raises(TourError, match="不足"):
        await world.send("确认")
    assert await read_state(world) == (0, 2899, 0, 0)


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("UPDATE tour_profiles SET equipment=1", "等级已变化"),
        ("UPDATE tour_pending SET payload_json=json_set(payload_json,'$.to_level',4)", "等级已变化"),
        ("UPDATE tour_pending SET payload_json=json_remove(payload_json,'$.from_level')", "等级已变化"),
        ("UPDATE tour_pending SET payload_json=json_set(payload_json,'$.costs.coins',1)", "费用已变化"),
    ],
)
async def test_stale_equipment_quote_is_rejected_without_charge(world, sql, message):
    await world.fund()
    await world.send("器材一键满级")
    async with world.db.transaction() as session:
        await session.execute(sql)
    before = await read_state(world)
    with pytest.raises(TourError, match=message):
        await world.send("确认")
    assert await read_state(world) == before
