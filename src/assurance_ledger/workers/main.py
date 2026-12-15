"""框架 worker 通用入口

只通过内部 HTTP 调用中央；永不打开 SQLite。适配器不可用时显式退出 3，
不注册虚假能力。
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import signal
from contextlib import suppress

import httpx

from ..adapters.base import AdapterUnavailable, Denied, TurnRequest, TurnResult, load_adapter
from .protocol import CentralClient, CentralError, TurnCancelled, WorkerHooks, load_settings

HEARTBEAT_SECONDS = 5
CLAIM_RETRY_SECONDS = 1


async def _heartbeat(client: CentralClient, worker_id: str,
                     stop: asyncio.Event) -> None:
    failures = 0
    while not stop.is_set():
        try:
            await client.heartbeat(worker_id)
            failures = 0
        except (CentralError, OSError, httpx.TransportError):
            failures += 1
            if failures >= 3:
                stop.set()
                return
        try:
            await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
        except asyncio.TimeoutError:
            pass


async def controlled_turn(adapter, request: TurnRequest, hooks: WorkerHooks) -> TurnResult:
    task = asyncio.create_task(adapter.run_turn(request, hooks))

    async def monitor():
        while not task.done():
            try:
                state = await hooks.client.control(request.turn_id)
            except (httpx.TransportError, CentralError):
                await asyncio.sleep(CLAIM_RETRY_SECONDS)
                continue
            if state.get("turn_id") == request.turn_id and state.get("cancel_requested") is True:
                hooks.cancel_requested = True
                # Once an intent is in flight, the central transaction arbitrates permission vs cancellation.
                # A granted tool must finish reporting its real outcome, even when cancel arrives later.
                if not hooks.intent_submitted:
                    await adapter.cancel(request.turn_id)
                    task.cancel()
                return

    control_task = asyncio.create_task(monitor())
    cancelled = TurnResult("cancelled", "运行已取消。")
    try:
        return await task
    except TurnCancelled:
        return cancelled
    except asyncio.CancelledError:
        if hooks.cancel_requested:
            return cancelled
        raise
    except CentralError as exc:
        if exc.status == 409 and exc.code == "DECISION_CONFLICT":
            state = await hooks.client.control(request.turn_id, timeout=0)
            if state.get("turn_id") == request.turn_id and state.get("cancel_requested") is True:
                return cancelled
        raise
    except Exception:
        if hooks.cancel_requested and not hooks.execution_granted:
            return cancelled
        raise
    finally:
        control_task.cancel()
        with suppress(asyncio.CancelledError):
            await control_task


async def run(framework: str, *, adapter_factory=load_adapter) -> int:
    try:
        adapter = adapter_factory(framework)
    except (AdapterUnavailable, ImportError) as error:
        print(json.dumps({"event": "adapter_unavailable", "framework": framework,
                          "reason": str(error)}, ensure_ascii=False))
        return 3
    if adapter is None:
        module = importlib.import_module({
            "openJiuwen": "assurance_ledger.adapters.openjiuwen",
            "LangGraph": "assurance_ledger.adapters.langgraph",
            "OpenAI Agents SDK": "assurance_ledger.adapters.agents",
        }[framework])
        print(json.dumps({"event": "adapter_unavailable", "framework": framework,
                          "reason": getattr(module, "UNAVAILABLE_REASON", "未实现")},
                         ensure_ascii=False))
        return 3
    settings = load_settings()
    client = CentralClient(settings["CENTRAL_URL"],
                           bootstrap_token=settings["WORKER_BOOTSTRAP_TOKEN"])
    stop = asyncio.Event()

    def _stop(*_args) -> None:
        stop.set()

    try:
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
    except ValueError:
        pass
    try:
        registration = await client.register(
            framework, adapter.version,
            capabilities={"guarded_call": True, "version": "v27", "tools": list(adapter.registered_tools)})
        worker_id = registration["worker_id"]
        heartbeat = asyncio.create_task(_heartbeat(client, worker_id, stop))
        while not stop.is_set():
            try:
                turn = await client.claim(worker_id)
            except (CentralError, OSError, httpx.TransportError):
                await asyncio.sleep(CLAIM_RETRY_SECONDS)
                continue
            if not turn:
                continue
            hooks = WorkerHooks(client, turn["turn_id"], turn["run_id"],
                                turn["segment"])
            history = []
            for item in turn.get("history") or ():
                if (not isinstance(item, dict) or set(item) != {"role", "content"}
                        or item["role"] not in ("user", "assistant")
                        or not isinstance(item["content"], str)):
                    raise ValueError("中央下发对话历史格式非法")
                history.append((item["role"], item["content"]))
            request = TurnRequest(
                turn_id=turn["turn_id"], run_id=turn["run_id"],
                segment=turn["segment"], task=turn.get("task", ""),
                framework=turn.get("framework", framework),
                workspace_id=turn.get("workspace_id", ""),
                workspace_path=turn.get("workspace_path", ""),
                skill_id=turn.get("skill_id", ""),
                skill_version=turn.get("skill_version", ""),
                policy_version=turn.get("policy_version"),
                whitelist_version=turn.get("whitelist_version"),
                history=tuple(history),
                previous_markdown_path=turn.get("previous_markdown_path"),
                git_allowed_remotes=tuple(turn.get("git_allowed_remotes") or ()),
                git_allowed_branches=tuple(turn.get("git_allowed_branches") or ()),
                command_limits=turn.get("command_limits"))
            try:
                await hooks.turn_started()
                result = await controlled_turn(adapter, request, hooks)
                await client.finish(turn["turn_id"], result.outcome,
                                    result.run_state, result.message)
            except Denied as error:
                await client.finish(turn["turn_id"], "failed", "open",
                                    f"工具调用被拒绝：{error.reason}")
            except Exception as error:
                await client.finish(turn["turn_id"], "unknown", "open",
                                    f"适配器异常：{type(error).__name__}")
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass
    finally:
        await client.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="TemisGuard 框架 worker")
    parser.add_argument("--framework", required=True,
                        choices=["openJiuwen", "LangGraph",
                                 "OpenAI Agents SDK"])
    args = parser.parse_args()
    return asyncio.run(run(args.framework))


if __name__ == "__main__":
    raise SystemExit(main())
