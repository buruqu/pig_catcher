"""萝莉奇镜在正常抓猪、额外奖励与原生图鉴上的隔离回归。"""

import asyncio
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from pig_catcher.config.model import CatchingSection, CookingSection, EconomySection, RankingSection, TradingSection
from pig_catcher.domain.enums import AssetKind
from pig_catcher.domain.errors import DomainValidationError, MigrationError
from pig_catcher.domain.mini_mirror import ALICE_TEMPLATE_ID, MINI_LABEL, natural_until
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.xixi_feast import XIXI_TARGETED_CATCH
from pig_catcher.infrastructure.database import PigCatcherDatabase
from pig_catcher.services.economy import EconomyService
from pig_catcher.services.gameplay import GameplayService
from pig_catcher.services.mini_mirror import mini_status
from pig_catcher.services.social import SocialService

from .test_economy import _insert_food
from .test_gameplay import (
    MutableClock,
    SequenceRandom,
    _catch_rolls,
    _database_with_catalog,
    _food_entry,
    _identity,
    _pig_entry,
)
from .test_social import _grant_coins
from .test_xixi_feast import _seed_food
from .test_xixi_feast import db as db

START = datetime(2026, 8, 14, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        ("TABLE", "alice_dessert_grants"),
        ("TABLE", "alice_feasts"),
        ("INDEX", "idx_alice_owners"),
        ("INDEX", "idx_alice_times"),
        ("TRIGGER", "alice_grant_guard"),
        ("TRIGGER", "alice_feast_guard"),
        ("TRIGGER", "alice_dessert_grants_no_update"),
        ("TRIGGER", "alice_dessert_grants_no_delete"),
        ("TRIGGER", "alice_feasts_no_update"),
        ("TRIGGER", "alice_feasts_no_delete"),
    ],
)
async def test_schema_91_rejects_missing_objects_on_reopen(tmp_path, kind, name):
    database = PigCatcherDatabase(tmp_path / "schema91.sqlite3")
    await database.open()
    assert await database.schema_version() >= 91
    await database.close()
    with closing(sqlite3.connect(database.path)) as connection:
        connection.execute(f"DROP {kind} {name}")
    with pytest.raises(MigrationError, match=name):
        await database.open()
    assert not database.is_open


@pytest.fixture
async def mini_game(tmp_path, monkeypatch):
    giant = _pig_entry("giant", rarity=5, stature_profile="giant")
    giant.update(length_min_cm=3500, length_max_cm=10000, weight_min_kg=25000, weight_max_kg=100000)
    spec = SP_BANDS["mygo"]
    db = await _database_with_catalog(
        tmp_path,
        [
            _pig_entry("pig-r1-basic", rarity=1),
            giant,
            _pig_entry(spec.template_id, rarity=5, display_name=spec.theme),
            _pig_entry("six", rarity=6, group_id="100"),
            _food_entry("food-6-group", effect_id="group-water-mirror", effect_params={}, display_name="流形水镜冻"),
            _food_entry(
                "duplication-food", effect_id="catch-duplication-chance",
                effect_params={"chance_percent": 55, "uses": 2}, display_name="珍猪奶茶", rarity=4, group_id=None,
            ),
        ],
    )
    game = GameplayService(
        db, CatchingSection(cooldown_seconds=0), clock=MutableClock(START), sp_data_dir=tmp_path / "data",
        random_source=SequenceRandom(*(_catch_rolls(rarity_roll=0.999) * 6)),
    )
    monkeypatch.setattr("pig_catcher.services.mirror_catch.randbelow", lambda n: n - 1)
    try:
        yield db, game, _identity()
    finally:
        await db.close()


def test_natural_period_endpoints_and_restart_stability():
    end = START + timedelta(hours=1)
    assert natural_until("qq:100", START) == end
    assert natural_until("qq:100", end - timedelta(microseconds=1)) == end
    assert natural_until("qq:100", end) is None
    assert natural_until("qq:100", START - timedelta(seconds=1)) is None
    assert natural_until("qq:100", START) == natural_until("qq:100", START.astimezone(UTC))
    assert any(natural_until(f"qq:{i}", START) is None for i in range(200, 220))


