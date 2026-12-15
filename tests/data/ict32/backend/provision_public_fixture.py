"""Read-only two-source admission rehearsal. Does not call release, approval or owner workflows."""
from dataclasses import dataclass
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from types import MappingProxyType
from typing import Literal
from uuid import uuid4
from zipfile import ZipFile
import asyncio
import json
import secrets
import time
import re
import subprocess
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE,WORK,COMPARE,AUDIT,MOUTAI=(Path(s).resolve() for s in sys.argv[1:])
PINS={
    "exact_workbench_input":"4911973cfa1f34e1897eb78786452b59535d685a7aafad7af308f25a1e121687",
    "restatement_candidate":"03bb428e115aef145892d367287f7b5ab0421b6296b3867d764b7022122ef4ef",
    "public_independent_assessment":"76ce07913691f5bfe7e151bd9b5c1339085368c25ba955e907105dc113d21a34",
    "moutai_public_original":"2125ff97a452ea79b0d784e2432f7d224b6aecc330b644b593477d69e22f4ed1",
}
def sha(x): return sha256(x).hexdigest()

def one(directory,key):
    path,=list(directory.glob("*.zip"))
    wire=path.read_bytes()
    assert len(wire)<=128*1024 and sha(wire)==PINS[key]
    return path

with ZipFile(one(WORK,"exact_workbench_input")) as z:
    assert z.testzip() is None
    domain_wire=z.read("_core/finance_proof.py")
    for line in z.read("_core/D379-FROZEN.sha256").decode().splitlines():
        pin,path=line.split("  ")
        assert sha((BASE/path).read_bytes())==pin
with ZipFile(one(COMPARE,"restatement_candidate")) as z:
    assert z.testzip() is None
    restamp=z.read("restatement_local.py")
    assert restamp==(COMPARE/"restatement_local.py").read_bytes()
    for line in z.read("D379-LOADED.sha256").decode().splitlines():
        pin,path=line.split("  ")
        assert sha((BASE/path).read_bytes())==pin
with ZipFile(one(AUDIT,"public_independent_assessment")) as z:
    assert z.testzip() is None
    independently_observed=z.read("independent_check.py")
    audit_summary=z.read("independent-receipt.json")
    assert audit_summary==(AUDIT/"independent-receipt.json").read_bytes()
    assert independently_observed==(AUDIT/"independent_check.py").read_bytes()

def offline(event,args):
    if event in ("socket.connect","socket.getaddrinfo","socket.bind"):
        raise PermissionError("NO_NETWORK")
sys.addaudithook(offline)
import finance_proof as f
import restatement_local as r
import independent_check as independent
assert domain_wire==Path(f.__file__).read_bytes()
assert restamp==Path(r.__file__).read_bytes()
assert independently_observed==Path(independent.__file__).read_bytes()
assert version("openjiuwen")=="0.1.20.post1"
assert [version(k) for k in ("cryptography","pydantic","rfc8785")]==["50.0.2","2.14.3","0.1.4"]

from openjiuwen.core.common.logging.log_config import configure_log_config
configure_log_config({"backend":"default","level":"CRITICAL","output":["console"],
                      "interface_output":["console"],"performance_output":["console"]})
from openjiuwen.core.workflow import End,Start,Workflow,WorkflowCard,WorkflowComponent
from openjiuwen.core.session.workflow import create_workflow_session

A="LOCAL_600519_STRUCTURED_MAPPING"
B=r.SOURCE
READ="LOCAL_PUBLIC_SOURCE_READ_ONLY"
STATE_DOMAIN="two-source-preflight-admission-state-v1"
R=lambda s:"$"+"{"+s+"}"
NO_ISSUE={"can_issue":False,"can_approve":False,"actual_external_calls":0}
HELD={"status":"HOLD",**NO_ISSUE}

