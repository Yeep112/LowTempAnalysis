"""可以互動的 HTML 圖（v2.77.0，使用者 2026-12-18，學 arbok-inspector 的 Plotly 圖）。

matplotlib 的圖 → 一個 .html 檔：線、點、色圖的資料都放進檔案裡，用瀏覽器內建的 canvas 自己畫（不用網路、不用裝套件），
對方打開就可以：滾輪縮放、拖曳框選放大、右鍵拖曳平移、點兩下回到原本、滑鼠移上去看數值（色圖也看得到 Z）、點圖例開關某條線。
v2.78.0：每張子圖一個「⬇ 下載 CSV」（線的 x、y；色圖的 x、y、z；Excel 打得開），對方也拿得到圖上的數據。
位置照 matplotlib 排好的版面（每張子圖、色條都在原本的位置）。"""
from __future__ import annotations

import html
import json
import math

import numpy as np

MAX_LINE = 20000          # 每條線最多幾點（太多時平均抽樣；縮放時夠看，下載的 CSV 也是這些點）
MAX_MAP = 360             # 色圖最多幾 × 幾格


def _num(a):
    out = []
    for x in np.asarray(a, float).ravel():
        out.append(None if not math.isfinite(x) else float(f"{x:.7g}"))
    return out


def _thin(x, y):
    x, y = np.asarray(x, float), np.asarray(y, float)
    if x.size > MAX_LINE:
        idx = np.linspace(0, x.size - 1, MAX_LINE).astype(int)
        x, y = x[idx], y[idx]
    return x, y


def _color(c):
    from matplotlib.colors import to_hex
    try:
        return to_hex(c, keep_alpha=False)
    except (ValueError, TypeError):
        return "#333333"


def _lut(cmap):
    from matplotlib import colormaps
    cm = colormaps[cmap] if isinstance(cmap, str) else cmap
    return [_color(cm(k / 255)) for k in range(256)]


def _norm(mappable):
    n = mappable.norm
    vmin, vmax = n.vmin, n.vmax
    kind = "log" if type(n).__name__ == "LogNorm" else "linear"
    return dict(vmin=None if vmin is None else float(vmin), vmax=None if vmax is None else float(vmax), kind=kind)


def _map_of(ax):
    """子圖裡的色圖（QuadMesh 或 imshow）→ {"x0","x1","y0","y1","nx","ny","z","lut","norm"}；沒有 → None。"""
    from matplotlib.collections import QuadMesh
    for m in list(ax.images) + [c for c in ax.collections if isinstance(c, QuadMesh)]:
        try:
            if isinstance(m, QuadMesh):
                Z = np.asarray(m.get_array(), float)
                coords = m.get_coordinates()                  # (ny+1, nx+1, 2)
                xs, ys = coords[..., 0], coords[..., 1]
                ny, nx = coords.shape[0] - 1, coords.shape[1] - 1
                Z = Z.reshape(ny, nx) if Z.ndim == 1 else Z
                x0, x1 = float(np.nanmin(xs)), float(np.nanmax(xs))
                y0, y1 = float(np.nanmin(ys)), float(np.nanmax(ys))
                if xs[0, 0] > xs[0, -1]:
                    Z = Z[:, ::-1]
                if ys[0, 0] > ys[-1, 0]:
                    Z = Z[::-1, :]
            else:
                Z = np.asarray(m.get_array(), float)
                if Z.ndim != 2:
                    continue
                l, r, b, t = m.get_extent()
                x0, x1, y0, y1 = min(l, r), max(l, r), min(b, t), max(b, t)
                if m.origin == "upper":
                    Z = Z[::-1, :]
                if l > r:
                    Z = Z[:, ::-1]
            sy = max(1, int(math.ceil(Z.shape[0] / MAX_MAP)))
            sx = max(1, int(math.ceil(Z.shape[1] / MAX_MAP)))
            Z = Z[::sy, ::sx]
            nm = _norm(m)
            if nm["vmin"] is None or nm["vmax"] is None:
                fin = Z[np.isfinite(Z)]
                nm["vmin"], nm["vmax"] = (float(fin.min()), float(fin.max())) if fin.size else (0.0, 1.0)
            return dict(x0=x0, x1=x1, y0=y0, y1=y1, ny=int(Z.shape[0]), nx=int(Z.shape[1]), z=_num(Z),
                        lut=_lut(m.get_cmap()), norm=nm)
        except Exception:
            continue
    return None


