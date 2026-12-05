#!/usr/bin/env python3
"""Tier-B provenance reconciler, TTFont glyph & SVG design auditor (v2.5)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse,csv,io,json,math,re,tempfile,zipfile
from collections import Counter
from decimal import Decimal,InvalidOperation,localcontext
from pathlib import Path
from types import SimpleNamespace as _NS

_SD=str(Path(__file__).resolve().parent)
if _SD not in sys.path:sys.path.insert(0,_SD)
from probe_env import ensure_utf8_stdio,safe_print_json,walk_material_files
from svg_edit_guard import (_anc,_is_el,_parse_color_rgb as _rgb,_parse_color_rgba as _rgba,_parse_float_attr as _fa,_parse_float_str as _fs,_parse_points,_sd,_selector_matches_element as _sel_ok,_style_rules,_tag,_txt,_wcag_contrast_ratio as _wcag,_wjson,compute_ctm,load_svg,local_to_root as _l2r,parse_rect_path,parse_rect_points)
ensure_utf8_stdio()

_EP=r"10(?:\^\{?([+-]?\d+)\}?|([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+))"
_UP=r"(?:%|‰|°[CF]?|[μµA-Za-z]{1,6}(?:\.[A-Za-z]{1,3}\.?)?(?:[·/][μµA-Za-z0-9²³⁴⁵⁶⁷⁸⁹⁰⁺⁻-]+)*)"
_PM=re.compile(r"\s*(?:±|\+/-|\+-)\s*")
_PAR=re.compile(rf"^\s*(.+?)\s*\(\s*([^()]+?)\s*\)(?:\s*{_UP})?\s*$")
_SHX=re.compile(rf"^\s*\(\s*(.+?)\s*\)\s*[×xX*·]\s*{_EP}(?:\s*\S+)?\s*$")
_SCR=re.compile(rf"^\s*([+-]?(?:\d+(?:[.,]\d*)?|\.\d+))\s*[×xX*·]\s*{_EP}\s*$")
_PWR=re.compile(rf"^\s*([+-]?)\s*{_EP}\s*$")
_UNR=re.compile(rf"^(.*?)(?:\s*(?:%|‰|°[CF]?)|\s+{_UP})\s*$")
_SUP=str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻","0123456789+-")
_MISS=set(",na,n/a,nan,inf,-inf,nr,n.r.,nd,n.d.,null,missing,unreported,-,--,–,—,none,未报告,未检出,缺失,#n/a,#value!,#ref!,#div/0!,#name?,#num!,#null!".split(","))
_URL_TOK_RE=re.compile(r"https?://\S+",re.I)
_FILE_TOK_RE=re.compile(r"[^\s,;；，:：()\[\]'\"<>]+\.(?:xlsx?|xlsm|csv|tsv|json|pdf|docx?|pptx?|svg|png|jpe?g|txt|xml|zip|gz|parquet|h5ad?|rds|py)\b",re.I)
_SUP_LOG_RE=re.compile(r"\blog[¹²³⁰⁴⁵⁶⁷⁸⁹]+",re.I)
_T95=(12.706205,4.302653,3.182446,2.776445,2.570582,2.446912,2.364624,2.306004,2.262157,2.228139)
_AGP=(
  ("geomean",re.compile(r"^gm$|\b(?:geo(?:metric)?[\s_-]*mean|geomean|gmean)\b|几何均值|几何平均")),
  ("median",re.compile(r"^med$|\b(?:median|p50)\b|中位数")),
  ("mean",re.compile(r"\b(?:arithmetic[\s_-]*mean|mean|avg|average)\b|均值|平均")),
  ("sum",re.compile(r"\b(?:sum|total)\b")),
  ("sem",re.compile(r"^se$|\b(?:sem|std[\s_-]*err(?:or)?|standard[\s_-]*error)\b|s\.e\.m\.")),
  ("sd",re.compile(r"\b(?:sd|std(?:dev)?|stdev|standard[\s_-]*dev(?:iation)?)\b|s\.d\.")),
  ("ci_low",re.compile(r"\b(?:ci[\s_-]*(?:low|lo|lower|min)|lower[\s_-]*(?:\d+%?[\s_-]*)?ci|lcl)\b")),
  ("ci_high",re.compile(r"\b(?:ci[\s_-]*(?:high|hi|upper|max)|upper[\s_-]*(?:\d+%?[\s_-]*)?ci|ucl)\b")),
)
_OT="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_OO="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_LPT={"pt":1.0,"px":0.75,"pc":12.0,"mm":72/25.4,"cm":72/2.54,"in":72.0,"":1.0}
_SCI=set("±×÷≤≥≠≈−°‰∞µ²³¹")
_GF=set("sans-serif serif monospace cursive fantasy system-ui".split())
_SKIP=set("defs clipPath mask symbol marker pattern metadata".split())
_SHP=set("path line rect circle ellipse polygon polyline".split())
_BT=("rect","path","polygon")
_CMAPS,_FONTS={},{}

def _s(v):return""if v is None else str(v).strip()
def _sp(e,k):return _sd(e).get(k)or _s(e.get(k))
def _ip(e,k):return next((v for n in reversed(_anc(e))if(v:=_sp(n,k))),"")
def _vis(r):return(v:=_f(r))is None or v>0
def _isf(p):
  try:return bool(p)and Path(p).is_file()
  except Exception:return False
def _ti(v):
  try:return None if v is None or isinstance(v,bool)else int(v)
  except Exception:return None
def _ctm(e,r):
  try:return compute_ctm(e,r,require_axis_aligned=False)
  except ValueError:return None
def _df(d):
  if d is None:return None
  try:return v if math.isfinite(v:=float(d))else None
  except(OverflowError,ValueError):return None
def _norm_num(s):
  s=s.strip().replace("−","-").replace("\u00a0","").replace(" ","")
  if","not in s:return s
  if re.fullmatch(r"[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?",s):return s.replace(",","")
  if re.fullmatch(r"[+-]?[1-9]\d{0,2}(?:\.\d{3})+,\d+",s):return s.replace(".","").replace(",",".")
  return s.replace(",",".")if"."not in s and re.fullmatch(r"[+-]?\d+,\d+",s)else"!"
def _exp(a,s):
  t=a or(s.translate(_SUP)if s else"")
  return int(t)if re.fullmatch(r"[+-]?\d+",t)else None

def parse_decimal(raw,*,allow_unit=False):
  """Parse value into finite Decimal (Unicode minus, commas, and 10^k)."""
  if raw is None or isinstance(raw,bool):return None
  if isinstance(raw,(int,float,Decimal)):
    d=Decimal(str(raw)if isinstance(raw,float)else raw)
    return d if d.is_finite()else None
  t=_s(raw).replace("−","-")
  if not t or t.lower()in _MISS:return None
  for c in[t]+([u]if allow_unit and(m:=_UNR.match(t))and(u:=m.group(1).strip())else[]):
    if(m:=_SCR.match(c))and(ex:=_exp(m.group(2),m.group(3)))is not None:s=f"{_norm_num(m.group(1))}E{ex}"
    elif(m:=_PWR.match(c))and(ex:=_exp(m.group(2),m.group(3)))is not None:s=f"{m.group(1)or''}1E{ex}"
    elif(s:=_norm_num(c))in("","!"):continue
    try:
      if(d:=Decimal(s)).is_finite():return d
    except InvalidOperation:pass
  return None

def parse_number(raw):
  """Parse numeric token into finite float."""
  return _df(parse_decimal(raw))

_f=parse_number

def _lpt(raw):
  m=re.match(r"(?i)^\s*([+-]?(?:\d+\.?\d*|\.\d+))\s*(pt|px|mm|cm|in|pc|)\s*$",raw or"")
  return(float(m.group(1))*_LPT[u:=m.group(2).lower()],u)if m else(None,"")

def mpl_display_to_svg_pt(x_disp,y_disp,fig_height_in,dpi=100.0):
  """Convert Matplotlib display pixels to SVG pt."""
  if fig_height_in<=0 or dpi<=0:raise ValueError("fig_height_in and dpi must be > 0")
  return(float(x_disp)/dpi*72.0,(float(fig_height_in)-float(y_disp)/dpi)*72.0)

def _cell_dec(raw):
  pd=lambda x:parse_decimal(x,allow_unit=True)
  im_s=lambda t:(u:=t.strip()).lower()in _MISS or bool((m:=_UNR.match(u))and m.group(1).strip().lower()in _MISS)
  s=_s(raw)
  mk=lambda vd=None,sd=None,im=False,sm=False,st="text":(dict(raw=s,value=_df(vd),sd=_df(sd),is_missing=im,sd_missing=sm,status=st),vd,sd)
  if s.lower()in _MISS:return mk(im=True,st="missing")
  m=_SHX.match(s.replace("−","-"))
  ex=_exp(m.group(2),m.group(3))if m and _PM.search(m.group(1))else None
  expr,sc=(m.group(1),Decimal(f"1E{ex}"))if ex is not None else(s,Decimal(1))
  if _PM.search(expr):
    lt,rt=(x.strip()for x in _PM.split(expr,1))
    vd,sd=pd(lt),pd(rt)
    vd,sd=(None if vd is None else vd*sc),(None if sd is None else sd*sc)
    vm,sm=vd is None and im_s(lt),sd is None and im_s(rt)
    st="missing"if vm else("value_sd_nr"if vd is not None and sm else("value_sd"if vd is not None and sd is not None else"unparsed"))
    return mk(vd,sd,vd is None and(vm or not lt),sm,st)
  if(m:=_PAR.match(s))and(vd:=pd(m.group(1)))is not None:
    inn,out=m.group(2).strip(),m.group(1).strip()
    if inn.endswith("%")and not out.endswith("%"):return mk(vd,st="numeric")
    if(sd:=pd(inn))is not None and sd>=0:return mk(vd,sd,st="value_sd")
    if im_s(inn):return mk(vd,sm=True,st="value_sd_nr")
  vd=pd(s)
  return mk(vd,st="numeric"if vd is not None else"text")

def parse_value_sd_cell(raw):
  """Parse raw cell ('12.5 ± 0.8 μM', '12.5 (1.2)', '42 (65%)', 'NA')."""
  return _cell_dec(raw)[0]

def _dedup_h(raw_h):
  seen,out=set(),[]
  for i,c in enumerate(raw_h):
    b=_s(c)or f"col_{i}";ca,k=b,2
    while ca in seen:ca,k=f"{b}_{k}",k+1
    seen.add(ca);out.append(ca)
  return out

def _rtxt(p):
  raw=p.read_bytes()
  for bms,enc in(((b"\xff\xfe\x00\x00",b"\x00\x00\xfe\xff"),"utf-32"),((b"\xff\xfe",b"\xfe\xff"),"utf-16")):
    if raw.startswith(bms):
      try:return raw.decode(enc)
      except UnicodeDecodeError:pass
  for enc in("utf-8-sig","gb18030","latin-1"):
    try:return raw.decode(enc)
    except UnicodeDecodeError:pass

def _pcol(rw,col):
  return(True,rw[col])if col in rw else next(((True,v)for k,v in rw.items()if _s(k).lower()==col.strip().lower()),(False,None))

def _tmap(rws,pad=None):
  if not rws:return{}
  hd=_dedup_h(rws[0][1])
  return{rn:{h:(r[c]if c<len(r)else pad)for c,h in enumerate(hd)}for rn,r in rws[1:]}

def _pack_cl(cl,pad=None):
  for _ in range(3):
    if len(cl)>1 and cl[0][2]==1 and max(cl[1][2],sum(map(bool,map(_s,cl[1][1]))))>=3:cl.pop(0)
  return _tmap([(rn,rw)for rn,rw,_ in cl],pad)

def _load_xlsx(path,pk,tbls,shs):
  import openpyxl
  ro=path.stat().st_size>5_242_880
  wb=openpyxl.load_workbook(str(path),data_only=True,read_only=ro)
  try:
    shs[pk]=list(wb.sheetnames)
    for sn in shs[pk]:
      ws=wb[sn];g=[list(r)for r in ws.iter_rows(values_only=True)];rc=[sum(map(bool,map(_s,r)))for r in g]
      for c1,r1,c2,r2 in()if ro else(m.bounds for m in ws.merged_cells.ranges):
        if r1<=len(g)and c1<=len(g[r1-1])and _s(tv:=g[r1-1][c1-1]):
          for rw in g[r1-1:r2]:rw[c1-1:c2]=[tv if v is None else v for v in rw[c1-1:c2]]
      tbls[(pk,sn)]=_pack_cl([(i+1,rw,rc[i])for i,rw in enumerate(g)if any(map(_s,rw))])
  finally:wb.close()

def _load_ods(path,pk,tbls,shs):
  from lxml import etree
  with zipfile.ZipFile(str(path),"r")as zf:
    rt=etree.fromstring(zf.read("content.xml"),etree.XMLParser(huge_tree=True,resolve_entities=False))
  sns=[]
  for idx,tbl in enumerate((e for e in rt.iter()if _tag(e)=="table"),1):
    sn,cl,rn=_s(tbl.get(f"{{{_OT}}}name"))or f"Sheet{idx}",[],1
    for re_ in tbl.iter():
      if _tag(re_)!="table-row":continue
      its=[]
      for c in re_:
        if _tag(c)in("table-cell","covered-table-cell"):
          rp=max(1,min(_ti(c.get(f"{{{_OT}}}number-columns-repeated"))or 1,10000))
          v=" ".join(_txt(p).strip()for p in c if _tag(p)=="p").strip()or _txt(c).strip()or _s(c.get(f"{{{_OO}}}value"))
          its.append((v,rp))
      while its and not its[-1][0]:its.pop()
      rw=[v for v,rp in its for _ in range(rp)]
      rr=max(1,_ti(re_.get(f"{{{_OT}}}number-rows-repeated"))or 1)
      if rw:
        nc=sum(map(bool,rw))
        for _ in range(min(rr,50000)):cl.append((rn,rw,nc));rn+=1
      else:rn+=rr
    sns.append(sn);tbls[(pk,sn)]=_pack_cl(cl)
  if not sns:raise ValueError("No tables in ODS")
  shs[pk]=sns

def _load_raw(path,tbls,shs,disc=None):
  pk,ext=str(path.resolve()),path.suffix.lower()
  if pk in shs:return shs[pk]
  add_d=lambda m:disc is not None and m not in disc and disc.append(m)
  if ext in(".csv",".tsv"):
    tx=_rtxt(path);h5="\n".join(tx.splitlines()[:5])
    try:dl="\t"if ext==".tsv"else csv.Sniffer().sniff(h5,",\t;").delimiter
    except Exception:dl=max(",\t;",key=h5.count)
    tbls[(pk,"")],shs[pk]=_tmap([(i,r)for i,r in enumerate(csv.reader(io.StringIO(tx),delimiter=dl),1)if any(map(_s,r))],""),[""]
  elif ext==".json":
    o=json.loads(_rtxt(path))
    its=o if isinstance(o,list)else next((o[k]for k in("rows","data","records")if isinstance(o,dict)and isinstance(o.get(k),list)),())
    tbls[(pk,"")],shs[pk]={_ti(r.get("_row_number")or r.get("_row_index"))or i:r for i,r in enumerate(its,1)if isinstance(r,dict)},[""]
  elif ext in(".xlsx",".xlsm"):_load_xlsx(path,pk,tbls,shs)
  elif ext==".xls":
    ok=False
    try:
      import xlrd
      wb=xlrd.open_workbook(str(path));shs[pk]=[sh.name for sh in wb.sheets()]
      for sh in wb.sheets():
        g=[[sh.cell_value(r,c)for c in range(sh.ncols)]for r in range(sh.nrows)]
        tbls[(pk,sh.name)]=_pack_cl([(i+1,rw,sum(map(bool,map(_s,rw))))for i,rw in enumerate(g)if any(map(_s,rw))])
      ok=bool(shs[pk])
    except Exception:
      try:
        from extract_source import run_soffice_isolated
        with tempfile.TemporaryDirectory(prefix="pr_xls_")as td:
          if(cv:=run_soffice_isolated(path,"xlsx",Path(td)))and cv.is_file():_load_xlsx(cv,pk,tbls,shs);ok=bool(shs.get(pk))
      except Exception:pass
    if not ok:shs[pk]=[];add_d(f"xls_raw_reread_unavailable:{path.name}:fallback_to_ledger")
  elif ext==".ods":
    try:_load_ods(path,pk,tbls,shs)
    except Exception:shs[pk]=[];add_d(f"ods_raw_reread_unavailable:{path.name}:fallback_to_ledger")
  return shs.get(pk,[])

def _make_reader(input_dir,ledger):
  fls,tbls,shs,fld,wlk,lix,lsh,disc={},{},{},set(),False,{},{},[]
  isd=lambda x:isinstance(x,dict)
  ld=ledger.get("input_dir")if isd(ledger)else None
  edir=input_dir if input_dir and input_dir.is_dir()else(Path(str(ld))if ld and Path(str(ld)).is_dir()else None)
  for s in(ledger.get("sources")or())if isd(ledger)else():
    if not isd(s)or not(rel:=_s(s.get("relpath")or s.get("file")).replace("\\","/")):continue
    fks={rel,Path(rel).name}
    if _isf(ap:=s.get("abs_path")):fls.update({k:fls.get(k,Path(ap))for k in fks|{Path(ap).name}})
    ex=s.get("extracted")or{};kd,dt=ex.get("kind"),ex.get("data")
    if kd=="workbook":
      ss=[h for h in ex.get("sheets")or()if isd(h)];lsh.update({k:max(lsh.get(k,0),len(ss))for k in fks})
      ts=[(_s(h.get("sheet")),h)for h in ss]
    elif kd=="table":ts=[("",ex)]
    elif kd=="json":
      rs=dt if isinstance(dt,list)else(dt.get("rows")if isd(dt)else None)
      ts=[("",{"rows":rs})]if isinstance(rs,list)else()
    elif kd=="pptx":ts=[(f"slide_{u.get('slide','')}".strip("_"),t)for u in ex.get("slides")or()if isd(u)for t in u.get("tables")or()]
    else:ts=[(_s(t.get("sheet"))if isd(t)else"",t)for t in ex.get("merged_tables")or ex.get("tables")or()]
    for sh,t in ts:
      il=isinstance(t,list);hd=_dedup_h(t[0])if il and t else(_dedup_h(t["headers"])if isd(t)and isinstance(t.get("headers"),list)else[])
      for i,r in enumerate(t[1:]if il else(t.get("rows")or()if isd(t)else()),1):
        if isd(r)and(rn:=_ti(r.get("_row_number")or r.get("_row_index")or(i if kd in("json","docx","pptx")else None)))is not None:rc=r
        elif isinstance(r,list)and hd:rn,rc=i,{h:(r[c]if c<len(r)else"")for c,h in enumerate(hd)}
        else:continue
        for fk in fks:lix.setdefault((fk,rn),[]).append((sh,rc))
  def read_cell(sf,rn,col,sheet=""):
    nonlocal wlk
    sfn,bn,sl=_s(sf).replace("\\","/").lstrip("./"),Path(sf).name,sheet.lower()
    p=next((c for c in(fls.get(sfn),edir/sfn if edir else None,fls.get(bn))if _isf(c)),None)
    if not p and edir and not wlk:
      wlk=True
      for fp,rel in walk_material_files(edir):fls.setdefault(rel.replace("\\","/"),fp);fls.setdefault(fp.name,fp)
      p=fls.get(sfn)or fls.get(bn)
    om,ns=False,0
    if p and(pk:=str(p.resolve()))not in fld:
      try:sns=_load_raw(p,tbls,shs,disc)
      except Exception:fld.add(pk);sns=()
      if sns:
        om,ns=len(sns)>1 and not sheet,len(sns)
        for sn in(([s for s in sns if s==sheet]or[s for s in sns if s.lower()==sl])[:1]if sheet and sns!=[""]else sns):
          if(rw:=tbls.get((pk,sn),{}).get(rn))is not None and(h:=_pcol(rw,col))[0]:return(True,h[1],True,om,ns)
    nl=lsh.get(sfn)or lsh.get(bn)or 0
    om,ns=om or(nl>1 and not sheet),ns or nl
    for sh,rc in lix.get((sfn,rn))or lix.get((bn,rn))or():
      if(not sl or not sh or sh.lower()==sl)and(h:=_pcol(rc,col))[0]:return(True,h[1],False,om,ns)
    return(False,None,False,om,ns)
  read_cell.disclosures=disc
  return read_cell,edir

def _l1_tol(bd,cd):
  mx=max(abs(bd),abs(cd))
  return Decimal("0.01")*mx if Decimal(0)<mx<Decimal("1e-4")else max(Decimal("1e-6"),Decimal("0.01")*mx)

def _canon_agg(raw):
  return next((nm for nm,rx in _AGP if rx.search(t)),None)if(t:=_s(raw).lower())else None

def _explicit_rows(b,max_span=50000):
  if isinstance(sr:=b.get("source_rows"),(list,tuple)):
    if(rs:=list(dict.fromkeys(v for x in sr if(v:=_ti(x))is not None and v>0))):return rs,False
  if(rg:=b.get("source_range"))is not None:
    lo=hi=None
    if isinstance(rg,dict):lo,hi=_ti(rg.get("start")),_ti(rg.get("end"))
    elif isinstance(rg,str)and(m:=re.fullmatch(r"\s*(\d+)\s*(?:-|\.\.|:)\s*(\d+)\s*",rg)):lo,hi=int(m.group(1)),int(m.group(2))
    if lo is not None and hi is not None and 0<lo<=hi:return(None,True)if hi-lo>max_span else(list(range(lo,hi+1)),False)
  return None,False

def _t_crit(df,lv=0.95):
  try:
    from scipy.stats import t as _st
    if math.isfinite(v:=float(_st.ppf(0.5+lv/2.0,df))):return Decimal(str(v))
  except Exception:pass
  return Decimal(str(_T95[df-1]if df<=10 else 1.959964+2.37/df+2.8/(df*df)))if abs(lv-0.95)<1e-6 and df>=1 else None

def _compute_agg_stats(vs,agg,ilog,wci,ddof,clv):
  with localcontext()as ctx:
    ctx.prec=28;k,dk=len(vs),Decimal(len(vs));sm=sum(vs,Decimal(0));mu,sv=sm/dk,sorted(vs)
    st=dict(sum=sm,mean=mu,median=sv[k//2]if k%2 else(sv[k//2-1]+sv[k//2])/Decimal(2))
    if k>ddof>=0:st["sd"]=(sum(((d-mu)**2 for d in vs),Decimal(0))/Decimal(k-ddof)).sqrt()
    if k>=2:
      sd1=st["sd"]if ddof==1 and"sd"in st else(sum(((d-mu)**2 for d in vs),Decimal(0))/Decimal(k-1)).sqrt()
      st["sem"]=sd1/dk.sqrt()
    npos=(agg=="geomean"or(ilog and wci))and any(d<=0 for d in vs)
    if not npos and(agg=="geomean"or(ilog and wci and k>=2)):
      lvs=[d.ln()for d in vs];lmu=sum(lvs,Decimal(0))/dk;st["geomean"]=lmu.exp()
      if ilog and wci and k>=2 and(tc:=_t_crit(k-1,clv))is not None:
        hf=tc*(sum(((x-lmu)**2 for x in lvs),Decimal(0))/Decimal(k-1)).sqrt()/dk.sqrt()
        st["ci_low"],st["ci_high"]=(lmu-hf).exp(),(lmu+hf).exp()
    elif not ilog and wci and k>=2 and"sem"in st and(tc:=_t_crit(k-1,clv))is not None:
      hf=tc*st["sem"];st["ci_low"],st["ci_high"]=mu-hf,mu+hf
    return st,npos

def _reconcile_l1(mp,rc_fn,ws,ents=None):
  chk=rwn=ltn=agn=mat=mis=0;sms,pd=set(),lambda x:parse_decimal(x,allow_unit=True)
  def nms(bn,sid,om,ns):
    if om and(bn,sid)not in sms:sms.add((bn,sid));ws.append(f"L1 multi-sheet {bn!r} [{sid}] omits source_sheet ({ns})")
  def add_e(sid,sf,rsh,rn,srs,sc,agg,exp,obs,rlit,fraw,err):
    nonlocal mat,mis
    if err:mis+=1
    else:mat+=1
    if ents is not None and len(ents)<200:
      ents.append(dict(svg_id=sid,source_file=sf,source_sheet=rsh or None,source_row=rn,source_rows=srs,source_col=sc,aggregation=agg,expected=_df(exp),observed=_df(obs),raw_literal=rlit,reread_raw=bool(fraw),status="mismatch"if err else"match"))
  for b in(mp.get("elements")if isinstance(mp,dict)else mp)or():
    if not isinstance(b,dict):continue
    sf,sc,rsh=_s(b.get("source_file")),_s(b.get("source_col")),_s(b.get("source_sheet")or b.get("sheet"))
    if not(sf and sc):continue
    bn,sid,ragg=Path(sf).name,_s(b.get("svg_id"))or"?",_s(b.get("aggregation"))
    agg,sht=_canon_agg(ragg),f"[{rsh}]"if rsh else""
    rws,ov=_explicit_rows(b)
    if ov:ws.append(f"L1 range-limit [{sid}] {bn}{sht}[{sc}] {b.get('source_range')!r}");continue
    im=rws is not None and len(rws)>=2
    if b.get("derived")and not(im and agg is not None):continue
    if im and agg is None:ws.append(f"L1 agg-unknown [{sid}] {bn}{sht}:{len(rws)}rows[{sc}] agg={ragg!r}");continue
    if im or(rws and len(rws)==1 and agg is not None):
      vs,rdc,arw,msc,rl1=[],0,False,0,None
      for r in rws:
        ok,rc,frw,om,ns=rc_fn(sf,r,sc,rsh);nms(bn,sid,om,ns)
        if not ok:continue
        rdc,arw=rdc+1,arw or frw;p,cv,_=_cell_dec(rc)
        if len(rws)==1:rl1=p["raw"]
        if p["is_missing"]:msc+=1
        elif cv is not None:vs.append(cv)
      if not rdc:continue
      chk,rwn,agn=chk+1,rwn+int(arw),agn+1
      ctg=rws==list(range(rws[0],rws[-1]+1))
      ref=f"{bn}{sht}:r{rws[0]}-{rws[-1]}({len(rws)})[{sc}]"if ctg else f"{bn}{sht}:rows({len(rws)})[{sc}]"
      bv,bnn,err=pd(b.get("value")),_ti(b.get("n")),False
      if len(rws)>=2 and bnn is not None and bnn!=len(vs):ws.append(f"L1 n-drift [{sid}] {ref} n={len(vs)} vs {bnn}");err=True
      if not vs:
        if msc and bv is not None:ws.append(f"L1 NA->num [{sid}] {ref} all-missing->{b.get('value')}");err=True
        add_e(sid,sf,rsh,None,rws[:100],sc,agg,None,bv,rl1,arw,err);continue
      ilog=agg=="geomean"or _s(b.get("ci_scale")).lower()in("log","log10","ln")or bool(re.search(r"\blog(?:10|2|e)?\b|\bln\b",ragg.lower()))
      wci=agg in("ci_low","ci_high")or b.get("ci_low")is not None or b.get("ci_high")is not None
      ddof=1 if(dd:=_ti(b.get("ddof")))is None else dd;cl=_f(b.get("ci_level"))
      clv=cl/100.0 if cl is not None and 1.0<cl<100.0 else(cl if cl is not None and 0.0<cl<1.0 else 0.95)
      st,npos=_compute_agg_stats(vs,agg,ilog,wci,ddof,clv)
      if npos:ws.append(f"L1 geomean-nonpos [{sid}] {ref}");err=True
      for lb,bd,cd in[("drift",bv,st.get(agg))]+[(f"{ck}-drift",pd(b.get(ck)),st.get(ck))for ck in("ci_low","ci_high","sd","sem")if ck!=agg and b.get(ck)is not None]:
        if bd is not None and cd is not None and abs(bd-cd)>_l1_tol(bd,cd):ws.append(f"L1 {lb} [{sid}] {ref}={cd:.8g} vs {bd}");err=True
      add_e(sid,sf,rsh,None,rws[:100],sc,agg,st.get(agg),bv,rl1,arw,err);continue
    rn=rws[0]if(rws and len(rws)==1)else _ti(b.get("source_row"))
    if not(rn and rn>0):continue
    ok,rc,frw,om,ns=rc_fn(sf,rn,sc,rsh);nms(bn,sid,om,ns)
    if not ok:continue
    chk,rwn=chk+1,rwn+frw;p,cv,csd=_cell_dec(rc)
    er=b["raw"]if"raw"in b else b.get("raw_value",b.get("value"))
    ltn+=er is not None and _s(er)==p["raw"]
    bv,bsd,ref,err=pd(b.get("value")),pd(b.get("sd")),f"{bn}{sht}:r{rn}[{sc}]",False
    if p["is_missing"]and bv is not None:ws.append(f"L1 NA->num [{sid}] {ref} {p['raw']!r}->{b.get('value')}");err=True
    elif p["sd_missing"]and bsd is not None:ws.append(f"L1 NR->SD [{sid}] {ref} {p['raw']!r}->{b.get('sd')}");err=True
    else:
      for lb,bd,cd in(("drift",bv,cv),("sd-drift",bsd,csd)):
        if bd is not None and cd is not None and abs(bd-cd)>_l1_tol(bd,cd):ws.append(f"L1 {lb} [{sid}] {ref}={cd} vs {bd}");err=True
    add_e(sid,sf,rsh,rn,None,sc,None,cv,bv,p["raw"],frw,err)
  return chk,rwn,ltn,agn,mat,mis

def _txy(el,rt):
  if not(c:=_ctm(el,rt)):return None
  ts=next((n for n in el if _tag(n)=="tspan"),el)
  return _l2r(*(_fs((el.get(k)or ts.get(k)or"0").strip(),0.0)for k in"xy"),c)

def _rbb(el,rt):
  if(tg:=_tag(el))not in _BT:return None
  try:
    if tg=="rect":
      if(w:=_fs(el.get("width")))is None or(h:=_fs(el.get("height")))is None:return None
      x,y=_fa(el,"x"),_fa(el,"y");bx=(x,y,x+w,y+h)
    else:bx=parse_rect_path(el.get("d")or"")if tg=="path"else parse_rect_points(el.get("points")or"")
    c=compute_ctm(el,rt)
  except Exception:return None
  xs,ys=zip(*(_l2r(cx,cy,c)for cx in bx[::2]for cy in bx[1::2]))
  return(min(xs),min(ys),max(xs),max(ys))

def _ebb(el,rt):
  if(tg:=_tag(el))not in("circle","ellipse")or not(c:=_ctm(el,rt)):return None
  rx=_fs(el.get("r"if tg=="circle"else"rx"));ry=rx if tg=="circle"else _fs(el.get("ry"))
  return(*_l2r(_fa(el,"cx"),_fa(el,"cy"),c),rx*math.hypot(c[0],c[1]),ry*math.hypot(c[2],c[3]))if(rx or 0)>0 and(ry or 0)>0 else None

def _bar_bb(el,rt,dv):
  if _tag(el)!="g":return _rbb(el,rt)
  cs,q=[],list(el)
  for ch in q:
    if not _is_el(ch)or ch.get("data-value")is not None or(tg:=_tag(ch))in _SKIP:continue
    if tg=="g":q.extend(ch)
    elif(bb:=_rbb(ch,rt)):cs.append(((bb[2]-bb[0])*(bb[3]-bb[1]),bb))
  pos=[c for c in cs if c[0]>1e-6]if abs(dv)>1e-9 else()
  return(max(pos)[1]if pos else cs[0][1])if cs else None

def _tick_num(el):
  ts,rw=[c for c in el if _tag(c)=="tspan"],_txt(el).strip()
  if len(ts)>1:
    inf=[(_lpt(_ip(c,"font-size"))[0]or 10.0,_fs(c.get("y")),_txt(c).strip().replace("−","-"))for c in ts]
    mf,y0=max(x[0]for x in inf),inf[0][1]
    iss=lambda x:x[0]<mf*0.9 or(y0 is not None and x[1]is not None and x[1]<y0-1)
    b,s="".join(x[2]for x in inf if not iss(x)),"".join(x[2]for x in inf if iss(x))
    if b in("10","+10","-10")and s:rw=f"{b}^{s}"
  return _f(rw.replace("−","-").rstrip("% "))

def _tick_pos(te,rt,xy,iy):
  tg=next((a for a in reversed(_anc(te)[:-1])if(a.get("id")or"").startswith("ytick_"if iy else"xtick_")),None)
  for n in tg.iter()if tg is not None else():
    if(nt:=_tag(n))in("use","line")and(c:=_ctm(n,rt)):
      if nt=="use":return(_l2r(_fa(n,"x"),_fa(n,"y"),c)[iy],True)
      a,b=_l2r(_fa(n,"x1"),_fa(n,"y1"),c)[iy],_l2r(_fa(n,"x2"),_fa(n,"y2"),c)[iy]
      if abs(a-b)<=0.5:return(0.5*(a+b),True)
  return(xy[iy],False)

def _ols(xs,ys):
  mx,my=sum(xs)/len(xs),sum(ys)/len(ys);dx,dy=[v-mx for v in xs],[v-my for v in ys]
  sxx,syy,sxy=sum(a*a for a in dx),sum(a*a for a in dy),sum(a*b for a,b in zip(dx,dy))
  return(sl:=sxy/sxx,my-sl*mx,sxy*sxy/(sxx*syy))if sxx>1e-12 and syy>1e-12 else(0.0,my,0.0)

def _ov(a0,a1,b0,b1):return(min(a1,b1)-max(a0,b0))/max(min(a1-a0,b1-b0),1e-6)

def _is_hmap(bs):
  if len(bs)<4:return False
  nc=lambda sv:1+sum(b-a>2.5 for a,b in zip(sv,sv[1:]))
  nx,ny=nc(sorted(0.5*(b[3]+b[5])for b in bs)),nc(sorted(0.5*(b[4]+b[6])for b in bs))
  ws,hs,av=[b[5]-b[3]for b in bs],[b[6]-b[4]for b in bs],[abs(b[2])for b in bs]
  return nx>1 and ny>1 and max(ws)-min(ws)<=2.5 and max(hs)-min(hs)<=2.5 and max(av)>min(av)*1.05+1e-6 and len(bs)>=max(4,int(0.6*nx*ny))

def _is_hbar(bs):
  if len(bs)<2:return False
  px,nx=[b[3]for b in bs if b[2]>0],[b[5]for b in bs if b[2]<0]
  sl,sr=bool(px)and max(px)-min(px)<=2.5,bool(nx)and max(nx)-min(nx)<=2.5
  if not((sl and sr and abs(px[0]-nx[0])<=2.5)if(px and nx)else(sl or sr)):return False
  py=[b[6]for b in bs if b[2]>0]
  return not(len(py)>1 and max(py)-min(py)<=2.5)and not any(_ov(a[4],a[6],b[4],b[6])>=0.5 for i,a in enumerate(bs)for b in bs[i+1:])

def _build_axes(pts,kd,skp):
  cls=[]
  for p in sorted(pts,key=lambda q:q[:3]):
    if(h:=next((c for c in cls if c[0]==p[0]and abs(c[1]-p[1])<=6 and all(abs(q[2]-p[2])>1.5 for q in c[2])),None)):
      h[2].append(p);h[1]=sum(q[1]for q in h[2])/len(h[2])
    else:cls.append([p[0],p[1],[p]])
  out,sk=[],(lambda**kw:skp.append(kw))if skp is not None else(lambda**kw:None)
  for i,(pan,al,cp)in enumerate(cls):
    cp.sort(key=lambda q:q[2]);cs,vs,n=[q[2]for q in cp],[q[4]for q in cp],len(cp)
    if n<2 or vs[0]==vs[1]or len({(b>a)-(b<a)for a,b in zip(vs,vs[1:])})!=1 or(n<3 and not any(q[6]for q in cp)and cs[-1]-cs[0]<30):continue
    nm,sr,md,sl,it=pan or f"{kd}_axis_{i}",None,"linear",0.0,0.0
    if n<3:sr="fewer_than_3_ticks";sk(axis=nm,reason=sr,tick_count=n)
    elif(ls:=_ols(vs,cs))[2]>=0.99 and abs(ls[0])>=1e-9:sl,it=ls[0],ls[1]
    elif all(v>0 for v in vs)and(lg:=_ols([math.log10(v)for v in vs],cs))[2]>=0.99 and abs(lg[0])>=1e-9:
      md,sl,it="log10",lg[0],lg[1];sk(axis=nm,reason="nonlinear_or_log_axis",r2=round(ls[2],4),log10_r2=round(lg[2],4),log10_verified=True)
    else:sr="nonlinear_or_log_axis";sk(axis=nm,reason=sr,r2=round(ls[2],4))
    out.append(_NS(name=nm,pan=pan,al=al,lo=cs[0],hi=cs[-1],anc=next((q[5]for q in cp if q[5]),""),skip=sr,mode=md,sl=sl,it=it,ex=all(q[3]for q in cp)))
  return out

def _reconcile_l2(svg_p,rtol,atol,ws,skp,mks=None):
  rt=load_svg(svg_p)[1]
  def meta(el):
    ps=[(n.get("id")or"",_tag(n))for n in reversed(_anc(el)[:-1])]
    return any(g in _SKIP for _,g in ps),next((i for i,g in ps if g=="g"and re.fullmatch(r"axes_\d+|panel_\w+",i)),""),any(i.startswith("xtick_")for i,_ in ps),any(i.startswith("ytick_")for i,_ in ps)
  yp,xp,bars,crs=[],[],[],[]
  for e in rt.iter():
    if not _is_el(e):continue
    tg=_tag(e)
    if tg=="text":
      sk0,pan,xt,yt=meta(e)
      if sk0 or(vn:=_tick_num(e))is None or(xy:=_txy(e,rt))is None:continue
      anc=_ip(e,"text-anchor").lower()
      xt or yp.append((pan,xy[0],*_tick_pos(e,rt,xy,True),vn,anc,yt))
      yt or xp.append((pan,xy[1],*_tick_pos(e,rt,xy,False),vn,anc,xt))
    elif any(e.get(a)is not None for a in("data-value","data-x","data-y")):
      sk0,pan,_,_=meta(e)
      if sk0:continue
      eid,(dv,dxv,dyv)=e.get("id")or"?",(_f(e.get(a))for a in("data-value","data-x","data-y"))
      if dv is not None and(bb:=_bar_bb(e,rt,dv)):bars.append((eid,pan,dv,*bb))
      elif(dxv,dyv,dv)!=(None,None,None):
        mxy=lambda n:_ebb(n,rt)if _tag(n)=="circle"else((*_l2r(_fa(n,"x"),_fa(n,"y"),cm),0.0,0.0)if _tag(n)=="use"and(cm:=_ctm(n,rt))else None)
        ci=mxy(e)if tg in("circle","use")else None
        if ci is None and tg=="g":
          for wt in("circle","use"):
            cs=[b for c in e.iter()if c is not e and _is_el(c)and _tag(c)==wt and c.get("data-value")is None and all(_tag(a)not in _SKIP for a in _anc(c,e))and(b:=mxy(c))]
            if cs:
              if all(math.hypot(p[0]-cs[0][0],p[1]-cs[0][1])<=0.5 for p in cs[1:]):ci=cs[0]
              break
        if ci:crs.append((eid,pan,dxv,dv if dyv is None else dyv,ci[0],ci[1]))
  ya,xa,sk=_build_axes(yp,"y",skp),_build_axes(xp,"x",None),lambda ax,rs,**kw:skp.append(dict(axis=ax,reason=rs,**kw))
  for i,a in enumerate(ya):
    for b in ya[i+1:]:
      if _ov(a.lo,a.hi,b.lo,b.hi)>=0.5 and abs(a.al-b.al)>15:
        lo,hi=(a,b)if a.al<b.al else(b,a)
        rb=any(0.5*(q[3]+q[5])>hi.al for q in bars if q[6]>=min(lo.lo,hi.lo)-25 and q[4]<=max(lo.hi,hi.hi)+25)
        if(lo.pan and lo.pan==hi.pan)or(hi.anc=="start"and lo.anc in("end","")and not rb):
          for z in(lo,hi):
            if not z.skip:z.skip="dual_y_overlapping_band";sk(z.name,z.skip)
  mch=lambda axs,pan,x0,y0,x1,y1,iy:(sm[0]if len(sm:=[k for k,z in enumerate(axs)if z.pan==pan])==1 else None)if pan else min((k for k,z in enumerate(axs)if(z.al<=x0+15 and z.lo-30<=y0 and(y1<=z.hi+30 or(z.mode=="log10"and y0<=z.hi+30))if iy else z.lo-30<=x0 and x1<=z.hi+30 and abs(z.al-y1)<=350)),key=lambda k:(x0-axs[k].al if iy else abs(axs[k].al-y1)),default=None)
  mat=mis=0
  def chv(mid,dv,z,tip,spn,lb,kd):
    nonlocal mat,mis
    if z.mode=="log10":
      if dv<=0:return 0
      il=(tip-z.it)/z.sl;bad=abs(il-math.log10(dv))>(0.05 if z.ex else 0.15)
      if bad:ws.append(f"L2 [{mid}] (log10) {lb}={dv} vs {10**il:.4g}")
      rec=10.0**il if-300.0<=il<=300.0 else None;ae=None if rec is None else abs(rec-dv);re_=None if ae is None else ae/max(abs(dv),1e-12)
    else:
      inf,exp=(spn/abs(z.sl),abs(dv))if spn is not None else((tip-z.it)/z.sl,dv)
      ae,tol=abs(inf-exp),max(atol,rtol*abs(exp));bad=ae>tol
      if bad:ws.append(f"L2 [{mid}] {lb}={dv} vs {'h'if lb=='data-value'else lb}={inf:.3f} (tol={tol:.3f})")
      rec=(-inf if dv<0 else inf)if spn is not None else inf
      re_=ae/abs(exp)if abs(exp)>1e-12 else(0.0 if ae<=1e-12 else None)
    if bad:mis+=1
    else:mat+=1
    if mks is not None and len(mks)<200:
      r6=lambda x:None if x is None else(round(x,6)if x==0 or abs(x)>=1e-4 else x)
      mks.append(dict(svg_id=mid,kind=kd,axis=z.name,attr=lb,declared_value=dv,recovered_value=r6(rec),abs_error=r6(ae),rel_error=None if re_ is None else round(re_,6),status="mismatch"if bad else"match"))
    return 1
  chk,byp=0,{}
  for b in bars:byp.setdefault(b[1],[]).append(b)
  for pan,pbs in byp.items():
    if _is_hmap(pbs):sk(pan or"panel","heatmap_grid_detected",cell_count=len(pbs));continue
    iy=not _is_hbar(pbs);axs,grp=(ya if iy else xa),{}
    for b in pbs:
      if(ai:=mch(axs,b[1],b[3],b[4],b[5],b[6],iy))is not None:grp.setdefault(ai,[]).append(b)
    if not iy and not grp:sk(pan or"x_axis","horizontal_bars_no_xaxis",bar_count=len(pbs))
    for ai,gbs in grp.items():
      if(z:=axs[ai]).skip:continue
      if iy and _is_hmap(gbs):sk(z.name,"heatmap_grid_detected",cell_count=len(gbs));continue
      pb=[b[6]for b in gbs if b[2]>0]
      if iy and z.mode=="linear"and((len(pb)>1 and max(pb)-min(pb)>2.5)or any(_ov(a[3],a[5],b[3],b[5])>=0.5 and min(a[6],b[6])-max(a[4],b[4])<=2.5 and a[2]*b[2]>0 for i,a in enumerate(gbs)for b in gbs[i+1:])):
        sk(z.name,"stacked_bars_detected");continue
      for b in gbs:
        lc,hc=(b[4],b[6])if iy else(b[3],b[5])
        chk+=chv(b[0],b[2],z,(lc if z.sl<0 else hc)if iy else(hc if z.sl>0 else lc),abs(hc-lc),"data-value","bar")
  for cid,pan,dxv,dyv,cx,cy in crs:
    for val,co,axs,iy,lb in((dyv,cy,ya,True,"data-y"),(dxv,cx,xa,False,"data-x")):
      if val is not None and(ai:=mch(axs,pan,cx,cy,cx,cy,iy))is not None and not axs[ai].skip:chk+=chv(cid,val,axs[ai],co,None,lb,"point")
  return chk,mat,mis,sum(1 for z in(*ya,*xa)if not z.skip)

def _jload(v):return v if v is None or isinstance(v,(dict,list))else(json.loads(Path(v).read_text("utf-8-sig"))if _isf(v)else None)

def reconcile_provenance(svg_path,mapping_path=None,ledger_path=None,input_dir=None,*,ledger=None,mapping=None,rel_tol=0.04,abs_tol=0.25):
  """Run Tier-B Layer 1 (raw source + ledger) and Layer 2 (SVG geometry)."""
  mo,lo=_jload(mapping_path if mapping is None else mapping),_jload(ledger_path if ledger is None else ledger)
  if mapping is None and ledger is None:
    il=isinstance(mo,dict)and bool({"sources","parse_status"}&mo.keys())and"elements"not in mo
    im=isinstance(lo,list)or(isinstance(lo,dict)and bool({"elements","mark_to_cells"}&lo.keys())and"sources"not in lo)
    if(il and(lo is None or im))or(mo is None and im):lo,mo=mo,lo
  rdr,edir=_make_reader(Path(input_dir)if input_dir else None,lo if isinstance(lo,dict)else None)
  ws,sk,a_e,r_m=[],[],[],[]
  l1=rwn=ltn=agn=l1m=l1x=l2=l2m=l2x=cal=0
  if isinstance(mo,(dict,list))and(isinstance(lo,dict)or edir):
    try:l1,rwn,ltn,agn,l1m,l1x=_reconcile_l1(mo,rdr,ws,a_e)
    except Exception as e:ws.append(f"L1:{e}")
  if _isf(svg_path):
    try:l2,l2m,l2x,cal=_reconcile_l2(Path(svg_path),rel_tol,abs_tol,ws,sk,r_m)
    except Exception as e:ws.append(f"L2:{e}")
  disc=list(getattr(rdr,"disclosures",()))
  return dict(skipped=not(l1 or l2 or ws or sk),layer1_checked=l1,layer1_aggregated_checked=agn,layer2_checked=l2,raw_source_reread=rwn>0,raw_rows_checked=rwn,raw_literal_matches=ltn,skipped_axes=sk,warnings=ws,source_audit=dict(checked_count=l1,matched_count=l1m,mismatch_count=l1x,aggregated_count=agn,raw_source_reread=rwn>0,raw_rows_checked=rwn,raw_literal_matches=ltn,disclosures=disc,entries=a_e[:200]),recovered_marks=dict(checked_count=l2,matched_count=l2m,mismatch_count=l2x,axes_calibrated=cal,skipped_axes=sk,marks=r_m[:200]))

def _cmap(fp):
  if fp not in _CMAPS:
    cps=set()
    try:
      from fontTools.ttLib import TTCollection,TTFont
      with(TTCollection if fp[-4:].lower()in(".ttc",".otc")else TTFont)(fp,lazy=True)as o:
        for f in getattr(o,"fonts",(o,)):cps.update(f.getBestCmap()or{})
    except Exception:pass
    _CMAPS[fp]=frozenset(cps)
  return _CMAPS[fp]

def _rfont(fam):
  if(k:=fam.lower())not in _FONTS:
    res=""
    try:
      from matplotlib import font_manager as fm
      hs=sorted(((e.style!="normal",e.weight not in("normal",400),e.fname)for e in fm.fontManager.ttflist if e.name.lower()==k and _isf(e.fname)))
      res=hs[0][2]if hs else(fp if _isf(fp:=fm.findfont(fm.FontProperties(family=fam),fallback_to_default=False))else"")
    except Exception:pass
    _FONTS[k]=res
  return _FONTS[k]

def audit_svg_font_glyphs(svg_path,preserve_ids=None):
  """Audit scientific glyphs via union cmap."""
  rt=load_svg(svg_path)[1]
  fz={s for x in([preserve_ids]if isinstance(preserve_ids,str)else(preserve_ids or()))for p in str(x).split(",")if(s:=p.strip())}
  fsp=lambda d:d.get("font-family")or(m.group(1)if d.get("font")and(m:=re.search(r"(?i)\b\d+(?:\.\d+)?(?:px|pt|em|rem|%|mm|cm|in)(?:/\S+)?\s+(.+)$",d["font"]))else"")
  rls=[(s,fm)for s,dc in _style_rules(rt)if(fm:=fsp(dc))]
  dcf,rls=next((f for s,f in reversed(rls)if s.lower()=="text"),""),[(s,f)for s,f in rls if s.lower()!="text"]
  chk,mis,defs,ws,seen=0,[],[],[],set()
  def go(nd,tx,full,eid):
    nonlocal chk
    cs=[(c,o)for c in tx if 0x2070<=(o:=ord(c))<=0x209F or 0x0370<=o<=0x03FF or c in _SCI]
    if not cs:return
    ancs=_anc(nd)
    sp=next((v for n in reversed(ancs)if(v:=fsp(_sd(n))or n.get("font-family"))),"")or next((f for s,f in reversed(rls)if _sel_ok(s,nd)),dcf)
    ch=list(dict.fromkeys(f for p in sp.split(",")if(f:=p.strip(" '\""))and f.lower()not in _GF))
    if not(ps:=[(f,p)for f in ch if(p:=_rfont(f))])or not(ucm:={cp for _,p in ps for cp in _cmap(p)}):return
    frz,fs,sn=bool(fz and any(a.get("id")in fz for a in ancs)),", ".join(ch),full.strip()[:80]
    for c,cp in cs:
      chk+=1
      if cp not in ucm and(dk:=(hx:=f"U+{cp:04X}",fs,sn[:40],frz))not in seen:
        seen.add(dk);mis.append(dict(char=c,codepoint=hx,font_family=fs,element_id=eid,text_snippet=sn,**({"preserved":True}if frz else{})))
        (ws if frz else defs).append(f"Font {ps[0][0]!r} ({fs}) missing {c!r} ({hx}) in {sn[:55]!r}")
  for t in(n for n in rt.iter()if _tag(n)=="text"and all(_tag(a)not in _SKIP for a in _anc(n)[:-1])):
    full,eid=_txt(t),t.get("id")or""
    for n in t.iter():
      if(n is t or _tag(n)=="tspan")and n.text:go(n,n.text,full,n.get("id")or eid)
      if n is not t and n.tail:go(n.getparent(),n.tail,full,eid)
  return dict(checked_chars=chk,missing_glyphs=mis,defects=defs,warnings=ws)

def _shape_bg(e,tg,r):
  if tg in("rect","path")and(b:=_rbb(e,r)):return("b",b,(b[2]-b[0])*(b[3]-b[1]))
  if tg in("circle","ellipse")and(c:=_ebb(e,r)):return("e",c,math.pi*c[2]*c[3])
  if tg=="polygon"and(m:=_ctm(e,r)):
    try:
      vs=[_l2r(x,y,m)for x,y in _parse_points(e.get("points")or"")];xs,ys=zip(*vs)
      if len(vs)>2:return("p",vs,(max(xs)-min(xs))*(max(ys)-min(ys)))
    except ValueError:pass

def audit_svg_design(svg_path,preserve_ids=None):
  """Tier-B audit: dup IDs, WCAG AA (<4.5), hairlines (<0.35pt), lints."""
  r=load_svg(svg_path)[1]
  fz={s for x in([preserve_ids]if isinstance(preserve_ids,str)else(preserve_ids or()))for p in str(x).split(",")if(s:=p.strip())}
  cnt=Counter(i for e in r.xpath(".//*[@id]")if(i:=e.get("id")));dup=sorted(k for k,v in cnt.items()if v>1)
  ws=[f"Dup @id {k!r} ({cnt[k]}x)"for k in dup]
  vb=[_f(x)for x in(r.get("viewBox")or"").replace(","," ").split()];vba,vbp=0.0,1.0
  if len(vb)==4 and(vb[2]or 0)>0 and(vb[3]or 0)>0:
    vba=vb[2]*vb[3];scs=[w/d for w,d in((_lpt(r.get("width"))[0],vb[2]),(_lpt(r.get("height"))[0],vb[3]))if(w or 0)>0]
    vbp=math.sqrt(scs[0]*scs[1])if len(scs)==2 else(scs[0]if scs else 1.0)
  tpt=lambda raw,el:None if(vp:=_lpt(raw))[0]is None else(_fs(raw,vp[0])*vbp if vp[1]in("","px")else vp[0])*(sc if(sc:=(abs(c[0]*c[3]-c[1]*c[2])**0.5 if(c:=_ctm(el,r))else 1.0))>1e-6 else 1.0)
  inp=lambda px,py,vs:sum(((yi>py)!=(yj>py))and px<(xj-xi)*(py-yi)/((yj-yi)or 1e-12)+xi for(xi,yi),(xj,yj)in zip(vs,vs[-1:]+vs[:-1]))%2==1
  bld=lambda rgb,a,bg:tuple(int(round(c*a+bc*(1.0-a)))for c,bc in zip(rgb,bg))if a<0.999 else rgb
  clp=lambda v:1.0 if v is None else max(0.0,min(1.0,v))
  bg0,bgs,lc,th,am,snk,sup,fps,pps,st=(255,255,255),[],[],[],0,[],[],[],[],[(r,"",1.0,False,False)]
  hbg=lambda px,py:next((cl for kd,g,cl in reversed(bgs)if(kd=="b"and g[0]<=px<=g[2]and g[1]<=py<=g[3])or(kd=="e"and((px-g[0])/g[2])**2+((py-g[1])/g[3])**2<=1)or(kd=="p"and inp(px,py,g))),bg0)
  while st:
    e,acid,eop,ifz,iwm=st.pop()
    if not _is_el(e)or(tg:=_tag(e))in _SKIP or _sp(e,"display").lower()=="none"or _sp(e,"visibility").lower()=="hidden"or(op:=eop*clp(_f(_sp(e,"opacity"))))<=0:continue
    eid,cid=e.get("id"),f"{acid} {e.get('id')or''} {e.get('class')or''}".lower()
    frz,wm=ifz or bool(eid and eid in fz),iwm or("watermark"in(eid or"").lower())
    if(fa:=_rgba(_sp(e,"fill")))and(al:=fa[3]*clp(_f(_sp(e,"fill-opacity")))*op)>0 and(sb:=_shape_bg(e,tg,r)):
      if sb[0]=="b"and vba>0 and sb[2]>=0.85*vba and not bgs:bg0=bld(fa[:3],al,bg0)
      elif sb[2]>4 and al>=0.05:
        g=sb[1];cx,cy=(0.5*(g[0]+g[2]),0.5*(g[1]+g[3]))if sb[0]=="b"else((g[0],g[1])if sb[0]=="e"else(sum(p[0]for p in g)/len(g),sum(p[1]for p in g)/len(g)))
        bgs.append((sb[0],g,bld(fa[:3],al,hbg(cx,cy)if al<0.999 else bg0)))
    if tg=="text"and(tx:=_txt(e).strip()):
      am+=len(re.findall(r"(?:^|[\s(=,;:\[])-(\d)",tx))
      ct=_FILE_TOK_RE.sub(" ",_URL_TOK_RE.sub(" ",tx))
      if re.search(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+){2,}\b",ct)and tx[:60]not in snk and len(snk)<20:snk.append(tx[:60])
      if _SUP_LOG_RE.search(tx)and tx[:60]not in sup and len(sup)<20:sup.append(tx[:60])
      fss=_ip(e,"font-size")
      if(efs:=tpt(fss,e))is not None:
        if re.search(r"suptitle|(?:fig(?:ure)?|main)_title",cid):fps.append(efs)
        elif len(tx)>2 and re.search(r"(?:panel|ax(?:es)?|subplot)_title",cid):pps.append(efs)
      if not(frz or wm)and(fwa:=_rgba(fw)if(fw:=_ip(e,"fill"))else(0,0,0,1.0))and(tal:=fwa[3]*clp(_f(_ip(e,"fill-opacity")))*op)>0:
        bg=bg0
        if(xy:=_txy(e,r)):
          fs,bl=_fs(fss,8.0)or 8.0,_ip(e,"dominant-baseline").lower()
          px=xy[0]+{"end":-2,"middle":0}.get(_ip(e,"text-anchor").lower(),2)
          dy=_s(e.get("dy")or next((c.get("dy")for c in e if _tag(c)=="tspan"and c.get("dy")),""))
          py=xy[1]if bl in("central","middle")else xy[1]+(0.35*fs if bl in("hanging","text-before-edge")else _fs(dy,0.0)*(fs if dy.lower().endswith("em")else 1)-0.3*fs)
          bg=hbg(px,py)
        fg=bld(fwa[:3],tal,bg)
        if(rt:=_wcag(fg,bg))<4.5 and len(lc)<25:
          lc.append(dict(id=eid,text=tx[:50],fg_rgb=list(fg),bg_rgb=list(bg),contrast_ratio=round(rt,2)))
          ws.append(f"Low contrast {rt:.2f} (<4.5) on {tx[:30]!r}")
    if tg in _SHP and(sr:=_rgb(_sp(e,"stroke")))and _vis(so:=_sp(e,"stroke-opacity")):
      gd="grid"in cid or(sr[0]==sr[1]==sr[2]>=195 and(_sp(e,"stroke-dasharray")or(_f(so)or 1)<=0.5))
      if not gd and(sw:=tpt(_sp(e,"stroke-width"),e))and 0<sw<0.35 and len(th)<25:
        th.append(dict(id=eid,tag=tg,stroke_width_pt=round(sw,3)));ws.append(f"Hairline {sw:.3f}pt on <{tg} id={eid!r}>")
    st.extend((c,cid,op,frz,wm)for c in reversed(e))
  ivt=bool(fps and pps and max(pps)>max(fps)+0.1)
  ws.extend(f"Advisory: {m}"for ok,m in((am,f"{am} ASCII minus '-'"),(ivt,f"inverted titles ({max(pps,default=0):.1f}>{max(fps,default=0):.1f}pt)"),(sup,f"Use subscript log₁₀, not superscript log¹⁰: {sup[:3]}"))if ok)
  return dict(duplicate_ids=dup,low_contrast=lc,thin_strokes=th,ascii_minus_count=am,inverted_title_hierarchy=ivt,raw_snake_case_labels=snk,superscript_log=sup,warnings=ws)

def _cell_key(el,ro=None):
  rv=el.get("source_row")if ro is None else ro
  ps=[f"{px}{sv}"for v,px in((el.get("source_file"),""),(el.get("source_sheet")or el.get("sheet"),""),(rv,"row="),(el.get("source_col"),"col="))if(sv:=_s(v))]
  return":".join(ps or([f"entity={_s(el['entity'])}"]if el.get("entity")is not None else()))

def _cell_keys(el):
  srs,_=_explicit_rows(el,max_span=5000)
  if srs:
    out=[ck for r in srs if(ck:=_cell_key(el,r))]
    if(bs:=_cell_key(el))and bs not in out:out.append(bs)
    return out,srs
  return([ck]if(ck:=_cell_key(el))else[]),[]

def reverse_lookup(mapping,*,mark=None,cell=None,row=None,ledger=None,input_dir=None):
  """Trace SVG mark IDs <-> source file/sheet/row/col/value/raw literal."""
  if(mo:=_jload(mapping))is None:raise FileNotFoundError(f"Mapping not found: {mapping!r}")
  lo,isd=_jload(ledger),isinstance(mo,dict)
  nd=lambda k:{str(x):[str(y)for y in(v if isinstance(v,list)else[v])]for x,v in(mo.get(k)or{}).items()}if isd else{}
  m2c,c2m,bid=nd("mark_to_cells"),nd("cell_to_marks"),{}
  for el in(mo.get("elements")if isd else mo)or():
    if isinstance(el,dict)and(sid:=_s(el.get("svg_id"))):
      bid.setdefault(sid,[]).append(el)
      for ck in _cell_keys(el)[0]:
        ck in m2c.setdefault(sid,[])or m2c[sid].append(ck);sid in c2m.setdefault(ck,[])or c2m[ck].append(sid)
  rdr=_make_reader(Path(input_dir)if input_dir else None,lo if isinstance(lo,dict)else None)[0]
  mq,cq,rq=_s(mark)or None,_s(cell)or None,None if row is None else int(row)
  ex,aids=bool(cq and cq in c2m),set(m2c)|set(bid);cids=(aids&{mq})if mq else aids
  if cq:cids&=set(c2m[cq])if ex else{s for ck,ss in c2m.items()if cq.lower()in ck.lower()for s in ss}
  hs=[]
  for sid in sorted(cids):
    rcs,scs=bid.get(sid)or[{"svg_id":sid}],m2c.get(sid,[])
    for rc in rcs:
      rn,(rkl,srs)=_ti(rc.get("source_row")),_cell_keys(rc)
      cks=rkl if len(rcs)>1 and rkl else scs
      if rq is not None and rn!=rq and rq not in srs and not any((km:=re.search(r"(?:^|:)row=(\d+)(?:$|:)",k))and int(km.group(1))==rq for k in cks):continue
      if cq and len(rcs)>1 and rkl and not any((k==cq if ex else cq.lower()in k.lower())for k in rkl):continue
      sf,sc,sh=_s(rc.get("source_file"))or None,_s(rc.get("source_col"))or None,_s(rc.get("source_sheet")or rc.get("sheet"))or None
      rl=rc["raw"]if"raw"in rc else rc.get("raw_value")
      if rl is None and sf and sc and rn and rn>0 and(res:=rdr(sf,rn,sc,sh or""))[0]:rl=_s(res[1])
      ks=rkl if rkl and len(rcs)>1 else(list(scs)or rkl)
      rh=dict(svg_id=sid,cell_keys=ks,source_file=sf,source_sheet=sh,source_row=rn,source_col=sc,value=rc.get("value"),sd=rc.get("sd"),raw_literal=rl,derived=bool(rc.get("derived")))
      if srs:rh["source_rows"]=srs
      hs.append(rh)
  return dict(query=dict(mark=mq,cell=cq,row=rq),match_count=len(hs),marks=sorted({h["svg_id"]for h in hs}),cells=sorted({c for h in hs for c in h["cell_keys"]}),matches=hs)

def main():
  ap=argparse.ArgumentParser(description="Provenance reconciler, glyph & design auditor (v2.5).")
  for fl in"--svg --ledger --mapping --input-dir --out --preserve-ids --mark --cell".split():ap.add_argument(fl,default="")
  for fl in"--glyphs --design --reverse-lookup".split():ap.add_argument(fl,action="store_true")
  for fl,tp,dv in(("--row",int,None),("--rel-tol",float,0.04),("--abs-tol",float,0.25)):ap.add_argument(fl,type=tp,default=dv)
  a=ap.parse_args();em=lambda o,rc=0:(a.out and not rc and _wjson(a.out,o),safe_print_json(o),rc)[2]
  idir,sp,rep=Path(a.input_dir)if a.input_dir else None,Path(a.svg)if a.svg else None,{}
  if a.reverse_lookup:
    if not _isf(a.mapping):return em({"error":"Valid --mapping required"},2)
    rl=reverse_lookup(a.mapping,mark=a.mark,cell=a.cell,row=a.row,ledger=a.ledger if _isf(a.ledger)else None,input_dir=idir)
    if not(a.svg or a.glyphs or a.design):return em(rl)
    rep["reverse_lookup"]=rl
  lo,mo=_jload(a.ledger),_jload(a.mapping)
  if lo is not None or mo is not None or(sp and not(a.glyphs or a.design)):rep["provenance"]=reconcile_provenance(sp,mo,lo,idir,rel_tol=a.rel_tol,abs_tol=a.abs_tol)
  if _isf(sp):
    if a.glyphs:rep["glyphs"]=audit_svg_font_glyphs(sp,a.preserve_ids.split(","))
    if a.design:rep["design"]=audit_svg_design(sp,a.preserve_ids.split(",")if a.preserve_ids else None)
  return em(rep or{"skipped":True})

if __name__=="__main__":
  raise SystemExit(main())
