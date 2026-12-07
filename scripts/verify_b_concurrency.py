"""Submit ten isolated operations to the central service and three real SDK workers."""
from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.verify_b_demo_workers import exercise, running_workers
from scripts.verify_b_demo_evidence import FRAMEWORKS, task_id_for


def peak_overlap(turns, start_field):
    changes = []
    for row in turns:
        if row[start_field] and row["finished_at"]:
            changes.append((row[start_field], 1))
            changes.append((row["finished_at"], -1))
    active = peak = 0
    for _, change in sorted(changes):
        active += change
        peak = max(peak, active)
    return peak


async def verify(args, root):
    operations = [("write_file", "approve"), ("write_file", "reject"), ("delete_file", "approve")]
    plans = [(sdk, tool, result) for tool, result in operations for sdk in FRAMEWORKS]
    plans.append(("jiuwen", "delete_file", "reject"))
    report = {"checked_at_utc": datetime.now(timezone.utc).isoformat(),
              "model_source": "fixed", "cases": [], "failures": []}
    async with running_workers(args, root, report) as (client, csrf, workspace, platform):
        results = await asyncio.gather(
            *(exercise(client, csrf, workspace, sdk, result, tool, fixed=True)
              for sdk, tool, result in plans), return_exceptions=True)
        for (sdk, tool, result), row in zip(plans, results):
            task_id = task_id_for(sdk, result, tool)
            if isinstance(row, Exception):
                report["failures"].append({"task_id": task_id, "reason": str(row)})
            else:
                report["cases"].append(dict(row, task_id=task_id))
        with closing(sqlite3.connect(platform.config.database.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            turns = [dict(row) for row in db.execute(
                "SELECT run_id, turn_id, worker_id, status, created_at, claimed_at, finished_at "
                "FROM turns ORDER BY created_at")]
    report["turns"] = turns
    report["peak_inflight_including_queue"] = peak_overlap(turns, "created_at")
    report["peak_claimed"] = peak_overlap(turns, "claimed_at")
    rows = report["cases"]
    distinct = all(len({r[k] for r in rows}) == len(plans)
                   for k in ("task_id", "run_id", "decision_id", "args_digest"))
    matched = {t["run_id"] for t in turns} == {r["run_id"] for r in rows}
    passed = (distinct and matched and len(turns) == len(plans)
              and report["peak_inflight_including_queue"] == len(plans)
              and report["peak_claimed"] >= 2)
    report["status"] = "PASS" if passed else "INCOMPLETE"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openjiuwen-python", required=True, type=Path)
    parser.add_argument("--framework-python", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.frameworks = list(FRAMEWORKS)
    args.model_source = "fixed"
    args.evidence_dir = None
    if args.output.exists():
        parser.error("报告已存在，请选一个新路径")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="b-load-") as temp:
        report = asyncio.run(verify(args, Path(temp).resolve()))
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps({k: report[k] for k in ("status", "peak_inflight_including_queue",
                                              "peak_claimed", "failures")}, ensure_ascii=False))
    return int(report["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
