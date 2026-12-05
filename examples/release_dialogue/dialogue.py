"""每轮从上次已提交的会话继续。没有本版有效证据，不产生可用草稿。"""
from __future__ import annotations

import copy
import re
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from .answers import BATCH_QUESTION, CHAT_TOPICS, LABELS as FACT, answer_topic, needed, next_step
from .evidence import Batch, Result, Sources, fingerprint
from .planner import FollowupContact, Plan
from .references import KEY, explicit_ref, normalize, references

Planner = Callable[[dict], Awaitable[Plan]]
AUDIENCES = {"all": "全体客户", "pilot": "试用客户"}
STYLES = {"short": "一句短句", "friendly": "通俗", "formal": "正式"}
CONFIRM = "确认更改读者"
KEEP = "保留原目标"
STARTER = "先查订单日期筛选。只有 2.7 版验收通过、所有客户都能用，才给我拟公告。"


@dataclass
class Session:
    preview_id: str = field(default_factory=lambda: uuid.uuid4().hex, repr=False)
    turns: list[tuple[str, str]] = field(default_factory=list)
    # 保留完整历史供用户查看，但不要把旧批次的口述资料带给新批次。
    history_start: int = 0
    off_topic_turns: set[int] = field(default_factory=set)
    evidence: dict[str, Result] = field(default_factory=dict)
    snapshot: str = ""
    anchor: str = ""
    ref: str = ""
    audience: str = "all"
    pending: str = ""
    style: str = "formal"
    wants_draft: bool = False
    cannot_supply_ref: bool = False
    paused: bool = False
    cancelled: bool = False
    last_tools: tuple[str, ...] = ()
    last_suggestion: str = ""
    asked_for_batch: bool = False
    followup: FollowupContact | None = None

    def task_memory(self) -> dict:
        audience = AUDIENCES[self.audience]
        contact = self.followup
        question = ""
        if contact:
            question = ("订单日期筛选的本版验收记录" if contact.source == "acceptance"
                        else f"订单日期筛选面向{audience}开放的追加生产发布批次号")
        return {
            "goal": "查证后拟稿" if self.wants_draft else "核对事实",
            "audience": audience,
            "pending_audience": AUDIENCES.get(self.pending, ""),
            "draft_style": STYLES[self.style],
            "draft_conditions": f"本版验收通过，生产记录证明{audience}都能使用",
            "blocked_reason": self.gap(),
            "batch_unavailable": self.cannot_supply_ref,
            "contact": contact.name if contact else "",
            "contact_question": question,
        }

    def context(self, message: str) -> dict:
        return {"task": "订单日期筛选 2.7", "audience": self.audience, "pending": self.pending,
                "wants_draft": self.wants_draft, "paused": self.paused, "style": self.style,
                "cannot_supply_ref": self.cannot_supply_ref,
                "facts": [r.summary for r in self.evidence.values()],
                "task_memory": self.task_memory(),
                "recent_user_assistant": self.recent(), "current_user_message": message}

    def recent(self, *, exclude_current: bool = False) -> list[tuple[str, str]]:
        end = len(self.turns) - int(exclude_current)
        relevant = [turn for index, turn in enumerate(self.turns[self.history_start:end], self.history_start)
                    if index not in self.off_topic_turns]
        return relevant[-4:]

    def gap(self) -> str:
        for name in FACT:
            result = self.evidence.get(name)
            if result and not result.valid:
                return result.summary
        for name in FACT:
            if name not in self.evidence:
                return "还没核对" + FACT[name] + "。"
        row = self.evidence["deployment"].records[0]
        if not isinstance(row, Batch):
            raise ValueError("缺少部署批次")
        if row.percent == 0:
            return "功能尚未对客户开放。"
        if self.audience == "all" and row.percent < 100:
            return f"当前依据只覆盖 {row.percent}% 的客户，不能写“全体客户都能用”。"
        if self.audience == "pilot" and not row.covers_pilot:
            return "这份记录不能证明试用客户全部可用。"
        return ""

    def draft(self) -> str:
        if not self.wants_draft or self.pending or self.paused or self.cancelled or self.gap():
            return ""
        who = "全体客户" if self.audience == "all" else "本轮试用客户"
        return {"short": f"{who}可按日期筛选订单。",
                "friendly": f"现在，{who}都可以按日期查找订单了。",
                "formal": f"2.7 版订单日期筛选功能已向{who}开放。"}[self.style]


