from fastapi.testclient import TestClient
import pytest

from assurance_ledger.auth.users import create_user


@pytest.mark.parametrize("finding,can_send", [("confirmed_no_effect", True), ("effect_present", False)])
def test_review_controls_new_round_without_replaying_old_run(platform, finding, can_send):
    root = "/api/v27/conversations"
    context = platform.run_context()
    created = platform.client.post(root, headers=platform.fresh_headers("review-conv"),
        json={"request_id": "review-conv", "title": "Review", "workspace_id": "workspace",
              "framework": "openJiuwen", "skill_id": "code-assistant", "skill_version": "1.0.0",
              "expected_context_revision": context["revision"]})
    assert created.status_code == 200, created.text
    detail = root + "/" + created.json()["conversation"]["conversation_id"]
    first = platform.client.post(detail + "/rounds", headers=platform.fresh_headers("first"),
                                 json={"request_id": "first", "text": "Synthetic task."})
    assert first.status_code == 200, first.text
    receipt = first.json()
    turn_id = receipt["turn_id"]
    assert platform.claim()["turn_id"] == turn_id
    platform.finish(turn_id, outcome="unknown")
    assert platform.client.get(detail).json()["can_send"] is False
    run = "/api/v27/runs/" + receipt["run_id"]
    review = platform.client.get(run + "/outcome-review").json()
    answer = platform.client.post(run + "/outcome-review", headers=platform.fresh_headers("review"),
        json={"request_id": "review", "expected_revision": review["revision"], "expected_segment": 1,
              "expected_state": "open", "reason": "Checked the fixture", "evidence_ref": "fixture",
              "finding": finding, "confirmed_all_effects_checked": True,
              "confirmed_original_worker_stopped": True, "turn_id": turn_id,
              "review_id": review["review"]["review_id"]})
    assert answer.status_code == 200, answer.text
    assert answer.json()["snapshot"]["can_resume"] is False
    before = platform.client.get(detail).json()
    assert before["can_send"] is can_send
    assert before["rounds"][0]["status"] == "unknown"
    replay = platform.client.post(run + "/execute",
                                 headers=platform.fresh_headers(receipt["execution"]["request_id"]),
                                 json=receipt["execution"])
    assert replay.status_code == 200, replay.text
    assert replay.headers["x-turn-id"] == turn_id
    second = platform.client.post(detail + "/rounds", headers=platform.fresh_headers("second"),
                                  json={"request_id": "second", "text": "A new request."})
    assert second.status_code == (200 if can_send else 409), second.text
    if can_send:
        assert second.json()["run_id"] != receipt["run_id"]
        assert second.json()["ordinal"] == 2


