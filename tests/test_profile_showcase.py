"""展示柜必须跟随当前持有者和当前授权，图片失败只影响对应卡位。"""

from base64 import b64decode
from dataclasses import replace
from io import BytesIO

from PIL import Image

from pig_catcher.config.model import CatchingSection, RankingSection, TradingSection
from pig_catcher.domain.dispatch_views import DispatchView
from pig_catcher.domain.enums import AssetKind
from pig_catcher.rendering.adapters import food_card_view, profile_media_paths
from pig_catcher.rendering.sp_stage import stage_asset
from pig_catcher.services.economy import format_food_detail_summary
from pig_catcher.services.gameplay import GameplayService
from pig_catcher.services.mirror_catch import mirror_art
from pig_catcher.services.social import SocialService

from .helpers import build_message, create_test_plugin
from .test_admin_sp_command import host as host
from .test_admin_sp_command import send
from .test_economy import _insert_food
from .test_gameplay import SequenceRandom, _catch_rolls, _database_with_catalog, _food_entry, _identity, _pig_entry
from .test_mirror_catch import hunt as hunt
from .test_plugin import _command_kwargs, _install_test_pig


async def _show(plugin, kind, selector, mid, *, player="20001"):
    result = await plugin.handle_showcase(
        stream_id="stream-10001",
        **_command_kwargs(build_message(message_id=mid, user_id=player), arguments=f"{kind} {selector}"),
    )
    assert result[0], result[1]


async def test_profile_render_uses_real_showcase_choices_and_static_preview(tmp_path, monkeypatch):
    plugin, ctx = await create_test_plugin(tmp_path, config_updates={"catching": {"cooldown_seconds": 0}})
    try:
        await _install_test_pig(plugin, tmp_path, animated=True, include_food=True)
        for mid in ("catch1", "catch2"):
            await plugin.handle_catch(stream_id="stream-10001", **_command_kwargs(build_message(message_id=mid)))
        rows = await plugin.database.fetch_all("SELECT display_name_snapshot||'#'||short_code FROM pig_instances")
        assert len(rows) == 2
        await plugin.handle_cook(
            stream_id="stream-10001", **_command_kwargs(build_message(message_id="cook"), selector=rows[0][0])
        )
        dish = (await plugin.database.fetch_one("SELECT display_name_snapshot||'#'||short_code FROM food_instances"))[0]
        await _show(plugin, "猪猪", rows[1][0], "show-pig")
        await _show(plugin, "美食", dish, "show-food")
        views = []
        render = plugin.renderer._render_template

        async def trace(template, **kwargs):
            if template == "profile.html":
                views.append(kwargs["view"])
            return await render(template, **kwargs)

        monkeypatch.setattr(plugin.renderer, "_render_template", trace)

        async def profile(mid):
            ok, *_ = await plugin.handle_profile(stream_id="stream-10001", message=build_message(message_id=mid))
            assert ok and ctx.render.calls[-1][1]["allow_network"] is False
            return views[-1]

        card = await profile("profile")
        assert card.showcase_pig == rows[1][0] and card.showcase_food == dish and not card.showcase_pig_edition
        for src in (card.showcase_pig_image, card.showcase_food_image):
            assert src.startswith("data:image/webp;base64,") and src in ctx.render.calls[-1][0]
            with Image.open(BytesIO(b64decode(src.split(",")[1]))) as image:
                assert image.n_frames == 1 and max(image.size) <= 256
        with Image.open(BytesIO(b64decode(card.showcase_pig_image.split(",")[1]))) as preview:
            r, g, b = preview.convert("RGB").getpixel((10, 10))
            assert g > r and g > b  # 命令测试猪的第二帧为绿，首帧为粉。
        path = (await plugin.database.fetch_one("SELECT image_relpath FROM pig_templates"))[0]
        (tmp_path / path).write_bytes(b"damaged")
        damaged = await profile("damaged")
        assert damaged.showcase_pig == card.showcase_pig and not damaged.showcase_pig_image
        assert damaged.showcase_food_image == card.showcase_food_image
        assert card.showcase_pig_image not in ctx.render.calls[-1][0]
        assert card.showcase_food_image in ctx.render.calls[-1][0]
        await _show(plugin, "美食", "取消", "clear")
        cleared = await profile("cleared")
        assert not cleared.showcase_food and not cleared.showcase_food_image
    finally:
        await plugin.on_unload()


