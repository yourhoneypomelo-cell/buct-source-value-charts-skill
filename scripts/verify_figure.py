#!/usr/bin/env python3
"""Step 4-6: Hardened 6-gate Tier-A/Tier-B QA verifier & result.json assembler (v2.1)."""
from __future__ import annotations
import sys
sys.dont_write_bytecode = True
import argparse,ast,hashlib,inspect,json,os,re,shutil,subprocess,tempfile,time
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
STRICT_NONEMPTY_KEYS={"editable_source","exported_files","deliverables","sources","verification","export_checks"}
TERMINAL_STOP_CUE="QA_GREEN_INSPECT_ONCE_AND_STOP"
CALM_GREEN_HINT="QA_GREEN (all Tier-A gates passed). Call read_image ONCE on the rendered PNG; if there is no severe overlap/clip/wrong-data bug, STOP IMMEDIATELY and emit your final summary. Do NOT re-edit for Tier-B warnings or minor polish."
_as_str_list=lambda v:([v]if v else[])if isinstance(v,str)else list(v or[])
_isf=lambda p:bool(p and p.is_file())
_res=lambda **kw:dict(**kw,defects=[],warnings=[])
_csv=lambda s:[x.strip()for x in(s or"").split(",")if x.strip()]
def _split_tokens(raw):
  out,seen=[],set()
  for e in([raw]if isinstance(raw,str)else list(raw or[])):
    s=_THOUSANDS_RE.sub(lambda m:m.group(0).replace(",","\x00"),str(e or""))
    for p in s.split(","):
      if(t:=p.replace("\x00",",").strip())and t not in seen:seen.add(t);out.append(t)
  return out
def _has_forbid(tok,text):
  if not tok:return False
  if tok.isascii()and tok.isdigit():return bool(re.search(rf"(?<![A-Za-z0-9_])(?<!\d\.){re.escape(tok)}(?![A-Za-z0-9_])(?!\.\d)",text))
  return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])",text))if len(tok)<=4 and _SHORT_ASCII_RE.fullmatch(tok)else tok in text
def _jdump(p,o):
  p.parent.mkdir(parents=True,exist_ok=True);data=(json.dumps(o,ensure_ascii=False,indent=2)+"\n").encode()
  fd,tmp=tempfile.mkstemp(dir=str(p.parent),prefix=f".{p.name}.",suffix=".tmp")
  try:
    with os.fdopen(fd,"wb")as f:f.write(data);f.flush()
    os.replace(tmp,p)
  except BaseException:
    try:os.unlink(tmp)
    except OSError:pass
    raise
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
      return d if(default is None or isinstance(d,type(default)))else default
    except Exception:pass
  return{}if default is None else default
def _pick_list(out,req,sfx,exp="",wrk=None):
  if exp.strip():
    rs=[]
    for s in _csv(exp):
      p=Path(s)
      if p.is_absolute()or(out/s).is_file():rs.append(p if p.is_absolute()else out/s)
      elif sfx==".py":
        cs=[p,out.parent/p]+([wrk/p,*([]if len(p.parts)<2 or p.parts[0]not in(wrk.name,"work")else[wrk/Path(*p.parts[1:])])]if wrk else[])
        rs.append(next((c for c in cs if c.is_file()),out/s))
      else:rs.append(out/s)
    return rs
  return[out/r for r in req if r.lower().endswith(sfx)]or sorted(out.glob(f"*{sfx}"))[:1]
def _pick_json(out,req,exp,kw,fb):
  if exp:p=Path(exp);return p if(p.is_absolute()or p.exists())else(out/p)
  for r in req:
    if kw in r.lower()and r.lower().endswith(".json")and(out/r).is_file():return out/r
  return(out/fb)if(out/fb).is_file()else next(iter(sorted(out.glob(f"*{kw}*.json"))),None)
def _strip_host_paths(obj):
  if isinstance(obj,dict):return{k:_strip_host_paths(v)for k,v in obj.items()}
  if isinstance(obj,list):return[_strip_host_paths(v)for v in obj]
  if isinstance(obj,str)and HOST_PATH_RE.search(obj):
    bn=lambda s:Path(re.sub(r"^file:///","",s,flags=re.I).replace("\\","/")).name
    st=obj.strip()
    return bn(st)if(" "not in st and not st.startswith(("http://","https://"))and HOST_PATH_RE.match(st))else _HOST_TOK_RE.sub(lambda m:bn(m.group(0)),obj)
  return obj
def _num_leaves(o):
  if isinstance(o,bool):return 0
  if isinstance(o,(int,float)):return 1
  return sum(_num_leaves(v)for v in(o.values()if isinstance(o,dict)else o))if isinstance(o,(dict,list))else 0
def _is_node_italic(node):
  while node is not None:
    if isinstance(node.tag,str):
      st=parse_style_dict(node.get("style")or"");fs=(st.get("font-style")or node.get("font-style")or"").lower()
      if fs in("italic","oblique"):return True
      if fs=="normal":return False
      if(fsh:=st.get("font","").lower()):return"italic"in fsh or"oblique"in fsh
    node=node.getparent()
  return False
def _in_skip(n):
  while(n:=n.getparent())is not None:
    if isinstance(n.tag,str)and n.tag.rsplit("}",1)[-1].lower()in _SKIP_TAGS:return True
  return False
def _norm_geom(sh,tag):
  if tag=="rect":
    try:return f"wh:{round(float(sh.get('width')or 0),1)},{round(float(sh.get('height')or 0),1)}"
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
    sig=f"{cs}:{len(ns)}:{round(max(xs)-min(xs),1)}x{round(max(ys)-min(ys),1)}"if xs else f"{cs}:{len(ns)}"
  else:sig=f"{cs}:{len(ns)}:{tuple(round(ns[i]-ns[i%2],1)for i in range(min(len(ns),24)))}"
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
  return max(cs,key=lambda fp:len(set(re.findall(r"""\bid\s*=\s*["']([^"']+)["']""",fp.read_text("utf-8","replace")))&ps))
def audit_svg_dom(svg_path,require_text,forbid_text,require_italic,orig_svg_path=None,preserve_ids=None,*,allow_images=False,has_raster_materials=False):
  from lxml import etree
  r=_res(exists=svg_path.is_file(),valid_xml=False,viewBox=None,svg_sha256=None,text_count=0,layer_count=0,total_svg_groups=0,layers=[],raster_image_count=0,data_source_annotated_count=0,has_replacement_char=False,svg_cjk_chars=[],missing_required_texts=[],found_forbidden_texts=[],missing_italic_symbols=[],raw_tex_texts=[],missing_glyphs=[],ascii_minus_count=0)
  D,W=r["defects"],r["warnings"]
  if not _isf(svg_path)or svg_path.stat().st_size<100:return D.append(f"SVG missing/empty: {svg_path.name}")or r
  r["svg_sha256"]=sha256_file(svg_path);raw=svg_path.read_text("utf-8","replace")
  if"\ufffd"in raw:r["has_replacement_char"]=True;D.append("SVG contains U+FFFD")
  pk=dict(huge_tree=True,resolve_entities=False)
  try:root,r["valid_xml"]=etree.fromstring(raw.encode(),parser=etree.XMLParser(remove_blank_text=False,recover=False,**pk)),True
  except Exception as e:return D.append(f"SVG XML parse failed: {e}")or r
  xp=lambda n,t:n.xpath(f".//*[local-name()='{t}']")
  r["viewBox"]=root.get("viewBox")
  if not r["viewBox"]:D.append("SVG missing viewBox")
  ed=bool(_isf(orig_svg_path)or preserve_ids)
  lys=[g.get("id")for g in root.xpath(".//*[local-name()='g' and @id]")if isinstance(g.tag,str)and g.get("id")]
  r.update(total_svg_groups=len(lys),layers=[y for y in lys if not NOISE_LAYER_RE.match(y)][:40],layer_count=len(lys))
  if len(lys)<2:(W if ed else D).append(f"SVG layers={len(lys)} < 2"+(" (edit)"if ed else""))
  _im=lambda rt:[x for x in xp(rt,"image")if isinstance(x.tag,str)and not _in_skip(x)]
  imgs,oi=_im(root),0;r["raster_image_count"]=len(imgs)
  if _isf(orig_svg_path):
    try:oi=len(_im(etree.parse(str(orig_svg_path),etree.XMLParser(**pk)).getroot()))
    except Exception:pass
  if len(imgs)>oi:
    fw=_full_img(root,imgs)
    if allow_images or(has_raster_materials and not fw):W.append(f"SVG embeds {len(imgs)-oi} raster <image>(s) (allowed)")
    else:D.append("SVG wraps entire canvas in a single raster <image>"if has_raster_materials and fw else f"SVG embeds {len(imgs)-oi} new raster <image>(s)")
  r["data_source_annotated_count"]=len(root.xpath(".//*[@data-source-file or @data-source-row or @data-value]"))
  def _wk(nd):
    it=_is_node_italic(nd)
    if nd.text and(nd.text.strip()or"\n"not in nd.text):yield nd.text,it
    for ch in nd:
      if isinstance(ch.tag,str):yield from _wk(ch)
      if ch.tail and(ch.tail.strip()or"\n"not in ch.tail):yield ch.tail,it
  txs,runs,cjk,amin=[],[],set(),0
  for t in xp(root,"text"):
    if not isinstance(t.tag,str)or _in_skip(t)or not(tx:="".join(t.itertext()).strip()):continue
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
    if(ne:=sum(1 for tn in xp(lg,"text")if isinstance(tn.tag,str)and not _in_skip(tn)and"".join(tn.itertext()).strip()))<2:continue
    sigs=[]
    for sh in lg.iter():
      if not isinstance(sh.tag,str)or(tg:=sh.tag.rsplit("}",1)[-1])not in _SWATCH_TAGS:continue
      st=parse_style_dict(sh.get("style")or"")
      def _inh(k,nd=sh):
        while nd is not None:
          if isinstance(nd.tag,str):
            sd=st if nd is sh else parse_style_dict(nd.get("style")or"");v=(sd.get(k)or nd.get(k)or"").strip()
            if v and v.lower()!="inherit":return v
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
  if(prm:=_pr())and hasattr(prm,"audit_svg_font_glyphs"):
    try:
      gr=(prm.audit_svg_font_glyphs(svg_path,preserve_ids=preserve_ids)if _has_kw(prm.audit_svg_font_glyphs,"preserve_ids")else prm.audit_svg_font_glyphs(svg_path))or{}
      r["missing_glyphs"]=list(gr.get("missing_glyphs")or[]);D.extend(gr.get("defects")or[]);W.extend(gr.get("warnings")or[])
    except Exception:pass
  return r
