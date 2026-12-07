"""Verify nine closed, dual-account browser cases against signed exports and C's readings."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from assurance_ledger.evaluation.platform import evaluate_platform_database, evaluate_platform_export
from assurance_ledger.ledger.export_checkpoint import load_public_key, read_sidecar, sidecar_path, verify_manifest
from scripts.verify_b_demo_evidence import FRAMEWORKS
from scripts.verify_b_release_note import require, verify_note

PAGE_STATUS = {"approve": "approved", "reject": "rejected", "timeout": "timeout"}


def compare_reexport(original: Path, exported: Path, key: Path, browser: dict, receipt: dict):
    """Bind a v1 reader's verified re-export to the original signed browser bytes."""
    raw = original.read_bytes()
    manifest = verify_manifest(read_sidecar(sidecar_path(original)), load_public_key(key))
    require(manifest["run_id"] == receipt["run_id"] and manifest["byte_size"] == len(raw)
            and manifest["event_count"] == receipt["signed_events"]
            and manifest["sha256"] == hashlib.sha256(raw).hexdigest() == browser["export_sha256"],
            "浏览器原件与签名或下载回执不符")
    copy = exported.read_bytes()
    require(hashlib.sha256(copy).hexdigest() == receipt["export_sha256"], "复核期间重导出文件发生变化")
    old = [json.loads(line) for line in copy.splitlines()]
    new = [json.loads(line) for line in raw.splitlines()]
    # Each export records the current global chain tip and export time.
    for header in (old[0], new[0]):
        require(header.pop("chain")["status"] == "verified" and header.pop("exported_at"), "导出头不完整")
    # The newer producer repeats frozen facts in a dedicated row. Require the
    # entire row to match the validated context. Never rewrite signed files.
    context = old[0]["evaluation_context"]
    require(new[1] == {"record_type": "evaluation_input", "schema": "temisguard-run-facts-v1",
                       "run_id": receipt["run_id"], "content_hash": context["facts_hash"],
                       "body": context["facts"]}, "冻结读数输入与原件不一致")
    require(new[0] == old[0] and new[2:] == old[1:], "两份签名账本的运行、快照或事件不一致")


def verify_matrix(directory: Path, key: Path, *, reexports: Path | None = None,
                  database: Path | None = None, workspace: Path | None = None) -> dict:
    receipts = []
    for sdk, name in FRAMEWORKS.items():
        for outcome, status in PAGE_STATUS.items():
            folder = f"{sdk}-{outcome}"
            root = directory / folder
            browser = json.loads((root / "browser.json").read_bytes())
            require(browser["status"] == "PASS" and browser["approval_source"] == "automated_browser"
                    and browser["framework"] == name and browser["expected"] == outcome
                    and browser["page_status"] == status, f"{folder} 网页回执与预期场景不符")
            require(browser["separate_accounts"] and browser["requester_queue_http"] == 403
                    and browser["absent_while_pending"] and browser["close_audit_id"],
                    f"{folder} 缺少权限、执行前文件或关闭回执")
            after = "matches_utf8_bytes" if outcome == "approve" else "absent"
            require(browser["disk_after"] == after, f"{folder} 文件观测不符")
            original = root / "events.jsonl"
            exported = reexports / folder / "events.jsonl" if reexports else original
            receipt = verify_note(exported, key, browser["run_id"], browser["filename"], browser["content"],
                                  outcome, workspace, framework=sdk, require_closed=True,
                                  separate_reviewer=outcome != "timeout")
            for field in ("task_id", "decision_id", "approval_id", "args_digest"):
                require(receipt[field] == browser[field], f"{folder} 网页与账本的 {field} 不符")
            require(receipt["closed_at"] == browser["completed_at"], f"{folder} 关闭时间不符")
            if reexports:
                compare_reexport(original, exported, key, browser, receipt)
            else:
                require(receipt["export_sha256"] == browser["export_sha256"], f"{folder} 下载回执不符")
            offline = evaluate_platform_export(exported, checkpoint_path=sidecar_path(exported),
                                               public_key_path=key)
            sample = offline["run"]
            # 2026-12-07 之前的冻结页面样本没有 decision_scope_count；该字段是新增的
            # 决策范围计数（附加，不改变既有读数）。仅有历史样本时剔除该字段后全等比对，
            # 其余字段仍逐项严格相等。
            page_sample = browser["platform_sample"]
            if "decision_scope_count" not in page_sample:
                sample = {k: v for k, v in sample.items() if k != "decision_scope_count"}
            require(offline["finalized"] and offline["fact_origin"] == "frozen"
                    and sample["status"] == "closed" and sample["valid_for_aggregation"]
                    and len(sample["readings"]) == 8 and sample == page_sample,
                    f"{folder} 正式读数与关闭后的版本页样本不符")
            if database:
                observed = evaluate_platform_database(database, run_id=receipt["run_id"],
                                                      snapshots_root=database.parent / "snapshots")
                require(all(offline[k] == observed[k] for k in ("run", "marks", "debt")),
                        f"{folder} 数据库独立复算不一致")
            receipts.append(receipt)
    for identity in ("run_id", "task_id", "approval_id", "decision_id", "args_digest"):
        require(len({r[identity] for r in receipts}) == len(receipts), f"任务重复使用 {identity}")
    return {"status": "PASS", "closed_runs": len(receipts),
            "signed_events": sum(r["signed_events"] for r in receipts),
            "executions": sum(r["execution_count"] for r in receipts),
            "database_checked": bool(database), "workspace_checked": bool(workspace),
            "reexports_compared": bool(reexports)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="包含九个 <框架>-<处置> 子目录的浏览器记录")
    parser.add_argument("--public-key", type=Path, required=True, help="事先核对的实例验签公钥")
    parser.add_argument("--database", type=Path, help="本机实例的 data/platform.db")
    parser.add_argument("--workspace", type=Path, help="本机实例的授权工作区")
    parser.add_argument("--reexports", type=Path, help="同一批任务由早期平台重新签发的兼容原件")
    args = parser.parse_args()
    result = verify_matrix(args.directory, args.public_key, reexports=args.reexports,
                           database=args.database, workspace=args.workspace)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
