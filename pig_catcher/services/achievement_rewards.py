"""Explicit image-first reward bag, coupon selection and retired recipe notices."""

from __future__ import annotations

import json
from dataclasses import replace

from ..domain.activity_achievements import ACTIVITY_REWARDS
from ..domain.dispatch import safe_display_name
from ..domain.dispatch_views import DispatchLine as Line
from ..domain.dispatch_views import DispatchPanel as Panel
from ..domain.dispatch_views import DispatchView
from ..domain.errors import DomainValidationError
from ..domain.ports import MessageKeyFactory
from ..domain.tour_catalog import TOUR_COUPON_HELP, TOUR_TICKET_CAP
from ..infrastructure.repositories.achievement_coupons import AchievementCouponRepository
from ..infrastructure.repositories.achievements import AchievementRepository
from ..infrastructure.repositories.dispatch import encode, iso_ms, timestamp_ms
from ..infrastructure.repositories.framework import FrameworkRepository
from ..infrastructure.repositories.receipts import ReceiptRepository
from ..infrastructure.repositories.tour import TourRepository
from .command_state import validate_existing_receipt
from .dispatch import DispatchResult
from .receipts import request_fingerprint

HELP = (
    "/成就奖励 [页码]：查看奖励和已选券。",
    "/使用成就券 口袋行李券；/成就奖励 停用 口袋行李券。",
    "玩法券每次只选一张；路费/行李互斥，视觉券独立。预览不扣券，实际出发/演出/强化/应战才扣。",
    TOUR_COUPON_HELP,
    "完整券规则：/抓猪帮助 奖励；道具连续使用：/抓猪帮助 道具。",
)


