"""收藏号改号与短编号、券库存、活动保护和流水的事务边界。"""

import asyncio
import json

import pytest

from pig_catcher.domain.errors import AssetStateConflictError, DomainValidationError
from pig_catcher.domain.item_bag import CODE_CHANGE_COUPON, LEGACY_CODE_CHANGE_COUPON
from pig_catcher.infrastructure.repositories.achievements import AchievementRepository

from .test_dispatch import seed_pigs
from .test_gameplay import _identity
from .test_item_bag import world as world


@pytest.fixture
async def special(world):
    async with world.db.transaction() as session:
        await world.service.gameplay.issue_edition(
            session, scope_id=world.identity.scope.value, pig_instance_id=world.pig_id, series="mirror:clock"
        )
    return world


async def test_coupon_replay_and_historical_number(special):
    w = special
    await w.grant(CODE_CHANGE_COUPON, 2)
    text = "编号修改券 收藏编号 1星测试猪#oldpig01 947"
    first, replay = await asyncio.gather(*(w.use(text, message_id="same") for _ in range(2)))
    assert first.view.text() == replay.view.text()
    assert "OLDPIG01" not in first.view.text()
    for value in ("00000001", "00000947"):
        assert value in first.view.text()
    for code in ("00000947", "1"):
        with pytest.raises(DomainValidationError):
            await w.use(f"编号修改券 收藏号 oldpig01 {code}")
    assert await w.quantity(CODE_CHANGE_COUPON) == 1
    uses = await w.db.fetch_all("SELECT detail_json FROM reward_coupon_uses WHERE operation='edition-renamed'")
    assert len(uses) == 1
    detail = json.loads(uses[0][0])
    assert (detail["asset_instance_id"], detail["old_edition_number"], detail["new_edition_number"]) == (
        w.pig_id, 1, 947
    )
    row = await w.db.fetch_one(
        "SELECT short_code,edition_number FROM pig_instances JOIN pig_editions USING(pig_instance_id)"
    )
    assert tuple(row) == ("OLDPIG01", 947)


async def test_reforge_legacy_and_no_coupon(special):
    w = special
    args = dict(asset_kind="收藏号", old_code="oldpig01", new_code="99999999")
    with pytest.raises(DomainValidationError, match="没有可用"):
        await w.service.reforge_identifier(w.identity, **args)
    async with w.db.transaction() as session:
        await AchievementRepository().grant_reward(
            session,
            player_id=w.identity.player_id,
            reward_type="ticket",
            reward_id=LEGACY_CODE_CHANGE_COUPON,
            quantity=1,
            now=w.now,
        )
    result = await w.service.reforge_identifier(w.identity, **args)
    assert "99999999" in result.view.text()
    assert await w.quantity(LEGACY_CODE_CHANGE_COUPON) == 0


async def test_ordinary_pig_and_invalid_number(world):
    await world.grant(CODE_CHANGE_COUPON)
    for code in ("0", "00000000", "000000001", "+1", "９", "abc", "1.0"):
        with pytest.raises(DomainValidationError, match="收藏号"):
            await world.use(f"编号修改券 收藏号 oldpig01 {code}")
    with pytest.raises(DomainValidationError, match="特殊"):
        await world.use("编号修改券 收藏号 oldpig01 2")
    assert await world.quantity(CODE_CHANGE_COUPON) == 1


async def test_edition_ownership_and_locks(special):
    w = special
    for other in (_identity(group_id="101"), _identity(user_id="201")):
        await w.grant(CODE_CHANGE_COUPON, identity=other)
        with pytest.raises(AssetStateConflictError):
            await w.use("编号修改券 收藏号 oldpig01 2", identity=other)
        assert await w.quantity(CODE_CHANGE_COUPON, identity=other) == 1
    await w.grant(CODE_CHANGE_COUPON)
    async with w.db.transaction() as session:
        await session.execute(
            "INSERT INTO battle_protections VALUES(?,?,?,1)", (w.pig_id, w.identity.player_id, w.identity.scope.value)
        )
    with pytest.raises(AssetStateConflictError):
        await w.use("编号修改券 收藏号 oldpig01 2")
    assert await w.quantity(CODE_CHANGE_COUPON) == 1


async def test_conflicting_number_and_audit_failure_restore_coupon_and_claim(special, monkeypatch):
    w = special
    await w.grant(CODE_CHANGE_COUPON)
    other = _identity(user_id="201")
    peer = (await seed_pigs(w.db, other, count=1))[0]
    async with w.db.transaction() as session:
        await w.service.gameplay.issue_edition(
            session, scope_id=w.identity.scope.value, pig_instance_id=peer, series="mirror:clock"
        )
    await w.grant(CODE_CHANGE_COUPON, identity=other)
    peer_code = (await w.db.fetch_one("SELECT short_code FROM pig_instances WHERE pig_instance_id=?", (peer,)))[0]
    await w.use(f"编号修改券 收藏号 {peer_code} 947", identity=other)
    with pytest.raises(DomainValidationError, match="^编号已被占用，请另外修改编号$"):
        await w.use("编号修改券 收藏号 oldpig01 947")
    assert await w.quantity(CODE_CHANGE_COUPON) == 1

    async def fail(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(w.service.assets, "insert_audit_event", fail)
        with pytest.raises(RuntimeError, match="audit unavailable"):
            await w.use("编号修改券 收藏号 oldpig01 3", message_id="retry")
    assert await w.quantity(CODE_CHANGE_COUPON) == 1
    uses = await w.db.fetch_one("SELECT COUNT(*) FROM reward_coupon_uses WHERE player_id=?", (w.identity.player_id,))
    assert uses[0] == 0
    result = await w.use("编号修改券 收藏号 oldpig01 3", message_id="retry")
    assert "00000001" in result.view.text() and "00000003" in result.view.text()
    assert await w.quantity(CODE_CHANGE_COUPON) == 0
