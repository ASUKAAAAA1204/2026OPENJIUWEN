"""Benchmark the central service's durable ALLOW intent/result path, without HTTP."""
from __future__ import annotations

import argparse
import json
import math
import platform
import statistics
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from assurance_ledger.config import (  # noqa: E402
    PlatformConfig, SecurityConfig, SkillConfig, StorageConfig, WorkspaceConfig,
)
from assurance_ledger.ledger.canonical import utc_iso  # noqa: E402
from assurance_ledger.ledger.chain import verify_database  # noqa: E402
from assurance_ledger.ledger.decision_journal import DecisionJournal  # noqa: E402
from assurance_ledger.ledger.migrations import apply_migrations  # noqa: E402
from assurance_ledger.ledger.record_store import RecordStore  # noqa: E402
from assurance_ledger.ledger.redaction import Redactor  # noqa: E402
from assurance_ledger.ledger.sqlite_events import SQLiteEventStore  # noqa: E402
from assurance_ledger.ledger.writer import WriterQueue, read_connection  # noqa: E402
from assurance_ledger.runs import decisions, execution, lifecycle, turns  # noqa: E402
from assurance_ledger.workers.registry import OPENJIUWEN_LOCK, register_worker  # noqa: E402

THRESHOLD_MS = 5.0
MIN_GATE_SAMPLES = 1000


class MeasuredWriter(WriterQueue):
    """Observe the existing transaction path without changing its settings."""

    def __init__(self, database: Path):
        super().__init__(database)
        self.phase: str | None = None
        self.transaction_ms: dict[str, list[float]] = {"intent": [], "result": []}

    def _transact(self, db, function):
        phase = self.phase
        start = time.perf_counter_ns()
        try:
            return super()._transact(db, function)
        finally:
            if phase is not None:
                self.transaction_ms[phase].append((time.perf_counter_ns() - start) / 1_000_000)


def measure(values: list[float]) -> dict:
    ordered = sorted(values)
    return {"count": len(values), "p50_ms": statistics.median(values),
            "p95_ms": ordered[math.ceil(0.95 * len(values)) - 1],
            "max_ms": ordered[-1], "samples_ms": values}


def sample_text(index: int, profile: str) -> str:
    if profile == "plain":
        return "x" * 1024
    markers = (
        "Contact reviewer@example.invalid to inspect the fixture. ",
        "Host 192.0.2.44 reported a synthetic database status. ",
        "Phone 13800000000 and token sk-" + "A" * 16 + " are test markers. ",
        "Authorization header: Bearer Fixture_only_123==; fixture. ",
        "This record contains no personal or authentication fields. ",
    )
    prefix = markers[index % len(markers)]
    padding = "Review this test input and preserve the neutral output. "
    return (prefix + padding * 24)[:1024]


