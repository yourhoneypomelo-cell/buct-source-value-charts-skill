#!/usr/bin/env python3
"""Provenance & SVG auditor."""
import sys
sys.dont_write_bytecode = True
import argparse,json,math,re
from collections import Counter
from pathlib import Path as P
D=str(P(__file__).resolve().parent);D in sys.path or sys.path.insert(0,D)
import probe_env as pe,svg_edit_guard as sg
pe.ensure_utf8_stdio()
I,E,V,R,F,S,N,FM,L,Q,A,M,X,U=isinstance,Exception,ValueError,re.compile,float,str,enumerate,re.fullmatch,len,round,abs,min,max,sum
_ps,_anc,_el,_tg,_ctm,_l2r,_ld=pe.parse_style_dict,sg._anc,sg._is_el,sg._tag,sg.compute_ctm,sg.local_to_root,sg.load_svg
_MISS={*",na,n/a,nan,inf,-inf,nr,n.r.,nd,n.d.,null,missing,unreported,-,--,—,none".split(",")}
_PM,_FSH=R(r"\s*(?:±|\+/-|\+-)\s*"),R(r"(?i)\b\d+(?:\.\d+)?(?:px|pt|em|rem|%|mm|cm|in)(?:/\S+)?\s+(.+)$")
_SUP=S.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻","0123456789+-")
_SCI,_GEN={*"±×÷≤≥≠≈−°‰∞µ²³¹"},{*"sans-serif serif monospace cursive fantasy".split()}
_SKIP,_SHP={*"defs clipPath mask symbol marker pattern metadata".split()},{*"path line rect circle ellipse polygon polyline".split()}
_RP,_CMAP,_FC=("rect","path"),{},{}
_x=lambda r,t:r.xpath(f".//*[local-name()='{t}']")
_tx=lambda n:"".join(n.itertext())
_g=lambda n,k:(n.get(k)or"").strip()
_id=lambda n:n.get("id")or""
_s=lambda n,k:_ps(n.get("style")or"").get(k)or _g(n,k)
_p=lambda e,k:next((v for n in _anc(e)[::-1]if(v:=_s(n,k))),"")
_op=lambda v:(x:=_f(v))==None or x>0
_F=lambda p:bool(p and P(p).is_file())
_c0=lambda e,r:_ctm(e,r,require_axis_aligned=0)
def _i(x):
 try:return None if x==None or I(x,bool)else int(x)
 except E:return None
def _f(x):
 if x==None or I(x,bool):return None
 s=S(x).strip().replace("−","-")
 if","in s:s=s.replace(",",""if FM(r"[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?",s)else"."if FM(r"[+-]?\d+,\d+",s)else"!")
 try:v=F(s);return v if math.isfinite(v)else None
 except V:return None
def _l(s):m=re.match(r"(?i)\s*([+-]?(?:\d+\.?\d*|\.\d+))\s*(pt|px|mm|cm|in|)\s*$",s or"");return F(m[1])*{"px":.75,"mm":72/25.4,"cm":72/2.54,"in":72}.get(m[2].lower(),1)if m else None
def mpl_display_to_svg_pt(x_disp,y_disp,fig_height_in,dpi=100.0):
 if fig_height_in<=0 or dpi<=0:raise V("<=0")
 return(F(x_disp)/dpi*72,(F(fig_height_in)-F(y_disp)/dpi)*72)
def parse_value_sd_cell(raw):
 mk=lambda r,v=None,d=None,m=False,sm=False,st="text":{"raw":r,"value":v,"sd":d,"is_missing":m,"sd_missing":sm,"status":st}
 s=""if raw==None else S(raw).strip();fp=lambda z:_f(z.rstrip("%").strip())
 if s.lower()in _MISS:return mk(s,m=True,st="missing")
 if _PM.search(s):
  l,r=(x.strip()for x in _PM.split(s,1));v,sd=fp(l),fp(r);hv=v!=None
  vm,sm=not hv and l.lower()in _MISS,sd==None and r.lower()in _MISS
  return mk(s,v,sd,not hv and(vm or not l),sm,"missing"if vm else"value_sd_nr"if hv and sm else"value_sd"if hv and sd!=None else"unparsed")
 v=fp(s);return mk(s,v,st="numeric"if v!=None else"text")
