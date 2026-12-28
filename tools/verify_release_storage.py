"""Run with python -m tools.verify_release_storage; only uses disposable synthetic data."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from pig_catcher.domain.models import CommandIdentity, ScopeKey
from pig_catcher.infrastructure.database import PigCatcherDatabase
from pig_catcher.infrastructure.repositories import FrameworkRepository, GameplayRepository
from pig_catcher.version import PLUGIN_VERSION, SCHEMA_VERSION

START = "2026-12-14T01:00:00.000Z"
END = "2026-12-14T04:00:00.000Z"
NOW = "2026-12-14T01:02:00.000Z"
PLAYER = CommandIdentity(ScopeKey("qq", "test"), "stream", "reader", "读者")


async def seed(db: PigCatcherDatabase, history: int) -> None:
    async with db.transaction() as session:
        await FrameworkRepository().touch_identity(session, identity=PLAYER, now=START)
        await session.execute(
            """
            WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<?)
            INSERT INTO command_receipts (receipt_id,idempotency_key,scope_id,player_id,command_name,
              request_fingerprint,result_type,text_summary,created_at,updated_at,catch_quota_cost)
            SELECT x,x,?,?,CASE WHEN x%7=0 THEN 'pig-catcher.battle.loot' ELSE 'pig-catcher.catch' END,
               'f','pig','t',CASE WHEN x<=? THEN '2026-10-01T01:00:00.000Z' ELSE ? END,?,x%2 FROM n
            """,
            (history + 8, PLAYER.scope.value, PLAYER.player_id, history, NOW, NOW),
        )
        await session.execute(
            """
            INSERT INTO audit_events (audit_event_id,scope_id,object_id,action,created_at)
            VALUES ('reset',?,?,'player-catch-quota-window-reset',?)
            """,
            (PLAYER.scope.value, PLAYER.player_id, START),
        )


async def measure(history: int = 20000, rounds: int = 15) -> dict:
    repo = GameplayRepository()
    query = {"player_id": PLAYER.player_id, "window_start": START, "window_end": END}
    with tempfile.TemporaryDirectory() as temp:
        db = PigCatcherDatabase(Path(temp) / "benchmark.sqlite3")
        await db.open()
        try:
            await seed(db, history)
            timings = {"transaction_ms": [], "query_ms": []}
            for index in range(3 + rounds):
                start = time.perf_counter_ns()
                async with db.transaction(immediate=False) as session:
                    entered = time.perf_counter_ns()
                    actual = await repo.catch_usage(session, **query)
                    end = time.perf_counter_ns()
                    if actual != (4, 8, NOW):
                        raise AssertionError(actual)
                if index >= 3:
                    timings["transaction_ms"].append((time.perf_counter_ns() - start) / 1e6)
                    timings["query_ms"].append((end - entered) / 1e6)

            class Planner:
                async def fetch_one(self, sql, params):
                    self.plan = [row[3] for row in await db.fetch_all("EXPLAIN QUERY PLAN " + sql, params)]
                    return None

            planner = Planner()
            await repo.catch_usage(planner, **query)
            return {
                "plugin": PLUGIN_VERSION,
                "schema": SCHEMA_VERSION,
                "sqlite": sqlite3.sqlite_version,
                "history_rows": history,
                "current_rows": 8,
                "warmups": 3,
                "rounds": rounds,
                "result": actual,
                "plan": planner.plan,
                **{
                    label: {"min": min(values), "median": statistics.median(values), "max": max(values), "raw": values}
                    for label, values in timings.items()
                },
            }
        finally:
            await db.close()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(measure()), indent=2, ensure_ascii=False))
