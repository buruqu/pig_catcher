"""展示设置当条回执的静态配图、旧消息重试和发送降级。"""

import re
from base64 import b64decode
from dataclasses import replace
from io import BytesIO

from PIL import Image

from pig_catcher.config.model import RankingSection, TradingSection
from pig_catcher.domain.enums import AssetKind
from pig_catcher.rendering.adapters import exhibit_media_path
from pig_catcher.services.mirror_catch import mirror_art
from pig_catcher.services.social import SocialService

from .helpers import build_message, create_test_plugin
from .test_admin_sp_command import host as host
from .test_admin_sp_command import send
from .test_gameplay import _identity
from .test_mirror_catch import hunt as hunt
from .test_plugin import _command_kwargs, _install_test_pig


async def _issue(plugin, args, mid, player="20001"):
    command = f"/设置展示 {args}"
    matches = [
        (component["metadata"]["handler_name"], match)
        for component in plugin.get_components()
        if component["type"] == "COMMAND"
        and (match := re.fullmatch(component["metadata"]["command_pattern"], command))
    ]
    ((handler, match),) = matches
    assert handler == "handle_showcase"
    ok, text, _ = await getattr(plugin, handler)(
        stream_id="stream-10001", matched_groups=match.groupdict(), raw_message=command,
        message=build_message(user_id=player, message_id=mid),
    )
    assert ok, text
    return text


def _receipt(ctx):
    # 首次设置展示时成就系统还会独立公示一次解锁，不能把成就当成设置回执。
    html, options = next(row for row in reversed(ctx.render.calls) if 'class="game-sheet economy-receipt"' in row[0])
    assert not options["allow_network"]
    return html


def _image(ctx):
    html = _receipt(ctx)
    data, = re.findall(r'class="display-portrait"[^>]*src="data:image/webp;base64,([^"]+)"', html)
    with Image.open(BytesIO(b64decode(data))) as image:
        assert image.n_frames == 1 and max(image.size) <= 512
        return image.convert("RGB")


async def test_showcase_receipt_static_once_and_safe_missing_image(tmp_path):
    plugin, ctx = await create_test_plugin(tmp_path, config_updates={"catching": {"cooldown_seconds": 0}})
    try:
        await _install_test_pig(plugin, tmp_path, animated=True, include_food=True)
        for mid in ("first", "second"):
            await plugin.handle_catch(stream_id="stream-10001", **_command_kwargs(build_message(message_id=mid)))
        rows = await plugin.database.fetch_all("SELECT display_name_snapshot||'#'||short_code FROM pig_instances")
        await plugin.handle_cook(
            stream_id="stream-10001", **_command_kwargs(build_message(message_id="cook"), selector=rows[0][0])
        )
        food = (await plugin.database.fetch_one("SELECT display_name_snapshot||'#'||short_code FROM food_instances"))[0]
        before = len(ctx.send.images)
        pig_args = "猪猪 " + rows[1][0]
        assert rows[1][0] in await _issue(plugin, pig_args, "pick")
        r, g, b = _image(ctx).getpixel((10, 10))
        assert g > r and g > b
        calls = len(ctx.render.calls)
        assert "不重复公示" in await _issue(plugin, pig_args, "pick")
        assert len(ctx.render.calls) == calls and len(ctx.send.images) == before + 1
        assert food in await _issue(plugin, "美食 " + food, "plate")
        assert _image(ctx).getpixel((10, 10)) != (r, g, b)
        path = (await plugin.database.fetch_one("SELECT image_relpath FROM pig_templates"))[0]
        (tmp_path / path).write_bytes(b"damaged")
        assert rows[1][0] in await _issue(plugin, pig_args, "broken")
        html = ctx.render.calls[-1][0]
        assert "暂无配图" in html and 'class="display-portrait"' not in html
        assert "已取消" in await _issue(plugin, "猪猪 取消", "clear")
        assert 'class="display-portrait"' not in ctx.render.calls[-1][0]
        assert len(ctx.send.images) == before + 4 and not ctx.send.texts
        ctx.render.error = RuntimeError("测试渲染失败")
        summary = await _issue(plugin, "美食 " + food, "fallback")
        assert ctx.send.texts == [("stream-10001", summary)] and food in summary
        assert "不重复公示" in await _issue(plugin, "美食 " + food, "fallback")
        assert len(ctx.send.texts) == 1 and len(ctx.send.images) == before + 4
    finally:
        await plugin.on_unload()


async def test_showcase_receipt_rechecks_instance_and_owner(hunt, tmp_path):
    db, game, who = hunt
    social = SocialService(db, TradingSection(), RankingSection(), clock=game.clock)
    first = (await game.catch(who)).mirror_draw
    second = (await game.catch(replace(who, message_id="second"))).mirror_draw
    assert first["short_code"] != second["short_code"]
    result = await social.set_showcase(
        replace(who, message_id="one"), asset_kind=AssetKind.PIG, selector_text="报时猪#00000001", clear=False,
    )
    exhibit = await social.showcase_receipt_exhibit(who, result)
    assert exhibit_media_path(tmp_path / "data", "pig", exhibit) == mirror_art("pig-mirror-clock")
    assert not await social.showcase_receipt_exhibit(replace(who, user_id="other"), result)
    assert not await social.showcase_receipt_exhibit(_identity(group_id="999"), result)
    assert not await social.showcase_receipt_exhibit(who, replace(result, asset=replace(result.asset, edition_code="")))
    current = await social.set_showcase(
        replace(who, message_id="two"), asset_kind=AssetKind.PIG, selector_text="报时猪#00000002", clear=False,
    )
    assert not await social.showcase_receipt_exhibit(who, result)
    assert (await social.showcase_receipt_exhibit(who, current)).edition_code == "00000002"
    other = replace(who, user_id="other")
    await game.profile(other)
    async with db.transaction() as session:
        await session.execute(
            "UPDATE pig_instances SET owner_player_id=? WHERE pig_instance_id=?",
            (other.player_id, current.asset.instance_id),
        )
    assert not await social.showcase_receipt_exhibit(who, current)


async def test_sp_short_name_and_dessert_get_distinct_receipts(host, monkeypatch):
    plugin, ctx = host
    assert (await send(plugin, "/猪管发SP 自己 绯红落日猪", "give"))[0]
    pig = await plugin.gameplay_service.pig_detail(_identity(group_id="10001", user_id="admin"), "落日")
    monkeypatch.setattr(plugin.settings.rendering, "enabled", True)
    assert pig.selector in await _issue(plugin, "猪猪 落日", "sunset", player="admin")
    portrait = _image(ctx)
    html = _receipt(ctx)
    assert pig.short_code not in html and "收藏号 00000001" in html and pig.display_name in html
    dessert = (await plugin.database.fetch_one("SELECT display_name_snapshot FROM food_instances"))[0]
    assert dessert in await _issue(plugin, "美食 " + dessert, "cake", player="admin")
    assert portrait.tobytes() != _image(ctx).tobytes()
