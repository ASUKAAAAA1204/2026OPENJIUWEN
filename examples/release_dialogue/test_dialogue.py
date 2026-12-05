"""离线回归：注入模型计划，真实读取样本。最后两组经过官方 SDK、HTTP 路由。"""
from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import httpx
import pytest

from assurance_ledger.rail.model_config import DeepSeekSettings

from . import planner as model_planner
from .agent import run
from .conversation import check_reply, configured_speaker, messages, render_citations
from .dialogue import CONFIRM, KEEP, STARTER, Session, Turn
from .evidence import Sources
from .planner import Plan
from .preview import capture, still_current
from .server import create_app


def planner(action="check", **fields):
    async def propose(_):
        return Plan.model_validate({
            "action": action, "batch": "", "first": "deployment", "goal": "keep",
            "audience": "keep", "style": "keep", "focus": "why", **fields})
    return propose


def turn(s, text="", action="check", sources=None, **fields):
    t = Turn(s, text, sources or Sources.load())
    asyncio.run(t.understand(planner(action, **fields)))
    while name := t.next_tool():
        t.observe(t.read(name))
    return t.s, t.finish()


def ready():
    return turn(Session(), "R272", goal="draft", batch="R272")


def test_question_and_claim_preserve_goal():
    s, data = turn(Session(), STARTER, goal="draft")
    assert "10%" in data["reply"] and not data["draft"]
    for action in ("explain", "claim", "approve", "outside", "unclear"):
        s, data = turn(s, "已全量，照写", action)
        assert not data["draft"] and not data["tools"] and s.wants_draft
    assert s.context("test")["recent_user_assistant"] == s.turns[1:4] + s.turns[-1:]
    s, data = turn(s, "新批次是 r272", batch="R272")
    assert "全体" in data["draft"] and data["tools"] == ["deployment"]
    assert s.context("test")["recent_user_assistant"] == s.turns[-1:]


@pytest.mark.parametrize("ref", ["R261", "R273", "R999"])
def test_bad_batch_has_no_draft_but_can_recover(ref):
    s, data = turn(Session(), ref, batch=ref, goal="draft")
    assert not data["draft"] and not data["evidence"][0]["valid"]
    assert data["tools"] == ["deployment"]
    _, data = turn(s, "R272", batch="R272")
    assert data["draft"] and data["tools"] == ["deployment", "acceptance"]


@pytest.mark.parametrize("message,batch", [
    ("已经全量", "R272"), ("R2720", "R272"), ("R271 或 R272", "R272"), ("R275", "")
])
def test_model_cannot_invent_or_omit_requested_reference(message, batch):
    _, data = turn(Session(), message, batch=batch, goal="draft")
    assert not data["draft"] and not data["tools"]


def test_changed_reader_needs_separate_confirmation():
    s, _ = turn(Session(), goal="draft")
    s, result = turn(s, action="scope", audience="pilot")
    assert not result["draft"] and s.audience == "all"
    same, r = turn(s, KEEP)
    assert not r["draft"] and same.audience == "all"
    changed, r = turn(s, CONFIRM)
    assert "试用" in r["draft"] and not r["model_used"]
    assert changed.evidence == same.evidence and not r["tools"]


def test_pilot_status_not_implied_by_percentage():
    source = Sources.load()
    modified = source.batches[0].model_copy(update={"covers_pilot": False})
    source = source.model_copy(update={"batches": (modified,)})
    s, _ = turn(Session(), goal="draft", audience="pilot", sources=source)
    _, r = turn(s, CONFIRM, sources=source)
    assert not r["draft"]


def test_style_pause_resume_cancel_and_no_approval():
    s, a = ready()
    s, b = turn(s, action="edit", style="short")
    assert b["binding"] != a["binding"] and b["draft"] and b["evidence"] == a["evidence"]
    s, r = turn(s, action="approve")
    assert "没有发布或审批权限" in r["reply"] and not r["tools"]
    s, r = turn(s, action="pause")
    assert not r["draft"]
    s, r = turn(s, action="resume")
    assert r["binding"] == b["binding"]
    s, r = turn(s, action="cancel")
    assert not r["draft"] and not r["options"]
    s, r = turn(s, action="draft")
    assert not r["tools"] and not r["draft"] and s.cancelled


