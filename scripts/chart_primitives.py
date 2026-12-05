#!/usr/bin/env python3
"""Step 2-3: Composable Matplotlib micro-primitives & zero-cairosvg SVG/PPTX CLIs (v2.5)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, ast, base64, hashlib, json, math, os, re, shutil, subprocess, tempfile, uuid, warnings, zipfile, zlib
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
  sys.path.insert(0, str(SCRIPTS_DIR))

import probe_env  # noqa: E402
from probe_env import ensure_utf8_stdio, parse_style_dict, safe_print_json, sha256_file  # noqa: E402

ensure_utf8_stdio()

SKILL_ROOT = Path(__file__).resolve().parent.parent
STYLES_PATH = SKILL_ROOT / "references" / "journal_styles.json"
SVG_NS = "http://www.w3.org/2000/svg"
XML_NS = "http://www.w3.org/XML/1998/namespace"
NOISE_LAYER_RE = re.compile(
  r"^(?:figure_1|patch_\d+|line2d_\d+|LineCollection_\d+|xtick_\d+|ytick_\d+|"
  r"text_\d+|matplotlib\.axis_\d+|AnnotationBbox_\d+|rich_text_\d+)$"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_SUP_SUB_RE = re.compile(r"[\u2070-\u209f]")
_MINUS_RE = re.compile(r"(?<![A-Za-z0-9_])-(?=\d)")
_SUP_TRANS = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")
_CJK_HINTS = tuple("yahei,simhei,simsun,wenquanyi,noto sans cjk,noto sans sc,source han,dengxian,pingfang,heiti,songti,fandol,droid sans".split(","))
_PRESET_ALIASES = {"lancet": "lancet_double_col", "ieee": "ieee_double_col", "16_9": "presentation_16_9", "slide": "presentation_16_9"}
_DEFAULT_SEM = {
  "control": "#64748B", "muted": "#94A3B8", "primary": "#0072B2", "accent": "#D55E00",
  "positive": "#009E73", "amber": "#E69F00", "text": "#111827", "subtext": "#4B5563",
  "spine": "#374151", "grid": "#E5E7EB", "card_border": "#E2E8F0", "accent_bar": "#3C5488",
}
_CMAP_CACHE: dict[str, set[int] | None] = {}
_RICH_TEXT_COUNTER = 0
_LAST_STYLE_META: dict[str, Any] = {}
__all__ = [
  "setup_journal_style", "apply_axes_style", "draw_rich_text", "annotate_stacked_above",
  "add_sig_bracket", "save_clean_svg", "fmt_minus", "wcag_text_color",
  "add_clean_colorbar", "normalize_pptx_package", "bundle_standalone_script",
]

def _jload(p) -> dict[str, Any]:
  try:
    return json.loads(Path(p).read_text(encoding="utf-8")) if (p and Path(p).is_file()) else {}
  except Exception: return {}

def _fc_env(fc) -> dict[str, str]:
  return {"FONTCONFIG_FILE": str(fc)} if (sys.platform.startswith("linux") and fc and Path(fc).is_file()) else {}

def _styles() -> dict[str, Any]: return _jload(STYLES_PATH)

def _semantic_tokens(sd=None):
  return {**_DEFAULT_SEM, **{k: str(v) for k, v in ((sd if sd is not None else _styles()).get("semantic") or {}).items() if v}}

def _get_preset(style="nature_double"):
  d = _styles(); ps, sk = d.get("presets") or {}, str(style or "nature_double").strip()
  k = _PRESET_ALIASES.get(sk, _PRESET_ALIASES.get(sk.lower(), sk))
  k = f"{k}_col" if (k not in ps and f"{k}_col" in ps) else (f"{sk.lower()}_col" if (k not in ps and f"{sk.lower()}_col" in ps) else k)
  p = dict(ps.get(k) or ps["nature_double"])
  return p, list((d.get("palettes") or {}).get(p.get("palette", "okabe_ito")) or ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7"])

def _mm_to_in(mm): return float(mm) / 25.4
def _tmp_sibling(dst): return dst.parent / f".{dst.stem}.{os.getpid()}_{uuid.uuid4().hex[:8]}.tmp{dst.suffix}"

def _unlink_q(p):
  if p is not None:
    try: p.unlink(missing_ok=True)
    except OSError: pass

def _file_sig(p):
  return ((st := p.stat()).st_mtime_ns, st.st_size) if (p is not None and p.is_file()) else None

def _stage_atomic(dst, writer):
  dst.parent.mkdir(parents=True, exist_ok=True); tmp = _tmp_sibling(dst)
  try: res = writer(tmp); os.replace(tmp, dst); return res
  finally: _unlink_q(tmp)

def _write_json_atomic(out_path, payload):
  _stage_atomic(Path(out_path), lambda t: t.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"))

def _export_meta(renderer, svg_hash, pdf_p, png_p, dpi, w, h, meta_out=None):
  m = {"renderer": renderer, "svg_sha256": svg_hash, "pdf_sha256": sha256_file(pdf_p) if (pdf_p and pdf_p.is_file()) else None, "png_sha256": sha256_file(png_p) if (png_p and png_p.is_file()) else None, "dpi": dpi, "width_mm": w, "height_mm": h}
  if meta_out is not None: _write_json_atomic(meta_out, m)
  return m

def _to_rgb_white(im):
  from PIL import Image
  if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
    rgba = im.convert("RGBA"); bg = Image.new("RGB", rgba.size, (255, 255, 255)); bg.paste(rgba, mask=rgba.split()[3]); return bg
  return im.convert("RGB")

def _composite_rgba_white_and_stamp_dpi(png_path, dpi=300):
  from PIL import Image
  with Image.open(png_path) as im:
    im.load(); out = _to_rgb_white(im); w, h = out.size; out.save(png_path, format="PNG", dpi=(dpi, dpi))
  return {"px_width": w, "px_height": h, "dpi": dpi}

def _is_cjk_font(name): return any(h in (name or "").lower() for h in _CJK_HINTS)

def _load_cmap(fp):
  if fp in _CMAP_CACHE: return _CMAP_CACHE[fp]
  cm = None
  try:
    from fontTools.ttLib import TTFont
    with TTFont(fp, lazy=True, **({"fontNumber": 0} if Path(fp).suffix.lower() in (".ttc", ".otc") else {})) as ft: cm = set((ft.getBestCmap() or {}).keys())
  except Exception: cm = None
  _CMAP_CACHE[fp] = cm; return cm

def _style_chains(rc):
  cjk_m = bool(_LAST_STYLE_META.get("cjk")) or bool(rc and _is_cjk_font(rc[0]))
  lat = list(_LAST_STYLE_META.get("latin_chain") or [f for f in rc if not _is_cjk_font(f)] or ["Arial", "DejaVu Sans"])
  if "DejaVu Sans" not in lat: lat.append("DejaVu Sans")
  return cjk_m, lat

def _chars_need_dejavu(text, fp_obj=None):
  if not text or text.isascii(): return False
  if _SUP_SUB_RE.search(text): return True
  cps = [ord(c) for c in text if ord(c) > 127 and not (0x4E00 <= ord(c) <= 0x9FFF or 0x3400 <= ord(c) <= 0x4DBF or 0x3000 <= ord(c) <= 0x303F or 0xFF00 <= ord(c) <= 0xFFEF)]
  if not cps: return False
  try:
    from matplotlib import font_manager as fm; from matplotlib.font_manager import FontProperties
    fp = fm.findfont(fp_obj or FontProperties())
    if "dejavusans" in Path(fp).name.lower(): return False
    if (pri := _load_cmap(fp)) is not None:
      if "__djv__" not in _CMAP_CACHE:
        try: _CMAP_CACHE["__djv__"] = _load_cmap(fm.findfont(FontProperties(family=["DejaVu Sans"]), fallback_to_default=False))
        except Exception: _CMAP_CACHE["__djv__"] = None
      djv = _CMAP_CACHE["__djv__"]
      return any((cp not in pri) and (djv is None or cp in djv) for cp in cps)
  except Exception: pass
  return 0x2212 in cps

def _resolve_text_font(text, fs, fw, cur, cjk_m, lat):
  has_cjk, it_sw, tf_sw, eff = bool(_CJK_RE.search(text)), False, False, list(cur)
  if cjk_m and not has_cjk and fs in ("italic", "oblique") and (not eff or eff[0].lower() not in {x.lower() for x in lat}): eff, it_sw = list(lat), True
  if not text.isascii() and (not eff or eff[0].lower() != "dejavu sans"):
    from matplotlib.font_manager import FontProperties
    if _chars_need_dejavu(text, FontProperties(family=eff, style=fs, weight=fw)):
      eff, tf_sw = (["DejaVu Sans"] if not has_cjk else ["DejaVu Sans"] + [f for f in eff if f.lower() != "dejavu sans"]), True
  return (eff if (it_sw or tf_sw) else None), it_sw, tf_sw

def _parse_svg_tree(svg_path):
  from lxml import etree
  t = etree.parse(str(svg_path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False))
  return t, t.getroot()

def fmt_minus(val_or_str: Any) -> str: return _MINUS_RE.sub("\u2212", str(val_or_str))

def _rgb_lum(col):
  if isinstance(col, str):
    s = col.strip()
    if m := re.fullmatch(r"#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", s):
      hx = "".join(c * 2 for c in m.group(1)) if len(m.group(1)) == 3 else m.group(1)
      r, g, b = (int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
      a = int(hx[6:8], 16) / 255.0 if len(hx) == 8 else 1.0
    else:
      from matplotlib.colors import to_rgba; r, g, b, a = to_rgba(s)
  else:
    vs = [float(v) for v in col]; r, g, b = vs[0], vs[1], vs[2]
    if max(r, g, b) > 1.0: r, g, b = r / 255.0, g / 255.0, b / 255.0
    a = min(1.0, max(0.0, (vs[3] / 255.0 if vs[3] > 1.0 else vs[3]) if len(vs) >= 4 else 1.0))
  lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (min(1.0, max(0.0, c * a + 1.0 - a)) for c in (r, g, b))]
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

def wcag_text_color(rgba_or_hex: Any, dark: str = "#111827", light: str = "#FFFFFF") -> str:
  lb, ld, ll = _rgb_lum(rgba_or_hex), _rgb_lum(dark), _rgb_lum(light)
  cr = lambda u, v: (max(u, v) + 0.05) / (min(u, v) + 0.05)
  return dark if cr(lb, ld) >= cr(lb, ll) else light

def add_clean_colorbar(fig, mappable, ax, label="", width="3.8%", pad="3%", symmetric_pm=False, orientation="vertical", ticks=None, fontsize=7.5):
  import matplotlib.ticker as mt; from matplotlib.colors import LogNorm; from mpl_toolkits.axes_grid1 import make_axes_locatable
  cax = make_axes_locatable(ax).append_axes("right" if orientation == "vertical" else "bottom", size=width, pad=pad)
  cb = fig.colorbar(mappable, cax=cax, orientation=orientation)
  for art in ([cb.solids] if getattr(cb, "solids", None) is not None else []) + list(cax.collections) + list(cax.patches):
    if getattr(art, "get_rasterized", lambda: False)(): art.set_rasterized(False)
  cb.outline.set_linewidth(0.5); cb.outline.set_edgecolor("#6B7280")
  if ticks is not None: cb.set_ticks(ticks)
  is_log = isinstance(getattr(mappable, "norm", None), LogNorm)
  def _f(v, _p=None):
    if not math.isfinite(v): return ""
    if is_log: return _format_log_tick(float(v))
    vr = round(float(v), 10)
    if abs(vr) < 1e-12: return "0"
    b = f"{abs(vr):.4g}"
    if "e" in b.lower(): b = _format_log_tick(abs(vr))
    return f"\u2212{b}" if vr < 0 else (f"+{b}" if symmetric_pm else b)
  cb.formatter = mt.FuncFormatter(_f); cb.update_ticks()
  cb.ax.tick_params(labelsize=fontsize, length=2.5, width=0.5, color="#6B7280", labelcolor="#111827", pad=2.5)
  if label: cb.set_label(str(label), fontsize=fontsize, color="#111827", labelpad=4.5)
  return cb

# 1 / 6
def setup_journal_style(style: str = "nature_double", cjk: bool = False, env_probe_path: str | Path | None = None) -> dict[str, Any]:
  wd = Path(env_probe_path).resolve().parent if env_probe_path else None
  probe_env.ensure_writable_mplconfig(wd)
  import matplotlib
  if matplotlib.get_backend().lower() != "agg": matplotlib.use("Agg")
  import matplotlib as mpl; from cycler import cycler
  sd = _styles(); sem, (p, pal) = _semantic_tokens(sd), _get_preset(style); cjk = bool(cjk or p.get("cjk_preferred"))
  ep = _jload(env_probe_path); fi, ee = (ep.get("fonts") or {}), (ep.get("environment") or {})
  PL, PP, FF = "playwright_launch_ok", "playwright_pdf_ok", "font_fallback_chain_"
  pw_ok, pw_pdf = (bool(ee[PL]) if PL in ee else None), (bool(ee[PP]) if PP in ee else None)
  if not fi: fi = probe_env.probe_fonts(sd, work_dir=wd)
  lat = list(dict.fromkeys(f for f in (fi.get(f"{FF}latin") or ["Arial", "DejaVu Sans"]) if f))[:4]
  if "DejaVu Sans" not in lat: lat.append("DejaVu Sans")
  ch = list(dict.fromkeys(f for f in (fi.get(f"{FF}{'cjk' if cjk else 'latin'}") or lat) if f))[:4]
  for k in ("extracted_cjk_ttf", "extracted_cjk_otf", "cjk_ttf_path"):
    if cjk and (fp := fi.get(k)) and Path(fp).is_file():
      try: from matplotlib import font_manager; font_manager.fontManager.addfont(str(fp))
      except Exception: pass
  lw, f_ax, f_tk, sp_c = float(p["line_width_axes"]), p["font_size_axis_label"], p["font_size_tick"], sem["spine"]
  f_pan = float(p.get("font_size_panel_title", p.get("font_size_title", 9.5)))
  f_sup, f_sub, f_ft = float(p.get("font_size_suptitle", max(f_pan + 2.0, 11.5))), float(p.get("font_size_subtitle", max(7.5, f_pan - 1.0))), float(p.get("font_size_footnote", 7.0))
  mpl.rcParams.update({
    "svg.fonttype": "none", "svg.hashsalt": "source-value-charts-v2.5", "pdf.fonttype": 42, "ps.fonttype": 42,
    "axes.unicode_minus": True, "mathtext.default": "regular", "font.family": "sans-serif", "font.sans-serif": ch,
    "font.size": f_ax, "axes.titlesize": f_pan, "figure.titlesize": f_sup, "figure.titleweight": "bold",
    "axes.labelsize": f_ax, "axes.labelpad": 7.0 if cjk else 5.0, "axes.edgecolor": sp_c, "axes.labelcolor": sem["text"], "text.color": sem["text"],
    "xtick.labelsize": f_tk, "ytick.labelsize": f_tk, "xtick.color": sp_c, "ytick.color": sp_c,
    "xtick.major.size": 3.0, "ytick.major.size": 3.0, "xtick.major.width": lw, "ytick.major.width": lw,
    "axes.linewidth": lw, "axes.spines.top": False, "axes.spines.right": False, "axes.axisbelow": True,
    "grid.color": sem["grid"], "grid.linewidth": 0.5, "grid.alpha": 0.8, "legend.fontsize": p["font_size_legend"],
    "legend.frameon": False, "hatch.linewidth": 0.45, "lines.linewidth": float(p.get("line_width_data", 1.5)),
    "errorbar.capsize": float(p.get("capsize", 2.5)), "axes.prop_cycle": cycler(color=pal),
    "savefig.dpi": p["dpi"], "savefig.facecolor": "white", "figure.facecolor": "white", "axes.facecolor": "white", "text.parse_math": False,
  })
  cjk_chr, fc = bool(cjk and fi.get("pdf_cjk_via_chromium")), fi.get("fontconfig_file")
  _LAST_STYLE_META.clear()
  _LAST_STYLE_META.update({"cjk": cjk, "font_chain": list(ch), "latin_chain": list(lat), "latin_recommended": fi.get("latin_recommended"), "cjk_recommended": fi.get("cjk_recommended"), "pdf_cjk_via_chromium": cjk_chr, "fontconfig_file": fc, "playwright_launch_ok": pw_ok, "playwright_pdf_ok": pw_pdf})
  return {"preset": p, "palette": pal, "semantic": sem, "font_size_suptitle": f_sup, "font_size_panel_title": f_pan, "font_size_subtitle": f_sub, "font_size_footnote": f_ft, "font_chain": ch, "latin_chain": lat, "cjk": cjk, "mm_to_in": _mm_to_in, "linespacing": 1.5, "cjk_pdf_via_chromium": cjk_chr, "fontconfig_file": fc}

# 2 / 6
def apply_axes_style(ax, *, panel_label=None, title=None, gid=None, xlabel=None, ylabel=None, grid_y=False, grid_x=False, refline_y=None, label_x_pt=None):
  import matplotlib as mpl; from matplotlib.transforms import offset_copy
  has_tr = False
  for sp in ("top", "right"):
    if sp in ax.spines: ax.spines[sp].set_visible(False); has_tr = True
  try: ax.tick_params(**({"direction": "out", "top": False, "right": False} if has_tr else {"direction": "out"}))
  except Exception: pass
  if grid_y or grid_x: ax.set_axisbelow(True); ax.grid(axis=("both" if grid_y and grid_x else ("y" if grid_y else "x")), color="#E5E7EB", linewidth=0.5, zorder=0)
  if refline_y is not None: ax.axhline(refline_y, color="#9CA3AF", linewidth=0.8, linestyle="--", zorder=1)
  if gid: ax.set_gid(str(gid))
  if xlabel is not None: ax.set_xlabel(xlabel)
  if ylabel is not None: ax.set_ylabel(ylabel)
  if title: ax.set_title(title, pad=7, loc="left", fontweight="medium", color="#1F2937", linespacing=1.5)
  if panel_label:
    rl = str(panel_label)
    if label_x_pt is None:
      try: my = max((sum(2 if _CJK_RE.match(c) else 1 for c in t.get_text().strip()) for t in ax.get_yticklabels() if t.get_text().strip()), default=0)
      except Exception: my = 0
      x_off = -min(28.0 if my < 8 else min(46.0, 28.0 + (my - 7) * 3.5), max(10.0, ax.get_position().x0 * float(ax.figure.get_figwidth()) * 72.0 - 6.0))
    else: x_off = float(label_x_pt)
    lbl = ax.text(0.0, 1.0, rl, transform=offset_copy(ax.transAxes, fig=ax.figure, x=x_off, y=7.0, units="points"), fontsize=max(10.0, float(mpl.rcParams.get("axes.titlesize", 9.5)) + 1.0), fontweight="bold", va="baseline", ha="left", color="#111827")
    slug, h8 = re.sub(r"[^A-Za-z0-9]+", "_", rl).strip("_"), hashlib.sha1(rl.encode()).hexdigest()[:8]
    lbl.set_gid(f"panel_label_{f'u_{h8}' if not slug else (f'{slug}_{h8[:6]}' if any(ord(c) > 127 for c in rl) else slug)}")
  return ax

# 3 / 6
def draw_rich_text(target, x, y, segments, fontsize=9.0, ha="center", va="center", coords=None, color="#111827", zorder=6, **kwargs):
  global _RICH_TEXT_COUNTER
  import matplotlib as mpl; from matplotlib.offsetbox import AnnotationBbox, HPacker, TextArea, VPacker
  _RICH_TEXT_COUNTER += 1
  cg, lsp = kwargs.pop("gid", None), float(kwargs.pop("linespacing", 1.4))
  bb, co, ro, pk, al = (kwargs.pop(k, None) for k in ("bbox", "clip_on", "rotation", "pad", "alpha"))
  gid = f"rich_text_{_RICH_TEXT_COUNTER}__{cg}" if cg else f"rich_text_{_RICH_TEXT_COUNTER}"
  rc = list(mpl.rcParams.get("font.sans-serif") or ["Arial", "DejaVu Sans"]); cjk_m, lat = _style_chains(rc); ls = [[]]
  for seg in segments:
    ts, sd = (seg, {}) if isinstance(seg, str) else (str(seg[0]), dict(seg[1] or {}))
    for pi, part in enumerate(ts.split("\n")):
      if pi > 0: ls.append([])
      if part != "": ls[-1].append((part, sd))
  if len(ls) > 1 and not ls[-1]: ls.pop()
  rot = None
  if ro is not None and len(ls) <= 1:
    try:
      if (rv := float(ro)) % 360.0 != 0.0: rot = rv
    except (TypeError, ValueError): pass
  def _row(rs):
    ch = []
    for part, sd in (rs or [(" ", {})]):
      fs = "italic" if sd.get("italic") else sd.get("fontstyle", sd.get("style", "normal"))
      fw = "bold" if sd.get("bold") else sd.get("fontweight", sd.get("weight", "normal"))
      tp = {"fontsize": sd.get("fontsize", fontsize), "color": sd.get("color", color), "fontstyle": fs, "fontweight": fw, **({"rotation": rot} if rot is not None else {})}
      if fam := sd.get("fontfamily", sd.get("family")): tp["fontfamily"] = fam
      elif nf := _resolve_text_font(part, fs, fw, rc, cjk_m, lat)[0]: tp["fontfamily"] = nf
      ch.append(TextArea(part, textprops=tp))
    if rot is not None and len(ch) > 1 and (rd := int(round(rot)) % 360) in (90, 270) and abs((rot % 360.0) - rd) < 1e-3:
      return VPacker(children=(list(reversed(ch)) if rd == 90 else ch), align="center", pad=0.0, sep=0.0)
    return HPacker(children=ch, align="baseline", pad=0.0, sep=0.0)
  pkr = _row(ls[0] if ls else []) if len(ls) <= 1 else VPacker(children=[_row(r) for r in ls], align=(ha if ha in ("left", "center", "right") else "center"), pad=0.0, sep=max(1.5, float(fontsize) * max(0.2, lsp - 1.1)))
  ifg, ub = hasattr(target, "transFigure") and not hasattr(target, "transData"), isinstance(bb, dict) and bool(bb)
  ab = AnnotationBbox(pkr, (x, y), xycoords=(coords if coords is not None else (target.transFigure if ifg else "axes fraction")), box_alignment=({"left": 0.0, "center": 0.5, "right": 1.0}.get(ha, 0.5), {"bottom": 0.0, "baseline": 0.0, "center": 0.5, "top": 1.0}.get(va, 0.5)), frameon=ub, pad=float(pk if pk is not None else (0.22 if ub else 0.0)), zorder=zorder, **({"bboxprops": dict(bb)} if ub else {}))
  if co is not None: ab.set_clip_on(bool(co))
  if al is not None: ab.set_alpha(float(al))
  ab.set_gid(gid); target.add_artist(ab); return ab

# 4 / 6
def annotate_stacked_above(ax, x, y_top, lines, base_pt=4.0, step_pt: float | None = 10.5, halo=True, zorder=6, fontsize=8.0, color="#111827", **kwargs):
  from matplotlib.transforms import offset_copy
  ll = [lines] if isinstance(lines, str) else [str(s) for s in lines if str(s).strip()]
  eff = max(float(10.5 if step_pt is None else step_pt), float(fontsize) * (1.45 if any(_CJK_RE.search(s) for s in ll) else 1.28))
  bb = {"boxstyle": "round,pad=0.12", "facecolor": "white", "alpha": 0.96, "edgecolor": "none"} if halo else None
  return [ax.text(x, y_top, s, transform=offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(base_pt) + i * eff, units="points"), fontsize=fontsize, color=color, zorder=zorder, **{"ha": "center", "va": "bottom", "linespacing": 1.5, **({"bbox": bb} if bb else {}), **kwargs}) for i, s in enumerate(ll)]

# 5 / 6
def add_sig_bracket(ax, x1, x2, y, text, h_pt=4.0, text_offset_pt=2.5, fontsize=8.0, color="#111827", lw=0.85, zorder=5):
  from matplotlib.transforms import offset_copy
  tr_top = offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(h_pt), units="points")
  tr_txt = offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(h_pt) + float(text_offset_pt), units="points")
  line = ax.plot([x1, x2], [y, y], transform=tr_top, color=color, lw=lw, clip_on=False, zorder=zorder)[0]
  ticks = [ax.annotate("", xy=(xi, y), xytext=(0.0, float(h_pt)), xycoords="data", textcoords="offset points", arrowprops={"arrowstyle": "-", "lw": lw, "color": color, "shrinkA": 0, "shrinkB": 0}, annotation_clip=False, zorder=zorder) for xi in (x1, x2)]
  txt = ax.text(0.5 * (x1 + x2), y, str(text), transform=tr_txt, ha="center", va="bottom", fontsize=fontsize, color=color, zorder=zorder + 1, bbox={"boxstyle": "round,pad=0.12", "facecolor": "white", "alpha": 0.92, "edgecolor": "none"})
  return {"line": line, "ticks": ticks, "text": txt}

def _text_xy(tn):
  def _pf(s):
    try: return float(s.split()[0]) if s and s.strip() else None
    except ValueError: return None
  x, y, tf, n = _pf(tn.get("x")), _pf(tn.get("y")), tn.get("transform") or "", r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
  if (x is None or y is None) and (m := (re.search(rf"translate\(\s*({n})(?:[\s,]+({n}))?\s*\)", tf) or re.search(rf"rotate\(\s*{n}[\s,]+({n})[\s,]+({n})\s*\)", tf))):
    x, y = (_pf(m.group(1)) if x is None else x), (_pf(m.group(2) or "0") if y is None else y)
  return (x or 0.0, y or 0.0)

def _merge_rich_text_groups(root):
  from lxml import etree
  _fs, merged, sn, xa = (lambda d: "; ".join(f"{k}: {v}" for k, v in d.items() if v)), 0, f"{{{SVG_NS}}}", {f"{{{XML_NS}}}space": "preserve"}
  for g in root.xpath(".//*[local-name()='g' and starts-with(@id, 'rich_text_')]"):
    tns = [t for t in g.xpath(".//*[local-name()='text']") if isinstance(t.tag, str)]
    if not tns: continue
    r90 = len(tns) > 1 and all(re.search(r"rotate\(\s*(?:-90|\+?270)(?:\.0+)?(?:\s|,|\))", t.get("transform") or "") for t in tns)
    r27 = (not r90) and len(tns) > 1 and all(re.search(r"rotate\(\s*(?:\+?90|-270)(?:\.0+)?(?:\s|,|\))", t.get("transform") or "") for t in tns)
    rv, lines = (r90 or r27), []
    for tn in (sorted(tns, key=lambda t: (-_text_xy(t)[1] if r90 else _text_xy(t)[1])) if rv else tns):
      kv = _text_xy(tn)[0 if rv else 1]
      if lines and abs(kv - lines[-1][0]) <= 1.5: lines[-1][1].append(tn)
      else: lines.append((kv, [tn]))
    built = []
    for _, rn in lines:
      f0 = rn[0]; bs = parse_style_dict(f0.get("style") or "")
      bs.pop("font-style", None); bs.pop("font-weight", None)
      if "font" in bs: bs["font"] = re.sub(r"\b(?:italic|oblique|bold|bolder|lighter|\d{3})\b\s*", "", bs["font"], flags=re.I).strip()
      bs["text-anchor"] = "start"
      nt = etree.Element(f"{sn}text", {**xa, **{a: f0.get(a) for a in ("x", "y") if f0.get(a) is not None}, "style": _fs(bs)})
      tfs, cur = [], f0.getparent()
      while cur is not None and cur is not g:
        if isinstance(cur.tag, str) and cur.get("transform"): tfs.append(cur.get("transform"))
        cur = cur.getparent()
      tfs.reverse()
      if f0.get("transform"): tfs.append(f0.get("transform"))
      if tfs: nt.set("transform", " ".join(tfs))
      for tn in rn:
        if not (raw := "".join(tn.itertext())): continue
        ts = etree.SubElement(nt, f"{sn}tspan", xa); st = parse_style_dict(tn.get("style") or "")
        tst = {p: st[p] for p in ("font", "font-family", "font-size", "font-style", "font-weight", "fill") if p in st}
        for a in ("font-style", "font-weight", "font-size", "fill"):
          if tn.get(a) and a not in tst: tst[a] = tn.get(a)
        if "font-style" not in tst: tst["font-style"] = "italic" if any(k in tst.get("font", "").lower() for k in ("italic", "oblique")) else "normal"
        if tst: ts.set("style", _fs(tst))
        ts.text = raw
      if len(nt): built.append(nt)
    if not built: continue
    for ch in list(g):
      if isinstance(ch.tag, str) and (ch.tag.endswith("}text") or ch.tag == "text" or ch.xpath(".//*[local-name()='text']")): g.remove(ch)
    for nt in built: g.append(nt)
    if "__" in (gv := g.get("id") or ""): g.set("id", gv.split("__", 1)[1])
    merged += 1
  return merged

def _sanitize_svg_glyph_fonts(root):
  try: from matplotlib.font_manager import FontProperties
  except Exception: return 0
  fixed = 0
  for el in root.xpath(".//*[local-name()='text' or local-name()='tspan']"):
    if not isinstance(el.tag, str): continue
    raw = (el.text or "") if (el.tag.endswith("}tspan") or len(el)) else "".join(el.itertext())
    if not raw or ("\u2212" not in raw and not _SUP_SUB_RE.search(raw)): continue
    st = parse_style_dict(el.get("style") or "")
    rf = st.get("font-family") or el.get("font-family") or (m.group(1) if (m := re.search(r"\d+(?:\.\d+)?(?:px|pt|em|rem|%)(?:\s*/\s*[\d.a-z%]+)?\s+(.+)$", st.get("font") or "", re.I)) else "")
    fams = [x.strip().strip("'\"") for x in rf.split(",") if x.strip()]
    if not fams or fams[0].lower() == "dejavu sans" or not _chars_need_dejavu(raw, FontProperties(family=fams)): continue
    val = ", ".join(["'DejaVu Sans'"] + [f"'{x}'" if " " in x else x for x in fams if x.lower() != "dejavu sans"])
    if "font-family" in st or "font" in st or not el.get("font-family"):
      st.pop("font-family", None); st["font-family"] = val; el.set("style", "; ".join(f"{k}: {v}" for k, v in st.items() if v))
    else: el.set("font-family", val)
    fixed += 1
  return fixed

def _format_log_tick(val, base=10.0):
  if not math.isfinite(val): return ""
  if val == 0.0: return "0"
  sgn, av = ("−" if val < 0 else ""), abs(val)
  if abs(base - 10.0) < 1e-6:
    if 1e-2 * (1.0 - 1e-9) <= av <= 1e4 * (1.0 + 1e-9): return f"{sgn}{av:.6g}"
    exp = math.floor(math.log10(av) + 1e-12); mant = av / (10.0 ** exp)
    if abs(mant - 10.0) < 1e-6: exp, mant = exp + 1, 1.0
    sup = str(exp).translate(_SUP_TRANS)
    return f"{sgn}10{sup}" if abs(mant - 1.0) < 1e-6 else f"{sgn}{mant:.3g}×10{sup}"
  eb = round(math.log(av, base))
  if abs(av - base ** eb) / max(av, 1e-30) < 1e-6:
    return f"{sgn}{av:.6g}" if (1e-2 <= av <= 1e4 and abs(av - round(av, 4)) < 1e-6) else f"{sgn}{base:g}{str(eb).translate(_SUP_TRANS)}"
  return f"{sgn}{av:.4g}"

def _sanitize_log_axes(fig):
  import matplotlib.ticker as mt
  class _SafeMinor(mt.Formatter):
    def __init__(self, o, b=10.0): self._o, self._b = o, b
    def set_axis(self, a): super().set_axis(a); self._o.set_axis(a)
    def set_locs(self, locs=None): super().set_locs(locs); self._o.set_locs(locs)
    def __call__(self, x, pos=None): return _format_log_tick(x, self._b) if self._o(x, pos) else ""
  lfmts, n = (mt.LogFormatterSciNotation, mt.LogFormatterMathtext), 0
  for ax in list(fig.axes):
    for axis in (ax.xaxis, ax.yaxis):
      try: sc = axis.get_scale()
      except Exception: continue
      maj, minf = axis.get_major_formatter(), axis.get_minor_formatter()
      if sc in ("log", "symlog") or isinstance(maj, lfmts):
        if isinstance(maj, lfmts): b = float(getattr(maj, "_base", 10.0) or 10.0); axis.set_major_formatter(mt.FuncFormatter(lambda v, pos=None, _b=b: _format_log_tick(v, _b))); n += 1
        if isinstance(minf, lfmts): axis.set_minor_formatter(_SafeMinor(minf, float(getattr(minf, "_base", 10.0) or 10.0))); n += 1
      elif isinstance(maj, mt.ScalarFormatter) and getattr(maj, "_useMathText", False): maj.set_useMathText(False); n += 1
  return n

def _unrasterize_colorbars(fig):
  n, q, seen = 0, list(fig.axes), set()
  while q:
    ax = q.pop(0)
    if id(ax) in seen: continue
    seen.add(id(ax)); q.extend(getattr(ax, "child_axes", ()) or ())
    cb = getattr(ax, "_colorbar", None)
    for art in ([cb.solids] if (cb is not None and getattr(cb, "solids", None) is not None) else []) + list(ax.collections) + list(ax.patches):
      if (cb is not None or ax.get_label() == "<colorbar>" or type(art).__name__ in ("QuadMesh", "PolyCollection")) and getattr(art, "get_rasterized", lambda: False)(): art.set_rasterized(False); n += 1
  return n

def _sanitize_figure_texts(fig):
  import matplotlib as mpl; from matplotlib.text import Text
  rc = list(mpl.rcParams.get("font.sans-serif") or ["Arial", "DejaVu Sans"]); cjk_m, lat = _style_chains(rc)
  nodes, q, ax_seen = list(fig.findobj(Text)), list(fig.axes), set()
  while q:
    ax = q.pop(0)
    if id(ax) in ax_seen: continue
    ax_seen.add(id(ax)); q.extend(getattr(ax, "child_axes", ()) or ())
    if (lg := ax.get_legend()) is not None: nodes.extend(lg.get_texts())
    for axis in (ax.xaxis, ax.yaxis):
      nodes.append(axis.get_offset_text())
      for tk in list(axis.get_major_ticks()) + list(axis.get_minor_ticks()): nodes.extend((tk.label1, tk.label2))
  it_n = tf_n = 0; seen_t = set()
  for txt in nodes:
    if txt is None or id(txt) in seen_t: continue
    seen_t.add(id(txt))
    if not (s := txt.get_text()): continue
    if "\n" in s and float(txt.get_linespacing() if hasattr(txt, "get_linespacing") else getattr(txt, "_linespacing", 1.2)) <= 1.26: txt.set_linespacing(1.42)
    fams = txt.get_fontfamily()
    cur = list(dict.fromkeys(x for f in (fams if isinstance(fams, (list, tuple)) else [fams]) for x in (rc if str(f or "").strip().lower() in ("sans-serif", "sans") else ([str(f).strip()] if str(f or "").strip() else [])))) or rc
    nf, it_sw, tf_sw = _resolve_text_font(s, txt.get_fontstyle(), str(txt.get_fontweight()), cur, cjk_m, lat)
    if nf: txt.set_fontfamily(nf)
    it_n, tf_n = it_n + int(it_sw), tf_n + int(tf_sw)
  return {"italic_latin_fixed": it_n, "tofu_guard_fixed": tf_n}

def _audit_live_axes(fig):
  warns = []
  try: from matplotlib.container import BarContainer; from matplotlib.patches import Rectangle
  except Exception: return warns
  def _fnums(seq):
    res = []
    for v in seq:
      try:
        if math.isfinite(fv := float(v)): res.append(fv)
      except (TypeError, ValueError): pass
    return res
  for idx, ax in enumerate(list(fig.axes)):
    if ax.get_label() == "<colorbar>" or getattr(ax, "_colorbar", None) is not None: continue
    try:
      x0, x1 = ax.get_xlim(); y0, y1 = ax.get_ylim()
      xmin, xmax, ymin, ymax = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
      if not all(math.isfinite(v) for v in (xmin, xmax, ymin, ymax)): continue
      xtol, ytol = 0.02 * max(xmax - xmin, 1e-12), 0.02 * max(ymax - ymin, 1e-12)
      aid, bars, out = ax.get_gid() or ax.get_label() or f"axes_{idx + 1}", [], False
      for c in ax.containers:
        if not isinstance(c, BarContainer): continue
        horiz = getattr(c, "orientation", "vertical") == "horizontal"
        for p in c.patches:
          if not isinstance(p, Rectangle) or not p.get_visible(): continue
          if math.isfinite(tip := (p.get_x() + p.get_width()) if horiz else (p.get_y() + p.get_height())):
            if not horiz: bars.append(tip)
            if (tip > xmax + xtol or tip < xmin - xtol) if horiz else (tip > ymax + ytol or tip < ymin - ytol): out = True
      if bars and min(bars) > 0 and ymin > 0 and ax.get_yscale() not in ("log", "symlog"): warns.append(f"{aid}: non-zero bar baseline (ymin={ymin:.4g} > 0)")
      if not out:
        for ln in ax.lines:
          if not ln.get_visible() or ln.get_transform() != ax.transData: continue
          if any(v < xmin - xtol or v > xmax + xtol for v in _fnums(ln.get_xdata(orig=False))) or any(v < ymin - ytol or v > ymax + ytol for v in _fnums(ln.get_ydata(orig=False))): out = True; break
      if out: warns.append(f"{aid}: data point/bar tip outside_axis (>2% beyond axis limits)")
    except Exception: continue
  return warns

def write_element_mapping(out_path, elements, *, svg_file="", svg_sha256="", total_svg_groups=0, svg_layers=None, rich_text_groups_merged=0, dom_verified_count=None, extra_metadata=None) -> dict[str, Any]:
  elems, c2m, m2c = list(elements or []), {}, {}
  for el in elems:
    if not isinstance(el, dict) or not (sid := str(el.get("svg_id") or "").strip()): continue
    rr = el.get("source_refs")
    refs = [str(r).strip() for r in rr if str(r).strip()] if isinstance(rr, list) else ([str(el["source_ref"]).strip()] if el.get("source_ref") else [])
    if not refs:
      pfx = [str(el[k]).strip() for k in ("source_file", "source_sheet", "sheet") if not (k == "sheet" and el.get("source_sheet")) and el.get(k) is not None and str(el[k]).strip()]
      sfx = [f"col={str(el['source_col']).strip()}"] if el.get("source_col") is not None and str(el["source_col"]).strip() else []
      rws = [str(r).strip() for r in (el.get("source_rows") if isinstance(el.get("source_rows"), (list, tuple)) else ()) if r is not None and str(r).strip()]
      if el.get("source_row") is not None and (sr := str(el["source_row"]).strip()) and sr not in rws: rws.insert(0, sr)
      pts = [*pfx, *sfx] or ([f"entity={str(el['entity']).strip()}"] if el.get("entity") is not None else [])
      refs = [":".join([*pfx, f"row={r}", *sfx]) for r in rws] if rws else ([":".join(pts)] if pts else [])
    for ref in refs:
      if sid not in (ms := c2m.setdefault(ref, [])): ms.append(sid)
      if ref not in (cs := m2c.setdefault(sid, [])): cs.append(ref)
  matched = int(dom_verified_count) if dom_verified_count is not None else sum(1 for e in elems if isinstance(e, dict) and e.get("dom_verified"))
  pl = {"schema_version": "2.0", "svg_file": svg_file, "svg_sha256": svg_sha256, "total_svg_groups": int(total_svg_groups), "svg_layers": list(svg_layers or []), "rich_text_groups_merged": int(rich_text_groups_merged), "binding_count": len(elems), "dom_verified_count": matched, "elements": elems, "cell_to_marks": c2m, "mark_to_cells": m2c}
  if extra_metadata: pl["metadata"] = extra_metadata
  if out_path is not None: _write_json_atomic(out_path, pl)
  return pl

_SKIP_LY = frozenset(("defs", "clippath", "mask", "metadata", "style", "symbol", "pattern"))
_VEC_LY = frozenset(("path", "rect", "circle", "ellipse", "polygon", "polyline", "line", "use"))
_PDF_DT_RE = re.compile(rb"/(CreationDate|ModDate)\s*\((D:[^)]{6,32})\)")
_PDF_ID_RE = re.compile(rb"/ID\s*\[\s*<([0-9A-Fa-f]{16,64})>\s*<([0-9A-Fa-f]{16,64})>\s*\]")
_PDF_XMP_RE = re.compile(rb"(<xmp:(Create|Modify|Metadata)Date>)([^<]{6,40})(</xmp:\2Date>)")
_BUNDLE_MARK = "# SVC_STANDALONE_BUNDLE_V1"
_BDEPS = {"probe_env": (), "extract_source": ("probe_env",), "chart_primitives": ("probe_env",), "svg_edit_guard": ("probe_env", "chart_primitives"), "provenance_reconciler": ("probe_env", "svg_edit_guard")}

def _tag_semantic_layers(root) -> dict[str, int]:
  LL, LA, LB, LD = "layer-legend", "layer-axes", "layer-labels", "layer-data"
  cnt = {LL: 0, LA: 0, LB: 0, LD: 0}
  ln = lambda n: n.tag.rsplit("}", 1)[-1].lower() if isinstance(n.tag, str) else ""
  def _m(el, ly): el.set("data-layer", ly); cnt[ly] += 1
  def _w(nd, fr=False):
    for el in nd:
      if not (tg := ln(el)) or tg in _SKIP_LY: continue
      gl = (el.get("id") or "").lower()
      bd = any(el.get(a) is not None for a in ("data-mapping-id", "data-value", "data-source-file"))
      if tg == "g":
        if gl == "legend" or gl.startswith(("legend_", "legend-")): _m(el, LL); continue
        if gl.startswith(("matplotlib.axis_", "xtick_", "ytick_", "grid_", "spine_")) or gl in ("grid", "spines"): _m(el, LA); continue
        if gl.startswith(("text_", "rich_text_", "panel_label_", "annotationbbox_")): _m(el, LB); continue
        if bd: _m(el, LD); continue
        ct = [ln(c) for c in el if isinstance(c.tag, str)]
        if "text" in ct: _m(el, LB); continue
        if "g" in ct: _w(el, gl == "figure_1"); continue
        if fr and gl == "patch_1": continue
        if gl.startswith("patch_") and not el.xpath(".//*[@clip-path]") and (ps := [c for c in el if ln(c) == "path"]) and all(parse_style_dict(c.get("style") or "").get("fill", c.get("fill") or "").lower() in ("", "none", "#ffffff", "#fff", "white") for c in ps):
          _m(el, LA); continue
        if any(t in _VEC_LY for t in ct): _m(el, LD)
      elif bd: _m(el, LD)
      elif tg == "text": _m(el, LB)
      elif tg in _VEC_LY and not fr: _m(el, LD)
  _w(root); return cnt

def _normalize_pdf_file(pdf_path: str | Path) -> bool:
  p = Path(pdf_path)
  if not p.is_file(): return False
  raw = p.read_bytes()
  def _rd(m):
    n, s, t, d0 = len(m.group(2)), m.start(), m.group(0), b"D:20000101000000"
    r = d0 + b"Z" if n == 17 else (d0[:n] if n <= 16 else ((d0 + b"+00'00'")[:n] if n in (19, 20, 22, 23) else (d0 + b"+00'00'" + b" " * (n - 23) if n > 23 else d0 + b"Z" + b" " * (n - 17))))
    return t[:m.start(2) - s] + r + t[m.end(2) - s:]
  def _ri(m):
    s, t = m.start(), m.group(0)
    return t[:m.start(1) - s] + b"0" * len(m.group(1)) + t[m.end(1) - s:m.start(2) - s] + b"0" * len(m.group(2)) + t[m.end(2) - s:]
  def _rx(m):
    o, n, b0 = m.group(3), len(m.group(3)), b"2000-01-01T00:00:00"
    r = b0 + b"Z" if n == 20 else (b0 + b"+00:00" if n == 25 else (b0[:n] if n <= 19 else (b0 + b"." + b"0" * (n - 21) + b"Z" if o.endswith(b"Z") and n >= 22 else (b0 + b"." + b"0" * (n - 26) + b"+00:00" if (b"+" in o[-6:] or b"-" in o[-6:]) and n >= 27 else b0 + b"Z" + b" " * (n - 20)))))
    return m.group(1) + r + m.group(4)
  out = _PDF_XMP_RE.sub(_rx, _PDF_ID_RE.sub(_ri, _PDF_DT_RE.sub(_rd, raw)))
  if len(out) != len(raw) or out == raw: return False
  _stage_atomic(p, lambda t: t.write_bytes(out)); return True

def bundle_standalone_script(script_path: str | Path, out_path: str | Path | None = None, *, skill_root: str | Path | None = None) -> dict[str, Any]:
  sp, dst = Path(script_path), Path(out_path) if (out_path is not None and str(out_path)) else Path(script_path)
  src = sp.read_text("utf-8").replace("\r\n", "\n")
  def _cp():
    if dst.resolve() != sp.resolve(): _stage_atomic(dst, lambda t: t.write_text(src, "utf-8", newline="\n"))
  if _BUNDLE_MARK in src: _cp(); return {"bundled": True, "already_standalone": True, "out": str(dst)}
  tr, fnd = ast.parse(src), set()
  for n in ast.walk(tr):
    if isinstance(n, ast.Import): fnd.update(t for a in n.names for t in a.name.split(".") if t in _BDEPS)
    elif isinstance(n, ast.ImportFrom):
      m = (n.module or "").split("."); fnd.update(t for t in m if t in _BDEPS)
      if m[-1] == "scripts": fnd.update(a.name for a in n.names if a.name in _BDEPS)
    elif isinstance(n, ast.Constant) and isinstance(n.value, str): fnd.update(k for k in _BDEPS if f"{k}.py" in n.value or n.value == k)
  if not fnd: _cp(); return {"bundled": False, "already_standalone": False, "modules": [], "out": str(dst)}
  q = list(fnd)
  while q:
    for d in _BDEPS.get(q.pop(), ()):
      if d not in fnd: fnd.add(d); q.append(d)
  sr = Path(skill_root).resolve() if skill_root else SKILL_ROOT
  fls = {f"scripts/{m}.py": p.read_text("utf-8") for m in sorted(fnd) if (p := sr / "scripts" / f"{m}.py").is_file()}
  if (jp := sr / "references" / "journal_styles.json").is_file(): fls["references/journal_styles.json"] = jp.read_text("utf-8")
  blob = base64.b64encode(zlib.compress(json.dumps(fls, ensure_ascii=False, sort_keys=True).encode(), 9)).decode("ascii")
  hdr = (
    f"{_BUNDLE_MARK}\nimport atexit as _a,base64 as _b,importlib.util as _u,json as _j,os as _o,shutil as _h,sys as _s,tempfile as _t,zlib as _z\n"
    "_s.dont_write_bytecode=True\ndef _sb(x):\n"
    "  d=_t.mkdtemp(prefix='svc_rt_');_a.register(_h.rmtree,d,True);m={};sf=_u.spec_from_file_location\n"
    "  for r,c in _j.loads(_z.decompress(_b.b64decode(x)).decode()).items():\n"
    "    p=_o.path.join(d,*r.split('/'));_o.makedirs(_o.path.dirname(p),exist_ok=True)\n"
    "    with open(p,'w',encoding='utf-8',newline='\\n') as f:f.write(c)\n"
    "    if r.startswith('scripts/')and r.endswith('.py'):m[r[8:-3]]=p\n"
    "  _o.environ['SKILL_ROOT']=d;sd=_o.path.join(d,'scripts')\n"
    "  if sd not in _s.path:_s.path.insert(0,sd)\n"
    "  class _F:\n    find_spec=lambda self,n,p=None,t=None:sf(n,m[n])if n in m else None\n"
    "  _s.meta_path.insert(0,_F())\n"
    f"_sb({blob!r});del _a,_b,_u,_j,_o,_h,_s,_t,_z,_sb\n"
  )
  lns, ins = src.splitlines(keepends=True), 0
  for i in range(min(2, len(lns))):
    if (i == 0 and lns[i].startswith("#!")) or (lns[i].lstrip().startswith("#") and re.search(r"coding[:=]\s*[-\w.]+", lns[i])): ins = i + 1
  for i, n in enumerate(tr.body):
    el = n.end_lineno or n.lineno
    if i + 1 < len(tr.body) and tr.body[i + 1].lineno <= el: break
    if (i == 0 and isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)) or (isinstance(n, ast.ImportFrom) and n.module == "__future__"): ins = max(ins, el)
    else: break
  pre = "".join(lns[:ins])
  out = pre + ("\n" if pre and not pre.endswith("\n") else "") + hdr + "".join(lns[ins:])
  ast.parse(out); _stage_atomic(dst, lambda t: t.write_text(out, "utf-8", newline="\n"))
  return {"bundled": True, "already_standalone": False, "modules": sorted(fnd), "files": sorted(fls), "payload_bytes": len(blob), "out": str(dst)}

# 6 / 6
def save_clean_svg(
  fig, out_svg, *, out_pdf=None, out_png=None, dpi=300, group_renames=None, element_bindings=None,
  mapping_out=None, env_probe_path=None, extra_metadata=None, bbox_inches=None, meta_out=None, standalone_script=None,
) -> dict[str, Any]:
  sp, pp, gp = Path(out_svg), (Path(out_pdf) if out_pdf else None), (Path(out_png) if out_png else None)
  for p in (sp, pp, gp):
    if p is not None: p.parent.mkdir(parents=True, exist_ok=True)
  ep = _jload(env_probe_path); fm, em = ep.get("fonts") or _LAST_STYLE_META, ep.get("environment") or {}; fc = fm.get("fontconfig_file")
  apw = (em.get("playwright_launch_ok", _LAST_STYLE_META.get("playwright_launch_ok")) is not False) and (pp is None or em.get("playwright_pdf_ok", _LAST_STYLE_META.get("playwright_pdf_ok")) is not False)
  _unrasterize_colorbars(fig); _sanitize_log_axes(fig)
  with warnings.catch_warnings(): warnings.filterwarnings("ignore", message=r"Glyph .* missing from font"); fig.canvas.draw()
  lw = _audit_live_axes(fig); _sanitize_figure_texts(fig)
  import matplotlib as mpl
  kw = {"facecolor": fig.get_facecolor(), **({"bbox_inches": bbox_inches} if bbox_inches is not None else {})}
  def _bs(t):
    with mpl.rc_context({"svg.hashsalt": mpl.rcParams.get("svg.hashsalt") or "source-value-charts-v2.5"}):
      fig.savefig(t, format="svg", metadata={"Date": None}, **kw)
    tr, rt = _parse_svg_tree(t); mg = _merge_rich_text_groups(rt); _sanitize_svg_glyph_fonts(rt)
    for oid, nid in (group_renames or {}).items():
      for el in rt.xpath(".//*[@id=$eid]", eid=str(oid)): el.set("id", str(nid))
    mn, rcs = 0, []
    for b in list(element_bindings or []):
      ms = rt.xpath(".//*[@id=$eid]", eid=sid) if (sid := str(b.get("svg_id") or "")) else []
      if ms:
        mn += 1; e0 = ms[0]
        for sk in ("source_file", "source_row", "source_col", "value", "sd", "entity", "unit"):
          if b.get(sk) is not None: e0.set("data-" + sk.replace("_", "-"), str(b[sk]))
        e0.set("data-mapping-id", str(b.get("mapping_id") or sid))
        for ak, v in (("data-source-sheet", b.get("source_sheet") or b.get("sheet")), ("data-series-id", b.get("series_id") or b.get("series")), ("data-table-id", b.get("table_id"))):
          if v: e0.set(ak, str(v))
        if isinstance(sr := b.get("source_rows"), (list, tuple)) and sr: e0.set("data-source-rows", ",".join(str(x) for x in sr[:200]) + (",..." if len(sr) > 200 else ""))
        if (rv := b["raw"] if "raw" in b else b.get("raw_value")) is not None: e0.set("data-raw", str(rv))
      rcs.append({**b, "dom_verified": bool(ms)})
    sly = _tag_semantic_layers(rt); tr.write(str(t), encoding="utf-8", xml_declaration=True, pretty_print=False)
    return rt, mg, mn, rcs, sly
  rt, mg, mn, rcs, sly = _stage_atomic(sp, _bs)
  wm, hm = _dims_from_root_mm(rt); sh, bk, pi = sha256_file(sp), "matplotlib_dual_export", {}
  _pa = lambda d: _stage_atomic(d, lambda t: (fig.savefig(t, format="png", dpi=dpi, **kw), _composite_rgba_white_and_stamp_dpi(t, dpi=dpi))[1])
  def _rf(tag):
    nonlocal pi
    ren = render_svg_to_pdf_and_png(sp, pdf_path=pp, png_path=gp, dpi=dpi, fontconfig_file=fc, allow_chromium=apw)
    if gp and gp.is_file(): pi = _stage_atomic(gp, lambda t: (shutil.copy2(gp, t), _composite_rgba_white_and_stamp_dpi(t, dpi=dpi))[1])
    return f"{tag}:{ren['backend']}"
  if bool(fm.get("pdf_cjk_via_chromium") and _CJK_RE.search("".join(rt.itertext()))) and (pp or gp):
    bk = _rf("chromium_cff_cjk")
    if gp is not None and not gp.is_file(): pi, bk = _pa(gp), f"{bk}+agg_png"
  else:
    fb = False
    if pp is not None:
      try: _stage_atomic(pp, lambda t: (fig.savefig(t, format="pdf", metadata={"CreationDate": None, "ModDate": None}, **kw), _normalize_pdf_file(t)))
      except Exception: bk, fb = _rf("chromium_pdf_fallback"), True
    if gp is not None and not fb: pi = _pa(gp)
  lys = [g.get("id") for g in rt.xpath(".//*[local-name()='g' and @id]") if isinstance(g.tag, str) and g.get("id")]
  emm = dict(extra_metadata) if isinstance(extra_metadata, dict) else ({} if extra_metadata is None else {"extra": extra_metadata})
  emm["semantic_layers"] = sly
  if lw: emm["live_axis_warnings"] = lw
  write_element_mapping(mapping_out, rcs, svg_file=sp.name, svg_sha256=sh, total_svg_groups=len(lys), svg_layers=[y for y in lys if not NOISE_LAYER_RE.match(y)][:40], rich_text_groups_merged=mg, dom_verified_count=mn, extra_metadata=emm)
  br = None
  if standalone_script:
    sc = None
    if standalone_script is True:
      if (mf := getattr(sys.modules.get("__main__"), "__file__", None)) and (c := Path(mf).resolve()).is_file() and c.is_relative_to(sp.resolve().parent): sc = c
    else:
      c = Path(standalone_script)
      if not c.is_file() and not c.is_absolute() and (sp.parent / c).is_file(): c = sp.parent / c
      if c.is_file(): sc = c
    if sc is not None: br = bundle_standalone_script(sc, sc)
  meta = _export_meta(bk, sh, pp, gp, dpi, wm, hm, meta_out)
  return {"backend": bk, "svg": sp.as_posix(), "pdf": pp.as_posix() if pp else None, "png": gp.as_posix() if gp else None, "rich_text_groups_merged": mg, "live_axis_warnings": lw, **({"standalone_script": br} if br is not None else {}), **meta, **pi}

def _parse_len_opt_mm(raw, fb_px):
  if not raw or not (m := re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-z%]*)\s*$", raw.strip(), re.I)): return None
  v, u = float(m.group(1)), m.group(2).lower()
  if not math.isfinite(v) or v <= 0: return None
  return ((fb_px * v / 100.0) * 25.4 / 96.0) if u == "%" else {"mm": v, "cm": v * 10.0, "in": v * 25.4, "pt": v * 25.4 / 72.0}.get(u, v * 25.4 / 96.0)

def _parse_svg_length_mm(raw, fb_px): return v if (v := _parse_len_opt_mm(raw, fb_px)) is not None else fb_px * 25.4 / 96.0

def _dims_from_root_mm(root):
  vb, vw, vh = (root.get("viewBox") or "").replace(",", " ").split(), 800.0, 400.0
  if len(vb) == 4:
    try:
      tw, th = float(vb[2]), float(vb[3])
      if math.isfinite(tw) and math.isfinite(th) and tw > 0 and th > 0: vw, vh = tw, th
    except ValueError: pass
  wm, hm = _parse_len_opt_mm(root.get("width"), vw), _parse_len_opt_mm(root.get("height"), vh)
  if wm is not None and hm is None: hm = wm * (vh / vw)
  elif hm is not None and wm is None: wm = hm * (vw / vh)
  elif wm is None and hm is None: wm, hm = vw * 25.4 / 96.0, vh * 25.4 / 96.0
  return round(wm, 3), round(hm, 3)

def parse_svg_dimensions_mm(svg_path): return _dims_from_root_mm(_parse_svg_tree(svg_path)[1])
def _is_svg_pfx(k, v): return bool(k) and (v == SVG_NS or (k == "svg" and str(v).rstrip("/").lower() == SVG_NS.lower()))

def _clone_no_svg_pfx(el, is_root=False):
  from lxml import etree
  if not isinstance(el.tag, str):
    n = etree.Comment(el.text) if isinstance(el, etree._Comment) else etree.ProcessingInstruction(el.target, el.text)
    n.tail = el.tail; return n
  cns = {k: v for k, v in (el.nsmap or {}).items() if k and not _is_svg_pfx(k, v)}
  ne = etree.Element(el.tag if el.tag.startswith("{") else f"{{{SVG_NS}}}{el.tag}", nsmap=({None: SVG_NS, **cns} if is_root else (cns or None)))
  for ak, av in el.attrib.items(): ne.set(ak, av)
  ne.text, ne.tail = el.text, el.tail
  for ch in el: ne.append(_clone_no_svg_pfx(ch))
  return ne

def sanitize_svg_for_html5(svg_path) -> str:
  from lxml import etree; _, root = _parse_svg_tree(svg_path)
  for sc in root.xpath(".//*[local-name()='script']"):
    if sc.getparent() is not None: sc.getparent().remove(sc)
  if any(_is_svg_pfx(k, v) for el in root.iter() if isinstance(el.tag, str) for k, v in (el.nsmap or {}).items()):
    root = _clone_no_svg_pfx(root, True); etree.cleanup_namespaces(root)
  return etree.tostring(root, encoding="unicode")

def _pdf_has_real_fonts(pdf_path, expect_cjk=False):
  try:
    import fitz
    with fitz.open(str(pdf_path)) as doc:
      if len(doc) < 1: return False, 0, 0
      emb = [f for f in doc[0].get_fonts(full=True) if len(f) > 1 and str(f[1] or "").strip().lower() not in ("", "n/a")]
      txt = (doc[0].get_text("text") or "").strip()
      return (len(emb) >= 1 and len(txt) >= 5 and (not expect_cjk or bool(_CJK_RE.search(txt)))), len(emb), len(txt)
  except Exception: pass
  fn, cn, cok, probed = 0, 0, not expect_cjk, False
  for tool, cmd in (("pdffonts", ["pdffonts", str(pdf_path)]), ("pdftotext", ["pdftotext", "-enc", "UTF-8", str(pdf_path), "-"])):
    if shutil.which(tool):
      try:
        pr = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if pr.returncode == 0:
          probed = True
          if tool == "pdffonts": fn = sum(1 for ln in (pr.stdout or "").splitlines()[2:] if (m := re.search(r"\s+(yes|no)\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$", ln)) and m.group(1) == "yes")
          else: txt = (pr.stdout or "").strip(); cn, cok = len(txt), (not expect_cjk or bool(_CJK_RE.search(txt)))
      except Exception: pass
  return (True, fn, cn) if (fn >= 1 and cn >= 5 and cok) else ((not probed and pdf_path.is_file() and pdf_path.stat().st_size > 200), fn, cn)

def _render_png_from_pdf(pdf_path, png_path, dpi=300):
  try:
    import fitz
    with fitz.open(str(pdf_path)) as doc: doc[0].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False).save(str(png_path))
    _composite_rgba_white_and_stamp_dpi(png_path, dpi=dpi); return True
  except Exception: pass
  if shutil.which("pdftoppm"):
    with tempfile.TemporaryDirectory(prefix="svc_p2p_") as td:
      subprocess.run(["pdftoppm", "-png", "-singlefile", "-r", str(dpi), str(pdf_path), str(Path(td) / "o")], check=False, capture_output=True, timeout=30)
      if (gen := Path(td) / "o.png").is_file(): shutil.copy2(gen, png_path); _composite_rgba_white_and_stamp_dpi(png_path, dpi=dpi); return True
  return False

def render_svg_to_pdf_and_png(svg_path, pdf_path=None, png_path=None, dpi=300, prefer_backend="auto", fontconfig_file=None, allow_chromium=True, env_probe_path=None, meta_out=None) -> dict[str, Any]:
  PW, RS, IK = "playwright_chromium", "rsvg-convert", "inkscape"
  if pd := _jload(env_probe_path):
    fontconfig_file = fontconfig_file or (pd.get("fonts") or {}).get("fontconfig_file")
    ed = pd.get("environment") or {}
    if allow_chromium and (ed.get("playwright_launch_ok") is False or (pdf_path is not None and ed.get("playwright_pdf_ok") is False)): allow_chromium = False
  sp, pp, gp = Path(svg_path).resolve(), (Path(pdf_path).resolve() if pdf_path else None), (Path(png_path).resolve() if png_path else None)
  for p in (pp, gp):
    if p is not None: p.parent.mkdir(parents=True, exist_ok=True)
  w, h = parse_svg_dimensions_mm(sp); sh, px_w, sc = sha256_file(sp), max(64, int(round(w * dpi / 25.4))), sanitize_svg_for_html5(sp)
  ecjk, atts, k96 = bool(_CJK_RE.search(sc)), [], 96 / 25.4
  bks = [b for b in ([prefer_backend] if prefer_backend != "auto" else [PW, RS, IK, "fitz"]) if b != "cairosvg" and (allow_chromium or b != PW)]
  senv = {**os.environ, "SOURCE_DATE_EPOCH": "946684800", **_fc_env(fontconfig_file)}
  _run = lambda cmd, t=30: subprocess.run(cmd, env=senv, check=True, capture_output=True, timeout=t)
  def _ad(d, t, pr):
    if d and t and not t.is_file() and (cs := _file_sig(d)) is not None and cs != pr: os.replace(d, t)
  for b in bks:
    tp, tg, p0, g0 = (_tmp_sibling(pp) if pp else None), (_tmp_sibling(gp) if gp else None), _file_sig(pp), _file_sig(gp)
    try:
      if b == PW:
        from playwright.sync_api import sync_playwright
        html = f"<!doctype html><html><head><meta charset='utf-8'><style>@page{{size:{w}mm {h}mm;margin:0;}}html,body{{margin:0;padding:0;width:{w}mm;height:{h}mm;overflow:hidden;background:#fff;}}body>svg{{display:block;width:{w}mm;height:{h}mm;}}</style></head><body>{sc}</body></html>"
        ps = os.environ.get("SOURCE_DATE_EPOCH"); os.environ["SOURCE_DATE_EPOCH"] = "946684800"
        try:
          with sync_playwright() as p:
            br = probe_env.launch_chromium_safe(p, fontconfig_file=fontconfig_file)
            try:
              pg = br.new_page(viewport={"width": max(64, int(round(w * k96))), "height": max(64, int(round(h * k96)))}, device_scale_factor=max(1.0, dpi / 96.0))
              pg.set_default_timeout(15000); pg.route("**/*", lambda r: r.abort() if r.request.url.startswith(("http://", "https://")) else r.continue_())
              pg.set_content(html, wait_until="load"); pg.evaluate("async () => { await document.fonts.ready; }"); pg.emulate_media(media="print")
              if tp: pg.pdf(path=str(tp), width=f"{w}mm", height=f"{h}mm", page_ranges="1", print_background=True, margin={"top": "0", "right": "0", "bottom": "0", "left": "0"})
              if tg and not (tp and tp.is_file() and _render_png_from_pdf(tp, tg, dpi=dpi)):
                pg.screenshot(path=str(tg), full_page=False); _composite_rgba_white_and_stamp_dpi(tg, dpi=dpi)
            finally: br.close()
        finally:
          if ps is None: os.environ.pop("SOURCE_DATE_EPOCH", None)
          else: os.environ["SOURCE_DATE_EPOCH"] = ps
      elif b in (RS, IK) and shutil.which(b):
        to = 30 if b == RS else 45
        if tp:
          _run([RS, "-f", "pdf", "--dpi-x=96", "--dpi-y=96", "-o", str(tp), str(sp)] if b == RS else [IK, str(sp), "--export-type=pdf", f"--export-filename={tp}"], to); _ad(pp, tp, p0)
        if tg:
          _run([RS, "-f", "png", "-w", str(px_w), "--background-color=white", "-o", str(tg), str(sp)] if b == RS else [IK, str(sp), "--export-type=png", f"--export-dpi={dpi}", "--export-background=#ffffff", "--export-background-opacity=1.0", f"--export-filename={tg}"], to); _ad(gp, tg, g0)
          if tg.is_file(): _composite_rgba_white_and_stamp_dpi(tg, dpi=dpi)
      elif b == "fitz":
        import fitz
        with fitz.open(str(sp)) as src: pb = src.convert_to_pdf()
        if tp: tp.write_bytes(pb)
        if tg and not (tp and tp.is_file() and _render_png_from_pdf(tp, tg, dpi=dpi)):
          with fitz.open("pdf", pb) as d: d[0].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False).save(str(tg))
          _composite_rgba_white_and_stamp_dpi(tg, dpi=dpi)
      else: continue
      if tp and tp.is_file(): _normalize_pdf_file(tp)
      po, fc, ch = _pdf_has_real_fonts(tp, expect_cjk=ecjk) if (tp and tp.is_file()) else ((pp is None), 0, 0)
      go = (tg is None) or (tg.is_file() and tg.stat().st_size > 200)
      atts.append({"backend": b, "pdf_ok": po, "png_ok": go, "fonts": fc, "chars": ch})
      if po and go:
        if tp and pp: os.replace(tp, pp)
        if tg and gp: os.replace(tg, gp)
        return {"backend": b, "pdf_ok": po, "png_ok": go, "attempts": atts, **_export_meta(b, sh, pp, gp, dpi, w, h, meta_out)}
    except Exception as exc: atts.append({"backend": b, "error": f"{type(exc).__name__}: {exc}"})
    finally: _unlink_q(tp); _unlink_q(tg)
  return {"backend": "fallback_exhausted", "pdf_ok": not pp, "png_ok": not gp, "attempts": atts, **_export_meta("fallback_exhausted", sh, None, None, dpi, w, h)}

def _est_lines(text, pt, w_in) -> int:
  av = max(0.8, w_in - 0.04)
  return sum(max(1, math.ceil(sum((1.05 if ord(c) > 127 else 0.54) * pt / 72.0 for c in ln) / av)) for ln in (str(text).splitlines() or [""])) if text else 0

def normalize_pptx_package(pptx_path: str | Path) -> Path:
  from lxml import etree
  dst, cp_ns, dt_ns = Path(pptx_path).resolve(), "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}", "{http://purl.org/dc/terms/}"
  with zipfile.ZipFile(dst, "r") as zin: entries = [(nm, zin.read(nm)) for nm in sorted(set(zin.namelist()))]
  c_tags = (("{http://purl.org/dc/elements/1.1/}creator", "source-value-charts", 0), (f"{cp_ns}lastModifiedBy", "source-value-charts", 0), (f"{dt_ns}created", "2000-01-01T00:00:00Z", 1), (f"{dt_ns}modified", "2000-01-01T00:00:00Z", 1))
  def _write(tmp):
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zo:
      for nm, data in entries:
        if nm == "docProps/core.xml":
          try:
            rt = etree.fromstring(data)
            for tag, val, dt in c_tags:
              el = rt.find(tag)
              el = etree.SubElement(rt, tag) if el is None else el
              if dt: el.set("{http://www.w3.org/2001/XMLSchema-instance}type", "dcterms:W3CDTF")
              el.text = val
            if (rv := rt.find(f"{cp_ns}revision")) is not None: rv.text = "1"
            data = etree.tostring(rt, xml_declaration=True, encoding="UTF-8", standalone=True)
          except Exception: pass
        zi = zipfile.ZipInfo(filename=nm, date_time=(1980, 1, 1, 0, 0, 0))
        zi.compress_type, zi.create_system, zi.external_attr = zipfile.ZIP_DEFLATED, 3, 0o644 << 16
        zo.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
  _stage_atomic(dst, _write); return dst

def build_pptx_preview(png_path, pptx_path, title="", caption="", notes="", preview_png=None, env_probe_path=None, kicker="", takeaways="", source_note="", slide_num="") -> dict[str, Any]:
  from lxml import etree; from PIL import Image; from pptx import Presentation; from pptx.dml.color import RGBColor
  from pptx.enum.shapes import MSO_SHAPE; from pptx.enum.text import MSO_ANCHOR, PP_ALIGN; from pptx.oxml.ns import qn; from pptx.util import Inches as In, Pt as P
  LR, CR, FC = "latin_recommended", "cjk_recommended", "fontconfig_file"
  rgb = lambda hx: RGBColor(*(int(hx.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)))
  gp, xp, sem = Path(png_path).resolve(), Path(pptx_path).resolve(), _semantic_tokens(); xp.parent.mkdir(parents=True, exist_ok=True)
  ef = _jload(env_probe_path).get("fonts") or {}
  if not ef and not {LR, CR}.issubset(_LAST_STYLE_META):
    try:
      ef = probe_env.probe_fonts(_styles()) or {}
      for k in (LR, CR, FC): _LAST_STYLE_META.setdefault(k, ef.get(k))
    except Exception: pass
  fc = ef.get(FC) or _LAST_STYLE_META.get(FC)
  lat = ef.get(LR) or _LAST_STYLE_META.get(LR) or (_LAST_STYLE_META.get("latin_chain") or ["Arial"])[0]
  cjk = ef.get(CR) or _LAST_STYLE_META.get(CR) or next((f for f in (_LAST_STYLE_META.get("font_chain") or []) if _is_cjk_font(f)), "Microsoft YaHei" if sys.platform.startswith("win") else "Noto Sans CJK SC")
  ks, ts, cs, ss, ns = (str(v or "").strip() for v in (kicker, title, caption, source_note, slide_num))
  pls = [str(x).strip() for x in (takeaways if isinstance(takeaways, (list, tuple)) else str(takeaways or "").split("|")) if str(x).strip()][:6]
  W, H, MCW, PAD, TOP = 13.333, 7.5, 12.13, 0.11, 0.20; hft = bool(ss or ns)
  fh, ftop, cg = (0.22 if hft else 0.0), (H - 0.36 if hft else H - 0.16), (0.11 if cs else 0.0)
  with Image.open(gp) as im: asp = im.size[0] / max(im.size[1], 1)
  def _ft(w):
    if not ts: return 18.0, 0.0
    for pt in (18.0, 17.0, 16.0):
      if _est_lines(ts, pt, w) <= 1: return pt, pt * 1.28 / 72.0 + 0.04
    for pt in (17.0, 16.0, 15.0, 14.0):
      if (ln := _est_lines(ts, pt, w)) <= 2: return pt, ln * (pt * 1.24 / 72.0) + 0.04
    return 14.0, min(0.88, _est_lines(ts, 14.0, w) * (14.0 * 1.22 / 72.0) + 0.04)
  def _fc(w, mh):
    if not cs: return 10.0, 0.0
    for pt in (10.5, 10.0, 9.5, 9.0, 8.5, 8.0, 7.5, 7.0):
      if (nd := _est_lines(cs, pt, w) * (pt * 1.28 / 72.0) + 0.04) <= mh: return pt, nd
    return 7.0, mh
  _ptw = lambda s, pt, b=True: sum((1.02 if ord(c) > 0x2E80 else 0.59) * pt for c in s) * (1.08 if b else 1.0) / 72.0
  def _lp(w):
    if not pls: return 8.8, [], False, 0.0
    gap, pu, rws = 0.10, 8.8, []
    for c in (8.8, 8.2, 7.6, 7.0):
      pu, rws = c, [max(0.85, (tw := _ptw(s, c)) + 0.28, tw / 0.95 + 0.12) for s in pls]
      if sum(rws) + gap * (len(pls) - 1) <= w: break
    av = max(0.5, w - gap * (len(pls) - 1)); ov = sum(rws) > av
    ws = [rw * (av / max(sum(rws), 0.1) if ov else 1.0) for rw in rws]
    if not (ov or any(_ptw(s, pu) > max(0.2, pw - 0.12) * 0.96 for s, pw in zip(pls, ws))): return pu, ws, False, 0.28
    nl = max(1, min(3, max(math.ceil(_ptw(s, pu) / max(0.2, (pw - 0.12) * 0.96)) for s, pw in zip(pls, ws))))
    return pu, ws, True, (0.28 if nl <= 1 else (0.46 if nl == 2 else 0.62))
  cw, mcw, hw = MCW, (6.8 if (ts or cs or pls) else 0.0), MCW
  tp_, th, cp_, ch_, dw, dh, ch, hh, pp_, pws, pwr, ph = 18.0, 0.0, 10.0, 0.0, MCW - 2 * PAD, 4.5, 4.72, 0.0, 8.8, [], False, 0.0
  for _ in range(3):
    hw = max(cw, min(MCW, 11.8)); tp_, th = _ft(hw); pp_, pws, pwr, ph = _lp(hw)
    hh = (0.21 if ks else 0.0) + th + (0.15 if (ks or ts) else 0.0) + (ph + 0.10 if pls else 0.0)
    cp_, ch_ = _fc(hw, min(1.55, max(0.45, (ftop - TOP - hh) * 0.28)) if cs else 0.0)
    ah = max(1.8, ftop - TOP - hh - cg - ch_ - (0.06 if hft else 0.0)); mw, mh = MCW - 2 * PAD, max(1.5, ah - 2 * PAD)
    dw, dh = (mw, mw / asp) if (mw / asp <= mh) else (mh * asp, mh); ch, cw = dh + 2 * PAD, min(MCW, max(dw + 2 * PAD, mcw))
  hw = max(cw, min(MCW, 11.8)); hx0, cy0 = (W - hw) / 2.0, TOP + hh
  if cs: cp_, ch_ = _fc(hw, max(0.28, ftop - (0.06 if hft else 0.0) - (cy0 + ch + cg)))
  prs = Presentation(); prs.slide_width, prs.slide_height = In(W), In(H)
  sl = prs.slides.add_slide(prs.slide_layouts[6]); sl.background.fill.solid(); sl.background.fill.fore_color.rgb = rgb("#F8FAFC")
  def _rect(x, y, w, h, fl, ln=None, lpt=0.75, rnd=False):
    sh = sl.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rnd else MSO_SHAPE.RECTANGLE, In(x), In(y), In(w), In(h))
    if rnd and sh.adjustments: sh.adjustments[0] = 0.35
    sh.fill.solid(); sh.fill.fore_color.rgb = rgb(fl)
    if ln: sh.line.color.rgb = rgb(ln); sh.line.width = P(lpt)
    else: sh.line.fill.background()
    sh.shadow.inherit = False; return sh
  def _run(r, txt, pt, hx, bd=False):
    r.text, r.font.size, r.font.bold, r.font.color.rgb, r.font.name = txt, P(pt), bd, rgb(hx), lat
    try:
      rp = r._r.get_or_add_rPr()
      if (le := rp.find(qn("a:latin"))) is None: le = etree.SubElement(rp, qn("a:latin"))
      le.set("typeface", lat)
      if (ea := rp.find(qn("a:ea"))) is None: ea = etree.Element(qn("a:ea")); le.addnext(ea)
      ea.set("typeface", cjk)
    except Exception: pass
  def _tb(x, y, w, h, txt, pt, hx, bd=False, al=PP_ALIGN.LEFT):
    tf = sl.shapes.add_textbox(In(x), In(y), In(w), In(max(0.16, h))).text_frame
    tf.word_wrap, tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom = True, 0, 0, 0, 0
    ps = str(txt).splitlines() or [""]
    for i, ln in enumerate(ps):
      p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
      p.alignment, p.space_before, p.space_after = al, P(0), P(1.5 if i < len(ps) - 1 else 0); _run(p.add_run(), ln, pt, hx, bd)
  _rect(hx0, 0.0, hw, 0.06, sem["accent_bar"]); cy = TOP
  if ks: _tb(hx0, cy, hw, 0.20, ks.upper() if ks.isascii() else ks, 8.5, sem["accent_bar"], True); cy += 0.21
  if ts: _tb(hx0, cy, hw, th, ts, tp_, sem["text"], True); cy += th
  if ks or ts: _rect(hx0, cy + 0.055, hw, 0.014, sem["card_border"]); cy += 0.15
  if pls:
    px, vp = hx0, In(0.02 if pwr else 0)
    for s, pw in zip(pls, pws):
      sh = _rect(px, cy, pw, ph, "#EEF2F7", "#CBD5E1", 0.6, True)
      if ph > 0.32 and sh.adjustments: sh.adjustments[0] = 0.18
      tf = sh.text_frame; tf.word_wrap, tf.vertical_anchor, tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom = pwr, MSO_ANCHOR.MIDDLE, In(0.06), In(0.06), vp, vp
      p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER; _run(p.add_run(), s, pp_, "#1E293B", True); px += pw + 0.10
  _rect(hx0, cy0, hw, ch, "#FFFFFF", sem["card_border"], 0.75)
  sl.shapes.add_picture(str(gp), In(hx0 + (hw - dw) / 2.0), In(cy0 + PAD), width=In(dw), height=In(dh))
  if cs: _tb(hx0, cy0 + ch + cg, hw, ch_, cs, cp_, sem["subtext"])
  if ss: _tb(hx0, ftop, max(1.0, hw - (0.95 if ns else 0.0)), fh, ss, 7.5, sem["control"])
  if ns: _tb(hx0 + hw - 0.90, ftop, 0.90, fh, ns, 7.5, sem["control"], False, PP_ALIGN.RIGHT)
  if notes: sl.notes_slide.notes_text_frame.text = str(notes)
  _stage_atomic(xp, lambda t: (prs.save(str(t)), normalize_pptx_package(t)))
  out = {"pptx": xp.as_posix(), "size_bytes": xp.stat().st_size, "pptx_sha256": sha256_file(xp), "has_notes": bool(notes), "card_bounds_in": [round(hx0, 3), round(cy0, 3), round(hw, 3), round(ch, 3)]}
  if preview_png:
    pp_, lo = Path(preview_png).resolve(), shutil.which("soffice") or shutil.which("libreoffice")
    if not lo: out.update({"preview_png": None, "preview_png_status": "skipped_no_soffice"})
    else:
      pp_.parent.mkdir(parents=True, exist_ok=True); ok = False
      try:
        for fmt in ("pdf", "png"):
          for att in range(2):
            with tempfile.TemporaryDirectory(prefix="svc_lo_") as td:
              tdp = Path(td); (prof := tdp / "prof").mkdir(parents=True, exist_ok=True)
              le = {**os.environ, "HOME": str(tdp), "XDG_CONFIG_HOME": str(tdp / ".config"), "XDG_CACHE_HOME": str(tdp / ".cache"), **_fc_env(fc)}
              pr = subprocess.run([lo, f"-env:UserInstallation={prof.resolve().as_uri()}", *"--headless --nologo --nodefault --nofirststartwizard --norestore --nolockcheck --convert-to".split(), fmt, "--outdir", str(tdp), str(xp)], env=le, check=False, capture_output=True, timeout=45)
              cand, tp = tdp / f"{xp.stem}.{fmt}", _tmp_sibling(pp_)
              try:
                if cand.is_file() and (_render_png_from_pdf(cand, tp, dpi=150) if fmt == "pdf" else (shutil.copy2(cand, tp), _composite_rgba_white_and_stamp_dpi(tp, dpi=150), True)[2]):
                  os.replace(tp, pp_); ok = True; break
              finally: _unlink_q(tp)
              if pr.returncode == 81 and att == 0: continue
              break
          if ok: break
      except Exception: ok = False
      out.update({"preview_png": pp_.as_posix() if ok else None, "preview_png_status": "rendered" if ok else "failed"})
  return out

_build_pptx_preview = build_pptx_preview

def main() -> int:
  ap = argparse.ArgumentParser(description="Chart primitives CLI (render-svg, build-pptx, bundle-script).")
  sub = ap.add_subparsers(dest="cmd", required=True)
  for nm, reqs, opts in (
    ("render-svg", "--svg", "--pdf --png --env-probe --meta-out"),
    ("build-pptx", "--png --pptx", "--title --caption --notes --preview-png --env-probe --kicker --takeaways --source-note --slide-num"),
    ("bundle-script", "--script", "--out --skill-root"),
  ):
    sp = sub.add_parser(nm)
    for fl in reqs.split(): sp.add_argument(fl, required=True)
    for fl in opts.split(): sp.add_argument(fl, default="")
    if nm == "render-svg": sp.add_argument("--dpi", type=int, default=300); sp.add_argument("--backend", default="auto")
  a = ap.parse_args()
  if a.cmd == "render-svg":
    r = render_svg_to_pdf_and_png(a.svg, pdf_path=a.pdf or None, png_path=a.png or None, dpi=a.dpi, prefer_backend=a.backend, env_probe_path=a.env_probe or None, meta_out=a.meta_out or None)
    safe_print_json(r); return 0 if (r["pdf_ok"] and r["png_ok"]) else 2
  if a.cmd == "bundle-script":
    safe_print_json(bundle_standalone_script(a.script, a.out or None, skill_root=a.skill_root or None)); return 0
  safe_print_json(build_pptx_preview(a.png, a.pptx, title=a.title, caption=a.caption, notes=a.notes, preview_png=a.preview_png or None, env_probe_path=a.env_probe or None, kicker=a.kicker, takeaways=a.takeaways, source_note=a.source_note, slide_num=a.slide_num))
  return 0

if __name__ == "__main__":
  raise SystemExit(main())
