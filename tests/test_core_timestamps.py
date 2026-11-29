from datetime import datetime, timezone

import pytest

from assurance_ledger.core.cost import AcceptWithGrade
from assurance_ledger.core.ledger_entry import DebtItem, Decision


@pytest.mark.parametrize(("model", "arguments", "field"), [
    (DebtItem, {"claim_id": "c1", "type": "structural", "reason_code": "NO_LOCATOR"}, "recorded_at"),
    (Decision, {"action": "release"}, "made_at"),
    (AcceptWithGrade, {"reason_code": "BUDGET_EXHAUSTED", "budget_snapshot": {}}, "recorded_at"),
])
def test_core_timestamps_keep_utc_and_existing_json(model, arguments, field):
    before = datetime.now(timezone.utc)
    record = model(**arguments)
    after = datetime.now(timezone.utc)
    saved = datetime.fromisoformat(record.model_dump(mode="json")[field])
    assert saved.tzinfo is None
    assert before <= saved.replace(tzinfo=timezone.utc) <= after

    for stamp in ("2026-01-02T03:04:05.123456", "2026-01-02T11:04:05.123456+08:00"):
        loaded = model.model_validate({**arguments, field: stamp})
        assert loaded.model_dump(mode="json")[field] == stamp
