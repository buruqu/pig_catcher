"""圣诞活动的限时抽取、固定出餐和库存发奖。"""

from datetime import UTC, datetime, timedelta

import pytest

from pig_catcher.config.model import CatchingSection, CookingSection, EconomySection
from pig_catcher.domain.christmas import (
    CHRISTMAS_END,
    CHRISTMAS_START,
    FEAST_EFFECT,
    FEAST_ID,
    SANTA_PIG_ID,
    christmas_active,
    gift_kind,
    gift_rarity,
)
from pig_catcher.domain.errors import CookingTemplateError, FoodEffectError
from pig_catcher.domain.food_effects import resolve_food_effect
from pig_catcher.rendering.food_rewards import food_reward_view
from pig_catcher.services import EconomyService, GameplayService

from .test_battle import world as world
from .test_economy import FixedClock, SequenceRandom, _database_with_catalog, _food_entry, _identity, _pig_entry


def test_beijing_window_and_gift_boundaries():
    assert CHRISTMAS_START.astimezone(UTC) == datetime(2026, 12, 24, 16, tzinfo=UTC)
    assert CHRISTMAS_END.astimezone(UTC) == datetime(2026, 12, 31, 16, tzinfo=UTC)
    with pytest.raises(ValueError):
        christmas_active(datetime(2026, 12, 25))
    with pytest.raises(FoodEffectError):
        resolve_food_effect(FEAST_EFFECT, {"count": 30})
    assert [gift_kind(i / 100) for i in range(100)] == ["pig"] * 30 + ["food"] * 30 + ["item"] * 20 + ["coin"] * 20
    assert [gift_rarity(i / 100, {4, 5, 6}) for i in range(100)] == [4] * 20 + [5] * 65 + [6] * 15
    assert gift_rarity(0.999, {5}) == 5


@pytest.fixture
async def db(tmp_path):
    santa = dict(_pig_entry(5, template_suffix="santa"), template_id=SANTA_PIG_ID, display_name="圣诞老人猪")
    feast = dict(
        _food_entry(5, template_suffix="feast", effect_id=FEAST_EFFECT), template_id=FEAST_ID, display_name="圣诞大餐"
    )
    db = await _database_with_catalog(
        tmp_path,
        pig_rarities=(1, 4, 5, 6),
        food_rarities=(1, 2, 3, 4, 5, 6),
        extra_entries=(santa, feast),
        manifest_version=4,
    )
    try:
        yield db
    finally:
        await db.close()


def _clock(at):
    clock = FixedClock()
    clock.value = at.astimezone(UTC)
    return clock


async def _catch(db, clock, *, up=None, rarity=0.97, mid="catch"):
    rolls = SequenceRandom(rarity, 0, *(() if up is None else (up,)), *([0.5] * 5))
    game = GameplayService(db, CatchingSection(cooldown_seconds=0), clock=clock, random_source=rolls)
    caught = await game.catch(_identity(message_id=mid))
    assert not rolls.values
    return caught.pig


def _kitchen(db, clock, *rolls):
    return EconomyService(
        db, CookingSection(cooldown_seconds=0), EconomySection(), clock=clock, random_source=SequenceRandom(*rolls)
    )


@pytest.mark.parametrize(
    ("at", "up", "hit"),
    [
        (CHRISTMAS_START - timedelta(microseconds=1), None, False),
        (CHRISTMAS_START, 0.499999, True),
        (CHRISTMAS_START, 0.5, False),
        (CHRISTMAS_END - timedelta(microseconds=1), 0, True),
        (CHRISTMAS_END, None, False),
    ],
)
async def test_catch_window_is_exactly_half_of_five_stars(db, at, up, hit):
    pig = await _catch(db, _clock(at), up=up)
    assert pig.rarity == 5 and (pig.template_id == SANTA_PIG_ID) == hit


@pytest.mark.parametrize(("roll", "star"), [(0, 1), (0.999999, 6)])
async def test_no_extra_draw_on_other_stars(db, roll, star):
    assert (await _catch(db, _clock(CHRISTMAS_START), rarity=roll)).rarity == star


async def _cook(db, clock, *, end=False):
    pig = await _catch(db, clock, up=0)
    if end:
        clock.value = CHRISTMAS_END.astimezone(UTC)
    service = _kitchen(db, clock, 0, 0, 0.5)
    return await service.cook(_identity(message_id="cook"), pig.selector)


