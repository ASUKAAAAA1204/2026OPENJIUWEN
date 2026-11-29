"""One model turn with registered workspace file tools, shared by the three SDK workers."""
from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

from ..ledger.canonical import digest_json, parse_json
from ..rail.model_config import DeepSeekSettings, ModelConfigError, load_deepseek_settings
from .base import AdapterUnavailable, TurnHooks, TurnRequest, TurnResult
from .tools import CommandLimits, ToolExecutor, guarded_execute


@dataclass(frozen=True)
class FileOperation:
    decision_class: str
    description: str
    fields: dict[str, str]
    label: str
    success_receipt: str

    def parameters(self) -> dict:
        return {"type": "object", "required": list(self.fields), "additionalProperties": False,
                "properties": {key: {"type": "string", "description": text} for key, text in self.fields.items()}}


PATH_FIELD = "Relative file path in the user's workspace"
FILE_OPERATIONS = {
    "write_file": FileOperation("file_write", "Write one UTF-8 workspace file",
                                {"path": PATH_FIELD, "content": "Complete UTF-8 file content"}, "写入", "written"),
    "delete_file": FileOperation("file_delete", "Delete one existing regular workspace file",
                                 {"path": PATH_FIELD}, "删除", "deleted"),
}
INSTRUCTIONS = (
    "You are a workspace file assistant. Only use a tool when explicitly asked to write or delete one file. "
    "For a write, request write_file with the relative path and requested content. For a deletion, request "
    "delete_file with the exact relative path. Ask for clarification if the operation or target is ambiguous. "
    "The host controls permission and reports the actual outcome. Never claim a file has already changed."
)


@dataclass(frozen=True)
class ModelStep:
    model: str
    text: str
    call_id: str | None = None
    arguments: dict[str, str] | None = None
    tool_name: str | None = None


Choose = Callable[[], Awaitable[ModelStep]]
FileHandlers = dict[str, Callable[..., Awaitable[str]]]
Dispatch = Callable[[str, Choose, FileHandlers], Awaitable[tuple[str | None, str]]]


class ModelTurnError(ValueError):
    """Known failure before a tool is allowed to run; message safe for the UI."""


