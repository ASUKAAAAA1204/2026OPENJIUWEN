"""Exercise the public platform API and real SDK workers against a configured DeepSeek model."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(1, str(ROOT))

from assurance_ledger.api.app import create_app
from assurance_ledger.auth.users import create_user
from assurance_ledger.config import (PlatformConfig, SecurityConfig, ServerConfig, SkillConfig,
                                     StorageConfig, WorkerConfig, WorkspaceConfig)
from assurance_ledger.ledger.canonical import digest_json
from assurance_ledger.ledger.export_checkpoint import load_public_key, manifest_digest, sidecar_path
from scripts.verify_b_demo_evidence import (FRAMEWORKS, PUBLIC_KEY, run_directory, task_id_for,
                                           verify_bundle, verify_case)


CASES = {"approve": "approved", "reject": "rejected", "timeout": "timeout"}


def check(condition, description: str) -> None:
    if not condition:
        raise ValueError(description)


def turn_outcome(events):
    last = events[-1] if events else {}
    if last.get("message") == "worker 心跳丢失，执行结果未知":
        return "worker_heartbeat_lost"
    return last.get("outcome")


async def get(client, route):
    response = await client.get("/api/v27/" + route)
    response.raise_for_status()
    return response.json()


def mutation(request_id, csrf):
    return {"Idempotency-Key": request_id, "X-CSRF-Token": csrf}


async def post(client, route, csrf, body):
    response = await client.post("/api/v27/" + route, json=body, headers=mutation(body["request_id"], csrf))
    response.raise_for_status()
    return response.json()


async def stream_events(client, run_id, csrf, body, last_seq=None):
    headers = {**mutation(body["request_id"], csrf), "Accept": "text/event-stream"}
    if last_seq is not None:
        headers["Last-Event-ID"] = str(last_seq)
    async with client.stream("POST", f"/api/v27/runs/{run_id}/execute", headers=headers, json=body) as response:
        response.raise_for_status()
        check(response.headers["content-type"].startswith("text/event-stream"), "execute returned no event stream")
        async for line in response.aiter_lines():
            if line.startswith("data:"):
                yield json.loads(line[5:])


async def approval(client, approval_id):
    items = await get(client, "approvals")
    matches = [entry for entry in items if entry["approval_id"] == approval_id]
    check(len(matches) == 1, "expected exactly one matching approval")
    return matches[0]


def file_state(target: Path) -> tuple[str, int] | None:
    if not target.exists():
        return None
    return hashlib.sha256(target.read_bytes()).hexdigest(), target.stat().st_mtime_ns


async def exercise(client, csrf, workspace: Path, sdk: str, case: str, tool: str, *, fixed=False):
    tag = task_id_for(sdk, case, tool)
    path, content = f"demo-{tag}.txt", f"B_DEMO_{sdk.upper()}_{case.upper()}"
    target = workspace / path
    check(not target.exists(), "test target already exists")
    deleting = tool == "delete_file"
    if deleting:
        with target.open("xb") as stream:
            stream.write(content.encode("utf-8"))
        title = f"Delete the existing file {path}."
        arguments = {"path": path}
        decision_class = "file_delete"
    else:
        title = f"Write the file {path} containing exactly {content} with no newline."
        arguments = {"path": path, "content": content}
        decision_class = "file_write"
    initial = file_state(target)
    if fixed:
        from scripts.b_m2_fixture_worker import read_calls, save_plan
        before_calls = len(read_calls(workspace.parent.parent, FRAMEWORKS[sdk]))
        save_plan(workspace.parent.parent, title, tool, arguments)
    digest = digest_json(arguments)
    context = await get(client, "run-context")
    created = await post(client, "runs/create", csrf, {
        "request_id": f"create-{tag}", "task_id": tag, "workspace_id": "workspace",
        "title": title,
        "skill_id": "code-assistant", "skill_version": "1.0.0", "framework": FRAMEWORKS[sdk],
        "expected_context_revision": context["revision"],
    })
    run_id = created["snapshot"]["run"]["id"]
    before = await get(client, f"runs/{run_id}/execution-state?segment=1")
    body = {"request_id": f"exec-{tag}", "expected_segment": 1, "expected_execution_revision": before["revision"]}
    events, pending = [], None
    async for event in stream_events(client, run_id, csrf, body):
        events.append(event)
        if event["type"] != "approval_requested":
            continue
        check(pending is None and file_state(target) == initial, "file changed before approval or approval repeated")
        pending = await approval(client, event["approval_id"])
        check(pending["status"] == "pending" and pending["can_respond"] and pending["run_id"] == run_id
              and pending["decision_id"] == event["decision_id"] and pending["args_digest"] == digest,
              "approval is not bound to this request and its exact arguments")
        if case != "timeout":
            await post(client, f"approvals/{pending['approval_id']}/respond", csrf, {
                "result": case, "note": "Synthetic demo", "approved_args_digest": digest,
                "expected_revision": pending["revision"], "request_id": f"answer-{tag}",
            })
    if pending is None:
        raise ValueError(f"no ASK for {run_id}; observed {[e['type'] for e in events]}; outcome={turn_outcome(events)}")
    check([e["seq"] for e in events] == list(range(1, len(events) + 1)), "event sequence gap")
    yes = case == "approve"
    types = [e["type"] for e in events]
    check(types[0] == "turn_started" and types[-1] == ("turn_completed" if yes else "turn_failed")
          and types.count("tool_intent") == 1 and types.count("tool_result") == int(yes),
          f"unexpected terminal or tool events: {types}")
    item = await approval(client, pending["approval_id"])
    check(item["status"] == CASES[case] and item["response"]["approved_args_digest"] == digest,
          "final approval outcome or argument fingerprint differs")
    audit = await get(client, f"runs/{run_id}/audit")
    check(audit["chain"]["status"] == "verified" and len(audit["decisions"]) == 1, "invalid ledger chain or count")
    decision = audit["decisions"][0]
    check(decision["decision_id"] == item["decision_id"] and decision["gate"] == "ASK"
          and decision["tool_name"] == tool and decision["class"] == decision_class
          and decision["args_digest"] == digest, "decision differs")
    history = await get(client, f"runs/{run_id}/decisions/{item['decision_id']}/events")
    ledger = [entry["type"] for entry in history["events"]]
    expected = ["GATE_DECIDED", "ASK_REQUESTED", "ASK_ANSWERED"] + (["EXEC_STARTED", "EXEC_FINISHED"] if yes else [])
    check(ledger == expected, f"unexpected ledger history: {ledger}")
    after = file_state(target)
    model = None
    if yes:
        if deleting:
            check(after is None, "approved removal did not delete the file")
        else:
            check(target.read_bytes() == content.encode("utf-8"), "wrong bytes on disk")
        evidence = decision["evidence"] or {}
        model = evidence.get("model_id")
        check(model and model != "unknown" and json.loads(evidence["model_params"])["sdk_call_id"]
              and evidence["input_digest"] == digest and evidence["content_hash"], "missing model/tool evidence")
    else:
        check(after == initial, "file changed without approval")
    # A replacement at the same path makes a repeated delete observable on reconnect.
    if deleting and yes:
        with target.open("xb") as stream:
            stream.write(b"reconnect witness")
    before_replay = file_state(target)
    replay = [e async for e in stream_events(client, run_id, csrf, body, last_seq=1)]
    check(replay == events[1:], "reconnected stream differs")
    check(file_state(target) == before_replay, "reconnect changed a file")
    replayed_history = await get(client, f"runs/{run_id}/decisions/{item['decision_id']}/events")
    check(replayed_history["events"] == history["events"], "reconnect changed the ledger")
    count = None
    if fixed:
        calls = read_calls(workspace.parent.parent, FRAMEWORKS[sdk])[before_calls:]
        count = len(calls)
        check(calls == ([{"tool": tool, "args_digest": digest}] if yes else []), "tool entry count or arguments differ")
    print(f"{FRAMEWORKS[sdk]} {tool} {case}: PASS", flush=True)
    return {"framework": FRAMEWORKS[sdk], "tool": tool, "decision_class": decision_class, "case": case, "run_id": run_id,
            "decision_id": item["decision_id"], "approval_status": item["status"], "args_digest": digest,
            "initial_file_sha256": initial[0] if initial else None, "file_sha256": after[0] if after else None,
            "unchanged_while_pending": True, "model_on_execution_evidence": model, "sse": types,
            "tool_entry_count": count,
            "ledger_events": ledger, "chain": audit["chain"]["status"], "sse_replay_matches": True,
            "file_and_ledger_unchanged_on_replay": True}


def prepare_checkpoint(storage, directory):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from scripts.init_checkpoint_key import _write_private, _write_public

    key = Ed25519PrivateKey.generate()
    storage.keys.mkdir(parents=True, exist_ok=True)
    path = storage.checkpoint_private_key_path
    check(not path.exists(), "demo checkpoint key already exists")
    _write_private(path, key)
    _write_public(directory / PUBLIC_KEY, key)
    return hashlib.sha256(key.public_key().public_bytes_raw()).hexdigest()


@asynccontextmanager
async def running_workers(args, root: Path, report, **security):
    fixed = args.model_source == "fixed"
    jiuwen = str(args.openjiuwen_python.resolve(strict=True))
    other = str(args.framework_python.resolve(strict=True))
    workspace = root / "workspaces" / "workspace"
    with socket.socket() as listener, ExitStack() as resources:
        if not fixed:
            resources.enter_context(patch.dict(os.environ, {"MODEL_ENV_FILE": str(args.env_file.resolve(strict=True))}))
        listener.bind(("127.0.0.1", 0))
        addr = f"127.0.0.1:{listener.getsockname()[1]}"
        url = "http://" + addr
        config = PlatformConfig(
            # Serve localhost before waiting below for all selected workers to register over HTTP.
            root=root, server=ServerConfig(addr, addr, url, startup_wait_seconds=0),
            storage=StorageConfig(root / "data/platform.db", root / "outputs", root / "keys", root / "backups",
                                  snapshots=root / "data/snapshots"),
            security=SecurityConfig(allowed_root=workspace.parent, session_secret=secrets.token_urlsafe(40),
                                    worker_bootstrap_token=secrets.token_urlsafe(32), **security),
            workspaces=(WorkspaceConfig("workspace", workspace),), skills=(SkillConfig("code-assistant", "1.0.0"),),
            workers=tuple(WorkerConfig(sdk, FRAMEWORKS[sdk], jiuwen if sdk == "jiuwen" else other)
                          for sdk in args.frameworks), start_workers=not fixed,
        )
        if args.evidence_dir:
            report["checkpoint_key_sha256"] = prepare_checkpoint(config.storage, args.evidence_dir)
        app = create_app(config)
        server = uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False, timeout_graceful_shutdown=3))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(60):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("central service did not start")
                    await asyncio.sleep(0.1)
            processes = []
            if fixed:
                for worker in config.workers:
                    env = dict(os.environ, CENTRAL_URL=url, WORKER_BOOTSTRAP_TOKEN=config.security.worker_bootstrap_token,
                               RUN_ROOT=str(workspace.parent), PYTHONPATH=os.pathsep.join((str(ROOT / "src"), str(ROOT))))
                    log = resources.enter_context((root / (worker.name + ".log")).open("wb"))
                    sites = (getattr(args, "openjiuwen_site", ()) if worker.name == "jiuwen"
                             else getattr(args, "framework_site", ()))
                    process = subprocess.Popen(
                        [str(worker.python), str(ROOT / "scripts/b_m2_fixture_worker.py"),
                         worker.framework, *[str(path.resolve(strict=True)) for path in sites]],
                        cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
                    processes.append(process)
                    resources.callback(stop_fixture, process)
            password = secrets.token_urlsafe(30)
            create_user(app.state.platform.writer, username="demo-operator", password=password,
                        display_name="Demo operator", role="platform_admin")
            async with httpx.AsyncClient(base_url=url, headers={"Origin": url}, timeout=90, trust_env=False) as client:
                anonymous = await get(client, "session")
                login = await client.post("/api/v27/session/login", headers={"X-CSRF-Token": anonymous["csrf_token"]},
                                          json={"username": "demo-operator", "password": password})
                login.raise_for_status()
                csrf = login.json()["csrf_token"]
                wanted = {FRAMEWORKS[sdk] for sdk in args.frameworks}
                async with asyncio.timeout(90):
                    while True:
                        context = await get(client, "run-context")
                        ready = {f["name"]: f["version"] for f in context["frameworks"] if f["available"]}
                        if wanted == set(ready):
                            break
                        check(all(process.poll() is None for process in processes), "fixture worker exited")
                        states = [] if fixed else app.state.platform.supervisor.status()
                        check(all(s["state"] != "unavailable" for s in states),
                              "worker unavailable: " + ", ".join(s["name"] for s in states if s["state"] == "unavailable"))
                        await asyncio.sleep(0.4)
                report["sdk_versions"] = ready
                yield client, csrf, workspace, app.state.platform
        finally:
            if server.started and app.state.platform.supervisor is not None:
                await asyncio.to_thread(app.state.platform.supervisor.stop)
            if fixed:
                await asyncio.to_thread(resources.close)
            server.should_exit = True
            await asyncio.wait_for(task, 20)


def stop_fixture(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


async def capture_export(client, csrf, directory, case, task_id):
    run_id = case["run_id"]
    destination = run_directory(directory, run_id)
    route = f"runs/{run_id}/export"
    request_id = "b-demo-export-" + run_id
    export = await client.post("/api/v27/" + route, headers=mutation(request_id, csrf),
                               json={"request_id": request_id, "format": "jsonl"})
    export.raise_for_status()
    headers = export.headers
    audit_id = headers.get("X-Export-Audit-Id")
    check(audit_id and headers.get("X-Run-Id") == run_id
          and headers.get("X-Export-Checkpoint-Status") == "signed"
          and headers.get("X-Export-Checkpoint-Id") == audit_id, "missing signed export for requested run")
    response = await client.get(f"/api/v27/runs/{run_id}/exports/{audit_id}/checkpoint")
    response.raise_for_status()
    check(manifest_digest(response.json()) == headers.get("X-Export-Checkpoint-SHA256"),
          "checkpoint differs from the export receipt")
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        staged = Path(temp) / "run"
        staged.mkdir()
        data = staged / "events.jsonl"
        data.write_bytes(export.content)
        sidecar_path(data).write_bytes(response.content)
        receipt = verify_case(staged, load_public_key(directory / PUBLIC_KEY), case, task_id)
        check(receipt["sha256"] == headers.get("X-Content-SHA256"), "export differs from the receipt")
        staged.rename(destination)
    return receipt


async def run_cases(args, report, exercise_case, client, csrf):
    async def run_one(sdk, case):
        row = await exercise_case(sdk, case)
        if args.evidence_dir:
            row["signed_export"] = await capture_export(client, csrf, args.evidence_dir, row,
                                                        task_id_for(sdk, case, report["tool"]))
        return row

    for case in args.cases:
        results = await asyncio.gather(*(asyncio.wait_for(run_one(sdk, case), 150) for sdk in args.frameworks),
                                       return_exceptions=True)
        for sdk, result in zip(args.frameworks, results):
            if isinstance(result, BaseException):
                detail = str(result) if isinstance(result, ValueError) else type(result).__name__
                report["failures"].append({"framework": FRAMEWORKS[sdk], "case": case, "reason": detail})
            else:
                report["cases"].append(result)
        if report["failures"] and not args.evidence_dir:
            break


async def verify(args, root: Path, report):
    if args.suite == "controls":
        from scripts.b_m2_cases import control_matrix
        await control_matrix(args, root, report)
    else:
        async with running_workers(args, root, report) as (client, csrf, workspace, _):
            await run_cases(args, report, lambda sdk, case: exercise(client, csrf, workspace, sdk, case, args.tool,
                                                                      fixed=args.model_source == "fixed"), client, csrf)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, help="local DeepSeek configuration (online mode)")
    parser.add_argument("--model-source", choices=("deepseek", "fixed"), default="deepseek")
    parser.add_argument("--openjiuwen-python", type=Path, required=True)
    parser.add_argument("--framework-python", type=Path, required=True, help="LangGraph / Agents SDK interpreter")
    parser.add_argument("--openjiuwen-site", type=Path, action="append", default=[],
                        help="extra pinned site-packages for fixed openJiuwen worker; repeatable")
    parser.add_argument("--framework-site", type=Path, action="append", default=[],
                        help="extra pinned site-packages for fixed LangGraph/Agents workers; repeatable")
    parser.add_argument("--frameworks", nargs="+", choices=FRAMEWORKS, default=list(FRAMEWORKS))
    parser.add_argument("--suite", choices=("approval", "controls"), default="approval")
    parser.add_argument("--cases", nargs="+", help="approve/reject/timeout or cases selected from the controls matrix")
    parser.add_argument("--tool", choices=("write_file", "delete_file"), default="write_file")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--output", type=Path, help="new UTF-8 JSON report")
    target.add_argument("--evidence-dir", type=Path, help="new directory for the report and signed synthetic demo exports")
    args = parser.parse_args()
    if args.model_source == "deepseek" and args.env_file is None:
        parser.error("online mode requires --env-file")
    if (args.openjiuwen_site or args.framework_site) and args.model_source != "fixed":
        parser.error("extra SDK site directories are only supported in fixed mode")
    if any(not path.is_dir() for path in [*args.openjiuwen_site, *args.framework_site]):
        parser.error("SDK site directories must exist")
    from scripts.b_m2_cases import CONTROL_NAMES
    supported = CONTROL_NAMES if args.suite == "controls" else CASES
    args.cases = args.cases or list(supported)
    if any(case not in supported for case in args.cases):
        parser.error("supported cases for this suite: " + ", ".join(supported))
    if len(set(args.frameworks)) != len(args.frameworks) or len(set(args.cases)) != len(args.cases):
        parser.error("select each framework/case once")
    if args.evidence_dir:
        try:
            args.evidence_dir.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            parser.error(f"evidence requires a new directory: {exc}")
        args.output = args.evidence_dir / "report.json"
    elif args.output.exists():
        parser.error("select a new report filename")
    report = {"checked_at_utc": datetime.now(timezone.utc).isoformat(),
              "provider": "DeepSeek" if args.model_source == "deepseek" else "deterministic-fixture",
              "suite": args.suite, "tool": args.tool if args.suite == "approval" else None,
              "approval_timeout_seconds": 30, "sdk_versions": {}, "cases": [], "failures": []}
    if args.evidence_dir:
        report["selection"] = {"frameworks": args.frameworks, "cases": args.cases}
    try:
        with tempfile.TemporaryDirectory(prefix="temisguard-demo-") as area:
            asyncio.run(verify(args, Path(area).resolve(), report))
    except Exception as exc:
        report["failures"].append({"stage": "platform", "reason": str(exc) if isinstance(exc, ValueError) else type(exc).__name__})
    report["passed"] = len(report["cases"])
    report["expected"] = len(args.frameworks) * len(args.cases)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    summary = {field: report[field] for field in ("passed", "expected", "failures")}
    success = not report["failures"] and report["passed"] == report["expected"]
    if args.evidence_dir and "checkpoint_key_sha256" in report:
        fingerprint = hashlib.sha256(args.output.read_bytes()).hexdigest()
        summary["offline_verification"] = verify_bundle(args.evidence_dir, fingerprint)
        summary["report_sha256"] = fingerprint
    print(json.dumps(summary, ensure_ascii=False))
    return int(not success)


if __name__ == "__main__":
    raise SystemExit(main())
