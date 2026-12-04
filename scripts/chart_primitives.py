#!/usr/bin/env python3
"""Step 2-3: 6 composable Matplotlib micro-primitives & zero-cairosvg SVG/PPTX CLIs (v2.0)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, json, math, os, re, shutil, subprocess, tempfile, warnings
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
_SUP_TRANS = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")
_CJK_HINTS = ("yahei", "simhei", "simsun", "wenquanyi", "noto sans cjk", "noto sans sc", "source han", "dengxian", "pingfang", "heiti", "songti", "fandol", "droid sans")
_PRESET_ALIASES = {
  "science_single": "science_single_col", "cell_single": "cell_single_col", "cell_double": "cell_double_col",
  "lancet_double": "lancet_double_col", "lancet": "lancet_double_col", "acs_single": "acs_single_col",
  "acs_double": "acs_double_col", "ieee_double": "ieee_double_col", "ieee": "ieee_double_col",
  "16_9": "presentation_16_9", "slide": "presentation_16_9",
}
_CMAP_CACHE: dict[str, set[int] | None] = {}
_RICH_TEXT_COUNTER = 0
_LAST_STYLE_META: dict[str, Any] = {}
__all__ = ["setup_journal_style", "apply_axes_style", "draw_rich_text", "annotate_stacked_above", "add_sig_bracket", "save_clean_svg"]


def _styles():
  return json.loads(STYLES_PATH.read_text(encoding="utf-8"))


def _get_preset(style: str = "nature_double"):
  d = _styles()
  ps = d.get("presets") or {}
  sk = str(style or "nature_double").strip()
  k = _PRESET_ALIASES.get(sk, _PRESET_ALIASES.get(sk.lower(), sk))
  if k not in ps and f"{k}_col" in ps:
    k = f"{k}_col"
  elif k not in ps and f"{sk.lower()}_col" in ps:
    k = f"{sk.lower()}_col"
  p = dict(ps.get(k) or ps["nature_double"])
  return p, list((d.get("palettes") or {}).get(p.get("palette", "okabe_ito")) or ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7"])


def _mm_to_in(mm: float) -> float:
  return float(mm) / 25.4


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


def _is_cjk_font(name: str) -> bool:
  return any(h in (name or "").lower() for h in _CJK_HINTS)


def _load_cmap(fp: str):
  if fp in _CMAP_CACHE:
    return _CMAP_CACHE[fp]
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
  if "DejaVu Sans" not in lat:
    lat.append("DejaVu Sans")
  return cjk_m, lat


def _chars_need_dejavu(text: str, fp_obj=None) -> bool:
  if not text or text.isascii():
    return False
  if _SUP_SUB_RE.search(text):
    return True
  cps = [ord(c) for c in text if ord(c) > 127 and not (0x4E00 <= ord(c) <= 0x9FFF or 0x3400 <= ord(c) <= 0x4DBF or 0x3000 <= ord(c) <= 0x303F or 0xFF00 <= ord(c) <= 0xFFEF)]
  if not cps:
    return False
  try:
    from matplotlib import font_manager as fm
    from matplotlib.font_manager import FontProperties

    fp = fm.findfont(fp_obj or FontProperties())
    if "dejavusans" in Path(fp).name.lower():
      return False
    if (pri := _load_cmap(fp)) is not None:
      if "__djv__" not in _CMAP_CACHE:
        try:
          _CMAP_CACHE["__djv__"] = _load_cmap(fm.findfont(FontProperties(family=["DejaVu Sans"]), fallback_to_default=False))
        except Exception:
          _CMAP_CACHE["__djv__"] = None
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


# 1 / 6
def setup_journal_style(style: str = "nature_double", cjk: bool = False, env_probe_path: str | Path | None = None) -> dict[str, Any]:
  work_dir = Path(env_probe_path).resolve().parent if env_probe_path else None
  probe_env.ensure_writable_mplconfig(work_dir)
  import matplotlib

  if matplotlib.get_backend().lower() != "agg":
    matplotlib.use("Agg")
  import matplotlib as mpl

  p, pal = _get_preset(style)
  cjk = bool(cjk or p.get("cjk_preferred"))
  fi, pw_ok, pw_pdf = {}, None, None
  if env_probe_path and Path(env_probe_path).is_file():
    ep = json.loads(Path(env_probe_path).read_text(encoding="utf-8"))
    fi, ee = (ep.get("fonts") or {}), (ep.get("environment") or {})
    pw_ok = bool(ee["playwright_launch_ok"]) if "playwright_launch_ok" in ee else None
    pw_pdf = bool(ee["playwright_pdf_ok"]) if "playwright_pdf_ok" in ee else None
  if not fi:
    fi = probe_env.probe_fonts(_styles(), work_dir=work_dir)

  lat = list(dict.fromkeys(f for f in (fi.get("font_fallback_chain_latin") or ["Arial", "DejaVu Sans"]) if f))[:4]
  if "DejaVu Sans" not in lat:
    lat.append("DejaVu Sans")
  ch = list(dict.fromkeys(f for f in (fi.get("font_fallback_chain_cjk" if cjk else "font_fallback_chain_latin") or lat) if f))[:4]
  for k in ("extracted_cjk_ttf", "cjk_ttf_path"):
    if cjk and (fp := fi.get(k)) and Path(fp).is_file():
      try:
        from matplotlib import font_manager

        font_manager.fontManager.addfont(str(fp))
      except Exception:
        pass

  lw = p["line_width_axes"]
  mpl.rcParams.update({
    "svg.fonttype": "none", "svg.hashsalt": "source-value-charts-v2.0", "pdf.fonttype": 42, "ps.fonttype": 42,
    "axes.unicode_minus": False, "mathtext.default": "regular", "font.family": "sans-serif", "font.sans-serif": ch,
    "font.size": p["font_size_axis_label"], "axes.titlesize": p["font_size_title"], "axes.labelsize": p["font_size_axis_label"],
    "axes.labelpad": 7.0 if cjk else 5.0, "xtick.labelsize": p["font_size_tick"], "ytick.labelsize": p["font_size_tick"],
    "legend.fontsize": p["font_size_legend"], "axes.linewidth": lw, "xtick.major.width": lw, "ytick.major.width": lw,
    "axes.spines.top": False, "axes.spines.right": False, "savefig.dpi": p["dpi"], "savefig.facecolor": "white",
    "figure.facecolor": "white", "axes.facecolor": "white", "text.parse_math": False,
  })
  cjk_chr, fc = bool(cjk and fi.get("pdf_cjk_via_chromium")), fi.get("fontconfig_file")
  _LAST_STYLE_META.clear()
  _LAST_STYLE_META.update({"cjk": cjk, "font_chain": list(ch), "latin_chain": list(lat), "pdf_cjk_via_chromium": cjk_chr, "fontconfig_file": fc, "playwright_launch_ok": pw_ok, "playwright_pdf_ok": pw_pdf})
  return {"preset": p, "palette": pal, "font_chain": ch, "latin_chain": lat, "cjk": cjk, "mm_to_in": _mm_to_in, "linespacing": 1.5, "cjk_pdf_via_chromium": cjk_chr, "fontconfig_file": fc}


# 2 / 6
def apply_axes_style(ax: Any, *, panel_label: str | None = None, title: str | None = None, gid: str | None = None) -> Any:
  import matplotlib as mpl
  from matplotlib.transforms import offset_copy

  has_tr = False
  for sp in ("top", "right"):
    if sp in ax.spines:
      ax.spines[sp].set_visible(False)
      has_tr = True
  try:
    ax.tick_params(**({"direction": "out", "top": False, "right": False} if has_tr else {"direction": "out"}))
  except Exception:
    pass
  if gid:
    ax.set_gid(str(gid))
  if title:
    ax.set_title(title, pad=8, loc="left", fontweight="semibold", linespacing=1.5)
  if panel_label:
    x_off = -min(22.0, max(6.0, ax.get_position().x0 * float(ax.figure.get_figwidth()) * 72.0 - 10.0))
    tr = offset_copy(ax.transAxes, fig=ax.figure, x=x_off, y=6.0, units="points")
    lbl = ax.text(0.0, 1.0, str(panel_label), transform=tr, fontsize=max(10.0, float(mpl.rcParams.get("axes.titlesize", 10.0)) + 1.0), fontweight="bold", va="bottom", ha="left", color="#111827")
    lbl.set_gid(f"panel_label_{re.sub(r'[^A-Za-z0-9]+', '_', str(panel_label)).strip('_')}")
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
  gid = f"rich_text_{_RICH_TEXT_COUNTER}__{cgid}" if cgid else f"rich_text_{_RICH_TEXT_COUNTER}"
  rc = list(mpl.rcParams.get("font.sans-serif") or ["Arial", "DejaVu Sans"])
  cjk_m, lat = _style_chains(rc)
  lsegs: list[list[tuple[str, dict[str, Any]]]] = [[]]
  for seg in segments:
    ts, sd = (seg, {}) if isinstance(seg, str) else (str(seg[0]), dict(seg[1] or {}))
    for pi, part in enumerate(ts.split("\n")):
      if pi > 0:
        lsegs.append([])
      if part != "":
        lsegs[-1].append((part, sd))
  if len(lsegs) > 1 and not lsegs[-1]:
    lsegs.pop()

  def _row(rs: list[tuple[str, dict[str, Any]]]) -> Any:
    ch = []
    for part, sd in (rs or [(" ", {})]):
      fs, fw = ("italic" if sd.get("italic") else sd.get("fontstyle", "normal")), ("bold" if sd.get("bold") else sd.get("fontweight", "normal"))
      tp: dict[str, Any] = {"fontsize": sd.get("fontsize", fontsize), "color": sd.get("color", color), "fontstyle": fs, "fontweight": fw}
      if "fontfamily" in sd:
        tp["fontfamily"] = sd["fontfamily"]
      elif (nf := _resolve_text_font(part, fs, fw, rc, cjk_m, lat)[0]):
        tp["fontfamily"] = nf
      ch.append(TextArea(part, textprops=tp))
    return HPacker(children=ch, align="baseline", pad=0.0, sep=0.0)

  pkr: Any = _row(lsegs[0] if lsegs else []) if len(lsegs) <= 1 else VPacker(children=[_row(r) for r in lsegs], align=(ha if ha in ("left", "center", "right") else "center"), pad=0.0, sep=max(1.5, float(fontsize) * max(0.2, lsp - 1.1)))
  is_fig = hasattr(target, "transFigure") and not hasattr(target, "transData")
  ab = AnnotationBbox(pkr, (x, y), xycoords=(coords if coords is not None else (target.transFigure if is_fig else "axes fraction")), box_alignment=({"left": 0.0, "center": 0.5, "right": 1.0}.get(ha, 0.5), {"bottom": 0.0, "baseline": 0.0, "center": 0.5, "top": 1.0}.get(va, 0.5)), frameon=False, pad=0.0, zorder=zorder)
  ab.set_gid(gid)
  target.add_artist(ab)
  return ab


# 4 / 6
def annotate_stacked_above(
  ax: Any, x: float, y_top: float, lines: list[str] | str, base_pt: float = 4.0,
  step_pt: float = 10.5, halo: bool = True, zorder: float = 6, fontsize: float = 8.0,
  color: str = "#111827", **kwargs: Any,
) -> list[Any]:
  from matplotlib.transforms import offset_copy

  ll = [lines] if isinstance(lines, str) else [str(s) for s in lines if str(s).strip()]
  bb = {"boxstyle": "square,pad=0.15", "facecolor": "white", "alpha": 0.96, "edgecolor": "none"} if halo else None
  return [ax.text(x, y_top, s, transform=offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(base_pt) + i * float(step_pt), units="points"), fontsize=fontsize, color=color, zorder=zorder, **{"ha": "center", "va": "bottom", "linespacing": 1.5, **({"bbox": bb} if bb else {}), **kwargs}) for i, s in enumerate(ll)]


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
  txt = ax.text(0.5 * (x1 + x2), y, str(text), transform=tr_txt, ha="center", va="bottom", fontsize=fontsize, color=color, zorder=zorder + 1, bbox={"boxstyle": "square,pad=0.12", "facecolor": "white", "alpha": 0.92, "edgecolor": "none"})
  return {"line": line, "ticks": ticks, "text": txt}


def _merge_rich_text_groups(root: Any) -> int:
  from lxml import etree

  _fs = lambda d: "; ".join(f"{k}: {v}" for k, v in d.items() if v)
  merged = 0
  for g in root.xpath(".//*[local-name()='g' and starts-with(@id, 'rich_text_')]"):
    tns = [t for t in g.xpath(".//*[local-name()='text']") if isinstance(t.tag, str)]
    if not tns:
      continue
    lines: list[tuple[float, list[Any]]] = []
    for tn in tns:
      try:
        yv = float(tn.get("y") or 0.0)
      except ValueError:
        yv = 0.0
      if lines and abs(yv - lines[-1][0]) <= 1.5:
        lines[-1][1].append(tn)
      else:
        lines.append((yv, [tn]))
    built = []
    for _, rnodes in lines:
      f0 = rnodes[0]
      bs = parse_style_dict(f0.get("style") or "")
      bs.pop("font-style", None)
      bs.pop("font-weight", None)
      if "font" in bs:
        bs["font"] = re.sub(r"\b(?:italic|oblique|bold|bolder|lighter|\d{3})\b\s*", "", bs["font"], flags=re.IGNORECASE).strip()
      bs["text-anchor"] = "start"
      nt = etree.Element(f"{{{SVG_NS}}}text", {f"{{{XML_NS}}}space": "preserve", **{a: f0.get(a) for a in ("x", "y") if f0.get(a) is not None}, "style": _fs(bs)})
      tfs, cur = [], f0.getparent()
      while cur is not None and cur is not g:
        if isinstance(cur.tag, str) and cur.get("transform"):
          tfs.append(cur.get("transform"))
        cur = cur.getparent()
      tfs.reverse()
      if f0.get("transform"):
        tfs.append(f0.get("transform"))
      if tfs:
        nt.set("transform", " ".join(tfs))
      for tn in rnodes:
        if not (raw := "".join(tn.itertext())):
          continue
        ts = etree.SubElement(nt, f"{{{SVG_NS}}}tspan", {f"{{{XML_NS}}}space": "preserve"})
        st = parse_style_dict(tn.get("style") or "")
        tst = {p: st[p] for p in ("font", "font-family", "font-size", "font-style", "font-weight", "fill") if p in st}
        for a in ("font-style", "font-weight", "font-size", "fill"):
          if tn.get(a) and a not in tst:
            tst[a] = tn.get(a)
        if "font-style" not in tst:
          tst["font-style"] = "italic" if any(k in tst.get("font", "").lower() for k in ("italic", "oblique")) else "normal"
        if tst:
          ts.set("style", _fs(tst))
        ts.text = raw
      if len(nt):
        built.append(nt)
    if not built:
      continue
    for ch in list(g):
      g.remove(ch)
    for nt in built:
      g.append(nt)
    if "__" in (gv := g.get("id") or ""):
      g.set("id", gv.split("__", 1)[1])
    merged += 1
  return merged


def _format_log_tick(val: float, base: float = 10.0) -> str:
  if not math.isfinite(val):
    return ""
  if val == 0.0:
    return "0"
  sgn, av = ("−" if val < 0 else ""), abs(val)
  if abs(base - 10.0) < 1e-6:
    if 1e-2 * (1.0 - 1e-9) <= av <= 1e4 * (1.0 + 1e-9):
      return f"{sgn}{av:.6g}"
    exp = math.floor(math.log10(av) + 1e-12)
    mant = av / (10.0 ** exp)
    if abs(mant - 10.0) < 1e-6:
      exp, mant = exp + 1, 1.0
    sup = str(exp).translate(_SUP_TRANS)
    return f"{sgn}10{sup}" if abs(mant - 1.0) < 1e-6 else f"{sgn}{mant:.3g}×10{sup}"
  eb = round(math.log(av, base))
  if abs(av - base ** eb) / max(av, 1e-30) < 1e-6:
    return f"{sgn}{av:.6g}" if (1e-2 <= av <= 1e4 and abs(av - round(av, 4)) < 1e-6) else f"{sgn}{base:g}{str(eb).translate(_SUP_TRANS)}"
  return f"{sgn}{av:.4g}"


def _sanitize_log_axes(fig: Any) -> int:
  import matplotlib.ticker as mt

  class _SafeMinor(mt.Formatter):
    def __init__(self, o: Any, b: float = 10.0) -> None:
      self._o, self._b = o, b

    def set_axis(self, a: Any) -> None:
      super().set_axis(a)
      self._o.set_axis(a)

    def set_locs(self, locs: Any = None) -> None:
      super().set_locs(locs)
      self._o.set_locs(locs)

    def __call__(self, x: float, pos: Any = None) -> str:
      return _format_log_tick(x, self._b) if self._o(x, pos) else ""

  lfmts, n = (mt.LogFormatterSciNotation, mt.LogFormatterMathtext), 0
  for ax in list(fig.axes):
    for axis in (ax.xaxis, ax.yaxis):
      try:
        sc = axis.get_scale()
      except Exception:
        continue
      maj, minf = axis.get_major_formatter(), axis.get_minor_formatter()
      if sc in ("log", "symlog") or isinstance(maj, lfmts):
        if isinstance(maj, lfmts):
          b = float(getattr(maj, "_base", 10.0) or 10.0)
          axis.set_major_formatter(mt.FuncFormatter(lambda v, pos=None, _b=b: _format_log_tick(v, _b)))
          n += 1
        if isinstance(minf, lfmts):
          axis.set_minor_formatter(_SafeMinor(minf, float(getattr(minf, "_base", 10.0) or 10.0)))
          n += 1
      elif isinstance(maj, mt.ScalarFormatter) and getattr(maj, "_useMathText", False):
        maj.set_useMathText(False)
        n += 1
  return n


def _unrasterize_colorbars(fig: Any) -> int:
  n, q, seen = 0, list(fig.axes), set()
  while q:
    ax = q.pop(0)
    if id(ax) in seen:
      continue
    seen.add(id(ax))
    q.extend(getattr(ax, "child_axes", ()) or ())
    cb = getattr(ax, "_colorbar", None)
    arts = ([cb.solids] if (cb is not None and getattr(cb, "solids", None) is not None) else []) + list(ax.collections) + list(ax.patches)
    for art in arts:
      if (cb is not None or ax.get_label() == "<colorbar>" or type(art).__name__ in ("QuadMesh", "PolyCollection")) and getattr(art, "get_rasterized", lambda: False)():
        art.set_rasterized(False)
        n += 1
  return n


def _sanitize_figure_texts(fig: Any) -> dict[str, int]:
  import matplotlib as mpl
  from matplotlib.text import Text

  rc = list(mpl.rcParams.get("font.sans-serif") or ["Arial", "DejaVu Sans"])
  cjk_m, lat = _style_chains(rc)
  it_n = tf_n = 0
  for txt in fig.findobj(Text):
    if not (s := txt.get_text()):
      continue
    fams = txt.get_fontfamily()
    cur = list(dict.fromkeys(x for f in (fams if isinstance(fams, (list, tuple)) else [fams]) for x in (rc if str(f or "").strip().lower() in ("sans-serif", "sans") else ([str(f).strip()] if str(f or "").strip() else [])))) or rc
    nf, it_sw, tf_sw = _resolve_text_font(s, txt.get_fontstyle(), str(txt.get_fontweight()), cur, cjk_m, lat)
    if nf:
      txt.set_fontfamily(nf)
    it_n, tf_n = it_n + int(it_sw), tf_n + int(tf_sw)
  return {"italic_latin_fixed": it_n, "tofu_guard_fixed": tf_n}


def _audit_live_axes(fig: Any) -> list[str]:
  warns: list[str] = []
  try:
    from matplotlib.container import BarContainer
    from matplotlib.patches import Rectangle
  except Exception:
    return warns

  def _fnums(seq):
    res = []
    for v in seq:
      try:
        fv = float(v)
        if math.isfinite(fv):
          res.append(fv)
      except (TypeError, ValueError):
        pass
    return res

  for idx, ax in enumerate(list(fig.axes)):
    if ax.get_label() == "<colorbar>" or getattr(ax, "_colorbar", None) is not None:
      continue
    try:
      x0, x1 = ax.get_xlim()
      y0, y1 = ax.get_ylim()
      xmin, xmax, ymin, ymax = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
      if not all(math.isfinite(v) for v in (xmin, xmax, ymin, ymax)):
        continue
      xtol, ytol = 0.02 * max(xmax - xmin, 1e-12), 0.02 * max(ymax - ymin, 1e-12)
      aid = ax.get_gid() or ax.get_label() or f"axes_{idx + 1}"
      bars, out = [], False
      for c in ax.containers:
        if not isinstance(c, BarContainer):
          continue
        horiz = getattr(c, "orientation", "vertical") == "horizontal"
        for p in c.patches:
          if not isinstance(p, Rectangle) or not p.get_visible():
            continue
          tip = (p.get_x() + p.get_width()) if horiz else (p.get_y() + p.get_height())
          if math.isfinite(tip):
            if not horiz:
              bars.append(tip)
            if (tip > xmax + xtol or tip < xmin - xtol) if horiz else (tip > ymax + ytol or tip < ymin - ytol):
              out = True
      if bars and min(bars) > 0 and ymin > 0 and ax.get_yscale() not in ("log", "symlog"):
        warns.append(f"{aid}: non-zero bar baseline (ymin={ymin:.4g} > 0)")
      if not out:
        for ln in ax.lines:
          if not ln.get_visible() or ln.get_transform() != ax.transData:
            continue
          if any(v < xmin - xtol or v > xmax + xtol for v in _fnums(ln.get_xdata(orig=False))) or any(v < ymin - ytol or v > ymax + ytol for v in _fnums(ln.get_ydata(orig=False))):
            out = True
            break
      if out:
        warns.append(f"{aid}: data point/bar tip outside_axis (>2% beyond axis limits)")
    except Exception:
      continue
  return warns


def write_element_mapping(
  out_path: str | Path | None, elements: list[dict[str, Any]], *,
  svg_file: str = "", svg_sha256: str = "", total_svg_groups: int = 0,
  svg_layers: list[str] | None = None, rich_text_groups_merged: int = 0,
  dom_verified_count: int | None = None, extra_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
  elems, c2m, m2c = list(elements or []), {}, {}
  for el in elems:
    if not isinstance(el, dict) or not (sid := str(el.get("svg_id") or "").strip()):
      continue
    rr = el.get("source_refs")
    refs = [str(r).strip() for r in rr if str(r).strip()] if isinstance(rr, list) else ([str(el["source_ref"]).strip()] if el.get("source_ref") else [])
    if not refs:
      pts = [f"{px}{str(el[k]).strip()}" for k, px in (("source_file", ""), ("source_sheet", ""), ("sheet", ""), ("source_row", "row="), ("source_col", "col=")) if not (k == "sheet" and el.get("source_sheet")) and el.get(k) is not None and str(el[k]).strip()]
      if not pts and el.get("entity") is not None:
        pts.append(f"entity={str(el['entity']).strip()}")
      refs = [":".join(pts)] if pts else []
    for ref in refs:
      if sid not in (ms := c2m.setdefault(ref, [])):
        ms.append(sid)
      if ref not in (cs := m2c.setdefault(sid, [])):
        cs.append(ref)
  matched = int(dom_verified_count) if dom_verified_count is not None else sum(1 for e in elems if isinstance(e, dict) and e.get("dom_verified"))
  payload: dict[str, Any] = {"schema_version": "2.0", "svg_file": svg_file, "svg_sha256": svg_sha256, "total_svg_groups": int(total_svg_groups), "svg_layers": list(svg_layers or []), "rich_text_groups_merged": int(rich_text_groups_merged), "binding_count": len(elems), "dom_verified_count": matched, "elements": elems, "cell_to_marks": c2m, "mark_to_cells": m2c}
  if extra_metadata:
    payload["metadata"] = extra_metadata
  if out_path is not None:
    mp = Path(out_path)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
  return payload


# 6 / 6
def save_clean_svg(
  fig: Any, out_svg: str | Path, *, out_pdf: str | Path | None = None, out_png: str | Path | None = None,
  dpi: int = 300, group_renames: dict[str, str] | None = None, element_bindings: list[dict[str, Any]] | None = None,
  mapping_out: str | Path | None = None, env_probe_path: str | Path | None = None,
  extra_metadata: dict[str, Any] | None = None, bbox_inches: str | None = None,
) -> dict[str, Any]:
  svg_p, pdf_p, png_p = Path(out_svg), (Path(out_pdf) if out_pdf else None), (Path(out_png) if out_png else None)
  for p in (svg_p, pdf_p, png_p):
    if p is not None:
      p.parent.mkdir(parents=True, exist_ok=True)

  ep = json.loads(Path(env_probe_path).read_text(encoding="utf-8")) if (env_probe_path and Path(env_probe_path).is_file()) else {}
  fm, em = ep.get("fonts") or _LAST_STYLE_META, ep.get("environment") or {}
  fc = fm.get("fontconfig_file")
  allow_pw = (em.get("playwright_launch_ok", _LAST_STYLE_META.get("playwright_launch_ok")) is not False) and (pdf_p is None or em.get("playwright_pdf_ok", _LAST_STYLE_META.get("playwright_pdf_ok")) is not False)

  _unrasterize_colorbars(fig)
  _sanitize_log_axes(fig)
  with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message=r"Glyph .* missing from font")
    fig.canvas.draw()
  live_w = _audit_live_axes(fig)
  _sanitize_figure_texts(fig)

  kw: dict[str, Any] = {"facecolor": fig.get_facecolor(), **({"bbox_inches": bbox_inches} if bbox_inches is not None else {})}
  fig.savefig(svg_p, format="svg", metadata={"Date": None}, **kw)
  tree, root = _parse_svg_tree(svg_p)
  merged = _merge_rich_text_groups(root)
  for oid, nid in (group_renames or {}).items():
    for el in root.xpath(".//*[@id=$eid]", eid=str(oid)):
      el.set("id", str(nid))

  matched, recs = 0, []
  for b in list(element_bindings or []):
    ms = root.xpath(".//*[@id=$eid]", eid=sid) if (sid := str(b.get("svg_id") or "")) else []
    if ms:
      matched += 1
      for sk in ("source_file", "source_row", "source_col", "value", "sd", "entity", "unit"):
        if b.get(sk) is not None:
          ms[0].set("data-" + sk.replace("_", "-"), str(b[sk]))
    recs.append({**b, "dom_verified": bool(ms)})

  tree.write(str(svg_p), encoding="utf-8", xml_declaration=True, pretty_print=False)
  svg_hash = sha256_file(svg_p)
  backend, png_info = "matplotlib_dual_export", {}

  def _ren_fb(tag):
    nonlocal png_info
    ren = render_svg_to_pdf_and_png(svg_p, pdf_path=pdf_p, png_path=png_p, dpi=dpi, fontconfig_file=fc, allow_chromium=allow_pw)
    if png_p and png_p.is_file():
      png_info = _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
    return f"{tag}:{ren['backend']}"

  if bool(fm.get("pdf_cjk_via_chromium") and _CJK_RE.search("".join(root.itertext()))) and (pdf_p or png_p):
    backend = _ren_fb("chromium_cff_cjk")
    if png_p is not None and not png_p.is_file():
      fig.savefig(png_p, format="png", dpi=dpi, **kw)
      png_info = _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
      backend = f"{backend}+agg_png"
  else:
    fb = False
    if pdf_p is not None:
      try:
        fig.savefig(pdf_p, format="pdf", metadata={"CreationDate": None, "ModDate": None}, **kw)
      except Exception:
        backend, fb = _ren_fb("chromium_pdf_fallback"), True
    if png_p is not None and not fb:
      fig.savefig(png_p, format="png", dpi=dpi, **kw)
      png_info = _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)

  layers = [g.get("id") for g in root.xpath(".//*[local-name()='g' and @id]") if isinstance(g.tag, str) and g.get("id")]
  em_meta = dict(extra_metadata) if isinstance(extra_metadata, dict) else ({} if extra_metadata is None else {"extra": extra_metadata})
  if live_w:
    em_meta["live_axis_warnings"] = live_w
  write_element_mapping(mapping_out, recs, svg_file=svg_p.name, svg_sha256=svg_hash, total_svg_groups=len(layers), svg_layers=[ly for ly in layers if not NOISE_LAYER_RE.match(ly)][:40], rich_text_groups_merged=merged, dom_verified_count=matched, extra_metadata=(em_meta or None))
  return {"backend": backend, "svg": svg_p.as_posix(), "svg_sha256": svg_hash, "pdf": pdf_p.as_posix() if pdf_p else None, "png": png_p.as_posix() if png_p else None, "dpi": dpi, "rich_text_groups_merged": merged, "live_axis_warnings": live_w, **png_info}


def _parse_svg_length_mm(raw, fb_px: float) -> float:
  if not raw or not (m := re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-z%]*)\s*$", raw.strip(), re.IGNORECASE)):
    return fb_px * 25.4 / 96.0
  v, u = float(m.group(1)), m.group(2).lower()
  return ((fb_px * v / 100.0) * 25.4 / 96.0) if u == "%" else {"mm": v, "cm": v * 10.0, "in": v * 25.4, "pt": v * 25.4 / 72.0}.get(u, v * 25.4 / 96.0)


def parse_svg_dimensions_mm(svg_path: Path) -> tuple[float, float]:
  _, root = _parse_svg_tree(svg_path)
  vb = (root.get("viewBox") or "").replace(",", " ").split()
  vw, vh = (float(vb[2]), float(vb[3])) if len(vb) == 4 else (800.0, 400.0)
  return round(_parse_svg_length_mm(root.get("width"), vw), 3), round(_parse_svg_length_mm(root.get("height"), vh), 3)


def sanitize_svg_for_html5(svg_path: Path) -> str:
  from lxml import etree

  _, root = _parse_svg_tree(svg_path)
  for sc in root.xpath(".//*[local-name()='script']"):
    if sc.getparent() is not None:
      sc.getparent().remove(sc)
  return etree.tostring(root, encoding="unicode")


def _pdf_has_real_fonts(pdf_path: Path, expect_cjk: bool = False):
  try:
    import fitz

    with fitz.open(str(pdf_path)) as doc:
      if len(doc) < 1:
        return False, 0, 0
      fonts, txt = doc[0].get_fonts(full=True), (doc[0].get_text("text") or "").strip()
      return (len(fonts) >= 1 and len(txt) >= 5 and (not expect_cjk or bool(_CJK_RE.search(txt)))), len(fonts), len(txt)
  except Exception:
    pass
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
      except Exception:
        pass
  return (True, fn, cn) if (fn >= 1 and cn >= 5 and cok) else ((not probed and pdf_path.is_file() and pdf_path.stat().st_size > 200), fn, cn)


def _render_png_from_pdf(pdf_path: Path, png_path: Path, dpi: int = 300) -> bool:
  try:
    import fitz

    with fitz.open(str(pdf_path)) as doc:
      doc[0].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False).save(str(png_path))
    _composite_rgba_white_and_stamp_dpi(png_path, dpi=dpi)
    return True
  except Exception:
    pass
  if shutil.which("pdftoppm"):
    with tempfile.TemporaryDirectory(prefix="svc_p2p_") as td:
      subprocess.run(["pdftoppm", "-png", "-singlefile", "-r", str(dpi), str(pdf_path), str(Path(td) / "o")], check=False, capture_output=True, timeout=30)
      if (gen := Path(td) / "o.png").is_file():
        shutil.copy2(gen, png_path)
        _composite_rgba_white_and_stamp_dpi(png_path, dpi=dpi)
        return True
  return False


def render_svg_to_pdf_and_png(svg_path: str | Path, pdf_path: str | Path | None = None, png_path: str | Path | None = None, dpi: int = 300, prefer_backend: str = "auto", fontconfig_file: str | None = None, allow_chromium: bool = True, env_probe_path: str | Path | None = None) -> dict[str, Any]:
  """Zero-cairosvg cascade: playwright_chromium -> rsvg-convert -> inkscape -> fitz (+ pdftoppm)."""
  if env_probe_path:
    try:
      if (ep := Path(env_probe_path)).is_file():
        pd = json.loads(ep.read_text(encoding="utf-8"))
        fontconfig_file = fontconfig_file or (pd.get("fonts") or {}).get("fontconfig_file")
        ed = pd.get("environment") or {}
        if allow_chromium and (ed.get("playwright_launch_ok") is False or (pdf_path is not None and ed.get("playwright_pdf_ok") is False)):
          allow_chromium = False
    except Exception:
      pass
  svg_p, pdf_p, png_p = Path(svg_path).resolve(), (Path(pdf_path).resolve() if pdf_path else None), (Path(png_path).resolve() if png_path else None)
  for p in (pdf_p, png_p):
    if p is not None:
      p.parent.mkdir(parents=True, exist_ok=True)
  w, h = parse_svg_dimensions_mm(svg_p)
  px_w, svg_clean = max(64, int(round(w * dpi / 25.4))), sanitize_svg_for_html5(svg_p)
  expect_cjk, attempts = bool(_CJK_RE.search(svg_clean)), []
  backends = [b for b in ([prefer_backend] if prefer_backend != "auto" else ["playwright_chromium", "rsvg-convert", "inkscape", "fitz"]) if b != "cairosvg" and (allow_chromium or b != "playwright_chromium")]
  sub_env = {**os.environ, **({"FONTCONFIG_FILE": str(fontconfig_file)} if (sys.platform.startswith("linux") and fontconfig_file and Path(fontconfig_file).is_file()) else {})}

  def _run(cmd, t=30):
    subprocess.run(cmd, env=sub_env, check=True, capture_output=True, timeout=t)

  def _finish(bn):
    p_ok, fc, ch = _pdf_has_real_fonts(pdf_p, expect_cjk=expect_cjk) if pdf_p else (True, 0, 0)
    g_ok = (png_p is None) or (png_p.is_file() and png_p.stat().st_size > 200)
    attempts.append({"backend": bn, "pdf_ok": p_ok, "png_ok": g_ok, "fonts": fc, "chars": ch})
    return {"backend": bn, "width_mm": w, "height_mm": h, "dpi": dpi, "pdf_ok": p_ok, "png_ok": g_ok, "attempts": attempts} if (p_ok and g_ok) else None

  for b in backends:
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
            pg.set_content(html, wait_until="load")
            pg.evaluate("async () => { await document.fonts.ready; }")
            pg.emulate_media(media="print")
            if pdf_p:
              pg.pdf(path=str(pdf_p), width=f"{w}mm", height=f"{h}mm", page_ranges="1", print_background=True, margin={"top": "0", "right": "0", "bottom": "0", "left": "0"})
            if png_p and not (pdf_p and _render_png_from_pdf(pdf_p, png_p, dpi=dpi)):
              pg.screenshot(path=str(png_p), full_page=False)
              _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
          finally:
            br.close()
      elif b in ("rsvg-convert", "inkscape") and shutil.which(b):
        t_out = 30 if b == "rsvg-convert" else 45
        if pdf_p:
          _run(["rsvg-convert", "-f", "pdf", "--dpi-x=96", "--dpi-y=96", "-o", str(pdf_p), str(svg_p)] if b == "rsvg-convert" else ["inkscape", str(svg_p), "--export-type=pdf", f"--export-filename={pdf_p}"], t_out)
        if png_p:
          _run(["rsvg-convert", "-f", "png", "-w", str(px_w), "--background-color=white", "-o", str(png_p), str(svg_p)] if b == "rsvg-convert" else ["inkscape", str(svg_p), "--export-type=png", f"--export-dpi={dpi}", "--export-background=#ffffff", "--export-background-opacity=1.0", f"--export-filename={png_p}"], t_out)
          _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
      elif b == "fitz":
        import fitz

        with fitz.open(str(svg_p)) as src:
          pb = src.convert_to_pdf()
        if pdf_p:
          pdf_p.write_bytes(pb)
        if png_p and not (pdf_p and _render_png_from_pdf(pdf_p, png_p, dpi=dpi)):
          with fitz.open("pdf", pb) as d:
            d[0].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False).save(str(png_p))
          _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
      else:
        continue
      if (out := _finish(b)):
        return out
    except Exception as exc:
      attempts.append({"backend": b, "error": f"{type(exc).__name__}: {exc}"})
  return {"backend": "fallback_exhausted", "width_mm": w, "height_mm": h, "dpi": dpi, "pdf_ok": not pdf_p, "png_ok": not png_p, "attempts": attempts}


def build_pptx_preview(png_path: str | Path, pptx_path: str | Path, title: str = "", caption: str = "", notes: str = "", preview_png: str | Path | None = None, env_probe_path: str | Path | None = None) -> dict[str, Any]:
  from PIL import Image
  from pptx import Presentation
  from pptx.util import Inches, Pt

  png_p, pptx_p = Path(png_path).resolve(), Path(pptx_path).resolve()
  pptx_p.parent.mkdir(parents=True, exist_ok=True)
  prs = Presentation()
  prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
  sl = prs.slides.add_slide(prs.slide_layouts[6])
  ep_f = {}
  if env_probe_path:
    try:
      if (ep_p := Path(env_probe_path)).is_file():
        ep_f = json.loads(ep_p.read_text(encoding="utf-8")).get("fonts") or {}
    except Exception:
      pass
  lat = ep_f.get("latin_recommended") or (_LAST_STYLE_META.get("latin_chain") or ["Arial"])[0]
  cjk = ep_f.get("cjk_recommended") or next((f for f in (_LAST_STYLE_META.get("font_chain") or []) if _is_cjk_font(f)), "Microsoft YaHei" if sys.platform.startswith("win") else "Noto Sans CJK SC")

  def _box(top, h, text, sz, bold=False):
    tf = sl.shapes.add_textbox(Inches(0.5), Inches(top), Inches(12.333), Inches(h)).text_frame
    tf.word_wrap = True
    r, hc = tf.paragraphs[0].add_run(), bool(_CJK_RE.search(text))
    r.text, r.font.size, r.font.bold, r.font.name = text, Pt(sz), bold, (cjk if hc else lat)
    if hc:
      try:
        from lxml import etree
        from pptx.oxml.ns import qn

        rpr = r._r.get_or_add_rPr()
        ea = rpr.find(qn("a:ea"))
        (ea if ea is not None else etree.SubElement(rpr, qn("a:ea"))).set("typeface", cjk)
      except Exception:
        pass

  top_in = 0.35
  if title:
    _box(0.22, 0.60, title, 18.0, True)
    top_in = 0.90
  with Image.open(png_p) as im:
    iw, ih = im.size
  mw, asp = 12.2, iw / max(ih, 1)
  mh = 5.35 if (title and caption) else (5.85 if caption else (6.15 if title else 6.75))
  dw, dh = (mw, mw / asp) if (mw / asp <= mh) else (mh * asp, mh)
  sl.shapes.add_picture(str(png_p), Inches((13.333 - dw) / 2.0), Inches(top_in), width=Inches(dw), height=Inches(dh))
  if caption:
    ct = top_in + dh + 0.12
    _box(ct, max(0.55, 7.38 - ct), caption, 11.0)
  if notes:
    sl.notes_slide.notes_text_frame.text = str(notes)
  prs.save(str(pptx_p))
  out: dict[str, Any] = {"pptx": pptx_p.as_posix(), "size_bytes": pptx_p.stat().st_size, "has_notes": bool(notes)}
  if preview_png:
    prev_p, lo = Path(preview_png).resolve(), shutil.which("soffice") or shutil.which("libreoffice")
    if not lo:
      out.update({"preview_png": None, "preview_png_status": "skipped_no_soffice"})
    else:
      prev_p.parent.mkdir(parents=True, exist_ok=True)
      ok = False
      try:
        for fmt in ("pdf", "png"):
          for attempt in range(2):
            with tempfile.TemporaryDirectory(prefix="svc_lo_") as td:
              td_p = Path(td)
              (prof := td_p / "prof").mkdir(parents=True, exist_ok=True)
              lo_env = {**os.environ, "HOME": str(td_p), "XDG_CONFIG_HOME": str(td_p / ".config"), "XDG_CACHE_HOME": str(td_p / ".cache")}
              cmd = [lo, f"-env:UserInstallation={prof.resolve().as_uri()}", "--headless", "--nologo", "--nodefault", "--nofirststartwizard", "--norestore", "--nolockcheck", "--convert-to", fmt, "--outdir", str(td_p), str(pptx_p)]
              pr = subprocess.run(cmd, env=lo_env, check=False, capture_output=True, timeout=45)
              cand = td_p / f"{pptx_p.stem}.{fmt}"
              if cand.is_file() and (_render_png_from_pdf(cand, prev_p, dpi=150) if fmt == "pdf" else (shutil.copy2(cand, prev_p), _composite_rgba_white_and_stamp_dpi(prev_p, dpi=150), True)[2]):
                ok = True
                break
              if pr.returncode == 81 and attempt == 0:
                continue
              break
          if ok:
            break
      except Exception:
        ok = False
      out.update({"preview_png": prev_p.as_posix() if ok else None, "preview_png_status": "rendered" if ok else "failed"})
  return out


_build_pptx_preview = build_pptx_preview


def main() -> int:
  ap = argparse.ArgumentParser(description="Chart primitives CLI (render-svg, build-pptx).")
  sub = ap.add_subparsers(dest="cmd", required=True)
  for nm, reqs, opts in (("render-svg", ("--svg",), ("--pdf", "--png", "--env-probe")), ("build-pptx", ("--png", "--pptx"), ("--title", "--caption", "--notes", "--preview-png", "--env-probe"))):
    sp = sub.add_parser(nm)
    for fl in reqs:
      sp.add_argument(fl, required=True)
    for fl in opts:
      sp.add_argument(fl, default="")
    if nm == "render-svg":
      sp.add_argument("--dpi", type=int, default=300)
      sp.add_argument("--backend", default="auto")
  a = ap.parse_args()
  if a.cmd == "render-svg":
    r = render_svg_to_pdf_and_png(a.svg, pdf_path=a.pdf or None, png_path=a.png or None, dpi=a.dpi, prefer_backend=a.backend, env_probe_path=a.env_probe or None)
    safe_print_json(r)
    return 0 if (r["pdf_ok"] and r["png_ok"]) else 2
  safe_print_json(build_pptx_preview(a.png, a.pptx, title=a.title, caption=a.caption, notes=a.notes, preview_png=a.preview_png or None, env_probe_path=a.env_probe or None))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
