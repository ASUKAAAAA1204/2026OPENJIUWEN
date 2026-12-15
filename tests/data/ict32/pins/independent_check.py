"""Independent technical audit of exactly four public 688439 FY2024-fixture cells.

No candidate fixture generators, no finance recommendations, no outbound delivery.
Signers and approval actions are lab-only, never those of the issuer or recipients.
"""
from argparse import ArgumentParser
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from assurance_ledger.ledger.canonical import canonical_bytes,utc_iso
import finance_proof as f
import restatement_local as r


DOCS={
 "original":("https://static.cninfo.com.cn/finalpage/2025-04-26/1223329277.PDF",
             "231fc7bc49a03946ab42f423ec351a7042f70020fdd6c633f20eb1348134ac97","FY2024_ORIGINAL_CNINFO"),
 "corrected":("https://static.cninfo.com.cn/finalpage/2026-04-30/1225266738.PDF",
              "1460ba547b2703743f55c5043d30a74f8d13b0fb7185cd9510ad8f4191117491","FY2024_CORRECTED_CNINFO"),
 "notice":("https://static.cninfo.com.cn/finalpage/2026-04-30/1225266670.PDF",
           "e501beae3d19672b40c765a9430e5f819658fd7be345a6a3d09b3a909ee83ee1",None),
}
LABEL={"TOTAL_OPERATING_REVENUE":"一、营业总收入","OPERATING_REVENUE":"其中：营业收入"}
MONEY=r"-?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}"
RECIPIENT="LAB_ONLY_RECIPIENT"
LITERAL_CANDIDATE="b01436cbc7cec3b198fd412738b281442224bd625fb47f976c31adca8a1cae09"


def h(data):return sha256(data).hexdigest()
def abs_minor(n):
    x=Decimal(n.replace(",",""))
    assert x.as_tuple().exponent==-2
    y=x*100
    assert y==y.to_integral_exact()
    return int(y)


def get_page(raw,p):
    cmd=["pdftotext","-layout","-f",str(p),"-l",str(p),"-","-"]
    return subprocess.run(cmd,input=raw,capture_output=True,check=True,timeout=20).stdout.decode("utf-8")


def extract(primary_text,label,count):
    matched=[line.strip().removeprefix(label) for line in primary_text.splitlines() if line.strip().startswith(label)]
    assert len(matched)==1
    matches=re.findall(MONEY,matched[0])
    assert len(matches)==count
    return matches


def observe(inputs):
    raw={name:(inputs/(name+".pdf")).read_bytes() for name in DOCS}
    for name,data in raw.items():
        assert h(data)==DOCS[name][1],name
    before=[]
    after=[]
    values={}
    for name,out in [("original",before),("corrected",after)]:
        p=get_page(raw[name],128)
        assert re.search(r"2024\s*年年度报告",p)
        heading=p.split("合并利润表",1)[1].split(LABEL["TOTAL_OPERATING_REVENUE"],1)[0]
        assert "2024 年 1—12 月" in heading
        assert re.search(r"单位[:：]\s*元\s*币种[:：]\s*人民币",heading)
        assert re.search(r"2024\s*年度\s+2023\s*年度",heading)
        year_block=p.split("合并利润表",1)[1].split("二、营业总成本",1)[0]
        assert year_block.find(LABEL["TOTAL_OPERATING_REVENUE"])<year_block.find(LABEL["OPERATING_REVENUE"])
        values[name]={}
        for row,(key,label) in enumerate(LABEL.items(),1):
            cells=extract(year_block,label,2)
            this,last=cells
            values[name][key]=list(map(abs_minor,cells))
            for col,(year,source_number) in enumerate(zip((2024,2023),(this,last)),1):
                loc=dict(publishing_channel="CNINFO",filing_year=2024,release=DOCS[name][2],
                         document_sha256=DOCS[name][1],page=128,table="INCOME_STATEMENT",
                         row_index=row,column_index=col,column="CURRENT_REPORTED" if col==1 else "COMPARATIVE_REPORTED",
                         source=r.SOURCE,entity=r.SUBJECT,year=year,period="FY",
                         basis="CONSOLIDATED",currency="CNY",reporting_unit_multiplier=1,source_decimals=2,
                         row=key,metric=key)
                out.append(dict(locator=loc,source_number=source_number.replace(",",""),
                                amount_minor=abs_minor(source_number),audience="APPROVAL_REQUIRED"))
    n1=get_page(raw["notice"],1)
    assert "688439" in n1 and "关于前期会计差错更正及定期报告更正的公告" in n1 and "2026-014" in n1
    n2=get_page(raw["notice"],2)
    notice_text=n2.split("2、对合并利润表的影响：2024 年度",1)[1]
    assert "单位：人民币元" in notice_text
    assert re.search(r"调整前金额\s+调整金额\s+调整后金额",notice_text)
    updates=[]
    for row,(key,label) in enumerate(LABEL.items(),1):
        # Fourth 2dp number is the rate, which is not used as a monetary field.
        old,delta,post,_rate=map(abs_minor,extract(notice_text,label,4))
        assert old+delta==post
        assert old==values["original"][key][0] and post==values["corrected"][key][0]
        assert values["original"][key][1]==values["corrected"][key][1]
        updates.append(dict(metric=key,row_index=row,old_minor=old,adjustment_minor=delta,corrected_minor=post))
    captures=re.findall(r"营业收入\s+("+MONEY+r")\s*万",get_page(raw["corrected"],25))
    assert len(captures)==1
    loose_minor=abs_minor(captures[0])*10000
    assert loose_minor!=values["corrected"]["OPERATING_REVENUE"][0]
    # P25 wording reflects the older rounded magnitude: ~1.063 billion, not P128 revised value.
    assert abs(loose_minor-values["original"]["OPERATING_REVENUE"][0])<=10_000
    notice=dict(entity=r.SUBJECT,file=DOCS["notice"][1],original_file=DOCS["original"][1],
                revised_file=DOCS["corrected"][1],year=2024,page=2,period="FY",
                basis="CONSOLIDATED",currency="CNY",source_unit="YUAN_2_DECIMALS",
                disclosure_kind=r.POLICY,rows=updates)
    rows={key:{"2024_fen_from":values["original"][key][0],"2024_change_fen":delta["adjustment_minor"],
               "2024_fen_to":values["corrected"][key][0],"2023_compare_fen_both":values["original"][key][1]}
          for key,delta in zip(LABEL,updates)}
    return before,after,notice,rows,loose_minor


