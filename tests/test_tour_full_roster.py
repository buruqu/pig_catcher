"""用真实编队和巡演入口核对成员数、角色顺序及确认后的参演记录。"""

import json

import pytest

from pig_catcher.domain.tour_catalog import CHARACTERS, MAIN_FORMS, THEME_ALIASES, TourError

from .test_dispatch import NOW, seed_pigs
from .test_tour import character
from .test_tour import world as world


async def _seed_band(world, band):
    # 包括美咲/米歇尔、睦/Mortis 以及与初始混编重复的成员。
    for key in MAIN_FORMS:
        if CHARACTERS[key].band == band:
            await seed_pigs(world.db, world.identity, template_id=key, count=1)


def _ids(preview):
    for pig in preview.view.pigs:
        assert pig.tags[0] == THEME_ALIASES[CHARACTERS[pig.template_id].band][0].upper()
    return [CHARACTERS[pig.template_id].identity for pig in preview.view.pigs]


@pytest.mark.parametrize(
    ("alias", "band"),
    [
        ("ppp", "poppin"),
        ("ag", "afterglow"),
        ("pp", "pastel"),
        ("R", "roselia"),
        ("hhw", "hhw"),
        ("蝶团", "morfonica"),
        ("ras", "ras"),
        ("go", "mygo"),
        ("ave", "mujica"),
        ("ymt", "yumemita"),
    ],
)
async def test_available_band_uses_all_five_in_both_previews_and_three_stages(world, alias, band):
    await _seed_band(world, band)
    expected = list(dict.fromkeys(CHARACTERS[t].identity for t in MAIN_FORMS if CHARACTERS[t].band == band))
    assert len(expected) == 5
    if alias == "ag":
        assert expected == ["ran", "moca", "himari", "tomoe", "tsugumi"]
    temporary = await world.send("自动")
    assert _ids(temporary) == expected
    await world.send("取消")
    roster = await world.send(f"配队 {alias}")
    assert _ids(roster) == expected
    await world.send("确认")
    saved = json.loads((await world.db.fetch_one("SELECT member_ids_json FROM tour_rosters WHERE slot=1"))[0])
    assert len(saved) == 5
    assert (await world.db.fetch_one("SELECT tickets FROM tour_profiles"))[0] == 2
    preview = await world.send(f"自动 {alias}")
    assert _ids(preview) == expected
    await world.send("确认")
    stages = await world.db.fetch_all("SELECT snapshot_json FROM tour_stages ORDER BY stage_number")
    assert len(stages) == 3
    for stage in stages:
        members = json.loads(stage[0])["members"]
        assert [CHARACTERS[m["template_id"]].identity for m in members] == expected
    assert (await world.db.fetch_one("SELECT tickets FROM tour_profiles"))[0] == 1


async def test_named_band_uses_every_available_identity_and_never_borrows_other_members(world):
    # 初始阵容已有巴。同样与面包有关的沙绫属于 PPP，不能替代 AG 的摩卡。
    for role in ("ran", "moca", "himari"):
        await seed_pigs(world.db, world.identity, template_id=character(role).template_id, count=1)
    assert _ids(await world.send("自动")) == ["ran", "moca", "himari", "tomoe"]
    await world.send("取消")
    await _seed_band(world, "poppin")
    assert _ids(await world.send("配队 AG")) == ["ran", "moca", "himari", "tomoe"]
    await world.send("取消")
    assert _ids(await world.send("自动")) == ["kasumi", "tae", "rimi", "saya", "arisa"]
    await world.send("取消")
    for role in ("moca", "himari"):
        async with world.db.transaction() as session:
            await session.execute(
                """INSERT INTO asset_occupancies
                   SELECT pig_instance_id,owner_player_id,scope_id,'dispatch',?,9999999999999,?
                   FROM pig_instances WHERE template_id=?""",
                (role, NOW.isoformat(), character(role).template_id),
            )
        if role == "moca":
            assert _ids(await world.send("自动 ag")) == ["ran", "himari", "tomoe"]
            await world.send("取消")
    with pytest.raises(TourError, match="至少需要三位不同角色"):
        await world.send("配队 ag")
    assert (await world.db.fetch_one("SELECT tickets FROM tour_profiles"))[0] == 2