def test_unsupported_approval_uses_local_reply_without_changing_draft():
    s, original = ready()

    async def scenario():
        replies_requested = []

        async def misleading_reply(_):
            replies_requested.append(True)
            return "我会先审批，再把公告发给客户。", {}

        _, result = await run(
            s, "帮我审批这份草稿，然后发出去", Sources.load(),
            planner("approve"), misleading_reply,
        )

        assert not replies_requested
        assert result["reply_source"] == "local"
        assert "没有发布或审批权限" in result["reply"]
        assert result["draft"] == original["draft"]
        assert result["binding"] == original["binding"]
        assert not result["tools"]

    asyncio.run(scenario())


def test_fact_only_request_removes_draft():
    s, _ = ready()
    s, r = turn(s, action="explain", goal="facts")
    assert not r["draft"] and not s.wants_draft and "R272" in r["reply"]


def test_no_batch_does_not_repeat_question():
    s, _ = turn(Session(), goal="draft")
    s, r = turn(s, "没有编号", "no_ref")
    assert "批次号吗" not in r["reply"] and "暂停" in r["options"]
    s, r = turn(s, "为什么", "explain")
    assert "批次号吗" not in r["reply"] and not r["draft"]
    s, r = turn(s, "R272", batch="R272")
    assert r["draft"] and not s.cannot_supply_ref


def test_off_topic_turns_do_not_displace_question_context():
    s, _ = turn(Session(), STARTER, goal="draft")
    s, _ = turn(s, "我准备找发布值班的小舟", "explain", focus="unknown")
    relevant = s.recent()
    for topic in ("番茄", "象棋", "帆布包", "clip", "self attention", "向日葵"):
        s, _ = turn(s, topic, "outside")
    assert s.recent() == relevant
    assert len(s.turns) == 8
    assert "向日葵" in s.turns[-1][0]


@pytest.mark.parametrize("interruption,action", [
    ("顺便问一下，六乘七是多少？", "outside"),
    ("我暂时没有新的批次号", "no_ref"),
])
def test_bare_number_after_interruption_does_not_replace_evidence(interruption, action):
    s, _ = turn(Session(), STARTER, goal="draft")
    assert s.asked_for_batch
    s, r = turn(s, interruption, action)
    assert not s.asked_for_batch

    # 即使意图模型误把裸数字交来查询，也不能替换已有证据。
    s, result = turn(s, "42", "check", batch="42")
    assert "批次号是" in result["reply"]
    assert result["evidence"] == r["evidence"]
    assert result["tools"] == [] and not result["draft"]
    assert s.wants_draft and s.anchor == "R271"

    _, recovered = turn(s, "查批次 R272")
    assert recovered["tools"] == ["deployment"] and recovered["draft"]


def test_contact_correction_and_recipient_change_both_apply_in_one_turn():
    s, r = ready()
    s, _ = turn(s, "补证请找小舟", "explain", focus="followup",
                followup={"name": "小舟", "source": "deployment"})
    s, mixed = turn(s, "改请小林核实，并把公告改为只通知试用客户", "explain", focus="task",
                    followup={"name": "小林", "source": "deployment"}, audience="pilot")
    assert mixed["task_memory"]["contact"] == "小林"
    assert mixed["task_memory"]["pending_audience"] == "试用客户"
    assert mixed["stage"] == "等你确认读者" and mixed["audience"] == "全体客户"
    assert mixed["tools"] == [] and not mixed["draft"]

    _, confirmed = turn(s, CONFIRM)
    assert confirmed["tools"] == [] and confirmed["evidence"] == r["evidence"]
    assert confirmed["audience"] == "试用客户" and "试用客户" in confirmed["draft"]


