"""奇镜猪仅能通过自己的结算获得，解除收藏后仍禁止做菜。"""

from dataclasses import replace

import pytest

from pig_catcher.config.model import CookingSection, EconomySection
from pig_catcher.domain.errors import CookingTemplateError, NoCookablePigError, StoreProductError
from pig_catcher.domain.mirrors import MIRRORS
from pig_catcher.services.economy import EconomyService

from .test_mirror_catch import hunt as hunt
from .test_release_storage_assets import runner as runner


async def test_unlocked_mirror_is_not_a_cooking_ingredient_or_batch_stock(hunt):
    db, game, who = hunt
    draw = (await game.catch(who)).mirror_draw
    selector = f"报时猪#{draw['short_code']}"
    economy = EconomyService(db, CookingSection(), EconomySection(), clock=game.clock)
    await economy.set_favorite(
        replace(who, message_id="unlock"), asset_kind="pig", selector_text=selector, favorite=False
    )
    for n, value in enumerate(("报时猪", selector)):
        with pytest.raises(CookingTemplateError, match="奇镜猪不能做菜"):
            await economy.cook(replace(who, message_id=f"cook-{n}"), value)
    with pytest.raises(NoCookablePigError):
        await economy.batch_cook(replace(who, message_id="cook-six"), rarity=6)
    with pytest.raises(StoreProductError):
        await economy.batch_sell_low_rarity(replace(who, message_id="sell-six"), asset_kind="pig", rarity=6)
    # 该独立模板为公共禁抽五星，实际六星实例不能出现在按五星批量处理的原料中。
    async with db.transaction(immediate=False) as session:
        rows = await game.repository.list_cookable_pigs(
            session, scope_id=who.scope.value, player_id=who.player_id, rarity=5
        )
        assert not rows
    detail = await game.pig_detail(who, selector)
    assert detail.edition_number == draw["edition_number"] and not detail.is_favorite
    assert not await db.fetch_all("SELECT * FROM food_instances")


async def test_maintenance_uses_only_exact_packaged_mirror_paths(runner, monkeypatch):
    paths = tuple(f"mirror_art/{key}.png" for key in MIRRORS)
    assert runner._missing_asset_file_count(paths) == 0
    assert runner._missing_asset_file_count(("mirror_art/unknown.png", "mirror_art/../clock.png", "")) == 3
    # 数据目录中同名文件不能遮蔽安装包内缺失的图片。
    (runner.data_dir / "mirror_art").mkdir()
    (runner.data_dir / "mirror_art/clock.png").write_bytes(b"not packaged")
    monkeypatch.setattr("pig_catcher.services.mirror_catch.ART", runner.data_dir / "absent")
    assert runner._missing_asset_file_count(paths) == len(MIRRORS)
