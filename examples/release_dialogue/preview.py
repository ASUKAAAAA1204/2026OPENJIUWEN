"""仅供离线比较的草稿快照。它不代表授权，不连接审批队列或执行器。"""
from __future__ import annotations

import re
from dataclasses import dataclass

from assurance_ledger.ledger.canonical import digest_json

from .dialogue import FACT, Session
from .evidence import Sources, fingerprint


@dataclass(frozen=True)
class Preview:
    conversation: str
    revision: int
    audience: str
    filename: str
    text: str
    sources_digest: str
    dialogue_binding: str
    args_digest: str


def capture(session: Session, sources: Sources, filename: str) -> Preview:
    """对照当前样本重算。此示例只接受 release-note 系列文件名。"""
    if not re.fullmatch(r"release-note(?:-[a-z0-9]{1,24})?\.txt", filename):
        raise ValueError("目标文件不属于本地演示范围")
    snapshot = fingerprint(sources.model_dump(mode="json"))
    if snapshot != session.snapshot:
        raise ValueError("资料已变化，请重新核查")
    text = session.draft()
    if not session.turns or not text:
        raise ValueError("当前没有可用草稿")
    rows = [session.evidence[key].public() for key in FACT]
    latest = [sources.qa().public(), sources.release(session.ref or sources.daily, session.anchor).public()]
    if rows != latest or not all(r["valid"] for r in latest):
        raise ValueError("草稿与当前查证依据不一致")
    return Preview(
        session.preview_id, len(session.turns), session.audience, filename, text, snapshot,
        fingerprint([session.audience, text, rows]),
        digest_json({"path": filename, "content": text}),
    )


def still_current(preview: Preview, session: Session, sources: Sources, filename: str) -> bool:
    try:
        return preview == capture(session, sources, filename)
    except ValueError:
        return False