def figure_spec(fig, title=""):
    """圖 → JSON 可以存的 dict（給 to_html；也給測試看）。"""
    fig.canvas.draw()
    W, H = fig.canvas.get_width_height()
    r = fig.canvas.get_renderer()
    cbar_axes = {}
    for ax in fig.axes:
        for c in list(ax.collections) + list(ax.images):
            cb = getattr(c, "colorbar", None)
            if cb is not None:
                cbar_axes[cb.ax] = c
    panels = []
    for ax in fig.axes:
        if getattr(ax, "name", "") == "3d" or not ax.get_visible():
            continue
        bb = ax.get_window_extent(r)
        try:
            tb = ax.get_tightbbox(r)
        except Exception:
            tb = bb
        box = [bb.x0 / W, 1 - bb.y1 / H, bb.width / W, bb.height / H]
        outer = [tb.x0 / W, 1 - tb.y1 / H, tb.width / W, tb.height / H]
        if ax in cbar_axes:
            m = cbar_axes[ax]
            nm = _norm(m)
            panels.append(dict(kind="cbar", box=box, outer=outer, lut=_lut(m.get_cmap()), norm=nm,
                               label=ax.get_ylabel() or ax.get_xlabel(),
                               vertical=bool(bb.height >= bb.width)))
            continue
        if not ax.axison:
            continue
        lines = []
        for ln in ax.get_lines():
            if not ln.get_visible():
                continue
            x, y = _thin(ln.get_xdata(), ln.get_ydata())
            if x.size == 0:
                continue
            lab = str(ln.get_label() or "")
            ls = ln.get_linestyle()
            lines.append(dict(x=_num(x), y=_num(y), color=_color(ln.get_color()), lw=float(ln.get_linewidth() or 1),
                              label="" if lab.startswith("_") else lab,
                              dash=[] if ls in ("-", "solid") else ([6, 4] if ls in ("--", "dashed") else
                                                                     ([2, 3] if ls in (":", "dotted") else [6, 3, 2, 3])),
                              line=ls not in ("None", "", " ", "none"),
                              marker=(ln.get_marker() not in (None, "None", "", " ", "none")),
                              ms=float(ln.get_markersize() or 3)))
        for c in ax.collections:                              # scatter（PathCollection）
            if type(c).__name__ != "PathCollection" or not c.get_visible():
                continue
            off = np.asarray(c.get_offsets(), float)
            if off.ndim != 2 or not off.size:
                continue
            fc = c.get_facecolors()
            col = _color(fc[0]) if len(fc) else "#333333"
            x, y = _thin(off[:, 0], off[:, 1])
            lab = str(c.get_label() or "")
            lines.append(dict(x=_num(x), y=_num(y), color=col, lw=0, label="" if lab.startswith("_") else lab,
                              dash=[], line=False, marker=True, ms=4.0))
        panels.append(dict(kind="axes", box=box, outer=outer, xlim=[float(v) for v in ax.get_xlim()],
                           ylim=[float(v) for v in ax.get_ylim()], xscale=ax.get_xscale(), yscale=ax.get_yscale(),
                           xlabel=ax.get_xlabel(), ylabel=ax.get_ylabel(), title=ax.get_title(), lines=lines,
                           map=_map_of(ax), grid=bool(any(gl.get_visible() for gl in ax.xaxis.get_gridlines()))))
    sup = getattr(fig, "_suptitle", None)
    return dict(w=int(W), h=int(H), title=title or (sup.get_text() if sup is not None else ""), panels=panels)


