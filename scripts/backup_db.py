"""Create and verify the actual copied SQLite backup; optional Ed25519 manifest."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from assurance_ledger.config import PlatformConfig  # noqa: E402
from assurance_ledger.ledger.backup import BackupError, write_backup  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source_options = parser.add_mutually_exclusive_group()
    source_options.add_argument("--config", type=Path)
    source_options.add_argument("--source", type=Path)
    parser.add_argument("--snapshots-root", type=Path, help="File snapshot root for an explicit --source")
    parser.add_argument("--destination", type=Path, help="New database path; never overwritten")
    parser.add_argument("--checkpoint-key", type=Path, help="Ed25519 private PEM; emits signed manifest")
    signing = parser.add_mutually_exclusive_group()
    signing.add_argument("--no-checkpoint", action="store_true", help="Do not generate a signed manifest")
    signing.add_argument("--require-signed", action="store_true",
                         help="Fail without publishing if the signing key is unavailable")
    parser.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.no_checkpoint and args.checkpoint_key:
        parser.error("--no-checkpoint conflicts with --checkpoint-key")
    if args.force:
        parser.error("--force is not supported; use a fresh backup path")
    if args.source is not None and args.destination is None:
        parser.error("--source requires --destination")
    try:
        config = PlatformConfig.load(args.config) if args.source is None else None
        source = args.source if config is None else config.database
        destination = args.destination
        if destination is None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            destination = config.storage.backups / f"platform-{stamp}.db"
        key = None
        key_path = args.checkpoint_key
        if key_path is None and config is not None and not args.no_checkpoint:
            configured = config.storage.checkpoint_private_key_path
            if configured.is_file():
                key_path = configured
        if args.require_signed and key_path is None:
            raise BackupError("signed backup requires a configured or explicit Ed25519 private key")
        if key_path is not None:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

            password = os.environ.get("TEMISGUARD_SIGNING_KEY_PASSWORD")
            key = serialization.load_pem_private_key(
                key_path.read_bytes(), password=password.encode() if password else None)
            if not isinstance(key, Ed25519PrivateKey):
                raise BackupError("Ed25519 private key required")
        snapshots_root = args.snapshots_root if args.snapshots_root is not None else (
            config.storage.snapshots if config is not None else None)
        outcome = write_backup(source, destination, key, snapshots_root=snapshots_root)
    except (OSError, ValueError, TypeError, sqlite3.Error) as error:
        reason = str(error) if isinstance(error, BackupError) else type(error).__name__
        print(json.dumps({"status": "FAIL", "reason": reason}), file=sys.stderr)
        return 1
    print(json.dumps({"status": "PASS", "destination": str(destination.resolve()), **outcome}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
