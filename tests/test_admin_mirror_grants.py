"""猪管定向奇镜和藏品发放，检查消息归属、回滚和正式编号。"""

import asyncio
import json
import re
from dataclasses import replace
from datetime import timedelta

import pytest

from pig_catcher.commands.admin_grants import parse_mirror_keys
from pig_catcher.config.model import CookingSection, EconomySection
from pig_catcher.domain.errors import DomainValidationError, ReceiptConflictError
from pig_catcher.domain.mirrors import ALICE_DISH, MIRRORS
from pig_catcher.services import achievements
from pig_catcher.services.economy import EconomyService
from pig_catcher.services.mini_mirror import mini_status

from .helpers import build_message
from .test_admin_sp_command import host as host
from .test_admin_sp_service import _count, _service
from .test_gameplay import _identity
from .test_mini_mirror_gameplay import mini_game as mini_game
from .test_sp_catch import encounter as encounter


async def _send(plugin, cmd, mid, *targets, actor="admin"):
    message = build_message(user_id=actor, display_name="管理员", message_id=mid)
    message["raw_message"] = [
        {"type": "at", "data": {"target_user_id": uid, "target_user_cardname": label}}
        for uid, label in targets
    ]
    routes = [(c["metadata"]["handler_name"], re.fullmatch(c["metadata"]["command_pattern"], cmd))
              for c in plugin.get_components() if c["type"] == "COMMAND"]
    (name, match), = [r for r in routes if r[1]]
    return await getattr(plugin, name)(
        stream_id="stream-10001", matched_groups=match.groupdict(), raw_message=cmd, message=message,
    )


async def test_structured_mentions_self_and_permission(host):
    plugin, ctx = host
    db = plugin.database
    target = ("target", "目标群友")
    for i, (args, mentions) in enumerate((
        ("@目标群友 全部", []),
        ("@他群玩家 报时猪", [("elsewhere", "他群玩家")]),
        ("全员 爱丽丝猪", []),
        ("@目标群友 @其他人 报时猪", [target, ("other", "其他人")]),
        ("自己 爱丽丝猪 2", []),
    )):
        assert not (await _send(plugin, "/猪管发奇镜 " + args, f"bad-{i}", *mentions))[0]
    for i, cmd in enumerate(("/猪管发奇镜 自己 全部", "/猪管发藏品美食 自己 存档点苏打冻")):
        assert not (await _send(plugin, cmd, f"guest-{i}", actor="guest"))[0]
    assert await _count(db, "admin_mirror_grants") == await _count(db, "admin_collectible_food_grants") == 0
    args = ("<@!bot> /猪管发奇镜 <@!target> 全部", "official", ("bot", "群机器人"), target)
    first = await _send(plugin, *args)
    assert first[0] and "存档点苏打冻" in first[1] and "00000001" in first[1]
    sent = len(ctx.send.texts)
    assert (await _send(plugin, *args))[2] == 0 and len(ctx.send.texts) == sent
    solo = await _send(plugin, "/猪管发藏品美食 自己 存档点苏打冻", "solo")
    assert solo[0] and "存档点苏打冻" in solo[1]
    assert not (await _send(plugin, "/猪管发藏品美食 自己 全部", "reject"))[0]
    assert await _count(db, "admin_mirror_grants") == 4
    assert await _count(db, "admin_collectible_food_grants") == 2
    assert (await db.fetch_one("SELECT player_id FROM achievement_unlocks WHERE achievement_id='mirror-alice'"))[
        0
    ] == "qq:10001:target"
    assert not await db.fetch_all("PRAGMA foreign_key_check")


