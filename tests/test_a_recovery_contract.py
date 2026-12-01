"""A M2 recovery contract on the production SQLite writer, without HTTP."""
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from assurance_ledger.config import PlatformConfig, WorkerConfig
from assurance_ledger.contracts.transitions import TransitionError
from assurance_ledger.ledger.canonical import utc_iso
from assurance_ledger.ledger.decision_journal import DecisionJournal
from assurance_ledger.ledger.migrations import apply_migrations
from assurance_ledger.ledger.record_store import RecordStore
from assurance_ledger.ledger.redaction import Redactor
from assurance_ledger.ledger.snapshots import SnapshotStore
from assurance_ledger.ledger.task_registry import TaskRegistry
from assurance_ledger.ledger.sqlite_events import SQLiteEventStore
from assurance_ledger.ledger.writer import WriterQueue, read_connection
from assurance_ledger.runs import decisions, execution
from assurance_ledger.workers.registry import (
    WorkerUnauthorized, authenticate_worker, heartbeat, register_worker,
)
from assurance_ledger.workers.supervisor import WorkerSupervisor
from tests.contracts.journal_helpers import add_gate


@pytest.fixture
def platform(tmp_path):
    database = tmp_path / "recovery.db"
    config = PlatformConfig(root=tmp_path)
    writer = WriterQueue(database)
    writer.start(apply_migrations)
    try:
        store = SQLiteEventStore(database)
        journal = DecisionJournal(store, Redactor("v1"))
        now = datetime.now(timezone.utc)
        at = utc_iso(now)

        def seed(db):
            db.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?,?)",
                       ("u", "user", "unused", "User", "platform_admin", "active", at, at))
            db.execute("INSERT INTO runs(run_id,task_id,title,owner_user_id,workspace_id,"
                       "skill_id,skill_version,segment,state,framework,created_at,updated_at)"
                       " VALUES (?,?,?,?,?,?,?,1,?,?,?,?)",
                       ("r", "task", "Recovery", "u", "w", "skill", "1",
                        "open", "openJiuwen", at, at))
            return register_worker(db, config, framework="openJiuwen",
                                   version="0.1.20.post1", pid=None, now=now)["worker_id"]

        worker = writer.call(seed)
        yield SimpleNamespace(database=database, config=config, writer=writer,
                              store=store, journal=journal, worker=worker, now=now)
    finally:
        writer.stop()


def _turn(platform, *, owned=False):
    at = utc_iso(platform.now)
    platform.writer.call(lambda db: db.execute(
        "INSERT INTO turns(turn_id,run_id,segment,request_id,request_hash,status,"
        "worker_id,claimed_at,created_at) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)",
        ("turn", "r", "request", "digest", "active" if owned else "starting",
         platform.worker if owned else None, at if owned else None, at)))
    return "turn"


def _recover(platform, now):
    return execution.recover_stale_turns(
        platform.writer, platform.journal, platform.config, now=now)


def _read(platform, turn_id):
    with read_connection(platform.database) as db:
        status = db.execute("SELECT status FROM turns WHERE turn_id=?", (turn_id,)).fetchone()[0]
        events = db.execute("SELECT count(*) FROM turn_events WHERE turn_id=?", (turn_id,)).fetchone()[0]
        reviews = db.execute("SELECT count(*) FROM review_queue").fetchone()[0]
    return status, events, reviews


def test_turn_without_owner_gets_full_claim_window_and_no_unknown_review(platform):
    turn_id = _turn(platform)
    moment = platform.now
    assert _recover(platform, moment + timedelta(seconds=59)) == []
    assert _read(platform, turn_id) == ("starting", 0, 0)
    now = moment + timedelta(seconds=60)
    assert _recover(platform, now) == [turn_id]
    assert _read(platform, turn_id) == ("failed", 1, 0)
    assert _recover(platform, now) == []


def _active_with_decision(platform):
    turn_id = _turn(platform, owned=True)
    add_gate(platform.journal, decision_id="DEC-RECOVERY", turn_id=turn_id)
    platform.journal.append("started", "DEC-RECOVERY",
                            {"type": "EXEC_STARTED", "attempt_id": "attempt"})
    return turn_id, platform.now


def _decision_recoveries(platform):
    return [row["body"]["event"] for row in platform.store.read_all()
            if row["body"].get("decision_id") == "DEC-RECOVERY"
            and row["body"].get("event", {}).get("type") == "UNKNOWN_OUTCOME"]


