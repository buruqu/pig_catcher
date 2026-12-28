"""玩家状态、移动端查询和失败收据的跨层检查。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from pathlib import Path

import pytest

from pig_catcher.commands.help import format_help
from pig_catcher.commands.parsers import (
    parse_batch_cook_query,
    parse_catalog_query,
    parse_food_inventory_query,
    parse_inventory_query,
)
from pig_catcher.config import PigCatcherConfig
from pig_catcher.config.model import CatchingSection
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.rendering import RenderDelivery, RenderedImage
from pig_catcher.rendering.adapters import profile_view
from pig_catcher.services.gameplay import GameplayService, format_profile_summary

from .helpers import build_message, create_test_plugin
from .test_release_mechanics_quota import ACTOR, OUTSIDER, PEER
from .test_release_mechanics_quota import game as game


@pytest.mark.parametrize("label", ["六星", "6星", "品质：六星", "品质＝6", "品质:６"])
def test_phone_filters_do_not_change_numeric_page_or_destructive_parser(label):
    assert parse_inventory_query(f"2 {label} 排序：重量") == parse_inventory_query("2 品质=6 排序=重量")
    assert parse_food_inventory_query(label).rarity == parse_catalog_query(label).rarity == 6
    assert parse_inventory_query("6").page == 6
    with pytest.raises(DomainValidationError):
        parse_batch_cook_query(label)
    with pytest.raises(DomainValidationError):
        parse_catalog_query(f"{label} 未收集")


def test_help_search_is_read_only_and_follows_feature_switches():
    assert format_help("/猪猪背包") == format_help("背包")
    assert format_help("重置额度") == format_help("术式")
    assert format_help("抓猪额度") == format_help("抓猪")
    config = PigCatcherConfig.model_validate({"features": {"inventory_enabled": False, "profile_enabled": False}})
    assert "未知帮助主题" in format_help("/猪猪背包", settings=config)
    assert "/抓猪状态" not in format_help(settings=config)
    assert "未知帮助主题" in format_help("猪管发币")


async def test_profile_matches_reset_consume_and_other_group(game, tmp_path):
    gameplay = GameplayService(game.db, CatchingSection(), clock=game.clock)
    await game.economy.eat(ACTOR, "糖醋排骨#TEST0")
    before = await gameplay.profile(ACTOR)
    assert "重置机会 1 次" in format_profile_summary(before)
    assert "19:00" in profile_view(before).next_refresh
    peer = await gameplay.profile(PEER)
    assert not peer.quota_notes
    assert "/猪猪图鉴 奇镜" in peer.mirror_weather
    assert peer.mirror_weather == before.mirror_weather
    assert profile_view(peer).mirror_weather == peer.mirror_weather
    assert peer.mirror_weather in format_profile_summary(peer)
    await game.service.reset_from_quota_chance(data_dir=tmp_path, identity=ACTOR)
    await game.catch(replace(ACTOR, message_id="after-reset"))
    result = await gameplay.profile(ACTOR)
    assert "群美食 9 次" in format_profile_summary(result)
    assert "重置机会" not in format_profile_summary(result)
    assert result.daily_count == 0
    assert "群美食 10 次" in profile_view(await gameplay.profile(PEER)).quota_notes[0]
    assert not (await gameplay.profile(OUTSIDER)).quota_notes


async def test_profile_handler_renders_next_refresh_and_respects_switch(tmp_path: Path):
    plugin, ctx = await create_test_plugin(tmp_path / "on")
    try:
        ok, _, _ = await plugin.handle_profile(stream_id="stream-10001", message=build_message())
        assert ok and len(ctx.send.images) == 1 and "时段额度还剩" in ctx.render.calls[-1][0]
        assert "北京时间" in ctx.render.calls[-1][0]
    finally:
        await plugin.on_unload()
    plugin, ctx = await create_test_plugin(tmp_path / "off", config_updates={"features": {"profile_enabled": False}})
    try:
        ok, _, _ = await plugin.handle_profile(stream_id="stream-10001", message=build_message())
        assert not ok and not ctx.send.images
    finally:
        await plugin.on_unload()


async def test_failed_deliveries_do_not_mix_reasons_or_repeat_uncertain_sends():
    texts = []

    class Gateway:
        async def image(self, image_base64, stream_id):
            if stream_id == "slow":
                await asyncio.Event().wait()
            return False

        async def text(self, text, stream_id):
            texts.append(stream_id)
            return False

    async def render():
        return RenderedImage("x", "image/png", 1, 1, 1)

    sender = RenderDelivery(
        Gateway(), logger=logging.getLogger("test"), fallback_to_text=True, image_send_timeout_ms=100
    )

    async def one(stream):
        assert not await sender.send_image_or_text(stream_id=stream, render=render, fallback_text="receipt")
        await asyncio.sleep(0.15)
        return sender.failure_reason

    slow, failed = await asyncio.gather(one("slow"), one("refused"))
    assert "未补发" in slow and "文字发送失败" in failed
    assert texts == ["refused"]


@pytest.mark.parametrize("value", ["", "ABC123fakeopenid", "qq-official:10001:ABC123fakeopenid"])
async def test_unnamed_player_never_displays_account_or_full_key(tmp_path, value):
    uid = "ABC123fakeopenid"
    plugin, ctx = await create_test_plugin(tmp_path)
    try:
        msg = build_message(platform="qq-official", user_id=uid, display_name=value)
        ok, text, _ = await plugin.handle_profile(stream_id="stream-10001", message=msg)
        assert ok and "未命名群友" in text and uid not in text
        html = ctx.render.calls[-1][0]
        assert "未命名群友" in html and uid not in html
    finally:
        await plugin.on_unload()


async def test_expiry_while_waiting_for_writer_aborts_reset(game, tmp_path):
    from datetime import timedelta

    from .test_release_mechanics_quota import NOW, iso_timestamp

    expiry = NOW + timedelta(seconds=1)
    await game.economy.eat(ACTOR, "糖醋排骨#TEST0")
    async with game.db.transaction() as sql:
        await sql.execute("UPDATE player_food_effects SET expires_at=?", (iso_timestamp(expiry),))
    backed_up = asyncio.Event()
    proceed = asyncio.Event()
    original = game.db.backup_to

    async def backup(path):
        await original(path)
        backed_up.set()
        await proceed.wait()

    game.db.backup_to = backup
    reset = asyncio.create_task(game.service.reset_from_quota_chance(data_dir=tmp_path, identity=ACTOR))
    await asyncio.wait_for(backed_up.wait(), 10)
    async with game.db.transaction():
        proceed.set()
        await asyncio.sleep(0)
        game.clock.now = lambda: expiry
    with pytest.raises(DomainValidationError, match="没有可用"):
        await reset
    assert not await game.db.fetch_all("SELECT * FROM group_food_effects")
    assert not await game.db.fetch_all("SELECT * FROM currency_ledger WHERE amount=1007")
    assert tuple(await game.db.fetch_one("SELECT SUM(consumed_uses) FROM player_food_effects")) == (0,)


async def test_restricted_counter_shows_actual_hard_cap_even_for_dedicated_catch(game, tmp_path):
    from pig_catcher.infrastructure.repositories.restrictions import CATCH_WINDOW_LIMIT, RestrictionRepository
    from pig_catcher.services.gameplay import DailyCatchLimitError

    from .test_release_mechanics_quota import STAMP

    await game.economy.eat(ACTOR, "糖醋排骨#TEST0")
    await game.service.reset_from_quota_chance(data_dir=tmp_path, identity=ACTOR)
    async with game.db.transaction() as sql:
        await RestrictionRepository().upsert_restriction(
            sql,
            restriction_id="trial",
            player_id=PEER.player_id,
            restriction_type=CATCH_WINDOW_LIMIT,
            limit_value=1,
            starts_at=STAMP,
            expires_at=None,
            reason="test",
            source="uat",
            created_by="tester",
            now=STAMP,
        )
    catch = await game.catch(PEER)
    assert catch.quota_exempt_catch and (catch.daily_count, catch.daily_limit) == (1, 1)
    profile = await GameplayService(game.db, CatchingSection(), clock=game.clock).profile(PEER)
    assert (profile.daily_count, profile.daily_limit) == (1, 1)
    with pytest.raises(DailyCatchLimitError):
        await game.catch(replace(PEER, message_id="another"))
    row = await game.db.fetch_one(
        "SELECT COUNT(*), SUM(catch_quota_cost) FROM command_receipts WHERE command_name='pig-catcher.catch'"
    )
    assert tuple(row) == (1, 0)
