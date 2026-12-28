"""特殊猪的永久收藏序号与角色短码相互独立。"""

from .model import Migration

# 固定 v88 已开放的十款。普通团员共用模板，必须同时核对名称和星级。
_SP = """
    VALUES
        ('sp:poppin', 'SP·星之奇迹猪', 'pig-bandori-kasumi-star'),
        ('sp:afterglow', 'SP·绯红落日猪', 'pig-bandori-ran-red-highlight'),
        ('sp:pastel', 'SP·闪耀偶像猪', 'pig-bandori-aya-idol'),
        ('sp:roselia', 'SP·苍蓝蔷薇猪', 'pig-bandori-roselia-yukina'),
        ('sp:hhw', 'SP·世界微笑猪', 'pig-bandori-hhw-happy'),
        ('sp:morfonica', 'SP·蝶梦幻想猪', 'pig-bandori-mashiro-daydream'),
        ('sp:ras', 'SP·极限音爆猪', 'pig-bandori-ras-layer'),
        ('sp:mygo', 'SP·迷星企鹅猪', 'pig-bandori-tomori-penguin'),
        ('sp:mujica', 'SP·终幕人偶猪', 'pig-bandori-avemujica-sakiko'),
        ('sp:yumemita', 'SP·无限梦境猪', 'pig-bandori-yumemita-arale')
"""

MIGRATION_0089 = Migration(
    version=89,
    name="pig-editions",
    statements=(
        """CREATE TABLE pig_editions(
            pig_instance_id TEXT NOT NULL PRIMARY KEY REFERENCES pig_instances(pig_instance_id),
            scope_id TEXT NOT NULL REFERENCES scopes(scope_id),
            series TEXT NOT NULL,
            edition_number INTEGER NOT NULL CHECK(
                typeof(edition_number)='integer' AND edition_number BETWEEN 1 AND 99999999
            ),
            UNIQUE(scope_id,series,edition_number)
        ) WITHOUT ROWID""",
        """CREATE TABLE pig_edition_claims(
            scope_id TEXT NOT NULL,
            series TEXT NOT NULL,
            edition_number INTEGER NOT NULL,
            pig_instance_id TEXT NOT NULL REFERENCES pig_editions(pig_instance_id),
            initial INTEGER NOT NULL CHECK(initial IN (0,1)),
            PRIMARY KEY(scope_id,series,edition_number)
        ) WITHOUT ROWID""",
        """CREATE INDEX idx_pig_initial_edition ON pig_edition_claims(scope_id,series,edition_number)
           WHERE initial=1""",
        """CREATE TRIGGER pig_edition_claim_insert BEFORE INSERT ON pig_edition_claims
        WHEN NOT EXISTS(
            SELECT 1 FROM pig_editions WHERE pig_instance_id=NEW.pig_instance_id
            AND scope_id=NEW.scope_id AND series=NEW.series AND edition_number=NEW.edition_number
        ) OR EXISTS(
            SELECT 1 FROM pig_edition_claims WHERE scope_id=NEW.scope_id
            AND series=NEW.series AND edition_number=NEW.edition_number
        ) BEGIN SELECT RAISE(ABORT,'收藏序号已占用或归属不符'); END""",
        *(
            f"CREATE TRIGGER pig_edition_claims_no_{op.lower()} BEFORE {op} ON pig_edition_claims "
            "BEGIN SELECT RAISE(ABORT,'收藏序号占用记录不可改写'); END"
            for op in ("UPDATE", "DELETE")
        ),
        *(
            f"""CREATE TRIGGER pig_edition_record_{op.lower()} AFTER {op} ON pig_editions
            BEGIN
                INSERT INTO pig_edition_claims(scope_id,series,edition_number,pig_instance_id,initial)
                VALUES(NEW.scope_id,NEW.series,NEW.edition_number,NEW.pig_instance_id,{initial});
            END"""
            for op, initial in (("INSERT", 1), ("UPDATE", 0))
        ),
        # 包含已卖出、已移除的实例。同一时间按原写入顺序排列，不以随机 UUID 打破平局。
        f"""WITH sp(series,name,template_id) AS ({_SP})
        INSERT INTO pig_editions(pig_instance_id,scope_id,series,edition_number)
        SELECT p.pig_instance_id,p.scope_id,sp.series,
               ROW_NUMBER() OVER(PARTITION BY p.scope_id,sp.series ORDER BY p.acquired_at,p.rowid)
        FROM pig_instances p JOIN sp ON sp.template_id=p.template_id AND sp.name=p.display_name_snapshot
        WHERE p.rarity=6""",
        # 奇镜尚未开放，不从旧外观猜测身份。后续由获得事务显式传入款式键。
        f"""CREATE TRIGGER pig_edition_insert BEFORE INSERT ON pig_editions
        WHEN EXISTS(SELECT 1 FROM pig_editions WHERE pig_instance_id=NEW.pig_instance_id)
          OR (
              WITH last_issue(n) AS (
                  SELECT COALESCE(MAX(edition_number),0) FROM pig_edition_claims
                  WHERE scope_id=NEW.scope_id AND series=NEW.series AND initial=1
              )
              SELECT NEW.edition_number<=n OR NEW.edition_number-n-1 != (
                  SELECT COUNT(*) FROM pig_edition_claims WHERE scope_id=NEW.scope_id AND series=NEW.series
                  AND edition_number>n AND edition_number<NEW.edition_number
              ) FROM last_issue
          )
          OR NOT EXISTS(
              WITH sp(series,name,template_id) AS ({_SP})
              SELECT 1 FROM pig_instances p
              LEFT JOIN sp ON sp.template_id=p.template_id AND sp.name=p.display_name_snapshot AND p.rarity=6
              WHERE p.pig_instance_id=NEW.pig_instance_id AND p.scope_id=NEW.scope_id
                AND (sp.series=NEW.series OR (sp.series IS NULL AND NEW.series GLOB 'mirror:[a-z0-9]*'
                     AND substr(NEW.series,8) NOT GLOB '*[^a-z0-9_-]*'))
          )
        BEGIN SELECT RAISE(ABORT,'收藏序号、款式或所属群不符'); END""",
        """CREATE TRIGGER pig_edition_update BEFORE UPDATE ON pig_editions
        WHEN NEW.pig_instance_id!=OLD.pig_instance_id OR NEW.scope_id!=OLD.scope_id OR NEW.series!=OLD.series
        BEGIN SELECT RAISE(ABORT,'收藏序号不能转给其他猪或款式'); END""",
        """CREATE TRIGGER pig_editions_no_delete BEFORE DELETE ON pig_editions
        BEGIN SELECT RAISE(ABORT,'收藏序号不可删除'); END""",
    ),
)
