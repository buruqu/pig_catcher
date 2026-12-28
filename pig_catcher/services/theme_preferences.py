"""按本群玩家保存背景选择，使用已提交的设置回执作为持久化记录。"""

from __future__ import annotations

import json

from ..domain.errors import DomainValidationError
from ..domain.models import CommandIdentity, CommandReceipt
from ..domain.ports import MessageKeyFactory, SystemClock
from ..domain.theme import THEME_COMMAND_NAME, THEME_LABELS, theme_mode
from ..infrastructure.database import PigCatcherDatabase
from ..infrastructure.repositories import AchievementRepository, FrameworkRepository, ReceiptRepository
from .command_state import iso_timestamp, validate_existing_receipt
from .receipts import request_fingerprint


class ThemePreferenceService:
    def __init__(self, database: PigCatcherDatabase) -> None:
        self.database = database

    async def get(self, player_id: str) -> str:
        """与图卡使用同一份外观投影，未设置时延续舞台版。"""
        async with self.database.transaction(immediate=False) as session:
            rows = await AchievementRepository().cosmetic_rows(session, player_ids=(player_id,))
        return theme_mode(rows.get(player_id, {}).get("theme_mode"))

    async def set_mode(self, identity: CommandIdentity, mode: str) -> CommandReceipt:
        if not isinstance(mode, str) or mode not in THEME_LABELS:
            raise DomainValidationError("请选择经典、舞台或自动。发 /主题背景 查看预览。")
        key = MessageKeyFactory.build(identity, THEME_COMMAND_NAME)
        payload = {"mode": mode}
        receipts = ReceiptRepository()
        async with self.database.transaction() as session:
            previous = await receipts.get_by_key(session, key)
            if previous:
                validate_existing_receipt(
                    previous, identity=identity, command_name=THEME_COMMAND_NAME, request_payload=payload
                )
                return previous

            # 仅建立必要的身份和档案，不触发派遣结算、战斗过期或成就补发。
            now = iso_timestamp(SystemClock().now())
            framework = FrameworkRepository()
            await framework.ensure_scope(
                session, scope=identity.scope, group_name=identity.group_name, stream_id=identity.stream_id, now=now
            )
            await framework.ensure_player(session, identity=identity, now=now)
            await AchievementRepository().ensure_profile(session, player_id=identity.player_id, now=now)
            summary = f"本群主题背景已设为「{THEME_LABELS[mode]}」。"
            if mode == "auto":
                summary += "日常用经典，个人档案和稀有猪展示用舞台。"
            summary += "未佩戴 SP 边框或像素存档框时只保存偏好，佩戴后生效。"
            result = await receipts.reserve(
                session,
                idempotency_key=key,
                scope_id=identity.scope.value,
                player_id=identity.player_id,
                command_name=THEME_COMMAND_NAME,
                request_fingerprint=request_fingerprint(payload),
                result_type="theme",
                result_object_id=mode,
                result_json=json.dumps(payload),
                text_summary=summary,
                now=now,
                catch_quota_cost=0,
            )
            return result.receipt
