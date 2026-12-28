"""玩家从图鉴到百科的实际指令路径与隐私边界。"""

import re
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from pig_catcher.config.model import CatchingSection
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.domain.food_lottery import HINA_PIG_TEMPLATE_ID
from pig_catcher.domain.mirrors import MIRRORS
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.rendering.adapters import catalog_media_paths, pig_guide_view
from pig_catcher.services.gameplay import GameplayService, format_catalog_summary
from pig_catcher.services.pig_guide import lookup
from tests.helpers import build_message, create_test_plugin
from tests.test_gameplay import _database_with_catalog, _identity, _pig_entry

NOW = datetime(2026, 12, 27, 1, 47, tzinfo=UTC)


def _find(normal, stage, query, mirror=None):
    return lookup(normal, stage, query, mirror=mirror, now=NOW, tour_enabled=True, catching_enabled=True)


async def test_available_before_discovery_without_revealing_private_name_or_art(tmp_path):
    db = await _database_with_catalog(
        tmp_path,
        [
            _pig_entry(HINA_PIG_TEMPLATE_ID, display_name="天才猪", rarity=5),
            _pig_entry("local-secret", display_name="私有昵称猪", group_id="100", rarity=6),
            *[_pig_entry(s.template_id, display_name=s.theme, rarity=5) for s in SP_BANDS.values()],
        ],
    )
    try:
        game = GameplayService(db, CatchingSection())
        who = _identity()
        normal = await game.catalog(who, rarity=None, undiscovered_only=True)
        stage, _ = await game.sp_catalog(who)
        assert len(normal.entries) == 12 and len(stage.entries) == 10
        assert not catalog_media_paths(tmp_path, normal)
        text = format_catalog_summary(normal)
        assert "天才猪" in text and "私有昵称" not in text and "???" in text
        for word in ("私有昵称", "local-secret", "找不到的猪", "第2页", "???", "SP 第3页", "SP 第0页"):
            with pytest.raises(DomainValidationError):
                _find(normal, stage, word)
        known = next(e for e in normal.entries if e.template_id == HINA_PIG_TEMPLATE_ID)
        known = replace(known, character_name="冰川日菜", collection_name="Pastel＊Palettes")
        normal = replace(normal, entries=(known,))
        assert "报时猪" not in _find(normal, stage, "日菜").text
        with pytest.raises(DomainValidationError):
            _find(normal, stage, "报时猪")
        mirror = replace(normal, entries=tuple(
            replace(known, template_id=f"pig-mirror-{key}", display_name=spec.name, rarity=6,
                    collection_id="mirror", collection_name="奇镜猪猪",
                    character_name="冰川日菜" if key == "clock" else "")
            for key, spec in MIRRORS.items()))
        # Poppin 与 Happy 都含有 pp，ppp 也不能被错误地剥掉两个 p。
        for alias, band in (("pp", "Pastel＊Palettes"), ("ｐＰ", "Pastel＊Palettes"),
                            ("PPP", "Poppin'Party"), ("go", "MyGO!!!!!"), ("ag", "Afterglow")):
            matches = _find(normal, stage, alias, mirror).page.entries
            assert matches and {item.collection_name for item in matches} == {band}
        empty = replace(normal, entries=())
        assert _find(empty, empty, "奇镜", mirror).page.entries == mirror.entries
        for entry in mirror.entries:
            result = _find(empty, empty, entry.display_name, mirror)
            assert result.page.entries == (entry,)
            assert not pig_guide_view(result, tmp_path)[1]
        collected = replace(mirror.entries[0], discovered=True, acquired_count=1, best_weight=None,
                            image_relpath="images/clock.png")
        result = _find(empty, empty, "日菜", replace(mirror, entries=(collected,)))
        assert result.page.entries == (collected,)
        view, paths = pig_guide_view(result, tmp_path)
        assert view.items[0].discovered and view.items[0].best_weight is None and paths
        for term in ("日菜", "PP日菜猪", "冰川日菜", "ＰＰ日菜"):
            guide = _find(normal, stage, term, mirror)
            assert [item.display_name for item in guide.page.entries] == ["天才猪", "报时猪"]
            assert all(s in guide.text for s in ("黄铜发条", "09:47", "21:47", "9.47%"))
            assert guide.commands.splitlines() == ["/抓猪", "/猪猪派遣 自动 废旧工坊"]
            view, paths = pig_guide_view(guide, tmp_path)
            assert not paths and view.guide_mode and all(not i.media_visible for i in view.items)
        assert "报时猪" not in _find(normal, stage, "天才猪").text
        assert _find(normal, stage, "SP").next_page
        assert len(_find(normal, stage, "SP 第2页").page.entries) == 4
        assert "迷星企鹅猪" in _find(normal, stage, "迷星企鹅猪").text
        assert not (await game.catalog(who, rarity=None, undiscovered_only=False)).collected_count
    finally:
        await db.close()


async def _query(plugin, command):
    matches = [
        match.groupdict()
        for component in plugin.get_components()
        if component["type"] == "COMMAND"
        if (match := re.fullmatch(component["metadata"]["command_pattern"], command))
    ]
    (groups,) = matches
    return await plugin.handle_catalog(
        stream_id="stream-10001", message=build_message(), raw_message=command, matched_groups=groups
    )


async def test_guide_shares_catalog_gate_and_reports_missing_data(tmp_path):
    for enabled in (False, True):
        plugin, ctx = await create_test_plugin(
            tmp_path / str(enabled), config_updates={"features": {"catalog_enabled": enabled}}
        )
        try:
            for command in ("/猪猪图鉴 百科", "/猪猪百科"):
                ok, reply, _ = await _query(plugin, command)
                assert ok is enabled
                assert ("/猪猪百科 日菜" in reply) is enabled
            ok, reply, _ = await _query(plugin, "/猪猪百科 不存在的猪")
            assert not ok and ("没找到" in reply) is enabled
            assert not ctx.send.images and not ctx.send.hybrids
        finally:
            await plugin.on_unload()
