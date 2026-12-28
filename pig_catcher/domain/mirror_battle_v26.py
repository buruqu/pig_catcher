"""Battle26 水镜招式与本轮结算。旧局仍使用各自版本的资源规则。"""

from copy import deepcopy
from dataclasses import replace
from functools import cache

from . import luoli_catalog_v25, luoli_resources, miumiu_catalog_v23

# 直接胜权。沿用已发布的招式名、抽取权重、连抽数和领域标签。
MIUMIU_VALUES = {
    "miumiu-observe": 43,
    "miumiu-water-life": 39,
    "miumiu-softening": 34,
    "miumiu-coupling": 52,
    "miumiu-shallow": 43,
    "miumiu-mimic": 22,
    "miumiu-split": 0,
    "miumiu-rebuild": 45,
    "miumiu-disturb": 56,
    "miumiu-blank": 65,
}
DESCRIPTIONS = {
    "luoli-sleep": "领域命中后本轮重伤和力竭权重减半。下轮多抽1次，首个有效数值招临时+12，不能再抽到睡觉。",
    "luoli-mutsumi-moko": "再抽2次。本轮有新黄瓜时额外获得2根，限一次，合计最多存5根。",
    "luoli-pet-cat": "本轮自己心音+6，对方猫毛过敏−6。各限一次，不带入下轮。",
    "miumiu-disturb": "下轮对方首个有效正向数值减20，每层润化再减2，最多减40，最低减到0。多次发动只取最强一次。",
}


@cache
def moves_for(fighter_id: str, level: int = 0) -> tuple:
    from .battle_catalog import Move

    if fighter_id == "luoli":
        moves = luoli_catalog_v25.build_moves(Move)
        values = {
            "luoli-soba": ((63, 65, 66, 68, 69, 71)[level], 0),
            "luoli-parfait": ((55, 56, 58, 59, 60, 62)[level], 0),
            "luoli-mutsumi": ((43, 44, 45, 46, 47, 48)[level], (26, 27, 27, 28, 28, 29)[level]),
            "luoli-live": ((74, 76, 78, 80, 82, 84)[level], (40, 41, 42, 43, 44, 45)[level]),
        }
    elif fighter_id == "miumiu":
        moves = miumiu_catalog_v23.build_moves(Move)
        values = {key: (gain, 0) for key, gain in MIUMIU_VALUES.items()}
        values["miumiu-observe"] = ((43, 44, 45, 46, 47, 48)[level], 0)
        values["miumiu-coupling"] = ((52, 53, 54, 56, 57, 58)[level], 0)
        values["miumiu-blank"] = ((65, 66, 68, 69, 70, 72)[level], 0)
    else:
        raise ValueError(f"未知水镜角色：{fighter_id}")
    return tuple(
        replace(move, gain=values.get(move.move_id, (0, 0))[0],
                opponent_reduction=values.get(move.move_id, (0, 0))[1],
                description=DESCRIPTIONS.get(move.move_id, move.description))
        for move in moves
    )


def _wake_ordinal(turn: dict) -> int | None:
    if turn.get("luoli_sleep_bonus"):
        for event in turn["events"]:
            if not event.get("numeric_base") or event.get("effects_disabled"):
                continue
            gain = event.get("balance", {}).get("effective_gain_after_interactions", event.get("gain", 0))
            if gain > 0:
                return event["ordinal"]
    return None


def settle_resources(state: dict, *, round_value, joy_gain) -> list[dict]:
    """只改本轮胜负盘。按实际差额存回执，最低保护或取整不会污染普通招式留存。"""
    records = []
    for side, player in enumerate(state["sides"]):
        turn = player["turn"]
        if "luoli_settlement_facts" in turn:
            records.extend(deepcopy(turn["luoli_settlement_facts"]))
            continue
        turn["luoli_settlement_facts"] = []
        bills = player.get("luoli_bills", 0)
        cucumbers = player.get("luoli_cucumbers", 0)
        if not (bills or cucumbers or turn.get("luoli_heart") or turn.get("luoli_allergy")
                or turn.get("luoli_sleep_bonus")):
            continue

        bonus_cucumbers = 0
        if turn.get("luoli_extra_cucumbers") and any(
            batch["round"] == state["round"] for batch in player["luoli_resource_batches"]["cucumbers"]
        ):
            bonus_cucumbers = luoli_resources.add_limited(player, "cucumbers", 2)
            cucumbers += bonus_cucumbers
        spent = 7 if bills >= 7 else 0
        if spent:
            luoli_resources.spend_bills(player, spent)
        blocked = bool(turn.get("luoli_bills_protected"))
        bill_penalty = 0 if blocked else 12 if spent else min(10, 2 * bills)
        cucumber_bonus = 3 * cucumbers
        heart_bonus = 6 if turn.get("luoli_heart") else 0
        allergy_penalty = 6 if turn.get("luoli_allergy") and not blocked else 0
        wake_ordinal = _wake_ordinal(turn)
        wake_bonus = 12 if wake_ordinal is not None else 0
        before = max(1, round_value(player["weight"]))
        floor = min(before, 1 + joy_gain(player))
        after = max(floor, before + cucumber_bonus + heart_bonus + wake_bonus - bill_penalty - allergy_penalty)
        player["weight"] = after
        turn["luoli_temporary_delta"] = after - before
        notes = []
        if cucumbers:
            notes.append(f"黄瓜{cucumbers}根+{cucumber_bonus}")
        if bills:
            name = "结清7张账单" if spent else f"账单{bills}张"
            notes.append(f"{name}受保护" if blocked else f"{name}−{bill_penalty}")
        if heart_bonus:
            notes.append("心音+6")
        if allergy_penalty:
            notes.append("猫毛过敏−6")
        if wake_bonus:
            notes.append(f"睡醒第{wake_ordinal}招+12")
        elif turn.get("luoli_sleep_bonus"):
            notes.append("睡醒无有效数值招")
        fact = {
            "kind": "luoli-v26-settlement", "side": side, "before": before, "after": after,
            "text": f"{'、'.join(notes)}，仅本轮胜权{before}→{after}",
            "resource_round": state["round"], "resource_batches": deepcopy(player["luoli_resource_batches"]),
            "cucumbers": cucumbers, "cucumber_bonus": cucumber_bonus, "bonus_cucumbers": bonus_cucumbers,
            "bills": bills, "bills_spent": spent, "bill_penalty": bill_penalty, "protected": blocked,
            "heart_bonus": heart_bonus, "allergy_penalty": allergy_penalty,
            "wake_ordinal": wake_ordinal, "wake_bonus": wake_bonus, "temporary_delta": after - before,
        }
        turn["luoli_settlement_facts"] = [deepcopy(fact)]
        records.append(fact)
    return records
