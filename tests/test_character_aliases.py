"""角色称呼在百科与持有物中共用；同名、跨角色和受保护资产不能静默选取。"""

import re
from dataclasses import replace

import pytest

from pig_catcher.config.model import CookingSection, EconomySection
from pig_catcher.domain.character_aliases import character_pigs
from pig_catcher.domain.errors import AmbiguousPigSelectorError, DomainValidationError
from pig_catcher.domain.models import CommandIdentity, ScopeKey
from pig_catcher.domain.sp_bands import SP_BY_NAME
from pig_catcher.domain.tour_catalog import CHARACTERS, MAIN_FORMS
from pig_catcher.services.economy import EconomyService
from pig_catcher.services.gameplay import CatalogEntry, CatalogPage

from .helpers import build_message
from .test_admin_sp_command import host as host
from .test_admin_sp_command import send
from .test_asset_aliases import _favorites, _foods, _pigs, _sp, _stock
from .test_asset_code_lifecycle import OTHER_OWNER, OTHER_SCOPE, PEER, SCOPE
from .test_edition_numbers import editions as editions
from .test_pig_guide import _find


def _page(names, kind=""):
    items = tuple(
        CatalogEntry(
            template_id=("pig-mirror-clock" if kind == "mirror" else
                         SP_BY_NAME[name].template_id if kind == "sp" else "normal"),
            display_name=name, collection_id=kind, rarity=6 if kind else 5, collection_name="", character_name="",
            collection_slot=None, collection_total=0, description="", image_fit="contain", media_format="png",
            image_relpath="", is_animated=False, frame_count=1, discovered=False, is_public=True, acquired_count=0,
            best_size=None, best_weight=None, first_acquired_at="", last_acquired_at="",
        ) for name in names
    )
    return CatalogPage("测试", len(items), None, False, 0, len(items), items, ())


def test_guide_roles_only_match_registered_forms_not_unrelated_substrings():
    regular = _page([
        *(CHARACTERS[key].name for key in MAIN_FORMS), "灯笼照月猪", "彩虹云猪", "小祥的收藏猪", "莓心猪",
        "凪糖猪", "壮胆猪", "果塔猪", "五条猪", "绿茶猪",
    ])
    stages = _page(SP_BY_NAME, "sp")
    mirror = _page(["报时猪"], "mirror")
    for words, expected in (
        ("日菜 hina 冰川日菜 PP日菜 ＰＰＨｉｎａ PP日菜猪", {"天才猪", "报时猪"}),
        ("奇镜日菜 奇镜hina", {"报时猪"}),
        ("普通日菜 天才猪", {"天才猪"}),
        ("兰 ran 小兰 美竹蘭 ag兰", {"红挑染猪", "SP·绯红落日猪"}),
        ("sp兰 spRan 落日", {"SP·绯红落日猪"}),
        ("ksm Kasumi 香澄", {"星星猪", "SP·星之奇迹猪"}),
        ("小祥 祥子 oblivionis", {"saki猪", "SP·终幕人偶猪"}),
        ("soyo 素世 爽世 长崎爽世 長崎そよ", {"红茶猪"}),
        ("tsugu tsugumi 茨菇", {"鸫鸫猪"}),
        ("nagi 凪 茉团凪", {"凪糖猪"}),
        ("yomogi 矢倉蓬咲 家团蓬咲", {"壮胆猪"}),
        ("企鹅", {"SP·苍蓝蔷薇猪", "歌姬猪", "企鹅猪", "SP·迷星企鹅猪"}),
        ("SP企鹅", {"SP·苍蓝蔷薇猪", "SP·迷星企鹅猪"}),
        ("灯 燈 tomori mygo企鹅", {"企鹅猪", "SP·迷星企鹅猪"}),
        ("企鹅猪", {"企鹅猪"}),
        ("爱音 anon 千早愛音", {"粉音猪"}),
        ("睦 mutsumi 若叶睦", {"黄瓜猪", "墨提斯猪"}),
        ("Mortis 墨提斯", {"墨提斯猪"}),
        ("喵梦 nyamu amoris", {"喵梦猪"}),
        ("心 kokoro", {"HAPPY猪", "SP·世界微笑猪"}),
        ("彩 aya", {"偶像猪", "SP·闪耀偶像猪"}),
        ("美咲 misaki", {"美咲猪", "米歇尔猪"}),
        ("michelle 米歇尔", {"米歇尔猪"}),
        ("viola", {"绿茶猪"}),
        ("gojo", {"五条猪"}),
    ):
        for word in words.split():
            result = _find(regular, stages, word, mirror)
            assert {e.display_name for e in result.page.entries} == expected, word
    assert character_pigs("Mitake Ran") == character_pigs("Ran Mitake") == character_pigs("兰")
    assert character_pigs("Kaname Rāna") == {"抹茶猪咪"}
    for template in MAIN_FORMS:
        role = CHARACTERS[template]
        assert role.name in character_pigs(role.identity)
    for keyword in ("SP日菜", "PP兰", "PPP日菜", "奇镜爱音", "ksmxyz"):
        with pytest.raises(DomainValidationError, match="没找到"):
            _find(regular, stages, keyword, mirror)


