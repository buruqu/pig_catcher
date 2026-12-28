"""用几何色块检查奇镜演出，不读玩家图片。"""

import base64
from io import BytesIO

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageSequence

from pig_catcher.rendering.mirror_stage import mirror_animation
from pig_catcher.rendering.models import MediaSlot, RenderedImage
from pig_catcher.rendering.sp_stage import stage_slot


def _card():
    card = Image.new("RGB", (1128, 680), "#fbefef")
    draw = ImageDraw.Draw(card)
    draw.ellipse((75, 202, 472, 602), fill="#efe8ff", outline="#442a78", width=8)
    draw.rectangle((575, 326, 960, 368), fill="#2c2132")
    stream = BytesIO()
    card.save(stream, format="PNG")
    raw = stream.getvalue()
    return card, RenderedImage(base64.b64encode(raw).decode("ascii"), "image/png", *card.size, len(raw))


@pytest.mark.parametrize("slot", [None, MediaSlot(36, 50, 156, 84)])
@pytest.mark.parametrize("series", ["mirror:clock", "mirror:storm", "mirror:mist", "mirror:alice"])
def test_mirror_stage(slot, series):
    card, base = _card()
    area = slot or stage_slot(base, bonus=False)
    x, y, w, h = area.x, area.y, area.width, area.height
    posters = []
    for debut in (False, True):
        result = mirror_animation(base, debut=debut, max_bytes=1024 * 1024, slot=slot, series=series)
        assert result.mime_type == "image/gif"
        raw = base64.b64decode(result.image_base64)
        assert len(raw) == result.byte_length <= 1024 * 1024
        with Image.open(BytesIO(raw)) as gif:
            assert gif.info.get("loop") == result.loop_count == (None if debut else 0)
            assert gif.n_frames == result.frame_count > 1
            posters.append(gif.convert("RGB"))
            previous = None
            total = 0
            for frame in ImageSequence.Iterator(gif):
                total += frame.info["duration"]
                rgb = frame.convert("RGB")
                if previous is not None:
                    assert ImageChops.difference(previous, rgb).getbbox()
                previous = rgb
                diff = ImageChops.difference(card, rgb)
                left, top, right, bottom = diff.getbbox()
                assert left >= x and top >= y and right <= x + w and bottom <= y + h
                edge = round(min(w, h) * 0.08)
                assert not diff.crop((x + edge, y + edge, x + w - edge, y + h - edge)).getbbox()
            assert total == result.total_duration_ms
    assert ImageChops.difference(*posters).getbbox()


def test_mirror_fallback():
    _, base = _card()
    assert mirror_animation(base, debut=False, max_bytes=1024) is base
    assert mirror_animation(base, debut=True, max_bytes=99999, slot=MediaSlot(-1, 5, 80, 80)) is base
    gif = mirror_animation(base, debut=True, max_bytes=1024 * 1024)
    assert mirror_animation(gif, debut=False, max_bytes=1024 * 1024) is gif


@pytest.mark.parametrize("debut", [False, True])
def test_distinct_series(debut):
    _, base = _card()
    posters = []
    for series in ("mirror:clock", "mirror:storm", "mirror:mist", "mirror:alice"):
        result = mirror_animation(base, debut=debut, max_bytes=1024 * 1024, series=series)
        with Image.open(BytesIO(base64.b64decode(result.image_base64))) as gif:
            posters.append(gif.convert("RGB").crop((38, 164, 518, 644)))
        if series == "mirror:clock":
            assert result == mirror_animation(base, debut=debut, max_bytes=1024 * 1024)
    for index, poster in enumerate(posters):
        for other in posters[:index]:
            assert ImageChops.difference(poster, other).convert("L").histogram()[0] < 480 * 480 - 1000
