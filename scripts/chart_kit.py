"""Publication Matplotlib helpers and clean AST standalone inliner."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import ast
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import tokenize
import zipfile
from pathlib import Path
from typing import Any

PINNED_EPOCH = "946684800"
PINNED_ZIP_TIME = (2000, 1, 1, 0, 0, 0)
SVG_NS = "http://www.w3.org/2000/svg"
XML_NS = "http://www.w3.org/XML/1998/namespace"
INLINE_SENTINEL = "# --- Inlined standalone helpers ---"

DEFAULT_PALETTE = [
    "#0072B2", "#E69F00", "#009E73", "#D55E00",
    "#CC79A7", "#56B4E9", "#F0E442", "#333333",
]
DEFAULT_CONTROL_COLOR = "#64748B"
_DEFAULT_PALETTES: dict[str, list[str]] = {
    "okabe_ito": list(DEFAULT_PALETTE),
    "nature_npg": [
        "#3C5488", "#E64B35", "#00A087", "#4DBBD5",
        "#F39B7F", "#8491B4", "#91D1C2", "#DC0000",
    ],
}

_FONT_SINGLE = (10.5, 9.0, 8.0, 7.2, 10.5, 8.5, 7.5, 7.5)
_FONT_DOUBLE = (11.5, 9.5, 8.5, 7.2, 12.0, 9.5, 8.5, 8.0)
_PRESET_SPECS: dict[str, tuple[Any, ...]] = {
    "nature_single": (89.0, 70.0, _FONT_SINGLE, "okabe_ito", False),
    "nature_double": (180.0, 90.0, _FONT_DOUBLE, "okabe_ito", False),
    "science_double": (184.0, 95.0, _FONT_DOUBLE, "nature_npg", False),
    "cns_cn_double": (180.0, 96.0, (12.0, 10.0, 8.5, 7.2, 12.0, 9.5, 8.5, 8.0), "okabe_ito", True),
    "science_single_col": (85.0, 70.0, _FONT_SINGLE, "nature_npg", False),
    "cell_single_col": (85.0, 72.0, _FONT_SINGLE, "okabe_ito", False),
    "cell_double_col": (174.0, 92.0, _FONT_DOUBLE, "okabe_ito", False),
    "lancet_double_col": (175.0, 92.0, _FONT_DOUBLE, "okabe_ito", False),
    "acs_single_col": (82.5, 68.0, _FONT_SINGLE, "okabe_ito", False),
    "acs_double_col": (177.8, 92.0, _FONT_DOUBLE, "okabe_ito", False),
    "ieee_double_col": (181.9, 90.0, (11.5, 9.5, 8.5, 7.2, 11.5, 9.0, 8.0, 7.5), "okabe_ito", False),
    "presentation_16_9": (338.67, 165.0, (16.0, 13.5, 11.5, 9.0, 18.0, 13.0, 11.5, 11.0), "okabe_ito", False),
}
_DEFAULT_PRESETS: dict[str, dict[str, Any]] = {
    name: {
        "width_mm": spec[0], "default_height_mm": spec[1], "dpi": 300,
        "font_size_suptitle": spec[2][0], "font_size_panel_title": spec[2][1],
        "font_size_subtitle": spec[2][2], "font_size_footnote": spec[2][3],
        "font_size_panel_label": spec[2][4], "font_size_axis_label": spec[2][5],
        "font_size_tick": spec[2][6], "font_size_legend": spec[2][6],
        "font_size_annotation": spec[2][7], "palette": spec[3], "cjk_preferred": spec[4],
    }
    for name, spec in _PRESET_SPECS.items()
}
_PRESET_ALIASES: dict[str, str] = {
    "nature": "nature_double", "science": "science_double", "science_single": "science_single_col",
    "cell": "cell_double_col", "cell_single": "cell_single_col", "cell_double": "cell_double_col",
    "acs_single": "acs_single_col", "acs_double": "acs_double_col", "ieee": "ieee_double_col",
    "single": "nature_single", "double": "nature_double", "wide": "nature_double",
    "lancet": "lancet_double_col", "lancet_double": "lancet_double_col", "nejm": "nature_double",
    "pnas": "nature_double", "chinese": "cns_cn_double", "gb_double": "cns_cn_double",
    "16_9": "presentation_16_9", "slide": "presentation_16_9",
}

_CJK_RE = re.compile(r"[\u3400-\u9FFF\uF900-\uFAFF\u3000-\u303F\uFF00-\uFFEF]")
_SUP_RE = re.compile(r"[\u2070-\u209F\u00B2\u00B3\u00B9]")
_DEJAVU_NEEDED_RE = re.compile(r"[\u2070-\u209F\u221E\u2248\u2260\u2264\u2265]")
_ROTATE_ANGLE_RE = re.compile(r"rotate\(\s*([+-]?\d*\.?\d+)")
_TRANSLATE_XY_RE = re.compile(
    r"translate\(\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"(?:[\s,]+([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?))?\s*\)"
)
_RICH_TOKEN_RE = re.compile(
    r"(\*\*[^\s*](?:[^*]*[^\s*])?\*\*|\*[^\s*,;](?:[^*,;]*[^\s*,;])?\*|_\{[^}]+\}|\^\{[^}]+\})"
)
_NEG_CONTROL_RE = re.compile(
    r"\b(vehicle|mock|blank|sham|untreated|saline|dmso|baseline|"
    r"neg(?:ative)?[\s_-]*(?:ctrl|control)|ctrl|control|wt|wild[\s_-]*type)\b"
    r"|阴性对照|空白对照|溶剂对照|对照组|未处理",
    re.IGNORECASE,
)
_POS_CONTROL_RE = re.compile(
    r"\b(pos(?:itive)?[\s_-]*(?:ctrl|control)|ref(?:erence)?[\s_-]*drug|"
    r"standard[\s_-]*care)\b|阳性对照",
    re.IGNORECASE,
)
_PDF_DATE_RE = re.compile(rb"/(CreationDate|ModDate)\s*\([^)]*\)")
_PDF_ID_RE = re.compile(rb"/ID\s*\[\s*<[0-9A-Fa-f]+>\s*<[0-9A-Fa-f]+>\s*\]")
_MISSING_STR_TOKENS = frozenset(
    {"", "na", "n/a", "nr", "n/r", "nd", "n/d", "nan", "none", "null", "missing", "-", "—"}
)


def docker_chromium_args() -> list[str]:
    """Return sandbox-safe Chromium launch flags for Linux Docker containers."""
    return [
        "--no-sandbox", "--disable-dev-shm-usage",
        "--disable-gpu", "--font-render-hinting=none",
    ]


def sha256_file(file_path: Path) -> str:
    """Compute hexadecimal SHA-256 digest of a file in streaming chunks."""
    digest = hashlib.sha256()
    with Path(file_path).open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def _relative_luminance(color_spec: Any) -> float:
    """Compute WCAG 2.1 relative luminance for hex, named, or RGB(A) color."""
    import matplotlib.colors as mcolors

    if isinstance(color_spec, (list, tuple)) and len(color_spec) >= 3:
        vals = [float(item) for item in color_spec]
        scale = 255.0 if max(vals[:3]) > 1.0 else 1.0
        alpha = vals[3] / 255.0 if (len(vals) >= 4 and vals[3] > 1.0) else (
            vals[3] if len(vals) >= 4 else 1.0
        )
        rgb = [vals[pos] / scale for pos in range(3)]
    else:
        red, green, blue, alpha = mcolors.to_rgba(color_spec)
        rgb = [red, green, blue]
    alpha = min(1.0, max(0.0, alpha))
    comp = [min(1.0, max(0.0, chan * alpha + 1.0 - alpha)) for chan in rgb]
    lin = [chan / 12.92 if chan <= 0.03928 else ((chan + 0.055) / 1.055) ** 2.4 for chan in comp]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def wcag_text_color(bg_hex: Any) -> str:
    """Pick dark `#111827` or white `#FFFFFF` ink maximizing WCAG contrast."""
    bg_lum, dark_lum = _relative_luminance(bg_hex), _relative_luminance("#111827")
    dark_ratio = (max(bg_lum, dark_lum) + 0.05) / (min(bg_lum, dark_lum) + 0.05)
    white_ratio = (max(bg_lum, 1.0) + 0.05) / (min(bg_lum, 1.0) + 0.05)
    return "#111827" if dark_ratio >= white_ratio else "#FFFFFF"


def fmt_minus(text: Any) -> str:
    """Replace ASCII hyphen-minus before digits with typographic minus `−`."""
    return re.sub(r"(^|[\s(\[{=,:])-(?=\d)", "\\1\u2212", str(text))


def normalize_cell_fmt(cell_fmt: str | None) -> str:
    """Normalize format specs like `{:+.2f}` or `%.2f` to bare `+.2f`."""
    if not cell_fmt:
        return ".2f"
    cleaned = str(cell_fmt).strip()
    brace_match = re.fullmatch(r"\{[^:]*:([^}]+)\}", cleaned)
    cleaned = brace_match.group(1).strip() if brace_match else cleaned.lstrip("%").strip()
    try:
        format(1.25, cleaned)
        return cleaned
    except (ValueError, TypeError):
        return ".2f"


def fmt_pvalue(p_value: float | str, *, italic_p: bool = True) -> str:
    """Format a p-value per Nature/Science rules without `p=<` duplication."""
    prefix = "*p*" if italic_p else "p"
    if isinstance(p_value, str):
        stripped = p_value.strip()
        if not stripped:
            return ""
        lower = stripped.lower()
        if lower in ("ns", "n.s.", "n.s"):
            return "n.s."
        if lower.startswith(("p", "*p*")):
            return stripped
        if stripped.startswith(("<", "≤")):
            return f"{prefix} {stripped[0]} {stripped[1:].strip()}"
        try:
            numeric = float(stripped)
        except ValueError:
            return stripped
    else:
        numeric = float(p_value)

    if math.isnan(numeric):
        return f"{prefix} = NR"
    if numeric < 0.0001:
        if numeric <= 0.0:
            return f"{prefix} < 0.0001"
        exponent = int(math.floor(math.log10(numeric)))
        return f"{prefix} = {numeric / (10.0 ** exponent):.1f} × 10^{{{fmt_minus(exponent)}}}"
    if numeric < 0.001:
        return f"{prefix} = {numeric:.4f}"
    return f"{prefix} = {numeric:.3f}" if numeric < 0.05 else f"{prefix} = {numeric:.2f}"


def is_negative_control(series_name: str) -> bool:
    """Return True for negative/vehicle controls while excluding positive ones."""
    text = str(series_name or "").strip()
    return bool(text and not _POS_CONTROL_RE.search(text) and _NEG_CONTROL_RE.search(text))


def assign_series_colors(
    series_names: list[str], palette: list[str] | None = None, *,
    control_color: str = DEFAULT_CONTROL_COLOR, explicit_colors: dict[str, str] | None = None,
) -> dict[str, str]:
    """Assign unique, accessible colors to series without duplicate swatches."""
    pool = list(palette or DEFAULT_PALETTE)
    chosen: dict[str, str] = {}
    used: set[str] = set()
    explicit_map: dict[str, str] = {}
    if isinstance(explicit_colors, dict):
        explicit_map = {str(name): str(color_val) for name, color_val in explicit_colors.items() if color_val}
    elif isinstance(explicit_colors, (list, tuple)):
        explicit_map = {
            str(name): str(color_val)
            for name, color_val in zip(series_names, explicit_colors) if color_val
        }
    for name, color_val in explicit_map.items():
        if name in series_names and color_val:
            chosen[name] = color_val.upper()
            used.add(chosen[name])
    for name in series_names:
        if name in chosen:
            continue
        if is_negative_control(name) and control_color.upper() not in used:
            picked = control_color.upper()
        else:
            picked = next(
                (cand.upper() for cand in pool if cand.upper() not in used),
                DEFAULT_PALETTE[len(chosen) % len(DEFAULT_PALETTE)].upper(),
            )
        chosen[name] = picked
        used.add(picked)
    return chosen


def _load_preset_catalog() -> dict[str, Any]:
    """Load `references/journal_styles.json` if present, else embedded presets."""
    if "__file__" in globals():
        cat_path = Path(__file__).resolve().parent.parent / "references" / "journal_styles.json"
        if cat_path.is_file():
            try:
                return json.loads(cat_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
    return {"presets": _DEFAULT_PRESETS, "palettes": _DEFAULT_PALETTES}


def _register_extracted_fonts(work_dir: Path | None, env_profile: dict[str, Any]) -> list[str]:
    """Register `.mpl_fonts/*` via `addfont` BEFORE filtering `ttflist`."""
    from matplotlib import font_manager

    added_names: list[str] = []
    candidates: list[Path] = []
    if work_dir is not None and (Path(work_dir) / ".mpl_fonts").is_dir():
        for ext in ("*.ttf", "*.otf"):
            candidates.extend(sorted((Path(work_dir) / ".mpl_fonts").glob(ext)))
    fonts_meta = env_profile.get("fonts") or {}
    for key_name in ("extracted_cjk_font", "extracted_cjk_otf", "extracted_cjk_ttf"):
        ext_font = fonts_meta.get(key_name)
        if ext_font and Path(ext_font).is_file() and Path(ext_font) not in candidates:
            candidates.append(Path(ext_font))
    for font_path in candidates:
        try:
            font_manager.fontManager.addfont(str(font_path))
            family_name = font_manager.FontProperties(fname=str(font_path)).get_name()
            if family_name and family_name not in added_names:
                added_names.append(family_name)
        except Exception:
            continue
    return added_names


def _auto_discover_cjk_font(work_dir: Path | None) -> tuple[str | None, bool]:
    """Discover or extract a Linux/Windows CJK font when `work_dir` is empty."""
    from matplotlib import font_manager

    installed = {entry.name for entry in font_manager.fontManager.ttflist}
    for family in ("Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "Droid Sans Fallback", "Microsoft YaHei", "SimHei", "PingFang SC"):
        if family in installed:
            return (family, False)
    fc_list = shutil.which("fc-list")
    if not fc_list:
        return (None, False)
    try:
        proc = subprocess.run([fc_list, ":lang=zh", "-f", "%{file}|%{family}|%{index}\n"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, check=False)
    except OSError:
        return (None, False)
    for raw_line in proc.stdout.splitlines():
        parts = raw_line.strip().split("|")
        if len(parts) < 2 or not Path(parts[0].strip()).is_file():
            continue
        font_file, family_str = Path(parts[0].strip()), parts[1].split(",")[0].strip()
        face_index = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        suffix_l = font_file.suffix.lower()
        if suffix_l in (".ttf", ".otf"):
            try:
                font_manager.fontManager.addfont(str(font_file))
                return (family_str, suffix_l == ".otf" or "-vf." in font_file.name.lower())
            except Exception:
                continue
        if suffix_l == ".ttc":
            out_dir = (Path(work_dir) / ".mpl_fonts") if work_dir is not None else Path(tempfile.mkdtemp(prefix="mpl_cjk_"))
            out_dir.mkdir(parents=True, exist_ok=True)
            try:
                from fontTools.ttLib import TTFont

                with TTFont(str(font_file), fontNumber=face_index, lazy=True) as face:
                    is_cff = "CFF " in face or "CFF2" in face or "fvar" in face
                    out_font = out_dir / f"{font_file.stem}_face{face_index}{'.otf' if is_cff else '.ttf'}"
                    if not out_font.is_file():
                        face.save(str(out_font))
                font_manager.fontManager.addfont(str(out_font))
                return (font_manager.FontProperties(fname=str(out_font)).get_name() or family_str, is_cff)
            except Exception:
                return (family_str, True)
    return (None, False)


def setup_journal_style(
    preset: str = "nature_double", *, cjk: bool = False,
    env_profile: dict[str, Any] | None = None, work_dir: Path | None = None,
    dpi: int = 300, width_mm: float | None = None, height_mm: float | None = None,
) -> dict[str, Any]:
    """Configure deterministic Matplotlib rcParams and return style metadata."""
    import matplotlib

    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    os.environ["SOURCE_DATE_EPOCH"] = PINNED_EPOCH
    profile = dict(env_profile or {})
    if not profile and work_dir is not None and (Path(work_dir) / "env_profile.json").is_file():
        try:
            profile = json.loads((Path(work_dir) / "env_profile.json").read_text("utf-8"))
        except (OSError, ValueError):
            profile = {}

    added_fonts = _register_extracted_fonts(work_dir, profile)
    installed = {entry.name for entry in font_manager.fontManager.ttflist}
    glyf_set = {
        entry.name for entry in font_manager.fontManager.ttflist
        if not any(tok in str(entry.fname).lower() for tok in (".otf", "-vf.", "variable"))
    }
    fonts_meta = profile.get("fonts") or {}
    latin_pool = (
        fonts_meta.get("latin_recommended"), "Arial", "Liberation Sans", "Helvetica", "DejaVu Sans",
    )
    latin_font = next((name for name in latin_pool if name and name in installed), "DejaVu Sans")

    cjk_font: str | None = None
    pdf_cjk_via_chromium = bool(fonts_meta.get("pdf_cjk_via_chromium", False))
    if cjk:
        cjk_pool = [
            fonts_meta.get("cjk_recommended"), *added_fonts,
            "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Noto Sans CJK SC", "Noto Sans SC",
            "Source Han Sans SC", "Microsoft YaHei", "SimHei", "PingFang SC",
        ]
        cjk_font = next((name for name in cjk_pool if name and name in glyf_set), None)
        if cjk_font is None:
            cjk_font = next((name for name in cjk_pool if name and name in installed), None)
            if cjk_font is not None:
                pdf_cjk_via_chromium = True
            else:
                cjk_font, is_cff = _auto_discover_cjk_font(work_dir)
                if is_cff:
                    pdf_cjk_via_chromium = True

    font_chain = [
        name for name in dict.fromkeys([cjk_font if cjk else None, latin_font, "DejaVu Sans"])
        if name
    ]
    catalog = _load_preset_catalog()
    presets = catalog.get("presets") or catalog
    key = _PRESET_ALIASES.get(preset.lower(), preset)
    preset_cfg = presets.get(key) if isinstance(presets, dict) else None
    preset_cfg = preset_cfg if isinstance(preset_cfg, dict) else _DEFAULT_PRESETS["nature_double"]

    resolved_w = float(width_mm or preset_cfg.get("width_mm") or 180.0)
    resolved_h = float(
        height_mm or preset_cfg.get("default_height_mm") or preset_cfg.get("height_mm") or 96.0
    )
    base_pt = float(preset_cfg.get("font_size_axis_label") or preset_cfg.get("base_pt") or 8.5)
    raw_pal = preset_cfg.get("palette") or catalog.get("default_palette")
    pal_map = (
        catalog.get("palettes") if isinstance(catalog.get("palettes"), dict) else _DEFAULT_PALETTES
    )
    if isinstance(raw_pal, str) and isinstance(pal_map.get(raw_pal), list):
        palette = list(pal_map[raw_pal])
    elif isinstance(raw_pal, list) and raw_pal:
        palette = [str(color_item) for color_item in raw_pal]
    else:
        palette = list(DEFAULT_PALETTE)

    plt.rcParams.update({
        "font.family": "sans-serif", "font.sans-serif": font_chain, "font.size": base_pt,
        "axes.titlesize": base_pt + 1.0, "axes.titleweight": "bold", "axes.labelsize": base_pt,
        "axes.linewidth": 0.65, "axes.edgecolor": "#334155", "axes.unicode_minus": True,
        "xtick.labelsize": max(base_pt - 0.8, 7.2), "ytick.labelsize": max(base_pt - 0.8, 7.2),
        "xtick.major.width": 0.6, "ytick.major.width": 0.6, "xtick.color": "#334155",
        "ytick.color": "#334155", "legend.fontsize": max(base_pt - 0.8, 7.2),
        "legend.labelspacing": 0.72, "legend.frameon": False, "figure.dpi": dpi, "savefig.dpi": dpi,
        "savefig.facecolor": "#FFFFFF", "svg.fonttype": "none",
        "svg.hashsalt": "source_value_charts", "pdf.fonttype": 42, "ps.fonttype": 42,
        "text.parse_math": False, "lines.linewidth": 1.4, "patch.linewidth": 0.6,
    })
    return {
        "preset": key, "cjk": bool(cjk), "dpi": int(dpi), "palette": palette,
        "control_color": DEFAULT_CONTROL_COLOR, "width_mm": resolved_w, "height_mm": resolved_h,
        "figsize_in": (resolved_w / 25.4, resolved_h / 25.4), "latin_font": latin_font,
        "cjk_font": cjk_font, "font_chain": font_chain, "linespacing": 1.62 if cjk else 1.45,
        "pdf_cjk_via_chromium": pdf_cjk_via_chromium,
        "font_env": dict(fonts_meta.get("font_env") or {}),
        "font_sizes": {
            "suptitle": float(preset_cfg.get("font_size_suptitle") or base_pt + 2.5),
            "subtitle": float(preset_cfg.get("font_size_subtitle") or base_pt),
            "panel_label": float(preset_cfg.get("font_size_panel_label") or base_pt + 2.5),
            "panel_title": float(preset_cfg.get("font_size_panel_title") or base_pt + 0.8),
            "axis": base_pt,
            "tick": float(preset_cfg.get("font_size_tick") or max(base_pt - 0.8, 7.2)),
            "legend": float(preset_cfg.get("font_size_legend") or max(base_pt - 0.8, 7.2)),
            "annotation": float(preset_cfg.get("font_size_annotation") or max(base_pt - 1.0, 7.2)),
            "footnote": max(float(preset_cfg.get("font_size_footnote") or 7.2), 7.2),
        },
    }


def _default_style_meta() -> dict[str, Any]:
    """Build fallback style metadata from current Matplotlib rcParams."""
    import matplotlib.pyplot as plt

    chain = list(plt.rcParams.get("font.sans-serif") or ["DejaVu Sans"])
    base_pt = float(plt.rcParams.get("font.size") or 8.5)
    return {
        "cjk": False, "latin_font": str(chain[0]), "cjk_font": None, "font_chain": chain,
        "linespacing": 1.45, "palette": list(DEFAULT_PALETTE),
        "control_color": DEFAULT_CONTROL_COLOR, "figsize_in": (180.0 / 25.4, 96.0 / 25.4),
        "font_sizes": {
            "suptitle": base_pt + 2.5, "subtitle": base_pt, "panel_label": base_pt + 2.5,
            "panel_title": base_pt + 0.8, "axis": base_pt, "tick": max(base_pt - 0.8, 7.2),
            "legend": max(base_pt - 0.8, 7.2), "annotation": max(base_pt - 1.0, 7.2), "footnote": 7.2,
        },
    }


def pick_font(text: str, style: dict[str, Any]) -> str:
    """Route CJK strings to `cjk_font`, superscripts to `DejaVu Sans`, else Latin."""
    raw = str(text or "")
    if style.get("cjk_font") and _CJK_RE.search(raw):
        return str(style["cjk_font"])
    if _SUP_RE.search(raw) or _DEJAVU_NEEDED_RE.search(raw):
        return "DejaVu Sans"
    return str(style.get("latin_font") or "DejaVu Sans")


def apply_axes_style(
    ax: Any, style: dict[str, Any], *, title: str = "", xlabel: str = "",
    ylabel: str = "", panel_label: str = "", panel_id: str | None = None,
    grid_y: bool = True, grid_x: bool = False, refline_y: float | None = None,
) -> str:
    """Apply despined publication styling, unified `panel_id`, and font routing."""
    clean_lbl = re.sub(r"[^A-Za-z0-9]", "", str(panel_label or ""))
    resolved_id = panel_id or (f"panel_{clean_lbl.lower()}" if len(clean_lbl) == 1 else "panel_0")
    ax.set_gid(resolved_id)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set(linewidth=0.65, color="#334155")
    ax.set_axisbelow(True)
    if grid_y:
        ax.yaxis.grid(True, color="#E5E7EB", linewidth=0.55, linestyle="-")
    if grid_x:
        ax.xaxis.grid(True, color="#E5E7EB", linewidth=0.55, linestyle="-")
    if refline_y is not None:
        ax.axhline(float(refline_y), color="#94A3B8", linewidth=0.7, linestyle="--", zorder=1)

    sizes, spacing = style["font_sizes"], style["linespacing"]
    def _add_label(setter: Any, text: str, **extra: Any) -> None:
        if text:
            setter(
                text, fontsize=extra.pop("fontsize"), color=extra.pop("color"),
                fontfamily=pick_font(text, style), linespacing=spacing, **extra,
            )

    _add_label(
        ax.set_title, title, loc="left", pad=7.0,
        fontsize=sizes["panel_title"], fontweight="bold", color="#0F172A",
    )
    _add_label(ax.set_xlabel, xlabel, labelpad=5.0, fontsize=sizes["axis"], color="#1E293B")
    _add_label(ax.set_ylabel, ylabel, labelpad=5.0, fontsize=sizes["axis"], color="#1E293B")
    if panel_label:
        from matplotlib.transforms import ScaledTranslation

        base_tf = ax.transAxes + ScaledTranslation(-10.0 / 72.0, 7.0 / 72.0, ax.figure.dpi_scale_trans)
        lbl_art = ax.text(
            0.0, 1.0, str(panel_label), transform=base_tf, fontsize=sizes["panel_label"],
            fontweight="bold", color="#0F172A", ha="right", va="baseline",
            fontfamily=style["latin_font"],
        )
        lbl_art.set_gid(f"{resolved_id}_label")
    return resolved_id


def parse_rich_segments(markup: str) -> list[dict[str, Any]]:
    """Parse `*italic*`, `**bold**`, `_{sub}`, `^{sup}` into styled segments."""
    segments: list[dict[str, Any]] = []
    for token in _RICH_TOKEN_RE.split(str(markup or "")):
        if not token:
            continue
        if token.startswith("**") and token.endswith("**") and len(token) > 4:
            segments.append({"text": token[2:-2], "bold": True})
        elif token.startswith("*") and token.endswith("*") and len(token) > 2:
            segments.append({"text": token[1:-1], "italic": True})
        elif token.startswith("_{") and token.endswith("}"):
            segments.append({"text": token[2:-1], "sub": True})
        elif token.startswith("^{") and token.endswith("}"):
            segments.append({"text": token[2:-1], "sup": True})
        else:
            segments.append({"text": token})
    return segments or [{"text": ""}]


def draw_rich_text(
    ax: Any, x_pos: float, y_pos: float, markup: str | list[Any],
    style: dict[str, Any] | None = None, *, fontsize: float | None = None,
    color: str = "#111827", ha: str = "center", va: str = "bottom",
    rotation: float = 0.0, transform: Any = None, coords: Any = None,
    gid: str | None = None, zorder: int = 6, bbox: dict[str, Any] | None = None,
    pad: float | None = None, alpha: float | None = None,
    clip_on: bool | None = None, linespacing: float | None = None,
) -> Any:
    """Render mixed italic/bold/sub/sup text natively via `AnnotationBbox`."""
    from matplotlib.offsetbox import AnnotationBbox, HPacker, TextArea, VPacker
    from matplotlib.transforms import ScaledTranslation

    style_meta = style if style is not None else _default_style_meta()
    size_pt = max(float(fontsize or style_meta["font_sizes"]["annotation"]), 7.0)
    eff_spacing = float(linespacing or style_meta.get("linespacing", 1.45))

    raw_segs: list[dict[str, Any]] = []
    if isinstance(markup, str):
        raw_segs = parse_rich_segments(fmt_minus(markup))
    else:
        for item in markup:
            if isinstance(item, str):
                raw_segs.append({"text": fmt_minus(item)})
            elif isinstance(item, dict):
                raw_segs.append({**item, "text": fmt_minus(item.get("text", ""))})
            elif isinstance(item, (tuple, list)) and item:
                opts = dict(item[1] or {}) if len(item) >= 2 else {}
                raw_segs.append({**opts, "text": fmt_minus(item[0])})

    lines: list[list[dict[str, Any]]] = [[]]
    for segment in raw_segs:
        for part_idx, part_str in enumerate(str(segment.get("text", "")).split("\n")):
            if part_idx > 0:
                lines.append([])
            if part_str != "":
                lines[-1].append({**segment, "text": part_str})
    if len(lines) > 1 and not lines[-1]:
        lines.pop()
    lines = lines if any(lines) else [[{"text": ""}]]

    is_fig = hasattr(ax, "transFigure") and not hasattr(ax, "transData")
    fig_obj = ax if is_fig else ax.figure
    if is_fig and hasattr(fig_obj, "get_size_inches"):
        fig_h_pt = max(float(fig_obj.get_size_inches()[1]) * 72.0, 100.0)
        sub_top = float(getattr(getattr(fig_obj, "subplotpars", None), "top", 0.80))
        bottom_min = max(0.032, 8.5 / fig_h_pt)
        if va == "bottom" and y_pos < bottom_min:
            y_pos = bottom_min
        elif y_pos > 0.88:
            pad_pt = (
                8.0 if va == "top"
                else (8.0 + size_pt * 0.48 * len(lines) if va == "center" else 8.0 + size_pt * 0.95 * len(lines))
            )
            top_max = 1.0 - pad_pt / fig_h_pt
            safe_floor = sub_top + 22.0 / fig_h_pt
            if y_pos > top_max and top_max >= safe_floor:
                y_pos = top_max
    xy_coords = coords if coords is not None else (
        transform if transform is not None else (ax.transFigure if is_fig else ax.transData)
    )
    counter = int(getattr(fig_obj, "_svc_rich_counter", 0)) + 1
    setattr(fig_obj, "_svc_rich_counter", counter)
    group_id = (
        str(gid) if (gid and str(gid).startswith("rich_text_"))
        else (f"rich_text_{counter}__{gid}" if gid else f"rich_text_{counter}")
    )

    rot_angle = 0.0
    if rotation is not None and len(lines) <= 1:
        try:
            cand = float(rotation) % 360.0
            rot_angle = cand if 1e-6 < cand < 360.0 - 1e-6 else 0.0
        except (TypeError, ValueError):
            rot_angle = 0.0
    is_rot90, is_rot270 = abs(rot_angle - 90.0) < 1e-3, abs(rot_angle - 270.0) < 1e-3
    meta_reg = getattr(fig_obj, "_svc_rich_meta", None)
    if meta_reg is None:
        meta_reg = {}
        setattr(fig_obj, "_svc_rich_meta", meta_reg)
    line_meta_entries: list[list[dict[str, Any]]] = []

    def _build_row(row_segs: list[dict[str, Any]], line_idx: int) -> Any:
        children, row_meta = [], []
        for seg_idx, segment in enumerate(row_segs or [{"text": " "}]):
            seg_text = str(segment.get("text", ""))
            seg_size = float(segment.get("fontsize") or size_pt)
            dy_svg = (
                size_pt * 0.25 if segment.get("sub")
                else (-size_pt * 0.32 if segment.get("sup") else 0.0)
            )
            if abs(dy_svg) > 1e-6:
                seg_size *= 0.72
            fam = (
                segment.get("fontfamily") or segment.get("family")
                or pick_font(seg_text, style_meta)
            )
            tprops: dict[str, Any] = {
                "fontsize": seg_size, "color": str(segment.get("color") or color),
                "fontfamily": fam,
                "fontstyle": "italic" if segment.get("italic") else str(
                    segment.get("fontstyle") or segment.get("style") or "normal"
                ),
                "fontweight": "bold" if segment.get("bold") else str(
                    segment.get("fontweight") or segment.get("weight") or "normal"
                ),
            }
            if rot_angle > 0.0:
                tprops["rotation"] = rot_angle
            area = TextArea(seg_text, textprops=tprops)
            if abs(dy_svg) > 1e-6:
                shift_xy = (
                    (dy_svg / 72.0, 0.0) if is_rot90
                    else ((-dy_svg / 72.0, 0.0) if is_rot270 else (0.0, -dy_svg / 72.0))
                )
                shift_tf = ScaledTranslation(*shift_xy, fig_obj.dpi_scale_trans)
                area._text.set_transform(area._text.get_transform() + shift_tf)
            run_gid = f"{group_id}__r{line_idx}_{seg_idx}"
            area._text.set_gid(run_gid)
            children.append(area)
            row_meta.append({
                "run_gid": run_gid, "line_idx": line_idx, "seg_idx": seg_idx, "dy_pt": dy_svg,
            })
        line_meta_entries.append(row_meta)
        if (is_rot90 or is_rot270) and len(children) > 1:
            return VPacker(
                children=list(reversed(children)) if is_rot90 else children,
                align="center", pad=0.0, sep=0.0,
            )
        return HPacker(children=children, align="baseline", pad=0.0, sep=0.0)

    packer = _build_row(lines[0], 0) if len(lines) <= 1 else VPacker(
        children=[_build_row(row_segs, line_num) for line_num, row_segs in enumerate(lines)],
        align=ha if ha in ("left", "center", "right") else "center",
        pad=0.0, sep=max(1.8, size_pt * max(0.28, eff_spacing - 1.08)),
    )
    use_box = isinstance(bbox, dict) and bool(bbox)
    ab_kw: dict[str, Any] = {
        "xycoords": xy_coords,
        "box_alignment": (
            {"left": 0.0, "center": 0.5, "right": 1.0}.get(ha, 0.5),
            {"bottom": 0.0, "baseline": 0.0, "center": 0.5, "top": 1.0}.get(va, 0.5),
        ),
        "frameon": use_box, "pad": float(pad) if pad is not None else (0.18 if use_box else 0.0),
        "zorder": zorder,
    }
    if use_box:
        ab_kw["bboxprops"] = dict(bbox or {})
    ann_box = AnnotationBbox(packer, (x_pos, y_pos), **ab_kw)
    ann_box.set_clip_on(bool(clip_on) if clip_on is not None else False)
    if alpha is not None:
        ann_box.set_alpha(float(alpha))
    ann_box.set_gid(group_id)
    ax.add_artist(ann_box)
    anchor_x_pt = (
        float(x_pos) * float(fig_obj.get_size_inches()[0]) * 72.0
        if (is_fig and ha == "center" and hasattr(fig_obj, "get_size_inches")) else None
    )
    meta_reg[group_id] = {
        "lines": line_meta_entries, "rot_angle": rot_angle, "ha": ha, "anchor_x_pt": anchor_x_pt,
    }
    return ann_box


def fit_category_ticks(
    ax: Any, labels: list[str], style: dict[str, Any], *,
    fig_width_in: float | None = None, italic: bool = False,
) -> float:
    """Wrap wide labels on `/` or space first; shrink or rotate only if still overflowing."""
    width_in = float(fig_width_in or style["figsize_in"][0])
    tick_pt = float(style["font_sizes"]["tick"])
    slot_pt = ax.get_position().width * width_in * 72.0 / max(len(labels), 1)

    wrapped: list[str] = []
    for raw_label in labels:
        text = str(raw_label)
        if "\n" not in text and len(text) * tick_pt * 0.60 > slot_pt * 0.88:
            if "/" in text:
                part_a, part_b = text.split("/", 1)
                wrapped.append(f"{part_a}/\n{part_b}")
            elif " " in text:
                mid = len(text) // 2
                split_at = min(
                    (pos for pos, char in enumerate(text) if char == " "),
                    key=lambda pos: abs(pos - mid),
                )
                wrapped.append(text[:split_at] + "\n" + text[split_at + 1 :])
            else:
                wrapped.append(text)
        else:
            wrapped.append(text)

    longest_line = max((max((len(part) for part in item.splitlines()), default=0) for item in wrapped), default=0)
    eff_pt = tick_pt
    rotate_deg = 0.0
    if longest_line * tick_pt * 0.64 > slot_pt * 0.88:
        shrunk_pt = max(7.2, tick_pt - 0.8)
        if longest_line * shrunk_pt * 0.64 <= slot_pt * 0.90:
            eff_pt = shrunk_pt
        else:
            longest_flat = max((len(str(lbl).replace("\n", " ")) for lbl in labels), default=0)
            rotate_deg = 90.0 if (longest_flat * shrunk_pt * 0.58 > slot_pt * 1.45) else 45.0
            eff_pt = shrunk_pt
            wrapped = [str(lbl).replace("\n", " ") for lbl in labels]

    ax.set_xticks(list(range(len(labels))), labels=wrapped)
    for tick_lbl, lbl_text in zip(ax.get_xticklabels(), wrapped):
        tick_lbl.set(fontsize=eff_pt, fontfamily=pick_font(lbl_text, style), linespacing=style["linespacing"])
        if italic:
            tick_lbl.set_fontstyle("italic")
        if rotate_deg == 90.0:
            tick_lbl.set(rotation=90.0, ha="center", va="top")
        elif rotate_deg:
            tick_lbl.set(rotation=rotate_deg, ha="right", rotation_mode="anchor")
    return rotate_deg


def _wrap_text_visual(text: str, *, max_latin: int, max_cjk: int) -> str:
    """Wrap text cleanly for Latin or CJK visual width without losing paragraphs."""
    raw = str(text or "")
    is_cjk = bool(_CJK_RE.search(raw))
    out_lines: list[str] = []
    for para in raw.splitlines():
        stripped = para.strip()
        if not stripped:
            out_lines.append("")
            continue
        if not is_cjk:
            out_lines.extend(textwrap.fill(
                stripped, width=max(8, int(max_latin)),
                break_long_words=False, break_on_hyphens=False,
            ).splitlines())
            continue
        budget, cur_parts, cur_width = float(max(6, int(max_cjk))), [], 0.0
        for token in re.findall(r"[A-Za-z0-9_./:-]+|.", stripped):
            tok_w = sum(1.0 if _CJK_RE.match(ch) else 0.56 for ch in token)
            if cur_parts and cur_width + tok_w > budget:
                out_lines.append("".join(cur_parts).rstrip())
                cur_parts, cur_width = ([token], tok_w) if token.strip() else ([], 0.0)
            else:
                cur_parts.append(token)
                cur_width += tok_w
        if cur_parts:
            out_lines.append("".join(cur_parts).rstrip())
    return "\n".join(out_lines)


def fit_hbar_labels(
    ax: Any, labels: list[str], style: dict[str, Any], *,
    max_chars: int = 26, italic: bool = False,
) -> list[str]:
    """Wrap long horizontal-bar y-labels cleanly without mutating source labels."""
    wrapped = [
        _wrap_text_visual(str(lbl), max_latin=max_chars, max_cjk=max(8, int(max_chars) // 2))
        for lbl in labels
    ]
    ax.set_yticks(list(range(len(labels))), labels=wrapped)
    tick_pt = float(style["font_sizes"]["tick"])
    for tick_lbl, lbl_text in zip(ax.get_yticklabels(), wrapped):
        min_sp = 1.62 if _CJK_RE.search(lbl_text) else 1.45
        tick_lbl.set(
            fontsize=tick_pt, fontfamily=pick_font(lbl_text, style),
            linespacing=max(float(style["linespacing"]), min_sp),
        )
        if italic:
            tick_lbl.set_fontstyle("italic")
    return wrapped


def add_figure_footnote(
    fig: Any, text: str, style: dict[str, Any], *, y: float = 0.032,
    wrap_latin: int = 92, wrap_cjk: int = 44, fontsize: float = 7.2,
    x: float = 0.03, color: str = "#475569", ha: str = "left", va: str = "bottom",
) -> Any:
    """Place a wrapped bottom figure footnote with width-scaled wrap & spacing."""
    fig_w_pt = float(fig.get_size_inches()[0]) * 72.0 if hasattr(fig, "get_size_inches") else 510.0
    fig_h_pt = float(fig.get_size_inches()[1]) * 72.0 if hasattr(fig, "get_size_inches") else 260.0
    eff_fs = max(float(fontsize), 7.2)
    max_lat = max(40, int((fig_w_pt * 0.88) / (eff_fs * 0.65)))
    max_cjk = max(20, int((fig_w_pt * 0.88) / (eff_fs * 1.12)))
    eff_latin = min(int(wrap_latin), max_lat)
    eff_cjk = min(int(wrap_cjk), max_cjk)
    clean_txt = re.sub(r"\*{1,2}([^*]+)\*{1,2}", r"\1", str(text or ""))
    wrapped = _wrap_text_visual(fmt_minus(clean_txt), max_latin=eff_latin, max_cjk=eff_cjk)
    is_cjk = bool(style.get("cjk") or _CJK_RE.search(wrapped))
    spacing = 1.62 if is_cjk else 1.35
    min_y = max(0.042, 11.5 / max(fig_h_pt, 100.0))
    min_x = max(0.03, 9.0 / max(fig_w_pt, 100.0))
    footnote_idx = int(getattr(fig, "_svc_footnote_count", 0)) + 1
    setattr(fig, "_svc_footnote_count", footnote_idx)
    artist = fig.text(
        max(float(x), min_x) if ha == "left" else float(x), max(float(y), min_y), wrapped, ha=ha, va=va,
        fontsize=eff_fs, color=color,
        fontfamily=pick_font(wrapped, style), linespacing=spacing,
    )
    artist.set_gid("figure_footnote" if footnote_idx == 1 else f"figure_footnote_{footnote_idx}")
    return artist


def add_sig_bracket(
    ax: Any, x_start: float, x_end: float, y_base: float, p_value: float | str,
    style: dict[str, Any], *, height_frac: float = 0.04,
    text_override: str | None = None, fontsize: float | None = None,
) -> None:
    """Draw a publication significance bracket avoiding existing text labels."""
    from matplotlib.offsetbox import AnnotationBbox

    y_low, y_high = ax.get_ylim()
    span = max(y_high - y_low, 1e-9)
    resolved_base = float(y_base)
    x_min, x_max = min(x_start, x_end) - 0.25, max(x_start, x_end) + 0.25
    if (ax.texts or ax.artists) and ax.figure is not None:
        ax.figure.canvas.draw()
        renderer = ax.figure.canvas.get_renderer()
        inv = ax.transData.inverted()
        objs = [t for t in ax.texts if t.get_transform() == ax.transData] + [
            art for art in ax.artists
            if isinstance(art, AnnotationBbox) and art.xycoords in ("data", ax.transData)
        ]
        for obj in objs:
            b_disp = obj.get_window_extent(renderer=renderer)
            if b_disp.width > 0 and b_disp.height > 0:
                b_data = b_disp.transformed(inv)
                if b_data.x1 >= x_min and b_data.x0 <= x_max:
                    resolved_base = max(resolved_base, b_data.y1 + span * 0.045)

    y_top = resolved_base + span * height_frac
    ax.plot(
        [x_start, x_start, x_end, x_end], [resolved_base, y_top, y_top, resolved_base],
        color="#1E293B", linewidth=0.75, clip_on=False, zorder=5,
    )
    halo_props = {
        "boxstyle": "round,pad=0.12", "facecolor": "#FFFFFF", "edgecolor": "none", "alpha": 0.94,
    }
    draw_rich_text(
        ax, 0.5 * (x_start + x_end), y_top + span * 0.02,
        text_override if text_override is not None else fmt_pvalue(p_value), style,
        fontsize=fontsize or style["font_sizes"]["annotation"], ha="center", va="bottom",
        bbox=halo_props, pad=0.12, zorder=6,
    )
    needed_top = y_top + span * (0.34 if ax.get_legend() is not None else 0.22)
    if needed_top > y_high:
        ax.set_ylim(y_low, needed_top)


def annotate_stacked_above(
    ax: Any, x_vals: list[float], y_vals: list[float], labels: list[str],
    style: dict[str, Any], *, dy_frac: float = 0.025,
    fontsize: float | None = None, halo: bool = True,
) -> list[Any]:
    """Place compact haloed value labels above bars/points and expand headroom."""
    y_low, y_high = ax.get_ylim()
    span = max(y_high - y_low, 1e-9)
    offset, max_y, created = span * dy_frac, y_high, []
    halo_bbox = (
        {"boxstyle": "round,pad=0.14", "facecolor": "#FFFFFF", "edgecolor": "none", "alpha": 0.94}
        if halo else None
    )
    for x_pos, y_pos, text in zip(x_vals, y_vals, labels):
        if text is None or str(text).strip() == "":
            continue
        rendered = fmt_minus(text)
        kwargs: dict[str, Any] = {
            "ha": "center", "va": "bottom", "zorder": 6,
            "fontsize": fontsize or style["font_sizes"]["annotation"],
            "color": "#1E293B", "fontfamily": pick_font(rendered, style),
        }
        if halo_bbox is not None:
            kwargs["bbox"] = halo_bbox
        created.append(ax.text(x_pos, y_pos + offset, rendered, **kwargs))
        max_y = max(max_y, y_pos + offset + span * 0.12)
    if max_y > y_high:
        ax.set_ylim(y_low, max_y)
    return created


def _to_finite_float(raw_value: Any) -> float | None:
    """Parse scalar or EU-decimal string to finite float, returning None if NA."""
    if raw_value is None or isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, (int, float)):
        return float(raw_value) if math.isfinite(float(raw_value)) else None
    text = str(raw_value).strip()
    if text.lower() in _MISSING_STR_TOKENS:
        return None
    cleaned = text.replace("\u2212", "-").replace(" ", "")
    cleaned = cleaned.replace(",", ".") if ("," in cleaned and "." not in cleaned) else cleaned
    try:
        parsed_val = float(cleaned)
        return parsed_val if math.isfinite(parsed_val) else None
    except ValueError:
        return None


def _parse_error_pairs(
    yerr: Any, n_pts: int,
) -> tuple[list[tuple[float | None, float | None]], bool]:
    """Normalize scalar, 1D symmetric, 2xN, or Nx2 error specs into `(lo, hi)` pairs."""
    import numpy as np

    if yerr is None or n_pts <= 0:
        return ([(None, None)] * max(n_pts, 0), False)
    if isinstance(yerr, (int, float)):
        scalar_val = _to_finite_float(yerr)
        return ([(scalar_val, scalar_val)] * n_pts, False)
    raw_seq = list(yerr)
    nested = bool(raw_seq) and all(isinstance(item, (list, tuple, np.ndarray)) for item in raw_seq)
    if nested and len(raw_seq) == 2 and len(raw_seq[0]) == n_pts and len(raw_seq[1]) == n_pts:
        pairs = [
            (_to_finite_float(raw_seq[0][index]), _to_finite_float(raw_seq[1][index]))
            for index in range(n_pts)
        ]
        return (pairs, True)
    if nested and len(raw_seq) == n_pts and all(len(item) == 2 for item in raw_seq):
        return (
            [(_to_finite_float(item[0]), _to_finite_float(item[1])) for item in raw_seq], True
        )
    pairs = []
    for index in range(n_pts):
        item_val = _to_finite_float(raw_seq[index]) if index < len(raw_seq) else None
        pairs.append((item_val, item_val))
    return (pairs, False)


def add_errorbars(
    ax: Any, xs: Any, ys: Any, yerr: Any, *, color: str = "#1E293B",
    lw: float = 0.9, capsize: float = 2.8, zorder: int = 4, orientation: str = "vertical",
) -> Any:
    """Draw scalar, symmetric, or 2xN asymmetric error bars safely."""
    import numpy as np

    x_list, y_list = list(xs), list(ys)
    n_pts = min(len(x_list), len(y_list))
    if yerr is None or n_pts == 0:
        return None
    pairs, is_asym = _parse_error_pairs(yerr, n_pts)
    valid_rows = []
    for index in range(n_pts):
        x_val, y_val = _to_finite_float(x_list[index]), _to_finite_float(y_list[index])
        lo_pos = pairs[index][0] if (pairs[index][0] and pairs[index][0] > 0.0) else 0.0
        hi_pos = pairs[index][1] if (pairs[index][1] and pairs[index][1] > 0.0) else 0.0
        if x_val is not None and y_val is not None and (lo_pos > 0.0 or hi_pos > 0.0):
            valid_rows.append((x_val, y_val, lo_pos, hi_pos))
    if not valid_rows:
        return None
    xs_out, ys_out, los_out, his_out = zip(*valid_rows)
    payload: Any = (
        np.array([los_out, his_out], dtype=float) if is_asym else np.array(his_out, dtype=float)
    )
    err_kw = {"xerr": payload} if orientation == "horizontal" else {"yerr": payload}
    return ax.errorbar(
        list(xs_out), list(ys_out), fmt="none", ecolor=color, elinewidth=lw,
        capsize=capsize, capthick=lw, zorder=zorder, **err_kw,
    )


def _build_mark(
    svg_id: str, panel_id: str, series: str, source_file: str,
    source_col: str, value: float | None, **extras: Any,
) -> dict[str, Any]:
    """Build a canonical `element_mapping.json` mark record preserving zero."""
    record: dict[str, Any] = {
        "svg_id": svg_id, "layer": "data_mark", "panel": panel_id, "series": series,
        "source_file": source_file, "source_col": source_col or series, "value": value,
    }
    for key_name, extra_val in extras.items():
        if extra_val is not None and extra_val != "":
            record[key_name] = extra_val
    return record


def plot_grouped_bars(
    ax: Any, groups: list[str], series_dict: dict[str, list[Any]], style: dict[str, Any], *,
    yerr: Any = None, na_mask: dict[str, list[bool]] | None = None,
    sig_labels: dict[str, list[str]] | None = None,
    show_values: bool = True, halo: bool = True, value_fmt: str = "{:.2f}",
    source_file: str = "", source_sheet: str | None = None, source_rows: Any = None,
    source_col: str = "", panel_id: str = "panel_a", prefix: str = "bar",
    colors: dict[str, str] | None = None, na_label: str = "NA",
    sd_nr_label: str = "SD NR", show_legend: bool | None = None,
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Plot grouped/single bars preserving true `0.0` vs `NA`/`SD NR` with marks."""
    import matplotlib.ticker as mpl_ticker

    series_names = list(series_dict.keys())
    n_groups, n_series = len(groups), max(len(series_names), 1)
    color_map = assign_series_colors(
        series_names, style.get("palette"),
        control_color=style.get("control_color", DEFAULT_CONTROL_COLOR), explicit_colors=colors,
    )
    fmt_spec = normalize_cell_fmt(value_fmt)
    bar_width = (0.74 if n_series > 1 else 0.56) / n_series
    offsets = [(index - 0.5 * (n_series - 1)) * bar_width for index in range(n_series)]

    parsed_series: dict[str, Any] = {}
    tops, bots, peaks = [0.0], [0.0], [0.0, 0.0]
    mid_cut = max(n_groups / 2.0, 1.0)
    for s_idx, s_name in enumerate(series_names):
        raw_vals = list(series_dict.get(s_name) or [])
        if isinstance(na_mask, dict):
            s_mask = list(na_mask.get(s_name) or [])
        elif isinstance(na_mask, (list, tuple)) and s_idx < len(na_mask):
            item_mask = na_mask[s_idx]
            s_mask = list(item_mask) if isinstance(item_mask, (list, tuple)) else (
                list(na_mask) if n_series == 1 else []
            )
        else:
            s_mask = []
        s_err = yerr.get(s_name) if isinstance(yerr, dict) else (yerr if n_series == 1 else None)
        err_pairs, _ = _parse_error_pairs(s_err, n_groups)
        clean_vals = [
            None if (index < len(s_mask) and bool(s_mask[index])) or index >= len(raw_vals)
            else _to_finite_float(raw_vals[index])
            for index in range(n_groups)
        ]
        for index, bar_val in enumerate(clean_vals):
            if bar_val is not None:
                lo_e, hi_e = err_pairs[index]
                top_v = bar_val + (hi_e if (hi_e and hi_e > 0.0) else 0.0)
                bots.append(bar_val - (lo_e if (lo_e and lo_e > 0.0) else 0.0))
                tops.append(top_v)
                side = 0 if index < mid_cut else 1
                peaks[side] = max(peaks[side], top_v)
        parsed_series[s_name] = (clean_vals, err_pairs, s_err)

    y_min_b, y_max_b = min(bots), max(tops)
    data_span = max(y_max_b - y_min_b, 1.0)
    na_y_pos = max(y_min_b, 0.0) + data_span * 0.04
    pill_box = {
        "boxstyle": "round,pad=0.16", "facecolor": "#FFFFFF",
        "edgecolor": "#CBD5E1", "linewidth": 0.6,
    }
    halo_box = (
        {"boxstyle": "round,pad=0.10", "facecolor": "#FFFFFF", "edgecolor": "none", "alpha": 0.94}
        if halo else None
    )
    annot_pt = max(float(style["font_sizes"]["annotation"]) - (0.6 if n_series >= 2 else 0.0), 7.2)

    artists, marks = [], []
    for s_idx, s_name in enumerate(series_names):
        clean_vals, err_pairs, s_err = parsed_series[s_name]
        s_rows = (
            source_rows.get(s_name) if isinstance(source_rows, dict)
            else (source_rows if isinstance(source_rows, (list, tuple)) else None)
        )
        has_any_err = any((lo and lo > 0.0) or (hi and hi > 0.0) for lo, hi in err_pairs)
        err_pts, legend_done = [], False
        for g_idx, g_label in enumerate(groups):
            x_center, gid = float(g_idx) + offsets[s_idx], f"{prefix}_s{s_idx}_g{g_idx}"
            val = clean_vals[g_idx]
            row_ref = s_rows[g_idx] if (s_rows is not None and g_idx < len(s_rows)) else None
            if val is None:
                na_art = ax.text(
                    x_center, na_y_pos, na_label, ha="center", va="bottom", fontsize=annot_pt,
                    color="#475569", fontfamily=pick_font(na_label, style), bbox=pill_box, zorder=6,
                )
                na_art.set_gid(gid)
                artists.append(na_art)
                marks.append(_build_mark(
                    gid, panel_id, s_name, source_file, source_col, None,
                    category=str(g_label), source_sheet=source_sheet, source_row=row_ref,
                ))
                continue
            bar_art = ax.bar(
                [x_center], [val], width=bar_width * 0.90, color=color_map[s_name],
                edgecolor=color_map[s_name] if val == 0.0 else "none",
                linewidth=0.8 if val == 0.0 else 0.0,
                label=s_name if not legend_done else None, zorder=3,
            )[0]
            legend_done = True
            bar_art.set_gid(gid)
            artists.append(bar_art)

            lo_e, hi_e = err_pairs[g_idx]
            lo_pos = lo_e if (lo_e and lo_e > 0.0) else 0.0
            hi_pos = hi_e if (hi_e and hi_e > 0.0) else 0.0
            if lo_pos > 0.0 or hi_pos > 0.0:
                err_pts.append((x_center, val, lo_pos, hi_pos))

            sd_nr = bool(s_err is not None and has_any_err and lo_e is None and hi_e is None)
            sig_seq = sig_labels.get(s_name) if isinstance(sig_labels, dict) else (
                sig_labels if (isinstance(sig_labels, (list, tuple)) and n_series == 1) else None
            )
            sig_txt = str(sig_seq[g_idx]).strip() if (sig_seq and g_idx < len(sig_seq) and sig_seq[g_idx]) else ""
            if show_values or sig_txt or (sd_nr and sd_nr_label):
                lbl_parts = (
                    ([sig_txt] if sig_txt else [])
                    + ([fmt_minus(format(val, fmt_spec))] if show_values else [])
                    + ([sd_nr_label] if (sd_nr and sd_nr_label) else [])
                )
                lbl_str = "\n".join(lbl_parts)
                txt_y = (
                    val + hi_pos + data_span * 0.035 if val >= 0.0
                    else val - lo_pos - data_span * 0.035
                )
                txt_kw: dict[str, Any] = {
                    "ha": "center", "va": "bottom" if val >= 0.0 else "top", "zorder": 6,
                    "fontsize": annot_pt, "color": "#1E293B", "linespacing": 1.18,
                    "fontfamily": pick_font(lbl_str, style),
                }
                if halo_box is not None:
                    txt_kw["bbox"] = halo_box
                artists.append(ax.text(x_center, txt_y, lbl_str, **txt_kw))

            marks.append(_build_mark(
                gid, panel_id, s_name, source_file, source_col, float(val),
                category=str(g_label), source_sheet=source_sheet, source_row=row_ref,
                sd=float(hi_e) if hi_e is not None else None,
            ))
        if err_pts:
            ex_vals, ey_vals, el_vals, eh_vals = zip(*err_pts)
            eb_art = add_errorbars(ax, ex_vals, ey_vals, [el_vals, eh_vals], zorder=4)
            if eb_art is not None:
                artists.append(eb_art)

    need_leg = (n_series > 1) if show_legend is None else bool(show_legend)
    ax.set_xlim(-0.55, max(n_groups - 0.45, 0.45))
    top_pad = data_span * (0.30 if need_leg else (0.24 if show_values else 0.14))
    ax.set_ylim(y_min_b - (data_span * 0.16 if y_min_b < 0.0 else 0.0), y_max_b + top_pad)
    ax.yaxis.set_major_locator(mpl_ticker.MaxNLocator(nbins=5))
    fit_category_ticks(ax, groups, style)
    if need_leg and series_names:
        ax.legend(
            frameon=False, fontsize=style["font_sizes"]["tick"],
            loc="upper left" if peaks[0] <= peaks[1] else "upper right",
            ncol=1 if n_series <= 3 else 2,
        )
    return (artists, marks)


