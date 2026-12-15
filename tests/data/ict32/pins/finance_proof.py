"""Narrow, local d379 financial-evidence proof. Neither this module nor its Gate call sends data."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
import hmac
import json
import re
import secrets

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from assurance_ledger.gate.engine import evaluate
from assurance_ledger.policy.table import PolicyTable, default_configuration
from assurance_ledger.ledger.canonical import canonical_bytes, digest_json, parse_json, utc_iso
from assurance_ledger.ledger.chain import GENESIS, verify_rows
from assurance_ledger.ledger.export_checkpoint import build_manifest, sign_manifest, verify_export_file


Token=Annotated[str,StringConstraints(pattern=r"^[A-Z0-9_-]{2,48}$")]
Hash=Annotated[str,StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Short=Annotated[str,StringConstraints(pattern=r"^[A-Z0-9_:-]{1,64}$")]
Year=Annotated[int,Field(ge=1901,le=2199)]
Instant=Annotated[str,StringConstraints(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")]
Int=Annotated[int,Field(ge=-(10**14),le=10**14)]
Basis=Literal["CONSOLIDATED","PARENT"]
Currency=Literal["CNY","HKD","USD"]
def _strict_unit(value):
    if type(value) is not int or value not in (1,1000,1000000):
        raise ValueError("unit must be an exact supported integer")
    return value


Unit=Annotated[int,BeforeValidator(_strict_unit)]
Metric=Literal["OPERATING_REVENUE","TOTAL_OPERATING_REVENUE","NET_PROFIT"]
Sim=Literal["LOCAL_SIMULATION_ONLY"]
PROTOCOL="temis.d379.finance-evidence.v2"
TARGET="https://finance-rehearsal.invalid/submit"
POLICY=PolicyTable(version="finance-proof-d379-v1",description="Offline-only financial proof",
                   published_at="2026-01-01T00:00:00Z",published_by="SYSTEM",eligible=True,
                   reason="synthetic gate replay",configuration=default_configuration())
CATALOG={"OPERATING_REVENUE":("INCOME_STATEMENT","OPERATING_REVENUE"),
         "TOTAL_OPERATING_REVENUE":("INCOME_STATEMENT","TOTAL_OPERATING_REVENUE"),
         "NET_PROFIT":("INCOME_STATEMENT","NET_PROFIT")}
CURRENCY_UNITS={"CNY":("YUAN","FEN"),"HKD":("HKD_DOLLAR","HKD_CENT"),"USD":("USD_DOLLAR","USD_CENT")}
FixedText=Annotated[str,StringConstraints(pattern=r"^-?(0|[1-9][0-9]{0,13})(\.[0-9]{1,6})?$")]
Index=Annotated[int,Field(ge=1,le=500)]
Column=Literal["CURRENT_REPORTED","COMPARATIVE_REPORTED"]


class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)


class Selection(Strict):
    publishing_channel: Token
    filing_year: Year
    release: Short
    document_sha256: Hash
    page: Index
    table: Short
    row_index: Index
    column_index: Index
    column: Column


class Locator(Selection):
    source: Token  # trust registry identifies the authorized structured mapping signer
    entity: Token
    year: Year     # measured year, distinct from the report cover year
    period: Literal["FY"]
    basis: Basis
    currency: Currency
    reporting_unit_multiplier: Unit
    source_decimals: Annotated[int,Field(ge=0,le=6)]
    row: Short
    metric: Metric


class Cell(Strict):
    locator: Locator
    source_number: FixedText
    amount_minor: Int
    audience: Literal["APPROVAL_REQUIRED"]


class SignedCell(Strict):
    data: Cell
    signature: str


class Claim(Strict):
    kind: Literal["POINT","YOY_BPS"]
    metric: Metric
    source: Token
    entity: Token
    year: Year
    period: Literal["FY"]
    basis: Basis
    currency: Currency
    claimed_minor: Int | None
    claimed_bps: Int | None
    cell_pins: Annotated[list[Hash],Field(min_length=1,max_length=2)]
    selections: Annotated[list[Selection],Field(min_length=1,max_length=2)]


class Approval(Strict):
    approval_id: Token
    recipient: Token
    mode: Sim
    policy_hash: str
    claims: Annotated[list[Claim],Field(min_length=1,max_length=12)]
    issued_at: Instant
    expires_at: Instant


class SignedApproval(Strict):
    data: Approval
    signature: str


class CurrentRelease(Strict):
    source: Token
    entity: Token
    publishing_channel: Token
    filing_year: Year
    period: Literal["FY"]
    basis: Basis
    release: Short
    document_sha256: Hash


class State(Strict):
    approval_pin: Hash
    recipient: Token
    mode: Sim
    status: Literal["ACTIVE","REVOKED"]
    checked_at: Instant
    releases: Annotated[list[CurrentRelease],Field(min_length=1,max_length=24)]


class SignedState(Strict):
    data: State
    signature: str


@dataclass(frozen=True)
class Trust:
    publisher_keys: dict  # source ID -> actual Ed25519 public key from trusted source registry
    approver: Ed25519PublicKey
    status_key: Ed25519PublicKey
    export_key: Ed25519PublicKey
    expected_approval: str
    expected_state: str  # independently current; never infer this from the candidate proof
    recipient: str


class Closed(Exception):
    """A fixed decision code only, not validation paths or numbers."""


def require(flag,code):
    if not flag:
        raise Closed(code)


def sha(x):
    return sha256(canonical_bytes(x)).hexdigest()


def sign(key,domain,data):
    return {"data":data,"signature":key.sign(canonical_bytes([PROTOCOL,domain,data])).hex()}


def verify(key,domain,box):
    sig=box.signature
    require(isinstance(key,Ed25519PublicKey) and re.fullmatch(r"[a-f0-9]{128}",sig),"SIGNATURE")
    try:
        key.verify(bytes.fromhex(sig),canonical_bytes([PROTOCOL,domain,box.data.model_dump()]))
    except InvalidSignature as exc:
        raise Closed("SIGNATURE") from exc


def instant(s):
    return datetime.fromisoformat(s.replace("Z","+00:00"))


def authorize(trust,approval,state,now):
    a=SignedApproval.model_validate(approval)
    s=SignedState.model_validate(state)
    keys=[k.public_bytes_raw() for k in (trust.approver,trust.status_key,trust.export_key)]
    sources=[k.public_bytes_raw() for k in trust.publisher_keys.values()]
    require(len(set(keys))==3 and not (set(keys)&set(sources)) and len(set(sources))==len(sources),"SIGNER_ROLES")
    require(hmac.compare_digest(sha(a.model_dump()),trust.expected_approval)
            and hmac.compare_digest(sha(s.model_dump()),trust.expected_state),"PIN_MISMATCH")
    verify(trust.approver,"approval",a)
    verify(trust.status_key,"authorization-state",s)
    p,t=a.data,s.data
    require(p.recipient==t.recipient==trust.recipient and t.approval_pin==trust.expected_approval
            and p.policy_hash==POLICY.content_hash,"SCOPE")
    issue,expires,checked=map(instant,(p.issued_at,p.expires_at,t.checked_at))
    require(issue<=checked<=now<expires and expires-issue<=timedelta(minutes=15)
            and now-checked<=timedelta(minutes=5),"STALE")
    require(t.status=="ACTIVE","REVOKED")
    expected={}
    for claim in p.claims:
        for pick in claim.selections:
            key=(claim.source,claim.entity,pick.publishing_channel,pick.filing_year,claim.period,claim.basis)
            pin=(pick.release,pick.document_sha256)
            require(expected.setdefault(key,pin)==pin,"AMBIGUOUS_RELEASE")
    published={publication(x):(x.release,x.document_sha256) for x in t.releases}
    require(len(published)==len(t.releases),"AMBIGUOUS_RELEASE")
    require(published.keys()<=expected.keys(),"UNUSED_RELEASE_POINTERS")
    require(published==expected,"RELEASE_CHANGED")
    return p,t


def layout(d):
    return d.source,d.entity,d.year,d.period,d.basis


def publication(d):
    return d.source,d.entity,d.publishing_channel,d.filing_year,d.period,d.basis


def physical(d):
    # A document coordinate is physical even when two mappers or labels disagree.
    return d.document_sha256,d.page,d.table,d.row_index,d.column_index


def normalize_money(val):
    text=val.source_number
    absolute=text.removeprefix("-")
    head, dot, fract=absolute.partition(".")
    locator=val.locator
    require((len(fract) if dot else 0)==locator.source_decimals,"SOURCE_PRECISION")
    units=int(head+fract)
    require(units or not text.startswith("-"),"SOURCE_PRECISION")
    numerator=units*locator.reporting_unit_multiplier*100
    minor, remainder=divmod(numerator,10**locator.source_decimals)
    require(not remainder and minor<=10**14,"UNREPRESENTABLE_MINOR")
    if text.startswith("-"):
        minor=-minor
    require(minor==val.amount_minor,"MONEY_NORMALIZATION")
    return minor


def summary_money(minor,currency):
    whole,frac=divmod(abs(minor),100)
    major_unit,minor_unit=CURRENCY_UNITS[currency]
    return {"decimal":f'{"-" if minor<0 else ""}{whole}.{frac:02d}',"currency":currency,
            "major_unit":major_unit,"amount_minor":minor,"minor_unit":minor_unit}


def unique_claims(claims):
    semantic={(c.entity,c.year,c.period,c.basis,c.metric,c.kind) for c in claims}
    require(len(semantic)==len(claims),"AMBIGUOUS_CLAIMS")


def observed_cells(claims,slots,trust,state):
    unique_claims(claims)
    conf={publication(x):(x.release,x.document_sha256) for x in state.releases}
    require(len(conf)==len(state.releases),"AMBIGUOUS_RELEASE")
    need={pin for c in claims for pin in c.cell_pins}
    require(isinstance(slots,list) and len(slots)==len(need),"EVIDENCE_COUNT")
    bound={}
    coordinates=set()
    used=set()
    for raw in slots:
        packet=SignedCell.model_validate(raw)
        val=packet.data
        loc=val.locator
        verify(trust.publisher_keys.get(loc.source),"original-cell",packet)
        pin=sha(val.model_dump())
        require(pin in need and pin not in bound,"EVIDENCE_PIN")
        where=physical(loc)
        require(where not in coordinates,"AMBIGUOUS_COORDINATE")
        coordinates.add(where)
        ref=publication(loc)
        require(conf.get(ref)==(loc.release,loc.document_sha256),"RELEASE_CHANGED")
        normalize_money(val)
        used.add(ref)
        bound[pin]=val
    require(set(bound)==need,"EVIDENCE_PIN")
    # Projection of a full signed state would invalidate its signature. Require the
    # independent authority to have signed a scope-minimal state; otherwise fail closed.
    require(used==set(conf),"UNUSED_RELEASE_POINTERS")
    return bound


def recompute(approved,trusted_cells):
    verified=[]
    for c in approved.claims:
        years=(c.year,) if c.kind=="POINT" else (c.year,c.year-1)
        require(len(c.cell_pins)==len(c.selections)==len(years)
                and len(set(c.cell_pins))==len(years),"DEPENDENCY_COUNT")
        values=[]
        for pin,year,pick in zip(c.cell_pins,years,c.selections):
            item=trusted_cells[pin]
            r=item.locator
            require(r.model_dump(include=set(Selection.model_fields))==pick.model_dump(),"REFERENCE_SELECTION")
            col="CURRENT_REPORTED" if r.filing_year==year else "COMPARATIVE_REPORTED"
            require(r.filing_year in {year,year+1} and r.column==col
                    and (r.column_index==(1 if col=="CURRENT_REPORTED" else 2))
                    and layout(r)==(c.source,c.entity,year,c.period,c.basis)
                    and (r.currency,r.metric)==(c.currency,c.metric)
                    and (r.table,r.row)==CATALOG[c.metric],"SEMANTIC_COORDINATE")
            values.append(item.amount_minor)
        if c.kind=="POINT":
            require(c.claimed_bps is None and c.claimed_minor==values[0],"CLAIM_MISMATCH")
            display={"amount":summary_money(values[0],c.currency),"rate":None}
        else:
            prior=values[1]
            require(prior>0,"YOY_NOT_COMPARABLE")
            sign=-1 if values[0]<prior else 1
            q,rem=divmod(abs(values[0]-prior)*10_000,prior)
            value=sign*(q+(2*rem>=prior))
            require(c.claimed_minor is None and c.claimed_bps==value,"CLAIM_MISMATCH")
            pct,frac=divmod(abs(value),100)
            display={"amount":None,"rate":{"basis_points":value,
                          "decimal_percent":f'{"-" if value<0 else ""}{pct}.{frac:02d}',"unit":"PERCENT"}}
        verified.append({"claim":c.model_dump(),"display":display})
    return verified


def gate(trust,workspace):
    hit=evaluate(POLICY,decision_class="network_write",tool_name="http_request",
                 args={"url":TARGET,"host_allowlisted":False,"recipient":trust.recipient},
                 workspace=workspace,side_effect=True)
    require(hit.gate==hit.final_gate=="ASK" and not hit.timeout_allowed and
            hit.rule and hit.rule.get("ask_timeout_policy")=="DENY","GATE_NOT_FAIL_CLOSED")
    return {"gate":hit.gate,"final_gate":hit.final_gate,"timeout_allowed":False,
            "policy_hash":POLICY.content_hash,"tool":"http_request","mode":"LOCAL_SIMULATION_ONLY",
            "actual_external_calls":0}


def simulate(*,trust,approval,state,load_cells,workspace,spent,now=None):
    """Authorization check before source reads. A successful return is never an ALLOW/send."""
    moment=now or datetime.now(timezone.utc)
    try:
        a,s=authorize(trust,approval,state,moment)
        unique_claims(a.claims)
        require(trust.expected_approval not in spent,"REUSE")
        decision=gate(trust,workspace)
        cells=load_cells()  # only feed these approved coordinates; no loading a whole unapproved table
        result=recompute(a,observed_cells(a.claims,cells,trust,s))
        authorize(trust,approval,state,moment if now is not None else datetime.now(timezone.utc))
        # Single-process experimental one-use ledger. No automatic reapproval or remote dispatch.
        require(trust.expected_approval not in spent,"REUSE")
        spent.add(trust.expected_approval)
    except Closed as exc:
        return {"decision":"HOLD","reason":str(exc),"proof":None}
    except (ValueError,TypeError,KeyError,InvalidSignature,OSError,RecursionError,OverflowError):
        return {"decision":"HOLD","reason":"INVALID_EVIDENCE","proof":None}
    bodies=[
      {"type":"GATE_ONLY_ASK","decision":decision},
      {"type":"FROZEN_APPROVAL_VALIDATED","approval":approval},
      {"type":"APPROVED_SOURCE_SCOPE_CHECKED","state":state,"cells":cells,"result":result},
      {"type":"SIMULATED_EXTERNAL_PREVIEW","recipient":trust.recipient,"actual_external_calls":0},
    ]
    return {"decision":"SIMULATED_ONLY","reason":"APPROVED_EVIDENCE_SCOPED_NO_SEND","proof":bodies}


def export(path,checkpoint,*,signer,result,run_id=None):
    require(result["decision"]=="SIMULATED_ONLY" and len(result["proof"])==4,"NO_EXPORT")
    rid=run_id or secrets.token_hex(16)
    records=[{"record_type":"run","run_id":rid}]
    prev=GENESIS
    for seq,body in enumerate(result["proof"],1):
        payload={"seq":seq,"event_id":f"{rid}:{seq}","body":body,"prev_hash":prev}
        prev=digest_json(payload)
        records.append({"record_type":"event",**payload,"content_hash":prev})
    wire=b"".join(canonical_bytes(r)+b"\n" for r in records)
    with path.open("xb") as f: f.write(wire)
    m=build_manifest(run_id=rid,sha256=sha256(wire).hexdigest(),byte_size=len(wire),
                     event_count=4,created_at=utc_iso())
    with checkpoint.open("xb") as f: f.write(canonical_bytes(sign_manifest(m,signer)))


def read_proof(path,checkpoint,trust,workspace):
    require(path.stat().st_size<=512*1024 and checkpoint.stat().st_size<=8192,"EXPORT_LIMIT")
    m=parse_json(checkpoint.read_bytes().decode("utf8"))
    check=verify_export_file(path,m,trust.export_key)
    records=[parse_json(line) for line in path.read_text(encoding="utf8").splitlines()]
    require(len(records)==5 and records[0]=={"record_type":"run","run_id":check["run_id"]},"RUN_BINDING")
    events=records[1:]
    fields={"record_type","event_id","seq","body","prev_hash","content_hash"}
    require(all(set(e)==fields and e["record_type"]=="event" and e["event_id"]==f'{check["run_id"]}:{i}'
                for i,e in enumerate(events,1)),"EVENT_BINDING")
    chain=verify_rows([{**e,"body":canonical_bytes(e["body"]).decode("utf8")} for e in events])
    require(chain["status"]=="verified" and is_recent(check["created_at"]),"CHAIN_STATE")
    a,b,c,d=(x["body"] for x in events)
    require(a=={"type":"GATE_ONLY_ASK","decision":gate(trust,workspace)} and
            set(b)=={"type","approval"} and b["type"]=="FROZEN_APPROVAL_VALIDATED" and
            set(c)=={"type","state","cells","result"} and c["type"]=="APPROVED_SOURCE_SCOPE_CHECKED" and
            d=={"type":"SIMULATED_EXTERNAL_PREVIEW","recipient":trust.recipient,"actual_external_calls":0},
            "EVENT_BOUNDARY")
    p,s=authorize(trust,b["approval"],c["state"],datetime.now(timezone.utc))
    res=recompute(p,observed_cells(p.claims,c["cells"],trust,s))
    require(res==c["result"],"OFFLINE_RESULT")
    return {"status":"PASS","claims":len(res),"events":4,"gate":"ASK","actual_external_calls":0}


def is_recent(s):
    return timedelta(0)<=datetime.now(timezone.utc)-instant(s)<=timedelta(minutes=5)