class AchievementRewardService:
    def __init__(self, achievement_service):
        self.achievements = achievement_service
        self.database = achievement_service.database
        self.clock = achievement_service.clock
        self.coupons = AchievementCouponRepository()
        self.repo = AchievementRepository()

    async def execute(self, identity, text: str) -> DispatchResult:
        words = text.strip().split()
        action = words[0] if words else "查看"
        query = action == "查看" or action.isdecimal()
        now_ms = timestamp_ms(self.clock.now())
        now = iso_ms(now_ms)
        command = "pig-catcher.achievement-rewards"
        key = MessageKeyFactory.build(identity, command) if not query else ""
        receipts = ReceiptRepository()
        async with self.database.transaction() as session:
            if key:
                old = await receipts.get_by_key(session, key)
                if old:
                    validate_existing_receipt(
                        old, identity=identity, command_name=command, request_payload={"text": text}
                    )
                    return DispatchResult(DispatchView.from_payload(json.loads(old.result_json)["view"]), old)
            await FrameworkRepository().touch_identity(session, identity=identity, now=now)
            banner = "不可赠送或交易；库存和使用记录按群独立。"
            if action in {"材料", "确认", "取消"}:
                banner = "材料和材料自选份已停用，无需兑换。发送 /猪币账本 可查看折算记录。"
            elif action in {"使用", "停用"}:
                if len(words) != 2:
                    raise DomainValidationError("请在使用/停用后填写完整券名。")
                ticket = next(
                    (
                        key
                        for key, item in ACTIVITY_REWARDS.items()
                        if item["kind"] == "ticket" and words[1] in {key, item["name"]}
                    ),
                    None,
                )
                if ticket is None:
                    raise DomainValidationError("这不是三系统成就券，请 /成就奖励 查看库存。")
                if action == "停用":
                    await session.execute(
                        "DELETE FROM achievement_coupon_selection WHERE player_id=? AND ticket_id=?",
                        (identity.player_id, ticket),
                    )
                    banner = "已取消待命选择，没有消耗成就券。"
                elif ticket == "tour-date":
                    tour = TourRepository()
                    profile = await session.fetch_one(
                        "SELECT * FROM tour_profiles WHERE player_id=?", (identity.player_id,)
                    )
                    if not profile:
                        raise DomainValidationError("请先创建乐队，再使用巡演档期券。")
                    current = (await tour.profile(session, identity.player_id, now_ms))["tickets"]
                    if current >= TOUR_TICKET_CAP:
                        raise DomainValidationError(f"档期已达{TOUR_TICKET_CAP}张，成就券未消耗。")
                    if not await self.repo.consume_reward(
                        session,
                        player_id=identity.player_id,
                        reward_type="ticket",
                        reward_id=ticket,
                        quantity=1,
                        now=now,
                    ):
                        raise DomainValidationError("你没有巡演档期券。")
                    await tour.ticket_change(
                        session, identity.player_id, 1, key=key, reason="achievement-coupon", source=key, now_ms=now_ms
                    )
                    remaining = await session.fetch_one(
                        "SELECT quantity FROM achievement_reward_inventory "
                        "WHERE player_id=? AND reward_type='ticket' AND reward_id=?",
                        (identity.player_id, ticket),
                    )
                    effect = {"name": ACTIVITY_REWARDS[ticket]["name"], "remaining": remaining[0], "tickets_added": 1}
                    await session.execute(
                        "INSERT INTO achievement_coupon_uses VALUES(?,?,?,?,?,?,?)",
                        (key, identity.player_id, ticket, "tour-date", key, encode(effect), now),
                    )
                    banner = (
                        f"已增加1张档期，当前{current + 1}/{TOUR_TICKET_CAP}。巡演档期券剩余{remaining[0]}张。"
                    )
                else:
                    await self.coupons.select(session, identity.player_id, ticket, now)
                    banner = (
                        f"已选择{ACTIVITY_REWARDS[ticket]['name']}，尚未扣券。" + ACTIVITY_REWARDS[ticket]["effect"]
                    )
            elif not query:
                raise DomainValidationError("未知奖励操作。" + "\n".join(HELP))
            view = await self.bag(session, identity, int(action) if action.isdecimal() and len(action) < 6 else 1)
            view = replace(view, banner=banner)
            if not key:
                return DispatchResult(view)
            reserved = await receipts.reserve(
                session,
                idempotency_key=key,
                scope_id=identity.scope.value,
                player_id=identity.player_id,
                command_name=command,
                request_fingerprint=request_fingerprint({"text": text}),
                result_type="achievement-reward",
                result_object_id=key,
                result_json=encode({"view": view.payload()}),
                text_summary=view.text(),
                now=now,
                catch_quota_cost=0,
            )
            return DispatchResult(view, reserved.receipt)

    async def bag(self, session, identity, page: int):
        rows = await self.repo.reward_rows(session, player_id=identity.player_id)
        rows = [
            r
            for r in rows
            if r["reward_id"] in ACTIVITY_REWARDS
            and not ACTIVITY_REWARDS[r["reward_id"]].get("retired")
            and r["quantity"] > 0
        ]
        count = max(1, (len(rows) + 7) // 8)
        page = max(1, min(page, count))
        selected = await self.coupons.selected(session, identity.player_id)
        panels = (
            Panel(
                "已选活动券",
                tuple(
                    Line(
                        ACTIVITY_REWARDS[v["ticket_id"]]["name"],
                        "待下一次适用操作",
                        ACTIVITY_REWARDS[v["ticket_id"]]["effect"],
                    )
                    for v in selected.values()
                ),
            ),
            Panel(
                "奖励库存",
                tuple(
                    Line(
                        ACTIVITY_REWARDS[r["reward_id"]]["name"],
                        f"×{r['quantity']}",
                        ACTIVITY_REWARDS[r["reward_id"]].get(
                            "effect", "纯外观" if r["reward_type"] in {"title", "frame", "badge"} else "见奖励说明"
                        ),
                    )
                    for r in rows[(page - 1) * 8 : page * 8]
                ),
            ),
        )
        return DispatchView(
            "成就奖励行李箱",
            safe_display_name(identity.display_name, identity.user_id),
            subtitle="PiG Dream! · 三章同行",
            presentation="item-bag",
            panels=panels,
            hints=HELP,
            page=page,
            page_count=count,
        )
