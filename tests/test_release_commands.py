"""隔离验收 SDK 导出、帮助、权限与冲突检测，不调用真实 QQ。"""

import json
import re
from pathlib import Path

import pytest

from pig_catcher.commands.help import format_help
from pig_catcher.commands.parsers import parse_catalog_query, parse_inventory_query
from tests.helpers import build_message, create_test_plugin
from tools.verify_release_commands import ADMIN, CASES, SAMPLES, command_index, exports, peer_routes, verify


@pytest.fixture(scope="module")
def registered():
    commands, _ = exports()
    return {name: re.compile(meta["command_pattern"]) for name, meta in commands.items()}


@pytest.mark.parametrize("name", list(SAMPLES))
def test_public_and_administrator_routes_are_distinct(registered, name):
    for sample in SAMPLES[name]:
        matches = [key for key, pattern in registered.items() if pattern.search(sample)]
        assert matches == [name], sample
        assert registered[name].fullmatch(sample), sample


def test_peer_snapshot_detects_conflict_and_excludes_own_old_patterns(tmp_path):
    snapshot = tmp_path / "sample.json"
    entries = [
        {"id": "local.pig-catcher.previous", "pattern": "^/抓猪$", "enabled": True},
        {"id": "other.disabled", "pattern": "^/抓猪$", "enabled": False},
        {"id": "other.conflict", "pattern": "^/抓猪$", "enabled": True},
    ]
    snapshot.write_text(json.dumps(entries), encoding="utf-8")
    peers = peer_routes(snapshot)
    assert list(peers) == ["other.conflict"]
    with pytest.raises(ValueError, match="other.conflict"):
        verify(peers)


def test_exported_index_and_visible_help_are_current():
    result = verify({"core.clear": "^/clear$"})
    assert result["commands"] == 94
    assert result["home_card"] == "pig_catcher_quota_control"
    index = Path(__file__).resolve().parents[1] / "docs" / "命令索引.md"
    assert index.read_text(encoding="utf-8") == command_index(result)


def test_live_help_examples_reach_parser(registered):
    inventory = registered["pig_catcher_inventory"].fullmatch("/猪猪背包 六星 排序：重量")
    query = parse_inventory_query(inventory["arguments"])
    assert (query.page, query.rarity, query.sort) == (1, 6, "重量")
    catalog = registered["pig_catcher_catalog"].fullmatch("/猪猪图鉴 未收集")
    selection = parse_catalog_query(catalog["arguments"])
    assert selection.undiscovered_only and selection.rarity is None
    help_match = registered["pig_catcher_help"].fullmatch("/抓猪帮助 /猪猪背包")
    page = format_help(help_match["topic"])
    assert page == format_help("背包")
    assert inventory[0] in page and catalog[0] in page
    assert "/抓猪状态" in format_help("抓猪") and "/抓猪额度" in format_help("抓猪")
    assert "/抓猪档案" not in format_help("抓猪")


async def test_all_admin_commands_reject_ordinary_player_in_isolated_host(tmp_path):
    commands, _ = exports()
    plugin, _ = await create_test_plugin(tmp_path, config_updates={"access": {"admin_user_ids": ["qq:admin"]}})
    try:
        for suffix, examples in CASES[ADMIN].items():
            command = commands["pig_catcher_" + suffix]
            sample = examples[0]
            groups = re.fullmatch(command["command_pattern"], sample).groupdict()
            reply = await getattr(plugin, command["handler_name"])(
                stream_id="stream-10001",
                matched_groups=groups,
                raw_message=sample,
                message=build_message(user_id="guest", message_id="deny-" + suffix),
            )
            assert not reply[0] and "管理员" in reply[1], (sample, reply)
        for table in ("currency_ledger", "command_receipts", "red_packets"):
            assert (await plugin.database.fetch_one(f"SELECT COUNT(*) FROM {table}"))[0] == 0
    finally:
        await plugin.on_unload()
