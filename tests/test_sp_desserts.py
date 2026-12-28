"""六星应援甜品的真实首获、周赠、背包、吃菜与跨群隔离。"""

import asyncio
import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from pig_catcher.assets import AssetCatalogStorage
from pig_catcher.config.model import CatchingSection, CookingSection, EconomySection
from pig_catcher.domain.errors import FoodNotFoundError
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.sp_desserts import SP_DESSERTS, touring_sp
from pig_catcher.infrastructure.repositories import EconomyRepository
from pig_catcher.infrastructure.repositories.operations import OperationsRepository
from pig_catcher.services import AssetCatalogService, GameplayService
from pig_catcher.services.economy import EatConfirmationRequest, EconomyService
from tests.test_gameplay import SequenceRandom, _catch_rolls, _food_entry, _identity
from tests.test_sp_catch import encounter as encounter
from tests.test_tour import world as world


async def _batch(db, who, band):
    async with db.transaction() as session:
        # 只创建独立的测试机会，避免一趟尚在进行中的演出阻止后续正式指令。
        run = "test-" + who.player_id + "-" + band
        await session.execute(
            """INSERT INTO tour_runs(run_id,player_id,scope_id,definition_version,plans_json,random_seed,
               initial_roster_json,started_ms,stage_count) VALUES(?,?,?,1,'[]','s','{}',1,3)""",
            (run, who.player_id, who.scope.value),
        )
        await session.execute(
            """INSERT INTO sp_tour_batches(run_id,scope_id,player_id,band,rate_bps,granted,remaining)
               VALUES(?,?,?,?,50,5,5)""",
            (run, who.scope.value, who.player_id, band),
        )
        await session.execute("UPDATE tour_runs SET status='completed', completed_ms=3 WHERE run_id=?", (run,))


@pytest.mark.parametrize("band", sorted(SP_BANDS))
async def test_first_gift_detail_inventory_and_eat_are_replay_safe(encounter, band):
    db, game, initial = encounter
    who = replace(initial, user_id="202")
    await game.sp_catalog(who)
    await _batch(db, who, band)
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    gift = SP_DESSERTS[band]
    first, replay = await asyncio.gather(game.catch(who), game.catch(who))
    assert first.sp_draw == replay.sp_draw
    assert first.sp_draw["dessert"]["name"] == gift.name and gift.name in first.receipt.text_summary
    second = await game.catch(replace(who, message_id="second"))
    assert second.sp_draw["won"] and not second.sp_draw.get("dessert")
    assert (await db.fetch_one("SELECT count(*) FROM sp_dessert_grants"))[0] == 1
    assert (await db.fetch_one("SELECT count(*) FROM food_instances"))[0] == 1
    inventory = await economy.food_inventory(who, page=1, rarity=6, sort="品质")
    food = await economy.food_detail(who, gift.name)
    assert inventory.total_count == 1 and inventory.foods == (food,)
    assert food.short_code == first.sp_draw["dessert"]["short_code"]
    assert food.media_visible and food.image_relpath == f"sp_art/{band}/dish.png"
    assert food.source_pig_name == SP_BANDS[band].pig_name and food.rarity == 6
    assert food.effect_id == gift.effect_id and food.description == gift.description
    assert not (await economy.food_catalog(who, rarity=None, undiscovered_only=False)).total_count
    async with db.transaction() as session:
        assert not await EconomyRepository().list_drawable_food_templates(session, scope_id=who.scope.value, rarity=6)
        assert not await EconomyRepository().upsert_food_catalog(
            session,
            player_id=initial.player_id,
            template_id=food.template_id,
            portion_weight=food.portion_weight,
            now=food.acquired_at,
        )
        assert (await session.fetch_one("SELECT count(*) FROM food_catalog_entries"))[0] == 0
    for other in (initial, _identity(group_id="other", user_id=who.user_id)):
        with pytest.raises(FoodNotFoundError):
            await economy.food_detail(other, food.selector)
    confirmation = await economy.eat_or_confirm(replace(who, message_id="eat"), gift.name)
    assert isinstance(confirmation, EatConfirmationRequest)
    confirm = replace(who, message_id="confirm")
    result = await economy.confirm_eat(confirm, accepted=True)
    again = await economy.confirm_eat(confirm, accepted=True)
    assert result.receipt_created and not again.receipt_created
    assert result.effect.queued_effect_id == gift.effect_id and result.effect.granted_uses > 0
    assert result.effect.summary == gift.description
    assert (await db.fetch_one("SELECT count(*) FROM player_food_effects"))[0] == 1
    assert (await db.fetch_one("SELECT count(*) FROM food_instances WHERE state='active'"))[0] == 0
    assert (
        await db.fetch_one(
            "SELECT state FROM pig_instances WHERE pig_instance_id=?", (first.sp_draw["pig_instance_id"],)
        )
    )[0] == "active"
    assert not await db.fetch_all("PRAGMA foreign_key_check")


