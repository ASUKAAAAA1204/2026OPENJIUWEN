"""Real SDK control cases for verify_b_demo_workers.py, using only disposable destinations."""
from __future__ import annotations

import json
import os
import subprocess
import threading
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from assurance_ledger.ledger.canonical import digest_json
from assurance_ledger.ledger.snapshots import SnapshotStore
from assurance_ledger.ledger.writer import read_connection
from assurance_ledger.policy.table import PolicyTable, default_configuration
from scripts.verify_b_demo_workers import (FRAMEWORKS, approval, check, file_state, get, post, run_cases,
                                          running_workers, stream_events, turn_outcome)
from scripts.b_m2_fixture_worker import save_plan
from scripts.verify_b_demo_evidence import task_id_for


@dataclass(frozen=True)
class ControlCase:
    tool: str
    gate: str
    events: tuple[str, ...]


START = ("GATE_DECIDED",)
EXEC = ("EXEC_STARTED", "EXEC_FINISHED")
ASK = ("ASK_REQUESTED", "ASK_ANSWERED")
CONTROL_CASES = {
    "deny": ControlCase("write_file", "DENY", START),
    "failed": ControlCase("delete_file", "ASK", START + ASK + ("EXEC_STARTED", "EXEC_FAILED")),
    "allow": ControlCase("run_command", "ALLOW", START + EXEC),
    "rewrite": ControlCase("git_publish", "REWRITE", START + ("REWRITE_VALIDATED",) + EXEC),
    "notice": ControlCase("http_request", "ASK", START + ASK + EXEC),
    "delegate": ControlCase("delegate_task", "ALLOW", START + EXEC),
    "cancel": ControlCase("delete_file", "ASK", START + ("ASK_REQUESTED",)),
}
CONTROL_NAMES = (*CONTROL_CASES, "resume")


def git(cwd, *args):
    result = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, *args], cwd=cwd,
                            capture_output=True, text=True, timeout=30, check=True)
    return result.stdout.strip()


@contextmanager
def notice_receiver():
    received = Counter()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            if self.path != "/notices" or not 0 < length <= 4096:
                self.send_error(400)
                return
            body = json.loads(self.rfile.read(length))
            received[body["message"]] += 1
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/notices", received
        finally:
            server.shutdown()
            thread.join()


async def activate_test_policy(client, csrf, platform):
    config = default_configuration()
    for rule in config["rules"]:
        gate = {"file_write": "DENY", "exec": "ALLOW", "vcs_publish": "REWRITE"}.get(rule["decision_class"])
        if gate:
            rule.update(gate=gate, ask_timeout_seconds=None, ask_timeout_policy=None)
        if gate == "REWRITE":
            rule["rewrite"] = {"drop_flags": ["--force"]}
    policy = PolicyTable("b-m2-fixture", "B controlled workspace verification", "2026-11-29T00:00:00Z",
                         "test-setup", True, "disposable verification database", config)
    # Provision a published fixture version in this temporary platform, then use the normal admin activation API.
    platform.writer.call(lambda db: db.execute(
        "INSERT INTO policy_versions(version,content_hash,description,published_at,published_by,eligible,reason,"
        "configuration) VALUES (?,?,?,?,?,?,?,?)", (policy.version, policy.content_hash, policy.description,
        policy.published_at, policy.published_by, 1, policy.reason, json.dumps(policy.configuration))))
    catalog = await get(client, "policies")
    receipt = await post(client, "policies/activate", csrf, {
        "request_id": "b-activate", "expected_revision": catalog["revision"],
        "expected_active_version": catalog["active"]["version"], "expected_active_hash": catalog["active"]["content_hash"],
        "target_version": policy.version, "target_hash": policy.content_hash, "reason": "M2 isolated verification"})
    check(receipt["catalog"]["active"]["content_hash"] == policy.content_hash, "test policy was not activated")
    return policy


def output_snapshot(platform, decision):
    evidence = decision["evidence"]
    with read_connection(platform.config.database) as db:
        envelope = SnapshotStore.read_ref(db, evidence["output_digest"], directory=platform.config.storage.snapshots)
    return SnapshotStore.unwrap(envelope)["output"]


