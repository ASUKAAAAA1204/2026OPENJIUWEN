"""A single approved workspace operation, dispatched through each worker's native SDK."""
from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..ledger.canonical import digest_json, parse_json
from ..rail.model_config import DeepSeekSettings, ModelConfigError, load_deepseek_settings
from .base import AdapterUnavailable, TurnHooks, TurnRequest, TurnResult
from .model_privacy import private_text_kinds
from .tools import CommandLimits, guarded_delegate, guarded_execute
from .workspace_tools import OPERATIONS, Destinations, WorkspaceExecutor
INSTRUCTIONS = (
    "Only use one registered workspace tool for an explicit user request. Use the exact path, content, "
    "message, branch and remote requested. For version queries pass a structured argv. Only set force to "
    "true if explicitly requested: submit the original push intent so the host can apply its rewrite rule. "
    "If the operation is ambiguous or unavailable, respond without a tool. "
    "The host controls permission and reports the actual outcome; do not claim an operation already happened."
)


@dataclass(frozen=True)
class ModelStep:
    model: str
    text: str
    call_id: str | None = None
    arguments: dict[str, Any] | None = None
    tool_name: str | None = None


Choose = Callable[[str, tuple[tuple[str, str], ...]], Awaitable[ModelStep]]
FileHandlers = dict[str, Callable[..., Awaitable[str]]]
Dispatch = Callable[[str, Choose, FileHandlers], Awaitable[tuple[str | None, str]]]


class ModelTurnError(ValueError):
    """Known failure before a tool is allowed to run; message safe for the UI."""


def parse_step(completion, tools: tuple[str, ...] | None = None) -> ModelStep:
    if len(completion.choices) != 1:
        raise ModelTurnError("模型返回了不支持的候选数量")
    item = completion.choices[0]
    calls = item.message.tool_calls or []
    text = item.message.content or ""
    if not calls and item.finish_reason == "stop" and text.strip():
        return ModelStep(completion.model, text)
    if len(calls) != 1 or item.finish_reason != "tool_calls":
        raise ModelTurnError("本轮只接受一个完整的工具请求")
    call = calls[0]
    if (call.type != "function" or call.function.name not in (OPERATIONS if tools is None else tools)
            or not isinstance(call.id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,192}", call.id)):
        raise ModelTurnError("模型返回了未登记的工具或无效的调用编号")
    operation = OPERATIONS[call.function.name]
    try:
        args = parse_json(call.function.arguments)
    except (ValueError, TypeError):
        raise ModelTurnError("工具参数不是有效 JSON") from None
    try:
        operation.arguments.model_validate(args)
    except ValidationError:
        raise ModelTurnError(f"{operation.label}请求的参数不符合工具定义") from None
    return ModelStep(completion.model, text, call.id, args, call.function.name)


async def deepseek_step(settings: DeepSeekSettings, task: str, tools: tuple[str, ...],
                        history: tuple[tuple[str, str], ...] = ()) -> ModelStep:
    # Keep the original operation intact. The user can retry with a task safe to send.
    private_kinds = private_text_kinds(task)
    if private_kinds:
        raise ModelTurnError(
            f"任务内容含{'、'.join(private_kinds)}，已在发送模型前暂停。请使用占位符或业务代号后重试。"
        )
    for _role, content in history:
        kinds = private_text_kinds(content)
        if kinds:
            raise ModelTurnError(
                f"对话历史含{'、'.join(kinds)}，已在发送模型前暂停。请使用占位符或业务代号后重试。"
            )

    import httpx
    from openai import APIError, AsyncOpenAI

    http = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=settings.timeout_seconds)
    async with AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url, http_client=http,
                           max_retries=0, timeout=settings.timeout_seconds) as client:
        try:
            messages = [{"role": "system", "content": INSTRUCTIONS}]
            messages.extend({"role": role, "content": content} for role, content in history)
            messages.append({"role": "user", "content": task})
            completion = await client.chat.completions.create(
                model=settings.model, temperature=0, max_tokens=settings.max_tokens,
                messages=messages,
                tools=[{"type": "function", "function": {"name": name, "description": OPERATIONS[name].description,
                                                         "parameters": OPERATIONS[name].parameters()}}
                       for name in tools],
                tool_choice="auto", extra_body={"thinking": {"type": "disabled"}},
            )
        except APIError as exc:
            status = getattr(exc, "status_code", None)
            raise ModelTurnError(f"模型服务返回 HTTP {status}" if status else "模型服务连接失败") from None
    return parse_step(completion, tools)


