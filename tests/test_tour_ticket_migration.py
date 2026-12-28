"""用真实 85 版建表和七张档期验证升级、中断回滚与重开。"""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta

import pytest

from pig_catcher.domain.errors import MigrationError
from pig_catcher.infrastructure import database
from pig_catcher.infrastructure.repositories.tour import TourRepository
from pig_catcher.services import FrameworkService
from tests.test_dispatch import NOW
from tests.test_economy import _identity


async def test_v85_full_tickets_survive_rollback_upgrade_and_reopen(tmp_path, monkeypatch):
    db = database.PigCatcherDatabase(tmp_path / "tickets.sqlite3")
    player = _identity(message_id="old")
    owner = player.player_id
    repo = TourRepository()
    now = int(NOW.timestamp() * 1000)
    day = int(timedelta(days=1).total_seconds() * 1000)
    migrations = database.MIGRATIONS
    with monkeypatch.context() as old:
        old.setattr(database, "MIGRATIONS", tuple(m for m in migrations if m.version <= 85))
        old.setattr(database, "SCHEMA_VERSION", 85)
        await db.open()
        try:
            await FrameworkService(db).touch_identity(player)
            async with db.transaction() as session:
                await repo.create(session, owner, player.scope.value, "旧乐队", now)
                await repo.ticket_change(session, owner, 5, key="saved", reason="daily", source="past", now_ms=now)
                with pytest.raises(sqlite3.IntegrityError):
                    await session.execute("UPDATE tour_profiles SET tickets=8")
                profile = tuple(await session.fetch_one("SELECT * FROM tour_profiles"))
                ledger = [tuple(r) for r in await session.fetch_all("SELECT * FROM tour_ticket_ledger ORDER BY rowid")]
        finally:
            await db.close()

    # 在重建后模拟异常，旧表、七张上限和原始流水须一同恢复。
    with monkeypatch.context() as broken:
        step = next(m for m in migrations if m.version == 86)
        bad = replace(step, statements=(*step.statements, "SELECT * FROM intentional_missing_table"))
        broken.setattr(database, "MIGRATIONS", tuple(bad if m.version == 86 else m for m in migrations))
        with pytest.raises(MigrationError, match="intentional_missing_table"):
            await db.open()
    with closing(sqlite3.connect(db.path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 85
        assert conn.execute("SELECT * FROM tour_profiles").fetchone() == profile
        assert conn.execute("SELECT * FROM tour_ticket_ledger ORDER BY rowid").fetchall() == ledger
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE tour_profiles SET tickets=8")

    for _ in range(2):
        await db.open()
        try:
            assert tuple(await db.fetch_one("SELECT * FROM tour_profiles")) == profile
            assert [tuple(r) for r in await db.fetch_all("SELECT * FROM tour_ticket_ledger ORDER BY rowid")] == ledger
            assert not await db.fetch_all("PRAGMA foreign_key_check")
        finally:
            await db.close()

    await db.open()
    try:
        async with db.transaction() as session:
            for offset, expected in ((0, 7), (1, 9), (2, 10)):
                assert (await repo.profile(session, owner, now + offset * day))["tickets"] == expected
            assert (await session.fetch_one("SELECT sum(delta) FROM tour_ticket_ledger"))[0] == 10
            with pytest.raises(sqlite3.IntegrityError):
                await session.execute("UPDATE tour_profiles SET tickets=11")
            with pytest.raises(sqlite3.IntegrityError):
                await session.execute(
                    "INSERT INTO tour_ticket_ledger VALUES('extra',?,1,11,'daily','extra','later')", (owner,)
                )
            with pytest.raises(sqlite3.IntegrityError):
                await session.execute("UPDATE tour_ticket_ledger SET balance=1")
            with pytest.raises(sqlite3.IntegrityError):
                await session.execute("DELETE FROM tour_ticket_ledger")
    finally:
        await db.close()
