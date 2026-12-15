"""P1 true-time check. No clock injection; four public documents, real SDK and HTTP."""
from check_lease import Lab, Client, A, B, bundle_for, now_ms, HERE
import argparse
from pathlib import Path
import tempfile
import json
import time


def args():
    p=argparse.ArgumentParser()
    for key in ("baseline","public-a","ui"):
        p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--stage",type=Path,default=HERE/"pin")
    return p.parse_args()


def rows(c):
    return {s["source_id"]:s for s in c.post("/api/list")["sources"]}


def check(c, ref, pages):
    got = c.inspect(ref)
    assert [g["page"] for g in got] == pages
    assert all(g["status"]=="READ_ONLY_VERIFIED" for g in got)
    return got


def main():
    opts=args()
    raw=bundle_for(opts.stage,opts.baseline,opts.public_a)
    with tempfile.TemporaryDirectory() as tmp:
        lab=Lab(Path(tmp),raw,opts.stage,opts.baseline,ui=opts.ui)
        a,b = lab.refs[A],lab.refs[B]
        with lab.serve(create=True) as (url,send,proc):
            started=time.monotonic()
            c=Client(url)
            initial=rows(c)
            assert initial.keys()=={a,b}
            first=check(c,initial[a],[63])
            check(c,initial[b],[128,128])
            old_session=c.cookie
            assert send(lab.packet(B,1,revoke=True,ttl=1000))=="APPLIED"
            assert rows(c).keys()=={a}
            assert c.inspect(initial[b])==[{"status":"HOLD"}]*2
            print("REAL_TIME_STARTED",flush=True)
            time.sleep(120.2)
            elapsed=time.monotonic()-started
            assert elapsed>=120 and rows(c)=={}
            assert c.post("/api/state")=={"status":"HOLD","hints":[]}
            assert c.inspect(initial[a])==[{"status":"HOLD"}]
            proc.kill()
            proc.wait(timeout=10)
        with lab.serve() as (url,send,proc):
            c=Client(url)
            c.post("/api/list",as_cookie=old_session)
            assert rows(c)=={}
            assert send(lab.initial[0])=="HOLD"
            assert send(lab.packet(B,2))=="HOLD"
            assert send(lab.packet(A,2))=="APPLIED"
            fresh=rows(c)
            assert fresh.keys()=={a}
            assert c.inspect(initial[a])==[{"status":"HOLD"}]
            next_row=check(c,fresh[a],[63])
            assert first[0]["amount"]==next_row[0]["amount"]
            assert c.inspect(initial[b])==[{"status":"HOLD"}]*2
            hints=c.post("/api/state")["hints"]
            assert len(hints)==1
            h=hints[0]["data"]
            assert h["source_id"]==a and h["version"]==1 and h["lease_sequence"]==2
            assert h["epoch_sha256"]==lab.initial[0]["hint"]["data"]["epoch_sha256"]
        with lab.serve() as (url,send,proc):
            c=Client(url)
            fresh=rows(c)
            assert fresh.keys()=={a}
            check(c,fresh[a],[63])
            assert send(lab.packet(B,2))=="HOLD"
        print(json.dumps(dict(suite="P1_REAL_ELAPSED_NATIVE",elapsed_ms=int(elapsed*1000),
              services=3,reads=5,scope="public 600519 p63;688439 p128x2; synthetic authorities",
              clock_injected=False,expired_projection_empty=True,expired_cookie_replay_blocked=True,
              sigkill=True,unrenewed_on_restart=True,same_epoch_A_renewed=True,
              obsolete_row_rejected=True,B_no_renew_before_or_after_second_restart=True,
              browser_tested=False,production_IAM=False)))


if __name__=="__main__":
    if not __debug__: raise SystemExit("assertions required")
    main()
