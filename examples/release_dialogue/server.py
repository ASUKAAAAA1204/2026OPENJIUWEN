"""仅供本机单用户试用，不连接中央服务。"""
from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .agent import SDK, run
from .conversation import Speaker
from .dialogue import STARTER, Planner, Session
from .evidence import Sources, fingerprint

TTL = 60 * 60
HERE = Path(__file__).parent


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    session: str = Field(min_length=32, max_length=80)
    revision: int = Field(ge=0)
    message: str = Field(min_length=1, max_length=500)


class NewConversation(BaseModel):
    previous_session: str | None = Field(default=None, min_length=32, max_length=80)


@dataclass
class Chat:
    session: Session = field(default_factory=Session)
    touched: float = field(default_factory=time.monotonic)
    last: dict = field(default_factory=dict)


def create_app(propose: Planner, model: str, port: int, speaker: Speaker | None = None) -> FastAPI:
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    host = f"127.0.0.1:{port}"
    chats: dict[str, Chat] = {}
    app.state.last_activity = time.monotonic()
    busy = asyncio.Lock()
    html = (HERE / "chat.html").read_text(encoding="utf-8")

    @app.middleware("http")
    async def local(request: Request, call_next):
        if request.headers.get("host") != host:
            return JSONResponse({"detail": "仅限本机"}, 403)
        if request.method == "POST":
            if (request.headers.get("origin") != "http://" + host
                    or request.headers.get("x-dialogue") != "1"):
                return JSONResponse({"detail": "请从本机页面操作"}, 403)
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 4 or int(length) > 8192:
                return JSONResponse({"detail": "输入太长"}, 413)
        response = await call_next(request)
        if request.url.path != "/ready" and response.status_code == 200:
            app.state.last_activity = time.monotonic()
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        return response

    @app.get("/")
    async def home():
        return HTMLResponse(html)

    @app.get("/ready")
    async def ready():
        return {"name": "themis-release-dialogue", "sdk": SDK, "model": model,
                "generated_replies": speaker is not None}

    @app.post("/new")
    async def new(request: NewConversation | None = None):
        if busy.locked():
            raise HTTPException(409, "已有一轮正在核查，请稍后重试。")
        if request and request.previous_session:
            chats.pop(request.previous_session, None)
        for token, chat in list(chats.items()):
            if time.monotonic() - chat.touched > TTL:
                del chats[token]
        if len(chats) >= 40:
            del chats[min(chats, key=lambda k: chats[k].touched)]
        token = secrets.token_urlsafe(32)
        chats[token] = Chat()
        return {"session": token, "starter": STARTER, "model": model, "sdk": SDK}

    @app.post("/turn")
    async def turn(m: Message):
        if busy.locked():
            raise HTTPException(409, "已有一轮正在核查，请等它完成。")
        async with busy:
            chat = chats.get(m.session)
            if not chat or time.monotonic() - chat.touched > TTL:
                chats.pop(m.session, None)
                raise HTTPException(410, "会话已过期，请点“新对话”。")
            try:
                sources = Sources.load()
            except (ValueError, OSError):
                raise HTTPException(503, "示例资料缺失或格式有误，暂停查证。") from None
            n = len(chat.session.turns)
            if m.revision != n:
                if n and m.revision == n - 1 and m.message == chat.session.turns[-1][0]:
                    if fingerprint(sources.model_dump(mode="json")) != chat.session.snapshot:
                        raise HTTPException(409, "资料已变化，请重新开始核查。")
                    return chat.last
                raise HTTPException(409, "这轮已更新，请重试原消息或新建对话。")
            if n >= 40:
                raise HTTPException(429, "本次对话已达 40 轮，请新建对话。")
            try:
                session, result = await asyncio.wait_for(
                    run(chat.session, m.message, sources, propose, speaker), timeout=45)
                if sources != Sources.load():
                    raise ValueError("查证期间来源改变")
            except Exception as error:
                print("本轮未完成", type(error).__name__, flush=True)
                raise HTTPException(502, "模型、工具或资料暂不可用。本轮未生效，请重试。") from None
            chat.session, chat.last = session, result
            chat.touched = time.monotonic()
            return result

    return app
