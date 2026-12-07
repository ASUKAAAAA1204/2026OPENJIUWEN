"""Owner-scoped Agent conversations and persisted round references."""
import json
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field

from ...auth import rbac
from ...ledger.canonical import utc_iso
from ...runs import execution, idempotency, lifecycle
from ..deps import platform_state, read_db, require_auth, require_csrf, require_idempotency
from ..errors import ApiError
from ..schemas.contracts import Framework, StrictModel

router = APIRouter(prefix="/api/v27/conversations", tags=["conversations"])


class ConversationCreate(StrictModel):
    request_id: str = Field(min_length=1, max_length=160)
    title: str = Field(min_length=1, max_length=160)
    framework: Framework
    workspace_id: str = Field(min_length=1, max_length=160)
    skill_id: str = Field(min_length=1, max_length=160)
    skill_version: str = Field(min_length=1, max_length=160)
    expected_context_revision: str = Field(min_length=1, max_length=160)


@router.post("")
def create(request: Request, body: ConversationCreate):
    user = require_csrf(request).user
    if not rbac.can_create_run(user):
        raise ApiError(403, "FORBIDDEN", "当前账号不能创建 Agent 会话")
    if require_idempotency(request) != body.request_id:
        raise ApiError(422, "IDEMPOTENCY_REQUIRED", "Idempotency-Key 必须等于 request_id")
    title = body.title.strip()
    if not title:
        raise ApiError(422, "VALIDATION_FAILED", "会话名称不能为空")
    owner = user["user_id"]
    state = platform_state(request)
    scope = f"agent-conversation:create:{owner}"
    digest = idempotency.fingerprint(body.model_dump())

    def record(db):
        previous = idempotency.lookup(db, scope, body.request_id)
        if previous is not None:
            idempotency.require_same(previous, digest)
            return idempotency.cached_response(previous)
        context = lifecycle.run_context(db, state.config, user)
        if context["revision"] != body.expected_context_revision:
            raise ApiError(409, "CONTEXT_CHANGED", "运行配置已变化，请刷新")
        if not any(item["id"] == body.workspace_id for item in context["workspaces"]):
            raise ApiError(422, "VALIDATION_FAILED", "未知工作目录")
        if not any((item["id"], item["version"]) == (body.skill_id, body.skill_version)
                   for item in context["skills"]):
            raise ApiError(422, "VALIDATION_FAILED", "未知 Skill 或版本")
        if not any(item["name"] == body.framework and item["available"] for item in context["frameworks"]):
            raise ApiError(409, "FRAMEWORK_UNAVAILABLE", "当前框架不可用")
        now = utc_iso()
        item = dict(conversation_id=f"CONV-{uuid4().hex}", title=title,
                    framework=body.framework, workspace_id=body.workspace_id, skill_id=body.skill_id,
                    skill_version=body.skill_version, created_at=now, updated_at=now)
        db.execute(
            "INSERT INTO agent_conversations(conversation_id,owner_user_id,title,framework,"
            "workspace_id,skill_id,skill_version,created_at,updated_at) "
            "VALUES(:conversation_id,:owner,:title,:framework,:workspace_id,:skill_id,"
            ":skill_version,:created_at,:updated_at)", dict(item, owner=owner))
        response = {"source": "ledger", "conversation": item}
        idempotency.remember(db, scope, body.request_id, digest, response)
        return response

    return state.writer.call(record)


_COLUMNS = "conversation_id,title,framework,workspace_id,skill_id,skill_version,created_at,updated_at"


def _latest_round(db, conversation_id: str):
    return db.execute(
        "SELECT r.ordinal,r.turn_id,t.status FROM agent_conversation_rounds r "
        "JOIN turns t ON t.turn_id=r.turn_id WHERE r.conversation_id=? "
        "ORDER BY r.ordinal DESC LIMIT 1", (conversation_id,)).fetchone()


def _can_follow_up(db, previous) -> bool:
    return (previous is None or previous["status"] in ("completed", "failed", "cancelled")
            or (previous["status"] in ("unknown", "review")
                and lifecycle.reviewed_no_effect(db, previous["turn_id"])))


class ConversationSend(StrictModel):
    request_id: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=2000)


