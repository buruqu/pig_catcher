"""从真实抽取获得美食，验证两类食用、保留、重复消息和同群并发。"""

import asyncio
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from pig_catcher.commands.parsers import parse_food_inventory_query, parse_inventory_query
from pig_catcher.config.model import CookingSection, EconomySection, RankingSection, TradingSection
from pig_catcher.domain.enums import AssetKind
from pig_catcher.domain.errors import (
    AmbiguousFoodSelectorError,
    AssetStateConflictError,
    DomainValidationError,
    FoodEffectError,
    FoodNotFoundError,
)
from pig_catcher.domain.mirrors import ALICE_DISH
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.sp_desserts import SP_DESSERTS
from pig_catcher.infrastructure.repositories import EconomyRepository
from pig_catcher.infrastructure.repositories.alice_dessert import grant_alice_dessert
from pig_catcher.rendering.adapters import exhibit_media_path, profile_media_paths
from pig_catcher.services.economy import (
    EatConfirmationRequest,
    EconomyService,
    format_food_detail_summary,
    format_food_inventory_summary,
)
from pig_catcher.services.social import SocialService

from .test_gameplay import _identity
from .test_mini_mirror_gameplay import mini_game as mini_game
from .test_sp_catch import encounter as encounter
from .test_sp_desserts import _batch


def _services(db, game):
    return (
        EconomyService(db, CookingSection(), EconomySection(), clock=game.clock),
        SocialService(db, TradingSection(), RankingSection(), clock=game.clock),
    )


async def _collection(economy, who):
    query = parse_food_inventory_query("藏品 六星")
    return await economy.food_inventory(
        who, page=query.page, rarity=query.rarity, sort=query.sort, collectibles_only=query.collectibles_only,
    )


def test_collection_filter_only_applies_to_food():
    assert parse_food_inventory_query("藏品 2 六星 排序：名称").collectibles_only
    assert not parse_food_inventory_query("六星").collectibles_only
    with pytest.raises(DomainValidationError):
        parse_inventory_query("藏品")
    with pytest.raises(DomainValidationError):
        parse_food_inventory_query("藏品 藏品美食")


