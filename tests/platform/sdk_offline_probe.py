"""Offline regression of installed framework SDKs through WorkerHooks and FileAdapter."""
import asyncio
import importlib
import json
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from assurance_ledger.adapters.base import TurnRequest
from assurance_ledger.adapters.file_turn import FileAdapter, ModelStep
from assurance_ledger.ledger.canonical import digest_json
from assurance_ledger.workers.protocol import WorkerHooks

FRAMEWORKS = {
    "openjiuwen": ("openJiuwen", "openjiuwen"),
    "langgraph": ("LangGraph", "langgraph"),
    "agents": ("OpenAI Agents SDK", "openai-agents"),
}


async def verify(key):
    name, package = FRAMEWORKS[key]
    installed = version(package)
    dispatch = importlib.import_module(f"assurance_ledger.adapters.{key}").dispatch
    results = {}
    with TemporaryDirectory(prefix="temis-sdk-") as directory:
        root = Path(directory)
        for status in ("approved", "rejected", "timeout", "no_tool"):
            target = root / f"{status}.txt"
            args = {"path": target.name, "content": "local verification"}
            reports, events, polls, intents = [], [], [], []

            class LocalClient:
                async def intent(self, body):
                    assert not target.exists() and body["args"] == args
                    assert body["tool_name"] == "write_file" and body["turn_id"] == status
                    intents.append(body["decision_id"])
                    return dict(gate="ASK", approval_id="approval", attempt_id="attempt",
                                decision_id=intents[-1], args_digest=digest_json(args))

                async def wait_approval(self, approval_id):
                    assert approval_id == "approval" and not target.exists()
                    current = "pending" if not polls else status
                    polls.append(current)
                    identity = dict(decision_id=intents[-1], args_digest=digest_json(args))
                    answer = dict(approve_result="approve", approved_args_digest=digest_json(args))
                    return dict(**identity, status=current, execute=current == "approved",
                                approval=dict(**identity, approval_id=approval_id, run_id="run",
                                              response=answer if current == "approved" else {}))

                async def result(self, decision_id, body):
                    assert decision_id == intents[-1] and target.read_text() == args["content"]
                    assert body["status"] == "EXEC_FINISHED" and body["attempt_id"] == "attempt"
                    assert body["evidence"]["input_digest"] == digest_json(args)
                    reports.append(body["status"])
                    return {}

                async def event(self, turn_id, event_id, event_type, body):
                    assert turn_id == status and body["turn_id"] == status
                    events.append(event_type)

            async def plan(task, history=()):
                assert task == status
                if status == "no_tool":
                    return ModelStep("local-fixture", "no tool needed")
                return ModelStep("local-fixture", "", f"call_{status}", args)

            adapter = FileAdapter(name, installed, root, plan, dispatch)
            request = TurnRequest(status, "run", 1, status, name, "workspace", directory, "file", "1")
            result = await adapter.run_turn(request, WorkerHooks(LocalClient(), status, "run", 1))
            approved = status == "approved"
            assert target.exists() == approved
            assert len(reports) == int(approved)
            assert result.outcome == ("completed" if approved or status == "no_tool" else "failed")
            assert events == ["assistant_delta"] and not adapter.active
            assert polls == ([] if status == "no_tool" else ["pending", status])
            assert len(intents) == int(status != "no_tool")
            results[status] = {"outcome": result.outcome, "writes": int(approved), "polls": polls}
    return dict(framework=name, version=installed, cases=results)


if __name__ == "__main__":
    print(json.dumps(asyncio.run(verify(sys.argv[1]))))