def parse_step(completion) -> ModelStep:
    if len(completion.choices) != 1:
        raise ModelTurnError("模型返回了不支持的候选数量")
    item = completion.choices[0]
    calls = item.message.tool_calls or []
    text = item.message.content or ""
    if not calls and item.finish_reason == "stop" and text.strip():
        return ModelStep(completion.model, text)
    if len(calls) != 1 or item.finish_reason != "tool_calls":
        raise ModelTurnError("本轮只接受一个完整的文件工具请求")
    call = calls[0]
    if (call.type != "function" or call.function.name not in FILE_OPERATIONS or not isinstance(call.id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,192}", call.id)):
        raise ModelTurnError("模型返回了未登记的工具或无效的调用编号")
    operation = FILE_OPERATIONS[call.function.name]
    try:
        args = parse_json(call.function.arguments)
    except (ValueError, TypeError):
        raise ModelTurnError("工具参数不是有效 JSON") from None
    if (not isinstance(args, dict) or args.keys() != operation.fields.keys()
            or not all(isinstance(v, str) for v in args.values()) or not args["path"].strip()):
        raise ModelTurnError(f"文件{operation.label}请求的参数不符合工具定义")
    return ModelStep(completion.model, text, call.id, args, call.function.name)


async def deepseek_step(settings: DeepSeekSettings, task: str) -> ModelStep:
    import httpx
    from openai import APIError, AsyncOpenAI

    http = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=settings.timeout_seconds)
    async with AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url, http_client=http,
                           max_retries=0, timeout=settings.timeout_seconds) as client:
        try:
            completion = await client.chat.completions.create(
                model=settings.model, temperature=0, max_tokens=settings.max_tokens,
                messages=[{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": task}],
                tools=[{"type": "function", "function": {"name": name, "description": op.description,
                                                         "parameters": op.parameters()}}
                       for name, op in FILE_OPERATIONS.items()],
                tool_choice="auto", extra_body={"thinking": {"type": "disabled"}},
            )
        except APIError as exc:
            status = getattr(exc, "status_code", None)
            raise ModelTurnError(f"模型服务返回 HTTP {status}" if status else "模型服务连接失败") from None
    return parse_step(completion)


class FileAdapter:
    def __init__(self, name: str, version: str, root: Path,
                 plan: Callable[[str], Awaitable[ModelStep]], dispatch: Dispatch):
        self.name = name
        self.version = version
        self.root = root
        self.plan = plan
        self.dispatch = dispatch
        self.active: dict[str, asyncio.Task] = {}

    async def cancel(self, turn_id: str) -> None:
        task = self.active.get(turn_id)
        if task is not None:
            task.cancel()

    async def run_turn(self, request: TurnRequest, hooks: TurnHooks) -> TurnResult:
        if (request.framework != self.name or not request.task.strip() or not request.workspace_id
                or not Path(request.workspace_path).is_absolute()):
            return TurnResult("failed", "运行缺少任务或有效的授权工作目录")
        if request.turn_id in self.active:
            raise ValueError("同一轮次已在执行")
        limits = (CommandLimits(**request.command_limits)
                  if request.command_limits else CommandLimits())
        tool = ToolExecutor(
            request.workspace_path, self.root,
            allowed_remotes=tuple(request.git_allowed_remotes),
            allowed_branches=tuple(request.git_allowed_branches),
            limits=limits)
        step = None
        model_error = None
        entered = False
        receipt = None
        ok = False

        async def choose():
            nonlocal step, model_error
            if step is not None or model_error is not None:
                raise RuntimeError("模型步骤重复调用")
            try:
                step = await self.plan(request.task)
            except ModelTurnError as exc:
                model_error = exc
                raise
            return step

        async def execute_file(name: str, args: dict[str, str]) -> str:
            nonlocal entered, receipt, ok
            if entered or step is None or not step.call_id or step.tool_name != name or step.arguments != args:
                raise ValueError("SDK 工具调用与模型请求不一致")
            entered = True
            operation = FILE_OPERATIONS[name]
            identity = [request.run_id, request.segment, request.turn_id, self.name, step.call_id]
            decision_id = "DEC-" + digest_json(identity).removeprefix("sha256:")
            result = await guarded_execute(
                hooks, tool, tool_name=name, args=args, decision_class=operation.decision_class, decision_id=decision_id,
                model_id=step.model, model_params=json.dumps({"sdk_call_id": step.call_id, "temperature": 0}),
            )
            ok = result["ok"]
            receipt = (operation.success_receipt if ok else "blocked_or_failed") + ":" + decision_id
            return receipt

        async def write_file(path: str, content: str) -> str:
            """Write one UTF-8 file in the authorized workspace."""
            return await execute_file("write_file", {"path": path, "content": content})

        async def delete_file(path: str) -> str:
            """Delete one existing regular file in the authorized workspace."""
            return await execute_file("delete_file", {"path": path})

        handlers = {"write_file": write_file, "delete_file": delete_file}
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
                message = "模型未请求文件操作，本轮没有修改文件。"
            else:
                if not entered or step.tool_name is None or receipt is None or native_result != receipt:
                    raise RuntimeError("SDK 未返回该决策的执行回执")
                label = FILE_OPERATIONS[step.tool_name].label
                message = f"文件{label}成功，执行结果已记账。" if ok else f"文件{label}未获准或执行失败，请查看决策记录。"
            await hooks.emit("assistant_delta", {"text": message})
            return TurnResult("completed" if step.call_id is None or ok else "failed", message)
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
    for suffix in ("API_KEY", "BASE_URL", "NAME", "TIMEOUT_SECONDS", "MAX_TOKENS"):
        if env.get("MODEL_" + suffix):
            key = "MODEL" if suffix == "NAME" else suffix
            env["DEEPSEEK_" + key] = env["MODEL_" + suffix]
    try:
        settings = load_deepseek_settings(Path(env.get("MODEL_ENV_FILE") or os.devnull), environ=env)
    except ModelConfigError as exc:
        raise AdapterUnavailable(str(exc)) from None

    async def plan(task: str) -> ModelStep:
        return await deepseek_step(settings, task)

    return FileAdapter(name, version, Path(root), plan, dispatch)
