"""将已提交对战事实投影成图卡；不在渲染中抽盘或做资源结算。"""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

from ..domain.battle import weight_label
from ..domain.battle_balance import configured_profile
from ..domain.battle_catalog import (
    BATTLE_VERSION,
    COUNT_WHEEL,
    DANIYA_FORM_DISILLUSION,
    DANIYA_FORM_STAGING,
    FIGHTERS_BY_ID,
    FIREFLY_FORM_FIREFLY,
    FIREFLY_FORM_SAM,
    HEAVY_COUNT_WHEEL,
    INJURY_NAMES,
    INJURY_WEIGHT_SCALE,
    INJURY_WHEELS,
    JUEJUE_ACCELERATION_TIERS_V28,
    JUEJUE_DELAY_TIERS,
    JUEJUE_FORM_TIME,
    JUEJUE_FORM_VIRTUAL,
    JUEJUE_ZERO_GAIN_V28,
    LEGACY_LOOT_ATTEMPTS,
    LOOT_ATTEMPTS,
    MOVE_WEIGHT_SCALE,
    TOOLS_BY_ID,
    VICTORY_WEIGHT_SCALE,
    fighter_form_moves,
    fighter_moves,
    juejue_realization_gain,
)
from ..domain.battle_views import BattleView, BattleWheelCard, BattleWheelSegment, FighterCard
from ..domain.daniya_battle import FIXED_BLACK_HOLE_WHEEL
from ..domain.daniya_catalog import BLACK_HOLE
from ..domain.daniya_resonance import RESONANCE_NAMES, RESONANCE_WHEEL
from ..domain.dispatch import safe_display_name
from ..domain.dispatch_views import DispatchLine as Line
from ..domain.dispatch_views import DispatchPanel as Panel
from ..domain.dispatch_views import DispatchPigCard
from ..domain.display import format_length, format_weight
from ..domain.models import CommandIdentity
from ..domain.xixi_battle_catalog import (
    EMPEROR_GAIN,
    HEXTECH_NAMES,
    HEXTECH_SPECS,
    XIXI_CORE_NAME,
    XIXI_FORM_CELESTIAL,
    XIXI_FORM_EMPEROR,
)

STATUS_NAMES = {
    "pending": "等待应战",
    "active": "交锋中",
    "completed": "力竭终局",
    "declined": "邀请已拒绝",
    "cancelled": "邀请已取消",
    "expired": "超时结束",
    "surrendered": "认输结束",
}

JUEJUE_FORM_NAMES = {
    JUEJUE_FORM_TIME: "时之沙",
    JUEJUE_FORM_VIRTUAL: "虚拟声",
}

DANIYA_FORM_NAMES = {
    DANIYA_FORM_STAGING: "布景",
    DANIYA_FORM_DISILLUSION: "幻灭",
    BLACK_HOLE: "黑洞",
}

XIXI_FORM_NAMES = {XIXI_FORM_CELESTIAL: "西天帝路线", XIXI_FORM_EMPEROR: "西西天帝"}

FIREFLY_FORM_NAMES = {
    FIREFLY_FORM_FIREFLY: "流萤",
    FIREFLY_FORM_SAM: "萨姆",
}

# 塑型、苍赫和布景招式在状态里按“十分之一抽取权重”保存；
# 它们不是 MOVE_WEIGHT_SCALE=10000 的主轮盘单位，展示时必须单独换算。
DYNAMIC_DRAW_STEP_SCALE = 10


def _required(record: dict, keys: tuple[str, ...], label: str) -> None:
    missing = [key for key in keys if key not in record]
    if missing:
        raise ValueError(f"{label}缺少已发布事实字段：{', '.join(missing)}")


def _form_name(form_id: str) -> str:
    try:
        return JUEJUE_FORM_NAMES[form_id]
    except KeyError as exc:
        raise ValueError(f"未知撅撅猪形态：{form_id}") from exc


def _bonus_text(value) -> str:
    if isinstance(value, dict):
        return "、".join(f"{key}{amount:+g}" for key, amount in value.items()) or "无"
    if isinstance(value, (tuple, list)):
        return "、".join(str(item) for item in value) or "无"
    return str(value) if value not in (None, "") else "无"


def _mimic_fact(mimic: dict, *, label: str = "虚拟模仿") -> str:
    _required(
        mimic,
        (
            "available",
            "band",
            "band_wheel",
            "band_roll",
            "source_wheel",
            "source_roll",
            "source_fighter_id",
            "source_move_id",
            "source_name",
            "base",
            "direction",
        ),
        label,
    )
    if not mimic["available"]:
        return f"{label}：当前冻结池没有可复制的数值招式，本次不增加权重"
    band = {"large": "大轮盘", "small": "小轮盘"}.get(str(mimic["band"]))
    if band is None:
        raise ValueError(f"未知虚拟模仿轮盘：{mimic['band']}")
    base = Fraction(mimic["base"])
    if mimic["direction"] == "self":
        direction = "自身增加" if base >= 0 else "自身减少"
    else:
        direction = "对手减少" if base >= 0 else "对手增加"
    source_numbers = []
    if base:
        source_numbers.append(f"{direction}{weight_label(abs(base))}")
    if Fraction(mimic.get("opponent_reduction", 0)):
        source_numbers.append(f"另带对手减权{weight_label(mimic['opponent_reduction'])}")
    result = f"{label}：{band}抽中“{mimic['source_name']}”，" + "、".join(source_numbers)
    effect_summary = mimic.get("effect_summary")
    if isinstance(effect_summary, dict):
        effect_parts = []
        if Fraction(effect_summary.get("opponent_reduction", 0)):
            effect_parts.append(f"对方本回合-{weight_label(effect_summary['opponent_reduction'])}")
        if int(effect_summary.get("opponent_next_debt", 0)):
            effect_parts.append(f"对方下回合-{effect_summary['opponent_next_debt']}招")
        if int(effect_summary.get("opponent_next_bonus", 0)):
            effect_parts.append(f"对方下回合+{effect_summary['opponent_next_bonus']}招")
        if int(effect_summary.get("opponent_next_milk_dragons", 0)):
            effect_parts.append(f"对方下回合前{effect_summary['opponent_next_milk_dragons']}招变为发奶龙")
        if int(effect_summary.get("opponent_exhaust_bonus_units", 0)):
            effect_parts.append(
                "对方力竭盘+"
                + str(_scaled_weight(effect_summary["opponent_exhaust_bonus_units"], INJURY_WEIGHT_SCALE))
            )
        if effect_summary.get("loan"):
            effect_parts.append("贷款状态与自身下回合欠招")
        if effect_summary.get("black_flash"):
            effect_parts.append("黑闪成长")
        if effect_summary.get("infinity"):
            effect_parts.append("无下限防御")
        effect_summary = "、".join(effect_parts)
    elif isinstance(effect_summary, (tuple, list)):
        effect_summary = "、".join(str(item) for item in effect_summary if item)
    if mimic.get("copied_domain_effect"):
        effect_summary = "、".join(item for item in (str(effect_summary or ""), mimic["copied_domain_effect"]) if item)
    if effect_summary:
        result += f"；同时复制效果：{effect_summary}"
    elif mimic.get("functional_tags"):
        result += "；同时复制该招的一般功能与定向效果"
    boundaries = []
    if mimic.get("extra_draws_suppressed"):
        boundaries.append("复制招式的追加抽数已抑制")
    if mimic.get("domain_reentry_suppressed"):
        boundaries.append("复制领域不会再次开启领域战")
    if mimic.get("copied_domain_effect_suppressed"):
        boundaries.append(str(mimic["copied_domain_effect_suppressed"]))
    if boundaries:
        result += "；" + "、".join(boundaries)
    return result


def _relative_zero_first_fact(record: object, label: str) -> str:
    """把 Battle v6 的首次子盘事实投影成人话；旧战报没有该字段时不猜。"""

    if not isinstance(record, dict):
        return f"首次{label}未出现"
    tier = record.get("tier")
    if tier is None:
        return f"首次{label}未出现"
    result = f"首次{label}{tier}档"
    if record.get("success") is True:
        result += "成功"
    elif record.get("success") is False:
        result += "失败"
    if record.get("ordinal") is not None:
        result += f"（第{record['ordinal']}招）"
    return result


def cost_text(costs: dict) -> str:
    return f"猪币×{costs['coins']}" if costs else "无"


def pig_card(member: dict, note: str = "") -> DispatchPigCard:
    return DispatchPigCard(
        member["name"],
        member["short_code"],
        member["rarity"],
        member.get("image_relpath", ""),
        (f"战斗强化 +{member.get('level', 0)}", *member.get("display_tags", ())[:2]),
        note or f"{format_length(member['size_value'])} · {format_weight(member['weight_value'])}",
        bool(member.get("favorite")),
        member["template_id"],
    )


def view(identity: CommandIdentity, title: str, **kwargs) -> BattleView:
    return BattleView(title=title, player_name=safe_display_name(identity.display_name, identity.user_id), **kwargs)


def _scaled_weight(value, scale: int) -> int | float:
    """将精确权重转为轮盘组件可序列化的数值；文字仍使用weight_label保真。"""
    exact = Fraction(value, scale)
    return int(exact) if exact.denominator == 1 else float(exact)


def _signed_weight(value) -> str:
    exact = Fraction(value)
    return ("+" if exact > 0 else "") + weight_label(exact)


def _percent(value, total) -> str:
    denominator = Fraction(total)
    if denominator <= 0:
        return "0.00%"
    return f"{float(Fraction(value) * 100 / denominator):.2f}%"


def _fighter_form_name(fighter_id: str, form_id: str) -> str:
    if fighter_id == "juejue":
        return _form_name(form_id)
    if fighter_id == "daniya":
        try:
            return DANIYA_FORM_NAMES[form_id]
        except KeyError as exc:
            raise ValueError(f"未知达妮娅猪形态：{form_id}") from exc
    if fighter_id == "firefly":
        try:
            return FIREFLY_FORM_NAMES[form_id]
        except KeyError as exc:
            raise ValueError(f"未知流萤抱抱猪形态：{form_id}") from exc
    if fighter_id == "xixi":
        try:
            return XIXI_FORM_NAMES[form_id]
        except KeyError as exc:
            raise ValueError(f"未知西西猪形态：{form_id}") from exc
    return form_id


def effective_total_after(event: dict, adjustments: dict[int, dict], domain_bonus: dict | None = None):
    ordinal = int(event["ordinal"])
    total = Fraction(event["total"]) - sum(
        (Fraction(item["gain"]) for cancelled_ordinal, item in adjustments.items() if cancelled_ordinal <= ordinal),
        Fraction(0),
    )
    if domain_bonus and int(domain_bonus.get("ordinal") or 0) <= ordinal:
        total += Fraction(domain_bonus.get("gain") or 0)
    return total


def _juejue_event_line(
    event: dict,
    adjustment: dict | None,
    *,
    shown_total: int,
    domain_bonus: dict | None,
    version: int = 4,
) -> Line:
    _required(
        event,
        (
            "form_before",
            "form_after",
            "special_base",
            "music_gain",
            "subwheel",
            "relative_zero",
            "mimic",
            "sculpt_bonus_before",
            "sculpt_bonus_after",
            "sand_domain_steps_before",
            "sand_domain_steps_after",
            "sand_domain_switch_units_before",
            "sand_domain_switch_units_after",
            "realization_stacks_before",
            "realization_stacks_after",
            "guaranteed_before",
            "guaranteed_after",
            "realtime_activated",
            "future_simulation_activated",
            "sand_body_activated",
            "rewind_active",
            "opponent_reduction",
            "opponent_next_debt",
            "opponent_next_bonus",
        ),
        "撅撅猪招式",
    )
    form_before = _form_name(str(event["form_before"]))
    form_after = _form_name(str(event["form_after"]))
    gain = Fraction(event["gain"])
    value = (
        f"+{weight_label(gain)} → 累计{weight_label(shown_total)}"
        if gain > 0
        else f"功能结算 → 累计{weight_label(shown_total)}"
    )
    note_parts = [f"来源盘：{form_before}"]
    special_base = Fraction(event["special_base"])
    if special_base:
        base_text = _signed_weight(special_base) if version >= 23 else str(special_base)
        details = [f"基础{base_text}"]
        if event["training"]:
            details.append(f"强化+{event['training']}")
        if event["core"]:
            details.append(f"核心+{weight_label(event['core'])}")
        if event["penalty"]:
            details.append(f"伤势-{event['penalty']}")
        if event["multiplier"] != 1:
            details.append(f"本招×{event['multiplier']}")
        note_parts.append("，".join(details))
    if Fraction(event["music_gain"]):
        note_parts.append(f"虚拟声音乐状态额外+{weight_label(event['music_gain'])}")
    subwheel = event["subwheel"]
    if subwheel is not None:
        _required(
            subwheel,
            (
                "kind",
                "tier",
                "tier_wheel",
                "tier_roll",
                "base_chance",
                "sculpt_bonus",
                "specific_bonus",
                "guaranteed",
                "chance",
                "success_wheel",
                "success_roll",
                "success",
            ),
            "撅撅猪子盘",
        )
        kind = {"acceleration": "加速", "delay": "时延"}.get(str(subwheel["kind"]))
        if kind is None:
            raise ValueError(f"未知撅撅猪子盘：{subwheel['kind']}")
        note_parts.append(
            f"{kind}盘抽中{subwheel['tier']}档；最终成功率{subwheel['chance']}%"
            f"（基础{subwheel['base_chance']}%，塑型+{subwheel['sculpt_bonus']}%，"
            f"专项+{subwheel['specific_bonus']}%）"
        )
        note_parts.append("本次判定成功" if subwheel["success"] else "本次判定失败")
        if subwheel["guaranteed"]:
            note_parts.append("本次消耗必定成功效果")
    mimic = event["mimic"]
    if mimic is not None:
        note_parts.append(_mimic_fact(mimic))
    relative_zero = event["relative_zero"]
    if relative_zero is not None:
        _required(relative_zero, ("checked", "roll", "wheel", "success", "gain"), "相对静止时间·零")
        first_acceleration = relative_zero.get("first_acceleration")
        first_delay = relative_zero.get("first_delay")
        if first_acceleration is not None or first_delay is not None:
            note_parts.append(
                "零只读取本回合第一次子盘："
                + _relative_zero_first_fact(first_acceleration, "加速")
                + "、"
                + _relative_zero_first_fact(first_delay, "时延")
            )
        if relative_zero["checked"]:
            if relative_zero.get("eligible", True):
                note_parts.append(
                    "相对静止时间·零判定成功：自身额外+"
                    + weight_label(relative_zero["gain"])
                    + "，对方本回合招式无效"
                    if relative_zero["success"]
                    else "相对静止时间·零判定失败"
                )
            else:
                note_parts.append(
                    "相对静止时间·零不满足发动条件"
                    + (f"：{relative_zero['reason']}" if relative_zero.get("reason") else "")
                )
    if form_before != form_after:
        note_parts.append(f"即时切换为{form_after}；本招追加抽取从新形态轮盘继续")
    if int(event["sculpt_bonus_after"]) > int(event["sculpt_bonus_before"]):
        note_parts.append(f"下一次加速/时延成功率加成累计至+{event['sculpt_bonus_after']}%")
    if int(event["sand_domain_steps_after"]) > int(event["sand_domain_steps_before"]):
        note_parts.append(
            f"领域·荒时之沙出现权重累计+"
            f"{_scaled_weight(event['sand_domain_steps_after'], DYNAMIC_DRAW_STEP_SCALE)}"
        )
    if int(event["realization_stacks_after"]) > int(event["realization_stacks_before"]):
        note_parts.append(f"化虚为实累计至{event['realization_stacks_after']}层")
    if event["guaranteed_after"] and not event["guaranteed_before"]:
        note_parts.append("下一次加速或时延必定成功")
    if event["realtime_activated"]:
        note_parts.append("实时演算首次生效：本回合两种领域出现权重各+1")
    if event.get("realtime_repeated"):
        note_parts.append("实时演算重复抽中：本次胜利权重基底改为+10并再抽2次")
    if event["future_simulation_activated"]:
        note_parts.append("未来模拟独立挂起1次：回合末随机取消对方一个有效数值招式")
    if event["sand_body_activated"]:
        note_parts.append("沙之形体已展开：回合末将对方第一招有效数值减半")
    if event["rewind_active"]:
        note_parts.append("回溯已挂起：本回合失败时可撤销新抽到的轻伤或重伤")
    if int(event.get("rewind_debt_cleared", 0)):
        source = (
            f"第{event['rewind_failure_ordinal']}招"
            if event.get("rewind_failure_ordinal") is not None
            else "一笔"
        )
        note_parts.append(
            f"回溯已撤销{source}加速失败产生的下回合-{event['rewind_debt_cleared']}招"
        )
    if int(event.get("rewind_pending_count", 0)):
        note_parts.append(f"尚有{event['rewind_pending_count']}次回溯等待本回合后续加速失败")
    if event.get("music_repeated"):
        note_parts.append("音乐状态不叠层；本次重复抽中改为再抽2次")
    elif event.get("music_activated") and int(event.get("extra_draws", 0)):
        note_parts.append("音乐状态首次开启；本次再抽1次")
    if int(event.get("juejue_success_next_action_bonus_added", 0)):
        note_parts.append("子盘判定成功：自己下回合出招数+1")
    if Fraction(event["opponent_reduction"]):
        note_parts.append(f"请求削减对方本回合权重{weight_label(event['opponent_reduction'])}")
    if int(event["opponent_next_debt"]):
        note_parts.append(f"请求令对方下回合出招数-{event['opponent_next_debt']}")
    if int(event["opponent_next_bonus"]):
        note_parts.append(f"本次失败令对方下回合出招数+{event['opponent_next_bonus']}")
    if (
        event.get("extra_draws")
        and not event.get("music_repeated")
        and not event.get("realtime_repeated")
        and not (event.get("music_activated") and int(event.get("extra_draws", 0)))
    ):
        note_parts.append(f"本回合再抽{event['extra_draws']}次")
    if adjustment:
        deducted = Fraction(adjustment["gain"])
        original = Fraction(event["gain"])
        value = (
            f"原+{weight_label(original)} · 结算归零 → 累计{weight_label(shown_total)}"
            if deducted >= original
            else f"原+{weight_label(original)} · 扣除{weight_label(deducted)}"
            f" → 累计{weight_label(shown_total)}"
        )
        note_parts.append("、".join(adjustment["reasons"]))
    if domain_bonus:
        ordinals = tuple(int(item) for item in domain_bonus.get("ordinals", ()))
        target = (
            "第" + "、".join(str(item) for item in ordinals) + "招合计"
            if len(ordinals) > 1
            else "本招"
        )
        note_parts.append(
            f"领域判定胜出，{target}额外+{weight_label(domain_bonus['gain'])}（已提交结算事实）"
        )
    if event["tool_used"]:
        note_parts.append(f"{TOOLS_BY_ID[event['tool_used']].name}已消耗")
    return Line(f"{event['ordinal']}. {event['name']}", value, "；".join(note_parts))


