"""Run ten simultaneous calls through one production SDK adapter, with fixed plans and test permits."""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
import tempfile
import threading
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from assurance_ledger.adapters.base import IntentOutcome, TurnRequest
from assurance_ledger.adapters.file_turn import FileAdapter, ModelStep
from assurance_ledger.ledger.canonical import digest_json
from scripts.b_m2_fixture_worker import SDK


async def verify(framework, root):
    module, dist, required = SDK[framework]
    if version(dist) != required:
        raise ValueError("SDK does not match lock")
    size = 10
    waiting = set()
    ready = threading.Event()
    lock = threading.Lock()
    records = {}

    async def choose(task):
        return ModelStep("fixture-plan-v1", "", "same_native_call_id",
                         {"path": "receipt.txt", "content": task}, "write_file")

    adapter = FileAdapter(framework, required, root, choose,
                          importlib.import_module("assurance_ledger.adapters." + module).dispatch)

    class Permit:
        def __init__(self, request):
            self.request = request

        async def guarded_call(self, name, args, decision_class, decision_id):
            req = self.request
            expected = "DEC-" + digest_json([req.run_id, req.segment, req.turn_id, framework,
                                              "same_native_call_id"]).split(":")[1]
            if ((name, decision_class, decision_id) != ("write_file", "file_write", expected)
                    or args != {"path": "receipt.txt", "content": req.task}):
                raise ValueError("crossed SDK context")
            with lock:
                if req.run_id in waiting:
                    raise ValueError("repeated native callback")
                waiting.add(req.run_id)
                if len(waiting) == size:
                    ready.set()
            async with asyncio.timeout(40):
                while not ready.is_set():
                    await asyncio.sleep(0.01)
            return IntentOutcome(decision_id, req.turn_id, "ALLOW", True, args, args_digest=digest_json(args))

        async def report_result(self, decision_id, attempt_id, status, summary, evidence, output):
            req = self.request
            if (attempt_id != req.turn_id or status != "EXEC_FINISHED" or decision_id in records
                    or Path(output["path"]).parent != Path(req.workspace_path)):
                raise ValueError("result crossed workspace or was reported twice")
            records[decision_id] = {"run_id": req.run_id, "turn_id": req.turn_id, "decision_id": decision_id,
                                    "input_digest": evidence["input_digest"]}
            return {"decision_id": decision_id, "status": status}

        async def emit(self, event_type, payload):
            pass

    async def one(index):
        directory = root / str(index)
        directory.mkdir()
        req = TurnRequest("turn-" + str(index), "run-" + str(index), 1, f"private-to-task-{index}", framework,
                          str(index), str(directory), "fixture", "1")
        result = await adapter.run_turn(req, Permit(req))
        if result.outcome != "completed" or (directory / "receipt.txt").read_text(encoding="utf-8") != req.task:
            raise ValueError("wrong file or final outcome")

    await asyncio.wait_for(asyncio.gather(*(one(i) for i in range(size))), 90)
    if len(records) != size or not ready.is_set() or adapter.active:
        raise ValueError("incomplete concurrency check")
    return {"framework": framework, "version": required, "model_source": "fixed", "permission_source": "test permit",
            "simultaneous_native_callbacks": size, "independent_workspace_files": size,
            "records": sorted(records.values(), key=lambda row: row["turn_id"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--framework", required=True, choices=SDK)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="temis-sdk-") as temp:
        report = asyncio.run(verify(args.framework, Path(temp).resolve()))
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(f"{args.framework}: 10 simultaneous native callbacks and 10 isolated files")
