"""名称、简称和编号消歧使用真实的两类库存、收藏号和保护状态。"""

import pytest

from pig_catcher.config.model import CatchingSection
from pig_catcher.domain.errors import AmbiguousFoodSelectorError, AmbiguousPigSelectorError, SelectorValidationError
from pig_catcher.domain.models import AssetSelector, CommandIdentity, ScopeKey
from pig_catcher.domain.selectors import parse_asset_selector
from pig_catcher.infrastructure.repositories.asset_aliases import resolve_owned_selector
from pig_catcher.infrastructure.repositories.economy import EconomyRepository
from pig_catcher.infrastructure.repositories.gameplay import GameplayRepository
from pig_catcher.services.gameplay import GameplayService

from .test_asset_code_lifecycle import NOW, OTHER_OWNER, OTHER_SCOPE, OWNER, PEER, SCOPE, _asset_values, _insert_sql
from .test_edition_numbers import _issue, _pig
from .test_edition_numbers import editions as editions

PIG = GameplayRepository()
FOOD = EconomyRepository()


async def _stock(session, code, name, kind="pig", **options):
    values = _asset_values(kind, code, code, **options)
    values["display_name_snapshot"] = name
    await session.execute(_insert_sql(kind, values), values)


async def _sp(session, code, band="afterglow"):
    await PIG.insert_pig_instance(session, values=_pig(code, band))
    return await _issue(session, code, "sp:" + band)


async def _pigs(session, text, **kwargs):
    return await PIG.find_active_pigs(session, player_id=OWNER, selector=parse_asset_selector(text), **kwargs)


async def _foods(session, text, **kwargs):
    return await FOOD.find_active_foods(session, player_id=OWNER, selector=parse_asset_selector(text), **kwargs)


async def _favorites(session, text, kind="pig"):
    return await FOOD.favorite_asset_rows(
        session, player_id=OWNER, scope_id=SCOPE, asset_kind=kind, selector=parse_asset_selector(text)
    )


async def test_sp_aliases_match_original_instance_and_keep_legacy_code(editions):
    async with editions.transaction() as session:
        assert await _sp(session, "ABCD1234") == 1
        await _stock(session, "OTHR0001", "另一个落日猪", owner=OTHER_OWNER, scope=OTHER_SCOPE)
        await _stock(session, "PEER0001", "落日猪", owner=PEER)
        for query in (
            "落日", "绯红落日", "sP绯红落日猪", "sp ・ 绯 红 落日猪", "落日#00000001",
            "SP·绯红落日猪#00000001", "SP·绯红落日猪#abcd1234", "00000001", "abcd1234",
        ):
            (pig,) = await _pigs(session, query)
            assert pig["pig_instance_id"] == "ABCD1234"
        assert not await _pigs(session, "00000002")
        assert not await _pigs(session, "企鹅#00000001")
        assert not await _pigs(session, "OTHR0001")
        assert not await _pigs(session, "落日#PEER0001")
        assert not await _pigs(session, "%")
        assert not await _pigs(session, "·")
        with pytest.raises(SelectorValidationError):
            parse_asset_selector("#00000001")
        for query in ("SP·绯红落日猪", "绯红落日"):
            resolved = await resolve_owned_selector(
                session, player_id=OWNER, selector=parse_asset_selector(query), pig=True
            )
            assert resolved == AssetSelector("SP·绯红落日猪")
    who = CommandIdentity(scope=ScopeKey.parse(SCOPE), user_id="one", display_name="阿兰", stream_id="test-stream")
    game = GameplayService(editions, CatchingSection())
    for name in ("落日", "00000001", "落日#00000001", "ABCD1234"):
        assert (await game.pig_detail(who, name)).pig_instance_id == "ABCD1234"