def _l1(ld,mp,W):
 ix={}
 for s in ld.get("sources")or[]:
  ex=s.get("extracted")or{};ge=ex.get;k=ge("kind");rel=S(s.get("relpath")or s.get("file")or"");dt=ge("data")
  ts=[ex]if k=="table"else ge("sheets")or[]if k=="workbook"else([{"rows":dt}]if I(dt,list)else[dt]if I(dt,dict)and I(dt.get("rows"),list)else[])if k=="json"else ge("merged_tables")or ge("tables")or[]
  for h in ts:
   sh=S(h.get("sheet")or"")
   for i,r in N(h.get("rows")or[],1):
    if I(r,dict)and(ri:=_i(r.get("_row_number",r.get("_row_index",i if k=="json"else None))))!=None:
     for fk in{rel,P(rel).name}:ix.setdefault((fk,ri),[]).append((sh,r))
 chk=0
 for b in(mp.get("elements")if I(mp,dict)else mp)or[]:
  if not I(b,dict)or(g:=b.get)("derived")or(rn:=_i(g("source_row")))==None:continue
  st=lambda k:S(g(k)or"").strip();sf,sc,rsh=st("source_file"),st("source_col"),st("source_sheet")or st("sheet")
  if not(rn>0 and sf and sc):continue
  bn=P(sf).name;hit=next((r[k]for sh,r in ix.get((sf,rn))or ix.get((bn,rn))or[]if not(rsh and sh and sh!=rsh)for k in([sc]if sc in r else[x for x in r if S(x).strip().lower()==sc.lower()][:1])),None)
  if hit==None:continue
  chk+=1;p=parse_value_sd_cell(hit);sid,ref=g("svg_id")or"?",f"{bn}:r{rn}[{sc}]";bv,bsd=_f(g("value")),_f(g("sd"))
  if p["is_missing"]and bv!=None:W.append(f"L1 NA->num [{sid}] {ref} {p['raw']!r}->{bv}")
  elif p["sd_missing"]and bsd!=None:W.append(f"L1 NR->SD [{sid}] {ref} {p['raw']!r}->{bsd}")
  else:
   for lb,a,c in(("drift",bv,p["value"]),("sd-drift",bsd,p["sd"])):
    if a!=None and c!=None and A(a-c)>X(1e-6,.01*X(A(a),A(c))):W.append(f"L1 {lb} [{sid}] {ref}={c} vs {a}")
 return chk
def _xy(t,r):
 try:c=_c0(t,r)
 except V:return None
 ts=next((ch for ch in t if _tg(ch)=="tspan"),t)
 return _l2r(*(_f((_g(t,k)or _g(ts,k)or"0").split()[0])or 0 for k in"xy"),c)
def _bb(e,r):
 tg=_tg(e)
 try:
  if tg=="rect":x,y=_f(e.get("x")or 0),_f(e.get("y")or 0);bx=(x,y,x+_f(e.get("width")),y+_f(e.get("height")))
  elif tg=="path":bx=sg.parse_rect_path(e.get("d")or"")
  else:return None
  c=_ctm(e,r);xs,ys=zip(*(_l2r(cx,cy,c)for cx in bx[::2]for cy in bx[1::2]));return(M(xs),M(ys),X(xs),X(ys))
 except(TypeError,V):return None
def _tnum(t):
 ts=[c for c in t if _tg(c)=="tspan"];raw=_tx(t).strip()
 if L(ts)>1:
  inf=[(_l(_p(c,"font-size"))or 10,_f(c.get("y")),_tx(c).strip().replace("−","-"))for c in ts]
  mf,y0=X(x[0]for x in inf),inf[0][1];b=s=""
  for f,y,tx in inf:
   if f<mf*.9 or(y0!=None and y!=None and y<y0-1):s+=tx
   else:b+=tx
  if b=="10"and s:raw=f"10^{s}"
 if(m:=FM(r"10(?:\^([+-]?\d+)|([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+))",raw)):
  e=m[1]or m[2].translate(_SUP);return(10.**int(e),1)if FM(r"[+-]?\d+",e)else(None,1)
 return _f(raw),0