@pytest.mark.parametrize("band", sorted(SP_BANDS))
async def test_sp_consumed_is_a_collectible_without_regranting_effects(encounter, band):
    db, game, owner = encounter
    owner = replace(owner, user_id="202")
    economy, social = _services(db, game)
    await game.sp_catalog(owner)
    await _batch(db, owner, band)
    first = await game.catch(owner)
    gift = first.sp_draw["dessert"]
    name = SP_DESSERTS[band].name
    assert "藏品美食" in first.receipt.text_summary
    assert "藏品美食 · 可享用一次" in format_food_detail_summary(await economy.food_detail(owner, name))
    await social.set_showcase(
        replace(owner, message_id="before"), asset_kind=AssetKind.FOOD, selector_text=name, clear=False,
    )
    used = await economy.eat(replace(owner, message_id="eat"), name)
    replay = await economy.eat(replace(owner, message_id="eat"), name)
    assert not replay.receipt_created and used.effect == replay.effect
    assert used.food.selector == replay.food.selector
    assert (await db.fetch_one("SELECT COUNT(*) FROM player_food_effects"))[0] == 1
    page = await _collection(economy, owner)
    assert page.total_count == 1 and "藏品美食 · 已使用" in format_food_inventory_summary(page)
    archive = page.foods[0]
    assert archive.is_collectible and archive.official_value == 0 and not archive.effect_id
    assert archive.food_instance_id == gift["food_instance_id"]
    assert archive.selector.startswith(f"藏品·{name}#")
    assert "已使用，无可用效果" in format_food_detail_summary(archive)
    assert (await economy.food_detail(owner, archive.selector)) == archive
    shown = await game.profile(owner)
    assert shown.showcase_food == archive.selector
    assert profile_media_paths(Path.cwd(), shown)["food"].name == "dish.png"
    assert (await social.showcase_names(owner))[1] == archive.selector
    with pytest.raises(FoodNotFoundError):
        await economy.eat(replace(owner, message_id="again"), name)
    with pytest.raises(FoodNotFoundError):
        await economy.sell_food(replace(owner, message_id="sell"), archive.selector)
    for other in (_identity(group_id="other", user_id=owner.user_id), _identity(user_id="guest")):
        with pytest.raises(FoodNotFoundError):
            await economy.food_detail(other, archive.selector)
    assert (await db.fetch_one("SELECT COUNT(*) FROM player_food_effects"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM sp_dessert_grants"))[0] == 1


async def test_alice_same_group_confirmation_replay_and_exact_expiry(mini_game, monkeypatch):
    db, game, owner = mini_game
    economy, social = _services(db, game)
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda n: 0)
    second = replace(owner, user_id="next", message_id="other")
    first, other = await game.catch(owner), await game.catch(second)
    assert first.alice_dessert and other.alice_dessert
    async with db.transaction() as session:
        assert await grant_alice_dessert(session, owner, first.pig.pig_instance_id, game.clock.value) is None
        pool = await EconomyRepository().list_drawable_food_templates(session, scope_id=owner.scope.value, rarity=6)
        assert all(item["template_id"] != "food-mirror-alice" for item in pool)
    for player in (owner, second):
        pending = await economy.eat_or_confirm(replace(player, message_id="preview"), ALICE_DISH)
        assert isinstance(pending, EatConfirmationRequest)
        assert "30%" in pending.effect_preview and "北京时间" in pending.effect_preview
    actions = [replace(player, message_id="confirm") for player in (owner, second)]
    results = await asyncio.gather(
        *(economy.confirm_eat(actor, accepted=True) for actor in actions), return_exceptions=True,
    )
    assert sum(isinstance(result, FoodEffectError) for result in results) == 1
    winner, loser = (0, 1) if not isinstance(results[0], Exception) else (1, 0)
    assert "未消耗" in str(results[loser])
    assert not (await economy.confirm_eat(actions[winner], accepted=True)).receipt_created
    assert (await db.fetch_one("SELECT COUNT(*) FROM alice_feasts"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM player_food_effects"))[0] == 0
    assert (await db.fetch_one("SELECT COUNT(*) FROM food_instances WHERE state='active'"))[0] == 1
    archive = (await _collection(economy, actions[winner])).foods[0]
    result = await social.set_showcase(
        replace(actions[winner], message_id="show"), asset_kind=AssetKind.FOOD, selector_text=archive.selector,
        clear=False,
    )
    assert result.asset.selector == archive.selector
    assert (await social.showcase_receipt_exhibit(actions[winner], result)).selector == archive.selector
    shown = await game.profile(actions[winner])
    assert shown.showcase_food == archive.selector
    assert exhibit_media_path(Path.cwd(), "food", shown.food_exhibit).name == "alice_dish.png"
    assert exhibit_media_path(Path.cwd(), "food", replace(shown.food_exhibit, name="冒名甜品")) is None
    game.clock.value += timedelta(minutes=30)
    assert (await economy.eat(replace(actions[loser], message_id="retry"), ALICE_DISH)).receipt_created
    assert (await db.fetch_one("SELECT COUNT(*) FROM alice_feasts"))[0] == 2
    assert not await db.fetch_all("PRAGMA foreign_key_check")


async def test_mixed_inventory_and_reused_short_code_cannot_dispose_archive(mini_game, monkeypatch):
    db, game, owner = mini_game
    economy, social = _services(db, game)
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda n: 0)
    first = await game.catch(owner)
    first_food = first.alice_dessert
    await economy.eat(replace(owner, message_id="first"), ALICE_DISH)
    second = await game.catch(replace(owner, message_id="second"))
    second_food = second.alice_dessert
    async with db.transaction() as session:
        await session.execute(
            "UPDATE food_instances SET short_code=? WHERE food_instance_id=?",
            (first_food["short_code"], second_food["food_instance_id"]),
        )
    archive = (await _collection(economy, owner)).foods[0]
    inventory = await economy.food_inventory(owner, page=1, rarity=6, sort="品质")
    assert inventory.total_count == 2
    assert (await economy.food_detail(owner, archive.selector)).food_instance_id == first_food["food_instance_id"]
    active = await economy.food_detail(owner, f"{ALICE_DISH}#{first_food['short_code']}")
    assert active.food_instance_id == second_food["food_instance_id"] and not active.is_collectible
    with pytest.raises(FoodNotFoundError):
        await economy.eat(replace(owner, message_id="forbidden"), archive.selector)
    recipient = _identity(user_id="other")
    with pytest.raises(AssetStateConflictError):
        await social.gift(
            replace(owner, message_id="gift"), recipient, asset_kind=AssetKind.FOOD, selector_text=archive.selector,
        )
    with pytest.raises(AssetStateConflictError):
        await social.create_trade(
            replace(owner, message_id="trade"), recipient, asset_kind=AssetKind.FOOD,
            selector_text=archive.selector, price=100,
        )
    game.clock.value += timedelta(minutes=30)
    pending = await economy.eat_or_confirm(replace(owner, message_id="preview"), ALICE_DISH)
    assert isinstance(pending, EatConfirmationRequest) and pending.food.food_instance_id == active.food_instance_id
    await economy.confirm_eat(replace(owner, message_id="confirm"), accepted=True)
    with pytest.raises(AmbiguousFoodSelectorError):
        await economy.food_detail(owner, ALICE_DISH)
    assert (await _collection(economy, owner)).total_count == 2
