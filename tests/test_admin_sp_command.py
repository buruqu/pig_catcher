"""管理员 SP 入口。检查消息中本人、官方结构化提及及回放的归属。"""

import json
import re

import pytest

from pig_catcher.commands.admin_grants import parse_sp_bands
from pig_catcher.domain.errors import DomainValidationError
from pig_catcher.domain.sp_bands import SP_BANDS

from .helpers import build_message, create_test_plugin
from .test_admin_commands import _seed_player
from .test_gameplay import _pig_entry
from .test_plugin import _install_test_pig


@pytest.mark.parametrize("band", sorted(SP_BANDS))
def test_exact_sp_names_and_invalid_suffixes(band):
    spec = SP_BANDS[band]
    for valid in (spec.theme, spec.pig_name, f"{spec.theme}猪"):
        assert parse_sp_bands(valid) == (band,)
    for invalid in (spec.pig_name + " x3", spec.theme + "#1234", "普通猪", "", "全员", "SP·全部"):
        with pytest.raises(DomainValidationError):
            parse_sp_bands(invalid)


@pytest.fixture
async def host(tmp_path):
    plugin, ctx = await create_test_plugin(
        tmp_path / "data",
        config_updates={
            "access": {"admin_user_ids": ["qq:admin"]},
            "features": {"achievements_enabled": True, "tour_enabled": True},
            "rendering": {"enabled": False},
        },
    )
    try:
        await _install_test_pig(plugin, tmp_path)
        manifest = tmp_path / "command-assets" / "assets.json"
        catalog = json.loads(manifest.read_bytes())
        for spec in SP_BANDS.values():
            entry = _pig_entry(spec.template_id, rarity=5, display_name=spec.theme)
            entry["image"] = "command-pig.png"
            catalog["entries"].append(entry)
        catalog["catalog_id"] = "admin-sp-test"
        manifest.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
        await plugin._asset_service.import_manifest(manifest)
        await _seed_player(plugin, user_id="target", display_name="目标群友")
        await _seed_player(plugin, user_id="elsewhere", display_name="他群玩家", group_id="20002")
        yield plugin, ctx
    finally:
        await plugin.on_unload()


async def send(plugin, cmd, mid, *targets, actor="admin"):
    message = build_message(user_id=actor, display_name="测试管理员", message_id=mid)
    message["raw_message"] = [
        {"type": "at", "data": {"target_user_id": uid, "target_user_cardname": label}}
        for uid, label in targets
    ]
    routes = [re.fullmatch(c["metadata"]["command_pattern"], cmd) for c in plugin.get_components()
              if c["type"] == "COMMAND"]
    match, = [m for m in routes if m]
    return await plugin.handle_admin_grant_sp(
        stream_id="stream-10001", matched_groups=match.groupdict(), raw_message=cmd, message=message
    )


async def test_self_official_mentions_and_duplicate(host):
    plugin, ctx = host
    db = plugin.database
    first = await send(plugin, "/猪管发SP 自己 迷星企鹅猪", "self")
    assert first[0] and "迷星企鹅蓝盐冰淇淋" in first[1]
    args = ("<@!bot> /猪管发sp <@!target> 全部", "batch", ("bot", "群机器人"), ("target", "目标群友"))
    batch = await send(plugin, *args)
    assert batch[0] and all(s.pig_name in batch[1] for s in SP_BANDS.values())
    assert (await send(plugin, *args))[2] == 0
    assert len(ctx.send.texts) == 2
    assert not (await send(plugin, "/猪管发SP 自己 全部", "batch"))[0]
    assert (await send(plugin, "/猪管发SP @目标群友 SP·迷星企鹅猪", "repeat", ("target", "目标群友")))[0]
    assert (await db.fetch_one("SELECT count(*) FROM sp_admin_grants"))[0] == 12
    assert (await db.fetch_one("SELECT count(*) FROM sp_dessert_grants"))[0] == 11
    assert (await db.fetch_one("SELECT count(*) FROM audit_events WHERE action='admin-sp-granted'"))[0] == 3
    assert (await db.fetch_one("SELECT count(*) FROM sp_tour_draws"))[0] == 0
    owner_counts = await db.fetch_all("SELECT owner_player_id,count(*) FROM pig_instances GROUP BY owner_player_id")
    assert {r[0]: r[1] for r in owner_counts} == {"qq:10001:admin": 1, "qq:10001:target": 11}
    assert not await db.fetch_all("PRAGMA foreign_key_check")


async def test_invalid_targets_and_non_admin_cannot_grant(host):
    plugin, _ = host
    assert not (await send(plugin, "/猪管发SP 自己 全部", "guest", actor="guest"))[0]
    target = ("target", "目标群友")
    unknown = ("elsewhere", "他群玩家")
    for i, (arguments, mentions) in enumerate((
        ("@目标群友 全部", []),
        ("@他群玩家 全部", [unknown]),
        ("@目标群友 @他群玩家 全部", [target, unknown]),
        ("<@!other> 迷星企鹅猪", [target]),
        ("全员 迷星企鹅猪", []),
        ("全部", []),
        ("自己 @目标群友 全部", [target]),
        ("自己 全部 2", []),
        ("@目标群友 企鹅猪", [target]),
    )):
        reply = await send(plugin, "/猪管发SP " + arguments, str(i), *mentions)
        assert not reply[0], arguments
    for table in ("sp_admin_grants", "sp_band_unlocks", "pig_instances", "food_instances", "command_receipts"):
        assert (await plugin.database.fetch_one(f"SELECT count(*) FROM {table}"))[0] == 0