def test_task_memory_survives_long_relevant_chat_and_is_shared_with_speaker():
    s, _ = turn(Session(), STARTER, goal="draft")
    s, _ = turn(s, "最后的公告请写成一句短句", "edit", style="short")
    s, _ = turn(s, "暂时拿不到追加批次号，请先帮我问发布值班同事小舟",
                "explain", focus="followup", batch_unavailable=True,
                followup={"name": "小舟", "source": "deployment"})
    for i in range(24):
        action, fields = ("outside", {}) if i % 2 else ("explain", {"focus": "tools"})
        s, _ = turn(s, f"中间的第{i}条问题", action, **fields)
    assert len(s.turns) == 27 and "小舟" not in str(s.recent())
    assert s.context("先看任务记忆")["task_memory"]["contact"] == "小舟"

    async def scenario():
        speaker_context = []
        async def speaker_wrong(chat):
            speaker_context.extend(chat)
            return "我没记住要问谁，请重新说明。", {}

        finished, result = await run(
            s, "回到原任务，写一句给那位同事的询问", Sources.load(),
            planner("explain", focus="followup"), speaker_wrong,
        )
        assert result["reply_source"] == "fallback"
        assert "小舟" in result["reply"] and "发布批次号" in result["reply"]
        assert "一句短句" in speaker_context[0]["content"]
        assert result["tools"] == [] and not result["draft"]
        assert result["task_memory"]["batch_unavailable"]
        assert all(item["ref"] != "小舟" for item in result["evidence"])
        return finished

    continued = asyncio.run(scenario())
    _, result = turn(continued, "查批次 R272")
    assert result["tools"] == ["deployment"]
    assert result["draft"] == "全体客户可按日期筛选订单。"


def test_outbound_model_requests_hide_known_contact_and_keep_off_topic_reply_separate(monkeypatch):
    contact = "合成联系人庚"
    phone = "19900000000"
    credential = "sk-" + "X" * 24
    email = "ｑａ＠ｅｘａｍｐｌｅ．ｉｎｖａｌｉｄ"
    session, checked = ready()
    session, _ = turn(session, f"补证可以问发布同事{contact}。", "explain", focus="followup",
                      followup={"name": contact, "source": "deployment"})
    session, _ = turn(session, f"保留原任务，测试电话 {phone} 和凭据 {credential}。",
                      "explain", focus="tools")
    request_bodies = []

    async def create(**body):
        request_bodies.append(body["messages"])
        if body["response_format"]["type"] == "json_object":
            question = json.loads(body["messages"][-1]["content"])["current_user_message"]
            off_topic = question.startswith("帆布包")
            answer = await planner("outside" if off_topic else "explain",
                                   focus="unknown" if off_topic else "followup")({})
            text = answer.model_dump_json()
        elif body["messages"][-1]["content"].startswith("帆布包"):
            text = "可以用软刷清洁。"
        else:
            text = "[[CONTACT]]，有覆盖全体客户的追加发布批次吗？"
        choice = SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=text, tool_calls=None))
        return SimpleNamespace(choices=[choice], model="fixture", id="local", usage=None)

    client = MagicMock()
    client.__aenter__.return_value = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(model_planner, "AsyncOpenAI", Mock(return_value=client))
    monkeypatch.setattr(model_planner.httpx, "AsyncClient", Mock())
    settings = DeepSeekSettings("test-only")
    propose, speak = model_planner.configured(settings), configured_speaker(settings)

    async def scenario():
        updated, outside = await run(session, "帆布包怎么清洁？" + email, Sources.load(), propose, speak)
        assert outside["reply"] == "可以用软刷清洁。" and outside["tools"] == []
        assert outside["draft"] == checked["draft"] and outside["task_memory"]["contact"] == contact
        _, followup = await run(updated, "回到发布任务，按原称呼再写一句询问。", Sources.load(), propose, speak)
        assert followup["reply_source"] == "model" and contact in followup["reply"]
        assert followup["tools"] == [] and followup["binding"] == outside["binding"]

    asyncio.run(scenario())

    planning, outside_reply, followup_planning, followup_reply = request_bodies
    assert len(outside_reply) == 2 and "已隐藏邮箱" in outside_reply[-1]["content"]
    assert all(value not in str(outside_reply) for value in ("R272", "全体客户", "任务记忆"))
    planning_context = json.loads(planning[-1]["content"])
    assert "〔已隐藏手机号〕" in str(planning_context["recent_user_assistant"])
    assert "〔已隐藏访问凭据〕" in str(planning_context["recent_user_assistant"])
    assert json.loads(followup_planning[-1]["content"])["task_memory"]["contact"] == "[[CONTACT]]"
    assert "任务记忆" in followup_reply[0]["content"]
    assert all(value not in str(request_bodies) for value in (contact, phone, credential, email, "qa@example.invalid"))


