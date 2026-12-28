"""Battle24 三月七资源与组件；数值账本、取消及事务由主引擎拥有。

复制只取得实际复制招式建立的组件：有限盾、师承额外抽取、忆灵及其资源。
组件从零开始，不赠原生开场、首次进度、留影、反击、协同或充能剑。
复制忆灵可援招/爆发，但爆发后的未来盾属于原生被动。
"""

from copy import deepcopy
from fractions import Fraction

from .mirror_battle import directed_source_active
from .trio_v26 import FIRST_COUNTER_BONUS

VERSION = 24
FIGHTER_ID = "march-seven"
CATEGORIES = {
    **dict.fromkeys(("march-arrow", "march-shield", "march-freeze", "march-cleanse"), "preservation"),
    **dict.fromkeys(("march-sword", "march-tea", "march-hero", "march-surprise"), "hunt"),
    **dict.fromkeys(("march-memory", "march-daylight", "march-domain", "march-candle"), "memory"),
}
ATTACKS = {"march-arrow", "march-freeze", "march-sword", "march-hero", "march-memory"}


def _native(player):
    return player.get("snapshot", {}).get("fighter_id") == FIGHTER_ID


def _empty(*, native=False):
    return {"shield": 6 if native else 0, "shield_until": 2 if native else 0,
            "charge": 1 if native else 0, "memory": 0, "teacher_until": 0,
            "spirit_until": 0, "dark_until": 0, "sword_buff": False, "aid_buff": False,
            "next_shield": 0, "next_shield_due": 0}


def ensure_player(player, *, version):
    if version >= VERSION and _native(player):
        player.setdefault("march", _empty(native=True))


def _component(player):
    """仅实际使用三月组件的非原生猪会建立零开场组件，普通对手不加字段。"""
    return player.setdefault("march", _empty(native=_native(player)))


def _shield(resource, amount, round_number):
    before = resource["shield"]
    resource["shield"] = min(24, before + amount)
    resource["shield_until"] = round_number + 1
    return resource["shield"] - before


def _charge(resource, amount):
    before = resource["charge"]
    resource["charge"] = min(10, before + amount)
    return resource["charge"] - before


def _memory(resource, amount):
    before = resource["memory"]
    resource["memory"] = min(24, before + amount)
    return resource["memory"] - before


def start_round(player, round_number, *, version):
    ensure_player(player, version=version)
    if version < VERSION or "march" not in player:
        return []
    turn = player["turn"]
    if turn.get("march_start_round") == round_number:
        return deepcopy(turn.get("march_start_facts", []))
    resource = player["march"]
    facts = []
    if resource["shield_until"] < round_number:
        resource["shield"] = 0
    for key in ("teacher_until", "spirit_until", "dark_until"):
        if resource[key] < round_number:
            resource[key] = 0
    if resource["next_shield"] and resource["next_shield_due"] <= round_number:
        amount = resource["next_shield"]
        added = _shield(resource, amount, round_number)
        facts.append({"kind": "next-shield", "round": round_number, "shield": added,
                      "requested_shield": amount, "token": f"24:march:{round_number}:start:next-shield"})
        resource["next_shield"] = resource["next_shield_due"] = 0
    turn["march_start_round"] = round_number
    turn["march_start_facts"] = deepcopy(facts)
    return facts


def count_bonus(player, round_number, *, version):
    if version < VERSION or "march" not in player or player["turn"].get("daniya_world_effects_disabled"):
        return 0
    if not player["march"]["teacher_until"] or player["march"]["teacher_until"] < round_number:
        return 0
    turn = player["turn"]
    if turn.get("march_teacher_claimed_round") == round_number:
        return 0
    turn["march_teacher_claimed_round"] = round_number
    return 1


def local_move(player, move_id, *, round_number, side, ordinal, copied, disabled, allow_extra_draws):
    """仅领取真实抽取额度；主引擎负责同时更新 pending 与来源队列。"""
    if move_id not in CATEGORIES:
        return {}
    native = _native(player) and not copied
    copied = not native
    request = {"move_id": move_id, "round": round_number, "side": side, "ordinal": ordinal,
               "copied": copied, "token": f"24:march:{round_number}:{side}:main:{ordinal}:{move_id}"}
    result = {"native": native, "copied": copied, "lineage": CATEGORIES[move_id],
              "extra_draws": 0, "request": request}
    if disabled:
        result["disabled"] = True
        return result
    _component(player)
    turn = player["turn"]
    if allow_extra_draws and move_id == "march-tea" and turn.get("march_teacher_claimed_round") != round_number:
        turn["march_teacher_claimed_round"] = round_number
        result["extra_draws"] = 1
    if allow_extra_draws and move_id == "march-surprise" and turn.get("march_surprise_claimed_round") != round_number:
        turn["march_surprise_claimed_round"] = round_number
        result["extra_draws"] = 2
    return result


