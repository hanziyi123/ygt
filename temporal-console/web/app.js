"use strict";
const count = n => n.toLocaleString("zh-CN");
const graph = new Network(detail);
let source, current, checking, checkID=0, busy=false, job, valid=false, page=0, messageTimer, poll;
const dialog = $("dialog");

async function api(path, body) {
  const form = body instanceof FormData || body instanceof Blob;
  const options = body === undefined ? {} : {
    method:"POST", headers:form ? {"X-Console":"local"} : {"X-Console":"local","Content-Type":"application/json"},
    body:form ? body : JSON.stringify(body)
  };
  const res=await fetch("/api/"+path,options);
  const data=await res.json().catch(()=>null);
  if (!res.ok || !data) {
    const error=new Error(data?.error || "本机服务响应异常，请检查启动窗口。");
    error.invalid=data?.invalid;
    throw error;
  }
  return data;
}

function notify(text) {
  clearTimeout(messageTimer);
  $("toast").hidden=false;
  $("toast").textContent=text;
  messageTimer=setTimeout(()=>$("toast").hidden=true,5500);
}
function show(title,html) {
  $("dialog-title").textContent=title;
  $("content").innerHTML=html;
  dialog.showModal();
}
function option(name) { return `<option value="${esc(name)}">${esc(name)}</option>`; }
function duration(interval) {
  return interval.replace(/^([\d.]+)(ms|s|min|h|d)$/, (_,n,u)=>n+" "+({ms:"毫秒",s:"秒",min:"分钟",h:"小时",d:"天"})[u]);
}

function controls() {
  const badge=document.querySelector("#report .success");
  const archived=current && (current.config.source==="archive" || current.config.name!==source?.name);
  badge.innerHTML=job ? (job===current?.id ? icon("checkcircle")+"环绕图已完成" : icon("history")+"上次图谱") :
    archived ? icon("history")+"历史图谱" : icon("checkcircle")+"建图完成";
  $("start").disabled=!valid||busy;
  $("reset").disabled=$("config").disabled=busy;
  $("start").hidden=!!job;
  $("stop").hidden=!job;
  $("running").hidden=!job;
  $("runningDocs").hidden=!job || !screenReport || !material;
  document.querySelector("#loaded .success").innerHTML=job ? icon("history")+"正在建图" : icon("checkcircle")+"等待建图";
}
const chosen = new Set();
let target="", pool=[], targetMatches=[], hot=-1, shown=0;
const goal=$("target"), list=$("targetList");
function closeTargets() {
  list.hidden=true;
  goal.value=target;
  goal.setAttribute("aria-expanded","false");
  goal.removeAttribute("aria-activedescendant");
  hot=-1;
}
function drawTargets() {
  list.innerHTML=targetMatches.slice(0,shown).map((n,i)=>
    `<div role="option" id="goal-${i}" data-goal="${i}" aria-selected="${n===target}">${esc(n)}</div>`
  ).join("") || '<div class="empty">没有匹配的位号</div>';
  if (targetMatches.length>shown)
    list.innerHTML+='<button type="button" tabindex="-1" class="more">显示更多位号</button>';
}
function openTargets() {
  const term=goal.value===target ? "" : goal.value.trim().toLowerCase();
  targetMatches=pool.filter(n=>n.toLowerCase().includes(term));
  shown=40;
  hot=-1;
  drawTargets();
  list.hidden=false;
  list.scrollTop=0;
  goal.setAttribute("aria-expanded","true");
}
function setGoal(name) {
  target=name;
  goal.value=name;
  closeTargets();
  refreshCandidates();
  check();
}
goal.onfocus=()=>{goal.select();openTargets();};
goal.onclick=()=>{if (list.hidden) openTargets();};
goal.oninput=()=>{
  const exact=pool.find(n=>n===goal.value);
  if (exact) { setGoal(exact); return; }
  if (target) {
    target="";
    refreshCandidates();
    check();
  }
  openTargets();
};
goal.onkeydown=e=>{
  if (e.key==="Escape") { e.preventDefault();closeTargets();return; }
  if (e.key==="Enter") {
    e.preventDefault();
    if (!list.hidden && (hot>=0 || targetMatches.length===1)) setGoal(targetMatches[Math.max(0,hot)]);
    return;
  }
  if (e.key!=="ArrowDown" && e.key!=="ArrowUp") return;
  e.preventDefault();
  if (list.hidden) openTargets();
  if (!targetMatches.length) return;
  hot=Math.min(targetMatches.length-1,Math.max(0,hot+(e.key==="ArrowDown"?1:-1)));
  if (hot>=shown) { shown+=40;drawTargets(); }
  list.querySelector(".hot")?.classList.remove("hot");
  const el=$("goal-"+hot);
  el.classList.add("hot");
  el.scrollIntoView({block:"nearest"});
  goal.setAttribute("aria-activedescendant",el.id);
};
list.onmousedown=e=>e.preventDefault();
list.onclick=e=>{
  if(e.target.classList.contains("more")) {
    const scroll=list.scrollTop;
    shown+=40;drawTargets();list.scrollTop=scroll;
  } else if(e.target.dataset.goal!==undefined) setGoal(targetMatches[+e.target.dataset.goal]);
};
$("targetToggle").onmousedown=e=>e.preventDefault();
$("targetToggle").onclick=()=>{
  if (!list.hidden) closeTargets();
  else {goal.focus(); goal.select(); openTargets();}
};
document.addEventListener("pointerdown",e=>{
  if (!e.target.closest(".target-field")) closeTargets();
});
goal.onblur=closeTargets;

