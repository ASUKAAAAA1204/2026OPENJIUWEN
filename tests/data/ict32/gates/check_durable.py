"""Native v2 HTTP contract + fresh OS processes. Output summaries only; no credentials."""
import argparse
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
from urllib.parse import urlsplit

here=Path(__file__).resolve().parent
A="LOCAL_600519_STRUCTURED_MAPPING"
B="LOCAL_688439_STRUCTURED_MAPPING"


def bundle_for(stage,baseline,public_a):
    msg=subprocess.check_output([sys.executable,"-B",str(here/"v2/provision_public_fixture.py"),
                                 str(baseline),str(stage/"W"),str(stage/"R"),str(stage/"I"),
                                 str(public_a)],timeout=40)
    return json.loads(msg)


def binding(bundle):
    return sha256(bytes.fromhex(bundle["operator"])).hexdigest()


class Client:
    def __init__(self,url):
        self.u=urlsplit(url)
        assert self.u.hostname=="127.0.0.1" and self.u.scheme=="http"
        self.cookie=""
        conn=HTTPConnection("127.0.0.1",self.u.port,timeout=5)
        conn.request("GET","/?"+self.u.query)
        res=conn.getresponse()
        assert res.status==303
        self.cookie=res.getheader("Set-Cookie").split(";",1)[0]
        assert self.cookie.startswith("read_evidence=")
        res.read();conn.close()
    def post(self,route,body=None,*,as_cookie=None):
        conn=HTTPConnection("127.0.0.1",self.u.port,timeout=10)
        conn.request("POST",route,json.dumps(body or {}),{
            "Content-Type":"application/json","Cookie":self.cookie if as_cookie is None else as_cookie,
            "Origin":"http://"+self.u.netloc})
        res=conn.getresponse()
        code,raw=res.status,res.read()
        conn.close()
        if as_cookie is not None:
            assert code==404 and not raw
            return
        assert code==200
        return json.loads(raw)
    def inspect(self,source):
        return [self.post("/api/inspect",dict(source_id=source["source_id"],row_id=row["row_id"]))
                for row in source["rows"]]


@contextmanager
def service(tmp,bundle,stage,baseline,*,provision=False,profile="dual",ui=None):
    d=tmp/"db"
    w=tmp/"anchor"
    cmd=[sys.executable,"-B",str(here/"durable_office.py"),"--root",str(d),"--witness",str(w),
        "--operator-pin",binding(bundle),"--workbench-exact",str(stage/"W"),"--baseline",str(baseline),
        "--service","LOCAL-3.2","--profile",profile]
    if provision:
        d.mkdir(mode=0o700)
        w.mkdir(mode=0o700)
        cmd.append("--provision")
    if ui:
        cmd.extend(["--ui",str(ui)])
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    q=Queue()
    def consume():
        for line in proc.stdout:
            q.put(line.decode().strip())
        q.put(None)
    Thread(target=consume,daemon=True).start()
    def write(packet):
        proc.stdin.write(json.dumps(packet,ensure_ascii=False,separators=(",",":")).encode()+b"\n")
        proc.stdin.flush()
    def send(packet):
        write(packet)
        while True:
            v=q.get(timeout=20)
            if v is None:
                raise RuntimeError("service stopped")
            if v in ("APPLIED","HOLD"):
                return v
    try:
        write(bundle)
        while True:
            v=q.get(timeout=40)
            if v is None: raise RuntimeError("service closed")
            if v.startswith("http://127.0.0.1:"): break
        yield v,send,proc
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)
        proc.stdin.close()
        proc.stdout.close()


