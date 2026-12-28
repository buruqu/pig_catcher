"""主题背景从每张实际图卡取偏好，保留位置、展柜内容与未佩戴边界。"""

from dataclasses import replace

import pytest

from pig_catcher.domain.dispatch_views import DispatchView
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.rendering import models as m
from pig_catcher.rendering.cosmetics import cosmetic_detail
from pig_catcher.rendering.renderer import PigCatcherRenderer
from pig_catcher.rendering.sp_outfits import outfit_image

from .helpers import FakeRender
from .test_rendering import _options

CLASSIC = 'class="cosmetic-classic"'
STAGE = 'class="cosmetic-stage"'


@pytest.mark.asyncio
@pytest.mark.parametrize("band", SP_BANDS)
async def test_each_ensemble_previews_both_backgrounds_and_preserves_equipped_badges(band):
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    frame = f"frame-sp-{band}"
    await renderer.render_theme_preview(frame_id=frame, mode="auto")
    html, options = cap.calls[-1]
    assert not options["allow_network"]
    assert CLASSIC in html and STAGE in html and html.count(f'data-stage-set="{band}"') == 2
    assert "当前模式：自动" in html and "（示例）" not in html
    assert all(f"/主题背景 {choice}" in html for choice in ("经典", "舞台", "自动"))
    view = DispatchView(
        "装扮", "小麦", presentation="cosmetics", achievement_frame=frame,
        achievement_title="title-sp-mygo", achievement_badges=("badge-sp-pastel",),
    )
    for mode, expected in (("stage", STAGE), ("classic", CLASSIC), ("auto", STAGE)):
        await renderer.render_dispatch(replace(view, theme_mode=mode), {})
        html = cap.calls[-1][0]
        assert expected in html and html.count(f'data-stage-set="{band}"') == 1
        assert ('class="encore-room"' in html) == (expected == STAGE)
        assert cosmetic_detail("badge-sp-pastel")["image_data_url"] in html
        assert cosmetic_detail("title-sp-mygo")["image_data_url"] in html


@pytest.mark.asyncio
async def test_preview_uses_labeled_example_without_leaking_unregistered_inputs(monkeypatch):
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    monkeypatch.setattr("pig_catcher.rendering.renderer.stage_asset", lambda *args: None)
    for frame in ("", "frame-three-books", "frame-sp-../../untrusted"):
        await renderer.render_theme_preview(frame_id=frame, mode="</style>untrusted")
        html = cap.calls[-1][0]
        assert "（示例）" in html and "佩戴 SP 边框" in html and "当前模式：舞台" in html
        assert "untrusted" not in html and 'src=""' not in html
        assert cosmetic_detail("frame-sp-mygo")["image_data_url"] in html


@pytest.mark.asyncio
async def test_auto_keeps_profile_on_stage_and_inventory_in_classic_without_changing_shown_assets():
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    worn = dict(achievement_frame="frame-sp-afterglow", theme_mode="auto")
    inventory = m.InventoryViewModel("小麦", 1, 1, 0, None, "价值", (), **worn)
    profile = m.ProfileViewModel(
        "小麦", 3, "牧场主", 320, 650, 50, 23, 10, 2, 3, 4, 0, 1, 5, 0, 1, "", 0,
        showcase_pig="报时猪#AABB1122", showcase_pig_edition="00000001", showcase_food="樱桃派",
        showcase_pig_image="data:image/png;base64,AA==", showcase_food_image="data:image/png;base64,AQ==", **worn,
    )
    await renderer.render_inventory(inventory, {})
    assert CLASSIC in cap.calls[-1][0] and STAGE not in cap.calls[-1][0]
    for mode, expected in (("auto", STAGE), ("classic", CLASSIC)):
        await renderer.render_profile(replace(profile, theme_mode=mode))
        html = cap.calls[-1][0]
        assert expected in html and "00000001" in html and "AABB1122" not in html
        assert profile.showcase_pig_image in html and profile.showcase_food_image in html
    await renderer.render_profile(replace(profile, achievement_frame="frame-three-books"))
    assert CLASSIC not in cap.calls[-1][0] and STAGE not in cap.calls[-1][0]


@pytest.mark.asyncio
async def test_card_auto_and_classic_modes_respect_self_provided_and_masked_art():
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    pig = m.PigCardViewModel(
        "猪猪展示", "迷星企鹅猪", "玩家", 6, "六星", "1234", "描述", 18.7, 0.4, 2.6, 0.1,
        0.3, "匀称", 123, "今天", sp_band="mygo", theme_mode="auto",
    )
    food = m.FoodCardViewModel(
        "美食详情", "甜品", "玩家", 6, "六星", "1234", "描述", 1.2, "匀称", 123, "今天", "", "", "contain",
        True, False, "PNG", sp_band="mygo", theme_mode="auto",
    )
    for view, render in ((pig, renderer.render_pig_card_base), (food, renderer.render_food_card_base)):
        for mode, expected in (("classic", CLASSIC), ("auto", STAGE)):
            base = await render(replace(view, theme_mode=mode))
            assert expected in cap.calls[-1][0]
            assert base.media_slot == m.MediaSlot(x=38, y=164, width=480, height=480)
        await render(replace(view, media_visible=False, theme_mode="classic"))
        assert CLASSIC not in cap.calls[-1][0] and STAGE not in cap.calls[-1][0]
    ordinary = replace(pig, sp_band="", achievement_frame="frame-sp-mygo")
    for mode, expected in (("classic", CLASSIC), ("auto", CLASSIC), ("stage", STAGE)):
        await renderer.render_pig_card_base(replace(ordinary, theme_mode=mode))
        html = cap.calls[-1][0]
        assert expected in html and 'data-sp-outfit="mygo"' in html
        assert outfit_image("mygo", "portrait") in html and outfit_image("mygo", "scene") in html
    await renderer.render_pig_card_base(replace(ordinary, mirror_series="mirror:clock"))
    assert STAGE in cap.calls[-1][0]
