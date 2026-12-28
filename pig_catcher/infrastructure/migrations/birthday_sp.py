"""生日 SP 机会使用独立账本，首获甜品沿用已有巡演和管理员校验。"""

from .v0088_admin_sp import _dessert_owner

BIRTHDAY_SP_TABLES = ("birthday_sp_batches", "birthday_sp_draws")
BIRTHDAY_SP_INDEXES = ("idx_birthday_sp_queue",)
BIRTHDAY_SP_GUARDS = (
    "birthday_sp_grant", "birthday_sp_spend", "birthday_sp_receipt_guard", "birthday_sp_tour_guard",
    "birthday_sp_no_rewrite_batches", "birthday_sp_no_rewrite_draws",
    "birthday_sp_no_delete_batches", "birthday_sp_no_delete_draws", "sp_dessert_owner",
)


def _birthday_dessert_owner() -> str:
    """只给首获增加经过生日机会实际命中的来源，保留原有三个分支。"""
    original = _dessert_owner()
    boundary = ")) OR (NEW.period!='first' AND NOT EXISTS("
    if original.count(boundary) != 1:
        raise ValueError("未找到唯一的 v88 首获校验。")
    return original.replace(
        boundary,
        """) AND NOT EXISTS(
            SELECT 1 FROM birthday_sp_draws d JOIN birthday_sp_batches b ON b.receipt_id=d.batch_id
            JOIN sp_band_unlocks u ON u.scope_id=b.scope_id AND u.player_id=b.player_id AND u.band=b.band
            JOIN pig_instances p ON p.pig_instance_id=NEW.pig_instance_id
            WHERE d.receipt_key=NEW.source_id AND d.roll<b.rate_bps
              AND b.scope_id=NEW.scope_id AND b.player_id=NEW.player_id AND b.band=NEW.band
              AND json_extract(p.random_snapshot_json,'$.sp_draw.birthday_receipt_id')=b.receipt_id
              AND json_extract(p.random_snapshot_json,'$.sp_draw.band')=NEW.band
              AND json_extract(p.random_snapshot_json,'$.sp_draw.roll')=d.roll
              AND json_extract(p.random_snapshot_json,'$.sp_draw.won')=1
              AND json_extract(p.random_snapshot_json,'$.sp_draw.pig_instance_id')=NEW.pig_instance_id
        )) OR (NEW.period!='first' AND NOT EXISTS(""",
    )


