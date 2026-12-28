"""特殊猪按群和款式永久发号，不改变短编号生命周期。"""

import asyncio
import json
import sqlite3
from dataclasses import replace

import pytest

from pig_catcher.domain.enums import AssetKind
from pig_catcher.domain.errors import DomainValidationError, MigrationError
from pig_catcher.domain.models import AssetSelector
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.infrastructure import PigCatcherDatabase
from pig_catcher.infrastructure.migrations import MIGRATIONS
from pig_catcher.infrastructure.repositories.asset_codes import AssetCodeRepository
from pig_catcher.infrastructure.repositories.gameplay import GameplayRepository
from pig_catcher.services.administration import AdministrationService

from .test_asset_code_lifecycle import (
    NOW,
    OTHER_OWNER,
    OTHER_SCOPE,
    OWNER,
    PEER,
    SCOPE,
    _asset_values,
    _create_v41,
    _insert_sql,
)
from .test_sp_catch import encounter as encounter

REPO = GameplayRepository()


def _legacy_db(path):
    conn = _create_v41(path)
    for migration in MIGRATIONS:
        if 42 <= migration.version <= 88:
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute("INSERT INTO schema_migrations VALUES(?,?,?)", (migration.version, migration.name, NOW))
    conn.execute("PRAGMA user_version=88")
    conn.executemany(
        """INSERT INTO pig_templates(
           template_id,catalog_hash,display_name,rarity,scope_type,description,image_relpath,image_sha256,
           image_fit,length_min,length_max,weight_min,weight_max,fat_profile,source_label,license,
           consent_status,created_at,updated_at)
           SELECT ?,catalog_hash,?,rarity,scope_type,description,image_relpath,image_sha256,
                  image_fit,length_min,length_max,weight_min,weight_max,fat_profile,source_label,license,
                  consent_status,created_at,updated_at FROM pig_templates WHERE template_id='code-pig'""",
        [(band.template_id, band.theme) for band in SP_BANDS.values()],
    )
    conn.commit()
    return conn


def _pig(key, band="mygo", **changes):
    spec = SP_BANDS[band]
    values = _asset_values("pig", key, key)
    values.update(template_id=spec.template_id, display_name_snapshot=spec.pig_name, rarity=6)
    values.update(changes)
    return values


async def _issue(session, key, series="sp:mygo", scope=SCOPE):
    return await REPO.issue_edition(session, pig_instance_id=key, scope_id=scope, series=series)


async def _change(session, key, number, scope=SCOPE):
    return await REPO.change_edition(session, pig_instance_id=key, scope_id=scope, number=number)


async def test_admin_and_natural_share_series_and_replay_returns_original_grant(encounter):
    db, game, identity = encounter
    admin = AdministrationService(db, refresh_hours=(0,), timezone_name="Asia/Shanghai", clock=game.clock)
    actor = replace(identity, message_id="grant-mygo")

    async def grant():
        result = await admin.grant_sp(actor, target_user_id=identity.user_id, bands=("mygo",))
        return json.loads(result.receipt.result_json)["grants"][0]

    first = await grant()
    second = (await game.catch(identity)).sp_draw
    assert (first["edition_number"], second["edition_number"]) == (1, 2)
    async with db.transaction() as session:
        assert await _change(session, first["pig_instance_id"], 947, identity.scope.value) == 1
    assert await grant() == first
    assert (await game.catch(identity)).sp_draw == second
    detail = await game.pig_detail(identity, f"{SP_BANDS['mygo'].pig_name}#{first['short_code']}")
    assert detail.edition_number == 947
    assert len(await db.fetch_all("SELECT * FROM pig_edition_claims")) == 3


