"""Battle 26 新局直值。表内为每档招式本身的点数，通用等级只由主账本计一次。"""

from dataclasses import replace
from functools import lru_cache

from .battle_catalog import FIGHTERS_BY_ID

# 明确到每招、每级。表外的功能招式不因强化变为数值招。
POINTS = {
    "gojo": {
        "blue": (57, 59, 61, 62, 64, 66),
        "red": (88, 91, 94, 96, 99, 102),
        "blue-fist": (62, 64, 66, 68, 69, 71),
        "defense": (44, 45, 47, 48, 50, 51),
        "black-flash": (44, 45, 47, 48, 50, 51),
        "teleport": (62, 64, 66, 68, 69, 71),
        "purple": (106, 109, 112, 116, 119, 122),
        "void": (132, 136, 140, 145, 149, 153),
        "reverse": (62, 64, 66, 68, 69, 71),
        "unlimited-purple": (154, 159, 164, 169, 174, 179),
    },
    "sukuna": {
        "black-flash": (54, 55, 57, 59, 61, 63),
        "dismantle": (54, 55, 57, 59, 61, 63),
        "cleave": (80, 83, 86, 88, 91, 94),
        "furnace": (112, 116, 120, 124, 128, 131),
        "shrine": (187, 193, 200, 206, 212, 219),
        "reverse": (75, 77, 80, 83, 85, 88),
        "elbow": (37, 39, 40, 41, 43, 44),
        "net": (64, 66, 68, 71, 73, 75),
        "world-cutting-slash": (150, 155, 160, 165, 170, 175),
    },
    "asamu": {
        "asamu-bathe": (28, 29, 29, 30, 30, 31),
        "asamu-milk-tea": (66, 67, 68, 70, 71, 72),
        "asamu-sleep": (9, 9, 10, 10, 11, 11),
        "asamu-prime": (105, 107, 109, 111, 113, 115),
        "asamu-pressure-king": (26, 26, 27, 27, 27, 28),
        "asamu-misfortune-transfer": (36, 37, 38, 39, 40, 40),
        "asamu-milk-dragon": (25, 26, 26, 27, 27, 28),
        "asamu-tit-for-tat": (11, 11, 12, 12, 12, 12),
        "asamu-domain": (72, 73, 74, 76, 77, 78),
    },
    "yilu": {
        "yilu-vanguard": (12, 13, 13, 13, 14, 14),
        "yilu-defender": (5, 5, 5, 5, 6, 6),
        "yilu-domain": (80, 82, 84, 86, 88, 90),
    },
}
DESCRIPTIONS = {
    "blue": "蓄苍。苍、赫各命中一次可合流。",
    "blue-fist": "也可蓄苍。重复命中同色不能合流。",
    "red": "蓄赫。任一颜色可先手，有效至下轮末。",
    "purple": "合流 +32，赢下本轮可加重伤势。被挡也消耗。",
    "unlimited-purple": "合流 +32，赢下本轮可加重伤势。合流只存一份。",
    "defense": "挡下对方首个有效数值，每轮一次。",
    "furnace": "解或捌命中后，本轮首个灶·开额外 +8。",
    "asamu-sleep": "从下一招到下轮末每招 +5，重复睡觉只刷新期限。",
    "asamu-prime": "再抽两次，清除憋个大的临时权重。睡醒期间首次全盛再 +10。",
    "asamu-tit-for-tat": "落后时交换双方权重并追加 11 至 12 点，否则追加 112 至 124 点。",
    "yilu-vanguard": "再抽一次、指示物 +2，之后每招 +5。",
    "yilu-guard": "先得 1 指示物后消耗全部。消耗至少 8 个触发一次 +100 真伤，每轮一次。",
    "yilu-defender": "指示物 +1，70% 令敌随机一招数值归零并额外减 5。",
    "yilu-caster": "先得 3 指示物，每 6 个结算一组。不足时补 1 个，并按强化等级获得一次点数。",
    "yilu-sniper": "连射 1 至 10 枪，每枪独立判定获得或消耗指示物，消耗后加强后续枪。",
    "yilu-domain": "命中追加一份领域贡献，下轮多 1 招且各招 +3。",
}
GUARD = (12, 13, 13, 14, 14, 15)
CASTER = (98, 101, 104, 107, 110, 114)
SNIPER = (2, 2, 2, 3, 3, 3)
FOLLOWUP = (5, 5, 5, 5, 6, 6)