def _base_move_line(
    event: dict,
    adjustment: dict | None = None,
    *,
    effective_total=None,
    domain_bonus: dict | None = None,
    version: int = 4,
) -> Line:
    shown_total = Fraction(event["total"]) if effective_total is None else Fraction(effective_total)
    if "miumiu-noop" in event.get("tags", ()):
        return Line(f"{event['ordinal']}. \u2800", "本招未产生数值或效果", "")
    if event.get("effects_disabled"):
        return Line(
            f"{event['ordinal']}. {event['name']}",
            f"招式效果失效 → 累计{weight_label(shown_total)}",
            "丸山大姐达妮娅-世界·发龙图：本招数值、功能、再抽、贷款与领域资格均不生效。",
        )
    effective_fighter_id = str(
        event.get("functional_fighter_id")
        if event.get("daniya_world_forced")
        else event.get("fighter_id")
        or ""
    )
    if effective_fighter_id == "juejue":
        return _juejue_event_line(
            event,
            adjustment,
            shown_total=shown_total,
            domain_bonus=domain_bonus,
            version=version,
        )
    numeric_base = bool(
        event.get("numeric_base", event.get("base", 0))
        or event.get("has_numeric_contribution")
    )
    special_base = Fraction(event.get("special_base", event.get("base", 0)))
    gain = Fraction(event.get("gain", 0))
    opponent_reduction = Fraction(event.get("opponent_reduction", 0))
    if numeric_base:
        note = (
            f"({_signed_weight(special_base)} + 强化{event['training']} + 核心{weight_label(event['core'])} "
            f"- 伤势{event['penalty']}) ×{event['multiplier']}"
        )
        if event.get("direct_points") and event["multiplier"] == 1:
            note = f"基础{_signed_weight(special_base)}"
            if event["training"]:
                note += f"，强化+{event['training']}"
            if event["core"]:
                note += f"，核心+{weight_label(event['core'])}"
            if event["penalty"]:
                note += f"，伤势-{event['penalty']}"
        if event.get("black_flash_bonus", 0):
            note += f"，黑闪领悟+{event['black_flash_bonus']}（不翻倍）"
        if event["trait_gain"] or event["tool_gain"]:
            note += f"，个体+{event['trait_gain']} / 器具+{event['tool_gain']}（不翻倍）"
        value = f"{_signed_weight(gain)} → 累计{weight_label(shown_total)}"
    elif opponent_reduction:
        value = f"对方-{weight_label(opponent_reduction)} → 累计{weight_label(shown_total)}"
        note = "定向减权招式；功能与伤势效果独立结算"
    else:
        if event.get("black_flash_bonus", 0):
            value = (
                f"黑闪领悟+{weight_label(event['black_flash_bonus'])}"
                f" → 累计{weight_label(shown_total)}"
            )
        elif event.get("extra_draws"):
            value = f"再抽{event['extra_draws']}次"
        else:
            value = f"功能生效 → 累计{weight_label(shown_total)}"
        note = "功能招式不加战斗强化；待用×2保留" if event["double_pending"] else "功能招式不加战斗强化"
    fighter_id = effective_fighter_id
    effect_tags = set(event.get("functional_tags", event.get("tags", ())))
    if fighter_id == "daniya":
        form = _fighter_form_name("daniya", str(event.get("form_before", DANIYA_FORM_STAGING)))
        note += f"；来源形态：{form}"
        if opponent_reduction:
            note += f"；同时令对方本回合-{weight_label(opponent_reduction)}"
        if event.get("daniya_world_forced"):
            note += "；世界·114514强制使用达妮娅招式盘"
        if "daniya-staging" in effect_tags:
            note += (
                f"；蚀域抽取加权 "
                f"{_scaled_weight(event.get('daniya_domain_steps_before', 0), DYNAMIC_DRAW_STEP_SCALE)}"
                f" → {_scaled_weight(event.get('daniya_domain_steps_after', 0), DYNAMIC_DRAW_STEP_SCALE)}"
            )
        if "daniya-disillusion" in effect_tags:
            exhaust_bonus = _scaled_weight(event.get("opponent_exhaust_bonus_units", 0), INJURY_WEIGHT_SCALE)
            note += f"；对方力竭盘永久+{exhaust_bonus}"
        if "daniya-timed-collapse" in effect_tags:
            note += "；本回合为对方追加1层计时溃灭被动"
        if "daniya-domain" in effect_tags:
            note += "；领域战胜利或单方命中后切换幻灭形态，自己下回合出招数+1"
            if event.get("daniya_domain_carried_units"):
                note += (
                    "；带入领域战加权+"
                    f"{_scaled_weight(event['daniya_domain_carried_units'], DYNAMIC_DRAW_STEP_SCALE)}"
                )
        if "daniya-flawless" in effect_tags:
            note += "；本回合自身领域战胜利权重+0.2"
        if "daniya-loan" in effect_tags:
            note += "；对方本回合领域战胜利权重-0.2"
        if "daniya-world-disable-next" in effect_tags:
            note += "；对方下回合所有招式与领域效果失效"
        if "daniya-world-force-next" in effect_tags:
            note += f"；对方下回合强制使用{form}达妮娅招式盘"
        if "daniya-world-work" in effect_tags:
            if "daniya_domain_draw_only_steps_after" in event:
                note += (
                    "；再抽1次，蚀域出现权重+1"
                    if str(event.get("form_before")) == DANIYA_FORM_STAGING
                    else "；再抽1次，对方力竭盘永久+0.5"
                )
            else:
                note += (
                    "；蚀域出现/领域战权重各+2"
                    if str(event.get("form_before")) == DANIYA_FORM_STAGING
                    else "；对方力竭盘永久+2"
                )
        if "daniya-world-dragon-image" in effect_tags:
            note += "；回合末随机令对方一招的全部胜利权重归零，功能保留"
        if "daniya-world-injury-guard" in effect_tags:
            note += "；若本回合落败，伤势结果降低一级"
        if "daniya-world-damage-immunity" in effect_tags:
            note += "；对方本回合直接减权与重装伤害无效"
    elif fighter_id == "asamu":
        if event.get("forced"):
            note += f"；奶龙覆盖：原本将抽中“{event.get('original_move_name') or '未知招式'}”"
        dynamic = (
            ("喝奶茶", "asamu_tea_bonus_before", "asamu_tea_bonus_after"),
            ("全盛姿态", "asamu_prime_bonus_before", "asamu_prime_bonus_after"),
        )
        for label, before_key, after_key in dynamic:
            before, after = event.get(before_key), event.get(after_key)
            if before is not None and after is not None and before != after:
                before_weight = _scaled_weight(before, MOVE_WEIGHT_SCALE)
                after_weight = _scaled_weight(after, MOVE_WEIGHT_SCALE)
                note += f"；{label}附加抽取权重 {before_weight} → {after_weight}"
        if "asamu-pressure-king" in event.get("tags", ()):
            note += "；本层独立判定对方每个数值招式33%失效；只归零胜率数值，功能保留"
        if "asamu-misfortune-transfer" in event.get("tags", ()):
            note += "；双方本回合力竭倒下权重各×5"
        if event.get("opponent_next_milk_dragons"):
            note += f"；对方下回合前{event['opponent_next_milk_dragons']}招将被依次覆盖为发奶龙"
        if "asamu-tit-for-tat" in event.get("tags", ()):
            note += ("；回合末按领先或落后结算反击" if event.get("direct_points")
                     else "；回合末若落后则交换双方权重并再+4，否则自身+40")
        if "asamu-domain" in event.get("tags", ()):
            note += "；领域战胜利或单方命中后复制对方2个随机招式"
        if event.get("asamu_future_gain"):
            note += f"；睡觉成长额外+{weight_label(event['asamu_future_gain'])}"
    elif fighter_id == "yilu":
        if event.get("yilu_babel_redeploy"):
            note += "；巴别塔再部署，本干员完整效果生效2次"
        if event.get("yilu_specialist_redeploy"):
            note += "；特种再部署：本次限定抽取非医疗、非特种的其他干员"
        if event.get("yilu_marker_events"):
            note += (
                f"；当前指示物{event.get('yilu_markers', 0)}，"
                f"累计{event.get('yilu_markers_total', 0)}"
            )
        if event.get("yilu_consumed_markers"):
            note += f"；消耗指示物{event['yilu_consumed_markers']}"
        if event.get("yilu_threshold_draws"):
            note += f"；跨越9倍数里程碑，再抽{event['yilu_threshold_draws']}次"
        if event.get("yilu_true_damage_added"):
            note += ("；近卫真伤 +100，每轮限一次" if event.get("direct_points")
                     else f"；真伤翻倍层数+{event['yilu_true_damage_added']}")
        if event.get("yilu_sniper_shots"):
            shots = event["yilu_sniper_shots"]
            note += (
                f"；狙击连射{len(shots)}次，逐枪基础加权合计+"
                f"{sum(int(item.get('base_bonus', 0)) for item in shots)}"
            )
        if event.get("yilu_medic_recoveries"):
            recoveries = event["yilu_medic_recoveries"]
            recovered = sum(int(item.get("recovered", False)) for item in recoveries)
            note += f"；冥土追魂令重伤/力竭盘减半×{len(recoveries)}"
            if recovered:
                note += f"，并完成重伤→轻伤恢复×{recovered}"
        if event.get("yilu_specialist_draws_added"):
            note += f"；限定再部署其他干员{event['yilu_specialist_draws_added']}次"
        if "yilu-defender" in event.get("tags", ()):
            hits = sum(int(item.get("hit", False)) for item in event.get("yilu_defender_checks", ()))
            note += f"；重装70%预判命中{hits}/{len(event.get('yilu_defender_checks', ())) or 1}"
        if "yilu-babel" in event.get("tags", ()):
            note += "；下一抽限定干员且效果生效2次；下回合-1招"
        if event.get("yilu_future_gain"):
            note += f"；先锋/明日成长额外+{weight_label(event['yilu_future_gain'])}"
    elif fighter_id == "firefly":
        form_before = _fighter_form_name(
            "firefly",
            str(event.get("form_before") or FIREFLY_FORM_FIREFLY),
        )
        form_after = _fighter_form_name(
            "firefly",
            str(event.get("form_after") or FIREFLY_FORM_FIREFLY),
        )
        note += f"；形态：{form_before} → {form_after}"
        note += (
            f"；燃芯 {event.get('firefly_fuel_before', 0)} → "
            f"{event.get('firefly_fuel_after', 0)}"
        )
        if event.get("firefly_echo"):
            note += "；本招按残梦回声结算"
            if Fraction(event.get("firefly_echo_scale", 1)) != 1:
                note += "（本次效果50%）"
        if event.get("firefly_collapse_passive_gain"):
            note += (
                f"；溃败联动额外+{weight_label(event['firefly_collapse_passive_gain'])}"
            )
        if event.get("firefly_collapse_to_add"):
            note += (
                f"；请求对手溃败+{weight_label(event['firefly_collapse_to_add'])}"
                f"（待结算至{weight_label(event.get('firefly_target_collapse_after_pending', 0))}/3）"
            )
        if event.get("firefly_starfield"):
            note += "；对手本回合正向增益减半，本回合力竭权重-0.25"
        if event.get("firefly_opponent_exhaust_delta_units"):
            delta = _scaled_weight(event["firefly_opponent_exhaust_delta_units"], INJURY_WEIGHT_SCALE)
            note += f"；对手本回合力竭权重+{delta}"
        if event.get("firefly_domain_followup"):
            note += "；结算后延长已有萨姆形态，下回合自己+1招、请求对手下回合溃败+1"
        if event.get("firefly_next_sam_bonus_used"):
            note += f"；赤染之茧储备+{event['firefly_next_sam_bonus_used']}已消耗"
        if event.get("firefly_entry_bonus"):
            note += f"；变身首击+{weight_label(event['firefly_entry_bonus'])}"
        if event.get("firefly_first_sam_reduction"):
            note += f"；萨姆本回合第一招令对手额外-{event['firefly_first_sam_reduction']}"
        if event.get("firefly_collapse_debt_triggered"):
            note += "；命中前已有2层溃败，对手下回合-1招"
        if event.get("firefly_conditional_reduction_applied"):
            note += f"；对手本回合已有增益，额外-{event['firefly_conditional_reduction_applied']}"
        if event.get("firefly_choice"):
            choice = event["firefly_choice"]
            options = " / ".join(str(item.get("name")) for item in choice.get("options", ()))
            note += f"；候选：{options}；自动选定“{choice.get('selected_name', '未知')}”"
        if event.get("firefly_forced_choice"):
            note += f"；承接第{event.get('firefly_choice_source_ordinal')}招的确定选择"
        if event.get("firefly_domain_choice") == "extend-sam":
            note += "；领域结算选择延长萨姆形态1回合"
        elif event.get("firefly_domain_choice") == "return-firefly":
            note += "；领域结算选择流萤形态，并使下回合+1招"
    if event["loan"]:
        note += f"；下回合扣招累计{weight_label(event['next_debt'])}，仅保留一份×2"
    if event.get("extra_draws"):
        note += f"；再抽{event['extra_draws']}次"
    if "black-flash" in event.get("tags", ()):
        note += f"；黑闪领悟现为+{event.get('black_flash_stacks', 0)}"
    if "blue-red" in event.get("tags", ()):
        note += (
            f"；两种茈的抽取权重累计+"
            f"{_scaled_weight(event.get('purple_weight_steps', 0), DYNAMIC_DRAW_STEP_SCALE)}"
        )
    if "purple" in event.get("tags", ()):
        used = int(event.get("purple_weight_steps_used", event.get("purple_weight_steps_before", 0)))
        note += (
            f"；本次茈盘加权+{_scaled_weight(used, DYNAMIC_DRAW_STEP_SCALE)}"
            "已消耗，使用后归零重新累计"
        )
    if "infinity" in event.get("tags", ()):
        note += "；本回合无下限防御已展开（多次不叠加）"
    if adjustment:
        deducted = Fraction(adjustment["gain"])
        original = Fraction(event["gain"])
        value = (
            f"原{_signed_weight(original)} · 结算归零 → 累计{weight_label(shown_total)}"
            if deducted == original
            else f"原{_signed_weight(original)} · 调整{_signed_weight(-deducted)}"
            f" → 累计{weight_label(shown_total)}"
        )
        note += "；" + "、".join(adjustment["reasons"])
        note += "；本招全部胜率数值归零，功能保留" if deducted == original else "；部分数值调整，功能保留"
    if domain_bonus:
        reason = str(domain_bonus.get("reason") or "领域战获胜")
        note += f"；{reason}，本招额外+{weight_label(domain_bonus['gain'])}（本回合仅一次）"
    mirror = event.get("mirror", {})
    if mirror.get("kind") == "miumiu":
        note += f"；润化{mirror['humidity_before']}→{mirror['humidity_after']}"
        if "mimic_reference" in mirror:
            note += f"；共同预演参考数值{weight_label(mirror['mimic_reference'])}（只取数值）"
        if mirror.get("next_rebuild_bonus"):
            note += f"；下回合每次数值招式+{mirror['next_rebuild_bonus']}"
        if mirror.get("disturb_reduction"):
            note += f"；对手下轮首个有效正收益 −{mirror['disturb_reduction']}，只取最强一次"
        elif mirror.get("disturb_next"):
            factor = mirror.get("disturb_factor")
            note += (
                f"；对方下回合正向数值变化-{weight_label((1 - Fraction(factor)) * 100)}%，重复乘算"
                if factor is not None else "；对方下回合正向数值变化-20%"
            )
        if mirror.get("softening_bonus_effective"):
            note += f"；润化后置追加+{weight_label(mirror['softening_bonus_effective'])}"
        if mirror.get("softening_armed_raw"):
            note += f"；下一次数值招待追加基础+{mirror['softening_armed_raw']}"
        if mirror.get("split_context"):
            note += f"；分裂追加招，拟态参考{weight_label(mirror.get('split_reference_gain', 0))}"
        if mirror.get("humidity_multiplier") == 2:
            note += "；本招获得的润化翻倍"
        if "blank_reserved" in mirror:
            note += f"；领域预扣{mirror['blank_reserved']}层润化，成功才爆发，失败也消费这份资源"
        if mirror.get("blank_consumed"):
            note += f"；已消耗{mirror['blank_consumed']}层润化，领域命中后结算"
    if mirror.get("kind") == "luoli":
        bills = mirror.get("bills_applied", mirror.get("bills_generated", 0))
        note += f"；黄瓜+{mirror['cucumbers_generated']}，给对方账单+{bills}"
        if mirror.get("allergy"):
            note += "；心音与猫毛过敏本回合已触发"
        if mirror.get("injury_before") != mirror.get("injury_after"):
            labels = {"heavy": "重伤", "light": "轻伤", "none": "无伤"}
            note += f"；伤势{labels[mirror['injury_before']]}→{labels[mirror['injury_after']]}"
    if mirror.get("rebuild_bonus"):
        note += f"；上回合重构额外+{mirror['rebuild_bonus']}"
    if event.get("daniya_native"):
        if version < 29 or event["daniya_particle_before"] != event["daniya_particle_after"]:
            note += (
                f"；虚质粒子{weight_label(event['daniya_particle_before'])}"
                f"→{weight_label(event['daniya_particle_after'])}"
            )
        if event.get("daniya_black_hole_factor") is not None:
            note += f"；黑洞自身加权与敌减权×{weight_label(event['daniya_black_hole_factor'])}"
        if event.get("daniya_transition"):
            transition = event["daniya_transition"]
            note += f"；{DANIYA_FORM_NAMES[transition['before']]}→黑洞，伤势清除"
        if event.get("daniya_resonance_qualification"):
            note += "；获得1次共鸣招式资格，需配对蚀域命中后抽回响"
    if event.get("v23_joy_protected"):
        note += "；喜的额外招：当轮免常规数值削弱，共鸣回响仍生效"
    if event.get("daniya_anger_numeric_invalidated"):
        note += "；回响·怒判定：本招数值无效，已发生再抽和成长保留"
    xixi = event.get("xixi", {})
    if xixi.get("native"):
        note += f"；法术涌动标记{xixi['mark_before']}→{xixi['mark_after']}"
        if xixi.get("mark_bonus"):
            note += f"；消耗标记额外+{weight_label(xixi['mark_bonus'])}"
        if xixi.get("automatic"):
            note += "；符文禁锢自动施放，不占手抽次数"
        if xixi.get("overload_weight_cleared"):
            note += "；超负荷额外出现权重已清空"
        if xixi.get("cooldown_until") is not None:
            note += f"；第{xixi['cooldown_until'] + 1}回合可再次抽到"
        if event.get("xixi_all_moves_bonus"):
            note += f"；奥数专精与连续涌动：本轮每招额外+{weight_label(event['xixi_all_moves_bonus'])}"
        if xixi.get("stop"):
            note += f"；沙漏已停止后续{event.get('xixi_stopped_pending', 0)}次手抽，本轮免抽伤势"
        if xixi.get("delayed_hextech_round") is not None:
            note += f"；回归基本功：第{xixi['delayed_hextech_round']}回合抽海克斯，本招不进入领域战"
    if event.get("xixi_gain_factor") is not None and Fraction(event["xixi_gain_factor"]) != 1:
        note += f"；现实器/沙漏整轮自身加权×{weight_label(event['xixi_gain_factor'])}"
    if event.get("xixi_reduction_factor") is not None and Fraction(event["xixi_reduction_factor"]) != 1:
        note += f"；整轮敌减权×{weight_label(event['xixi_reduction_factor'])}"
    if event["tool_used"]:
        note += f"；{TOOLS_BY_ID[event['tool_used']].name}已消耗"
    return Line(f"{event['ordinal']}. {event['name']}", value, note)


def move_line(
    event: dict,
    adjustment: dict | None = None,
    *,
    effective_total=None,
    domain_bonus: dict | None = None,
    version: int = 4,
) -> Line:
    if effective_total is None and event.get("combo_bonus"):
        effective_total = Fraction(event["total"]) + event["combo_bonus"]
    result = _base_move_line(
        event, adjustment, effective_total=effective_total, domain_bonus=domain_bonus, version=version,
    )
    start_bonus = event.get("juejue_start_passive_bonus")
    if start_bonus:
        result = replace(result, note=result.note + f"；回合起始虚拟声被动固定+{start_bonus['gain']}")
    balance = event.get("balance")
    if not balance or event.get("effects_disabled"):
        return result
    if balance.get("direct_points"):
        notes = [event.get("combo_note"), event.get("daniya_v26_note")]
        finisher = event.get("daniya_finisher") or {}
        if "wolf" in finisher:
            notes.append(
                f"按对方最强一招请求减权 {weight_label(finisher['wolf'])}"
                if finisher["wolf"] else "对方没有可削减的单招增益"
            )
        if stars := event.get("daniya_stars_added"):
            notes.append(f"星蚀 +{stars} 层")
        return replace(result, note="；".join(filter(None, (result.note, *notes))))
    if balance.get("level0_gain_bonus"):
        result = replace(result, note=result.note + f"；0级补强+{balance['level0_gain_bonus']}")
    if balance.get("elite_exempt"):
        return replace(result, note=result.note + "；彩蛋形态数值保持原强度")
    factor = weight_label(Fraction(balance["gain_bps"], 10000))
    return replace(
        result,
        note="基础过程：" + result.note
        + f"；旧局基础点数×{factor}，强化、核心及器具另计；取整后的实际贡献见上方",
    )