async def test_failed_backfill_rolls_back_and_reopens_at_v88(tmp_path):
    path = tmp_path / "interrupted.sqlite3"
    conn = _legacy_db(path)
    pig = _pig("ORIG")
    conn.execute(_insert_sql("pig", pig), pig)
    # 最后一个触发器同名，模拟补号完成但登记版本之前失败。
    conn.execute("CREATE TRIGGER pig_editions_no_delete BEFORE DELETE ON pig_instances BEGIN SELECT 1; END")
    conn.commit()
    conn.close()
    db = PigCatcherDatabase(path)
    with pytest.raises(MigrationError, match="pig_editions_no_delete"):
        await db.open()
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone() == (88,)
    assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone() == (88,)
    assert not conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'pig_edition%'").fetchall()
    conn.execute("DROP TRIGGER pig_editions_no_delete")
    conn.commit()
    conn.close()
    await db.open()
    assert tuple(await db.fetch_one("SELECT pig_instance_id,edition_number FROM pig_edition_claims")) == ("ORIG", 1)
    await db.close()


async def test_v88_backfill_all_bands_and_states_in_original_order(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    conn = _legacy_db(path)
    pigs = [
        _pig("ZZZZ", owner_player_id=PEER),
        _pig("AAAA", state="admin-removed"),
        _pig("SOLD", acquired_at="2026-08-27T00:00:00.000Z", state="sold"),
        _pig("DIFF", scope_id=OTHER_SCOPE, owner_player_id=OTHER_OWNER),
        _pig("NAME", display_name_snapshot="迷星企鹅猪"),
        _pig("STAR", rarity=5),
        _pig("TMPL", template_id="code-pig"),
        *(_pig("band" + key, key) for key in SP_BANDS if key != "mygo"),
    ]
    for pig in pigs:
        conn.execute(_insert_sql("pig", pig), pig)
    before = conn.execute("SELECT * FROM pig_instances ORDER BY rowid").fetchall()
    conn.commit()
    conn.close()
    db = PigCatcherDatabase(path)
    expected = {
        "SOLD": (SCOPE, "sp:mygo", 1),
        "ZZZZ": (SCOPE, "sp:mygo", 2),
        "AAAA": (SCOPE, "sp:mygo", 3),
        "DIFF": (OTHER_SCOPE, "sp:mygo", 1),
        **{"band" + key: (SCOPE, "sp:" + key, 1) for key in SP_BANDS if key != "mygo"},
    }
    for _ in range(2):
        await db.open()
        assert await db.schema_version() >= 89
        assert [tuple(r) for r in await db.fetch_all("SELECT * FROM pig_instances ORDER BY rowid")] == before
        rows = await db.fetch_all("SELECT pig_instance_id,scope_id,series,edition_number FROM pig_editions")
        assert {row[0]: tuple(row[1:]) for row in rows} == expected
        assert not await db.fetch_all("PRAGMA foreign_key_check")
        assert await db.integrity_check() == ("ok",)
        await db.close()
    await db.open()
    async with db.transaction() as session:
        await REPO.insert_pig_instance(session, values=_pig("NEXT", short_code="SOLD"))
        assert await _issue(session, "NEXT") == 4
        for key in ("NAME", "STAR", "TMPL"):
            with pytest.raises(sqlite3.IntegrityError):
                await _issue(session, key)
    await db.close()


@pytest.fixture
async def editions(tmp_path):
    path = tmp_path / "editions.sqlite3"
    _legacy_db(path).close()
    db = PigCatcherDatabase(path)
    await db.open()
    try:
        yield db
    finally:
        await db.close()


async def test_issue_replay_transfer_rename_inventory_and_mirror(editions):
    async with editions.transaction() as session:
        await REPO.insert_pig_instance(session, values=_pig("ORIG"))
        await REPO.insert_pig_instance(session, values=_pig("NORM", display_name_snapshot="普通猪", rarity=1))
        await REPO.insert_pig_instance(session, values=_pig("TIME", display_name_snapshot="报时猪"))
        assert await _issue(session, "ORIG") == 1
        assert await _issue(session, "TIME", "mirror:clock") == 1
        assert await REPO.transfer_pig_owner(session, pig_instance_id="ORIG", owner_player_id=PEER, now=NOW)
        await AssetCodeRepository().rename_owned_asset(
            session, asset_kind=AssetKind.PIG, asset_instance_id="ORIG", owner_player_id=PEER,
            scope_id=SCOPE, new_short_code="NEW1", now=NOW,
        )
        await REPO.insert_pig_instance(session, values=_pig("MORE", short_code="ORIG"))
        assert await _issue(session, "MORE") == 2
        assert await _issue(session, "ORIG") == 1
    async with editions.transaction() as session:
        (detail,) = await REPO.find_active_pigs(
            session, player_id=PEER, selector=AssetSelector(SP_BANDS["mygo"].pig_name, "NEW1")
        )
        assert (detail["pig_instance_id"], detail["edition_series"], detail["edition_number"]) == ("ORIG", "sp:mygo", 1)
        (clock,) = await REPO.find_active_pigs(session, player_id=OWNER, selector=AssetSelector("报时猪"))
        assert (clock["edition_series"], clock["edition_number"]) == ("mirror:clock", 1)
        total, rows = await REPO.inventory_page(
            session, player_id=OWNER, rarity=None, sort="获得时间", limit=10, offset=0
        )
        assert total == 3
        assert {r["short_code"]: (r["edition_series"], r["edition_number"]) for r in rows} == {
            "ORIG": ("sp:mygo", 2), "TIME": ("mirror:clock", 1), "NORM": (None, None)
        }


async def test_wrong_scope_series_rewrite_and_replace_cannot_claim_numbers(editions):
    async with editions.transaction() as session:
        await REPO.insert_pig_instance(session, values=_pig("TEST"))
        for series, scope in [("sp:mygo", OTHER_SCOPE), ("sp:hhw", SCOPE), ("mirror:clock", SCOPE)]:
            with pytest.raises(sqlite3.IntegrityError):
                await _issue(session, "TEST", series, scope)
        with pytest.raises(sqlite3.IntegrityError):
            await session.execute("INSERT INTO pig_editions VALUES('TEST',?,'sp:mygo',2)", (SCOPE,))
        assert await _issue(session, "TEST") == 1
        with pytest.raises(ValueError):
            await _issue(session, "TEST", "sp:hhw")
        with pytest.raises(ValueError):
            await _issue(session, "TEST", scope=OTHER_SCOPE)
        for statement in (
            "DELETE FROM pig_editions",
            "UPDATE pig_editions SET series='sp:hhw'",
            "DELETE FROM pig_edition_claims",
            "UPDATE pig_edition_claims SET edition_number=2",
            "INSERT OR REPLACE INTO pig_edition_claims SELECT * FROM pig_edition_claims",
            "INSERT OR REPLACE INTO pig_editions SELECT pig_instance_id,scope_id,series,2 FROM pig_editions",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                await session.execute(statement)
        assert await _issue(session, "TEST") == 1


async def test_change_preserves_history_and_skips_reserved_numbers_without_jumping(editions):
    async with editions.transaction() as session:
        await REPO.insert_pig_instance(session, values=_pig("ONE1"))
        await REPO.insert_pig_instance(session, values=_pig("TWO2", owner_player_id=PEER))
        await REPO.insert_pig_instance(session, values=_pig("NORM", display_name_snapshot="普通猪"))
        assert await _issue(session, "ONE1") == 1
        assert await _change(session, "ONE1", 947) == 1
        assert await _issue(session, "ONE1") == 947
        assert await _issue(session, "TWO2") == 2
        with pytest.raises(DomainValidationError, match="^编号已被占用，请另外修改编号$"):
            await _change(session, "TWO2", 947)
        assert await _change(session, "ONE1", 3) == 947
        assert await _change(session, "ONE1", 4) == 3
        assert await _change(session, "ONE1", 99_999_999) == 4
        for number in (1, 3, 4, 947, 99_999_999):
            with pytest.raises(DomainValidationError, match="^编号已被占用，请另外修改编号$"):
                await _change(session, "TWO2", number)
        for number in (True, 2.5, "42", 0, -1, 2, 100_000_000):
            with pytest.raises(DomainValidationError):
                await _change(session, "TWO2", number)
        with pytest.raises(DomainValidationError):
            await _change(session, "NORM", 8)
        with pytest.raises(DomainValidationError):
            await _change(session, "TWO2", 8, OTHER_SCOPE)
        await REPO.insert_pig_instance(session, values=_pig("THR3"))
        assert await _issue(session, "THR3") == 5
        await REPO.insert_pig_instance(session, values=_pig("DIFF", scope_id=OTHER_SCOPE, owner_player_id=OTHER_OWNER))
        await REPO.insert_pig_instance(session, values=_pig("BAND", "hhw"))
        assert await _issue(session, "DIFF", scope=OTHER_SCOPE) == 1
        assert await _issue(session, "BAND", "sp:hhw") == 1
        assert await _change(session, "DIFF", 947, OTHER_SCOPE) == 1
        assert await _change(session, "BAND", 947) == 1
    with pytest.raises(RuntimeError, match="扣券失败"):
        async with editions.transaction() as session:
            assert await _change(session, "TWO2", 6) == 2
            raise RuntimeError("扣券失败")
    async with editions.transaction() as session:
        assert await _change(session, "TWO2", 6) == 2
        row = await REPO.get_pig_by_instance_id(session, pig_instance_id="TWO2")
        assert (row["edition_number"], row["short_code"]) == (6, "TWO2")


async def test_two_owners_race_for_same_number(editions):
    async with editions.transaction() as session:
        for key, owner in (("ONE1", OWNER), ("TWO2", PEER)):
            await REPO.insert_pig_instance(session, values=_pig(key, owner_player_id=owner))
            await _issue(session, key)
    second = PigCatcherDatabase(editions.path)
    await second.open()

    async def change(db, key):
        async with db.transaction() as session:
            return await _change(session, key, 947)

    try:
        results = await asyncio.gather(change(editions, "ONE1"), change(second, "TWO2"), return_exceptions=True)
        (error,) = (r for r in results if isinstance(r, DomainValidationError))
        assert str(error) == "编号已被占用，请另外修改编号"
        (winner,) = (r for r in results if isinstance(r, int))
        numbers = await editions.fetch_all("SELECT edition_number FROM pig_editions")
        assert {r[0] for r in numbers} == {947, 3 - winner}
        assert len(await editions.fetch_all("SELECT * FROM pig_edition_claims")) == 3
    finally:
        await second.close()


async def test_rollback_and_parallel_writers_on_independent_connections(editions):
    with pytest.raises(RuntimeError, match="取消发放"):
        async with editions.transaction() as session:
            await REPO.insert_pig_instance(session, values=_pig("FAIL"))
            assert await _issue(session, "FAIL") == 1
            raise RuntimeError("取消发放")
    assert not await editions.fetch_all("SELECT * FROM pig_instances")
    assert not await editions.fetch_all("SELECT * FROM pig_editions")
    second = PigCatcherDatabase(editions.path)
    await second.open()

    async def issue(db, key, create=True):
        async with db.transaction() as session:
            if create:
                await REPO.insert_pig_instance(session, values=_pig(key))
            return await _issue(session, key)

    try:
        numbers = await asyncio.gather(issue(editions, "ONE1"), issue(second, "TWO2"))
        assert sorted(numbers) == [1, 2]
        replay = await asyncio.gather(issue(editions, "ONE1", False), issue(second, "ONE1", False))
        assert replay == [numbers[0], numbers[0]]
        assert await issue(editions, "THR3") == 3
    finally:
        await second.close()


async def test_open_rejects_missing_edition_guard(editions):
    async with editions.transaction() as session:
        await session.execute("DROP TRIGGER pig_editions_no_delete")
    await editions.close()
    with pytest.raises(MigrationError, match="pig_editions_no_delete"):
        await editions.open()
