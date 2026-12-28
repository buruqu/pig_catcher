"""在当前群的事务内合并自然与甜品时段。"""

from datetime import datetime

from ..domain.mini_mirror import MiniStatus, natural_until
from ..infrastructure.database import DatabaseSession
from .command_state import iso_timestamp


async def mini_status(session: DatabaseSession, scope_id: str, now: datetime) -> MiniStatus:
    at = iso_timestamp(now)
    row = await session.fetch_one(
        """SELECT expires_at FROM (
               SELECT expires_at FROM alice_feasts WHERE scope_id=? AND started_at<=? AND expires_at>?
               UNION ALL
               SELECT expires_at FROM admin_alice_feasts WHERE scope_id=? AND started_at<=? AND expires_at>?
           ) ORDER BY expires_at DESC LIMIT 1""",
        (scope_id, at, at, scope_id, at, at),
    )
    return MiniStatus(now, natural_until(scope_id, now), datetime.fromisoformat(row["expires_at"]) if row else None)