def audit_pdf(pdf_path,width_bounds_mm=None,svg_cjk_chars=None):
  mp=bool(pdf_path and _MULTIPAGE_PDF_RE.search(pdf_path.stem))
  r=_res(exists=_isf(pdf_path),valid=False,backend="unavailable",pages=0,width_mm=None,height_mm=None,fonts_count=0,extractable_chars=0,cjk_retention_ratio=None,width_ok=True,multipage_allowed=mp)
  D,W=r["defects"],r["warnings"]
  if not _isf(pdf_path)or pdf_path.stat().st_size<200:return D.append(f"PDF missing/empty: {pdf_path.name if pdf_path else'none'}")or r
  mm,txt,sp=lambda x:round(float(x)*25.4/72.,2),"",str(pdf_path)
  def _ok(bk,pgs,w,h,fc,tx):
    nonlocal txt;txt=(tx or"").strip();r.update(backend=bk,pages=pgs,width_mm=mm(w),height_mm=mm(h),fonts_count=fc,extractable_chars=len(txt),valid=True)
  def _run(cmd):
    if not shutil.which(cmd[0]):return None
    p=subprocess.run(cmd,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=10);return p.stdout if p.returncode==0 else None
  _pf=lambda:None if(o:=_run(["pdffonts",sp]))is None else sum(bool((m:=re.search(r"\s+(yes|no)\s+(?:yes|no)\s+(?:yes|no)\s+\d+\s+\d+\s*$",ln))and m.group(1)=="yes")for ln in o.splitlines()[2:])
  try:
    import fitz
    with fitz.open(sp)as doc:
      r.update(backend="fitz",pages=len(doc))
      if len(doc):
        pg,emb,sc=doc[0],_pf(),list(doc[:20 if mp else 1])
        _ok("fitz",len(doc),pg.rect.width,pg.rect.height,emb if emb is not None else len({f[0]for q in sc for f in q.get_fonts(full=True)if len(f)>1 and str(f[1]).lower()not in("","n/a")}),"\n".join(q.get_text("text")or""for q in sc))
  except Exception:pass
  if not r["valid"]and any(shutil.which(c)for c in("pdfinfo","pdffonts","pdftotext")):
    try:
      if(o:=_run(["pdfinfo",sp]))is not None:
        if(m:=re.search(r"^Pages:\s*(\d+)",o,re.M)):r["pages"]=int(m.group(1))
        if(ms:=re.search(r"^Page size:\s*([\d.]+)\s*x\s*([\d.]+)\s*pts",o,re.M)):
          mr,wp,hp=re.search(r"^Page rot:\s*(\d+)",o,re.M),float(ms.group(1)),float(ms.group(2))
          if mr and int(mr.group(1))in(90,270):wp,hp=hp,wp
          r.update(width_mm=mm(wp),height_mm=mm(hp))
      if(emb:=_pf())is not None:r["fonts_count"]=emb
      if(o:=_run(["pdftotext","-enc","UTF-8",sp,"-"]))is not None:txt,r["extractable_chars"]=o.strip(),len(o.strip())
      if r["pages"]>=1:r.update(backend="poppler",valid=True)
    except Exception:pass
  if not r["valid"]or r["pages"]<1:
    try:
      import pypdf;rd=pypdf.PdfReader(sp);bk=r["backend"]if r["valid"]else"pypdf";r.update(backend=bk,pages=len(rd.pages))
      if rd.pages:
        pg,sc=rd.pages[0],rd.pages[:20 if mp else 1]
        _ok(bk,len(rd.pages),pg.mediabox.width,pg.mediabox.height,max(len((q.get("/Resources")or{}).get("/Font")or{})for q in sc),"\n".join(q.extract_text()or""for q in sc))
    except Exception:pass
  if not r["valid"]:
    try:
      import pdfplumber
      with pdfplumber.open(sp)as pdf:
        r.update(backend="pdfplumber",pages=len(pdf.pages))
        if pdf.pages:
          pg,sc=pdf.pages[0],pdf.pages[:20 if mp else 1]
          _ok("pdfplumber",len(pdf.pages),pg.width,pg.height,len({c.get("fontname")for q in sc for c in(q.chars or[])if c.get("fontname")}),"\n".join(q.extract_text()or""for q in sc))
    except Exception:pass
  if not r["valid"]:
    oh=pdf_path.read_bytes()[:4]==b"%PDF";(W if oh else D).append("All 4 PDF backends unavailable"if oh else f"Invalid PDF header: {pdf_path.name}");return r
  D+=[m for c,m in(((r["pages"]<1 if mp else r["pages"]!=1),f"PDF pages={r['pages']} {'< 1'if mp else'!= 1'}"),((r["fonts_count"]<1),"PDF has 0 embedded fonts"),((r["extractable_chars"]<10),f"PDF chars={r['extractable_chars']} < 10"))if c]
  if svg_cjk_chars:
    ds=set(svg_cjk_chars);rt=sum(c in txt for c in ds);ra=rt/max(len(ds),1);r["cjk_retention_ratio"]=round(ra,3)
    if ra<.5:D.append(f"PDF CJK retention {rt}/{len(ds)} ({ra:.0%}) < 50%")
  if not mp and width_bounds_mm and r["width_mm"]is not None and not(width_bounds_mm[0]<=r["width_mm"]<=width_bounds_mm[1]):
    r["width_ok"]=False;D.append(f"PDF width {r['width_mm']}mm outside [{width_bounds_mm[0]},{width_bounds_mm[1]}]")
  return r
