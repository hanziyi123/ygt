"use strict";

// Direct weights always come from the first pass. The second pass only supplies green links.
class LinkNetwork {
  constructor() {
    $("ringView").onclick=()=>this.show(false);
    $("linkView").onclick=()=>this.show(true);
    $("linkFull").onclick=()=>this.expand();
    $("linkIn").onclick=()=>this.zoom(this.scale*1.25);
    $("linkOut").onclick=()=>this.zoom(this.scale/1.25);
    $("linkFit").onclick=()=>this.zoom(1);
    $("linkCanvas").onclick=e=>{
      const node=e.target.closest("[data-rank]");
      if (!node) return;
      const rank=+node.dataset.rank;
      this.focus=this.focus===rank?null:rank;
      this.draw();
    };
    $("linkCanvas").onkeydown=e=>{
      if (e.key==="Enter") e.target.dispatchEvent(new MouseEvent("click",{bubbles:true}));
    };
  }
  load(data) {
    this.data=data;
    this.info=data.intermediate;
    this.focus=null;
    this.scale=1;
    this.svg=null;
    $("linkCanvas").replaceChildren();
    $("linkEvidence").replaceChildren();
    $("linkNotes").textContent="";
    $("graphViews").hidden=!data.config.intermediate;
    $("linkView").disabled=!this.info || !this.info.nodes.length;
    $("linkView").textContent=$("linkTitle").textContent=data.config.processReport?"工艺因果网络图":"中间滞后网络图";
    this.show(false);
    if (!this.info) {
      $("linkSummary").textContent=job===data.id?"中间滞后计算中，可先查看环绕图":"本次没有已完成的中间滞后结果";
      return;
    }
    const {nodes,records,requested}=this.info;
    const direct=new Map(data.records.filter(e=>e.confirmed && e.target===data.config.target).map(e=>[e.source,e]));
    this.rows=nodes.map((name,i)=>({name,i,edge:direct.get(name),incoming:[]}));
    const byName=new Map(this.rows.map(d=>[d.name,d]));
    this.links=records.filter(e=>e.confirmed);
    for (const e of this.links) byName.get(e.target).incoming.push({e,from:byName.get(e.source).i});
    this.time=Radial.timing(data.config);
    $("linkSummary").textContent=!nodes.length?"没有通过检验的父节点，未计算中间滞后":
      "设定前 "+requested+" 名 · 实际 "+nodes.length+" 个父节点 · "+this.links.length+" 条中间连接";
  }
  show(active) {
    if (active && !this.info?.nodes.length) return;
    if ($("linkPanel").classList.contains("large")) this.expand();
    this.active=active;
    $("network").hidden=$("directEdges").hidden=active;
    $("linkPanel").hidden=!active;
    $("ringView").setAttribute("aria-pressed",String(!active));
    $("linkView").setAttribute("aria-pressed",String(active));
    if (active) this.draw();
  }
  expand() {
    const on=$("linkPanel").classList.toggle("large");
    $("linkFull").innerHTML=icon(on?"close":"expand");
    $("linkFull").setAttribute("aria-label",on?"退出全屏":"全屏网络图");
  }
  zoom(scale) {
    this.scale=Math.max(.5,Math.min(5,scale));
    const svg=$("linkCanvas").firstElementChild;
    if (svg) svg.style.width=this.scale*100+"%";
  }
  lag(edge) {
    return this.time.format(edge.lag_minutes || Object.keys(edge.support || {}).map(Number));
  }
  draw() {
    const {nodes,messages,excluded,records}=this.info;
    const blocked=Object.values(excluded).reduce((s,x)=>s+Object.keys(x).length,0);
    const warning=Object.entries(messages).map(([k,v])=>k+" · "+v);
    const rows=this.focus==null ? this.links : this.links.filter(e=>e.target===nodes[this.focus]);
    this.svg=this.render();
    $("linkCanvas").innerHTML=this.svg;
    this.zoom(this.scale);
    $("linkNotes").textContent=(nodes.length<2?"仅有一个父节点，无法检验中间关系。":
      "已检验 "+records.length+" 个方向"+(blocked?"，工艺排除 "+blocked+" 个方向":"")+"。点击父节点查看指向它的中间连边，再次点击显示全部。")+
      (warning.length?" 未完成的节点："+warning.join("；"):"");
    $("linkEvidence").innerHTML='<h3>'+esc(this.focus==null?"中间连边明细":"指向 "+nodes[this.focus]+" 的中间连边")+" · "+rows.length+" 条</h3>"+
      (rows.length?'<div class="scroll"><table><thead><tr><th>来源</th><th>去向</th><th>滞后时间</th><th>去向节点内重要性</th><th>检验结果</th><th>工艺依据</th></tr></thead><tbody>'+
      rows.map(e=>`<tr><td>${esc(e.source)}</td><td>${esc(e.target)}</td><td>${esc(this.lag(e))}</td><td>${percent(e.weight)}</td><td>${esc(e.branch)}</td><td>${esc(e.reason||"—")}</td></tr>`).join("")+
      '</tbody></table></div>':'<p class="small">当前范围没有通过检验的中间连边。</p>');
  }
  render() {
    const cfg=this.data.config,rows=this.rows,n=rows.length;
    const blue="#1064a7",green="#007e70",dark="#113952",gray="#48687e";
    const tag=name=>graph.short[graph.names.indexOf(name)]||name;
    const rank=i=>String(i+1).padStart(2,"0");
    const lag=e=>this.lag(e);
    const box=(x,y,w,h,fill,r=0,stroke="none")=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}" stroke="${stroke}" stroke-width="2"/>`;
    const line=(path,color,width=3)=>`<path d="${path}" stroke="${color}" stroke-width="${width}" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`;
    const route=(x,y,x2)=>line(`M${x} ${y}H${x2}`,"white",10)+line(`M${x} ${y}H${x2}`,green);
    const dot=(x,y,r,c)=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${c}"/>`;
    const arrow=(x,y,c)=>`<path d="M${x} ${y}l-19 -9 3 9 -3 9Z" fill="${c}"/>`;
    const text=(x,y,v,size,color=dark,weight=600,align="middle",width=Infinity)=>{
      const units=Array.from(v).reduce((u,ch)=>u+(/[^\u0000-\u007f]/.test(ch)?1.02:.68),0);
      const px=Math.min(size,width/Math.max(1,units));
      return `<text x="${x}" y="${y}" font-family="${font}" font-size="${px}" text-anchor="${align}" font-weight="${weight}" fill="${color}">${esc(v)}</text>`;
    };
    const x=390+Math.max(260,n*54),right=x+348,tx=right+337+15*n,W=tx+364;
    let h=182;
    const hubs=rows.map(({i})=>({x:61+i*54,ys:[]}));
    const connectors=[];
    const positions=rows.map(({incoming,i})=>{
      const links=incoming.slice().sort((a,b)=>a.from-b.from);
      const half=Math.max(62,Math.ceil(links.length/2)*41+25);
      const y=h+half;
      h+=half*2+42;
      links.forEach(({e,from},k)=>{
        const offset=k-Math.floor(links.length/2);
        const py=y+(offset>=0?offset+1:offset)*41;
        hubs[from].ys.push(py);
        connectors.push({e,from,to:i,py});
      });
      return {y,half};
    });
    const H=Math.max(h+68,570),cy=(H+76)/2;
    if(n===1) positions[0].y=cy;
    const total=rows.reduce((s,d)=>s+d.edge.weight,0);
    let s=box(0,0,W,H,"white")+box(0,0,W,7,dark);
    s+=text(42,60,tag(cfg.target)+"  |  "+$("linkTitle").textContent,32,dark,700,"start",W-595);
    s+=text(W-40,56,"采样间隔 "+this.time.interval+"   /   最大滞后 "+this.time.max,21,gray,500,"end",500);
    s+=line("M44 110h38",blue,5)+text(98,117,"直接指向目标 · "+n+" 条",21,blue,600,"start")+
       line("M355 110h38",green)+text(409,117,"父节点之间 · "+this.links.length+" 条",21,green,600,"start")+
       text(W-40,117,"按目标内重要性降序排列，蓝线越粗，权重越大",20,gray,500,"end",W-740);
    s+=line(`M40 147H${W-40}`,"#dae6ef",2);
    const gap=Math.min(54,Math.max(23,(h-220)/n*.5));
    const targetHalf=Math.max(139,(n-1)*gap/2+44);
    for(const {name,i,edge} of rows) {
      const {y,half}=positions[i],v=i-(n-1)/2,py=cy+v*gap;
      const bend=right+302+Math.abs(v)*24,sg=Math.sign(y-py),r=Math.min(12,Math.abs(y-py)/2);
      const path=`M${right} ${y}H${bend-r}Q${bend} ${y} ${bend} ${y-sg*r}V${py+sg*r}Q${bend} ${py} ${bend+r} ${py}H${tx-15}`;
      const caption=Radial.caption(cfg,name,tag(name));
      const label=lag(edge)+"  ·  "+percent(edge.weight);
      s+=line(path,blue,2.3+6*edge.weight/(rows[0].edge.weight||1))+arrow(tx,py,blue)+
        text(right+143,y-17,label,22,blue,700,"middle",263);
      s+=`<g data-rank="${i}" role="button" tabindex="0"><title>${esc(name+" · "+label)}</title>`+
        box(x,y-half,348,half*2,"#eff6fc",15,this.focus===i?green:"#adcce0")+
        dot(x+34,y,21,blue)+text(x+34,y+7,rank(i),19,"white",700,"middle",35)+
        text(x+201,y+(caption?-7:8),tag(name),24,dark,700,"middle",268)+
        (caption?text(x+201,y+27,String(caption),19,gray,500,"middle",265):"")+"</g>";
    }
    for (const [i,hub] of hubs.entries()) {
      if(!hub.ys.length) continue;
      const ys=[positions[i].y,...hub.ys];
      s+=line(`M${hub.x} ${Math.min(...ys)}V${Math.max(...ys)}`,green);
    }
    hubs.forEach(({x:cx,ys},i)=>{
      if (!ys.length) return;
      const y=positions[i].y;
      s+=route(cx,y,x-3)+dot(cx,y,19,green)+text(cx,y+6,rank(i),18,"white",700,"middle",31)+dot(x-3,y,5,green);
    });
    for (const {e,from,py} of connectors) {
      const cx=hubs[from].x;
      s+="<g><title>"+esc(e.source+" → "+e.target+" · "+lag(e))+"</title>"+
        route(cx,py,x-14)+dot(cx,py,5,green)+arrow(x,py,green)+
        box(x-330,py-16,288,32,"#eff9f6",6)+
        text(x-186,py+6,rank(from)+"  "+tag(e.source)+" · "+lag(e),18,green,600,"middle",273)+"</g>";
    }
    s+=box(tx,cy-targetHalf,325,2*targetHalf,dark,19)+text(tx+162,cy-68,"目标变量",21,"#9adcd6")+
      text(tx+162,cy-18,tag(cfg.target),30,"white",700,"middle",290)+
      text(tx+162,cy+17,cfg.target,18,"#cee4f3",500,"middle",280)+
      line(`M${tx+32} ${cy+43}h260`,"#53768e",1.5)+
      text(tx+162,cy+88,"前 "+n+" 名合计 "+percent(total),21,"#e1eef8");
    s+=line(`M40 ${H-83}H${W-40}`,"#dae6ef",2)+text(42,H-35,
      "绿线标注来源位号和滞后，交叉处没有圆点表示不相连。蓝线保留原始目标内权重。未定位表示尚未确定滞后时间。",19,gray,500,"start",W-84);
    this.width=W;this.height=H;
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${s}</svg>`;
  }
  save(type) {
    return graph.saveSvg(type,this.svg,this.width,this.height);
  }
}
const linkNetwork=new LinkNetwork();
