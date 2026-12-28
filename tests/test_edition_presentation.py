"""用真实抓取、展示、交易验证收藏号展示与旧短号追溯能同时工作。"""

from dataclasses import replace

import pytest

from pig_catcher.config.model import CookingSection, EconomySection, RankingSection, TradingSection
from pig_catcher.domain.enums import AssetKind
from pig_catcher.domain.errors import AmbiguousPigSelectorError, AssetStateConflictError
from pig_catcher.rendering.adapters import showcase_receipt_view, trade_list_view, trade_receipt_view
from pig_catcher.services.economy import EconomyService
from pig_catcher.services.gameplay import format_inventory_summary, format_pig_detail_summary, format_profile_summary
from pig_catcher.services.social import SocialService, format_trade_page_summary

from .test_gameplay import _identity
from .test_mirror_catch import hunt as hunt
from .test_social import _grant_coins

PUBLIC = "报时猪#00000001"


async def test_player_display_replay_and_ambiguity_use_edition(hunt):
    db, game, who = hunt
    hit = await game.catch(who)
    assert hit.pig.selector == f"{hit.pig.display_name}#{hit.pig.short_code}"
    code = hit.mirror_draw["short_code"]
    legacy = f"报时猪#{code}"
    detail = await game.pig_detail(who, legacy)
    assert detail.short_code == code and detail.selector == PUBLIC
    bag = await game.inventory(who, page=1, rarity=6, sort="价值")
    social = SocialService(db, TradingSection(), RankingSection(), clock=game.clock)
    for created in (True, False):
        show = await social.set_showcase(
            replace(who, message_id="show"), asset_kind=AssetKind.PIG, selector_text=legacy, clear=False
        )
        assert show.receipt_created is created
        assert show.asset.short_code == code and show.asset.selector == PUBLIC
        assert PUBLIC in show.receipt.text_summary and code not in show.receipt.text_summary
        assert PUBLIC in showcase_receipt_view(show).summary
    profile = await game.profile(who)
    assert profile.showcase_pig == PUBLIC and profile.showcase_pig_edition == "00000001"
    assert await social.showcase_names(who) == (PUBLIC, "")
    for text in (format_pig_detail_summary(detail), format_inventory_summary(bag), format_profile_summary(profile)):
        assert PUBLIC in text and code not in text
    second = (await game.catch(replace(who, message_id="second"))).mirror_draw
    with pytest.raises(AmbiguousPigSelectorError) as exc:
        await game.pig_detail(who, "报时猪")
    message = str(exc.value)
    assert PUBLIC in message and "报时猪#00000002" in message
    assert code not in message and second["short_code"] not in message


async def test_favorite_lock_and_bilateral_trade_hide_asset_code(hunt):
    db, game, who = hunt
    code = (await game.catch(who)).mirror_draw["short_code"]
    legacy = f"报时猪#{code}"
    buyer = _identity(user_id="buyer", message_id="buyer")
    await _grant_coins(db, buyer, 1000)
    social = SocialService(db, TradingSection(), RankingSection(), clock=game.clock)
    seller = replace(who, message_id="trade")
    with pytest.raises(AssetStateConflictError) as exc:
        await social.create_trade(seller, buyer, asset_kind=AssetKind.PIG, selector_text=legacy, price=120)
    assert PUBLIC in str(exc.value) and code not in str(exc.value)
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    await economy.set_favorite(
        replace(who, message_id="unlock"), asset_kind="pig", selector_text=PUBLIC, favorite=False
    )
    offer = await social.create_trade(seller, buyer, asset_kind=AssetKind.PIG, selector_text=PUBLIC, price=120)
    page = await social.trade_page(who, status=None, page=1)
    assert PUBLIC in format_trade_page_summary(page) and code not in format_trade_page_summary(page)
    assert trade_list_view(page).items[0].asset_code == "00000001"
    accepted = await social.accept_trade(replace(buyer, message_id="accept"), offer.trade.trade_id)
    for action in (offer, accepted):
        assert action.trade.asset.short_code == code
        assert PUBLIC in action.receipt.text_summary and code not in action.receipt.text_summary
        assert PUBLIC in trade_receipt_view(action).summary
    assert (await game.pig_detail(buyer, legacy)).selector == PUBLIC
