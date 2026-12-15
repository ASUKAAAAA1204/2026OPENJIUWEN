"""Verify the ICT handoff locally; --run creates an isolated Linux acceptance run."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


def check(condition, subject):
    if not condition:
        raise ValueError(f"input mismatch: {subject}")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def private_roots(repo):
    """验收级复跑需要私有交付树；公开仓库只保留增量、方法与脱敏结果。"""
    local = Path(os.environ.get("ICT32_LOCAL", repo / "outputs/ict32-local"))
    baseline = Path(os.environ.get("ICT32_BASELINE", repo / "outputs/MIKU-20261215/05_rebuild/d379"))
    for label, path in (("ICT32_LOCAL/OJ32", local / "OJ32"), ("ICT32_BASELINE", baseline)):
        if not path.is_dir():
            raise SystemExit(f"缺少私有验收树 {label}：{path}；"
                             "设置 ICT32_LOCAL 与 ICT32_BASELINE 后重试")
    return local, baseline


def verify(repo, source, reports, baseline):
    manifest = json.loads((source / "v2/FROZEN-INPUTS.json").read_bytes())
    counts = {}
    for folder, size in [(".", 17), ("FE", 11), ("v2", 11), ("D32-002-v2-local", 5)]:
        root = source / folder
        files = (root / "CHECKSUMS.sha256").read_text(encoding="utf8").splitlines()
        check(len(files) == size, folder)
        for line in files:
            expected, name = line.split(maxsplit=1)
            check(digest(root / name) == expected, name)
        counts[folder] = size
    docs = manifest["public_documents"]
    check(len(docs) == 4, "reports")
    for doc in docs:
        name = doc["filename"]
        check(digest(reports / name) == doc["sha256"], name)
        if name != "fy2023.pdf":
            check(digest(source / "pin/I/public" / name) == doc["sha256"], name)
    for key, dep in zip("WRI", manifest["dependencies"], strict=True):
        root = source / "pin" / key
        archive, = root.glob("*.zip")
        check(digest(archive) == dep["sha256"], key)
        with zipfile.ZipFile(archive) as z:
            for name in dep["required_projection"]:
                member, = [p for p in z.namelist() if p == name or p.endswith("/" + name)]
                check(z.read(member) == (root / name).read_bytes(), name)
    tree = manifest["d379"]["tree"]
    entries = subprocess.check_output(["git", "ls-tree", "-rz", tree], cwd=repo)
    expected_files = set()
    for entry in entries.rstrip(b"\0").split(b"\0"):
        meta, raw = entry.split(b"\t", 1)
        name = raw.decode()
        data = (baseline / name).read_bytes()
        blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        check(blob == meta.decode().split()[-1], name)
        expected_files.add(name)
    actual = {p.relative_to(baseline).as_posix() for p in baseline.rglob("*") if p.is_file()}
    check(actual == expected_files, sorted(actual ^ expected_files)[:5])
    return dict(manifests=counts, documents=len(docs), dependencies=3,
                baseline_files=len(actual), tree=tree)


def prepare_review(d):
    from ict32_case import build
    sys.path.insert(0, str(d / "D32-002-v2-local"))
    import impact_rules as rules
    event = build(rules, manifest=d / "v2/FROZEN-INPUTS.json", reports=d.parent / "reports")
    queue = d.parent / "review.sqlite"
    cmd = [sys.executable, "-B", d / "D32-002-v2-local/adapter.py", queue]
    raw = rules.canonical(event).encode()
    result = subprocess.check_output(cmd, input=raw)
    check(result == subprocess.check_output(cmd, input=raw), "queue replay")
    return projection(event, json.loads(result))


def projection(event, result):
    from decimal import Decimal
    check(result["action"] == "HUMAN_REVIEW_ONLY" and result["source_digest"] == event["source_digest"]
          and result["history_digest"] == event["history_digest"], "review provenance")
    history = {h["decision_id"]: h["rule"] for h in event["history"]}
    rows = result["affected"]
    check([(r["decision_id"], r["impact_kind"], r["owner_ref"]) for r in rows] ==
          [("screen", "OUTCOME_CHANGED", "demo-reviewer"), ("watch", "SUPPORT_CHANGED", "unassigned")],
          "review scope")
    amount = event["source"]["new_amount_minor"]
    check(all(r["new_amount_minor"] == amount for r in rows), "amount mismatch")
    return format(Decimal(amount)/100, ".2f"), [
        dict(kind=r["impact_kind"], assigned=r["owner_ref"] != "unassigned",
             threshold=str(Decimal(history[r["decision_id"]]["threshold_minor"])/10000000000),
             reference=r["review_id"]) for r in rows]


def integrate(d, review=None):
    """Apply the session extension only to a fresh verified working copy."""
    scripts = Path(__file__).resolve().parent
    shutil.copyfile(scripts / "ict32_session.py", d / "ict32_session.py")
    shutil.copyfile(scripts / "ict32_joint.py", d / "ict32_joint.py")
    def replace(path, marker, updated):
        raw = path.read_bytes()
        check(raw.count(marker.encode()) == 1, marker)
        path.write_bytes(raw.replace(marker.encode(), updated.encode()))
    replace(d / "lease_office.py", "return office.make_server(desk, html, js), desk",
            "from ict32_session import with_logout\n    return with_logout(office.make_server, desk, html, js), desk")
    ui = d / "FE/ui-p1"
    if review is not None:
        amount, items = review
        replace(d / "lease_office.py", "            return result", f"""            if (self.source_ids.get(source_id) == office.B
                    and result.get("status") == "READ_ONLY_VERIFIED"
                    and result.get("year") == result.get("filing_year") == 2024
                    and result.get("page") == 128 and result.get("column") == "本期"
                    and result.get("metric") == "营业收入" and result.get("currency") == "人民币元"
                    and result.get("amount") == {amount!r}):
                result = dict(result, review={items!r})
            return result""")
        replace(ui / "evidence.html", '<p id="coordinate"></p>',
                '<p id="coordinate"></p><section id="review" hidden aria-label="更正复核清单"></section>')
        replace(ui / "app.js", "function clear(){", (scripts / "ict32_review.js").read_text(
            encoding="utf8") + "\nfunction clear(){\n  renderReview(null);")
        replace(ui / "app.js", 'return !!row&&shaped(got,["status"',
                'const {review,...base}=got??{};\n  return !!row&&(!Object.hasOwn(got??{},"review")||validReview(got))&&shaped(base,["status"')
        replace(ui / "app.js", 'text("label",got.label);',
                'renderReview(got.review);\n    text("label",got.label);')
    button = '<button id="refresh">刷新授权目录</button>'
    replace(ui / "evidence.html", button, button +
            '<button id="logout">退出查阅</button><span role="status" id="exit-status"></span>')
    marker = '$("dismiss").addEventListener("click",dismiss);'
    replace(ui / "app.js", marker,
            (scripts / "ict32_logout.js").read_text(encoding="utf8") + "\n" + marker)
    return {str(p.relative_to(d)): digest(p) for p in
            [d / "lease_office.py", d / "ict32_session.py", d / "ict32_joint.py",
             ui / "app.js", ui / "evidence.html"]}


def run(work, receipt, demo=False):
    d = work / "OJ32"
    base = work / "d379"
    ui = d / "FE/ui-p1"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", TEMIS_OTEL_ENABLED="false",
               OTEL_SDK_DISABLED="true", PYTHONPATH=os.pathsep.join(map(str, [
                   d, d / "v2", base / "src", d / "pin/W/_core", d / "pin/R", d / "pin/I"])))
    if demo:
        subprocess.run([sys.executable, "-B", d / "ict32_joint.py", "--demo"],
                       cwd=d, env=env, check=True)
        return
    args = ["--baseline", base, "--public-a", work / "reports/fy2023.pdf"]
    gates = [(d / "D32-002-v2-local/test_own.py", []), (d / "check_floor.py", []),
             (d / "check_durable.py", args)]
    for test in ["check_lease_real.py", "check_lease_adversarial.py"]:
        gates.append((d / test, args + ["--ui", ui]))
    for trial in ["live", "isolation", "cross120"]:
        gates.append((d / "FE/qa-p1/check_ui_lease_r3.py", [
            "--pins", work, "--backend", d, "--ui", ui, "--chrome", env["OP_CHROME"],
            "--trial", trial, "--out", work / (trial + ".json")]))
    gates.append((d / "ict32_joint.py", []))
    receipt["gates"] = {}
    for i, (script, options) in enumerate(gates):
        key = f"{i+1}-{script.stem}"
        if "--trial" in options:
            key += "-" + options[options.index("--trial") + 1]
        print(key, flush=True)
        with (work / (key + ".log")).open("xb") as log:
            result = subprocess.run([sys.executable, "-B", script, *options], env=env,
                                    cwd=script.parent, stdout=log, stderr=subprocess.STDOUT)
        receipt["gates"][key] = result.returncode
        (work / "local.json").write_text(json.dumps(receipt, indent=2), encoding="utf8")
        result.check_returncode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="run all nine Linux acceptance gates")
    mode.add_argument("--demo", action="store_true", help="open an interactive Linux Chromium session")
    opts = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    local, baseline = private_roots(repo)
    source = local / "OJ32"
    reports = local / "public"
    info = verify(repo, source, reports, baseline)
    print(json.dumps(info), flush=True)
    if opts.run or opts.demo:
        check(sys.platform == "linux" and __debug__ and os.geteuid() != 0, "non-root Linux")
        check(shutil.which("pdftotext"), "pdftotext")
        for var in ["OP_CHROME", "OP_PLAYWRIGHT_SITE"]:
            check(os.environ.get(var) and Path(os.environ[var]).is_absolute()
                  and Path(os.environ[var]).exists(), var)
        check(os.access(os.environ["OP_CHROME"], os.X_OK), "Chrome executable")
        check((Path(os.environ["OP_PLAYWRIGHT_SITE"]) / "playwright").is_dir(), "Playwright")
        os.umask(0o077)
        work = Path(tempfile.mkdtemp(prefix="ict32-", dir=Path.home()))
        print(work, flush=True)
        for src, name in [(source, "OJ32"), (reports, "reports"), (baseline, "d379")]:
            shutil.copytree(src, work / name, copy_function=shutil.copyfile)
        verify(repo, work / "OJ32", work / "reports", work / "d379")
        info["integrated"] = integrate(work / "OJ32", prepare_review(work / "OJ32"))
        run(work, info, opts.demo)


if __name__ == "__main__":
    main()