def _l2(p,rtol,atol,W,sk):
 _,r=_ld(p);ov=lambda a0,a1,b0,b1:(M(a1,b1)-X(a0,b0))/X(M(a1-a0,b1-b0),1e-6);S2=lambda a,b:U(x*y for x,y in zip(a,b))
 def skp(nm,rs,**kw):sk.append({"axis":nm,"reason":rs,**kw});return rs
 def mt(e):
  ids=[(_id(n),_tg(n))for n in _anc(e)[:-1][::-1]]
  return any(g in _SKIP for _,g in ids),next((i for i,g in ids if g=="g"and FM(r"axes_\d+|panel_\w+",i)),""),*(any(i[:6]==q for i,_ in ids)for q in("xtick_","ytick_"))
 tp=[]
 for t in _x(r,"text"):
  sk0,a,xt,yt=mt(t)
  if not(sk0 or xt)and(vn:=_tnum(t))[0]!=None and(xy:=_xy(t,r)):tp.append((a,xy[0],xy[1],vn[0],vn[1],_p(t,"text-anchor").lower(),yt))
 cls=[]
 for x in sorted(tp):
  c=next((c for c in cls if c[0]==x[0]and A(c[1]-x[1])<=6 and all(A(q[2]-x[2])>1.5 for q in c[2])),None)
  if c:c[2].append(x);c[1]=U(q[1]for q in c[2])/L(c[2])
  else:cls.append([x[0],x[1],[x]])
 axes=[]
 for ci,(a,xm,pts)in N(cls):
  pts.sort(key=lambda q:q[2]);ys,vs=[q[2]for q in pts],[q[3]for q in pts];n=L(pts)
  if n<2 or vs[0]==vs[1]or L({(b>u)-(b<u)for u,b in zip(vs,vs[1:])})!=1:continue
  if n<3 and not any(q[6]for q in pts)and ys[-1]-ys[0]<30:continue
  nm,anc,s,sl=a or f"y_axis_{ci}",next((q[5]for q in pts if q[5]),""),None,0.
  if n<3:s=skp(nm,"fewer_than_3_ticks",tick_count=n)
  else:
   mx,my=U(vs)/n,U(ys)/n;dv,dy=[v-mx for v in vs],[y-my for y in ys];sxx,syy,sxy=S2(dv,dv),S2(dy,dy),S2(dv,dy)
   sl,r2=(sxy/sxx,sxy*sxy/(sxx*syy))if sxx>1e-12 and syy>1e-12 else(0,0)
   if any(q[4]for q in pts)or r2<.99 or A(sl)<1e-9:s=skp(nm,"nonlinear_or_log_axis",r2=Q(r2,4))
  axes.append([nm,a,xm,ys[0],ys[-1],anc,s,sl])
 bars=[]
 for e in r.xpath(".//*[@data-value]"):
  sk0,a,_,_=mt(e)
  if sk0 or(dv:=_f(e.get("data-value")))==None:continue
  tg=_tg(e);sh=e if tg in _RP else next((c for c in e if _tg(c)in _RP),None)if tg=="g"else None
  if sh!=None and(bb:=_bb(sh,r)):bars.append((_id(e)or"?",a,dv,*bb))
 for i,a in N(axes):
  for b in axes[i+1:]:
   if ov(a[3],a[4],b[3],b[4])<.5 or A(a[2]-b[2])<=15:continue
   l,h=(a,b)if a[2]<b[2]else(b,a)
   if(l[1]and l[1]==h[1])or(h[5]=="start"and l[5]in("end","")and not any((q[3]+q[5])/2>h[2]for q in bars if q[6]>=M(l[3],h[3])-25 and q[4]<=X(l[4],h[4])+25)):
    for z in(l,h):z[6]=z[6]or skp(z[0],"dual_y_overlapping_band")
 by,chk={},0
 for b in bars:
  cs=[k for k,z in N(axes)if b[1]and z[1]==b[1]]
  ix=cs[0]if L(cs)==1 else None if cs else M((k for k,z in N(axes)if z[3]-30<=b[4]and b[6]<=z[4]+30 and z[2]<=b[3]+15),key=lambda k:b[3]-axes[k][2],default=None)
  if ix!=None:by.setdefault(ix,[]).append(b)
 for k,ab in by.items():
  z=axes[k]
  if z[6]:continue
  pb=[b[6]for b in ab if b[2]>0]
  if(L(pb)>1 and X(pb)-M(pb)>2.5)or any(ov(a[3],a[5],b[3],b[5])>=.5 and M(a[6],b[6])-X(a[4],b[4])<=2.5 and a[2]*b[2]>0 for i,a in N(ab)for b in ab[i+1:]):skp(z[0],"stacked_bars_detected");continue
  for bid,_,dv,_,y0,_,y1 in ab:
   inf,exp=A(y1-y0)/A(z[7]),A(dv);tol=X(atol,rtol*exp);chk+=1
   if A(inf-exp)>tol:W.append(f"L2 [{bid}] data-value={dv} vs h={inf:.3f} (tol={tol:.3f})")
 return chk
def reconcile_provenance(svg_path,ledger=None,mapping=None,*,rel_tol=.04,abs_tol=.25):
 W,sk,l1,l2=[],[],0,0;h1,h2=I(ledger,dict)and I(mapping,(dict,list)),_F(svg_path)
 if h1:
  try:l1=_l1(ledger,mapping,W)
  except E as e:W.append(f"L1:{e}")
 if h2:
  try:l2=_l2(P(svg_path),rel_tol,abs_tol,W,sk)
  except E as e:W.append(f"L2:{e}")
 return{"skipped":not(h1 or h2)or not(l1 or l2 or W or sk),"layer1_checked":l1,"layer2_checked":l2,"skipped_axes":sk,"warnings":W}
