import hashlib
import json
import secrets
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts.b_release_workbench import filesystem_path, initialize
from scripts.verify_b_release_matrix import verify_matrix
from scripts.verify_b_release_note import main, verify_note

BASELINE = Path(__file__).resolve().parents[2] / "docs/reviews/baseline"


@pytest.fixture(params=["approve", "reject", "timeout"])
def sample(request, tmp_path):
    """Use an actual signed SDK export made before the interactive example existed."""
    case = request.param
    source = BASELINE / "b-demo-signed-20261130.zip"
    with ZipFile(source) as archive:
        report = json.loads(archive.read("write/report.json"))
        row = next(item for item in report["cases"] if item["framework"] == "openJiuwen" and item["case"] == case)
        run_id = row["run_id"]
        for name in ("events.jsonl", "events.jsonl.checkpoint.json"):
            (tmp_path / name).write_bytes(archive.read(f"write/{run_id}/{name}"))
        key = tmp_path / "trusted.pem"
        key.write_bytes(archive.read("write/checkpoint-public.pem"))
    return dict(export=tmp_path / "events.jsonl", public_key=key, run_id=run_id,
                filename=f"demo-write_file-jiuwen-{case}.txt", content=f"B_DEMO_JIUWEN_{case.upper()}", expect=case)


def test_signed_approval_and_independent_disk_read(sample, tmp_path):
    target = tmp_path / sample["filename"]
    if sample["expect"] == "approve":
        target.write_bytes(sample["content"].encode("utf-8"))
    receipt = verify_note(**sample, workspace=tmp_path)
    assert receipt["disk_observation"] == ("matches_utf8_bytes" if sample["expect"] == "approve" else "absent")
    assert verify_note(**sample)["disk_observation"] == "not_checked"
    target.write_bytes(b"different bytes")
    with pytest.raises(ValueError):
        verify_note(**sample, workspace=tmp_path)


@pytest.mark.parametrize("change", [
    {"content": "不同的发布说明"}, {"filename": "another.txt"}, {"run_id": "another-run"},
])
def test_signed_export_must_match_independent_expectations(sample, change):
    with pytest.raises(ValueError):
        verify_note(**{**sample, **change})


def test_signed_export_must_match_requested_outcome(sample):
    wrong = "reject" if sample["expect"] == "approve" else "approve"
    with pytest.raises(ValueError):
        verify_note(**{**sample, "expect": wrong})


def test_earlier_receipt_is_open_and_tied_to_one_framework(sample):
    with pytest.raises(ValueError, match="关闭"):
        verify_note(**sample, require_closed=True)
    with pytest.raises(ValueError, match="框架"):
        verify_note(**sample, framework="graph")


@pytest.fixture
def closed_bundle(tmp_path):
    bundle = BASELINE / "b-closed-workbench-20261203.zip"
    assert hashlib.sha256(bundle.read_bytes()).hexdigest() == "e25d17b78c04c68e651be702ac03b661e7bdad3c40dca9d32ee8f137643f74e4"
    with ZipFile(bundle) as archive:
        archive.extractall(tmp_path)
    return tmp_path


def test_three_frameworks_bind_page_readings_to_both_signed_exports(closed_bundle):
    root = closed_bundle
    args = dict(directory=root / "browser", key=root / "checkpoint-public.pem", reexports=root / "main")
    result = verify_matrix(**args)
    assert (result["closed_runs"], result["signed_events"], result["executions"]) == (9, 60, 3)
    report = root / "browser/graph-reject/browser.json"
    row = json.loads(report.read_bytes())
    row["platform_sample"]["valid_for_aggregation"] = False
    report.write_text(json.dumps(row), encoding="utf-8")
    with pytest.raises(ValueError, match="正式读数"):
        verify_matrix(**args)


def test_reexport_requires_authentic_browser_bytes(closed_bundle):
    root = closed_bundle
    folder = root / "browser/jiuwen-approve"
    original = folder / "events.jsonl"
    original.write_bytes(original.read_bytes() + b"\n")
    report = json.loads((folder / "browser.json").read_bytes())
    report["export_sha256"] = hashlib.sha256(original.read_bytes()).hexdigest()
    (folder / "browser.json").write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="浏览器原件"):
        verify_matrix(root / "browser", root / "checkpoint-public.pem", reexports=root / "main")


def test_previous_tasks_gain_only_a_close_event(closed_bundle):
    root = closed_bundle / "previous"
    key = root / "checkpoint-public.pem"
    with ZipFile(BASELINE / "b-release-workbench-20261202.zip") as old:
        assert old.read("checkpoint-public.pem") == key.read_bytes()
        for row in json.loads(old.read("cases.json")):
            name = row["directory"] + "/events.jsonl"
            verify_note(root / name, key, row["run_id"], row["filename"], row["content"],
                        row["observed"], require_closed=True)
            before = [json.loads(line) for line in old.read(name).splitlines()]
            after = [json.loads(line) for line in (root / name).read_bytes().splitlines()]
            assert before[0]["run"]["state"] == "open"
            assert before[1:] == after[1:-1]
            assert after[-1]["body"]["registry_event"] == "RUN_CLOSED"


def test_owner_or_system_cannot_satisfy_separate_reviewer(sample):
    with pytest.raises(ValueError, match="独立审批账号"):
        verify_note(**sample, separate_reviewer=True)


def test_signed_export_rejects_changed_bytes(sample):
    with sample["export"].open("ab") as stream:
        stream.write(b"\n")
    with pytest.raises(ValueError):
        verify_note(**sample)


def test_preapproval_digest_matches_the_signed_intent(sample, capsys):
    assert main(["digest", "--file-name", sample["filename"], "--content", sample["content"]]) == 0
    assert capsys.readouterr().out.strip() == verify_note(**sample)["args_digest"]


def test_init_is_isolated_and_preserves_existing_identity(tmp_path, monkeypatch):
    other = tmp_path / "other.db"
    monkeypatch.setenv("TEMIS_DB_PATH", str(other))
    monkeypatch.setenv("TEMIS_DEMO_ADMIN_PASSWORD", secrets.token_urlsafe(24))
    state = tmp_path / "review"
    initialize(state)
    public = filesystem_path(state / "data/keys/checkpoint-public.pem")
    old_key = public.read_bytes()
    assert filesystem_path(state / "data/platform.db").is_file() and not other.exists()
    with pytest.raises(ValueError, match="已存在"):
        initialize(state)
    assert public.read_bytes() == old_key
