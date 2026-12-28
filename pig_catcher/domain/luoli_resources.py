"""Battle25黄瓜/账单按获得回合分批保存；获得回合及下一回合有效。"""

RESOURCES = ("cucumbers", "bills")


def start_round(player: dict, round_number: int) -> dict:
    """在保存round_origin之前过期，避免预览、重放或新资源刷新旧期限。"""
    batches = player.setdefault("luoli_resource_batches", {key: [] for key in RESOURCES})
    expired = {}
    for key in RESOURCES:
        entries = batches[key]
        if int(player.get(f"luoli_{key}", 0)) != sum(item["count"] for item in entries):
            raise ValueError("洛璃资源批次与数量不一致")
        expired[key] = sum(item["count"] for item in entries if item["round"] + 2 <= round_number)
        batches[key] = [item for item in entries if item["round"] + 2 > round_number]
        player[f"luoli_{key}"] = sum(item["count"] for item in batches[key])
    player["turn"]["luoli_resource_round"] = round_number
    player["turn"]["luoli_resource_expired"] = expired
    return expired


def add(player: dict, resource: str, count: int) -> None:
    """同回合合并成一批；所有持有者（包括收到敌方账单的猪）共用期限。"""
    if resource not in RESOURCES or type(count) is not int or count < 0:
        raise ValueError("洛璃资源种类或数量无效")
    if not count:
        return
    round_number = player["turn"]["luoli_resource_round"]
    entries = player["luoli_resource_batches"][resource]
    batch = next((item for item in entries if item["round"] == round_number), None)
    if batch is None:
        entries.append({"round": round_number, "count": count})
    else:
        batch["count"] += count
    player[f"luoli_{resource}"] += count


def add_limited(player: dict, resource: str, count: int) -> int:
    """Battle26 实际入库量。溢出不能挤掉旧批次或刷新期限。"""
    limit = {"cucumbers": 5, "bills": 7}[resource]
    accepted = min(count, max(0, limit - player[f"luoli_{resource}"]))
    add(player, resource, accepted)
    return accepted


def spend_bills(player: dict, count: int) -> None:
    """先用旧账。批次和总数始终保持相等，重开对局不会恢复已结清的账。"""
    entries = player["luoli_resource_batches"]["bills"]
    if not 0 <= count <= player["luoli_bills"] == sum(item["count"] for item in entries):
        raise ValueError("账单数量或批次异常")
    remaining = count
    for item in sorted(entries, key=lambda item: item["round"]):
        spent = min(remaining, item["count"])
        item["count"] -= spent
        remaining -= spent
        if not remaining:
            break
    entries[:] = [item for item in entries if item["count"]]
    player["luoli_bills"] -= count


def local_move(player: dict, move_id: str, *, version: int = 25) -> dict:
    turn = player["turn"]
    slug = move_id.removeprefix("luoli-")
    seen = turn.setdefault("luoli_seen", [])
    cucumbers, bills = 0, 0
    fact = {"kind": "luoli", "version": version, "resource_round": turn["luoli_resource_round"]}
    if slug in {"soba", "parfait"}:
        bills = 1 if slug == "soba" else 2
        other = "parfait" if slug == "soba" else "soba"
        if other in seen and not turn.get("luoli_food_combo_used"):
            cucumbers, bills = 1, bills + 1
            turn["luoli_food_combo_used"] = True
            fact["food_combo"] = True
    elif slug == "with-cat":
        turn["luoli_bill_bonus"] = 1
        fact["bill_bonus"] = 1
    elif slug == "mutsumi":
        cucumbers = 2
        bills = int(bool({"soba", "parfait"}.intersection(seen)))
    elif slug == "mutsumi-moko":
        if version >= 26:
            turn["luoli_extra_cucumbers"] = 2
        else:
            turn["luoli_cucumber_doubles"] = 1
            fact["cucumber_doubles"] = 1
    elif slug == "live":
        cucumbers, bills = 3 + int("mutsumi" in seen), 3
    elif slug == "pet-cat" and "pet-cat" not in seen:
        turn["luoli_heart"] = True
        fact["allergy"] = True
    if bills:
        bills += int(turn.get("luoli_bill_bonus", 0))
    generation = 2 if version < 26 and turn.get("luoli_sleep_bonus") else 1
    cucumbers *= generation
    bills *= generation
    if version >= 26:
        cucumbers = add_limited(player, "cucumbers", cucumbers)
    else:
        add(player, "cucumbers", cucumbers)
    fact.update(cucumbers_generated=cucumbers, bills_generated=bills,
                cucumbers_after=player["luoli_cucumbers"], generation_multiplier=generation)
    seen.append(slug)
    return fact


def double_new_cucumbers(player: dict) -> int:
    """只复制本回合生成批次；结算幂等由调用方的settlement_facts保证。"""
    turn = player["turn"]
    if not turn.get("luoli_cucumber_doubles"):
        return 0
    extra = sum(item["count"] for item in player["luoli_resource_batches"]["cucumbers"]
                if item["round"] == turn["luoli_resource_round"])
    add(player, "cucumbers", extra)
    return extra