def exercise(base: Path, count: int, profile: str = "plain") -> dict:
    workspace = base / "workspace"
    workspace.mkdir()
    config = PlatformConfig(
        root=base, storage=StorageConfig(database=base / "ledger.db"),
        security=SecurityConfig(allowed_root=base),
        workspaces=(WorkspaceConfig("bench", workspace),),
        skills=(SkillConfig("code-assistant", "1.0.0"),),
    )
    writer = MeasuredWriter(config.database)
    person = {"user_id": "bench-user", "role": "platform_admin"}
    setup_at = datetime.now(timezone.utc)

    def bootstrap(db):
        apply_migrations(db)
        lifecycle.seed_defaults(db, config, now=setup_at)
        stamp = utc_iso(setup_at)
        db.execute(
            "INSERT INTO users(user_id,username,password_hash,display_name,role,status,created_at,updated_at) "
            "VALUES(?,?,?,?,'platform_admin','active',?,?)",
            (person["user_id"], "bench", "not-a-password-hash", "Benchmark", stamp, stamp),
        )

    writer.start(bootstrap)
    try:
        store = SQLiteEventStore(config.database)
        redact = Redactor("redaction-v1", decisions.REDACTION_PATTERNS)
        journal = DecisionJournal(store, redact)
        records = RecordStore(store, redact)
        reg = writer.call(lambda db: register_worker(
            db, config, framework="openJiuwen", version=OPENJIUWEN_LOCK, pid=None))
        worker = {"framework": reg["framework"], "worker_id": reg["worker_id"]}
        with read_connection(config.database) as db:
            revision = lifecycle.run_context(db, config, person)["revision"]
        create = lifecycle.create_run(
            writer, store, config, user=person, request_id="bench-create",
            payload={"task_id": "bench-task", "title": "Central write benchmark",
                     "workspace_id": "bench", "framework": worker["framework"],
                     "skill_id": "code-assistant", "skill_version": "1.0.0",
                     "expected_context_revision": revision},
        )
        run_id = create["snapshot"]["run"]["id"]
        with read_connection(config.database) as db:
            rev = execution.execution_state(db, lifecycle.require_run(db, run_id), 1)["revision"]
        turn_id = execution.start_turn(
            writer, config, user=person, run_id=run_id, request_id="bench-turn",
            payload={"expected_segment": 1, "expected_execution_revision": rev},
        )["turn"]["turn_id"]
        claimed = execution.claim_turn(writer, config, worker=worker)
        if not claimed or claimed["turn_id"] != turn_id:
            raise RuntimeError("benchmark turn was not claimed")
        writer.call(lambda db: turns.append_turn_event(
            db, turn_id=turn_id, client_event_id="bench-start", event_type="turn_started",
            payload={"turn_id": turn_id, "run_id": run_id, "segment": 1},
        ))

        latency: dict[str, list[float]] = {"intent": [], "result": []}
        for index in range(count):
            payload_text = sample_text(index, profile)
            decision_id = f"DEC-BENCH-{index:05d}"
            intent_data = {"turn_id": turn_id, "decision_id": decision_id,
                           "decision_class": "final_claim", "tool_name": "final_claim",
                           "args": {"index": index, "text": payload_text}, "side_effect": True}
            writer.phase = "intent"
            at = time.perf_counter_ns()
            intent = decisions.record_intent(
                writer, store, journal, records, config, worker=worker, payload=intent_data)
            latency["intent"].append((time.perf_counter_ns() - at) / 1_000_000)
            if intent["gate"] != "ALLOW" or not intent["execute"]:
                raise RuntimeError(f"benchmark expected ALLOW: {decision_id}")
            result_data = {"attempt_id": intent["attempt_id"], "status": "EXEC_FINISHED",
                           "summary": "benchmark", "output": {"index": index, "text": payload_text}}
            writer.phase = "result"
            at = time.perf_counter_ns()
            result = decisions.record_result(
                writer, store, journal, records, config, worker=worker,
                decision_id=decision_id, payload=result_data)
            latency["result"].append((time.perf_counter_ns() - at) / 1_000_000)
            writer.phase = None
            if result["status"] != "EXEC_FINISHED" or not result["evidence_ref"]:
                raise RuntimeError(f"benchmark result did not persist: {decision_id}")

        acknowledged = execution.finish_turn(
            writer, config, journal=journal, worker=worker, turn_id=turn_id,
            outcome="completed", run_state="open")
        if acknowledged["status"] != "completed":
            raise RuntimeError("benchmark turn did not complete")
        pragmas = writer.call(lambda db: {
            name: db.execute(f"PRAGMA {name}").fetchone()[0]
            for name in ("journal_mode", "synchronous")
        })
        with read_connection(config.database) as db:
            chain = verify_database(db)
            types = ("GATE_DECIDED", "EXEC_STARTED", "EXEC_FINISHED")
            # Separate scalar counts avoid SQLite temp sorting outside the test directory.
            totals = {
                kind: db.execute(
                    "SELECT count(*) FROM events WHERE json_extract(body,'$.event.type')=?",
                    (kind,),
                ).fetchone()[0]
                for kind in types
            }
        verified = chain["status"] == "verified" and all(total == count for total in totals.values())
        measured = {name: measure(values) for name, values in latency.items()}
        transactions = {name: measure(values) for name, values in writer.transaction_ms.items()}
        if any(item["count"] != count for item in transactions.values()):
            raise RuntimeError("transaction samples do not match committed write count")
        passed = (verified and pragmas == {"journal_mode": "wal", "synchronous": 2}
                  and all(value["p95_ms"] <= THRESHOLD_MS for value in measured.values()))
        return {"count": count, "payload_text_bytes": len(payload_text.encode("utf-8")),
                "payload_profile": profile,
                "threshold_ms": THRESHOLD_MS, "durability": pragmas,
                "measured": measured, "writer_transactions": transactions, "event_totals": totals, "chain": chain,
                "hardware_platform": sys.platform, "python": platform.python_version(),
                "integrity_passed": verified, "performance_passed": passed,
                "quality_gate_passed": passed and count >= MIN_GATE_SAMPLES,
                "scope": "central record_intent/record_result; excludes HTTP, model, tool execution and setup"}
    finally:
        writer.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new JSON report path")
    parser.add_argument("--samples", type=int, default=MIN_GATE_SAMPLES)
    parser.add_argument("--payload-profile", choices=("plain", "mixed"), default="plain")
    args = parser.parse_args()
    if not 1 <= args.samples <= 10000:
        parser.error("--samples must be in 1..10000")
    destination = args.output.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        parser.error("report already exists; choose a new output path")
    with tempfile.TemporaryDirectory(prefix="bench-writer-", dir=destination.parent) as tmp:
        result = exercise(Path(tmp), args.samples, args.payload_profile)
    with destination.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")
    print(json.dumps({
        "count": args.samples, "quality_gate_passed": result["quality_gate_passed"],
        "performance_passed": result["performance_passed"],
        "intent_p95_ms": result["measured"]["intent"]["p95_ms"],
        "result_p95_ms": result["measured"]["result"]["p95_ms"],
        "intent_transaction_p95_ms": result["writer_transactions"]["intent"]["p95_ms"],
        "result_transaction_p95_ms": result["writer_transactions"]["result"]["p95_ms"],
    }))
    return 0 if result["performance_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
