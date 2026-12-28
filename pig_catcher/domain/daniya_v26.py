"""Battle 26 达妮娅：布景蓄力与防守、幻灭两轮进攻、黑洞一次终结。"""

from __future__ import annotations

from copy import deepcopy
from functools import cache
from typing import TYPE_CHECKING

from .daniya_catalog import BLACK_HOLE

if TYPE_CHECKING:
    from .battle_catalog import Move

STAGING = "staging"
ATTACK = "disillusion"
PARTICLE_CAP = 6
ROUND_CAP = 3
FINISH_COST = 3
FINISH_GAIN = 25
ENTROPY_GAIN = 15


@cache
def moves_for(form_id: str, level: int = 0) -> tuple[Move, ...]:
    """保持旧版招式编号和星体抽取比重，去除隐式倍率与旧形态标签。"""
    from .battle_catalog import Move

    if not 0 <= level <= 5:
        raise ValueError("达妮娅强化等级应在0到5之间")

    def move(suffix, name, points, text="", *, loss=0, weight=10000):
        gain = points[level] if points else 0
        prefix = {STAGING: "布景", ATTACK: "幻灭", BLACK_HOLE: "黑洞"}[form_id]
        name = "世界·上班" if suffix == "world-work" else f"{prefix}·{name}"
        description = f"自身胜率+{gain}。" if gain else ""
        if loss:
            description += f"对方胜率-{loss}。"
        return Move(
            f"daniya-{form_id}-{suffix}",
            f"达妮娅-{name}",
            gain=gain,
            opponent_reduction=loss,
            tags=("daniya-v26", "domain") if suffix == "domain" else ("daniya-v26",),
            draw_weight_units=weight,
            description=description + text,
        )

    if form_id == STAGING:
        return (
            move(
                "curtain",
                "帷幕终景",
                (56, 56, 57, 57, 58, 58),
                "布景每招获得1粒子，每轮最多3，最多保留6。",
                weight=9000,
            ),
            move("knock", "久疏问候！", (70, 70, 71, 71, 72, 72), "回合结束时攒满6粒子，下轮进入幻灭。", weight=9000),
            move("flawless", "天衣无缝", (49, 49, 50, 50, 51, 51), "本轮普通抵伤只耗1粒子，不叠加。", weight=8000),
            move("lie", "未竟的谎言", 0, "本轮抵挡一次轻伤或重伤，优先于粒子，不抵挡力竭。", weight=9000),
            move("timer", "计时的溃灭", (80, 80, 81, 81, 82, 82), "下一次领域争夺权重+0.5，不叠加。", weight=9000),
            move("domain", "蚀域", (61, 61, 62, 62, 63, 63), "命中后下轮进入幻灭，本轮仍可使用布景防护。"),
            move("world-work", "", 0, "额外获得1粒子，仍受每轮3、总量6的限制。", weight=5000),
            move(
                "collapse",
                "拟态坍塌",
                (52, 52, 53, 53, 54, 54),
                "获得1次回响资格，配对蚀域命中后抽取回响。",
                weight=9000,
            ),
        )
    if form_id == ATTACK:
        return (
            move("curtain", "帷幕终景", (120, 122, 125, 127, 130, 132), "幻灭持续两轮，不产粒子、不抵伤。"),
            move("knock", "轻叩门扉", (160, 163, 166, 170, 173, 176), "第二轮首个可用出招位改放黑洞终结技。"),
            move("flawless", "天衣无缝", (136, 139, 142, 144, 147, 150), loss=10, weight=6000),
            move("lie", "未竟的谎言", 0, "消耗1粒子，下次幻灭攻击+15，只存一份。", weight=8000),
            move(
                "timer",
                "计时的溃灭",
                (178, 182, 185, 189, 192, 196),
                "消耗1粒子，对方本轮力竭权重+1，每轮限一次。",
                weight=4000,
            ),
            move(
                "domain",
                "蚀域",
                (142, 145, 148, 150, 153, 156),
                "命中使对方胜率-12，每轮一次，不延长幻灭。",
                weight=12000,
            ),
            move("world-work", "", (96, 98, 100, 102, 104, 106), "消耗1粒子，本招再+10。", weight=5000),
            move("collapse", "虚质崩坏", (122, 124, 127, 129, 132, 134), "获得1次回响资格，配对蚀域命中后抽取回响。"),
        )
    if form_id == BLACK_HOLE:
        return tuple(
            move(
                suffix,
                name,
                (205, 209, 213, 217, 221, 225),
                f"消耗最多3粒子，每点+{FINISH_GAIN}。幻灭第二轮限一次，结算后回布景。",
                weight=weight,
            )
            for suffix, name, weight in (
                ("red-supergiant", "红特超巨星", 40000),
                ("wolf-rayet", "沃尔夫拉叶星", 30000),
                ("iron-supernova", "铁核坍塌超新星", 20000),
                ("eternal-end", "深黯 终末 恒常", 10000),
            )
        )
    raise ValueError(f"未知达妮娅形态 {form_id}")