# Independent P63 reading. Note: physical PDF page, not display page.
def moutai_cell():
    with MOUTAI.open("rb") as stream:
        raw=stream.read(6*1024*1024+1)
    assert len(raw)<=6*1024*1024 and sha(raw)==PINS["moutai_public_original"]
    page=subprocess.run(["pdftotext","-layout","-f","63","-l","63","-","-"],
           input=raw,check=True,capture_output=True,timeout=12).stdout.decode()
    table=page.split("合并利润表",1)[1].split("二、营业总成本",1)[0]
    assert re.search("2023[ ]*年度[ ]+2022[ ]*年度",table)
    assert re.search(r"单位[:：]\s*元\s*币种[:：]\s*人民币",table)
    row=[x.strip() for x in table.splitlines() if x.strip().startswith("其中：营业收入")]
    assert len(row)==1 and re.search(r"营业收入\s+40\s+",row[0])
    v=re.findall(r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\.[0-9]{2}",row[0])
    assert len(v)==2
    amount=v[0].replace(",","")
    loc=dict(publishing_channel="CNINFO",filing_year=2023,release="FY2023_ORIGINAL_PUBLIC",
        document_sha256=PINS["moutai_public_original"],page=63,table="INCOME_STATEMENT",
        row_index=2,column_index=1,column="CURRENT_REPORTED",source=A,entity="CN_600519",
        year=2023,period="FY",basis="CONSOLIDATED",currency="CNY",reporting_unit_multiplier=1,
        source_decimals=2,row="OPERATING_REVENUE",metric="OPERATING_REVENUE")
    c=f.Cell.model_validate(dict(locator=loc,source_number=amount,amount_minor=int(amount.replace(".","")),
                                audience="APPROVAL_REQUIRED"))
    assert f.normalize_money(c)==14769360499414
    return c

def row(typed,year,metric="OPERATING_REVENUE"):
    rows=[f.Cell.model_validate(c) for c in typed if c["locator"]["year"]==year and c["locator"]["metric"]==metric]
    assert len(rows)==1
    return rows[0]

def public_evidence(mapper_b):
    old,new,notice,observed,rounded=independent.observe(AUDIT/"public")
    summary=json.loads(audit_summary)
    assert summary["official_original_bytes_verified"]==3 and summary["scope_is_only_four_cells"] is True
    assert summary["row_values"]==observed and summary["p25_rounded_narrative_minor"]==rounded
    assert summary["confirmed"]["status"]=="PASS" and len(summary["hold_controls"])==11
    # Recompute the frozen comparison logic on fresh lab metadata. These keys do
    # not belong to any issuer/reviewer and are never financial authorizations.
    lab_notice,lab_scope=Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate()
    notice_box=f.sign(lab_notice,"restatement-notice-v1",notice)
    scope_box=f.sign(lab_scope,"restatement-scope-v1",dict(entity=r.SUBJECT,mode=r.PURPOSE,policy=r.POLICY,
               original_cells=[f.sha(c) for c in old],corrected_cells=[f.sha(c) for c in new],
               notice_pin=f.sha(notice_box)))
    payload=dict(notice=notice_box,scope=scope_box,original=[f.sign(mapper_b,"original-cell",c) for c in old],
                 corrected=[f.sign(mapper_b,"original-cell",c) for c in new])
    result=r.assess(payload,r.TrustedBridge(mapper_b.public_key(),lab_notice.public_key(),
                                            lab_scope.public_key(),f.sha(scope_box)))
    assert sorted((x["year"],x["metric"],x["disposition"]) for x in result)==sorted(
        (x["year"],x["metric"],x["disposition"]) for x in summary["confirmed"]["impact"])
    return old,new

class Lookup(f.Strict):
    scope: Literal[READ]
    source: f.Token
    entity: f.Token
    year: f.Year
    metric: f.Metric
    selection: f.Selection
    period: Literal["FY"]
    basis: Literal["CONSOLIDATED"]
    currency: Literal["CNY"]

class SourceState(f.Strict):
    source: f.Token
    sequence: Literal[1,2]
    registry_scope_sha256: f.Hash
    status: Literal["ACTIVE","REVOKED"]

class SignedSourceState(f.Strict):
    data: SourceState
    signature: str

def lookup(cell):
    loc=cell.locator
    fields=loc.model_dump()
    return Lookup.model_validate(dict(scope=READ,source=loc.source,entity=loc.entity,year=loc.year,metric=loc.metric,
            selection={k:fields[k] for k in f.Selection.model_fields},
            period=loc.period,basis=loc.basis,currency=loc.currency))

@dataclass(frozen=True)
class Source:
    key: object
    pin_by_request: object
    state_pin: str

def source(key,cells):
    by_req={f.sha(lookup(c).model_dump()):f.sha(c.model_dump()) for c in cells}
    assert len(by_req)==len(cells)
    return Source(key,MappingProxyType(by_req),f.sha(by_req))

class Registry:
    def __init__(self,sources,operator,scopes):
        x=[s.key.public_bytes_raw() for s in sources.values()]
        if len(x)!=len(set(x)) or operator.public_bytes_raw() in x:
            raise ValueError("SOURCE_KEYS_NOT_DISTINCT")
        self.sources=MappingProxyType(sources.copy())
        self.operator=operator
        self.scopes=MappingProxyType({k:frozenset(v) for k,v in scopes.items()})
        self.latest={}
        self.loads=0
    def install(self,mark):
        try:
            stamped=SignedSourceState.model_validate(mark)
            f.verify(self.operator,STATE_DOMAIN,stamped)
            ticket=stamped.data
            key=ticket.source
            scope=self.sources[key]
            f.require(scope.state_pin==ticket.registry_scope_sha256,"SCOPE_PIN")
            prior=self.latest.get(key)
            f.require((prior is None and ticket.sequence==1 and ticket.status=="ACTIVE")
                      or (prior is not None and prior.sequence==1 and ticket.sequence==2
                          and ticket.status=="REVOKED"),"NON_MONOTONIC_SOURCE_STATUS")
        except (ValueError,TypeError,KeyError,f.Closed):
            return False
        self.latest[key]=ticket
        return True
    def read(self,principal,wire,loader):
        try:
            q=Lookup.model_validate(wire)
            q_pin=f.sha(q.model_dump())
            f.require(type(principal) is object and q_pin in self.scopes.get(principal,()),"READER_SCOPE")
            authority=self.sources[q.source]
            f.require(self.latest.get(q.source) and self.latest[q.source].status=="ACTIVE","SOURCE_REVOKED")
            f.require(q_pin in authority.pin_by_request,"UNADMITTED")
            self.loads+=1
            packet=f.SignedCell.model_validate(loader())
            f.verify(authority.key,"original-cell",packet)
            c=packet.data
            f.require(lookup(c)==q and authority.pin_by_request[q_pin]==f.sha(c.model_dump()),"SOURCE_AND_VERSION_COORDINATE")
            exact=f.normalize_money(c)
            l=c.locator
            return {"status":"READ_ONLY_VERIFIED","source":l.source,"entity":l.entity,"year":l.year,
                    "filing_year":l.filing_year,"release":l.release,"page":l.page,
                    "column":l.column,"metric":l.metric,"amount_minor":exact,**NO_ISSUE}
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError,f.Closed):
            return HELD.copy()