async def test_after_event_santa_cooks_normally(db):
    result = await _cook(db, _clock(CHRISTMAS_START), end=True)
    assert result.foods[0].template_id != FEAST_ID and result.weights[4] < 100


async def test_feast_cannot_drop_in_ordinary_five_star_meal(db):
    clock = _clock(CHRISTMAS_START)
    pig = await _catch(db, clock, up=0.5)
    result = await _kitchen(db, clock, 0.999, 0.999, 0.5).cook(_identity(message_id="ordinary"), pig.selector)
    assert result.foods[0].rarity == 5 and result.foods[0].template_id != FEAST_ID


async def test_missing_exclusive_dish_rolls_back(db):
    async with db.transaction() as session:
        await session.execute("UPDATE food_templates SET enabled=0 WHERE template_id=?", (FEAST_ID,))
    with pytest.raises(CookingTemplateError):
        await _cook(db, _clock(CHRISTMAS_START))
    assert (await db.fetch_one("SELECT state FROM pig_instances WHERE template_id=?", (SANTA_PIG_ID,)))[0] == "active"


async def test_ten_rewards_replay_and_late_consumption(db):
    clock = _clock(CHRISTMAS_START)
    cooked = await _cook(db, clock)
    assert cooked.weights == (0, 0, 0, 0, 100, 0)
    (feast,) = cooked.foods
    assert (feast.rarity, feast.template_id, feast.effect_id) == (5, FEAST_ID, FEAST_EFFECT)
    clock.value = CHRISTMAS_END + timedelta(days=10)
    actor = _identity(message_id="open")
    service = _kitchen(db, clock, *([0.95] * 30))
    result = await service.eat(actor, feast.selector)
    items = result.reward_payload["items"]
    assert len(items) == 10 and [i["kind"] for i in items] == ["pig", "food", "item"] + ["coin"] * 7
    assert items[0]["rarity"] == items[1]["rarity"] == 6
    assert result.coin_balance == cooked.coin_balance + 35000
    assert result.effect.coin_bonus == 35000
    assert (await db.fetch_one("SELECT COUNT(*) FROM player_food_effects"))[0] == 0
    replay = await _kitchen(db, clock).eat(actor, feast.selector)
    assert not replay.receipt_created and result.reward_payload == replay.reward_payload
    visible = await service.visible_eat_result(actor, replay)
    view = food_reward_view(visible)
    assert len(view.items) == 10 and "圣诞" in view.title and view.items[-1].quantity == 5000
    assert (await db.fetch_one("SELECT COUNT(*) FROM pig_instances"))[0] == 2
    assert (await db.fetch_one("SELECT COUNT(*) FROM food_instances"))[0] == 2
    assert (await db.fetch_one("SELECT SUM(quantity) FROM item_inventory"))[0] == 1


async def test_failure_after_partial_rewards_rolls_back_and_retry_is_safe(db):
    clock = _clock(CHRISTMAS_START)
    (feast,) = (await _cook(db, clock)).foods
    actor = _identity(message_id="open")
    with pytest.raises(FoodEffectError):
        await _kitchen(db, clock, *([0.6] * 17), 1).eat(actor, feast.selector)
    assert (await db.fetch_one("SELECT COUNT(*) FROM pig_instances"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM food_instances"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM item_inventory"))[0] == 0
    result = await _kitchen(db, clock, *([0.6] * 30)).eat(actor, feast.selector)
    items = result.reward_payload["items"]
    assert len(items) == 10 and len({i["item_id"] for i in items if i["kind"] == "item"}) == 7
    assert all(i.get("template_id") not in (SANTA_PIG_ID, FEAST_ID) for i in items)


async def test_profile_only_announces_during_event(db):
    clock = _clock(CHRISTMAS_START)
    service = GameplayService(db, CatchingSection(), clock=clock)
    actor = _identity(message_id="profile")
    assert "50%" in "".join((await service.profile(actor)).quota_notes)
    clock.value = CHRISTMAS_END
    assert "圣诞" not in "".join((await service.profile(actor)).quota_notes)


