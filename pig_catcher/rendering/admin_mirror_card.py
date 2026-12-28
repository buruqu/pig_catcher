"""猪管奇镜赠礼。仅从已提交的发放回执取数，整批共用一个动画槽。"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PIL import Image

from ..domain.dispatch import safe_display_name
from ..domain.errors import RenderError
from ..domain.mirror_outfits import MIRROR_SETS
from ..domain.mirrors import ALICE_DISH, MIRRORS
from ..domain.models import CommandReceipt
from ..domain.short_codes import is_valid_short_code
from ..services.mirror_catch import ART, mirror_art
from .cosmetics import cosmetic_detail
from .mirror_stage import mirror_animation
from .models import MediaSlot, RenderedImage

if TYPE_CHECKING:
    from .renderer import PigCatcherRenderer

_LOGGER = logging.getLogger(__name__)
_SLOT = MediaSlot(40, 40, 432, 432)


@dataclass(frozen=True, slots=True)
class _Row:
    key: str
    name: str
    edition: str
    first: bool
    dessert_code: str


def _read_grants(receipt: CommandReceipt) -> tuple[str, list[_Row]]:
    if receipt.result_type != "admin-mirror-grant":
        raise RenderError("需要猪管奇镜发放回执")
    try:
        data = json.loads(receipt.result_json)
    except (ValueError, TypeError) as exc:
        raise RenderError("奇镜发放回执无效") from exc
    grants = data.get("grants") if isinstance(data, dict) else None
    if not isinstance(grants, list) or len(grants) not in (1, len(MIRRORS)):
        raise RenderError("奇镜发放数量无效")
    rows = []
    seen = set()
    for item in grants:
        if not isinstance(item, dict):
            raise RenderError("奇镜发放明细无效")
        key = item.get("mirror_key", item.get("key"))
        first = item.get("first")
        number = item.get("edition_number")
        if (
            not isinstance(key, str) or key not in MIRRORS or key in seen or item.get("key", key) != key
            or not isinstance(first, bool) or type(number) is not int or not 1 <= number <= 99_999_999
        ):
            raise RenderError("奇镜猪或收藏号无效")
        seen.add(key)
        gift = item.get("dessert")
        code = ""
        if gift is not None:
            if not (key == "alice" and first and isinstance(gift, dict) and gift.get("name") == ALICE_DISH):
                raise RenderError("奇镜附赠美食无效")
            code = gift.get("short_code")
            if not isinstance(code, str) or not is_valid_short_code(code):
                raise RenderError("奇镜附赠美食编号无效")
        rows.append(_Row(key, MIRRORS[key].name, f"{number:08d}", first, code))
    player_id = str(data.get("target_player_id") or "")
    name = data.get("target_display_name")
    name = " ".join(name.split()) if isinstance(name, str) else ""
    player = safe_display_name(name if name != player_id else "", player_id.rsplit(":", 1)[-1])
    return player, rows


def _decoration(key: str, kind: str) -> str:
    if key not in MIRROR_SETS:
        return ""
    try:
        detail = cosmetic_detail(f"{kind}-mirror-{key}", kind=kind)
        if kind == "frame":
            # 选无人物的舞台底图，避免横向裁切把贴纸截成半张脸。
            scene = detail.get("concert", {})
            return scene.get("preview_night") or scene.get("upper") or detail.get("stage_data_url", "")
        return detail.get("image_data_url", "")
    except (OSError, ValueError) as exc:
        _LOGGER.warning("奇镜装扮图暂缺，保留装扮名称（%s）", type(exc).__name__)
        return ""


async def render_admin_mirror_grant(renderer: PigCatcherRenderer, receipt: CommandReceipt) -> RenderedImage:
    """首获爱丽丝优先展示随猪赠礼，否则先展示新获得的一款。"""
    player, rows = _read_grants(receipt)
    lead = next((row for row in rows if row.first and row.key == "alice"), None)
    if not lead:
        lead = next((row for row in rows if row.first), rows[0])
    previews = {}
    for row in rows:
        poster = mirror_art("pig-mirror-" + row.key)
        if poster and not poster.is_symlink():
            previews[row.key] = await renderer._optional_preview(
                poster, is_animated=False, max_side=512 if row is lead else 288, quality=95,
            )
    dish = ART / "alice_dish.png"
    if lead.dessert_code and dish.is_file() and not dish.is_symlink():
        previews["dish"] = await renderer._optional_preview(dish, is_animated=False, max_side=160, quality=95)
    base = await renderer._render_template(
        "admin_mirror_grant.html", player=player, lead=lead, others=[row for row in rows if row is not lead],
        previews=previews, slot=_SLOT, outfits=MIRROR_SETS, dish_name=ALICE_DISH,
        wearable=any(row.key in MIRROR_SETS for row in rows),
        decorations={kind: _decoration(lead.key, kind) for kind in ("frame", "title", "badge")},
    )
    if not previews.get(lead.key):
        return base
    try:
        slot = renderer._animation_base(base, _SLOT).media_slot
        async with renderer._preprocess_semaphore:
            return await asyncio.to_thread(
                mirror_animation, base, series="mirror:" + lead.key, slot=slot, debut=lead.first,
                max_bytes=renderer.options.max_animation_bytes,
            )
    except (
        RenderError, OSError, EOFError, ValueError, SyntaxError, OverflowError, Image.DecompressionBombError,
    ) as exc:
        _LOGGER.warning("奇镜赠礼演出不可用，保留整批静态图（%s）", type(exc).__name__)
        return base
