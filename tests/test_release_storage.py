"""抓猪正式版存储回归。只在 pytest 临时目录使用真实迁移、事务和回执。"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import aiosqlite
import pytest

from pig_catcher.domain.dispatch_views import DispatchView
from pig_catcher.domain.errors import DomainValidationError, ReceiptConflictError
from pig_catcher.domain.models import CommandIdentity, ScopeKey
from pig_catcher.domain.red_packets import PacketRequest
from pig_catcher.infrastructure.database import PigCatcherDatabase
from pig_catcher.infrastructure.repositories import (
    EconomyRepository,
    FrameworkRepository,
    GameplayRepository,
    OperationsRepository,
)
from pig_catcher.services.receipts import ReceiptService
from pig_catcher.services.red_packets import RedPacketService
from pig_catcher.services.scheduled_rewards import ScheduledRewardService
from pig_catcher.services.social_rewards_runner import SocialRewardsRunner
from pig_catcher.services.weekly_transition import NOTICE_COMMAND, WeeklyTransitionService
from tools.verify_release_storage_snapshot import verify

NOW = "2026-12-14T01:01:00.000Z"
A = CommandIdentity(ScopeKey("qq", "A"), "stream-A", "one", "甲", "msg1")
B = replace(A, user_id="two", display_name="乙")
OTHER = replace(A, scope=ScopeKey("qq", "B"), stream_id="stream-B")


async def change(session, player, scope, amount, *, allow_negative=False):
    return await EconomyRepository().apply_currency_change(
        session,
        player_id=player.player_id,
        scope_id=scope.value,
        amount=amount,
        reason_code="test",
        reason_text="合成数据",
        source_object_type="test",
        source_object_id="fixture",
        ledger_entry_id=uuid4().hex,
        idempotency_key=uuid4().hex,
        now=NOW,
        allow_negative=allow_negative,
    )


@pytest.fixture
async def db(tmp_path):
    database = PigCatcherDatabase(tmp_path / "test.sqlite3")
    await database.open()
    try:
        async with database.transaction() as session:
            for player in (A, B, OTHER):
                await FrameworkRepository().touch_identity(session, identity=player, now=NOW)
                assert await change(session, player, player.scope, 500) == 500
        yield database
        async with database.transaction(immediate=False) as session:
            assert await OperationsRepository().balance_mismatch_count(session) == 0
            assert await session.fetch_all("PRAGMA foreign_key_check") == []
    finally:
        await database.close()


async def reserve(db, player, *, key="unique", scope=A.scope, **extra):
    return await ReceiptService(db).reserve(
        idempotency_key=key,
        scope_id=scope.value,
        player_id=player.player_id if player else None,
        command_name="test",
        request_payload={"x": 1},
        result_type="test",
        text_summary="只应发送一次",
        **extra,
    )


async def test_cross_player_receipt_conflict(db):
    original = await reserve(db, A)
    for other in [B, None]:
        with pytest.raises(ReceiptConflictError):
            await reserve(db, other)
    assert (await reserve(db, A)).receipt == original.receipt


async def test_cross_scope_receipt_rejected_before_insert(db):
    with pytest.raises(ReceiptConflictError):
        await reserve(db, OTHER)
    assert await ReceiptService(db).get_by_key("unique") is None


async def test_cross_scope_ledger_isolation(db):
    async with db.transaction() as session:
        for amount, privileged in [(10, False), (-10, False), (-1000, True)]:
            assert await change(session, A, OTHER.scope, amount, allow_negative=privileged) is None
        assert await change(session, A, A.scope, -501) is None
        assert await change(session, A, A.scope, -501, allow_negative=True) == -1
    assert (await db.fetch_one("SELECT count(*) FROM currency_ledger"))[0] == 4


async def test_two_writers_one_receipt_one_delivery_after_restore(db, tmp_path):
    second = PigCatcherDatabase(db.path)
    await second.open()
    try:
        results = await asyncio.gather(*(reserve(handle, A) for handle in [db, second] * 4))
        assert sum(item.created for item in results) == 1
        ids = {item.receipt.receipt_id for item in results}
        assert len(ids) == 1
        receipt_id = ids.pop()
        claimed = await asyncio.gather(*(ReceiptService(handle).claim_send(receipt_id) for handle in [db, second] * 4))
        assert sum(claimed) == 1
        assert await ReceiptService(db).mark_sent(receipt_id)
        assert not await ReceiptService(second).mark_failed(receipt_id, "ignored")
    finally:
        await second.close()
    restored = PigCatcherDatabase(await db.backup_to(tmp_path / "restored.sqlite3"))
    await restored.open()
    try:
        assert not (await reserve(restored, A)).created
        assert not await ReceiptService(restored).claim_send(receipt_id)
        assert await restored.integrity_check() == ("ok",)
    finally:
        await restored.close()


async def test_connection_cleanup_on_setup_cancel(db, monkeypatch):
    execute = aiosqlite.Connection.execute
    connected = []

    async def fail_setup(self, sql, *args, **kwargs):
        if sql == "PRAGMA foreign_keys = ON":
            connected.append(self)
            raise asyncio.CancelledError
        return await execute(self, sql, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(aiosqlite.Connection, "execute", fail_setup)
        with pytest.raises(asyncio.CancelledError):
            await db.fetch_one("SELECT 1")
    assert len(connected) == 1
    try:
        with pytest.raises(ValueError):
            await connected[0].execute("SELECT 1")
    finally:
        await connected[0].close()
    assert (await db.fetch_one("SELECT 1"))[0] == 1


async def test_cancellation_rollback_and_replay(db):
    entered = asyncio.Event()

    async def write():
        async with db.transaction() as session:
            await change(session, A, A.scope, -123)
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(write())
    await entered.wait()
    try:
        assert (await db.fetch_one("SELECT coin_balance FROM players WHERE player_id=?", (A.player_id,)))[0] == 500
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    async with db.transaction() as session:
        assert await change(session, A, A.scope, -10) == 490
    with pytest.raises(sqlite3.OperationalError):
        async with db.transaction(immediate=False) as session:
            await session.execute("UPDATE players SET coin_balance=0")


async def test_red_packet_failure_concurrency_restart_expiry(db):
    instant = datetime.fromisoformat(NOW)
    clock = SimpleNamespace(now=lambda: instant)
    packets = RedPacketService(db, clock=clock, random_source=SimpleNamespace(random=lambda: 0.0))
    # 在托管扣款和红包插入后模拟收据落盘失败，必须整体回滚。
    async with db.transaction() as session:
        await session.execute(
            "CREATE TRIGGER fail_reserve BEFORE INSERT ON command_receipts BEGIN SELECT RAISE(ABORT,'fixture'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="fixture"):
        await packets.send(A, PacketRequest(200, 2))
    async with db.transaction() as session:
        assert (await session.fetch_one("SELECT COUNT(*) FROM red_packets"))[0] == 0
        assert (await session.fetch_one("SELECT SUM(coin_balance) FROM players"))[0] == 1500
        await session.execute("DROP TRIGGER fail_reserve")
    sends = await asyncio.gather(*(packets.send(A, PacketRequest(200, 2)) for _ in range(4)))
    assert len({sent.receipt.receipt_id for sent in sends}) == 1
    code = sends[0].view.scene_key
    with pytest.raises(DomainValidationError):
        await packets.claim(OTHER, code)
    claims = await asyncio.gather(*(packets.claim(B, code) for _ in range(4)))
    assert len({claim.receipt.receipt_id for claim in claims}) == 1
    await db.close()
    await db.open()
    instant += timedelta(hours=24)
    assert await packets.expire() == 1
    assert await packets.expire() == 0
    assert (await packets.claim(B, code)).receipt == claims[0].receipt
    balances = dict(await db.fetch_all("SELECT player_id,coin_balance FROM players"))
    assert balances == {A.player_id: 499, B.player_id: 501, OTHER.player_id: 500}
    assert (await db.fetch_one("SELECT refunded_coins FROM red_packets"))[0] == 199


async def test_quota_inclusive_reset_exclusive_end_and_same_user_other_group(db):
    start = "2026-12-14T01:00:00.000Z"
    end = "2026-12-14T04:00:00.000Z"
    late = "2026-12-14T01:03:00.000Z"
    async with db.transaction() as session:
        for index, (name, cost, when, who) in enumerate(
            [
                ("catch", 1, start, A),
                ("catch", 1, NOW, A),
                ("catch", 0, NOW, A),
                ("battle.loot", 0, NOW, A),
                ("catch", 1, end, A),
                ("cook", 1, late, A),
                ("catch", 1, late, OTHER),
            ]
        ):
            await session.execute(
                """INSERT INTO command_receipts (receipt_id,idempotency_key,scope_id,player_id,command_name,
                request_fingerprint,result_type,text_summary,created_at,updated_at,catch_quota_cost)
                VALUES (?,?,?,?,?,'f','pig','t',?,?,?)""",
                (str(index), str(index), who.scope.value, who.player_id, "pig-catcher." + name, when, when, cost),
            )

        async def usage():
            return await GameplayRepository().catch_usage(
                session, player_id=A.player_id, window_start=start, window_end=end
            )

        assert await usage() == (2, 4, NOW)
        await session.executemany(
            "INSERT INTO audit_events (audit_event_id,scope_id,action,object_id,created_at) VALUES(?,?,?,?,?)",
            [
                ("a", A.scope.value, "player-catch-quota-window-reset", A.player_id, NOW),
                ("b", A.scope.value, "player-catch-quota-window-reset", B.player_id, late),
                ("c", OTHER.scope.value, "catch-quota-window-reset", "", late),
                ("d", None, "daily-catch-quota-reset", "", end),
            ],
        )
        assert await usage() == (1, 3, NOW)
        await session.execute(
            "INSERT INTO audit_events (audit_event_id,scope_id,action,created_at) "
            "VALUES('e',?,'catch-quota-window-boost',?)",
            (A.scope.value, late),
        )
        assert await usage() == (0, 0, None)


async def test_scheduled_and_weekly_only_return_enabled_scope_notices(db):
    service = ScheduledRewardService(db)
    weekly = WeeklyTransitionService(SimpleNamespace(database=db, clock=service.clock))
    async with db.transaction() as session:
        await session.execute(
            "INSERT INTO scheduled_reward_campaigns"
            "(campaign_id,title,scheduled_at,payload_json,payload_hash,created_at)"
            " VALUES('campaign','test',?,'{}','abc',?)",
            (NOW, NOW),
        )
        await session.execute("UPDATE scopes SET enabled=0 WHERE scope_id=?", (OTHER.scope.value,))
    for who in (A, OTHER):
        for command in ("pig-catcher.scheduled-reward", NOTICE_COMMAND):
            notice = await ReceiptService(db).reserve(
                idempotency_key=f"{command}:{who.scope.value}",
                scope_id=who.scope.value,
                player_id=None,
                command_name=command,
                request_payload={},
                result_type="notice",
                result_object_id="campaign",
                result_payload={"view": DispatchView(who.display_name, "公告").payload()},
                text_summary="测试",
            )
            if command == "pig-catcher.scheduled-reward":
                async with db.transaction() as session:
                    await session.execute(
                        "INSERT INTO scheduled_reward_scopes (campaign_id,scope_id,receipt_id,completed_at) "
                        "VALUES ('campaign',?,?,?)",
                        (who.scope.value, notice.receipt.receipt_id, NOW),
                    )
    for source in [weekly, service]:
        pending = await source.pending_notices()
        assert [row[0] for row in pending] == [A.stream_id]
        assert await ReceiptService(db).claim_send(pending[0][1].receipt.receipt_id)
        assert not await source.pending_notices()


async def test_broken_notice_does_not_consume_or_block_other_views(db, caplog):
    service = ReceiptService(db)
    weekly = WeeklyTransitionService(SimpleNamespace(database=db, clock=service.clock))
    for player, payload in [(A, {}), (OTHER, {"view": DispatchView("消息", "周榜").payload()})]:
        await service.reserve(
            idempotency_key=player.stream_id,
            scope_id=player.scope.value,
            player_id=None,
            command_name=NOTICE_COMMAND,
            request_payload={},
            result_type="notice",
            result_payload=payload,
            text_summary="公告",
        )
    pending = await weekly.pending_notices()
    assert [row[0] for row in pending] == [OTHER.stream_id]
    broken = await service.get_by_key(A.stream_id)
    assert broken.send_status.value == "pending"
    assert broken.receipt_id in caplog.text


@pytest.mark.parametrize("fail", ["expiry", "schedule", "grant", "first"])
async def test_jobs_do_not_block_other_groups(fail):
    actions = []

    async def step(name):
        actions.append(name)
        if name == fail:
            raise RuntimeError(name)
        return 0

    async def notices():
        return [("first", None), ("second", None)]

    runner = SocialRewardsRunner(
        SimpleNamespace(expire=lambda: step("expiry")),
        SimpleNamespace(
            ensure_mid_autumn_scheduled=lambda: step("schedule"),
            process_due=lambda: step("grant"),
            pending_notices=notices,
        ),
        logger=logging.getLogger("storage-test"),
        deliver=lambda stream, result: step(stream),
    )
    with pytest.raises(RuntimeError, match=fail):
        await runner.tick()
    assert actions == ["expiry", "schedule", "grant", "first", "second"]


async def test_runner_cancellation_is_not_an_operational_error():
    async def cancel():
        raise asyncio.CancelledError

    runner = SocialRewardsRunner(
        SimpleNamespace(expire=cancel),
        None,
        logger=logging.getLogger("storage-test"),
        deliver=None,
    )
    with pytest.raises(asyncio.CancelledError):
        await runner.tick()


async def test_snapshot_inspector_reports_drift_without_writing(db, tmp_path):
    await reserve(db, A)
    copy = await db.backup_to(tmp_path / "checked.sqlite3")
    original = copy.read_bytes()
    assert verify(copy)["ok"]
    assert copy.read_bytes() == original
    # 在一次性备份中注入余额、收据归属和索引缺损，不改模拟源库。
    with closing(sqlite3.connect(copy)) as conn:
        conn.execute("UPDATE command_receipts SET scope_id=?", (OTHER.scope.value,))
        conn.execute("UPDATE players SET coin_balance=coin_balance+1 WHERE player_id=?", (B.player_id,))
        conn.execute("DROP INDEX idx_command_receipts_player_command_created_quota")
        conn.commit()
    broken = copy.read_bytes()
    result = verify(copy)
    assert not result["ok"]
    assert {name: value for name, value in result["errors"].items() if value} == {
        "ledger_balance": 1,
        "command_receipts_player_id_scope": 1,
        "missing_quota_index": 1,
    }
    assert copy.read_bytes() == broken
