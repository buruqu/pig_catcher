"""插件自有 SQLite 生命周期、迁移与事务。"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import tempfile
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite

from ..domain.errors import DatabaseError, DatabaseNotOpenError, MigrationError
from ..version import SCHEMA_VERSION
from .migrations import MIGRATIONS

_SCHEMA_MIGRATIONS_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    applied_at TEXT NOT NULL
)
"""


def safe_database_path(data_dir: Path, filename: str) -> Path:
    """把数据库文件限制在插件数据目录根部。"""

    base = Path(data_dir).resolve()
    normalized = str(filename or "").strip()
    candidate_name = Path(normalized)
    if (
        not normalized
        or candidate_name.name != normalized
        or candidate_name.is_absolute()
        or ".." in candidate_name.parts
    ):
        raise DatabaseError("数据库配置必须是插件数据目录内的单个文件名。")
    if candidate_name.suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
        raise DatabaseError("数据库文件必须使用 .db、.sqlite 或 .sqlite3 后缀。")
    return base / normalized


class DatabaseSession:
    """显式事务中的受限数据库会话。"""

    def __init__(self, connection: aiosqlite.Connection) -> None:
        self._connection = connection

    async def execute(self, sql: str, parameters: Sequence[Any] | Mapping[str, Any] = ()) -> aiosqlite.Cursor:
        return await self._connection.execute(sql, parameters)

    async def executemany(self, sql: str, parameters: Iterable[Sequence[Any]]) -> aiosqlite.Cursor:
        return await self._connection.executemany(sql, parameters)

    async def fetch_one(
        self,
        sql: str,
        parameters: Sequence[Any] | Mapping[str, Any] = (),
    ) -> aiosqlite.Row | None:
        cursor = await self._connection.execute(sql, parameters)
        return await cursor.fetchone()

    async def fetch_all(
        self,
        sql: str,
        parameters: Sequence[Any] | Mapping[str, Any] = (),
    ) -> list[aiosqlite.Row]:
        cursor = await self._connection.execute(sql, parameters)
        return list(await cursor.fetchall())


