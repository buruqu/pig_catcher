"""奇镜演出。静态卡只量化一次，后续帧共用色表并透明跳过画芯。"""

from __future__ import annotations

import base64
import math
from io import BytesIO

from PIL import GifImagePlugin, Image, ImageDraw, ImageFont

from .models import MediaSlot, RenderedImage
from .sp_stage import stage_slot

_GOLD, _LIGHT, _AQUA, _LILAC, _ROSE, _INK, _CLEAR = range(249, 256)
_COLORS = [247, 190, 91, 255, 252, 219, 119, 240, 245, 180, 160, 255, 255, 158, 198, 57, 49, 94, 0, 0, 0]


def _border(frame: Image.Image, phase: float, debut: bool) -> None:
    draw = ImageDraw.Draw(frame)
    w, h = frame.size
    unit = min(w, h) / 480
    line = max(1, round(unit * 1.5))
    radius = round(42 * unit)
    inset = round(12 * unit)
    box = (inset, inset, w - inset - 1, h - inset - 1)
    draw.rounded_rectangle(box, radius, outline=_GOLD, width=line)
    # 棱镜切面与沿边移动的高光。
    for corner in range(4):
        x, y = (inset, inset + radius) if corner % 2 == 0 else (w - inset - 1, w - inset - radius - 1)
        top = corner < 2
        a, b = (inset, inset + radius) if top else (h - inset - 1, h - inset - radius - 1)
        color = (_AQUA, _ROSE, _LILAC, _AQUA)[corner]
        draw.line([(x, b), (y, a)], fill=color, width=2 * line)
        draw.line([(x, b), ((x + y) // 2, (a + b) // 2)], fill=_LIGHT, width=line)
    for side in range(4):
        length = w if side % 2 == 0 else h
        t = (phase + side * 0.25 + (0.125 if debut else 0)) % 1
        cx = round(length * (0.5 - 0.33 * math.cos(math.tau * t)))
        for step in range(-5, 6):
            p = cx + round(step * 5 * unit)
            size = max(1, round((6 - abs(step)) * unit))
            x, y = [(p, inset), (w - inset - 1, p), (p, h - inset - 1), (inset, p)][side]
            draw.ellipse((x - size, y - size, x + size, y + size), fill=_AQUA if side % 2 else _LILAC)
        x, y = [(cx, inset), (w - inset - 1, cx), (cx, h - inset - 1), (inset, cx)][side]
        r = max(2, round((12 if debut else 9) * unit))
        draw.ellipse((x - r, y - r, x + r, y + r), outline=_GOLD if debut else _AQUA, width=line)
        draw.polygon(
            [
                (x, y - r),
                (x + line, y - line),
                (x + r, y),
                (x + line, y + line),
                (x, y + r),
                (x - line, y + line),
                (x - r, y),
                (x - line, y - line),
            ],
            fill=_LIGHT,
        )
    for i in range(-10, 11):
        x = round(w / 2 + i * 11 * unit)
        height = round((12 if i % 5 == 0 else 6) * unit)
        draw.line((x, inset, x, inset + height), fill=_GOLD, width=line)
    if debut and unit >= 0.5:
        font = ImageFont.load_default(size=round(17 * unit))
        y = h - round(17 * unit)
        draw.rounded_rectangle(
            (w // 2 - round(34 * unit), h - round(30 * unit), w // 2 + round(34 * unit), h - round(4 * unit)),
            round(12 * unit),
            fill=_INK,
            outline=_GOLD,
            width=line,
        )
        draw.text((w // 2, y), "9:47", font=font, anchor="mm", fill=_LIGHT)


def _weather(frame: Image.Image, phase: float, debut: bool, *, mist: bool) -> None:
    draw = ImageDraw.Draw(frame)
    w, h = frame.size
    u = min(w, h) / 480
    stroke = max(1, round(2 * u))
    pad = round(15 * u)
    draw.rounded_rectangle(
        (pad, pad, w - pad - 1, h - pad - 1),
        round((46 if mist else 24) * u),
        outline=_AQUA if mist else _LILAC,
        width=stroke,
    )
    for side in range(4):
        length = h if side % 2 else w
        angle = math.tau * (phase + side / 4 + (0.125 if debut else 0))
        center = length * (0.5 + 0.29 * math.sin(angle))

        def point(dx: float, dy: float, origin: float = center, edge: int = side) -> tuple[int, int]:
            a, b = round(origin + dx * u), round((15 + dy) * u)
            return ((a, b), (w - 1 - b, a), (w - 1 - a, h - 1 - b), (b, h - 1 - a))[edge]

        if mist:
            # 两缕错开的雾线托起水滴，嫩芽固定在边缘。
            for offset in (-6, 6):
                draw.line(
                    [point(i, offset + 3 * math.sin(i / 16 + angle)) for i in range(-66, 67, 4)],
                    fill=_LIGHT if offset < 0 else _LILAC,
                    width=stroke,
                )
            for sign in (-1, 1):
                draw.polygon(
                    [point(sign * a, b, length / 2) for a, b in [(0, 6), (5, -5), (21, -10), (16, 1)]],
                    fill=_ROSE if sign < 0 else _INK,
                )
            r = max(2, round((8 if debut else 6) * u))
            x, y = point(0, 3 * math.cos(angle))
            draw.ellipse((x - r, y - r, x + r, y + r), fill=_AQUA, outline=_INK, width=stroke)
            draw.ellipse((x - r // 2, y - r // 2, x, y), fill=_LIGHT)
        else:
            bolt = [
                point(a, b) for a, b in [(-76, 0), (-38, -8), (-44, 5), (-15, -3), (15, 4), (38, -6), (33, 8), (76, 0)]
            ]
            draw.line(bolt, fill=_INK, width=stroke * 3)
            draw.line(bolt, fill=_LIGHT if debut else _AQUA, width=stroke)
            size = 13 if debut else 10
            for sign, color in ((-1, _AQUA), (1, _LILAC)):
                draw.polygon([point(-20, 0), point(0, sign * size), point(20, 0)], fill=color, outline=_LIGHT)
            draw.line([point(0, -size), point(6, 0), point(0, size)], fill=_LIGHT, width=stroke)


def _pixel_hearts(frame: Image.Image, phase: float, debut: bool) -> None:
    """四角存档心依次点亮。飞星只经过画框，不遮住猪猪。"""
    draw = ImageDraw.Draw(frame)
    w, h = frame.size
    scale = min(w, h)
    unit = max(1, scale // 148)
    inset = max(2, round(scale * 0.032))
    bounds = (inset, inset, w - 1 - inset, h - 1 - inset)
    draw.rounded_rectangle(bounds, radius=3 * unit, outline=_INK, width=2 * unit)
    draw.rounded_rectangle(bounds, radius=3 * unit, outline=_AQUA, width=unit)
    heart = ("0110110", "1111111", "1111111", "0111110", "0011100", "0001000")
    for i, (x, y) in enumerate(((inset, inset), (w-inset, inset), (w-inset, h-inset), (inset, h-inset))):
        color = (_GOLD if phase * 4 >= i else _LILAC) if debut else (_ROSE if (phase * 4 - i) % 4 < 1 else _AQUA)
        draw.rounded_rectangle((x-5*unit, y-4*unit, x+5*unit, y+4*unit), radius=2*unit, fill=_INK)
        for row, bits in enumerate(heart):
            for col, bit in enumerate(bits):
                if bit == "1":
                    px, py = x + (col - 3) * unit, y + (row - 3) * unit
                    fill = _LIGHT if (row, col) == (1, 1) else color
                    draw.rectangle((px, py, px + unit - 1, py + unit - 1), fill=fill)
    for j in range(6):
        t = (phase + j / 6) % 1
        dx, dy = round((w-2*inset) * t), round((h-2*inset) * t)
        for x, y in ((inset+dx, inset), (w-inset-dx, h-inset), (inset, h-inset-dy), (w-inset, inset+dy)):
            radius = unit * (3 if debut else 2)
            draw.line((x-radius, y, x+radius, y), fill=_LIGHT, width=unit)
            draw.line((x, y-radius, x, y+radius), fill=_GOLD, width=unit)


def mirror_animation(
    base: RenderedImage, *, debut: bool, max_bytes: int, slot: MediaSlot | None = None, series: str = "mirror:clock"
) -> RenderedImage:
    slot = slot or stage_slot(base, bonus=False)
    x, y, w, h = slot.x, slot.y, slot.width, slot.height
    limit = min(max_bytes, 7 * 1024 * 1024)
    if (
        base.mime_type != "image/png"
        or base.frame_count != 1
        or min(x, y) < 0
        or min(w, h) < 64
        or x + w > base.width
        or y + h > base.height
        or base.width * base.height > 8_000_000
        or w * h > 1_500_000
        or limit < 800
    ):
        return base
    try:
        with Image.open(BytesIO(base64.b64decode(base.image_base64, validate=True))) as source:
            if source.format != "PNG" or source.size != (base.width, base.height) or source.is_animated:
                return base
            canvas = source.convert("RGB").quantize(colors=_GOLD)
    except (ValueError, OSError, Image.DecompressionBombError):
        return base
    palette = (canvas.getpalette() or [])[: 3 * _GOLD]
    colors = _COLORS
    if series == "mirror:mist":
        colors = [255, 245, 177, 249, 255, 254, 129, 229, 222, 181, 221, 249, 151, 218, 104, 49, 160, 136, 0, 0, 0]
    canvas.putpalette(palette + [0] * (3 * _GOLD - len(palette)) + colors)
    strip = canvas.crop((x, y, x + w, y + h))
    margin = math.ceil(min(w, h) * 0.07)
    interior = (margin, margin, w - margin, h - margin)
    durations = [90] * 19 + [900] if debut else [150] * 24
    loop = None if debut else 0
    stream = BytesIO()
    for i, duration in enumerate(durations):
        frame = strip.copy()
        if series == "mirror:alice":
            _pixel_hearts(frame, i / len(durations), debut)
            if i == 0:
                frame.paste(strip.crop(interior), interior)
        elif series in ("mirror:storm", "mirror:mist"):
            _weather(frame, i / len(durations), debut, mist=series == "mirror:mist")
        else:
            _border(frame, i / len(durations), debut)
        if i == 0:
            canvas.paste(frame, (x, y))
            stream.writelines(GifImagePlugin.getheader(canvas, info={} if debut else {"loop": 0})[0])
            stream.writelines(GifImagePlugin.getdata(canvas, duration=duration, disposal=1))
        else:
            frame.paste(_CLEAR, interior)
            stream.writelines(
                GifImagePlugin.getdata(frame, offset=(x, y), transparency=_CLEAR, duration=duration, disposal=1)
            )
        if stream.tell() >= limit:
            return base
    stream.write(b";")
    raw = stream.getvalue()
    with Image.open(BytesIO(raw)) as output:
        if output.n_frames != len(durations) or output.info.get("loop") != loop:
            return base
        output.seek(len(durations) - 1)
        output.load()
    return RenderedImage(
        base64.b64encode(raw).decode("ascii"),
        "image/gif",
        base.width,
        base.height,
        len(raw),
        len(durations),
        sum(durations),
        loop,
    )
