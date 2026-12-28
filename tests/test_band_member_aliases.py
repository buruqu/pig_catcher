"""用正式公共素材目录交叉检查团名、角色、舞台形态和猪名。"""

import json
from pathlib import Path

import pytest

from pig_catcher.domain.character_aliases import character_pigs
from pig_catcher.domain.errors import AmbiguousPigSelectorError, DomainValidationError
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.tour_catalog import THEME_ALIASES, THEMES

from .test_asset_aliases import _pigs, _sp, _stock
from .test_character_aliases import _page
from .test_edition_numbers import editions as editions
from .test_pig_guide import _find


def test_every_public_band_member_resolves_by_band_and_official_name():
    catalog = Path(__file__).parents[1] / "catalogs/formal/pig-and-food-definitions.json"
    groups = {
        theme.band_name: (theme.band_name, theme.theme_id, *THEME_ALIASES[theme.theme_id]) for theme in THEMES
    }
    groups["millsage"] = ("millsage", "茉团")
    groups["一家Dumb Rock!"] = ("一家Dumb Rock!", "家团")
    seen = set()
    for entry in json.loads(catalog.read_bytes())["entries"]:
        member = entry.get("collection")
        if entry["kind"] != "pig" or not member or member["collection_name"] not in groups:
            continue
        band = member["collection_name"]
        seen.add(band)
        name = entry["display_name"]
        for prefix in groups[band]:
            assert character_pigs(prefix + name) == {name}, (prefix, name)
            assert name in character_pigs(prefix + member["character_name"]), (prefix, member["character_name"])
    assert seen == groups.keys() and len(seen) == 12


def test_exact_forms_are_not_confused_with_other_forms_or_other_bands():
    for band, spec in SP_BANDS.items():
        for prefix in THEME_ALIASES[band]:
            assert character_pigs(f"{prefix} {spec.pig_name}") == {spec.pig_name}
    for query, expected in (
        ("ＡＧ　摩卡猪", {"摩卡猪"}),
        ("AG青葉モカ", {"摩卡猪"}),
        ("PPP面包鼓猪", {"面包鼓猪"}),
        ("pp报时猪", {"报时猪"}),
        ("HHW美咲", {"美咲猪", "米歇尔猪"}),
        ("HHW美咲猪", {"美咲猪"}),
        ("HHW奥泽美咲·米歇尔形态", {"米歇尔猪"}),
        ("HHW Michelle", {"米歇尔猪"}),
        ("母鸡卡睦", {"黄瓜猪", "墨提斯猪"}),
        ("Ave Mujica Mortis·舞台形态", {"墨提斯猪"}),
        ("母鸡卡墨提斯／Mortis", {"墨提斯猪"}),
        ("mygo企鹅", {"企鹅猪", "SP·迷星企鹅猪"}),
        ("mygo企鹅猪", {"企鹅猪"}),
    ):
        assert character_pigs(query) == expected, query
    for query in ("AG面包鼓猪", "PPP摩卡猪", "pp摩卡猪", "AG初华猪", "ppp报时猪", "茉团本垒猪"):
        assert not character_pigs(query), query


async def test_band_names_filter_actual_guide_and_owned_pigs_without_silently_selecting_duplicates(editions):
    page = _page(["面包鼓猪", "摩卡猪", "红挑染猪", "米歇尔猪"])
    stage = _page(["SP·绯红落日猪"], "sp")
    assert [e.display_name for e in _find(page, stage, "ag摩卡猪").page.entries] == ["摩卡猪"]
    with pytest.raises(DomainValidationError, match="没找到"):
        _find(page, stage, "PPP摩卡猪")
    async with editions.transaction() as session:
        await _stock(session, "BAND0001", "面包鼓猪")
        await _stock(session, "BAND0002", "摩卡猪")
        await _stock(session, "BAND0003", "红挑染猪")
        await _sp(session, "BAND0004", "afterglow")
        assert not await _pigs(session, "ag面包鼓猪")
        assert (await _pigs(session, "AG摩卡猪"))[0]["short_code"] == "BAND0002"
        assert (await _pigs(session, "ag红挑染猪"))[0]["short_code"] == "BAND0003"
        with pytest.raises(AmbiguousPigSelectorError, match="SP·绯红落日猪"):
            await _pigs(session, "AG兰")
        await _stock(session, "BAND0005", "摩卡猪")
        with pytest.raises(AmbiguousPigSelectorError, match="摩卡猪"):
            await _pigs(session, "AG摩卡猪")
        assert (await _pigs(session, "AG摩卡猪#BAND0005"))[0]["short_code"] == "BAND0005"
