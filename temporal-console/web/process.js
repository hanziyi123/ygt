"use strict";
let documentsPair={}, material=null, materialId=0, screenReport=null, adjustments=new Map(), lastGoal="";
function restoreMaterials(resume) {
  material=resume.material;
  adjustments=new Map(Object.entries(resume.overrides||{}));
  lastGoal=resume.target;
  $("docNames").hidden=$("docTools").hidden=false;
  $("docNames").textContent=material.pdf+"\n"+material.diagram;
  $("mode").textContent="工艺约束分析";
  $("materials").classList.add("active");
  $("addDocs").innerHTML=icon("upload")+"更换两份资料";
}
function resetDocs() {
  materialId++;
  documentsPair={}; material=null; screenReport=null; adjustments.clear();
  $("mode").textContent="纯数据分析";
  $("materials").classList.remove("active");
  $("docNames").hidden=$("docStatus").hidden=$("docTools").hidden=true;
  $("addDocs").innerHTML=icon("upload")+"添加工艺 PDF 和 DCS 图";
}
function materialOptions() {
  if (target!==lastGoal) { adjustments.clear();lastGoal=target; }
  for (const n of adjustments.keys()) if (!chosen.has(n)) adjustments.delete(n);
  if (material) return {mode:"process",process:material.key,overrides:Object.fromEntries(adjustments)};
  return {mode:Object.keys(documentsPair).length ? "pending" : "data"};
}
function docMessage(message,warning=false) {
  $("docStatus").hidden=false;
  $("docStatus").classList.toggle("error",warning);
  $("docStatus").textContent=message;
}
function readyDocs(cfg) {
  screenReport=null;
  $("reviewDocs").disabled=true;
  if (material) docMessage("PDF 和 DCS 共同标识 "+material.common+" 个 · 请选择目标和候选");
  return cfg.mode!=="pending";
}
function showScreenCount(report) {
  screenReport=report;
  updateSelection();
  $("reviewDocs").disabled=false;
  $("runningDocs").hidden=!job;
  $("runningDocs").textContent="查看工艺筛选 · 参与训练 "+Object.keys(report.kept).length+" 个，排除 "+Object.keys(report.removed).length+" 个";
  docMessage("参与训练 "+Object.keys(report.kept).length+" 个 · 排除 "+Object.keys(report.removed).length+" 个");
  $("wideNote").hidden=Object.keys(report.kept).length<=perPage;
}
function reviewScreen(report,editable) {
  const f=report.files, keep=Object.keys(report.kept), skip=Object.keys(report.removed);
  const names=[...keep,...skip];
  const row=(name,i)=>{
    const kept=i<keep.length;
    const reason=kept?report.kept[name]:report.removed[name];
    const tag=editable?"label":"div";
    return `<${tag} class="entry">${editable?'<input type="checkbox" '+(kept?'checked':'')+'>':''}
      <span>${esc(name)}<small class="${kept?'kept':'removed'}">${kept?'保留':'排除'} · ${esc(reason)}</small>
      ${Object.hasOwn(report.matches,name)?'<small>'+esc(report.matches[name])+'</small>':''}</span></${tag}>`;
  };
  show(editable?"工艺筛选明细":"本次训练的工艺依据",`
    <p class="screenFiles">${esc(f.pdf)}<br>${esc(f.diagram)}</p>
    <p>共同识别 ${f.common} 个标识，提取 ${f.links} 条方向关系。目标 ${esc(report.target)}（${esc(report.targetMatch)}）。</p>
    <p>保留有上游路径、同设备、同区域、取样关联或控制回路依据的候选。DCS 只核对文字标识与明确箭头，未识别的管线和跨区回流可能遗漏。入选仅代表参与检验。</p>
    <div class="between"><strong>保留 ${keep.length} 个 · 排除 ${skip.length} 个</strong>
    ${editable?'<button id="undoScreen" class="link">恢复自动筛选</button>':''}</div>
    ${editable?'<small>勾选可补充候选，取消勾选可排除候选。调整仅对当前目标生效。</small>':''}
    <div class="screenRows">${names.map(row).join("")}</div>
    ${editable?'<button class="primary" id="applyScreen">应用调整</button>':''}`);
  if (editable) {
    $("applyScreen").onclick=()=>{
      if (report!==screenReport || busy) { dialog.close();return; }
      document.querySelectorAll(".screenRows input").forEach((box,i)=>{
        if (box.checked!==(i<keep.length)) {
          if (adjustments.has(names[i])) adjustments.delete(names[i]);
          else adjustments.set(names[i],box.checked);
        }
      });
      dialog.close();check();
    };
    $("undoScreen").onclick=()=>{ adjustments.clear();dialog.close();check(); };
  }
}
function pickFiles(files) {
  if (!files.length || busy) return;
  const data=files.filter(f=>/\.(csv|parquet)$/i.test(f.name));
  const docs=files.filter(f=>!data.includes(f));
  if (data.length>1) {notify("一次请选择一个数据集。"); return;}
  if (data.length) choose(data[0],docs);
  else addMaterials(docs);
}
async function addMaterials(files) {
  if (!files.length || !source) return;
  const id=++materialId;
  material=null;adjustments.clear();
  const pdf=files.filter(f=>/\.pdf$/i.test(f.name));
  const diagram=files.filter(f=>/\.(jpg|jpeg|png)$/i.test(f.name));
  const invalid=pdf.length>1 || diagram.length>1 || pdf.length+diagram.length!==files.length;
  if (invalid) documentsPair={invalid:true};
  else {
    delete documentsPair.invalid;
    if (pdf.length) documentsPair.pdf=pdf[0];
    if (diagram.length) documentsPair.diagram=diagram[0];
  }
  $("docNames").hidden=$("docTools").hidden=false;
  $("docNames").textContent=[documentsPair.pdf?.name,documentsPair.diagram?.name].filter(Boolean).join("\n");
  $("mode").textContent="待核对";
  $("materials").classList.remove("active");
  $("addDocs").innerHTML=icon("upload")+"添加或更换资料";
  check();
  if (invalid) {docMessage("请选一份 PDF 和一张 PNG 或 JPG。",true);return;}
  if (!documentsPair.pdf || !documentsPair.diagram) {
    docMessage(documentsPair.pdf?"还需添加 DCS 图。":"还需添加工艺 PDF。",true);return;
  }
  docMessage("正在本机解析 PDF 和识别 DCS 位号…");
  const fd=new FormData();
  fd.append("source",source.key);
  fd.append("pdf",documentsPair.pdf);
  fd.append("diagram",documentsPair.diagram);
  try {
    const response=await api("process",fd);
    if (id!==materialId) return;
    material=response;
    $("mode").textContent="工艺约束分析";
    $("materials").classList.add("active");
    check();
  } catch(e) { if (id===materialId) docMessage(e.message,true); }
}
$("clearDocs").onclick=()=>{
  if(source.resumeConfig) sessionStorage.setItem("removedDocs",source.resumeConfig.id);
  resetDocs();check();
};
$("reviewDocs").onclick=()=>{if(screenReport) reviewScreen(screenReport,true);};
$("runningDocs").onclick=()=>{if(screenReport) reviewScreen(screenReport,false);};
$("addDocs").onclick=()=>$("materialFiles").click();
$("materialFiles").onchange=e=>{addMaterials([...e.target.files]);e.target.value="";};
$("materials").ondragover=e=>e.preventDefault();
$("materials").ondrop=e=>{ e.preventDefault();if(!busy) pickFiles([...e.dataTransfer.files]); };
