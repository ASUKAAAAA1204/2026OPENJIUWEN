"""Run the real frozen V2 openJiuwen workflow without requiring POSIX storage."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp
from importlib.metadata import version

from ict32_verify import check, verify


def main():
    check(__debug__, "normal Python required")
    repo = Path(__file__).resolve().parents[1]
    local = repo / "outputs/ict32-local"
    d = local / "OJ32"
    base = repo / "outputs/MIKU-20261215/05_rebuild/d379"
    reports = local / "public"
    check(shutil.which("pdftotext"), "pdftotext required on PATH")
    receipt = verify(repo, d, reports, base)
    stage = Path(mkdtemp(prefix="sdk-", dir=local))
    os.chdir(stage)
    paths = [str(p) for p in (d / "v2", base / "src", d / "pin/W/_core", d / "pin/R", d / "pin/I")]
    sys.path[:0] = paths
    os.environ.update(PYTHONPATH=os.pathsep.join(paths), TEMIS_OTEL_ENABLED="false",
                      OTEL_SDK_DISABLED="true", PYTHONDONTWRITEBYTECODE="1")
    import evidence_office as office
    office.validate_code(d / "pin/W", base)
    wire = subprocess.check_output([sys.executable, "-B", d / "v2/provision_public_fixture.py",
                                    base, d / "pin/W", d / "pin/R", d / "pin/I", reports / "fy2023.pdf"],
                                   timeout=90)
    packet = json.loads(wire)
    desk = office.ReadOnlyWorkbench(packet, "dual")
    limited = office.ReadOnlyWorkbench(packet, "a-only")
    sources = desk.listing()["sources"]
    check(len(sources) == 2, "dual catalog")
    ids = {}
    for s in sources:
        for row in s["rows"]:
            ref = s["source_id"], row["row_id"]
            got = desk.inspect(*ref)
            check(got["status"] == "READ_ONLY_VERIFIED", "SDK read")
            key = got["page"], got["year"]
            check(key not in ids, "duplicate row")
            check(got["amount"] == {(63, 2023): "147693604994.14", (128, 2024): "1003411310.27",
                                    (128, 2023): "1297124405.47"}[key], "amount")
            ids[key] = ref
    check(len(ids) == 3, "scope")
    check(len(limited.listing()["sources"]) == 1, "limited catalog")
    for key, ref in ids.items():
        if key[0] == 128:
            check(limited.inspect(*ref) == {"status": "HOLD"}, "role boundary")
    check(desk.private_update(packet["demo_revoke_b"]), "signed revocation")
    check(len(desk.listing()["sources"]) == 1, "catalog after revoke")
    for key, ref in ids.items():
        if key[0] == 128:
            check(desk.inspect(*ref) == {"status": "HOLD"}, "old B handle")
        else:
            check(desk.inspect(*ref)["status"] == "READ_ONLY_VERIFIED", "A availability")
    receipt.update(platform=sys.platform, sdk=version("openjiuwen"), scope="V2 in-memory",
                   verified_rows=3, restricted_reads_denied=2, revoked_handles_denied=2,
                   independent_source_available=True)
    (stage / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf8")
    print("PASS", stage / "receipt.json")


if __name__ == "__main__":
    main()