async def test_six_star_roll_replay_repeat_and_transfer(mini_game, monkeypatch):
    db, game, who = mini_game
    rolls = iter((9, 10, 0))
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda n: next(rolls))
    first, replay = await asyncio.gather(game.catch(who), game.catch(who))
    assert first.receipt_created != replay.receipt_created
    assert first.alice_dessert == replay.alice_dessert
    assert first.pig.template_id == ALICE_TEMPLATE_ID and first.pig.edition_code == "00000001"
    assert first.pig.body_label == MINI_LABEL and first.pig.is_favorite
    assert first.alice_rate_percent == 10 and first.alice_roll == 9
    assert "随猪赠送" in first.receipt.text_summary and "存档点苏打冻" in first.receipt.text_summary
    miss = await game.catch(replace(who, user_id="other", message_id="miss"))
    assert miss.pig.template_id == "six" and miss.alice_roll == 10 and miss.alice_dessert is None
    assert first.weights == miss.weights
    again = await game.catch(replace(who, message_id="again"))
    assert again.pig.edition_code == "00000002" and not again.catalog_new
    assert first.catalog_new and again.alice_dessert != first.alice_dessert
    assert (await db.fetch_one("SELECT COUNT(*) FROM alice_dessert_grants"))[0] == 2
    assert (await db.fetch_one("SELECT COUNT(*) FROM achievement_unlocks WHERE achievement_id='mirror-alice'"))[0] == 1
    assert not await db.fetch_all("SELECT * FROM pig_catalog_entries WHERE template_id=?", (ALICE_TEMPLATE_ID,))
    buyer = _identity(user_id="buyer", message_id="buyer")
    await _grant_coins(db, buyer, 1000)
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    await economy.set_favorite(
        replace(who, message_id="unlock"), asset_kind="pig", selector_text=first.pig.selector, favorite=False
    )
    social = SocialService(db, TradingSection(), RankingSection(), clock=game.clock)
    offer = await social.create_trade(
        replace(who, message_id="trade"), buyer, asset_kind=AssetKind.PIG, selector_text=first.pig.selector, price=120
    )
    await social.accept_trade(replace(buyer, message_id="accept"), offer.trade.trade_id)
    for actor, count in ((who, 2), (buyer, 1)):
        page, _ = await game.mirror_catalog(actor)
        assert next(e for e in page.entries if e.template_id == ALICE_TEMPLATE_ID).acquired_count == count
    assert (await game.pig_detail(buyer, first.pig.selector)).body_label == MINI_LABEL
    assert (await db.fetch_one("SELECT COUNT(*) FROM alice_dessert_grants"))[0] == 2


async def test_mini_giant_sp_and_clock_do_not_rewrite_older_pigs(mini_game, monkeypatch):
    db, game, who = mini_game
    game.clock.value = START - timedelta(seconds=1)
    game.random_source = SequenceRandom(*(_catch_rolls(rarity_roll=0.92) * 2))
    original = await game.catch(who)
    assert original.pig.size_value >= 3500 and original.giant_sighting
    game.clock.value = START + timedelta(minutes=47)
    await game.sp_catalog(who)
    async with db.transaction() as session:
        await session.execute(
            """INSERT INTO tour_runs(run_id,player_id,scope_id,definition_version,plans_json,
            random_seed,initial_roster_json,started_ms,stage_count) VALUES('run',?,?,1,'[]','s','{}',1,3)""",
            (who.player_id, who.scope.value),
        )
        await session.execute(
            """INSERT INTO sp_tour_batches(run_id,scope_id,player_id,band,rate_bps,granted,remaining)
            VALUES('run',?,?,'mygo',50,5,5)""",
            (who.scope.value, who.player_id),
        )
    monkeypatch.setattr("pig_catcher.services.sp_tour.randbelow", lambda n: 0)
    monkeypatch.setattr("pig_catcher.services.mirror_catch.randbelow", lambda n: 0)
    hit = await game.catch(replace(who, message_id="mini"))
    assert hit.sp_draw["won"] and hit.mirror_draw["won"] and hit.mirror_draw["key"] == "clock"
    assert not hit.giant_sighting and hit.pig.template_id == original.pig.template_id
    assert not hit.size_record and not hit.weight_record
    assert (await db.fetch_one("SELECT COUNT(*) FROM giant_sightings"))[0] == 1
    game.clock.value = START + timedelta(hours=1)
    async with db.transaction() as session:
        for pid in (hit.pig.pig_instance_id, hit.sp_draw["pig_instance_id"], hit.mirror_draw["pig_instance_id"]):
            row = await game.repository.get_pig_by_instance_id(session, pig_instance_id=pid)
            pig = game._pig_view(row)
            assert pig.body_label == MINI_LABEL and 12 <= pig.size_value <= 24 and 2 <= pig.weight_value <= 8
            assert pig.size_percentile > 0.08 and not pig.is_giant_sighting
    assert (await game.pig_detail(who, original.pig.selector)).size_value == original.pig.size_value