@lru_cache(maxsize=128)
def moves_for(fighter_id, form_id=None, level=0):
    if not 0 <= level <= 5:
        raise ValueError("战斗猪强化等级应在 0 到 5 之间")
    if fighter_id == "daniya":
        from . import daniya_v26

        if form_id is not None:
            return daniya_v26.moves_for(form_id, level=level)
        return tuple(m for f in FIGHTERS_BY_ID[fighter_id].forms for m in daniya_v26.moves_for(f.form_id, level=level))
    if fighter_id in {"luoli", "miumiu"}:
        from . import mirror_battle_v26

        return mirror_battle_v26.moves_for(fighter_id, level)
    if fighter_id in {"firefly", "xixi", "march-seven"}:
        from . import trio_v26

        return trio_v26.moves_for(fighter_id, form_id, level)
    definition = FIGHTERS_BY_ID[fighter_id]
    if fighter_id == "juejue":
        return definition.moves
    result = []
    for m in definition.moves:
        row = POINTS[fighter_id].get(m.move_id)
        note = DESCRIPTIONS.get(m.move_id, m.description)
        if m.move_id == "yilu-guard":
            note = f"每个指示物 +{GUARD[level]}。" + note
        if m.move_id == "yilu-caster":
            note = f"每组 +{CASTER[level]}。" + note
        if m.move_id == "yilu-sniper":
            note = f"每枪 +{SNIPER[level]}，每次消耗后续每枪再 +{FOLLOWUP[level]}。" + note
        result.append(replace(m, gain=row[level] if row else m.gain, gain_tenths=None, description=note))
    return tuple(result)


def start_round(player, current):
    if "asamu_awake_until" in player and player["asamu_awake_until"] < current:
        player["asamu_future_gain_bonus"] = 0
        player.pop("asamu_prime_ready", None)
    if player.get("gojo_color_until", 0) < current:
        player.pop("gojo_color", None)


# 普通受伤盘每 100 个基础单位重分配 8 个。后续仍执行原有减伤和保护。
FUSION_INJURY = {"light": -8, "heavy": 5, "exhausted": 3}


def settle_combos(state):
    """只认完成无视、抵挡和取整后的原生招。合流不修改抽取次数或已有茈的权重。"""
    for player in state["sides"]:
        fighter = player["snapshot"]["fighter_id"]
        if fighter not in {"gojo", "sukuna"}:
            continue
        slash = fired = False
        for event in player["turn"]["events"]:
            if event.get("effects_disabled") or event.get("mimic") or event.get("forced_milk_dragon"):
                continue
            move = event["move_id"]
            hit = event.get("balance", {}).get("effective_gain_after_interactions", 0) > 0
            bonus = 0
            if fighter == "gojo":
                if hit and move in {"blue", "blue-fist", "red"} and not player.get("gojo_fusion"):
                    color = "赫" if move == "red" else "苍"
                    if player.get("gojo_color", color) != color:
                        player["gojo_fusion"] = True
                        player.pop("gojo_color", None)
                        event["combo_note"] = "苍赫合流已就绪"
                    else:
                        player["gojo_color"] = color
                        player["gojo_color_until"] = state["round"] + 1
                        event["combo_note"] = f"蓄{color}至下轮末"
                if move in {"purple", "unlimited-purple"} and player.pop("gojo_fusion", False):
                    if hit:
                        bonus = 32
                        player["turn"]["gojo_fusion_hit"] = True
                    event["combo_note"] = "苍赫合流 +32" if hit else "茈被挡，合流已消耗"
            elif hit and move in {"dismantle", "cleave"}:
                slash = True
            elif move == "furnace" and slash and not fired:
                fired = True
                if hit:
                    bonus = 8
                    event["combo_note"] = "斩击接灶·开 +8"
            if bonus:
                player["weight"] += bonus
                event["combo_bonus"] = bonus
                player["turn"]["combo_bonus"] = player["turn"].get("combo_bonus", 0) + bonus