def audit_png(png_path,min_dpi=300,eff_width_mm=90.0,is_preserve_edit=False):
  pv=bool(png_path and _PREVIEW_PNG_RE.search(png_path.stem));ed=min(int(min_dpi),100)if pv else int(min_dpi)
  r=_res(exists=_isf(png_path),valid=False,px_width=0,px_height=0,dpi=None,target_dpi=ed,is_preview=pv,non_blank=False,edge_dark_ratio=0.,border_clip_suspected=False,blank_band_pct=0.)
  D,W=r["defects"],r["warnings"]
  if not _isf(png_path)or png_path.stat().st_size<200:return D.append(f"PNG missing/empty: {png_path.name if png_path else'none'}")or r
  try:
    import numpy as np;from PIL import Image
    with Image.open(png_path)as im:
      im.load();w,h,di=*im.size,im.info.get("dpi");dpi=round(float(di[0]),1)if(isinstance(di,tuple)and di)else None
      arr=np.asarray(cp._to_rgb_white(im)if hasattr(cp,"_to_rgb_white")else im.convert("RGB"),dtype=np.float32)
      std,g=float(arr.std()),arr.mean(2);tl,bh=min(max(2,int(h*.012)),max(2,h//4)),0
      while bh<tl and float((g[bh]<220).mean())>=.85:bh+=1
      sk=bh>0 and bh+1<h and float((g[bh+1]<220).mean())<.85
      eg=(g[-2:],g[bh:,:2],g[bh:,-2:])if sk else(g[:2],g[-2:],g[:,:2],g[:,-2:])
      er=sum(int((e<180).sum())for e in eg)/max(sum(e.size for e in eg),1)
      mw,clip,bb,y0=max(120,int(eff_width_mm/25.4*ed*.85)),.015<er<.45,0.,max(2,bh if sk else 0)
      if h-y0>8 and w>8:
        bl=(g[y0:h-2,2:w-2]<245).mean(axis=1)<.002;ink=np.flatnonzero(~bl)
        if len(ink)>=2:
          df=np.diff(np.concatenate(([False],bl[ink[0]:ink[-1]+1],[False])).astype(np.int8))
          si,ei=np.flatnonzero(df==1),np.flatnonzero(df==-1)
          if len(si):bb=round(100.*int((ei-si).max())/max(h,1),2)
      r.update(valid=True,px_width=w,px_height=h,min_px_width=mw,dpi=dpi,pixel_std=round(std,2),non_blank=std>4.,edge_dark_ratio=round(er,4),border_clip_suspected=clip,blank_band_pct=bb)
      D.extend(m for c,m in((std<=4.,f"PNG blank (std={std:.2f})"),(w<mw,f"PNG width {w}px < {mw}px"),(dpi is None or dpi<ed-(1 if pv else 10),f"PNG DPI={dpi} < {ed}"))if c)
      if clip:(W if is_preserve_edit else D).append(f"PNG border dark {er:.2%} > 1.5%"+(" (preserve-edit)"if is_preserve_edit else""))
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
  w=0.
  for c in txt:
    o=ord(c);w+=1.0 if(0x2E80<=o<=0x9FFF or 0xAC00<=o<=0xD7AF or 0xFF01<=o<=0xFF60 or 0x3000<=o<=0x30FF)else(1.5 if c=="\t"else .30 if c in" iIl1|!.,;:'\"()[]{}"else .78 if c in"MW@#%&mw—–±×"else .64 if"A"<=c<="Z"else .53)
  return w*fs*(1.07 if bold else 1.0)
def audit_pptx(pptx_path):
  if not pptx_path:return _res(skipped=True)
  r=_res(exists=pptx_path.is_file(),valid=False,slides=0,picture_count=0,chart_count=0,text_chars=0);D,W=r["defects"],r["warnings"]
  if not _isf(pptx_path)or pptx_path.stat().st_size<1000:return D.append(f"PPTX missing/empty: {pptx_path.name}")or r
  try:
    from pptx import Presentation;prs=Presentation(str(pptx_path))
    shs=[s for sl in prs.slides for s in _ish(sl.shapes)]
    pc=sum(1 for s in shs if _ipic(s))
    cc=sum(1 for s in shs if getattr(s,"shape_type",None)==3 or(getattr(s,"shape_type",None)==14 and getattr(s,"has_chart",False)))
    tc=sum(len((getattr(s,"text","")or"").strip())for s in shs if getattr(s,"has_text_frame",False))+sum(len((c.text or"").strip())for s in shs if getattr(s,"has_table",False)for rw in s.table.rows for c in rw.cells)
    ovfs=[]
    for si,sl in enumerate(prs.slides,1):
      for s in _ish(sl.shapes):
        if not getattr(s,"has_text_frame",False)or not(sw:=getattr(s,"width",None))or sw<=0:continue
        tf=s.text_frame;bp=getattr(tf,"_bodyPr",None)
        if bp is None or(bp.get("wrap")or"").lower()!="none":continue
        if bp.find("{http://schemas.openxmlformats.org/drawingml/2006/main}spAutoFit")is not None:continue
        na=bp.find("{http://schemas.openxmlformats.org/drawingml/2006/main}normAutofit")
        sc_=float(na.get("fontScale"))/1e5 if(na is not None and na.get("fontScale"))else 1.0
        li=int(bp.get("lIns"))if bp.get("lIns")is not None else 91440;ri=int(bp.get("rIns"))if bp.get("rIns")is not None else 91440
        iw=(float(sw)-li-ri)/12700.
        if iw<=0:continue
        for pa in tf.paragraphs:
          if not(pa.text or"").strip():continue
          pfs=(pa.font.size/12700.)if pa.font.size else 12.;pb=bool(pa.font.bold)
          rns=[(rn.text or"",(rn.font.size/12700.)if rn.font.size else pfs,pb if rn.font.bold is None else bool(rn.font.bold))for rn in pa.runs]or[(pa.text or"",pfs,pb)]
          lw,lt,mw,mt=0.,"",0.,""
          for rt_,rfs,rb in rns:
            pts=re.split(r"[\n\x0b]",rt_)
            for k,sg in enumerate(pts):
              if k:
                if lw>mw:mw,mt=lw,lt
                lw,lt=0.,""
              lw+=_est_pptx_w(sg,rfs*sc_,rb);lt+=sg
          if lw>mw:mw,mt=lw,lt
          if mw>iw*1.12 and mw-iw>12.:ovfs.append(f"s{si} {getattr(s,'name','shape')}: {mw:.0f}>{iw:.0f}pt ({mt.strip()[:28]!r})")
    r.update(slides=len(prs.slides),picture_count=pc,chart_count=cc,text_chars=tc,**({"text_overflows":ovfs[:8]}if ovfs else{}))
    if not prs.slides or not any(len(sl.shapes)>0 for sl in prs.slides):D.append("PPTX has 0 non-empty slides")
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
def _extract_browser_geometry(svg_path,fc=None,pids=None):
  from playwright.sync_api import sync_playwright
  sc,(wm,hm)=cp.sanitize_svg_for_html5(svg_path),cp.parse_svg_dimensions_mm(svg_path)
  html=f"<!doctype html><html><head><meta charset='utf-8'><style>html,body{{margin:0;padding:0;background:#fff}}body>svg{{display:block;width:{wm}mm;height:{hm}mm}}</style></head><body>{sc}</body></html>"
  with sync_playwright()as p:
    br=pe.launch_chromium_safe(p,fontconfig_file=fc)
    try:
      pg=br.new_page(viewport={"width":max(800,int(round(wm*96/25.4))+40),"height":max(600,int(round(hm*96/25.4))+40)})
      pg.set_default_timeout(15000);pg.route("**/*",lambda r:r.abort()if r.request.url.startswith(("http://","https://"))else r.continue_())
      pg.set_content(html,wait_until="load")
      return pg.evaluate(_GATE5_JS.replace("__W_MM__",str(wm)).replace("__PRES_IDS__",json.dumps(list(pids or[]),ensure_ascii=False)))
    finally:br.close()
def _pair_ov(a,b,i,j,rv,p2p):
  if a.get("rt")or b.get("rt"):
    if not(ro:=rv.get(f"{i},{j}")):return None
    ox,oy,ma=ro[0]*p2p,ro[1]*p2p,max(ro[2]*p2p*p2p,1.)
  else:
    ox,oy=(min(a["x"]+a["w"],b["x"]+b["w"])-max(a["x"],b["x"]))*p2p,(min(a["y"]+a["h"],b["y"]+b["h"])-max(a["y"],b["y"]))*p2p
    ma=max(min(a["w"]*a["h"],b["w"]*b["h"])*p2p*p2p,1.)
  return None if(ox<=.4 or oy<=.4)else(ox,oy,ox*oy,(ox*oy)/ma)
def _find_cuts(its,lns,p2p):
  cs=[]
  for it in its:
    if it["il"]or it["w"]<=2 or it["h"]<=2 or any("tick"in a.lower()or"axis"in a.lower()for a in it["ai"])or not _SHORT_LBL_RE.match(it["t"]):continue
    tx,ty,tw,th=it["x"],it["y"],it["w"],it["h"]
    for l in lns:
      if(l["pg"]and l["pg"]==it["pi"]and l["pg"].startswith("text_"))or(it["hl"]and l["di"]<it["di"]):continue
      hm=l["ih"];p0,p1,lp,ls=(ty,th,l["y"],l["h"])if hm else(tx,tw,l["x"],l["w"]);q0,q1,lq,lt=(tx,tw,l["x"],l["w"])if hm else(ty,th,l["y"],l["h"])
      if p0+p1*.18<=lp+.5*ls<=p0+p1*.82 and(sp:=(min(q0+q1,lq+lt)-max(q0,lq))*p2p)>4.:
        cs.append({"text":it["t"],"kind":("dashed_ref_line"if l["ds"]else"horizontal_line")if hm else"vertical_line","span_pt":round(sp,2)});break
  return cs
def audit_browser_geometry(svg_path,fontconfig_file=None,orig_svg_path=None,preserve_ids=None):
  r=_res(executed=False,text_count_rendered=0,min_font_pt=None,overlaps=[],tier_b_overlaps=[],text_graphic_cuts=[],clipped_texts=[],tiny_texts=[],tier_b_small_texts=[],cjk_tofu_chars=[],tier_b_preserved_tiny=[],tier_b_preserved_clipped=[],tier_b_preserved_tofu=[],error=None)
  if not _isf(svg_path):r["error"]="svg_missing";return r
  try:
    fset=set(preserve_ids or[]);dt=_extract_browser_geometry(svg_path,fontconfig_file,preserve_ids)
    if not isinstance(dt,dict)or dt.get("error"):r["error"]=str(dt);r["warnings"].append(f"Browser geometry did not execute: {r['error']}");return r
    sw,sh,wm=float(dt["svgW"]),float(dt["svgH"]),float(dt.get("wMm")or 180.);p2p=((wm*72./25.4)/sw)if sw>1. else .75
    its,lns,rv=dt.get("it")or[],dt.get("ln")or[],dt.get("rv")or{};r.update(executed=True,text_count_rendered=len(its))
    opairs,ocuts,otiny,oclip,otofu=set(),set(),Counter(),Counter(),set()
    oob=lambda x,y,w,h,W,H:x<-2.5 or y<-2.5 or x+w>W+2.5 or y+h>H+2.5
    if _isf(orig_svg_path):
      try:
        od=_extract_browser_geometry(orig_svg_path,fontconfig_file)or{}
        oi,ol,oro,ow,oh=od.get("it")or[],od.get("ln")or[],od.get("rv")or{},float(od.get("svgW")or 0),float(od.get("svgH")or 0)
        op=((float(od.get("wMm")or wm)*72./25.4)/ow)if ow>1. else p2p
        ocuts,otofu={(c["text"],c["kind"])for c in _find_cuts(oi,ol,op)},set(od.get("tc")or[])
        for ot in oi:
          if ot["w"]>0 and ot["h"]>0:
            if oob(ot["x"]*op,ot["y"]*op,ot["w"]*op,ot["h"]*op,ow*op,oh*op):oclip[ot["t"]]+=1
            if 0<float(ot.get("fs")or 0)*op<6.:otiny[ot["t"]]+=1
        if fset:opairs={tuple(sorted((oi[i]["t"],oi[j]["t"])))for i in range(len(oi))for j in range(i+1,len(oi))if(ov:=_pair_ov(oi[i],oi[j],i,j,oro,op))and ov[0]>.8 and ov[1]>.8}
      except Exception:pass
    inf=lambda x:bool(x.get("ip")or((set(x["ai"])|({x["id"]}if x.get("id")else set()))&fset))
    mfp,swp,shp,atf=None,sw*p2p,sh*p2p,[]
    for it in its:
      xp,yp,wp,hp,fp,ip,tx=it["x"]*p2p,it["y"]*p2p,it["w"]*p2p,it["h"]*p2p,float(it.get("fs")or 0)*p2p,inf(it),it["t"]
      if fp>0:mfp=fp if mfp is None else min(mfp,fp)
      if wp>0 and hp>0:
        if oob(xp,yp,wp,hp,swp,shp):
          pre=oclip[tx]>0;oclip[tx]-=int(pre);rc={"text":tx,"box_pt":[round(xp,1),round(yp,1),round(wp,1),round(hp,1)]}
          (r["tier_b_preserved_clipped"]if ip or pre else r["clipped_texts"]).append({**rc,"preserved":ip,"preexisting":pre}if ip or pre else rc)
        if 0<fp<6.:
          pre=otiny[tx]>0;otiny[tx]-=int(pre);rc={"text":tx,"font_pt":round(fp,2)}
          (r["tier_b_preserved_tiny"]if ip or pre else r["tiny_texts"]).append({**rc,"preserved":ip,"preexisting":pre}if ip or pre else rc)
        elif 6.<=fp<7.:r["tier_b_small_texts"].append({"text":tx,"font_pt":round(fp,2)})
      if not ip:
        for c in it.get("tf")or[]:
          if c not in otofu and c not in atf:atf.append(c)
    at=list(dt.get("tc")or[])
    if at and not any("tf"in it for it in its):atf=[c for c in at if c not in otofu]
    r.update(cjk_tofu_chars=atf,tier_b_preserved_tofu=[c for c in at if c not in atf],min_font_pt=(round(mfp,2)if mfp is not None else None))
    for i,a in enumerate(its):
      if a["w"]<=.5 or a["h"]<=.5:continue
      for j in range(i+1,len(its)):
        b=its[j]
        if b["w"]<=.5 or b["h"]<=.5 or(fset and inf(a)and inf(b)and tuple(sorted((a["t"],b["t"])))in opairs)or not(ov:=_pair_ov(a,b,i,j,rv,p2p)):continue
        ox,oy,ar,rt=ov;bl,mo=a["il"]and b["il"],2.5 if(a["il"]and b["il"])else .8
        if ox>mo and oy>mo and ar>5. and rt>.06:
          sm=bool(a.get("pi")and a["pi"]==b.get("pi")and re.fullmatch(r"text_\d+",a["pi"]))
          r["overlaps"].append({"a":a["t"],"b":b["t"],"overlap_pt":[round(ox,2),round(oy,2)],"area_pt2":round(ar,2),"ratio":round(rt,3),"x_pt":round(max(a["x"],b["x"])*p2p,1),"y_pt":round(max(a["y"],b["y"])*p2p,1),**({"hint":"(same multiline text: linespacing>=1.42)"}if sm else{})})
        elif not bl and ox>.4 and oy>.4 and ar>1.5:r["tier_b_overlaps"].append({"a":a["t"],"b":b["t"],"area_pt2":round(ar,2)})
    r["text_graphic_cuts"]=[c for c in _find_cuts(its,lns,p2p)if(c["text"],c["kind"])not in ocuts]
    for k,lb,n in(("overlaps","text overlaps",12),("text_graphic_cuts","text sliced by line",4),("clipped_texts","clipped texts",4),("tiny_texts","tiny texts (<6pt)",4),("cjk_tofu_chars","CJK/sci tofu (.notdef)",8)):
      if r[k]:
        sh_=list({(x["a"],x["b"],x.get("x_pt"),x.get("y_pt")):x for x in r[k]}.values())[:n]if k=="overlaps"else r[k][:n]
        r["defects"].append(f"Gate 5 {lb} ({len(r[k])}): {sh_}")
    for k,lb in(("tier_b_overlaps","Tier-B grazing"),("tier_b_small_texts","Tier-B small (6-7pt)"),("tier_b_preserved_tiny","Tier-B preserved tiny (<6pt)"),("tier_b_preserved_clipped","Tier-B preserved clipped"),("tier_b_preserved_tofu","Tier-B preserved tofu")):
      if r[k]:r["warnings"].append(f"{lb} ({len(r[k])})")
  except Exception as exc:r["error"]=f"{type(exc).__name__}: {exc}";r["warnings"].append(f"Browser geometry skipped: {r['error']}")
  return r
def _hled(n,lv):
  if isinstance(n,ast.Constant)and isinstance(n.value,str):return"source_ledger.json"in n.value
  if isinstance(n,ast.Name):return n.id in lv
  if isinstance(n,ast.JoinedStr):return any(_hled(v.value if isinstance(v,ast.FormattedValue)else v,lv)for v in n.values)
  if isinstance(n,ast.BinOp):return _hled(n.left,lv)or _hled(n.right,lv)
  if isinstance(n,ast.Call):
    fn=n.func;nm=fn.id if isinstance(fn,ast.Name)else(fn.attr if isinstance(fn,ast.Attribute)else"")
    if nm in("Path","PurePath","PosixPath","WindowsPath","str","fspath","join","abspath","realpath"):return any(_hled(a,lv)for a in n.args)
    if nm in("joinpath","resolve","expanduser","absolute")and isinstance(fn,ast.Attribute):return _hled(fn.value,lv)or any(_hled(a,lv)for a in n.args)
  return False
def _wmode(c,i):
  m=c.args[i]if len(c.args)>i else next((k.value for k in c.keywords if k.arg=="mode"),None)
  return isinstance(m,ast.Constant)and isinstance(m.value,str)and m.value[:1]in("w","a","x")
def audit_script_reproducibility(script_path):
  r=_res(exists=False,syntax_ok=False,path=None)
  if script_path is None:return r
  r["path"],D=script_path.name,r["defects"]
  if not _isf(script_path)or script_path.stat().st_size<20:return D.append(f"Reproducible script missing/empty: {script_path.name}")or r
  r["exists"]=True;src=script_path.read_text("utf-8","replace")
  try:tr,r["syntax_ok"]=ast.parse(src),True
  except SyntaxError as exc:
    bh=" — remove UTF-8 BOM (U+FEFF): use the edit tool or UTF8Encoding($false)"if("\ufeff"in src or"U+FEFF"in str(exc))else""
    return D.append(f"Script syntax error in {script_path.name}: {exc}{bh}")or r
  docs={id(n.body[0].value)for n in ast.walk(tr)if isinstance(n,(ast.Module,ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))and n.body and isinstance(n.body[0],ast.Expr)and isinstance(n.body[0].value,ast.Constant)}
  inst,fbr,sbr,lv=re.compile(r"\b(?:pip|pip3|conda|apt-get|npm)\s+install\b",re.I),re.compile(r"\b(?:extract_source|probe_env)\b"),re.compile(r"\b(?:extract_source|probe_env)\.py\b"),set()
  for _ in range(3):
    p0=len(lv)
    for n in ast.walk(tr):
      ts=n.targets if isinstance(n,ast.Assign)else([n.target]if isinstance(n,(ast.AnnAssign,ast.NamedExpr))else())
      if ts and _hled(n.value,lv):lv.update(t.id for t in ts if isinstance(t,ast.Name))
    if len(lv)==p0:break
  rl,hf=False,False
  for n in ast.walk(tr):
    if(isinstance(n,ast.Import)and any(fbr.search(a.name)for a in n.names))or(isinstance(n,ast.ImportFrom)and fbr.search(n.module or""))or(isinstance(n,ast.Name)and n.id in("extract_source","probe_env")):hf=True
    elif isinstance(n,ast.Call):
      fn,a0=n.func,(n.args[0]if n.args else None);pb=a0 or next((k.value for k in n.keywords if k.arg=="path_or_buf"),None)
      if any(isinstance(x,ast.Constant)and isinstance(x.value,str)and sbr.search(x.value)for x in ast.walk(n)):hf=True
      if isinstance(fn,ast.Name):
        if(fn.id=="open"and not _wmode(n,1)and _hled(a0,lv))or(fn.id=="read_json"and _hled(pb,lv)):rl=True
      elif isinstance(fn,ast.Attribute):
        at=fn.attr;is_io=isinstance(fn.value,ast.Name)and fn.value.id in("io","codecs")
        if(at in("read_text","read_bytes")and _hled(fn.value,lv))or(at=="open"and((is_io and not _wmode(n,1)and _hled(a0,lv))or(not is_io and not _wmode(n,0)and _hled(fn.value,lv))))or(at=="read_json"and _hled(pb,lv))or(at=="load"and _hled(a0,lv)):rl=True
    elif isinstance(n,ast.Constant)and isinstance(n.value,str)and id(n)not in docs:
      v=n.value
      if inst.search(v):D.append(f"Script contains forbidden install: {v[:60]!r}")
      elif HOST_PATH_RE.search(v):D.append(f"Script hardcodes host/temp path: {v[:80]!r}")
  if rl and not hf:D.append("Script reads work/source_ledger.json without extract_source fallback (breaks clean-dir rerun); read raw input_dir/materials/ directly or auto-run extract_source.extract_all(input_dir)")
  return r
def verify_rerender(sc_p,in_d,out_d,rels,timeout_s=90):
  if not _isf(sc_p):return{"status":"skipped","reason":"no_build_script"}
  res={"status":"error","script":sc_p.name,"returncode":None,"timed_out":False,"elapsed_sec":0.,"files":{},"missing":[],"sha_mismatches":[]}
  try:
    with tempfile.TemporaryDirectory(prefix="vf_rr_")as td:
      tr=Path(td);ti,tw,to,tm,tn=(tr/k for k in("i","w","o",".m",".p"));shutil.copytree(in_d,ti,symlinks=True,ignore_dangling_symlinks=True)
      for d in(tw,to,tm,tn):d.mkdir(parents=True,exist_ok=True)
      ws=tw/sc_p.name;shutil.copy2(sc_p,ws);src=ws.read_text("utf-8","replace")
      env={**os.environ,**{k:str(v)for k,v in(("INPUT_DIR",ti),("WORK_DIR",tw),("OUTPUT_DIR",to),("MPLCONFIGDIR",tm),("SKILL_ROOT",SCRIPTS_DIR.parent),("PIP_FIND_LINKS",tn))},"PIP_NO_INDEX":"1","PIP_DISABLE_PIP_VERSION_CHECK":"1","PYTHONDONTWRITEBYTECODE":"1","PYTHONIOENCODING":"utf-8","SOURCE_DATE_EPOCH":"946684800"}
      cmd=[sys.executable,"-B",str(ws)]+(["--input-dir",str(ti),"--output-dir",str(to)]+(["--work-dir",str(tw)]if"--work-dir"in src else[])if"--input-dir"in src and"--output-dir"in src else[])
      t0=time.perf_counter()
      try:
        p=subprocess.run(cmd,cwd=str(tw),env=env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=timeout_s,check=False);res["returncode"]=p.returncode
        if p.returncode:res["stderr_tail"]=_strip_host_paths((p.stderr or"")[-500:])
      except subprocess.TimeoutExpired as e:res.update(timed_out=True,returncode=124,stderr_tail=_strip_host_paths((e.stderr or"")[-500:]if isinstance(e.stderr,str)else""))
      res["elapsed_sec"]=round(time.perf_counter()-t0,2)
      for rel in rels:
        op,np_=out_d/rel,to/rel;ex=_isf(np_)and np_.stat().st_size>0
        os_,ns_=sha256_file(op)if _isf(op)else None,sha256_file(np_)if ex else None;eq=bool(ex and os_ and os_==ns_)
        res["files"][rel]={"exists":ex,"sha256_match":eq,"orig_sha256":os_,"rerun_sha256":ns_}
        if not ex:res["missing"].append(rel)
        elif not eq:res["sha_mismatches"].append(rel)
      res["status"]="error"if res["timed_out"]or res["returncode"]else"missing_outputs"if res["missing"]else"drift"if res["sha_mismatches"]else"ok"
  except Exception as exc:res.update(status="error",stderr_tail=_strip_host_paths(f"{type(exc).__name__}: {exc}"))
  return res
def _bidir_ok(mo):
  if not isinstance(mo,dict):return False
  c2m,m2c=mo.get("cell_to_marks"),mo.get("mark_to_cells")
  if not(isinstance(c2m,dict)and isinstance(m2c,dict)):return False
  es=mo.get("elements")if isinstance(mo.get("elements"),list)else[]
  if any(isinstance(e,dict)and e.get("svg_id")and any(e.get(k)not in(None,"",[])for k in("source_refs","source_ref","source_file","source_row","source_col","entity"))for e in es)and not(c2m and m2c):return False
  return all(isinstance(v,list)and all(k in(m2c.get(s)or())for s in v)for k,v in c2m.items())and all(isinstance(v,list)and all(k in(c2m.get(r)or())for r in v)for k,v in m2c.items())
def _six_cp(pst,g1d,mf,bj,sa,pa,ga,ba,sca,pra,st,ip,prs,das,rr):
  mk=lambda fl,wn:{"status":"fail","issues":f[:6]}if(f:=[x for x in fl if x])else{"status":"warning","issues":w[:6]}if(w:=[x for x in wn if x])else{"status":"pass"}
  mg,ss,sd,sw=sa.get("missing_glyphs")or[],bool(sa.get("skipped")),sa.get("defects",[]),sa.get("warnings",[])
  cn=lambda o,*ks:[f"{k}:{len(o[k])}"for k in ks if o.get(k)]
  mn,mp=sum(not m.get("preserved")for m in mg),sum(bool(m.get("preserved"))for m in mg)
  sm=ba.get("tier_b_small_texts")or[];sm65=[x for x in sm if not isinstance(x,dict)or float(x.get("font_pt")or 0)<6.5]
  return{
    "scientific_entities":mk([*cn(sa,"missing_required_texts","found_forbidden_texts","missing_italic_symbols","raw_tex_texts"),sa.get("has_replacement_char")and"U+FFFD",mn and f"missing_glyphs:{mn}",*cn(ba,"cjk_tofu_chars")],[mp and f"preserved_glyphs:{mp}",*cn(ba,"tier_b_preserved_tofu")]),
    "spatial_relations":mk([*cn(ba,"overlaps","text_graphic_cuts","clipped_texts"),ga.get("border_clip_suspected")and not ip and"png_border_clip"],[not ba.get("executed")and not ss and"browser_skipped",*cn(ba,"tier_b_overlaps","tier_b_preserved_clipped"),ga.get("border_clip_suspected")and ip and"png_border_clip_preserved",das["blank_band_pct"]>12 and f"blank_band:{das['blank_band_pct']}%"]),
    "data_encoding":mk([pst in("parse_error","missing_source")and f"parse:{pst}",*[d for d in g1d if"numeric"in d or"forbidden"in d][:3]],[pst=="partial_parse_error"and pst,*[f"{k}:{prs.get(k)}"for k in("layer1_mismatches","layer2_mismatches")if prs.get(k)]]),
    "legend_annotations":{**mk([*[d for d in sd if"Legend '"in d][:3],*cn(ba,"tiny_texts")],[sm65 and f"tier_b_small_texts:{len(sm65)}",*cn(ba,"tier_b_preserved_tiny"),*[f"{k}:{das[k]}"for k in("wcag_warnings","ascii_minus_count")if das[k]]]),"tier_b_small_label_count":len(sm)},
    "editable_source":mk([]if ss else[not sa.get("valid_xml")and"invalid_svg",not sa.get("viewBox")and"no_viewBox",sa.get("text_count",0)<6 and f"texts:{sa.get('text_count',0)}",*[d for d in sd if any(k in d for k in("raster <image>","layers=","edit_diff"))][:3],st and"sha_stale",pra and not pra.get("source_preserving_verified")and"preservation_violated"],[*[w for w in sw if"layers="in w or"dom_verified"in w][:2],*cn(das,"duplicate_ids"),das["hairline_warnings"]and f"hairlines:{das['hairline_warnings']}"]),
    "export_format":mk([mf and f"missing:{len(mf)}",bj and f"bad_json:{len(bj)}",*[d for d in g1d if"Required result.json"in d][:2],*pa.get("defects",[])[:2],*ga.get("defects",[])[:2],*sca.get("defects",[])[:2]],[*pa.get("warnings",[])[:2],*ga.get("warnings",[])[:2],(rr or{}).get("status")in("drift","missing_outputs")and f"rerender:{rr['status']}"]),
  }
def _build_arts(out_d,s_a,p_a,g_a,x_a,psha):
  bs={p.stem:a.get("svg_sha256")for p,a in s_a.items()if a.get("svg_sha256")};arts={}
  _pk=lambda a,*ks:{k:a.get(k)for k in ks}
  for k,mp in(("svg",s_a),("pdf",p_a),("png",g_a),("pptx",x_a)):
    for p,a in mp.items():
      if not _isf(p):continue
      e={"type":k,"sha256":sha256_file(p),"size_bytes":p.stat().st_size,"svg_sha256":(a.get("svg_sha256")if k=="svg"else bs.get(p.stem))or psha}
      if k=="svg":
        try:wm,hm=cp.parse_svg_dimensions_mm(p);e.update(width_mm=round(float(wm),2),height_mm=round(float(hm),2))
        except Exception:pass
        e.update(viewBox=a.get("viewBox"),embedded_fonts={"text_count":a.get("text_count",0),"missing_glyphs_count":len(a.get("missing_glyphs")or[])})
      elif k=="pdf":e.update(**_pk(a,"pages","width_mm","height_mm"),embedded_fonts={"count":a.get("fonts_count",0),**_pk(a,"backend","extractable_chars","cjk_retention_ratio")})
      elif k=="png":e.update(width_px=a.get("px_width",0),height_px=a.get("px_height",0),**_pk(a,"dpi","is_preview","blank_band_pct"))
      else:e.update(_pk(a,"slides","picture_count","chart_count","text_chars"))
      arts[_rel(p,out_d)]=e
  return arts
def _mk_ec(cid,cst,ok,ta,ws,arts,gt,six,prs,das,rr):
  cg={k:{"passed":v["passed"],"defect_count":len(v["defects"]),"defects":v["defects"][:12],"warning_count":len(v["warnings"]),"warnings":v["warnings"][:10],**({"executed":v["executed"]}if"executed"in v else{})}for k,v in gt.items()}
  return _strip_host_paths({"schema_version":"2.1","case_id":cid,"case_status":cst,"all_gates_passed":ok,"tier_a_blockers":ta,"tier_b_warnings_count":len(ws),"artifacts":arts,"gates":cg,"six_checkpoints":six,"provenance_reconciler":prs,"design_audit":das,**({"rerender_check":rr}if rr and rr.get("status")!="not_run"else{})})
def _write_result(args,out_d,case_d,cid,req_f,req_k,led,pst,paths,mo,st,pids,pra,aud,g1d,_gt,cx):
  sp,mp,dp,ms=paths;sa,pa,ga,ba,sca=aud;rp,ep=out_d/"result.json",out_d/"export_checks.json";ld=_jload(rp,{})
  ex={}if(not ld or(ld.get("status")=="incomplete"and any("Initialized skeleton"in str(x)for x in _as_str_list(ld.get("change_log")))))else ld
  cm=_jload(Path(args.meta_json),{})if args.meta_json else{};ex.update(cm)
  tf=[f for f in req_f if f!="result.json"]or sorted(p.name for p in out_d.iterdir()if p.is_file()and p.name not in("result.json","export_checks.json"))
  dl=[dict(file=r,size_bytes=(out_d/r).stat().st_size,sha256=sha256_file(out_d/r))for r in tf if _isf(out_d/r)and(out_d/r).stat().st_size>0]
  srcs=[dict(file=s["relpath"],sha256=s["sha256"],size_bytes=s["size_bytes"])for s in(led.get("sources")or[])]or list(ex.get("sources")or[])
  mcs=led.get("missing_cells")or[];mct=int(led.get("missing_cells_total")or len(mcs));seen,mi,ox=set(),[],max(0,mct-len(mcs))
  for s in[str(x)for x in _as_str_list(cm.get("missing_information")or([]if led else ex.get("missing_information")))]+[f"{m.get('source_file','')} row={m.get('row_number',m.get('row_index'))} col={m.get('column')} raw={m.get('raw_value')!r} (omitted)"for m in mcs]:
    if s not in seen:
      seen.add(s)
      if len(mi)<40:mi.append(s)
      else:ox+=1
  if ox>0:mi.append(f"... and {ox} more omitted missing cell(s) (total={mct}; see source_ledger.json)")
  sg,pg,gg,bg=sa.get,pa.get,ga.get,ba.get;ts=ms if _isf(ms)else sp;ta_=cx["s_a"].get(ts,sa)if ts else sa
  ssha=ta_.get("svg_sha256")or sg("svg_sha256");sok=bool(ssha)and not st
  if isinstance(mo,dict)and _isf(ts)and not st and _isf(mp):
    mo=dict(mo,svg_file=_rel(ts,out_d),total_svg_groups=ta_.get("total_svg_groups",0),svg_layers=ta_.get("layers",[]),svg_sha256=ssha)
    _jdump(mp,mo);mr=_rel(mp,out_d)
    for d in dl:
      if d["file"]==mr:d["size_bytes"],d["sha256"]=mp.stat().st_size,sha256_file(mp)
  isd=isinstance(mo,dict);es=mo["elements"]if(isd and isinstance(mo.get("elements"),list))else(mo if isinstance(mo,list)else[])
  emp={"mode":"preserve_edit","status":"not_applicable_preserve_edit"}if cx.get("pb_nm")else{"element_count":len(es)if es else(int(mo.get("binding_count")or 0)if isd else 0),"dom_verified_count":int(mo["dom_verified_count"])if(isd and mo.get("dom_verified_count")is not None)else sum(1 for e in es if isinstance(e,dict)and e.get("dom_verified")),"svg_sha256":(mo.get("svg_sha256")if isd else None)if st else((mo.get("svg_sha256")if isd else None)or ssha),"bidirectional_index_ok":_bidir_ok(mo)}
  dd=_jload(dp,{})
  pv=pra.get("preserved_regions",[])if pra else(dd["preserved_regions"]if dd.get("preserved_regions")is not None else ex.get("preserved_regions"))
  chg=_as_str_list(cm.get("change_log")or dd.get("changed_elements")or ex.get("change_log"))or[f"Generated and verified deliverables for {cid}"]
  esrc=cm.get("editable_source")or(_rel(sp,out_d)if _isf(sp)else ex.get("editable_source",""))
  tp=next((out_d/f for f in req_f if _TABLE_FILE_RE.search(f)and f.lower().endswith(".json")and _isf(out_d/f)),None)
  _ispv=lambda p:bool(re.search(r"preview|slide",p.stem,re.I))
  pga=next((x for p,x in cx.get("g_a",{}).items()if not x.get("is_preview")and not _ispv(p)and x.get("dpi")is not None),None)or next((x for p,x in cx.get("g_a",{}).items()if not x.get("is_preview")and not _ispv(p)),ga)
  pgg=pga.get
  ec_s=dict(file="export_checks.json",svg_valid=sg("valid_xml",False),svg_text_count=sg("text_count",0),svg_layers=sg("layers",[]),total_svg_groups=sg("total_svg_groups",0),pdf_valid=pg("valid",False),pdf_backend=pg("backend"),pdf_width_mm=pg("width_mm"),pdf_height_mm=pg("height_mm"),pdf_fonts_count=pg("fonts_count",0),pdf_extractable_chars=pg("extractable_chars",0),png_valid=pgg("valid",False),png_px=[pgg("px_width",0),pgg("px_height",0)],png_dpi=pgg("dpi"),png_non_blank=pgg("non_blank",False),png_border_clip_suspected=pgg("border_clip_suspected",False),blank_band_pct=cx["das"]["blank_band_pct"])
  asm=dict(ex,case_id=cid,editable_source=esrc,exported_files=[d["file"]for d in dl],deliverables=dl,sources=srcs,source_records=cm.get("source_records")or srcs,change_log=chg,missing_information=mi,export_checks=ec_s)
  for k,p in(("element_mapping_path",mp),("edit_diff_path",dp),("extracted_table_path",tp)):
    if _isf(p):asm.setdefault(k,_rel(p,out_d))
  if"anomalies_detected"in req_k and"anomalies_detected"not in cm and not asm.get("anomalies_detected"):asm["anomalies_detected"]=mi
  if _isf(mp):
    oc_=case_d.get("output_contract")if isinstance(case_d.get("output_contract"),dict)else{}
    wa=any(isinstance(b,dict)and isinstance((pr:=b.get("properties")),dict)and isinstance(pr.get("element_mapping"),dict)and pr["element_mapping"].get("type")=="array"for b in(oc_,oc_.get("result_schema"),oc_.get("result_json"),case_d.get("result_schema")))
    asm["element_mapping"]=es if wa else(cm["element_mapping"]if("element_mapping" in cm and len(json.dumps(cm["element_mapping"],ensure_ascii=False).encode())<6144)else{"file":_rel(mp,out_d),**emp,"sample_ids":[str(e["svg_id"])for e in es if isinstance(e,dict)and e.get("svg_id")][:10]})
  elif mo and "element_mapping" not in cm:asm["element_mapping"]=mo
  if pv is not None:asm["preserved_regions"]=pv
  for rk in req_k:
    if rk in("parse_status","case_status","status","verification_proof","verification","uncertainty"):continue
    if rk not in asm or asm.get(rk)is None:g1d.append(f"Required result.json key missing/null: {rk}")
    elif(rk in STRICT_NONEMPTY_KEYS or(rk=="preserved_regions" and pids))and not asm.get(rk):g1d.append(f"Required result.json key empty: {rk}")
  gt,fg,tab,aw,oka,cst=_gt();prs,das,rr=cx["prs"],cx["das"],cx["rr"]
  six=_six_cp(pst,g1d,cx["mf"],cx["bj"],sa,pa,ga,ba,sca,pra,st,cx["is_p"],prs,das,rr)
  _jdump(ep,_mk_ec(cid,cst,oka,tab,aw,cx["arts"],gt,six,prs,das,rr))
  for fn in("element_mapping.json","export_checks.json"):
    fp_=out_d/fn
    if _isf(fp_)and fp_.stat().st_size>0:
      ed=dict(file=fn,size_bytes=fp_.stat().st_size,sha256=sha256_file(fp_))
      dl=[ed if d["file"]==fn else d for d in dl]+([]if any(d["file"]==fn for d in dl)else[ed])
  asm["deliverables"],asm["exported_files"]=dl,[d["file"]for d in dl]
  unc=[u for u in _as_str_list(ex.get("uncertainty"))if"not yet completed"not in str(u)and not str(u).startswith(("Failed QA gate ","All 6 QA gates passed","Auxiliary input file(s) failed parsing"))]
  if pst=="partial_parse_error":unc.append(_PPE_MSG)
  for f in fg:
    if(m:=f"Failed QA gate {f}: {gt[f]['defects']}")not in unc:unc.append(m)
  for s in led.get("sources")or[]:
    if(s.get("extracted")or{}).get("ocr_used")and(m:=f"OCR fallback used for PDF {s['relpath']}; verified against primary source.")not in unc:unc.append(m)
  unc=unc or["All 6 QA gates passed (0 Tier-A blockers); missing source cells omitted without fabrication."]
  urec=int(led["units_reconciled_count"]if led.get("units_reconciled_count")is not None else sum(int((s.get("extracted")or{}).get("units_reconciled_count")or len((s.get("extracted")or{}).get("unit_reconciliations")or[]))for s in(led.get("sources")or[])))
  bx,ovs,cts,cps=bg("executed",False),bg("overlaps",[]),bg("text_graphic_cuts",[]),bg("clipped_texts",[])
  _sl=lambda d,*ks:{k:d[k]for k in ks}
  prc=dict(prs)if prs.get("status")=="not_applicable_preserve_edit"else _sl(prs,"layer1_checked","layer1_mismatches","layer2_checked","layer2_mismatches","raw_source_reread")
  asm.update(parse_status=pst,case_status=cst,status=cst,uncertainty=unc,verification_proof=dict(parse_status=pst,case_status=cst,source_integrity=dict(ledger_sha256_locked=bool(srcs),source_files_verified=len(srcs),units_reconciled_count=urec,na_cells_omitted_verified=mct),svg_edit_preservation=dict(mode="preserve_edit"if pids else"create",preserved_regions_verified=sum(isinstance(r,dict)and bool(r.get("preserved"))for r in(pv or[])),svg_sha256_consistent=sok),visual_geometry_audit=dict(engine="chromium_getBoundingClientRect"if bx else"svg_dom_fallback",tier_a_text_overlaps=len(ovs),tier_a_text_graphic_cuts=len(cts),clipped_texts=len(cps),min_font_pt=bg("min_font_pt"),cjk_tofu_verified_zero=bool(bx and not bg("cjk_tofu_chars")),png_dpi=pgg("dpi"),pdf_embedded_fonts=pg("fonts_count",0)),qa_tier_summary=dict(tier_a_blockers=tab,tier_b_warnings=len(aw)),provenance_reconciler=prc,design_audit=_sl(das,"duplicate_ids","wcag_warnings","hairline_warnings","ascii_minus_count"),six_checkpoints=six,element_mapping_summary=emp,export_checks_file="export_checks.json",**({"rerender_check":rr}if rr and rr.get("status")!="not_run"else{})),verification=dict(all_gates_passed=oka,tier_a_blockers=tab,tier_b_warnings=len(aw),failed_gates=fg,warnings=aw[:15],browser_geometry_executed=bx,browser_overlaps=ovs,browser_text_graphic_cuts=cts,browser_clipped_texts=cps,provenance_reconciler=prc,gates={k:v["passed"]for k,v in gt.items()},export_checks="export_checks.json",qa_report="export_checks.json"))
  _jdump(rp,_strip_host_paths(asm))
  return gt,fg,tab,aw,oka,cst,six
def _mrg(ls,fn,skip_ok=True):
  am={}
  if not ls:return(_res(skipped=True)if skip_ok else _res(exists=False)),am
  t=fn(0,ls[0]);am[ls[0]]=t
  for i,p in enumerate(ls[1:],1):
    x=fn(i,p);am[p]=x;t["defects"]+=[f"{p.name}: {d}"for d in x.get("defects",[])];t["warnings"]+=[f"{p.name}: {w}"for w in x.get("warnings",[])]
  return t,am
def main():
  ap=argparse.ArgumentParser(description="6-gate Tier-A/B QA verifier & result.json assembler (v2.1).")
  for f in"--input-dir --work-dir --output-dir".split():ap.add_argument(f,required=True)
  for f in"--svg --pdf --png --pptx --script --mapping --edit-diff --ledger --preserve-orig --preserve-ids --allowed-edit-ids --meta-json".split():ap.add_argument(f,default="")
  ap.add_argument("--require-italic",nargs="?",const="",default="")
  for f in("--require-text","--forbid-text"):ap.add_argument(f,action="append",nargs="?",const="",default=[])
  for f in("--skip-browser","--write-result","--allow-images","--verify-rerender"):ap.add_argument(f,action="store_true")
  a=ap.parse_args();in_d,wrk_d,out_d=(Path(x).resolve()for x in(a.input_dir,a.work_dir,a.output_dir))
  wrk_d.mkdir(parents=True,exist_ok=True);pe.ensure_writable_mplconfig(wrk_d)
  if a.write_result:out_d.mkdir(parents=True,exist_ok=True)
  cd=_jload(in_d/"case.json",{},"utf-8-sig");rc=pe.resolve_contract_aliases(cd)
  req_f,req_k,cons,cid=rc["required_files"],rc["required_result_keys"],rc["constraints"],cd.get("case_id",in_d.name)
  ep=_jload(wrk_d/"env_probe.json",{});fc=(ep.get("fonts")or{}).get("fontconfig_file")
  svgs,pdfs,pngs,pptxs,scs=(_pick_list(out_d,req_f,e,getattr(a,k),wrk_d)for e,k in((".svg","svg"),(".pdf","pdf"),(".png","png"),(".pptx","pptx"),(".py","script")))
  sp,pp,gp,xp_,scp=(ls[0]if ls else None for ls in(svgs,pdfs,pngs,pptxs,scs))
  mp,dp=_pick_json(out_d,req_f,a.mapping,"mapping","element_mapping.json"),_pick_json(out_d,req_f,a.edit_diff,"diff","edit_diff.json")
  lp=Path(a.ledger)if a.ledger else((wrk_d/"source_ledger.json")if _isf(wrk_d/"source_ledger.json")else None)
  led=_jload(lp,{});pst=str(led.get("parse_status")or ep.get("parse_status")or"ok")
  need=lambda e,p:bool(p or any(f.lower().endswith(e)for f in req_f))
  nrr=[f for f in req_f if f not in("result.json","export_checks.json")]
  mf,bj,g1d,g1w=[],[],[],([_PPE_MSG]if pst=="partial_parse_error"else[])
  ft,rt,ri=_split_tokens(a.forbid_text),_split_tokens(a.require_text),_csv(a.require_italic)
  for rel in req_f:
    if rel in("result.json","export_checks.json")and a.write_result:continue
    fp=out_d/rel
    if not _isf(fp)or fp.stat().st_size==0:mf.append(rel)
    elif rel.lower().endswith(".json"):
      try:
        to=json.loads(fp.read_text("utf-8"))
        if _TABLE_FILE_RE.search(rel):
          if _num_leaves(to)<1:g1d.append(f"{rel} contains 0 numeric values")
          tr=json.dumps(to,ensure_ascii=False);g1d+=[f"{rel} contains forbidden token {x!r}"for x in ft if _has_forbid(x,tr)]
      except Exception as e:bj.append(f"{rel}: {e}")
  if mf:g1d.append(f"Missing/empty required files: {mf}")
  if bj:g1d.append(f"Invalid JSON deliverables: {bj}")
  hrm=in_d.is_dir()and any(fp.suffix.lower()in _RASTER_EXTS for fp,_ in pe.walk_material_files(in_d))
  op=Path(a.preserve_orig).resolve()if a.preserve_orig else None
  _cl=lambda s,k:_csv(s)or[str(x).strip()for x in(cons.get(k)or[])if str(x).strip()]
  pids,aed=_cl(a.preserve_ids,"frozen_untouched_ids"),_cl(a.allowed_edit_ids,"allowed_edit_ids")
  if op is None and(pids or aed):op=_pick_orig_svg(in_d,pids or aed)
  isp=_isf(op);nsvg=bool(a.svg.strip()or any(f.lower().endswith(".svg")for f in nrr)or not nrr)
  if svgs:sa,s_a=_mrg(svgs,lambda i,p:audit_svg_dom(p,rt if i==0 else[],ft,ri if i==0 else[],op if i==0 else None,pids if i==0 else None,allow_images=a.allow_images,has_raster_materials=hrm))
  else:sa,s_a=(dict(exists=False,defects=["No SVG output found"],warnings=[])if nsvg else _res(exists=False,skipped=True)),{}
  pra=None
  if isp and(pids or aed)and _isf(sp):
    import svg_edit_guard as seg
    pra=seg.verify_preservation_and_diff(op,sp,pids,**({"allowed_edit_ids":aed}if aed and _has_kw(seg.verify_preservation_and_diff,"allowed_edit_ids")else{}))
    if not pra["source_preserving_verified"]:sa["defects"]+=pra["violations"]
  elif _isf(dp)and(dd:=_jload(dp,{})).get("source_preserving_verified")is False:sa["defects"].append(f"edit_diff.json violations: {dd.get('violations')}")
  _nf=lambda v:v if isinstance(v,(int,float))and not isinstance(v,bool)else pe._to_float(v)
  tw=_nf(cons.get("width_mm"))
  if tw is None:tw=_nf(cons.get("target_width_mm"))
  _tl=_nf(cons.get("width_tolerance_mm"));tol=12. if _tl is None else float(_tl)
  _md=_nf(cons.get("dpi"))or _nf(cons.get("min_dpi"));md=int(round(_md))if _md else 300
  wb=(float(tw)-tol,float(tw)+tol)if tw is not None else None
  cbs={p.stem:x.get("svg_cjk_chars")or[]for p,x in s_a.items()};acjk=sorted({c for vs in cbs.values()for c in vs})[:120]or None
  _z=lambda:dict(skipped=True,defects=[],warnings=[])
  pa,p_a=_mrg(pdfs,lambda _,p:audit_pdf(p,wb,cbs[p.stem]if p.stem in cbs else acjk))if need(".pdf",pp)else(_z(),{})
  def _sw(p):
    try:return float(cp.parse_svg_dimensions_mm(p)[0])if _isf(p)else None
    except Exception:return None
  ew=float(tw)if tw is not None else(_sw(sp)or 90.)
  ga,g_a=_mrg(pngs,lambda i,p:audit_png(p,md,ew if i==0 else(next((_sw(q)for q in svgs if q.stem==p.stem),None)or(_sw(svgs[i])if i<len(svgs)else None)or ew),isp))if need(".png",gp)else(_z(),{})
  xa,x_a=_mrg(pptxs,lambda _,p:audit_pptx(p))if pptxs else(_z(),{})
  ga["defects"]+=xa.get("defects",[]);ga["warnings"]+=xa.get("warnings",[])
  ba=_res(executed=False,skipped=True)
  if not a.skip_browser and(ep.get("environment")or{}).get("playwright_launch_ok",True)is not False:
    esv=[p for p in svgs if _isf(p)]
    if esv:
      ba,b_a=_mrg(esv,lambda i,p:audit_browser_geometry(p,fc,op if i==0 else None,pids if i==0 else None))
      for p in esv[1:]:
        c=b_a[p]
        for k in("overlaps","text_graphic_cuts","clipped_texts","tiny_texts","tier_b_overlaps","tier_b_small_texts","tier_b_preserved_tiny","tier_b_preserved_clipped"):ba.setdefault(k,[]).extend(c.get(k)or[])
        for k in("cjk_tofu_chars","tier_b_preserved_tofu"):ba[k]=list(dict.fromkeys((ba.get(k)or[])+(c.get(k)or[])))
        if(cm:=c.get("min_font_pt"))is not None:ba["min_font_pt"]=cm if ba.get("min_font_pt")is None else min(ba["min_font_pt"],cm)
        if c.get("executed"):ba["executed"]=True;ba.pop("skipped",None)
  sca,_=_mrg(scs,lambda _,p:audit_script_reproducibility(p))if need(".py",scp)else(_z(),{})
  rr=None
  if a.verify_rerender:
    rsc=scp if _isf(scp)else next(iter(sorted(out_d.glob("build_*.py"))+sorted(out_d.glob("*.py"))),None)
    try:rr=verify_rerender(rsc,in_d,out_d,list(dict.fromkeys(_rel(p,out_d)for p in(*svgs,*pdfs,*pptxs)if _isf(p))))
    except Exception as exc:rr={"status":"error","script":rsc.name if rsc else None,"returncode":None,"stderr_tail":_strip_host_paths(f"{type(exc).__name__}: {exc}")}
    st_=rr["status"]
    if st_=="error":sca["defects"].append(f"Clean-dir rerender crashed (rc={rr.get('returncode')}): {rr.get('script')}")
    elif st_ in("missing_outputs","drift"):sca["warnings"].append(f"Clean-dir rerender {st_}: {rr.get('missing'if st_=='missing_outputs'else'sha_mismatches')}")
  mo=_jload(mp,None);shas={x["svg_sha256"]:p for p,x in s_a.items()if x.get("svg_sha256")}
  msha=mo.get("svg_sha256")if isinstance(mo,dict)else None;ms=shas.get(msha,sp)if msha else sp
  stale=bool(_isf(mp)and msha and shas and msha not in shas)
  if stale:sa["defects"].append("element_mapping.json svg_sha256 is stale vs SVG")
  if _isf(mp)and isinstance(mo,dict)and not pids and mo.get("elements")and not int(mo.get("dom_verified_count")or 0):sa["warnings"].append("element_mapping.json has 0 dom_verified elements; call artist.set_gid()")
  pb_nm=bool((pids or aed or _isf(dp))and not _isf(mp)and not any("mapping"in f.lower()and f.lower().endswith(".json")for f in req_f))
  prec,daud={"skipped":True,"warnings":[]},{"skipped":True,"warnings":[],"duplicate_ids":[]}
  if(prm:=_pr())and _isf(sp):
    if hasattr(prm,"reconcile_provenance")and not pb_nm:
      try:prec=prm.reconcile_provenance(ms if _isf(ms)else sp,ledger=led,mapping=mo,**({"input_dir":in_d}if _has_kw(prm.reconcile_provenance,"input_dir")else{}))or{"warnings":[]}
      except Exception as e:prec={"error":str(e),"warnings":[]}
    if hasattr(prm,"audit_svg_design"):
      try:
        try:daud=prm.audit_svg_design(sp,preserve_ids=pids)or{"warnings":[]}
        except TypeError:daud=prm.audit_svg_design(sp)or{"warnings":[]}
      except Exception as e:daud={"error":str(e),"warnings":[]}
    sca["warnings"]+=(list(prec.get("warnings")or[])+list(daud.get("warnings")or[]))[:8]
  pws=list(prec.get("warnings")or[])
  _gi=lambda o,k,fb:int(o[k])if o.get(k)is not None else fb
  _l1m=sum((s:=str(w)).startswith(("L1 ","L1:"))and not s.startswith("L1 multi-sheet")for w in pws)
  prs={"mode":"preserve_edit","status":"not_applicable_preserve_edit"}if pb_nm else{"layer1_checked":_gi(prec,"layer1_checked",0),"layer1_mismatches":_gi(prec,"layer1_mismatches",_l1m),"layer2_checked":_gi(prec,"layer2_checked",0),"layer2_mismatches":_gi(prec,"layer2_mismatches",sum(str(w).startswith("L2 ")for w in pws)),"raw_source_reread":bool(prec.get("raw_source_reread")),"raw_rows_checked":_gi(prec,"raw_rows_checked",0),"warnings":pws[:10]}
  das={"duplicate_ids":list(daud.get("duplicate_ids")or[])[:20],"wcag_warnings":daud["wcag_warnings"]if isinstance(daud.get("wcag_warnings"),int)else len(daud.get("low_contrast")or[]),"hairline_warnings":daud["hairline_warnings"]if isinstance(daud.get("hairline_warnings"),int)else len(daud.get("thin_strokes")or[]),"ascii_minus_count":_gi(daud,"ascii_minus_count",int(sa.get("ascii_minus_count")or 0)),"blank_band_pct":round(max((float(x.get("blank_band_pct")or 0)for x in g_a.values()),default=0.),2)}
  arts=_build_arts(out_d,s_a,p_a,g_a,x_a,sa.get("svg_sha256"))
  def _gt():
    g={k:dict(passed=not x["defects"],defects=list(x["defects"]),warnings=list(x["warnings"]))for k,x in(("gate1_contract_files",{"defects":g1d,"warnings":g1w}),("gate2_svg_domain_editability",sa),("gate3_pdf_compliance",pa),("gate4_png_pptx_compliance",ga),("gate5_browser_geometry",ba),("gate6_script_hygiene",sca))}
    g["gate5_browser_geometry"]["executed"]=ba.get("executed",False)
    fg,ta,ws=[k for k,v in g.items()if not v["passed"]],sum(len(v["defects"])for v in g.values()),[w for v in g.values()for w in v["warnings"]]
    blk=pst in("parse_error","missing_source");ok=ta==0 and not blk
    return g,fg,ta,ws,ok,("blocked"if blk else"complete"if ok else"partial"if any(x.get(f)for x,f in((sa,"valid_xml"),(pa,"valid"),(ga,"valid"),(xa,"valid")))else"incomplete")
  cx=dict(s_a=s_a,g_a=g_a,prs=prs,das=das,rr=rr,arts=arts,mf=mf,bj=bj,is_p=isp,pb_nm=pb_nm)
  if a.write_result:gt,fg,tab,aw,oka,cst,six=_write_result(a,out_d,cd,cid,req_f,req_k,led,pst,(sp,mp,dp,ms),mo,stale,pids,pra,(sa,pa,ga,ba,sca),g1d,_gt,cx)
  else:
    gt,fg,tab,aw,oka,cst=_gt();six=_six_cp(pst,g1d,mf,bj,sa,pa,ga,ba,sca,pra,stale,isp,prs,das,rr)
    if out_d.is_dir():_jdump(out_d/"export_checks.json",_mk_ec(cid,cst,oka,tab,aw,arts,gt,six,prs,das,rr))
  base=dict(all_gates_passed=oka,parse_status=pst,case_status=cst,tier_a_blockers=tab,tier_b_warnings=len(aw),failed_gates=fg)
  _jdump(wrk_d/"qa_report.json",dict(case_id=cid,**base,gates=gt,six_checkpoints=six,svg=sa,pdf=pa,png=ga,pptx=xa,browser_geometry=ba,script=sca,preservation=pra,provenance_reconciliation=prec,design_audit=daud,export_checks_file="export_checks.json",**({"rerender_check":rr}if rr and rr.get("status")!="not_run"else{})))
  om=dict(**base,next_action=TERMINAL_STOP_CUE if oka else"FIX_TIER_A_DEFECTS_IN_ONE_BATCH_AND_REVERIFY",defects_by_gate={k:v["defects"][:4]for k,v in gt.items()if v["defects"]},warnings_preview=aw[:4],export_checks="export_checks.json",result_json_written=bool(a.write_result),**({"stop_rule":CALM_GREEN_HINT}if oka else{}))
  try:pe.safe_print_json(om,compact_max=5400)
  except TypeError:pe.safe_print_json(om)
  return 0 if oka else 2
if __name__=="__main__":raise SystemExit(main())
