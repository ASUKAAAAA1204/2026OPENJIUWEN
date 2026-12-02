import json
import secrets
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts.b_release_workbench import filesystem_path, initialize
from scripts.verify_b_release_note import main, verify_note


@pytest.fixture(params=["approve", "reject", "timeout"])
def sample(request, tmp_path):
    """Use an actual signed SDK export made before the interactive example existed."""
    case = request.param
    source = Path(__file__).resolve().parents[2] / "docs/reviews/baseline/b-demo-signed-20261130.zip"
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
