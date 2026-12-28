"""SP 绘制只依赖固定登记项。测试实际模板、旧外观混搭、未发现和卸下时的边界。"""

from base64 import b64decode
from dataclasses import replace
from xml.etree import ElementTree

import pytest

from pig_catcher.domain.dispatch_views import DispatchView
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.rendering import models as m
from pig_catcher.rendering.cosmetics import clear_cosmetic_cache, cosmetic_detail
from pig_catcher.rendering.renderer import PigCatcherRenderer
from pig_catcher.rendering.sp_cosmetics import stage_art
from pig_catcher.rendering.sp_outfits import outfit_image

from .helpers import FakeRender
from .test_rendering import _options


def test_all_sp_designs_are_self_contained_and_only_frame_supplies_background():
    images = set()
    clear_cosmetic_cache()
    for band, spec in SP_BANDS.items():
        for kind in ("title", "badge", "frame"):
            key = f"{kind}-sp-{band}"
            assert cosmetic_detail(key, revealed=False)["masked"]
            assert not cosmetic_detail(key, kind="badge" if kind == "frame" else "frame")["available"]
            art = cosmetic_detail(key, kind=kind)
            assert art["stage_band"] == band
            assert art == cosmetic_detail(getattr(spec, kind), kind=kind)
            assert art["is_plate"] == (kind != "frame")
            assert bool(art["stage_data_url"]) == (kind == "frame")
            assert bool(art["frame_data_url"]) == (kind == "frame")
            if kind == "frame":
                assert art["stage_data_url"] == outfit_image(band, "scene")
                assert art["stage_data_url"].startswith("data:image/webp;base64,")
            # 原矢量资源仅供素材缺失时回退，仍校验它们不含脚本和远程资源。
            for source in (art["image_data_url"], stage_art(band, kind)[2], art["frame_data_url"]):
                if not source:
                    continue
                assert source.startswith("data:image/svg+xml;base64,")
                root = ElementTree.fromstring(b64decode(source.split(",", 1)[1], validate=True))
                for tag in root.iter():
                    assert not tag.tag.endswith(("script", "image", "foreignObject"))
                    for attribute, value in tag.attrib.items():
                        if attribute.endswith("href"):
                            assert value.startswith("#")
                if source == art["image_data_url"] and art["is_plate"]:
                    assert getattr(spec, kind) in "".join(root.itertext())
                assert source not in images
                images.add(source)
    assert len(images) == 5 * len(SP_BANDS)
    assert stage_art.cache_info().currsize == 3 * len(SP_BANDS)
    clear_cosmetic_cache()
    assert not cosmetic_detail("frame-sp-../../xx")["available"]
    assert not cosmetic_detail("title-sp-mygo", revealed=False)["image_data_url"]
    assert stage_art.cache_info().currsize == 0


@pytest.mark.asyncio
async def test_equipped_stage_follows_frame_only_and_three_slots_are_not_duplicated():
    capability = FakeRender()
    renderer = PigCatcherRenderer(capability, _options())
    view = DispatchView(
        "当前佩戴",
        "小麦",
        presentation="cosmetics",
        achievement_title="title-sp-mygo",
        achievement_badges=("badge-sp-mygo", "weekly-003-mooncake-stamp", ""),
        achievement_badge_capacity=3,
        achievement_frame="frame-sp-mujica",
    )
    await renderer.render_dispatch(view, {})
    html, options = capability.calls[-1]
    assert not options["allow_network"]
    assert cosmetic_detail("frame-sp-mujica")["stage_data_url"] in html
    assert cosmetic_detail("frame-sp-mygo")["stage_data_url"] not in html
    for badge in view.achievement_badges[:2]:
        assert cosmetic_detail(badge)["image_data_url"] and cosmetic_detail(badge)["image_data_url"] in html
    assert html.count("data-badge-slot=") == 3
    await renderer.render_dispatch(replace(view, achievement_frame=""), {})
    assert 'class="cosmetic-stage"' not in capability.calls[-1][0]
    assert cosmetic_detail("title-sp-mygo")["image_data_url"] in capability.calls[-1][0]


@pytest.mark.asyncio
async def test_sp_catalog_does_not_reveal_hidden_art_or_invent_record_values():
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    tile = m.CatalogItemViewModel(
        "one",
        "SP·迷星企鹅猪",
        6,
        False,
        0,
        None,
        None,
        "MyGO!!!!!",
        "",
        True,
        False,
        "contain",
    )
    view = m.CatalogViewModel("小麦", 1, 6, False, 0, 1, (tile,), sp_mode=True)
    await renderer.render_catalog(view, {})
    html = cap.calls[-1][0]
    assert "MyGO!!!!!" in html and "迷星企鹅猪" not in html
    assert "群专属" not in html and "等待安可" in html
    assert cosmetic_detail("frame-sp-mygo")["stage_data_url"] not in html
    await renderer.render_catalog(replace(view, items=(replace(tile, discovered=True, acquired_count=2),)), {})
    html = cap.calls[-1][0]
    assert "已捕获 2 次" in html and "巡演 +10%" in html
    assert "最佳 0" not in html and 'data-sp-tile="mygo"' in html


@pytest.mark.asyncio
async def test_extra_sp_draw_preserves_regular_pig_and_mobile_animation_slot():
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    spec = SP_BANDS["mygo"]
    bonus = {
        "band": spec.band,
        "name": spec.pig_name,
        "image_data_url": "",
        "first": True,
        "short_code": "SP42",
        "achievement": spec.achievement,
        "frame": spec.frame,
        "remaining": 4,
        "effect": "巡演 +10%",
    }
    pig = m.PigCardViewModel(
        "抓猪成功",
        "上流猪",
        "小麦",
        1,
        "普通",
        "ABCDEF",
        "普通结果",
        18.7,
        0.4,
        2.6,
        0.1,
        0.3,
        "匀称",
        123,
        "今天",
        is_animated=True,
        sp_bonus=bonus,
    )
    rendered = await renderer.render_pig_card_base(pig)
    assert rendered.media_slot == m.MediaSlot(x=38, y=164, width=480, height=480)
    html = cap.calls[-1][0]
    assert "上流猪" in html and "SP·迷星企鹅猪" in html and "/佩戴成就 安可·迷星企鹅" in html
    assert 'data-sp-bonus="mygo"' in html and "已收入背包" in html
    await renderer.render_pig_card_base(replace(pig, sp_bonus=None))
    assert "迷星企鹅猪" not in cap.calls[-1][0]
