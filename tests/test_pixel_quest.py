"""像素勇者套装必须凭直接抓获账本获得；展示与抽取互不影响。"""

from base64 import b64decode
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

import pytest
from PIL import Image

from pig_catcher.config.model import CatchingSection
from pig_catcher.domain.achievements import ALICE_ACHIEVEMENT, ALICE_OUTFIT, ALICE_THEME
from pig_catcher.domain.dispatch_views import DispatchView
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.infrastructure.repositories import AchievementRepository
from pig_catcher.rendering import pixel_quest
from pig_catcher.rendering.adapters import achievement_overview_view, achievement_unlock_view
from pig_catcher.rendering.cosmetics import clear_cosmetic_cache, cosmetic_detail
from pig_catcher.rendering.renderer import PigCatcherRenderer
from pig_catcher.services.achievements import (
    AchievementService,
    format_achievement_unlocks,
    grant_alice_achievement,
    grant_sp_achievement,
)
from pig_catcher.services.gameplay import GameplayService
from pig_catcher.services.theme_preferences import ThemePreferenceService

from .helpers import FakeRender, build_message, create_test_plugin
from .test_gameplay import MutableClock, SequenceRandom, _catch_rolls, _database_with_catalog, _identity, _pig_entry
from .test_plugin import _command_kwargs
from .test_rendering import _options
from .test_sp_achievements import reserve

FRAME = "frame-mirror-alice"
TITLE = "title-mirror-alice"
BADGE = "badge-mirror-alice"
NAME = "冒险，从一小步开始"


@pytest.fixture
async def quest(tmp_path, monkeypatch):
    db = await _database_with_catalog(
        tmp_path, [_pig_entry("pig-r1-basic", rarity=1), _pig_entry("pig-6", rarity=6, group_id="100")],
    )
    clock = MutableClock(datetime(2026, 7, 11, 3, 20, tzinfo=UTC))
    monkeypatch.setattr(
        "pig_catcher.services.mini_mirror.natural_until", lambda scope, now: now + timedelta(minutes=30)
    )
    monkeypatch.setattr("pig_catcher.services.mirror_catch.randbelow", lambda bound: bound - 1)
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda bound: 0)
    game = GameplayService(
        db, CatchingSection(cooldown_seconds=0), clock=clock,
        random_source=SequenceRandom(*(_catch_rolls(rarity_roll=.999999) * 4)), sp_data_dir=tmp_path / "data",
    )
    try:
        yield db, game, AchievementService(db, clock=clock), _identity()
    finally:
        await db.close()


async def test_first_capture_uses_only_original_grant_without_overwriting_equipment(quest):
    db, game, service, owner = quest
    await game.profile(owner)
    async with db.transaction() as session:
        sp = await reserve(session, owner, "other-outfit")
        await grant_sp_achievement(session, receipt=sp, band="mygo")
        with pytest.raises(DomainValidationError, match="赠品记录"):
            await grant_alice_achievement(session, receipt=sp)
    await service.equip_cosmetics_by_achievement(owner, "安可·迷星企鹅")
    before = await service.cosmetics_for_player(owner.player_id)
    result = await game.catch(owner)
    assert result.alice_dessert and result.pig.template_id == "pig-mirror-alice"
    assert not (await game.catch(owner)).receipt_created
    another = await game.catch(replace(owner, message_id="second"))
    assert result.receipt.result_object_id != another.receipt.result_object_id
    assert len(await db.fetch_all("SELECT * FROM alice_dessert_grants")) == 2
    assert before == await service.cosmetics_for_player(owner.player_id)
    async with db.transaction() as session:
        assert not await grant_alice_achievement(session, receipt=result.receipt)
        for invalid in ({"player_id": "other"}, {"scope_id": "qq:other"}, {"result_object_id": "other"}):
            with pytest.raises(DomainValidationError, match="赠品记录"):
                await grant_alice_achievement(session, receipt=replace(result.receipt, **invalid))
        rewards = await service.repository.reward_rows(session, player_id=owner.player_id)
        assert [(r["reward_id"], r["quantity"]) for r in sorted(rewards, key=lambda r: r["reward_id"])
                if r["reward_id"].endswith("mirror-alice")] == [(BADGE, 1), (FRAME, 1), (TITLE, 1)]
    with pytest.raises(DomainValidationError, match="尚未解锁"):
        await service.equip_cosmetics_by_achievement(_identity(group_id="101"), NAME)
    await service.process_receipt(result.receipt)
    pending = await service.pending_unlocks(player_id=owner.player_id, receipt_id=result.receipt.receipt_id)
    assert pending[0].achievement_id == "mirror-alice"
    assert f"/佩戴成就 {NAME}" in format_achievement_unlocks(pending)
    assert ALICE_THEME in achievement_unlock_view(owner.display_name, pending).entries[0].description
    assert ALICE_THEME in format_achievement_unlocks(pending)
    assert not await service.pending_unlocks(player_id=owner.player_id, receipt_id=another.receipt.receipt_id)
    summary = achievement_overview_view(await service.overview(owner))
    assert (summary.total_count, summary.sp_total_count, summary.sp_unlocked_count) == (131, 10, 1)
    assert summary.mirror_unlocked_count == 1
    entries = (await service.page(owner, category="奇镜", page=1)).entries
    assert {entry.achievement_id for entry in entries} == {"mirror-alice", "mirror-clock"}
    item = next(entry for entry in entries if entry.achievement_id == "mirror-alice")
    assert item.name == NAME and item.wearable and item.next_step == f"/佩戴成就 {NAME}"
    assert await service.equip_cosmetics_by_achievement(owner, NAME) == ("小小勇者", "光之剑", "像素存档框")
    worn = await service.cosmetics_for_player(owner.player_id)
    assert (worn.title_id, worn.frame_id, worn.badge_ids) == ("小小勇者", FRAME, (BADGE,))
    for mode in ("classic", "stage", "auto"):
        await ThemePreferenceService(db).set_mode(replace(owner, message_id=f"mode-{mode}"), mode)
        assert await service.cosmetics_for_player(owner.player_id) == replace(worn, theme_mode=mode)
    await service.clear_equipped_cosmetics(owner)
    assert not (await service.cosmetics_for_player(owner.player_id)).frame_id
    await service.equip_cosmetics_by_achievement(owner, NAME)
    assert await service.cosmetics_for_player(owner.player_id) == replace(worn, theme_mode="auto")