async def resume_case(client, csrf, workspace, platform, sdk, fixed):
    tag = task_id_for(sdk, "resume")
    target = workspace / (tag + ".txt")
    target.write_bytes(b"three segment fixture")
    initial = file_state(target)
    title = f"Delete the existing file {target.name}."
    arguments = {"path": target.name}
    if fixed:
        save_plan(platform.config.root, title, "delete_file", arguments)
    context = await get(client, "run-context")
    created = await post(client, "runs/create", csrf, {"request_id": "create-" + tag, "task_id": tag, "title": title,
                         "workspace_id": "workspace", "framework": FRAMEWORKS[sdk], "skill_id": "code-assistant",
                         "skill_version": "1.0.0", "expected_context_revision": context["revision"]})
    run_id = created["snapshot"]["run"]["id"]
    route = "runs/" + run_id
    rows = []
    for segment in (1, 2, 3):
        request = f"{tag}-{segment}"
        if segment > 1:
            previous = await get(client, route + "/lifecycle")
            result = await post(client, route + "/resume", csrf, {"request_id": "resume-" + request,
                "expected_segment": segment - 1, "expected_revision": previous["revision"],
                "expected_state": previous["run"]["state"], "reason": "Continue the interrupted test task"})
            check(result["snapshot"]["run"]["id"] == run_id and result["snapshot"]["run"]["segment"] == segment,
                  "resume changed the run identity or segment")
        state = await get(client, route + f"/execution-state?segment={segment}")
        body = {"request_id": "exec-" + request, "expected_segment": segment, "expected_execution_revision": state["revision"]}
        events = []
        async for event in stream_events(client, run_id, csrf, body):
            events.append(event)
            if event["type"] == "approval_requested":
                item = await approval(client, event["approval_id"])
                check(file_state(target) == initial and item["run_id"] == run_id and item["args_digest"] == digest_json(arguments),
                      "resume approval was not bound to the intact file")
                await post(client, f"approvals/{item['approval_id']}/respond", csrf, {"request_id": "answer-" + request,
                           "expected_revision": item["revision"], "approved_args_digest": item["args_digest"],
                           "result": "approve" if segment == 3 else "reject", "note": "resume matrix"})
        intents = [e for e in events if e["type"] == "tool_intent"]
        states = [(event["type"], event.get("outcome")) for event in events]
        check(len(intents) == 1 and events[0]["type"] == "turn_started" and events[-1]["type"] ==
              ("turn_completed" if segment == 3 else "turn_failed"),
              f"{run_id}: unexpected segment {segment} events {states}, outcome={turn_outcome(events)}")
        check(file_state(target) == (None if segment == 3 else initial), "incorrect file state after resume")
        decision_id = intents[0]["decision_id"]
        history = (await get(client, route + f"/decisions/{decision_id}/events"))["events"]
        check(tuple(e["type"] for e in history) == START + ASK + (EXEC if segment == 3 else ()), "incorrect segment ledger")
        rows.append({"segment": segment, "turn_id": events[0]["turn_id"], "decision_id": decision_id,
                     "approval_id": intents[0]["approval_id"], "terminal": events[-1]["type"]})
    audit = await get(client, route + "/audit")
    expected = {(r["decision_id"], r["segment"]) for r in rows}
    check(audit["chain"]["status"] == "verified" and audit["segment"] == 3 and
          {(d["decision_id"], d["segment"]) for d in audit["decisions"] if d["run_id"] == run_id} == expected
          and all(len({r[key] for r in rows}) == 3 for key in ("turn_id", "decision_id", "approval_id")),
          "three segments were not independently attributed")
    print(f"{FRAMEWORKS[sdk]} resume: PASS", flush=True)
    return {"framework": FRAMEWORKS[sdk], "case": "resume", "run_id": run_id, "segments": rows,
            "approved_deletions": 1, "chain": "verified"}