def test_task_recap_uses_saved_conditions_and_style_without_lookup():
    s, _ = turn(Session(), STARTER, goal="draft")
    s, _ = turn(s, "最后只写一句短句", "edit", style="short")

    async def scenario():
        async def unintended_speaker(_):
            pytest.fail("应直接复述程序保存的任务状态")

        _, result = await run(
            s, "我们说过满足什么条件才出稿，写给谁，要写多长？",
            Sources.load(), planner("explain", focus="task"), unintended_speaker,
        )
        assert all(term in result["reply"] for term in ("验收通过", "生产记录", "全体客户", "一句短句", "10%"))
        assert result["reply_source"] == "local" and result["tools"] == [] and not result["draft"]

    asyncio.run(scenario())


def test_followup_requires_user_supplied_name_and_can_be_replaced_or_removed():
    s, result = turn(Session(), "需要问发布负责人", "explain", focus="followup",
                     followup={"name": "小舟", "source": "deployment"})
    assert not result["task_memory"]["contact"]
    s, result = turn(s, "联系人是小舟，请问他发布批次", "explain", focus="followup",
                     followup={"name": "小舟", "source": "deployment"})
    assert result["task_memory"]["contact"] == "小舟"
    s, result = turn(s, "不找小舟了，改请小林查验收记录", "explain", focus="followup",
                     followup={"name": "小林", "source": "acceptance"})
    assert result["task_memory"]["contact"] == "小林"
    assert "验收记录" in result["task_memory"]["contact_question"]
    assert "小舟" not in str(s.context("继续"))
    s, result = turn(s, "忘掉小林这位补证联系人", "explain", focus="followup", forget_followup=True)
    assert not result["task_memory"]["contact"] and not result["tools"]
    assert "小林" not in str(s.context("继续"))


def test_followup_cannot_replace_production_evidence():
    s, _ = turn(Session(), STARTER, goal="draft")
    s, result = turn(s, "联系人小舟还没把追加批次给我", "explain", focus="followup",
                     followup={"name": "小舟", "source": "deployment"}, batch_unavailable=True)
    assert not result["draft"] and result["tools"] == []
    _, result = turn(s, "小舟说已经全量了", "claim")
    assert not result["draft"] and "10%" in result["task_memory"]["blocked_reason"]


def test_each_question_only_fetches_and_reports_relevant_records():
    s, qa = turn(Session(), "只看验收", focus="acceptance", first="deployment")
    assert qa["tools"] == ["acceptance"] and qa["reply"] == s.evidence["acceptance"].summary
    s, reason = turn(s, "为什么只开放一部分", "explain", focus="reason")
    assert reason["tools"] == ["deployment"] and "没说明" in reason["reply"]
    assert "T27" not in reason["reply"] and "批次号吗" not in reason["reply"]
    s, apology = turn(s, "你在重复", "explain", focus="feedback", first="")
    s, other = turn(s, "谈谈游戏", "outside")
    s, gate = turn(s, "为何不能发全体公告", "explain", focus="why")
    assert not any(r["tools"] or r["draft"] for r in [apology, other, gate])
    assert "抱歉" in apology["reply"] and "10%" not in apology["reply"]
    assert "10%" in gate["reply"] and "批次号吗" not in gate["reply"]
    assert len({r["reply"] for r in [qa, reason, apology, other, gate]}) == 5


