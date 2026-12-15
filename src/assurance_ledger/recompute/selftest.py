"""Synthetic self-test through the CLI with independently constructed examples, not field data."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode()


def signless(obj):
    for name in ("history","source"):
        obj[name+"_digest"]=sha256(dump(obj[name])).hexdigest()
    return obj


def research():
    c = dict(issuer="SYN_A",filing_year=2020,basis="GROUP",table="INCOME_STATEMENT",
             metric="OPERATING_REVENUE",period=2020,currency="CNY")
    s = dict(change="VERIFIED_CORRECTION",coordinate=c,anchor_sha256="1"*64,prior_page=7,
             corrected_sha256="2"*64,corrected_page=8,notice_sha256="3"*64,notice_page=1,
             old_amount_minor=210,new_amount_minor=201)
    def basis(name,threshold,**edits):
        return dict(decision_id=name,author_ref="author",as_of="2021-05-10",
                    prior=dict(amount_minor=210,passed=True),
                    rule=dict(kind="GTE",threshold_minor=threshold,coordinate={**c,**edits}))
    return signless(dict(event_id="R",revision=9,scenario="research",source=s,
                    history=[basis("r1",202),basis("r2",201),basis("r3",202,metric="TOTAL_OPERATING_REVENUE"),
                             basis("r4",202,period=2019),basis("r5",202,basis="PARENT"),basis("r6",201,issuer="SYN_B")],
                    assignment={"r1":"owner_1"}))


def line(key,day,amount):
    return dict(payment_id=key,paid_at="2026-04-"+day,amount_minor=amount)


def settlement():
    start = [line("p","05",50),line("s","10",50)]
    s = dict(contract_id="a",currency="CNY",change="REPLACE_COVERAGE",from_date="2026-04-01",
             to_date="2026-04-30",old_rows=start,new_rows=[*reversed(start),start[0],line("t","15",1)])
    def decision(key,cutoff,contract):
        return dict(decision_id=key,author_ref="test",as_of="2026-04-"+cutoff,
                    prior=dict(amount_minor=200,passed=True),rule=dict(kind="DRAFT_LTE_CAP",
                       contract_id=contract,assessed_minor=310,retention_minor=10,draft_minor=200))
    return signless(dict(event_id="S",revision=10,scenario="settlement",source=s,
                    history=[decision("s1","15","a"),decision("s2","14","a"),decision("s3","16","b")],
                    assignment={"s1":"owner_2"}))


def main(root):
    adapter = Path(__file__).resolve().with_name("adapter.py")
    passed = []
    def ok(flag,label):
        if not flag:
            raise AssertionError(label)
        passed.append(label)
    def do(e, db="test", reject=False):
        p = subprocess.run([sys.executable,"-B",adapter,root/db], input=e if type(e) is bytes else dump(e),
                           capture_output=True,timeout=12)
        if reject:
            return p.returncode!=0 and not p.stdout and "待人工补核" in p.stderr.decode()
        if p.returncode or p.stderr:
            raise AssertionError(p.stderr.decode())
        return json.loads(p.stdout)
    def ro(db):
        return sqlite3.connect((root/db).as_uri()+"?mode=ro",uri=True)
    R = research()
    S = settlement()
    a=do(R)
    ok([(i["decision_id"],i["impact_kind"],i["new_amount_minor"],i["owner_ref"]) for i in a["affected"]]==
       [("r1","OUTCOME_CHANGED",201,"owner_1"),("r2","SUPPORT_CHANGED",201,"unassigned")],
       "exact coordinates, equal threshold, no inferred owner")
    ok(a==do(R),"second process idempotent")
    b=do(S)
    ok([(i["decision_id"],i["new_amount_minor"],i["impact_kind"]) for i in b["affected"]]==
       [("s1",199,"OUTCOME_CHANGED")],"closed cutoff, same amount different payments, exact duplicate, other contract")
    with ro("test") as db:
        history = [json.loads(r[0]) for r in db.execute("SELECT history_json FROM decision_history WHERE event_id='R' ORDER BY ordinal")]
        ok(history==R["history"] and len(list(db.execute("SELECT * FROM review_queue")))==3,"physical history and queue")
    e=deepcopy(R)
    e["source"]["new_amount_minor"]=210
    ok([i["impact_kind"] for i in do(signless(e),"same")["affected"]]==["SUPPORT_CHANGED"]*2,
       "same content, explicitly replaced evidence")
    e["source"].update(corrected_sha256="1"*64,corrected_page=7)
    ok(not do(signless(e),"nochange")["affected"],"same anchor and same content")
    e=deepcopy(S)
    e["source"]["new_rows"] = list(reversed(e["source"]["old_rows"]))*2
    ok(not do(signless(e),"equal")["affected"],"permutation and repeat are not replacement impact")
    e["source"]["new_rows"]=[line("a","05",30),line("b","05",20),line("s","10",50)]
    ok([i["impact_kind"] for i in do(signless(e),"parts")["affected"]]==["SUPPORT_CHANGED"]*2,
       "split payment IDs, total unchanged")
    e["source"]["new_rows"]=[line("p","05",48),line("s","10",52)]
    ok([i["impact_kind"] for i in do(signless(e),"offset")["affected"]]==["SUPPORT_CHANGED"]*2,
       "offsetting payment changes")
    for fixture,label,remove,missing in ((R,"ANCHOR_WITHDRAWN","corrected_sha256 corrected_page notice_sha256 notice_page new_amount_minor","VALID_CELL_ATTESTATION"),
                                     (S,"COVERAGE_WITHDRAWN","new_rows","FULL_PERIOD_LEDGER")):
        e=deepcopy(fixture)
        e["source"]["change"]=label
        for name in remove.split():
            del e["source"][name]
        found=do(signless(e),label)["affected"]
        ok(len(found)==2 and all(i["new_amount_minor"] is None and i["minimal_missing"]==[missing]
             and i["impact_kind"]=="REVIEW_REQUIRED" for i in found), "explicit withdrawal: "+label)
    for label,change in (
        ("duplicate ID conflict",lambda e:e["source"]["new_rows"].append(line("p","06",50))),
        ("currency",lambda e:e["source"].update(currency="USD")),
        ("incomplete coverage",lambda e:e["source"].update(to_date="2026-04-12")),
        ("boolean amount",lambda e:e["source"]["new_rows"][0].update(amount_minor=True)),
        ("unknown field",lambda e:e.update(permit_payment=True)),
        ("ambiguous owner",lambda e:e["assignment"].update(unrelated="someone")),
        ("contradictory history",lambda e:e["history"][0]["prior"].update(amount_minor=230)),
        ("unknown rule",lambda e:e["history"][0]["rule"].update(kind="GTE")),
        ("duplicate prior decision",lambda e:e["history"].append(e["history"][0]))):
        e=deepcopy(S)
        change(e)
        ok(do(signless(e),"invalid",True) and not (root/"invalid").exists(),label)
    ok(do(dict(R,source_digest="9"*64),reject=True),"source digest")
    ok(do(dict(R,history_digest="8"*64),reject=True),"history digest")
    ok(do(dict(R,revision=8),reject=True) and do(dict(R,revision=10),reject=True),"no implicit version chain")
    ok(do(dict(R,assignment={}),reject=True) and do(R)==a,"no overwrite on role conflict")
    ok(do(b'{"revision":9,'+dump(R)[1:],reject=True),"duplicate JSON key")
    with ThreadPoolExecutor(max_workers=4) as pool:
        got=list(pool.map(lambda _:do(S,"race"),range(4)))
    with ro("race") as db:
        ok(got==[b]*4 and db.execute("SELECT count(*) FROM review_queue").fetchone()==(1,),"four local retries converge")
    with sqlite3.connect(root/"race") as db:
        try:
            db.execute("DELETE FROM decision_history")
        except sqlite3.IntegrityError:
            ok(True,"SQL refuses in-place deletion")
        else:
            raise AssertionError("immutability")
    # Test-only forced failure before commit, through the same process entry point.
    fail = """import adapter,sys
def fail(c,e,r):
    original(c,e,r)
    raise adapter.Pending('测试事务取消')
original=adapter.write_or_replay
adapter.write_or_replay=fail
sys.exit(adapter.main())
"""
    p = subprocess.run([sys.executable,"-B","-c",fail,root/"test"],cwd=adapter.parent,
                       input=dump(dict(R,event_id="X")),capture_output=True,timeout=10)
    with ro("test") as db:
        ok(p.returncode==2 and not p.stdout and all(db.execute("SELECT count(*) FROM "+t+" WHERE event_id='X'").fetchone()==(0,)
           for t in ("event_archive","review_queue","decision_history")),"injected rollback leaves no partial result")
    print(json.dumps(dict(synthetic_only=True,passed=len(passed),checks=passed),indent=2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as name:
        main(Path(name))