class ReadNode(WorkflowComponent):
    def __init__(self,registry,principal,loader):
        super().__init__()
        self.registry,self.principal,self.loader=registry,principal,loader
    async def invoke(self,inputs,session,context):
        return {"result":self.registry.read(self.principal,inputs["request"],self.loader)}

async def call(registry,principal,wire,loader):
    w=Workflow(WorkflowCard(id="synthetic-public-admission-"+uuid4().hex,version="0.0.1",name="Typed public read"))
    w.set_start_comp("start",Start(),inputs_schema={"request":R("request")})
    w.add_workflow_comp("read_only",ReadNode(registry,principal,loader),inputs_schema={"request":R("start.request")})
    w.set_end_comp("end",End(),inputs_schema={"result":R("read_only.result")})
    w.add_connection("start","read_only")
    w.add_connection("read_only","end")
    got=await asyncio.wait_for(w.invoke({"request":wire},create_workflow_session()),3)
    assert got.state.value=="COMPLETED"
    return got.result["output"]["result"]


def main():
    m1,m2,owner=(Ed25519PrivateKey.generate() for _ in range(3))
    ma=moutai_cell()
    original,revised=public_evidence(m2)
    now,comp=row(revised,2024),row(revised,2023)
    controls=(ma,now,comp) # exact pinned cells; no general PDF extraction sink
    raw={A:(m1,[ma]),B:(m2,[now,comp])}
    by={}
    active=[]
    close_b=None
    issued=int(time.time()*1000)
    for id,(mapper,cells) in raw.items():
        srv=source(mapper.public_key(),cells)
        opaque_id=secrets.token_hex(16)
        by[id]={"mapper":mapper.public_key().public_bytes_raw().hex(),"opaque_id":opaque_id,
                "cells":[f.sign(mapper,"original-cell",c.model_dump()) for c in cells]}
        def state(seq,status):
            registry=f.sign(owner,STATE_DOMAIN,dict(source=id,sequence=seq,status=status,registry_scope_sha256=srv.state_pin))
            hint=f.sign(owner,"two-source-ui-state-hint-v2",
                        dict(tag="LOCAL_UI_STATE_V2",source_id=opaque_id,version=seq,status=status,
                             issued_ms=issued,expires_ms=issued+120000))
            return {"registry":registry,"hint":hint}
        active.append(state(1,"ACTIVE"))
        if id==B: close_b=state(2,"REVOKED")
    assert close_b and len(controls)==3
    print(json.dumps(dict(shape="PUBLIC_FIXTURE_TRUST_KEYS_ONLY_V2",operator=owner.public_key().public_bytes_raw().hex(),
                          sources=by,active=active,demo_revoke_b=close_b),ensure_ascii=False,separators=(",",":")))

if __name__=="__main__":
    main()
