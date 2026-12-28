"""每团首获与每周巡演赠品分别记账，同一份甜品只发一次。"""

from .model import Migration

MIGRATION_0087 = Migration(
    version=87,
    name="sp-dessert-grants",
    statements=(
        """CREATE TABLE sp_dessert_grants(
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            player_id TEXT NOT NULL REFERENCES players(player_id),
            band TEXT NOT NULL CHECK(length(band)>0),
            period TEXT NOT NULL CHECK(period='first' OR
                (strftime('%w',period) IS '1' AND date(period)=period)),
            source_id TEXT NOT NULL UNIQUE CHECK(length(source_id)>0),
            pig_instance_id TEXT NOT NULL REFERENCES pig_instances(pig_instance_id),
            food_instance_id TEXT NOT NULL UNIQUE REFERENCES food_instances(food_instance_id),
            granted_at TEXT NOT NULL,
            PRIMARY KEY(scope_id,player_id,band,period)
        )""",
        """CREATE TRIGGER sp_dessert_owner BEFORE INSERT ON sp_dessert_grants
        WHEN NOT EXISTS(
            SELECT 1 FROM food_instances f JOIN pig_instances p ON p.pig_instance_id=f.source_pig_instance_id
            JOIN players u ON u.player_id=p.owner_player_id AND u.scope_id=p.scope_id
            WHERE f.food_instance_id=NEW.food_instance_id AND f.template_id='food-sp-'||NEW.band
              AND p.pig_instance_id=NEW.pig_instance_id AND p.scope_id=NEW.scope_id AND f.scope_id=NEW.scope_id
              AND p.owner_player_id=NEW.player_id AND f.owner_player_id=NEW.player_id
              AND p.rarity=6 AND f.rarity=6 AND p.state='active' AND f.state='active'
        ) OR (NEW.period='first' AND NOT EXISTS(
            SELECT 1 FROM sp_tour_draws d JOIN sp_tour_batches b ON d.run_id=b.run_id
            JOIN sp_band_unlocks u ON u.scope_id=b.scope_id AND u.player_id=b.player_id AND u.band=b.band
            WHERE d.receipt_key=NEW.source_id AND d.roll<b.rate_bps AND b.scope_id=NEW.scope_id
              AND b.player_id=NEW.player_id AND b.band=NEW.band
        )) OR (NEW.period!='first' AND NOT EXISTS(
            SELECT 1 FROM tour_runs WHERE run_id=NEW.source_id AND scope_id=NEW.scope_id
              AND player_id=NEW.player_id AND status='active' AND stage_count=3
        ))
        BEGIN SELECT RAISE(ABORT,'SP 甜品归属或结算来源不符'); END""",
        *(
            f"CREATE TRIGGER sp_dessert_grants_no_{op.lower()} BEFORE {op} ON sp_dessert_grants "
            "BEGIN SELECT RAISE(ABORT,'SP 甜品领取记录不可改写'); END"
            for op in ("UPDATE", "DELETE")
        ),
    ),
)