async def test_collisions_only_offer_display_numbers_and_require_disambiguation(editions):
    async with editions.transaction() as session:
        assert await _sp(session, "HIDE0001") == 1
        assert await _sp(session, "HIDE0002", "mygo") == 1
        await _stock(session, "00000001", "普通猪")
        with pytest.raises(AmbiguousPigSelectorError) as error:
            await _pigs(session, "00000001", prefer_highest=True)
        message = str(error.value)
        for expected in ("SP·绯红落日猪#00000001", "SP·迷星企鹅猪#00000001", "普通猪#00000001"):
            assert expected in message
        assert "HIDE" not in message
        for text, code in (
            ("落日#00000001", "HIDE0001"), ("企鹅#00000001", "HIDE0002"), ("普通猪#00000001", "00000001")
        ):
            (row,) = await _pigs(session, text)
            assert row["short_code"] == code
        assert await _sp(session, "HIDE0003") == 2
        with pytest.raises(AmbiguousPigSelectorError, match="绯红落日猪#00000002"):
            await _favorites(session, "落日")
        assert len(await _favorites(session, "SP·绯红落日猪")) == 2
        assert [row["asset_id"] for row in await _favorites(session, "落日#00000002")] == ["HIDE0003"]


async def test_exact_names_win_and_ambiguous_aliases_cannot_skip_protections(editions):
    async with editions.transaction() as session:
        await _stock(session, "PROT0001", "白吃 Token 的猪", favorite=1)
        await _stock(session, "FREE0002", "白吃 Token 的猪")
        assert [p["short_code"] for p in await _pigs(session, "白吃token的猪", available_only=True)] == ["FREE0002"]
        assert len(await _pigs(session, "白吃 Token 的猪", prefer_highest=True)) == 1
        for options in ({"available_only": True}, {"prefer_highest": True}, {}):
            with pytest.raises(AmbiguousPigSelectorError, match="PROT0001"):
                await _pigs(session, "Token", **options)
        assert not await _pigs(session, "PROT0001", available_only=True)
        assert not await _pigs(session, "Token#PROT0001", available_only=True)
        await _stock(session, "SAME0003", "Token")
        assert [p["short_code"] for p in await _pigs(session, "Token")] == ["SAME0003"]
        await _stock(session, "BUSY0004", "回声大猪")
        await session.execute(
            "INSERT INTO asset_occupancies VALUES(?,?,?,?,?,?,?)",
            ("BUSY0004", OWNER, SCOPE, "dispatch", "trip", 1000, NOW),
        )
        assert not await _pigs(session, "回声", available_only=True)
        await _stock(session, "BUSY0005", "回声小猪")
        with pytest.raises(AmbiguousPigSelectorError, match="BUSY0004"):
            await _pigs(session, "回声", available_only=True)
        await _stock(session, "LOCK0001", "苹果猪", state="locked-for-trade")
        await _stock(session, "LOCK0002", "苹果派猪")
        assert not await _pigs(session, "苹果猪")
        with pytest.raises(AmbiguousPigSelectorError, match="LOCK0001"):
            await _pigs(session, "苹果", available_only=True)


async def test_food_bulk_exact_name_and_legacy_selectors_stay_distinct(editions):
    async with editions.transaction() as session:
        await _stock(session, "DISH0001", "红茶 · Cake", "food", favorite=1)
        await _stock(session, "DISH0002", "红茶派", "food")
        for key in ("cake", "红茶Cake", "dish0001", "茶#dish0001", "红茶 · Cake#DISH0001"):
            (food,) = await _foods(session, key)
            assert food["food_instance_id"] == "DISH0001" and food["is_favorite"]
        with pytest.raises(AmbiguousFoodSelectorError, match="红茶派#DISH0002"):
            await _foods(session, "红茶", prefer_highest=True)
        assert not await _foods(session, "红茶派#DISH0001")
        assert not await _foods(session, "00000001")
        for i in range(23):
            await _stock(session, f"MEAL{i:04d}", "清蒸豆腐", "food")
        assert len(await _favorites(session, "清蒸豆腐", "food")) == 23
        with pytest.raises(AmbiguousFoodSelectorError, match="MEAL0000"):
            await _favorites(session, "豆腐", "food")
        assert [r["asset_id"] for r in await _favorites(session, "meal0021", "food")] == ["MEAL0021"]


async def test_food_detail_keeps_source_edition_and_original_code(editions):
    async with editions.transaction() as session:
        assert await _sp(session, "ORIG0001") == 1
        dish = _asset_values("food", "CAKE0001", "CAKE0001")
        dish["source_pig_instance_id"] = "ORIG0001"
        await session.execute(_insert_sql("food", dish), dish)
        (food,) = await _foods(session, "CAKE0001")
        assert food["source_pig_edition_number"] == 1
        assert food["source_pig_short_code"] == "ORIG0001"
