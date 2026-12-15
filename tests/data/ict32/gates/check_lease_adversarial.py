"""D32-001 P1: test supervisor, dual-reader semantics, real inter-process conflict and failures."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from tempfile import TemporaryDirectory
from pathlib import Path
from check_lease import Lab, Client, A, B, bundle_for, Key, now_ms, sign
from check_lease_real import args, rows, check
from lease_boot import verify_ticket, START_DOMAIN
from lease_floor import ClockGuard, verified
from source_floor import FloorError, digest, InvalidInput, Binding
import json
import time
import sys


def rejected(fn):
    try:
        fn()
    except (FloorError, InvalidInput, FileNotFoundError):
        return True
    raise AssertionError("expected refusal")


def check_clock(lab):
    # Disjoint test: exact boundary assertions with explicit validation instant.
    one=lab.packet(A,1,issued=1000,ttl=10)
    b=Binding(lab.service,lab.operator.public_key().public_bytes_raw(),
              {n:(i,lab.scopes[n]) for n,i in lab.refs.items()})
    for t in (999,1010):
        rejected(lambda:verified(one,b,fresh_at=t))
    assert verified(one,b,fresh_at=1000)[0]==A
    assert verified(one,b,fresh_at=1009)[0]==A
    clock=[2_000_000,100]
    observe=lambda:ClockGuard(lambda:clock[0],lambda:clock[1]*1000000)
    t=observe()
    assert t.check()==clock[0]
    clock[0]-=1
    rejected(t.check)
    clock[0]+=1
    rejected(t.check)
    t=observe()
    clock[1]+=2001
    rejected(t.check)
    t=observe()
    clock[0]+=600_000
    clock[1]+=600_000
    rejected(t.check)
    rejected(lambda:observe().check(clock[0]+1))
    return dict(future_and_end_rejected=True,start_and_end_minus_1=True,
                rollback_latched=True,monotonic_drift=True,session_expired=True,
                retained_issue_time_gate=True)


def first_entry(lab):
    req=lab.request("a"*64,create=True)
    assert not (lab.db/"floor-v3.sqlite").exists()
    rejected(lambda:lab.request("b"*64,create=True))
    rejected(lambda:lab.request("c"*64))
    ticket=req["ticket"]
    args=[ticket,"a"*64,req["config"],lab.config_pin,lab.ids[0],"dual",req["enrollment"],
          lab.owner_pin,lab.supervisor_pin,ClockGuard()]
    assert verify_ticket(*args)
    for index,value in ((1,"b"*64),(3,"f"*64),(4,lab.ids[1]),(5,"a-only"),(6,None),
                        (7,lab.supervisor_pin),(8,lab.owner_pin)):
        bad=args.copy()
        bad[index]=value
        rejected(lambda:verify_ticket(*bad))
    for signer,t in ((lab.operator,now_ms()),(lab.supervisor,now_ms()-31000),
                     (lab.supervisor,now_ms()+20000)):
        altered=dict(ticket["data"],issued_ms=t,expires_ms=t+30000)
        rejected(lambda:verify_ticket(sign(signer,START_DOMAIN,altered),*args[1:]))
    return {"consumed_before_setup":True,"stale_challenge_refused":True,
            "altered_ticket_bindings_refused":7,"wrong_signer_or_time_refused":3}


def startup_error(lab, **kwargs):
    try:
        with lab.serve(**kwargs):
            raise AssertionError("invalid launch accepted")
    except RuntimeError as err:
        assert str(err)=="service closed"


def roles(lab):
    a,b=lab.refs[A],lab.refs[B]
    with lab.serve(create=True) as (url,send,p):
        c=Client(url)
        original=rows(c)
        assert original.keys()=={a,b}
        main=lab.db/"floor-v3.sqlite"
        witness=lab.guard/"floor-v3.sqlite"
        before=main.read_bytes()
        with lab.serve(who=1) as (url2,send2,p2):
            c2=Client(url2)
            assert rows(c2)=={}
            assert send2(lab.initial[0])=="HOLD"
            assert send2(lab.packet(B,1,who=1))=="HOLD"
            assert send2(lab.packet(A,1,who=1))=="APPLIED"
            assert rows(c2).keys()=={a}
            assert c2.inspect(original[b])==[{"status":"HOLD"}]*2
            assert [x["data"]["source_id"] for x in c2.post("/api/state")["hints"]]==[a]
            check(c2,rows(c2)[a],[63])
            assert send(lab.raw["active"][0])=="HOLD"
            assert send(lab.packet(A,2,signer=lab.supervisor))=="HOLD"
            assert send(lab.packet(A,2,issued=now_ms()+1500))=="HOLD"
            assert send(lab.packet(A,3))=="HOLD"
            assert send(lab.packet(A,2,override={"epoch_sha256":"0"*64}))=="HOLD"
            assert send(lab.packet(A,2,override={"audience_sha256":"0"*64}))=="HOLD"
            assert send(lab.packet(A,2,ttl=120001))=="HOLD"
            assert send(lab.packet(A,2,ttl=100))=="HOLD"
            valid=lab.packet(A,2)
            assert send(valid)=="APPLIED"
            assert send(valid)=="APPLIED"
            assert send(lab.initial[0])=="HOLD"
            time.sleep(0.005)
            assert send(lab.packet(A,2))=="HOLD"
            assert send(lab.packet(B,1,revoke=True,issued=now_ms()-2000,ttl=100))=="APPLIED"
            assert rows(c).keys()==rows(c2).keys()=={a}
            assert [h["data"]["source_id"] for h in c.post("/api/state")["hints"]]==[a]
            assert send(lab.packet(B,2))=="HOLD"
            assert c.inspect(original[b])==[{"status":"HOLD"}]*2
        good=main.read_bytes()
        witness_bytes=witness.read_bytes()
        main.write_bytes(before)
        assert rows(c)=={} and c.post("/api/state")=={"status":"HOLD","hints":[]}
        main.write_bytes(good)
        assert rows(c).keys()=={a}
        witness.rename(lab.guard/"held")
        assert rows(c)=={} and not witness.exists()
        (lab.guard/"held").rename(witness)
        witness.write_bytes(b"bad")
        assert rows(c)=={}
        witness.write_bytes(witness_bytes)
        assert rows(c).keys()=={a}
        assert lab.raw["operator"].encode() not in main.read_bytes()
        for key in (lab.supervisor,lab.operator):
            secret=key.private_bytes_raw()
            for path in (main,witness,lab.path):
                assert all(x not in path.read_bytes() for x in (secret,secret.hex().encode()))
    rejected(lambda:lab.request("7"*64,create=True))
    original_root=lab.db
    lab.db=lab.tmp/"fresh"
    lab.db.mkdir(mode=0o700)
    rejected(lambda:lab.request("5"*64,create=True))
    rejected(lambda:lab.request("6"*64))
    lab.db=original_root
    startup_error(lab,change_packet=lambda t:t["sources"][A].update(mapper="f"*64))
    startup_error(lab,change_packet=lambda t:t["ticket"]["data"].update(challenge="c"*64))
    startup_error(lab,change_packet=lambda t:t.update(enrollment=lab.raw["active"]))
    startup_error(lab,change_cmd=lambda cmd:cmd.__setitem__(cmd.index("--profile")+1,"a-only"))
    lab.path.rename(lab.private/"held")
    rejected(lambda:lab.request("e"*64))
    rejected(lambda:lab.request("e"*64,create=True))
    assert not lab.path.exists()
    return dict(a_only_has_no_B=True,dual_and_single_share_A=True,
                valid_renewal_idempotent=True,stale_or_conflicting_denied=True,dual_timestamps=True,
                v2_fallback=False,untrusted_mapper_boot_ticket_legacy_profile_refused=4,
                late_revoke_blocks_without_hint=True,local_rollback_and_missing_or_bad_anchor_hold=True,
                new_root_cannot_recreate=True,missing_register_no_repair=True,no_key_in_databases=True)


def two_dual(lab):
    a,b=lab.refs[A],lab.refs[B]
    with lab.serve(create=True) as (url,send,p),lab.serve(who=1) as (url2,send2,p2):
        c,d=Client(url),Client(url2)
        assert rows(d)=={}
        assert send2(lab.packet(A,1,who=1))=="APPLIED"
        assert send2(lab.packet(B,1,who=1))=="APPLIED"
        first,second=rows(c),rows(d)
        assert first.keys()==second.keys()=={a,b}
        check(c,first[b],[128,128])
        check(d,second[b],[128,128])
        assert send2(lab.packet(B,2,who=1))=="APPLIED"
        assert send(lab.packet(A,2))=="APPLIED"
        sync=Barrier(2)
        def do(fn,packet):
            sync.wait(timeout=8)
            return fn(packet)
        with ThreadPoolExecutor(max_workers=2) as pool:
            left=pool.submit(do,send,lab.packet(B,1,revoke=True))
            right=pool.submit(do,send2,lab.packet(B,3,who=1))
            one,two=left.result(timeout=8),right.result(timeout=8)
        assert one=="APPLIED" and two in ("APPLIED","HOLD")
        assert rows(c).keys()==rows(d).keys()=={a}
        assert c.inspect(first[b])==d.inspect(second[b])==[{"status":"HOLD"}]*2
        assert send2(lab.packet(B,4,who=1))=="HOLD"
        assert send(lab.packet(B,2))=="HOLD"
        assert [h["data"]["source_id"] for h in d.post("/api/state")["hints"]]==[a]
        assert any(h["data"]["status"]=="REVOKED" for h in c.post("/api/state")["hints"])
        check(c,first[a],[63])
        check(d,second[a],[63])
    with lab.serve(who=1) as (url,send,p):
        d=Client(url)
        assert rows(d).keys()=={a} and send(lab.packet(B,3,who=1))=="HOLD"
    return dict(two_dual_A_B_read_then_B_globally_closed=True,
                concurrent_B_renewal_response=two,
                withdrawal_result=one,second_viewer_gets_no_false_proof=True,
                other_A_untouched=True,after_restart=True)


def main():
    opts=args()
    raw=bundle_for(opts.stage,opts.baseline,opts.public_a)
    results={}
    for suite in (first_entry,roles,two_dual):
        with TemporaryDirectory() as tmp:
            lab=Lab(Path(tmp),raw,opts.stage,opts.baseline,ui=opts.ui,
                    second="dual" if suite is two_dual else "a-only")
            if suite is first_entry:
                results["clock_simulation_only"]=check_clock(lab)
            results[suite.__name__]=suite(lab)
            print("DONE",suite.__name__,file=sys.stderr,flush=True)
    print(json.dumps(results))


if __name__=="__main__":
    if not __debug__:raise SystemExit("assertions required")
    main()
