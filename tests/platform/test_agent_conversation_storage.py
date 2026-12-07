import sqlite3

import pytest

from assurance_ledger.ledger.migrations import MIGRATIONS, apply_migrations


def test_v3_upgrade_creates_conversation_tables_without_changing_existing_turn_columns():
    with sqlite3.connect(":memory:") as db:
        db.execute("PRAGMA foreign_keys=ON")
        assert apply_migrations(db, statements=MIGRATIONS[:3]) == 3
        before = db.execute("PRAGMA table_info(turns)").fetchall()
        assert apply_migrations(db) == apply_migrations(db) == 5
        assert db.execute("PRAGMA table_info(turns)").fetchall() == before
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        tables = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"agent_conversations", "agent_conversation_rounds",
                "agent_conversation_contexts", "delegations"} <= tables


def test_round_binds_the_exact_run_and_turn_and_preserves_original_message(platform):
    first = platform.create_run("conversation-first")["snapshot"]["run"]["id"]
    second = platform.create_run("conversation-second")["snapshot"]["run"]["id"]
    turn, _ = platform.begin(first)

    def check(db):
        db.execute(
            "INSERT INTO agent_conversations VALUES(?,?,?,?,?,?,?,?,?)",
            ("conv", platform.admin["user_id"], "Test", "openJiuwen", "workspace",
             "code-assistant", "1.0.0", "now", "now"))
        sql = "INSERT INTO agent_conversation_rounds VALUES(?,?,?,?,?,?,?,?)"
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql, ("conv", 1, "send", "hash", "Hello", second, turn, "now"))
        db.execute(sql, ("conv", 1, "send", "hash", "Hello", first, turn, "now"))
        with pytest.raises(sqlite3.IntegrityError, match="append only"):
            db.execute("UPDATE agent_conversation_rounds SET user_text='changed'")
        assert db.execute(
            "SELECT user_text FROM agent_conversation_rounds WHERE conversation_id='conv'"
        ).fetchone()[0] == "Hello"

    platform.state.writer.call(check)