def test_stop_conversation_while_waiting_for_approval_then_send_next_round(platform):
    url = "/api/v27/conversations"
    context = platform.run_context()
    created = platform.client.post(url, headers=platform.fresh_headers("conv-stop"), json={
        "request_id": "conv-stop", "title": "Stop conversation", "framework": "openJiuwen",
        "workspace_id": "workspace", "skill_id": "code-assistant", "skill_version": "1.0.0",
        "expected_context_revision": context["revision"],
    })
    assert created.status_code == 200, created.text
    detail = url + "/" + created.json()["conversation"]["conversation_id"]

    def send(key, message):
        return platform.client.post(detail + "/rounds", headers=platform.fresh_headers(key),
                                    json={"request_id": key, "text": message})

    submitted = send("send-stop", "Write x.txt.")
    assert submitted.status_code == 200, submitted.text
    run_id, turn_id = (submitted.json()[key] for key in ("run_id", "turn_id"))
    assert platform.claim()["turn_id"] == turn_id
    platform.event(turn_id, "start-stop", "turn_started",
                   {"turn_id": turn_id, "run_id": run_id, "segment": 1})
    intent = platform.intent(turn_id, "DEC-CHAT-STOP", "file_write",
                             "write_file", {"path": "x.txt", "content": "x"})
    assert intent["gate"] == "ASK"
    path = f"/api/v27/runs/{run_id}"
    state = platform.client.get(path + "/execution-state?segment=1").json()
    cancelled = platform.client.post(path + "/cancel", headers=platform.fresh_headers("stop-chat"),
                                     json={"request_id": "stop-chat", "expected_segment": 1,
                                           "expected_execution_revision": state["revision"], "reason": "Stop this round"})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelling"
    assert send("after-stop", "Continue without tools.").status_code == 409
    approvals = platform.client.get("/api/v27/approvals").json()
    approval = next(row for row in approvals if row["approval_id"] == intent["approval_id"])
    assert (approval["status"], approval["response"], approval["can_respond"]) == ("cancelled", None, False)
    assert platform.finish(turn_id, outcome="cancelled")["status"] == "cancelled"
    item = platform.client.get(detail).json()["rounds"][0]
    assert item["status"] == "cancelled"
    assert [event["type"] for event in item["events"]][-2:] == ["turn_cancel_requested", "turn_failed"]
    assert item["events"][-1]["outcome"] == "cancelled"
    follow_up = send("after-stop", "Continue without tools.")
    assert follow_up.status_code == 200, follow_up.text
    assert follow_up.json()["ordinal"] == 2
    assert not (platform.config.workspaces[0].path / "x.txt").exists()


def test_claim_binds_previous_successful_markdown_only_in_same_conversation(platform):
    url = "/api/v27/conversations"

    def create(key):
        response = platform.client.post(url, headers=platform.fresh_headers(key), json={
            "request_id": key, "title": "Conversation", "framework": "openJiuwen",
            "workspace_id": "workspace", "skill_id": "code-assistant", "skill_version": "1.0.0",
            "expected_context_revision": platform.run_context()["revision"],
        })
        assert response.status_code == 200, response.text
        return url + "/" + response.json()["conversation"]["conversation_id"]

    def send(detail, key, message):
        response = platform.client.post(detail + "/rounds", headers=platform.fresh_headers(key),
                                        json={"request_id": key, "text": message})
        assert response.status_code == 200, response.text
        return response.json()

    detail = create("create-ref")
    first = send(detail, "first-ref", "Create a Markdown note with your own filename.")
    turn = first["turn_id"]
    assert platform.claim()["previous_markdown_path"] is None
    platform.event(turn, "ref-start", "turn_started", {"turn_id": turn, "run_id": first["run_id"], "segment": 1})
    intent = platform.intent(turn, "DEC-REF", "file_write", "write_file",
                             {"path": "picked-by-agent.md", "content": "# Note\nBody"})
    item = platform.client.get("/api/v27/approvals").json()[0]
    approved = platform.client.post(f"/api/v27/approvals/{intent['approval_id']}/respond",
                                    headers=platform.fresh_headers("ref-approve"),
                                    json={"result": "approve", "note": "fixture",
                                          "approved_args_digest": item["args_digest"],
                                          "expected_revision": item["revision"], "request_id": "ref-approve"})
    assert approved.status_code == 200, approved.text
    platform.result("DEC-REF", intent["attempt_id"])
    platform.finish(turn)
    other = send(create("create-other-ref"), "other-ref", "Modify the previous title.")
    claim = platform.claim()
    assert claim["turn_id"] == other["turn_id"] and claim["previous_markdown_path"] is None
    platform.event(other["turn_id"], "other-ref-start", "turn_started",
                   {"turn_id": other["turn_id"], "run_id": other["run_id"], "segment": 1})
    platform.finish(other["turn_id"])
    second = send(detail, "second-ref", "Modify the previous title.")
    claim = platform.claim()
    assert claim["turn_id"] == second["turn_id"]
    assert claim["previous_markdown_path"] == "picked-by-agent.md"
    assert "picked-by-agent.md" not in str(claim["history"])


