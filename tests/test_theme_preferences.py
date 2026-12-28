"""背景偏好的持久化、幂等、分群隔离与外观查询。"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from pig_catcher.domain.errors import DomainValidationError, MissingMessageIdError, ReceiptConflictError
from pig_catcher.domain.models import CommandIdentity, ScopeKey
from pig_catcher.infrastructure import PigCatcherDatabase
from pig_catcher.infrastructure.repositories import ReceiptRepository
from pig_catcher.services.achievements import AchievementService
from pig_catcher.services.receipts import ReceiptService
from pig_catcher.services.theme_preferences import THEME_COMMAND_NAME, ThemePreferenceService

PLAYER = CommandIdentity(ScopeKey("qq-official", "group-one"), "room-one", "player", "玩家", "message-one")


@pytest.fixture
async def database(tmp_path):
    db = PigCatcherDatabase(tmp_path / "theme.sqlite3")
    await db.open()
    try:
        yield db
    finally:
        await db.close()


async def test_theme_is_persisted_per_player_and_scope_even_for_first_command(database):
    service = ThemePreferenceService(database)
    other_player = replace(PLAYER, user_id="another-player")
    other_group = replace(PLAYER, scope=ScopeKey("qq-official", "group-two"), stream_id="room-two")
    assert await service.get(PLAYER.player_id) == "stage"
    assert not await database.fetch_all("SELECT 1 FROM players")
    first = await service.set_mode(PLAYER, "classic")
    assert first.command_name == THEME_COMMAND_NAME and first.result_object_id == "classic"
    assert json.loads(first.result_json) == {"mode": "classic"}
    assert "经典" in first.text_summary and "SP 边框" in first.text_summary
    assert await service.get(other_player.player_id) == await service.get(other_group.player_id) == "stage"
    await service.set_mode(other_player, "stage")
    await service.set_mode(other_group, "auto")
    await database.close()
    await database.open()
    service = ThemePreferenceService(database)
    expected = {PLAYER.player_id: "classic", other_player.player_id: "stage", other_group.player_id: "auto"}
    assert {key: await service.get(key) for key in expected} == expected
    achievements = AchievementService(database)
    assert (await achievements.cosmetics_for_player(PLAYER.player_id)).theme_mode == "classic"
    batch = await achievements.cosmetics_for_players(list(expected))
    assert {key: item.theme_mode for key, item in batch.items()} == expected
    assert not await database.fetch_all("SELECT 1 FROM command_receipts WHERE catch_quota_cost<>0")
    assert not await database.fetch_all("SELECT 1 FROM achievement_events")
    assert not await database.fetch_all("SELECT 1 FROM achievement_reward_inventory")
    assert not await database.fetch_all("SELECT 1 FROM currency_ledger")


async def test_replay_concurrency_and_failed_delivery_do_not_change_chosen_theme(database):
    service = ThemePreferenceService(database)
    duplicates = await asyncio.gather(*(service.set_mode(PLAYER, "classic") for _ in range(4)))
    assert len({r.receipt_id for r in duplicates}) == 1
    second = await service.set_mode(replace(PLAYER, message_id="next"), "auto")
    delivery = ReceiptService(database)
    assert await delivery.claim_send(second.receipt_id)
    assert await delivery.mark_failed(second.receipt_id, "offline")
    assert (await service.set_mode(PLAYER, "classic")).receipt_id == duplicates[0].receipt_id
    with pytest.raises(ReceiptConflictError):
        await service.set_mode(PLAYER, "stage")
    assert await service.get(PLAYER.player_id) == "auto"
    assert len(await database.fetch_all("SELECT 1 FROM command_receipts")) == 2


async def test_theme_does_not_re_equip_or_change_assets(database):
    service = ThemePreferenceService(database)
    await service.set_mode(PLAYER, "stage")
    async with database.transaction() as session:
        await session.execute(
            "UPDATE achievement_profiles SET equipped_frame_id='frame-sp-mygo',equipped_title_id='title-sp-mygo', "
            "achievement_points=80 WHERE player_id=?",
            (PLAYER.player_id,),
        )
        await session.execute("UPDATE players SET coin_balance=123 WHERE player_id=?", (PLAYER.player_id,))
    before = dict(await database.fetch_one("SELECT * FROM achievement_profiles"))
    await service.set_mode(replace(PLAYER, message_id="change"), "classic")
    assert dict(await database.fetch_one("SELECT * FROM achievement_profiles")) == before
    assert (await database.fetch_one("SELECT coin_balance FROM players"))[0] == 123
    cosmetics = await AchievementService(database).cosmetics_for_player(PLAYER.player_id)
    assert cosmetics.frame_id == "frame-sp-mygo" and cosmetics.theme_mode == "classic"


async def test_invalid_input_and_failed_reservation_leave_no_profile(database, monkeypatch):
    service = ThemePreferenceService(database)
    for mode in ("", "Classic", "invalid", "stage ", "经典"):
        with pytest.raises(DomainValidationError):
            await service.set_mode(PLAYER, mode)
    with pytest.raises(MissingMessageIdError):
        await service.set_mode(replace(PLAYER, message_id=""), "auto")

    async def fail(*args, **kwargs):
        raise RuntimeError("simulated insert failure")

    monkeypatch.setattr(ReceiptRepository, "reserve", fail)
    with pytest.raises(RuntimeError, match="simulated"):
        await service.set_mode(PLAYER, "classic")
    assert not await database.fetch_all("SELECT 1 FROM players")
    assert not await database.fetch_all("SELECT 1 FROM achievement_profiles")
    assert not await database.fetch_all("SELECT 1 FROM command_receipts")