BIRTHDAY_SP_SQL: tuple[str, ...] = (
    """CREATE TABLE birthday_sp_batches(
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        receipt_id TEXT NOT NULL UNIQUE REFERENCES command_receipts(receipt_id),
        food_instance_id TEXT NOT NULL UNIQUE REFERENCES food_instances(food_instance_id),
        scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
        player_id TEXT NOT NULL REFERENCES players(player_id),
        band TEXT NOT NULL CHECK(band IN ('poppin','afterglow','pastel','roselia','hhw',
                                        'morfonica','ras','mygo','mujica','yumemita')),
        granted INTEGER NOT NULL CHECK(granted=10),
        rate_bps INTEGER NOT NULL CHECK(rate_bps=200),
        granted_at TEXT NOT NULL CHECK(julianday(granted_at) IS NOT NULL)
    )""",
    """CREATE INDEX idx_birthday_sp_queue ON birthday_sp_batches(scope_id,player_id,sequence)""",
    """CREATE TRIGGER birthday_sp_grant BEFORE INSERT ON birthday_sp_batches
    WHEN NOT EXISTS(
        SELECT 1 FROM food_instances f
        JOIN command_receipts r ON r.receipt_id=NEW.receipt_id
        WHERE f.food_instance_id=NEW.food_instance_id
          AND f.scope_id=NEW.scope_id AND f.owner_player_id=NEW.player_id AND f.state='consumed'
          AND f.rarity=6 AND f.official_value=0 AND f.effect_id='birthday_sp_chances'
          AND (EXISTS(SELECT 1 FROM birthday_gifts g WHERE g.food_instance_id=NEW.food_instance_id
             AND g.scope_id=NEW.scope_id AND g.player_id=NEW.player_id AND g.band=NEW.band
             AND f.source_pig_instance_id=g.pig_instance_id AND f.template_id='food-birthday-'||g.identity)
            OR EXISTS(SELECT 1 FROM admin_collectible_food_grants g WHERE g.food_instance_id=NEW.food_instance_id
             AND g.scope_id=NEW.scope_id AND g.player_id=NEW.player_id AND g.band=NEW.band
             AND f.template_id='food-birthday-'||g.identity AND f.source_pig_instance_id IS NULL))
          AND r.scope_id=NEW.scope_id AND r.player_id=NEW.player_id AND r.business_status='committed'
          AND r.command_name='pig-catcher.eat' AND r.result_type='food-consumed'
          AND r.result_object_id=NEW.food_instance_id AND r.created_at=f.disposed_at AND NEW.granted_at=r.created_at
          AND json_extract(r.result_json,'$.food_instance_id')=NEW.food_instance_id
          AND json_extract(r.result_json,'$.queued_effect_id')='birthday_sp_chances'
          AND json_extract(r.result_json,'$.queued_effect_params.band')=NEW.band
          AND json_extract(r.result_json,'$.effect_granted_uses')=10
    ) BEGIN SELECT RAISE(ABORT,'生日 SP 机会与食用回执或赠品归属不符'); END""",
    """CREATE TABLE birthday_sp_draws(
        receipt_key TEXT NOT NULL PRIMARY KEY REFERENCES command_receipts(idempotency_key)
            DEFERRABLE INITIALLY DEFERRED,
        batch_id TEXT NOT NULL REFERENCES birthday_sp_batches(receipt_id),
        roll INTEGER NOT NULL CHECK(roll BETWEEN 0 AND 9999),
        batch_remaining INTEGER NOT NULL CHECK(batch_remaining BETWEEN 0 AND 9),
        remaining INTEGER NOT NULL CHECK(remaining>=batch_remaining),
        UNIQUE(batch_id,batch_remaining)
    )""",
    """CREATE TRIGGER birthday_sp_spend BEFORE INSERT ON birthday_sp_draws
    WHEN EXISTS(SELECT 1 FROM sp_tour_draws WHERE receipt_key=NEW.receipt_key)
      OR EXISTS(SELECT 1 FROM command_receipts WHERE idempotency_key=NEW.receipt_key)
      OR NOT EXISTS(
        SELECT 1 FROM birthday_sp_batches b WHERE b.receipt_id=NEW.batch_id
        AND NEW.batch_remaining=b.granted-1-(SELECT count(*) FROM birthday_sp_draws d WHERE d.batch_id=b.receipt_id)
        AND NOT EXISTS(
            SELECT 1 FROM birthday_sp_batches earlier WHERE earlier.scope_id=b.scope_id
              AND earlier.player_id=b.player_id AND earlier.sequence<b.sequence
              AND earlier.granted>(SELECT count(*) FROM birthday_sp_draws d WHERE d.batch_id=earlier.receipt_id)
        )
        AND NEW.remaining=(
            SELECT sum(q.granted-(SELECT count(*) FROM birthday_sp_draws d WHERE d.batch_id=q.receipt_id))
            FROM birthday_sp_batches q WHERE q.scope_id=b.scope_id AND q.player_id=b.player_id
        )-1+COALESCE((SELECT sum(t.remaining) FROM sp_tour_batches t
                      WHERE t.scope_id=b.scope_id AND t.player_id=b.player_id),0)
    ) BEGIN SELECT RAISE(ABORT,'生日 SP 机会必须按队首逐次使用'); END""",
    """CREATE TRIGGER birthday_sp_tour_guard BEFORE INSERT ON sp_tour_draws
    WHEN EXISTS(SELECT 1 FROM birthday_sp_draws WHERE receipt_key=NEW.receipt_key)
      OR EXISTS(
          SELECT 1 FROM sp_tour_batches t JOIN birthday_sp_batches b
            ON b.scope_id=t.scope_id AND b.player_id=t.player_id
          WHERE t.run_id=NEW.run_id AND b.granted>(SELECT count(*) FROM birthday_sp_draws d
                                                   WHERE d.batch_id=b.receipt_id)
      ) BEGIN SELECT RAISE(ABORT,'生日 SP 机会优先，不能重复使用抓猪回执'); END""",
    """CREATE TRIGGER birthday_sp_receipt_guard BEFORE INSERT ON command_receipts
    WHEN EXISTS(SELECT 1 FROM birthday_sp_draws WHERE receipt_key=NEW.idempotency_key)
      AND NOT EXISTS(
        SELECT 1 FROM birthday_sp_draws d JOIN birthday_sp_batches b ON b.receipt_id=d.batch_id
        WHERE d.receipt_key=NEW.idempotency_key AND NEW.scope_id=b.scope_id AND NEW.player_id=b.player_id
          AND NEW.command_name='pig-catcher.catch' AND NEW.result_type='pig'
          AND json_extract(NEW.result_json,'$.sp_draw.birthday_receipt_id')=b.receipt_id
          AND json_extract(NEW.result_json,'$.sp_draw.band')=b.band
          AND json_extract(NEW.result_json,'$.sp_draw.roll')=d.roll
          AND json_extract(NEW.result_json,'$.sp_draw.rate_bps')=b.rate_bps
          AND json_extract(NEW.result_json,'$.sp_draw.batch_remaining')=d.batch_remaining
          AND json_extract(NEW.result_json,'$.sp_draw.remaining')=d.remaining
          AND json_extract(NEW.result_json,'$.sp_draw.won')=(d.roll<b.rate_bps)
          AND (d.roll>=b.rate_bps OR EXISTS(
              SELECT 1 FROM pig_instances p JOIN pig_editions e USING(pig_instance_id)
              WHERE p.pig_instance_id=json_extract(NEW.result_json,'$.sp_draw.pig_instance_id')
                AND p.owner_player_id=b.player_id AND p.scope_id=b.scope_id AND p.rarity=6
                AND e.series='sp:'||b.band AND e.scope_id=b.scope_id AND p.is_favorite=1
                AND json_extract(p.random_snapshot_json,'$.sp_draw.birthday_receipt_id')=b.receipt_id
                AND json_extract(p.random_snapshot_json,'$.sp_draw.roll')=d.roll
          ))
    ) BEGIN SELECT RAISE(ABORT,'生日 SP 判定与抓猪回执不符'); END""",
    *(
        f"CREATE TRIGGER birthday_sp_no_{label}_{table} BEFORE {op} ON birthday_sp_{table} "
        "BEGIN SELECT RAISE(ABORT,'生日 SP 机会记录不可改写'); END"
        for table in ("batches", "draws") for op, label in (("UPDATE", "rewrite"), ("DELETE", "delete"))
    ),
    "DROP TRIGGER sp_dessert_owner",
    _birthday_dessert_owner(),
)