let matching=[], vars=[], varPage=0, onlySelected=false, previewId=0;
const perPage=40;
function selected() {
  return vars.filter(n=>chosen.has(n));
}
function options() {
  const until=$("until").value;
  return {
    ...materialOptions(),
    ...($("intermediate").checked ? {intermediate:true, topN:$("topN").valueAsNumber} : {}),
    source:source.key, target, columns:selected(), time:$("time").value, includeNamed,
    interval:$("interval").value+$("unit").value, maxlag:$("maxlag").value,
    until:until.length===16 ? until+":00" : until
  };
}

let profile=null, profileId=0, profileTimer, profileError="", includeNamed=false;
let excluded=new Map();
function refreshCandidates() {
  excluded=new Map(Object.entries(profile?.invalid || {}));
  if (!includeNamed) {
    for (const [n,reason] of Object.entries(profile?.named || {})) excluded.set(n,reason);
  }
  excluded.delete(target);
  vars=pool.filter(n=>n!==target && !excluded.has(n));
  for (const n of chosen) if (n===target || excluded.has(n)) chosen.delete(n);
  if (!chosen.size) onlySelected=false;
  $("variables").classList.toggle("long",vars.some(c=>c.length>9));
  $("prepStatus").textContent=profile ? `预处理已排除 ${count(excluded.size)} 列` :
    profileError ? "预处理未完成" : "正在预处理…";
  $("prepDetails").hidden=!profile && !profileError;
  $("prepDetails").textContent=profileError?"重试":"查看明细";
  filterVars();
}
function startProfile(wait=0) {
  const id=++profileId;
  clearTimeout(profileTimer);
  profile=null;
  profileError="";
  refreshCandidates();
  check();
  profileTimer=setTimeout(async()=>{
    const {time,until}=options();
    try {
      const result=await api("preprocess",{source:source.key,time,until});
      if (id!==profileId) return;
      profile=result;
    } catch(e) {
      if (id!==profileId) return;
      profileError=e.message;
    }
    refreshCandidates();
    check(true);
  },wait);
}
function listExclusions() {
  const term=$("prepSearch").value.trim().toLowerCase();
  const groups=new Map();
  for (const [n,reason] of excluded) {
    if (term && !n.toLowerCase().includes(term) && !reason.includes(term)) continue;
    if (!groups.has(reason)) groups.set(reason,[]);
    groups.get(reason).push(n);
  }
  $("prepList").innerHTML=[...groups].sort((a,b)=>b[1].length-a[1].length).map(([reason,names])=>
    `<details ${term?"open":""}><summary>${esc(reason)}　${count(names.length)} 列</summary>
       <ul>${names.map(n=>"<li>"+esc(n)+"</li>").join("")}</ul></details>`
  ).join("") || (term?"没有匹配的排除项。":"当前没有排除项。");
}
$("prepDetails").onclick=()=>{
  if (profileError) {startProfile();return;}
  if (!profile) return;
  show("预处理明细",`
    <label id="prepOptions"><input type="checkbox" id="filterNames" ${includeNamed?"":"checked"}>
      按列名排除标识列和设定值</label>
    <p>标识列包括序号、位号等。名称以 .SV、.SP 等结尾的列按设定值处理。始终排除建图期内全空、恒定、含无穷值和非数值的候选。目标变量单独校验，原始文件保持不变。</p>
    <input type="search" id="prepSearch" aria-label="搜索排除项" placeholder="搜索列名或排除原因">
    <div id="prepList"></div>`);
  $("filterNames").onchange=e=>{
    includeNamed=!e.target.checked;
    refreshCandidates();
    listExclusions();
    check();
  };
  $("prepSearch").oninput=listExclusions;
  listExclusions();
};

