"""管理员 SP 独立来源，保留原巡演与自然首获凭证。"""

from .model import Migration
from .v0087_sp_desserts import MIGRATION_0087


def _dessert_owner() -> str:
    """只为首获追加管理员来源，原有归属、抓猪和周赠条件沿用 v87。"""
    (original,) = (s for s in MIGRATION_0087.statements if s.startswith("CREATE TRIGGER sp_dessert_owner "))
    boundary = ")) OR (NEW.period!='first' AND NOT EXISTS("
    if original.count(boundary) != 1:
        raise ValueError("未找到唯一的 v87 首获校验。")
    return original.replace(
        boundary,
        """) AND NOT EXISTS(
            SELECT 1 FROM sp_admin_grants g JOIN command_receipts c ON c.receipt_id=g.receipt_id
            JOIN json_each(c.result_json,'$.grants') entry
            WHERE g.pig_instance_id=NEW.pig_instance_id AND NEW.source_id='admin-sp:'||g.pig_instance_id
              AND g.scope_id=NEW.scope_id AND g.player_id=NEW.player_id AND g.band=NEW.band AND g.is_first=1
              AND json_extract(entry.value,'$.pig_instance_id')=g.pig_instance_id
              AND json_extract(entry.value,'$.dessert.food_instance_id')=NEW.food_instance_id
        )) OR (NEW.period!='first' AND NOT EXISTS(""",
    )


MIGRATION_0088 = Migration(
    version=88,
    name="admin-sp-grants",
    statements=(
        """CREATE TABLE sp_admin_grants(
            pig_instance_id TEXT NOT NULL PRIMARY KEY REFERENCES pig_instances(pig_instance_id),
            receipt_id TEXT NOT NULL REFERENCES command_receipts(receipt_id),
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            player_id TEXT NOT NULL REFERENCES players(player_id),
            band TEXT NOT NULL CHECK(length(band)>0),
            is_first INTEGER NOT NULL CHECK(is_first IN (0,1)),
            UNIQUE(receipt_id,band)
        )""",
        "CREATE INDEX idx_sp_admin_owner ON sp_admin_grants(scope_id,player_id,band)",
        """CREATE TRIGGER sp_admin_owner BEFORE INSERT ON sp_admin_grants
        WHEN NOT EXISTS(
            SELECT 1 FROM command_receipts c
            JOIN players actor ON actor.player_id=c.player_id AND actor.scope_id=c.scope_id
            JOIN audit_events a ON a.audit_event_id=c.result_object_id AND a.scope_id=c.scope_id
            JOIN players target ON target.player_id=a.object_id AND target.scope_id=c.scope_id
            JOIN sp_band_unlocks u ON u.scope_id=c.scope_id AND u.player_id=target.player_id AND u.band=NEW.band
            JOIN pig_instances p ON p.pig_instance_id=NEW.pig_instance_id AND p.scope_id=c.scope_id
            JOIN json_each(c.result_json,'$.grants') entry
            WHERE c.receipt_id=NEW.receipt_id AND c.scope_id=NEW.scope_id
              AND c.command_name='pig-catcher.admin-grant-sp' AND c.result_type='admin-sp-grant'
              AND a.actor_user_id=actor.platform_user_id AND a.action='admin-sp-granted'
              AND a.object_type='player' AND a.object_id=NEW.player_id AND a.detail_json=c.result_json
              AND json_extract(c.result_json,'$.target_player_id')=NEW.player_id
              AND json_extract(entry.value,'$.band')=NEW.band AND json_extract(entry.value,'$.first')=NEW.is_first
              AND json_extract(entry.value,'$.pig_instance_id')=p.pig_instance_id
              AND json_extract(entry.value,'$.short_code')=p.short_code
              AND json_extract(entry.value,'$.name')=p.display_name_snapshot
              AND p.owner_player_id=NEW.player_id AND p.rarity=6 AND p.state='active' AND p.is_favorite=1
              AND json_extract(p.random_snapshot_json,'$.source')='admin-sp-grant'
              AND json_extract(p.random_snapshot_json,'$.audit_event_id')=a.audit_event_id
              AND json_extract(p.random_snapshot_json,'$.band')=NEW.band
              AND (NEW.is_first=0 OR u.acquired_at=c.created_at)
        ) BEGIN SELECT RAISE(ABORT,'管理员 SP 的回执、审计或归属不符'); END""",
        *(
            f"CREATE TRIGGER sp_admin_grants_no_{op.lower()} BEFORE {op} ON sp_admin_grants "
            "BEGIN SELECT RAISE(ABORT,'管理员 SP 发放记录不可改写'); END"
            for op in ("UPDATE", "DELETE")
        ),
        "DROP TRIGGER sp_dessert_owner",
        _dessert_owner(),
    ),
)