_JS = r"""
const S=JSON.parse(document.getElementById('spec').textContent);
const wrap=document.getElementById('fig');const tip=document.getElementById('tip');
function fmt(v){if(v===null||!isFinite(v))return'—';const a=Math.abs(v);if(a!==0&&(a<1e-3||a>=1e5))return v.toExponential(3);return(+v.toPrecision(5)).toString();}
function niceTicks(a,b,n){const lo=Math.min(a,b),hi=Math.max(a,b);const span=hi-lo||1;let step=Math.pow(10,Math.floor(Math.log10(span/n)));
 const err=span/n/step;if(err>=7.5)step*=10;else if(err>=3.5)step*=5;else if(err>=1.5)step*=2;const out=[];for(let v=Math.ceil(lo/step)*step;v<=hi+step*1e-9;v+=step)out.push(+v.toPrecision(12));return out;}
function logTicks(a,b){const lo=Math.floor(Math.log10(Math.min(a,b))),hi=Math.ceil(Math.log10(Math.max(a,b)));const out=[];for(let e=lo;e<=hi;e++)out.push(Math.pow(10,e));return out;}
const panels=[];
function layout(){const W=wrap.clientWidth;const H=W*S.h/S.w;wrap.style.height=H+'px';
 for(const p of panels){const o=p.spec.outer,b=p.spec.box;const cx=o[0]*W,cy=o[1]*H,cw=o[2]*W,ch=o[3]*H;
  p.cv.style.left=cx+'px';p.cv.style.top=cy+'px';const dpr=window.devicePixelRatio||1;p.cv.width=cw*dpr;p.cv.height=ch*dpr;p.cv.style.width=cw+'px';p.cv.style.height=ch+'px';
  p.px={x:b[0]*W-cx,y:b[1]*H-cy,w:b[2]*W,h:b[3]*H,dpr:dpr};draw(p);}}
function tf(v,lim,sc){if(sc==='log'){return(Math.log10(v)-Math.log10(lim[0]))/(Math.log10(lim[1])-Math.log10(lim[0]));}return(v-lim[0])/(lim[1]-lim[0]);}
function inv(f,lim,sc){if(sc==='log'){return Math.pow(10,Math.log10(lim[0])+f*(Math.log10(lim[1])-Math.log10(lim[0])));}return lim[0]+f*(lim[1]-lim[0]);}
function X(p,v){return p.px.x+tf(v,p.xl,p.spec.xscale)*p.px.w;}function Y(p,v){return p.px.y+p.px.h-tf(v,p.yl,p.spec.yscale)*p.px.h;}
function zcol(m,z){if(z===null)return null;let f;if(m.norm.kind==='log'){if(z<=0)return null;f=(Math.log10(z)-Math.log10(m.norm.vmin))/(Math.log10(m.norm.vmax)-Math.log10(m.norm.vmin));}else f=(z-m.norm.vmin)/((m.norm.vmax-m.norm.vmin)||1);
 f=Math.max(0,Math.min(1,f));return m.lut[Math.round(f*255)];}
function draw(p){const c=p.cv.getContext('2d');const d=p.px.dpr;c.setTransform(d,0,0,d,0,0);c.clearRect(0,0,p.cv.width,p.cv.height);const s=p.spec;c.font='11px sans-serif';
 if(s.kind==='cbar'){const g=s.vertical;for(let k=0;k<256;k++){c.fillStyle=s.lut[k];if(g)c.fillRect(p.px.x,p.px.y+p.px.h*(1-(k+1)/256),p.px.w,p.px.h/256+1);else c.fillRect(p.px.x+p.px.w*k/256,p.px.y,p.px.w/256+1,p.px.h);}
  c.strokeStyle='#555';c.strokeRect(p.px.x,p.px.y,p.px.w,p.px.h);c.fillStyle='#333';
  const t=s.norm.kind==='log'?logTicks(s.norm.vmin,s.norm.vmax):niceTicks(s.norm.vmin,s.norm.vmax,5);
  for(const v of t){const f=tf(v,[s.norm.vmin,s.norm.vmax],s.norm.kind);if(f<-1e-6||f>1+1e-6)continue;if(g){const yy=p.px.y+p.px.h*(1-f);c.fillText(fmt(v),p.px.x+p.px.w+3,yy+4);}else{const xx=p.px.x+p.px.w*f;c.fillText(fmt(v),xx-10,p.px.y+p.px.h+12);}}
  if(s.label){c.save();c.translate(p.cv.width/d-4,p.px.y+p.px.h/2);c.rotate(-Math.PI/2);c.textAlign='center';c.fillText(s.label,0,0);c.restore();}return;}
 c.save();c.beginPath();c.rect(p.px.x,p.px.y,p.px.w,p.px.h);c.clip();
 if(s.map){const m=s.map;const cw=(m.x1-m.x0)/m.nx,chh=(m.y1-m.y0)/m.ny;for(let j=0;j<m.ny;j++){const ya=Y(p,m.y0+j*chh),yb=Y(p,m.y0+(j+1)*chh);if(Math.max(ya,yb)<p.px.y||Math.min(ya,yb)>p.px.y+p.px.h)continue;
   for(let i=0;i<m.nx;i++){const col=zcol(m,m.z[j*m.nx+i]);if(!col)continue;const xa=X(p,m.x0+i*cw),xb=X(p,m.x0+(i+1)*cw);c.fillStyle=col;c.fillRect(Math.min(xa,xb),Math.min(ya,yb),Math.abs(xb-xa)+0.6,Math.abs(yb-ya)+0.6);}}}
 const xt=s.xscale==='log'?logTicks(p.xl[0],p.xl[1]):niceTicks(p.xl[0],p.xl[1],6),yt=s.yscale==='log'?logTicks(p.yl[0],p.yl[1]):niceTicks(p.yl[0],p.yl[1],6);
 if(s.grid){c.strokeStyle='#e8ecf2';c.lineWidth=1;for(const v of xt){const x=X(p,v);c.beginPath();c.moveTo(x,p.px.y);c.lineTo(x,p.px.y+p.px.h);c.stroke();}for(const v of yt){const y=Y(p,v);c.beginPath();c.moveTo(p.px.x,y);c.lineTo(p.px.x+p.px.w,y);c.stroke();}}
 s.lines.forEach((L,k)=>{if(p.off[k])return;c.strokeStyle=L.color;c.fillStyle=L.color;c.lineWidth=L.lw;c.setLineDash(L.dash);
  if(L.line){c.beginPath();let pen=false;for(let i=0;i<L.x.length;i++){const xv=L.x[i],yv=L.y[i];if(xv===null||yv===null||(s.yscale==='log'&&yv<=0)){pen=false;continue;}const x=X(p,xv),y=Y(p,yv);if(pen)c.lineTo(x,y);else{c.moveTo(x,y);pen=true;}}c.stroke();}
  if(L.marker){const r=Math.max(1.5,L.ms/2);for(let i=0;i<L.x.length;i++){if(L.x[i]===null||L.y[i]===null)continue;c.beginPath();c.arc(X(p,L.x[i]),Y(p,L.y[i]),r,0,7);c.fill();}}});
 c.setLineDash([]);if(p.box){c.strokeStyle='#2563eb';c.fillStyle='rgba(37,99,235,.08)';const b=p.box;c.fillRect(b[0],b[1],b[2]-b[0],b[3]-b[1]);c.strokeRect(b[0],b[1],b[2]-b[0],b[3]-b[1]);}
 c.restore();c.strokeStyle='#a3acb9';c.lineWidth=1;c.strokeRect(p.px.x,p.px.y,p.px.w,p.px.h);c.fillStyle='#374151';c.textAlign='center';
 for(const v of xt){const x=X(p,v);if(x<p.px.x-1||x>p.px.x+p.px.w+1)continue;c.beginPath();c.moveTo(x,p.px.y+p.px.h);c.lineTo(x,p.px.y+p.px.h-4);c.stroke();c.fillText(fmt(v),x,p.px.y+p.px.h+13);}
 c.textAlign='right';for(const v of yt){const y=Y(p,v);if(y<p.px.y-1||y>p.px.y+p.px.h+1)continue;c.beginPath();c.moveTo(p.px.x,y);c.lineTo(p.px.x+4,y);c.stroke();c.fillText(fmt(v),p.px.x-4,y+4);}
 c.textAlign='center';c.font='12px sans-serif';if(s.xlabel)c.fillText(s.xlabel,p.px.x+p.px.w/2,p.px.y+p.px.h+29);
 if(s.ylabel){c.save();c.translate(12,p.px.y+p.px.h/2);c.rotate(-Math.PI/2);c.fillText(s.ylabel,0,0);c.restore();}
 if(s.title){c.font='bold 12px sans-serif';c.fillText(s.title,p.px.x+p.px.w/2,p.px.y-6);}}
function nearest(p,mx,my){let best=null,bd=144;p.spec.lines.forEach((L,k)=>{if(p.off[k])return;for(let i=0;i<L.x.length;i++){if(L.x[i]===null||L.y[i]===null)continue;const dx=X(p,L.x[i])-mx,dy=Y(p,L.y[i])-my,dd=dx*dx+dy*dy;if(dd<bd){bd=dd;best=[L,i];}}});return best;}
function mapz(p,xv,yv){const m=p.spec.map;if(!m)return null;const i=Math.floor((xv-m.x0)/(m.x1-m.x0)*m.nx),j=Math.floor((yv-m.y0)/(m.y1-m.y0)*m.ny);if(i<0||j<0||i>=m.nx||j>=m.ny)return null;return m.z[j*m.nx+i];}
S.panels.forEach(sp=>{const cv=document.createElement('canvas');cv.className='pn';wrap.appendChild(cv);const p={spec:sp,cv:cv,off:{},xl:sp.xlim?sp.xlim.slice():null,yl:sp.ylim?sp.ylim.slice():null};panels.push(p);
 if(sp.kind!=='axes')return;let drag=null;
 const inside=(e)=>{const r=cv.getBoundingClientRect();return[e.clientX-r.left,e.clientY-r.top];};
 cv.addEventListener('mousemove',e=>{const[mx,my]=inside(e);if(drag){if(drag.pan){const dx=(mx-drag.x)/p.px.w,dy=(my-drag.y)/p.px.h;p.xl=[inv(-dx,drag.xl,sp.xscale),inv(1-dx,drag.xl,sp.xscale)];p.yl=[inv(dy,drag.yl,sp.yscale),inv(1+dy,drag.yl,sp.yscale)];}else p.box=[drag.x,drag.y,mx,my];draw(p);return;}
  if(mx<p.px.x||mx>p.px.x+p.px.w||my<p.px.y||my>p.px.y+p.px.h){tip.style.display='none';return;}
  const xv=inv((mx-p.px.x)/p.px.w,p.xl,sp.xscale),yv=inv(1-(my-p.px.y)/p.px.h,p.yl,sp.yscale);const hit=nearest(p,mx,my);let t;
  if(hit){const[L,i]=hit;t=(L.label?L.label+'\n':'')+'x = '+fmt(L.x[i])+'\ny = '+fmt(L.y[i]);}else{t='x = '+fmt(xv)+'\ny = '+fmt(yv);const z=mapz(p,xv,yv);if(z!==null)t+='\nz = '+fmt(z);}
  tip.textContent=t;tip.style.display='block';tip.style.left=(e.pageX+12)+'px';tip.style.top=(e.pageY+12)+'px';});
 cv.addEventListener('mouseleave',()=>{tip.style.display='none';});
 cv.addEventListener('mousedown',e=>{const[mx,my]=inside(e);drag={x:mx,y:my,pan:e.button!==0||e.shiftKey,xl:p.xl.slice(),yl:p.yl.slice()};e.preventDefault();});
 cv.addEventListener('contextmenu',e=>e.preventDefault());
 window.addEventListener('mouseup',e=>{if(!drag)return;const b=p.box;drag=null;p.box=null;if(b&&Math.abs(b[2]-b[0])>4&&Math.abs(b[3]-b[1])>4){const f=(v,o,n)=>(v-o)/n;
   const xa=inv(f(Math.min(b[0],b[2]),p.px.x,p.px.w),p.xl,sp.xscale),xb=inv(f(Math.max(b[0],b[2]),p.px.x,p.px.w),p.xl,sp.xscale);
   const ya=inv(1-f(Math.max(b[1],b[3]),p.px.y,p.px.h),p.yl,sp.yscale),yb=inv(1-f(Math.min(b[1],b[3]),p.px.y,p.px.h),p.yl,sp.yscale);p.xl=[xa,xb];p.yl=[ya,yb];}draw(p);});
 cv.addEventListener('wheel',e=>{e.preventDefault();const[mx,my]=inside(e);const k=e.deltaY<0?0.8:1.25;const fx=(mx-p.px.x)/p.px.w,fy=1-(my-p.px.y)/p.px.h;
  const cx=inv(fx,p.xl,sp.xscale),cy=inv(fy,p.yl,sp.yscale);const z=(lim,c,sc)=>sc==='log'?[Math.pow(10,Math.log10(c)+(Math.log10(lim[0])-Math.log10(c))*k),Math.pow(10,Math.log10(c)+(Math.log10(lim[1])-Math.log10(c))*k)]:[c+(lim[0]-c)*k,c+(lim[1]-c)*k];
  if(!e.shiftKey)p.xl=z(p.xl,cx,sp.xscale);if(!e.altKey)p.yl=z(p.yl,cy,sp.yscale);draw(p);},{passive:false});
 cv.addEventListener('dblclick',()=>{p.xl=sp.xlim.slice();p.yl=sp.ylim.slice();draw(p);});
 const named=sp.lines.map((L,k)=>[L,k]).filter(a=>a[0].label);if(named.length){const lg=document.createElement('div');lg.className='lg';
  named.forEach(([L,k])=>{const it=document.createElement('span');it.innerHTML='<i style="background:'+L.color+'"></i>';it.appendChild(document.createTextNode(L.label));it.title='點一下開 / 關這條線';
   it.onclick=()=>{p.off[k]=!p.off[k];it.classList.toggle('off',!!p.off[k]);draw(p);};lg.appendChild(it);});document.getElementById('legends').appendChild(lg);}});
function csvOf(sp){const q=v=>{v=String(v===null||v===undefined?'':v);return /[",\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v;};const out=[];
 if(sp.lines.length){out.push(['線',sp.xlabel||'x',sp.ylabel||'y'].map(q).join(','));sp.lines.forEach((L,k)=>{const nm=L.label||('線 '+(k+1));for(let i=0;i<L.x.length;i++)out.push([q(nm),L.x[i]===null?'':L.x[i],L.y[i]===null?'':L.y[i]].join(','));});}
 if(sp.map){const m=sp.map;if(out.length)out.push('');out.push([sp.xlabel||'x',sp.ylabel||'y','z'].map(q).join(','));const cw=(m.x1-m.x0)/m.nx,ch=(m.y1-m.y0)/m.ny;
  for(let j=0;j<m.ny;j++)for(let i=0;i<m.nx;i++){const z=m.z[j*m.nx+i];out.push([+(m.x0+(i+.5)*cw).toPrecision(7),+(m.y0+(j+.5)*ch).toPrecision(7),z===null?'':z].join(','));}}
 return out.join('\r\n');}
function download(name,text){const b=new Blob(['\ufeff'+text],{type:'text/csv;charset=utf-8'});const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download=name;document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},500);}
const axesSpecs=S.panels.filter(p=>p.kind==='axes'&&(p.lines.length||p.map));const tools=document.getElementById('tools');
axesSpecs.forEach((sp,k)=>{const b=document.createElement('button');b.textContent='⬇ 下載 CSV'+(axesSpecs.length>1?'（子圖 '+(k+1)+(sp.ylabel?'：'+sp.ylabel:'')+'）':'');
 b.title='這張子圖的資料（每條線的 x、y；色圖的 x、y、z）存成 CSV，Excel 打得開';b.onclick=()=>download((S.title||'figure').replace(/[\\/:*?"<>|]/g,'_')+(axesSpecs.length>1?'_'+(k+1):'')+'.csv',csvOf(sp));tools.appendChild(b);});
window.addEventListener('resize',layout);layout();
"""


