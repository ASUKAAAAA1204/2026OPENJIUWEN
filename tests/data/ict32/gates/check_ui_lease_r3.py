"""FE-L3 real Chrome over a real P1 service. No private launch URLs or keys are logged.
Run inside the pinned SDK venv, with OP_PLAYWRIGHT_SITE pointing to an offline Playwright site.
Every run creates a new receipt, including failed acceptance gates. Never overwrite a prior trial.
"""
import sys
import os
from pathlib import Path
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit

if not __debug__:
    raise RuntimeError("tests require assertions")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--chrome",type=Path,required=True)
parser.add_argument("--pins",type=Path,required=True)
parser.add_argument("--backend",type=Path,required=True)
parser.add_argument("--out",type=Path,required=True)
parser.add_argument("--ui",type=Path,default=Path(__file__).resolve().parents[1]/"ui-p1")
parser.add_argument("--trial",required=True,choices=["cross120","live","isolation"])
args=parser.parse_args()
for attr in ("chrome","pins","backend","ui","out"):
    setattr(args,attr,getattr(args,attr).resolve())
sys.path.append(os.environ["OP_PLAYWRIGHT_SITE"])

from check_durable import bundle_for, A, B
from check_lease import Lab
from playwright.sync_api import sync_playwright

def now():
    return time.time_ns()//1_000_000

def check(p, script, name, timeout=5800):
    start=time.monotonic()
    while not p.evaluate(script):
        if (time.monotonic()-start)*1000>timeout:
            raise AssertionError(name+" | "+p.locator("#status").text_content())
        p.wait_for_timeout(25)

def empty(p):
    assert p.locator("#result").is_hidden()
    assert not any(p.locator(s).text_content() for s in ("#label","#amount","#coordinate"))
    assert p.evaluate("localStorage.length+sessionStorage.length===0")

def cleared(p):
    check(p, "document.querySelector('#result').hidden&&window.clearedAt!==null","clear detail")
    empty(p)
    return p.evaluate("clearedAt")

def watch(p):
    p.evaluate("""() => {
        if(window.clearObserver)window.clearObserver.disconnect();
        window.clearedAt=null;
        window.shows=0;
        const box=document.querySelector('#result');
        window.clearObserver=new MutationObserver(()=>{
          if(box.hidden&&['#amount','#label','#coordinate'].every(q=>!document.querySelector(q).textContent)){
            window.clearedAt??={mono:performance.now(),wall:Date.now()};
          } else {window.shows++;}
        });
        window.clearObserver.observe(box,{attributes:true,childList:true,subtree:true,characterData:true});
    }""")

def layout(p):
    assert p.evaluate("""()=>innerWidth===390&&document.documentElement.scrollWidth<=innerWidth&&
      [...document.querySelectorAll('button,select,summary')].every(n=>!n.offsetHeight||(
       n.offsetHeight>=44&&n.getBoundingClientRect().right<=innerWidth&&n.getBoundingClientRect().x>=0))""")

def ready(p,n):
    check(p,"document.querySelector('#source').options.length==="+str(n+1)+"&&!document.querySelector('#source').disabled","catalog")
    empty(p)
    layout(p)

def read(p, coord):
    check(p,"document.querySelector('#status').textContent==='本机只读核验通过'","manual read")
    assert p.locator("#result").is_visible()
    assert coord in p.locator("#coordinate").inner_text()
    answer=p.locator("#amount").inner_text()
    assert "人民币元" in answer
    layout(p)
    return answer

def choose(p,index):
    p.select_option("#source",index=index)
    p.select_option("#row",index=1)
    empty(p)
    p.click("#inspect")
    return read(p,"P63" if index==1 else "P128")

def one_click(p,clicks,previous,expected,coord="P63"):
    check(p,"!document.querySelector('#inspect').disabled","ready for manual verification")
    p.wait_for_timeout(950)
    empty(p)
    assert clicks[p]==previous
    assert p.locator("#inspect").inner_text()=="重新核验"
    p.locator("#row").focus()
    p.keyboard.press("Tab")
    assert p.evaluate("document.activeElement.id==='inspect'")
    p.keyboard.press("Enter")
    assert read(p,coord)==expected
    assert clicks[p]==previous+1

def sha(path):
    return sha256(path.read_bytes()).hexdigest()

