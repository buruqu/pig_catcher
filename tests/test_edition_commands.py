"""两名群友用不同改号指令争用同款 SP 收藏号。"""

import re

from pig_catcher.domain.item_bag import CODE_CHANGE_COUPON

from .helpers import build_message
from .test_admin_sp_command import host as host
from .test_admin_sp_command import send
from .test_gameplay import _identity


async def _route(plugin, actor, command, *, mid="change"):
    matches = [
        (component["metadata"]["handler_name"], match)
        for component in plugin.get_components()
        if component["type"] == "COMMAND"
        and (match := re.fullmatch(component["metadata"]["command_pattern"], command))
    ]
    ((handler, match),) = matches
    return await getattr(plugin, handler)(
        stream_id="stream-10001",
        matched_groups=match.groupdict(),
        raw_message=command,
        message=build_message(user_id=actor, display_name=actor, message_id=f"{mid}-{actor}"),
    )


async def test_sp_edition_collision_across_commands(host):
    plugin, ctx = host
    db = plugin.database
    service = plugin._item_bag_service
    players = [_identity(group_id="10001", user_id=uid) for uid in ("admin", "target")]
    assert (await send(plugin, "/猪管发SP 自己 迷星企鹅猪", "first"))[0]
    assert (await send(plugin, "/猪管发SP @目标群友 迷星企鹅猪", "second", ("target", "目标群友")))[0]
    async with db.transaction() as session:
        for player in players:
            await service.grant_coupon(
                session,
                player_id=player.player_id,
                scope_id=player.scope.value,
                coupon_id=CODE_CHANGE_COUPON,
                quantity=2,
                source_id=f"grant-{player.user_id}",
                now="2026-12-27T01:47:00+00:00",
            )

    async def balances():
        async with db.transaction(immediate=False) as session:
            return [await service.repository.quantity(session, p.player_id, CODE_CHANGE_COUPON) for p in players]

    async def pigs():
        return [await plugin.gameplay_service.pig_detail(p, "SP·迷星企鹅猪") for p in players]

    first, second = await pigs()
    assert (first.edition_number, second.edition_number) == (1, 2)
    assert await balances() == [2, 2]
    ok, text, _ = await _route(plugin, "admin", f"/重铸编号 收藏号 {first.short_code} 947")
    assert ok and "00000947" in text
    before = len(ctx.send.texts)
    ok, text, _ = await _route(plugin, "target", f"/使用奖励券 编号修改券 收藏号 {second.selector} 00000947")
    assert not ok and text == "编号已被占用，请另外修改编号"
    assert len(ctx.send.texts) == before + 1 and ctx.send.texts[-1][1] == text
    assert not ctx.send.images
    assert [(p.short_code, p.edition_number) for p in await pigs()] == [(first.short_code, 947), (second.short_code, 2)]
    assert await balances() == [1, 2]
    claims = await db.fetch_all(
        """SELECT c.edition_number, p.owner_player_id FROM pig_edition_claims c
           JOIN pig_instances p USING(pig_instance_id)
           WHERE c.scope_id=? AND c.series='sp:mygo' ORDER BY c.edition_number""",
        (players[0].scope.value,),
    )
    assert [tuple(row) for row in claims] == [
        (1, players[0].player_id),
        (2, players[1].player_id),
        (947, players[0].player_id),
    ]


async def test_unique_and_shared_numbers_on_showcase_and_change(host):
    plugin, _ = host
    player = _identity(group_id="10001", user_id="admin")
    assert (await send(plugin, "/猪管发SP 自己 绯红落日猪", "sun"))[0]
    pig = await plugin.gameplay_service.pig_detail(player, "SP·绯红落日猪")

    async def run(command, *, ok=True):
        success, text, _ = await _route(plugin, "admin", command, mid=command)
        assert success is ok, text
        assert pig.short_code not in text
        return text

    assert "00000001" in await run("/展示猪猪 落日")
    assert "绯红落日" in await run("/展示猪猪 00000001")
    await run("/设置展示 猪猪 落日")
    assert (await plugin.gameplay_service.profile(player)).showcase_pig == "SP·绯红落日猪#00000001"
    assert (await send(plugin, "/猪管发SP 自己 迷星企鹅猪", "star"))[0]
    choices = await run("/设置展示 猪猪 00000001", ok=False)
    assert "SP·绯红落日猪#00000001" in choices and "SP·迷星企鹅猪#00000001" in choices
    assert (await plugin.gameplay_service.profile(player)).showcase_pig == "SP·绯红落日猪#00000001"
    await run("/设置展示 美食 冰淇淋")
    assert "迷星企鹅" in (await plugin.gameplay_service.profile(player)).showcase_food
    assert "绯红落日" in await run("/展示猪猪 落日#00000001")
    async with plugin.database.transaction() as session:
        await plugin._item_bag_service.grant_coupon(
            session, player_id=player.player_id, scope_id=player.scope.value,
            coupon_id=CODE_CHANGE_COUPON, quantity=1, source_id="alias-test", now="2026-12-27T02:05:00+00:00",
        )
    assert "00000947" in await run("/重铸编号 收藏号 落日#00000001 947")
    assert "绯红落日" in await run("/展示猪猪 00000947")
    await run("/展示猪猪 落日#00000001", ok=False)
    assert (await plugin.gameplay_service.profile(player)).showcase_pig == "SP·绯红落日猪#00000947"
    assert (await plugin.gameplay_service.pig_detail(player, pig.short_code)).edition_number == 947