class PigCatcherDatabase:
    """使用串行写事务和有界并发只读事务的 SQLite 管理器。"""

    def __init__(
        self,
        path: Path,
        *,
        busy_timeout_ms: int = 5000,
        max_concurrent_reads: int = 4,
    ) -> None:
        self.path = Path(path)
        self.busy_timeout_ms = int(busy_timeout_ms)
        self.max_concurrent_reads = max(1, int(max_concurrent_reads))
        self._lifecycle_lock = asyncio.Lock()
        self._operation_lock = asyncio.Lock()
        self._backup_lock = asyncio.Lock()
        self._read_semaphore = asyncio.Semaphore(self.max_concurrent_reads)
        self._read_condition = asyncio.Condition()
        self._active_reads = 0
        self._is_open = False

    @property
    def is_open(self) -> bool:
        return self._is_open

    async def _connect(self, *, query_only: bool = False) -> aiosqlite.Connection:
        connection = await aiosqlite.connect(self.path, isolation_level=None)
        try:
            connection.row_factory = aiosqlite.Row
            await connection.execute("PRAGMA foreign_keys = ON")
            await connection.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
            await connection.execute("PRAGMA synchronous = NORMAL")
            if query_only:
                await connection.execute("PRAGMA query_only = ON")
            return connection
        except BaseException:
            # 连接交给事务上下文之前，初始化失败或任务取消也必须释放 SQLite 工作线程。
            await connection.close()
            raise

    async def open(self) -> None:
        """创建目录、启用 WAL 并执行全部待处理迁移。"""

        async with self._lifecycle_lock:
            if self._is_open:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            async with self._operation_lock:
                connection = await self._connect()
                try:
                    await connection.execute("PRAGMA journal_mode = WAL")
                    await self._migrate(connection)
                except (sqlite3.Error, MigrationError) as exc:
                    raise MigrationError(f"抓猪数据库初始化失败：{exc}") from exc
                finally:
                    await connection.close()
            self._is_open = True

    async def close(self) -> None:
        """停止接受新操作，并依次等待活动备份与事务结束。"""

        async with self._lifecycle_lock:
            self._is_open = False
            # 固定采用 operation -> backup 的锁序。这样即使未来调用方误在
            # 写事务上下文中请求备份，关闭流程也不会反向等待该事务。
            async with self._operation_lock:
                async with self._backup_lock:
                    async with self._read_condition:
                        await self._read_condition.wait_for(lambda: self._active_reads == 0)

    async def _migrate(self, connection: aiosqlite.Connection) -> None:
        version_row = await (await connection.execute("PRAGMA user_version")).fetchone()
        current_version = int(version_row[0]) if version_row is not None else 0
        if current_version > SCHEMA_VERSION:
            raise MigrationError(f"数据库版本 {current_version} 高于当前插件支持的 {SCHEMA_VERSION}，拒绝降级打开。")
        if current_version == SCHEMA_VERSION:
            try:
                migration_row = await (
                    await connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")
                ).fetchone()
            except sqlite3.Error:
                migration_row = None
            recorded_version = int(migration_row[0]) if migration_row is not None else -1
            if recorded_version == SCHEMA_VERSION:
                await self._validate_current_schema(connection)
                return

        # SQLite table-rebuild migrations require foreign-key enforcement to be
        # disabled before the transaction begins. Every rebuilt schema is checked
        # again with foreign_key_check before commit, then enforcement is restored.
        await connection.execute("PRAGMA foreign_keys = OFF")
        await connection.execute("BEGIN IMMEDIATE")
        try:
            await connection.execute(_SCHEMA_MIGRATIONS_SQL)
            version_row = await (await connection.execute("PRAGMA user_version")).fetchone()
            user_version = int(version_row[0]) if version_row is not None else 0
            migration_row = await (
                await connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")
            ).fetchone()
            recorded_version = int(migration_row[0]) if migration_row is not None else 0
            if user_version != recorded_version:
                raise MigrationError(f"PRAGMA user_version={user_version} 与迁移记录={recorded_version} 不一致。")
            if user_version > SCHEMA_VERSION:
                raise MigrationError(f"数据库版本 {user_version} 高于当前插件支持的 {SCHEMA_VERSION}，拒绝降级打开。")
            for migration in MIGRATIONS:
                if migration.version <= user_version:
                    continue
                if migration.version != user_version + 1:
                    raise MigrationError(f"迁移版本不连续：期望 {user_version + 1}，得到 {migration.version}。")
                for statement in migration.statements:
                    await connection.execute(statement)
                await connection.execute(
                    """
                    INSERT INTO schema_migrations(version, name, applied_at)
                    VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                    """,
                    (migration.version, migration.name),
                )
                await connection.execute(f"PRAGMA user_version = {migration.version}")
                user_version = migration.version
            if user_version != SCHEMA_VERSION:
                raise MigrationError(f"迁移结束版本 {user_version} 与代码版本 {SCHEMA_VERSION} 不一致。")
            await self._validate_current_schema(connection)
            foreign_key_rows = await (await connection.execute("PRAGMA foreign_key_check")).fetchall()
            if foreign_key_rows:
                first = tuple(foreign_key_rows[0])
                raise MigrationError(f"迁移后外键检查失败，共 {len(foreign_key_rows)} 条，首条={first}。")
            await connection.commit()
        except BaseException:
            await connection.rollback()
            raise
        finally:
            await connection.execute("PRAGMA foreign_keys = ON")

    @staticmethod
    async def _validate_current_schema(connection: aiosqlite.Connection) -> None:
        """Reject a stamped database whose critical current structures did not converge."""

        from .migrations.v0039_battles import GUARDS as BATTLE_GUARDS
        from .migrations.v0039_battles import TABLES as BATTLE_TABLES
        from .migrations.v0040_activity_achievements import GUARDS as ACTIVITY_GUARDS
        from .migrations.v0040_activity_achievements import TABLES as ACTIVITY_TABLES
        from .migrations.v0042_asset_code_lifecycle import GUARDS as ASSET_CODE_GUARDS
        from .migrations.v0043_reward_coupon_bag import GUARDS as COUPON_GUARDS
        from .migrations.v0043_reward_coupon_bag import TABLES as COUPON_TABLES
        from .migrations.v0048_feature_tool_store_ledger import GUARDS as FEATURE_STORE_GUARDS
        from .migrations.v0048_feature_tool_store_ledger import TABLES as FEATURE_STORE_TABLES
        from .migrations.v0049_battle_quota_reset import GUARDS as BATTLE_QUOTA_GUARDS
        from .migrations.v0049_battle_quota_reset import TABLES as BATTLE_QUOTA_TABLES
        from .migrations.v0056_launch_campaign_and_social_limits import GUARDS as LAUNCH_GUARDS
        from .migrations.v0056_launch_campaign_and_social_limits import TABLES as LAUNCH_TABLES
        from .migrations.v0061_window_mechanics_battle_v12 import GUARDS as WINDOW_MECHANIC_GUARDS
        from .migrations.v0061_window_mechanics_battle_v12 import TABLES as WINDOW_MECHANIC_TABLES
        from .migrations.v0062_battle_rule_v13 import GUARDS as BATTLE_LOOT_TOTAL_GUARDS
        from .migrations.v0070_feast_chains import GUARDS as FEAST_GUARDS

        required_tables = {
            "player_clover_chains",
            "player_moon_feasts",
            "red_packets",
            "red_packet_claims",
            "scheduled_reward_campaigns",
            "scheduled_reward_scopes",
            "scheduled_reward_grants",
            "player_food_effects",
            "player_roulette_state",
            "achievement_definition_snapshots",
            "achievement_profiles",
            "achievement_progress",
            "achievement_events",
            "achievement_unlocks",
            "achievement_reward_inventory",
            "achievement_metric_counters",
            "achievement_scope_targets",
            "achievement_backfill_state",
            "achievement_milestone_claims",
            "achievement_operations",
            "achievement_ticket_effects",
            "weekly_competitions",
            "weekly_competition_entries",
            "weekly_competition_settlements",
            "weekly_competition_awards",
            "material_balances",
            "material_retirement_items",
            "material_ledger",
            "asset_occupancies",
            "dispatch_profiles",
            "dispatch_teams",
            "dispatch_trips",
            "dispatch_route_progress",
            "dispatch_proficiency",
            "dispatch_contributions",
            "dispatch_souvenirs",
            "dispatch_tools",
            "dispatch_pending",
            "dispatch_choices",
            "activity_facts",
            "tour_profiles",
            "tour_ticket_ledger",
            "tour_rosters",
            "tour_proficiency",
            "tour_contributions",
            "tour_song_progress",
            "tour_protections",
            "tour_practice_days",
            "tour_runs",
            "tour_stages",
            "tour_tools",
            "tour_collections",
            "tour_pending",
            "tour_joint_invites",
            "tour_joint_reservations",
        }
        required_tables.update(BATTLE_TABLES)
        required_tables.update(ACTIVITY_TABLES)
        required_tables.update(COUPON_TABLES)
        required_tables.update(FEATURE_STORE_TABLES)
        required_tables.update(BATTLE_QUOTA_TABLES)
        required_tables.update(LAUNCH_TABLES)
        required_tables.update(WINDOW_MECHANIC_TABLES)
        required_tables.add("achievement_badge_slots")
        required_tables.add("battle_daily_second_uses")
        required_tables.update({"water_mirror_targets", "water_mirror_claims"})
        if SCHEMA_VERSION >= 85:
            required_tables.update({"sp_tour_batches", "sp_tour_draws", "sp_band_unlocks"})
        if SCHEMA_VERSION >= 87:
            required_tables.add("sp_dessert_grants")
        if SCHEMA_VERSION >= 88:
            required_tables.add("sp_admin_grants")
        if SCHEMA_VERSION >= 89:
            required_tables.update({"pig_editions", "pig_edition_claims"})
        if SCHEMA_VERSION >= 90:
            required_tables.update({"mirror_clue_grants", "mirror_draws"})
        if SCHEMA_VERSION >= 91:
            required_tables.update({"alice_dessert_grants", "alice_feasts"})
        if SCHEMA_VERSION >= 92:
            from .migrations.admin_collectibles import ADMIN_COLLECTIBLE_TABLES

            required_tables.update({*ADMIN_COLLECTIBLE_TABLES, "birthday_gifts", "birthday_notices",
                                    "birthday_calendar_state",
                                    "birthday_sp_batches", "birthday_sp_draws"})
        table_rows = await (
            await connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN ("
                + ",".join("?" for _ in required_tables)
                + ")",
                tuple(sorted(required_tables)),
            )
        ).fetchall()
        present_tables = {str(row[0]) for row in table_rows}
        missing_tables = required_tables - present_tables
        if missing_tables:
            raise MigrationError("数据库版本已是当前版，但缺少关键表：" + "、".join(sorted(missing_tables)))

        pig_columns = await (await connection.execute("PRAGMA table_info(pig_templates)")).fetchall()
        if not any(str(row[1]) == "display_tags_json" and bool(row[3]) for row in pig_columns):
            raise MigrationError("数据库缺少猪猪展示标签字段，请先完成 Schema 41 迁移。")
        instance_columns = await (await connection.execute("PRAGMA table_info(pig_instances)")).fetchall()
        if not any(str(row[1]) == "commemorative_code" and bool(row[3]) for row in instance_columns):
            raise MigrationError("数据库缺少猪猪纪念编号字段，请先完成 Schema 65 迁移。")

        clover_columns = await (await connection.execute("PRAGMA table_info(player_clover_chains)")).fetchall()
        if not {"initial_target", "cook_used", "reward_granted"}.issubset({str(row[1]) for row in clover_columns}):
            raise MigrationError("数据库缺少粉蓝冰糕三次做菜字段，请先完成 Schema 72 迁移。")
        moon_definition = await (
            await connection.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='player_moon_feasts'")
        ).fetchone()
        normalized_moon_sql = "".join(str(moon_definition[0]).lower().split()) if moon_definition else ""
        if "check(usedbetween0and18)" not in normalized_moon_sql:
            raise MigrationError("数据库月栖奖励次数约束不是 18 次，请先完成 Schema 72 迁移。")

        battle_columns = await (await connection.execute("PRAGMA table_info(battle_profiles)")).fetchall()
        if not any(str(row[1]) == "battle_form_id" and bool(row[3]) for row in battle_columns):
            raise MigrationError("数据库缺少战前形态选择字段，请先完成 Schema 73 迁移。")
        battle_loot_guard = await (
            await connection.execute("SELECT sql FROM sqlite_master WHERE name='battle_loot_total_insert'")
        ).fetchone()
        normalized_loot_sql = "".join(str(battle_loot_guard[0]).lower().split()) if battle_loot_guard else ""
        if "definition_versionbetween2and29andnew.total_uses=3)" not in normalized_loot_sql:
            raise MigrationError("数据库战利品约束未支持 Battle v29，请先完成 Schema 84 迁移。")

        upgrade_definition = await (
            await connection.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='upgrades'")
        ).fetchone()
        normalized_upgrade_sql = "".join(str(upgrade_definition[0]).lower().split()) if upgrade_definition else ""
        if "check(levelbetween0and10)" not in normalized_upgrade_sql:
            raise MigrationError("数据库永久升级等级约束不是 0 至 10，请先完成 Schema 47 迁移。")

        required_guards = {
            "idx_clover_active",
            "idx_moon_active",
            "material_ledger_no_update",
            "material_ledger_no_delete",
            "occupancy_validate_owner",
            "occupancy_validate_update",
            "occupied_pig_no_dispose",
            "occupied_pig_no_delete",
            "activity_facts_no_update",
            "activity_facts_no_delete",
            "idx_dispatch_active_team",
            "idx_dispatch_player_history",
            "idx_dispatch_unread_returns",
            "idx_dispatch_pending_choices",
            "idx_activity_facts_player_source",
            "tour_protection_owner_insert",
            "tour_protection_owner_update",
            "tour_protected_pig_no_dispose",
            "tour_protected_pig_no_delete",
            "tour_trained_pig_new_owner",
            "tour_profile_scope_insert",
            "tour_run_scope_insert",
            "tour_profiles_scope_update",
            "tour_runs_scope_update",
            "tour_roster_owner_insert",
            "tour_roster_owner_update",
            "tour_stage_owner_insert",
            "tour_joint_scope_insert",
            "tour_joint_reservation_owner",
            "tour_finished_run_no_update",
            "tour_ticket_ledger_no_update",
            "tour_ticket_ledger_no_delete",
            "tour_stages_no_update",
            "tour_stages_no_delete",
            "tour_collections_no_update",
            "tour_collections_no_delete",
            "idx_tour_active_player",
            "idx_tour_history",
            "idx_tour_collections_page",
            "idx_tour_ticket_player",
            "idx_tour_protected_player",
            "idx_tour_joint_reservation",
        }
        required_guards.update(FEAST_GUARDS)
        required_guards.update(BATTLE_GUARDS)
        required_guards.update(ACTIVITY_GUARDS)
        required_guards.update(ASSET_CODE_GUARDS)
        required_guards.update(COUPON_GUARDS)
        required_guards.update(FEATURE_STORE_GUARDS)
        required_guards.update(BATTLE_QUOTA_GUARDS)
        required_guards.update(BATTLE_LOOT_TOTAL_GUARDS)
        required_guards.update(LAUNCH_GUARDS)
        required_guards.update(WINDOW_MECHANIC_GUARDS)
        required_guards.update({"achievement_badge_slot_insert_guard", "achievement_badge_slot_update_guard"})
        required_guards.update(
            {"battle_second_use_guard", "battle_second_use_no_update", "battle_second_use_no_delete"}
        )
        required_guards.update({"catch_transfer_cap_insert", "catch_transfer_cap_update"})
        required_guards.update({"water_mirror_scope_guard", "retirement_items_no_update", "retirement_items_no_delete"})
        if SCHEMA_VERSION >= 85:
            required_guards.update({
                "sp_unlock_owner", "idx_sp_tour_queue", "sp_tour_grant", "sp_tour_spend",
                "sp_band_unlocks_no_update", "sp_band_unlocks_no_delete",
                "sp_tour_draws_no_update", "sp_tour_draws_no_delete",
            })
        if SCHEMA_VERSION >= 87:
            required_guards.update({"sp_dessert_owner", "sp_dessert_grants_no_update", "sp_dessert_grants_no_delete"})
        if SCHEMA_VERSION >= 88:
            required_guards.update({
                "sp_admin_owner", "idx_sp_admin_owner", "sp_admin_grants_no_update", "sp_admin_grants_no_delete",
            })
        if SCHEMA_VERSION >= 89:
            required_guards.update({
                "pig_edition_insert", "pig_edition_update", "pig_editions_no_delete", "idx_pig_initial_edition",
                "pig_edition_record_insert", "pig_edition_record_update", "pig_edition_claim_insert",
                "pig_edition_claims_no_update", "pig_edition_claims_no_delete",
            })
        if SCHEMA_VERSION >= 90:
            required_guards.update({
                "idx_mirror_grants", "idx_mirror_uses", "idx_mirror_wins", "mirror_grant_guard", "mirror_draw_guard",
                "mirror_clue_grants_no_update", "mirror_clue_grants_no_delete",
                "mirror_draws_no_update", "mirror_draws_no_delete",
            })
        if SCHEMA_VERSION >= 91:
            required_guards.update({
                "idx_alice_owners", "idx_alice_times", "alice_grant_guard", "alice_feast_guard",
                "alice_dessert_grants_no_update", "alice_dessert_grants_no_delete",
                "alice_feasts_no_update", "alice_feasts_no_delete",
            })
        if SCHEMA_VERSION >= 92:
            from .migrations.admin_collectibles import ADMIN_COLLECTIBLE_GUARDS, ADMIN_COLLECTIBLE_INDEXES
            from .migrations.birthday_sp import BIRTHDAY_SP_GUARDS, BIRTHDAY_SP_INDEXES

            required_guards.update({
                "birthday_gift_owner", "birthday_notice_owner",
                "birthday_gifts_no_update", "birthday_gifts_no_delete",
                "birthday_notices_no_update", "birthday_notices_no_delete",
                *BIRTHDAY_SP_GUARDS, *BIRTHDAY_SP_INDEXES, *ADMIN_COLLECTIBLE_GUARDS, *ADMIN_COLLECTIBLE_INDEXES,
            })
        guard_rows = await (
            await connection.execute("SELECT name FROM sqlite_master WHERE type IN ('trigger','index')")
        ).fetchall()
        missing_guards = required_guards - {str(row[0]) for row in guard_rows}
        if missing_guards:
            raise MigrationError("数据库缺少活动占用、保护或账本约束：" + "、".join(sorted(missing_guards)))

        for table in ("pig_instances", "food_instances"):
            indexes = await (await connection.execute(f"PRAGMA index_list({table})")).fetchall()
            active_code_index = False
            for index in indexes:
                escaped = str(index[1]).replace('"', '""')
                columns = await (await connection.execute(f'PRAGMA index_info("{escaped}")')).fetchall()
                if tuple(str(column[2]) for column in columns) != ("short_code",) or not index[2]:
                    continue
                if not index[4]:
                    raise MigrationError(f"{table}.short_code 仍是永久唯一，消耗后不能释放编号。")
                definition = await (
                    await connection.execute(
                        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (str(index[1]),)
                    )
                ).fetchone()
                normalized = "".join(str(definition[0]).lower().split()) if definition else ""
                if "wherestatein('active','locked-for-trade')" not in normalized or "collatenocase" not in normalized:
                    raise MigrationError(f"{table} 的活跃编号大小写或状态约束不正确。")
                active_code_index = True
            if not active_code_index:
                raise MigrationError(f"{table} 缺少活跃编号唯一索引。")

        index_rows = await (await connection.execute("PRAGMA index_list(player_food_effects)")).fetchall()
        source_index_found = False
        for row in index_rows:
            index_name = str(row[1])
            is_unique = bool(row[2])
            escaped_name = index_name.replace('"', '""')
            column_rows = await (await connection.execute(f'PRAGMA index_info("{escaped_name}")')).fetchall()
            columns = tuple(str(column[2]) for column in column_rows)
            if "source_food_instance_id" in columns and is_unique:
                raise MigrationError(
                    "player_food_effects.source_food_instance_id 仍带 UNIQUE 约束，会导致轮盘多奖励结算失败。"
                )
            if columns and columns[0] == "source_food_instance_id" and not is_unique:
                source_index_found = True
        if not source_index_found:
            raise MigrationError("player_food_effects 缺少来源查询索引。")

    def _require_open(self) -> None:
        if not self._is_open:
            raise DatabaseNotOpenError("抓猪数据库尚未打开。")

    @asynccontextmanager
    async def transaction(self, *, immediate: bool = True) -> AsyncIterator[DatabaseSession]:
        """开启由调用方拥有的显式事务。"""

        if immediate:
            async with self._operation_lock:
                self._require_open()
                async with self._connection_transaction(
                    immediate=True,
                    query_only=False,
                ) as session:
                    yield session
            return

        async with self._read_semaphore:
            async with self._read_condition:
                self._require_open()
                self._active_reads += 1
            try:
                async with self._connection_transaction(
                    immediate=False,
                    query_only=True,
                ) as session:
                    yield session
            finally:
                async with self._read_condition:
                    self._active_reads -= 1
                    if self._active_reads == 0:
                        self._read_condition.notify_all()

    @asynccontextmanager
    async def _connection_transaction(
        self,
        *,
        immediate: bool,
        query_only: bool,
    ) -> AsyncIterator[DatabaseSession]:
        connection = await self._connect(query_only=query_only)
        try:
            await connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield DatabaseSession(connection)
            await connection.commit()
        except BaseException:
            await connection.rollback()
            raise
        finally:
            await connection.close()

    async def fetch_one(
        self,
        sql: str,
        parameters: Sequence[Any] | Mapping[str, Any] = (),
    ) -> aiosqlite.Row | None:
        """在只读事务中查询单行。"""

        async with self.transaction(immediate=False) as session:
            return await session.fetch_one(sql, parameters)

    async def fetch_all(
        self,
        sql: str,
        parameters: Sequence[Any] | Mapping[str, Any] = (),
    ) -> list[aiosqlite.Row]:
        """在只读事务中查询多行。"""

        async with self.transaction(immediate=False) as session:
            return await session.fetch_all(sql, parameters)

    async def schema_version(self) -> int:
        row = await self.fetch_one("PRAGMA user_version")
        return int(row[0]) if row is not None else 0

    async def integrity_check(self) -> tuple[str, ...]:
        """执行只读快速完整性检查。"""

        rows = await self.fetch_all("PRAGMA quick_check")
        return tuple(str(row[0]) for row in rows)

    async def backup_to(self, destination: Path) -> Path:
        """在线备份到同目录临时文件，校验后原子替换目标。"""

        destination = Path(destination)
        if destination.resolve() == self.path.resolve():
            raise DatabaseError("数据库备份目标不能是正在使用的主数据库。")
        async with self._backup_lock:
            self._require_open()
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary_fd, temporary_name = tempfile.mkstemp(
                prefix=f".{destination.name}.",
                suffix=".tmp",
                dir=destination.parent,
            )
            os.close(temporary_fd)
            temporary_path = Path(temporary_name)
            source: aiosqlite.Connection | None = None
            target: aiosqlite.Connection | None = None
            try:
                source = await self._connect()
                target = await aiosqlite.connect(temporary_path)
                await source.backup(target)
                await target.commit()
                await self._verify_backup(target)
                await target.close()
                target = None
                await source.close()
                source = None
                os.replace(temporary_path, destination)
            except DatabaseError:
                raise
            except (OSError, sqlite3.Error) as exc:
                raise DatabaseError(f"数据库备份失败：{exc}") from exc
            finally:
                try:
                    if target is not None:
                        await target.close()
                finally:
                    try:
                        if source is not None:
                            await source.close()
                    finally:
                        try:
                            temporary_path.unlink(missing_ok=True)
                        except OSError:
                            pass
        return destination

    @staticmethod
    async def _verify_backup(connection: aiosqlite.Connection) -> None:
        rows = await (await connection.execute("PRAGMA quick_check")).fetchall()
        results = tuple(str(row[0]) for row in rows)
        if results != ("ok",):
            raise DatabaseError(f"数据库备份完整性检查失败：{results}")
