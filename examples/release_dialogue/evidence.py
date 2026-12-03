"""核对只读样本。生产日报是起点，补发批次必须能追溯到它。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .references import KEY

SOURCE = Path(__file__).with_name("sources.json")
FEATURE = "order-date-filter"
VERSION = "2.7"


def fingerprint(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    id: str = Field(pattern=f"^{KEY}$")
    feature: str
    version: str
    effective: datetime
    expires: datetime

    def problem(self, now: datetime) -> str:
        if self.feature != FEATURE or self.version != VERSION:
            return f"{self.id} 的功能或版本不匹配，不能证明 {VERSION} 版订单日期筛选的状态。"
        if not self.effective <= now < self.expires:
            return f"{self.id} 在本次核查时间尚未生效或已经到期。"
        return ""


class Acceptance(Record):
    id: str = Field(pattern=r"^T[0-9]{1,8}$")
    passed: bool


class Batch(Record):
    environment: str
    percent: int = Field(ge=0, le=100)
    covers_pilot: bool
    predecessor: str | None = Field(pattern=f"^{KEY}$")


@dataclass(frozen=True)
class Result:
    tool: str
    reference: str
    summary: str
    records: tuple[Record, ...]
    valid: bool

    def public(self) -> dict:
        facts = [record.model_dump(mode="json") for record in self.records]
        status = "verified" if self.valid else ("invalid" if self.records else "not_found")
        return {"tool": self.tool, "ref": self.reference, "summary": self.summary, "status": status,
                "records": facts, "valid": self.valid, "digest": fingerprint(facts)}


class Sources(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    as_of: datetime
    acceptance: Acceptance | None
    daily: str = Field(pattern=f"^{KEY}$")
    batches: tuple[Batch, ...]

    @classmethod
    def load(cls, path: Path = SOURCE) -> Sources:
        def unique(pairs):
            obj = {}
            for k, value in pairs:
                if k in obj:
                    raise ValueError("来源包含重复字段")
                obj[k] = value
            return obj

        raw = path.read_text(encoding="utf-8")
        json.loads(raw, object_pairs_hook=unique)
        sources = cls.model_validate_json(raw)
        rows = list(sources.batches) + ([sources.acceptance] if sources.acceptance else [])
        if len({r.id for r in rows}) != len(rows):
            raise ValueError("重复的证据编号")
        if sources.as_of.utcoffset() is None or any(
            r.effective.utcoffset() is None or r.expires.utcoffset() is None for r in rows
        ):
            raise ValueError("来源时间缺少时区")
        return sources

    def qa(self) -> Result:
        row = self.acceptance
        if not row:
            return Result("acceptance", "—", "找不到本版的验收记录。", (), False)
        problem = row.problem(self.as_of)
        if not row.passed:
            problem = problem or f"验收单 {row.id} 未通过。"
        return Result("acceptance", row.id, problem or f"验收单 {row.id} 已通过。", (row,), not problem)

    def release(self, ref: str, anchor: str | None = None) -> Result:
        rows = {row.id: row for row in self.batches}
        chain: list[Batch] = []
        key = ref

        def fail(reason: str) -> Result:
            return Result("deployment", ref, reason, tuple(chain), False)

        while True:
            row = rows.get(key)
            if not row:
                return fail(f"本地示例发布台账未匹配到 {key}，无法据此判断开放范围。")
            problem = row.problem(self.as_of)
            previous = chain[-1] if chain else None
            chain.append(row)
            if problem:
                return fail(problem)
            if row.environment != "production":
                return fail(f"{key} 不属于生产环境。")
            if row.percent == 100 and not row.covers_pilot:
                return fail(f"{key} 声称全量却未包含试用客户，记录内部存在矛盾。")
            if previous and row.effective >= previous.effective:
                return fail("批次生效时间与取代顺序冲突。")
            if key == self.daily:
                break
            if not row.predecessor or len(chain) > len(rows):
                return fail(f"{ref} 与日报 {self.daily} 缺少取代关系，无法认定应该采用哪份。")
            key = row.predecessor
        if anchor and anchor not in {r.id for r in chain}:
            return fail(f"{ref} 未取代此前核实的 {anchor}，不能据此更改开放范围。")
        new = chain[0]
        summary = f"生产批次 {new.id} 已生效，开放范围为 {new.percent}%。"
        if 0 < new.percent < 100 and new.covers_pilot:
            summary += "包含本轮试用客户。"
        if len(chain) > 1:
            summary += f"它取代了 {chain[1].id}（{chain[1].percent}%）。"
        return Result("deployment", ref, summary, tuple(chain), True)