async def test_feast_priority_boundaries_group_isolation_and_replay(mini_game, monkeypatch):
    db, game, who = mini_game
    rolls = iter((0, 29, 30, 10))
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda n: next(rolls))
    first = await game.catch(who)
    game.clock.value = START + timedelta(minutes=10)
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    await economy.eat(replace(who, message_id="food"), first.alice_dessert["name"])
    until = game.clock.value + timedelta(minutes=30)
    async with db.transaction() as session:
        mini = await mini_status(session, who.scope.value, game.clock.value)
        assert mini.rate_percent == 30 and mini.feast_until == until
        assert (await mini_status(session, "qq:other", game.clock.value)).feast_until is None
        assert (await mini_status(session, who.scope.value, until)).rate_percent == 10
    assert "30%" in (await game.profile(_identity(user_id="other"))).mirror_weather
    assert (await game.catch(replace(who, message_id="up"))).pig.template_id == ALICE_TEMPLATE_ID
    assert (await game.catch(replace(who, message_id="miss"))).pig.template_id == "six"
    game.clock.value = until
    assert (await game.catch(replace(who, message_id="normal"))).pig.template_id == "six"
    game.clock.value = START + timedelta(hours=1)
    off = await game.catch(replace(who, message_id="off"))
    assert off.pig.template_id == "six" and off.alice_roll is None and off.alice_rate_percent == 0
    with pytest.raises(DomainValidationError, match="萝莉奇镜"):
        await game.catch(replace(who, user_id="target", message_id="target"), mirror_target="alice")
    assert (await game.catch(who)).alice_dessert == first.alice_dessert
    assert (await db.fetch_one("SELECT COUNT(*) FROM alice_dessert_grants"))[0] == 2


async def test_targeted_pool_cannot_be_replaced(db, monkeypatch):
    _, selector = await _seed_food(db, "xixi-mandarin", XIXI_TARGETED_CATCH, {"mode": "pair"})
    who = _identity()
    clock = MutableClock(START)
    await EconomyService(db, CookingSection(), EconomySection(), clock=clock).eat(
        replace(who, message_id="eat"), selector
    )
    game = GameplayService(
        db, CatchingSection(cooldown_seconds=0), clock=clock,
        random_source=SequenceRandom(*_catch_rolls()),
    )
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda n: pytest.fail("定向池不能重抽"))
    hit = await game.catch(who)
    assert hit.pig.template_id in {"pig-g100-xixi", "pig-g100-daniya"}
    assert hit.pig.body_label == MINI_LABEL and hit.alice_roll is None
    assert hit.alice_rate_percent == 0 and hit.alice_dessert is None


async def test_failed_gift_rolls_back_capture_and_edition(mini_game, monkeypatch):
    db, game, who = mini_game
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda n: 0)

    async def interrupted(*args):
        raise RuntimeError("测试中断")

    monkeypatch.setattr("pig_catcher.infrastructure.repositories.alice_dessert.grant_alice_dessert", interrupted)
    with pytest.raises(RuntimeError, match="测试中断"):
        await game.catch(who)
    for table in ("command_receipts", "pig_instances", "pig_editions", "pig_edition_claims", "alice_dessert_grants"):
        assert not await db.fetch_all(f"SELECT * FROM {table}")


async def test_copies_receive_distinct_editions_without_another_dessert(mini_game, monkeypatch):
    db, game, who = mini_game
    receiver = _identity(user_id="receiver", message_id="receiver")
    await game.profile(who)
    await game.profile(receiver)
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    for actor, name, code, template_id, effect, params, rarity in (
        (receiver, "流形水镜冻", "MIRROR01", "food-6-group", "group-water-mirror", {}, 6),
        (who, "珍猪奶茶", "MILK0001", "duplication-food", "catch-duplication-chance",
         {"chance_percent": 55, "uses": 2}, 4),
    ):
        await _insert_food(
            db, player_id=actor.player_id, scope_id=actor.scope.value, template_id=template_id,
            display_name=name, official_value=1000, short_code=code, instance_id=code,
            rarity=rarity, effect_id=effect, effect_params=params,
        )
        await economy.eat(replace(actor, message_id=code), f"{name}#{code}")
    game.random_source = SequenceRandom(*_catch_rolls(rarity_roll=0.999), 0.0)
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda n: 0)
    result = await game.catch(who)
    assert result.pig.edition_code == "00000001"
    assert (await db.fetch_one("SELECT COUNT(*) FROM alice_dessert_grants"))[0] == 1
    for actor, count in ((who, 2), (receiver, 1)):
        page, _ = await game.mirror_catalog(actor)
        assert next(e for e in page.entries if e.template_id == ALICE_TEMPLATE_ID).acquired_count == count
    for actor, edition in ((who, "00000002"), (receiver, "00000003")):
        copy = await game.pig_detail(actor, f"爱丽丝猪#{edition}")
        assert copy.body_label == MINI_LABEL and copy.is_favorite and copy.size_value == result.pig.size_value
    assert (await db.fetch_one("SELECT COUNT(*) FROM command_receipts WHERE command_name='pig-catcher.catch'"))[0] == 1
