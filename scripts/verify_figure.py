#!/usr/bin/env python3
"""Step 4-6: Hardened 6-gate Tier-A/Tier-B QA verifier & result.json assembler (v2.5)."""
from __future__ import annotations
import sys
sys.dont_write_bytecode = True
import argparse,ast,hashlib,importlib.metadata as _im,inspect,json,os,platform,re,shutil,subprocess,tempfile,time
from collections import Counter
from itertools import groupby
from pathlib import Path
SCRIPTS_DIR=Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:sys.path.insert(0,str(SCRIPTS_DIR))
import chart_primitives as cp,probe_env as pe
from probe_env import ensure_utf8_stdio,parse_style_dict,sha256_file
ensure_utf8_stdio()
NOISE_LAYER_RE=cp.NOISE_LAYER_RE
HOST_PATH_RE=re.compile(
  r"(?:file:///[A-Za-z0-9_.:/\-]+"
  r"|(?<![A-Za-z0-9_])[A-Za-z]:\\(?:(?:Users|Windows|Program(?:\s*Files)?|Temp|AppData|home|work|data|AI)(?:\\|\b)|[A-Za-z0-9_.\-\u4e00-\u9fff]{2,}\\(?![sdwWbBnrftv](?:[^A-Za-z0-9_.\-\\]|$)))"
  r"|(?<![A-Za-z0-9_])[A-Za-z]:/(?:(?:Users|Windows|Program\s*Files|Temp|AppData|work|data|home)\b|[A-Za-z0-9_.\-\u4e00-\u9fff]{2,}/)"
  r"|(?<![A-Za-z0-9_])/(?:home|Users)/[A-Za-z0-9_.\-]+/"
  r"|(?<![A-Za-z0-9_])/(?:root|tmp|var/folders)/[A-Za-z0-9_.\-]+"
  r"|AppData[/\\]Local[/\\]Temp|Docker[/\\]temp)",re.I)
_HOST_TOK_RE=re.compile(rf"(?:{HOST_PATH_RE.pattern})[^\s'\",}}\]]*",re.I)
_RAW_TEX_RE=re.compile(r"\\math(?:default|regular|rm|it|bf)\{|\$[^$\n]*(?:\\[A-Za-z]+|[\^_]\{?[A-Za-z0-9+\-]+\}?|[A-Za-z]\s*[=<>])[^$\n]*\$")
_SHORT_LBL_RE=re.compile(r"^(?:[0-9.*+−\-±%n=<>p\s/]+|NA|N/A|NR|ND|ns|SD[:\s]*NR|r\s*=\s*[\d.\-]+|\d+(?:\.\d+)?\s*[μu]M)$",re.I)
_TABLE_FILE_RE=re.compile(r"(?:^|[_/\\-])table",re.I)
_MULTIPAGE_PDF_RE=re.compile(r"(?:report|slides|deck|supplement)",re.I)
_PREVIEW_PNG_RE=re.compile(r"(?:^slide_preview|_preview(?:[-_]?\d+)?$)",re.I)
_ASCII_MINUS_RE=re.compile(r"(?:^|[\s(=,\[±])-\d+(?:\.\d+)?")
_THOUSANDS_RE=re.compile(r"(?<!\d,)(?<![.\d])[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?(?=$|[^0-9])")
_SHORT_ASCII_RE=re.compile(r"[A-Za-z0-9]+")
_RASTER_EXTS={".png",".jpg",".jpeg",".tif",".tiff",".bmp",".webp"}
_SKIP_TAGS={"defs","symbol","clippath","mask","pattern"}
_SWATCH_TAGS={"rect","path","line","use","circle","ellipse","polygon"}
_NONE={"","none","transparent"}
_WHITE={"#fff","#ffffff","white","rgb(255,255,255)"}
_LIGHT=_NONE|{"#cccccc","#d1d5db","#e5e7eb"}
_PPE_MSG="Auxiliary input file(s) failed parsing (partial_parse_error); primary source(s) verified."
_EXP_SC_RE=re.compile(r"\b(?:save_clean_svg|savefig|render_svg_to_pdf_and_png|build_pptx_preview|save_svg|write_text|write_bytes)\b")
_SKILL_DEP_RE=re.compile(r"\b(?:chart_primitives|probe_env|extract_source|svg_edit_guard|provenance_reconciler)\b")
_EC="export_checks.json"
_PA={"mode":"preserve_edit","status":"not_applicable_preserve_edit"}
_AUX_RECEIPTS=(_EC,"rerender_check.json","source_audit.json","mark_recovery.json","versions.json","provenance_summary.md")
_R_AUX=("result.json",*_AUX_RECEIPTS)
_aC,_aN,_aA,_aK=ast.Constant,ast.Name,ast.Attribute,ast.Call
STRICT_NONEMPTY_KEYS={"editable_source","exported_files","deliverables","sources","verification","export_checks"}
TERMINAL_STOP_CUE="QA_GREEN_INSPECT_ONCE_AND_STOP"
CALM_GREEN_HINT="QA_GREEN (all Tier-A gates passed). Call read_image ONCE on the rendered PNG; if there is no severe overlap/clip/wrong-data bug, STOP IMMEDIATELY and emit your final summary. Do NOT re-edit for Tier-B warnings or minor polish."
_ins,_rd,_sf,_ps,_sz=isinstance,round,sha256_file,parse_style_dict,lambda p:p.stat().st_size
_ew,_rt=lambda f,s:f.lower().endswith(s),lambda p:p.read_text("utf-8","replace")
_PK=dict(huge_tree=True,resolve_entities=False)
_SPK=dict(capture_output=True,text=True,encoding="utf-8",errors="replace")
_rrx=lambda r:{"rerender_check":r}if r and r.get("status")!="not_run"else{}
_is_st=lambda src:("# SVC_STANDALONE_BUNDLE_V1"in src)or not _SKILL_DEP_RE.search(src)
_as_str_list=lambda v:([v]if v else[])if _ins(v,str)else list(v or[])
_isf=lambda p:bool(p and p.is_file())
_res=lambda **kw:dict(**kw,defects=[],warnings=[])
_csv=lambda s:[x.strip()for x in(s or"").split(",")if x.strip()]
def _split_tokens(raw):
  out,seen=[],set()
  for e in([raw]if _ins(raw,str)else list(raw or[])):
    s=_THOUSANDS_RE.sub(lambda m:m.group(0).replace(",","\x00"),str(e or""))
    for p in s.split(","):
      if(t:=p.replace("\x00",",").strip())and t not in seen:seen.add(t);out.append(t)
  return out
def _has_forbid(tok,text):
  if not tok:return False
  if tok.isascii()and tok.isdigit():return bool(re.search(rf"(?<![A-Za-z0-9_])(?<!\d\.){re.escape(tok)}(?![A-Za-z0-9_])(?!\.\d)",text))
  return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])",text))if len(tok)<=4 and _SHORT_ASCII_RE.fullmatch(tok)else tok in text
def _wdump(p,data):
  p.parent.mkdir(parents=True,exist_ok=True);fd,tmp=tempfile.mkstemp(dir=str(p.parent),prefix=f".{p.name}.",suffix=".tmp")
  try:
    with os.fdopen(fd,"wb")as f:f.write(data);f.flush()
    os.replace(tmp,p)
  except BaseException:
    try:os.unlink(tmp)
    except OSError:pass
    raise
_jdump=lambda p,o:_wdump(p,(json.dumps(o,ensure_ascii=False,indent=2)+"\n").encode())
def _has_kw(fn,kw):
  try:ps=inspect.signature(fn).parameters;return kw in ps or any(p.kind==inspect.Parameter.VAR_KEYWORD for p in ps.values())
  except(TypeError,ValueError):return False
def _pr():
  try:import provenance_reconciler as m;return m
  except ImportError:return None
def _rel(p,base):
  try:return p.resolve().relative_to(base.resolve()).as_posix()
  except ValueError:return p.name
def _jload(p,default=None,enc="utf-8"):
  if _isf(p):
    try:
      d=json.loads(p.read_text(enc))
      return d if(default is None or _ins(d,type(default)))else default
    except Exception:pass
  return{}if default is None else default
def _pick_list(out,req,sfx,exp="",wrk=None):
  if exp.strip():
    rs=[]
    for s in _csv(exp):
      p=Path(s)
      if p.is_absolute()or(out/s).is_file():rs.append(p if p.is_absolute()else out/s)
      elif sfx==".py":rs.append(next((c for c in([p,out.parent/p]+([wrk/p,*([]if len(p.parts)<2 or p.parts[0]not in(wrk.name,"work")else[wrk/Path(*p.parts[1:])])]if wrk else[]))if c.is_file()),out/s))
      else:rs.append(out/s)
    return rs
  return[out/r for r in req if _ew(r,sfx)]or sorted(out.glob(f"*{sfx}"))[:1]
def _pick_json(out,req,exp,kw,fb):
  if exp:p=Path(exp);return p if(p.is_absolute()or p.exists())else out/p
  return next((out/r for r in req if kw in r.lower()and _ew(r,".json")and(out/r).is_file()),(out/fb)if(out/fb).is_file()else next(iter(sorted(out.glob(f"*{kw}*.json"))),None))
def _strip_host_paths(obj):
  if _ins(obj,dict):return{k:_strip_host_paths(v)for k,v in obj.items()}
  if _ins(obj,list):return[_strip_host_paths(v)for v in obj]
  if _ins(obj,str)and HOST_PATH_RE.search(obj):
    bn=lambda s:Path(re.sub(r"^file:///","",s,flags=re.I).replace("\\","/")).name;st=obj.strip()
    return bn(st)if(" "not in st and not st.startswith(("http://","https://"))and HOST_PATH_RE.match(st))else _HOST_TOK_RE.sub(lambda m:bn(m.group(0)),obj)
  return obj
def _num_leaves(o):
  if _ins(o,bool):return 0
  if _ins(o,(int,float)):return 1
  return sum(_num_leaves(v)for v in(o.values()if _ins(o,dict)else o))if _ins(o,(dict,list))else 0
def _is_node_italic(node):
  while node is not None:
    if _ins(node.tag,str):
      st=_ps(node.get("style")or"");fs=(st.get("font-style")or node.get("font-style")or"").lower()
      if fs in("italic","oblique"):return True
      if fs=="normal":return False
      if(fsh:=st.get("font","").lower()):return"italic"in fsh or"oblique"in fsh
    node=node.getparent()
  return False
def _in_skip(n):
  while(n:=n.getparent())is not None:
    if _ins(n.tag,str)and n.tag.rsplit("}",1)[-1].lower()in _SKIP_TAGS:return True
  return False
def _norm_geom(sh,tag):
  if tag=="rect":
    try:return f"wh:{_rd(float(sh.get('width')or 0),1)},{_rd(float(sh.get('height')or 0),1)}"
    except ValueError:return""
  if tag not in("path","polygon"):return""
  tks=re.findall(r"[A-Za-z]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?",sh.get("d"if tag=="path"else"points")or"")
  cs,ns="".join(t for t in tks if t[0].isalpha()),[float(t)for t in tks if not t[0].isalpha()]
  if len(ns)<2:return f"{cs}:{len(ns)}"if cs else""
  if tag=="path"and any(c in"HhVvAa"for c in cs):
    xs,ys,cx,cy,cm,i=[],[],0.,0.,"",0;ar_m={"m":2,"l":2,"t":2,"h":1,"v":1,"a":7,"c":6,"s":4,"q":4}
    while i<len(tks):
      if tks[i][0].isalpha():cm,i=(""if tks[i]in"Zz"else tks[i]),i+1;continue
      ar=ar_m.get(cm.lower(),0)
      if not ar or i+ar>len(tks)or any(x[0].isalpha()for x in tks[i:i+ar]):break
      try:v,i=[float(x)for x in tks[i:i+ar]],i+ar
      except ValueError:break
      cx,cy=(cx+v[0]if cm=="h"else v[0],cy)if cm in"Hh"else(cx,cy+v[0]if cm=="v"else v[0])if cm in"Vv"else((cx+v[-2],cy+v[-1])if cm.islower()else(v[-2],v[-1]))
      if cm in"Aa":xs+=[cx+v[0]];ys+=[cy+v[1]]
      if cm in"Mm":cm="l"if cm=="m"else"L"
      xs+=[cx];ys+=[cy]
    sig=f"{cs}:{len(ns)}:{_rd(max(xs)-min(xs),1)}x{_rd(max(ys)-min(ys),1)}"if xs else f"{cs}:{len(ns)}"
  else:sig=f"{cs}:{len(ns)}:{tuple(_rd(ns[i]-ns[i%2],1)for i in range(min(len(ns),24)))}"
  return hashlib.sha256(sig.encode()).hexdigest()[:8]
def _plen(val,ref=0.):
  s=(val or"").strip()
  if s.endswith("%"):
    try:return(ref*float(s[:-1])/100.)if ref>0 else float(s[:-1])
    except ValueError:return None
  m=re.match(r"^([+-]?(?:\d+\.?\d*|\.\d+))",s);return float(m.group(1))if m else None