function variables() {
  const numeric=new Set(source.numeric);
  const allowed=source.columns.filter(c=>c!==$("time").value && c.trim() && !c.includes("|"));
  const priority=c=>numeric.has(c) ? (/\.PV$/i.test(c)?0:1) : 2;
  pool=allowed.sort((a,b)=>priority(a)-priority(b));
  target=source.key==="demo" && pool.includes("state") ? "state" : "";
  goal.value=target;
  closeTargets();
  chosen.clear();
  includeNamed=false;
  if (source.key==="demo") pool.filter(c=>c!==target && numeric.has(c)).forEach(n=>chosen.add(n));
  $("query").value="";
  onlySelected=false;
  startProfile();
}
const compactTag=s=>s.normalize("NFKC").toLowerCase().replace(/[\s._/\\-]/g,"");
let candidateIndex=-1;
function filterVars() {
  const terms=$("query").value.trim().split(/[\s,，、;；]+/).filter(Boolean).map(compactTag).filter(Boolean);
  matching=vars.filter(n=>(!onlySelected||chosen.has(n)) &&
    (!terms.length || terms.some(t=>compactTag(n).includes(t))));
  $("matchCount").hidden=!terms.length;
  $("matchCount").textContent="匹配 "+count(matching.length)+" 项 · ↑↓ 定位，回车勾选或取消";
  varPage=0;
  renderVars();
}
function shownVars() {
  return matching.slice(varPage*perPage,(varPage+1)*perPage);
}
function updateSelection() {
  const visible=shownVars();
  $("count").textContent=chosen.size+" / "+vars.length;
  const clear=matching.length>0 && matching.every(n=>chosen.has(n));
  const filtered=$("query").value.trim().length>0;
  $("toggleAll").disabled=!matching.length;
  $("toggleAll").textContent=filtered ? (clear?"取消匹配":"全选匹配") : (clear?"取消全选":"全选");
  $("toggleAll").title=(clear?"取消选中":"选中")+"所有页的 "+count(matching.length)+" 个"+(filtered?"匹配项":"候选变量");
  $("togglePage").hidden=matching.length<=perPage;
  $("togglePage").textContent=visible.every(n=>chosen.has(n)) ? "取消本页" : "全选本页";
  $("onlySelected").textContent=onlySelected?"显示全部":"只看已选";
  $("clearChoices").disabled=!chosen.size;
  $("targetState").textContent=target ? "已选目标" : "单选";
  const columns=previewInputs();
  const summary=chosen.size ? "已选候选 "+chosen.size+" 个"+(screenReport?" · 工艺筛选保留 "+columns.length+" 个":"")+"　"+
    columns.slice(0,10).join("、")+(columns.length>10?" …":"") : "请勾选至少一个候选影响变量";
  $("selection").innerHTML=(target ? `<strong>目标变量　${esc(target)}</strong>` :
    "<strong>请先在「时间列」下方搜索并选定一个目标变量</strong>")+"<br>"+esc(summary);
}
function renderVars() {
  candidateIndex=-1;
  $("variables").innerHTML=shownVars().map(c=>`<label title="${esc(c)}"><input type="checkbox" value="${esc(c)}" ${chosen.has(c)?"checked":""}><span>${esc(c)}</span></label>`).join("") || '<span class="empty">没有匹配的变量</span>';
  $("variables").scrollTop=0;
  $("varPage").hidden=matching.length<=perPage;
  $("varPrev").disabled=varPage===0;
  $("varNext").disabled=(varPage+1)*perPage>=matching.length;
  $("varInfo").textContent=`${varPage+1} / ${Math.ceil(matching.length/perPage)} 页 · ${matching.length} 项`;
  updateSelection();
}
$("query").oninput=filterVars;
$("query").onkeydown=e=>{
  if (e.isComposing) return;
  if (e.key==="Escape") {
    e.preventDefault();$("query").value="";filterVars();return;
  }
  if (!["Enter","ArrowUp","ArrowDown"].includes(e.key)) return;
  e.preventDefault();
  if (!matching.length) return;
  if (e.key==="Enter") {
    const i=candidateIndex<0?0:candidateIndex;
    $("variables").querySelectorAll("input")[i].click();
    return;
  }
  const delta=e.key==="ArrowDown"?1:-1;
  const next=Math.min(matching.length-1,Math.max(0,varPage*perPage+candidateIndex+delta));
  if (Math.floor(next/perPage)!==varPage) { varPage=Math.floor(next/perPage);renderVars(); }
  candidateIndex=next%perPage;
  $("variables").querySelector(".hot")?.classList.remove("hot");
  const label=$("variables").querySelectorAll("label")[candidateIndex];
  label.classList.add("hot");
  label.scrollIntoView({block:"nearest"});
};
$("varPrev").onclick=()=>{ varPage--;renderVars(); };
$("varNext").onclick=()=>{ varPage++;renderVars(); };
$("onlySelected").onclick=()=>{ onlySelected=!onlySelected;$("query").value="";filterVars(); };
$("clearChoices").onclick=()=>{ chosen.clear(); onlySelected=false;filterVars();check(); };
$("variables").onchange=e=>{
  if (e.target.checked) chosen.add(e.target.value);
  else chosen.delete(e.target.value);
  if (onlySelected) filterVars();
  check();
};
function showSource() {
  $("loaded").hidden=false;
  $("report").hidden=true;
  $("fileMeta").innerHTML=`<span>${icon("db")}${esc(source.name)}</span><span>${count(source.rows)} 行 × ${count(source.columns.length)} 列</span>`+
    (source.first?`<span>${esc(source.first)} 至 ${esc(source.last)}</span><span>间隔 ${esc(duration(source.interval))}</span>`:"");
  updateSelection();
}
function previewInputs() {
  return screenReport ? selected().filter(n=>Object.hasOwn(screenReport.kept,n)) : selected();
}
async function updatePreview(popup=false) {
  const id=++previewId;
  const time=$("time").value;
  const allPV=vars.filter(c=>/\.PV$/i.test(c));
  const picked=target ? [target,...previewInputs()] : previewInputs();
  const cols=picked.length ? picked : allPV.length ? allPV : vars;
  const view=cols.slice(0,12);
  const dest=popup ? $("content") : $("sample");
  if (!view.length) {
    if (popup) show("数据预览","没有可预览的测量列。");
    else dest.textContent="没有可预览的测量列。";
    return;
  }
  if (popup) show("数据预览","<p>正在读取所选列…</p>");
  else dest.innerHTML="<p>正在读取测量值…</p>";
  try {
    const part=await api("preview",{source:source.key,time,columns:view});
    if (previewId!==id || (popup && (!dialog.open || $("dialog-title").textContent!=="数据预览"))) return;
    const note=(screenReport?"工艺筛选后的训练输入":picked.length?"已选测点":"尚未选择测点，预览文件中的测量列")+
      (cols.length>view.length ? "，仅展示前 "+view.length+" 列":"")+
      "。从第 "+count(part.start+1)+" 行显示，空值以 — 标示。";
    dest.innerHTML=`<p>${esc(note)}</p><div class="scroll"><table>
      <thead><tr>${part.columns.map(n=>n===target ? `<th class="goal">目标 · ${esc(n)}</th>` : `<th>${esc(n)}</th>`).join("")}</tr></thead>
      <tbody>${part.rows.map(r=>"<tr>"+r.map(v=>v===null?'<td class="missing">—</td>':`<td>${esc(v)}</td>`).join("")+"</tr>").join("")}</tbody>
      </table></div>`;
  } catch(e) { if (id===previewId) dest.textContent=e.message; }
}
function check(keepReport=false) {
  clearTimeout(checking);
  screenReport=null;
  previewId++;
  const id=++checkID, cfg=options();
  updateSelection();
  const steps=Number(cfg.maxlag)*Number($("interval").value);
  $("span").textContent=steps>0 ? "对应 "+duration(+steps.toFixed(6)+$("unit").value) : "";
  $("inferred").textContent=source.first && cfg.interval===source.interval && cfg.time===source.time ? "自动识别" : "";
  valid=false;
  controls();
  $("check").classList.remove("error");
  $("wideNote").hidden=!profile || cfg.columns.length<=perPage;
  if (!job && !keepReport) showSource();
  if (cfg.intermediate && (!Number.isSafeInteger(cfg.topN) || cfg.topN<1)) {
    $("check").classList.add("error");
    $("check").textContent="取前 N 名必须填写正整数。";
    return;
  }
  if (!readyDocs(cfg)) {
    $("sample").textContent="工艺资料核对完成后将更新预览。";
    $("check").textContent="请先完成工艺资料识别，或移除资料后使用纯数据分析。";
    return;
  }
  if (!profile) {
    $("check").textContent=profileError || "正在自动筛选候选变量…";
    $("check").classList.toggle("error",!!profileError);
    return;
  }
  if (target && Object.hasOwn(profile.invalid,target)) {
    $("check").classList.add("error");
    $("check").textContent=`目标变量 ${target} 在建图期内${profile.invalid[target]}，请更换目标或调整截止时间。`;
    if (!$("loaded").hidden) checking=setTimeout(()=>updatePreview(),350);
    return;
  }
  if (!vars.length) {
    $("check").textContent="预处理后没有可用的候选变量，请查看明细。";
    if (!$("loaded").hidden) checking=setTimeout(()=>updatePreview(),350);
    return;
  }
  if (!target || cfg.columns.length<1) {
    $("check").textContent=target ? "请勾选至少一个候选影响变量。" : "请选择一个目标变量。";
    if (!$("loaded").hidden) checking=setTimeout(()=>updatePreview(),350);
    return;
  }
  $("check").textContent=cfg.columns.length>perPage ? "正在分批校验 "+count(cfg.columns.length)+" 个候选变量…" : "正在校验数据…";
  checking=setTimeout(async()=>{
    try {
      if (cfg.process) {
        const report=await api("process/screen",cfg);
        if (id!==checkID) return;
        showScreenCount(report);
        if (!Object.keys(report.kept).length) throw new Error("工艺筛选后没有可用候选，请调整筛选明细。");
      }
      const result=await api("check",cfg);
      if (id!==checkID) return;
      if (result.processReport) showScreenCount(result.processReport);
      if (result.excluded) {
        Object.assign(profile.invalid,result.excluded);
        refreshCandidates();
      }
      valid=true;
      $("check").innerHTML=icon("checkcircle")+`<span>有效时刻 ${count(result.valid)} 个 · 缺失 ${count(result.missing)} 行</span>`;
    } catch (e) {
      if (id!==checkID) return;
      $("check").classList.add("error");
      $("check").innerHTML=icon("info")+"<span>"+esc(e.message)+"</span>";

    }
    controls();
    if (!$("loaded").hidden) updatePreview();
  },400);
}
function configure(data) {
  resetDocs();
  setIntermediate(false,7);
  source=data;
  $("fname").textContent=data.name;
  $("shape").textContent=`${count(data.rows)} 行 × ${data.columns.length} 列`;
  $("time").innerHTML=data.columns.map(option).join("");
  $("time").value=data.time;
  const split=data.interval.match(/^([\d.]+)(ms|s|min|h|d)$/);
  $("interval").value=split?.[1]||1;
  $("unit").value=split?.[2]||"min";
  $("maxlag").value=6;
  $("until").value=data.last.includes(".") ? "" : data.last.replace(" ","T").replace(/([+-]\d\d:\d\d)$/, "");
  $("use-demo").hidden=data.key==="demo";
  variables();
}
async function choose(file,docs=[]) {
  if (busy) return;
  busy=true;
  controls();
  const previous=$("shape").textContent;
  $("uploadError").hidden=true;
  if (file) $("shape").textContent="正在读取文件…";
  try {
    const fd=new FormData();
    if (file) fd.append("file",file);
    configure(file ? await api("upload",fd) : await api("demo"));
    if (docs.length) await addMaterials(docs);
    if (!file) await load("demo");
    else notify("数据已载入，请先选择目标变量和候选影响变量。");
  } catch(e) {
    $("shape").textContent=previous;
    $("uploadError").hidden=false;
    $("uploadError").textContent="导入失败。"+e.message;
  }
  finally { busy=false; controls(); }
}

