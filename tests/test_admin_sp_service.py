"""管理员定向发放 SP 的事务、凭证与普通邂逅互操作。"""

import asyncio
import json
import sqlite3
from dataclasses import replace

import pytest

from pig_catcher.domain.errors import DomainValidationError, MissingMessageIdError, ReceiptConflictError
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.sp_desserts import SP_DESSERTS
from pig_catcher.services.achievements import AchievementService
from pig_catcher.services.administration import AdministrationService
from tests.test_gameplay import _identity
from tests.test_sp_catch import encounter as encounter

ALL = tuple(SP_BANDS)


def _service(db, game):
    return AdministrationService(db, refresh_hours=(0,), timezone_name="Asia/Shanghai", clock=game.clock)


async def _count(db, table):
    return (await db.fetch_one(f"SELECT count(*) FROM {table}"))[0]


async def test_grant_to_another_is_atomic_scoped_and_replay_safe(encounter, tmp_path):
    db, game, target = encounter
    actor = _identity(user_id="admin", display_name="管理员")
    service = _service(db, game)
    opts = dict(target_user_id=target.user_id, bands=("mygo",))
    first, replay = await asyncio.gather(service.grant_sp(actor, **opts), service.grant_sp(actor, **opts))
    assert first.receipt_created != replay.receipt_created and first.receipt == replay.receipt
    receipt = first.receipt
    detail = json.loads(receipt.result_json)
    assert receipt.player_id == actor.player_id and receipt.command_name == "pig-catcher.admin-grant-sp"
    assert receipt.result_type == "admin-sp-grant" and receipt.result_object_id == detail["audit_event_id"]
    assert detail["target_player_id"] == target.player_id and detail["target_display_name"] == target.display_name
    (grant,) = detail["grants"]
    assert grant["band"] == "mygo" and grant["first"] is True
    assert grant["dessert"]["name"] == SP_DESSERTS["mygo"].name
    assert grant["short_code"] not in receipt.text_summary
    assert f"收藏号 {grant['edition_number']:08d}" in receipt.text_summary
    assert grant["dessert"]["short_code"] in receipt.text_summary
    assert (await db.fetch_one("SELECT catch_quota_cost FROM command_receipts"))[0] == 0
    assert (await db.fetch_one("SELECT remaining FROM sp_tour_batches"))[0] == 5
    assert not await _count(db, "sp_tour_draws")
    assert (await db.fetch_one("SELECT experience+coin_balance FROM players WHERE player_id=?", (target.player_id,)))[
        0
    ] == 0
    assert tuple(await db.fetch_one("SELECT actor_user_id,object_id,detail_json FROM audit_events")) == (
        actor.user_id,
        target.player_id,
        receipt.result_json,
    )
    pig = await db.fetch_one("SELECT * FROM pig_instances")
    assert pig["owner_player_id"] == target.player_id and pig["rarity"] == 6 and pig["is_favorite"]
    assert pig["display_name_snapshot"] == SP_BANDS["mygo"].pig_name
    assert "sp_draw" not in json.loads(pig["random_snapshot_json"])
    assert (await game.sp_catalog(target))[0].collected_count == 1
    assert (await game.sp_catalog(actor))[0].collected_count == 0
    assert not (await game.catalog(target, rarity=None, undiscovered_only=False)).collected_count
    achievements = AchievementService(db)
    assert not await achievements.notification_players(scope_id=receipt.scope_id, receipt_id=receipt.receipt_id)
    assert await achievements.claim_backfill_summary(player_id=target.player_id) is None
    await achievements.equip_cosmetics_by_achievement(target, SP_BANDS["mygo"].achievement)
    outfit = await achievements.cosmetics_for_player(target.player_id)
    assert outfit.title_id == SP_BANDS["mygo"].title and outfit.frame_id == "frame-sp-mygo"
    assert "badge-sp-mygo" in outfit.badge_ids
    assert (
        await db.fetch_one("SELECT achievement_points FROM achievement_profiles WHERE player_id=?", (target.player_id,))
    )[0] == 80
    assert not (await service.grant_sp(actor, data_dir=tmp_path / "missing", **opts)).receipt_created
    for other in (dict(opts, bands=("hhw",)), dict(opts, target_user_id=actor.user_id)):
        with pytest.raises(ReceiptConflictError):
            await service.grant_sp(actor, **other)
    assert not await db.fetch_all("PRAGMA foreign_key_check")


@pytest.mark.parametrize("ordinary_first", [True, False])
async def test_natural_and_admin_hits_share_first_but_not_chances(encounter, ordinary_first):
    db, game, player = encounter
    service = _service(db, game)

    async def admin(message):
        result = await service.grant_sp(
            replace(player, message_id=message), target_user_id=player.user_id, bands=("mygo",)
        )
        return json.loads(result.receipt.result_json)["grants"][0]

    if ordinary_first:
        one, two = (await game.catch(player)).sp_draw, await admin("grant")
    else:
        one, two = await admin("grant"), (await game.catch(player)).sp_draw
    three = await admin("repeat-grant")
    assert one["first"] and not two["first"] and not three["first"]
    assert one["dessert"] and not two.get("dessert") and not three.get("dessert")
    assert len({g["short_code"] for g in (one, two, three)}) == 3
    assert (await db.fetch_one("SELECT remaining FROM sp_tour_batches"))[0] == 4
    assert await _count(db, "sp_tour_draws") == 1 and await _count(db, "sp_admin_grants") == 2
    assert (
        await _count(db, "sp_band_unlocks")
        == await _count(db, "achievement_unlocks")
        == await _count(db, "food_instances")
        == 1
    )
    gallery, _ = await game.sp_catalog(player)
    assert [e.acquired_count for e in gallery.entries if e.discovered] == [3]


