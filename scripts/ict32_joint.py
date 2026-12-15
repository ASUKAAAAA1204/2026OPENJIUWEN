"""Run inside the isolated ICT Linux workspace created by ict32_verify.py."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from check_lease import B, Lab, bundle_for

sys.path.append(os.environ["OP_PLAYWRIGHT_SITE"])
from playwright.sync_api import expect, sync_playwright


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def read(page, issuer, year):
    source = page.locator("#source")
    expect(source).to_be_enabled(timeout=10000)
    label = source.locator("option").filter(has_text=issuer).text_content()
    source.select_option(label=label)
    row = page.locator("#row")
    row.select_option(label=row.locator("option").filter(has_text=year).text_content())
    page.locator("#inspect").click()
    expect(page.locator("#result")).to_be_visible(timeout=9000)
    expect(page.locator("#coordinate")).to_contain_text(year + " 年度")


def exercise(ctx, page, origin, revoke, receipt):
    panel = page.locator("#review")
    read(page, "600519", "2023")
    expect(panel).to_be_empty()
    read(page, "688439", "2023")
    expect(panel).to_be_empty()
    read(page, "688439", "2024")
    expect(panel).to_be_visible()
    expect(panel.locator("details")).to_have_count(2)
    expect(panel).to_contain_text("达标转为未达标")
    expect(panel).to_contain_text("仍达标，引用已变")
    for row in panel.locator("summary").all():
        row.click()
    expect(panel.get_by_text("责任人待登记", exact=False)).to_be_visible()
    require(page.evaluate("document.documentElement.scrollWidth<=innerWidth"), "mobile overflow")
    receipt["scope_and_review"] = True
    require(revoke() == "APPLIED", "signed B revoke")
    expect(page.locator("#status")).to_contain_text("已撤权")
    expect(panel).to_be_empty()
    expect(page.locator("#amount")).to_be_empty()
    page.locator("#refresh").click()
    expect(page.locator("#source option")).to_have_count(2)
    read(page, "600519", "2023")
    receipt["revoked_B_and_rechecked_A"] = True
    peer = ctx.new_page()
    peer.goto(origin)
    read(peer, "600519", "2023")
    peer.locator("#logout").click()
    expect(peer.locator("#exit-status")).to_contain_text("已退出查阅", timeout=12000)
    for tab in (peer, page):
        expect(tab.locator("#amount")).to_be_empty()
        expect(tab.locator("#review")).to_be_empty()
        expect(tab.locator("#logout")).to_be_disabled()
    require(not ctx.cookies(origin), "session cookie still present")
    receipt["two_tab_exit"] = True


def main():
    require(__debug__ and sys.platform == "linux" and os.geteuid() != 0, "non-root Linux")
    demo = sys.argv[1:] == ["--demo"]
    require(demo or not sys.argv[1:], "unknown option")
    d = Path(__file__).resolve().parent
    work = d.parent
    result = {}
    with TemporaryDirectory(dir=work) as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ["OP_CHROME"], headless=not demo,
                                     chromium_sandbox=True, args=["--disable-background-networking"])
        result["browser"] = browser.version
        raw = bundle_for(d / "pin", work / "d379", work / "reports/fy2023.pdf")
        lab = Lab(Path(tmp), raw, d / "pin", work / "d379", ui=d / "FE/ui-p1")
        with lab.serve(create=True) as (url, send, _):
            address = urlsplit(url)
            require(address.hostname == "127.0.0.1", "local endpoint required")
            origin = "http://" + address.netloc
            ctx = browser.new_context(viewport={"width": 1250 if demo else 390, "height": 850},
                                      service_workers="block", accept_downloads=False)
            errors = []
            ctx.on("page", lambda p: p.on("pageerror", lambda _: errors.append("pageerror")))
            def restrict(route):
                target = urlsplit(route.request.url)
                if target.scheme == "http" and target.netloc == address.netloc and target.path in {
                    "/", "/app.js", "/api/state", "/api/list", "/api/inspect", "/api/logout"
                }:
                    return route.continue_()
                errors.append("unexpected request")
                return route.abort()
            ctx.route("**/*", restrict)
            page = ctx.new_page()
            try:
                page.goto(url)
            except Exception:
                raise RuntimeError("one-time entry failed") from None
            require(page.url == origin + "/", "entry was not consumed")
            if demo:
                print("选择振华风光 → 2024 年度本期 → 核验摘录。查阅有效期 120 秒。关闭浏览器结束演示。", flush=True)
                while browser.is_connected() and ctx.pages:
                    try:
                        ctx.pages[0].wait_for_timeout(300)
                    except Exception:
                        if browser.is_connected() and ctx.pages:
                            raise
            else:
                exercise(ctx, page, origin, lambda: send(lab.packet(B, 1, revoke=True)), result)
                require(not errors, "browser errors")
                with (work / "joint.json").open("x", encoding="utf8") as out:
                    json.dump(result, out, indent=2)
            browser.close()


if __name__ == "__main__":
    main()