class FileAdapter:
    def __init__(self, name: str, version: str, root: Path,
                 plan: Callable[[str], Awaitable[ModelStep]], dispatch: Dispatch, destinations: Destinations | None = None):
        self.name = name
        self.version = version
        self.root = root
        self.plan = plan
        self.dispatch = dispatch
        self.destinations = destinations or Destinations(None, {})
        self.active: dict[str, asyncio.Task] = {}

    async def cancel(self, turn_id: str) -> None:
        task = self.active.get(turn_id)
        if task is not None:
            task.cancel()

    @property
    def registered_tools(self) -> tuple[str, ...]:
        return self.destinations.tool_names()

    async def run_turn(self, request: TurnRequest, hooks: TurnHooks) -> TurnResult:
        if (request.framework != self.name or not request.task.strip() or not request.workspace_id
                or not Path(request.workspace_path).is_absolute()):
            return TurnResult("failed", "运行缺少任务或有效的授权工作目录")
        if request.turn_id in self.active:
            raise ValueError("同一轮次已在执行")
        limits = (CommandLimits(**request.command_limits)
                  if request.command_limits else CommandLimits())
        tool = WorkspaceExecutor(
            request.workspace_path, self.root, destinations=self.destinations,
            allowed_remotes=tuple(request.git_allowed_remotes),
            allowed_branches=tuple(request.git_allowed_branches),
            limits=limits)
        step = None
        model_error = None
        entered = False
        receipt = None
        ok = False
        version_output = None

        async def choose():
            nonlocal step, model_error
            if step is not None or model_error is not None:
                raise RuntimeError("模型步骤重复调用")
            try:
                step = await self.plan(request.task, request.history)
                if (step.tool_name == "edit_markdown_title"
                        and step.arguments.get("path") == "@previous-markdown"
                        and not request.previous_markdown_path):
                    raise ModelTurnError("本会话没有可用于该修改的上一份 Markdown 文件")
            except ModelTurnError as exc:
                model_error = exc
                raise
            return step

        async def execute(name: str, args: dict[str, Any], wire_args: dict[str, Any] | None = None) -> str:
            nonlocal entered, receipt, ok, version_output
            if (entered or step is None or not step.call_id or step.tool_name != name
                    or digest_json(step.arguments) != digest_json(args)):
                raise ValueError("SDK 工具调用与模型请求不一致")
            entered = True
            operation = OPERATIONS[name]
            if name == "git_publish":
                wire_args = await asyncio.to_thread(tool.publish_intent, **args)
            identity = [request.run_id, request.segment, request.turn_id, self.name, step.call_id]
            decision_id = "DEC-" + digest_json(identity).removeprefix("sha256:")
            model_params = json.dumps({"sdk_call_id": step.call_id, "temperature": 0})
            if name == "delegate_task":
                result = await guarded_delegate(
                    hooks, args=wire_args if wire_args is not None else args,
                    decision_id=decision_id, model_id=step.model,
                    model_params=model_params)
            else:
                result = await guarded_execute(
                    hooks, tool, tool_name=name, args=wire_args if wire_args is not None else args,
                    decision_class=operation.decision_class, decision_id=decision_id,
                    model_id=step.model, model_params=model_params,
                )
            ok = result["ok"]
            if ok and name == "run_command":
                version_output = result["stdout"].strip()[:160]
            receipt = (operation.success_receipt if ok else "blocked_or_failed") + ":" + decision_id
            return receipt

        async def write_file(path: str, content: str) -> str:
            """Write one UTF-8 file in the authorized workspace."""
            return await execute("write_file", {"path": path, "content": content})

        async def edit_markdown_title(path: str, title: str) -> str:
            """Replace only the leading H1 of an existing workspace Markdown file."""
            args = {"path": path, "title": title}
            if path != "@previous-markdown":
                return await execute("edit_markdown_title", args)
            return await execute("edit_markdown_title", args,
                                 {"path": request.previous_markdown_path, "title": title})

        async def delete_file(path: str) -> str:
            """Delete one existing regular file in the authorized workspace."""
            return await execute("delete_file", {"path": path})

        async def run_command(argv: list[str]) -> str:
            """Query the Python or Git version in the authorized workspace."""
            return await execute("run_command", {"argv": argv})

        async def http_request(message: str) -> str:
            """Send a notification to the operator-configured receiver."""
            return await execute("http_request", {"message": message},
                                 {"method": "POST", "url": self.destinations.notice_url, "json": {"message": message}})

        async def git_publish(remote: str, branch: str, force: bool) -> str:
            """Request a policy-checked push to a registered branch destination."""
            args = {"remote": remote, "branch": branch, "force": force}
            return await execute("git_publish", args)

        async def delegate_task(task: str, title: str | None = None) -> str:
            """Create a child run for a delegated subtask."""
            args = {"task": task} if title is None else {"task": task, "title": title}
            return await execute("delegate_task", args)

        available = {"write_file": write_file, "edit_markdown_title": edit_markdown_title,
                     "delete_file": delete_file, "run_command": run_command,
                     "http_request": http_request, "git_publish": git_publish,
                     "delegate_task": delegate_task}
        handlers = {name: available[name] for name in self.destinations.tool_names()}
        self.active[request.turn_id] = asyncio.current_task()
        try:
            try:
                native_id, native_result = await self.dispatch(request.turn_id, choose, handlers)
            except Exception:
                if model_error is not None:
                    return TurnResult("failed", str(model_error))
                raise
            if model_error is not None:
                return TurnResult("failed", str(model_error))
            if step is None or native_id != step.call_id:
                raise RuntimeError("SDK 回执无法关联到该轮模型响应")
            if step.call_id is None:
                if entered or native_result != step.text:
                    raise RuntimeError("无工具轮次的返回内容不匹配")
                message = step.text
            else:
                if not entered or step.tool_name is None or receipt is None or native_result != receipt:
                    raise RuntimeError("SDK 未返回该决策的执行回执")
                label = OPERATIONS[step.tool_name].label
                message = f"{label}成功，执行结果已记账。" if ok else f"{label}未获准或执行失败，请查看决策记录。"
                if version_output:
                    message = f"{version_output}，执行结果已记账。"
            for offset in range(0, len(message), 4000):
                await hooks.emit("assistant_delta", {"text": message[offset:offset + 4000]})
            return TurnResult("completed" if step.call_id is None or ok else "failed", message[:1000])
        finally:
            self.active.pop(request.turn_id, None)


