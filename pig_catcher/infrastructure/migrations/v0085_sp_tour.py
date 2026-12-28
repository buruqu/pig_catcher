"""限定乐队首获档案、三站邂逅资格和普通抓猪的逐次使用记录。"""

from .model import Migration

MIGRATION_0085 = Migration(
    version=85,
    name="tour-sp-encounters",
    statements=(
        """CREATE TABLE sp_band_unlocks(
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            player_id TEXT NOT NULL REFERENCES players(player_id),
            band TEXT NOT NULL CHECK(length(band)>0),
            acquired_at TEXT NOT NULL,
            PRIMARY KEY(scope_id,player_id,band)
        )""",
        """CREATE TRIGGER sp_unlock_owner BEFORE INSERT ON sp_band_unlocks
        WHEN NOT EXISTS(SELECT 1 FROM players WHERE player_id=NEW.player_id AND scope_id=NEW.scope_id)
        BEGIN SELECT RAISE(ABORT,'SP 首获归属不符'); END""",
        """CREATE TABLE sp_tour_batches(
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL UNIQUE REFERENCES tour_runs(run_id),
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            player_id TEXT NOT NULL REFERENCES players(player_id),
            band TEXT NOT NULL CHECK(length(band)>0),
            rate_bps INTEGER NOT NULL CHECK(rate_bps IN (10,20,30,50,200)),
            granted INTEGER NOT NULL CHECK(granted BETWEEN 1 AND 5),
            remaining INTEGER NOT NULL CHECK(remaining BETWEEN 0 AND granted)
        )""",
        """CREATE INDEX idx_sp_tour_queue ON sp_tour_batches(scope_id,player_id,sequence) WHERE remaining>0""",
        """CREATE TRIGGER sp_tour_grant BEFORE INSERT ON sp_tour_batches
        WHEN NEW.granted!=NEW.remaining OR NOT EXISTS(
            SELECT 1 FROM tour_runs WHERE run_id=NEW.run_id AND scope_id=NEW.scope_id AND player_id=NEW.player_id
            AND status='active' AND stage_count=3)
            OR NEW.granted+(SELECT COALESCE(SUM(remaining),0) FROM sp_tour_batches
                WHERE scope_id=NEW.scope_id AND player_id=NEW.player_id AND remaining>0)>35
        BEGIN SELECT RAISE(ABORT,'SP 邂逅名额或巡演归属不符'); END""",
        """CREATE TRIGGER sp_tour_spend BEFORE UPDATE ON sp_tour_batches
        WHEN NEW.remaining!=OLD.remaining-1 OR NEW.sequence!=OLD.sequence OR NEW.run_id!=OLD.run_id
            OR NEW.scope_id!=OLD.scope_id OR NEW.player_id!=OLD.player_id OR NEW.band!=OLD.band
            OR NEW.rate_bps!=OLD.rate_bps OR NEW.granted!=OLD.granted
        BEGIN SELECT RAISE(ABORT,'每次抓猪只能使用一次 SP 邂逅机会'); END""",
        """CREATE TABLE sp_tour_draws(
            receipt_key TEXT PRIMARY KEY NOT NULL CHECK(length(receipt_key)>0),
            run_id TEXT NOT NULL REFERENCES sp_tour_batches(run_id),
            roll INTEGER NOT NULL CHECK(roll BETWEEN 0 AND 9999),
            batch_remaining INTEGER NOT NULL CHECK(batch_remaining BETWEEN 0 AND 4),
            remaining INTEGER NOT NULL CHECK(remaining BETWEEN batch_remaining AND 34),
            UNIQUE(run_id,batch_remaining)
        )""",
        *(
            f"CREATE TRIGGER {table}_no_{operation.lower()} BEFORE {operation} ON {table} "
            "BEGIN SELECT RAISE(ABORT,'SP 首获与邂逅记录不可改写'); END"
            for table in ("sp_band_unlocks", "sp_tour_draws")
            for operation in ("UPDATE", "DELETE")
        ),
    ),
)