def test_heartbeat_boundary_recovers_transactionally_and_idempotently(platform):
    turn_id, now = _active_with_decision(platform)
    before = _read(platform, turn_id)
    assert _recover(platform, now + timedelta(seconds=59, milliseconds=999)) == []
    assert _read(platform, turn_id) == before
    at = now + timedelta(seconds=60)
    assert _recover(platform, at) == [turn_id]
    assert _read(platform, turn_id) == ("unknown", before[1] + 1, before[2] + 1)
    assert len(_decision_recoveries(platform)) == 1
    assert _decision_recoveries(platform)[0]["reason"] == "worker_heartbeat_lost"
    assert _recover(platform, at) == []
    assert len(_decision_recoveries(platform)) == 1


def test_recovery_journal_failure_rolls_back_turn_and_review(platform, monkeypatch):
    turn_id, now = _active_with_decision(platform)
    before = _read(platform, turn_id)
    def fail(*args, **kwargs):
        raise ValueError("injected recovery journal failure")
    at = now + timedelta(seconds=61)
    with monkeypatch.context() as patch:
        patch.setattr(platform.journal, "append_in", fail)
        with pytest.raises(ValueError, match="injected recovery journal failure"):
            _recover(platform, at)
    assert _read(platform, turn_id) == before
    assert _decision_recoveries(platform) == []
    assert _recover(platform, at) == [turn_id]
    assert len(_decision_recoveries(platform)) == 1

@pytest.mark.parametrize("outcome", ["EXEC_FINISHED", "EXEC_FAILED"])
def test_unhooked_result_already_recorded_is_not_relabelled_unknown(platform, outcome):
    turn_id = _turn(platform, owned=True)
    journal = platform.journal
    TaskRegistry(platform.store).create("run-create", "t", "r")
    rule_ref = SnapshotStore(platform.store).capture({"policy": "v1"}, journal.redactor)
    decision = "DEC-RECOVERY"
    journal.append("intent-unhooked", decision, {
        "type": "GATE_DECIDED", "gate": "NONE", "unhooked": True,
        "recorded_at": utc_iso(platform.now), "attempt_id": "attempt",
        "turn_id": turn_id,
        "intent": {
            "decision_id": decision, "run_id": "r", "segment": 1, "class": "exec",
            "tool_name": "fixture-tool", "args_digest": "fixture-digest",
            "whitelist_version": "v1", "policy_version": "v1",
            "rule_snapshot_ref": rule_ref, "gate": "NONE", "gate_reason": "fixture",
            "gate_latency_ms": 0, "exec_policy": "normal", "status": "UNHOOKED",
        },
    })
    record = decisions.record_result(
        platform.writer, platform.store, journal, RecordStore(platform.store, journal.redactor),
        platform.config, worker={"worker_id": platform.worker, "framework": "openJiuwen"},
        decision_id=decision, now=platform.now,
        payload={"attempt_id": "attempt", "status": outcome, "summary": "fixture result",
                 "output": {"ok": outcome == "EXEC_FINISHED"}},
    )
    assert record["status"] == outcome and record["evidence_ref"]
    at = platform.now + timedelta(seconds=60)
    assert _recover(platform, at) == [turn_id]
    assert _read(platform, turn_id) == ("unknown", 2, 1)
    # The turn still needs review, but the durable tool result is not unknown.
    assert _decision_recoveries(platform) == []
    assert _recover(platform, at) == []


def test_worker_process_crash_keeps_committed_intent_and_never_replays(platform, tmp_path):
    turn_id = _turn(platform, owned=True)
    add_gate(platform.journal, decision_id="DEC-RECOVERY", turn_id=turn_id)
    effect = tmp_path / "observed-side-effect.txt"
    # A separate process records start, applies one local effect, then exits
    # without cleanup or submitting a result. No SDK or remote service is mocked.
    program = """
import os
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
from assurance_ledger.ledger.decision_journal import DecisionJournal
from assurance_ledger.ledger.redaction import Redactor
from assurance_ledger.ledger.sqlite_events import SQLiteEventStore

journal = DecisionJournal(SQLiteEventStore(sys.argv[2]), Redactor("v1"))
journal.append("worker-start", "DEC-RECOVERY",
               {"type": "EXEC_STARTED", "attempt_id": "worker-attempt"})
with Path(sys.argv[3]).open("wb") as out:
    out.write(b"one applied effect\\n")
    out.flush()
    os.fsync(out.fileno())
os._exit(73)
"""
    src = Path(__file__).resolve().parents[1] / "src"
    worker = subprocess.run(
        [sys.executable, "-c", program, str(src), str(platform.database), str(effect)],
        timeout=15, capture_output=True, check=False,
    )
    assert worker.returncode == 73, worker.stderr
    assert effect.read_bytes() == b"one applied effect\n"
    assert _decision_recoveries(platform) == []

    now = platform.now + timedelta(seconds=60)
    assert _recover(platform, now) == [turn_id]
    assert len(_decision_recoveries(platform)) == 1
    assert _recover(platform, now) == []
    assert _read(platform, turn_id) == ("unknown", 1, 1)
    with read_connection(platform.database) as db:
        assert db.execute("SELECT count(*) FROM events WHERE event_id='worker-start'").fetchone()[0] == 1

    def apply_again():
        with effect.open("ab") as writer:
            writer.write(b"unexpected retry\n")

    with pytest.raises(TransitionError, match="decision already terminal"):
        platform.journal.execute_once("DEC-RECOVERY", "retry", apply_again)
    assert effect.read_bytes() == b"one applied effect\n"