def main():
    if not __debug__: raise SystemExit("normal Python mode only")
    p=argparse.ArgumentParser()
    p.add_argument("--stage",type=Path,default=here/"pin")
    p.add_argument("--baseline",type=Path,required=True)
    p.add_argument("--public-a",type=Path,required=True)
    p.add_argument("--ui",type=Path)
    args=p.parse_args()
    bundle=bundle_for(args.stage,args.baseline,args.public_a)
    ids={k:v["opaque_id"]for k,v in bundle["sources"].items()}
    def office(**kw):
        return service(t,bundle,args.stage,args.baseline,ui=args.ui,**kw)
    def rows(c):
        return {s["source_id"]:s for s in c.post("/api/list")["sources"]}
    def confirm(c,src,n):
        got=c.inspect(src)
        assert len(got)==n and all(x["status"]=="READ_ONLY_VERIFIED"for x in got)
        return got
    with tempfile.TemporaryDirectory() as tmp:
        t=Path(tmp)
        with office(provision=True) as (url,send,proc):
            c=Client(url)
            desc=rows(c)
            assert set(desc)==set(ids.values())
            ra=confirm(c,desc[ids[A]],1)
            rb=confirm(c,desc[ids[B]],2)
            assert {r["page"]for r in ra}=={63} and {r["page"]for r in rb}=={128}
            oldcookie=c.cookie
        main=t/"db/floor.sqlite"
        aux=t/"anchor/floor.sqlite"
        old=main.read_bytes()
        with office() as (url,send,proc):
            c=Client(url)
            c.post("/api/list",as_cookie=oldcookie)
            desc=rows(c)
            confirm(c,desc[ids[A]],1)
            confirm(c,desc[ids[B]],2)
            assert send(bundle["demo_revoke_b"])=="APPLIED"
            assert rows(c).keys()=={ids[A]}
            assert c.inspect(desc[ids[B]])==[{"status":"HOLD"}]*2
            confirm(c,desc[ids[A]],1)
            proc.kill();proc.wait(timeout=10)
        with office() as (url,send,proc):
            c=Client(url)
            desc2=rows(c)
            assert desc2.keys()=={ids[A]} and c.inspect(desc[ids[B]])==[{"status":"HOLD"}]*2
            assert c.inspect(desc[ids[A]])==[{"status":"HOLD"}]
            confirm(c,desc2[ids[A]],1)
            older=next(a for a in bundle["active"]if a["registry"]["data"]["source"]==B)
            assert send(older)=="HOLD"
            status=c.post("/api/state")
            assert {i["data"]["source_id"]:i["data"]["status"] for i in status["hints"]}=={
                   ids[A]:"ACTIVE", ids[B]:"REVOKED"}
        with office(profile="a-only") as (url,_,proc):
            c=Client(url)
            assert rows(c).keys()=={ids[A]}
            assert [h["data"]["source_id"] for h in c.post("/api/state")["hints"]]==[ids[A]]
        for target in (main,aux):
            raw=target.read_bytes()
            for cell in (ra+rb):
                assert cell["amount"].encode() not in raw
            assert oldcookie.encode() not in raw
        good=main.read_bytes()
        main.write_bytes(old)
        with office() as (url,_,proc):
            c=Client(url)
            assert not rows(c) and c.post("/api/state")==dict(status="HOLD",hints=[])
        main.write_bytes(good)
        aux.rename(aux.with_suffix(".backup"))
        with office() as (url,_,proc):
            c=Client(url)
            assert not rows(c) and c.post("/api/state")==dict(status="HOLD",hints=[])
        assert not aux.exists()
        aux.with_suffix(".backup").rename(aux)
        with office() as (url,_,proc):
            c=Client(url)
            desc=rows(c)
            assert desc.keys()=={ids[A]}
            confirm(c,desc[ids[A]],1)
    print(json.dumps(dict(suite="real-loopback-P0",http_processes=7,native_reads_verified=9,
        initial_coverage=[1,2],normal_restart=True,stale_cookie_rejected=True,stale_row_rejected=True,
        after_commit_sigkill=True,restart_only_A=True,B_prompt_verified=True,A_only_does_not_see_B=True,
        stale_grant_rejected=True,detached_guard_hold=True,old_main_hold=True,restored_A_only=True,
        browser_verified_in_this_suite=False,tenant_verified=False)))


if __name__=="__main__":
    main()

