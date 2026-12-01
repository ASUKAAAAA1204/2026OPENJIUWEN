"""Exercise A's actual persistence against C's independent SQLite consumer."""
import json

import pytest

from assurance_ledger.config import PlatformConfig, StorageConfig
from assurance_ledger.evaluation.m1 import CONTEXT_SCHEMA_VERSION, evaluate_m1
from assurance_ledger.ledger.export import build_run_export
from assurance_ledger.ledger.sqlite_events import SQLiteEventStore
from assurance_ledger.ledger.writer import WriterQueue, read_connection
from assurance_ledger.runs.lifecycle import active_policy, close_run
from scripts.baseline.benchmark_platform_writer import exercise


def _platform_fixture(root):
    exercise(root, 3, "mixed")
    database = root / "ledger.db"
    config = PlatformConfig(root=root, storage=StorageConfig(database=database))
    writer = WriterQueue(database)
    writer.start()
    try:
        with read_connection(database) as db:
            run = db.execute("SELECT * FROM runs").fetchone()
        close_run(
            writer, SQLiteEventStore(database), config,
            user={"user_id": run["owner_user_id"], "role": "platform_admin"},
            run_id=run["run_id"], request_id="close-handoff",
            payload={"expected_revision": run["revision"], "expected_segment": run["segment"],
                     "expected_state": run["state"], "reason": "handoff fixture complete"},
        )
    finally:
        writer.stop()
    with read_connection(database) as db:
        run = db.execute("SELECT * FROM runs").fetchone()
        active = active_policy(db)
        events = [json.loads(row[0]) for row in db.execute("SELECT body FROM events ORDER BY seq")]
        bundle_wire, metadata = build_run_export(db, run)
    decisions = {
        body["decision_id"]: {"risk": body["event"]["risk"], "rule_based": True}
        for body in events if body.get("event", {}).get("type") == "GATE_DECIDED"
    }
    context = {
        "schema_version": CONTEXT_SCHEMA_VERSION, "synthetic": True,
        "run": {
            "run_id": run["run_id"], "skill_id": run["skill_id"],
            "skill_version": run["skill_version"], "completed_at": run["closed_at"],
            "policy_version": active.version, "whitelist_version": active.whitelist.version,
            "whitelist_classes": list(active.whitelist.payload()["classes"]),
        },
        "decisions": decisions,
    }
    ctx = root / "context.json"
    ctx.write_text(json.dumps(context), encoding="utf-8")
    return database, ctx, events, bundle_wire, metadata


def test_c_can_read_real_central_calls(tmp_path):
    database, ctx, *_ = _platform_fixture(tmp_path)
    report = evaluate_m1(ctx, database_path=database)
    assert report["mapping_complete"] and report["replay_mode"] == "not_performed"
    assert len(report["decision_order"]) == 3
    assert len(report["evidence_checks"]) == 3


def test_run_export_keeps_each_snapshot_bound_to_a_central_call(tmp_path):
    _db, _ctx, events, wire, meta = _platform_fixture(tmp_path)
    references = set()
    for row in events:
        event = row.get("event", {})
        if event.get("type") == "GATE_DECIDED":
            references.update((event["intent"]["rule_snapshot_ref"], event["args_snapshot_ref"]))
        if event.get("type") == "EXEC_FINISHED":
            references.add(event["evidence"]["output_digest"])
    found = {record["ref"] for record in map(json.loads, wire.splitlines())
             if record["record_type"] == "snapshot"}
    assert len(references) == 9
    assert found == references and meta["snapshot_count"] == 9


@pytest.mark.parametrize("historical", [False, True])
def test_portable_snapshot_set_recomputes_without_database_and_rejects_tamper(
        tmp_path, monkeypatch, historical):
    from assurance_ledger.evaluation.m1 import EvaluationError
    from assurance_ledger.ledger.canonical import canonical_bytes
    from assurance_ledger.ledger.snapshot_references import snapshot_references
    from assurance_ledger.ledger.snapshots import SnapshotStore
    from assurance_ledger.ledger.sqlite_events import SQLiteEventStore

    if historical:
        from assurance_ledger.ledger.decision_journal import DecisionJournal

        persist = DecisionJournal.append_in

        def old_finish(self, db, event_id, decision_id, event):
            if event.get("type") == "EXEC_FINISHED":
                event = {key: value for key, value in event.items() if key != "snapshot_refs"}
            return persist(self, db, event_id, decision_id, event)

        monkeypatch.setattr(DecisionJournal, "append_in", old_finish)
    database, context, events, *_ = _platform_fixture(tmp_path)
    expected = evaluate_m1(context, database_path=database)
    archive = tmp_path / "unsigned"
    target = archive / "snapshots"
    target.mkdir(parents=True)
    events_store = SQLiteEventStore(database)
    events_store.export_jsonl(archive / "events.jsonl")
    snapshots = SnapshotStore(events_store)
    refs = set().union(*(snapshot_references(row) for row in events))
    assert len(refs) == 9
    for ref in sorted(refs):
        (target / (ref[7:] + ".json")).write_bytes(canonical_bytes(snapshots.read(ref)))

    # Relocate fixture DB to prove the independent archive reader does not need it.
    database.rename(tmp_path / "ledger-held.db")
    actual = evaluate_m1(context, bundle_path=archive)
    assert actual["run"] == expected["run"]
    assert actual["evidence_checks"] == expected["evidence_checks"]
    assert actual["ledger_verification"]["checkpoint_verified"] is False

    damaged = sorted(target.glob("*.json"))[0]
    damaged.write_bytes(b'{"redaction_version":"v1","value":"not the original snapshot"}')
    with pytest.raises(EvaluationError, match="snapshot content mismatch"):
        evaluate_m1(context, bundle_path=archive)


