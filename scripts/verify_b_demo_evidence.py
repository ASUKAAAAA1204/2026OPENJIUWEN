"""Verify a portable B demo report against its signed per-run exports, without a database."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from assurance_ledger.ledger.export_checkpoint import load_public_key, read_sidecar, sidecar_path, verify_export_file
from assurance_ledger.runs.lifecycle import RUN_ID_PATTERN

FRAMEWORKS = {"jiuwen": "openJiuwen", "graph": "LangGraph", "agents": "OpenAI Agents SDK"}
PUBLIC_KEY = "checkpoint-public.pem"


def task_id_for(sdk, case, approval_tool=None):
    if approval_tool:
        return f"{approval_tool}-{sdk}-{case}"
    return f"b-segments-{sdk}" if case == "resume" else f"b-{case}-{sdk}"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run_directory(directory, run_id):
    require(isinstance(run_id, str) and RUN_ID_PATTERN.fullmatch(run_id), "invalid run ID")
    return directory / run_id


def verify_case(directory, public_key, case, task_id):
    data = directory / "events.jsonl"
    manifest = read_sidecar(sidecar_path(data))
    payload = verify_export_file(data, manifest, public_key)
    run_id = case["run_id"]
    require(payload["run_id"] == run_id, "checkpoint belongs to another run")
    raw = data.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == payload["sha256"], "export changed during verification")
    records = [json.loads(line) for line in raw.splitlines()]
    run = records[0]["run"]
    require(all(row["run_id"] == run_id for row in records)
            and (run["framework"], run["task_id"]) == (case["framework"], task_id),
            "export does not match the reported framework and task")
    histories = {}
    for row in records:
        if row["record_type"] == "event" and "event" in row["body"]:
            body = row["body"]
            histories.setdefault(body["decision_id"], []).append(body["event"])
    for decision_id, events in histories.items():
        intent = events[0]["intent"]
        require((intent["run_id"], intent["decision_id"]) == (run_id, decision_id),
                "decision is attributed to another run")
    if case["case"] == "resume":
        segments = case["segments"]
        require([s["segment"] for s in segments] == [1, 2, 3] and run["segment"] == 3,
                "expected one run with three consecutive segments")
        require(len(histories) == 3 and set(histories) == {s["decision_id"] for s in segments},
                "resume decision IDs differ from the export")
        for segment in segments:
            events = histories[segment["decision_id"]]
            approved = segment["segment"] == 3
            expected = ["GATE_DECIDED", "ASK_REQUESTED", "ASK_ANSWERED"]
            if approved:
                expected.extend(["EXEC_STARTED", "EXEC_FINISHED"])
            require([e["type"] for e in events] == expected, "resume execution history differs from the export")
            gate, request, answer = events[:3]
            require((gate["intent"]["segment"], gate["turn_id"]) == (segment["segment"], segment["turn_id"]),
                    "decision belongs to another resume segment")
            require(gate["intent"]["tool_name"] == "delete_file" and gate["gate"] == "ASK",
                    "resume tool or gate differs from the export")
            require(request["approval_id"] == answer["approval_id"] == segment["approval_id"]
                    and answer["result"] == ("approve" if approved else "reject"), "resume approval differs")
    else:
        require(set(histories) == {case["decision_id"]}, "decision IDs differ from the export")
        events = histories[case["decision_id"]]
        require([e["type"] for e in events] == case["ledger_events"], "decision history differs from the export")
        intent = events[0]["intent"]
        require((intent["tool_name"], intent["gate"], intent["args_digest"]) ==
                (case["tool"], case.get("gate", "ASK"), case["args_digest"]), "tool, gate or arguments differ")
        if "args_after" in case:
            require(intent["args_after"] == case["args_after"], "effective arguments differ from the export")
        evidence = events[-1].get("evidence") or {}
        require(evidence.get("model_id") == case["model_on_execution_evidence"], "model differs from the export")
        if "evidence" in case:
            require(evidence.get("evidence_id") == case["evidence"], "execution evidence ID differs")
        if "approval_status" in case:
            answer = {"approved": "approve", "rejected": "reject", "timeout": "timeout"}[case["approval_status"]]
            require([e["result"] for e in events if e["type"] == "ASK_ANSWERED"] == [answer],
                    "approval result differs from the export")
    return {field: payload[field] for field in ("sha256", "byte_size", "event_count")}


def read_report(directory, trusted_report_sha256):
    raw = (directory / "report.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == trusted_report_sha256, "report fingerprint differs")
    return json.loads(raw)


def verify_batch(directory, report):
    public = load_public_key(directory / PUBLIC_KEY)
    require(hashlib.sha256(public.public_bytes_raw()).hexdigest() == report["checkpoint_key_sha256"],
            "checkpoint public key fingerprint differs")
    selection = report["selection"]
    pairs = {(FRAMEWORKS[sdk], case): sdk for sdk in selection["frameworks"] for case in selection["cases"]}
    cases = report["cases"]
    require(pairs and len(pairs) == len(selection["frameworks"]) * len(selection["cases"]) == report["expected"]
            and report["passed"] == len(cases), "incomplete or duplicated case selection")
    reported = {(c["framework"], c["case"]) for c in cases}
    require(reported <= pairs.keys() and len(reported) == len(cases)
            and len({c["run_id"] for c in cases}) == len(cases), "missing or repeated run or case")
    total_events = 0
    for case in cases:
        sdk = pairs[case["framework"], case["case"]]
        task_id = task_id_for(sdk, case["case"], report["tool"])
        result = verify_case(run_directory(directory, case["run_id"]), public, case, task_id)
        require(result == case["signed_export"], "signed export differs from the report receipt")
        total_events += result["event_count"]
    if report["failures"]:
        return {"status": "INCOMPLETE", "runs": len(cases), "expected": len(pairs), "events": total_events}
    require(reported == pairs.keys(), "report omits a selected case")
    return {"status": "PASS", "runs": len(cases), "events": total_events}


def verify_bundle(directory: Path, trusted_report_sha256: str):
    index = read_report(directory, trusted_report_sha256)
    if index.get("schema") != "b-demo-batches-v1":
        return verify_batch(directory, index)
    batches = index["batches"]
    require(batches and len(set(batches.values())) == len(batches), "empty or repeated batch")
    selected, covered = set(), set()
    exports = {}
    failed = incomplete = 0
    for name, fingerprint in batches.items():
        require(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name), "invalid batch name")
        batch = read_report(directory / name, fingerprint)
        result = verify_batch(directory / name, batch)
        for case in batch["cases"]:
            receipt = case["signed_export"]
            exports[case["run_id"], receipt["sha256"]] = receipt["event_count"]
        failed += len(batch["failures"])
        incomplete += result["status"] != "PASS"
        for sdk in batch["selection"]["frameworks"]:
            framework = FRAMEWORKS[sdk]
            scope = (batch["provider"], framework, batch["sdk_versions"][framework], batch["suite"], batch["tool"])
            selected.update((*scope, label) for label in batch["selection"]["cases"])
            covered.update((*scope, case["case"]) for case in batch["cases"] if case["framework"] == framework)
    return {"status": "COVERAGE_COMPLETE" if covered == selected else "INCOMPLETE",
            "covered_cases": len(covered), "selected_cases": len(selected), "signed_exports": len(exports),
            "events": sum(exports.values()), "incomplete_batches": incomplete, "reported_failures": failed}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory containing report.json and checkpoint-public.pem")
    parser.add_argument("--report-sha256", required=True, help="report fingerprint recorded by the producer")
    args = parser.parse_args(argv)
    try:
        result = verify_bundle(args.directory, args.report_sha256)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        print(json.dumps({"status": "FAIL", "reason": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result))
    return int(result["status"] == "INCOMPLETE")


if __name__ == "__main__":
    raise SystemExit(main())
