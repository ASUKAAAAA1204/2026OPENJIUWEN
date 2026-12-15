"""A narrow offline comparison of a frozen 688439 FY2024 correction; does not issue approvals."""
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import dataclass
import json
import re
import secrets

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from assurance_ledger.ledger.canonical import parse_json
from typing import Annotated,Literal
from pydantic import Field
import finance_proof as f


ORIGINAL="231fc7bc49a03946ab42f423ec351a7042f70020fdd6c633f20eb1348134ac97"
CORRECTED="1460ba547b2703743f55c5043d30a74f8d13b0fb7185cd9510ad8f4191117491"
NOTICE="e501beae3d19672b40c765a9430e5f819658fd7be345a6a3d09b3a909ee83ee1"
POLICY="CN_DISCLOSED_PRIOR_PERIOD_ACCOUNTING_ERROR_CNY_GROUP"
SUBJECT="CN_688439"
SOURCE="LOCAL_688439_STRUCTURED_MAPPING"
METRICS=("TOTAL_OPERATING_REVENUE","OPERATING_REVENUE")
WINDOW_KEYS={(y,m) for y in (2023,2024) for m in METRICS}
PURPOSE="LOCAL_REVIEW_TRIGGER_ONLY"
PinSet=Annotated[list[f.Hash],Field(min_length=4,max_length=4)]
Code=Literal["OPERATING_REVENUE","TOTAL_OPERATING_REVENUE"]


class Change(f.Strict):
    metric: Code
    row_index: f.Index
    old_minor: f.Int
    adjustment_minor: f.Int
    corrected_minor: f.Int


class Notice(f.Strict):
    entity: Literal[SUBJECT]
    file: Literal[NOTICE]
    original_file: Literal[ORIGINAL]
    revised_file: Literal[CORRECTED]
    year: f.Year
    page: f.Index
    period: Literal["FY"]
    basis: Literal["CONSOLIDATED"]
    currency: Literal["CNY"]
    source_unit: Literal["YUAN_2_DECIMALS"]
    disclosure_kind: Literal[POLICY]
    rows: Annotated[list[Change],Field(min_length=2,max_length=2)]


class SignedNotice(f.Strict):
    data: Notice
    signature: str


class Scope(f.Strict):
    entity: Literal[SUBJECT]
    mode: Literal[PURPOSE]
    policy: Literal[POLICY]
    original_cells: PinSet
    corrected_cells: PinSet
    notice_pin: f.Hash


class SignedScope(f.Strict):
    data: Scope
    signature: str


@dataclass(frozen=True)
class TrustedBridge:
    mapper: Ed25519PublicKey
    notice: Ed25519PublicKey
    scope: Ed25519PublicKey
    scope_pin: str


def cell_key(r):
    return r.year,r.metric


def inventory(rows,version,pins,mapper):
    f.require(isinstance(rows,list) and len(rows)==4 and len(set(pins))==4,"COVERAGE_UNKNOWN")
    result={}
    selected=set(pins)
    scans={ORIGINAL:"FY2024_ORIGINAL_CNINFO",CORRECTED:"FY2024_CORRECTED_CNINFO"}
    for raw in rows:
        item=f.SignedCell.model_validate(raw)
        f.verify(mapper,"original-cell",item)
        c=item.data
        r=c.locator
        val=f.normalize_money(c)
        address=cell_key(r)
        f.require(address in WINDOW_KEYS and address not in result,"DUPLICATE_OR_FOREIGN_CELL")
        n=1+METRICS.index(r.metric)
        table, row=f.CATALOG[r.metric]
        col=1 if r.year==2024 else 2
        f.require((r.entity,r.source,r.publishing_channel,r.filing_year,r.period,r.basis,r.currency,
                  r.reporting_unit_multiplier,r.source_decimals,r.document_sha256,r.release,r.page,
                  r.table,r.row,r.row_index,r.column,r.column_index)==
                  (SUBJECT,SOURCE,"CNINFO",2024,"FY","CONSOLIDATED","CNY",1,2,version,scans[version],128,
                  table,row,n,"CURRENT_REPORTED" if col==1 else "COMPARATIVE_REPORTED",col),"COORDINATE")
        key=f.sha(c.model_dump())
        f.require(key in selected,"UNPINNED_CELL")
        selected.remove(key)
        result[address]=(key,val)
    f.require(not selected and set(result)==WINDOW_KEYS,"COVERAGE_UNKNOWN")
    return result


