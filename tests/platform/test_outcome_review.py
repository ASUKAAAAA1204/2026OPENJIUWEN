"""Manual reconciliation preserves the original unknown result and segment boundary."""

import pytest

from assurance_ledger.ledger.writer import read_connection
from assurance_ledger.runs import execution


@pytest.mark.parametrize("finding,allowed", [
    ("confirmed_no_effect", True),
    ("effect_present", False),
])
def test_manual_outcome_review(platform, finding, allowed):
    run_id = platform.create_run("review-outcome")["snapshot"]["run"]["id"]
    turn, _ = platform.begin(run_id)
    response = platform.client.post(
        f"/internal/v1/turns/{turn}/finish",
        json={"outcome": "unknown", "run_state": "open"},
        headers={"X-Worker-Token": platform.worker_token})
    assert response.status_code == 200, response.text
    base = f"/api/v27/runs/{run_id}"
    url = base + "/outcome-review"
    state = platform.client.get(url).json()
    assert state["can_review"] and state["review"]["turn_id"] == turn
    body = {"request_id": "review-1", "expected_revision": state["revision"],
            "expected_segment": 1, "expected_state": "open",
            "reason": "Reconciled the isolated workspace",
            "evidence_ref": "local-review-record-1", "finding": finding,
            "confirmed_all_effects_checked": True, "confirmed_original_worker_stopped": True,
            "turn_id": turn, "review_id": state["review"]["review_id"]}
    denied = platform.client.post(url, json=body, headers={"Idempotency-Key": "review-1"})
    assert denied.status_code == 403, denied.text
    wrong = platform.client.post(url, json={**body, "turn_id": "TURN-WRONG"},
                                 headers=platform.fresh_headers("review-1"))
    assert wrong.status_code == 409, wrong.text
    response = platform.client.post(url, json=body, headers=platform.fresh_headers("review-1"))
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["snapshot"]["can_resume"] is allowed
    repeated = platform.client.post(url, json=body, headers=platform.fresh_headers("review-1"))
    assert repeated.json() == receipt
    with pytest.raises(execution.ExecutionConflict, match="待核对"):
        platform.start_turn(run_id, "unsafe-same-segment")
    result = platform.client.post(base + "/resume", headers=platform.fresh_headers("resume-1"),
                                  json={"request_id": "resume-1", "reason": "resume",
                                        "expected_revision": receipt["snapshot"]["revision"],
                                        "expected_segment": 1, "expected_state": "open"})
    assert result.status_code == (200 if allowed else 422), result.text
    if allowed:
        assert result.json()["snapshot"]["run"]["segment"] == 2
        assert result.json()["snapshot"]["run"]["id"] == run_id
    with read_connection(platform.config.database) as db:
        assert db.execute("SELECT status FROM turns WHERE turn_id=?", (turn,)).fetchone()[0] == "unknown"
        assert db.execute("SELECT status FROM review_queue WHERE review_id=?",
                          (body["review_id"],)).fetchone()[0] == "reviewed"
        assert db.execute("SELECT COUNT(*) FROM events WHERE event_id=?",
                          (f"turn:{turn}:outcome-reviewed",)).fetchone()[0] == 1
