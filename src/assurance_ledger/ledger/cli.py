"""Explicit checkpoint export/verification CLI. Keys are provisioned externally."""
import argparse
import json
import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .bundle import export_bundle, verify_bundle
from .chain import GENESIS
from .sqlite_events import SQLiteEventStore
from .writer import read_connection


def retain_checkpoint(bundle: Path, target: Path) -> None:
    """Publish an independent checkpoint without overwriting existing evidence."""
    payload = (bundle / 'checkpoint.json').read_bytes()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.checkpoint-', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink()
            raise
    try:
        # NTFS/POSIX hard-link publication is atomic and refuses an existing name.
        os.link(temporary, target)
    except FileExistsError:
        if target.read_bytes() != payload:
            raise ValueError('external checkpoint exists with different contents') from None
    finally:
        temporary.unlink()


def _require_same_ledger(database: Path, verified: dict) -> None:
    """A retry may finish publishing only an actual prefix of the requested ledger."""
    count = verified['count']
    if count == 0:
        if verified['head'] != GENESIS:
            raise ValueError('invalid empty ledger checkpoint')
        return
    with read_connection(database) as db:
        row = db.execute('SELECT content_hash FROM events WHERE seq=?', (count,)).fetchone()
    if row is None or row[0] != verified['head']:
        raise ValueError('retained bundle does not belong to this ledger')


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    export = sub.add_parser('export')
    export.add_argument('--database', type=Path, required=True)
    export.add_argument('--snapshots-root', type=Path, help='configured file snapshot root')
    export.add_argument('--destination', type=Path, required=True)
    export.add_argument('--private-key', type=Path, required=True)
    export.add_argument('--checkpoint-out', type=Path, help='retain a no-overwrite checkpoint outside the bundle')
    verify = sub.add_parser('verify')
    verify.add_argument('--bundle', type=Path, required=True)
    verify.add_argument('--public-key', type=Path, required=True)
    verify.add_argument('--trusted-checkpoint', type=Path, help='independently retained checkpoint for this export')
    args = parser.parse_args(argv)
    try:
        if args.command == 'export':
            if not args.database.is_file():
                raise ValueError('database missing')
            password = os.environ.get('TEMISGUARD_SIGNING_KEY_PASSWORD')
            key = serialization.load_pem_private_key(
                args.private_key.read_bytes(), password=password.encode() if password else None)
            if not isinstance(key, Ed25519PrivateKey):
                raise ValueError('Ed25519 required')
            if args.checkpoint_out is None:
                result = export_bundle(SQLiteEventStore(args.database), args.destination, key, snapshots_root=args.snapshots_root)
            else:
                destination = args.destination.resolve()
                anchor = args.checkpoint_out.resolve()
                if anchor.is_relative_to(destination) or anchor in (
                    args.database.resolve(), args.private_key.resolve(),
                ):
                    raise ValueError('checkpoint path must be independent of bundle, database and key')
                if not destination.exists():
                    export_bundle(SQLiteEventStore(args.database), destination, key, snapshots_root=args.snapshots_root)
                result = verify_bundle(destination, key.public_key())
                _require_same_ledger(args.database, result)
                retain_checkpoint(destination, anchor)
        else:
            key = serialization.load_pem_public_key(args.public_key.read_bytes())
            if not isinstance(key, Ed25519PublicKey):
                raise ValueError('Ed25519 required')
            trusted = args.trusted_checkpoint
            if trusted is not None and trusted.resolve().is_relative_to(args.bundle.resolve()):
                raise ValueError("trusted checkpoint cannot come from the bundle directory")
            result = verify_bundle(args.bundle, key, trusted_checkpoint=trusted)
    except Exception:
        # Do not echo key material, raw payloads or password-bearing exceptions.
        print(json.dumps(dict(status='FAIL', operation=args.command)))
        return 1
    print(json.dumps(dict(status='PASS', **result)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
