"""生日 SP 机会在隔离数据库内独立排队，服从已提交抓猪回执。"""

import asyncio
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from pig_catcher.config.model import CookingSection, EconomySection
from pig_catcher.domain.birthdays import BIRTHDAYS
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.tour_catalog import TourError
from pig_catcher.infrastructure.repositories.birthday_food import grant_birthday_food
from pig_catcher.services.command_state import iso_timestamp
from pig_catcher.services.economy import EconomyService
from pig_catcher.services.sp_tour import consume_sp_chance, grant_birthday_chances, sp_status
from pig_catcher.services.tour_queries import _sp_panel

from .test_dispatch import seed_pigs
from .test_gameplay import MutableClock, SequenceRandom, _catch_rolls
from .test_sp_catch import encounter as encounter


async def _grant(db, who, identity="tomori"):
    """从生日礼物开始，使用真正的食用流程登记机会。"""
    person = BIRTHDAYS[identity]
    event_date = f"2026-{person.month:02d}-{person.day:02d}"
    clock = MutableClock(datetime(2026, person.month, person.day, 4, tzinfo=UTC))
    now = iso_timestamp(clock.now())
    async with db.transaction() as session:
        # 通用 SP 测试夹具使用舞台主题作底版名。生日礼物使用实际成员名。
        await session.execute("UPDATE pig_templates SET display_name=? WHERE template_id=?",
                              (person.pig_name, person.template_id))
    pig, = await seed_pigs(db, who, template_id=person.template_id, count=1)
    async with db.transaction() as session:
        food = await grant_birthday_food(
            session, scope_id=who.scope.value, player_id=who.player_id, pig_instance_id=pig,
            identity=identity, event_date=event_date, now=now,
        )
        food_id = food["food_instance_id"]
        await session.execute(
            """INSERT INTO birthday_gifts(scope_id,player_id,event_date,identity,pig_instance_id,
                                          food_instance_id,band,granted_at) VALUES(?,?,?,?,?,?,?,?)""",
            (who.scope.value, who.player_id, event_date, identity, pig, food_id, person.band, now),
        )
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=clock)
    eater = replace(who, message_id=f"eat-{identity}")
    selector = f"{food['name']}#{food['short_code']}"
    result = await economy.eat(eater, selector)
    assert result.receipt_created and result.effect.granted_uses == 10
    assert not (await economy.eat(eater, selector)).receipt_created
    options = dict(scope_id=who.scope.value, player_id=who.player_id, receipt_id=result.receipt.receipt_id,
                   food_instance_id=food_id, band=person.band, now=now)
    async with db.transaction() as session:
        repeat = await grant_birthday_chances(session, **options)
        assert not repeat["created"] and repeat["granted"] == 10 and repeat["rate_bps"] == 200
    return options


async def test_birthday_priority_first_dessert_and_replay(encounter, monkeypatch):
    db, game, who = encounter
    options = await _grant(db, who)
    rolls = iter((199, 200, 0))
    monkeypatch.setattr("pig_catcher.services.sp_tour.randbelow", lambda n: next(rolls))
    state = await sp_status(db, scope_id=who.scope.value, player_id=who.player_id)
    assert (state["birthday_remaining"], state["tour_remaining"], state["remaining"]) == (10, 5, 15)
    assert state["rate_bps"] == 200 and not state["encore"]
    assert "生日优先" in (await game.sp_catalog(who))[1]
    panel = await _sp_panel(db, who)
    assert "5/35" in panel.caption and "生日" in panel.rows[0].label
    first, replay = await asyncio.gather(game.catch(who), game.catch(who))
    assert first.receipt_created != replay.receipt_created and first.sp_draw == replay.sp_draw
    draw = first.sp_draw
    assert draw["won"] and draw["first"] and draw["edition_number"] == 1 and draw["dessert"]
    assert draw["birthday_receipt_id"] == options["receipt_id"] and not draw["encore"]
    assert "生日" in first.receipt.text_summary and "run_id" not in draw
    miss = await game.catch(replace(who, message_id="miss"))
    assert not miss.sp_draw["won"] and miss.sp_draw["remaining"] == 13
    again = await game.catch(replace(who, message_id="again"))
    assert again.sp_draw["edition_number"] == 2 and not again.sp_draw["first"]
    assert not again.sp_draw.get("dessert")
    gallery, label = await game.sp_catalog(who)
    assert next(e for e in gallery.entries if e.display_name == SP_BANDS["mygo"].pig_name).acquired_count == 2
    assert "生日余 7 次" in label and "巡演余 5 次" in label
    assert (await db.fetch_one("SELECT count(*) FROM sp_dessert_grants"))[0] == 1
    assert (await db.fetch_one("SELECT count(*) FROM achievement_unlocks WHERE achievement_id='sp-mygo'"))[0] == 1
    assert (await db.fetch_one("SELECT count(*) FROM birthday_sp_draws"))[0] == 3
    assert not await db.fetch_all("SELECT * FROM sp_tour_draws")
    assert (await db.fetch_one("SELECT remaining FROM sp_tour_batches"))[0] == 5
    assert not await db.fetch_all("PRAGMA foreign_key_check")


