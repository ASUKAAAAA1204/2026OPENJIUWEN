"""父子委派：运行关联、深度上限 3 条委派边、关闭父运行后拒绝委派"""
from __future__ import annotations

import json

from assurance_ledger.ledger.writer import read_connection
from assurance_ledger.policy.table import PolicyTable, default_configuration


def _create(platform, task_id: str, parent: str | None = None):
    context = platform.run_context()
    body = {
        "task_id": task_id, "title": f"Task {task_id}",
        "workspace_id": "workspace", "framework": "openJiuwen",
        "skill_id": "code-assistant", "skill_version": "1.0.0",
        "expected_context_revision": context["revision"],
        "request_id": f"create-{task_id}", "parent_run_id": parent,
    }
    return platform.client.post("/api/v27/runs/create", json=body,
                                headers=platform.fresh_headers(body["request_id"]))


def test_parent_child_links_and_gate_sees_the_same_depth(platform):
    parent = platform.create_run("delegation-root")[
        "snapshot"]["run"]["id"]
    child = _create(platform, "delegation-child", parent)
    assert child.status_code == 200, child.text
    child_run = child.json()["snapshot"]["run"]
    assert child_run["parent_run_id"] == parent
    listed = platform.client.get("/api/v27/runs").json()["items"]
    by_id = {item["id"]: item for item in listed}
    assert by_id[child_run["id"]]["parent_run_id"] == parent
    assert by_id[parent]["child_run_ids"] == [child_run["id"]]
    audit = platform.client.get(
        f"/api/v27/runs/{child_run['id']}/audit").json()
    assert audit["parent_run_id"] == parent

    # 子运行的 delegate 意图仍受 Gate 深度限制：第 4 层运行再委派转 DENY
    current = child_run["id"]
    for index in range(2):
        response = _create(platform, f"delegation-level-{index}", current)
        assert response.status_code == 200, response.text
        current = response.json()["snapshot"]["run"]["id"]
    turn_id, _ = platform.begin(current, "exec-deep")
    intent = platform.intent(turn_id, "DEC-DEEP", "delegate", "delegate_task",
                             {"task": "更深一层"})
    assert intent["gate"] == "DENY"
    assert "委派深度超过 3" in intent["gate_reason"]
    # 第 4 条委派边不能再通过运行创建
    too_deep = _create(platform, "delegation-too-deep", current)
    assert too_deep.status_code == 422
    assert too_deep.json()["error"]["code"] == "CONDITION_FAILED"


def test_unknown_or_closed_parent_rejects_delegation(platform):
    unknown = _create(platform, "delegation-unknown", "RUN-DOES-NOT-EXIST")
    assert unknown.status_code == 422
    closed_parent = platform.create_run("delegation-closed")[
        "snapshot"]["run"]["id"]
    platform.close(closed_parent)
    closed = _create(platform, "delegation-child-closed", closed_parent)
    assert closed.status_code == 422
    assert "父运行已关闭" in closed.json()["error"]["message"]


def test_same_task_with_different_parent_conflicts(platform):
    parent = platform.create_run("delegation-a")["snapshot"]["run"]["id"]
    other = platform.create_run("delegation-b")["snapshot"]["run"]["id"]
    assert _create(platform, "delegation-repeat", parent).status_code == 200
    context = platform.run_context()
    body = {
        "task_id": "delegation-repeat", "title": "Task delegation-repeat",
        "workspace_id": "workspace", "framework": "openJiuwen",
        "skill_id": "code-assistant", "skill_version": "1.0.0",
        "expected_context_revision": context["revision"],
        "request_id": "create-delegation-repeat-2", "parent_run_id": other,
    }
    conflict = platform.client.post(
        "/api/v27/runs/create", json=body,
        headers=platform.fresh_headers(body["request_id"]))
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "TURN_CONFLICT"


def _child(platform, parent_run_id: str, decision_id: str, *,
           title: str = "子任务", key: str | None = None,
           token: str | None = None, extra: dict | None = None):
    key = key or f"delegate-{decision_id}"
    body = {"request_id": key, "parent_run_id": parent_run_id,
            "parent_decision_id": decision_id, "title": title}
    body.update(extra or {})
    response = platform.client.post(
        "/internal/v1/runs/child", json=body,
        headers={"X-Worker-Token": token or platform.worker_token})
    return response


def _delegate_ready(platform, task_id: str):
    run_id = platform.create_run(task_id)["snapshot"]["run"]["id"]
    turn_id, _ = platform.begin(run_id, f"exec-{task_id}")
    decision_id = f"DEC-{task_id}"
    intent = platform.intent(turn_id, decision_id, "delegate",
                             "delegate_task", {"task": "子任务"})
    assert intent["gate"] == "ALLOW"
    return run_id, turn_id, decision_id