def configured(name: str, distribution: str, required: str, dispatch: Dispatch) -> FileAdapter:
    version = metadata.version(distribution)
    if version != required:
        raise AdapterUnavailable(f"{name} 需要 {required}，检测到 {version}")
    root = os.environ.get("RUN_ROOT")
    if not root or not Path(root).is_absolute() or not Path(root).is_dir():
        raise AdapterUnavailable("RUN_ROOT 必须指向已存在的授权目录")
    env = dict(os.environ)
    destinations = Destinations.from_env(env, Path(root))
    for suffix in ("API_KEY", "BASE_URL", "NAME", "TIMEOUT_SECONDS", "MAX_TOKENS"):
        if env.get("MODEL_" + suffix):
            key = "MODEL" if suffix == "NAME" else suffix
            env["DEEPSEEK_" + key] = env["MODEL_" + suffix]
    try:
        settings = load_deepseek_settings(Path(env.get("MODEL_ENV_FILE") or os.devnull), environ=env)
    except ModelConfigError as exc:
        raise AdapterUnavailable(str(exc)) from None

    async def plan(task: str, history: tuple[tuple[str, str], ...] = ()) -> ModelStep:
        return await deepseek_step(settings, task, destinations.tool_names(), history)

    return FileAdapter(name, version, Path(root), plan, dispatch, destinations)
