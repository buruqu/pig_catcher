"""主题背景指令从路由到已保存的档案和实际模板，均使用临时玩家。"""

from __future__ import annotations

import re

import pytest

from pig_catcher.commands.help import format_help
from pig_catcher.services.achievements import grant_sp_achievement
from tools.verify_release_commands import exports

from .helpers import build_message, create_test_plugin
from .test_plugin import _command_kwargs
from .test_sp_achievements import player, reserve


async def theme(plugin, message_id, text, **kw):
    meta = exports()[0]["pig_catcher_theme"]
    match = re.fullmatch(meta["command_pattern"], text)
    assert match
    message = build_message(message_id=message_id, **kw)
    return await getattr(plugin, meta["handler_name"])(
        stream_id=message["session_id"], **_command_kwargs(message, **match.groupdict())
    )


def test_only_explicit_theme_commands_and_help():
    route = re.compile(exports()[0]["pig_catcher_theme"]["command_pattern"])
    assert not any(
        route.search(text) for text in ("主题背景", "聊聊/主题背景", "/主题背景音乐", "/主题背景 经典\n下一行")
    )
    for key in ("主题背景", "/主题背景", "背景", "装扮"):
        assert "/主题背景 自动" in format_help(key)


async def test_background_changes_profile_and_bag_without_switching_owned_items(tmp_path):
    settings = {"features": {"achievements_enabled": True, "tour_enabled": True}}
    plugin, ctx = await create_test_plugin(tmp_path, config_updates=settings)
    owner = player()
    try:
        assert (await theme(plugin, "initial", "/主题背景"))[0]
        assert "示例" in ctx.render.calls[-1][0]
        assert not await plugin.database.fetch_one(
            "SELECT 1 FROM command_receipts WHERE command_name='pig-catcher.theme'"
        )
        await plugin.gameplay_service.profile(owner)
        async with plugin.database.transaction() as session:
            claim = await reserve(session, owner, "sp-won")
            assert await grant_sp_achievement(session, receipt=claim, band="mygo")
        service = plugin._achievement_service
        await service.equip_cosmetics_by_achievement(owner, "安可·迷星企鹅")
        original = await service.cosmetics_for_player(owner.player_id)
        assert original.theme_mode == "stage"
        for index, (label, mode) in enumerate((("经典", "classic"), ("舞台", "stage"), ("自动", "auto"))):
            result = await theme(plugin, f"mode-{index}", f"/主题背景 {label}")
            assert result[0] and label in result[1]
            html = ctx.render.calls[-1][0]
            assert f'data-theme-mode="{mode}"' in html and "示例" not in html
            assert result[2] == 2
            for handler, expected in (
                (plugin.handle_profile, "stage" if mode == "auto" else mode),
                (plugin.handle_inventory, "classic" if mode == "auto" else mode),
            ):
                message = build_message(message_id=f"{index}-{handler.__name__}")
                status = await handler(stream_id=owner.stream_id, **_command_kwargs(message))
                assert status[0]
                assert f'class="cosmetic-{expected}" data-stage-set="mygo"' in ctx.render.calls[-1][0]
        sent = len(ctx.send.images)
        assert (await theme(plugin, "mode-0", "/主题背景 经典"))[2] == 0
        assert len(ctx.send.images) == sent
        assert not (await theme(plugin, "bad", "/主题背景 经典 舞台"))[0]
        assert (await service.cosmetics_for_player(owner.player_id)).theme_mode == "auto"
        assert (
            await plugin.database.fetch_one(
                "SELECT COUNT(*) FROM command_receipts WHERE command_name='pig-catcher.theme' AND send_status='sent'"
            )
        )[0] == 3
    finally:
        await plugin.on_unload()

    plugin, ctx = await create_test_plugin(tmp_path, config_updates=settings)
    try:
        service = plugin._achievement_service
        current = await service.cosmetics_for_player(owner.player_id)
        assert current.theme_mode == "auto"
        assert (current.title_id, current.frame_id, current.badge_ids) == (
            original.title_id,
            original.frame_id,
            original.badge_ids,
        )
        await service.clear_equipped_cosmetics(owner)
        assert (await service.cosmetics_for_player(owner.player_id)).theme_mode == "auto"
        await service.equip_cosmetics_by_achievement(owner, "安可·迷星企鹅")
        assert current == await service.cosmetics_for_player(owner.player_id)
    finally:
        await plugin.on_unload()


@pytest.mark.parametrize("disabled", [True, False])
async def test_theme_gate_and_fallback(tmp_path, disabled):
    plugin, ctx = await create_test_plugin(tmp_path, config_updates={"features": {"tour_enabled": not disabled}})
    try:
        ctx.render.error = RuntimeError("offline")
        ok, text, _ = await theme(plugin, "choice", "/主题背景 经典")
        assert ok is not disabled and not ctx.send.images and len(ctx.send.texts) == 1
        row = await plugin.database.fetch_one("SELECT result_object_id FROM command_receipts WHERE result_type='theme'")
        if disabled:
            assert row is None and "关闭" in text
        else:
            assert row[0] == "classic" and "经典" in text
    finally:
        await plugin.on_unload()
