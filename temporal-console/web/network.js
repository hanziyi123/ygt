"use strict";
const $ = id => document.getElementById(id);
const esc = value => String(value).replace(/[&<>"']/g, c => ({
  "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
})[c]);
const percent = n => Number(n).toFixed(2) + "%";
const kinds = [
  ["两者均通过", "#039985"], ["线性通过", "#885bd6"],
  ["联合通过", "#397be1"], ["候选", "#d88a2a"]
];
const kind = e => !e.confirmed ? 3 : e.linear ? (e.joint_ok ? 0 : 1) : 2;
const swatches = [["#569aff","#2b6bd7"],["#24c3ac","#008e83"],["#9a89f3","#7158ca"]];
const font = 'Segoe UI, Microsoft YaHei, sans-serif';

class Network {
  constructor(onSelect) {
    this.onSelect = onSelect;
    this.el = $("plot");
    this.mode = "weight";
    $("focus").onchange = () => this.layout();
    $("candidates").onchange = () => this.layout();
    $("lagFocus").onchange = () => {
      if (!this.radial) return;
      this.radial.filter=$("lagFocus").value;
      this.paint();
    };
    $("modes").onclick = e => {
      if (!e.target.dataset.mode) return;
      this.mode = e.target.dataset.mode;
      for (const b of $("modes").children) b.classList.toggle("selected", b.dataset.mode === this.mode);
      this.paint();
    };
    $("in").onclick = () => this.zoom(1.2);
    $("out").onclick = () => this.zoom(1/1.2);
    $("fit").onclick = () => this.layout(this.selected);
    this.el.onpointerdown = e => {
      if (e.button !== 0) return;
      const item = e.target.closest("[data-node],[data-edge]");
      this.drag = {x:e.clientX,y:e.clientY, ...item?.dataset};
      this.el.setPointerCapture(e.pointerId);
    };
    this.el.onpointermove = e => this.move(e);
    this.el.onpointerup = () => this.end();
    this.el.onpointercancel = () => { this.drag = null; };
    this.el.onkeydown = e => {
      if (e.key !== "Enter") return;
      if (e.target.dataset.edge != null) this.select(+e.target.dataset.edge);
      else if (this.radial && e.target.dataset.node != null) this.selectParent(+e.target.dataset.node);
    };
    this.el.onwheel = e => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      this.zoom(e.deltaY < 0 ? 1.1 : 1/1.1);
    };
    new ResizeObserver(() => {
      if (this.data && (this.w !== this.el.clientWidth || this.h !== this.el.clientHeight))
        this.layout(this.selected,true);
    }).observe(this.el);
  }

  load(data) {
    this.data = data;
    this.names = data.nodes;
    // Assign row IDs after sorting so table clicks and graph selections agree.
    const ranked = [...data.records].sort((a,b) =>
      Number(b.confirmed)-Number(a.confirmed) || b.weight-a.weight ||
      Number(b.candidate)-Number(a.candidate));
    this.edges = ranked.map((e,i) => ({
      ...e, i, from:this.names.indexOf(e.source), to:this.names.indexOf(e.target)
    }));
    // Shorten only the numeric prefix. Keep the source tag's entire suffix and case.
    const short = this.names.map(n => n.replace(/^\d+_/,""));
    this.short = new Set(short).size === this.names.length && short.every(Boolean) ? short : this.names;
    $("focus").innerHTML = '<option value="-1">全部变量</option>' +
      this.names.map((n,i) => `<option value="${i}">${esc(n)}</option>`).join("");
    $("candidates").checked = false;
    this.fixed = this.names.indexOf(data.config.target);
    $("focus").hidden = this.fixed>=0;
    $("graphTarget").hidden = this.fixed<0;
    $("graphTarget").textContent = this.fixed>=0 ? "目标 · "+this.names[this.fixed] : "";
    $("graphTarget").title = $("graphTarget").textContent;
    if (this.fixed>=0) $("focus").value=this.fixed;
    else $("focus").value = this.edges.find(e=>e.confirmed)?.to ?? this.edges[0]?.to ?? 0;
    this.layout();
  }

  layout(prefer,keepLayout=false) {
    const old = keepLayout && this.edited ? {points:this.points, w:this.viewW,h:this.viewH} : null;
    this.edited=!!old;
    this.w = this.el.clientWidth;
    this.h = this.el.clientHeight;
    if (!this.w || !this.h) return;
    this.scale = 1;
    this.pan = [0,0];
    const focus = +$("focus").value, all = focus < 0;
    this.visible = this.edges.filter(e => (all || e.to === focus) &&
      (e.confirmed || ($("candidates").checked && e.candidate)));
    const confirmed = this.visible.filter(e => e.confirmed);
    this.selected = this.visible.some(e=>e.i === prefer) ? prefer :
      (confirmed[0] || this.visible[0])?.i;
    const filter = keepLayout ? $("lagFocus").value : "";
    this.radial = all ? null : new Radial(this,focus,old);
    $("network").classList.toggle("radial",!all);
    const canvas = this.el.parentElement;
    const zoom = $("in").parentElement;
    if (all) {
      canvas.append(zoom);
      canvas.style.removeProperty("aspect-ratio");
    } else {
      const ring=this.radial;
      $("ringTools").append(zoom);
      canvas.style.aspectRatio=this.viewW+" / "+this.viewH;
      const steps=[...new Set(ring.nodes.flatMap(d=>d.steps))].sort((a,b)=>a-b);
      $("lagFocus").innerHTML='<option value="">全部滞后时间</option>'+
        steps.map(n=>`<option value="${n}">${esc(ring.time.format([n]))}</option>`).join("")+
        (ring.nodes.some(d=>!d.steps.length) ? '<option value="none">未定位</option>' : "");
      $("lagFocus").value=ring.filter=filter;
      this.select(this.selected);
      return;
    }
    // Layer acyclic networks left to right. Use a ring for loops or dense graphs.
    const ids = this.names.map((_,i)=>i);
    const layers = [];
    let left = ids.slice();
    const structure = confirmed.length ? confirmed : this.visible;
    while (left.length) {
      const layer = left.filter(i => !structure.some(e=>e.to===i && left.includes(e.from)));
      if (!layer.length) break;
      layers.push(layer);
      left = left.filter(i => !layer.includes(i));
    }
    this.ring = (left.length > 0 || ids.length > 8 || layers.length === 1 || layers.length > 5);
    this.points = new Map();
    const r = this.r = ids.length > 8 ? 16 : ids.length > 4 ? 18 : 28;
    this.viewW = Math.max(this.w, this.ring ? 620 : (layers.length-1)*175+140,ids.length>4 ? 560 : 460);
    this.viewH = Math.max(this.h, Math.min(455,this.viewW * this.h / this.w));
    const W=this.viewW,H=this.viewH;
    const inset = this.ring ? 92 : W*.15;
    const height = H - (ids.length>4 ? 164 : (r+65)*2);
    if (this.ring) {
      ids.forEach((id,i) => {
        const angle = i*2*Math.PI/ids.length - Math.PI/2;
        const x = W/2 + (W/2-inset)*Math.cos(angle);
        const y = H/2 + height/2*Math.sin(angle);
        this.points.set(id,{x,y,level:i});
      });
    } else {
      layers.forEach((layer,k) => layer.forEach((id,i) => {
        const x = inset + (W - 2*inset)*k/Math.max(1,layers.length-1);
        const dy = Math.min(height/Math.max(1,layer.length-1),H*.45);
        const y = H/2 - 3 + dy*(i-(layer.length-1)/2);
        this.points.set(id,{x:layers.length===1 ? W/2 : x,y,level:k});
      }));
    }
    if (old) {
      for (const [id,p] of this.points) {
        const prev=old.points.get(id);
        if (prev) {
          p.x=prev.x*W/old.w;
          p.y=prev.y*H/old.h;
        }
      }
    }
    this.palette = new Map(ids.map(i => [i, !this.visible.some(e=>e.to===i && e.confirmed) ? 0 :
      this.visible.some(e=>e.from===i && e.confirmed) ? 1 : 2]));
    if (this.fixed>=0) this.palette.set(this.fixed,2);
    this.legend = kinds.filter((_,i) => i<3 || $("candidates").checked);
    $("legend").innerHTML = this.legend.map(([label,color],i) =>
      `<span><b style="color:${color};border-top-style:${i===3?'dashed':'solid'}"></b>${label}</span>`).join("");
    this.select(this.selected);
  }

  select(i) {
    this.selected = i;
    this.paint();
    this.onSelect(this.edges[i]);
  }

  find(i) {
    const edge = this.edges[i];
    if (!edge.candidate) return;
    if (!edge.confirmed) $("candidates").checked = true;
    if (+$("focus").value >= 0 || this.names.length>9) $("focus").value = edge.to;
    this.layout(i);
  }

  move(e) {
    const d = this.drag;
    if (!d || d.edge != null) return;
    const dx=e.clientX-d.x, dy=e.clientY-d.y;
    if (!d.moved && Math.hypot(dx,dy)<3) return;
    d.x=e.clientX; d.y=e.clientY; d.moved=true;
    const f = Math.max(this.viewW/this.w, this.viewH/this.h) / this.scale;
    if (d.node != null) {
      this.edited=true;
      const p = this.points.get(+d.node);
      const padX=this.radial ? this.radial.cw/2+8 : this.r+8;
      const padY=this.radial ? this.radial.ch/2+120 : this.r+8;
      const bottom=this.radial ? this.radial.ch/2+68 : this.r+34;
      p.x = Math.max(padX,Math.min(this.viewW-padX,p.x+dx*f));
      p.y = Math.max(padY,Math.min(this.viewH-bottom,p.y+dy*f));
    } else {
      this.pan[0]+=dx*f; this.pan[1]+=dy*f;
    }
    this.paint();
  }

  selectParent(id) {
    const parent=this.visible.find(e=>e.from===id);
    if (parent) this.select(parent.i);
  }

  end() {
    const d = this.drag;
    this.drag = null;
    if (!d || d.moved) return;
    if (d.edge!=null) this.select(+d.edge);
    if (d.node!=null) {
      const id = +d.node;
      if (this.radial) return this.selectParent(id);
      if (id===this.fixed) return;
      if (this.edges.some(e=>e.to===id && (e.confirmed || ($("candidates").checked && e.candidate)))) {
        $("focus").value = +$("focus").value === id ? -1 : id;
        this.layout();
      } else {
        const first=this.visible.find(e=>e.from===id);
        if (first) this.select(first.i);
      }
    }
  }

  zoom(factor) {
    this.scale = Math.min(Math.max(5,this.viewW/500),Math.max(.45,this.scale*factor));
    this.paint();
  }

  defs() {
    const gradients = swatches.map(([a,b],i) =>
      `<linearGradient id="g${i}" x1="0" x2=".6" y1="0" y2="1"><stop stop-color="${a}"/><stop offset="1" stop-color="${b}"/></linearGradient>`).join("");
    const markers = kinds.map(([,c],i) =>
      `<marker id="tip${i}" markerUnits="userSpaceOnUse" markerWidth="11" markerHeight="11" viewBox="0 0 11 11" refX="10" refY="5.5" orient="auto"><path d="M0 0L11 5.5 0 11 2.5 5.5Z" fill="${c}"/></marker>`).join("");
    return '<defs>'+gradients+markers+'</defs>';
  }

  line(e, exporting) {
    const p=this.points.get(e.from), q=this.points.get(e.to), k=kind(e), c=kinds[k][1];
    const dx=q.x-p.x, dy=q.y-p.y, length=Math.max(1,Math.hypot(dx,dy));
    let a,b;
    if (this.ring || dx < 65 || q.level-p.level>1) {
      const bend = this.ring ? Math.min(38,length*.16) : Math.min(this.viewH*.38,length*.43);
      const cx=(p.x+q.x)/2-dy/length*bend, cy=(p.y+q.y)/2+dx/length*bend;
      a=[cx,cy]; b=[cx,cy];
    } else {
      // Spread terminal tangents so incoming arrowheads remain distinct.
      const angle = Math.sign(dy) * Math.min(1.05, Math.abs(dy) / 148);
      const span = Math.min(.38*dx,140);
      a=[p.x+.41*dx,p.y];
      b=[q.x-Math.cos(angle)*span,q.y-Math.sin(angle)*span];
    }
    function trim({x,y},control,r) {
      const u=control[0]-x,v=control[1]-y,t=r/Math.max(1,Math.hypot(u,v));
      return [x+u*t,y+v*t];
    }
    const [x1,y1]=trim(p,a,this.r+4), [x2,y2]=trim(q,b,this.r+7);
    const active=e.i===this.selected && !exporting, dense=this.visible.length>9;
    const opacity = active ? 1 : dense ? .36 : .9;
    const width = (dense?1:1.6) + Math.sqrt(e.weight/100)*(dense?1:1.4);
    const text = !e.confirmed ? "候选" : this.mode==="weight" ? percent(e.weight) :
      e.lag_label==="未定位" ? "未定位" : e.lag_label+" 步";
    const title = esc(e.source+" → "+e.target+" · "+text);
    const short = text.length>22 ? text.slice(0,20)+"…" : text;
    const w = Math.max(52,short.length*7.4+19);
    const midX=(x1+x2+3*(a[0]+b[0]))/8;
    const midY=(y1+y2+3*(a[1]+b[1]))/8;
    const path = `M${x1} ${y1} C${a.join(" ")} ${b.join(" ")} ${x2} ${y2}`;
    const show = this.showLabels();
    const label = !show ? "" : `<g transform="translate(${midX},${midY})">
      <rect x="${-w/2}" y="-12" width="${w}" height="24" rx="7" fill="white" stroke="${c}" stroke-opacity="${active ? .85 : .32}"/>
      <text fill="${c}" font-size="12.5" font-weight="650" text-anchor="middle" y="4.4">${esc(short)}</text></g>`;
    return `<g data-edge="${e.i}" role="button" tabindex="0" aria-label="${title}"><title>${title}</title>
      <path d="${path}" stroke="${active?c:'transparent'}" stroke-width="${active?9:17}" opacity=".11" fill="none"/>
      <path class="line" d="${path}" stroke="${c}" stroke-width="${width}" opacity="${opacity}" ${e.confirmed?'':'stroke-dasharray="6 5"'} fill="none" marker-end="url(#tip${k})"/>${label}</g>`;
  }

  showLabels() {
    return this.visible.length <= (this.ring ? 5 : 9);
  }

  node(i,p) {
    const k=this.palette.get(i), r=this.r, c=swatches[k][1];
    const name=this.short[i];
    const width=Math.max(1,2*Math.min(p.x,this.viewW-p.x)-8);
    const units=Array.from(name).reduce((n,ch)=>n+(ch.charCodeAt(0)>127?1.02:.68),0);
    const size=Math.min(this.points.size>=6?12:15,width/Math.max(1,units));
    return `<g data-node="${i}" transform="translate(${p.x} ${p.y})">
      <title>${esc(this.names[i])}</title>
      <circle r="${r+9}" fill="${c}" fill-opacity=".075"/>
      <circle r="${r+3}" stroke="${c}" stroke-opacity=".55" fill="#fff"/>
      <circle r="${r}" fill="url(#g${k})"/>
      <path transform="scale(${r/28})" d="M-16 1h7l5-12 7 22 5-13 3 3h5" stroke="white" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
      <text x="0" y="${r+24}" font-weight="650" font-size="${size}" text-anchor="middle" stroke="white" stroke-width="4" paint-order="stroke" fill="#1b334b">${esc(name)}</text></g>`;
  }

  scene(exporting=false) {
    if (this.radial) return this.radial.scene(exporting);
    const order=[...this.visible].sort((a,b)=>Number(a.i===this.selected)-Number(b.i===this.selected));
    let svg=this.defs()+order.map(e=>this.line(e,exporting)).join("");
    this.points.forEach((p,i)=>{svg+=this.node(i,p);});
    if (!this.visible.length && exporting) svg+=`<text x="${this.viewW/2}" y="${this.viewH-17}" text-anchor="middle" font-size="13" fill="#667e92">当前范围没有可显示的连边</text>`;
    return svg;
  }

  paint() {
    const w=this.viewW, h=this.viewH, z=this.scale;
    const view = [w*(1-1/z)/2-this.pan[0],h*(1-1/z)/2-this.pan[1],w/z,h/z].join(" ");
    this.el.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" font-family="${font}" viewBox="${view}">${this.scene()}</svg>`;
  }

  async save(type) {
    const w=this.viewW,h=this.viewH,cfg=this.data.config;
    const totalH=this.radial ? h : h+110;
    let str;
    if (this.radial) {
      str=`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${this.scene(true)}</svg>`;
    } else {
      const title = +$("focus").value<0 ? "时序因果网络" : "指向 "+this.names[+$("focus").value]+" 的时序关系";
      const text = !this.showLabels() ? "连边省略数值" : "连边标注为"+(this.mode==="weight"?"权重":"滞后步数");
      const subtitle = (cfg.processReport?"工艺约束":"纯数据")+"    ·    采样间隔 "+cfg.interval+"    ·    最大滞后 "+cfg.maxlag+" 步    ·    "+text;
      const legend = this.legend.map(([name,color],i)=>
        `<text x="${24+i*110}" y="${h+91}" font-size="13" fill="${color}">➜  ${name}</text>`).join("");
      str = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h+110}" viewBox="0 0 ${w} ${h+110}" font-family="${font}">
        <rect width="100%" height="100%" fill="white"/>
        <text x="24" y="32" font-size="19" font-weight="bold" fill="#153149">${esc(title)}</text>
        <text x="24" y="57" font-size="13" fill="#567083" xml:space="preserve">${esc(subtitle)}</text>
        <g transform="translate(0,62)">${this.scene(true)}</g>${legend}</svg>`;
    }
    return this.saveSvg(type,str,w,totalH);
  }

  async saveSvg(type,str,w,totalH) {
    const uid=this.data.id;
    let blob=new Blob([str],{type:"image/svg+xml;charset=utf-8"});
    const url=URL.createObjectURL(blob);
    try {
      if (type==="png") {
        const img = new Image();
        img.src = url;
        await img.decode();
        const canvas=document.createElement("canvas"),factor=Math.min(3,6000/Math.max(w,totalH));
        canvas.width=w*factor; canvas.height=totalH*factor;
        canvas.getContext("2d").drawImage(img,0,0,canvas.width,canvas.height);
        blob=await new Promise(done=>canvas.toBlob(done,"image/png"));
      }
      if (!blob) throw Error("无法生成图片。");
      const result=await api("image/"+uid+"/"+type,blob);
      const preview=URL.createObjectURL(blob);
      show("图片已保存",`<img class="preview" src="${preview}" alt="网络图片预览">
        <p class="saved">${esc(result.path)}</p>
        <a class="link" href="/api/image/${encodeURIComponent(result.name)}" download>${icon("download")}另存一份</a>`);
      $("dialog").addEventListener("close",()=>URL.revokeObjectURL(preview),{once:true});
    } finally {
      URL.revokeObjectURL(url);
    }
  }
}
