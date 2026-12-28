"""用实际巡演入口核对简称、主题和配队确认。"""

import json

import pytest

from pig_catcher.commands.tour import TOUR_HELP, parse_tour_request
from pig_catcher.domain.tour_catalog import (
    CHARACTERS,
    MAIN_FORMS,
    THEMES_BY_ID,
    TourError,
    default_plan,
    resolve_definition,
)

from .test_dispatch import seed_pigs
from .test_tour import world as world


@pytest.mark.parametrize(
    ("key", "names"),
    [
        ("poppin", ("ppp", "ＰｏＰｉＰａ", "p团", "香团", "Poppin’ Party")),
        ("afterglow", ("AG", "a团", "红团")),
        ("pastel", ("pp", "PP", "pP", "Pp", "ｐＰ", "pasupare", "ppal", "丸团", "帕团", "彩团", "Pastel*Palettes")),
        ("roselia", ("R", "r团", "蔷薇团")),
        ("hhw", ("H.H.W.", "H团", "哈罗团", "Hello，Happy World！")),
        ("morfonica", ("m团", "蝶团")),
        ("ras", ("ＲＡＳ", "六团", "拉斯")),
        ("mygo", ("mygo", "Mygo", "MYGO", "go", "ＧＯ", "ｍｙｇｏ！！！！！", "狗团")),
        ("mujica", ("ave", "母鸡卡", "母团", "鸡团", "Ave·Mujica")),
        ("yumemita", ("ymt", "梦团", "梦限大")),
    ],
)
def test_band_names_only_in_band_arguments(key, names):
    theme = THEMES_BY_ID[key]
    assert theme.band_name in TOUR_HELP
    for name in (*names, theme.name, theme.band_name, key):
        assert resolve_definition(name, THEMES_BY_ID, label="乐队") == key
        for verb, action in (
            ("配队", "auto_roster"), ("一键配队", "auto_roster"), ("自动配队", "auto_roster"),
            ("自动", "auto_tour"), ("自动巡演", "auto_tour"), ("主题", "theme"),
        ):
            req = parse_tour_request(f"{verb}　{name}")
            assert (req.action, req.args) == (action, {"theme": key})
    assert parse_tour_request(f"改名 {names[0]}", section="band").args["value"] == names[0]


def test_band_shortcuts_do_not_reinterpret_free_text_or_guess_unknown_groups():
    assert parse_tour_request("简介 pp　MyGO！", section="band").args["value"] == "pp　MyGO！"
    assert parse_tour_request("ｐＰ", section="band", entry="组建乐队").args["value"] == "ｐＰ"
    assert parse_tour_request("编队 1 pp、go、香团", section="band").args["selectors"] == ["pp", "go", "香团"]
    assert parse_tour_request("自动").args == {"theme": "", "temporary": True}
    assert parse_tour_request("主题").action == "themes"
    for text in ("配队", "配队 pppp", "自动 my", "自动 go红团", "主题 ！", "路线 pp、pp、pp"):
        with pytest.raises(TourError):
            parse_tour_request(text)


@pytest.mark.parametrize(("alias", "band"), [("ＰＰ", "pastel"), ("go", "mygo"), ("ppp", "poppin")])
async def test_shortcuts_materialize_correct_team_and_charge_only_on_start(world, alias, band):
    members = set()
    for template in MAIN_FORMS:
        character = CHARACTERS[template]
        if character.band == band and character.identity not in members:
            await seed_pigs(world.db, world.identity, template_id=template, count=1)
            members.add(character.identity)
    assert len(members) == 5
    get = world.db.fetch_one
    initial = (await get("SELECT tickets FROM tour_profiles"))[0]
    before = (await get("SELECT member_ids_json FROM tour_rosters WHERE slot=1"))[0]
    result = await world.send(f"配队 {alias}")
    assert THEMES_BY_ID[band].band_name in result.view.text() and "不消耗档期" in result.view.text()
    assert (await get("SELECT member_ids_json FROM tour_rosters WHERE slot=1"))[0] == before
    await world.send("确认")
    saved = json.loads((await get("SELECT member_ids_json FROM tour_rosters WHERE slot=1"))[0])
    assert len(saved) >= 3 and (await get("SELECT tickets FROM tour_profiles"))[0] == initial
    for pig_id in saved:
        template = (await get("SELECT template_id FROM pig_instances WHERE pig_instance_id=?", (pig_id,)))[0]
        assert CHARACTERS[template].band == band
    await world.send(f"主题 {alias}")
    assert all(p["theme"] == band for p in json.loads((await get("SELECT plans_json FROM tour_profiles"))[0]))
    with pytest.raises(TourError, match="尚未解锁"):
        await world.send(f"服装 {alias}", "band")
    preview = await world.send(f"自动 {alias}")
    assert len(preview.view.scorecards) == 3 and (await get("SELECT tickets FROM tour_profiles"))[0] == initial
    await world.send("确认")
    plans = json.loads((await get("SELECT plans_json FROM tour_runs WHERE status='completed'"))[0])
    assert len(plans) == 3 and all(p["theme"] == band for p in plans)
    assert (await get("SELECT tickets FROM tour_profiles"))[0] == initial - 1


async def test_unlocked_costume_uses_same_band_aliases_without_renaming_player_band(world):
    async with world.db.transaction() as session:
        for row in await session.fetch_all("SELECT pig_instance_id FROM pig_instances"):
            await session.execute("INSERT INTO tour_proficiency VALUES(?,2200,'')", (row[0],))
            await session.execute(
                "INSERT INTO tour_contributions VALUES(?,?,2200,0,30)", (world.identity.player_id, row[0])
            )
        for song in default_plan()["songs"]:
            await session.execute("INSERT INTO tour_song_progress VALUES(?,?,10)", (world.identity.player_id, song))
    await world.send("一键")
    await world.send("确认")
    await world.send("改名 pp", "band")
    assert (await world.send("服装 ppp", "band")).view.costume == THEMES_BY_ID["poppin"].name
    assert (await world.db.fetch_one("SELECT name FROM tour_profiles"))[0] == "pp"
    assert (await world.send("服装 默认", "band")).view.costume == ""
