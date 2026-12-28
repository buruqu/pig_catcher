"""奇镜线索的每趟实际入账量和每次抽取。旧旅程没有新版出发标记。"""

from .model import Migration

MIGRATION_0090 = Migration(
    version=90,
    name="mirror-clues-and-draws",
    statements=(
        """CREATE TABLE mirror_clue_grants(
            trip_id TEXT PRIMARY KEY REFERENCES dispatch_trips(trip_id),
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            player_id TEXT NOT NULL REFERENCES players(player_id),
            mirror_key TEXT NOT NULL CHECK(mirror_key IN ('clock','storm','mist')),
            quantity INTEGER NOT NULL CHECK(typeof(quantity)='integer' AND quantity BETWEEN 0 AND 6),
            settled_ms INTEGER NOT NULL
        ) WITHOUT ROWID""",
        """CREATE INDEX idx_mirror_grants ON mirror_clue_grants(player_id,scope_id,mirror_key,quantity)""",
        """CREATE TABLE mirror_draws(
            receipt_key TEXT PRIMARY KEY CHECK(length(receipt_key)>0),
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            player_id TEXT NOT NULL REFERENCES players(player_id),
            mirror_key TEXT NOT NULL CHECK(mirror_key IN ('clock','storm','mist')),
            day TEXT NOT NULL,
            drawn_at TEXT NOT NULL CHECK(date(drawn_at,'+8 hours') IS day),
            rate_bps INTEGER NOT NULL CHECK(rate_bps IN (3,8,15)),
            roll INTEGER NOT NULL CHECK(typeof(roll)='integer' AND roll BETWEEN 0 AND 9999),
            used_clue INTEGER NOT NULL CHECK(used_clue IN (0,1)),
            pig_instance_id TEXT UNIQUE REFERENCES pig_editions(pig_instance_id),
            CHECK((pig_instance_id IS NOT NULL)=(roll<rate_bps)),
            CHECK(used_clue=(rate_bps!=3)),
            CHECK(mirror_key!='clock' OR (
                rate_bps!=8 AND strftime('%H:%M',drawn_at,'+8 hours') IN ('09:47','21:47')
            ))
        ) WITHOUT ROWID""",
        """CREATE INDEX idx_mirror_uses ON mirror_draws(player_id,scope_id,mirror_key,day) WHERE used_clue=1""",
        """CREATE INDEX idx_mirror_wins ON mirror_draws(player_id,scope_id,mirror_key,drawn_at)
           WHERE pig_instance_id IS NOT NULL""",
        """CREATE TRIGGER mirror_grant_guard BEFORE INSERT ON mirror_clue_grants
        WHEN EXISTS(SELECT 1 FROM mirror_clue_grants WHERE trip_id=NEW.trip_id)
          OR NOT EXISTS(
            SELECT 1 FROM dispatch_trips t
            WHERE t.trip_id=NEW.trip_id AND t.status='completed'
              AND t.player_id=NEW.player_id AND t.scope_id=NEW.scope_id
              AND t.settled_ms=NEW.settled_ms AND t.ends_ms=t.settled_ms
              AND t.processed_blocks=CAST(json_extract(t.snapshot_json,'$.hours') AS INTEGER)/4
              AND json_extract(t.snapshot_json,'$.mirror_key')=NEW.mirror_key
              AND json_extract(t.snapshot_json,'$.region_id')=CASE NEW.mirror_key
                  WHEN 'clock' THEN 'old-workshop' WHEN 'storm' THEN 'echo-mine' WHEN 'mist' THEN 'grassland' END
              AND NEW.quantity=MIN(t.processed_blocks,10-(
                  SELECT COALESCE(SUM(quantity),0) FROM mirror_clue_grants
                  WHERE player_id=NEW.player_id AND scope_id=NEW.scope_id AND mirror_key=NEW.mirror_key
              )+(
                  SELECT COUNT(*) FROM mirror_draws
                  WHERE player_id=NEW.player_id AND scope_id=NEW.scope_id AND mirror_key=NEW.mirror_key AND used_clue=1
              ))
          )
        BEGIN SELECT RAISE(ABORT,'奇镜线索与本趟实际返程或库存不符'); END""",
        """CREATE TRIGGER mirror_draw_guard BEFORE INSERT ON mirror_draws
        WHEN EXISTS(SELECT 1 FROM mirror_draws WHERE receipt_key=NEW.receipt_key
                    OR pig_instance_id=NEW.pig_instance_id)
          OR NOT EXISTS(SELECT 1 FROM players WHERE player_id=NEW.player_id AND scope_id=NEW.scope_id)
          OR (NEW.pig_instance_id IS NOT NULL AND NOT EXISTS(
            SELECT 1 FROM pig_editions e JOIN pig_instances p USING(pig_instance_id)
            WHERE e.pig_instance_id=NEW.pig_instance_id AND e.scope_id=NEW.scope_id
              AND e.series='mirror:'||NEW.mirror_key AND p.owner_player_id=NEW.player_id
              AND p.template_id='pig-mirror-'||NEW.mirror_key AND p.rarity=6
          ))
          OR (NEW.used_clue=1 AND (
            (SELECT COUNT(*) FROM mirror_draws WHERE player_id=NEW.player_id AND scope_id=NEW.scope_id
             AND day=NEW.day AND used_clue=1)>=5
            OR (SELECT COALESCE(SUM(quantity),0) FROM mirror_clue_grants
                WHERE player_id=NEW.player_id AND scope_id=NEW.scope_id AND mirror_key=NEW.mirror_key)
               <=(SELECT COUNT(*) FROM mirror_draws
                  WHERE player_id=NEW.player_id AND scope_id=NEW.scope_id AND mirror_key=NEW.mirror_key AND used_clue=1)
          ))
        BEGIN SELECT RAISE(ABORT,'奇镜抽取与本群归属、库存或当日额度不符'); END""",
        *(
            f"CREATE TRIGGER {table}_no_{op.lower()} BEFORE {op} ON {table} "
            "BEGIN SELECT RAISE(ABORT,'奇镜记录不可改写'); END"
            for table in ("mirror_clue_grants", "mirror_draws")
            for op in ("UPDATE", "DELETE")
        ),
    ),
)
