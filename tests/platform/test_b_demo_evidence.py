from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from pathlib import Path

import httpx
import pytest

from assurance_ledger.ledger.canonical import digest_json
from scripts.verify_b_demo_evidence import PUBLIC_KEY, main, verify_bundle
from scripts.verify_b_demo_workers import capture_export, prepare_checkpoint


def write_report(directory, report):
    data = json.dumps(report).encode()
    (directory / "report.json").write_bytes(data)
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def signed_demo(platform, tmp_path: Path):
    directory = tmp_path / "portable"
    directory.mkdir()
    fingerprint = prepare_checkpoint(platform.config.storage, directory)
    task_id = "b-allow-jiuwen"
    run_id = platform.create_run(task_id)["snapshot"]["run"]["id"]
    turn, _ = platform.begin(run_id)
    args = {"question": "ready?"}
    decision_id = "DEC-B-EVIDENCE"
    result = platform.intent(turn, decision_id, "human_ack", "ask_human", args)
    platform.result(decision_id, result["attempt_id"])
    platform.finish(turn)
    row = {"case": "allow", "framework": "openJiuwen", "run_id": run_id, "decision_id": decision_id,
           "gate": "ALLOW", "tool": "ask_human", "args_digest": digest_json(args),
           "ledger_events": ["GATE_DECIDED", "EXEC_STARTED", "EXEC_FINISHED"], "model_on_execution_evidence": "test-model"}

    async def capture():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=platform.app),
                                     base_url=str(platform.client.base_url), cookies=platform.client.cookies.jar) as client:
            return await capture_export(client, platform.csrf, directory, row, task_id)

    row["signed_export"] = asyncio.run(capture())
    report = {"selection": {"frameworks": ["jiuwen"], "cases": ["allow"]}, "suite": "controls", "tool": None,
              "provider": "deterministic-fixture", "sdk_versions": {"openJiuwen": "0.1.20.post1"}, "cases": [row],
              "expected": 1, "passed": 1, "failures": [], "checkpoint_key_sha256": fingerprint}
    return directory, report


def test_public_export_verifies_offline_without_database_or_private_key(signed_demo):
    directory, report = signed_demo
    digest = write_report(directory, report)
    verified = verify_bundle(directory, digest)
    assert verified == {"status": "PASS", "runs": 1, "events": report["cases"][0]["signed_export"]["event_count"]}
    files = {p.name for p in directory.rglob("*") if p.is_file()}
    assert files == {PUBLIC_KEY, "report.json", "events.jsonl", "events.jsonl.checkpoint.json"}
    assert main([str(directory), "--report-sha256", "0" * 64]) == 1


@pytest.mark.parametrize("damage", ["truncate", "missing-checkpoint", "wrong-decision", "wrong-model", "wrong-run", "omitted"])
def test_inconsistent_export_is_rejected(signed_demo, damage):
    directory, report = signed_demo
    row, = report["cases"]
    original = directory / row["run_id"]
    if damage == "truncate":
        path = original / "events.jsonl"
        path.write_bytes(path.read_bytes()[:-1])
    elif damage == "missing-checkpoint":
        (original / "events.jsonl.checkpoint.json").unlink()
    elif damage == "wrong-decision":
        row["decision_id"] += "X"
    elif damage == "wrong-model":
        row["model_on_execution_evidence"] = "another-model"
    elif damage == "wrong-run":
        row["run_id"] = "RUN-" + "A" * 24
        original.rename(directory / row["run_id"])
    else:
        report["selection"]["cases"].append("deny")
        report["expected"] = 2
    digest = write_report(directory, report)
    assert main([str(directory), "--report-sha256", digest]) == 1


def test_failed_batch_keeps_valid_cases_and_returns_incomplete(signed_demo):
    directory, report = signed_demo
    report["selection"]["cases"].append("deny")
    report["expected"] = 2
    report["failures"].append({"framework": "openJiuwen", "case": "deny", "reason": "turn ended before intent"})
    digest = write_report(directory, report)
    result = verify_bundle(directory, digest)
    assert (result["status"], result["runs"], result["expected"]) == ("INCOMPLETE", 1, 2)
    assert main([str(directory), "--report-sha256", digest]) == 1


@pytest.mark.parametrize("missing_label", [False, True])
def test_collection_preserves_failures_and_counts_distinct_cases(signed_demo, tmp_path, missing_label):
    source, report = signed_demo
    root = tmp_path / "batches"
    complete = root / "retry"
    shutil.copytree(source, complete)
    retry_digest = write_report(complete, report)
    first = root / "first"
    shutil.copytree(source, first)
    report["failures"].append({"stage": "platform", "reason": "verification interrupted"})
    if missing_label:
        report["selection"]["cases"].append("deny")
        report["expected"] = 2
    first_digest = write_report(first, report)
    index = {"schema": "b-demo-batches-v1", "batches": {"first": first_digest, "retry": retry_digest}}
    digest = write_report(root, index)
    result = verify_bundle(root, digest)
    assert result["status"] == ("INCOMPLETE" if missing_label else "COVERAGE_COMPLETE")
    assert result["covered_cases"] == result["signed_exports"] == 1
    assert result["incomplete_batches"] == result["reported_failures"] == 1