def _full_img(root,imgs):
  if len(imgs)!=1:return False
  vb=[float(x)for x in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)",root.get("viewBox")or"")]
  vw,vh=(vb[2],vb[3])if len(vb)==4 and vb[2]>0 and vb[3]>0 else(_plen(root.get("width"))or 0.,_plen(root.get("height"))or 0.)
  iw,ih=_plen(imgs[0].get("width"),vw),_plen(imgs[0].get("height"),vh)
  return bool(vw>0 and vh>0 and iw and ih and iw>=.9*vw and ih>=.9*vh)
def _pick_orig_svg(in_d,pids):
  cs=[fp for fp,_ in pe.walk_material_files(in_d)if fp.suffix.lower()==".svg"]
  if len(cs)<=1 or not pids:return cs[0]if cs else None
  ps=set(pids)
  return max(cs,key=lambda fp:len(set(re.findall(r"""\bid\s*=\s*["']([^"']+)["']""",_rt(fp)))&ps))
def audit_svg_dom(svg_path,require_text,forbid_text,require_italic,orig_svg_path=None,preserve_ids=None,*,allow_images=False,has_raster_materials=False):
  from lxml import etree
  sp,op,pi,is_=svg_path,orig_svg_path,preserve_ids,lambda n:_ins(n.tag,str)
  r=_res(exists=sp.is_file(),valid_xml=False,viewBox=None,svg_sha256=None,has_replacement_char=False,**dict.fromkeys("text_count layer_count total_svg_groups raster_image_count data_source_annotated_count ascii_minus_count".split(),0),**{k:[]for k in"layers svg_cjk_chars missing_required_texts found_forbidden_texts missing_italic_symbols raw_tex_texts missing_glyphs".split()})
  D,W=r["defects"],r["warnings"]
  if not _isf(sp)or _sz(sp)<100:return D.append(f"SVG missing/empty: {sp.name}")or r
  r["svg_sha256"]=_sf(sp);raw=_rt(sp)
  if"\ufffd"in raw:r["has_replacement_char"]=True;D.append("SVG contains U+FFFD")
  px=etree.XMLParser
  try:root,r["valid_xml"]=etree.fromstring(raw.encode(),parser=px(remove_blank_text=False,recover=False,**_PK)),True
  except Exception as e:return D.append(f"SVG XML parse failed: {e}")or r
  xp=lambda n,t:n.xpath(f".//*[local-name()='{t}']")
  r["viewBox"]=root.get("viewBox")
  if not r["viewBox"]:D.append("SVG missing viewBox")
  ed,lys=bool(_isf(op)or pi),[g.get("id")for g in root.xpath(".//*[local-name()='g' and @id]")if is_(g)and g.get("id")]
  r.update(total_svg_groups=len(lys),layers=[y for y in lys if not NOISE_LAYER_RE.match(y)][:40],layer_count=len(lys))
  if len(lys)<2:(W if ed else D).append(f"SVG layers={len(lys)} < 2"+(" (edit)"if ed else""))
  _im=lambda rt:[x for x in xp(rt,"image")if is_(x)and not _in_skip(x)]
  imgs,oi=_im(root),0;r["raster_image_count"]=len(imgs)
  if _isf(op):
    try:oi=len(_im(etree.parse(str(op),px(**_PK)).getroot()))
    except Exception:pass
  if len(imgs)>oi:
    fw=_full_img(root,imgs)
    if allow_images or(has_raster_materials and not fw):W.append(f"SVG embeds {len(imgs)-oi} raster <image>(s) (allowed)")
    else:D.append("SVG wraps entire canvas in a single raster <image>"if has_raster_materials and fw else f"SVG embeds {len(imgs)-oi} new raster <image>(s)")
  r["data_source_annotated_count"]=len(root.xpath(".//*[@data-source-file or @data-source-row or @data-value or @data-mapping-id]"))
  def _wk(nd):
    it=_is_node_italic(nd)
    if nd.text and(nd.text.strip()or"\n"not in nd.text):yield nd.text,it
    for ch in nd:
      if is_(ch):yield from _wk(ch)
      if ch.tail and(ch.tail.strip()or"\n"not in ch.tail):yield ch.tail,it
  txs,runs,cjk,amin=[],[],set(),0
  for t in xp(root,"text"):
    if not is_(t)or _in_skip(t)or not(tx:="".join(t.itertext()).strip()):continue
    txs.append(tx);cjk.update(c for c in tx if"\u4e00"<=c<="\u9fff");amin+=len(_ASCII_MINUS_RE.findall(tx))
    for it,grp in groupby(_wk(t),key=lambda x:x[1]):
      if(s:="".join(x[0]for x in grp).strip()):runs.append((s,it))
  r.update(text_count=len(txs),svg_cjk_chars=sorted(cjk)[:120],ascii_minus_count=amin)
  if len(txs)<6:D.append(f"SVG has only {len(txs)} real <text> element(s) (<6)")
  if(rt:=[x for x in txs if _RAW_TEX_RE.search(x)]):r["raw_tex_texts"]=rt[:8];D.append(f"SVG raw TeX/mathdefault: {rt[:4]}")
  jn="\n".join(txs)
  for k,src,fn,msg in(("missing_required_texts",require_text,lambda x:x not in jn,"SVG missing required text"),("found_forbidden_texts",forbid_text,lambda x:_has_forbid(x,jn),"SVG contains forbidden text"),("missing_italic_symbols",require_italic,lambda x:not any(x in s and it for s,it in runs),"Required italic lacks leaf styling")):
    if(ht:=[x for x in src if x and fn(x)]):r[k]=ht;D.append(f"{msg}: {ht}")
  for lg in root.xpath(".//*[local-name()='g' and (@id='legend' or starts-with(@id,'legend_'))]"):
    if(ne:=sum(is_(tn)and not _in_skip(tn)and bool("".join(tn.itertext()).strip())for tn in xp(lg,"text")))<2:continue
    sigs=[]
    for sh in lg.iter():
      if not is_(sh)or(tg:=sh.tag.rsplit("}",1)[-1])not in _SWATCH_TAGS:continue
      st=_ps(sh.get("style")or"")
      def _inh(k,nd=sh):
        while nd is not None:
          if is_(nd)and(v:=((st if nd is sh else _ps(nd.get("style")or"")).get(k)or nd.get(k)or"").strip())and v.lower()!="inherit":return v
          if nd is lg:break
          nd=nd.getparent()
        return""
      p,sl=lambda k:_inh(k).lower(),lambda k:(st.get(k)or sh.get(k)or"").strip().lower()
      fl,sk,sw,ds=(p(k)for k in("fill","stroke","stroke-width","stroke-dasharray"))
      op_=_inh("opacity");hr,mk,cl=sh.get("{http://www.w3.org/1999/xlink}href")or sh.get("href")or"",p("marker-mid")or p("marker-start")or p("marker-end")," ".join(sorted((sh.get("class")or"").split()))
      if(fl in _WHITE and sk in _LIGHT and not ds and not hr)or(fl in _NONE and sk in _NONE and not hr and not cl):continue
      sigs.append((tg,fl,sk,sw,ds,_inh("fill-opacity")or op_,_inh("stroke-opacity")or op_,op_,hr,mk,sl("r"),sl("rx"),sl("ry"),cl,_norm_geom(sh,tg)))
    u=len(set(sigs))
    if len(sigs)>=2 and u<min(ne,len(sigs))and(u==1 or len(sigs)==ne):D.append(f"Legend '{lg.get('id')}' duplicate swatch styles ({u}/{ne})")
  if(prm:=_pr())and(fg_:=getattr(prm,"audit_svg_font_glyphs",None)):
    try:
      gr=(fg_(sp,preserve_ids=pi)if _has_kw(fg_,"preserve_ids")else fg_(sp))or{}
      r["missing_glyphs"]=list(gr.get("missing_glyphs")or[]);D+=gr.get("defects")or[];W+=gr.get("warnings")or[]
    except Exception:pass
  return r
def audit_pdf(pdf_path,width_bounds_mm=None,svg_cjk_chars=None):
  pp,wb=pdf_path,width_bounds_mm;mp=bool(pp and _MULTIPAGE_PDF_RE.search(pp.stem))
  r=_res(exists=_isf(pp),valid=False,backend="unavailable",pages=0,width_mm=None,height_mm=None,fonts_count=0,extractable_chars=0,cjk_retention_ratio=None,width_ok=True,multipage_allowed=mp)
  D,W=r["defects"],r["warnings"]
  if not _isf(pp)or _sz(pp)<200:return D.append(f"PDF missing/empty: {pp.name if pp else'none'}")or r
  mm,txt,sp,lim,wh,rs=lambda x:_rd(float(x)*25.4/72.,2),"",str(pp),20 if mp else 1,shutil.which,re.search
  def _ok(bk,pgs,w,h,fc,tx):
    nonlocal txt;txt=(tx or"").strip();r.update(backend=bk,pages=pgs,width_mm=mm(w),height_mm=mm(h),fonts_count=fc,extractable_chars=len(txt),valid=True)
  def _run(cmd):
    if not wh(cmd[0]):return None
    p=subprocess.run(cmd,timeout=10,**_SPK);return p.stdout if p.returncode==0 else None
  _pf=lambda:None if(o:=_run(["pdffonts",sp]))is None else sum(bool((m:=rs(r"\s+(yes|no)\s+(?:yes|no)\s+(?:yes|no)\s+\d+\s+\d+\s*$",ln))and m.group(1)=="yes")for ln in o.splitlines()[2:])
  try:
    import fitz
    with fitz.open(sp)as doc:
      r.update(backend="fitz",pages=len(doc))
      if doc:pg,emb,sc=doc[0],_pf(),list(doc[:lim]);_ok("fitz",len(doc),pg.rect.width,pg.rect.height,emb if emb is not None else len({f[0]for q in sc for f in q.get_fonts(full=True)if len(f)>1 and str(f[1]).lower()not in("","n/a")}),"\n".join(q.get_text("text")or""for q in sc))
  except Exception:pass
  if not r["valid"]and any(wh(c)for c in("pdfinfo","pdffonts","pdftotext")):
    try:
      if(o:=_run(["pdfinfo",sp]))is not None:
        if(m:=rs(r"^Pages:\s*(\d+)",o,re.M)):r["pages"]=int(m.group(1))
        if(ms:=rs(r"^Page size:\s*([\d.]+)\s*x\s*([\d.]+)\s*pts",o,re.M)):
          mr,wp,hp=rs(r"^Page rot:\s*(\d+)",o,re.M),float(ms.group(1)),float(ms.group(2))
          if mr and int(mr.group(1))in(90,270):wp,hp=hp,wp
          r.update(width_mm=mm(wp),height_mm=mm(hp))
      if(emb:=_pf())is not None:r["fonts_count"]=emb
      if(o:=_run(["pdftotext","-enc","UTF-8",sp,"-"]))is not None:txt,r["extractable_chars"]=o.strip(),len(o.strip())
      if r["pages"]>=1:r.update(backend="poppler",valid=True)
    except Exception:pass
  if not r["valid"]or r["pages"]<1:
    try:
      import pypdf;rd=pypdf.PdfReader(sp);bk=r["backend"]if r["valid"]else"pypdf";r.update(backend=bk,pages=len(rd.pages))
      if rd.pages:pg,sc=rd.pages[0],rd.pages[:lim];_ok(bk,len(rd.pages),pg.mediabox.width,pg.mediabox.height,max(len((q.get("/Resources")or{}).get("/Font")or{})for q in sc),"\n".join(q.extract_text()or""for q in sc))
    except Exception:pass
  if not r["valid"]:
    try:
      import pdfplumber
      with pdfplumber.open(sp)as pdf:
        r.update(backend="pdfplumber",pages=len(pdf.pages))
        if pdf.pages:pg,sc=pdf.pages[0],pdf.pages[:lim];_ok("pdfplumber",len(pdf.pages),pg.width,pg.height,len({c.get("fontname")for q in sc for c in(q.chars or[])if c.get("fontname")}),"\n".join(q.extract_text()or""for q in sc))
    except Exception:pass
  if not r["valid"]:oh=pp.read_bytes()[:4]==b"%PDF";(W if oh else D).append("All 4 PDF backends unavailable"if oh else f"Invalid PDF header: {pp.name}");return r
  D+=[m for c,m in(((r["pages"]<1 if mp else r["pages"]!=1),f"PDF pages={r['pages']} {'< 1'if mp else'!= 1'}"),((r["fonts_count"]<1),"PDF has 0 embedded fonts"),((r["extractable_chars"]<10),f"PDF chars={r['extractable_chars']} < 10"))if c]
  if svg_cjk_chars:
    ds=set(svg_cjk_chars);rt=sum(c in txt for c in ds);ra=rt/max(len(ds),1);r["cjk_retention_ratio"]=_rd(ra,3)
    if ra<.5:D.append(f"PDF CJK retention {rt}/{len(ds)} ({ra:.0%}) < 50%")
  if not mp and wb and r["width_mm"]is not None and not(wb[0]<=r["width_mm"]<=wb[1]):r["width_ok"]=False;D.append(f"PDF width {r['width_mm']}mm outside [{wb[0]},{wb[1]}]")
  return r
