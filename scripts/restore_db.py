"""Restore an authenticated TemisGuard backup to a fresh, offline SQLite path."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from assurance_ledger.ledger.backup import BackupError, restore_backup  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, help="Trusted signed backup manifest (default: backup.manifest.json)")
    parser.add_argument("--public-key", type=Path, required=True, help="Trusted Ed25519 public PEM")
    parser.add_argument("--destination", type=Path, required=True, help="Fresh path; never a live database")
    args = parser.parse_args(argv)
    manifest = args.manifest or args.backup.with_suffix(args.backup.suffix + ".manifest.json")
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        public = serialization.load_pem_public_key(args.public_key.read_bytes())
        if not isinstance(public, Ed25519PublicKey):
            raise BackupError("Ed25519 public key required")
        outcome = restore_backup(args.backup, manifest, args.destination, public)
    except (OSError, ValueError, TypeError, sqlite3.Error) as error:
        reason = str(error) if isinstance(error, BackupError) else type(error).__name__
        print(json.dumps({"status": "FAIL", "reason": reason}), file=sys.stderr)
        return 1
    print(json.dumps({"status": "PASS", "destination": str(args.destination.resolve()), **outcome}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