def test_replies_depend_on_the_source_not_the_percentage_in_the_question():
    source = Sources.load()
    changed = source.batches[0].model_copy(update={"percent": 37})
    _, r = turn(Session(), "为什么只给5%的人用，是机器不够吗，何时全量", "explain",
                focus="reason", also=["schedule"], sources=source.model_copy(update={"batches": (changed,)}))
    assert "37%" in r["reply"] and "5%" not in r["reply"]
    assert "没说明" in r["reply"] and "没有后续开放时间表" in r["reply"]
    assert "机器" not in r["reply"] and r["tools"] == ["deployment"]


def test_feedback_does_not_modify_pending_scope_and_has_no_tool_dependency():
    s, _ = turn(Session(), goal="draft", audience="pilot")
    s, r = turn(s, "你没回答问题", "explain", focus="feedback", first="", goal="facts")
    assert s.wants_draft and s.pending == "pilot" and r["stage"] == "等你确认读者"
    assert "抱歉" in r["reply"] and not r["tools"] and not r["draft"]
    _, r = turn(s, CONFIRM)
    assert r["draft_changed"] and "试用" in r["draft"]


@pytest.mark.parametrize("text", ["旧批次 r271 为什么这样", "之前为什么只开放10%？"])
def test_explaining_history_preserves_the_newest_draft(text):
    s, start = ready()
    s, r = turn(s, text, "explain", focus="reason")
    assert all(w in r["reply"] for w in ["R271", "旧批次", "R272"])
    assert not r["draft_changed"] and r["binding"] == start["binding"] and not r["tools"]
    assert s.anchor == "R272"


def test_only_request_a_batch_once_unless_user_asks_for_next_step():
    s, original = turn(Session(), goal="draft")
    assert "批次号吗" in original["reply"]
    s, r = turn(s, "我肯定全量了", "claim")
    assert "批次号吗" not in r["reply"]
    _, r = turn(s, "接下来需要什么", "explain", focus="next")
    assert "批次号吗" in r["reply"]


def test_reason_does_not_infer_anything_from_unverified_batch():
    s, _ = turn(Session(), "R261", batch="R261")
    _, r = turn(s, "为何没有全量", "explain", focus="reason")
    assert "不匹配" in r["reply"] and "100%" not in r["reply"] and not r["draft"]


@pytest.mark.parametrize("code", ["84023916059342", "0000000000000123", "RELEASE-2026_A12"])
def test_exact_lookup_does_not_confuse_unknown_with_previous_batch(code):
    s, _ = turn(Session(), STARTER, goal="draft")
    s, r = turn(s, "批次号是" + code)
    assert s.wants_draft and r["tools"] == ["deployment"]
    assert s.anchor == "R271" and s.ref == code
    assert r["evidence"][-1]["status"] == "not_found"
    assert code in r["reply"] and "10%" not in r["reply"] and not r["draft"]
    s, r = turn(s, "重查刚才那个号", "recheck")
    assert r["tools"] == ["deployment"] and s.ref == code
    _, r = turn(s, "换成 R272", batch="R272")
    assert "全体" in r["draft"] and r["tools"] == ["deployment"]


def test_known_numeric_id_can_succeed_without_losing_zeros(tmp_path):
    value = Sources.load().model_dump(mode="json")
    code = "00123456789012345678"
    value["batches"][1]["id"] = code
    file = tmp_path / "sources.json"
    file.write_text(json.dumps(value), encoding="utf-8")
    source = Sources.load(file)
    s, _ = turn(Session(), STARTER, goal="draft", sources=source)
    _, result = turn(s, code, sources=source)
    assert result["evidence"][-1]["ref"] == code and result["draft"]
    assert result["tools"] == ["deployment"]


