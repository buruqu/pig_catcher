"""用真实普通抓猪回执、派遣和收藏验证额外奇镜判定。"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from pig_catcher.commands.item_bag import parse_item_bag_request
from pig_catcher.config.model import CatchingSection, RankingSection, TradingSection
from pig_catcher.domain.enums import AssetKind
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.domain.item_bag import PIG_CHOICE_COUPON
from pig_catcher.domain.mirrors import MIRRORS, current_mirror
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.services.dispatch import DispatchService
from pig_catcher.services.gameplay import GameplayService
from pig_catcher.services.item_bag import ItemBagService
from pig_catcher.services.social import SocialService

from .test_dispatch import SAFE_SEED, World, seed_pigs
from .test_gameplay import MutableClock, SequenceRandom, _catch_rolls, _database_with_catalog, _identity, _pig_entry
from .test_social import _grant_coins

NOW = datetime(2026, 7, 28, 1, 47, tzinfo=UTC)


@pytest.fixture
async def hunt(tmp_path, monkeypatch):
    spec = SP_BANDS["mygo"]
    db = await _database_with_catalog(
        tmp_path,
        [_pig_entry("pig-r1-basic", rarity=1), _pig_entry(spec.template_id, rarity=5, display_name=spec.theme)],
    )
    game = GameplayService(
        db,
        CatchingSection(cooldown_seconds=0),
        clock=MutableClock(NOW),
        random_source=SequenceRandom(*(_catch_rolls() * 12)),
        sp_data_dir=tmp_path / "data",
    )

    def hit(n):
        assert n == 10000
        return 0

    monkeypatch.setattr("pig_catcher.services.mirror_catch.randbelow", hit)
    try:
        yield db, game, _identity()
    finally:
        await db.close()


@pytest.mark.parametrize("hour", [1, 13])
async def test_clock_minute_replay_and_edition(hunt, hour):
    db, game, who = hunt
    start = NOW.replace(hour=hour)
    for delta in (-1, 60):
        game.clock.value = start + timedelta(seconds=delta)
        with pytest.raises(DomainValidationError, match="09:47"):
            await game.catch(who, mirror_target="clock")
    assert not await db.fetch_all("SELECT * FROM command_receipts")
    game.clock.value = start
    empty, _ = await game.mirror_catalog(who)
    assert empty.total_count == 4 and not any(e.image_relpath or e.discovered for e in empty.entries)
    hit, replay = await asyncio.gather(game.catch(who), game.catch(who))
    assert hit.receipt_created != replay.receipt_created and hit.mirror_draw == replay.mirror_draw
    draw = hit.mirror_draw
    assert draw["key"] == "clock" and draw["rate_bps"] == 3 and draw["edition_number"] == 1
    assert "现在是 9：47" in hit.receipt.text_summary
    game.clock.value = start + timedelta(seconds=59)
    again = await game.catch(replace(who, message_id="second"))
    assert again.daily_count == 2 and again.mirror_draw["edition_number"] == 2
    gallery, _ = await game.mirror_catalog(who)
    assert gallery.collected_count == 1
    clock = next(e for e in gallery.entries if e.discovered)
    assert clock.acquired_count == 2 and clock.best_weight and clock.image_relpath
    assert (await game.mirror_catalog(replace(who, user_id="other")))[0].collected_count == 0
    assert (await db.fetch_one("SELECT COUNT(*) FROM mirror_draws"))[0] == 2


async def test_sp_and_mirror_do_not_replace_regular_rewards(hunt, monkeypatch):
    db, game, who = hunt
    await game.sp_catalog(who)
    async with db.transaction() as s:
        await s.execute(
            """INSERT INTO tour_runs(run_id,player_id,scope_id,definition_version,plans_json,
            random_seed,initial_roster_json,started_ms,stage_count) VALUES('run',?,?,1,'[]','s','{}',1,3)""",
            (who.player_id, who.scope.value),
        )
        await s.execute(
            """INSERT INTO sp_tour_batches(run_id,scope_id,player_id,band,rate_bps,granted,remaining)
            VALUES('run',?,?,'mygo',50,5,5)""",
            (who.scope.value, who.player_id),
        )
    monkeypatch.setattr("pig_catcher.services.sp_tour.randbelow", lambda n: 0)
    hit = await game.catch(who)
    assert hit.sp_draw["won"] and hit.mirror_draw["won"]
    assert hit.pig.rarity == 1 and hit.daily_count == 1 and hit.coin_reward == 2
    assert (await db.fetch_one("SELECT COUNT(*) FROM pig_instances"))[0] == 3
    normal = await game.catalog(who, rarity=None, undiscovered_only=False)
    assert normal.collected_count == 1 and not any(e.collection_id == "mirror" for e in normal.entries)
    assert (await game.sp_catalog(who))[0].collected_count == 1
    assert (await game.mirror_catalog(who))[0].collected_count == 1
    monkeypatch.setattr("pig_catcher.services.mirror_catch.randbelow", lambda n: 3)
    control = await game.catch(replace(who, user_id="control", message_id="control"))
    assert not control.mirror_draw["won"]
    assert control.weights == hit.weights and control.pig.template_id == hit.pig.template_id


async def test_detail_showcase_and_coupon_exclusion(hunt):
    db, game, who = hunt
    draw = (await game.catch(who)).mirror_draw
    selector = f"报时猪#{draw['short_code']}"
    detail = await game.pig_detail(who, selector)
    assert detail.is_favorite and detail.media_visible and detail.rarity == 6
    social = SocialService(db, TradingSection(), RankingSection(), clock=game.clock)
    show = await social.set_showcase(
        replace(who, message_id="show"), asset_kind=AssetKind.PIG, selector_text=selector, clear=False
    )
    assert show.asset.short_code == draw["short_code"]
    bag = ItemBagService(db, clock=game.clock)
    async with db.transaction() as session:
        templates = await game.repository.list_drawable_pig_templates(session, scope_id=who.scope.value)
        assert templates and all(t["template_id"] != "pig-mirror-clock" for t in templates)
        await bag.grant_coupon(
            session,
            player_id=who.player_id,
            scope_id=who.scope.value,
            coupon_id=PIG_CHOICE_COUPON,
            source_id="test",
            now="2026-07-28T01:47:00.000Z",
        )
    with pytest.raises(DomainValidationError, match="没有已启用"):
        await bag.execute(
            replace(who, message_id="choose"), parse_item_bag_request("猪猪自选券 报时猪", section="coupon")
        )


@pytest.mark.parametrize("key", ["clock", "storm", "mist"])
async def test_real_clue_rollback_and_consumption(hunt, key, monkeypatch):
    db, game, who = hunt
    with pytest.raises(DomainValidationError, match="缺少"):
        await game.catch(who, mirror_target=key)
    await seed_pigs(db, who, template_id="pig-r1-basic", count=3, now=NOW)
    world = World(db, game.clock, DispatchService(db, clock=game.clock, seed_factory=lambda: SAFE_SEED), who)
    await _grant_coins(db, who, 20)
    await world.team()
    await world.start(MIRRORS[key].route, 4)
    await world.advance(4)
    game.clock.value = NOW.replace(hour=13)
    assert current_mirror(who.scope.value, game.clock.now()) == "clock"
    before = (await game.mirror_catalog(who))[1]
    assert MIRRORS[key].clue + " 1" in before
    from pig_catcher.services import mirror_catch

    original = mirror_catch.record_draw

    async def interrupt(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError("模拟回执中断")

    with monkeypatch.context() as patch:
        patch.setattr(mirror_catch, "record_draw", interrupt)
        with pytest.raises(RuntimeError, match="模拟回执中断"):
            await game.catch(who, mirror_target=key)
    assert not await db.fetch_all("SELECT * FROM mirror_draws")
    assert (await db.fetch_one("SELECT COUNT(*) FROM pig_instances"))[0] == 3
    assert (await game.mirror_catalog(who))[1] == before
    result = await game.catch(who, mirror_target=key)
    draw = result.mirror_draw
    assert draw["rate_bps"] == (15 if key == "clock" else 8)
    assert draw["used_clue"] and draw["left"] == 0 and draw["edition_number"] == 1
    assert result.daily_count == 1 and (await game.catch(who, mirror_target=key)).mirror_draw == draw
    assert MIRRORS[key].clue + " 0" in (await game.mirror_catalog(who))[1]


async def test_trade_protection_and_ownership(hunt):
    from pig_catcher.config.model import CookingSection, EconomySection
    from pig_catcher.domain.errors import AssetStateConflictError
    from pig_catcher.services.economy import EconomyService

    db, game, who = hunt
    draw = (await game.catch(who)).mirror_draw
    selector = f"报时猪#{draw['short_code']}"
    social = SocialService(db, TradingSection(), RankingSection(), clock=game.clock)
    buyer = _identity(user_id="buyer", message_id="buyer")
    await _grant_coins(db, buyer, 1000)
    seller = replace(who, message_id="trade")
    with pytest.raises(AssetStateConflictError, match="收藏"):
        await social.create_trade(seller, buyer, asset_kind=AssetKind.PIG, selector_text=selector, price=120)
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    await economy.set_favorite(
        replace(who, message_id="unlock"), asset_kind="pig", selector_text=selector, favorite=False
    )
    offer = await social.create_trade(seller, buyer, asset_kind=AssetKind.PIG, selector_text=selector, price=120)
    await social.accept_trade(replace(buyer, message_id="accept"), offer.trade.trade_id)
    detail = await game.pig_detail(buyer, selector)
    assert detail.rarity == 6 and detail.media_visible and detail.short_code == draw["short_code"]
    assert detail.edition_number == 1
    for person in (who, buyer):
        page, _ = await game.mirror_catalog(person)
        assert page.collected_count == 1 and page.entries[0].acquired_count == 1
    assert not await db.fetch_all("SELECT * FROM pig_catalog_entries WHERE template_id LIKE 'pig-mirror-%'")
