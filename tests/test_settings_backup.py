import sqlite3

import pytest

from shipdocs.app import build_context
from shipdocs.services.settings import SettingsError


def test_defaults(ctx, paths):
    assert ctx.settings.get("output_root") == str(paths.root / "Generated")
    assert ctx.settings.get("backup_retention_count") == 30
    assert ctx.settings.get("auto_backup_on_startup") is True
    assert ctx.settings.get("libreoffice_path") == ""


def test_set_and_audit(ctx, tmp_path):
    changed = ctx.settings.set_many({"backup_retention_count": 5, "output_root": str(tmp_path / "o")})
    assert sorted(changed) == ["backup_retention_count", "output_root"]
    assert ctx.settings.get("backup_retention_count") == 5
    entry = ctx.audit.recent(1)[0]
    assert entry["action"] == "SETTINGS_CHANGED"
    assert ctx.settings.set_many({"backup_retention_count": 5}) == []


@pytest.mark.parametrize("key,value", [
    ("backup_retention_count", 0),
    ("backup_retention_count", 400),
    ("backup_retention_count", "10"),
    ("output_root", "relative/path"),
    ("auto_backup_on_startup", "yes"),
    ("no_such_setting", 1),
])
def test_invalid_settings_rejected(ctx, key, value):
    with pytest.raises(SettingsError):
        ctx.settings.set(key, value)


def test_invalid_value_leaves_other_settings_unchanged(ctx, tmp_path):
    with pytest.raises(SettingsError):
        ctx.settings.set_many({"output_root": str(tmp_path), "backup_retention_count": 0})
    assert ctx.settings.get("output_root") != str(tmp_path)


def test_backup_creates_verified_copy(ctx):
    info = ctx.backups.create("manual")
    assert info.path.exists() and info.path.parent == ctx.paths.backups
    copy = sqlite3.connect(info.path)
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert copy.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0] >= 1
    copy.close()
    assert ctx.audit.recent(1)[0]["action"] == "BACKUP_CREATED"


def test_backups_never_overwrite(ctx):
    a = ctx.backups.create("same", record_audit=False)
    b = ctx.backups.create("same", record_audit=False)
    assert a.path != b.path and a.path.exists() and b.path.exists()


def test_prune_keeps_newest_and_ignores_foreign_files(ctx):
    created = [ctx.backups.create("p", record_audit=False).path for _ in range(4)]
    foreign = ctx.paths.backups / "my_manual_copy.sqlite3"
    foreign.write_bytes(b"x")
    removed = ctx.backups.prune(2)
    assert removed == created[:2]
    assert all(p.exists() for p in created[2:]) and foreign.exists()


def test_startup_backup_on_reopen(paths):
    first = build_context(paths, actor="t")
    first.close()
    assert first.backups.list_backups() == []
    second = build_context(paths, actor="t")
    assert len(second.backups.list_backups()) == 1
    assert second.startup_warnings == []
    second.close()


def test_failed_backup_leaves_no_backup_file(ctx, monkeypatch):
    class FailingConn:
        def backup(self, dst):
            dst.execute("CREATE TABLE partial (x)")
            raise sqlite3.OperationalError("database or disk is full")

    real = ctx.backups.db.conn
    monkeypatch.setattr(ctx.backups.db, "conn", FailingConn())
    with pytest.raises(sqlite3.OperationalError):
        ctx.backups.create("disk-full", record_audit=False)
    monkeypatch.setattr(ctx.backups.db, "conn", real)
    assert ctx.backups.list_backups() == []
    assert list(ctx.paths.backups.iterdir()) == []


def test_concurrent_backup_staging_name_is_not_shared(ctx, monkeypatch):
    import shipdocs.services.backup as backup_mod
    monkeypatch.setattr(backup_mod, "utc_compact", lambda: "20260101T000000Z")
    stem = "shipdocs_20260101T000000Z_startup"
    # Another instance is mid-backup with the same timestamp and has reserved the first name.
    (ctx.paths.backups / f"{stem}.sqlite3.partial").write_bytes(b"")
    info = ctx.backups.create("startup", record_audit=False)
    assert info.path.name == f"{stem}_1.sqlite3"
    assert (ctx.paths.backups / f"{stem}.sqlite3.partial").read_bytes() == b""
    assert not (ctx.paths.backups / f"{stem}_1.sqlite3.partial").exists()


def test_publish_never_replaces_existing_backup(ctx, monkeypatch):
    import shipdocs.services.backup as backup_mod
    real_reserve = backup_mod.BackupService._reserve

    def reserve_then_race(self, stem):
        target, partial = real_reserve(self, stem)
        target.write_bytes(b"other instance")
        return target, partial

    monkeypatch.setattr(backup_mod.BackupService, "_reserve", reserve_then_race)
    with pytest.raises(backup_mod.BackupError):
        ctx.backups.create("manual", record_audit=False)
    assert [b.path.read_bytes() for b in ctx.backups.list_backups()] == [b"other instance"]


def test_backup_on_volume_without_hard_links(ctx, monkeypatch):
    import errno
    import shipdocs.services.backup as backup_mod

    def no_links(src, dst):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(backup_mod.os, "link", no_links)
    info = ctx.backups.create("manual", record_audit=False)
    assert ctx.backups.list_backups() == [info]
    assert not list(ctx.paths.backups.glob("*.partial"))
