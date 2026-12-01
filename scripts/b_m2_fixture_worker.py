"""Test-only model source for a real SDK worker. Invoked only by the local verifier."""
from __future__ import annotations

import asyncio
import importlib
import json
import os
import site
import sys
import uuid
from pathlib import Path

# Direct interpreters on Windows can load separately pinned SDK environments.
if __name__ == "__main__":
    for dependency in sys.argv[2:]:
        site.addsitedir(str(Path(dependency).resolve(strict=True)))

from assurance_ledger.adapters.file_turn import FileAdapter, ModelStep
from assurance_ledger.adapters.tools import ToolExecutor
from assurance_ledger.adapters.workspace_tools import OPERATIONS, Destinations
from assurance_ledger.ledger.canonical import digest_json
from assurance_ledger.workers.main import run
from importlib.metadata import version


SDK = {
    "openJiuwen": ("openjiuwen", "openjiuwen", "0.1.20.post1"),
    "LangGraph": ("langgraph", "langgraph", "1.2.22"),
    "OpenAI Agents SDK": ("agents", "openai-agents", "0.25.0"),
}


def plan_path(root: Path, task: str):
    return root / "fixed-plans" / (digest_json(task).split(":")[1] + ".json")


def save_plan(root, task, name, arguments):
    path = plan_path(root, task)
    path.parent.mkdir(exist_ok=True)
    content = json.dumps({"name": name, "arguments": arguments}, ensure_ascii=False, sort_keys=True)
    if path.exists():
        if path.read_text(encoding="utf-8") != content:
            raise ValueError("different fixed plan for the same task")
    else:
        path.write_text(content, encoding="utf-8")


def read_calls(root: Path, framework: str) -> list[dict]:
    trace = root / ("fixed-calls-" + SDK[framework][0] + ".jsonl")
    if not trace.exists():
        return []
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]


def record_calls(framework: str) -> None:
    trace = Path.cwd() / ("fixed-calls-" + SDK[framework][0] + ".jsonl")
    original = ToolExecutor.execute

    def record(executor, tool_name, args):
        with trace.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"tool": tool_name, "args_digest": digest_json(args)}) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return original(executor, tool_name, args)

    ToolExecutor.execute = record


def fixture_adapter(framework):
    module, distribution, required = SDK[framework]
    if version(distribution) != required:
        raise RuntimeError("fixture worker SDK version differs from lock")
    root = Path(os.environ["RUN_ROOT"])
    destinations = Destinations.from_env(os.environ, root)

    async def plan(task):
        item = json.loads(plan_path(Path.cwd(), task).read_text(encoding="utf-8"))
        name, args = item["name"], item["arguments"]
        if name not in destinations.tool_names():
            raise ValueError("fixture requested an unavailable tool")
        OPERATIONS[name].arguments.model_validate(args)
        return ModelStep("fixture-plan-v1", "", "fixed_" + uuid.uuid4().hex, args, name)

    native = importlib.import_module("assurance_ledger.adapters." + module)
    return FileAdapter(framework, required, root, plan, native.dispatch, destinations)


if __name__ == "__main__":
    record_calls(sys.argv[1])
    raise SystemExit(asyncio.run(run(sys.argv[1], adapter_factory=fixture_adapter)))
