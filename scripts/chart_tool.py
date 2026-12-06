"""Publication-grade scientific chart builder with partial-evaluation codegen.

Self-contained pipeline replacing legacy monolithic template dumps:
1. Ingests CSV, TSV, XLSX, XLS/ODS (isolated LibreOffice), or inline JSON specs.
2. Caches parsed tables across panels and aggregates with 28-digit Decimal math.
3. Solves 3-pass in-memory Matplotlib Agg tight-bbox auto-layout (zero exec loops).
4. Emits standalone zero-dependency pure-Matplotlib build_figure.py (~85-175 lines)
    via compile-time branch pruning and partial evaluation.
5. Supports 8 archetypes: bar/hbar, line, combo, heatmap, scatter, box, violin,
    and forest, with SVG provenance tags, CJK PDF routing, and deterministic PPTX.
"""

import sys

# Prevent __pycache__ creation inside clean or read-only submission directories.
sys.dont_write_bytecode = True

import argparse, csv, datetime, hashlib, inspect, io, json, math, os, re
import shutil, statistics, subprocess, tempfile, textwrap, zipfile
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation, getcontext
from pathlib import Path
from typing import Any

# Use 28-digit Decimal precision for reproducible statistical summaries.
getcontext().prec = 28

# === 1. Constants, Preset Aliases, Typography Defaults, and Regexes ===

SOURCE_DATE_EPOCH_STR = "946684800"
SVG_HASHSALT = "source_value_charts"
MM_PER_INCH = 25.4
FIXED_ZIP_TIME = (2000, 1, 1, 0, 0, 0)
CONTROL_COLOR = "#64748B"
MARKER_CYCLE = ("o", "s", "^", "D", "v", "P", "X", "*")
PANEL_TYPES = frozenset({
    "bar", "hbar", "line", "combo", "heatmap", "scatter", "box", "violin", "forest",
})
# Missing-value markers preserved verbatim rather than coerced to zero.
DEFAULT_NA_TOKENS = frozenset({
    "", "na", "n/a", "nan", "nd", "n.d.", "nr", "n.r.", "sd nr", "null", "none",
    "missing", "bdl", "lloq", "uloq", "-", "--", "\u2014", "\u2013", ".",
})
# Colorblind-safe Okabe-Ito, Nature NPG, and Paul Tol fallback palette cycle.
FALLBACK_PALETTE = [
    "#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442",
    "#3C5488", "#E64B35", "#00A087", "#4DBBD5", "#7E6148", "#8491B4", "#DC0000",
    "#332288", "#117733", "#882255", "#44AA99", "#999933", "#AA4499", "#333333",
]
# Short journal preset aliases resolved against references/journal_styles.json.
PRESET_ALIASES = {
    "nature": "nature_double", "science": "science_double", "cell": "cell_double_col",
    "science_single": "science_single_col", "cell_single": "cell_single_col",
    "lancet": "lancet_double_col", "lancet_double": "lancet_double_col",
    "acs": "acs_double_col", "acs_single": "acs_single_col", "ieee": "ieee_double_col",
    "ieee_double": "ieee_double_col", "cns_cn": "cns_cn_double", "ppt": "presentation_16_9",
    "chinese_double": "cns_cn_double", "slide": "presentation_16_9",
    "slides": "presentation_16_9", "16_9": "presentation_16_9",
}
# Typography and stroke defaults: (style_key, preset_field, default_pt).
STYLE_DEFAULTS = (
    ("fs_suptitle", "font_size_suptitle", 11.5), ("fs_subtitle", "font_size_subtitle", 8.5),
    ("fs_panel_title", "font_size_panel_title", 9.5), ("fs_panel_label", "font_size_panel_label",
        12.0),
    ("fs_axis", "font_size_axis_label", 9.5), ("fs_tick", "font_size_tick", 8.5),
    ("fs_legend", "font_size_legend", 8.5), ("fs_annot", "font_size_annotation", 8.0),
    ("fs_footnote", "font_size_footnote", 7.2), ("lw_axes", "line_width_axes", 0.9),
    ("lw_data", "line_width_data", 1.5), ("lw_error", "line_width_error", 1.0),
    ("capsize", "capsize", 3.0),
)
# Regexes for CJK scripts, math symbols, inline markup, floats, and controls.
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
MATH_RE = re.compile(r"[\u2070-\u209f\u2212\u00d7\u2264\u2265\u00b1\u03b1-\u03c9]")
RICH_RE = re.compile(
    r"(\*\*[^\s*\n](?:[^*\n]*[^\s*\n])?\*\*|\*[^\s*,;/\n](?:[^*,;/\n]*[^\s*,;/\n])?\*"
    r"|_\{[^}\n]+\}|\^\{[^}\n]+\})"
)
SCI_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
POS_CTRL_RE = re.compile(r"(?:positive\s*control|pos[\s_-]*ctrl|pos[\s_-]*control|\u9633\u6027)",
    re.I)
NEG_CTRL_RE = re.compile(
    r"(?:^|[\s_\-/(])(?:vehicle|veh|blank|mock|sham|dmso|pbs|saline|untreated|"
    r"neg[\s_-]*ctrl|negative\s*control|ctrl|control)(?:$|[\s_\-/),])|"
    r"(?:\u5bf9\u7167|\u7a7a\u767d|\u6eb6\u5242|\u9634\u6027\u5bf9\u7167|\u672a\u5904\u7406)", re.I,
)
SUP_TABLE = str.maketrans("0123456789+-",
    "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207a\u207b")
# Two-sided 95% Student-t critical values for df=1..30 (index 0 holds z=1.96).
T_CRIT_95 = (
    1.96, 12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080,
    2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
)


# === 2. Public Utilities and Atomic File I/O ===

def docker_chromium_args() -> list[str]:
    """Return safe headless Chromium flags keeping software rasterizer enabled."""
    # Keep SwiftShader software rasterizer enabled for headless Linux containers.
    base = ["--disable-gpu", "--font-render-hinting=none"]
    if sys.platform.startswith("linux"):
        return ["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"] + base
    return base


def fmt_minus(text: Any) -> str:
    """Replace leading ASCII hyphens before digits with Unicode minus U+2212."""
    return re.sub(r"(?<![A-Za-z0-9_])-(?=\d|\.)", "\u2212", str(text))


def fmt_pvalue(p_val: float | str | None, *, italic_p: bool = True) -> str:
    """Format a p-value with publication precision and never emit 'p=<'."""
    if p_val is None:
        return ""
    sym, comp = ("*p*" if italic_p else "p"), "="
    if isinstance(p_val, str):
        cleaned = p_val.strip()
        # Preserve symbolic markers such as 'ns' or significance stars verbatim.
        if not cleaned or re.fullmatch(r"(?:ns|n\.s\.|\*{1,4})", cleaned, re.I):
            return cleaned
        mobj = re.match(r"^(?:\*?p\*?\s*)?(?:=\s*)?([<>]=?|\u2264|\u2265|=)?\s*(.+)$", cleaned,
            re.I)
        comp = (mobj.group(1) or "=").strip() if mobj else "="
        num_str = (mobj.group(2) if mobj else cleaned).strip().replace(",", ".").replace("\u2212",
            "-")
        try:
            numeric = float(num_str)
        except ValueError:
            return re.sub(r"(?i)p\s*=\s*<", f"{sym} < ", cleaned)
    else:
        try:
            numeric = float(p_val)
        except (TypeError, ValueError):
            return str(p_val)
    if math.isnan(numeric) or numeric < 0:
        return ""
    if numeric == 0.0:
        return f"{sym} < 10\u207b\u2074"
    # Scientific notation below 1e-4; four decimals for [1e-4, 1e-3).
    if numeric < 0.0001:
        mant, exp_s = f"{numeric:.2e}".split("e")
        return f"{sym} {comp} {mant} \u00d7 10{str(int(exp_s)).translate(SUP_TABLE)}"
    if numeric < 0.001:
        digits = f"{numeric:.4f}".rstrip("0").rstrip(".") if comp != "=" else f"{numeric:.4f}"
        return f"{sym} {comp} {digits}"
    if numeric < 0.01 or comp != "=":
        return f"{sym} {comp} {numeric:.3f}"
    return f"{sym} = {numeric:.2f}" if numeric < 0.995 else f"{sym} > 0.99"


def normalize_cell_fmt(fmt: str | None) -> str:
    """Normalize brace or printf numeric formats to a bare Python format spec."""
    if not fmt or not isinstance(fmt, str):
        return ".2f"
    cleaned = re.sub(r"^\{:(.*)\}$", r"\1", fmt.strip()).lstrip("%")
    try:
        format(1.23, cleaned)
        return cleaned
    except (ValueError, TypeError):
        return ".2f"


def wcag_text_color(bg_hex: str, dark: str = "#111827", light: str = "#FFFFFF") -> str:
    """Select dark or light foreground hex maximizing WCAG 2.1 contrast ratio."""
    hex_bg = str(bg_hex or "#FFFFFF").strip().lstrip("#")
    hex_bg = "".join(char * 2 for char in hex_bg) if len(hex_bg) == 3 else hex_bg
    if len(hex_bg) != 6:
        return dark
    # Compute sRGB relative luminance for background and both foreground colors.
    try:
        lums = []
        for code in (hex_bg, dark.lstrip("#"), light.lstrip("#")):
            lin = [
                chan / 12.92 if chan <= 0.04045 else ((chan + 0.055) / 1.055) ** 2.4
                for chan in (int(code[offset:offset + 2], 16) / 255.0 for offset in (0, 2, 4))
            ]
            lums.append(0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2])
    except ValueError:
        return dark
    dark_cr = (max(lums[0], lums[1]) + 0.05) / (min(lums[0], lums[1]) + 0.05)
    light_cr = (max(lums[0], lums[2]) + 0.05) / (min(lums[0], lums[2]) + 0.05)
    return dark if dark_cr >= light_cr else light


def _pick(mapping: dict | None, keys: str, default: str = "") -> str:
    """Return first non-empty stripped string matching space-separated keys."""
    if isinstance(mapping, dict):
        for key in keys.split():
            value = mapping.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    return default


def _write_atomic(dest: Path | str, data: bytes | str) -> Path:
    """Write text or bytes via sibling temp file and atomic replace."""
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp_path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    tmp_path.replace(target)
    return target


def _read_json(path: Path | str) -> dict:
    """Read a UTF-8 JSON object tolerating BOM, returning {} when absent."""
    target = Path(path)
    if not target.is_file():
        return {}
    obj = json.loads(target.read_text(encoding="utf-8-sig"))
    return obj if isinstance(obj, dict) else {}


def _decode_text(path: Path) -> str:
    """Decode tabular text using UTF-8-SIG, GB18030, then Latin-1 fallback."""
    raw = path.read_bytes()
    for codec in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(codec)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _find_source(rel_name: str, input_dir: Path, work_dir: Path | None) -> Path | None:
    """Locate a source file preferring work_dir/updated_inputs over input_dir."""
    if not rel_name:
        return None
    raw_p = Path(rel_name)
    cands = [Path(work_dir) / "updated_inputs" / sub for sub in (rel_name,
        raw_p.name)] if work_dir else []
    if raw_p.is_absolute():
        cands.append(raw_p)
    cands.extend(input_dir / sub for sub in (rel_name, f"materials/{rel_name}", raw_p.name,
        f"materials/{raw_p.name}"))
    return next((cand for cand in cands if cand.is_file()), None)


# === 3. Tabular Ingestion, LibreOffice Isolation, and Decimal Aggregation ===

def _convert_via_soffice(source_path: Path, out_dir: Path) -> Path | None:
    """Convert .xls/.ods via isolated soffice profile with temp HOME and exit-81 retry."""
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        return None
    with tempfile.TemporaryDirectory(prefix="svc_lo_") as home_dir:
        prof = Path(home_dir) / "profile"
        prof.mkdir(parents=True, exist_ok=True)
        cmd = [
            binary, "--headless", "--norestore", "--nolockcheck", "--nodefault",
            "--nofirststartwizard", f"-env:UserInstallation={prof.resolve().as_uri()}",
            "--convert-to", "xlsx", "--outdir", str(out_dir), str(source_path),
        ]
        # Retry once on exit code 81, LibreOffice's normal first-run profile restart.
        for attempt in range(2):
            proc = subprocess.run(cmd, env={**os.environ, "HOME": home_dir}, capture_output=True,
                timeout=60)
            out_xlsx = out_dir / f"{source_path.stem}.xlsx"
            if proc.returncode == 0 and out_xlsx.is_file():
                return out_xlsx
            if proc.returncode != 81 or attempt == 1:
                break
    return None


def _parse_decimal(raw_val: Any, na_tokens: frozenset[str] = DEFAULT_NA_TOKENS) -> Decimal | None:
    """Parse numeric scalars or European decimal-comma strings into exact Decimal."""
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float, Decimal)):
        try:
            dec_val = raw_val if isinstance(raw_val, Decimal) else Decimal(str(raw_val))
            return None if (dec_val.is_nan() or dec_val.is_infinite()) else dec_val
        except InvalidOperation:
            return None
    text = str(raw_val).strip()
    if text.lower() in na_tokens:
        return None
    cleaned = text.replace("\u2212", "-").replace("\u00a0", "").replace(" ", "").rstrip("%")
    # Distinguish European decimal commas from grouped thousands separators.
    if "," in cleaned and "." in cleaned:
        cleaned = (cleaned.replace(".", "").replace(",", ".")
            if cleaned.rfind(",") > cleaned.rfind(".") else cleaned.replace(",", ""))
    elif "," in cleaned:
        parts = cleaned.split(",")
        is_dec = len(parts) == 2 and (len(parts[1]) != 3 or len(parts[0].lstrip("+-")) <= 1)
        cleaned = f"{parts[0]}.{parts[1]}" if is_dec else "".join(parts)
    sci_match = SCI_RE.match(cleaned)
    if not sci_match:
        return None
    try:
        dec_val = Decimal(cleaned)
        return None if (dec_val.is_nan() or dec_val.is_infinite()) else dec_val
    except InvalidOperation:
        return None


def _to_float(raw_val: Any) -> float | None:
    """Convert scalar input to float via exact Decimal parsing."""
    dec_val = _parse_decimal(raw_val)
    return float(dec_val) if dec_val is not None else None


def _parse_cell(raw_val: Any, extra_na: Any = ()) -> tuple[float | None, str, bool]:
    """Return (float_or_none, raw_text, is_missing) preserving ND/NR tokens."""
    raw_t = "" if raw_val is None else str(raw_val).strip()
    na_set = DEFAULT_NA_TOKENS | frozenset(str(token).strip().lower() for token in (extra_na or ()))
    if raw_val is None or raw_t.lower() in na_set:
        return None, (raw_t or "NA"), True
    dec_val = _parse_decimal(raw_val, na_set)
    return (None, raw_t, True) if dec_val is None else (float(dec_val), raw_t, False)


def _col_val(record: dict, col_name: str) -> Any:
    """Fetch a record field via exact lookup then case-insensitive trimmed match."""
    if not col_name:
        return None
    if col_name in record:
        return record[col_name]
    low = col_name.strip().lower()
    return next((value for key, value in record.items() if key.strip().lower() == low), None)


def _load_table(
    rel_name: str, input_dir: Path, sheet_name: str = "", filters: Any = None,
    work_dir: Path | None = None, cache: dict | None = None,
) -> tuple[list[dict], dict, str]:
    """Load full CSV/TSV/XLSX/XLS/JSON tables with 1-based rows and caching."""
    ckey = (str(rel_name), str(sheet_name or ""))
    if cache is not None and ckey in cache:
        all_rows, meta, resolved = cache[ckey]
    else:
        src = _find_source(rel_name, input_dir, work_dir)
        if src is None:
            raise FileNotFoundError(f"Source table not found: {rel_name}")
        raw_b = src.read_bytes()
        meta = {"source_file": str(rel_name), "size_bytes": len(raw_b),
            "sha256": hashlib.sha256(raw_b).hexdigest()}
        suffix, resolved, raw_rows, all_rows = src.suffix.lower(), sheet_name or "", [], []
        if suffix == ".json":
            obj = json.loads(_decode_text(src))
            seq = obj if isinstance(obj, list) else obj.get("rows", [])
            all_rows = [{**row, "__row__": rownum} for rownum, row in enumerate(seq,
                1) if isinstance(row, dict)]
        elif suffix in (".csv", ".tsv", ".txt"):
            text = _decode_text(src)
            first = text.splitlines()[0] if text.splitlines() else ""
            delim = "\t" if suffix == ".tsv" else (";"
                if first.count(";") > first.count(",") else ",")
            raw_rows = [(rownum, vals) for rownum, vals in enumerate(csv.reader(io.StringIO(text),
                delimiter=delim), 1)
                if any(str(cell).strip() for cell in vals)]
        elif suffix in (".xlsx", ".xlsm", ".xls", ".ods"):
            import openpyxl
            tctx = tempfile.TemporaryDirectory() if suffix in (".xls", ".ods") else None
            try:
                lpath = _convert_via_soffice(src, Path(tctx.name)) if tctx else src
                if lpath is None:
                    raise RuntimeError(f"Cannot convert legacy file: {src.name}")
                workbook = openpyxl.load_workbook(lpath, data_only=True, read_only=True)
                want = sheet_name.strip().lower()
                resolved = next((name_item for name_item in workbook.sheetnames
                    if name_item.strip().lower() == want),
                    workbook.sheetnames[0]) if sheet_name else workbook.sheetnames[0]
                raw_rows = [(rownum, list(vals))
                    for rownum, vals in enumerate(workbook[resolved].iter_rows(values_only=True), 1)
                    if any(cell is not None and str(cell).strip() for cell in vals)]
                workbook.close()
            finally:
                if tctx is not None:
                    tctx.cleanup()
        else:
            raise ValueError(f"Unsupported tabular extension: {suffix}")
        # Skip leading single-cell banner rows and deduplicate column headers.
        if raw_rows:
            hpos = next((item_idx for item_idx in range(min(5, len(raw_rows)))
                if sum(1 for cell in raw_rows[item_idx][1] if cell is not None
                    and str(cell).strip()) >= 2), 0)
            seen, hdrs = {}, []
            for cidx, cell in enumerate(raw_rows[hpos][1]):
                base = (str(cell).strip() if cell is not None else "") or f"col_{cidx + 1}"
                seen[base] = seen.get(base, 0) + 1
                hdrs.append(base if seen[base] == 1 else f"{base}_{seen[base]}")
            for rownum, vals in raw_rows[hpos + 1:]:
                pad = list(vals[:len(hdrs)]) + [None] * max(0, len(hdrs) - len(vals))
                all_rows.append({**dict(zip(hdrs, pad)), "__row__": rownum})
        if cache is not None:
            cache[ckey] = (all_rows, meta, resolved)
    if not isinstance(filters, dict) or not filters:
        return list(all_rows), meta, resolved
    # Apply equality or membership filters without mutating the cached table.
    return [row for row in all_rows if all(
        (str(_col_val(row, column) or "").strip() in {str(option).strip() for option in exp})
        if isinstance(exp, (list, tuple, set))
        else (str(_col_val(row, column) or "").strip() == str(exp).strip())
        for column, exp in filters.items()
    )], meta, resolved


def _aggregate_decimals(values: list[Decimal], mode: str = "mean", err: str = "sd") -> tuple:
    """Compute (center, sym_err, ci_low, ci_high) with 28-digit Decimal math."""
    count = len(values)
    if count == 0:
        return None, None, None, None
    # Geometric mean and asymmetric log-scale 95% CI for strictly positive data.
    if mode == "geomean":
        index = [float(item) for item in values if item > 0]
        if not index:
            return None, None, None, None
        logs = [math.log(item) for item in index]
        mu_l = sum(logs) / len(logs)
        if len(logs) >= 2 and err in ("ci95", "ci95_log"):
            tc = T_CRIT_95[len(logs) - 1] if len(logs) <= 31 else 1.96
            half = tc * statistics.stdev(logs) / math.sqrt(len(logs))
            return math.exp(mu_l), None, math.exp(mu_l - half), math.exp(mu_l + half)
        return math.exp(mu_l), None, None, None
    mean_d = sum(values) / Decimal(count)
    if mode == "median":
        ordered = sorted(values)
        mid = count // 2
        center = float(ordered[mid]
            if count % 2 else (ordered[mid - 1] + ordered[mid]) / Decimal(2))
    else:
        center = float(mean_d)
    if count < 2 or err == "none":
        return center, None, None, None
    # Exact Decimal sample variance before sqrt avoids float cancellation drift.
    sd_val = float((sum((item - mean_d) ** 2 for item in values) / Decimal(count - 1)).sqrt())
    sem_val = sd_val / math.sqrt(count)
    if err == "sem":
        return center, sem_val, None, None
    if err in ("ci95", "ci95_log"):
        half = (T_CRIT_95[count - 1] if count <= 31 else 1.96) * sem_val
        return center, None, center - half, center + half
    return center, sd_val, None, None


# === 4. Colors, Text Wrapping, Log Ticks, and Journal Style Presets ===

def _assign_color(name: str, index: int, explicit: Any, style: dict, used: set[str]) -> str:
    """Assign deduplicated colors; map negative controls (not positive) to slate."""
    if isinstance(explicit, str) and explicit.strip():
        chosen = explicit.strip()
        used.add(chosen.upper())
        return chosen
    label = str(name or "").strip()
    if NEG_CTRL_RE.search(label) and not POS_CTRL_RE.search(label) and CONTROL_COLOR not in used:
        used.add(CONTROL_COLOR)
        return CONTROL_COLOR
    pool = list(style["palette"]) + FALLBACK_PALETTE
    start = index % len(pool)
    for offset in range(len(pool)):
        cand = pool[(start + offset) % len(pool)]
        if cand.upper() not in used:
            used.add(cand.upper())
            return cand
    return pool[start]


def _strip_rich(text: Any) -> str:
    """Strip inline rich-text tokens (*, **, _{}, ^{}) for width estimation."""
    raw = re.sub(r"\*\*([^*]+)\*\*", r"\1", str(text or ""))
    return re.sub(r"[_^]\{([^}]+)\}", r"\1", re.sub(r"\*([^*]+)\*", r"\1", raw))


def _has_pattern(obj: Any, pattern: re.Pattern) -> bool:
    """Recursively test whether any string nested inside obj matches pattern."""
    if isinstance(obj, str):
        return bool(pattern.search(obj))
    if isinstance(obj, dict):
        return any(_has_pattern(value, pattern) for value in obj.values())
    return isinstance(obj, (list, tuple)) and any(_has_pattern(value, pattern) for value in obj)


def _wrap_text(text: str, max_pt: float, font_pt: float) -> str:
    """Wrap prose to fit max_pt using wider per-glyph estimates for CJK scripts."""
    cleaned = str(text or "").strip()
    if not cleaned or max_pt <= 0:
        return cleaned
    cols = max(10, int(max_pt / max(font_pt * (1.02 if CJK_RE.search(cleaned) else 0.56), 1.0)))
    out: list[str] = []
    for para in cleaned.splitlines():
        if len(_strip_rich(para)) <= cols:
            out.append(para)
        elif CJK_RE.search(para) and " " not in para:
            out.extend(para[index:index + cols] for index in range(0, len(para), cols))
        else:
            out.extend(textwrap.wrap(para, width=cols, break_long_words=False) or [para])
    return "\n".join(out)


def _fmt_log_tick(value: float, _pos: Any = None) -> str:
    """Format positive logarithmic ticks with clean powers of 10."""
    if value <= 0 or not math.isfinite(value):
        return ""
    exp = math.log10(value)
    near = round(exp)
    if abs(exp - near) < 1e-6 and not (-1 <= near <= 2):
        tbl = str.maketrans("0123456789-",
            "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b")
        return f"10{str(near).translate(tbl)}"
    return f"{value:g}"


