"""Consistent SQLite backup and authenticated, no-overwrite restore."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .canonical import canonical_bytes, parse_json, utc_iso
from .chain import GENESIS, verify_database
from .migrations import LATEST_VERSION, current_version
from .snapshots import SnapshotError, SnapshotStore

DOMAIN = "temisguard-sqlite-backup-v1"
_SHA256 = re.compile(r"sha256:[0-9a-f]{64}")
_TABLES = {"events", "snapshots", "runs", "users", "workers", "turns", "schema_version"}


class BackupError(ValueError):
    """Invalid backup, source or destination."""


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5.0)


def inspect(path: Path, *, allow_legacy: bool = False) -> dict[str, Any]:
    """Check the copied database, including projections outside the ledger hash chain."""
    with closing(_ro(path.resolve(strict=True))) as db:
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok":
            raise BackupError("SQLite integrity check failed")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise BackupError("SQLite foreign keys are inconsistent")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        version = current_version(db) if "schema_version" in tables else 0
        legacy = version == 0 and allow_legacy
        if not legacy:
            if not _TABLES <= tables:
                raise BackupError("platform schema tables missing")
            if not 1 <= version <= LATEST_VERSION:
                raise BackupError("unsupported platform schema version")
        snapshot_columns = {row[1] for row in db.execute("PRAGMA table_info(snapshots)")}
        if "storage" in snapshot_columns and db.execute(
                "SELECT 1 FROM snapshots WHERE storage != 'inline' LIMIT 1").fetchone():
            raise BackupError("backup is not self-contained")
        chain = (verify_database(db) if "events" in tables else
                 {"status": "unverified", "count": 0, "head": GENESIS})
        if chain["status"] not in ("verified", "unverified") or "head" not in chain:
            raise BackupError("event hash chain is invalid")
        return {"schema_version": version, "event_count": chain["count"], "event_head": chain["head"]}



def _embed_file_snapshots(db: sqlite3.Connection, directory: Path | None) -> None:
    columns = {row[1] for row in db.execute("PRAGMA table_info(snapshots)")}
    if "storage" not in columns:
        return  # A pre-file-storage schema may still be archived for migration.
    rows = db.execute("SELECT ref FROM snapshots WHERE storage='file' ORDER BY ref").fetchall()
    if not rows:
        return
    if directory is None:
        raise BackupError("snapshot directory required for file-backed backup")
    trigger = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='snapshots_no_update'"
    ).fetchone()
    if not trigger or not trigger[0]:
        raise BackupError("snapshot append-only trigger missing")
    # Change representation only in the unpublished copy; refs and chain stay unchanged.
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("DROP TRIGGER snapshots_no_update")
        for (ref,) in rows:
            try:
                value = SnapshotStore.read_on(db, ref, directory=directory)
            except SnapshotError as exc:
                raise BackupError("file-backed snapshot failed verification") from exc
            db.execute("UPDATE snapshots SET body=?, storage='inline' WHERE ref=?",
                       (canonical_bytes(value).decode("utf-8"), ref))
        db.execute(trigger[0])
    except BaseException:
        db.rollback()
        raise
    db.commit()


def _hash(path: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as data:
        for block in iter(lambda: data.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
    return {"sha256": "sha256:" + digest.hexdigest(), "size_bytes": size}


def _sync(path: Path) -> None:
    with path.open("rb+") as handle:
        os.fsync(handle.fileno())


def _assert_fresh(path: Path) -> None:
    # A leftover SQLite sidecar must never be associated with a different database.
    for tail in ("", "-journal", "-wal", "-shm"):
        candidate = Path(str(path) + tail)
        if candidate.exists() or candidate.is_symlink():
            raise BackupError("destination or SQLite sidecar already exists")


def _manifest(payload: dict[str, Any], private_key) -> dict[str, Any]:
    signature = private_key.sign(canonical_bytes(payload))
    return {**payload, "signature": base64.b64encode(signature).decode("ascii")}


def _verified_manifest(manifest: Path, public_key) -> dict[str, Any]:
    from cryptography.exceptions import InvalidSignature

    if manifest.stat().st_size > 16384:
        raise BackupError("backup manifest is too large")
    value = parse_json(manifest.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or set(value) != {
        "domain", "created_at", "sha256", "size_bytes", "schema_version",
        "event_count", "event_head", "signature",
    }:
        raise BackupError("backup manifest schema invalid")
    payload = {k: v for k, v in value.items() if k != "signature"}
    if (payload["domain"] != DOMAIN
            or not isinstance(payload["created_at"], str)
            or type(payload["size_bytes"]) is not int or payload["size_bytes"] <= 0
            or type(payload["schema_version"]) is not int
            or not 1 <= payload["schema_version"] <= LATEST_VERSION
            or type(payload["event_count"]) is not int or payload["event_count"] < 0
            or any(not isinstance(payload[key], str) or _SHA256.fullmatch(payload[key]) is None
                   for key in ("sha256", "event_head"))):
        raise BackupError("backup manifest values invalid")
    try:
        public_key.verify(base64.b64decode(value["signature"], validate=True), canonical_bytes(payload))
    except (InvalidSignature, TypeError, ValueError) as error:
        raise BackupError("backup manifest signature invalid") from error
    return payload


def write_backup(source: Path, destination: Path, private_key=None,
                 *, timeout: float = 30.0, allow_legacy: bool = False,
                 snapshots_root: Path | None = None) -> dict[str, Any]:
    """Copy a live WAL-consistent SQLite snapshot; publish only the checked copy."""
    if allow_legacy and private_key is not None:
        raise BackupError("legacy migration backups cannot be signed for restore")
    source = source.resolve(strict=True)
    destination = destination.parent.resolve() / destination.name
    _assert_fresh(destination)
    if not source.is_file() or source == destination:
        raise BackupError("backup needs a source file and a new destination")
    anchor = destination.with_suffix(destination.suffix + ".manifest.json")
    if anchor.exists() or anchor.is_symlink():
        raise BackupError("manifest destination already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".backup-", dir=destination.parent) as folder:
        stage = Path(folder) / "staged.db"
        deadline = time.monotonic() + timeout

        def progress(_status, _remaining, _total):
            if time.monotonic() > deadline:
                raise BackupError("SQLite online backup exceeded its time budget")

        with closing(_ro(source)) as live, closing(sqlite3.connect(stage, timeout=5.0)) as copy:
            copy.execute("PRAGMA synchronous=FULL")
            live.backup(copy, pages=256, progress=progress, sleep=0.05)
            if copy.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise BackupError("copied database cannot be made self-contained")
            _embed_file_snapshots(copy, snapshots_root)
        facts = inspect(stage, allow_legacy=allow_legacy)
        _sync(stage)
        envelope = {"domain": DOMAIN, "created_at": utc_iso(), **_hash(stage), **facts}
        staged_anchor = Path(folder) / "manifest.json"
        if private_key is not None:
            staged_anchor.write_bytes(canonical_bytes(_manifest(envelope, private_key)))
            _sync(staged_anchor)
        _assert_fresh(destination)
        os.link(stage, destination)
        try:
            if private_key is not None:
                os.link(staged_anchor, anchor)
        except OSError:
            if destination.exists() and os.path.samefile(stage, destination):
                destination.unlink()
            raise
    return {**envelope, "signed": private_key is not None}


def restore_backup(source: Path, manifest: Path, destination: Path, public_key) -> dict[str, Any]:
    """Authenticate and inspect the exact staged bytes before restoring to a fresh file."""
    source = source.resolve(strict=True)
    manifest = manifest.resolve(strict=True)
    destination = destination.parent.resolve() / destination.name
    _assert_fresh(destination)
    payload = _verified_manifest(manifest, public_key)
    if source.stat().st_size != payload["size_bytes"]:
        raise BackupError("backup file digest or size does not match signed manifest")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=destination.parent) as folder:
        stage = Path(folder) / "staged.db"
        shutil.copyfile(source, stage)
        observed = _hash(stage)
        if (observed["size_bytes"] != payload["size_bytes"]
                or not hmac.compare_digest(observed["sha256"], payload["sha256"])):
            raise BackupError("backup file digest does not match signed manifest")
        facts = inspect(stage)
        if any(facts[key] != payload[key] for key in facts):
            raise BackupError("backup schema or ledger checkpoint mismatch")
        _sync(stage)
        _assert_fresh(destination)
        os.link(stage, destination)
    return {**payload, "signature_verified": True}


def backup_before_migration(source: Path, directory: Path, *,
                            snapshots_root: Path | None = None) -> Path | None:
    """Preserve the last committed pre-upgrade state before any migration writer starts."""
    if not source.exists() or source.stat().st_size == 0:
        return None
    with closing(_ro(source.resolve(strict=True))) as db:
        version = (current_version(db) if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'"
        ).fetchone() else 0)
    if version > LATEST_VERSION:
        raise BackupError("database schema is newer than this platform")
    if version == LATEST_VERSION:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = directory / f"platform-pre-migrate-{stamp}.db"
    write_backup(source, destination, allow_legacy=True, snapshots_root=snapshots_root)
    return destination