# 历史窗口：只取最近若干条完整轮次，字符数上限按内容累计，保证同输入同结果。
MAX_HISTORY_MESSAGES = 20
MAX_HISTORY_CHARS = 8000


def _assistant_text(db, turn_id: str) -> str:
    rows = db.execute(
        "SELECT payload FROM turn_events WHERE turn_id=? AND type='assistant_delta' ORDER BY seq",
        (turn_id,)).fetchall()
    parts = []
    for row in rows:
        try:
            item = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        text = item.get("text") if isinstance(item, dict) else None
        if isinstance(text, str) and text:
            parts.append(text)
    return "".join(parts)


def _tool_names(db, turn_id: str) -> list[str]:
    rows = db.execute(
        "SELECT payload FROM turn_events WHERE turn_id=? AND type='tool_intent' ORDER BY seq",
        (turn_id,)).fetchall()
    names = []
    for row in rows:
        try:
            item = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        name = item.get("tool_name") if isinstance(item, dict) else None
        if isinstance(name, str) and name and name not in names:
            names.append(name)
    return names


def _history(db, conversation_id: str) -> list[tuple[str, str]]:
    """已完成的轮次按原顺序组成历史；失败或未出正文的轮次不进入模型输入。"""
    rows = db.execute(
        "SELECT r.user_text,r.turn_id,t.status FROM agent_conversation_rounds r "
        "JOIN turns t ON t.turn_id=r.turn_id WHERE r.conversation_id=? "
        "ORDER BY r.ordinal", (conversation_id,)).fetchall()
    messages: list[tuple[str, str]] = []
    for row in rows:
        if row["status"] != "completed":
            continue
        answer = _assistant_text(db, row["turn_id"]).strip()
        tools = _tool_names(db, row["turn_id"])
        if tools:
            note = "（本轮工具：" + "、".join(tools) + "）"
            answer = f"{answer}\n{note}" if answer else note
        if not answer:
            continue
        messages.append(("user", row["user_text"]))
        messages.append(("assistant", answer))
    kept: list[tuple[str, str]] = []
    chars = 0
    for role, content in reversed(messages):
        if len(kept) >= MAX_HISTORY_MESSAGES or chars + len(content) > MAX_HISTORY_CHARS:
            break
        kept.append((role, content))
        chars += len(content)
    kept.reverse()
    while kept and kept[0][0] == "assistant":
        kept.pop(0)
    return kept


@router.post("/{conversation_id}/rounds")
def send(conversation_id: str, request: Request, body: ConversationSend):
    user = require_csrf(request).user
    if require_idempotency(request) != body.request_id:
        raise ApiError(422, "IDEMPOTENCY_REQUIRED", "Idempotency-Key 必须等于 request_id")
    message = body.text.strip()
    if not message:
        raise ApiError(422, "VALIDATION_FAILED", "消息不能为空")
    state = platform_state(request)
    scope = f"agent-conversation:send:{conversation_id}"
    digest = idempotency.fingerprint(body.model_dump())

    def enqueue(db):
        item = db.execute(
            "SELECT * FROM agent_conversations WHERE conversation_id=? AND owner_user_id=?",
            (conversation_id, user["user_id"])).fetchone()
        if item is None:
            raise ApiError(404, "CONVERSATION_NOT_FOUND", "会话不存在")
        if not rbac.can_create_run(user):
            raise ApiError(403, "FORBIDDEN", "当前账号不能发起 Agent 轮次")
        cached = idempotency.lookup(db, scope, body.request_id)
        if cached is not None:
            idempotency.require_same(cached, digest)
            return idempotency.cached_response(cached)
        previous = _latest_round(db, conversation_id)
        if not _can_follow_up(db, previous):
            raise ApiError(409, "CONVERSATION_BUSY", "上一轮仍在执行或结果待复核")
        ordinal = previous["ordinal"] + 1 if previous is not None else 1
        history = _history(db, conversation_id)
        context = lifecycle.run_context(db, state.config, user)
        run_key = f"CONV-RUN-{uuid4().hex}"
        created = lifecycle.create_run(
            state.writer, state.store, state.config, user=user, request_id=run_key,
            payload={"task_id": run_key, "title": message, "workspace_id": item["workspace_id"],
                     "framework": item["framework"], "skill_id": item["skill_id"],
                     "skill_version": item["skill_version"], "expected_context_revision": context["revision"]},
            connection=db)
        run_id = created["snapshot"]["run"]["id"]
        revision = execution.execution_state(db, lifecycle.require_run(db, run_id), 1)["revision"]
        start = execution.start_turn(
            state.writer, state.config, user=user, run_id=run_id,
            payload={"expected_segment": 1, "expected_execution_revision": revision},
            request_id=run_key, connection=db)
        turn = start["turn"]
        db.execute("INSERT INTO agent_conversation_rounds VALUES(?,?,?,?,?,?,?,?)",
                   (conversation_id, ordinal, body.request_id, digest, message,
                    run_id, turn["turn_id"], turn["created_at"]))
        db.execute(
            "INSERT INTO agent_conversation_contexts(turn_id,conversation_id,messages_json,created_at) "
            "VALUES(?,?,?,?)",
            (turn["turn_id"], conversation_id,
             json.dumps([{"role": role, "content": content} for role, content in history],
                        ensure_ascii=False),
             turn["created_at"]))
        db.execute("UPDATE agent_conversations SET updated_at=? WHERE conversation_id=?",
                   (turn["created_at"], conversation_id))
        result = {"source": "ledger", "conversation_id": conversation_id, "ordinal": ordinal,
                  "run_id": run_id, "turn_id": turn["turn_id"], "created_at": turn["created_at"],
                  "execution": {"request_id": run_key, "expected_segment": 1,
                                "expected_execution_revision": revision}}
        idempotency.remember(db, scope, body.request_id, digest, result)
        return result

    return state.writer.call(enqueue, intent=True)


