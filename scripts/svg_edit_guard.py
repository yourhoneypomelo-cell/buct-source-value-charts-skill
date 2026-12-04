#!/usr/bin/env python3
"""Step 2B: DOM-level source-preserving SVG edit engine & guard (v2.1)."""
import sys
sys.dont_write_bytecode = True
import argparse,hashlib,json,math,re
from pathlib import Path as P
from lxml import etree
D=str(P(__file__).resolve().parent);D in sys.path or sys.path.insert(0,D)
from probe_env import ensure_utf8_stdio,parse_style_dict,safe_print_json,sha256_file
ensure_utf8_stdio()
_ID,_WS=(1.,0.,0.,1.,0.,0.)," \t\r\n,"
_NUM=re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_TF=re.compile(r"([A-Za-z_]\w*)\s*\(([^)]*)\)")
_PTOK=re.compile(r"[MmLlHhVvZzCcSsQqTtAa]|[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?")
_SA=("font-style","font-weight","font-family","font-size","fill","stroke","text-decoration","baseline-shift","letter-spacing","opacity","class")
def _sha(b):return hashlib.sha256(b).hexdigest()
def _is_el(n):return isinstance(getattr(n,"tag",None),str)
def _tag(e):return etree.QName(e).localname if _is_el(e)else""
def _f(e,k):return float(e.get(k)or 0)
def _fmt(v,p=3):
 r=round(float(v),p);s=f"{(0. if abs(r)==0 else r):.{p}f}".rstrip("0").rstrip(".")
 return"0"if s in("","-0")else s
def _mul(m1,m2):
 a1,b1,c1,d1,e1,f1=m1;a2,b2,c2,d2,e2,f2=m2
 return(a1*a2+c1*b2,b1*a2+d1*b2,a1*c2+c1*d2,b1*c2+d1*d2,a1*e2+c1*f2+e1,b1*e2+d1*f2+f1)
def _anc(e,root=None):
 out,c=[],e
 while c is not None:
  out.append(c)
  if root is not None and c is root:break
  c=c.getparent()
 return out[::-1]
def _parse_tf(tf):
 if not tf or not tf.strip():return _ID
 cur,pos,hit=_ID,0,False
 for m in _TF.finditer(tf):
  if tf[pos:m.start()].strip(_WS):raise ValueError(f"Bad transform: {tf!r}")
  pos,hit,fn,arg=m.end(),True,m.group(1),m.group(2)
  if _NUM.sub("",arg).strip(_WS):raise ValueError(f"Bad args: {fn}({arg})")
  v=[float(x)for x in _NUM.findall(arg)]
  if fn=="matrix"and len(v)==6:st=tuple(v)
  elif fn=="translate"and len(v)in(1,2):st=(1.,0.,0.,1.,v[0],v[1]if len(v)==2 else 0.)
  elif fn=="scale"and len(v)in(1,2):st=(v[0],0.,0.,v[1]if len(v)==2 else v[0],0.,0.)
  elif fn=="rotate"and len(v)in(1,3):
   rad=math.radians(v[0]);cs,sn=math.cos(rad),math.sin(rad);cx,cy=(v[1],v[2])if len(v)==3 else(0.,0.)
   st=(cs,sn,-sn,cs,cx-cs*cx+sn*cy,cy-sn*cx-cs*cy)
  elif fn in("skewX","skewY")and len(v)==1 and abs(math.cos(rad:=math.radians(v[0])))>1e-12:
   t=math.tan(rad);st=(1.,0.,t,1.,0.,0.)if fn=="skewX"else(1.,t,0.,1.,0.,0.)
  else:raise ValueError(f"Unsupported transform: {fn}({arg})")
  cur=_mul(cur,st)
 if not hit or tf[pos:].strip(_WS):raise ValueError(f"Bad transform: {tf!r}")
 return cur
