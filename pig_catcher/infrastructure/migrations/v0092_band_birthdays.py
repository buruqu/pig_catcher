"""生日祭的发放、群贺卡、补发进度与 SP 邂逅各有独立回执。"""

from .admin_collectibles import ADMIN_COLLECTIBLE_SQL
from .birthday_sp import BIRTHDAY_SP_SQL
from .model import Migration

MIGRATION_0092 = Migration(
    version=92,
    name="band-birthdays-and-encore",
    statements=(
        """CREATE TABLE birthday_gifts(
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            player_id TEXT NOT NULL REFERENCES players(player_id),
            event_date TEXT NOT NULL CHECK(date(event_date,'+0 days') IS event_date),
            identity TEXT NOT NULL CHECK(length(identity)>0),
            pig_instance_id TEXT NOT NULL UNIQUE REFERENCES pig_instances(pig_instance_id),
            food_instance_id TEXT NOT NULL UNIQUE REFERENCES food_instances(food_instance_id),
            band TEXT NOT NULL CHECK(band IN ('poppin','afterglow','pastel','roselia','hhw',
                                             'morfonica','ras','mygo','mujica','yumemita')),
            granted_at TEXT NOT NULL CHECK(julianday(granted_at) IS NOT NULL),
            PRIMARY KEY(scope_id,event_date,identity,player_id)
        ) WITHOUT ROWID""",
        """CREATE TRIGGER birthday_gift_owner BEFORE INSERT ON birthday_gifts
        WHEN NOT EXISTS(
            SELECT 1 FROM pig_instances p
            JOIN food_instances f ON f.source_pig_instance_id=p.pig_instance_id
            JOIN players u ON u.player_id=p.owner_player_id AND u.scope_id=p.scope_id
            WHERE p.pig_instance_id=NEW.pig_instance_id AND f.food_instance_id=NEW.food_instance_id
            AND p.scope_id=NEW.scope_id AND f.scope_id=NEW.scope_id
            AND p.owner_player_id=NEW.player_id AND f.owner_player_id=NEW.player_id
            AND f.template_id='food-birthday-'||NEW.identity AND f.official_value=0
            AND f.effect_id='birthday_sp_chances' AND p.template_id LIKE 'pig-bandori-%'
        ) BEGIN SELECT RAISE(ABORT,'生日赠品归属或来源不符'); END""",
        """CREATE TABLE birthday_notices(
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            event_date TEXT NOT NULL CHECK(date(event_date,'+0 days') IS event_date),
            receipt_id TEXT NOT NULL UNIQUE REFERENCES command_receipts(receipt_id),
            recipients INTEGER NOT NULL CHECK(recipients>0),
            PRIMARY KEY(scope_id,event_date)
        ) WITHOUT ROWID""",
        """CREATE TRIGGER birthday_notice_owner BEFORE INSERT ON birthday_notices
        WHEN NOT EXISTS(SELECT 1 FROM command_receipts r WHERE r.receipt_id=NEW.receipt_id
            AND r.scope_id=NEW.scope_id AND r.player_id IS NULL
            AND r.command_name='pig-catcher.band-birthday' AND r.result_object_id=NEW.event_date)
        BEGIN SELECT RAISE(ABORT,'生日公告回执与本群日期不符'); END""",
        """CREATE TABLE birthday_calendar_state(
            scope_id TEXT PRIMARY KEY REFERENCES scopes(scope_id),
            last_day TEXT NOT NULL CHECK(date(last_day,'+0 days') IS last_day)
        ) WITHOUT ROWID""",
        *(
            f"""CREATE TRIGGER {table}_no_{op.lower()} BEFORE {op} ON {table}
               BEGIN SELECT RAISE(ABORT,'不允许改写生日发放与贺卡记录'); END"""
            for table in ("birthday_gifts", "birthday_notices")
            for op in ("UPDATE", "DELETE")
        ),
        *BIRTHDAY_SP_SQL,
        *ADMIN_COLLECTIBLE_SQL,
    ),
)