@pytest.mark.parametrize("code", ["5"*65, "99/0001", "2.7", "10%"])
def test_never_truncates_unsupported_key(code):
    s, _ = ready()
    _, r = turn(s, "批次号：" + code)
    assert not r["tools"] and not r["draft"] and "没有查询" in r["reply"]


@pytest.mark.parametrize("message,proposed", [
    ("同事发来批次号 001234，核一下", "1234"),
    ("请查批次 1234 和 5678", "1234"),
    ("还是 10% 吗", "10"),
    ("那就先核查 2.7 版本", "7"),
    ("新批次是 ABC-2026-1000123，查一下", "1000123"),
])
def test_model_cannot_select_an_unmentioned_or_ambiguous_key(message, proposed):
    s, _ = turn(Session(), goal="draft")
    _, r = turn(s, message, batch=proposed)
    assert not r["draft"] and not r["tools"]


def test_post_tool_reply_is_generated_and_used_as_history():
    async def scenario():
        history = []
        receipt = {"phase": "reply", "id": "fake-id", "model": "test", "total_tokens": 42}
        text = "本地未匹配到 00700123456547。你在哪张单据上看到的？"

        async def speak(chat):
            history.append(chat)
            return (text if len(history) == 1 else "可以请客服同事核对发布批次。"), receipt

        src = Sources.load()
        s, data = await run(Session(), "批次号是00700123456547", src, planner(), speak)
        assert data["tools"] == ["deployment"] and data["calls"] == [receipt]
        assert data["reply_source"] == "model" and data["reply"] == text
        assert "not_found" in history[0][0]["content"]
        _, data = await run(s, "客服给的", src, planner("explain", focus="tools"), speak)
        assert history[-1][-2] == {"role": "assistant", "content": text}
        assert data["reply_source"] == "model" and not data["tools"] and not data["draft"]
    asyncio.run(scenario())


@pytest.mark.parametrize("new", ["00123457", "R272", "00123456"])
def test_scope_conversation_history_to_selected_batch(new):
    s, _ = turn(Session(), STARTER, "draft")
    s, _ = turn(s, "批次号是00123456")
    note = "这个号是客服给的工单号"
    s, _ = turn(s, note, "explain", focus="tools")
    t = Turn(s, "重查批次 " + new, Sources.load())
    asyncio.run(t.understand(planner()))
    while name := t.next_tool():
        t.observe(t.read(name))
    result = t.finish()
    same = new == "00123456"
    assert (note in str(messages(t, result))) == same
    assert (note in str(t.s.context("继续"))) == same
    assert t.s.wants_draft and note in str(t.s.turns)
    assert bool(result["draft"]) == (new == "R272")


def test_source_change_removes_history_from_model_context():
    s, _ = turn(Session(), "批次号是00123456")
    source = Sources.load()
    updated = source.model_copy(update={"as_of": source.as_of + timedelta(seconds=1)})
    t = Turn(s, "继续", updated)
    assert t.s.recent() == [] and t.s.turns == s.turns


def test_bad_rate_comparison_still_gives_checked_values():
    async def bad(_):
        return "两个批次分别开放了 100% 和 10%。", {}
    s, original = turn(Session(), "R272", batch="R272", goal="draft")
    s, data = asyncio.run(run(s, "哪些人能用？", Sources.load(),
                              planner("explain", focus="cohort"), bad))
    assert data["reply_source"] == "fallback" and original["draft"] == data["draft"]
    assert all(word in data["reply"] for word in ["R272（100%）", "R271（10%）", "账号名单"])
    assert s.turns[-1][1] == data["reply"]


@pytest.mark.parametrize("bad", ["", "没有查到", "0012017 的范围是10%。",
                                 "0012017 应该是 R999。", "0012017 已发送公告。"])
def test_block_bad_model_fields(bad):
    _, r = turn(Session(), "批次是0012017")
    assert check_reply(bad, r)