$("choose").onclick=()=>$("upload").click();
$("upload").onchange=e=>{ pickFiles([...e.target.files]); e.target.value=""; };
$("choose").ondragover=e=>{ e.preventDefault(); $("choose").classList.add("hover"); };
$("choose").ondragleave=()=>$("choose").classList.remove("hover");
$("choose").ondrop=e=>{
  e.preventDefault();
  $("choose").classList.remove("hover");
  pickFiles([...e.dataTransfer.files]);
};
$("reset").onclick=()=>configure(source);
$("use-demo").onclick=()=>choose();
$("time").onchange=()=>{
  $("until").value="";
  variables();
};
function toggleGroup(names) {
  if (!names.length) return;
  const remove=names.every(n=>chosen.has(n));
  for (const name of names) {
    if (remove) chosen.delete(name);
    else chosen.add(name);
  }
  if (onlySelected) {
    if (!chosen.size) onlySelected=false;
    filterVars();
  } else renderVars();
  check();
}
$("toggleAll").onclick=()=>toggleGroup(matching);
$("togglePage").onclick=()=>toggleGroup(shownVars());
function setIntermediate(enabled,n) {
  $("intermediate").checked=enabled;
  if (n!=null) $("topN").value=n;
  $("topN").disabled=$("midRank").hidden=!enabled;
  $("midHint").textContent=enabled ?
    "仅在入选父节点间加算，耗时增加。通过数不足时取全部，少于 2 个时无中间连边。" :
    "默认只生成环绕图。勾选后加算父节点之间的滞后关系。";
}
$("intermediate").onchange=()=>{setIntermediate($("intermediate").checked);check(true);};
$("lessN").onclick=()=>{ $("topN").stepDown();check(true); };
$("moreN").onclick=()=>{ $("topN").stepUp();check(true); };
$("config").oninput=e=>{
  if (e.target.id==="until") startProfile(450);
  else if (e.target.id==="topN") check(true);
  else if (["interval","unit","maxlag"].includes(e.target.id)) check();
};
$("entire").onclick=()=>{ $("until").value=""; startProfile(); };
$("plus").onclick=()=>{ $("maxlag").stepUp(); check(); };
$("minus").onclick=()=>{ $("maxlag").stepDown(); check(); };
$("preview").onclick=()=>updatePreview(true);
$("updatePreview").onclick=()=>updatePreview();
function pill(e) {
  return `<span class="pill ${e.confirmed?"":e.candidate?"warn":"muted"}">${esc(e.status)}</span>`;
}
function pvalue(v) {
  return v<.0001 ? v.toExponential(2) : v.toFixed(4);
}
function detail(e) {
  document.querySelectorAll("[data-row]").forEach(tr=>tr.classList.toggle("current",+tr.dataset.row===e?.i));
  if (!e) {
    $("detail").innerHTML='<h3>连边详情</h3><p class="empty">当前没有可显示的连边。<br>可在下方查看全部检验结果。</p>';
    return;
  }
  const folds = [1,2,3,4,5];
  const support = Object.entries(e.support).map(([lag,hits])=>`<b>${esc(lag)} 步</b>`+
    folds.map(f=>`<span title="第 ${f} 段${hits.includes(f)?'改善':'无改善'}" class="${hits.includes(f)?'hit':''}"></span>`).join("")).join("");
  const branch=(name,gain,p,pass)=>`<tr><td>${name}</td><td>${percent(gain)}</td>
    <td class="${pass?'pass':''}">${pvalue(p)}</td></tr>`;
  $("detail").innerHTML=`
    <div class="between"><h3>连边详情</h3>${pill(e)}</div>
    <div class="pair ${e.source.length+e.target.length>20?'long':''}">
      <span>${esc(e.source)}</span>${icon("arrow")}<span>${esc(e.target)}</span>
    </div>
    <div class="detail-nums">
      <div><small>入边权重</small><strong>${e.confirmed ? percent(e.weight) : "—"}</strong></div>
      <div><small>滞后（步）</small><strong class="${e.lag_label.length>11?'long':''}">${esc(e.lag_label)}</strong></div>
    </div>
    <div class="between"><h4>模型检验</h4><span class="small">${esc(e.branch)}</span></div>
    <table><thead><tr><th>模型</th><th>增益</th><th>校正 p 值</th></tr></thead>
      <tbody>${branch("线性",e.lin,e.adj1,e.linear)}${branch("联合",e.joint,e.adj2,e.joint_ok)}</tbody></table>
    <div class="between caption"><h4>滞后支持窗口</h4><span class="small">共 5 段</span></div>
    ${support?`<div class="support"><b></b>${folds.map(n=>"<b>"+n+"</b>").join("")}${support}</div>`:
      '<p class="empty">暂无定位到的滞后步</p>'}`;
}
function table(reset=true) {
  if (reset) page=0;
  const term=$("search").value.trim().toLowerCase();
  const status=$("status").value;
  const list=graph.edges.filter(e=>(!status||status===e.status) &&
    (e.source.toLowerCase().includes(term)||e.target.toLowerCase().includes(term)));
  $("total").textContent=list.length+" 条";
  $("rows").innerHTML=list.slice(page*12,page*12+12).map(e=>`
    <tr ${e.candidate?'data-row="'+e.i+'" tabindex="0"':''} class="${e.i===graph.selected?'current':''}">
      <td>${esc(e.source)}</td><td>${esc(e.target)}</td>
      <td>${esc(e.branch)}</td><td>${e.confirmed?percent(e.weight):"—"}</td>
      <td>${esc(e.lag_label)}</td><td>${pill(e)}</td>
    </tr>`).join("")||'<tr><td class="empty" colspan="6">没有匹配的连边</td></tr>';
  const pages=Math.ceil(list.length/12);
  $("pager").innerHTML=pages<=1?"":`<button data-step="-1" ${page===0?"disabled":""}>上一页</button>
    ${page+1} / ${pages}<button data-step="1" ${page===pages-1?"disabled":""}>下一页</button>`;
}
$("search").oninput=$("status").onchange=()=>table();
$("pager").onclick=e=>{ if(e.target.dataset.step){ page+=Number(e.target.dataset.step);table(false); } };
$("rows").onclick=e=>{
  const tr=e.target.closest("[data-row]");
  if (!tr) return;
  graph.find(+tr.dataset.row);
  $("network").scrollIntoView({block:"center",behavior:"smooth"});
};
$("rows").onkeydown=e=>{if(e.key==="Enter") e.target.click();};
async function load(uid) {
  current=await api("result/"+uid);
  const cfg=current.config;
  $("loaded").hidden=true;
  $("report").hidden=false;
  $("meta").innerHTML=(cfg.processReport ? '<button class="link" id="savedDocs">工艺约束 · 查看依据</button>' : '<span>纯数据分析</span>')+`<span>${icon("db")}${esc(cfg.name)}</span>
    <span>${icon("calendar")}${esc(cfg.first)} 至 ${esc(cfg.last)}</span>
    <span>${icon("clock")}间隔 ${esc(duration(cfg.interval))} · 最大滞后 ${cfg.maxlag} 步</span>`;
  if (cfg.processReport) $("savedDocs").onclick=()=>reviewScreen(cfg.processReport,false);
  const n=current.records.filter(e=>e.confirmed).length;
  $("metrics").innerHTML=[
    ["pulse","有效时刻",cfg.valid],["network","测量变量",current.nodes.length],
    ["link","通过连边",n],["dots","候选连边",current.records.filter(e=>!e.confirmed&&e.candidate).length]
  ].map(([symbol,label,num])=>`<div class="metric"><div class="tile">${icon(symbol)}</div>
    <div><small>${label}</small><strong>${count(num)}</strong></div></div>`).join("");
  $("search").value="";
  $("status").value=n?"通过":"";
  linkNetwork.load(current);
  graph.load(current);
  controls();
  table();
  sessionStorage.setItem("network",uid);
}

