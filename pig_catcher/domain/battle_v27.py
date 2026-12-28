"""Battle 27 只替换指定招式的基础点数。抽取、持续时间、保护和追加效果沿用 26。"""

from dataclasses import replace
from functools import lru_cache

from . import battle_v26

# 顺序为 +0 到 +5。通用强化点仍由结算引擎计入一次。
POINTS = {
    "daniya-staging-curtain": (69, 69, 70, 70, 71, 71),
    "daniya-staging-knock": (84, 84, 85, 85, 86, 86),
    "daniya-staging-flawless": (61, 61, 62, 62, 63, 63),
    "daniya-staging-collapse": (64, 64, 65, 65, 66, 66),
    "daniya-staging-timer": (90, 90, 91, 91, 92, 92),
    "daniya-disillusion-curtain": (135, 137, 140, 142, 145, 147),
    "daniya-disillusion-knock": (176, 179, 182, 186, 189, 192),
    "daniya-disillusion-collapse": (137, 139, 142, 144, 147, 149),
    "daniya-disillusion-flawless": (148, 151, 154, 156, 159, 162),
    "luoli-soba": (70, 72, 74, 76, 78, 80),
    "luoli-parfait": (62, 63, 66, 67, 69, 71),
    "luoli-mutsumi": (49, 50, 52, 53, 55, 56),
    "luoli-live": (80, 82, 85, 87, 90, 92),
    "asamu-bathe": (34, 35, 35, 36, 36, 37),
    "asamu-milk-tea": (76, 77, 78, 80, 81, 82),
    "asamu-prime": (119, 121, 123, 125, 127, 129),
    "asamu-pressure-king": (31, 31, 32, 32, 32, 33),
    "asamu-misfortune-transfer": (40, 41, 42, 43, 44, 44),
    "miumiu-observe": (51, 52, 53, 54, 55, 56),
    "miumiu-coupling": (60, 61, 62, 64, 65, 66),
    "miumiu-water-life": (46, 46, 46, 46, 46, 46),
    "miumiu-softening": (41, 41, 41, 41, 41, 41),
    "miumiu-rebuild": (52, 52, 52, 52, 52, 52),
    "miumiu-shallow": (49, 49, 49, 49, 49, 49),
    "miumiu-disturb": (62, 62, 62, 62, 62, 62),
    "sam-skyfire-bombardment": (44, 46, 48, 52, 56, 60),
    "sam-bottom-fire-slash": (44, 46, 48, 52, 56, 60),
    "sam-deathstar-overload": (52, 54, 56, 60, 64, 68),
    "sam-ignite-star-sea": (56, 58, 60, 64, 68, 72),
    "firefly-falling-sky": (72, 75, 78, 83, 88, 93),
}


def _tuned(move, level):
    points = POINTS.get(move.move_id)
    if points is None or points[level] == move.gain:
        return move
    # 旧版布景和幻灭的说明以本招数值开头，轮盘按本档点数另行展示。
    note = move.description.removeprefix(f"自身胜率+{move.gain}。")
    return replace(move, gain=points[level], description=note)


@lru_cache(maxsize=128)
def moves_for(fighter_id, form_id=None, level=0):
    moves = battle_v26.moves_for(fighter_id, form_id, level)
    return tuple(_tuned(move, level) for move in moves)
