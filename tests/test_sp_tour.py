"""三站 SP 邂逅与普通抓猪事务边界，全部使用隔离存档。"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import pytest

from pig_catcher.commands.tour import TourRequest
from pig_catcher.domain import tour
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.tour import sp_base_rate, sp_encore, sp_lineup
from pig_catcher.domain.tour_catalog import CHARACTERS, REWARDS, TourError
from pig_catcher.infrastructure.repositories import tour as tour_repo
from pig_catcher.services import sp_tour
from pig_catcher.services.sp_tour import consume_sp_chance, sp_status

from .test_tour import pure_members
from .test_tour import world as world

PASTEL = ("aya", "hina", "chisato", "maya", "eve")
POPPIN = ("kasumi", "tae", "rimi", "saya", "arisa")


def _who(identity):
    return {"scope_id": identity.scope.value, "player_id": identity.player_id}


def _stage(*ids):
    return {"members": pure_members(ids)}


@pytest.mark.parametrize(
    ("members", "rates"), [(2, [0, 0, 0]), (3, [10, 10, 10]), (4, [10, 10, 10]), (5, [20, 30, 50])]
)
def test_sp_minimum_grade_and_bps(members, rates):
    assert [sp_base_rate(members, rating) for rating in ("C", "B", "A", "S", "SS")] == [0, 0, *rates]


def test_sp_counts_real_roles_per_stop_excluding_duplicates_guests_and_themes():
    full = _stage(*PASTEL)
    mixed = _stage("aya", "hina", "chisato", "kasumi", "tomoe")
    two = _stage("aya", "aya", "eve", "tomoe")
    two.update(guest=pure_members(("hina",))[0], plan={"theme": "pastel"})
    assert sp_lineup([full, full]) == ("", 0)
    assert sp_lineup([full, full, full]) == ("pastel", 5)
    assert sp_lineup([full, mixed, full]) == ("pastel", 3)
    assert sp_lineup([full, two, full]) == ("", 0)
    assert sp_lineup([full, _stage(*POPPIN), full]) == ("", 0)
    for band, spec in SP_BANDS.items():
        assert CHARACTERS[spec.template_id].band == band
        ids = list(dict.fromkeys(c.identity for c in CHARACTERS.values() if c.band == band))
        assert sp_lineup([_stage(*ids[:5])] * 3) == (band, 5)


def test_encore_is_separate_two_percent_draw(monkeypatch):
    monkeypatch.setattr(
        tour, "_random_at", lambda seed, stage, field: 0.01999 if (stage, field) == (4, "sp-encore") else 1
    )
    assert sp_encore("fixed")
    monkeypatch.setattr(tour, "_random_at", lambda *args: 0.02)
    assert not sp_encore("fixed")


async def _player(world, ids=PASTEL, user_id="201"):
    player = replace(world.identity, user_id=user_id, display_name=f"团长{user_id}")
    await world.form(player, ids)
    return player


async def _perform(world, player, *, command="一键", message_id=None):
    preview = await world.send(command, identity=player)
    assert "确认" in preview.view.title and "SP 邂逅" in preview.view.text()
    result = await world.send("确认", identity=player, message_id=message_id)
    assert "三站落幕" in result.view.title
    return result.view


async def test_auto_tour_actual_score_replay_and_free_preview(world, monkeypatch):
    player = await _player(world)
    who = _who(player)
    async with world.db.transaction() as session:
        for row in await session.fetch_all(
            "SELECT pig_instance_id FROM pig_instances WHERE owner_player_id=?", (player.player_id,)
        ):
            await session.execute("INSERT INTO tour_proficiency VALUES(?,2200,'')", (row[0],))
            await session.execute("INSERT INTO tour_contributions VALUES(?,?,2200,0,30)", (player.player_id, row[0]))
        await session.execute("UPDATE tour_profiles SET equipment=5 WHERE player_id=?", (player.player_id,))
    calls = []
    monkeypatch.setattr(tour_repo, "sp_encore", lambda seed: calls.append(seed) or False)
    await world.send("排练", identity=player)
    await world.send("一键", identity=player)
    await world.send("取消", identity=player)
    assert not calls and not await world.db.fetch_all("SELECT * FROM sp_tour_batches")
    result = await _perform(world, player, command="自动 Pastel＊Palettes", message_id="auto")
    assert len(result.pigs) == 5 and "SP·闪耀偶像猪" in result.text()
    assert (await world.send("确认", identity=player, message_id="auto")).view == result
    run = await world.db.fetch_one("SELECT * FROM tour_runs WHERE player_id=?", (player.player_id,))
    summary = json.loads(run["summary_json"])
    async with world.db.transaction() as session:
        assert await tour_repo.TourRepository().finish(session, who, run["run_id"], now_ms=0) == summary
    assert len(calls) == 1
    assert await sp_status(world.db, **who) == {
        "band": "pastel",
        "remaining": 5,
        "batch_remaining": 5,
        "rate_bps": {"A": 20, "S": 30, "SS": 50}[summary["grade"]],
        "encore": False,
    }
    assert "5/35次" in (await world.send("", "band", identity=player)).view.text()
    assert "/抓猪" in (await world.send("", identity=player)).view.text()


async def test_two_daily_tours_grant_ten_sp_chances_without_encore(world, monkeypatch):
    player = await _player(world)
    monkeypatch.setattr(tour_repo, "sp_encore", lambda seed: False)
    monkeypatch.setattr(tour_repo, "grade", lambda score: "B")
    for _ in range(2):
        await _perform(world, player)
    assert (await sp_status(world.db, **_who(player)))["remaining"] == 0
    world.clock.value += timedelta(days=1)
    monkeypatch.setattr(tour_repo, "grade", lambda score: "A")
    for i in (1, 2):
        result = await _perform(world, player, command="自动 Pastel＊Palettes", message_id=f"day2-{i}")
        assert (await world.send("确认", identity=player, message_id=f"day2-{i}")).view == result
        assert (await sp_status(world.db, **_who(player)))["remaining"] == i * 5
    with pytest.raises(TourError, match="没有可用档期"):
        await world.send("一键", identity=player)
    assert (await sp_status(world.db, **_who(player)))["remaining"] == 10


async def test_abandon_after_two_stages_never_grants_or_rolls_encore(world, monkeypatch):
    player = await _player(world)
    monkeypatch.setattr(tour_repo, "sp_encore", lambda seed: pytest.fail("中止巡演不应触发安可"))
    for command in ("出发", "确认", "继续", "继续", "结束"):
        await world.send(command, identity=player)
    for _ in range(2):
        await world.send("确认", identity=player, message_id="abandon")
    run = await world.db.fetch_one("SELECT status,stage_count FROM tour_runs WHERE player_id=?", (player.player_id,))
    assert tuple(run) == ("abandoned", 2)
    assert not (await sp_status(world.db, **_who(player)))["remaining"]
    assert not await world.db.fetch_all("SELECT * FROM sp_tour_batches")


async def test_independent_joint_settlement_and_permanent_bonus(world, monkeypatch):
    alice = await _player(world, PASTEL, "201")
    bob = await _player(world, POPPIN, "202")
    monkeypatch.setattr(tour_repo, "grade", lambda score: "S")
    monkeypatch.setattr(tour_repo, "sp_encore", lambda seed: False)
    async with world.db.transaction() as session:
        for player in (alice, bob):
            for _ in range(2):
                await session.execute(
                    "INSERT OR IGNORE INTO sp_band_unlocks VALUES(?,?,?,?)",
                    (player.scope.value, player.player_id, "pastel", world.clock.value.isoformat()),
                )
    invitation = TourRequest("joint_invite", {"target_user_id": bob.user_id})
    await world.service.execute(replace(alice, message_id="invite"), invitation)
    result = await world.send("接受", "joint", identity=bob, message_id="accept")
    replay = await world.send("接受", "joint", identity=bob, message_id="accept")
    assert result.view == replay.view and result.view.text().count("SP 邂逅") == 2
    assert "首获加成" in result.view.text()
    for player, band, fans, coins in ((alice, "pastel", 110, 462), (bob, "poppin", 100, 420)):
        status = await sp_status(world.db, **_who(player))
        assert (status["remaining"], status["band"], status["rate_bps"]) == (5, band, 30)
        row = await world.db.fetch_one(
            """SELECT t.fans,p.coin_balance FROM tour_profiles t JOIN players p ON t.player_id=p.player_id
               WHERE t.player_id=?""",
            (player.player_id,),
        )
        assert tuple(row) == (fans, coins)
    # 不够 A 仍有永久收益，不能新增抓猪机会。
    monkeypatch.setattr(tour_repo, "grade", lambda score: "B")
    await _perform(world, alice)
    last = await world.db.fetch_one(
        "SELECT summary_json FROM tour_runs WHERE player_id=? ORDER BY sequence DESC", (alice.player_id,)
    )
    summary = json.loads(last[0])
    assert (summary["fans"], summary["coins"]) == tuple(n + n // 10 for n in REWARDS["B"])
    assert summary["sp"]["granted"] == 0
    assert (await sp_status(world.db, **_who(alice)))["remaining"] == 5


async def test_encore_disabled_head_fifo_boundaries_and_atomic_rollback(world, monkeypatch):
    player = await _player(world)
    who = _who(player)
    monkeypatch.setattr(tour_repo, "grade", lambda score: "A")
    monkeypatch.setattr(tour_repo, "sp_encore", lambda seed: True)
    result = await _perform(world, player)
    assert "隐藏安可" in result.text() and "单次2%" in result.text()
    monkeypatch.setattr(tour_repo, "sp_encore", lambda seed: False)
    await _perform(world, player)
    before = await sp_status(world.db, **who)
    assert before["remaining"] == 10 and before["encore"] and before["rate_bps"] == 200
    assert not (await sp_status(world.db, scope_id="qq:other", player_id=player.player_id))["remaining"]
    async with world.db.transaction() as session:
        assert await consume_sp_chance(session, **who, receipt_key="blocked", available_bands={"mygo"}) is None
        assert await consume_sp_chance(session, **_who(world.identity), receipt_key="other") is None
    with pytest.raises(RuntimeError, match="撤销"):
        async with world.db.transaction() as session:
            await consume_sp_chance(session, **who, receipt_key="failed-award")
            raise RuntimeError("发猪失败，撤销")
    assert before == await sp_status(world.db, **who)
    assert not await world.db.fetch_all("SELECT * FROM sp_tour_draws")
    rolls = iter([199, 200, 8888, 8888, 8888, 19, 20, 8888, 8888, 8888])
    monkeypatch.setattr(sp_tour, "randbelow", lambda n: next(rolls) if n == 10_000 else None)
    async with world.db.transaction() as session:
        draws = []
        for i in range(10):
            draw = await consume_sp_chance(session, **who, receipt_key=f"draw{i}", available_bands={"pastel"})
            draws.append(draw)
            assert draw["remaining"] == 9 - i
            assert draw["batch_remaining"] == 4 - i % 5
            assert draw["won"] == (i in (0, 5))
            assert draw["encore"] == (i < 5)
        assert await consume_sp_chance(session, **who, receipt_key="draw0") == draws[0]
        with pytest.raises(TourError, match="不属于"):
            await consume_sp_chance(session, **_who(world.identity), receipt_key="draw0")
        assert await consume_sp_chance(session, **who, receipt_key="empty") is None
    assert len(await world.db.fetch_all("SELECT * FROM sp_tour_draws")) == 10


async def test_sp_cap_including_partial_new_batch_never_replaces_earlier_tours(world, monkeypatch):
    player = await _player(world)
    who = _who(player)
    monkeypatch.setattr(tour_repo, "grade", lambda score: "SS")
    monkeypatch.setattr(tour_repo, "sp_encore", lambda seed: False)
    for _ in range(7):
        world.clock.value += timedelta(days=1)
        await _perform(world, player)
    before = await sp_status(world.db, **who)
    assert before["remaining"] == 35 and before["rate_bps"] == 50
    world.clock.value += timedelta(days=365)
    monkeypatch.setattr(tour_repo, "sp_encore", lambda seed: True)
    full = await _perform(world, player)
    assert "机会已满" in full.text() and await sp_status(world.db, **who) == before
    async with world.db.transaction() as session:
        await consume_sp_chance(session, **who, receipt_key="open-slot")
    preview = await world.send("一键", identity=player)
    assert "只能再存1次" in preview.view.text()
    partial = (await world.send("确认", identity=player)).view
    assert "隐藏安可" in partial.text() and "+1次" in partial.text()
    status = await sp_status(world.db, **who)
    assert status["remaining"] == 35 and status["batch_remaining"] == 4 and not status["encore"]
    rows = await world.db.fetch_all("SELECT granted,remaining,rate_bps FROM sp_tour_batches ORDER BY sequence")
    assert len(rows) == 8 and tuple(rows[0]) == (5, 4, 50) and tuple(rows[-1]) == (1, 1, 200)
