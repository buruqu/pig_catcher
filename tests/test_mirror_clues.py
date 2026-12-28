"""奇镜天气、派遣线索和消费流水的跨群、跨日和重放边界。"""

import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from pig_catcher.domain.errors import DomainValidationError, MigrationError
from pig_catcher.domain.mirrors import BEIJING, MIRRORS, current_mirror, is_clock_minute, weather_label
from pig_catcher.services.mirror_clues import clue_status, record_draw

from .test_dispatch import world as world


@pytest.mark.parametrize("hour", [9, 21])
def test_clock_has_one_minute_priority_and_restores_weather(hour):
    start = datetime(2026, 12, 27, hour, 47, tzinfo=BEIJING).astimezone(UTC)
    before = start - timedelta(microseconds=1)
    after = start + timedelta(minutes=1)
    for scope in ("qq:100", "qq:200", "qq:300", "qq:400"):
        assert current_mirror(scope, before) == current_mirror(scope, after) != "clock"
        for now in (start, after - timedelta(microseconds=1)):
            assert is_clock_minute(now)
            assert current_mirror(scope, now) == "clock"
            assert f"{hour}:48" in weather_label(scope, now)
            assert "报时猪" in weather_label(scope, now)


def test_weather_slots_cover_groups_weekdays_and_nights():
    monday = datetime(2026, 12, 21, tzinfo=BEIJING)
    for scope in ("qq:100", "qq:200", "qq:300"):
        for hour in (0, 9, 12, 19):
            seen = set()
            for day in range(7):
                now = monday + timedelta(days=day, hours=hour)
                key = current_mirror(scope, now)
                assert key == current_mirror(scope, now.astimezone(UTC))
                assert key == current_mirror(scope, now + timedelta(minutes=12))
                assert key != current_mirror(scope, now - timedelta(seconds=1))
                assert "可遇" in weather_label(scope, now)
                seen.add(key)
            assert seen == {"", "mist", "storm"}
    assert len({current_mirror(f"qq:{n}", monday) for n in range(20)}) == 3
    with pytest.raises(ValueError, match="时区"):
        current_mirror("qq:100", monday.replace(tzinfo=None))


def _ids(world):
    return {"player_id": world.identity.player_id, "scope_id": world.identity.scope.value}


async def _status(world):
    async with world.db.transaction(immediate=False) as session:
        return await clue_status(session, **_ids(world), now=world.clock.now())


@pytest.mark.parametrize(
    ("key", "hours", "amount"), [("clock", 4, 1), ("storm", 8, 2), ("mist", 12, 3), ("storm", 24, 6)]
)
async def test_return_inventory_preview_and_replayed_receipt(world, key, hours, amount):
    await world.team()
    spec = MIRRORS[key]
    assert spec.clue in (await world.send("路线")).view.text()
    trip = await world.start(spec.route, hours)
    assert json.loads(trip["snapshot_json"])["mirror_key"] == key
    await world.advance(hours - 1)
    assert not await world.db.fetch_all("SELECT * FROM mirror_clue_grants")
    await world.db.close()
    await world.db.open()
    world.clock.value += timedelta(hours=1)
    results = await asyncio.gather(*(world.send("返程", message_id="same") for _ in range(2)))
    assert results[0].view == results[1].view
    assert f"{spec.clue}：+{amount}" in results[0].view.text()
    assert f"{spec.clue}：{amount}/10" in (await world.send(section="bag")).view.text()
    assert f"{spec.clue}：+{amount}" in (await world.send(trip["trip_id"], "journal")).view.text()
    assert (await _status(world))["counts"][key] == amount
    row, = await world.db.fetch_all("SELECT trip_id,quantity,settled_ms FROM mirror_clue_grants")
    assert tuple(row) == (trip["trip_id"], amount, trip["ends_ms"])
    async with world.db.transaction() as session:
        for foreign in ({"scope_id": "qq:other"}, {"player_id": "other"}):
            info = await clue_status(session, **(_ids(world) | foreign), now=world.clock.now())
            assert not any(info["counts"].values())
        with pytest.raises(sqlite3.IntegrityError):
            await session.execute("INSERT OR REPLACE INTO mirror_clue_grants SELECT * FROM mirror_clue_grants")
        with pytest.raises(sqlite3.IntegrityError):
            await session.execute("UPDATE mirror_clue_grants SET quantity=0")


