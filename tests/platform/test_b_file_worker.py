"""Regression checks for binding real SDK calls to one central execution permission."""
from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from assurance_ledger.adapters.base import Denied, IntentOutcome, TurnRequest
from assurance_ledger.adapters.file_turn import FileAdapter, ModelStep, ModelTurnError, deepseek_step, parse_step
from assurance_ledger.ledger.canonical import digest_json
from assurance_ledger.rail.model_config import DeepSeekSettings
from assurance_ledger.workers.protocol import CentralError, WorkerHooks


def test_model_requires_exactly_one_registered_file_call():
    action = SimpleNamespace(type="function", id="call_x", function=SimpleNamespace(
        name="write_file", arguments='{"path":"memo.txt","content":"ok"}'))
    message = SimpleNamespace(content=None, tool_calls=[action])
    choice = SimpleNamespace(message=message, finish_reason="tool_calls")
    reply = SimpleNamespace(choices=[choice], model="fixture")
    assert parse_step(reply).arguments == {"path": "memo.txt", "content": "ok"}
    message.tool_calls.append(action)
    with pytest.raises(ModelTurnError):
        parse_step(reply)
    message.tool_calls.pop()
    action.function.arguments = '{"path":"one","path":"two","content":"ok"}'
    with pytest.raises(ModelTurnError):
        parse_step(reply)


@pytest.mark.parametrize(("tool", "arguments", "valid"), [
    ("delete_file", {"path": "memo.txt"}, True),
    ("delete_file", {"path": "memo.txt", "content": ""}, False),
    ("delete_file", {"path": "   "}, False),
    ("delete_file", {"path": ["memo.txt"]}, False),
    ("write_file", {"path": "memo.txt"}, False),
    ("other_tool", {"path": "memo.txt"}, False),
])
def test_model_binds_the_operation_to_its_own_schema(tool, arguments, valid):
    action = SimpleNamespace(type="function", id="call_x",
                             function=SimpleNamespace(name=tool, arguments=json.dumps(arguments)))
    choice = SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[action]), finish_reason="tool_calls")
    reply = SimpleNamespace(choices=[choice], model="fixture")
    if valid:
        assert parse_step(reply) == ModelStep("fixture", "", "call_x", arguments, tool)
    else:
        with pytest.raises(ModelTurnError):
            parse_step(reply)


def file_request(tmp_path):
    return TurnRequest("turn", "run", 1, "Delete memo.txt", "test", "workspace", str(tmp_path), "skill", "1")


@pytest.mark.parametrize(("value", "kind"), [
    ("privacy.fixture@example.invalid", "邮箱"),
    ("邮箱：ｑａ＠ｅｘａｍｐｌｅ．ｉｎｖａｌｉｄ", "邮箱"),
    ("+86 19900000000", "手机号"),
    ("sk-" + "X" * 24, "访问凭据"),
    ("github_pat_" + "X" * 28, "访问凭据"),
    ("Bearer " + "X" * 24, "访问凭据"),
])
def test_private_task_stops_before_model_client_or_tool(tmp_path, monkeypatch, value, kind):
    model_client = Mock(side_effect=AssertionError("model client must not be constructed"))
    http_client = Mock(side_effect=AssertionError("HTTP client must not be constructed"))
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(APIError=RuntimeError, AsyncOpenAI=model_client))
    monkeypatch.setattr("httpx.AsyncClient", http_client)

    async def plan(task, history=()):
        return await deepseek_step(DeepSeekSettings("test-only"), task, ("write_file",), history)

    async def dispatch(turn_id, choose, handlers):
        await choose()
        pytest.fail("a private task must stop before selecting a tool")

    hooks = SimpleNamespace(guarded_call=AsyncMock())
    adapter = FileAdapter("test", "1", tmp_path, plan, dispatch)
    request = replace(file_request(tmp_path), task="将以下内容写入 memo.txt：" + value)
    result = asyncio.run(adapter.run_turn(request, hooks))

    assert result.outcome == "failed" and kind in result.message
    assert "占位符" in result.message and value not in result.message
    assert not (tmp_path / "memo.txt").exists()
    model_client.assert_not_called()
    http_client.assert_not_called()
    hooks.guarded_call.assert_not_called()


