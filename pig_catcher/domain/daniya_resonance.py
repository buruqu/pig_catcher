"""Battle23 原生达妮娅回响：资格、无放回抽签和回合共同事实。"""

from copy import deepcopy
from fractions import Fraction

from . import battle_balance
from .battle_numbers import round_victory

RESONANCE_WHEEL = (("anger", 2250), ("joy", 2250), ("delight", 2250), ("sorrow", 2250), ("entropy", 1000))
RESONANCE_NAMES = {"anger": "怒", "joy": "喜", "delight": "乐", "sorrow": "哀", "entropy": "熵变",
                   "starfall": "群星寂灭"}


def native(player):
    return player["snapshot"]["fighter_id"] == "daniya"


def ensure(player):
    if not native(player):
        return
    player.setdefault("daniya_resonance_policy", "paired")
    player.setdefault("daniya_resonance_collapse_tokens", 0)
    player.setdefault("daniya_resonance_domain_tokens", 0)
    player.setdefault("daniya_resonances", [])
    player.setdefault("daniya_entropy_guard_used", False)


def has(player, kind):
    return native(player) and kind in player.get("daniya_resonances", ())


def local_qualification(player, event):
    if event.get("daniya_native") and event.get("functional_move_id", event["move_id"]).endswith("-collapse"):
        ensure(player)
        player["daniya_resonance_collapse_tokens"] += 1
        event["daniya_resonance_qualification"] = {"collapse_added": 1}


def start_round(state):
    if state["version"] < 23 or state["version"] >= 26:
        return []
    from . import daniya_battle

    records = []
    for side, player in enumerate(state["sides"]):
        ensure(player)
        if (native(player) and player.get("daniya_starfall_due_round", 0) <= state["round"]
                and player.get("daniya_starfall_due_round") and not has(player, "starfall")):
            player["daniya_resonances"].append("starfall")
            transition = daniya_battle.enter_black_hole(player)
            records.append({"side": side, "kind": "starfall", "name": "群星寂灭", "transition": transition,
                            "text": "回响集齐且熵变救伤已消耗：本轮群星寂灭，进入黑洞"})
    refresh_gain_factors(state)
    return records


def refresh_gain_factors(state):
    for side, player in enumerate(state["sides"]):
        player["daniya_resonance_gain_factor"] = (
            (Fraction(11, 10) if has(player, "sorrow") else Fraction(1))
            * (Fraction(9, 10) if has(state["sides"][1 - side], "anger") else Fraction(1))
        )


def gain_context(player, event):
    """只变换本轮事件的新收益，累计胜权不乘倍率；后续派生倍增沿有效事件。"""
    factor = Fraction(player.get("daniya_resonance_gain_factor", 1))
    previous = Fraction(event.get("daniya_resonance_gain_factor", 1))
    if factor == previous:
        return
    before = Fraction(event.get("gain", 0))
    after = before * factor / previous if before > 0 else before
    player["weight"] += after - before
    event.update(gain=after, total=player["weight"], daniya_resonance_gain_factor=factor)
    event.setdefault("daniya_resonance_facts", []).append({
        "kind": "gain-factor", "before": before, "after": after, "factor": factor,
        "previous_factor": previous,
    })


def draw(state, domain_hits, *, seed, choose):
    """双方资格先冻结，再分别抽签；同一回合调用或重启不重复消费。"""
    if state["version"] >= 26:
        from . import daniya_v26

        return daniya_v26.draw_resonance(state, domain_hits, seed=seed, choose=choose)
    records = []
    for side, player in enumerate(state["sides"]):
        if not native(player):
            continue
        ensure(player)
        turn = player["turn"]
        if "daniya_resonance_draw_fact" in turn:
            records.extend(deepcopy(turn["daniya_resonance_draw_fact"]))
            continue
        player["daniya_resonance_domain_tokens"] += int(domain_hits[side])
        collapse = player["daniya_resonance_collapse_tokens"]
        domains = player["daniya_resonance_domain_tokens"]
        wheel = tuple((kind, weight) for kind, weight in RESONANCE_WHEEL if not has(player, kind))
        eligible = collapse > 0 and domains > 0
        turn["daniya_resonance_draw_fact"] = []
        if not eligible or not wheel or player.get("daniya_form") == "black-hole":
            continue
        kind, roll = choose(seed, f"{state['round']}:{side}:daniya:resonance", wheel, version=state["version"])
        player["daniya_resonance_collapse_tokens"] -= 1
        player["daniya_resonance_domain_tokens"] -= 1
        player["daniya_resonances"].append(kind)
        fact = {"schema": 1, "side": side, "kind": kind, "name": RESONANCE_NAMES[kind], "roll": roll,
                "wheel": [list(item) for item in wheel],
                "policy": player["daniya_resonance_policy"], "collapse_before": collapse, "domain_before": domains,
                "collapse_remaining": collapse - 1, "domain_remaining": domains - 1,
                "text": f"回响·{RESONANCE_NAMES[kind]}：消耗1次招式资格和1次领域命中资格，本轮生效"}
        turn["daniya_resonance_draw_fact"] = [deepcopy(fact)]
        records.append(fact)
    refresh_gain_factors(state)
    return records