def compute_ctm(el,root=None,*,require_axis_aligned=True):
 ctm=_ID
 for n in _anc(el,root):
  if _is_el(n)and(tf:=n.get("transform"))and tf.strip():ctm=_mul(ctm,_parse_tf(tf))
 a,b,c,d,e,f=ctm
 if require_axis_aligned:
  if abs(b)>1e-6 or abs(c)>1e-6:raise ValueError(f"Non-axis-aligned CTM (b={b:.4g},c={c:.4g})")
  if abs(a*d-b*c)<=1e-12:raise ValueError("Singular CTM")
 return tuple(0. if abs(x)<1e-12 else float(x)for x in(a,b,c,d,e,f))
def local_to_root(x,y,ctm):a,b,c,d,e,f=ctm;return(a*x+c*y+e,b*x+d*y+f)
def root_to_local(x,y,ctm):
 a,b,c,d,e,f=ctm;det=a*d-b*c
 if abs(det)<=1e-12:raise ValueError("Singular CTM")
 dx,dy=x-e,y-f;return((d*dx-c*dy)/det,(-b*dx+a*dy)/det)
def _ctm_fp(el,root=None):
 try:return",".join(f"{(0. if abs(v)<1e-9 else v):.6f}"for v in compute_ctm(el,root,require_axis_aligned=False))
 except ValueError:return"raw:"+"|".join(str(n.get("transform")).strip()for n in _anc(el,root)if _is_el(n)and n.get("transform"))
def canonical_element_bytes(el,*,_stop_id=False,_top=True):
 if el.tag is etree.Comment:return f"<!--{el.text or''}-->".encode()
 if el.tag is etree.ProcessingInstruction:return f"<?{getattr(el,'target','')} {el.text or''}?>".encode()
 if not isinstance(el.tag,str):return b""
 tg=etree.QName(el).localname;j=lambda s:json.dumps(str(s),ensure_ascii=False)
 if _stop_id and not _top and el.get("id"):return f"<{tg} id={j(el.get('id'))}/>".encode()
 ps=[f"<{tg}"]+[f" {k}={j(v)}"for k,v in sorted((str(k),str(v))for k,v in el.attrib.items())]+[">"]
 if(el.text or"").strip():ps.append(el.text.strip())
 for ch in el:
  if(cb:=canonical_element_bytes(ch,_stop_id=_stop_id,_top=False)):ps.append(cb.decode())
  if(ch.tail or"").strip():ps.append(ch.tail.strip())
 ps.append(f"</{tg}>");return"".join(ps).encode()
def canonical_element_hash(el,root=None):return _sha(canonical_element_bytes(el)+f"|ctm={_ctm_fp(el,root)}".encode())
def load_svg(svg_path):
 t=etree.parse(str(svg_path),etree.XMLParser(remove_blank_text=False,huge_tree=True,resolve_entities=False))
 return t,t.getroot()
def save_svg(tree,out_path):
 p=P(out_path);p.parent.mkdir(parents=True,exist_ok=True)
 tree.write(str(p),encoding="utf-8",xml_declaration=True,pretty_print=False)
def find_by_id(root,element_id):f=root.xpath(".//*[@id=$eid]",eid=str(element_id));return f[0]if f else None
def _kv(x,seps):
 if isinstance(x,dict):return list(x.items())
 if isinstance(x,(tuple,list))and len(x)==2:return[tuple(x)]
 if isinstance(x,str):
  s=x.strip();sp=min((s.index(c)for c in seps if c in s),default=-1)
  return[(s[:sp].strip(),s[sp+1:].strip())]if sp>=0 else[(s,None)]
 raise ValueError(f"Bad selector: {x!r}")