function expand() {
  const large=$("network").classList.toggle("large");
  $("expand").innerHTML=icon(large?"close":"expand");
  $("expand").title=large?"退出全屏":"全屏查看";
  $("expand").setAttribute("aria-label",$("expand").title);
}
$("expand").onclick=expand;
document.onkeydown=e=>{
  if(e.key==="Escape" && $("network").classList.contains("large")) expand();
  if(e.key==="Escape" && $("linkPanel").classList.contains("large")) linkNetwork.expand();
};
function menu(open) {
  $("formats").hidden=!open;
  $("download").setAttribute("aria-expanded",open);
}
$("download").onclick=()=>menu($("formats").hidden);
document.addEventListener("click",e=>{ if(!e.target.closest(".export")) menu(false); });
for(const type of ["svg","png"]) $(type).onclick=async()=>{
  menu(false);
  try { await (linkNetwork.active ? linkNetwork : graph).save(type); }
  catch(e) { notify("图片导出失败，请重试。"+e.message); }
};
$("history").onclick=async()=>{
  try {
    const records=await api("history");
    show("历史记录",records.map(r=>`
      <button class="record ${current?.id===r.id?"chosen":""}" data-id="${esc(r.id)}">
        <span><strong>${esc(r.name)}</strong>　${r.id==="demo"?"内置示例":esc(r.created)}
        <small>${r.processReport?"工艺约束":"纯数据"}　${r.target ? "目标 "+esc(r.target)+"　" : "全图　"}${r.columns.length} 个变量　间隔 ${esc(duration(r.interval))}　最大滞后 ${r.maxlag} 步${r.intermediate?"　中间滞后 · 前 "+r.topN+" 名":""}　有效时刻 ${count(r.valid)} 个</small></span>
        ${current?.id===r.id?'<span class="pill">当前图谱</span>':icon("next")}</button>`).join("")+
      "<small>点击记录查看已生成的网络图。左侧建图配置保留当前所选数据。</small>");
  } catch(e) { notify(e.message); }
};
$("content").onclick=async e=>{
  const btn=e.target.closest("[data-id]");
  if (!btn) return;
  dialog.close();
  try { await load(btn.dataset.id); $("work").click(); }
  catch(e) { notify(e.message); }
};
$("close").onclick=()=>dialog.close();
dialog.onclick=e=>{ if(e.target===dialog) dialog.close(); };
$("work").onclick=()=>window.scrollTo({top:0,behavior:"smooth"});
$("help").onclick=()=>show("使用说明",`
 <h3>1　选择数据</h3>
 <p>在左侧更换或拖入 CSV、Parquet 文件，预览从首个含测量值的行开始，展示最多 10 行。确认时间列，在「目标变量」中按位号搜索、单选一个目标，再勾选至少一个候选影响变量。「全选」覆盖所有分页，搜索后「全选匹配」只处理符合搜索条件的候选。「全选本页」仅处理当前页。预处理会排除序号、位号、设定值和不可用列。在「查看明细」可以查看原因，或关闭按列名排除。目标的历史自动参与建图。Parquet 支持时间索引。优先选择 .PV 测量值，避免把未来标签作为输入。</p>
 <h3>2　设置建图区间</h3>
 <p>只选数据时使用纯数据分析。可同时选择数据、含位号表或流向的文字 PDF 和一张 DCS 图，也可以在「工艺资料」中补传两份文件。系统本地识别图中文字并核对共同位号。训练前请查看「筛选明细」，核对别名和工艺依据。未识别的管线、反馈与跨区关系可手动补充。移除资料或更换数据会清空本次约束。</p>
 <p>采样间隔按最常见的时间差推断，请按实际记录确认。最大滞后按采样步计，例如 30 秒采样时 6 步对应 3 分钟。截止时间留空会使用全部数据，请将需要留出的未来数据排除在建图期外。</p>
 <p>缺口保留为空。当前行及之前最大滞后范围内每行的所选变量都完整，才计作一个有效时刻。至少需要 400 个有效时刻。选择更多测量变量会增加计算时间和内存占用。</p>
 <h3>3　生成网络图</h3>
 <p>默认只生成环绕重要性图。勾选「中间滞后」可设置取前 N 名，默认 7 名。第一阶段照常检验全部入选候选指向目标的关系，完成后立即保存环绕图。第二阶段只对权重前 N 名的父节点逐一建图，有工艺资料时按每个去向重新筛选。节点越多，等待时间越长。</p>
 <p>在旧版全图中点击有入边的节点可聚焦目标，再次点击恢复全图。可以拖动节点和空白画布，使用缩放按钮调整视野。图上可能简写测点名称，悬停或查看连边详情可读全称。密集网络请按目标变量查看。</p>
 <h3>4　阅读连边并出图</h3>
 <p>环绕图从正上方按重要性顺时针排列，默认选中权重最大的连边。连边明细按同样的顺序排列，未通过检验的变量排在后面。拖动节点后，点击「恢复初始布局」可恢复排序。</p>
 <p>点击箭头或连边明细查看模型检验。线性或联合分支增益为正且校正 p 值不超过 0.05 才能通过。入边权重取通过分支中较高的增益，按同一目标归一化。支持窗口中着色表示该段有改善，滞后定位仅用于诊断。结果不能直接认定物理因果。</p>
 <p>「导出图片」将 PNG 或 SVG 保存到操作台目录的「导出图片」文件夹，保留筛选、布局和标注模式，导出完整画布。历史记录可切换已生成的图谱，左侧配置用于下一次建图。启用中间滞后后可切换两种视图，导出当前视图。</p>`);