async def test_mixed_full_set_preserves_previous_unlock_and_has_one_receipt(encounter):
    db, game, player = encounter
    await game.catch(player)
    service = _service(db, game)
    actor = _identity(user_id="admin")
    result = await service.grant_sp(actor, target_user_id=player.user_id, bands=tuple(reversed(ALL)))
    replay = await service.grant_sp(actor, target_user_id=player.user_id, bands=ALL)
    assert not replay.receipt_created and replay.receipt == result.receipt
    grants = json.loads(result.receipt.result_json)["grants"]
    assert [g["band"] for g in grants] == list(ALL)
    assert {g["band"] for g in grants if g["first"] and g.get("dessert")} == set(ALL) - {"mygo"}
    assert await _count(db, "sp_admin_grants") == await _count(db, "sp_band_unlocks") == 10
    assert await _count(db, "achievement_unlocks") == await _count(db, "sp_dessert_grants") == 10
    assert await _count(db, "food_instances") == 10
    assert await _count(db, "audit_events") == 1 and await _count(db, "command_receipts") == 2
    assert (
        await db.fetch_one("SELECT achievement_points FROM achievement_profiles WHERE player_id=?", (player.player_id,))
    )[0] == 800
    gallery, _ = await game.sp_catalog(player)
    assert gallery.collected_count == 10 and sum(e.acquired_count for e in gallery.entries) == 11
    assert not await db.fetch_all("PRAGMA foreign_key_check")


async def test_invalid_bands_cross_scope_missing_data_refuse_whole_batch(encounter, tmp_path, monkeypatch):
    db, game, player = encounter
    actor = _identity(user_id="admin")
    service = _service(db, game)
    await game.sp_catalog(_identity(group_id="outside", user_id="remote"))
    for bands in ((), ("other",), ("poppin", "poppin"), ALL[:-1], ("mygo",) * 10, ALL + ("mygo",)):
        with pytest.raises(DomainValidationError):
            await service.grant_sp(actor, target_user_id=player.user_id, bands=bands)
    for unknown in ("remote", "qq:outside:remote", "other:200", ""):
        with pytest.raises(DomainValidationError):
            await service.grant_sp(actor, target_user_id=unknown, bands=ALL)
    with pytest.raises(MissingMessageIdError):
        await service.grant_sp(replace(actor, message_id=""), target_user_id=player.user_id, bands=ALL)
    with pytest.raises(DomainValidationError, match="素材"):
        await service.grant_sp(actor, target_user_id=player.user_id, bands=ALL, data_dir=tmp_path / "not_found")
    with monkeypatch.context() as patch:
        patch.setattr("pig_catcher.rendering.sp_stage.ART_ROOT", tmp_path / "missing")
        with pytest.raises(DomainValidationError, match="素材"):
            await service.grant_sp(actor, target_user_id=player.user_id, bands=ALL)
    async with db.transaction() as session:
        await session.execute(
            "UPDATE pig_templates SET enabled=0 WHERE template_id=?", (SP_BANDS[ALL[-1]].template_id,)
        )
    with pytest.raises(DomainValidationError, match="素材"):
        await service.grant_sp(actor, target_user_id=player.user_id, bands=ALL)
    assert not await _count(db, "pig_instances") and not await _count(db, "audit_events")
    assert not await _count(db, "command_receipts") and not await _count(db, "sp_band_unlocks")


async def test_last_achievement_failure_rolls_back_all_and_message_can_retry_for_self(encounter):
    db, game, _ = encounter
    actor = _identity(user_id="admin-first-message")
    service = _service(db, game)
    async with db.transaction() as session:
        await session.execute("""CREATE TRIGGER fail_last BEFORE INSERT ON achievement_unlocks
            WHEN NEW.achievement_id='sp-yumemita' BEGIN SELECT RAISE(ABORT,'模拟套装失败'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="模拟套装失败"):
        await service.grant_sp(actor, target_user_id=actor.user_id, bands=ALL)
    for table in (
        "sp_admin_grants",
        "sp_dessert_grants",
        "sp_band_unlocks",
        "pig_instances",
        "food_instances",
        "achievement_unlocks",
        "achievement_events",
        "achievement_reward_inventory",
        "command_receipts",
        "audit_events",
    ):
        assert not await _count(db, table)
    assert not await db.fetch_one("SELECT 1 FROM players WHERE player_id=?", (actor.player_id,))
    async with db.transaction() as session:
        await session.execute("DROP TRIGGER fail_last")
    result = await service.grant_sp(actor, target_user_id=actor.user_id, bands=ALL)
    assert result.receipt_created and await _count(db, "sp_admin_grants") == 10
    assert await _count(db, "achievement_unlocks") == await _count(db, "food_instances") == 10
    assert not await db.fetch_all("PRAGMA foreign_key_check")
    async with db.transaction() as session:
        for statement in ("DELETE FROM sp_admin_grants", "UPDATE sp_admin_grants SET is_first=0"):
            with pytest.raises(sqlite3.IntegrityError, match="不可改写"):
                await session.execute(statement)
        with pytest.raises(sqlite3.IntegrityError, match="归属不符"):
            await session.execute(
                "INSERT INTO sp_admin_grants SELECT pig_instance_id,receipt_id,scope_id,?,band,is_first "
                "FROM sp_admin_grants LIMIT 1",
                ("another",),
            )
