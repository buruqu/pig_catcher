"""达妮娅 29。布景积攒粒子，幻灭仅消耗库存。星蚀只影响这两轮的伤势盘。"""

from dataclasses import replace
from fractions import Fraction
from functools import cache

from .daniya_v26 import ATTACK, STAGING, _bonus

PARTICLE_CAP = 10
THRESHOLD = 8
ROUND_CAP = 5
PASSIVE = 2
ATTACK_GUARD_COST = 5
HIT_CAP = 4
STAGING_HEAVY_UNITS = 2
STAGING_EXHAUST_UNITS = 1
STAR_HEAVY_UNITS = 2
STAR_EXHAUST_UNITS = 1
IRON_HEAVY_UNITS = 5
IRON_EXHAUST_UNITS = 3

# 六档直接点数。未列招式沿用原点数。
POINTS = {
    "staging-curtain": (17, 18, 19, 20, 21, 22),
    "staging-knock": (24, 25, 26, 27, 28, 29),
    "staging-flawless": (14, 15, 16, 17, 18, 19),
    "staging-timer": (26, 27, 28, 29, 30, 31),
    "staging-domain": (14, 15, 16, 17, 18, 19),
    "staging-collapse": (15, 16, 17, 18, 19, 20),
    "disillusion-curtain": (110, 114, 118, 122, 126, 130),
    "disillusion-knock": (143, 147, 151, 155, 159, 163),
    "disillusion-flawless": (121, 125, 129, 133, 137, 141),
    "disillusion-timer": (145, 149, 153, 157, 161, 165),
    "disillusion-domain": (116, 120, 124, 128, 132, 136),
    "disillusion-world-work": (78, 82, 86, 90, 94, 98),
    "disillusion-collapse": (112, 116, 120, 124, 128, 132),
    "black-hole-red-supergiant": (158, 162, 166, 170, 174, 178),
    "black-hole-wolf-rayet": (158, 162, 166, 170, 174, 178),
    "black-hole-iron-supernova": (158, 162, 166, 170, 174, 178),
    "black-hole-eternal-end": (158, 162, 166, 170, 174, 178),
}
NOTES = {
    "staging-curtain": f"布景每轮先得{PASSIVE}粒子，每招再得1，本轮最多{ROUND_CAP}，总上限{PARTICLE_CAP}。",
    "staging-knock": f"轮末达到{THRESHOLD}粒子，下轮进入幻灭并多抽一招。",
    "staging-flawless": "本轮普通防护门槛降至1粒子，不消耗粒子，仍受冷却限制。",
    "staging-lie": "防护可用时抵挡一次轻伤或重伤，不消耗粒子。",
    "staging-world-work": f"本招获得2粒子，仍受每轮{ROUND_CAP}、总量{PARTICLE_CAP}的限制。",
    "disillusion-curtain": f"幻灭持续两轮，只消耗库存。花{ATTACK_GUARD_COST}粒子可抵挡一次普通伤势。",
    "disillusion-timer": "每轮首次生效额外施加1层星蚀。",
    "black-hole-red-supergiant": "再燃烧最多3粒子，每粒额外+12。",
    "black-hole-wolf-rayet": "按对方最强一招的有效增益削减其胜率，最多40。",
    "black-hole-iron-supernova": "胜出时本轮对方轻伤权重转移0.5至重伤、0.3至力竭。",
    "black-hole-eternal-end": "回到布景时以2粒子起步。",
}


@cache
def moves_for(form_id, level=0):
    from . import battle_v27

    moves = []
    for move in battle_v27.moves_for("daniya", form_id, level):
        key = move.move_id.removeprefix("daniya-")
        gain = POINTS[key][level] if key in POINTS else move.gain
        note = NOTES.get(key, move.description.removeprefix(f"自身胜率+{move.gain}。"))
        if key.startswith("black-hole-"):
            note = "消耗最多3粒子，每粒+25。" + note
        moves.append(replace(move, gain=gain, description=note))
    return tuple(moves)


