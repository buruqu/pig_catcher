"""SP 取图、落位、动效与静态回退。临时色块及真实发布素材。"""

from base64 import b64decode, b64encode
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image, ImageSequence

from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.sp_desserts import SP_DESSERTS
from pig_catcher.rendering import adapters, sp_stage
from pig_catcher.rendering import models as m
from pig_catcher.rendering.renderer import PigCatcherRenderer

from .helpers import FakeRender
from .test_rendering import _options

SPEC = SP_BANDS["mygo"]
DISH = SP_DESSERTS["mygo"]
PIG = m.PigCardViewModel(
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
)


@pytest.fixture
def art(tmp_path, monkeypatch):
    monkeypatch.setattr(sp_stage, "ART_ROOT", tmp_path)
    folder = tmp_path / SPEC.band
    folder.mkdir()
    for name, color in (("pig", "red"), ("dish", "green"), ("debut", "blue")):
        frame = Image.new("RGB", (48, 60), color)
        frame.save(folder / f"{name}.png")
        frame.save(
            folder / f"{name}.gif",
            save_all=True,
            loop=0,
            duration=[80, 160],
            append_images=[Image.new("RGB", (48, 60), "yellow")],
        )
    return folder


@pytest.fixture
def cap():
    capability = FakeRender()
    buf = BytesIO()
    frame = Image.new("RGB", (1128, 1450), "white")
    frame.paste("black", (10, 10, 1118, 100))
    frame.save(buf, "PNG")
    capability.result = {"image_base64": b64encode(buf.getvalue()).decode("ascii"), "mime": "image/png"}
    return capability


def test_catalog_stage_requires_identity_and_visibility(art, tmp_path):
    for resolver, name, template_id, filename in (
        (adapters.catalog_media_paths, SPEC.pig_name, SPEC.template_id, "pig.png"),
        (adapters.food_catalog_media_paths, DISH.name, DISH.template_id, "dish.png"),
    ):
        item = SimpleNamespace(
            display_name=name,
            template_id=template_id,
            rarity=6,
            discovered=False,
            image_relpath="original.png",
        )
        page = SimpleNamespace(entries=[item])
        assert resolver(tmp_path, page) == {}
        item.discovered = True
        assert resolver(tmp_path, page)[template_id] == art / filename
        item.template_id = "regular"
        assert resolver(tmp_path, page)["regular"] == tmp_path / "original.png"
    assert sp_stage.stage_asset("../mygo", "pig.png") is None
    assert sp_stage.stage_asset(SPEC.band, "../pig.png") is None


def check_animation(image, stage_color, point):
    assert image.mime_type == "image/gif" and image.frame_count == 2 and image.total_duration_ms == 240
    with Image.open(BytesIO(b64decode(image.image_base64))) as frames:
        assert frames.size == (1128, 1450) and frames.info["loop"] == 0
        for i, color in enumerate((stage_color, (255, 255, 0))):
            frames.seek(i)
            rgb = frames.convert("RGB")
            assert rgb.getpixel(point) == color
            assert rgb.getpixel((700, 300)) == (255, 255, 255)
            assert frames.info["duration"] == (80, 160)[i]


@pytest.mark.asyncio
async def test_debut_keeps_original_card_and_only_plays_in_bonus_slot(art, cap):
    renderer = PigCatcherRenderer(cap, _options())
    preview = await renderer.sp_image_preview(art / "missing.png", band=SPEC.band)
    assert preview.startswith("data:image/")
    bonus = dict(
        band=SPEC.band,
        name=SPEC.pig_name,
        image_data_url=preview,
        first=True,
        short_code="SP42",
        achievement=SPEC.achievement,
        frame=SPEC.frame,
        remaining=4,
        dessert=DISH.name,
    )
    card = await renderer.render_sp_pig_card(replace(PIG, sp_bonus=bonus), art / "dish.png")
    html = cap.calls[-1][0]
    assert all(part in html for part in ("上流猪", "ABCDEF", "SP42", SPEC.pig_name, DISH.name))
    check_animation(card, (0, 0, 255), (200, 1080))
    bonus["image_data_url"] = ""
    hidden = await renderer.render_sp_pig_card(replace(PIG, sp_bonus=bonus), art / "dish.png")
    assert hidden.mime_type == "image/png"


