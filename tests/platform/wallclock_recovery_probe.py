"""Wall-clock acceptance probe: isolated central app and a local worker process.

Run: python -m pytest tests/platform/wallclock_recovery_probe.py -q
The child is a controlled test worker, not an online SDK or model.
"""
from __future__ import annotations

import subprocess
import sys
import time

from assurance_ledger.ledger.writer import read_connection


def _probe(platform):
    run_id = platform.create_run("process-crash")["snapshot"]["run"]["id"]
    state = platform.state
    decision_id = "DEC-PROCESS-CRASH"
    proof = state.config.security.allowed_root / "workspace" / "crash-proof.txt"
    child = subprocess.Popen(
        [sys.executable, "-c",
         "import os, sys; from pathlib import Path; "
         "assert sys.stdin.buffer.read(1) == b'x'; "
         "Path(sys.argv[1]).write_text('once', encoding='utf-8'); os._exit(73)",
         str(proof)],
        stdin=subprocess.PIPE)
    try:
        worker_headers = {"X-Worker-Token": platform.worker_token}
        turn_id, _ = platform.begin(run_id, "process-crash-start")
        intent = platform.intent(turn_id, decision_id, "file_write", "write_file",
                                 {"path": "crash-proof.txt", "content": "once"})
        assert intent["gate"] == "ASK" and not intent["execute"]
        approval_id = intent["approval_id"]
        item = next(a for a in platform.client.get("/api/v27/approvals").json()
                    if a["approval_id"] == approval_id)
        key = "approve-process-crash"
        approval = platform.client.post(
            f"/api/v27/approvals/{approval_id}/respond",
            json={"result": "approve", "note": "local acceptance",
                  "approved_args_digest": item["args_digest"],
                  "expected_revision": item["revision"], "request_id": key},
            headers=platform.fresh_headers(key))
        assert approval.status_code == 200
        permission = platform.client.get(
            f"/internal/v1/approvals/{approval_id}/wait?timeout=2",
            headers=worker_headers)
        assert permission.json()["execute"] is True
        with read_connection(state.config.database) as db:
            before = [row[0] for row in db.execute(
                "SELECT json_extract(body,'$.event.type') FROM events "
                "WHERE json_extract(body,'$.decision_id')=? ORDER BY seq",
                (decision_id,))]
        assert "EXEC_STARTED" in before
        assert not proof.exists()
        hb = platform.client.post(f"/internal/v1/workers/{platform.worker_id}/heartbeat",
                                  headers=worker_headers, json={"worker_id": platform.worker_id})
        assert hb.status_code == 200
        child.communicate(input=b"x", timeout=10)
        assert child.returncode == 73
        exited = time.monotonic()
        assert proof.read_text(encoding="utf-8") == "once"
        deadline = exited + 60
        while time.monotonic() < deadline:
            response = platform.client.get(f"/api/v27/runs/{run_id}/execution-state?segment=1")
            assert response.status_code == 200
            if response.json()["status"] == "unknown":
                break
            time.sleep(0.25)
        else:
            raise AssertionError("UNKNOWN_OUTCOME not observed within 60 seconds of exit")
        observed = time.monotonic() - exited
        print(f"worker_exit_to_unknown_seconds={observed:.3f}")
        with read_connection(state.config.database) as db:
            after = [row[0] for row in db.execute(
                "SELECT json_extract(body,'$.event.type') FROM events "
                "WHERE json_extract(body,'$.decision_id')=? ORDER BY seq",
                (decision_id,))]
            assert after.count("UNKNOWN_OUTCOME") == 1
            assert after.count("EXEC_STARTED") == 1
        snapshot = platform.client.get(f"/api/v27/runs/{run_id}/lifecycle").json()
        assert snapshot["can_resume"] is False and snapshot["run"]["segment"] == 1
        assert proof.read_text(encoding="utf-8") == "once"
        return run_id, state.config.database, proof
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)


def test_worker_process_exit_recovers_committed_attempt_across_central_restart(restartable_platform):
    with restartable_platform(initialize=True) as platform:
        run_id, database, proof = _probe(platform)
    with restartable_platform(initialize=False) as client:
        state = client.get(f"/api/v27/runs/{run_id}/execution-state?segment=1")
        assert state.status_code == 200
        assert state.json()["status"] == "unknown"
        assert state.json()["request_id"] == "process-crash-start"
        lifecycle = client.get(f"/api/v27/runs/{run_id}/lifecycle").json()
        assert lifecycle["run"]["id"] == run_id
        assert lifecycle["run"]["segment"] == 1 and not lifecycle["can_resume"]
        with read_connection(database) as db:
            assert db.execute("SELECT COUNT(*) FROM turns WHERE run_id=?", (run_id,)).fetchone()[0] == 1
            assert db.execute("SELECT COUNT(*) FROM review_queue WHERE run_id=? AND kind='UNKNOWN_OUTCOME'",
                              (run_id,)).fetchone()[0] == 1
        assert proof.read_text(encoding="utf-8") == "once"
        print("central_lifespan_restart_preserved_unknown=true")