def to_html(fig, title="", note=""):
    """圖 → 一整個 .html 檔的文字。"""
    spec = figure_spec(fig, title)
    e = html.escape
    t = spec["title"] or title or "LowTempAnalysis 圖"
    data = json.dumps(spec, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return ("<!DOCTYPE html><html lang='zh-Hant'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{e(t)}</title><style>"
            "body{font-family:'Microsoft JhengHei','PingFang TC','Noto Sans TC',sans-serif;margin:16px auto;max-width:1200px;"
            "color:#1f2937;background:#fff;padding:0 12px}h1{font-size:18px;margin:0 0 2px}"
            ".sub{color:#6b7280;font-size:12px;margin-bottom:8px}#fig{position:relative;width:100%}"
            ".pn{position:absolute;cursor:crosshair}#tip{position:absolute;display:none;background:#111827;color:#fff;"
            "font-size:12px;padding:4px 7px;border-radius:6px;white-space:pre;pointer-events:none;z-index:9}"
            ".lg{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12px;margin:6px 0}.lg span{cursor:pointer;user-select:none}"
            ".lg i{display:inline-block;width:14px;height:3px;margin-right:4px;vertical-align:middle}.lg .off{opacity:.35;"
            "text-decoration:line-through}#tools{margin:8px 0;display:flex;gap:8px;flex-wrap:wrap}#tools button{font:inherit;"
            "font-size:12px;padding:4px 10px;border:1px solid #cbd5e1;border-radius:6px;background:#f8fafc;cursor:pointer}"
            "#tools button:hover{background:#eef2ff;border-color:#6366f1}</style></head><body>"
            f"<h1>{e(t)}</h1><div class='sub'>{e(note)}　滾輪縮放（Shift：只縮 Y、Alt：只縮 X）· 拖曳框選放大 · "
            "右鍵（或 Shift）拖曳平移 · 點兩下回到原本 · 滑鼠移上去看數值 · 點圖例開關線</div>"
            "<div id='fig'></div><div id='legends'></div><div id='tools'></div><div id='tip'></div>"
            f"<script id='spec' type='application/json'>{data}</script><script>{_JS}</script></body></html>")