def _cmap(fp):
 if fp not in _CMAP:
  s=set()
  try:
   from fontTools.ttLib import TTCollection,TTFont
   with(TTCollection if fp[-4:].lower()in(".ttc",".otc")else TTFont)(fp,lazy=1)as o:
    for f in getattr(o,"fonts",(o,)):s.update(f.getBestCmap()or{})
  except E:pass
  _CMAP[fp]=frozenset(s)
 return _CMAP[fp]
def _rfont(fam):
 if(k:=fam.lower())not in _FC:
  r=""
  try:
   from matplotlib import font_manager as fm
   try:fp=fm.findfont(fm.FontProperties(family=fam),fallback_to_default=0);r=fp if _F(fp)else""
   except E:r=next((e.fname for e in fm.fontManager.ttflist if e.name.lower()==k and _F(e.fname)),"")
  except E:pass
  _FC[k]=r
 return _FC[k]
def audit_svg_font_glyphs(svg_path,preserve_ids=None):
 _,r=_ld(svg_path);cf=""
 pids={s for x in([preserve_ids]if I(preserve_ids,S)else preserve_ids or())if(s:=S(x).strip())}
 for sty in _x(r,"style"):
  for m in re.finditer(r"(?i)(?:^|[},])\s*text\s*\{([^{}]*)\}",re.sub(r"(?s)/\*.*?\*/","",_tx(sty))):cf=_ps(m[1]).get("font-family")or cf
 chk,mis,defs,warns,seen=0,[],[],[],set()
 def fc(el):
  for n in _anc(el)[::-1]:
   st=_ps(n.get("style")or"")
   if(v:=st.get("font-family")or(m[1]if st.get("font")and(m:=_FSH.search(st["font"]))else"")or n.get("font-family")):break
  else:v=cf
  return[*{f:0 for p in v.split(",")if(f:=p.strip(" '\""))and f.lower()not in _GEN}]
 def go(nd,txt,full,eid):
  nonlocal chk
  cs=[(c,o)for c in txt if 8304<=(o:=ord(c))<=8351 or 880<=o<=1023 or c in _SCI]
  if not cs or not(ch:=fc(nd))or not(ps:=[(f,p)for f in ch if(p:=_rfont(f))]):return
  pcm,ucm=_cmap(ps[0][1]),{c for _,p in ps for c in _cmap(p)}
  if not ucm:return
  frz=bool(pids and any(a.get("id")in pids for a in _anc(nd)))
  cjk,fs,sn=any("\u4e00"<=c<="\u9fff"for c in full),", ".join(ch),full.strip()[:80]
  for c,cp in cs:
   chk+=1
   if cp not in(pcm if not cjk and 8304<=cp<=8351 else ucm):
    hx=f"U+{cp:04X}"
    if(k:=(hx,fs,sn[:40],frz))not in seen:
     seen.add(k);d={"char":c,"codepoint":hx,"font_family":fs,"element_id":eid,"text_snippet":sn}
     if frz:d["preserved"]=True
     mis.append(d);(warns if frz else defs).append(f"Font {ps[0][0]!r} ({fs}) missing {c!r} ({hx}) in {sn[:55]!r}")
 for t in _x(r,"text"):
  if any(_tg(n)in _SKIP for n in _anc(t)[:-1]):continue
  full,eid=_tx(t),_id(t)
  for n in t.iter():
   if(n is t or _tg(n)=="tspan")and n.text:go(n,n.text,full,_id(n)or eid)
   if n is not t and n.tail:go(n.getparent(),n.tail,full,eid)
 return{"checked_chars":chk,"missing_glyphs":mis,"defects":defs,"warnings":warns}
def _rgb(s):
 if not s or(s:=s.strip().lower())[:4]=="url(":return None
 if(m:=re.match(r"rgba?\(([^)]+)\)$",s)):
  p=m[1].replace(" ","").split(",")
  return None if L(p)<3 or(L(p)>3 and(_f(p[3])or 0)<=0)else tuple(X(0,M(255,Q((_f(x[:-1])or 0)*2.55 if x[-1:]=="%"else(_f(x)or 0))))for x in p[:3])
 try:from matplotlib.colors import to_rgba;c=to_rgba(s);return tuple(Q(v*255)for v in c[:3])if c[3]>0 else None
 except E:return None
