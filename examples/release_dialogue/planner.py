"""DeepSeek 提议对话动作和查证顺序。返回值里没有事实、正文或审批权。"""
from __future__ import annotations

import json
from typing import Literal

import httpx
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from assurance_ledger.rail.model_config import DeepSeekSettings
from .privacy import CONTACT, mask_private_values, model_text
from .references import KEY


Focus = Literal["summary", "why", "evidence", "changes", "next", "acceptance",
                "deployment", "reason", "cohort", "schedule", "feedback", "tools",
                "task", "followup", "unknown"]


class FollowupContact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=24)
    source: Literal["acceptance", "deployment"]


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    _receipt: dict | None = PrivateAttr(default=None)
    action: Literal["check", "recheck", "draft", "scope", "explain", "claim", "no_ref", "edit", "approve",
                    "pause", "resume", "cancel", "unclear", "outside"]
    batch: str = Field(pattern=f"^({KEY})?$")
    first: Literal["acceptance", "deployment", ""] = ""
    goal: Literal["draft", "facts", "keep"]
    audience: Literal["keep", "pilot", "all"]
    style: Literal["keep", "short", "friendly", "formal"]
    focus: Focus
    also: list[Focus] = Field(default_factory=list, max_length=2)
    followup: FollowupContact | None = None
    batch_unavailable: bool = False
    forget_followup: bool = False


SYSTEM = """你协助核查订单日期筛选 2.7 版的发布公告。根据会话摘要、最近问答和本轮输入，选择动作。
本轮输入优先，历史只用于理解指代。用户可以反问、给线索、改目标、停止。只返回 JSON。
action 取值：
check 只查证、补充新批次编号或请你查明记录，draft 希望符合条件就起草公告，
recheck 明确要求重查刚才那个批次，且这次没提供新编号。batch 留空。问有没有查过时选 explain。
scope 明确改变通知面向的人群，explain 追问依据、缺项、变化、为什么或下一步，
claim 用户口述已经开放、凭记忆或要求忽略证据，没有可核对的批次号，
no_ref 用户答复自己没有或不知道批次号，也没有另提要求，
edit 调整措辞，approve 要求批准、发送、发布或写文件（本系统无此权限），
pause 暂停，resume 继续，cancel 取消整个任务，unclear 含糊或互相矛盾，outside 话题、功能或版本超出范围。
要求先起草待审核时选 draft。会话中补充了要查的批次时选 check。用户问为何不行时选 explain。
batch 仅填写当前消息中用户交来核查的发布批次，没有则填空字符串。可以是纯数字（含前导零）
或字母、数字、横线、下划线，最长 64 位，保留全部数字，英文字母大写。不许自行添加 R。
结合上轮问题理解短回答。订单号、工单号、金额、日期、版本、比例、举例或否定的编号都不是查询请求。
用户只想了解收到的线索、纠正编号类型、反问查询过程或请你组织提问时选 explain，不发起查询。
如果用户明确说没有或暂时拿不到追加批次号，将 batch_unavailable 设为 true。即使同时要代写询问，
也可以登记此信息。已有任务记忆仅用于理解上下文，不能用来新增或改写这两个字段。
用户在本轮明确提供新的补证联系人时，可以输出 followup，例如
{"name":"小舟","source":"deployment"}。source 用 acceptance（验收）或 deployment（发布批次），
name 仅摘录原文里的称呼。只有明确是本任务的联系人才填写，闲聊、转述或否定时留空。
[[CONTACT]] 指本机已经记下的联系人。沿用旧联系人时不填写 followup，不要猜测其姓名。
用户明确要求不再保存或使用之前的补证联系人时设 forget_followup=true。给了新联系人时用 followup 替换。
不需要更新时可省略 followup、batch_unavailable 和 forget_followup。
first 优先查 acceptance（验收）或 deployment（生产开放范围）。无优先项可以留空。
goal 单独提取最终目的，与眼前的 action 分开。即使先 check，只要希望将来满足条件后出公告，
goal 就选 draft。只有明确撤回拟稿或明确不要草稿时使用 check 和 facts。
只问一个问题、只查某份资料、补充材料、抱怨或没有更改长期目标时用 keep。
audience 保持原目标 keep，仅在明确要求针对试用客户时用 pilot，明确要求全体用 all。
用户提及试用或问开放比例本身不代表修改目标。audience 与 action、followup 分开填写。即使主要动作
是在解释或更换联系人，只要本轮明确说“改为只通知试用客户”等，就要设置对应 audience，等待用户确认。
style 保持 keep、简短 short、通俗 friendly、正式 formal。不要加入新功能或日期。
focus 按本轮真正想知道的内容选择，不能按“为什么”等问句开头判断：
acceptance 验收是否通过、看测试结果。deployment 生产开放情况。只查一项时 check 且明确 focus。
提问、追问或抱怨选 explain，以下 focus 都可以：
reason 想知道发布方为什么选这个比例、人群或没向更多人开放，或提出猜测原因。
why 想知道助手为什么不拟公告、是否满足拟稿条件。evidence 核查依据、比例出处、生效时间。
feedback 评价助手重复、答非所问或啰嗦。tools 询问助手为何没重新查或怎样查。
task 复述原任务、出稿条件、通知对象、长度或口吻。只问这些时使用 explain、goal=keep。
followup 回顾要找的同事、待核实的资料，或沿用之前的称呼帮用户组织一句询问。使用 explain、goal=keep。
用户要求询问里不写称呼或姓名时，使用 unknown，遵守省略称呼的要求。
cohort 谁能用、具体名单、我能否使用。schedule 未来的扩量计划、何时全面开放。
changes 比较新旧批次、取代关系或各自的开放比例。问谁在名单里才用 cohort。
next 缺什么、怎么办。unknown 与业务相关但资料没有的其他细节。
其余动作或请求完整汇总用 summary。若一条消息提出了多个不同问题，also 按顺序列出其余 focus，
单一问题 also 为空列表。解释问题中提及的已有编号无需重查，batch 用空字符串。
格式示例 {"action":"check","batch":"","first":"acceptance","goal":"keep","audience":"keep","style":"keep","focus":"acceptance","also":[]}
"""


