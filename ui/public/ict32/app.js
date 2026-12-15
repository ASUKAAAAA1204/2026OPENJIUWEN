"use strict";
const $=id=>document.getElementById(id);
const POLL=400, TIMEOUT=450, DISPLAY_AGE=900, LIFETIME=120000;
const SIGN_DOMAIN="two-source-ui-lease-v3", PROTOCOL="temis.d379.finance-evidence.v2";
const encoder=new TextEncoder();
const known=new Map();
let catalog=[], seq=0, authGeneration=0, lastOK=-Infinity, reported=new Set(), pending=null;
let healthy=false, offlineMarked=false;
const text=(id,value)=>{if($(id).textContent!==value)$(id).textContent=value};
const canonicalId=x=>typeof x==="string"&&/^[a-f0-9]{32}$/.test(x);
const hex=(x,n)=>typeof x==="string" && x.length===n && /^[a-f0-9]+$/.test(x);
const toBytes=x=>Uint8Array.from(x.match(/.{2}/g),b=>parseInt(b,16));
const shaped=(value,keys)=>value!==null&&typeof value==="object"&&!Array.isArray(value)
    &&Object.keys(value).length===keys.length&&keys.every(k=>Object.hasOwn(value,k));
const posted=async(route,body,signal)=>{
  const r=await fetch(route,{method:"POST",credentials:"same-origin",cache:"no-store",redirect:"error",signal,
    headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  if(!r.ok)throw new Error([401,403,404].includes(r.status)?"session":"network");
  return r.json();
};
const choice=(select,items,label)=>{
  select.replaceChildren();
  const n=document.createElement("option");n.value="";n.textContent=label;select.append(n);
  for(const item of items){const o=document.createElement("option");o.value=item[0];o.textContent=item[1];select.append(o)}
  select.disabled=items.length===0;
};
const hintFields=["audience_sha256","epoch_sha256","expires_ms","issued_ms","lease_sequence","source_id","status","tag","version"];
// This is a trust anchor in the local server's HTML; it is not proof of a person's identity.
const audience=document.querySelector('meta[name="audience-trust"]')?.content;
const pageWall=Date.now(),pageMono=performance.now();
function goodClock(){
  return Math.abs((Date.now()-pageWall)-(performance.now()-pageMono))<=2000;
}
const canObserve=()=>!document.hidden&&navigator.onLine;
const liveStamp=v=>v.data.issued_ms<=Date.now()&&Date.now()<v.data.expires_ms&&performance.now()<v.deadline;
function getKey(){
  const pin=document.querySelector("meta[name='state-trust']")?.content;
  if(!hex(audience,64)||!hex(pin,64)||!globalThis.crypto?.subtle)return Promise.resolve(null);
  return crypto.subtle.importKey("raw",toBytes(pin),{name:"Ed25519"},false,["verify"]).catch(()=>null);
}
const verifyKey=getKey();
const usable=id=>healthy&&canObserve()&&performance.now()-lastOK<=DISPLAY_AGE&&reported.has(id)
      &&known.get(id)?.data.status==="ACTIVE"&&liveStamp(known.get(id))&&goodClock();
async function verify(raw,key){
  if(!shaped(raw,["data","signature"])||!hex(raw.signature,128)||!shaped(raw.data,hintFields))
     throw new Error("bad hint");
  const d=raw.data;
  if(d.tag!=="LOCAL_UI_LEASE_V3"||d.audience_sha256!==audience||!hex(d.epoch_sha256,64)
     ||!Number.isSafeInteger(d.lease_sequence)||d.lease_sequence<1||(d.status==="REVOKED"&&d.lease_sequence!==1)
     ||d.issued_ms<0||d.expires_ms-d.issued_ms<1||d.expires_ms-d.issued_ms>LIFETIME||!canonicalId(d.source_id)||![1,2].includes(d.version)
     ||!Number.isSafeInteger(d.issued_ms)||!Number.isSafeInteger(d.expires_ms)
     || !["ACTIVE","REVOKED"].includes(d.status)||((d.version===1)!==(d.status==="ACTIVE"))||d.issued_ms>Date.now())throw new Error("bad hint values");
  // RFC 8785 matches JSON.stringify on this fixed ASCII key set, strings and safe integer values.
  const fixed=Object.fromEntries(hintFields.map(k=>[k,d[k]]));
  if(!await crypto.subtle.verify({name:"Ed25519"},key,toBytes(raw.signature),
                        encoder.encode(JSON.stringify([PROTOCOL,SIGN_DOMAIN,fixed]))))
    throw new Error("bad signature");
  const prior=known.get(d.source_id);
  const deadline=performance.now()+Math.max(0,d.expires_ms-Date.now());
  if(prior){
    const prev=prior.data;
    if(prior.signature===raw.signature){
      // Reconnecting, hiding the page and polling cannot buy more time for the same lease.
      return {...prior,deadline:Math.min(prior.deadline,deadline)};
    }
    if(prev.status==="REVOKED"||d.version<prev.version)throw new Error("rollback");
    if(d.version===prev.version){
      // A browser can miss an intermediate update. Contiguous issuance is enforced in the store.
      if(d.epoch_sha256!==prev.epoch_sha256||d.lease_sequence<=prev.lease_sequence
          ||d.issued_ms<=prev.issued_ms||d.expires_ms<=prev.expires_ms)
        throw new Error("lease order");
    }else if(d.epoch_sha256===prev.epoch_sha256)throw new Error("epoch");
  }
  return {data:fixed,signature:raw.signature,deadline};
}

// Catalog entries are labels only. Never retain a monetary response or a launch URL.
let reading=false,listing=false,sessionLost=false,clockLost=false,proofKey="",currentMode="initial";
const noMsg="授权状态不可用，已清除摘录";
const idShort=id=>id.slice(0,8)+"…"+id.slice(-4);
const stampDate=t=>new Date(t+8*3600*1000).toISOString().replace("T"," ").slice(0,19)+" 北京时间";
function message(mode,status,hint,summary,empty,reason,level="normal"){
  currentMode=mode;
  $("status").dataset.level=level;
  text("status",status);text("guidance",hint);text("evidence-state",summary);
  text("empty-title",empty);text("empty-text",reason);
}
function clear(){
  $("result").hidden=true;
  ["label","amount","coordinate"].forEach(k=>text(k,""));
  $("empty").hidden=false;
}
function controls(){
  const selected=$("source").value;
  $("inspect").disabled=listing||reading||!selected||!$("row").value||!usable(selected);
  $("inspect").setAttribute("aria-busy",reading?"true":"false");
  text("inspect",reading?"核验中…":currentMode==="ready"||currentMode==="retry"?"重新核验":"核验摘录");
  $("refresh").disabled=listing||sessionLost||!canObserve();
  $("source").disabled=listing||!healthy||!catalog.some(s=>usable(s.source_id));
  $("row").disabled=listing||!selected||!usable(selected)||$("row").options.length<2;
}
function noAuthority(reason){
  const [label,help]={
    offline:["网络已断开","联网后刷新授权目录，再选择报表行重新核验。"],
    hidden:["页面已隐藏","返回后请重新核验，旧金额不会自动重显。"],
    session:["入口已失效","请从本机负责人处获取新的一次性入口。刷新旧地址不能恢复会话。"],
    clock:["本机时间异常","当前会话已停止。请核对本机时间，并向负责人获取新的一次性入口。"],
    expired:["查阅时限已过","请联系本机负责人更新授权。状态恢复后，请手动重新核验。"],
    invalid:["授权状态未通过核验","不显示旧值。请确认授权有效，再刷新目录；若服务已重启，请使用新入口。"],
    timeout:["未及时收到授权状态","待服务恢复后重新核验；若服务已重启，请获取新的一次性入口。"],
    network:["暂时无法连接核验服务","服务恢复后请刷新目录。若已重启，请向本机负责人获取新的一次性入口。"]
  }[reason];
  message("hold",label,help,"已暂停","摘录已清除","没有有效的本机签名状态时，不展示金额。","stop");
}
function pause(reason="invalid"){
  ++seq;++authGeneration;offlineMarked=true;
  if(reason==="clock")clockLost=true;
  if(reason==="session"||clockLost)sessionLost=true;
  healthy=false;reported=new Set();reading=listing=false;clear();
  if(sessionLost){
    catalog=[];choice($("source"),[],"请从新入口进入");choice($("row"),[],"无可用报表行");
  }
  proofKey="";$("verify-items").replaceChildren();
  text("inspect-details","查看授权与撤权记录 · 当前未核验");
  text("live-auth",noMsg);$("live-auth").dataset.level="stop";
  text("count","授权未确认");
  noAuthority(clockLost?"clock":sessionLost?"session":reason);controls();
}
function revoked(){
  if(currentMode!=="revoked"){++seq;reading=false;clear();}
  message("revoked","该来源已撤权，当前摘录已清除","可改选其他来源，或展开下方授权记录查看已验签的撤权状态。","已撤权","此来源已经停用","之前的核验结果不会再显示。","stop");
}
function renderProof(){
  const stamps=[...reported].map(id=>known.get(id)).filter(stamp=>stamp&&liveStamp(stamp));
  const count=stamps.filter(q=>q.data.status==="REVOKED").length;
  text("inspect-details","查看授权与撤权记录 · "+(stamps.length-count)+" 个有效 / "+count+" 个已撤权");
  const key=JSON.stringify([stamps.map(q=>q.signature),catalog.map(s=>s.source_id)]);
  if(key===proofKey)return;
  proofKey=key;
  const root=$("verify-items");root.replaceChildren();
  for(const q of stamps){
    const d=q.data, closed=d.status==="REVOKED";
    const row=document.createElement("div");row.className="record";row.dataset.level=closed?"stop":"good";
    const item=catalog.find(s=>s.source_id===d.source_id);
    const title=!closed&&item?item.label:"来源 "+idShort(d.source_id);
    for(const [i,val] of [
      (closed?"已撤权":"状态有效")+" · "+title,
      "本机签名与查看范围已核对 · 版本 "+d.version,
      "来源编号 "+idShort(d.source_id),
      "查看范围 "+idShort(d.audience_sha256)+" · "+(closed?"终态":"查阅凭证 "+d.lease_sequence),
      "签发时间 "+stampDate(d.issued_ms),
      "显示截止 "+stampDate(d.expires_ms)
    ].entries()){
      const line=document.createElement("p");line.textContent=val;
      if(i!==0)line.className="light";
      row.append(line);
    }
    root.append(row);
  }
}
function updateCatalogState(){
  let count=0;
  for(const option of $("source").options){
    const sid=option.value;if(!sid)continue;
    const item=catalog.find(s=>s.source_id===sid);if(!item)continue;
    const active=usable(sid);option.disabled=!active;
    const label=active?item.label:"不可用 · "+idShort(sid);
    if(option.textContent!==label)option.textContent=label;
    if(active)count++;
  }
  text("count",listing?"读取目录中":count+" 个可选来源");
}
function suspendOne(){
  const selected=$("source").value;
  ++seq;reading=false;clear();
  const stale=known.get(selected);
  if(stale?.data.status==="ACTIVE"&&!liveStamp(stale)){
    message("hold","该来源的查阅时限已过","请联系本机负责人更新授权。恢复后请手动重新核验。","已过期","摘录已清除","可改选其他有效来源。","stop");
  }else{
    message("hold","该来源当前无可用状态","请刷新授权目录，或改选其他有效来源。","暂不可用","摘录已清除","当前没有可用的签名提示，无法判断是否已撤权。","stop");
  }
}
function manual(status){
  ++seq;reading=false;clear();
  message("retry",status,$("row").value?"请点击重新核验。":"请选择报表行，再核验摘录。","待重新核验","需要重新核验","不会自动读取或恢复旧摘录。");
}
// Called on timers and before/after asynchronous work: a busy event loop must not carry old
// display authority across a missed expiry, a visibility change or a timed-out status feed.
function guard(){
  if(sessionLost)return false;
  if(!goodClock()){pause("clock");return false;}
  if(!canObserve()){if(!offlineMarked)pause(document.hidden?"hidden":"offline");return false;}
  if(!healthy)return true;
  if(performance.now()-lastOK>DISPLAY_AGE){pause("timeout");return false;}
  const old=[...reported].filter(id=>!liveStamp(known.get(id)));
  if(old.length){
    old.forEach(id=>reported.delete(id));
    if(!reported.size){pause("expired");return false;}
    if(old.includes($("source").value))suspendOne();
    updateCatalogState();renderProof();controls();
  }
  return true;
}
async function observe(generation){
  if(!guard())return false;
  const start=performance.now(),stop=new AbortController(), expire=setTimeout(()=>stop.abort(),TIMEOUT);
  try{
    const key=await verifyKey;
    if(!key)throw new Error("invalid");
    const r=await posted("/api/state",{},stop.signal);
    if(generation!==authGeneration||!guard())return false;
    if(!shaped(r,["status","hints"])||r.status!=="AVAILABLE"||!Array.isArray(r.hints)||r.hints.length<1||r.hints.length>2)
      throw new Error("invalid");
    const stamps=await Promise.all(r.hints.map(v=>verify(v,key)));
    if(generation!==authGeneration||!guard())return false;
    if(stop.signal.aborted||performance.now()-start>TIMEOUT)throw new Error("timeout");
    const ids=stamps.map(v=>v.data.source_id);
    if(new Set(ids).size!==ids.length||new Set([...known.keys(),...ids]).size>2)
      throw new Error("invalid");
    const selected=$("source").value;
    const prior=known.get(selected)?.signature;
    const before=reported.has(selected);
    const present=new Set();
    // Only authenticated and audience-bound objects can affect a single source or its high water.
    for(const v of stamps){
      const sid=v.data.source_id;
      known.set(sid,v);
      if(liveStamp(v))present.add(sid);
    }
    if(!present.size){pause("expired");return false;}
    const recovered=offlineMarked;
    healthy=true;offlineMarked=false;reported=present;lastOK=performance.now();
    if(selected&&reported.has(selected)&&known.get(selected).data.status==="REVOKED"){
      if($("row").value)choice($("row"),[],"来源已撤权");
      revoked();
    }else if(selected&&!usable(selected)){
      suspendOne();
    }else if(selected&&prior!==known.get(selected)?.signature){
      manual("查阅凭证已更新，旧摘录已清除");
    }else if(selected&&(!before||recovered)){
      manual("授权状态已恢复，旧摘录不会自动显示");
    }else if(recovered&&!listing){
      message("retry","已恢复连接，旧摘录不会自动显示","请刷新授权目录，重新选择来源和报表行。","待重新核验","需要重新核验","恢复连接不会自动读取财报。");
    }
    text("live-auth","本机来源状态已验签");$("live-auth").dataset.level="good";
    updateCatalogState();renderProof();controls();return true;
  }catch(e){
    if(generation===authGeneration){
      const expired=known.size&&[...known.values()].every(s=>!liveStamp(s));
      pause(e.message==="session"?"session":stop.signal.aborted||e.message==="timeout"?"timeout":expired?"expired":
            e instanceof TypeError||e.message==="network"?"network":"invalid");
    }
    return false;
  }finally{clearTimeout(expire);}
}
function pulse(){
  if(pending)return pending;
  const job=observe(authGeneration);pending=job;
  void job.finally(()=>{if(pending===job)pending=null;});return job;
}
async function fresh(){
  if(pending)await pending;
  return pulse();
}
function placeholder(){
  clear();const picked=$("row").value;
  message("select",picked?"已选报表行，等待核验":"请先选择公开来源与报表行",
    picked?"核验将按当前授权重新读取该行。":"只列出本次会话有权复核的来源。","尚未核验","选好后核验","复核结果只在当前授权有效时显示。");
}
$("source").addEventListener("change",()=>{
  ++seq;reading=false;
  const current=catalog.find(s=>s.source_id===$("source").value&&usable(s.source_id));
  choice($("row"),current?current.rows.map(r=>[r.row_id,r.label]):[],"请选择报表行");
  placeholder();controls();
});
$("row").addEventListener("change",()=>{++seq;reading=false;placeholder();controls();});
async function getWithDeadline(path,payload,ms){
  const gate=new AbortController(),timer=setTimeout(()=>gate.abort(),ms);
  try{return await posted(path,payload,gate.signal);}
  finally{clearTimeout(timer);}
}
const shortText=v=>typeof v==="string"&&v.length>0&&v.length<=120&&!/[\u0000-\u001F]/.test(v);
const distinct=(arr,k)=>new Set(arr.map(v=>v[k])).size===arr.length;
function validSource(s){
  return shaped(s,["source_id","label","rows"])&&canonicalId(s.source_id)&&shortText(s.label)
    &&Array.isArray(s.rows)&&s.rows.length>=1&&s.rows.length<=8&&distinct(s.rows,"row_id")
    &&s.rows.every(r=>shaped(r,["row_id","label"])&&canonicalId(r.row_id)&&shortText(r.label));
}
function noRows(){
  clear();message("empty","当前没有可核验的授权来源","可展开授权记录查看状态。授权更新后，请刷新目录。","待授权","没有可用来源","本次会话不能读取任何报表行。","stop");
}
async function refresh(){
  if(listing||!guard())return;
  const t=++seq;reading=false;listing=true;clear();catalog=[];
  choice($("source"),[],"请选择公开来源");choice($("row"),[],"请选择报表行");
  message("loading","正在检查当前授权","核验前不显示金额。","读取中","正在核对目录","请稍候。");
  text("count","读取目录中");controls();
  try{
    const got=await getWithDeadline("/api/list",{},4500);
    if(t!==seq||!await fresh()||t!==seq)return;
    if(!shaped(got,["status","sources"])||got.status!=="AVAILABLE"||!Array.isArray(got.sources)
       ||got.sources.length<1||got.sources.length>2||!distinct(got.sources,"source_id")||!got.sources.every(validSource)){
      noRows();return;
    }
    catalog=got.sources.filter(s=>usable(s.source_id));
    if(!catalog.length){noRows();return;}
    choice($("source"),catalog.map(s=>[s.source_id,s.label]),"请选择公开来源");placeholder();renderProof();
  }catch(e){
    if(t===seq){
      if(e.message==="session")pause("session");else noRows();
    }
  }finally{
    if(t===seq){listing=false;updateCatalogState();controls();}
  }
}
function validResult(got,pick,item){
  const row=item?.rows.find(x=>x.row_id===pick.row_id);
  return !!row&&shaped(got,["status","source_id","row_id","year","filing_year","page","column","metric","amount","currency","label"])
    &&got.status==="READ_ONLY_VERIFIED"&&got.source_id===pick.source_id&&got.row_id===pick.row_id
    &&Number.isSafeInteger(got.page)&&got.page>0&&Number.isSafeInteger(got.year)&&Number.isSafeInteger(got.filing_year)
    &&got.year>=1900&&got.filing_year<=2200&&got.year<=got.filing_year
    &&got.label===item.label&&["本期","比较期"].includes(got.column)&&got.metric==="营业收入"
    &&row.label===got.year+" 年度 · "+got.column+" · "+got.metric
    &&got.currency==="人民币元"&&typeof got.amount==="string"&&/^-?[0-9]{1,14}\.[0-9]{2}$/.test(got.amount);
}
function denied(){
  clear();message("retry","该行未通过核验","未显示金额。请刷新授权目录后重新选取；仍未通过时联系本机负责人。","未通过","无法确认该行证据","不要将未核验的金额用于报告。","stop");
}
async function inspect(){
  if(reading||listing||!guard())return;
  const t=++seq;clear();
  const pick={source_id:$("source").value,row_id:$("row").value};
  const item=catalog.find(x=>x.source_id===pick.source_id);
  if(!item||!canonicalId(pick.source_id)||!canonicalId(pick.row_id)||!usable(pick.source_id)){
    denied();controls();return;
  }
  const seal=known.get(pick.source_id).signature;
  reading=true;controls();
  message("loading","正在核验摘录","正在复核来源状态和所选行。","核验中","核验完成前不显示金额","切换来源会取消本次显示。");
  try{
    const got=await getWithDeadline("/api/inspect",pick,5000);
    if(t!==seq||!guard()||t!==seq)return;
    if(!validResult(got,pick,item)){denied();return;}
    if(!await fresh()||!guard()||t!==seq||!usable(pick.source_id)||known.get(pick.source_id)?.signature!==seal
       ||$("source").value!==pick.source_id||$("row").value!==pick.row_id)return;
    text("label",got.label);
    text("coordinate",got.filing_year+" 年报 P"+got.page+" · "+got.year+" 年度 "+got.column+" · "+got.metric);
    text("amount",got.amount+" "+got.currency);
    $("empty").hidden=true;$("result").hidden=false;
    message("ready","本机只读核验通过","请按证据定位核对原文。切换来源或报表行将清除本次结果。","已核验","","","good");
  }catch(e){if(t===seq){if(e.message==="session")pause("session");else denied();}}
  finally{if(t===seq){reading=false;controls();}}
}
function dismiss(){
  if($("result").hidden&&!reading)return;
  ++seq;reading=false;clear();
  message("retry","摘录已清除","需要再次查看时，请重新核验。","已清除","未保留金额","本次显示已结束。");controls();
  if(!$("inspect").disabled)$("inspect").focus();
}
$("dismiss").addEventListener("click",dismiss);
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!e.isComposing)dismiss();});
$("refresh").addEventListener("click",refresh);
$("inspect").addEventListener("click",inspect);
window.addEventListener("offline",()=>pause("offline"));
window.addEventListener("online",()=>{if(canObserve())void pulse();});
window.addEventListener("pagehide",()=>pause("hidden"));
window.addEventListener("pageshow",()=>{if(canObserve())void pulse();});
document.addEventListener("visibilitychange",()=>{if(!canObserve())pause("hidden");else void pulse();});
setInterval(()=>{if(canObserve())void pulse();},POLL);
setInterval(guard,100);
void refresh();void pulse();

