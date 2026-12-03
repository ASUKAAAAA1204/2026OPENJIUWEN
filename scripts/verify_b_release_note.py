"""Check one signed release-note approval against the reviewer's expected file."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(1, str(ROOT))

from assurance_ledger.ledger.canonical import digest_json
from assurance_ledger.ledger.export_checkpoint import load_public_key, read_sidecar, sidecar_path, verify_export_file
from scripts.verify_b_demo_evidence import FRAMEWORKS


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise ValueError(detail)


def note_digest(filename: str, content: str) -> str:
    name = PureWindowsPath(filename)
    require(bool(filename) and name.name == filename and filename not in (".", "..") and ":" not in filename,
            "请指定工作区下的单个文件名")
    return digest_json({"path": filename, "content": content})


def verify_note(export: Path, public_key: Path, run_id: str, filename: str, content: str,
                expect: str, workspace: Path | None = None, *, separate_reviewer: bool = False,
                framework: str = "jiuwen", require_closed: bool = False) -> dict:
    digest = note_digest(filename, content)
    require(expect in ("approve", "reject", "timeout"), "预期决定须为 approve、reject 或 timeout")
    approved = expect == "approve"
    expected_bytes = content.encode("utf-8")
    signed = verify_export_file(export, read_sidecar(sidecar_path(export)), load_public_key(public_key))
    raw = export.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == signed["sha256"], "核验期间导出内容发生变化")
    records = [json.loads(line) for line in raw.splitlines() if line]
    headers = [row["run"] for row in records if row["record_type"] == "run"]
    require(signed["run_id"] == run_id and all(row["run_id"] == run_id for row in records),
            "与工作台记录的运行编号不符")
    require(framework in FRAMEWORKS and len(headers) == 1 and headers[0]["framework"] == FRAMEWORKS[framework]
            and headers[0]["segment"] == 1, "账本的框架或运行段号与本次案例不符")
    run = headers[0]
    bodies = [row["body"] for row in records if row["record_type"] == "event"]
    creations = [b for b in bodies if b.get("registry_event") == "RUN_CREATED"]
    require(len(creations) == 1 and creations[0]["run_id"] == run_id and creations[0]["owner_user_id"],
            "缺少本次运行所属账号的创建记录")
    decisions = [body for body in bodies if "event" in body]
    events = [body["event"] for body in decisions]
    expected = ["GATE_DECIDED", "ASK_REQUESTED", "ASK_ANSWERED"]
    if approved:
        expected += ["EXEC_STARTED", "EXEC_FINISHED"]
    require([e["type"] for e in events] == expected, "实际审批、执行顺序或次数与预期不符")
    if require_closed:
        closes = [b for b in bodies if b.get("registry_event") == "RUN_CLOSED"]
        require(run["state"] == "closed" and run["closed_at"] and len(closes) == 1
                and (closes[0]["run_id"], closes[0]["segment"]) == (run_id, run["segment"])
                and bodies.index(decisions[-1]) < bodies.index(closes[0]),
                "缺少本轮执行结束后关闭同一运行的签名记录")
    gate, request, answer = events[:3]
    intent = gate["intent"]
    decision = intent["decision_id"]
    require(decision and all(row["decision_id"] == decision for row in decisions)
            and (intent["run_id"], intent["tool_name"], intent["class"], intent["segment"])
            == (run_id, "write_file", "file_write", 1), "写入意图的运行、工具或决策归属不符")
    require(gate["gate"] == intent["gate"] == "ASK" and intent["args_digest"] == digest,
            "请求的文件名或正文与预期不符")
    approvals = [b for b in bodies if b.get("record_kind") == "approval"]
    require(len(approvals) == 1, "需要唯一的审批凭据")
    require(bodies.index(decisions[1]) < bodies.index(approvals[0]) < bodies.index(decisions[2]),
            "审批凭据未在请求与应答之间记账")
    record = approvals[0]["record"]
    require(request["approval_id"] and request["approval_id"] == record["approval_id"] == answer["approval_id"]
            and approvals[0]["decision_id"] == record["decision_id"] == decision
            and record["approve_result"] == answer["result"] == expect and record["approved_args_digest"] == digest
            and record["approver_id"], "审批凭据与本次写入参数或决定不符")
    system_answer = record["approver_id"] == "SYSTEM"
    require(system_answer == (expect == "timeout"), "处置身份与人工决定或系统超时的预期不符")
    distinct = not system_answer and record["approver_id"] != creations[0]["owner_user_id"]
    require(not separate_reviewer or distinct, "本次运行缺少独立审批账号的决定")
    model = None
    if approved:
        start, finish = events[3:]
        evidence = finish["evidence"]
        require(gate["attempt_id"] and gate["attempt_id"] == start["attempt_id"] == finish["attempt_id"]
                and evidence["input_digest"] == digest and evidence["verdict"] == "completed",
                "执行回执与获得批准的参数或执行编号不符")
        model = evidence["model_id"]
        require(model and model != "unknown" and json.loads(evidence["model_params"])["sdk_call_id"],
                "缺少模型或原生工具调用编号")
        snapshots = [r["body"]["value"] for r in records if r["record_type"] == "snapshot"
                     and r["ref"] == evidence["output_digest"]]
        require(len(snapshots) == 1 and snapshots[0]["kind"] == "tool_output", "找不到对应的工具输出快照")
        output = snapshots[0]["output"]
        require(output["ok"] is True and output["bytes"] == len(expected_bytes)
                and PureWindowsPath(output["path"]).name == filename, "工具输出的文件或字节数与预期不符")
    disk = "not_checked"
    if workspace is not None:
        require(workspace.is_dir(), "指定的工作区不存在")
        target = workspace / filename
        require(not target.is_symlink(), "观测到的目标是链接")
        if approved:
            require(target.is_file() and target.read_bytes() == expected_bytes, "磁盘文件与获准正文不符")
            disk = "matches_utf8_bytes"
        else:
            require(not target.exists(), "未获准写入的新文件名已存在")
            disk = "absent"
    return {"run_id": run_id, "decision_id": decision, "approval_id": record["approval_id"],
            "task_id": run["task_id"], "framework": run["framework"], "run_state": run["state"],
            "closed_at": run["closed_at"],
            "outcome": expect, "args_digest": digest, "execution_count": int(approved), "model_on_receipt": model,
            "separate_accounts": distinct, "disk_observation": disk,
            "export_sha256": signed["sha256"], "signed_events": signed["event_count"]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    digest = commands.add_parser("digest", help="在审批前算出预期参数指纹")
    verify = commands.add_parser("verify", help="在执行后核对签名、审批凭据和文件")
    for command in (digest, verify):
        command.add_argument("--file-name", required=True)
        command.add_argument("--content", required=True, help="预期的完整 UTF-8 正文")
    verify.add_argument("export", type=Path, help="服务端导出的 JSONL，同目录保存其 .checkpoint.json")
    verify.add_argument("--public-key", type=Path, required=True, help="独立保留的可信验签公钥")
    verify.add_argument("--run-id", required=True, help="从工作台详情抄下的运行编号")
    verify.add_argument("--expect", choices=("approve", "reject", "timeout"), required=True)
    verify.add_argument("--framework", choices=FRAMEWORKS, default="jiuwen")
    verify.add_argument("--require-closed", action="store_true", help="要求签名账本包含本轮结束后的关闭记录")
    verify.add_argument("--workspace", type=Path, help="额外观察本机工作区中的实际文件")
    verify.add_argument("--separate-reviewer", action="store_true", help="要求由另一账号审批")
    args = parser.parse_args(argv)
    try:
        if args.action == "digest":
            print(note_digest(args.file_name, args.content))
            return 0
        result = verify_note(args.export, args.public_key, args.run_id, args.file_name,
                             args.content, args.expect, args.workspace, separate_reviewer=args.separate_reviewer,
                             framework=args.framework, require_closed=args.require_closed)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        print(json.dumps({"status": "FAIL", "reason": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps({"status": "PASS", **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