async def test_profile_rechecks_group_consent_ownership_and_both_media_paths(tmp_path):
    db = await _database_with_catalog(tmp_path, [
        _pig_entry("private-pig", rarity=6, group_id="100"),
        _food_entry("private-food", effect_id="next-six-star-catch", effect_params={"six_star_percent": 60, "uses": 5}),
    ])
    try:
        game = GameplayService(db, CatchingSection(), random_source=SequenceRandom(*_catch_rolls(rarity_roll=0.999)))
        social = SocialService(db, TradingSection(), RankingSection())
        who = _identity()
        pig = (await game.catch(who)).pig
        await _insert_food(
            db, player_id=who.player_id, scope_id=who.scope.value, template_id="private-food",
            display_name="专属测试菜", official_value=1, short_code="DISH1234", instance_id="food-a", rarity=6,
        )
        receipts = []
        for kind, name in ((AssetKind.PIG, pig.selector), (AssetKind.FOOD, "专属测试菜#DISH1234")):
            result = await social.set_showcase(
                replace(who, message_id=str(kind)), asset_kind=kind, selector_text=name, clear=False,
            )
            assert await social.showcase_receipt_exhibit(who, result)
            receipts.append(result)
        profile = await game.profile(who)
        root = tmp_path / "data"
        assert set(profile_media_paths(root, profile)) == {"pig", "food"}
        bad = replace(profile, pig_exhibit=replace(profile.pig_exhibit, image_relpath="../source/private-pig.png"))
        assert set(profile_media_paths(root, bad)) == {"food"}
        for stranger in (replace(who, user_id="other"), _identity(group_id="999")):
            await game.profile(stranger)
            async with db.transaction() as session:
                await session.execute(
                    "INSERT INTO display_preferences SELECT ?,pig_instance_id,food_instance_id,updated_at "
                    "FROM display_preferences WHERE player_id=?", (stranger.player_id, who.player_id),
                )
            other = await game.profile(stranger)
            assert not other.showcase_pig and not other.showcase_food and profile_media_paths(root, other) == {}
        async with db.transaction() as session:
            await session.execute("UPDATE scope_pig_templates SET authorized=0")
            await session.execute("UPDATE food_templates SET consent_status='revoked'")
        revoked = await game.profile(who)
        assert not revoked.showcase_pig and not revoked.showcase_food
        assert profile_media_paths(root, revoked) == {}
        for previous in receipts:
            assert not await social.showcase_receipt_exhibit(who, previous)
    finally:
        await db.close()


async def test_mirror_showcase_uses_collected_poster_and_current_edition(hunt, tmp_path):
    db, game, who = hunt
    draw = (await game.catch(who)).mirror_draw
    await SocialService(db, TradingSection(), RankingSection(), clock=game.clock).set_showcase(
        replace(who, message_id="pick"), asset_kind=AssetKind.PIG,
        selector_text=f"报时猪#{draw['short_code']}", clear=False,
    )
    card = await game.profile(who)
    assert card.showcase_pig_edition == "00000001"
    assert profile_media_paths(tmp_path / "data", card) == {"pig": mirror_art("pig-mirror-clock")}


async def test_sp_and_dessert_use_their_matching_posters(host, tmp_path, monkeypatch):
    plugin, _ = host
    assert (await send(plugin, "/猪管发SP 自己 迷星企鹅猪", "first"))[0]
    await _show(plugin, "猪猪", "SP·迷星企鹅猪", "show-admin-pig", player="admin")
    await _show(plugin, "美食", "迷星企鹅蓝盐冰淇淋", "show-admin-dish", player="admin")
    owner = _identity(group_id="10001", user_id="admin")
    profile = await plugin.gameplay_service.profile(owner)
    assert profile.showcase_pig_edition == "00000001"
    assert profile.showcase_pig == "SP·迷星企鹅猪#00000001"
    dessert = await plugin.economy_service.food_detail(owner, "迷星企鹅蓝盐冰淇淋")
    assert dessert.selector == profile.showcase_food == f"迷星企鹅蓝盐冰淇淋#{dessert.short_code}"
    assert dessert.source_selector == profile.showcase_pig
    assert dessert.source_pig_short_code and dessert.source_pig_short_code not in format_food_detail_summary(dessert)
    assert food_card_view(dessert, mode_label="美食详情").source_selector == profile.showcase_pig
    assert profile_media_paths(tmp_path / "data", profile) == {
        "pig": stage_asset("mygo", "pig.png"), "food": stage_asset("mygo", "dish.png"),
    }
    monkeypatch.setattr("pig_catcher.rendering.adapters.pig_poster", lambda *_: None)
    assert set(profile_media_paths(tmp_path / "data", profile)) == {"food"}


async def test_cosmetic_receipt_uses_only_registered_stage_and_degrades_on_missing_poster(tmp_path, monkeypatch):
    plugin, _ = await create_test_plugin(tmp_path)
    try:
        async def receive(template, **kwargs):
            assert template == "cosmetic_receipt.html"
            return kwargs["previews"]

        monkeypatch.setattr(plugin.renderer, "_render_template", receive)
        view = DispatchView(
            title="佩戴成功", player_name="小麦", presentation="cosmetics", achievement_frame="frame-sp-mygo",
        )
        assert (await plugin.renderer.render_dispatch(view, {}))["__stage_pig__"].startswith("data:image/webp;base64,")
        assert await plugin.renderer.render_dispatch(replace(view, achievement_frame="frame-sp-../evil"), {}) == {}
        monkeypatch.setitem(type(plugin.renderer).render_dispatch.__globals__, "stage_asset", lambda *_: None)
        assert await plugin.renderer.render_dispatch(view, {}) == {}
    finally:
        await plugin.on_unload()
