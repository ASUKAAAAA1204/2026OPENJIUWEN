"""Restore the actual central platform data, not only its event chain."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from assurance_ledger.api.app import create_app
from assurance_ledger.config import PlatformConfig, SecurityConfig, StorageConfig
from assurance_ledger.ledger.backup import BackupError, inspect, restore_backup, write_backup
from assurance_ledger.ledger.migrations import LATEST_VERSION
from assurance_ledger.ledger.sqlite_events import SQLiteEventStore
from assurance_ledger.ledger.writer import read_connection
from scripts import backup_db, restore_db
from tests.test_a_central_handoff import _platform_fixture


def _paths(root: Path):
    return (root / "backups" / "platform-copy.db",
            root / "backups" / "platform-copy.db.manifest.json",
            root / "restore" / "new-platform.db")


def test_online_signed_backup_restore_and_platform_start(tmp_path, record_testsuite_property):
    source, *_ = _platform_fixture(tmp_path)
    backup, manifest, restored = _paths(tmp_path)
    key = Ed25519PrivateKey.generate()
    pem_dir = tmp_path / "operator-keys"
    pem_dir.mkdir()
    private, public = pem_dir / "signing.pem", pem_dir / "trusted.pem"
    private.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    public.write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ))
    # Keep WAL open while the already committed last event remains in its sidecar.
    with closing(sqlite3.connect(source)) as keeper:
        assert keeper.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        keeper.execute("SELECT count(*) FROM events").fetchone()
        written = SQLiteEventStore(source).append("backup-wal-probe", {"fixture": "committed in WAL"})
        assert Path(str(source) + "-wal").stat().st_size > 0
        before = inspect(source)
        assert written["seq"] == before["event_count"]
        start = time.perf_counter()
        assert backup_db.main(["--source", str(source), "--destination", str(backup),
                               "--checkpoint-key", str(private)]) == 0
        record_testsuite_property("online_signed_backup_ms", round((time.perf_counter() - start) * 1000, 3))
        assert inspect(source) == before
    assert manifest.is_file()
    assert inspect(backup) == before
    assert not Path(str(backup) + "-wal").exists()
    source.rename(tmp_path / "original-held.db")

    start = time.perf_counter()
    arguments = ["--backup", str(backup), "--public-key", str(public), "--destination", str(restored)]
    assert restore_db.main(arguments) == 0
    record_testsuite_property("authenticated_restore_ms", round((time.perf_counter() - start) * 1000, 3))
    assert restored.read_bytes() == backup.read_bytes()
    assert restore_db.main(arguments) == 1
    assert inspect(restored) == before

    cfg = PlatformConfig(
        root=tmp_path, storage=StorageConfig(
            database=restored, outputs=tmp_path / "restore-output",
            keys=tmp_path / "restore-keys", backups=tmp_path / "restore-backups"),
        security=SecurityConfig(allowed_root=tmp_path / "restore-work", session_secret="s" * 32),
    )
    with TestClient(create_app(cfg)) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        checks = client.get("/readyz").json()["checks"]
        assert checks["database_writable"] and checks["schema_current"]
        with read_connection(restored) as db:
            assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 9


def test_restore_rejects_projection_tampering_wrong_key_and_sidecars(tmp_path):
    source, *_ = _platform_fixture(tmp_path)
    backup, manifest, restored = _paths(tmp_path)
    key = Ed25519PrivateKey.generate()
    write_backup(source, backup, key)

    with pytest.raises(BackupError, match="signature invalid"):
        restore_backup(backup, manifest, restored, Ed25519PrivateKey.generate().public_key())
    assert not restored.exists()
    restored.parent.mkdir()
    stray = Path(str(restored) + "-wal")
    stray.write_bytes(b"an existing sidecar")
    with pytest.raises(BackupError, match="sidecar already exists"):
        restore_backup(backup, manifest, restored, key.public_key())
    assert stray.read_bytes() == b"an existing sidecar"

    unchanged_chain = inspect(backup)
    with closing(sqlite3.connect(backup)) as db:
        db.execute("UPDATE runs SET title='tampered inside the SQLite projection'").close()
        db.commit()
    assert inspect(backup) == unchanged_chain  # The event chain alone cannot detect this.
    another = restored.with_name("different.db")
    with pytest.raises(BackupError, match="file digest"):
        restore_backup(backup, manifest, another, key.public_key())
    assert not another.exists()


def test_backup_rejects_corruption_and_never_publishes_partial_files(tmp_path):
    source, *_ = _platform_fixture(tmp_path)
    backup, manifest, _ = _paths(tmp_path)
    with closing(sqlite3.connect(source)) as db:
        db.execute("DROP TRIGGER events_no_update")
        db.execute("UPDATE events SET body='{}' WHERE seq=2")
        db.commit()
    with pytest.raises(BackupError, match="hash chain"):
        write_backup(source, backup, Ed25519PrivateKey.generate())
    assert not backup.exists() and not manifest.exists()


def test_startup_migration_archives_the_last_committed_wal_event(tmp_path):
    from assurance_ledger.ledger.migrations import MIGRATIONS, apply_migrations

    source = tmp_path / "old.db"
    cfg = PlatformConfig(
        root=tmp_path, storage=StorageConfig(source, tmp_path / "out", tmp_path / "keys",
                                             tmp_path / "pre-migration"),
        security=SecurityConfig(allowed_root=tmp_path / "work", session_secret="s" * 32),
    )
    with closing(sqlite3.connect(source)) as keeper:
        keeper.execute("PRAGMA journal_mode=WAL")
        apply_migrations(keeper, statements=MIGRATIONS[:1])
        just_committed = SQLiteEventStore(source).append("pre-upgrade", {"stage": "v1"})
        assert Path(str(source) + "-wal").stat().st_size > 0
        with TestClient(create_app(cfg)) as client:
            assert client.get("/healthz").status_code == 200
            backups = list(cfg.storage.backups.glob("platform-*.db"))
            assert len(backups) == 1
            facts = inspect(backups[0])
            assert facts == {"schema_version": 1, "event_count": 1,
                             "event_head": just_committed["content_hash"]}
            assert inspect(source)["schema_version"] == LATEST_VERSION


def test_legacy_startup_keeps_a_migration_copy_without_claiming_signed_restore(tmp_path):
    source = tmp_path / "legacy.db"
    store = SQLiteEventStore(source)
    committed = store.append("legacy-probe", {"fixture": True})
    cfg = PlatformConfig(
        root=tmp_path, storage=StorageConfig(source, tmp_path / "out", tmp_path / "keys",
                                             tmp_path / "pre-migration"),
        security=SecurityConfig(allowed_root=tmp_path / "work", session_secret="s" * 32),
    )
    with TestClient(create_app(cfg)) as client:
        assert client.get("/healthz").status_code == 200
        backups = list(cfg.storage.backups.glob("platform-*.db"))
        assert len(backups) == 1
        assert inspect(backups[0], allow_legacy=True) == {
            "schema_version": 0, "event_count": 1, "event_head": committed["content_hash"],
        }
        assert not list(cfg.storage.backups.glob("*.manifest.json"))
        assert inspect(source)["schema_version"] == LATEST_VERSION


@pytest.mark.parametrize("break_file", [None, "missing", "tampered"])
def test_file_snapshots_are_authenticated_and_restored_without_source(tmp_path, break_file):
    from assurance_ledger.ledger.bundle import export_bundle, verify_bundle
    from assurance_ledger.ledger.redaction import Redactor
    from assurance_ledger.ledger.snapshots import SnapshotStore

    source, *_ = _platform_fixture(tmp_path)
    backup, manifest, restored = _paths(tmp_path)
    root = tmp_path / "external"
    key = Ed25519PrivateKey.generate()
    events = SQLiteEventStore(source)
    snapshots = SnapshotStore(events, directory=root, inline_max_bytes=1)
    redactor = Redactor("v1")
    value = {"fixture": "external snapshot " * 200}
    ref = snapshots.capture(value, redactor)
    marker = events.append("external-probe", {"snapshot_refs": [ref]})
    relative = Path(ref[7:9]) / (ref[7:] + ".json")
    file = root / relative
    assert file.is_file()
    if break_file == "missing":
        file.unlink()
    elif break_file == "tampered":
        file.write_text('{"fixture":"changed"}', encoding="utf-8")
    if break_file:
        with pytest.raises(BackupError, match="failed verification"):
            write_backup(source, backup, key, snapshots_root=root)
        assert not backup.exists() and not manifest.exists()
        return

    with pytest.raises(BackupError, match="directory required"):
        write_backup(source, backup, key)
    bundle = tmp_path / "portable"
    export_bundle(events, bundle, key, snapshots_root=root)
    facts = write_backup(source, backup, key, snapshots_root=root)
    assert facts["event_head"] == marker["content_hash"]
    with read_connection(source) as db:
        assert db.execute("SELECT storage FROM snapshots WHERE ref=?", (ref,)).fetchone()[0] == "file"
    file.unlink()
    assert verify_bundle(bundle, key.public_key())["snapshots"] >= 1
    restore_backup(backup, manifest, restored, key.public_key())
    recovered = SnapshotStore(SQLiteEventStore(restored), directory=tmp_path / "new-root", inline_max_bytes=1)
    assert recovered.read(ref)["value"] == value
    assert recovered.capture(value, redactor) == ref
    with closing(sqlite3.connect(restored)) as db:
        with pytest.raises(sqlite3.IntegrityError, match="append only"):
            db.execute("UPDATE snapshots SET body='{}' WHERE ref=?", (ref,))


def test_required_signing_does_not_silently_publish_unsigned_backup(tmp_path, capsys):
    source, *_ = _platform_fixture(tmp_path)
    backup, manifest, _ = _paths(tmp_path)
    opts = ["--source", str(source), "--destination", str(backup)]
    assert backup_db.main([*opts, "--require-signed"]) == 1
    assert "signed backup requires" in capsys.readouterr().err
    assert not backup.exists() and not manifest.exists()

    key = Ed25519PrivateKey.generate()
    private = tmp_path / "backup-private.pem"
    private.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    assert backup_db.main([*opts, "--require-signed", "--checkpoint-key", str(private)]) == 0
    assert backup.is_file() and manifest.is_file()


@pytest.mark.parametrize("corrupted", [False, True])
def test_container_migrate_cli_uses_validated_wal_backup_before_upgrade(tmp_path, capsys, corrupted):
    from assurance_ledger.ledger.migrations import MIGRATIONS, apply_migrations, current_version
    from scripts import migrate_db

    source = tmp_path / "platform.db"
    backups = tmp_path / "backups"
    config = tmp_path / "platform.toml"
    config.write_text(
        f'[storage]\ndatabase="{source.as_posix()}"\nbackups="{backups.as_posix()}"\n'
        f'[security]\nallowed_root="{(tmp_path / "workspaces").as_posix()}"\n',
        encoding="utf-8")
    with closing(sqlite3.connect(source)) as keeper:
        keeper.execute("PRAGMA journal_mode=WAL")
        apply_migrations(keeper, statements=MIGRATIONS[:1])
        last = SQLiteEventStore(source).append("deployment-wal-proof", {"fixture": "container migration"})
        assert Path(str(source) + "-wal").stat().st_size > 0
        if corrupted:
            keeper.execute("DROP TRIGGER events_no_update")
            keeper.execute("UPDATE events SET body='{}' WHERE seq=?", (last["seq"],))
            keeper.commit()
        args = ["--config", str(config)]
        assert migrate_db.main(args) == int(corrupted)
        found = list(backups.glob("platform-pre-migrate-*.db"))
        if corrupted:
            assert "未开始迁移" in capsys.readouterr().err
            assert current_version(keeper) == 1
            assert found == []
        else:
            assert current_version(keeper) == LATEST_VERSION
            assert len(found) == 1
            assert inspect(found[0]) == {"schema_version": 1, "event_count": 1,
                                         "event_head": last["content_hash"]}
            assert migrate_db.main(args) == 0
            assert found == list(backups.glob("platform-pre-migrate-*.db"))


def test_container_and_api_reject_database_from_future_version(tmp_path, monkeypatch, capsys):
    from assurance_ledger.ledger.migrations import current_version
    from scripts import migrate_db

    source, *_ = _platform_fixture(tmp_path)
    backups = tmp_path / "future-backups"
    config = PlatformConfig(
        root=tmp_path, storage=StorageConfig(source, tmp_path / "out", tmp_path / "keys", backups),
        security=SecurityConfig(allowed_root=tmp_path / "work", session_secret="s" * 32))
    with closing(sqlite3.connect(source)) as db:
        db.execute("INSERT INTO schema_version VALUES (?, ?)", (LATEST_VERSION + 1, "future"))
        db.commit()
    monkeypatch.setattr(migrate_db.PlatformConfig, "load", lambda _path: config)
    assert migrate_db.main([]) == 1
    assert "database schema is newer" in capsys.readouterr().err
    with pytest.raises(BackupError, match="newer than this platform"):
        with TestClient(create_app(config)):
            pytest.fail("API accepted a future schema")
    with read_connection(source) as db:
        assert current_version(db) == LATEST_VERSION + 1
    assert not list(backups.glob("*.db"))
