"""Central persistence uses the already-open writer transaction for snapshots."""
from assurance_ledger.ledger.snapshots import SnapshotStore
from scripts.baseline.benchmark_platform_writer import exercise


def test_snapshot_schema_not_reopened_during_intent_or_result(tmp_path, monkeypatch):
    initialized = []
    original = SnapshotStore.__init__

    def count(self, events, **options):
        if options.get("initialize", True):
            initialized.append(events)
        original(self, events, **options)

    monkeypatch.setattr(SnapshotStore, "__init__", count)
    report = exercise(tmp_path, 3)
    assert report["integrity_passed"]
    assert report["event_totals"] == {
        "GATE_DECIDED": 3, "EXEC_STARTED": 3, "EXEC_FINISHED": 3,
    }
    assert report["durability"] == {"journal_mode": "wal", "synchronous": 2}
    assert len(initialized) == 1  # Journal bootstrap only, never inside a service call.


def test_guarded_redaction_matches_original_regex_sequence():
    import random
    import re

    from assurance_ledger.ledger.redaction import PLATFORM_REDACTION_PATTERNS, Redactor

    patterns = (*PLATFORM_REDACTION_PATTERNS, r"Z{4}")
    compiled = [re.compile(pattern) for pattern in patterns]
    examples = (
        "x" * 1024, "名字+别名@示例.example", "10.0.0.1", "13800000000",
        "SK-" + "X" * 16, "ſK-" + "X" * 16, "GHP_" + "A" * 20,
        "BEARER\tFixture_123==", "foo\nbar@local.invalid", "ZZZZ", "",
    )
    rng = random.Random(613)
    redactor = Redactor("v1", patterns)
    for value in (*examples, *(" ".join(rng.choices(examples, k=5)) for _ in range(256))):
        expected = value
        for pattern in compiled:
            expected = pattern.sub("[REDACTED]", expected)
        assert redactor.redact(value)["value"] == expected


def test_intent_receipt_does_not_grant_execution_twice(tmp_path, monkeypatch):
    import pytest

    from assurance_ledger.runs import decisions

    submit = decisions.record_intent

    def with_replay(writer, *args, **kwargs):
        first = submit(writer, *args, **kwargs)
        # Only the original service call counts as the benchmark's measured write.
        phase = writer.phase
        writer.phase = None
        try:
            replay = submit(writer, *args, **kwargs)
            assert first["execute"] is True and first["replayed"] is False
            assert replay["execute"] is False and replay["args"] is None
            assert replay["replayed"] is True and replay["attempt_id"] == first["attempt_id"]
            changed = dict(kwargs["payload"], args={"different": True})
            with pytest.raises(decisions.DecisionConflict):
                submit(writer, *args, **dict(kwargs, payload=changed))
        finally:
            writer.phase = phase
        return first

    monkeypatch.setattr(decisions, "record_intent", with_replay)
    report = exercise(tmp_path, 2)
    assert report["integrity_passed"]
    assert report["event_totals"]["EXEC_STARTED"] == 2


def test_intent_snapshot_rolls_back_when_journal_write_fails(tmp_path, monkeypatch):
    import pytest

    from assurance_ledger.ledger.decision_journal import DecisionJournal
    from assurance_ledger.ledger.writer import read_connection

    def reject(self, db, event_id, decision_id, event):
        assert event["type"] == "GATE_DECIDED"
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 2
        raise RuntimeError("injected intent journal write failure")

    monkeypatch.setattr(DecisionJournal, "append_in", reject)
    with pytest.raises(RuntimeError, match="injected intent journal write failure"):
        exercise(tmp_path, 1)
    with read_connection(tmp_path / "ledger.db") as db:
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 0
        assert db.execute(
            "SELECT count(*) FROM events WHERE json_extract(body,'$.decision_id') IS NOT NULL"
        ).fetchone()[0] == 0


def test_mixed_platform_samples_leave_no_plaintext_markers(tmp_path):
    from assurance_ledger.ledger.writer import read_connection

    report = exercise(tmp_path, 5, "mixed")
    assert report["integrity_passed"]
    with read_connection(tmp_path / "ledger.db") as db:
        all_snapshots = "\n".join(row[0] for row in db.execute("SELECT body FROM snapshots"))
        all_events = "\n".join(row[0] for row in db.execute("SELECT body FROM events"))
    for text in (all_snapshots, all_events):
        assert "[REDACTED]" in text
        assert "reviewer@example.invalid" not in text
        assert "192.0.2.44" not in text
        assert "13800000000" not in text
        assert "Fixture_only_123" not in text
