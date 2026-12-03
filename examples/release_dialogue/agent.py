"""官方 ReActAgent 调用只读工具。只有 SDK 返回并匹配的回执才进入会话。"""
from __future__ import annotations

import json
import uuid
from importlib.metadata import version

from .conversation import Speaker, finish
from .dialogue import FACT, Planner, Session, Turn
from .evidence import Result, Sources

SDK = "0.1.20.post1"


def check_sdk():
    if version("openjiuwen") != SDK:
        raise RuntimeError(f"需要官方 openJiuwen {SDK}")
    from openjiuwen.core.single_agent import ReActAgent
    return ReActAgent


async def run(session: Session, message: str, sources: Sources, propose: Planner,
              speaker: Speaker | None = None) -> tuple[Session, dict]:
    agent_class = check_sdk()
    from openjiuwen.core.foundation.llm.schema.message import AssistantMessage
    from openjiuwen.core.foundation.llm.schema.tool_call import ToolCall
    from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
    from openjiuwen.core.single_agent import AgentCard, ReActAgentConfig

    turn = Turn(session, message, sources)
    await turn.understand(propose)
    if not turn.next_tool():
        return await finish(turn, speaker)
    token = uuid.uuid4().hex
    issued: dict[str, str] = {}
    received: dict[str, tuple[str, Result]] = {}
    accepted: set[str] = set()

    class ReadModel:
        async def invoke(self, *, messages, **kwargs):
            for value in messages:
                item = value if isinstance(value, dict) else value.model_dump()
                if item["role"] != "tool":
                    continue
                cid = item["tool_call_id"]
                if cid not in received or item["content"] != received[cid][0]:
                    raise ValueError("只读工具回执不符")
                if cid not in accepted:
                    turn.observe(received[cid][1])
                    accepted.add(cid)
            if len(accepted) != len(issued):
                raise ValueError("只读工具未返回")
            name = turn.next_tool()
            if not name:
                return AssistantMessage(content="verified_receipts")
            if name in issued:
                raise ValueError("重复读取")
            cid = issued[name] = uuid.uuid4().hex
            return AssistantMessage(content="", tool_calls=[
                ToolCall(id=cid, name=name, type="function", arguments="{}")])

    def reader(name):
        async def read_record() -> str:
            cid = issued[name]
            if cid in received:
                raise ValueError("重复回执")
            result = turn.read(name)
            receipt = json.dumps(result.public(), ensure_ascii=False, sort_keys=True)
            received[cid] = (receipt, result)
            return receipt
        return read_record

    agent = agent_class(AgentCard(id=token, name="release_check", description="发布证据核查"))
    agent.configure(ReActAgentConfig().configure_model("bounded-read").configure_max_iterations(4))
    agent.set_llm(ReadModel())
    try:
        for name, label in FACT.items():
            tool = LocalFunction(ToolCard(id=name, name=name, description="只读" + label,
                                           input_params={"type": "object", "properties": {}}), reader(name))
            agent.ability_manager.add_ability(tool.card, tool)
        result = await agent.invoke({"query": "Check release evidence.", "conversation_id": token})
        if result.get("output") != "verified_receipts" or not accepted or turn.next_tool():
            raise RuntimeError("未完成只读查证")
    finally:
        agent.ability_manager.teardown_tools()
    return await finish(turn, speaker)
