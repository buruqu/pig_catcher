"""Battle v17 润化与黄瓜/账单状态；仅处理确定事实，不访问数据库。"""

from collections.abc import Callable
from copy import deepcopy
from fractions import Fraction

from . import battle_balance, luoli_resources, mirror_battle_v26

REFERENCE_PHASE_V23 = "v23-shared-base-after-fixed-cancellations-before-daniya-echo"
SPLIT_PHASE_V23 = "v23-own-real-sequence-after-fixed-cancellations"


def _numeric_text(value, version):
    if version >= 23:
        # 延迟导入避免battle加载本模块时形成循环；只格式化回执文字。
        from .battle import weight_label

        return weight_label(value)
    return str(value)


def directed_source_active(event):
    """专门无视阻止后续敌向减益；普通数值欠债不撤销功能。"""
    return not any(event.get(key) for key in (
        "effects_disabled", "xixi_ignored", "daniya_ignored", "daniya_current_cancelled",
    ))


def apply_directed_transfers(state, protected):
    records = []
    for source, player in enumerate(state["sides"]):
        target = 1 - source
        opponent = state["sides"][target]
        for event in player["turn"]["events"]:
            fact = event.get("mirror", {})
            if state["version"] >= 26 and "transfer_receipt" in fact:
                records.append(deepcopy(fact["transfer_receipt"]))
                continue
            bills = int(fact.get("bills_generated", 0))
            allergy, disturb = bool(fact.get("allergy")), bool(fact.get("disturb_next"))
            pending = (Fraction if state["version"] >= 22 else int)(fact.get("pending_numeric_reduction", 0))
            if not (bills or allergy or disturb or pending):
                continue
            active = target not in protected and directed_source_active(event)
            accepted = bills if active else 0
            if active:
                if state["version"] >= 26:
                    accepted = luoli_resources.add_limited(opponent, "bills", bills)
                elif state["version"] >= 25:
                    luoli_resources.add(opponent, "bills", bills)
                else:
                    opponent["luoli_bills"] = int(opponent.get("luoli_bills", 0)) + bills
                if allergy:
                    opponent["turn"]["luoli_allergy"] = True
                if disturb:
                    if state["version"] >= 26:
                        opponent["miumiu_disturb_next"] = max(
                            int(opponent.get("miumiu_disturb_next", 0)), fact["disturb_reduction"]
                        )
                    elif state["version"] >= 23:
                        opponent["miumiu_disturb_factor_next"] = (
                            Fraction(opponent.get("miumiu_disturb_factor_next", 1))
                            * Fraction(fact.get("disturb_factor", Fraction(4, 5)))
                        )
                    else:
                        opponent["miumiu_disturbed_next"] = True
                if pending:
                    number = Fraction if state["version"] >= 22 else int
                    opponent["miumiu_pending_reductions"] = (
                        number(opponent.get("miumiu_pending_reductions", 0)) + pending
                    )
            effects = []
            if bills:
                if active and accepted < bills:
                    effects.append(f"新账单{accepted}张，已满7张")
                else:
                    effects.append(f"新账单{bills}张")
            if allergy:
                effects.append("过敏")
            if disturb:
                effects.append("下回合非熵扰动")
            if pending:
                effects.append(f"生态耦合：-{_numeric_text(pending, state['version'])}保留到对方下一次数值招式")
            text = "、".join(effects)
            text = f"对方获得{text}" if active else f"专门无视或定向保护阻止{text}；自身成长保留"
            records.append({
                "side": source, "kind": "directed-mirror-transfer", "source_ordinal": event["ordinal"],
                "target_side": target, "bills": accepted,
                "allergy": allergy and active, "disturb_next": disturb and active, "suppressed": not active,
                **({"disturb_factor": fact.get("disturb_factor", Fraction(1))} if 23 <= state["version"] < 26 else {}),
                "next_numeric_reduction": pending if active else 0, "text": text,
            })
            if state["version"] >= 26:
                fact["bills_applied"] = accepted
                if disturb:
                    records[-1]["disturb_reduction"] = fact["disturb_reduction"] if active else 0
                fact["transfer_receipt"] = deepcopy(records[-1])
    return records


def observation(player, *, version=19, adjustments=None):
    """只观测有效的自身正向数值，不把对方减权或负数招式误当最高增益。"""
    events = deepcopy(player["turn"].get("events", []))
    if version >= 23:
        adjustments = adjustments or {}
        for event in events:
            fact = event.get("mirror", {})
            value = Fraction(event.get("gain", 0) if player["turn"].get("battle_v23_reference_preview")
                             else fact.get("native_reference_gain", event.get("gain", 0)))
            value -= Fraction(adjustments.get(int(event["ordinal"]), {}).get("gain", 0))
            event["gain"] = max(Fraction(0), value)
            event["reference_phase"] = REFERENCE_PHASE_V23
    numeric = [
        event
        for event in events
        if event.get("numeric_base") and Fraction(event.get("gain", 0)) > 0 and not event.get("effects_disabled")
    ]
    top = max(numeric, key=lambda event: (Fraction(event["gain"]), -event["ordinal"]), default=None)
    return {"events": events, "top": top, "weight": Fraction(player["weight"])}


