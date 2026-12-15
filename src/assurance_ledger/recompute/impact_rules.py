"""D32-002 v2. R1 single-event input; no credentials, dispatch, mutation of prior facts or payment."""
from datetime import date
from hashlib import sha256
import json
import re


class Pending(Exception):
    """An error here is an observable request for manual reconciliation, NOT an empty queue."""


def check(ok, reason="输入范围或字段"):
    if not ok:
        raise Pending(reason)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def unpack(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            check(key not in result, "字段重复")
            result[key] = value
        return result

    def not_integer(_):
        raise Pending("须用整数分")

    check(0 < len(raw) <= 4 * 1024 * 1024, "输入长度")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_float=not_integer,
                      parse_constant=not_integer)


def shape(value, fields):
    check(type(value) is dict and value.keys() == set(fields.split()))


def identifier(value):
    check(type(value) is str and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", value))
    return value


def number(x, low=0, high=2**53-1):
    check(type(x) is int and low <= x <= high, "整数分、数量或版本范围")
    return x


def day(text):
    check(type(text) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text), "期间")
    return date.fromisoformat(text)


def sha_field(value):
    check(type(value) is str and re.fullmatch("[a-f0-9]{64}", value), "证据指纹")
    return value


def coordinate(c):
    shape(c, "issuer filing_year basis table metric period currency")
    identifier(c["issuer"])
    number(c["filing_year"], 1901, 2199)
    number(c["period"], c["filing_year"] - 1, c["filing_year"])
    check(c["basis"] in ("GROUP", "PARENT") and c["table"] == "INCOME_STATEMENT"
          and c["metric"] in ("OPERATING_REVENUE", "TOTAL_OPERATING_REVENUE") and c["currency"] == "CNY")


def outcome(passed, now, amount):
    return ("SUPPORT_CHANGED" if passed == now else "OUTCOME_CHANGED", [], amount)


def research(source):
    correction = source.get("change") == "VERIFIED_CORRECTION"
    check(correction or source.get("change") == "ANCHOR_WITHDRAWN")
    shape(source, "change coordinate anchor_sha256 prior_page old_amount_minor" +
          (" corrected_sha256 corrected_page notice_sha256 notice_page new_amount_minor" if correction else ""))
    coordinate(source["coordinate"])
    old = number(source["old_amount_minor"])
    anchor = sha_field(source["anchor_sha256"])
    page = number(source["prior_page"], 1, 100000)
    if correction:
        fresh = sha_field(source["corrected_sha256"])
        sha_field(source["notice_sha256"])
        number(source["notice_page"], 1, 100000)
        fresh_page = number(source["corrected_page"], 1, 100000)
        new = number(source["new_amount_minor"])
        check(fresh != anchor or (page == fresh_page and new == old), "同一原件发生冲突")

    def impact(decision):
        r, p = decision["rule"], decision["prior"]
        shape(r, "kind coordinate threshold_minor")
        check(r["kind"] == "GTE")
        coordinate(r["coordinate"])
        threshold = number(r["threshold_minor"])
        amount = number(p["amount_minor"])
        check(p["passed"] == (amount >= threshold), "原判与规则不一致")
        if r["coordinate"] != source["coordinate"]:
            return None
        check(amount == old, "原判与证据不相符")
        if not correction:
            return "REVIEW_REQUIRED", ["VALID_CELL_ATTESTATION"], None
        if anchor == fresh:
            return None
        return outcome(p["passed"], new >= threshold, new)
    return impact


def ledger(rows, start, end):
    check(type(rows) is list and len(rows) <= 20000, "账本覆盖范围")
    paid = {}
    for row in rows:
        shape(row, "payment_id paid_at amount_minor")
        key = identifier(row["payment_id"])
        datum = day(row["paid_at"]), number(row["amount_minor"])
        check(start <= datum[0] <= end, "实付超出覆盖期")
        check(paid.setdefault(key, datum) == datum, "同笔编号在一册内冲突")
    number(sum(item[1] for item in paid.values()))
    return paid


def settlement(source):
    replace = source.get("change") == "REPLACE_COVERAGE"
    check(replace or source.get("change") == "COVERAGE_WITHDRAWN")
    shape(source, "change contract_id currency from_date to_date old_rows" + (" new_rows" if replace else ""))
    identifier(source["contract_id"])
    start, end = day(source["from_date"]), day(source["to_date"])
    check(start <= end and source["currency"] == "CNY", "覆盖期或币种")
    before = ledger(source["old_rows"], start, end)
    if replace:
        after = ledger(source["new_rows"], start, end)

    def impact(decision):
        r, p = decision["rule"], decision["prior"]
        shape(r, "kind contract_id assessed_minor retention_minor draft_minor")
        check(r["kind"] == "DRAFT_LTE_CAP")
        draft = number(r["draft_minor"])
        base = number(r["assessed_minor"]) - number(r["retention_minor"])
        check(base >= 0, "留置金额高于审定金额")
        check(p["passed"] == (draft <= number(p["amount_minor"], -(2**53-1))), "原判与规则不一致")
        if identifier(r["contract_id"]) != source["contract_id"]:
            return None
        cutoff = day(decision["as_of"])
        check(start <= cutoff <= end, "覆盖期间不全")
        if not replace:
            # Withdrawal cannot establish a counterfactual amount, including zero.
            return "REVIEW_REQUIRED", ["FULL_PERIOD_LEDGER"], None
        old = {k:v for k,v in before.items() if v[0] <= cutoff}
        new = {k:v for k,v in after.items() if v[0] <= cutoff}
        check(p["amount_minor"] == base - sum(x[1] for x in old.values()), "原判与旧册不符")
        if old == new:
            return None
        cap = base - sum(x[1] for x in new.values())
        return outcome(p["passed"], draft <= cap, cap)
    return impact


def reduce_event(event):
    shape(event, "scenario event_id revision source_digest history_digest source history assignment")
    event_id = identifier(event["event_id"])
    revision = number(event["revision"], 1)
    domain = event["scenario"]
    check(domain in ("research", "settlement"))
    check(type(event["source"]) is dict and type(event["assignment"]) is dict)
    history = event["history"]
    check(type(history) is list and 1 <= len(history) <= 2000, "历史范围未核定")
    for field in ("source", "history"):
        check(sha_field(event[field+"_digest"]) == digest(event[field]), "来源或历史摘要不一致")
    assess = (research if domain == "research" else settlement)(event["source"])
    seen, changed = set(), []
    for row in history:
        shape(row, "decision_id as_of rule prior author_ref")
        identifier(row["author_ref"])
        day(row["as_of"])
        did = identifier(row["decision_id"])
        check(did not in seen, "原判标识重复")
        seen.add(did)
        shape(row["prior"], "amount_minor passed")
        check(type(row["prior"]["passed"]) is bool)
        change = assess(row)
        if change:
            kind, missing, counterfactual = change
            changed.append(dict(decision_id=did, impact_kind=kind, minimal_missing=missing,
                                owner_ref=event["assignment"].get(did, "unassigned"),
                                review_id=digest(["local-review-v2",domain,event_id,revision,did]),
                                new_amount_minor=counterfactual))
    for did, owner in event["assignment"].items():
        check(did in seen, "分派表包含范围外原判")
        identifier(owner)
    return dict(event_id=event_id, revision=revision, source_digest=event["source_digest"],
                history_digest=event["history_digest"], action="HUMAN_REVIEW_ONLY", affected=changed)
