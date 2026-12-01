"""前向迁移平台数据库；不自动降级"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from assurance_ledger.config import ConfigError, PlatformConfig  # noqa: E402
from assurance_ledger.ledger.backup import BackupError, backup_before_migration  # noqa: E402
from assurance_ledger.ledger.migrations import (  # noqa: E402
    LATEST_VERSION,
    apply_migrations,
    current_version,
)
from assurance_ledger.ledger.writer import WriterQueue  # noqa: E402
from assurance_ledger.runs.lifecycle import seed_defaults  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="迁移 TemisGuard 平台数据库")
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)
    try:
        config = PlatformConfig.load(args.config)
        config.prepare_directories()
    except ConfigError as error:
        print(f"配置错误：{error}", file=sys.stderr)
        return 2
    try:
        backup = backup_before_migration(config.database, config.storage.backups,
                                         snapshots_root=config.storage.snapshots)
    except (BackupError, OSError, sqlite3.Error) as error:
        print(f"迁移前备份失败，未开始迁移：{error}", file=sys.stderr)
        return 1
    if backup is not None:
        print(f"迁移前备份：{backup}")
    writer = WriterQueue(config.database)

    def bootstrap(db) -> None:
        apply_migrations(db)
        seed_defaults(db, config)

    writer.start(bootstrap)
    try:
        with closing(sqlite3.connect(config.database)) as db:
            version = current_version(db)
    finally:
        writer.stop()
    print(f"数据库：{config.database}")
    print(f"schema_version：{version}（最新 {LATEST_VERSION}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