def _balance_summary(profile: dict, *, elite: bool = False) -> str:
    if profile.get("direct_points"):
        return ""
    if elite:
        return "彩蛋形态保持原强度与固定伤势盘"
    text = f"旧局基础点数×{weight_label(Fraction(profile['gain_bps'], 10000))}"
    if profile["fighter_id"] == "daniya":
        coefficient = Fraction(521, 1000) * Fraction(profile["gain_bps"], 10000)
        coefficient *= Fraction(profile["particle_bps"], 10000)
        text += f" · 每点新粒子永久减权{weight_label(coefficient)}"
    if profile["fighter_id"] == "luoli":
        if profile.get("level0_gain_bonus"):
            text += f" · 0级正向数值招式额外+{profile['level0_gain_bonus']}"
        text += " · 黄瓜收益随数量增加，新增每根的提升递减"
        penalty = weight_label(Fraction(profile.get("bill_penalty_bps", 500), 100))
        text += f" · 账单每张-{penalty}%，每{profile.get('debt_bills', 5)}张产生1层欠债"
    return text


def _daniya_rule_panels() -> list[Panel]:
    from ..domain import daniya_v29 as rules

    heavy = _scaled_weight(rules.STAGING_HEAVY_UNITS, INJURY_WEIGHT_SCALE)
    exhaust = _scaled_weight(rules.STAGING_EXHAUST_UNITS, INJURY_WEIGHT_SCALE)
    star_heavy = _scaled_weight(rules.STAR_HEAVY_UNITS, INJURY_WEIGHT_SCALE)
    star_exhaust = _scaled_weight(rules.STAR_EXHAUST_UNITS, INJURY_WEIGHT_SCALE)
    return [
        Panel("布景与幻灭", (
            Line("布景蓄力", f"确定出招数时 +{rules.PASSIVE} 粒，每个原生招 +1 粒，世界·上班再 +1 粒。",
                 f"每轮合计最多 {rules.ROUND_CAP} 粒，上限 {rules.PARTICLE_CAP} 粒。"
                 f"轮末满 {rules.THRESHOLD} 粒或布景蚀域命中，下轮进入幻灭。"),
            Line("布景出招", "有欠招时抵扣 1 招。没有欠招且抽中 1 招时，额外 +1 招。", "布景每轮至少 1 招。"),
            Line("幻灭两轮", "首轮额外 +1 招，至少出 1 招。次轮首个可用原生招位发动黑洞，轮末回到布景。",
                 "幻灭期间只消耗粒子，不再积攒。"),
            Line("星蚀", f"幻灭每个生效的原生招 +1 层，每轮首次生效的「计时的溃灭」再 +1 层。"
                 f"两轮合计最多 {rules.HIT_CAP} 层。",
                 f"获胜时每层使对手普通伤势盘重伤权重 +{star_heavy}、力竭权重 +{star_exhaust}。回到布景时清空。"),
            Line("回响", "坍塌或崩坏与蚀域命中配对。布景触发喜、乐，幻灭触发怒、哀。熵变增强一次终结。"),
        )),
        Panel("粒子防护", (
            Line("布景", f"自己的普通伤势盘重伤权重 −{heavy}、力竭权重 −{exhaust}。"
                 "有 2 粒可将轻伤或重伤降一级，不扣粒。",
                 "天衣无缝或回响·乐只需 1 粒。未竟的谎言或回响·喜可直接挡下轻伤或重伤。"),
            Line("幻灭", f"消耗 {rules.ATTACK_GUARD_COST} 粒，挡下轻伤或重伤。"),
            Line("力竭救命", "整场限一次。有 4 粒可将力竭降为重伤，布景不扣粒，幻灭扣 4 粒。",
                 "救命和普通防护共用冷却。"),
        ), "抵伤或救命成功后冷却一整轮。切换形态不会重置冷却。"),
    ]


def _direct_wheels(identity, fighter_id, level):
    """展示本级实际点数。轮盘、强化预览和出招共用同一份逐招目录。"""
    definition = FIGHTERS_BY_ID[fighter_id]
    advices = {
        "gojo": (
            "苍赫合流", "苍或苍拳与赫各命中一次，顺序不限。单色保留到下轮末，合流存一份。",
            "下一发茈 +32，被挡也消耗。命中且本轮获胜，普通伤势盘轻伤 −0.8、重伤 +0.5、力竭 +0.3，每轮一次。"
        ),
        "sukuna": ("斩击与灶", "先用解或捌命中，本轮首个灶·开再 +8。", "贷款仍会透支下一轮一招。"),
        "asamu": ("睡醒与全盛", "睡觉后每招 +5，持续到下轮末。",
                  "重复睡觉只刷新期限，首次全盛额外 +10，每轮最多一次。"),
        "yilu": ("罗德岛干员", "术师储备不足时补指示物，额外收益每次部署只算一份。", "特种再部署不能再选医疗、特种。"),
        "luoli": ("美食连携", "黄瓜和账单最多保留两轮，新的一批不会延长旧的一批。", "临时加减只影响本轮胜负。"),
        "miumiu": ("流形与润化招式盘", "拟态只取有效点数。非熵扰动影响下轮首个有效正向贡献。", "扰动只取最强的一次。"),
    }
    title = definition.name + (" · 罗德岛干员战斗盘" if fighter_id == "yilu" else " · 战斗轮盘")
    wheels = []
    if fighter_id == "daniya":
        panels = _daniya_rule_panels()
    else:
        name, summary, hint = advices[fighter_id]
        panels = [Panel(name, (Line("触发条件", summary, hint),))]
    if fighter_id == "luoli":
        panels.append(Panel("黄瓜与账单", (
            Line("黄瓜", "最多 5 根，每根当轮 +3。"),
            Line("账单", "最多 7 张，每张 −2，散单最多 −10。满 7 张结清一次 −12。"),
            Line("心音与过敏", "本轮自己 +6，对方 −6，各一次。"),
        )))
    forms = definition.forms if fighter_id == "daniya" else (None,)
    for form in forms:
        moves = (fighter_form_moves(fighter_id, form.form_id, level=level) if form
                 else fighter_moves(fighter_id, level=level))
        label = "招式" if not form else "黑洞终结技" if form.form_id == BLACK_HOLE else form.name
        wheels.append(wheel_card("move", definition.name + " · " + label,
                                 tuple((m.name, _move_weight(m)) for m in moves)))
        lines = []
        for move in moves:
            parts = []
            if move.gain:
                parts.append(("对方 −" if move.direction == "opponent" else "自己 +") + str(move.gain + level))
            if move.opponent_reduction:
                parts.append(f"对方 −{move.opponent_reduction}")
            if move.draws and not move.description:
                parts.append(f"再抽 {move.draws} 次")
            if move.loan:
                parts.append("下个数值招翻倍，下轮少一招")
            note = move.description.removeprefix(f"自身胜率+{move.gain}。")
            note = note.removeprefix(f"对方胜率-{move.opponent_reduction}。")
            if move.move_id == "yilu-medic":
                note = "清空指示物，重伤/力竭盘×0.5；重伤恢复轻伤，再+2指示物"
            if move.move_id == "yilu-specialist":
                note = "清空指示物，再抽2次非医疗、非特种干员，并+1指示物"
            lines.append(Line(move.name, "，".join(parts) or "功能招式",
                              f"权重{_move_weight(move):g}" + ("；" + note if note else "")))
        panels.append(Panel(label, tuple(lines)))
    return view(identity, title, banner=f"强化 +{level} · 已计入等级。抽取权重决定出招机会。",
                wheels=(*wheels, *_common_battle_wheels()), panels=tuple(panels),
                hints=("双方按累计胜率权重抽取胜负。实际贡献受抵挡、器具、伤势与核心影响。",))


def wheels(identity: CommandIdentity, fighter_id: str, level: int = 0) -> BattleView:
    if fighter_id == "march-seven":
        return _march_wheels(identity, level)
    if fighter_id == "xixi":
        return _xixi_wheels(identity, level)
    if fighter_id == "firefly":
        return _firefly_wheels(identity, level)
    if fighter_id != "juejue":
        return _direct_wheels(identity, fighter_id, level)
    return _juejue_wheels(identity, level)


def wheel_card(kind: str, title: str, options: tuple, selected=None, note: str = "") -> BattleWheelCard:
    """只投影给定的权重与已抽结果，不执行任何抽签。"""
    return BattleWheelCard(
        kind,
        title,
        tuple(BattleWheelSegment(str(label), weight) for label, weight in options),
        next((i for i, (label, _weight) in enumerate(options) if label == selected), None),
        note,
    )


def _event_move_wheel(event: dict, definition_version: int) -> BattleWheelCard:
    """Project the wheel which actually produced an event.

    Forced milk-dragon events keep the opponent's original wheel/roll, while
    Assam-domain copies keep the source fighter's wheel.  Neither case can be
    reconstructed from ``fighter_id`` plus the final move name alone.
    """

    generated_copy = event.get("generated_by") == "asamu-domain-copy"
    generated_mimic = event.get("generated_by") == "chaos-domain-auto-mimic"
    if event.get("generated_by") == "xixi-prison-auto-overload":
        return wheel_card(
            "move", f"第{event['ordinal']}招 · 自动超负荷", ((event["name"], 1),), None,
            "符文禁锢消费标记后自动施放；本次没有抽取招式盘，也不消耗手抽次数。",
        )
    source_fighter_id = str(
        event.get("functional_fighter_id")
        if event.get("daniya_world_forced")
        else event.get("fighter_id")
        if generated_mimic
        else event.get("source_fighter_id") or event.get("fighter_id") or ""
    )
    if source_fighter_id not in FIGHTERS_BY_ID:
        raise ValueError(f"未知招式盘来源：{source_fighter_id}")

    definition = FIGHTERS_BY_ID[source_fighter_id]
    moves_by_id = {move.move_id: move for move in fighter_moves(source_fighter_id, definition_version)}
    wheel_move_ids = tuple(str(move_id) for move_id in event.get("draw_wheel_move_ids") or ())
    from ..domain.battle_catalog import Move
    for move_id in wheel_move_ids:
        if move_id.startswith("miumiu-noop-"):
            moves_by_id[move_id] = Move(move_id, "\u2800")
    exact_moves = tuple(moves_by_id.get(move_id) for move_id in wheel_move_ids)
    if wheel_move_ids and all(move is not None for move in exact_moves):
        moves = exact_moves
    elif source_fighter_id in {"juejue", "daniya", "firefly", "xixi"} and not generated_copy and not generated_mimic:
        moves = fighter_form_moves(
            source_fighter_id,
            str(event.get("form_before") or ""),
            definition_version,
        )
    else:
        moves = fighter_moves(source_fighter_id, definition_version)

    units = event.get("draw_wheel_units")
    scale = int(event.get("draw_weight_scale") or MOVE_WEIGHT_SCALE)
    options = (
        tuple((move.name, _scaled_weight(units[index], scale)) for index, move in enumerate(moves))
        if units and len(units) == len(moves)
        else tuple((move.name, _move_weight(move)) for move in moves)
    )
    # 冷却装备在冻结盘中的权重为0；不绘制不可抽取的扇区，保留其他实际比例。
    zero_weight_labels = tuple(label for label, weight in options if weight == 0)
    options = tuple((label, weight) for label, weight in options if weight > 0)

    selected_move_id = str(
        event.get("original_move_id")
        if event.get("forced")
        else event.get("source_move_id")
        if generated_copy
        else event.get("move_id")
        or ""
    )
    selected = moves_by_id[selected_move_id].name if selected_move_id in moves_by_id else str(event["name"])

    form_id = ""
    if definition.forms:
        for form in definition.forms:
            if tuple(move.move_id for move in form.moves) == wheel_move_ids:
                form_id = form.form_id
                break
        if not form_id and not generated_copy:
            form_id = str(event.get("form_before") or "")
    form_suffix = f" · {_fighter_form_name(source_fighter_id, form_id)}" if form_id else ""

    if event.get("forced"):
        title_suffix = f"{form_suffix} · 奶龙覆盖"
        note = f"高亮原始抽取落点“{selected}”；随后被覆盖为“{event['name']}”。"
    elif generated_copy:
        title_suffix = f" · 复制自{definition.name}{form_suffix}"
        note = f"高亮阿萨姆领域复制时的真实来源落点；实际施放“{event['name']}”。"
    elif generated_mimic:
        mimic = event.get("mimic") or {}
        copied_fighter_id = str(mimic.get("source_fighter_id") or event.get("source_fighter_id") or "")
        copied_fighter = FIGHTERS_BY_ID.get(copied_fighter_id)
        copied_from = copied_fighter.name if copied_fighter else str(mimic.get("source_name") or "其他战斗猪")
        title_suffix = " · 乱序数虚时空自动发动"
        note = f"高亮领域命中后自动生成的虚拟模仿；本次复制来源：{copied_from}。"
    else:
        title_suffix = form_suffix
        note = "本卡展示最后一招的真实落点；逐招数值均为已提交事实。"
    if zero_weight_labels:
        note += "本次不可抽取：" + "、".join(zero_weight_labels) + "。"
    return wheel_card(
        "move",
        f"第{event['ordinal']}招落点{title_suffix}",
        options,
        selected,
        note,
    )


def _march_state_projection(side: dict, *, round_number: int) -> tuple[str, str, str]:
    march = side["march"]
    _required(
        march,
        (
            "shield",
            "shield_until",
            "charge",
            "memory",
            "teacher_until",
            "spirit_until",
            "dark_until",
            "sword_buff",
            "aid_buff",
            "next_shield",
            "next_shield_due",
        ),
        "三月七状态",
    )
    native = side["snapshot"]["fighter_id"] == "march-seven"
    form = "存护 · 巡猎 · 记忆共盘" if native else "借用三月七普通功能"
    track = (
        f"六相冰盾{weight_label(march['shield'])}/24 · 充能{weight_label(march['charge'])}/10 · "
        f"忆质{weight_label(march['memory'])}/24"
    )

    def duration(until):
        return f"至第{until}回合" if until >= round_number and until > 0 else "未建立或已到期"

    facts = [
        f"盾有效{duration(march['shield_until'])}",
        f"师承{duration(march['teacher_until'])}",
        f"长夜{duration(march['spirit_until'])}",
        f"至暗{duration(march['dark_until'])}",
        "女侠强化剑已存一份" if march["sword_buff"] else "女侠强化剑未存",
        "烛火援招加成已存一份" if march["aid_buff"] else "烛火援招加成未存",
    ]
    if march["next_shield"]:
        facts.append(f"第{march['next_shield_due']}回合预约盾+{weight_label(march['next_shield'])}")
    if not native:
        facts.append("借用只保留本招建立的盾、师承或长夜组件；没有原生开场、留影、反击、协同与充能剑整套被动")
        if march["spirit_until"] >= round_number and march["spirit_until"] > 0:
            facts.append("借用长夜可援招/爆发；爆发不预约原生未来盾")
    return form, track, " · ".join(facts)


def _march_round_panel(round_result: dict, names: list[str]) -> Panel | None:
    receipts = round_result.get("interactions", {}).get("march_seven", ())
    lines = []
    for index, side in enumerate(round_result["after"]):
        if "march" not in side:
            continue
        before = round_result["before"][index]["march"]
        after = side["march"]
        lines.append(
            Line(
                names[index] + " · 资源结算",
                f"盾{weight_label(before['shield'])}→{weight_label(after['shield'])}；"
                f"充能{weight_label(before['charge'])}→{weight_label(after['charge'])}；"
                f"忆质{weight_label(before['memory'])}→{weight_label(after['memory'])}",
                "判胜前 → 本轮结算后。",
            )
        )
    labels = {
        "counter": "少女的特权·反击",
        "shield": "六相冰盾",
        "shield-absorb": "六相冰盾·抵消",
        "teacher": "师承协同",
        "follow": "师承协同",
        "sword": "一扑眉攒，二扑心",
        "sword-segment": "强化剑段",
        "aid": "追忆，蹁跹，如雨",
        "spirit-aid": "追忆，蹁跹，如雨",
        "burst": "迷梦，流失，如露",
        "spirit-burst": "迷梦，流失，如露",
        "cost": "白昼召唤成本",
        "summon-cost": "白昼召唤成本",
        "camera": "记住这一刻",
        "cleanse": "纯洁·六相冰",
        "freeze": "冰刻箭雨之时",
        "domain": "至暗之谜",
        "charge": "首次出招进度",
        "next-shield": "下一回合补盾",
        "main-resource": "主盘功能",
        "first-progress": "首次出招进度",
        "photo": "记住这一刻",
        "counter-charge": "首次反击充能",
        "teacher-followup": "师承协同",
        "teacher-charge": "师承协同充能",
        "sword-resource": "强化剑资源结算",
        "spirit-aid-resource": "长夜援招忆质",
        "spirit-disappear": "长夜消失",
        "cleanse-debt": "纯洁·解除普通扣招",
    }
    move_names = {move.move_id: move.name for move in FIGHTERS_BY_ID["march-seven"].moves}
    for fact in receipts:
        label = (
            move_names[fact["move_id"]] if fact["kind"] == "main-resource" else labels.get(fact["kind"], "三月七连携")
        )
        value = _signed_weight(fact["gain"]) if "gain" in fact else "已兑现"
        details = []
        for field, text in (("shield", "盾"), ("charge", "充能"), ("memory", "忆质")):
            if fact.get(field):
                details.append(text + _signed_weight(fact[field]))
        for field, text in (
            ("shield_paid", "支付盾"),
            ("weight_paid", "自耗胜权"),
            ("charge_paid", "消耗充能"),
            ("memory_paid", "消耗忆质"),
            ("absorbed", "实际抵消"),
            ("cleared_amount", "解除待扣招"),
        ):
            if field in fact:
                details.append(text + weight_label(fact[field]))
        if "segments" in fact:
            details.append(f"真实剑段{fact['segments']}")
        if fact.get("first_counter_bonus"):
            details.append(f"首次耗盾反击额外+{weight_label(fact['first_counter_bonus'])}")
        if fact.get("next_shield"):
            details.append(f"第{fact['next_shield_due']}回合预约盾+{weight_label(fact['next_shield'])}")
        if "hit" in fact:
            value = "冻结命中" if fact["hit"] else "冻结未命中"
        if "domain_success" in fact:
            details.append("领域功能成功" if fact["domain_success"] else "领域功能未生效")
        if fact.get("teacher_until"):
            details.append(f"师承至第{fact['teacher_until']}回合")
        if fact.get("spirit_until"):
            details.append(f"长夜至第{fact['spirit_until']}回合")
        if fact.get("dark_until"):
            details.append(f"至暗至第{fact['dark_until']}回合")
        if fact.get("sword_buff"):
            details.append("女侠强化剑存一份")
        if fact.get("aid_buff"):
            details.append("烛火加成存一份")
        source = "敌方" if fact["kind"] in {"shield-absorb", "counter"} else "本方"
        note = f"{source}第{fact['source_ordinal']}招的后续效果" if fact.get("source_ordinal") else "本轮独立效果"
        if details:
            note += "；" + " · ".join(details)
        lines.append(Line(names[fact["side"]] + " · " + label, value, note))
    return Panel("三月七 · 本轮资源与连携", tuple(lines)) if lines else None


