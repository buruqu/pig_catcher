"""只登记直接抓获赠品与本群甜品时段，不改旧奇镜和已吃美食。"""

from .model import Migration

MIGRATION_0091 = Migration(
    version=91,
    name="mini-mirror-and-collectible-desserts",
    statements=(
        """CREATE TABLE alice_dessert_grants (
            pig_instance_id TEXT PRIMARY KEY REFERENCES pig_instances(pig_instance_id),
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            player_id TEXT NOT NULL REFERENCES players(player_id),
            food_instance_id TEXT NOT NULL UNIQUE REFERENCES food_instances(food_instance_id),
            granted_at TEXT NOT NULL CHECK(julianday(granted_at) IS NOT NULL)
        ) WITHOUT ROWID""",
        "CREATE INDEX idx_alice_owners ON alice_dessert_grants(scope_id,player_id,granted_at)",
        """CREATE TABLE alice_feasts (
            receipt_id TEXT PRIMARY KEY REFERENCES command_receipts(receipt_id) DEFERRABLE INITIALLY DEFERRED,
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            player_id TEXT NOT NULL REFERENCES players(player_id),
            food_instance_id TEXT NOT NULL UNIQUE REFERENCES alice_dessert_grants(food_instance_id),
            started_at TEXT NOT NULL CHECK(julianday(started_at) IS NOT NULL),
            expires_at TEXT NOT NULL CHECK(julianday(expires_at) IS NOT NULL),
            CHECK (strftime('%Y-%m-%dT%H:%M:%fZ',started_at,'+30 minutes')
                IS strftime('%Y-%m-%dT%H:%M:%fZ',expires_at))
        ) WITHOUT ROWID""",
        "CREATE INDEX idx_alice_times ON alice_feasts(scope_id,expires_at,started_at)",
        """CREATE TRIGGER alice_grant_guard BEFORE INSERT ON alice_dessert_grants
           WHEN NOT EXISTS(
              SELECT 1 FROM pig_instances p JOIN food_instances f ON p.pig_instance_id=f.source_pig_instance_id
              JOIN players u ON u.player_id=NEW.player_id AND u.scope_id=NEW.scope_id
              WHERE p.pig_instance_id=NEW.pig_instance_id AND p.scope_id=NEW.scope_id
                AND p.template_id='pig-mirror-alice' AND p.rarity=6
                AND f.food_instance_id=NEW.food_instance_id AND f.scope_id=p.scope_id
                AND f.owner_player_id=NEW.player_id AND f.template_id='food-mirror-alice'
                AND f.official_value=0 AND f.rarity=6
           ) BEGIN SELECT RAISE(ABORT,'奇镜甜品与本群捕获记录不符'); END""",
        """CREATE TRIGGER alice_feast_guard BEFORE INSERT ON alice_feasts
           WHEN NOT EXISTS(
              SELECT 1 FROM food_instances f JOIN alice_dessert_grants g USING(food_instance_id)
              WHERE g.scope_id=NEW.scope_id AND f.scope_id=NEW.scope_id AND f.owner_player_id=NEW.player_id
                AND f.food_instance_id=NEW.food_instance_id AND f.template_id='food-mirror-alice'
           ) OR EXISTS(
              SELECT 1 FROM alice_feasts WHERE scope_id=NEW.scope_id
                AND expires_at>NEW.started_at AND started_at<NEW.expires_at
           ) BEGIN SELECT RAISE(ABORT,'奇镜甜品归属不符或本群已有生效的甜品'); END""",
        *(
            f"""CREATE TRIGGER {table}_no_{op.lower()} BEFORE {op} ON {table}
                BEGIN SELECT RAISE(ABORT,'奇镜赠送和使用记录不能改写'); END"""
            for table in ("alice_dessert_grants", "alice_feasts")
            for op in ("UPDATE", "DELETE")
        ),
    ),
)