def find_target(root,*,id=None,xpath=None,css_class=None,text_regex=None,data_attr=None,tag=None,style_prop=None,index=0):
 if all(v is None for v in(id,xpath,css_class,text_regex,data_attr,tag,style_prop)):raise ValueError("Selector required")
 cs=[n for n in(root.xpath(xpath)if xpath is not None else(root.xpath(".//*[@id=$eid]",eid=str(id))if id is not None else root.iter()))if isinstance(n,etree._Element)and _is_el(n)]
 if xpath is not None and id is not None:cs=[n for n in cs if n.get("id")==str(id)]
 if tag is not None:
  tg=str(tag).strip().lower()
  if not tg:raise ValueError("Blank tag")
  cs=[n for n in cs if _tag(n).lower()==tg]
 if css_class is not None:
  req=set(str(css_class).split())
  if not req:raise ValueError("Blank css_class")
  cs=[n for n in cs if req.issubset((n.get("class")or"").split())]
 if data_attr is not None:
  ps=[(str(k)if str(k).startswith("data-")else f"data-{k}",None if v is None else str(v))for k,v in _kv(data_attr,"=")]
  cs=[n for n in cs if all((n.get(k)is not None if v is None else n.get(k)==v)for k,v in ps)]
 if style_prop is not None:
  sp=[(str(k).strip().lower(),None if v is None else str(v).strip().lower())for k,v in _kv(style_prop,":=")]
  if not sp or any(not k for k,_ in sp):raise ValueError(f"Bad style_prop: {style_prop!r}")
  def _sm(n):
   st=parse_style_dict(n.get("style")or"")
   for k,v in sp:
    cv=st.get(k)or n.get(k)
    if cv is None or(v is not None and cv.strip().lower()!=v):return False
   return True
  cs=[n for n in cs if _sm(n)]
 if text_regex is not None:
  rx=re.compile(text_regex)
  cs=[n for n in cs if _tag(n)=="text"and rx.search("".join(n.itertext()))]or[n for n in cs if _tag(n)=="tspan"and rx.search("".join(n.itertext()))]
 return cs[index]if cs and-len(cs)<=index<len(cs)else None
def _parse_poly(d):
 if not d or _PTOK.sub("",d).strip(_WS):raise ValueError(f"Bad <path d>: {str(d)[:40]!r}")
 toks=_PTOK.findall(d)
 if not toks or toks[0]not in"Mm":raise ValueError("Path must start with M/m")
 pts,cx,cy,sx,sy,cmd,closed,i,n=[],0.,0.,0.,0.,"",False,0,len(toks)
 while i<n:
  if toks[i].isalpha():cmd,i=toks[i],i+1
  elif not cmd:raise ValueError(f"Bad token {toks[i]!r}")
  if cmd in"CcSsQqTtAa":raise ValueError(f"Curved cmd {cmd!r} unsupported")
  if cmd in"Zz":closed,cx,cy,cmd=True,sx,sy,"";continue
  if closed or(cmd in"Mm"and pts):raise ValueError("Multi-subpath unsupported")
  k=1 if cmd in"HhVv"else 2
  if i+k>n or any(toks[j].isalpha()for j in range(i,i+k)):raise ValueError(f"Truncated {cmd!r}")
  ns,i=[float(toks[j])for j in range(i,i+k)],i+k
  if cmd in"MmLl":
   cx,cy=(ns[0],ns[1])if cmd in"ML"else(cx+ns[0],cy+ns[1])
   if cmd in"Mm":sx,sy,cmd=cx,cy,("L"if cmd=="M"else"l")
  elif cmd in"Hh":cx=ns[0]if cmd=="H"else cx+ns[0]
  else:cy=ns[0]if cmd=="V"else cy+ns[0]
  if not pts or math.hypot(cx-pts[-1][0],cy-pts[-1][1])>1e-6:pts.append((cx,cy))
 return pts
