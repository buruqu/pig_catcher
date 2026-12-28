"""奇镜线索消费与命中记录。与调用方的普通抓猪、发号、回执共用事务。"""

from __future__ import annotations

from datetime import UTC, datetime

from ..domain.errors import DomainValidationError
from ..domain.mirrors import CLUE_MIRRORS, is_clock_minute, local_time
from ..infrastructure.database import DatabaseSession
from ..infrastructure.repositories.mirror_clues import clue_status as clue_status


async def record_draw(
    session: DatabaseSession,
    *,
    scope_id: str,
    player_id: str,
    receipt_key: str,
    now: datetime,
    key: str,
    rate_bps: int,
    roll: int,
    used_clue: bool,
    pig_instance_id: str = "",
) -> None:
    if not receipt_key or key not in CLUE_MIRRORS:
        raise DomainValidationError("缺少本次抓猪凭证或奇镜目标。")
    if not 0 <= roll < 10_000 or rate_bps not in (3, 8, 15) or used_clue != (rate_bps != 3):
        raise DomainValidationError("奇镜概率或线索记录不正确。")
    if bool(pig_instance_id) != (roll < rate_bps):
        raise DomainValidationError("奇镜猪和本次抽取结果不一致。")
    if key == "clock" and (not is_clock_minute(now) or rate_bps == 8):
        raise DomainValidationError("报时猪只在北京时间每天 09:47 和 21:47 各出现一分钟。")
    day = local_time(now).date().isoformat()
    drawn_at = now.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    row = (scope_id, player_id, key, day, drawn_at, rate_bps, roll, int(used_clue), pig_instance_id or None)
    previous = await session.fetch_one(
        """SELECT scope_id,player_id,mirror_key,day,drawn_at,rate_bps,roll,used_clue,pig_instance_id
           FROM mirror_draws WHERE receipt_key=?""",
        (receipt_key,),
    )
    if previous is not None:
        if tuple(previous) != row:
            raise DomainValidationError("该次抓猪已有其他奇镜记录，未重复扣费。")
        return
    if used_clue:
        status = await clue_status(session, scope_id=scope_id, player_id=player_id, now=now)
        if status["remaining"] <= 0:
            raise DomainValidationError("今天已用完 5 件奇镜线索，明天再试吧。")
        if status["counts"][key] < 1:
            raise DomainValidationError(f"没有可用的{CLUE_MIRRORS[key].clue}。")
    await session.execute(
        """INSERT INTO mirror_draws(
           receipt_key,scope_id,player_id,mirror_key,day,drawn_at,rate_bps,roll,used_clue,pig_instance_id
           ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (receipt_key, *row),
    )
