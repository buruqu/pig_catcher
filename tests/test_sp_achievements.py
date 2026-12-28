"""SP first-catch outfits, achievement guidance, and existing achievement compatibility."""

import json
import sys
from dataclasses import replace

import pytest

from pig_catcher.commands.context import extract_command_identity
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.infrastructure.repositories import AchievementRepository
from pig_catcher.infrastructure.repositories.receipts import ReceiptRepository
from pig_catcher.rendering.adapters import achievement_overview_view, achievement_page_view, achievement_unlock_view
from pig_catcher.services.achievements import format_achievement_unlocks, grant_sp_achievement

from .helpers import build_message, create_test_plugin
from .test_plugin import _command_kwargs, _install_test_pig


def player(group="10001"):
    stream_id = f"stream-{group}"
    return extract_command_identity(
        stream_id, {"message": build_message(message_id=f"sp-{group}", stream_id=stream_id, group_id=group)}
    )


async def reserve(session, identity, token, band="mygo", *, won=True):
    if won:
        await session.execute(
            "INSERT OR IGNORE INTO sp_band_unlocks(scope_id,player_id,band,acquired_at) VALUES(?,?,?,?)",
            (identity.scope.value, identity.player_id, band, "2026-12-30T06:00:00.000Z"),
        )
    reservation = await ReceiptRepository().reserve(
        session,
        idempotency_key=token,
        scope_id=identity.scope.value,
        player_id=identity.player_id,
        command_name="pig-catcher.catch",
        request_fingerprint=token,
        result_type="pig",
        result_object_id=token,
        result_json=json.dumps({"sp_draw": {"won": won, "band": band}}),
        text_summary="SP",
        now="2026-12-30T06:00:00.000Z",
    )
    return reservation.receipt