def ensure_player(player):
    if player["snapshot"]["fighter_id"] == "daniya":
        player.setdefault("daniya_guard_cd", 0)
        player.setdefault("daniya_stars", 0)


def charge(player, amount):
    if player["daniya_form"] != STAGING:
        return 0
    turn = player["turn"]
    generated = turn.get("daniya_charged", 0)
    added = max(0, min(ROUND_CAP - generated, PARTICLE_CAP - player["daniya_particles"], amount))
    player["daniya_particles"] += added
    player["daniya_particles_total"] += added
    turn["daniya_charged"] = generated + added
    return added


def count_bonus(player, raw, debt):
    """返回补招数。幻灭第二轮没有补偿和保底。"""
    if player["daniya_form"] == STAGING:
        gained = charge(player, PASSIVE)
        extra = int(raw == 1 or debt > 0)
        note = f"布景获得{gained}粒子"
        if extra:
            note += "，补偿扣招+1" if debt else "，低抽补招+1"
    elif player["daniya_disillusion_rounds"] == 2:
        extra, note = 1, "进入幻灭，额外抽1招"
    else:
        return None
    player["turn"]["daniya_count_note"] = note
    return extra


def black_hole(player, event, notes):
    kind = event["move_id"].removeprefix("daniya-black-hole-")
    event["daniya_finisher"]["kind"] = kind
    if kind == "red-supergiant":
        fuel = min(3, player["daniya_particles"])
        player["daniya_particles"] -= fuel
        _bonus(player, event, fuel * 12)
        event["daniya_finisher"].update(fuel=fuel, burn_gain=fuel * 12)
        notes.append(f"再燃烧{fuel}粒子+{fuel * 12}")
    elif kind == "eternal-end":
        player["turn"]["daniya_eternal"] = True
        notes.append("回布景时以2粒子起步")


def apply_stars(player, event):
    if (
        not event.get("daniya_native")
        or event.get("daniya_source_form") != ATTACK
        or event.get("effects_disabled")
        or event.get("copy_context")
        or "daniya_stars_added" in event
    ):
        return
    turn = player["turn"]
    layers = 1
    if event["move_id"].endswith("-timer") and not turn.get("daniya_timer"):
        turn["daniya_timer"] = True
        layers += 1
    added = min(HIT_CAP - player["daniya_stars"], layers)
    player["daniya_stars"] += added
    event["daniya_stars_added"] = added
    if event.get("daniya_finisher", {}).get("kind") == "iron-supernova":
        turn["daniya_iron"] = True
        event["daniya_v26_note"] += "，胜出时转移轻伤权重"


def injury_modifiers(state, loser, weights):
    defender, attacker = state["sides"][loser], state["sides"][1 - loser]
    staging = defender["snapshot"]["fighter_id"] == "daniya" and defender["daniya_form"] == STAGING
    attack = attacker["snapshot"]["fighter_id"] == "daniya" and attacker["daniya_form"] == ATTACK
    stars = attacker["daniya_stars"] if attack else 0
    iron = attack and bool(attacker["turn"].get("daniya_iron"))
    if not (staging or stars or iron):
        return None
    deltas = {
        "heavy": stars * STAR_HEAVY_UNITS + iron * IRON_HEAVY_UNITS - staging * STAGING_HEAVY_UNITS,
        "exhausted": stars * STAR_EXHAUST_UNITS + iron * IRON_EXHAUST_UNITS - staging * STAGING_EXHAUST_UNITS,
        "light": -iron * (IRON_HEAVY_UNITS + IRON_EXHAUST_UNITS),
    }
    for name, delta in deltas.items():
        if delta:
            deltas[name] = max(Fraction(1, 10) - weights[name], delta)
            weights[name] += deltas[name]
    return dict(
        heavy_units=deltas["heavy"],
        exhaust_units=deltas["exhausted"],
        light_units=deltas["light"],
        staging=staging,
        stars=stars,
        iron=iron,
    )