async def test_domain_cooking_uses_exclusive_feast_for_both_servings(db):
    from pig_catcher.domain.enums import Rarity
    from pig_catcher.services.command_state import iso_timestamp

    clock = _clock(CHRISTMAS_START)
    pig = await _catch(db, clock, up=0)
    actor = _identity(message_id="domain")
    service = GameplayService(db, CatchingSection(), clock=clock, random_source=SequenceRandom(0, 0, 0.5, 0.8))
    async with db.transaction() as session:
        foods = await service._domain_auto_cook(
            session,
            identity=actor,
            source_player_id=actor.player_id,
            pig_instance_id=pig.pig_instance_id,
            template={"template_id": SANTA_PIG_ID},
            rarity=Rarity.FIVE,
            attributes=pig,
            now=iso_timestamp(clock.now()),
        )
    assert len(foods) == 2 and all(f.display_name == "圣诞大餐" and f.rarity == 5 for f in foods)


async def test_revoked_six_star_does_not_leak_into_feast(db):
    clock = _clock(CHRISTMAS_START)
    (feast,) = (await _cook(db, clock)).foods
    async with db.transaction() as session:
        await session.execute(
            "UPDATE scope_food_templates SET consent_status='revoked' WHERE template_id='food-6-group'"
        )
    result = await _kitchen(db, clock, *([0.99] * 30)).eat(_identity(message_id="revoked"), feast.selector)
    assert [i["rarity"] for i in result.reward_payload["items"][:2]] == [5, 5]


async def test_loot_five_star_has_the_same_up_and_receipt(world):
    from pig_catcher.domain.battle import randbelow

    world.clock.value = CHRISTMAS_START.astimezone(UTC)
    seed = next(
        f"santa-{i}"
        for i in range(500)
        if 0.65 < randbelow(f"santa-{i}", "loot:1:rarity", 1 << 53) / (1 << 53) < 0.78
        and randbelow(f"santa-{i}", "loot:1:christmas", 1 << 53) < 1 << 52
    )
    world.service.seed_factory = lambda: seed
    async with world.db.transaction() as session:
        await session.execute(
            "UPDATE pig_templates SET template_id=?,display_name='圣诞老人猪' WHERE template_id='star-5'",
            (SANTA_PIG_ID,),
        )
    await world.fight()
    grant = await world.db.fetch_one("SELECT * FROM battle_loot")
    loser = world.a if grant["actor_id"] == world.a.player_id else world.b
    first = await world.send(section="loot", actor=loser, mid="christmas-loot")
    assert first.view.pigs[0].template_id == SANTA_PIG_ID
    world.clock.value = CHRISTMAS_END
    replay = await world.send(section="loot", actor=loser, mid="christmas-loot")
    assert replay.receipt.receipt_id == first.receipt.receipt_id
    assert (await world.db.fetch_one("SELECT used FROM battle_loot"))[0] == 1


async def test_christmas_fixed_cooking_keeps_armed_lunch_box(db):
    from pig_catcher.infrastructure.repositories.economy import EconomyRepository
    from pig_catcher.services.command_state import iso_timestamp

    clock = _clock(CHRISTMAS_START)
    actor = _identity(message_id="lunch")
    pig = await _catch(db, clock, up=0)
    async with db.transaction() as session:
        await EconomyRepository().add_item_inventory(
            session, player_id=actor.player_id, item_id="large-lunch-box", quantity=1, now=iso_timestamp(clock.now())
        )
    game = GameplayService(db, CatchingSection(), clock=clock)
    await game.arm_item(actor, "大份餐盒")
    cooked = await _kitchen(db, clock, 0.99, 0, 0.5).cook(_identity(message_id="lunch-cook"), pig.selector)
    assert not cooked.item_id and len(cooked.foods) == 1 and cooked.foods[0].template_id == FEAST_ID
    assert (await game.profile(actor)).armed_cooking_item_quantity == 1


async def test_concurrent_eat_same_message_gives_one_receipt(db):
    import asyncio

    clock = _clock(CHRISTMAS_START)
    (feast,) = (await _cook(db, clock)).foods
    actor = _identity(message_id="double")
    service = _kitchen(db, clock, *([0.1] * 100))
    first, second = await asyncio.gather(service.eat(actor, feast.selector), service.eat(actor, feast.selector))
    assert first.receipt_created != second.receipt_created
    assert first.receipt.receipt_id == second.receipt.receipt_id and first.reward_payload == second.reward_payload
    assert (
        len(first.reward_payload["items"]) == 10 and (await db.fetch_one("SELECT COUNT(*) FROM pig_instances"))[0] == 8
    )
