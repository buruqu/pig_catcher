"""从当前 Schema 空库验证糖醋排骨、时段额度和全群奖励。"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from pig_catcher.config.model import CatchingSection, CookingSection, EconomySection
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.domain.models import CommandIdentity, ScopeKey
from pig_catcher.infrastructure.database import PigCatcherDatabase
from pig_catcher.infrastructure.repositories import EconomyRepository, FrameworkRepository
from pig_catcher.services import CatchQuotaResetService, EconomyService, GameplayService
from pig_catcher.services.command_state import iso_timestamp
from pig_catcher.services.gameplay import DailyCatchLimitError

NOW = datetime(2026, 12, 14, 4, 1, tzinfo=UTC)
STAMP = iso_timestamp(NOW)
ACTOR = CommandIdentity(ScopeKey("qq", "group"), "stream", "player", "小猪", "actor")
PEER = replace(ACTOR, user_id="other", display_name="群友", message_id="other")
OUTSIDER = replace(ACTOR, scope=ScopeKey("qq", "separate"), stream_id="remote")
PARAMS = {
    "count": 1,
    "group_coin": 1007,
    "group_dedicated_catches": 10,
    "five_star_multiplier": 1.007,
    "six_star_multiplier": 1.007,
    "hidden_boost_chance_percent": 10,
    "hidden_five_star_multiplier": 10.04,
    "hidden_six_star_multiplier": 10.04,
}


@pytest.fixture
async def game(tmp_path: Path):
    db = PigCatcherDatabase(tmp_path / "test.sqlite3")
    await db.open()
    try:
        async with db.transaction() as s:
            for who in (ACTOR, PEER, OUTSIDER):
                await FrameworkRepository().touch_identity(s, identity=who, now=STAMP)
            await s.execute(
                """INSERT INTO asset_manifest_imports
                   VALUES('fixture','fixture',4,'test','test',2,'active',?)""",
                (STAMP,),
            )
            await s.execute(
                """INSERT INTO food_templates(
                     template_id, catalog_hash, display_name, rarity, scope_type, description, image_relpath,
                     image_sha256, image_fit, source_label, license, consent_status, created_at, updated_at,
                     effect_id, effect_params_json
                   ) VALUES('ribs','fixture','糖醋排骨',6,'group','test','test.png',
                       'x','contain','test','test','granted',?,?,'quota-reset',?)""",
                (STAMP, STAMP, json.dumps(PARAMS)),
            )
            await s.execute(
                """INSERT INTO scope_food_templates(
                       scope_id,template_id,authorized,consent_status,created_at,updated_at
                   )
                   VALUES(?,'ribs',1,'granted',?,?)""",
                (ACTOR.scope.value, STAMP, STAMP),
            )
            await s.execute(
                """INSERT INTO pig_templates(
                     template_id, catalog_hash, display_name, rarity, scope_type, description, image_relpath,
                     image_sha256, image_fit, length_min, length_max, weight_min, weight_max, fat_profile,
                     source_label, license, consent_status, created_at, updated_at
                   ) VALUES('pig','fixture','小猪',4,'common','test','test.png','x','contain',20,30,10,20,
                            'balanced','test','test','not-required',?,?)""",
                (STAMP, STAMP),
            )
            for index in range(2):
                await s.execute(
                    """INSERT INTO food_instances(
                         food_instance_id, short_code, scope_id, owner_player_id, template_id, template_version,
                         rarity, display_name_snapshot, portion_weight, fat_category, official_value, effect_id,
                         effect_params_json, ruleset_version, random_snapshot_json, state, acquired_at, updated_at
                       ) VALUES(?,?,?,?,'ribs',1,6,'糖醋排骨',1,'balanced',25000,
                                'quota-reset',?,83,'{}','active',?,?)""",
                    (
                        f"food{index}",
                        f"TEST{index}",
                        ACTOR.scope.value,
                        ACTOR.player_id,
                        json.dumps(PARAMS),
                        STAMP,
                        STAMP,
                    ),
                )
        clock = SimpleNamespace(now=lambda: NOW)
        service = CatchQuotaResetService(
            db,
            refresh_hours=(0, 9, 12, 19),
            timezone_name="Asia/Shanghai",
            window_limit=5,
            clock=clock,
        )
        economy = EconomyService(db, CookingSection(), EconomySection(), clock=clock)
        gameplay = GameplayService(
            db,
            CatchingSection(cooldown_seconds=0, daily_limit=5),
            random_source=SimpleNamespace(random=lambda: 0.2),
            clock=clock,
        )
        yield SimpleNamespace(db=db, service=service, economy=economy, catch=gameplay.catch, clock=clock)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_ineligible_missing_or_expired_chance_never_backs_up(game, tmp_path: Path) -> None:
    await game.economy.eat(ACTOR, "糖醋排骨#TEST0")
    async with game.db.transaction() as s:
        await s.execute("UPDATE player_food_effects SET expires_at=?", (STAMP,))
    for who in (OUTSIDER, PEER, ACTOR):
        with pytest.raises(DomainValidationError, match="没有可用"):
            await game.service.reset_from_quota_chance(data_dir=tmp_path, identity=who)
    assert not list((tmp_path / "backups").glob("*"))
    assert not await game.db.fetch_all("SELECT * FROM group_food_effects")


@pytest.mark.asyncio
async def test_concurrent_duplicates_and_restart_only_reward_once(game, tmp_path: Path) -> None:
    await game.economy.eat(ACTOR, "糖醋排骨#TEST0")
    operations = [game.service.reset_from_quota_chance(data_dir=tmp_path, identity=ACTOR) for _ in range(3)]
    results = await asyncio.gather(*operations)
    assert sum(r.receipt_created for r in results) == 1
    assert len({r.audit_event_id for r in results}) == 1
    assert [r.group_rewarded_players for r in results] == [2, 2, 2]
    assert len(list((tmp_path / "backups").glob("*.sqlite3"))) == 1
    await game.db.close()
    await game.db.open()
    replay = await game.service.reset_from_quota_chance(data_dir=tmp_path, identity=ACTOR)
    assert not replay.receipt_created and replay.backup_path == results[0].backup_path
    assert replay.group_effect_expires_at == "2026-12-15T04:00:00.000Z"
    rows = await game.db.fetch_all("SELECT player_id, amount FROM currency_ledger WHERE amount=1007")
    assert sorted(tuple(row) for row in rows) == sorted([(ACTOR.player_id, 1007), (PEER.player_id, 1007)])
    assert tuple(await game.db.fetch_one("SELECT SUM(consumed_uses) FROM player_food_effects")) == (1,)
    assert not await game.db.fetch_all("PRAGMA foreign_key_check")


@pytest.mark.asyncio
async def test_same_second_resets_have_distinct_recovery_files_and_both_grants_work(game, tmp_path: Path) -> None:
    results = []
    for index in range(2):
        who = replace(ACTOR, message_id=f"request-{index}")
        await game.economy.eat(who, f"糖醋排骨#TEST{index}")
        results.append(await game.service.reset_from_quota_chance(data_dir=tmp_path, identity=who))
    assert results[0].backup_path != results[1].backup_path
    for index, result in enumerate(results):
        db = PigCatcherDatabase(result.backup_path)
        await db.open()
        try:
            assert tuple(await db.fetch_one("SELECT COUNT(*) FROM group_food_effects")) == (index,)
        finally:
            await db.close()
    for index in range(21):
        result = await game.catch(replace(PEER, message_id=f"bonus-{index}"))
        assert result.quota_exempt_catch == (index < 20)
        assert result.daily_count == (0 if index < 20 else 1)
    usage = await game.db.fetch_all("SELECT consumed_uses FROM group_food_effect_usage")
    assert [row[0] for row in usage] == [10, 10]


@pytest.mark.asyncio
async def test_transferred_limit_does_not_grow_with_usage(game) -> None:
    async with game.db.transaction() as s:
        await EconomyRepository().create_catch_window_transfer(
            s,
            player_id=ACTOR.player_id,
            scope_id=ACTOR.scope.value,
            source_food_instance_id="food0",
            blocked_window_start=iso_timestamp(NOW - timedelta(hours=3, minutes=1)),
            blocked_window_end=iso_timestamp(NOW - timedelta(minutes=1)),
            target_window_start=iso_timestamp(NOW - timedelta(minutes=1)),
            target_window_end=iso_timestamp(NOW + timedelta(hours=6, minutes=59)),
            transferred_uses=5,
            fixed_weights_json="[0,0,0,42,40,18]",
            now=STAMP,
        )
    for index in range(10):
        result = await game.catch(replace(ACTOR, message_id=f"catch-{index}"))
        assert (result.daily_count, result.daily_limit) == (index + 1, 10)
    with pytest.raises(DailyCatchLimitError, match="10/10"):
        await game.catch(replace(ACTOR, message_id="exhausted"))
