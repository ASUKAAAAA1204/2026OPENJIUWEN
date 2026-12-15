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
from tempfile import TemporaryDirectory
from threading import Event, RLock, Thread
from types import SimpleNamespace
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect
from ict32_session import with_logout
from ict32_verify import check, integrate


def http_factory(path):
    # Isolate the original HTTP layer from Linux-only SDK imports.
    tree = ast.parse(path.read_bytes())
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                 and n.name in {"make_server", "octets", "unique_obj", "opaque"}]
    namespace = globals().copy()
    exec(compile(tree, str(path), "exec"), namespace)
    return namespace["make_server"]


def test(d):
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
            context = browser.new_context()
            a, b = context.new_page(), context.new_page()
            errors = []
            for page in (a, b):
                page.on("pageerror", lambda e: errors.append(str(e)))
            a.goto(url)
            b.goto(origin)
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
    src = Path(__file__).resolve().parents[1] / "outputs/ict32-local/OJ32"
    with TemporaryDirectory() as tmp:
        copy = Path(tmp) / "OJ32"
        for name in ["FE/ui-p1/app.js", "FE/ui-p1/evidence.html", "lease_office.py",
                     "v2/evidence_office.py"]:
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src / name, copy / name)
        integrate(copy)
        test(copy)
        print("PASS: Chromium cross-tab exit, request drain, stale response and cookie rejection")