def hashes():
    paths=[args.ui/n for n in ("app.js","evidence.html")]+[args.backend/n for n in
         ("lease_office.py","lease_floor.py","lease_boot.py","check_lease.py",
         "durable_office.py","source_floor.py","v2/evidence_office.py","v2/provision_public_fixture.py")]
    return {path.name:sha(path) for path in paths}

def run(td,res):
    private=Path(td)
    raw=bundle_for(args.backend/"pin",args.pins/"d379",args.pins/"reports/fy2023.pdf")
    res["sha256"]=hashes()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=args.chrome,headless=True,chromium_sandbox=True,
            args=["--disable-breakpad","--disable-crash-reporter","--disable-background-networking",
                  "--no-proxy-server","--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        res["chrome"]=browser.version
        res["qa_sha256"]=sha(Path(__file__))
        ctx=browser.new_context(viewport={"width":390,"height":810},locale="zh-CN",
                          service_workers="block",accept_downloads=False)
        allowed=set()
        faults=[]
        clicks={}
        def local(route):
            r=route.request
            target=urlsplit(r.url)
            if target.scheme!="http" or target.netloc not in allowed or target.path not in (
                    "/","/app.js","/api/state","/api/inspect","/api/list"):
                faults.append("unapproved network request")
                return route.abort()
            return route.continue_()
        ctx.route("**/*",local)
        def tab(url):
            loc=urlsplit(url)
            assert loc.hostname=="127.0.0.1"
            allowed.add(loc.netloc)
            p=ctx.new_page()
            p.set_default_timeout(5500)
            p.on("pageerror",lambda _:faults.append("page error"))
            clicks[p]=0
            def count(req):
                if urlsplit(req.url).path=="/api/inspect":
                    clicks[p]+=1
            p.on("request",count)
            try:
                response=p.goto(url)
            except Exception:
                raise AssertionError("entry failed") from None
            assert p.url=="http://"+loc.netloc+"/" and response.status==200
            assert response.headers["cache-control"]=="no-store"
            return p
        lab=Lab(private,raw,args.backend/"pin",args.pins/"d379",ui=args.ui,ttl=20000 if args.trial=="isolation" else 120000)
        action=args.trial
        with lab.serve(create=True) as (url,send,proc):
            p=tab(url)
            ready(p,2)
            aa=choose(p,1)
            if action=="cross120":
                watch(p)
                initial=p.evaluate("known.get(document.querySelector('#source').value).data")
                assert int(initial["expires_ms"])-int(initial["issued_ms"])==120000
                assert send(lab.packet(B,1,revoke=True))=="APPLIED"
                check(p,"document.querySelector('#verify-items .record[data-level=stop]')!==null","B revoked")
                start=now()
                res["A_lease_ms"]=120000
                while now()<initial["expires_ms"]+900:
                    p.wait_for_timeout(100)
                event=cleared(p)
                delta=event["wall"]-initial["expires_ms"]
                res["natural_expiry_delta_ms"]=delta
                res["real_wait_this_page_ms"]=now()-start
                res["before_expiry_other_clear"]=delta<0
                assert 0<=delta<=500, "expiry clearance threshold"
                assert clicks[p]==1
                p.close()
            elif action=="live":
                watch(p)
                prior=clicks[p]
                assert send(lab.packet(A,2))=="APPLIED"
                cleared(p)
                one_click(p,clicks,prior,aa)
                res["same_epoch_change_manual_only"]=True
                prior=clicks[p]
                watch(p)
                ctx.set_offline(True)
                cleared(p)
                ctx.set_offline(False)
                one_click(p,clicks,prior,aa)
                res["reconnected_manual_only"]=True
                # A real active older lease from this same audience remains cryptographically
                # valid. It must still be rejected after offline/reconnect and a newer lease.
                prior=clicks[p]
                replay=lab.initial[0]["hint"]
                assert replay["data"]["expires_ms"]>now()+5000
                def echo(route):
                    route.fulfill(status=200,json={"status":"AVAILABLE","hints":[replay,lab.initial[1]["hint"]]})
                p.route("**/api/state",echo)
                check(p,"document.querySelector('#live-auth').textContent.includes('不可用')","old signed lease")
                empty(p)
                assert now()<replay["data"]["expires_ms"]
                p.unroute("**/api/state",echo)
                one_click(p,clicks,prior,aa)
                res["reconnect_rejects_unexpired_older_valid_signature"]=True
                # Verify an old successful read arriving after a lease replacement cannot paint.
                pending=[]
                def stall(route):
                    response=route.fetch()
                    assert response.status==200 and response.json()["status"]=="READ_ONLY_VERIFIED"
                    pending.append((route,response))
                p.route("**/api/inspect",stall,times=1)
                p.click("#inspect");empty(p);watch(p)
                until=time.monotonic()+5
                while not pending and time.monotonic()<until:
                    p.wait_for_timeout(35)
                assert pending
                prior=clicks[p]
                assert send(lab.packet(A,3))=="APPLIED"
                check(p,"document.querySelector('#status').textContent.includes('凭证已更新')","lease switch")
                pending[0][0].fulfill(response=pending[0][1])
                p.wait_for_timeout(650)
                assert p.evaluate("window.shows===0")
                one_click(p,clicks,prior,aa)
                res["pre_renewal_200_never_reappears"]=True
                watch(p);prior=clicks[p]
                p.evaluate("""()=>{Object.defineProperty(document,"hidden",{configurable:true,get:()=>true});
                  document.dispatchEvent(new Event("visibilitychange"));}""")
                cleared(p)
                p.evaluate("""()=>{delete document.hidden;document.dispatchEvent(new Event('visibilitychange'));}""")
                one_click(p,clicks,prior,aa)
                res["emulated_hidden_manual_only"]=True
                # The two B tabs display valid extracts before withdrawal. A third request
                # legitimately returned 200 but delivery to the browser is held until later.
                b=tab(p.url);c=tab(p.url);race=tab(p.url)
                for page in (b,c,race):
                    ready(page,2)
                bb=choose(b,2)
                assert choose(c,2)==bb
                held=[]
                def delay(route):
                    response=route.fetch()
                    assert response.status==200 and response.json()["status"]=="READ_ONLY_VERIFIED"
                    held.append((route,response))
                race.route("**/api/inspect",delay,times=1)
                race.select_option("#source",index=2);race.select_option("#row",index=2)
                watch(race)
                race.click("#inspect")
                limit=time.monotonic()+5
                while not held and time.monotonic()<limit:
                    race.wait_for_timeout(35)
                assert held and race.locator("#inspect").is_disabled()
                for page in (p,b,c):
                    assert page.locator("#result").is_visible()
                    watch(page)
                sent=now()
                assert send(lab.packet(B,1,revoke=True))=="APPLIED"
                ack=now()
                times=[cleared(page)["wall"] for page in (b,c)]
                res["withdraw_ack_to_dom_ms"]=[v-ack for v in times]
                res["withdraw_send_to_dom_ms"]=[v-sent for v in times]
                assert all(sent<=v<=ack+1500 for v in times), "withdrawal threshold"
                for page in (b,c,race):
                    check(page,"document.querySelector('#status').textContent.includes('已撤权')","revoked")
                    empty(page)
                    assert bb not in page.locator("body").text_content()
                    assert "版本 2" in page.locator('#verify-items .record[data-level="stop"]').text_content()
                    layout(page)
                held[0][0].fulfill(response=held[0][1])
                race.wait_for_timeout(950)
                assert race.evaluate("window.shows===0")
                assert p.evaluate("window.clearedAt===null") and read(p,"P63")==aa
                res["A_unchanged_B_late_reply_never_displayed"]=True
                for page in (b,c,race):
                    page.close()
                # Begin with a successful status and no status request in flight.
                watch(p)
                check(p,"!pending&&healthy&&performance.now()-lastOK<135","steady feed")
                last=p.evaluate("lastOK")
                # Stop only the isolated child created by this context; no network interception
                # remains when the browser closes. Resume the child even if the test fails.
                import signal
                proc.send_signal(signal.SIGSTOP)
                try:
                    event=cleared(p)
                    assert proc.poll() is None and p.evaluate("lastOK")==last
                finally:
                    proc.send_signal(signal.SIGCONT)
                elapsed=event["mono"]-last
                res["last_complete_verify_to_dom_ms"]=round(elapsed,2)
                assert 0<=elapsed<=1200, "silent transport threshold"
                res["silenced_only_child_process"]=True
                one_click(p,clicks,clicks[p],aa)
                res["resume_requires_manual_action"]=True
                p.close()
            else:
                isolation(p,lab,raw,send,clicks,aa,res,tab)
                p.close()
        if action=="cross120":
            with lab.serve() as (url,send,proc):
                assert ctx.request.get(url.split("?")[0]).status==404
                p=tab(url)
                check(p,"document.querySelector('#live-auth').textContent.includes('不可用')","expired rebind")
                empty(p)
                assert clicks[p]==0 and p.locator("#inspect").is_disabled()
                assert send(lab.packet(A,2))=="APPLIED"
                check(p,"document.querySelector('#live-auth').textContent.includes('已验签')","lease renewal")
                p.wait_for_timeout(1000)
                assert clicks[p]==0
                empty(p)
                p.click("#refresh");ready(p,1)
                assert "688439" not in p.locator("body").text_content()
                assert choose(p,1)==aa
                assert clicks[p]==1
                res["new_entry_only_A_after_120s_fresh_grant_manual_only"]=True
                p.close()
        ctx.close();browser.close()
        assert not faults, "browser/network failures"
        res["foreign_page_requests"]=0
        res["page_errors"]=0
        assert hashes()==res["sha256"],"inputs changed mid-run"

def isolation(p,lab,raw,send,clicks,aa,res,tab):
    b=tab(p.url);ready(b,2)
    bb=choose(b,2)
    watch(b)
    end=lab.initial[1]["hint"]["data"]["expires_ms"]
    renew=lab.packet(A,2,ttl=120000)
    assert send(renew)=="APPLIED"
    check(p,"document.querySelector('#result').hidden","A rotated")
    one_click(p,clicks,1,aa)
    watch(p)
    while now()<end+650:
        b.wait_for_timeout(100)
    event=cleared(b)
    res["B_natural_expiry_delta_ms"]=event["wall"]-end
    assert 0<=event["wall"]-end<=500, "B expiry threshold"
    assert not b.locator("#verify-items .record[data-level=stop]").count()
    assert "已撤权" not in b.locator("#status").inner_text()
    assert p.evaluate("window.clearedAt===null") and read(p,"P63")==aa
    res["only_B_expired_A_stays_and_no_revocation_claim"]=True
    b.close()
    def altered(stamp):
        def handler(route):
            route.fulfill(status=200,json={"status":"AVAILABLE","hints":[stamp]})
        return handler
    def test(case,stamp):
        prior=clicks[p]
        assert p.locator("#result").is_visible()
        handle=altered(stamp)
        p.route("**/api/state",handle)
        check(p,"document.querySelector('#live-auth').textContent.includes('不可用')",case)
        empty(p)
        p.unroute("**/api/state",handle)
        one_click(p,clicks,prior,aa)
        res.setdefault("injected_rejected_states",[]).append(case)
    # Replay an old but signed lease; inject malformed or wrong audience data only into the browser.
    test("old_lease_after_new",lab.initial[0]["hint"])
    test("same_seq_other_signature",lab.packet(A,2,ttl=120000)["hint"])
    test("valid_operator_wrong_audience",lab.packet(A,3,who=1)["hint"])
    test("wrong_epoch",lab.packet(A,3,override={"epoch_sha256":"0"*64})["hint"])
    test("future_not_usable",lab.packet(A,3,issued=now()+5000)["hint"])
    test("v2_downgrade",raw["active"][0]["hint"])
    test("tampered_signature",dict(renew["hint"],signature="00"*64))
    # A greater than two-second discrepancy must lock out the entire page.
    p.evaluate("""() => {const real=Date.now.bind(Date); Date.now=()=>real()-8000;}""")
    check(p,"document.querySelector('#status').textContent.includes('时间异常')","clock drift")
    empty(p)
    p.wait_for_timeout(800)
    assert p.locator("#refresh").is_disabled() and p.locator("#inspect").is_disabled()
    res["emulated_clock_drift_locks_session"]=True

result={"trial":args.trial,"started_ms":now(),"passed":False,
        "scope":"Synthetic local grants for frozen public mappings; not real IAM or human acceptance."}
with args.out.open("x",encoding="utf-8") as f:
    try:
        with TemporaryDirectory(prefix="lease-ui-") as td:
            run(td,result)
        result["passed"]=True
    except Exception as ex:
        result["failed_type"]=type(ex).__name__
        if type(ex) is AssertionError:
            result["assertion"]=str(ex)[:160]
        raise
    finally:
        result["finished_ms"]=now()
        json.dump(result,f,indent=2,sort_keys=True,ensure_ascii=False)
        print(json.dumps(result,indent=2,sort_keys=True,ensure_ascii=False))