def _request(event, round_number, side):
    local = event.get("march", event.get("march_seven", {}))
    request = local.get("request", {})
    move_id = request.get("move_id", event.get("functional_move_id", event.get("move_id", "")))
    if move_id not in CATEGORIES:
        return None
    ordinal = int(event["ordinal"])
    return {"move_id": move_id, "round": round_number, "side": side, "ordinal": ordinal,
            "copied": bool(request.get("copied") or local.get("copied") or event.get("copy_context")),
            "token": request.get("token", f"24:march:{round_number}:{side}:main:{ordinal}:{move_id}")}


def settle_main(state, domain, cancelled, *, seed, choose, remaining, reduce, emit, cost):
    """最终来源确定后重放资源；emit 不落账，reduce/cost 由主引擎原子落账。

    派生保存在独立事实集合，不能回灌主盘或被冻结的拟态/观测参考。
    普通数值取消保留出手功能，全来源无视则不重放该主盘来源。
    """
    if state["version"] < VERSION or state.get("battle_v23_reference_preview"):
        return []
    round_number = state["round"]
    direct = state["version"] >= 26
    facts = []
    for side, player in enumerate(state["sides"]):
        turn = player["turn"]
        if turn.get("march_settled_round") == round_number:
            facts.extend(deepcopy(turn.get("march_settled_facts", [])))
            continue
        requested = [(event, _request(event, round_number, side)) for event in turn.get("events", [])]
        requested = [(event, request) for event, request in requested if request is not None]
        requested.sort(key=lambda item: item[0]["ordinal"])
        if not _native(player) and "march" not in player and not requested:
            continue
        origin = state.get("round_origin", state["sides"])[side]
        resource = deepcopy(origin.get("march", _empty(native=_native(player))))
        player["march"] = resource
        own_facts = []
        native_events = []
        attack_ordinals = []
        categories = set()
        cleanse_sources = []
        paid_before = Fraction(0)
        freeze_applied = False
        sequence = 0

        def record(kind, *, source_ordinal=None, side=side, own_facts=own_facts, **fields):
            token = f"24:march:{round_number}:{side}:{kind}:{source_ordinal or 0}"
            fact = {"side": side, "round": round_number, "kind": kind, "token": token, **fields}
            if source_ordinal is not None:
                fact["source_ordinal"] = source_ordinal
            own_facts.append(fact)
            return fact

        def numeric(kind, raw, *, source_ordinal=None, side=side, player=player, own_facts=own_facts, **fields):
            nonlocal sequence
            sequence += 1
            metadata = {"side": side, "round": round_number, "kind": kind,
                        "token": f"24:march:{round_number}:{side}:{kind}:{sequence}",
                        "ordinal": 1_000_000 + sequence, "raw_gain": Fraction(raw),
                        "march_native": _native(player), "derived": True, **fields}
            metadata.setdefault("action_token", metadata["token"])
            if source_ordinal is not None:
                metadata["source_ordinal"] = source_ordinal
            fact = emit(side, kind, Fraction(raw), metadata)
            own_facts.append(fact)
            return fact

        for event, request in requested:
            if not directed_source_active(event):
                continue
            move_id = request["move_id"]
            ordinal = request["ordinal"]
            native = (_native(player) and not request["copied"] and not event.get("automatic")
                      and not event.get("generated_by") and not event.get("derived"))
            if native:
                native_events.append(event)
                categories.add(CATEGORIES[move_id])
                if move_id in ATTACKS:
                    attack_ordinals.append(ordinal)
            changes = {"move_id": move_id, "copied": not native, "lineage": CATEGORIES[move_id]}
            if move_id == "march-shield":
                changes["shield"] = _shield(resource, 12, round_number)
            elif move_id == "march-cleanse":
                changes["shield"] = _shield(resource, 6, round_number)
                cleanse_sources.append({"event": deepcopy(event), "token": request["token"], "ordinal": ordinal})
            elif move_id == "march-sword":
                changes["charge"] = _charge(resource, 1)
            elif move_id == "march-tea":
                resource["teacher_until"] = round_number + 2
                changes["teacher_until"] = resource["teacher_until"]
            elif move_id == "march-hero":
                resource["sword_buff"] = True
                changes["sword_buff"] = True
            elif move_id in {"march-memory", "march-candle"}:
                changes["memory"] = _memory(resource, 2)
                if move_id == "march-candle":
                    resource["aid_buff"] = True
                    changes["aid_buff"] = True
            elif move_id == "march-daylight":
                resource["spirit_until"] = round_number + 2
                changes["spirit_until"] = resource["spirit_until"]
                if resource["shield"] >= 6:
                    resource["shield"] -= 6
                    changes.update(shield_paid=6, memory=_memory(resource, 3))
                else:
                    gross = Fraction(event.get("march_draw_weight", event.get("total", player["weight"])))
                    maximum = min(Fraction(3), max(Fraction(0), gross - paid_before - 1))
                    paid = Fraction(cost(side, event, maximum))
                    if not 0 <= paid <= maximum:
                        raise ValueError("三月七召唤实付必须在当前来源的可支付成本内")
                    paid_before += paid
                    changes.update(weight_paid=paid, requested_cost=maximum, memory=_memory(resource, paid))
            elif move_id == "march-domain":
                successful = bool(domain and domain.get("hit_side") == side and event.get("domain_eligible", True)
                                  and not event.get("domain_reentry_suppressed"))
                changes["domain_success"] = successful
                if successful:
                    resource["spirit_until"] = round_number + 2
                    resource["dark_until"] = round_number + 1
                    changes.update(spirit_until=resource["spirit_until"], dark_until=resource["dark_until"])
                    if native:
                        attack_ordinals.append(ordinal)
            if move_id == "march-freeze" and not freeze_applied:
                hit, roll = choose(seed, f"24:{round_number}:{side}:march:freeze:{ordinal}",
                                   ((True, 30), (False, 70)), version=state["version"])
                record("freeze", source_ordinal=ordinal, target_side=1 - side, hit=bool(hit), roll=roll,
                       debt=int(bool(hit)), removable=True)
                freeze_applied = bool(hit)
            record("main-resource", source_ordinal=ordinal, **changes)
        turn["march_cleanse_sources"] = cleanse_sources

        if native_events:
            record("first-progress", source_ordinal=native_events[0]["ordinal"], charge=_charge(resource, 1))
        if len(categories) >= 2:
            charge, memory = _charge(resource, 1), _memory(resource, 1)
            shield = _shield(resource, 6, round_number) if len(categories) == 3 else 0
            record("photo", categories=sorted(categories), charge=charge, memory=memory, shield=shield)

        counters = 0
        for event in state["sides"][1 - side]["turn"].get("events", []):
            if resource["shield"] <= 0:
                break
            tags = event.get("functional_tags", event.get("tags", ()))
            if (not directed_source_active(event) or "domain" in tags or event.get("automatic")
                    or event.get("generated_by") or event.get("derived") or event.get("v23_joy_protected")
                    or event.get("loan") or not event.get("numeric_base")
                    or event.get("numeric_direction", "self") != "self"):
                continue
            value = max(Fraction(0), Fraction(remaining(cancelled, 1 - side, event)))
            amount = min(Fraction(resource["shield"]), Fraction(8), value)
            if amount <= 0:
                continue
            absorbed = Fraction(reduce(cancelled, 1 - side, event, amount, "三月七·六相冰盾"))
            if not 0 <= absorbed <= amount:
                raise ValueError("三月七实际耗盾必须在剩余可抵消贡献内")
            if absorbed <= 0:
                continue
            resource["shield"] -= absorbed
            record("shield-absorb", source_ordinal=event["ordinal"], target_side=1 - side,
                   absorbed=absorbed, shield_after=resource["shield"])
            if _native(player) and counters < 2:
                counters += 1
                if direct:
                    level = int(player["snapshot"].get("level", 0))
                    bonus = FIRST_COUNTER_BONUS[level] if counters == 1 else 0
                    numeric("counter", 25 + bonus, source_ordinal=event["ordinal"], counter_index=counters,
                            first_counter_bonus=bonus)
                else:
                    numeric("counter", 5, source_ordinal=event["ordinal"], counter_index=counters)
                if counters == 1:
                    record("counter-charge", charge=_charge(resource, 1))

        if _native(player) and resource["teacher_until"] >= round_number and attack_ordinals:
            numeric("teacher-followup", 30 if direct else 6, source_ordinal=attack_ordinals[0])
            record("teacher-charge", charge=_charge(resource, 1))
        if _native(player) and resource["charge"] >= 7:
            resource["charge"] -= 7
            enhanced = bool(resource["sword_buff"])
            resource["sword_buff"] = False
            hits = 5 if enhanced else 3
            probability = 80 if enhanced else 60
            rolls = []
            for extension in range(1, 4):
                hit, roll = choose(seed, f"24:{round_number}:{side}:march:sword:continue:{extension}",
                                   ((True, probability), (False, 100 - probability)), version=state["version"])
                rolls.append({"extension": extension, "roll": roll, "hit": bool(hit)})
                if not hit:
                    break
                hits += 1
            for segment in range(1, hits + 1):
                numeric("sword-segment", 20 if direct else 4, segment=segment, segments=hits, enhanced=enhanced,
                        first_segment=segment == 1, action_token=f"24:march:{round_number}:{side}:sword")
            record("sword-resource", charge_paid=7, segments=hits, enhanced=enhanced,
                   rolls=rolls, memory=_memory(resource, min(4, hits // 2)))

        def burst(resource=resource, player=player):
            memory = resource["memory"]
            resource["memory"] = 0
            dark = resource["dark_until"] >= round_number and bool(resource["dark_until"])
            factor = Fraction(5, 4) if dark else Fraction(1)
            raw = 40 + memory * 5 if direct else 8 + memory
            numeric("spirit-burst", raw * factor, memory_paid=memory, dark_factor=factor)
            resource["dark_until"] = resource["spirit_until"] = 0
            if _native(player):
                resource["next_shield"] = 6
                resource["next_shield_due"] = round_number + 1
            record("spirit-disappear", next_shield=resource["next_shield"],
                   next_shield_due=resource["next_shield_due"])

        if resource["spirit_until"] and resource["spirit_until"] >= round_number:
            if resource["memory"] >= 16:
                burst()
            else:
                if direct:
                    raw = 30 + 5 * int(resource["memory"] // 4) + (15 if resource["aid_buff"] else 0)
                else:
                    raw = 6 + int(resource["memory"] // 4) + (3 if resource["aid_buff"] else 0)
                aid_buff = bool(resource["aid_buff"])
                resource["aid_buff"] = False
                numeric("spirit-aid", raw, aid_buff=aid_buff, memory_before=resource["memory"])
                record("spirit-aid-resource", memory=_memory(resource, 2))
                if resource["memory"] >= 16:
                    burst()
        turn["march_settled_round"] = round_number
        turn["march_settled_facts"] = deepcopy(own_facts)
        facts.extend(own_facts)
    return facts


def cleanse_action_debts(state, *, source_active):
    """来源账已落地后最多清一笔；不碰旧汇总、自债或已冻结真实招数。"""
    if state["version"] < VERSION or state.get("battle_v23_reference_preview"):
        return []
    facts = []
    for side, player in enumerate(state["sides"]):
        turn = player["turn"]
        if turn.get("march_cleanse_checked_round") == state["round"]:
            facts.extend(deepcopy(turn.get("march_cleanse_facts", [])))
            continue
        turn["march_cleanse_checked_round"] = state["round"]
        live_sources = {event["ordinal"]: event for event in turn.get("events", [])}
        sources = [source for source in turn.get("march_cleanse_sources", [])
                   if source["ordinal"] in live_sources and source_active(live_sources[source["ordinal"]])]
        pending = [ticket for ticket in player.get("action_debt_sources", [])
                   if not ticket.get("consumed") and not ticket.get("cleansed")]
        outstanding = sum((_debt_remaining(ticket) for ticket in pending), Fraction(0))
        aggregate = Fraction(player.get("next_debt", 0))
        if aggregate.denominator != 1:
            raise ValueError("下一回合扣招汇总必须为整数")
        candidates = [ticket for ticket in pending
                      if ticket.get("removable") and not ticket.get("consumed") and not ticket.get("cleansed")
                      and ticket.get("source_side") == 1 - side and _debt_remaining(ticket) > 0]
        own_facts = []
        if sources and outstanding > aggregate:
            own_facts.append({"side": side, "round": state["round"], "kind": "cleanse-debt-inconsistent",
                              "token": sources[0]["token"] + ":cleanse-debt-inconsistent",
                              "source_ordinal": sources[0]["ordinal"], "aggregate_debt": aggregate,
                              "outstanding_source_debt": outstanding, "cleared_amount": 0})
            candidates = []
        if sources and candidates:
            source, ticket = sources[0], candidates[0]
            amount = _debt_remaining(ticket)
            cleared_ticket = deepcopy(ticket)
            player["next_debt"] = int(aggregate - amount)
            ticket.update(remaining_amount=0, consumed=True, cleansed=True, cleansed_by=sources[0]["token"])
            own_facts.append({"side": side, "round": state["round"], "kind": "cleanse-debt",
                              "token": source["token"] + ":cleanse-debt", "source_ordinal": source["ordinal"],
                              "cleared_amount": amount, "cleared_ticket": cleared_ticket})
        turn["march_cleanse_facts"] = deepcopy(own_facts)
        facts.extend(own_facts)
    return facts


def _debt_remaining(ticket):
    """已部分撤销或已冻结的票据不得继续用原始 amount 侵入未知汇总债。"""
    if ticket.get("consumed") or ticket.get("cleansed"):
        return Fraction(0)
    amount = Fraction(ticket.get("remaining_amount", ticket.get("amount", 0)))
    if amount < 0 or amount.denominator != 1:
        raise ValueError("待执行扣招来源余额必须为非负整数")
    return int(amount)
