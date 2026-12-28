"""报时猪与爱丽丝猪套装：首获、老玩家、交易和重试。"""

from dataclasses import replace
from datetime import timedelta

import pytest

from pig_catcher.config.model import CookingSection, EconomySection, RankingSection, TradingSection
from pig_catcher.domain.achievements import CLOCK_ACHIEVEMENT
from pig_catcher.domain.enums import AssetKind
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.domain.mirror_outfits import MIRROR_SETS
from pig_catcher.domain.mirrors import MIRRORS
from pig_catcher.infrastructure.repositories import AchievementRepository
from pig_catcher.services import achievements
from pig_catcher.services.achievements import AchievementService, format_achievement_unlocks
from pig_catcher.services.economy import EconomyService
from pig_catcher.services.gameplay import format_pig_detail_summary
from pig_catcher.services.social import SocialService

from .test_admin_sp_service import _count, _service
from .test_gameplay import _identity
from .test_mini_mirror_gameplay import START
from .test_mini_mirror_gameplay import mini_game as mini_game
from .test_mirror_catch import hunt as hunt
from .test_social import _grant_coins


async def test_clock_first_catch_rewards_and_tutorial_once(hunt):
    db, game, owner = hunt
    service = AchievementService(db, clock=game.clock)
    first = await game.catch(owner)
    assert first.mirror_draw["first"] and not (await game.catch(owner)).receipt_created
    second = await game.catch(replace(owner, message_id="another"))
    assert not second.mirror_draw["first"]
    for hint in ("/展示猪猪 报时猪#00000001", "/佩戴成就 报时猪", "/主题背景 舞台"):
        assert hint in first.receipt.text_summary
    pending = await service.pending_unlocks(player_id=owner.player_id, receipt_id=first.receipt.receipt_id)
    assert [e.achievement_id for e in pending] == ["mirror-clock"]
    assert MIRROR_SETS["clock"].theme in format_achievement_unlocks(pending)
    assert not await service.pending_unlocks(player_id=owner.player_id, receipt_id=second.receipt.receipt_id)
    async with db.transaction() as session:
        assert not await achievements.grant_clock_achievement(session, receipt=first.receipt)
        for changes in ({"scope_id": "qq:other"}, {"player_id": "another"}, {"receipt_id": "fake"}):
            with pytest.raises(DomainValidationError):
                await achievements.grant_clock_achievement(session, receipt=replace(first.receipt, **changes))
    assert (await db.fetch_one("SELECT achievement_points FROM achievement_profiles"))[0] == CLOCK_ACHIEVEMENT.points
    with pytest.raises(DomainValidationError, match="猪猪百科 报时猪"):
        await service.equip_cosmetics_by_achievement(_identity(group_id="other"), "报时猪")
    assert await _count(db, "achievement_unlocks") == 1
    assert await _count(db, "achievement_reward_inventory") == 3


async def test_clock_alice_and_sp_share_one_catch_without_hiding_rewards(mini_game, monkeypatch):
    db, game, owner = mini_game
    game.clock.value = START + timedelta(minutes=47)
    await game.sp_catalog(owner)
    async with db.transaction() as session:
        await session.execute(
            """INSERT INTO tour_runs(run_id,player_id,scope_id,definition_version,plans_json,
            random_seed,initial_roster_json,started_ms,stage_count) VALUES('run',?,?,1,'[]','s','{}',1,3)""",
            (owner.player_id, owner.scope.value),
        )
        await session.execute(
            """INSERT INTO sp_tour_batches(run_id,scope_id,player_id,band,rate_bps,granted,remaining)
            VALUES('run',?,?,'mygo',50,5,5)""",
            (owner.scope.value, owner.player_id),
        )
    for module in ("gameplay", "mirror_catch", "sp_tour"):
        monkeypatch.setattr(f"pig_catcher.services.{module}.randbelow", lambda n: 0)
    result = await game.catch(owner)
    assert result.alice_dessert and result.sp_draw["won"] and result.mirror_draw["won"]
    assert not (await game.catch(owner)).receipt_created
    service = AchievementService(db, clock=game.clock)
    pending = await service.pending_unlocks(player_id=owner.player_id, receipt_id=result.receipt.receipt_id)
    assert {row.achievement_id for row in pending} == {"mirror-clock", "mirror-alice", "sp-mygo"}
    assert await _count(db, "achievement_reward_inventory") == 9
    assert await _count(db, "command_receipts") == 1
    for name in ("爱丽丝猪", "报时猪"):
        assert f"/展示猪猪 {name}#00000001" in result.receipt.text_summary
        assert f"/佩戴成就 {name}" in result.receipt.text_summary