@pytest.mark.parametrize("outcome", ["unknown", "failed", "completed"])
def test_worker_finishing_without_result_keeps_turn_and_decision_consistent(platform, outcome):
    turn_id, now = _active_with_decision(platform)
    worker = {"worker_id": platform.worker, "framework": "openJiuwen"}
    receipt = execution.finish_turn(
        platform.writer, platform.config, journal=platform.journal, worker=worker,
        turn_id=turn_id, outcome=outcome, run_state="open", now=now,
    )
    assert receipt["status"] == "unknown"
    assert _read(platform, turn_id) == ("unknown", 1, 1)
    records = _decision_recoveries(platform)
    assert len(records) == 1
    assert records[0]["reason"] == "worker_finished_without_result"
    repeat = execution.finish_turn(
        platform.writer, platform.config, journal=platform.journal, worker=worker,
        turn_id=turn_id, outcome=outcome, run_state="open", now=now,
    )
    assert repeat["duplicate"] and repeat["status"] == "unknown"
    assert _read(platform, turn_id) == ("unknown", 1, 1)
    assert len(_decision_recoveries(platform)) == 1


def test_worker_finishing_without_open_decisions_can_complete(platform):
    turn_id = _turn(platform, owned=True)
    receipt = execution.finish_turn(
        platform.writer, platform.config, journal=platform.journal,
        worker={"worker_id": platform.worker, "framework": "openJiuwen"},
        turn_id=turn_id, outcome="completed", run_state="open", now=platform.now,
    )
    assert receipt["status"] == "completed"
    assert _read(platform, turn_id) == ("completed", 1, 0)


def test_worker_finish_failure_leaves_turn_open_for_recovery(platform, monkeypatch):
    turn_id, now = _active_with_decision(platform)
    worker = {"worker_id": platform.worker, "framework": "openJiuwen"}
    original = _read(platform, turn_id)

    def fail(*args, **kwargs):
        raise ValueError("cannot append terminal decision")

    with monkeypatch.context() as patch:
        patch.setattr(platform.journal, "append_in", fail)
        with pytest.raises(ValueError, match="cannot append terminal decision"):
            execution.finish_turn(
                platform.writer, platform.config, journal=platform.journal,
                worker=worker, turn_id=turn_id, outcome="unknown", run_state="open", now=now,
            )
    assert _read(platform, turn_id) == original
    assert _decision_recoveries(platform) == []
    assert _recover(platform, now + timedelta(seconds=60)) == [turn_id]
    assert _read(platform, turn_id) == ("unknown", 1, 1)
    assert len(_decision_recoveries(platform)) == 1