@router.get("")
def list_conversations(request: Request, db=Depends(read_db),
                       limit: int = Query(default=50, ge=1, le=100),
                       offset: int = Query(default=0, ge=0, le=100000)):
    owner = require_auth(request).user["user_id"]
    rows = db.execute(f"SELECT {_COLUMNS} FROM agent_conversations WHERE owner_user_id=? "
                      "ORDER BY updated_at DESC, conversation_id LIMIT ? OFFSET ?",
                      (owner, limit + 1, offset)).fetchall()
    return {"source": "ledger", "items": [dict(row) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None}


@router.get("/{conversation_id}")
def read_conversation(conversation_id: str, request: Request, db=Depends(read_db),
                      limit: int = Query(default=20, ge=1, le=50),
                      before: int | None = Query(default=None, ge=1)):
    user = require_auth(request).user
    conversation = db.execute(f"SELECT {_COLUMNS} FROM agent_conversations "
                     "WHERE conversation_id=? AND owner_user_id=?", (conversation_id, user["user_id"])).fetchone()
    if conversation is None:
        raise ApiError(404, "CONVERSATION_NOT_FOUND", "会话不存在")
    query = ("SELECT r.ordinal,r.user_text,r.run_id,r.turn_id,r.created_at,t.status,"
             "t.request_id AS execution_request_id,t.segment,t.expected_revision "
             "FROM agent_conversation_rounds r JOIN turns t ON t.turn_id=r.turn_id "
             "WHERE r.conversation_id=?")
    args = [conversation_id]
    if before is not None:
        query += " AND r.ordinal<?"
        args.append(before)
    rounds = db.execute(query + " ORDER BY r.ordinal DESC LIMIT ?", (*args, limit + 1)).fetchall()
    history = []
    for row in reversed(rounds[:limit]):
        item = dict(row)
        event_rows = db.execute(
            "SELECT payload FROM turn_events WHERE turn_id=? AND type IN "
            "('assistant_delta','tool_intent','approval_requested','tool_result',"
            "'turn_completed','turn_failed','turn_cancel_requested') "
            "ORDER BY seq DESC LIMIT 41", (row["turn_id"],)).fetchall()
        item["events"] = [json.loads(event["payload"]) for event in reversed(event_rows[:40])]
        item["events_truncated"] = len(event_rows) > 40
        history.append(item)
    return {"source": "ledger", "conversation": dict(conversation),
            "can_send": rbac.can_create_run(user) and _can_follow_up(db, _latest_round(db, conversation_id)),
            "rounds": history,
            "next_before": rounds[limit - 1]["ordinal"] if len(rounds) > limit else None}
