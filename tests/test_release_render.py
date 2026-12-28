"""Regression checks for rendered content, media isolation and animation placement."""

from __future__ import annotations

import base64
import re
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from pig_catcher.rendering.models import (
    CatalogItemViewModel,
    CatalogViewModel,
    FoodCardViewModel,
    PigCardViewModel,
    RenderOptions,
)
from pig_catcher.rendering.renderer import PigCatcherRenderer

OPTIONS = RenderOptions(
    1200, 1600, 1, 15000, 12 << 20, 50 << 20, 100, '"Noto Sans CJK SC", "Microsoft YaHei", sans-serif'
)


class Capture:
    """Capture the actual Jinja output at the host boundary."""

    def __init__(self, scale=1):
        self.html = ""
        self.scale = scale

    async def html2png(self, html, **options):
        assert options["allow_network"] is False
        self.html = html
        output = BytesIO()
        with Image.new("RGB", (1128 * self.scale, 900 * self.scale), "white") as img:
            img.putpixel((1, 1), (0, 0, 0))
            img.save(output, format="PNG")
        return {"image_base64": base64.b64encode(output.getvalue()).decode("ascii")}


def pig():
    return PigCardViewModel(
        "猪猪详情",
        "像素猪",
        '<script>alert("X")</script>',
        1,
        "普通",
        "ABCD",
        "测试",
        40,
        0.5,
        50,
        0.5,
        0.25,
        "匀称",
        80,
        "2026-12-14",
        is_animated=True,
        media_format="GIF",
    )


def food():
    return FoodCardViewModel(
        "美食详情",
        "烧肉",
        "星野",
        1,
        "普通",
        "ABCD",
        "测试",
        4,
        "适中",
        80,
        "2026-12-14",
        "像素猪",
        "增加经验",
        "contain",
        True,
        True,
        "GIF",
    )


@pytest.mark.parametrize("kind", ["pig", "food"])
@pytest.mark.parametrize("scale", [1, 2])
async def test_composition_base_has_no_missing_art_and_scales_with_output(kind, scale):
    host = Capture(scale)
    renderer = PigCatcherRenderer(host, replace(OPTIONS, device_scale_factor=scale))
    if kind == "pig":
        base = await renderer.render_pig_card_base(pig())
    else:
        base = await renderer.render_food_card_base(food())
    assert "文件暂缺" not in host.html and "素材文件暂时不可用" not in host.html
    assert "可见" in host.html
    slot = base.media_slot
    assert (slot.x, slot.y, slot.width, slot.height) == (38 * scale, 164 * scale, 480 * scale, 480 * scale)


async def test_font_and_html_are_escaped_for_their_own_context():
    host = Capture()
    renderer = PigCatcherRenderer(host, OPTIONS)
    await renderer.render_static_pig_card(pig(), None)
    assert OPTIONS.font_family in host.html and "&#34;" not in host.html.split("</style>")[0]
    assert "<script>" not in host.html and "&lt;script&gt;" in host.html
    assert "文件暂缺" in host.html
    unsafe = replace(OPTIONS, font_family="sans-serif;</style><script>bad()</script>")
    with pytest.raises(ValueError):
        PigCatcherRenderer(host, unsafe)


async def test_corrupt_thumbnail_does_not_cancel_the_catalog_or_bypass_visibility(tmp_path: Path):
    host = Capture()
    renderer = PigCatcherRenderer(host, OPTIONS)
    first = CatalogItemViewModel("good", "小猪", 1, True, 1, 40, 50, "", "", True, False, "contain")
    items = (
        first,
        replace(first, key="bad", is_animated=True),
        replace(first, key="private", media_visible=False),
        replace(first, key="hidden", rarity=6, display_name="未公开名称", discovered=False),
    )
    catalog = CatalogViewModel("星野", 4, None, False, 3, 4, items)
    source = tmp_path / "one.png"
    Image.new("RGB", (10, 10), "pink").save(source)
    bad = tmp_path / "bad.gif"
    bad.write_bytes(b"not an image")

    class PublicOnly(dict):
        def get(self, key, *default):
            assert key in ("good", "bad")
            return super().get(key, *default)

    await renderer.render_catalog(catalog, PublicOnly(good=source, bad=bad))
    assert len(re.findall('<img src="data:image/webp;', host.html)) == 1
    assert "图片暂缺" in host.html and "授权已撤回" in host.html
    assert "群专属 · 尚未发现" in host.html and "未公开名称" not in host.html


async def test_preview_cache_is_optional_and_does_not_drop_a_valid_source(tmp_path: Path):
    source = tmp_path / "one.png"
    Image.new("RGB", (10, 10), "pink").save(source)
    blocked = tmp_path / "readonly"
    blocked.write_text("not a directory", encoding="utf-8")
    host = Capture()
    renderer = PigCatcherRenderer(host, OPTIONS, preview_cache_root=blocked)
    await renderer.render_static_pig_card(replace(pig(), is_animated=False), source)
    assert '<img src="data:image/webp;' in host.html
    assert blocked.read_text(encoding="utf-8") == "not a directory"


async def test_cache_budget_preserves_every_non_cache_file(tmp_path: Path):
    root = tmp_path / "cache"
    root.mkdir()
    private = root / "original.webp"
    Image.new("RGB", (8, 6), "pink").save(private)
    original = private.read_bytes()
    renderer = PigCatcherRenderer(
        Capture(), replace(OPTIONS, media_preview_disk_cache_bytes=125), preview_cache_root=root
    )
    for color in ("pink", "teal", "brown"):
        path = tmp_path / f"{color}.png"
        Image.new("RGB", (20, 20), color).save(path)
        await renderer.render_static_food_card(replace(food(), is_animated=False), path)
    assert private.read_bytes() == original
    assert sum(p.stat().st_size for p in root.glob("*.webp") if p != private) <= 125