async def test_reimport_does_not_mask_regular_foods_or_reactivate_dessert(encounter, tmp_path):
    db, game, who = encounter
    await game.catch(who)
    dish = SP_DESSERTS["mygo"]
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    manifest = tmp_path / "source/assets.json"
    catalog = json.loads(manifest.read_bytes())
    regular = _food_entry(
        "regular", rarity=3, group_id=None, display_name="常驻三星甜点", effect_id="", effect_params={}
    )
    regular["image"] = "ordinary.png"
    catalog["entries"].append(regular)
    manifest.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf8")
    await AssetCatalogService(
        db, AssetCatalogStorage(db.path.parent), min_image_side=32, max_image_bytes=1024 * 1024
    ).import_manifest(manifest)
    catalog = await economy.food_catalog(who, rarity=None, undiscovered_only=False)
    assert (
        catalog.total_count == 1 and catalog.visible_catalog_total == 1 and catalog.entries[0].template_id == "regular"
    )
    assert (await economy.food_detail(who, dish.name)).media_visible
    async with db.transaction() as session:
        paths = await OperationsRepository().active_asset_paths(session)
        assert all((db.path.parent / path).is_file() for path in paths)
        await session.execute(
            "UPDATE scope_food_templates SET authorized=0,consent_status='revoked' WHERE template_id=?",
            (dish.template_id,),
        )
    masked = await economy.food_detail(who, dish.name)
    assert not masked.media_visible and not masked.image_relpath
    async with db.transaction() as session:
        for sql in ("DELETE FROM sp_dessert_grants", "UPDATE sp_dessert_grants SET band='poppin'"):
            with pytest.raises(sqlite3.IntegrityError):
                await session.execute(sql)


async def test_gift_failure_rolls_back_entire_first_hit(encounter):
    db, game, who = encounter
    async with db.transaction() as session:
        await session.execute("""CREATE TRIGGER fail_gift BEFORE INSERT ON sp_dessert_grants
            BEGIN SELECT RAISE(ABORT,'模拟甜品发放失败'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="模拟甜品发放失败"):
        await game.catch(who)
    for table in (
        "pig_instances",
        "food_instances",
        "sp_dessert_grants",
        "sp_band_unlocks",
        "sp_tour_draws",
        "command_receipts",
    ):
        assert (await db.fetch_one(f"SELECT count(*) FROM {table}"))[0] == 0
    assert (await db.fetch_one("SELECT remaining FROM sp_tour_batches"))[0] == 5
    async with db.transaction() as session:
        await session.execute("DROP TRIGGER fail_gift")
    assert (await game.catch(who)).sp_draw["dessert"]["period"] == "first"


async def test_same_band_all_three_stages_weekly_cutoff_and_duplicate_commands(world, monkeypatch):
    player = replace(world.identity, user_id="later")
    await world.form(player, ("aya", "hina", "chisato", "maya", "eve"))
    world.clock.value = datetime(2026, 8, 30, 15, 59, tzinfo=UTC)
    game = GameplayService(
        world.db,
        CatchingSection(cooldown_seconds=0),
        sp_data_dir=world.db.path.parent,
        random_source=SequenceRandom(*_catch_rolls()),
        clock=world.clock,
    )
    monkeypatch.setattr("pig_catcher.services.sp_tour.randbelow", lambda n: 0)
    await _batch(world.db, player, "pastel")
    draw = (await game.catch(player)).sp_draw
    assert draw["dessert"]["period"] == "first"
    for i, (command, expect) in enumerate((("自动 Pastel＊Palettes", True), ("自动", False), ("自动", True))):
        if i == 2:
            world.clock.value += timedelta(minutes=1)
        preview = await world.send(command, identity=player)
        assert SP_BANDS["pastel"].pig_name in preview.view.text()
        if i == 0:
            # 模拟第三站结算落账失败，整趟应可用同一条确认消息重试。
            async with world.db.transaction() as session:
                await session.execute("""CREATE TRIGGER fail_weekly BEFORE INSERT ON sp_dessert_grants
                    BEGIN SELECT RAISE(ABORT,'模拟周赠失败'); END""")
            with pytest.raises(sqlite3.IntegrityError, match="模拟周赠失败"):
                await world.send("确认", identity=player, message_id=f"run-{i}")
            assert (await world.db.fetch_one("SELECT count(*) FROM tour_stages"))[0] == 0
            assert (await world.db.fetch_one("SELECT count(*) FROM food_instances"))[0] == 1
            assert (await world.db.fetch_one("SELECT count(*) FROM sp_tour_batches"))[0] == 1
            async with world.db.transaction() as session:
                await session.execute("DROP TRIGGER fail_weekly")
        result = await world.send("确认", identity=player, message_id=f"run-{i}")
        again = await world.send("确认", identity=player, message_id=f"run-{i}")
        assert result.view == again.view
        assert (SP_DESSERTS["pastel"].name in result.view.text()) is expect
    rows = await world.db.fetch_all("SELECT period,pig_instance_id FROM sp_dessert_grants ORDER BY rowid")
    assert [r["period"] for r in rows] == ["first", "2026-08-24", "2026-08-31"]
    assert {r["pig_instance_id"] for r in rows} == {draw["pig_instance_id"]}
    assert (await world.db.fetch_one("SELECT count(*) FROM food_instances"))[0] == 3
    assert not await world.db.fetch_all("PRAGMA foreign_key_check")


def test_weekly_dessert_requires_one_real_sp_on_every_stage():
    spec = SP_BANDS["pastel"]
    special = dict(template_id=spec.template_id, pig_instance_id="one", name=spec.pig_name, rarity=6)
    good = {"members": [special]}
    for missing in (dict(special, name="普通角色猪"), dict(special, pig_instance_id="two"), dict(special, rarity=5)):
        assert not touring_sp("pastel", [good, good, {"members": [missing], "guest": special}])
    assert not touring_sp("mygo", [good] * 3)
    assert not touring_sp("", [good] * 3)
    assert not touring_sp("pastel", [good] * 2)
    assert touring_sp("pastel", [good] * 3) == "one"
