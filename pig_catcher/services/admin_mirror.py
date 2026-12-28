"""定向发放奇镜猪和藏品美食，操作人、获赠人和自然获得记录分开。"""

from __future__ import annotations

from functools import partial

from ..domain.collectible_food import food_label
from ..domain.errors import DomainValidationError
from ..domain.mirror_outfits import MIRROR_SETS
from ..domain.mirrors import ALICE_DISH, MIRRORS
from ..domain.models import CommandIdentity
from ..domain.ports import MessageKeyFactory
from ..infrastructure.database import DatabaseSession
from . import achievements
from .admin_collectibles import issue_admin_food
from .administration import AdminCommandResult, AdministrationService
from .command_state import iso_timestamp
from .mirror_catch import _award, mirror_art


def _ordered(keys: tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(keys, tuple) and all(isinstance(k, str) and k in MIRRORS for k in keys):
        if len(keys) == 1:
            return keys
        if len(keys) == len(MIRRORS) and set(keys) == set(MIRRORS):
            return tuple(MIRRORS)
    raise DomainValidationError("请选择一款奇镜猪，或填写「全部」各发一只。")


async def _pigs(
    service: AdministrationService, session: DatabaseSession, *, keys: tuple[str, ...],
    scope: str, player: str, audit: str, actor: str, now: str,
) -> list[dict]:
    base = await session.fetch_one(
        """SELECT * FROM pig_templates WHERE scope_type='common' AND rarity=1
           AND consent_status='not-required' AND enabled=1
           ORDER BY template_id='pig-r1-basic' DESC,template_id LIMIT 1"""
    )
    if not base:
        raise DomainValidationError("缺少公共猪猪底版，本次未发放。")
    grants = []
    for key in keys:
        spec = MIRRORS[key]
        art = mirror_art("pig-mirror-" + key)
        if not art:
            raise DomainValidationError(f"{spec.name}素材缺失，本次未发放。")
        if key == "alice":
            previous = await session.fetch_one(
                "SELECT 1 FROM achievement_unlocks WHERE player_id=? AND achievement_id='mirror-alice'", (player,)
            )
        else:
            previous = await session.fetch_one(
                """SELECT 1 FROM admin_mirror_grants WHERE player_id=? AND mirror_key=?
                   UNION ALL SELECT 1 FROM mirror_draws WHERE player_id=? AND mirror_key=?
                   AND pig_instance_id IS NOT NULL LIMIT 1""", (player, key, player, key)
            )
        grant = dict(key=key, mirror_key=key, name=spec.name, first=not previous)
        source = dict(source="admin-mirror-grant", actor_user_id=actor, audit_event_id=audit, mirror_key=key)
        if key == "alice":
            source["alice_receiver"] = player
        await _award(
            session, scope_id=scope, player_id=player, draw=grant, now=now,
            repository=service.gameplay_repository, new_id=service.id_factory,
            new_code=partial(service._unique_short_code, requested=None),
            template=dict(base), art=art, mini=False, admin_source=source,
        )
        if key == "alice" and grant["first"]:
            grant["dessert"] = await issue_admin_food(
                session, scope_id=scope, player_id=player, selector=ALICE_DISH, now=now,
                audit_event_id=audit, pig_id=grant["pig_instance_id"],
            )
        grants.append(grant)
    return grants


def _summary(detail: dict, mirror: bool) -> str:
    grants = detail["grants"]
    target = detail["target_display_name"]
    if mirror:
        lines = [f"【猪管·奇镜猪】{target} 获得 {len(grants)} 只六星奇镜猪，已收藏。"]
        for grant in grants:
            lines.append(f"{grant['name']} · 收藏号 {grant['edition_number']:08d}")
            if outfit := MIRROR_SETS.get(grant["key"]):
                if grant["first"]:
                    lines.append(f"首次获得，解锁「{outfit.achievement}」和「{outfit.theme}」套装。")
                if gift := grant.get("dessert"):
                    lines.append(f"附赠藏品美食 {gift['name']}#{gift['short_code']}。")
                lines.append(f"/展示猪猪 {outfit.pig}#{grant['edition_number']:08d} · /佩戴成就 {outfit.pig}")
        if any(grant["key"] in MIRROR_SETS for grant in grants):
            lines.append("切换背景 · /主题背景 舞台 或 /主题背景 经典")
    else:
        gift, = grants
        label = food_label(gift["template_id"], gift["name"])
        lines = [f"【猪管·藏品美食】{target} 获得 {label}#{gift['short_code']}。",
                 f"/吃菜 {label}#{gift['short_code']} · 食用一次后保留收藏。"]
    return "\n".join([*lines, f"审计号：{detail['audit_event_id']}"])


async def grant_special(
    service: AdministrationService, identity: CommandIdentity, *, target_user_id: str,
    keys: tuple[str, ...] | None = None, selector: str = "",
) -> AdminCommandResult:
    mirror = keys is not None
    kind = "mirror" if mirror else "collectible"
    command = f"pig-catcher.admin-grant-{kind}"
    target_id = service._normalize_target_user_id(identity, target_user_id)
    if ":" in target_id:
        raise DomainValidationError("请指定当前群的一位玩家。")
    selected = _ordered(keys) if keys is not None else ()
    name = selector.strip()
    if not mirror and not name:
        raise DomainValidationError("请指定一种藏品美食，例如 /猪管发藏品美食 自己 存档点苏打冻。")
    request = {"command_version": 1, "target_user_id": target_id, "keys": list(selected), "selector": name}
    key = MessageKeyFactory.build(identity, command)
    scope = identity.scope.value
    now = iso_timestamp(service.clock.now())
    async with service.database.transaction() as session:
        existing = await service.receipt_repository.get_by_key(session, key)
        if existing:
            return service._existing_result(existing, identity=identity, command_name=command, request_payload=request)
        await service.framework_repository.touch_identity(session, identity=identity, now=now)
        target = await service._require_target_player(session, identity=identity, platform_user_id=target_id)
        player = str(target["player_id"])
        audit = service.id_factory()
        if mirror:
            grants = await _pigs(
                service, session, keys=selected, scope=scope, player=player,
                actor=identity.user_id, audit=audit, now=now,
            )
        else:
            grants = [await issue_admin_food(
                session, scope_id=scope, player_id=player, selector=name, now=now, audit_event_id=audit,
            )]
        detail = dict(audit_event_id=audit, target_player_id=player,
                      target_display_name=str(target["display_name"]) or "未命名群友", grants=grants)
        await service.repository.insert_audit_event(
            session, audit_event_id=audit, scope_id=scope, actor_user_id=identity.user_id,
            action=f"admin-{kind}-granted", object_type="player", object_id=player,
            detail_json=service._json(detail), now=now,
        )
        receipt = await service._reserve_receipt(
            session, identity=identity, idempotency_key=key, command_name=command, request_payload=request,
            result_type=f"admin-{kind}-grant", result_object_id=audit, result_payload=detail,
            text_summary=_summary(detail, mirror), now=now, catch_quota_cost=0,
        )
        for grant in grants:
            if mirror:
                await session.execute(
                    """INSERT INTO admin_mirror_grants(
                        pig_instance_id,receipt_id,scope_id,player_id,mirror_key,is_first,granted_at)
                        VALUES(?,?,?,?,?,?,?)""",
                    (grant["pig_instance_id"], receipt.receipt_id, scope, player, grant["mirror_key"],
                     grant["first"], now),
                )
                if grant["mirror_key"] == "clock" and grant["first"]:
                    if not await achievements.grant_clock_achievement(session, receipt=receipt):
                        raise DomainValidationError("报时猪首获成就已存在，本次未发放。")
            gift = grant.get("dessert") if mirror else grant
            if gift:
                await session.execute(
                    """INSERT INTO admin_collectible_food_grants(
                        food_instance_id,receipt_id,scope_id,player_id,template_id,band,identity,
                        event_date,pig_instance_id,granted_at) VALUES(?,?,?,?,?,?,?,'',?,?)""",
                    (gift["food_instance_id"], receipt.receipt_id, scope, player, gift["template_id"],
                     gift["band"], gift["identity"], grant.get("pig_instance_id"), now),
                )
                if mirror and not await achievements.grant_admin_alice_achievement(session, receipt=receipt):
                    raise DomainValidationError("首获成就已存在，本次未发放。")
    return AdminCommandResult(receipt, True, f"{kind}-grant", 1)
