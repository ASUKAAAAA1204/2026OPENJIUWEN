"""D32-002 v2. python -B adapter.py /absolute/path/queue.sqlite < verified_input.json"""
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

try:  # 包内导入（python -m assurance_ledger.recompute.adapter）
    from .impact_rules import Pending, canonical, check, digest, reduce_event, unpack
except ImportError:  # 目录内直接运行（python -B adapter.py）
    from impact_rules import Pending, canonical, check, digest, reduce_event, unpack

SCHEMA = (
    """CREATE TABLE event_archive (
           event_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, scenario TEXT NOT NULL,
           source_digest TEXT NOT NULL, history_digest TEXT NOT NULL, input_digest TEXT NOT NULL,
           source_json TEXT NOT NULL, assignment_json TEXT NOT NULL,
           UNIQUE(event_id,revision))""",
    """CREATE TABLE decision_history (
           event_id TEXT NOT NULL, revision INTEGER NOT NULL, decision_id TEXT NOT NULL,
           ordinal INTEGER NOT NULL, history_json TEXT NOT NULL,
           PRIMARY KEY(event_id,revision,decision_id), UNIQUE(event_id,revision,ordinal),
           FOREIGN KEY(event_id,revision) REFERENCES event_archive(event_id,revision))""",
    """CREATE TABLE review_queue (
           event_id TEXT NOT NULL, revision INTEGER NOT NULL, decision_id TEXT NOT NULL,
           review_id TEXT NOT NULL UNIQUE, owner_ref TEXT NOT NULL,
           impact_kind TEXT NOT NULL CHECK(impact_kind IN ('OUTCOME_CHANGED','SUPPORT_CHANGED','REVIEW_REQUIRED')),
           minimal_missing TEXT NOT NULL, new_amount_minor INTEGER,
           CHECK((impact_kind='REVIEW_REQUIRED')=(new_amount_minor IS NULL)),
           PRIMARY KEY(event_id,revision,decision_id),
           FOREIGN KEY(event_id,revision,decision_id)
           REFERENCES decision_history(event_id,revision,decision_id))""",
)
TABLES = ("event_archive", "decision_history", "review_queue")
GUARDS = tuple(
    f"CREATE TRIGGER lock_{t}_{op} BEFORE {op} ON {t} BEGIN SELECT RAISE(ABORT,'IMMUTABLE'); END"
    for t in TABLES for op in ("UPDATE", "DELETE")
)


def private_path(name):
    path = Path(name)
    check(path.is_absolute() and path.resolve() == path, "需可信的绝对路径")
    directory = path.parent.stat()
    check(directory.st_uid == os.geteuid() and not directory.st_mode & 0o022, "需本用户私有目录")
    fd = os.open(path, os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and
              st.st_uid == os.geteuid() and not st.st_mode & 0o077, "数据库权限或类型")
    finally:
        os.close(fd)
    return path


def initialize(c):
    entries = c.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'").fetchall()
    if not entries and c.execute("PRAGMA user_version").fetchone() == (0,):
        for statement in SCHEMA + GUARDS:
            c.execute(statement)
        c.execute("PRAGMA user_version=32")
    else:
        check(c.execute("PRAGMA user_version").fetchone() == (32,) and
              {row[0] for row in entries} == set(SCHEMA + GUARDS), "队列结构不兼容")
    check(not c.execute("PRAGMA foreign_key_check").fetchall(), "历史关联损坏")


def write_or_replay(c, event, result):
    key = (event["event_id"], event["revision"])
    expected = (*key,event["scenario"],event["source_digest"],event["history_digest"],
                digest(event),canonical(event["source"]),canonical(event["assignment"]))
    previous = c.execute("SELECT * FROM event_archive WHERE event_id=?", key[:1]).fetchone()
    history = [(*key,h["decision_id"],pos,canonical(h)) for pos,h in enumerate(event["history"])]
    queue = [(*key,x["decision_id"],x["review_id"],x["owner_ref"],x["impact_kind"],
              canonical(x["minimal_missing"]),x["new_amount_minor"]) for x in result["affected"]]
    if previous is None:
        c.execute("INSERT INTO event_archive VALUES (?,?,?,?,?,?,?,?)", expected)
        c.executemany("INSERT INTO decision_history VALUES (?,?,?,?,?)", history)
        c.executemany("INSERT INTO review_queue VALUES (?,?,?,?,?,?,?,?)", queue)
    else:
        check(previous[1] == key[1], "版本冲突，须人工核对两次更正与原锚")
        check(previous == expected, "同一事件快照冲突")
    rows = c.execute("SELECT * FROM decision_history WHERE event_id=? AND revision=? ORDER BY ordinal", key).fetchall()
    check(rows == history, "持久原判不一致")
    items = c.execute("""SELECT q.* FROM review_queue AS q JOIN decision_history AS h
                         USING(event_id,revision,decision_id)
                         WHERE q.event_id=? AND q.revision=? ORDER BY h.ordinal""", key).fetchall()
    check(items == queue, "持久复核清单不一致")
    # Source actual tasks from the durable table, never an evaluation-only cache.
    result["affected"] = [dict(decision_id=r[2],review_id=r[3],owner_ref=r[4],impact_kind=r[5],
                               minimal_missing=json.loads(r[6]),new_amount_minor=r[7]) for r in items]
    return canonical(result).encode("utf-8")+b"\n"


def run(name, raw):
    event = unpack(raw)
    result = reduce_event(event)
    path = private_path(name)
    db = sqlite3.connect(path, timeout=6, isolation_level=None)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        initialize(db)
        body = write_or_replay(db,event,result)
        db.commit()
        return body
    finally:
        # On any failed statement, closing an explicit transaction rolls it back.
        db.close()


def main():
    os.umask(0o077)
    try:
        check(len(sys.argv)==2, "需提供独立队列的绝对路径")
        body = run(sys.argv[1],sys.stdin.buffer.read(4*1024*1024+1))
    except Pending as error:
        reason = str(error)
    except (sqlite3.Error, OSError):
        reason = "持久化不可用，核查本机目录权限、占用和存档状态"
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        reason = "输入格式、时间或摘要"
    else:
        sys.stdout.buffer.write(body)
        return 0
    print("待人工补核："+reason+"。本次无结果，请勿沿用旧结果。",file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
