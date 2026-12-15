"""Properties that must hold independently of model availability and SDK choice."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from assurance_ledger.adapters.base import AdapterUnavailable, IntentOutcome, TurnResult
from assurance_ledger.adapters.file_turn import ModelTurnError, parse_step
from assurance_ledger.adapters.tools import ToolOutcomeUnknown, ToolViolation, guarded_execute
from assurance_ledger.adapters.workspace_tools import Destinations, WorkspaceExecutor, notice_destination
from assurance_ledger.ledger.canonical import digest_json
from assurance_ledger.gate.engine import evaluate
from assurance_ledger.policy.table import PolicyTable, default_configuration
from assurance_ledger.workers.main import controlled_turn
from assurance_ledger.workers.protocol import CentralError, WorkerHooks
from scripts.b_m2_cases import git


def test_only_operator_bound_destinations_are_registered(tmp_path):
    config = Destinations.from_env({}, tmp_path)
    assert config.tool_names() == ("write_file", "edit_markdown_title", "delete_file", "run_command",
                                   "delegate_task")
    url = "http://127.0.0.1:4311/notices"
    assert "http_request" in Destinations.from_env({"TEMIS_WORKER_NOTICE_URL": url}, tmp_path).tool_names()
    with pytest.raises(AdapterUnavailable):
        notice_destination("http://example.invalid/notices")
    with pytest.raises(AdapterUnavailable):
        notice_destination("https://example.invalid/notices?token=fixture")
    with pytest.raises(AdapterUnavailable):
        Destinations.from_env({"TEMIS_WORKER_GIT_TARGETS": json.dumps({"mirror": str(tmp_path)})}, tmp_path)
    configured = Destinations.from_env({"TEMIS_WORKER_GIT_TARGETS": '{"staging":"https://example.invalid/demo.git"}'}, tmp_path)
    assert configured.git_targets == {"staging": "https://example.invalid/demo.git"}
    for invalid in ('{"alias":"https://example.invalid/a","alias":"https://example.invalid/b"}',
                    '{"mirror":"//example.invalid/share/repo.git"}'):
        with pytest.raises(AdapterUnavailable):
            Destinations.from_env({"TEMIS_WORKER_GIT_TARGETS": invalid}, tmp_path)


def test_lost_notification_receipt_records_unknown_without_another_post(tmp_path):
    root = tmp_path / "workspaces"
    workspace = root / "task"
    workspace.mkdir(parents=True)
    url = "http://127.0.0.1:4331/notices"
    sent = []
    def lose_receipt(request):
        sent.append((request.method, str(request.url)))
        raise httpx.ReadTimeout("receipt lost", request=request)
    transport = httpx.MockTransport(lose_receipt)
    real_client = httpx.Client
    args = {"method": "POST", "url": url, "json": {"message": "fixture"}}
    executor = WorkspaceExecutor(workspace, root, destinations=Destinations(url, {}))
    hooks = SimpleNamespace(guarded_call=AsyncMock(return_value=IntentOutcome("d", "a", "ALLOW", True, args)),
                            report_result=AsyncMock())
    with patch("assurance_ledger.adapters.workspace_tools.httpx.Client",
               side_effect=lambda **kwargs: real_client(transport=transport, **kwargs)):
        with pytest.raises(ToolOutcomeUnknown):
            asyncio.run(guarded_execute(hooks, executor, tool_name="http_request", decision_class="network_write",
                                        args=args, decision_id="d"))
    assert sent == [("POST", url)]
    assert hooks.report_result.await_count == 1
    assert hooks.report_result.await_args.args[:3] == ("d", "a", "UNKNOWN_OUTCOME")


def test_rewrite_must_revalidate_even_when_no_argument_was_removed(tmp_path):
    config = default_configuration()
    rule = next(row for row in config["rules"] if row["decision_class"] == "vcs_publish")
    rule.update(gate="REWRITE", ask_timeout_seconds=None, ask_timeout_policy=None, rewrite={"drop_flags": []})
    policy = PolicyTable("fixture", "", "", "test", True, "", config)
    def decision(force):
        return evaluate(policy, decision_class="vcs_publish", tool_name="git_publish", workspace=tmp_path,
                        args={"operation": "push", "branch": "review", "remote": "mirror", "force": force},
                        allowed_branches=("review",), allowed_remotes=("mirror",))
    assert decision(False).final_gate == "ALLOW"
    assert decision(True).final_gate == "DENY"


@pytest.mark.parametrize("name,values", [
    ("run_command", {"argv": ["python", "some-task.py"]}),
    ("http_request", {"message": "hello", "url": "https://example.invalid"}),
    ("git_publish", {"remote": "mirror", "branch": "review", "force": 1}),
])
def test_model_arguments_do_not_expand_capabilities(name, values):
    function = SimpleNamespace(name=name, arguments=json.dumps(values))
    message = SimpleNamespace(content="", tool_calls=[SimpleNamespace(type="function", id="call_x", function=function)])
    completion = SimpleNamespace(model="fixed", choices=[SimpleNamespace(message=message, finish_reason="tool_calls")])
    with pytest.raises(ModelTurnError):
        parse_step(completion)
    function.name, function.arguments = "http_request", '{"message":"hello"}'
    with pytest.raises(ModelTurnError):
        parse_step(completion, ("run_command",))


def test_worker_rechecks_effective_arguments_at_the_executor(tmp_path):
    root = tmp_path / "workspaces"
    workspace = root / "task"
    workspace.mkdir(parents=True)
    executor = WorkspaceExecutor(workspace, root, destinations=Destinations(None, {}))
    with pytest.raises(ToolViolation):
        executor.execute("run_command", {"argv": ["git", "status"]})
    with pytest.raises(ToolViolation):
        executor.execute("http_request", {"method": "POST", "url": "https://example.invalid", "json": {"message": "x"}})
    with pytest.raises(ToolViolation):
        executor.execute("git_publish", {"remote": "unspecified", "branch": "main", "force": False, "operation": "push"})
    with pytest.raises(ToolViolation):
        executor.execute("write_file", {"path": ".git/config", "content": "fixture"})
    assert list(workspace.iterdir()) == []


def test_publish_uses_the_approved_commit_even_if_source_branch_moves(tmp_path):
    root = tmp_path / "workspaces"
    source = root / "source"
    source.mkdir(parents=True)
    mirror = tmp_path / "mirror.git"
    git(tmp_path, "init", "--bare", "--template=", str(mirror))
    git(source, "init", "--template=", "-b", "review")
    commit = ("-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-m")
    git(source, *commit, "first")
    executor = WorkspaceExecutor(source, root, destinations=Destinations(None, {"mirror": mirror}),
                                 allowed_remotes=("mirror",), allowed_branches=("review",))
    intent = executor.publish_intent("mirror", "review", False)
    git(source, *commit, "second")
    assert git(source, "rev-parse", "HEAD") != intent["source_commit"]
    with pytest.raises(ToolViolation):
        executor.git_publish({**intent, "destination_digest": None})
    assert executor.git_publish(intent)["commit"] == intent["source_commit"]
    assert git(mirror, "rev-parse", "refs/heads/review") == intent["source_commit"]


@pytest.mark.parametrize("after", [None, "different"])
def test_verified_rewrite_without_parameter_change(after):
    args = {"force": False}
    digest = digest_json(args)
    response = {"gate": "REWRITE", "final_gate": "ALLOW", "execute": True, "attempt_id": "a", "decision_id": "d",
                "args_digest": digest, "args_after": after, "args": args}
    hooks = WorkerHooks(SimpleNamespace(intent=AsyncMock(return_value=response)), "turn", "run", 1)
    if after is None:
        assert asyncio.run(hooks.guarded_call("git_publish", args, "vcs_publish", "d")).args_digest == digest
    else:
        with pytest.raises(CentralError):
            asyncio.run(hooks.guarded_call("git_publish", args, "vcs_publish", "d"))


def test_lost_result_ack_retries_only_the_same_result():
    client = SimpleNamespace(result=AsyncMock(side_effect=[httpx.ReadTimeout("response lost"),
                             {"decision_id": "d", "status": "EXEC_FINISHED"}]), intent=AsyncMock())
    hooks = WorkerHooks(client, "turn", "run", 1)
    receipt = asyncio.run(hooks.report_result("d", "a", "EXEC_FINISHED", "done", output={"ok": True}))
    assert receipt["status"] == "EXEC_FINISHED" and client.result.await_count == 2
    first, second = client.result.await_args_list
    assert first == second and first.args[1]["attempt_id"] == "a"
    client.intent.assert_not_called()


def test_cancel_inference_before_intent_and_drain_granted_work():
    async def exercise(granted):
        entered, received = asyncio.Event(), asyncio.Event()
        async def control(turn_id, timeout=5):
            await entered.wait()
            received.set()
            return {"turn_id": turn_id, "cancel_requested": True}
        hooks = WorkerHooks(SimpleNamespace(control=control), "turn", "run", 1)
        async def run_turn(request, hooks):
            hooks.intent_submitted = hooks.execution_granted = granted
            entered.set()
            await received.wait()
            if not granted:
                await asyncio.Future()
            return TurnResult("completed", "actual result")
        adapter = SimpleNamespace(run_turn=run_turn, cancel=AsyncMock())
        result = await controlled_turn(adapter, SimpleNamespace(turn_id="turn"), hooks)
        assert result.outcome == ("completed" if granted else "cancelled")
        assert adapter.cancel.await_count == int(not granted)

    asyncio.run(exercise(False))
    asyncio.run(exercise(True))