async function refresh(state) {
  clearTimeout(poll);
  if(state.state==="running") {
    job=state.id; busy=true;
    $("runName").textContent=(state.mode==="process"?"工艺约束":"纯数据")+"建图 · "+state.name+"　目标 "+state.target;
    $("elapsed").textContent=state.seconds+" 秒";
    $("bar").style.width=state.progress+"%";
    $("stage").textContent=state.stage;
    if(state.directReady && current?.id!==state.id) await load(state.id);
    poll=setTimeout(pollJob,1200);
  } else {
    job=null;busy=false;
    if (state.state==="finished") {
      await load(state.id);
      notify("建图完成，已保存至历史记录。");
    } else if (state.state==="cancelled") {
      if (state.directReady) await load(state.id);
      notify(state.directReady?"已停止中间滞后计算，环绕图已保留。":"已停止建图。");
    }
    else if (state.state==="failed") show("建图未完成","<p>"+esc(state.error)+"</p>");
  }
  controls();
}
async function pollJob() {
  try { await refresh(await api("job")); }
  catch(e) {
    $("stage").textContent="状态查询失败，正在重试…";
    poll=setTimeout(pollJob,3500);
  }
}
$("form").onsubmit=async e=>{
  e.preventDefault();
  if(!valid || busy) return;
  busy=true;controls();
  try {
    const state=await api("run",options());
    await refresh(state);
    $("running").scrollIntoView({block:"center",behavior:"smooth"});
  } catch(e) { busy=false;controls();notify(e.message); }
};
$("stop").onclick=async()=>{
  if (!job) return;
  clearTimeout(poll);
  try { await refresh(await api("cancel/"+job,{})); }
  catch(e) { notify(e.message);pollJob(); }
};