def assess(wire,trust):
    """Read only the declared fully pinned 2x2 comparison group, not a full issuer report."""
    f.require(isinstance(wire,dict) and set(wire)=={"scope","original","corrected","notice"},"SCHEMA")
    f.require(len({k.public_bytes_raw() for k in (trust.mapper,trust.notice,trust.scope)})==3,"SIGNER_ROLES")
    scoped=SignedScope.model_validate(wire["scope"])
    f.require(f.sha(scoped.model_dump())==trust.scope_pin,"SCOPE_PIN")
    f.verify(trust.scope,"restatement-scope-v1",scoped)
    pin=scoped.data
    notice=SignedNotice.model_validate(wire["notice"])
    f.require(f.sha(notice.model_dump())==pin.notice_pin,"NOTICE_PIN")
    f.verify(trust.notice,"restatement-notice-v1",notice)
    f.require((notice.data.year,notice.data.page)==(2024,2),"NOTICE_COORDINATE")
    old=inventory(wire["original"],ORIGINAL,pin.original_cells,trust.mapper)
    new=inventory(wire["corrected"],CORRECTED,pin.corrected_cells,trust.mapper)
    stamped={}
    for item in notice.data.rows:
        f.require(item.row_index==1+METRICS.index(item.metric) and item.metric not in stamped,
                  "DUPLICATE_NOTICE_ROW")
        stamped[item.metric]=item
    f.require(set(stamped)==set(METRICS),"COVERAGE_UNKNOWN")
    out=[]
    for year,name in sorted(WINDOW_KEYS):
        before,amount=old[year,name]
        after,revised=new[year,name]
        if year==2024:
            row=stamped[name]
            f.require(amount!=revised and amount+row.adjustment_minor==revised and
                      (amount,revised)==(row.old_minor,row.corrected_minor),"NOTICE_MISMATCH")
            status="REVIEW_WITH_NEW_APPROVAL"
        else:
            f.require(amount==revised,"UNEXPLAINED_COMPARATIVE_CHANGE")
            status="VALUE_MATCH_NO_NEW_APPROVAL"
        out.append(dict(metric=name,year=year,original_pin=before,corrected_pin=after,
                        original_minor=amount,corrected_minor=revised,disposition=status))
    return out


def report_anchors(proof,checkpoint,trust,folder):
    """Original d379+finance V2 cold validator, plus the public-metadata limit of this wrapper."""
    f.require(proof.stat().st_size<=512*1024 and checkpoint.stat().st_size<=8192,"PROOF_SIZE")
    wire=proof.read_bytes()
    signed=checkpoint.read_bytes()
    f.require(len(wire)<=512*1024 and len(signed)<=8192,"PROOF_SIZE")
    # Both nested V2 verification and this wrapper parse the same process-owned local bytes.
    with TemporaryDirectory(prefix="restatement-cold-isolated-") as d:
        copied=Path(d)/"proof"; meta=Path(d)/"checkpoint"
        copied.write_bytes(wire); meta.write_bytes(signed)
        result=f.read_proof(copied,meta,trust,folder)
    f.require(result.get("status")=="PASS","PROOF_REJECTED")
    rows=[parse_json(line) for line in wire.decode("utf8").splitlines()]
    f.require(re.fullmatch(r"[a-f0-9]{32}",rows[0]["run_id"]) is not None,"RUN_ID_FORMAT")
    app=f.SignedApproval.model_validate(rows[2]["body"]["approval"]).data
    projections={}
    for c in app.claims:
        f.require(c.kind=="POINT" and c.source==SOURCE and c.entity==SUBJECT and c.period=="FY"
                  and c.basis=="CONSOLIDATED" and c.currency=="CNY","APPROVAL_COMPARABILITY")
        projections[c.year,c.metric]=(c.cell_pins[0],c.claimed_minor)
    return projections


