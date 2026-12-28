"""管理员补发 SP。回执归操作人，实例、成就和奖励归本群目标玩家。"""

from __future__ import annotations

from functools import partial
from pathlib import Path

from ..domain.errors import DomainValidationError
from ..domain.models import CommandIdentity
from ..domain.ports import MessageKeyFactory
from ..domain.sp_bands import SP_BANDS
from ..infrastructure.repositories.sp_desserts import prepare_dessert, record_dessert
from . import achievements
from .administration import AdminCommandResult, AdministrationService
from .command_state import iso_timestamp
from .sp_catch import _available, insert_sp_pig

_COMMAND = "pig-catcher.admin-grant-sp"


def _bands_in_order(bands: tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(bands, tuple) and all(isinstance(b, str) and b in SP_BANDS for b in bands):
        if len(bands) == 1:
            return bands
        if len(bands) == len(SP_BANDS) and set(bands) == set(SP_BANDS):
            return tuple(SP_BANDS)
    raise DomainValidationError("请选择一个有效的 SP 乐队，或填写「全部」领取十团各一只。")


def _check_assets(bands: tuple[str, ...], templates: dict, root: Path) -> None:
    from ..rendering.sp_stage import stage_asset

    for band in bands:
        spec = SP_BANDS[band]
        source = templates.get(spec.template_id)
        if (
            not source
            or source["consent_status"] != "not-required"
            or not _available(source, root)
            or not all(stage_asset(band, name) for name in ("pig.png", "pig.gif", "debut.gif", "dish.png", "dish.gif"))
        ):
            raise DomainValidationError(f"{spec.pig_name} 的素材缺失或未启用，本次未发放。")


def _summary(detail: dict) -> str:
    lines = [f"【猪管·发放 SP 完成】{detail['target_display_name']} 获得 {len(detail['grants'])} 只六星 SP，已收藏。"]
    for grant in detail["grants"]:
        line = f"{grant['name']} · 收藏号 {grant['edition_number']:08d}"
        if gift := grant.get("dessert"):
            line += f" · 首获赠藏品美食 {gift['name']}#{gift['short_code']}"
        lines.append(line)
    if any(g["first"] for g in detail["grants"]):
        lines.append("首获已解锁成就、整套装扮和本团巡演加成。用 /猪猪成就 SP乐队 查看。")
    lines.append(f"审计号：{detail['audit_event_id']}")
    return "\n".join(lines)


async def grant_sp(
    service: AdministrationService,
    identity: CommandIdentity,
    *,
    target_user_id: str,
    bands: tuple[str, ...],
    data_dir: Path | None,
) -> AdminCommandResult:
    selected = _bands_in_order(bands)
    target_id = service._normalize_target_user_id(identity, target_user_id)
    if ":" in target_id:
        raise DomainValidationError("请指定当前群的一位玩家。")
    key = MessageKeyFactory.build(identity, _COMMAND)
    request = {"command_version": 1, "target_user_id": target_id, "bands": list(selected)}
    scope = identity.scope.value
    now = iso_timestamp(service.clock.now())
    async with service.database.transaction() as session:
        existing = await service.receipt_repository.get_by_key(session, key)
        if existing is not None:
            return service._existing_result(existing, identity=identity, command_name=_COMMAND, request_payload=request)
        await service.framework_repository.touch_identity(session, identity=identity, now=now)
        target = await service._require_target_player(session, identity=identity, platform_user_id=target_id)
        player = str(target["player_id"])
        rows = await service.gameplay_repository.list_drawable_pig_templates(session, scope_id=scope)
        templates = {row["template_id"]: row for row in rows}
        _check_assets(selected, templates, (data_dir or service.database.path.parent).resolve())
        audit_id = service.id_factory()
        grants = []
        for band in selected:
            spec = SP_BANDS[band]
            grant = {"band": band, "name": spec.pig_name, "template_id": spec.template_id}
            await insert_sp_pig(
                session,
                scope_id=scope,
                player_id=player,
                now=now,
                template=templates[spec.template_id],
                draw=grant,
                repository=service.gameplay_repository,
                new_id=service.id_factory,
                new_code=partial(service._unique_short_code, requested=None),
                admin_source={
                    "source": "admin-sp-grant",
                    "actor_user_id": identity.user_id,
                    "band": band,
                    "audit_event_id": audit_id,
                },
            )
            if grant["first"]:
                pig_id = grant["pig_instance_id"]
                gift = await prepare_dessert(
                    session,
                    player_id=player,
                    scope_id=scope,
                    band=band,
                    period="first",
                    source_id=f"admin-sp:{pig_id}",
                    pig_id=pig_id,
                    now=now,
                )
                if not gift:
                    raise DomainValidationError("首获记录与甜品记录不符，本次未发放。")
                grant["dessert"] = gift
            grants.append(grant)

        detail = {
            "audit_event_id": audit_id,
            "target_player_id": player,
            "target_display_name": str(target["display_name"]) or "未命名群友",
            "grants": grants,
        }
        await service.repository.insert_audit_event(
            session,
            audit_event_id=audit_id,
            scope_id=scope,
            actor_user_id=identity.user_id,
            action="admin-sp-granted",
            object_type="player",
            object_id=player,
            detail_json=service._json(detail),
            now=now,
        )
        receipt = await service._reserve_receipt(
            session,
            identity=identity,
            idempotency_key=key,
            command_name=_COMMAND,
            request_payload=request,
            result_type="admin-sp-grant",
            result_object_id=audit_id,
            result_payload=detail,
            text_summary=_summary(detail),
            now=now,
            catch_quota_cost=0,
        )
        # 先有可验证的整单回执与审计，才允许逐团记账并解锁首获奖励。
        for grant in grants:
            await session.execute(
                """INSERT INTO sp_admin_grants(pig_instance_id,receipt_id,scope_id,player_id,band,is_first)
                   VALUES(?,?,?,?,?,?)""",
                (grant["pig_instance_id"], receipt.receipt_id, scope, player, grant["band"], grant["first"]),
            )
            if grant["first"]:
                await record_dessert(session, grant["dessert"]["food_instance_id"])
                if not await achievements.grant_sp_achievement(session, receipt=receipt, band=grant["band"]):
                    raise DomainValidationError("首获成就已存在，本次未发放。")
    return AdminCommandResult(receipt, True, "sp-grant", 1)