def test_worker_child_run_is_idempotent_and_linked(platform):
    run_id, turn_id, decision_id = _delegate_ready(platform, "worker-child")
    first = _child(platform, run_id, decision_id)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["created"] is True and body["parent_run_id"] == run_id
    assert body["parent_decision_id"] == decision_id and body["depth"] == 2
    child_id = body["child_run_id"]

    repeated = _child(platform, run_id, decision_id)
    assert repeated.status_code == 200
    assert repeated.json()["created"] is False
    assert repeated.json()["child_run_id"] == child_id

    changed = _child(platform, run_id, decision_id, title="另一个标题")
    assert changed.status_code == 409

    sibling = _child(platform, run_id, decision_id, key="delegate-second")
    assert sibling.status_code == 409

    listed = platform.client.get("/api/v27/runs").json()["items"]
    by_id = {item["id"]: item for item in listed}
    assert by_id[run_id]["child_run_ids"] == [child_id]
    assert by_id[child_id]["parent_run_id"] == run_id
    audit = platform.client.get(f"/api/v27/runs/{run_id}/audit").json()
    assert audit["child_run_ids"] == [child_id]
    # 委派只创建运行，不自动执行子运行
    child = platform.client.get(f"/api/v27/runs/{child_id}/lifecycle").json()
    assert child["run"]["segment"] == 1 and child["run"]["state"] == "open"


def test_worker_child_run_rejects_other_worker(platform):
    run_id, turn_id, decision_id = _delegate_ready(platform, "worker-other")
    register = platform.client.post(
        "/internal/v1/workers/register",
        json={"framework": "openJiuwen", "version": "0.1.20.post1",
              "pid": 2, "capabilities": {}},
        headers={"X-Worker-Bootstrap-Token":
                 platform.config.security.worker_bootstrap_token})
    assert register.status_code == 200, register.text
    response = _child(platform, run_id, decision_id,
                      token=register.json()["token"])
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_worker_child_run_rejects_closed_parent_and_wrong_class(platform):
    run_id, turn_id, decision_id = _delegate_ready(platform, "worker-closed")
    platform.finish(turn_id)
    platform.close(run_id)
    closed = _child(platform, run_id, decision_id)
    assert closed.status_code == 422
    assert "父运行已关闭" in closed.json()["error"]["message"]

    other_run, other_turn, _ = _delegate_ready(platform, "worker-class")
    intent = platform.intent(other_turn, "DEC-NOT-DELEGATE", "final_claim",
                             "final_claim", {"claim": "完成"})
    assert intent["gate"] == "ALLOW"
    wrong = _child(platform, other_run, "DEC-NOT-DELEGATE")
    assert wrong.status_code == 422
    assert "不是 delegate" in wrong.json()["error"]["message"]


def _activate_delegate_gate(platform, gate: str, version: str) -> None:
    configuration = default_configuration()
    for rule in configuration["rules"]:
        if rule["decision_class"] == "delegate":
            rule["gate"] = gate
            if gate == "ASK":
                rule["ask_timeout_seconds"] = 30
                rule["ask_timeout_policy"] = "DENY"
    policy = PolicyTable(version=version, description=f"委派 {gate}",
                         published_at="2026-12-03T00:00:00Z",
                         published_by="SYSTEM", eligible=True, reason="测试",
                         configuration=configuration)
    platform.state.writer.call(lambda db: db.execute(
        "INSERT INTO policy_versions(version,content_hash,description,published_at,"
        "published_by,eligible,reason,configuration) VALUES(?,?,?,?,?,?,?,?)",
        (policy.version, policy.content_hash, policy.description,
         policy.published_at, policy.published_by, 1, policy.reason,
         json.dumps(policy.configuration, ensure_ascii=False, sort_keys=True))))
    catalog = platform.client.get("/api/v27/policies").json()
    key = f"activate-{version}"
    activated = platform.client.post(
        "/api/v27/policies/activate",
        json={"request_id": key, "expected_revision": catalog["revision"],
              "expected_active_version": catalog["active"]["version"],
              "expected_active_hash": catalog["active"]["content_hash"],
              "target_version": policy.version,
              "target_hash": policy.content_hash, "reason": "测试"},
        headers=platform.fresh_headers(key))
    assert activated.status_code == 200, activated.text


def _answer(platform, approval_id: str, result: str, key: str) -> None:
    items = platform.client.get("/api/v27/approvals").json()
    item = next(entry for entry in items
                if entry["approval_id"] == approval_id)
    response = platform.client.post(
        f"/api/v27/approvals/{approval_id}/respond",
        json={"result": result, "note": "测试",
              "approved_args_digest": item["args_digest"],
              "expected_revision": item["revision"], "request_id": key},
        headers=platform.fresh_headers(key))
    assert response.status_code == 200, response.text


