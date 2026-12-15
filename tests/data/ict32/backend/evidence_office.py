"""Independent local read-only evidence workbench. Never constructs signing keys or journal."""
from argparse import ArgumentParser
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from importlib.metadata import version
from pathlib import Path
from threading import Thread,RLock
from types import MappingProxyType
from typing import Literal
from uuid import uuid4
import asyncio
import hmac
import json
import secrets
import socket
import sys
import time
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import finance_proof as f
from openjiuwen.core.common.logging.log_config import configure_log_config
configure_log_config({"backend":"default","level":"CRITICAL","output":["console"],
                      "interface_output":["console"],"performance_output":["console"]})
from openjiuwen.core.workflow import End,Start,Workflow,WorkflowCard,WorkflowComponent
from openjiuwen.core.session.workflow import create_workflow_session

A="LOCAL_600519_STRUCTURED_MAPPING"
B="LOCAL_688439_STRUCTURED_MAPPING"
READ="LOCAL_PUBLIC_SOURCE_READ_ONLY"
STATE_DOMAIN="two-source-preflight-admission-state-v1"
UI_DOMAIN="two-source-ui-state-hint-v2"
UI_TAG="LOCAL_UI_STATE_V2"
UI_VALIDITY_MS=120000
R=lambda s:"$"+"{"+s+"}"
NO_ISSUE={"can_issue":False,"can_approve":False,"actual_external_calls":0}
HELD={"status":"HOLD",**NO_ISSUE}
LABEL={A:"600519 贵州茅台 · 2023 年报原版",B:"688439 振华风光 · 2024 年报修订版"}
PDF_A="2125ff97a452ea79b0d784e2432f7d224b6aecc330b644b593477d69e22f4ed1"
PDF_B="1460ba547b2703743f55c5043d30a74f8d13b0fb7185cd9510ad8f4191117491"
PIN="4911973cfa1f34e1897eb78786452b59535d685a7aafad7af308f25a1e121687"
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

class UiHint(f.Strict):
    tag: Literal["LOCAL_UI_STATE_V2"]
    source_id: str
    version: Literal[1,2]
    status: Literal["ACTIVE","REVOKED"]
    issued_ms: int
    expires_ms: int

class SignedUiHint(f.Strict):
    data: UiHint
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
            if type(mark) is not dict or type(mark.get("data")) is not dict or type(mark["data"].get("sequence")) is not int:
                return False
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