def test_hidden_private_records_do_not_provide_alias_hints():
    page = _page(["红茶猪"])
    secret = replace(page.entries[0], is_public=False, character_name="长崎素世", image_relpath="private/soy.png")
    for key in ("soyo", "素世", "红茶猪"):
        with pytest.raises(DomainValidationError, match="没找到"):
            _find(replace(page, entries=(secret,)), _page([]), key)


async def test_alias_ambiguity_never_selects_available_or_highest_or_changes_rows(editions):
    async with editions.transaction() as session:
        await _stock(session, "SOLD0001", "红茶猪", favorite=1)
        await _stock(session, "SAFE0002", "红茶猪")
        await _stock(session, "LOCK0003", "红茶猪", state="locked-for-trade")
        await _stock(session, "PEER0004", "红茶猪", owner=PEER)
        await _stock(session, "OUTS0005", "红茶猪", owner=OTHER_OWNER, scope=OTHER_SCOPE)
        for flags in ({}, {"available_only": True}, {"prefer_highest": True}):
            with pytest.raises(AmbiguousPigSelectorError) as exc:
                await _pigs(session, "爽世", **flags)
            message = str(exc.value)
            assert all(code in message for code in ("SOLD0001", "SAFE0002", "LOCK0003"))
            assert "PEER0004" not in message and "OUTS0005" not in message
        with pytest.raises(AmbiguousPigSelectorError):
            await _favorites(session, "soyo")
        assert len(await _favorites(session, "红茶猪")) == 2
        assert not await _pigs(session, "soyo#SOLD0001", available_only=True)
        assert [r["short_code"] for r in await _pigs(session, "素世#SAFE0002")] == ["SAFE0002"]
    economy = EconomyService(editions, CookingSection(), EconomySection())
    who = CommandIdentity(
        scope=ScopeKey.parse(SCOPE), user_id="one", display_name="测试", stream_id="slot", message_id="q"
    )
    for operation in (economy.sell_pig, economy.cook):
        with pytest.raises(AmbiguousPigSelectorError):
            await operation(who, "soyo")
    assert (await editions.fetch_one("SELECT COUNT(*) FROM command_receipts"))[0] == 0
    assert (await editions.fetch_one("SELECT COUNT(*) FROM pig_instances WHERE state='active'"))[0] == 4


async def test_cross_character_collision_and_codes_win_before_nicknames(editions):
    async with editions.transaction() as session:
        await _stock(session, "REAL0001", "灯笼照月猪")
        await _stock(session, "REAL0002", "彩虹云猪")
        await _stock(session, "REAL0003", "小祥的收藏猪")
        await _stock(session, "REAL0004", "红茶猪", "food")
        for name in ("灯", "彩", "小祥"):
            assert not await _pigs(session, name)
        assert not await _foods(session, "soyo")
        assert not await _favorites(session, "素世", "food")
        await _stock(session, "REAL0005", "歌姬猪")
        await _stock(session, "REAL0006", "企鹅猪")
        await _sp(session, "HIDE0007", "roselia")
        await _sp(session, "HIDE0008", "mygo")
        await _sp(session, "HIDE0009", "afterglow")
        for query in ("企鹅", "企鹅#00000001", "SP企鹅", "灯"):
            with pytest.raises(AmbiguousPigSelectorError) as exc:
                await _pigs(session, query, available_only=True)
            assert "HIDE" not in str(exc.value) and "REAL0001" not in str(exc.value)
        for query, code in (
            ("企鹅猪", "REAL0006"), ("SP灯", "HIDE0008"), ("ykn#00000001", "HIDE0007"),
            ("落日#00000001", "HIDE0009"), ("兰#00000001", "HIDE0009"), ("HIDE0009", "HIDE0009"),
        ):
            assert [r["short_code"] for r in await _pigs(session, query)] == [code]
        await _stock(session, "REAL0010", "仓鼠猪")
        assert (await _pigs(session, "tsukushi"))[0]["short_code"] == "REAL0010"
        await _stock(session, "TSUKUSHI", "苹果猪")
        assert (await _pigs(session, "tsukushi"))[0]["display_name_snapshot"] == "苹果猪"
        await _stock(session, "REAL0011", "灯")
        assert (await _pigs(session, "灯"))[0]["short_code"] == "REAL0011"


async def test_real_registered_commands_discover_and_show_sp_by_character(host):
    plugin, _ = host
    assert (await send(plugin, "/猪管发SP 自己 绯红落日猪", "grant"))[0]
    for n, command in enumerate(("/猪猪百科 ran", "/猪猪详情 美竹兰", "/设置展示 猪猪 SP兰", "/抓猪状态")):
        (route,) = [
            (component["metadata"]["handler_name"], match.groupdict())
            for component in plugin.get_components()
            if component["type"] == "COMMAND"
            and (match := re.fullmatch(component["metadata"]["command_pattern"], command))
        ]
        ok, text, _ = await getattr(plugin, route[0])(
            stream_id="stream-10001", matched_groups=route[1], raw_message=command,
            message=build_message(user_id="admin", message_id=f"run-{n}"),
        )
        assert ok and "SP·绯红落日猪" in text, (command, text)
        if n:
            assert "00000001" in text
