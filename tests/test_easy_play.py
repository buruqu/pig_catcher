"""轻松玩法的跨版本、老指令和展示边界。"""

import sqlite3
from datetime import timedelta

import pytest

from pig_catcher.commands.parsers import parse_catalog_query
from pig_catcher.config.model import CatchingSection
from pig_catcher.domain.effect_display import detail_page, display_effects, display_summary
from pig_catcher.domain.errors import DomainValidationError, MigrationError
from pig_catcher.infrastructure.migrations.v0079_battle_v25 import MIGRATION_0079
from pig_catcher.infrastructure.repositories.materials import MaterialRepository
from pig_catcher.rendering import pig_card_view
from pig_catcher.services import FrameworkService, GameplayService
from pig_catcher.services.gameplay import format_catch_summary
from tests.test_economy import FixedClock, SequenceRandom, _database_with_catalog, _identity
from tests.test_food_social_balance_v68 import eat_fixture
from tests.test_plugin import _command_kwargs, _install_test_pig, build_message, create_test_plugin


@pytest.mark.asyncio
async def test_group_mirror_deadline_old_queue_and_personal_details(tmp_path):
    db = await _database_with_catalog(tmp_path, pig_rarities=(1, 6), food_rarities=(6,), manifest_version=4)
    try:
        clock = FixedClock()
        clock.value += timedelta(hours=2)
        for who in ("200", "201"):
            await FrameworkService(db).touch_identity(_identity(user_id=who, message_id="seed" + who))
        for i in range(8):
            await eat_fixture(db, clock, f"MIR{i:04}", "流形水镜冻", "group-water-mirror")
        async with db.transaction() as session:
            await session.execute(
                "UPDATE water_mirror_targets SET expires_at=NULL WHERE source_food_id<>'food-MIR0007'"
            )
        clock.value += timedelta(hours=22, seconds=-1)
        game = GameplayService(
            db, CatchingSection(cooldown_seconds=0), clock=clock, random_source=SequenceRandom(*([0.01] * 100))
        )
        first = _identity(user_id="201", message_id="before")
        result = await game.catch(first)
        assert len(result.effect_summaries) == 8
        text = format_catch_summary(result)
        card = pig_card_view(result.pig, mode_label="抓猪成功", catch=result)
        assert "复制了 8 只" in text and "美食加成 ×8" not in text
        assert len(card.effect_summaries) == 2 and "美食加成 ×8" not in card.probability_sources
        assert not (await game.catch(first)).receipt_created
        details = await game.last_effect_details(first, cooking=False, page=2)
        assert "2/2" in details and "7. " in details and "8. " in details
        for other in (_identity(message_id="read"), _identity(user_id="201", group_id="456", message_id="read")):
            assert "还没有" in await game.last_effect_details(other, cooking=False, page=1)
        assert "还没有" in await game.last_effect_details(first, cooking=True, page=1)
        clock.value += timedelta(seconds=1)
        result = await game.catch(_identity(user_id="201", message_id="at-deadline"))
        assert len(result.effect_summaries) == 7
        assert (await db.fetch_one("SELECT COUNT(*) FROM water_mirror_claims"))[0] == 15
        assert not (await game.catch(_identity(user_id="201", message_id="after"))).effect_summaries
    finally:
        await db.close()


def test_old_receipt_compaction_preserves_probability_and_original_rows():
    effects = ("饲料强化", *("流形水镜冻：为好友复制" for _ in range(53)))
    note = "概率来源：等级 Lv.5、美食加成 ×54\n美食加成：" + "；".join(effects)
    short = display_summary(note, effects, ())
    assert "美食加成 ×1\n" in short and "复制了 53 只" in short and "饲料强化" in short
    assert len(short) < 130 and display_summary(short, effects, ()) == short
    assert display_effects(("原来的文字",)) == ("原来的文字",)
    rows = tuple(f"加成 {n}" for n in range(13))
    assert "另有 9 条" in display_effects(rows, cooking=True)[-1]
    assert "/抓猪状态 做菜加成 2" in detail_page(rows, (), cooking=True, page=1)
    assert "互斥未叠加" in detail_page(rows, ("冲突",), cooking=True, page=3)
    assert "共 3 页" in detail_page(rows, (), cooking=True, page=4)