# UI officer is a process-local trusted supervisor; caller can never supply a principal.
class ReadOnlyWorkbench:
    def __init__(self,manifest,profile,*,cold=False):
        if set(manifest)!={"shape","operator","sources","active","demo_revoke_b"} or manifest["shape"]!="PUBLIC_FIXTURE_TRUST_KEYS_ONLY_V2":
            raise ValueError("FIXTURE")
        if profile not in ("dual","a-only") or set(manifest["sources"])!={A,B}:
            raise ValueError("FIXTURE")
        ops=Ed25519PublicKey.from_public_bytes(bytes.fromhex(manifest["operator"]))
        authority={}
        self.item_rows={}
        self.source_ids={}
        self.lock=RLock()
        self.principal=object()
        self.operator=ops
        self.ui_hints={}
        self.ui_scope=set()
        rights=set()
        shape={
            A:("CN_600519",2023,"FY2023_ORIGINAL_PUBLIC",PDF_A,63,{(2023,1)}),
            B:("CN_688439",2024,"FY2024_CORRECTED_CNINFO",PDF_B,128,{(2024,1),(2023,2)})
        }
        for sid,entry in manifest["sources"].items():
            if set(entry)!={"mapper","cells","opaque_id"} or not opaque(entry["opaque_id"]):
                raise ValueError("FIXTURE_ENTRY")
            publisher=Ed25519PublicKey.from_public_bytes(bytes.fromhex(entry["mapper"]))
            cells=[]
            key=entry["opaque_id"]
            if key in self.source_ids:
                raise ValueError("DUPLICATE_SOURCE_ID")
            if profile=="dual" or sid==A:
                self.ui_scope.add(key)
            rows=set()
            for wire in entry["cells"]:
                pkt=f.SignedCell.model_validate(wire)
                f.verify(publisher,"original-cell",pkt)
                cell=pkt.data
                l=cell.locator
                allowed=shape[sid]
                if (l.source!=sid or (l.entity,l.filing_year,l.release,l.document_sha256,l.page)!=allowed[:5]
                    or (l.year,l.column_index) not in allowed[5] or l.metric!="OPERATING_REVENUE"
                    or l.basis!="CONSOLIDATED" or l.row_index!=2 or l.table!="INCOME_STATEMENT"
                    or l.column!=("CURRENT_REPORTED" if l.column_index==1 else "COMPARATIVE_REPORTED")):
                    raise ValueError("PUBLIC_COORDINATES")
                cells.append(cell)
                rows.add((l.year,l.column_index))
                assert f.normalize_money(cell)==cell.amount_minor
                req=lookup(cell).model_dump()
                pin=f.sha(req)
                if profile=="dual" or sid==A:
                    rights.add(pin)
                rid=secrets.token_hex(16)
                self.item_rows[rid]=(key,pin,req,pkt.model_dump())
            if len(cells)!=len(allowed[5]) or rows!=allowed[5]:
                raise ValueError("PUBLIC_COVERAGE")
            authority[sid]=source(publisher,cells)
            self.source_ids[key]=sid
        self.registry=Registry(authority,ops,{self.principal:rights})
        if not cold:
            if not all(self.private_update(s) for s in manifest["active"]) or set(self.registry.latest)!={A,B}:
                raise ValueError("STATE")
        self.scope=frozenset(rights)

    def _valid(self,rm):
        sid=rm["source"]
        v=self.registry.latest.get(sid)
        key=next((k for k,value in self.source_ids.items() if value==sid),None)
        ui=self.ui_hints.get(key,{}).get("data")
        now=int(time.time()*1000)
        return (v is not None and v.status=="ACTIVE" and ui is not None and ui["status"]=="ACTIVE"
                and ui["version"]==v.sequence and ui["issued_ms"]<=now+2000 and now<ui["expires_ms"])

    def private_update(self,pair):
        # The owner-only input pipe provides paired signed registry and display-hint
        # records. The web service only verifies and never signs or substitutes either.
        with self.lock:
            try:
                if type(pair) is not dict or set(pair)!={"registry","hint"}:
                    return False
                if (type(pair["hint"]) is not dict or type(pair["hint"].get("data")) is not dict
                        or type(pair["hint"]["data"].get("version")) is not int):
                    return False
                typed=SignedSourceState.model_validate(pair["registry"])
                hint=SignedUiHint.model_validate(pair["hint"])
                f.verify(self.operator,UI_DOMAIN,hint)
                st,view=typed.data,hint.data
                now=int(time.time()*1000)
                if (not opaque(view.source_id) or self.source_ids.get(view.source_id)!=st.source
                        or view.version!=st.sequence or view.status!=st.status
                        or view.issued_ms>now+2000 or view.expires_ms<=now
                        or not 1<=view.expires_ms-view.issued_ms<=UI_VALIDITY_MS):
                    return False
                if not self.registry.install(pair["registry"]):
                    return False
                self.ui_hints[view.source_id]=hint.model_dump()
                return True
            except (ValueError,TypeError,KeyError,AttributeError,f.Closed):
                return False

    def status(self):
        # Grants are checked on the server even for opaque state hints; revocation
        # remains present for viewers previously allowed to see that source.
        with self.lock:
            picked=[x for key,x in self.ui_hints.items() if key in self.ui_scope]
            return {"status":"AVAILABLE" if picked else "HOLD","hints":picked}

    def listing(self):
        with self.lock:
            out={}
            for rid,(sid,pin,ref,_box) in self.item_rows.items():
                if pin not in self.scope or not self._valid(ref):
                    continue
                if sid not in out:
                    out[sid]={"source_id":sid,"label":LABEL[self.source_ids[sid]],"rows":[]}
                col="本期" if ref["selection"]["column_index"]==1 else "比较期"
                out[sid]["rows"].append({"row_id":rid,"label":f"{ref['year']} 年度 · {col} · 营业收入"})
            return {"status":"AVAILABLE" if out else "HOLD","sources":list(out.values())}

    def inspect(self,source_id,row_id):
        with self.lock:
            item=self.item_rows.get(row_id)
            if item is None:
                return {"status":"HOLD"}
            sid,pin,req,signed=item
            if sid!=source_id or pin not in self.scope or not self._valid(req):
                return {"status":"HOLD"}
        # Never block the status feed or revocation while the SDK is running.
        # The kernel and the final guarded projection both reject already revoked data.
        try:
            got=asyncio.run(call(self.registry,self.principal,req,lambda:signed))
        except (ValueError,TypeError,RuntimeError,TimeoutError):
            return {"status":"HOLD"}
        with self.lock:
            if (got["status"]!="READ_ONLY_VERIFIED" or not self._valid(req) or
                    any(got.get(k) is not v and not (type(got.get(k)) is type(v) and got.get(k)==v) for k,v in NO_ISSUE.items())):
                return {"status":"HOLD"}
            money=f.summary_money(got["amount_minor"],"CNY")
            return {"status":"READ_ONLY_VERIFIED","source_id":sid,"row_id":row_id,
                    "year":got["year"],"filing_year":got["filing_year"],"page":got["page"],
                    "column":"本期" if got["column"]=="CURRENT_REPORTED" else "比较期",
                    "metric":"营业收入","amount":money["decimal"],"currency":"人民币元",
                    "label":LABEL[self.source_ids[sid]]}

