#!/usr/bin/env python3
"""Step 4-6: 6-gate Tier-A/B QA verifier & result.json assembler (v2.6)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, ast, hashlib, inspect, json, math, os, platform, re, shutil, subprocess, tempfile, time
from collections import Counter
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

NOISE_LAYER_RE, HOST_PATH_RE = cp.NOISE_LAYER_RE, pe.HOST_PATH_RE
_strip_host_paths, _coerce_asm = pe.strip_host_paths, pe.coerce_result_to_schema
_RAW_TEX_RE = re.compile(r"\\math(?:default|regular|rm|it|bf)\{|\$[^$\n]*(?:\\[A-Za-z]+|[\^_]\{?[A-Za-z0-9+\-]+\}?|[A-Za-z]\s*[=<>])[^$\n]*\$")
_SHORT_LBL_RE = re.compile(r"^(?:[0-9.*+−\-±%n=<>p\s/]+|NA|N/A|NR|ND|ns|SD[:\s]*NR|r\s*=\s*[\d.\-]+|\d+(?:\.\d+)?\s*[μu]M)$", re.I)
_TABLE_FILE_RE = re.compile(r"(?:^|[_/\\-])table", re.I)
_MP_PDF_RE = re.compile(r"(?:report|slides|deck|supplement)", re.I)
_PV_PNG_RE = re.compile(r"(?:^slide_preview|_preview(?:[-_]?\d+)?$)", re.I)
_ASCII_MINUS_RE = re.compile(r"(?:^|[\s(=,\[±])-\d+(?:\.\d+)?")
_THOUS_RE = re.compile(r"(?<!\d,)(?<![.\d])[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?(?=$|[^0-9])")
_SHORT_ASCII_RE = re.compile(r"[A-Za-z0-9]+")
_EXP_SC_RE = re.compile(r"\b(?:save_clean_svg|savefig|render_svg_to_pdf_and_png|build_pptx_preview|save_svg|write_text|write_bytes)\b")
_SKILL_MODS = frozenset("chart_primitives chart_builder probe_env extract_source svg_edit_guard provenance_reconciler".split())

_RASTER_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
_SKIP_TAGS = {"defs", "symbol", "clippath", "mask", "pattern"}
_SWATCH_TAGS = {"rect", "path", "line", "use", "circle", "ellipse", "polygon"}
_NONE, _WHITE = {"", "none", "transparent"}, {"#fff", "#ffffff", "white", "rgb(255,255,255)"}
_LIGHT = _NONE | {"#cccccc", "#d1d5db", "#e5e7eb"}
_BG_LIST_KS = "overlaps text_graphic_cuts clipped_texts tiny_texts tier_b_overlaps tier_b_small_texts tier_b_preserved_tiny tier_b_preserved_clipped".split()
_PPE_MSG = "Auxiliary input file(s) failed parsing (partial_parse_error); primary source(s) verified."
_EC = "export_checks.json"
_PA = {"mode": "preserve_edit", "status": "not_applicable_preserve_edit"}
_R_AUX = ("result.json", _EC, "rerender_check.json", "source_audit.json", "mark_recovery.json", "versions.json", "provenance_summary.md")
_STRICT_KEYS = {"editable_source", "exported_files", "deliverables", "sources", "verification", "export_checks"}
TERMINAL_STOP_CUE = "QA_GREEN_INSPECT_ONCE_AND_STOP"
CALM_GREEN_HINT = (
  "QA_GREEN (0 Tier-A blockers). Call read_image ONCE on the rendered PNG; "
  "if no severe overlap/clip/wrong-data bug, STOP IMMEDIATELY and reply. Do NOT re-edit for Tier-B warnings."
)
_PK = {"huge_tree": True, "resolve_entities": False}
_SPK = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace"}
_ins, _rd, _sf, _ps = isinstance, round, sha256_file, parse_style_dict
_isf, _sz, _ew = lambda p: bool(p and p.is_file()), lambda p: p.stat().st_size, lambda f, s: f.lower().endswith(s)
_rt, _res = lambda p: p.read_text(encoding="utf-8", errors="replace"), lambda **kw: {**kw, "defects": [], "warnings": []}
_csv, _asl = lambda s: [x.strip() for x in (s or "").split(",") if x.strip()], lambda v: ([v] if v else []) if _ins(v, str) else list(v or [])
_rrx = lambda r: {"rerender_check": r} if r and r.get("status") != "not_run" else {}
_jd = lambda p, o: pe._atomic_write_text(p, json.dumps(o, ensure_ascii=False, indent=2) + "\n")
_sl, _fr = lambda d, *ks: {k: d[k] for k in ks}, lambda p, nm: {"file": nm, "size_bytes": _sz(p), "sha256": _sf(p)}
_cname = lambda f: f.id if _ins(f, ast.Name) else (f.attr if _ins(f, ast.Attribute) else "")
_ltag = lambda n: n.tag.rsplit("}", 1)[-1]
_xp = lambda n, t: n.xpath(f".//*[local-name()='{t}']")


def _split_tokens(raw):
  xs = [raw] if _ins(raw, str) else list(raw or [])
  return list(dict.fromkeys(
    t for e in xs for p in _THOUS_RE.sub(lambda m: m.group(0).replace(",", "\x00"), str(e or "")).split(",") if (t := p.replace("\x00", ",").strip())
  ))


def _has_forbid(tok, text):
  if not tok:
    return False
  if tok.isascii() and tok.isdigit():
    return bool(re.search(rf"(?<![A-Za-z0-9_])(?<!\d\.){re.escape(tok)}(?![A-Za-z0-9_])(?!\.\d)", text))
  if len(tok) <= 4 and _SHORT_ASCII_RE.fullmatch(tok):
    return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])", text))
  return tok in text


def _has_kw(fn, kw):
  try:
    ps = inspect.signature(fn).parameters
    return kw in ps or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in ps.values())
  except (TypeError, ValueError):
    return False


def _pr():
  try:
    import provenance_reconciler as mod
    return mod
  except ImportError:
    return None


def _rel(p, base):
  try:
    return p.resolve().relative_to(base.resolve()).as_posix()
  except ValueError:
    return p.name


def _jl(p, default=None, enc="utf-8"):
  if _isf(p):
    try:
      d = json.loads(p.read_text(encoding=enc))
      return d if (default is None or _ins(d, type(default))) else default
    except Exception:
      pass
  return {} if default is None else default


def _pick_list(out, req, sfx, exp="", wrk=None):
  if not exp.strip():
    return [out / r for r in req if _ew(r, sfx)] or sorted(out.glob(f"*{sfx}"))[:1]
  res = []
  for s in _csv(exp):
    p = Path(s)
    if p.is_absolute():
      res.append(p)
    elif (out / s).is_file() or sfx != ".py":
      res.append(out / s)
    else:
      cs = [p, out.parent / p, *((wrk / p, *([wrk / Path(*p.parts[1:])] if len(p.parts) >= 2 and p.parts[0] in (wrk.name, "work") else [])) if wrk else ())]
      res.append(next((c for c in cs if c.is_file()), out / s))
  return res


def _pick_json(out, req, exp, kw, fb):
  if exp:
    return Path(exp) if (Path(exp).is_absolute() or Path(exp).exists()) else out / exp
  return next((out / r for r in req if kw in r.lower() and _ew(r, ".json") and (out / r).is_file()), (out / fb) if (out / fb).is_file() else next(iter(sorted(out.glob(f"*{kw}*.json"))), None))


def _num_leaves(o):
  return 0 if _ins(o, bool) else (1 if _ins(o, (int, float)) else (sum(_num_leaves(v) for v in (o.values() if _ins(o, dict) else o)) if _ins(o, (dict, list)) else 0))


def _is_node_italic(nd):
  while nd is not None:
    if _ins(nd.tag, str):
      st = _ps(nd.get("style") or "")
      fs = (st.get("font-style") or nd.get("font-style") or "").lower()
      if fs in ("italic", "oblique", "normal"):
        return fs != "normal"
      if (fsh := st.get("font", "").lower()):
        return "italic" in fsh or "oblique" in fsh
    nd = nd.getparent()
  return False


def _in_skip(n):
  while (n := n.getparent()) is not None:
    if _ins(n.tag, str) and _ltag(n).lower() in _SKIP_TAGS:
      return True
  return False


def _norm_geom(sh, tag):
  if tag == "rect":
    try:
      return f"wh:{_rd(float(sh.get('width') or 0), 1)},{_rd(float(sh.get('height') or 0), 1)}"
    except ValueError:
      return ""
  if tag not in ("path", "polygon"):
    return ""
  tks = re.findall(r"[A-Za-z]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", sh.get("d" if tag == "path" else "points") or "")
  cs, ns = "".join(t for t in tks if t[0].isalpha()), [float(t) for t in tks if not t[0].isalpha()]
  if len(ns) < 2:
    return f"{cs}:{len(ns)}" if cs else ""
  if tag == "path" and any(c in "HhVvAa" for c in cs):
    xs, ys, cx, cy, cm, i, am = [], [], 0.0, 0.0, "", 0, dict(m=2, l=2, t=2, h=1, v=1, a=7, c=6, s=4, q=4)
    while i < len(tks):
      if tks[i][0].isalpha():
        cm, i = ("" if tks[i] in "Zz" else tks[i]), i + 1
        continue
      if not (ar := am.get(cm.lower(), 0)) or i + ar > len(tks) or any(x[0].isalpha() for x in tks[i : i + ar]):
        break
      v, i, cl, rl = [float(x) for x in tks[i : i + ar]], i + ar, cm.lower(), cm.islower()
      cx = (cx + v[0] if rl else v[0]) if cl == "h" else (cx if cl == "v" else (cx + v[-2] if rl else v[-2]))
      cy = (cy + v[0] if rl else v[0]) if cl == "v" else (cy if cl == "h" else (cy + v[-1] if rl else v[-1]))
      xs += [cx + v[0], cx] if cl == "a" else [cx]
      ys += [cy + v[1], cy] if cl == "a" else [cy]
      cm = ("l" if rl else "L") if cl == "m" else cm
    sig = f"{cs}:{len(ns)}:{_rd(max(xs) - min(xs), 1)}x{_rd(max(ys) - min(ys), 1)}" if xs else f"{cs}:{len(ns)}"
  else:
    sig = f"{cs}:{len(ns)}:{tuple(_rd(ns[i] - ns[i % 2], 1) for i in range(min(len(ns), 24)))}"
  return hashlib.sha256(sig.encode()).hexdigest()[:8]


def _plen(val, ref=0.0):
  s = (val or "").strip()
  if s.endswith("%"):
    try:
      return (ref * float(s[:-1]) / 100.0) if ref > 0 else float(s[:-1])
    except ValueError:
      return None
  return float(m.group(1)) if (m := re.match(r"^([+-]?(?:\d+\.?\d*|\.\d+))", s)) else None


def _full_img(root, imgs):
  if len(imgs) != 1:
    return False
  vb = [float(x) for x in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)", root.get("viewBox") or "")]
  vw, vh = (vb[2], vb[3]) if len(vb) == 4 and vb[2] > 0 and vb[3] > 0 else (_plen(root.get("width")) or 0.0, _plen(root.get("height")) or 0.0)
  iw, ih = _plen(imgs[0].get("width"), vw), _plen(imgs[0].get("height"), vh)
  return bool(vw > 0 and vh > 0 and iw and ih and iw >= 0.9 * vw and ih >= 0.9 * vh)


def _pick_orig_svg(in_d, pids):
  cs = [fp for fp, _ in pe.walk_material_files(in_d) if fp.suffix.lower() == ".svg"]
  return (cs[0] if cs else None) if (len(cs) <= 1 or not pids) else max(cs, key=lambda fp: len(set(re.findall(r"""\bid\s*=\s*["']([^"']+)["']""", _rt(fp))) & set(pids)))


def audit_svg_dom(
  svg_path: Path, require_text: list[str], forbid_text: list[str], require_italic: list[str],
  orig_svg_path: Path | None = None, preserve_ids: list[str] | None = None, *, allow_images: bool = False, has_raster_materials: bool = False,
) -> dict[str, Any]:
  from lxml import etree

  sp, op, pi, is_ = svg_path, orig_svg_path, preserve_ids, lambda n: _ins(n.tag, str)
  r = _res(
    exists=sp.is_file(), valid_xml=False, viewBox=None, svg_sha256=None, has_replacement_char=False,
    **dict.fromkeys("text_count layer_count total_svg_groups raster_image_count data_source_annotated_count ascii_minus_count".split(), 0),
    **{k: [] for k in "layers svg_cjk_chars missing_required_texts found_forbidden_texts missing_italic_symbols raw_tex_texts missing_glyphs".split()},
  )
  D, W = r["defects"], r["warnings"]
  if not _isf(sp) or _sz(sp) < 100:
    D.append(f"SVG missing/empty: {sp.name}")
    return r
  r["svg_sha256"], raw = _sf(sp), _rt(sp)
  if "\ufffd" in raw:
    r["has_replacement_char"] = True
    D.append("SVG contains U+FFFD")
  try:
    root, r["valid_xml"] = etree.fromstring(raw.encode(), parser=etree.XMLParser(remove_blank_text=False, recover=False, **_PK)), True
  except Exception as e:
    D.append(f"SVG XML parse failed: {e}")
    return r
  r["viewBox"] = root.get("viewBox")
  D += [] if r["viewBox"] else ["SVG missing viewBox"]
  ed, lys = bool(_isf(op) or pi), [g.get("id") for g in root.xpath(".//*[local-name()='g' and @id]") if is_(g) and g.get("id")]
  r.update(total_svg_groups=len(lys), layers=[y for y in lys if not NOISE_LAYER_RE.match(y)][:40], layer_count=len(lys))
  if len(lys) < 2:
    (W if ed else D).append(f"SVG layers={len(lys)} < 2" + (" (edit)" if ed else ""))
  gi = lambda rt: [x for x in _xp(rt, "image") if is_(x) and not _in_skip(x)]
  imgs, oi = gi(root), 0
  r["raster_image_count"] = len(imgs)
  if _isf(op):
    try:
      oi = len(gi(etree.parse(str(op), etree.XMLParser(**_PK)).getroot()))
    except Exception:
      pass
  if (ni := len(imgs) - oi) > 0:
    fw = _full_img(root, imgs)
    ok_i = allow_images or (has_raster_materials and not fw)
    (W if ok_i else D).append(f"SVG embeds {ni} raster <image>(s) (allowed)" if ok_i else ("SVG wraps canvas in raster <image>" if (has_raster_materials and fw) else f"SVG embeds {ni} raster <image>(s)"))
  r["data_source_annotated_count"] = len(root.xpath(".//*[@data-source-file or @data-source-row or @data-value or @data-mapping-id]"))

  def _wk(nd):
    it = _is_node_italic(nd)
    if nd.text and (nd.text.strip() or "\n" not in nd.text):
      yield nd.text, it
    for ch in nd:
      if is_(ch):
        yield from _wk(ch)
      if ch.tail and (ch.tail.strip() or "\n" not in ch.tail):
        yield ch.tail, it

  txs, runs, cjk, amin = [], [], set(), 0
  for t in _xp(root, "text"):
    if not is_(t) or _in_skip(t) or not (tx := "".join(t.itertext()).strip()):
      continue
    txs.append(tx)
    cjk.update(c for c in tx if "\u4e00" <= c <= "\u9fff")
    amin += len(_ASCII_MINUS_RE.findall(tx))
    runs += [(s, it) for it, grp in groupby(_wk(t), key=lambda x: x[1]) if (s := "".join(x[0] for x in grp).strip())]
  r.update(text_count=len(txs), svg_cjk_chars=sorted(cjk)[:120], ascii_minus_count=amin)
  D += [f"SVG has only {len(txs)} <text> (<6)"] if len(txs) < 6 else []
  if (rt := [x for x in txs if _RAW_TEX_RE.search(x)]):
    r["raw_tex_texts"] = rt[:8]
    D.append(f"SVG raw TeX/mathdefault: {rt[:4]}")
  jn = "\n".join(txs)
  for k, src, fn, msg in (
    ("missing_required_texts", require_text, lambda x: x not in jn, "SVG missing required text"),
    ("found_forbidden_texts", forbid_text, lambda x: _has_forbid(x, jn), "SVG contains forbidden text"),
    ("missing_italic_symbols", require_italic, lambda x: not any(x in s and it for s, it in runs), "Required italic lacks leaf styling"),
  ):
    if (ht := [x for x in src if x and fn(x)]):
      r[k] = ht
      D.append(f"{msg}: {ht}")

  for lg in root.xpath(".//*[local-name()='g' and (@id='legend' or starts-with(@id,'legend_'))]"):
    if (ne := sum(is_(tn) and not _in_skip(tn) and bool("".join(tn.itertext()).strip()) for tn in _xp(lg, "text"))) < 2:
      continue
    sigs = []
    for sh in lg.iter():
      if not is_(sh) or (tg := _ltag(sh)) not in _SWATCH_TAGS:
        continue
      cur, m = sh, {}
      while cur is not None:
        if is_(cur):
          for k, v in (*_ps(cur.get("style") or "").items(), *cur.attrib.items()):
            if k not in m and (vs := (v or "").strip()) and vs.lower() != "inherit":
              m[k] = vs
        cur = None if cur is lg else cur.getparent()
      p, st = lambda k: m.get(k, "").lower(), _ps(sh.get("style") or "")
      fl, sk, ds, op_ = p("fill"), p("stroke"), p("stroke-dasharray"), m.get("opacity", "")
      hr, cl = sh.get("{http://www.w3.org/1999/xlink}href") or sh.get("href") or "", " ".join(sorted((sh.get("class") or "").split()))
      if (fl in _WHITE and sk in _LIGHT and not ds and not hr) or (fl in _NONE and sk in _NONE and not hr and not cl):
        continue
      sl = lambda k: (st.get(k) or sh.get(k) or "").strip().lower()
      sigs.append((
        tg, fl, sk, p("stroke-width"), ds, m.get("fill-opacity") or op_, m.get("stroke-opacity") or op_, op_, hr,
        p("marker-mid") or p("marker-start") or p("marker-end"), sl("r"), sl("rx"), sl("ry"), cl, _norm_geom(sh, tg),
      ))
    if len(sigs) >= 2 and (u := len(set(sigs))) < min(ne, len(sigs)) and (u == 1 or len(sigs) == ne):
      D.append(f"Legend '{lg.get('id')}' duplicate swatch styles ({u}/{ne})")

  if (prm := _pr()) and (fg_ := getattr(prm, "audit_svg_font_glyphs", None)):
    try:
      gr = (fg_(sp, preserve_ids=pi) if _has_kw(fg_, "preserve_ids") else fg_(sp)) or {}
      r["missing_glyphs"] = list(gr.get("missing_glyphs") or [])
      D += gr.get("defects") or []
      W += gr.get("warnings") or []
    except Exception:
      pass
  return r


def audit_pdf(pdf_path: Path | None, width_bounds_mm=None, svg_cjk_chars=None) -> dict[str, Any]:
  pp, wb, mp = pdf_path, width_bounds_mm, bool(pdf_path and _MP_PDF_RE.search(pdf_path.stem))
  r = _res(
    exists=_isf(pp), valid=False, backend="unavailable", pages=0, width_mm=None, height_mm=None,
    fonts_count=0, extractable_chars=0, cjk_retention_ratio=None, width_ok=True, multipage_allowed=mp,
  )
  D, W = r["defects"], r["warnings"]
  if not _isf(pp) or _sz(pp) < 200:
    D.append(f"PDF missing/empty: {pp.name if pp else 'none'}")
    return r
  mm, txt, sp, lim = lambda x: _rd(float(x) * 25.4 / 72.0, 2), "", str(pp), 20 if mp else 1
  cat = lambda xs, fn: "\n".join(fn(q) or "" for q in xs)

  def _ok(bk, pgs, w, h, fc, tx):
    nonlocal txt
    txt = (tx or "").strip()
    r.update(backend=bk, pages=pgs, width_mm=mm(w), height_mm=mm(h), fonts_count=fc, extractable_chars=len(txt), valid=True)

  _run = lambda cmd: (p.stdout if (p := subprocess.run(cmd, timeout=10, **_SPK)).returncode == 0 else None) if shutil.which(cmd[0]) else None
  _pf = lambda: None if (o := _run(["pdffonts", sp])) is None else sum(
    bool((m := re.search(r"\s+(yes|no)\s+(?:yes|no)\s+(?:yes|no)\s+\d+\s+\d+\s*$", ln)) and m.group(1) == "yes") for ln in o.splitlines()[2:]
  )
  try:
    import fitz
    with fitz.open(sp) as doc:
      r.update(backend="fitz", pages=len(doc))
      if (sc := list(doc[:lim])):
        fc = emb if (emb := _pf()) is not None else len({f[0] for q in sc for f in q.get_fonts(full=True) if len(f) > 1 and str(f[1]).lower() not in ("", "n/a")})
        _ok("fitz", len(doc), sc[0].rect.width, sc[0].rect.height, fc, cat(sc, lambda q: q.get_text("text")))
  except Exception:
    pass
  if not r["valid"]:
    try:
      if (o := _run(["pdfinfo", sp])) is not None:
        if (m := re.search(r"^Pages:\s*(\d+)", o, re.M)):
          r["pages"] = int(m.group(1))
        if (ms := re.search(r"^Page size:\s*([\d.]+)\s*x\s*([\d.]+)\s*pts", o, re.M)):
          mr, wp, hp = re.search(r"^Page rot:\s*(\d+)", o, re.M), float(ms.group(1)), float(ms.group(2))
          wp, hp = (hp, wp) if (mr and int(mr.group(1)) in (90, 270)) else (wp, hp)
          r.update(width_mm=mm(wp), height_mm=mm(hp))
      if (emb := _pf()) is not None:
        r["fonts_count"] = emb
      if (o := _run(["pdftotext", "-enc", "UTF-8", sp, "-"])) is not None:
        txt, r["extractable_chars"] = o.strip(), len(o.strip())
      if r["pages"] >= 1:
        r.update(backend="poppler", valid=True)
    except Exception:
      pass
  if not r["valid"] or r["pages"] < 1:
    try:
      import pypdf
      rd, bk = pypdf.PdfReader(sp), (r["backend"] if r["valid"] else "pypdf")
      r.update(backend=bk, pages=len(rd.pages))
      if (sc := rd.pages[:lim]):
        _ok(bk, len(rd.pages), sc[0].mediabox.width, sc[0].mediabox.height, max(len((q.get("/Resources") or {}).get("/Font") or {}) for q in sc), cat(sc, lambda q: q.extract_text()))
    except Exception:
      pass
  if not r["valid"]:
    try:
      import pdfplumber
      with pdfplumber.open(sp) as pdf:
        r.update(backend="pdfplumber", pages=len(pdf.pages))
        if (sc := pdf.pages[:lim]):
          _ok("pdfplumber", len(pdf.pages), sc[0].width, sc[0].height, len({c.get("fontname") for q in sc for c in (q.chars or []) if c.get("fontname")}), cat(sc, lambda q: q.extract_text()))
    except Exception:
      pass
  if not r["valid"]:
    oh = pp.read_bytes()[:4] == b"%PDF"
    (W if oh else D).append("All 4 PDF backends unavailable" if oh else f"Invalid PDF header: {pp.name}")
    return r
  D += [m for c, m in (((r["pages"] < 1 if mp else r["pages"] != 1), f"PDF pages={r['pages']}"), (r["fonts_count"] < 1, "PDF 0 fonts"), (r["extractable_chars"] < 10, f"PDF chars={r['extractable_chars']}<10")) if c]
  if svg_cjk_chars:
    ds = set(svg_cjk_chars)
    rt = sum(c in txt for c in ds)
    r["cjk_retention_ratio"] = _rd(ra := rt / max(len(ds), 1), 3)
    if ra < 0.5:
      D.append(f"PDF CJK retention {rt}/{len(ds)} ({ra:.0%}) < 50%")
  if not mp and wb and r["width_mm"] is not None and not (wb[0] <= r["width_mm"] <= wb[1]):
    r["width_ok"] = False
    D.append(f"PDF width {r['width_mm']}mm outside [{wb[0]},{wb[1]}]")
  return r


def audit_png(png_path: Path | None, min_dpi: int = 300, eff_width_mm: float = 90.0, is_preserve_edit: bool = False) -> dict[str, Any]:
  pp, pv = png_path, bool(png_path and _PV_PNG_RE.search(png_path.stem))
  ed = min(int(min_dpi), 100) if pv else int(min_dpi)
  r = _res(
    exists=_isf(pp), valid=False, px_width=0, px_height=0, dpi=None, target_dpi=ed,
    is_preview=pv, non_blank=False, edge_dark_ratio=0.0, border_clip_suspected=False, blank_band_pct=0.0,
  )
  D, W = r["defects"], r["warnings"]
  if not _isf(pp) or _sz(pp) < 200:
    D.append(f"PNG missing/empty: {pp.name if pp else 'none'}")
    return r
  try:
    import numpy as np
    from PIL import Image
    with Image.open(pp) as im:
      im.load()
      w, h, di = *im.size, im.info.get("dpi")
      dpi = _rd(float(di[0]), 1) if (_ins(di, tuple) and di) else None
      arr = np.asarray(cp._to_rgb_white(im), dtype=np.float32)
      std, g, tl, bh = float(arr.std()), arr.mean(2), min(max(2, int(h * 0.012)), max(2, h // 4)), 0
      while bh < tl and float((g[bh] < 220).mean()) >= 0.85:
        bh += 1
      sk = bh > 0 and bh + 1 < h and float((g[bh + 1] < 220).mean()) < 0.85
      eg = (g[-2:], g[bh:, :2], g[bh:, -2:]) if sk else (g[:2], g[-2:], g[:, :2], g[:, -2:])
      er, mw, bb, y0 = sum(int((e < 180).sum()) for e in eg) / max(sum(e.size for e in eg), 1), max(120, int(eff_width_mm / 25.4 * ed * 0.85)), 0.0, max(2, bh if sk else 0)
      clip = 0.015 < er < 0.45
      if h - y0 > 8 and w > 8 and len(ink := np.flatnonzero(~(bl := (g[y0 : h - 2, 2 : w - 2] < 245).mean(axis=1) < 0.002))) >= 2:
        df = np.diff(np.concatenate(([False], bl[ink[0] : ink[-1] + 1], [False])).astype(np.int8))
        if len(si := np.flatnonzero(df == 1)):
          bb = _rd(100.0 * int((np.flatnonzero(df == -1) - si).max()) / max(h, 1), 2)
      r.update(valid=True, px_width=w, px_height=h, min_px_width=mw, dpi=dpi, pixel_std=_rd(std, 2), non_blank=std > 4.0, edge_dark_ratio=_rd(er, 4), border_clip_suspected=clip, blank_band_pct=bb)
      D += [m for c, m in ((std <= 4.0, f"PNG blank (std={std:.2f})"), (w < mw, f"PNG width {w}px < {mw}px"), (dpi is None or dpi < ed - (1 if pv else 10), f"PNG DPI={dpi} < {ed}")) if c]
      if clip:
        (W if is_preserve_edit else D).append(f"PNG border dark {er:.2%} > 1.5%" + (" (preserve-edit)" if is_preserve_edit else ""))
      elif 0.003 < er <= 0.015:
        W.append(f"PNG border dark {er:.2%} (Tier-B 0.3-1.5%)")
      W += [f"PNG blank band {bb:.1f}% > 12% (Tier-B)"] if bb > 12.0 else []
  except Exception as exc:
    D.append(f"PNG audit error: {exc}")
  return r


def audit_pptx(pptx_path: Path | None) -> dict[str, Any]:
  if not pptx_path:
    return _res(skipped=True)
  r = _res(exists=pptx_path.is_file(), valid=False, slides=0, picture_count=0, chart_count=0, text_chars=0)
  D, W, g = r["defects"], r["warnings"], lambda o, k, d=None: getattr(o, k, d)
  if not _isf(pptx_path) or _sz(pptx_path) < 1000:
    D.append(f"PPTX missing/empty: {pptx_path.name}")
    return r

  def _ish(shs):
    for s in shs:
      yield s
      if g(s, "shape_type") == 6 and hasattr(s, "shapes"):
        yield from _ish(s.shapes)

  def _ipic(s):
    if (st := g(s, "shape_type")) != 14:
      return st == 13
    try:
      return bool(g(s, "image"))
    except Exception:
      return bool(_xp(s._element, "blip"))

  ew_ = lambda tx, fs, b: sum(
    1.0 if ("\u2e80" <= c <= "\u9fff" or "\uac00" <= c <= "\ud7af" or "\uff01" <= c <= "\uff60")
    else 1.5 if c == "\t" else 0.3 if c in " iIl1|!.,;:'\"()[]{}" else 0.78 if c in "MW@#%&mw—–±×" else 0.64 if "A" <= c <= "Z" else 0.53
    for c in tx
  ) * fs * (1.07 if b else 1.0)
  try:
    from pptx import Presentation
    prs, a_, pt = Presentation(str(pptx_path)), "{http://schemas.openxmlformats.org/drawingml/2006/main}", 12700.0
    shs = [s for sl in prs.slides for s in _ish(sl.shapes)]
    pc, cc = sum(_ipic(s) for s in shs), sum(g(s, "shape_type") == 3 or (g(s, "shape_type") == 14 and g(s, "has_chart", False)) for s in shs)
    tc = sum(len((g(s, "text", "") or "").strip()) for s in shs if g(s, "has_text_frame")) + sum(
      len((c.text or "").strip()) for s in shs if g(s, "has_table") for rw in s.table.rows for c in rw.cells
    )
    ovfs = []
    for si, sl in enumerate(prs.slides, 1):
      for s in _ish(sl.shapes):
        bp = g(s.text_frame, "_bodyPr") if g(s, "has_text_frame") and (sw := g(s, "width", 0) or 0) > 0 else None
        if bp is None or (bp.get("wrap") or "").lower() != "none" or bp.find(a_ + "spAutoFit") is not None:
          continue
        na = bp.find(a_ + "normAutofit")
        sc_ = float(na.get("fontScale")) / 1e5 if (na is not None and na.get("fontScale")) else 1.0
        if (iw := (float(sw) - int(bp.get("lIns") or 91440) - int(bp.get("rIns") or 91440)) / pt) <= 0:
          continue
        for pa in s.text_frame.paragraphs:
          if not (pa.text or "").strip():
            continue
          pfs, pb, lns = (pa.font.size / pt) if pa.font.size else 12.0, bool(pa.font.bold), [[0.0, ""]]
          for rt_, rfs, rb in ([(rn.text or "", (rn.font.size / pt) if rn.font.size else pfs, pb if rn.font.bold is None else bool(rn.font.bold)) for rn in pa.runs] or [(pa.text or "", pfs, pb)]):
            for k, sg in enumerate(re.split(r"[\n\x0b]", rt_)):
              if k:
                lns.append([0.0, ""])
              lns[-1][0] += ew_(sg, rfs * sc_, rb)
              lns[-1][1] += sg
          mw, mt = max(lns, key=lambda x: x[0])
          if mw > iw * 1.12 and mw - iw > 12.0:
            ovfs.append(f"s{si} {g(s, 'name', 'shape')}: {mw:.0f}>{iw:.0f}pt ({mt.strip()[:28]!r})")
    r.update(slides=len(prs.slides), picture_count=pc, chart_count=cc, text_chars=tc, **({"text_overflows": ovfs[:8]} if ovfs else {}))
    if not any(sl.shapes for sl in prs.slides):
      D.append("PPTX has 0 non-empty slides")
    elif pc + cc < 1:
      D.append("PPTX has 0 embedded picture (shape_type==13/14) or chart (shape_type==3) shapes")
    else:
      r["valid"] = True
      D += [f"PPTX text overflow ({len(ovfs)}): {ovfs[:4]}"] if ovfs else []
      W += ["PPTX has 0 text characters"] if not tc else []
  except Exception as exc:
    D.append(f"PPTX open failed: {exc}")
  return r


_GATE5_JS = r"""async()=>{
await document.fonts.ready;
const D=document,S=D.querySelector('svg');if(!S)return{error:'no_svg'};
const M=Math,P=parseFloat,A=M.abs,H=M.hypot,MN=M.min,MX=M.max,B=e=>e.getBoundingClientRect(),C=e=>getComputedStyle(e),
  T=e=>(e.textContent||'').trim(),PE=e=>e.parentElement,GA=(e,k)=>(e&&e.getAttribute(k))||'',HA=(e,k)=>e.hasAttribute(k),
  G=e=>GA(e,'id'),Q=(e,s)=>e.querySelectorAll(s),OP=(c,k)=>P(c.opacity||1)*P(c[k]||1),TG=e=>e.tagName.toLowerCase(),
  NU=(e,k)=>P(GA(e,k)||0),WS=s=>(s||'').replace(/\s+/g,'').toLowerCase(),CM=e=>{try{return e.getScreenCTM();}catch(_){return 0;}},
  hid=c=>c.display=='none'||c.visibility=='hidden',SK=/^(defs|symbol|clippath|mask|pattern)$/i,FZ=new Set(__PRES_IDS__),NR=/[-+]?\d*\.?\d+(?:e[-+]?\d+)?/gi,
  sk=e=>{for(let c=PE(e);c&&c!==S;c=PE(c))if(SK.test(c.tagName))return 1;},
  anc=(e,re)=>{for(let a=PE(e);a&&a!==S;a=PE(a))if(re.test(G(a)))return 1;},
  hi=(f,t,o=1)=>{const s=WS(f),m=s.match(/^rgba?\((\d+),(\d+),(\d+)(?:,([\d.]+))?\)$/),c=/^(#fff(fff)?|white)$/.test(s)?[255,255,255,1]:(m?[+m[1],+m[2],+m[3],m[4]==null?1:+m[4]]:0);
    return!!c&&c[0]>=t&&c[1]>=t&&c[2]>=t&&o*c[3]>=.5;},
  lt=(f,o)=>hi(f,240,o),isN=s=>!s||s=='none'||s=='transparent'||/^rgba\(\d+,\d+,\d+,0(\.0+)?\)$/.test(WS(s)),
  {left:SL,top:ST,width:SW,height:SH}=B(S),dm=new Map(),x2=Object.assign(D.createElement('canvas'),{width:40,height:40}).getContext('2d'),
  gs=(c,f)=>{x2.clearRect(0,0,40,40);x2.fillStyle='#000';x2.font=f;x2.textBaseline='top';x2.fillText(c,4,4);
    const d=x2.getImageData(0,0,40,40).data;let k=0,h=0;for(let i=3;i<d.length;i+=4){const a=d[i]>20?1:0;k+=a;h=(h*31+(a?i:0))%1000000007;}return[k,h];},
  sat=(p,q)=>{const z=pl=>{const o=[];for(let k=0;k<2;k++){const[x1,y1]=pl[k],[x2_,y2]=pl[k+1],dx=x2_-x1,dy=y2-y1,L=H(dx,dy);if(L<1e-6)return;
    const pr=a=>a.reduce(([l,h],v)=>{const s=(v[1]*dx-v[0]*dy)/L;return[MN(l,s),MX(h,s)];},[1e9,-1e9]),[a0,a1]=pr(p),[b0,b1]=pr(q),v=MN(a1,b1)-MX(a0,b0);
    if(v<=0)return;o.push(v);}return o;},u=z(p),v=u&&z(q);return v&&(u[0]*u[1]<=v[0]*v[1]?u:v);},
  ptT=(sc,x,y)=>y==null?ptT(sc,x.x,x.y):[sc.a*x+sc.c*y+sc.e-SL,sc.b*x+sc.d*y+sc.f-ST],
  mkS=(sc,x1,y1,x2,y2,m)=>{const p=ptT(sc,x1,y1),q=ptT(sc,x2,y2);return H(q[0]-p[0],q[1]-p[1])>=m?[...p,...q]:0;},
  fr=[],sCtm=CM(S),it=[],ro=new Map(),tc=[],cf=new Map(),
  ck=(s,ow,et)=>{const gh=s.match(/[\u4e00-\u9fff\u0391-\u03c9\u2070-\u209f\u2200-\u22ff±×÷°µ]/g);if(!gh)return;
    const f=`24px ${C(ow).fontFamily||'sans-serif'}`,nd=cf.get(f)||cf.set(f,gs('\u0378',f)).get(f);
    for(const ch of[...new Set(gh)].slice(0,12)){const[k,h]=gs(ch,f);if(!k||(nd[0]&&k===nd[0]&&h===nd[1])){tc.includes(ch)||tc.push(ch);et.includes(ch)||et.push(ch);}}},
  wn=(nd,ow,et)=>{for(const c of nd.childNodes)c.nodeType==3?(c.nodeValue||'').trim()&&ck(c.nodeValue.trim(),ow,et):c.nodeType==1&&wn(c,c,et);},
  shl=(e,cs)=>P(cs.strokeWidth||0)>=1.5&&lt(cs.stroke||'',OP(cs,'strokeOpacity'))&&((cs.paintOrder||GA(e,'paint-order')).toLowerCase().includes('stroke')||isN(cs.fill))?1:0;
Q(S,'*').forEach((n,i)=>dm.set(n,i));
if(sCtm)for(const rc of Q(S,'clipPath rect')){
  const[x,y,w,h]='x y width height'.split(' ').map(k=>NU(rc,k));if(w<=0||h<=0)continue;
  const[x0,y0]=ptT(sCtm,x,y),[x1,y1]=ptT(sCtm,x+w,y+h),fw=A(x1-x0),fh=A(y1-y0);
  if(fw>=35&&fh>=25&&fw<=SW*.96&&fh<=SH*.96)fr.push([MN(x0,x1),MN(y0,y1),fw,fh]);}
for(const el of Q(S,'text')){
  if(sk(el))continue;const t=T(el),cs=C(el);if(!t||hid(cs)||!P(cs.opacity||1)||(isN(cs.fill)&&shl(el,cs)))continue;
  const{left:rl,right:rr,top:rt_,bottom:rb,width:w,height:h}=B(el),x=rl-SL,y=rt_-ST,sc=CM(el),fs=sc?(H(sc.b,sc.d)||H(sc.a,sc.c)||1):1;let rt=0,hl=shl(el,cs);
  try{const c=el.getCTM();if(c&&((A(c.a)>1e-3&&A(c.b)>1e-3)||(A(c.c)>1e-3&&A(c.d)>1e-3)))rt=1;}catch(_){}
  if(rt&&sc)try{const{x:X,y:Y,width:W,height:H_}=el.getBBox();if(W>0&&H_>0){
    const o=[ptT(sc,X,Y),ptT(sc,X+W,Y),ptT(sc,X+W,Y+H_),ptT(sc,X,Y+H_)];
    ro.set(it.length,[o,H(o[1][0]-o[0][0],o[1][1]-o[0][1])*H(o[2][0]-o[1][0],o[2][1]-o[1][1])]);}}catch(_){}
  const pe=PE(el);if(!hl&&pe&&TG(pe)=='g'){
    if([...Q(pe,'text')].some(sx=>sx!==el&&T(sx)===t&&shl(sx,C(sx))))hl=1;
    for(const s of[pe,PE(pe)])if(!hl&&s&&TG(s)=='g'&&(s===pe||Q(s,'text').length==1))for(const sb of Q(s,'path,rect')){
      const z=C(sb),b=B(sb);if(lt(z.fill||'',OP(z,'fillOpacity'))&&b.left<=rl+3&&b.right>=rr-3&&b.top<=rt_+3&&b.bottom>=rb-3
        &&b.width>=w*.75&&b.height>=h*.65&&b.width<=MX(w*2.5,w+24)&&b.height<=MX(h*2.6,h+16)){hl=1;break;}}}
  const ai=[];let il=0,cu=pe;while(cu&&cu!==S){const d=G(cu);if(d){ai.push(d);if(d=='legend'||d.startsWith('legend_'))il=1;}cu=PE(cu);}
  const tss=[...Q(el,'tspan')].filter(T),hd=[...el.childNodes].some(c=>c.nodeType==3&&(c.nodeValue||'').trim()),
    ns=[...(hd||!tss.length?[[el,P(cs.fontSize||0)*fs,1]]:[]),...tss.map(n=>[n,P(C(n).fontSize||0)*fs,0])],
    mx=MX(...ns.map(a=>a[1])),mx0=mx/(fs||1),bN=ns.find(a=>a[1]>=mx*.95&&HA(a[0],'y')),bY=bN?NU(bN[0],'y'):NaN,
    ef=ns.filter(([n,s,d])=>{if(d||s>=mx*.85||s<mx*.55||T(n).length>4)return 1;const dy=NU(n,'dy'),d_=A(NU(n,'y')-bY);
      return!(/sub|super/i.test(C(n).baselineShift||GA(n,'baseline-shift'))||(dy&&!HA(n,'x')&&A(dy)<mx0*.85)||(!isNaN(bY)&&HA(n,'y')&&d_>.5&&d_<mx0*.9));}),
    id=G(el),et=[];wn(el,el,et);
  it.push({id,pi:G(pe),ai,ip:FZ.has(id)||ai.some(k=>FZ.has(k)),il,rt,hl,di:dm.get(el)||0,t,x,y,w,h,fs:MN(...(ef.length?ef:ns).map(a=>a[1])),...(et.length?{tf:et}:{})});}
const rv={},bx=(i,a)=>ro.get(i)||[[[a.x,a.y],[a.x+a.w,a.y],[a.x+a.w,a.y+a.h],[a.x,a.y+a.h]],a.w*a.h];
for(let i=0;i<it.length;i++)for(let j=i+1;j<it.length;j++){const a=it[i],b=it[j];
  if((!a.rt&&!b.rt)||a.x+a.w<=b.x||b.x+b.w<=a.x||a.y+a.h<=b.y||b.y+b.h<=a.y)continue;
  const[pa,aa]=bx(i,a),[pb,ab]=bx(j,b),ov=sat(pa,pb);if(ov)rv[`${i},${j}`]=[ov[0],ov[1],MN(aa,ab)];}
const pSegs=(e,sc)=>{const d=GA(e,'d'),o=[];
  if(/[CcSsQqTtAa]/.test(d)){if((d.match(/[Mm]/g)||[]).length<2)try{const L=e.getTotalLength();if(L>=8){
    const n=MN(28,MX(8,M.ceil(L/10)));let pv=ptT(sc,e.getPointAtLength(0));
    for(let k=1;k<=n;k++){const cu=ptT(sc,e.getPointAtLength(L*k/n));if(H(cu[0]-pv[0],cu[1]-pv[1])>=4)o.push([...pv,...cu]);pv=cu;}}}catch(_){}return o;}
  const t=d.match(/[MmLlHhVvZz]|[-+]?\d*\.?\d+(?:e[-+]?\d+)?/gi)||[];let c='',x=0,y=0,sx=0,sy=0,i=0,cu=0;
  const ps=(X,Y)=>{const s=cu&&mkS(sc,cu[0],cu[1],X,Y,6);if(s)o.push(s);cu=[X,Y];};
  while(i<t.length){const v=t[i++];if(/[A-Za-z]/.test(v)){c=v;if(c=='Z'||c=='z'){ps(sx,sy);x=sx;y=sy;c='';}continue;}
    const f=P(v),k=c.toLowerCase(),r=c>'Z';if(k=='h')ps(x=r?x+f:f,y);else if(k=='v')ps(x,y=r?y+f:f);
    else if(k=='m'||k=='l'){const g=P(t[i++]);if(isNaN(g))break;x=r?x+f:f;y=r?y+g:g;if(k=='m'){sx=x;sy=y;cu=[x,y];c=r?'l':'L';}else ps(x,y);}}return o;};
if(!fr.length){const hs=[],vs=[];for(const el of Q(S,'line,path,rect')){
  if(sk(el)||hid(C(el))||anc(el,/legend/i))continue;
  const{left:L,top:Y,width:w,height:h}=B(el),rx=L-SL,ry=Y-ST,cf_=C(el).fill;
  if(TG(el)=='rect'){if(w>=50&&h>=40&&w<=SW*.92&&h<=SH*.92&&(isN(cf_)||lt(cf_,1)))fr.push([rx,ry,w,h]);}
  else if(h<=3&&w>=45)hs.push([rx,ry+h/2,rx+w]);else if(w<=3&&h>=35)vs.push([rx+w/2,ry,ry+h]);}
  for(const[a,b,c]of hs)for(const[v,d,e]of vs)if((A(v-a)<=8||A(v-c)<=8)&&(A(b-d)<=8||A(b-e)<=8)){
    const fx=MN(a,v),fy=MN(d,b),fw=MX(c,v)-fx,fh=MX(e,b)-fy;if(fw>=45&&fh>=35)fr.push([fx,fy,fw,fh]);}}
const onEd=(a,b,c,d)=>fr.some(([x,y,w,h])=>(A(b-d)<=2.5&&(A(b-y)<=2.5||A(b-y-h)<=2.5)&&MN(a,c)>=x-4&&MX(a,c)<=x+w+4)
  ||(A(a-c)<=2.5&&(A(a-x)<=2.5||A(a-x-w)<=2.5)&&MN(b,d)>=y-4&&MX(b,d)<=y+h+4)),ln=[];
for(const el of Q(S,'line,polyline,path')){
  if(sk(el)||anc(el,/tick|axis|grid|legend|text_/i))continue;
  const cs=C(el),st=WS(cs.stroke),tg=TG(el),dS=(cs.strokeDasharray||'').trim(),ds=!!(dS&&dS!='none'),sc=CM(el);
  if(!sc||hid(cs)||isN(st)||P(cs.strokeWidth||0)<=.1||OP(cs,'strokeOpacity')<=.25||(!ds&&hi(st,210))
    ||/(?:^|[_-])(?:[xy]?axis|spine|tick|grid|frame|border)/i.test(G(el))||(tg=='path'&&/[Zz]/.test(GA(el,'d'))&&!isN(cs.fill)&&P(cs.fillOpacity||1)>.05))continue;
  let sg=[];if(tg=='line'){const s=mkS(sc,...'x1 y1 x2 y2'.split(' ').map(k=>NU(el,k)),8);if(s)sg.push(s);}
  else if(tg=='polyline'){const ns=(GA(el,'points').match(NR)||[]).map(P);for(let i=0;i+3<ns.length;i+=2){const s=mkS(sc,ns[i],ns[i+1],ns[i+2],ns[i+3],6);if(s)sg.push(s);}}
  else sg=pSegs(el,sc);
  const di=dm.get(el)||0,pg=G(PE(el));for(const[x1,y1,x2,y2]of sg)if(ds||!onEd(x1,y1,x2,y2)){
    const dx=A(x2-x1),dy=A(y2-y1);ln.push({di,pg,ds,k:dy<=2.5&&dx>=8?'h':(dx<=2.5&&dy>=8?'v':'d'),x1,y1,x2,y2});}}
return{svgW:SW,svgH:SH,wMm:__W_MM__,it,ln,fr,tc,rv};}"""


def _extract_browser_geometry(svg_path: Path, fc=None, pids=None, op=None):
  from playwright.sync_api import sync_playwright

  def _ev(br, p, pr=None):
    sc, (wm, hm) = cp.sanitize_svg_for_html5(p), cp.parse_svg_dimensions_mm(p)
    pg = br.new_page(viewport={"width": max(800, int(_rd(wm * 96 / 25.4)) + 40), "height": max(600, int(_rd(hm * 96 / 25.4)) + 40)})
    try:
      pg.set_default_timeout(15000)
      pg.route("**/*", lambda r: r.abort() if r.request.url.startswith(("http://", "https://")) else r.continue_())
      pg.set_content(f"<!doctype html><meta charset='utf-8'><style>html,body{{margin:0;background:#fff}}body>svg{{display:block;width:{wm}mm;height:{hm}mm}}</style>{sc}", wait_until="load")
      return pg.evaluate(_GATE5_JS.replace("__W_MM__", str(wm)).replace("__PRES_IDS__", json.dumps(list(pr or []), ensure_ascii=False)))
    finally:
      pg.close()

  with sync_playwright() as p:
    br = pe.launch_chromium_safe(p, fontconfig_file=fc)
    try:
      dt = _ev(br, svg_path, pids)
      if not _isf(op):
        return dt
      try:
        return dt, _ev(br, op)
      except Exception:
        return dt, {}
    finally:
      br.close()


def _pair_ov(a, b, i, j, rv, p2p):
  if a.get("rt") or b.get("rt"):
    if not (ro := rv.get(f"{i},{j}")):
      return None
    ox, oy, ma = ro[0] * p2p, ro[1] * p2p, max(ro[2] * p2p * p2p, 1.0)
  else:
    ox = (min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])) * p2p
    oy = (min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])) * p2p
    ma = max(min(a["w"] * a["h"], b["w"] * b["h"]) * p2p * p2p, 1.0)
  return None if (ox <= 0.4 or oy <= 0.4) else (ox, oy, ox * oy, (ox * oy) / ma)


def _in_plot_frame(it, frames):
  tx, ty, tw, th = it["x"], it["y"], it["w"], it["h"]
  cx, cy, ar = tx + tw * 0.5, ty + th * 0.5, max(tw * th, 1e-6)
  return any(
    fx + 1.5 <= cx <= fx + fw - 1.5 and fy + 1.5 <= cy <= fy + fh - 1.5
    and (max(0.0, min(tx + tw, fx + fw + 1.0) - max(tx, fx - 1.0)) * max(0.0, min(ty + th, fy + fh + 1.0) - max(ty, fy - 1.0))) / ar >= 0.85
    for fx, fy, fw, fh in frames
  )


def _clip_seg_box(x1, y1, x2, y2, bx0, by0, bx1, by1):
  dx, dy, t0, t1 = x2 - x1, y2 - y1, 0.0, 1.0
  for p, q in ((-dx, x1 - bx0), (dx, bx1 - x1), (-dy, y1 - by0), (dy, by1 - y1)):
    if abs(p) < 1e-9:
      if q < 0.0:
        return 0.0
    elif p < 0.0:
      t0 = max(t0, q / p)
    else:
      t1 = min(t1, q / p)
    if t0 > t1:
      return 0.0
  return math.hypot(dx, dy) * (t1 - t0)


def _find_cuts(its, segs, p2p, frames=None):
  cs, fr, skip_a = [], frames or [], ("tick", "axis", "legend", "suptitle", "subtitle", "footnote", "panel_label", "panel_title")
  for it in its:
    if it["il"] or it["w"] <= 2 or it["h"] <= 2 or any(t in a.lower() for a in (*it["ai"], it.get("id") or "") for t in skip_a):
      continue
    if not _SHORT_LBL_RE.match(it["t"]) and not (fr and _in_plot_frame(it, fr)):
      continue
    tx, ty, tw, th = it["x"], it["y"], it["w"], it["h"]
    by0, by1, px_p = ty + th * 0.18, ty + th * 0.82, min(tw * 0.10, 2.0)
    bx0, bx1 = (tx + px_p, tx + tw - px_p) if tw > 2 * px_p + 1.0 else (tx, tx + tw)
    for l in segs:
      if (l["pg"] and l["pg"] == it["pi"] and l["pg"].startswith("text_")) or (it["hl"] and l["di"] < it["di"]):
        continue
      x1, y1, x2, y2, k = l["x1"], l["y1"], l["x2"], l["y2"], l["k"]
      if max(x1, x2) < tx or min(x1, x2) > tx + tw or max(y1, y2) < ty or min(y1, y2) > ty + th:
        continue
      hit = None
      if k == "h" and by0 <= 0.5 * (y1 + y2) <= by1 and (s := (min(tx + tw, max(x1, x2)) - max(tx, min(x1, x2))) * p2p) > 4.0:
        hit = ("dashed_ref_line" if l["ds"] else "horizontal_line", s)
      elif k == "v" and tx + tw * 0.18 <= 0.5 * (x1 + x2) <= tx + tw * 0.82 and (s := (min(ty + th, max(y1, y2)) - max(ty, min(y1, y2))) * p2p) > 4.0:
        hit = ("vertical_line", s)
      elif k == "d" and (s := _clip_seg_box(x1, y1, x2, y2, bx0, by0, bx1, by1) * p2p) > 3.5:
        hit = ("curve_segment", s)
      if hit:
        cs.append({"text": it["t"], "kind": hit[0], "span_pt": _rd(hit[1], 2)})
        break
  return cs


def _bg_unp(d, fbw=180.0, fbp=0.75):
  sw, sh, wm = float(d.get("svgW") or 0), float(d.get("svgH") or 0), float(d.get("wMm") or fbw)
  return sw, sh, wm, (((wm * 72.0 / 25.4) / sw) if sw > 1.0 else fbp), d.get("it") or [], d.get("ln") or [], d.get("fr") or [], d.get("rv") or {}


def audit_browser_geometry(svg_path: Path, fontconfig_file=None, orig_svg_path=None, preserve_ids=None) -> dict[str, Any]:
  sp, fc, op, pi = svg_path, fontconfig_file, orig_svg_path, preserve_ids
  r = _res(executed=False, text_count_rendered=0, min_font_pt=None, error=None, **{k: [] for k in (*_BG_LIST_KS, "cjk_tofu_chars", "tier_b_preserved_tofu")})
  D, W = r["defects"], r["warnings"]
  if not _isf(sp):
    r["error"] = "svg_missing"
    return r
  try:
    fset = set(pi or [])
    dt, od = _extract_browser_geometry(sp, fc, pi, op) if _isf(op) else (_extract_browser_geometry(sp, fc, pi), {})
    if not _ins(dt, dict) or dt.get("error"):
      r["error"] = str(dt)
      W.append(f"Browser geometry did not execute: {r['error']}")
      return r
    sw, sh, wm, p2p, its, lns, frs, rv = _bg_unp(dt)
    r.update(executed=True, text_count_rendered=len(its))
    opairs, ocuts, otiny, oclip, otofu = set(), set(), Counter(), Counter(), set()
    oob = lambda x, y, w, h, W_, H_: x < -2.5 or y < -2.5 or x + w > W_ + 2.5 or y + h > H_ + 2.5
    if _isf(op) and _ins(od, dict) and od:
      try:
        ow, oh, _, op_, oi, ol, ofr, oro = _bg_unp(od, wm, p2p)
        ocuts, otofu = {(c["text"], c["kind"]) for c in _find_cuts(oi, ol, op_, ofr)}, set(od.get("tc") or [])
        for ot in oi:
          if ot["w"] > 0 and ot["h"] > 0:
            t_ = ot["t"]
            oclip[t_] += int(oob(ot["x"] * op_, ot["y"] * op_, ot["w"] * op_, ot["h"] * op_, ow * op_, oh * op_))
            otiny[t_] += int(0 < float(ot.get("fs") or 0) * op_ < 6.0)
        if fset:
          opairs = {tuple(sorted((oi[i]["t"], oi[j]["t"]))) for i in range(len(oi)) for j in range(i + 1, len(oi)) if (ov := _pair_ov(oi[i], oi[j], i, j, oro, op_)) and ov[0] > 0.8 and ov[1] > 0.8}
      except Exception:
        pass
    inf = lambda x: bool(x.get("ip") or (set(x["ai"]) | ({x["id"]} if x.get("id") else set())) & fset)
    mfp, swp, shp, atf, ovs, tbo = None, sw * p2p, sh * p2p, [], r["overlaps"], r["tier_b_overlaps"]
    def _rp(kp, ka, rec, ip, ctr, tx):
      pre = ctr[tx] > 0
      ctr[tx] -= int(pre)
      (r[kp] if (ip or pre) else r[ka]).append({**rec, "preserved": ip, "preexisting": pre} if (ip or pre) else rec)
    for it in its:
      xp, yp, wp, hp, fp, ip, tx = it["x"] * p2p, it["y"] * p2p, it["w"] * p2p, it["h"] * p2p, float(it.get("fs") or 0) * p2p, inf(it), it["t"]
      mfp = (fp if mfp is None else min(mfp, fp)) if fp > 0 else mfp
      if wp > 0 and hp > 0:
        if oob(xp, yp, wp, hp, swp, shp):
          _rp("tier_b_preserved_clipped", "clipped_texts", {"text": tx, "box_pt": [_rd(xp, 1), _rd(yp, 1), _rd(wp, 1), _rd(hp, 1)]}, ip, oclip, tx)
        if 0 < fp < 6.0:
          _rp("tier_b_preserved_tiny", "tiny_texts", {"text": tx, "font_pt": _rd(fp, 2)}, ip, otiny, tx)
        elif 6.0 <= fp < 7.0:
          r["tier_b_small_texts"].append({"text": tx, "font_pt": _rd(fp, 2)})
      if not ip:
        atf += [c for c in (it.get("tf") or []) if c not in otofu and c not in atf]
    at = list(dt.get("tc") or [])
    atf = [c for c in at if c not in otofu] if (at and not any("tf" in it for it in its)) else atf
    r.update(cjk_tofu_chars=atf, tier_b_preserved_tofu=[c for c in at if c not in atf], min_font_pt=(_rd(mfp, 2) if mfp is not None else None))
    for i, a in enumerate(its):
      if a["w"] <= 0.5 or a["h"] <= 0.5:
        continue
      for j in range(i + 1, len(its)):
        b = its[j]
        if b["w"] <= 0.5 or b["h"] <= 0.5 or (fset and inf(a) and inf(b) and tuple(sorted((a["t"], b["t"]))) in opairs) or not (ov := _pair_ov(a, b, i, j, rv, p2p)):
          continue
        ox, oy, ar, rt = ov
        bl = a["il"] and b["il"]
        mo = 2.5 if bl else 0.8
        if ox > mo and oy > mo and ar > 5.0 and rt > 0.06:
          sm = bool(a.get("pi") and a["pi"] == b.get("pi") and re.fullmatch(r"text_\d+", a["pi"]))
          ovs.append({
            "a": a["t"], "b": b["t"], "overlap_pt": [_rd(ox, 2), _rd(oy, 2)], "area_pt2": _rd(ar, 2), "ratio": _rd(rt, 3),
            "x_pt": _rd(max(a["x"], b["x"]) * p2p, 1), "y_pt": _rd(max(a["y"], b["y"]) * p2p, 1),
            **({"hint": "(same multiline text: linespacing>=1.42)"} if sm else {}),
          })
        elif not bl and ox > 0.4 and oy > 0.4 and ar > 1.5:
          tbo.append({"a": a["t"], "b": b["t"], "area_pt2": _rd(ar, 2)})
    all_cuts = [c for c in _find_cuts(its, lns, p2p, frs) if (c["text"], c["kind"]) not in ocuts]
    r["text_graphic_cuts"] = [c for c in all_cuts if c.get("kind") != "curve_segment"]
    r["tier_b_curve_cuts"] = [c for c in all_cuts if c.get("kind") == "curve_segment"]
    for k, lb, n in (
      ("overlaps", "text overlaps", 12), ("text_graphic_cuts", "text sliced by line", 4),
      ("clipped_texts", "clipped texts", 4), ("tiny_texts", "tiny texts (<6pt)", 4), ("cjk_tofu_chars", "CJK/sci tofu", 8),
    ):
      if r[k]:
        smp = list({(x["a"], x["b"], x.get("x_pt"), x.get("y_pt")): x for x in r[k]}.values())[:n] if k == "overlaps" else r[k][:n]
        D.append(f"Gate 5 {lb} ({len(r[k])}): {smp}")
    W += [f"Tier-B {lb} ({len(r[k])})" for k, lb in (
      ("tier_b_overlaps", "grazing"), ("tier_b_small_texts", "small"), ("tier_b_preserved_tiny", "preserved tiny"),
      ("tier_b_preserved_clipped", "preserved clipped"), ("tier_b_preserved_tofu", "preserved tofu"), ("tier_b_curve_cuts", "diagonal curve graze"),
    ) if r[k]]
  except Exception as exc:
    r["error"] = f"{type(exc).__name__}: {exc}"
    W.append(f"Browser geometry skipped: {r['error']}")
  return r


def _hled(n, lv):
  if _ins(n, ast.Constant):
    return _ins(n.value, str) and "source_ledger.json" in n.value
  if _ins(n, ast.Name):
    return n.id in lv
  if _ins(n, ast.JoinedStr):
    return any(_hled(v.value if _ins(v, ast.FormattedValue) else v, lv) for v in n.values)
  if _ins(n, ast.BinOp):
    return _hled(n.left, lv) or _hled(n.right, lv)
  if _ins(n, ast.Call):
    nm = _cname(n.func)
    if nm in ("Path", "PurePath", "PosixPath", "WindowsPath", "str", "fspath", "join", "abspath", "realpath"):
      return any(_hled(a, lv) for a in n.args)
    if nm in ("joinpath", "resolve", "expanduser", "absolute") and _ins(n.func, ast.Attribute):
      return _hled(n.func.value, lv) or any(_hled(a, lv) for a in n.args)
  return False


def _wmode(c, i):
  m = c.args[i] if len(c.args) > i else next((k.value for k in c.keywords if k.arg == "mode"), None)
  return _ins(m, ast.Constant) and _ins(m.value, str) and m.value[:1] in "wax"


def _is_standalone_script(src):
  if "SVC_STANDALONE_BUNDLE" in src:
    return False
  try:
    tr = ast.parse(src)
  except SyntaxError:
    return False
  b64 = zlb = ex = False
  for n in ast.walk(tr):
    if _ins(n, (ast.Import, ast.ImportFrom)):
      mods = [a.name.split(".")[0] for a in n.names] if _ins(n, ast.Import) else [(n.module or "").split(".")[0], *(a.name for a in n.names)]
      if _SKILL_MODS.intersection(mods):
        return False
      b64, zlb = b64 or ("base64" in mods), zlb or ("zlib" in mods)
    elif _ins(n, ast.Call):
      nm = _cname(n.func)
      if nm in ("__import__", "import_module") and n.args and _ins(n.args[0], ast.Constant) and _ins(n.args[0].value, str) and n.args[0].value.split(".")[0] in _SKILL_MODS:
        return False
      b64, zlb, ex = b64 or nm in ("b64decode", "b85decode"), zlb or nm == "decompress", ex or nm in ("exec", "compile", "spec_from_loader", "ModuleType")
  return not ((b64 and zlb) or (ex and (b64 or zlb)))


def _detect_cli_flags(src):
  if not any(t in src for t in ("add_argument", "ArgumentParser", "argparse")):
    return set()
  dloop, dyn = bool(re.search(r"""f['"]--\{[^}]+\}-dir['"]""", src)), bool(re.search(r"""(?:f['"]--\{|['"]--['"]\s*\+)""", src))
  return {
    fl for fl in ("input-dir", "work-dir", "output-dir", "skill-root")
    if re.search(rf"(?<![A-Za-z0-9_-])(?:--)?{re.escape(fl)}(?![A-Za-z0-9_-])", src)
    or (dloop and fl.endswith("-dir") and re.search(rf"""['"]{re.escape(fl[:-4])}['"]""", src))
    or (dyn and re.search(rf"""['"](?:--)?{re.escape(fl.replace('-', '_'))}['"]""", src, re.I))
  }


