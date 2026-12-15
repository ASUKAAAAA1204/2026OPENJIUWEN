"""ICT 3.2 复核引擎的仓库内回归测试。

跨平台部分只覆盖 `impact_rules` 的纯函数契约；`adapter` 的私有目录断言依赖 POSIX uid，
在 Windows 上跳过。公开披露复算另需 PyMuPDF。
"""
from copy import deepcopy
import os

import pytest

from assurance_ledger.recompute import impact_rules as rules
from assurance_ledger.recompute import selftest


def test_research_scope_is_coordinate_exact():
    event = selftest.research()
    result = rules.reduce_event(event)
    assert [(r["decision_id"], r["impact_kind"], r["new_amount_minor"], r["owner_ref"])
            for r in result["affected"]] == [
        ("r1", "OUTCOME_CHANGED", 201, "owner_1"),
        ("r2", "SUPPORT_CHANGED", 201, "unassigned"),
    ]
    assert result["action"] == "HUMAN_REVIEW_ONLY"
    assert rules.reduce_event(event) == result


def test_settlement_reports_only_composition_changes():
    result = rules.reduce_event(selftest.settlement())
    assert [(r["decision_id"], r["impact_kind"], r["new_amount_minor"])
            for r in result["affected"]] == [("s1", "OUTCOME_CHANGED", 199)]


def test_withdrawal_never_infers_a_counterfactual_amount():
    cases = {
        "research": ("ANCHOR_WITHDRAWN",
                     "corrected_sha256 corrected_page notice_sha256 notice_page new_amount_minor",
                     "VALID_CELL_ATTESTATION"),
        "settlement": ("COVERAGE_WITHDRAWN", "new_rows", "FULL_PERIOD_LEDGER"),
    }
    for name, (change, drop, missing) in cases.items():
        event = deepcopy(getattr(selftest, name)())
        event["source"]["change"] = change
        for field in drop.split():
            del event["source"][field]
        affected = rules.reduce_event(selftest.signless(event))["affected"]
        assert [(r["impact_kind"], r["new_amount_minor"], r["minimal_missing"])
                for r in affected] == [("REVIEW_REQUIRED", None, [missing])] * 2


def test_input_field_set_is_strict():
    event = deepcopy(selftest.research())
    event["permit_payment"] = True
    with pytest.raises(rules.Pending):
        rules.reduce_event(event)


def test_float_amounts_are_rejected_as_not_minor_units():
    event = deepcopy(selftest.research())
    payload = rules.canonical(event).replace('"old_amount_minor":210', '"old_amount_minor":210.0')
    with pytest.raises(rules.Pending):
        rules.unpack(payload.encode("utf-8"))


def test_replaced_evidence_with_same_content_is_support_changed():
    event = deepcopy(selftest.research())
    event["source"]["new_amount_minor"] = 210
    kinds = [r["impact_kind"] for r in rules.reduce_event(selftest.signless(event))["affected"]]
    assert kinds == ["SUPPORT_CHANGED"] * 2


def test_same_anchor_and_same_content_has_no_impact():
    event = deepcopy(selftest.research())
    event["source"].update(new_amount_minor=210, corrected_sha256="1" * 64, corrected_page=7)
    assert not rules.reduce_event(selftest.signless(event))["affected"]


def test_permutation_and_repeat_are_not_replacement_impact():
    event = deepcopy(selftest.settlement())
    event["source"]["new_rows"] = list(reversed(event["source"]["old_rows"])) * 2
    assert not rules.reduce_event(selftest.signless(event))["affected"]


def test_split_payment_ids_and_offsetting_amounts_are_support_changed():
    for rows in ([selftest.line("a", "05", 30), selftest.line("b", "05", 20),
                  selftest.line("s", "10", 50)],
                 [selftest.line("p", "05", 48), selftest.line("s", "10", 52)]):
        event = deepcopy(selftest.settlement())
        event["source"]["new_rows"] = rows
        kinds = [r["impact_kind"] for r in rules.reduce_event(selftest.signless(event))["affected"]]
        assert kinds == ["SUPPORT_CHANGED"] * 2


@pytest.mark.parametrize("field", ["source_digest", "history_digest"])
def test_tampered_digest_is_rejected(field):
    event = deepcopy(selftest.research())
    event[field] = "9" * 64
    with pytest.raises(rules.Pending):
        rules.reduce_event(event)


def test_duplicate_json_key_is_rejected():
    payload = b'{"revision":9,' + selftest.dump(selftest.research())[1:]
    with pytest.raises(rules.Pending):
        rules.unpack(payload)


REJECTIONS = [
    ("duplicate id conflict",
     lambda e: e["source"]["new_rows"].append(selftest.line("p", "06", 50))),
    ("currency", lambda e: e["source"].update(currency="USD")),
    ("incomplete coverage", lambda e: e["source"].update(to_date="2026-04-12")),
    ("boolean amount", lambda e: e["source"]["new_rows"][0].update(amount_minor=True)),
    ("unknown event field", lambda e: e.update(permit_payment=True)),
    ("ambiguous owner", lambda e: e["assignment"].update(unrelated="someone")),
    ("contradictory history",
     lambda e: e["history"][0]["prior"].update(amount_minor=230)),
    ("unknown rule kind", lambda e: e["history"][0]["rule"].update(kind="GTE")),
    ("duplicate prior decision", lambda e: e["history"].append(e["history"][0])),
]


@pytest.mark.parametrize("label,change", REJECTIONS, ids=[c[0] for c in REJECTIONS])
def test_out_of_scope_inputs_raise_pending(label, change):
    event = deepcopy(selftest.settlement())
    change(event)
    with pytest.raises(rules.Pending):
        rules.reduce_event(selftest.signless(event))


@pytest.mark.skipif(not hasattr(os, "geteuid"),
                    reason="adapter 的私有目录断言依赖 POSIX uid")
def test_adapter_selftest_on_posix(tmp_path):
    selftest.main(tmp_path)


def test_public_correction_case_matches_the_notice():
    pytest.importorskip("pymupdf")
    from scripts.ict32_case import build

    event = build(rules)
    result = rules.reduce_event(event)
    assert [(r["decision_id"], r["impact_kind"], r["owner_ref"])
            for r in result["affected"]] == [
        ("screen", "OUTCOME_CHANGED", "demo-reviewer"),
        ("watch", "SUPPORT_CHANGED", "unassigned"),
    ]
    assert {r["new_amount_minor"] for r in result["affected"]} == {100341131027}