def test_worker_child_run_requires_released_delegate_decision(platform):
    _activate_delegate_gate(platform, "DENY", "policy-deny-delegate")
    run_id = platform.create_run("worker-denied")["snapshot"]["run"]["id"]
    turn_id, _ = platform.begin(run_id, "exec-worker-denied")
    intent = platform.intent(turn_id, "DEC-DENIED", "delegate",
                             "delegate_task", {"task": "子任务"})
    assert intent["gate"] == "DENY"
    response = _child(platform, run_id, "DEC-DENIED")
    assert response.status_code == 422
    assert "未放行" in response.json()["error"]["message"]


def test_worker_child_run_accepts_approved_ask_decision(platform):
    _activate_delegate_gate(platform, "ASK", "policy-ask-delegate")

    rejected_run = platform.create_run("worker-ask-reject")[
        "snapshot"]["run"]["id"]
    rejected_turn, _ = platform.begin(rejected_run, "exec-worker-ask-reject")
    rejected = platform.intent(rejected_turn, "DEC-ASK-REJECT", "delegate",
                               "delegate_task", {"task": "子任务"})
    assert rejected["gate"] == "ASK"
    assert _child(platform, rejected_run, "DEC-ASK-REJECT").status_code == 422
    _answer(platform, rejected["approval_id"], "reject", "reject-ask")
    rejected_after = _child(platform, rejected_run, "DEC-ASK-REJECT")
    assert rejected_after.status_code == 422

    approved_run = platform.create_run("worker-ask-approve")[
        "snapshot"]["run"]["id"]
    approved_turn, _ = platform.begin(approved_run, "exec-worker-ask-approve")
    approved = platform.intent(approved_turn, "DEC-ASK-APPROVE", "delegate",
                               "delegate_task", {"task": "子任务"})
    assert approved["gate"] == "ASK"
    _answer(platform, approved["approval_id"], "approve", "approve-ask")
    created = _child(platform, approved_run, "DEC-ASK-APPROVE")
    assert created.status_code == 200, created.text
    assert created.json()["created"] is True


def test_worker_child_run_depth_boundary(platform):
    root = platform.create_run("worker-depth-root")["snapshot"]["run"]["id"]
    current = root
    for index in range(2):
        response = _create(platform, f"worker-depth-{index}", current)
        assert response.status_code == 200, response.text
        current = response.json()["snapshot"]["run"]["id"]
    # 第 3 层父运行的委派放行，子运行成为第 4 层
    turn_id, _ = platform.begin(current, "exec-worker-depth-ok")
    intent = platform.intent(turn_id, "DEC-DEPTH-OK", "delegate",
                             "delegate_task", {"task": "第 4 层"})
    assert intent["gate"] == "ALLOW"
    allowed = _child(platform, current, "DEC-DEPTH-OK")
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["depth"] == 4

    deeper = _create(platform, "worker-depth-4", current)
    assert deeper.status_code == 200, deeper.text
    deep_run = deeper.json()["snapshot"]["run"]["id"]
    deep_turn_id, _ = platform.begin(deep_run, "exec-worker-depth-deep")
    deep = platform.intent(deep_turn_id, "DEC-DEPTH-DEEP", "delegate",
                           "delegate_task", {"task": "更深"})
    assert deep["gate"] == "DENY"
    rejected = _child(platform, deep_run, "DEC-DEPTH-DEEP")
    assert rejected.status_code == 422


def test_worker_child_run_can_override_identity(platform):
    run_id, turn_id, decision_id = _delegate_ready(platform, "worker-override")
    overridden = _child(
        platform, run_id, decision_id,
        extra={"workspace_id": "workspace", "framework": "LangGraph",
               "skill_id": "code-assistant", "skill_version": "1.0.0"})
    assert overridden.status_code == 200, overridden.text
    child_id = overridden.json()["child_run_id"]
    snapshot = platform.client.get(
        f"/api/v27/runs/{child_id}/lifecycle").json()
    assert snapshot["run"]["framework"] == "LangGraph"
    with read_connection(platform.config.database) as db:
        row = db.execute(
            "SELECT detail FROM audit_log WHERE action='run.delegate.create' "
            "AND target_id=?", (child_id,)).fetchone()
    assert json.loads(row["detail"])["cross_framework"] is True

    bad_run, bad_turn, bad_decision = _delegate_ready(
        platform, "worker-override-bad")
    unauthorized = _child(platform, bad_run, bad_decision,
                          extra={"workspace_id": "missing"})
    assert unauthorized.status_code == 422
    assert "未授权" in unauthorized.json()["error"]["message"]