def action_bonus(player):
    return int(has(player, "joy"))


def enemy_action_debt(player):
    return int(has(player, "sorrow"))


def protected_gain(player):
    return sum((max(Fraction(0), Fraction(event.get("gain", 0)))
                for event in player["turn"]["events"] if event.get("v23_joy_protected")
                and not event.get("daniya_anger_numeric_invalidated") and not event.get("effects_disabled")),
               Fraction(0))


def anger_cancellations(state, *, seed, choose, cancelled, cancel):
    records = []
    for side, player in enumerate(state["sides"]):
        if not has(state["sides"][1 - side], "anger"):
            continue
        for event in player["turn"]["events"]:
            if not (event.get("loan") or (event.get("v23_draw_context") or {}).get("kind") == "extra-draw"):
                continue
            cache = event.get("daniya_anger_roll")
            if cache is None:
                hit, roll = choose(seed, f"{state['round']}:{side}:{event['ordinal']}:daniya:anger",
                                   ((False, 7000), (True, 3000)), version=state["version"])
                cache = event["daniya_anger_roll"] = {"hit": hit, "roll": roll}
            amount = cancel(cancelled, side, event, "回响·怒：贷款或再抽来源数值无效") if cache["hit"] else 0
            reduction = Fraction(event.get("opponent_reduction", 0)) if cache["hit"] else Fraction(0)
            if cache["hit"]:
                event["opponent_reduction"] = 0
                event["daniya_anger_numeric_invalidated"] = True
            records.append({"side": side, "kind": "anger-cancel", "ordinal": event["ordinal"],
                            **cache, "deduction": amount, "opponent_reduction_cancelled": reduction})
    return records


def injury_guard(player, *, seed, round_number, side, choose, version):
    if not has(player, "delight") or player.get("daniya_form") == "black-hole":
        return None
    hit, roll = choose(seed, f"{round_number}:{side}:daniya:delight-guard",
                       ((False, 7500), (True, 2500)), version=version)
    return {"kind": "delight-guard", "hit": hit, "roll": roll}


def entropy_guard(state, side, injury):
    player = state["sides"][side]
    if (injury != "exhausted" or not has(player, "entropy") or player.get("daniya_entropy_guard_used")
            or player.get("daniya_form") == "black-hole"):
        return injury, None
    player["daniya_entropy_guard_used"] = True
    own, enemy = state["sides"][side], state["sides"][1 - side]
    before = (own["weight"], enemy["weight"])
    comparison = "equal"
    if before[0] > before[1]:
        comparison = "higher"
        records = []
        factor = Fraction(own.get("daniya_resonance_gain_factor", 1))
        gain = round_victory(battle_balance.number(own, 50, state["version"],
                                                 stage="entropy-guard-gain", records=records) * factor)
        own["weight"] += gain
    elif before[0] < before[1]:
        comparison = "lower"
        own["weight"], enemy["weight"] = before[1], before[0]
    schedule_starfall(state, side)
    return "none", {"schema": 1, "kind": "entropy-guard", "round": state["round"], "source_side": side,
                    "source_token": f"23:{state['round']}:{side}:entropy-higher",
                    "comparison": comparison, "before": before,
                    "after": (own["weight"], enemy["weight"]),
                    **({"balance_adjustments": records, "gain": gain, "resonance_gain_factor": factor}
                       if comparison == "higher" else {})}


def schedule_starfall(state, side):
    player = state["sides"][side]
    if (all(has(player, kind) for kind, _ in RESONANCE_WHEEL) and player.get("daniya_entropy_guard_used")
            and not player.get("daniya_starfall_due_round")):
        player["daniya_starfall_due_round"] = state["round"] + 1
