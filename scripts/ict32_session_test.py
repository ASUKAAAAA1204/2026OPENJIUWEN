"""Browser + HTTP boundary test, with the frozen HTTP factory and a delayed test desk."""
import ast
from concurrent.futures import ThreadPoolExecutor
import hmac
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Event, RLock, Thread
from types import SimpleNamespace
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect
from ict32_session import with_logout
from ict32_verify import check, integrate, private_roots, projection


def sample(tmp):
    # Exercise the SQL layer separately from Linux's private_path gate.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/assurance_ledger/recompute"))
    import adapter
    import impact_rules
    from ict32_case import build
    event = build(impact_rules)
    outputs = []
    for _ in range(2):
        db = sqlite3.connect(tmp / "queue.db")
        try:
            with db:
                adapter.initialize(db)
                outputs.append(adapter.write_or_replay(db, event, impact_rules.reduce_event(event)))
                check(db.execute("select count(*) from review_queue").fetchone() == (2,), "duplicate")
        finally:
            db.close()
    check(outputs[0] == outputs[1], "replay")
    return projection(event, json.loads(outputs[0]))


def inspect_projection(d, amount, items):
    # Exercise the integrated LeaseDesk.inspect with a controlled upstream read.
    tree = ast.parse((d / "lease_office.py").read_bytes())
    tree.body = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "LeaseDesk"]
    class Stub:
        def inspect(self, source, row):
            return dict(status="READ_ONLY_VERIFIED", year=self.year, filing_year=2024, page=128,
                        column="本期", metric="营业收入", currency="人民币元", amount=self.amount,
                        label="688439 振华风光 · 2024 年报修订版")
    ns = dict(LocalDesk=Stub, office=SimpleNamespace(B="B"))
    exec(compile(tree, "lease_office.py", "exec"), ns)
    cls = ns["LeaseDesk"]
    desk = object.__new__(cls)
    desk.lock, desk._sync = RLock(), lambda: True
    desk.source_ids = {"a": "A", "b": "B"}
    desk.ui_hints = {"a": 1, "b": 2}
    desk.amount, desk.year = amount, 2024
    positive = desk.inspect("b", "current")
    check(positive["review"] == items, "current year")
    check("review" not in desk.inspect("a", "current"), "other issuer")
    desk.year = 2023
    check("review" not in desk.inspect("b", "prior"), "comparative")
    desk.year, desk.amount = 2024, "1.00"
    check("review" not in desk.inspect("b", "current"), "wrong amount")
    desk.ui_hints.clear()
    check(desk.inspect("b", "current") == {"status": "HOLD"}, "lost authority")
    return positive


def http_factory(path):
    # Isolate the original HTTP layer from Linux-only SDK imports.
    tree = ast.parse(path.read_bytes())
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                 and n.name in {"make_server", "octets", "unique_obj", "opaque"}]
    namespace = globals().copy()
    exec(compile(tree, str(path), "exec"), namespace)
    return namespace["make_server"]


def test(d, positive):
    entered, release = Event(), Event()

    def inspect(*_):
        entered.set()
        check(release.wait(10), "delayed read timed out")
        return {"amount": "stale-amount"}

    ui = d / "FE/ui-p1"
    desk = SimpleNamespace(operator=SimpleNamespace(public_bytes_raw=lambda: bytes(32)),
                           inspect=inspect, listing=lambda: {}, status=lambda: {})
    server, url = with_logout(http_factory(d / "v2/evidence_office.py"), desk,
                              (ui / "evidence.html").read_bytes(), (ui / "app.js").read_bytes())
    origin = "http://" + urlsplit(url).netloc
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with sync_playwright() as pw, ThreadPoolExecutor(1) as pool:
            browser = pw.chromium.launch(executable_path=os.getenv("OP_CHROME"), chromium_sandbox=True)
            context = browser.new_context(viewport={"width": 390, "height": 844})
            a, b = context.new_page(), context.new_page()
            errors = []
            for page in (a, b):
                page.on("pageerror", lambda e: errors.append(str(e)))
            a.goto(url)
            b.goto(origin)
            check(b.evaluate("""got=>{
                if(!validReview(got)||validReview({...got,year:2023}))return false;
                renderReview(got.review);
                document.getElementById('result').hidden=false;
                const ok=document.querySelectorAll('#review details').length===2 &&
                  document.documentElement.scrollWidth<=390;
                clear();
                return ok && document.getElementById('review').textContent==='';
            }""", positive), "mobile review and clear")
            cookie, = context.cookies(origin)
            def post(route, body="{}", source=origin):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=12)
                try:
                    conn.request("POST", "/api/" + route, body, {
                        "Cookie": cookie["name"] + "=" + cookie["value"],
                        "Origin": source, "Content-Type": "application/json"})
                    r = conn.getresponse()
                    return r.status, r.read()
                finally:
                    conn.close()
            check(post("logout", source="http://localhost")[0] == 404, "origin")
            check(post("logout", "[]")[0] == 404, "body")
            check(post("state")[0] == 200, "session before logout")
            pending = pool.submit(post, "inspect", json.dumps(dict(source_id="a"*32, row_id="b"*32)))
            check(entered.wait(3), "in-flight request")
            try:
                for page in (a, b):
                    page.evaluate("document.getElementById('amount').textContent='old-value'")
                with b.expect_request("**/api/logout"):
                    b.locator("#logout").click(timeout=3000)
                for page in (a, b):
                    expect(page.locator("#logout")).to_be_disabled(timeout=3000)
                    check(page.locator("#amount").text_content() == "", "cross-tab clear")
                check(post("state")[0] == 404, "reject during drain")
                check(not pending.done(), "delayed read still active")
            finally:
                release.set()
            check(pending.result() == (404, b""), "late response suppressed")
            expect(b.locator("#exit-status")).to_contain_text("已退出查阅", timeout=3000)
            check(not context.cookies(origin), "cookie removal")
            check(post("list")[0] == 404, "old cookie")
            check(context.request.get(url, max_redirects=0).status == 404, "burned launch")
            check(not errors, errors)
            browser.close()
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        worker.join()


if __name__ == "__main__":
    repo = Path(__file__).resolve().parents[1]
    staged = repo / "tests/data/ict32/backend"
    if staged.is_dir():
        backend = {"lease_office.py": staged / "lease_office.py",
                   "v2/evidence_office.py": staged / "evidence_office.py"}
    else:
        local, _ = private_roots(repo)
        backend = {"lease_office.py": local / "OJ32/lease_office.py",
                   "v2/evidence_office.py": local / "OJ32/v2/evidence_office.py"}
    with TemporaryDirectory() as tmp:
        copy = Path(tmp) / "OJ32"
        sources = {**backend,
                   "FE/ui-p1/app.js": repo / "ui/public/ict32/app.js",
                   "FE/ui-p1/evidence.html": repo / "ui/public/ict32/evidence.html"}
        for name, origin in sources.items():
            dest = copy / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin, dest)
        review = sample(Path(tmp))
        integrate(copy, review)
        test(copy, inspect_projection(copy, *review))
        print("PASS: SQL replay, review scope and mobile rendering")
        print("PASS: Chromium cross-tab exit, request drain, stale response and cookie rejection")
