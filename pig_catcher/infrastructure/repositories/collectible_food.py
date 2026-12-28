"""只读藏品来自已消费的真实赠品。同一份可用实物和展示记录共用实例主键。"""

from ...domain.collectible_food import (
    ADMIN_FOOD_PREFIX,
    BIRTHDAY_ALIAS,
    COLLECTIBLE_PREFIX,
    COLLECTIBLE_TEMPLATES,
    food_label,
    split_birthday_name,
)
from ...domain.errors import AmbiguousFoodSelectorError
from ..database import DatabaseSession


def admin_grant_sql(alias: str) -> str:
    """管理员赠品以发放凭据和同一来源猪确认归属，允许独立赠送。"""
    if alias not in {"instance", "food", "shown_food"}:
        raise ValueError("未知赠品查询别名。")
    return f"""EXISTS(
        SELECT 1 FROM admin_collectible_food_grants g
        WHERE g.food_instance_id={alias}.food_instance_id AND g.template_id={alias}.template_id
          AND g.scope_id={alias}.scope_id AND g.player_id={alias}.owner_player_id
          AND g.pig_instance_id IS {alias}.source_pig_instance_id
    )"""


def _admin_archive_sql(alias: str) -> str:
    return f"""({admin_grant_sql(alias)} AND (
        {alias}.template_id GLOB 'food-sp-*'
        OR ({alias}.template_id='food-mirror-alice' AND EXISTS(
            SELECT 1 FROM admin_alice_feasts a WHERE a.food_instance_id={alias}.food_instance_id
              AND a.scope_id={alias}.scope_id AND a.player_id={alias}.owner_player_id
        ))
        OR ({alias}.template_id GLOB 'food-birthday-*' AND EXISTS(
            SELECT 1 FROM birthday_sp_batches b WHERE b.food_instance_id={alias}.food_instance_id
              AND b.scope_id={alias}.scope_id AND b.player_id={alias}.owner_player_id
        ))
    ))"""


def collectible_sql(alias: str) -> str:
    """检查发放和使用事实。发放者可能转赠，食用回执必须匹配实际食用者。"""
    if alias not in {"instance", "food", "shown_food"}:
        raise ValueError("未知藏品查询别名。")
    ids = ",".join(f"'{key}'" for key in sorted(COLLECTIBLE_TEMPLATES))
    return f"""({alias}.state='consumed' AND {alias}.rarity=6 AND {alias}.official_value=0
        AND {alias}.template_id IN ({ids}) AND (
            {_admin_archive_sql(alias)}
            OR EXISTS(SELECT 1 FROM sp_dessert_grants g WHERE g.food_instance_id={alias}.food_instance_id
                   AND g.scope_id={alias}.scope_id AND g.pig_instance_id={alias}.source_pig_instance_id
                   AND {alias}.template_id='food-sp-'||g.band)
            OR EXISTS(SELECT 1 FROM alice_dessert_grants g JOIN alice_feasts a USING(food_instance_id)
                      WHERE g.food_instance_id={alias}.food_instance_id AND g.scope_id={alias}.scope_id
                        AND g.pig_instance_id={alias}.source_pig_instance_id
                        AND a.scope_id={alias}.scope_id AND a.player_id={alias}.owner_player_id
                        AND {alias}.template_id='food-mirror-alice')
            OR EXISTS(SELECT 1 FROM birthday_gifts g JOIN birthday_sp_batches b USING(food_instance_id)
                      JOIN command_receipts eaten ON eaten.receipt_id=b.receipt_id
                      WHERE g.food_instance_id={alias}.food_instance_id AND g.scope_id={alias}.scope_id
                        AND g.player_id={alias}.owner_player_id AND g.pig_instance_id={alias}.source_pig_instance_id
                        AND b.scope_id=g.scope_id AND b.player_id=g.player_id AND b.band=g.band
                        AND {alias}.template_id='food-birthday-'||g.identity
                        AND eaten.result_object_id={alias}.food_instance_id
                        AND eaten.created_at={alias}.disposed_at)
        ) AND EXISTS(SELECT 1 FROM command_receipts r WHERE r.player_id={alias}.owner_player_id
            AND r.scope_id={alias}.scope_id AND r.command_name='pig-catcher.eat'
            AND r.result_type='food-consumed' AND r.business_status='committed'
            AND r.result_object_id={alias}.food_instance_id
            AND CASE WHEN json_valid(r.result_json) THEN json_extract(r.result_json,'$.food_instance_id') END
                ={alias}.food_instance_id
            AND r.created_at={alias}.disposed_at))"""


def collectible_code_sql(alias: str) -> str:
    """同一持有人同款短码冲突时逐级扩展，不能把短编号指向其他藏品。"""
    if alias not in {"instance", "food"}:
        raise ValueError("未知藏品编号别名。")
    other = f"""FROM food_instances other WHERE other.owner_player_id={alias}.owner_player_id
               AND other.template_id={alias}.template_id AND other.food_instance_id<>{alias}.food_instance_id
               AND other.state='consumed'"""
    return f"""CASE WHEN EXISTS(SELECT 1 {other}
                      AND substr(other.food_instance_id,1,16)=substr({alias}.food_instance_id,1,16))
               THEN upper({alias}.food_instance_id)
               WHEN EXISTS(SELECT 1 {other}
                      AND substr(other.food_instance_id,1,8)=substr({alias}.food_instance_id,1,8))
               THEN upper(substr({alias}.food_instance_id,1,16))
               ELSE upper(substr({alias}.food_instance_id,1,8)) END"""


async def find_collectible(
    session: DatabaseSession, *, player_id: str, name: str, code: str | None = None,
) -> str | None:
    admin_only = name.startswith(ADMIN_FOOD_PREFIX)
    name, year = split_birthday_name(name.removeprefix(ADMIN_FOOD_PREFIX))
    parameters: list[str | int] = [player_id]
    clause = f" AND {admin_grant_sql('instance')}" if admin_only else ""
    if name == BIRTHDAY_ALIAS:
        clause += " AND instance.template_id GLOB 'food-birthday-*'"
    else:
        clause += " AND instance.display_name_snapshot=?"
        parameters.append(name)
    if year:
        clause += """ AND EXISTS(SELECT 1 FROM birthday_gifts g WHERE g.food_instance_id=instance.food_instance_id
                               AND substr(g.event_date,1,4)=?)"""
        parameters.append(year)
    if code:
        clause += " AND upper(substr(instance.food_instance_id, 1, ?))=?"
        parameters.extend([len(code), code])
    rows = await session.fetch_all(
        f"""SELECT instance.food_instance_id, instance.display_name_snapshot AS name,
                    {admin_grant_sql("instance")} AS admin_gift, {collectible_code_sql("instance")} AS code,
                    instance.template_id
              FROM food_instances instance
             WHERE instance.owner_player_id=?
               AND {collectible_sql("instance")} {clause}
             ORDER BY instance.acquired_at,instance.food_instance_id LIMIT 8""",
        parameters,
    )
    if len(rows) > 1:
        choices = "、".join(
            f"{COLLECTIBLE_PREFIX}{food_label(r['template_id'], r['name'], admin=r['admin_gift'])}#{r['code']}"
            for r in rows
        )
        raise AmbiguousFoodSelectorError(f"“{name}”有多份藏品，请带藏品编号重试：{choices}")
    if not rows:
        return None
    return str(rows[0]["food_instance_id"])
