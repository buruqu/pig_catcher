"""仅为已解锁的乐队限定卡提供舞台图和局部演出。"""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path

from PIL import GifImagePlugin, Image, ImageOps, ImageSequence

from ..domain.sp_bands import SP_BANDS, SP_BY_NAME
from .models import MediaSlot, RenderedImage

ART_ROOT = Path(__file__).with_name("sp_art")
_MAX_BYTES = 7 * 1024 * 1024


def stage_asset(band: str, filename: str) -> Path | None:
    """只接受已登记乐队和包内固定文件，拒绝跳转目录和外部路径。"""
    if band not in SP_BANDS or filename not in {"pig.png", "dish.png", "pig.gif", "dish.gif", "debut.gif"}:
        return None
    path = ART_ROOT / band / filename
    try:
        if path.is_file() and path.resolve() == path.absolute():
            return path
    except (OSError, RuntimeError):
        pass
    return None


def pig_poster(name: str, rarity: int, template_id: str | None = None) -> Path | None:
    spec = SP_BY_NAME.get(name)
    if not spec or rarity != 6 or (template_id is not None and spec.template_id != template_id):
        return None
    return stage_asset(spec.band, "pig.png")


def dessert_band(name: str, rarity: int, template_id: str | None = None) -> str:
    from ..domain.sp_desserts import DESSERT_BY_NAME

    spec = DESSERT_BY_NAME.get(name)
    if not spec or rarity != 6 or (template_id is not None and spec.template_id != template_id):
        return ""
    return spec.band


def stage_slot(base: RenderedImage, *, bonus: bool) -> MediaSlot:
    """详情沿用原卡槽，首获小舞台从底部定位，避开不定长的普通回执。"""
    scale = base.width / 1128
    if bonus:
        # cosmetic.css：底边 1 + 页脚 76 + 外距 26 + 内距 30 + 舞台留白 12。
        return MediaSlot(round(83 * scale), base.height - round(443 * scale), round(298 * scale), round(298 * scale))
    return MediaSlot(round(38 * scale), round(164 * scale), round(480 * scale), round(480 * scale))


def stage_animation(
    base: RenderedImage,
    source_path: Path,
    *,
    bonus: bool,
    max_bytes: int,
    missing_duration: int,
    slot: MediaSlot | None = None,
) -> RenderedImage:
    """第一帧保存整张回执，后续帧只覆盖舞台，文字与编号不做重复量化。"""
    slot = slot or stage_slot(base, bonus=bonus)
    max_bytes = min(max_bytes, _MAX_BYTES)
    if (
        slot.x < 0
        or slot.y < 0
        or slot.width < 1
        or slot.height < 1
        or slot.x + slot.width > base.width
        or slot.y + slot.height > base.height
        or base.width * base.height > 8_000_000
    ):
        return base
    # 仅处理受控的小舞台片源。按帧数与像素预算均匀采样，合并被跳过帧的延时。
    with Image.open(source_path) as source:
        if source.format != "GIF" or source.width * source.height > 1_500_000 or not 2 <= source.n_frames <= 240:
            return base
        count = source.n_frames
        target = min(count, 96, max(2, max_bytes * 3 // (2 * slot.width * slot.height)))
        loop = source.info.get("loop")
        lengths = [0] * target
        for index, frame in enumerate(ImageSequence.Iterator(source)):
            ms = int(frame.info.get("duration") or missing_duration)
            lengths[index * target // count] += max(10, round(ms / 10) * 10)
        stream = BytesIO()
        for i, duration in enumerate(lengths):
            source.seek((i * count + target - 1) // target)
            art = ImageOps.pad(source.convert("RGB"), (slot.width, slot.height), color="#242e4b")
            if not i:
                with Image.open(BytesIO(base64.b64decode(base.image_base64, validate=True))) as decoded:
                    if decoded.size != (base.width, base.height) or decoded.format != "PNG":
                        return base
                    canvas = decoded.convert("RGB")
                canvas.paste(art, (slot.x, slot.y))
                encoded = canvas.quantize(colors=256, method=Image.Quantize.MEDIANCUT)
                info = {"duration": duration}
                if loop is not None:
                    info["loop"] = loop
                stream.writelines(GifImagePlugin.getheader(encoded, info=info)[0])
                offset = (0, 0)
            else:
                encoded = art.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
                offset = (slot.x, slot.y)
            stream.writelines(
                GifImagePlugin.getdata(
                    encoded,
                    offset=offset,
                    duration=duration,
                    disposal=1,
                    include_color_table=bool(i),
                )
            )
            if stream.tell() >= max_bytes:
                return base
        stream.write(b";")
        raw = stream.getvalue()
    with Image.open(BytesIO(raw)) as output:
        if (
            output.format != "GIF"
            or output.size != (base.width, base.height)
            or output.n_frames != len(lengths)
            or output.info.get("loop") != loop
        ):
            return base
        output.seek(len(lengths) - 1)
        output.load()
    return RenderedImage(
        image_base64=base64.b64encode(raw).decode("ascii"),
        mime_type="image/gif",
        width=base.width,
        height=base.height,
        byte_length=len(raw),
        frame_count=len(lengths),
        total_duration_ms=sum(lengths),
        loop_count=loop,
    )