def _juejue_state_projection(side: dict) -> tuple[str, str, str]:
    _required(
        side,
        (
            "juejue_form",
            "juejue_form_roll",
            "juejue_sculpt_bonus",
            "juejue_acceleration_bonus",
            "juejue_delay_bonus",
            "juejue_guaranteed",
            "juejue_sand_domain_steps",
            "juejue_sand_domain_switch_units",
            "juejue_realization_stacks",
            "juejue_mimic_pool",
        ),
        "撅撅猪战斗状态",
    )
    turn = side["turn"]
    _required(
        turn,
        (
            "juejue_music",
            "juejue_realtime",
            "juejue_future_simulation",
            "juejue_sand_body",
            "juejue_zero_checked",
            "juejue_zero_active",
            "juejue_acceleration_tier",
            "juejue_delay_tier",
            "juejue_rewind",
            "events",
        ),
        "撅撅猪本回合状态",
    )
    current = _form_name(str(side["juejue_form"]))
    track: list[str] = []
    for event in turn["events"]:
        if str(event.get("functional_fighter_id") or "juejue") != "juejue":
            # Battle v13/v14 的114514会让撅撅猪临时使用达妮娅形态盘；
            # 这类历史事件不属于撅撅猪自己的切换轨迹。
            continue
        _required(event, ("form_before", "form_after"), "撅撅猪切换轨迹")
        before = _form_name(str(event["form_before"]))
        after = _form_name(str(event["form_after"]))
        if not track:
            track.append(before)
        if after != track[-1]:
            track.append(after)
    if not track:
        track.append(current)
    facts: list[str] = []
    start_passive = turn.get("juejue_start_passive")
    if start_passive:
        if start_passive["form"] == "time-sand":
            facts.append("回合起始时之沙：本轮出招数+1")
        else:
            facts.append("回合起始虚拟声：本轮各正收益数值招固定随机+2至5")
    if side["juejue_sculpt_bonus"]:
        facts.append(f"塑型判定+{side['juejue_sculpt_bonus']}个百分点")
    if side["juejue_acceleration_bonus"]:
        facts.append(f"下次加速+{side['juejue_acceleration_bonus']}个百分点")
    if side["juejue_delay_bonus"]:
        facts.append(f"下次时延+{side['juejue_delay_bonus']}个百分点")
    if side["juejue_guaranteed"]:
        facts.append("下一次加速/时延必定成功")
    domain_units = int(side["juejue_sand_domain_steps"]) + int(side["juejue_sand_domain_switch_units"])
    if domain_units:
        facts.append(f"荒时之沙抽取权重+{_scaled_weight(domain_units, DYNAMIC_DRAW_STEP_SCALE)}")
    if side["juejue_realization_stacks"]:
        facts.append(f"化虚为实累计{side['juejue_realization_stacks']}层")
    if turn["juejue_music"]:
        facts.append("音乐状态：后续数值招式+5")
    if turn["juejue_realtime"]:
        facts.append("实时演算：本回合领域盘加权")
    future_count = int(
        turn.get("juejue_future_simulation_count", 0)
        or len(turn.get("juejue_future_simulation_ordinals", ()))
        or len(turn.get("juejue_future_simulations", ()))
        or bool(turn["juejue_future_simulation"])
    )
    if future_count:
        facts.append(f"未来模拟待结算×{future_count}")
    if turn["juejue_sand_body"]:
        facts.append("沙之形体已展开")
    rewind_pending = int(
        turn.get("juejue_rewind_pending_count", 0)
        or len(turn.get("juejue_rewind_pending_ordinals", ()))
    )
    if rewind_pending:
        facts.append(f"回溯待消除加速失败×{rewind_pending}")
    elif turn["juejue_rewind"]:
        facts.append("回溯已挂起")
    if turn["juejue_zero_checked"]:
        facts.append("相对静止时间·零已成功" if turn["juejue_zero_active"] else "相对静止时间·零未触发")
    music_repeats = len(turn.get("juejue_music_repeat_ordinals", ()))
    if music_repeats:
        facts.append(f"音乐重复再抽×{music_repeats}")
    first_acceleration = turn.get("juejue_first_acceleration") or turn.get("juejue_zero_first_acceleration")
    first_delay = turn.get("juejue_first_delay") or turn.get("juejue_zero_first_delay")
    if first_acceleration is not None or first_delay is not None:
        facts.append(
            "零判定首档："
            + _relative_zero_first_fact(first_acceleration, "加速")
            + "、"
            + _relative_zero_first_fact(first_delay, "时延")
        )
    else:
        # Battle v4/v5 历史战报只保存最高成功档，继续按旧字段准确展示。
        if turn["juejue_acceleration_tier"]:
            facts.append(f"旧规则本回合加速最高{turn['juejue_acceleration_tier']}档")
        if turn["juejue_delay_tier"]:
            facts.append(f"旧规则本回合时延最高{turn['juejue_delay_tier']}档")
    return f"当前形态 · {current}", " → ".join(track), " · ".join(facts) or "暂无待结算机制"


def _daniya_state_projection(side: dict, *, settled: bool = False) -> tuple[str, str, str]:
    if "daniya_guard_cd" in side:
        from ..domain import daniya_v29 as rules

        turn = side["turn"]
        remaining = side["daniya_disillusion_rounds"]
        form = "幻灭" if remaining else "布景"
        track = f"虚质粒子 {side['daniya_particles']}/{rules.PARTICLE_CAP}"
        if remaining:
            track += f" · 幻灭第 {3 - remaining}/2 轮 · 星蚀 {side['daniya_stars']}/{rules.HIT_CAP}"
        else:
            track += f" · {rules.THRESHOLD} 粒或蚀域命中转幻灭"
        facts = []
        if side["daniya_guard_cd"]:
            protection = "防护" if side["daniya_exhaust_guard_used"] else "防护和救命"
            facts.append(f"{protection}冷却 {side['daniya_guard_cd']} 轮")
        elif remaining:
            facts.append(f"普通防护消耗 {rules.ATTACK_GUARD_COST} 粒")
        elif not settled and turn.get("daniya_shield"):
            facts.append(f"{turn['daniya_shield']}可挡普通伤势")
        else:
            threshold = 1 if not settled and turn.get("daniya_discount") else 2
            facts.append(f"普通防护需 {threshold} 粒，不扣粒")
        if side["daniya_exhaust_guard_used"]:
            facts.append("力竭救命已用")
        elif not side["daniya_guard_cd"]:
            facts.append("救命剩 1 次，耗 4 粒" if remaining else "满 4 粒可救命 1 次")
        if not settled and remaining == 1:
            facts.append("黑洞已发动" if turn.get("daniya_finisher_used") else "首个原生招位发动黑洞")
        if side.get("daniya_finisher_entropy"):
            facts.append("熵变已就绪")
        if side.get("daniya_attack_ready"):
            facts.append("谎言追击已就绪")
        return form, track, " · ".join(facts)
    if side.get("daniya_resonance_policy") == "single-use":
        count = side["daniya_disillusion_rounds"]
        track = f"虚质粒子 {side['daniya_particles']}/6"
        if count:
            status = "本轮首招为黑洞终结技" if count == 1 else "幻灭持续两轮，期间不能抵伤"
            if side.get("daniya_finisher_entropy"):
                status += " · 终结蓄有熵变"
            return "幻灭", track, status
        status = "力竭救命已用" if side["daniya_exhaust_guard_used"] else "4 粒子可抵一次力竭"
        return "布景", track, "普通抵伤消耗 2 粒子 · " + status
    current = _fighter_form_name(
        "daniya",
        str(side.get("daniya_form") or DANIYA_FORM_STAGING),
    )
    turn = side.get("turn", {})
    track: list[str] = []
    for event in turn.get("events", ()):
        before_id = str(event.get("form_before") or side.get("daniya_form") or DANIYA_FORM_STAGING)
        before = _fighter_form_name("daniya", before_id)
        after = _fighter_form_name("daniya", str(event.get("form_after") or before_id))
        if not track:
            track.append(before)
        if after != track[-1]:
            track.append(after)
    if not track:
        track.append(current)
    elif current != track[-1]:
        track.append(current)
    if "daniya_particles" in side:
        latest = "daniya_exhaust_guard_used" in side
        facts = [
            f"虚质粒子{weight_label(side['daniya_particles'])}",
            f"蚀域命中{side.get('daniya_domain_hits', 0)}/7",
            f"永久敌胜权减少{weight_label(side.get('daniya_permanent_reduction', 0))}",
            f"永久领域战胜权+{_scaled_weight(side.get('daniya_permanent_domain_units', 0), 10)}",
        ]
        if latest:
            facts[1] = f"蚀域命中{side.get('daniya_domain_hits', 0)}次"
            if side.get("daniya_form") != BLACK_HOLE:
                facts.append("力竭救命已用1/1" if side["daniya_exhaust_guard_used"] else "力竭救命剩1/1 · 消耗5粒子")
        if side.get("daniya_form") == BLACK_HOLE:
            facts += ["固定伤势82.3%无伤 / 12.49%逐层受伤 / 5.21%力竭", "计时溃灭被动：敌力竭权重+回合数×5"]
            if latest:
                facts.append("黑洞固定力竭不可由粒子或贷款抵消")
        else:
            key = (
                "daniya_transform_staging_units" if side.get("daniya_form") == DANIYA_FORM_STAGING
                else "daniya_transform_disillusion_units"
            )
            if "daniya_resonances" in side:
                facts.append("唯一黑洞入口：前五回响齐且熵变护已用，下一回合群星寂灭")
            else:
                facts.append(
                    "黑洞彩蛋权重固定0.0001 · 无必达入口" if latest
                    else f"黑洞转化招出现权重额外+{_scaled_weight(side.get(key, 0), MOVE_WEIGHT_SCALE)}"
                )
        if "daniya_resonances" in side:
            held = side["daniya_resonances"]
            facts.append("共鸣回响：" + ("、".join(RESONANCE_NAMES[kind] for kind in held) or "尚未获得"))
            facts.append(
                f"余资格：招式{side.get('daniya_resonance_collapse_tokens', 0)} / "
                f"蚀域命中{side.get('daniya_resonance_domain_tokens', 0)}"
            )
            if "joy" in held:
                facts.append("喜：额外1招当轮数值受护 · 粒子抵伤阈值4/8/12")
            if "delight" in held and side.get("daniya_form") != BLACK_HOLE:
                facts.append("乐：原生每招基础粒子+1 · 落败25%免抽伤势")
            if "entropy" in held:
                facts.append("熵变救命已用" if side["daniya_entropy_guard_used"] else "熵变救命剩1次")
            if side.get("daniya_starfall_due_round"):
                facts.append(f"第{side['daniya_starfall_due_round']}回合群星寂灭")
        return f"当前形态 · {current}", " → ".join(track), " · ".join(facts)
    domain_draw_units = int(side.get("daniya_domain_steps", 0)) + int(
        side.get("daniya_domain_draw_only_steps", 0)
    )
    facts = [
        f"蚀域抽取加权+{_scaled_weight(domain_draw_units, DYNAMIC_DRAW_STEP_SCALE)}",
        f"自身力竭盘被永久加权+"
        f"{_scaled_weight(side.get('injury_exhaust_bonus_units', 0), INJURY_WEIGHT_SCALE)}",
    ]
    if turn.get("daniya_collapse_count"):
        facts.append(f"本回合计时溃灭主动层×{turn['daniya_collapse_count']}")
    if turn.get("daniya_world_damage_immunity"):
        facts.append("旧规则NMSL伤害免疫")
    if turn.get("daniya_injury_guard"):
        facts.append("NMSL伤势降级已待命")
    dragon_count = len(turn.get("daniya_dragon_image_ordinals", ()))
    if dragon_count:
        facts.append(f"发龙图随机失效待结算×{dragon_count}")
    if turn.get("daniya_world_effects_disabled"):
        facts.append("本回合全部招式效果失效")
    if turn.get("daniya_world_forced_move_ids"):
        forced_form = _fighter_form_name(
            "daniya",
            str(turn.get("daniya_world_forced_form") or DANIYA_FORM_STAGING),
        )
        facts.append(f"本回合强制使用{forced_form}达妮娅招式盘")
    return f"当前形态 · {current}", " → ".join(track), " · ".join(facts)


def _xixi_state_projection(side: dict, *, round_number: int | None = None) -> tuple[str, str, str]:
    form = str(side.get("xixi_form") or XIXI_FORM_CELESTIAL)
    acquired = tuple(side.get("xixi_hextech", ()))
    facts = [
        f"法术涌动标记{side.get('xixi_mark', 0)}/1",
        f"超负荷永久胜权+{weight_label(side.get('xixi_overload_bonus', 0))}",
        f"超负荷出现权重额外+{_scaled_weight(side.get('xixi_overload_weight_units', 0), MOVE_WEIGHT_SCALE)}",
        f"领悟：{XIXI_CORE_NAME}",
    ]
    if side.get("xixi_shield"):
        facts.append("由心及物：下次败北免抽伤势")
    if "goliath" in acquired:
        facts.append(f"歌莉娅巨人：敌有效正收益{weight_label(side.get('xixi_goliath_gain', 0))}/100")
    if side.get("xixi_permanent_action_bonus"):
        facts.append("回归基本功：永久+1招、曲径折跃仅成长、简易领域40%")
    for queued in side.get("xixi_hextech_queue", ()):
        facts.append(f"第{queued['due']}回合待领海克斯")
    round_number = int(side.get("turn", {}).get("round", 0)) if round_number is None else round_number
    for move_id, until in side.get("xixi_cooldowns", {}).items():
        if until >= round_number:
            facts.append(f"{'现实器' if move_id == 'xixi-reality' else '中亚沙漏'}冷却至第{until}回合末")
    if form == XIXI_FORM_EMPEROR:
        facts.append("全部招式+21亿；固定99%无伤 / 1%力竭；装备退出抽取盘")
    names = "、".join(HEXTECH_NAMES[key] for key in acquired) or "尚未获得"
    return _fighter_form_name("xixi", form), f"海克斯{len(acquired)}/4 · {names}", " · ".join(facts)


def _asamu_state_projection(side: dict) -> tuple[str, str, str]:
    turn = side.get("turn", {})
    injury = {"none": "无伤", "light": "轻伤", "heavy": "重伤"}.get(
        str(side.get("injury_state", "none")), str(side.get("injury_state", "none"))
    )
    tea = MOVE_WEIGHT_SCALE + int(side.get("asamu_tea_bonus_units", 0))
    prime = (
        MOVE_WEIGHT_SCALE // 5
        + int(side.get("asamu_prime_bonus_units", 0))
        + int(side.get("asamu_prime_temp_bonus_units", 0))
    )
    facts = [
        (f"睡醒至第{side['asamu_awake_until']}轮末，每招 +5" if side.get("asamu_future_gain_bonus")
         else "睡醒加成未生效") if side.get("balance_profile", {}).get("direct_points") else
        f"睡觉成长：后续每招+{side.get('asamu_future_gain_bonus', 0)}",
        f"喝奶茶/全盛姿态权重 {tea / MOVE_WEIGHT_SCALE:g}/{prime / MOVE_WEIGHT_SCALE:g}",
    ]
    milk = int(side.get("asamu_milk_dragon_next_count", 0))
    if milk:
        facts.append(f"自己下回合前{milk}招将变为发奶龙")
    if turn.get("asamu_pressure_ordinals"):
        facts.append(f"耐压王{len(turn['asamu_pressure_ordinals'])}层独立判定")
    if turn.get("asamu_misfortune_count"):
        facts.append(f"厄运传递×{turn['asamu_misfortune_count']}")
    if turn.get("asamu_retaliation_ordinals"):
        facts.append(f"以牙还牙×{len(turn['asamu_retaliation_ordinals'])}待结算")
    if turn.get("forced_milk_dragon_used"):
        facts.append(f"本回合奶龙覆盖{turn['forced_milk_dragon_used']}招")
    return f"当前伤势 · {injury}", "动态抽取盘", " · ".join(facts)


def _yilu_state_projection(side: dict) -> tuple[str, str, str]:
    turn = side.get("turn", {})
    facts = [
        f"持有指示物{side.get('yilu_markers', 0)}",
        f"累计指示物{side.get('yilu_markers_total', 0)}",
        f"基础加权：永久+{side.get('yilu_future_base_bonus', 0)} / 本回合+{turn.get('yilu_round_base_bonus', 0)}",
        f"本回合干员{turn.get('yilu_operator_placements', 0)}/10",
    ]
    if turn.get("yilu_double_operator_draws"):
        facts.append(f"待再部署干员×{turn['yilu_double_operator_draws']}")
    if turn.get("yilu_specialist_operator_draws"):
        facts.append(f"待特种限定再部署×{turn['yilu_specialist_operator_draws']}")
    if turn.get("yilu_true_damage_layers"):
        facts.append("本轮近卫真伤 +100" if side.get("balance_profile", {}).get("direct_points")
                     else f"本回合真伤翻倍×{turn['yilu_true_damage_layers']}")
    if turn.get("yilu_injury_recovery_layers"):
        facts.append(f"冥土追魂×{turn['yilu_injury_recovery_layers']}")
    if turn.get("yilu_injury_worsen_layers"):
        facts.append(f"旧版特种伤势加重×{turn['yilu_injury_worsen_layers']}")
    return "罗德岛干员编队", "指示物持续整场", " · ".join(facts)


def _firefly_state_projection(side: dict) -> tuple[str, str, str]:
    form_id = str(side.get("firefly_form") or FIREFLY_FORM_FIREFLY)
    current = _fighter_form_name("firefly", form_id)
    turn = side.get("turn", {})
    track: list[str] = []
    for event in turn.get("events", ()):
        if str(event.get("functional_fighter_id") or "firefly") != "firefly":
            # 同上：历史114514事件应展示招式来源，但不能污染流萤/萨姆形态。
            continue
        before = _fighter_form_name(
            "firefly",
            str(event.get("form_before") or form_id),
        )
        after = _fighter_form_name(
            "firefly",
            str(event.get("form_after") or form_id),
        )
        if not track:
            track.append(before)
        if after != track[-1]:
            track.append(after)
    if not track:
        track.append(current)
    elif current != track[-1]:
        track.append(current)
    facts = [
        f"燃芯{side.get('firefly_fuel', 0)}/3",
        f"溃败{weight_label(side.get('firefly_collapse', 0))}/3",
    ]
    if form_id == FIREFLY_FORM_SAM:
        facts.append(f"萨姆剩余{side.get('firefly_sam_rounds_remaining', 0)}回合")
    if side.get("firefly_next_sam_gain_bonus"):
        facts.append(f"下一次萨姆技能+{side['firefly_next_sam_gain_bonus']}")
    if side.get("firefly_entry_pending"):
        facts.append("首个有效萨姆攻击+8")
    sam_draw = int(turn.get("firefly_sam_draw_bonus_units", 0))
    if sam_draw:
        facts.append(f"本回合萨姆招式出现权重+{sam_draw / MOVE_WEIGHT_SCALE:g}")
    if turn.get("firefly_forced_choices"):
        facts.append(f"飞萤之火待选择招式×{len(turn['firefly_forced_choices'])}")
    return f"当前形态 · {current}", " → ".join(track), " · ".join(facts)


