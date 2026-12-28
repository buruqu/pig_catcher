"""公共图鉴仅下发一位轮廓遮罩，不向未发现的条目读取或传递原图。"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from ..domain.sp_bands import SP_BY_NAME

if TYPE_CHECKING:
    from ..services.gameplay import CatalogEntry


@lru_cache(maxsize=1)
def _masks() -> dict[str, str]:
    try:
        data = json.loads(Path(__file__).with_name("pig_shadows.json").read_bytes())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def silhouette(entry: CatalogEntry) -> str:
    if not entry.is_public or entry.discovered:
        return ""
    key = entry.template_id
    if entry.collection_id == "sp":
        spec = SP_BY_NAME.get(entry.display_name)
        if not spec or spec.template_id != key:
            return ""
        key = f"sp:{spec.band}"
    elif entry.collection_id == "mirror" and key.startswith("pig-mirror-"):
        key = "mirror:" + key.removeprefix("pig-mirror-")
    mask = _masks().get(key)
    return f"data:image/png;base64,{mask}" if isinstance(mask, str) and mask else ""
