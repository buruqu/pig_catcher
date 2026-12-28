"""玩家从帮助菜单找到真实指令，保持群设置、库存与管理员边界。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pig_catcher.commands.help import HELP_TOPICS, format_help
from pig_catcher.commands.parsers import parse_showcase_query
from pig_catcher.commands.tour import parse_tour_request
from pig_catcher.config import PigCatcherConfig
from pig_catcher.domain.mirrors import MIRRORS
from pig_catcher.domain.tour_catalog import equipment_upgrade_quote
from tools.verify_release_commands import ADMIN, CASES, exports

from .helpers import build_message, create_test_plugin


def test_all_public_commands_have_a_searchable_route_but_no_admin_menu():
    for category, entries in CASES.items():
        for examples in entries.values():
            for sample in examples:
                if not sample.startswith("/"):
                    continue
                command = sample.split()[0]
                with_slash = format_help(command)
                without_slash = format_help(command[1:])
                if category == ADMIN:
                    assert "未知帮助主题" in with_slash and command not in with_slash
                    assert "未知帮助主题" in without_slash
                else:
                    assert with_slash == without_slash, command
                    assert with_slash.startswith("【抓猪帮助·"), command
    for topic in HELP_TOPICS:
        assert topic in format_help()
        assert "/猪管" not in format_help(topic)


@pytest.mark.parametrize(
    "term,destination",
    [
        ("新手", "快捷"), ("探索", "派遣"), ("猪猪百科", "百科"), ("线索", "奇镜"),
        ("sp", "SP"), ("SP乐队", "SP"), ("猪猪展示", "展示"), ("重播", "展示"),
        ("设置展示", "展示"), ("主题", "装扮"), ("成就徽章", "装扮"), ("重铸编号", "改号"),
        ("昵称", "百科"), ("罗马音", "百科"), ("舞台器材", "器材"), ("/器材升级", "器材"),
        ("/升级器材", "器材"), ("/器材一键满级", "器材"),
    ],
)
def test_help_alias_returns_specialized_topic(term, destination):
    assert format_help(term) == format_help(destination)


def test_equipment_examples_preview_the_advertised_charge_and_use_tour_confirmation():
    page = format_help("器材")
    assert "100、200、400、800、1400" in page and "2900" in page and "只扣剩余" in page
    assert "2 分钟" in page and "预览不扣款" in page
    assert "/抓猪帮助 器材" in format_help("巡演")
    commands, _ = exports()
    for sample, action in (
        ("/我的猪猪乐队 器材", "equipment"),
        ("/我的猪猪乐队 器材 升级", "upgrade"),
        ("/猪猪巡演 器材升级", "upgrade"),
        ("/升级器材", "upgrade"),
        ("/器材升级", "upgrade"),
        ("/器材一键满级", "upgrade"),
        ("/猪猪巡演 确认", "confirm"),
        ("/猪猪巡演 取消", "cancel"),
    ):
        assert sample in page
        section = "tour" if sample.startswith("/猪猪巡演") else "band"
        match = re.fullmatch(commands[f"pig_catcher_{section}"]["command_pattern"], sample)
        assert match, sample
        request = parse_tour_request(match["arguments"] or "", section=section, entry=match["entry"])
        assert request.action == action
        if action == "upgrade":
            expected = (5, {"coins": 2200}) if sample == "/器材一键满级" else (4, {"coins": 800})
            assert equipment_upgrade_quote(3, request.args) == expected


def test_role_lookup_examples_distinguish_catalog_from_my_pigs():
    catalog = format_help("昵称")
    assert "/猪猪百科 ksm" in catalog and "/猪猪百科 Kasumi" in catalog and "户山香澄" in catalog
    bag = format_help("背包")
    assert "/猪猪详情 ksm" in bag and "候选" in bag and "名称和编号" in bag
    cfg = PigCatcherConfig.model_validate({"features": {"inventory_enabled": False}})
    assert "/猪猪详情 ksm" not in format_help("背包", settings=cfg)
    assert "/猪猪百科 ksm" in format_help("百科", settings=cfg)


def test_selector_and_display_help_use_the_number_players_can_see():
    page = format_help("展示")
    assert "/展示猪猪 落日" in page and "/展示猪猪 00000001" in page
    assert "/展示猪猪 落日#00000001" in page and "/设置展示 猪猪 落日#00000001" in page
    assert "SP·绯红落日猪" in page and "重号" in page and "图片" in page
    assert "短编号" not in page
    assert "/重铸编号 收藏号 落日#00000001 947" in format_help("改号")
    assert "00000947" in format_help("改号") and "冲突不扣券" in format_help("改号")
    assert "普通猪" in format_help("改号") and "4 至 16 位" in format_help("改号")
    assert "/猪猪详情 <猪名#短编号>" in format_help("背包")
    for topic in ("", "新手", "背包", "展示", "做菜", "交易"):
        text = format_help(topic)
        assert "唯一简称" in text and "8 位编号" in text
    for topic in ("", "新手", *HELP_TOPICS):
        assert "收藏号 AB12CD34" not in format_help(topic)


def test_public_weather_routes_and_limitations_are_visible():
    text = format_help("奇镜")
    for spec in MIRRORS.values():
        assert spec.name in text and spec.clue in text and spec.route in text
    assert all(label in text for label in ("09:47", "21:47", "0.03%", "0.08%", "0.15%", "没中也消耗"))
    assert "/猪猪派遣 确认" in text and "/派遣背包" in text
    assert "自动" in text and "召回不送" in text


@pytest.mark.parametrize("inventory,showcase", [(True, False), (False, True), (True, True), (False, False)])
def test_replaying_needs_inventory_and_showcase_but_pinning_only_needs_showcase(inventory, showcase):
    cfg = PigCatcherConfig.model_validate({"features": {
        "inventory_enabled": inventory, "showcase_enabled": showcase,
    }})
    text = "\n".join(format_help(topic, settings=cfg) for topic in ("", "新手", *HELP_TOPICS))
    assert ("/展示猪猪" in text) is (inventory and showcase)
    assert ("/设置展示" in text) is showcase
    assert ("/猪猪背包" in text) is inventory
    page = format_help("展示", settings=cfg)
    if showcase:
        pinned = [line.split(" ", 1)[1] for line in page.splitlines() if line.startswith("/设置展示 ")]
        queries = [parse_showcase_query(value) for value in pinned]
        assert {q.asset_kind.value for q in queries if not q.clear} == {"pig", "food"}
        assert {q.asset_kind.value for q in queries if q.clear} == {"pig", "food"}
    else:
        assert "未启用" in page


def test_closed_features_do_not_leave_executable_examples_on_other_pages():
    cfg = PigCatcherConfig.model_validate({"features": {
        "catalog_enabled": False, "profile_enabled": False, "dispatch_enabled": False, "tour_enabled": False,
        "food_inventory_enabled": False, "eating_enabled": False, "ledger_enabled": False,
        "weekly_competitions_enabled": False, "achievements_enabled": False,
    }})
    text = "\n".join(format_help(topic, settings=cfg) for topic in ("", "快捷", *HELP_TOPICS))
    for command in ("/猪猪百科", "/猪猪图鉴", "/抓猪状态", "/猪猪派遣", "/派遣背包", "/猪猪巡演",
                    "/猪猪成就", "/美食背包", "/吃菜", "/猪币账本", "/佩戴成就", "/成就徽章",
                    "/升级器材", "/器材升级", "/器材一键满级", "/抓猪帮助 器材"):
        assert command not in text
    assert "未启用" in format_help("器材", settings=cfg)
    assert "/重铸编号" in text and "/道具背包" in text


async def test_showcase_help_examples_match_sdk_without_writing_a_receipt(tmp_path: Path):
    plugin, context = await create_test_plugin(tmp_path)
    try:
        routes = {
            c["name"]: re.compile(c["metadata"]["command_pattern"])
            for c in plugin.get_components() if "command_pattern" in c["metadata"]
        }
        for topic in ("新手", "展示", "改号", "装扮", "百科", "奇镜", "SP", "器材"):
            message = f"/抓猪帮助 {topic}"
            match = routes["pig_catcher_help"].fullmatch(message)
            assert match
            ok, text, _ = await plugin.handle_help(
                stream_id="stream-10001", raw_message=message, matched_groups=match.groupdict(),
                message=build_message(message_id=f"help-{topic}"),
            )
            assert ok and len(text) < 600
            if topic != "新手":
                for example in text.splitlines():
                    if example.startswith("/"):
                        hits = [name for name, pattern in routes.items() if pattern.fullmatch(example)]
                        assert len(hits) == 1, example
                        assert not hits[0].startswith("pig_catcher_admin")
        assert not context.send.images and not context.render.calls
        assert (await plugin.database.fetch_one("SELECT COUNT(*) FROM command_receipts"))[0] == 0
        assert (await plugin.database.fetch_one("SELECT COUNT(*) FROM players"))[0] == 0
    finally:
        await plugin.on_unload()
