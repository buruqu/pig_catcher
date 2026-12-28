"""猪管独立补发藏品美食，发放与审计由同一外层事务完成。"""

from datetime import datetime
from secrets import choice

from ..domain.birthdays import BIRTHDAYS, cake_by_name
from ..domain.collectible_food import ALICE_IMAGE
from ..domain.errors import DomainValidationError
from ..domain.food_templates import ALICE_DESCRIPTION, ALICE_EFFECT, BIRTHDAY_DESCRIPTION, BIRTHDAY_EFFECT
from ..domain.mini_mirror import ALICE_TEMPLATE_ID
from ..domain.mirrors import ALICE, ALICE_DISH, ALICE_FOOD_ID
from ..domain.sp_bands import SP_BANDS
from ..domain.sp_desserts import DESSERT_BY_NAME
from ..infrastructure.database import DatabaseSession
from ..infrastructure.repositories.alice_dessert import _image_digest
from ..infrastructure.repositories.birthday_food import _art_digest
from ..infrastructure.repositories.dispatch import encode
from ..infrastructure.repositories.sp_desserts import issue_reward_food
from .command_state import iso_timestamp

_BIRTHDAY_NAMES = {spec.food_name: spec for spec in BIRTHDAYS.values()}


async def issue_admin_food(
    session: DatabaseSession, *, scope_id: str, player_id: str, selector: str,
    now: str | datetime, audit_event_id: str, pig_id: str | None = None,
) -> dict:
    """仅创建实物；外层须在同一事务登记管理员发放账本。"""
    name = selector.strip()
    if not audit_event_id or not await session.fetch_one(
        "SELECT 1 FROM players WHERE scope_id=? AND player_id=?", (scope_id, player_id)
    ):
        raise DomainValidationError("缺少赠礼审计号或本群目标玩家。")
    if pig_id and name != ALICE_DISH:
        raise DomainValidationError("只有首次发放爱丽丝猪时可随猪赠送苏打冻。")
    if isinstance(now, datetime):
        now = iso_timestamp(now)
    if name == ALICE_DISH:
        identity, band = "alice", ""
        template_id, description, effect_id, params = ALICE_FOOD_ID, ALICE_DESCRIPTION, ALICE_EFFECT, "{}"
        source_label, category = "萝莉奇镜赠品", "奇镜甜品"
        if pig_id and not await session.fetch_one(
            """SELECT 1 FROM pig_instances WHERE pig_instance_id=? AND scope_id=? AND owner_player_id=?
               AND state='active' AND template_id=? AND display_name_snapshot=? AND rarity=6
               AND json_extract(random_snapshot_json,'$.source')='admin-mirror-grant'
               AND json_extract(random_snapshot_json,'$.audit_event_id')=?""",
            (pig_id, scope_id, player_id, ALICE_TEMPLATE_ID, ALICE.name, audit_event_id),
        ):
            raise DomainValidationError("随猪赠礼与本次发放的爱丽丝猪不符。")
        source = await session.fetch_one(
            """SELECT catalog_hash FROM pig_templates WHERE scope_type='common' AND enabled=1
               AND consent_status='not-required' ORDER BY template_id LIMIT 1"""
        )
        if not source:
            raise DomainValidationError("缺少可核验的公共素材库。")
        media = {**dict(source), "image_relpath": ALICE_IMAGE, "image_sha256": _image_digest(), "license": "original"}
    elif dessert := DESSERT_BY_NAME.get(name):
        identity, band = "", dessert.band
        template_id = dessert.template_id
        description, effect_id, params = dessert.description, dessert.effect_id, encode(dessert.params)
        source_label, category = "SP 乐队应援甜品", "SP 应援甜品"
        source = await session.fetch_one(
            """SELECT catalog_hash,image_relpath,image_sha256,license FROM pig_templates
               WHERE template_id=? AND scope_type='common' AND consent_status='not-required' AND enabled=1""",
            (SP_BANDS[band].template_id,),
        )
        if not source:
            raise DomainValidationError("缺少该团的公开素材，SP 甜品未发放。")
        media = dict(source)
    elif birthday := cake_by_name(name) or _BIRTHDAY_NAMES.get(name):
        name = birthday.food_name
        identity = birthday.identity
        band = birthday.band if birthday.band in SP_BANDS else choice(tuple(SP_BANDS))
        template_id, description, effect_id, params = birthday.food_id, BIRTHDAY_DESCRIPTION, BIRTHDAY_EFFECT, "{}"
        source_label, category = "生日祭赠品", "生日蛋糕"
        source = await session.fetch_one(
            """SELECT catalog_hash,license FROM pig_templates WHERE template_id=? AND display_name=?
               AND scope_type='common' AND consent_status='not-required' AND enabled=1""",
            (birthday.template_id, birthday.pig_name),
        )
        if not source:
            raise DomainValidationError("缺少该成员的公开素材，生日蛋糕未发放。")
        media = {**dict(source), "image_relpath": f"birthday_art/{identity}.png", "image_sha256": _art_digest(identity)}
    else:
        raise DomainValidationError("请填写一款 SP 甜品、存档点苏打冻或乐队生日蛋糕的完整名称。")
    snapshot = dict(source="admin-collectible-food", audit_event_id=audit_event_id, band=band, identity=identity)
    gift = await issue_reward_food(
        session, scope_id=scope_id, player_id=player_id, pig_id=pig_id, now=now,
        template_id=template_id, name=name, description=description, effect_id=effect_id, params=params,
        source=media, source_label=source_label, category=category, snapshot=snapshot,
    )
    return {**gift, "template_id": template_id, "band": band, "identity": identity}
