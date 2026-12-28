"""维护巡检不可遗漏可切换贴纸，也不能清理未确认引用的目录。"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing

import pytest

from pig_catcher.assets import AssetCatalogStorage
from pig_catcher.infrastructure.database import PigCatcherDatabase
from pig_catcher.infrastructure.repositories import OperationsRepository
from pig_catcher.services.maintenance import MaintenanceOptions, MaintenanceRunner


@pytest.fixture
async def runner(tmp_path):
    db = PigCatcherDatabase(tmp_path / "fixture.sqlite3")
    await db.open()
    try:
        options = MaintenanceOptions(15, True, False, 24, 7, 12)
        yield MaintenanceRunner(
            db,
            AssetCatalogStorage(tmp_path),
            tmp_path,
            options,
            logger=logging.getLogger("asset-test"),
        )
    finally:
        await db.close()


async def test_scan_retains_alternate_only_in_backup(runner):
    async with runner.database.transaction() as session:
        await session.execute(
            """INSERT INTO asset_manifest_imports
            VALUES ('catalog','sample',4,'local','catalog',1,'active','2026-12-14')"""
        )
        await session.execute(
            """INSERT INTO pig_templates(
               template_id,catalog_hash,display_name,rarity,scope_type,description,image_relpath,
               alternate_image_relpath,image_sha256,image_fit,length_min,length_max,weight_min,weight_max,
               fat_profile,source_label,license,consent_status,enabled,created_at,updated_at)
            VALUES('test','catalog','甲',1,'common','测试','main.png','sticker.png','sample','contain',
                10,20,30,40,'lean','fixture','','not-required',0,'2026-12-14','2026-12-14')"""
        )
    runner.backups_dir.mkdir()
    backup = await runner.database.backup_to(runner.backups_dir / "test.sqlite3")
    (runner.data_dir / "main.png").write_bytes(b"exists")
    report = await runner.run_once()
    assert (report.active_asset_file_count, report.missing_asset_file_count) == (2, 1)
    async with runner.database.transaction() as session:
        await session.execute("UPDATE pig_templates SET alternate_image_relpath=''")
        assert await OperationsRepository().active_asset_paths(session) == ("main.png",)
    assert runner._backup_asset_paths([backup]) == (("main.png", "sticker.png"), 0)


async def test_backup_uncheckpointed_wal_halts_asset_pruning(runner):
    runner.backups_dir.mkdir()
    backup = await runner.database.backup_to(runner.backups_dir / "moving.sqlite3")
    with closing(sqlite3.connect(backup)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE test_marker(value TEXT)")
        writer.commit()
        assert backup.with_name(backup.name + "-wal").stat().st_size > 0
        report = await runner.run_once()
        assert report.catalog_cleanup_skipped
    assert not (await runner.run_once()).catalog_cleanup_skipped


async def test_pre_sticker_backups_and_unreadable_files(runner):
    runner.backups_dir.mkdir()
    legacy = runner.backups_dir / "legacy.sqlite3"
    with closing(sqlite3.connect(legacy)) as old:
        old.executescript(
            "CREATE TABLE pig_templates(image_relpath TEXT);"
            "CREATE TABLE food_templates(image_relpath TEXT);"
            "INSERT INTO food_templates VALUES('food.png');"
            "INSERT INTO pig_templates VALUES('pig.png');"
        )
    assert runner._backup_asset_paths([legacy]) == (("food.png", "pig.png"), 0)
    (runner.backups_dir / "unreadable.sqlite3").write_bytes(b"damaged")
    report = await runner.run_once()
    assert report.catalog_cleanup_skipped
    assert report.integrity_results == ("ok",)


async def test_maintenance_delays_busy_backup_without_blocking_new_copy(runner, monkeypatch):
    from dataclasses import replace

    runner.options = replace(runner.options, auto_backup_enabled=True, backup_retention_count=1)
    runner.backups_dir.mkdir()
    locked = await runner.database.backup_to(runner.backups_dir / "busy.sqlite3")
    sidecar = locked.with_name(locked.name + "-shm")
    sidecar.write_bytes(b"busy companion")
    original = type(locked).unlink

    def deny_one(path, *args, **kwargs):
        if path == locked:
            raise PermissionError("sharing violation")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patcher:
        patcher.setattr(type(locked), "unlink", deny_one)
        report = await runner.run_once()
        assert report.backup_path and report.backup_path.is_file()
        assert report.removed_backups == 0 and report.removed_backup_bytes == 0
        assert locked.is_file() and sidecar.read_bytes() == b"busy companion"
    second = await runner.run_once()
    assert second.backup_path is None and second.removed_backups == 1
    assert not locked.exists() and not sidecar.exists()
    assert report.backup_path.is_file()


async def test_maintenance_delays_busy_orphan_sidecar(runner, monkeypatch):
    runner.backups_dir.mkdir()
    orphan = runner.backups_dir / "past.sqlite3-shm"
    orphan.write_bytes(b"shm")
    original = type(orphan).unlink

    def deny_one(path, *args, **kwargs):
        if path == orphan:
            raise PermissionError("sharing violation")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patcher:
        patcher.setattr(type(orphan), "unlink", deny_one)
        assert runner._prune_backups() == (0, 0)
        assert orphan.exists()
    assert runner._prune_backups() == (0, 3)
    assert not orphan.exists()