async function init() {
  try {
    const [data, state]=await Promise.all([api("source"),api("job")]);
    configure(data);
    const resume=data.resumeConfig;
    if (resume && (state.state==="idle" || resume.id===state.id)) {
      $("time").value=resume.time;
      const span=resume.interval.match(/^([\d.]+)(ms|s|min|h|d)$/);
      if (span) { $("interval").value=span[1]; $("unit").value=span[2]; }
      $("maxlag").value=resume.maxlag;
      setIntermediate(!!resume.intermediate,resume.topN??7);
      $("until").value=resume.until.replace(" ","T");
      variables();
      chosen.clear();
      includeNamed=!!resume.includeNamed;
      for (const n of resume.columns) if (n!==resume.target) chosen.add(n);
      if (resume.material && (state.state==="running" || sessionStorage.getItem("removedDocs")!==resume.id))
        restoreMaterials(resume);
      setGoal(resume.target);
      if (state.state==="finished") {await load(state.id);return;}
      if (state.state==="idle") {await load(resume.id);return;}
    }
    const saved=sessionStorage.getItem("network");
    const uid=state.state==="finished" && !saved ? state.id : saved || "demo";
    if(data.key==="demo") {
      try { await load(uid); } catch(e) { if (uid==="demo") throw e; await load("demo"); }
    }
    if (state.state==="running") await refresh(state);
  } catch(e) { notify("无法打开操作台。"+e.message); }
}
init();
