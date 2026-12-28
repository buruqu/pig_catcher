"""从普通抓猪已有事务消耗一次队首机会；与抓猪的星级、掉落随机源相互独立。"""

from __future__ import annotations

from datetime import datetime
from secrets import randbelow

from ..domain.sp_bands import SP_BANDS
from ..domain.tour import SP_ENCORE_BPS
from ..domain.tour_catalog import TourError
from ..infrastructure.database import DatabaseSession
from ..infrastructure.repositories.tour import sp_queue
from .command_state import iso_timestamp


async def _birthday_queue(session: DatabaseSession, scope_id: str, player_id: str) -> list:
    return await session.fetch_all(
        """SELECT b.receipt_id,b.band,b.rate_bps,b.granted-count(d.receipt_key) AS remaining
           FROM birthday_sp_batches b LEFT JOIN birthday_sp_draws d ON d.batch_id=b.receipt_id
           WHERE b.scope_id=? AND b.player_id=? GROUP BY b.sequence
           HAVING b.granted>count(d.receipt_key) ORDER BY b.sequence""",
        (scope_id, player_id),
    )


async def grant_birthday_chances(
    session: DatabaseSession, *, scope_id: str, player_id: str, receipt_id: str,
    food_instance_id: str, band: str, now: str | datetime,
) -> dict:
    """与生日甜品食用回执同事务。每份实物只登记一次，不借用巡演名额。"""
    if band not in SP_BANDS or not receipt_id or not food_instance_id:
        raise TourError("生日 SP 机会缺少有效乐队或食用凭据。")
    previous = await session.fetch_one(
        """SELECT scope_id,player_id,band,receipt_id,food_instance_id FROM birthday_sp_batches
           WHERE receipt_id=? OR food_instance_id=?""",
        (receipt_id, food_instance_id),
    )
    if previous and tuple(previous) != (scope_id, player_id, band, receipt_id, food_instance_id):
        raise TourError("生日 SP 机会与原食用凭据冲突。")
    if not previous:
        granted_at = iso_timestamp(now) if isinstance(now, datetime) else now
        await session.execute(
            """INSERT INTO birthday_sp_batches
               (receipt_id,food_instance_id,scope_id,player_id,band,granted,rate_bps,granted_at)
               VALUES(?,?,?,?,?,10,200,?)""",
            (receipt_id, food_instance_id, scope_id, player_id, band, granted_at),
        )
    queue = await _birthday_queue(session, scope_id, player_id)
    return dict(band=band, granted=10, rate_bps=200, remaining=sum(row["remaining"] for row in queue),
                created=previous is None)


async def sp_status(session: DatabaseSession, *, scope_id: str, player_id: str) -> dict:
    queue = await sp_queue(session, scope_id, player_id)
    birthdays = await _birthday_queue(session, scope_id, player_id)
    if birthdays:
        head = birthdays[0]
        birthday_remaining = sum(row["remaining"] for row in birthdays)
        tour_remaining = sum(row["remaining"] for row in queue)
        return {
            "remaining": birthday_remaining + tour_remaining,
            "birthday_remaining": birthday_remaining,
            "tour_remaining": tour_remaining,
            "band": head["band"],
            "rate_bps": head["rate_bps"],
            "encore": False,
            "batch_remaining": head["remaining"],
        }
    head = queue[0] if queue else None
    return {
        "remaining": sum(row["remaining"] for row in queue),
        "band": head["band"] if head else "",
        "rate_bps": head["rate_bps"] if head else 0,
        "encore": bool(head and head["rate_bps"] == SP_ENCORE_BPS),
        "batch_remaining": head["remaining"] if head else 0,
    }


def _draw_result(row, *, roll: int, batch_remaining: int, remaining: int) -> dict:
    return {
        "band": row["band"],
        "rate_bps": row["rate_bps"],
        "encore": row["rate_bps"] == SP_ENCORE_BPS,
        "won": roll < row["rate_bps"],
        "remaining": remaining,
        "batch_remaining": batch_remaining,
        "roll": roll,
        "run_id": row["run_id"],
    }