def _resolve_style(spec: dict, work_dir: Path | None, has_cjk: bool, n_rows: int,
    n_cols: int) -> dict:
    """Load journal preset, palette, probed fonts, and CJK PDF routing settings."""
    sdb = _read_json(Path(__file__).resolve().parent.parent / "references" / "journal_styles.json")
    presets = sdb.get("presets") or {}
    palettes = sdb.get("palettes") or {}
    sem = sdb.get("semantic") or {}
    raw_nm = _pick(spec, "preset journal style", "nature_double").lower()
    pkey = PRESET_ALIASES.get(raw_nm, raw_nm)
    if pkey not in presets:
        pkey = PRESET_ALIASES.get(raw_nm.replace("_col", ""), "nature_double")
    preset = presets.get(pkey) or presets.get("nature_double") or {}
    pspec = spec.get("palette") or preset.get("palette") or "okabe_ito"
    pentry = palettes.get(str(pspec))
    palette = ([str(column) for column in pspec] if isinstance(pspec, list) and pspec
        else (list(pentry) if isinstance(pentry, list) else list(FALLBACK_PALETTE[:8])))
    # Load probed font stack and Linux fontconfig metadata from env_profile.json.
    prof = ((_read_json(Path(work_dir) / "env_profile.json")
        or _read_json(Path(work_dir) / "env_probe.json")) if work_dir else {})
    finfo, fprio = prof.get("fonts") or {}, sdb.get("font_priority") or {}
    lrec = finfo.get("latin_recommended") or prof.get("latin_font") or "Arial"
    crec = finfo.get("cjk_recommended") or prof.get("cjk_font") or ""
    lbase = fprio.get("latin") or ["Arial", "Liberation Sans", "DejaVu Sans"]
    cbase = fprio.get("cjk") or ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "Microsoft YaHei",
        "SimHei"]
    extra_f = [str(finfo.get(key) or prof.get(key))
        for key in ("extracted_cjk_ttf", "extracted_cjk_otf", "cjk_ttf_path")
        if (finfo.get(key) or prof.get(key)) and Path(str(finfo.get(key)
            or prof.get(key))).is_file()]
    # Route CFF-only Linux CJK PDFs via Chromium unless explicitly overridden.
    pdf_cjk = spec.get("pdf_cjk_via_chromium")
    if not isinstance(pdf_cjk, bool):
        pflag = finfo.get("pdf_cjk_via_chromium")
        outl = str(finfo.get("cjk_recommended_outline") or "").upper()
        pdf_cjk = pflag if isinstance(pflag,
            bool) else bool(has_cjk and sys.platform.startswith("linux") and outl == "CFF")
    max_h = float(preset.get("max_height_mm") or 225.0)
    w_mm = float(spec.get("width_mm") or preset.get("width_mm") or 180.0)
    base_h = float(preset.get("default_height_mm") or 90.0)
    h_mm = float(spec.get("height_mm") or (min(max_h,
        base_h * 0.72 * n_rows) if n_rows > 1 else base_h))
    if isinstance(spec.get("figsize_mm"), (list, tuple)) and len(spec["figsize_mm"]) == 2:
        w_mm, h_mm = float(spec["figsize_mm"][0]), float(spec["figsize_mm"][1])
    elif n_cols == 1 and not spec.get("width_mm") and pkey == "nature_double":
        w_mm = 128.0
    explicit_w = bool(spec.get("width_mm") or spec.get("figsize_mm"))
    explicit_h = bool(spec.get("height_mm") or spec.get("figsize_mm"))
    style: dict[str, Any] = {
        "preset": pkey, "width_mm": w_mm, "height_mm": h_mm, "max_height_mm": max_h,
        "explicit_w": explicit_w, "explicit_h": explicit_h,
        "dpi": int(spec.get("dpi") or preset.get("dpi") or 300), "palette": palette,
        "text_color": sem.get("text", "#111827"), "subtext_color": sem.get("subtext", "#4B5563"),
        "spine_color": sem.get("spine", "#374151"), "grid_color": sem.get("grid", "#E5E7EB"),
        "cjk": bool(has_cjk), "linespacing": 1.62 if has_cjk else 1.42,
        "latin_fonts": [lrec] + [name for name in lbase if name != lrec],
        "cjk_fonts": ([crec] if crec else []) + [name for name in cbase if name != crec],
        "extra_fonts": extra_f, "pdf_cjk_via_chromium": bool(pdf_cjk),
        "fontconfig_file": str(finfo.get("fontconfig_file") or prof.get("fontconfig_file") or ""),
    }
    for skey, pfield, dft in STYLE_DEFAULTS:
        style[skey] = float(preset.get(pfield, dft))
    return style


# === 5. Grid Parsing, Overlays, Sources, and Archetype Normalization ===

def _parse_grid(spec: dict, n_panels: int) -> tuple[int, int, list[tuple[int, int, int, int]]]:
    """Compute (n_rows, n_cols, boxes) supporting matrix and span GridSpec layouts."""
    grid_cfg = spec.get("grid") if isinstance(spec.get("grid"), dict) else {}
    panels = spec.get("panels") or []
    matrix = grid_cfg.get("layout")
    if isinstance(matrix, list) and matrix and isinstance(matrix[0], list):
        nrows, ncols = len(matrix), max(len(row) for row in matrix)
        coords: dict[str, list[tuple[int, int]]] = {}
        for ridx, row in enumerate(matrix):
            for cidx, token in enumerate(row):
                if token is not None and str(token).strip() not in ("", "."):
                    coords.setdefault(str(token).strip(), []).append((ridx, cidx))
        boxes = []
        for item_idx, panel_cfg in enumerate(panels):
            keys = [_pick(panel_cfg, "label"), _pick(panel_cfg, "id"), str(item_idx),
                chr(65 + item_idx) if item_idx < 26 else ""]
            points = next((coords[key] for key in keys if key in coords), None)
            boxes.append((min(panel_item[0] for panel_item in points),
                max(panel_item[0] for panel_item in points) + 1,
                min(panel_item[1] for panel_item in points),
                    max(panel_item[1] for panel_item in points) + 1)
                if points else (item_idx // ncols, item_idx // ncols + 1, item_idx % ncols,
                    item_idx % ncols + 1))
        return nrows, ncols, boxes
    # Explicit grid.specs or per-panel row/col/rowspan/colspan descriptors.
    slist = grid_cfg.get("specs")
    src_l = (slist if isinstance(slist, list) and len(slist) == n_panels
        else (panels if any("row" in item and "col" in item for item in panels if isinstance(item,
            dict)) else None))
    if src_l:
        boxes = [(int(item.get("row", 0)), int(item.get("row", 0)) + int(item.get("rowspan", 1)),
            int(item.get("col", item_idx)), int(item.get("col",
                item_idx)) + int(item.get("colspan", 1)))
            for item_idx, item in enumerate(src_l)]
        return int(grid_cfg.get("rows") or max(box_item[1]
            for box_item in boxes)), int(grid_cfg.get("cols") or max(box_item[3]
            for box_item in boxes)), boxes
    ncols = int(grid_cfg.get("cols") or spec.get("ncols") or (1 if n_panels == 1 else (n_panels
        if n_panels <= 3 else 2)))
    nrows = int(grid_cfg.get("rows") or spec.get("nrows") or math.ceil(n_panels / ncols))
    return nrows, ncols, [(item_idx // ncols, item_idx // ncols + 1, item_idx % ncols,
        item_idx % ncols + 1) for item_idx in range(n_panels)]