def _v4_interaction_panels(interactions: dict, names: list[str]) -> tuple[Panel, ...]:
    _required(
        interactions,
        (
            "domain",
            "adjustments",
            "future_simulations",
            "sand_bodies",
            "zeroes",
            "round_reductions",
            "cross_effects",
        ),
        "v4回合交互",
    )
    panels: list[Panel] = []
    if interactions.get("mirror"):
        panels.append(Panel("润化与黄瓜账单结算", tuple(
            Line(names[int(fact["side"])], fact["text"]) for fact in interactions["mirror"]
        )))
    resonance_lines = []
    for fact in interactions.get("daniya_resonance", ()):
        actor = names[int(fact["side"])]
        if fact["kind"] == "anger-cancel":
            value = "数值无效" if fact["hit"] else "本次数值保留"
            resonance_lines.append(Line(
                actor + f" · 第{fact['ordinal']}招 · 回响·怒",
                value,
                f"已扣自身胜权{weight_label(fact['deduction'])}、敌向减权"
                f"{weight_label(fact['opponent_reduction_cancelled'])}；已发生再抽和成长保留。",
            ))
        else:
            resonance_lines.append(Line(actor, fact["text"]))
    if resonance_lines:
        panels.append(Panel("共鸣回响结算", tuple(resonance_lines)))
    mechanism_lines: list[Line] = []
    for fact in interactions["future_simulations"]:
        _required(
            fact,
            (
                "side",
                "active",
                "target_side",
                "candidate_ordinals",
                "selected_ordinal",
                "roll",
                "cancelled_gain",
            ),
            "未来模拟结算",
        )
        if not fact["active"]:
            continue
        target = names[int(fact["target_side"])]
        if fact["selected_ordinal"] is None:
            value, note = "没有有效目标", f"{target}本回合没有仍有效的数值招式"
        else:
            value = f"取消{target}第{fact['selected_ordinal']}招"
            note = f"已扣除胜利权重{weight_label(fact['cancelled_gain'])}；招式功能保留"
        source_ordinal = fact.get("source_ordinal")
        source = (
            names[int(fact["side"])] + f" · 未来模拟（第{source_ordinal}招）"
            if source_ordinal is not None
            else names[int(fact["side"])] + " · 未来模拟"
        )
        mechanism_lines.append(Line(source, value, note))
    for fact in interactions.get("daniya_dragon_images", ()):
        target = names[int(fact["target_side"])]
        if fact.get("selected_ordinal") is None:
            value, note = "没有有效目标", f"{target}本回合没有仍有效的正数招式"
        else:
            value = f"令{target}第{fact['selected_ordinal']}招胜率归零"
            note = (
                f"扣除胜利权重{weight_label(fact.get('cancelled_gain', 0))}；"
                "该招的再抽、贷款、领域与状态效果均保留。"
            )
        mechanism_lines.append(
            Line(
                names[int(fact["side"])] + f" · 世界·发龙图（第{fact['source_ordinal']}招）",
                value,
                note,
            )
        )
    for fact in interactions["sand_bodies"]:
        _required(
            fact,
            (
                "side",
                "active",
                "target_side",
                "selected_ordinal",
                "original_gain",
                "remaining_gain",
                "cancelled_gain",
            ),
            "沙之形体结算",
        )
        if not fact["active"]:
            continue
        target = names[int(fact["target_side"])]
        if fact["selected_ordinal"] is None:
            value, note = "没有有效目标", f"{target}本回合没有仍有效的数值招式"
        else:
            value = f"{target}第{fact['selected_ordinal']}招减半"
            note = (
                f"有效数值{weight_label(fact['original_gain'])} → "
                f"{weight_label(fact['remaining_gain'])}，向下取整"
            )
        mechanism_lines.append(Line(names[int(fact["side"])] + " · 沙之形体", value, note))
    for fact in interactions["zeroes"]:
        _required(
            fact,
            (
                "side",
                "active",
                "relative_zero",
                "dual_domain",
                "target_side",
                "cancelled_ordinals",
                "cancelled_gain",
                "cross_debuff_suppressed",
            ),
            "时空静止结算",
        )
        if not fact["active"]:
            continue
        source = []
        if fact["relative_zero"]:
            source.append("相对静止时间·零")
        if fact["dual_domain"]:
            source.append("双领域时空静止")
        target = names[int(fact["target_side"])]
        ordinals = "、".join(str(item) for item in fact["cancelled_ordinals"]) or "无"
        mechanism_lines.append(
            Line(
                names[int(fact["side"])] + " · " + " + ".join(source),
                f"令{target}本回合数值招式失效",
                f"受影响招式：{ordinals}；共扣除{weight_label(fact['cancelled_gain'])}；功能保留；"
                + ("同时免疫本轮跨回合负面效果" if fact["cross_debuff_suppressed"] else ""),
            )
        )
    if mechanism_lines:
        panels.append(
            Panel(
                "撅撅猪 · 回合机制结算",
                tuple(mechanism_lines),
                "这里只展示已经提交的结果；形态切换、追加抽取和功能招式不会因数值失效而倒流。",
            )
        )

    effect_lines: list[Line] = []
    for fact in interactions["round_reductions"]:
        _required(fact, ("side", "requested", "applied", "floor", "source_ordinals"), "本轮减权结算")
        if not Fraction(fact["requested"]):
            continue
        source = "、".join(str(item) for item in fact["source_ordinals"]) or "领域自动模仿"
        effect_lines.append(
            Line(
                names[int(fact["side"])] + " · 本轮权重削减",
                f"请求{weight_label(fact['requested'])} / 实扣{weight_label(fact['applied'])}",
                f"来源招式：{source}；结算不会低于本回合起始权重{weight_label(fact['floor'])}",
            )
        )
    for fact in interactions["cross_effects"]:
        _required(
            fact,
            (
                "source_side",
                "source_ordinal",
                "target_side",
                "round_reduction",
                "round_reduction_suppressed",
                "next_debt",
                "next_bonus",
                "debt_suppressed",
            ),
            "跨方效果结算",
        )
        source = names[int(fact["source_side"])]
        target = names[int(fact["target_side"])]
        facts = []
        if Fraction(fact["round_reduction"]):
            facts.append(f"本轮减权{weight_label(fact['round_reduction'])}")
        elif fact["round_reduction_suppressed"]:
            reason = fact.get("round_reduction_suppression_reason") or "时空保护"
            facts.append(f"本轮减权被{reason}免疫")
        if int(fact["next_debt"]):
            facts.append(f"下回合-{fact['next_debt']}招")
        elif fact["debt_suppressed"]:
            facts.append("跨回合欠招被时空保护免疫")
        if int(fact["next_bonus"]):
            facts.append(f"下回合+{fact['next_bonus']}招")
        if int(fact.get("next_milk_dragons", 0)):
            facts.append(f"下回合前{fact['next_milk_dragons']}招覆盖为发奶龙")
        if int(fact.get("exhaust_bonus_units", 0)):
            facts.append(f"力竭盘永久+{_scaled_weight(fact['exhaust_bonus_units'], INJURY_WEIGHT_SCALE)}")
        if fact.get("next_effects_disabled"):
            facts.append("下回合所有招式与领域效果失效")
        if fact.get("next_forced_move_ids"):
            forced_form = _fighter_form_name(
                "daniya",
                str(fact.get("next_forced_form") or DANIYA_FORM_STAGING),
            )
            facts.append(f"下回合全部改抽{forced_form}达妮娅招式盘")
        if fact.get("directed_effect_suppressed"):
            facts.append("定向负面效果被时空保护免疫")
        if facts:
            effect_lines.append(
                Line(
                    f"{source}第{fact['source_ordinal']}招 → {target}",
                    "、".join(facts),
                    "跨方效果在数值归零与时空保护之后统一结算。",
                )
            )
    if effect_lines:
        panels.append(Panel("本回合跨方效果", tuple(effect_lines), "所有减权与下回合招数均来自已提交事实。"))

    v5_lines: list[Line] = []
    transition = interactions.get("daniya_transition")
    if transition:
        v5_lines.append(
            Line(
                names[int(transition["side"])] + " · 蚀域",
                f"{_fighter_form_name('daniya', transition['before'])} → "
                f"{_fighter_form_name('daniya', transition['after'])}",
                f"领域胜利完成形态切换；下回合出招数+{transition.get('next_action_bonus', 0)}。",
            )
        )
    for fact in interactions.get("pressure_checks", ()):
        target = names[int(fact["target_side"])]
        value = f"{target}第{fact['target_ordinal']}招数值失效" if fact["hit"] else "本层判定未命中"
        note = (
            f"来源第{fact['source_ordinal']}招；扣除{weight_label(fact['cancelled_gain'])}；"
            "该招全部胜率数值归零，功能照常结算。"
        )
        v5_lines.append(Line(names[int(fact["side"])] + " · 传奇耐压王", value, note))
    for fact in interactions.get("yilu_defender_results", ()):
        if fact.get("suppressed_by_daniya_nmsl"):
            value, note = "重装伤害被NMSL免疫", "不归零招式数值，也不追加-5胜率。"
        elif fact.get("selected_ordinal") is not None:
            value = f"{names[int(fact['target_side'])]}第{fact['selected_ordinal']}招数值失效"
            note = (
                f"70%判定命中；归零{weight_label(fact.get('cancelled_gain', 0))}，"
                f"并申请对方-{weight_label(fact.get('opponent_reduction', 0))}。"
            )
        elif fact.get("hit"):
            value, note = "预判命中但无可失效数值招式", "不追加-5胜率。"
        else:
            value, note = "70%判定未命中", "本次重装只保留自身基础效果。"
        v5_lines.append(Line(names[int(fact["side"])] + " · 干员放置·重装", value, note))
    for event in interactions.get("asamu_domain_copies", ()):
        value = f"复制{names[int(event['source_side'])]}的“{event['source_move_name']}”"
        note = f"第{event['copy_slot']}份复制；数值{_signed_weight(event.get('gain', 0))}"
        if event.get("domain_reentry_suppressed"):
            note += "；复制到领域招式时不再次触发领域判定"
        v5_lines.append(Line("领域·呃呃阿萨姆奶茶", value, note))
    retaliation_before = interactions.get("retaliation_snapshot", ())
    retaliation_after = interactions.get("retaliation_after_snapshot", ())
    for fact in interactions.get("retaliations", ()):
        value = "交换双方权重后再加成" if fact.get("swapped") else "优势状态直接加成"
        if fact.get("source_swap_suppressed"):
            value = "招式被特殊无视：交换未生效，自身加成保留"
        elif fact.get("hourglass_swap_suppressed"):
            value = "中亚沙漏阻止交换，自身加成保留"
        if len(retaliation_before) == 2 and len(retaliation_after) == 2:
            note = (
                f"连续结算{fact.get('count', 1)}次；"
                f"{weight_label(retaliation_before[0])}/{weight_label(retaliation_before[1])} → "
                f"{weight_label(retaliation_after[0])}/{weight_label(retaliation_after[1])}"
            )
        else:
            # 兼容已经落库、仅保存单方数值的早期 v7 回合事实。
            note = (
                f"连续结算{fact.get('count', 1)}次；"
                f"本方{weight_label(fact.get('before', 0))} → "
                f"{weight_label(fact.get('after', 0))}"
            )
        v5_lines.append(Line(names[int(fact["side"])] + " · 以牙还牙", value, note))
    for fact in interactions.get("yilu_true_damage", ()):
        v5_lines.append(
            Line(
                names[int(fact["side"])] + " · 近卫真伤",
                f"{weight_label(fact['before'])} → {weight_label(fact['after'])}",
                "同一轮只结算一次。" if fact.get("direct_points") else f"本回合胜率连续翻倍{fact['layers']}次。",
            )
        )
    for fact in interactions.get("firefly_collapse_updates", ()):
        v5_lines.append(
            Line(
                names[int(fact["source_side"])] + " · 溃败烙印",
                f"{names[int(fact['target_side'])]}：{weight_label(fact['before'])} → {weight_label(fact['after'])}/3",
                f"本回合命中累计{weight_label(fact['added'])}层；超过3层的部分不会继续增加。",
            )
        )
    for fact in interactions.get("firefly_domain_continuations", ()):
        v5_lines.append(Line(names[int(fact["side"])] + " · 星海余焰",
                             f"下回合自己+{fact['count']}招、对手溃败+"
                             f"{fact.get('opponent_collapse_added', fact['count'])}",
                             f"萨姆形态延长{fact['count']}回合" if fact["extended_sam"] else "保持流萤形态"))
    if v5_lines:
        panels.append(
            Panel(
                "战斗猪 · 回合机制",
                tuple(v5_lines),
                "胜率失效与功能效果分别按本卡已提交结果结算；已经发生的追加抽取和成长保留。",
            )
        )
    return tuple(panels)


def _v19_interaction_projection(
    interactions: dict, names: list[str],
) -> tuple[tuple[Panel, ...], tuple[BattleWheelCard, ...]]:
    lines, hex_wheels = [], []
    for fact in interactions.get("daniya_v19", ()):
        name = names[int(fact["side"])]
        kind = fact.get("kind")
        if kind == "permanent-reduction":
            lines.append(Line(
                name + " · 虚质粒子", f"敌胜权实际-{weight_label(fact['applied'])}",
                f"本轮累计永久减权{weight_label(fact['value'])}；消耗粒子后仍保留。",
            ))
        elif kind in {"current-move-cancel", "domain-ignore"} or "target" in fact and "deduction" in fact:
            lines.append(Line(
                name + " · 无视", f"对方第{fact['ordinal']}招胜权-{weight_label(fact['deduction'])}",
                "已发生的原生成长保留；被取消的领域不参加领域判定。"
                if kind == "current-move-cancel" else "依据本轮冻结招式选取。",
            ))
        elif kind in {"domain-double", "domain-self-double"}:
            lines.append(Line(
                name + " · 布景蚀域", f"第{fact['ordinal']}招额外+{weight_label(fact['gain'])}",
                "通用领域倍率后，本招独立额外×2。" if kind == "domain-self-double" else "随机选中的本轮招式再×2。",
            ))
        elif kind == "black-hole":
            lines.append(Line(
                name + " · 黑洞之形", "进入独立黑洞盘，清除已有伤势", "伤势盘固定82.3% / 12.49% / 5.21%。",
            ))
        elif kind == "force-defeat":
            lines.append(Line(
                name + " · 深黯 终末 恒常", names[int(fact["target"])] + "本轮强制落败",
                "伤势仍遵循对方固定盘或免抽保护。",
            ))
    for fact in interactions.get("xixi", ()):
        name = names[int(fact["side"])]
        if fact.get("ignore"):
            lines.append(Line(
                name + " · 符文无视", f"敌方第{fact['target_ordinal']}招胜权-{weight_label(fact['cancelled_gain'])}",
            ))
        if fact.get("overload_next_action_bonus"):
            lines.append(Line(name + " · 超负荷连击", "下回合出招数+1"))
        giant = fact.get("goliath")
        if giant:
            lines.append(Line(
                name + " · 歌莉娅巨人",
                f"敌有效正收益{weight_label(giant['before'])}→{weight_label(giant['after'])}/100",
                "免抽伤势保护仍有效。" if giant["guard_active"] else "已达到100，后续败北恢复抽取伤势盘。",
            ))
        grant = (
            fact.get("core_hextech") or fact.get("domain_hit", {}).get("hextech")
            or fact.get("delayed_hextech", {}).get("result")
        )
        if grant:
            if fact.get("delayed_hextech"):
                lines.append(Line(name + " · 延迟海克斯", f"第{fact['delayed_hextech']['due']}回合兑现",
                                  "回归基本功在3回合后的排队奖励；读取保存的落点，不重新抽取。"))
            if grant.get("available"):
                lines.append(Line(
                    name + " · 海克斯", grant["name"], f"已获得{grant['count']}/4种；重复符文不再进入候选池。",
                ))
                hex_wheels.append(wheel_card("move", name + " · 海克斯落点",
                                             tuple((HEXTECH_NAMES[key], weight) for key, weight in grant["wheel"]),
                                             grant["name"], "保存的海克斯抽取结果。"))
                if grant.get("emperor"):
                    lines.append(Line(
                        name + " · 西西天帝", "全招+21亿，恢复全部伤势", "固定99%无伤 / 1%力竭，现实器与沙漏不再入盘。",
                    ))
            elif grant.get("reason") == "empty":
                lines.append(Line(name + " · 海克斯", "四种已集齐，候选池为空"))
            elif grant.get("reason") == "round-cap":
                lines.append(Line(name + " · 海克斯", "本回合已抽取1个，不再追加",
                                  "领域、核心与延迟奖励共用额度；未兑现的延迟资格保留。"))
    panels = (Panel("粒子与符文 · 本轮结算", tuple(lines)),) if lines else ()
    return panels, tuple(hex_wheels)


def _count_facts(turn: dict, *, label: str, show_note: bool = True) -> str:
    """显示已提交的原始、奖励、扣招与最终值，不重新计算出招数。"""
    if note := turn.get("daniya_count_note"):
        parts = [f"{label}{weight_label(turn['raw'])}招"]
        if turn.get("bonus"):
            parts.append(f"额外{weight_label(turn['bonus'])}招")
        if turn["debt"]:
            parts.append(f"欠招{weight_label(turn['debt'])}招")
        result = " · ".join(parts) + f" → 实际{weight_label(turn['effective'])}招"
        return f"{result} · {note}" if show_note else result
    text = (
        f"{label}{weight_label(turn['raw'])}招 + 额外{weight_label(turn.get('bonus', 0))}招"
        f" - 贷款{weight_label(turn['debt'])}招 = 实际{weight_label(turn['effective'])}招"
    )
    return text + ("（最低0招）" if turn["effective"] == 0 else "")


def _luoli_resources(side: dict, *, version: int) -> str:
    """资源属于实际持有者，任何战斗猪都可能收到洛璃账单与过敏。"""
    turn = side["turn"]
    cucumbers = int(side.get("luoli_cucumbers", 0))
    bills = int(side.get("luoli_bills", 0))
    debts = int(side.get("luoli_debts", 0))
    heart, allergy = bool(turn.get("luoli_heart")), bool(turn.get("luoli_allergy"))
    expired = turn.get("luoli_resource_expired", {}) if version >= 25 else {}
    if not (cucumbers or bills or debts or heart or allergy or any(expired.values())):
        return ""
    notes = [f"黄瓜{cucumbers}根", f"账单{bills}张"]
    if 22 <= version < 26 and cucumbers:
        limit = int(side["balance_profile"]["cucumber_limit"])
        effective = Fraction(limit * cucumbers, limit + cucumbers)
        suffix = "按批次两回合到期" if version >= 25 else "数量继续保留"
        notes.append(f"黄瓜有效收益{weight_label(effective * 10)}%（{suffix}）")
    if 22 <= version < 26 and bills:
        profile = side["balance_profile"]
        penalty = weight_label(Fraction(profile.get("bill_penalty_bps", 500), 100))
        notes.append(f"每张账单-{penalty}%，每{profile.get('debt_bills', 5)}张产生1层欠债")
    if debts:
        notes.append(f"当前欠债{debts}层")
    if heart:
        notes.append(
            "心音本轮 +6" if version >= 26 else
            "心音：黄瓜改按累计胜权计算，不延长期限" if version >= 25 else
            "心音：黄瓜改按累计胜权计算，回合末保留黄瓜" if version >= 20
            else "心音：本回合黄瓜增益翻倍，回合末保留黄瓜"
        )
    if allergy:
        notes.append(
            "猫毛过敏本轮 −6" if version >= 26 else
            "猫毛过敏：账单改按累计胜权计算，不延长期限" if version >= 25 else
            "猫毛过敏：账单改按累计胜权计算，回合末保留账单" if version >= 20
            else "猫毛过敏：账单减益翻倍，回合末保留账单"
        )
    if version >= 25:
        for key, label, unit in (("cucumbers", "黄瓜", "根"), ("bills", "账单", "张")):
            entries = side.get("luoli_resource_batches", {}).get(key, ())
            if entries:
                dates = "、".join(f"{item['count']}{unit}于第{item['round'] + 2}回合开始失效" for item in entries)
                notes.append(f"{label}期限：{dates}")
        if any(expired.values()):
            notes.append(f"本回合已到期清除黄瓜{expired['cucumbers']}根、账单{expired['bills']}张")
    return " · ".join(notes)


