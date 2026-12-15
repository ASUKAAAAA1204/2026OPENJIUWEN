"""ICT 3.2 public filing rehearsal; frozen inputs live in fixtures/ict32 and the engine in src/.

Run from the repository root: python -B scripts/ict32_case.py
"""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import tempfile

import pymupdf

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "fixtures" / "ict32"
MANIFEST = FIXTURES / "frozen" / "FROZEN-INPUTS.json"
REPORTS = FIXTURES / "public"
MONEY = r"(-?\d{1,3}(?:,\d{3})*\.\d{2})"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_page(doc, page, reports):
    data = (reports / doc["filename"]).read_bytes()
    require(sha256(data).hexdigest() == doc["sha256"], doc["filename"])
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        return " ".join(pdf[page - 1].get_text().split())


def amounts(text, count):
    row, = re.findall("其中：营业收入 " + " ".join([MONEY] * count) + r"(?= |$)", text)
    return tuple(int(Decimal(x.replace(",", "")) * 100) for x in row)


def build(rules, manifest=None, reports=None):
    frozen = json.loads(Path(manifest or MANIFEST).read_bytes())
    reports = Path(reports or REPORTS)
    docs = {Path(d["filename"]).stem: d for d in frozen["public_documents"]}
    rows = []
    for name in ("original", "corrected"):
        text = read_page(docs[name], 128, reports)
        require("贵州振华风光半导体股份有限公司2024 年年度报告" in text, name)
        table = text.split("合并利润表", 1)[1]
        require("2024 年度 2023 年度" in table and "币种：人民币" in table, name)
        rows.append(amounts(table, 2))
    (old, comparative), (new, previous) = rows
    notice = read_page(docs["notice"], 2, reports)
    section = notice.split("对合并利润表的影响：2024 年度", 1)[1]
    require("调整前金额 调整金额 调整后金额" in section, "notice columns")
    before, delta, after = amounts(section, 3)
    require((old, new) == (before, after) and old + delta == new, "correction mismatch")
    require(comparative == previous, "comparative changed; reassess scope")
    coord = dict(issuer="688439", filing_year=2024, basis="GROUP", table="INCOME_STATEMENT",
                 metric="OPERATING_REVENUE", period=2024, currency="CNY")
    source = dict(change="VERIFIED_CORRECTION", coordinate=coord,
                  anchor_sha256=docs["original"]["sha256"], prior_page=128, old_amount_minor=old,
                  corrected_sha256=docs["corrected"]["sha256"], corrected_page=128,
                  notice_sha256=docs["notice"]["sha256"], notice_page=2, new_amount_minor=new)
    history = []
    for key, year, threshold, value in [
        ("screen", 2024, 105000000000, old), ("watch", 2024, 100000000000, old),
        ("comparison", 2023, 105000000000, comparative)
    ]:
        history.append(dict(decision_id=key, as_of="2025-05-06", author_ref="demo-analyst",
            rule=dict(kind="GTE", coordinate=dict(coord, period=year), threshold_minor=threshold),
            prior=dict(amount_minor=value, passed=value >= threshold)))
    return dict(scenario="research", event_id="demo-688439-fy2024", revision=1, source=source,
                source_digest=rules.digest(source), history=history, history_digest=rules.digest(history),
                assignment={"screen": "demo-reviewer"})


def main():
    sys.path.insert(0, str(REPO / "src"))
    from assurance_ledger.recompute import impact_rules as rules
    event = build(rules)
    result = rules.reduce_event(event)
    require([(r["decision_id"], r["impact_kind"], r["owner_ref"]) for r in result["affected"]]
            == [("screen", "OUTCOME_CHANGED", "demo-reviewer"),
                ("watch", "SUPPORT_CHANGED", "unassigned")], "unexpected review scope")
    require(result["action"] == "HUMAN_REVIEW_ONLY", "action")
    require(rules.digest(event["history"]) == event["history_digest"], "history modified")
    require(rules.reduce_event(event) == result, "unstable review ids")
    out = Path(tempfile.mkdtemp(prefix="ict32-case-"))
    for filename, obj in [("event", event), ("review", result)]:
        (out / (filename + ".json")).write_text(rules.canonical(obj), encoding="utf8")
    print(out)
    print(rules.canonical(result))


if __name__ == "__main__":
    main()
