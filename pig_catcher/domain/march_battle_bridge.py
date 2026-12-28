"""Battle24 三月七与共同数值/欠招账本的边界。派生不进入主盘事件。"""

from copy import deepcopy
from fractions import Fraction

from . import battle_balance, march_battle, mirror_battle
from .battle_numbers import round_victory


def queue_debt(state, target, source, ordinal, amount, kind, *, increment=True):
    amount = int(amount)
    if amount <= 0:
        return
    player = state["sides"][target]
    if state["version"] < 24:
        if increment:
            player["next_debt"] += amount
        return
    token = f"24:debt:{state['round']}:{source}:{ordinal}:{target}:{kind}"
    tickets = player.setdefault("action_debt_sources", [])
    if any(ticket["token"] == token for ticket in tickets):
        return
    if increment:
        player["next_debt"] += amount
    tickets.append({"token": token, "source_side": source, "source_ordinal": ordinal,
                    "round": state["round"], "kind": kind, "amount": amount,
                    "remaining_amount": amount, "removable": source != target, "consumed": False})


def freeze_debts(player, *, version):
    if version < 24:
        return
    for ticket in player.get("action_debt_sources", []):
        if not ticket.get("consumed"):
            ticket.update(consumed=True, remaining_amount=0)
    # 已冻结债只由 turn.debt 审计；不跨轮累积无用票据。
    player["action_debt_sources"] = []


def draw_facts(state):
    """真实排队与消费来自共同来源队列，不能按招式频率推测。"""
    facts = []
    for side, player in enumerate(state["sides"]):
        turn = player["turn"]
        bonus = int(turn.get("march_count_bonus", 0))
        if bonus:
            facts.append({"side": side, "round": state["round"], "kind": "count-bonus", "amount": bonus})
        facts.extend({"side": side, **deepcopy(fact)} for fact in turn.get("march_start_facts", ()))
        for event in turn["events"]:
            local = event.get("march", {})
            queued = int(local.get("extra_draws", 0))
            if not queued:
                continue
            executed = sum((child.get("v23_draw_context") or {}).get("source_ordinal") == event["ordinal"]
                           and (child.get("v23_draw_context") or {}).get("kind") == "extra-draw"
                           for child in turn["events"])
            facts.append({"side": side, "round": state["round"], "kind": "extra-draw",
                          "source_ordinal": event["ordinal"], "requested": queued,
                          "queued": queued, "executed": executed})
    return facts