def audit_png(png_path,min_dpi=300,eff_width_mm=90.0,is_preserve_edit=False):
  pp,ip=png_path,is_preserve_edit;pv=bool(pp and _PREVIEW_PNG_RE.search(pp.stem));ed=min(int(min_dpi),100)if pv else int(min_dpi)
  r=_res(exists=_isf(pp),valid=False,px_width=0,px_height=0,dpi=None,target_dpi=ed,is_preview=pv,non_blank=False,edge_dark_ratio=0.,border_clip_suspected=False,blank_band_pct=0.)
  D,W=r["defects"],r["warnings"]
  if not _isf(pp)or _sz(pp)<200:return D.append(f"PNG missing/empty: {pp.name if pp else'none'}")or r
  try:
    import numpy as np;from PIL import Image
    with Image.open(pp)as im:
      im.load();w,h,di=*im.size,im.info.get("dpi");dpi=_rd(float(di[0]),1)if(_ins(di,tuple)and di)else None
      arr=np.asarray(cp._to_rgb_white(im)if hasattr(cp,"_to_rgb_white")else im.convert("RGB"),dtype=np.float32)
      std,g=float(arr.std()),arr.mean(2);tl,bh=min(max(2,int(h*.012)),max(2,h//4)),0
      while bh<tl and float((g[bh]<220).mean())>=.85:bh+=1
      sk=bh>0 and bh+1<h and float((g[bh+1]<220).mean())<.85
      eg=(g[-2:],g[bh:,:2],g[bh:,-2:])if sk else(g[:2],g[-2:],g[:,:2],g[:,-2:])
      er=sum(int((e<180).sum())for e in eg)/max(sum(e.size for e in eg),1);mw,clip,bb,y0=max(120,int(eff_width_mm/25.4*ed*.85)),.015<er<.45,0.,max(2,bh if sk else 0)
      if h-y0>8 and w>8:
        bl=(g[y0:h-2,2:w-2]<245).mean(axis=1)<.002;ink=np.flatnonzero(~bl)
        if len(ink)>=2:
          df=np.diff(np.concatenate(([False],bl[ink[0]:ink[-1]+1],[False])).astype(np.int8));si,ei=np.flatnonzero(df==1),np.flatnonzero(df==-1)
          if len(si):bb=_rd(100.*int((ei-si).max())/max(h,1),2)
      r.update(valid=True,px_width=w,px_height=h,min_px_width=mw,dpi=dpi,pixel_std=_rd(std,2),non_blank=std>4.,edge_dark_ratio=_rd(er,4),border_clip_suspected=clip,blank_band_pct=bb)
      D+=[m for c,m in((std<=4.,f"PNG blank (std={std:.2f})"),(w<mw,f"PNG width {w}px < {mw}px"),(dpi is None or dpi<ed-(1 if pv else 10),f"PNG DPI={dpi} < {ed}"))if c]
      if clip:(W if ip else D).append(f"PNG border dark {er:.2%} > 1.5%"+(" (preserve-edit)"if ip else""))
      elif .003<er<=.015:W.append(f"PNG border dark {er:.2%} (Tier-B 0.3-1.5%)")
      if bb>12.:W.append(f"PNG internal blank horizontal band {bb:.1f}% > 12% (Tier-B)")
  except Exception as exc:D.append(f"PNG audit error: {exc}")
  return r
def _ish(shs):
  for s in shs:
    yield s
    if getattr(s,"shape_type",None)==6 and hasattr(s,"shapes"):yield from _ish(s.shapes)
def _ipic(s):
  st=getattr(s,"shape_type",None)
  if st==13:return True
  if st==14:
    try:
      if hasattr(s,"image")and s.image:return True
    except Exception:pass
    try:return bool(s._element.xpath(".//*[local-name()='blip']"))
    except Exception:pass
  return False
def _est_pptx_w(txt,fs,bold):
  w=sum(1. if(0x2E80<=o<=0x9FFF or 0xAC00<=o<=0xD7AF or 0xFF01<=o<=0xFF60 or 0x3000<=o<=0x30FF)else 1.5 if c=="\t"else .30 if c in" iIl1|!.,;:'\"()[]{}"else .78 if c in"MW@#%&mw—–±×"else .64 if"A"<=c<="Z"else .53 for c in txt for o in(ord(c),))
  return w*fs*(1.07 if bold else 1.)
def audit_pptx(pptx_path):
  pp=pptx_path
  if not pp:return _res(skipped=True)
  r=_res(exists=pp.is_file(),valid=False,slides=0,picture_count=0,chart_count=0,text_chars=0);D,W,ga=r["defects"],r["warnings"],getattr
  if not _isf(pp)or _sz(pp)<1000:return D.append(f"PPTX missing/empty: {pp.name}")or r
  try:
    from pptx import Presentation;prs=Presentation(str(pp));a_,pt="{http://schemas.openxmlformats.org/drawingml/2006/main}",12700.
    shs=[s for sl in prs.slides for s in _ish(sl.shapes)];st_=lambda s:ga(s,"shape_type",None)
    pc,cc=sum(_ipic(s)for s in shs),sum(st_(s)==3 or(st_(s)==14 and ga(s,"has_chart",False))for s in shs)
    tc=sum(len((ga(s,"text","")or"").strip())for s in shs if ga(s,"has_text_frame",False))+sum(len((c.text or"").strip())for s in shs if ga(s,"has_table",False)for rw in s.table.rows for c in rw.cells)
    ovfs=[]
    for si,sl in enumerate(prs.slides,1):
      for s in _ish(sl.shapes):
        if not ga(s,"has_text_frame",False)or not(sw:=ga(s,"width",None))or sw<=0:continue
        tf=s.text_frame;bp=ga(tf,"_bodyPr",None)
        if bp is None or(bp.get("wrap")or"").lower()!="none"or bp.find(a_+"spAutoFit")is not None:continue
        na=bp.find(a_+"normAutofit");sc_=float(na.get("fontScale"))/1e5 if(na is not None and na.get("fontScale"))else 1.
        if(iw:=(float(sw)-int(bp.get("lIns")or 91440)-int(bp.get("rIns")or 91440))/pt)<=0:continue
        for pa in tf.paragraphs:
          if not(pa.text or"").strip():continue
          pfs=(pa.font.size/pt)if pa.font.size else 12.;pb=bool(pa.font.bold);lw,lt,mw,mt=0.,"",0.,""
          for rt_,rfs,rb in[(rn.text or"",(rn.font.size/pt)if rn.font.size else pfs,pb if rn.font.bold is None else bool(rn.font.bold))for rn in pa.runs]or[(pa.text or"",pfs,pb)]:
            for k,sg in enumerate(re.split(r"[\n\x0b]",rt_)):
              if k:mw,mt=(lw,lt)if lw>mw else(mw,mt);lw,lt=0.,""
              lw+=_est_pptx_w(sg,rfs*sc_,rb);lt+=sg
          mw,mt=(lw,lt)if lw>mw else(mw,mt)
          if mw>iw*1.12 and mw-iw>12.:ovfs.append(f"s{si} {ga(s,'name','shape')}: {mw:.0f}>{iw:.0f}pt ({mt.strip()[:28]!r})")
    r.update(slides=len(prs.slides),picture_count=pc,chart_count=cc,text_chars=tc,**({"text_overflows":ovfs[:8]}if ovfs else{}))
    if not any(sl.shapes for sl in prs.slides):D.append("PPTX has 0 non-empty slides")
    elif pc+cc<1:D.append("PPTX has 0 embedded picture (shape_type==13/14) or chart (shape_type==3) shapes")
    else:
      r["valid"]=True
      if ovfs:D.append(f"PPTX non-wrapping text horizontal overflow ({len(ovfs)}): {ovfs[:4]}")
      if tc==0:W.append("PPTX has 0 text/caption characters")
  except Exception as exc:D.append(f"PPTX open failed: {exc}")
  return r
_GATE5_JS=r"""async()=>{
await document.fonts.ready;const S=document.querySelector('svg');if(!S)return{error:'no_svg'};
const M=Math,P=parseFloat,A=M.abs,H=M.hypot,B=e=>e.getBoundingClientRect(),C=e=>getComputedStyle(e),G=e=>(e&&e.getAttribute('id'))||'',Q=(e,s)=>e.querySelectorAll(s);
const SK=/^(defs|symbol|clippath|mask|pattern)$/i,FZ=new Set(__PRES_IDS__),sk=e=>{for(let c=e.parentElement;c&&c!==S;c=c.parentElement)if(SK.test(c.tagName))return 1;};
const lt=(f,o)=>{if(/^(#fff(fff)?|white)$/.test(f))return o>=.5;const m=f.match(/^rgba?\((\d+),(\d+),(\d+)(?:,([\d.]+))?\)$/);return!!m&&+m[1]>=240&&+m[2]>=240&&+m[3]>=240&&o*(m[4]==null?1:+m[4])>=.5;};
const sr=B(S),dm=new Map();Q(S,'*').forEach((n,i)=>dm.set(n,i));
const cv=document.createElement('canvas');cv.width=cv.height=40;const x2=cv.getContext('2d');
const gs=(c,f)=>{x2.clearRect(0,0,40,40);x2.fillStyle='#000';x2.font=f;x2.textBaseline='top';x2.fillText(c,4,4);const d=x2.getImageData(0,0,40,40).data;let k=0,h=0;for(let i=3;i<d.length;i+=4){const a=d[i]>20?1:0;k+=a;h=(h*31+(a?i:0))%1000000007;}return{k,h};};
const pr=(a,x,y)=>{let l=1e9,h=-1e9;for(const v of a){const s=v[0]*x+v[1]*y;l=M.min(l,s);h=M.max(h,s);}return[l,h];};
const sat=(p,q)=>{const z=pl=>{const o=[];for(let k=0;k<2;k++){const[x1,y1]=pl[k],[x2,y2]=pl[k+1],dx=x2-x1,dy=y2-y1,L=H(dx,dy);if(L<1e-6)return;const[a0,a1]=pr(p,-dy/L,dx/L),[b0,b1]=pr(q,-dy/L,dx/L),v=M.min(a1,b1)-M.max(a0,b0);if(v<=0)return;o.push(v);}return o;};const u=z(p),v=u&&z(q);return v&&(u[0]*u[1]<=v[0]*v[1]?u:v);};
const spP=e=>{const d=e.getAttribute('d')||'';if((d.match(/[Mm]/g)||[]).length<2||/[CcSsQqTtAa]/.test(d))return;const t=d.match(/[MmLlHhVvZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?/g)||[],sb=[];let c='',x=0,y=0,sx=0,sy=0,i=0,u,sc;const n=()=>i<t.length&&!/^[A-Za-z]$/.test(t[i])?P(t[i++]):null;while(i<t.length){if(/^[A-Za-z]$/.test(t[i])){c=t[i++];if(c=='Z'||c=='z'){x=sx;y=sy;c='';}continue;}if(/[MmLl]/.test(c)){const a=n(),b=n();if(a==null||b==null)break;x=c>'Z'?x+a:a;y=c>'Z'?y+b:b;if(/[Mm]/.test(c)){sx=x;sy=y;sb.push(u=[[x,y]]);c=c=='m'?'l':'L';}else u&&u.push([x,y]);}else if(/[HhVv]/.test(c)){const a=n();if(a==null)break;if(/[Hh]/.test(c))x=c=='h'?x+a:a;else y=c=='v'?y+a:a;u&&u.push([x,y]);}else i++;}try{sc=e.getScreenCTM();}catch(_){}if(!sc||sb.length<2)return;const o=[];for(const ps of sb){if(ps.length<2)continue;let a=1e9,b=1e9,c_=-(1e9),d_=-(1e9);for(const[p,q]of ps){const px=sc.a*p+sc.c*q+sc.e-sr.left,py=sc.b*p+sc.d*q+sc.f-sr.top;a=M.min(a,px);c_=M.max(c_,px);b=M.min(b,py);d_=M.max(d_,py);}const w=c_-a,h=d_-b,ih=h<=3&&w>=8;if(ih||(w<=3&&h>=8))o.push({x:a,y:b,w,h,ih});}return o;};
const it=[],ob=[],oa=[],tc=[],cf=new Map();
const ck=(s,ow,et)=>{const gh=s.match(/[\u4e00-\u9fff\u0391-\u03c9\u2070-\u209f\u2200-\u22ff±×÷°µ]/g);if(!gh)return;const f=`24px ${C(ow).fontFamily||'sans-serif'}`;let nd=cf.get(f);if(!nd)cf.set(f,nd=gs('\u0378',f));for(const ch of[...new Set(gh)].slice(0,12)){const sg=gs(ch,f);if(!sg.k||(nd.k&&sg.k===nd.k&&sg.h===nd.h)){tc.includes(ch)||tc.push(ch);et.includes(ch)||et.push(ch);}}};
const wn=(nd,ow,et)=>{for(const c of nd.childNodes)c.nodeType===3?(c.nodeValue||'').trim()&&ck(c.nodeValue.trim(),ow,et):c.nodeType===1&&wn(c,c,et);};
for(const el of Q(S,'text')){
if(sk(el))continue;const tx=(el.textContent||'').trim();if(!tx)continue;
const cs=C(el);if(cs.display=='none'||cs.visibility=='hidden'||P(cs.opacity||1)==0)continue;
const r=B(el),rx=r.left-sr.left,ry=r.top-sr.top;let rt=0,fs=1,sc;
try{const c=el.getCTM();if(c&&((A(c.a)>1e-3&&A(c.b)>1e-3)||(A(c.c)>1e-3&&A(c.d)>1e-3)))rt=1;sc=el.getScreenCTM();if(sc)fs=H(sc.b,sc.d)||H(sc.a,sc.c)||1;}catch(_){}
let o=[[rx,ry],[rx+r.width,ry],[rx+r.width,ry+r.height],[rx,ry+r.height]];
if(rt&&sc)try{const b=el.getBBox();if(b.width>0&&b.height>0){const tp=(u,v)=>[sc.a*u+sc.c*v+sc.e-sr.left,sc.b*u+sc.d*v+sc.f-sr.top];o=[tp(b.x,b.y),tp(b.x+b.width,b.y),tp(b.x+b.width,b.y+b.height),tp(b.x,b.y+b.height)];}}catch(_){}
ob.push(o);oa.push(H(o[1][0]-o[0][0],o[1][1]-o[0][1])*H(o[2][0]-o[1][0],o[2][1]-o[1][1]));
let hl=0;const pe=el.parentElement;
if(pe&&/^g$/i.test(pe.tagName))for(const s of[pe,pe.parentElement].filter(e=>e&&/^g$/i.test(e.tagName)&&(e===pe||Q(e,'text').length===1))){if(hl)break;for(const sb of Q(s,'path,rect')){const z=C(sb);if(lt((z.fill||'').replace(/\s+/g,'').toLowerCase(),P(z.opacity||1)*P(z.fillOpacity||1))){const br=B(sb);if(br.width>=r.width*.75&&br.height>=r.height*.65&&br.width<=r.width*2.5&&br.height<=r.height*2.5){hl=1;break;}}}}
const ai=[];let il=0,cu=pe;
while(cu&&cu!==S){const id=G(cu);if(id){ai.push(id);if(id=='legend'||id.startsWith('legend_'))il=1;}cu=cu.parentElement;}
const tss=[...Q(el,'tspan')].filter(n=>(n.textContent||'').trim()),hd=[...el.childNodes].some(c=>c.nodeType===3&&(c.nodeValue||'').trim());
const ns=(hd||!tss.length?[{n:el,s:P(cs.fontSize||0)*fs,d:1}]:[]).concat(tss.map(n=>({n,s:P(C(n).fontSize||0)*fs,d:0})));
const mx=M.max(...ns.map(a=>a.s)),mx0=mx/(fs||1),bN=ns.find(a=>a.s>=mx*.95&&a.n.hasAttribute('y')),bY=bN?P(bN.n.getAttribute('y')):NaN;
const sub=a=>{if(a.d||a.s>=mx*.85||a.s<mx*.55||(a.n.textContent||'').trim().length>4)return 0;const n=a.n,ga=k=>n.getAttribute(k),dy=P(ga('dy')||0);let d;return/sub|super/i.test(C(n).baselineShift||ga('baseline-shift')||'')||(dy&&!n.hasAttribute('x')&&A(dy)<mx0*.85)||(!isNaN(bY)&&n.hasAttribute('y')&&(d=A(P(ga('y'))-bY))>.5&&d<mx0*.9);};
const ef=ns.filter(a=>!sub(a)),fS=M.min(...(ef.length?ef:ns).map(a=>a.s)),et=[],eid=G(el);wn(el,el,et);
it.push({id:eid,pi:G(pe),ai,ip:FZ.has(eid)||ai.some(x=>FZ.has(x)),il,rt,hl,di:dm.get(el)||0,t:tx,x:rx,y:ry,w:r.width,h:r.height,fs:fS,...(et.length?{tf:et}:{})});
}
const rv={};
for(let i=0;i<it.length;i++){const a=it[i];for(let j=i+1;j<it.length;j++){const b=it[j];if(!a.rt&&!b.rt)continue;if(a.x+a.w<=b.x||b.x+b.w<=a.x||a.y+a.h<=b.y||b.y+b.h<=a.y)continue;const ov=sat(ob[i],ob[j]);if(ov)rv[`${i},${j}`]=[ov[0],ov[1],M.min(oa[i],oa[j])];}}
const ln=[];
for(const el of Q(S,'line,path')){
if(sk(el))continue;const cs=C(el),st=(cs.stroke||'').toLowerCase();
if(cs.display=='none'||cs.visibility=='hidden'||!st||st=='none'||st=='transparent'||P(cs.strokeWidth||0)<=.1)continue;
let k=0,a=el.parentElement;const pg=G(a);
while(a&&a!==S){if(/tick|axis|grid|legend|text_/i.test(G(a))){k=1;break;}a=a.parentElement;}
if(k)continue;const r=B(el),ih=r.height<=3&&r.width>=30;if(!ih&&!(r.width<=3&&r.height>=20))continue;
const d=(cs.strokeDasharray||'').trim(),ds=!!(d&&d!='none'),di=dm.get(el)||0,sb=el.tagName.toLowerCase()=='path'?spP(el):0;
for(const q of(sb||[{x:r.left-sr.left,y:r.top-sr.top,w:r.width,h:r.height,ih}]))ln.push({di,pg,ds,...q});
}
return{svgW:sr.width,svgH:sr.height,wMm:__W_MM__,it,ln,tc,rv};
}"""
def _eval_svg(br,p,pids=None):
  sc,(wm,hm)=cp.sanitize_svg_for_html5(p),cp.parse_svg_dimensions_mm(p);pg=br.new_page(viewport=dict(width=max(800,int(_rd(wm*96/25.4))+40),height=max(600,int(_rd(hm*96/25.4))+40)))
  try:
    pg.set_default_timeout(15000);pg.route("**/*",lambda r:r.abort()if r.request.url.startswith(("http://","https://"))else r.continue_())
    pg.set_content(f"<!doctype html><html><head><meta charset='utf-8'><style>html,body{{margin:0;padding:0;background:#fff}}body>svg{{display:block;width:{wm}mm;height:{hm}mm}}</style></head><body>{sc}</body></html>",wait_until="load")
    return pg.evaluate(_GATE5_JS.replace("__W_MM__",str(wm)).replace("__PRES_IDS__",json.dumps(list(pids or[]),ensure_ascii=False)))
  finally:pg.close()
def _extract_browser_geometry(svg_path,fc=None,pids=None,op=None):
  from playwright.sync_api import sync_playwright
  with sync_playwright()as p:
    br=pe.launch_chromium_safe(p,fontconfig_file=fc)
    try:
      dt=_eval_svg(br,svg_path,pids)
      if not _isf(op):return dt
      try:od=_eval_svg(br,op)
      except Exception:od={}
      return dt,od
    finally:br.close()
def _pair_ov(a,b,i,j,rv,p2p):
  if a.get("rt")or b.get("rt"):
    if not(ro:=rv.get(f"{i},{j}")):return None
    ox,oy,ma=ro[0]*p2p,ro[1]*p2p,max(ro[2]*p2p*p2p,1.)
  else:ox,oy,ma=(min(a["x"]+a["w"],b["x"]+b["w"])-max(a["x"],b["x"]))*p2p,(min(a["y"]+a["h"],b["y"]+b["h"])-max(a["y"],b["y"]))*p2p,max(min(a["w"]*a["h"],b["w"]*b["h"])*p2p*p2p,1.)
  return None if(ox<=.4 or oy<=.4)else(ox,oy,ox*oy,(ox*oy)/ma)
def _find_cuts(its,lns,p2p):
  cs=[]
  for it in its:
    if it["il"]or it["w"]<=2 or it["h"]<=2 or any("tick"in a.lower()or"axis"in a.lower()for a in it["ai"])or not _SHORT_LBL_RE.match(it["t"]):continue
    tx,ty,tw,th=it["x"],it["y"],it["w"],it["h"]
    for l in lns:
      if(l["pg"]and l["pg"]==it["pi"]and l["pg"].startswith("text_"))or(it["hl"]and l["di"]<it["di"]):continue
      hm=l["ih"];p0,p1,lp,ls=(ty,th,l["y"],l["h"])if hm else(tx,tw,l["x"],l["w"]);q0,q1,lq,lt=(tx,tw,l["x"],l["w"])if hm else(ty,th,l["y"],l["h"])
      if p0+p1*.18<=lp+.5*ls<=p0+p1*.82 and(sp:=(min(q0+q1,lq+lt)-max(q0,lq))*p2p)>4.:cs.append(dict(text=it["t"],kind=("dashed_ref_line"if l["ds"]else"horizontal_line")if hm else"vertical_line",span_pt=_rd(sp,2)));break
  return cs
def audit_browser_geometry(svg_path,fontconfig_file=None,orig_svg_path=None,preserve_ids=None):
  sp,fc,op,pi=svg_path,fontconfig_file,orig_svg_path,preserve_ids
  r=_res(executed=False,text_count_rendered=0,min_font_pt=None,error=None,**{k:[]for k in"overlaps tier_b_overlaps text_graphic_cuts clipped_texts tiny_texts tier_b_small_texts cjk_tofu_chars tier_b_preserved_tiny tier_b_preserved_clipped tier_b_preserved_tofu".split()})
  D,W=r["defects"],r["warnings"]
  if not _isf(sp):r["error"]="svg_missing";return r
  try:
    fset,eb=set(pi or[]),_extract_browser_geometry;dt,od=eb(sp,fc,pi,op)if _isf(op)else(eb(sp,fc,pi),{})
    if not _ins(dt,dict)or dt.get("error"):r["error"]=str(dt);W.append(f"Browser geometry did not execute: {r['error']}");return r
    sw,sh,wm=float(dt["svgW"]),float(dt["svgH"]),float(dt.get("wMm")or 180.);p2p=((wm*72./25.4)/sw)if sw>1. else .75
    its,lns,rv=dt.get("it")or[],dt.get("ln")or[],dt.get("rv")or{};r.update(executed=True,text_count_rendered=len(its))
    opairs,ocuts,otiny,oclip,otofu=set(),set(),Counter(),Counter(),set();oob=lambda x,y,w,h,W_,H_:x<-2.5 or y<-2.5 or x+w>W_+2.5 or y+h>H_+2.5
    if _isf(op)and _ins(od,dict)and od:
      try:
        oi,ol,oro,ow,oh=od.get("it")or[],od.get("ln")or[],od.get("rv")or{},float(od.get("svgW")or 0),float(od.get("svgH")or 0)
        op_=((float(od.get("wMm")or wm)*72./25.4)/ow)if ow>1. else p2p;ocuts,otofu={(c["text"],c["kind"])for c in _find_cuts(oi,ol,op_)},set(od.get("tc")or[])
        for ot in oi:
          if ot["w"]>0 and ot["h"]>0:
            if oob(ot["x"]*op_,ot["y"]*op_,ot["w"]*op_,ot["h"]*op_,ow*op_,oh*op_):oclip[ot["t"]]+=1
            if 0<float(ot.get("fs")or 0)*op_<6.:otiny[ot["t"]]+=1
        if fset:opairs={tuple(sorted((oi[i]["t"],oi[j]["t"])))for i in range(len(oi))for j in range(i+1,len(oi))if(ov:=_pair_ov(oi[i],oi[j],i,j,oro,op_))and ov[0]>.8 and ov[1]>.8}
      except Exception:pass
    inf=lambda x:bool(x.get("ip")or((set(x["ai"])|({x["id"]}if x.get("id")else set()))&fset));mfp,swp,shp,atf=None,sw*p2p,sh*p2p,[]
    for it in its:
      xp,yp,wp,hp,fp,ip,tx=it["x"]*p2p,it["y"]*p2p,it["w"]*p2p,it["h"]*p2p,float(it.get("fs")or 0)*p2p,inf(it),it["t"]
      if fp>0:mfp=fp if mfp is None else min(mfp,fp)
      if wp>0 and hp>0:
        if oob(xp,yp,wp,hp,swp,shp):
          pre=oclip[tx]>0;oclip[tx]-=int(pre);rc=dict(text=tx,box_pt=[_rd(xp,1),_rd(yp,1),_rd(wp,1),_rd(hp,1)])
          (r["tier_b_preserved_clipped"]if ip or pre else r["clipped_texts"]).append({**rc,"preserved":ip,"preexisting":pre}if ip or pre else rc)
        if 0<fp<6.:
          pre=otiny[tx]>0;otiny[tx]-=int(pre);rc=dict(text=tx,font_pt=_rd(fp,2))
          (r["tier_b_preserved_tiny"]if ip or pre else r["tiny_texts"]).append({**rc,"preserved":ip,"preexisting":pre}if ip or pre else rc)
        elif 6.<=fp<7.:r["tier_b_small_texts"].append(dict(text=tx,font_pt=_rd(fp,2)))
      if not ip:atf+=[c for c in it.get("tf")or[]if c not in otofu and c not in atf]
    at=list(dt.get("tc")or[])
    if at and not any("tf"in it for it in its):atf=[c for c in at if c not in otofu]
    r.update(cjk_tofu_chars=atf,tier_b_preserved_tofu=[c for c in at if c not in atf],min_font_pt=(_rd(mfp,2)if mfp is not None else None))
    for i,a in enumerate(its):
      if a["w"]<=.5 or a["h"]<=.5:continue
      for j in range(i+1,len(its)):
        b=its[j]
        if b["w"]<=.5 or b["h"]<=.5 or(fset and inf(a)and inf(b)and tuple(sorted((a["t"],b["t"])))in opairs)or not(ov:=_pair_ov(a,b,i,j,rv,p2p)):continue
        ox,oy,ar,rt=ov;bl,mo=a["il"]and b["il"],2.5 if(a["il"]and b["il"])else .8
        if ox>mo and oy>mo and ar>5. and rt>.06:
          sm=bool(a.get("pi")and a["pi"]==b.get("pi")and re.fullmatch(r"text_\d+",a["pi"]))
          r["overlaps"].append(dict(a=a["t"],b=b["t"],overlap_pt=[_rd(ox,2),_rd(oy,2)],area_pt2=_rd(ar,2),ratio=_rd(rt,3),x_pt=_rd(max(a["x"],b["x"])*p2p,1),y_pt=_rd(max(a["y"],b["y"])*p2p,1),**(dict(hint="(same multiline text: linespacing>=1.42)")if sm else{})))
        elif not bl and ox>.4 and oy>.4 and ar>1.5:r["tier_b_overlaps"].append(dict(a=a["t"],b=b["t"],area_pt2=_rd(ar,2)))
    r["text_graphic_cuts"]=[c for c in _find_cuts(its,lns,p2p)if(c["text"],c["kind"])not in ocuts]
    for k,lb,n in(("overlaps","text overlaps",12),("text_graphic_cuts","text sliced by line",4),("clipped_texts","clipped texts",4),("tiny_texts","tiny texts (<6pt)",4),("cjk_tofu_chars","CJK/sci tofu (.notdef)",8)):
      if r[k]:D.append(f"Gate 5 {lb} ({len(r[k])}): {list({(x['a'],x['b'],x.get('x_pt'),x.get('y_pt')):x for x in r[k]}.values())[:n]if k=='overlaps'else r[k][:n]}")
    for k,lb in(("tier_b_overlaps","Tier-B grazing"),("tier_b_small_texts","Tier-B small (6-7pt)"),("tier_b_preserved_tiny","Tier-B preserved tiny (<6pt)"),("tier_b_preserved_clipped","Tier-B preserved clipped"),("tier_b_preserved_tofu","Tier-B preserved tofu")):
      if r[k]:W.append(f"{lb} ({len(r[k])})")
  except Exception as exc:r["error"]=f"{type(exc).__name__}: {exc}";W.append(f"Browser geometry skipped: {r['error']}")
  return r
def _hled(n,lv):
  if _ins(n,_aC)and _ins(n.value,str):return"source_ledger.json"in n.value
  if _ins(n,_aN):return n.id in lv
  if _ins(n,ast.JoinedStr):return any(_hled(v.value if _ins(v,ast.FormattedValue)else v,lv)for v in n.values)
  if _ins(n,ast.BinOp):return _hled(n.left,lv)or _hled(n.right,lv)
  if _ins(n,_aK):
    fn=n.func;nm=fn.id if _ins(fn,_aN)else(fn.attr if _ins(fn,_aA)else"")
    if nm in("Path","PurePath","PosixPath","WindowsPath","str","fspath","join","abspath","realpath"):return any(_hled(a,lv)for a in n.args)
    if nm in("joinpath","resolve","expanduser","absolute")and _ins(fn,_aA):return _hled(fn.value,lv)or any(_hled(a,lv)for a in n.args)
  return False
def _wmode(c,i):
  m=c.args[i]if len(c.args)>i else next((k.value for k in c.keywords if k.arg=="mode"),None)
  return _ins(m,_aC)and _ins(m.value,str)and m.value[:1]in("w","a","x")
def audit_script_reproducibility(script_path):
  sp,r=script_path,_res(exists=False,syntax_ok=False,path=None)
  if sp is None:return r
  r["path"],D=sp.name,r["defects"]
  if not _isf(sp)or _sz(sp)<20:return D.append(f"Reproducible script missing/empty: {sp.name}")or r
  r["exists"]=True;src=_rt(sp)
  try:tr,r["syntax_ok"]=ast.parse(src),True
  except SyntaxError as exc:
    bh=" — remove UTF-8 BOM (U+FEFF): use the edit tool or UTF8Encoding($false)"if("\ufeff"in src or"U+FEFF"in str(exc))else""
    return D.append(f"Script syntax error in {sp.name}: {exc}{bh}")or r
  ws_=list(ast.walk(tr))
  docs={id(n.body[0].value)for n in ws_ if _ins(n,(ast.Module,ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))and n.body and _ins(n.body[0],ast.Expr)and _ins(n.body[0].value,_aC)}
  inst,fbr,sbr,lv=re.compile(r"\b(?:pip|pip3|conda|apt-get|npm)\s+install\b",re.I),re.compile(r"\b(?:extract_source|probe_env)\b"),re.compile(r"\b(?:extract_source|probe_env)\.py\b"),set()
  for _ in range(3):
    p0=len(lv)
    for n in ws_:
      ts=n.targets if _ins(n,ast.Assign)else([n.target]if _ins(n,(ast.AnnAssign,ast.NamedExpr))else())
      if ts and _hled(n.value,lv):lv.update(t.id for t in ts if _ins(t,_aN))
    if len(lv)==p0:break
  rl,hf=False,False
  for n in ws_:
    if(_ins(n,ast.Import)and any(fbr.search(a.name)for a in n.names))or(_ins(n,ast.ImportFrom)and fbr.search(n.module or""))or(_ins(n,_aN)and n.id in("extract_source","probe_env")):hf=True
    elif _ins(n,_aK):
      fn,a0=n.func,(n.args[0]if n.args else None);pb=a0 or next((k.value for k in n.keywords if k.arg=="path_or_buf"),None)
      if any(_ins(x,_aC)and _ins(x.value,str)and sbr.search(x.value)for x in ast.walk(n)):hf=True
      if _ins(fn,_aN):
        if(fn.id=="open"and not _wmode(n,1)and _hled(a0,lv))or(fn.id=="read_json"and _hled(pb,lv)):rl=True
      elif _ins(fn,_aA):
        at,fv=fn.attr,fn.value;is_io=_ins(fv,_aN)and fv.id in("io","codecs")
        if(at in("read_text","read_bytes")and _hled(fv,lv))or(at=="open"and((is_io and not _wmode(n,1)and _hled(a0,lv))or(not is_io and not _wmode(n,0)and _hled(fv,lv))))or(at=="read_json"and _hled(pb,lv))or(at=="load"and _hled(a0,lv)):rl=True
    elif _ins(n,_aC)and _ins(n.value,str)and id(n)not in docs:
      if inst.search(n.value):D.append(f"Script contains forbidden install: {n.value[:60]!r}")
      elif HOST_PATH_RE.search(n.value):D.append(f"Script hardcodes host/temp path: {n.value[:80]!r}")
  if rl and not hf:D.append("Script reads work/source_ledger.json without extract_source fallback (breaks clean-dir rerun); read raw input_dir/materials/ directly or auto-run extract_source.extract_all(input_dir)")
  return r
def _is_export_script(p):
  try:return bool(_isf(p)and _EXP_SC_RE.search(_rt(p)))
  except Exception:return False
def _canon_svg_sha(p):
  try:
    from lxml import etree
    rt=etree.parse(str(p),etree.XMLParser(remove_comments=True,remove_pis=True,**_PK)).getroot()
    for m in rt.xpath(".//*[local-name()='metadata']"):
      if(pr:=m.getparent())is not None:pr.remove(m)
    return hashlib.sha256(etree.tostring(rt,method="c14n")).hexdigest()
  except Exception:return None
def verify_rerender(sc_p,in_d,out_d,rels,timeout_s=45,*,mode="explicit"):
  if not _isf(sc_p):return dict(status="skipped",mode=mode,reason="no_build_script")
  r=dict(status="error",mode=mode,script=sc_p.name,standalone_zero_skill_dep=False,returncode=None,timed_out=False,timeout_sec=timeout_s,elapsed_sec=0.,files={},missing=[],sha_mismatches=[])
  try:
    with tempfile.TemporaryDirectory(prefix="vf_rr_")as td:
      ti,tw,to,tm,tn=(Path(td)/k for k in"i w o .m .p".split());shutil.copytree(in_d,ti,symlinks=True,ignore_dangling_symlinks=True)
      for d in(tw,to,tm,tn):d.mkdir(parents=True,exist_ok=True)
      ws=tw/sc_p.name;shutil.copy2(sc_p,ws);src=_rt(ws);st=str;is_st=_is_st(src);sk=""if is_st else st(SCRIPTS_DIR.parent);r["standalone_zero_skill_dep"]=is_st
      env={**os.environ,**dict(zip("INPUT_DIR WORK_DIR OUTPUT_DIR MPLCONFIGDIR SKILL_ROOT PIP_FIND_LINKS".split(),map(st,(ti,tw,to,tm,sk,tn)))),**dict(PIP_NO_INDEX="1",PIP_DISABLE_PIP_VERSION_CHECK="1",PYTHONDONTWRITEBYTECODE="1",PYTHONIOENCODING="utf-8",SOURCE_DATE_EPOCH="946684800")}
      cmd=[sys.executable,"-B",st(ws)]+(["--input-dir",st(ti),"--output-dir",st(to)]if"--input-dir"in src and"--output-dir"in src else[])+(["--work-dir",st(tw)]if"--work-dir"in src else[])+(["--skill-root",sk]if"--skill-root"in src else[])
      t0=time.perf_counter()
      try:
        p=subprocess.run(cmd,cwd=st(tw),env=env,timeout=timeout_s,check=False,**_SPK);r["returncode"]=p.returncode
        if p.returncode:r["stderr_tail"]=_strip_host_paths((p.stderr or"")[-500:])
      except subprocess.TimeoutExpired as e:r.update(timed_out=True,returncode=124,stderr_tail=_strip_host_paths((e.stderr or"")[-500:]if _ins(e.stderr,str)else""))
      r["elapsed_sec"]=_rd(time.perf_counter()-t0,2)
      for rel in rels:
        op,np_=out_d/rel,to/rel;ex=_isf(np_)and _sz(np_)>0;sfx=Path(rel).suffix.lower()
        os_,ns_=_sf(op)if _isf(op)else None,_sf(np_)if ex else None;eq=bool(ex and os_ and os_==ns_)
        fe=dict(exists=ex,size_bytes=_sz(np_)if ex else 0,sha256_match=eq,orig_sha256=os_,rerun_sha256=ns_)
        if not ex:r["missing"].append(rel)
        elif sfx==".svg":
          if eq:fe["canonical_match"]=True
          else:
            oc,nc=_canon_svg_sha(op),_canon_svg_sha(np_);cm=bool(oc and oc==nc);fe.update(canonical_sha256=nc,canonical_match=cm)
            if not cm:r["sha_mismatches"].append(rel)
        elif sfx in(".png",".pdf"):
          hd=np_.read_bytes()[:8].startswith(b"\x89PNG\r\n\x1a\n"if sfx==".png"else b"%PDF-");fe["header_ok"]=hd
          if sfx==".pdf"and not eq:fe["sha_check"]="skipped_pdf_wallclock_metadata"
          if not hd:r["missing"].append(rel)
        elif not eq:r["sha_mismatches"].append(rel)
        r["files"][rel]=fe
      if r["timed_out"]:r.update(status="skipped_timeout",reason=f"exceeded_{timeout_s}s_budget")
      else:r["status"]="error"if r["returncode"]else"missing_outputs"if r["missing"]else"drift"if r["sha_mismatches"]else"ok"
  except Exception as exc:r.update(status="error",stderr_tail=_strip_host_paths(f"{type(exc).__name__}: {exc}"))
  return r
def _bidir_ok(mo):
  if not _ins(mo,dict):return False
  c2m,m2c=mo.get("cell_to_marks"),mo.get("mark_to_cells")
  if not(_ins(c2m,dict)and _ins(m2c,dict)):return False
  es=mo.get("elements")if _ins(mo.get("elements"),list)else[]
  if any(_ins(e,dict)and e.get("svg_id")and any(e.get(k)not in(None,"",[])for k in("source_refs","source_ref","source_file","source_row","source_col","entity"))for e in es)and not(c2m and m2c):return False
  return all(_ins(v,list)and all(k in(m2c.get(s)or())for s in v)for k,v in c2m.items())and all(_ins(v,list)and all(k in(c2m.get(r)or())for r in v)for k,v in m2c.items())
def _six_cp(pst,g1d,mf,bj,sa,pa,ga,ba,sca,pra,st,ip,prs,das,rr):
  mk=lambda fl,wn:{"status":"fail","issues":f[:6]}if(f:=[x for x in fl if x])else{"status":"warning","issues":w[:6]}if(w:=[x for x in wn if x])else{"status":"pass"}
  sg,pg,gg,mg,ss,sd,sw=sa.get,pa.get,ga.get,sa.get("missing_glyphs")or[],bool(sa.get("skipped")),sa.get("defects",[]),sa.get("warnings",[])
  cn=lambda o,*ks:[f"{k}:{len(o[k])}"for k in ks if o.get(k)];mn,mp=sum(not m.get("preserved")for m in mg),sum(bool(m.get("preserved"))for m in mg)
  return dict(
    scientific_entities=mk([*cn(sa,"missing_required_texts","found_forbidden_texts","missing_italic_symbols","raw_tex_texts"),sg("has_replacement_char")and"U+FFFD",mn and f"missing_glyphs:{mn}",*cn(ba,"cjk_tofu_chars")],[mp and f"preserved_glyphs:{mp}",*cn(ba,"tier_b_preserved_tofu")]),
    spatial_relations=mk([*cn(ba,"overlaps","text_graphic_cuts","clipped_texts"),gg("border_clip_suspected")and not ip and"png_border_clip"],[not ba.get("executed")and not ss and"browser_skipped",*cn(ba,"tier_b_overlaps","tier_b_preserved_clipped"),gg("border_clip_suspected")and ip and"png_border_clip_preserved",das["blank_band_pct"]>12 and f"blank_band:{das['blank_band_pct']}%"]),
    data_encoding=mk([pst in("parse_error","missing_source")and f"parse:{pst}",*[d for d in g1d if"numeric"in d or"forbidden"in d][:3]],[pst=="partial_parse_error"and pst,*[f"{k}:{prs.get(k)}"for k in("layer1_mismatches","layer2_mismatches")if prs.get(k)]]),
    legend_annotations={**mk([*[d for d in sd if"Legend '"in d][:3],*cn(ba,"tiny_texts")],[*cn(ba,"tier_b_preserved_tiny"),*[f"{k}:{das[k]}"for k in("wcag_warnings","ascii_minus_count")if das[k]]]),"tier_b_small_label_count":len(ba.get("tier_b_small_texts")or[])},
    editable_source=mk([]if ss else[not sg("valid_xml")and"invalid_svg",not sg("viewBox")and"no_viewBox",sg("text_count",0)<6 and f"texts:{sg('text_count',0)}",*[d for d in sd if any(k in d for k in("raster <image>","layers=","edit_diff"))][:3],st and"sha_stale",pra and not pra.get("source_preserving_verified")and"preservation_violated"],[*[w for w in sw if"layers="in w or"dom_verified"in w][:2],*cn(das,"duplicate_ids"),das["hairline_warnings"]and f"hairlines:{das['hairline_warnings']}"]),
    export_format=mk([mf and f"missing:{len(mf)}",bj and f"bad_json:{len(bj)}",*[d for d in g1d if"Required result.json"in d][:2],*pg("defects",[])[:2],*gg("defects",[])[:2],*sca.get("defects",[])[:2]],[*pg("warnings",[])[:2],*gg("warnings",[])[:2],(rr or{}).get("status")in("drift","missing_outputs")and f"rerender:{rr['status']}"]))
def _build_arts(out_d,s_a,p_a,g_a,x_a,psha):
  bs={p.stem:a.get("svg_sha256")for p,a in s_a.items()if a.get("svg_sha256")};arts,pk={},lambda a,*ks:{k:a.get(k)for k in ks}
  for k,mp in(("svg",s_a),("pdf",p_a),("png",g_a),("pptx",x_a)):
    for p,a in mp.items():
      if not _isf(p):continue
      e=dict(type=k,sha256=_sf(p),size_bytes=_sz(p),svg_sha256=(a.get("svg_sha256")if k=="svg"else bs.get(p.stem))or psha)
      if k=="svg":
        try:wm,hm=cp.parse_svg_dimensions_mm(p);e.update(width_mm=_rd(float(wm),2),height_mm=_rd(float(hm),2))
        except Exception:pass
        e.update(viewBox=a.get("viewBox"),embedded_fonts=dict(text_count=a.get("text_count",0),missing_glyphs_count=len(a.get("missing_glyphs")or[])))
      elif k=="pdf":e.update(**pk(a,"pages","width_mm","height_mm"),embedded_fonts=dict(count=a.get("fonts_count",0),**pk(a,"backend","extractable_chars","cjk_retention_ratio")))
      elif k=="png":e.update(width_px=a.get("px_width",0),height_px=a.get("px_height",0),**pk(a,"dpi","is_preview","blank_band_pct"))
      else:e.update(pk(a,"slides","picture_count","chart_count","text_chars"))
      arts[_rel(p,out_d)]=e
  return arts
def _mk_ec(cid,cst,ok,ta,ws,arts,gt,six,prs,das,rr):
  cg={k:dict(passed=v["passed"],defect_count=len(v["defects"]),defects=v["defects"][:12],warning_count=len(v["warnings"]),warnings=v["warnings"][:10],**(dict(executed=v["executed"])if"executed"in v else{}))for k,v in gt.items()}
  return _strip_host_paths(dict(schema_version="2.5",case_id=cid,case_status=cst,all_gates_passed=ok,tier_a_blockers=ta,tier_b_warnings_count=len(ws),artifacts=arts,gates=cg,six_checkpoints=six,provenance_reconciler=prs,design_audit=das,**_rrx(rr)))
def _coerce_asm(asm,sp,cst):
  if not _ins(sp,dict):return
  tm=dict(object=dict,array=list,string=str,boolean=bool,integer=int,number=(int,float))
  ep=("complete","ok","pass","passed","success","done")if cst=="complete"else("blocked","failed","fail","error","incomplete","partial")if cst=="blocked"else("partial","incomplete","failed","blocked")
  for k,s in sp.items():
    if k not in asm or not _ins(s,dict):continue
    v=asm[k]
    if"const"in s:asm[k]=s["const"];continue
    if _ins(en:=s.get("enum"),list)and en:
      if v not in en:asm[k]=next((c for c in ep if c in en),en[0])if k in("status","case_status")else next((x for x in en if _ins(v,str)and _ins(x,str)and x.lower()==v.lower()),v)
      continue
    if not(st:=s.get("type")):continue
    ts=st if _ins(st,list)else[st]
    if any(v is None if x=="null"else _ins(v,tm[x])and(x not in("integer","number")or not _ins(v,bool))for x in ts if x in tm or x=="null"):continue
    if"string"in ts:asm[k]="; ".join(map(str,v))if _ins(v,list)else str(v.get("file")or json.dumps(v,ensure_ascii=False))if _ins(v,dict)else""if v is None else str(v)
    elif"array"in ts:asm[k]=[v]if _ins(v,dict)else([v]if v else[])if _ins(v,str)else list(v)if _ins(v,tuple)else[]
    elif"object"in ts:asm[k]=dict(items=v)if _ins(v,list)else dict(value=v)
    elif"boolean"in ts:asm[k]=v.lower()in("true","1","yes","ok","complete")if _ins(v,str)else bool(v)
    elif"integer"in ts and _ins(v,float)and v.is_integer():asm[k]=int(v)
    elif"number"in ts and _ins(v,str)and(nv:=pe._to_float(v))is not None:asm[k]=nv
def _build_prov_md(cid,cst,pst,srcs,emp,prs,mct,six,rr):
  g=lambda d,k,df=0:d.get(k,df);rd=f"{g(rr,'elapsed_sec')}s standalone={g(rr,'standalone_zero_skill_dep',False)}"if rr else"not_run"
  sr=[f"| `{str(g(s,'file',''))[:44]}` | {g(s,'size_bytes')} | `{str(g(s,'sha256',''))[:16]}` |"for s in srcs[:8]]+([]if len(srcs)<=8 else[f"| +{len(srcs)-8} | - | - |"])or["| (none) | 0 | - |"]
  t=_strip_host_paths("\n".join([f"# Provenance: `{cid}` (`{cst}`, `{pst}`)\n## Sources\n| File | B | SHA |\n| --- | ---: | --- |",*sr,f"\n## Provenance\n| Metric | Val |\n| --- | --- |\n| Marks/DOM/Bidir | {g(emp,'element_count')}/{g(emp,'dom_verified_count')}/{g(emp,'bidirectional_index_ok',False)} |\n| L1/L2 (raw={g(prs,'raw_source_reread',False)}) | {g(prs,'layer1_checked')}/{g(prs,'layer1_mismatches')}; {g(prs,'layer2_checked')}/{g(prs,'layer2_mismatches')} |\n| Missing omitted | {mct} |\n\n## Checkpoints\n| Check | St | Detail |\n| --- | --- | --- |",*[f"| `{k}` | {g(v,'status','?')} | {', '.join(v.get('issues')or[])[:46]or'ok'} |"for k,v in six.items()],f"| `rerender` | {g(rr or{},'status','not_run')} | {rd} |"])+"\n")
  while len(t.encode())>1500 and"\n"in t[:-1]:t=t[:-1].rsplit("\n",1)[0]+"\n"
  return t
def _write_result(args,out_d,case_d,cid,req_f,req_k,led,pst,paths,mo,st,pids,pra,aud,g1d,_gt,cx):
  sp,mp,dp,ms=paths;sa,pa,ga,ba,sca=aud;rp,ep=out_d/"result.json",out_d/_EC;ld=_jload(rp,{})
  ex={}if(not ld or(ld.get("status")=="incomplete"and any("Initialized skeleton"in str(x)for x in _as_str_list(ld.get("change_log")))))else ld
  cm=_jload(Path(args.meta_json),{})if args.meta_json else{};ex.update(cm);eg,cg_,lg=ex.get,cm.get,led.get
  tf=[f for f in req_f if f!="result.json"]or sorted(p.name for p in out_d.iterdir()if p.is_file()and p.name not in _R_AUX)
  fr=lambda p,nm:dict(file=nm,size_bytes=_sz(p),sha256=_sf(p));dl=[fr(out_d/r,r)for r in tf if _isf(out_d/r)and _sz(out_d/r)>0]
  srcs=[dict(file=s["relpath"],sha256=s["sha256"],size_bytes=s["size_bytes"])for s in(lg("sources")or[])]or list(eg("sources")or[])
  mcs=lg("missing_cells")or[];mct=int(lg("missing_cells_total")or len(mcs));seen,mi,ox=set(),[],max(0,mct-len(mcs))
  for s in[str(x)for x in _as_str_list(cg_("missing_information")or([]if led else eg("missing_information")))]+[f"{m.get('source_file','')} row={m.get('row_number',m.get('row_index'))} col={m.get('column')} raw={m.get('raw_value')!r} (omitted)"for m in mcs]:
    if s not in seen:
      seen.add(s)
      if len(mi)<40:mi.append(s)
      else:ox+=1
  if ox>0:mi.append(f"... and {ox} more omitted missing cell(s) (total={mct}; see source_ledger.json)")
  sg,pg,bg=sa.get,pa.get,ba.get;ts=ms if _isf(ms)else sp;ta_=cx["s_a"].get(ts,sa)if ts else sa;ssha=ta_.get("svg_sha256")or sg("svg_sha256");sok,isd=bool(ssha)and not st,_ins(mo,dict)
  if isd and _isf(ts)and not st and _isf(mp):
    mo=dict(mo,svg_file=_rel(ts,out_d),total_svg_groups=ta_.get("total_svg_groups",0),svg_layers=ta_.get("layers",[]),svg_sha256=ssha);_jdump(mp,mo);mr=_rel(mp,out_d)
    for d in dl:
      if d["file"]==mr:d.update(size_bytes=_sz(mp),sha256=_sf(mp))
  es=mo["elements"]if(isd and _ins(mo.get("elements"),list))else(mo if _ins(mo,list)else[]);ms_=mo.get("svg_sha256")if isd else None
  emp=dict(_PA)if cx.get("pb_nm")else dict(element_count=len(es)if es else(int(mo.get("binding_count")or 0)if isd else 0),dom_verified_count=int(mo["dom_verified_count"])if(isd and mo.get("dom_verified_count")is not None)else sum(_ins(e,dict)and bool(e.get("dom_verified"))for e in es),svg_sha256=ms_ if st else(ms_ or ssha),bidirectional_index_ok=_bidir_ok(mo))
  dd=_jload(dp,{});pv=pra.get("preserved_regions",[])if pra else(dd["preserved_regions"]if dd.get("preserved_regions")is not None else eg("preserved_regions"))
  chg=_as_str_list(cg_("change_log")or dd.get("changed_elements")or eg("change_log"))or[f"Generated and verified deliverables for {cid}"]
  esrc=cg_("editable_source")or(_rel(sp,out_d)if _isf(sp)else eg("editable_source",""))
  tp=next((out_d/f for f in req_f if _TABLE_FILE_RE.search(f)and _ew(f,".json")and _isf(out_d/f)),None)
  np_=[x for p,x in cx.get("g_a",{}).items()if not x.get("is_preview")and not re.search(r"preview|slide",p.stem,re.I)]
  pga=next((x for x in np_ if x.get("dpi")is not None),np_[0]if np_ else ga);pgg=pga.get
  ec_s=dict(file=_EC,svg_valid=sg("valid_xml",False),svg_text_count=sg("text_count",0),svg_layers=sg("layers",[]),total_svg_groups=sg("total_svg_groups",0),pdf_valid=pg("valid",False),pdf_backend=pg("backend"),pdf_width_mm=pg("width_mm"),pdf_height_mm=pg("height_mm"),pdf_fonts_count=pg("fonts_count",0),pdf_extractable_chars=pg("extractable_chars",0),png_valid=pgg("valid",False),png_px=[pgg("px_width",0),pgg("px_height",0)],png_dpi=pgg("dpi"),png_non_blank=pgg("non_blank",False),png_border_clip_suspected=pgg("border_clip_suspected",False),blank_band_pct=cx["das"]["blank_band_pct"])
  asm=dict(ex,case_id=cid,editable_source=esrc,exported_files=[d["file"]for d in dl],deliverables=dl,sources=srcs,source_records=cg_("source_records")or srcs,change_log=chg,missing_information=mi,export_checks=ec_s)
  for k,p in(("element_mapping_path",mp),("edit_diff_path",dp),("extracted_table_path",tp)):_isf(p)and asm.setdefault(k,_rel(p,out_d))
  if"anomalies_detected"in req_k and"anomalies_detected"not in cm and not asm.get("anomalies_detected"):asm["anomalies_detected"]=mi
  sprops=getattr(pe,"contract_fields",pe._extract_schema_properties)(case_d)
  if _isf(mp):
    em_sp=sprops.get("element_mapping")if _ins(sprops,dict)else None;wa=_ins(em_sp,dict)and"array"in(em_sp.get("type")or"")
    asm["element_mapping"]=es if wa else(cm["element_mapping"]if("element_mapping" in cm and len(json.dumps(cm["element_mapping"],ensure_ascii=False).encode())<6144)else{"file":_rel(mp,out_d),**emp,"sample_ids":[str(e["svg_id"])for e in es if _ins(e,dict)and e.get("svg_id")][:10]})
  elif mo and"element_mapping"not in cm:asm["element_mapping"]=mo
  if pv is not None:asm["preserved_regions"]=pv
  for rk in req_k:
    if rk in("parse_status","case_status","status","verification_proof","verification","uncertainty"):continue
    if(m:="missing/null"if(rk not in asm or asm.get(rk)is None)else"empty"if((rk in STRICT_NONEMPTY_KEYS or(rk=="preserved_regions"and pids))and not asm.get(rk))else""):g1d.append(f"Required result.json key {m}: {rk}")
  gt,fg,tab,aw,oka,cst=_gt();prs,das,rr,prec=cx["prs"],cx["das"],cx["rr"],cx.get("prec")or{}
  six=_six_cp(pst,g1d,cx["mf"],cx["bj"],sa,pa,ga,ba,sca,pra,st,cx["is_p"],prs,das,rr)
  _jdump(ep,_mk_ec(cid,cst,oka,tab,aw,cx["arts"],gt,six,prs,das,rr))
  urec=int(led["units_reconciled_count"]if lg("units_reconciled_count")is not None else sum(int((e:=s.get("extracted")or{}).get("units_reconciled_count")or len(e.get("unit_reconciliations")or[]))for s in(lg("sources")or[])))
  jo=lambda fn,o:_jdump(out_d/fn,_strip_host_paths(dict(schema_version="1.0",case_id=cid,**o)));_sl=lambda d,*ks:{k:d[k]for k in ks}
  if rr is not None:jo("rerender_check.json",rr)
  sa_p,rm_p=prec.get("source_audit"),prec.get("recovered_marks")
  jo("source_audit.json",dict(parse_status=pst,sources=srcs,missing_cells_total=mct,units_reconciled_count=urec,**({("reconciler_sources"if k=="sources"else k):v for k,v in sa_p.items()}if _ins(sa_p,dict)else{})))
  jo("mark_recovery.json",dict(svg_file=_rel(ts,out_d)if _isf(ts)else None,svg_sha256=ssha,layer2_checked=prs.get("layer2_checked",0),layer2_mismatches=prs.get("layer2_mismatches",0),**(rm_p if _ins(rm_p,dict)else dict(marks=rm_p or[],recovered_count=len(rm_p or[])))))
  rsc,ef=cx.get("rsc"),cx.get("ef")or{};has_s=_isf(rsc);st_sc=bool(has_s and _is_st(_rt(rsc)))
  scl=(f"/app/output/{_rel(rsc,out_d)}"if rsc.parent.resolve()==out_d.resolve()else f"/app/work/{rsc.name}")if has_s else None
  rcmd=(f'python3 "{scl}" --input-dir "/input" --work-dir "/app/work" --output-dir "/app/output"'+(""if st_sc else' --skill-root "/skills/weekly-skill"'))if scl else None
  def _pv(n):
    try:return _im.version(n)
    except Exception:return None
  jo("versions.json",dict(timestamp_mode="deterministic_pinned",source_date_epoch=946684800,inputs=srcs,script={**fr(rsc,_rel(rsc,out_d)),"standalone":st_sc}if has_s else None,mapping_sha256=_sf(mp)if _isf(mp)else None,outputs={k:_sl(v,"type","sha256","size_bytes")for k,v in cx["arts"].items()},rerun_command=rcmd,runtime=dict(python=platform.python_version(),platform=platform.system(),packages={p:_pv(p)for p in"matplotlib numpy fonttools Pillow lxml playwright pdfplumber PyMuPDF openpyxl python-pptx".split()}),fonts={k:ef[k]for k in"latin_recommended cjk_recommended cjk_recommended_outline pdf_cjk_via_chromium".split()if k in ef}))
  _wdump(out_d/"provenance_summary.md",_build_prov_md(cid,cst,pst,srcs,emp,prs,mct,six,rr).encode())
  dm={d["file"]:d for d in dl}
  for fn in("element_mapping.json",*_AUX_RECEIPTS):
    if _isf(fp_:=out_d/fn)and _sz(fp_)>0:dm[fn]=fr(fp_,fn)
  dl=list(dm.values());asm["deliverables"],asm["exported_files"]=dl,list(dm)
  unc=[u for u in _as_str_list(eg("uncertainty"))if"not yet completed"not in str(u)and not str(u).startswith(("Failed QA gate ","All 6 QA gates passed","Auxiliary input file(s) failed parsing"))]
  au=lambda m:m not in unc and unc.append(m)
  if pst=="partial_parse_error":unc.append(_PPE_MSG)
  for f in fg:au(f"Failed QA gate {f}: {gt[f]['defects']}")
  for s in lg("sources")or[]:
    if(s.get("extracted")or{}).get("ocr_used"):au(f"OCR fallback used for PDF {s['relpath']}; verified against primary source.")
  unc=unc or["All 6 QA gates passed (0 Tier-A blockers); missing source cells omitted without fabrication."]
  bx,ovs,cts,cps=bg("executed",False),bg("overlaps",[]),bg("text_graphic_cuts",[]),bg("clipped_texts",[])
  prc=dict(prs)if prs.get("status")=="not_applicable_preserve_edit"else _sl(prs,"layer1_checked","layer1_mismatches","layer2_checked","layer2_mismatches","raw_source_reread")
  ps_,tb_=dict(parse_status=pst,case_status=cst),dict(tier_a_blockers=tab,tier_b_warnings=len(aw))
  asm.update(**ps_,status=cst,uncertainty=unc,verification_proof=dict(**ps_,source_integrity=dict(ledger_sha256_locked=bool(srcs),source_files_verified=len(srcs),units_reconciled_count=urec,na_cells_omitted_verified=mct),svg_edit_preservation=dict(mode="preserve_edit"if pids else"create",preserved_regions_verified=sum(_ins(r,dict)and bool(r.get("preserved"))for r in(pv or[])),svg_sha256_consistent=sok),visual_geometry_audit=dict(engine="chromium_getBoundingClientRect"if bx else"svg_dom_fallback",tier_a_text_overlaps=len(ovs),tier_a_text_graphic_cuts=len(cts),clipped_texts=len(cps),min_font_pt=bg("min_font_pt"),cjk_tofu_verified_zero=bool(bx and not bg("cjk_tofu_chars")),png_dpi=pgg("dpi"),pdf_embedded_fonts=pg("fonts_count",0)),qa_tier_summary=tb_,provenance_reconciler=prc,design_audit=_sl(das,"duplicate_ids","wcag_warnings","hairline_warnings","ascii_minus_count"),six_checkpoints=six,element_mapping_summary=emp,export_checks_file=_EC,**_rrx(rr)),verification=dict(all_gates_passed=oka,**tb_,failed_gates=fg,warnings=aw[:15],browser_geometry_executed=bx,browser_overlaps=ovs,browser_text_graphic_cuts=cts,browser_clipped_texts=cps,provenance_reconciler=prc,gates={k:v["passed"]for k,v in gt.items()},export_checks=_EC,qa_report=_EC))
  _coerce_asm(asm,sprops,cst);_jdump(rp,_strip_host_paths(asm))
  return gt,fg,tab,aw,oka,cst,six
def _mrg(ls,fn,skip_ok=True):
  am={}
  if not ls:return(_res(skipped=True)if skip_ok else _res(exists=False)),am
  t=fn(0,ls[0]);am[ls[0]]=t
  for i,p in enumerate(ls[1:],1):x=fn(i,p);am[p]=x;t["defects"]+=[f"{p.name}: {d}"for d in x.get("defects",[])];t["warnings"]+=[f"{p.name}: {w}"for w in x.get("warnings",[])]
  return t,am
def main():
  ap=argparse.ArgumentParser(description="6-gate Tier-A/B QA verifier & result.json assembler (v2.5).");aa=ap.add_argument
  for f in"--input-dir --work-dir --output-dir".split():aa(f,required=True)
  for f in"--svg --pdf --png --pptx --script --mapping --edit-diff --ledger --preserve-orig --preserve-ids --allowed-edit-ids --meta-json".split():aa(f,default="")
  aa("--require-italic",nargs="?",const="",default="")
  for f in("--require-text","--forbid-text"):aa(f,action="append",nargs="?",const="",default=[])
  for f in("--skip-browser","--write-result","--allow-images","--verify-rerender","--skip-rerender"):aa(f,action="store_true")
  aa("--rerender-timeout",type=int,default=45)
  a=ap.parse_args();in_d,wrk_d,out_d=(Path(x).resolve()for x in(a.input_dir,a.work_dir,a.output_dir));wr=a.write_result
  wrk_d.mkdir(parents=True,exist_ok=True);pe.ensure_writable_mplconfig(wrk_d)
  if wr:out_d.mkdir(parents=True,exist_ok=True)
  cd=_jload(in_d/"case.json",{},"utf-8-sig");rc=pe.resolve_contract_aliases(cd)
  req_f,req_k,cons,cid=rc["required_files"],rc["required_result_keys"],rc["constraints"],cd.get("case_id",in_d.name)
  ep=_jload(wrk_d/"env_probe.json",{});fc=(ep.get("fonts")or{}).get("fontconfig_file")
  svgs,pdfs,pngs,pptxs,scs=(_pick_list(out_d,req_f,e,getattr(a,k),wrk_d)for e,k in((".svg","svg"),(".pdf","pdf"),(".png","png"),(".pptx","pptx"),(".py","script")))
  sp,pp,gp,xp_,scp=(ls[0]if ls else None for ls in(svgs,pdfs,pngs,pptxs,scs))
  mp,dp=_pick_json(out_d,req_f,a.mapping,"mapping","element_mapping.json"),_pick_json(out_d,req_f,a.edit_diff,"diff","edit_diff.json")
  lp=Path(a.ledger)if a.ledger else((wrk_d/"source_ledger.json")if _isf(wrk_d/"source_ledger.json")else None)
  led=_jload(lp,{});pst=str(led.get("parse_status")or ep.get("parse_status")or"ok")
  need=lambda e,p:bool(p or any(_ew(f,e)for f in req_f));nrr=[f for f in req_f if f not in _R_AUX]
  mf,bj,g1d,g1w=[],[],[],([_PPE_MSG]if pst=="partial_parse_error"else[]);ft,rt,ri=_split_tokens(a.forbid_text),_split_tokens(a.require_text),_csv(a.require_italic)
  for rel in req_f:
    if wr and rel in _R_AUX:continue
    fp=out_d/rel
    if not _isf(fp)or _sz(fp)==0:mf.append(rel)
    elif _ew(rel,".json"):
      try:
        to=json.loads(fp.read_text("utf-8"))
        if _TABLE_FILE_RE.search(rel):
          if _num_leaves(to)<1:g1d.append(f"{rel} contains 0 numeric values")
          tr=json.dumps(to,ensure_ascii=False);g1d+=[f"{rel} contains forbidden token {x!r}"for x in ft if _has_forbid(x,tr)]
      except Exception as e:bj.append(f"{rel}: {e}")
  if mf:g1d.append(f"Missing/empty required files: {mf}")
  if bj:g1d.append(f"Invalid JSON deliverables: {bj}")
  hrm=in_d.is_dir()and any(fp.suffix.lower()in _RASTER_EXTS for fp,_ in pe.walk_material_files(in_d))
  op=Path(a.preserve_orig).resolve()if a.preserve_orig else None;_cl=lambda s,k:_csv(s)or[str(x).strip()for x in(cons.get(k)or[])if str(x).strip()]
  pids,aed=_cl(a.preserve_ids,"frozen_untouched_ids"),_cl(a.allowed_edit_ids,"allowed_edit_ids")
  if op is None and(pids or aed):op=_pick_orig_svg(in_d,pids or aed)
  isp=_isf(op);nsvg=bool(a.svg.strip()or any(_ew(f,".svg")for f in nrr)or not nrr)
  if svgs:sa,s_a=_mrg(svgs,lambda i,p:audit_svg_dom(p,[]if i else rt,ft,[]if i else ri,None if i else op,None if i else pids,allow_images=a.allow_images,has_raster_materials=hrm))
  else:sa,s_a=(dict(exists=False,defects=["No SVG output found"],warnings=[])if nsvg else _res(exists=False,skipped=True)),{}
  pra=None
  if isp and(pids or aed)and _isf(sp):
    import svg_edit_guard as seg;vp=seg.verify_preservation_and_diff
    pra=vp(op,sp,pids,**({"allowed_edit_ids":aed}if aed and _has_kw(vp,"allowed_edit_ids")else{}))
    if not pra["source_preserving_verified"]:sa["defects"]+=pra["violations"]
  elif _isf(dp)and(dd:=_jload(dp,{})).get("source_preserving_verified")is False:sa["defects"].append(f"edit_diff.json violations: {dd.get('violations')}")
  _nf=lambda k:v if _ins(v:=cons.get(k),(int,float))and not _ins(v,bool)else pe._to_float(v)
  tw=_nf("width_mm");tw=tw if tw is not None else _nf("target_width_mm")
  tol=12. if(_tl:=_nf("width_tolerance_mm"))is None else float(_tl);md=int(_rd(_md))if(_md:=_nf("dpi")or _nf("min_dpi"))else 300
  wb=(float(tw)-tol,float(tw)+tol)if tw is not None else None
  cbs={p.stem:x.get("svg_cjk_chars")or[]for p,x in s_a.items()};acjk=sorted({c for vs in cbs.values()for c in vs})[:120]or None;_z=lambda:_res(skipped=True)
  pa,p_a=_mrg(pdfs,lambda _,p:audit_pdf(p,wb,cbs[p.stem]if p.stem in cbs else acjk))if need(".pdf",pp)else(_z(),{})
  def _sw(p):
    try:return float(cp.parse_svg_dimensions_mm(p)[0])if _isf(p)else None
    except Exception:return None
  ew=float(tw)if tw is not None else(_sw(sp)or 90.)
  ga,g_a=_mrg(pngs,lambda i,p:audit_png(p,md,ew if i==0 else(next((_sw(q)for q in svgs if q.stem==p.stem),None)or(_sw(svgs[i])if i<len(svgs)else None)or ew),isp))if need(".png",gp)else(_z(),{})
  xa,x_a=_mrg(pptxs,lambda _,p:audit_pptx(p))if pptxs else(_z(),{})
  ga["defects"]+=xa.get("defects",[]);ga["warnings"]+=xa.get("warnings",[])
  ba=_res(executed=False,skipped=True)
  if not a.skip_browser and(ep.get("environment")or{}).get("playwright_launch_ok",True)is not False and(esv:=[p for p in svgs if _isf(p)]):
    ba,b_a=_mrg(esv,lambda i,p:audit_browser_geometry(p,fc,None if i else op,None if i else pids))
    for p in esv[1:]:
      c=b_a[p]
      for k in"overlaps text_graphic_cuts clipped_texts tiny_texts tier_b_overlaps tier_b_small_texts tier_b_preserved_tiny tier_b_preserved_clipped".split():ba.setdefault(k,[]).extend(c.get(k)or[])
      for k in("cjk_tofu_chars","tier_b_preserved_tofu"):ba[k]=list(dict.fromkeys((ba.get(k)or[])+(c.get(k)or[])))
      if(cm:=c.get("min_font_pt"))is not None:ba["min_font_pt"]=cm if ba.get("min_font_pt")is None else min(ba["min_font_pt"],cm)
      if c.get("executed"):ba["executed"]=True;ba.pop("skipped",None)
  sca,_=_mrg(scs,lambda _,p:audit_script_reproducibility(p))if need(".py",scp)else(_z(),{})
  mo=_jload(mp,None);shas={x["svg_sha256"]:p for p,x in s_a.items()if x.get("svg_sha256")};msha=mo.get("svg_sha256")if _ins(mo,dict)else None;ms=shas.get(msha,sp)if msha else sp
  stale=bool(_isf(mp)and msha and shas and msha not in shas)
  if stale:sa["defects"].append("element_mapping.json svg_sha256 is stale vs SVG")
  if _isf(mp)and _ins(mo,dict)and not pids and mo.get("elements")and not int(mo.get("dom_verified_count")or 0):sa["warnings"].append("element_mapping.json has 0 dom_verified elements; call artist.set_gid()")
  rsc=scp if _isf(scp)else next(iter(sorted(out_d.glob("build_*.py"))+sorted(out_d.glob("*.py"))),None)
  pre_ok=not any((g1d,sa["defects"],pa["defects"],ga["defects"],ba["defects"],sca["defects"]))and pst not in("parse_error","missing_source");rr,vr=None,a.verify_rerender
  if vr or(not a.skip_rerender and wr and not isp and not pids and not aed and _isf(rsc)and pre_ok and _is_export_script(rsc)):
    rm_="explicit"if vr else"auto"
    if not vr and _isf(rsc)and rsc.parent.resolve()==out_d.resolve()and not _is_st(_rt(rsc)):
      try:cp.bundle_standalone_script(rsc,rsc,skill_root=SCRIPTS_DIR.parent)
      except Exception:pass
    try:rr=verify_rerender(rsc,in_d,out_d,list(dict.fromkeys(_rel(p,out_d)for p in(*svgs,*pdfs,*pngs,*pptxs)if _isf(p))),timeout_s=a.rerender_timeout,mode=rm_)
    except Exception as exc:rr=dict(status="error",mode=rm_,script=rsc.name if rsc else None,returncode=None,stderr_tail=_strip_host_paths(f"{type(exc).__name__}: {exc}"))
    st_=rr["status"]
    if st_=="error":sca["defects"].append(f"Clean-dir rerender crashed (rc={rr.get('returncode')}): {rr.get('script')}")
    elif st_ in("missing_outputs","drift"):sca["warnings"].append(f"Clean-dir rerender {st_}: {rr.get('missing'if st_=='missing_outputs'else'sha_mismatches')}")
  pb_nm=bool((pids or aed or _isf(dp))and not _isf(mp)and not any("mapping"in f.lower()and _ew(f,".json")for f in req_f))
  prec,daud=dict(skipped=True,warnings=[]),dict(skipped=True,warnings=[],duplicate_ids=[])
  if(prm:=_pr())and _isf(sp):
    if(rp_:=getattr(prm,"reconcile_provenance",None))and not pb_nm:
      try:prec=rp_(ms if _isf(ms)else sp,ledger=led,mapping=mo,**({"input_dir":in_d}if _has_kw(rp_,"input_dir")else{}))or{"warnings":[]}
      except Exception as e:prec=dict(error=str(e),warnings=[])
    if(ad_:=getattr(prm,"audit_svg_design",None)):
      try:daud=(ad_(sp,preserve_ids=pids)if _has_kw(ad_,"preserve_ids")else ad_(sp))or{"warnings":[]}
      except Exception as e:daud=dict(error=str(e),warnings=[])
    sca["warnings"]+=(list(prec.get("warnings")or[])+list(daud.get("warnings")or[]))[:8]
  pws=list(prec.get("warnings")or[]);_gi=lambda o,k,fb=0:int(o[k])if o.get(k)is not None else fb
  _l1m=sum((s:=str(w)).startswith(("L1 ","L1:"))and not s.startswith("L1 multi-sheet")for w in pws)
  prs=dict(_PA)if pb_nm else{**{k:_gi(prec,k)for k in("layer1_checked","layer2_checked","raw_rows_checked")},**dict(layer1_mismatches=_gi(prec,"layer1_mismatches",_l1m),layer2_mismatches=_gi(prec,"layer2_mismatches",sum(str(w).startswith("L2 ")for w in pws)),raw_source_reread=bool(prec.get("raw_source_reread")),warnings=pws[:10])}
  _dc=lambda k,lk:daud[k]if _ins(daud.get(k),int)else len(daud.get(lk)or[])
  das=dict(duplicate_ids=list(daud.get("duplicate_ids")or[])[:20],wcag_warnings=_dc("wcag_warnings","low_contrast"),hairline_warnings=_dc("hairline_warnings","thin_strokes"),ascii_minus_count=_gi(daud,"ascii_minus_count",int(sa.get("ascii_minus_count")or 0)),blank_band_pct=_rd(max((float(x.get("blank_band_pct")or 0)for x in g_a.values()),default=0.),2))
  arts=_build_arts(out_d,s_a,p_a,g_a,x_a,sa.get("svg_sha256"))
  def _gt():
    g={k:dict(passed=not x["defects"],defects=list(x["defects"]),warnings=list(x["warnings"]))for k,x in(("gate1_contract_files",{"defects":g1d,"warnings":g1w}),("gate2_svg_domain_editability",sa),("gate3_pdf_compliance",pa),("gate4_png_pptx_compliance",ga),("gate5_browser_geometry",ba),("gate6_script_hygiene",sca))}
    g["gate5_browser_geometry"]["executed"]=ba.get("executed",False)
    fg,ta,ws=[k for k,v in g.items()if not v["passed"]],sum(len(v["defects"])for v in g.values()),[w for v in g.values()for w in v["warnings"]]
    blk=pst in("parse_error","missing_source");ok=ta==0 and not blk
    return g,fg,ta,ws,ok,("blocked"if blk else"complete"if ok else"partial"if any(x.get(f)for x,f in((sa,"valid_xml"),(pa,"valid"),(ga,"valid"),(xa,"valid")))else"incomplete")
  cx=dict(s_a=s_a,g_a=g_a,prs=prs,das=das,rr=rr,arts=arts,mf=mf,bj=bj,is_p=isp,pb_nm=pb_nm,prec=prec,rsc=rsc,ef=ep.get("fonts")or{})
  if wr:gt,fg,tab,aw,oka,cst,six=_write_result(a,out_d,cd,cid,req_f,req_k,led,pst,(sp,mp,dp,ms),mo,stale,pids,pra,(sa,pa,ga,ba,sca),g1d,_gt,cx)
  else:
    gt,fg,tab,aw,oka,cst=_gt();six=_six_cp(pst,g1d,mf,bj,sa,pa,ga,ba,sca,pra,stale,isp,prs,das,rr)
    if out_d.is_dir():_jdump(out_d/_EC,_mk_ec(cid,cst,oka,tab,aw,arts,gt,six,prs,das,rr))
  base=dict(all_gates_passed=oka,parse_status=pst,case_status=cst,tier_a_blockers=tab,tier_b_warnings=len(aw),failed_gates=fg)
  _jdump(wrk_d/"qa_report.json",dict(case_id=cid,**base,gates=gt,six_checkpoints=six,svg=sa,pdf=pa,png=ga,pptx=xa,browser_geometry=ba,script=sca,preservation=pra,provenance_reconciliation=prec,design_audit=daud,export_checks_file=_EC,**_rrx(rr)))
  om=dict(**base,next_action=TERMINAL_STOP_CUE if oka else"FIX_TIER_A_DEFECTS_IN_ONE_BATCH_AND_REVERIFY",defects_by_gate={k:v["defects"][:4]for k,v in gt.items()if v["defects"]},warnings_preview=aw[:4],export_checks=_EC,result_json_written=bool(wr),**({"stop_rule":CALM_GREEN_HINT}if oka else{}))
  try:pe.safe_print_json(om,compact_max=5400)
  except TypeError:pe.safe_print_json(om)
  return 0 if oka else 2
if __name__=="__main__":raise SystemExit(main())