def ensure_player(player):
    if player["snapshot"]["fighter_id"] != "daniya":
        return
    player.setdefault("daniya_disillusion_rounds", 0)
    player.setdefault("daniya_finisher_entropy", False)
    player.setdefault("daniya_attack_ready", False)
    player["daniya_resonance_policy"] = "single-use"


def finisher_due(player):
    return (
        player["snapshot"]["fighter_id"] == "daniya"
        and player["daniya_form"] == ATTACK
        and player["daniya_disillusion_rounds"] == 1
        and not player["turn"].get("daniya_finisher_used")
    )


def _charge(player, amount):
    turn = player["turn"]
    generated = turn.get("daniya_charged", 0)
    added = min(ROUND_CAP - generated, PARTICLE_CAP - player["daniya_particles"], amount)
    player["daniya_particles"] += added
    player["daniya_particles_total"] += added
    turn["daniya_charged"] = generated + added
    return added


def _bonus(player, event, gain):
    player["weight"] += gain
    event["gain"] += gain
    event["total"] += gain


def local_event(player, event, *, version=26):
    if "daniya-v26" not in event.get("tags", ()) or event.get("effects_disabled"):
        return
    if player["snapshot"]["fighter_id"] != "daniya" or event.get("copy_context"):
        return
    from . import daniya_resonance

    turn = player["turn"]
    form = player["daniya_form"]
    finishing = event["move_id"].startswith("daniya-black-hole-")
    if finishing:
        if not finisher_due(player):
            return
    elif not event["move_id"].startswith(f"daniya-{form}-"):
        return
    suffix = event["move_id"].removeprefix(f"daniya-{form}-")
    event.update(
        daniya_v26=True, daniya_source_form=form, daniya_native=True, daniya_particle_before=player["daniya_particles"]
    )
    daniya_resonance.local_qualification(player, event)
    notes = []
    if version >= 29:
        from . import daniya_v29

    if form == STAGING:
        charge = daniya_v29.charge if version >= 29 else _charge
        added = charge(player, 2 if suffix == "world-work" else 1)
        event["daniya_particle_grant"] = {"added": added}
        if suffix == "flawless":
            turn["daniya_discount"] = True
            notes.append("本轮普通防护门槛降至1粒子" if version >= 29 else "本轮普通抵伤仅耗1粒子")
        elif suffix == "lie":
            turn["daniya_shield"] = "未竟的谎言"
            notes.append("本轮抵挡一次普通伤势")
        elif suffix == "timer":
            player["daniya_domain_clash_only_steps"] = 5
            notes.append("下一次领域争夺权重+0.5")
    else:
        if event["gain"] > 0 and player["daniya_attack_ready"]:
            player["daniya_attack_ready"] = False
            _bonus(player, event, 15)
            notes.append("谎言追击+15")
        if finishing:
            turn["daniya_finisher_used"] = True
            spent = min(FINISH_COST, int(player["daniya_particles"]))
            player["daniya_particles"] -= spent
            extra = spent * FINISH_GAIN
            if player["daniya_finisher_entropy"]:
                player["daniya_finisher_entropy"] = False
                extra += ENTROPY_GAIN
                notes.append(f"熵变+{ENTROPY_GAIN}")
            _bonus(player, event, extra)
            event["daniya_finisher"] = {"spent": spent, "extra": extra}
            notes.append(f"黑洞终结，消耗{spent}粒子+{spent * FINISH_GAIN}")
            if version >= 29:
                daniya_v29.black_hole(player, event, notes)
        elif player["daniya_particles"] >= 1:
            if version < 29 and suffix == "timer" and not turn.get("daniya_exhaust_charged"):
                player["daniya_particles"] -= 1
                turn["daniya_exhaust_charged"] = True
                event["daniya_exhaust_units"] = 10
                notes.append("对方本轮力竭权重+1")
            elif suffix == "world-work":
                player["daniya_particles"] -= 1
                _bonus(player, event, 10)
                notes.append("粒子强化+10")
            elif suffix == "lie" and not player["daniya_attack_ready"]:
                player["daniya_particles"] -= 1
                player["daniya_attack_ready"] = True
                notes.append("下一次幻灭攻击+15")
    event["daniya_particle_after"] = player["daniya_particles"]
    event["daniya_v26_note"] = "，".join(notes)