def test_sidecar_cannot_override_central_skill_and_risk(tmp_path):
    import pytest

    from assurance_ledger.evaluation.m1 import EvaluationError

    database, context, *_ = _platform_fixture(tmp_path)
    original = context.read_text()
    payload = json.loads(original)
    payload["run"]["skill_version"] = "different"
    context.write_text(json.dumps(payload))
    with pytest.raises(EvaluationError, match="skill_version.*RUN_CREATED"):
        evaluate_m1(context, database_path=database)
    payload = json.loads(original)
    first = next(iter(payload["decisions"]))
    payload["decisions"][first]["risk"] = "high"
    context.write_text(json.dumps(payload))
    with pytest.raises(EvaluationError, match="risk.*GATE_DECIDED"):
        evaluate_m1(context, database_path=database)


def test_new_result_uses_committed_input_and_explicit_snapshot_refs(tmp_path, monkeypatch):
    from assurance_ledger.runs import decisions

    submit = decisions.record_result

    def untrusted_metadata(*args, **kwargs):
        payload = dict(kwargs["payload"], evidence={"input_digest": "wrong-input"})
        return submit(*args, **dict(kwargs, payload=payload))

    monkeypatch.setattr(decisions, "record_result", untrusted_metadata)
    _db, _ctx, events, *_ = _platform_fixture(tmp_path)
    sources = {row["decision_id"]: row["event"]["intent"]["args_digest"]
               for row in events if row.get("event", {}).get("type") == "GATE_DECIDED"}
    for row in events:
        event = row.get("event", {})
        if event.get("type") == "EXEC_FINISHED":
            assert event["evidence"]["input_digest"] == sources[row["decision_id"]]
            assert event["snapshot_refs"] == row["snapshot_refs"] == [
                event["evidence"]["output_digest"],
            ]


def test_valid_snapshot_address_is_never_redacted_as_free_text(tmp_path):
    from assurance_ledger.ledger.decision_journal import DecisionJournal
    from assurance_ledger.ledger.redaction import PLATFORM_REDACTION_PATTERNS, Redactor

    store = SQLiteEventStore(tmp_path / "ref-shape.db")
    journal = DecisionJournal(store, Redactor("v1", PLATFORM_REDACTION_PATTERNS))
    # An address can coincidentally contain an eleven-digit phone-like run.
    ref = "sha256:" + "a" * 40 + "13800000000" + "b" * 13
    body, _ = journal._prepare("DEC-REF", {
        "type": "EXEC_FINISHED", "snapshot_refs": [ref], "summary": "call 13800000000",
    })
    assert body["snapshot_refs"] == body["event"]["snapshot_refs"] == [ref]
    assert body["event"]["summary"] == "call [REDACTED]"
    with pytest.raises(ValueError, match="invalid snapshot address"):
        journal._prepare("DEC-REF", {"type": "EXEC_FINISHED", "snapshot_refs": ["not-an-address"]})


def test_real_signed_handoff_with_external_anchor_and_no_source_database(tmp_path, capsys):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from assurance_ledger.ledger.cli import main

    database, context, *_ = _platform_fixture(tmp_path)
    key_dir = tmp_path / "keys"
    key_dir.mkdir()
    key = Ed25519PrivateKey.generate()
    signer = key_dir / "signer.pem"
    public = key_dir / "trusted.pem"
    wrong_public = key_dir / "wrong.pem"
    signer.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                      serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    public.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                      serialization.PublicFormat.SubjectPublicKeyInfo))
    wrong_public.write_bytes(Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    bundle = tmp_path / "signed"
    external = tmp_path / "retained" / "day-one.json"
    command = ["export", "--database", str(database), "--destination", str(bundle),
               "--private-key", str(signer), "--checkpoint-out", str(external)]
    assert main(command) == 0
    assert main(command) == 0  # An existing identical retention file is not overwritten.
    retained = external.read_bytes()
    assert {p.name for p in bundle.iterdir()} == {"checkpoint.json", "events.jsonl", "snapshots"}
    assert len(list((bundle / "snapshots").glob("*.json"))) == 9

    database.rename(tmp_path / "source-not-used.db")
    verify = ["verify", "--bundle", str(bundle), "--trusted-checkpoint", str(external)]
    assert main(verify + ["--public-key", str(public)]) == 0
    assert main(verify + ["--public-key", str(wrong_public)]) == 1
    report = evaluate_m1(context, bundle_path=bundle, public_key_path=public)
    assert report["ledger_verification"]["checkpoint_verified"] is True
    assert len(report["run"]["readings"]) == 8 and report["mapping_complete"]

    # Change a real signed export while preserving its old internal and external signatures.
    lines = (bundle / "events.jsonl").read_bytes().splitlines(keepends=True)
    (bundle / "events.jsonl").write_bytes(b"".join(lines[:-1]))
    assert main(verify + ["--public-key", str(public)]) == 1
    assert external.read_bytes() == retained
    assert "PRIVATE KEY" not in capsys.readouterr().out