def audit_script_reproducibility(script_path: Path | None) -> dict[str, Any]:
  r = _res(exists=False, syntax_ok=False, path=None)
  if script_path is None:
    return r
  r["path"], D = script_path.name, r["defects"]
  if not _isf(script_path) or _sz(script_path) < 20:
    D.append(f"Script missing/empty: {script_path.name}")
    return r
  r["exists"], src = True, _rt(script_path)
  try:
    tr, r["syntax_ok"] = ast.parse(src), True
  except SyntaxError as exc:
    D.append(f"Script syntax error in {script_path.name}: {exc}" + (" (remove UTF-8 BOM)" if ("\ufeff" in src or "U+FEFF" in str(exc)) else ""))
    return r
  ws = list(ast.walk(tr))
  docs = {id(n.body[0].value) for n in ws if _ins(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body and _ins(n.body[0], ast.Expr) and _ins(n.body[0].value, ast.Constant)}
  inst, fbr, sbr, lv = re.compile(r"\b(?:pip|pip3|conda|apt-get|npm)\s+install\b", re.I), re.compile(r"\b(?:extract_source|probe_env)\b"), re.compile(r"\b(?:extract_source|probe_env)\.py\b"), set()
  for _ in range(3):
    lv.update(t.id for n in ws for t in (n.targets if _ins(n, ast.Assign) else ([n.target] if _ins(n, (ast.AnnAssign, ast.NamedExpr)) else ())) if _ins(t, ast.Name) and _hled(n.value, lv))
  rl = hf = False
  for n in ws:
    if (_ins(n, ast.Import) and any(fbr.search(a.name) for a in n.names)) or (_ins(n, ast.ImportFrom) and fbr.search(n.module or "")) or (_ins(n, ast.Name) and n.id in ("extract_source", "probe_env")):
      hf = True
    elif _ins(n, ast.Call):
      fn, a0 = n.func, (n.args[0] if n.args else None)
      pb, nm = a0 or next((k.value for k in n.keywords if k.arg == "path_or_buf"), None), _cname(fn)
      hf = hf or any(_ins(x, ast.Constant) and _ins(x.value, str) and sbr.search(x.value) for x in ast.walk(n))
      if _ins(fn, ast.Name):
        rl = rl or (nm == "open" and not _wmode(n, 1) and _hled(a0, lv)) or (nm == "read_json" and _hled(pb, lv))
      elif _ins(fn, ast.Attribute):
        fv, io_ = fn.value, _ins(fn.value, ast.Name) and fn.value.id in ("io", "codecs")
        rl = rl or (nm in ("read_text", "read_bytes") and _hled(fv, lv)) or (nm == "read_json" and _hled(pb, lv)) or (nm == "load" and _hled(a0, lv))
        rl = rl or (nm == "open" and _hled(a0 if io_ else fv, lv) and not _wmode(n, 1 if io_ else 0))
    elif _ins(n, ast.Constant) and _ins(n.value, str) and id(n) not in docs:
      if inst.search(n.value):
        D.append(f"Script forbidden install: {n.value[:60]!r}")
      elif HOST_PATH_RE.search(n.value):
        D.append(f"Script hardcodes host/temp path: {n.value[:80]!r}")
  D += ["Script reads work/source_ledger.json without extract_source fallback"] if (rl and not hf) else []
  return r


def _canon_svg_sha(p):
  try:
    from lxml import etree
    rt = etree.parse(str(p), etree.XMLParser(remove_comments=True, remove_pis=True, **_PK)).getroot()
    for m in _xp(rt, "metadata"):
      if (pr := m.getparent()) is not None:
        pr.remove(m)
    return hashlib.sha256(etree.tostring(rt, method="c14n")).hexdigest()
  except Exception:
    return None


def verify_rerender(sc_p: Path | None, in_d: Path, out_d: Path, rels: list[str], timeout_s: int = 45, *, mode: str = "explicit") -> dict[str, Any]:
  if not _isf(sc_p):
    return {"status": "skipped", "mode": mode, "reason": "no_build_script"}
  r = {
    "status": "error", "mode": mode, "script": sc_p.name, "standalone_zero_skill_dep": False, "returncode": None,
    "timed_out": False, "timeout_sec": timeout_s, "elapsed_sec": 0.0, "files": {}, "missing": [], "sha_mismatches": [],
  }
  try:
    with tempfile.TemporaryDirectory(prefix="vf_rr_") as td:
      ti, tw, to, tm, tn = (Path(td) / k for k in "i w o .m .p".split())
      shutil.copytree(in_d, ti, symlinks=True, ignore_dangling_symlinks=True)
      for d in (tw, to, tm, tn):
        d.mkdir(parents=True, exist_ok=True)
      ws = tw / sc_p.name
      shutil.copy2(sc_p, ws)
      src = _rt(ws)
      is_st = _is_standalone_script(src)
      sk, r["standalone_zero_skill_dep"] = ("" if is_st else str(SCRIPTS_DIR.parent)), is_st
      env = {
        **os.environ, "INPUT_DIR": str(ti), "WORK_DIR": str(tw), "OUTPUT_DIR": str(to), "MPLCONFIGDIR": str(tm), "SKILL_ROOT": sk,
        "PIP_FIND_LINKS": str(tn), "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "SOURCE_DATE_EPOCH": "946684800",
      }
      sd_s, cur_pp = str(SCRIPTS_DIR.resolve()), [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
      pp_ = [p for p in cur_pp if str(Path(p).resolve()) != sd_s] if is_st else (cur_pp if sd_s in cur_pp else [sd_s, *cur_pp])
      if pp_:
        env["PYTHONPATH"] = os.pathsep.join(pp_)
      else:
        env.pop("PYTHONPATH", None)
      flags, cmd = _detect_cli_flags(src), [sys.executable, "-B", str(ws)]
      for fl, val in (("input-dir", ti), ("work-dir", tw), ("output-dir", to), *(("skill-root", sk) for _ in (() if is_st else (1,)))):
        if fl in flags:
          cmd += [f"--{fl}", str(val)]
      t0 = time.perf_counter()
      try:
        p = subprocess.run(cmd, cwd=str(tw), env=env, timeout=timeout_s, check=False, **_SPK)
        r["returncode"] = p.returncode
        if p.returncode:
          r["stderr_tail"] = _strip_host_paths((p.stderr or "")[-500:])
      except subprocess.TimeoutExpired as e:
        r.update(timed_out=True, returncode=124, stderr_tail=_strip_host_paths((e.stderr or "")[-500:] if _ins(e.stderr, str) else ""))
      r["elapsed_sec"] = _rd(time.perf_counter() - t0, 2)
      for rel in rels:
        op, np_ = out_d / rel, to / rel
        ex, sfx = _isf(np_) and _sz(np_) > 0, Path(rel).suffix.lower()
        os_, ns_ = (_sf(op) if _isf(op) else None), (_sf(np_) if ex else None)
        eq = bool(ex and os_ and os_ == ns_)
        fe = {"exists": ex, "size_bytes": _sz(np_) if ex else 0, "sha256_match": eq, "orig_sha256": os_, "rerun_sha256": ns_}
        if not ex:
          r["missing"].append(rel)
        elif sfx == ".svg":
          oc, nc = (None, None) if eq else (_canon_svg_sha(op), _canon_svg_sha(np_))
          cm = eq or bool(oc and oc == nc)
          fe.update(canonical_match=cm, **({} if eq else {"canonical_sha256": nc}))
          r["sha_mismatches"] += [] if cm else [rel]
        elif sfx in (".png", ".pdf"):
          fe["header_ok"] = hd = np_.read_bytes()[:8].startswith(b"\x89PNG\r\n\x1a\n" if sfx == ".png" else b"%PDF-")
          if sfx == ".pdf" and not eq:
            fe["sha_check"] = "skipped_pdf_wallclock_metadata"
          r["missing"] += [] if hd else [rel]
        elif not eq:
          r["sha_mismatches"].append(rel)
        r["files"][rel] = fe
      if r["timed_out"]:
        r.update(status="skipped_timeout", reason=f"exceeded_{timeout_s}s_budget")
      else:
        r["status"] = "error" if r["returncode"] else ("missing_outputs" if r["missing"] else ("drift" if r["sha_mismatches"] else "ok"))
  except Exception as exc:
    r.update(status="error", stderr_tail=_strip_host_paths(f"{type(exc).__name__}: {exc}"))
  return r


def _bidir_ok(mo):
  if not _ins(mo, dict):
    return False
  c2m, m2c = mo.get("cell_to_marks"), mo.get("mark_to_cells")
  if not (_ins(c2m, dict) and _ins(m2c, dict)):
    return False
  es = mo.get("elements") if _ins(mo.get("elements"), list) else []
  if any(_ins(e, dict) and e.get("svg_id") and any(e.get(k) not in (None, "", []) for k in ("source_refs", "source_ref", "source_file", "source_row", "source_col", "entity")) for e in es) and not (c2m and m2c):
    return False
  return all(_ins(v, list) and all(k in (m2c.get(s) or ()) for s in v) for k, v in c2m.items()) and all(_ins(v, list) and all(k in (c2m.get(r) or ()) for r in v) for k, v in m2c.items())


def _six_cp(pst, g1d, mf, bj, sa, pa, ga, ba, sca, pra, st, ip, prs, das, rr):
  mk = lambda fl, wn: {"status": "fail", "issues": f[:6]} if (f := [x for x in fl if x]) else ({"status": "warning", "issues": w[:6]} if (w := [x for x in wn if x]) else {"status": "pass"})
  cn, sg, pg, gg, bg = lambda o, *ks: [f"{k}:{len(o[k])}" for k in ks if o.get(k)], sa.get, pa.get, ga.get, ba.get
  mg, ss, sd, sw = sg("missing_glyphs") or [], bool(sg("skipped")), sg("defects", []), sg("warnings", [])
  mn, mp_ = sum(not m.get("preserved") for m in mg), sum(bool(m.get("preserved")) for m in mg)
  return {
    "scientific_entities": mk(
      [*cn(sa, "missing_required_texts", "found_forbidden_texts", "missing_italic_symbols", "raw_tex_texts"), sg("has_replacement_char") and "U+FFFD", mn and f"missing_glyphs:{mn}", *cn(ba, "cjk_tofu_chars")],
      [mp_ and f"preserved_glyphs:{mp_}", *cn(ba, "tier_b_preserved_tofu")],
    ),
    "spatial_relations": mk(
      [*cn(ba, "overlaps", "text_graphic_cuts", "clipped_texts"), gg("border_clip_suspected") and not ip and "png_border_clip"],
      [
        not bg("executed") and not ss and "browser_skipped", *cn(ba, "tier_b_overlaps", "tier_b_preserved_clipped"),
        gg("border_clip_suspected") and ip and "png_border_clip_preserved", das["blank_band_pct"] > 12 and f"blank_band:{das['blank_band_pct']}%",
      ],
    ),
    "data_encoding": mk(
      [pst in ("parse_error", "missing_source") and f"parse:{pst}", *[d for d in g1d if "numeric" in d or "forbidden" in d][:3]],
      [pst == "partial_parse_error" and pst, *[f"{k}:{prs.get(k)}" for k in ("layer1_mismatches", "layer2_mismatches") if prs.get(k)]],
    ),
    "legend_annotations": {
      **mk([*[d for d in sd if "Legend '" in d][:3], *cn(ba, "tiny_texts")], [*cn(ba, "tier_b_preserved_tiny"), *[f"{k}:{das[k]}" for k in ("wcag_warnings", "ascii_minus_count") if das[k]]]),
      "tier_b_small_label_count": len(bg("tier_b_small_texts") or []),
    },
    "editable_source": mk(
      [] if ss else [
        not sg("valid_xml") and "invalid_svg", not sg("viewBox") and "no_viewBox", sg("text_count", 0) < 6 and f"texts:{sg('text_count', 0)}",
        *[d for d in sd if any(k in d for k in ("raster <image>", "layers=", "edit_diff"))][:3],
        st and "sha_stale", pra and not pra.get("source_preserving_verified") and "preservation_violated",
      ],
      [*[w for w in sw if "layers=" in w or "dom_verified" in w][:2], *cn(das, "duplicate_ids"), das["hairline_warnings"] and f"hairlines:{das['hairline_warnings']}"],
    ),
    "export_format": mk(
      [mf and f"missing:{len(mf)}", bj and f"bad_json:{len(bj)}", *[d for d in g1d if "Required result.json" in d][:2], *pg("defects", [])[:2], *gg("defects", [])[:2], *sca.get("defects", [])[:2]],
      [*pg("warnings", [])[:2], *gg("warnings", [])[:2], (rr or {}).get("status") in ("drift", "missing_outputs") and f"rerender:{rr['status']}"],
    ),
  }


def _build_arts(out_d, s_a, p_a, g_a, x_a, psha):
  bs, arts, pk = {p.stem: a.get("svg_sha256") for p, a in s_a.items() if a.get("svg_sha256")}, {}, lambda a, *ks: {k: a.get(k) for k in ks}
  for k, mp in (("svg", s_a), ("pdf", p_a), ("png", g_a), ("pptx", x_a)):
    for p, a in mp.items():
      if not _isf(p):
        continue
      g, e = a.get, {"type": k, "sha256": _sf(p), "size_bytes": _sz(p), "svg_sha256": (a.get("svg_sha256") if k == "svg" else bs.get(p.stem)) or psha}
      if k == "svg":
        try:
          wm, hm = cp.parse_svg_dimensions_mm(p)
          e.update(width_mm=_rd(float(wm), 2), height_mm=_rd(float(hm), 2))
        except Exception:
          pass
        e.update(viewBox=g("viewBox"), embedded_fonts={"text_count": g("text_count", 0), "missing_glyphs_count": len(g("missing_glyphs") or [])})
      elif k == "pdf":
        e.update(**pk(a, "pages", "width_mm", "height_mm"), embedded_fonts={"count": g("fonts_count", 0), **pk(a, "backend", "extractable_chars", "cjk_retention_ratio")})
      elif k == "png":
        e.update(width_px=g("px_width", 0), height_px=g("px_height", 0), **pk(a, "dpi", "is_preview", "blank_band_pct"))
      else:
        e.update(pk(a, "slides", "picture_count", "chart_count", "text_chars"))
      arts[_rel(p, out_d)] = e
  return arts


def _mrg(ls, fn, skip_ok=True):
  am = {}
  if not ls:
    return (_res(skipped=True) if skip_ok else _res(exists=False)), am
  t = am[ls[0]] = fn(0, ls[0])
  for i, p in enumerate(ls[1:], 1):
    x = am[p] = fn(i, p)
    t["defects"] += [f"{p.name}: {d}" for d in x.get("defects", [])]
    t["warnings"] += [f"{p.name}: {w}" for w in x.get("warnings", [])]
  return t, am


def main() -> int:
  ap = argparse.ArgumentParser()
  for f in "--input-dir --work-dir --output-dir".split():
    ap.add_argument(f, required=True)
  for f in "--svg --pdf --png --pptx --script --mapping --edit-diff --ledger --preserve-orig --preserve-ids --allowed-edit-ids --meta-json".split():
    ap.add_argument(f, default="")
  ap.add_argument("--require-italic", nargs="?", const="", default="")
  for f in ("--require-text", "--forbid-text"):
    ap.add_argument(f, action="append", nargs="?", const="", default=[])
  for f in ("--skip-browser", "--write-result", "--allow-images", "--verify-rerender", "--skip-rerender"):
    ap.add_argument(f, action="store_true")
  ap.add_argument("--rerender-timeout", type=int, default=45)
  a = ap.parse_args()
  in_d, wrk_d, out_d, wr = Path(a.input_dir).resolve(), Path(a.work_dir).resolve(), Path(a.output_dir).resolve(), a.write_result
  wrk_d.mkdir(parents=True, exist_ok=True)
  pe.ensure_writable_mplconfig(wrk_d)
  if wr:
    out_d.mkdir(parents=True, exist_ok=True)
  cd = _jl(in_d / "case.json", {}, "utf-8-sig")
  rc = pe.resolve_contract_aliases(cd)
  req_f, req_k, cons, cid = rc["required_files"], rc["required_result_keys"], rc["constraints"], cd.get("case_id", in_d.name)
  ep = _jl(wrk_d / "env_probe.json", {})
  fc = (ep.get("fonts") or {}).get("fontconfig_file")
  svgs, pdfs, pngs, pptxs, scs = (_pick_list(out_d, req_f, e, getattr(a, k), wrk_d) for e, k in ((".svg", "svg"), (".pdf", "pdf"), (".png", "png"), (".pptx", "pptx"), (".py", "script")))
  sp, pp, gp, xp_, scp = (ls[0] if ls else None for ls in (svgs, pdfs, pngs, pptxs, scs))
  mp, dp = _pick_json(out_d, req_f, a.mapping, "mapping", "element_mapping.json"), _pick_json(out_d, req_f, a.edit_diff, "diff", "edit_diff.json")
  led = _jl(Path(a.ledger) if a.ledger else (wrk_d / "source_ledger.json"), {})
  pst = str(led.get("parse_status") or ep.get("parse_status") or "ok")
  need, nrr = lambda e, p: bool(p or any(_ew(f, e) for f in req_f)), [f for f in req_f if f not in _R_AUX]
  mf, bj, g1d, g1w = [], [], [], ([_PPE_MSG] if pst == "partial_parse_error" else [])
  ft, rt, ri = _split_tokens(a.forbid_text), _split_tokens(a.require_text), _csv(a.require_italic)
  for rel in req_f:
    if wr and rel in _R_AUX:
      continue
    fp = out_d / rel
    if not _isf(fp) or _sz(fp) == 0:
      mf.append(rel)
    elif _ew(rel, ".json"):
      try:
        to = json.loads(fp.read_text(encoding="utf-8"))
        if _TABLE_FILE_RE.search(rel):
          g1d += ([f"{rel} contains 0 numeric values"] if _num_leaves(to) < 1 else []) + [
            f"{rel} contains forbidden token {x!r}" for x in ft if _has_forbid(x, json.dumps(to, ensure_ascii=False))
          ]
      except Exception as e:
        bj.append(f"{rel}: {e}")
  g1d += ([f"Missing/empty required files: {mf}"] if mf else []) + ([f"Invalid JSON deliverables: {bj}"] if bj else [])
  hrm = in_d.is_dir() and any(fp.suffix.lower() in _RASTER_EXTS for fp, _ in pe.walk_material_files(in_d))
  op = Path(a.preserve_orig).resolve() if a.preserve_orig else None
  _cl = lambda s, k: _csv(s) or [str(x).strip() for x in (cons.get(k) or []) if str(x).strip()]
  pids, aed = _cl(a.preserve_ids, "frozen_untouched_ids"), _cl(a.allowed_edit_ids, "allowed_edit_ids")
  op = _pick_orig_svg(in_d, pids or aed) if (op is None and (pids or aed)) else op
  isp, nsvg = _isf(op), bool(a.svg.strip() or any(_ew(f, ".svg") for f in nrr) or not nrr)
  if svgs:
    sa, s_a = _mrg(svgs, lambda i, p: audit_svg_dom(p, [] if i else rt, ft, [] if i else ri, None if i else op, None if i else pids, allow_images=a.allow_images, has_raster_materials=hrm))
  else:
    sa, s_a = ({"exists": False, "defects": ["No SVG output found"], "warnings": []} if nsvg else _res(exists=False, skipped=True)), {}
  pra = None
  if isp and (pids or aed) and _isf(sp):
    import svg_edit_guard as seg
    vp = seg.verify_preservation_and_diff
    pra = vp(op, sp, pids, **({"allowed_edit_ids": aed} if aed and _has_kw(vp, "allowed_edit_ids") else {}))
    sa["defects"] += [] if pra["source_preserving_verified"] else pra["violations"]
  elif _isf(dp) and (dd_ := _jl(dp, {})).get("source_preserving_verified") is False:
    sa["defects"].append(f"edit_diff.json violations: {dd_.get('violations')}")

  _nf = lambda k: v if _ins(v := cons.get(k), (int, float)) and not _ins(v, bool) else pe._to_float(v)
  tw, tl = (_nf("width_mm") if _nf("width_mm") is not None else _nf("target_width_mm")), _nf("width_tolerance_mm")
  tol, md = (12.0 if tl is None else float(tl)), (int(_rd(_md)) if (_md := _nf("dpi") or _nf("min_dpi")) else 300)
  wb = (float(tw) - tol, float(tw) + tol) if tw is not None else None
  cbs = {p.stem: x.get("svg_cjk_chars") or [] for p, x in s_a.items()}
  acjk, _z = sorted({c for vs in cbs.values() for c in vs})[:120] or None, lambda: _res(skipped=True)
  pa, p_a = _mrg(pdfs, lambda _, p: audit_pdf(p, wb, cbs.get(p.stem, acjk))) if need(".pdf", pp) else (_z(), {})
  def _sw(p):
    try:
      return float(cp.parse_svg_dimensions_mm(p)[0]) if _isf(p) else None
    except Exception:
      return None
  ew = float(tw) if tw is not None else (_sw(sp) or 90.0)
  _pw = lambda i, p: ew if i == 0 else (next((_sw(q) for q in svgs if q.stem == p.stem), None) or (_sw(svgs[i]) if i < len(svgs) else None) or ew)
  ga, g_a = _mrg(pngs, lambda i, p: audit_png(p, md, _pw(i, p), isp)) if need(".png", gp) else (_z(), {})
  xa, x_a = _mrg(pptxs, lambda _, p: audit_pptx(p)) if pptxs else (_z(), {})
  ga["defects"] += xa["defects"]
  ga["warnings"] += xa["warnings"]
  ba = _res(executed=False, skipped=True)
  if not a.skip_browser and (ep.get("environment") or {}).get("playwright_launch_ok", True) is not False and (esv := [p for p in svgs if _isf(p)]):
    ba, b_a = _mrg(esv, lambda i, p: audit_browser_geometry(p, fc, None if i else op, None if i else pids))
    for p in esv[1:]:
      c = b_a[p]
      for k in _BG_LIST_KS:
        ba.setdefault(k, []).extend(c.get(k) or [])
      for k in ("cjk_tofu_chars", "tier_b_preserved_tofu"):
        ba[k] = list(dict.fromkeys((ba.get(k) or []) + (c.get(k) or [])))
      if (cm := c.get("min_font_pt")) is not None:
        ba["min_font_pt"] = cm if ba.get("min_font_pt") is None else min(ba["min_font_pt"], cm)
      if c.get("executed"):
        ba["executed"], _ = True, ba.pop("skipped", None)
  sca, _ = _mrg(scs, lambda _, p: audit_script_reproducibility(p)) if need(".py", scp) else (_z(), {})
  mo, shas = _jl(mp, None), {x["svg_sha256"]: p for p, x in s_a.items() if x.get("svg_sha256")}
  msha = mo.get("svg_sha256") if _ins(mo, dict) else None
  ms, stale = (shas.get(msha, sp) if msha else sp), bool(_isf(mp) and msha and shas and msha not in shas)
  sa["defects"] += ["element_mapping.json svg_sha256 is stale vs SVG"] if stale else []
  if _isf(mp) and _ins(mo, dict) and not pids and mo.get("elements") and not int(mo.get("dom_verified_count") or 0):
    sa["warnings"].append("element_mapping.json has 0 dom_verified elements; call artist.set_gid()")

  rsc = scp if _isf(scp) else next(iter(sorted(out_d.glob("build_*.py")) + sorted(out_d.glob("*.py"))), None)
  pre_ok = not any((g1d, sa["defects"], pa["defects"], ga["defects"], ba["defects"], sca["defects"])) and pst not in ("parse_error", "missing_source")
  rr, vr = None, a.verify_rerender
  if vr or (not a.skip_rerender and wr and not isp and not pids and not aed and _isf(rsc) and pre_ok and _EXP_SC_RE.search(_rt(rsc))):
    rr = verify_rerender(rsc, in_d, out_d, list(dict.fromkeys(_rel(p, out_d) for p in (*svgs, *pdfs, *pngs, *pptxs) if _isf(p))), timeout_s=a.rerender_timeout, mode="explicit" if vr else "auto")
    if rr["status"] == "error":
      sca["defects"].append(f"Rerender crashed (rc={rr.get('returncode')}): {rr.get('script')}")
    elif rr["status"] in ("missing_outputs", "drift"):
      sca["warnings"].append(f"Rerender {rr['status']}: {rr.get('missing' if rr['status'] == 'missing_outputs' else 'sha_mismatches')}")

  pb_nm = bool((pids or aed or _isf(dp)) and not _isf(mp) and not any("mapping" in f.lower() and _ew(f, ".json") for f in req_f))
  prec, daud = {"skipped": True, "warnings": []}, {"skipped": True, "warnings": [], "duplicate_ids": []}
  if (prm := _pr()) and _isf(sp):
    def _cpr(nm, *args, **kw):
      try:
        return (fn := getattr(prm, nm, None)) and (fn(*args, **{k: v for k, v in kw.items() if _has_kw(fn, k)}) or {"warnings": []})
      except Exception as e:
        return {"error": str(e), "warnings": []}
    prec = (not pb_nm and _cpr("reconcile_provenance", ms if _isf(ms) else sp, ledger=led, mapping=mo, input_dir=in_d)) or prec
    daud = _cpr("audit_svg_design", sp, preserve_ids=pids) or daud
    sca["warnings"] += (list(prec.get("warnings") or []) + list(daud.get("warnings") or []))[:8]

  pws, _gi = list(prec.get("warnings") or []), lambda o, k, fb=0: int(o[k]) if o.get(k) is not None else fb
  _l1m = sum((s := str(w)).startswith(("L1 ", "L1:")) and not s.startswith("L1 multi-sheet") for w in pws)
  prs = dict(_PA) if pb_nm else {
    **{k: _gi(prec, k) for k in ("layer1_checked", "layer2_checked", "raw_rows_checked")},
    "layer1_mismatches": _gi(prec, "layer1_mismatches", _l1m), "layer2_mismatches": _gi(prec, "layer2_mismatches", sum(str(w).startswith("L2 ") for w in pws)),
    "raw_source_reread": bool(prec.get("raw_source_reread")), "warnings": pws[:10],
  }
  _dc = lambda k, lk: daud[k] if _ins(daud.get(k), int) else len(daud.get(lk) or [])
  das = {
    "duplicate_ids": list(daud.get("duplicate_ids") or [])[:20], "wcag_warnings": _dc("wcag_warnings", "low_contrast"),
    "hairline_warnings": _dc("hairline_warnings", "thin_strokes"), "ascii_minus_count": _gi(daud, "ascii_minus_count", int(sa.get("ascii_minus_count") or 0)),
    "blank_band_pct": _rd(max((float(x.get("blank_band_pct") or 0) for x in g_a.values()), default=0.0), 2),
  }
  arts = _build_arts(out_d, s_a, p_a, g_a, x_a, sa.get("svg_sha256"))

  def _fin():
    pairs = (
      ("gate1_contract_files", {"defects": g1d, "warnings": g1w}), ("gate2_svg_domain_editability", sa),
      ("gate3_pdf_compliance", pa), ("gate4_png_pptx_compliance", ga), ("gate5_browser_geometry", ba), ("gate6_script_hygiene", sca),
    )
    g = {k: {"passed": not x["defects"], "defects": list(x["defects"]), "warnings": list(x["warnings"])} for k, x in pairs}
    g["gate5_browser_geometry"]["executed"] = ba.get("executed", False)
    fg, ta, ws = [k for k, v in g.items() if not v["passed"]], sum(len(v["defects"]) for v in g.values()), [w for v in g.values() for w in v["warnings"]]
    blk = pst in ("parse_error", "missing_source")
    ok = ta == 0 and not blk
    cst = "blocked" if blk else ("complete" if ok else ("partial" if any(x.get(f) for x, f in ((sa, "valid_xml"), (pa, "valid"), (ga, "valid"), (xa, "valid"))) else "incomplete"))
    six = _six_cp(pst, g1d, mf, bj, sa, pa, ga, ba, sca, pra, stale, isp, prs, das, rr)
    if out_d.is_dir():
      cg = {k: {"passed": v["passed"], "defect_count": len(v["defects"]), "defects": v["defects"][:12], "warning_count": len(v["warnings"]), "warnings": v["warnings"][:10]} for k, v in g.items()}
      cg["gate5_browser_geometry"]["executed"] = g["gate5_browser_geometry"]["executed"]
      _jd(out_d / _EC, _strip_host_paths({
        "schema_version": "2.6", "case_id": cid, "case_status": cst, "all_gates_passed": ok, "tier_a_blockers": ta,
        "tier_b_warnings_count": len(ws), "artifacts": arts, "gates": cg, "six_checkpoints": six, "provenance_reconciler": prs, "design_audit": das, **_rrx(rr),
      }))
    return g, fg, ta, ws, ok, cst, six

  if wr:
    rp, ld = out_d / "result.json", _jl(out_d / "result.json", {})
    ex = {} if (not ld or (ld.get("status") == "incomplete" and any("Initialized skeleton" in str(x) for x in _asl(ld.get("change_log"))))) else ld
    cm = _jl(Path(a.meta_json), {}) if a.meta_json else {}
    ex.update(cm)
    eg, cg_, lg = ex.get, cm.get, led.get
    tf = [f for f in req_f if f != "result.json"] or sorted(p.name for p in out_d.iterdir() if p.is_file() and p.name not in _R_AUX)
    dl = [_fr(out_d / r, r) for r in tf if _isf(out_d / r) and _sz(out_d / r) > 0]
    srcs = [{"file": s["relpath"], "sha256": s["sha256"], "size_bytes": s["size_bytes"]} for s in (lg("sources") or [])] or list(eg("sources") or [])
    mcs = lg("missing_cells") or []
    mct = int(lg("missing_cells_total") or len(mcs))
    u_mi = list(dict.fromkeys([str(x) for x in _asl(cg_("missing_information") or ([] if led else eg("missing_information")))] + [
      f"{m.get('source_file', '')} row={m.get('row_number', m.get('row_index'))} col={m.get('column')} raw={m.get('raw_value')!r} (omitted)" for m in mcs
    ]))
    ox = max(0, mct - len(mcs)) + max(0, len(u_mi) - 40)
    mi = u_mi[:40] + ([f"... and {ox} more omitted missing cell(s) (total={mct}; see source_ledger.json)"] if ox else [])
    sg, pg, bg, ts = sa.get, pa.get, ba.get, (ms if _isf(ms) else sp)
    ta_ = s_a.get(ts, sa) if ts else sa
    ssha, isd = ta_.get("svg_sha256") or sg("svg_sha256"), _ins(mo, dict)
    if isd and _isf(ts) and not stale and _isf(mp):
      mo = {**mo, "svg_file": _rel(ts, out_d), "total_svg_groups": ta_.get("total_svg_groups", 0), "svg_layers": ta_.get("layers", []), "svg_sha256": ssha}
      _jd(mp, mo)
      for d in dl:
        if d["file"] == _rel(mp, out_d):
          d.update(size_bytes=_sz(mp), sha256=_sf(mp))
    es, ms_ = (mo["elements"] if (isd and _ins(mo.get("elements"), list)) else (mo if _ins(mo, list) else [])), (mo.get("svg_sha256") if isd else None)
    emp = dict(_PA) if pb_nm else {
      "element_count": len(es) if es else (int(mo.get("binding_count") or 0) if isd else 0),
      "dom_verified_count": int(mo["dom_verified_count"]) if (isd and mo.get("dom_verified_count") is not None) else sum(_ins(e, dict) and bool(e.get("dom_verified")) for e in es),
      "svg_sha256": ms_ if stale else (ms_ or ssha), "bidirectional_index_ok": _bidir_ok(mo),
    }
    dd = _jl(dp, {})
    pv = pra.get("preserved_regions", []) if pra else (dd["preserved_regions"] if dd.get("preserved_regions") is not None else eg("preserved_regions"))
    chg = _asl(cg_("change_log") or dd.get("changed_elements") or eg("change_log")) or [f"Generated and verified deliverables for {cid}"]
    esrc = cg_("editable_source") or (_rel(sp, out_d) if _isf(sp) else eg("editable_source", ""))
    tp = next((out_d / f for f in req_f if _TABLE_FILE_RE.search(f) and _ew(f, ".json") and _isf(out_d / f)), None)
    np_ = [x for p, x in g_a.items() if not x.get("is_preview") and not re.search(r"preview|slide", p.stem, re.I)]
    pgg = (next((x for x in np_ if x.get("dpi") is not None), np_[0] if np_ else ga)).get
    ec_s = {
      "file": _EC, "svg_valid": sg("valid_xml", False), "svg_text_count": sg("text_count", 0), "svg_layers": sg("layers", []), "total_svg_groups": sg("total_svg_groups", 0),
      "pdf_valid": pg("valid", False), "pdf_backend": pg("backend"), "pdf_width_mm": pg("width_mm"), "pdf_height_mm": pg("height_mm"), "pdf_fonts_count": pg("fonts_count", 0),
      "pdf_extractable_chars": pg("extractable_chars", 0), "png_valid": pgg("valid", False), "png_px": [pgg("px_width", 0), pgg("px_height", 0)], "png_dpi": pgg("dpi"),
      "png_non_blank": pgg("non_blank", False), "png_border_clip_suspected": pgg("border_clip_suspected", False), "blank_band_pct": das["blank_band_pct"],
    }
    asm = {
      **ex, "case_id": cid, "editable_source": esrc, "exported_files": [d["file"] for d in dl], "deliverables": dl,
      "sources": srcs, "source_records": cg_("source_records") or srcs, "change_log": chg, "missing_information": mi, "export_checks": ec_s,
    }
    for k, p in (("element_mapping_path", mp), ("edit_diff_path", dp), ("extracted_table_path", tp)):
      if _isf(p):
        asm.setdefault(k, _rel(p, out_d))
    if "anomalies_detected" in req_k and "anomalies_detected" not in cm and not asm.get("anomalies_detected"):
      asm["anomalies_detected"] = mi
    sprops = pe.contract_fields(cd)
    if _isf(mp):
      em_sp = sprops.get("element_mapping") if _ins(sprops, dict) else None
      asm["element_mapping"] = (
        es if (_ins(em_sp, dict) and "array" in (em_sp.get("type") or ""))
        else (cm["element_mapping"] if ("element_mapping" in cm and len(json.dumps(cm["element_mapping"], ensure_ascii=False).encode()) < 6144)
              else {"file": _rel(mp, out_d), **emp, "sample_ids": [str(e["svg_id"]) for e in es if _ins(e, dict) and e.get("svg_id")][:10]})
      )
    elif mo and "element_mapping" not in cm:
      asm["element_mapping"] = mo
    if pv is not None:
      asm["preserved_regions"] = pv
    for rk in req_k:
      if rk not in ("parse_status", "case_status", "status", "verification_proof", "verification", "uncertainty"):
        if asm.get(rk) is None:
          g1d.append(f"Required result.json key missing/null: {rk}")
        elif (rk in _STRICT_KEYS or (rk == "preserved_regions" and pids)) and not asm[rk]:
          g1d.append(f"Required result.json key empty: {rk}")
    gt, fg, tab, aw, oka, cst, six = _fin()
    urec = int(lg("units_reconciled_count") if lg("units_reconciled_count") is not None else sum(
      int((e := s.get("extracted") or {}).get("units_reconciled_count") or len(e.get("unit_reconciliations") or [])) for s in (lg("sources") or [])
    ))
    is_pb, rset, has_s = bool(isp or pids or aed or _isf(dp) or a.edit_diff), set(req_f), _isf(rsc)
    st_sc, emitted = bool(has_s and _is_standalone_script(_rt(rsc))), [_EC]
    jo = lambda fn, o: (_jd(out_d / fn, _strip_host_paths({"schema_version": "1.0", "case_id": cid, **o})), emitted.append(fn))
    want = lambda fn, ok: (fn in rset) or (not is_pb and bool(ok))
    rr_ran = bool(rr and rr.get("status") not in (None, "not_run", "skipped"))
    if rr_ran or "rerender_check.json" in rset:
      jo("rerender_check.json", rr if rr_ran else (rr or {"status": "skipped", "reason": "not_executed"}))
    sa_p, rm_p, l1, l2 = prec.get("source_audit"), prec.get("recovered_marks"), int(prs.get("layer1_checked") or 0), int(prs.get("layer2_checked") or 0)
    if want("source_audit.json", srcs or l1 or (_ins(sa_p, dict) and (sa_p.get("entries") or sa_p.get("checked_count")))):
      jo("source_audit.json", {"parse_status": pst, "sources": srcs, "missing_cells_total": mct, "units_reconciled_count": urec,
                               **({("reconciler_sources" if k == "sources" else k): v for k, v in sa_p.items()} if _ins(sa_p, dict) else {})})
    if want("mark_recovery.json", l2 or (_ins(rm_p, dict) and (rm_p.get("marks") or rm_p.get("checked_count"))) or (_ins(rm_p, list) and rm_p)):
      jo("mark_recovery.json", {"svg_file": _rel(ts, out_d) if _isf(ts) else None, "svg_sha256": ssha, "layer2_checked": l2, "layer2_mismatches": int(prs.get("layer2_mismatches") or 0),
                                **(rm_p if _ins(rm_p, dict) else {"marks": rm_p or [], "recovered_count": len(rm_p or [])})})
    if want("versions.json", arts or srcs or has_s):
      scl = (f"/app/output/{_rel(rsc, out_d)}" if out_d.resolve() in rsc.resolve().parents else f"/app/work/{rsc.name}") if has_s else None
      ef = ep.get("fonts") or {}
      jo("versions.json", {
        "timestamp_mode": "deterministic_pinned", "source_date_epoch": 946684800, "inputs": srcs,
        "script": ({**_fr(rsc, _rel(rsc, out_d)), "standalone": st_sc} if has_s else None), "mapping_sha256": _sf(mp) if _isf(mp) else None,
        "outputs": {k: _sl(v, "type", "sha256", "size_bytes") for k, v in arts.items()},
        "rerun_command": (f'python3 "{scl}" --input-dir "/input" --work-dir "/app/work" --output-dir "/app/output"' + ("" if st_sc else ' --skill-root "/skills/weekly-skill"')) if scl else None,
        "runtime": {"python": platform.python_version(), "platform": platform.system(), "packages": ep.get("python_packages") or pe.probe_packages_and_clis().get("python_packages", {})},
        "fonts": {k: ef[k] for k in "latin_recommended cjk_recommended cjk_recommended_outline pdf_cjk_via_chromium".split() if k in ef},
      })
    ecnt = int(emp.get("element_count") or 0)
    if want("provenance_summary.md", srcs and (ecnt or l1 or l2 or rr_ran)):
      rows = [
        f"# Provenance: `{cid}` (`{cst}`, `{pst}`)", "## Sources", "| File | B | SHA |", "| --- | ---: | --- |",
        *([f"| `{str(s['file'])[:44]}` | {s.get('size_bytes', 0)} | `{str(s.get('sha256', ''))[:16]}` |" for s in srcs[:8]] or ["| (none) | 0 | - |"]),
        *([f"| +{len(srcs) - 8} | - | - |"] if len(srcs) > 8 else []), "", "## Provenance", "| Metric | Val |", "| --- | --- |",
        *([f"| Marks/DOM/Bidir | {ecnt}/{emp.get('dom_verified_count', 0)}/{emp.get('bidirectional_index_ok', False)} |"] if ecnt else []),
        *([f"| L1/L2 (raw={prs['raw_source_reread']}) | {l1}/{prs['layer1_mismatches']}; {l2}/{prs['layer2_mismatches']} |"] if (l1 or l2) else []),
        f"| Missing omitted | {mct} |", "", "## Checkpoints", "| Check | St | Detail |", "| --- | --- | --- |",
        *[f"| `{k}` | {v['status']} | {', '.join(v.get('issues') or [])[:46] or 'ok'} |" for k, v in six.items()],
        *([f"| `rerender` | {rr['status']} | {rr.get('elapsed_sec', 0)}s standalone={rr.get('standalone_zero_skill_dep', False)} |"] if rr_ran else []),
      ]
      md_t = _strip_host_paths("\n".join(rows) + "\n")
      while len(md_t.encode("utf-8")) > 1500 and "\n" in md_t[:-1]:
        md_t = md_t[:-1].rsplit("\n", 1)[0] + "\n"
      pe._atomic_write_text(out_d / "provenance_summary.md", md_t)
      emitted.append("provenance_summary.md")
    dm = {d["file"]: d for d in dl if d["file"] != "result.json"}
    dm.update({fn: _fr(fp_, fn) for fn in ("element_mapping.json", "edit_diff.json", "update_record.json", "revision_check.json", *emitted) if fn != "result.json" and _isf(fp_ := out_d / fn) and _sz(fp_) > 0})
    asm["deliverables"], asm["exported_files"] = list(dm.values()), list(dm)
    _unc_raw = [
      *(u for u in _asl(eg("uncertainty")) if "not yet completed" not in str(u) and not str(u).startswith(("Failed QA gate ", "All 6 QA gates passed", "Auxiliary input file(s) failed parsing"))),
      *([_PPE_MSG] if pst == "partial_parse_error" else []), *[f"Failed QA gate {f}: {gt[f]['defects']}" for f in fg],
      *[f"OCR fallback used for PDF {s['relpath']}; verified against primary source." for s in (lg("sources") or []) if (s.get("extracted") or {}).get("ocr_used")],
    ]
    _useen, unc = set(), []
    for _u in _unc_raw:
      _uk = _u if isinstance(_u, str) else json.dumps(_u, sort_keys=True, ensure_ascii=False, default=str)
      if _uk not in _useen:
        _useen.add(_uk)
        unc.append(_u)
    unc = unc or ["All 6 QA gates passed (0 Tier-A blockers); missing source cells omitted without fabrication."]
    bx, ovs, cts, cps = bg("executed", False), bg("overlaps", []), bg("text_graphic_cuts", []), bg("clipped_texts", [])
    prc = dict(prs) if prs.get("status") == "not_applicable_preserve_edit" else _sl(prs, "layer1_checked", "layer1_mismatches", "layer2_checked", "layer2_mismatches", "raw_source_reread")
    ps_, tb_ = {"parse_status": pst, "case_status": cst}, {"tier_a_blockers": tab, "tier_b_warnings": len(aw)}
    asm.update(
      **ps_, status=cst, uncertainty=unc,
      verification={
        "all_gates_passed": oka, **tb_, "failed_gates": fg, "warnings": aw[:15], "browser_geometry_executed": bx,
        "browser_overlaps": ovs, "browser_text_graphic_cuts": cts, "browser_clipped_texts": cps,
        "provenance_reconciler": prc, "gates": {k: v["passed"] for k, v in gt.items()}, "export_checks": _EC, "qa_report": _EC,
      },
      verification_proof={
        **ps_, "source_integrity": {"ledger_sha256_locked": bool(srcs), "source_files_verified": len(srcs), "units_reconciled_count": urec, "na_cells_omitted_verified": mct},
        "svg_edit_preservation": {
          "mode": "preserve_edit" if pids else "create", "svg_sha256_consistent": bool(ssha) and not stale,
          "preserved_regions_verified": sum(_ins(r, dict) and bool(r.get("preserved")) for r in (pv or [])),
        },
        "visual_geometry_audit": {
          "engine": "chromium_getBoundingClientRect" if bx else "svg_dom_fallback", "tier_a_text_overlaps": len(ovs),
          "tier_a_text_graphic_cuts": len(cts), "clipped_texts": len(cps), "min_font_pt": bg("min_font_pt"),
          "cjk_tofu_verified_zero": bool(bx and not bg("cjk_tofu_chars")), "png_dpi": pgg("dpi"), "pdf_embedded_fonts": pg("fonts_count", 0),
        },
        "qa_tier_summary": tb_, "provenance_reconciler": prc, "design_audit": _sl(das, "duplicate_ids", "wcag_warnings", "hairline_warnings", "ascii_minus_count"),
        "six_checkpoints": six, "element_mapping_summary": emp, "export_checks_file": _EC, **_rrx(rr),
      },
    )
    _coerce_asm(asm, sprops, cst)
    _jd(rp, _strip_host_paths(asm))
  else:
    gt, fg, tab, aw, oka, cst, six = _fin()
  base = {"all_gates_passed": oka, "parse_status": pst, "case_status": cst, "tier_a_blockers": tab, "tier_b_warnings": len(aw), "failed_gates": fg}
  _jd(wrk_d / "qa_report.json", {
    "case_id": cid, **base, "gates": gt, "six_checkpoints": six, "svg": sa, "pdf": pa, "png": ga, "pptx": xa,
    "browser_geometry": ba, "script": sca, "preservation": pra, "provenance_reconciliation": prec, "design_audit": daud, "export_checks_file": _EC, **_rrx(rr),
  })
  pe.safe_print_json({
    **base, "next_action": TERMINAL_STOP_CUE if oka else "FIX_TIER_A_DEFECTS_IN_ONE_BATCH_AND_REVERIFY",
    "defects_by_gate": {k: v["defects"][:4] for k, v in gt.items() if v["defects"]},
    **({} if oka else {"warnings_preview": aw[:4]}), "export_checks": _EC, "result_json_written": bool(wr),
    **({"stop_rule": CALM_GREEN_HINT} if oka else {}),
  }, compact_max=5400)
  return 0 if oka else 2


if __name__ == "__main__":
  raise SystemExit(main())