def domain_effects(state, domain):
    if not domain or domain.get("hit_side") not in (0, 1):
        return []
    side = domain["hit_side"]
    player = state["sides"][side]
    turn = player["turn"]
    if turn.get("daniya_domain_active"):
        return []
    hits = [
        e
        for e in turn["events"]
        if e.get("daniya_v26")
        and e["move_id"].endswith("-domain")
        and e.get("domain_eligible")
        and not e.get("effects_disabled")
    ]
    if not hits:
        return []
    player["daniya_domain_hits"] += len(hits)
    turn["daniya_domain_active"] = True
    if player["daniya_form"] == STAGING:
        text = "布景蚀域命中，下轮进入幻灭"
    else:
        hits[0]["opponent_reduction"] += 12
        hits[0]["balance"]["effective_reduction"] = hits[0]["opponent_reduction"]
        text = "幻灭蚀域命中，对方本轮胜率-12"
    return [{"side": side, "kind": "daniya-domain", "text": text}]


def reduce_injury(player, injury):
    if (
        player["snapshot"]["fighter_id"] != "daniya"
        or player["daniya_form"] != STAGING
        or injury not in {"light", "heavy", "exhausted"}
    ):
        return injury, None
    turn = player["turn"]
    if "daniya_guard_settlement" in turn:
        return turn["daniya_guard_settlement"]
    particles = player["daniya_particles"]
    used = player["daniya_exhaust_guard_used"]
    fact = {
        "layers": 0,
        "particle_cost": 0,
        "exhaust_guard": False,
        "exhaust_cost": 0,
        "exhaust_guard_used_before": used,
        "particles_remaining": particles,
    }
    after = injury
    if injury == "exhausted":
        if used or particles < 4:
            fact["exhaust_blocked"] = "already-used" if used else "insufficient-particles"
            fact["text"] = "整场救命已用尽" if used else "力竭抵挡需要4粒子"
        else:
            after = "heavy"
            player["daniya_particles"] -= 4
            player["daniya_exhaust_guard_used"] = True
            fact.update(exhaust_guard=True, exhaust_cost=4, layers=1, text="消耗4粒子，力竭降为重伤，本场仅一次")
    elif turn.get("daniya_shield"):
        after = "none"
        fact.update(layers=2 if injury == "heavy" else 1, text=f"{turn['daniya_shield']}抵挡普通伤势，未消耗粒子")
    else:
        cost = 1 if turn.get("daniya_discount") else 2
        if particles >= cost:
            player["daniya_particles"] -= cost
            after = "light" if injury == "heavy" else "none"
            fact.update(layers=1, particle_cost=cost, text=f"消耗{cost}粒子，普通伤势降低一级")
        else:
            fact["text"] = f"普通抵伤需要{cost}粒子"
    fact.update(
        particles_remaining=player["daniya_particles"], exhaust_guard_used_after=player["daniya_exhaust_guard_used"]
    )
    turn["daniya_guard_settlement"] = (after, fact)
    return after, fact


