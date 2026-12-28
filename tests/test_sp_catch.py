"""真实普通抓猪事务串联巡演机会、SP 奖励、图鉴、装备和重放。"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from pig_catcher.config.model import CatchingSection, CookingSection, EconomySection
from pig_catcher.domain.errors import CookingTemplateError, DailyCatchLimitError
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.tour_catalog import CHARACTERS
from pig_catcher.rendering import pig_card_view
from pig_catcher.services.achievements import AchievementService
from pig_catcher.services.economy import EconomyService
from pig_catcher.services.gameplay import GameplayService, format_catalog_summary, format_pig_detail_summary
from pig_catcher.services.sp_tour import sp_status

from .test_gameplay import MutableClock, SequenceRandom, _catch_rolls, _database_with_catalog, _identity, _pig_entry


@pytest.fixture
async def encounter(tmp_path, monkeypatch):
    db = await _database_with_catalog(tmp_path, [
        _pig_entry("ordinary", rarity=1),
        *[_pig_entry(spec.template_id, rarity=5, display_name=spec.theme) for spec in SP_BANDS.values()],
    ])
    service = GameplayService(
        db, CatchingSection(cooldown_seconds=0), sp_data_dir=tmp_path / "data",
        random_source=SequenceRandom(*(_catch_rolls() * 10)),
        clock=MutableClock(datetime(2026, 7, 28, 4, 0, tzinfo=UTC)),
    )
    identity = _identity()
    await service.sp_catalog(identity)
    async with db.transaction() as session:
        await session.execute(
            """INSERT INTO tour_runs(run_id,player_id,scope_id,definition_version,plans_json,random_seed,
               initial_roster_json,started_ms,stage_count) VALUES('run',?,?,1,'[]','s','{}',1,3)""",
            (identity.player_id, identity.scope.value),
        )
        await session.execute(
            """INSERT INTO sp_tour_batches(run_id,scope_id,player_id,band,rate_bps,granted,remaining)
               VALUES('run',?,?,'mygo',50,5,5)""",
            (identity.scope.value, identity.player_id),
        )
    monkeypatch.setattr("pig_catcher.services.sp_tour.randbelow", lambda n: 0)
    try:
        yield db, service, identity
    finally:
        await db.close()


async def test_bonus_and_outfit_are_atomic_and_replay_safe(encounter):
    db, service, who = encounter
    initial, label = await service.sp_catalog(who)
    assert initial.collected_count == 0 and initial.total_count == 10 and "0.5%" in label
    assert all(not entry.image_relpath for entry in initial.entries)
    hit, replay = await asyncio.gather(service.catch(who), service.catch(who))
    assert hit.receipt_created != replay.receipt_created
    assert hit.sp_draw == replay.sp_draw
    assert hit.sp_draw["first"] and hit.sp_draw["remaining"] == 4
    assert hit.daily_count == 1 and hit.pig.rarity == 1 and hit.coin_reward == 2
    assert "额外获得" in hit.receipt.text_summary and "/佩戴成就 安可·迷星企鹅" in hit.receipt.text_summary
    assert (await db.fetch_one("SELECT COUNT(*) FROM pig_instances"))[0] == 2
    assert (await db.fetch_one("SELECT COUNT(*) FROM sp_tour_draws"))[0] == 1
    spec = SP_BANDS["mygo"]
    sp = await service.pig_detail(who, f"{spec.pig_name}#{hit.sp_draw['short_code']}")
    assert sp.is_favorite and sp.rarity == 6 and sp.rarity_name == "SP 乐队限定"
    assert pig_card_view(sp, mode_label="详情").sp_band == "mygo"
    assert sp.template_id == spec.template_id and sp.media_visible
    assert await service.sp_image(scope_id=who.scope.value, band="mygo") == sp.image_relpath
    assert not await service.sp_image(scope_id="other", band="mygo")
    assert "MyGO!!!!!" in format_pig_detail_summary(sp) and "高松灯" in format_pig_detail_summary(sp)
    again = await service.catch(replace(who, message_id="again"))
    assert not again.sp_draw["first"] and again.sp_draw["short_code"] != hit.sp_draw["short_code"]
    assert "不叠加" in again.receipt.text_summary and again.daily_count == 2
    assert (await db.fetch_one("SELECT COUNT(*) FROM achievement_unlocks WHERE achievement_id='sp-mygo'"))[0] == 1
    assert (await db.fetch_one("SELECT COUNT(*) FROM sp_band_unlocks"))[0] == 1
    achievements = AchievementService(db)
    await achievements.equip_cosmetics_by_achievement(who, spec.achievement)
    outfit = await achievements.cosmetics_for_player(who.player_id)
    assert (outfit.title_id, outfit.frame_id) == (spec.title, "frame-sp-mygo")
    assert "badge-sp-mygo" in outfit.badge_ids
    gallery, label = await service.sp_catalog(who)
    assert gallery.collected_count == 1 and "3 次" in label
    assert "迷星企鹅猪 ×2" in format_catalog_summary(gallery)
    assert (await service.catalog(who, rarity=None, undiscovered_only=False)).collected_count == 1
    for other in (replace(who, user_id="other"), _identity(group_id="other")):
        empty, label = await service.sp_catalog(other)
        assert empty.collected_count == 0 and "0.5%" not in label and "迷星企鹅猪" not in format_catalog_summary(empty)


async def test_sp_cooking_never_consumes_a_collectible(encounter):
    db, service, who = encounter
    hit = await service.catch(who)
    selector = f"{SP_BANDS['mygo'].pig_name}#{hit.sp_draw['short_code']}"
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=service.clock)
    await economy.set_favorite(
        replace(who, message_id="unfavorite"), asset_kind="pig", selector_text=selector, favorite=False
    )
    with pytest.raises(CookingTemplateError, match="SP 乐队猪"):
        await economy.cook(replace(who, message_id="cook"), selector)
    assert (await service.pig_detail(who, selector)).rarity == 6


async def test_failure_rolls_back_bonus_catch_and_ticket(encounter, monkeypatch):
    db, service, who = encounter

    async def fail(*args, **kwargs):
        raise RuntimeError("模拟奖励中断")

    with monkeypatch.context() as patch:
        patch.setattr("pig_catcher.services.achievements.grant_sp_achievement", fail)
        with pytest.raises(RuntimeError, match="模拟奖励中断"):
            await service.catch(who)
    for table in ("pig_instances", "command_receipts", "sp_tour_draws", "sp_band_unlocks"):
        assert (await db.fetch_one(f"SELECT COUNT(*) FROM {table}"))[0] == 0
    assert (await db.fetch_one("SELECT remaining FROM sp_tour_batches"))[0] == 5
    assert (await service.catch(who)).sp_draw["first"]


async def test_sp_unavailable_and_miss_do_not_disturb_regular_rolls(encounter, monkeypatch, tmp_path):
    db, service, who = encounter
    service.sp_data_dir = tmp_path / "not_present"
    assert not (await service.catch(who)).sp_draw
    assert "已保留 5 次" in (await service.sp_catalog(who))[1]
    service.sp_data_dir = tmp_path / "data"
    service.sp_enabled = False
    assert not (await service.catch(replace(who, message_id="disabled"))).sp_draw
    service.sp_enabled = True
    monkeypatch.setattr("pig_catcher.services.sp_tour.randbelow", lambda n: 50)
    for i in range(3):
        hit = await service.catch(replace(who, message_id=f"miss{i}"))
        assert not hit.sp_draw["won"] and hit.sp_draw["remaining"] == 4 - i
        assert "未现身" in pig_card_view(hit.pig, mode_label="抓猪", catch=hit).tutorial_text
    with pytest.raises(DailyCatchLimitError):
        await service.catch(replace(who, message_id="over"))
    async with db.transaction() as s:
        assert (await sp_status(s, scope_id=who.scope.value, player_id=who.player_id))["remaining"] == 2
    assert (await db.fetch_one("SELECT COUNT(*) FROM pig_instances"))[0] == 5


def test_each_stage_is_a_real_character_in_that_band():
    assert len(SP_BANDS) == 10
    for band, spec in SP_BANDS.items():
        assert CHARACTERS[spec.template_id].band == band
