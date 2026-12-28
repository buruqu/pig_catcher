"""每局冻结本源数值政策；历史Battle22/23基线独立于新候选参数。"""

from copy import deepcopy
from fractions import Fraction

PROFILE_SCHEMA = 1
PROFILE_V22 = {
    "asamu": {"gain_bps": 24450},
    "daniya": {"gain_bps": 2650, "particle_bps": 5000},
    "firefly": {"gain_bps": 17000},
    "gojo": {"gain_bps": 36750},
    "juejue": {"gain_bps": 11500},
    "luoli": {"bill_penalty_bps": 300, "cucumber_limit": 10, "debt_bills": 7, "gain_bps": 2700},
    "miumiu": {"gain_bps": 19900},
    "sukuna": {"gain_bps": 48500},
    "xixi": {"gain_bps": 7900},
    "yilu": {"gain_bps": 19000},
}
# 未发布Battle23的最后冻结端点；已有对局仍读取现场保存的profile。
PROFILE_V23 = {'asamu': {'gain_at_level5_bps': 31000, 'gain_bps': 28000},
 'daniya': {'gain_at_level5_bps': 3750, 'gain_bps': 3750, 'particle_bps': 5000},
 'firefly': {'gain_at_level5_bps': 22250, 'gain_bps': 18500},
 'gojo': {'gain_at_level5_bps': 51000, 'gain_bps': 44000},
 'juejue': {'gain_at_level5_bps': 10300, 'gain_bps': 10300},
 'luoli': {'bill_penalty_bps': 300,
           'cucumber_limit': 10,
           'debt_bills': 7,
           'gain_at_level5_bps': 3300,
           'gain_bps': 3300},
 'miumiu': {'gain_at_level5_bps': 25000, 'gain_bps': 21500},
 'sukuna': {'gain_at_level5_bps': 62500, 'gain_bps': 53500},
 'xixi': {'gain_at_level5_bps': 11250, 'gain_bps': 8750},
 'yilu': {'gain_at_level5_bps': 27500, 'gain_bps': 24500}}

PROFILE_V24 = {'asamu': {'gain_at_level5_bps': 31000, 'gain_bps': 28000},
 'daniya': {'gain_at_level5_bps': 3750, 'gain_bps': 3750, 'particle_bps': 5000},
 'firefly': {'gain_at_level5_bps': 22250, 'gain_bps': 18500},
 'gojo': {'gain_at_level5_bps': 51000, 'gain_bps': 44000},
 'juejue': {'gain_at_level5_bps': 10300, 'gain_bps': 10300},
 'luoli': {'bill_penalty_bps': 300,
           'cucumber_limit': 10,
           'debt_bills': 7,
           'gain_at_level5_bps': 3300,
           'gain_bps': 3300},
 'march-seven': {'gain_at_level5_bps': 55000, 'gain_bps': 50000},
 'miumiu': {'gain_at_level5_bps': 25000, 'gain_bps': 21500},
 'sukuna': {'gain_at_level5_bps': 62500, 'gain_bps': 53500},
 'xixi': {'gain_at_level5_bps': 11250, 'gain_bps': 8750},
 'yilu': {'gain_at_level5_bps': 27500, 'gain_bps': 24500}}

PROFILE = deepcopy(PROFILE_V24)
# 两回合资源取代无期限滚雪球后，用直接数值补偿；不回写历史Battle24。
PROFILE["luoli"].update(gain_bps=5500, gain_at_level5_bps=5500, level0_gain_bonus=1)


def uses_direct_points(fighter, version):
    return version >= 28 or (version >= 26 and fighter != "juejue")


