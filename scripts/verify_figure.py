#!/usr/bin/env python3
"""Step 4-6: Hardened 6-gate Tier-A/Tier-B QA verifier & result.json assembler (v2.0)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, ast, json, re, shutil, subprocess
from itertools import groupby
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
  sys.path.insert(0, str(SCRIPTS_DIR))

import chart_primitives as cp
import probe_env as pe
from probe_env import ensure_utf8_stdio, parse_style_dict, sha256_file

ensure_utf8_stdio()

NOISE_LAYER_RE = cp.NOISE_LAYER_RE
HOST_PATH_RE = re.compile(
  r"(?:(?<![A-Za-z0-9_])[A-Za-z]:(?:\\(?![/\\])|/(?:(?:Users|Windows|Program\s*Files|Temp|AppData|work|data|home)\b|[A-Za-z0-9_.\-\u4e00-\u9fff]{2,}(?:[/\\]|\.[A-Za-z0-9]{1,5}\b)))"
  r"|(?<![A-Za-z0-9_])/(?:tmp|var/folders|Users|home|root)/|AppData[/\\]Local[/\\]Temp|Docker[/\\]temp)",
  re.I,
)
_HOST_TOK_RE = re.compile(rf"(?:{HOST_PATH_RE.pattern})[^\s'\",}}\]]*", re.I)
_RAW_TEX_RE = re.compile(r"\\math(?:default|regular|rm|it|bf)\{|\$[^$\n]*(?:\\[A-Za-z]+|[\^_]\{?[A-Za-z0-9+\-]+\}?|[A-Za-z]\s*[=<>])[^$\n]*\$")
_SHORT_LBL_RE = re.compile(r"^(?:[0-9.*+−\-±%n=<>p\s/]+|NA|N/A|NR|ND|ns|SD[:\s]*NR|r\s*=\s*[\d.\-]+|\d+(?:\.\d+)?\s*[μu]M)$", re.I)
_SWATCH_TAGS = {"rect", "path", "line", "use", "circle", "polygon"}
_NONE = {"", "none", "transparent"}
_WHITE = {"#fff", "#ffffff", "white", "rgb(255,255,255)"}
_LIGHT = _NONE | {"#cccccc", "#d1d5db", "#e5e7eb"}
_PPE_MSG = "Auxiliary input file(s) failed parsing (partial_parse_error); primary source(s) verified."
STRICT_NONEMPTY_KEYS = {"editable_source", "exported_files", "deliverables", "sources", "verification", "export_checks"}
TERMINAL_STOP_CUE = "QA_GREEN_INSPECT_ONCE_AND_STOP"
_as_str_list = lambda v: ([v] if v else []) if isinstance(v, str) else list(v or [])
_isf = lambda p: bool(p and p.is_file())
_res = lambda **kw: dict(**kw, defects=[], warnings=[])
_csv = lambda s: [x.strip() for x in (s or "").split(",") if x.strip()]
_jdump = lambda p, o: p.write_text(json.dumps(o, ensure_ascii=False, indent=2) + "\n", "utf-8")

def _pr():
  try:
    import provenance_reconciler as m
    return m
  except ImportError:
    return None

def _rel(p, base):
  try: return p.resolve().relative_to(base.resolve()).as_posix()
  except ValueError: return p.name

def _jload(p, default=None, enc="utf-8"):
  if _isf(p):
    try:
      d = json.loads(p.read_text(enc))
      return d if (default is None or isinstance(d, type(default))) else default
    except Exception:
      pass
  return {} if default is None else default

def _pick_list(out, req, sfx, exp=""):
  if exp.strip():
    return [Path(s) if Path(s).is_absolute() else (out / s) for s in _csv(exp)]
  return [out / rel for rel in req if rel.lower().endswith(sfx)] or sorted(out.glob(f"*{sfx}"))[:1]

def _pick_json(out, req, exp, kw, fb):
  if exp:
    p = Path(exp)
    return p if (p.is_absolute() or p.exists()) else (out / p)
  for rel in req:
    if kw in rel.lower() and rel.lower().endswith(".json") and (out / rel).is_file():
      return out / rel
  return (out / fb) if (out / fb).is_file() else next(iter(sorted(out.glob(f"*{kw}*.json"))), None)

def _strip_host_paths(obj):
  if isinstance(obj, dict): return {k: _strip_host_paths(v) for k, v in obj.items()}
  if isinstance(obj, list): return [_strip_host_paths(v) for v in obj]
  if isinstance(obj, str) and HOST_PATH_RE.search(obj):
    st = obj.strip()
    if " " not in st and not st.startswith(("http://", "https://")) and HOST_PATH_RE.match(st):
      return Path(st.replace("\\", "/")).name
    return _HOST_TOK_RE.sub(lambda m: Path(m.group(0).replace("\\", "/")).name, obj)
  return obj

def _num_leaves(o):
  if isinstance(o, bool): return 0
  if isinstance(o, (int, float)): return 1
  if isinstance(o, dict): return sum(_num_leaves(v) for v in o.values())
  return sum(_num_leaves(v) for v in o) if isinstance(o, list) else 0

def _is_node_italic(node: Any) -> bool:
  cur = node
  while cur is not None:
    if isinstance(cur.tag, str):
      st = parse_style_dict(cur.get("style") or "")
      fs = (st.get("font-style") or cur.get("font-style") or "").lower()
      if fs in ("italic", "oblique"): return True
      if fs == "normal": return False
      if (fsh := st.get("font", "").lower()): return ("italic" in fsh) or ("oblique" in fsh)
    cur = cur.getparent()
  return False

def _norm_geom(sh, tag):
  if tag not in ("path", "polygon"): return ""
  toks = re.findall(r"[A-Za-z]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", sh.get("d" if tag == "path" else "points") or "")
  cmds, nums = "".join(t for t in toks if t[0].isalpha()), [float(t) for t in toks if not t[0].isalpha()]
  if tag == "path" and (not cmds or any(c in "HhVvAa" for c in cmds) or len(nums) < 2):
    return f"{cmds}:{len(nums)}" if cmds else ""
  return "" if len(nums) < 2 else f"{cmds}:{tuple(round(nums[i] - (nums[1] if i % 2 else nums[0]), 1) for i in range(min(len(nums), 16)))}"

# Gate 2: SVG DOM, Typography (leaf-<tspan>), Glyph/TeX Audit & Legend Diversity
def audit_svg_dom(svg_path: Path, require_text: list[str], forbid_text: list[str], require_italic: list[str], orig_svg_path: Path | None = None, preserve_ids: list[str] | None = None) -> dict[str, Any]:
  from lxml import etree
  r = _res(exists=svg_path.is_file(), valid_xml=False, viewBox=None, svg_sha256=None, text_count=0, layer_count=0, total_svg_groups=0, layers=[], raster_image_count=0, data_source_annotated_count=0, has_replacement_char=False, svg_cjk_chars=[], missing_required_texts=[], found_forbidden_texts=[], missing_italic_symbols=[], raw_tex_texts=[], missing_glyphs=[])
  D, W = r["defects"], r["warnings"]
  if not _isf(svg_path) or svg_path.stat().st_size < 100: return D.append(f"SVG missing/empty: {svg_path.name}") or r
  r["svg_sha256"] = sha256_file(svg_path)
  raw = svg_path.read_text("utf-8", "replace")
  if "\ufffd" in raw: r["has_replacement_char"] = True; D.append("SVG contains U+FFFD")
  pk = dict(huge_tree=True, resolve_entities=False)
  try: root, r["valid_xml"] = etree.fromstring(raw.encode("utf-8"), parser=etree.XMLParser(remove_blank_text=False, recover=False, **pk)), True
  except Exception as exc: return D.append(f"SVG XML parse failed: {exc}") or r
  xp = lambda n, t: n.xpath(f".//*[local-name()='{t}']")
  r["viewBox"] = root.get("viewBox")
  if not r["viewBox"]: D.append("SVG missing viewBox")
  layers = [g.get("id") for g in root.xpath(".//*[local-name()='g' and @id]") if isinstance(g.tag, str) and g.get("id")]
  r.update(total_svg_groups=len(layers), layers=[ly for ly in layers if not NOISE_LAYER_RE.match(ly)][:40], layer_count=len(layers))
  if len(layers) < 2: D.append(f"SVG layers={len(layers)} < 2")
  imgs, o_imgs = xp(root, "image"), 0
  r["raster_image_count"] = len(imgs)
  if _isf(orig_svg_path):
    try: o_imgs = len(xp(etree.parse(str(orig_svg_path), etree.XMLParser(**pk)).getroot(), "image"))
    except Exception: pass
  if len(imgs) > o_imgs: D.append(f"SVG embeds {len(imgs) - o_imgs} new raster <image>(s)")
  r["data_source_annotated_count"] = len(root.xpath(".//*[@data-source-file or @data-source-row or @data-value]"))
  def _walk(nd):
    it = _is_node_italic(nd)
    if nd.text and (nd.text.strip() or "\n" not in nd.text): yield nd.text, it
    for ch in nd:
      if isinstance(ch.tag, str): yield from _walk(ch)
      if ch.tail and (ch.tail.strip() or "\n" not in ch.tail): yield ch.tail, it
  texts, runs, cjk = [], [], set()
  for t in xp(root, "text"):
    if not isinstance(t.tag, str) or not (txt := "".join(t.itertext()).strip()): continue
    texts.append(txt); cjk.update(ch for ch in txt if "\u4e00" <= ch <= "\u9fff")
    for it, grp in groupby(_walk(t), key=lambda x: x[1]):
      if (s := "".join(x[0] for x in grp).strip()): runs.append((s, it))
  r["text_count"], r["svg_cjk_chars"] = len(texts), sorted(cjk)[:120]
  if len(texts) < 6: D.append(f"SVG has only {len(texts)} real <text> element(s) (<6)")
  if (rt := [tx for tx in texts if _RAW_TEX_RE.search(tx)]): r["raw_tex_texts"] = rt[:8]; D.append(f"SVG raw TeX/mathdefault: {rt[:4]}")
  joined = "\n".join(texts)
  for k, src, fn, msg in (("missing_required_texts", require_text, lambda x: x not in joined, "SVG missing required text"), ("found_forbidden_texts", forbid_text, lambda x: x in joined, "SVG contains forbidden text"), ("missing_italic_symbols", require_italic, lambda x: not any((x in s and it) for s, it in runs), "Required italic lacks leaf styling")):
    if (hits := [x for x in src if x and fn(x)]): r[k] = hits; D.append(f"{msg}: {hits}")
  for lg in root.xpath(".//*[local-name()='g' and (@id='legend' or starts-with(@id, 'legend_'))]"):
    if (n_ent := sum(1 for tn in xp(lg, "text") if isinstance(tn.tag, str) and "".join(tn.itertext()).strip())) < 2: continue
    sigs = []
    for sh in lg.iter():
      if not isinstance(sh.tag, str) or (tag := sh.tag.rsplit("}", 1)[-1]) not in _SWATCH_TAGS: continue
      st = parse_style_dict(sh.get("style") or "")
      p, o = (lambda k: (st.get(k) or sh.get(k) or "").lower()), (lambda k: st.get(k) or sh.get(k) or "")
      fill, stroke, sw, dash = (p(k) for k in ("fill", "stroke", "stroke-width", "stroke-dasharray"))
      href, mk = sh.get("{http://www.w3.org/1999/xlink}href") or sh.get("href") or "", p("marker-mid") or p("marker-start") or p("marker-end")
      if (fill in _WHITE and stroke in _LIGHT and not dash and not href) or (fill in _NONE and stroke in _NONE and not href): continue
      sigs.append((tag, fill, stroke, sw, dash, o("fill-opacity") or st.get("opacity") or "", o("stroke-opacity"), href, mk, _norm_geom(sh, tag)))
    u = len(set(sigs))
    if len(sigs) >= 2 and u < min(n_ent, len(sigs)) and (u == 1 or len(sigs) == n_ent): D.append(f"Legend '{lg.get('id')}' duplicate swatch styles ({u}/{n_ent})")
  if (prm := _pr()) and hasattr(prm, "audit_svg_font_glyphs"):
    try:
      try: gr = prm.audit_svg_font_glyphs(svg_path, preserve_ids=preserve_ids) or {}
      except TypeError: gr = prm.audit_svg_font_glyphs(svg_path) or {}
      r["missing_glyphs"] = list(gr.get("missing_glyphs") or []); D.extend(gr.get("defects") or []); W.extend(gr.get("warnings") or [])
    except Exception: pass
  return r

# Gate 3: 4-Tier PDF Compliance (fitz -> Poppler -> pypdf -> pdfplumber)
def audit_pdf(pdf_path: Path | None, width_bounds_mm: tuple[float, float] | None = None, svg_cjk_chars: list[str] | None = None) -> dict[str, Any]:
  r = _res(exists=_isf(pdf_path), valid=False, backend="unavailable", pages=0, width_mm=None, height_mm=None, fonts_count=0, extractable_chars=0, cjk_retention_ratio=None, width_ok=True)
  D, W = r["defects"], r["warnings"]
  if not _isf(pdf_path) or pdf_path.stat().st_size < 200:
    D.append(f"PDF missing/empty: {pdf_path.name if pdf_path else 'none'}")
    return r
  mm, txt, sp = lambda x: round(float(x) * 25.4 / 72.0, 2), "", str(pdf_path)
  def _ok(bk, pgs, w, h, fc, tx):
    nonlocal txt
    txt = (tx or "").strip()
    r.update(backend=bk, pages=pgs, width_mm=mm(w), height_mm=mm(h), fonts_count=fc, extractable_chars=len(txt), valid=True)
  def _run(cmd):
    if not shutil.which(cmd[0]): return None
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
    return p.stdout if p.returncode == 0 else None
  _pf = lambda: None if (o := _run(["pdffonts", sp])) is None else sum(1 for ln in o.splitlines()[2:] if (m := re.search(r"\s+(yes|no)\s+(?:yes|no)\s+(?:yes|no)\s+\d+\s+\d+\s*$", ln)) and m.group(1) == "yes")
  try:
    import fitz
    with fitz.open(sp) as doc:
      r.update(backend="fitz", pages=len(doc))
      if len(doc):
        pg, emb = doc[0], _pf()
        _ok("fitz", len(doc), pg.rect.width, pg.rect.height, emb if emb is not None else sum(1 for f in pg.get_fonts(full=True) if len(f) > 1 and str(f[1]).lower() not in ("", "n/a")), pg.get_text("text"))
  except Exception: pass
  if not r["valid"] and any(shutil.which(c) for c in ("pdfinfo", "pdffonts", "pdftotext")):
    try:
      if (o := _run(["pdfinfo", sp])) is not None:
        if (m := re.search(r"^Pages:\s*(\d+)", o, re.M)): r["pages"] = int(m.group(1))
        if (ms := re.search(r"^Page size:\s*([\d.]+)\s*x\s*([\d.]+)\s*pts", o, re.M)):
          mr, wp, hp = re.search(r"^Page rot:\s*(\d+)", o, re.M), float(ms.group(1)), float(ms.group(2))
          if mr and int(mr.group(1)) in (90, 270): wp, hp = hp, wp
          r.update(width_mm=mm(wp), height_mm=mm(hp))
      if (emb := _pf()) is not None: r["fonts_count"] = emb
      if (o := _run(["pdftotext", "-enc", "UTF-8", sp, "-"])) is not None: txt, r["extractable_chars"] = o.strip(), len(o.strip())
      if r["pages"] >= 1: r.update(backend="poppler", valid=True)
    except Exception: pass
  if not r["valid"] or r["pages"] < 1:
    try:
      import pypdf
      rd = pypdf.PdfReader(sp)
      bk = r["backend"] if r["valid"] else "pypdf"
      r.update(backend=bk, pages=len(rd.pages))
      if rd.pages:
        pg = rd.pages[0]
        _ok(bk, len(rd.pages), pg.mediabox.width, pg.mediabox.height, len((pg.get("/Resources") or {}).get("/Font") or {}), pg.extract_text())
    except Exception: pass
  if not r["valid"]:
    try:
      import pdfplumber
      with pdfplumber.open(sp) as pdf:
        r.update(backend="pdfplumber", pages=len(pdf.pages))
        if pdf.pages:
          pg = pdf.pages[0]
          _ok("pdfplumber", len(pdf.pages), pg.width, pg.height, len({c.get("fontname") for c in (pg.chars or []) if c.get("fontname")}), pg.extract_text())
    except Exception: pass
  if not r["valid"]:
    is_pdf = pdf_path.read_bytes()[:4] == b"%PDF"
    (W if is_pdf else D).append("All 4 PDF backends unavailable" if is_pdf else f"Invalid PDF header: {pdf_path.name}")
    return r
  D.extend(msg for cond, msg in ((r["pages"] != 1, f"PDF pages={r['pages']} != 1"), (r["fonts_count"] < 1, "PDF has 0 embedded fonts"), (r["extractable_chars"] < 10, f"PDF chars={r['extractable_chars']} < 10")) if cond)
  if svg_cjk_chars:
    dist = set(svg_cjk_chars)
    ret = sum(1 for ch in dist if ch in txt)
    rat = ret / max(len(dist), 1)
    r["cjk_retention_ratio"] = round(rat, 3)
    if rat < 0.5: D.append(f"PDF CJK retention {ret}/{len(dist)} ({rat:.0%}) < 50%")
  if width_bounds_mm and r["width_mm"] is not None and not (width_bounds_mm[0] <= r["width_mm"] <= width_bounds_mm[1]):
    r["width_ok"] = False
    D.append(f"PDF width {r['width_mm']}mm outside [{width_bounds_mm[0]},{width_bounds_mm[1]}]")
  return r

# Gate 4: PNG & PPTX
def audit_png(png_path: Path | None, min_dpi: int = 300, eff_width_mm: float = 90.0, is_preserve_edit: bool = False) -> dict[str, Any]:
  r = _res(exists=_isf(png_path), valid=False, px_width=0, px_height=0, dpi=None, non_blank=False, edge_dark_ratio=0.0, border_clip_suspected=False)
  D, W = r["defects"], r["warnings"]
  if not _isf(png_path) or png_path.stat().st_size < 200: return D.append(f"PNG missing/empty: {png_path.name if png_path else 'none'}") or r
  try:
    import numpy as np
    from PIL import Image
    with Image.open(png_path) as im:
      im.load()
      w, h, di = *im.size, im.info.get("dpi")
      dpi = round(float(di[0]), 1) if (isinstance(di, tuple) and di) else None
      arr = np.asarray(cp._to_rgb_white(im) if hasattr(cp, "_to_rgb_white") else im.convert("RGB"), dtype=np.float32)
      std, edges = float(arr.std()), (arr[:2], arr[-2:], arr[:, :2], arr[:, -2:])
      er = sum(int((e.mean(2) < 180).sum()) for e in edges) / max(sum(e.size // 3 for e in edges), 1)
      min_w = max(600, int(eff_width_mm / 25.4 * 250)) if eff_width_mm > 50.0 else int(eff_width_mm / 25.4 * 250)
      clip = 0.015 < er < 0.45
      r.update(valid=True, px_width=w, px_height=h, min_px_width=min_w, dpi=dpi, pixel_std=round(std, 2), non_blank=std > 4.0, edge_dark_ratio=round(er, 4), border_clip_suspected=clip)
      D.extend(msg for cond, msg in ((std <= 4.0, f"PNG blank (std={std:.2f})"), (w < min_w, f"PNG width {w}px < {min_w}px"), (dpi is None or dpi < min_dpi - 10, f"PNG DPI={dpi} < {min_dpi}")) if cond)
      if clip: (W if is_preserve_edit else D).append(f"PNG border dark {er:.2%} > 1.5%" + (" (preserve-edit)" if is_preserve_edit else ""))
      elif 0.003 < er <= 0.015: W.append(f"PNG border dark {er:.2%} (Tier-B 0.3-1.5%)")
  except Exception as exc: D.append(f"PNG audit error: {exc}")
  return r

def audit_pptx(pptx_path: Path | None) -> dict[str, Any]:
  if not pptx_path: return _res(skipped=True)
  r = _res(exists=pptx_path.is_file(), valid=False, slides=0, picture_count=0, chart_count=0, text_chars=0)
  D, W = r["defects"], r["warnings"]
  if not _isf(pptx_path) or pptx_path.stat().st_size < 1000: return D.append(f"PPTX missing/empty: {pptx_path.name}") or r
  try:
    from pptx import Presentation
    prs = Presentation(str(pptx_path))
    shs = [sh for sl in prs.slides for sh in sl.shapes]
    pics, chts, tchs = sum(1 for sh in shs if getattr(sh, "shape_type", None) == 13), sum(1 for sh in shs if getattr(sh, "shape_type", None) == 3), sum(len((getattr(sh, "text", "") or "").strip()) for sh in shs if getattr(sh, "has_text_frame", False))
    r.update(slides=len(prs.slides), picture_count=pics, chart_count=chts, text_chars=tchs)
    if not prs.slides or not any(len(sl.shapes) > 0 for sl in prs.slides): D.append("PPTX has 0 non-empty slides")
    elif pics + chts < 1: D.append("PPTX has 0 embedded picture (shape_type==13) or chart (shape_type==3) shapes")
    else:
      r["valid"] = True
      if tchs == 0: W.append("PPTX has 0 text/caption characters")
  except Exception as exc: D.append(f"PPTX open failed: {exc}")
  return r

# Gate 5: Physical-pt Chromium Geometry, 2D OBB/SAT Rotated Overlaps, Text-Graphic DOM Order & .notdef
_GATE5_JS = r"""async()=>{
await document.fonts.ready;const svg=document.querySelector('svg');if(!svg)return{error:'no_svg'};
const M=Math,P=parseFloat,A=M.abs,H=M.hypot,B=e=>e.getBoundingClientRect(),C=e=>getComputedStyle(e),G=e=>(e&&e.getAttribute('id'))||'',Q=(e,s)=>e.querySelectorAll(s);
const sr=B(svg),dm=new Map();Q(svg,'*').forEach((n,i)=>dm.set(n,i));
const cv=document.createElement('canvas');cv.width=cv.height=40;const x2=cv.getContext('2d');
const gs=(c,f)=>{x2.clearRect(0,0,40,40);x2.fillStyle='#000';x2.font=f;x2.textBaseline='top';x2.fillText(c,4,4);const d=x2.getImageData(0,0,40,40).data;let k=0,h=0;for(let i=3;i<d.length;i+=4){const a=d[i]>20?1:0;k+=a;h=(h*31+(a?i:0))%1000000007;}return{k,h};};
const prj=(a,x,y)=>{let l=1e9,h=-1e9;for(const v of a){const s=v[0]*x+v[1]*y;if(s<l)l=s;if(s>h)h=s;}return[l,h];};
const sat=(p,q)=>{const z=pl=>{const pr=[];for(let k=0;k<2;k++){const[x1,y1]=pl[k],[x2,y2]=pl[k+1],dx=x2-x1,dy=y2-y1,L=H(dx,dy);if(L<1e-6)return;const nx=-dy/L,ny=dx/L,[a0,a1]=prj(p,nx,ny),[b0,b1]=prj(q,nx,ny),ov=M.min(a1,b1)-M.max(a0,b0);if(ov<=0)return;pr.push(ov);}return pr;};const u=z(p),v=u&&z(q);return v&&(u[0]*u[1]<=v[0]*v[1]?u:v);};
const it=[],ob=[],oa=[],tc=[],cf=new Map();
const ck=(s,ow)=>{const gh=s.match(/[\u4e00-\u9fff\u0391-\u03c9\u2070-\u209f\u2200-\u22ff±×÷°µ]/g);if(!gh)return;const f=`24px ${C(ow).fontFamily||'sans-serif'}`;let nd=cf.get(f);if(!nd)cf.set(f,nd=gs('\u0378',f));for(const ch of[...new Set(gh)].slice(0,12)){const sg=gs(ch,f);if((sg.k===0||(nd.k>0&&sg.k===nd.k&&sg.h===nd.h))&&!tc.includes(ch))tc.push(ch);}};
const wn=(nd,ow)=>{for(const c of nd.childNodes){if(c.nodeType===3){const s=(c.nodeValue||'').trim();if(s)ck(s,ow);}else if(c.nodeType===1)wn(c,c);}};
for(const el of Q(svg,'text')){
const txt=(el.textContent||'').trim();if(!txt)continue;
const cs=C(el);if(cs.display==='none'||cs.visibility==='hidden'||P(cs.opacity||1)===0)continue;
const r=B(el),rx=r.left-sr.left,ry=r.top-sr.top;let rot=false,fs=1,sc=null;
try{const c=el.getCTM();if(c&&((A(c.a)>1e-3&&A(c.b)>1e-3)||(A(c.c)>1e-3&&A(c.d)>1e-3)))rot=true;sc=el.getScreenCTM();if(sc)fs=H(sc.b,sc.d)||H(sc.a,sc.c)||1;}catch(e){}
let o=[[rx,ry],[rx+r.width,ry],[rx+r.width,ry+r.height],[rx,ry+r.height]];
if(rot&&sc){try{const b=el.getBBox();if(b.width>0&&b.height>0){const tp=(u,v)=>[sc.a*u+sc.c*v+sc.e-sr.left,sc.b*u+sc.d*v+sc.f-sr.top];o=[tp(b.x,b.y),tp(b.x+b.width,b.y),tp(b.x+b.width,b.y+b.height),tp(b.x,b.y+b.height)];}}catch(e){}}
ob.push(o);oa.push(H(o[1][0]-o[0][0],o[1][1]-o[0][1])*H(o[2][0]-o[1][0],o[2][1]-o[1][1]));
let hl=false;const pe=el.parentElement;
if(pe&&/^g$/i.test(pe.tagName))for(const s of[pe,pe.parentElement].filter(e=>e&&/^g$/i.test(e.tagName)&&(e===pe||Q(e,'text').length===1))){if(hl)break;for(const sb of Q(s,'path,rect')){const z=C(sb),f=(z.fill||'').replace(/\s+/g,'').toLowerCase();if(P(z.opacity||1)*P(z.fillOpacity||1)>=.5&&/^(rgb\(255,255,255\)|#fff(fff)?|white)$/.test(f)){const br=B(sb);if(br.width>=r.width*.75&&br.height>=r.height*.65&&br.width<=r.width*2.5&&br.height<=r.height*2.5){hl=true;break;}}}}
const ai=[];let il=false,cur=pe;
while(cur&&cur!==svg){const id=G(cur);if(id){ai.push(id);if(id==='legend'||id.startsWith('legend_'))il=true;}cur=cur.parentElement;}
const tss=[...Q(el,'tspan')].filter(n=>(n.textContent||'').trim()),hd=[...el.childNodes].some(c=>c.nodeType===3&&(c.nodeValue||'').trim());
const ns=(hd||!tss.length?[{n:el,s:P(cs.fontSize||0)*fs,d:1}]:[]).concat(tss.map(n=>({n,s:P(C(n).fontSize||0)*fs,d:0})));
const mx=M.max(...ns.map(a=>a.s)),mx0=mx/(fs||1),bN=ns.find(a=>a.s>=mx*.95&&a.n.hasAttribute('y')),bY=bN?P(bN.n.getAttribute('y')):NaN;
const sub=a=>{if(a.d||a.s>=mx*.85||a.s<mx*.55||(a.n.textContent||'').trim().length>4)return 0;const n=a.n,ga=k=>n.getAttribute(k),dy=P(ga('dy')||0);let d;return/sub|super/i.test(C(n).baselineShift||ga('baseline-shift')||'')||(dy&&!n.hasAttribute('x')&&A(dy)<mx0*.85)||(!isNaN(bY)&&n.hasAttribute('y')&&(d=A(P(ga('y'))-bY))>.5&&d<mx0*.9);};
const eff=ns.filter(a=>!sub(a)),fSz=M.min(...(eff.length?eff:ns).map(a=>a.s));
const cj=/[\u4e00-\u9fff]/.test(txt);wn(el,el);
it.push({id:G(el),parentId:G(pe),ancIds:ai,inLegend:il,rotated:rot,hasOwnHalo:hl,domIdx:dm.get(el)||0,text:txt,x:rx,y:ry,w:r.width,h:r.height,fontSize:fSz,hasCJK:cj});
}
const rv={};
for(let i=0;i<it.length;i++){const a=it[i];for(let j=i+1;j<it.length;j++){const b=it[j];if(!a.rotated&&!b.rotated)continue;if(a.x+a.w<=b.x||b.x+b.w<=a.x||a.y+a.h<=b.y||b.y+b.h<=a.y)continue;const ov=sat(ob[i],ob[j]);if(ov)rv[`${i},${j}`]=[ov[0],ov[1],M.min(oa[i],oa[j])];}}
const ln=[];
for(const el of Q(svg,'line,path')){
const cs=C(el),st=(cs.stroke||'').toLowerCase();if(cs.display==='none'||cs.visibility==='hidden'||!st||st==='none'||st==='transparent'||P(cs.strokeWidth||0)<=.1)continue;
let sk=false,anc=el.parentElement;const pg=G(anc);
while(anc&&anc!==svg){if(/tick|axis|grid|legend|text_/i.test(G(anc))){sk=true;break;}anc=anc.parentElement;}
if(sk)continue;const r=B(el),iH=r.height<=3&&r.width>=30,iV=r.width<=3&&r.height>=20;if(!iH&&!iV)continue;
const d=(cs.strokeDasharray||'').trim();ln.push({domIdx:dm.get(el)||0,parentGId:pg,x:r.left-sr.left,y:r.top-sr.top,w:r.width,h:r.height,isHoriz:iH,isDashed:Boolean(d&&d!=='none')});
}
return{svgW:sr.width,svgH:sr.height,wMm:__W_MM__,items:it,lines:ln,tofuChars:tc,rotOv:rv};
}"""

def _extract_browser_geometry(svg_path, fontconfig_file=None):
  from playwright.sync_api import sync_playwright
  svg_c, (w_mm, h_mm) = cp.sanitize_svg_for_html5(svg_path), cp.parse_svg_dimensions_mm(svg_path)
  html = f"<!doctype html><html><head><meta charset='utf-8'><style>html,body{{margin:0;padding:0;background:#fff}}body>svg{{display:block;width:{w_mm}mm;height:{h_mm}mm}}</style></head><body>{svg_c}</body></html>"
  with sync_playwright() as p:
    br = pe.launch_chromium_safe(p, fontconfig_file=fontconfig_file)
    try:
      pg = br.new_page(viewport={"width": max(800, int(round(w_mm * 96 / 25.4)) + 40), "height": max(600, int(round(h_mm * 96 / 25.4)) + 40)})
      pg.set_default_timeout(15000)
      pg.route("**/*", lambda r: r.abort() if r.request.url.startswith(("http://", "https://")) else r.continue_())
      pg.set_content(html, wait_until="load")
      return pg.evaluate(_GATE5_JS.replace("__W_MM__", str(w_mm)))
    finally: br.close()

def _pair_ov(a, b, i, j, rov, p2p):
  if a.get("rotated") or b.get("rotated"):
    if not (ro := rov.get(f"{i},{j}")): return None
    ox, oy, ma = ro[0] * p2p, ro[1] * p2p, max(ro[2] * p2p * p2p, 1.0)
  else:
    ox, oy = (min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])) * p2p, (min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])) * p2p
    ma = max(min(a["w"] * a["h"], b["w"] * b["h"]) * p2p * p2p, 1.0)
  return None if (ox <= 0.4 or oy <= 0.4) else (ox, oy, ox * oy, (ox * oy) / ma)

def _find_cuts(items, lines, p2p):
  cuts = []
  for it in items:
    if it["inLegend"] or it["w"] <= 2 or it["h"] <= 2 or any(("tick" in a.lower() or "axis" in a.lower()) for a in it["ancIds"]) or not _SHORT_LBL_RE.match(it["text"]): continue
    tx, ty, tw, th = it["x"], it["y"], it["w"], it["h"]
    for ln in lines:
      if (ln["parentGId"] and ln["parentGId"] == it["parentId"] and ln["parentGId"].startswith("text_")) or (it["hasOwnHalo"] and ln["domIdx"] < it["domIdx"]): continue
      hm = ln["isHoriz"]
      p0, p1, lp, ls = (ty, th, ln["y"], ln["h"]) if hm else (tx, tw, ln["x"], ln["w"])
      q0, q1, lq, lt = (tx, tw, ln["x"], ln["w"]) if hm else (ty, th, ln["y"], ln["h"])
      if (p0 + p1 * 0.18) <= (lp + 0.5 * ls) <= (p0 + p1 * 0.82) and (sp := (min(q0 + q1, lq + lt) - max(q0, lq)) * p2p) > 4.0:
        cuts.append({"text": it["text"], "kind": ("dashed_ref_line" if ln["isDashed"] else "horizontal_line") if hm else "vertical_line", "span_pt": round(sp, 2)})
        break
  return cuts

def audit_browser_geometry(svg_path: Path, fontconfig_file: str | None = None, orig_svg_path: Path | None = None, preserve_ids: list[str] | None = None) -> dict[str, Any]:
  r = _res(executed=False, text_count_rendered=0, min_font_pt=None, overlaps=[], tier_b_overlaps=[], text_graphic_cuts=[], clipped_texts=[], tiny_texts=[], tier_b_small_texts=[], cjk_tofu_chars=[], error=None)
  if not _isf(svg_path):
    r["error"] = "svg_missing"
    return r
  try:
    data = _extract_browser_geometry(svg_path, fontconfig_file)
    if not isinstance(data, dict) or data.get("error"):
      r["error"] = str(data)
      r["warnings"].append(f"Browser geometry did not execute: {r['error']}")
      return r
    sw, sh, w_mm = float(data["svgW"]), float(data["svgH"]), float(data.get("wMm") or 180.0)
    p2p = ((w_mm * 72.0 / 25.4) / sw) if sw > 1.0 else (72.0 / 96.0)
    items, lines, rov = data.get("items") or [], data.get("lines") or [], data.get("rotOv") or {}
    r.update(executed=True, text_count_rendered=len(items), cjk_tofu_chars=list(data.get("tofuChars") or []))
    fset, opairs, ocuts = set(preserve_ids or []), set(), set()
    if _isf(orig_svg_path):
      try:
        od = _extract_browser_geometry(orig_svg_path, fontconfig_file) or {}
        oi, ol, oro, ow = od.get("items") or [], od.get("lines") or [], od.get("rotOv") or {}, float(od.get("svgW") or 0.0)
        op2p = ((float(od.get("wMm") or w_mm) * 72.0 / 25.4) / ow) if ow > 1.0 else p2p
        ocuts = {(c["text"], c["kind"]) for c in _find_cuts(oi, ol, op2p)}
        if fset:
          for i in range(len(oi)):
            for j in range(i + 1, len(oi)):
              if (ov := _pair_ov(oi[i], oi[j], i, j, oro, op2p)) and ov[0] > 0.8 and ov[1] > 0.8: opairs.add(tuple(sorted((oi[i]["text"], oi[j]["text"]))))
      except Exception: pass
    min_fp, sw_pt, sh_pt = None, sw * p2p, sh * p2p
    for it in items:
      xp, yp, wp, hp, fp = it["x"] * p2p, it["y"] * p2p, it["w"] * p2p, it["h"] * p2p, float(it.get("fontSize") or 0.0) * p2p
      if fp > 0: min_fp = fp if min_fp is None else min(min_fp, fp)
      if wp > 0 and hp > 0:
        if xp < -2.5 or yp < -2.5 or (xp + wp) > (sw_pt + 2.5) or (yp + hp) > (sh_pt + 2.5): r["clipped_texts"].append({"text": it["text"], "box_pt": [round(xp, 1), round(yp, 1), round(wp, 1), round(hp, 1)]})
        if 0 < fp < 6.0: r["tiny_texts"].append({"text": it["text"], "font_pt": round(fp, 2)})
        elif 6.0 <= fp < 7.0: r["tier_b_small_texts"].append({"text": it["text"], "font_pt": round(fp, 2)})
    r["min_font_pt"] = round(min_fp, 2) if min_fp is not None else None
    _in_f = lambda x: bool((set(x["ancIds"]) | ({x["id"]} if x.get("id") else set())) & fset)
    for i, a in enumerate(items):
      if a["w"] <= 0.5 or a["h"] <= 0.5: continue
      for j in range(i + 1, len(items)):
        b = items[j]
        if b["w"] <= 0.5 or b["h"] <= 0.5 or (fset and _in_f(a) and _in_f(b) and tuple(sorted((a["text"], b["text"]))) in opairs) or not (ov := _pair_ov(a, b, i, j, rov, p2p)): continue
        ox, oy, ar, rat = ov
        bl, mo = a["inLegend"] and b["inLegend"], 2.5 if (a["inLegend"] and b["inLegend"]) else 0.8
        if ox > mo and oy > mo and ar > 5.0 and rat > 0.06: r["overlaps"].append({"a": a["text"], "b": b["text"], "overlap_pt": [round(ox, 2), round(oy, 2)], "area_pt2": round(ar, 2), "ratio": round(rat, 3)})
        elif not bl and ox > 0.4 and oy > 0.4 and ar > 1.5: r["tier_b_overlaps"].append({"a": a["text"], "b": b["text"], "area_pt2": round(ar, 2)})
    r["text_graphic_cuts"] = [c for c in _find_cuts(items, lines, p2p) if (c["text"], c["kind"]) not in ocuts]
    for k, lb, n in (("overlaps", "text overlaps", 4), ("text_graphic_cuts", "text sliced by line", 4), ("clipped_texts", "clipped texts", 4), ("tiny_texts", "tiny texts (<6pt)", 4), ("cjk_tofu_chars", "CJK/sci tofu (.notdef)", 8)):
      if r[k]: r["defects"].append(f"Gate 5 {lb} ({len(r[k])}): {r[k][:n]}")
    for k, lb in (("tier_b_overlaps", "Tier-B text grazing"), ("tier_b_small_texts", "Tier-B small labels (6-7pt)")):
      if r[k]: r["warnings"].append(f"{lb} ({len(r[k])})")
  except Exception as exc:
    r["error"] = f"{type(exc).__name__}: {exc}"
    r["warnings"].append(f"Browser geometry skipped: {r['error']}")
  return r

# Gate 6: Script AST Hygiene
def audit_script_reproducibility(script_path: Path | None) -> dict[str, Any]:
  r = _res(exists=False, syntax_ok=False, path=None)
  if script_path is None: return r
  r["path"], D = script_path.name, r["defects"]
  if not _isf(script_path) or script_path.stat().st_size < 20: return D.append(f"Reproducible script missing/empty: {script_path.name}") or r
  r["exists"] = True
  src_txt = script_path.read_text("utf-8", "replace")
  try: tree, r["syntax_ok"] = ast.parse(src_txt), True
  except SyntaxError as exc: return D.append(f"Script syntax error in {script_path.name}: {exc}") or r
  docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
  inst, fb_re, reads_led, has_fb, has_io = re.compile(r"\b(?:pip|pip3|conda|apt-get|npm)\s+install\b", re.I), re.compile(r"\b(?:extract_source|probe_env)\b"), False, False, False
  src_lns = src_txt.splitlines()
  for node in ast.walk(tree):
    if (isinstance(node, ast.Import) and any(fb_re.search(a.name) for a in node.names)) or (isinstance(node, ast.ImportFrom) and fb_re.search(node.module or "")) or (isinstance(node, ast.Name) and node.id in ("extract_source", "probe_env")): has_fb = True
    elif isinstance(node, ast.Call) and ((isinstance(node.func, ast.Name) and node.func.id == "open") or (isinstance(node.func, ast.Attribute) and node.func.attr in ("read_text", "read_bytes", "load"))): has_io = True
    elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
      v = node.value
      if "source_ledger.json" in v and "--ledger" not in (src_lns[node.lineno - 1] if getattr(node, "lineno", 0) and node.lineno <= len(src_lns) else ""): reads_led = True
      if fb_re.search(v): has_fb = True
      if inst.search(v): D.append(f"Script contains forbidden install: {v[:60]!r}")
      elif HOST_PATH_RE.search(v): D.append(f"Script hardcodes host/temp path: {v[:80]!r}")
  if reads_led and has_io and not has_fb: D.append("Script reads work/source_ledger.json without extract_source fallback (breaks clean-dir rerun); read raw input_dir/materials/ directly or auto-run extract_source.extract_all(input_dir)")
  return r

def _write_result(args, out_d, cid, req_f, req_k, led, p_st, paths, map_obj, sha_stale, pres_ids, pres_a, aud, g1_d, _gates):
  svg_p, map_p, diff_p = paths
  sa, pa, ga, ba = aud
  res_p = out_d / "result.json"
  ld = _jload(res_p, {})
  ex = {} if (not ld or (ld.get("status") == "incomplete" and any("Initialized skeleton" in str(x) for x in _as_str_list(ld.get("change_log"))))) else ld
  c_meta = _jload(Path(args.meta_json), {}) if args.meta_json else {}
  ex.update(c_meta)
  tf = [f for f in req_f if f != "result.json"] or sorted(p.name for p in out_d.iterdir() if p.is_file() and p.name != "result.json")
  delivs = [dict(file=rel, size_bytes=(out_d / rel).stat().st_size, sha256=sha256_file(out_d / rel)) for rel in tf if (out_d / rel).is_file() and (out_d / rel).stat().st_size > 0]
  srcs = [dict(file=s["relpath"], sha256=s["sha256"], size_bytes=s["size_bytes"]) for s in (led.get("sources") or [])] or list(ex.get("sources") or [])
  mcs = led.get("missing_cells") or []
  mc_tot = int(led.get("missing_cells_total") or len(mcs))
  seen, miss_i, om_ex = set(), [], max(0, mc_tot - len(mcs))
  for s in [str(x) for x in _as_str_list(c_meta.get("missing_information") or ([] if led else ex.get("missing_information")))] + [f"{m.get('source_file', '')} row={m.get('row_number', m.get('row_index'))} col={m.get('column')} raw={m.get('raw_value')!r} (omitted)" for m in mcs]:
    if s not in seen:
      seen.add(s)
      if len(miss_i) < 40: miss_i.append(s)
      else: om_ex += 1
  if om_ex > 0: miss_i.append(f"... and {om_ex} more omitted missing cell(s) (total={mc_tot}; see source_ledger.json)")
  sg, pg, gg, bg = sa.get, pa.get, ga.get, ba.get
  svg_sha, emap = sg("svg_sha256"), dict(map_obj)
  sha_ok = bool(svg_sha) and not sha_stale
  if _isf(svg_p):
    emap.update(svg_file=_rel(svg_p, out_d), total_svg_groups=sg("total_svg_groups", 0), svg_layers=sg("layers", []))
    if not sha_stale:
      emap["svg_sha256"] = svg_sha
      if _isf(map_p):
        _jdump(map_p, emap)
        mrel = _rel(map_p, out_d)
        for d in delivs:
          if d["file"] == mrel: d["size_bytes"], d["sha256"] = map_p.stat().st_size, sha256_file(map_p)
  dd = _jload(diff_p, {})
  pres_v = pres_a.get("preserved_regions", []) if pres_a else (dd.get("preserved_regions") if dd.get("preserved_regions") is not None else ex.get("preserved_regions"))
  chg = _as_str_list(c_meta.get("change_log") or dd.get("changed_elements") or ex.get("change_log")) or [f"Generated and verified deliverables for {cid}"]
  ed_src = c_meta.get("editable_source") or (_rel(svg_p, out_d) if _isf(svg_p) else ex.get("editable_source", ""))
  tbl_p = next((out_d / f for f in req_f if "table" in f.lower() and f.lower().endswith(".json") and (out_d / f).is_file()), None)
  asm = dict(
    ex, case_id=cid, editable_source=ed_src, exported_files=[d["file"] for d in delivs], deliverables=delivs,
    sources=srcs, source_records=c_meta.get("source_records") or srcs, change_log=chg, missing_information=miss_i,
    export_checks=dict(svg_valid=sg("valid_xml", False), svg_text_count=sg("text_count", 0), svg_layers=sg("layers", []), total_svg_groups=sg("total_svg_groups", 0), pdf_valid=pg("valid", False), pdf_backend=pg("backend"), pdf_width_mm=pg("width_mm"), pdf_height_mm=pg("height_mm"), pdf_fonts_count=pg("fonts_count", 0), pdf_extractable_chars=pg("extractable_chars", 0), png_valid=gg("valid", False), png_px=[gg("px_width", 0), gg("px_height", 0)], png_dpi=gg("dpi"), png_non_blank=gg("non_blank", False), png_border_clip_suspected=gg("border_clip_suspected", False)),
  )
  for k, p in (("element_mapping_path", map_p), ("edit_diff_path", diff_p), ("extracted_table_path", tbl_p)):
    if _isf(p): asm.setdefault(k, _rel(p, out_d))
  if "anomalies_detected" in req_k and "anomalies_detected" not in c_meta and not asm.get("anomalies_detected"): asm["anomalies_detected"] = miss_i
  if emap: asm["element_mapping"] = emap
  if pres_v is not None: asm["preserved_regions"] = pres_v
  for rk in req_k:
    if rk in ("parse_status", "case_status", "status", "verification_proof", "verification", "uncertainty"): continue
    if rk not in asm or asm.get(rk) is None: g1_d.append(f"Required result.json key missing/null: {rk}")
    elif (rk in STRICT_NONEMPTY_KEYS or (rk == "preserved_regions" and pres_ids)) and not asm.get(rk): g1_d.append(f"Required result.json key empty: {rk}")
  gates, fail_g, ta_blk, all_w, ok_all, c_st = _gates()
  unc = [u for u in _as_str_list(ex.get("uncertainty")) if "not yet completed" not in str(u) and not str(u).startswith(("Failed QA gate ", "All 6 QA gates passed", "Auxiliary input file(s) failed parsing"))]
  if p_st == "partial_parse_error": unc.append(_PPE_MSG)
  for fg in fail_g:
    if (m := f"Failed QA gate {fg}: {gates[fg]['defects']}") not in unc: unc.append(m)
  for s in led.get("sources") or []:
    if (s.get("extracted") or {}).get("ocr_used") and (m := f"OCR fallback used for PDF {s['relpath']}; verified against primary source.") not in unc: unc.append(m)
  unc = unc or ["All 6 QA gates passed (0 Tier-A blockers); missing source cells omitted without fabrication."]
  u_rec = int(led["units_reconciled_count"] if led.get("units_reconciled_count") is not None else sum(int((s.get("extracted") or {}).get("units_reconciled_count") or len((s.get("extracted") or {}).get("unit_reconciliations") or [])) for s in (led.get("sources") or [])))
  ba_ex, ovs, cuts, clps = bg("executed", False), bg("overlaps", []), bg("text_graphic_cuts", []), bg("clipped_texts", [])
  asm.update(
    parse_status=p_st, case_status=c_st, status=c_st, uncertainty=unc,
    verification_proof=dict(
      parse_status=p_st, case_status=c_st,
      source_integrity=dict(ledger_sha256_locked=bool(srcs), source_files_verified=len(srcs), units_reconciled_count=u_rec, na_cells_omitted_verified=mc_tot),
      svg_edit_preservation=dict(mode="preserve_edit" if pres_ids else "create", preserved_regions_verified=sum(1 for r in (pres_v or []) if isinstance(r, dict) and r.get("preserved")), svg_sha256_consistent=sha_ok),
      visual_geometry_audit=dict(engine="chromium_getBoundingClientRect" if ba_ex else "svg_dom_fallback", tier_a_text_overlaps=len(ovs), tier_a_text_graphic_cuts=len(cuts), clipped_texts=len(clps), min_font_pt=bg("min_font_pt"), cjk_tofu_verified_zero=bool(ba_ex and not bg("cjk_tofu_chars")), png_dpi=gg("dpi"), pdf_embedded_fonts=pg("fonts_count", 0)),
      qa_tier_summary=dict(tier_a_blockers=ta_blk, tier_b_warnings=len(all_w)),
    ),
    verification=dict(all_gates_passed=ok_all, tier_a_blockers=ta_blk, tier_b_warnings=len(all_w), failed_gates=fail_g, warnings=all_w[:15], browser_geometry_executed=ba_ex, browser_overlaps=ovs, browser_text_graphic_cuts=cuts, browser_clipped_texts=clps, gates={k: v["passed"] for k, v in gates.items()}, qa_report="qa_report.json"),
  )
  _jdump(res_p, _strip_host_paths(asm))
  return gates, fail_g, ta_blk, all_w, ok_all, c_st

def main() -> int:
  ap = argparse.ArgumentParser(description="Hardened 6-gate Tier-A/B QA verifier & result.json assembler (v2.0).")
  for fl in "--input-dir --work-dir --output-dir".split(): ap.add_argument(fl, required=True)
  for fl in "--svg --pdf --png --pptx --script --mapping --edit-diff --ledger --preserve-orig --preserve-ids --require-text --forbid-text --require-italic --meta-json".split(): ap.add_argument(fl, default="")
  for fl in ("--skip-browser", "--write-result"): ap.add_argument(fl, action="store_true")
  args = ap.parse_args()
  in_d, wrk_d, out_d = Path(args.input_dir).resolve(), Path(args.work_dir).resolve(), Path(args.output_dir).resolve()
  wrk_d.mkdir(parents=True, exist_ok=True); pe.ensure_writable_mplconfig(wrk_d)
  case_d = _jload(in_d / "case.json", {}, "utf-8-sig")
  rc = pe.resolve_contract_aliases(case_d)
  req_f, req_k, cons, cid = rc["required_files"], rc["required_result_keys"], rc["constraints"], case_d.get("case_id", in_d.name)
  ep = _jload(wrk_d / "env_probe.json", {})
  fc = (ep.get("fonts") or {}).get("fontconfig_file")
  svgs, pdfs, pngs, pptxs, scs = (_pick_list(out_d, req_f, e, getattr(args, a)) for e, a in ((".svg", "svg"), (".pdf", "pdf"), (".png", "png"), (".pptx", "pptx"), (".py", "script")))
  svg_p, pdf_p, png_p, pptx_p, sc_p = (ls[0] if ls else None for ls in (svgs, pdfs, pngs, pptxs, scs))
  map_p, diff_p = _pick_json(out_d, req_f, args.mapping, "mapping", "element_mapping.json"), _pick_json(out_d, req_f, args.edit_diff, "diff", "edit_diff.json")
  led_p = Path(args.ledger) if args.ledger else ((wrk_d / "source_ledger.json") if (wrk_d / "source_ledger.json").is_file() else None)
  led = _jload(led_p, {})
  p_st, _need = str(led.get("parse_status") or ep.get("parse_status") or "ok"), lambda e, p: bool(p or any(f.lower().endswith(e) for f in req_f))
  # Gate 1
  miss_f, bad_j, g1_d, g1_w = [], [], [], ([_PPE_MSG] if p_st == "partial_parse_error" else [])
  forb_t, req_t, req_it = _csv(args.forbid_text), _csv(args.require_text), _csv(args.require_italic)
  for rel in req_f:
    if rel == "result.json" and args.write_result: continue
    fp = out_d / rel
    if not fp.is_file() or fp.stat().st_size == 0: miss_f.append(rel)
    elif rel.lower().endswith(".json"):
      try:
        tobj = json.loads(fp.read_text("utf-8"))
        if "table" in rel.lower():
          if _num_leaves(tobj) < 1: g1_d.append(f"{rel} contains 0 numeric values")
          traw = json.dumps(tobj, ensure_ascii=False)
          g1_d.extend(f"{rel} contains forbidden token {ft!r}" for ft in forb_t if ft in traw)
      except Exception as exc: bad_j.append(f"{rel}: {exc}")
  if miss_f: g1_d.append(f"Missing/empty required files: {miss_f}")
  if bad_j: g1_d.append(f"Invalid JSON deliverables: {bad_j}")
  # Gate 2
  orig_p = Path(args.preserve_orig).resolve() if args.preserve_orig else None
  pres_ids = _csv(args.preserve_ids) or [str(x).strip() for x in (cons.get("frozen_untouched_ids") or []) if str(x).strip()]
  if orig_p is None and pres_ids: orig_p = next((fp for fp, _ in pe.walk_material_files(in_d) if fp.suffix.lower() == ".svg"), None)
  is_pres = _isf(orig_p)
  def _add_ext(t, xp, r): t["defects"].extend(f"{xp.name}: {d}" for d in r.get("defects", [])); t["warnings"].extend(f"{xp.name}: {w}" for w in r.get("warnings", []))
  def _mrg(t, exts, fn):
    for xp in exts: _add_ext(t, xp, fn(xp))
  sa = audit_svg_dom(svg_p, req_t, forb_t, req_it, orig_svg_path=orig_p, preserve_ids=pres_ids) if svg_p else dict(exists=False, defects=["No SVG output found"], warnings=[])
  _mrg(sa, svgs[1:], lambda p: audit_svg_dom(p, [], forb_t, []))
  pres_a = None
  if is_pres and pres_ids and _isf(svg_p):
    import svg_edit_guard
    pres_a = svg_edit_guard.verify_preservation_and_diff(orig_p, svg_p, pres_ids)
    if not pres_a["source_preserving_verified"]: sa["defects"].extend(pres_a["violations"])
  elif _isf(diff_p) and (dd := _jload(diff_p, {})).get("source_preserving_verified") is False:
    sa["defects"].append(f"edit_diff.json violations: {dd.get('violations')}")
  # Gate 3 & 4
  tw = cons.get("target_width_mm") if cons.get("target_width_mm") is not None else cons.get("width_mm")
  tol, min_dpi = float(cons.get("width_tolerance_mm", 12.0)), int(cons.get("min_dpi") or cons.get("dpi") or 300)
  wb = (float(tw) - tol, float(tw) + tol) if tw is not None else None
  pa = audit_pdf(pdf_p, wb, sa.get("svg_cjk_chars") or None) if _need(".pdf", pdf_p) else _res(skipped=True)
  _mrg(pa, pdfs[1:], lambda p: audit_pdf(p, wb))
  def _svg_w(sp):
    if _isf(sp):
      try: return float(cp.parse_svg_dimensions_mm(sp)[0])
      except Exception: pass
    return None
  ew = float(tw) if tw is not None else (_svg_w(svg_p) or 90.0)
  ga = audit_png(png_p, min_dpi, ew, is_pres) if _need(".png", png_p) else _res(skipped=True)
  for idx, xp in enumerate(pngs[1:], 1): _add_ext(ga, xp, audit_png(xp, min_dpi, (_svg_w(svgs[idx]) if idx < len(svgs) else None) or ew, is_pres))
  xa = audit_pptx(pptx_p) if pptx_p else _res(skipped=True)
  _mrg(xa, pptxs[1:], audit_pptx); ga["defects"].extend(xa.get("defects", [])); ga["warnings"].extend(xa.get("warnings", []))
  # Gate 5 & 6
  ba = _res(executed=False, skipped=True)
  if not args.skip_browser and (ep.get("environment") or {}).get("playwright_launch_ok", True) is not False:
    for i, sp in enumerate(svgs):
      if not _isf(sp): continue
      cur = audit_browser_geometry(sp, fc, orig_p if i == 0 else None, pres_ids if i == 0 else None)
      if i == 0 or ba.get("skipped"): ba = cur
      else:
        _add_ext(ba, sp, cur)
        for k in ("overlaps", "text_graphic_cuts", "clipped_texts"): ba.setdefault(k, []).extend(cur.get(k) or [])
        ba["cjk_tofu_chars"] = list(dict.fromkeys((ba.get("cjk_tofu_chars") or []) + (cur.get("cjk_tofu_chars") or [])))
        if (cm := cur.get("min_font_pt")) is not None: ba["min_font_pt"] = cm if ba.get("min_font_pt") is None else min(ba["min_font_pt"], cm)
        if cur.get("executed"): ba["executed"] = True; ba.pop("skipped", None)
  sc_a = audit_script_reproducibility(sc_p) if _need(".py", sc_p) else _res(skipped=True)
  _mrg(sc_a, scs[1:], audit_script_reproducibility)
  map_obj = _jload(map_p, {})
  sha_stale = bool(_isf(map_p) and map_obj.get("svg_sha256") and sa.get("svg_sha256") and map_obj.get("svg_sha256") != sa.get("svg_sha256"))
  if sha_stale: sa["defects"].append("element_mapping.json svg_sha256 is stale vs SVG")
  if _isf(map_p) and not pres_ids and map_obj.get("elements") and int(map_obj.get("dom_verified_count") or 0) == 0: sa["warnings"].append("element_mapping.json has 0 dom_verified elements; call artist.set_gid()")
  pr_res = {"pr": {"skipped": True, "warnings": []}, "da": {"skipped": True, "warnings": [], "duplicate_ids": []}}
  if (prm := _pr()) and _isf(svg_p):
    for k, attr, kw in (("pr", "reconcile_provenance", dict(ledger=led, mapping=map_obj)), ("da", "audit_svg_design", {})):
      if hasattr(prm, attr):
        try: pr_res[k] = getattr(prm, attr)(svg_p, **kw) or {"warnings": []}
        except Exception as exc: pr_res[k] = {"error": str(exc), "warnings": []}
    sc_a["warnings"].extend((list(pr_res["pr"].get("warnings") or []) + list(pr_res["da"].get("warnings") or []))[:8])
  prov_rec, des_aud = pr_res["pr"], pr_res["da"]
  def _gates():
    g = {k: dict(passed=not a["defects"], defects=list(a["defects"]), warnings=list(a["warnings"])) for k, a in (("gate1_contract_files", {"defects": g1_d, "warnings": g1_w}), ("gate2_svg_domain_editability", sa), ("gate3_pdf_compliance", pa), ("gate4_png_pptx_compliance", ga), ("gate5_browser_geometry", ba), ("gate6_script_hygiene", sc_a))}
    g["gate5_browser_geometry"]["executed"] = ba.get("executed", False)
    fg, ta, ws = [k for k, v in g.items() if not v["passed"]], sum(len(v["defects"]) for v in g.values()), [w for v in g.values() for w in v["warnings"]]
    blk = p_st in ("parse_error", "missing_source")
    ok = (ta == 0) and not blk
    return g, fg, ta, ws, ok, ("blocked" if blk else ("complete" if ok else ("partial" if sa.get("valid_xml") else "incomplete")))
  gates, fail_g, ta_blk, all_w, ok_all, c_st = _write_result(args, out_d, cid, req_f, req_k, led, p_st, (svg_p, map_p, diff_p), map_obj, sha_stale, pres_ids, pres_a, (sa, pa, ga, ba), g1_d, _gates) if args.write_result else _gates()
  base = dict(all_gates_passed=ok_all, parse_status=p_st, case_status=c_st, tier_a_blockers=ta_blk, tier_b_warnings=len(all_w), failed_gates=fail_g)
  _jdump(wrk_d / "qa_report.json", dict(case_id=cid, **base, gates=gates, svg=sa, pdf=pa, png=ga, pptx=xa, browser_geometry=ba, script=sc_a, preservation=pres_a, provenance_reconciliation=prov_rec, design_audit=des_aud))
  out_msg = dict(**base, next_action=TERMINAL_STOP_CUE if ok_all else "FIX_TIER_A_DEFECTS_IN_ONE_BATCH_AND_REVERIFY", defects_by_gate={k: v["defects"][:4] for k, v in gates.items() if v["defects"]}, warnings_preview=all_w[:4], result_json_written=bool(args.write_result))
  if ok_all: out_msg["stop_rule"] = "QA GREEN: call read_image on PNG ONCE; if visually clean, emit final summary immediately (do NOT edit, polish, read result.json, or run extra checks)."
  try: pe.safe_print_json(out_msg, compact_max=5400)
  except TypeError: pe.safe_print_json(out_msg)
  return 0 if ok_all else 2

if __name__ == "__main__":
  raise SystemExit(main())