async def test_grant_all_only_two_sets_switch_without_duplicates(hunt):
    db, game, owner = hunt
    service = AchievementService(db, clock=game.clock)
    admin = _service(db, game)
    actor = _identity(user_id="admin")
    await game.mirror_catalog(owner)
    opts = dict(target_user_id=owner.user_id, keys=tuple(MIRRORS))
    result = await admin.grant_mirror(actor, **opts)
    assert "藏品美食" in result.receipt.text_summary and "/佩戴成就 爱丽丝猪" in result.receipt.text_summary
    assert "/佩戴成就 报时猪" in result.receipt.text_summary
    assert not (await admin.grant_mirror(actor, **opts)).receipt_created
    await admin.grant_mirror(replace(actor, message_id="another"), **opts)
    assert not (await game.catch(owner)).mirror_draw["first"]
    assert await _count(db, "achievement_unlocks") == 2
    assert await _count(db, "achievement_reward_inventory") == 6
    assert await _count(db, "food_instances") == 1
    assert not await service.claim_backfill_summary(player_id=owner.player_id)
    assert not await service.notification_players(scope_id=owner.scope.value, receipt_id=result.receipt.receipt_id)
    for key in ("alice", "clock"):
        outfit = MIRROR_SETS[key]
        for name in (outfit.pig, outfit.achievement, outfit.pig[:-1]):
            assert service.is_mirror_outfit(name)
            assert service.is_alice_outfit(name) == (key == "alice")
            assert await service.equip_cosmetics_by_achievement(owner, name) == (
                outfit.title, outfit.badge, outfit.frame
            )
        worn = await service.cosmetics_for_player(owner.player_id)
        assert (worn.title_id, worn.frame_id, worn.badge_ids) == (
            outfit.title, f"frame-mirror-{key}", (f"badge-mirror-{key}",)
        )
    assert not any(service.is_mirror_outfit(name) for name in ("雾芽猪", "雷晶猪"))
    entry = await service.detail(owner, "爱丽丝猪")
    assert "猪管" in entry.description and "藏品美食" in entry.description
    overview = await service.overview(owner)
    assert (overview.mirror_unlocked_count, overview.mirror_total_count, overview.total_count) == (2, 2, 131)


@pytest.mark.parametrize("admin_source", [False, True])
async def test_upgrade_awards_original_receiver_not_trader_or_operator(hunt, monkeypatch, admin_source):
    db, game, owner = hunt
    actor = _identity(user_id="admin")
    admin = _service(db, game)
    service = AchievementService(db, clock=game.clock)
    await game.mirror_catalog(owner)

    async def before_clock_achievements(*args, **kwargs):
        return True

    with monkeypatch.context() as patch:
        patch.setattr(achievements, "grant_clock_achievement", before_clock_achievements)
        if admin_source:
            original = await admin.grant_mirror(actor, target_user_id=owner.user_id, keys=("clock",))
        else:
            original = await game.catch(owner)
        game.clock.value += timedelta(seconds=1)
        await game.catch(replace(owner, message_id="later"))
    await admin.grant_mirror(replace(actor, message_id="alice"), target_user_id=owner.user_id, keys=("alice",))
    await service.equip_cosmetics_by_achievement(owner, "爱丽丝猪")
    before = await service.cosmetics_for_player(owner.player_id)
    selector = "报时猪#00000001"
    buyer = _identity(user_id="buyer", message_id="buyer")
    await _grant_coins(db, buyer, 1000)
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    await economy.set_favorite(
        replace(owner, message_id="unlock"), asset_kind="pig", selector_text=selector, favorite=False
    )
    social = SocialService(db, TradingSection(), RankingSection(), clock=game.clock)
    offer = await social.create_trade(
        replace(owner, message_id="sell"), buyer, asset_kind=AssetKind.PIG, selector_text=selector, price=120
    )
    await social.accept_trade(replace(buyer, message_id="accept"), offer.trade.trade_id)
    tables = ("pig_instances", "food_instances", "command_receipts", "mirror_draws", "admin_mirror_grants")
    counts = [await _count(db, table) for table in tables]
    await service.initialize()
    await AchievementService(db, clock=game.clock).initialize()
    assert counts == [await _count(db, table) for table in tables]
    assert before == await service.cosmetics_for_player(owner.player_id)
    rows = await db.fetch_all(
        "SELECT player_id,source_receipt_id,notification_status FROM achievement_unlocks "
        "WHERE achievement_id='mirror-clock'"
    )
    assert [tuple(r) for r in rows] == [(owner.player_id, original.receipt.receipt_id, "summary")]
    assert not await service.claim_backfill_summary(player_id=owner.player_id)
    assert await _count(db, "achievement_reward_inventory") == 6
    assert not await db.fetch_all("PRAGMA foreign_key_check")
    detail = format_pig_detail_summary(await game.pig_detail(buyer, selector))
    assert "/展示猪猪 报时猪#00000001" in detail and "解锁后 /佩戴成就 报时猪" in detail
    for other in (buyer, actor):
        with pytest.raises(DomainValidationError, match="尚未解锁"):
            await service.equip_cosmetics_by_achievement(other, "报时猪")
    assert await service.equip_cosmetics_by_achievement(owner, "报时猪")


@pytest.mark.parametrize("admin_source", [False, True])
async def test_clock_frame_failure_rolls_back_the_whole_grant(hunt, monkeypatch, admin_source):
    db, game, owner = hunt
    await game.mirror_catalog(owner)
    original = AchievementRepository.grant_reward

    async def reject_frame(self, session, **kwargs):
        if kwargs["reward_id"] == "frame-mirror-clock":
            raise RuntimeError("clock frame failed")
        await original(self, session, **kwargs)

    monkeypatch.setattr(AchievementRepository, "grant_reward", reject_frame)
    with pytest.raises(RuntimeError, match="clock frame failed"):
        if admin_source:
            await _service(db, game).grant_mirror(
                _identity(user_id="admin"), target_user_id=owner.user_id, keys=tuple(MIRRORS)
            )
        else:
            await game.catch(owner)
    for table in ("pig_instances", "achievement_reward_inventory", "achievement_unlocks", "achievement_events",
                  "food_instances", "mirror_draws", "admin_mirror_grants", "command_receipts", "audit_events"):
        assert not await _count(db, table)
