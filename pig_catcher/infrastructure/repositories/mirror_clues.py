"""只根据旅程和抽取流水计算线索库存，在原派遣事务内入账。"""

from __future__ import annotations

from datetime import datetime

from ...domain.mirrors import CLUE_CAP, CLUE_MIRRORS, DAILY_CLUE_LIMIT, local_time
from ..database import DatabaseSession


async def clue_status(session: DatabaseSession, *, scope_id: str, player_id: str, now: datetime) -> dict:
    counts = dict.fromkeys(CLUE_MIRRORS, 0)
    day = local_time(now).date().isoformat()
    used = 0
    rows = await session.fetch_all(
        """SELECT mirror_key, SUM(quantity) AS delta, 0 AS today FROM mirror_clue_grants
           WHERE player_id=:player AND scope_id=:scope GROUP BY mirror_key
           UNION ALL
           SELECT mirror_key, -COUNT(*), SUM(day=:day) FROM mirror_draws
           WHERE player_id=:player AND scope_id=:scope AND used_clue=1 GROUP BY mirror_key""",
        {"player": player_id, "scope": scope_id, "day": day},
    )
    for row in rows:
        counts[row["mirror_key"]] += row["delta"]
        used += row["today"]
    return {"counts": counts, "used": used, "remaining": DAILY_CLUE_LIMIT - used}


async def return_clue(
    session: DatabaseSession, *, scope_id: str, player_id: str, key: str, blocks: int, now: datetime
) -> dict:
    status = await clue_status(session, scope_id=scope_id, player_id=player_id, now=now)
    amount = min(blocks, CLUE_CAP - status["counts"][key])
    return {"mirror_key": key, "name": CLUE_MIRRORS[key].clue, "whole_delta": amount, "offered": blocks}


async def credit_return_clue(
    session: DatabaseSession, *, scope_id: str, player_id: str, trip_id: str, reward: dict, settled_ms: int
) -> None:
    # 先在同一事务写入完成态，数据库据此检验队伍归属、路线、完整时长和实际可入库数量。
    await session.execute(
        """INSERT INTO mirror_clue_grants(trip_id,scope_id,player_id,mirror_key,quantity,settled_ms)
           VALUES(?,?,?,?,?,?)""",
        (trip_id, scope_id, player_id, reward["mirror_key"], reward["whole_delta"], settled_ms),
    )