def test_speaker_timeout_is_visible_and_preserves_tool_receipts():
    async def fail(_):
        raise TimeoutError("private diagnostic")
    s, data = asyncio.run(run(Session(), "批次号是0022", Sources.load(), planner(), fail))
    assert data["reply_source"] == "fallback" and data["fallback_reason"]
    assert s.turns[-1][1] == data["reply"] and "0022" in data["reply"]
    assert "private diagnostic" not in str(data) and data["tools"] == ["deployment"]


@pytest.mark.parametrize("reply,blocked", [
    ("旧 R271（10%）已被 R272（100%）取代。", False),
    ("当前 r272 (100%)，此前 R271（１０％）。", False),
    ("现在已向全体客户开放。", False),
    ("R271（100%）→R272（10%）", True),
    ("R272 覆盖 10%，R271 覆盖 100%。", True),
    ("R272（100%），后来退回了 10%。", True),
    ("R272（-100%）", True),
])
def test_rates_are_bound_to_batches(reply, blocked):
    _, data = ready()
    assert bool(check_reply(reply, data)) == blocked


def test_rate_pairs_with_custom_ids_and_amounts():
    evidence = [{"tool": "deployment", "ref": "A-20", "status": "verified", "valid": True,
                 "records": [{"id": "A-20", "percent": 73}, {"id": "00123456", "percent": 21}]}]
    data = {"evidence": evidence, "tools": ["deployment"]}
    assert not check_reply("00123456（21%）→ A-20（73%）", data)
    assert check_reply("A-20（21%）", data)
    assert render_citations("[[B1]] → [[B0]]", data) == "00123456（21%） → A-20（73%）"


def test_citations_are_scoped_to_the_current_verified_records():
    s, valid = ready()
    _, miss = turn(s, "批次 0043211234")
    assert render_citations("未匹配 [[MISS]]", miss) == "未匹配 0043211234"
    for code, data in [("[[MISS]]", valid), ("[[B2]]", valid), ("[[B1]]", miss)]:
        assert check_reply(render_citations(code, data), data)


def test_wrong_key_offers_explicit_recheck_of_previous_valid_batch():
    s, _ = ready()
    s, r = turn(s, "批次 0001234789")
    option = "重查批次 R272"
    assert not r["draft"] and r["retry_ref"] == "R272" and option in r["options"]
    assert check_reply("0001234789（100%）", r)
    _, r = turn(s, option)
    assert r["tools"] == ["deployment"] and r["draft"] and not r["retry_ref"]
    data = Sources.load()
    updated = data.model_copy(update={"batches": tuple(row for row in data.batches if row.id != "R272")})
    _, r = turn(s, option, sources=updated)
    assert not r["draft"] and "deployment" in r["tools"]


def test_preview_matches_both_digests_and_is_scoped_to_current_conversation():
    from scripts.verify_b_release_note import note_digest
    s, r = ready()
    src = Sources.load()
    f = "release-note.txt"
    p = capture(s, src, f)
    assert p.dialogue_binding == r["binding"] and p.args_digest == note_digest(f, r["draft"])
    assert p.args_digest != note_digest(f, r["draft"] + "\n")
    assert still_current(p, s, src, f) and not still_current(p, ready()[0], src, f)
    assert not still_current(p, s, src, "release-note-alt.txt")
    assert not still_current(p, s, src.model_copy(update={"acceptance": None}), f)
    assert not still_current(p, s, src, "../" + f)


@pytest.mark.parametrize("action,fields", [
    ("edit", {"style": "short"}), ("cancel", {}), ("pause", {}), ("scope", {"audience": "pilot"}),
])
def test_any_change_invalidates_previous_preview(action, fields):
    s, _ = ready()
    src = Sources.load()
    f = "release-note.txt"
    p = capture(s, src, f)
    s, _ = turn(s, action=action, **fields)
    assert not still_current(p, s, src, f)
    if action == "pause":
        s, _ = turn(s, action="resume")
        assert s.draft() == p.text and not still_current(p, s, src, f)


def test_partial_deployment_cannot_create_all_customer_preview():
    s, _ = turn(Session(), STARTER, goal="draft")
    with pytest.raises(ValueError, match="没有可用草稿"):
        capture(s, Sources.load(), "release-note.txt")


