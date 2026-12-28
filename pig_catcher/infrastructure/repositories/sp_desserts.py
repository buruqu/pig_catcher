"""SP 甜品的首获与周赠。调用方持有抓猪或整趟巡演的写事务。"""

from collections.abc import Mapping
from uuid import uuid4

from ...domain.food_templates import SPECIAL_REWARD_FOOD_TAG, ZERO_VALUE_FOOD_TAG
from ...domain.short_codes import new_short_code
from ...domain.sp_bands import SP_BANDS
from ...domain.sp_desserts import SP_DESSERTS
from ...version import RULESET_VERSION
from ..database import DatabaseSession
from .asset_codes import AssetCodeRepository
from .dispatch import encode
from .economy import EconomyRepository


async def grant_dessert(
    session: DatabaseSession,
    *,
    player_id: str,
    scope_id: str,
    band: str,
    period: str,
    source_id: str,
    pig_id: str,
    now: str,
) -> dict | None:
    """绑定真实 SP 实例和来源。首获与每个自然周各一份，重复结算不再发放。"""
    gift = await prepare_dessert(
        session, player_id=player_id, scope_id=scope_id, band=band, period=period,
        source_id=source_id, pig_id=pig_id, now=now,
    )
    if gift:
        await record_dessert(session, gift["food_instance_id"])
    return gift


async def record_dessert(session: DatabaseSession, food_id: str) -> None:
    """从本事务已生成的实例读回真实来源，交给数据库核对后记账。"""
    result = await session.execute(
        """INSERT INTO sp_dessert_grants(
               scope_id,player_id,band,period,source_id,pig_instance_id,food_instance_id,granted_at
           ) SELECT scope_id,owner_player_id,json_extract(random_snapshot_json,'$.sp_dessert'),
               json_extract(random_snapshot_json,'$.period'),json_extract(random_snapshot_json,'$.source_id'),
               source_pig_instance_id,food_instance_id,acquired_at FROM food_instances WHERE food_instance_id=?""",
        (food_id,),
    )
    if result.rowcount != 1:
        raise ValueError("未找到要登记的 SP 甜品。")


async def prepare_dessert(
    session: DatabaseSession,
    *,
    player_id: str,
    scope_id: str,
    band: str,
    period: str,
    source_id: str,
    pig_id: str,
    now: str,
) -> dict | None:
    """在写事务内准备实例。来源回执就绪后，调用方必须在提交前用 record_dessert 记账。"""
    if await session.fetch_one(
        "SELECT 1 FROM sp_dessert_grants WHERE scope_id=? AND player_id=? AND band=? AND period=?",
        (scope_id, player_id, band, period),
    ):
        return None
    dish = SP_DESSERTS[band]
    spec = SP_BANDS[band]
    source = await session.fetch_one(
        """SELECT t.catalog_hash,t.image_relpath,t.image_sha256,t.license FROM pig_instances p
           JOIN pig_templates t ON t.template_id=p.template_id
           WHERE p.pig_instance_id=? AND p.scope_id=? AND p.owner_player_id=?
             AND p.state='active' AND p.rarity=6 AND p.display_name_snapshot=? AND t.template_id=?
             AND t.scope_type='common' AND t.consent_status='not-required'""",
        (pig_id, scope_id, player_id, spec.pig_name, spec.template_id),
    )
    if not source:
        raise ValueError("SP 甜品的乐队成员或所属群不符。")
    gift = await issue_reward_food(
        session,
        player_id=player_id, scope_id=scope_id, pig_id=pig_id, source=source, now=now,
        template_id=dish.template_id, name=dish.name, description=dish.description,
        effect_id=dish.effect_id, params=encode(dish.params),
        source_label="SP 乐队应援甜品", category="SP 应援甜品",
        snapshot={"sp_dessert": band, "period": period, "source_id": source_id},
    )
    return {**gift, "band": band, "period": period}


async def issue_reward_food(
    session: DatabaseSession,
    *,
    player_id: str,
    scope_id: str,
    pig_id: str | None,
    source: Mapping,
    now: str,
    template_id: str,
    name: str,
    description: str,
    effect_id: str,
    params: str,
    source_label: str,
    category: str,
    snapshot: dict,
) -> dict:
    """专属赠品使用独立禁抽模板。调用方负责验证来源及同一事务内的幂等发放记录。"""
    # 六星食物要求群授权。专用模板不进入常规图鉴、奖池或做菜候选。
    # 存档媒体沿用同一来源的目录引用；展示层仅对获准的实例加载随包甜品图。
    await session.execute(
        """INSERT INTO food_templates(
            template_id,catalog_hash,display_name,rarity,scope_type,description,image_relpath,image_sha256,
            image_fit,recipe_tags_json,effect_id,effect_params_json,source_label,license,consent_status,
            enabled,created_at,updated_at
        ) VALUES (?,?,?,6,'group',?,?,?,'contain',?,?,?,?,?,'granted',0,?,?)
        ON CONFLICT(template_id) DO NOTHING""",
        (
            template_id,
            source["catalog_hash"],
            name,
            description,
            source["image_relpath"],
            source["image_sha256"],
            encode([SPECIAL_REWARD_FOOD_TAG, ZERO_VALUE_FOOD_TAG, category]),
            effect_id,
            params,
            source_label,
            source["license"],
            now,
            now,
        ),
    )
    # 不覆盖已有撤权记录。模板 ID 冲突也不能把其他菜放进活动。
    template = await session.fetch_one(
        """SELECT template_version FROM food_templates WHERE template_id=? AND display_name=?
           AND scope_type='group' AND rarity=6 AND enabled=0 AND source_label=?
           AND effect_id=? AND effect_params_json=?""",
        (template_id, name, source_label, effect_id, params),
    )
    if not template:
        raise ValueError("赠品模板与已有美食冲突。")
    await session.execute(
        """INSERT INTO scope_food_templates(scope_id,template_id,authorized,consent_status,created_at,updated_at)
           VALUES(?,?,1,'granted',?,?) ON CONFLICT(scope_id,template_id) DO NOTHING""",
        (scope_id, template_id, now, now),
    )
    for _ in range(32):
        code = new_short_code()
        if not await AssetCodeRepository.code_is_occupied(session, code):
            break
    else:
        raise RuntimeError("无法为专属赠品分配唯一编号。")
    food_id = uuid4().hex
    await EconomyRepository().insert_food_instance(
        session,
        values={
            "food_instance_id": food_id,
            "short_code": code,
            "scope_id": scope_id,
            "owner_player_id": player_id,
            "template_id": template_id,
            "template_version": template[0],
            "source_pig_instance_id": pig_id,
            "rarity": 6,
            "display_name_snapshot": name,
            "portion_weight": 0.36,
            "fat_category": "balanced",
            "official_value": 0,
            "effect_id": effect_id,
            "effect_params_json": params,
            "ruleset_version": RULESET_VERSION,
            "random_snapshot_json": encode(snapshot),
            "acquired_at": now,
            "updated_at": now,
        },
    )
    return {"name": name, "short_code": code, "food_instance_id": food_id}