def test_private_history_stops_before_model_client(tmp_path, monkeypatch):
    model_client = Mock(side_effect=AssertionError("model client must not be constructed"))
    http_client = Mock(side_effect=AssertionError("HTTP client must not be constructed"))
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(APIError=RuntimeError, AsyncOpenAI=model_client))
    monkeypatch.setattr("httpx.AsyncClient", http_client)

    async def plan(task, history=()):
        return await deepseek_step(DeepSeekSettings("test-only"), task, ("write_file",), history)

    async def dispatch(turn_id, choose, handlers):
        await choose()
        pytest.fail("private history must stop before selecting a tool")

    hooks = SimpleNamespace(guarded_call=AsyncMock())
    adapter = FileAdapter("test", "1", tmp_path, plan, dispatch)
    request = replace(file_request(tmp_path), task="继续刚才的任务",
                      history=(("user", "联系人邮箱：privacy.fixture@example.invalid"),))
    result = asyncio.run(adapter.run_turn(request, hooks))

    assert result.outcome == "failed" and "对话历史含邮箱" in result.message
    assert "privacy.fixture@example.invalid" not in result.message
    model_client.assert_not_called()
    http_client.assert_not_called()
    hooks.guarded_call.assert_not_called()


def test_history_is_sent_before_the_current_task(monkeypatch):
    action = SimpleNamespace(type="function", id="call_test", function=SimpleNamespace(
        name="write_file", arguments='{"path":"memo.txt","content":"R272"}'))
    message = SimpleNamespace(content=None, tool_calls=[action])
    completion = SimpleNamespace(model="fixture", choices=[SimpleNamespace(message=message, finish_reason="tool_calls")])
    create = AsyncMock(return_value=completion)
    client = MagicMock()
    client.__aenter__.return_value = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setitem(sys.modules, "openai",
                        SimpleNamespace(APIError=RuntimeError, AsyncOpenAI=Mock(return_value=client)))
    monkeypatch.setattr("httpx.AsyncClient", Mock())
    task = "把刚才的标记改到 memo.txt。"
    history = (("user", "记住标记 R272"), ("assistant", "已记住 R272"))

    asyncio.run(deepseek_step(DeepSeekSettings("test-only"), task, ("write_file",), history))

    sent = create.await_args.kwargs
    assert sent["messages"][1:] == [
        {"role": "user", "content": "记住标记 R272"},
        {"role": "assistant", "content": "已记住 R272"},
        {"role": "user", "content": task},
    ]
    assert sent["messages"][0]["role"] == "system"


def test_ordinary_task_keeps_exact_model_input_and_tool_schema(monkeypatch):
    action = SimpleNamespace(type="function", id="call_test", function=SimpleNamespace(
        name="write_file", arguments='{"path":"memo.txt","content":"R272"}'))
    message = SimpleNamespace(content=None, tool_calls=[action])
    completion = SimpleNamespace(model="fixture", choices=[SimpleNamespace(message=message, finish_reason="tool_calls")])
    create = AsyncMock(return_value=completion)
    client = MagicMock()
    client.__aenter__.return_value = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setitem(sys.modules, "openai",
                        SimpleNamespace(APIError=RuntimeError, AsyncOpenAI=Mock(return_value=client)))
    monkeypatch.setattr("httpx.AsyncClient", Mock())
    task = "把 R272 和编号 ORDER-19900000000 写进 memo.txt，注明邮箱占位符。"

    step = asyncio.run(deepseek_step(DeepSeekSettings("test-only"), task, ("write_file",)))

    assert step == ModelStep("fixture", "", "call_test", {"path": "memo.txt", "content": "R272"}, "write_file")
    sent = create.await_args.kwargs
    assert sent["messages"][-1] == {"role": "user", "content": task}
    tool, = sent["tools"]
    assert tool["function"]["name"] == "write_file"
    assert set(tool["function"]["parameters"]["properties"]) == {"path", "content"}
    assert sent["tool_choice"] == "auto"