@pytest.mark.parametrize("target", ["爱丽丝猪", "报时猪", "全部"])
async def test_mirror_admin_image_on_commit_and_no_replay(host, target):
    plugin, ctx = host
    plugin.config.rendering.enabled = True
    command = "/猪管发奇镜 自己 " + target
    assert (await _send(plugin, command, "first"))[0]
    assert len(ctx.send.images) == 1 and not ctx.send.texts
    html = ctx.render.calls[-1][0]
    for name in (["爱丽丝猪", "报时猪"] if target == "全部" else [target]):
        assert f"/佩戴成就 {name}" in html
    assert "/主题背景 经典" in html and "/展示猪猪" in html
    assert (await _send(plugin, command, "first"))[2] == 0
    assert len(ctx.send.images) == 1 and not ctx.send.texts
    ctx.render.error = RuntimeError("图片服务暂不可用")
    assert (await _send(plugin, command, "repeat"))[0]
    assert len(ctx.send.images) == len(ctx.send.texts) == 1
    assert "00000002" in ctx.send.texts[0][1] and "/佩戴成就" in ctx.send.texts[0][1]
    assert await _count(plugin.database, "admin_mirror_grants") == (8 if target == "全部" else 2)


async def test_mirror_walkthrough_via_registered_commands(host):
    plugin, ctx = host
    plugin.config.rendering.enabled = True
    assert (await _send(plugin, "/猪管发奇镜 自己 全部", "all"))[0]
    for i, (cmd, expected) in enumerate((
        ("/展示猪猪 爱丽丝猪#00000001", "/佩戴成就 爱丽丝猪"),
        ("/佩戴成就 爱丽丝猪", "像素存档框"),
        ("/主题背景 经典", "经典"),
        ("/设置展示 猪猪 报时猪#00000001", "/展示猪猪 报时猪#00000001"),
        ("/猪猪详情 报时猪#00000001", "/佩戴成就 报时猪"),
        ("/佩戴成就 报时猪", "星轨时钟框"),
        ("/主题背景 舞台", "舞台"),
        ("/主题背景", "九点四十七分"),
        ("/成就徽章 1 光之剑", "光之剑"),
        ("/主题背景 自动", "自动"),
        ("/猪猪成就 奇镜", "永远的九点四十七"),
        ("/取消佩戴成就", "卸下"),
    )):
        before = len(ctx.render.calls)
        response = await _send(plugin, cmd, f"route-{i}")
        assert response[0], (cmd, response)
        assert expected in (response[1] + "".join(h for h, _ in ctx.render.calls[before:])), cmd
    assert await _count(plugin.database, "admin_mirror_grants") == 4
    assert await _count(plugin.database, "admin_collectible_food_grants") == 1


async def test_admin_mirrors_replay_numbers_gallery_and_scope(encounter):
    db, game, target = encounter
    service = _service(db, game)
    actor = _identity(user_id="admin")
    opts = dict(target_user_id=target.user_id, keys=tuple(MIRRORS))
    a, b = await asyncio.gather(service.grant_mirror(actor, **opts), service.grant_mirror(actor, **opts))
    assert a.receipt_created != b.receipt_created and a.receipt == b.receipt
    assert a.receipt.player_id == actor.player_id
    assert {g["edition_number"] for g in json.loads(a.receipt.result_json)["grants"]} == {1}
    with pytest.raises(ReceiptConflictError):
        await service.grant_mirror(actor, target_user_id=target.user_id, keys=("alice",))
    second = await service.grant_mirror(replace(actor, message_id="r2"), **opts)
    grants = json.loads(second.receipt.result_json)["grants"]
    assert all(not g["first"] and g["edition_number"] == 2 and not g.get("dessert") for g in grants)
    assert await _count(db, "admin_mirror_grants") == await _count(db, "pig_editions") == 8
    assert await _count(db, "mirror_draws") == await _count(db, "alice_dessert_grants") == 0
    assert await _count(db, "food_instances") == 1
    assert await _count(db, "achievement_unlocks") == 2
    assert await _count(db, "audit_events") == await _count(db, "command_receipts") == 2
    gallery, _ = await game.mirror_catalog(target)
    assert gallery.collected_count == 4 and all(e.acquired_count == 2 for e in gallery.entries)
    assert (await game.mirror_catalog(actor))[0].collected_count == 0
    with pytest.raises(DomainValidationError):
        await service.grant_mirror(replace(actor, message_id="invalid"), target_user_id="outside", keys=("alice",))
    for key, spec in MIRRORS.items():
        assert parse_mirror_keys(spec.name) == parse_mirror_keys(spec.name[:-1]) == (key,)