def put(path,data):
    path.write_bytes(canonical_bytes(data))


def pub(k):return k.public_key().public_bytes_raw().hex()


class Rehearsal:
    def __init__(self,baseline,work):
        self.baseline=baseline
        self.work=work
        self.mapper,self.notice,self.scope=(Ed25519PrivateKey.generate() for _ in range(3))
        self.python=sys.executable

    def bridge(self,old_rows,new_rows,notice):
        notice=f.sign(self.notice,"restatement-notice-v1",notice)
        scope=f.sign(self.scope,"restatement-scope-v1",dict(entity=r.SUBJECT,mode=r.PURPOSE,policy=r.POLICY,
             original_cells=[f.sha(c) for c in old_rows],corrected_cells=[f.sha(c) for c in new_rows],
             notice_pin=f.sha(notice)))
        return dict(notice=notice,scope=scope,
           original=[f.sign(self.mapper,"original-cell",c) for c in old_rows],
           corrected=[f.sign(self.mapper,"original-cell",c) for c in new_rows])

    def phase(self,folder,stem,cells,*,recipient=RECIPIENT):
        approver,status,export=(Ed25519PrivateKey.generate() for _ in range(3))
        now=datetime.now(timezone.utc)
        claims=[]
        releases={}
        for c in cells:
            l=c["locator"]
            view={k:l[k] for k in ("metric","source","entity","year","period","basis","currency")}
            claims.append(dict(**view,kind="POINT",claimed_minor=c["amount_minor"],claimed_bps=None,
                               cell_pins=[f.sha(c)],selections=[{k:l[k] for k in f.Selection.model_fields}]))
            p={k:l[k] for k in f.CurrentRelease.model_fields}
            releases[canonical_bytes(p)]=p
        if len(cells)==0:
            raise ValueError("Lab fixture requires a scoped claim.")
        a=f.sign(approver,"approval",dict(approval_id=("AUDIT_"+stem.upper())[:40],recipient=recipient,
                 mode="LOCAL_SIMULATION_ONLY",policy_hash=f.POLICY.content_hash,claims=claims,
                 issued_at=utc_iso(now-timedelta(seconds=1)),expires_at=utc_iso(now+timedelta(minutes=3))))
        s=f.sign(status,"authorization-state",dict(approval_pin=f.sha(a),recipient=recipient,
                 mode="LOCAL_SIMULATION_ONLY",status="ACTIVE",checked_at=utc_iso(now),releases=list(releases.values())))
        trust=f.Trust({r.SOURCE:self.mapper.public_key()},approver.public_key(),status.public_key(),export.public_key(),
                      f.sha(a),f.sha(s),recipient)
        loaded=[]
        def supply():
            loaded.append(True)
            return [f.sign(self.mapper,"original-cell",c) for c in cells]
        proof=f.simulate(trust=trust,approval=a,state=s,load_cells=supply,workspace=folder,spent=set())
        assert proof["decision"]=="SIMULATED_ONLY" and len(loaded)==1
        for record in proof["proof"]:
            if record["type"]=="GATE_ONLY_ASK": assert record["decision"]["actual_external_calls"]==0
        r.write_audit(folder/(stem+".jsonl"),folder/(stem+".checkpoint"),export,proof)
        pin=dict(approver_pub=pub(approver),state_pub=pub(status),audit_pub=pub(export),
                 approved=f.sha(a),state=f.sha(s),recipient=recipient)
        return pin,export

    def context(self,folder,b,old_pin,new_pin):
        put(folder/"bridge.json",b)
        put(folder/"independent-trust.json",dict(mapping_pub=pub(self.mapper),notice_pub=pub(self.notice),
             scope_pub=pub(self.scope),scope_pin=f.sha(b["scope"]),original=old_pin,corrected=new_pin))

    def cold(self,folder,result):
        cmd=[self.python,"-B",r.__file__,"--folder",str(folder),"--trusted-pins",
             str(folder/"independent-trust.json")]
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=25)
        got=json.loads(p.stdout)
        assert p.returncode==int(result=="HOLD") and got["status"]==result and not p.stderr,(p.returncode,p.stderr)
        assert got["actual_external_calls"]==0
        if result=="HOLD":
            assert got=={"status":"HOLD","proof":None,"actual_external_calls":0}
        return got

    def stock_verify(self,folder,name,key):
        pubfile=folder/("stock-"+name+".pub")
        pubfile.write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
        cmd=[self.python,"-B",str(self.baseline/"scripts/verify_export.py"),"--jsonl",str(folder/(name+".jsonl")),
             "--checkpoint",str(folder/(name+".checkpoint")),"--public-key",str(pubfile)]
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=25)
        parsed=json.loads(p.stdout)
        assert p.returncode==0 and parsed["status"]=="PASS" and parsed["event_count"]==4
        return {"status":"PASS","event_count":4}