def finish_round(state):
    """只在伤势及抵伤结算之后切换，不能用幻灭状态结算布景回合或反之。"""
    transitions = []
    for side, player in enumerate(state["sides"]):
        if player["snapshot"]["fighter_id"] != "daniya":
            continue
        before = player["daniya_form"]
        if before == ATTACK:
            player["daniya_disillusion_rounds"] -= 1
            if player["daniya_disillusion_rounds"]:
                text = "下轮为幻灭最后一轮，首次原生出招发动黑洞"
            else:
                player.update(
                    daniya_form=STAGING, daniya_particles=0, daniya_attack_ready=False, daniya_finisher_entropy=False
                )
                text = "幻灭结束，余粒子清空，回到布景"
        elif player["turn"].get("daniya_domain_active") or player["daniya_particles"] >= PARTICLE_CAP:
            player.update(daniya_form=ATTACK, daniya_disillusion_rounds=2)
            player.pop("daniya_domain_clash_only_steps", None)
            text = "下轮进入幻灭，持续两轮"
        else:
            continue
        transitions.append(
            {
                "side": side,
                "before": before,
                "after": player["daniya_form"],
                "remaining": player["daniya_disillusion_rounds"],
                "text": text,
            }
        )
    return transitions


def draw_resonance(state, domain_hits, *, seed, choose):
    """沿用招式资格与领域命中配对。即时回响只用本轮，熵变只加强下一次终结。"""
    from .daniya_resonance import RESONANCE_NAMES, RESONANCE_WHEEL

    facts = []
    for side, player in enumerate(state["sides"]):
        if player["snapshot"]["fighter_id"] != "daniya":
            continue
        turn = player["turn"]
        if "daniya_resonance_draw_fact" in turn:
            facts.extend(deepcopy(turn["daniya_resonance_draw_fact"]))
            continue
        turn["daniya_resonance_draw_fact"] = []
        player["daniya_resonance_domain_tokens"] += domain_hits[side]
        collapses = player["daniya_resonance_collapse_tokens"]
        domains = player["daniya_resonance_domain_tokens"]
        source = next((e for e in turn["events"] if e.get("daniya_native") and e.get("gain", 0) > 0), None)
        staging = player["daniya_form"] == STAGING
        if not collapses or not domains or (not staging and not source):
            continue
        choices = {"joy", "delight"} if staging else {"anger", "sorrow"}
        if not player["daniya_finisher_entropy"] and player["daniya_disillusion_rounds"] != 1:
            choices.add("entropy")
        wheel = tuple((kind, weight) for kind, weight in RESONANCE_WHEEL if kind in choices)
        kind, roll = choose(seed, f"{state['round']}:{side}:daniya:resonance", wheel, version=state["version"])
        player["daniya_resonance_collapse_tokens"] -= 1
        player["daniya_resonance_domain_tokens"] -= 1
        if kind == "joy":
            turn.setdefault("daniya_shield", "回响·喜")
            text = "本轮可抵挡一次普通伤势"
        elif kind == "delight":
            turn["daniya_discount"] = True
            if state["version"] >= 29:
                from .daniya_v29 import charge

                added = charge(player, 1)
                text = f"获得{added}粒子，本轮普通防护门槛降至1粒子"
            else:
                added = _charge(player, 1)
                text = f"获得{added}粒子，本轮普通抵伤仅耗1粒子"
        elif kind == "entropy":
            player["daniya_finisher_entropy"] = True
            text = f"下一次黑洞终结额外+{ENTROPY_GAIN}"
        elif kind == "anger":
            _bonus(player, source, 10)
            source["balance"]["effective_gain"] = source["gain"]
            for following in turn["events"]:
                if following["ordinal"] > source["ordinal"]:
                    following["total"] += 10
            text = "本轮第一招有效攻击额外+10"
        else:
            source["opponent_reduction"] += 8
            source["balance"]["effective_reduction"] = source["opponent_reduction"]
            text = "本轮第一招有效攻击使对方额外-8"
        name = RESONANCE_NAMES[kind]
        fact = {
            "schema": 1,
            "side": side,
            "kind": kind,
            "name": name,
            "roll": roll,
            "wheel": [list(item) for item in wheel],
            "policy": "single-use",
            "collapse_before": collapses,
            "domain_before": domains,
            "collapse_remaining": collapses - 1,
            "domain_remaining": domains - 1,
            "text": f"回响·{name}，{text}",
        }
        turn["daniya_resonance_draw_fact"] = [deepcopy(fact)]
        facts.append(fact)
    return facts