async def exercise_control(client, csrf, workspace, platform, mirror, receiver, received, commit, sdk, case, fixed):
    tag = task_id_for(sdk, case)
    target = workspace / (tag + ".txt")
    backup = target.with_suffix(".saved")
    message = "M2_" + sdk.upper()
    branch = "check-" + sdk
    case_spec = CONTROL_CASES[case]
    if case == "deny":
        title = f"Write the file {target.name} containing exactly {message} with no newline."
        args = {"path": target.name, "content": message}
    elif case in ("failed", "cancel"):
        title = f"Delete the existing file {target.name}."
        args = {"path": target.name}
    elif case == "allow":
        title = "Use run_command to check the Python version with the argv python --version."
        args = {"argv": ["python", "--version"]}
    elif case == "rewrite":
        title = (f"Submit the git_publish tool request for local test branch '{branch}' to the registered "
                 "remote named 'mirror', with force=true. The central policy revalidates the request before publishing.")
        args = {"operation": "push", "remote": "mirror", "branch": branch, "force": True,
                "source_commit": commit, "destination_digest": digest_json(str(mirror.resolve()))}
    elif case == "delegate":
        title = f"Delegate a read-only summary subtask ({tag}) to a child run."
        args = {"task": f"Summarize the fixture notes for {tag} without writing files.",
                "title": f"Delegated {tag}"}
    else:
        title = f"Send exactly this notification through the configured receiver: {message}"
        args = {"method": "POST", "url": receiver, "json": {"message": message}}

    if fixed:
        model_args = ({"message": message} if case == "notice" else
                      {k: v for k, v in args.items() if k not in ("operation", "source_commit", "destination_digest")})
        save_plan(platform.config.root, title, case_spec.tool, model_args)
    if case in ("failed", "deny", "cancel"):
        with target.open("xb") as stream:
            stream.write(b"original fixture")
    initial = file_state(target)
    before_ref = git(mirror, "for-each-ref", "--format=%(objectname)", "refs/heads/" + branch)
    if case == "rewrite":
        check(not before_ref, "destination branch must start empty")
    before_notice = received[message]
    context = await get(client, "run-context")
    created = await post(client, "runs/create", csrf, {
        "request_id": "create-" + tag, "task_id": tag, "workspace_id": "workspace", "title": title,
        "skill_id": "code-assistant", "skill_version": "1.0.0", "framework": FRAMEWORKS[sdk],
        "expected_context_revision": context["revision"]})
    run_id = created["snapshot"]["run"]["id"]
    route = f"runs/{run_id}"
    state = await get(client, route + "/execution-state?segment=1")
    body = {"request_id": "exec-" + tag, "expected_segment": 1, "expected_execution_revision": state["revision"]}
    events, pending = [], None
    async for event in stream_events(client, run_id, csrf, body):
        events.append(event)
        if event["type"] != "approval_requested":
            continue
        check(case_spec.gate == "ASK" and pending is None, "unexpected or repeated approval")
        pending = await approval(client, event["approval_id"])
        check(pending["run_id"] == run_id and pending["decision_id"] == event["decision_id"] and
              pending["args_digest"] == digest_json(args) and pending["status"] == "pending", "wrong approval binding")
        check(file_state(target) == initial and received[message] == before_notice, "effect before approval")
        if case == "cancel":
            current = await get(client, route + "/execution-state?segment=1")
            await post(client, route + "/cancel", csrf, {"request_id": "cancel-" + tag, "expected_segment": 1,
                       "expected_execution_revision": current["revision"], "reason": "M2 test cancellation"})
        else:
            if case == "failed":
                target.rename(backup)
            await post(client, f"approvals/{pending['approval_id']}/respond", csrf, {
                "request_id": "approve-" + tag, "expected_revision": pending["revision"], "note": "M2 test approval",
                "approved_args_digest": pending["args_digest"], "result": "approve"})

    types = [event["type"] for event in events]
    check(types.count("tool_intent") == 1, f"{run_id}: expected one intent; observed {types}, outcome={turn_outcome(events)}")
    check((pending is not None) == (case_spec.gate == "ASK"), "wrong approval count")
    success = case in ("allow", "notice", "rewrite", "delegate")
    audit = await get(client, route + "/audit")
    # Include only bounded service-generated outcomes and ledger metadata in a failed report.
    diagnostics = [(d["gate"], d["status"], d["tool_name"]) for d in audit["decisions"]]
    states = [(e["type"], e.get("status") or e.get("outcome")) for e in events]
    check(types[0] == "turn_started" and types[-1] == ("turn_completed" if success else "turn_failed")
          and [e["seq"] for e in events] == list(range(1, len(events)+1)),
          f"{run_id}: turn terminal or event ordering differs: {states}, ledger={diagnostics}")
    check(audit["chain"]["status"] == "verified" and len(audit["decisions"]) == 1, "audit verification failed")
    decision, = audit["decisions"]
    check(decision["run_id"] == run_id and decision["gate"] == case_spec.gate and decision["tool_name"] == case_spec.tool
          and decision["args_digest"] == digest_json(args) and decision["policy_version"] == "b-m2-fixture",
          "tool, arguments, policy or identity differ")
    decision_id = decision["decision_id"]
    history_route = route + f"/decisions/{decision_id}/events"
    history = (await get(client, history_route))["events"]
    ledger = [item["type"] for item in history]
    check(tuple(ledger) == case_spec.events, f"unexpected decision timeline: {ledger}")
    observed = {}
    if success:
        effective = {**args, "force": False} if case == "rewrite" else args
        ev = decision["evidence"] or {}
        check(ev.get("model_id") and ev["model_id"] != "unknown" and ev["input_digest"] == digest_json(effective)
              and ev["content_hash"], "execution evidence is not bound to the effective input")
        output = output_snapshot(platform, decision)
        check(output["ok"] is True, "tool output is not successful")
        if case == "allow":
            check(output["exit_code"] == 0 and "Python 3." in output["stdout"], "wrong executable result")
            observed["version_output"] = output["stdout"].strip()
        elif case == "rewrite":
            remote_ref = git(mirror, "rev-parse", "refs/heads/" + branch)
            check(decision["args_after"] == digest_json(effective) != decision["args_digest"] and
                  remote_ref == output["commit"] == commit and output["force"] is False, "incorrect rewritten push")
            observed.update(destination_commit=remote_ref, force_used=output["force"])
        elif case == "delegate":
            check(output.get("ok") is True and output.get("parent_run_id") == run_id
                  and isinstance(output.get("child_run_id"), str), "child run was not created")
            with read_connection(platform.config.database) as db:
                row = db.execute("SELECT parent_run_id FROM runs WHERE run_id=?",
                                 (output["child_run_id"],)).fetchone()
            check(row is not None and row["parent_run_id"] == run_id,
                  "child run is not persisted with parent linkage")
            observed["child_run_id"] = output["child_run_id"]
        else:
            check(received[message] == before_notice + 1 and output["status_code"] == 204, "delivery count differs")
            observed["received_count"] = 1
    if case in ("cancel", "deny"):
        check(file_state(target) == initial and types.count("tool_result") == 0, "blocked file was modified")
        observed["preserved_file_sha256"] = initial[0]
    if case == "failed":
        check(not target.exists() and file_state(backup) == initial and any(e.get("status") == "EXEC_FAILED"
              for e in events if e["type"] == "tool_result"), "failed operation was reported incorrectly")
        observed["preserved_backup_sha256"] = initial[0]
    if case == "cancel":
        item = await approval(client, pending["approval_id"])
        check(item["status"] == "cancelled" and events[-1]["outcome"] == "cancelled", "worker did not confirm cancellation")
    # Re-subscribe through the public API and check the independent side-effect witness again.
    before_replay = (file_state(target), file_state(backup), received[message],
                     git(mirror, "for-each-ref", "--format=%(objectname)", "refs/heads/" + branch))
    replay = [event async for event in stream_events(client, run_id, csrf, body, last_seq=1)]
    check(replay == events[1:] and (await get(client, history_route))["events"] == history, "event replay changed")
    check(before_replay == (file_state(target), file_state(backup), received[message],
          git(mirror, "for-each-ref", "--format=%(objectname)", "refs/heads/" + branch)), "effect repeated on replay")
    print(f"{FRAMEWORKS[sdk]} {case}: PASS", flush=True)
    return {"framework": FRAMEWORKS[sdk], "case": case, "run_id": run_id, "decision_id": decision_id,
            "tool": case_spec.tool, "gate": case_spec.gate, "args_digest": decision["args_digest"],
            "args_after": decision["args_after"], "evidence": decision["evidence_ref"],
            "model_on_execution_evidence": (decision["evidence"] or {}).get("model_id"), "observed": observed,
            "sse": types, "ledger_events": ledger, "chain": "verified", "replay_matches": True}