def parse_rect_path(d):
 pts=_parse_poly(d)
 if len(pts)>=2 and math.hypot(pts[-1][0]-pts[0][0],pts[-1][1]-pts[0][1])<=1e-6:pts.pop()
 if len(pts)!=4:raise ValueError(f"Expected 4-vertex rect <path>, got {len(pts)}")
 ori=[]
 for k in range(4):
  dx,dy=abs(pts[(k+1)%4][0]-pts[k][0]),abs(pts[(k+1)%4][1]-pts[k][1])
  if(dy<=1e-4 and dx>1e-6)or(dx<=1e-4 and dy>1e-6):ori.append("H"if dy<=1e-4 else"V")
  else:raise ValueError(f"Non-orthogonal edge {k}")
 if ori not in(["H","V","H","V"],["V","H","V","H"]):raise ValueError("Non-rectangular <path>")
 return(min(p[0]for p in pts),min(p[1]for p in pts),max(p[0]for p in pts),max(p[1]for p in pts))
def format_rect_path(xmin,ymin,xmax,ymax,*,precision=3):
 x0,x1,y0,y1=_fmt(xmin,precision),_fmt(xmax,precision),_fmt(ymin,precision),_fmt(ymax,precision)
 return f"M {x0} {y1} L {x1} {y1} L {x1} {y0} L {x0} {y0} Z"
def _set_a(e,eid,a,v,chg):
 if(old:=e.get(a))!=v:chg.append({"id":eid,"field":f"@{a}","before":old,"after":v})
 e.set(a,v)
def set_style_prop(el,prop,value,*,root=None,sync_attr=True):
 if not _is_el(el)or not prop.strip():raise ValueError("Invalid element/prop")
 k,st=prop.strip().lower(),parse_style_dict(el.get("style")or"")
 bs,ba,val=st.get(k),el.get(k),(""if value is None else str(value).strip())
 if val:st[k]=val
 else:st.pop(k,None)
 el.set("style","; ".join(f"{p}:{v}"for p,v in st.items()))if st else el.attrib.pop("style",None)
 if sync_attr:
  av=re.sub(r"\s*!important\s*$","",val,flags=re.I).strip()
  el.set(k,av)if av else el.attrib.pop(k,None)
 warns,dr=[],root if root is not None else(el.getroottree().getroot()if getattr(el,"getroottree",None)and el.getroottree()is not None else None)
 if dr is not None:
  eid,clss,tg=el.get("id")or"",set((el.get("class")or"").split()),_tag(el)
  for sty in dr.xpath(".//*[local-name()='style']"):
   for m in re.finditer(r"([^{}]+)\{([^{}]*)\}",re.sub(r"/\*.*?\*/","","".join(sty.itertext()),flags=re.S)):
    if(dv:=parse_style_dict(m.group(2)).get(k))is None:continue
    for sel in(x.strip()for x in m.group(1).split(",")if x.strip()):
     t=re.split(r"[\s>+~]+",sel)[-1];si,sc,mt=re.findall(r"#([\w-]+)",t),re.findall(r"\.([\w-]+)",t),re.match(r"^([A-Za-z][\w-]*)",t)
     if t=="*"or((si or sc or mt)and(not si or eid in si)and(not sc or set(sc).issubset(clss))and(not mt or mt.group(1)==tg)):
      if"!important"in dv.lower():warns.append(f"<style> '{sel}' '{k}:{dv}' (!important override)")
      elif"#"in sel or"."in sel:warns.append(f"<style> '{sel}' declares '{k}:{dv}'")
 return{"id":el.get("id"),"prop":k,"before_style":bs,"before_attr":ba,"after":val,"warnings":warns}
def _rshape(root,tgt,allowed):
 el=find_by_id(root,tgt)if isinstance(tgt,str)else tgt
 if el is None:raise KeyError(f"Not found: {tgt}")
 eid,t=el.get("id")or str(tgt),_tag(el)
 if t in allowed:return el,el,eid
 if t=="g":
  sh=[c for c in el if _tag(c)in allowed]or[c for c in el.iter()if c is not el and _tag(c)in allowed]
  if len(sh)==1:return el,sh[0],el.get("id")or sh[0].get("id")or str(tgt)
  raise ValueError(f"Group '{eid}' needs 1 {allowed}, got {len(sh)}")
 raise ValueError(f"Target '{eid}' is <{t}>; expected {allowed}")
