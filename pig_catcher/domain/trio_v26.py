"""Battle 26 西西、流萤、三月七的分档点数。正向出招的通用等级由引擎另计。"""

from dataclasses import replace
from functools import lru_cache

from .xixi_battle_catalog import XIXI_FORM_EMPEROR

MARK_BONUS = 18
ENTRY_BONUS = 8
FIRST_COUNTER_BONUS = (0, 2, 4, 6, 8, 10)

_XIXI = {"surge": 11, "prison": 14, "overload": 20, "attack": 13, "realm-warp": 18}
_FIREFLY = {
    "firefly-crimson-cocoon": (24, 25, 26, 27, 28, 29),
    "sam-skyfire-bombardment": (44, 46, 48, 50, 52, 54),
    "sam-bottom-fire-slash": (44, 46, 48, 50, 52, 54),
    "sam-deathstar-overload": (52, 54, 56, 58, 60, 62),
    "sam-ignite-star-sea": (56, 58, 60, 62, 64, 66),
    "firefly-falling-sky": (72, 75, 78, 81, 84, 87),
}
_FIREFLY_REDUCTION = {
    "firefly-dream-destination": (32, 33, 34, 35, 36, 37),
    "sam-skyfire-bombardment": (20, 21, 22, 23, 24, 25),
    "sam-deathstar-overload": (28, 29, 30, 31, 32, 33),
    "firefly-falling-sky": (40, 41, 42, 43, 44, 45),
}
_MARCH = {
    "arrow": (60, 61, 62, 64, 65, 66),
    "shield": (20, 20, 21, 21, 22, 22),
    "freeze": (100, 102, 104, 106, 108, 110),
    "cleanse": (30, 31, 31, 32, 32, 33),
    "sword": (70, 71, 73, 74, 76, 77),
    "tea": (20, 20, 21, 21, 22, 22),
    "hero": (110, 112, 114, 117, 119, 121),
    "surprise": (20, 20, 21, 21, 22, 22),
    "memory": (50, 51, 52, 53, 54, 55),
    "daylight": (0, 0, 0, 0, 0, 0),
    "domain": (80, 82, 83, 85, 86, 88),
    "candle": (30, 31, 31, 32, 32, 33),
}


def _xixi(move):
    key = move.move_id.removeprefix("xixi-")
    gain = _XIXI.get(key, 0)
    description = move.description
    if key == "overload":
        description = (f"手抽清空额外出现权重，消耗标记额外+{MARK_BONUS}。本轮至少2次时尝试下轮+1招，"
                       "与领域共用每轮最多+1。")
    elif key == "attack":
        description = f"胜率+{gain}。"
    return replace(move, gain=gain, description=description)


def _firefly(move, level):
    key = move.move_id
    gain = _FIREFLY[key][level] if key in _FIREFLY else 0
    reduction = _FIREFLY_REDUCTION[key][level] if key in _FIREFLY_REDUCTION else 0
    descriptions = {
        "firefly-crimson-cocoon": (
            f"燃芯+1，下次萨姆技+20。本轮未变身时下轮萨姆抽取权重+0.25。残梦自己+{16 + level}、对手-16、溃败+1。"
        ),
        "firefly-dream-destination": (
            "本轮力竭权重-0.2，燃芯+1，对手本轮有增益时再-16。残梦对手-20、溃败+1，自身力竭-0.15，"
            "对手原有至少2层溃败时其力竭+0.15。"
        ),
        "firefly-firefly-flame": (
            "燃芯+1，再抽两招择优打出一招。流萤技再获1燃芯、领域战权重+0.2，萨姆技立即变身、该招+20、溃败+1。"
            "残梦只抽一招，萨姆技+24，流萤技触发半效残梦，不获燃芯。"
        ),
        "firefly-silent-galaxy": (
            "对手本轮正向增益减半，自身力竭权重-0.25，燃芯+1。对手权重较高时再-16。"
            "本轮未变身时下轮萨姆抽取权重+0.1。残梦自身力竭-0.15，对手-16、溃败+1，原有至少2层溃败时其力竭+0.1。"
        ),
        "sam-skyfire-bombardment": "燃芯+1，溃败+1。直接变身时额外溃败+1。",
        "sam-bottom-fire-slash": "每层溃败另+10，本轮第一招萨姆技再使对手-16。溃败+1，直接变身时额外溃败+1。",
        "sam-deathstar-overload": (
            "溃败+1，原有至少2层则对手下轮-1招，原有3层再使其本轮力竭+0.15。直接变身时额外溃败+1。"
        ),
        "sam-ignite-star-sea": (
            "变身2轮、溃败+2，若因此达到3层则对手本轮力竭+0.15，自己下轮+1招。"
            f"已变身时改为自己+{40 + level}、对手-20、延长1轮、溃败+1。结算后清空燃芯。"
        ),
        "firefly-falling-sky": (
            "溃败+1。领域命中追加焦土陨击+24、对手本轮力竭+0.15，满3层时再-30、力竭再+0.2。"
            "结算后延长已有萨姆形态1轮，下轮对手溃败+1、自己+1招。"
        ),
    }
    description = descriptions[key]
    if "sam-skill" in move.tags:
        description += f"每颗燃芯、每层溃败各+10。每次变身首个有效萨姆攻击+{ENTRY_BONUS}。"
    return replace(move, gain=gain, opponent_reduction=reduction, description=description)


def _march(move, level):
    key = move.move_id.removeprefix("march-")
    description = move.description
    if key == "shield":
        description += f"每轮至多反击2次，每次+{25 + level}。"
        if level:
            description += f"首次实际耗盾反击另+{FIRST_COUNTER_BONUS[level]}。"
    elif key == "tea":
        description += f"本轮首次有效攻击触发师父追击+{30 + level}。"
    elif key == "hero":
        description += f"强化剑每段+{20 + level}。"
    elif key == "candle":
        description = "忆质+2，下次普通忆灵援招额外+15，只存一份，实际援招时消耗。"
    return replace(move, gain=_MARCH[key][level], description=description)


@lru_cache(maxsize=64)
def moves_for(fighter_id, form_id=None, level=0):
    """复用旧盘的技能标识、抽签、功能标签和排序，不改旧局。"""
    from .battle_catalog import FIREFLY_MOVES, MARCH_MOVES, XIXI_MOVES

    if type(level) is not int or not 0 <= level <= 5:
        raise ValueError("强化等级须为0至5")
    if fighter_id == "xixi":
        return tuple(_xixi(m) for m in XIXI_MOVES
                     if form_id != XIXI_FORM_EMPEROR or "xixi-equipment" not in m.tags)
    if fighter_id == "firefly":
        return tuple(_firefly(m, level) for m in FIREFLY_MOVES)
    if fighter_id == "march-seven":
        return tuple(_march(m, level) for m in MARCH_MOVES)
    raise ValueError("未定义该角色的战斗盘")