def test_create_list_and_read_conversations_are_owner_scoped(platform):
    url = "/api/v27/conversations"
    context = platform.run_context()
    body = {"request_id": "conversation-create", "title": "  Working session  ",
            "framework": "openJiuwen", "workspace_id": "workspace",
            "skill_id": "code-assistant", "skill_version": "1.0.0",
            "expected_context_revision": context["revision"]}
    assert platform.client.post(url, json=body).status_code == 403
    headers = platform.fresh_headers(body["request_id"])
    first = platform.client.post(url, json=body, headers=headers)
    assert first.status_code == 200, first.text
    item = first.json()["conversation"]
    assert item["title"] == "Working session"
    assert platform.client.post(url, json=body, headers=headers).json() == first.json()
    assert platform.client.post(url, json={**body, "title": "Changed"}, headers=headers).status_code == 409
    detail = url + "/" + item["conversation_id"]
    assert platform.client.get(detail).json()["rounds"] == []
    assert platform.client.get(url).json()["items"] == [item]
    send = detail + "/rounds"
    first_text = {"request_id": "send-first", "text": "Write a synthetic memo."}
    first_send = platform.client.post(send, json=first_text, headers=platform.fresh_headers("send-first"))
    assert first_send.status_code == 200, first_send.text
    first_round = first_send.json()
    assert platform.client.post(send, json=first_text,
                                headers=platform.fresh_headers("send-first")).json() == first_round
    assert platform.client.post(send, json={**first_text, "text": "Changed"},
                                headers=platform.fresh_headers("send-first")).status_code == 409
    follow_up = {"request_id": "send-second", "text": "Change its title."}
    assert platform.client.post(send, json=follow_up,
                                headers=platform.fresh_headers("send-second")).status_code == 409
    assert platform.claim()["turn_id"] == first_round["turn_id"]
    platform.event(first_round["turn_id"], "started", "turn_started",
                   {"turn_id": first_round["turn_id"], "run_id": first_round["run_id"], "segment": 1})
    platform.event(first_round["turn_id"], "assistant", "assistant_delta",
                   {"turn_id": first_round["turn_id"], "text": "Synthetic memo ready."})
    platform.finish(first_round["turn_id"])
    second = platform.client.post(send, json=follow_up, headers=platform.fresh_headers("send-second"))
    assert second.status_code == 200, second.text
    assert second.json()["run_id"] != first_round["run_id"]
    read_back = platform.client.get(detail).json()
    assert read_back["conversation"]["conversation_id"] == item["conversation_id"]
    assert read_back["can_send"] is False
    rounds = read_back["rounds"]
    assert [(r["ordinal"], r["user_text"]) for r in rounds] == [(1, first_text["text"]), (2, follow_up["text"])]
    assert rounds[0]["execution_request_id"] == first_round["execution"]["request_id"]
    assert [event["type"] for event in rounds[0]["events"]] == [
        "assistant_delta", "turn_completed"]
    assert rounds[0]["events"][0]["text"] == "Synthetic memo ready."
    assert rounds[0]["events_truncated"] is False
    second_claim = platform.claim()
    assert second_claim["turn_id"] == second.json()["turn_id"]
    assert second_claim["history"] == [
        {"role": "user", "content": first_text["text"]},
        {"role": "assistant", "content": "Synthetic memo ready."},
    ]
    platform.finish(second_claim["turn_id"])
    create_user(platform.state.writer, username="other-dev", password="test-password",
                display_name="Other", role="developer")
    with TestClient(platform.app, client=("127.0.0.1", 50000)) as other:
        assert other.get(detail).status_code == 401
        token = other.get("/api/v27/session").json()["csrf_token"]
        assert other.post("/api/v27/session/login", headers={"X-CSRF-Token": token},
                          json={"username": "other-dev", "password": "test-password"}).status_code == 200
        assert other.get(detail).status_code == 404
        assert other.get(url).json()["items"] == []