def set_text(root,element_id,new_text,*,mode="smart",span_index=None):
 if mode not in("smart","replace"):raise ValueError(f"Bad mode {mode!r}")
 _,el,eid=_rshape(root,element_id,("text",));old="".join(el.itertext())
 ret=lambda f,af,**kw:{"id":eid,"field":f,"mode":mode,"before":old,"after":af,**kw}
 clr=lambda n:[n.remove(c)for c in list(n)]
 if mode=="replace":clr(el);el.text=new_text;return ret("text",new_text)
 tsps=[c for c in el if _tag(c)=="tspan"]
 if span_index is not None:
  if not tsps:raise ValueError(f"'{eid}' has no <tspan>")
  ts=tsps[span_index];sb="".join(ts.itertext());clr(ts);ts.text=new_text
  return ret(f"tspan[{span_index}]","".join(el.itertext()),span_index=span_index,span_before=sb,span_after=new_text)
 if not tsps:el.text=new_text;return ret("text",new_text)
 if len(tsps)>1 and(len({t.get("y").strip()for t in tsps if(t.get("y")or"").strip()})>1 or any((m:=_NUM.match((t.get("dy")or"").strip()))and abs(float(m.group(0)))>1e-6 for t in tsps[1:])):
  raise ValueError(f"'{eid}' multiline <tspan>s; pass span_index or mode='replace'")
 sig=lambda n:tuple(sorted({**{a:str(n.get(a)).strip()for a in _SA if n.get(a)is not None},**parse_style_dict(n.get("style")or"")}.items()))
 sigs={sig(t)for t in tsps}|({sig(el)}if((el.text or"").strip()or any((t.tail or"").strip()for t in tsps))else set())
 if len(sigs)>1:raise ValueError(f"'{eid}' mixed-style <tspan>s; pass span_index or mode='replace'")
 f0=tsps[0];clr(f0);f0.text,f0.tail,el.text=new_text,None,None
 for ex in tsps[1:]:el.remove(ex)
 return ret("text",new_text,consolidated_tspans=len(tsps))
def _loc(val,sh,root,rx0,ry0,v):
 c=compute_ctm(sh,root,require_axis_aligned=True);rx,ry=local_to_root(rx0,ry0,c)
 return root_to_local(rx,val,c)[1]if v else root_to_local(val,ry,c)[0]
def _update_error_segment(root,tgt,p1,p2,*,orientation="vertical",coord_space="local",prec=3):
 _,sh,eid=_rshape(root,tgt,("line","path"));tg,v,chg=_tag(sh),orientation=="vertical",[]
 if tg=="line":ox1,oy1,ox2,oy2=(_f(sh,a)for a in("x1","y1","x2","y2"))
 else:
  pts=_parse_poly(sh.get("d")or"")
  if len(pts)!=2:raise ValueError(f"Expected 2-pt error <path>, got {len(pts)}")
  (ox1,oy1),(ox2,oy2)=pts
 if coord_space=="root":
  c=compute_ctm(sh,root,require_axis_aligned=True);r1,r2=local_to_root(ox1,oy1,c),local_to_root(ox2,oy2,c)
  nx1,ny1=root_to_local(r1[0],p1,c)if v else root_to_local(p1,r1[1],c)
  nx2,ny2=root_to_local(r2[0],p2,c)if v else root_to_local(p2,r2[1],c)
 else:nx1,ny1,nx2,ny2=(ox1,p1,ox2,p2)if v else(p1,oy1,p2,oy2)
 if tg=="line":
  for a,val in(("y1",ny1),("y2",ny2))if v else(("x1",nx1),("x2",nx2)):_set_a(sh,eid,a,_fmt(val,prec),chg)
 else:_set_a(sh,eid,"d",f"M {_fmt(nx1,prec)} {_fmt(ny1,prec)} L {_fmt(nx2,prec)} {_fmt(ny2,prec)}",chg)
 return chg