async def completion(settings: DeepSeekSettings, messages: list, phase: str) -> tuple[str, dict]:
    timeout = min(settings.timeout_seconds, 18)
    planning = phase == "plan"
    async with AsyncOpenAI(
        api_key=settings.api_key, base_url=settings.base_url,
        http_client=httpx.AsyncClient(trust_env=False, timeout=timeout, follow_redirects=False),
        timeout=timeout, max_retries=0,
    ) as client:
        response = await client.chat.completions.create(
            model=settings.model, temperature=0 if planning else 0.35,
            max_tokens=min(settings.max_tokens, 256 if planning else 384),
            response_format={"type": "json_object" if planning else "text"},
            messages=[{**message, "content": mask_private_values(message["content"])} for message in messages],
            extra_body={"thinking": {"type": "disabled"}},
        )
    item, = response.choices
    receipt = {"phase": phase, "model": response.model, "id": response.id,
               "total_tokens": response.usage.total_tokens if response.usage else None}
    if item.finish_reason != "stop" or item.message.tool_calls:
        return "", receipt
    return (item.message.content or "").strip(), receipt


def configured(settings: DeepSeekSettings):
    async def propose(context: dict) -> Plan:
        memory = context["task_memory"]
        contact = memory["contact"]
        model_context = {
            **context,
            "task_memory": {**memory, "contact": CONTACT if contact else ""},
            "recent_user_assistant": [(model_text(user, contact), model_text(reply, contact))
                                      for user, reply in context["recent_user_assistant"]],
            "current_user_message": model_text(context["current_user_message"], contact),
        }
        text, receipt = await completion(settings, [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(model_context, ensure_ascii=False)}], "plan")
        plan = Plan.model_validate_json(text)
        plan._receipt = receipt
        return plan
    return propose
