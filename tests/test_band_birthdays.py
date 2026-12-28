"""生日发放、跨日和一次投递。只使用临时目录，不连接 QQ。"""

import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest

from pig_catcher.config.access import AccessPolicy
from pig_catcher.domain.birthday_copy import greeting
from pig_catcher.domain.birthdays import BIRTHDAYS, birthdays_on
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.infrastructure.repositories.framework import FrameworkRepository
from pig_catcher.services.band_birthdays import BandBirthdayService
from pig_catcher.services.command_state import iso_timestamp

from .test_admin_commands import _identity
from .test_gameplay import MutableClock, _database_with_catalog, _pig_entry

ACCESS = AccessPolicy(group_whitelist=["10001", "10002"], group_blacklist=["10002"], denied_message="")


@pytest.fixture
async def party(tmp_path):
    db = await _database_with_catalog(
        tmp_path, [_pig_entry(b.template_id, rarity=5, display_name=b.pig_name) for b in BIRTHDAYS.values()]
    )
    clock = MutableClock(datetime(2026, 12, 26, 15, 59, 59, tzinfo=UTC))

    async def join(user, group="10001"):
        who = _identity(user_id=user, display_name="玩家", group_id=group)
        async with db.transaction() as session:
            await FrameworkRepository().touch_identity(session, identity=who, now=iso_timestamp(clock.value))
        return who

    for group in ("10001", "10002", "10003"):
        await join("first", group)
    try:
        yield db, BandBirthdayService(db, clock=clock), clock, join
    finally:
        await db.close()


def test_all_birthday_messages():
    days = {date(2027, b.month, b.day) for b in BIRTHDAYS.values()}
    assert len(days) == 59 and len(BIRTHDAYS) == 60
    for day in days:
        members = birthdays_on(day)
        text = greeting(day, members)
        assert all(b.character in text for b in members) and "我试过了，是假的" in text


async def test_midnight_newcomer_and_restarted_delivery(party):
    db, service, clock, join = party
    who = await join("second")
    assert await service.process_due(ACCESS) == 0
    assert "丸山彩" in await service.query(who, "生日")
    clock.value += timedelta(seconds=1)
    again = BandBirthdayService(db, clock=clock)
    assert sum(await asyncio.gather(service.process_due(ACCESS), again.process_due(ACCESS))) == 2
    [(stream, result)] = await again.pending_notices(ACCESS)
    assert stream == who.stream_id
    assert "修哇修哇" in result.view.banner and "无需转发" in result.view.text()
    assert result.receipt.player_id is None and result.receipt.result_object_id == "2026-12-27"
    assert "1/60" in await service.query(who, "生日图鉴")
    assert "偶像猪" in await service.query(who, "生日历 12")
    assert "偶像猪" not in await service.query(who, "生日历 3")
    clock.value += timedelta(hours=20)
    await join("third")
    assert await again.process_due(ACCESS) == 1
    assert await service.process_due(ACCESS) == 0
    assert len(await service.pending_notices(ACCESS)) == 1
    async with db.transaction() as session:
        kwargs = dict(receipt_id=result.receipt.receipt_id, now=iso_timestamp(clock.value))
        assert await service.receipts.claim_send(session, **kwargs)
        assert not await service.receipts.claim_send(session, **kwargs)
        assert await service.receipts.mark_sent(session, **kwargs)
    assert not await again.pending_notices(ACCESS)
    assert (await db.fetch_one("SELECT count(*) FROM pig_instances WHERE commemorative_code='20261227'"))[0] == 3
    assert (await db.fetch_one("SELECT count(*) FROM food_instances WHERE official_value=0"))[0] == 3
    assert (await db.fetch_one("SELECT count(*) FROM birthday_gifts WHERE band='pastel' AND scope_id='qq:10001'"))[
        0
    ] == 3
    assert (await db.fetch_one("SELECT sum(total_catches+total_cooks) FROM player_statistics"))[0] == 0


async def test_twins_and_grant_rollback(party):
    db, service, clock, join = party
    clock.value = datetime(2027, 3, 19, 16, tzinfo=UTC)
    async with db.transaction() as session:
        await session.execute(
            "UPDATE pig_templates SET enabled=0 WHERE template_id=?", (BIRTHDAYS["sayo"].template_id,)
        )
    with pytest.raises(DomainValidationError):
        await service.process_due(ACCESS)
    for table in ("birthday_gifts", "pig_instances", "food_instances", "birthday_notices"):
        assert (await db.fetch_one(f"SELECT count(*) FROM {table}"))[0] == 0
    async with db.transaction() as session:
        await session.execute(
            "UPDATE pig_templates SET enabled=1 WHERE template_id=?", (BIRTHDAYS["sayo"].template_id,)
        )
    assert await service.process_due(ACCESS) == 1
    assert (await db.fetch_one("SELECT count(*) FROM birthday_gifts"))[0] == 2
    [(stream, result)] = await service.pending_notices(ACCESS)
    assert "冰川姐妹" in result.view.banner and len(result.view.panels[0].rows) == 2
    clock.value += timedelta(days=1)
    assert not await service.pending_notices(ACCESS)
    assert (await db.fetch_one("SELECT send_status FROM command_receipts"))[0] == "failed"


async def test_missed_day_recovers_only_eligible_players(party):
    db, service, clock, join = party
    assert await service.process_due(ACCESS) == 0
    clock.value += timedelta(days=2)
    await join("after")
    assert await service.process_due(ACCESS) == 1
    assert await service.process_due(ACCESS) == 0
    assert not await service.pending_notices(ACCESS)
    assert (await db.fetch_one("SELECT player_id FROM birthday_gifts"))[0].endswith(":first")


async def test_birthday_plugin_delivery_and_calendar(party, tmp_path, monkeypatch):
    from .helpers import _PLUGIN_MODULE, build_message, create_test_plugin

    monkeypatch.setattr(_PLUGIN_MODULE.SocialRewardsRunner, "start", lambda runner: None)

    db, service, clock, join = party
    # 关闭临时库，交给正式插件加载同一个隔离目录与合成素材。
    await db.close()
    plugin, ctx = await create_test_plugin(
        tmp_path / "data",
        config_updates={
            "features": {"band_birthdays_enabled": True},
            "access": {"group_whitelist": ["10001"]},
            "storage": {"database_filename": "pig.sqlite3"},
        },
    )
    try:
        await plugin._social_rewards_runner.stop()
        clock.value += timedelta(seconds=1)
        plugin._band_birthdays.clock = clock
        await plugin._tick_band_birthdays()
        await plugin._tick_band_birthdays()
        assert len(ctx.send.images) == 1 and not ctx.send.texts
        assert ctx.send.images[0][0] == "stream-10001"
        assert "修哇修哇" in ctx.render.calls[0][0]
        assert not await plugin._band_birthdays.pending_notices(ACCESS)
        for topic, expected in (("生日", "丸山彩"), ("生日历 3", "冰川日菜"), ("生日图鉴", "1/60")):
            ok, text, _ = await plugin.handle_help(
                stream_id="stream-10001",
                matched_groups={"birthday_query": topic},
                raw_message="/" + topic,
                message=build_message(user_id="first"),
            )
            assert ok and expected in text
    finally:
        await plugin.on_unload()
