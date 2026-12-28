"""十团已登记装扮的静态贴纸。原矢量外观可独立使用，缺图不影响其它部件。"""

import base64
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from ..domain.sp_bands import SP_BANDS
from ..domain.sp_desserts import SP_DESSERTS

LONG_DESSERTS = frozenset(dish.name for dish in SP_DESSERTS.values() if len(dish.name) > 7)

_ROOT = Path(__file__).with_name("sp_outfits")
_PARTS = frozenset({"title", "badge", "portrait", "scene"})
_MAX_BYTES = 256 * 1024


@lru_cache(maxsize=1)
def _index() -> dict:
    try:
        manifest = json.loads((_ROOT / "index.json").read_text(encoding="utf-8"))
        return manifest if isinstance(manifest, dict) else {}
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=40)
def _webp(band: str, part: str) -> str:
    try:
        spec = _index()[band][part]
        path = _ROOT / f"{band}.{part}.webp"
        if path.is_symlink() or not 0 < path.stat().st_size == spec["bytes"] <= _MAX_BYTES:
            return ""
        payload = path.read_bytes()
        if payload[:4] != b"RIFF" or payload[8:12] != b"WEBP":
            return ""
        if hashlib.sha256(payload).hexdigest() == spec["sha256"]:
            return "data:image/webp;base64," + base64.b64encode(payload).decode("ascii")
    except (OSError, KeyError, TypeError):
        pass
    return ""


def outfit_image(band: str, part: str) -> str:
    """只有固定团名和固定部位可以进入路径及缓存。"""
    if band not in SP_BANDS or part not in _PARTS:
        return ""
    return _webp(band, part)


def outfit_cover(band: str) -> dict:
    """整套背景要求场景和人物同时可用，避免空档或串团。"""
    portrait = outfit_image(band, "portrait")
    scene = outfit_image(band, "scene")
    if not portrait or not scene:
        return {}
    row = _index()[band]
    colors = {key: row.get(key) for key in ("ink", "body", "light")}
    width = row.get("bust_width")
    if not all(isinstance(value, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", value) for value in colors.values()):
        return {}
    if not isinstance(width, int) or not 120 <= width <= 240:
        return {}
    return dict(colors, portrait=portrait, scene=scene, width=width)


def clear_outfits() -> None:
    _index.cache_clear()
    _webp.cache_clear()