async def test_birthday_fifo_and_ordinary_cap(encounter, monkeypatch):
    db, game, who = encounter
    await _grant(db, who, "kasumi")
    await _grant(db, who, "tomori")
    async with db.transaction() as session:
        await session.execute("UPDATE tour_runs SET status='completed',completed_ms=3 WHERE run_id='run'")
        for index in range(6):
            run = f"tour-{index}"
            await session.execute(
                """INSERT INTO tour_runs(run_id,player_id,scope_id,definition_version,plans_json,
                    random_seed,initial_roster_json,started_ms,stage_count) VALUES(?,?,?,1,'[]','s','{}',1,3)""",
                (run, who.player_id, who.scope.value),
            )
            await session.execute(
                """INSERT INTO sp_tour_batches(run_id,scope_id,player_id,band,rate_bps,granted,remaining)
                   VALUES(?,?,?,'mygo',50,5,5)""", (run, who.scope.value, who.player_id),
            )
            await session.execute("UPDATE tour_runs SET status='completed',completed_ms=3 WHERE run_id=?", (run,))
    state = await sp_status(db, scope_id=who.scope.value, player_id=who.player_id)
    assert (state["remaining"], state["tour_remaining"], state["birthday_remaining"]) == (55, 35, 20)
    assert not (await sp_status(db, scope_id="qq:other", player_id=who.player_id))["remaining"]
    monkeypatch.setattr("pig_catcher.services.sp_tour.randbelow", lambda n: 200)
    game.random_source = SequenceRandom(*(_catch_rolls() * 21))
    for i in range(21):
        game.clock.value += timedelta(hours=6)
        hit = await game.catch(replace(who, message_id=f"try-{i}"))
        assert hit.sp_draw["band"] == ("poppin" if i < 10 else "mygo")
        assert hit.sp_draw["rate_bps"] == (200 if i < 20 else 50)
        assert hit.sp_draw["remaining"] == 54 - i
        if i == 9:
            await db.close()
            await db.open()
    assert (await db.fetch_one("SELECT count(*) FROM birthday_sp_draws"))[0] == 20
    assert (await db.fetch_one("SELECT count(*) FROM sp_tour_draws"))[0] == 1
    assert (await db.fetch_one("SELECT sum(remaining) FROM sp_tour_batches"))[0] == 34


async def test_birthday_invalid_source_duplicate_and_rollback(encounter, monkeypatch):
    db, game, who = encounter
    options = await _grant(db, who)
    async with db.transaction() as session:
        with pytest.raises(TourError):
            await grant_birthday_chances(session, **{**options, "band": "other"})
        with pytest.raises(TourError):
            await grant_birthday_chances(session, **{**options, "player_id": "other"})
        with pytest.raises(sqlite3.IntegrityError):
            await session.execute("DELETE FROM birthday_sp_batches")
        with pytest.raises(sqlite3.IntegrityError):
            await session.execute("INSERT INTO sp_tour_draws VALUES('false','run',0,4,4)")
        with pytest.raises(sqlite3.IntegrityError):
            await session.execute("INSERT INTO birthday_sp_draws VALUES('skip',?,199,8,13)", (options["receipt_id"],))
        with pytest.raises(sqlite3.IntegrityError):
            await session.execute("INSERT INTO birthday_sp_draws VALUES('wrong',?,199,9,8)", (options["receipt_id"],))
        with pytest.raises(sqlite3.IntegrityError):
            await session.execute(
                """INSERT INTO birthday_sp_batches(receipt_id,food_instance_id,scope_id,player_id,band,granted,
                   rate_bps,granted_at) VALUES('false','not-a-gift',?,?,'mygo',10,200,?)""",
                (who.scope.value, who.player_id, options["now"]),
            )
        assert await consume_sp_chance(
            session, scope_id=who.scope.value, player_id=who.player_id, receipt_key="blocked",
            available_bands={"pastel"},
        ) is None
    with pytest.raises(sqlite3.IntegrityError):
        async with db.transaction() as session:
            await consume_sp_chance(session, scope_id=who.scope.value, player_id=who.player_id, receipt_key="orphan")

    async def fail(*args, **kwargs):
        raise RuntimeError("测试中断")

    with monkeypatch.context() as patch:
        patch.setattr("pig_catcher.services.achievements.grant_sp_achievement", fail)
        with pytest.raises(RuntimeError, match="测试中断"):
            await game.catch(who)
    assert not await db.fetch_all("SELECT * FROM birthday_sp_draws")
    assert not await db.fetch_all("SELECT * FROM sp_dessert_grants")
    assert not await db.fetch_all("SELECT * FROM sp_band_unlocks")
    assert not await db.fetch_all("SELECT * FROM pig_editions")
    assert (await game.catch(who)).sp_draw["first"]
