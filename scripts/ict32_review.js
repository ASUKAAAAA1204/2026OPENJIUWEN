function validReview(got) {
  const items=got.review;
  return got.label==="688439 振华风光 · 2024 年报修订版" &&
    got.filing_year===2024 && got.year===2024 && got.page===128 && got.column==="本期" &&
    Array.isArray(items) && items.length===2 &&
    items.every((x,i)=>shaped(x,["kind","assigned","threshold","reference"]) &&
      x.kind===["OUTCOME_CHANGED","SUPPORT_CHANGED"][i] && x.assigned===(i===0) &&
      x.threshold===["10.5","10"][i] && hex(x.reference,64)) && distinct(items,"reference");
}
function renderReview(items) {
  const panel=$("review");
  panel.replaceChildren();
  panel.hidden=!items;
  if(!items)return;
  const put=(parent,tag,value)=>{
    const el=document.createElement(tag);
    el.textContent=value;
    parent.append(el);
    return el;
  };
  put(panel,"h3","更正影响 · 2 项待复核");
  put(panel,"p","模拟筛选规则，公开年报实值。原判保留，当前批准状态待核对。").className="hint";
  for(const item of items){
    const changed=item.kind==="OUTCOME_CHANGED";
    const row=document.createElement("details");
    const summary=put(row,"summary",item.threshold+" 亿元门槛 · "+(changed?"达标转为未达标":"仍达标，引用已变"));
    summary.style.minHeight="44px";
    put(row,"p",changed?"已登记模拟复核员。核对两版年报第 128 页和更正公告第 2 页，再复查入选依据。":
      "责任人待登记。核对旧引用后，请登记维护岗补齐责任角色和有效期。");
    put(row,"p","复核编号 "+item.reference.slice(0,12)+" · 登记不代表签收").className="hint";
    panel.append(row);
  }
  put(panel,"p","沿用旧批准前，请审批登记岗核对原判、版本及用途。").className="hint";
}