@pytest.mark.parametrize("mismatch", ["tool", "path"])
def test_sdk_cannot_substitute_the_model_operation_or_path(tmp_path, mismatch):
    target = tmp_path / "memo.txt"
    target.write_bytes(b"original")
    step = ModelStep("fixture", "", "call_x", {"path": target.name}, "delete_file")

    async def dispatch(turn_id, choose, handlers):
        await choose()
        if mismatch == "tool":
            await handlers["write_file"](target.name, "")
        else:
            await handlers["delete_file"]("other.txt")

    hooks = SimpleNamespace(guarded_call=AsyncMock())
    adapter = FileAdapter("test", "1", tmp_path, AsyncMock(return_value=step), dispatch)
    with pytest.raises(ValueError, match="不一致"):
        asyncio.run(adapter.run_turn(file_request(tmp_path), hooks))
    hooks.guarded_call.assert_not_called()
    assert target.read_bytes() == b"original"


def test_approved_missing_file_records_failed_execution(tmp_path):
    args = {"path": "memo.txt"}
    step = ModelStep("fixture", "", "call_x", args, "delete_file")

    async def dispatch(turn_id, choose, handlers):
        selected = await choose()
        return selected.call_id, await handlers[selected.tool_name](**selected.arguments)

    async def approve(name, arguments, decision_class, decision_id):
        assert (name, arguments, decision_class) == ("delete_file", args, "file_delete")
        return IntentOutcome(decision_id, "attempt", "ASK", True, arguments, args_digest=digest_json(arguments))

    hooks = SimpleNamespace(guarded_call=approve, report_result=AsyncMock(), emit=AsyncMock())
    adapter = FileAdapter("test", "1", tmp_path, AsyncMock(return_value=step), dispatch)
    result = asyncio.run(adapter.run_turn(file_request(tmp_path), hooks))
    assert result.outcome == "failed" and "删除" in result.message
    hooks.report_result.assert_awaited_once()
    assert hooks.report_result.await_args.args[1:3] == ("attempt", "EXEC_FAILED")
    assert not (tmp_path / "memo.txt").exists()


def test_ask_continues_after_an_empty_poll_and_binds_the_approved_arguments():
    args = {"path": "memo.txt", "content": "hello"}
    digest = digest_json(args)
    intent = {"gate": "ASK", "decision_id": "d", "attempt_id": "a", "args_digest": digest, "approval_id": "p"}
    item = {"approval_id": "p", "decision_id": "d", "run_id": "r", "args_digest": digest}
    pending = {"status": "pending", "decision_id": "d", "args_digest": digest, "approval": item, "execute": False}
    approved = {**pending, "status": "approved", "execute": True,
                "approval": {**item, "response": {"approve_result": "approve", "approved_args_digest": digest}}}
    client = SimpleNamespace(intent=AsyncMock(return_value=intent),
                             wait_approval=AsyncMock(side_effect=[pending, approved]))
    hooks = WorkerHooks(client, "turn", "r", 1)
    outcome = asyncio.run(hooks.guarded_call("write_file", args, "file_write", decision_id="d"))
    assert (outcome.execute, outcome.args, outcome.attempt_id, client.wait_approval.await_count) == (True, args, "a", 2)
    client.wait_approval = AsyncMock(return_value={**approved, "approval": {**approved["approval"], "run_id": "other"}})
    with pytest.raises(CentralError, match="审批回执"):
        asyncio.run(hooks.guarded_call("write_file", args, "file_write", decision_id="d"))