def reduce_injury(player, injury):
    if player["snapshot"]["fighter_id"] != "daniya" or injury not in {"light", "heavy", "exhausted"}:
        return injury, None
    turn = player["turn"]
    if "daniya_guard_settlement" in turn:
        return turn["daniya_guard_settlement"]
    particles = player["daniya_particles"]
    used = player["daniya_exhaust_guard_used"]
    staging = player["daniya_form"] == STAGING
    fact = dict(layers=0, particle_cost=0, exhaust_guard=False, exhaust_cost=0, exhaust_guard_used_before=used)
    after = injury
    if player["daniya_guard_cd"]:
        text = "防护冷却中"
        if injury == "exhausted":
            fact["exhaust_blocked"] = "cooldown"
    elif injury == "exhausted":
        if used or particles < 4:
            fact["exhaust_blocked"] = "already-used" if used else "insufficient-particles"
            text = "本场救命已用尽" if used else "救命需要4粒子"
        else:
            player["daniya_exhaust_guard_used"] = True
            after = "heavy"
            fact.update(layers=1, exhaust_guard=True, exhaust_cost=0 if staging else 4)
            text = "本场救命，力竭降为重伤"
    elif staging and turn.get("daniya_shield"):
        after = "none"
        fact["layers"] = 2 if injury == "heavy" else 1
        text = f"{turn['daniya_shield']}抵挡普通伤势"
    else:
        threshold = (1 if turn.get("daniya_discount") else 2) if staging else ATTACK_GUARD_COST
        if particles >= threshold:
            after = "light" if staging and injury == "heavy" else "none"
            fact.update(
                layers=2 if injury == "heavy" and after == "none" else 1,
                particle_cost=0 if staging else ATTACK_GUARD_COST,
            )
            text = "重伤降为轻伤" if after == "light" else "抵挡普通伤势"
        else:
            text = f"普通防护需要{threshold}粒子"
    if after != injury:
        turn["daniya_guard_triggered"] = True
        cost = fact["particle_cost"] + fact["exhaust_cost"]
        player["daniya_particles"] -= cost
        text += f"，消耗{cost}粒子" if cost else "，不耗粒子"
        text += "，下轮防护冷却"
    fact.update(
        particles_remaining=player["daniya_particles"],
        exhaust_guard_used_after=player["daniya_exhaust_guard_used"],
        text=f"{text}，剩余{player['daniya_particles']}粒子",
    )
    turn["daniya_guard_settlement"] = (after, fact)
    return after, fact


def finish_round(state):
    transitions = []
    for side, player in enumerate(state["sides"]):
        if player["snapshot"]["fighter_id"] != "daniya":
            continue
        turn = player["turn"]
        player["daniya_guard_cd"] = int(bool(turn.get("daniya_guard_triggered")))
        before = player["daniya_form"]
        if before == ATTACK:
            player["daniya_disillusion_rounds"] -= 1
            if player["daniya_disillusion_rounds"]:
                text = "下轮为幻灭最后一轮，首次原生出招发动黑洞"
            else:
                player.update(
                    daniya_form=STAGING,
                    daniya_particles=0,
                    daniya_attack_ready=False,
                    daniya_finisher_entropy=False,
                    daniya_stars=0,
                )
                text = "幻灭结束，星蚀与余粒子清空，回到布景"
                if turn.get("daniya_eternal"):
                    player["daniya_particles"] = 2
                    player["daniya_particles_total"] += 2
                    text += "，恒常起步2粒子"
        elif turn.get("daniya_domain_active") or player["daniya_particles"] >= THRESHOLD:
            player.update(daniya_form=ATTACK, daniya_disillusion_rounds=2, daniya_stars=0)
            player.pop("daniya_domain_clash_only_steps", None)
            text = "下轮进入幻灭，持续两轮，首轮多抽1招"
        else:
            continue
        transitions.append(
            dict(
                side=side,
                before=before,
                after=player["daniya_form"],
                remaining=player["daniya_disillusion_rounds"],
                text=text,
            )
        )
    return transitions
