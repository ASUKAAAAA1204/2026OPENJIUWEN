"""Snapshot addresses shared by signed ledger bundles and per-run exports."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_ADDRESS = re.compile(r"sha256:[0-9a-f]{64}\Z")


def require_snapshot_ref(ref: Any) -> str:
    if not isinstance(ref, str) or _ADDRESS.fullmatch(ref) is None:
        raise ValueError("invalid snapshot address")
    return ref


def snapshot_references(body: Mapping[str, Any]) -> set[str]:
    """Collect explicit refs and known legacy evidence fields without rehashing events."""
    found: set[str] = set()

    def declared(envelope: Mapping[str, Any]) -> None:
        if "snapshot_refs" in envelope:
            refs = envelope["snapshot_refs"]
            if not isinstance(refs, list):
                raise ValueError("snapshot_refs must be an array")
            found.update(require_snapshot_ref(ref) for ref in refs)
        if "args_snapshot_ref" in envelope:
            found.add(require_snapshot_ref(envelope["args_snapshot_ref"]))

    def digest_hint(record: Mapping[str, Any], key: str) -> None:
        value = record.get(key)
        # Older records may carry a non-addressable external digest.
        if isinstance(value, str) and value.startswith("sha256:"):
            found.add(require_snapshot_ref(value))

    declared(body)
    event = body.get("event")
    if isinstance(event, Mapping):
        declared(event)
        intent = event.get("intent")
        if event.get("type") == "GATE_DECIDED" and isinstance(intent, Mapping):
            found.add(require_snapshot_ref(intent.get("rule_snapshot_ref")))
        evidence = event.get("evidence")
        if isinstance(evidence, Mapping):
            digest_hint(evidence, "output_digest")
    record = body.get("record")
    if body.get("record_kind") == "evidence" and isinstance(record, Mapping):
        digest_hint(record, "output_digest")
    debt = body.get("debt_event")
    if isinstance(debt, Mapping) and isinstance(debt.get("evidence_ref"), Mapping):
        digest_hint(debt["evidence_ref"], "content_hash")
    return found
