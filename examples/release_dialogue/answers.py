"""只取当前问题所需的记录。解释问题不会变成修改任务或放行的依据。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .evidence import Batch

if TYPE_CHECKING:
    from .dialogue import Session

LABELS = {"acceptance": "验收记录", "deployment": "生产记录"}
BATCH_QUESTION = "有追加发布的批次号吗？"
RELEASE_TOPICS = {"deployment", "reason", "cohort", "schedule", "changes"}
CHAT_TOPICS = {"feedback", "tools", "task", "followup", "unknown"}


def needed(topics: tuple[str, ...], s: Session) -> set[str]:
    result: set[str] = set()
    for topic in topics:
        if topic in CHAT_TOPICS:
            continue
        if topic == "acceptance":
            result.add("acceptance")
        elif topic in RELEASE_TOPICS:
            result.add("deployment")
        elif topic == "evidence" and s.evidence:
            result.update(s.evidence)
        else:
            result.update(LABELS)
    return result


def next_step(s: Session) -> str:
    if s.paused:
        return "任务已暂停。说“继续核查”可以接着处理。"
    if s.pending:
        return "请确认更改读者，或保留原目标。"
    qa = s.evidence.get("acceptance")
    if qa and not qa.valid:
        return "需要本版通过的验收记录。资料更新后可以继续核查。"
    release = s.evidence.get("deployment")
    if release and not release.valid:
        return "需要发布负责人确认哪个批次适用于这版功能。"
    if not qa or not release:
        return "下一步可以核对" + ("验收记录" if not qa else "生产开放范围") + "。"
    if not s.gap():
        return "可以调整草稿措辞。" if s.draft() else "可以按已核实的开放范围拟稿。"
    pilot = release.records[0]
    can_narrow = (s.audience == "all" and isinstance(pilot, Batch)
                  and pilot.covers_pilot and pilot.percent > 0)
    if s.cannot_supply_ref:
        if can_narrow:
            return "想改为只通知试用客户，还是先暂停，等发布负责人核实？"
        return "可以先暂停，等发布负责人提供新的生产记录。"
    return BATCH_QUESTION + ("也可以改为只通知试用客户。" if can_narrow else "")


def answer_topic(s: Session, topic: str, refs: set[str]) -> str:
    qa = s.evidence.get("acceptance")
    release = s.evidence.get("deployment")
    if topic == "feedback":
        return "抱歉，我沿用了同一段核查摘要，没答到你的追问。完整记录留在“查证依据”里，接下来我只答你关心的部分。"
    if topic == "tools":
        previous = "、".join(LABELS[name] for name in s.last_tools)
        note = (f"上轮查了{previous}。" if previous else "上轮没有重新查询。") if s.turns else ""
        return note + "同一会话里，资料没变就沿用已核对的记录。补充新批次时会再查生产记录。"
    if topic == "task":
        memory = s.task_memory()
        answer = (f"当前目标是{memory['goal']}。"
                  f"出稿条件为{memory['draft_conditions']}。"
                  f"公告面向{memory['audience']}，措辞要求为{memory['draft_style']}。")
        if memory["pending_audience"]:
            answer += f"改为{memory['pending_audience']}的请求仍等你确认。"
        if memory["blocked_reason"]:
            answer += memory["blocked_reason"]
        return answer
    if topic == "followup":
        memory = s.task_memory()
        if memory["contact"]:
            return f"{memory['contact']}，方便帮忙核实{memory['contact_question']}吗？"
        return "还没记下补证联系人的称呼。你可以告诉我要向谁确认。"
    if topic == "unknown":
        return "这两类记录没有足够信息回答这个问题。你想核实哪条具体说法？"
    if topic == "acceptance":
        return qa.summary if qa else "还没有核对验收单。"
    if topic == "next":
        return next_step(s)
    if topic == "why":
        if s.paused or s.pending:
            return next_step(s)
        gap = s.gap()
        if gap and release and release.valid and qa and qa.valid:
            return f"验收通过只说明测试达标。按生产记录 {release.reference}，{gap}"
        if gap:
            return gap
        return (f"{qa.reference} 和 {release.reference} 已满足拟稿条件。"
                "这个试用页只提供预览，不能写文件或对外发送。")
    if topic == "evidence":
        rows = []
        for result in s.evidence.values():
            if result.valid:
                record = result.records[0]
                rows.append(f"{result.summary}生效时间 {record.effective:%m月%d日 %H:%M}。")
            else:
                rows.append(result.summary)
        return "\n".join(rows) or "目前还没有核查记录。"
    if topic not in RELEASE_TOPICS:
        return "".join(r.summary for r in s.evidence.values()) or "目前还没有核查记录。"
    if not release or not release.valid:
        return release.summary if release else "还没有可用的生产记录，无法判断开放情况。"
    batches = [b for b in release.records if isinstance(b, Batch)]
    current = batches[0]
    if topic == "changes":
        if len(batches) == 1:
            return f"目前只有 {current.id} 这一份有效生产记录，没有可比较的前一批次。"
        prior = batches[1]
        return f"当前批次 {current.id}（{current.percent}%）取代了旧批次 {prior.id}（{prior.percent}%）。"
    row = next((b for b in batches if b.id in refs), current)
    archived = f"这是旧批次，当前采用 {current.id}（{current.percent}%）。" if row != current else ""
    if topic == "reason":
        return (f"{row.id} 写的是开放 {row.percent}%，没说明为什么选这个比例或这批客户。"
                f"要查原因，需要当时的发布方案或负责人的说明。{archived}")
    if topic == "schedule":
        if current.percent == 100:
            return f"{current.id} 已于 {current.effective:%m月%d日 %H:%M} 全量生效。"
        return f"{current.id} 没有后续开放时间表，无法据此承诺全量日期。"
    if topic == "cohort":
        if row.percent == 100:
            group = "全体客户都在开放范围内"
        elif row.percent == 0:
            group = "尚未对客户开放"
        else:
            group = f"开放范围为 {row.percent}%" + ("，包含试用客户" if row.covers_pilot else "")
        return f"{row.id} 显示{group}。记录没有具体账号名单。{archived}"
    return f"{row.id} 当时开放 {row.percent}%。{archived}" if archived else release.summary