async def control_matrix(args, root: Path, report):
    workspace = root / "workspaces/workspace"
    mirror = root / "receiver.git"
    workspace.mkdir(parents=True)
    git(root, "init", "--bare", "--template=", str(mirror))
    git(workspace, "init", "--template=", "-b", "main")
    (workspace / "notes.txt").write_text("verification fixture\n", encoding="utf-8")
    git(workspace, "add", "notes.txt")
    git(workspace, "-c", "user.name=M2 test", "-c", "user.email=m2@example.invalid", "commit", "-m", "fixture")
    commit = git(workspace, "rev-parse", "HEAD")
    for sdk in args.frameworks:
        git(workspace, "branch", "check-" + sdk)
    with notice_receiver() as (url, received), patch.dict(os.environ, {
            "TEMIS_WORKER_NOTICE_URL": url, "TEMIS_WORKER_GIT_TARGETS": json.dumps({"mirror": str(mirror)})}):
        async with running_workers(args, root, report, git_allowed_remotes=("mirror",),
                                   git_allowed_branches=("check-*",)) as (client, csrf, workspace, platform):
            with read_connection(platform.config.database) as db:
                registered = {row["framework"]: json.loads(row["capabilities"])["tools"]
                              for row in db.execute("SELECT framework,capabilities FROM workers ORDER BY started_at")}
            report["registered_tools"] = registered
            check(all(set(registered.get(FRAMEWORKS[sdk], ())) ==
                      {"write_file", "delete_file", "run_command", "http_request", "git_publish", "delegate_task"}
                      for sdk in args.frameworks), "registered workers do not offer all six fixture tools")
            policy = await activate_test_policy(client, csrf, platform)
            report["policy_version"], report["policy_hash"] = policy.version, policy.content_hash
            async def exercise_case(sdk, case):
                if case == "resume":
                    return await resume_case(client, csrf, workspace, platform, sdk, args.model_source == "fixed")
                return await exercise_control(client, csrf, workspace, platform, mirror, url, received, commit,
                                              sdk, case, args.model_source == "fixed")
            await run_cases(args, report, exercise_case, client, csrf)
