"""对战仓储；调用者拥有事务，不提交、不渲染、不调用网络。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from ...domain.battle import dumps, loads
from ...domain.battle_catalog import (
    BATTLE_FACT_VERSION,
    DAILY_BATTLE_ROLE_LIMIT,
    FIGHTERS_BY_TEMPLATE,
    LOOT_ATTEMPTS,
    TOOLS_BY_ID,
    BattleError,
)
from ...domain.dispatch import safe_display_name
from ...domain.models import CommandIdentity
from ...domain.selectors import parse_asset_selector
from ..database import DatabaseSession
from .achievement_coupons import AchievementCouponRepository
from .asset_aliases import resolve_owned_selector
from .dispatch import DispatchRepository, iso_ms, timestamp_ms
from .economy import EconomyRepository


def beijing_day(now_ms: int) -> str:
    return datetime.fromtimestamp(now_ms / 1000, timezone(timedelta(hours=8))).date().isoformat()


class BattleRepository:
    async def fact(
        self,
        session: DatabaseSession,
        player_id: str,
        scope_id: str,
        source_id: str,
        subevent: str,
        now_ms: int,
        payload: dict,
    ) -> None:
        key = hashlib.sha256(f"{player_id}|battle|{source_id}|{subevent}".encode()).hexdigest()
        encoded = dumps(payload)
        old = await session.fetch_one("SELECT payload_json FROM activity_facts WHERE fact_key=?", (key,))
        if old:
            if old[0] != encoded:
                raise BattleError("对战事实与原操作不一致。")
            return
        await session.execute(
            "INSERT INTO activity_facts VALUES(?,?,?,?,?,?,?,?,?)",
            (key, player_id, scope_id, "battle", source_id, subevent, BATTLE_FACT_VERSION, now_ms, encoded),
        )

    async def quota_generation(self, session: DatabaseSession, player_id: str, day: str) -> int:
        row = await session.fetch_one(
            "SELECT generation FROM battle_daily_quota_state WHERE player_id=? AND day=?",
            (player_id, day),
        )
        return int(row[0]) if row else 0

    async def quota_used(self, session: DatabaseSession, player_id: str, day: str, role: str) -> bool:
        return await self.quota_use_count(session, player_id, day, role) >= DAILY_BATTLE_ROLE_LIMIT

    async def quota_use_count(self, session: DatabaseSession, player_id: str, day: str, role: str) -> int:
        generation = await self.quota_generation(session, player_id, day)
        if generation == 0:
            row = await session.fetch_one(
                "SELECT 1 FROM battle_daily_uses WHERE player_id=? AND day=? AND role=?",
                (player_id, day, role),
            )
        else:
            row = await session.fetch_one(
                """SELECT 1 FROM battle_daily_reuses
                WHERE player_id=? AND day=? AND role=? AND generation=?""",
                (player_id, day, role, generation),
            )
        second = await session.fetch_one(
            "SELECT 1 FROM battle_daily_second_uses WHERE player_id=? AND day=? AND role=? AND generation=?",
            (player_id, day, role, generation),
        )
        return int(row is not None) + int(second is not None)

    async def used_roles(self, session: DatabaseSession, player_id: str, day: str) -> set[str]:
        return {
            role
            for role in ("initiator", "opponent")
            if await self.quota_use_count(session, player_id, day, role)
        }

    async def record_quota_use(
        self,
        session: DatabaseSession,
        *,
        player_id: str,
        scope_id: str,
        day: str,
        role: str,
        battle_id: str,
        now_ms: int,
    ) -> None:
        generation = await self.quota_generation(session, player_id, day)
        count = await self.quota_use_count(session, player_id, day, role)
        if count >= DAILY_BATTLE_ROLE_LIMIT:
            raise BattleError("今日该方向的2次对战额度已用完。")
        if count:
            await session.execute(
                "INSERT INTO battle_daily_second_uses VALUES(?,?,?,?,?,?,?)",
                (player_id, scope_id, day, role, generation, battle_id, now_ms),
            )
            return
        if generation == 0:
            await session.execute(
                """INSERT INTO battle_daily_uses(player_id,day,role,battle_id)
                VALUES(?,?,?,?)""",
                (player_id, day, role, battle_id),
            )
            return
        await session.execute(
            """INSERT INTO battle_daily_reuses(
                player_id,scope_id,day,role,generation,battle_id,occurred_ms
            ) VALUES(?,?,?,?,?,?,?)""",
            (player_id, scope_id, day, role, generation, battle_id, now_ms),
        )

    async def reset_quota_generation(
        self,
        session: DatabaseSession,
        *,
        player_id: str,
        scope_id: str,
        day: str,
        reset_audit_id: str,
        now_ms: int,
    ) -> tuple[int, set[str]]:
        used_before = await self.used_roles(session, player_id, day)
        generation = await self.quota_generation(session, player_id, day)
        if generation == 0:
            next_generation = 1
            await session.execute(
                """INSERT INTO battle_daily_quota_state(
                    player_id,day,scope_id,generation,reset_audit_id,updated_ms
                ) VALUES(?,?,?,?,?,?)""",
                (player_id, day, scope_id, next_generation, reset_audit_id, now_ms),
            )
        else:
            next_generation = generation + 1
            await session.execute(
                """UPDATE battle_daily_quota_state
                SET generation=?,reset_audit_id=?,updated_ms=?
                WHERE player_id=? AND day=? AND scope_id=?""",
                (next_generation, reset_audit_id, now_ms, player_id, day, scope_id),
            )
        return next_generation, used_before

    async def profile(self, session: DatabaseSession, player_id: str) -> dict:
        await session.execute("INSERT INTO battle_profiles(player_id) VALUES(?) ON CONFLICT DO NOTHING", (player_id,))
        return dict(await session.fetch_one("SELECT * FROM battle_profiles WHERE player_id=?", (player_id,)))

    async def member(self, session: DatabaseSession, player_id: str, pig_id: str, *, available: bool = False) -> dict:
        member = await DispatchRepository().member(session, player_id, pig_id)
        definition = FIGHTERS_BY_TEMPLATE.get(member["template_id"])
        if definition is None:
            raise BattleError("目前只有宿傩猪、五条猪、撅撅猪、达妮娅猪、阿萨姆猪和熠～噜猪拥有战斗盘。")
        if available:
            if member["locked_trade_id"] or member["busy_purpose"]:
                raise BattleError("战斗猪正被派遣、巡演、对战或交易占用，请先结束对应活动。")
        level = await session.fetch_one("SELECT level FROM battle_training WHERE pig_instance_id=?", (pig_id,))
        member.update(
            fighter_id=definition.fighter_id,
            level=int(level[0]) if level else 0,
            trait_bonus=int((member["size_q"] + member["weight_q"]) / 2 >= 0.75),
        )
        return member

    async def select(self, session: DatabaseSession, identity: CommandIdentity, selector_text: str) -> dict:
        if not selector_text:
            profile = await self.profile(session, identity.player_id)
            if not profile["pig_instance_id"]:
                raise BattleError(
                    "请先 /战斗猪 设置 宿傩猪、五条猪、撅撅猪、达妮娅猪、"
                    "阿萨姆猪或熠～噜猪；+0即可参战。"
                )
            return await self.member(session, identity.player_id, profile["pig_instance_id"], available=True)
        selector = await resolve_owned_selector(
            session, player_id=identity.player_id, selector=parse_asset_selector(selector_text), pig=True,
        )
        clause = "AND p.short_code=? COLLATE NOCASE" if selector.short_code else "AND p.is_favorite=0"
        params = [identity.player_id, identity.scope.value, selector.name, "".join(selector.name.split())]
        if selector.short_code:
            params.append(selector.short_code)
        row = await session.fetch_one(
            f"""SELECT p.pig_instance_id FROM pig_instances p WHERE p.owner_player_id=? AND p.scope_id=?
            AND p.state='active' AND p.locked_trade_id IS NULL
            AND (p.display_name_snapshot=? OR REPLACE(REPLACE(p.display_name_snapshot,' ',''),'　','')=? COLLATE NOCASE)
            AND NOT EXISTS(SELECT 1 FROM asset_occupancies o WHERE o.pig_instance_id=p.pig_instance_id)
            {clause} ORDER BY p.official_value,p.acquired_at,p.pig_instance_id LIMIT 1""",
            params,
        )
        if not row:
            raise BattleError("找不到空闲战斗猪；名称选最低价值非收藏猪，收藏猪请明确输入全名#编号。")
        return await self.member(session, identity.player_id, row[0], available=True)

    async def protect(self, session: DatabaseSession, player_id: str, scope_id: str, pig_id: str) -> None:
        await session.execute(
            """INSERT INTO battle_protections VALUES(?,?,?,1) ON CONFLICT(pig_instance_id)
            DO UPDATE SET player_id=excluded.player_id,scope_id=excluded.scope_id,protected=1""",
            (pig_id, player_id, scope_id),
        )

    async def candidate(
        self, session: DatabaseSession, player_id: str, scope_id: str, preferred: str = "", *, form: str | None = None
    ) -> str:
        """只从本群空闲、非收藏、可展示的战斗猪中选择；临时参战也须遵守西西猪的手动选形态规则。"""
        templates = tuple(
            template for template, fighter in FIGHTERS_BY_TEMPLATE.items()
            if fighter.fighter_id != "xixi" or form in {None, "xixi-celestial"}
        )
        row = await session.fetch_one(
            f"""SELECT p.pig_instance_id FROM pig_instances p
            JOIN pig_templates t ON t.template_id=p.template_id
            LEFT JOIN battle_training b ON b.pig_instance_id=p.pig_instance_id
            WHERE p.owner_player_id=? AND p.scope_id=? AND p.state='active'
            AND p.locked_trade_id IS NULL AND p.is_favorite=0
            AND p.template_id IN ({",".join("?" for _ in templates)})
            AND NOT EXISTS(SELECT 1 FROM asset_occupancies o WHERE o.pig_instance_id=p.pig_instance_id)
            AND (t.scope_type='common' OR EXISTS(SELECT 1 FROM scope_pig_templates s
                WHERE s.scope_id=p.scope_id AND s.template_id=p.template_id
                AND s.authorized=1 AND s.consent_status='granted'))
            ORDER BY (p.pig_instance_id=?) DESC,COALESCE(b.level,0) DESC,
            p.official_value,p.acquired_at,p.pig_instance_id LIMIT 1""",
            (player_id, scope_id, *templates, preferred or ""),
        )
        return row[0] if row else ""

    async def snapshot(
        self, session: DatabaseSession, player_id: str, scope_id: str, now_ms: int, *, temporary: bool = False
    ) -> dict:
        row = await session.fetch_one("SELECT * FROM players WHERE player_id=? AND scope_id=?", (player_id, scope_id))
        if not row:
            raise BattleError("只能挑战本群已设置战斗猪的另一位玩家。")
        await DispatchRepository().settle_elapsed(session, player_id, iso_ms(now_ms))
        profile = await session.fetch_one("SELECT * FROM battle_profiles WHERE player_id=?", (player_id,))
        if not profile:
            profile = {"pig_instance_id": None, "tool_id": "", "battle_form_id": "", "revision": 1}
        name = safe_display_name(row["display_name"], row["platform_user_id"])
        pig_id = profile["pig_instance_id"]
        if temporary:
            pig_id = await self.candidate(session, player_id, scope_id, pig_id, form=profile["battle_form_id"])
            if not pig_id:
                raise BattleError(
                    f"{name}没有可临时参战的空闲非收藏猪。请用 /战斗猪 查看候选，西西猪需先选形态，收藏猪需手动指定。"
                )
        elif not pig_id:
            raise BattleError(f"{name}还没有设置战斗猪。可发 /比划比划 自动 @群友 临时选猪。")
        member = await self.member(session, player_id, pig_id, available=True)
        form = profile["battle_form_id"]
        if member["fighter_id"] == "xixi" and form != "xixi-celestial":
            raise BattleError("西西猪参战前，请先发送 /战斗猪 形态 西天帝；原型战斗盘尚未开放。")
        tool = "" if temporary else profile["tool_id"]
        if tool:
            balance = await session.fetch_one(
                "SELECT quantity FROM battle_tools WHERE player_id=? AND tool_id=?", (player_id, tool)
            )
            if tool not in TOOLS_BY_ID or not balance or balance[0] < 1:
                raise BattleError("已选择的对战器具不足，请先到 /猪猪商城 对战 购买或 /战斗猪 器具 无。")
        return {
            **member,
            **({"battle_form_id": form} if member["fighter_id"] == "xixi" else {}),
            **({"temporary": True} if temporary else {}),
            "player_id": player_id,
            "player_name": name,
            "tool_id": tool,
            "profile_revision": profile["revision"],
            "achievement_coupons": {}
            if temporary
            else await AchievementCouponRepository().selected(session, player_id, ("battle-visual",)),
            "coupon_preview": []
            if temporary
            else await AchievementCouponRepository().preview(session, player_id, ("battle-visual",)),
        }

    @staticmethod
    def fingerprint(snapshot: dict) -> dict:
        result = {
            key: snapshot[key]
            for key in (
                "pig_instance_id",
                "template_id",
                "level",
                "trait_bonus",
                "size_value",
                "weight_value",
                "tool_id",
                "profile_revision",
                "achievement_coupons",
            )
        }
        if snapshot.get("temporary"):
            result["temporary"] = True
        return result

    async def spend(
        self, session: DatabaseSession, identity: CommandIdentity, costs: dict, key: str, now_ms: int
    ) -> None:
        coins = costs.get("coins")
        if set(costs) != {"coins"} or type(coins) is not int or coins < 0:
            raise BattleError("强化费用已变化，请重新预览。")
        if coins:
            balance = await EconomyRepository().apply_currency_change(
                session,
                player_id=identity.player_id,
                scope_id=identity.scope.value,
                amount=-coins,
                reason_code="battle-training",
                reason_text="战斗猪养成",
                source_object_type="battle",
                source_object_id=key,
                ledger_entry_id=uuid4().hex,
                idempotency_key=f"battle-coins:{key}",
                now=iso_ms(now_ms),
            )
            if balance is None:
                raise BattleError("猪币不足；本次未消耗任何资源。")

    async def tool_change(
        self,
        session: DatabaseSession,
        player_id: str,
        tool: str,
        delta: int,
        *,
        reason: str,
        source: str,
        key: str,
        now_ms: int,
    ) -> None:
        old = await session.fetch_one("SELECT * FROM battle_tool_ledger WHERE entry_key=?", (key,))
        if old:
            if (old["player_id"], old["tool_id"], old["delta"], old["reason"], old["source_id"]) != (
                player_id,
                tool,
                delta,
                reason,
                source,
            ):
                raise BattleError("器具账本与原操作不一致。")
            return
        row = await session.fetch_one(
            "SELECT quantity FROM battle_tools WHERE player_id=? AND tool_id=?", (player_id, tool)
        )
        after = (int(row[0]) if row else 0) + delta
        if after < 0:
            raise BattleError("对战器具数量不足。")
        await session.execute(
            """INSERT INTO battle_tools VALUES(?,?,?) ON CONFLICT(player_id,tool_id)
            DO UPDATE SET quantity=excluded.quantity""",
            (player_id, tool, after),
        )
        await session.execute(
            "INSERT INTO battle_tool_ledger VALUES(?,?,?,?,?,?,?,?)",
            (key, player_id, tool, delta, after, reason, source, now_ms),
        )

    async def active(self, session: DatabaseSession, scope_id: str) -> dict | None:
        row = await session.fetch_one(
            "SELECT * FROM battle_matches WHERE scope_id=? AND status IN('pending','active')", (scope_id,)
        )
        return dict(row) if row else None

    async def has_pending_loot(self, session: DatabaseSession, player_id: str, scope_id: str) -> bool:
        """Return whether the player must settle an older natural-loss reward first."""

        row = await session.fetch_one(
            "SELECT 1 FROM battle_loot WHERE actor_id=? AND scope_id=? AND used<total_uses LIMIT 1",
            (player_id, scope_id),
        )
        return row is not None

    async def expire_scope(self, session: DatabaseSession, scope_id: str, now: str) -> None:
        now_ms = timestamp_ms(now)
        match = await self.active(session, scope_id)
        if match and match["expires_ms"] <= now_ms:
            await self.finish(session, match, loads(match["state_json"]), "expired", now_ms)

    async def finish(
        self,
        session: DatabaseSession,
        match: dict,
        state: dict,
        status: str,
        now_ms: int,
        *,
        winner_id: str | None = None,
    ) -> None:
        if match["status"] not in {"pending", "active"}:
            raise BattleError("对战已经结束。")
        state["status"] = status
        await session.execute(
            """UPDATE battle_matches SET status=?,state_json=?,winner_id=?,finished_ms=? WHERE battle_id=?""",
            (status, dumps(state), winner_id, now_ms, match["battle_id"]),
        )
        if match["status"] == "active":
            for side in state["sides"]:
                snapshot = side["snapshot"]
                tool = snapshot.get("tool_id", "")
                if tool and not side["tool_used"]:
                    await self.tool_change(
                        session,
                        snapshot["player_id"],
                        tool,
                        1,
                        reason="unused-refund",
                        source=match["battle_id"],
                        key=f"battle-refund:{match['battle_id']}:{snapshot['player_id']}",
                        now_ms=now_ms,
                    )
        await session.execute(
            "DELETE FROM asset_occupancies WHERE purpose='battle' AND activity_id=?", (match["battle_id"],)
        )
        for pid in (match["initiator_id"], match["opponent_id"]):
            await self.fact(
                session,
                pid,
                match["scope_id"],
                match["battle_id"],
                "finished",
                now_ms,
                {
                    "status": status,
                    "natural_end": status == "completed" and not state.get("draw", False),
                    "draw": bool(state.get("draw")),
                    "winner_id": winner_id,
                    "state": state,
                    "quota_refund": False,
                },
            )
        if status == "completed" and not state.get("draw"):
            loser = match["opponent_id"] if winner_id == match["initiator_id"] else match["initiator_id"]
            await session.execute(
                """INSERT INTO battle_loot(
                    battle_id,actor_id,recipient_id,scope_id,used,created_ms,total_uses
                ) VALUES(?,?,?,?,0,?,?)""",
                (match["battle_id"], loser, winner_id, match["scope_id"], now_ms, LOOT_ATTEMPTS),
            )
