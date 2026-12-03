"""Offline checks for the central service's authorized run JSONL projection."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from pathlib import Path

from .canonical import digest_json

_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_SCHEMA = "temisguard-run-export-v1"


class RunExportVerificationError(ValueError):
    pass


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RunExportVerificationError("duplicate JSON key")
        result[key] = value
    return result


def verify_run_export(path: Path, *, expected_sha256: str) -> dict:
    """Verify exact bytes against an independently retained download receipt.

    Index and hashes do not demonstrate completeness of omitted global events,
    authenticity of the receipt, or successful replay of the action.
    """
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise RunExportVerificationError("expected SHA-256 must be 64 lowercase hex digits")
    raw = Path(path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if not hmac.compare_digest(digest, expected_sha256):
        raise RunExportVerificationError("export digest mismatch")
    if not raw.endswith(b"\n"):
        raise RunExportVerificationError("missing final JSONL newline")
    rows = [json.loads(line, object_pairs_hook=_object) for line in raw.split(b"\n")[:-1]]
    if not rows or any(not isinstance(row, dict) for row in rows):
        raise RunExportVerificationError("export records must be objects")
    header = rows[0]
    run_id = header.get("run_id")
    if (header.get("record_type") != "run" or header.get("schema") != _SCHEMA
            or not isinstance(run_id, str) or not run_id):
        raise RunExportVerificationError("invalid export header")
    seen_events = set()
    snapshots = set()
    previous_seq = 0
    previous_hash = None
    gaps = 0
    evaluation_input = None
    for row in rows[1:]:
        if row.get("run_id") != run_id:
            raise RunExportVerificationError("mixed run records")
        if row.get("record_type") == "evaluation_input":
            facts = row.get("body")
            run = header.get("run")
            if (evaluation_input is not None or row.get("schema") != "temisguard-run-facts-v1"
                    or not isinstance(facts, dict) or not isinstance(run, dict)
                    or run.get("state") != "closed" or not run.get("closed_at")
                    or facts.get("run_id") != run_id
                    or any(facts.get(key) != run.get(key) for key in
                           ("skill_id", "skill_version", "policy_version", "whitelist_version"))
                    or digest_json(facts) != row.get("content_hash")):
                raise RunExportVerificationError("invalid evaluation input binding")
            evaluation_input = facts
            continue
        if row.get("record_type") == "snapshot":
            ref = row.get("ref")
            if not isinstance(ref, str) or ref in snapshots or digest_json(row.get("body")) != ref:
                raise RunExportVerificationError("invalid or duplicate snapshot")
            snapshots.add(ref)
            continue
        if row.get("record_type") != "event":
            raise RunExportVerificationError("unexpected record type")
        seq, event_id, prev = row.get("seq"), row.get("event_id"), row.get("prev_hash")
        if (type(seq) is not int or seq <= previous_seq or not isinstance(event_id, str)
                or not event_id or event_id in seen_events or not isinstance(prev, str)
                or not _HASH.fullmatch(prev) or not isinstance(row.get("body"), dict)):
            raise RunExportVerificationError("invalid or unordered event")
        body = {key: row[key] for key in ("seq", "event_id", "body", "prev_hash")}
        current = digest_json(body)
        if current != row.get("content_hash"):
            raise RunExportVerificationError("event digest mismatch")
        if previous_hash is not None:
            if seq == previous_seq + 1 and prev != previous_hash:
                raise RunExportVerificationError("adjacent event linkage mismatch")
            if seq > previous_seq + 1:
                gaps += 1
        seen_events.add(event_id)
        previous_seq, previous_hash = seq, current
    if (type(header.get("event_count")) is not int or not seen_events
            or header["event_count"] != len(seen_events)
            or type(header.get("snapshot_count")) is not int
            or header["snapshot_count"] != len(snapshots)):
        raise RunExportVerificationError("export counts do not match records")
    return {"run_id": run_id, "sha256": digest, "events": len(seen_events),
            "snapshots": len(snapshots), "global_sequence_gaps": gaps,
            "verification_scope": "receipt-bound run projection; no global-chain or signature claim",
            **_offline_readings(header, evaluation_input)}


def _offline_readings(header: dict, payload: dict | None) -> dict:
    if payload is None:
        return {"readings_status": "finalized_inputs_not_exported"}
    from datetime import datetime

    from ..engine.v27 import RunFacts, compute_run

    try:
        facts = RunFacts.from_dict(payload)
        closed_at = datetime.fromisoformat(header["run"]["closed_at"])
        if facts.completed_at != closed_at:
            raise RunExportVerificationError("evaluation completion time mismatch")
        readings = compute_run(facts)
    except (KeyError, TypeError, ValueError) as exc:
        raise RunExportVerificationError("invalid frozen evaluation facts") from exc
    return {"readings_status": "recomputed_from_frozen_facts", "readings": readings}


_RECEIPT_DOMAIN = "temisguard-run-export-receipt-v1"


def _receipt_payload(report: dict) -> dict:
    return {"domain": _RECEIPT_DOMAIN, "run_id": report["run_id"],
            "sha256": report["sha256"], "events": report["events"],
            "snapshots": report["snapshots"]}


def sign_run_export_receipt(path: Path, *, expected_sha256: str, private_key) -> dict:
    """Sign only an export already matched to its trusted download receipt."""
    import base64
    import rfc8785

    report = verify_run_export(path, expected_sha256=expected_sha256)
    payload = _receipt_payload(report)
    signature = private_key.sign(rfc8785.dumps(payload))
    return dict(payload, signature=base64.b64encode(signature).decode("ascii"))


def verify_signed_run_export(path: Path, receipt: dict, public_key) -> dict:
    import base64
    import rfc8785
    from cryptography.exceptions import InvalidSignature

    if not isinstance(receipt, dict) or set(receipt) != {
        "domain", "run_id", "sha256", "events", "snapshots", "signature"
    } or receipt["domain"] != _RECEIPT_DOMAIN:
        raise RunExportVerificationError("invalid signed receipt")
    try:
        payload = {key: value for key, value in receipt.items() if key != "signature"}
        public_key.verify(base64.b64decode(receipt["signature"], validate=True),
                          rfc8785.dumps(payload))
    except (InvalidSignature, TypeError, ValueError) as exc:
        raise RunExportVerificationError("receipt signature invalid") from exc
    report = verify_run_export(path, expected_sha256=payload["sha256"])
    if _receipt_payload(report) != payload:
        raise RunExportVerificationError("receipt does not bind this export")
    report["verification_scope"] = "signed run projection; no global-chain or replay claim"
    report["receipt_signature_verified"] = True
    return report


def main() -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--expected-sha256", help="SHA-256 from the original download receipt")
    parser.add_argument("--receipt", type=Path)
    key_args = parser.add_mutually_exclusive_group()
    key_args.add_argument("--public-key", type=Path, help="trusted external Ed25519 public key PEM")
    key_args.add_argument("--signing-key", type=Path, help="operator Ed25519 private key PEM")
    args = parser.parse_args()
    try:
        if args.receipt or args.public_key or args.signing_key:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

            if args.receipt and args.public_key and not args.expected_sha256:
                public = serialization.load_pem_public_key(args.public_key.read_bytes())
                if not isinstance(public, Ed25519PublicKey):
                    raise RunExportVerificationError("public key must be Ed25519")
                receipt = json.loads(args.receipt.read_bytes(), object_pairs_hook=_object)
                result = verify_signed_run_export(args.artifact, receipt, public)
            elif args.receipt and args.signing_key and args.expected_sha256:
                private = serialization.load_pem_private_key(args.signing_key.read_bytes(), password=None)
                if not isinstance(private, Ed25519PrivateKey):
                    raise RunExportVerificationError("signing key must be Ed25519")
                result = sign_run_export_receipt(args.artifact, expected_sha256=args.expected_sha256,
                                                 private_key=private)
                with args.receipt.open("x", encoding="utf-8") as stream:
                    json.dump(result, stream, ensure_ascii=False, sort_keys=True)
                    stream.write("\n")
                result = {"receipt_written": str(args.receipt), "run_id": result["run_id"]}
            else:
                parser.error("specify --receipt with --public-key, or with --signing-key and --expected-sha256")
        elif args.expected_sha256:
            result = verify_run_export(args.artifact, expected_sha256=args.expected_sha256)
        else:
            parser.error("specify --expected-sha256 or a signed receipt and trusted public key")
    except (OSError, ValueError) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