def verify_local(folder,bridge,authority,old_trust,new_trust):
    f.require(old_trust.expected_approval!=new_trust.expected_approval and old_trust.recipient==new_trust.recipient,
              "CURRENT_APPROVAL_REQUIRED")
    signers=(old_trust,new_trust)
    gatekeys={k.public_bytes_raw() for s in signers for k in (s.approver,s.status_key,s.export_key)}
    f.require(not {authority.scope.public_bytes_raw(),authority.notice.public_bytes_raw(),
                   authority.mapper.public_bytes_raw()}&gatekeys,"SIGNER_ROLES")
    f.require(all(s.publisher_keys.get(SOURCE) and s.publisher_keys[SOURCE].public_bytes_raw()
                  ==authority.mapper.public_bytes_raw() for s in signers),"SOURCE_REGISTRY")
    affected=assess(bridge,authority)
    expected_old={(r["year"],r["metric"]):(r["original_pin"],r["original_minor"]) for r in affected}
    expected_new={(r["year"],r["metric"]):(r["corrected_pin"],r["corrected_minor"])
                  for r in affected if r["disposition"]=="REVIEW_WITH_NEW_APPROVAL"}
    stages=[]
    for mode,t,expected in [("original",old_trust,expected_old),("corrected",new_trust,expected_new)]:
        found=report_anchors(folder/f"{mode}.jsonl",folder/f"{mode}.checkpoint",t,folder)
        f.require(found==expected,"APPROVAL_COVERAGE")
        stages.append({"stage":mode,"claims":len(found),"verified":True,"gate":"ASK"})
    return {"status":"PASS","mode":PURPOSE,"verified_stages":stages,
            "impact":[{k:r[k] for k in ("metric","year","disposition")} for r in affected],
            "old_is_not_current":True,"actual_external_calls":0}


def write_audit(path,checkpoint,signer,result):
    f.export(path,checkpoint,signer=signer,result=result,run_id=secrets.token_hex(16))


def safe_local(path,limit=256*1024):
    f.require(path.stat().st_size<=limit,"INPUT_LIMIT")
    return parse_json(path.read_text(encoding="utf8"))


def parse_trust(data):
    f.require(set(data)=={"mapping_pub","notice_pub","scope_pub","scope_pin","original","corrected"},"TRUST_SCHEMA")
    pub=lambda raw:Ed25519PublicKey.from_public_bytes(bytes.fromhex(raw))
    mapper=pub(data["mapping_pub"])
    authority=TrustedBridge(mapper,pub(data["notice_pub"]),pub(data["scope_pub"]),data["scope_pin"])
    def part(name):
        cfg=data[name]
        f.require(set(cfg)=={"approver_pub","state_pub","audit_pub","approved","state","recipient"},"TRUST_SCHEMA")
        return f.Trust({SOURCE:mapper},pub(cfg["approver_pub"]),pub(cfg["state_pub"]),pub(cfg["audit_pub"]),
                       cfg["approved"],cfg["state"],cfg["recipient"])
    return authority,part("original"),part("corrected")


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--folder",required=True,type=Path)
    p.add_argument("--trusted-pins",required=True,type=Path)
    args=p.parse_args()
    try:
        fkeys=parse_trust(safe_local(args.trusted_pins,32*1024))
        wire=safe_local(args.folder/"bridge.json")
        result=verify_local(args.folder,wire,*fkeys)
    except (f.Closed,ValueError,KeyError,TypeError,OSError,AttributeError,RecursionError,OverflowError):
        print('{"status":"HOLD","proof":null,"actual_external_calls":0}')
        return 1
    print(json.dumps(result))
    return 0


if __name__=="__main__":
    raise SystemExit(main())