def matchup(
    identity: CommandIdentity,
    match: dict,
    state: dict,
    now_ms: int,
    *,
    title: str = "",
    banner: str = "",
    events: list[dict] | None = None,
    round_result: dict | None = None,
    extra_panels: tuple[Panel, ...] = (),
) -> BattleView:
    definition_version = int(match.get("definition_version") or 1)
    loot_attempts = LEGACY_LOOT_ATTEMPTS if definition_version == 1 else LOOT_ATTEMPTS
    display_sides = round_result["after"] if round_result else state["sides"]
    entropy = round_result.get("daniya_entropy_guard") if round_result and definition_version >= 23 else None
    # 熵护发生在胜负确定后；状态展示护后，概率与当轮贡献仍展示实际抽签前的账。
    draw_sides = round_result["before"] if entropy else display_sides
    total = sum(side["weight"] for side in draw_sides)
    cards, panels, wheel_cards = [], list(extra_panels), []
    count_cards: list[BattleWheelCard | None] = [None, None]
    move_cards: list[BattleWheelCard | None] = [None, None]
    action_lines: list[tuple[Line, ...]] = [(), ()]
    action_notes = ["", ""]
    # 伤势结算后可能已治愈；出招数图必须使用抽取时(before)的盘，而非刚变化的伤势。
    count_sides = round_result["before"] if round_result else display_sides
    adjustment_maps = [{}, {}]
    domain_bonus_maps: list[dict | None] = [None, None]
    if round_result:
        for side, entries in enumerate(round_result.get("interactions", {}).get("adjustments", ())):
            adjustment_maps[side] = {int(item["ordinal"]): item for item in entries}
        domain = round_result.get("interactions", {}).get("domain") or {}
        boost_side = domain.get("boost_side")
        if boost_side in (0, 1) and domain.get("boosted_ordinal") is not None:
            domain_bonus_maps[int(boost_side)] = {
                "ordinal": int(domain["boosted_ordinal"]),
                "ordinals": tuple(int(item) for item in domain.get("boosted_ordinals", ())),
                "gain": Fraction(domain.get("bonus_gain") or 0),
                "reason": str(
                    domain.get("boost_reason")
                    or ("领域命中" if domain.get("mode") == "solo" else "领域战获胜")
                ),
            }
    for index, count_side in enumerate(count_sides):
        turn = count_side["turn"]
        turn.setdefault("ready", False)
        if turn["raw"] is not None:
            options = turn.get("count_wheel") or (HEAVY_COUNT_WHEEL if count_side["heavy"] else COUNT_WHEEL)
            count_cards[index] = wheel_card(
                "count",
                "本回合出招数落点",
                tuple((f"{number}招", _scaled_weight(weight, 1) if definition_version >= 23 else weight)
                      for number, weight in options),
                f"{turn['raw']}招",
                _count_facts(turn, label="原始", show_note=False) + "。",
            )
    if round_result:
        events = [
            event
            for side in round_result["after"]
            for event in side["turn"].get("events", ())
        ]
    if round_result and round_result.get("miumiu_reconstructions"):
        events = [event for player in round_result["after"] for event in player["turn"].get("events", ())]
        panels.append(Panel("\u2800模式 · 回合重构", (
            Line("水面重映", "双方胜利权重清零", "本回合旧招式效果已撤销，以下展示重抽后的完整出招。"),
        )))
    if events:
        for event_side in (0, 1):
            side_events = [event for event in events if int(event["side"]) == event_side]
            if not side_events:
                continue
            last = side_events[-1]
            move_cards[event_side] = _event_move_wheel(last, definition_version)
            # 合流、灶·开按抵挡后的有效事件追加，累计显示与判胜加点保持一致。
            bonuses = {}
            accumulated = 0
            for event in side_events:
                accumulated += event.get("combo_bonus", 0)
                bonuses[event["ordinal"]] = accumulated
            action_lines[event_side] = tuple(
                move_line(
                    event,
                    adjustment_maps[event_side].get(int(event["ordinal"])),
                    version=definition_version,
                    effective_total=(
                        effective_total_after(
                            event,
                            adjustment_maps[event_side],
                            domain_bonus_maps[event_side],
                        ) + bonuses[event["ordinal"]]
                        if round_result
                        else None
                    ),
                    domain_bonus=(
                        domain_bonus_maps[event_side]
                        if domain_bonus_maps[event_side]
                        and int(domain_bonus_maps[event_side]["ordinal"]) == int(event["ordinal"])
                        else None
                    ),
                )
                for event in side_events
            )
            action_notes[event_side] = (
                f"本回合共{len(side_events)}招，以上为完整出招记录。"
                if round_result
                else f"本次实际执行{len(side_events)}招，以上不裁切展示全部已提交事实；可用 "
                f"/对战记录 {match['battle_id']} {side_events[0]['round']} 复核。"
            )
    all_done = all(side["turn"].get("done", False) for side in count_sides)
    for index, side in enumerate(display_sides):
        snap, turn = side["snapshot"], side["turn"]
        turn.setdefault("ready", False)
        if definition_version >= 19 and turn.get("xixi_delayed_hextech"):
            delayed_panels, delayed_wheels = _v19_interaction_projection(
                {"xixi": tuple({"side": index, "delayed_hextech": fact}
                               for fact in turn["xixi_delayed_hextech"])},
                [player["snapshot"]["player_name"] for player in display_sides],
            )
            panels.extend(delayed_panels)
            wheel_cards.extend(delayed_wheels)
        if match["status"] == "pending" and snap.get("coupon_preview"):
            panels.append(
                Panel(
                    f"{snap['player_name']} · 已选成就券",
                    tuple(Line(c["name"], f"库存{c['quantity']}张", c["effect"]) for c in snap["coupon_preview"]),
                    "等待应战，不扣券；接受后只制作入场外观，不改变出招与胜利权重。",
                )
            )
        if snap.get("achievement_entry"):
            coupon = snap["achievement_entry"]
            panels.append(
                Panel(
                    f"{snap['player_name']} · 原创入场海报",
                    (
                        Line(
                            "今天的主角，先站稳再说！",
                            f"{snap['name']}将训练手账翻到空白的一页：这场比划，由我们写下。",
                            f"{coupon['name']} · 剩余{coupon['remaining']}张 · 仅外观，初始胜利权重仍为5",
                        ),
                    ),
                )
            )
        raw = turn["raw"]
        count = (
            "等待 /出招数"
            if raw is None
            else _count_facts(turn, label="抽中")
        )
        tool = snap.get("tool_id", "")
        tool_note = (
            "无器具"
            if not tool
            else TOOLS_BY_ID[tool].name + (" · 已触发" if side["tool_used"] else " · 待触发/终局退回")
        )
        mechanic_notes = []
        if side.get("black_flash_stacks"):
            mechanic_notes.append(f"黑闪领悟+{weight_label(side['black_flash_stacks'])}")
        if side.get("purple_weight_steps"):
                mechanic_notes.append(
                    f"茈盘+{_scaled_weight(side['purple_weight_steps'], DYNAMIC_DRAW_STEP_SCALE)}"
                )
        if mechanic_notes:
            tool_note += " · " + " · ".join(mechanic_notes)
        if turn["done"]:
            ready = "本回合已结算" if round_result and all_done else "已出完，等待对方"
        else:
            ready = "尚未出完"
        if definition_version >= 3:
            if round_result and round_result.get("carryover"):
                carry = round_result["carryover"][index]
                base = 0 if Fraction(carry["round_start_weight"]) == 0 else 5
                inherited = Fraction(carry["round_start_weight"]) - base
                shown_gain = (
                    Fraction(draw_sides[index]["weight"]) - Fraction(carry["round_start_weight"])
                    if entropy else carry["round_gain"]
                )
                weight_breakdown = (
                    f"基础{base} + 历史折半继承{weight_label(inherited)} + "
                    f"本回合净增{weight_label(shown_gain)}"
                )
                next_weight = (
                    "整场已结束，本回合权重不再迁移"
                    if carry.get("next_round_weight") is None
                    else (
                        f"本回合净增按50%向上取整保留{weight_label(carry['retained_gain'])}；"
                        f"下回合起始{weight_label(carry['next_round_weight'])}"
                    )
                )
                if definition_version >= 26 and turn.get("luoli_temporary_delta"):
                    weight_breakdown += f" · 临时{_signed_weight(turn['luoli_temporary_delta'])}，不继承"
                if entropy:
                    weight_breakdown += "；本轮按熵护前权重抽胜负"
                    next_weight = f"熵护后累计{weight_label(side['weight'])}；" + next_weight
            else:
                start = Fraction(side.get("round_start_weight", side["weight"]))
                base = 0 if start == 0 else 5
                inherited = start - base
                current = Fraction(side["weight"]) - start
                weight_breakdown = (
                    f"基础{base} + 历史折半继承{weight_label(inherited)} + 本回合净增{weight_label(current)}"
                )
                next_weight = "回合结算后，仅本回合净增的50%向上取整迁移"
        else:
            weight_breakdown = "旧规则：跨回合完整保留累计权重"
            next_weight = ""
        form = form_track = mechanic_summary = ""
        if snap.get("fighter_id") == "march-seven":
            form, form_track, mechanic_summary = _march_state_projection(
                side, round_number=round_result["round"] if round_result else state["round"],
            )
        elif definition_version >= 26 and snap.get("fighter_id") == "gojo":
            form = "苍赫合流"
            if side.get("gojo_fusion"):
                form_track = "已就绪 · 茈 +32，获胜加重伤势"
            elif side.get("gojo_color"):
                form_track = f"已蓄{side['gojo_color']} · 至第{side['gojo_color_until']}轮末"
            else:
                form_track = "苍与赫各命中一次即可合流"
        elif snap.get("fighter_id") == "juejue":
            form, form_track, mechanic_summary = _juejue_state_projection(side)
        elif snap.get("fighter_id") == "daniya":
            form, form_track, mechanic_summary = _daniya_state_projection(side, settled=bool(round_result))
            if definition_version >= 29 and round_result and state["status"] == "active":
                form = "下轮" + form
        elif snap.get("fighter_id") == "xixi":
            form, form_track, mechanic_summary = _xixi_state_projection(
                side, round_number=round_result["round"] if round_result else state["round"],
            )
        elif snap.get("fighter_id") == "asamu":
            form, form_track, mechanic_summary = _asamu_state_projection(side)
        elif snap.get("fighter_id") == "yilu":
            form, form_track, mechanic_summary = _yilu_state_projection(side)
        elif snap.get("fighter_id") == "firefly":
            form, form_track, mechanic_summary = _firefly_state_projection(side)
        elif snap.get("fighter_id") == "luoli":
            form = "黄瓜与账单"
            form_track = f"黄瓜{side.get('luoli_cucumbers', 0)} · 账单{side.get('luoli_bills', 0)}"
            mechanic_summary = " · ".join(filter(None, (
                ("睡醒后首个有效数值招临时 +12" if definition_version >= 26
                 else "睡觉增益：本回合获取与生成数量×2") if turn.get("luoli_sleep_bonus") else "",
                ("每批资源仅在获得当回合及下一回合有效，新资源不刷新旧期限"
                 if definition_version >= 25 else "通常每回合结束清除最多5根黄瓜、5张账单"),
            )))
        elif snap.get("fighter_id") == "miumiu" and state["version"] >= 17:
            form = "流形与润化"
            form_track = f"润化{side.get('miumiu_humidity', 0)}层 · 本场持续保留"
            mechanic_summary = "观测与拟态只复制数值；润化用于恢复、重构与领域爆发。"
            if turn.get("miumiu_rebuild_bonus"):
                mechanic_summary += f"本回合每次数值招式+{turn['miumiu_rebuild_bonus']}。"
        elif snap.get("fighter_id") == "miumiu":
            form = "\u2800模式" if side.get("miumiu_mode") else "流形"
            form_track = "记录与适应"
            mechanic_summary = (
                "正在使用映照的招式盘；"
                + ("力竭保护尚未使用" if side.get("miumiu_exhaust_guard") else "力竭保护已用尽")
                if side.get("miumiu_mode") else "以双方共同基础预演为比较依据，不受出招先后影响。"
            )
        if "march" in side and snap.get("fighter_id") != "march-seven":
            _copy_form, copy_track, copy_summary = _march_state_projection(
                side, round_number=round_result["round"] if round_result else state["round"],
            )
            mechanic_summary = " · ".join(filter(None, (mechanic_summary, copy_track, copy_summary)))
        if round_result and definition_version >= 26:
            for transition in round_result.get("daniya_transitions", ()):
                if transition["side"] == index:
                    mechanic_summary = " · ".join(filter(None, (mechanic_summary, transition["text"])))
            if turn.get("combo_bonus"):
                mechanic_summary = " · ".join(filter(None, (mechanic_summary, f"连招结算额外 +{turn['combo_bonus']}")))
        if definition_version >= 22:
            power = _balance_summary(side["balance_profile"], elite=(
                side.get("daniya_form") == BLACK_HOLE or side.get("xixi_form") == XIXI_FORM_EMPEROR
            ))
            mechanic_summary = " · ".join(filter(None, (mechanic_summary, power)))
        resource_summary = _luoli_resources(side, version=definition_version)
        if resource_summary:
            mechanic_summary = " · ".join(filter(None, (mechanic_summary, resource_summary)))
        world_notes = []
        if turn.get("daniya_world_effects_disabled"):
            world_notes.append("发龙图：本回合全部招式与领域效果失效")
        if turn.get("daniya_world_forced_move_ids"):
            forced_form = _fighter_form_name(
                "daniya",
                str(turn.get("daniya_world_forced_form") or DANIYA_FORM_STAGING),
            )
            world_notes.append(f"114514：本回合强制改抽{forced_form}达妮娅招式盘")
        if world_notes:
            mechanic_summary = " · ".join(
                part for part in (mechanic_summary, *world_notes) if part
            )
        cards.append(
            FighterCard(
                player_name=snap["player_name"],
                pig_name=snap["name"],
                short_code=snap["short_code"],
                level=snap["level"],
                weight=weight_label(draw_sides[index]["weight"]),
                chance=_percent(draw_sides[index]["weight"], total),
                count=count,
                injury="重伤 · 数值招式-1" if side["heavy"] else "正常出招盘",
                risk=(
                    "固定伤势盘"
                    if side.get("daniya_form") == BLACK_HOLE or side.get("xixi_form") == XIXI_FORM_EMPEROR
                    else ("初始风险", "轻伤风险", "重伤风险")[side["risk"]]
                ),
                core=weight_label(side["core"]),
                debt=f"下回合待扣{weight_label(side['next_debt'])}招",
                pending="已出完" if turn["done"] else f"待连抽{weight_label(turn['pending'])}次",
                tool=tool_note,
                ready=ready,
                form=form,
                form_track=form_track,
                mechanic_summary=mechanic_summary,
                weight_breakdown=weight_breakdown,
                next_weight=next_weight,
                count_wheel=count_cards[index],
                move_wheel=move_cards[index],
                action_lines=action_lines[index],
                action_note=action_notes[index],
            )
        )
    if round_result:
        winner = display_sides[round_result["winner"]]["snapshot"]["player_name"]
        loser = display_sides[round_result["loser"]]["snapshot"]["player_name"]
        interactions = round_result.get("interactions", {})
        if definition_version >= 4:
            _required(
                interactions,
                (
                    "domain",
                    "adjustments",
                    "future_simulations",
                    "sand_bodies",
                    "zeroes",
                    "round_reductions",
                    "cross_effects",
                ),
                "v4回合交互",
            )
        loser_fighter = display_sides[round_result["loser"]]["snapshot"]["fighter_id"]
        fixed_injury = bool(round_result.get("injury_modifiers", {}).get("fixed"))
        injury_scale = (
            sum(Fraction(weight) for _key, weight in round_result["injury_wheel"]) / 100
            if fixed_injury else INJURY_WEIGHT_SCALE * (
                round_result.get("injury_modifiers", {}).get("weight_scale", 1) if definition_version >= 26 else 1
            )
        )
        def injury_name(key):
            return XIXI_CORE_NAME if key == "core" and loser_fighter == "xixi" else INJURY_NAMES[key]
        if not round_result.get("injury_skip_reason"):
            wheel_cards.append(
                wheel_card(
                    "injury", loser + " · 伤势盘落点",
                    tuple((injury_name(key), _scaled_weight(weight, injury_scale))
                          for key, weight in round_result["injury_wheel"]),
                    injury_name(round_result["injury"]),
                    "固定概率，不受其他伤势效果影响。" if fixed_injury
                    else "扇区按本轮抽取时的风险权重绘制；标记是已经保存的结果。",
                )
            )
        domain = interactions.get("domain")
        if domain:
            names = [side["snapshot"]["player_name"] for side in display_sides]
            if definition_version >= 4:
                _required(
                    domain,
                    (
                        "mode",
                        "wheel",
                        "weight_scale",
                        "strengths",
                        "outcome",
                        "winner",
                        "hit_side",
                        "domain_counts",
                        "domain_ids",
                        "dual_juejue",
                        "boost_side",
                        "boosted_ordinal",
                        "boosted_ordinals",
                        "bonus_gain",
                        "effects",
                        "auto_mimic",
                        "nullified_side",
                        "cross_debuff_suppressed",
                    ),
                    "v4领域结算",
                )
            labels = {
                "side-0": names[0] + "领域胜",
                "side-1": names[1] + "领域胜",
                "tie": "领域平手",
                "hit": "领域命中",
                "simple-domain": "简易领域免疫",
            }
            scale = int(domain.get("weight_scale") or 1)
            domain_options = tuple((labels[key], _scaled_weight(weight, scale)) for key, weight in domain["wheel"])
            wheel_cards.insert(
                0,
                wheel_card(
                    "domain",
                    "领域战判定" if domain["mode"] == "clash" else "领域命中判定",
                    domain_options,
                    labels[domain["outcome"]],
                    "同回合多次领域只判定一次；图中显示换算后的领域权重，落点是已提交事实。",
                ),
            )
            effect = domain.get("effect")
            if definition_version >= 29:
                daniya_effects = (
                    fact["text"] for fact in interactions.get("daniya_v19", ()) if fact.get("kind") == "daniya-domain"
                )
                effect = "，".join(filter(None, (effect, *daniya_effects)))
            domain_lines = [
                Line("判定结果", labels[domain["outcome"]], effect or "没有追加领域效果"),
                Line(
                    "领域次数",
                    f"{names[0]} ×{domain['domain_counts'][0]} / {names[1]} ×{domain['domain_counts'][1]}",
                    "每方即使多次展开，本回合仍只判一次。",
                ),
            ]
            if domain["mode"] == "clash" and definition_version >= 4:
                tie_weight = next(weight for key, weight in domain["wheel"] if key == "tie")
                domain_lines.append(
                    Line(
                        "领域战权重",
                        f"{names[0]} {_scaled_weight(domain['strengths'][0], scale)} / "
                        f"{names[1]} {_scaled_weight(domain['strengths'][1], scale)} / "
                        f"平手 {_scaled_weight(tie_weight, scale)}",
                        "宿傩、普通领域、撅撅猪单领域与双领域均按各自已发布权重进入同一轮盘。",
                    )
                )
            if domain.get("boost_side") in (0, 1) and domain.get("bonus_gain"):
                ordinals = tuple(int(item) for item in domain.get("boosted_ordinals", ()))
                target = (
                    "第" + "、".join(str(item) for item in ordinals) + "招"
                    if ordinals
                    else f"第{domain['boosted_ordinal']}招"
                )
                solo_hit_boost = domain.get("mode") == "solo"
                domain_lines.append(
                    Line(
                        "领域命中加倍" if solo_hit_boost else "领域胜方加倍",
                        f"{names[int(domain['boost_side'])]} {target}合计额外 "
                        f"+{weight_label(domain['bonus_gain'])}",
                        (
                            "任意战斗猪单方领域命中后，只把一份仍有效领域胜率翻倍。"
                            if solo_hit_boost
                            else "普通领域只翻倍一份；撅撅猪两个不同领域同回合齐出且胜出时，两份相加后一起翻倍。"
                        ),
                    )
                )
            dual = [names[index] for index, active in enumerate(domain.get("dual_juejue", ())) if active]
            if dual:
                domain_lines.append(
                    Line(
                        "双领域共鸣",
                        "、".join(dual),
                        "荒时之沙与乱序数虚时空同时成立；胜出后对方本回合数值招式失效。",
                    )
                )
            if domain.get("nullified_side") in (0, 1):
                domain_lines.append(
                    Line(
                        "时空静止目标",
                        names[int(domain["nullified_side"])],
                        "只令本回合数值贡献失效，不倒流已经发生的抽数与功能。",
                    )
                )
            if domain.get("auto_mimic") is not None:
                auto = domain["auto_mimic"]
                domain_lines.append(
                    Line(
                        "乱序数虚时空 · 自动模仿",
                        _mimic_fact(auto, label="领域自动模仿"),
                        (
                            f"本次自身增加{weight_label(auto.get('gain', 0))}；"
                            f"对手减权请求{weight_label(auto.get('opponent_reduction', 0))}"
                        ),
                    )
                )
            for effect in domain.get("effects", ()):
                domain_lines.append(Line("领域追加效果", str(effect), "已在回合状态中提交"))
            if domain.get("cross_debuff_suppressed"):
                domain_lines.append(Line("时空保护", "跨回合负面效果已免疫", "领域自身的正面效果仍正常结算。"))
            panels.append(
                Panel(
                    "本回合领域判定",
                    tuple(domain_lines),
                    "领域败方（或平手双方）的领域数值归零；领域功能是否命中，以本卡已提交事实为准。",
                )
            )
        if definition_version >= 4:
            names = [side["snapshot"]["player_name"] for side in display_sides]
            panels.extend(_v4_interaction_panels(interactions, names))
        if definition_version >= 19:
            new_panels, hex_wheels = _v19_interaction_projection(interactions, names)
            panels.extend(new_panels)
            wheel_cards.extend(hex_wheels)
        modifiers = round_result.get("injury_modifiers")
        if modifiers and not fixed_injury:
            firefly_delta = Fraction(modifiers.get("firefly_current_delta_units", 0))
            if definition_version >= 26:
                lines = []
                if (delta := modifiers.get("gojo_fusion_delta_units")) and not round_result.get("injury_skip_reason"):
                    labels = " / ".join(
                        f"{injury_name(k)} {_signed_weight(Fraction(delta[k], INJURY_WEIGHT_SCALE))}"
                        for k in ("light", "heavy", "exhausted")
                    )
                    lines.append(Line("苍赫合流", labels, "只影响本轮，仍可减伤或抵挡。"))
                if (delta := modifiers.get("daniya_v29")) and not round_result.get("injury_skip_reason"):
                    effects = []
                    if delta["staging"]:
                        effects.append("布景防护")
                    if delta["stars"]:
                        effects.append(f"星蚀 {delta['stars']} 层")
                    if delta["iron"]:
                        effects.append("铁核坍塌超新星")
                    changes = " / ".join(
                        f"{label} {_signed_weight(Fraction(delta[key], INJURY_WEIGHT_SCALE))}"
                        for label, key in (("轻伤", "light_units"), ("重伤", "heavy_units"), ("力竭", "exhaust_units"))
                        if delta[key]
                    )
                    lines.append(Line("达妮娅 · 伤势权重", changes or "加减相抵", " · ".join(effects)))
                if modifiers.get("misfortune_count"):
                    lines.append(Line("厄运传递", f"力竭权重 ×{modifiers['total_exhaust_multiplier']}"))
                if bonus := modifiers.get("daniya_current_delta_units"):
                    lines.append(Line("幻灭 · 计时的溃灭", f"力竭权重 +{_scaled_weight(bonus, INJURY_WEIGHT_SCALE)}",
                                      "只在本轮生效。"))
                if bonus := modifiers.get("permanent_exhaust_bonus_units"):
                    lines.append(Line("已累计力竭加权", f"+{_scaled_weight(bonus, INJURY_WEIGHT_SCALE)}"))
                if bonus := modifiers.get("firefly_collapse_bonus_units"):
                    lines.append(Line("溃败", f"力竭权重 +{_scaled_weight(bonus, INJURY_WEIGHT_SCALE)}"))
                if firefly_delta:
                    lines.append(Line("流萤本轮修正", _signed_weight(firefly_delta / INJURY_WEIGHT_SCALE)))
            else:
                lines = [
                    Line(
                        "力竭权重倍率",
                        f"×{modifiers.get('total_exhaust_multiplier', 1)}",
                        f"厄运传递×{modifiers.get('misfortune_count', 0)}；"
                        f"计时溃灭常驻{modifiers.get('daniya_passive_layers', 0)}层 / "
                        f"主动{modifiers.get('daniya_active_layers', 0)}层；"
                        f"每层×{modifiers.get('daniya_layer_multiplier', 1)}",
                    ),
                    Line(
                        "永久力竭加权",
                        f"+{_scaled_weight(modifiers.get('permanent_exhaust_bonus_units', 0), INJURY_WEIGHT_SCALE)}",
                        "达妮娅幻灭招式累积，直接加入本次伤势盘。",
                    ),
                    Line(
                        "溃败 / 本回合修正",
                        f"+{_scaled_weight(modifiers.get('firefly_collapse_bonus_units', 0), INJURY_WEIGHT_SCALE)} / "
                        f"{_signed_weight(firefly_delta / INJURY_WEIGHT_SCALE)}",
                        "溃败每层令力竭权重+0.1；流萤技能与焦土陨击的即时修正只作用于本回合。",
                    ),
                ]
            if lines:
                panels.append(Panel("本回合伤势修正", tuple(lines), "轮盘扇区已计入这些修正。"))
        panel_note = (
            f"整场结束，败者获得{loot_attempts}次额外战利品抓猪，全部归胜者。"
            if round_result["natural_end"]
            else (
                "本轮按结算权重抽胜负。黄瓜、账单和睡醒等临时修正不继承，常规净增折半向上取整。"
                if definition_version >= 26 and any(s["turn"].get("luoli_temporary_delta") for s in display_sides)
                else "本回合使用完整结算权重抽胜负；各自本回合净增的50%向上取整后迁移到下一回合。"
                if int(match.get("definition_version") or 1) >= 3
                else "旧规则累计胜利权重完整保留，双方继续下一回合。"
            )
        )
        if round_result.get("draw"):
            panel_note = "双方达成彩蛋后再战三回合均无人力竭，本场平局；没有胜者战利品。"
        injury_label = injury_name(round_result["injury"])
        if round_result["injury"] == "injured":
            injury_label += " → " + injury_name(round_result["injury_effective"])
        if round_result.get("daniya_injury_guarded"):
            effective = str(round_result.get("injury_after_daniya_guard", round_result["injury"]))
            effective_label = "无伤" if effective == "none" else INJURY_NAMES[effective]
            injury_label += f"（NMSL降为{effective_label}）"
        if round_result.get("injury_rewound"):
            injury_label += "（本轮已回溯）"
        injury_lines = [
            Line(
                loser + (" · 免抽伤势" if round_result.get("injury_skip_reason") else "的伤势盘"),
                ("回响·乐免抽伤势" if round_result["injury_skip_reason"] == "daniya-resonance-delight"
                 else str(round_result["injury_skip_reason"]))
                if round_result.get("injury_skip_reason") else injury_label,
                "本轮未进行伤势抽取，不会受伤、力竭或领悟核心。"
                if round_result.get("injury_skip_reason") else ("固定概率：" if fixed_injury else "抽取权重：")
                + " / ".join(
                    f"{injury_name(k)} {_scaled_weight(v, injury_scale)}{'%' if fixed_injury else ''}"
                    for k, v in round_result["injury_wheel"]
                ),
            )
        ]
        if round_result.get("forced_injury_suppressed"):
            injury_lines.append(Line(
                "固定伤势盘保护", "本轮仍按固定概率抽取", "强制落败已生效，强制力竭未覆盖固定伤势盘。",
            ))
        guard = round_result.get("daniya_particle_guard")
        if guard and definition_version >= 29:
            form_id = round_result["before"][round_result["loser"]]["daniya_form"]
            injury_lines.append(Line(f"{_fighter_form_name('daniya', form_id)}抵伤", guard["text"]))
        elif guard and definition_version >= 26:
            result_note = f"剩余 {guard['particles_remaining']} 粒子"
            if guard["layers"]:
                result_note = (
                    f"{injury_name(round_result['injury'])} → {injury_name(round_result['injury_effective'])}"
                    f" · {result_note}"
                )
            injury_lines.append(Line("布景抵伤", guard["text"], result_note))
        elif guard:
            injury_lines.append(Line(
                "虚质粒子抵伤", f"降低{guard['layers']}级，剩余{weight_label(guard['particles_remaining'])}粒子",
                "本轮抵伤事实已保存，消耗后永久敌减权仍保留。",
            ))
            if guard.get("exhaust_guard"):
                injury_lines.append(Line("整场唯一救命", "消耗5点粒子抵消力竭",
                                         "原粒子救命已用尽；熵变护独立结算。" if definition_version >= 23
                                         else "本场机会已用尽；后续力竭不能由粒子或幻灭贷款抵消。"))
            elif guard.get("exhaust_blocked"):
                reason = "本场救命机会已用尽" if guard["exhaust_blocked"] == "already-used" else "不足5点粒子"
                injury_lines.append(Line("力竭抵消未触发", reason, "幻灭贷款不能绕过限制。"))
        delight = round_result.get("daniya_delight_guard")
        if delight:
            injury_lines.append(Line("共鸣回响·乐", "免伤判定成功" if delight["hit"] else "免伤判定未触发",
                                     "判定成功不抽伤势盘；未触发时继续原伤势结算。"))
        entropy = round_result.get("daniya_entropy_guard")
        if entropy:
            outcome = entropy["comparison"]
            value = (
                f"免力竭，新增胜权+{weight_label(entropy['gain'])}" if outcome == "higher"
                else "免力竭，双方累计胜权交换" if outcome == "lower" else "免力竭，双方胜权相等保持"
            )
            injury_lines.append(Line("共鸣回响·熵变强化", value,
                                     "独立的一次保护已消耗，本轮胜负不重新抽取。"))
            for index, member in enumerate(display_sides):
                injury_lines.append(Line(
                    member["snapshot"]["player_name"] + " · 熵护前后胜权",
                    f"{weight_label(draw_sides[index]['weight'])} → {weight_label(member['weight'])}",
                    "前值用于本轮胜负抽取，后值参与下一回合继承。",
                ))
        if round_result.get("miumiu_exhaust_guarded"):
            injury_lines.append(Line(loser + " · 水镜庇护", "免疫本次力竭", "保护已消耗，原有伤势风险不变。"))
        if round_result.get("injury_rewound"):
            injury_lines.append(
                Line(
                    loser + " · 时之沙·回溯",
                    "撤销本轮新伤势",
                    "只撤销本轮新抽到的轻伤或重伤；没有清除历史风险，也不能挽救力竭。",
                )
            )
        if round_result.get("daniya_injury_guarded"):
            injury_lines.append(
                Line(
                    loser + " · 世界·NMSL",
                    "伤势结果降低一级",
                    "轻伤化解、重伤降为轻伤、力竭倒下降为重伤；掌握核心保持原结果。",
                )
            )
        panels.append(
            Panel(
                f"第{round_result['round']}回合 · {winner}胜",
                tuple(injury_lines),
                panel_note,
            )
        )
    remaining = max(0, (match["expires_ms"] - now_ms + 999) // 1000)
    if match["status"] == "pending":
        hints = (
            "受邀者：/比划比划 接受 或 /比划比划 拒绝；邀请者：/比划比划 取消。",
            f"接受后才扣今日各自角色额度并锁定猪猪；自然力竭败者的{loot_attempts}只战利品归胜者。",
        )
        banner = (
            banner or f"{display_sides[1]['snapshot']['player_name']}，请在{remaining}秒内应战。尚未消耗额度或器具。"
        )
        if display_sides[0]["snapshot"].get("temporary"):
            hints += ("临时选空闲非收藏猪，常驻优先，再看强化等级。不改设置，不用器具或券。",)
    elif state["status"] == "active":
        if all(side["turn"].get("done", False) for side in state["sides"]):
            hints = (
                "该对局从旧确认流程恢复：任一参战者再输入一次 /出招，即按已保存招式结算本回合。",
                f"{remaining}秒内需推进；不会重新抽取已经保存的出招数或招式。",
            )
        else:
            hints = (
                f"第{state['round']}回合：双方各自 /出招数 → /出招；第二位完成出招时自动结算。长连锁可继续 /出招。",
                f"{remaining}秒内需有有效推进，查询和重复消息不延长；超时或认输不发战利品。",
            )
    elif state["status"] == "completed" and state.get("draw"):
        banner = "彩蛋平局！双方进入黑洞或西西天帝后，再战三回合仍无人力竭。"
        hints = ("本场不发胜者战利品；/对战记录 查看完整过程。",
                 "双方猪猪占用已解除，未触发的器具退回；已使用的对战额度保留。")
    elif state["status"] == "completed":
        winner = display_sides[state["winner"]]["snapshot"]["player_name"]
        loser = display_sides[1 - state["winner"]]["snapshot"]["player_name"]
        banner = banner or (
            f"{winner} 获胜！{loser} 力竭倒下，获得{loot_attempts}次额外战利品抓猪，"
            f"抓到的猪全部归 {winner}。"
        )
        hints = (
            "/战利品抓猪 领取自然力竭败者专属次数；/对战记录 查看完整过程。",
            "未触发器具退回；本场临时核心、伤势、贷款全部结束，不修改普通抓猪加成。",
        )
    else:
        hints = (
            "本场没有自然力竭胜负，不发放战利品；/对战记录 查看过程。",
            "未触发器具退回，解除本场猪猪占用。",
        )
    dual = state.get("dual_elite")
    if dual:
        elapsed = max(0, (round_result["round"] if round_result else state["round"] - 1) - dual["started_round"])
        remaining_rounds = max(0, dual["limit"] - elapsed)
        panels.append(Panel("双彩蛋对决", (
            Line("额外回合", f"已完成{min(elapsed, 3)}/3，剩余{remaining_rounds}",
                 f"第{dual['started_round']}回合双方达成彩蛋；第{dual['deadline_round']}回合结束仍无人力竭则平局。"),
        ), "伤势仍按原固定盘抽取；先力竭者正常落败，倒计时不会因重启重置。"))
    if round_result and definition_version >= 24:
        march_panel = _march_round_panel(round_result, names)
        if march_panel is not None:
            panels.append(march_panel)
    status_label = "彩蛋平局" if state.get("draw") else STATUS_NAMES[state["status"]]
    return view(
        identity,
        title or status_label,
        banner=banner,
        pigs=tuple(pig_card(side["snapshot"]) for side in display_sides),
        fighters=tuple(cards),
        battle_id=match["battle_id"],
        round_label=(
            f"第{round_result['round'] if round_result else state['round']}回合 · {status_label}"
        ),
        win_percent=_percent(draw_sides[0]["weight"], total),
        panels=tuple(panels),
        hints=hints,
        wheels=tuple(wheel_cards),
        retention_mode=("half-round" if int(match.get("definition_version") or 1) >= 3 else "legacy-full"),
        settlement_complete=state["status"] not in {"pending", "active"},
        celebration=state["status"] == "completed"
        or (
            state["status"] == "active"
            and state["round"] == 1
            and any(s["snapshot"].get("tool_id") == "confetti" for s in display_sides)
        ),
    )


def _juejue_move_effect(move, level: int) -> str:
    numeric = f"胜利权重+{move.gain + level}；" if move.gain else ""
    effects = {
        "sand-sculpt": "荒时之沙抽取权重+0.1（领域后清除）；下一次加速/时延成功率+5个百分点",
        "sand-rewind": (
            "消除本回合一次加速失败产生的整笔下回合欠招；当前没有待消除失败时可先挂起；"
            "本回合若落败且新抽中轻伤或重伤，仍撤销本轮新伤势；不能挽救力竭或回溯旧风险"
        ),
        "sand-accelerate": "进入加速盘；成功后增加胜利权重、按档位追加抽取，并令自己下回合+1招",
        "sand-delay": "进入时延盘；成功后压低对方本回合权重、令自己下回合+1招，并影响对方下回合出招数",
        "sand-body": "对方本回合第一个仍有效的数值招式胜利权重减半（向下取整；同回合不叠）",
        "sand-seal": "纯数值招式",
        "switch-virtual": "即时切换至虚拟声，并从虚拟声轮盘再抽2次",
        "sand-domain": "主盘抽取权重1、单领域战权重2.5；单方领域命中或领域战获胜后，对方下回合-1招、自己下回合+1招",
        "virtual-realm": "再抽1次；下一次加速或时延判定必定成功",
        "future-simulation": "每次抽中都独立随机令对方本回合一个带胜利权重的招式无效",
        "realtime-compute": f"首次再抽1次并令两种领域抽取权重各+1；重复抽中改为胜利权重+{10 + level}并再抽2次",
        "virtual-mimic": (
            "大/小轮盘各50%；复制其他战斗猪可模仿招式的数值、一般功能与定向效果；"
            "复制领域不重开领域战，复制招式的追加抽数不递归"
        ),
        "make-real": f"第二次+{juejue_realization_gain(1) + level}，之后每次比上次多5点，整场累计",
        "louder": "首次进入本回合音乐状态，之后每招固定+5并再抽1次；重复抽中不叠层，改为再抽2次",
        "switch-sand": (
            "即时切换至时之沙并再抽1次；下一次荒时之沙+0.5抽取权重；"
            "下一次加速与下一次时延成功率各+5个百分点"
        ),
        "chaos-domain": (
            "主盘抽取权重1、单领域战权重2.5；单方领域命中或领域战获胜后"
            "自动虚拟模仿1次、下回合+1招，并保证下一次加速或时延成功"
        ),
    }
    try:
        return numeric + effects[move.move_id]
    except KeyError as exc:
        raise ValueError(f"撅撅猪轮盘存在未投影招式：{move.move_id}") from exc


def _juejue_wheels(identity: CommandIdentity, level: int) -> BattleView:
    definition = FIGHTERS_BY_ID["juejue"]
    forms = {form.form_id: form for form in definition.forms}
    if set(forms) != {JUEJUE_FORM_TIME, JUEJUE_FORM_VIRTUAL}:
        raise ValueError("撅撅猪正式目录必须且只能包含时之沙与虚拟声两张形态盘。")
    time_moves = fighter_form_moves("juejue", JUEJUE_FORM_TIME, BATTLE_VERSION, level=level)
    virtual_moves = fighter_form_moves("juejue", JUEJUE_FORM_VIRTUAL, BATTLE_VERSION, level=level)
    move_lines = tuple(
        Line(
            move.name if move.name.startswith(f"{_form_name(form_id)}·") else f"{_form_name(form_id)} · {move.name}",
            _juejue_move_effect(move, level),
            f"基础抽取权重{_scaled_weight(move.resolved_draw_weight_units, MOVE_WEIGHT_SCALE)}；"
            "切换后，尚未执行的追加抽取立即改用新形态盘。",
        )
        for form_id, form_moves in ((JUEJUE_FORM_TIME, time_moves), (JUEJUE_FORM_VIRTUAL, virtual_moves))
        for move in form_moves
    )
    acceleration_lines = tuple(
        Line(
            f"{tier.tier}档 · 基础成功率{tier.success_chance}%",
            f"成功+{tier.gain + level}、再抽{tier.extra_draws}次，并令自己下回合+1招",
            "失败无额外惩罚"
            if not tier.failure_debt
            else f"失败后自己下回合出招数-{tier.failure_debt}",
        )
        for tier in JUEJUE_ACCELERATION_TIERS_V28
    )
    delay_lines = tuple(
        Line(
            f"{tier.tier}档 · 基础成功率{tier.success_chance}%",
            f"成功自身+{tier.gain + level}、对方本回合-{tier.opponent_reduction}，自己下回合+1招",
            (
                f"成功后对方下回合-{tier.opponent_debt}招；" if tier.opponent_debt else ""
            )
            + (
                f"失败后对方下回合+{tier.failure_opponent_bonus}招"
                if tier.failure_opponent_bonus
                else "失败无额外结果"
            ),
        )
        for tier in JUEJUE_DELAY_TIERS
    )
    return view(
        identity,
        "撅撅猪 · 双形态战斗轮盘",
        banner=(
            f"展示强化+{level}的数值。入场以等概率固定一种形态；切换招式即时换盘，随后追加抽取使用新盘。"
        ),
        wheels=(
            wheel_card(
                "move",
                "撅撅猪 · 时之沙",
                tuple(
                    (move.name, _scaled_weight(move.resolved_draw_weight_units, MOVE_WEIGHT_SCALE))
                    for move in time_moves
                ),
                note="加速、时延的抽取权重各为1.5，其余各为1。塑型、实时演算和切回时之沙能提高领域的抽取权重。",
            ),
            wheel_card(
                "move",
                "撅撅猪 · 虚拟声",
                tuple(
                    (move.name, _scaled_weight(move.resolved_draw_weight_units, MOVE_WEIGHT_SCALE))
                    for move in virtual_moves
                ),
                note="八格基础抽取权重相同。虚拟模仿的大盘、小盘各占50%。",
            ),
            wheel_card(
                "subwheel",
                "时之沙 · 加速盘",
                tuple((f"{tier.tier}档", 1) for tier in JUEJUE_ACCELERATION_TIERS_V28),
                note="三档等权；先抽档位，再按已提交的最终成功率判定。",
            ),
            wheel_card(
                "subwheel",
                "时之沙 · 时延盘",
                tuple((f"{tier.tier}档", 1) for tier in JUEJUE_DELAY_TIERS),
                note="三档等权；失败结果同样会写入本回合事实并在图中展示。",
            ),
            wheel_card("count", "正常出招数", tuple((f"{number}招", weight) for number, weight in COUNT_WHEEL)),
            wheel_card(
                "count", "重伤出招数", tuple((f"{number}招", weight) for number, weight in HEAVY_COUNT_WHEEL)
            ),
            *(
                wheel_card(
                    "injury",
                    ("初始风险", "轻伤风险", "重伤风险")[i],
                    tuple(
                        (INJURY_NAMES[key], _scaled_weight(weight, INJURY_WEIGHT_SCALE))
                        for key, weight in options
                    ),
                    note="扇区面积为抽取权重占比；不是胜利概率。",
                )
                for i, options in enumerate(INJURY_WHEELS)
            ),
        ),
        panels=(
            Panel("回合起始形态被动", (
                Line("时之沙起始", "当轮出招数+1"),
                Line("虚拟声起始", "当轮每个有正收益的数值招随机+2至5",
                     "每招独立抽取；回合中切换形态不会改变本轮起始被动。"),
            )),
            Panel("双形态招式", move_lines, "已含强化等级。核心、个体及器具加成另计。"),
            Panel("加速盘", acceleration_lines, "塑型、切换与必定成功效果只影响下一次兼容判定。"),
            Panel("时延盘", delay_lines, "成功与失败都可能改变下一回合出招数；溢出欠招不跨两回合。"),
            Panel(
                "组合机制",
                (
                    Line(
                        "相对静止时间·零",
                        "本回合第一次加速+第一次时延均成功且档位和≥5时判定50%",
                        f"后续重复加速/时延不参与凑档；成功后自身固定+{JUEJUE_ZERO_GAIN_V28}，"
                        "对方本回合全部数值贡献无效。",
                    ),
                    Line(
                        "双领域",
                        "荒时之沙 + 乱序数虚时空",
                        "仅在双方都开领域且撅撅猪获胜时，两份仍有效领域数值相加再翻倍；模仿不参与翻倍。",
                    ),
                    Line(
                        "虚拟模仿",
                        "大盘≥20 / 小盘<20",
                        "按数值绝对值分盘；复制数值与一般效果，但抑制领域再入和复制招式的追加抽数。",
                    ),
                ),
                "组合技只结算一次；图中展示已提交的领域权重、模仿来源和最终落点。",
            ),
        ),
        hints=(
            "当前形态与完整切换轨迹会显示在参战猪猪下方；长连锁不省略事实。",
            "实时演算的领域权重加成和音乐状态都不重复叠加。",
            "回溯还能消除一笔加速失败产生的整笔欠招；不能取消力竭，也不降低历史风险。",
            "未来模拟每次抽中独立结算；虚拟模仿候选池随对战规则版本冻结。",
            "领域招式主盘基础抽取权重为1；领域战另算：普通3、宿傩4、撅撅猪单领域2.5、双领域5.5、平手3。",
        ),
    )


def _common_battle_wheels() -> tuple[BattleWheelCard, ...]:
    return (
        wheel_card("count", "正常出招数", tuple((f"{number}招", weight) for number, weight in COUNT_WHEEL)),
        wheel_card("count", "重伤出招数", tuple((f"{number}招", weight) for number, weight in HEAVY_COUNT_WHEEL)),
        *(
            wheel_card(
                "injury",
                ("初始风险", "轻伤风险", "重伤风险")[i],
                tuple((INJURY_NAMES[key], _scaled_weight(weight, INJURY_WEIGHT_SCALE)) for key, weight in options),
                note="扇区面积为抽取权重占比；不是胜利概率。",
            )
            for i, options in enumerate(INJURY_WHEELS)
        ),
    )


def _move_weight(move) -> int | float:
    return _scaled_weight(move.resolved_draw_weight_units, MOVE_WEIGHT_SCALE)


def _daniya_effect(move, level: int) -> str:
    if "daniya-v19" in move.tags:
        profile = configured_profile("daniya", 25, level)[0]
        particle = Fraction(521, 1000) * Fraction(profile["gain_bps"], 10000) * Fraction(profile["particle_bps"], 10000)
        description = move.description.replace("布景/幻灭每点0.521", f"布景/幻灭每点{weight_label(particle)}")
        if "daniya-v19-black-hole" in move.tags:
            return description
        factor = Fraction(profile["gain_bps"], 10000)
        gain = Fraction(move.resolved_gain_tenths, VICTORY_WEIGHT_SCALE) * factor
        reduction = Fraction(move.resolved_opponent_reduction_tenths, VICTORY_WEIGHT_SCALE) * factor
        actual = []
        if gain:
            actual.append(f"自身+{weight_label(gain)}")
            if level:
                actual.append(f"独立强化+{level}")
        if reduction:
            actual.append(f"敌方-{weight_label(reduction)}")
        return ("技能基础：" + description + ("当前本体校准后：" + "、".join(actual)
                + "；连携等效果另算，最终按回合取整。" if actual else ""))
    gain = Fraction(move.resolved_gain_tenths, VICTORY_WEIGHT_SCALE)
    enhanced = gain + level if gain > 0 else gain
    numeric = f"自身胜率{_signed_weight(enhanced)}" if gain else ""
    if move.resolved_opponent_reduction_tenths:
        numeric += f"、对方-{weight_label(Fraction(move.resolved_opponent_reduction_tenths, VICTORY_WEIGHT_SCALE))}"
    numeric = numeric.lstrip("、")
    return numeric


def _daniya_wheels_v25(identity: CommandIdentity, level: int) -> BattleView:
    """归档的第三形态和伤势轮盘，供历史战斗核对。"""
    forms = FIGHTERS_BY_ID["daniya"].forms
    profile = configured_profile("daniya", 25, level)[0]
    return view(
        identity, "达妮娅猪 · 三形态战斗轮盘",
        banner=(f"历史战斗盘 Battle25 · 强化+{level}。初始布景，蚀域命中转幻灭；"
                "前五回响集齐且熵变护已用，下一回合群星寂灭进入黑洞。"),
        wheels=(
            *(wheel_card("move", f"达妮娅猪 · {form.name}",
                          tuple((move.name, _move_weight(move)) for move in form.moves),
                          note="基础出现权重；实战战报保存当时的动态盘。") for form in forms),
            wheel_card("resonance", "共鸣回响 · 初始无放回抽取盘",
                       tuple((RESONANCE_NAMES[kind], _scaled_weight(weight, MOVE_WEIGHT_SCALE))
                             for kind, weight in RESONANCE_WHEEL),
                       note="怒/喜/乐/哀初始各22.5%，熵变10%；已抽者移除，余盘重新归一。群星寂灭不随机抽取。"),
            wheel_card("injury", "黑洞 · 固定伤势盘",
                       tuple((INJURY_NAMES[key], _scaled_weight(weight, 100))
                             for key, weight in FIXED_BLACK_HOLE_WHEEL),
                       note="82.3%无伤 / 12.49%受伤 / 5.21%力竭；受伤先轻伤、再重伤，概率始终固定。"),
            *_common_battle_wheels(),
        ),
        panels=(
            *(Panel(form.name + "招式", tuple(
                Line(move.name, _daniya_effect(move, level), f"基础抽取权重{_move_weight(move)}")
                for move in form.moves
            )) for form in forms),
            Panel("共鸣回响", (
                Line("资格", "招式资格1次＋蚀域命中1次换取一抽",
                     "余量保留，每回合最多一抽；当轮回响不受敌方招式或领域阻止。"),
                Line("怒 · 22.5%", "敌以后新正收益×0.9",
                     "贷款招和实际再抽所得招各30%数值无效；已发生的再抽和成长保留。"),
                Line("喜 · 22.5%", "本场从下一回合起，每回合出招数永久+1",
                     "本回合不补抽；这份额外招当轮数值受护。粒子抵伤阈值4/8/12，保护不延续到旧轮累计或再抽子招。"),
                Line("乐 · 22.5%", "原生每招基础粒子+1，落败25%免抽伤势",
                     "未触发再抽原伤势盘；黑洞仍使用固定伤势盘。"),
                Line("哀 · 22.5%", "自身新正收益×1.1，敌永久出招数-1"),
                Line("熵变强化 · 10%", "额外一次免力竭，独立于粒子护",
                     "使用后自己胜权高则基础+50，低则交换累计胜权；相等保持，本輪胜负不重抽。"),
                Line("群星寂灭 · 0%", "前五集齐且熵变已用，下一回合必定进入黑洞",
                     "本版唯一入口；原招式直达、粒子数和蚀域次数均不直接变黑洞。"),
            )),
            Panel("虚质粒子与伤势", (
                Line("新获粒子", "常态每招+0.5，回响·乐后+1；包括贷款和被无视的原生招式",
                     "布景/幻灭每点永久敌减权"
                     + weight_label(Fraction(521, 1000) * Fraction(profile["gain_bps"], 10000)
                                    * Fraction(profile["particle_bps"], 10000))
                     + "；黑洞每点0.823。消耗粒子不撤销减权。"),
                Line("布景/幻灭普通抵伤", "严格大于5/10/15点时，最多减少1/2/3层普通伤势",
                     "获得喜后阈值改为4/8/12；实际减少一层消耗一点，幻灭谎言只追加普通伤势降级。"),
                Line("力竭救命", "整场最多一次，必须消耗5点粒子",
                     "用尽或不足5点时此粒子护不触发；熵变护独立，贷款不能绕过。黑洞固定盘的力竭不可抵消。"),
                Line("进入黑洞", "已有伤势重置，粒子恢复到至少25点",
                     "粒子继续增长，每点使自身胜权与敌减权额外增加8%；25点为×3。"),
                Line("计时的溃灭", "黑洞中改为被动，敌力竭权重额外+当前回合数×5",
                     "此前永久累积保留；对方固定盘和免抽保护仍有效。"),
            )),
        ),
        hints=(f"旧对局按其保存的规则继续；此处展示新对局的Battle v{25}。",
               "原生粒子与形态成长不因数值无视回滚；复制招式不领取来源的粒子和形态资源。"),
    )


def _xixi_wheels(identity: CommandIdentity, level: int) -> BattleView:
    moves = fighter_moves("xixi", BATTLE_VERSION, level=level)
    return view(
        identity, "西西猪 · 西天帝战斗轮盘",
        banner=f"强化+{level}。先用 /战斗猪 形态 西天帝 选择路线；原型尚未开放，对局中不能换路线。",
        wheels=(
            wheel_card("move", "西天帝路线 · 基础九格盘", tuple((move.name, _move_weight(move)) for move in moves),
                       note="标记连招会增加超负荷权重；冷却装备暂时退出盘，成帝后永久退出。"),
            wheel_card("move", "海克斯 · 未获得的符文",
                       tuple((name, weight) for _key, name, _gain, weight in HEXTECH_SPECS),
                       note="每种仅一次；领域、核心、延迟奖励共用每回合最多1个；延迟资格不会丢失。"),
            wheel_card("injury", "西西天帝 · 固定伤势盘", (("无伤", 99), ("力竭倒下", 1)),
                       note="集齐四种海克斯后永久使用；其他招式不能修改概率。"),
            *_common_battle_wheels(),
        ),
        panels=(
            Panel("西天帝路线招式", tuple(Line(
                move.name, (f"胜率权重+{move.gain + level}。" if move.gain else "") + (
                    move.description if move.move_id != "xixi-attack" else ""
                ),
                f"基础抽取权重{_move_weight(move)}",
            ) for move in moves)),
            Panel("奥数专精与装备", (
                Line("胜权提升高出招数", "原出招权重×[1+min(200,胜权)/400×(出招数−1)]",
                     "胜权下限取0，上限按200计算；重伤盘仍只有1至4招。"),
                Line("出招数提升全轮胜权", "每多出1招，本轮每个招式+1.5，最终胜权取整",
                     "自动超负荷和追加出招参与统计；沙漏停止的次数不参与。"),
                Line("现实器", "整轮己方胜权与敌减权×1.3，敌方对应数值×0.7",
                     "覆盖已经出过的招式以及本轮后置收益。"),
                Line("装备冷却", "使用当轮及下一回合不能再抽到", "第r回合使用，第r+2回合恢复。"),
                Line(XIXI_CORE_NAME, "保留解除重伤和核心+1，并抽取一次海克斯", "免抽伤势时不会领悟核心。"),
            )),
            Panel("四种海克斯", (
                Line("海克斯额度", "每人每回合最多1个", "领域、核心与到期奖励共用；未兑现的延迟资格保留到后续回合。"),
                Line("物理转魔法", "全部招式永久+4"),
                Line("由心及物", "下一次败北免抽伤势", "保护消耗一次；不受伤、不力竭、不领悟核心。"),
                Line("歌莉娅巨人", "全部招式永久+6", "取得后敌方有效正收益累计未达到100时，败北免抽伤势。"),
                Line("回归基本功", "全部招式永久+7、出招数永久+1、轻伤/重伤/力竭权重减半",
                     "曲径折跃只成长超负荷，不进入领域战；简易领域成功率40%，每次使用3回合后抽海克斯。"),
                Line("西西天帝", f"集齐后全部招式+{EMPEROR_GAIN:,}",
                     "清除全部伤势；99%无伤/1%力竭固定盘；现实器与中亚沙漏永久退出抽取。"),
            )),
        ),
        hints=("连续法术涌动每次使整轮各招额外+3；标记只保留一层。",
               "曲径折跃每次永久超负荷+4；领域与双超负荷共享每轮最多一次下轮加招。"),
    )


def _firefly_wheels(identity: CommandIdentity, level: int) -> BattleView:
    moves = fighter_moves("firefly", BATTLE_VERSION, level=level)
    firefly_options = []
    sam_options = []
    lines = []
    for move in moves:
        base_units = move.resolved_draw_weight_units
        firefly_units = base_units - MOVE_WEIGHT_SCALE // 10 if "sam-skill" in move.tags else base_units
        firefly_options.append((move.name, max(1, firefly_units) / MOVE_WEIGHT_SCALE))
        sam_options.append((move.name, base_units / MOVE_WEIGHT_SCALE))
        points = []
        if move.gain:
            points.append(f"自己+{move.gain + level}")
        if move.opponent_reduction:
            points.append(f"对手-{move.opponent_reduction}")
        skill = ("、".join(points) + "。" if points else "") + move.description
        lines.append(
            Line(
                move.name,
                skill,
                f"基础抽取权重 {_move_weight(move)}",
            )
        )
    return view(
        identity,
        "栖夜流萤抱抱猪 · 双形态共鸣战斗盘",
        banner=f"强化+{level}。攒燃芯变身萨姆，首个有效萨姆攻击额外+8。延长形态不会重复触发。",
        wheels=(
            wheel_card(
                "move",
                "流萤形态 · 基础招式盘（0层燃芯）",
                tuple(firefly_options),
                note="流萤形态的萨姆招式基础出现权重-0.1；每层燃芯再为所有萨姆招式+0.1。",
            ),
            wheel_card(
                "move",
                "萨姆形态 · 基础招式盘（0层燃芯）",
                tuple(sam_options),
                note="萨姆形态抽到流萤技能时触发残梦回声，不退出萨姆形态。",
            ),
            *_common_battle_wheels(),
        ),
        panels=(
            Panel("流萤 / 萨姆招式", tuple(lines)),
            Panel(
                "双形态共鸣",
                (
                    Line("燃芯", "最多3层", "每层令萨姆技胜率权重+10、出现权重+0.1。点燃星海结算后清空。"),
                    Line("溃败", "最多3层",
                         "每层令萨姆技能额外+10。1/2/3层令对手力竭权重+0.08/+0.18/+0.35，半层取相邻两档中值。"),
                    Line("流萤 → 萨姆", "抽到萨姆技能立即切换", "萨姆形态持续2回合；流萤形态的该招基础出现权重-0.1。"),
                    Line("萨姆中的流萤技能", "残梦回声",
                         "保留萨姆形态且不获燃芯。飞萤之火选萨姆技+24，选流萤技按半效结算，溃败也减半。"),
                ),
                "飞萤之火自动择优并保存候选。领域结算后延长已有萨姆形态1回合，下回合对手溃败+1、自己+1招。",
            ),
        ),
        hints=(
            "领域命中或领域战获胜时，额外结算一份有效领域贡献，另追加焦土陨击+24。",
            "焦土陨击在对手满3层溃败时再使其胜率权重-30、本回合力竭权重+0.2。",
        ),
    )


def _march_wheels(identity: CommandIdentity, level: int) -> BattleView:
    from ..domain.trio_v26 import FIRST_COUNTER_BONUS

    moves = fighter_moves("march-seven", BATTLE_VERSION, level=level)
    total = sum(move.resolved_draw_weight_units for move in moves)
    categories = {"preservation": "存护", "hunt": "巡猎", "memory": "记忆"}
    lines = []
    for move in moves:
        category = next(label for tag, label in categories.items() if "march-" + tag in move.tags)
        value = f"胜率权重+{move.gain + level}。" if move.gain else ""
        lines.append(
            Line(
                move.name,
                value + move.description,
                f"{category} · 抽取权重 {_move_weight(move)} · 出现概率 "
                f"{100 * move.resolved_draw_weight_units / total:.0f}%",
            )
        )
    return view(
        identity,
        "三月七猪 · 统一战斗轮盘",
        banner=f"强化+{level}。存护、巡猎和记忆共用12格主盘，护盾、充能与忆质仅本场有效。",
        wheels=(
            wheel_card(
                "move",
                "三月七猪 · 12格主盘",
                tuple((move.name, _move_weight(move)) for move in moves),
                note="惊鸿与师承续抽仍使用此盘；派生行动不重新抽主盘。",
            ),
            *_common_battle_wheels(),
        ),
        panels=(
            Panel("主盘与技能点数", tuple(lines)),
            Panel(
                "开场与资源",
                (
                    Line("六相冰盾", "开场6 / 上限24", "新盾有效本轮及下一轮；爆发后预约下轮+6盾。"),
                    Line(
                        "剑术充能",
                        "开场1 / 上限10",
                        "每轮首次合法主盘+1；普通剑+1、首次合法反击+1、师承协同+1各自计数。",
                    ),
                    Line("忆质", "开场0 / 上限24", "跨轮保留；强化剑每满2个真实段数+1、最多4；普通援招后+2。"),
                ),
            ),
            Panel(
                "追加招式",
                (
                    Line(
                        "反击、协同、剑段与忆灵",
                        f"以下点数已计入强化+{level}",
                        "核心、重伤和器具按实战另计。强化不会增加盾量、充能或忆质。",
                    ),
                ),
            ),
            Panel(
                "少女的特权与纯洁",
                (
                    Line(
                        "盾抵消",
                        "每个合格普通敌攻最多8",
                        "按最终可抵消贡献实耗盾；不抵消领域追加、比例真伤、保护值、历史累计及派生。",
                    ),
                    Line(
                        "反击",
                        f"每轮最多2次，首次+{25 + level + FIRST_COUNTER_BONUS[level]}，第二次+{25 + level}",
                        "实际耗盾抵消攻击时触发，首反额外获得1充能。召唤消耗的护盾不触发反击。",
                    ),
                    Line(
                        "纯洁清控",
                        "每轮最多解除一笔普通来源票据",
                        "只解除尚待执行的普通冻结/敌向扣招；自身贷款、欠债、整场被动与回响不能解除。",
                    ),
                ),
            ),
            Panel(
                "师承、惊鸿与强化剑",
                (
                    Line(
                        "师承",
                        "本轮及随后2轮 / 每轮额外招最多1",
                        "开场+1与首次喝茶补抽合计一份；重复喝茶刷新。合法原生攻招触发一次协同，充能+1。",
                    ),
                    Line(
                        "协同跟剑",
                        f"胜率权重+{30 + level} / 每轮最多1次",
                        "攻招资格为弓矢、箭雨、普通剑、女侠、岁月及成功合法领域；派生不能触发师承。",
                    ),
                    Line(
                        "惊鸿",
                        "首次合法发生本轮再抽2招",
                        "每轮最多一份，重复仍得基础收益；与师承最多追加3个真实主盘招。",
                    ),
                    Line(
                        "一扑眉攒，二扑心",
                        f"7充能 / 每轮最多1次 / 每段+{20 + level}",
                        "普通3段起、60%逐段续击，最多6段；女侠5段起、80%续击，最多8段，实际释放消费一份加成。",
                    ),
                ),
            ),
            Panel(
                "长夜与至暗之谜",
                (
                    Line(
                        "白昼召唤",
                        "召唤/刷新3轮",
                        "优先付6盾换3忆质；盾不足则付最多3当前胜权且最低留1，实耗转忆质，取消数值不退成本。",
                    ),
                    Line(
                        "追忆，蹁跹，如雨",
                        f"自己+{30 + level}，每满4点忆质再+5",
                        "每轮普通援招最多1次，随后忆质+2。烛火额外+15，仅在实际援招时消耗。",
                    ),
                    Line(
                        "迷梦，流失，如露",
                        f"忆质≥16 / 自己+{40 + level}，每消耗1点忆质再+5",
                        "每轮爆发最多1次，长夜必须在场；援招前满足则替代，援招后达标可立即爆发；消耗全部忆质后消失，预约下轮6盾。",
                    ),
                    Line(
                        "至暗之谜",
                        "领域对抗基础3 / 两轮内下次爆发的基础点数增加25%",
                        "领域命中后召唤或刷新长夜，再结算一份有效领域贡献。爆发加成不放大强化点数。",
                    ),
                ),
            ),
            Panel(
                "记住这一刻",
                (
                    Line(
                        "留影",
                        "两类充能+1、忆质+1；三类额外6盾",
                        "每轮出招完成后判断一次。只统计自己的主盘招式，追加攻击与借用招式不计。",
                    ),
                    Line(
                        "结算顺序",
                        "主盘与续抽 → 公共取消/领域 → 留影 → 反击 → 协同 → 强化剑 → 忆灵",
                        "追加攻击不会再触发反击或师承。",
                    ),
                ),
            ),
        ),
        hints=("选择不同类别的招式可触发留影，帮助更快攒齐7点充能。",),
    )