@pytest.mark.asyncio
async def test_detail_stage_and_fallbacks(art, cap):
    renderer = PigCatcherRenderer(cap, _options())
    pig = replace(PIG, sp_band=SPEC.band, display_name=SPEC.pig_name, rarity=6)
    check_animation(await renderer.render_sp_pig_card(pig, None), (255, 0, 0), (200, 350))
    food = m.FoodCardViewModel(
        "美食详情",
        DISH.name,
        "小麦",
        6,
        "传说",
        "FDR123",
        DISH.description,
        4.5,
        "适中",
        128,
        "今天",
        SPEC.pig_name,
        DISH.description,
        "contain",
        True,
        False,
        "PNG",
        sp_band=SPEC.band,
    )
    check_animation(await renderer.render_sp_food_card(food, None), (0, 128, 0), (200, 350))
    assert "/吃菜 " + DISH.name in cap.calls[-1][0]
    limited = PigCatcherRenderer(cap, _options(max_animation_bytes=1024))
    assert not (await limited.render_sp_food_card(food, None)).is_animated
    (art / "pig.gif").write_bytes(b"broken")
    assert not (await renderer.render_sp_pig_card(pig, None)).is_animated
    (art / "dish.gif").unlink()
    assert not (await renderer.render_sp_food_card(food, None)).is_animated
    assert not (await renderer.render_sp_pig_card(replace(pig, media_visible=False), art / "pig.png")).is_animated
    assert "素材授权已撤回" in cap.calls[-1][0]


@pytest.mark.asyncio
async def test_mygo_release_art_renders_complete_receipts(cap):
    """实际随包素材须可解码，首获播一次，猪猪、甜品详情循环。"""
    renderer = PigCatcherRenderer(cap, _options())
    pig_path = sp_stage.pig_poster(SPEC.pig_name, 6, SPEC.template_id)
    dish_path = sp_stage.stage_asset(DISH.band, "dish.png")
    assert pig_path and dish_path
    for path in (pig_path, dish_path):
        with Image.open(path) as poster:
            assert poster.format == "PNG" and poster.width >= 480
            poster.verify()
    preview = await renderer.sp_image_preview(pig_path, band=SPEC.band)
    assert preview.startswith("data:image/")
    bonus = dict(
        band=SPEC.band,
        name=SPEC.pig_name,
        image_data_url=preview,
        first=True,
        short_code="SP42",
        achievement=SPEC.achievement,
        frame=SPEC.frame,
        remaining=4,
        dessert=DISH.name,
    )
    pig = replace(PIG, sp_band=SPEC.band, display_name=SPEC.pig_name, rarity=6)
    food = m.FoodCardViewModel(
        "美食详情",
        DISH.name,
        "小麦",
        6,
        "传说",
        "FDR123",
        DISH.description,
        4.5,
        "适中",
        128,
        "今天",
        SPEC.pig_name,
        DISH.description,
        "contain",
        True,
        False,
        "PNG",
        sp_band=SPEC.band,
    )
    for movie, receipt, loop in (
        ("debut.gif", await renderer.render_sp_pig_card(replace(PIG, sp_bonus=bonus), pig_path), None),
        ("pig.gif", await renderer.render_sp_pig_card(pig, pig_path), 0),
        ("dish.gif", await renderer.render_sp_food_card(food, dish_path), 0),
    ):
        assert receipt.is_animated and receipt.byte_length <= 7 * 1024 * 1024
        assert receipt.loop_count == loop
        with Image.open(pig_path.parent / movie) as source:
            assert receipt.total_duration_ms == sum(frame.info["duration"] for frame in ImageSequence.Iterator(source))
