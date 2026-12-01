"""Real SDK → HTTP → SQLite gate rollback drill using disposable local state."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from assurance_ledger.ledger.canonical import digest_json
from assurance_ledger.ledger.decision_journal import DecisionJournal
from assurance_ledger.ledger.writer import read_connection
from scripts.b_m2_fixture_worker import read_calls, save_plan
from scripts.verify_b_demo_workers import FRAMEWORKS, check, get, post, running_workers, stream_events


class InjectedWriteFailure(RuntimeError):
    pass


def arguments(sdk: str) -> dict:
    return {"path": f"rollback-{sdk}.txt", "content": "DO_NOT_WRITE_FIXTURE"}


async def exercise(client, csrf, root, workspace, sdk, injected):
    args = arguments(sdk)
    title = "Persist a disposable rollback probe for " + sdk
    save_plan(root, title, "write_file", args)
    tag = "rollback-" + sdk
    context = await get(client, "run-context")
    created = await post(client, "runs/create", csrf, {
        "request_id": "create-" + tag, "task_id": tag, "workspace_id": "workspace",
        "title": title, "skill_id": "code-assistant", "skill_version": "1.0.0",
        "framework": FRAMEWORKS[sdk], "expected_context_revision": context["revision"],
    })
    run_id = created["snapshot"]["run"]["id"]
    state = await get(client, f"runs/{run_id}/execution-state?segment=1")
    body = {"request_id": "exec-" + tag, "expected_segment": 1,
            "expected_execution_revision": state["revision"]}
    events = [event async for event in stream_events(client, run_id, csrf, body)]
    types = [event["type"] for event in events]
    check(types == ["turn_started", "turn_failed"] and events[-1]["outcome"] == "unknown",
          f"{sdk}: unexpected SSE after write failure: {types}, {events[-1].get('outcome') if events else None}")
    proof = injected[digest_json(args)]
    check(len(proof) == 1, f"{sdk}: intent was not attempted exactly once")
    audit = await get(client, f"runs/{run_id}/audit")
    check(audit["chain"]["status"] == "verified" and not audit["decisions"], "rolled back intent leaked into audit")
    replay = [event async for event in stream_events(client, run_id, csrf, body, last_seq=1)]
    check(replay == events[1:], f"{sdk}: failed-turn reconnect changed SSE")
    check(not read_calls(root, FRAMEWORKS[sdk]) and not (workspace / args["path"]).exists(),
          f"{sdk}: tool entered or file written after rollback")
    return {"framework": FRAMEWORKS[sdk], "run_id": run_id, "sse": types, "turn_outcome": "unknown",
            "intent_attempts": 1, "uncommitted_snapshot_count": len(proof[0]), "tool_entry_count": 0,
            "replay_matches": True, "audit_has_no_decision": True}


async def verify(args, root, report):
    failing = {digest_json(arguments(sdk)): [] for sdk in args.frameworks}
    original = DecisionJournal.append_in

    def fault(journal, db, event_id, decision_id, event):
        intent = event.get("intent") or {}
        digest = intent.get("args_digest")
        if event.get("type") != "GATE_DECIDED" or digest not in failing:
            return original(journal, db, event_id, decision_id, event)
        original(journal, db, event_id, decision_id, event)
        refs = [intent["rule_snapshot_ref"], event["args_snapshot_ref"]]
        rows = db.execute("SELECT COUNT(*) FROM snapshots WHERE ref IN (?, ?)", refs).fetchone()[0]
        check(rows == 2 and db.execute("SELECT 1 FROM events WHERE event_id=?", (event_id,)).fetchone(),
              "fault point did not reach the uncommitted event plus snapshots")
        failing[digest].append(refs)
        raise InjectedWriteFailure("deterministic fault before intent commit")

    with patch.object(DecisionJournal, "append_in", fault):
        async with running_workers(args, root, report) as (client, csrf, workspace, platform):
            results = await asyncio.gather(*(asyncio.wait_for(
                exercise(client, csrf, root, workspace, sdk, failing), 50) for sdk in args.frameworks),
                return_exceptions=True)
            for sdk, value in zip(args.frameworks, results, strict=True):
                if isinstance(value, BaseException):
                    report["failures"].append({"framework": FRAMEWORKS[sdk], "reason": str(value)})
                else:
                    report["cases"].append(value)
            with read_connection(platform.config.database) as db:
                checks = {
                    "snapshots": db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0],
                    "gates": db.execute(
                        "SELECT COUNT(*) FROM events WHERE json_extract(body,'$.event.type')='GATE_DECIDED'"
                    ).fetchone()[0],
                    "approvals": db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0],
                }
                reviews = list(db.execute(
                    "SELECT run_id, COUNT(*) FROM review_queue WHERE kind='UNKNOWN_OUTCOME' GROUP BY run_id"))
            report["remaining_fault_artifacts"] = checks
            report["review_counts"] = dict(reviews)
            # A generic HTTP 500 does not tell the worker whether its receipt committed.
            # It must fail closed, and a conservative turn-level review is not an intent artifact.
            expected_reviews = {row["run_id"]: 1 for row in report["cases"]}
            check(dict(reviews) == expected_reviews, "unknown turn review was not unique per run")
            check(not any(checks.values()), "intent transaction did not roll back completely")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openjiuwen-python", type=Path, required=True)
    parser.add_argument("--framework-python", type=Path, required=True)
    parser.add_argument("--openjiuwen-site", type=Path, action="append", default=[])
    parser.add_argument("--framework-site", type=Path, action="append", default=[])
    parser.add_argument("--frameworks", nargs="+", choices=FRAMEWORKS, default=list(FRAMEWORKS))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.model_source, args.evidence_dir = "fixed", None
    if args.output.exists() or len(set(args.frameworks)) != len(args.frameworks):
        parser.error("use new output and select each framework once")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = {"cases": [], "failures": [], "expected": len(args.frameworks),
              "fault": "journal event and snapshots staged, before SQLite commit",
              "model_source": "local deterministic model response; native SDK dispatch"}
    try:
        with tempfile.TemporaryDirectory(prefix="a-intent-", dir=args.output.parent) as root:
            asyncio.run(verify(args, Path(root), report))
    except Exception as exc:
        report["failures"].append({"reason": str(exc)})
    report["passed"] = len(report["cases"])
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print(json.dumps({key: report[key] for key in ("passed", "expected", "failures")}))
    return int(report["passed"] != report["expected"] or bool(report["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