async def test_partial_outfit_failure_rolls_back_receipt_dessert_and_entire_catch(quest, monkeypatch):
    db, game, _, owner = quest
    original = AchievementRepository.grant_reward

    async def fail_on_frame(self, session, **kwargs):
        if kwargs["reward_id"] == FRAME:
            raise RuntimeError("frame failed")
        return await original(self, session, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(AchievementRepository, "grant_reward", fail_on_frame)
        with pytest.raises(RuntimeError, match="frame failed"):
            await game.catch(owner)
    for table in ("achievement_unlocks", "achievement_events", "achievement_reward_inventory",
                  "command_receipts", "alice_dessert_grants", "pig_instances", "food_instances"):
        assert not await db.fetch_one(f"SELECT 1 FROM {table}")
    assert (await game.catch(owner)).receipt_created


def _check_sticker(src, expected_file):
    assert src.startswith("data:image/png;base64,")
    raw = b64decode(src.split(",", 1)[1], validate=True)
    assert raw == (Path(pixel_quest.__file__).parent / "mirror_art" / expected_file).read_bytes()
    with Image.open(BytesIO(raw)) as sticker:
        assert sticker.format == "PNG" and sticker.mode == "RGBA"
        assert sticker.getchannel("A").getextrema() == (0, 255)


def test_quest_plates_and_background_use_only_registered_local_stickers():
    clear_cosmetic_cache()
    assert ALICE_ACHIEVEMENT.name == NAME
    assert not cosmetic_detail(FRAME, revealed=False)["image_data_url"]
    frame = cosmetic_detail(FRAME)
    scene = frame["concert"]
    assert scene["theme"] == ALICE_THEME
    for kind, expected in ALICE_OUTFIT.items():
        detail = cosmetic_detail(f"{kind}-mirror-alice")
        assert detail == cosmetic_detail(expected, kind=kind)
        assert detail["available"] and detail["is_plate"] == (kind != "frame")
        if kind != "frame":
            _check_sticker(detail["image_data_url"], f"alice_{kind}.png")
    _check_sticker(scene["salute"], "alice_salute.png")
    _check_sticker(scene["play"], "alice_play.png")
    for bad_key in ("../alice", "play", "https://example.invalid/asset.png"):
        with pytest.raises(KeyError):
            pixel_quest.art(bad_key)
    sources = [(frame["stage_data_url"], scene["salute"]), (scene["upper"], scene["play"])]
    sources.extend((frame[k], "") for k in ("image_data_url", "frame_data_url"))
    sources.extend((scene[k], "") for k in ("wings", "foot", "preview_day", "preview_night"))
    assert len({src for src, _ in sources}) == 8
    for src, portrait in sources:
        assert src.startswith("data:image/svg+xml;base64,")
        raw = b64decode(src.split(",", 1)[1], validate=True)
        assert b"url(http" not in raw and b"javascript:" not in raw and b"file:" not in raw
        images = []
        for node in ElementTree.fromstring(raw).iter():
            assert not node.tag.endswith(("script", "foreignObject", "style"))
            assert not any(k.lower().startswith("on") for k in node.attrib)
            links = [v for k, v in node.attrib.items() if k.endswith("href")]
            if node.tag.endswith("}image"):
                assert links == [portrait] and portrait
                assert node.attrib["preserveAspectRatio"] == "xMidYMid meet"
                assert int(node.attrib["y"]) + int(node.attrib["height"]) <= 122
                images.extend(links)
            else:
                assert not links
        assert images == ([portrait] if portrait else [])


async def test_quest_preview_and_both_receipts_preserve_actual_badges_and_title():
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    await renderer.render_theme_preview(frame_id=FRAME, mode="auto")
    html, opts = cap.calls[-1]
    assert not opts["allow_network"] and "当前模式：自动" in html
    assert "示例" not in html
    for mode in ("classic", "stage"):
        assert html.count(f'<div class="cosmetic-{mode}" data-stage-set="mirror-alice"') == 1
    assert ALICE_THEME in html and all(f"/主题背景 {label}" in html for label in ("经典", "舞台", "自动"))
    scene = cosmetic_detail(FRAME)["concert"]
    for src in (scene["salute"], scene["play"], cosmetic_detail(TITLE)["image_data_url"],
                cosmetic_detail(BADGE)["image_data_url"]):
        assert html.count(src) == 1
    assert scene["upper"] not in html and cosmetic_detail(FRAME)["stage_data_url"] not in html
    assert "敬礼的小小勇者" in html and "玩游戏的小小勇者" in html
    view = DispatchView(
        "外观佩戴成功", "小小勇者", presentation="cosmetics", achievement_title=TITLE,
        achievement_badges=(BADGE,), achievement_frame=FRAME,
    )
    for mode, expected in (("stage", "stage"), ("classic", "classic"), ("auto", "stage")):
        await renderer.render_dispatch(replace(view, theme_mode=mode), {})
        html, opts = cap.calls[-1]
        assert not opts["allow_network"]
        assert f'class="cosmetic-{expected}" data-stage-set="mirror-alice"' in html
        assert all(cosmetic_detail(key)["image_data_url"] in html for key in (FRAME, TITLE, BADGE))
        expected_layer = scene["upper"] if expected == "stage" else cosmetic_detail(FRAME)["stage_data_url"]
        assert expected_layer in html


async def test_equipment_and_theme_commands_after_restart_keep_custom_badge_slots(quest, tmp_path):
    db, game, service, owner = quest
    await game.catch(owner)
    now = "2026-07-11T03:20:00.000Z"
    async with db.transaction() as session:
        for kind, reward in (("cosmetic", "badge-showcase-3"), ("badge", "kfc-thursday")):
            await service.repository.grant_reward(
                session, player_id=owner.player_id, reward_type=kind, reward_id=reward, quantity=1, now=now,
            )
        await service.repository.update_badge_slot(
            session, player_id=owner.player_id, slot=1, badge_id="kfc-thursday", now=now,
        )
    await db.close()
    settings = {"storage": {"database_filename": "pig.sqlite3"}, "features": {"achievements_enabled": True}}
    plugin, ctx = await create_test_plugin(tmp_path / "data", config_updates=settings)
    try:
        async def command(handler, **args):
            msg = build_message(
                group_id=owner.scope.group_id, user_id=owner.user_id, stream_id=owner.stream_id,
                message_id=f"quest-{handler.__name__}-{len(ctx.render.calls)}",
            )
            ok, text, _ = await handler(stream_id=msg["session_id"], **_command_kwargs(msg, **args))
            assert ok, text
            return ctx.render.calls[-1][0]

        assert NAME in await command(plugin.handle_achievements, arguments="奇镜")
        await command(plugin.handle_achievement_badges, arguments="2 光之剑")
        equip = await command(plugin.handle_achievement_equip, arguments=NAME)
        assert "主题背景" in equip and "光之剑" in equip and "像素存档框" in equip
        for label, mode in (("经典", "classic"), ("舞台", "stage"), ("自动", "auto")):
            html = await command(plugin.handle_theme, mode=label)
            assert f'data-theme-mode="{mode}"' in html and ALICE_THEME in html
            worn = await plugin._achievement_service.cosmetics_for_player(owner.player_id)
            assert worn.theme_mode == mode and worn.badge_ids == ("kfc-thursday", BADGE, "")
            assert worn.title_id == "小小勇者" and worn.frame_id == FRAME
    finally:
        await plugin.on_unload()