async def test_no_upgrade_windfall_recall_or_unrelated_route(world):
    await world.team()
    await world.start(hours=8)
    async with world.db.transaction() as session:
        await session.execute("UPDATE dispatch_trips SET snapshot_json=json_remove(snapshot_json,'$.mirror_key')")
    await world.advance(8)
    await world.start("回声矿洞", hours=8)
    await world.advance(5)
    await world.send("召回 1")
    await world.send("确认")
    await world.start("旧舞台仓库", hours=4)
    await world.advance(4)
    assert not await world.db.fetch_all("SELECT * FROM mirror_clue_grants")
    assert not any((await _status(world))["counts"].values())
    assert len(await world.db.fetch_all("SELECT * FROM dispatch_trips WHERE status!='traveling'")) == 3


async def _use(world, receipt, key="mist", *, bps=15, roll=9999, session=None):
    if session is None:
        async with world.db.transaction() as tx:
            return await _use(world, receipt, key, bps=bps, roll=roll, session=tx)
    await record_draw(
        session, **_ids(world), receipt_key=receipt, now=world.clock.now(), key=key,
        rate_bps=bps, roll=roll, used_clue=bps != 3,
    )


async def test_cap_full_inventory_shared_daily_limit_duplicate_and_rollback(world):
    await world.team()
    for quantity in (6, 4, 0):
        await world.start(hours=24)
        await world.advance(24)
        text = (await world.send("返程")).view.text()
        assert f"露珠瓶：+{quantity}" in text
        assert ("库存上限" in text) == (quantity < 6)
    await world.start("回声矿洞", hours=8)
    await world.advance(8)
    assert (await _status(world))["counts"] == {"mist": 10, "storm": 2, "clock": 0}
    with pytest.raises(RuntimeError, match="撤回"):
        async with world.db.transaction() as tx:
            await _use(world, "rollback", session=tx)
            raise RuntimeError("撤回")
    assert not await world.db.fetch_all("SELECT * FROM mirror_draws")
    await asyncio.gather(_use(world, "same"), _use(world, "same"))
    with pytest.raises(DomainValidationError, match="其他奇镜记录"):
        await _use(world, "same", "storm")
    await _use(world, "storm", "storm", bps=8)
    for i in range(3):
        await _use(world, f"next-{i}")
    assert (await _status(world)) == {"counts": {"clock": 0, "mist": 6, "storm": 1}, "used": 5, "remaining": 0}
    with pytest.raises(DomainValidationError, match="今天已用完"):
        await _use(world, "overflow", "storm")
    await _use(world, "natural", "storm", bps=3, roll=3)
    assert "今日还可用 0 件" in (await world.send(section="bag")).view.text()
    assert len(await world.db.fetch_all("SELECT * FROM mirror_draws")) == 6
    local = world.clock.now().astimezone(BEIJING)
    world.clock.value = local.replace(hour=23, minute=59, second=59, microsecond=999999)
    assert (await _status(world))["remaining"] == 0
    world.clock.value += timedelta(microseconds=1)
    assert (await _status(world))["remaining"] == 5
    await _use(world, "last-stone", "storm")
    with pytest.raises(DomainValidationError, match="没有可用的雷光石"):
        await _use(world, "empty", "storm")
    assert (await _status(world))["remaining"] == 4
    async with world.db.transaction() as tx:
        with pytest.raises(sqlite3.IntegrityError):
            await tx.execute("DELETE FROM mirror_draws")
        with pytest.raises(sqlite3.IntegrityError):
            await tx.execute("INSERT OR REPLACE INTO mirror_draws SELECT * FROM mirror_draws")


async def test_clock_cannot_be_called_out_of_window_and_only_consumes_real_draw(world):
    await world.team()
    await world.start("废旧工坊", 4)
    await world.advance(4)
    with pytest.raises(DomainValidationError, match="报时猪只在"):
        await _use(world, "outside", "clock")
    world.clock.value = world.clock.now().astimezone(BEIJING).replace(hour=21, minute=47, second=59, microsecond=999999)
    with pytest.raises(DomainValidationError, match="报时猪只在"):
        await _use(world, "target", "clock", bps=8)
    with pytest.raises(DomainValidationError, match="不一致"):
        await _use(world, "false-winner", "clock", roll=0)
    await _use(world, "end", "clock")
    assert (await _status(world))["counts"]["clock"] == 0
    assert (await world.db.fetch_one("SELECT drawn_at FROM mirror_draws"))[0].endswith("T13:47:59.999Z")


async def test_open_rejects_missing_clue_guard(world):
    async with world.db.transaction() as session:
        await session.execute("DROP TRIGGER mirror_draw_guard")
    await world.db.close()
    with pytest.raises(MigrationError, match="mirror_draw_guard"):
        await world.db.open()