@pytest.mark.parametrize("natural_first", [True, False])
async def test_admin_alice_and_natural_share_number_and_achievement(mini_game, monkeypatch, natural_first):
    db, game, target = mini_game
    await game.mirror_catalog(target)
    actor = _identity(user_id="admin")
    service = _service(db, game)
    monkeypatch.setattr("pig_catcher.services.gameplay.randbelow", lambda n: 0)
    if natural_first:
        catch = await game.catch(target)
    result = await service.grant_mirror(actor, target_user_id=target.user_id, keys=("alice",))
    grant, = json.loads(result.receipt.result_json)["grants"]
    if not natural_first:
        catch = await game.catch(target)
    assert grant["first"] is not natural_first
    assert bool(grant.get("dessert")) is not natural_first
    assert catch.pig.edition_code == ("00000001" if natural_first else "00000002")
    assert grant["edition_number"] == (2 if natural_first else 1)
    assert catch.catalog_new is natural_first
    assert await _count(db, "alice_dessert_grants") == 1
    assert await _count(db, "admin_collectible_food_grants") == int(not natural_first)
    assert (await db.fetch_one("SELECT count(*) FROM achievement_unlocks WHERE achievement_id='mirror-alice'"))[0] == 1
    gallery, _ = await game.mirror_catalog(target)
    assert sum(e.acquired_count for e in gallery.entries) == 2


async def test_first_admin_alice_dessert_is_edible_archived_and_expires(mini_game):
    db, game, who = mini_game
    await game.mirror_catalog(who)
    service = _service(db, game)
    actor = _identity(user_id="admin", message_id="alice-bonus")
    result = await service.grant_mirror(actor, target_user_id=who.user_id, keys=("alice",))
    grant, = json.loads(result.receipt.result_json)["grants"]
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    food = await economy.food_detail(who, "猪管·" + ALICE_DISH)
    assert food.admin_gift and food.source_pig_name == "爱丽丝猪"
    assert food.food_instance_id == grant["dessert"]["food_instance_id"]
    assert food.official_value == 0 and not food.is_collectible
    eater = replace(who, message_id="eat-bonus")
    assert (await economy.eat(eater, food.selector)).receipt_created
    assert not (await economy.eat(eater, food.selector)).receipt_created
    assert await _count(db, "admin_alice_feasts") == 1
    assert await _count(db, "alice_feasts") == await _count(db, "alice_dessert_grants") == 0
    archive = await economy.food_detail(who, "藏品·猪管·" + ALICE_DISH)
    assert archive.admin_gift and archive.is_collectible and archive.food_instance_id == food.food_instance_id
    now = game.clock.value
    end = now + timedelta(minutes=30)
    async with db.transaction() as session:
        status = await mini_status(session, who.scope.value, now)
        assert status.feast_until == end and status.rate_percent == 30
        assert (await mini_status(session, who.scope.value, end - timedelta(microseconds=1000))).rate_percent == 30
        assert not (await mini_status(session, who.scope.value, end)).feast_until
        assert not (await mini_status(session, "qq:other", now)).feast_until
    assert not await db.fetch_all("PRAGMA foreign_key_check")


async def test_full_batch_rolls_back_on_unlock_failure(encounter, monkeypatch):
    db, game, target = encounter
    service = _service(db, game)

    async def reject(*args, **kwargs):
        return False

    monkeypatch.setattr(achievements, "grant_admin_alice_achievement", reject)
    with pytest.raises(DomainValidationError, match="首获成就"):
        await service.grant_mirror(_identity(user_id="admin"), target_user_id=target.user_id, keys=tuple(MIRRORS))
    for table in ("pig_instances", "pig_editions", "admin_mirror_grants", "admin_collectible_food_grants",
                  "food_instances", "command_receipts", "audit_events"):
        assert await _count(db, table) == 0