def update_bar(root,bar_target,new_value,baseline,px_per_unit,*,orientation="vertical",coord_space="local",err_stem=None,err_top=None,err_bot=None,new_sd=None,clamp_zero=False,label_target=None,label_text=None,label_offset=8.0,style_updates=None,source_attrs=None):
 if orientation not in("vertical","horizontal")or coord_space not in("local","root")or px_per_unit<=0:raise ValueError("Bad update_bar params")
 meta,sh,eid=_rshape(root,bar_target,("rect","path"));tg,v,u,nv,chg=_tag(sh),orientation=="vertical",float(px_per_unit),float(new_value),[]
 lx0,ly0,lx1,ly1=(_f(sh,"x"),_f(sh,"y"),_f(sh,"x")+_f(sh,"width"),_f(sh,"y")+_f(sh,"height"))if tg=="rect"else parse_rect_path(sh.get("d")or"")
 pa,pb=(baseline-nv*u,baseline)if v else(baseline,baseline+nv*u)
 tip=(min(pa,pb)if nv>=0 else max(pa,pb))if v else(max(pa,pb)if nv>=0 else min(pa,pb))
 va,vb=(_loc(pa,sh,root,lx0,ly0,v),_loc(pb,sh,root,lx0,ly0,v))if coord_space=="root"else(pa,pb)
 nx0,nx1,ny0,ny1=(lx0,lx1,min(va,vb),max(va,vb))if v else(min(va,vb),max(va,vb),ly0,ly1)
 if tg=="rect":
  for k,val in(("y",ny0),("height",ny1-ny0))if v else(("x",nx0),("width",nx1-nx0)):_set_a(sh,eid,k,_fmt(val),chg)
 else:_set_a(sh,eid,"d",format_rect_path(nx0,ny0,nx1,ny1),chg)
 for k,val in(source_attrs or{}).items():_set_a(meta,eid,k if k.startswith("data-")else f"data-{k.replace('_','-')}",str(val),chg)
 for k,val in(style_updates or{}).items():
  r=set_style_prop(sh,k,val,root=root);chg.append({"id":eid,"field":f"style:{k}","before":r["before_style"],"after":r["after"],**({"warnings":r["warnings"]}if r["warnings"]else{})})
 if new_sd is not None:
  sd=abs(float(new_sd));hv,lv=nv+sd,nv-sd
  if clamp_zero:lv,hv=(max(0.,lv),hv)if nv>=0 else(lv,min(0.,hv))
  eh,el_=(baseline-hv*u,baseline-lv*u)if v else(baseline+hv*u,baseline+lv*u);tip=eh if nv>=0 else el_
  for te,s1,s2 in((err_stem,eh if v else el_,el_ if v else eh),(err_top,eh,eh),(err_bot,el_,el_)):
   if te is not None:chg.extend(_update_error_segment(root,te,s1,s2,orientation=orientation,coord_space=coord_space))
 if label_target is not None:
  lm,lbl,leid=_rshape(root,label_target,("text",))
  pos=tip+(-float(label_offset)if(v and nv>=0)or(not v and nv<0)else float(label_offset))
  if coord_space=="root":pos=_loc(pos,lbl,root,_f(lbl,"x"),_f(lbl,"y"),v)
  ax,sp="y"if v else"x",_fmt(pos);_set_a(lbl,leid,ax,sp,chg)
  if label_text is not None and(tr:=set_text(root,lm,label_text,mode="smart"))["before"]!=tr["after"]:chg.append(tr)
  ts=[c for c in lbl if _tag(c)=="tspan"]
  if ts and((len({(t.get("y")or"").strip()for t in ts if(t.get("y")or"").strip()})<=1)if v else len(ts)<=1):
   for ti,t in enumerate(ts):
    if(t.get(ax)or"").strip():_set_a(t,t.get("id")or f"{leid}:tspan[{ti}]",ax,sp,chg)
 return chg
