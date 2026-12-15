"""Seed synthetic supplementary evidence for the isolated Vue debt smoke only."""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from assurance_ledger.ledger.record_store import RecordStore
from assurance_ledger.ledger.redaction import Redactor
from assurance_ledger.ledger.sqlite_events import SQLiteEventStore
from assurance_ledger.ledger.writer import read_connection


def main():
    root = Path(__file__).resolve().parents[2]
    database = Path(sys.argv[1]).resolve(strict=True)
    decision = sys.argv[2]
    if (database.parent.parent != root / "outputs"
            or not re.fullmatch(r"ui-a-closed-\d{8}-\d{6}", database.parent.name)
            or database.name != "platform.db" or decision not in {"DEC-DEBT-1", "DEC-DEBT-2"}):
        raise ValueError("refusing to seed outside the isolated browser fixture")
    with read_connection(database) as db:
        rows = db.execute("SELECT body FROM events WHERE json_extract(body,'$.decision_id')=?",
                          (decision,)).fetchall()
    if not any(json.loads(row[0]).get("event", {}).get("type") == "GATE_DECIDED" for row in rows):
        raise ValueError("fixture decision not found")
    records = RecordStore(SQLiteEventStore(database), Redactor("redaction-v1"))
    wire = records.append(
        "fixture-evidence:" + decision, "evidence", {
            "evidence_id": "EVD-" + decision,
            "input_digest": "sha256:" + "c" * 64,
            "output_digest": "sha256:" + "d" * 64,
            "model_id": "local-fixture", "model_params": "no external model",
            "verdict": "supplemented", "ts": datetime.now(timezone.utc).isoformat(),
        }, decision_id=decision)
    record = wire["body"]["record"]
    print(json.dumps({"evidence_id": record["evidence_id"],
                      "content_hash": record["content_hash"].removeprefix("sha256:")}))


if __name__ == "__main__":
    main()