def audit(original,corrected,notice,baseline,folder):
    a=Rehearsal(baseline,folder)
    core=lambda d:(d/"original.jsonl").read_bytes()
    yes=folder/"yes"
    yes.mkdir()
    b=a.bridge(original,corrected,notice)
    selected=[c for c in corrected if c["locator"]["year"]==2024]
    oldpin,origin_key=a.phase(yes,"original",original)
    pinned_old=h(core(yes))
    newpin,changed_key=a.phase(yes,"corrected",selected)
    a.context(yes,b,oldpin,newpin)
    assert original[0]["amount_minor"]==original[2]["amount_minor"]
    assert corrected[0]["amount_minor"]==corrected[2]["amount_minor"]
    stock={mode:a.stock_verify(yes,mode,key)
           for mode,key in (("original",origin_key),("corrected",changed_key))}
    passed=a.cold(yes,"PASS")
    assert h(core(yes))==pinned_old
    should={(2024,key):"REVIEW_WITH_NEW_APPROVAL" for key in LABEL}
    should.update({(2023,key):"VALUE_MATCH_NO_NEW_APPROVAL" for key in LABEL})
    assert {(v["year"],v["metric"]):v["disposition"] for v in passed["impact"]}==should
    assert passed["old_is_not_current"] and [e["claims"] for e in passed["verified_stages"]]==[4,2]
    names=("original.jsonl","original.checkpoint","corrected.jsonl","corrected.checkpoint")
    def copy(case,*,keep=names):
        p=folder/case
        p.mkdir()
        for name in keep: shutil.copyfile(yes/name,p/name)
        return p
    negative={}
    def report(case,bridge=b,old=oldpin,new=newpin,*,keep=names):
        d=copy(case,keep=keep)
        a.context(d,bridge,old,new)
        negative[case]=a.cold(d,"HOLD")["status"]
        return d
    missing=deepcopy(b)
    del missing["notice"]
    report("missing_announcement",missing)
    missing=deepcopy(b)
    missing["corrected"].pop()
    report("missing_corrected_revenue_cell",missing)
    report("missing_corrected_signed_proof",keep=names[:2])

    false_delta=deepcopy(notice)
    false_delta["rows"][0]["adjustment_minor"]+=1
    report("new_signed_but_wrong_adjustment",a.bridge(original,corrected,false_delta))

    bad_page=deepcopy(corrected)
    bad_page[2]["locator"]["page"]=25
    old_rounded=old_rounded_citation
    bad_page[2]["source_number"]=f"{old_rounded//100}.{old_rounded%100:02d}"
    bad_page[2]["amount_minor"]=old_rounded
    report("new_signed_narrative_instead_of_accounting_table",a.bridge(original,bad_page,notice))

    confused=deepcopy(corrected)
    confused[2]["locator"]["metric"]="TOTAL_OPERATING_REVENUE"
    confused[2]["locator"]["row"]="TOTAL_OPERATING_REVENUE"
    report("same_number_wrong_financial_line",a.bridge(original,confused,notice))

    wrong_year=deepcopy(corrected)
    wrong_year[2]["locator"]["filing_year"]=2026
    report("calendar_publication_year_is_not_filing_year",a.bridge(original,wrong_year,notice))

    foreign=copy("valid_independent_but_other_recipient",keep=names[:2])
    outside,outside_export=a.phase(foreign,"corrected",selected,recipient="OTHER_LAB_RECIPIENT")
    a.context(foreign,b,oldpin,outside)
    stock["recipient_swap_candidate"]=a.stock_verify(foreign,"corrected",outside_export)
    negative["valid_independent_but_other_recipient"]=a.cold(foreign,"HOLD")["status"]

    extra=copy("current_proof_cannot_cover_no_impact_claims",keep=names[:2])
    oversized,overkey=a.phase(extra,"corrected",corrected)
    stock["all_four_current_candidate"]=a.stock_verify(extra,"corrected",overkey)
    a.context(extra,b,oldpin,oversized)
    negative["current_proof_cannot_cover_no_impact_claims"]=a.cold(extra,"HOLD")["status"]

    stale=copy("reuse_prior_approval",keep=names[:2])
    for tail in ("jsonl","checkpoint"):
        shutil.copyfile(stale/f"original.{tail}",stale/f"corrected.{tail}")
    a.context(stale,b,oldpin,oldpin)
    negative["reuse_prior_approval"]=a.cold(stale,"HOLD")["status"]

    trial=copy("independently_signed_different_scope_pin")
    a.context(trial,b,oldpin,newpin)
    anchors=trial/"independent-trust.json"
    knobs=json.loads(anchors.read_bytes())
    knobs["scope_pin"]="0"*64
    put(anchors,knobs)
    negative["independently_signed_different_scope_pin"]=a.cold(trial,"HOLD")["status"]
    assert len(negative)==11
    return dict(confirmed=passed,stock_cli=stock,hold_controls=negative,history_digest_preserved=True)


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--public",type=Path,required=True)
    parser.add_argument("--d379",type=Path,required=True)
    parser.add_argument("--receipt",type=Path,required=True)
    args=parser.parse_args()
    assert h(Path(r.__file__).read_bytes())==LITERAL_CANDIDATE
    exact=Path(r.__file__).parent/"D379-LOADED.sha256"
    assert h(exact.read_bytes())=="d53e4d2bf3e88df18b525e25c9bfb6e07960cce672a7c3eb889a6a7646873605"
    for line in exact.read_text().splitlines():
        check,name=line.split("  ")
        assert h((args.d379/name).read_bytes())==check
    global old_rounded_citation
    original,corrected,notice,observations,old_rounded_citation=observe(args.public)
    with TemporaryDirectory(prefix="independent-688439-rehearsal-") as d:
        result=audit(original,corrected,notice,args.d379.resolve(),Path(d))
    overview=dict(underlying_public_annual_reports="both FY2024; published 2025 and 2026 respectively",
                  official_original_bytes_verified=3,p25_rounded_narrative_minor=old_rounded_citation,
                  source_documents={k:dict(url=v[0],sha256=v[1]) for k,v in DOCS.items()},
                  row_values=observations,scope_is_only_four_cells=True,synthetic_authorities_not_issuer=True,
                  no_actual_approval_issued=True,agentarts_deployed=False,actual_external_calls=0,
                  toolkit_num="d379",**result)
    with args.receipt.open("x",encoding="utf8") as out:
        out.write(json.dumps(overview,indent=2,ensure_ascii=False)+"\n")
    print("PASS:",len(result["hold_controls"]),"independent combined HOLDs;",len(result["stock_cli"]),
          "d379 signature PASS; one true combined PASS, only 2 cells require fresh approval.")


if __name__=="__main__":
    main()