def update_vertical_bar_and_errorbar(root,bar_id,new_value,baseline_y,y_per_unit,err_stem_id=None,err_top_id=None,err_bot_id=None,new_sd=None,label_id=None,label_text=None,label_offset_y=8.0,source_attrs=None):
 return update_bar(root,bar_id,new_value,baseline_y,y_per_unit,err_stem=err_stem_id,err_top=err_top_id,err_bot=err_bot_id,new_sd=new_sd,clamp_zero=(new_value>=0),label_target=label_id,label_text=label_text,label_offset=label_offset_y,source_attrs=source_attrs)
def check_axis_overflow(values,axis_max,*,axis_min=0.0,sds=None,frozen_ids=None):
 up,lo_l,bs=[],[],[]
 for i,rv in enumerate(values):
  if rv is None:continue
  v,sd=float(rv),abs(float(sds[i]))if(sds and i<len(sds)and sds[i]is not None)else 0.
  hi,lo=v+sd,v-sd;bs.extend((lo,hi))
  if hi>axis_max:up.append({"index":i,"value":v,"sd":sd,"upper_bound":round(hi,4),"excess":round(hi-axis_max,4)})
  if lo<axis_min:lo_l.append({"index":i,"value":v,"sd":sd,"lower_bound":round(lo,4),"deficit":round(axis_min-lo,4)})
 ov,fids,dmin,dmax=bool(up or lo_l),list(frozen_ids or[]),(min(bs)if bs else None),(max(bs)if bs else None)
 am,ax=float(axis_min),float(axis_max)
 hr=100. if dmax is None else round(((ax-dmax)/max(ax-am,1e-9))*100.,2)
 rec="ok"if not ov else(f"Overflow; do NOT mutate frozen {fids}."if fids else f"Overflow; widen to [{round(min(am,dmin or am),3)},{round(max(ax,(dmax or ax)*1.1),3)}].")
 return{"overflow":ov,"axis_min":am,"axis_max":ax,"data_min":None if dmin is None else round(dmin,4),"data_max":None if dmax is None else round(dmax,4),"headroom_pct":hr,"upper_overflows":up,"lower_overflows":lo_l,"frozen_ids":fids,"recommendation":rec}
def _id_map(r):return{e.get("id"):e for e in r.xpath(".//*[@id]")if _is_el(e)and e.get("id")}
def _by_ti(r):
 c,m={},{}
 for e in r.iter():
  if _is_el(e):tg=_tag(e);i=c.get(tg,0);c[tg]=i+1;m[(tg,i)]=e
 return m
def _ediff(oe,ee,o_r,e_r,eid,desc=True):
 if oe is None or ee is None:return{"id":eid,"status":"added"if oe is None else"removed","tag":_tag(ee if oe is None else oe)}
 tg=_tag(ee);ds=[{"field":f"@{k}","before":oe.get(k),"after":ee.get(k)}for k in sorted(set(oe.attrib)|set(ee.attrib))if oe.get(k)!=ee.get(k)]
 if tg in("text","tspan","style")and(ot:="".join(oe.itertext()).strip())!=(et:="".join(ee.itertext()).strip()):ds.append({"field":"text","before":ot,"after":et})
 if(oc:=_ctm_fp(oe,o_r))!=(ec:=_ctm_fp(ee,e_r))and not any(d["field"]=="@transform"for d in ds):ds.append({"field":"ancestor_ctm","before":oc,"after":ec})
 if desc and not ds and(oo:=_sha(canonical_element_bytes(oe,_stop_id=True)))!=(eo:=_sha(canonical_element_bytes(ee,_stop_id=True))):ds.append({"field":"descendant_dom","before":oo[:12],"after":eo[:12]})
 return{"id":eid,"status":"modified","tag":tg,"changes":ds}if ds else None
def snapshot_svg(svg_path):
 p=P(svg_path);_,r=load_svg(p)
 es={i:{"tag":_tag(e),"sha256":canonical_element_hash(e,r),"ctm":_ctm_fp(e,r),"attrib":dict(e.attrib),"text":"".join(e.itertext()).strip()if _tag(e)=="text"else None}for i,e in _id_map(r).items()}
 return{"svg_file":p.name,"svg_sha256":sha256_file(p),"viewBox":r.get("viewBox"),"width":r.get("width"),"height":r.get("height"),"element_count":len(es),"elements":es}