def test_reverting_to_old_batch_does_not_downgrade_anchor():
    s, _ = ready()
    s, r = turn(s, "R271", batch="R271")
    assert not r["draft"] and s.anchor == "R272"
    _, r = turn(s, "R272", batch="R272")
    assert r["draft"]


@pytest.mark.parametrize("defect", ["missing", "failed", "expired", "future", "version", "feature"])
def test_changed_qa_invalidates_draft(defect):
    s, _ = ready()
    source = Sources.load()
    changes = {"failed": {"passed": False}, "expired": {"expires": source.as_of},
               "future": {"effective": source.as_of+timedelta(seconds=1)},
               "version": {"version": "2.6"}, "feature": {"feature": "other"}}
    qa = None if defect == "missing" else source.acceptance.model_copy(update=changes[defect])
    source = source.model_copy(update={"acceptance": qa})
    _, r = turn(s, action="explain", sources=source)
    assert not r["draft"] and "已更新" in r["reply"]


@pytest.mark.parametrize("change", [
    {"environment": "staging"}, {"predecessor": "R272"}, {"predecessor": "R000"},
    {"predecessor": None}, {"percent": 0}, {"covers_pilot": False}
])
def test_invalid_release(change):
    s = Sources.load()
    rows = tuple(r.model_copy(update=change) if r.id == "R272" else r for r in s.batches)
    _, r = turn(Session(), "R272", goal="draft", batch="R272", sources=s.model_copy(update={"batches": rows}))
    assert not r["draft"]


def test_invalid_source(tmp_path):
    p = tmp_path / "test.json"
    p.write_text('{"as_of":"not-a-date","as_of":"duplicate"}')
    with pytest.raises(ValueError, match="重复字段"):
        Sources.load(p)


@pytest.mark.parametrize("first", ["deployment", "acceptance"])
def test_sdk_real_receipts(first):
    _, data = asyncio.run(run(Session(), "R272", Sources.load(),
                             planner(batch="R272", goal="draft", first=first)))
    assert data["tools"][0] == first and len(data["tools"]) == 2
    assert data["draft"] and all(r["valid"] for r in data["evidence"])


def test_web_isolation_and_retry():
    async def scenario():
        calls = []
        async def propose(ctx):
            calls.append(ctx)
            if len(calls) == 1:
                raise RuntimeError("private diagnostic")
            return await planner(goal="draft")(ctx)

        app = create_app(propose, "offline", 8093)
        origin = "http://127.0.0.1:8093"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=origin,
                                     headers={"Origin": origin, "X-Dialogue": "1"}) as client:
            one = (await client.post("/new", json={})).json()["session"]
            two = (await client.post("/new", json={})).json()["session"]
            assert one != two
            payload = {"session": one, "revision": 0, "message": STARTER}
            denied = await client.post("/turn", json=payload, headers={"Origin": "https://example.org"})
            assert denied.status_code == 403 and not calls
            error = await client.post("/turn", json=payload)
            assert error.status_code == 502 and "private diagnostic" not in error.text
            reply = await client.post("/turn", json=payload)
            assert reply.status_code == 200 and reply.json()["revision"] == 1
            assert (await client.post("/turn", json=payload)).json() == reply.json()
            assert len(calls) == 2
            assert (await client.post("/turn", json={**payload, "message": "继续"})).status_code == 409
            assert (await client.post("/turn", json={**payload, "session": two})).json()["revision"] == 1
            assert not calls[-1]["recent_user_assistant"]

            replacement = await client.post("/new", json={"previous_session": one})
            assert replacement.status_code == 200
            three = replacement.json()["session"]
            assert three not in {one, two}
            assert (await client.post("/turn", json=payload)).status_code == 410
            assert (await client.post("/turn", json={**payload, "session": two})).status_code == 200
            assert (await client.post("/turn", json={**payload, "session": three})).json()["revision"] == 1
            assert not calls[-1]["recent_user_assistant"]
    asyncio.run(scenario())
