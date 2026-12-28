"""按北京时间结算乐队生日。礼物和群级公告一起提交，投递单独领取。"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import date, datetime, time, timedelta, timezone

from ..config.access import AccessPolicy
from ..domain.birthday_copy import greeting
from ..domain.birthdays import BIRTHDAYS, Birthday, birthdays_on
from ..domain.dispatch_views import DispatchLine, DispatchPanel, DispatchView
from ..domain.enums import AssetKind
from ..domain.errors import DomainValidationError
from ..domain.models import CommandIdentity, ScopeKey
from ..domain.ports import Clock, SystemClock
from ..domain.sp_bands import SP_BANDS
from ..infrastructure.database import DatabaseSession, PigCatcherDatabase
from ..infrastructure.repositories.birthday_food import grant_birthday_food
from ..infrastructure.repositories.receipts import ReceiptRepository
from .administration import AdministrationService
from .command_state import iso_timestamp
from .dispatch import DispatchResult

NOTICE = "pig-catcher.band-birthday"
BEIJING = timezone(timedelta(hours=8))
ONE_DAY = timedelta(days=1)
RULES = ("北京时间零点送给全群玩家，生日当天新加入也能领到。",
         "/吃菜 生日蛋糕 · 每份增加 10 次 SP 邂逅，每次 2%。",
         "每次成功抓猪优先用 1 次生日机会，不占巡演 35 次上限。蛋糕吃完可永久收藏。")


def _sp_name(b: Birthday) -> str:
    return SP_BANDS[b.band].pig_name if b.band in SP_BANDS else "随机乐队 SP"


def _notice(day: date, members: tuple[Birthday, ...]) -> DispatchView:
    return DispatchView(
        title="乐队生日祭", player_name="、".join(b.character for b in members),
        subtitle="无需转发，礼物直接到账！",
        banner=greeting(day, members),
        panels=(DispatchPanel("每人获赠", rows=tuple(
            DispatchLine(b.pig_name + " ×1", b.cake_name + " ×1", "邂逅" + _sp_name(b)) for b in members
        )),),
        hints=RULES, presentation="band_birthday", scene_key=day.isoformat(),
    )


class BandBirthdayService:
    def __init__(self, database: PigCatcherDatabase, *, clock: Clock | None = None) -> None:
        self.database = database
        self.clock = clock or SystemClock()
        self.admin = AdministrationService(
            database, refresh_hours=(0, 9, 12, 19), timezone_name="Asia/Shanghai", clock=self.clock
        )
        self.receipts = ReceiptRepository()

    @staticmethod
    def _allowed(scope: str, access: AccessPolicy) -> bool:
        group = ScopeKey.parse(scope).group_id
        return group in access.group_whitelist and group not in access.group_blacklist

    async def process_due(self, access: AccessPolicy) -> int:
        instant = self.clock.now()
        today = instant.astimezone(BEIJING).date()
        now = iso_timestamp(instant)
        scopes = await self.database.fetch_all(
            """SELECT s.scope_id,c.last_day FROM scopes s LEFT JOIN birthday_calendar_state c USING(scope_id)
               WHERE s.enabled=1 AND s.stream_id<>''"""
        )
        total, errors = 0, []
        for scope in scopes:
            key = scope["scope_id"]
            if not self._allowed(key, access):
                continue
            try:
                day = date.fromisoformat(scope["last_day"]) if scope["last_day"] else today
                # 重新核对上一结算日，覆盖停机前最后一次轮询后登记的玩家。
                while day <= today:
                    members = birthdays_on(day)
                    if members and await self._missing(key, day, members, now):
                        total += await self._grant(key, day, members, now, announce=day == today)
                    day += ONE_DAY
                if not scope["last_day"] or scope["last_day"] < today.isoformat():
                    async with self.database.transaction() as session:
                        await session.execute(
                            """INSERT INTO birthday_calendar_state(scope_id,last_day) VALUES(?,?)
                               ON CONFLICT(scope_id) DO UPDATE SET last_day=max(last_day,excluded.last_day)""",
                            (key, today.isoformat()),
                        )
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise errors[0]
        return total

    @staticmethod
    def _end(day: date) -> str:
        return iso_timestamp(datetime.combine(day + ONE_DAY, time(), tzinfo=BEIJING))

    async def _missing(self, scope: str, day: date, members: tuple[Birthday, ...], now: str) -> bool:
        for b in members:
            if await self.database.fetch_one(
                """SELECT 1 FROM players p WHERE p.scope_id=? AND p.created_at<=? AND p.created_at<?
                    AND NOT EXISTS(SELECT 1 FROM birthday_gifts g WHERE g.scope_id=p.scope_id
                    AND g.player_id=p.player_id AND g.event_date=? AND g.identity=?) LIMIT 1""",
                (scope, now, self._end(day), day.isoformat(), b.identity),
            ):
                return True
        return False

    async def _grant(self, key: str, day: date, members: tuple[Birthday, ...], now: str, *, announce: bool) -> int:
        event = day.isoformat()
        async with self.database.transaction() as session:
            scope = await session.fetch_one(
                "SELECT * FROM scopes WHERE scope_id=? AND enabled=1 AND stream_id<>''", (key,)
            )
            if not scope:
                return 0
            actor = CommandIdentity(ScopeKey.parse(key), scope["stream_id"], "system-band-birthday",
                                    "乐队生日祭", group_name=scope["group_name"])
            recipients = set()
            images = {}
            for b in members:
                players = await session.fetch_all(
                    """SELECT p.player_id,p.platform_user_id FROM players p
                       WHERE p.scope_id=? AND p.created_at<=? AND p.created_at<?
                       AND NOT EXISTS(SELECT 1 FROM birthday_gifts g WHERE g.scope_id=p.scope_id
                       AND g.player_id=p.player_id AND g.event_date=? AND g.identity=?) ORDER BY p.player_id""",
                    (key, now, self._end(day), event, b.identity),
                )
                if not players:
                    continue
                templates = await self.admin.repository.eligible_templates(
                    session, scope_id=key, asset_kind=AssetKind.PIG, selector=b.template_id
                )
                if (len(templates) != 1 or templates[0]["template_id"] != b.template_id
                        or templates[0]["display_name"] != b.pig_name or templates[0]["scope_type"] != "common"
                        or templates[0]["consent_status"] != "not-required"):
                    raise DomainValidationError(f"{b.pig_name}未通过生日赠品检查。")
                images[b.identity] = templates[0]["image_relpath"]
                for row in players:
                    await self._give(session, actor, dict(row), b, templates[0], event, now)
                    recipients.add(row["player_id"])
            if announce and recipients and not await session.fetch_one(
                "SELECT 1 FROM birthday_notices WHERE scope_id=? AND event_date=?", (key, event)
            ):
                view = _notice(day, members)
                body = json.dumps({"view": view.payload(), "recipient_count": len(recipients), "images": images},
                                  ensure_ascii=False, sort_keys=True)
                receipt = await self.receipts.reserve(
                    session, idempotency_key=f"band-birthday:{event}:{key}:notice",
                    scope_id=key, player_id=None, command_name=NOTICE,
                    request_fingerprint=hashlib.sha256(body.encode()).hexdigest(), result_type="band-birthday",
                    result_object_id=event, result_json=body, text_summary=view.text(), now=now, catch_quota_cost=0,
                )
                await session.execute(
                    "INSERT INTO birthday_notices(scope_id,event_date,receipt_id,recipients) VALUES(?,?,?,?)",
                    (key, event, receipt.receipt.receipt_id, len(recipients)),
                )
            return len(recipients)

    async def _give(self, session: DatabaseSession, actor: CommandIdentity, target: dict, b: Birthday,
                    template: dict, event: str, now: str) -> None:
        player = target["player_id"]
        pig = await self.admin._insert_granted_asset(
            session, identity=actor, target=target, asset_kind=AssetKind.PIG,
            template=template, requested_short_code=None, now=now,
        )
        await session.execute("UPDATE pig_instances SET commemorative_code=? WHERE pig_instance_id=?",
                              (event.replace("-", ""), pig["instance_id"]))
        gift = await grant_birthday_food(
            session, scope_id=actor.scope.value, player_id=player, identity=b.identity,
            pig_instance_id=pig["instance_id"], event_date=event, now=now,
        )
        band = b.band if b.band in SP_BANDS else secrets.choice(tuple(SP_BANDS))
        await session.execute(
            """INSERT INTO birthday_gifts(scope_id,player_id,event_date,identity,pig_instance_id,
                                          food_instance_id,band,granted_at) VALUES(?,?,?,?,?,?,?,?)""",
            (actor.scope.value, player, event, b.identity, pig["instance_id"], gift["food_instance_id"], band, now),
        )

    async def pending_notices(self, access: AccessPolicy) -> list[tuple[str, DispatchResult]]:
        instant = self.clock.now()
        today = instant.astimezone(BEIJING).date().isoformat()
        async with self.database.transaction(immediate=False) as session:
            pending = await self.receipts.pending_notices(session, command=NOTICE)
        ready = []
        for stream, receipt in pending:
            if receipt.result_object_id < today:
                async with self.database.transaction() as session:
                    options = dict(receipt_id=receipt.receipt_id, now=iso_timestamp(instant))
                    if await self.receipts.claim_send(session, **options):
                        await self.receipts.mark_failed(
                            session, error="生日已过，礼物保留，不补发过期贺图。", **options)
            elif receipt.result_object_id == today and self._allowed(receipt.scope_id, access):
                ready.append((stream, receipt))
        return DispatchResult.from_notices(ready)

    async def query(self, who: CommandIdentity, topic: str) -> str:
        today = self.clock.now().astimezone(BEIJING).date()
        if topic == "生日图鉴":
            rows = await self.database.fetch_all(
                """SELECT g.event_date,g.identity,g.band,f.state FROM birthday_gifts g
                   JOIN food_instances f USING(food_instance_id)
                   WHERE g.scope_id=? AND g.player_id=? ORDER BY event_date DESC,identity""",
                (who.scope.value, who.player_id),
            )
            result = [f"【我的生日图鉴】已收集 {len({r['identity'] for r in rows})}/{len(BIRTHDAYS)} 位"]
            for r in rows[:12]:
                b = BIRTHDAYS[r["identity"]]
                state = "可食用" if r["state"] == "active" else "已收藏"
                result.append(
                    f"{r['event_date']} {b.character} · {b.cake_name}（{state}）→ {SP_BANDS[r['band']].pig_name}")
            if len(rows) > 12:
                result.append("仅显示最近 12 份，全部蛋糕可在美食背包查看。")
            return "\n".join(result + [RULES[1]])
        if topic.startswith("生日历"):
            month = topic[3:].strip().removesuffix("月")
            if month and (not month.isdecimal() or len(month) > 2 or not 1 <= int(month) <= 12):
                return "请输入 /生日历 1 到 /生日历 12，省略月份可查看本月。"
            n = int(month or today.month)
            listing = sorted((b.day, b.character, b.pig_name) for b in BIRTHDAYS.values() if b.month == n)
            return "\n".join([f"【{n} 月乐队生日历】"] +
                             [f"{n} 月 {d} 日　{name} · {pig}" for d, name, pig in listing] +
                             [RULES[0], "/生日图鉴 查看自己收到的礼物。"])
        following = today + ONE_DAY
        while not birthdays_on(following):
            following += ONE_DAY
        result = ["【乐队生日祭】"]
        for b in birthdays_on(today):
            result.append(f"今天是{b.character}的生日！每人获赠{b.pig_name}和{b.cake_name}，邂逅{_sp_name(b)}。")
        names = "、".join(b.character for b in birthdays_on(following))
        result.append(f"下次生日　{following.month} 月 {following.day} 日 · {names}")
        return "\n".join([*result, *RULES, "/生日历 [月份]　/生日图鉴"])