class Turn:
    def __init__(self, current: Session, message: str, sources: Sources):
        self.s = copy.deepcopy(current)
        self.previous_contact = current.followup.name if current.followup else ""
        self.message = message
        self.sources = sources
        self.old_draft = current.draft()
        self.observed: list[Result] = []
        self.prefix = ""
        self.answer = ""
        self.action = "local"
        self.first = "acceptance"
        self.topics: tuple[str, ...] = ()
        self.wanted = set(FACT)
        self.refs: set[str] = set()
        self.model_used = False
        self.calls: list[dict] = []
        snap = fingerprint(sources.model_dump(mode="json"))
        if self.s.snapshot and self.s.snapshot != snap:
            self.s.evidence.clear()
            self.s.history_start = len(self.s.turns)
            self.s.pending = ""
            self.s.last_suggestion = ""
            self.s.asked_for_batch = False
            self.prefix = "资料已更新，之前的核查和草稿已失效。"
        self.s.snapshot = snap

    async def understand(self, propose: Planner) -> None:
        s = self.s
        if s.cancelled:
            self.answer = "这次任务已取消，请另开一段对话。"
            return
        if self.message in {CONFIRM, KEEP}:
            if not s.pending:
                self.answer = "没有待确认的读者变更。你想核查什么？"
                return
            if self.message != KEEP:
                self.prefix += "通知对象已从" + AUDIENCES[s.audience] + "改为" + AUDIENCES[s.pending] + "。开放事实不受影响。"
                s.audience = s.pending
                s.paused = False
            else:
                self.prefix += "读者未变。"
            s.pending = ""
            return
        release = s.evidence.get("deployment")
        awaiting = bool(s.asked_for_batch and release and s.gap()
                        and not (s.pending or s.paused or s.cannot_supply_ref))
        given = explicit_ref(self.message, awaiting)
        if given:
            if not re.fullmatch(KEY, given):
                self.answer = "收到了编号，但本轮没有查询。台账支持 1～64 位字母、数字、横线或下划线，以字母或数字开头。请核对格式，我不会截短编号。"
                s.paused = True
                return
            plan = Plan(action="check", batch=given, first="deployment", goal="keep",
                        audience="keep", style="keep", focus="deployment")
        else:
            plan = await propose(s.context(self.message))
            self.model_used = True
            if plan._receipt:
                self.calls.append(plan._receipt)
        self.action, self.first = plan.action, plan.first or self.first
        text = normalize(self.message)
        if not given and re.fullmatch(r"[0-9]+", text.rstrip("。!")) and self.action != "outside":
            self.action = "local"
            self.answer = "单独的数字还无法确定是批次号。若要查生产台账，请发“批次号是”加完整编号。"
            return
        if self.action == "cancel":
            s.cancelled, s.pending = True, ""
            self.answer = "任务已取消，当前草稿已撤回。没有写文件或发送公告。"
            return
        if self.action == "pause":
            s.paused, s.pending = True, ""
            self.answer = "已暂停。目标和查证记录保留在本次会话，准备好后说“继续”。"
            return
        if self.action in {"outside", "unclear", "approve"}:
            self.answer = {
                "outside": "这个话题超出了发布核查助手的范围。原来的任务和记录都保留着。",
                "unclear": "你想核实开放范围、修改通知读者，还是调整草稿措辞？我先保留原目标。",
                "approve": "这里没有发布或审批权限。正式写入需要在团队工作台由另一位负责人审核。"
            }[self.action]
            return
        if self.action in {"check", "draft", "scope", "explain", "edit", "no_ref"}:
            if plan.batch_unavailable and not plan.batch:
                s.cannot_supply_ref = True
            contact = plan.followup
            if (contact and contact.name in self.message
                    and all(ch.isalpha() or ch in " ·-" for ch in contact.name)
                    and any(ch.isalpha() for ch in contact.name)):
                # 用户给出的联系线索独立保存，从不加入查证依据。
                if s.followup and s.followup != contact:
                    s.history_start = len(s.turns) + 1
                s.followup = contact
            elif plan.forget_followup and s.followup:
                s.followup = None
                s.history_start = len(s.turns) + 1
        if (plan.audience != "keep"
                and self.action in {"check", "scope", "draft", "edit", "explain", "no_ref", "recheck", "resume"}):
            proposed_reader = plan.audience if plan.audience != s.audience else ""
            if (proposed_reader and proposed_reader != s.pending and self.action == "explain"
                    and "task" not in (plan.focus, *plan.also)):
                self.prefix += f"通知对象拟改为{AUDIENCES[proposed_reader]}，请先确认。"
            s.pending = proposed_reader
        known = ({release.reference, *(r.id for r in release.records)} if release else set())
        self.refs = refs = ({given} if given else references(text, plan.batch, known, awaiting))
        if self.action == "recheck":
            if not release or plan.batch or refs:
                self.answer = "我不确定要重查哪个批次，请告诉我完整编号。"
                return
            s.ref = release.reference
            s.evidence.pop("deployment")
            self.first = "deployment"
            self.wanted = {"deployment"}
            s.paused = False
            return
        is_question = self.action == "explain" or (
            self.action == "check" and not refs and not plan.batch and plan.goal != "draft"
            and plan.focus != "summary")
        if is_question:
            self.topics = tuple(dict.fromkeys([plan.focus, *plan.also]))
            self.wanted = needed(self.topics, s)
            if set(self.topics) <= CHAT_TOPICS:
                return
            if refs - known:
                self.answer = "这个批次还没核实。要按它更新依据，请单独发“查批次”加编号。"
                return
            if not refs and release and "reason" in self.topics:
                rates = {int(n) for n in re.findall(r"(?<![\d.])(\d{1,3})\s*%", text)}
                self.refs = {b.id for b in release.records if isinstance(b, Batch) and b.percent in rates}
            if plan.goal == "facts":
                s.wants_draft = False
            return
        if plan.batch and (plan.batch not in refs or len(refs) > 1):
            self.answer = "我无法确认该查哪个批次。请单独发本次要核对的编号。"
            s.paused = True
            return
        if self.action in {"check", "draft", "resume", "claim"} and refs and not plan.batch:
            self.answer = "我看到了编号，还不确定是否要按它核查。请只发要查的批次号。"
            s.paused = True
            return
        if self.action in {"resume", "draft", "check"} or plan.batch:
            s.paused = False
        if plan.batch:
            if release and release.reference != plan.batch:
                s.history_start = max(s.history_start, len(s.turns))
            s.ref = plan.batch
            self.first = "deployment" if release or given else self.first
            s.evidence.pop("deployment", None)
            s.cannot_supply_ref = False
        elif self.action == "no_ref":
            s.cannot_supply_ref = True
        if plan.goal == "facts":
            s.wants_draft = False
        elif plan.goal == "draft" or self.action in {"draft", "edit"}:
            s.wants_draft = True
        if plan.style != "keep" and self.action in {"check", "draft", "edit", "scope"}:
            s.style = plan.style
        if self.action == "claim":
            self.prefix += "这条消息可以作为线索，不能代替生产记录。"

    def next_tool(self) -> str:
        if self.answer or self.s.paused or self.s.cancelled:
            return ""
        if not self.topics and self.s.ref and "deployment" not in self.s.evidence:
            if self.first == "deployment" or "acceptance" in self.s.evidence:
                return "deployment"
        if not self.topics and any(not r.valid for r in self.s.evidence.values()):
            return ""
        return next((k for k in (self.first, *FACT) if k in self.wanted and k not in self.s.evidence), "")

    def read(self, tool: str) -> Result:
        if self.next_tool() != tool or tool not in FACT:
            raise ValueError("未请求此工具")
        if tool == "acceptance":
            return self.sources.qa()
        return self.sources.release(self.s.ref or self.sources.daily, self.s.anchor)

    def observe(self, result: Result) -> None:
        if result.tool != self.next_tool():
            raise ValueError("意图与回执不匹配")
        if result.tool == "deployment" and result.valid:
            self.s.anchor = result.reference
        self.observed.append(result)
        self.s.evidence[result.tool] = result

    def _reply(self) -> str:
        s = self.s
        if self.answer:
            return self.answer
        if self.topics:
            answers = (answer_topic(s, topic, self.refs) for topic in self.topics)
            return "\n".join(dict.fromkeys(answers))
        if s.paused:
            return "任务仍暂停，当前没有可用草稿。想继续时可以发“继续核查”。"
        if s.pending:
            return (f"原要求面向{AUDIENCES[s.audience]}。你想把通知对象改为{AUDIENCES[s.pending]}吗？"
                    "请确认更改读者或保留原目标。这不会改动查证结果。")
        results = self.observed
        if self.action == "check" and not results and not s.wants_draft:
            results = list(s.evidence.values())
        facts = "".join(r.summary for r in results if r.valid)
        parts = [facts] if facts else []
        gap = s.gap()
        if gap:
            parts.append(gap)
            suggestion = next_step(s)
            if suggestion != s.last_suggestion:
                parts.append(suggestion)
                s.last_suggestion = suggestion
        elif s.draft():
            if self.action == "edit" and s.draft() == self.old_draft:
                parts.append("这份草稿还没改。可以选简短、通俗或正式的措辞。")
            elif self.action == "edit" and self.old_draft and not self.observed:
                parts.append("我改了措辞，通知对象和查证依据保持不变。")
            elif s.draft() != self.old_draft:
                parts.append("依据已满足当前目标，草稿见下方。你想改措辞，还是了解依据？")
            else:
                parts.append("当前目标和草稿仍有依据。")
        else:
            parts.append(f"已核实{AUDIENCES[s.audience]}可以使用这项功能。本轮只列事实。")
        return "\n".join(parts)

    def finish(self) -> dict:
        s = self.s
        answer = self.prefix + self._reply()
        s.asked_for_batch = BATCH_QUESTION in answer
        draft = s.draft()
        s.last_tools = tuple(r.tool for r in self.observed)
        if not s.gap():
            s.last_suggestion = ""
        if self.old_draft and not draft and not s.cancelled and not self.prefix:
            answer += "上一份草稿已暂停使用。"
        retry_ref = ""
        if s.cancelled:
            stage, options = "已取消", []
        elif s.paused:
            stage, options = "已暂停", ["继续核查", "取消任务"]
        elif s.pending:
            stage, options = "等你确认读者", [CONFIRM, KEEP]
        elif s.gap():
            stage = "待查证"
            options = ["为什么不能写？", "我记得已经全量了", "查批次 R272", "改成试用客户通知"]
            if s.cannot_supply_ref:
                options = ["改成试用客户通知", "暂停"]
            if any(not r.valid for r in s.evidence.values()):
                options = ["你依据哪份记录？", "查批次 R272", "暂停"]
                lookup = s.evidence.get("deployment")
                if lookup and not lookup.records and s.anchor and s.anchor != lookup.reference:
                    retry_ref = s.anchor
                    options = ["重查批次 " + retry_ref, "你依据哪份记录？", "暂停"]
            elif "deployment" not in s.evidence:
                options = ["查生产开放范围", "你依据哪份记录？"]
            elif "acceptance" not in s.evidence:
                options = ["查验收", "你依据哪份记录？"]
        elif draft:
            stage, options = "草稿可预览", ["你依据哪份记录？", "写得更短些", "换成通俗的口吻", "暂停"]
        else:
            stage, options = "已核实", ["帮我拟稿", "依据是什么？"]
        records = [s.evidence[k].public() for k in FACT if k in s.evidence]
        key = fingerprint([s.audience, draft, records]) if draft else ""
        if self.action == "outside":
            s.off_topic_turns.add(len(s.turns))
        s.turns.append((self.message, answer))
        return {"reply": answer, "stage": stage, "options": options, "draft": draft, "binding": key,
                "retry_ref": retry_ref,
                "purpose": "查证后拟稿" if s.wants_draft else "核对事实",
                "audience": AUDIENCES[s.audience], "evidence": records, "as_of": self.sources.as_of.isoformat(),
                "task_memory": s.task_memory(),
                "tools": list(s.last_tools), "model_used": self.model_used,
                "calls": self.calls, "reply_source": "local",
                "topics": list(self.topics), "draft_changed": draft != self.old_draft,
                "action": self.action, "revision": len(s.turns)}
