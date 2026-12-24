"use strict";

// A target view is derived entirely from the loaded graph. The page and both
// export formats use the same layout, including any manual card positions.
const Radial = (() => {
const font='Microsoft YaHei, sans-serif',latin='Segoe UI, Arial, sans-serif';
const t=(x,y,v,size,fill='#152e43',weight=400,anchor='start',face=font,attr='')=>`<text x="${x}" y="${y}" font-family="${face}" font-size="${size}" font-weight="${weight}" text-anchor="${anchor}" fill="${fill}" ${attr}>${esc(v)}</text>`;
const box=(x,y,w,h,r,fill,attr='')=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}" ${attr}/>`;
const circle=(x,y,r,fill,attr='')=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" ${attr}/>`;
const path=(d,c,w,attr='')=>`<path d="${d}" fill="none" stroke="${c}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" ${attr}/>`;
const clock=(x,y,c)=>circle(x,y,8.5,'none',`stroke="${c}" stroke-width="1.8"`)+path(`M${x} ${y-4.7} v5 l3.4 2`,c,1.7);

const labels = ["线性与联合均通过","仅线性通过","仅联合通过","候选"];
const colors = ["#008376","#7852be","#2269c4","#bf720f"];
const measure = document.createElement("canvas").getContext("2d");
function fit(x,y,value,width,size,fill,weight=600,anchor="start",face=font) {
  measure.font = weight+" "+size+"px "+face;
  const actual = measure.measureText(value).width;
  return t(x,y,value,Math.min(size,size*width/Math.max(1,actual)),fill,weight,anchor,face);
}

function timing(cfg) {
  const m = /^(\d+(?:\.\d+)?)(ms|s|min|h|d)$/i.exec(cfg.interval);
  const unit = m ? ({ms:"毫秒",s:"秒",min:"分钟",h:"小时",d:"天"})[m[2].toLowerCase()] : "步";
  const time = n => +(n*(m ? +m[1] : 1)).toFixed(8);
  // The legacy lag_minutes field contains sample offsets, as do the support keys.
  function format(steps) {
    if (!steps.length) return "未定位";
    const spans = [];
    for (let i=0; i<steps.length; i++) {
      const start = steps[i];
      while (steps[i+1] === steps[i]+1) i++;
      spans.push(start===steps[i] ? time(start) : time(start)+"–"+time(steps[i]));
    }
    return spans.join("、")+" "+unit;
  }
  return {format,interval:m ? format([1]) : cfg.interval || "未知",max:format([+cfg.maxlag])};
}

function caption(cfg,full,tag) {
  const report=cfg.processReport;
  const name=cfg.variableNames?.[full] || report?.names?.[full];
  const match=full===cfg.target ? report?.targetMatch : report?.matches?.[full];
  const context=report?.kept?.[full]?.split(/[（(]PDF/i)[0];
  const alias=match?.split(" · ")[0];
  if (name || context) return name || context;
  if (alias && alias.replace(/[-_]/g,"")!==tag.replace(/[-_]/g,"")) return "工艺位号 "+alias;
  return full!==tag ? full : "";
}

return class Radial {
  static timing(cfg) { return timing(cfg); }
  static caption(cfg,full,tag) { return caption(cfg,full,tag); }
  constructor(graph,focus,old) {
    this.graph=graph;
    this.focus=focus;
    const cfg=graph.data.config;
    this.time=timing(cfg);
    this.nodes=graph.visible.map((edge,i)=>{
      const steps=[...new Set((edge.lag_minutes || Object.keys(edge.support || {})).map(Number))]
        .filter(Number.isFinite).sort((a,b)=>a-b);
      const tag=graph.short[edge.from];
      return {edge,tag,steps,rank:i+1,lag:this.time.format(steps),
        label:caption(cfg,edge.source,tag),color:colors[kind(edge)]};
    });
    this.count=this.nodes.filter(d=>d.edge.confirmed).length;
    const n=this.nodes.length;
    this.cw=264;
    this.ch=116;
    // Reserve room for long, non-contiguous lag lists.
    measure.font="600 18px "+font;
    for (const d of this.nodes) this.cw=Math.max(this.cw,Math.ceil(measure.measureText(d.lag).width)+145);
    const angles=this.nodes.map((d,i)=>2*Math.PI*i/n);
    const unit=angles.map(a=>({x:Math.sin(a),y:-Math.cos(a)}));
    let rx=Math.max(445,this.cw/2+300,46*n), ry=Math.max(318,32*n);
    // Adjacent rectangles must be separated on at least one axis.
    let scale=1;
    if (n>1) unit.forEach((p,i)=>{
      const q=unit[(i+1)%n];
      scale=Math.max(scale,Math.min((this.cw+10)/(rx*Math.abs(q.x-p.x)),
        (this.ch+10)/(ry*Math.abs(q.y-p.y))));
    });
    this.rx=rx=Math.ceil(rx*scale);
    this.ry=ry=Math.ceil(ry*scale);
    const w=graph.viewW=Math.max(1240,rx*2+this.cw+64);
    const h=graph.viewH=2*ry+this.ch+236;
    const cx=this.cx=w/2, cy=this.cy=h/2+27;
    graph.points=new Map([[focus,{x:cx,y:cy}]]);
    this.nodes.forEach(({edge},i)=>{
      const pos=old?.points.get(edge.from);
      graph.points.set(edge.from,pos ? {x:pos.x*w/old.w,y:pos.y*h/old.h} :
        {x:cx+rx*unit[i].x,y:cy+ry*unit[i].y});
    });
    this.groups=labels.map((label,k)=>({label,color:colors[k],count:this.nodes.filter(d=>kind(d.edge)===k).length}));
  }

  head() {
    const W=this.graph.viewW,H=this.graph.viewH;
    const cfg=this.graph.data.config,mode=cfg.processReport || cfg.mode==="process" ? "工艺约束分析" : "纯数据分析";
    let h=box(0,0,W,H,0,"#f3f7fa")+box(0,0,W,112,0,"white")+box(0,111,W,1,0,"#dbe4eb")+box(31,27,6,61,3,"#008376");
    h+=t(54,51,"父节点重要性与滞后时间",32,"#102c43",700)+
      t(55,86,mode+"  /  从正上方开始，按重要性顺时针排列",18,"#526c80");
    let x=W-766;
    h+=t(x,44,"检验结果",18,"#587184");
    for(const [i,g] of this.groups.entries()){
      if (i===3 && !g.count) continue;
      h+=circle(x+7,78,7,g.color)+t(x+22,84,g.label+"  "+g.count,17,"#263e54",600);
      x+=[199,146,146,90][i];
    }
    return h+path("M"+(W-173)+" 31 V85","#dce5ec",1.5)+t(W-150,44,"采样间隔",18,"#587184")+
      fit(W-150,84,this.time.interval+" / 步",135,21,"#19394f",700);
  }

  hub() {
    const {cx,cy,graph,focus,count}=this;
    const tag=graph.short[focus],name=caption(graph.data.config,graph.names[focus],tag);
    let v=circle(cx,cy,171,"#e5edf6")+circle(cx,cy,163,"#fff")+circle(cx,cy,154,"#132e48");
    v+=t(cx,cy-79,"目标变量",20,"#a6e2de",600,"middle",font,'letter-spacing="3"');
    v+=fit(cx,cy+(name?-19:0),tag,266,43,"white",700,"middle",latin);
    if (name) v+=fit(cx,cy+24,name,250,24,"#e5f2fa",600,"middle");
    const extra=this.nodes.length-count;
    const total=count+" 个父节点"+(extra?" · "+extra+" 个候选":"");
    return v+path("M"+(cx-76)+" "+(cy+52)+" h152","#47647b",1.4)+
      fit(cx,cy+93,total,225,21,"#d8e6f4",500,"middle");
  }

  wire(d,active) {
    const {cx,cy,cw,ch,graph}=this;
    const p=graph.points.get(d.edge.from),dx=p.x-cx,dy=p.y-cy;
    const angle=Math.atan2(dx/this.rx,-dy/this.ry);
    const u=Math.sin(angle),v=-Math.cos(angle);
    const trim=Math.min(1,cw/2/Math.abs(dx),ch/2/Math.abs(dy));
    const sx=p.x-dx*trim,sy=p.y-dy*trim;
    const mx=cx+u*183,my=cy+v*183,bx=mx+u*17,by=my+v*17;
    const strength=Math.sqrt(d.edge.weight/(this.nodes[0].edge.weight || 1));
    const sw=1.7+6*strength+(active?1.7:0),r=6+sw*.52;
    const dist=Math.hypot(sx-mx,sy-my);
    const curve=`M${sx} ${sy} C${sx*.67+cx*.33} ${sy*.67+cy*.33} ${bx+u*dist*.31} ${by+v*dist*.31} ${bx} ${by}`;
    const attr=d.edge.confirmed ? "" : 'stroke-dasharray="9 7"';
    return `<g data-edge="${d.edge.i}">`+path(curve,"transparent",19)+
      path(curve,d.color,sw,`opacity="${active?1:.53+.34*strength}" ${attr}`)+
      `<path d="M${mx} ${my} L${bx+v*r} ${by-u*r} L${bx-v*r} ${by+u*r} Z" fill="${d.color}"/>`+
      circle(sx,sy,5.8,d.color,'stroke="white" stroke-width="2"')+"</g>";
  }

  card(d,active) {
    const {graph,cw,ch}=this,p=graph.points.get(d.edge.from);
    const x=p.x-cw/2,y=p.y-ch/2,c=d.color;
    const weight=d.edge.confirmed ? percent(d.edge.weight) : "候选";
    const title=[d.edge.source,d.label,labels[kind(d.edge)],weight,"滞后 "+d.lag].filter(Boolean).join(" · ");
    let f=box(x,y+4,cw,ch,15,"#163752",'opacity=".055"')+
      box(x,y,cw,ch,15,"white",`stroke="${active?c:"#c8d7e2"}" stroke-width="${active?3:1.6}"`);
    f+=circle(x+25,y+25,16,c)+fit(x+25,y+30.5,String(d.rank).padStart(2,"0"),28,16,"white",700,"middle",latin);
    f+=fit(x+51,y+(d.label?33:43),d.tag,cw-64,24,"#112e45",700,"start",latin);
    if(d.label) f+=fit(x+15,y+63,d.label,cw-30,18,"#445e73",500);
    f+=fit(x+15,y+100,weight,95,25,c,700,"start",latin);
    measure.font="600 18px "+font;
    const end=x+cw-15;
    f+=clock(end-measure.measureText(d.lag).width-17,y+92,"#648197")+
      t(end,y+99,d.lag,18,d.steps.length?"#233e55":"#687d8d",600,"end");
    return `<g data-node="${d.edge.from}" role="button" tabindex="0" aria-label="${esc(title)}"><title>${esc(title)}</title>${f}</g>`;
  }

  scene(exporting) {
    const {graph,cx,cy,nodes}=this,W=graph.viewW,H=graph.viewH;
    const rx=this.rx*.65,ry=this.ry*.65;
    let svg=this.head()+path(`M${cx-rx} ${cy} a${rx} ${ry} 0 1 0 ${2*rx} 0 a${rx} ${ry} 0 1 0 ${-2*rx} 0`,
      "#cadce6",1.4,'stroke-dasharray="4 7"');
    const active=d=>exporting ? d.rank===1 : d.edge.i===graph.selected;
    const show=(d,value)=>!exporting && this.filter && !(this.filter==="none" ? !d.steps.length :
      d.steps.includes(+this.filter)) ? '<g opacity=".19">'+value+'</g>' : value;
    svg+=nodes.map(d=>show(d,this.wire(d,active(d)))).join("")+this.hub();
    svg+=nodes.map(d=>show(d,this.card(d,active(d)))).join("");
    if (!nodes.length) svg+=t(cx,cy+225,"当前目标没有通过检验的父节点",21,"#526c80",500,"middle");
    return svg+box(0,H-58,W,58,0,"white")+box(0,H-58,W,1,0,"#d7e2ec")+
      t(31,H-22,"百分比为入边重要性，连线越粗，重要性越高。",17,"#35536a")+
      clock(465,H-29,"#648197")+t(486,H-22,"顿号分隔不连续的滞后时间，未定位表示尚未确定滞后时间。",17,"#35536a")+
      fit(W-31,H-22,"最大滞后  "+this.time.max,220,18,"#36556b",600,"end");
  }
};
})();
