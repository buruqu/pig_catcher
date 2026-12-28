"""百科说明与实际开放时间、巡演入口、公共剪影一致。"""

from base64 import b64decode
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from pig_catcher.commands.tour import parse_tour_request
from pig_catcher.domain.christmas import CHRISTMAS_END, CHRISTMAS_START, SANTA_PIG_ID
from pig_catcher.domain.food_lottery import HINA_PIG_TEMPLATE_ID
from pig_catcher.domain.mid_autumn import MID_AUTUMN_END, MID_AUTUMN_PIG_IDS, MID_AUTUMN_START
from pig_catcher.domain.mirrors import MIRRORS
from pig_catcher.domain.pig_sources import source_for
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.special_content import KFC_PIG_TEMPLATE_ID
from pig_catcher.rendering.pig_shadows import _masks, silhouette


def _entry(key, name="测试猪", collection=""):
    return SimpleNamespace(
        template_id=key, display_name=name, collection_id=collection, collection_name="",
        rarity=5, is_public=True, discovered=False,
    )


@pytest.mark.parametrize(
    ("template", "start", "end"),
    [
        (SANTA_PIG_ID, CHRISTMAS_START, CHRISTMAS_END),
        *((key, MID_AUTUMN_START, MID_AUTUMN_END) for key in MID_AUTUMN_PIG_IDS),
    ],
)
def test_festival_boundaries(template, start, end):
    pig = _entry(template)
    tiny = timedelta(microseconds=1)
    assert source_for(pig, now=start - tiny).label == "尚未开始"
    for instant in (start, end - tiny):
        active = source_for(pig, now=instant.astimezone(UTC))
        assert "50%" in active.condition and active.action == "/抓猪"
    assert source_for(pig, now=end).label == "活动已结束"


def test_thursday_and_feature_flags():
    pig = _entry(KFC_PIG_TEMPLATE_ID)
    thursday = datetime(2026, 12, 23, 16, tzinfo=UTC)
    assert source_for(pig, now=thursday - timedelta(seconds=1)).label == "等到周四"
    assert source_for(pig, now=thursday).action == "/抓猪"
    assert source_for(pig, now=thursday + timedelta(days=1)).label == "等到周四"
    assert source_for(pig, now=thursday, catching_enabled=False).label == "抓猪已关闭"


@pytest.mark.parametrize("band", sorted(SP_BANDS))
def test_action_targets_the_exact_band_and_its_own_silhouette(band):
    spec = SP_BANDS[band]
    pig = _entry(spec.template_id, spec.pig_name, "sp")
    now = CHRISTMAS_START
    step = source_for(pig, now=now)
    request = parse_tour_request(step.action.removeprefix("/猪猪巡演 "))
    assert request.action == "auto_tour" and request.args["theme"] == band
    assert source_for(pig, now=now, tour_enabled=False).label == "巡演已关闭"
    assert silhouette(pig) and silhouette(pig) != silhouette(_entry(spec.template_id))


def test_public_masks_are_distinct_one_bit_images_and_hide_no_source_art():
    masks = _masks()
    assert "mirror:clock" in masks and HINA_PIG_TEMPLATE_ID in masks
    assert len(masks) >= 200 and len(set(masks.values())) == len(masks)
    for raw in masks.values():
        with Image.open(BytesIO(b64decode(raw, validate=True))) as image:
            assert image.mode == "1" and image.format == "PNG"
            assert image.width <= 184 and image.height <= 152
            assert image.getextrema() == (0, 255)
    private = _entry(HINA_PIG_TEMPLATE_ID)
    private.is_public = False
    assert not silhouette(private)
    private.is_public = private.discovered = True
    assert not silhouette(private)

@pytest.mark.parametrize("key", sorted(MIRRORS))
def test_mirror_conditions_and_masks(key, monkeypatch):
    spec = MIRRORS[key]
    pig = _entry(f"pig-mirror-{key}", spec.name, "mirror")
    source = source_for(pig, now=CHRISTMAS_START)
    if key == "alice":
        assert source.condition == spec.condition and source.action == "/抓猪状态"
        assert "10%" in source.condition and "30%" in source.condition
        assert "不能用线索追踪" in source.tip and "存档点苏打冻" in source.tip
    else:
        assert source.condition == spec.condition and source.action == f"/猪猪派遣 自动 {spec.route}"
        assert spec.clue in source.tip and "0.03%" in source.tip and "0.15%" in source.tip
        if key == "clock":
            assert "不能点名" in source.tip and "0.08%" not in source.tip
            assert all(x in source.condition for x in ("09:47", "21:47", "9：47"))
        else:
            assert "0.08%" in source.tip
    monkeypatch.setattr("pig_catcher.rendering.pig_shadows._masks", lambda: {f"mirror:{key}": "mask"})
    assert silhouette(pig) == "data:image/png;base64,mask"
    pig.discovered = True
    assert not silhouette(pig)
