"""撅撅 Battle23 回合起始形态被动；切换形态不改变本轮冻结效果。"""

from copy import deepcopy
from fractions import Fraction

TIME_SAND = "time-sand"
VIRTUAL_SOUND = "virtual-sound"


def start_round(player: dict, round_number: int, *, version: int) -> dict | None:
    """在本轮任何抽签之前冻结形态，多次进入/恢复不会重新确定被动。"""
    if version < 23 or player["snapshot"]["fighter_id"] != "juejue":
        return None
    turn = player["turn"]
    if "juejue_start_passive" not in turn:
        form = player["juejue_form"]
        if form not in {TIME_SAND, VIRTUAL_SOUND}:
            raise ValueError("撅撅回合起始形态必须为时之沙或虚拟声")
        turn["juejue_start_passive"] = {
            "schema": 1,
            "round": round_number,
            "form": form,
            "count_bonus": int(form == TIME_SAND),
            "numeric_bonus_bounds": [2, 5] if form == VIRTUAL_SOUND else [],
        }
    fact = turn["juejue_start_passive"]
    if fact["round"] != round_number:
        raise ValueError("新回合必须先建立独立回合状态，不能复用旧形态被动")
    return deepcopy(fact)


def event_bonus(player: dict, event: dict, side: int, seed: str, version: int, *, randbelow) -> dict | None:
    """校准完成后追加固定2–5整数，直接落账一次；不复活零贡献功能招。"""
    if version < 23 or player["snapshot"]["fighter_id"] != "juejue":
        return None
    passive = player["turn"].get("juejue_start_passive")
    if passive is None:
        raise ValueError("撅撅必须在出招前冻结本轮起始形态")
    if (
        passive["form"] != VIRTUAL_SOUND
        or event.get("juejue_start_passive_bonus")
        or not event.get("numeric_base")
        or Fraction(event.get("gain", 0)) <= 0
        or event.get("effects_disabled")
    ):
        return None
    key = f"23:juejue-start:{passive['round']}:{side}:{event['ordinal']}:virtual-bonus"
    roll = randbelow(seed, key, 4, version=version)
    amount = 2 + roll
    fact = {
        "schema": 1,
        "round": passive["round"],
        "form": passive["form"],
        "roll": roll,
        "key": key,
        "gain": amount,
        "fixed_bonus": True,
        "phase": "after-native-balance-before-victory-rounding",
    }
    event["gain"] += amount
    player["weight"] += amount
    event["total"] = player["weight"]
    event["juejue_start_passive_bonus"] = fact
    if "balance" in event:
        event["balance"].setdefault("fixed_passive_adjustments", []).append(deepcopy(fact))
        event["balance"]["effective_gain"] = event["gain"]
    return deepcopy(fact)