def _fmt_log10_tick(val: float, _pos: Any = None) -> str:
    """Format power-of-10 ticks as clean Unicode `10⁻¹, 10⁰, 10¹` (no mathtext)."""
    if val <= 0.0 or not math.isfinite(val):
        return ""
    exp_val = math.log10(val)
    rounded = round(exp_val)
    if abs(exp_val - rounded) > 1e-6:
        return ""
    sup_map = str.maketrans("-0123456789", "\u207b\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079")
    return "10" + str(int(rounded)).translate(sup_map)


def plot_lines_ci(
    ax: Any, x_vals: list[Any], series_dict: dict[str, list[Any]], style: dict[str, Any], *,
    yerr: Any = None, ci_bounds: dict[str, tuple[list[Any], list[Any]]] | None = None,
    yscale: str = "linear", x_labels: list[str] | None = None,
    na_label: str = "NA", show_legend: bool = True,
    source_file: str = "", source_sheet: str | None = None,
    source_rows: Any = None, source_col: str = "", aggregation: str = "",
    panel_id: str = "panel_a", prefix: str = "pt",
    colors: dict[str, str] | None = None, markers: list[str] | None = None,
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Plot linear or log10 multi-series lines with sym/asym CI, NA gaps, and marks."""
    import matplotlib.ticker as mpl_ticker
    import numpy as np

    series_names = list(series_dict.keys())
    n_pts = len(x_vals)
    use_cat = x_labels is not None or any(isinstance(item, str) for item in x_vals)
    x_coords = [float(idx) for idx in range(n_pts)] if use_cat else [float(item) for item in x_vals]
    tick_lbls = [str(item) for item in (x_labels if x_labels is not None else x_vals)]
    color_map = assign_series_colors(
        series_names, style.get("palette"),
        control_color=style.get("control_color", DEFAULT_CONTROL_COLOR), explicit_colors=colors,
    )
    marker_pool = list(markers or ["o", "s", "^", "D", "v", "P"])
    artists, marks = [], []
    is_log = str(yscale or "linear").strip().lower() == "log"

    for s_idx, s_name in enumerate(series_names):
        raw_ys = list(series_dict.get(s_name) or [])
        s_color, s_mark = color_map[s_name], marker_pool[s_idx % len(marker_pool)]
        s_rows = source_rows.get(s_name) if isinstance(source_rows, dict) else source_rows
        s_ci = ci_bounds.get(s_name) if isinstance(ci_bounds, dict) else None
        s_err = yerr.get(s_name) if isinstance(yerr, dict) else (yerr if len(series_names) == 1 else None)
        err_pairs, _ = _parse_error_pairs(s_err, n_pts)

        y_arr = np.full(n_pts, np.nan, dtype=float)
        err_pts, valid_idx, na_idx = [], [], []
        for x_idx in range(n_pts):
            val = _to_finite_float(raw_ys[x_idx] if x_idx < len(raw_ys) else None)
            if val is None or (is_log and val <= 0.0):
                na_idx.append(x_idx)
                continue
            y_arr[x_idx] = val
            valid_idx.append(x_idx)
            lo_b, hi_b, sd_v = None, None, None
            if s_ci and len(s_ci) == 2 and x_idx < len(s_ci[0]) and x_idx < len(s_ci[1]):
                lo_b, hi_b = _to_finite_float(s_ci[0][x_idx]), _to_finite_float(s_ci[1][x_idx])
                if lo_b is not None and hi_b is not None and hi_b >= lo_b:
                    err_pts.append((x_coords[x_idx], val, max(val - lo_b, 0.0), max(hi_b - val, 0.0)))
            else:
                lo_e, hi_e = err_pairs[x_idx]
                if (lo_e and lo_e > 0.0) or (hi_e and hi_e > 0.0):
                    sd_v = float(hi_e or lo_e or 0.0)
                    err_pts.append((x_coords[x_idx], val, float(lo_e or 0.0), float(hi_e or 0.0)))
            gid = f"{prefix}_s{s_idx}_x{x_idx}"
            pt_art = ax.plot(
                [x_coords[x_idx]], [val], linestyle="none", marker=s_mark, markersize=4.6,
                color=s_color, markeredgecolor="#FFFFFF", markeredgewidth=0.6, zorder=5,
            )[0]
            pt_art.set_gid(gid)
            artists.append(pt_art)
            row_ref = s_rows[x_idx] if (s_rows is not None and x_idx < len(s_rows)) else None
            extra_kw: dict[str, Any] = {
                "kind": "point", "source_sheet": source_sheet, "x": x_coords[x_idx], "y": val,
                "sd": sd_v, "ci_low": lo_b, "ci_high": hi_b, "aggregation": aggregation or None,
            }
            if isinstance(row_ref, (list, tuple)):
                extra_kw["source_rows"] = list(row_ref)
            elif row_ref is not None:
                extra_kw["source_row"] = row_ref
            marks.append(_build_mark(
                gid, panel_id, s_name, source_file, source_col or s_name, val, **extra_kw,
            ))

        line_art = ax.plot(
            x_coords, y_arr, color=s_color, linewidth=1.45, marker=s_mark, markersize=4.2,
            markeredgecolor="#FFFFFF", markeredgewidth=0.5, label=s_name, zorder=3,
        )[0]
        artists.append(line_art)
        if err_pts:
            ex_v, ey_v, el_v, eh_v = zip(*err_pts)
            eb_art = add_errorbars(ax, ex_v, ey_v, [el_v, eh_v], color=s_color, zorder=4)
            if eb_art is not None:
                artists.append(eb_art)
        for miss_idx in na_idx:
            gid = f"{prefix}_s{s_idx}_x{miss_idx}"
            anchor_y = y_arr[valid_idx[-1]] if valid_idx else 1.0
            if na_label:
                na_art = ax.text(
                    x_coords[miss_idx], anchor_y, na_label, ha="center", va="center",
                    fontsize=max(float(style["font_sizes"]["annotation"]) - 0.5, 7.2),
                    color=s_color, fontfamily=pick_font(na_label, style), zorder=6,
                    bbox={"boxstyle": "round,pad=0.12", "facecolor": "#FFFFFF", "edgecolor": "none", "alpha": 0.9},
                )
                na_art.set_gid(gid)
                artists.append(na_art)
            row_ref = s_rows[miss_idx] if (s_rows is not None and miss_idx < len(s_rows)) else None
            marks.append(_build_mark(
                gid, panel_id, s_name, source_file, source_col or s_name, None,
                kind="point", source_sheet=source_sheet, is_na=True,
                source_row=row_ref if isinstance(row_ref, int) else None,
                source_rows=list(row_ref) if isinstance(row_ref, (list, tuple)) else None,
            ))

    if is_log:
        ax.set_yscale("log")
        ax.yaxis.set_major_locator(mpl_ticker.LogLocator(base=10.0, numticks=8))
        ax.yaxis.set_major_formatter(mpl_ticker.FuncFormatter(_fmt_log10_tick))
        ax.yaxis.set_minor_locator(mpl_ticker.LogLocator(base=10.0, subs=tuple(range(2, 10)), numticks=12))
        ax.yaxis.set_minor_formatter(mpl_ticker.NullFormatter())
    else:
        ax.yaxis.set_major_locator(mpl_ticker.MaxNLocator(nbins=5))
    if use_cat:
        ax.set_xlim(-0.45, max(n_pts - 0.55, 0.55))
        ax.set_xticks(x_coords, labels=tick_lbls)
        fit_category_ticks(ax, tick_lbls, style)
    if show_legend and series_names:
        ax.legend(frameon=False, fontsize=style["font_sizes"]["tick"], loc="best")
    return (artists, marks)


def add_clean_colorbar(
    fig: Any, mappable: Any, ax: Any, style: dict[str, Any], *,
    label: str = "", pad: float = 0.03, fraction: float = 0.06,
) -> Any:
    """Attach a crisp vector-mode colorbar with typographic minus and font routing."""
    import matplotlib.ticker as mpl_ticker

    prev = getattr(ax, "_svc_colorbar", None)
    if prev is not None:
        if label:
            prev.set_label(
                label, fontsize=style["font_sizes"]["axis"], color="#1E293B",
                fontfamily=pick_font(label, style), labelpad=7.5,
            )
        return prev
    cbar = fig.colorbar(mappable, ax=ax, pad=pad, fraction=fraction, shrink=0.86)
    setattr(ax, "_svc_colorbar", cbar)
    cbar.ax.set_gid("colorbar")
    if hasattr(cbar, "solids") and cbar.solids is not None:
        cbar.solids.set_rasterized(False)
    for coll in cbar.ax.collections:
        coll.set_rasterized(False)
    cbar.outline.set(linewidth=0.6, edgecolor="#334155")

    def _fmt_tick(val: float, _pos: Any = None) -> str:
        if not math.isfinite(val):
            return ""
        rounded = round(float(val), 10)
        return "0" if abs(rounded) < 1e-12 else fmt_minus(f"{rounded:.4g}")

    cbar.ax.yaxis.set_major_locator(mpl_ticker.MaxNLocator(nbins=5))
    cbar.formatter = mpl_ticker.FuncFormatter(_fmt_tick)
    cbar.update_ticks()
    cbar.ax.tick_params(labelsize=style["font_sizes"]["tick"], width=0.55, pad=2.0)
    if label:
        cbar.set_label(
            label, fontsize=style["font_sizes"]["axis"], color="#1E293B",
            fontfamily=pick_font(label, style), labelpad=6.5,
        )
    return cbar


def plot_heatmap(
    ax: Any, matrix: Any, row_labels: list[str], col_labels: list[str], style: dict[str, Any], *,
    cmap: str = "RdBu_r", vmin: float | None = None, vmax: float | None = None,
    vcenter: float | None = None, na_mask: Any = None, absent_mask: Any = None,
    na_text: str = "NA", cbar_label: str = "", cell_fmt: str = "{:.2f}",
    source_file: str = "", source_sheet: str | None = None,
    source_rows: list[int | None] | None = None, panel_id: str = "panel_a",
    prefix: str = "hm", show_values: bool = True, add_colorbar: bool = True,
) -> tuple[Any, list[dict[str, Any]]]:
    """Plot unrasterized heatmap distinguishing `0.0`, hatched `NA`, and `absent`."""
    import matplotlib.colors as mcolors
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt
    import numpy as np

    n_rows, n_cols = len(row_labels), len(col_labels)
    data = np.full((n_rows, n_cols), np.nan, dtype=float)
    na_flags = np.zeros((n_rows, n_cols), dtype=bool)
    abs_flags = np.zeros((n_rows, n_cols), dtype=bool)
    for r_idx in range(n_rows):
        row_seq = matrix[r_idx] if r_idx < len(matrix) else []
        for c_idx in range(n_cols):
            if absent_mask is not None and bool(absent_mask[r_idx][c_idx]):
                abs_flags[r_idx, c_idx] = True
            elif na_mask is not None and bool(na_mask[r_idx][c_idx]):
                na_flags[r_idx, c_idx] = True
            else:
                parsed = _to_finite_float(row_seq[c_idx] if c_idx < len(row_seq) else None)
                if parsed is None:
                    na_flags[r_idx, c_idx] = True
                else:
                    data[r_idx, c_idx] = parsed

    combined_mask = na_flags | abs_flags | ~np.isfinite(data)
    valid_vals = data[~combined_mask]
    lo_val = float(vmin if vmin is not None else (np.min(valid_vals) if valid_vals.size else -1.0))
    hi_val = float(vmax if vmax is not None else (np.max(valid_vals) if valid_vals.size else 1.0))
    if lo_val >= hi_val:
        lo_val, hi_val = lo_val - 0.5, hi_val + 0.5
    if vcenter is not None:
        center = float(vcenter)
        lo_val = center - max(abs(hi_val - center), 1e-6) if lo_val >= center else lo_val
        hi_val = center + max(abs(center - lo_val), 1e-6) if hi_val <= center else hi_val
        norm: Any = mcolors.TwoSlopeNorm(vmin=lo_val, vcenter=center, vmax=hi_val)
    else:
        norm = mcolors.Normalize(vmin=lo_val, vmax=hi_val)

    cmap_obj = plt.get_cmap(cmap)
    mappable = ax.pcolormesh(
        np.ma.masked_where(combined_mask, data), cmap=cmap_obj, norm=norm,
        edgecolors="#FFFFFF", linewidth=0.5, rasterized=False, zorder=1,
    )
    fmt_spec = normalize_cell_fmt(cell_fmt)
    annot_pt = max(float(style["font_sizes"]["annotation"]) - (0.3 if n_cols >= 6 else 0.0), 7.2)
    na_pill = {
        "boxstyle": "round,pad=0.14", "facecolor": "#FFFFFF",
        "edgecolor": "#CBD5E1", "linewidth": 0.5,
    }
    marks: list[dict[str, Any]] = []
    for r_idx in range(n_rows):
        row_ref = source_rows[r_idx] if (source_rows and r_idx < len(source_rows)) else None
        for c_idx in range(n_cols):
            gid = f"{prefix}_r{r_idx}_c{c_idx}"
            col_lbl, row_lbl = str(col_labels[c_idx]), str(row_labels[r_idx])
            cell_status, cell_val = None, None
            if abs_flags[r_idx, c_idx]:
                rect_kw: dict[str, Any] = {
                    "facecolor": "#F8FAFC", "edgecolor": "#CBD5E1",
                    "linestyle": ":", "linewidth": 0.8, "zorder": 3,
                }
                cell_status = "absent"
            elif na_flags[r_idx, c_idx]:
                rect_kw = {
                    "facecolor": "#E5E7EB", "edgecolor": "#94A3B8",
                    "hatch": "///", "linewidth": 0.55, "zorder": 3,
                }
                cell_status = "NA"
            else:
                cell_val = float(data[r_idx, c_idx])
                rect_kw = {
                    "facecolor": mcolors.to_hex(cmap_obj(norm(cell_val))),
                    "edgecolor": "#FFFFFF", "linewidth": 0.6, "zorder": 2,
                }
            patch = mpatches.Rectangle((c_idx, r_idx), 1.0, 1.0, **rect_kw)
            patch.set_gid(gid)
            ax.add_patch(patch)
            if cell_status == "NA" and na_text:
                ax.text(
                    c_idx + 0.5, r_idx + 0.5, na_text, ha="center", va="center", zorder=5,
                    fontsize=annot_pt, color="#475569",
                    fontfamily=pick_font(na_text, style), bbox=na_pill,
                )
            elif cell_val is not None and show_values:
                cell_str = fmt_minus(format(cell_val, fmt_spec))
                ax.text(
                    c_idx + 0.5, r_idx + 0.5, cell_str, ha="center", va="center", zorder=4,
                    fontsize=annot_pt, color=wcag_text_color(rect_kw["facecolor"]),
                    fontfamily=pick_font(cell_str, style),
                )
            marks.append(_build_mark(
                gid, panel_id, col_lbl, source_file, col_lbl, cell_val,
                kind="heatmap_cell", category=row_lbl, source_sheet=source_sheet,
                source_row=row_ref, status=cell_status,
            ))

    ax.grid(False)
    ax.set_xlim(0.0, float(n_cols))
    ax.set_ylim(float(n_rows), 0.0)
    ax.set_xticks([idx + 0.5 for idx in range(n_cols)], labels=col_labels)
    ax.set_yticks([idx + 0.5 for idx in range(n_rows)], labels=row_labels)
    tick_pt = float(style["font_sizes"]["tick"])
    rotate_cols = 30.0 if (
        max((len(str(lbl)) for lbl in col_labels), default=0) >= 10 and n_cols >= 4
    ) else 0.0
    for tick_lbl, raw_col in zip(ax.get_xticklabels(), col_labels):
        tick_lbl.set(fontsize=tick_pt, fontfamily=pick_font(raw_col, style))
        if rotate_cols:
            tick_lbl.set(rotation=rotate_cols, ha="right", rotation_mode="anchor")
    for tick_lbl, raw_row in zip(ax.get_yticklabels(), row_labels):
        tick_lbl.set(fontsize=tick_pt, fontfamily=pick_font(raw_row, style))
    if add_colorbar and ax.figure is not None:
        add_clean_colorbar(ax.figure, mappable, ax, style, label=cbar_label)
    return (mappable, marks)


def _reg_inc_beta(alpha_param: float, beta_param: float, x_val: float) -> float:
    """Compute regularized incomplete beta `I_x(a, b)` via Lentz continued fraction."""
    if x_val <= 0.0 or x_val >= 1.0:
        return 0.0 if x_val <= 0.0 else 1.0
    flip = x_val >= (alpha_param + 1.0) / (alpha_param + beta_param + 2.0)
    a_val, b_val, x_eff = (
        (beta_param, alpha_param, 1.0 - x_val) if flip else (alpha_param, beta_param, x_val)
    )
    tiny, qab, qap, qam = 1e-30, a_val + b_val, a_val + 1.0, a_val - 1.0
    c_term, d_term = 1.0, 1.0 - qab * x_eff / qap
    d_term = 1.0 / (tiny if abs(d_term) < tiny else d_term)
    h_val = d_term
    for step in range(1, 200):
        step_f, two_m = float(step), 2.0 * float(step)
        num_even = step_f * (b_val - step_f) * x_eff / ((qam + two_m) * (a_val + two_m))
        num_odd = -(a_val + step_f) * (qab + step_f) * x_eff / ((a_val + two_m) * (qap + two_m))
        for num in (num_even, num_odd):
            d_term = 1.0 / (tiny if abs(1.0 + num * d_term) < tiny else 1.0 + num * d_term)
            c_term = tiny if abs(1.0 + num / c_term) < tiny else 1.0 + num / c_term
            delta = d_term * c_term
            h_val *= delta
        if abs(delta - 1.0) < 3e-12:
            break
    front = math.exp(
        math.lgamma(qab) - math.lgamma(a_val) - math.lgamma(b_val)
        + a_val * math.log(x_eff) + b_val * math.log(1.0 - x_eff)
    )
    res = front * h_val / a_val
    return 1.0 - res if flip else res


def _student_t_stats(t_stat: float, df_val: int) -> tuple[float, float]:
    """Return `(two_tailed_p, crit_95)` using scipy when installed else pure Python."""
    abs_t = abs(float(t_stat))
    if df_val <= 0 or not math.isfinite(abs_t):
        return (float("nan"), 1.959964)
    try:
        from scipy import stats as scipy_stats

        p_scipy = float(2.0 * scipy_stats.t.sf(abs_t, df_val))
        return (p_scipy, float(scipy_stats.t.ppf(0.975, df_val)))
    except Exception:
        pass
    if df_val > 500:
        return (float(math.erfc(abs_t / math.sqrt(2.0))), 1.959964)
    p_val = min(1.0, max(0.0, _reg_inc_beta(0.5 * df_val, 0.5, df_val / (df_val + abs_t * abs_t))))
    low_t, high_t = 1.9, (15.0 if df_val >= 2 else 65.0)
    for _ in range(48):
        mid_t = 0.5 * (low_t + high_t)
        if _reg_inc_beta(0.5 * df_val, 0.5, df_val / (df_val + mid_t * mid_t)) > 0.05:
            low_t = mid_t
        else:
            high_t = mid_t
    return (p_val, 0.5 * (low_t + high_t))


def plot_scatter_ols(
    ax: Any, x_vals: Any, y_vals: Any, style: dict[str, Any], *,
    fit_line: bool = True, ci95: bool = True, annotate_stats: bool = True, color: str | None = None,
    label: str | None = None, source_file: str = "", source_sheet: str | None = None,
    source_rows: list[int | None] | None = None, x_col: str = "", y_col: str = "",
    panel_id: str = "panel_a", prefix: str = "pt", marker: str = "o", markersize: float = 28.0,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Plot scatter points, pure-NumPy OLS fit, 95% CI band, and haloed stats box."""
    import numpy as np

    pt_color = str(color or (style.get("palette") or DEFAULT_PALETTE)[0])
    valid_pts: list[tuple[int, float, float, int | None]] = []
    for index, (raw_x, raw_y) in enumerate(zip(x_vals, y_vals)):
        x_val, y_val = _to_finite_float(raw_x), _to_finite_float(raw_y)
        if x_val is not None and y_val is not None:
            row_ref = source_rows[index] if (source_rows and index < len(source_rows)) else None
            valid_pts.append((index, x_val, y_val, row_ref))

    n_valid = len(valid_pts)
    xs_arr = np.array([item[1] for item in valid_pts], dtype=float)
    ys_arr = np.array([item[2] for item in valid_pts], dtype=float)
    series_lbl = label or y_col or "scatter"
    marks: list[dict[str, Any]] = []

    if n_valid <= 120:
        ms_pt = max(3.6, math.sqrt(float(markersize)))
        for seq_idx, (orig_idx, x_val, y_val, row_ref) in enumerate(valid_pts):
            svg_id = f"{prefix}_{orig_idx}"
            pt_art = ax.plot(
                [x_val], [y_val], linestyle="none", marker=marker, markersize=ms_pt,
                color=pt_color, markeredgecolor="#FFFFFF", markeredgewidth=0.55,
                label=label if (seq_idx == 0 and label) else None, zorder=4,
            )[0]
            pt_art.set_gid(svg_id)
            marks.append(_build_mark(
                svg_id, panel_id, series_lbl, source_file, y_col or series_lbl, float(y_val),
                source_sheet=source_sheet, source_row=row_ref, x=float(x_val), y=float(y_val),
            ))
    elif n_valid > 0:
        coll = ax.scatter(
            xs_arr, ys_arr, s=float(markersize), color=pt_color,
            edgecolors="#FFFFFF", linewidths=0.45, marker=marker, label=label, zorder=4,
        )
        coll.set_gid(f"{prefix}_collection")
        marks.append(_build_mark(
            f"{prefix}_collection", panel_id, series_lbl, source_file, y_col or series_lbl,
            float(np.mean(ys_arr)), source_sheet=source_sheet,
            source_rows=[item[3] for item in valid_pts if item[3] is not None],
        ))

    stats_dict: dict[str, Any] = {
        "slope": float("nan"), "intercept": float("nan"), "r": float("nan"),
        "r_squared": float("nan"), "p_value": float("nan"), "n": n_valid, "corner": "upper_left",
    }
    if n_valid >= 2:
        x_mean, y_mean = float(np.mean(xs_arr)), float(np.mean(ys_arr))
        dx_arr, dy_arr = xs_arr - x_mean, ys_arr - y_mean
        s_xx, s_yy = float(np.sum(dx_arr * dx_arr)), float(np.sum(dy_arr * dy_arr))
        s_xy = float(np.sum(dx_arr * dy_arr))
        if s_xx > 0.0:
            slope, intercept = s_xy / s_xx, y_mean - (s_xy / s_xx) * x_mean
            r_val = max(-1.0, min(1.0, s_xy / math.sqrt(s_xx * s_yy))) if s_yy > 0.0 else 0.0
            r_sq, df_val = r_val * r_val, n_valid - 2
            t_stat = r_val * math.sqrt(df_val / max(1.0 - r_sq, 1e-300)) if df_val >= 1 else 0.0
            p_val, t_crit = (
                _student_t_stats(t_stat, df_val) if df_val >= 1 else (float("nan"), 1.96)
            )
            stats_dict.update({
                "slope": slope, "intercept": intercept, "r": r_val,
                "r_squared": r_sq, "p_value": p_val,
            })
            x_grid = np.linspace(float(np.min(xs_arr)), float(np.max(xs_arr)), 80)
            y_hat = intercept + slope * x_grid
            if fit_line:
                line_art = ax.plot(x_grid, y_hat, color=pt_color, linewidth=1.4, zorder=3)[0]
                line_art.set_gid(f"{prefix}_ols_line")

            if fit_line and ci95 and df_val >= 1:
                resid = ys_arr - (intercept + slope * xs_arr)
                s_err = math.sqrt(float(np.sum(resid * resid)) / float(df_val))
                se_fit = s_err * np.sqrt(1.0 / n_valid + ((x_grid - x_mean) ** 2) / s_xx)
                ax.fill_between(
                    x_grid, y_hat - t_crit * se_fit, y_hat + t_crit * se_fit,
                    color=pt_color, alpha=0.16, edgecolor="none", zorder=2,
                )

            if annotate_stats:
                x_lo, x_hi = ax.get_xlim()
                y_lo, y_hi = ax.get_ylim()
                x_span, y_span = max(x_hi - x_lo, 1e-9), max(y_hi - y_lo, 1e-9)
                nx_p, ny_p = (xs_arr - x_lo) / x_span, (ys_arr - y_lo) / y_span
                nx_l, ny_l = (x_grid - x_lo) / x_span, (y_hat - y_lo) / y_span
                corners = (
                    ("upper_left", 0.04, 0.96, "left", "top", 0.0, 0.44, 0.66, 1.0),
                    ("lower_right", 0.96, 0.04, "right", "bottom", 0.56, 1.0, 0.0, 0.34),
                    ("upper_right", 0.96, 0.96, "right", "top", 0.56, 1.0, 0.66, 1.0),
                    ("lower_left", 0.04, 0.04, "left", "bottom", 0.0, 0.44, 0.0, 0.34),
                )
                has_leg = ax.get_legend() is not None
                best_corner = min(
                    corners,
                    key=lambda corner: (
                        int(np.sum(
                            (nx_p >= corner[5]) & (nx_p <= corner[6])
                            & (ny_p >= corner[7]) & (ny_p <= corner[8])
                        )) * 3.0
                        + int(np.sum(
                            (nx_l >= corner[5]) & (nx_l <= corner[6])
                            & (ny_l >= corner[7]) & (ny_l <= corner[8])
                        )) * 0.15
                        + (6.0 if (has_leg and corner[0] == "upper_right") else 0.0)
                    ),
                )
                cname, cx_pos, cy_pos, c_ha, c_va = best_corner[:5]
                stats_dict["corner"] = cname
                markup = (
                    f"*r* = {fmt_minus(f'{r_val:.2f}')}, *R*^{{2}} = {r_sq:.2f}\n"
                    f"{fmt_pvalue(p_val)} (*n* = {n_valid})"
                )
                draw_rich_text(
                    ax, cx_pos, cy_pos, markup, style,
                    fontsize=max(float(style["font_sizes"]["annotation"]), 7.2),
                    color="#111827", ha=c_ha, va=c_va, coords=ax.transAxes,
                    bbox={
                        "boxstyle": "round,pad=0.20", "facecolor": "#FFFFFF",
                        "edgecolor": "#CBD5E1", "linewidth": 0.6, "alpha": 0.94,
                    },
                    pad=0.20, zorder=7,
                )
    return (stats_dict, marks)


def summarize_nested_samples(
    rows: list[dict[str, Any]], group_col: str, sample_col: str, value_col: str, *,
    error: str = "sem",
) -> dict[str, dict[str, Any]]:
    """Aggregate nested replicates by sample mean first to prevent pseudoreplication."""
    grouped: dict[str, dict[str, list[tuple[float, int]]]] = {}
    for row_idx, record in enumerate(rows):
        if not isinstance(record, dict):
            continue
        group_name = str(record.get(group_col) or "").strip()
        sample_id = str(record.get(sample_col) or "").strip()
        val = _to_finite_float(record.get(value_col))
        if group_name and sample_id and val is not None:
            row_num = int(record.get("source_row") or record.get("_row") or (row_idx + 2))
            grouped.setdefault(group_name, {}).setdefault(sample_id, []).append((val, row_num))

    use_sem = str(error or "sem").strip().lower() == "sem"
    summary: dict[str, dict[str, Any]] = {}
    for group_name, sample_map in grouped.items():
        sample_means = {
            sid: sum(pair[0] for pair in obs) / float(len(obs)) for sid, obs in sample_map.items()
        }
        means_list = list(sample_means.values())
        n_samples = len(means_list)
        group_mean = (sum(means_list) / float(n_samples)) if n_samples else None
        group_err: float | None = None
        if n_samples >= 2 and group_mean is not None:
            sd_val = math.sqrt(
                sum((val - group_mean) ** 2 for val in means_list) / float(n_samples - 1)
            )
            group_err = sd_val / math.sqrt(float(n_samples)) if use_sem else sd_val
        summary[group_name] = {
            "mean": group_mean, "err": group_err, "n_samples": n_samples,
            "sample_means": sample_means,
            "sample_rows": sorted({pair[1] for obs in sample_map.values() for pair in obs}),
        }
    return summary


def _has_nonzero_rotation(transform_str: str | None) -> bool:
    """Return True iff SVG transform has a rotation angle with `|deg| > 1e-6`."""
    return bool(transform_str) and any(
        abs(float(angle)) > 1e-6 for angle in _ROTATE_ANGLE_RE.findall(transform_str)
    )


def _parse_style_dict(style_str: str | None) -> dict[str, str]:
    """Parse an inline CSS `key: value; ...` string into an ordered dict."""
    parsed: dict[str, str] = {}
    for decl in str(style_str or "").split(";"):
        if ":" in decl:
            key, val = decl.split(":", 1)
            if key.strip() and val.strip():
                parsed[key.strip().lower()] = val.strip()
    return parsed


def _merge_rich_text_groups(root: Any, rich_meta: dict[str, Any] | None = None) -> int:
    """Merge `AnnotationBbox` `rich_text_*` groups into editable `<text><tspan>`."""
    from lxml import etree

    svg_ns, xml_space = f"{{{SVG_NS}}}", f"{{{XML_NS}}}space"
    zero_rot_re = re.compile(r"rotate\(\s*-?0(?:\.0+)?(?:\s+[-+0-9.eE]+){0,2}\s*\)")
    meta_map, merged = rich_meta or {}, 0
    style_keys = ("font", "font-family", "font-size", "font-style", "font-weight", "fill")

    def _fmt_css(style_map: dict[str, str]) -> str:
        return "; ".join(f"{prop}: {value}" for prop, value in style_map.items() if value)

    def _node_xy(text_el: Any) -> tuple[float, float]:
        x_val = float(text_el.get("x").split()[0]) if (text_el.get("x") or "").strip() else None
        y_val = float(text_el.get("y").split()[0]) if (text_el.get("y") or "").strip() else None
        if x_val is None or y_val is None:
            trans_m = _TRANSLATE_XY_RE.search(text_el.get("transform") or "")
            if trans_m:
                x_val = float(trans_m.group(1)) if x_val is None else x_val
                y_val = float(trans_m.group(2) or "0") if y_val is None else y_val
        return (x_val or 0.0, y_val or 0.0)

    for group in root.xpath(".//*[local-name()='g' and starts-with(@id, 'rich_text_')]"):
        group_id = group.get("id") or ""
        text_nodes = [
            node for node in group.xpath(".//*[local-name()='text']") if isinstance(node.tag, str)
        ]
        if not text_nodes:
            continue
        is_horiz = not any(_has_nonzero_rotation(node.get("transform")) for node in text_nodes)
        rot_hits = [_ROTATE_ANGLE_RE.findall(node.get("transform") or "") for node in text_nodes]
        angles = [float(hit[-1]) if hit else 0.0 for hit in rot_hits]
        rot90 = (not is_horiz) and all(abs((ang % 360.0) - 270.0) < 1e-3 for ang in angles)
        rot270 = (not is_horiz and not rot90) and all(
            abs((ang % 360.0) - 90.0) < 1e-3 for ang in angles
        )
        if not (is_horiz or rot90 or rot270):
            group.set("data-layer", "annotation")
            continue

        g_meta = meta_map.get(group_id)
        run_lookup = {
            str(item["run_gid"]): item
            for row in (g_meta.get("lines") if isinstance(g_meta, dict) else []) or []
            for item in row
        }
        lines_grouped: list[list[tuple[Any, float]]] = []
        if run_lookup:
            by_line: dict[int, list[tuple[int, Any, float]]] = {}
            extra_nodes: list[Any] = []
            for text_el in text_nodes:
                parent_el = text_el.getparent()
                info = run_lookup.get((parent_el.get("id") or "") if parent_el is not None else "")
                if info is not None:
                    by_line.setdefault(int(info["line_idx"]), []).append(
                        (int(info["seg_idx"]), text_el, float(info.get("dy_pt", 0.0)))
                    )
                else:
                    extra_nodes.append(text_el)
            lines_grouped = [
                [(item[1], item[2]) for item in sorted(by_line[l_idx], key=lambda item: item[0])]
                for l_idx in sorted(by_line)
            ] + ([[(text_el, 0.0) for text_el in extra_nodes]] if extra_nodes else [])
        else:
            is_vert = rot90 or rot270
            ordered = (
                sorted(
                    text_nodes,
                    key=lambda node: (-_node_xy(node)[1] if rot90 else _node_xy(node)[1]),
                )
                if is_vert else text_nodes
            )
            buckets: list[tuple[float, list[tuple[Any, float]]]] = []
            for text_el in ordered:
                coord = _node_xy(text_el)[0 if is_vert else 1]
                if buckets and abs(coord - buckets[-1][0]) <= 1.5:
                    buckets[-1][1].append((text_el, 0.0))
                else:
                    buckets.append((coord, [(text_el, 0.0)]))
            lines_grouped = [bucket[1] for bucket in buckets]

        built_texts: list[Any] = []
        for row_items in lines_grouped:
            if not row_items:
                continue
            first_node, first_dy = row_items[0]
            ref_node = next((node for node, dy_v in row_items if abs(dy_v) < 1e-6), first_node)
            base_style = _parse_style_dict(ref_node.get("style"))
            base_style.pop("font-style", None)
            base_style.pop("font-weight", None)
            use_center = is_horiz and isinstance(g_meta, dict) and g_meta.get("ha") == "center" and g_meta.get("anchor_x_pt") is not None
            base_style["text-anchor"] = "middle" if use_center else "start"
            new_text = etree.Element(f"{svg_ns}text", {xml_space: "preserve", "style": _fmt_css(base_style)})
            if use_center:
                new_text.set("x", f"{float(g_meta['anchor_x_pt']):.6f}".rstrip("0").rstrip("."))
            elif first_node.get("x") is not None:
                new_text.set("x", first_node.get("x"))
            if first_node.get("y") is not None:
                adj_y = float(first_node.get("y")) - (first_dy if is_horiz else 0.0)
                new_text.set("y", f"{adj_y:.6f}".rstrip("0").rstrip("."))
            cleaned_tf = zero_rot_re.sub("", (first_node.get("transform") or "")).strip()
            if cleaned_tf:
                if (rot90 or rot270) and abs(first_dy) > 1e-6:
                    trans_m = _TRANSLATE_XY_RE.search(cleaned_tf)
                    if trans_m:
                        tx_adj = float(trans_m.group(1)) + (-first_dy if rot90 else first_dy)
                        cleaned_tf = _TRANSLATE_XY_RE.sub(f"translate({tx_adj:.6f} {float(trans_m.group(2) or '0'):.6f})", cleaned_tf, count=1)
                new_text.set("transform", cleaned_tf)
            current_dy = 0.0
            for text_el, target_dy in row_items:
                run_text = "".join(text_el.itertext())
                if not run_text:
                    continue
                span = etree.SubElement(new_text, f"{svg_ns}tspan", {xml_space: "preserve"})
                run_style = _parse_style_dict(text_el.get("style"))
                span_style = {prop: run_style[prop] for prop in style_keys if prop in run_style}
                span_style.setdefault("font-style", "normal")
                span.set("style", _fmt_css(span_style))
                if abs(target_dy - current_dy) > 1e-3:
                    span.set("dy", f"{target_dy - current_dy:.2f}")
                current_dy = target_dy
                span.text = run_text
            if len(new_text):
                built_texts.append(new_text)
        if not built_texts:
            continue
        for child in list(group):
            if isinstance(child.tag, str) and (child.tag.endswith("}text") or child.tag == "text" or bool(child.xpath(".//*[local-name()='text']"))):
                group.remove(child)
        for new_text in built_texts:
            group.append(new_text)
        group.set("data-layer", "annotation")
        if "__" in group_id:
            group.set("id", group_id.split("__", 1)[1])
        merged += 1
    return merged


def _normalize_pdf_determinism(pdf_path: Path) -> None:
    """Pin `/CreationDate`, `/ModDate`, and `/ID` at constant byte length."""
    raw = pdf_path.read_bytes()

    def _pad_date(match: re.Match[bytes]) -> bytes:
        full, pinned = match.group(0), b"/" + match.group(1) + b"(D:20000101000000Z)"
        return pinned + b" " * (len(full) - len(pinned)) if len(pinned) <= len(full) else full

    def _pad_id(match: re.Match[bytes]) -> bytes:
        full, pinned = match.group(0), b"/ID[<" + (b"0" * 32) + b"><" + (b"0" * 32) + b">]"
        return pinned + b" " * (len(full) - len(pinned)) if len(pinned) <= len(full) else full

    pdf_path.write_bytes(_PDF_ID_RE.sub(_pad_id, _PDF_DATE_RE.sub(_pad_date, raw)))


def _white_composite_png(png_path: Path, dpi: int) -> None:
    """Ensure PNG is opaque RGB on white background with exact DPI metadata."""
    from PIL import Image

    with Image.open(png_path) as image:
        if image.mode in ("RGBA", "LA") or "transparency" in image.info:
            rgba = image.convert("RGBA")
            rgb_img = Image.new("RGB", rgba.size, (255, 255, 255))
            rgb_img.paste(rgba, mask=rgba.split()[3])
        else:
            rgb_img = image.convert("RGB")
        rgb_img.save(png_path, format="PNG", dpi=(dpi, dpi), optimize=False)


def render_svg_to_png_pdf(svg_path: Path, *, png_path: Path | None = None, pdf_path: Path | None = None, dpi: int = 300, font_env: dict[str, str] | None = None) -> dict[str, Any]:
    """Render SVG to PNG/PDF via rsvg-convert -> inkscape -> Chromium."""
    svg_file = Path(svg_path).resolve()
    env = {**os.environ, "SOURCE_DATE_EPOCH": PINNED_EPOCH, **(font_env or {})}
    result: dict[str, Any] = {"svg": str(svg_file), "backend": None}
    width_pt, height_pt = 510.0, 306.0
    vb_match = re.search(r'viewBox="([^"]+)"', svg_file.read_text("utf-8", errors="replace")[:4000])
    if vb_match:
        nums = [float(val) for val in re.split(r"[\s,]+", vb_match.group(1).strip())[:4]]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            width_pt, height_pt = nums[2], nums[3]
    width_in, height_in = width_pt / 72.0, height_pt / 72.0
    target_px = max(1, int(round(width_in * dpi)))
    for tool, t_out in (("rsvg-convert", 45), ("inkscape", 60)):
        exe = shutil.which(tool)
        if not exe:
            continue
        try:
            for item_p in (pdf_path, png_path):
                if item_p is None:
                    continue
                is_pdf = item_p is pdf_path
                if tool == "rsvg-convert":
                    rsvg_flags = ["-f", "pdf"] if is_pdf else ["-w", str(target_px), "-b", "white"]
                    cmd = [exe, *rsvg_flags, "-o", str(item_p), str(svg_file)]
                else:
                    ink_flags = [] if is_pdf else [f"--export-dpi={dpi}", "--export-background=#ffffff", "--export-background-opacity=1.0"]
                    cmd = [exe, str(svg_file), *ink_flags, f"--export-filename={item_p}"]
                subprocess.run(cmd, env=env, timeout=t_out, check=True)
                (_normalize_pdf_determinism(Path(item_p)) if is_pdf else _white_composite_png(Path(item_p), dpi))
                result["pdf" if is_pdf else "png"] = str(item_p)
            if all(out_p is None or (Path(out_p).is_file() and Path(out_p).stat().st_size > 100) for out_p in (pdf_path, png_path)):
                result["backend"] = tool
                return result
        except Exception as exc:
            result[f"{tool}_note"] = str(exc)[:180]
    try:
        from playwright.sync_api import sync_playwright
        prior_fc = os.environ.get("FONTCONFIG_FILE")
        if font_env and "FONTCONFIG_FILE" in font_env:
            os.environ["FONTCONFIG_FILE"] = font_env["FONTCONFIG_FILE"]
        try:
            with sync_playwright() as pw_ctx:
                browser = pw_ctx.chromium.launch(args=docker_chromium_args())
                page = browser.new_page(viewport={"width": max(1, int(round(width_in * 96.0))), "height": max(1, int(round(height_in * 96.0)))}, device_scale_factor=dpi / 96.0)
                page.goto(svg_file.as_uri(), wait_until="load", timeout=30000)
                if pdf_path is not None:
                    page.pdf(path=str(pdf_path), width=f"{width_in:.6f}in", height=f"{height_in:.6f}in", margin={"top": "0", "right": "0", "bottom": "0", "left": "0"}, print_background=True, prefer_css_page_size=False)
                    _normalize_pdf_determinism(Path(pdf_path))
                    result["pdf"] = str(pdf_path)
                if png_path is not None:
                    page.screenshot(path=str(png_path), full_page=False)
                    _white_composite_png(Path(png_path), dpi)
                    result["png"] = str(png_path)
                browser.close()
                result["backend"] = "chromium"
                return result
        finally:
            if font_env and "FONTCONFIG_FILE" in font_env:
                if prior_fc is None:
                    os.environ.pop("FONTCONFIG_FILE", None)
                else:
                    os.environ["FONTCONFIG_FILE"] = prior_fc
    except Exception as exc:
        result["chromium_note"] = str(exc)[:180]
    return result


def _normalize_text_font_family(
    style_str: str, fallback_fonts: list[str], *,
    prefer_dejavu: bool = False, has_cjk: bool = False,
) -> str:
    """Ensure generic sans-serif/CJK fallbacks, Latin-first for non-CJK, and DejaVu superscripts."""
    if not style_str or "font-family:" not in style_str:
        return style_str
    lower_css = style_str.lower()
    cjk_markers = ("noto sans sc", "noto sans cjk", "yahei", "simhei", "source han", "pingfang", "wenquanyi")
    fam_match = re.search(r"font-family:\s*([^;]+)", lower_css)
    first_fam = fam_match.group(1).split(",")[0].strip().strip("'\"") if fam_match else ""
    demote_cjk = (not has_cjk) and any(tok in first_fam for tok in cjk_markers)
    if not prefer_dejavu and not demote_cjk and any(gen in lower_css for gen in ("sans-serif", "serif", "monospace")):
        return style_str

    def _expand_family(match: re.Match[str]) -> str:
        seen = ["DejaVu Sans"] if prefer_dejavu else []
        deferred_cjk: list[str] = []
        generic_tail: list[str] = []
        for token in match.group(1).strip().split(","):
            cleaned = token.strip().strip("'\"")
            if not cleaned:
                continue
            if cleaned.lower() in ("sans-serif", "serif", "monospace"):
                if cleaned.lower() not in generic_tail:
                    generic_tail.append(cleaned.lower())
            elif demote_cjk and any(tok in cleaned.lower() for tok in cjk_markers):
                if cleaned not in deferred_cjk:
                    deferred_cjk.append(cleaned)
            elif cleaned not in seen:
                seen.append(cleaned)
        if demote_cjk and not seen:
            seen.extend(["Arial", "DejaVu Sans"])
        for fallback in (*fallback_fonts, *deferred_cjk):
            if fallback and fallback not in seen:
                seen.append(fallback)
        generic_tail = generic_tail or ["sans-serif"]
        joined = ", ".join(repr(font_name) for font_name in seen)
        return f"font-family: {joined}, {', '.join(generic_tail)}"

    return re.sub(r"font-family:\s*([^;]+)", _expand_family, style_str, count=1)


def _postprocess_svg(
    svg_path: Path, *, rich_meta: dict[str, Any] | None = None,
    marks: list[dict[str, Any]] | None = None, style: dict[str, Any] | None = None,
) -> int:
    """Merge rich-text `<tspan>` groups, clean XML, and inject `data-*` provenance."""
    from lxml import etree

    parser = etree.XMLParser(remove_comments=False, remove_pis=False, huge_tree=True)
    tree = etree.parse(str(svg_path), parser)
    root = tree.getroot()
    xlink_href = "{http://www.w3.org/1999/xlink}href"
    active_style = style or {}
    fallbacks = list(dict.fromkeys(
        name for name in ("DejaVu Sans", active_style.get("cjk_font"), "Noto Sans CJK SC") if name
    ))
    merge_fn = globals().get("_merge_rich_text_groups")
    if rich_meta and callable(merge_fn):
        merge_fn(root, rich_meta=rich_meta)

    open_line_ids: set[str] = set()
    empty_paths: list[Any] = []
    zero_rot_re = re.compile(r"^rotate\(\s*-?0(?:\.0+)?(?:\s+[-+0-9.eE]+){0,2}\s*\)$")
    open_line_re = re.compile(r"^\s*M[\s0-9eE.+,-]+L[\s0-9eE.+,-]+$")
    for elem in root.iter():
        if isinstance(elem.tag, str) and elem.tag.endswith("}path"):
            path_data = (elem.get("d") or "").strip()
            if not path_data:
                empty_paths.append(elem)
            elif elem.get("id") and open_line_re.match(path_data):
                open_line_ids.add(elem.get("id") or "")
    for ghost_path in empty_paths:
        if ghost_path.getparent() is not None:
            ghost_path.getparent().remove(ghost_path)

    mark_by_id = {}
    for record in (marks or []):
        if isinstance(record, dict):
            mark_key = str(record.get("svg_id") or record.get("id") or record.get("gid") or "")
            if mark_key:
                mark_by_id[mark_key] = record
    # Deduplicate any duplicate @id (e.g., Matplotlib bbox patch + text sharing gid).
    id_nodes: dict[str, list[Any]] = {}
    for elem in root.iter():
        if isinstance(elem.tag, str) and (raw_id := elem.get("id")):
            id_nodes.setdefault(raw_id, []).append(elem)
    used_ids = set(id_nodes.keys())
    for dup_id, nodes in id_nodes.items():
        if len(nodes) <= 1:
            continue
        text_nodes = [
            node for node in nodes
            if any(isinstance(sub.tag, str) and sub.tag.endswith("}text") for sub in node.iter())
        ]
        keep = text_nodes[0] if text_nodes else nodes[0]
        suffix_num = 1
        for node in nodes:
            if node is keep:
                continue
            cand = f"{dup_id}__bg" if (text_nodes and f"{dup_id}__bg" not in used_ids) else ""
            while not cand or cand in used_ids:
                suffix_num += 1
                cand = f"{dup_id}__dup{suffix_num}"
            node.set("id", cand)
            used_ids.add(cand)
    verified_count = 0
    for elem in root.iter():
        if not isinstance(elem.tag, str):
            continue
        if elem.tag.endswith("}text") or elem.tag.endswith("}tspan"):
            text_style, is_text = elem.get("style") or "", elem.tag.endswith("}text")
            node_text = "".join(elem.itertext()) if is_text else (elem.text or "")
            updated_css = _normalize_text_font_family(
                text_style, fallbacks,
                prefer_dejavu=bool(_DEJAVU_NEEDED_RE.search(node_text)),
                has_cjk=bool(_CJK_RE.search(node_text)),
            )
            if updated_css != text_style:
                elem.set("style", updated_css)
            if is_text and zero_rot_re.match((elem.get("transform") or "").strip()):
                del elem.attrib["transform"]
        elif elem.tag.endswith("}use") and open_line_ids:
            href_val = (elem.get(xlink_href) or elem.get("href") or "").lstrip("#")
            use_css = elem.get("style") or ""
            if href_val in open_line_ids and "fill: #1f77b4" in use_css and "stroke:" in use_css:
                elem.set("style", use_css.replace("fill: #1f77b4", "fill: none"))
        eid = elem.get("id") or ""
        if elem.tag.endswith("}g"):
            if eid.startswith("panel_"):
                elem.set("data-layer", "panel_label" if eid.endswith("_label") else "panel")
            elif eid.startswith("rich_text_"):
                elem.set("data-layer", "annotation")
        record = mark_by_id.get(eid)
        if record is None:
            continue
        verified_count += 1
        elem.set("data-mapping-id", eid)
        elem.set("data-layer", str(record.get("layer") or "data_mark"))
        for attr_name, key_name in (
            ("data-panel", "panel"), ("data-series", "series"), ("data-value", "value"),
            ("data-x", "x"), ("data-y", "y"), ("data-sd", "sd"), ("data-source-row", "source_row"),
        ):
            attr_val = record.get(key_name)
            if attr_val is None and key_name == "value":
                attr_val = record.get("source_value")
            if attr_val is not None and attr_val != "":
                elem.set(attr_name, str(attr_val))

    xml_bytes = etree.tostring(
        tree, encoding="utf-8", xml_declaration=True, pretty_print=False
    ).replace(b"\r\n", b"\n")
    svg_path.write_bytes(xml_bytes if xml_bytes.endswith(b"\n") else xml_bytes + b"\n")
    return verified_count


def _build_bidirectional_index(
    marks: list[dict[str, Any]],
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Build compact `cell_to_marks` and `mark_to_cells` lookup tables."""
    cell_to_marks: dict[str, list[str]] = {}
    mark_to_cells: dict[str, list[str]] = {}
    for record in marks:
        svg_id = str(record.get("svg_id") or record.get("id") or record.get("gid") or "")
        if not svg_id:
            continue
        src_file = str(record.get("source_file") or "")
        sheet_name = str(record.get("source_sheet") or record.get("sheet") or "")
        col_name = str(
            record.get("source_col") or record.get("source_column")
            or record.get("column_label") or record.get("series") or ""
        )
        rows = record.get("source_rows")
        if rows is None:
            raw_row = record.get("source_row") if record.get("source_row") is not None else record.get("row")
            rows = [raw_row] if raw_row is not None else []
        keys = [
            f"{src_file}:{sheet_name}:R{row_num}:{col_name}" for row_num in rows
            if row_num is not None
        ]
        for cell_key in keys:
            cell_to_marks.setdefault(cell_key, []).append(svg_id)
        if keys:
            mark_to_cells[svg_id] = keys
    return (cell_to_marks, mark_to_cells)


def _sanitize_figure_texts(fig: Any, style: dict[str, Any]) -> None:
    """Guard top/bottom edge breathing margins (>=8.5 pt) and multiline spacing."""
    is_cjk_style = bool(style.get("cjk"))
    fig_h_pt = float(fig.get_size_inches()[1]) * 72.0 if hasattr(fig, "get_size_inches") else 260.0
    bottom_min = max(0.042, 11.5 / max(fig_h_pt, 100.0))

    def _bump(text_artist: Any) -> None:
        try:
            if float(text_artist.get_fontsize() or 10.0) < 7.0:
                text_artist.set_fontsize(7.0)
        except Exception:
            pass
        raw_txt = text_artist.get_text() or ""
        if "\n" not in raw_txt:
            return
        target_ls = 1.62 if (is_cjk_style or _CJK_RE.search(raw_txt)) else 1.35
        try:
            current_ls = float(text_artist._linespacing)
        except Exception:
            current_ls = 1.2
        if current_ls < target_ls:
            text_artist.set_linespacing(target_ls)

    sub_top = float(getattr(getattr(fig, "subplotpars", None), "top", 0.80))
    sub_bot = float(getattr(getattr(fig, "subplotpars", None), "bottom", 0.22))
    for fig_txt in fig.texts:
        _bump(fig_txt)
        pos_x, pos_y = fig_txt.get_position()
        va_mode = fig_txt.get_va()
        fs_pt = float(fig_txt.get_fontsize() or 10.0)
        n_lines = max(1, (fig_txt.get_text() or "").count("\n") + 1)
        if pos_y < 0.14:
            ls_val = 1.62 if (is_cjk_style or _CJK_RE.search(fig_txt.get_text() or "")) else 1.35
            need_bot = (
                11.5 if va_mode == "bottom"
                else (11.5 + fs_pt * 0.65 * n_lines * ls_val if va_mode == "center" else 11.5 + fs_pt * 1.12 * n_lines * ls_val)
            ) / max(fig_h_pt, 100.0)
            min_bot = max(bottom_min, need_bot)
            if pos_y < min_bot and min_bot < max(sub_bot - 0.02, bottom_min + 0.02):
                fig_txt.set_position((pos_x, min_bot))
        elif pos_y > 0.88:
            pad_pt = (
                9.5 if va_mode == "top"
                else (9.5 + fs_pt * 0.65 * n_lines if va_mode == "center" else 9.5 + fs_pt * 1.15 * n_lines)
            )
            top_max = 1.0 - pad_pt / max(fig_h_pt, 100.0)
            gap_pt = 24.0 if (is_cjk_style or _CJK_RE.search(fig_txt.get_text() or "")) else 19.0
            below_ys = [
                other.get_position()[1] for other in fig.texts
                if other is not fig_txt and 0.78 < other.get_position()[1] < pos_y
            ] + [
                float(art.xy[1]) for art in fig.artists
                if hasattr(art, "xy") and isinstance(art.xy, (tuple, list)) and len(art.xy) == 2
                and 0.78 < float(art.xy[1]) < pos_y
            ]
            safe_floor = max(
                sub_top + 16.0 / max(fig_h_pt, 100.0),
                max(below_ys) + gap_pt / max(fig_h_pt, 100.0) if below_ys else 0.0,
            )
            if pos_y > top_max and top_max >= safe_floor:
                fig_txt.set_position((pos_x, top_max))
    for axis in fig.axes:
        for txt_obj in [
            axis.title, axis.xaxis.label, axis.yaxis.label,
            *axis.texts, *axis.get_xticklabels(), *axis.get_yticklabels(),
        ]:
            _bump(txt_obj)
        leg = axis.get_legend()
        if leg is not None:
            for leg_txt in leg.get_texts():
                _bump(leg_txt)


def _ensure_outer_margins(fig: Any, *, pad_frac: float = 0.035) -> None:
    """Nudge subplot margins from axes tightbboxes while preserving `h_fill >= 0.48`."""
    from matplotlib.transforms import Bbox

    if getattr(fig, "get_constrained_layout", lambda: False)():
        return
    fig_w, fig_h = fig.get_size_inches()
    if fig_w <= 0 or fig_h <= 0 or not fig.axes:
        return
    eff_pad = 0.032 if len(fig.axes) >= 2 else pad_frac
    pad_x, pad_y, min_h_fill = max(fig_w * eff_pad, 10.5 / 72.0), max(fig_h * eff_pad, 10.5 / 72.0), 0.48
    inv_dpi = fig.dpi_scale_trans.inverted()
    manual_axes = any(
        not hasattr(axis, "get_subplotspec") or axis.get_subplotspec() is None
        for axis in fig.axes
    )

    for _ in range(3):
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        ax_boxes = []
        for axis in fig.axes:
            try:
                box_px = axis.get_tightbbox(renderer)
            except Exception:
                continue
            if box_px is not None and box_px.width > 0 and box_px.height > 0:
                ax_boxes.append(box_px.transformed(inv_dpi))
        if not ax_boxes:
            return
        tight, subpars = Bbox.union(ax_boxes), fig.subplotpars
        if manual_axes:
            dx_l = max(0.0, (pad_x - tight.x0) / fig_w)
            dx_r = max(0.0, (tight.x1 - (fig_w - pad_x)) / fig_w)
            if dx_l > 0.002 or dx_r > 0.002:
                scale_x = max(0.75, 1.0 - dx_l - dx_r)
                for axis in fig.axes:
                    pos = axis.get_position()
                    axis.set_position([
                        dx_l + pos.x0 * scale_x, pos.y0, pos.width * scale_x, pos.height,
                    ])
            break
        new_left, new_right = subpars.left, subpars.right
        new_bottom, new_top = subpars.bottom, subpars.top
        if tight.x0 < pad_x:
            new_left = min(0.42, subpars.left + (pad_x - tight.x0) / fig_w + 0.005)
        if tight.x1 > fig_w - pad_x:
            new_right = max(0.80, subpars.right - (tight.x1 - (fig_w - pad_x)) / fig_w - 0.005)
        if tight.y0 < pad_y:
            new_bottom = min(0.34, subpars.bottom + (pad_y - tight.y0) / fig_h + 0.006)
        if tight.y1 > fig_h - pad_y:
            new_top = max(0.70, subpars.top - (tight.y1 - (fig_h - pad_y)) / fig_h - 0.006)
        if new_top - new_bottom < min_h_fill:
            if subpars.top - subpars.bottom >= min_h_fill:
                new_bottom = min(new_bottom, max(subpars.bottom, new_top - min_h_fill))
                if new_top - new_bottom < min_h_fill:
                    new_top = min(0.95, new_bottom + min_h_fill)
            else:
                new_bottom, new_top = subpars.bottom, subpars.top
        deltas = (
            (new_left, subpars.left), (new_right, subpars.right),
            (new_bottom, subpars.bottom), (new_top, subpars.top),
        )
        if not any(abs(after - before) > 0.002 for after, before in deltas):
            break
        if new_left >= new_right - 0.35 or new_bottom >= new_top - 0.30:
            break
        fig.subplots_adjust(left=new_left, right=new_right, bottom=new_bottom, top=new_top)


def _resolve_input_source(input_dir: Path, rel_src: str) -> Path | None:
    """Resolve a tabular or `.pdf` source file relative to `input_dir`."""
    direct = input_dir / rel_src
    if direct.is_file():
        return direct
    base_name = Path(rel_src).name
    for subdir in ("materials", "data", "sources", "artifacts"):
        for cand in (input_dir / subdir / rel_src, input_dir / subdir / base_name):
            if cand.is_file():
                return cand
    return None


def save_clean_svg(
    fig: Any, svg_path: Path, *, mapping: dict[str, Any] | None = None,
    mapping_path: Path | None = None, pdf_path: Path | None = None,
    png_path: Path | None = None, dpi: int = 300, style: dict[str, Any] | None = None,
    input_dir: Path | None = None, auto_margin: bool = True, standalone_script: bool = False,
) -> dict[str, Any]:
    """Save clean vector SVG, zero-Chromium native PNG/PDF, mapping, & standalone."""
    os.environ["SOURCE_DATE_EPOCH"] = PINNED_EPOCH
    svg_out = Path(svg_path)
    svg_out.parent.mkdir(parents=True, exist_ok=True)
    style_meta = style or {}

    for axis in fig.axes:
        for collection in axis.collections:
            collection.set_rasterized(False)
    _sanitize_figure_texts(fig, style_meta)
    if auto_margin:
        _ensure_outer_margins(fig, pad_frac=0.045)

    fig.savefig(str(svg_out), format="svg", facecolor="#FFFFFF")
    marks = list((mapping or {}).get("marks") or [])
    dom_verified = _postprocess_svg(
        svg_out, rich_meta=getattr(fig, "_svc_rich_meta", None), marks=marks, style=style_meta,
    )
    summary: dict[str, Any] = {
        "svg": svg_out.name, "svg_sha256": sha256_file(svg_out), "dom_verified_count": dom_verified,
    }

    if png_path is not None:
        png_out = Path(png_path)
        png_out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(str(png_out), format="png", dpi=dpi, facecolor="#FFFFFF")
        _white_composite_png(png_out, dpi)
        summary["png"] = png_out.name
        summary["png_sha256"] = sha256_file(png_out)

    svg_text = svg_out.read_text(encoding="utf-8", errors="replace")
    use_cjk_pdf = bool(
        style_meta.get("cjk")
        and style_meta.get("pdf_cjk_via_chromium")
        and _CJK_RE.search(svg_text)
    )
    if pdf_path is not None:
        pdf_out = Path(pdf_path)
        pdf_out.parent.mkdir(parents=True, exist_ok=True)
        if use_cjk_pdf:
            cjk_pdf_fn = globals().get("render_svg_to_png_pdf")
            if callable(cjk_pdf_fn):
                cjk_pdf_fn(svg_out, pdf_path=pdf_out, dpi=dpi, font_env=style_meta.get("font_env"))
        if not (use_cjk_pdf and pdf_out.is_file() and pdf_out.stat().st_size > 100):
            fig.savefig(
                str(pdf_out), format="pdf", facecolor="#FFFFFF",
                metadata={"CreationDate": None, "ModDate": None, "Creator": "matplotlib"},
            )
            _normalize_pdf_determinism(pdf_out)
        summary["pdf"] = pdf_out.name
        summary["pdf_sha256"] = sha256_file(pdf_out)

    if mapping is not None and mapping_path is not None:
        payload = {**mapping, "marks": marks, "element_count": len(marks)}
        payload.setdefault("schema_version", "1.1")
        payload.setdefault("svg_file", svg_out.name)
        payload.pop("elements", None)
        if "cell_to_marks" not in payload or "mark_to_cells" not in payload:
            payload["cell_to_marks"], payload["mark_to_cells"] = _build_bidirectional_index(marks)
        if input_dir is not None:
            in_root, seen_src = Path(input_dir), {}
            raw_srcs = list(payload.get("sources") or []) + [
                str(rec.get("source_file") or "").strip() for rec in marks
            ]
            for item in raw_srcs:
                rel_key = str(
                    item.get("source_file") if isinstance(item, dict) else item or ""
                ).strip()
                if not rel_key or rel_key in seen_src:
                    continue
                entry = dict(item) if isinstance(item, dict) else {"source_file": rel_key}
                if not entry.get("sha256") or entry.get("size_bytes") is None:
                    cand = _resolve_input_source(in_root, rel_key)
                    if cand is None:
                        continue
                    entry["sha256"], entry["size_bytes"] = sha256_file(cand), cand.stat().st_size
                seen_src[rel_key] = entry
            if seen_src:
                payload["sources"] = list(seen_src.values())
        map_out = Path(mapping_path)
        map_out.parent.mkdir(parents=True, exist_ok=True)
        map_out.write_bytes((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode())
        summary["mapping"] = map_out.name

    if standalone_script:
        inliner = globals().get("inline_used_helpers")
        main_mod = sys.modules.get("__main__")
        main_file = getattr(main_mod, "__file__", None) if main_mod is not None else None
        if callable(inliner) and main_file:
            caller_path = Path(main_file).resolve()
            out_parent = svg_out.resolve().parent
            if caller_path.is_file() and (
                caller_path.parent == out_parent or out_parent in caller_path.parents
            ):
                extra = ["render_svg_to_png_pdf"] if use_cjk_pdf else None
                summary["standalone"] = inliner(caller_path, extra_helpers=extra)
    return summary


def run_isolated_soffice(args: list[str], *, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    """Run LibreOffice with isolated `-env:UserInstallation`, temp HOME, exit-81 retry."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise FileNotFoundError("soffice / libreoffice not found on PATH")
    with tempfile.TemporaryDirectory(prefix="soffice_iso_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        env = {**os.environ, "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
        cmd = [
            soffice, "--headless",
            f"-env:UserInstallation={(tmp_path / 'profile').resolve().as_uri()}", *args,
        ]
        for _ in range(2):
            proc = subprocess.run(
                cmd, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout, check=False,
            )
            if proc.returncode != 81:
                return proc
        return proc


def build_pptx_preview(
    png_path: Path, pptx_path: Path, *, title: str = "", subtitle: str = "",
    kpis: list[str] | None = None, caption: str = "", notes: str = "",
    preview_png: Path | None = None, kicker: str = "",
    takeaways: list[str] | None = None, source_note: str = "",
    env_profile: dict[str, Any] | None = None,
) -> Path:
    """Create a deterministic 16:9 PPTX slide with pinned metadata and ZIP times."""
    from datetime import datetime, timezone

    from PIL import Image
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    del env_profile
    eff_kpis = kpis if kpis is not None else takeaways
    eff_caption = caption or source_note
    eff_sub = subtitle or kicker
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    pinned_dt = datetime(2000, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    props = prs.core_properties
    props.created, props.modified = pinned_dt, pinned_dt
    props.author, props.title = "source-value-charts", title or "Scientific Figure Preview"

    accent = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.0), Inches(0.0), Inches(13.333), Inches(0.07))
    accent.fill.solid()
    accent.fill.fore_color.rgb = RGBColor(60, 84, 136)
    accent.line.fill.background()

    def _add_box(top_in: float, height_in: float, txt: str, pt_sz: float, rgb: tuple[int, int, int], bold: bool = False) -> None:
        box = slide.shapes.add_textbox(Inches(0.5), Inches(top_in), Inches(12.33), Inches(height_in))
        box.text_frame.word_wrap = True
        para = box.text_frame.paragraphs[0]
        para.text, para.font.size, para.font.bold = txt, Pt(pt_sz), bold
        para.font.color.rgb = RGBColor(*rgb)

    sup_tbl = str.maketrans("0123456789+-−", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻")
    sub_tbl = str.maketrans("0123456789+-−", "₀₁₂₃₄₅₆₇₈₉₊₋₋")

    def _clean_txt(raw_val: Any) -> str:
        text_val = re.sub(r"\^\{([^}]+)\}", lambda match: match.group(1).translate(sup_tbl), str(raw_val or ""))
        text_val = re.sub(r"_\{([^}]+)\}", lambda match: match.group(1).translate(sub_tbl), text_val)
        return re.sub(r"\*{1,2}([^*]+)\*{1,2}", r"\1", text_val)

    def _fmt_kpi(item: Any) -> str:
        if isinstance(item, dict):
            lbl = item.get("label") or item.get("name") or item.get("key") or ""
            val = item.get("value") if "value" in item else item.get("val", "")
            return _clean_txt(f"{lbl}: {val}" if lbl else val)
        return _clean_txt(item)

    top_cursor = 0.30
    for txt_val, height_in, advance, pt_sz, rgb, is_bold in (
        (_clean_txt(title), 0.52, 0.50, 20.0, (15, 23, 42), True),
        (_clean_txt(eff_sub), 0.32, 0.34, 11.5, (71, 85, 105), False),
    ):
        if txt_val:
            _add_box(top_cursor, height_in, txt_val, pt_sz, rgb, bold=is_bold)
            top_cursor += advance
    if eff_kpis:
        chip_text = "   |   ".join(part for item in eff_kpis if (part := _fmt_kpi(item).strip()))
        if chip_text:
            kpi_h = 0.46 if len(chip_text) > 95 else 0.30
            _add_box(top_cursor, kpi_h, chip_text, 10.0, (0, 114, 178), bold=True)
            top_cursor += kpi_h + 0.05

    avail_w, avail_h = 12.33, max(1.0, 7.5 - top_cursor - (0.58 if eff_caption else 0.30))
    with Image.open(png_path) as img:
        aspect = img.size[0] / max(img.size[1], 1)
    draw_w, draw_h = (avail_h * aspect, avail_h) if avail_w / avail_h >= aspect else (avail_w, avail_w / max(aspect, 1e-6))
    slide.shapes.add_picture(str(png_path), Inches(0.5 + (avail_w - draw_w) / 2.0), Inches(top_cursor + (avail_h - draw_h) / 2.0), Inches(draw_w))
    if eff_caption:
        _add_box(6.98, 0.38, _clean_txt(eff_caption), 9.0, (100, 116, 139))
    if notes:
        slide.notes_slide.notes_text_frame.text = str(notes)

    out_path = Path(pptx_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".pptx", delete=False) as tmp_file:
        raw_tmp = Path(tmp_file.name)
    try:
        prs.save(str(raw_tmp))
        with zipfile.ZipFile(raw_tmp, "r") as src_zip:
            with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as dst_zip:
                for name in sorted(src_zip.namelist()):
                    info = zipfile.ZipInfo(name, date_time=PINNED_ZIP_TIME)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    dst_zip.writestr(info, src_zip.read(name))
    finally:
        raw_tmp.unlink(missing_ok=True)
    if preview_png is not None and Path(png_path).is_file():
        Path(preview_png).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(png_path, preview_png)
    return out_path


def _is_sys_path_skill_stmt(node: ast.stmt) -> bool:
    """Return True if top-level statement inserts a skill/scripts dir on `sys.path`."""
    stmt_src = ast.unparse(node) if hasattr(ast, "unparse") else ""
    if "sys.path" not in stmt_src or not any(
        tok in stmt_src for tok in ("SKILL_ROOT", "SCRIPTS_DIR", "scripts", "skill")
    ):
        return False
    if isinstance(node, ast.Expr):
        return True
    return isinstance(node, ast.If) and not node.orelse and all(
        isinstance(child, ast.Pass)
        or (isinstance(child, ast.Expr) and "sys.path" in ast.unparse(child))
        for child in node.body
    )


def _strip_alias_prefix_tokens(source: str, aliases: set[str], known_names: set[str]) -> str:
    """Replace `alias.helper` with `helper` safely via Python tokenizer."""
    if not aliases or not known_names:
        return source
    lines = source.splitlines(keepends=True)
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except tokenize.TokenError:
        updated = source
        for alias in sorted(aliases):
            updated = re.sub(rf"\b{re.escape(alias)}\.", "", updated)
        return updated

    fstr_pat = re.compile(
        r"\b(?:" + "|".join(re.escape(a) for a in sorted(aliases)) + r")\.(?=(?:"
        + "|".join(re.escape(n) for n in sorted(known_names)) + r")\b)"
    )
    removals: dict[int, list[tuple[int, int]]] = {}
    fstr_edits: list[tuple[int, int, int, int, str]] = []
    idx = 0
    while idx < len(tokens):
        tok_a = tokens[idx]
        if (
            tok_a.type == tokenize.STRING
            and re.match(r"^[rRuUbB]*[fF][rRuUbB]*['\"]", tok_a.string)
            and fstr_pat.search(tok_a.string)
        ):
            new_str = fstr_pat.sub("", tok_a.string)
            if new_str != tok_a.string and tok_a.start[0] == tok_a.end[0]:
                fstr_edits.append((tok_a.start[0] - 1, tok_a.start[1], tok_a.end[1], 0, new_str))
            idx += 1
            continue
        if idx + 2 < len(tokens):
            tok_dot, tok_b = tokens[idx + 1], tokens[idx + 2]
            if (
                tok_a.type == tokenize.NAME and tok_a.string in aliases
                and tok_dot.type == tokenize.OP and tok_dot.string == "."
                and tok_b.type == tokenize.NAME and tok_b.string in known_names
                and tok_a.start[0] == tok_dot.end[0]
            ):
                removals.setdefault(tok_a.start[0] - 1, []).append((tok_a.start[1], tok_dot.end[1]))
                idx += 3
                continue
        idx += 1
    for line_idx, start_col, end_col, _, new_str in sorted(fstr_edits, key=lambda x: (x[0], -x[1])):
        text_line = lines[line_idx]
        lines[line_idx] = text_line[:start_col] + new_str + text_line[end_col:]
    for line_idx, spans in removals.items():
        text_line = lines[line_idx]
        for start_col, end_col in sorted(spans, reverse=True):
            text_line = text_line[:start_col] + text_line[end_col:]
        lines[line_idx] = text_line
    return "".join(lines)


def inline_used_helpers(
    script_path: Path, *, extra_helpers: list[str] | None = None,
) -> dict[str, Any]:
    """Replace `import chart_kit` with ONLY the clean 4-space PEP-8 helpers used."""
    target = Path(script_path)
    source = target.read_text(encoding="utf-8-sig")
    if INLINE_SENTINEL in source:
        return {"inlined": [], "changed": False, "already_inlined": True, "script": str(target)}

    tree = ast.parse(source)
    aliases, direct_names, star_import = set(), set(), False
    rebound_aliases: list[tuple[str, str]] = []
    kit_spans, strip_spans, nested_pass_spans = [], [], []
    top_ids = {id(item) for item in tree.body}

    for node in ast.walk(tree):
        is_top = id(node) in top_ids
        if isinstance(node, ast.Import):
            kit_entries = [alias for alias in node.names if alias.name == "chart_kit"]
            if kit_entries and len(kit_entries) == len(node.names):
                span = (node.lineno, node.end_lineno or node.lineno)
                (kit_spans if is_top else nested_pass_spans).append(span if is_top else (*span, node.col_offset))
                aliases.update(alias.asname or "chart_kit" for alias in kit_entries)
        elif isinstance(node, ast.ImportFrom) and node.module == "chart_kit":
            span = (node.lineno, node.end_lineno or node.lineno)
            (kit_spans if is_top else nested_pass_spans).append(span if is_top else (*span, node.col_offset))
            for alias in node.names:
                if alias.name == "*":
                    star_import = True
                else:
                    direct_names.add(alias.name)
                    if alias.asname and alias.asname != alias.name:
                        rebound_aliases.append((alias.asname, alias.name))
        elif _is_sys_path_skill_stmt(node):
            span = (node.lineno, node.end_lineno or node.lineno)
            (strip_spans if is_top else nested_pass_spans).append(span if is_top else (*span, node.col_offset))

    if not aliases and not direct_names and not star_import:
        return {"inlined": [], "changed": False, "script": str(target)}

    removed_set = {
        line_num for start_ln, end_ln in (kit_spans + strip_spans)
        for line_num in range(start_ln, end_ln + 1)
    }
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if len(targets) == 1 and isinstance(targets[0], ast.Name):
                var_name = targets[0].id
                if var_name in ("SKILL_ROOT", "SCRIPTS_DIR") and not any(
                    isinstance(child, ast.Name) and child.id == var_name
                    for other in tree.body
                    if getattr(other, "lineno", 0) not in removed_set and other is not node
                    for child in ast.walk(other)
                ):
                    removed_set.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))

    kit_source = Path(__file__).resolve().read_text(encoding="utf-8")
    kit_tree, kit_lines = ast.parse(kit_source), kit_source.splitlines()
    defs: dict[str, ast.AST] = {}
    def_order: list[str] = []
    top_imports: dict[str, str] = {
        "ET": "import xml.etree.ElementTree as ET",
        "matplotlib": "import matplotlib", "np": "import numpy as np",
        "plt": "import matplotlib.pyplot as plt", "mcolors": "import matplotlib.colors as mcolors",
        "mpatches": "import matplotlib.patches as mpatches",
        "mpl_ticker": "import matplotlib.ticker as mpl_ticker",
        **{
            sym: f"from matplotlib.offsetbox import {sym}"
            for sym in ("AnnotationBbox", "HPacker", "TextArea", "VPacker")
        },
    }
    for node in kit_tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                as_part = f" as {alias.asname}" if alias.asname else ""
                top_imports[bound] = f"import {alias.name}{as_part}"
        elif isinstance(node, ast.ImportFrom) and node.module and node.module != "__future__":
            for alias in node.names:
                bound = alias.asname or alias.name
                as_part = f" as {alias.asname}" if alias.asname else ""
                top_imports[bound] = f"from {node.module} import {alias.name}{as_part}"
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            defs[node.name] = node
            def_order.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for tgt in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                if isinstance(tgt, ast.Name):
                    defs[tgt.id] = node
                    def_order.append(tgt.id)

    requested = set(direct_names) | {name for name in (extra_helpers or []) if name in defs}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in aliases:
                requested.add(node.attr)
        elif star_import and isinstance(node, ast.Name) and node.id in defs:
            requested.add(node.id)

    if "draw_rich_text" in requested and "_merge_rich_text_groups" in defs:
        requested.add("_merge_rich_text_groups")
    closure, queue = set(), [name for name in sorted(requested) if name in defs]
    while queue:
        current = queue.pop(0)
        if current not in closure:
            closure.add(current)
            queue.extend(
                child.id for child in ast.walk(defs[current])
                if isinstance(child, ast.Name) and child.id in defs and child.id not in closure
            )

    used_names: set[str] = set()
    for name in closure:
        local_syms: set[str] = set()
        for child in ast.walk(defs[name]):
            if isinstance(child, ast.Import):
                local_syms.update(alias.asname or alias.name.split(".")[0] for alias in child.names)
            elif isinstance(child, ast.ImportFrom):
                local_syms.update(alias.asname or alias.name for alias in child.names)
        for child in ast.walk(defs[name]):
            if isinstance(child, ast.Name) and child.id not in local_syms:
                used_names.add(child.id)

    needed_imports = list(dict.fromkeys(
        top_imports[sym] for sym in sorted(used_names)
        if sym not in closure and sym in top_imports
    ))
    snippets = [INLINE_SENTINEL] + (["\n".join(needed_imports)] if needed_imports else [])
    snippets.extend(
        "\n".join(kit_lines[defs[name].lineno - 1 : defs[name].end_lineno])
        for name in def_order if name in closure
    )
    if rebound_aliases:
        snippets.append("\n".join(f"{as_nm} = {orig_nm}" for as_nm, orig_nm in rebound_aliases))
    inlined_block = "\n\n".join(snippets)

    pass_line_map = {s_ln: (" " * col_off) + "pass" for s_ln, _, col_off in nested_pass_spans}
    nested_drop = {ln for s_ln, e_ln, _ in nested_pass_spans for ln in range(s_ln + 1, e_ln + 1)}
    raw_lines = source.splitlines()
    if kit_spans:
        first_kit = min(span[0] for span in kit_spans)
        out_lines = [
            inlined_block if line_no == first_kit else pass_line_map.get(line_no, raw_line)
            for line_no, raw_line in enumerate(raw_lines, start=1)
            if line_no == first_kit or (line_no not in removed_set and line_no not in nested_drop)
        ]
    else:
        ins_at = max(((n.end_lineno or n.lineno) for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))), default=0)
        out_lines = [inlined_block] if ins_at == 0 else []
        for line_no, raw_line in enumerate(raw_lines, start=1):
            if line_no not in removed_set and line_no not in nested_drop:
                out_lines.append(pass_line_map.get(line_no, raw_line))
            if line_no == ins_at:
                out_lines.extend(["", inlined_block])
    rebuilt = _strip_alias_prefix_tokens(
        "\n".join(out_lines).rstrip() + "\n", aliases, set(defs.keys())
    ).replace("\r\n", "\n")
    ast.parse(rebuilt)
    target.write_bytes(rebuilt.encode("utf-8"))
    return {
        "inlined": sorted(closure), "changed": True,
        "lines": len(rebuilt.splitlines()), "bytes": len(rebuilt.encode("utf-8")),
    }


