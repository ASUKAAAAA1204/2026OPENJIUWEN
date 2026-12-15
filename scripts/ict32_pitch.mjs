// Run from the private build directory with the bundled Artifact Tool runtime.
import { Presentation, PresentationFile } from "@oai/artifact-tool";
import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
const [skill,python] = process.argv.slice(2);
const workspaceDir=path.resolve("..");
const {finalizePresentation}=await import(pathToFileURL(path.join(skill,"container_tools/artifact_tool_utils.mjs")).href);
const deck=Presentation.create({slideSize:{width:1280,height:720}});
const navy="#102C40", green="#006C65", mint="#79E0CB", white="#FFFFFF", gray="#375161";
const sources="振华风光 2024 年报原版及修订版，第 128 页；更正公告第 2 页。\n"+
  ["2025-04-26/1223329277","2026-04-30/1225266738","2026-04-30/1225266670"]
  .map(x=>"https://static.cninfo.com.cn/finalpage/"+x+".PDF").join("\n");
let page=0,s;
function txt(value,left,top,width,height,size,color=navy,bold=false){
  const t=s.shapes.add({name:value.slice(0,24),geometry:"textbox",position:{left,top,width,height}});
  t.text=value;
  t.text.style={typeface:"Microsoft YaHei",fontSize:size+"pt",color,bold,autoFit:"none",
    verticalAlignment:"middle",insets:{top:0,left:0,right:0,bottom:0}};
}
function start(section,notes,dark=false){
  page++;s=deck.slides.add();s.background.fill=dark?navy:white;
  txt("天序明衡    /    ICT 3.2",72,39,410,36,16,dark?mint:green,true);
  txt(section,870,39,275,36,15,dark?white:gray);
  txt("0"+page,1160,39,55,36,15,dark?mint:green,true);
  s.speakerNotes.text=notes+"\n\n资料来源\n"+sources;
}
start("智能体财报复核", "从公告原表最后一行读出调整额。研究主管需要知道哪些报告中的旧判断受影响。",true);
txt("年报更正后，哪些判断要重做？",72,121,1140,98,46,white,true);
txt("振华风光将 2024 年营业收入下调 59,696,113.10 元。",75,235,1130,60,26,mint);
s.images.add({blob:await fs.readFile("notice.png"),contentType:"image/png",fit:"contain",
  alt:"振华风光更正公告第 2 页：营业收入调整前金额、调整额及调整后金额",position:{left:75,top:339,width:1130,height:258}});
txt("原件：振华风光（688439）前期会计差错更正公告，第 2 页",75,620,1140,42,15,white);
start("业务场景","三个门槛是模拟筛选条件。原件金额来自公开披露。脚本：scripts/ict32_case.py。");
txt("同一份公告，两项复核任务",72,110,1150,80,38,navy,true);
txt("研究员把修订金额代回三条模拟筛选规则，逐条检查原判断。",74,199,1150,54,21,gray);
for(const [i,[k,v,h]] of [
  ["10.5 亿元","从达标变为未达标","复核员重看 2024 年的入选依据。"],
  ["10 亿元","仍然达标，引用金额已变","研究员核对旧引用，登记岗补齐责任人。"],
  ["2023 年比较列","两版金额相同","保留原判断，无需加入这次复核清单。"]
].entries()){
  const y=294+i*125;
  txt(k,74,y,315,54,24,i===2?gray:green,true);
  txt(v,410,y,780,49,23,navy,true);
  txt(h,410,y+51,790,44,18,gray);
}
start("复算方法","原值加上调整额应等于修订值。以分为单位计算。参见 scripts/ict32_case.py 与财报更正复核案例。");
txt("金额相同，也可能取错行",72,109,1140,82,38,navy,true);
txt("公告里，营业总收入和营业收入的金额完全相同。系统按报表行列定位证据。",74,203,1140,58,20,gray);
txt("1,063,107,423.37",74,307,560,81,38,navy,true);
txt("1,003,411,310.27",674,307,535,81,38,green,true);
txt("原年报第 128 页，单位：元",76,397,536,48,18,gray);
txt("修订年报第 128 页，单位：元",676,397,530,48,18,gray);
txt("核对路径",75,508,216,48,21,green,true);
txt("振华风光 2024 年报，合并利润表，“其中：营业收入”本期列",293,508,910,48,19);
txt("复算条件",75,584,216,48,21,green,true);
txt("核对原件指纹，按分计算调整额，再用原门槛重算。",293,584,910,48,19);
start("技术架构","查阅链和复核链分别运行。复核展示测试使用受控上游。对应 scripts/ict32_verify.py、ict32_session.py 与 ict32_session_test.py。");
txt("复核清单如何回到原判",72,108,1150,82,38,navy,true);
for(const [i,[t,d]] of [
 ["openJiuwen 核验取数","工作流检查来源授权和签名，返回报表页码、期间与金额。"],
 ["复核引擎重算原规则","先复现旧判断，再区分结论翻转和引用更新。"],
 ["SQLite 保存历史和任务","同一事件重复入库，复核编号保持一致，队列仍为两条。"],
 ["工作台按权限展示","任务随授权行展示。退出查阅后，两页同步清空。"]
].entries()){
  const y=235+i*107;
  txt("0"+(i+1),74,y,80,55,23,green,true);
  txt(t,164,y,383,55,20,navy,true);
  txt(d,562,y-7,630,79,18,gray);
}
start("本机验证","Windows 内存工作流：docs/ICT-3.2/sdk-win32-v2.json。浏览器会话测试使用延迟业务替身，见 scripts/ict32_session_test.py。Linux 持久化与租约另行验收。",true);
txt("撤销一个来源，另一份年报仍可查",72,110,1150,87,36,white,true);
txt("Windows 实测，openJiuwen 0.1.20.post1 双源工作流",74,211,1130,50,19,mint);
for(const [i,[n,d]] of [
 ["3 行","工作流核验贵州茅台一行、振华风光两行。"],
 ["2 次","受限角色尝试查阅振华风光，两次均被拒绝。"],
 ["2 条","撤权后，振华风光两条旧引用失效，贵州茅台仍可查阅。"]
].entries()){
  txt(n,76,294+i*83,166,63,28,mint,true);
  txt(d,265,294+i*83,940,63,21,white);
}
txt("研究主管可以按受影响的判断安排复核，其他报告继续查阅。",75,598,1130,65,23,white,true);
for(const [i,slide] of deck.slides.items.entries()){
  const png=await deck.export({slide,format:"png",scale:0.5});
  await fs.writeFile("preview"+i+".png",new Uint8Array(await png.arrayBuffer()));
}
const candidatePath=path.resolve("draft.pptx");
await (await PresentationFile.exportPptx(deck)).save(candidatePath);
await finalizePresentation({workspaceDir,candidatePath,explicitTotalSlideCount:5,
  finalPath:path.join(workspaceDir,"out","01_天序明衡_ICT_3.2.pptx"),pythonExecutable:python,
  integrityValidatorPath:path.join(skill,"container_tools/inspect_presentation_package_integrity.py"),
  layoutValidatorPath:path.join(skill,"container_tools/inspect_presentation_layout_geometry.py"),
  layoutArgs:["--expected-slide-size-emu","12192000,6858000","--validate-bullet-geometry"],
  verifyArtifactToolImport:true,receiptPath:path.resolve("validation.json")});