def _con(c1,c2):l=sorted(U(w*(c/3294.6 if c<=10.0164 else((c/255+.055)/1.055)**2.4)for w,c in zip((.2126,.7152,.0722),r))for r in(c1,c2));return(l[1]+.05)/(l[0]+.05)
def audit_svg_design(svg_path):
 _,r=_ld(svg_path);cnt=Counter(i for e in r.xpath(".//*[@id]")if(i:=e.get("id")))
 dup=sorted(k for k,v in cnt.items()if v>1);W=[f"Dup @id {k!r} ({cnt[k]}x)"for k in dup]
 vb=[_f(x)for x in _g(r,"viewBox").replace(","," ").split()];vba=vb[2]*vb[3]if L(vb)==4 and vb[2]and vb[3]else 0
 bg0,bxs,lc,th=(255,)*3,[],[],[]
 for e in r.iter():
  if not _el(e):continue
  ns=_anc(e)
  if any(_tg(n)in _SKIP or _s(n,"display").lower()=="none"or _s(n,"visibility").lower()=="hidden"or not _op(_s(n,"opacity"))for n in ns):continue
  tg,eid=_tg(e),e.get("id")
  if tg in _RP and(fr:=_rgb(_s(e,"fill")))and((o:=_f(_s(e,"fill-opacity")))==None or o>=.5)and(bb:=_bb(e,r)):
   a=(bb[2]-bb[0])*(bb[3]-bb[1])
   if vba>0 and a>=.85*vba and not bxs:bg0=fr
   elif a>4:bxs.append((bb,fr))
  if tg=="text"and(txt:=_tx(e).strip()):
   fw=_p(e,"fill")
   if _op(_p(e,"fill-opacity"))and(fg:=_rgb(fw)if fw else(0,)*3):
    bg=bg0
    if(xy:=_xy(e,r)):
     fs,an=_l(_p(e,"font-size"))or 8,_p(e,"text-anchor").lower()
     px,py=xy[0]+{"end":-2,"middle":0}.get(an,2),xy[1]-.3*fs
     bg=next((br for bb,br in bxs[::-1]if bb[0]<=px<=bb[2]and bb[1]<=py<=bb[3]),bg0)
    if(rt:=_con(fg,bg))<3 and L(lc)<25:
     lc.append({"id":eid,"text":txt[:50],"fg_rgb":[*fg],"bg_rgb":[*bg],"contrast_ratio":Q(rt,2)});W.append(f"Low contrast {rt:.2f} on {txt[:30]!r}")
  if tg in _SHP and(sr:=_rgb(_s(e,"stroke")))and _op(so:=_s(e,"stroke-opacity")):
   gd=any("grid"in(_id(n)+_g(n,"class")).lower()for n in ns)or(L(set(sr))==1 and sr[0]>=195 and(_s(e,"stroke-dasharray")or(fso:=_f(so))and fso<=.5))
   if not gd and(sw:=_l(_s(e,"stroke-width")))and sw>0:
    try:a,b,c,d,_,_=_c0(e,r);sc=A(a*d-b*c)**.5;sw*=sc if sc>1e-6 else 1
    except V:pass
    if 0<sw<.4 and L(th)<25:th.append({"id":eid,"tag":tg,"stroke_width_pt":Q(sw,3)});W.append(f"Hairline {sw:.3f}pt on <{tg} id={eid!r}>")
 return{"duplicate_ids":dup,"low_contrast":lc,"thin_strokes":th,"warnings":W}
def main():
 ap=argparse.ArgumentParser();add=ap.add_argument
 for f in"--svg --ledger --mapping --out --preserve-ids".split():add(f,default="")
 for f in"--glyphs --design".split():add(f,action="store_true")
 for f,v in(("--rel-tol",.04),("--abs-tol",.25)):add(f,type=F,default=v)
 a=ap.parse_args();sp=P(a.svg)if a.svg else None;ld=lambda s:json.loads(P(s).read_text("utf-8-sig"))if _F(s)else None
 lm,mm,rep=ld(a.ledger),ld(a.mapping),{}
 if lm!=None or mm!=None or(sp and not(a.glyphs or a.design)):rep["provenance"]=reconcile_provenance(sp,lm,mm,rel_tol=a.rel_tol,abs_tol=a.abs_tol)
 if _F(sp):
  if a.glyphs:rep["glyphs"]=audit_svg_font_glyphs(sp,a.preserve_ids.split(","))
  if a.design:rep["design"]=audit_svg_design(sp)
 rep=rep or{"skipped":True};a.out and sg._wjson(a.out,rep);pe.safe_print_json(rep)
if __name__=="__main__":raise SystemExit(main())