def _birthday_result(row, *, roll: int, batch_remaining: int, remaining: int) -> dict:
    return {
        "band": row["band"],
        "rate_bps": row["rate_bps"],
        "encore": False,
        "won": roll < row["rate_bps"],
        "remaining": remaining,
        "batch_remaining": batch_remaining,
        "roll": roll,
        "birthday_receipt_id": row["receipt_id"],
    }


async def consume_sp_chance(
    session: DatabaseSession,
    *,
    scope_id: str,
    player_id: str,
    receipt_key: str,
    available_bands: set[str] | None = None,
) -> dict | None:
    """每只普通抓猪使用唯一的回执键；外部事务同时保存奖励和抓猪回执。"""
    if not receipt_key:
        raise TourError("缺少抓猪回执，本次未使用 SP 邂逅机会。")
    birthday = await session.fetch_one(
        """SELECT b.scope_id,b.player_id,b.band,b.rate_bps,b.receipt_id,d.* FROM birthday_sp_draws d
           JOIN birthday_sp_batches b ON b.receipt_id=d.batch_id WHERE d.receipt_key=?""",
        (receipt_key,),
    )
    if birthday:
        if birthday["scope_id"] != scope_id or birthday["player_id"] != player_id:
            raise TourError("这条抓猪回执不属于当前玩家。")
        return _birthday_result(
            birthday, roll=birthday["roll"], batch_remaining=birthday["batch_remaining"],
            remaining=birthday["remaining"],
        )
    previous = await session.fetch_one(
        """SELECT b.scope_id,b.player_id,b.band,b.rate_bps,d.* FROM sp_tour_draws d
           JOIN sp_tour_batches b ON b.run_id=d.run_id WHERE d.receipt_key=?""",
        (receipt_key,),
    )
    if previous:
        if previous["scope_id"] != scope_id or previous["player_id"] != player_id:
            raise TourError("这条抓猪回执不属于当前玩家。")
        head = previous
    else:
        queue = await sp_queue(session, scope_id, player_id)
        birthdays = await _birthday_queue(session, scope_id, player_id)
        if birthdays:
            head = birthdays[0]
            if available_bands is not None and head["band"] not in available_bands:
                return None
            roll = randbelow(10_000)
            batch_remaining = head["remaining"] - 1
            remaining = sum(row["remaining"] for row in (*birthdays, *queue)) - 1
            await session.execute(
                """INSERT INTO birthday_sp_draws(receipt_key,batch_id,roll,batch_remaining,remaining)
                   VALUES(?,?,?,?,?)""",
                (receipt_key, head["receipt_id"], roll, batch_remaining, remaining),
            )
            return _birthday_result(head, roll=roll, batch_remaining=batch_remaining, remaining=remaining)
        if not queue:
            return None
        head = queue[0]
    if head["band"] not in SP_BANDS or (available_bands is not None and head["band"] not in available_bands):
        return None
    if previous:
        return _draw_result(
            head, roll=head["roll"], batch_remaining=head["batch_remaining"], remaining=head["remaining"]
        )
    roll = randbelow(10_000)
    batch_remaining = head["remaining"] - 1
    remaining = sum(row["remaining"] for row in queue) - 1
    changed = await session.execute(
        """UPDATE sp_tour_batches SET remaining=remaining-1
           WHERE run_id=? AND player_id=? AND scope_id=? AND remaining=?""",
        (head["run_id"], player_id, scope_id, head["remaining"]),
    )
    if changed.rowcount != 1:
        raise TourError("SP 邂逅次数发生变化，请重新抓猪。")
    await session.execute(
        """INSERT INTO sp_tour_draws(receipt_key,run_id,roll,batch_remaining,remaining)
           VALUES(?,?,?,?,?)""",
        (receipt_key, head["run_id"], roll, batch_remaining, remaining),
    )
    return _draw_result(head, roll=roll, batch_remaining=batch_remaining, remaining=remaining)