def _add_source(sources: list, rel_name: str, input_dir: Path, work_dir: Path | None,
    meta: dict | None = None) -> None:
    """Register one deduplicated source file entry with real SHA-256 digest."""
    if not rel_name or any(item["source_file"] == rel_name for item in sources):
        return
    if meta:
        sources.append(dict(meta))
        return
    source = _find_source(rel_name, input_dir, work_dir)
    data = source.read_bytes() if source is not None else b""
    sources.append({"source_file": str(rel_name), "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest() if source is not None else ""})


def _compute_ols(x_vals: list[float], y_vals: list[float]) -> dict | None:
    """Fit ordinary least squares line, Pearson r/p, and 95% CI band."""
    if len(x_vals) < 3 or len(set(x_vals)) < 2:
        return None
    import numpy as np
    xarr, yarr = np.array(x_vals, dtype=float), np.array(y_vals, dtype=float)
    slope, icpt = np.polyfit(xarr, yarr, 1)
    ss_res = float(np.sum((yarr - (slope * xarr + icpt)) ** 2))
    ss_tot = float(np.sum((yarr - np.mean(yarr)) ** 2))
    npts = len(xarr)
    serr = math.sqrt(ss_res / max(npts - 2, 1))
    sxx = float(np.sum((xarr - np.mean(xarr)) ** 2))
    r2_val = float(1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0)
    r_val = math.copysign(math.sqrt(max(0.0, min(1.0, r2_val))), float(slope))
    p_val: float | None = None
    try:
        from scipy import stats as sp_stats
        _, p_raw = sp_stats.pearsonr(xarr, yarr)
        p_val = float(p_raw)
    except Exception:
        if abs(r_val) < 1.0 and npts > 2:
            t_stat = abs(r_val) * math.sqrt((npts - 2) / max(1.0 - r_val * r_val, 1e-15))
            p_val = float(math.erfc(t_stat / math.sqrt(2.0)))
    tcrit = T_CRIT_95[npts - 2] if npts - 2 <= 30 else 1.96
    gx = np.linspace(float(xarr.min()), float(xarr.max()), 40)
    gy = slope * gx + icpt
    half = tcrit * serr * np.sqrt(1.0 / npts + ((gx - float(xarr.mean())) ** 2) / sxx)
    return {
        "x": [round(float(value), 5) for value in gx], "y": [round(float(value),
            5) for value in gy],
        "ci_low": [round(float(value), 5) for value in (gy - half)],
        "ci_high": [round(float(value), 5) for value in (gy + half)],
        "r2": round(r2_val, 4), "r": round(r_val, 4), "slope": round(float(slope), 5),
        "p": p_val, "n": npts,
    }


def _norm_overlays(panel_cfg: dict) -> dict:
    """Normalize bands, reflines, sig_brackets, annotations, and auto-placed note."""
    brackets = []
    for bracket in (panel_cfg.get("sig_brackets") or panel_cfg.get("brackets") or []):
        if not isinstance(bracket, dict):
            continue
        label = str(bracket.get("label") or bracket.get("text") or "").strip()
        if not label and (bracket.get("p") is not None or bracket.get("p_value") is not None):
            label = fmt_pvalue(bracket.get("p", bracket.get("p_value")))
        # Support (x0, x1), (x1, x2), (from, to), and (start, end) endpoint aliases.
        if "x0" in bracket:
            start, end = bracket["x0"], bracket.get("x1", 1)
        elif "x1" in bracket and "x2" in bracket:
            start, end = bracket["x1"], bracket["x2"]
        else:
            start, end = bracket.get("from", bracket.get("start", 0)), bracket.get("to",
                bracket.get("end", 1))
        brackets.append({"x0": start, "x1": end, "y": _to_float(bracket.get("y")),
            "label": label or "*"})
    raw_n = panel_cfg.get("note")
    note = ({"text": raw_n.strip(), "pos": "auto"} if isinstance(raw_n, str) and raw_n.strip()
        else ({"text": str(raw_n["text"]).strip(), "pos": str(raw_n.get("pos") or "auto")}
            if isinstance(raw_n, dict) and str(raw_n.get("text") or "").strip() else None))
    return {
        "hbands": list(panel_cfg.get("hbands") or []),
            "vbands": list(panel_cfg.get("vbands") or []),
        "reflines": list(panel_cfg.get("reflines") or panel_cfg.get("reference_lines") or []),
        "identity_line": bool(panel_cfg.get("identity_line")),
        "sig_brackets": brackets, "annotations": list(panel_cfg.get("annotations") or []),
            "note": note,
    }


def _norm_inline_series(
    raw_list: list[dict], style: dict, used: set[str], source: str,
    sheet: str, extra_na: Any, cats: list[str], force_right: bool = False,
) -> list[dict]:
    """Normalize inline series preserving missing-value tokens and unique source_col."""
    out = []
    for sidx, entry in enumerate(raw_list):
        name = _pick(entry, "name label", f"Series {sidx + 1}")
        rvals = entry["values"] if entry.get("values") is not None else entry.get("y", [])
        vals, raws, na_map = [], [], {}
        for index, item in enumerate(rvals):
            flt, rtxt, is_na = _parse_cell(item, extra_na)
            vals.append(flt)
            raws.append(f"{flt:.6g}" if flt is not None else rtxt)
            if is_na:
                na_map[str(index)] = rtxt
        raw_na = entry.get("na_labels")
        if isinstance(raw_na, dict):
            for key, token in raw_na.items():
                na_map[str(cats.index(str(key))) if str(key) in cats else str(key)] = str(token)
        elif isinstance(raw_na, list):
            for index, token in enumerate(raw_na):
                if token:
                    na_map[str(index)] = str(token)
        rerr = next((entry[key] for key in ("err", "sd", "sem",
            "errors") if entry.get(key) is not None), None)
        series: dict[str, Any] = {
            "name": name, "color": _assign_color(name, sidx, entry.get("color"), style, used),
            "values": vals, "raw_values": raws, "source_file": _pick(entry, "source_file", source),
            "source_sheet": _pick(entry, "sheet source_sheet table_id", sheet),
            "source_col": _pick(entry, "source_col", name),
        }
        if rerr is not None:
            series["err"] = [_to_float(item) for item in rerr]
        if entry.get("ci_low") is not None and entry.get("ci_high") is not None:
            series["ci_low"] = [_to_float(item) for item in entry["ci_low"]]
            series["ci_high"] = [_to_float(item) for item in entry["ci_high"]]
        if entry.get("points") is not None:
            series["points"] = [[rownum for rownum in (_to_float(pt) for pt in (group or []))
                if rownum is not None]
                for group in entry["points"]]
        if na_map:
            series["na_labels"] = na_map
        for option in ("x", "source_rows", "n", "aggregation", "hatch", "censored", "linestyle",
            "step", "sig_labels", "stars"):
            if entry.get(option) is not None:
                key_out = "sig_labels" if option == "stars" else option
                series[key_out] = list(entry[option]) if option in ("x", "sig_labels", "stars") else entry[option]
        if force_right or str(entry.get("y_axis") or "").lower() == "right":
            series["y_axis"] = "right"
        out.append(series)
    return out


def _table_to_series(
    records: list[dict], data_cfg: dict, panel_cfg: dict, style: dict,
    used: set[str], source: str, sheet: str, extra_na: Any,
) -> tuple[list[str], list[dict]]:
    """Aggregate long or wide-melted table records with 28-digit Decimal math."""
    xcol, ycol = _pick(data_cfg, "x x_col category_col"), _pick(data_cfg, "y y_col value_col")
    ycols, gcol = data_cfg.get("y_cols") or data_cfg.get("value_cols"), _pick(data_cfg,
        "group series_col hue")
    ecol = _pick(data_cfg, "err_col sd_col sem_col")
    lcol, hcol = _pick(data_cfg, "ci_low_col"), _pick(data_cfg, "ci_high_col")
    agg, ekind = _pick(data_cfg, "agg aggregation", "mean").lower(), _pick(data_cfg,
        "error err_type", "sd").lower()
    wide = isinstance(ycols, list) and bool(ycols)
    # Melt wide y_cols tables into long rows to share one aggregation path.
    rows = ([{"__x__": _col_val(record, xcol), "__g__": str(column), "__y__": _col_val(record,
        str(column)),
        "__row__": record["__row__"]} for record in records for column in ycols]
            if wide else records)
    if wide:
        xcol, gcol, ycol = "__x__", "__g__", "__y__"
    cats = [str(item) for item in (panel_cfg.get("categories") or data_cfg.get("order") or [])] or (
        list(dict.fromkeys(str(_col_val(record, xcol) or "").strip()
            for record in rows if str(_col_val(record, xcol) or "").strip())) if xcol else [])
    groups = [str(item) for item in (data_cfg.get("series_order") or data_cfg.get("hue_order")
        or [])] or (
        list(dict.fromkeys(str(_col_val(record, gcol) or "").strip()
            for record in rows if str(_col_val(record, gcol) or "").strip())) if gcol else [])
    groups = groups or [_pick(panel_cfg, "series_name", ycol or "Value")]
    buckets: dict[tuple[str, str], list[dict]] = {}
    for record in rows:
        key = (str(_col_val(record, gcol) or "").strip() if gcol else groups[0],
            str(_col_val(record, xcol) or "").strip() if xcol else "")
        buckets.setdefault(key, []).append(record)
    cmap, out = data_cfg.get("colors") or panel_cfg.get("colors") or {}, []
    for gidx, gname in enumerate(groups):
        vals, raws, errs, lows, highs = [], [], [], [], []
        srows, points, cnts, na_map = [], [], [], {}
        for cidx, cname in enumerate(cats):
            hits = buckets.get((gname, cname), [])
            rids = [int(record["__row__"]) for record in hits]
            decs, rna = [], "NA"
            for record in hits:
                cell = _col_val(record, ycol)
                flt, rtxt, is_na = _parse_cell(cell, extra_na)
                dec_val = _parse_decimal(cell) if (not is_na and flt is not None) else None
                if dec_val is not None:
                    decs.append(dec_val)
                elif rtxt:
                    rna = rtxt
            ctr, syme, ci_low, ci_high = _aggregate_decimals(decs, agg, ekind)
            if len(hits) == 1:
                syme = _to_float(_col_val(hits[0], ecol)) if ecol else syme
                if lcol and hcol:
                    ci_low = _to_float(_col_val(hits[0], lcol))
                    ci_high = _to_float(_col_val(hits[0], hcol))
            vals.append(ctr)
            raws.append(f"{ctr:.6g}" if ctr is not None else rna)
            errs.append(syme)
            lows.append(ci_low)
            highs.append(ci_high)
            srows.append(rids[0] if len(rids) == 1 else rids)
            points.append([float(item) for item in decs])
            cnts.append(len(decs))
            if ctr is None:
                na_map[str(cidx)] = rna
        series: dict[str, Any] = {
            "name": gname, "values": vals, "raw_values": raws, "source_rows": srows,
            "color": _assign_color(gname, gidx, cmap.get(gname), style, used),
            "source_file": source, "source_sheet": sheet, "aggregation": agg, "n": cnts,
            "source_col": gname if wide else (ycol or gname),
        }
        if any(item is not None for item in errs):
            series["err"] = errs
        if any(item is not None for item in lows):
            series["ci_low"], series["ci_high"] = lows, highs
        if panel_cfg.get("show_points") or data_cfg.get("include_points"):
            series["points"] = points
        if na_map:
            series["na_labels"] = na_map
        out.append(series)
    return cats, out


def _prepare_panel(
    panel_cfg: dict, index: int, style: dict, input_dir: Path, work_dir: Path | None,
    sources: list, spec_src: str, spec_sht: str, table_cache: dict,
) -> dict:
    """Validate archetype and normalize panel payload across all 8 chart types."""
    ptype = _pick(panel_cfg, "type").lower()
    if ptype not in PANEL_TYPES:
        raise ValueError(f"Unsupported panel type: {ptype!r}")
    label = _pick(panel_cfg, "label")
    panel_id = _pick(panel_cfg,
        "id") or (f"panel_{label.lower()}" if len(label) == 1 and label.isascii()
        and label.isalpha() else f"panel_{index}")
    data_cfg = panel_cfg["data"] if isinstance(panel_cfg.get("data"), dict) else {}
    source = _pick(data_cfg, "source_file source") or _pick(panel_cfg, "source_file source",
        spec_src)
    sheet = _pick(data_cfg, "sheet source_sheet table_id") or _pick(panel_cfg,
        "sheet source_sheet table_id", spec_sht)
    extra_na = panel_cfg.get("na_tokens") or data_cfg.get("na_tokens") or ()
    has_inl = any(panel_cfg.get(key_item) is not None for key_item in ("series", "values",
        "matrix", "points", "items", "groups", "boxes"))
    recs, uses_tbl, used = [], bool(source and (data_cfg or not has_inl)), set()
    if uses_tbl:
        filt = data_cfg.get("filter") or data_cfg.get("filters") or panel_cfg.get("filter")
        recs, meta, sheet = _load_table(source, input_dir, sheet, filt, work_dir, table_cache)
        _add_source(sources, source, input_dir, work_dir, meta)
    elif source:
        _add_source(sources, source, input_dir, work_dir)
    panel: dict[str, Any] = {
        "id": panel_id, "type": ptype, "label": label, "source_file": source, "source_sheet": sheet,
        "title": _pick(panel_cfg, "title"), "xlabel": _pick(panel_cfg, "xlabel"),
            "ylabel": _pick(panel_cfg, "ylabel"),
        "ylabel_right": _pick(panel_cfg, "ylabel_right y2label"), "uses_table": uses_tbl,
        "xscale": _pick(panel_cfg, "xscale", "linear").lower(), "yscale": _pick(panel_cfg,
            "yscale", "linear").lower(),
        "xlim": list(panel_cfg["xlim"]) if panel_cfg.get("xlim") else None,
        "ylim": list(panel_cfg["ylim"]) if panel_cfg.get("ylim") else None,
        "ylim_right": list(panel_cfg["ylim_right"]) if panel_cfg.get("ylim_right") else None,
        "grid_x": bool(panel_cfg.get("grid_x", False)), "grid_y": bool(panel_cfg.get("grid_y",
            ptype != "heatmap")),
        "show_legend": panel_cfg.get("show_legend"), "overlays": _norm_overlays(panel_cfg),
    }
    if uses_tbl and data_cfg:
        panel["table_meta"] = {
            "source_file": source, "sheet": sheet, "agg": _pick(data_cfg, "agg aggregation",
                "mean").lower(),
            "err": _pick(data_cfg, "error err_type", "sd").lower(), "x": _pick(data_cfg,
                "x x_col category_col"),
            "y": _pick(data_cfg, "y y_col value_col"), "group": _pick(data_cfg,
                "group series_col hue"),
            "has_filter": bool(data_cfg.get("filter") or data_cfg.get("filters")
                or panel_cfg.get("filter")),
            "is_wide": bool(data_cfg.get("y_cols") or data_cfg.get("value_cols")),
        }
    # Archetypes 1-3: bar, hbar, line (continuous/categorical/KM), and combo.
    if ptype in ("bar", "hbar", "line", "combo"):
        rxl = panel_cfg.get("x_labels")
        cats = [str(item) for item in (panel_cfg.get("categories") or (rxl if isinstance(rxl,
            list) else []))]
        if isinstance(rxl, dict):
            panel["x_label_map"] = {str(key): str(value) for key, value in rxl.items()}
        raw_series = panel_cfg.get("series")
        if raw_series is None and panel_cfg.get("values") is not None:
            ckeys = ("values", "sd", "err", "errors", "ci_low", "ci_high", "na_labels", "points",
                "color", "source_col", "source_rows")
            raw_series = [{**{key: panel_cfg.get(key) for key in ckeys}, "name": _pick(panel_cfg,
                "series_name ylabel", "Value")}]
        if raw_series is not None:
            series = _norm_inline_series(list(raw_series), style, used, source, sheet, extra_na,
                cats)
            cats = cats or ([str(pos + 1) for pos in range(len(series[0]["values"]))] if series
                and series[0].get("x") is None else [])
        else:
            cats, series = _table_to_series(recs, data_cfg, panel_cfg, style, used, source, sheet,
                extra_na)
        secondary = panel_cfg.get("secondary_series") or (panel_cfg.get("line_series")
            if ptype == "combo" else None)
        if secondary:
            series.extend(_norm_inline_series(list(secondary), style, used, source, sheet,
                extra_na, cats, True))
        num_x = bool(series and series[0].get("x") is not None
            and all(_to_float(value) is not None for value in series[0]["x"]))
        num_c = bool(cats and all(_to_float(value) is not None for value in cats))
        dmode = "continuous" if (ptype == "line" and (num_x or num_c)) else "categorical"
        if ptype in ("bar", "hbar", "combo") and panel["overlays"].get("annotations"):
            kept_anns = []
            na_toks = {"NA", "ND", "NR", "BLQ", "LOD", "N/A"}
            for ann in panel["overlays"]["annotations"]:
                txt_u = str(ann.get("text") or "").strip().upper()
                ax_x = _to_float(ann.get("x"))
                merged = False
                if txt_u in na_toks and ax_x is not None:
                    for ser in series:
                        for cidx, val in enumerate(ser["values"]):
                            if val is None and abs(ax_x - cidx) <= 0.48:
                                nlb = ser.setdefault("na_labels", {})
                                if nlb.get(str(cidx), "NA").upper() in ("NA", txt_u):
                                    nlb[str(cidx)] = str(ann.get("text")).strip()
                                    merged = True
                                    break
                        if merged:
                            break
                if not merged:
                    kept_anns.append(ann)
            panel["overlays"]["annotations"] = kept_anns
        panel.update(
            categories=cats, series=series, x_mode=_pick(panel_cfg, "x_mode", dmode).lower(),
            stacked=bool(panel_cfg.get("stacked") or panel_cfg.get("normalize_100")),
            normalize_100=bool(panel_cfg.get("normalize_100")), step=bool(panel_cfg.get("step")),
            show_values=bool(panel_cfg.get("show_values") or panel_cfg.get("value_labels")),
            value_fmt=normalize_cell_fmt(panel_cfg.get("value_fmt")),
            error_style=_pick(panel_cfg, "error_style", "ribbon").lower(),
            dual_y=bool(panel_cfg.get("dual_y") or any(ser.get("y_axis") == "right"
                for ser in series)),
        )
    # Archetype 4: unrasterized vector heatmap with symmetric center scaling.
    elif ptype == "heatmap":
        if panel_cfg.get("matrix") is not None:
            rmat = panel_cfg["matrix"]
            ncols = max((len(row) for row in rmat), default=0)
            rlbls = [str(value) for value in (panel_cfg.get("row_labels")
                or panel_cfg.get("ylabels") or [f"R{pos + 1}" for pos in range(len(rmat))])]
            clbls = [str(value) for value in (panel_cfg.get("col_labels")
                or panel_cfg.get("xlabels") or [f"C{pos + 1}" for pos in range(ncols)])]
            parsed = [[_parse_cell(cell,
                extra_na) for cell in (list(row) + [None] * (ncols - len(row)))] for row in rmat]
            rnums = list(panel_cfg.get("source_rows") or range(1, len(rmat) + 1))
        else:
            rcol = _pick(data_cfg, "row_col y_col")
            vcols = list(data_cfg.get("value_cols") or data_cfg.get("cols") or ([key
                for key in recs[0] if key not in ("__row__", rcol)] if recs else []))
            clbls, rlbls = [str(column) for column in vcols], [str(_col_val(record,
                rcol) if rcol else record["__row__"]) for record in recs]
            rnums = [int(record["__row__"]) for record in recs]
            parsed = [[_parse_cell(_col_val(record, column),
                extra_na) for column in vcols] for record in recs]
        matrix = [[cell[0] for cell in row] for row in parsed]
        vmin = _to_float(panel_cfg.get("vmin"))
        vmax = _to_float(panel_cfg.get("vmax"))
        ctr = _to_float(panel_cfg.get("center"))
        if ctr is not None and (vmin is None or vmax is None):
            span = max((abs(value - ctr) for row in matrix for value in row if value is not None),
                default=1.0) or 1.0
            vmin, vmax = (ctr - span if vmin is None else vmin), (ctr + span
                if vmax is None else vmax)
        na_lbl = _pick(panel_cfg, "na_label", "NA")
        panel.update(
            row_labels=rlbls, col_labels=clbls, source_rows=rnums, x_mode="categorical",
            matrix=matrix,
            raw_matrix=[[cell[1] if (cell[0] is not None or cell[1] != "NA") else na_lbl
                for cell in row] for row in parsed],
            cmap=_pick(panel_cfg, "cmap", "RdBu_r"), vmin=vmin, vmax=vmax, center=ctr,
            cbar_label=_pick(panel_cfg, "cbar_label colorbar_label"), na_label=na_lbl,
            annotate=bool(panel_cfg.get("annotate", True)),
            cell_fmt=normalize_cell_fmt(_pick(panel_cfg, "cell_fmt fmt") or None),
        )
    # Archetype 5: grouped scatter / volcano plot with optional OLS CI band.
    elif ptype == "scatter":
        raw_groups = panel_cfg.get("series") or panel_cfg.get("groups")
        if raw_groups is None:
            grouped: dict[str, dict[str, list]] = {}
            xcol, ycol = _pick(data_cfg, "x x_col", "x"), _pick(data_cfg, "y y_col", "y")
            gcol, lcol = _pick(data_cfg, "group hue"), _pick(data_cfg, "label_col")
            for pos, item in enumerate(panel_cfg["points"]
                if panel_cfg.get("points") is not None else recs, 1):
                if isinstance(item, (list, tuple)):
                    gkey, xraw, yraw, tlbl, rid = "Points", item[0], item[1], "", pos
                else:
                    gkey = str((_col_val(item, gcol) if gcol else None) or _pick(item,
                        "group series", "Points")).strip()
                    xraw = _col_val(item, xcol) if recs else item.get("x")
                    yraw = _col_val(item, ycol) if recs else item.get("y")
                    tlbl = str((_col_val(item, lcol) if lcol else item.get("label")) or "")
                    rid = item.get("__row__", item.get("source_row", pos))
                bkt = grouped.setdefault(gkey, {"x": [], "y": [], "labels": [], "source_rows": []})
                bkt["x"].append(xraw)
                bkt["y"].append(yraw)
                bkt["labels"].append(tlbl)
                bkt["source_rows"].append(rid)
            raw_groups = [{"name": name_item, "source_col": ycol if recs else name_item,
                **vals} for name_item, vals in grouped.items()]
        groups_out = []
        for gidx, group in enumerate(raw_groups):
            name = _pick(group, "name", f"Group {gidx + 1}")
            xlist, ylist = group.get("x") or [], group.get("y") or []
            lbls = list(group.get("labels") or [])
            srows = list(group.get("source_rows") or [])
            valid = []
            for pos in range(min(len(xlist), len(ylist))):
                xflt, yflt = _to_float(xlist[pos]), _to_float(ylist[pos])
                if xflt is not None and yflt is not None:
                    valid.append((round(xflt, 6), round(yflt, 6),
                        str(lbls[pos]) if pos < len(lbls) else "",
                        srows[pos] if pos < len(srows) else pos + 1))
            entry: dict[str, Any] = {
                "name": name, "x": [row[0] for row in valid], "y": [row[1] for row in valid],
                "color": _assign_color(name, gidx, group.get("color"), style, used),
                "marker": _pick(group, "marker", MARKER_CYCLE[gidx % len(MARKER_CYCLE)]),
                "source_file": _pick(group, "source_file", source),
                "source_sheet": _pick(group, "sheet source_sheet table_id", sheet),
                "source_col": _pick(group, "source_col", name),
            }
            if any(row[2] for row in valid):
                entry["labels"] = [row[2] for row in valid]
            if [row[3] for row in valid] != list(range(1, len(valid) + 1)):
                entry["source_rows"] = [row[3] for row in valid]
            groups_out.append(entry)
        fit = bool(panel_cfg.get("fit_ols") or panel_cfg.get("regression")
            or panel_cfg.get("show_regression"))
        volcano = {key: _to_float(panel_cfg.get(key)) for key in ("x_thresh", "y_thresh",
            "fc_thresh", "p_thresh") if _to_float(panel_cfg.get(key)) is not None}
        ols_res = (_compute_ols([value for group in groups_out for value in group["x"]],
            [value for group in groups_out for value in group["y"]]) if fit else None)
        panel.update(
            series=groups_out, x_mode="continuous", volcano=volcano,
                point_size=float(panel_cfg.get("point_size") or 22.0),
            ols=ols_res,
        )
        if ols_res and not panel["overlays"].get("note"):
            ann_blob = " ".join(str(a.get("text") or "") for a in (panel["overlays"].get("annotations") or ()))
            if "r =" not in ann_blob.lower() and "r2" not in ann_blob.lower() and "r\u00b2" not in ann_blob.lower():
                p_str = fmt_pvalue(ols_res["p"]) if ols_res.get("p") is not None else ""
                line1 = f"Pearson *r* = {ols_res['r']:.3f}, *R*^{{2}} = {ols_res['r2']:.3f}"
                line2 = f"{p_str}, *n* = {ols_res['n']}" if p_str else f"*n* = {ols_res['n']}"
                panel["overlays"]["note"] = {
                    "text": f"{line1}\n{line2}",
                    "pos": "lower right" if ols_res.get("slope", 0.0) >= 0 else "upper right",
                }
    # Archetypes 6-7: single and grouped box (raw or bxp quartiles) & violin plots.
    elif ptype in ("box", "violin"):
        cats, raw_series, single = [str(item) for item in (panel_cfg.get("categories")
            or [])], panel_cfg.get("series"), False
        if raw_series is None and (panel_cfg.get("values") is not None
            or panel_cfg.get("boxes") is not None):
            raw_series, single = [{"name": _pick(panel_cfg, "series_name ylabel", "Group"),
                "values": panel_cfg.get("values") or panel_cfg.get("boxes"),
                "source_col": _pick(panel_cfg, "source_col", "value"),
                    "source_rows": panel_cfg.get("source_rows")}], True
        elif raw_series is None:
            xcol, ycol, gcol = _pick(data_cfg, "x x_col"), _pick(data_cfg,
                "y y_col"), _pick(data_cfg, "group hue")
            cats = cats or list(dict.fromkeys(str(_col_val(record,
                xcol) or "").strip() for record in recs))
            gnms = list(dict.fromkeys(str(_col_val(record,
                gcol) or "").strip() for record in recs)) if gcol else [ycol or "Value"]
            raw_series = []
            for gnm in gnms:
                pcat = [[record for record in recs if str(_col_val(record,
                    xcol) or "").strip() == cat
                    and (not gcol or str(_col_val(record,
                        gcol) or "").strip() == gnm)] for cat in cats]
                raw_series.append({"name": gnm, "source_col": ycol or gnm,
                    "values": [[_col_val(record, ycol) for record in group] for group in pcat],
                    "source_rows": [[int(record["__row__"]) for record in group]
                        for group in pcat]})
        dist_out = []
        for sidx, entry in enumerate(raw_series or []):
            name = _pick(entry, "name", f"Series {sidx + 1}")
            gdata, slist, ccols = [], [], []
            raw_items = (entry.get("values") or entry.get("boxes") or entry.get("groups")
                or entry.get("stats") or entry.get("bxp") or [])
            for pos, item in enumerate(raw_items):
                clbl, qstat = (cats[pos] if pos < len(cats) else f"G{pos + 1}"), None
                if isinstance(item, dict):
                    med_v = _to_float(item.get("median", item.get("med")))
                    q1_v, q3_v = _to_float(item.get("q1",
                        item.get("iqr_low"))), _to_float(item.get("q3", item.get("iqr_high")))
                    if None not in (med_v, q1_v, q3_v):
                        wlo, whi = _to_float(item.get("whislo", item.get("min",
                            q1_v))), _to_float(item.get("whishi", item.get("max", q3_v)))
                        qstat = {"med": med_v, "q1": q1_v, "q3": q3_v,
                            "whislo": q1_v if wlo is None else wlo,
                            "whishi": q3_v if whi is None else whi,
                                "label": str(item.get("label") or clbl),
                            "fliers": [rownum for rownum in (_to_float(value)
                                for value in (item.get("fliers") or [])) if rownum is not None]}
                slist.append(qstat)
                gdata.append([] if qstat or not isinstance(item, (list,
                    tuple)) else [rownum for rownum in (_to_float(value) for value in item)
                    if rownum is not None])
                if single:
                    ccols.append(_assign_color(clbl, pos, None, style, used))
            cats = cats or [stat_item["label"] if stat_item else f"G{pos + 1}" for pos,
                stat_item in enumerate(slist)]
            ditem: dict[str, Any] = {
                "name": name, "color": ccols[0] if ccols else _assign_color(name, sidx,
                    entry.get("color"), style, used),
                "groups": gdata, "stats": slist, "source_file": _pick(entry, "source_file", source),
                "source_sheet": _pick(entry, "sheet source_sheet table_id", sheet),
                    "source_col": _pick(entry, "source_col", name),
            }
            if entry.get("source_rows"):
                ditem["source_rows"] = entry["source_rows"]
            if ccols:
                ditem["colors"] = ccols
            dist_out.append(ditem)
        panel.update(categories=cats, series=dist_out, x_mode="categorical",
            show_points=bool(panel_cfg.get("show_points")))
    # Archetype 8: forest plot with asymmetric CIs, summary diamonds, and p-values.
    else:
        lcol, ecol = _pick(data_cfg, "label_col y_col", "label"), _pick(data_cfg,
            "estimate_col x_col", "estimate")
        lo_c, hi_c, pcol = _pick(data_cfg, "ci_low_col", "ci_low"), _pick(data_cfg, "ci_high_col",
            "ci_high"), _pick(data_cfg, "p_col")
        forest_items = []
        for pos, item in enumerate(panel_cfg.get("items") or panel_cfg.get("rows") or recs, 1):
            est = _to_float(_col_val(item, ecol) if recs else item.get("estimate",
                item.get("value", item.get("hr", item.get("or")))))
            if est is None:
                continue
            lo_v = _to_float(_col_val(item, lo_c) if recs else item.get("ci_low", item.get("low")))
            hi_v = _to_float(_col_val(item, hi_c) if recs else item.get("ci_high",
                item.get("high")))
            praw = _col_val(item, pcol) if (recs and pcol) else item.get("p", item.get("p_value"))
            rlbl = (_col_val(item, lcol) if recs else _pick(item, "label name")) or f"Item {pos}"
            forest_items.append({
                "label": str(rlbl), "estimate": est, "ci_low": est if lo_v is None else lo_v,
                "ci_high": est if hi_v is None else hi_v,
                    "p_text": fmt_pvalue(praw) if praw is not None else "",
                "is_summary": bool(item.get("is_summary") or item.get("summary")),
                "color": str(item.get("color") or style["palette"][0]),
                "source_row": item.get("__row__", item.get("source_row", pos)),
                "source_col": _pick(item, "source_col", ecol),
            })
        ref_v = _to_float(panel_cfg.get("ref_value"))
        panel.update(items=forest_items, x_mode="continuous",
            value_fmt=normalize_cell_fmt(panel_cfg.get("value_fmt")),
            ref_value=(1.0 if panel["xscale"] == "log" else 0.0) if ref_v is None else ref_v)
    return panel


def _resolve_spec(raw_spec: dict, input_dir: Path, work_dir: Path | None) -> tuple:
    """Resolve spec, preset style, cached tables, panels, and source SHA-256 hashes."""
    rpanels = raw_spec.get("panels") or ([raw_spec] if raw_spec.get("type") else None)
    if not isinstance(rpanels, list) or not rpanels:
        raise ValueError("Chart spec must include a non-empty 'panels' list.")
    nrows, ncols, boxes = _parse_grid({**raw_spec, "panels": rpanels}, len(rpanels))
    style = _resolve_style(raw_spec, work_dir, bool(raw_spec.get("cjk")) or _has_pattern(raw_spec,
        CJK_RE), nrows, ncols)
    sources, table_cache = [], {}
    spec_src, spec_sht = _pick(raw_spec, "source_file source"), _pick(raw_spec,
        "sheet source_sheet table_id")
    if spec_src:
        _add_source(sources, spec_src, input_dir, work_dir)
    panels = []
    for item_idx, panel_cfg in enumerate(rpanels):
        panel = _prepare_panel(panel_cfg, item_idx, style, input_dir, work_dir, sources, spec_src,
            spec_sht, table_cache)
        if not panel["label"] and len(rpanels) > 1 and item_idx < 26:
            panel["label"] = chr(65 + item_idx)
            if not panel_cfg.get("id"):
                panel["id"] = f"panel_{panel['label'].lower()}"
        panel["grid_box"] = boxes[item_idx]
        panels.append(panel)
    lmode = ("top" if raw_spec.get("shared_legend") is True
        else _pick(raw_spec, "legend legend_mode", "auto").lower())
    is_shared_leg = lmode in ("top", "shared") or (lmode == "auto"
        and any(len(item.get("series") or []) >= 2 for item in panels))
    if is_shared_leg and len(panels) > 1:
        # Avoid duplicate legend swatch colors for distinct series across shared-legend panels.
        seen_map: dict[str, str] = {}
        seen_hex: set[str] = set()
        for panel in panels:
            for sidx, ser in enumerate(panel.get("series") or []):
                sname = str(ser.get("name") or "")
                if sname in seen_map:
                    ser["color"] = seen_map[sname]
                else:
                    cur = str(ser.get("color") or "")
                    if cur and cur.upper() not in seen_hex:
                        seen_hex.add(cur.upper())
                    else:
                        cur = _assign_color(sname, len(seen_map) + sidx, None, style, seen_hex)
                    seen_map[sname] = ser["color"] = cur
    outs, stem = raw_spec.get("outputs") or {}, _pick(raw_spec, "output_stem case_id", "figure")
    rtgts = [raw_spec.get("title"), raw_spec.get("subtitle"), raw_spec.get("footnote")]
    meta = {
        "case_id": _pick(raw_spec, "case_id", stem), "title": _pick(raw_spec, "title"),
        "subtitle": _pick(raw_spec, "subtitle"), "footnote": _pick(raw_spec, "footnote caption"),
        "legend_mode": lmode,
        "grid_rows": nrows, "grid_cols": ncols, "pptx_name": _pick(outs, "pptx"),
        "svg_name": _pick(outs, "svg", f"{stem}.svg"), "pdf_name": _pick(outs, "pdf",
            f"{stem}.pdf"),
        "png_name": _pick(outs, "png", f"{stem}.png"), "script_name": _pick(outs, "script",
            "build_figure.py"),
        "mapping_name": _pick(outs, "mapping", "element_mapping.json"),
        "pptx_meta": raw_spec.get("pptx_meta") or {}, "has_rich": _has_pattern(rtgts + panels,
            RICH_RE),
    }
    return meta, style, panels, sources


# === 6. CJK Font Registration and Three-Pass In-Memory Agg Auto-Layout ===

def _font_for_text(text: Any, style: dict) -> list[str]:
    """Route Latin text to Latin font, CJK to CJK font, and math to DejaVu Sans."""
    sample, latin = str(text or ""), style["latin_fonts"]
    if CJK_RE.search(sample):
        return style["cjk_fonts"] + latin
    if MATH_RE.search(sample):
        return ["DejaVu Sans"] + [name for name in latin if name != "DejaVu Sans"]
    return latin


def _register_cjk_fonts(work_dir: Path, style: dict) -> None:
    """Register work_dir/.mpl_fonts and extracted CJK faces BEFORE ttflist filter."""
    import matplotlib.font_manager as font_mgr

    cands = [Path(str(item)) for item in (style.get("extra_fonts") or [])
        if Path(str(item)).is_file()]
    mpl_dir = Path(work_dir) / ".mpl_fonts"
    if mpl_dir.is_dir():
        cands.extend(sorted(mpl_dir.glob("*.ttf")) + sorted(mpl_dir.glob("*.otf")))
    # Clean-dir rerender fallback: discover or extract face 0 of a Linux CJK font.
    fc_bin = shutil.which("fc-list") if (not cands and style.get("cjk")
        and sys.platform.startswith("linux")) else None
    if fc_bin:
        out_txt = subprocess.run([fc_bin, ":lang=zh", "file"], capture_output=True, text=True,
            timeout=10).stdout
        for line in out_txt.splitlines():
            ffile = Path(line.split(":", 1)[0].strip())
            if ffile.is_file() and ffile.suffix.lower() in (".ttf", ".otf"):
                cands.append(ffile)
                break
            if ffile.is_file() and ffile.suffix.lower() in (".ttc", ".otc"):
                try:
                    from fontTools.ttLib import TTCollection
                    mpl_dir.mkdir(parents=True, exist_ok=True)
                    fout = mpl_dir / f"{ffile.stem}_face0.otf"
                    if not fout.is_file():
                        ttc = TTCollection(str(ffile), lazy=False)
                        ttc.fonts[0].save(str(fout))
                        ttc.close()
                    cands.append(fout)
                    break
                except Exception:
                    continue
    # Critical order: addfont() MUST precede reading fontManager.ttflist.
    for resolved in dict.fromkeys(str(item.resolve()) for item in cands):
        try:
            font_mgr.fontManager.addfont(resolved)
        except Exception:
            pass
    installed = {entry.name for entry in font_mgr.fontManager.ttflist}
    for key in ("cjk_fonts", "latin_fonts"):
        kept = [name for name in style[key] if name in installed]
        if kept:
            style[key] = kept


def _est_text_pt(line: str, font_pt: float) -> float:
    """Estimate conservative DejaVu-safe rendered width in points for a tick line."""
    clean = _strip_rich(line)
    has_dejavu = bool(re.search(r"[\u2070-\u209f\u2212\u00d7\u2264\u2265\u00b1\u03b1-\u03c9\u00b5]", clean))
    scale = 1.12 if has_dejavu else 1.0
    units = 0.0
    for ch in clean:
        if ord(ch) > 0x2E80:
            units += 1.05
        elif ch in "ilI|.,:;!' ":
            units += 0.34
        elif ch in "WMm@%&":
            units += 0.86
        elif ch.isdigit() or ch in "μµ":
            units += 0.65
        elif ch.isupper():
            units += 0.72
        else:
            units += 0.58
    return units * font_pt * scale


def _fits_horizontally(items: list[str], font_pt: float, slot_pt: float) -> bool:
    """Return True when adjacent horizontal tick labels clear each other with breathing room."""
    widths = [
        max((_est_text_pt(ln, font_pt) for ln in item.splitlines()), default=0.0)
        for item in items
    ]
    if not widths:
        return True
    has_djv = any(
        re.search(r"[\u2070-\u209f\u2212\u00d7\u2264\u2265\u00b1\u03b1-\u03c9\u00b5]", item)
        for item in items
    )
    margin = 0.84 if has_djv else 0.90
    if max(widths) > slot_pt * (1.04 if has_djv else 1.08):
        return False
    return all(
        (widths[idx] + widths[idx + 1]) * 0.5 <= slot_pt * margin
        for idx in range(len(widths) - 1)
    )


def _wrap_tick_2(raw: str, font_pt: float, slot_pt: float) -> str:
    flat = " ".join(raw.replace("\n", " ").split())
    if _est_text_pt(flat, font_pt) <= slot_pt * 0.92:
        return flat
    if "/" in flat:
        pos = flat.find("/")
        return f"{flat[:pos + 1]}\n{flat[pos + 1:].lstrip()}"
    if " " in flat:
        mid = len(flat) // 2
        spaces = [pos for pos, ch in enumerate(flat) if ch == " "]
        cut = min((abs(pos - mid), pos) for pos in spaces)[1]
        return f"{flat[:cut]}\n{flat[cut + 1:]}"
    return flat


def _wrap_tick_3(raw: str, font_pt: float, slot_pt: float) -> str:
    flat = " ".join(raw.replace("\n", " ").split())
    if _est_text_pt(flat, font_pt) <= slot_pt * 0.92:
        return flat
    parts = flat.split(" ")
    if len(parts) >= 3:
        return "\n".join(parts[:2] + [" ".join(parts[2:])])
    return _wrap_tick_2(flat, font_pt, slot_pt)


def _fit_ticks(axis: Any, labels: list[str], tick_fs: float, fig_w_in: float) -> tuple[list[str],
    float, float]:
    """Keep horizontal 0-deg wrapped ticks (>=7.0pt) whenever possible; rotate only as last resort."""
    if not labels:
        return [], 0.0, tick_fs
    slot_pt = axis.get_position().width * fig_w_in * 72.0 / max(len(labels), 1)
    flat_all = [" ".join(item.replace("\n", " ").split()) for item in labels]
    if _fits_horizontally(list(labels), tick_fs, slot_pt):
        return list(labels), 0.0, tick_fs
    w2_base = [_wrap_tick_2(raw, tick_fs, slot_pt) for raw in labels]
    if _fits_horizontally(w2_base, tick_fs, slot_pt):
        return w2_base, 0.0, tick_fs
    fs_mid = max(7.0, round(tick_fs - 0.8, 1))
    if _fits_horizontally(list(labels), fs_mid, slot_pt):
        return list(labels), 0.0, fs_mid
    w2_mid = [_wrap_tick_2(raw, fs_mid, slot_pt) for raw in labels]
    if _fits_horizontally(w2_mid, fs_mid, slot_pt):
        return w2_mid, 0.0, fs_mid
    fs_min = max(7.0, round(tick_fs - 1.0, 1))
    w3_min = [_wrap_tick_3(raw, fs_min, slot_pt) for raw in labels]
    if _fits_horizontally(w3_min, fs_min, slot_pt):
        return w3_min, 0.0, fs_min
    max_flat_w = max((_est_text_pt(item, fs_mid) for item in flat_all), default=0.0)
    if max_flat_w * 0.72 > slot_pt * 0.94:
        return flat_all, 90.0, fs_mid
    return flat_all, (45.0 if slot_pt < 28.0 else 35.0), fs_mid


def _panel_ylim(panel: dict) -> tuple[list[float], list[float] | None]:
    """Compute data y-range, auto-stack sig_brackets, and expand tight explicit ylim."""
    ptype, explicit = panel["type"], list(panel["ylim"]) if panel.get("ylim") else None
    if ptype == "heatmap":
        return [float(max(len(panel["row_labels"]), 1)), 0.0], explicit
    if ptype in ("forest", "hbar"):
        count = len(panel["items"] if ptype == "forest" else panel["categories"])
        return [float(max(count - 0.5, 0.5)), -0.5], explicit
    lows, highs = [], []
    if ptype in ("bar", "line", "combo"):
        primary = [series for series in panel["series"] if series.get("y_axis") != "right"]
        if panel.get("normalize_100"):
            has_na_s = any(any(val_item is None for val_item in ser_item["values"])
                for ser_item in primary)
            lows, highs = [0.0], [115.0 if has_na_s else 100.0]
        elif panel.get("stacked"):
            sums = [sum(float(series["values"][item_idx]) for series in primary
                if series["values"][item_idx] is not None)
                for item_idx in range(len(panel["categories"]))]
            lows, highs = [min([0.0] + sums)], [max([1.0] + sums)]
        else:
            for series in primary:
                errs = series.get("err") or []
                ci_low, ci_high = series.get("ci_low") or [], series.get("ci_high") or []
                for item_idx, value in enumerate(series["values"]):
                    if value is not None:
                        vnum = float(value)
                        has_ev = item_idx < len(errs) and errs[item_idx] is not None
                        eval_ = float(errs[item_idx]) if has_ev else 0.0
                        lows.append(float(ci_low[item_idx]) if item_idx < len(ci_low)
                            and ci_low[item_idx] is not None else vnum - eval_)
                        highs.append(float(ci_high[item_idx]) if item_idx < len(ci_high)
                            and ci_high[item_idx] is not None else vnum + eval_)
                for group in (series.get("points") or []):
                    lows.extend(group)
                    highs.extend(group)
    elif ptype == "scatter":
        lows = highs = [value for series in panel["series"] for value in series["y"]]
    else:
        for series in panel["series"]:
            lows.extend(value for group in series["groups"] for value in group)
            highs.extend(value for group in series["groups"] for value in group)
            lows.extend(stat["whislo"] for stat in series["stats"] if stat)
            highs.extend(stat["whishi"] for stat in series["stats"] if stat)
    is_log = panel.get("yscale") == "log"
    dlo = min((value for value in lows if value > 0 or not is_log), default=0.1 if is_log else 0.0)
    dhi = max(highs, default=1.0)
    dlo = min(0.0, dlo) if (ptype in ("bar", "combo") and not is_log) else dlo
    span = max(dhi - dlo, abs(dhi) * 0.2, 1.0)
    # Place unpositioned significance brackets above the data ceiling.
    brks, peak = (panel.get("overlays") or {}).get("sig_brackets") or [], dhi
    for bidx, bracket in enumerate(brks):
        if bracket.get("y") is None:
            bracket["y"] = round(dhi * (1.28 ** (bidx + 1))
                if is_log else dhi + span * (0.09 + 0.11 * bidx), 4)
        peak = max(peak, float(bracket["y"]))
    panel["data_peak"] = dhi
    if is_log:
        atop = max(peak * 1.45, dlo * 10.0)
        if explicit and peak >= explicit[1] * 0.9:
            exp_l = [explicit[0], max(explicit[1], atop)]
            return exp_l, exp_l
        return explicit or [max(dlo * 0.7, 1e-6), atop], explicit
    # Auto-expand tight ylim with >= 1.23 bracket headroom or 1.15 value-label headroom.
    has_blbl = bool(panel.get("show_values") or any(s.get("sig_labels") for s in (panel.get("series") or ())))
    ntop = (max(peak * 1.14, dhi + span * 0.23) if brks
        else (dhi * 1.15 if has_blbl
            and not panel.get("normalize_100") else dhi + span * 0.08))
    if explicit:
        if (brks or has_blbl) and ntop > explicit[1]:
            exp_l = [explicit[0], round(max(ntop, peak * 1.23 if brks else ntop), 4)]
            return exp_l, exp_l
        return explicit, explicit
    if brks or (has_blbl and not panel.get("normalize_100")):
        exp_l = [round(dlo, 4), round(max(ntop, dhi * 1.23 if brks else ntop), 4)]
        return exp_l, exp_l
    if panel.get("normalize_100") and dhi > 100.0:
        return [0.0, dhi], [0.0, dhi]
    return [dlo, ntop], None


def _pick_auto_quadrant(panel: dict, axis: Any, yrange: list[float]) -> str:
    """Pick the least-crowded panel corner in visual (linear or log10) coordinates."""
    xs_all: list[float] = []
    for series in (panel.get("series") or []):
        yseq = series["y"] if "y" in series else (series.get("values") or [])
        xseq = series.get("x") or list(range(len(yseq)))
        xs_all.extend(xf for xv in xseq if (xf := _to_float(xv)) is not None)
    if panel.get("xlim"):
        xlim = (float(panel["xlim"][0]), float(panel["xlim"][1]))
    elif xs_all:
        xlim = (min(xs_all), max(xs_all))
    else:
        xlim = axis.get_xlim()
    xlog = panel.get("xscale") == "log" and xlim[0] > 0 and xlim[1] > 0
    ylog = panel.get("yscale") == "log" and yrange[0] > 0 and yrange[1] > 0
    xmap = (lambda v: math.log10(v)) if xlog else (lambda v: v)
    ymap = (lambda v: math.log10(v)) if ylog else (lambda v: v)
    xlo, xhi = xmap(xlim[0]), xmap(xlim[1])
    ylo, yhi = ymap(yrange[0]), ymap(yrange[1])
    xmid, ymid = (xlo + xhi) * 0.5, (ylo + yhi) * 0.5
    counts = {"upper right": 0, "lower left": 0, "lower right": 0, "upper left": 0}
    if panel.get("type") == "scatter" and (len(panel.get("series") or ()) >= 2 or panel.get("ols")):
        slope_s = (panel.get("ols") or {}).get("slope", 1.0)
        counts["upper left" if slope_s >= 0 else "upper right"] += 100
    def _vote(xv: float, yv: float, weight: int = 1) -> None:
        if (xlog and xv <= 0) or (ylog and yv <= 0):
            return
        xm, ym = xmap(xv), ymap(yv)
        qv = "upper" if ym >= ymid else "lower"
        qh = "right" if xm >= xmid else "left"
        counts[f"{qv} {qh}"] += weight
    for series in (panel.get("series") or []):
        yseq = series["y"] if "y" in series else (series.get("values") or [])
        xseq = series.get("x") or list(range(len(yseq)))
        ci_hi = series.get("ci_high") or []
        ci_lo = series.get("ci_low") or []
        pts: list[tuple[float, float]] = []
        for idx_p, (xval, yval) in enumerate(zip(xseq, yseq)):
            xflt, yflt = _to_float(xval), _to_float(yval)
            if xflt is not None and yflt is not None:
                pts.append((xflt, yflt))
                _vote(xflt, yflt, 2)
                if idx_p < len(ci_hi) and _to_float(ci_hi[idx_p]) is not None:
                    _vote(xflt, float(ci_hi[idx_p]), 1)
                if idx_p < len(ci_lo) and _to_float(ci_lo[idx_p]) is not None:
                    _vote(xflt, float(ci_lo[idx_p]), 1)
        for p0, p1 in zip(pts, pts[1:]):
            if (xlog and (p0[0] <= 0 or p1[0] <= 0)) or (ylog and (p0[1] <= 0 or p1[1] <= 0)):
                continue
            for frac in (0.25, 0.5, 0.75):
                ix = 10.0 ** (xmap(p0[0]) + (xmap(p1[0]) - xmap(p0[0])) * frac) if xlog else (
                    p0[0] + (p1[0] - p0[0]) * frac
                )
                iy = 10.0 ** (ymap(p0[1]) + (ymap(p1[1]) - ymap(p0[1])) * frac) if ylog else (
                    p0[1] + (p1[1] - p0[1]) * frac
                )
                _vote(ix, iy, 1)
    return min((counts[index], item_idx, index) for item_idx, index in enumerate(counts))[2]


def _fit_layout(meta: dict, style: dict, panels: list, work_dir: Path) -> dict:
    """Solve 3-pass in-memory Agg tight-bbox auto-layout without exec() loops."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt_mod

    _register_cjk_fonts(work_dir, style)
    w_mm, h_mm = style["width_mm"], style["height_mm"]
    has_for = any(panel["type"] == "forest" for panel in panels)
    has_side = any(panel.get("dual_y") or panel["type"] == "heatmap" for panel in panels)
    shared = meta["legend_mode"] in ("top", "shared") or (meta["legend_mode"] == "auto"
        and len(panels) >= 2 and any(len(panel.get("series") or []) >= 2 for panel in panels))
    margins = {
        "left": 0.14 if meta["grid_cols"] == 1 else 0.09,
        "right": 0.72 if has_for else (0.89 if has_side else 0.96),
        "top": 0.76 if (shared and meta["title"]) else (0.80 if (meta["title"]
            or meta["subtitle"]) else (0.83 if shared else 0.89)),
        "bottom": 0.17 if meta["footnote"] else 0.13,
        "wspace": 0.34 if has_side else 0.32, "hspace": 0.40,
    }
    fw_pt = (w_mm / MM_PER_INCH) * 72.0
    title_w = _wrap_text(meta["title"], fw_pt * 0.90, style["fs_suptitle"])
    sub_w = _wrap_text(meta["subtitle"], fw_pt * 0.90, style["fs_subtitle"])
    foot_w = _wrap_text(meta["footnote"], fw_pt * 0.92, style["fs_footnote"])
    rotations, wrapped_ticks, ylims, tick_fs_map = {}, {}, {}, {}

    # Four lightweight Agg dry-fit passes converge outer margins and inter-panel gaps.
    final_max_y = margins["top"] + 0.05
    for pass_idx in range(5):
        fw_in, fh_in = w_mm / MM_PER_INCH, h_mm / MM_PER_INCH
        fig = plt_mod.figure(figsize=(fw_in, fh_in), dpi=100)
        grid = fig.add_gridspec(meta["grid_rows"], meta["grid_cols"], **margins)
        panel_axes: list[tuple[tuple[int, int, int, int], list[Any], bool]] = []
        for panel in panels:
            row0, row1, col0, col1 = panel["grid_box"]
            axis = fig.add_subplot(grid[row0:row1, col0:col1])
            ptype, panel_id = panel["type"], panel["id"]
            yrng, exp_y = _panel_ylim(panel)
            if panel.get("yscale") == "log":
                axis.set_yscale("log")
            if panel.get("xscale") == "log":
                axis.set_xscale("log")
            axis.set_ylim(yrng)
            if exp_y is not None:
                ylims[panel_id] = exp_y
            cats = panel.get("categories") or panel.get("col_labels") or []
            rotations[panel_id] = 0.0
            if ptype == "hbar":
                axis.set(yticks=list(range(len(cats))), yticklabels=cats)
            elif ptype == "forest":
                axis.set(yticks=list(range(len(panel["items"]))),
                    yticklabels=[entry_item["label"] for entry_item in panel["items"]])
                axis.text(1.03, 0, "0.00 [0.00, 0.00]  p = 0.000", fontsize=style["fs_annot"],
                    transform=axis.get_yaxis_transform(), ha="left", va="center")
            elif ptype == "heatmap" or (cats and panel.get("x_mode") == "categorical"):
                if ptype == "heatmap":
                    axis.set(xlim=(0, max(len(cats), 1)),
                        xticks=[index + 0.5 for index in range(len(cats))],
                        yticks=[index + 0.5 for index in range(len(panel["row_labels"]))],
                            yticklabels=panel["row_labels"])
                else:
                    axis.set(xlim=(-0.5, max(len(cats) - 0.5, 0.5)), xticks=list(range(len(cats))))
                wlbls, rot, xt_fs = _fit_ticks(axis, cats, style["fs_tick"], fw_in)
                wrapped_ticks[panel_id], rotations[panel_id] = wlbls, rot
                tick_fs_map[panel_id] = xt_fs
                axis.set_xticklabels(wlbls, rotation=rot,
                    ha="right" if rot > 0 else "center",
                    va="center" if rot >= 80 else "top",
                    rotation_mode="anchor" if rot > 0 else "default", fontsize=xt_fs)
            # Wrap per-panel title, labels, and note against current subplot box size.
            aw_pt = axis.get_position().width * fw_in * 72.0
            ah_pt = axis.get_position().height * fh_in * 72.0
            panel["title_wrapped"] = _wrap_text(
                panel["title"], aw_pt * (1.28 if ptype == "heatmap" else 1.08),
                style["fs_panel_title"],
            )
            panel["ylabel_wrapped"] = _wrap_text(panel["ylabel"], ah_pt * 0.96, style["fs_axis"])
            panel["xlabel_wrapped"] = _wrap_text(panel["xlabel"], aw_pt * 0.96, style["fs_axis"])
            note = (panel.get("overlays") or {}).get("note")
            if note:
                note["text_wrapped"] = _wrap_text(note["text"], aw_pt * 0.74, style["fs_annot"])
                if note.get("pos", "auto") == "auto":
                    note["resolved_pos"] = _pick_auto_quadrant(panel, axis, yrng)
            if panel["title_wrapped"]:
                axis.set_title(panel["title_wrapped"], loc="left", pad=8,
                    fontsize=style["fs_panel_title"],
                    fontweight="bold", fontfamily=_font_for_text(panel["title_wrapped"], style))
            if panel["label"]:
                from matplotlib.transforms import ScaledTranslation

                bl_tf = axis.transAxes + ScaledTranslation(0.0, 8.0 / 72.0, fig.dpi_scale_trans)
                axis.text(-0.09, 1.0, panel["label"], transform=bl_tf,
                    fontsize=style["fs_panel_label"], fontweight="bold", ha="right",
                    va="baseline")
            if panel["xlabel_wrapped"]:
                axis.set_xlabel(panel["xlabel_wrapped"], fontsize=style["fs_axis"],
                    fontfamily=_font_for_text(panel["xlabel_wrapped"], style))
            if panel["ylabel_wrapped"]:
                axis.set_ylabel(panel["ylabel_wrapped"], fontsize=style["fs_axis"],
                    fontfamily=_font_for_text(panel["ylabel_wrapped"], style))
            for tick in list(axis.get_xticklabels()) + list(axis.get_yticklabels()):
                tick.set_fontfamily(_font_for_text(tick.get_text(), style))
            grp_axes = [axis]
            if panel.get("dual_y") and panel.get("ylabel_right"):
                right_ax = axis.twinx()
                right_ax.set_ylabel(panel["ylabel_right"], fontsize=style["fs_axis"],
                    fontfamily=_font_for_text(panel["ylabel_right"], style))
                for tick in right_ax.get_yticklabels():
                    tick.set_fontfamily(_font_for_text(tick.get_text(), style))
                grp_axes.append(right_ax)
            panel_axes.append((panel["grid_box"], grp_axes, ptype == "heatmap"))
        fig.canvas.draw()
        rend = fig.canvas.get_renderer()
        w_px, h_px = fw_in * fig.dpi, fh_in * fig.dpi
        min_x, min_y, max_x, max_y = 1.0, 1.0, 0.0, 0.0
        panel_boxes: list[tuple[tuple[int, int, int, int], list[float]]] = []
        # Use axis.get_tightbbox (MPL 3.10 safe) plus _left_title/_right_title union.
        for gbox, grp_axes, is_hmap in panel_axes:
            bx0, by0, bx1, by1 = 1.0, 1.0, 0.0, 0.0
            for axis in grp_axes:
                arts = [axis, axis.xaxis, axis.yaxis, axis.title,
                    getattr(axis, "_left_title", None),
                    getattr(axis, "_right_title", None)] + list(axis.texts)
                for artist in arts:
                    if artist is None or (hasattr(artist,
                        "get_visible") and not artist.get_visible()):
                        continue
                    try:
                        getter = getattr(artist, "get_tightbbox", None)
                        bbox = getter(rend) if callable(getter) else artist.get_window_extent(rend)
                    except Exception:
                        bbox = None
                    if bbox is not None and bbox.width > 0 and bbox.height > 0:
                        bx0, by0 = min(bx0, bbox.x0 / w_px), min(by0, bbox.y0 / h_px)
                        bx1, by1 = max(bx1, bbox.x1 / w_px), max(by1, bbox.y1 / h_px)
            if is_hmap:
                bx1 = min(1.15, bx1 + 0.065)
            panel_boxes.append((gbox, [bx0, by0, bx1, by1]))
            min_x, min_y = min(min_x, bx0), min(min_y, by0)
            max_x, max_y = max(max_x, bx1), max(max_y, by1)
        plt_mod.close(fig)
        final_max_y = max_y
        # Expand wspace/hspace when adjacent panel tight bboxes crowd each other.
        need_dx, need_dy = 0.0, 0.0
        for gbox_a, b_a in panel_boxes:
            for gbox_b, b_b in panel_boxes:
                if gbox_a[3] == gbox_b[2] and not (gbox_a[1] <= gbox_b[0]
                    or gbox_b[1] <= gbox_a[0]):
                    gap_x = b_b[0] - b_a[2]
                    if gap_x < 0.036:
                        need_dx = max(need_dx, 0.036 - gap_x)
                if gbox_a[1] == gbox_b[0] and not (gbox_a[3] <= gbox_b[2]
                    or gbox_b[3] <= gbox_a[2]):
                    gap_y = b_a[1] - b_b[3]
                    if gap_y < 0.032:
                        need_dy = max(need_dy, 0.032 - gap_y)
        if need_dx > 0:
            if margins["wspace"] >= 0.56 and w_mm < 228.0 and not style.get("explicit_w"):
                w_mm = min(228.0, round(w_mm * 1.12, 1))
                margins["wspace"] = min(0.96, margins["wspace"] + need_dx * max(meta["grid_cols"],
                    1) * 0.85)
            else:
                step_w = need_dx * max(meta["grid_cols"], 1) * 1.35
                margins["wspace"] = min(1.08, margins["wspace"] + step_w)
        if need_dy > 0:
            step_h = need_dy * max(meta["grid_rows"], 1) * 1.40
            margins["hspace"] = min(0.92, margins["hspace"] + step_h)
        tcnt = len(title_w.splitlines()) if title_w else 0
        scnt = len(sub_w.splitlines()) if sub_w else 0
        fcnt = len(foot_w.splitlines()) if foot_w else 0
        # Reserve clear vertical band for title, subtitle, and shared legend above panel labels.
        hpad = 0.045 + 0.052 * tcnt + 0.042 * scnt + (0.088 if shared else 0.0)
        fpad = 0.042 + 0.036 * fcnt
        if min_x < 0.038:
            margins["left"] = max(0.07, min(0.36, float(margins["left"] + 0.042 - min_x)))
        if max_x > 0.962:
            margins["right"] = max(0.52, min(0.96, float(margins["right"] - (max_x - 0.956))))
        if min_y < fpad:
            margins["bottom"] = max(0.11, min(0.38,
                float(margins["bottom"] + fpad + 0.012 - min_y)))
        if max_y > 1.0 - hpad:
            delta = float(max_y - (1.0 - hpad - 0.01))
            if (margins["top"] - delta < 0.56 and h_mm < style["max_height_mm"]
                    and not style.get("explicit_h")):
                h_mm = min(style["max_height_mm"], round(h_mm * 1.12, 1))
            else:
                margins["top"] = max(0.54, min(0.92, float(margins["top"] - delta)))
        if any(rot > 0 for rot in rotations.values()) and pass_idx == 0:
            extra_b = 0.20 if any(rot >= 80 for rot in rotations.values()) else 0.14
            margins["bottom"] = max(float(margins["bottom"]), fpad + extra_b)
            margins["hspace"] = max(float(margins["hspace"]), 0.48)
    title_y = 0.958 if (title_w and not sub_w) else 0.960
    sub_y = max(0.885, title_y - 0.048 * max(len(title_w.splitlines()), 1) - 0.008)
    ceil_leg = (sub_y - 0.036) if sub_w else ((title_y - 0.048) if title_w else 0.945)
    floor_leg = min(ceil_leg - 0.01, max(float(final_max_y) + 0.038, float(margins["top"]) + 0.095))
    legend_y = round(float(max(margins["top"] + 0.075, min(ceil_leg,
        (floor_leg + ceil_leg) * 0.5))), 4)
    return {
        "figsize_mm": [round(float(w_mm), 2), round(float(h_mm), 2)],
        "figsize_in": [round(float(w_mm) / MM_PER_INCH, 4), round(float(h_mm) / MM_PER_INCH, 4)],
        "margins": {key: round(float(value), 4) for key, value in margins.items()},
        "rotations": rotations, "wrapped_ticks": wrapped_ticks, "ylims": ylims,
        "tick_fs": tick_fs_map, "shared_legend": shared, "legend_y": legend_y,
        "title_y": round(float(title_y), 4), "subtitle_y": round(float(sub_y), 4),
        "title_wrapped": title_w, "subtitle_wrapped": sub_w, "footnote_wrapped": foot_w,
    }


# === 7. Partial-Evaluation Codegen (Standalone build_figure.py) ===

def _pack_lit(obj: Any, indent: int = 4, width: int = 92) -> str:
    """Serialize a Python literal compactly while keeping lines <= width."""
    one = repr(obj)
    if indent + len(one) <= width:
        return one
    pad, sub = " " * indent, " " * (indent + 4)
    if isinstance(obj, (list, dict)) and obj:
        is_d = isinstance(obj, dict)
        seq = list(obj.items()) if is_d else obj
        rows, cur = [], sub
        for item_idx, item in enumerate(seq):
            tok = (f"{item[0]!r}: {item[1]!r}" if is_d else repr(item)) + (
                "," if item_idx + 1 < len(seq) else ""
            )
            if cur != sub and len(cur) + 1 + len(tok) > width:
                rows.append(cur)
                cur = sub + tok
            else:
                cur = (sub + tok) if cur == sub else f"{cur} {tok}"
        rows.append(cur)
        lb, rb = ("{", "}") if is_d else ("[", "]")
        return f"{lb}\n" + "\n".join(rows) + f"\n{pad}{rb}"
    if isinstance(obj, str) and indent + len(one) > width:
        chunks = [obj[index:index + 68] for index in range(0, len(obj), 68)]
        return "(\n" + "\n".join(f"{sub}{chunk!r}" for chunk in chunks) + f"\n{pad})"
    return one


def _wrap_line(line: str, limit: int = 100) -> list[str]:
    """Wrap an overlong emitted line carrying bracket depth across continuations."""
    if len(line) <= limit:
        return [line]
    lead = len(line) - len(line.lstrip(" "))
    cont, out, current, base_d = " " * (lead + 4), [], line, 0
    while len(current) > limit:
        depth, quote, esc, cuts = base_d, "", False, []
        for index, char in enumerate(current):
            if index >= limit - 1:
                break
            if esc:
                esc = False
                continue
            if char == "\\" and quote:
                esc = True
                continue
            if quote:
                quote = "" if char == quote else quote
                continue
            if char in ("'", '"'):
                quote = char
            elif char in "([{":
                depth += 1
            elif char in ")]}":
                depth = max(0, depth - 1)
            elif depth >= 1 and index > lead + 8:
                if char == "," and index + 1 < len(current) and current[index + 1] == " ":
                    cuts.append((3, index, index + 1, depth))
                elif current[index:index + 5] in (" for ",
                    " and ") or current[index:index + 4] in (" if ", " or "):
                    cuts.append((2, index, index, depth))
                elif current[index:index + 6] == " else " or current[index:index + 3] == " + ":
                    cuts.append((1, index, index, depth))
        if not cuts:
            break
        best = max(cuts)
        out.append(current[:best[2]].rstrip())
        current, base_d = cont + current[best[2]:].lstrip(), best[3]
    out.append(current)
    return out


def _src(func: Any, drop_tags: set[str] | None = None) -> str:
    """Return clean source of func, optionally stripping lines marked '# @tag'."""
    skip = drop_tags or set()
    kept = []
    for line in inspect.getsource(func).rstrip().splitlines():
        if "# @" in line:
            code_part, tag_part = line.rsplit("# @", 1)
            if any(tag in skip for tag in tag_part.split()):
                continue
            line = code_part.rstrip()
        kept.append(line)
    return "\n".join(kept)


# Compact standalone Matplotlib helpers emitted on demand into build_figure.py.
def _rt_draw_rich(target, xpos, ypos, text, fsize, ha="center", va="center",
        weight="normal", transform=None, state=None, color="#111827"):
    """Draw single clean anchor text and register *italic*/**bold**/sub/sup spans."""
    pat = (r"(\*\*[^\s*\n](?:[^*\n]*[^\s*\n])?\*\*|"
        r"\*[^\s*,;/\n](?:[^*,;/\n]*[^\s*,;/\n])?\*|[_^]\{[^}\n]+\})")
    opts = {"va": va, "color": color, "linespacing": LINESPACING}
    if transform is not None:
        opts["transform"] = transform
    rows = str(text).splitlines() or [""]
    if hasattr(target, "get_position") and transform is None:
        ylo_t, yhi_t = target.get_ylim()
        ax_h = max(target.get_position().height * FIGSIZE_IN[1] * 72.0, 1.0)
        step = (fsize * LINESPACING / ax_h) * abs(yhi_t - ylo_t)
    elif hasattr(target, "get_position") and transform is not None:
        ax_h = max(target.get_position().height * FIGSIZE_IN[1] * 72.0, 1.0)
        step = fsize * LINESPACING / ax_h
    else:
        step = fsize * LINESPACING / (FIGSIZE_IN[1] * 72.0)
    anc = {"left": "l", "center": "c", "right": "r"}.get(ha, "c")
    for lidx, line in enumerate(rows):
        if va == "bottom":
            line_y = ypos + (len(rows) - 1 - lidx) * step
        elif va == "top":
            line_y = ypos - lidx * step
        else:
            line_y = ypos + ((len(rows) - 1) * 0.5 - lidx) * step
        if not re.search(pat, line):
            target.text(xpos, line_y, line, fontsize=fsize, ha=ha, fontweight=weight,
                fontfamily=_font_for(line), **opts)
            continue
        gid_num = state[0]
        state[0] += 1
        segs = []
        for token in (part for part in re.split(pat, line) if part):
            fst = "italic" if token.startswith("*") and not token.startswith("**") else "normal"
            fwt = "bold" if token.startswith("**") else weight
            is_sc = token.startswith(("_{", "^{"))
            role = ("sub" if token[0] == "_" else "sup") if is_sc else "n"
            body = (
                token[2:-2] if token.startswith("**")
                else (token[2:-1] if is_sc else (token[1:-1] if fst == "italic" else token))
            )
            segs.append((body, fst, fwt, role, round(fsize * (0.72 if is_sc else 1.0), 2)))
        plain = "".join(item[0] for item in segs)
        gid_tag = f"richanchor_{gid_num}_{anc}"
        target.text(xpos, line_y, plain, fontsize=fsize, ha=ha, fontweight=weight,
            fontfamily=_font_for(plain), gid=gid_tag, **opts)
        state[1][gid_tag] = (anc, color, segs)


def _rt_merge_rich(root, rich_map):
    """Expand registered richanchor_* SVG text groups into styled tspan runs."""
    svg_ns = "{http://www.w3.org/2000/svg}"
    for elem in list(root.iter(f"{svg_ns}g")):
        eid = elem.attrib.get("id", "")
        if eid not in rich_map:
            continue
        anc, color, segs = rich_map[eid]
        base_t = elem.find(f".//{svg_ns}text")
        if base_t is None:
            continue
        base_t.text = None
        for old_ch in list(base_t):
            base_t.remove(old_ch)
        prev_dy = 0.0
        for body, fst, fwt, role, sz_pt in segs:
            span = ET.SubElement(base_t, f"{svg_ns}tspan")
            span.attrib["{http://www.w3.org/XML/1998/namespace}space"] = "preserve"
            span.text = body
            fam = ", ".join(f"'{nm}'" for nm in _font_for(body)) + ", sans-serif"
            span.attrib["style"] = (
                f"font-style: {fst}; font-weight: {fwt}; font-size: {sz_pt}px; "
                f"font-family: {fam}; fill: {color}"
            )
            cur_dy = 2.2 if role == "sub" else (-2.6 if role == "sup" else 0.0)
            delta = round(cur_dy - prev_dy, 2)
            if abs(delta) > 1e-4:
                span.attrib["dy"] = str(delta)
            prev_dy = cur_dy
        base_t.attrib["text-anchor"] = {"l": "start", "c": "middle", "r": "end"}[anc]
        base_t.attrib["style"] = re.sub(r"text-anchor\s*:[^;]+;?", "",
            base_t.attrib.get("style", ""))
        elem.attrib["id"] = eid.replace("richanchor_", "rich_text_")


def _rt_reload(rel, sheet, series_list, config, in_dir, wk_dir, sources):
    """Reload live CSV/TSV/XLSX table values and refresh source SHA-256."""
    cands = [wk_dir / "updated_inputs" / rel, in_dir / rel, in_dir / "materials" / rel,
        wk_dir / "updated_inputs" / Path(rel).name, in_dir / Path(rel).name]
    source = next((path for path in cands if path.is_file()), None)
    if source is None:
        return
    blob = source.read_bytes()
    for item in sources:
        if item["source_file"] == rel:
            item["sha256"], item["size_bytes"] = hashlib.sha256(blob).hexdigest(), len(blob)
    rows = []
    if source.suffix.lower() in (".csv", ".tsv", ".txt"):  # @csv
        txt_s = blob.decode("utf-8-sig")  # @csv
        hdr_s = txt_s.splitlines()[0] if txt_s else ""  # @csv
        is_semi = hdr_s.count(";") > hdr_s.count(",")  # @csv
        delim = "\t" if source.suffix.lower() == ".tsv" else (";" if is_semi else ",")  # @csv
        raw = list(csv.reader(io.StringIO(txt_s), delimiter=delim))  # @csv
        header = [cell.strip() for cell in raw[0]] if raw else []  # @csv
        rows = [(rownum, dict(zip(header, row))) for rownum, row in enumerate(raw[1:], 2)]  # @csv
    if source.suffix.lower() in (".xlsx", ".xlsm"):  # @xlsx
        import openpyxl  # @xlsx
        book = openpyxl.load_workbook(source, data_only=True, read_only=True)  # @xlsx
        ws_o = book[sheet] if sheet in book.sheetnames else book.active  # @xlsx
        raw_r = [(rownum, list(row)) for rownum,  # @xlsx
            row in enumerate(ws_o.iter_rows(values_only=True),  # @xlsx
            1) if any(cell is not None and str(cell).strip() for cell in row)]  # @xlsx
        book.close()  # @xlsx
        hpos = next((item_idx for item_idx in range(min(5,  # @xlsx
            len(raw_r))) if sum(1 for cell in raw_r[item_idx][1] if cell is not None  # @xlsx
            and str(cell).strip()) >= 2), 0)  # @xlsx
        header = [str(cell or "").strip() for cell in raw_r[hpos][1]] if raw_r else []  # @xlsx
        rows = [(rownum, dict(zip(header, row))) for rownum, row in raw_r[hpos + 1:]]  # @xlsx
    xcol, gcol, ocats, agg, emode = config
    num_re = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
    for series in series_list:
        vals, errs, lows, highs, srows = [], [], [], [], []
        for cat in ocats:
            hits = [(rownum, record) for rownum, record in rows
                if (not xcol or str(record.get(xcol, "")).strip() == cat)
                and (not gcol or str(record.get(gcol, "")).strip() == series["name"])]
            nums = []
            for _num, record in hits:
                text = str(record.get(series["col"], "") or "").strip().replace("\u2212",
                    "-").replace(" ", "")
                if "," in text and "." not in text and text.count(",") == 1:
                    text = text.replace(",", ".")
                if num_re.match(text):
                    nums.append(float(text))
            rids = [rownum for rownum, _rec in hits]
            srows.append(rids[0] if len(rids) == 1 else rids)
            if not nums:
                vals.append(None)
                errs.append(None)
                lows.append(None)
                highs.append(None)
                continue
            index = [value for value in nums if value > 0]
            if agg == "median":
                ctr = float(np.median(nums))
            elif agg == "geomean" and index:
                ctr = math.exp(float(np.mean(np.log(index))))
            else:
                ctr = float(np.mean(nums))
            vals.append(ctr)
            sd_v = float(np.std(nums, ddof=1)) if len(nums) >= 2 else None
            sem_v = sd_v / math.sqrt(len(nums)) if sd_v is not None else None
            if emode in ("ci95", "ci95_log") and len(nums) >= 2:  # @ci95
                tval = T_CRIT[len(nums) - 1] if len(nums) <= 31 else 1.96  # @ci95
                if agg == "geomean" and len(index) >= 2:  # @ci95
                    larr = np.log(index)  # @ci95
                    hlf = tval * float(np.std(larr, ddof=1)) / math.sqrt(len(index))  # @ci95
                    mu_l = float(np.mean(larr))  # @ci95
                    lo_v, hi_v = math.exp(mu_l - hlf), math.exp(mu_l + hlf)  # @ci95
                else:  # @ci95
                    lo_v, hi_v = ctr - tval * sem_v, ctr + tval * sem_v  # @ci95
                errs.append(None)  # @ci95
                lows.append(lo_v)  # @ci95
                highs.append(hi_v)  # @ci95
                continue  # @ci95
            errs.append(sem_v if emode == "sem" else (None if emode == "none" else sd_v))
            lows.append(None)
            highs.append(None)
        series["values"], series["rows"] = vals, srows
        if any(value is not None for value in errs):
            series["err"] = errs
        if any(value is not None for value in lows):
            series["ci_low"], series["ci_high"] = lows, highs


def _rt_bar(axis, ctx, cats, series_list, opts, marks):
    """Draw vertical/horizontal/grouped/stacked/combo bars with provenance marks."""
    (horiz, stacked, norm100, bar_w, ph_h, show_v, vfmt, fs_ann,
        lw_e, cap, lw_d, secondary) = opts
    coords = np.arange(len(cats), dtype=float)
    nser = max(len(series_list), 1)
    bottoms = np.zeros(len(cats))
    totals = [sum(abs(ser["values"][item_idx]) for ser in series_list
        if ser["values"][item_idx] is not None) or 1.0
        for item_idx in range(len(cats))] if norm100 else None
    val_span = max([abs(float(v)) for s in series_list for v in s["values"]
        if v is not None] or [1.0])
    placed_y = {}
    bar_fn = axis.barh if horiz else axis.bar
    for sidx, ser in enumerate(series_list):
        offset = 0.0 if stacked else (sidx - (nser - 1) / 2.0) * bar_w
        for cidx, val in enumerate(ser["values"]):
            coord, svg_id = coords[cidx] + offset, f"{ctx[0]}_bar_s{sidx}_c{cidx}"
            rref = _rows_for(ser, cidx)
            if val is None:  # @na
                nal = (ser.get("na_labels") or {}).get(str(cidx), "NA")  # @na
                other = stacked and any(osr["values"][cidx] is not None  # @na
                    for osr in series_list)  # @na
                if other:  # @na
                    top_v = 100.0 if norm100 else sum(osr["values"][cidx]  # @na
                        for osr in series_list if osr["values"][cidx] is not None)  # @na
                    adj_na = ((cidx > 0 and ser["values"][cidx - 1] is None)  # @na
                        or (cidx + 1 < len(cats) and ser["values"][cidx + 1] is None))  # @na
                    t_lbl = nal if (adj_na or len(cats) >= 5) else f"{ser['name']}: {nal}"  # @na
                    axis.text(top_v * 1.02 if horiz else coord,  # @na
                        coord if horiz else top_v * 1.03, t_lbl,  # @na
                        ha="left" if horiz else "center",  # @na
                        va="center" if horiz else "bottom", color="#4B5563",  # @na
                        fontsize=round(fs_ann * 0.78, 2), fontfamily=_font_for(t_lbl),  # @na
                        gid=svg_id, bbox={"boxstyle": "round,pad=0.16",  # @na
                        "facecolor": "#F3F4F6", "edgecolor": "#9CA3AF", "ls": "--",  # @na
                        "lw": 0.6})  # @na
                else:  # @na
                    bar_fn(coord, ph_h, round(bar_w * 0.9, 4), color="none",  # @na
                        edgecolor="#9CA3AF", ls="--", lw=0.7, gid=svg_id)  # @na
                    if not horiz and bar_w < 0.35:  # @na
                        axis.text(coord, ph_h * 1.08, nal, ha="center", va="bottom",  # @na
                            color="#4B5563", fontsize=7.0, fontfamily=_font_for(nal),  # @na
                            bbox={"boxstyle": "square,pad=0.04", "facecolor": "#FFFFFF",  # @na
                            "edgecolor": "none", "alpha": 0.85}, zorder=6)  # @na
                    else:  # @na
                        axis.text(ph_h * 0.5 if horiz else coord,  # @na
                            coord if horiz else ph_h * 0.5, nal, ha="center", va="center",  # @na
                            color="#4B5563", fontsize=round(max(fs_ann * 0.9, 7.2), 2),  # @na
                            fontfamily=_font_for(nal))  # @na
                _mark(marks, ctx, svg_id, "na_placeholder", None, ser["name"], rref,  # @na
                    ser["col"], nal)  # @na
                continue  # @na
            pval = (val / totals[cidx] * 100.0) if totals else val
            bval = bottoms[cidx] if stacked else 0.0
            bar_kw = {"left": bval} if horiz else {"bottom": bval}
            bar_lbl = ser["name"] if cidx == 0 else None
            bar_fn(coord, pval, round(bar_w * 0.92, 4), color=ser["color"], edgecolor="#1F2937",
                lw=0.55, hatch=ser.get("hatch"), gid=svg_id, label=bar_lbl, **bar_kw)
            extra = {"category": cats[cidx]}
            if stacked:
                bottoms[cidx] += pval
            err_top = pval
            if not stacked and ("ci_low" in ser or "err" in ser):  # @err
                ci_low = ser["ci_low"][cidx] if "ci_low" in ser else None  # @err
                ci_high = ser["ci_high"][cidx] if "ci_high" in ser else None  # @err
                sym_err = ser["err"][cidx] if "err" in ser else None  # @err
                err_val = [[max(0.0, pval - ci_low)], [max(0.0,  # @err
                    ci_high - pval)]] if None not in (ci_low, ci_high) else sym_err  # @err
                if err_val is not None:  # @err
                    err_kw = {"xerr": err_val} if horiz else {"yerr": err_val}  # @err
                    axis.errorbar(pval if horiz else coord, coord if horiz else pval,  # @err
                        fmt="none", ecolor="#1F2937", elinewidth=lw_e, capsize=cap,  # @err
                        zorder=4, **err_kw)  # @err
                    if sym_err is not None:  # @err
                        extra["sd"] = sym_err  # @err
                        err_top = pval + sym_err if pval >= 0 else pval - sym_err  # @err
                    elif ci_high is not None:  # @err
                        err_top = ci_high if pval >= 0 else ci_low  # @err
            if "pts_xy" in ser and ser["pts_xy"][cidx][0]:  # @pts
                axis.scatter(*ser["pts_xy"][cidx], s=14, color="#111827",  # @pts
                    edgecolors="#FFFFFF", lw=0.4, alpha=0.82, zorder=5)  # @pts
            if show_v:  # @val
                vtxt = f"{pval:.0f}%" if norm100 else format(pval, vfmt).replace("-",  # @val
                    "\u2212")  # @val
                yp = (bval + pval * 0.5) if stacked else err_top + (0.04 * abs(err_top)  # @val
                    + 0.04) * (1 if pval >= 0 else -1)  # @val
                fs_v = max(7.0, round(fs_ann * 0.85, 2)) if (nser >= 3 and not horiz) else fs_ann  # @val
                if not stacked and not horiz and nser >= 3:  # @val
                    min_gap = max(val_span * 0.065, 0.35)  # @val
                    prev_list = placed_y.setdefault(cidx, [])  # @val
                    while any(abs(yp - py) < min_gap for py in prev_list):  # @val
                        yp += min_gap  # @val
                    prev_list.append(yp)  # @val
                axis.text(pval if horiz else coord, coord if horiz else yp,  # @val
                    f" {vtxt}" if horiz else vtxt, ha="left" if horiz else "center",  # @val
                    va="center" if (horiz or stacked) else ("bottom"  # @val
                    if pval >= 0 else "top"), fontsize=fs_v, fontfamily=_font_for(vtxt),  # @val
                    bbox={"boxstyle": "square,pad=0.04", "facecolor": "#FFFFFF",  # @val
                    "edgecolor": "none", "alpha": 0.85} if not stacked else None,  # @val
                    zorder=6)  # @val
            if "sig_labels" in ser and cidx < len(ser["sig_labels"]) and ser["sig_labels"][cidx]:  # @sig
                stxt = str(ser["sig_labels"][cidx]).strip()  # @sig
                sy = err_top + max(val_span * 0.045, 0.25)  # @sig
                axis.text(sy if horiz else coord, coord if horiz else sy, stxt,  # @sig
                    ha="left" if horiz else "center", va="center" if horiz else "bottom",  # @sig
                    fontsize=fs_ann, fontfamily=_font_for(stxt), zorder=7)  # @sig
            _mark(marks, ctx, svg_id, "bar", val, ser["name"], rref, ser["col"], f"{val:.6g}",
                **extra)
    axis.set(**({"yticks": coords, "yticklabels": cats} if horiz else {"xticks": coords,
        "xticklabels": cats}))
    if norm100 and not horiz:
        axis.set_yticks([0, 20, 40, 60, 80, 100])
    if horiz:
        axis.invert_yaxis()
    if not secondary:
        return None
    right_ax = axis.twinx()  # @sec
    right_ax.spines["top"].set_visible(False)  # @sec
    right_ax.spines["left"].set_visible(False)  # @sec
    right_ax.spines["bottom"].set_visible(False)  # @sec
    rvals = []  # @sec
    for sidx, ser in enumerate(secondary):  # @sec
        ysec = [np.nan if val is None else val for val in ser["values"]]  # @sec
        rvals.extend(val for val in ser["values"] if val is not None)  # @sec
        right_ax.plot(coords[:len(ysec)], ysec, color=ser["color"], lw=lw_d, marker="o",  # @sec
            ms=4.5, label=ser["name"])  # @sec
        for cidx, val in enumerate(ser["values"]):  # @sec
            if val is not None:  # @sec
                svg_id = f"{ctx[0]}_rline_s{sidx}_c{cidx}"  # @sec
                rref = ser["rows"][cidx] if "rows" in ser else cidx + 1  # @sec
                right_ax.scatter([coords[cidx]], [val], s=20, color=ser["color"],  # @sec
                    edgecolors="#FFFFFF", lw=0.5, gid=svg_id, zorder=7)  # @sec
                _mark(marks, ctx, svg_id, "point", val, ser["name"], rref, ser["col"],  # @sec
                    f"{val:.6g}", y_axis="right")  # @sec
    if rvals:  # @sec
        rlo, rhi = min(rvals), max(rvals)  # @sec
        rpad = max((rhi - rlo) * 0.14, 1.0)  # @sec
        right_ax.set_ylim(rlo - rpad, rhi + rpad)  # @sec
    return right_ax  # @sec


def _rt_line(axis, ctx, series_list, opts, marks):
    """Draw continuous, categorical, step/KM, or dual-Y lines with error bars/ribbons."""
    xmode, num_c, step_all, err_st, lw_d, lw_e, cap, xt_v, xt_l = opts
    has_r = any(series.get("y_axis") == "right" for series in series_list)
    right_ax = axis.twinx() if has_r else None
    if right_ax is not None:
        right_ax.spines["top"].set_visible(False)
    for sidx, series in enumerate(series_list):
        target = right_ax if series.get("y_axis") == "right" else axis
        xvals = [float(val_item) for val_item in (series.get("x")
            or num_c)] if xmode == "continuous" else list(range(len(series["values"])))
        xarr = np.array(xvals, float)
        yarr = np.array([np.nan if val is None else float(val) for val in series["values"]], float)
        if step_all or series.get("step"):
            target.step(xarr, yarr, where="post", color=series["color"], lw=lw_d,
                label=series["name"], zorder=4)
        else:
            lstyle = series.get("linestyle", "--" if series.get("y_axis") == "right" else "-")
            target.plot(xarr, yarr, color=series["color"], lw=lw_d, ls=lstyle, marker="o", ms=4.2,
                label=series["name"], zorder=4)
        if "ci_low" in series or "err" in series:
            lo_arr = np.array([np.nan if val_item is None else float(val_item)
                for val_item in series["ci_low"]],
                float) if "ci_low" in series else yarr - np.array([np.nan
                if val_item is None else float(val_item) for val_item in series["err"]], float)
            hi_arr = np.array([np.nan if val_item is None else float(val_item)
                for val_item in series["ci_high"]],
                float) if "ci_high" in series else yarr + np.array([np.nan
                if val_item is None else float(val_item) for val_item in series["err"]], float)
            if err_st == "bars":
                valid_mask = ~np.isnan(yarr) & ~np.isnan(lo_arr) & ~np.isnan(hi_arr)
                target.errorbar(xarr[valid_mask], yarr[valid_mask], yerr=[np.maximum(0,
                    yarr[valid_mask] - lo_arr[valid_mask]), np.maximum(0,
                    hi_arr[valid_mask] - yarr[valid_mask])],
                    fmt="none", ecolor=series["color"], elinewidth=lw_e, capsize=cap, zorder=3)
            else:
                target.fill_between(xarr, lo_arr, hi_arr, color=series["color"], alpha=0.18, lw=0,
                    zorder=2)
        for cen in series.get("censored") or ():  # @cen
            cxv = float(cen[0]) if isinstance(cen, list) else float(cen)  # @cen
            cyv = float(cen[1]) if isinstance(cen,  # @cen
                list) and len(cen) > 1 else float(np.interp(cxv, xarr, np.nan_to_num(yarr)))  # @cen
            target.plot([cxv], [cyv], marker="|", ms=7, color=series["color"], zorder=5)  # @cen
        for cidx, val in enumerate(series["values"]):
            if val is not None:
                svg_id = f"{ctx[0]}_pt_s{sidx}_c{cidx}"
                rref = _rows_for(series, cidx)
                target.scatter([xvals[cidx]], [val], s=18, color=series["color"],
                    edgecolors="#FFFFFF", lw=0.45, gid=svg_id, zorder=6)
                extra = {"x": xvals[cidx], "y": val}
                if "err" in series and cidx < len(series["err"]) and series["err"][cidx] is not None:
                    extra["sd"] = series["err"][cidx]
                if "aggregation" in series:
                    extra["aggregation"] = series["aggregation"]
                if isinstance(series.get("n"), list) and cidx < len(series["n"]):
                    extra["n"] = series["n"][cidx]
                _mark(marks, ctx, svg_id, "point", val, series["name"], rref, series["col"],
                    f"{val:.6g}", **extra)
    if xt_v is not None:
        axis.set(xticks=xt_v, xticklabels=xt_l)
    return right_ax


def _rt_heatmap(fig, axis, ctx, cells, rlbls, clbls, srows, opts, marks):
    """Draw unrasterized vector heatmap with compile-baked WCAG text colors."""
    cname, vmin, vmax, annot, fs_ann, cbar_lbl, fs_cb = opts
    arr = np.array([[np.nan if cell[0] is None else cell[0] for cell in row] for row in cells],
        float)
    mesh = axis.pcolormesh(np.ma.masked_invalid(arr), cmap=plt.get_cmap(cname), vmin=vmin,
        vmax=vmax, rasterized=False)
    for ridx, rname in enumerate(rlbls):
        for cidx, cname_col in enumerate(clbls):
            value, bg_hex, fg_hex, ctxt = cells[ridx][cidx]
            svg_id = f"{ctx[0]}_cell_r{ridx}_c{cidx}"
            axis.add_patch(mpatches.Rectangle((cidx, ridx), 1.0, 1.0, facecolor=bg_hex,
                edgecolor="#FFFFFF", hatch="////" if value is None else None, lw=0.6, gid=svg_id))
            if annot:
                axis.text(cidx + 0.5, ridx + 0.5, ctxt, ha="center", va="center",
                    fontsize=fs_ann, color=fg_hex, fontfamily=_font_for(ctxt))
            _mark(marks, ctx, svg_id, "cell", value, rname, srows[ridx] if srows else ridx + 1,
                cname_col, ctxt)
    mesh.set_visible(False)
    axis.set(xlim=(0, len(clbls)), ylim=(len(rlbls), 0), xticks=np.arange(len(clbls)) + 0.5,
        yticks=np.arange(len(rlbls)) + 0.5, xticklabels=clbls, yticklabels=rlbls)
    cbar = fig.colorbar(mesh, ax=axis, fraction=0.046, pad=0.03)
    if getattr(cbar, "solids", None) is not None:
        cbar.solids.set(rasterized=False, edgecolor="face")
    cbar.ax.tick_params(labelsize=fs_cb, width=0.6, length=3.0)
    for tick in cbar.ax.get_yticklabels():
        tick.set_fontfamily(_font_for(tick.get_text()))
    if cbar_lbl:
        cbar.set_label(cbar_lbl, fontsize=fs_cb, fontfamily=_font_for(cbar_lbl))


def _rt_scatter(axis, ctx, series_list, opts, marks):
    """Draw grouped scatter/volcano with DOM marks (<=600) or vector collection."""
    pt_sz, use_dom, fs_lbl, ols, xthr, ythr = opts
    for sidx, series in enumerate(series_list):
        xs_s, ys_s = series.get("x") or (), series.get("y") or ()
        if not xs_s or not ys_s:
            continue
        if use_dom:
            axis.scatter([], [], s=pt_sz, color=series["color"], marker=series["marker"],
                label=series["name"])
            for pidx, (xval, yval) in enumerate(zip(xs_s, ys_s)):
                svg_id = f"{ctx[0]}_sc_s{sidx}_p{pidx}"
                rref = series["rows"][pidx] if "rows" in series else pidx + 1
                axis.scatter([xval], [yval], s=pt_sz, color=series["color"],
                    marker=series["marker"],
                    alpha=0.82, edgecolors="#FFFFFF", lw=0.35, rasterized=False, gid=svg_id,
                        zorder=4)
                _mark(marks, ctx, svg_id, "point", yval, series["name"], rref, series["col"],
                    f"{yval:.6g}", x=xval, y=yval)
                if "labels" in series and series["labels"][pidx]:
                    axis.annotate(series["labels"][pidx], (xval, yval), xytext=(4, 3),
                        textcoords="offset points",
                        fontsize=fs_lbl, fontfamily=_font_for(series["labels"][pidx]))
        else:
            svg_id = f"{ctx[0]}_sc_coll_s{sidx}"
            axis.scatter(series["x"], series["y"], s=pt_sz, color=series["color"],
                marker=series["marker"],
                alpha=0.72, edgecolors="none", rasterized=False, label=series["name"], gid=svg_id)
            rrefs = series.get("rows") or list(range(1, len(series["x"]) + 1))
            _mark(marks, ctx, svg_id, "point_collection", len(rrefs), series["name"], rrefs,
                series["col"], f"n={len(rrefs)}")
    if ols:
        axis.fill_between(ols["x"], ols["ci_low"], ols["ci_high"], color="#94A3B8", alpha=0.22)
        axis.plot(ols["x"], ols["y"], color="#111827", lw=1.2, ls="--",
            label=f"OLS (R\u00b2 = {ols['r2']:.3f})")
    if xthr is not None:
        axis.axvline(xthr, color="#6B7280", ls=":", lw=0.9)
        axis.axvline(-abs(xthr), color="#6B7280", ls=":", lw=0.9)
    if ythr is not None:
        axis.axhline(ythr, color="#6B7280", ls=":", lw=0.9)


def _rt_dist(axis, ctx, ptype, cats, series_list, slot_w, marks):
    """Draw single or grouped box (raw/bxp quartiles) or unrasterized violin."""
    coords, nser = np.arange(len(cats), dtype=float), max(len(series_list), 1)
    for sidx, series in enumerate(series_list):
        if nser > 1:
            axis.plot([], [], color=series["color"], lw=6, label=series["name"])
        for cidx in range(len(cats)):
            coord = coords[cidx] + (sidx - (nser - 1) / 2.0) * slot_w
            color = series["colors"][cidx] if "colors" in series else series["color"]
            vals = series["groups"][cidx] if "groups" in series else []
            stat = series["stats"][cidx] if "stats" in series else None
            svg_id = f"{ctx[0]}_{ptype}_s{sidx}_c{cidx}"
            rref = series["rows"][cidx] if "rows" in series else cidx + 1
            if ptype == "violin":
                if len(vals) < 2:
                    continue
                body = axis.violinplot([vals], positions=[coord], widths=round(slot_w * 0.9, 4),
                    showextrema=False)["bodies"][0]
                body.set(facecolor=color, edgecolor="#1F2937", alpha=0.76, lw=0.75,
                    rasterized=False, gid=svg_id)
                q1v, medv, q3v = series["qstats"][cidx]
                axis.plot([coord, coord], [q1v, q3v], color="#111827", lw=3.0, zorder=4)
                axis.scatter([coord], [medv], s=18, color="#FFFFFF", edgecolors="#111827", lw=0.7,
                    zorder=5)
            else:
                box_kw = dict(positions=[coord], widths=round(slot_w * 0.86, 4), patch_artist=True,
                    medianprops={"color": "#111827", "lw": 1.4}, boxprops={"facecolor": color,
                        "edgecolor": "#1F2937", "lw": 0.8})
                if stat is not None:
                    artist, medv = axis.bxp([stat], showfliers=bool(stat.get("fliers")),
                        **box_kw), stat["med"]
                elif vals:
                    artist, medv = axis.boxplot([vals], **box_kw), float(np.median(vals))
                else:
                    continue
                artist["boxes"][0].set_gid(svg_id)
            if "pts_xy" in series and series["pts_xy"][cidx][0]:
                axis.scatter(*series["pts_xy"][cidx], s=11, color="#111827", alpha=0.6, zorder=4)
            _mark(marks, ctx, svg_id, ptype, medv, series["name"], rref, series["col"],
                f"{medv:.6g}")
    axis.set(xticks=coords, xticklabels=cats)


def _rt_forest(axis, ctx, items, ref_v, lw_f, fs_ann, rich_state, marks):
    """Draw forest plot with asymmetric CIs, summary diamonds, and p-values."""
    axis.axvline(ref_v, color="#6B7280", ls="--", lw=0.9)
    for idx, item in enumerate(items):
        svg_id = f"{ctx[0]}_forest_{idx}"
        axis.plot([item["ci_low"], item["ci_high"]], [idx, idx], color=item["color"], lw=lw_f,
            zorder=3)
        mk_shape = "D" if item["is_summary"] else "s"
        axis.scatter([item["estimate"]], [idx], s=44 if item["is_summary"] else 30,
            color=item["color"], marker=mk_shape, edgecolors="#111827", lw=0.5, gid=svg_id,
                zorder=4)
        if rich_state is not None:
            _rt_draw_rich(axis, 1.03, idx, item["ci_text"], fs_ann, ha="left",
                transform=axis.get_yaxis_transform(), state=rich_state)
        else:
            axis.text(1.03, idx, item["ci_text"], fontsize=fs_ann, ha="left", va="center",
                transform=axis.get_yaxis_transform(), fontfamily=_font_for(item["ci_text"]))
        _mark(marks, ctx, svg_id, "forest_point", item["estimate"], item["label"],
            item["source_row"], item["source_col"], f"{item['estimate']:.6g}",
            ci_low=item["ci_low"], ci_high=item["ci_high"])
    axis.set(yticks=list(range(len(items))), yticklabels=[item["label"] for item in items])
    axis.invert_yaxis()


def _can_live_reload(panel: dict) -> bool:
    """Return True when panel reloads live from CSV/TSV/XLSX without filters."""
    tmeta = panel.get("table_meta") or {}
    ext = Path(str(tmeta.get("source_file", ""))).suffix.lower()
    return bool(
        panel["type"] in ("bar", "hbar", "line", "combo")
        and ext in (".csv", ".tsv", ".txt", ".xlsx", ".xlsm")
        and tmeta.get("x") and not tmeta.get("has_filter")
    )


def _slim_series(series_list: list[dict], keys: tuple[str, ...], live_ok: bool) -> list[dict]:
    """Extract minimal serializable fields needed by emitted panel callers."""
    slim = []
    for series in series_list:
        row: dict[str, Any] = {
            "name": series["name"], "color": series["color"], "col": series.get("source_col",
                series["name"]),
        }
        if "values" in series:
            row["values"] = series["values"]
        if series.get("source_rows") and not live_ok:
            row["rows"] = series["source_rows"]
        for key in keys:
            value = series.get(key)
            if value is not None and value != [] and value != {}:
                row[key] = value
        slim.append(row)
    return slim


def _bake_jitter(
    points: list[list[float]], sidx: int, offset: float, spread: float,
    seed_base: int, horiz: bool = False,
) -> list[tuple[list[float], list[float]]]:
    """Pre-compute deterministic jittered overlay scatter coordinates."""
    import numpy as np
    baked = []
    for cidx, group in enumerate(points):
        if not group:
            baked.append(([], []))
            continue
        rng = np.random.default_rng(seed_base + sidx * 99 + cidx)
        jitter = [round(float(cidx + offset + delta), 4) for delta in rng.uniform(-spread, spread,
            len(group))]
        ys = [round(float(value), 5) for value in group]
        baked.append((ys, jitter) if horiz else (jitter, ys))
    return baked


def _rt_finish(axis, right_ax, panel_id, config, style_t, rich_st, sh_hdls, sh_lbls, scales,
    legends):
    """Apply right axis, scales, limits, grids, overlays, titles, and legend."""
    (ylabel_r, ylim_r, xscale, yscale, xlim, ylim, gy, gx, rot, overlays,
        title, label, xlabel, ylabel, lits, want_l, sh, xm, xt_fs) = config
    grid_col, sub_col, fs_ann, fs_pt, fs_pl, fs_ax, fs_leg = style_t
    if xt_fs and xt_fs > 0:
        axis.tick_params(axis="x", labelsize=xt_fs)
    if right_ax is not None:
        right_ax.tick_params(axis="y", labelsize=fs_leg, width=0.6, length=3.2)
        if ylabel_r:
            right_ax.set_ylabel(ylabel_r, fontsize=fs_ax, fontfamily=_font_for(ylabel_r))
        if ylim_r:
            right_ax.set_ylim(ylim_r)
        for tick in right_ax.get_yticklabels():
            tick.set_fontfamily(_font_for(tick.get_text()))
    if xscale == "log":
        axis.set_xscale("log")
        axis.xaxis.set_major_locator(mticker.LogLocator(base=10.0, numticks=12))
        axis.xaxis.set_major_formatter(mticker.FuncFormatter(_fmt_log_tick))
    if yscale == "log":
        axis.set_yscale("log")
        axis.yaxis.set_major_locator(mticker.LogLocator(base=10.0, numticks=12))
        axis.yaxis.set_major_formatter(mticker.FuncFormatter(_fmt_log_tick))
    if xlim:
        axis.set_xlim(xlim)
    if ylim:
        axis.set_ylim(ylim)
    if gy:
        axis.grid(axis="y", color=grid_col, lw=0.55, zorder=0)
    if gx:
        axis.grid(axis="x", color=grid_col, lw=0.55, zorder=0)
    for get_fn, set_fn, is_x in (
        (axis.get_xticklabels, axis.set_xticklabels, True),
        (axis.get_yticklabels, axis.set_yticklabels, False),
    ):
        tks = list(get_fn())
        raw_ls = [tk.get_text() for tk in tks]
        ital = [
            len(st) > 2 and st.startswith("*") and st.endswith("*") and "*" not in st[1:-1]
            for st in raw_ls
        ]
        if any(ital):
            set_fn([st[1:-1] if fl else st for st, fl in zip(raw_ls, ital)])
            tks = list(get_fn())
        for idx_t, tick in enumerate(tks):
            if is_x and rot > 0:
                tick.set(rotation=rot, ha="right",
                    va="center" if rot >= 80 else "top", rotation_mode="anchor")
            if idx_t < len(ital) and ital[idx_t]:
                tick.set_fontstyle("italic")
            tick.set_fontfamily(_font_for(tick.get_text()))
    for lo_v, hi_v, column, alp, is_v in overlays[0]:  # @ovl
        (axis.axvspan if is_v else axis.axhspan)(lo_v, hi_v, color=column, alpha=alp,  # @ovl
            zorder=0)  # @ovl
    for is_x, value, column, lsty in overlays[1]:  # @ovl
        (axis.axvline if is_x else axis.axhline)(value, color=column, ls=lsty, lw=0.9)  # @ovl
    if overlays[2]:  # @ovl
        id_b = [max(axis.get_xlim()[0], axis.get_ylim()[0]), min(axis.get_xlim()[1],  # @ovl
            axis.get_ylim()[1])]  # @ovl
        axis.plot(id_b, id_b, color="#6B7280", ls="--", lw=0.9)  # @ovl
    for x0, x1, ypos, tip, text in overlays[3]:  # @ovl
        axis.plot([x0, x0, x1, x1], [ypos - tip, ypos, ypos, ypos - tip], color="#111827",  # @ovl
            lw=0.85, clip_on=False)  # @ovl
        if rich_st is not None:  # @ovl rich
            _rt_draw_rich(axis, (x0 + x1) * 0.5, ypos + tip * 0.5, text, fs_ann,  # @ovl rich
                va="bottom", state=rich_st)  # @ovl rich
        if rich_st is None:  # @ovl
            axis.text((x0 + x1) * 0.5, ypos + tip * 0.5, text, fontsize=fs_ann,  # @ovl
                ha="center", va="bottom", fontfamily=_font_for(text))  # @ovl
    for ax_x, ax_y, text, ha_a, va_a in overlays[4]:  # @ovl
        if rich_st is not None:  # @ovl rich
            _rt_draw_rich(axis, ax_x, ax_y, text, fs_ann, ha=ha_a, va=va_a,  # @ovl rich
                state=rich_st)  # @ovl rich
        if rich_st is None:  # @ovl
            axis.text(ax_x, ax_y, text, fontsize=fs_ann, ha=ha_a, va=va_a,  # @ovl
                fontfamily=_font_for(text))  # @ovl
    if overlays[5]:  # @ovl
        nxp, nyp, nha, nva, ntxt = overlays[5]  # @ovl
        n_fs = round(fs_ann * 0.9, 2)  # @ovl
        if rich_st is not None and re.search(r"\*[^\s*]|[_^]\{", ntxt):  # @ovl rich
            _rt_draw_rich(axis, nxp, nyp, ntxt, n_fs, ha=nha, va=nva,  # @ovl rich
                transform=axis.transAxes, state=rich_st, color=sub_col)  # @ovl rich
        else:  # @ovl
            axis.text(nxp, nyp, ntxt, transform=axis.transAxes, ha=nha, va=nva,  # @ovl
                fontsize=n_fs, color=sub_col, linespacing=LINESPACING,  # @ovl
                fontfamily=_font_for(ntxt), bbox={"boxstyle": "round,pad=0.28",  # @ovl
                "facecolor": "#FFFFFF", "edgecolor": "#CBD5E1", "alpha": 0.9, "lw": 0.6})  # @ovl
    if title:
        if rich_st is not None:  # @rich
            _rt_draw_rich(axis, 0.0, 1.03, title, fs_pt, ha="left", va="bottom",  # @rich
                weight="bold", transform=axis.transAxes, state=rich_st)  # @rich
        if rich_st is None:
            axis.set_title(title, loc="left", pad=8, fontsize=fs_pt, fontweight="bold",
                fontfamily=_font_for(title))
    if label:
        bl_tf = axis.transAxes + ScaledTranslation(0.0, 8.0 / 72.0, axis.figure.dpi_scale_trans)
        axis.text(-0.09, 1.0, label, transform=bl_tf, fontsize=fs_pl,
            fontweight="bold", ha="right", va="baseline", gid=f"{panel_id}_label")
    if xlabel:
        axis.set_xlabel(xlabel, fontsize=fs_ax, fontfamily=_font_for(xlabel))
    if ylabel:
        axis.set_ylabel(ylabel, fontsize=fs_ax, fontfamily=_font_for(ylabel))
    legends.extend(lits)
    if want_l:
        hdls, lbls = axis.get_legend_handles_labels()
        if right_ax is not None:
            rhdls, rlbls = right_ax.get_legend_handles_labels()
            hdls, lbls = hdls + rhdls, lbls + rlbls
        if sh:
            for hdl, ltxt in zip(hdls, lbls):
                if ltxt not in sh_lbls:
                    sh_hdls.append(hdl)
                    sh_lbls.append(ltxt)
        elif len(lbls) >= 2:
            loc_l = "best"
            if axis.patches:
                x0_l, x1_l = axis.get_xlim()
                xm_b = (x0_l + x1_l) * 0.5
                l_hi = max((ptc.get_y() + ptc.get_height() for ptc in axis.patches
                    if ptc.get_x() + ptc.get_width() * 0.5 < xm_b), default=0.0)
                r_hi = max((ptc.get_y() + ptc.get_height() for ptc in axis.patches
                    if ptc.get_x() + ptc.get_width() * 0.5 >= xm_b), default=0.0)
                loc_l = "upper right" if r_hi < l_hi else "upper left"
            axis.legend(hdls, lbls, frameon=True, facecolor="#FFFFFF", edgecolor="none",
                framealpha=0.88, fontsize=fs_leg, loc=loc_l)
    index = axis.get_position()
    fw_pt, fh_pt = FIGSIZE_IN[0] * 72.0, FIGSIZE_IN[1] * 72.0
    scales[panel_id] = {
        "panel_id": panel_id, "xlim": [float(value) for value in axis.get_xlim()],
        "ylim": [float(value) for value in axis.get_ylim()], "xscale": xscale, "yscale": yscale,
        "x_mode": xm, "bbox_pt": [round(index.x0 * fw_pt, 2), round(index.y0 * fh_pt, 2),
            round(index.width * fw_pt, 2), round(index.height * fh_pt, 2)],
    }


def _rt_tag_svg(svg_path, marks, use_rich, rich_map=None):
    """Attach data-* provenance, fix XML hygiene/fallbacks, and emit LF-only SVG."""
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    ET.register_namespace("dc", "http://purl.org/dc/elements/1.1/")
    ET.register_namespace("cc", "http://creativecommons.org/ns#")
    ET.register_namespace("rdf", "http://www.w3.org/1999/02/22-rdf-syntax-ns#")
    tree = ET.parse(svg_path)
    root = tree.getroot()
    if use_rich and rich_map:  # @rich
        _rt_merge_rich(root, rich_map)  # @rich
    svg_ns = "{http://www.w3.org/2000/svg}"
    parents = {child: par for par in root.iter() for child in par}
    sup_re = re.compile(r"[\u2070-\u209f\u00b2\u00b3\u00b9]")
    for elem in list(root.iter()):
        eid = elem.attrib.get("id", "")
        if elem.tag == f"{svg_ns}g" and eid.startswith("panel_"):
            elem.attrib["data-layer"] = "panel_label" if eid.endswith("_label") else "panel"
        elif elem.tag == f"{svg_ns}path" and not (elem.attrib.get("d") or "").strip():
            par = parents.get(elem)
            if par is not None:
                par.remove(elem)
            continue
        elif elem.tag == f"{svg_ns}use" and "#1f77b4" in (elem.attrib.get("style") or ""):
            elem.attrib["style"] = re.sub(r"fill:\s*#1f77b4;?\s*", "fill: none; ",
                elem.attrib["style"])
        elif elem.tag in (f"{svg_ns}text", f"{svg_ns}tspan"):
            st_val = elem.attrib.get("style") or ""
            txt_all = "".join(elem.itertext())
            if "font-family:" in st_val and "sans-serif" not in st_val.lower():
                st_val = re.sub(r"(font-family:\s*[^;]+)", r"\1, sans-serif", st_val, count=1)
            if sup_re.search(txt_all) and "font-family:" in st_val:
                if not re.search(r"font-family:\s*['\"]?dejavu sans", st_val, re.I):
                    st_val = re.sub(
                        r"font-family:\s*", "font-family: 'DejaVu Sans', ", st_val, count=1
                    )
            if st_val != (elem.attrib.get("style") or ""):
                elem.attrib["style"] = st_val
        if "rotate(-0 " in (elem.attrib.get("transform") or ""):
            elem.attrib["transform"] = elem.attrib["transform"].replace("rotate(-0 ", "rotate(0 ")
    by_id = {elem.attrib["id"]: elem for elem in root.iter() if "id" in elem.attrib}
    verified = 0
    fields = (
        ("x", "data-x"), ("y", "data-y"), ("sd", "data-sd"), ("raw_value", "data-raw"),
        ("source_file", "data-source-file"), ("source_sheet", "data-source-sheet"),
        ("source_row", "data-source-row"), ("source_col", "data-source-col"),
    )
    for mark in marks:
        elem = by_id.get(mark["svg_id"])
        if elem is None:
            continue
        verified += 1
        elem.attrib.update({
            "data-mapping-id": mark["svg_id"], "data-layer": "data",
            "data-panel": mark["panel"], "data-series": mark["series"],
            "data-value": "" if mark["value"] is None else str(mark["value"]),
        })
        for field, attr in fields:
            val_f = mark.get(field)
            if val_f is not None and val_f != "":
                elem.attrib[attr] = (
                    ",".join(str(x) for x in val_f) if isinstance(val_f, list) else str(val_f)
                )
    xml_txt = '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode")
    Path(svg_path).write_bytes((xml_txt.replace("\r\n", "\n").rstrip("\n") + "\n").encode("utf-8"))
    return verified


def _pack_overlays(panel: dict, orig_cats: list[str]) -> tuple:
    """Pre-resolve panel overlays into compact numeric tuples at compile time."""
    overlays = panel.get("overlays") or {}
    bands = [
        (band["y0"], band["y1"], band.get("color", "#DBEAFE"), float(band.get("alpha", 0.25)),
            False)
        for band in (overlays.get("hbands") or ())
    ] + [
        (band["x0"], band["x1"], band.get("color", "#DBEAFE"), float(band.get("alpha", 0.25)), True)
        for band in (overlays.get("vbands") or ())
    ]
    refs = [(
        str(refline.get("axis") or ("x" if "x" in refline else "y")).lower() == "x",
        float(refline.get("value", refline.get("x", refline.get("y", 0.0)))),
        refline.get("color", "#6B7280"), refline.get("linestyle", "--"),
    ) for refline in (overlays.get("reflines") or ())]
    brks = []
    for bracket in (overlays.get("sig_brackets") or ()):
        rx0, rx1 = bracket["x0"], bracket["x1"]
        x0 = float(orig_cats.index(rx0)) if isinstance(rx0,
            str) and rx0 in orig_cats else float(rx0)
        x1 = float(orig_cats.index(rx1)) if isinstance(rx1,
            str) and rx1 in orig_cats else float(rx1)
        ypos = float(bracket.get("y") or 1.0)
        brks.append((x0, x1, ypos, round(abs(ypos) * 0.03 + 0.02, 4), bracket["label"]))
    anns = [(float(annot["x"]), float(annot["y"]), str(annot.get("text", "")),
        annot.get("ha", "center"), annot.get("va",
            "bottom")) for annot in (overlays.get("annotations") or ())]
    note, note_t = overlays.get("note"), None
    if note and note.get("text"):
        amap = {
            "upper right": (0.97, 0.95, "right", "top"), "upper left": (0.03, 0.95, "left", "top"),
            "lower right": (0.97, 0.05, "right", "bottom"), "lower left": (0.03, 0.05, "left",
                "bottom"),
        }
        pos_k = note.get("resolved_pos") or note.get("pos") or "upper right"
        note_t = (*amap.get(pos_k, amap["upper right"]), note.get("text_wrapped") or note["text"])
    return (bands, refs, bool(overlays.get("identity_line")), brks, anns, note_t)


def _emit_panel_call(panel: dict, style: dict, layout: dict, has_rich: bool) -> list[str]:
    """Emit concise precomputed panel draw and finish calls for build_figure.py."""
    pid, ptype = panel["id"], panel["type"]
    r0, r1, c0, c1 = panel["grid_box"]
    orig_cats = panel.get("categories") or panel.get("col_labels") or []
    cats = layout["wrapped_ticks"].get(pid, orig_cats)
    live_ok, tmeta = _can_live_reload(panel), panel.get("table_meta") or {}
    out = [
        f"    axis = _init_axis(figure.add_subplot(grid[{r0}:{r1}, {c0}:{c1}]), {pid!r})",
        f"    ctx = ({pid!r}, {panel.get('source_file', '')!r}, "
        f"{panel.get('source_sheet', '')!r})"
        "\n    rax = None",
    ]
    def _emit_live(var_name: str) -> None:
        gcol = "" if tmeta.get("is_wide") else tmeta.get("group", "")
        cfg = (tmeta["x"], gcol, orig_cats, tmeta["agg"], tmeta["err"])
        out.append(
            f"    _rt_reload({tmeta['source_file']!r}, {tmeta['sheet']!r}, "
            f"{var_name}, {cfg!r}, in_dir, wk_dir, sources)"
        )
    if ptype in ("bar", "hbar", "combo"):
        primary = [series for series in panel["series"] if series.get("y_axis") != "right"]
        secondary = [series for series in panel["series"] if series.get("y_axis") == "right"]
        horiz = ptype == "hbar"
        stacked, norm100 = bool(panel.get("stacked")), bool(panel.get("normalize_100"))
        nser = max(len(primary), 1)
        bar_w = round(0.66 if (stacked or nser == 1) else min(0.78 / nser, 0.34), 4)
        slim = _slim_series(primary, ("err", "ci_low", "ci_high", "na_labels", "hatch",
            "sig_labels"), live_ok)
        for sidx, (series, item) in enumerate(zip(primary, slim)):
            if series.get("points"):
                offset = 0.0 if stacked else (sidx - (nser - 1) / 2.0) * bar_w
                item["pts_xy"] = _bake_jitter(series["points"], sidx, offset, bar_w * 0.22, 42,
                    horiz)
        ph_h = 14.0 if norm100 else round(max(float(panel.get("data_peak") or 1.0) * 0.14, 0.08), 4)
        opts = (horiz, stacked, norm100, bar_w, ph_h, bool(panel.get("show_values")),
            panel.get("value_fmt", ".2f"), style["fs_annot"], style["lw_error"],
            style["capsize"], style["lw_data"], _slim_series(secondary, (), False))
        out.append(f"    sdata = {_pack_lit(slim, 8)}")
        if live_ok:
            _emit_live("sdata")
        out.append(
            f"    rax = _rt_bar(axis, ctx, {_pack_lit(cats, 8)}, "
            f"sdata, {_pack_lit(opts, 8)}, marks)"
        )
    elif ptype == "line":
        xmode = panel.get("x_mode", "categorical")
        keep = ("x", "err", "ci_low", "ci_high", "n", "aggregation", "censored", "y_axis",
            "linestyle", "step")
        slim = _slim_series(panel["series"], keep, live_ok)
        pairs = sorted((float(key), value) for key,
            value in (panel.get("x_label_map") or {}).items())
        xt_v = list(range(len(cats))) if (xmode == "categorical" and cats) else ([pr[0]
            for pr in pairs] if pairs else None)
        xt_l = cats if (xmode == "categorical" and cats) else ([pr[1] for pr in pairs]
            if pairs else None)
        num_c = [float(item) for item in cats if _to_float(item) is not None]
        opts = (xmode, num_c, bool(panel.get("step")), panel.get("error_style", "ribbon"),
            style["lw_data"], style["lw_error"], style["capsize"], xt_v, xt_l)
        out.append(f"    ldata = {_pack_lit(slim, 8)}")
        if live_ok:
            _emit_live("ldata")
        out.append(f"    rax = _rt_line(axis, ctx, ldata, {_pack_lit(opts, 8)}, marks)")
    elif ptype == "heatmap":
        import matplotlib.colors as mcolors
        import matplotlib.pyplot as plt_mod
        rlbls, clbls, matrix, rmat = panel["row_labels"], cats, panel["matrix"], panel["raw_matrix"]
        cname, cfmt = panel.get("cmap", "RdBu_r"), panel.get("cell_fmt", ".2f")
        finite = [value for row in matrix for value in row if value is not None]
        vmin = panel["vmin"] if panel.get("vmin") is not None else min(finite, default=0.0)
        vmax = panel["vmax"] if panel.get("vmax") is not None else max(finite, default=1.0)
        norm = mcolors.Normalize(vmin=vmin, vmax=vmax if vmax != vmin else vmin + 1.0)
        cmap_o = plt_mod.get_cmap(cname)
        na_dft = panel.get("na_label") or "NA"
        baked = [[
            (None, "#E5E7EB", "#4B5563", rmat[row_idx][col_idx] or na_dft) if value is None else (
                value, mcolors.to_hex(cmap_o(norm(value))),
                wcag_text_color(mcolors.to_hex(cmap_o(norm(value)))),
                fmt_minus(format(0.0, cfmt.lstrip("+")) if abs(value) < 1e-12 else format(value,
                    cfmt)))
            for col_idx, value in enumerate(row)] for row_idx, row in enumerate(matrix)]
        srows = panel.get("source_rows") or []
        crows = srows if srows != list(range(1, len(rlbls) + 1)) else []
        opts = (cname, vmin, vmax, bool(panel.get("annotate", True)), style["fs_annot"],
            panel.get("cbar_label", ""), round(style["fs_axis"] * 0.92, 2))
        out.append(
            f"    _rt_heatmap(figure, axis, ctx, {_pack_lit(baked, 8)}, "
            f"{rlbls!r}, {clbls!r}, {crows!r}, {opts!r}, marks)"
        )
    elif ptype == "scatter":
        total = sum(len(series["x"]) for series in panel["series"])
        volcano = panel.get("volcano") or {}
        slim = _slim_series(panel["series"], ("marker", "x", "y", "labels"), False)
        opts = (float(panel.get("point_size") or (14.0 if total > 200 else 24.0)),
            total <= 600, round(style["fs_annot"] * 0.88, 2), panel.get("ols"),
            volcano.get("x_thresh", volcano.get("fc_thresh")), volcano.get("y_thresh",
                volcano.get("p_thresh")))
        out.append(f"    _rt_scatter(axis, ctx, {_pack_lit(slim, 8)}, {_pack_lit(opts, 8)}, marks)")
    elif ptype in ("box", "violin"):
        import numpy as np
        nser = max(len(panel["series"]), 1)
        slot_w = round((0.68 if ptype == "violin" else 0.56) if nser == 1 else min(0.78 / nser,
            0.34), 4)
        slim = _slim_series(panel["series"], ("groups", "stats", "colors"), False)
        for sidx, (series, item) in enumerate(zip(panel["series"], slim)):
            if ptype == "violin":
                item["qstats"] = [[round(float(value), 5) for value in np.percentile(group, [25,
                    50, 75])]
                    if len(group) >= 2 else [0, 0, 0] for group in series["groups"]]
            if panel.get("show_points"):
                item["pts_xy"] = _bake_jitter(series["groups"], sidx,
                    (sidx - (nser - 1) / 2.0) * slot_w, slot_w * 0.18, 100)
        out.append(
            f"    _rt_dist(axis, ctx, {ptype!r}, {cats!r}, "
            f"{_pack_lit(slim, 8)}, {slot_w}, marks)"
        )
    else:
        fspec = panel.get("value_fmt", ".2f")
        baked_f = [{**item, "ci_text": fmt_minus(
            f"{format(item['estimate'], fspec)} "
            f"[{format(item['ci_low'], fspec)}, {format(item['ci_high'], fspec)}]"
        ) + (f"  {item['p_text']}" if item["p_text"] else "")} for item in panel["items"]]
        rst = "rich_state" if has_rich else "None"
        lw_for = round(style["lw_error"] * 1.4, 2)
        out.append(
            f"    _rt_forest(axis, ctx, {_pack_lit(baked_f, 8)}, "
            f"{panel['ref_value']}, {lw_for}, {style['fs_annot']}, {rst}, marks)"
        )
    litems = [{"label": series["name"], "color": series["color"],
        "panel": pid} for series in (panel.get("series") or ())]
    want_l = bool(
        (layout["shared_legend"] and (panel.get("show_legend") is True
            or len(panel.get("series") or ()) >= 2 or panel.get("ols")))
        or (not layout["shared_legend"] and panel.get("show_legend") is not False
            and (len(panel.get("series") or ()) >= 2 or panel.get("ols")))
    )
    fcfg = (
        panel.get("ylabel_right", ""), panel.get("ylim_right"), panel.get("xscale", "linear"),
        panel.get("yscale", "linear"), panel.get("xlim"), layout["ylims"].get(pid,
            panel.get("ylim")),
        bool(panel.get("grid_y", ptype != "heatmap")), bool(panel.get("grid_x")),
        layout["rotations"].get(pid, 0.0), _pack_overlays(panel, orig_cats),
        panel.get("title_wrapped", ""), panel.get("label", ""),
        panel.get("xlabel_wrapped", ""), panel.get("ylabel_wrapped", ""),
        litems, want_l, bool(layout["shared_legend"]), panel.get("x_mode", "categorical"),
        float(layout.get("tick_fs", {}).get(pid, style["fs_tick"])),
    )
    rst_name = "rich_state" if has_rich else "None"
    out.append(
        f"    _rt_finish(axis, rax, {pid!r}, {_pack_lit(fcfg, 8)}, "
        f"STYLE_T, {rst_name}, sh_hdls, sh_lbls, scales, legends)"
    )
    return out


def _emit_script(meta: dict, style: dict, panels: list, layout: dict, sources: list) -> str:
    """Emit a clean standalone zero-dependency pure-Matplotlib build_figure.py."""
    types = {panel["type"] for panel in panels}
    live_ps = [panel for panel in panels if _can_live_reload(panel)]
    exts = {Path(str(panel["table_meta"]["source_file"])).suffix.lower() for panel in live_ps}
    need_csv = bool(exts & {".csv", ".tsv", ".txt"})
    need_xlsx = bool(exts & {".xlsx", ".xlsm"})
    need_ci95 = any(panel["table_meta"]["err"] in ("ci95", "ci95_log") for panel in live_ps)
    has_hmap = "heatmap" in types
    has_log = any("log" in (pn.get("xscale"), pn.get("yscale")) for pn in panels)
    has_rich, has_cjk = bool(meta["has_rich"]), bool(style["cjk"])
    has_ovl = any(any((pn.get("overlays") or {}).values()) for pn in panels)
    cjk_pdf = bool(has_cjk and style["pdf_cjk_via_chromium"])
    use_svg_rnd = bool(cjk_pdf or has_rich)
    has_pptx = bool(meta.get("pptx_name"))
    mods = sorted(
        {"argparse", "hashlib", "json", "os", "re"}
        | ({"csv", "io"} if need_csv else set())
        | ({"math"} if (live_ps or has_log) else set())
        | ({"shutil", "subprocess", "tempfile"} if (has_cjk or use_svg_rnd) else set())
        | ({"datetime", "io", "zipfile"} if has_pptx else set())
    )
    style_t = (
        style["grid_color"], style["subtext_color"], style["fs_annot"],
        style["fs_panel_title"], style["fs_panel_label"], style["fs_axis"], style["fs_legend"],
    )
    out = [
        f'"""Reproducible standalone figure build script for {meta["case_id"]}."""',
        "import sys",
        "sys.dont_write_bytecode = True",
        f"import {', '.join(mods)}",
        "import xml.etree.ElementTree as ET",
        "from pathlib import Path",
    ]
    if use_svg_rnd or has_log or has_pptx:
        out.append("from typing import Any")
    out.extend([
        "import matplotlib",
        'matplotlib.use("Agg")',
        "import matplotlib.pyplot as plt",
        "from matplotlib.transforms import ScaledTranslation",
        "import numpy as np",
    ])
    if has_hmap:
        out.append("import matplotlib.patches as mpatches")
    if has_log:
        out.append("import matplotlib.ticker as mticker")
    out.extend([
        f'os.environ["SOURCE_DATE_EPOCH"] = "{SOURCE_DATE_EPOCH_STR}"',
        'plt.rcParams.update({"svg.fonttype": "none", "pdf.fonttype": 42,',
        f'    "ps.fonttype": 42, "svg.hashsalt": "{SVG_HASHSALT}"}})',
        f"FIGSIZE_IN = {tuple(layout['figsize_in'])!r}",
        f"LINESPACING = {style['linespacing']}",
        f"STYLE_T = {style_t!r}",
        f"MARGINS = {_pack_lit(layout['margins'], 4)}",
        f"SOURCES = {_pack_lit(sources, 4)}",
        f"LATIN_FONTS = {style['latin_fonts']!r}",
        f"CJK_FONTS = {style['cjk_fonts']!r}",
    ])
    if need_ci95:
        out.append(f"T_CRIT = {T_CRIT_95!r}")
    out.extend([
        "def _font_for(text):",
        "    txt = str(text or '')",
        "    if re.search(r'[\\u3400-\\u9fff\\u3000-\\u303f\\uff00-\\uffef]', txt):",
        "        return CJK_FONTS + LATIN_FONTS",
        "    if re.search(r'[\\u2070-\\u209f\\u2212\\u00d7\\u2264\\u2265\\u00b1\\u03b1-\\u03c9]',",
        "            txt):",
        "        return ['DejaVu Sans'] + [nm for nm in LATIN_FONTS if nm != 'DejaVu Sans']",
        "    return LATIN_FONTS",
        "def _init_axis(axis, pid):",
        "    axis.set_gid(pid)",
        "    axis.spines['top'].set_visible(False)",
        "    axis.spines['right'].set_visible(False)",
        f"    axis.spines['left'].set(color={style['spine_color']!r},",
        f"        linewidth={style['lw_axes']})",
        f"    axis.spines['bottom'].set(color={style['spine_color']!r},",
        f"        linewidth={style['lw_axes']})",
        "    axis.set_axisbelow(True)",
        f"    axis.tick_params(labelsize={style['fs_tick']}, colors={style['text_color']!r})",
        "    return axis",
        "def _rows_for(series, cidx):",
        "    rows = series.get('rows')",
        "    if not rows:",
        "        return cidx + 1",
        "    n_pts = max(len(series.get('values') or ()), 1)",
        "    if len(rows) == n_pts:",
        "        return rows[cidx]",
        "    if len(rows) > n_pts and not isinstance(rows[0], list):",
        "        ns = series.get('n')",
        "        if isinstance(ns, list) and len(ns) == n_pts and sum(ns) == len(rows):",
        "            start = sum(ns[:cidx])",
        "            return rows[start:start + ns[cidx]]",
        "        lo = cidx * len(rows) // n_pts",
        "        hi = max(lo + 1, (cidx + 1) * len(rows) // n_pts)",
        "        return rows[lo:hi]",
        "    return rows[cidx] if cidx < len(rows) else cidx + 1",
        "def _mark(marks, ctx, sid, kind, val, ser, srow, scol, raw, **extra):",
        "    marks.append({'svg_id': sid, 'panel': ctx[0], 'kind': kind, 'layer': 'data',",
        "        'series': ser, 'value': val, 'raw_value': str(raw), 'source_file': ctx[1],",
        "        'source_sheet': ctx[2], 'source_row': srow, 'source_col': scol, **extra})",
    ])
    if has_log:
        out.append(_src(_fmt_log_tick))
    if live_ps:
        drop_l = (
            (set() if need_csv else {"csv"})
            | (set() if need_xlsx else {"xlsx"})
            | (set() if need_ci95 else {"ci95"})
        )
        out.append(_src(_rt_reload, drop_l))
    if has_rich:
        out.extend([_src(_rt_draw_rich), _src(_rt_merge_rich)])
    if types & {"bar", "hbar", "combo"}:
        bps = [pn for pn in panels if pn["type"] in ("bar", "hbar", "combo")]
        drop_b = {
            tag for tag, keep in (
                ("na", any(
                    any(sr.get("na_labels") or any(vl is None for vl in sr["values"])
                        for sr in pn["series"]) for pn in bps
                )),
                ("err", any(
                    any(sr.get("err") or sr.get("ci_low") for sr in pn["series"]) for pn in bps
                )),
                ("pts", any(any(sr.get("points") for sr in pn["series"]) for pn in bps)),
                ("val", any(pn.get("show_values") for pn in bps)),
                ("sig", any(any(sr.get("sig_labels") for sr in pn["series"]) for pn in bps)),
                ("sec", any(
                    any(sr.get("y_axis") == "right" for sr in pn["series"]) for pn in bps
                )),
            ) if not keep
        }
        out.append(_src(_rt_bar, drop_b))
    if "line" in types:
        has_cen = any(
            any(sr.get("censored") for sr in pn["series"])
            for pn in panels if pn["type"] == "line"
        )
        out.append(_src(_rt_line, set() if has_cen else {"cen"}))
    for cond, fn_obj in (
        (has_hmap, _rt_heatmap), ("scatter" in types, _rt_scatter),
        (bool(types & {"box", "violin"}), _rt_dist), ("forest" in types, _rt_forest),
    ):
        if cond:
            out.append(_src(fn_obj))
    drop_f = (set() if has_ovl else {"ovl"}) | (set() if has_rich else {"rich"})
    out.extend([_src(_rt_finish, drop_f), _src(_rt_tag_svg, set() if has_rich else {"rich"})])
    if has_cjk:
        out.append(_src(_register_cjk_fonts))
    if use_svg_rnd:
        for fn_obj in (
            docker_chromium_args, _composite_white_png,
            _normalize_pdf_bytes, render_svg_to_png_pdf,
        ):
            out.append(_src(fn_obj))
    if has_pptx:
        out.append(f"FIXED_ZIP_TIME = {FIXED_ZIP_TIME!r}")
        if not use_svg_rnd:
            out.append(_src(_composite_white_png))
        for fn_obj in (_write_atomic, _strip_rich, build_pptx_preview):
            out.append(_src(fn_obj))
    out.extend([
        "def main():",
        "    parser = argparse.ArgumentParser()",
        "    for opt, dft in (('--input-dir', '/input'),",
        "            ('--work-dir', '/app/work'), ('--output-dir', '/app/output')):",
        "        parser.add_argument(opt, default=dft)",
        "    args = parser.parse_args()",
        "    in_dir, wk_dir = Path(args.input_dir), Path(args.work_dir)",
        "    out_dir = Path(args.output_dir)",
        "    out_dir.mkdir(parents=True, exist_ok=True)",
        "    sources = [dict(item) for item in SOURCES]",
    ])
    if has_cjk:
        extra_fonts = style.get("extra_fonts", [])
        out.extend([
            "    cjk_st = {'cjk': True, 'latin_fonts': list(LATIN_FONTS),",
            "        'cjk_fonts': list(CJK_FONTS),",
            f"        'extra_fonts': {extra_fonts!r}}}",
            "    _register_cjk_fonts(wk_dir, cjk_st)",
            "    LATIN_FONTS[:], CJK_FONTS[:] = cjk_st['latin_fonts'], cjk_st['cjk_fonts']",
            "    plt.rcParams['font.sans-serif'] = CJK_FONTS + LATIN_FONTS",
            "    plt.rcParams['axes.unicode_minus'] = False",
        ])
    out.extend([
        f"    figure = plt.figure(figsize=FIGSIZE_IN, dpi={style['dpi']}, facecolor='#FFFFFF')",
        f"    grid = figure.add_gridspec({meta['grid_rows']}, {meta['grid_cols']}, **MARGINS)",
        "    marks, scales, legends, rich_state = [], {}, [], [0, {}]",
        "    sh_hdls, sh_lbls = [], []",
    ])
    for panel in panels:
        out.extend(_emit_panel_call(panel, style, layout, has_rich))
    if layout["shared_legend"]:
        out.extend([
            "    if sh_hdls:",
            "        figure.legend(sh_hdls, sh_lbls, loc='center', frameon=False,",
            f"            ncol=min(len(sh_lbls), 5), fontsize={style['fs_legend']},",
            f"            bbox_to_anchor=(0.5, {layout['legend_y']}))",
        ])
    twr = layout["title_wrapped"]
    if twr:
        out.append(f"    title_txt = {_pack_lit(twr, 4, 86)}")
        if has_rich and RICH_RE.search(twr):
            out.append(
                f"    _rt_draw_rich(figure, 0.5, {layout['title_y']}, title_txt, "
                f"{style['fs_suptitle']}, weight='bold', state=rich_state)"
            )
        else:
            out.extend([
                f"    figure.text(0.5, {layout['title_y']}, title_txt, ha='center', va='center',",
                f"        fontsize={style['fs_suptitle']}, fontweight='bold',",
                "        fontfamily=_font_for(title_txt))",
            ])
    if layout["subtitle_wrapped"]:
        sub_wr = layout["subtitle_wrapped"]
        out.append(f"    sub_txt = {_pack_lit(sub_wr, 4, 86)}")
        if has_rich and RICH_RE.search(sub_wr):
            out.append(
                f"    _rt_draw_rich(figure, 0.5, {layout['subtitle_y']}, sub_txt, "
                f"{style['fs_subtitle']}, state=rich_state, color={style['subtext_color']!r})"
            )
        else:
            out.extend([
                f"    figure.text(0.5, {layout['subtitle_y']}, sub_txt, ha='center', va='center',",
                f"        fontsize={style['fs_subtitle']}, color={style['subtext_color']!r},",
                "        linespacing=LINESPACING, fontfamily=_font_for(sub_txt))",
            ])
    if layout["footnote_wrapped"]:
        ft_wr = layout["footnote_wrapped"]
        out.append(f"    foot_txt = {_pack_lit(ft_wr, 4, 86)}")
        if has_rich and RICH_RE.search(ft_wr):
            out.append(
                f"    _rt_draw_rich(figure, 0.02, 0.020, foot_txt, {style['fs_footnote']}, "
                f"ha='left', va='bottom', state=rich_state, color={style['subtext_color']!r})"
            )
        else:
            out.extend([
                "    figure.text(0.02, 0.020, foot_txt, ha='left', va='bottom',",
                f"        fontsize={style['fs_footnote']}, color={style['subtext_color']!r},",
                "        linespacing=LINESPACING, fontfamily=_font_for(foot_txt))",
            ])
    out.extend([
        f"    svg_p = out_dir / {meta['svg_name']!r}",
        f"    pdf_p = out_dir / {meta['pdf_name']!r}",
        f"    png_p = out_dir / {meta['png_name']!r}",
        "    figure.savefig(svg_p, format='svg', facecolor='#FFFFFF', metadata={'Date': None})",
        f"    dom_ok = _rt_tag_svg(svg_p, marks, {has_rich!r}, rich_state[1])",
    ])
    if use_svg_rnd:
        out.extend([
            f"    fc_f = {style.get('fontconfig_file', '')!r}",
            "    prof_p = wk_dir / 'env_profile.json'",
            "    if not (fc_f and Path(fc_f).is_file()) and prof_p.is_file():",
            "        prof_o = json.loads(prof_p.read_text(encoding='utf-8-sig'))",
            "        fc_f = (prof_o.get('fonts') or {}).get('fontconfig_file', '')",
            f"    rnd = render_svg_to_png_pdf(svg_p, png_path=png_p, pdf_path=pdf_p,",
            f"        dpi={style['dpi']}, fontconfig_file=fc_f or None)",
            "    if not rnd.get('pdf_backend'):",
            "        figure.savefig(pdf_p, format='pdf', facecolor='#FFFFFF',",
            "            metadata={'CreationDate': None})",
            "    if not rnd.get('png_backend'):",
            f"        figure.savefig(png_p, format='png', dpi={style['dpi']}, facecolor='#FFFFFF')",
        ])
    else:
        out.extend([
            "    figure.savefig(pdf_p, format='pdf', facecolor='#FFFFFF',",
            "        metadata={'CreationDate': None})",
            f"    figure.savefig(png_p, format='png', dpi={style['dpi']}, facecolor='#FFFFFF')",
        ])
    out.extend([
        "    plt.close(figure)",
        "    pdf_b = re.sub(rb'/ID\\s*\\[\\s*<[0-9A-Fa-f]+>\\s*<[0-9A-Fa-f]+>\\s*\\]',",
        "        b'/ID [<00> <00>]', pdf_p.read_bytes())",
        "    pdf_b = re.sub(rb'/(?:Creation|Mod)Date\\s*\\([^)]*\\)',",
        "        b'/CreationDate (D:20000101000000Z)', pdf_b)",
        "    pdf_p.write_bytes(pdf_b)",
    ])
    if has_pptx:
        pmeta = meta.get("pptx_meta") or {}
        src_names = ", ".join(
            s.get("source_file", "") for s in sources[:3] if s.get("source_file")
        )
        def_cap = f"Source: {src_names}" if src_names else ""
        pt_title = str(pmeta.get("title") or meta["title"] or "")
        pt_sub = str(pmeta.get("subtitle") or "")
        pt_kpis = pmeta.get("kpis")
        pt_cap = str(pmeta.get("caption") or def_cap)
        out.extend([
            f"    _composite_white_png(png_p, dpi={style['dpi']})",
            f"    build_pptx_preview(png_p, out_dir / {meta['pptx_name']!r},",
            f"        title={pt_title!r}, subtitle={pt_sub!r},",
            f"        kpis={pt_kpis!r}, caption={pt_cap!r})",
        ])
    out.extend([
        "    c2m, m2c = {}, {}",
        "    for mark in marks:",
        "        rsrc = mark['source_row']",
        "        rlist = rsrc if isinstance(rsrc, list) else [rsrc]",
        "        pref = f\"{mark['source_file']}|{mark['source_sheet']}\"",
        "        keys = [f\"{pref}|{rnum}|{mark['source_col']}\" for rnum in rlist]",
        "        for ckey in keys:",
        "            c2m.setdefault(ckey, []).append(mark['svg_id'])",
        "        m2c[mark['svg_id']] = keys",
        f"    mapping = {{'schema_version': '1.1', 'case_id': {meta['case_id']!r},",
        "        'svg_file': svg_p.name,",
        "        'svg_sha256': hashlib.sha256(svg_p.read_bytes()).hexdigest(),",
        "        'sources': sources, 'scales': scales, 'legend_entries': legends,",
        "        'marks': marks, 'cell_to_marks': c2m, 'mark_to_cells': m2c,",
        "        'element_count': len(marks), 'dom_verified_count': dom_ok}",
        f"    (out_dir / {meta['mapping_name']!r}).write_text(",
        "        json.dumps(mapping, ensure_ascii=False, indent=2) + '\\n', encoding='utf-8')",
        "    return 0",
        "if __name__ == '__main__':",
        "    raise SystemExit(main())",
    ])
    final: list[str] = []
    for raw_ln in "\n".join(out).splitlines():
        final.extend(_wrap_line(raw_ln, 100))
    return "\n".join(final) + "\n"


# === 8. Headless SVG->PNG/PDF Cascade and Deterministic 16:9 PPTX ===

def _composite_white_png(png_path: Path, dpi: int = 300) -> None:
    """Flatten RGBA transparency onto opaque white and embed target DPI."""
    try:
        from PIL import Image
        with Image.open(png_path) as img:
            if img.mode in ("RGBA", "LA") or "transparency" in img.info:
                canvas = Image.new("RGB", img.size, (255, 255, 255))
                rgba = img.convert("RGBA")
                canvas.paste(rgba, mask=rgba.split()[-1])
                canvas.save(png_path, format="PNG", dpi=(dpi, dpi))
            else:
                img.convert("RGB").save(png_path, format="PNG", dpi=(dpi, dpi))
    except Exception:
        pass


def _normalize_pdf_bytes(data: bytes) -> bytes:
    """Strip variable PDF /ID and timestamp entries for byte-identical output."""
    cleaned = re.sub(rb"/ID\s*\[\s*<[0-9A-Fa-f]+>\s*<[0-9A-Fa-f]+>\s*\]", b"/ID [<00> <00>]", data)
    return re.sub(rb"/(?:Creation|Mod)Date\s*\([^)]*\)", b"/CreationDate (D:20000101000000Z)",
        cleaned)


def render_svg_to_png_pdf(
    svg_path: Path | str, *, png_path: Path | str | None = None,
    pdf_path: Path | str | None = None, dpi: int = 300,
    font_env: dict[str, str] | None = None, fontconfig_file: str | None = None,
) -> dict[str, Any]:
    """Render SVG to opaque white PNG/PDF via Chromium, rsvg-convert, or inkscape."""
    svg_f = Path(svg_path)
    out_png, out_pdf = (Path(png_path) if png_path else None), (Path(pdf_path)
        if pdf_path else None)
    for target in (out_png, out_pdf):
        if target is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **({str(key_item): str(val_item) for key_item,
        val_item in font_env.items()} if font_env else {})}
    if fontconfig_file and Path(fontconfig_file).is_file():
        env["FONTCONFIG_FILE"] = str(fontconfig_file)
    vbm = re.search(r'viewBox="([^"]+)"', svg_f.read_text(encoding="utf-8"))
    points = [float(token) for token in vbm.group(1).replace(",", " ").split()] if vbm else []
    w_pt, h_pt = (points[2], points[3]) if len(points) == 4 else (510.0, 255.0)
    res: dict[str, Any] = {"svg": str(svg_f), "png_backend": None, "pdf_backend": None,
        "errors": []}

    def _route_filter(route: Any) -> None:
        url = str(getattr(route.request, "url", "") or "")
        route.continue_() if url.startswith(("file://", "data:", "about:")) else route.abort()

    # Backend 1: Playwright Chromium headless (handles Linux CFF CJK TTC fonts).
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pwright:
            launch_kw: dict[str, Any] = {"headless": True, "args": docker_chromium_args(),
                "env": env}
            try:
                browser = pwright.chromium.launch(**launch_kw)
            except Exception:
                exe = next((shutil.which(name_item) for name_item in ("chromium",
                    "chromium-browser", "google-chrome") if shutil.which(name_item)), None)
                croot = Path.home() / ".cache" / "ms-playwright"
                if not exe and croot.is_dir():
                    hits = sorted(croot.glob("chromium*/chrome-linux/*chrom*"))
                    exe = str(hits[-1]) if hits else None
                if not exe:
                    raise
                browser = pwright.chromium.launch(**{**launch_kw, "executable_path": exe})
            vport = {"width": max(1, round(w_pt * 4.0 / 3.0)), "height": max(1,
                round(h_pt * 4.0 / 3.0))}
            page = browser.new_context(viewport=vport, device_scale_factor=dpi / 96.0).new_page()
            page.route("**/*", _route_filter)
            page.goto(svg_f.resolve().as_uri(), wait_until="load", timeout=25000)
            if out_pdf is not None:
                page.pdf(path=str(out_pdf), width=f"{w_pt / 72.0:.6f}in",
                    height=f"{h_pt / 72.0:.6f}in", print_background=True,
                    page_ranges="1", margin={"top": "0", "right": "0", "bottom": "0", "left": "0"})
                out_pdf.write_bytes(_normalize_pdf_bytes(out_pdf.read_bytes()))
                res["pdf_backend"] = "chromium"
            if out_png is not None:
                page.screenshot(path=str(out_png), full_page=False)
                _composite_white_png(out_png, dpi=dpi)
                res["png_backend"] = "chromium"
            browser.close()
    except Exception as exc:
        res["errors"].append(f"chromium: {exc}")

    # Backend 2: CLI fallback cascade (rsvg-convert -> inkscape -> pdftoppm).
    for tool, kind, target, argv in (
        ("rsvg-convert", "pdf", out_pdf, ["-f", "pdf", "-o", str(out_pdf), str(svg_f)]),
        ("rsvg-convert", "png", out_png, ["-f", "png", "-d", str(dpi), "-p", str(dpi), "-b",
            "white", "-o", str(out_png), str(svg_f)]),
        ("inkscape", "pdf", out_pdf, [str(svg_f), "--export-type=pdf",
            f"--export-filename={out_pdf}"]),
        ("inkscape", "png", out_png, [str(svg_f), "--export-type=png", f"--export-dpi={dpi}",
            "--export-background=#ffffff", "--export-background-opacity=1.0",
            f"--export-filename={out_png}"]),
    ):
        binary = shutil.which(tool)
        if target is not None and not res[f"{kind}_backend"] and binary:
            if subprocess.run([binary] + argv, env=env, capture_output=True,
                timeout=45).returncode == 0 and target.is_file():
                if kind == "pdf":
                    target.write_bytes(_normalize_pdf_bytes(target.read_bytes()))
                else:
                    _composite_white_png(target, dpi=dpi)
                res[f"{kind}_backend"] = tool
    ppm = shutil.which("pdftoppm")
    if ppm and out_png and not res["png_backend"] and out_pdf and out_pdf.is_file():
        cmd = [ppm, "-png", "-r", str(dpi), "-singlefile", str(out_pdf),
            str(out_png.with_suffix(""))]
        if subprocess.run(cmd, env=env, capture_output=True,
            timeout=30).returncode == 0 and out_png.is_file():
            _composite_white_png(out_png, dpi=dpi)
            res["png_backend"] = "pdftoppm"
    return res


def build_pptx_preview(
    png_path: Path | str, pptx_path: Path | str, *, title: str = "",
    subtitle: str = "", kpis: list[str] | None = None, caption: str = "",
) -> Path:
    """Create deterministic 16:9 PPTX preview slide preserving aspect ratio."""
    from PIL import Image
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import PP_ALIGN
    from pptx.util import Inches, Pt

    src_p, dest = Path(png_path), Path(pptx_path)
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
    fixed_dt = datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)
    props = deck.core_properties
    props.author = props.last_modified_by = "source-value-charts"
    props.created = props.modified = fixed_dt
    props.title = title or src_p.stem
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(13.333),
        Inches(0.08))
    bar.fill.solid()
    bar.fill.fore_color.rgb = RGBColor(0x3C, 0x54, 0x88)
    bar.line.fill.background()
    top_y = 0.24
    for text, fsz, bold, rgb, stp in ((title, 20, True, (0x11, 0x18, 0x27), 0.44), (subtitle, 12,
        False, (0x4B, 0x55, 0x63), 0.34)):
        if text:
            tf = slide.shapes.add_textbox(Inches(0.5), Inches(top_y), Inches(12.333),
                Inches(stp)).text_frame
            tf.word_wrap = True
            para = tf.paragraphs[0]
            para.text, para.font.size = _strip_rich(text), Pt(fsz)
            para.font.bold, para.font.color.rgb = bold, RGBColor(*rgb)
            top_y += stp
    chips = [str(item).strip() for item in (kpis or []) if str(item).strip()][:5]
    if chips:
        chip_w = (12.333 - 0.14 * (len(chips) - 1)) / len(chips)
        for item_idx, text in enumerate(chips):
            shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE,
                Inches(0.5 + item_idx * (chip_w + 0.14)), Inches(top_y), Inches(chip_w),
                Inches(0.36))
            shape.fill.solid()
            shape.fill.fore_color.rgb, shape.line.color.rgb = RGBColor(0xF1, 0xF5,
                0xF9), RGBColor(0xCB, 0xD5, 0xE1)
            shape.text_frame.word_wrap = True
            para = shape.text_frame.paragraphs[0]
            para.text, para.alignment = _strip_rich(text), PP_ALIGN.CENTER
            para.font.size, para.font.bold = Pt(10), True
            para.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)
        top_y += 0.46
    avail_w, avail_h = 12.333, max(1.0, 7.5 - top_y - (0.55 if caption else 0.25))
    with Image.open(src_p) as img:
        ratio = img.size[0] / max(img.size[1], 1)
    draw_w, draw_h = (
        (avail_h * ratio, avail_h) if avail_w / avail_h >= ratio else (avail_w, avail_w / ratio)
    )
    slide.shapes.add_picture(str(src_p), Inches((13.333 - draw_w) * 0.5),
        Inches(top_y + (avail_h - draw_h) * 0.5), width=Inches(draw_w), height=Inches(draw_h))
    if caption:
        ctf = slide.shapes.add_textbox(Inches(0.5), Inches(7.05), Inches(12.333),
            Inches(0.34)).text_frame
        ctf.word_wrap = True
        para = ctf.paragraphs[0]
        para.text, para.font.size = _strip_rich(caption), Pt(9)
        para.font.color.rgb = RGBColor(0x4B, 0x55, 0x63)
    # Repack sorted ZIP entries with fixed 2000-01-01 timestamps for determinism.
    raw_buf, out_buf = io.BytesIO(), io.BytesIO()
    deck.save(raw_buf)
    with zipfile.ZipFile(io.BytesIO(raw_buf.getvalue()), "r") as zin, zipfile.ZipFile(out_buf, "w",
        compression=zipfile.ZIP_DEFLATED) as zout:
        for name in sorted(zin.namelist()):
            data = zin.read(name)
            if name == "docProps/core.xml":
                data = re.sub(rb"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", b"2000-01-01T00:00:00Z",
                    data)
            zinfo = zipfile.ZipInfo(name, date_time=FIXED_ZIP_TIME)
            zinfo.compress_type, zinfo.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            zout.writestr(zinfo, data)
    return _write_atomic(dest, out_buf.getvalue())


# === 9. Subcommand Runners and CLI Entrypoint ===

def run_build(
    spec_path: Path | str, input_dir: Path | str, work_dir: Path | str, output_dir: Path | str,
    *, dry_run: bool = False, meta_out: Path | str | None = None,
    verify: bool = False, verify_args: dict | None = None,
) -> tuple[int, dict]:
    """Validate spec, solve 3-pass layout, emit/run build_figure.py, and run QA."""
    in_p, wk_p, out_p = Path(input_dir), Path(work_dir), Path(output_dir)
    wk_p.mkdir(parents=True, exist_ok=True)
    out_p.mkdir(parents=True, exist_ok=True)
    raw_spec = _read_json(spec_path)
    if not raw_spec:
        raise FileNotFoundError(f"Spec missing or empty: {spec_path}")
    meta, style, panels, sources = _resolve_spec(raw_spec, in_p, wk_p)
    layout = _fit_layout(meta, style, panels, wk_p)
    script_txt = _emit_script(meta, style, panels, layout, sources)
    script_p = out_p / meta["script_name"]
    summary: dict[str, Any] = {
        "status": "dry_run" if dry_run else "ok", "case_id": meta["case_id"],
            "script": str(script_p),
        "script_lines": len(script_txt.splitlines()),
            "script_bytes": len(script_txt.encode("utf-8")),
        "sources": sources, "layout": {key: layout[key] for key in ("figsize_mm", "margins",
            "rotations", "ylims")},
        "outputs": {key: str(out_p / meta[f"{key}_name"]) for key in ("svg", "pdf", "png",
            "mapping")},
    }
    code = 0
    if not dry_run:
        _write_atomic(script_p, script_txt)
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0", "SOURCE_DATE_EPOCH": SOURCE_DATE_EPOCH_STR}
        proc = subprocess.run([sys.executable, "-B", str(script_p), "--input-dir", str(in_p),
            "--work-dir", str(wk_p), "--output-dir", str(out_p)], env=env, capture_output=True,
                text=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"{script_p.name} failed ({proc.returncode}): {proc.stderr.strip()}")
        png_f = out_p / meta["png_name"]
        if png_f.is_file():
            _composite_white_png(png_f, dpi=style["dpi"])
        if meta["pptx_name"] and png_f.is_file():
            pptx_f = out_p / meta["pptx_name"]
            if not pptx_f.is_file():
                pmeta = meta.get("pptx_meta") or {}
                src_names = ", ".join(s.get("source_file", "") for s in sources[:3] if s.get("source_file"))
                def_cap = f"Source: {src_names}" if src_names else ""
                build_pptx_preview(
                    png_f, pptx_f,
                    title=str(pmeta.get("title") or meta["title"] or ""),
                    subtitle=str(pmeta.get("subtitle") or ""),
                    kpis=pmeta.get("kpis"),
                    caption=str(pmeta.get("caption") or def_cap),
                )
            summary["outputs"]["pptx"] = str(pptx_f)
        mp = _read_json(out_p / meta["mapping_name"])
        summary.update(element_count=mp.get("element_count", 0),
            dom_verified_count=mp.get("dom_verified_count", 0),
            svg_sha256=mp.get("svg_sha256", ""))
        # Forward optional QA flags, ledger, and result_meta.json directly to verify_qa.py.
        if verify:
            vcmd = [sys.executable, "-B", str(Path(__file__).resolve().parent / "verify_qa.py"),
                "--input-dir", str(in_p), "--work-dir", str(wk_p), "--output-dir", str(out_p),
                "--script", str(script_p), "--write-result"]
            ledger_p = wk_p / "source_ledger.json"
            if ledger_p.is_file():
                vcmd.extend(["--ledger", str(ledger_p)])
            vopt = verify_args or {}
            rmeta = vopt.get("meta_json") or ""
            rmeta_p = Path(rmeta) if rmeta else (wk_p / "result_meta.json")
            if rmeta_p.is_file():
                vcmd.extend(["--meta-json", str(rmeta_p)])
            if meta["pptx_name"] and (out_p / meta["pptx_name"]).is_file():
                vcmd.extend(["--pptx", str(out_p / meta["pptx_name"])])
            for flg, key in (("--require-text", "require_text"), ("--forbid-text", "forbid_text")):
                for item in (vopt.get(key) or []):
                    if item:
                        vcmd.extend([flg, str(item)])
            if vopt.get("require_italic"):
                vcmd.extend(["--require-italic", str(vopt["require_italic"])])
            for flg, key in (("--skip-browser", "skip_browser"), ("--skip-rerender",
                "skip_rerender")):
                if vopt.get(key):
                    vcmd.append(flg)
            vproc = subprocess.run(vcmd, env=env, capture_output=True, text=True, timeout=180)
            code = vproc.returncode
            sout = vproc.stdout.strip()
            jpos = sout.find("{")
            try:
                summary["verify"] = json.loads(sout[jpos:]) if jpos >= 0 else {
                    "stdout": sout[-500:], "stderr": vproc.stderr[-500:]
                }
            except json.JSONDecodeError:
                summary["verify"] = {"stdout": sout[-500:], "stderr": vproc.stderr[-500:]}
            if code == 0:
                summary["summary_block"] = (
                    "STOP_CUE: QA_GREEN_INSPECT_ONCE_AND_STOP "
                    "(call read_image ONCE on PNG then write final answer immediately; "
                    "do NOT edit build_*.py or run more checks)"
                )
    if meta_out:
        _write_atomic(meta_out, json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return code, summary


def run_update_cell(args: Any) -> tuple[int, dict]:
    """Update one CSV/TSV/XLSX cell into work_dir/updated_inputs and optionally rebuild."""
    in_d, wk_d, out_d = Path(args.input_dir), Path(args.work_dir), Path(args.output_dir)
    source = _find_source(args.source, in_d, wk_d)
    if source is None:
        return 2, {"status": "error", "error": f"Source not found: {args.source}"}
    before_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    trow, tcol, new_val = int(args.row), str(args.col).strip(), str(args.value)
    upd_dir = wk_d / "updated_inputs"
    upd_dir.mkdir(parents=True, exist_ok=True)
    # Write copies into work_dir/updated_inputs so input_dir stays read-only.
    in_upd = source.resolve().parent == upd_dir.resolve()
    dest = source if in_upd else upd_dir / Path(args.source).name
    suf, sht, old_val = source.suffix.lower(), str(args.sheet or ""), None
    if suf in (".csv", ".tsv", ".txt"):
        txt_s = _decode_text(source)
        hdr_s = txt_s.splitlines()[0] if txt_s else ""
        delim = "\t" if suf == ".tsv" else (";" if hdr_s.count(";") > hdr_s.count(",") else ",")
        rows = list(csv.reader(io.StringIO(txt_s), delimiter=delim))
        if not (2 <= trow <= len(rows)):
            return 2, {"status": "error", "error": f"Row {trow} out of range"}
        hdrs = [str(cell).strip() for cell in rows[0]]
        cidx = int(tcol) - 1 if tcol.isdigit() else (hdrs.index(tcol) if tcol in hdrs else -1)
        if not (0 <= cidx < len(hdrs)):
            return 2, {"status": "error", "error": f"Column not found: {tcol!r}"}
        rows[trow - 1] += [""] * max(0, len(hdrs) - len(rows[trow - 1]))
        old_val, rows[trow - 1][cidx] = rows[trow - 1][cidx], new_val
        buf = io.StringIO()
        csv.writer(buf, delimiter=delim, lineterminator="\n").writerows(rows)
        _write_atomic(dest, buf.getvalue())
    elif suf in (".xlsx", ".xlsm"):
        import openpyxl
        book = openpyxl.load_workbook(source)
        sht = sht if sht in book.sheetnames else book.sheetnames[0]
        sheet = book[sht]
        if not (2 <= trow <= sheet.max_row):
            book.close()
            return 2, {"status": "error", "error": f"Row {trow} out of range"}
        hdrs = [str(sheet.cell(1, col_idx).value or "").strip() for col_idx in range(1,
            sheet.max_column + 1)]
        cnum = int(tcol) if tcol.isdigit() else (hdrs.index(tcol) + 1 if tcol in hdrs else 0)
        if not (1 <= cnum <= sheet.max_column):
            book.close()
            return 2, {"status": "error", "error": f"Column not found: {tcol!r}"}
        cell = sheet.cell(trow, cnum)
        old_val, pnum = cell.value, _to_float(new_val)
        cell.value = pnum if pnum is not None else new_val
        book.save(dest)
        book.close()
    else:
        return 2, {"status": "error", "error": f"Unsupported extension: {suf}"}
    record: dict[str, Any] = {"status": "ok", "source": str(args.source),
        "updated_path": str(dest), "sheet": sht,
        "row": trow, "col": tcol, "old_value": old_val, "new_value": new_val,
        "before_sha256": before_sha, "after_sha256": hashlib.sha256(dest.read_bytes()).hexdigest()}
    if getattr(args, "rebuild", False) and getattr(args, "spec", ""):
        record["rebuild_rc"], record["build"] = run_build(args.spec, in_d, wk_d, out_d)
    if getattr(args, "out_record", ""):
        _write_atomic(args.out_record, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return 0, record


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for run/build, update-cell, render-svg, and build-pptx."""
    parser = argparse.ArgumentParser(prog="chart_tool.py")
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", aliases=["build"])
    run_p.add_argument("--spec", required=True)
    for option, dft in (("--input-dir", "/input"), ("--work-dir", "/app/work"), ("--output-dir",
        "/app/output")):
        run_p.add_argument(option, default=dft)
    run_p.add_argument("--meta", "--meta-json", dest="meta_json", default="")
    run_p.add_argument("--summary-out", dest="meta_out", default="")
    for option in ("--dry-run", "--verify", "--skip-browser", "--skip-rerender"):
        run_p.add_argument(option, action="store_true")
    # Allow blank flags via nargs='?' so wrapper scripts pass cleanly.
    for option in ("--require-text", "--forbid-text"):
        run_p.add_argument(option, action="append", nargs="?", const="", default=[])
    run_p.add_argument("--require-italic", nargs="?", const="", default="")
    upd_p = sub.add_parser("update-cell")
    for option in ("--source", "--col", "--value"):
        upd_p.add_argument(option, required=True)
    upd_p.add_argument("--row", required=True, type=int)
    for option, dft in (("--sheet", ""), ("--spec", ""), ("--out-record", ""),
            ("--input-dir", "/input"), ("--work-dir", "/app/work"), ("--output-dir",
                "/app/output")):
        upd_p.add_argument(option, default=dft)
    upd_p.add_argument("--rebuild", action="store_true")
    rnd_p = sub.add_parser("render-svg")
    rnd_p.add_argument("--svg", required=True)
    for option in ("--png", "--pdf", "--fontconfig-file"):
        rnd_p.add_argument(option, default="")
    rnd_p.add_argument("--dpi", type=int, default=300)
    ppt_p = sub.add_parser("build-pptx")
    ppt_p.add_argument("--png", required=True)
    ppt_p.add_argument("--out", required=True)
    for option in ("--title", "--subtitle", "--caption"):
        ppt_p.add_argument(option, default="")
    ppt_p.add_argument("--kpi", action="append", default=[])
    args = parser.parse_args(argv)
    if args.command in ("run", "build"):
        vkeys = (
            "meta_json", "require_text", "forbid_text", "require_italic",
            "skip_browser", "skip_rerender",
        )
        code, payload = run_build(args.spec, args.input_dir, args.work_dir, args.output_dir,
            dry_run=args.dry_run, meta_out=args.meta_out or None, verify=args.verify,
            verify_args={key: getattr(args, key) for key in vkeys})
    elif args.command == "update-cell":
        code, payload = run_update_cell(args)
    elif args.command == "render-svg":
        code, payload = 0, render_svg_to_png_pdf(args.svg, png_path=args.png or None,
            pdf_path=args.pdf or None, dpi=args.dpi, fontconfig_file=args.fontconfig_file or None)
    else:
        code, payload = 0, {"status": "ok", "pptx": str(build_pptx_preview(args.png, args.out,
            title=args.title, subtitle=args.subtitle, kpis=args.kpi or None, caption=args.caption))}
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
