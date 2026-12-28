"""巡演档期上限从 7 提升到 10，保留旧余额、补发日期与每笔流水。"""

from .model import Migration
from .v0038_tours import MIGRATION_0038


def _original(prefix: str) -> str:
    (statement,) = (sql for sql in MIGRATION_0038.statements if sql.startswith(prefix))
    return statement


def _expand(table: str, column: str) -> tuple[str, ...]:
    # v38 至 v85 两张表的列及顺序均未变。只放宽目标列的 CHECK。
    ddl = _original(f"CREATE TABLE {table}(")
    check = f"CHECK({column} BETWEEN 0 AND 7)"
    if ddl.count(check) != 1:
        raise ValueError(f"未找到唯一的旧档期约束 {table}.{column}")
    return (
        ddl.replace(f"{table}(", f"{table}_v86(", 1).replace(check, f"CHECK({column} BETWEEN 0 AND 10)"),
        f"INSERT INTO {table}_v86 SELECT * FROM {table} ORDER BY rowid",
        f"DROP TABLE {table}",
        f"ALTER TABLE {table}_v86 RENAME TO {table}",
    )


MIGRATION_0086 = Migration(
    version=86,
    name="tour-ticket-cap-10",
    statements=(
        *_expand("tour_profiles", "tickets"),
        _original("CREATE TRIGGER tour_profile_scope_insert "),
        _original("CREATE TRIGGER tour_profiles_scope_update "),
        *_expand("tour_ticket_ledger", "balance"),
        _original("CREATE INDEX idx_tour_ticket_player "),
        _original("CREATE TRIGGER tour_ticket_ledger_no_update "),
        _original("CREATE TRIGGER tour_ticket_ledger_no_delete "),
    ),
)
