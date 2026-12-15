"""Synthetic status-only regression; private test keys exist only in the parent process."""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as Key
import source_floor as sf
from source_floor import Binding, Floor, FloorError, PROTO, STATE, VIEW, wire


def sample(operator, source, seq, state, *, birth=None, ttl=120_000, sid=None, scope=None):
    def seal(domain, data):
        return dict(data=data, signature=operator.sign(wire([PROTO,domain,data])).hex())
    if birth is None:
        birth = sf.now_ms()
    return {
        "registry": seal(STATE, dict(source=source, sequence=seq, status=state,
                             registry_scope_sha256=scope or source*64)),
        "hint": seal(VIEW, dict(tag="LOCAL_UI_STATE_V2", source_id=sid or source*32,
                                version=seq, status=state, issued_ms=birth, expires_ms=birth+ttl)),
    }


def bind(k):
    return Binding("lab-32", k.public_key().public_bytes_raw(),
                   {s:(s*32,s*64) for s in "ab"})


def check_reject(job):
    try:
        job()
    except FloorError:
        return True
    return False


def child():
    msg=json.loads(sys.stdin.buffer.readline())
    fs=Floor(Path(msg["left"]),Path(msg["right"]),
             Binding("lab-32",bytes.fromhex(msg["public"]),{s:(s*32,s*64) for s in "ab"}))
    if msg["action"]=="inspect":
        print(" ".join(k+":"+v["registry"]["data"]["status"] for k,v in fs.snapshot().items()))
        return
    if msg["action"]=="pre-commit":
        base=fs._store
        def stop(*args,**kwargs):
            base(*args,**kwargs)
            os._exit(43)
        fs._store=stop
    assert fs.install(msg["mark"])
    if msg["action"]=="post-commit":
        os._exit(44)
    raise AssertionError


def main():
    k=Key.generate()
    b=bind(k)
    A=sample(k,"a",1,"ACTIVE")
    B=sample(k,"b",1,"ACTIVE")
    revoked=sample(k,"b",2,"REVOKED")
    checks=[]
    with tempfile.TemporaryDirectory() as tmp:
        left, right=[Path(tmp)/x for x in ("main","independent")]
        left.mkdir(mode=0o700)
        right.mkdir(mode=0o700)
        fs=Floor(left,right,b)
        def run(action):
            data=dict(left=str(left),right=str(right),public=b.operator.hex(),
                      mark=revoked,action=action)
            result=subprocess.run([sys.executable,"-B",__file__,"child"],input=wire(data)+b"\n",
                                  stdout=subprocess.PIPE,timeout=15,check=False)
            return result.returncode,result.stdout.decode().strip()
        assert check_reject(fs.snapshot)
        checks.append("missing_store_never_provisions")
        fs.provision([A,B])
        assert fs.snapshot()=={"a":A,"b":B}
        assert check_reject(lambda:fs.provision([A,B]))
        checks.append("explicit_provision_only")
        initial=fs.paths[0].read_bytes()
        assert run("inspect")== (0,"a:ACTIVE b:ACTIVE")
        checks.append("restart_active")
        assert check_reject(lambda: Floor(left,right,Binding("other",b.operator,dict(b.scopes))).snapshot())
        assert check_reject(lambda: Floor(left,right,bind(Key.generate())).snapshot())
        checks.append("wrong_service_authority_hold")
        assert fs.install(A)
        for p in [sample(k,"b",1,"ACTIVE",birth=sf.now_ms()-123),sample(k,"b",2,"ACTIVE"),
                  sample(k,"b",2,"REVOKED",ttl=120001),sample(k,"b",2,"REVOKED",sid="a"*32),
                  sample(k,"b",2,"REVOKED",scope="a"*64),sample(k,"b",2,"REVOKED",birth=sf.now_ms()-121000),
                  sample(Key.generate(),"b",2,"REVOKED"),sample(k,"b",True,"ACTIVE")]:
            assert not fs.install(p)
        checks.append("reject_conflict_wrong_scope_key_and_expiry")
        assert run("pre-commit")[0]==43
        assert run("inspect")== (0,"a:ACTIVE b:ACTIVE")
        checks.append("process_exit_precommit_unchanged")
        assert run("post-commit")[0]==44
        assert run("inspect")== (0,"a:ACTIVE b:REVOKED")
        checks.append("process_exit_postcommit_only_B_revoked")
        assert not fs.install(B)
        assert fs.install(revoked)
        assert not fs.install(sample(k,"b",2,"REVOKED",birth=sf.now_ms()-487))
        assert fs.snapshot()=={"a":A,"b":revoked}
        checks.append("stale_same_sequence_conflict_and_idempotence")
        old=sf.now_ms
        try:
            sf.now_ms=lambda:old()+180_000
            assert fs.snapshot()["b"]==revoked and not fs.install(B)
        finally:
            sf.now_ms=old
        checks.append("expired_tombstone_retained")
        current=fs.paths[0].read_bytes()
        fs.paths[0].write_bytes(initial)
        assert check_reject(fs.snapshot)
        fs.paths[0].write_bytes(current)
        checks.append("old_main_db_new_witness_holds")
        saved=fs.paths[1].read_bytes()
        fs.paths[1].unlink()
        assert check_reject(fs.snapshot)
        assert not fs.paths[1].exists()
        fs.paths[1].write_bytes(saved)
        fs.paths[1].chmod(0o600)
        assert fs.snapshot()["b"]==revoked
        checks.append("missing_witness_holds_repair")
        with sqlite3.connect(fs.paths[0]) as cx:
            cx.execute("UPDATE events SET pair=? WHERE source='a'", (wire(revoked),))
        assert check_reject(fs.snapshot)
        checks.append("altered_record_holds")
        fs.paths[0].chmod(0o644)
        assert check_reject(fs.snapshot)
        checks.append("nonprivate_file_holds")
        assert len(checks)==13
        print(json.dumps({"suite":"floor-local-only","checks":checks,"count":len(checks)}))


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("do not disable assertions")
    child() if len(sys.argv)>1 else main()