def test_rewrite_uses_verified_effective_arguments_and_replay_does_not_execute():
    args, after = {"path": "before"}, {"path": "after"}
    response = {"gate": "REWRITE", "final_gate": "ALLOW", "execute": True, "attempt_id": "a",
                "decision_id": "d", "args_digest": digest_json(args), "args_after": digest_json(after), "args": after}
    client = SimpleNamespace(intent=AsyncMock(return_value=response))
    hooks = WorkerHooks(client, "turn", "r", 1)
    call = lambda: asyncio.run(hooks.guarded_call("write_file", args, "file_write", decision_id="d"))
    assert call().args == after
    response["args"] = args
    with pytest.raises(CentralError, match="改写参数"):
        call()
    response["replayed"] = True
    with pytest.raises(Denied, match="已有决策"):
        call()


def test_repeating_a_persisted_intent_only_returns_a_receipt(platform):
    run = platform.create_run("b-intent-once")
    turn_id, _ = platform.begin(run["snapshot"]["run"]["id"])
    args = (turn_id, "DEC-ONCE", "final_claim", "final_claim", {"claim": "synthetic"})
    first = platform.intent(*args)
    retry = platform.intent(*args)
    assert first["execute"] and not first["replayed"]
    assert retry["replayed"] and not retry["execute"]
    assert retry["attempt_id"] == first["attempt_id"]


def test_repeating_pending_approval_keeps_one_request(platform):
    run_id = platform.create_run("b-pending-once")["snapshot"]["run"]["id"]
    turn_id, _ = platform.begin(run_id)
    call = (turn_id, "DEC-PENDING", "file_write", "write_file", {"path": "memo", "content": "ok"})
    initial = platform.intent(*call)
    again = platform.intent(*call)
    assert not initial["execute"] and not again["execute"] and again["replayed"]
    assert initial["approval_id"] == again["approval_id"]
    assert len(platform.client.get("/api/v27/approvals").json()) == 1


def test_markdown_title_edit_enters_central_file_write_approval(platform):
    run_id = platform.create_run("title-approval")["snapshot"]["run"]["id"]
    turn_id, _ = platform.begin(run_id)
    attempt = platform.intent(turn_id, "DEC-TITLE", "file_write", "edit_markdown_title",
                              {"path": "memo.md", "title": "New title"})
    assert attempt["approval_id"]
    assert attempt["execute"] is False
    approvals = platform.client.get("/api/v27/approvals").json()
    assert len(approvals) == 1
    assert approvals[0]["tool_name"] == "edit_markdown_title"


@pytest.mark.parametrize("permit", [True, False])
def test_relative_title_edit_resolves_before_gate_and_preserves_body(tmp_path, permit):
    path = tmp_path / "agent-choice.md"
    original = b"# Old\r\nsecret body\r\n"
    path.write_bytes(original)
    plan = AsyncMock(return_value=ModelStep("fixture", "", "call_x",
        {"path": "@previous-markdown", "title": "New"}, "edit_markdown_title"))

    async def dispatch(turn_id, choose, handlers):
        selected = await choose()
        return selected.call_id, await handlers[selected.tool_name](**selected.arguments)

    async def authorize(name, args, decision_class, decision_id):
        assert (name, args, decision_class) == (
            "edit_markdown_title", {"path": path.name, "title": "New"}, "file_write")
        assert path.read_bytes() == original
        if not permit:
            raise Denied("not approved", decision_id)
        return IntentOutcome(decision_id, "attempt", "ASK", True, args)

    hooks = SimpleNamespace(guarded_call=authorize, report_result=AsyncMock(), emit=AsyncMock())
    adapter = FileAdapter("test", "1", tmp_path, plan, dispatch)
    request = replace(file_request(tmp_path), task="Rename the previous title.", previous_markdown_path=path.name)
    result = asyncio.run(adapter.run_turn(request, hooks))
    plan.assert_awaited_once_with(request.task, ())
    assert path.read_bytes() == (b"# New\r\nsecret body\r\n" if permit else original)
    assert result.outcome == ("completed" if permit else "failed")
    if permit:
        assert hooks.report_result.await_args.args[2] == "EXEC_FINISHED"
        assert "secret body" not in str(hooks.report_result.await_args.kwargs)
    else:
        hooks.report_result.assert_not_called()
