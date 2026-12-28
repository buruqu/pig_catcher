"""报时猪主题的登记、预览和实际佩戴，均不依赖在线资源。"""

from base64 import b64decode
from dataclasses import replace
from xml.etree import ElementTree

import pytest

from pig_catcher.domain.dispatch_views import DispatchView
from pig_catcher.domain.mirror_outfits import MIRROR_SETS
from pig_catcher.rendering import mirror_themes
from pig_catcher.rendering.cosmetics import clear_cosmetic_cache, cosmetic_detail
from pig_catcher.rendering.renderer import PigCatcherRenderer

from .helpers import FakeRender
from .test_rendering import _options

FRAME = "frame-mirror-clock"
TITLE = "title-mirror-clock"
BADGE = "badge-mirror-clock"


def test_clock_theme_is_whitelisted_masked_and_self_contained():
    clear_cosmetic_cache()
    assert cosmetic_detail(FRAME, revealed=False)["masked"]
    assert not cosmetic_detail(FRAME, kind="title")["available"]
    assert not cosmetic_detail("frame-mirror-../clock")["available"]
    for key in ("storm", "mist"):
        assert not cosmetic_detail("frame-mirror-" + key)["available"]
    assert not mirror_themes.art.cache_info().currsize
    assert not mirror_themes.scene.cache_info().currsize
    with pytest.raises(KeyError):
        mirror_themes.art("../clock")
    spec = MIRROR_SETS["clock"]
    sources = []
    for kind in ("title", "badge", "frame"):
        item = cosmetic_detail(f"{kind}-mirror-clock")
        assert item == cosmetic_detail(getattr(spec, kind), kind=kind)
        assert item["stage_achievement"] == spec.achievement
        assert item["stage_band"] == "mirror-clock" and item["available"]
        assert item["is_plate"] == (kind != "frame")
        assert bool(item["stage_data_url"]) == bool(item["frame_data_url"]) == (kind == "frame")
        sources.append(item["image_data_url"])
        assert getattr(spec, kind) in "".join(ElementTree.fromstring(b64decode(sources[-1].split(",")[1])).itertext())
    frame = cosmetic_detail(FRAME)
    scene = frame["concert"]
    assert scene["mascot"] == spec.pig and scene["theme"] == spec.theme
    sources.extend((frame["stage_data_url"], frame["frame_data_url"], scene["upper"], scene["wings"], scene["foot"]))
    assert len(set(sources)) == 8
    for source in sources:
        assert source.startswith("data:image/svg+xml;base64,")
        data = b64decode(source.split(",", 1)[1], validate=True)
        assert len(data) < 64 * 1024 and b"url(http" not in data
        for tag in ElementTree.fromstring(data).iter():
            assert not tag.tag.endswith(("image", "script", "foreignObject"))
            assert all(value.startswith("#") for attribute, value in tag.attrib.items() if attribute.endswith("href"))
    clear_cosmetic_cache()
    assert not mirror_themes.art.cache_info().currsize and not mirror_themes.scene.cache_info().currsize


async def test_clock_preview_pairs_both_plates_and_switching_keeps_actual_mixed_badges():
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    await renderer.render_theme_preview(frame_id=FRAME, mode="auto")
    html, opts = cap.calls[-1]
    assert not opts["allow_network"] and "当前模式：自动" in html and "示例" not in html
    for mode in ("classic", "stage"):
        assert html.count(f'class="cosmetic-{mode}" data-stage-set="mirror-clock"') == 1
    for key in (TITLE, BADGE):
        assert html.count(cosmetic_detail(key)["image_data_url"]) == 1
    assert all(f"/主题背景 {label}" in html for label in ("经典", "舞台", "自动"))
    assert "黄铜怀表" in html and "灯火钟楼" in html and 'alt="报时猪"' in html
    view = DispatchView(
        "外观佩戴成功", "小麦", presentation="cosmetics", achievement_title=TITLE,
        achievement_badges=(BADGE, "badge-mirror-alice", ""), achievement_badge_capacity=3, achievement_frame=FRAME,
    )
    for mode, expected in (("stage", "stage"), ("auto", "stage"), ("classic", "classic")):
        await renderer.render_dispatch(replace(view, theme_mode=mode), {})
        html, opts = cap.calls[-1]
        assert not opts["allow_network"] and html.count("data-badge-slot=") == 3
        assert f'class="cosmetic-{expected}" data-stage-set="mirror-clock"' in html
        assert 'data-stage-set="mirror-alice"' not in html
        assert all(cosmetic_detail(k)["image_data_url"] in html for k in (TITLE, BADGE, "badge-mirror-alice"))
