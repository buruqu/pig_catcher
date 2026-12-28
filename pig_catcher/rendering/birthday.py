"""群生日贺图。只接收已登记成员和当次可用的本地猪图，不读取玩家或发奖账本。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from ..domain.birthdays import BIRTHDAYS, Birthday
from ..domain.errors import RenderError
from ..domain.sp_bands import SP_BANDS
from ..domain.tour_catalog import THEME_ALIASES
from .birthday_palette import STYLES
from .models import RenderedImage

if TYPE_CHECKING:
    from .renderer import PigCatcherRenderer

_CAKES = Path(__file__).resolve().with_name("birthday_art")


def birthday_cake_path(identity: str) -> Path:
    """仅从生日白名单定位成品，不从指令、昵称或玩家输入拼接路径。"""
    if identity not in BIRTHDAYS:
        raise ValueError("生日蛋糕未登记")
    path = _CAKES / f"{identity}.png"
    if path.resolve() != path or not path.is_file():
        raise RenderError("本地生日蛋糕素材不可用")
    return path


def _encounter(band: str) -> str:
    spec = SP_BANDS.get(band)
    if not spec:
        return "随机乐队 SP"
    short = THEME_ALIASES[band][0].upper().removesuffix("团")
    return f"{short}团 {spec.pig_name}"


async def render_birthday(
    renderer: PigCatcherRenderer,
    *,
    birthdays: Sequence[Birthday],
    pig_paths: Mapping[str, Path],
    message: str = "",
) -> RenderedImage:
    """为同一天的一位或两位寿星生成静态贺图。祝词按换行分段，模板自动转义。"""
    people = tuple(birthdays)
    if (
        len(people) not in {1, 2}
        or len({b.identity for b in people}) != len(people)
        or len({(b.month, b.day) for b in people}) != 1
        or any(b != BIRTHDAYS.get(b.identity) for b in people)
    ):
        raise ValueError("贺图需要同一天的 1 到 2 位不同寿星")
    gifts = []
    for b in people:
        source = pig_paths.get(b.identity)
        if not source or not Path(source).is_file():
            raise RenderError(f"缺少{b.pig_name}的生日立绘")
        pig = await renderer._optional_preview(Path(source), is_animated=True, max_side=960, quality=96)
        cake = await renderer._optional_preview(
            birthday_cake_path(b.identity), is_animated=False, max_side=800, quality=96
        )
        if not pig or not cake:
            raise RenderError(f"{b.character}的生日素材无法解码")
        gifts.append({
            "who": b, "pig": pig, "cake": cake, "sp": _encounter(b.band),
            "color": STYLES[b.identity].icing, "accent": STYLES[b.identity].trim,
        })

    lead = people[0]
    names = "、".join(b.character for b in people)
    paragraphs = tuple(line.strip() for line in message.splitlines() if line.strip())
    if not paragraphs:
        paragraphs = (f"今天是{names}的生日。一起吹蜡烛、分蛋糕，把美好的心愿留给新的一岁！",)
    return await renderer._render_template(
        "birthday.html", names=names, gifts=gifts, date=f"{lead.month:02d}.{lead.day:02d}",
        paragraphs=paragraphs, twin=len(people) == 2,
    )