def test_supervised_worker_process_exit_recovers_before_heartbeat_timeout(
        platform, tmp_path, monkeypatch, record_testsuite_property):
    pid_file = tmp_path / "started.json"
    stop_file = tmp_path / "allow-exit"
    program = """
import hashlib, json, os, sys, time
from pathlib import Path
pid_path, exit_path = map(Path, sys.argv[1:])
token = os.environ["WORKER_BOOTSTRAP_TOKEN"]
pid_path.write_text(json.dumps({"pid": os.getpid(),
                               "token_hash": hashlib.sha256(token.encode()).hexdigest()}))
deadline = time.monotonic() + 15
while not exit_path.exists() and time.monotonic() < deadline:
    time.sleep(0.02)
os._exit(73)
"""
    config = replace(platform.config,
                     workers=(WorkerConfig("a-fixture", "openJiuwen", sys.executable),))
    supervisor = WorkerSupervisor(config, central_url="http://127.0.0.1")
    monkeypatch.setattr(
        supervisor, "_command",
        lambda status: [status.python, "-c", program, str(pid_file), str(stop_file)],
    )
    supervisor.start()
    try:
        status = supervisor.workers[0]
        token = status.spawn_token
        _wait_until(lambda: pid_file.exists() and pid_file.stat().st_size > 0)
        child = json.loads(pid_file.read_text())
        assert hashlib.sha256(token.encode()).hexdigest() == child["token_hash"]
        worker_calls = []

        def persist():
            worker_calls.append(child["pid"])
            return platform.writer.call(lambda db: register_worker(
                db, config, framework="openJiuwen", version="0.1.20.post1", pid=child["pid"],
                now=platform.now,
            ))

        assert supervisor.register_managed("invalid", "openJiuwen", child["pid"], persist) is None
        assert supervisor.register_managed(token, "LangGraph", child["pid"], persist) is None
        registration = supervisor.register_managed(token, "openJiuwen", child["pid"], persist)
        assert registration is not None
        assert supervisor.register_managed(token, "openJiuwen", child["pid"], persist) is None
        assert worker_calls == [child["pid"]]
        former_worker = platform.worker
        platform.worker = registration["worker_id"]
        turn_id, _ = _active_with_decision(platform)
        assert supervisor.confirmed_exits() == frozenset()
        assert execution.recover_worker_lifecycle(
            platform.writer, platform.journal, config, supervisor, now=platform.now,
        ) == []

        stop_file.touch()
        started = time.monotonic()
        _wait_until(lambda: registration["worker_id"] in supervisor.confirmed_exits())

        def reject_terminal(*args, **kwargs):
            raise ValueError("injected supervised recovery write failure")

        with monkeypatch.context() as patch:
            patch.setattr(platform.journal, "append_in", reject_terminal)
            with pytest.raises(ValueError, match="injected supervised recovery"):
                execution.recover_worker_lifecycle(
                    platform.writer, platform.journal, config, supervisor, now=platform.now,
                )
        assert supervisor.confirmed_exits() == frozenset({registration["worker_id"]})
        assert _read(platform, turn_id) == ("active", 0, 0)
        with read_connection(platform.database) as db:
            assert authenticate_worker(db, registration["token"])["status"] == "registered"

        assert execution.recover_worker_lifecycle(
            platform.writer, platform.journal, config, supervisor, now=platform.now,
        ) == [turn_id]
        elapsed_s = time.monotonic() - started
        assert elapsed_s < 60
        record_testsuite_property("a_supervised_exit_to_commit_ms", round(elapsed_s * 1000, 3))
        assert supervisor.confirmed_exits() == frozenset()
        assert _read(platform, turn_id) == ("unknown", 1, 1)
        assert [item["reason"] for item in _decision_recoveries(platform)] == ["worker_process_exited"]
        with read_connection(platform.database) as db:
            with pytest.raises(WorkerUnauthorized):
                authenticate_worker(db, registration["token"])
            assert db.execute("SELECT status FROM workers WHERE worker_id=?",
                              (former_worker,)).fetchone()[0] == "registered"
        with pytest.raises(WorkerUnauthorized):
            platform.writer.call(lambda db: heartbeat(db, registration["worker_id"]))
        assert execution.recover_worker_lifecycle(
            platform.writer, platform.journal, config, supervisor, now=platform.now,
        ) == []
    finally:
        stop_file.touch()
        supervisor.stop()


def _wait_until(predicate, timeout=6):
    until = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= until:
            pytest.fail("worker fixture did not reach the expected process state")
        time.sleep(0.02)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher lifetime is distinct")
def test_launcher_exit_does_not_prove_registered_windows_worker_exited(tmp_path):
    from assurance_ledger.workers.supervisor import _ProcessExitWitness

    pid_file = tmp_path / "interpreter.pid"
    exit_launcher = tmp_path / "exit-launcher"
    exit_worker = tmp_path / "exit-worker"
    child = """
import os, sys, time
from pathlib import Path
pid_file, stop_file = map(Path, sys.argv[1:])
pid_file.write_text(str(os.getpid()))
expires = time.monotonic() + 15
while not stop_file.exists() and time.monotonic() < expires:
    time.sleep(0.02)
"""
    launcher = """
import subprocess, sys, time
from pathlib import Path
subprocess.Popen([sys.executable, "-c", sys.argv[1], sys.argv[2], sys.argv[3]])
expires = time.monotonic() + 15
while not Path(sys.argv[4]).exists() and time.monotonic() < expires:
    time.sleep(0.02)
"""
    owner = subprocess.Popen([
        sys.executable, "-c", launcher, child, str(pid_file), str(exit_worker), str(exit_launcher)
    ])
    witness = None
    try:
        _wait_until(lambda: pid_file.exists() and pid_file.stat().st_size > 0)
        worker_pid = int(pid_file.read_text())
        assert worker_pid != owner.pid
        witness = _ProcessExitWitness(owner, worker_pid)
        exit_launcher.touch()
        assert owner.wait(timeout=6) == 0
        assert not witness.exited()
        exit_worker.touch()
        _wait_until(witness.exited)
    finally:
        exit_launcher.touch()
        exit_worker.touch()
        if witness is not None:
            witness.close()
        if owner.poll() is None:
            owner.wait(timeout=6)