def unique_obj(pairs):
    out={}
    for k,v in pairs:
        if k in out:
            raise ValueError("DUPLICATE_FIELDS")
        out[k]=v
    return out

def octets(x):
    return json.dumps(x,ensure_ascii=False,separators=(",",":")).encode()

def opaque(x):
    return type(x) is str and len(x)==32 and all(c in "0123456789abcdef" for c in x)

def validate_code(workbench,base):
    assert version("openjiuwen")=="0.1.20.post1"
    assert [version(k) for k in ("cryptography","pydantic","rfc8785")]==["50.0.2","2.14.3","0.1.4"]
    z,=list(workbench.glob("*.zip"))
    assert sha256(z.read_bytes()).hexdigest()==PIN
    with ZipFile(z) as archive:
        assert Path(f.__file__).read_bytes()==archive.read("_core/finance_proof.py")
        for line in archive.read("_core/D379-FROZEN.sha256").decode().splitlines():
            pin,name=line.split("  ")
            assert sha256((base/name).read_bytes()).hexdigest()==pin

def make_server(app,html,js,port=0):
    marker=b"__OPERATOR_VERIFY_ONLY_PUBKEY__"
    if html.count(marker)!=1:
        raise ValueError("UI_TRUST_ANCHOR")
    html=html.replace(marker,app.operator.public_bytes_raw().hex().encode())
    launch=secrets.token_hex(24)
    cookie=secrets.token_hex(24)
    expected_cookie="read_evidence="+cookie
    burned=False
    launch_latch=RLock()
    class ReadOnlyHTTP(BaseHTTPRequestHandler):
        def log_message(self,*_):
            return
        def setup(self):
            super().setup()
            self.connection.settimeout(2)
        def _response(self,status,wire=b"",typ="application/json",extra=()):
            self.send_response(status)
            self.send_header("Content-Type",typ)
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.send_header("Content-Length",str(len(wire)))
            for k,v in extra:
                self.send_header(k,v)
            try:
                self.end_headers()
                if wire: self.wfile.write(wire)
            except (BrokenPipeError,ConnectionResetError):
                pass # A local client may have aborted a status read at its own deadline.
        def authorized(self):
            cookies=self.headers.get_all("Cookie",[])
            return len(cookies)==1 and hmac.compare_digest(cookies[0].encode("latin1"),expected_cookie.encode())
        def origin_ok(self,post=False):
            host=f"127.0.0.1:{self.server.server_port}"
            hosts=self.headers.get_all("Host",[])
            origins=self.headers.get_all("Origin",[])
            return hosts==[host] and (not post or origins==["http://"+host])
        def do_GET(self):
            nonlocal burned
            if not self.origin_ok():
                return self._response(400)
            if self.path.startswith("/?launch="):
                value=self.path.removeprefix("/?launch=")
                with launch_latch:
                    if burned or not hmac.compare_digest(value.encode(),launch.encode()):
                        return self._response(404)
                    burned=True
                    return self._response(303,extra=(("Location","/"),
                          ("Set-Cookie",expected_cookie+"; HttpOnly; SameSite=Strict; Path=/")))
            if not self.authorized():
                return self._response(404)
            if self.path=="/":
                return self._response(200,html,"text/html; charset=utf-8")
            if self.path=="/app.js":
                return self._response(200,js,"application/javascript; charset=utf-8")
            return self._response(404) # No docs, images, proof/hash, issue or role API.
        def do_POST(self):
            if not self.origin_ok(post=True) or not self.authorized():
                return self._response(404)
            if self.path not in ("/api/list","/api/inspect","/api/state"):
                return self._response(404)
            if self.headers.get_all("Content-Type",[])!=["application/json"] or self.headers.get_all("Transfer-Encoding"):
                return self._response(400,octets({"status":"HOLD"}))
            fields=self.headers.get_all("Content-Length",[])
            if len(fields)!=1 or not fields[0].isascii() or not fields[0].isdigit() or len(fields[0])>4:
                return self._response(400,octets({"status":"HOLD"}))
            length=int(fields[0])
            if not 1<=length<=512:
                return self._response(400,octets({"status":"HOLD"}))
            try:
                value=json.loads(self.rfile.read(length).decode("utf-8"),object_pairs_hook=unique_obj)
                if self.path=="/api/list" and type(value) is dict and not value:
                    output=app.listing()
                elif self.path=="/api/state" and type(value) is dict and not value:
                    output=app.status()
                elif (self.path=="/api/inspect" and type(value) is dict
                      and set(value)=={"source_id","row_id"} and opaque(value["source_id"]) and opaque(value["row_id"])):
                    output=app.inspect(value["source_id"],value["row_id"])
                else:
                    output={"status":"HOLD"}
            except (ValueError,UnicodeError,TypeError,TimeoutError,RecursionError):
                output={"status":"HOLD"}
            self._response(200,octets(output))
    server=ThreadingHTTPServer(("127.0.0.1",port),ReadOnlyHTTP)
    url=f"http://127.0.0.1:{server.server_port}/?launch={launch}"
    return server,url

