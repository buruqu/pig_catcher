"""用正式规则进行可重放的离线双向对局抽样，不读取存档，不自动调整数值。"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pig_catcher.domain import battle  # noqa: E402
from pig_catcher.domain.battle_catalog import BATTLE_VERSION, FIGHTERS_BY_ID  # noqa: E402


def play(seed: str, pair: tuple[str, str], level: int, *, reload: bool = False, stats: Counter | None = None) -> tuple:
    """使用真实选手、冻结规则和轮盘，统计抽样；死循环判定只用于离线检查。"""
    fighters = [{"fighter_id": key, "level": level} for key in pair]
    state = battle.new_state(fighters, seed=seed)
    rounds = moves = 0
    while state["status"] == "active":
        rounds += 1
        if rounds > 500:
            raise AssertionError(f"{seed} 对局未结束")
        for side in (0, 1):
            battle.roll_count(state, side, seed)
            while not state["sides"][side]["turn"]["done"]:
                events = battle.play_chunk(state, side, seed)
                moves += len(events)
                if not events or moves > 100_000:
                    raise AssertionError(f"{seed} 出招未推进")
            if reload and side == 0 and rounds == 1:
                state = battle.loads(battle.dumps(state))
        result = battle.resolve_round(state, seed)
        if result and stats is not None:
            if result["injury_modifiers"].get("gojo_fusion_delta_units") and not result.get("injury_skip_reason"):
                stats["fusion_injuries"] += 1
                stats["fusion_" + result["injury_effective"]] += 1
            for side in result["before"]:
                fighter = side["snapshot"]["fighter_id"]
                turn = side["turn"]
                stats["peak_weight"] = max(stats["peak_weight"], int(side["weight"]))
                stats["no_gain"] += int(side["weight"] <= side.get("round_start_weight", 5))
                if fighter == "daniya":
                    stats["attack_rounds"] += int(side["daniya_form"] == "disillusion")
                    stats["finishers"] += sum("daniya_finisher" in e for e in turn["events"])
                if fighter == "gojo":
                    stats["fusion_hits"] += sum(bool(e.get("combo_bonus")) for e in turn["events"])
                stats["bills_spent"] += sum(r.get("bills_spent", 0) for r in turn.get("luoli_settlement_facts", ()))
                stats["peak_bills"] = max(stats["peak_bills"], int(side.get("luoli_bills", 0)))
                stats["peak_cucumbers"] = max(stats["peak_cucumbers"], int(side.get("luoli_cucumbers", 0)))
    if state["status"] != "completed" or (state["winner"] is None and not state.get("draw")):
        raise AssertionError(f"{seed} 非正常结局")
    return state["winner"], state["round"], moves


def simulate(job: tuple) -> dict:
    level, first, second, repetition = job
    pair = first, second
    seed = f"mechanics-v{BATTLE_VERSION}:{level}:{first}:{second}:{repetition}"
    stats = Counter()
    winner, rounds, moves = play(seed, pair, level, stats=stats)
    # 每个有序配对第一局都在完成第一侧出招后序列化、恢复，再验证最终结果。
    if repetition == 0 and play(seed, pair, level, reload=True) != (winner, rounds, moves):
        raise AssertionError(f"{seed} 重载结果不一致")
    return dict(level=level, pair=pair, repetition=repetition, winner=winner, rounds=rounds, moves=moves,
                stats=dict(stats))


def summarize(rows: list[dict], level: int) -> dict:
    matches = [row for row in rows if row["level"] == level]
    rates = {}
    for key in FIGHTERS_BY_ID:
        results = Counter()
        for row in matches:
            # 镜像局仅作回归，不用于战力比较。
            if key not in row["pair"] or row["pair"][0] == row["pair"][1]:
                continue
            winner = row["winner"]
            if winner is None:
                results["draw"] += 1
            elif row["pair"][winner] == key:
                results["win"] += 1
            else:
                results["loss"] += 1
        rates[key] = {**results, "n": results.total(), "win_pct": round(results["win"] * 100 / results.total(), 2)}
    return dict(
        matches=len(matches),
        replays=sum(row["repetition"] == 0 for row in matches),
        max_rounds=max(row["rounds"] for row in matches),
        max_moves=max(row["moves"] for row in matches),
        cross_matchups=rates,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--levels", type=int, nargs="+", choices=range(6), default=[0, 5])
    parser.add_argument("--repetitions", type=int, default=4)
    args = parser.parse_args()
    if args.repetitions < 1 or args.workers < 1:
        parser.error("抽样次数和并行数需为正数。")
    levels = tuple(dict.fromkeys(args.levels))
    jobs = product(levels, FIGHTERS_BY_ID, FIGHTERS_BY_ID, range(args.repetitions))
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        rows = list(executor.map(simulate, jobs, chunksize=4))
    summary = {str(level): summarize(rows, level) for level in levels}
    data = dict(version=BATTLE_VERSION, repetitions=args.repetitions, summary=summary, rows=rows)
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