def update_source_cell(
    source_path: Path, *, row_1based: int, column: str, new_value: str,
    sheet_name: str | None = None, out_path: Path | None = None,
) -> dict[str, Any]:
    """Update a single CSV/XLSX cell with before/after SHA-256 audit receipt."""
    src = Path(source_path)
    before_sha = sha256_file(src)
    dst = Path(out_path) if out_path is not None else src
    dst.parent.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix.lower()

    if suffix in (".csv", ".tsv"):
        delim = "\t" if suffix == ".tsv" else ","
        with src.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle, delimiter=delim))
        col_idx = rows[0].index(column)
        old_value = rows[row_1based - 1][col_idx]
        rows[row_1based - 1][col_idx] = str(new_value)
        with dst.open("w", encoding="utf-8", newline="") as handle:
            csv.writer(handle, delimiter=delim, lineterminator="\n").writerows(rows)
    elif suffix == ".xlsx":
        import openpyxl

        workbook = openpyxl.load_workbook(str(src))
        sheet = workbook[sheet_name or workbook.sheetnames[0]]
        col_idx = [cell.value for cell in sheet[1]].index(column) + 1
        old_value = sheet.cell(row=row_1based, column=col_idx).value
        try:
            parsed: Any = float(new_value) if "." in str(new_value) else int(new_value)
        except ValueError:
            parsed = str(new_value)
        sheet.cell(row=row_1based, column=col_idx, value=parsed)
        workbook.save(str(dst))
    else:
        raise ValueError(f"Unsupported extension: {suffix}")

    return {
        "source": str(src), "destination": str(dst), "sheet": sheet_name,
        "row_1based": row_1based, "column": column, "old_value": old_value,
        "new_value": new_value, "before_sha256": before_sha, "after_sha256": sha256_file(dst),
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `render-svg`, `build-pptx`, `inline-script`, `update-cell`."""
    parser = argparse.ArgumentParser(description="Publication chart utilities CLI.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_ren = sub.add_parser("render-svg", help="Render SVG to PNG/PDF.")
    for flag in ("--svg", "--png", "--pdf"):
        p_ren.add_argument(flag, required=(flag == "--svg"), default=None)
    p_ren.add_argument("--dpi", type=int, default=300)
    p_ppt = sub.add_parser("build-pptx", help="Build deterministic 16:9 PPTX card.")
    for flag in ("--png", "--out"):
        p_ppt.add_argument(flag, required=True)
    for flag in ("--title", "--subtitle", "--caption"):
        p_ppt.add_argument(flag, default="")
    p_ppt.add_argument("--kpi", action="append", default=[])
    p_inl = sub.add_parser("inline-script", help="Inline used chart_kit helpers.")
    p_inl.add_argument("--script", required=True)
    p_upd = sub.add_parser("update-cell", help="Audit-logged single cell update.")
    for flag, kw in (("--source", {"required": True}), ("--row", {"type": int, "required": True}), ("--col", {"required": True}), ("--value", {"required": True}), ("--sheet", {"default": None}), ("--out", {"default": None}), ("--out-record", {"default": None})):
        p_upd.add_argument(flag, **kw)
    args = parser.parse_args(argv)
    if args.command == "render-svg":
        out_obj: Any = render_svg_to_png_pdf(Path(args.svg), png_path=Path(args.png) if args.png else None, pdf_path=Path(args.pdf) if args.pdf else None, dpi=args.dpi)
    elif args.command == "build-pptx":
        out_p = build_pptx_preview(Path(args.png), Path(args.out), title=args.title, subtitle=args.subtitle, kpis=args.kpi, caption=args.caption)
        out_obj = {"pptx": str(out_p), "sha256": sha256_file(out_p)}
    elif args.command == "inline-script":
        out_obj = inline_used_helpers(Path(args.script))
    elif args.command == "update-cell":
        out_obj = update_source_cell(Path(args.source), row_1based=args.row, column=args.col, new_value=args.value, sheet_name=args.sheet, out_path=Path(args.out) if args.out else None)
        if args.out_record:
            Path(args.out_record).write_bytes((json.dumps(out_obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    else:
        return 1
    print(json.dumps(out_obj, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
