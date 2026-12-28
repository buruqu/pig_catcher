"""只读核验已封存的抓猪 SQLite 在线备份，输出聚合结果，不读取回执正文或用户昵称。

从插件目录执行 python -m tools.verify_release_storage_snapshot --snapshot <副本文件>。
不要传入运行中的数据库。脚本不迁移、不修复、不发消息。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from pig_catcher.version import SCHEMA_VERSION


def _snapshot_signature(path: Path) -> tuple[int, int]:
    for suffix in ("-wal", "-journal"):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.is_file() and sidecar.stat().st_size:
            raise ValueError("副本含未合并日志，请先重新创建独立的在线备份。")
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def _has_unique_key(conn: sqlite3.Connection, table: str) -> bool:
    for name, unique, partial in conn.execute('SELECT name, "unique", partial FROM pragma_index_list(?)', (table,)):
        if unique and not partial:
            columns = [row[0] for row in conn.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno", (name,))]
            if columns == ["idempotency_key"]:
                return True
    return False


def verify(snapshot: Path) -> dict:
    path = snapshot.resolve(strict=True)
    before = _snapshot_signature(path)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")

        def count(sql: str) -> int:
            return int(connection.execute(sql).fetchone()[0])

        schema = count("PRAGMA user_version")
        if schema != SCHEMA_VERSION:
            raise ValueError(f"副本 Schema {schema}，当前验收基线 {SCHEMA_VERSION}，未改写。")
        tables = ("players", "command_receipts", "currency_ledger", "red_packets", "trade_offers", "scopes")
        counts = {table: count(f"SELECT COUNT(*) FROM {table}") for table in tables}
        counts["template_images"] = count(
            """SELECT (SELECT COUNT(*) FROM pig_templates) + (SELECT COUNT(*) FROM food_templates)
              + (SELECT COUNT(*) FROM pig_templates WHERE alternate_image_relpath<>'')"""
        )
        errors = {
            "missing_receipt_key": int(not _has_unique_key(connection, "command_receipts")),
            "missing_ledger_key": int(not _has_unique_key(connection, "currency_ledger")),
            "missing_quota_index": int(
                [
                    r[0]
                    for r in connection.execute(
                        "SELECT name FROM pragma_index_info('idx_command_receipts_player_command_created_quota') "
                        "ORDER BY seqno"
                    )
                ]
                != ["player_id", "command_name", "created_at", "catch_quota_cost"]
            ),
            "ledger_balance": count(
                """SELECT COUNT(*) FROM players p LEFT JOIN (
                    SELECT player_id,SUM(amount) AS total FROM currency_ledger GROUP BY player_id
                ) l ON l.player_id=p.player_id WHERE p.coin_balance<>COALESCE(l.total,0)"""
            ),
            "packet_conservation": count(
                """SELECT COUNT(*) FROM red_packets r LEFT JOIN (
                    SELECT packet_id,SUM(amount) AS coins,COUNT(*) AS claims FROM red_packet_claims GROUP BY packet_id
                ) c ON c.packet_id=r.packet_id
                WHERE r.total_coins <> r.remaining_coins + COALESCE(c.coins,0)
                   OR r.total_count <> r.remaining_count + COALESCE(c.claims,0)
                   OR r.refunded_coins <> CASE WHEN r.status='expired' AND r.funding='player'
                      THEN r.remaining_coins ELSE 0 END"""
            ),
            "claim_scope": count(
                """SELECT COUNT(*) FROM red_packet_claims c JOIN red_packets r USING(packet_id)
                JOIN players p ON p.player_id=c.player_id WHERE p.scope_id<>r.scope_id"""
            ),
        }
        for table, owner in (
            ("command_receipts", "player_id"),
            ("currency_ledger", "player_id"),
            ("pig_instances", "owner_player_id"),
            ("food_instances", "owner_player_id"),
            ("red_packets", "sender_player_id"),
            ("trade_offers", "sender_player_id"),
            ("trade_offers", "recipient_player_id"),
        ):
            errors[f"{table}_{owner}_scope"] = count(
                f"SELECT COUNT(*) FROM {table} item LEFT JOIN players p ON item.{owner}=p.player_id "
                f"WHERE item.{owner} IS NOT NULL AND (p.player_id IS NULL OR p.scope_id<>item.scope_id)"
            )
        for kind in ("pig", "food"):
            errors[f"{kind}_trade_unbacked"] = count(
                f"""SELECT COUNT(*) FROM trade_offers t LEFT JOIN {kind}_instances i
                  ON i.{kind}_instance_id=t.asset_instance_id AND i.scope_id=t.scope_id AND i.state='locked-for-trade'
                 AND i.locked_trade_id=t.trade_id AND i.owner_player_id=t.sender_player_id
                 WHERE t.status='pending' AND t.asset_kind='{kind}' AND i.{kind}_instance_id IS NULL"""
            )
            errors[f"{kind}_trade_orphan_lock"] = count(
                f"""SELECT COUNT(*) FROM {kind}_instances i LEFT JOIN trade_offers t
                  ON i.locked_trade_id=t.trade_id AND t.status='pending' AND t.asset_kind='{kind}'
                 AND i.{kind}_instance_id=t.asset_instance_id AND i.scope_id=t.scope_id
                 WHERE i.state='locked-for-trade' AND t.trade_id IS NULL"""
            )
    if _snapshot_signature(path) != before:
        raise RuntimeError("检查期间副本发生变化，请重新封存后再验。")
    return {"ok": not any(errors.values()), "schema": schema, "counts": counts, "errors": errors}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    result = verify(parser.parse_args().snapshot)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