@pytest.mark.asyncio
@pytest.mark.parametrize("mismatch", [False, True])
async def test_inventory_retirement_atomic_and_idempotent(tmp_path, mismatch):
    db = await _database_with_catalog(tmp_path, pig_rarities=(1,), food_rarities=(1,))
    actor = _identity(message_id="seed")
    await FrameworkService(db).touch_identity(actor)
    loot_guard = "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='battle_loot_total_insert'"
    async with db.transaction() as session:
        # 恢复 v79 的真实战利品约束，避免预先带着新版触发器验证升级。
        for statement in MIGRATION_0079.statements:
            await session.execute(statement)
        await session.execute("ALTER TABLE water_mirror_targets DROP COLUMN expires_at")
        await session.execute("DROP TABLE material_retirement_items")
        # 还原 v79 的空测试库存时，先移除后续迁移创建的附属表。
        await session.execute("DROP TRIGGER birthday_sp_receipt_guard")
        for table in (
            "birthday_sp_draws", "birthday_sp_batches", "birthday_gifts",
            "birthday_notices", "birthday_calendar_state", "admin_alice_feasts",
            "admin_collectible_food_grants", "admin_mirror_grants",
            "alice_feasts", "alice_dessert_grants",
            "mirror_draws", "mirror_clue_grants", "pig_edition_claims", "pig_editions",
            "sp_dessert_grants", "sp_admin_grants",
            "sp_tour_draws", "sp_tour_batches", "sp_band_unlocks",
        ):
            await session.execute(f"DROP TABLE {table}")
        await session.execute("DELETE FROM schema_migrations WHERE version >= 80")
        await session.execute("PRAGMA user_version=79")
        for key, units in (("training-ore", 10_000_001), ("travel-notes", 10_000_001)):
            await MaterialRepository().change(
                session,
                player_id=actor.player_id,
                scope_id=actor.scope.value,
                material_id=key,
                delta_units=units,
                source_kind="test",
                source_id="test",
                entry_key=key,
                now="2026-12-01",
            )
        await session.execute(
            "INSERT INTO achievement_reward_inventory VALUES (?,'chest','training-choice',2,'2026-12-01')",
            (actor.player_id,),
        )
        for item in ("region-map", "sorting-box", "souvenir-camera"):
            await session.execute("INSERT INTO dispatch_tools VALUES (?,?,1)", (actor.player_id, item))
        if mismatch:
            await session.execute("UPDATE material_balances SET remainder_units=0")
    await db.close()
    if mismatch:
        with pytest.raises(MigrationError, match="material_ledger_must_reconcile"):
            await db.open()
        with sqlite3.connect(db.path) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 79
            assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 79
            assert "definition_version BETWEEN 2 AND 25" in conn.execute(loot_guard).fetchone()[0]
            assert conn.execute("SELECT coin_balance FROM players").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM dispatch_tools").fetchone()[0] == 3
            assert "expires_at" not in {row[1] for row in conn.execute("PRAGMA table_info(water_mirror_targets)")}
        conn.close()
        return
    for _ in range(2):
        await db.open()
        try:
            assert await db.schema_version() == 92
            versions = await db.fetch_all("SELECT version FROM schema_migrations WHERE version >= 79 ORDER BY version")
            assert [row[0] for row in versions] == [79, 80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 91, 92]
            assert "definition_version BETWEEN 2 AND 29" in (await db.fetch_one(loot_guard))[0]
            assert (await db.fetch_one("SELECT coin_balance FROM players"))[0] == 961
            assert (await db.fetch_one("SELECT SUM(amount) FROM currency_ledger"))[0] == 961
            assert (await db.fetch_one("SELECT SUM(delta_units) FROM material_ledger"))[0] == 0
            assert (await db.fetch_one("SELECT COUNT(*) FROM material_retirement_items"))[0] == 5
            assert (await db.fetch_one("SELECT quantity FROM achievement_reward_inventory"))[0] == 0
            assert [r[0] for r in await db.fetch_all("SELECT tool_id FROM dispatch_tools")] == ["souvenir-camera"]
        finally:
            await db.close()


@pytest.mark.asyncio
async def test_optional_shortcuts_query_only(tmp_path):
    assert parse_catalog_query("未收集").page is None
    assert parse_catalog_query("五星 第２页").page == 2
    for invalid in ("第0页", "第2页 第1页"):
        with pytest.raises(DomainValidationError):
            parse_catalog_query(invalid)
    plugin, context = await create_test_plugin(tmp_path)
    try:
        await _install_test_pig(plugin, tmp_path)
        message = build_message(message_id="quick-check")
        for handler, groups, expected in (
            (plugin.handle_profile, {"effect_detail": "加成"}, "还没有抓猪记录"),
            (plugin.handle_profile, {"effect_detail": "做菜加成"}, "还没有做菜记录"),
            (plugin.handle_purchase, {"arguments": "整理箱 1"}, "已下架"),
            (plugin.handle_catalog, {"arguments": "第2页"}, "本筛选共 1 页"),
        ):
            response = await handler(stream_id="stream-10001", **_command_kwargs(message, **groups))
            assert expected in response[1]
        for handler in (plugin.handle_catalog, plugin.handle_food_catalog):
            await handler(stream_id="stream-10001", **_command_kwargs(message, arguments="第1页"))
        assert len(context.send.images) == 2
        assert (await plugin.database.fetch_one("SELECT COUNT(*) FROM currency_ledger"))[0] == 0
    finally:
        await plugin.on_unload()