def local_move(player, move_id, base, *, disabled=False, copied=False, version=19, draw_context=None):
    """自身资源按招式顺序处理；指向对手的作用留到共同结算。"""
    turn = player["turn"]
    fact = {}
    if disabled:
        return base, fact
    if version >= 23:
        return _local_move_v23(player, move_id, base, draw_context, copied=copied, version=version)
    if copied:
        return base, fact
    native = player["snapshot"]["fighter_id"]
    if base > 0:
        bonus = int(turn.get("miumiu_rebuild_bonus", 0))
        base += bonus
        if bonus:
            fact["rebuild_bonus"] = bonus
    if version >= 20 and native == "luoli" and move_id.startswith("luoli-"):
        fact.update(_luoli_v20_move(player, move_id))
        return base, fact
    if native == "miumiu" and move_id.startswith("miumiu-"):
        slug = move_id.removeprefix("miumiu-")
        humidity = int(player.get("miumiu_humidity", 0))
        fact.update(kind="miumiu", humidity_before=humidity)
        if slug == "mimic" and not turn.get("miumiu_preview"):
            top = turn.get("miumiu_observed", {}).get("top")
            if top:
                reference = max(Fraction(0), Fraction(top.get("gain", 0)))
                fact["mimic_reference"] = reference
                if version >= 22:
                    fact["mimic_native_floor"] = Fraction(base)
                base = max(base, reference)
        elif slug == "softening":
            humidity += 2
        elif slug == "coupling":
            humidity += 1
            fact["next_numeric_reduction"] = 10
        elif slug == "water-life" and humidity:
            turn.setdefault("miumiu_recoveries", []).append(humidity)
            fact["recovery_layers"] = humidity
        elif slug == "rebuild":
            bonus = humidity * 2
            player["miumiu_rebuild_next"] = int(player.get("miumiu_rebuild_next", 0)) + bonus
            fact["next_rebuild_bonus"] = bonus
        elif slug == "disturb":
            fact["disturb_next"] = True
        elif slug == "blank":
            fact["blank_consumed"] = humidity + 2
            humidity = 0
        player["miumiu_humidity"] = humidity
        fact["humidity_after"] = humidity
    elif native == "luoli" and move_id.startswith("luoli-"):
        slug = move_id.removeprefix("luoli-")
        seen = turn.setdefault("luoli_seen", [])
        cucumbers, bills = 0, 0
        if slug == "soba":
            bills, cucumbers = 1, int("parfait" in seen)
        elif slug == "parfait":
            bills, cucumbers = 2, int("soba" in seen)
        elif slug == "with-cat":
            player["luoli_next_bill_bonus"] = int(player.get("luoli_next_bill_bonus", 0)) + 1
        elif slug in {"mutsumi", "mortis"}:
            cucumbers, bills = 2, int(bool({"soba", "parfait"}.intersection(seen)))
        elif slug == "guitar":
            bills, cucumbers = 1, 2 + int(bool({"mutsumi", "mortis"}.intersection(seen)))
        elif slug == "matcha-feast":
            bills = 4 + int("with-cat" in seen)
        elif slug == "joint-live":
            cucumbers = 4 + int(bool({"mutsumi", "mortis"}.intersection(seen)))
        elif slug == "pet-cat" and "pet-cat" not in seen:
            turn["luoli_heart"] = True
            fact["allergy"] = True
        elif slug == "soyo":
            before = player.get("injury_state", "heavy" if player.get("heavy") else "none")
            if before == "heavy":
                player.update(heavy=False, risk=1, injury_state="light")
            elif before == "light":
                player.update(heavy=False, risk=0, injury_state="none")
            fact.update(injury_before=before, injury_after=player.get("injury_state", "none"))
        if bills:
            bills += int(player.pop("luoli_next_bill_bonus", 0))
        generation = 2 if turn.get("luoli_sleep_bonus") else 1
        cucumbers *= generation
        bills *= generation
        player["luoli_cucumbers"] = int(player.get("luoli_cucumbers", 0)) + cucumbers
        fact.update(
            kind="luoli",
            cucumbers_generated=cucumbers,
            bills_generated=bills,
            cucumbers_after=player["luoli_cucumbers"],
            generation_multiplier=generation,
        )
        seen.append(slug)
    return base, fact


def _local_move_v23(player, move_id, base, draw_context, *, copied=False, version=23):
    turn = player["turn"]
    fact = {"version": 23, "reference_phase": REFERENCE_PHASE_V23}
    if base > 0:
        rebuild = int(turn.get("miumiu_rebuild_bonus", 0))
        base += rebuild
        fact["rebuild_bonus"] = rebuild
        fact["softening_bonus_raw"] = int(player.pop("miumiu_softening_pending", 0))
        fact["softening_source_ordinal"] = player.pop("miumiu_softening_pending_source", None)
    if copied:
        return base, fact
    native = player["snapshot"]["fighter_id"]
    if native == "luoli" and move_id.startswith("luoli-"):
        fact.update(luoli_resources.local_move(player, move_id, version=version)
                    if version >= 25 else _luoli_v20_move(player, move_id))
        return base, fact
    if native != "miumiu" or not move_id.startswith("miumiu-"):
        return base, fact
    humidity = int(player.get("miumiu_humidity", 0))
    fact.update(kind="miumiu", humidity_before=humidity)
    direct_split = bool(draw_context and draw_context.get("kind") == "miumiu-v23-split")
    multiplier = 2 if direct_split else 1
    slug = move_id.removeprefix("miumiu-")
    if slug == "observe":
        humidity += multiplier
    elif slug == "softening":
        humidity += 2 * multiplier
        player["miumiu_softening_pending"] = humidity * 2
        player["miumiu_softening_pending_source"] = int(turn.get("draws", len(turn.get("events", ())) + 1))
        fact["softening_armed_raw"] = humidity * 2
    elif slug == "coupling":
        humidity += multiplier
        fact["next_numeric_reduction"] = 10
    elif slug == "water-life":
        turn.setdefault("miumiu_recoveries", []).append(humidity)
        fact["recovery_layers"] = humidity
        fact["recovery_min_units"] = 6
    elif slug == "rebuild":
        bonus = min(10, humidity) * 2
        player["miumiu_rebuild_next"] = int(player.get("miumiu_rebuild_next", 0)) + bonus
        fact["next_rebuild_bonus"] = bonus
        fact["next_rebuild_layers"] = min(10, humidity)
    elif slug == "disturb":
        fact["disturb_next"] = True
        if version >= 26:
            fact["disturb_reduction"] = min(40, 20 + 2 * humidity)
        else:
            fact["disturb_factor"] = 1 - min(Fraction(3, 5), Fraction(1, 5) + Fraction(humidity, 50))
    elif slug == "blank":
        fact.update(blank_consumed=humidity, blank_reserved=humidity, blank_spent=humidity,
                    blank_reserve_phase="v23-real-activation", blank_outcome="pending")
        humidity = 0
    player["miumiu_humidity"] = humidity
    fact.update(humidity_after=humidity, humidity_multiplier=multiplier)
    fact["humidity_gained"] = max(0, humidity - int(fact["humidity_before"]))
    return base, fact


def append_draw_contexts_v23(player, event, *, version):
    """只生成票据；中央负责与实际 pending 队列一起追加和持久化。"""
    contexts = [None] * int(event.get("extra_draws", 0))
    if (version >= 23 and event.get("functional_move_id") == "miumiu-split"
            and not event.get("effects_disabled") and not event.get("copy_context")):
        for index in range(min(2, len(contexts))):
            contexts[index] = {"kind": "miumiu-v23-split", "parent_ordinal": int(event["ordinal"])}
    return contexts