def verify_preservation_and_diff(orig_svg,edited_svg,preserve_ids,source_file=""):
 o_p,e_p=P(orig_svg),P(edited_svg);_,o_r=load_svg(o_p);_,e_r=load_svg(e_p);pres,viols=[],[]
 for pid in preserve_ids:
  oe,ee=find_by_id(o_r,pid),find_by_id(e_r,pid)
  if oe is None or ee is None:r="missing_in_original"if oe is None else"missing_in_edited";viols.append(f"Preserved '{pid}' {r}");pres.append({"id":pid,"preserved":False,"reason":r})
  elif(oh:=canonical_element_hash(oe,o_r))!=(eh:=canonical_element_hash(ee,e_r)):
   co=canonical_element_bytes(oe)==canonical_element_bytes(ee)
   viols.append(f"Preserved '{pid}' MODIFIED{' (ancestor CTM)'if co else''} ({oh[:12]}!={eh[:12]})")
   pres.append({"id":pid,"preserved":False,"orig_sha256":oh,"edited_sha256":eh,**({"reason":"ancestor_ctm_changed"}if co else{})})
  else:pres.append({"id":pid,"preserved":True,"sha256":oh})
 om,em,chg=_id_map(o_r),_id_map(e_r),[]
 for eid in sorted(set(om)|set(em)):
  if(d:=_ediff(om.get(eid),em.get(eid),o_r,e_r,eid)):chg.append(d)
 osh,esh=sha256_file(o_p),sha256_file(e_p)
 if not chg and osh!=esh:
  ot,et=_by_ti(o_r),_by_ti(e_r)
  for k in sorted(set(ot)|set(et)):
   if(d:=_ediff(ot.get(k),et.get(k),o_r,e_r,f"{k[0]}[{k[1]}]",False)):
    chg.append(d)
    if len(chg)>=25:break
 return{"schema_version":"2.0","original_svg":o_p.name,"edited_svg":e_p.name,"original_sha256":osh,"edited_sha256":esh,"source_file":source_file,"source_preserving_verified":not viols,"preserved_regions":pres,"violations":viols,"changed_element_count":len(chg),"changed_elements":chg}
def _wjson(p,obj):
 p=P(p).resolve();p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8");return p
def main():
 ap=argparse.ArgumentParser(description="SVG DOM edit engine & verifier (v2.1).")
 sub=ap.add_subparsers(dest="cmd",required=True);ps,pv=sub.add_parser("snapshot"),sub.add_parser("verify")
 for fl in("--svg","--out"):ps.add_argument(fl,required=True)
 for fl,rq in(("--orig",1),("--edited",1),("--preserve-ids",0),("--source-file",0),("--diff-out",0)):pv.add_argument(fl,required=bool(rq),default=""if not rq else None)
 a=ap.parse_args()
 if a.cmd=="snapshot":
  sn=snapshot_svg(P(a.svg).resolve());out=_wjson(a.out,sn)
  safe_print_json({"snapshot_out":out.as_posix(),"element_count":sn["element_count"],"viewBox":sn["viewBox"]});return 0
 df=verify_preservation_and_diff(P(a.orig).resolve(),P(a.edited).resolve(),[x.strip()for x in a.preserve_ids.split(",")if x.strip()],source_file=a.source_file)
 if a.diff_out:_wjson(a.diff_out,df)
 safe_print_json({"source_preserving_verified":df["source_preserving_verified"],"preserved_count":sum(1 for r in df["preserved_regions"]if r.get("preserved")),"changed_element_count":df["changed_element_count"],"violations":df["violations"]})
 return 0 if df["source_preserving_verified"]else 2
if __name__=="__main__":raise SystemExit(main())