@contextmanager
def temporary_server(app,html,js):
    server,url=make_server(app,html,js)
    t=Thread(target=server.serve_forever,daemon=True)
    t.start()
    try:
        yield url
    finally:
        server.shutdown()
        t.join(timeout=3)
        server.server_close()

def read_fixture():
    data=sys.stdin.buffer.readline(128*1024+1)
    if not data or len(data)>128*1024:
        raise ValueError("FIXTURE_INPUT")
    return json.loads(data,object_pairs_hook=unique_obj)

def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--workbench-exact",type=Path,required=True)
    p.add_argument("--baseline",type=Path,required=True)
    p.add_argument("--profile",choices=("dual","a-only"),default="dual")
    p.add_argument("--cold",action="store_true",help="No signed live state is installed; all entries are HOLD")
    a=p.parse_args()
    validate_code(a.workbench_exact,a.baseline)
    bundle=read_fixture()
    work=ReadOnlyWorkbench(bundle,a.profile,cold=a.cold)
    # Optional additional *signed status envelopes* come from the trusted
    # same-owner provisioning pipe after first manifest, never from HTTP.
    def control():
        while True:
            wire=sys.stdin.buffer.readline(16*1024+1)
            if not wire or len(wire)>16*1024:
                return
            try:
                work.private_update(json.loads(wire,object_pairs_hook=unique_obj))
            except (ValueError,TypeError):
                continue
    Thread(target=control,daemon=True).start()
    here=Path(__file__).resolve().parent
    page,js=((here/n).read_bytes() for n in ("evidence.html","app.js"))
    http,url=make_server(work,page,js)
    print("Open local browser:\n"+url,flush=True)
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        http.server_close()

if __name__=="__main__":
    main()
