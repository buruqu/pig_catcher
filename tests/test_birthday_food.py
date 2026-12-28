"""生日蛋糕的真实数据库回归，涵盖独立年款、来源、赠品保护和食用回滚。"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from pig_catcher.config.model import CookingSection, EconomySection, RankingSection, TradingSection
from pig_catcher.domain.birthdays import BIRTHDAYS
from pig_catcher.domain.enums import AssetKind
from pig_catcher.domain.errors import AssetStateConflictError, FoodEffectError, FoodNotFoundError
from pig_catcher.domain.mirrors import ALICE_DISH
from pig_catcher.domain.sp_desserts import SP_DESSERTS
from pig_catcher.domain.xixi_feast import DANIYA_BIRTHDAY_FEAST
from pig_catcher.infrastructure.repositories import EconomyRepository
from pig_catcher.infrastructure.repositories.birthday_food import grant_birthday_food
from pig_catcher.rendering.adapters import (
    exhibit_media_path,
    food_card_view,
    food_inventory_view,
    food_media_path,
)
from pig_catcher.services.administration import AdministrationService
from pig_catcher.services.command_state import iso_timestamp
from pig_catcher.services.economy import (
    EatConfirmationRequest,
    EconomyService,
    format_food_detail_summary,
    format_food_inventory_summary,
)
from pig_catcher.services.mini_mirror import mini_status
from pig_catcher.services.social import SocialService
from pig_catcher.services.sp_tour import sp_status

from .test_dispatch import seed_pigs
from .test_economy import _insert_food
from .test_gameplay import MutableClock, _database_with_catalog, _food_entry, _identity, _pig_entry
from .test_mini_mirror_gameplay import mini_game as mini_game
from .test_sp_catch import encounter as encounter


@pytest.fixture
async def birthday_table(tmp_path):
    entries = [
        _pig_entry(spec.template_id, rarity=5, display_name=spec.pig_name)
        for spec in (BIRTHDAYS["aya"], BIRTHDAYS["hina"], BIRTHDAYS["sayo"], BIRTHDAYS["nagi"])
    ]
    entries.append(_pig_entry("pig-r1-basic", rarity=1))
    entries.append(_food_entry(
        "daniya-food", effect_id=DANIYA_BIRTHDAY_FEAST, effect_params={}, display_name="达妮娅的生日蛋糕",
    ))
    db = await _database_with_catalog(tmp_path, entries)
    who = _identity()
    clock = MutableClock(datetime(2026, 12, 27, 3, tzinfo=UTC))
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=clock)
    social = SocialService(db, TradingSection(), RankingSection(), clock=clock)
    try:
        yield db, who, economy, social
    finally:
        await db.close()


async def _reward(db, who, identity="aya", year=2026, *, band=None):
    spec = BIRTHDAYS[identity]
    now = datetime(year, spec.month, spec.day, 3, tzinfo=UTC)
    pig, = await seed_pigs(db, who, template_id=spec.template_id, count=1, now=now)
    args = dict(
        scope_id=who.scope.value, player_id=who.player_id, identity=identity,
        pig_instance_id=pig, event_date=now.date().isoformat(), now=iso_timestamp(now),
    )
    async with db.transaction() as session:
        gift = await grant_birthday_food(session, **args)
        await session.execute(
            """INSERT INTO birthday_gifts(scope_id,player_id,event_date,identity,pig_instance_id,
                                         food_instance_id,band,granted_at) VALUES(?,?,?,?,?,?,?,?)""",
            (who.scope.value, who.player_id, args["event_date"], identity, pig, gift["food_instance_id"],
             band or spec.band, args["now"]),
        )
        repeat = await grant_birthday_food(session, **args)
        assert repeat["food_instance_id"] == gift["food_instance_id"]
    return gift


async def test_birthday_food_year_readback_and_receipt(birthday_table, tmp_path):
    db, who, economy, social = birthday_table
    gift = await _reward(db, who)
    name = BIRTHDAYS["aya"].food_name
    food = await economy.food_detail(who, name)
    assert food.is_birthday and food.official_value == 0 and food.birthday_date == "2026-12-27"
    assert food.selector == f"彩彩生日蛋糕#{gift['short_code']}"
    assert food.display_label == "彩彩生日蛋糕"
    assert (await economy.food_detail(who, f"2026年·{name}#{gift['short_code']}")) == food
    assert (await economy.food_detail(who, "彩彩生日蛋糕")) == food
    with pytest.raises(FoodNotFoundError):
        await economy.food_detail(who, "日菜生日蛋糕")
    assert (await economy.food_detail(who, food.selector)) == food
    assert "2026年" in format_food_detail_summary(food)
    assert food_card_view(food, mode_label="详情").birthday_dish
    path = food_media_path(tmp_path, food)
    assert path.is_file() and path.name == "aya.png"
    async with db.transaction() as session:
        assert all(
            row["template_id"] != food.template_id
            for row in await EconomyRepository().list_drawable_food_templates(
                session, scope_id=who.scope.value, rarity=6,
            )
        )
        assert not await EconomyRepository().upsert_food_catalog(
            session, player_id=who.player_id, template_id=food.template_id,
            portion_weight=food.portion_weight, now=food.acquired_at,
        )
    await social.set_showcase(
        replace(who, message_id="show"), asset_kind=AssetKind.FOOD, selector_text=food.selector, clear=False,
    )
    pending = await economy.eat_or_confirm(replace(who, message_id="preview"), "彩彩生日蛋糕")
    assert isinstance(pending, EatConfirmationRequest) and "2%" in pending.effect_preview
    confirm = replace(who, message_id="confirm")
    used, replay = await asyncio.gather(
        economy.confirm_eat(confirm, accepted=True), economy.confirm_eat(confirm, accepted=True),
    )
    assert used.receipt_created != replay.receipt_created and used.effect == replay.effect
    assert used.effect.queued_effect_params == {"band": "pastel"} and used.effect.granted_uses == 10
    assert (await db.fetch_one("SELECT COUNT(*) FROM birthday_sp_batches"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM player_food_effects"))[0] == 0
    status = await sp_status(db, scope_id=who.scope.value, player_id=who.player_id)
    assert status["birthday_remaining"] == 10 and status["rate_bps"] == 200
    page = await economy.food_inventory(who, page=1, sort="价值", rarity=6, collectibles_only=True)
    assert page.total_count == 1 and "彩彩生日蛋糕" in format_food_inventory_summary(page)
    view = food_inventory_view(page).items[0]
    assert view.birthday_dish and view.is_collectible and view.display_name == "彩彩生日蛋糕"
    archive = page.foods[0]
    assert archive.is_collectible and archive.effect_id == "" and archive.official_value == 0
    assert archive == await economy.food_detail(who, archive.selector)
    assert archive == await economy.food_detail(who, "藏品·2026年·彩色应援生日蛋糕")
    assert (await social.showcase_names(who))[1] == archive.selector
    result = await social.set_showcase(
        replace(who, message_id="show-again"), asset_kind=AssetKind.FOOD, selector_text=archive.selector, clear=False,
    )
    exhibit = await social.showcase_receipt_exhibit(who, result)
    assert exhibit.selector == archive.selector and exhibit_media_path(tmp_path, "food", exhibit) == path
    with pytest.raises(FoodNotFoundError):
        await economy.eat(replace(who, message_id="again"), "生日蛋糕")
    with pytest.raises(FoodNotFoundError):
        await economy.food_detail(_identity(group_id="other"), archive.selector)
    assert not await db.fetch_all("PRAGMA foreign_key_check")


async def test_birthday_shortcut_and_years_do_not_select_daniya(birthday_table):
    db, who, economy, _ = birthday_table
    await seed_pigs(db, who, template_id=BIRTHDAYS["aya"].template_id, count=1)
    await _insert_food(
        db, player_id=who.player_id, scope_id=who.scope.value, template_id="daniya-food", instance_id="regular",
        display_name="达妮娅的生日蛋糕", official_value=0, short_code="DANIYA01", rarity=6,
        effect_id=DANIYA_BIRTHDAY_FEAST, now="2020-01-01T00:00:00.000Z",
    )
    with pytest.raises(FoodNotFoundError):
        await economy.eat_or_confirm(who, "生日蛋糕")
    new = await _reward(db, who, "aya", 2026)
    old = await _reward(db, who, "aya", 2025)
    result = await economy.eat_or_confirm(replace(who, message_id="first"), "生日蛋糕")
    assert result.food.food_instance_id == old["food_instance_id"]
    assert result.food.birthday_date.startswith("2025-")
    assert result.food.selector.startswith("彩彩生日蛋糕#")
    latest = await economy.food_detail(who, "2026年·" + new["name"])
    assert latest.food_instance_id == new["food_instance_id"]
    assert latest == await economy.food_detail(who, "2026年·彩彩生日蛋糕")
    pending = await economy.eat_or_confirm(replace(who, message_id="second"), "生日蛋糕")
    assert isinstance(pending, EatConfirmationRequest) and pending.food == latest
    assert await economy.confirm_eat(replace(who, message_id="cancel"), accepted=False)
    with pytest.raises(FoodNotFoundError):
        await economy.eat(replace(who, message_id="bad"), "生日蛋糕#DANIYA01")
    assert (await db.fetch_one("SELECT state FROM food_instances WHERE food_instance_id='regular'"))[0] == "active"


async def test_twins_and_favorite_protection_use_short_cake_names(birthday_table):
    db, who, economy, _ = birthday_table
    hina = await _reward(db, who, "hina")
    sayo = await _reward(db, who, "sayo")
    protected = await economy.set_favorite(
        replace(who, message_id="protect"), asset_kind="food", selector_text="纱夜生日蛋糕", favorite=True,
    )
    assert protected.changed_count == 1 and protected.display_name == "纱夜生日蛋糕"
    with pytest.raises(AssetStateConflictError):
        await economy.eat_or_confirm(replace(who, message_id="protected"), "纱夜生日蛋糕")
    with pytest.raises(FoodNotFoundError):
        await economy.food_detail(who, "日菜生日蛋糕#" + sayo["short_code"])
    result = await economy.eat(replace(who, message_id="hina"), "日菜生日蛋糕")
    assert result.food.food_instance_id == hina["food_instance_id"]
    assert result.effect.queued_effect_params == {"band": "pastel"}
    assert (await economy.food_detail(who, "纱夜生日蛋糕")).is_favorite


async def test_birthday_protection_and_failure_atomicity(birthday_table, monkeypatch):
    db, who, economy, social = birthday_table
    gift = await _reward(db, who, "nagi", band="poppin")
    name = gift["name"]
    other = _identity(user_id="other")
    with pytest.raises(AssetStateConflictError):
        await economy.sell_food(replace(who, message_id="sell"), name)
    with pytest.raises(AssetStateConflictError):
        await social.gift(replace(who, message_id="gift"), other, asset_kind=AssetKind.FOOD, selector_text=name)
    with pytest.raises(AssetStateConflictError):
        await social.create_trade(
            replace(who, message_id="trade"), other, asset_kind=AssetKind.FOOD, selector_text=name, price=1,
        )

    async def fail(*args, **kwargs):
        raise RuntimeError("模拟登记失败")

    with monkeypatch.context() as patch:
        patch.setattr("pig_catcher.services.economy.grant_birthday_chances", fail)
        with pytest.raises(RuntimeError, match="模拟登记失败"):
            await economy.eat(replace(who, message_id="failure"), name)
    assert (await db.fetch_one("SELECT state FROM food_instances"))[0] == "active"
    assert (await db.fetch_one("SELECT COUNT(*) FROM command_receipts WHERE command_name='pig-catcher.eat'"))[0] == 0
    assert (await db.fetch_one("SELECT COUNT(*) FROM birthday_sp_batches"))[0] == 0
    used = await economy.eat(replace(who, message_id="retry"), name)
    assert used.effect.queued_effect_params == {"band": "poppin"}
    assert (await db.fetch_one("SELECT COUNT(*) FROM birthday_sp_batches"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM trade_offers"))[0] == 0


async def test_missing_gift_record_or_wrong_owner_does_not_consume(birthday_table):
    db, who, economy, _ = birthday_table
    spec = BIRTHDAYS["aya"]
    pig, = await seed_pigs(db, who, template_id=spec.template_id, count=1)
    args = dict(scope_id=who.scope.value, player_id=who.player_id, identity=spec.identity,
                pig_instance_id=pig, event_date="2026-12-27", now=iso_timestamp(economy.clock.now()))
    async with db.transaction() as session:
        with pytest.raises(FoodEffectError):
            await grant_birthday_food(session, **{**args, "player_id": "qq:100:other"})
        with pytest.raises(FoodEffectError):
            await grant_birthday_food(session, **{**args, "event_date": "2026-12-28"})
        await grant_birthday_food(session, **args)
    with pytest.raises(FoodEffectError):
        await economy.eat(replace(who, message_id="unbound"), spec.food_name)
    assert (await db.fetch_one("SELECT state FROM food_instances"))[0] == "active"
    assert (await db.fetch_one("SELECT COUNT(*) FROM birthday_sp_batches"))[0] == 0


def _admin(db, economy):
    return AdministrationService(db, refresh_hours=(0,), timezone_name="Asia/Shanghai", clock=economy.clock)


@pytest.mark.parametrize("cake", ["彩彩生日蛋糕", "彩色应援生日蛋糕"])
async def test_admin_birthday_and_natural_years_do_not_cross_credit(birthday_table, cake):
    db, who, economy, social = birthday_table
    gift = await _reward(db, who)
    actor = _identity(user_id="admin", message_id="gift")
    service = _admin(db, economy)
    opts = dict(target_user_id=who.user_id, selector=cake)
    first = await service.grant_collectible(actor, **opts)
    assert first.receipt_created and not (await service.grant_collectible(actor, **opts)).receipt_created
    food = await economy.food_detail(who, "猪管·" + gift["name"])
    assert "/吃菜 彩彩生日蛋糕#" in first.receipt.text_summary
    assert food.display_label == "猪管·彩彩生日蛋糕"
    assert food == await economy.food_detail(who, "猪管·彩彩生日蛋糕")
    assert food.admin_gift and not food.birthday_date and food.source_selector == "猪管赠礼"
    assert food.official_value == 0 and food.food_instance_id != gift["food_instance_id"]
    assert food_card_view(food, mode_label="详情").admin_gift
    with pytest.raises(AssetStateConflictError):
        await economy.sell_food(replace(who, message_id="sell"), food.selector)
    with pytest.raises(AssetStateConflictError):
        await social.gift(
            replace(who, message_id="transfer"), actor, asset_kind=AssetKind.FOOD, selector_text=food.selector,
        )
    result = await economy.eat(replace(who, message_id="eat-admin"), food.selector)
    assert result.effect.granted_uses == 10 and result.effect.queued_effect_params == {"band": "pastel"}
    assert (await db.fetch_one("SELECT COUNT(*) FROM birthday_gifts"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM birthday_sp_batches"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM admin_collectible_food_grants"))[0] == 1
    archive = await economy.food_detail(who, "藏品·猪管·" + gift["name"])
    assert archive.is_collectible and archive.admin_gift and archive.food_instance_id == food.food_instance_id
    assert (await economy.food_detail(who, archive.selector)) == archive
    assert (await economy.food_detail(who, gift["name"])).food_instance_id == gift["food_instance_id"]


async def test_admin_sp_uses_ordinary_effect_without_touching_sp_first_gift(encounter):
    db, game, who = encounter
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    actor = _identity(user_id="admin", message_id="grant")
    name = SP_DESSERTS["mygo"].name
    await _admin(db, economy).grant_collectible(actor, target_user_id=who.user_id, selector=name)
    food = await economy.food_detail(who, name)
    assert food.admin_gift and food.official_value == 0 and food.source_selector == "猪管赠礼"
    result = await economy.eat(replace(who, message_id="eat-food"), food.selector)
    assert result.effect.granted_uses == 5
    assert (await db.fetch_one("SELECT COUNT(*) FROM sp_dessert_grants"))[0] == 0
    assert (await db.fetch_one("SELECT COUNT(*) FROM player_food_effects"))[0] == 1
    assert (await economy.food_detail(who, "藏品·猪管·" + name)).is_collectible


async def test_admin_alice_feast_and_regular_gift_share_scope(mini_game, monkeypatch):
    db, game, who = mini_game
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    actor = _identity(user_id="admin", message_id="grant")
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda n: 0)
    first = await game.catch(who)
    assert first.alice_dessert
    await _admin(db, economy).grant_collectible(actor, target_user_id=who.user_id, selector=ALICE_DISH)
    admin = await economy.food_detail(who, "猪管·" + ALICE_DISH)
    assert admin.admin_gift and not admin.source_pig_name
    await economy.eat(replace(who, message_id="eat-admin"), admin.selector)
    async with db.transaction() as session:
        assert (await mini_status(session, who.scope.value, game.clock.value)).rate_percent == 30
    with pytest.raises(FoodEffectError, match="未消耗"):
        await economy.eat(
            replace(who, message_id="eat-natural"), ALICE_DISH + "#" + first.alice_dessert["short_code"],
        )
    assert (await db.fetch_one("SELECT COUNT(*) FROM alice_feasts"))[0] == 0
    assert (await db.fetch_one("SELECT COUNT(*) FROM admin_alice_feasts"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM food_instances WHERE state='active'"))[0] == 1
    assert (await economy.food_detail(who, "藏品·猪管·" + ALICE_DISH)).is_collectible
    assert not await db.fetch_all("PRAGMA foreign_key_check")
