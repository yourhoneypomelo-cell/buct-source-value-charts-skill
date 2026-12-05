#!/usr/bin/env python3
"""Step 2-3: Composable Matplotlib micro-primitives & zero-cairosvg SVG/PPTX CLIs (v2.2)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, hashlib, json, math, os, re, shutil, subprocess, tempfile, uuid, warnings, zipfile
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
_CJK_HINTS = ("yahei", "simhei", "simsun", "wenquanyi", "noto sans cjk", "noto sans sc", "source han", "dengxian", "pingfang", "heiti", "songti", "fandol", "droid sans")
_PRESET_ALIASES = {
  "science_single": "science_single_col", "cell_single": "cell_single_col", "cell_double": "cell_double_col",
  "lancet_double": "lancet_double_col", "lancet": "lancet_double_col", "acs_single": "acs_single_col",
  "acs_double": "acs_double_col", "ieee_double": "ieee_double_col", "ieee": "ieee_double_col",
  "16_9": "presentation_16_9", "slide": "presentation_16_9",
}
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
  "add_sig_bracket", "save_clean_svg", "fmt_minus", "fmt_pvalue", "wcag_text_color",
  "add_clean_colorbar", "mark_missing_point", "normalize_pptx_package",
]

def _styles() -> dict[str, Any]:
  return json.loads(STYLES_PATH.read_text(encoding="utf-8"))

def _semantic_tokens(sd: dict[str, Any] | None = None) -> dict[str, str]:
  return {**_DEFAULT_SEM, **{k: str(v) for k, v in ((sd if sd is not None else _styles()).get("semantic") or {}).items() if v}}

def _get_preset(style: str = "nature_double"):
  d = _styles()
  ps, sk = d.get("presets") or {}, str(style or "nature_double").strip()
  k = _PRESET_ALIASES.get(sk, _PRESET_ALIASES.get(sk.lower(), sk))
  k = f"{k}_col" if (k not in ps and f"{k}_col" in ps) else (f"{sk.lower()}_col" if (k not in ps and f"{sk.lower()}_col" in ps) else k)
  p = dict(ps.get(k) or ps["nature_double"])
  return p, list((d.get("palettes") or {}).get(p.get("palette", "okabe_ito")) or ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7"])

def _mm_to_in(mm: float) -> float: return float(mm) / 25.4
def _tmp_sibling(dst: Path) -> Path: return dst.parent / f".{dst.stem}.{os.getpid()}_{uuid.uuid4().hex[:8]}.tmp{dst.suffix}"

def _unlink_q(p: Path | None) -> None:
  if p is not None:
    try: p.unlink(missing_ok=True)
    except OSError: pass

def _file_sig(p: Path | None) -> tuple[int, int] | None:
  if p is None or not p.is_file(): return None
  st = p.stat()
  return (st.st_mtime_ns, st.st_size)

def _stage_atomic(dst: Path, writer) -> Any:
  dst.parent.mkdir(parents=True, exist_ok=True)
  tmp = _tmp_sibling(dst)
  try:
    res = writer(tmp)
    os.replace(tmp, dst)
    return res
  finally:
    _unlink_q(tmp)

def _write_json_atomic(out_path: str | Path, payload: dict[str, Any]) -> None:
  _stage_atomic(Path(out_path), lambda t: t.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"))

def _export_meta(renderer: str, svg_hash: str, pdf_p: Path | None, png_p: Path | None, dpi: int, w: float, h: float, meta_out: str | Path | None = None) -> dict[str, Any]:
  m = {
    "renderer": renderer, "svg_sha256": svg_hash,
    "pdf_sha256": sha256_file(pdf_p) if (pdf_p and pdf_p.is_file()) else None,
    "png_sha256": sha256_file(png_p) if (png_p and png_p.is_file()) else None,
    "dpi": dpi, "width_mm": w, "height_mm": h,
  }
  if meta_out is not None: _write_json_atomic(meta_out, m)
  return m

def _to_rgb_white(im: Any) -> Any:
  from PIL import Image
  if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
    rgba = im.convert("RGBA")
    bg = Image.new("RGB", rgba.size, (255, 255, 255))
    bg.paste(rgba, mask=rgba.split()[3])
    return bg
  return im.convert("RGB")

def _composite_rgba_white_and_stamp_dpi(png_path: Path, dpi: int = 300) -> dict[str, Any]:
  from PIL import Image
  with Image.open(png_path) as im:
    im.load()
    out = _to_rgb_white(im)
    w, h = out.size
    out.save(png_path, format="PNG", dpi=(dpi, dpi))
  return {"px_width": w, "px_height": h, "dpi": dpi}

def _is_cjk_font(name: str) -> bool: return any(h in (name or "").lower() for h in _CJK_HINTS)

def _load_cmap(fp: str):
  if fp in _CMAP_CACHE: return _CMAP_CACHE[fp]
  cm = None
  try:
    from fontTools.ttLib import TTFont
    with TTFont(fp, lazy=True, **({"fontNumber": 0} if Path(fp).suffix.lower() in (".ttc", ".otc") else {})) as ft:
      cm = set((ft.getBestCmap() or {}).keys())
  except Exception:
    cm = None
  _CMAP_CACHE[fp] = cm
  return cm

def _style_chains(rc):
  cjk_m = bool(_LAST_STYLE_META.get("cjk")) or bool(rc and _is_cjk_font(rc[0]))
  lat = list(_LAST_STYLE_META.get("latin_chain") or [f for f in rc if not _is_cjk_font(f)] or ["Arial", "DejaVu Sans"])
  if "DejaVu Sans" not in lat: lat.append("DejaVu Sans")
  return cjk_m, lat

def _chars_need_dejavu(text: str, fp_obj=None) -> bool:
  if not text or text.isascii(): return False
  if _SUP_SUB_RE.search(text): return True
  cps = [ord(c) for c in text if ord(c) > 127 and not (0x4E00 <= ord(c) <= 0x9FFF or 0x3400 <= ord(c) <= 0x4DBF or 0x3000 <= ord(c) <= 0x303F or 0xFF00 <= ord(c) <= 0xFFEF)]
  if not cps: return False
  try:
    from matplotlib import font_manager as fm
    from matplotlib.font_manager import FontProperties
    fp = fm.findfont(fp_obj or FontProperties())
    if "dejavusans" in Path(fp).name.lower(): return False
    if (pri := _load_cmap(fp)) is not None:
      if "__djv__" not in _CMAP_CACHE:
        try: _CMAP_CACHE["__djv__"] = _load_cmap(fm.findfont(FontProperties(family=["DejaVu Sans"]), fallback_to_default=False))
        except Exception: _CMAP_CACHE["__djv__"] = None
      djv = _CMAP_CACHE["__djv__"]
      return any((cp not in pri) and (djv is None or cp in djv) for cp in cps)
  except Exception:
    pass
  return 0x2212 in cps

def _resolve_text_font(text, fs, fw, cur, cjk_m, lat):
  has_cjk, it_sw, tf_sw, eff = bool(_CJK_RE.search(text)), False, False, list(cur)
  if cjk_m and not has_cjk and fs in ("italic", "oblique") and (not eff or eff[0].lower() not in {x.lower() for x in lat}):
    eff, it_sw = list(lat), True
  if not text.isascii() and (not eff or eff[0].lower() != "dejavu sans"):
    from matplotlib.font_manager import FontProperties
    if _chars_need_dejavu(text, FontProperties(family=eff, style=fs, weight=fw)):
      eff, tf_sw = (["DejaVu Sans"] if not has_cjk else ["DejaVu Sans"] + [f for f in eff if f.lower() != "dejavu sans"]), True
  return (eff if (it_sw or tf_sw) else None), it_sw, tf_sw

def _parse_svg_tree(svg_path: Path):
  from lxml import etree
  t = etree.parse(str(svg_path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False))
  return t, t.getroot()

def fmt_minus(val_or_str: Any) -> str:
  """Replace ASCII '-' immediately before a digit with Unicode minus (U+2212)."""
  return _MINUS_RE.sub("\u2212", str(val_or_str))

def fmt_pvalue(p: Any, digits: int = 2, prefix: str = "p = ") -> str:
  """Format p-value with Unicode × and superscript exponent."""
  try: pv = float("nan") if (p is None or isinstance(p, bool)) else float(p)
  except (TypeError, ValueError): return f"{prefix}NR"
  if not math.isfinite(pv) or pv < 0: return f"{prefix}NR"
  d, rp = max(0, int(digits)), prefix.rstrip()
  lt = f"{rp[:-1].rstrip()} < " if rp.endswith("=") else f"{prefix}< "
  if pv == 0 or (pv < 1e-3 and 10.0 ** (exp := math.floor(math.log10(pv))) == 0): return f"{lt}10\u207b\u00b9\u2076"
  if pv >= 1e-3: return f"{prefix}{pv:.{d if pv >= 0.1 else max(3, d)}f}"
  m = pv / (10.0 ** exp)
  if round(m, d) >= 10: exp, m = exp + 1, 1.0
  return f"{prefix}{m:.{d}f} \u00d7 10{str(exp).translate(_SUP_TRANS)}"

def _rgb_lum(col: Any) -> float:
  if isinstance(col, str):
    s = col.strip()
    if m := re.fullmatch(r"#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", s):
      hx = "".join(c * 2 for c in m.group(1)) if len(m.group(1)) == 3 else m.group(1)
      r, g, b = (int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
      a = int(hx[6:8], 16) / 255.0 if len(hx) == 8 else 1.0
    else:
      from matplotlib.colors import to_rgba
      r, g, b, a = to_rgba(s)
  else:
    vs = [float(v) for v in col]
    r, g, b = vs[0], vs[1], vs[2]
    if max(r, g, b) > 1.0: r, g, b = r / 255.0, g / 255.0, b / 255.0
    a = min(1.0, max(0.0, (vs[3] / 255.0 if vs[3] > 1.0 else vs[3]) if len(vs) >= 4 else 1.0))
  comp = [min(1.0, max(0.0, c * a + (1.0 - a))) for c in (r, g, b)]
  lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in comp]
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

def wcag_text_color(rgba_or_hex: Any, dark: str = "#111827", light: str = "#FFFFFF") -> str:
  """Return dark or light color maximizing WCAG 2.1 linearized sRGB contrast."""
  lb, ld, ll = _rgb_lum(rgba_or_hex), _rgb_lum(dark), _rgb_lum(light)
  cr = lambda u, v: (max(u, v) + 0.05) / (min(u, v) + 0.05)
  return dark if cr(lb, ld) >= cr(lb, ll) else light

def add_clean_colorbar(
  fig: Any, mappable: Any, ax: Any, label: str = "", width: str = "3.8%", pad: str = "3%",
  symmetric_pm: bool = False, orientation: str = "vertical", ticks: Any = None, fontsize: float = 7.5,
) -> Any:
  """Attach an unrasterized axes-matched colorbar with slim 0.5pt border and Unicode minus ticks."""
  import matplotlib.ticker as mt
  from mpl_toolkits.axes_grid1 import make_axes_locatable
  cax = make_axes_locatable(ax).append_axes("right" if orientation == "vertical" else "bottom", size=width, pad=pad)
  cb = fig.colorbar(mappable, cax=cax, orientation=orientation)
  for art in ([cb.solids] if getattr(cb, "solids", None) is not None else []) + list(cax.collections) + list(cax.patches):
    if getattr(art, "get_rasterized", lambda: False)(): art.set_rasterized(False)
  cb.outline.set_linewidth(0.5); cb.outline.set_edgecolor("#6B7280")
  if ticks is not None: cb.set_ticks(ticks)
  from matplotlib.colors import LogNorm
  is_log = isinstance(getattr(mappable, "norm", None), LogNorm)
  def _f(v: float, _p: Any = None) -> str:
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
  work_dir = Path(env_probe_path).resolve().parent if env_probe_path else None
  probe_env.ensure_writable_mplconfig(work_dir)
  import matplotlib
  if matplotlib.get_backend().lower() != "agg": matplotlib.use("Agg")
  import matplotlib as mpl
  from cycler import cycler
  sd = _styles()
  sem, (p, pal) = _semantic_tokens(sd), _get_preset(style)
  cjk = bool(cjk or p.get("cjk_preferred"))
  fi, pw_ok, pw_pdf = {}, None, None
  if env_probe_path and Path(env_probe_path).is_file():
    ep = json.loads(Path(env_probe_path).read_text(encoding="utf-8"))
    fi, ee = (ep.get("fonts") or {}), (ep.get("environment") or {})
    pw_ok = bool(ee["playwright_launch_ok"]) if "playwright_launch_ok" in ee else None
    pw_pdf = bool(ee["playwright_pdf_ok"]) if "playwright_pdf_ok" in ee else None
  if not fi: fi = probe_env.probe_fonts(sd, work_dir=work_dir)
  lat = list(dict.fromkeys(f for f in (fi.get("font_fallback_chain_latin") or ["Arial", "DejaVu Sans"]) if f))[:4]
  if "DejaVu Sans" not in lat: lat.append("DejaVu Sans")
  ch = list(dict.fromkeys(f for f in (fi.get("font_fallback_chain_cjk" if cjk else "font_fallback_chain_latin") or lat) if f))[:4]
  for k in ("extracted_cjk_ttf", "cjk_ttf_path"):
    if cjk and (fp := fi.get(k)) and Path(fp).is_file():
      try:
        from matplotlib import font_manager
        font_manager.fontManager.addfont(str(fp))
      except Exception: pass
  lw = float(p["line_width_axes"])
  f_pan = float(p.get("font_size_panel_title", p.get("font_size_title", 9.5)))
  f_sup = float(p.get("font_size_suptitle", max(f_pan + 2.0, 11.5)))
  f_sub = float(p.get("font_size_subtitle", max(7.5, f_pan - 1.0)))
  f_ft = float(p.get("font_size_footnote", 7.0))
  mpl.rcParams.update({
    "svg.fonttype": "none", "svg.hashsalt": "source-value-charts-v2.0", "pdf.fonttype": 42, "ps.fonttype": 42,
    "axes.unicode_minus": True, "mathtext.default": "regular", "font.family": "sans-serif", "font.sans-serif": ch,
    "font.size": p["font_size_axis_label"], "axes.titlesize": f_pan, "figure.titlesize": f_sup, "figure.titleweight": "bold",
    "axes.labelsize": p["font_size_axis_label"], "axes.labelpad": 7.0 if cjk else 5.0,
    "axes.edgecolor": sem["spine"], "axes.labelcolor": sem["text"], "text.color": sem["text"],
    "xtick.labelsize": p["font_size_tick"], "ytick.labelsize": p["font_size_tick"],
    "xtick.color": sem["spine"], "ytick.color": sem["spine"],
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
  return {
    "preset": p, "palette": pal, "semantic": sem, "font_size_suptitle": f_sup, "font_size_panel_title": f_pan,
    "font_size_subtitle": f_sub, "font_size_footnote": f_ft, "font_chain": ch, "latin_chain": lat,
    "cjk": cjk, "mm_to_in": _mm_to_in, "linespacing": 1.5, "cjk_pdf_via_chromium": cjk_chr, "fontconfig_file": fc,
  }

# 2 / 6
def apply_axes_style(
  ax: Any, *, panel_label: str | None = None, title: str | None = None, gid: str | None = None,
  xlabel: str | None = None, ylabel: str | None = None,
  grid_y: bool = False, grid_x: bool = False, refline_y: float | None = None, label_x_pt: float | None = None,
) -> Any:
  import matplotlib as mpl
  from matplotlib.transforms import offset_copy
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
      want = 28.0 if my < 8 else min(46.0, 28.0 + (my - 7) * 3.5)
      x_off = -min(want, max(10.0, ax.get_position().x0 * float(ax.figure.get_figwidth()) * 72.0 - 6.0))
    else:
      x_off = float(label_x_pt)
    tr = offset_copy(ax.transAxes, fig=ax.figure, x=x_off, y=7.0, units="points")
    lbl = ax.text(0.0, 1.0, rl, transform=tr, fontsize=max(10.0, float(mpl.rcParams.get("axes.titlesize", 9.5)) + 1.0), fontweight="bold", va="baseline", ha="left", color="#111827")
    slug, h8 = re.sub(r"[^A-Za-z0-9]+", "_", rl).strip("_"), hashlib.sha1(rl.encode("utf-8")).hexdigest()[:8]
    lbl.set_gid(f"panel_label_{f'u_{h8}' if not slug else (f'{slug}_{h8[:6]}' if any(ord(c) > 127 for c in rl) else slug)}")
  return ax

# 3 / 6
def draw_rich_text(
  target: Any, x: float, y: float, segments: list[tuple[str, dict[str, Any]] | str],
  fontsize: float = 9.0, ha: str = "center", va: str = "center", coords: str | Any = None,
  color: str = "#111827", zorder: float = 6, **kwargs: Any,
) -> Any:
  global _RICH_TEXT_COUNTER
  import matplotlib as mpl
  from matplotlib.offsetbox import AnnotationBbox, HPacker, TextArea, VPacker
  _RICH_TEXT_COUNTER += 1
  cgid, lsp = kwargs.pop("gid", None), float(kwargs.pop("linespacing", 1.4))
  bbox, clip_on, rotation, pad_kw, alpha = kwargs.pop("bbox", None), kwargs.pop("clip_on", None), kwargs.pop("rotation", None), kwargs.pop("pad", None), kwargs.pop("alpha", None)
  gid = f"rich_text_{_RICH_TEXT_COUNTER}__{cgid}" if cgid else f"rich_text_{_RICH_TEXT_COUNTER}"
  rc = list(mpl.rcParams.get("font.sans-serif") or ["Arial", "DejaVu Sans"])
  cjk_m, lat = _style_chains(rc)
  lsegs: list[list[tuple[str, dict[str, Any]]]] = [[]]
  for seg in segments:
    ts, sd = (seg, {}) if isinstance(seg, str) else (str(seg[0]), dict(seg[1] or {}))
    for pi, part in enumerate(ts.split("\n")):
      if pi > 0: lsegs.append([])
      if part != "": lsegs[-1].append((part, sd))
  if len(lsegs) > 1 and not lsegs[-1]: lsegs.pop()
  rot = None
  if rotation is not None and len(lsegs) <= 1:
    try:
      rv = float(rotation)
      if rv % 360.0 != 0.0: rot = rv
    except (TypeError, ValueError): pass
  def _row(rs: list[tuple[str, dict[str, Any]]]) -> Any:
    ch = []
    for part, sd in (rs or [(" ", {})]):
      fs = "italic" if sd.get("italic") else sd.get("fontstyle", sd.get("style", "normal"))
      fw = "bold" if sd.get("bold") else sd.get("fontweight", sd.get("weight", "normal"))
      tp: dict[str, Any] = {"fontsize": sd.get("fontsize", fontsize), "color": sd.get("color", color), "fontstyle": fs, "fontweight": fw, **({"rotation": rot} if rot is not None else {})}
      if fam := sd.get("fontfamily", sd.get("family")): tp["fontfamily"] = fam
      elif nf := _resolve_text_font(part, fs, fw, rc, cjk_m, lat)[0]: tp["fontfamily"] = nf
      ch.append(TextArea(part, textprops=tp))
    if rot is not None and len(ch) > 1 and (rdeg := int(round(rot)) % 360) in (90, 270) and abs((rot % 360.0) - rdeg) < 1e-3:
      return VPacker(children=(list(reversed(ch)) if rdeg == 90 else ch), align="center", pad=0.0, sep=0.0)
    return HPacker(children=ch, align="baseline", pad=0.0, sep=0.0)
  pkr: Any = _row(lsegs[0] if lsegs else []) if len(lsegs) <= 1 else VPacker(children=[_row(r) for r in lsegs], align=(ha if ha in ("left", "center", "right") else "center"), pad=0.0, sep=max(1.5, float(fontsize) * max(0.2, lsp - 1.1)))
  is_fig, use_box = hasattr(target, "transFigure") and not hasattr(target, "transData"), isinstance(bbox, dict) and bool(bbox)
  ab = AnnotationBbox(
    pkr, (x, y), xycoords=(coords if coords is not None else (target.transFigure if is_fig else "axes fraction")),
    box_alignment=({"left": 0.0, "center": 0.5, "right": 1.0}.get(ha, 0.5), {"bottom": 0.0, "baseline": 0.0, "center": 0.5, "top": 1.0}.get(va, 0.5)),
    frameon=use_box, pad=float(pad_kw if pad_kw is not None else (0.22 if use_box else 0.0)), zorder=zorder,
    **({"bboxprops": dict(bbox)} if use_box else {}),
  )
  if clip_on is not None: ab.set_clip_on(bool(clip_on))
  if alpha is not None: ab.set_alpha(float(alpha))
  ab.set_gid(gid); target.add_artist(ab)
  return ab

# 4 / 6
def annotate_stacked_above(
  ax: Any, x: float, y_top: float, lines: list[str] | str, base_pt: float = 4.0,
  step_pt: float = 10.5, halo: bool = True, zorder: float = 6, fontsize: float = 8.0,
  color: str = "#111827", **kwargs: Any,
) -> list[Any]:
  from matplotlib.transforms import offset_copy
  ll = [lines] if isinstance(lines, str) else [str(s) for s in lines if str(s).strip()]
  eff = max(float(step_pt), float(fontsize) * (1.45 if any(_CJK_RE.search(s) for s in ll) else 1.28))
  bb = {"boxstyle": "round,pad=0.12", "facecolor": "white", "alpha": 0.96, "edgecolor": "none"} if halo else None
  return [ax.text(x, y_top, s, transform=offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(base_pt) + i * eff, units="points"), fontsize=fontsize, color=color, zorder=zorder, **{"ha": "center", "va": "bottom", "linespacing": 1.5, **({"bbox": bb} if bb else {}), **kwargs}) for i, s in enumerate(ll)]

# 5 / 6
def add_sig_bracket(
  ax: Any, x1: float, x2: float, y: float, text: str, h_pt: float = 4.0,
  text_offset_pt: float = 2.5, fontsize: float = 8.0, color: str = "#111827", lw: float = 0.85, zorder: float = 5,
) -> dict[str, Any]:
  from matplotlib.transforms import offset_copy
  tr_top = offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(h_pt), units="points")
  tr_txt = offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(h_pt) + float(text_offset_pt), units="points")
  line = ax.plot([x1, x2], [y, y], transform=tr_top, color=color, lw=lw, clip_on=False, zorder=zorder)[0]
  ticks = [ax.annotate("", xy=(xi, y), xytext=(0.0, float(h_pt)), xycoords="data", textcoords="offset points", arrowprops={"arrowstyle": "-", "lw": lw, "color": color, "shrinkA": 0, "shrinkB": 0}, annotation_clip=False, zorder=zorder) for xi in (x1, x2)]
  txt = ax.text(0.5 * (x1 + x2), y, str(text), transform=tr_txt, ha="center", va="bottom", fontsize=fontsize, color=color, zorder=zorder + 1, bbox={"boxstyle": "round,pad=0.12", "facecolor": "white", "alpha": 0.92, "edgecolor": "none"})
  return {"line": line, "ticks": ticks, "text": txt}

def mark_missing_point(ax: Any, x: float, y_ref: float, label: str = "NA", color: str = "#6B7280", dx: float = 0.0, dy: float = 0.0, fontsize: float = 7.0, gid: str | None = None) -> dict[str, Any]:
  from matplotlib.transforms import offset_copy
  mk = ax.plot([x], [y_ref], "o", ms=5.2, mfc="white", mec=color, mew=0.95, zorder=5, clip_on=False)[0]
  oy = 6.0 if (not dx and not dy) else float(dy)
  txt = ax.text(x, y_ref, str(label), transform=offset_copy(ax.transData, fig=ax.figure, x=float(dx), y=oy, units="points"), fontsize=fontsize, color=color, ha=("left" if dx > 0 else "right" if dx < 0 else "center"), va=("center" if dx and not dy else "top" if oy < 0 else "bottom"), zorder=6, bbox={"boxstyle": "round,pad=0.1", "fc": "white", "alpha": 0.92, "ec": "none"}) if str(label) else None
  if gid:
    mk.set_gid(str(gid))
    if txt is not None: txt.set_gid(f"{gid}_label")
  return {"marker": mk, "text": txt}

def _text_xy(tn: Any) -> tuple[float, float]:
  def _pf(s):
    try: return float(s.split()[0]) if s and s.strip() else None
    except ValueError: return None
  x, y, tf, n = _pf(tn.get("x")), _pf(tn.get("y")), tn.get("transform") or "", r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
  if x is None or y is None:
    if m := (re.search(rf"translate\(\s*({n})(?:[\s,]+({n}))?\s*\)", tf) or re.search(rf"rotate\(\s*{n}[\s,]+({n})[\s,]+({n})\s*\)", tf)):
      x, y = (_pf(m.group(1)) if x is None else x), (_pf(m.group(2) or "0") if y is None else y)
  return (x or 0.0, y or 0.0)

def _merge_rich_text_groups(root: Any) -> int:
  from lxml import etree
  _fs = lambda d: "; ".join(f"{k}: {v}" for k, v in d.items() if v)
  merged = 0
  for g in root.xpath(".//*[local-name()='g' and starts-with(@id, 'rich_text_')]"):
    tns = [t for t in g.xpath(".//*[local-name()='text']") if isinstance(t.tag, str)]
    if not tns: continue
    rot90 = len(tns) > 1 and all(re.search(r"rotate\(\s*(?:-90|\+?270)(?:\.0+)?(?:\s|,|\))", t.get("transform") or "") for t in tns)
    rot270 = (not rot90) and len(tns) > 1 and all(re.search(r"rotate\(\s*(?:\+?90|-270)(?:\.0+)?(?:\s|,|\))", t.get("transform") or "") for t in tns)
    rot_v = rot90 or rot270
    lines: list[tuple[float, list[Any]]] = []
    for tn in (sorted(tns, key=lambda t: (-_text_xy(t)[1] if rot90 else _text_xy(t)[1])) if rot_v else tns):
      kv = _text_xy(tn)[0 if rot_v else 1]
      if lines and abs(kv - lines[-1][0]) <= 1.5: lines[-1][1].append(tn)
      else: lines.append((kv, [tn]))
    built = []
    for _, rnodes in lines:
      f0 = rnodes[0]
      bs = parse_style_dict(f0.get("style") or "")
      bs.pop("font-style", None); bs.pop("font-weight", None)
      if "font" in bs: bs["font"] = re.sub(r"\b(?:italic|oblique|bold|bolder|lighter|\d{3})\b\s*", "", bs["font"], flags=re.IGNORECASE).strip()
      bs["text-anchor"] = "start"
      nt = etree.Element(f"{{{SVG_NS}}}text", {f"{{{XML_NS}}}space": "preserve", **{a: f0.get(a) for a in ("x", "y") if f0.get(a) is not None}, "style": _fs(bs)})
      tfs, cur = [], f0.getparent()
      while cur is not None and cur is not g:
        if isinstance(cur.tag, str) and cur.get("transform"): tfs.append(cur.get("transform"))
        cur = cur.getparent()
      tfs.reverse()
      if f0.get("transform"): tfs.append(f0.get("transform"))
      if tfs: nt.set("transform", " ".join(tfs))
      for tn in rnodes:
        if not (raw := "".join(tn.itertext())): continue
        ts = etree.SubElement(nt, f"{{{SVG_NS}}}tspan", {f"{{{XML_NS}}}space": "preserve"})
        st = parse_style_dict(tn.get("style") or "")
        tst = {p: st[p] for p in ("font", "font-family", "font-size", "font-style", "font-weight", "fill") if p in st}
        for a in ("font-style", "font-weight", "font-size", "fill"):
          if tn.get(a) and a not in tst: tst[a] = tn.get(a)
        if "font-style" not in tst:
          tst["font-style"] = "italic" if any(k in tst.get("font", "").lower() for k in ("italic", "oblique")) else "normal"
        if tst: ts.set("style", _fs(tst))
        ts.text = raw
      if len(nt): built.append(nt)
    if not built: continue
    for ch in list(g):
      if isinstance(ch.tag, str) and (ch.tag.endswith("}text") or ch.tag == "text" or ch.xpath(".//*[local-name()='text']")):
        g.remove(ch)
    for nt in built: g.append(nt)
    if "__" in (gv := g.get("id") or ""): g.set("id", gv.split("__", 1)[1])
    merged += 1
  return merged

def _sanitize_svg_glyph_fonts(root: Any) -> int:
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

def _format_log_tick(val: float, base: float = 10.0) -> str:
  if not math.isfinite(val): return ""
  if val == 0.0: return "0"
  sgn, av = ("−" if val < 0 else ""), abs(val)
  if abs(base - 10.0) < 1e-6:
    if 1e-2 * (1.0 - 1e-9) <= av <= 1e4 * (1.0 + 1e-9): return f"{sgn}{av:.6g}"
    exp = math.floor(math.log10(av) + 1e-12)
    mant = av / (10.0 ** exp)
    if abs(mant - 10.0) < 1e-6: exp, mant = exp + 1, 1.0
    sup = str(exp).translate(_SUP_TRANS)
    return f"{sgn}10{sup}" if abs(mant - 1.0) < 1e-6 else f"{sgn}{mant:.3g}×10{sup}"
  eb = round(math.log(av, base))
  if abs(av - base ** eb) / max(av, 1e-30) < 1e-6:
    return f"{sgn}{av:.6g}" if (1e-2 <= av <= 1e4 and abs(av - round(av, 4)) < 1e-6) else f"{sgn}{base:g}{str(eb).translate(_SUP_TRANS)}"
  return f"{sgn}{av:.4g}"

def _sanitize_log_axes(fig: Any) -> int:
  import matplotlib.ticker as mt
  class _SafeMinor(mt.Formatter):
    def __init__(self, o: Any, b: float = 10.0) -> None: self._o, self._b = o, b
    def set_axis(self, a: Any) -> None: super().set_axis(a); self._o.set_axis(a)
    def set_locs(self, locs: Any = None) -> None: super().set_locs(locs); self._o.set_locs(locs)
    def __call__(self, x: float, pos: Any = None) -> str: return _format_log_tick(x, self._b) if self._o(x, pos) else ""
  lfmts, n = (mt.LogFormatterSciNotation, mt.LogFormatterMathtext), 0
  for ax in list(fig.axes):
    for axis in (ax.xaxis, ax.yaxis):
      try: sc = axis.get_scale()
      except Exception: continue
      maj, minf = axis.get_major_formatter(), axis.get_minor_formatter()
      if sc in ("log", "symlog") or isinstance(maj, lfmts):
        if isinstance(maj, lfmts):
          b = float(getattr(maj, "_base", 10.0) or 10.0)
          axis.set_major_formatter(mt.FuncFormatter(lambda v, pos=None, _b=b: _format_log_tick(v, _b))); n += 1
        if isinstance(minf, lfmts):
          axis.set_minor_formatter(_SafeMinor(minf, float(getattr(minf, "_base", 10.0) or 10.0))); n += 1
      elif isinstance(maj, mt.ScalarFormatter) and getattr(maj, "_useMathText", False):
        maj.set_useMathText(False); n += 1
  return n

def _unrasterize_colorbars(fig: Any) -> int:
  n, q, seen = 0, list(fig.axes), set()
  while q:
    ax = q.pop(0)
    if id(ax) in seen: continue
    seen.add(id(ax)); q.extend(getattr(ax, "child_axes", ()) or ())
    cb = getattr(ax, "_colorbar", None)
    for art in ([cb.solids] if (cb is not None and getattr(cb, "solids", None) is not None) else []) + list(ax.collections) + list(ax.patches):
      if (cb is not None or ax.get_label() == "<colorbar>" or type(art).__name__ in ("QuadMesh", "PolyCollection")) and getattr(art, "get_rasterized", lambda: False)():
        art.set_rasterized(False); n += 1
  return n

def _sanitize_figure_texts(fig: Any) -> dict[str, int]:
  import matplotlib as mpl
  from matplotlib.text import Text
  rc = list(mpl.rcParams.get("font.sans-serif") or ["Arial", "DejaVu Sans"])
  cjk_m, lat = _style_chains(rc)
  nodes: list[Any] = list(fig.findobj(Text))
  q, ax_seen = list(fig.axes), set()
  while q:
    ax = q.pop(0)
    if id(ax) in ax_seen: continue
    ax_seen.add(id(ax)); q.extend(getattr(ax, "child_axes", ()) or ())
    if (lg := ax.get_legend()) is not None: nodes.extend(lg.get_texts())
    for axis in (ax.xaxis, ax.yaxis):
      nodes.append(axis.get_offset_text())
      for tk in list(axis.get_major_ticks()) + list(axis.get_minor_ticks()): nodes.extend((tk.label1, tk.label2))
  it_n = tf_n = 0
  seen_t: set[int] = set()
  for txt in nodes:
    if txt is None or id(txt) in seen_t: continue
    seen_t.add(id(txt))
    if not (s := txt.get_text()): continue
    if "\n" in s and float(txt.get_linespacing() if hasattr(txt, "get_linespacing") else getattr(txt, "_linespacing", 1.2)) <= 1.26:
      txt.set_linespacing(1.42)
    fams = txt.get_fontfamily()
    cur = list(dict.fromkeys(x for f in (fams if isinstance(fams, (list, tuple)) else [fams]) for x in (rc if str(f or "").strip().lower() in ("sans-serif", "sans") else ([str(f).strip()] if str(f or "").strip() else [])))) or rc
    nf, it_sw, tf_sw = _resolve_text_font(s, txt.get_fontstyle(), str(txt.get_fontweight()), cur, cjk_m, lat)
    if nf: txt.set_fontfamily(nf)
    it_n, tf_n = it_n + int(it_sw), tf_n + int(tf_sw)
  return {"italic_latin_fixed": it_n, "tofu_guard_fixed": tf_n}

def _audit_live_axes(fig: Any) -> list[str]:
  warns: list[str] = []
  try:
    from matplotlib.container import BarContainer
    from matplotlib.patches import Rectangle
  except Exception: return warns
  def _fnums(seq):
    res = []
    for v in seq:
      try:
        fv = float(v)
        if math.isfinite(fv): res.append(fv)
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
          tip = (p.get_x() + p.get_width()) if horiz else (p.get_y() + p.get_height())
          if math.isfinite(tip):
            if not horiz: bars.append(tip)
            if (tip > xmax + xtol or tip < xmin - xtol) if horiz else (tip > ymax + ytol or tip < ymin - ytol): out = True
      if bars and min(bars) > 0 and ymin > 0 and ax.get_yscale() not in ("log", "symlog"):
        warns.append(f"{aid}: non-zero bar baseline (ymin={ymin:.4g} > 0)")
      if not out:
        for ln in ax.lines:
          if not ln.get_visible() or ln.get_transform() != ax.transData: continue
          if any(v < xmin - xtol or v > xmax + xtol for v in _fnums(ln.get_xdata(orig=False))) or any(v < ymin - ytol or v > ymax + ytol for v in _fnums(ln.get_ydata(orig=False))):
            out = True; break
      if out: warns.append(f"{aid}: data point/bar tip outside_axis (>2% beyond axis limits)")
    except Exception: continue
  return warns

def write_element_mapping(
  out_path: str | Path | None, elements: list[dict[str, Any]], *,
  svg_file: str = "", svg_sha256: str = "", total_svg_groups: int = 0,
  svg_layers: list[str] | None = None, rich_text_groups_merged: int = 0,
  dom_verified_count: int | None = None, extra_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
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
  payload: dict[str, Any] = {"schema_version": "2.0", "svg_file": svg_file, "svg_sha256": svg_sha256, "total_svg_groups": int(total_svg_groups), "svg_layers": list(svg_layers or []), "rich_text_groups_merged": int(rich_text_groups_merged), "binding_count": len(elems), "dom_verified_count": matched, "elements": elems, "cell_to_marks": c2m, "mark_to_cells": m2c}
  if extra_metadata: payload["metadata"] = extra_metadata
  if out_path is not None: _write_json_atomic(out_path, payload)
  return payload

# 6 / 6
def save_clean_svg(
  fig: Any, out_svg: str | Path, *, out_pdf: str | Path | None = None, out_png: str | Path | None = None,
  dpi: int = 300, group_renames: dict[str, str] | None = None, element_bindings: list[dict[str, Any]] | None = None,
  mapping_out: str | Path | None = None, env_probe_path: str | Path | None = None,
  extra_metadata: dict[str, Any] | None = None, bbox_inches: str | None = None,
  meta_out: str | Path | None = None,
) -> dict[str, Any]:
  svg_p, pdf_p, png_p = Path(out_svg), (Path(out_pdf) if out_pdf else None), (Path(out_png) if out_png else None)
  for p in (svg_p, pdf_p, png_p):
    if p is not None: p.parent.mkdir(parents=True, exist_ok=True)
  ep = json.loads(Path(env_probe_path).read_text(encoding="utf-8")) if (env_probe_path and Path(env_probe_path).is_file()) else {}
  fm, em = ep.get("fonts") or _LAST_STYLE_META, ep.get("environment") or {}
  fc = fm.get("fontconfig_file")
  allow_pw = (em.get("playwright_launch_ok", _LAST_STYLE_META.get("playwright_launch_ok")) is not False) and (pdf_p is None or em.get("playwright_pdf_ok", _LAST_STYLE_META.get("playwright_pdf_ok")) is not False)
  _unrasterize_colorbars(fig); _sanitize_log_axes(fig)
  with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message=r"Glyph .* missing from font")
    fig.canvas.draw()
  live_w = _audit_live_axes(fig); _sanitize_figure_texts(fig)
  import matplotlib as mpl
  kw: dict[str, Any] = {"facecolor": fig.get_facecolor(), **({"bbox_inches": bbox_inches} if bbox_inches is not None else {})}
  def _build_svg(t: Path):
    with mpl.rc_context({"svg.hashsalt": mpl.rcParams.get("svg.hashsalt") or "source-value-charts-v2.2"}):
      fig.savefig(t, format="svg", metadata={"Date": None}, **kw)
    tree, rt = _parse_svg_tree(t)
    mg = _merge_rich_text_groups(rt); _sanitize_svg_glyph_fonts(rt)
    for oid, nid in (group_renames or {}).items():
      for el in rt.xpath(".//*[@id=$eid]", eid=str(oid)): el.set("id", str(nid))
    mt_n, rcs = 0, []
    for b in list(element_bindings or []):
      ms = rt.xpath(".//*[@id=$eid]", eid=sid) if (sid := str(b.get("svg_id") or "")) else []
      if ms:
        mt_n += 1
        for sk in ("source_file", "source_row", "source_col", "value", "sd", "entity", "unit"):
          if b.get(sk) is not None: ms[0].set("data-" + sk.replace("_", "-"), str(b[sk]))
      rcs.append({**b, "dom_verified": bool(ms)})
    tree.write(str(t), encoding="utf-8", xml_declaration=True, pretty_print=False)
    return rt, mg, mt_n, rcs
  root, merged, matched, recs = _stage_atomic(svg_p, _build_svg)
  w_mm, h_mm = _dims_from_root_mm(root)
  svg_hash, backend, png_info = sha256_file(svg_p), "matplotlib_dual_export", {}
  _png_at = lambda dst: _stage_atomic(dst, lambda t: (fig.savefig(t, format="png", dpi=dpi, **kw), _composite_rgba_white_and_stamp_dpi(t, dpi=dpi))[1])
  def _ren_fb(tag: str) -> str:
    nonlocal png_info
    ren = render_svg_to_pdf_and_png(svg_p, pdf_path=pdf_p, png_path=png_p, dpi=dpi, fontconfig_file=fc, allow_chromium=allow_pw)
    if png_p and png_p.is_file():
      png_info = _stage_atomic(png_p, lambda t: (shutil.copy2(png_p, t), _composite_rgba_white_and_stamp_dpi(t, dpi=dpi))[1])
    return f"{tag}:{ren['backend']}"
  if bool(fm.get("pdf_cjk_via_chromium") and _CJK_RE.search("".join(root.itertext()))) and (pdf_p or png_p):
    backend = _ren_fb("chromium_cff_cjk")
    if png_p is not None and not png_p.is_file():
      png_info, backend = _png_at(png_p), f"{backend}+agg_png"
  else:
    fb = False
    if pdf_p is not None:
      try: _stage_atomic(pdf_p, lambda t: fig.savefig(t, format="pdf", metadata={"CreationDate": None, "ModDate": None}, **kw))
      except Exception: backend, fb = _ren_fb("chromium_pdf_fallback"), True
    if png_p is not None and not fb: png_info = _png_at(png_p)
  layers = [g.get("id") for g in root.xpath(".//*[local-name()='g' and @id]") if isinstance(g.tag, str) and g.get("id")]
  em_meta = dict(extra_metadata) if isinstance(extra_metadata, dict) else ({} if extra_metadata is None else {"extra": extra_metadata})
  if live_w: em_meta["live_axis_warnings"] = live_w
  write_element_mapping(mapping_out, recs, svg_file=svg_p.name, svg_sha256=svg_hash, total_svg_groups=len(layers), svg_layers=[ly for ly in layers if not NOISE_LAYER_RE.match(ly)][:40], rich_text_groups_merged=merged, dom_verified_count=matched, extra_metadata=(em_meta or None))
  meta = _export_meta(backend, svg_hash, pdf_p, png_p, dpi, w_mm, h_mm, meta_out)
  return {"backend": backend, "svg": svg_p.as_posix(), "pdf": pdf_p.as_posix() if pdf_p else None, "png": png_p.as_posix() if png_p else None, "rich_text_groups_merged": merged, "live_axis_warnings": live_w, **meta, **png_info}

def _parse_len_opt_mm(raw: str | None, fb_px: float) -> float | None:
  if not raw or not (m := re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-z%]*)\s*$", raw.strip(), re.IGNORECASE)):
    return None
  v, u = float(m.group(1)), m.group(2).lower()
  if not math.isfinite(v) or v <= 0: return None
  return ((fb_px * v / 100.0) * 25.4 / 96.0) if u == "%" else {"mm": v, "cm": v * 10.0, "in": v * 25.4, "pt": v * 25.4 / 72.0}.get(u, v * 25.4 / 96.0)

def _parse_svg_length_mm(raw, fb_px: float) -> float:
  return v if (v := _parse_len_opt_mm(raw, fb_px)) is not None else fb_px * 25.4 / 96.0

def _dims_from_root_mm(root: Any) -> tuple[float, float]:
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

def parse_svg_dimensions_mm(svg_path: Path) -> tuple[float, float]:
  return _dims_from_root_mm(_parse_svg_tree(svg_path)[1])

def _is_svg_pfx(k: str | None, v: Any) -> bool:
  return bool(k) and (v == SVG_NS or (k == "svg" and str(v).rstrip("/").lower() == SVG_NS.lower()))

def _clone_no_svg_pfx(el: Any, is_root: bool = False) -> Any:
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

def sanitize_svg_for_html5(svg_path: Path) -> str:
  from lxml import etree
  _, root = _parse_svg_tree(svg_path)
  for sc in root.xpath(".//*[local-name()='script']"):
    if sc.getparent() is not None: sc.getparent().remove(sc)
  if any(_is_svg_pfx(k, v) for el in root.iter() if isinstance(el.tag, str) for k, v in (el.nsmap or {}).items()):
    root = _clone_no_svg_pfx(root, True); etree.cleanup_namespaces(root)
  return etree.tostring(root, encoding="unicode")

def _pdf_has_real_fonts(pdf_path: Path, expect_cjk: bool = False):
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
          if tool == "pdffonts":
            fn = sum(1 for ln in (pr.stdout or "").splitlines()[2:] if (m := re.search(r"\s+(yes|no)\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$", ln)) and m.group(1) == "yes")
          else:
            txt = (pr.stdout or "").strip()
            cn, cok = len(txt), (not expect_cjk or bool(_CJK_RE.search(txt)))
      except Exception: pass
  return (True, fn, cn) if (fn >= 1 and cn >= 5 and cok) else ((not probed and pdf_path.is_file() and pdf_path.stat().st_size > 200), fn, cn)

def _render_png_from_pdf(pdf_path: Path, png_path: Path, dpi: int = 300) -> bool:
  try:
    import fitz
    with fitz.open(str(pdf_path)) as doc:
      doc[0].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False).save(str(png_path))
    _composite_rgba_white_and_stamp_dpi(png_path, dpi=dpi)
    return True
  except Exception: pass
  if shutil.which("pdftoppm"):
    with tempfile.TemporaryDirectory(prefix="svc_p2p_") as td:
      subprocess.run(["pdftoppm", "-png", "-singlefile", "-r", str(dpi), str(pdf_path), str(Path(td) / "o")], check=False, capture_output=True, timeout=30)
      if (gen := Path(td) / "o.png").is_file():
        shutil.copy2(gen, png_path); _composite_rgba_white_and_stamp_dpi(png_path, dpi=dpi)
        return True
  return False

def render_svg_to_pdf_and_png(
  svg_path: str | Path, pdf_path: str | Path | None = None, png_path: str | Path | None = None,
  dpi: int = 300, prefer_backend: str = "auto", fontconfig_file: str | None = None,
  allow_chromium: bool = True, env_probe_path: str | Path | None = None, meta_out: str | Path | None = None,
) -> dict[str, Any]:
  """Zero-cairosvg cascade with atomic staging: playwright_chromium -> rsvg-convert -> inkscape -> fitz."""
  if env_probe_path:
    try:
      if (ep := Path(env_probe_path)).is_file():
        pd = json.loads(ep.read_text(encoding="utf-8"))
        fontconfig_file = fontconfig_file or (pd.get("fonts") or {}).get("fontconfig_file")
        ed = pd.get("environment") or {}
        if allow_chromium and (ed.get("playwright_launch_ok") is False or (pdf_path is not None and ed.get("playwright_pdf_ok") is False)):
          allow_chromium = False
    except Exception: pass
  svg_p, pdf_p, png_p = Path(svg_path).resolve(), (Path(pdf_path).resolve() if pdf_path else None), (Path(png_path).resolve() if png_path else None)
  for p in (pdf_p, png_p):
    if p is not None: p.parent.mkdir(parents=True, exist_ok=True)
  w, h = parse_svg_dimensions_mm(svg_p)
  svg_hash, px_w, svg_clean = sha256_file(svg_p), max(64, int(round(w * dpi / 25.4))), sanitize_svg_for_html5(svg_p)
  expect_cjk, attempts = bool(_CJK_RE.search(svg_clean)), []
  backends = [b for b in ([prefer_backend] if prefer_backend != "auto" else ["playwright_chromium", "rsvg-convert", "inkscape", "fitz"]) if b != "cairosvg" and (allow_chromium or b != "playwright_chromium")]
  sub_env = {**os.environ, "SOURCE_DATE_EPOCH": "946684800", **({"FONTCONFIG_FILE": str(fontconfig_file)} if (sys.platform.startswith("linux") and fontconfig_file and Path(fontconfig_file).is_file()) else {})}
  _run = lambda cmd, t=30: subprocess.run(cmd, env=sub_env, check=True, capture_output=True, timeout=t)
  def _adopt(dst, tmp, pre):
    if dst and tmp and not tmp.is_file() and (cs := _file_sig(dst)) is not None and cs != pre: os.replace(dst, tmp)
  for b in backends:
    t_pdf, t_png = (_tmp_sibling(pdf_p) if pdf_p else None), (_tmp_sibling(png_p) if png_p else None)
    pre_pdf, pre_png = _file_sig(pdf_p), _file_sig(png_p)
    try:
      if b == "playwright_chromium":
        from playwright.sync_api import sync_playwright
        html = f"<!doctype html><html><head><meta charset='utf-8'><style>@page{{size:{w}mm {h}mm;margin:0;}}html,body{{margin:0;padding:0;width:{w}mm;height:{h}mm;overflow:hidden;background:#fff;}}body>svg{{display:block;width:{w}mm;height:{h}mm;}}</style></head><body>{svg_clean}</body></html>"
        with sync_playwright() as p:
          br = probe_env.launch_chromium_safe(p, fontconfig_file=fontconfig_file)
          try:
            pg = br.new_page(viewport={"width": max(64, int(round(w * 96 / 25.4))), "height": max(64, int(round(h * 96 / 25.4)))}, device_scale_factor=max(1.0, dpi / 96.0))
            pg.set_default_timeout(15000)
            pg.route("**/*", lambda r: r.abort() if r.request.url.startswith(("http://", "https://")) else r.continue_())
            pg.set_content(html, wait_until="load"); pg.evaluate("async () => { await document.fonts.ready; }"); pg.emulate_media(media="print")
            if t_pdf: pg.pdf(path=str(t_pdf), width=f"{w}mm", height=f"{h}mm", page_ranges="1", print_background=True, margin={"top": "0", "right": "0", "bottom": "0", "left": "0"})
            if t_png and not (t_pdf and t_pdf.is_file() and _render_png_from_pdf(t_pdf, t_png, dpi=dpi)):
              pg.screenshot(path=str(t_png), full_page=False); _composite_rgba_white_and_stamp_dpi(t_png, dpi=dpi)
          finally: br.close()
      elif b in ("rsvg-convert", "inkscape") and shutil.which(b):
        to = 30 if b == "rsvg-convert" else 45
        if t_pdf:
          _run(["rsvg-convert", "-f", "pdf", "--dpi-x=96", "--dpi-y=96", "-o", str(t_pdf), str(svg_p)] if b == "rsvg-convert" else ["inkscape", str(svg_p), "--export-type=pdf", f"--export-filename={t_pdf}"], to)
          _adopt(pdf_p, t_pdf, pre_pdf)
        if t_png:
          _run(["rsvg-convert", "-f", "png", "-w", str(px_w), "--background-color=white", "-o", str(t_png), str(svg_p)] if b == "rsvg-convert" else ["inkscape", str(svg_p), "--export-type=png", f"--export-dpi={dpi}", "--export-background=#ffffff", "--export-background-opacity=1.0", f"--export-filename={t_png}"], to)
          _adopt(png_p, t_png, pre_png)
          if t_png.is_file(): _composite_rgba_white_and_stamp_dpi(t_png, dpi=dpi)
      elif b == "fitz":
        import fitz
        with fitz.open(str(svg_p)) as src: pb = src.convert_to_pdf()
        if t_pdf: t_pdf.write_bytes(pb)
        if t_png and not (t_pdf and t_pdf.is_file() and _render_png_from_pdf(t_pdf, t_png, dpi=dpi)):
          with fitz.open("pdf", pb) as d: d[0].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False).save(str(t_png))
          _composite_rgba_white_and_stamp_dpi(t_png, dpi=dpi)
      else: continue
      p_ok, fc, ch = _pdf_has_real_fonts(t_pdf, expect_cjk=expect_cjk) if (t_pdf and t_pdf.is_file()) else ((pdf_p is None), 0, 0)
      g_ok = (t_png is None) or (t_png.is_file() and t_png.stat().st_size > 200)
      attempts.append({"backend": b, "pdf_ok": p_ok, "png_ok": g_ok, "fonts": fc, "chars": ch})
      if p_ok and g_ok:
        if t_pdf and pdf_p: os.replace(t_pdf, pdf_p)
        if t_png and png_p: os.replace(t_png, png_p)
        return {"backend": b, "pdf_ok": p_ok, "png_ok": g_ok, "attempts": attempts, **_export_meta(b, svg_hash, pdf_p, png_p, dpi, w, h, meta_out)}
    except Exception as exc:
      attempts.append({"backend": b, "error": f"{type(exc).__name__}: {exc}"})
    finally:
      _unlink_q(t_pdf); _unlink_q(t_png)
  return {"backend": "fallback_exhausted", "renderer": "fallback_exhausted", "svg_sha256": svg_hash, "pdf_sha256": None, "png_sha256": None, "width_mm": w, "height_mm": h, "dpi": dpi, "pdf_ok": not pdf_p, "png_ok": not png_p, "attempts": attempts}

def _est_lines(text: str, pt: float, w_in: float) -> int:
  av = max(0.8, w_in - 0.04)
  return sum(max(1, math.ceil(sum((1.05 if ord(c) > 127 else 0.54) * pt / 72.0 for c in ln) / av)) for ln in (str(text).splitlines() or [""])) if text else 0

def normalize_pptx_package(pptx_path: str | Path) -> Path:
  """Rewrite PPTX ZIP atomically with sorted entries, 1980-01-01 timestamps, and fixed core.xml."""
  from lxml import etree
  dst = Path(pptx_path).resolve()
  with zipfile.ZipFile(dst, "r") as zin:
    entries = [(nm, zin.read(nm)) for nm in sorted(set(zin.namelist()))]
  c_tags = (
    ("{http://purl.org/dc/elements/1.1/}creator", "source-value-charts", 0),
    ("{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}lastModifiedBy", "source-value-charts", 0),
    ("{http://purl.org/dc/terms/}created", "2000-01-01T00:00:00Z", 1),
    ("{http://purl.org/dc/terms/}modified", "2000-01-01T00:00:00Z", 1),
  )
  def _write(tmp: Path):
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
            if (rv := rt.find("{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}revision")) is not None:
              rv.text = "1"
            data = etree.tostring(rt, xml_declaration=True, encoding="UTF-8", standalone=True)
          except Exception: pass
        zi = zipfile.ZipInfo(filename=nm, date_time=(1980, 1, 1, 0, 0, 0))
        zi.compress_type, zi.create_system, zi.external_attr = zipfile.ZIP_DEFLATED, 3, 0o644 << 16
        zo.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
  _stage_atomic(dst, _write)
  return dst

def build_pptx_preview(
  png_path: str | Path, pptx_path: str | Path, title: str = "", caption: str = "", notes: str = "",
  preview_png: str | Path | None = None, env_probe_path: str | Path | None = None,
  kicker: str = "", takeaways: str | list[str] = "", source_note: str = "", slide_num: str = "",
) -> dict[str, Any]:
  from lxml import etree
  from PIL import Image
  from pptx import Presentation
  from pptx.dml.color import RGBColor
  from pptx.enum.shapes import MSO_SHAPE
  from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
  from pptx.oxml.ns import qn
  from pptx.util import Inches, Pt
  rgb = lambda hx: RGBColor(int(hx.lstrip("#")[0:2], 16), int(hx.lstrip("#")[2:4], 16), int(hx.lstrip("#")[4:6], 16))
  png_p, pptx_p, sem, ep_f = Path(png_path).resolve(), Path(pptx_path).resolve(), _semantic_tokens(), {}
  pptx_p.parent.mkdir(parents=True, exist_ok=True)
  if env_probe_path:
    try:
      if (ep_p := Path(env_probe_path)).is_file(): ep_f = json.loads(ep_p.read_text(encoding="utf-8")).get("fonts") or {}
    except Exception: pass
  if not ep_f and not {"latin_recommended", "cjk_recommended"}.issubset(_LAST_STYLE_META):
    try:
      ep_f = probe_env.probe_fonts(_styles()) or {}
      for k in ("latin_recommended", "cjk_recommended", "fontconfig_file"): _LAST_STYLE_META.setdefault(k, ep_f.get(k))
    except Exception: pass
  fc_file = ep_f.get("fontconfig_file") or _LAST_STYLE_META.get("fontconfig_file")
  lat = ep_f.get("latin_recommended") or _LAST_STYLE_META.get("latin_recommended") or (_LAST_STYLE_META.get("latin_chain") or ["Arial"])[0]
  cjk = ep_f.get("cjk_recommended") or _LAST_STYLE_META.get("cjk_recommended") or next((f for f in (_LAST_STYLE_META.get("font_chain") or []) if _is_cjk_font(f)), "Microsoft YaHei" if sys.platform.startswith("win") else "Noto Sans CJK SC")
  ks, ts, cs, ss, ns = (str(v or "").strip() for v in (kicker, title, caption, source_note, slide_num))
  pills = [str(x).strip() for x in (takeaways if isinstance(takeaways, (list, tuple)) else str(takeaways or "").split("|")) if str(x).strip()][:6]
  W, H, MCW, PAD, TOP_Y = 13.333, 7.5, 12.13, 0.11, 0.20
  has_ft = bool(ss or ns)
  ft_h, ft_top, c_gap = (0.22 if has_ft else 0.0), (H - 0.36 if has_ft else H - 0.16), (0.11 if cs else 0.0)
  with Image.open(png_p) as im: asp = im.size[0] / max(im.size[1], 1)
  def _fit_t(w: float) -> tuple[float, float]:
    if not ts: return 18.0, 0.0
    for pt in (18.0, 17.0, 16.0):
      if _est_lines(ts, pt, w) <= 1: return pt, pt * 1.28 / 72.0 + 0.04
    for pt in (17.0, 16.0, 15.0, 14.0):
      if (ln := _est_lines(ts, pt, w)) <= 2: return pt, ln * (pt * 1.24 / 72.0) + 0.04
    return 14.0, min(0.88, _est_lines(ts, 14.0, w) * (14.0 * 1.22 / 72.0) + 0.04)
  def _fit_c(w: float, mh: float) -> tuple[float, float]:
    if not cs: return 10.0, 0.0
    for pt in (10.5, 10.0, 9.5, 9.0, 8.5, 8.0, 7.5, 7.0):
      if (nd := _est_lines(cs, pt, w) * (pt * 1.28 / 72.0) + 0.04) <= mh: return pt, nd
    return 7.0, mh
  _ptw = lambda s, pt, b=True: sum((1.02 if ord(c) > 0x2E80 else 0.59) * pt for c in s) * (1.08 if b else 1.0) / 72.0
  def _lpills(w: float):
    if not pills: return 8.8, [], False, 0.0
    gap, pt_u, rws = 0.10, 8.8, []
    for c in (8.8, 8.2, 7.6, 7.0):
      pt_u, rws = c, [max(0.85, (tw := _ptw(s, c)) + 0.28, tw / 0.95 + 0.12) for s in pills]
      if sum(rws) + gap * (len(pills) - 1) <= w: break
    av = max(0.5, w - gap * (len(pills) - 1))
    ov = sum(rws) > av
    ws = [rw * (av / max(sum(rws), 0.1) if ov else 1.0) for rw in rws]
    if not (ov or any(_ptw(s, pt_u) > max(0.2, pw - 0.12) * 0.96 for s, pw in zip(pills, ws))): return pt_u, ws, False, 0.28
    nl = max(1, min(3, max(math.ceil(_ptw(s, pt_u) / max(0.2, (pw - 0.12) * 0.96)) for s, pw in zip(pills, ws))))
    return pt_u, ws, True, (0.28 if nl <= 1 else (0.46 if nl == 2 else 0.62))
  cw, min_cw = MCW, (6.8 if (ts or cs or pills) else 0.0)
  hw, t_pt, t_h, c_pt, c_h, dw, dh, ch, hdr_h = MCW, 18.0, 0.0, 10.0, 0.0, MCW - 2 * PAD, 4.5, 4.72, 0.0
  p_pt, pws, p_wrap, pill_h = 8.8, [], False, 0.0
  for _ in range(3):
    hw = max(cw, min(MCW, 11.8))
    t_pt, t_h = _fit_t(hw)
    p_pt, pws, p_wrap, pill_h = _lpills(hw)
    hdr_h = (0.21 if ks else 0.0) + t_h + (0.15 if (ks or ts) else 0.0) + (pill_h + 0.10 if pills else 0.0)
    c_pt, c_h = _fit_c(hw, min(1.55, max(0.45, (ft_top - TOP_Y - hdr_h) * 0.28)) if cs else 0.0)
    av_h = max(1.8, ft_top - TOP_Y - hdr_h - c_gap - c_h - (0.06 if has_ft else 0.0))
    mw, mh = MCW - 2 * PAD, max(1.5, av_h - 2 * PAD)
    dw, dh = (mw, mw / asp) if (mw / asp <= mh) else (mh * asp, mh)
    ch, cw = dh + 2 * PAD, min(MCW, max(dw + 2 * PAD, min_cw))
  hw = max(cw, min(MCW, 11.8))
  hx0, card_y = (W - hw) / 2.0, TOP_Y + hdr_h
  if cs: c_pt, c_h = _fit_c(hw, max(0.28, ft_top - (0.06 if has_ft else 0.0) - (card_y + ch + c_gap)))
  prs = Presentation()
  prs.slide_width, prs.slide_height = Inches(W), Inches(H)
  sl = prs.slides.add_slide(prs.slide_layouts[6])
  sl.background.fill.solid(); sl.background.fill.fore_color.rgb = rgb("#F8FAFC")
  def _rect(x, y, w, h, fill, line=None, lpt=0.75, rnd=False):
    sh = sl.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rnd else MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    if rnd and sh.adjustments: sh.adjustments[0] = 0.35
    sh.fill.solid(); sh.fill.fore_color.rgb = rgb(fill)
    if line: sh.line.color.rgb = rgb(line); sh.line.width = Pt(lpt)
    else: sh.line.fill.background()
    sh.shadow.inherit = False
    return sh
  def _run(r, txt, pt, hx, bold=False):
    r.text, r.font.size, r.font.bold, r.font.color.rgb, r.font.name = txt, Pt(pt), bold, rgb(hx), lat
    try:
      rpr = r._r.get_or_add_rPr()
      le = rpr.find(qn("a:latin"))
      if le is None: le = etree.SubElement(rpr, qn("a:latin"))
      le.set("typeface", lat)
      ea = rpr.find(qn("a:ea"))
      if ea is None: ea = etree.Element(qn("a:ea")); le.addnext(ea)
      ea.set("typeface", cjk)
    except Exception: pass
  def _tbox(x, y, w, h, txt, pt, hx, bold=False, al=PP_ALIGN.LEFT):
    tf = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(max(0.16, h))).text_frame
    tf.word_wrap, tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom = True, 0, 0, 0, 0
    ps = str(txt).splitlines() or [""]
    for i, ln in enumerate(ps):
      p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
      p.alignment, p.space_before, p.space_after = al, Pt(0), Pt(1.5 if i < len(ps) - 1 else 0)
      _run(p.add_run(), ln, pt, hx, bold)
  _rect(hx0, 0.0, hw, 0.06, sem["accent_bar"])
  cy = TOP_Y
  if ks: _tbox(hx0, cy, hw, 0.20, ks.upper() if ks.isascii() else ks, 8.5, sem["accent_bar"], True); cy += 0.21
  if ts: _tbox(hx0, cy, hw, t_h, ts, t_pt, sem["text"], True); cy += t_h
  if ks or ts: _rect(hx0, cy + 0.055, hw, 0.014, sem["card_border"]); cy += 0.15
  if pills:
    px, vp = hx0, Inches(0.02 if p_wrap else 0)
    for s, pw in zip(pills, pws):
      sh = _rect(px, cy, pw, pill_h, "#EEF2F7", "#CBD5E1", 0.6, True)
      if pill_h > 0.32 and sh.adjustments: sh.adjustments[0] = 0.18
      tf = sh.text_frame
      tf.word_wrap, tf.vertical_anchor, tf.margin_left, tf.margin_right, tf.margin_top, tf.margin_bottom = p_wrap, MSO_ANCHOR.MIDDLE, Inches(0.06), Inches(0.06), vp, vp
      p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
      _run(p.add_run(), s, p_pt, "#1E293B", True); px += pw + 0.10
  _rect(hx0, card_y, hw, ch, "#FFFFFF", sem["card_border"], 0.75)
  sl.shapes.add_picture(str(png_p), Inches(hx0 + (hw - dw) / 2.0), Inches(card_y + PAD), width=Inches(dw), height=Inches(dh))
  if cs: _tbox(hx0, card_y + ch + c_gap, hw, c_h, cs, c_pt, sem["subtext"])
  if ss: _tbox(hx0, ft_top, max(1.0, hw - (0.95 if ns else 0.0)), ft_h, ss, 7.5, sem["control"])
  if ns: _tbox(hx0 + hw - 0.90, ft_top, 0.90, ft_h, ns, 7.5, sem["control"], False, PP_ALIGN.RIGHT)
  if notes: sl.notes_slide.notes_text_frame.text = str(notes)
  _stage_atomic(pptx_p, lambda t: (prs.save(str(t)), normalize_pptx_package(t)))
  out: dict[str, Any] = {"pptx": pptx_p.as_posix(), "size_bytes": pptx_p.stat().st_size, "pptx_sha256": sha256_file(pptx_p), "has_notes": bool(notes), "card_bounds_in": [round(hx0, 3), round(card_y, 3), round(hw, 3), round(ch, 3)]}
  if preview_png:
    prev_p, lo = Path(preview_png).resolve(), shutil.which("soffice") or shutil.which("libreoffice")
    if not lo:
      out.update({"preview_png": None, "preview_png_status": "skipped_no_soffice"})
    else:
      prev_p.parent.mkdir(parents=True, exist_ok=True); ok = False
      try:
        for fmt in ("pdf", "png"):
          for attempt in range(2):
            with tempfile.TemporaryDirectory(prefix="svc_lo_") as td:
              td_p = Path(td); (prof := td_p / "prof").mkdir(parents=True, exist_ok=True)
              lo_env = {**os.environ, "HOME": str(td_p), "XDG_CONFIG_HOME": str(td_p / ".config"), "XDG_CACHE_HOME": str(td_p / ".cache"), **({"FONTCONFIG_FILE": str(fc_file)} if (sys.platform.startswith("linux") and fc_file and Path(fc_file).is_file()) else {})}
              pr = subprocess.run([lo, f"-env:UserInstallation={prof.resolve().as_uri()}", "--headless", "--nologo", "--nodefault", "--nofirststartwizard", "--norestore", "--nolockcheck", "--convert-to", fmt, "--outdir", str(td_p), str(pptx_p)], env=lo_env, check=False, capture_output=True, timeout=45)
              cand, tp = td_p / f"{pptx_p.stem}.{fmt}", _tmp_sibling(prev_p)
              try:
                if cand.is_file() and (_render_png_from_pdf(cand, tp, dpi=150) if fmt == "pdf" else (shutil.copy2(cand, tp), _composite_rgba_white_and_stamp_dpi(tp, dpi=150), True)[2]):
                  os.replace(tp, prev_p); ok = True; break
              finally: _unlink_q(tp)
              if pr.returncode == 81 and attempt == 0: continue
              break
          if ok: break
      except Exception: ok = False
      out.update({"preview_png": prev_p.as_posix() if ok else None, "preview_png_status": "rendered" if ok else "failed"})
  return out

_build_pptx_preview = build_pptx_preview

def main() -> int:
  ap = argparse.ArgumentParser(description="Chart primitives CLI (render-svg, build-pptx).")
  sub = ap.add_subparsers(dest="cmd", required=True)
  for nm, reqs, opts in (
    ("render-svg", ("--svg",), ("--pdf", "--png", "--env-probe", "--meta-out")),
    ("build-pptx", ("--png", "--pptx"), ("--title", "--caption", "--notes", "--preview-png", "--env-probe", "--kicker", "--takeaways", "--source-note", "--slide-num")),
  ):
    sp = sub.add_parser(nm)
    for fl in reqs: sp.add_argument(fl, required=True)
    for fl in opts: sp.add_argument(fl, default="")
    if nm == "render-svg":
      sp.add_argument("--dpi", type=int, default=300)
      sp.add_argument("--backend", default="auto")
  a = ap.parse_args()
  if a.cmd == "render-svg":
    r = render_svg_to_pdf_and_png(a.svg, pdf_path=a.pdf or None, png_path=a.png or None, dpi=a.dpi, prefer_backend=a.backend, env_probe_path=a.env_probe or None, meta_out=a.meta_out or None)
    safe_print_json(r)
    return 0 if (r["pdf_ok"] and r["png_ok"]) else 2
  safe_print_json(build_pptx_preview(a.png, a.pptx, title=a.title, caption=a.caption, notes=a.notes, preview_png=a.preview_png or None, env_probe_path=a.env_probe or None, kicker=a.kicker, takeaways=a.takeaways, source_note=a.source_note, slide_num=a.slide_num))
  return 0

if __name__ == "__main__":
  raise SystemExit(main())