def draw_weight_bonus_v23(player, move, *, version):
    return 1000 * int(player.get("miumiu_humidity", 0)) if version >= 23 and move.move_id == "miumiu-blank" else 0


def recovery_v23(current_units, layers):
    """力竭盘使用十分之一单位；商按点向下取整，最低精确 0.6。"""
    return max(6, (int(current_units) // (10 * (int(layers) + 1))) * 10)


def _joy_gain_v23(player):
    return sum((max(Fraction(0), Fraction(event.get("balance", {}).get(
        "effective_gain_after_interactions", event.get("gain", 0))))
        for event in player["turn"].get("events", ()) if event.get("v23_joy_protected")
        and not event.get("daniya_anger_numeric_invalidated")), Fraction(0))


def adjust_numeric_v23(player, event, *, version, draw_context=None, round_value):
    """登记一次原始底与后置润化；派生复制在共同冻结参考后统一结算。"""
    if version < 23 or event.get("effects_disabled"):
        return
    fact = event.setdefault("mirror", {})
    if fact.get("numeric_v23_registered"):
        return
    fact.update(numeric_v23_registered=True, native_floor_gain=Fraction(event.get("gain", 0)),
                reference_phase=REFERENCE_PHASE_V23)
    if draw_context and draw_context.get("kind") == "miumiu-v23-split":
        fact["split_context"] = deepcopy(draw_context)
    raw = int(fact.get("softening_bonus_raw", 0))
    exact_bonus = battle_balance.number(
        player, raw, version, event=event, stage="miumiu-v23-softening-bonus",
    ) * Fraction(event.get("daniya_resonance_gain_factor", 1)) if raw else Fraction(0)
    bonus = Fraction(round_value(exact_bonus))
    fact["softening_bonus_exact"] = exact_bonus
    fact["softening_bonus_effective"] = bonus
    fact["softening_resonance_factor"] = Fraction(event.get("daniya_resonance_gain_factor", 1))
    fact["native_reference_gain"] = Fraction(event.get("gain", 0)) + bonus
    if bonus:
        _add_gain(player, event, bonus)


def _global_factors_v23(player, event):
    turn = player["turn"]
    joy = bool(event.get("v23_joy_protected"))
    own_reality = Fraction(13, 10) if turn.get("xixi_reality") else Fraction(1)
    equipment = Fraction(event.get("v23_joy_equipment_factor" if joy else "xixi_gain_factor",
                                    own_reality if joy else turn.get("xixi_positive_gain_factor", 1)))
    return {"mirror": Fraction(1) if joy else Fraction(turn.get("mirror_gain_factor", 1)),
            "firefly": Fraction(1) if joy else Fraction(turn.get("firefly_positive_gain_factor", 1)),
            "xixi-own": own_reality, "xixi-enemy": equipment / own_reality,
            "receiver": Fraction(event.get("daniya_resonance_gain_factor",
                                            player.get("daniya_resonance_gain_factor", 1)))}


def _fixed_passive_v23(event):
    fact = event.get("juejue_start_passive_bonus") or event.get("juejue_v23_passive")
    if fact and fact.get("fixed_bonus"):
        return max(Fraction(0), Fraction(fact.get("gain", 0)))
    records = event.get("balance", {}).get("fixed_passive_adjustments", ())
    seen, result = set(), Fraction(0)
    for record in records:
        key = record.get("key")
        if record.get("fixed_bonus") and key not in seen:
            result += max(Fraction(0), Fraction(record.get("gain", 0)))
            seen.add(key)
    return result


def _numeric_operations_v23(entry, factors):
    """全轮因子即使此前临时底为零也生效；局部沙控制只保留真实选中票据。"""
    operations = deepcopy(entry.get("v23_operations", []))
    if not operations and Fraction(entry.get("gain", 0)) > 0 and all(
            factors[k] == 1 for k in ("mirror", "firefly", "xixi-own", "xixi-enemy")):
        operations.append({"kind": "fixed", "requested": Fraction(entry["gain"]), "applied": entry["gain"]})
    ranks = {"sand-body": 0, "coupling": 1, "mirror": 2, "xixi": 3, "firefly": 4}
    for family, factor in (("mirror", factors["mirror"]),
                           ("xixi", factors["xixi-own"] * factors["xixi-enemy"]),
                           ("firefly", factors["firefly"])):
        if factor == 1 or any(op.get("family") == family for op in operations):
            continue
        position = next((i for i, op in enumerate(operations)
                         if ranks.get(op.get("family"), 1) > ranks[family]), len(operations))
        operations.insert(position, {"kind": "factor", "family": family, "factor": factor,
                                     "requested": Fraction(0), "applied": Fraction(0),
                                     "phase_global_completion": True})
    return operations


def _controlled_recipe_v23(base, soft, operations, target_factors, inherited=None):
    """分裂引用已生效本方值；新独立软化仍逐操作处理，局部控制从不继承。"""
    carried = Fraction(base) if inherited is not None else Fraction(0)
    fresh = Fraction(soft) + (Fraction(0) if inherited is not None else Fraction(base))
    receipts = []
    for op in operations:
        before = carried + fresh
        kind, family = op["kind"], op.get("family")
        if kind == "whole":
            carried = fresh = Fraction(0)
        elif kind == "fixed":
            deduction = min(before, max(Fraction(0), Fraction(op["requested"])))
            from_carried = min(carried, deduction)
            carried -= from_carried
            fresh = max(Fraction(0), fresh - (deduction - from_carried))
        elif kind == "factor":
            factor = Fraction(op.get("factor", 1))
            carry_factor = factor
            if inherited is not None and family in {"mirror", "firefly", "xixi"}:
                keys = ("xixi-own", "xixi-enemy") if family == "xixi" else (family,)
                carry_factor = Fraction(1)
                for key in keys:
                    expected = target_factors[key]
                    if expected != 1 and Fraction(inherited.get(key, 1)) != expected:
                        carry_factor *= expected
            carried *= carry_factor
            fresh *= factor
            if op.get("rounding") == "floor" and carried + fresh < before:
                exact = carried + fresh
                correction = exact - exact.__floor__()
                from_carried = min(carried, correction)
                carried -= from_carried
                fresh -= correction - from_carried
        else:
            raise ValueError(f"未知Battle23数值操作类型：{kind}")
        receipts.append({"kind": kind, "family": family, "before": before, "after": carried + fresh,
                         "source_global_checked": inherited is not None and family in {"mirror", "firefly", "xixi"},
                         "source_global_inherited": (inherited is not None and kind == "factor"
                                                     and family in {"mirror", "firefly", "xixi"} and carry_factor == 1),
                         **({"carried_factor": carry_factor} if kind == "factor" else {})})
    return carried + fresh, receipts


def finalize_numeric_v23(state, cancelled, *, remaining, round_value):
    """确定取消后，按真实本方序列读取有效底，复制已校准收益不再乘本源。"""
    if state["version"] < 23 or state.get("battle_v23_reference_preview"):
        return []
    observations = state.get("battle_v23_frozen", {}).get("observations", state.get("miumiu_observations", []))
    records = []
    for side, player in enumerate(state["sides"]):
        previous = []
        top = observations[1 - side].get("top") if observations else None
        reference = max(Fraction(0), Fraction(top.get("gain", 0))) if top else Fraction(0)
        for event in player["turn"]["events"]:
            fact = event.get("mirror", {})
            factors = _global_factors_v23(player, event)
            fact["global_factors_applied"] = deepcopy(factors)
            if fact.get("numeric_v23_settled"):
                previous.append(event)
                continue
            fact["numeric_v23_settled"] = True
            entry = cancelled[side].get(int(event["ordinal"]), {})
            if (not event.get("numeric_base") or event.get("effects_disabled")
                    or entry.get("v23_whole_cancel") or event.get("daniya_anger_numeric_invalidated")
                    or Fraction(event.get("gain", 0)) <= 0):
                previous.append(event)
                continue
            if event.get("functional_move_id") != "miumiu-mimic" and not fact.get("split_context"):
                previous.append(event)
                continue
            receiver_factor = factors["receiver"]
            registration = Fraction(fact.get("softening_resonance_factor", 1))
            receiver_update = receiver_factor / registration
            soft_raw = Fraction(fact.get("softening_bonus_effective", 0)) * receiver_update
            passive_raw = _fixed_passive_v23(event) * receiver_factor
            post_bonus = soft_raw + passive_raw
            operations = _numeric_operations_v23(entry, factors)
            fixed = sum((Fraction(op["requested"]) for op in operations if op["kind"] == "fixed"), Fraction(0))
            floor = max(Fraction(0), Fraction(fact.get("native_floor_gain", event.get("gain", 0)))
                        * receiver_update - passive_raw)
            raw_desired = floor
            if event.get("functional_move_id") == "miumiu-mimic":
                raw_reference = reference * receiver_factor
                raw_desired = max(raw_desired, raw_reference)
                fact.update(mimic_reference=reference, mimic_reference_effective=raw_reference,
                            mimic_receiver_factor=receiver_factor,
                            mimic_factor_policy="enemy-reference-new-receiver-factor")
            chosen = None
            inherited = None
            if fact.get("split_context"):
                candidates = [e for e in previous if e.get("numeric_base") and not e.get("effects_disabled")
                              and remaining(cancelled, side, e) > 0]
                chosen = max(candidates, key=lambda e: (remaining(cancelled, side, e), -e["ordinal"]), default=None)
                globals_only = [op for op in operations if op.get("family") in {"mirror", "xixi", "firefly"}]
                current_comparison, _ = _controlled_recipe_v23(raw_desired, 0, globals_only, factors)
                source_factors = (deepcopy(chosen.get("mirror", {}).get("global_factors_applied", {}))
                                  if chosen else None)
                source_comparison, _ = (_controlled_recipe_v23(remaining(cancelled, side, chosen), 0,
                    globals_only, factors, source_factors) if chosen else (Fraction(0), []))
                if chosen and source_comparison > current_comparison:
                    raw_desired = remaining(cancelled, side, chosen)
                    inherited = source_factors
                else:
                    chosen = None
                fact.update(split_reference_phase=SPLIT_PHASE_V23,
                            split_reference_ordinal=chosen["ordinal"] if chosen else event["ordinal"],
                            split_reference_gain=raw_desired,
                            split_inherited_global_factors=deepcopy(inherited),
                            split_comparison_current=current_comparison,
                            split_comparison_source=source_comparison,
                            split_factor_policy="own-effective-reference-factor-inherited")
            desired, control_receipts = _controlled_recipe_v23(raw_desired, post_bonus, operations, factors, inherited)
            raw_desired = max(raw_desired + post_bonus, desired)
            old_remaining = remaining(cancelled, side, event)
            old_deduction = Fraction(entry.get("gain", 0))
            raw_delta = raw_desired - Fraction(event.get("gain", 0))
            if raw_delta:
                _add_gain(player, event, raw_delta)
            deduction = raw_desired - desired
            if entry or deduction:
                entry = cancelled[side].setdefault(int(event["ordinal"]),
                    {"ordinal": int(event["ordinal"]), "gain": Fraction(0), "reasons": []})
                entry["gain"] = deduction
                entry["v23_recipe_recalculation"] = {
                    "before": old_deduction, "after": deduction, "fixed_requested": fixed,
                    "effective_exact": desired, "operations": control_receipts,
                }
                player["weight"] -= deduction - old_deduction
            delta = desired - old_remaining
            fact.update(derived_gain=delta, derived_raw_gain=raw_delta, settled_numeric_gain=desired,
                        fixed_requested=fixed, numeric_operations=deepcopy(operations),
                        fixed_passive_post_gain=passive_raw, fixed_passive_raw=_fixed_passive_v23(event))
            fact["numeric_control_receipts"] = control_receipts
            if delta or fact.get("split_context") or event.get("functional_move_id") == "miumiu-mimic":
                records.append({"side": side, "kind": "miumiu-v23-numeric", "source_ordinal": event["ordinal"],
                                "reference_phase": REFERENCE_PHASE_V23, "native_floor": floor,
                                "receiver_factor": receiver_factor, "raw_enemy_reference": reference,
                                "mimic_factor_policy": fact.get("mimic_factor_policy"),
                                "split_factor_policy": fact.get("split_factor_policy"),
                                "derived_gain": delta, "softening_bonus": fact.get("softening_bonus_effective", 0),
                                "fixed_requested": fixed, "control_deduction_before": old_deduction,
                                "control_deduction_after": deduction,
                                "text": (f"流形数值结算：第{event['ordinal']}招完成拟态或分裂；"
                                         "最终增益见本轮有效数值账")})
            previous.append(event)
    for side, player in enumerate(state["sides"]):
        top = observations[1 - side].get("top") if observations else None
        if not top:
            continue
        for event in player["turn"]["events"]:
            fact = event.get("mirror", {})
            if (event.get("functional_move_id") != "miumiu-observe" or event.get("effects_disabled")
                    or not fact or fact.get("observe_v23_settled")):
                continue
            fact["observe_v23_settled"] = True
            candidates = [e for e in player["turn"]["events"] if e.get("numeric_base")
                          and not e.get("effects_disabled") and remaining(cancelled, side, e) > 0]
            chosen = max(candidates, key=lambda e: (remaining(cancelled, side, e), -e["ordinal"]), default=None)
            if chosen is None:
                continue
            factors = _global_factors_v23(player, chosen)
            factor = factors["mirror"] * factors["firefly"] * factors["xixi-own"] * factors["xixi-enemy"]
            receiver_factor = factors["receiver"]
            exact_bonus = Fraction(top["gain"]) / 4 * receiver_factor * factor
            bonus = Fraction(round_value(exact_bonus))
            _add_gain(player, chosen, bonus)
            fact.update(observe_reference_ordinal=top["ordinal"], observe_target_ordinal=chosen["ordinal"],
                        observe_bonus=bonus, observe_bonus_exact=exact_bonus,
                        observe_raw_reference=Fraction(top["gain"]), observe_receiver_factor=receiver_factor,
                        observe_global_factors=deepcopy(factors),
                        observe_factor_policy="enemy-reference-new-receiver-factor")
            records.append({"side": side, "kind": "miumiu-v23-observe", "source_ordinal": event["ordinal"],
                            "reference_phase": REFERENCE_PHASE_V23, "reference_ordinal": top["ordinal"],
                            "target_ordinal": chosen["ordinal"], "bonus": bonus,
                            "exact_bonus": exact_bonus, "receiver_factor": receiver_factor,
                            "raw_enemy_reference": Fraction(top["gain"]),
                            "factor_policy": "enemy-reference-new-receiver-factor",
                            "text": f"流形·观测：自身第{chosen['ordinal']}招追加{bonus}"})
    return records


def _luoli_v20_move(player: dict, move_id: str) -> dict:
    """只产生原生洛璃资源；连携读本方已生效招式，结算倍增延后处理。"""
    turn = player["turn"]
    slug = move_id.removeprefix("luoli-")
    seen = turn.setdefault("luoli_seen", [])
    cucumbers, bills = 0, 0
    fact = {"kind": "luoli", "version": 20}
    if slug == "soba":
        cucumbers = int("parfait" in seen)
        bills = 1 + cucumbers
    elif slug == "parfait":
        cucumbers = int("soba" in seen)
        bills = 2 + cucumbers
    elif slug == "with-cat":
        turn["luoli_bill_bonus"] = int(turn.get("luoli_bill_bonus", 0)) + 2
        fact["bill_bonus"] = turn["luoli_bill_bonus"]
    elif slug == "mutsumi":
        cucumbers = 2
        bills = 2 if {"soba", "parfait"}.intersection(seen) else 0
    elif slug == "mutsumi-moko":
        turn["luoli_cucumber_doubles"] = int(turn.get("luoli_cucumber_doubles", 0)) + 1
        fact["cucumber_doubles"] = turn["luoli_cucumber_doubles"]
    elif slug == "live":
        cucumbers = 4 + 2 * int("mutsumi" in seen)
        bills = 4
    elif slug == "pet-cat" and "pet-cat" not in seen:
        turn["luoli_heart"] = True
        fact["allergy"] = True
    if bills:
        bills += int(turn.get("luoli_bill_bonus", 0))
    generation = 2 if turn.get("luoli_sleep_bonus") else 1
    cucumbers *= generation
    bills *= generation
    player["luoli_cucumbers"] = int(player.get("luoli_cucumbers", 0)) + cucumbers
    fact.update(
        cucumbers_generated=cucumbers, bills_generated=bills,
        cucumbers_after=player["luoli_cucumbers"], generation_multiplier=generation,
    )
    seen.append(slug)
    return fact


def _numeric(events, remaining, cancelled, side):
    return [event for event in events if event.get("numeric_base") and remaining(cancelled, side, event) > 0]


def _next_numeric_v23(events, cancelled, side):
    """固定减量没有取消这次真实数值招；后续耦合仍指向它而非追击后招。"""
    return [event for event in events if event.get("numeric_base") and Fraction(event.get("gain", 0)) > 0
            and not event.get("effects_disabled") and not event.get("daniya_anger_numeric_invalidated")
            and not cancelled[side].get(int(event["ordinal"]), {}).get("v23_whole_cancel")]


def _add_gain(player, event, amount):
    amount = Fraction(amount)
    event["gain"] += amount
    event["has_numeric_contribution"] = event["gain"] != 0
    player["weight"] += amount
    if not any(later is event for later in player["turn"]["events"]):
        event["total"] += amount
    for later in player["turn"]["events"]:
        if later["ordinal"] >= event["ordinal"]:
            later["total"] += amount


def prepare_interactions(state, domain, cancelled, protected, seed, *, choose, remaining, reduce, cancel, version=19):
    """冻结双方完整招式后统一处理，真实消息先后不能成为优势。"""
    records = []
    sides = state["sides"]
    for source, player in enumerate(sides):
        target = 1 - source
        opponent = sides[target]
        target_events = opponent["turn"]["events"]
        queued = (Fraction if version >= 22 else int)(opponent.pop("miumiu_pending_reductions", 0))
        if target in protected:
            queued = 0
        if queued:
            candidates = (_next_numeric_v23(target_events, cancelled, target) if version >= 23 else
                          _numeric(target_events, remaining, cancelled, target))
            if candidates:
                joy_blocked = version >= 23 and bool(candidates[0].get("v23_joy_protected"))
                applied = Fraction(0) if joy_blocked else reduce(
                    cancelled, target, candidates[0], queued, "生态耦合·跨回合",
                    **({"family": "coupling"} if version >= 23 else {}),
                )
                records.append(
                    {"side": source, "text": f"上回合生态耦合：对方第{candidates[0]['ordinal']}招减少"
                     f"{_numeric_text(applied, version)}",
                     **({"target_ordinal": candidates[0]["ordinal"], "protected": joy_blocked,
                         "blocked": joy_blocked, "pending_consumed": queued} if version >= 23 else {})}
                )
            else:
                opponent["miumiu_pending_reductions"] = queued
        for event in player["turn"]["events"]:
            fact = event.get("mirror", {})
            if not fact or target in protected:
                continue
            if version < 21:
                bills = int(fact.get("bills_generated", 0))
                opponent["luoli_bills"] = int(opponent.get("luoli_bills", 0)) + bills
                if fact.get("allergy"):
                    opponent["turn"]["luoli_allergy"] = True
                if fact.get("disturb_next"):
                    opponent["miumiu_disturbed_next"] = True
            if fact.get("next_numeric_reduction"):
                candidates = [
                    e for e in (_next_numeric_v23(target_events, cancelled, target) if version >= 23 else
                                _numeric(target_events, remaining, cancelled, target))
                    if e["ordinal"] > event["ordinal"]
                ]
                if candidates:
                    reduction = battle_balance.number(player, 10, version, event=event, stage="coupling-reduction")
                    joy_blocked = version >= 23 and bool(candidates[0].get("v23_joy_protected"))
                    applied = Fraction(0) if joy_blocked else reduce(
                        cancelled, target, candidates[0], reduction, "生态耦合",
                        **({"family": "coupling"} if version >= 23 else {}),
                    )
                    records.append(
                        {"side": source, "text": f"生态耦合：对方第{candidates[0]['ordinal']}招减少"
                         f"{_numeric_text(applied, version)}",
                         **({"source_ordinal": event["ordinal"], "target_ordinal": candidates[0]["ordinal"],
                             "protected": joy_blocked, "blocked": joy_blocked} if version >= 23 else {})}
                    )
                else:
                    if version >= 21:
                        fact["pending_numeric_reduction"] = battle_balance.number(
                            player, 10, version, event=event, stage="coupling-future-reduction",
                        )
                    else:
                        opponent["miumiu_pending_reductions"] = int(opponent.get("miumiu_pending_reductions", 0)) + 10
                        records.append(
                            {"side": source, "text": "生态耦合：本回合没有后续数值招式，-10保留到下一次数值招式"}
                        )
            if event.get("functional_move_id") == "miumiu-shallow":
                candidates = _numeric(target_events, remaining, cancelled, target)
                if candidates:
                    ordinal, roll = choose(
                        seed,
                        f"{state['round']}:mirror:shallow:{source}:{event['ordinal']}",
                        tuple((e["ordinal"], 1) for e in candidates),
                        version=state["version"],
                    )
                    chosen = next(e for e in candidates if e["ordinal"] == ordinal)
                    joy_blocked = version >= 23 and bool(chosen.get("v23_joy_protected"))
                    applied = Fraction(0) if joy_blocked else cancel(cancelled, target, chosen, "浅层非熵适应")
                    records.append(
                        {
                            "side": source,
                            "text": f"浅层非熵适应：对方第{ordinal}招数值归零，功能保留",
                            "target_ordinal": ordinal,
                            "roll": roll,
                            "cancelled_gain": applied,
                            **({"source_ordinal": event["ordinal"]} if version >= 24 else {}),
                            **({"protected": joy_blocked, "blocked": joy_blocked} if version >= 23 else {}),
                        }
                    )
    # 观测只读取共同基础预演，不让两只缪缪彼此反复放大。
    observations = (state.get("battle_v23_frozen", {}).get("observations", state.get("miumiu_observations", []))
                    if version >= 23 else state.get("miumiu_observations", []))
    for source, player in enumerate(sides):
        top = observations[1 - source].get("top") if observations else None
        for event in tuple(player["turn"]["events"]):
            if event.get("functional_move_id") != "miumiu-observe" or not top or not event.get("mirror"):
                continue
            if version >= 23:
                continue
            candidates = _numeric(player["turn"]["events"], remaining, cancelled, source)
            if not candidates:
                continue
            chosen = max(candidates, key=lambda e: (remaining(cancelled, source, e), -e["ordinal"]))
            bonus = max(Fraction(0), Fraction(top.get("gain", 0))) / 4
            _add_gain(player, chosen, bonus)
            records.append(
                {
                    "side": source,
                    "text": f"流形·观测：自身第{chosen['ordinal']}招追加{bonus}",
                    "target_ordinal": chosen["ordinal"],
                    "bonus": bonus,
                    **({"reference_phase": REFERENCE_PHASE_V23, "reference_ordinal": top["ordinal"]}
                       if version >= 23 else {}),
                }
            )
    for side, player in enumerate(sides):
        turn = player["turn"]
        hit_sleep = bool(domain and domain.get("hit_side") == side and "luoli-sleep" in domain["domain_ids"][side])
        if hit_sleep:
            turn["luoli_sleep_hit"] = True
            player["luoli_sleep_next"] = True
            domain["mirror_effects"] = ([
                "睡觉命中：本轮重伤和力竭权重减半，下轮多抽1次，首个有效数值招临时+12，不能再抽睡觉"
            ] if version >= 26 else [
                "睡觉命中：本回合获取与重伤/力竭权重减半，下回合获取与黄瓜/账单生成翻倍"
                + ("、再抽1次且不能抽到睡觉" if version >= 20 else "")
            ])
        if version >= 26:
            amount = turn.get("miumiu_disturb", 0)
            if amount and side not in protected:
                first = next((event for event in turn["events"] if not event.get("effects_disabled")
                              and remaining(cancelled, side, event) > 0), None)
                if first:
                    applied = reduce(cancelled, side, first, amount, "非熵扰动", family="disturb")
                    records.append({"side": side, "kind": "miumiu-v26-disturb", "requested": amount,
                                    "target_ordinal": first["ordinal"], "applied": applied,
                                    "text": f"非熵扰动：第{first['ordinal']}招减少{_numeric_text(applied, version)}"})
            continue
        if version >= 20:
            # 新盘的资源与睡觉改在双方数值交互完成后按净增益结算。
            # 缪缪扰动仍按旧规则作用于正向事件及后置正向奖励。
            factor = (Fraction(turn.get("miumiu_disturb_factor", 1)) if version >= 23
                      else Fraction(4, 5) if turn.get("miumiu_disturbed") else Fraction(1))
            turn["mirror_gain_factor"] = factor
            if factor != 1:
                for event in turn["events"]:
                    if version >= 23 and event.get("v23_joy_protected"):
                        continue
                    effective = remaining(cancelled, side, event)
                    if effective > 0:
                        reduce(cancelled, side, event, effective * (1 - factor), "本回合正向获取倍率",
                               **({"kind": "factor", "factor": factor, "family": "mirror"}
                                  if version >= 23 else {}))
                text = (f"本回合正向获取约为原值的{float(factor) * 100:.2f}%；非熵扰动" if version >= 23 else
                        f"本回合正向获取×{factor}；非熵扰动")
                records.append({"side": side, "text": text, "factor": factor})
            continue
        cucumbers = int(player.get("luoli_cucumbers", 0))
        bills = int(player.get("luoli_bills", 0))
        factor = max(
            Fraction(0),
            1
            + Fraction(cucumbers, 10) * (2 if turn.get("luoli_heart") else 1)
            - Fraction(bills, 20) * (2 if turn.get("luoli_allergy") else 1),
        )
        factor *= 2 if turn.get("luoli_sleep_bonus") else 1
        factor *= Fraction(1, 2) if hit_sleep else 1
        factor *= Fraction(4, 5) if turn.get("miumiu_disturbed") else 1
        turn["mirror_gain_factor"] = factor
        if factor != 1:
            for event in player["turn"]["events"]:
                effective = remaining(cancelled, side, event)
                if effective <= 0:
                    continue
                if factor > 1:
                    _add_gain(player, event, effective * (factor - 1))
                else:
                    reduce(cancelled, side, event, effective * (1 - factor), "本回合正向获取倍率")
            records.append(
                {"side": side, "text": f"本回合正向获取×{factor}；黄瓜{cucumbers}、账单{bills}", "factor": factor}
            )
    return records


def gain(player, amount, *, version=19):
    """领域追加和回合后置奖励同样遵守本回合正向获取倍率。"""
    value = Fraction(amount)
    return value * Fraction(player["turn"].get("mirror_gain_factor", 1)) if value > 0 else value


def final_effects(state, domain, protected, *, queue_debt=None):
    records = []
    if state["version"] >= 23:
        for source, current in enumerate(state["sides"]):
            for event in current["turn"]["events"]:
                fact = event.get("mirror", {})
                if "blank_reserved" not in fact:
                    continue
                successful = bool(domain and domain.get("hit_side") == source)
                allowed = (event.get("domain_eligible", True) and directed_source_active(event)
                           and 1 - source not in protected)
                fact["blank_outcome"] = "hit" if successful and allowed else "suppressed" if successful else "failed"
    if not domain or domain.get("hit_side") not in (0, 1):
        return records
    side = domain["hit_side"]
    target = 1 - side
    if target in protected:
        return records
    player = state["sides"][side]
    opponent = state["sides"][target]
    for event in player["turn"]["events"]:
        consumed = int(event.get("mirror", {}).get("blank_consumed", 0))
        if not consumed or not event.get("domain_eligible", True):
            continue
        if state["version"] >= 21 and not directed_source_active(event):
            continue
        before = Fraction(opponent["weight"])
        reduction = battle_balance.number(player, consumed * 10, state["version"], event=event, stage="blank-reduction")
        joy_gain = Fraction(0)
        if state["version"] >= 23:
            joy_gain = _joy_gain_v23(opponent)
        floor = min(before, Fraction(1, 10) + joy_gain) if state["version"] >= 23 else Fraction(1, 10)
        opponent["weight"] = max(floor, before - reduction)
        debt = consumed // 5 if state["version"] >= 23 else int(consumed > 5)
        if queue_debt is not None:
            queue_debt(state, target, side, event["ordinal"], debt, "mirror-blank")
        else:
            opponent["next_debt"] += debt
        records.append(
            {
                "side": side,
                "text": (f"{'⠀' if state['version'] >= 23 else '（空白）'}消耗{consumed}层润化："
                         f"对方最终点数-{before - opponent['weight']}，下回合-{debt}招"),
                "consumed": consumed,
                "before": before,
                "after": opponent["weight"],
                "next_debt": debt,
                **({"v23_joy_protected_gain": joy_gain, "reduction_floor": floor} if state["version"] >= 23 else {}),
                **({"balance_requested_reduction": reduction} if state["version"] >= 22 else {}),
            }
        )
    return records


def finish_round(player, *, version=19):
    turn = player["turn"]
    before = {"cucumbers": int(player.get("luoli_cucumbers", 0)), "bills": int(player.get("luoli_bills", 0))}
    if version < 25:
        player["luoli_cucumbers"] = before["cucumbers"] if turn.get("luoli_heart") else max(0, before["cucumbers"] - 5)
        player["luoli_bills"] = before["bills"] if turn.get("luoli_allergy") else max(0, before["bills"] - 5)
    next_turn = {
        "luoli_sleep_bonus": bool(player.pop("luoli_sleep_next", False)),
        "miumiu_disturbed": bool(player.pop("miumiu_disturbed_next", False)),
        "miumiu_rebuild_bonus": int(player.pop("miumiu_rebuild_next", 0)),
    }
    if version >= 26:
        next_turn["miumiu_disturb"] = player.pop("miumiu_disturb_next", 0)
    elif version >= 23:
        next_turn["miumiu_disturb_factor"] = Fraction(player.pop("miumiu_disturb_factor_next", 1))
    if version >= 20:
        player["luoli_debts"] = 0
        next_turn["luoli_sleep_blocked"] = next_turn["luoli_sleep_bonus"]
        # 末回合保留事件审计而不创建 fresh_turn，也必须清空临时状态。
        # 保留资源已按清理前的心音/过敏标记完成，旧版本不改变。
        turn.pop("luoli_heart", None)
        turn.pop("luoli_allergy", None)
    return deepcopy(next_turn)


def prepare_debts(
    state: dict, cancelled: list[dict], protected: set[int], seed: str,
    *, choose: Callable, cancel: Callable, version: int = 19,
) -> list[dict]:
    """账单按持有者冻结门槛得债务；冻结事件集合后无放回抽取，事实可审计。

    在 prepare_interactions 已转移本回合账单后调用。取消具体语义由主引擎
    的 cancel 回调负责，避免在资源层偷偷回放功能或重抽轮盘。
    """
    if version >= 26:
        # 只登记本轮保护。满七张在胜负盘结清，不再抽取或取消任何一招。
        for side, player in enumerate(state["sides"]):
            if side in protected:
                player["turn"]["luoli_bills_protected"] = True
        return []
    if version < 20:
        return []
    records = []
    for side, player in enumerate(state["sides"]):
        turn = player["turn"]
        if "luoli_debt_facts" in turn:
            records.extend(deepcopy(turn["luoli_debt_facts"]))
            continue
        bills = int(player.get("luoli_bills", 0))
        _, debt_bills = battle_balance.bill_policy(player, version)
        debt = bills // debt_bills
        player["luoli_debts"] = debt
        candidates = [
            event for event in player["turn"]["events"]
            if not event.get("effects_disabled") and not event.get("luoli_debt_invalidated")
        ]
        selected = []
        blocked = side in protected
        if not blocked:
            for index in range(min(debt, len(candidates))):
                ordinal, roll = choose(
                    seed, f"{state['round']}:mirror:debt:{side}:{index}",
                    tuple((event["ordinal"], 1) for event in candidates), version=state["version"],
                )
                event = next(event for event in candidates if event["ordinal"] == ordinal)
                candidates.remove(event)
                applied = cancel(cancelled, side, event, "欠债")
                event["luoli_debt_invalidated"] = True
                selected.append({"ordinal": ordinal, "roll": roll, "cancelled_gain": applied})
        if debt:
            fact = {
                "side": side, "text": f"账单{bills}张产生欠债{debt}层；本回合选中{len(selected)}招",
                "bills": bills, "debts": debt, "selected": selected, "protected": blocked,
                **({"debt_bills": debt_bills} if version >= 22 else {}),
            }
            turn["luoli_debt_facts"] = [deepcopy(fact)]
            records.append(fact)
        else:
            turn["luoli_debt_facts"] = []
    return records


def settle_round_resources(
    state: dict, *, round_value: Callable[[Fraction], int], version: int = 19,
) -> list[dict]:
    """冻结双方完整数值后结算 v20 资源，round_value 由主引擎统一取整。

    黄瓜/账单普通效果以本回合正净增益为基数；心音/过敏各自将对应基数
    替换为累计权重。两项都读同一冻结权重，不能让其中一项先复利。
    睡觉最后作用于该回合修正后的净增益，不放大继承的回合起点。
    """
    if version >= 26:
        return mirror_battle_v26.settle_resources(state, round_value=round_value, joy_gain=_joy_gain_v23)
    if version < 20:
        return []
    weights = tuple(Fraction(player["weight"]) for player in state["sides"])
    records = []
    for side, player in enumerate(state["sides"]):
        turn = player["turn"]
        if "luoli_settlement_facts" in turn:
            records.extend(deepcopy(turn["luoli_settlement_facts"]))
            continue
        doubles = int(turn.get("luoli_cucumber_doubles", 0))
        cucumbers_before = int(player.get("luoli_cucumbers", 0))
        if version >= 25:
            luoli_resources.double_new_cucumbers(player)
            cucumbers = int(player["luoli_cucumbers"])
        else:
            cucumbers = cucumbers_before * (2 ** doubles)
            player["luoli_cucumbers"] = cucumbers
        bills = int(player.get("luoli_bills", 0))
        start = Fraction(player.get("round_start_weight", 5))
        weight = weights[side]
        net = weight - start
        positive_net = max(Fraction(0), net)
        cucumber_base = weight if turn.get("luoli_heart") else positive_net
        bill_base = weight if turn.get("luoli_allergy") else positive_net
        joy_gain = Fraction(0)
        if version >= 23:
            joy_gain = _joy_gain_v23(player)
            bill_base = max(Fraction(0), bill_base - joy_gain)
        effective_cucumbers = battle_balance.effective_cucumbers(player, cucumbers, version)
        cucumber_bonus = cucumber_base * effective_cucumbers / 10
        adjustments = []
        bill_penalty_bps, debt_bills = battle_balance.bill_policy(player, version)
        bill_penalty = bill_base * Fraction(bills * bill_penalty_bps, 10000)
        sleep_factor = (2 if turn.get("luoli_sleep_bonus") else 1) * (
            Fraction(1, 2) if turn.get("luoli_sleep_hit") else 1
        )
        adjusted = start + (net + cucumber_bonus - bill_penalty) * sleep_factor
        protected_sleep_gain = joy_gain * (1 - sleep_factor) if sleep_factor < 1 else Fraction(0)
        adjusted += protected_sleep_gain
        resource_floor = min(weight, Fraction(1) + joy_gain) if version >= 23 else Fraction(1)
        after = max(resource_floor, Fraction(round_value(adjusted)))
        player["weight"] = after
        turn["luoli_settlement_facts"] = []
        if cucumbers or bills or sleep_factor != 1:
            fact = {
                "side": side, "text": f"净增益结算：黄瓜{cucumbers}、账单{bills}，胜率权重{weight}→{after}",
                "kind": "luoli-v20-settlement", "before": weight, "after": after,
                "round_start_weight": start, "net_gain": net,
                "cucumbers_before_doubling": cucumbers_before, "cucumber_doubles": doubles,
                "cucumbers": cucumbers, "bills": bills, "cucumber_base": cucumber_base,
                **({"resource_round": state["round"], "resource_batches": deepcopy(player["luoli_resource_batches"])}
                   if version >= 25 else {}),
                "bill_base": bill_base, "cucumber_bonus": cucumber_bonus, "bill_penalty": bill_penalty,
                "sleep_factor": sleep_factor,
                **({"v23_joy_protected_gain": joy_gain, "v23_joy_sleep_restored": protected_sleep_gain,
                    "v23_resource_floor": resource_floor}
                   if version >= 23 else {}),
                **({"effective_cucumbers": effective_cucumbers, "balance_adjustments": adjustments,
                    "bill_penalty_bps": bill_penalty_bps, "debt_bills": debt_bills}
                   if version >= 22 else {}),
            }
            turn["luoli_settlement_facts"] = [deepcopy(fact)]
            records.append(fact)
    return records