async def test_sp_grant_rolls_back_with_catch_and_uses_independent_event(tmp_path, monkeypatch):
    plugin, _ = await create_test_plugin(tmp_path, config_updates={"features": {"achievements_enabled": True}})
    try:
        owner = player()
        await plugin.gameplay_service.profile(owner)
        await _install_test_pig(plugin, tmp_path)
        service = plugin._achievement_service
        original = AchievementRepository.grant_reward

        async def fail_on_last(self, session, **kwargs):
            if kwargs["reward_type"] == "frame":
                raise RuntimeError("last reward failed")
            return await original(self, session, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(AchievementRepository, "grant_reward", fail_on_last)
            with pytest.raises(RuntimeError, match="last reward failed"):
                async with plugin.database.transaction() as session:
                    receipt = await reserve(session, owner, "rollback")
                    await grant_sp_achievement(session, receipt=receipt, band="mygo")
        for table in (
            "command_receipts",
            "achievement_unlocks",
            "achievement_progress",
            "achievement_events",
            "achievement_reward_inventory",
            "sp_band_unlocks",
        ):
            assert not await plugin.database.fetch_one(f"SELECT 1 FROM {table} WHERE player_id=?", (owner.player_id,))

        async def force_win(session, *, scope_id, player_id, now, **kwargs):
            await session.execute(
                "INSERT INTO sp_band_unlocks(scope_id,player_id,band,acquired_at) VALUES(?,?,?,?)",
                (scope_id, player_id, "mygo", now),
            )
            return {"won": True, "band": "mygo", "first": True, "short_code": "SPTEST", "remaining": 4}

        gameplay = plugin.gameplay_service
        monkeypatch.setattr(sys.modules[type(gameplay).__module__], "settle_sp_bonus", force_win)
        receipt = (await gameplay.catch(owner)).receipt
        async with plugin.database.transaction() as session:
            assert not await grant_sp_achievement(session, receipt=receipt, band="mygo")
            with pytest.raises(DomainValidationError):
                await grant_sp_achievement(session, receipt=receipt, band="roselia")
            with pytest.raises(DomainValidationError):
                await grant_sp_achievement(session, receipt=replace(receipt, scope_id="qq:other"), band="mygo")
            miss = await reserve(session, owner, "miss", won=False)
            with pytest.raises(DomainValidationError):
                await grant_sp_achievement(session, receipt=miss, band="mygo")
        await service.process_receipt(receipt)
        assert (await service.detail(owner, "第一次伸手")).unlocked
        pending = await service.pending_unlocks(player_id=owner.player_id, receipt_id=receipt.receipt_id)
        assert pending[0].achievement_id == "sp-mygo"
        assert "/佩戴成就 安可·迷星企鹅" in format_achievement_unlocks(pending)
        assert achievement_unlock_view(owner.display_name, pending).entries[0].next_step == "/佩戴成就 安可·迷星企鹅"
        claimed = await service.claim_notifications(player_id=owner.player_id, receipt_id=receipt.receipt_id)
        assert claimed
        await service.mark_notifications(claimed, sent=True)
        await service.process_receipt(receipt)
        assert not await service.pending_unlocks(player_id=owner.player_id, receipt_id=receipt.receipt_id)
    finally:
        await plugin.on_unload()


async def test_sp_ten_outfits_are_permanent_scoped_and_equippable_without_legacy_backfill(tmp_path):
    plugin, _ = await create_test_plugin(tmp_path, config_updates={"rendering": {"enabled": False}})
    try:
        owner, other = player(), player("10002")
        await plugin.gameplay_service.profile(owner)
        await plugin.gameplay_service.profile(other)
        service = plugin._achievement_service
        async with plugin.database.transaction() as session:
            for band in SP_BANDS:
                assert await grant_sp_achievement(session, receipt=await reserve(session, owner, band, band), band=band)
                assert not await grant_sp_achievement(
                    session, receipt=await reserve(session, owner, f"again-{band}", band), band=band
                )
            profile = await service.repository.profile_row(session, player_id=owner.player_id)
            assert profile["achievement_points"] == 800
            assert profile["unlocked_count"] == 10
            inventory = await service.repository.reward_rows(session, player_id=owner.player_id)
            assert len(inventory) == 30 and all(row["quantity"] == 1 for row in inventory)
            assert not await service.repository.reward_rows(session, player_id=other.player_id)
        with pytest.raises(ValueError, match="本群尚未解锁"):
            await service.equip_cosmetics_by_achievement(other, "安可·迷星企鹅")
        for band, spec in SP_BANDS.items():
            assert await service.equip_cosmetics_by_achievement(owner, spec.achievement) == (
                spec.title,
                spec.badge,
                spec.frame,
            )
            cosmetics = await service.cosmetics_for_player(owner.player_id)
            assert cosmetics.frame_id == f"frame-sp-{band}"
            assert cosmetics.badge_ids == (f"badge-sp-{band}",)
            assert cosmetics.badge_name == spec.badge
            assert cosmetics.title_id == spec.title
        command = await plugin.handle_achievement_equip(
            stream_id=owner.stream_id, **_command_kwargs(build_message(message_id="sp-wear"), arguments="安可·迷星企鹅")
        )
        assert command[0] and "主题背景" in command[1]
        cleared = await plugin.handle_achievement_unequip(
            stream_id=owner.stream_id, **_command_kwargs(build_message(message_id="sp-clear"))
        )
        assert cleared[0]
        cosmetics = await service.cosmetics_for_player(owner.player_id)
        assert not cosmetics.frame_id and not cosmetics.title_id and not any(cosmetics.badge_ids)
        async with plugin.database.transaction() as session:
            assert inventory == await service.repository.reward_rows(session, player_id=owner.player_id)
            assert not await session.fetch_one("SELECT 1 FROM achievement_unlocks WHERE achievement_id NOT LIKE 'sp-%'")
            assert await grant_sp_achievement(session, receipt=await reserve(session, other, "other"), band="mygo")
    finally:
        await plugin.on_unload()


async def test_guidance_wardrobe_and_sp_pages_keep_locked_secrets_and_show_actions(tmp_path):
    plugin, _ = await create_test_plugin(tmp_path, config_updates={"features": {"achievements_enabled": True}})
    try:
        owner = player()
        service = plugin._achievement_service
        guide = await service.page(owner, category="指引", page=1)
        assert 1 <= len(guide.entries) <= 5
        assert all(not entry.unlocked and not entry.hidden and entry.next_step for entry in guide.entries)
        assert guide.entries[0].next_step == "/抓猪"
        assert not (await service.page(owner, category="装扮", page=1)).entries
        locked = achievement_page_view(await service.page(owner, category="隐藏彩蛋", page=1))
        assert all(row.name == "？？？" and not row.next_step and not row.cosmetics for row in locked.entries)
        sp = achievement_page_view(await service.page(owner, category="sp", page=1))
        assert len(sp.entries) == 10
        assert all("/猪猪巡演 自动" in row.next_step and "/抓猪" in row.description for row in sp.entries)
        async with plugin.database.transaction() as session:
            assert await grant_sp_achievement(session, receipt=await reserve(session, owner, "guide"), band="mygo")
            for kind, reward in (("cosmetic", "badge-showcase-3"), ("badge", "kfc-thursday")):
                await service.repository.grant_reward(
                    session, player_id=owner.player_id, reward_type=kind, reward_id=reward, quantity=1, now="2026-12-30"
                )
            for slot, badge in ((1, "kfc-thursday"), (2, "badge-sp-mygo")):
                await service.repository.update_badge_slot(
                    session, player_id=owner.player_id, slot=slot, badge_id=badge, now="2026-12-30"
                )
        summary = achievement_overview_view(await service.overview(owner))
        assert (summary.unlocked_count, summary.total_count, summary.completion_percent) == (0, 131, 0)
        assert (summary.sp_unlocked_count, summary.sp_total_count) == (1, 10)
        wardrobe = achievement_page_view(await service.page(owner, category="装扮", page=1))
        assert [row.next_step for row in wardrobe.entries] == ["/佩戴成就 安可·迷星企鹅"]
        await service.equip_cosmetics_by_achievement(owner, "安可·迷星企鹅")
        worn = await service.cosmetics_for_player(owner.player_id)
        assert worn.badge_ids == ("kfc-thursday", "badge-sp-mygo", "")
        assert worn.frame_id == "frame-sp-mygo"
    finally:
        await plugin.on_unload()
