"""退出养成材料。在同一迁移事务中按群内档案汇总，保留旧流水与逐项折算依据。"""

from .model import Migration

MIGRATION_0080 = Migration(
    version=80,
    name="coin-training-and-windowed-mirrors",
    statements=(
        # NULL 只留给存量水镜，不能用切换时刻重置它们的权益。
        "ALTER TABLE water_mirror_targets ADD COLUMN expires_at TEXT",
        """CREATE TABLE material_retirement_items(
            player_id TEXT NOT NULL REFERENCES players(player_id),
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            kind TEXT NOT NULL CHECK(kind IN ('material','chest','tool')),
            resource_id TEXT NOT NULL,
            units INTEGER NOT NULL CHECK(typeof(units)='integer' AND units>0),
            rate INTEGER NOT NULL CHECK(rate>0),
            PRIMARY KEY(player_id,kind,resource_id)
        )""",
        # 未知种类、跨群流水或账实不符不能静默清零。
        """CREATE TEMP TABLE retirement_checks(ok INTEGER NOT NULL
           CONSTRAINT material_ledger_must_reconcile CHECK(ok=1))""",
        """INSERT INTO retirement_checks SELECT NOT EXISTS(
            SELECT 1 FROM material_balances
            WHERE material_id NOT IN ('training-ore','machine-parts','agility-fiber',
                                       'stage-components','travel-supplies','travel-notes')
            UNION ALL
            SELECT 1 FROM material_ledger l JOIN players p USING(player_id) WHERE l.scope_id<>p.scope_id
            UNION ALL
            SELECT 1 FROM (
                SELECT player_id,material_id,delta_units AS units FROM material_ledger
                UNION ALL SELECT player_id,material_id,-(quantity*10000000+remainder_units) FROM material_balances
            ) GROUP BY player_id,material_id HAVING SUM(units)<>0
        )""",
        """INSERT INTO material_retirement_items
           SELECT player_id,scope_id,'material',material_id,quantity*10000000+remainder_units,
                  CASE WHEN material_id='travel-notes' THEN 100 ELSE 10 END
           FROM material_balances JOIN players USING(player_id)
           WHERE quantity>0 OR remainder_units>0
           UNION ALL
           SELECT player_id,scope_id,'chest',reward_id,quantity*10000000,10
           FROM achievement_reward_inventory JOIN players USING(player_id)
           WHERE reward_type='chest' AND reward_id IN ('materials-choice','training-choice') AND quantity>0
           UNION ALL
           SELECT player_id,scope_id,'tool',tool_id,quantity*10000000,
                  CASE WHEN tool_id='region-map' THEN 460 ELSE 370 END
           FROM dispatch_tools JOIN players USING(player_id)
           WHERE tool_id IN ('region-map','sorting-box') AND quantity>0""",
        """CREATE TEMP TABLE retirement_credits(
            player_id TEXT PRIMARY KEY, scope_id TEXT NOT NULL, coins INTEGER NOT NULL
            CHECK(typeof(coins)='integer' AND coins>0), stamp TEXT NOT NULL
        )""",
        """INSERT INTO retirement_credits
           SELECT player_id,scope_id,(SUM(units*rate)+9999999)/10000000,strftime('%Y-%m-%dT%H:%M:%fZ','now')
           FROM material_retirement_items GROUP BY player_id,scope_id""",
        """INSERT INTO retirement_checks SELECT NOT EXISTS(
            SELECT 1 FROM players p JOIN retirement_credits c USING(player_id,scope_id)
            WHERE typeof(p.coin_balance+c.coins)<>'integer'
               OR p.coin_balance<>COALESCE((SELECT SUM(l.amount) FROM currency_ledger l
                   WHERE l.player_id=p.player_id AND l.scope_id=p.scope_id),0)
        )""",
        """INSERT INTO material_ledger(entry_key,player_id,scope_id,material_id,delta_units,balance_units,
                                      source_kind,source_id,occurred_at)
           SELECT 'retirement-v80:'||player_id||':'||resource_id,player_id,scope_id,resource_id,-units,0,
                  'material-retirement','v80',stamp
           FROM material_retirement_items JOIN retirement_credits USING(player_id,scope_id) WHERE kind='material'""",
        "UPDATE material_balances SET quantity=0,remainder_units=0 WHERE quantity>0 OR remainder_units>0",
        """UPDATE achievement_reward_inventory SET quantity=0,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
           WHERE reward_type='chest' AND reward_id IN ('materials-choice','training-choice') AND quantity>0""",
        "DELETE FROM dispatch_tools WHERE tool_id IN ('region-map','sorting-box')",
        "DELETE FROM achievement_material_choices",
        "DELETE FROM battle_pending WHERE operation='upgrade'",
        "DELETE FROM tour_pending WHERE operation IN ('practice','branch','upgrade','craft')",
        "DELETE FROM dispatch_pending WHERE operation IN ('start','auto','craft','convert')",
        # 折币是库存转换，不冲抵普通赚币成就，也不计作管理员发币。
        "DROP TRIGGER achievement_metric_ordinary_coin_insert",
        """CREATE TRIGGER achievement_metric_ordinary_coin_insert AFTER INSERT ON currency_ledger
           WHEN NEW.amount>0 AND NEW.reason_code NOT IN ('admin-coin-adjustment','material-retirement')
           BEGIN
             INSERT INTO achievement_metric_counters(player_id,metric_key,metric_value,updated_at)
             VALUES(NEW.player_id,'ordinary_coins_earned',NEW.amount,NEW.created_at)
             ON CONFLICT(player_id,metric_key) DO UPDATE SET
                metric_value=metric_value+NEW.amount,updated_at=NEW.created_at;
           END""",
        """INSERT INTO currency_ledger(ledger_entry_id,player_id,scope_id,amount,balance_after,reason_code,
                                      reason_text,source_object_type,source_object_id,idempotency_key,created_at)
           SELECT lower(hex(randomblob(16))),player_id,scope_id,coins,coin_balance+coins,'material-retirement',
                  '旧材料、自选份及停用器具折算','material-retirement','v80','retirement-v80:'||player_id,stamp
           FROM retirement_credits JOIN players USING(player_id,scope_id)""",
        """UPDATE players SET coin_balance=coin_balance+c.coins,updated_at=c.stamp
           FROM retirement_credits c WHERE players.player_id=c.player_id AND players.scope_id=c.scope_id""",
        "DROP TABLE retirement_credits",
        "DROP TABLE retirement_checks",
        """CREATE TRIGGER retirement_items_no_update BEFORE UPDATE ON material_retirement_items
           BEGIN SELECT RAISE(ABORT,'材料折算记录不可改写'); END""",
        """CREATE TRIGGER retirement_items_no_delete BEFORE DELETE ON material_retirement_items
           BEGIN SELECT RAISE(ABORT,'材料折算记录不可删除'); END""",
    ),
)
