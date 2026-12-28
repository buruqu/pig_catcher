"""检查实装图、独立装备和旧矢量回退。"""

import json
from base64 import b64decode
from io import BytesIO

from PIL import Image

from pig_catcher.domain.dispatch_views import DispatchView
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.rendering import sp_outfits as outfits
from pig_catcher.rendering.cosmetics import clear_cosmetic_cache, cosmetic_detail
from pig_catcher.rendering.renderer import PigCatcherRenderer

from .helpers import FakeRender
from .test_rendering import _options


def test_all_four_local_parts_match_the_manifest_and_are_distinct():
    clear_cosmetic_cache()
    assert outfits._index().keys() == SP_BANDS.keys()
    images = set()
    for band in SP_BANDS:
        cover = outfits.outfit_cover(band)
        assert cover["portrait"] != cover["scene"]
        for part in ("portrait", "scene", "title", "badge"):
            url = outfits.outfit_image(band, part)
            assert url.startswith("data:image/webp;base64,")
            images.add(url)
            spec = outfits._index()[band][part]
            with Image.open(BytesIO(b64decode(url.split(",", 1)[1], validate=True))) as im:
                assert im.size == (spec["width"], spec["height"])
                im.load()
                if part != "scene":
                    assert im.mode == "RGBA"
                    alpha = im.getchannel("A").histogram()
                    # 浏览器缩放的实色区可能量化到 254。检查成片的实色和透明区，防止误发空贴纸。
                    assert alpha[0] > im.width * im.height * 0.03
                    assert sum(alpha[245:]) > im.width * im.height * 0.45
    assert len(images) == len(SP_BANDS) * 4 == 40
    clear_cosmetic_cache()
    assert not outfits.outfit_cover("../pastel") and not outfits.outfit_image("pastel", "../title")
    assert not outfits._webp.cache_info().currsize


async def test_independent_wear_does_not_borrow_a_different_groups_cover():
    capture = FakeRender()
    renderer = PigCatcherRenderer(capture, _options())
    view = DispatchView(
        "佩戴", "小麦", presentation="cosmetics", achievement_title="title-sp-mujica",
        achievement_badge_capacity=3, achievement_badges=("badge-sp-pastel", "", "badge-sp-ras"),
        achievement_frame="frame-sp-mygo",
    )
    await renderer.render_dispatch(view, {})
    html, options = capture.calls[-1]
    assert not options["allow_network"] and html.count("data-badge-slot=") == 3
    for band, part in (("mygo", "scene"), ("mygo", "portrait"), ("pastel", "badge"), ("ras", "badge"),
                       ("mujica", "title")):
        assert outfits.outfit_image(band, part) in html
    for band in ("pastel", "ras", "mujica"):
        assert outfits.outfit_image(band, "portrait") not in html and outfits.outfit_image(band, "scene") not in html


async def test_missing_scene_and_corrupt_title_fall_back_independently(tmp_path, monkeypatch):
    clear_cosmetic_cache()
    old = outfits._ROOT
    spec = json.loads((old / "index.json").read_text(encoding="utf-8"))
    spec["pastel"]["title"]["sha256"] = "0" * 64
    (tmp_path / "index.json").write_text(json.dumps(spec), encoding="utf-8")
    for part in ("title", "badge", "portrait"):
        filename = f"pastel.{part}.webp"
        (tmp_path / filename).write_bytes((old / filename).read_bytes())
    monkeypatch.setattr(outfits, "_ROOT", tmp_path)
    try:
        cap = FakeRender()
        renderer = PigCatcherRenderer(cap, _options())
        await renderer.render_dispatch(DispatchView(
            "佩戴", "小麦", presentation="cosmetics", achievement_frame="frame-sp-pastel",
            achievement_title="title-sp-pastel", achievement_badges=("badge-sp-pastel",),
        ), {})
        html, _ = cap.calls[-1]
        assert "sp-fitting__portrait" not in html.split("<body>")[-1]
        assert not outfits.outfit_image("pastel", "title")
        assert cosmetic_detail("title-sp-pastel")["image_data_url"] in html
        badge = outfits.outfit_image("pastel", "badge")
        assert badge and badge in html
        assert 'data-stage-set="pastel"' in html
    finally:
        clear_cosmetic_cache()
