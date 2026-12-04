#!/usr/bin/env python3
"""Step 2-3: 6 composable Matplotlib micro-primitives & zero-cairosvg SVG/PPTX CLIs (v1.5)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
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
_RICH_TEXT_COUNTER = 0
_LAST_STYLE_META: dict[str, Any] = {}
__all__ = [
    "setup_journal_style",
    "apply_axes_style",
    "draw_rich_text",
    "annotate_stacked_above",
    "add_sig_bracket",
    "save_clean_svg",
]


def _load_journal_styles() -> dict[str, Any]:
    return json.loads(STYLES_PATH.read_text(encoding="utf-8"))


def _get_preset(style: str = "nature_double") -> tuple[dict[str, Any], list[str]]:
    data = _load_journal_styles()
    presets = data.get("presets") or {}
    preset = dict(presets.get(style) or presets["nature_double"])
    palette = list((data.get("palettes") or {}).get(preset.get("palette", "okabe_ito")) or ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7"])
    return preset, palette


def _mm_to_in(mm: float) -> float:
    return float(mm) / 25.4


def _composite_rgba_white_and_stamp_dpi(png_path: Path, dpi: int = 300) -> dict[str, Any]:
    from PIL import Image  # type: ignore

    with Image.open(png_path) as im:
        im.load()
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            out_im = bg
        else:
            out_im = im.convert("RGB")
        w, h = out_im.size
        out_im.save(png_path, format="PNG", dpi=(dpi, dpi))
    return {"px_width": w, "px_height": h, "dpi": dpi}


# 1 / 6
def setup_journal_style(style: str = "nature_double", cjk: bool = False, env_probe_path: str | Path | None = None) -> dict[str, Any]:
    work_dir = Path(env_probe_path).resolve().parent if env_probe_path else None
    probe_env.ensure_writable_mplconfig(work_dir)
    import matplotlib

    if matplotlib.get_backend().lower() != "agg":
        matplotlib.use("Agg")
    import matplotlib as mpl  # noqa: E402

    preset, palette = _get_preset(style)
    if preset.get("cjk_preferred"):
        cjk = True
    fonts_info: dict[str, Any] = {}
    pw_launch_ok: bool | None = None
    if env_probe_path and Path(env_probe_path).is_file():
        ep = json.loads(Path(env_probe_path).read_text(encoding="utf-8"))
        fonts_info = ep.get("fonts") or {}
        if "playwright_launch_ok" in (ep.get("environment") or {}):
            pw_launch_ok = bool(ep["environment"]["playwright_launch_ok"])
    if not fonts_info:
        fonts_info = probe_env.probe_fonts(_load_journal_styles(), work_dir=work_dir)

    raw_chain = list(fonts_info.get("font_fallback_chain_cjk" if cjk else "font_fallback_chain_latin") or ["Arial", "DejaVu Sans"])
    dedup_chain = list(dict.fromkeys(f for f in raw_chain if f))[:4]
    for fp_key in ("extracted_cjk_ttf", "cjk_ttf_path"):
        fp_val = fonts_info.get(fp_key)
        if cjk and fp_val and Path(fp_val).is_file():
            try:
                from matplotlib import font_manager  # type: ignore

                font_manager.fontManager.addfont(str(fp_val))
            except Exception:
                pass

    mpl.rcParams.update({
        "svg.fonttype": "none", "svg.hashsalt": "source-value-charts-v1.5",
        "pdf.fonttype": 42, "ps.fonttype": 42, "axes.unicode_minus": False, "mathtext.default": "regular",
        "font.family": "sans-serif", "font.sans-serif": dedup_chain, "font.size": preset["font_size_axis_label"],
        "axes.titlesize": preset["font_size_title"], "axes.labelsize": preset["font_size_axis_label"],
        "axes.labelpad": 7.0 if cjk else 5.0,
        "xtick.labelsize": preset["font_size_tick"], "ytick.labelsize": preset["font_size_tick"],
        "legend.fontsize": preset["font_size_legend"], "axes.linewidth": preset["line_width_axes"],
        "xtick.major.width": preset["line_width_axes"], "ytick.major.width": preset["line_width_axes"],
        "axes.spines.top": False, "axes.spines.right": False, "savefig.dpi": preset["dpi"],
        "savefig.facecolor": "white", "figure.facecolor": "white", "axes.facecolor": "white", "text.parse_math": False,
    })
    _LAST_STYLE_META.clear()
    _LAST_STYLE_META.update({
        "pdf_cjk_via_chromium": bool(cjk and fonts_info.get("pdf_cjk_via_chromium")),
        "fontconfig_file": fonts_info.get("fontconfig_file"),
        "playwright_launch_ok": pw_launch_ok,
    })
    return {
        "preset": preset, "palette": palette, "font_chain": dedup_chain, "cjk": cjk,
        "mm_to_in": _mm_to_in, "linespacing": 1.5,
        "cjk_pdf_via_chromium": bool(cjk and fonts_info.get("pdf_cjk_via_chromium")),
        "fontconfig_file": fonts_info.get("fontconfig_file"),
    }


# 2 / 6
def apply_axes_style(ax: Any, *, panel_label: str | None = None, title: str | None = None, gid: str | None = None) -> Any:
    import matplotlib as mpl  # noqa: E402
    from matplotlib.transforms import offset_copy  # type: ignore

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.tick_params(direction="out", top=False, right=False)
    if gid:
        ax.set_gid(str(gid))
    if title:
        ax.set_title(title, pad=8, loc="left", fontweight="semibold", linespacing=1.5)
    if panel_label:
        # Point-based offset clamped inside figure margin so single-panel charts never clip off-canvas (`P0-5`)
        pos = ax.get_position()
        fig_w_pt = float(ax.figure.get_figwidth()) * 72.0
        max_left_pt = max(6.0, pos.x0 * fig_w_pt - 10.0)
        x_off = -min(22.0, max_left_pt)
        tr = offset_copy(ax.transAxes, fig=ax.figure, x=x_off, y=6.0, units="points")
        fs = max(10.0, float(mpl.rcParams.get("axes.titlesize", 10.0)) + 1.0)
        lbl = ax.text(0.0, 1.0, str(panel_label), transform=tr, fontsize=fs, fontweight="bold", va="bottom", ha="left", color="#111827")
        lbl.set_gid(f"panel_label_{re.sub(r'[^A-Za-z0-9]+', '_', str(panel_label)).strip('_')}")
    return ax


# 3 / 6
def draw_rich_text(
    target: Any,
    x: float,
    y: float,
    segments: list[tuple[str, dict[str, Any]] | str],
    fontsize: float = 9.0,
    ha: str = "center",
    va: str = "center",
    coords: str | Any = None,
    color: str = "#111827",
    zorder: float = 6,
    **kwargs: Any,
) -> Any:
    """Mixed upright/italic editable text via HPacker+TextArea tagged `rich_text_<idx>`,
    post-merged inside `save_clean_svg()` into ONE `<text xml:space="preserve">` + `<tspan>`s."""
    global _RICH_TEXT_COUNTER
    from matplotlib.offsetbox import AnnotationBbox, HPacker, TextArea  # type: ignore

    _RICH_TEXT_COUNTER += 1
    custom_gid = kwargs.pop("gid", None)
    gid = f"rich_text_{_RICH_TEXT_COUNTER}__{custom_gid}" if custom_gid else f"rich_text_{_RICH_TEXT_COUNTER}"
    children = []
    for seg in segments:
        text_s, sd = (seg, {}) if isinstance(seg, str) else (str(seg[0]), dict(seg[1] or {}))
        tp: dict[str, Any] = {
            "fontsize": sd.get("fontsize", fontsize), "color": sd.get("color", color),
            "fontstyle": "italic" if sd.get("italic") else sd.get("fontstyle", "normal"),
            "fontweight": "bold" if sd.get("bold") else sd.get("fontweight", "normal"),
        }
        if "fontfamily" in sd:
            tp["fontfamily"] = sd["fontfamily"]
        children.append(TextArea(text_s, textprops=tp))
    packer = HPacker(children=children, align="baseline", pad=0.0, sep=0.0)
    align_x = {"left": 0.0, "center": 0.5, "right": 1.0}.get(ha, 0.5)
    align_y = {"bottom": 0.0, "baseline": 0.0, "center": 0.5, "top": 1.0}.get(va, 0.5)
    is_fig = hasattr(target, "transFigure") and not hasattr(target, "transData")
    xycoords = coords if coords is not None else (target.transFigure if is_fig else "axes fraction")
    ab = AnnotationBbox(packer, (x, y), xycoords=xycoords, box_alignment=(align_x, align_y), frameon=False, pad=0.0, zorder=zorder)
    ab.set_gid(gid)
    target.add_artist(ab)
    return ab


# 4 / 6
def annotate_stacked_above(
    ax: Any,
    x: float,
    y_top: float,
    lines: list[str] | str,
    base_pt: float = 4.0,
    step_pt: float = 10.5,
    halo: bool = True,
    zorder: float = 6,
    fontsize: float = 8.0,
    color: str = "#111827",
    **kwargs: Any,
) -> list[Any]:
    from matplotlib.transforms import offset_copy  # type: ignore

    line_list = [lines] if isinstance(lines, str) else [str(s) for s in lines if str(s).strip()]
    bbox_kw = {"boxstyle": "square,pad=0.15", "facecolor": "white", "alpha": 0.96, "edgecolor": "none"} if halo else None
    artists: list[Any] = []
    for idx, text_s in enumerate(line_list):
        tr = offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(base_pt) + idx * float(step_pt), units="points")
        extra = dict(kwargs)
        extra.setdefault("ha", "center")
        extra.setdefault("va", "bottom")
        extra.setdefault("linespacing", 1.5)
        if bbox_kw is not None:
            extra.setdefault("bbox", bbox_kw)
        artists.append(ax.text(x, y_top, text_s, transform=tr, fontsize=fontsize, color=color, zorder=zorder, **extra))
    return artists


# 5 / 6
def add_sig_bracket(
    ax: Any,
    x1: float,
    x2: float,
    y: float,
    text: str,
    h_pt: float = 4.0,
    text_offset_pt: float = 2.5,
    fontsize: float = 8.0,
    color: str = "#111827",
    lw: float = 0.85,
    zorder: float = 5,
) -> dict[str, Any]:
    from matplotlib.transforms import offset_copy  # type: ignore

    tr_top = offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(h_pt), units="points")
    tr_txt = offset_copy(ax.transData, fig=ax.figure, x=0.0, y=float(h_pt) + float(text_offset_pt), units="points")
    # Live point-offset transforms remain exact even if ax.set_ylim() or log-scale is called afterward (`P1-1`)
    line = ax.plot([x1, x2], [y, y], transform=tr_top, color=color, lw=lw, clip_on=False, zorder=zorder)[0]
    ticks = [
        ax.annotate("", xy=(xi, y), xytext=(0.0, float(h_pt)), xycoords="data", textcoords="offset points",
                    arrowprops={"arrowstyle": "-", "lw": lw, "color": color, "shrinkA": 0, "shrinkB": 0}, annotation_clip=False, zorder=zorder)
        for xi in (x1, x2)
    ]
    txt = ax.text(0.5 * (x1 + x2), y, str(text), transform=tr_txt, ha="center", va="bottom", fontsize=fontsize, color=color, zorder=zorder + 1, bbox={"boxstyle": "square,pad=0.12", "facecolor": "white", "alpha": 0.92, "edgecolor": "none"})
    return {"line": line, "ticks": ticks, "text": txt}


def _format_style_dict(d: dict[str, str]) -> str:
    return "; ".join(f"{k}: {v}" for k, v in d.items() if v)


def _strip_shorthand_emphasis(font_val: str) -> str:
    return re.sub(r"\b(?:italic|oblique|bold|bolder|lighter|\d{3})\b\s*", "", font_val, flags=re.IGNORECASE).strip()


def _merge_rich_text_groups(root: Any) -> int:
    """Merge each `<g id="rich_text_*">` into ONE `<text xml:space="preserve">` + styled `<tspan>`s (`RF1-01`)."""
    from lxml import etree  # type: ignore

    merged = 0
    for g in root.xpath(".//*[local-name()='g' and starts-with(@id, 'rich_text_')]"):
        text_nodes = [t for t in g.xpath(".//*[local-name()='text']") if isinstance(t.tag, str)]
        if not text_nodes:
            continue
        first = text_nodes[0]
        base_style = parse_style_dict(first.get("style") or "")
        # Neutralize italic/bold on parent <text> so upright child <tspan>s never inherit italic
        base_style.pop("font-style", None)
        base_style.pop("font-weight", None)
        if "font" in base_style:
            base_style["font"] = _strip_shorthand_emphasis(base_style["font"])
        base_style["text-anchor"] = "start"

        new_text = etree.Element(f"{{{SVG_NS}}}text")
        new_text.set(f"{{{XML_NS}}}space", "preserve")
        # Copy ALL of x, y, and transform (Matplotlib sets both x/y AND transform="rotate(-0 x y)")
        for attr in ("x", "y"):
            if first.get(attr) is not None:
                new_text.set(attr, first.get(attr))
        tfs: list[str] = []
        cur = first.getparent()
        while cur is not None and cur is not g:
            if isinstance(cur.tag, str) and cur.get("transform"):
                tfs.append(cur.get("transform"))
            cur = cur.getparent()
        tfs.reverse()
        if first.get("transform"):
            tfs.append(first.get("transform"))
        if tfs:
            new_text.set("transform", " ".join(tfs))
        new_text.set("style", _format_style_dict(base_style))

        for tn in text_nodes:
            raw_txt = "".join(tn.itertext())
            if raw_txt == "":
                continue
            ts = etree.SubElement(new_text, f"{{{SVG_NS}}}tspan")
            ts.set(f"{{{XML_NS}}}space", "preserve")
            st = parse_style_dict(tn.get("style") or "")
            ts_style: dict[str, str] = {p: st[p] for p in ("font", "font-family", "font-size", "font-style", "font-weight", "fill") if p in st}
            for attr in ("font-style", "font-weight", "font-size", "fill"):
                if tn.get(attr) and attr not in ts_style:
                    ts_style[attr] = tn.get(attr)
            if "font-style" not in ts_style:
                fsh = ts_style.get("font", "").lower()
                ts_style["font-style"] = "italic" if ("italic" in fsh or "oblique" in fsh) else "normal"
            if ts_style:
                ts.set("style", _format_style_dict(ts_style))
            ts.text = raw_txt

        for ch in list(g):
            g.remove(ch)
        g.append(new_text)
        gid_val = g.get("id") or ""
        if "__" in gid_val:
            g.set("id", gid_val.split("__", 1)[1])
        merged += 1
    return merged


# 6 / 6
def save_clean_svg(
    fig: Any,
    out_svg: str | Path,
    *,
    out_pdf: str | Path | None = None,
    out_png: str | Path | None = None,
    dpi: int = 300,
    group_renames: dict[str, str] | None = None,
    element_bindings: list[dict[str, Any]] | None = None,
    mapping_out: str | Path | None = None,
    env_probe_path: str | Path | None = None,
    extra_metadata: dict[str, Any] | None = None,
    bbox_inches: str | None = None,
) -> dict[str, Any]:
    from lxml import etree  # type: ignore

    svg_p = Path(out_svg)
    svg_p.parent.mkdir(parents=True, exist_ok=True)
    pdf_p = Path(out_pdf) if out_pdf else None
    png_p = Path(out_png) if out_png else None
    for p in (pdf_p, png_p):
        if p is not None:
            p.parent.mkdir(parents=True, exist_ok=True)

    ep_obj = json.loads(Path(env_probe_path).read_text(encoding="utf-8")) if (env_probe_path and Path(env_probe_path).is_file()) else {}
    fonts_meta = ep_obj.get("fonts") or _LAST_STYLE_META
    env_meta = ep_obj.get("environment") or {}
    fontconfig_file = fonts_meta.get("fontconfig_file")
    pw_ok_hint = env_meta.get("playwright_launch_ok", _LAST_STYLE_META.get("playwright_launch_ok"))
    save_kw: dict[str, Any] = {"facecolor": fig.get_facecolor(), **({"bbox_inches": bbox_inches} if bbox_inches is not None else {})}
    fig.savefig(svg_p, format="svg", metadata={"Date": None}, **save_kw)

    tree = etree.parse(str(svg_p), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False))
    root = tree.getroot()
    merged_rich = _merge_rich_text_groups(root)

    for old_id, new_id in (group_renames or {}).items():
        for el in root.xpath(".//*[@id=$eid]", eid=str(old_id)):
            el.set("id", str(new_id))

    matched_count, mapping_records = 0, []
    for b in list(element_bindings or []):
        sid = str(b.get("svg_id") or "")
        matches = root.xpath(".//*[@id=$eid]", eid=sid) if sid else []
        if matches:
            matched_count += 1
            for src_k, attr_k in (("source_file", "data-source-file"), ("source_row", "data-source-row"), ("source_col", "data-source-col"), ("value", "data-value"), ("sd", "data-sd"), ("entity", "data-entity"), ("unit", "data-unit")):
                if b.get(src_k) is not None:
                    matches[0].set(attr_k, str(b[src_k]))
        mapping_records.append({**b, "dom_verified": bool(matches)})

    tree.write(str(svg_p), encoding="utf-8", xml_declaration=True, pretty_print=False)
    svg_hash = sha256_file(svg_p)
    svg_has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in "".join(root.itertext()))
    route_via_chromium = bool(fonts_meta.get("pdf_cjk_via_chromium") and svg_has_cjk)

    backend_used, png_info = "matplotlib_dual_export", {}
    if route_via_chromium and (pdf_p or png_p):
        ren = render_svg_to_pdf_and_png(svg_p, pdf_path=pdf_p, png_path=png_p, dpi=dpi, fontconfig_file=fontconfig_file, allow_chromium=(pw_ok_hint is not False))
        backend_used = f"chromium_cff_cjk:{ren['backend']}"
        if png_p and png_p.is_file():
            png_info = _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
    else:
        pdf_fell_back = False
        if pdf_p is not None:
            try:
                fig.savefig(pdf_p, format="pdf", metadata={"CreationDate": None, "ModDate": None}, **save_kw)
            except Exception:
                ren = render_svg_to_pdf_and_png(svg_p, pdf_path=pdf_p, png_path=png_p, dpi=dpi, fontconfig_file=fontconfig_file, allow_chromium=(pw_ok_hint is not False))
                backend_used = f"chromium_pdf_fallback:{ren['backend']}"
                pdf_fell_back = True
                if png_p and png_p.is_file():
                    png_info = _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
        if png_p is not None and not pdf_fell_back:
            fig.savefig(png_p, format="png", dpi=dpi, **save_kw)
            png_info = _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)

    all_layers = [g.get("id") for g in root.xpath(".//*[local-name()='g' and @id]") if isinstance(g.tag, str) and g.get("id")]
    mapping_payload: dict[str, Any] = {
        "schema_version": "1.5", "svg_file": svg_p.name, "svg_sha256": svg_hash,
        "total_svg_groups": len(all_layers), "svg_layers": [ly for ly in all_layers if not NOISE_LAYER_RE.match(ly)][:40],
        "rich_text_groups_merged": merged_rich, "binding_count": len(mapping_records),
        "dom_verified_count": matched_count, "elements": mapping_records,
    }
    if extra_metadata:
        mapping_payload["metadata"] = extra_metadata
    if mapping_out is not None:
        mp = Path(mapping_out)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(mapping_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"backend": backend_used, "svg": svg_p.as_posix(), "svg_sha256": svg_hash, "pdf": pdf_p.as_posix() if pdf_p else None, "png": png_p.as_posix() if png_p else None, "dpi": dpi, "rich_text_groups_merged": merged_rich, **png_info}


def _parse_svg_length_mm(raw: str | None, fallback_px: float) -> float:
    if not raw or not (m := re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-z%]*)\s*$", raw.strip(), re.IGNORECASE)):
        return fallback_px * 25.4 / 96.0
    val, unit = float(m.group(1)), m.group(2).lower()
    if unit == "%":
        return (fallback_px * (val / 100.0)) * 25.4 / 96.0
    return {"mm": val, "cm": val * 10.0, "in": val * 25.4, "pt": val * 25.4 / 72.0}.get(unit, val * 25.4 / 96.0)


def parse_svg_dimensions_mm(svg_path: Path) -> tuple[float, float]:
    from lxml import etree  # type: ignore

    root = etree.parse(str(svg_path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False)).getroot()
    vb = (root.get("viewBox") or "").replace(",", " ").split()
    vb_w, vb_h = (float(vb[2]), float(vb[3])) if len(vb) == 4 else (800.0, 400.0)
    return round(_parse_svg_length_mm(root.get("width"), vb_w), 3), round(_parse_svg_length_mm(root.get("height"), vb_h), 3)


def sanitize_svg_for_html5(svg_path: Path) -> str:
    from lxml import etree  # type: ignore

    root = etree.parse(str(svg_path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False)).getroot()
    for sc in root.xpath(".//*[local-name()='script']"):
        if sc.getparent() is not None:
            sc.getparent().remove(sc)
    return etree.tostring(root, encoding="unicode")


def _pdf_has_real_fonts(pdf_path: Path, expect_cjk: bool = False) -> tuple[bool, int, int]:
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        try:
            if len(doc) < 1:
                return False, 0, 0
            fonts = doc[0].get_fonts(full=True)
            txt = (doc[0].get_text("text") or "").strip()
            cjk_ok = (not expect_cjk) or any("\u4e00" <= c <= "\u9fff" for c in txt)
            return (len(fonts) >= 1 and len(txt) >= 5 and cjk_ok), len(fonts), len(txt)
        finally:
            doc.close()
    except Exception:
        pass
    fonts_n, chars_n, cjk_ok, poppler_probed = 0, 0, not expect_cjk, False
    if shutil.which("pdffonts"):
        try:
            proc = subprocess.run(["pdffonts", str(pdf_path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
            if proc.returncode == 0:
                poppler_probed = True
                fonts_n = sum(1 for ln in (proc.stdout or "").splitlines()[2:] if (m := re.search(r"\s+(yes|no)\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$", ln)) and m.group(1) == "yes")
        except Exception:
            pass
    if shutil.which("pdftotext"):
        try:
            proc = subprocess.run(["pdftotext", "-enc", "UTF-8", str(pdf_path), "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
            if proc.returncode == 0:
                poppler_probed = True
                txt = (proc.stdout or "").strip()
                chars_n = len(txt)
                if expect_cjk:
                    cjk_ok = any("\u4e00" <= c <= "\u9fff" for c in txt)
        except Exception:
            pass
    if fonts_n >= 1 and chars_n >= 5 and cjk_ok:
        return True, fonts_n, chars_n
    return (not poppler_probed and pdf_path.is_file() and pdf_path.stat().st_size > 200), fonts_n, chars_n


def _render_png_from_pdf(pdf_path: Path, png_path: Path, dpi: int = 300) -> bool:
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        try:
            doc[0].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False).save(str(png_path))
        finally:
            doc.close()
        _composite_rgba_white_and_stamp_dpi(png_path, dpi=dpi)
        return True
    except Exception:
        pass
    if shutil.which("pdftoppm"):
        with tempfile.TemporaryDirectory(prefix="svc_pdf2png_") as td:
            subprocess.run(["pdftoppm", "-png", "-singlefile", "-r", str(dpi), str(pdf_path), str(Path(td) / "out")], check=False, capture_output=True, timeout=30)
            gen = Path(td) / "out.png"
            if gen.is_file():
                shutil.copy2(gen, png_path)
                _composite_rgba_white_and_stamp_dpi(png_path, dpi=dpi)
                return True
    return False


def render_svg_to_pdf_and_png(svg_path: str | Path, pdf_path: str | Path | None = None, png_path: str | Path | None = None, dpi: int = 300, prefer_backend: str = "auto", fontconfig_file: str | None = None, allow_chromium: bool = True, env_probe_path: str | Path | None = None) -> dict[str, Any]:
    """Zero-cairosvg cascade: playwright_chromium -> rsvg-convert -> inkscape -> fitz (+ pdftoppm)."""
    if env_probe_path:
        try:
            ep = Path(env_probe_path)
            if ep.is_file():
                pd = json.loads(ep.read_text(encoding="utf-8"))
                if fontconfig_file is None:
                    fontconfig_file = (pd.get("fonts") or {}).get("fontconfig_file")
                if allow_chromium and (pd.get("playwright_chromium") or {}).get("launch_ok") is False:
                    allow_chromium = False
        except Exception:
            pass
    svg_p = Path(svg_path).resolve()
    pdf_p = Path(pdf_path).resolve() if pdf_path else None
    png_p = Path(png_path).resolve() if png_path else None
    for p in (pdf_p, png_p):
        if p is not None:
            p.parent.mkdir(parents=True, exist_ok=True)
    w_mm, h_mm = parse_svg_dimensions_mm(svg_p)
    px_w = max(64, int(round(w_mm * dpi / 25.4)))
    svg_clean = sanitize_svg_for_html5(svg_p)
    expect_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in svg_clean)
    attempts: list[dict[str, Any]] = []
    raw_backends = [prefer_backend] if prefer_backend != "auto" else ["playwright_chromium", "rsvg-convert", "inkscape", "fitz"]
    backends = [b for b in raw_backends if b != "cairosvg" and (allow_chromium or b != "playwright_chromium")]
    sub_env = {**os.environ, **({"FONTCONFIG_FILE": str(fontconfig_file)} if (sys.platform.startswith("linux") and fontconfig_file and Path(fontconfig_file).is_file()) else {})}

    def _finish(bname: str) -> dict[str, Any] | None:
        pdf_ok, fc, chars = _pdf_has_real_fonts(pdf_p, expect_cjk=expect_cjk) if pdf_p else (True, 0, 0)
        png_ok = (png_p is None) or (png_p.is_file() and png_p.stat().st_size > 200)
        attempts.append({"backend": bname, "pdf_ok": pdf_ok, "png_ok": png_ok, "fonts": fc, "chars": chars})
        return {"backend": bname, "width_mm": w_mm, "height_mm": h_mm, "dpi": dpi, "pdf_ok": pdf_ok, "png_ok": png_ok, "attempts": attempts} if (pdf_ok and png_ok) else None

    for backend in backends:
        try:
            if backend == "playwright_chromium":
                from playwright.sync_api import sync_playwright  # type: ignore

                html = f"<!doctype html><html><head><meta charset='utf-8'><style>@page{{size:{w_mm}mm {h_mm}mm;margin:0;}}html,body{{margin:0;padding:0;width:{w_mm}mm;height:{h_mm}mm;overflow:hidden;background:#fff;}}body>svg{{display:block;width:{w_mm}mm;height:{h_mm}mm;}}</style></head><body>{svg_clean}</body></html>"
                with sync_playwright() as p:
                    browser = probe_env.launch_chromium_safe(p, fontconfig_file=fontconfig_file)
                    try:
                        page = browser.new_page(viewport={"width": max(64, int(round(w_mm * 96.0 / 25.4))), "height": max(64, int(round(h_mm * 96.0 / 25.4)))}, device_scale_factor=max(1.0, dpi / 96.0))
                        page.set_default_timeout(15000)
                        page.route("**/*", lambda r: r.abort() if r.request.url.startswith(("http://", "https://")) else r.continue_())
                        page.set_content(html, wait_until="load")
                        page.evaluate("async () => { await document.fonts.ready; }")
                        page.emulate_media(media="print")
                        if pdf_p is not None:
                            page.pdf(path=str(pdf_p), width=f"{w_mm}mm", height=f"{h_mm}mm", page_ranges="1", print_background=True, margin={"top": "0", "right": "0", "bottom": "0", "left": "0"})
                        if png_p is not None and not (pdf_p is not None and _render_png_from_pdf(pdf_p, png_p, dpi=dpi)):
                            page.screenshot(path=str(png_p), full_page=False)
                            _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
                    finally:
                        browser.close()
                if (out := _finish(backend)):
                    return out
            elif backend == "rsvg-convert" and shutil.which("rsvg-convert"):
                if pdf_p is not None:
                    subprocess.run(["rsvg-convert", "-f", "pdf", "-o", str(pdf_p), str(svg_p)], env=sub_env, check=True, capture_output=True, timeout=30)
                if png_p is not None:
                    subprocess.run(["rsvg-convert", "-f", "png", "-w", str(px_w), "--background-color=white", "-o", str(png_p), str(svg_p)], env=sub_env, check=True, capture_output=True, timeout=30)
                    _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
                if (out := _finish(backend)):
                    return out
            elif backend == "inkscape" and shutil.which("inkscape"):
                if pdf_p is not None:
                    subprocess.run(["inkscape", str(svg_p), "--export-type=pdf", f"--export-filename={pdf_p}"], env=sub_env, check=True, capture_output=True, timeout=45)
                if png_p is not None:
                    subprocess.run(["inkscape", str(svg_p), "--export-type=png", f"--export-dpi={dpi}", "--export-background=#ffffff", "--export-background-opacity=1.0", f"--export-filename={png_p}"], env=sub_env, check=True, capture_output=True, timeout=45)
                    _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
                if (out := _finish(backend)):
                    return out
            elif backend == "fitz":
                import fitz  # type: ignore

                src = fitz.open(str(svg_p))
                try:
                    pdf_bytes = src.convert_to_pdf()
                finally:
                    src.close()
                if pdf_p is not None:
                    pdf_p.write_bytes(pdf_bytes)
                if png_p is not None:
                    if pdf_p is not None:
                        _render_png_from_pdf(pdf_p, png_p, dpi=dpi)
                    else:
                        pdoc = fitz.open("pdf", pdf_bytes)
                        try:
                            pdoc[0].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False).save(str(png_p))
                        finally:
                            pdoc.close()
                        _composite_rgba_white_and_stamp_dpi(png_p, dpi=dpi)
                if (out := _finish(backend)):
                    return out
        except Exception as exc:
            attempts.append({"backend": backend, "error": f"{type(exc).__name__}: {exc}"})

    return {"backend": "fallback_exhausted", "width_mm": w_mm, "height_mm": h_mm, "dpi": dpi, "pdf_ok": False if pdf_p else True, "png_ok": False if png_p else True, "attempts": attempts}


def _build_pptx_preview(png_path: str | Path, pptx_path: str | Path, title: str = "", caption: str = "") -> dict[str, Any]:
    from PIL import Image  # type: ignore
    from pptx import Presentation  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore

    png_p, pptx_p = Path(png_path).resolve(), Path(pptx_path).resolve()
    pptx_p.parent.mkdir(parents=True, exist_ok=True)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    top_in = 0.35
    if title:
        p = slide.shapes.add_textbox(Inches(0.5), Inches(0.25), Inches(12.333), Inches(0.55)).text_frame.paragraphs[0]
        p.text, p.font.size, p.font.bold = title, Pt(18), True
        top_in = 0.9
    with Image.open(png_p) as im:
        iw, ih = im.size
    max_w, max_h, aspect = 12.2, (5.8 if caption else 6.25), iw / max(ih, 1)
    disp_w, disp_h = (max_w, max_w / aspect) if (max_w / aspect <= max_h) else (max_h * aspect, max_h)
    slide.shapes.add_picture(str(png_p), Inches((13.333 - disp_w) / 2.0), Inches(top_in), width=Inches(disp_w), height=Inches(disp_h))
    if caption:
        cp = slide.shapes.add_textbox(Inches(0.5), Inches(top_in + disp_h + 0.15), Inches(12.333), Inches(0.55)).text_frame.paragraphs[0]
        cp.text, cp.font.size = caption, Pt(11)
    prs.save(str(pptx_p))
    return {"pptx": pptx_p.as_posix(), "size_bytes": pptx_p.stat().st_size}


def main() -> int:
    ap = argparse.ArgumentParser(description="Chart primitives CLI (render-svg, build-pptx).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_ren = sub.add_parser("render-svg")
    p_ren.add_argument("--svg", required=True)
    p_ren.add_argument("--pdf", default="")
    p_ren.add_argument("--png", default="")
    p_ren.add_argument("--dpi", type=int, default=300)
    p_ren.add_argument("--backend", default="auto")
    p_ren.add_argument("--env-probe", default="")
    p_ppt = sub.add_parser("build-pptx")
    p_ppt.add_argument("--png", required=True)
    p_ppt.add_argument("--pptx", required=True)
    p_ppt.add_argument("--title", default="")
    p_ppt.add_argument("--caption", default="")
    args = ap.parse_args()
    if args.cmd == "render-svg":
        ep_data = json.loads(Path(args.env_probe).read_text(encoding="utf-8")) if (args.env_probe and Path(args.env_probe).is_file()) else {}
        fc = (ep_data.get("fonts") or {}).get("fontconfig_file")
        pw_ok = (ep_data.get("environment") or {}).get("playwright_launch_ok", True)
        res = render_svg_to_pdf_and_png(args.svg, pdf_path=args.pdf or None, png_path=args.png or None, dpi=args.dpi, prefer_backend=args.backend, fontconfig_file=fc, allow_chromium=bool(pw_ok))
        safe_print_json(res)
        return 0 if (res["pdf_ok"] and res["png_ok"]) else 2
    res = _build_pptx_preview(args.png, args.pptx, title=args.title, caption=args.caption)
    safe_print_json(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
