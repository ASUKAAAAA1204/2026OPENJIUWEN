"""Run three real framework workers against an isolated central service and crash after a file write.

Only the model response and the crash hook are test fixtures. There are no external model calls.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import site
import socket
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORKS = {"jiuwen": "openJiuwen", "graph": "LangGraph", "agents": "OpenAI Agents SDK"}


def fixture_args(sdk: str) -> dict[str, str]:
    return {"path": f"fault-{sdk}.txt", "content": f"A_RECOVERY_FIXTURE_{sdk.upper()}"}


def worker_fixture(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("sdk", choices=FRAMEWORKS)
    parser.add_argument("trace", type=Path)
    parser.add_argument("sites", type=Path, nargs="+")
    args = parser.parse_args(argv)
    for dependency in args.sites:
        site.addsitedir(str(dependency))
    sys.path.insert(0, str(ROOT / "src"))
    from assurance_ledger.adapters import file_turn, tools
    from assurance_ledger.workers.main import run

    # Use fixture-only settings plus a local coroutine, never the operator's model key/config.
    for suffix in ("API_KEY", "BASE_URL", "NAME", "TIMEOUT_SECONDS", "MAX_TOKENS", "ENV_FILE"):
        os.environ.pop("MODEL_" + suffix, None)
    os.environ.update({
        "DEEPSEEK_API_KEY": "local-fixture-not-a-credential",
        "DEEPSEEK_BASE_URL": "https://api.deepseek.com",
        "DEEPSEEK_MODEL": "deepseek-flash",
        "DEEPSEEK_TIMEOUT_SECONDS": "5",
        "DEEPSEEK_MAX_TOKENS": "256",
    })
    expected = fixture_args(args.sdk)

    async def plan(_settings, _task, tool_names):
        if "write_file" not in tool_names:
            raise ValueError("SDK fixture did not register write_file")
        return file_turn.ModelStep(
            "fixture-model", "", f"fixture-{args.sdk}", expected, "write_file")

    execute = tools.ToolExecutor.execute

    def crash_after_write(self, name, values):
        if name != "write_file" or dict(values) != expected:
            raise ValueError("fixture refuses any other side effect")
        result = execute(self, name, values)
        if not result.get("ok"):
            return result
        record = {"at": datetime.now(timezone.utc).isoformat(), "pid": os.getpid()}
        with args.trace.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os._exit(73)

    file_turn.deepseek_step = plan
    tools.ToolExecutor.execute = crash_after_write
    return asyncio.run(run(FRAMEWORKS[args.sdk]))


async def scenario(client, csrf, config, sdk, trace):
    from assurance_ledger.ledger.canonical import digest_json
    from assurance_ledger.ledger.writer import read_connection
    from scripts.verify_b_demo_workers import approval, check, get, post, stream_events

    framework = FRAMEWORKS[sdk]
    args = fixture_args(sdk)
    effect = config.workspace("workspace").path / args["path"]
    ctx = await get(client, "run-context")
    created = await post(client, "runs/create", csrf, {
        "request_id": f"create-{sdk}", "task_id": f"crash-{sdk}", "workspace_id": "workspace",
        "title": "Synthetic write-and-crash recovery fixture",
        "skill_id": "code-assistant", "skill_version": "1.0.0", "framework": framework,
        "expected_context_revision": ctx["revision"],
    })
    run_id = created["snapshot"]["run"]["id"]
    before = await get(client, f"runs/{run_id}/execution-state?segment=1")
    body = {"request_id": f"exec-{sdk}", "expected_segment": 1,
            "expected_execution_revision": before["revision"]}
    events = []
    pending = None
    async for event in stream_events(client, run_id, csrf, body):
        events.append(event)
        if event["type"] != "approval_requested":
            continue
        check(pending is None and not effect.exists(), "effect occurred before approval")
        pending = await approval(client, event["approval_id"])
        check(pending["run_id"] == run_id and pending["decision_id"] == event["decision_id"]
              and pending["args_digest"] == digest_json(args), "approval arguments not bound")
        await post(client, f"approvals/{pending['approval_id']}/respond", csrf, {
            "result": "approve", "note": "synthetic recovery test",
            "approved_args_digest": pending["args_digest"], "expected_revision": pending["revision"],
            "request_id": f"approve-{sdk}",
        })
    types = [event["type"] for event in events]
    check(pending is not None and types[-1:] == ["turn_failed"], f"missing crash terminal: {types}; last outcome: {events[-1].get('outcome') if events else None}")
    check("tool_result" not in types and types.count("tool_intent") == 1, "unexpected result or intent count")
    check([event["seq"] for event in events] == list(range(1, len(events) + 1)), "SSE sequence gap")
    decision_id = pending["decision_id"]
    history = await get(client, f"runs/{run_id}/decisions/{decision_id}/events")
    ledger = [entry["type"] for entry in history["events"]]
    check(ledger == ["GATE_DECIDED", "ASK_REQUESTED", "ASK_ANSWERED", "EXEC_STARTED", "UNKNOWN_OUTCOME"],
          f"unexpected ledger events: {ledger}")
    audit = await get(client, f"runs/{run_id}/audit")
    check(audit["chain"]["status"] == "verified" and len(audit["decisions"]) == 1, "invalid ledger chain")
    check(effect.read_bytes() == args["content"].encode(), "wrong side effect bytes")
    attempts = [json.loads(line) for line in trace.read_text().splitlines()]
    check(len(attempts) == 1, "side effect repeated")
    probe = attempts[0]
    with read_connection(config.database) as db:
        recorded = db.execute(
            "SELECT body FROM events WHERE event_id=?", (f"recovery:{decision_id}",)).fetchone()
        check(recorded is not None, "no durable recovery event")
        event = json.loads(recorded[0])["event"]
        check(event["reason"] == "worker_process_exited", "used heartbeat fallback rather than process exit")
        count = db.execute("SELECT count(*) FROM review_queue WHERE run_id=? AND kind='UNKNOWN_OUTCOME'",
                           (run_id,)).fetchone()[0]
        old = db.execute("SELECT worker_id,status FROM workers WHERE pid=? AND framework=?",
                         (probe["pid"], framework)).fetchone()
    check(count == 1 and old is not None and old["status"] == "stopped", "review or worker status not durable")
    elapsed = (datetime.fromisoformat(event["recorded_at"]) - datetime.fromisoformat(probe["at"])).total_seconds()
    check(0 <= elapsed < 60, "process recovery exceeded 60 seconds")

    async with asyncio.timeout(60):
        while True:
            with read_connection(config.database) as db:
                replacement = db.execute(
                    "SELECT 1 FROM workers WHERE framework=? AND status='registered' AND worker_id!=?",
                    (framework, old["worker_id"])).fetchone()
            if replacement is not None:
                break
            await asyncio.sleep(0.2)
    mtime = effect.stat().st_mtime_ns
    replay = [event async for event in stream_events(client, run_id, csrf, body, last_seq=1)]
    check(replay == events[1:] and effect.stat().st_mtime_ns == mtime, "reconnect replayed the side effect")
    check(len(trace.read_text().splitlines()) == 1, "restarted worker repeated the side effect")
    return {"framework": framework, "recovery_seconds": round(elapsed, 6),
            "side_effect_count": 1, "review_count": count, "worker_restarted": True,
            "ledger": ledger, "sse_replay_equal": True,
            "output_sha256": hashlib.sha256(effect.read_bytes()).hexdigest()}


async def verify(options, root, report):
    import httpx
    import uvicorn
    import assurance_ledger.api.app as app_module
    from assurance_ledger.auth.users import create_user
    from assurance_ledger.config import (PlatformConfig, SecurityConfig, ServerConfig, SkillConfig,
                                         StorageConfig, WorkerConfig, WorkspaceConfig)
    from scripts.verify_b_demo_workers import check, get

    traces = root / "crash-signals"
    traces.mkdir()
    workspace = root / "workspaces" / "workspace"
    interpreter = str(options.worker_python)
    framework_sites = [options.framework_site, *options.framework_overlay]

    def trace_for(sdk):
        return traces / (sdk + ".jsonl")

    class FixtureSupervisor(app_module.WorkerSupervisor):
        def _command(self, status):
            paths = [options.jiuwen_site] if status.name == "jiuwen" else framework_sites
            return [status.python, str(Path(__file__).resolve()), "--fixture-child",
                    status.name, str(trace_for(status.name)), *map(str, paths)]

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        addr = f"127.0.0.1:{listener.getsockname()[1]}"
        url = "http://" + addr
        cfg = PlatformConfig(
            root=root, server=ServerConfig(addr, addr, url),
            storage=StorageConfig(root / "data/platform.db", root / "outputs", root / "keys", root / "backups"),
            security=SecurityConfig(allowed_root=workspace.parent, session_secret=secrets.token_urlsafe(40)),
            workspaces=(WorkspaceConfig("workspace", workspace),), skills=(SkillConfig("code-assistant", "1.0.0"),),
            workers=tuple(WorkerConfig(sdk, FRAMEWORKS[sdk], interpreter) for sdk in options.frameworks),
            start_workers=True,
        )
        original = app_module.WorkerSupervisor
        app_module.WorkerSupervisor = FixtureSupervisor
        server = uvicorn.Server(uvicorn.Config(app_module.create_app(cfg), log_level="critical", access_log=False,
                                               timeout_graceful_shutdown=4))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(40):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("central service did not start")
                    await asyncio.sleep(0.1)
            password = secrets.token_urlsafe(30)
            create_user(server.config.app.state.platform.writer, username="recovery-operator", password=password,
                        display_name="Recovery operator", role="platform_admin")
            async with httpx.AsyncClient(base_url=url, headers={"Origin": url}, timeout=65, trust_env=False) as client:
                session = await get(client, "session")
                login = await client.post("/api/v27/session/login", headers={"X-CSRF-Token": session["csrf_token"]},
                                          json={"username": "recovery-operator", "password": password})
                login.raise_for_status()
                wanted = {FRAMEWORKS[sdk] for sdk in options.frameworks}
                async with asyncio.timeout(50):
                    while True:
                        ctx = await get(client, "run-context")
                        ready = {f["name"]: f["version"] for f in ctx["frameworks"] if f["available"]}
                        if set(ready) == wanted:
                            break
                        check(all(s["state"] != "unavailable"
                                  for s in server.config.app.state.platform.supervisor.status()),
                              "SDK worker unavailable (inspect local fixture logs)")
                        await asyncio.sleep(0.3)
                report["versions"] = ready
                results = await asyncio.gather(*(
                    asyncio.wait_for(scenario(client, login.json()["csrf_token"], cfg, sdk, trace_for(sdk)), 85)
                    for sdk in options.frameworks
                ), return_exceptions=True)
                for sdk, result in zip(options.frameworks, results):
                    if isinstance(result, BaseException):
                        report["failures"].append({"framework": FRAMEWORKS[sdk], "error": type(result).__name__,
                                                   "detail": str(result) if isinstance(result, ValueError) else None})
                    else:
                        report["cases"].append(result)
        finally:
            try:
                server.should_exit = True
                await asyncio.wait_for(task, 25)
            finally:
                app_module.WorkerSupervisor = original


def main(argv=None):
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-python", type=Path, default=Path(sys.executable))
    parser.add_argument("--jiuwen-site", type=Path, required=True)
    parser.add_argument("--framework-site", type=Path, required=True)
    parser.add_argument("--framework-overlay", type=Path, nargs="*", default=[])
    parser.add_argument("--frameworks", nargs="+", choices=FRAMEWORKS, default=list(FRAMEWORKS))
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args(argv)
    if options.output.exists() or len(set(options.frameworks)) != len(options.frameworks):
        parser.error("use a fresh output and select each framework once")
    paths = [options.jiuwen_site, options.framework_site, *options.framework_overlay]
    if not options.worker_python.is_file() or not all(path.is_dir() for path in paths):
        parser.error("worker interpreter and dependency directories must exist")
    options.worker_python = options.worker_python.resolve()
    options.jiuwen_site = options.jiuwen_site.resolve()
    options.framework_site = options.framework_site.resolve()
    options.framework_overlay = [path.resolve() for path in options.framework_overlay]
    report = {"model_source": "local deterministic fixture; no model API calls",
              "fault_injection": "after actual SDK file write, before result report",
              "cases": [], "failures": [], "versions": {}}
    options.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="a-recovery-", dir=options.output.parent) as area:
            asyncio.run(verify(options, Path(area), report))
    except Exception as exc:
        report["failures"].append({"stage": "platform", "error": type(exc).__name__,
                                   "detail": str(exc) if isinstance(exc, (ValueError, OSError)) else None})
    report["passed"] = len(report["cases"])
    report["expected"] = len(options.frameworks)
    with options.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps({"passed": report["passed"], "expected": report["expected"],
                      "failures": report["failures"]}, ensure_ascii=True))
    return 0 if report["passed"] == report["expected"] and not report["failures"] else 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--fixture-child":
        raise SystemExit(worker_fixture(sys.argv[2:]))
    raise SystemExit(main())
