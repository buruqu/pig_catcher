"""猪管定向补发独立账本。与抓猪、生日福利及巡演首获保持来源隔离。"""

ADMIN_COLLECTIBLE_TABLES = ("admin_mirror_grants", "admin_collectible_food_grants", "admin_alice_feasts")
ADMIN_COLLECTIBLE_INDEXES = ("idx_admin_mirror_owner", "idx_admin_food_owner", "idx_admin_alice_times")
ADMIN_COLLECTIBLE_GUARDS = (
    "admin_mirror_owner", "admin_collectible_food_owner", "admin_alice_feast_guard",
    "admin_alice_feast_overlap", *(
        f"{table}_no_{op}" for table in ADMIN_COLLECTIBLE_TABLES for op in ("update", "delete")
    ),
)

_AUDIT = """JOIN audit_events a ON a.audit_event_id=r.result_object_id AND a.scope_id=r.scope_id
        JOIN players actor ON actor.player_id=r.player_id AND actor.scope_id=r.scope_id
        JOIN players target ON target.player_id=a.object_id AND target.scope_id=r.scope_id
        JOIN json_each(r.result_json,'$.grants') entry
        WHERE r.receipt_id=NEW.receipt_id AND r.scope_id=NEW.scope_id AND target.player_id=NEW.player_id
          AND r.business_status='committed' AND a.actor_user_id=actor.platform_user_id
          AND a.object_type='player' AND a.detail_json=r.result_json
          AND json_extract(r.result_json,'$.target_player_id')=target.player_id
          AND r.created_at=NEW.granted_at"""