def configured_profile(fighter, version, level=0):
    """只读计算新局政策；轮盘说明与开局共用，现有现场不调用。"""
    if fighter == "march-seven" and version < 24:
        raise ValueError("三月七战斗盘仅支持Battle24及以后版本")
    if uses_direct_points(fighter, version):
        if fighter not in PROFILE or type(level) is not int or not 0 <= level <= 5:
            raise ValueError("未知战斗猪或强化等级")
        if fighter == "juejue":
            # 模仿和承受洛璃c效果时仍走撅撅原来的资源规则。
            return {"direct_points": True, "cucumber_limit": 10, "bill_penalty_bps": 300, "debt_bills": 7}, None
        return {"direct_points": True, "cucumber_limit": 5, "debt_bills": 7}, None
    definitions = (PROFILE_V22 if version == 22 else PROFILE_V23 if version == 23 else
                   PROFILE_V24 if version == 24 else PROFILE)
    profile = deepcopy(definitions[fighter])
    if level:
        profile.pop("level0_gain_bonus", None)
    endpoint = profile.pop("gain_at_level5_bps", None) if version >= 23 else None
    level_fact = None
    if endpoint is not None:
        if type(level) is not int or not 0 <= level <= 5:
            raise ValueError("Battle23 等级必须为0..5整数")
        if type(endpoint) is not int or not 500 <= endpoint <= 100000:
            raise ValueError("Battle23 5级本源政策须为500..100000整数")
        if level:
            baseline = profile["gain_bps"]
            exact = Fraction((5 - level) * baseline + level * endpoint, 5)
            # 分母为5，最近整数无半数歧义；只在新局冻结时计算一次。
            profile["gain_bps"] = (exact.numerator * 2 + exact.denominator) // (2 * exact.denominator)
            level_fact = {"level": level, "level0_gain_bps": baseline,
                          "level5_gain_bps": endpoint, "exact_gain_bps": exact,
                          "effective_gain_bps": profile["gain_bps"]}
    profile.setdefault("cucumber_limit", definitions["luoli"]["cucumber_limit"])
    for key in ("bill_penalty_bps", "debt_bills"):
        profile.setdefault(key, definitions["luoli"][key])
    if any(type(value) is not int or value <= 0 for value in profile.values()):
        raise ValueError("Battle22 数值政策必须为正整数")
    return profile, level_fact


def freeze(player, version):
    if version < 22:
        return
    if "balance_profile" not in player:
        fighter = player["snapshot"]["fighter_id"]
        profile, level_fact = configured_profile(fighter, version, player["snapshot"].get("level", 0))
        player["balance_profile"] = {"schema": PROFILE_SCHEMA, "fighter_id": fighter, **profile}
        if level_fact is not None:
            player["balance_level_policy"] = level_fact


def elite(player, event=None):
    fighter = player["snapshot"]["fighter_id"]
    if fighter == "daniya":
        return (event or {}).get("daniya_source_form", player.get("daniya_form")) == "black-hole"
    return fighter == "xixi" and player.get("xixi_form") == "xixi-emperor"


def bps(player, version, event=None):
    if version < 22 or elite(player, event):
        return 10000
    freeze(player, version)
    return player["balance_profile"].get("gain_bps", 10000)


def number(player, value, version, *, event=None, stage="native", records=None):
    """只校准独立非负数值；已校准贡献的复制/倍率不调用此函数。"""
    raw = Fraction(value)
    if version < 22 or uses_direct_points(player["snapshot"]["fighter_id"], version):
        return value
    coefficient = bps(player, version, event)
    effective = raw * Fraction(coefficient, 10000) if raw > 0 else raw
    fact = {"schema": PROFILE_SCHEMA, "fighter_id": player["snapshot"]["fighter_id"],
            "stage": stage, "gain_bps": coefficient, "raw": raw, "effective": effective,
            "elite_exempt": elite(player, event)}
    if event is not None:
        event.setdefault("balance_adjustments", []).append(fact)
    if records is not None:
        records.append(fact)
    return effective


def rate(player, value, version, *, stage, records=None):
    return min(Fraction(1), max(Fraction(0), number(player, value, version, stage=stage, records=records)))


def effective_cucumbers(player, count, version):
    raw = Fraction(count)
    if version < 22:
        return raw
    freeze(player, version)
    limit = player["balance_profile"].get("cucumber_limit")
    return Fraction(limit) * raw / (limit + raw) if limit is not None else raw


def bill_policy(player, version):
    """账单无逐张来源，所有持有者读取本局冻结参数；旧存档保留旧参数。"""
    if version < 22:
        return 500, 5
    freeze(player, version)
    profile = player["balance_profile"]
    return profile.get("bill_penalty_bps", 500), profile.get("debt_bills", 5)


def record_round(event, raw_gain, raw_reduction, *, stage):
    fact = event.get("balance")
    if fact is None:
        return
    gain, reduction = event["gain"], event.get("opponent_reduction", 0)
    if Fraction(raw_gain) != gain or Fraction(raw_reduction) != reduction:
        fact.setdefault("rounding_adjustments", []).append({
            "stage": stage, "exact_gain": Fraction(raw_gain), "rounded_gain": gain,
            "gain_delta": gain - Fraction(raw_gain), "exact_reduction": Fraction(raw_reduction),
            "rounded_reduction": reduction, "reduction_delta": reduction - Fraction(raw_reduction),
        })
    fact.update(effective_gain=gain, effective_reduction=reduction,
                gain_after_rounding=gain, reduction_after_rounding=reduction)
