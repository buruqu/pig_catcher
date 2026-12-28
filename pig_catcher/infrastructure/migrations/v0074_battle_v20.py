"""Battle v20 战利品版本门禁；平局仅落事实，不发胜者战利品。"""

from .model import Migration

MIGRATION_0074 = Migration(
    version=74,
    name="battle-v20-balance-and-dual-elite-draw",
    statements=(
        "DROP TRIGGER battle_loot_total_insert",
        """CREATE TRIGGER battle_loot_total_insert BEFORE INSERT ON battle_loot
        WHEN NEW.used>NEW.total_uses OR NOT EXISTS(
          SELECT 1 FROM battle_matches b WHERE b.battle_id=NEW.battle_id AND
          ((b.definition_version=1 AND NEW.total_uses=5)
           OR (b.definition_version BETWEEN 2 AND 20 AND NEW.total_uses=3)))
        BEGIN SELECT RAISE(ABORT,'战利品总次数与对战规则版本不符'); END""",
    ),
)