ADMIN_COLLECTIBLE_SQL: tuple[str, ...] = (
    """CREATE TABLE admin_mirror_grants(
        pig_instance_id TEXT PRIMARY KEY NOT NULL REFERENCES pig_instances(pig_instance_id),
        receipt_id TEXT NOT NULL REFERENCES command_receipts(receipt_id),
        scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
        player_id TEXT NOT NULL REFERENCES players(player_id),
        mirror_key TEXT NOT NULL CHECK(mirror_key IN ('clock','storm','mist','alice')),
        is_first INTEGER NOT NULL CHECK(is_first IN (0,1)),
        granted_at TEXT NOT NULL CHECK(julianday(granted_at) IS NOT NULL),
        UNIQUE(receipt_id,mirror_key)
    )""",
    "CREATE INDEX idx_admin_mirror_owner ON admin_mirror_grants(scope_id,player_id,mirror_key)",
    f"""CREATE TRIGGER admin_mirror_owner BEFORE INSERT ON admin_mirror_grants
    WHEN NOT EXISTS(
        SELECT 1 FROM command_receipts r
        JOIN pig_instances p ON p.pig_instance_id=NEW.pig_instance_id
        JOIN pig_editions e ON e.pig_instance_id=p.pig_instance_id
        {_AUDIT}
          AND r.command_name='pig-catcher.admin-grant-mirror' AND r.result_type='admin-mirror-grant'
          AND a.action='admin-mirror-granted' AND e.scope_id=NEW.scope_id AND e.series='mirror:'||NEW.mirror_key
          AND p.scope_id=NEW.scope_id AND p.owner_player_id=NEW.player_id
          AND p.state='active' AND p.rarity=6 AND p.is_favorite=1 AND p.template_id='pig-mirror-'||NEW.mirror_key
          AND json_extract(p.random_snapshot_json,'$.source')='admin-mirror-grant'
          AND json_extract(p.random_snapshot_json,'$.audit_event_id')=a.audit_event_id
          AND json_extract(entry.value,'$.pig_instance_id')=NEW.pig_instance_id
          AND json_extract(entry.value,'$.mirror_key')=NEW.mirror_key
          AND json_extract(entry.value,'$.first')=NEW.is_first
          AND json_extract(entry.value,'$.edition_number')=e.edition_number
          AND json_extract(entry.value,'$.short_code')=p.short_code
          AND json_extract(entry.value,'$.name')=p.display_name_snapshot
    ) BEGIN SELECT RAISE(ABORT,'猪管奇镜发放与审计不符'); END""",
    """CREATE TABLE admin_collectible_food_grants(
        food_instance_id TEXT PRIMARY KEY NOT NULL REFERENCES food_instances(food_instance_id),
        receipt_id TEXT NOT NULL UNIQUE REFERENCES command_receipts(receipt_id),
        scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
        player_id TEXT NOT NULL REFERENCES players(player_id),
        template_id TEXT NOT NULL REFERENCES food_templates(template_id),
        band TEXT NOT NULL,identity TEXT NOT NULL,event_date TEXT NOT NULL CHECK(event_date=''),
        pig_instance_id TEXT REFERENCES admin_mirror_grants(pig_instance_id),
        granted_at TEXT NOT NULL CHECK(julianday(granted_at) IS NOT NULL),
        CHECK((template_id='food-mirror-alice' AND identity='alice' AND band='')
          OR (pig_instance_id IS NULL AND band IN ('poppin','afterglow','pastel','roselia','hhw',
                                                'morfonica','ras','mygo','mujica','yumemita')
              AND ((template_id='food-sp-'||band AND identity='')
                 OR (template_id='food-birthday-'||identity AND length(identity)>0))))
    )""",
    "CREATE INDEX idx_admin_food_owner ON admin_collectible_food_grants(scope_id,player_id,template_id)",
    f"""CREATE TRIGGER admin_collectible_food_owner BEFORE INSERT ON admin_collectible_food_grants
    WHEN NOT EXISTS(
        SELECT 1 FROM command_receipts r JOIN food_instances f ON f.food_instance_id=NEW.food_instance_id
        {_AUDIT}
          AND f.scope_id=NEW.scope_id AND f.owner_player_id=NEW.player_id
          AND f.template_id=NEW.template_id AND f.state='active' AND f.official_value=0 AND f.rarity=6
          AND f.source_pig_instance_id IS NEW.pig_instance_id
          AND json_extract(f.random_snapshot_json,'$.source')='admin-collectible-food'
          AND json_extract(f.random_snapshot_json,'$.audit_event_id')=a.audit_event_id
          AND json_extract(f.random_snapshot_json,'$.band')=NEW.band
          AND json_extract(f.random_snapshot_json,'$.identity')=NEW.identity
          AND (
            (NEW.pig_instance_id IS NULL AND r.command_name='pig-catcher.admin-grant-collectible'
             AND r.result_type='admin-collectible-grant' AND a.action='admin-collectible-granted'
             AND json_extract(entry.value,'$.food_instance_id')=NEW.food_instance_id
             AND json_extract(entry.value,'$.name')=f.display_name_snapshot
             AND json_extract(entry.value,'$.short_code')=f.short_code)
            OR (NEW.pig_instance_id IS NOT NULL AND r.command_name='pig-catcher.admin-grant-mirror'
             AND r.result_type='admin-mirror-grant' AND a.action='admin-mirror-granted'
             AND json_extract(entry.value,'$.dessert.food_instance_id')=NEW.food_instance_id
             AND json_extract(entry.value,'$.pig_instance_id')=NEW.pig_instance_id
             AND EXISTS(SELECT 1 FROM admin_mirror_grants g WHERE g.pig_instance_id=NEW.pig_instance_id
                 AND g.receipt_id=NEW.receipt_id AND g.scope_id=NEW.scope_id AND g.player_id=NEW.player_id
                 AND g.mirror_key='alice' AND g.is_first=1))
          )
    ) BEGIN SELECT RAISE(ABORT,'猪管藏品美食发放与审计不符'); END""",
    """CREATE TABLE admin_alice_feasts(
        receipt_id TEXT PRIMARY KEY NOT NULL REFERENCES command_receipts(receipt_id),
        scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
        player_id TEXT NOT NULL REFERENCES players(player_id),
        food_instance_id TEXT NOT NULL UNIQUE REFERENCES admin_collectible_food_grants(food_instance_id),
        started_at TEXT NOT NULL CHECK(julianday(started_at) IS NOT NULL),
        expires_at TEXT NOT NULL CHECK(julianday(expires_at) IS NOT NULL),
        CHECK(strftime('%Y-%m-%dT%H:%M:%fZ',started_at,'+30 minutes')
              IS strftime('%Y-%m-%dT%H:%M:%fZ',expires_at))
    )""",
    "CREATE INDEX idx_admin_alice_times ON admin_alice_feasts(scope_id,expires_at,started_at)",
    """CREATE TRIGGER admin_alice_feast_guard BEFORE INSERT ON admin_alice_feasts
    WHEN NOT EXISTS(
        SELECT 1 FROM admin_collectible_food_grants g JOIN food_instances f USING(food_instance_id)
        JOIN command_receipts r ON r.receipt_id=NEW.receipt_id
        WHERE g.food_instance_id=NEW.food_instance_id AND g.scope_id=NEW.scope_id
          AND f.scope_id=NEW.scope_id AND f.owner_player_id=NEW.player_id AND f.state='consumed'
          AND f.template_id='food-mirror-alice' AND f.disposed_at=NEW.started_at
          AND r.scope_id=NEW.scope_id AND r.player_id=NEW.player_id AND r.command_name='pig-catcher.eat'
          AND r.business_status='committed' AND r.result_type='food-consumed'
          AND r.result_object_id=NEW.food_instance_id AND r.created_at=NEW.started_at
    ) OR EXISTS(
        SELECT 1 FROM admin_alice_feasts WHERE scope_id=NEW.scope_id
          AND expires_at>NEW.started_at AND started_at<NEW.expires_at
        UNION ALL SELECT 1 FROM alice_feasts WHERE scope_id=NEW.scope_id
          AND expires_at>NEW.started_at AND started_at<NEW.expires_at
    ) BEGIN SELECT RAISE(ABORT,'猪管苏打冻的食用凭据不符或本群已有加成'); END""",
    """CREATE TRIGGER admin_alice_feast_overlap BEFORE INSERT ON alice_feasts
    WHEN EXISTS(SELECT 1 FROM admin_alice_feasts WHERE scope_id=NEW.scope_id
          AND expires_at>NEW.started_at AND started_at<NEW.expires_at)
    BEGIN SELECT RAISE(ABORT,'本群已有生效的苏打冻'); END""",
    *(
        f"CREATE TRIGGER {table}_no_{op.lower()} BEFORE {op} ON {table} "
        "BEGIN SELECT RAISE(ABORT,'猪管藏品发放记录不可改写'); END"
        for table in ADMIN_COLLECTIBLE_TABLES for op in ("UPDATE", "DELETE")
    ),
)