def settle(state, domain, cancelled, *, seed, choose, remaining, reduce, cost,
           protected, hourglass, future, dragons, sand, zeroes, defenders,
           extra_reductions, mirror_records):
    """普通来源先冻结；派生沿数值控制结算，不进入拟态/留影候选。"""
    if state["version"] < 24 or state.get("battle_v23_reference_preview"):
        return []
    version, round_number = state["version"], state["round"]
    emitted = []
    multipliers = {}

    def emit(side, kind, raw, metadata):
        player = state["sides"][side]
        turn, snapshot = player["turn"], player["snapshot"]
        token = metadata.get("action_token", metadata["token"])
        if token not in multipliers:
            multipliers[token] = 2 if player.get("double") else 1
            if raw > 0:
                player["double"] = False
        multiplier = multipliers[token]
        tool = snapshot.get("tool_id", "") if not player.get("tool_used") else ""
        penalty = int(player["heavy"] and tool != "bandage")
        trait = int(bool(snapshot.get("trait_bonus")) and not turn["trait_used"])
        tool_gain = 2 if tool == "wristband" else 0
        common = Fraction((int(snapshot.get("level", 0)) + int(player["core"]) - penalty) * multiplier
                          + trait + tool_gain)
        unbalanced = max(Fraction(0), raw + int(snapshot.get("level", 0)) + int(player["core"]) - penalty) * multiplier
        unbalanced += trait + tool_gain
        common = min(common, unbalanced)
        policy = []
        gain = max(Fraction(0), common + battle_balance.number(
            player, unbalanced - common, version, stage=f"march-{kind}", records=policy,
        ))
        turn["trait_used"] = True
        if tool_gain or (tool == "bandage" and player["heavy"]):
            player["tool_used"] = True
        fact = {**metadata, "gain": gain, "calibrated_gain": gain, "common_gain": common,
                "training": int(snapshot.get("level", 0)), "core": int(player["core"]),
                "penalty": penalty, "trait_gain": trait, "tool_gain": tool_gain,
                "multiplier": multiplier, "balance_adjustments": policy, "numeric_controls": []}
        emitted.append(fact)
        return fact

    facts = march_battle.settle_main(
        state, domain, cancelled, seed=seed, choose=choose, remaining=remaining,
        reduce=reduce, emit=emit, cost=cost,
    )

    def cancel(fact, reason, *, factor=None, roll=None):
        before = Fraction(fact["gain"])
        after = before // 2 if factor == Fraction(1, 2) else Fraction(0)
        fact["gain"] = after
        fact["numeric_controls"].append({"reason": reason, "before": before, "after": after,
                                         **({"roll": roll} if roll is not None else {})})
        return before - after

    def source_allowed(side, ordinal):
        if ordinal is None:
            return True
        return any(event["ordinal"] == ordinal and mirror_battle.directed_source_active(event)
                   for event in state["sides"][side]["turn"]["events"])

    for source in (0, 1):
        target = 1 - source
        candidates = [fact for fact in emitted if fact["side"] == target]
        if not candidates or target in hourglass:
            continue
        turn = state["sides"][source]["turn"]
        infinity_used = any("无下限·防御" in entry.get("reasons", ()) for entry in cancelled[target].values())
        if turn.get("infinity_used") and not infinity_used:
            first = next((fact for fact in candidates if fact["gain"] > 0), None)
            if first:
                cancel(first, "无下限·防御（未使用额度）")
        for record, name in [(item, "世界·发龙图") for item in dragons] + [(item, "未来模拟") for item in future]:
            if (record["side"] != source or record.get("selected_ordinal") is not None
                    or not record.get("active", True) or not source_allowed(source, record.get("source_ordinal"))):
                continue
            available = [fact for fact in candidates if fact["gain"] > 0]
            if not available:
                continue
            index, roll = choose(seed, f"24:{round_number}:{source}:march:{name}:{record.get('source_ordinal')}",
                                 tuple((index, 1) for index in range(len(available))), version=version)
            fact = available[index]
            cancel(fact, name + "（未使用额度）", roll=roll)
            record.update(march_target_ordinal=fact["ordinal"], march_cancelled_gain=fact["calibrated_gain"])
        if any(item["side"] == source and item.get("active") and item.get("selected_ordinal") is None for item in sand):
            first = next((fact for fact in candidates if fact["gain"] > 0), None)
            if first:
                cancel(first, "沙之形体（未使用额度）", factor=Fraction(1, 2))
        if target not in protected:
            pending = Fraction(state["sides"][target].get("miumiu_pending_reductions", 0))
            # 固定减量只指向一次真实数值行动，超过该行动的余额不追打后续剑段。
            if pending:
                first = next((fact for fact in candidates if fact["gain"] > 0), None)
                if first:
                    before = Fraction(first["gain"])
                    first["gain"] = max(Fraction(0), before - pending)
                    first["numeric_controls"].append({"reason": "生态耦合·待减值", "requested": pending,
                                                       "before": before, "after": first["gain"]})
                    state["sides"][target]["miumiu_pending_reductions"] = 0
            for event in state["sides"][source]["turn"]["events"]:
                if (event.get("functional_move_id") != "miumiu-shallow"
                        or not mirror_battle.directed_source_active(event)
                        or any(item.get("side") == source and item.get("source_ordinal") == event["ordinal"]
                               and "浅层非熵适应" in item.get("text", "") for item in mirror_records)):
                    continue
                available = [fact for fact in candidates if fact["gain"] > 0]
                if available:
                    index, roll = choose(seed, f"24:{round_number}:{source}:march:shallow:{event['ordinal']}",
                                         tuple((index, 1) for index in range(len(available))), version=version)
                    cancel(available[index], "浅层非熵适应（未使用额度）", roll=roll)
        for ordinal in turn.get("asamu_pressure_ordinals", ()):
            if not source_allowed(source, ordinal):
                continue
            for fact in candidates:
                namespace = f"24:{round_number}:asamu:pressure:{source}:{ordinal}:{target}:{fact['ordinal']}"
                hit, roll = choose(seed, namespace,
                                   ((True, 33), (False, 67)), version=version)
                if hit:
                    cancel(fact, "传奇耐压王", roll=roll)
                else:
                    fact["numeric_controls"].append({"reason": "传奇耐压王", "hit": False, "roll": roll})
        if target not in protected:
            for record in defenders:
                if (record["side"] != source or not record.get("hit") or record.get("selected_ordinal") is not None
                        or not source_allowed(source, record.get("source_ordinal"))):
                    continue
                available = [fact for fact in candidates if fact["gain"] > 0]
                if not available:
                    continue
                index, roll = choose(seed, f"24:{round_number}:{source}:march:defender:{record['source_ordinal']}",
                                     tuple((index, 1) for index in range(len(available))), version=version)
                fact = available[index]
                deduction = cancel(fact, "干员放置·重装（未使用额度）", roll=roll)
                extra = battle_balance.number(state["sides"][source], 5, version, stage="defender-reduction")
                extra_reductions[target] += extra
                record.update(march_target_ordinal=fact["ordinal"], march_cancelled_gain=deduction,
                              opponent_reduction=extra)
        if any(record["side"] == source and record.get("active") for record in zeroes):
            for fact in candidates:
                cancel(fact, "相对静止·零或双领域·时空静止")

    for fact in emitted:
        player = state["sides"][fact["side"]]
        turn = player["turn"]
        factor = (Fraction(player.get("daniya_resonance_gain_factor", 1))
                  * Fraction(turn.get("mirror_gain_factor", 1))
                  * Fraction(turn.get("xixi_positive_gain_factor", 1))
                  * Fraction(turn.get("firefly_positive_gain_factor", 1)))
        fact["gain_factor"] = factor
        fact["gain"] = round_victory(Fraction(fact["gain"]) * factor)
        player["weight"] += fact["gain"]
    # helper 缓存同一轮的完整事实，二次检查不会重复发放。
    for side, player in enumerate(state["sides"]):
        if player["turn"].get("march_settled_round") == round_number:
            player["turn"]["march_settled_facts"] = deepcopy([fact for fact in facts if fact["side"] == side])
    return facts + draw_facts(state)
