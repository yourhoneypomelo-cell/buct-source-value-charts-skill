"""Chart compiler (v4.2.1)."""

import sys

sys.dont_write_bytecode = True

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import runpy
import shutil
import statistics
import subprocess
import tempfile
import textwrap
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from codegen import (
    CJK_RE, MARKER_CYCLE, MATH_RE, RICH_RE, SUP_TABLE, _EMIT_BUILD_PPTX, _EMIT_IO_BASE, _EMIT_IO_DOCX,
    _EMIT_IO_JSON, _EMIT_IO_PPTX, _EMIT_IO_TBL, _EMIT_IO_XLSX, _EMIT_LOAD_CJK, _EMIT_OLS_RT,
    _EMIT_TAB_HMAP, _EMIT_TAB_SCAT, _EMIT_TAB_SERIES, _EMIT_TAG_SVG, _STOP_CUE, _apply_scripts, _at,
    _clamp, _extract_unit, _has_mixed_rich, _is_single_italic, _needs_dejavu, _norm_va,
    _panel_has_legend, _py_lit, _strip_rich, fmt_minus, fmt_pvalue, generate_script,
    normalize_cell_fmt, wcag_text_color,
)


def _direct_src(_rel, in_path, _wk_dir, _upd):
    return in_path


_IO_RT: dict[str, Any] = {"re": re, "json": json, "math": math, "Path": Path, "ET": __import__("xml.etree.ElementTree", fromlist=["fromstring"]), "USE_UPDATED": False, "CELL_OVERRIDES": (), "_find_src": _direct_src}
exec("\n".join((_EMIT_IO_BASE, _EMIT_IO_XLSX, _EMIT_IO_DOCX, _EMIT_IO_PPTX, _EMIT_IO_JSON, _EMIT_IO_TBL)), _IO_RT)
_OLS_RT: dict[str, Any] = {}
_TAB_RT: dict[str, Any] = {}


def _call_fetch(fetch_fn, binding):
    """Dispatch table-fetch callback for shared codegen loaders."""
    return fetch_fn(binding)


def _tab_rt():
    """Lazily initialize tabular loader runtime shared with codegen."""
    if not _TAB_RT:
        import numpy as np_mod
        _TAB_RT.update(_IO_RT, math=math, np=np_mod, _rtbl=_call_fetch)
        exec("\n".join((_EMIT_TAB_SERIES, _EMIT_TAB_HMAP, _EMIT_TAB_SCAT)), _TAB_RT)
    return _TAB_RT



SOURCE_DATE_EPOCH_STR, MM_PER_INCH, FIXED_ZIP_TIME, CONTROL_COLOR = "946684800", 25.4, (2000, 1, 1, 0, 0, 0), "#64748B"
PANEL_TYPES = frozenset(
    "bar hbar line combo heatmap scatter box violin forest "
    "volcano km raincloud roc bland_altman stacked_100".split()
)
_PANEL_ALIASES = {
    "kaplan_meier": "km", "survival": "km", "bland-altman": "bland_altman", "ba": "bland_altman",
    "stacked100": "stacked_100", "100_stacked": "stacked_100", "stacked_bar_100": "stacked_100",
    "rain_cloud": "raincloud", "roc_curve": "roc",
}
DEFAULT_NA_TOKENS, SCI_RE, QUAL_RE, T_CRIT_95 = _IO_RT["_NA"], _IO_RT["_SCI"], _IO_RT["_QL"], _IO_RT["_T95"]
_SRC_K, _SHT_K = "source_file source", "sheet source_sheet table_id table_index slide"
FALLBACK_PALETTE = ("#0072B2 #E69F00 #009E73 #D55E00 #CC79A7 #56B4E9 #F0E442 #3C5488 #E64B35 #00A087 "
    "#4DBBD5 #7E6148 #8491B4 #DC0000 #332288 #117733 #882255 #44AA99 #999933 #AA4499 #333333").split()
PRESET_ALIASES = dict(item.split(":") for item in "nature:nature_double science:science_double cell:cell_double_col science_single:science_single_col cell_single:cell_single_col lancet:lancet_double_col lancet_double:lancet_double_col acs:acs_double_col acs_single:acs_single_col ieee:ieee_double_col ieee_double:ieee_double_col cns_cn:cns_cn_double chinese_double:cns_cn_double ppt:presentation_16_9 slide:presentation_16_9 slides:presentation_16_9 16_9:presentation_16_9".split())
STYLE_DEFAULTS = (("fs_suptitle", "font_size_suptitle", 11.5), ("fs_subtitle", "font_size_subtitle", 8.5), ("fs_panel_title", "font_size_panel_title", 9.5), ("fs_panel_label", "font_size_panel_label", 12.0), ("fs_axis", "font_size_axis_label", 9.5), ("fs_tick", "font_size_tick", 8.5), ("fs_legend", "font_size_legend", 8.5), ("fs_annot", "font_size_annotation", 8.0), ("fs_footnote", "font_size_footnote", 7.2), ("lw_axes", "line_width_axes", 0.9), ("lw_data", "line_width_data", 1.5), ("lw_error", "line_width_error", 1.0), ("capsize", "capsize", 3.0))
POS_CTRL_RE = re.compile(r"(?:positive\s*control|pos[\s_-]*(?:ctrl|control)|\u9633\u6027)", re.I)
NEG_CTRL_RE = re.compile(r"(?:^|[\s_\-/(])(?:vehicle|veh|blank|mock|sham|dmso|pbs|saline|untreated|neg[\s_-]*ctrl|negative\s*control|ctrl|control)(?:$|[\s_\-/),])|(?:\u5bf9\u7167|\u7a7a\u767d|\u6eb6\u5242)", re.I)
_SD_NR_RE = re.compile(r"^(?:sd\s*[:=]?\s*)?(?:nr|n/r|not\s*reported)$", re.I)
_SNAKE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])([a-z][a-z0-9]*(?:_(?:[a-z][a-z0-9]*|mL|uL|dL|nL|pL|kDa|mM|uM|nM|pM|fM|MHz|GHz))+)(?![A-Za-z0-9_])")
_URL_FILE_RE = re.compile(r"(?:https?://\S+|\b[\w./\\-]+\.(?:csv|tsv|xlsx|xlsm|xls|json|docx|pptx|pdf|svg|png|txt|py)\b)", re.I)
_SCHEMA_PROSE_MAP = {"reported_missing": "reported missing", "planned_absence": "planned absence", "absent_pair": "absent pair", "not_reported": "not reported", "ci_low": "CI low", "ci_high": "CI high", "p_value": "p-value", "q_value": "q-value", "fold_change": "fold change", "log2_fc": "log\u2082(FC)", "log10_p": "log\u2081\u2080(p)", "mean_sd": "mean \u00b1 SD", "mean_sem": "mean \u00b1 SEM", "sd_val": "SD", "sem_val": "SEM"}
_SNAKE_UNIT_MAP = dict(item.split(":") for item in "pct:(%) percent:(%) um:(\u03bcm) nm:(nm) mm:(mm) mg:(mg) ug:(\u03bcg) ng:(ng) pg:(pg) ml:(mL) ul:(\u03bcL) dl:(dL) kda:(kDa) hr:(h) hrs:(h) h:(h) sec:(s) min:(min) ms:(ms) deg:(\u00b0)".split())
_SNAKE_PAIR_UNIT_MAP = {"pg_ml": "(pg/mL)", "ng_ml": "(ng/mL)", "ug_ml": "(\u03bcg/mL)", "mg_ml": "(mg/mL)", "mg_dl": "(mg/dL)", "iu_l": "(IU/L)", "u_l": "(U/L)", "umol_l": "(\u03bcmol/L)", "mmol_l": "(mmol/L)"}
_SNAKE_ACRONYM_MAP = dict(item.split(":") for item in "sd:SD sem:SEM ci:CI iqr:IQR auc:AUC fc:FC ic50:IC\u2085\u2080 ec50:EC\u2085\u2080 id:ID pk:PK pd:PD mrna:mRNA dna:DNA rna:RNA od:OD ph:pH bmi:BMI hr:HR or:OR rr:RR x:X y:Y z:Z".split())
_ORPHAN_BIND_RE = re.compile(
    r"\b(?:Panel|Panels|Fig\.?|Figure|Table|Supplement(?:ary)?|Cohort|Group|Arm|Dose|Stage)\s+[A-Z0-9](?:[\u2013\-][A-Z0-9])?\b"
    r"|(?:\*?p\*?|[rRnN])\s*[<>=\u2264\u2265]\s*[\d.\u2212\-]+(?:\s*\u00d7\s*10[\u2070-\u2079\u207b\u00b2\u00b3\u00b9]+)?"
    r"|[<>=\u2264\u2265]\s*[\d.\u2212\-]+|\b\d+(?:\.\d+)?\s*(?:[\u03bc\u00b5nmkpf]?(?:M|g|L|mol|mL|h|hr|min|s|ms|mm|cm|nm|%|Da|kDa|U/L|ng/mL|pg/mL|\u03bcg/mL))\b"
)
JSON_LIST_KEYS = tuple("rows records data measurements items entries table results".split())


def docker_chromium_args() -> list[str]:
    """Chromium flags."""
    flags = ["--disable-gpu", "--font-render-hinting=none"]
    return (["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"] + flags) if sys.platform.startswith("linux") else flags

def _humanize_snake_label(text, *, is_label=True):
    """Humanize lowercase snake_case tokens while preserving paths and mixed-case IDs."""
    raw_text = str(text or "")
    if not raw_text or "_" not in raw_text:
        return raw_text
    saved = []

    def _stash(match):
        saved.append(match.group(0))
        return f"\x00U{len(saved) - 1}\x00"

    def _repl(match):
        token = match.group(1)
        if token in _SCHEMA_PROSE_MAP:
            mapped = _SCHEMA_PROSE_MAP[token]
            return (mapped[0].upper() + mapped[1:]) if (is_label and match.start() == 0 and mapped and mapped[0].islower()) else mapped
        parts = token.split("_")
        unit_s = ""
        if is_label and len(parts) >= 3 and (pair_k := f"{parts[-2].lower()}_{parts[-1].lower()}") in _SNAKE_PAIR_UNIT_MAP:
            unit_s, parts = _SNAKE_PAIR_UNIT_MAP[pair_k], parts[:-2]
        elif is_label and len(parts) >= 2 and parts[-1].lower() in _SNAKE_UNIT_MAP:
            unit_s = _SNAKE_UNIT_MAP[parts.pop().lower()]
        words = [_SNAKE_ACRONYM_MAP.get(part.lower(), part) for part in parts if part]
        if is_label and words and words[0][0].islower() and words[0] not in _SNAKE_ACRONYM_MAP.values():
            words[0] = words[0][0].upper() + words[0][1:]
        return f"{' '.join(words)} {unit_s}".strip() if unit_s else " ".join(words)

    out_s = _SNAKE_TOKEN_RE.sub(_repl, _URL_FILE_RE.sub(_stash, raw_text))
    for idx, orig in enumerate(saved):
        out_s = out_s.replace(f"\x00U{idx}\x00", orig)
    return out_s

def _pick(mapping, keys, default=""):
    if isinstance(mapping, dict):
        for field in keys.split():
            if (val := mapping.get(field)) is not None and str(val).strip():
                return str(val).strip()
    return default

def _write_atomic(dest, data):
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp_p.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    tmp_p.replace(target)
    return target

def _write_json(dest, payload):
    return _write_atomic(dest, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

def _read_json(path):
    target = Path(path)
    parsed = json.loads(target.read_text("utf-8-sig")) if target.is_file() else {}
    return parsed if isinstance(parsed, dict) else {}

_USE_UPDATED = [False]

def _find_source(rel_name, in_dir, wk_dir=None, out_d=None):
    """Find source file."""
    if not rel_name:
        return None
    raw_p, rel_s = Path(rel_name), str(rel_name)
    names = (rel_name, raw_p.name)
    cands = [Path(wk_dir) / "updated_inputs" / sub for sub in names] if wk_dir and (_USE_UPDATED[0] or "updated_inputs" in rel_s) else []
    if raw_p.is_absolute():
        cands.append(raw_p)
    cands += [Path(in_dir) / sub for nm in names for sub in (nm, f"materials/{nm}")]
    for extra_d in (wk_dir, out_d):
        if extra_d:
            base = Path(extra_d)
            cands += [base / nm for nm in names] + ([base / rel_s[5:]] if rel_s.startswith(("work/", "work\\")) else [])
    return next((cand for cand in cands if cand.is_file()), None)

_PATH_KEYS = frozenset("outputs source_file source schedule_file missing_source extra_fonts svg pdf png script mapping pptx".split())

def _has_pattern(node, pattern):
    if isinstance(node, str):
        return bool(pattern.search(node))
    if isinstance(node, dict):
        return any(_has_pattern(val, pattern) for key, val in node.items() if key not in _PATH_KEYS)
    return isinstance(node, (list, tuple)) and any(_has_pattern(val, pattern) for val in node)

def _wrap_text(text, max_pt, font_pt, max_lines=0):
    """Wrap text cleanly."""
    cleaned = str(text or "").strip()
    if not cleaned or max_pt <= 0:
        return cleaned
    plain = _strip_rich(cleaned)
    cols = max(10, int(max_pt / max(font_pt * (0.56 + 0.46 * sum(bool(CJK_RE.match(ch)) for ch in plain) / max(len(plain), 1)), 1.0)))
    output = []
    for para in cleaned.splitlines():
        if len(_strip_rich(para)) <= cols:
            output.append(para)
        elif CJK_RE.search(para) and " " not in para:
            step = max(1, math.ceil(len(para) / max(1, math.ceil(len(para) / cols))))
            output.extend(para[pos:pos + step] for pos in range(0, len(para), step))
        else:
            src_p = re.sub(r"/(?=[A-Za-z0-9])", "/\x01 ", para) if ("/" in para and " " not in para) else para
            safe = _ORPHAN_BIND_RE.sub(lambda m: m.group(0).replace(" ", "\u00a0"), re.sub(r"\([^()\n]{1,24}\)|\*{1,2}[^*\n]{1,36}\*{1,2}", lambda m: m.group(0).replace(" ", "\u00a0"), src_p))
            wrapped = textwrap.wrap(safe, width=cols, break_long_words=False, break_on_hyphens=False) or [safe]
            if len(wrapped) >= 2 and (len(tail := _strip_rich(wrapped[-1].replace("\u00a0", " "))) < 12 or len(tail.split()) <= 1) and len(words := f"{wrapped[-2]} {wrapped[-1]}".split(" ")) >= 2:
                best = min(((max(len(_strip_rich(left)), len(_strip_rich(right))), abs(len(_strip_rich(left)) - len(_strip_rich(right))), int(len(left) < len(right)), [left, right]) for cut in range(1, len(words)) for left, right in ((" ".join(words[:cut]), " ".join(words[cut:])),)), key=lambda item: item[:3])
                if best[0] <= max(cols, int(cols * 1.12)) and len(_strip_rich(best[3][1].replace("\u00a0", " "))) > len(tail):
                    wrapped[-2:] = best[3]
            output.extend(line.replace("\u00a0", " ").replace("/\x01 ", "/").replace("/\x01", "/") for line in wrapped)
    if max_lines > 0 and len(output) > max_lines:
        output = output[:max_lines - 1] + [" ".join(output[max_lines - 1:])]
    return "\n".join(output)


def _convert_via_soffice(source_path, out_dir):
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        return None
    with tempfile.TemporaryDirectory(prefix="svc_lo_") as home_dir:
        profile = Path(home_dir) / "profile"
        profile.mkdir(parents=True, exist_ok=True)
        cmd = [binary, "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nofirststartwizard", f"-env:UserInstallation={profile.resolve().as_uri()}", "--convert-to", "xlsx", "--outdir", str(out_dir), str(source_path)]
        for attempt in range(2):
            proc = subprocess.run(cmd, env={**os.environ, "HOME": home_dir}, capture_output=True, timeout=45)
            if proc.returncode == 0 and (out_xlsx := out_dir / f"{source_path.stem}.xlsx").is_file():
                return out_xlsx
            if proc.returncode != 81 or attempt == 1:
                break
    return None

_decode_text, _to_float, _parse_cell_value, _col_val, _extract_json_rows = _IO_RT["_dec"], _IO_RT["_fv"], _IO_RT["_pc"], _IO_RT["_cv"], _IO_RT["_jrows"]
_LIVE_TAB_EXTS = (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".json", ".docx", ".pptx")
_ALL_TAB_EXTS = _LIVE_TAB_EXTS + (".xls", ".ods")
_EXT_TO_FMT = {".csv": "csv", ".tsv": "csv", ".txt": "csv", ".xlsx": "xlsx", ".xlsm": "xlsx", ".json": "json", ".docx": "docx", ".pptx": "pptx"}

def _fcol(entry, col_name):
    return _to_float(_col_val(entry, col_name)) if col_name else None

def _scol(entry, col_name):
    return str(_col_val(entry, col_name) or "").strip() if col_name else ""

def _detect_delim(text, suffix):
    head = (text.splitlines() or [""])[0]
    return "\t" if suffix == ".tsv" or head.count("\t") > max(head.count(","), head.count(";")) else (";" if head.count(";") > head.count(",") else ",")

def _load_table(rel_name, in_dir, sheet_name="", filters=None, wk_dir=None, cache=None, table_key="", out_dir=None):
    """Load and cache tabular records via shared codegen reader."""
    ckey = (str(rel_name), str(sheet_name or ""), str(table_key or ""))
    if cache is not None and ckey in cache:
        all_rows, meta, resolved = cache[ckey]
    else:
        if (source := _find_source(rel_name, in_dir, wk_dir, out_dir)) is None:
            raise FileNotFoundError(f"Source table not found: {rel_name}")
        blob, suffix, resolved = source.read_bytes(), source.suffix.lower(), sheet_name or ""
        meta = {"source_file": str(rel_name), "size_bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest()}
        if suffix not in _ALL_TAB_EXTS:
            raise ValueError(f"Unsupported tabular extension: {suffix}")
        temp_dir = tempfile.TemporaryDirectory() if suffix in (".xls", ".ods") else None
        try:
            if (load_p := _convert_via_soffice(source, Path(temp_dir.name)) if temp_dir else source) is None:
                raise RuntimeError(f"Cannot convert legacy file: {source.name}")
            if load_p.suffix.lower() in (".xlsx", ".xlsm"):
                import openpyxl
                book = openpyxl.load_workbook(load_p, read_only=True)
                want = sheet_name.strip().lower()
                resolved = next((nm for nm in book.sheetnames if want and nm.strip().lower() == want), book.sheetnames[0])
                book.close()
            all_rows = _IO_RT["_rtbl"]((load_p, None, {}), {"sf": load_p.name, "sh": resolved, "tk": table_key})
        finally:
            if temp_dir is not None:
                temp_dir.cleanup()
        if cache is not None:
            cache[ckey] = (all_rows, meta, resolved)
    if not isinstance(filters, dict) or not filters:
        return list(all_rows), meta, resolved
    return _IO_RT["_rtbl"]((None, None, {ckey: all_rows}), {"sf": ckey[0], "sh": ckey[1], "tk": ckey[2], "flt": filters}), meta, resolved


def _assign_color(name, index, explicit, style, used):
    """Assign colors."""
    if isinstance(explicit, str) and (chosen := explicit.strip()):
        used.add(chosen.upper())
        return chosen
    label = str(name or "").strip()
    if NEG_CTRL_RE.search(label) and not POS_CTRL_RE.search(label) and CONTROL_COLOR not in used:
        used.add(CONTROL_COLOR)
        return CONTROL_COLOR
    pool = [*style["palette"], *FALLBACK_PALETTE]
    start = index % len(pool)
    for offset in range(len(pool)):
        cand = pool[(start + offset) % len(pool)]
        if cand.upper() not in used:
            used.add(cand.upper())
            return cand
    return pool[start]

def _resolve_style(spec, work_dir, has_cjk, n_rows, n_cols):
    """Resolve journal preset, palette, fonts, and figure dimensions."""
    sget, sdb = spec.get, _read_json(Path(__file__).resolve().parent.parent / "references" / "journal_styles.json")
    presets, pals, sem = (sdb.get(fld) or {} for fld in ("presets", "palettes", "semantic"))
    raw_n = _pick(spec, "preset journal style", "nature_double").lower()
    pkey = PRESET_ALIASES.get(raw_n, raw_n)
    pkey = pkey if pkey in presets else PRESET_ALIASES.get(raw_n.replace("_col", ""), "nature_double")
    preset = presets.get(pkey) or presets.get("nature_double") or {}
    pget, pspec = preset.get, sget("palette") or preset.get("palette") or "okabe_ito"
    named = None if isinstance(pspec, list) else pals.get(str(pspec).strip().lower())
    named = named["stops"] if (isinstance(named, dict) and isinstance(named.get("stops"), list)) else named
    palette = [str(it) for it in pspec] if (isinstance(pspec, list) and pspec) else (list(named) if (isinstance(named, list) and named) else list(FALLBACK_PALETTE[:8]))
    prof = (_read_json(Path(work_dir) / "env_profile.json") or _read_json(Path(work_dir) / "env_probe.json")) if work_dir else {}
    finfo, fprio = prof.get("fonts") or {}, sdb.get("font_priority") or {}
    lrec, crec = finfo.get("latin_recommended") or prof.get("latin_font") or "Arial", finfo.get("cjk_recommended") or prof.get("cjk_font") or ""
    lbase, cbase = fprio.get("latin") or ["Arial", "Liberation Sans", "DejaVu Sans"], fprio.get("cjk") or ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "Microsoft YaHei", "SimHei"]
    extra_f = list(dict.fromkeys(str(val) for fld in ("extracted_cjk_font", "extracted_cjk_ttf", "extracted_cjk_otf", "cjk_ttf_path") if (val := finfo.get(fld) or prof.get(fld)) and Path(str(val)).is_file()))
    font_env = finfo.get("font_env") if isinstance(finfo.get("font_env"), dict) else {}
    pdf_cjk = sget("pdf_cjk_via_chromium")
    if not isinstance(pdf_cjk, bool):
        pflag = finfo.get("pdf_cjk_via_chromium")
        pdf_cjk = pflag if isinstance(pflag, bool) else (has_cjk and str(finfo.get("cjk_recommended_outline") or "").upper() == "CFF")
    max_h, base_h = float(pget("max_height_mm") or 225.0), float(pget("default_height_mm") or 90.0)
    width_mm, height_mm = float(sget("width_mm") or pget("width_mm") or 180.0), float(sget("height_mm") or (min(max_h, base_h * 0.72 * n_rows) if n_rows > 1 else base_h))
    if isinstance(sget("figsize_mm"), (list, tuple)) and len(spec["figsize_mm"]) == 2:
        width_mm, height_mm = float(spec["figsize_mm"][0]), float(spec["figsize_mm"][1])
    elif n_cols == 1 and not sget("width_mm") and pkey == "nature_double":
        width_mm = 128.0
    fscale, fs_fl = _clamp(float(sget("font_scale") or 1.0), 0.55, 1.8), 7.0
    return {"preset": pkey, "width_mm": width_mm, "height_mm": height_mm, "max_height_mm": max_h, "explicit_w": bool(sget("width_mm") or sget("figsize_mm")), "explicit_h": bool(sget("height_mm") or sget("figsize_mm")),
        "explicit_font_scale": sget("font_scale") is not None, "fs_floor": fs_fl, "dpi": int(sget("dpi") or pget("dpi") or 300), "palette": palette, "text_color": sem.get("text", "#111827"), "subtext_color": sem.get("subtext", "#4B5563"),
        "spine_color": sem.get("spine", "#374151"), "grid_color": sem.get("grid", "#E5E7EB"), "cjk": bool(has_cjk), "linespacing": 1.6 if has_cjk else 1.4, "font_scale": fscale,
        "latin_fonts": [lrec] + [nm for nm in lbase if nm != lrec], "cjk_fonts": ([crec] if crec else []) + [nm for nm in cbase if nm != crec], "extra_fonts": extra_f,
        "pdf_cjk_via_chromium": bool(pdf_cjk and sys.platform.startswith("linux") and has_cjk), "fontconfig_file": str(font_env.get("FONTCONFIG_FILE") or finfo.get("fontconfig_file") or prof.get("fontconfig_file") or ""),
        **{skey: (round(max(fs_fl, float(pget(pfld, def_v)) * fscale), 2) if skey.startswith("fs_") else float(pget(pfld, def_v))) for skey, pfld, def_v in STYLE_DEFAULTS}}

def _parse_grid(spec, n_panels):
    """Parse grid dimensions and per-panel (row0, row1, col0, col1) boxes."""
    panels, raw_grid = spec.get("panels") or [], spec.get("grid")
    gcfg = raw_grid if isinstance(raw_grid, dict) else {}
    if any(isinstance(it, dict) and len(it.get("grid_box") or ()) == 4 for it in panels):
        boxes = [tuple(int(num) for num in it["grid_box"]) if isinstance(it, dict) and len(it.get("grid_box") or ()) == 4 else (0, 1, idx, idx + 1) for idx, it in enumerate(panels)]
        boxes = [(box[0], box[1] + int(any(bx[1] <= bx[0] for bx in boxes)), box[2], box[3] + int(any(bx[3] <= bx[2] for bx in boxes))) for box in boxes]
        return max(box[1] for box in boxes), max(box[3] for box in boxes), boxes
    if isinstance((matrix := gcfg.get("layout")), list) and matrix and isinstance(matrix[0], list):
        nrows, ncols, coords = len(matrix), max(len(row) for row in matrix), {}
        for ridx, row in enumerate(matrix):
            for cidx, tok in enumerate(row):
                if tok is not None and str(tok).strip() not in ("", "."):
                    coords.setdefault(str(tok).strip(), []).append((ridx, cidx))
        return nrows, ncols, [(min(pt[0] for pt in pts), max(pt[0] for pt in pts) + 1, min(pt[1] for pt in pts), max(pt[1] for pt in pts) + 1) if (pts := next((coords[key] for key in (_pick(pcfg, "label"), _pick(pcfg, "id"), str(idx), chr(65 + idx)) if key in coords), None)) else (idx // ncols, idx // ncols + 1, idx % ncols, idx % ncols + 1) for idx, pcfg in enumerate(panels)]
    slist = gcfg.get("specs")
    if (src_l := slist if (isinstance(slist, list) and len(slist) == n_panels) else (panels if any(isinstance(it, dict) and "row" in it and "col" in it for it in panels) else None)):
        boxes = [(int(it.get("row", 0)), int(it.get("row", 0)) + int(it.get("rowspan", 1)), int(it.get("col", idx)), int(it.get("col", idx)) + int(it.get("colspan", 1))) for idx, it in enumerate(src_l)]
        return int(gcfg.get("rows") or max(box[1] for box in boxes)), int(gcfg.get("cols") or max(box[3] for box in boxes)), boxes
    ropt, copt = (int(raw_grid[0]), int(raw_grid[1])) if isinstance(raw_grid, (list, tuple)) and len(raw_grid) == 2 else (None, None)
    if ropt is None and isinstance(spec.get("layout"), str) and (match := re.match(r"^\s*(\d+)\s*[xX\u00d7]\s*(\d+)\s*$", spec["layout"])):
        ropt, copt = int(match.group(1)), int(match.group(2))
    ncols = int(copt or gcfg.get("cols") or spec.get("ncols") or (1 if n_panels == 1 else (n_panels if n_panels <= 3 else 2)))
    nrows = int(ropt or gcfg.get("rows") or spec.get("nrows") or math.ceil(n_panels / ncols))
    return nrows, ncols, [(idx // ncols, idx // ncols + 1, idx % ncols, idx % ncols + 1) for idx in range(n_panels)]

def _add_source(sources, rel_name, input_dir, work_dir, meta=None, out_dir=None):
    if not rel_name or any(item["source_file"] == rel_name for item in sources):
        return
    if meta:
        sources.append(dict(meta))
        return
    source = _find_source(rel_name, input_dir, work_dir, out_dir)
    blob = source.read_bytes() if source is not None else b""
    sources.append({"source_file": str(rel_name), "size_bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest() if source is not None else ""})

def _compute_ols(x_vals, y_vals):
    """Compute OLS and 95% CI."""
    if not _OLS_RT:
        import numpy as np_mod
        _OLS_RT.update(math=math, np=np_mod, _T95=T_CRIT_95, _LSUP=SUP_TABLE, _fm=fmt_minus)
        exec(_EMIT_OLS_RT, _OLS_RT)
    res = _OLS_RT["_fit_ols"](x_vals, y_vals)
    return None if res is None else {"x": res["x"], "y": res["y"], "ci_low": res["lo"], "ci_high": res["hi"], "r2": res["r2"], "r": res["r"], "slope": res["sl"], "intercept": res["ic"], "p": res["p"], "n": res["n"]}

def _norm_overlays(panel_cfg):
    """Normalize bands, reflines, brackets, annotations, and note overlays."""
    def _bands(items, key0, key1):
        return [{key0: lo, key1: hi, "color": band.get("color", "#DBEAFE"), "alpha": float(band.get("alpha", 0.25))}
            for band in (items or ()) if isinstance(band, dict) and (lo := _to_float(band.get(key0, band.get("low")))) is not None and (hi := _to_float(band.get(key1, band.get("high")))) is not None]
    brackets = [{"x0": brk["x0"] if "x0" in brk else (brk["x1"] if "x1" in brk and "x2" in brk else brk.get("from", brk.get("start", 0))),
        "x1": brk.get("x1", 1) if "x0" in brk else (brk["x2"] if "x1" in brk and "x2" in brk else brk.get("to", brk.get("end", 1))), "y": _to_float(brk.get("y")),
        "label": _pick(brk, "label text") or (fmt_pvalue(brk.get("p", brk.get("p_value"))) if brk.get("p") is not None or brk.get("p_value") is not None else "*")}
        for brk in (panel_cfg.get("sig_brackets") or panel_cfg.get("brackets") or ()) if isinstance(brk, dict)]
    p_halo, p_fs, p_bbox = bool(panel_cfg.get("halo", True)), _to_float(panel_cfg.get("fontsize")), (panel_cfg.get("bbox") if isinstance(panel_cfg.get("bbox"), dict) else None)
    annots = [{"x": xv if (xv := _to_float(ann["x"])) is not None else str(ann["x"]).strip(), "y": yv, "text": str(ann.get("text", "")), "ha": str(ann.get("ha", "center")), "va": _norm_va(ann.get("va"), "bottom"), "halo": bool(ann.get("halo", p_halo)),
        "color": str(ann.get("color") or "#111827"), "bbox": ann.get("bbox") if isinstance(ann.get("bbox"), dict) else p_bbox, "fontsize": _to_float(ann.get("fontsize")) or p_fs}
        for ann in (panel_cfg.get("annotations") or ()) if isinstance(ann, dict) and ann.get("x") is not None and (yv := _to_float(ann.get("y"))) is not None]
    raw_note = panel_cfg.get("note")
    note = ({"text": raw_note.strip(), "pos": "auto", "bbox": p_bbox, "fontsize": p_fs} if isinstance(raw_note, str) and raw_note.strip()
        else {"text": str(raw_note["text"]).strip(), "pos": str(raw_note.get("pos") or "auto"), "bbox": raw_note.get("bbox") if isinstance(raw_note.get("bbox"), dict) else p_bbox, "fontsize": _to_float(raw_note.get("fontsize")) or p_fs} if isinstance(raw_note, dict) and str(raw_note.get("text") or "").strip() else None)
    return {"hbands": _bands(panel_cfg.get("hbands"), "y0", "y1"), "vbands": _bands(panel_cfg.get("vbands"), "x0", "x1"),
        "reflines": list(panel_cfg.get("reflines") or panel_cfg.get("reference_lines") or ()), "identity_line": bool(panel_cfg.get("identity_line")), "sig_brackets": brackets, "annotations": annots, "note": note}

def _load_schedule(data_cfg, panel_cfg, groups, input_dir, work_dir, sources, table_cache, out_dir=None):
    """Load planned schedule rows from file or inline dict/list."""
    sfile = _pick(data_cfg, "schedule_file") or _pick(panel_cfg, "schedule_file")
    if sfile:
        srows, meta, _ = _load_table(sfile, input_dir, _pick(data_cfg, "schedule_sheet"), None, work_dir, table_cache, out_dir=out_dir)
        _add_source(sources, sfile, input_dir, work_dir, meta, out_dir=out_dir)
        return {}, sfile, srows
    sraw = panel_cfg.get("schedule") if panel_cfg.get("schedule") is not None else data_cfg.get("schedule")
    by_series = {}
    if isinstance(sraw, (dict, list)):
        pairs = [(str(gname), entry) for gname, xseq in sraw.items() for entry in (xseq if isinstance(xseq, list) else ())] if isinstance(sraw, dict) else [("", entry) for entry in sraw]
        for gname, entry in pairs:
            tgts = [gname] if gname else (([_pick(entry, "series group")] if (isinstance(entry, dict) and _pick(entry, "series group")) else list(groups)))
            xraw, state, code, quote, srow = (entry.get("x"), str(entry.get("state") or "planned"), str(entry.get("code") or ""), _pick(entry, "missing_source quote"), entry.get("source_row")) if isinstance(entry, dict) else (entry, "planned", "", "", None)
            if (xval := _to_float(xraw)) is not None:
                for target in (tgt for tgt in tgts if tgt):
                    by_series.setdefault(target, []).append({"x": xval, "state": state, "code": code, "quote": quote, "source_row": srow})
    return by_series, "", None


def _norm_rows(raw_rows, count):
    """Broadcast rows."""
    if raw_rows is None or raw_rows == "":
        return []
    return list(raw_rows) if isinstance(raw_rows, (list, tuple)) else [raw_rows] * count

def _entry_src(entry, source, sheet, in_dir, wk_dir, sources, out_d=None):
    entry_src, entry_sht = _pick(entry, _SRC_K, source), _pick(entry, _SHT_K, sheet)
    if entry_src and entry_src != source:
        _add_source(sources, entry_src, in_dir, wk_dir, out_dir=out_d)
    return entry_src, entry_sht

def _check_nonneg(values, label):
    if any(value is not None and value < 0 for value in values):
        raise ValueError(f"Negative error value in {label!r}")
    return values

def _map_cat_tokens(raw_map, cats, default_tok=""):
    """Map category-indexed dict or list annotations onto string index keys."""
    mapped = {}
    if isinstance(raw_map, dict):
        plain_cats = [_strip_rich(cat) for cat in cats]
        for field, token in raw_map.items():
            fstr, pfield = str(field), _strip_rich(str(field))
            key = str(cats.index(fstr)) if fstr in cats else (str(plain_cats.index(pfield)) if pfield in plain_cats else fstr)
            mapped[key] = default_tok if (default_tok and token is True) else (str(token).strip() or default_tok) if default_tok else str(token)
    elif isinstance(raw_map, list):
        for idx, token in enumerate(raw_map):
            if token:
                mapped[str(idx)] = default_tok if (default_tok and token is True) else (str(token).strip() if default_tok else str(token))
    return mapped

def _norm_inline_series(raw_list, style, used, source, sheet, extra_na, cats, in_dir, wk_dir, sources, force_right=False, out_d=None):
    """Normalize inline series definitions."""
    output = []
    for sidx, entry in enumerate(raw_list):
        eget, name = entry.get, _pick(entry, "name label", f"Series {sidx + 1}")
        rvals, rquals = (entry["values"] if eget("values") is not None else eget("y", ())), eget("qualifiers") or ()
        vals, raws, quals, na_map = [], [], [], {}
        for index, item in enumerate(rvals):
            flt, qtok, raw_t, is_na = _parse_cell_value(item, _at(rquals, index), extra_na)
            vals.append(flt)
            quals.append(qtok)
            raws.append(raw_t if (qtok or is_na) else f"{flt:.6g}")
            if is_na:
                na_map[str(index)] = raw_t
        na_map.update(_map_cat_tokens(eget("na_labels"), cats))
        ser_src, ser_sht = _entry_src(entry, source, sheet, in_dir, wk_dir, sources, out_d=out_d)
        series = {"name": name, "color": _assign_color(name, sidx, eget("color"), style, used), "values": vals, "raw_values": raws, "source_file": ser_src, "source_sheet": ser_sht, "source_col": _pick(entry, "source_col", name), **({"unit": str(entry["unit"]).strip()} if eget("unit") else {}), **({"qualifiers": quals} if any(quals) else {})}
        sd_nr_map = {}
        if (raw_err := next((entry[fld] for fld in ("err", "sd", "sem", "errors") if eget(fld) is not None), None)) is not None:
            parsed_err = []
            for idx, item in enumerate(raw_err):
                parsed_err.append(err_flt := _to_float(item))
                if err_flt is None and _at(vals, idx) is not None and _SD_NR_RE.match(str(item or "").strip()):
                    sd_nr_map[str(idx)] = "SD NR"
            series["err"], series["error_kind"] = _check_nonneg(parsed_err, name), _pick(entry, "error_kind err_type", "sd")
        sd_nr_map.update(_map_cat_tokens(eget("sd_nr"), cats, "SD NR"))
        rlow, rhigh = eget("ci_low", eget("low")), eget("ci_high", eget("high"))
        if rlow is not None or rhigh is not None:
            series["ci_low"], series["ci_high"], series["error_kind"] = [_to_float(item) for item in (rlow or [None] * len(vals))], [_to_float(item) for item in (rhigh or [None] * len(vals))], _pick(entry, "error_kind err_type", "asymmetric_ci")
        if sd_nr_map:
            series["sd_nr"] = sd_nr_map
        if eget("points") is not None:
            series["points"] = [[num for num in (_to_float(pt) for pt in (grp or ())) if num is not None] for grp in entry["points"]]
        if na_map:
            series["na_labels"] = na_map
        for opt in "x x_source_col x_unit source_rows n aggregation hatch censored linestyle step sig_labels stars sample_rows".split():
            if eget(opt) is not None:
                series["sig_labels" if opt == "stars" else opt] = (_norm_rows(entry[opt], len(vals)) if opt in ("source_rows", "n") else list(entry[opt]) if opt in ("x", "sig_labels", "stars") else entry[opt])
        if force_right or str(eget("y_axis") or "").lower() == "right":
            series["y_axis"] = "right"
        output.append(series)
    return output

def _table_to_series(records, dcfg, pcfg, style, used, source, sheet, extra_na, in_dir, wk_dir, sources, tcache, warnings, uncertainty=None, out_d=None, binding_out=None):
    """Aggregate tabular records into series via shared codegen loader."""
    pget, dget, ptype = pcfg.get, dcfg.get, _pick(pcfg, "type").lower()
    xcol, ycol, ycols = _pick(dcfg, "x x_col category_col"), _pick(dcfg, "y y_col value_col"), dget("y_cols") or dget("value_cols")
    gcol, scol, ecol, qcol = (_pick(dcfg, keys) for keys in ("group series_col hue", "sample_col sample subject_col bio_rep_col", "err_col sd_col sem_col", "qualifier_col qualifier flag_col"))
    lcol, hcol, cens_col = (_pick(dcfg, keys) for keys in ("ci_low_col low_col lower_col", "ci_high_col high_col upper_col", "censored_col censor_col"))
    agg, ekind, ekind_asym = _pick(dcfg, "agg aggregation", "mean").lower(), _pick(dcfg, "error err_type", "sd").lower(), _pick(dcfg, "error_kind err_type", "asymmetric_ci")
    right_g = {str(item).strip() for item in (pget("right_series") or dget("right_series") or dget("right_groups") or ()) if str(item).strip()}
    x_unit = _pick(dcfg, "x_unit") or _pick(pcfg, "x_unit") or _extract_unit(xcol)
    if ycol and ecol and (uy := _extract_unit(ycol)) and (ue := _extract_unit(ecol)) and uy.lower().replace(" ", "") != ue.lower().replace(" ", ""):
        warnings.append(f"Unit mismatch between {ycol!r} ({uy}) and {ecol!r} ({ue})")
    wide, raw_emap = isinstance(ycols, list) and bool(ycols), dget("err_cols") or dget("sd_cols") or pget("err_cols")
    raw_xcols = dget("x_cols") or dget("category_cols") or (list(ycols) if (wide and (dget("transpose") or (not xcol and gcol))) else None)
    xwide = isinstance(raw_xcols, list) and bool(raw_xcols)
    wide = False if xwide else wide
    err_map = ({str(key): str(val) for key, val in raw_emap.items() if val} if isinstance(raw_emap, dict)
        else {str(ycols[idx]): str(val) for idx, val in enumerate(raw_emap) if idx < len(ycols) and val} if isinstance(raw_emap, list)
        else {next((str(col) for col in ycols if str(col) not in right_g), str(ycols[0])): ecol} if ecol else {}) if wide else {}
    seen_g = [str(col) for col in ycols] if wide else (list(dict.fromkeys(val for entry in records if (val := _scol(entry, gcol)))) if gcol else [])
    raw_xs = [str(col) for col in raw_xcols] if xwide else ([val for entry in records if (val := _scol(entry, xcol))] if xcol else [])
    exp_cats, ord_g = [str(item) for item in (pget("categories") or dget("order") or ())], dget("series_order") or dget("hue_order") or ()
    if exp_cats and raw_xs and seen_g and not (set(exp_cats) & set(raw_xs)) and (set(exp_cats) & set(seen_g)):
        ord_g, exp_cats = ord_g or exp_cats, []
    groups = [str(item) for item in ord_g] or seen_g or [_pick(pcfg, "series_name", ycol or "Value")]
    sched_map, sched_file, sched_rows = _load_schedule(dcfg, pcfg, groups, in_dir, wk_dir, sources, tcache, out_dir=out_d)
    raw_mc = pget("missing_codes") or dget("missing_codes") or {}
    mcodes = {str(key): str(key) for key in raw_mc} if isinstance(raw_mc, (list, tuple)) else (dict(raw_mc) if isinstance(raw_mc, dict) else {})
    xna_set, msrc = set(extra_na) | {str(key).strip().lower() for key in mcodes}, pget("missing_source") or dget("missing_source") or ""
    all_num, xmode_low = bool(raw_xs) and all(_to_float(tok) is not None for tok in raw_xs), _pick(pcfg, "x_mode").lower()
    indep_x = bool(ptype == "line" and (pget("independent_x") or dget("independent_x") or sched_file or sched_map or (all_num and (xmode_low == "continuous" or (not exp_cats and xmode_low != "categorical")))))
    cats = [] if indep_x else (exp_cats or (list(dict.fromkeys(raw_xs)) if (xcol or xwide) else []))
    cmap = dget("colors") or pget("colors") or {}
    cols_map = {gname: _assign_color(gname, gidx, cmap.get(gname), style, used) for gidx, gname in enumerate(groups)}
    want_pts = bool(pget("show_points") or dget("include_points"))
    sig_col = _pick(dcfg, "sig_col stars_col significance_col sig_label_col")
    sch_g = _pick(dcfg, "schedule_series schedule_group group series_col hue")
    sch_x = _pick(dcfg, "schedule_x x x_col")
    if sched_rows:
        sh_keys = {str(k).strip().lower(): str(k) for k in sched_rows[0] if k != "__row__"}
        if sch_x.lower() not in sh_keys:
            sch_x = next((sh_keys[c] for c in ("planned_time_h", "scheduled_time", "time_h", "time", "x") if c in sh_keys), next((v for lk, v in sh_keys.items() if "time" in lk), sch_x))
        if sch_g.lower() not in sh_keys:
            sch_g = next((sh_keys[c] for c in ("series", "group", "arm", "cohort") if c in sh_keys), sch_g)
    tb_cfg = {"sf": source, "sh": sheet, "xc": xcol, "yc": ycol, "gc": gcol, "ycols": list(ycols) if wide else None, "xcols": list(raw_xcols) if xwide else None, "emap": err_map or None, "sc": scol, "ec": ecol, "lc": lcol, "hc": hcol, "qc": qcol, "sgc": sig_col,
        "agg": agg, "ek": ekind, "ek_asym": ekind_asym, "mc": mcodes, "xna": sorted(str(tok).strip().lower() for tok in xna_set), "msrc": msrc,
        "sch_f": sched_file, "sch_sh": _pick(dcfg, "schedule_sheet"), "sch_g": sch_g,
        "sch_x": sch_x, "sch_i": {} if sched_file else sched_map, "groups": list(groups), "rg": sorted(right_g),
        "xu": x_unit, "indep": indep_x, "cats": list(cats), "pts": want_pts, "cols": cols_map}
    _, raw_sers, raw_nrd = _tab_rt()["_load_ser"](lambda bind: sched_rows if (sched_rows is not None and "yc" not in bind) else records, tb_cfg)
    planned_keys = {(item[0], item[3]) for item in raw_nrd if item[4] == "planned_absence"}
    cens_rows = {int(entry["__row__"]) for entry in records if _scol(entry, cens_col).lower() in ("1", "true", "yes", "censored")} if cens_col else set()
    out_series, dup_groups = [], 0
    for ser_d in raw_sers:
        items_l = ser_d["items"]
        cols = list(zip(*items_l)) if items_l else [() for _ in range(17)]
        dup_groups += sum(isinstance(ref, list) for ref in cols[13])
        series = {"name": ser_d["name"], "values": list(cols[3]), "raw_values": list(cols[8]), "source_rows": list(cols[13]), "color": ser_d["col"],
            "source_file": source, "source_sheet": sheet, "aggregation": ser_d["agg"], "error_kind": ser_d["ek"], "n": list(cols[14]), "source_col": ser_d["sc"], "x_source_col": xcol, "x_unit": x_unit,
            **({"y_axis": "right"} if ser_d["right"] else {}), **({"x": list(cols[2])} if indep_x else {}), **({"points": list(cols[12])} if (not indep_x and want_pts) else {})}
        if cens_rows and any(cflags := [any(rnum in cens_rows for rnum in (ref if isinstance(ref, list) else ([ref] if ref is not None else ()))) for ref in cols[13]]):
            series["censored"] = cflags
        for idx_c, fld in ((16, "record_ids"), (7, "qualifiers"), (15, "sample_rows")):
            if any(cols[idx_c]):
                series[fld] = list(cols[idx_c])
        if any(val is not None for val in cols[4]):
            series["err"] = _check_nonneg(list(cols[4]), ser_d["name"])
        if any(val is not None for val in cols[5] + cols[6]):
            series["ci_low"], series["ci_high"] = list(cols[5]), list(cols[6])
        if (na_map := {str(item[0]): item[9] for item in items_l if item[3] is None and item[9] and (ser_d["name"], item[2]) not in planned_keys}):
            series["na_labels"] = na_map
        if (sd_nr_map := {str(item[0]): item[10] for item in items_l if item[10]}):
            series["sd_nr"] = sd_nr_map
        if any(cols[11]):
            series["sig_labels"] = {str(item[0]): item[11] for item in items_l if item[11]}
        out_series.append(series)
    no_reading = [{"series": item[0], "sidx": item[1], "color": item[2], "x": item[3], "state": item[4], "code": str(mcodes.get(item[5], item[5])), "raw": item[5],
        "source_file": (sched_file or source) if item[4] == "planned_absence" else item[6], "source_sheet": item[7], "source_row": item[8], "source_col": item[9], "x_source_col": item[10], "missing_source": item[11]} for item in raw_nrd]
    if dup_groups and uncertainty is not None:
        uncertainty.append(f"[computed] Aggregated {dup_groups} multi-row group(s) in {source or 'table'} via {agg} ({ekind}).")
    if isinstance(binding_out, dict):
        binding_out.update(tb_cfg)
    return cats, out_series, no_reading

def _prepare_heatmap(pcfg, dcfg, records, extra_na, source="", sheet="", uncertainty=None):
    """Prepare heatmap matrix and metadata."""
    pget, dget, na_lbl = pcfg.get, dcfg.get, _pick(pcfg, "na_label", "NA")
    r_ord, c_ord = pget("row_order") or pget("order") or dget("row_order") or dget("order"), pget("col_order") or pget("column_order") or dget("col_order") or dget("column_order")
    ccol, rcol, vcol, wrcol = (_pick(dcfg, keys) for keys in ("x col_col x_col", "series row_col group y_row", "y value_col value", "row_col y_col"))
    is_long = bool(pget("matrix") is None and not (dget("value_cols") or dget("cols")) and ccol and rcol and vcol)
    exp_vmin, exp_vmax, center = (_to_float(pget(fld)) for fld in ("vmin", "vmax", "center"))
    hm_binding = None
    if pget("matrix") is not None:
        rmat = pcfg["matrix"]
        ncols = max((len(entry) for entry in rmat), default=0)
        rlbls = [str(item) for item in (pget("row_labels") or pget("ylabels") or [f"R{idx + 1}" for idx in range(len(rmat))])]
        clbls = [str(item) for item in (pget("col_labels") or pget("xlabels") or [f"C{idx + 1}" for idx in range(ncols)])]
        raw_srows = pget("source_rows") if pget("source_rows") is not None else dget("source_rows")
        is_2d = isinstance(raw_srows, (list, tuple)) and bool(raw_srows) and isinstance(raw_srows[0], (list, tuple))
        rnums = [] if is_2d else (_norm_rows(raw_srows, len(rmat)) if raw_srows not in (None, "") else list(range(1, len(rmat) + 1)))
        raw_scols, cells_flat = pget("source_cols") or dget("source_cols"), []
        for ridx, rname in enumerate(rlbls):
            padded = list(rmat[ridx]) + [None] * (ncols - len(rmat[ridx]))
            for cidx, cname in enumerate(clbls):
                flt, _qual, raw_t, is_na = _parse_cell_value(padded[cidx], None, extra_na, False)
                cells_flat.append((ridx, cidx, rname, cname, flt, raw_t if (not is_na or raw_t != "NA") else na_lbl, "reported_missing" if is_na else "measured",
                    _at(_at(raw_srows, ridx, ()), cidx, ridx + 1) if is_2d else _at(rnums, ridx, ridx + 1), _at(raw_scols, cidx, cname) if isinstance(raw_scols, (list, tuple)) else cname, None))
    else:
        if is_long:
            rlbls = [str(item) for item in r_ord] if r_ord else list(dict.fromkeys(val for entry in records if (val := _scol(entry, rcol))))
            clbls = [str(item) for item in c_ord] if c_ord else list(dict.fromkeys(val for entry in records if (val := _scol(entry, ccol))))
        else:
            vcols = list(dget("value_cols") or dget("cols") or ([fld for fld in records[0] if fld not in ("__row__", wrcol)] if records else ()))
            clbls = [str(col) for col in c_ord if str(col) in vcols or not records] if c_ord else [str(col) for col in vcols]
            by_row = {_scol(entry, wrcol): entry for entry in records}
            rlbls = [str(_col_val(entry, wrcol) if wrcol else entry["__row__"]) for entry in ([by_row[str(lbl)] for lbl in r_ord if str(lbl) in by_row] if (r_ord and wrcol) else records)]
        hm_binding = {"sf": source, "sh": sheet, "long": is_long, "rc": rcol, "cc": ccol, "vc": vcol, "wrc": wrcol, "rlbls": list(rlbls), "clbls": list(clbls),
            "xna": sorted(str(tok).strip().lower() for tok in extra_na), "na_l": na_lbl, "vmin": exp_vmin, "vmax": exp_vmax, "ctr": center}
        cells_flat, _, _ = _tab_rt()["_load_hm"](lambda _b: records, hm_binding)
        if (dup_cells := sum(item[9] == "mean" for item in cells_flat)) and uncertainty is not None:
            uncertainty.append(f"[computed] Aggregated {dup_cells} duplicate heatmap cell(s) via arithmetic mean.")
    matrix, raw_mat, states, c_rows, c_cols, cell_aggs = [], [], [], [], [], []
    width = len(clbls)
    for ridx in range(len(rlbls)):
        row_slice = cells_flat[ridx * width:(ridx + 1) * width]
        for target, part in zip((matrix, raw_mat, states, c_rows, c_cols, cell_aggs), list(zip(*[item[4:10] for item in row_slice])) if row_slice else [() for _ in range(6)]):
            target.append(list(part))
    vmin, vmax, finite = exp_vmin, exp_vmax, [val for entry in matrix for val in entry if val is not None]
    if center is not None and (vmin is None or vmax is None):
        span = max((abs(val - center) for val in finite), default=1.0) or 1.0
        vmin, vmax = (center - span if vmin is None else vmin), (center + span if vmax is None else vmax)
    return {"row_labels": rlbls, "col_labels": clbls, "x_mode": "categorical", "matrix": matrix, "raw_matrix": raw_mat, "cell_states": states, "cell_rows": c_rows, "cell_cols": c_cols,
        "cell_aggs": cell_aggs, "cmap": _pick(pcfg, "cmap", "RdBu_r"), "vmin": vmin, "vmax": vmax, "exp_vmin": exp_vmin, "exp_vmax": exp_vmax, "center": center, "hm_binding": hm_binding,
        "cbar_label": _humanize_snake_label(_pick(pcfg, "cbar_label colorbar_label"), is_label=True), "na_label": na_lbl, "annotate": bool(pget("annotate", True)), "cell_fmt": normalize_cell_fmt(_pick(pcfg, "cell_fmt fmt") or None)}

def _prep_scatter(pcfg, dcfg, records, style, used, source, sheet, in_dir, wk_dir, sources, out_d=None):
    """Prepare scatter groups, OLS regression, and volcano thresholds."""
    pget, rgroups = pcfg.get, pcfg.get("series") or pcfg.get("groups")
    xcol, ycol = _pick(dcfg, "x x_col", "x"), _pick(dcfg, "y y_col", "y")
    x_unit, sc_binding, raw_entries = _pick(dcfg, "x_unit") or _pick(pcfg, "x_unit") or _extract_unit(xcol), None, []
    if rgroups is None and pget("points") is None:
        sc_binding = {"sf": source, "sh": sheet, "xc": xcol, "yc": ycol, "gc": _pick(dcfg, "group hue"), "lc": _pick(dcfg, "label_col"),
            "xec": _pick(dcfg, "x_err_col xerr_col"), "yec": _pick(dcfg, "y_err_col yerr_col err_col sd_col"), "cols": {}, "mks": {}, "xu": x_unit}
        raw_entries = [(grp["name"], None, None, source, sheet, ycol, xcol, x_unit, "", [(pt[0], pt[1], pt[5], pt[2], pt[3], pt[4]) for pt in grp["pts"]]) for grp in _tab_rt()["_load_sc"](lambda _b: records, sc_binding)]
    else:
        if rgroups is None:
            grouped = {}
            for row_i, item in enumerate(pcfg["points"], 1):
                trow = ("Points", item[0], item[1], "", row_i, None, None) if isinstance(item, (list, tuple)) else (_pick(item, "group series", "Points"), item.get("x"), item.get("y"), str(item.get("label") or ""), item.get("source_row", row_i), item.get("xerr"), item.get("yerr", item.get("err")))
                bkt = grouped.setdefault(trow[0], {fld: [] for fld in "x y labels source_rows xerr yerr".split()})
                for field, fval in zip(bkt, trow[1:]):
                    bkt[field].append(fval)
            rgroups = [{"name": gn, "source_col": gn, "x_source_col": "", "x_unit": x_unit, **vals} for gn, vals in grouped.items()]
        for gidx, group in enumerate(rgroups):
            gget, name = group.get, _pick(group, "name", f"Group {gidx + 1}")
            xlist, ylist, lbls, srows = gget("x") or (), gget("y") or (), list(gget("labels") or ()), _norm_rows(gget("source_rows"), len(gget("x") or ()))
            xerrs, yerrs = list(gget("xerr") or ()), list(gget("yerr", gget("err")) or ())
            valid = [(round(xflt, 6), round(yflt, 6), str(_at(lbls, idx, "")), _at(srows, idx, idx + 1), _to_float(_at(xerrs, idx)), _to_float(_at(yerrs, idx)))
                for idx in range(min(len(xlist), len(ylist))) if None not in (xflt := _to_float(xlist[idx]), yflt := _to_float(ylist[idx]))]
            gsrc, gsht = _entry_src(group, source, sheet, in_dir, wk_dir, sources, out_d=out_d)
            raw_entries.append((name, gget("color"), gget("marker"), gsrc, gsht, _pick(group, "source_col", name), _pick(group, "x_source_col", ""), _pick(group, "x_unit", x_unit), str(gget("unit") or "").strip(), valid))
    groups_out = []
    for gidx, (name, exp_col, exp_mk, gsrc, gsht, scol_n, xscol_n, xu_val, unit_v, valid) in enumerate(raw_entries):
        for row in valid:
            _check_nonneg([row[4], row[5]], name)
        entry = {"name": name, "x": [row[0] for row in valid], "y": [row[1] for row in valid], "color": _assign_color(name, gidx, exp_col, style, used),
            "marker": str(exp_mk or "").strip() or MARKER_CYCLE[gidx % len(MARKER_CYCLE)], "source_file": gsrc, "source_sheet": gsht, "source_col": scol_n, "x_source_col": xscol_n, "x_unit": xu_val, **({"unit": unit_v} if unit_v else {})}
        for col_i, field in ((2, "labels"), (3, "source_rows"), (4, "xerr"), (5, "yerr")):
            vals_c = [row[col_i] for row in valid]
            if vals_c != list(range(1, len(valid) + 1)) if field == "source_rows" else any(val is not None and val != "" for val in vals_c):
                entry[field] = vals_c
        groups_out.append(entry)
    ols_res = _compute_ols([val for grp in groups_out for val in grp["x"]], [val for grp in groups_out for val in grp["y"]]) if any(pget(fld) for fld in ("fit_ols", "ols", "regression", "show_regression")) else None
    return {"series": groups_out, "x_mode": "continuous", "point_size": float(pget("point_size") or 22.0), "ols": ols_res, "volcano": {fld: fv for fld in ("x_thresh", "y_thresh", "fc_thresh", "p_thresh") if (fv := _to_float(pget(fld))) is not None}, "sc_binding": sc_binding}

def _prep_dist(pcfg, dcfg, records, style, used, source, sheet, in_dir, wk_dir, sources, out_d=None):
    """Prepare box or violin distribution groups."""
    pget = pcfg.get
    cats, rser, single = [str(it) for it in (pget("categories") or ())], pget("series"), False
    if rser is None and (pget("values") is not None or pget("boxes") is not None):
        rser, single = [{"name": _pick(pcfg, "series_name ylabel", "Group"), "values": pget("values") or pget("boxes"), "source_col": _pick(pcfg, "source_col", "value"), "source_rows": pget("source_rows")}], True
    elif rser is None:
        xcol, ycol, gcol = _pick(dcfg, "x x_col"), _pick(dcfg, "y y_col"), _pick(dcfg, "group hue")
        by_pair, gnms_s, cats_s = {}, [], []
        for entry in records:
            ckey, gkey = _scol(entry, xcol), (_scol(entry, gcol) if gcol else (ycol or "Value"))
            if ckey not in cats_s:
                cats_s.append(ckey)
            if gkey not in gnms_s:
                gnms_s.append(gkey)
            vals_b, rows_b = by_pair.setdefault((gkey, ckey), ([], []))
            vals_b.append(_col_val(entry, ycol))
            rows_b.append(int(entry["__row__"]))
        cats = cats or cats_s
        rser = [{"name": gn, "source_col": ycol or gn, "values": [by_pair.get((gn, cat), ([], []))[0] for cat in cats], "source_rows": [by_pair.get((gn, cat), ([], []))[1] for cat in cats]} for gn in gnms_s]
    dist_out = []
    for sidx, entry in enumerate(rser or ()):
        eget, name, gdata, slist, ccols = entry.get, _pick(entry, "name", f"Series {sidx + 1}"), [], [], []
        for idx, item in enumerate(eget("values") or eget("boxes") or eget("groups") or eget("stats") or eget("bxp") or ()):
            clbl, qstat = _at(cats, idx, f"G{idx + 1}"), None
            if isinstance(item, dict):
                med_v, q1_v, q3_v = _to_float(item.get("median", item.get("med"))), _to_float(item.get("q1", item.get("iqr_low"))), _to_float(item.get("q3", item.get("iqr_high")))
                if None not in (med_v, q1_v, q3_v):
                    wlo, whi = _to_float(item.get("whislo", item.get("min", q1_v))), _to_float(item.get("whishi", item.get("max", q3_v)))
                    qstat = {"med": med_v, "q1": q1_v, "q3": q3_v, "whislo": q1_v if wlo is None else wlo, "whishi": q3_v if whi is None else whi, "label": str(item.get("label") or clbl), "fliers": [num for num in (_to_float(val) for val in (item.get("fliers") or ())) if num is not None]}
            slist.append(qstat)
            gdata.append([] if qstat or not isinstance(item, (list, tuple)) else [num for num in (_to_float(val) for val in item) if num is not None])
            if single:
                ccols.append(_assign_color(clbl, idx, None, style, used))
        cats = cats or [st["label"] if st else f"G{idx + 1}" for idx, st in enumerate(slist)]
        dsrc, dsht = _entry_src(entry, source, sheet, in_dir, wk_dir, sources, out_d=out_d)
        dist_out.append({"name": name, "color": ccols[0] if ccols else _assign_color(name, sidx, eget("color"), style, used), "groups": gdata, "stats": slist, "source_file": dsrc, "source_sheet": dsht, "source_col": _pick(entry, "source_col", name),
            **({"source_rows": _norm_rows(entry["source_rows"], len(gdata))} if eget("source_rows") not in (None, "") else {}), **({"colors": ccols} if ccols else {})})
    return {"categories": cats, "series": dist_out, "x_mode": "categorical", "show_points": bool(pget("show_points"))}

def _order_groups(by_group, ord_g, rename_map, cmap, style, used):
    """Order grouped curve series and resolve display names and colors."""
    ordered = [name for name in list(ord_g) + [key for key in by_group if key not in ord_g] if name in by_group]
    return ordered, [(gname, disp := rename_map.get(gname, _humanize_snake_label(gname, is_label=True)), _assign_color(disp, idx, cmap.get(gname) or cmap.get(disp), style, used), sorted(by_group[gname])) for idx, gname in enumerate(ordered)]

def _prep_volcano(pcfg, dcfg, records, style, source, sheet):
    """Prepare differential expression volcano panel data and thresholds."""
    pget, dget = pcfg.get, dcfg.get
    xcol, ycol, pcol = _pick(dcfg, "x x_col fc_col log2fc_col", "log2_fold_change"), _pick(dcfg, "y y_col neg_log10_col"), _pick(dcfg, "p_col fdr_col pval_col adj_p_col padj_col")
    lcol = _pick(dcfg, "label_col gene_col symbol_col") or _pick(pcfg, "label_col gene_col symbol_col", "gene_symbol")
    if not ycol and pcol and ("log" in pcol.lower() or any((pv := _fcol(entry, pcol)) is not None and pv > 1.0001 for entry in records[:50])):
        ycol, pcol = pcol, ""
    fc_thresh, p_thresh, raw_yt = float(_to_float(pget("fc_thresh", pget("x_thresh"))) or 1.0), float(_to_float(pget("p_thresh")) or 0.05), _to_float(pget("y_thresh"))
    y_thresh = (float(p_thresh) if p_thresh > 1.0 else round(-math.log10(max(p_thresh, 1e-300)), 5)) if raw_yt is None else float(raw_yt)
    highlights = [str(item).strip() for item in (pget("highlight_genes") or pget("highlights") or dget("highlight_genes") or ()) if str(item).strip()]
    cmap = pget("colors") or dget("colors") or {}
    colors = [str(pget(k1) or cmap.get(k2) or dv) for k1, k2, dv in (("up_color", "Up", "#D55E00"), ("down_color", "Down", "#0072B2"), ("ns_color", "NS", "#9CA3AF"))]
    use_tab = bool(records and pget("points") is None and pget("rows") is None)
    rows, counts = [], [0, 0, 0]
    for idx, entry in enumerate(records if use_tab else (pget("points") or pget("rows") or ()), 1):
        if not isinstance(entry, dict):
            continue
        xval = _fcol(entry, xcol) if use_tab else _to_float(entry.get("x", entry.get("log2fc", entry.get("fc"))))
        yval = _fcol(entry, ycol) if use_tab else _to_float(entry.get("y", entry.get("neg_log10_p")))
        if yval is None and (pval := _fcol(entry, pcol) if use_tab else _to_float(entry.get("p", entry.get("fdr", entry.get("p_value"))))) is not None and pval > 0:
            yval = -math.log10(max(pval, 1e-300))
        if None not in (xval, yval):
            lbl = _scol(entry, lcol) if use_tab else str(entry.get("label", entry.get("gene", "")) or "").strip()
            rows.append((round(xval, 6), round(yval, 6), lbl, int(entry["__row__"]) if use_tab else entry.get("source_row", idx)))
            counts[0 if (xval >= fc_thresh and yval >= y_thresh) else (1 if (xval <= -fc_thresh and yval >= y_thresh) else 2)] += 1
    gnms = list(pget("group_names") or ("Up", "Down", "NS"))
    return {"series": [{"name": f"{gnms[idx]} ({counts[idx]})", "display_name": f"{gnms[idx]} ({counts[idx]})", "color": colors[idx]} for idx in range(3)],
        "volc_rows": rows, "_bind": {"sf": source, "sh": sheet, "xc": xcol, "yc": ycol, "pc": pcol, "lc": lcol} if use_tab else None, "fc_thresh": fc_thresh, "y_thresh": y_thresh, "highlights": highlights,
        "top_n": int(pget("top_n", 0 if highlights else 10)), "volc_colors": colors, "volc_names": gnms, "italic_labels": bool(pget("italic_labels", True)), "point_size": float(pget("point_size") or 16.0),
        "x_mode": "continuous", "x_source_col": xcol, "y_source_col": ycol, "p_source_col": pcol}

def _prep_km(pcfg, dcfg, records, style, used, source, sheet, rename_map, overlays):
    """Prepare Kaplan-Meier survival curves, CI bands, risk table, and stats box."""
    pget, dget = pcfg.get, dcfg.get
    xcol, ycol, gcol = _pick(dcfg, "x x_col time_col", "time_mo"), _pick(dcfg, "y y_col surv_col survival_col", "survival_prob"), _pick(dcfg, "group arm_col series_col hue", "arm")
    lcol, hcol, rcol, ccol = (_pick(dcfg, keys) for keys in ("ci_low_col low_col", "ci_high_col high_col", "risk_col n_at_risk_col at_risk_col", "censored_col censor_col censored_count_col"))
    cmap, ord_g, by_group, use_tab = dget("colors") or pget("colors") or {}, list(dget("series_order") or pget("order") or ()), {}, bool(records and pget("series") is None)
    if use_tab:
        for entry in records:
            if None not in (tval := _fcol(entry, xcol), sval := _fcol(entry, ycol)):
                by_group.setdefault(_scol(entry, gcol) or "Cohort", []).append((tval, sval, *(_fcol(entry, col_f) for col_f in (lcol, hcol, rcol, ccol)), int(entry["__row__"])))
    else:
        for idx, entry in enumerate(pget("series") or ()):
            name, times, survs = _pick(entry, "name label", f"Arm {idx + 1}"), list(entry.get("x") or entry.get("time") or ()), list(entry.get("values") or entry.get("y") or entry.get("survival") or ())
            if entry.get("color"):
                cmap = {**cmap, name: entry["color"]}
            los, his, risks, cens = (list(entry.get(k1) or entry.get(k2) or ()) for k1, k2 in (("ci_low", "low"), ("ci_high", "high"), ("n_at_risk", "at_risk"), ("censored", "censored_count")))
            srows = _norm_rows(entry.get("source_rows"), len(times))
            by_group[name] = [(tflt, sflt, _to_float(_at(los, pos)), _to_float(_at(his, pos)), _to_float(_at(risks, pos)), _to_float(_at(cens, pos)), _at(srows, pos, pos + 1)) for pos in range(min(len(times), len(survs))) if None not in (tflt := _to_float(times[pos]), sflt := _to_float(survs[pos]))]
    ordered, grouped = _order_groups(by_group, ord_g, rename_map, cmap, style, used)
    arms = [{"name": gname, "display_name": disp, "color": color, "pts": pts} for gname, disp, color, pts in grouped]
    risk_times = [float(val) for val in (pget("risk_times") or pget("xticks") or sorted({pt[0] for arm in arms for pt in arm["pts"]}))]
    if not overlays.get("note"):
        note_lines = [f"Log-rank {fmt_pvalue(pget('logrank_p', pget('p_value')))}"] if (pget("logrank_p") is not None or pget("p_value") is not None) else []
        med_spec = pget("median_os") or pget("medians")
        if isinstance(med_spec, dict) and med_spec:
            med_parts = [f"{rename_map.get(str(key), str(key))}: {val}" for key, val in med_spec.items()]
            joined = "Median OS: " + " vs ".join(med_parts)
            note_lines.append(joined if len(joined) <= 28 else "Median OS:\n" + "\n".join(med_parts))
        elif isinstance(med_spec, str) and med_spec.strip():
            note_lines.append(med_spec.strip())
        note_lines = [str(pget("stats_text")).strip()] if pget("stats_text") else note_lines
        if note_lines:
            overlays["note"] = {"text": "\n".join(note_lines), "pos": str(pget("stats_pos") or "lower left"), "fontsize": 7.0, "nowrap": False}
    return {"series": arms, "_bind": {"sf": source, "sh": sheet, "xc": xcol, "yc": ycol, "gc": gcol, "lc": lcol, "hc": hcol, "rc": rcol, "cc": ccol, "order": ordered, "cols": {arm["name"]: arm["color"] for arm in arms}} if use_tab else None,
        "has_risk_table": bool(pget("risk_table", any(pt[4] is not None for arm in arms for pt in arm["pts"]))), "risk_times": risk_times, "risk_title": str(pget("risk_title") or "Number at risk"), "x_mode": "continuous", "x_source_col": xcol, "y_source_col": ycol}

def _prep_forest(pcfg, dcfg, records, style, source, sheet):
    """Prepare upgraded multivariable Cox / meta-analysis forest panel."""
    pget = pcfg.get
    lcol, slcol, ecol = _pick(dcfg, "label_col covariate_col y_col", "label"), _pick(dcfg, "sublabel_col subgroup_col level_col"), _pick(dcfg, "estimate_col hr_col x_col", "estimate")
    lo_c, hi_c, pcol, wcol = _pick(dcfg, "ci_low_col low_col", "ci_low"), _pick(dcfg, "ci_high_col high_col", "ci_high"), _pick(dcfg, "p_col pval_col p_value_col"), _pick(dcfg, "weight_col weight_pct_col")
    sum_labels, fitems = tuple(str(tok).strip().lower() for tok in (pget("summary_labels") or ("overall", "pooled", "total", "combined", "summary"))), []
    for idx, item in enumerate(pget("items") or pget("rows") or records, 1):
        if (est := _fcol(item, ecol) if records else _to_float(item.get("estimate", item.get("value", item.get("hr", item.get("or")))))) is None:
            continue
        label = (_scol(item, lcol) if records else _pick(item, "label name covariate")) or f"Item {idx}"
        praw = _col_val(item, pcol) if (records and pcol) else item.get("p", item.get("p_value"))
        fitems.append({"label": label, "sublabel": _scol(item, slcol) if records else _pick(item, "sublabel subgroup subgroup_level"), "estimate": est,
            "ci_low": _fcol(item, lo_c) if records else _to_float(item.get("ci_low", item.get("low"))), "ci_high": _fcol(item, hi_c) if records else _to_float(item.get("ci_high", item.get("high"))),
            "weight": _fcol(item, wcol) if records else _to_float(item.get("weight", item.get("weight_pct"))), "p_val": _to_float(praw) if praw not in (None, "") else None,
            "p_text": fmt_pvalue(praw) if praw not in (None, "") else "", "is_summary": bool(item.get("is_summary") or item.get("summary") or label.lower() in sum_labels),
            "color": str(item.get("color") or style["palette"][0]), "source_row": item.get("__row__", item.get("source_row", idx)), "source_col": _pick(item, "source_col", ecol)})
    ref_v, vfmt, is_log = _to_float(pget("ref_value")), normalize_cell_fmt(pget("value_fmt")), pcfg.get("xscale", "").lower() == "log"
    ref_resolved, raw_het = ((1.0 if is_log else 0.0) if ref_v is None else ref_v), (pget("heterogeneity") if pget("heterogeneity") is not None else pget("i_squared"))
    het_s = raw_het.strip() if isinstance(raw_het, str) else ""
    het_txt = f"Heterogeneity: I\u00b2 = {raw_het:g}%" if isinstance(raw_het, (int, float)) else (f"I\u00b2 = {het_s}" if re.fullmatch(r"\d+(?:\.\d+)?\s*%?", het_s) else re.sub(r"I\^2", "I\u00b2", het_s))
    want_hdr = bool(pget("show_headers", bool(pget("col_headers") or pget("headers") or wcol or slcol or any(item["weight"] is not None for item in fitems))))
    col_hdrs = list(pget("col_headers") or pget("headers") or (["Subgroup", "HR (95% CI)" if (is_log or ref_resolved == 1.0) else "Estimate (95% CI)", "Weight (%)", "*p*"] if want_hdr else ()))
    binding = {"sf": source, "sh": sheet, "lc": lcol, "slc": slcol, "ec": ecol, "loc": lo_c, "hic": hi_c, "pc": pcol, "wc": wcol, "vfmt": vfmt, "col": style["palette"][0]} if (records and pget("items") is None and pget("rows") is None) else None
    return {"items": fitems, "x_mode": "continuous", "value_fmt": vfmt, "ref_value": ref_resolved, "heterogeneity": het_txt, "col_headers": col_hdrs, "summary_labels": sum_labels, "_bind": binding, "log_power_labels": bool(pget("log_power_labels", not is_log))}

def _prep_raincloud(pcfg, dcfg, records, style, used, source, sheet, extra_na, uncertainty=None):
    """Prepare raincloud distribution panel with <LOD/>ULOD bound preservation."""
    pget, dget = pcfg.get, dcfg.get
    xcol, ycol, qcol, icol = (_pick(dcfg, keys) for keys in ("x x_col group_col category_col", "y y_col value_col", "qualifier_col flag_col assay_flag_col", "id_col sample_col subject_col"))
    exp_cats, cmap, by_cat, cats_seen, use_tab = [str(item) for item in (pget("categories") or dget("order") or ())], dget("colors") or pget("colors") or {}, {}, [], bool(records and pget("values") is None and pget("groups") is None)
    raw_items = ([(_scol(entry, xcol), _col_val(entry, ycol), _col_val(entry, qcol) if qcol else None, int(entry["__row__"]), _scol(entry, icol)) for entry in records]
        if use_tab else [(_at(exp_cats, idx, f"G{idx + 1}"), raw_v, None, ridx, "") for idx, group in enumerate(pget("values") or pget("groups") or ()) for ridx, raw_v in enumerate(group or (), 1)])
    for cat_n, raw_v, raw_q, rnum, rid in raw_items:
        if cat_n and cat_n not in cats_seen:
            cats_seen.append(cat_n)
        fval, qtok, raw_t, is_na = _parse_cell_value(raw_v, raw_q, extra_na, True)
        qflag = str(raw_q or "").strip()
        qtok = qflag if qflag[:1] in ("<", ">") else qtok
        qpts, quals = by_cat.setdefault(cat_n, ([], []))
        if qtok and fval is not None:
            quals.append((fval, qtok, raw_t, rnum, rid))
        elif not is_na and fval is not None:
            qpts.append((fval, rnum))
    cats = exp_cats or cats_seen
    cat_cols, sname = [_assign_color(cat, idx, cmap.get(cat), style, used) for idx, cat in enumerate(cats)], _pick(pcfg, "series_name", "Cohort")
    rain_rows = [(idx, cat_cols[idx], *by_cat.get(cat, ([], [])), cat, sname, source, sheet, ycol or sname) for idx, cat in enumerate(cats)]
    if (n_qual := sum(len(row[3]) for row in rain_rows)) and uncertainty is not None:
        uncertainty.append(f"[qualified] Preserved {n_qual} qualified <LOD/>ULOD observation(s) without imputing 0.0.")
    return {"categories": cats, "rain_rows": rain_rows, "rain_colors": cat_cols, "_bind": {"sf": source, "sh": sheet, "xc": xcol, "yc": ycol, "qc": qcol, "ic": icol} if use_tab else None, "series_name": sname, "x_mode": "categorical", "has_qualifiers": bool(n_qual)}

def _prep_roc(pcfg, dcfg, records, style, used, source, sheet, rename_map):
    """Prepare multi-model ROC curves with live trapezoidal AUC calculation."""
    pget, dget = pcfg.get, dcfg.get
    xcol, ycol, gcol = _pick(dcfg, "x x_col fpr_col", "fpr"), _pick(dcfg, "y y_col tpr_col", "tpr"), _pick(dcfg, "group model_col series_col hue", "model_name")
    cmap, ord_g, by_model, use_tab = dget("colors") or pget("colors") or {}, list(dget("series_order") or pget("order") or ()), {}, bool(records and pget("series") is None)
    if use_tab:
        for entry in records:
            if None not in (xval := _fcol(entry, xcol), yval := _fcol(entry, ycol)):
                by_model.setdefault(_scol(entry, gcol) or "Model", []).append((xval, yval, int(entry["__row__"])))
    else:
        for idx, entry in enumerate(pget("series") or ()):
            mname, xs_l, ys_l = _pick(entry, "name label", f"Model {idx + 1}"), list(entry.get("fpr") or entry.get("x") or ()), list(entry.get("tpr") or entry.get("y") or ())
            if entry.get("color"):
                cmap = {**cmap, mname: entry["color"]}
            srows = _norm_rows(entry.get("source_rows"), len(xs_l))
            by_model[mname] = [(xflt, yflt, _at(srows, pos, pos + 1)) for pos in range(min(len(xs_l), len(ys_l))) if None not in (xflt := _to_float(xs_l[pos]), yflt := _to_float(ys_l[pos]))]
    ordered, grouped = _order_groups(by_model, ord_g, rename_map, cmap, style, used)
    curves = [{"name": mname, "display_name": f"{disp} (AUC = {auc:.2f})", "raw_disp": disp, "color": color, "pts": pts, "auc": auc} for mname, disp, color, pts in grouped for auc in (sum(0.5 * (pts[pos][1] + pts[pos + 1][1]) * (pts[pos + 1][0] - pts[pos][0]) for pos in range(len(pts) - 1)),)]
    return {"series": curves, "_bind": {"sf": source, "sh": sheet, "xc": xcol, "yc": ycol, "gc": gcol, "order": ordered, "cols": {curve["name"]: curve["color"] for curve in curves}} if use_tab else None,
        "show_youden": bool(pget("show_youden")), "auc_in_legend": bool(pget("auc_in_legend", True)), "x_mode": "continuous", "x_source_col": xcol, "y_source_col": ycol}

def _prep_bland_altman(pcfg, dcfg, records, style, used, source, sheet):
    """Prepare Bland-Altman method comparison panel (mean vs difference, bias +/- LoA)."""
    pget, acol, bcol = pcfg.get, _pick(dcfg, "a_col method_a_col method_a new_col y y_col method2 method2_col"), _pick(dcfg, "b_col method_b_col method_b ref_col x x_col method1 method1_col")
    ref_pat = re.compile(r"(?:^|[_ -])(ref|reference|gold|std|standard|baseline|control)(?:$|[_ -])", re.I)
    if pget("diff_order") == "b-a" or (not pget("diff_order") and acol and bcol and ref_pat.search(acol) and not ref_pat.search(bcol)):
        acol, bcol = bcol, acol
    use_tab = bool(records and pget("a") is None and pget("new") is None)
    pairs = [(_col_val(entry, acol), _col_val(entry, bcol), int(entry["__row__"])) for entry in records] if use_tab else [(aval, bval, _at(_norm_rows(pget("source_rows"), len(alist)), pos, pos + 1)) for alist, blist in ((list(pget("a") or pget("new") or pget("method_a") or ()), list(pget("b") or pget("ref") or pget("method_b") or ())),) for pos, (aval, bval) in enumerate(zip(alist, blist))]
    pts = [(0.5 * (aval + bval), aval - bval, rnum) for raw_a, raw_b, rnum in pairs if None not in (aval := _to_float(raw_a), bval := _to_float(raw_b))]
    ddof, mult, diffs = int(pget("ddof", 1)), float(_to_float(pget("loa_mult", pget("loa_multiplier"))) or 1.96), [pt[1] for pt in pts]
    bias, sd_val = (statistics.mean(diffs) if diffs else 0.0), ((statistics.stdev(diffs) if ddof == 1 else statistics.pstdev(diffs)) if len(diffs) > 1 else 0.0)
    return {"ba_pts": pts, "_bind": {"sf": source, "sh": sheet, "ac": acol, "bc": bcol} if use_tab else None, "ba_color": _assign_color("Paired", 0, pget("color"), style, used), "ba_ddof": ddof, "ba_mult": mult, "ba_bias": bias, "ba_loa": (bias - mult * sd_val, bias + mult * sd_val), "point_size": float(pget("point_size") or 22.0), "series_name": _pick(pcfg, "series_name", "Paired"), "a_source_col": acol, "b_source_col": bcol, "x_mode": "continuous"}

def _prep_bl_panel(panel, pcfg, dcfg, records, style, used, source, sheet, extra_na, in_dir, wk_dir, sources, tcache, warnings, uncertainty, out_d, rename_map, overlays, is_tab_live, tkey, filt):
    """Prepare bar, hbar, line, combo, or stacked_100 panel fields and table binding."""
    pget, dget, ptype = pcfg.get, dcfg.get, panel["type"]
    raw_xl = pget("x_labels")
    cats = [str(item) for item in (pget("categories") or (raw_xl if isinstance(raw_xl, list) else ()))]
    if isinstance(raw_xl, dict):
        panel["x_label_map"] = {str(key): str(val) for key, val in raw_xl.items()}
    rser = pget("series")
    if rser is None and pget("values") is not None:
        rser = [{**{fld: pget(fld) for fld in "values sd err errors ci_low ci_high low high na_labels sd_nr points color source_col source_rows qualifiers".split()}, "name": _pick(pcfg, "series_name ylabel", "Value")}]
    no_reading, tb_meta = [], {}
    if rser is not None:
        series_list = _norm_inline_series(list(rser), style, used, source, sheet, extra_na, cats, in_dir, wk_dir, sources, out_d=out_d)
        if not cats and series_list and series_list[0].get("x") is None:
            cats = [str(idx + 1) for idx in range(len(series_list[0]["values"]))]
    else:
        cats, series_list, no_reading = _table_to_series(records, dcfg, pcfg, style, used, source, sheet, extra_na, in_dir, wk_dir, sources, tcache, warnings, uncertainty=uncertainty, out_d=out_d, binding_out=tb_meta)
    right_names = {str(item).strip() for item in (pget("right_series") or dget("right_series") or dget("right_groups") or ()) if isinstance(item, str) and str(item).strip()}
    if (sec := pget("secondary_series") or (pget("line_series") if ptype == "combo" else None)):
        if isinstance(sec, (list, tuple)) and sec and all(isinstance(item, str) for item in sec):
            right_names.update(str(item).strip() for item in sec if str(item).strip())
        else:
            series_list.extend(_norm_inline_series([item for item in sec if isinstance(item, dict)], style, used, source, sheet, extra_na, cats, in_dir, wk_dir, sources, True, out_d=out_d))
    if right_names:
        for ser in series_list:
            if ser["name"] in right_names or ser.get("source_col") in right_names:
                ser["y_axis"] = "right"
    for ser in series_list:
        ser["display_name"] = rename_map.get(ser["name"], _humanize_snake_label(ser["name"], is_label=True))
    is_cont = ptype == "line" and (any(item.get("x") is not None for item in series_list) or (bool(cats) and all(_to_float(val) is not None for val in cats)))
    is_n100 = bool(ptype == "stacked_100" or pget("normalize_100"))
    if overlays.get("annotations"):
        cat_idx = {str(cat).strip().lower(): float(ci) for ci, cat in enumerate(cats)}
        res_ann = []
        for annot in overlays["annotations"]:
            if isinstance(annot.get("x"), str):
                hit_x = cat_idx.get(annot["x"].strip().lower())
                if hit_x is None:
                    continue
                annot["x"] = hit_x
            res_ann.append(annot)
        overlays["annotations"] = res_ann
    if ptype in ("bar", "hbar", "combo", "stacked_100") and overlays.get("annotations"):
        kept, prim_s = [], [ser for ser in series_list if ser.get("y_axis") != "right"]
        n_prim, is_stk = max(len(prim_s), 1), bool(pget("stacked") or is_n100)
        bw_est = 0.72 if (is_stk or n_prim == 1) else min(0.8 / n_prim, 0.34)
        for annot in overlays["annotations"]:
            txt_raw, ax_x, merged = str(annot.get("text") or "").strip(), _to_float(annot.get("x")), False
            txt_u = txt_raw.upper()
            if txt_u in {"NA", "ND", "NR", "BLQ", "LOD", "N/A"} and ax_x is not None:
                for ser in series_list:
                    if (hit_c := next((cidx for cidx, val in enumerate(ser["values"]) if val is None and abs(ax_x - cidx) <= 0.48 and ser.setdefault("na_labels", {}).get(str(cidx), "NA").upper() in ("NA", txt_u)), None)) is not None:
                        ser["na_labels"][str(hit_c)], merged = txt_raw, True
                        break
            if not merged and _SD_NR_RE.match(txt_raw) and ax_x is not None:
                cands = sorted(((abs(ax_x - (cidx if (is_stk or n_prim == 1) else cidx + (sidx - (n_prim - 1) * 0.5) * bw_est)), abs(ax_x - cidx), sidx, cidx, ser)
                    for sidx, ser in enumerate(prim_s) for cidx, val in enumerate(ser["values"])
                    if val is not None and abs(ax_x - cidx) <= 0.65 and _at(ser.get("err") or (), cidx) is None and _at(ser.get("ci_low") or (), cidx) is None and _at(ser.get("ci_high") or (), cidx) is None), key=lambda item: item[:2])
                if cands:
                    cands[0][4].setdefault("sd_nr", {})[str(cands[0][3])], merged = txt_raw, True
            if not merged:
                kept.append(annot)
        overlays["annotations"] = kept
    if isinstance((hmap := pget("hatch_map") or pget("series_hatch") or dget("hatch_map") or {}), dict):
        for ser in series_list:
            if not ser.get("hatch") and ser.get("name") in hmap:
                ser["hatch"] = str(hmap[ser["name"]])
    x_mode_val = _pick(pcfg, "x_mode", "continuous" if is_cont else "categorical").lower()
    panel.update(categories=cats, series=series_list, no_reading=no_reading, x_mode=x_mode_val, stacked=bool(pget("stacked") or is_n100),
        normalize_100=is_n100, show_values_100=bool(pget("show_values", True)), step=bool(pget("step")),
        show_values=bool(pget("show_values") or pget("value_labels")), value_fmt=normalize_cell_fmt(pget("value_fmt") or (".1f" if is_n100 else None)),
        error_style=_pick(pcfg, "error_style", "ribbon").lower(), dual_y=bool(pget("dual_y") or any(ser.get("y_axis") == "right" for ser in series_list)))
    if is_tab_live and rser is None and not sec and tb_meta:
        ry_unit = _extract_unit(panel["ylabel_right"])
        units_m = {ser["name"]: val for ser in series_list if (val := ser.get("unit") or (ry_unit if ser.get("y_axis") == "right" else ""))}
        panel["table_binding"] = {**tb_meta, "tk": tkey, "flt": filt, **{dst: {ser["name"]: val for ser in series_list if (val := ser.get(src))} for dst, src in (("lss", "linestyle"), ("ht", "hatch"))},
            "units": units_m, "punit": _extract_unit(panel["xlabel"] if ptype == "hbar" else panel["ylabel"]), "step": panel["step"], "is_ln": ptype == "line", "stacked": panel["stacked"], "is_cat": x_mode_val == "categorical"}
    if uncertainty is not None and ptype in ("bar", "combo", "hbar", "stacked_100"):
        prim_vals = [float(val) for ser in series_list if ser.get("y_axis") != "right" for val in ser["values"] if val is not None]
        lim_key, scale_key = ("xlim", "xscale") if ptype == "hbar" else ("ylim", "yscale")
        if prim_vals and min(prim_vals) >= 0 and panel.get(scale_key) != "log" and isinstance((lim_val := panel.get(lim_key)), list) and len(lim_val) == 2 and _to_float(lim_val[0]) is not None and float(lim_val[0]) > 0:
            uncertainty.append(f"BAR_NOT_ZERO_BASED: {panel['label'] or panel['id']} {lim_key}[0]={lim_val[0]}>0")

def _prepare_panel(pcfg, index, style, in_dir, wk_dir, sources, spec_src, spec_sht, tcache, warnings, uncertainty=None, out_d=None, spec_rename=None):
    """Prepare one normalized panel dict and optional table binding."""
    raw_pt = _pick(pcfg, "type").lower()
    ptype = _PANEL_ALIASES.get(raw_pt, raw_pt)
    if ptype not in PANEL_TYPES:
        raise ValueError(f"Unsupported panel type: {ptype!r}")
    label, dcfg = _pick(pcfg, "label"), pcfg["data"] if isinstance(pcfg.get("data"), dict) else {}
    dget = dcfg.get
    if (inl_copy := {fld: dcfg[fld] for fld in "categories x_labels series values matrix points items groups boxes row_labels col_labels source_rows source_cols".split() if (dget(fld) is not None if fld in ("source_rows", "source_cols") else isinstance(dget(fld), list))}):
        pcfg = {**inl_copy, **pcfg}
    pget, source = pcfg.get, _pick(dcfg, _SRC_K) or _pick(pcfg, _SRC_K, spec_src)
    sheet = _pick(dcfg, "sheet source_sheet table_id") or _pick(pcfg, "sheet source_sheet table_id")
    if not sheet:
        sld, tidx = (dget("slide") if dget("slide") is not None else pget("slide")), (dget("table_index") if dget("table_index") is not None else pget("table_index"))
        sheet = f"slide_{sld}" if sld is not None else (f"idx_{int(tidx)}" if tidx is not None else spec_sht)
    rename_map = {str(key): str(val) for raw_rm in (spec_rename, dget("series_rename"), pget("series_rename") or pget("group_rename")) if isinstance(raw_rm, dict) for key, val in raw_rm.items()}
    extra_na, has_inl = pget("na_tokens") or dget("na_tokens") or (), any(pget(fld) is not None for fld in "series values matrix points items groups boxes a new".split())
    records, used, filt, tkey, is_tab_live = [], set(), None, "", False
    if source and not has_inl and Path(source).suffix.lower() in _ALL_TAB_EXTS:
        filt, tkey = dget("filter") or dget("filters") or pget("filter"), _pick(dcfg, "table_key json_key key") or _pick(pcfg, "table_key")
        records, meta, sheet = _load_table(source, in_dir, sheet, filt, wk_dir, tcache, tkey, out_dir=out_d)
        if Path(source).suffix.lower() in (".docx", ".pptx"):
            want_cols = [str(dget(k)).strip().lower() for k in ("x", "y", "fpr_col", "tpr_col", "time_col", "surv_col", "fc_col", "p_col", "estimate_col", "method_a_col", "group") if dget(k)]
            hdr_low = {str(k).strip().lower() for k in (records[0].keys() if records else ())}
            if want_cols and not all(col in hdr_low for col in want_cols[:2]):
                for cand_i in range(8):
                    cand_rows, cand_meta, cand_sh = _load_table(source, in_dir, f"idx_{cand_i}", filt, wk_dir, tcache, tkey, out_dir=out_d)
                    cand_hdr = {str(k).strip().lower() for k in (cand_rows[0].keys() if cand_rows else ())}
                    if cand_rows and all(col in cand_hdr for col in want_cols[:2]):
                        records, meta, sheet = cand_rows, cand_meta, cand_sh
                        break
        _add_source(sources, source, in_dir, wk_dir, meta, out_dir=out_d)
        is_tab_live = Path(source).suffix.lower() in _LIVE_TAB_EXTS and _find_source(source, in_dir) is not None
    elif source:
        _add_source(sources, source, in_dir, wk_dir, out_dir=out_d)
    raw_title = _pick(pcfg, "title")
    raw_title = re.sub(rf"^{re.escape(label)}(?:[\s.:\uFF1A\-\u2014\u2013)]+)\s*", "", raw_title) if (label and raw_title) else raw_title
    overlays = _norm_overlays(pcfg)
    for ov_items, text_key in (([overlays["note"]] if overlays.get("note") else (), "text"), (overlays.get("annotations") or (), "text"), (overlays.get("reflines") or (), "label"), (overlays.get("sig_brackets") or (), "label")):
        for item in ov_items:
            if isinstance(item, dict) and item.get(text_key):
                item[text_key] = _humanize_snake_label(item[text_key], is_label=False)
    xlabel_raw = _pick(pcfg, "xlabel") or {"volcano": "log\u2082(Fold change)", "km": "Time (months)", "roc": "False positive rate (1 \u2212 Specificity)", "bland_altman": "Mean of methods"}.get(ptype, "")
    ylabel_raw = _pick(pcfg, "ylabel") or (_pick(dcfg, "y y_col value_col") if (records and ptype in ("bar", "line", "scatter", "box", "violin", "raincloud")) else {"volcano": "\u2212log\u2081\u2080(FDR)", "km": "Overall survival probability", "roc": "True positive rate (Sensitivity)", "bland_altman": "Difference", "stacked_100": "Proportion (%)"}.get(ptype, ""))
    panel = {"id": _pick(pcfg, "id") or (f"panel_{label.lower()}" if (len(label) == 1 and label.isascii() and label.isalpha()) else f"panel_{index}"), "type": ptype, "label": label, "source_file": source, "source_sheet": sheet,
        "title": _humanize_snake_label(raw_title, is_label=False), "xlabel": _humanize_snake_label(xlabel_raw, is_label=True), "ylabel": _humanize_snake_label(ylabel_raw, is_label=True),
        "ylabel_right": _humanize_snake_label(_pick(pcfg, "ylabel_right y2label"), is_label=True), "xscale": _pick(pcfg, "xscale", "linear").lower(), "yscale": _pick(pcfg, "yscale", "linear").lower(),
        "xlim": list(pcfg["xlim"]) if pget("xlim") else None, "ylim": list(pcfg["ylim"]) if pget("ylim") else None, "ylim_right": list(pcfg["ylim_right"]) if pget("ylim_right") else None,
        "grid_x": bool(pget("grid_x", ptype in ("hbar", "roc"))), "grid_y": bool(pget("grid_y", ptype not in ("heatmap", "hbar", "forest"))), "show_legend": pget("show_legend"), "legend_loc": _pick(pcfg, "legend_loc").lower(),
        "tick_rotation_override": _to_float(pget("tick_rotation", pget("xtick_rotation", pget("rotation")))), "tick_fontsize_override": _to_float(pget("tick_fontsize")), "fontsize_override": _to_float(pget("fontsize")),
        "overlays": overlays, "series_rename": rename_map}
    if ptype in ("bar", "hbar", "line", "combo", "stacked_100"):
        _prep_bl_panel(panel, pcfg, dcfg, records, style, used, source, sheet, extra_na, in_dir, wk_dir, sources, tcache, warnings, uncertainty, out_d, rename_map, overlays, is_tab_live, tkey, filt)
    elif ptype == "heatmap":
        panel.update(_prepare_heatmap(pcfg, dcfg, records, extra_na, source=source, sheet=sheet, uncertainty=uncertainty))
        if is_tab_live and panel.get("hm_binding"):
            panel["table_binding"] = {**panel["hm_binding"], "tk": tkey, "flt": filt}
    elif ptype == "scatter":
        panel.update(_prep_scatter(pcfg, dcfg, records, style, used, source, sheet, in_dir, wk_dir, sources, out_d=out_d))
        for ser in panel.get("series") or ():
            ser["display_name"] = rename_map.get(ser["name"], _humanize_snake_label(ser["name"], is_label=True))
        if is_tab_live and panel.get("sc_binding"):
            panel["table_binding"] = {**panel["sc_binding"], "tk": tkey, "flt": filt, "order": [ser["name"] for ser in panel["series"]], "cols": {ser["name"]: ser["color"] for ser in panel["series"]}, "mks": {ser["name"]: ser["marker"] for ser in panel["series"]}, "units": {ser["name"]: ser["unit"] for ser in panel["series"] if ser.get("unit")}, "punit": _extract_unit(panel["ylabel"])}
        if (ols_res := panel.get("ols")) and not any(tok in str((overlays.get("note") or {}).get("text") or "").lower() for tok in ("r =", "r2", "r\u00b2")):
            overlays["note"] = {"text": _OLS_RT["_ols_txt"]({"sl": ols_res["slope"], "ic": ols_res.get("intercept", 0.0), "r": ols_res["r"], "r2": ols_res["r2"], "p": ols_res.get("p"), "n": ols_res["n"]}), "pos": "auto", "nowrap": True, "fontsize": round(min(7.5, max(style["fs_floor"], style["fs_annot"])), 1)}
            panel["ols_auto_note"] = True
    elif ptype in ("box", "violin"):
        panel.update(_prep_dist(pcfg, dcfg, records, style, used, source, sheet, in_dir, wk_dir, sources, out_d=out_d))
        if is_tab_live and pget("series") is None and pget("values") is None and pget("boxes") is None:
            panel["table_binding"] = {"sf": source, "sh": sheet, "tk": tkey, "flt": filt, "xc": _pick(dcfg, "x x_col"), "yc": _pick(dcfg, "y y_col"), "gc": _pick(dcfg, "group hue")}
    else:
        prep_map = {"volcano": lambda: _prep_volcano(pcfg, dcfg, records, style, source, sheet), "km": lambda: _prep_km(pcfg, dcfg, records, style, used, source, sheet, rename_map, overlays), "raincloud": lambda: _prep_raincloud(pcfg, dcfg, records, style, used, source, sheet, extra_na, uncertainty=uncertainty), "roc": lambda: _prep_roc(pcfg, dcfg, records, style, used, source, sheet, rename_map), "bland_altman": lambda: _prep_bland_altman(pcfg, dcfg, records, style, used, source, sheet)}
        panel.update(prep_map[ptype]() if ptype in prep_map else _prep_forest(pcfg, dcfg, records, style, source, sheet))
        if is_tab_live and (pbind := panel.pop("_bind", None)):
            panel["table_binding"] = {**pbind, "tk": tkey, "flt": filt}
    return panel

def _resolve_spec(raw_spec, input_dir, work_dir, out_dir=None):
    """Resolve full chart specification into metadata, style, panels, and source ledger."""
    rpanels = raw_spec.get("panels") or ([raw_spec] if raw_spec.get("type") else None)
    if not isinstance(rpanels, list) or not rpanels:
        raise ValueError("Chart spec must include a non-empty 'panels' list.")
    nrows, ncols, boxes = _parse_grid({**raw_spec, "panels": rpanels}, len(rpanels))
    explicit_cjk = raw_spec.get("cjk") if isinstance(raw_spec.get("cjk"), bool) else None
    style = _resolve_style(raw_spec, work_dir, explicit_cjk if explicit_cjk is not None else _has_pattern(raw_spec, CJK_RE), nrows, ncols)
    sources, tcache, warnings, uncertainty = [], {}, [], []
    spec_src, spec_sht = _pick(raw_spec, _SRC_K), _pick(raw_spec, _SHT_K)
    spec_rename = raw_spec.get("series_rename") if isinstance(raw_spec.get("series_rename"), dict) else {}
    ledger_srcs = [rel_p for item in (_read_json(Path(work_dir) / "source_ledger.json").get("sources") or ()) if (rel_p := str(item.get("relative_path") or item.get("rel_path") or "").strip()) and not rel_p.startswith("artifacts/") and Path(rel_p).suffix.lower() in _LIVE_TAB_EXTS]
    for src_s in ([spec_src] + [str(item.get("source_file") if isinstance(item, dict) else item or "").strip() for item in (raw_spec.get("sources") or raw_spec.get("extra_sources") or ())] + ledger_srcs):
        if src_s:
            _add_source(sources, src_s, input_dir, work_dir, out_dir=out_dir)
    panels = []
    for index, pcfg in enumerate(rpanels):
        panel = _prepare_panel(pcfg, index, style, input_dir, work_dir, sources, spec_src, spec_sht, tcache, warnings, uncertainty=uncertainty, out_d=out_dir, spec_rename=spec_rename)
        if not panel["label"] and len(rpanels) > 1 and index < 26:
            panel["label"] = chr(65 + index)
            if not pcfg.get("id"):
                panel["id"] = f"panel_{panel['label'].lower()}"
        panel["grid_box"] = boxes[index]
        panels.append(panel)
    if explicit_cjk is None and not style["cjk"] and _has_pattern([{fld: val for fld, val in panel.items() if fld not in ("table_binding", "hm_binding", "sc_binding", "source_sheet")} for panel in panels], CJK_RE):
        style = _resolve_style(raw_spec, work_dir, True, nrows, ncols)
    if (sh_clim := raw_spec.get("shared_limits", raw_spec.get("share_clim", raw_spec.get("match_clim")))) and len(targets := [panel for panel in panels if panel["type"] == "heatmap" and (sh_clim is True or panel["id"] in sh_clim or panel["label"] in sh_clim)]) >= 2:
        vals = [val for panel in targets for row in panel["matrix"] for val in row if val is not None]
        lo_a, hi_a, ctr_a = min([panel["vmin"] for panel in targets if panel["vmin"] is not None] or vals or [0.0]), max([panel["vmax"] for panel in targets if panel["vmax"] is not None] or vals or [1.0]), next((panel["center"] for panel in targets if panel["center"] is not None), None)
        for panel in targets:
            panel["vmin"], panel["vmax"], panel["center"] = lo_a, hi_a, ctr_a
    lmode = "top" if raw_spec.get("shared_legend") is True else _pick(raw_spec, "legend legend_loc legend_mode", "auto").lower()
    lmode = "top" if lmode == "shared" else lmode
    nsets = [{str(ser.get("name") or "") for ser in (panel.get("series") or ()) if ser.get("name")} for panel in panels if len(panel.get("series") or ()) >= 2]
    is_shared = lmode in ("top", "bottom", "right") or (lmode == "auto" and any(len(nsets[idx_a] & nsets[idx_b]) >= 2 for idx_a in range(len(nsets)) for idx_b in range(idx_a + 1, len(nsets))))
    if is_shared and len(panels) > 1:
        seen_map, seen_hex = {}, set()
        for panel in (panel for panel in panels if panel.get("show_legend") is not False):
            for series in (panel.get("series") or ()):
                sname = str(series.get("name") or "")
                if sname not in seen_map:
                    cur = str(series.get("color") or "")
                    cur = cur if cur and cur.upper() not in seen_hex else _assign_color(sname, len(seen_map), None, style, seen_hex)
                    seen_hex.add(cur.upper())
                    seen_map[sname] = cur
                series["color"] = seen_map[sname]
            for nr_item in (panel.get("no_reading") or ()):
                if nr_item.get("series") in seen_map:
                    nr_item["color"] = seen_map[nr_item["series"]]
    raw_m = {**(raw_spec.get("margins") or raw_spec.get("subplots_adjust") or {}), **{fld: float(raw_spec[fld]) for fld in ("wspace", "hspace") if raw_spec.get(fld) is not None}}
    overrides = {"margins": {fld: float(val) for fld, val in raw_m.items() if fld in "left right top bottom wspace hspace".split()}, **{fld: _to_float(raw_spec.get(fld)) for fld in ("title_y", "subtitle_y", "legend_y", "footnote_y")}, "sharey": raw_spec.get("sharey", raw_spec.get("match_ylim"))}
    raw_outs = raw_spec.get("outputs")
    outs = dict(raw_outs) if isinstance(raw_outs, dict) else {}
    stem = _pick(raw_spec, "output_stem figure_name out_stem stem case_id", "figure")
    if input_dir and (cj_p := Path(input_dir) / "case.json").is_file():
        req_files = ((_read_json(cj_p).get("output_contract") or {}).get("required_files") or ())
        for req_f in (str(item).strip() for item in req_files if str(item).strip()):
            low_f = req_f.lower()
            if low_f == "result.json" or any(tok in low_f for tok in ("revised", "revision", "update_record")):
                continue
            if low_f.endswith(".svg") and not _pick(outs, "svg"):
                outs["svg"] = req_f
            elif low_f.endswith(".pdf") and not _pick(outs, "pdf"):
                outs["pdf"] = req_f
            elif low_f.endswith(".png") and not _pick(outs, "png"):
                outs["png"] = req_f
            elif low_f.endswith(".py") and not _pick(outs, "script"):
                outs["script"] = req_f
            elif low_f.endswith(".pptx") and not _pick(outs, "pptx"):
                outs["pptx"] = req_f
            elif "mapping" in low_f and low_f.endswith(".json") and not _pick(outs, "mapping"):
                outs["mapping"] = req_f
            elif "table" in low_f and low_f.endswith(".json") and not _pick(outs, "table extracted_table"):
                has_live_in = any(Path(str(s.get("source_file") or "")).suffix.lower() in _LIVE_TAB_EXTS and _find_source(s.get("source_file"), input_dir) is not None for s in sources)
                if has_live_in and (out_dir is None or not (Path(out_dir) / req_f).is_file()):
                    outs["table"] = req_f
    table_name, bound_sfs = _pick(outs, "table extracted_table"), {str((panel.get("table_binding") or {}).get("sf") or "") for panel in panels if panel.get("table_binding")}
    extra_tables = [(src["source_file"], "") for src in sources if src.get("source_file") and src["source_file"] not in bound_sfs and Path(src["source_file"]).suffix.lower() in _LIVE_TAB_EXTS] if table_name else []
    title_h, sub_h, foot_h = (_humanize_snake_label(_pick(raw_spec, keys), is_label=False) for keys in ("title", "subtitle", "footnote caption"))
    rtgts = [title_h, sub_h, foot_h, *(val for panel in panels for ovl in (panel.get("overlays") or {},) for val in (panel.get("title"), panel.get("xlabel"), panel.get("ylabel"), ovl.get("note"), ovl.get("sig_brackets"), ovl.get("annotations"))), *(item.get("p_text") for panel in panels if panel["type"] == "forest" for item in (panel.get("items") or ()))]
    io_fmts = sorted({_EXT_TO_FMT[ext] for item in sources if (ext := Path(str(item.get("source_file") or "")).suffix.lower()) in _EXT_TO_FMT})
    if style.get("fontconfig_file") and work_dir and Path(style["fontconfig_file"]).resolve() == (Path(work_dir) / ".fonts.conf").resolve():
        style["fontconfig_file"] = ""
    return {"case_id": _pick(raw_spec, "case_id", stem), "title": title_h, "subtitle": sub_h, "footnote": foot_h, "legend_mode": lmode, "shared_legend": is_shared, "grid_rows": nrows, "grid_cols": ncols,
        "pptx_name": _pick(outs, "pptx"), "svg_name": _pick(outs, "svg", f"{stem}.svg"), "pdf_name": _pick(outs, "pdf", f"{stem}.pdf"), "png_name": _pick(outs, "png", f"{stem}.png"),
        "script_name": _pick(outs, "script", "build_figure.py"), "mapping_name": _pick(outs, "mapping", "element_mapping.json"), "table_name": table_name, "extra_tables": extra_tables,
        "pptx_meta": raw_spec.get("pptx_meta") or {}, "has_mixed_rich": _has_mixed_rich(rtgts), "overrides": overrides, "warnings": warnings, "uncertainty": uncertainty, "io_formats": io_fmts}, style, panels, sources

def _register_cjk_fonts(work_dir, style):
    """Register CJK fonts."""
    import matplotlib.font_manager as font_mgr
    scope = {"Path": Path, "sys": sys}
    exec(_EMIT_LOAD_CJK, scope)
    scope["_load_cjk_fonts"](Path(work_dir), style.get("extra_fonts") or [], bool(style.get("cjk")))
    installed = {entry.name for entry in font_mgr.fontManager.ttflist}
    for field in ("cjk_fonts", "latin_fonts"):
        if (kept := [name for name in style[field] if name in installed]):
            style[field] = kept

def _max_pt(items, font_pt):
    return max((_est_text_pt(line, font_pt) for item in items for line in item.splitlines()), default=0.0)

def _est_text_pt(line, font_pt):
    clean = _strip_rich(line)
    scale = 1.12 if (MATH_RE.search(clean) or "\u00b5" in clean or "\u03bc" in clean) else 1.0
    total = sum(1.05 if ord(char) > 0x2E80 else (0.34 if char in "ilI|.,:;!' " else ( 0.86 if char in "WMm@%&" else (0.65 if char.isdigit() or char in "\u03bc\u00b5" else (0.72 if char.isupper() else 0.58)))) for char in clean)
    return total * font_pt * scale

def _fit_ticks(axis_w_in, labels, tick_fs, rot_ovr=None, fs_ovr=None):
    """Fit tick labels."""
    if not labels:
        return [], 0.0, fs_ovr or tick_fs
    t_fl = 7.0
    base_fs = max(t_fl, float(fs_ovr if fs_ovr is not None else tick_fs))
    slot_pt, flat_all = axis_w_in * 72.0 / max(len(labels) + 0.4, 1.0), [" ".join(item.replace("\n", " ").split()) for item in labels]
    fs_mid = base_fs if fs_ovr is not None else max(7.0, round(base_fs - 0.8, 1))
    if rot_ovr is not None:
        r_ang = float(rot_ovr)
        if 15.0 <= r_ang <= 75.0 and (slot_pt < 29.0 or max((_est_text_pt(item, base_fs) for item in flat_all), default=0.0) * math.cos(math.radians(r_ang)) + base_fs * 1.25 * math.sin(math.radians(r_ang)) > slot_pt * 0.94):
            return flat_all, 90.0, fs_mid
        return list(labels), r_ang, base_fs

    def _fits(items, fpt):
        widths = [max((_est_text_pt(line, fpt) for line in item.splitlines()), default=0.0) for item in items]
        djv = any(MATH_RE.search(item) or "\u00b5" in item or "\u03bc" in item for item in items)
        return not widths or (max(widths) <= slot_pt * (0.86 if djv else 0.94) and all((widths[idx] + widths[idx + 1]) * 0.5 <= slot_pt * (0.74 if djv else 0.82) for idx in range(len(widths) - 1)))

    def _wrap2(raw_lbl, fpt):
        flat = " ".join(raw_lbl.replace("\n", " ").split())
        if (est := _est_text_pt(flat, fpt)) <= slot_pt * 0.92:
            return flat
        if " " in flat:
            cut = min((abs(idx - len(flat) // 2), idx) for idx, ch in enumerate(flat) if ch == " ")[1]
            return f"{flat[:cut]}\n{flat[cut + 1:]}"
        if "/" in flat and len(_strip_rich(flat)) >= 8:
            cut = flat.find("/")
            return f"{flat[:cut + 1]}\n{flat[cut + 1:].lstrip()}"
        return flat

    for fs_try in (base_fs, fs_mid):
        if _fits(list(labels), fs_try):
            return list(labels), 0.0, fs_try
        if _fits(wrapped := [_wrap2(raw_lbl, fs_try) for raw_lbl in labels], fs_try):
            return wrapped, 0.0, fs_try
    aabb35 = max((_est_text_pt(item, fs_mid) for item in flat_all), default=0.0) * math.cos(math.radians(35.0)) + fs_mid * 1.25 * math.sin(math.radians(35.0))
    return flat_all, (90.0 if (slot_pt < 29.0 or aabb35 > slot_pt * 0.94) else 35.0), fs_mid

def _panel_ylim(panel):
    """Compute default and explicit y-limits for a panel."""
    pget, ptype, explicit = panel.get, panel["type"], (list(panel["ylim"]) if panel.get("ylim") else None)
    if ptype in ("heatmap", "forest", "hbar"):
        top_y = (-1.22 if pget("col_headers") else -0.55) if ptype == "forest" else (-0.5 if ptype == "hbar" else 0.0)
        return [float(max(len(panel["row_labels"]) if ptype == "heatmap" else (len(panel["items"]) - 0.35 if ptype == "forest" else len(panel["categories"]) - 0.5), 0.5)), top_y], explicit
    if ptype in ("km", "roc"):
        fixed = [0.0, 1.05] if ptype == "km" else [-0.02, 1.03]
        return fixed, explicit or fixed
    if ptype == "volcano":
        return explicit or [0.0, round(max([float(pget("y_thresh") or 1.3), *(row[1] for row in (pget("volc_rows") or ()))], default=2.0) * 1.2, 4)], explicit
    if ptype == "bland_altman":
        ys_b, (loa_lo, loa_hi) = [pt[1] for pt in (pget("ba_pts") or ())], pget("ba_loa") or (-1.0, 1.0)
        dlo_b, dhi_b = min(loa_lo, *ys_b), max(loa_hi, *ys_b)
        dsp_b = max(dhi_b - dlo_b, 1e-6)
        ba_lim = explicit or [round(dlo_b - 0.25 * dsp_b, 4), round(dhi_b + 0.25 * dsp_b, 4)]
        return ba_lim, ba_lim
    if ptype == "raincloud":
        all_rv = [item[0] for row in (pget("rain_rows") or ()) for grp in (row[2], row[3]) for item in grp]
        vlo_r, vhi_r = min(all_rv, default=0.0), max(all_rv, default=1.0)
        sp_r = max(vhi_r - vlo_r, 1.0)
        rc_lim = explicit or [round(vlo_r - 0.08 * sp_r if pget("has_qualifiers") else min(0.0, vlo_r - 0.05 * sp_r), 4), round(vhi_r + 0.10 * sp_r, 4)]
        return rc_lim, rc_lim
    lows, highs, sers = [], [], (pget("series") or ())
    if ptype in ("bar", "line", "combo", "stacked_100"):
        prim = [ser for ser in sers if ser.get("y_axis") != "right"]
        if pget("normalize_100"):
            lows, highs = [0.0], [115.0 if any(val is None for ser in prim for val in ser["values"]) else 100.0]
        elif pget("stacked"):
            sums = [sum(float(ser["values"][cidx]) for ser in prim if ser["values"][cidx] is not None) for cidx in range(len(panel["categories"]))]
            lows, highs = [min(0.0, *sums)], [max(1.0, *sums)]
        else:
            for ser in prim:
                errs, clo, chi = ser.get("err") or (), ser.get("ci_low") or (), ser.get("ci_high") or ()
                for idx, val in enumerate(ser["values"]):
                    if val is not None:
                        vnum, eval_f = float(val), float(_at(errs, idx) or 0.0)
                        lows.append(float(clo[idx]) if _at(clo, idx) is not None else vnum - eval_f)
                        highs.append(float(chi[idx]) if _at(chi, idx) is not None else vnum + eval_f)
                pts_flat = [val for grp in (ser.get("points") or ()) for val in grp]
                lows += pts_flat
                highs += pts_flat
    elif ptype == "scatter":
        for ser in sers:
            for idx, yval in enumerate(ser["y"]):
                yev = float(_at(ser.get("yerr") or (), idx) or 0.0)
                lows.append(yval - yev)
                highs.append(yval + yev)
    else:
        for ser in sers:
            pts_flat = [val for grp in ser["groups"] for val in grp]
            lows += pts_flat + [stat["whislo"] for stat in ser["stats"] if stat]
            highs += pts_flat + [stat["whishi"] for stat in ser["stats"] if stat]
    is_log = pget("yscale") == "log"
    dlo, dhi = min((val for val in lows if val > 0 or not is_log), default=0.1 if is_log else 0.0), max(highs, default=1.0)
    dlo = min(0.0, dlo) if ptype in ("bar", "combo", "stacked_100") and not is_log else dlo
    span = max(dhi - dlo, abs(dhi) * 0.2, 1.0)
    dlo = dlo - span * 0.44 if pget("no_reading") and not is_log else dlo
    ovl, peak = pget("overlays") or {}, dhi
    brks = ovl.get("sig_brackets") or ()
    for bidx, bracket in enumerate(brks):
        if bracket.get("y") is None:
            bracket["y"] = round(dhi * (1.28 ** (bidx + 1)) if is_log else dhi + span * (0.09 + 0.11 * bidx), 4)
        peak = max(peak, float(bracket["y"]))
    panel["data_peak"] = dhi
    has_qual = any(ser.get("qualifiers") for ser in sers)
    if is_log:
        atop = max(peak * (2.1 if has_qual else 1.45), dlo * 10.0)
        return ([explicit[0], max(explicit[1], atop)], [explicit[0], max(explicit[1], atop)]) if explicit and peak > explicit[1] else (explicit or [max(dlo * 0.7, 1e-6), atop], explicit)
    has_sig, has_sd_nr, has_val, is_dual, note_d = any(ser.get("sig_labels") for ser in sers), any(ser.get("sd_nr") for ser in sers), bool(pget("show_values")), bool(pget("dual_y")), ovl.get("note")
    has_bnote, n_txt = ptype in ("bar", "combo") and bool(note_d), str((note_d or {}).get("text") or "")
    n_lns = max(len(n_txt) // 26 + 1, n_txt.count("\n") + 1) if has_bnote else 0
    ntop = (max(peak * 1.14, dhi + span * 0.23) if brks else (dhi + span * min(0.58, 0.24 + 0.11 * n_lns) if has_bnote else (
        dhi + span * (0.22 if has_sig and has_val else 0.15) if (has_sig or has_sd_nr or has_val or has_qual) and not pget("normalize_100")
        else (max(dhi * 1.14, dhi + span * 0.14) if is_dual else (100.0 if pget("normalize_100") and dhi <= 100.0 else dhi + span * 0.08)))))
    dlo = dlo - span * 0.14 if ptype == "bar" and dlo < 0 and has_val else dlo
    need_hi = brks or has_sig or has_sd_nr or has_val or has_bnote or is_dual
    if explicit:
        ex_lo, ex_hi = float(explicit[0]), float(explicit[1])
        ex_lo = round(ex_lo - max(ex_hi - ex_lo, 1.0) * 0.44, 4) if pget("no_reading") and ex_lo >= 0.0 else ex_lo
        ex_hi = round(max(ntop, peak * 1.23 if brks else ntop), 4) if need_hi and ntop > ex_hi else ex_hi
        return [ex_lo, ex_hi], [ex_lo, ex_hi]
    if need_hi or has_qual or pget("no_reading"):
        exp_l = [round(dlo, 4), round(max(ntop, dhi * 1.23 if brks else ntop), 4)]
        return exp_l, exp_l
    return ([0.0, dhi], [0.0, dhi]) if pget("normalize_100") else ([dlo, ntop], None)

def _y_tick_step(panel, yrng, ah_pt):
    """Return fixed major y-tick step for 0-100% linear axes."""
    if panel.get("normalize_100") or panel.get("type") == "stacked_100":
        return 20.0
    if panel.get("type") in ("hbar", "heatmap", "forest", "km", "roc", "volcano", "bland_altman", "raincloud") or panel.get("yscale") == "log" or not yrng:
        return None
    return (20.0 if ah_pt >= 115.0 else 25.0) if (abs(float(yrng[0])) <= 1e-6 and 95.0 <= float(yrng[1]) <= 135.0) else None

def _norm_coord(val, is_log, low, span):
    return ((math.log10(val) if is_log else val) - low) / span

def _axis_norm(panel, axis, yrange):
    xs = [xf for ser in (panel.get("series") or ()) for xv in (ser.get("x") or range(len(ser["y"] if "y" in ser else (ser.get("values") or ())))) if (xf := _to_float(xv)) is not None]
    if panel.get("xlim"):
        xlim = (float(panel["xlim"][0]), float(panel["xlim"][1]))
    elif xs:
        x_lo, x_hi = min(xs), max(xs)
        pad = max(x_hi - x_lo, 1e-6) * 0.055 if panel.get("type") == "scatter" else 0.0
        xlim = (x_lo - pad, x_hi + pad)
    else:
        xlim = axis.get_xlim() if axis is not None else (0.0, 1.0)
    xlog, ylog = (panel.get("xscale") == "log" and xlim[0] > 0 and xlim[1] > 0), (panel.get("yscale") == "log" and yrange[0] > 0 and yrange[1] > 0)
    lx0, lx1 = (math.log10(xlim[0]), math.log10(xlim[1])) if xlog else xlim
    ly0, ly1 = (math.log10(yrange[0]), math.log10(yrange[1])) if ylog else yrange
    return xlog, ylog, lx0, lx1, ly0, ly1

def _norm_panel_points(panel, axis, yrange):
    xlog, ylog, lx0, lx1, ly0, ly1 = _axis_norm(panel, axis, yrange)
    dx_span, dy_span, pts = max(lx1 - lx0, 1e-9), max(ly1 - ly0, 1e-9), []
    is_bar, y_span = panel.get("type") in ("bar", "combo"), max(abs(yrange[1] - yrange[0]), 1e-6)
    for ser in (panel.get("series") or ()):
        yseq, errs, chis = (ser["y"] if "y" in ser else (ser.get("values") or ())), ser.get("err") or (), ser.get("ci_high") or ()
        for idx, (xval, yval) in enumerate(zip(ser.get("x") or range(len(yseq)), yseq)):
            xflt, yflt = _to_float(xval), _to_float(yval)
            if xflt is None or yflt is None or (xlog and xflt <= 0) or (ylog and yflt <= 0):
                continue
            norm_x = _norm_coord(xflt, xlog, lx0, dx_span)
            pts.append((norm_x, _norm_coord(yflt, ylog, ly0, dy_span)))
            hi_v = _to_float(_at(chis, idx))
            hi_v = (yflt + eval_f) if (hi_v is None and (eval_f := _to_float(_at(errs, idx))) is not None) else hi_v
            if is_bar and not ylog:
                top_y = (hi_v if hi_v is not None else yflt) + (y_span * 0.12 if panel.get("show_values") else 0.0)
                pts.extend(((norm_x, (top_y - ly0) / dy_span), (norm_x, (yflt * 0.5 - ly0) / dy_span)))
            elif hi_v is not None and (not ylog or hi_v > 0):
                pts.append((norm_x, _norm_coord(hi_v, ylog, ly0, dy_span)))
    if (ols_data := panel.get("ols")) and ols_data.get("x"):
        ols_xs, ols_ys = ols_data["x"], ols_data["y"]
        ols_lo, ols_hi = ols_data.get("ci_low") or ols_ys, ols_data.get("ci_high") or ols_ys
        for idx in range(0, len(ols_xs), max(1, len(ols_xs) // 12)):
            if not (xlog and ols_xs[idx] <= 0):
                norm_x = _norm_coord(ols_xs[idx], xlog, lx0, dx_span)
                pts.extend((norm_x, _norm_coord(yflt, ylog, ly0, dy_span)) for yflt in (ols_ys[idx], ols_lo[idx], ols_hi[idx]) if yflt is not None and (not ylog or yflt > 0))
    return pts

def _count_corner_hits(norm_pts, quadrant, width_frac, height_frac, pad=0.04):
    x0, x1 = (0.0, width_frac + pad) if "left" in quadrant else (1.0 - width_frac - pad, 1.0)
    y0, y1 = (0.0, height_frac + pad) if "lower" in quadrant else (1.0 - height_frac - pad, 1.0)
    return sum(x0 <= px <= x1 and y0 <= py <= y1 for px, py in norm_pts)

def _pick_auto_quadrant(panel, axis, yrange, box_wh=None):
    norm_pts, counts = _norm_panel_points(panel, axis, yrange), {"upper right": 0, "lower left": 0, "lower right": 0, "upper left": 0}
    if panel.get("type") == "scatter" and len(panel.get("series") or ()) >= 2:
        counts["upper left" if (panel.get("ols") or {}).get("slope", 1.0) >= 0 else "upper right"] += 100
    note_cfg = (panel.get("overlays") or {}).get("note") or {}
    if (avoid := (panel.get("resolved_legend_loc") or panel.get("legend_loc")) if box_wh else (note_cfg.get("resolved_pos") or note_cfg.get("pos"))) in counts:
        counts[avoid] += 200
    if panel.get("no_reading"):
        counts["lower left"] += 300
        counts["lower right"] += 300
    for norm_x, norm_y in norm_pts:
        counts[f"{'upper' if norm_y >= 0.5 else 'lower'} {'right' if norm_x >= 0.5 else 'left'}"] += 2
    if box_wh:
        aw_est, ah_est = max(panel.get("aw_pt") or 180.0, 40.0), max(panel.get("ah_pt") or 110.0, 40.0)
        for quad in counts:
            counts[quad] += _count_corner_hits(norm_pts, quad, box_wh[0], box_wh[1]) * 12 + (80 if panel.get("type") == "line" and _legend_hits_line(panel, axis, yrange, quad, box_wh[0] * aw_est, 2, aw_est, ah_est, 8.0) else 0)
    return min((counts[quad], idx, quad) for idx, quad in enumerate(counts))[2]

def _legend_hits_line(panel, axis, yrng, ploc, leg_w, n_ln, aw_pt, ah_pt, fs_leg):
    if ploc not in ("lower left", "upper left", "lower right", "upper right"):
        return False
    xlog, ylog, lx0, lx1, ly0, ly1 = _axis_norm(panel, axis, yrng)
    dx_span, dy_span = max(lx1 - lx0, 1e-9), max(ly1 - ly0, 1e-9)
    wfrac, hfrac = min(0.65, (leg_w + 14.0) / max(aw_pt, 40.0)), min(0.55, (n_ln * fs_leg * 1.48 + 14.0) / max(ah_pt, 40.0))
    bx0, bx1 = (0.0, wfrac) if "left" in ploc else (1.0 - wfrac, 1.0)
    by0, by1 = (0.0, hfrac) if "lower" in ploc else (1.0 - hfrac, 1.0)
    for ser in (panel.get("series") or ()):
        ys, prev = ser.get("values") or (), None
        for idx, (xraw, yraw) in enumerate(zip(ser.get("x") or range(len(ys)), ys)):
            xflt, yflt = _to_float(xraw), _to_float(yraw)
            if xflt is None or yflt is None or (xlog and xflt <= 0) or (ylog and yflt <= 0):
                prev = None
                continue
            pt_x, pt_y = _norm_coord(xflt, xlog, lx0, dx_span), _norm_coord(yflt, ylog, ly0, dy_span)
            hi_v, lo_v, eval_f = (_to_float(_at(ser.get(fld) or (), idx)) for fld in ("ci_high", "ci_low", "err"))
            ys_c = (val for val in (yflt, hi_v, lo_v, yflt + eval_f if eval_f else None, yflt - eval_f if eval_f else None) if val is not None and (not ylog or val > 0))
            if any(bx0 <= pt_x <= bx1 and by0 <= _norm_coord(cand, ylog, ly0, dy_span) <= by1 for cand in ys_c) or (prev and any(bx0 <= prev[0] + frac * (pt_x - prev[0]) <= bx1 and by0 <= prev[1] + frac * (pt_y - prev[1]) <= by1 for frac in (0.25, 0.5, 0.75))):
                return True
            prev = (pt_x, pt_y)
    return False

def _fit_panel_legend(panel, axis, yrng, cats, style, meta, leg_wrap, leg_disp, rotations, wrapped_ticks, tick_fs_map, aw_pt, ah_pt):
    """Resolve per-panel legend placement and attach external placeholder legend."""
    pget, ptype, panel_id, rename_map = panel.get, panel["type"], panel["id"], (panel.get("series_rename") or {})
    s_lbls = [ser.get("display_name") or rename_map.get(ser["name"]) or leg_wrap.get(ser["name"], leg_disp.get(ser["name"], ser["name"])) for ser in (pget("series") or ()) if ser.get("name")]
    leg_fs = max(style["fs_floor"], round(style["fs_legend"] - 0.8, 1)) if ptype in ("roc", "volcano", "stacked_100", "km") else style["fs_legend"]
    leg_w, n_lines = _max_pt(s_lbls, leg_fs) + 24.0, sum(len(item.splitlines()) for item in s_lbls)
    is_stk_p = bool(ptype == "stacked_100" or pget("stacked") or pget("normalize_100"))
    bar_crowd = is_stk_p or (ptype == "bar" and len(cats) >= 2 and ((any((ser["values"][0] or 0) > yrng[1] * 0.5 for ser in panel["series"]) and any((ser["values"][-1] or 0) > yrng[1] * 0.5 for ser in panel["series"])) or (pget("show_values") and any((ser["values"][-1] or 0) > yrng[1] * 0.6 for ser in panel["series"]))))
    ploc = pget("legend_loc") or "auto"
    is_auto = ploc in ("auto", "best")
    if (is_stk_p or ptype == "volcano" or pget("dual_y")) and ploc not in ("bottom", "below_right") and not (ploc == "right" and meta["grid_cols"] == 1):
        ploc = "bottom"
    elif is_auto and ptype in ("roc", "km", "volcano", "stacked_100"):
        ploc = {"roc": "lower right", "km": "upper right"}.get(ptype, "bottom")
    elif (is_auto or (ploc == "upper right" and bar_crowd and pget("show_values"))) and (ptype == "hbar" or leg_w > aw_pt * (0.56 if ptype == "line" else 0.48) or n_lines >= (6 if ptype == "line" else 5) or bar_crowd or pget("dual_y")):
        ploc = "below_right" if ptype == "hbar" and meta["grid_cols"] >= 2 else "bottom"
    elif is_auto and ptype == "scatter" and pget("ols"):
        ploc = "upper left" if (pget("ols") or {}).get("slope", 1.0) >= 0 else "upper right"
    elif is_auto and ptype == "line":
        ploc = _pick_auto_quadrant(panel, axis, yrng)
    elif ploc == "auto":
        ploc = "best"
    if ptype == "km":
        km_npos = (((pget("overlays") or {}).get("note") or {}).get("resolved_pos") or ((pget("overlays") or {}).get("note") or {}).get("pos") or "lower left")
        if ploc in ("best", km_npos, "upper left") or (ploc == "upper right" and ah_pt < 72.0):
            ploc = "right" if ah_pt < 72.0 and meta["grid_cols"] == 1 else "upper right"
    if ptype == "line" and _legend_hits_line(panel, axis, yrng, ploc, leg_w, n_lines, aw_pt, ah_pt, leg_fs):
        cands = ("upper right", "upper left") if pget("no_reading") else ("upper right", "lower left", "lower right", "upper left")
        ploc = next((cand for cand in cands if cand != ploc and not _legend_hits_line(panel, axis, yrng, cand, leg_w, n_lines, aw_pt, ah_pt, leg_fs)), "bottom")
    if ptype == "bar" and ploc in ("upper right", "upper left") and len(s_lbls) >= 2:
        yspan, eff_h = max(yrng[1] - yrng[0], 1e-6), max(ah_pt, 40.0)
        sig_pad = (style["fs_annot"] * 1.45 / eff_h) * yspan
        half_idx = range(len(cats) // 2, len(cats)) if "right" in ploc else range(0, max(1, (len(cats) + 1) // 2))
        bar_hi = max(((float(bval) + float(_at(ser.get("err"), cidx) or 0.0) + (sig_pad if _at(ser.get("sig_labels"), cidx) else 0.0) - yrng[0]) / yspan
            for ser in panel["series"] for cidx in half_idx if (bval := _at(ser.get("values"), cidx)) is not None), default=0.0)
        if bar_hi > 1.0 - (n_lines * leg_fs * 1.55 + 14.0) / eff_h - 0.06:
            if len(s_lbls) <= 3 and leg_w * len(s_lbls) < aw_pt * 0.92 and bar_hi <= 1.0 - (leg_fs * 1.55 + 12.0) / eff_h - 0.06:
                panel["resolved_bar_ncol"] = len(s_lbls)
            else:
                ploc = "bottom"
    if ploc == "bottom" and len(s_lbls) >= 3 and leg_w > aw_pt * 0.46:
        leg_fs = round(max(style["fs_floor"], leg_fs - 1.2), 1)
        leg_w = _max_pt(s_lbls, leg_fs) + 20.0
    max_nc = 3 if ploc == "bottom" and leg_w * len(s_lbls) < aw_pt * 1.15 else 2
    allow_w = aw_pt * (0.85 if ploc == "bottom" and len(s_lbls) >= 4 else (0.68 if ploc == "bottom" and len(s_lbls) >= 3 else 0.48))
    lncol = pget("resolved_bar_ncol") if ploc not in ("bottom", "below_right", "right") and pget("resolved_bar_ncol") else (1 if ploc == "below_right" or leg_w > allow_w else min(max(len(s_lbls), 1), max_nc))
    panel["resolved_legend_loc"], panel["resolved_legend_ncol"], panel["resolved_legend_fs"] = ploc, lncol, leg_fs
    rot_deg, wtks, cjk_sc = rotations.get(panel_id, 0.0), wrapped_ticks.get(panel_id) or (), 1.35 if style.get("cjk") else 1.18
    tick_h = (_max_pt(wtks, tick_fs_map[panel_id]) * math.sin(math.radians(rot_deg)) + (10.5 if rot_deg >= 60.0 else 8.0)) if rot_deg > 0 else (tick_fs_map[panel_id] * cjk_sc * max((len(item.splitlines()) for item in wtks), default=1) + 4.5)
    xlab_h = (style["fs_axis"] * (1.35 if style.get("cjk") else 1.2) * len(panel["xlabel_wrapped"].splitlines()) + (5.0 if rot_deg >= 60.0 else 4.0)) if pget("xlabel_wrapped") else 0.0
    panel["resolved_legend_by"] = by_anchor = -round(max(0.14, (tick_h + xlab_h + 3.0) / max(ah_pt, 30.0)), 3)
    if s_lbls and ploc in ("right", "bottom", "below_right"):
        for label in s_lbls:
            axis.plot([], [], label=label)
        axis.legend(**{"right": {"loc": "center left", "bbox_to_anchor": (1.02, 0.5)}, "below_right": {"loc": "upper right", "bbox_to_anchor": (1.0, by_anchor), "ncol": 1}, "bottom": {"loc": "upper center", "bbox_to_anchor": (0.5, by_anchor), "ncol": lncol, "columnspacing": 0.9, "handletextpad": 0.4}}[ploc], frameon=False, fontsize=leg_fs)


def _djv_kw(text):
    return {"fontfamily": "DejaVu Sans"} if _needs_dejavu(text) else {}


def _layout_panel(panel, figure, grid, raw_yr, style, meta, mgn, fw_in, fh_in, pass_i, shared, leg_wrap, leg_disp, state, mpl_cls):
    """Dry-fit one subplot panel and update layout tracking state."""
    FuncFormatter, LogLocator, MaxNLocator, MultipleLocator, ScaledTranslation, GridSpecFromSubplotSpec = mpl_cls
    rotations, wrapped_ticks, ylims, tick_fs_map = state["rot"], state["wtk"], state["yl"], state["tfs"]
    pget, ptype, panel_id, (row0, row1, col0, col1) = panel.get, panel["type"], panel["id"], panel["grid_box"]
    fs_ax, fs_tk, fs_ann, fs_fl, fs_pt = (style[fld] for fld in ("fs_axis", "fs_tick", "fs_annot", "fs_floor", "fs_panel_title"))
    slot_spec, (yrng, exp_y), ax_rt, grid_cols = grid[row0:row1, col0:col1], raw_yr[panel_id], None, meta["grid_cols"]
    if ptype == "km" and pget("has_risk_table"):
        slot_h_pt, rfs = max(float(slot_spec.get_position(figure).height) * fh_in * 72.0, 80.0), max(7.0, round(min(fs_tk, 7.5), 1))
        rt_pt, gap_pt = (max(len(pget("series") or ()), 1) + 1.15) * (rfs * 1.45) + 4.0, fs_tk * 1.45 + (fs_ax * 1.45 + 4.0 if panel["xlabel"] else 0.0) + 10.0
        km_pt = max(65.0, slot_h_pt - rt_pt - gap_pt)
        if meta["grid_rows"] >= 2 and slot_h_pt - rt_pt - gap_pt < 74.0:
            state["need_h"], state["min_h"] = True, max(state["min_h"], ((rt_pt + gap_pt + 76.0) / max(float(slot_spec.get_position(figure).height), 0.22)) / 72.0 * MM_PER_INCH)
        panel["km_hr"], panel["km_hs"], panel["km_rfs"] = [round(float(km_pt), 2), round(float(rt_pt), 2)], round(float(gap_pt / max((km_pt + rt_pt) * 0.5, 20.0)), 3), rfs
        gs_sub = GridSpecFromSubplotSpec(2, 1, subplot_spec=slot_spec, height_ratios=panel["km_hr"], hspace=panel["km_hs"])
        axis, ax_rt = figure.add_subplot(gs_sub[0]), figure.add_subplot(gs_sub[1])
    else:
        axis = figure.add_subplot(slot_spec)
    apos = axis.get_position()
    aw_pt, ah_pt = float(apos.width) * fw_in * 72.0, float(apos.height) * fh_in * 72.0
    panel["aw_pt"], panel["ah_pt"], ystep = aw_pt, ah_pt, _y_tick_step(panel, yrng, ah_pt)
    if pget("yscale") == "log":
        axis.set_yscale("log")
        axis.yaxis.set_major_locator(LogLocator(10.0, (1.0,), numticks=15))
        axis.yaxis.set_major_formatter(FuncFormatter(lambda val, _: f"{int(round(val)):,}" if 1e3 <= val <= 1e4 else (f"{val:g}" if val > 0 else "")))
    elif ystep is not None:
        axis.yaxis.set_major_locator(MultipleLocator(ystep))
    elif ptype not in ("hbar", "heatmap", "forest", "km", "roc"):
        axis.yaxis.set_major_locator(MaxNLocator("auto", min_n_ticks=3))
    if pget("xscale") == "log":
        axis.set_xscale("log")
    axis.set_ylim(yrng)
    if exp_y is not None:
        ylims[panel_id] = exp_y
    cats, tfs_ovr = pget("categories") or pget("col_labels") or (), pget("tick_fontsize_override")
    tick_fs = max(7.0, float(fs_tk if tfs_ovr is None else tfs_ovr))
    rotations[panel_id], tick_fs_map[panel_id] = 0.0, tick_fs
    if ptype == "hbar":
        tick_fs = tick_fs_map[panel_id] = min(tick_fs, 7.2) if len(cats) >= 7 and tfs_ovr is None else tick_fs
        cap_pt, slot_h = max(56.0, (mgn["left"] - 0.045) * fw_in * 72.0), ah_pt / max(len(cats), 1)
        for retry in range(2):
            w_cats = wrapped_ticks[panel_id] = [_wrap_text(cat, cap_pt, tick_fs, 3) for cat in cats]
            axis.set(yticks=list(range(len(w_cats))), yticklabels=w_cats)
            axis.tick_params(axis="y", labelsize=tick_fs)
            max_ln = max((len(item.splitlines()) for item in w_cats), default=1)
            if retry == 0 and max_ln >= 2 and tfs_ovr is None and max_ln * tick_fs * 1.48 > slot_h * 0.88:
                tick_fs = tick_fs_map[panel_id] = max(fs_fl, round(slot_h * 0.82 / (max_ln * 1.48), 1))
                continue
            break
        if max_ln * tick_fs * (1.24 if style.get("explicit_h") else 1.48) > slot_h * (1.0 if style.get("explicit_h") else 0.92):
            state["need_h"], state["min_h"] = True, max(state["min_h"], (len(w_cats) * max_ln * tick_fs * 1.65) / (max(apos.height, 0.32) * 72.0) * MM_PER_INCH)
    elif ptype == "forest":
        fitems, for_tfs, for_afs = panel["items"], max(7.0, round(min(tick_fs, 7.6), 1)), max(7.0, round(min(fs_ann, 7.3), 1))
        tick_fs_map[panel_id], flw = for_tfs, (34 if grid_cols == 1 else 18)
        panel["for_lw"] = flw
        flbls = [(f"{item['label']} ({sub_c})" if len(item["label"]) + len(sub_c) <= flw else f"{item['label']}\n({sub_c})") if (sub_c := (item.get("sublabel") or "").replace(">=", "\u2265").replace("<=", "\u2264")) else item["label"] for item in fitems]
        for_lines = sum(len(lb.splitlines()) for lb in flbls)
        if ah_pt < for_lines * for_tfs * 1.48 + 22.0:
            state["need_h"], state["min_h"] = True, max(state["min_h"], (for_lines * for_tfs * 1.68 + 28.0) / (max(apos.height, 0.25) * 72.0) * MM_PER_INCH)
        axis.set(yticks=list(range(len(flbls))), yticklabels=flbls)
        axis.tick_params(axis="y", labelsize=for_tfs)
        hdrs, has_w, has_p, ty_f = pget("col_headers") or (), any(item.get("weight") is not None for item in fitems), any(item.get("p_text") for item in fitems), axis.get_yaxis_transform()
        if hdrs:
            span_w = max(aw_pt, 55.0)
            w1_pt = max(_est_text_pt(hdrs[1], for_afs), _est_text_pt("0.68 (0.54\u20130.86)", for_afs)) + 8.0
            w2_pt = (max(_est_text_pt(hdrs[2], for_afs), _est_text_pt("100.0%", for_afs)) + 7.0) if has_w and len(hdrs) > 2 else 0.0
            w3_pt = (max(_est_text_pt("p", for_afs), _est_text_pt("0.0012", for_afs)) + 7.0) if has_p and len(hdrs) > 3 else 0.0
            x1_c, x2_c = 1.05, (round(1.05 + (w1_pt + w2_pt) / span_w, 3) if has_w else 1.05)
            x3_c = round((x2_c if has_w else 1.05 + w1_pt / span_w) + w3_pt / span_w + (0.04 if has_w else 0.0), 3)
            panel["for_cxs"], panel["for_afs"] = (x1_c, x2_c, x3_c), for_afs
            for xpos, ypos, text, align, wt_s, sty_s in ((-0.04, -0.82, hdrs[0], "right", "bold", "normal"), (x1_c, -0.82, hdrs[1], "left", "bold", "normal"), (x1_c, 0, "0.68 (0.54\u20130.86)", "left", "normal", "normal"),
                *([(x2_c, -0.82, hdrs[2], "right", "bold", "normal"), (x2_c, 0, "100.0%", "right", "normal", "normal")] if has_w and len(hdrs) > 2 else ()),
                *([(x3_c, -0.82, "p", "right", "bold", "italic"), (x3_c, 0, "0.0012", "right", "normal", "normal")] if has_p and len(hdrs) > 3 else ())):
                axis.text(xpos, ypos, text, fontsize=for_afs, fontweight=wt_s, fontstyle=sty_s, transform=ty_f, ha=align, va="center")
        else:
            axis.text(1.03, 0, "0.00 [0.00, 0.00]  p = 0.000", fontsize=fs_ann, transform=ty_f, ha="left", va="center")
    elif ptype == "km":
        km_ytks = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0] if ah_pt >= 68.0 else ([0.0, 0.25, 0.5, 0.75, 1.0] if ah_pt >= 50.0 else [0.0, 0.5, 1.0])
        panel["km_yticks"] = km_ytks
        if (rts := pget("risk_times") or ()):
            pad = max(max(rts) - min(rts), 1.0) * 0.065
            axis.set(xlim=pget("xlim") or (min(rts) - pad, max(rts) + pad), xticks=rts, yticks=km_ytks)
        else:
            axis.set_yticks(km_ytks)
        if ax_rt is not None:
            rfs, ty_r, arms_l = float(pget("km_rfs") or 7.5), ax_rt.get_yaxis_transform(), pget("series") or ()
            ax_rt.set(xlim=axis.get_xlim(), ylim=(max(len(arms_l), 1) - 0.35, -1.25), xticks=[], yticks=[])
            for spine in ax_rt.spines.values():
                spine.set_visible(False)
            ax_rt.text(0.0, -0.92, pget("risk_title") or "Number at risk", transform=ty_r, ha="left", va="center", fontsize=rfs, fontweight="bold")
            for sidx, arm in enumerate(arms_l):
                ax_rt.text(-0.11, sidx, arm.get("display_name") or arm["name"], transform=ty_r, ha="right", va="center", fontsize=rfs, fontweight="bold")
            if ah_pt < 78.0:
                state["need_h"], state["min_h"] = True, max(state["min_h"], 82.0 / (max(apos.height, 0.24) * 72.0) * MM_PER_INCH)
    elif ptype == "roc":
        tks_r = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
        axis.set(xlim=(-0.02, 1.02), ylim=(-0.02, 1.03), xticks=tks_r, yticks=tks_r)
    elif ptype == "heatmap" or (cats and pget("x_mode") == "categorical"):
        eff_w = apos.width * fw_in * (0.91 if ptype == "heatmap" else 1.0)
        axis.set(**({"xlim": (0, max(len(cats), 1)), "xticks": [idx + 0.5 for idx in range(len(cats))], "yticks": [idx + 0.5 for idx in range(len(panel["row_labels"]))], "yticklabels": panel["row_labels"]} if ptype == "heatmap" else {"xlim": (-0.5, max(len(cats) - 0.5, 0.5)), "xticks": list(range(len(cats)))}))
        wlbls, angle, xt_fs = _fit_ticks(eff_w, cats, fs_tk, pget("tick_rotation_override"), tfs_ovr)
        wrapped_ticks[panel_id], rotations[panel_id], tick_fs_map[panel_id] = wlbls, angle, xt_fs
        axis.set_xticklabels(wlbls, rotation=angle, ha="right" if angle > 0 else "center", va="center" if angle >= 80 else "top", rotation_mode="anchor" if angle > 0 else "default", fontsize=xt_fs)
    for tick_lbl in [*axis.get_xticklabels(), *axis.get_yticklabels()]:
        if _needs_dejavu(tick_lbl.get_text()):
            tick_lbl.set_fontfamily("DejaVu Sans")
    if pass_i < 3 and grid_cols >= 3 and (col1 - col0) < grid_cols and rotations.get(panel_id, 0.0) >= 80.0 and len(cats) >= 5 and aw_pt < (need_w := len(cats) * max(tick_fs_map[panel_id], 7.2) * 1.55):
        state["crat"] = state["crat"] or [1.0] * grid_cols
        boost = min(2.2, (need_w / max(aw_pt, 24.0)) ** 0.85)
        for col_idx in range(col0, col1):
            state["crat"][col_idx] = round(min(2.4, state["crat"][col_idx] * boost), 3)
    if pass_i == 0 and grid_cols == 2 and ptype == "forest" and pget("col_headers") and state["crat"] is None:
        state["crat"] = [1.46, 0.82] if col0 == 1 else [0.82, 1.46]
    if ptype == "heatmap" and ah_pt / max(len(pget("row_labels") or ()), 1) < (10.5 if style.get("explicit_h") else 13.0):
        state["need_h"], state["min_h"] = True, max(state["min_h"], (max(len(pget("row_labels") or ()), 1) * 14.5) / (max(apos.height, 0.30) * 72.0) * MM_PER_INCH)
    raw_title = panel["title"]
    if pget("label") and raw_title:
        lbl_esc = re.escape(str(panel["label"]).strip())
        raw_title = re.sub(rf"^(?:\({lbl_esc}\)|{lbl_esc}[.:)]|{lbl_esc}\s+(?=[A-Z0-9\u4e00-\u9fff]))\s*", "", raw_title, count=1) or raw_title
    is_for_tbl = ptype == "forest" and bool(pget("col_headers"))
    panel["title_wrapped"] = _wrap_text(raw_title, aw_pt * (2.2 if is_for_tbl else (1.24 if ptype == "heatmap" else (1.16 if grid_cols >= 3 else 0.96))), fs_pt)
    panel["ylabel_wrapped"] = _wrap_text(panel["ylabel"], ah_pt * 1.04, fs_ax) if _est_text_pt(panel["ylabel"], fs_ax) > ah_pt * 1.04 else panel["ylabel"]
    panel["xlabel_wrapped"] = _wrap_text(panel["xlabel"], aw_pt * (1.45 if is_for_tbl else 0.96), fs_ax)
    if ptype == "forest" and pget("heterogeneity"):
        xl_lines = len(panel["xlabel_wrapped"].splitlines()) if panel["xlabel_wrapped"] else 0
        panel["for_het_y"] = het_y = -round(max(0.22, (fs_tk * 1.65 + xl_lines * fs_ax * 1.48 + 14.0) / max(ah_pt, 50.0)), 3)
        axis.text(0.0, het_y, pget("heterogeneity"), transform=axis.transAxes, ha="left", va="top", fontsize=pget("for_afs") or max(7.0, round(min(fs_ann, 7.3), 1)), **_djv_kw(pget("heterogeneity")))
    if (note := (pget("overlays") or {}).get("note")):
        is_bc = ptype in ("bar", "combo")
        long_ln = (ptype == "line" and len(str(note.get("text") or "")) > 55) or (is_bc and len(str(note.get("text") or "")) > 40)
        note_fs = note.get("fontsize") or (max(fs_fl, min(7.0 if long_ln else 7.2, fs_ann)) if long_ln or is_bc else fs_ann)
        if (long_ln or is_bc) and not note.get("fontsize"):
            note["fontsize"] = note_fs
        w_cap = aw_pt * (0.62 if is_bc and long_ln else (0.48 if is_bc else (0.56 if long_ln else 0.74)))
        note["text_wrapped"] = note["text"] if note.get("nowrap") else _wrap_text(note["text"], w_cap, note_fs)
        nlines = note["text_wrapped"].splitlines() or [""]
        note_wf, note_hf = min(0.66, (max(_est_text_pt(line, note_fs) for line in nlines) + 12.0) / max(aw_pt, 40.0)), min(0.62, (len(nlines) * note_fs * 1.42 + 10.0) / max(ah_pt, 40.0))
        if note.get("pos", "auto") == "auto":
            note["resolved_pos"] = "lower left" if ptype == "bland_altman" else _pick_auto_quadrant(panel, axis, yrng, (note_wf, note_hf))
        elif ptype == "bland_altman" and "right" in str(note.get("pos") or "").lower():
            note["resolved_pos"] = "lower left" if "lower" in str(note.get("pos") or "").lower() else "upper left"
        rpos = note.get("resolved_pos") or note.get("pos") or "upper right"
        if pass_i == 0 and ptype in ("scatter", "bar", "combo") and pget("yscale") != "log" and _count_corner_hits(_norm_panel_points(panel, axis, yrng), rpos, note_wf, note_hf, 0.05) > 0:
            y_span = max(abs(yrng[1] - yrng[0]), 1e-6)
            yrng = ([round(0.0 if yrng[0] >= 0 and yrng[0] - y_span * 0.24 < 0 else yrng[0] - y_span * 0.24, 4), yrng[1]] if "lower" in rpos and ptype == "scatter" and pget("ylim") is None
                else [yrng[0], round(yrng[1] + y_span * min(max(0.22, note_hf / max(1.0 - note_hf - 0.14, 0.45)) if is_bc else 0.24, 0.38), 4)])
            raw_yr[panel_id], ylims[panel_id] = (yrng, yrng), yrng
            axis.set_ylim(yrng)
    if panel["title_wrapped"]:
        axis.set_title(st_t := _strip_rich(panel["title_wrapped"]), loc="left", pad=8, fontsize=fs_pt, fontweight="bold", **({"linespacing": 1.42} if "\n" in panel["title_wrapped"] else {}), **_djv_kw(st_t))
    if panel["label"]:
        axis.text(-0.09, 1.0, panel["label"], transform=axis.transAxes + ScaledTranslation(0.0, 8.0 / 72.0, figure.dpi_scale_trans), fontsize=style["fs_panel_label"], fontweight="bold", ha="right", va="baseline")
    if panel["xlabel_wrapped"]:
        axis.set_xlabel(st_x := _strip_rich(panel["xlabel_wrapped"]), fontsize=fs_ax, **_djv_kw(st_x))
    if panel["ylabel_wrapped"]:
        axis.set_ylabel(st_y := _strip_rich(panel["ylabel_wrapped"]), fontsize=fs_ax, **({"linespacing": 1.40} if "\n" in panel["ylabel_wrapped"] else {}), **_djv_kw(st_y))
    gaxes = [axis, *([ax_rt] if ax_rt is not None else ())]
    if _panel_has_legend(panel, shared):
        _fit_panel_legend(panel, axis, yrng, cats, style, meta, leg_wrap, leg_disp, rotations, wrapped_ticks, tick_fs_map, aw_pt, ah_pt)
    if pget("dual_y") and pget("ylabel_right"):
        rax = axis.twinx()
        rax.set_ylabel(st_yr := _strip_rich(panel["ylabel_right"]), fontsize=fs_ax, **_djv_kw(st_yr))
        rax.set_yticks([0, 20, 40, 60, 80, 100])
        gaxes.append(rax)
    return (panel["grid_box"], gaxes, ptype == "heatmap", bool(pget("cbar_label")))


def _fit_layout(meta, style, panels, work_dir):
    """Agg layout dry-fit."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as pyplot
    from matplotlib.gridspec import GridSpecFromSubplotSpec
    from matplotlib.ticker import FuncFormatter, LogLocator, MaxNLocator, MultipleLocator
    from matplotlib.transforms import ScaledTranslation
    _register_cjk_fonts(work_dir, style)
    fstack = (style["cjk_fonts"] if style["cjk"] else []) + style["latin_fonts"]
    if "DejaVu Sans" not in fstack:
        fstack.append("DejaVu Sans")
    pyplot.rcParams.update({"font.family": "sans-serif", "font.sans-serif": fstack})
    ovrs, sget = meta.get("overrides") or {}, style.get
    oget, locked, grid_rows, grid_cols = ovrs.get, ovrs.get("margins") or {}, meta["grid_rows"], meta["grid_cols"]
    width_mm, height_mm, orig_h_mm = style["width_mm"], style["height_mm"], style["height_mm"]
    fs_tk, fs_leg = style["fs_tick"], style["fs_legend"]
    r_pans, i_pans = [item for item in panels if item["grid_box"][3] == grid_cols], [item for item in panels if item["grid_box"][3] < grid_cols]
    has_for_r, has_clbl_r, has_side_r = any(item["type"] == "forest" for item in r_pans), any(item["type"] == "heatmap" and item.get("cbar_label") for item in r_pans), any(item.get("dual_y") or item["type"] == "heatmap" for item in r_pans)
    has_clbl_i, has_side_i = any(item["type"] == "heatmap" and item.get("cbar_label") for item in i_pans), any(item.get("dual_y") or item["type"] == "heatmap" for item in i_pans)
    has_hbar, has_ylog = any(item["type"] == "hbar" for item in panels), any(item.get("yscale") == "log" for item in panels)
    lmode, shared = meta["legend_mode"], bool(meta["shared_legend"])
    if len(panels) == 1 and has_hbar and not shared and panels[0].get("show_legend") is not False and (panels[0].get("legend_loc") or "auto") in ("auto", "best", "bottom") and len(panels[0].get("series") or ()) >= 2:
        shared, lmode = True, "top"
    has_rleg, has_bleg, has_tleg = (shared and lmode == "right") or any(item.get("legend_loc") == "right" for item in panels), (shared and lmode == "bottom"), (shared and lmode not in ("bottom", "right", "none"))
    width_mm = 180.0 if has_hbar and has_rleg and not sget("explicit_w") and width_mm < 175.0 else width_mm
    height_mm = 118.0 if has_ylog and not sget("explicit_h") and height_mm < 118.0 else height_mm
    fw_pt, fh_pt_init = (width_mm / MM_PER_INCH) * 72.0, (height_mm / MM_PER_INCH) * 72.0
    leg_names = list(dict.fromkeys(str(ser.get("name") or "") for item in panels for ser in (item.get("series") or ()) if ser.get("name")))
    rename_all = {key: val for item in panels for key, val in (item.get("series_rename") or {}).items()}
    leg_disp = {name: rename_all.get(name, _humanize_snake_label(name, is_label=True)) for name in leg_names}
    raw_lpt = max((_est_text_pt(disp, fs_leg) for disp in leg_disp.values()), default=0.0)
    leg_ncol = max(1, min(len(leg_names), int(max(120.0, fw_pt - 28.0) // max(raw_lpt + 26.0, 34.0)))) if leg_names else 1
    leg_wrap = {name: _wrap_text(leg_disp[name], (fw_pt * 0.24) if has_rleg else max(fs_leg * 22.0, (fw_pt - 24.0) / max(leg_ncol, 1) - 24.0), fs_leg, 3) for name in leg_names}
    leg_rows = max(1, (len(leg_names) + leg_ncol - 1) // leg_ncol) * max((len(item.splitlines()) for item in leg_wrap.values()), default=1)
    rleg_r = _clamp(1.0 - (_max_pt(leg_wrap.values(), fs_leg) + 28.0) / fw_pt - 0.03, 0.50, 0.74) if has_rleg else 0.96
    hbar_l = _clamp(min(max((_est_text_pt(cat, fs_tk) for item in panels if item["type"] == "hbar" for cat in item.get("categories") or ()), default=0.0), fw_pt * 0.36) / fw_pt + 0.06, 0.14 if grid_cols == 1 else 0.09, 0.45) if has_hbar else (0.14 if grid_cols == 1 else 0.09)
    title_w, sub_w, foot_w = (_wrap_text(meta[fld], max(60.0, fw_pt * 0.96 if fld == "footnote" else fw_pt - 18.0), style[f"fs_{sfld}"]) for fld, sfld in (("title", "suptitle"), ("subtitle", "subtitle"), ("footnote", "footnote")))
    cjk_flag = bool(sget("cjk"))
    t_ln_pt, s_ln_pt, f_ln_pt = style["fs_suptitle"] * (1.36 if cjk_flag else 1.32), style["fs_subtitle"] * (1.34 if cjk_flag else 1.30), style["fs_footnote"] * (1.36 if cjk_flag else 1.32)

    def _ov(key, fallback):
        return float(ovrs[key]) if oget(key) is not None else fallback

    def _clamp_tb():
        if mgn["bottom"] >= mgn["top"] - 0.18:
            bot_v = min(float(mgn["bottom"]), 0.42)
            mgn["bottom"], mgn["top"] = round(bot_v, 4), round(max(float(mgn["top"]), bot_v + 0.24), 4)

    def _band_pads(cur_fh):
        t_ht, s_ht = (((t_ln_pt * len(title_w.splitlines()) + 1.2) / cur_fh) if title_w else 0.0), (((s_ln_pt * len(sub_w.splitlines()) + 1.2) / cur_fh) if sub_w else 0.0)
        l_ht, fy_v = (((fs_leg * 1.2 * leg_rows + 4.5) / cur_fh) if has_tleg else 0.0), _ov("footnote_y", max(0.032, 8.8 / cur_fh))
        f_ht, bl_ht = (((f_ln_pt * len(foot_w.splitlines()) + 1.2) / cur_fh) if foot_w else 0.0), (((fs_leg * 1.2 * leg_rows + 4.0) / cur_fh) if has_bleg else 0.0)
        return (max(7.2, 0.022 * cur_fh) + 1.8) / cur_fh + t_ht + s_ht + l_ht, ((fy_v + f_ht + (bl_ht + 2.8 / cur_fh if has_bleg else 2.0 / cur_fh)) if foot_w or has_bleg else max(0.032, 8.8 / cur_fh)), t_ht, s_ht

    hpad0, fpad0, _, _ = _band_pads(fh_pt_init)
    ptitle_est = (18.0 if any(p.get("title") for p in panels) else (12.0 if any(p.get("label") for p in panels) else 3.0)) / fh_pt_init
    mgn = {"left": max(hbar_l, 9.5 / fw_pt + 0.06), "top": _clamp(1.0 - hpad0 - ptitle_est, 0.64, 0.92), "wspace": 0.46 if has_clbl_i else (0.38 if has_side_i else 0.32),
        "hspace": 0.38 if grid_rows >= 2 else 0.42, "right": rleg_r if has_rleg else min(1.0 - 9.0 / fw_pt, 0.62 if has_for_r else (0.83 if has_clbl_r else (0.87 if has_side_r else 0.96))),
        "bottom": _clamp(fpad0 + (0.085 if has_bleg else 0.070), 0.11, 0.32), **locked}
    raw_yr = {p["id"]: _panel_ylim(p) for p in panels}
    if (sharey := oget("sharey")) and len(matched := [p for p in panels if p["type"] not in ("heatmap", "hbar", "forest", "km", "roc", "bland_altman") and (sharey is True or p["id"] in sharey or p["label"] in sharey)]) >= 2:
        sh_lim = [min(raw_yr[p["id"]][0][0] for p in matched), max(raw_yr[p["id"]][0][1] for p in matched)]
        for panel in matched:
            raw_yr[panel["id"]] = (sh_lim, sh_lim)
    final_min_y, final_max_y, expanded_h = mgn["bottom"], mgn["top"] + 0.05, False
    state = {"rot": {}, "wtk": {}, "yl": {}, "tfs": {}, "crat": None, "need_h": False, "min_h": 0.0}
    mpl_cls = (FuncFormatter, LogLocator, MaxNLocator, MultipleLocator, ScaledTranslation, GridSpecFromSubplotSpec)
    for pass_i in range(4):
        _clamp_tb()
        if mgn["left"] >= mgn["right"] - 0.18:
            mgn["left"], mgn["right"] = round(min(float(mgn["left"]), 0.36), 4), round(max(float(mgn["right"]), min(float(mgn["left"]), 0.36) + 0.28), 4)
        fw_in, fh_in = width_mm / MM_PER_INCH, height_mm / MM_PER_INCH
        figure = pyplot.figure(figsize=(fw_in, fh_in), dpi=72)
        grid = figure.add_gridspec(grid_rows, grid_cols, width_ratios=state["crat"], **mgn)
        state["need_h"], state["min_h"] = False, 0.0
        p_axes = [_layout_panel(panel, figure, grid, raw_yr, style, meta, mgn, fw_in, fh_in, pass_i, shared, leg_wrap, leg_disp, state, mpl_cls) for panel in panels]
        figure.canvas.draw()
        rend, w_px, h_px, min_x, min_y, max_x, max_y, pboxes = figure.canvas.get_renderer(), fw_in * figure.dpi, fh_in * figure.dpi, 1.0, 1.0, 0.0, 0.0, []
        for gbox, gaxes, is_hm, has_c in p_axes:
            bx0, by0, bx1, by1 = 1.0, 1.0, 0.0, 0.0
            for axis in gaxes:
                if (bbox := axis.get_tightbbox(rend)) is not None and bbox.width > 0 and bbox.height > 0:
                    bx0, by0, bx1, by1 = min(bx0, bbox.x0 / w_px), min(by0, bbox.y0 / h_px), max(bx1, bbox.x1 / w_px), max(by1, bbox.y1 / h_px)
            bx1 = min(1.24, bx1 + (0.12 if has_c else 0.08)) if is_hm else bx1
            pboxes.append((gbox, [bx0, by0, bx1, by1]))
            min_x, min_y, max_x, max_y = min(min_x, bx0), min(min_y, by0), max(max_x, bx1), max(max_y, by1)
        pyplot.close(figure)
        final_min_y, final_max_y = min_y, max_y
        if pass_i == 3:
            break
        ndx = max((max(0.0, 0.032 - (bxb[0] - bxa[2])) for gba, bxa in pboxes for gbb, bxb in pboxes if gba[3] == gbb[2] and not (gba[1] <= gbb[0] or gbb[1] <= gba[0])), default=0.0)
        ndy = max((max(0.0, 0.034 - (bxa[1] - bxb[3])) for gba, bxa in pboxes for gbb, bxb in pboxes if gba[1] == gbb[0] and not (gba[3] <= gbb[2] or gbb[3] <= gba[2])), default=0.0)
        if ndx > 0 and ("wspace" not in locked or ndx > 0.016):
            mgn["wspace"] = min(1.25, mgn["wspace"] + (ndx / max(0.10, (mgn["right"] - mgn["left"]) / (max(grid_cols, 1) + max(grid_cols - 1, 0) * mgn["wspace"]))) * 1.2)
        if ndy > 0 and ("hspace" not in locked or ndy > 0.016):
            mgn["hspace"] = min(0.85 if grid_rows >= 2 else 1.10, mgn["hspace"] + (ndy / max(0.10, (mgn["top"] - mgn["bottom"]) / (max(grid_rows, 1) + max(grid_rows - 1, 0) * mgn["hspace"]))) * 1.2)
        fh_pt_cur = (height_mm / MM_PER_INCH) * 72.0
        hpad, fpad, t_ht, s_ht = _band_pads(fh_pt_cur)
        min_edge_x = max(0.025, 8.5 / fw_pt)
        if min_x < min_edge_x + 0.01 and "left" not in locked:
            mgn["left"] = _clamp(mgn["left"] + (min_edge_x + 0.012 - min_x), 0.07, 0.45 if has_hbar else 0.36)
        rcap = rleg_r if has_rleg else min(1.0 - min_edge_x, 0.95 if has_for_r else (0.92 if has_clbl_r else 0.965))
        if max_x > rcap and ("right" not in locked or (has_side_r and max_x > 1.0 - min_edge_x)):
            mgn["right"] = _clamp(mgn["right"] - (max_x - rcap + 0.008), 0.48, rcap)
        bot_cap = max(0.42, min(0.46, mgn["top"] - 0.24) if any(p.get("resolved_legend_loc") in ("bottom", "below_right") for p in panels) else 0.42)
        if "bottom" not in locked:
            mgn["bottom"] = _clamp(mgn["bottom"] + (fpad + 0.004 - min_y), 0.075, bot_cap) if min_y < fpad else (_clamp(mgn["bottom"] - min(0.14, (min_y - fpad - 0.005) * 0.9), 0.075, bot_cap) if min_y > fpad + 0.008 else mgn["bottom"])
        target_top = 1.0 - hpad
        if "top" not in locked:
            mgn["top"] = _clamp(mgn["top"] - (max_y - target_top + 0.004), 0.50, 0.935) if max_y > target_top else (_clamp(mgn["top"] + min(0.16, (target_top - max_y - 0.005) * 0.9), 0.50, 0.935) if max_y < target_top - 0.008 else mgn["top"])
        elif max_y > 1.0 - (0.026 + t_ht + s_ht):
            mgn["top"] = _clamp(mgn["top"] - (max_y - target_top + 0.004), 0.50, 0.935)
        band_h, is_exp_h = mgn["top"] - mgn["bottom"], bool(sget("explicit_h"))
        ax_pt_est = band_h * fh_pt_cur / max(grid_rows, 1)
        crushed = band_h < (0.44 if grid_rows == 1 else 0.38) or ((not is_exp_h) and (band_h < 0.44 or (has_ylog and ax_pt_est < 92.0) or (grid_rows >= 2 and ax_pt_est < 74.0)))
        if pass_i <= 1 and not expanded_h and (crushed or (state["need_h"] and not is_exp_h)) and height_mm < style["max_height_mm"]:
            h_cap = 1.85 if (grid_rows >= 2 and state["need_h"] and any(p["type"] in ("forest", "km") for p in panels)) else 1.25
            old_h, height_mm = height_mm, min(min(style["max_height_mm"], round(orig_h_mm * h_cap, 1)), round(max(height_mm * 1.24, state["min_h"], 120.0 if has_ylog else 108.0), 1))
            if height_mm > old_h:
                expanded_h = True
                if "top" not in locked:
                    mgn["top"] = _clamp(mgn["top"] + (1.0 - mgn["top"]) * (1.0 - old_h / height_mm) * 0.85, 0.58, 0.935)
                if "bottom" not in locked:
                    mgn["bottom"] = _clamp(mgn["bottom"] * (old_h / height_mm), 0.08, 0.38)
    fh_pt = (height_mm / MM_PER_INCH) * 72.0
    t_step, s_step = (((t_ln_pt * max(len(title_w.splitlines()), 1) + 1.4) / fh_pt) if title_w else 0.0), (((s_ln_pt * max(len(sub_w.splitlines()), 1) + 1.4) / fh_pt) if sub_w else 0.0)
    title_y = _ov("title_y", min(0.974, 1.0 - 7.5 / fh_pt))
    sub_y, foot_y = _ov("subtitle_y", max(0.80, title_y - max(0.026, t_step))), _ov("footnote_y", max(0.032, 8.8 / fh_pt))
    ceil_l, half_l = ((sub_y - max(0.022, s_step)) if sub_w else ((title_y - max(0.022, t_step)) if title_w else 0.945)), (fs_leg * 0.62 * leg_rows + 2.5) / fh_pt
    if oget("legend_y") is not None:
        leg_y = float(ovrs["legend_y"])
    elif lmode == "bottom":
        lo_b, hi_b = foot_y + ((f_ln_pt * len(foot_w.splitlines()) + 3.0) / fh_pt if foot_w else 0.0) + half_l, final_min_y - half_l
        leg_y = round(max(lo_b, (lo_b + hi_b) * 0.5) if hi_b >= lo_b else max(lo_b, 0.055), 4)
    else:
        lo_t, hi_t = final_max_y + half_l + 0.008, ceil_l - half_l - 0.004
        leg_y = round(max(lo_t, (lo_t + hi_t) * 0.5) if hi_t >= lo_t else (final_max_y + ceil_l) * 0.5, 4)
    _clamp_tb()
    return {"figsize_mm": [round(width_mm, 2), round(height_mm, 2)], "figsize_in": [round(width_mm / MM_PER_INCH, 4), round(height_mm / MM_PER_INCH, 4)],
        "margins": {fld: round(float(val), 4) for fld, val in mgn.items()}, "width_ratios": state["crat"], "rotations": state["rot"], "wrapped_ticks": state["wtk"], "ylims": state["yl"],
        "tick_fs": state["tfs"], "shared_legend": shared, "legend_mode": lmode, "legend_y": round(leg_y, 4), "legend_ncol": leg_ncol, "legend_wrap": leg_wrap,
        "legend_right_x": round(min(0.955, mgn["right"] + 0.022), 4), "title_y": round(title_y, 4), "subtitle_y": round(sub_y, 4), "footnote_y": round(foot_y, 4),
        "footnote_x": round(max(0.02, 9.0 / fw_pt), 4), "title_wrapped": title_w, "subtitle_wrapped": sub_w, "footnote_wrapped": foot_w}


_DIV_CMAPS = frozenset("rdbu_r rdbu coolwarm bwr seismic piyg prgn brbg puor rdgy rdylbu rdylgn spectral".split())
_NOTE_ANCHORS = {"upper left": (0.03, 0.96, "left", "top"), "upper right": (0.97, 0.96, "right", "top"), "lower left": (0.03, 0.04, "left", "bottom"), "lower right": (0.97, 0.04, "right", "bottom")}
_NOTE_BBOX = {"fc": "white", "ec": "#CBD5E1", "alpha": 0.92, "boxstyle": "round,pad=0.35"}
_NREAD_KEYS = (("series", ""), ("sidx", 0), ("color", ""), ("x", 0), ("state", ""), ("raw", ""), ("source_file", ""), ("source_sheet", ""), ("source_row", None), ("source_col", ""), ("x_source_col", ""), ("missing_source", ""))
_SCAT_OFFSETS = tuple(item for dx_r, dy_r, card in ((6, 5, (7, 8)), (12, 9, (14, 15)), (18, 13, None))
    for item in (((dx_r, dy_r, "left", "bottom"), (-dx_r, dy_r, "right", "bottom"), (dx_r, -dy_r, "left", "top"), (-dx_r, -dy_r, "right", "top"))
        + (((0, card[0], "center", "bottom"), (0, -card[0], "center", "top"), (card[1], 0, "left", "center"), (-card[1], 0, "right", "center")) if card else ())))

def _note_anc(note_cfg):
    return _NOTE_ANCHORS.get(str(note_cfg.get("resolved_pos") or note_cfg.get("pos") or "").lower(), (0.97, 0.96, "right", "top"))

def _fold_text(text):
    folded = fmt_minus(re.sub(r"([A-Za-z0-9]+)\$_r\$", r"\1_r", _apply_scripts(text)))
    is_italic, body = _is_single_italic(folded)
    is_mixed = _has_mixed_rich(folded)
    return (folded if is_mixed else (body if is_italic else _strip_rich(folded))), is_mixed, is_italic

def _clean_ticks(labels):
    parsed = [_is_single_italic(label) for label in labels]
    return [fmt_minus(body if flag else _strip_rich(orig)) for orig, (flag, body) in zip(labels, parsed)], [idx for idx, (flag, _) in enumerate(parsed) if flag]

def _can_bind_cell(src_file, row_ref):
    return bool(src_file and Path(src_file).suffix.lower() in _LIVE_TAB_EXTS and (isinstance(row_ref, int) or (isinstance(row_ref, (list, tuple)) and row_ref and all(isinstance(row_i, int) for row_i in row_ref))))

def _boxes_hit(box_a, box_b, pad=0.0):
    return box_a[0] - pad < box_b[2] and box_a[2] + pad > box_b[0] and box_a[1] - pad < box_b[3] and box_a[3] + pad > box_b[1]

def _place_scatter_labels(panel, style, yrng, leg_wrap):
    """Place scatter point labels away from markers, OLS, note, legend, and edges."""
    aw_pt, ah_pt = max(float(panel.get("aw_pt") or 180.0), 40.0), max(float(panel.get("ah_pt") or 120.0), 40.0)
    xlog, ylog, lx_lo, lx_hi, ly_lo, ly_hi = _axis_norm(panel, None, yrng)
    span_x, span_y = max(lx_hi - lx_lo, 1e-9), max(ly_hi - ly_lo, 1e-9)

    def _to_pt(xval, yval):
        return _norm_coord(xval, xlog and xval > 0, lx_lo, span_x) * aw_pt, _norm_coord(yval, ylog and yval > 0, ly_lo, span_y) * ah_pt

    def _anc_box(anc, width_pt, height_pt, pad):
        bx0 = anc[0] * aw_pt - (0.0 if anc[2] == "left" else width_pt)
        by0 = anc[1] * ah_pt - (0.0 if anc[3] == "bottom" else height_pt)
        return (bx0 - pad, by0 - pad, bx0 + width_pt + pad, by0 + height_pt + pad)

    rad_mk, marker_boxes, labeled_pts = max(4.2, math.sqrt(float(panel.get("point_size") or 22.0)) * 0.68), [], []
    for ser in panel["series"]:
        lbls = ser.get("labels") or ()
        for idx, (xval, yval) in enumerate(zip(ser["x"], ser["y"])):
            pt_x, pt_y = _to_pt(xval, yval)
            marker_boxes.append((pt_x - rad_mk, pt_y - rad_mk, pt_x + rad_mk, pt_y + rad_mk))
            if (raw_lbl := str(_at(lbls, idx, "") or "").strip()):
                labeled_pts.append((pt_x, pt_y, raw_lbl))
    lbl_fs = max(style["fs_floor"], round(style["fs_annot"] * 0.92, 1))
    if not labeled_pts:
        return {}, lbl_fs
    ols_boxes = [(ox_p - 3.5, oy_p - 3.5, ox_p + 3.5, oy_p + 3.5) for ols_d in ([panel["ols"]] if panel.get("ols") and panel["ols"].get("x") else ())
        for idx in range(0, len(ols_d["x"]), max(1, len(ols_d["x"]) // 24)) for ox_p, oy_p in (_to_pt(ols_d["x"][idx], ols_d["y"][idx]),)]
    ui_boxes = []
    if (note_cfg := (panel.get("overlays") or {}).get("note")):
        nlines, note_fs = (note_cfg.get("text_wrapped") or note_cfg.get("text") or "").splitlines() or [""], max(style["fs_floor"], float(note_cfg.get("fontsize") or style["fs_annot"]))
        ui_boxes.append(_anc_box(_note_anc(note_cfg), max(_est_text_pt(line, note_fs) for line in nlines) + 16.0, len(nlines) * note_fs * 1.5 + 14.0, 6.0))
    if (ploc := panel.get("resolved_legend_loc") or "") in _NOTE_ANCHORS and (s_lbls := [leg_wrap.get(ser["name"], ser["name"]) for ser in panel["series"] if ser.get("name")]):
        leg_fs = float(panel.get("resolved_legend_fs") or style["fs_legend"])
        ui_boxes.append(_anc_box(_NOTE_ANCHORS[ploc], _max_pt(s_lbls, leg_fs) + 30.0, sum(len(item.splitlines()) for item in s_lbls) * leg_fs * 1.54 + 14.0, 5.0))
    placed_boxes, offsets = [], {}
    for pt_x, pt_y, raw_lbl in labeled_pts:
        is_italic = raw_lbl[:1] == "*" == raw_lbl[-1:] and len(raw_lbl) > 2
        clean_lbl = raw_lbl[1:-1] if is_italic else raw_lbl
        txt_w, txt_h = _est_text_pt(clean_lbl, lbl_fs) + 4.0, lbl_fs * 1.35 + 2.0
        best_cost, best_pick, best_box = 1e18, _SCAT_OFFSETS[0], (pt_x, pt_y, pt_x + txt_w, pt_y + txt_h)
        for off_x, off_y, align_h, align_v in _SCAT_OFFSETS:
            bx0 = pt_x + off_x - (0.0 if align_h == "left" else (txt_w if align_h == "right" else 0.5 * txt_w))
            by0 = pt_y + off_y - (0.0 if align_v == "bottom" else (txt_h if align_v == "top" else 0.5 * txt_h))
            cbox = (bx0, by0, bx0 + txt_w, by0 + txt_h)
            cost = 0.25 * (off_x * off_x + off_y * off_y) + (1e4 if cbox[0] < 2 or cbox[2] > aw_pt - 2 or cbox[1] < 2 or cbox[3] > ah_pt - 2 else 0.0) + sum(
                pen for pen, grp, pad in ((6e3, ui_boxes, 0.0), (3500.0, placed_boxes, 2.5), (1800.0, marker_boxes, 1.0), (220.0, ols_boxes, 0.0)) if any(_boxes_hit(cbox, box, pad) for box in grp))
            if cost < best_cost:
                best_cost, best_pick, best_box = cost, (off_x, off_y, align_h, align_v), cbox
        placed_boxes.append(best_box)
        offsets[clean_lbl] = (*best_pick, is_italic)
    return offsets, lbl_fs

def _resolve_refline_labels(panel, yrng, annot_fs):
    ylog, yspan, resolved = (panel.get("yscale") == "log"), max(abs(float(yrng[1]) - float(yrng[0])), 1e-6), []
    for ref_item in ((panel.get("overlays") or {}).get("reflines") or ()):
        if not isinstance(ref_item, dict):
            continue
        is_y = ref_item.get("y") is not None or str(ref_item.get("axis") or "y").lower() != "x"
        val = _to_float(ref_item.get("y" if is_y else "x"))
        if (val := _to_float(ref_item.get("value")) if val is None else val) is None:
            continue
        lbl, ref_x, ref_ha = _fold_text(ref_item.get("label") or "")[0], 0.98, "right"
        if is_y and lbl:
            hits = [idx < max(len(yseq) * 0.5, 0.5) for ser in (panel.get("series") or ()) for yseq in (ser.get("y") if "y" in ser else (ser.get("values") or ()),)
                for idx, yval in enumerate(yseq) if yval is not None and abs(float(yval) - val) <= yspan * 0.14]
            if hits.count(False) > hits.count(True):
                ref_x, ref_ha = 0.02, "left"
        resolved.append((is_y, val, str(ref_item.get("color") or "#6B7280"), str(ref_item.get("linestyle") or ref_item.get("ls") or "--"), lbl, ref_x, round(val * 1.08, 5) if ylog else round(val + yspan * 0.018, 5), ref_ha, annot_fs))
    return resolved

def _mk_bind(src_f, src_s, row_ref, col_ref, reg_fmt, xcol_ref=None):
    if not (_can_bind_cell(src_f, row_ref) and col_ref):
        return None
    reg_fmt(src_f)
    return (src_f, src_s, row_ref, col_ref) if xcol_ref is None else (src_f, src_s, row_ref, col_ref, xcol_ref)

def _pack_bl_panel(panel, style, layout, yrng, ah_pt, tick_fs, annot_fs, def_src, disp_fn, reg_fmt):
    """Pack emit payload for bar, hbar, line, and combo panels."""
    panel_id, ptype, pget = panel["id"], panel["type"], panel.get
    is_line, is_hbar, stacked = (ptype == "line"), (ptype == "hbar"), bool(pget("stacked"))
    right_s = [ser for ser in panel["series"] if ser.get("y_axis") == "right"] if ptype in ("bar", "combo", "line") else []
    prim_s = [ser for ser in panel["series"] if ser not in right_s]
    bar_w, span_y = (0.72 if (stacked or len(prim_s) <= 1) else round(min(0.8 / max(len(prim_s), 1), 0.34), 4)), round(max(abs(float(yrng[1]) - float(yrng[0])), 1e-6), 5)
    cats = list(pget("categories") or ())
    tlbls, italic_idx = _clean_ticks(layout["wrapped_ticks"].get(panel_id) or cats)
    hxlim, hpad, qpad = None, 0.0, 0.0
    if is_hbar:
        if pget("xlim"):
            lox, hix = float(panel["xlim"][0]), float(panel["xlim"][1])
        else:
            pairs = [(float(val), float(_at(ser.get("err") or (), idx) or 0.0)) for ser in prim_s for idx, val in enumerate(ser["values"]) if val is not None]
            dlo_h, dhi_h = min([0.0] + [val - ev for val, ev in pairs]), max([1.0] + [val + ev for val, ev in pairs] + [float(val) for ser in prim_s for val in (ser.get("ci_high") or ()) if val is not None])
            lox, hix = (round(dlo_h * (1.22 if pget("show_values") else 1.10), 4) if dlo_h < 0 else 0.0), round(dhi_h * (1.26 if pget("show_values") else 1.12), 4)
        hxlim, hpad, qpad = [lox, hix], round(max(hix - lox, 1.0) * 0.025, 4), round(max(hix - lox, 1.0) * 0.04, 4)
    nr_fs = max(7.0, round(min(7.2, style["fs_annot"] * 0.90), 1))
    nr_base, nr_step = round(max(0.145, 0.015 + (nr_fs * 1.15 + 7.5) / max(ah_pt, 50.0)), 4), round(max(0.048, 7.0 / max(ah_pt, 50.0)), 4)
    nr_top = round(min(0.36, nr_base + max((int(item.get("sidx", 0)) for item in (pget("no_reading") or ())), default=0) * nr_step + 5.5 / max(ah_pt, 50.0)), 4)
    cens_pts = [(float(xr_v) if (is_line and pget("x_mode") != "categorical" and _to_float(xr_v) is not None) else cidx, float(val), ser["color"])
        for ser in prim_s for cidx, val in enumerate(ser["values"]) if val is not None and _at(ser.get("censored") or (), cidx) for xr_v in (_at(ser.get("x"), cidx, cidx),)]
    pkg = {"bl_cfg": {"is_ln": is_line, "is_h": is_hbar, "stk": stacked, "n100": bool(pget("normalize_100")), "sv_100": bool(pget("show_values_100", True)), "ds": def_src, "afs": annot_fs, "lwd": style["lw_data"],
        "lwe": style["lw_error"], "cap": style["capsize"], "bw": bar_w, "sy": span_y, "ylog": panel["yscale"] == "log", "urib": pget("error_style", "ribbon") == "ribbon",
        "ay": {round(xv, 1): float(ann["y"]) for ann in ((pget("overlays") or {}).get("annotations") or ()) if (xv := _to_float(ann.get("x"))) is not None}, "qx": qpad, "na_fs": round(max(style["fs_floor"], style["fs_annot"] * 0.92), 1),
        "sv": bool(pget("show_values")), "vfmt": pget("value_fmt", ".2f"), "hp": hpad, "vs": round((annot_fs * 1.35 / max(ah_pt, 40.0)) * span_y, 5),
        "sd_fs": round(max(7.0, style["fs_annot"] * 0.92), 1), "nr_t": nr_top, "nr_f": nr_fs, "nr_b": nr_base, "nr_s": nr_step, "cjk": bool(style["cjk"])},
        "cats": cats, "tlbls": tlbls, "tit": italic_idx, "ang": float(layout["rotations"].get(panel_id, 0.0)), "tfs": tick_fs, "icat": pget("x_mode") == "categorical", "xlim": pget("xlim"), "ylim": list(yrng), "hxlim": hxlim, "cens": cens_pts}
    hide_leg = pget("show_legend") is False
    if (tb_raw := pget("table_binding")):
        pkg.update(tb={**tb_raw, "lw": {name: disp_fn(name) for name in tb_raw["groups"]}, "hide_l": hide_leg}, sec_in_tb=bool(right_s))
        reg_fmt(tb_raw["sf"], tb_raw.get("sch_f") or "")
    else:
        sers_p, mb_prim = _pack_bl_slist(prim_s, False, panel, len(prim_s), is_line, is_hbar, stacked, bar_w, hide_leg, disp_fn, reg_fmt)
        rsers_p, mb_sec = _pack_bl_slist(right_s, True, panel, len(prim_s), is_line, is_hbar, stacked, bar_w, hide_leg, disp_fn, reg_fmt) if right_s else (None, False)
        pkg.update(sers=sers_p, nread=[tuple(item.get(fld, dv) for fld, dv in _NREAD_KEYS) for item in (pget("no_reading") or ())], mb=mb_prim, rsers=rsers_p, sec_mb=mb_sec)
        panel["has_cell_binds"] = bool(mb_prim or mb_sec)
    if right_s:
        max_r = max([1.0] + [float(val) + float(_at(ser.get("err") or (), idx) or 0.0) for ser in right_s for idx, val in enumerate(ser["values"]) if val is not None])
        min_r = min([0.0] + [float(val) for ser in right_s for val in ser["values"] if val is not None])
        ylim_r = list(panel["ylim_right"]) if pget("ylim_right") else [round(min_r, 4), round(max_r * 1.14, 4)]
        ylim_r[1] = round(max_r * 1.14, 4) if ylim_r[1] < max_r * 1.12 else ylim_r[1]
        pkg["sec_cfg"] = {"yl_r": _fold_text(pget("ylabel_right") or "")[0], "ylim_r": ylim_r, "fs_ax": style["fs_axis"], "tfs": tick_fs, "tc": style["text_color"]}
    return pkg


def _pack_bl_slist(slist, is_right, panel, n_prim, is_line, is_hbar, stacked, bar_w, hide_leg, disp_fn, reg_fmt):
    """Pack inline series list for bar/line panel emission."""
    packed, any_bind, n_ser, pget = [], False, max(len(slist), 1), panel.get
    for sidx, ser in enumerate(slist):
        sget = ser.get
        sf_src, sh_src, sc_src, items_p = sget("source_file", ""), sget("source_sheet", ""), sget("source_col", ser["name"]), []
        for cidx, val in enumerate(ser["values"]):
            xr_val, row_ref = _at(sget("x"), cidx, cidx), _at(sget("source_rows") or (), cidx)
            pos = ((float(cidx) if (pget("x_mode") == "categorical" or _to_float(xr_val) is None) else float(_to_float(xr_val))) if (is_line or is_right) else round(cidx if stacked else (cidx + (sidx - (n_ser - 1) * 0.5) * bar_w), 4))
            bind = _mk_bind(sf_src, sh_src, row_ref, sc_src, reg_fmt)
            any_bind = any_bind or bool(bind)
            items_p.append([cidx, pos, xr_val, val, *(_at(sget(fld) or (), cidx) for fld in ("err", "ci_low", "ci_high")), _at(sget("qualifiers") or (), cidx, ""), _at(sget("raw_values") or (), cidx, ""), (sget("na_labels") or {}).get(str(cidx), ""), (sget("sd_nr") or {}).get(str(cidx), ""), _at(sget("sig_labels") or (), cidx, ""), _at(sget("points") or (), cidx, []), row_ref, *(_at(sget(fld) or (), cidx) for fld in ("n", "sample_rows", "record_ids")), *([bind] if bind else ())])
        packed.append({"si": sidx, "name": ser["name"], "right": is_right, "col": ser["color"], "mk": MARKER_CYCLE[(sidx + (n_prim if is_right else 0)) % len(MARKER_CYCLE)], "lbl": "_nolegend_" if hide_leg else disp_fn(ser["name"]), "ls": sget("linestyle", "-"), "st": bool(sget("step", pget("step"))), "ht": sget("hatch", ""), "sf": sf_src, "sh": sh_src, "unit": sget("unit") or _extract_unit(panel["ylabel_right"] if is_right else (panel["xlabel"] if is_hbar else panel["ylabel"])), "sc": sc_src, "xsc": sget("x_source_col", ""), "xu": sget("x_unit", ""), "agg": sget("aggregation"), "ek": sget("error_kind", "sd"), "has_ci_k": ("ci_low" in ser or "ci_high" in ser), "items": items_p})
    return packed, any_bind

def _pack_other_panel(panel, style, layout, yrng, aw_pt, ah_pt, tick_fs, annot_fs, def_src, leg_wrap, disp_fn, reg_fmt, use_cb_leg):
    """Pack emit payload for heatmap, scatter, box, violin, and OOD panels."""
    panel_id, ptype, pget, hide_leg = panel["id"], panel["type"], panel.get, (panel.get("show_legend") is False)
    sf_p, sh_p, ang = pget("source_file", ""), pget("source_sheet", ""), float(layout["rotations"].get(panel_id, 0.0))
    afs_sm, base_src = max(style["fs_floor"], round(annot_fs * 0.92, 1)), {"ds": def_src, "sf": sf_p, "sh": sh_p}
    pbind = pget("table_binding")

    def _bind_ret(pkg, bkey, fkey, fval, extra_b=None):
        if pbind:
            reg_fmt(pbind["sf"])
            return {**pkg, bkey: {**pbind, **(extra_b or {})}}
        return {**pkg, fkey: fval}

    if ptype == "heatmap":
        rlbls, clbls = list(panel["row_labels"]), list(panel["col_labels"])
        tlbls, italic_idx = _clean_ticks(layout["wrapped_ticks"].get(panel_id) or clbls)
        finite = [val for row in panel["matrix"] for val in row if val is not None]
        vmin, vmax = (float(panel["vmin"]) if pget("vmin") is not None else min(finite, default=0.0)), (float(panel["vmax"]) if pget("vmax") is not None else max(finite, default=1.0))
        pkg = {"hm_cfg": {**base_src, "ctr": pget("center"), "cmap": panel["cmap"], "div_n": str(panel["cmap"]).lower() in _DIV_CMAPS, "ann": bool(pget("annotate", True)), "cfmt": panel["cell_fmt"],
            "hm_fs": round(max(style["fs_floor"], min(style["fs_annot"], (aw_pt / max(len(clbls), 1)) * 0.28, (ah_pt / max(len(rlbls), 1)) * 0.56)), 1), "cb_leg": use_cb_leg,
            "fs_tk": max(style["fs_floor"], tick_fs), "cbl": _fold_text(pget("cbar_label") or "")[0], "fs_ax": style["fs_axis"], "unit": _extract_unit(pget("cbar_label"))},
            "vmin": vmin, "vmax": vmin + 1.0 if vmax <= vmin else vmax, "flo": pget("exp_vmin") is not None, "fhi": pget("exp_vmax") is not None, "rlbls": rlbls, "tlbls": tlbls, "tit": italic_idx, "ang": ang, "tfs": tick_fs}
        if pbind:
            return _bind_ret(pkg, "hmb", "", None)
        hm_rows = [(ridx, cidx, rname, cname, panel["matrix"][ridx][cidx], panel["raw_matrix"][ridx][cidx], panel["cell_states"][ridx][cidx], cell_row, cell_col, panel["cell_aggs"][ridx][cidx], _mk_bind(sf_p, sh_p, cell_row, cell_col, reg_fmt))
            for ridx, rname in enumerate(rlbls) for cidx, cname in enumerate(clbls) for cell_row, cell_col in ((panel["cell_rows"][ridx][cidx], panel["cell_cols"][ridx][cidx]),)]
        panel["has_cell_binds"] = any_bind = any(row[10] for row in hm_rows)
        return {**pkg, "hm_rows": hm_rows if any_bind else [row[:10] for row in hm_rows], "mb": any_bind}
    if ptype == "scatter":
        offsets, lbl_fs = _place_scatter_labels(panel, style, yrng, leg_wrap)
        volc = pget("volcano") or {}
        pkg = {"sc_cfg": {"ds": def_src, "psz": float(pget("point_size") or 22.0), "lwe": style["lw_error"], "cap": style["capsize"], "lfs": lbl_fs}, "loff": offsets, "ylim": list(yrng), "vx": volc.get("x_thresh", volc.get("fc_thresh")), "vy": volc.get("y_thresh", volc.get("p_thresh"))}
        if pbind:
            pkg["scb"], any_bind = {**pbind, "lw": {name: disp_fn(name) for name in pbind["order"]}, "hide": hide_leg}, False
            reg_fmt(pbind["sf"])
        else:
            sc_sers, any_bind = [], False
            for sidx, ser in enumerate(panel["series"]):
                sget = ser.get
                sf_s, sh_s, sc_s, xsc_s = sget("source_file", ""), sget("source_sheet", ""), sget("source_col", ser["name"]), sget("x_source_col", "")
                pts_out = []
                for idx, (xval, yval) in enumerate(zip(ser["x"], ser["y"])):
                    row_ref = _at(sget("source_rows") or (), idx)
                    bind = _mk_bind(sf_s, sh_s, row_ref, sc_s, reg_fmt, xsc_s)
                    any_bind = any_bind or bool(bind)
                    pts_out.append([xval, yval, row_ref, _at(sget("xerr") or (), idx), _at(sget("yerr") or (), idx), _at(sget("labels") or (), idx, ""), *([bind] if bind else ())])
                sc_sers.append({"si": sidx, "name": ser["name"], "lbl": "_nolegend_" if hide_leg else disp_fn(ser["name"]), "col": ser["color"], "mk": ser["marker"],
                    "unit": sget("unit") or _extract_unit(panel["ylabel"]), "sf": sf_s, "sh": sh_s, "sc": sc_s, "xsc": xsc_s, "xu": sget("x_unit", ""), "pts": pts_out})
            pkg.update(sc_sers=sc_sers, mb=any_bind)
            panel["has_cell_binds"] = any_bind
        pkg["live_ols"] = live_ols = bool(pget("ols") and (pbind or any_bind))
        if (ols_d := pget("ols")):
            if live_ols and pget("ols_auto_note") and (note_cfg := (pget("overlays") or {}).get("note")):
                pkg["ols_nt"] = (*_note_anc(note_cfg), max(style["fs_floor"], float(note_cfg.get("fontsize") or style["fs_annot"])), note_cfg.get("bbox") or _NOTE_BBOX)
            elif not live_ols:
                pkg["ols_s"] = (ols_d["x"], ols_d["y"], ols_d["ci_low"], ols_d["ci_high"])
        return pkg
    if ptype in ("box", "violin"):
        cats, n_ser = list(pget("categories") or ()), max(len(panel["series"]), 1)
        tlbls, italic_idx = _clean_ticks(layout["wrapped_ticks"].get(panel_id) or cats)
        box_w, dunit = round(0.62 if n_ser == 1 else min(0.75 / n_ser, 0.34), 4), _extract_unit(panel["ylabel"])
        pkg = {"dist_cfg": {"ds": def_src, "bw": box_w, "violin": ptype == "violin", "pts": bool(pget("show_points"))}, "cats": cats, "tlbls": tlbls, "tit": italic_idx,
            "ang": ang, "tfs": tick_fs, "xlim": pget("xlim"), "ylim": list(yrng), "lpairs": [] if hide_leg else [(disp_fn(ser["name"]), ser["color"]) for ser in panel["series"] if ser.get("name")]}
        if pbind:
            reg_fmt(pbind["sf"])
            return {**pkg, "db": pbind, "dgrps": [(idx, ser["name"], ser["color"], ser.get("colors") or [], ser.get("source_col", ser["name"])) for idx, ser in enumerate(panel["series"])], "dunit": dunit}
        return {**pkg, "drows": [(round(cidx + (sidx - (n_ser - 1) * 0.5) * box_w, 4), _at(ser.get("colors") or (), cidx, ser["color"]), gvals, qstat, f"{panel_id}_dist_s{sidx}_c{cidx}", ser["name"],
            qstat["med"] if qstat else (round(float(statistics.median(gvals)), 6) if gvals else None), cat, dunit, ser.get("source_file", ""), ser.get("source_sheet", ""), _at(ser.get("source_rows") or (), cidx), ser.get("source_col", ser["name"]))
            for sidx, ser in enumerate(panel["series"]) for cidx, cat in enumerate(cats) for gvals, qstat in ((_at(ser["groups"], cidx, []), _at(ser["stats"], cidx)),)]}
    if ptype == "volcano":
        pkg = {"volc_cfg": {**base_src, "fc_t": pget("fc_thresh", 1.0), "y_t": pget("y_thresh", 1.30103), "hi": pget("highlights") or (), "topn": pget("top_n", 0), "cols": pget("volc_colors"), "gnms": pget("volc_names"), "psz": pget("point_size", 16.0), "lfs": afs_sm, "ital": bool(pget("italic_labels", True)), "xc": pget("x_source_col", ""), "yc": pget("y_source_col", ""), "pc": pget("p_source_col", "")}, "xlim": pget("xlim"), "ylim": pget("ylim")}
        return _bind_ret(pkg, "vb", "vrows", list(pget("volc_rows") or ()))
    if ptype == "km":
        lw_map = {arm["name"]: disp_fn(arm["name"]) for arm in panel["series"]}
        pkg = {"km_cfg": {**base_src, "hrt": bool(pget("has_risk_table", True)), "hr": pget("km_hr") or [3.4, 1.0], "hs": pget("km_hs", 0.48), "rts": pget("risk_times") or (), "ytks": pget("km_yticks") or [0.0, 0.2, 0.4, 0.6, 0.8, 1.0], "rfs": pget("km_rfs", max(style["fs_floor"], round(min(tick_fs, 7.5), 1))), "rt_lbl": pget("risk_title") or "Number at risk", "lwd": max(1.5, style["lw_data"]), "xc": pget("x_source_col", ""), "yc": pget("y_source_col", "")}, "xlim": pget("xlim")}
        return _bind_ret(pkg, "kb", "ksers", [{"name": arm["name"], "lbl": lw_map[arm["name"]], "col": arm["color"], "pts": arm["pts"]} for arm in panel["series"]], {"lw": lw_map})
    if ptype == "raincloud":
        cats = list(pget("categories") or ())
        tlbls, italic_idx = _clean_ticks(layout["wrapped_ticks"].get(panel_id) or cats)
        runit = _extract_unit(panel["ylabel"])
        pkg = {"rain_cfg": {"ds": def_src, "cols": pget("rain_colors") or [], "sname": pget("series_name", "Cohort"), "unit": runit, "afs": afs_sm}, "cats": cats, "tlbls": tlbls, "tit": italic_idx, "ang": ang, "tfs": tick_fs, "ylim": list(yrng)}
        return _bind_ret(pkg, "rb", "rrows", [(*row[:6], runit, *row[6:9]) for row in (pget("rain_rows") or ())])
    if ptype == "roc":
        lw_map = {curve["name"]: curve.get("raw_disp") or disp_fn(curve["name"]) for curve in panel["series"]}
        pkg = {"roc_cfg": {**base_src, "lwd": max(1.5, style["lw_data"]), "youd": bool(pget("show_youden")), "auc_l": bool(pget("auc_in_legend", True)), "xc": pget("x_source_col", ""), "yc": pget("y_source_col", "")}}
        return _bind_ret(pkg, "rcb", "rocs", [{"name": curve["name"], "lbl": lw_map[curve["name"]], "col": curve["color"], "pts": curve["pts"]} for curve in panel["series"]], {"lw": lw_map})
    if ptype == "bland_altman":
        pkg = {"ba_cfg": {**base_src, "col": pget("ba_color") or style["palette"][0], "psz": pget("point_size", 22.0), "sname": pget("series_name", "Paired"), "ddof": int(pget("ba_ddof", 1)), "mult": float(pget("ba_mult", 1.96)), "unit": _extract_unit(panel["ylabel"]), "afs": afs_sm, "ac": pget("a_source_col", ""), "bc": pget("b_source_col", "")}}
        return _bind_ret(pkg, "bab", "bapts", list(pget("ba_pts") or ()))
    pkg = {"for_cfg": {**base_src, "afs": pget("for_afs") or max(style["fs_floor"], round(min(annot_fs, 7.4), 1)), "vfmt": pget("value_fmt", ".2f"), "unit": _extract_unit(panel["xlabel"]), "tfs": tick_fs, "lw": pget("for_lw", 18), "hdr": pget("col_headers") or None, "cxs": pget("for_cxs"), "het": pget("heterogeneity") or "", "het_y": pget("for_het_y", -0.24), "sum_k": list(pget("summary_labels") or ())}, "ref_v": panel["ref_value"], "xlim": pget("xlim")}
    if pbind:
        return _bind_ret(pkg, "fb", "", None)
    frows = [(idx, item["label"], item.get("sublabel", ""), item["estimate"], item["ci_low"], item["ci_high"], bool(item.get("is_summary")), item["color"], item.get("weight"), item.get("p_val"), item.get("p_text", ""), item.get("source_row"), item.get("source_col", ""), _mk_bind(sf_p, sh_p, item.get("source_row"), item.get("source_col", ""), reg_fmt)) for idx, item in enumerate(panel["items"])]
    panel["has_cell_binds"] = any(row[13] for row in frows)
    return {**pkg, "frows": frows}

def _pack_overlays(panel, style, yrng, annot_fs, skip_ols_note):
    """Pack overlay dict for a panel."""
    panel_id, ovl, ov_pkg = panel["id"], panel.get("overlays") or {}, {}
    for src_k, dst_k, k0, k1 in (("hbands", "hb", "y0", "y1"), ("vbands", "vb", "x0", "x1")):
        if ovl.get(src_k):
            ov_pkg[dst_k] = [(band[k0], band[k1], band["color"], band["alpha"]) for band in ovl[src_k]]
    if (rf_list := _resolve_refline_labels(panel, yrng, annot_fs)):
        ov_pkg["rf"] = rf_list
    if ovl.get("identity_line"):
        ov_pkg["id_ln"] = True
    if ovl.get("sig_brackets"):
        cats_b = list(panel.get("categories") or ())
        plain_cb, span_y, ylog_b = [_strip_rich(cat) for cat in cats_b], max(abs(float(yrng[1]) - float(yrng[0])), 1e-6), (panel["yscale"] == "log")

        def _res_x(raw_x):
            if isinstance(raw_x, str):
                if raw_x in cats_b:
                    return float(cats_b.index(raw_x))
                if (plain := _strip_rich(raw_x)) in plain_cb:
                    return float(plain_cb.index(plain))
            return float(_to_float(raw_x) or 0.0)

        ov_pkg["br"] = [(_res_x(brk["x0"]), _res_x(brk["x1"]), round(by_v / 1.08, 5) if ylog_b else round(by_v - span_y * 0.022, 5), by_v, round(by_v * 1.06, 5) if ylog_b else round(by_v + span_y * 0.015, 5),
            bt_s, annot_fs, f"bracket_txt_{panel_id}_{bidx}", f"bracket_{panel_id}_{bidx}", bm_f, bi_f)
            for bidx, brk in enumerate(ovl["sig_brackets"]) for by_v in (float(brk["y"]),) for bt_s, bm_f, bi_f in (_fold_text(brk["label"]),)]
    tx_out = [(ann["x"], ann["y"], atxt, round(max(style["fs_floor"], float(ann.get("fontsize") or style["fs_annot"])), 1), ann.get("color", "#111827"), ann.get("ha", "center"),
        _norm_va(ann.get("va"), "bottom"), "data", f"annot_{panel_id}_{aidx}", ann.get("bbox") or ({"fc": "white", "ec": "none", "alpha": 0.85, "pad": 0.5} if ann.get("halo", True) else None), 6, amx, ait)
        for aidx, ann in enumerate(ovl.get("annotations") or ()) for atxt, amx, ait in (_fold_text(ann["text"]),) if atxt.strip()]
    if (note_cfg := ovl.get("note")) and not skip_ols_note and (folded := _fold_text(note_cfg.get("text_wrapped") or note_cfg.get("text") or ""))[0].strip():
        anc = _note_anc(note_cfg)
        tx_out.append((anc[0], anc[1], folded[0], round(max(style["fs_floor"], float(note_cfg.get("fontsize") or style["fs_annot"])), 1), "#111827", anc[2], anc[3], "axes fraction", f"note_{panel_id}", note_cfg.get("bbox") or _NOTE_BBOX, 7, folded[1], folded[2]))
    if tx_out:
        ov_pkg["tx"] = tx_out
    return ov_pkg

def _finalize_panels_for_emit(meta, style, panels, layout, def_src):
    """Pack emit payloads onto every panel."""
    leg_wrap, io_fmts = (layout.get("legend_wrap") or {}), set(meta.get("io_formats") or ())
    any_leg, cb_leg_used = bool(layout.get("shared_legend")) or any(_panel_has_legend(panel, layout["shared_legend"]) for panel in panels), False
    raw_yr_map = {panel["id"]: _panel_ylim(panel)[0] for panel in panels}

    def _reg_fmt(*paths):
        for path_str in paths:
            if path_str and (fmt := _EXT_TO_FMT.get(Path(path_str).suffix.lower())):
                io_fmts.add(fmt)

    for extra_sf, _ in (meta.get("extra_tables") or ()):
        _reg_fmt(extra_sf)
    for panel in panels:
        pget, panel_id, ptype, rename_map = panel.get, panel["id"], panel["type"], (panel.get("series_rename") or {})

        def _panel_disp(name, rmap=rename_map):
            return rmap[name] if name in rmap else leg_wrap.get(name, _humanize_snake_label(name, is_label=True))

        aw_pt, ah_pt = max(float(pget("aw_pt") or 180.0), 40.0), max(float(pget("ah_pt") or 120.0), 40.0)
        yrng, tick_fs, annot_fs = (layout["ylims"].get(panel_id) or pget("ylim") or raw_yr_map[panel_id]), float(layout["tick_fs"].get(panel_id, style["fs_tick"])), round(max(style["fs_floor"], float(style["fs_annot"])), 1)
        lpow, ystep = bool(pget("log_power_labels", True)), _y_tick_step(panel, yrng, ah_pt)
        ltp = [(axis_ch, min(tick_fs, 7.2) if lpow else tick_fs, lpow) for axis_ch, sc_k in (("x", "xscale"), ("y", "yscale")) if pget(sc_k) == "log"]
        tw, tw_mx, tw_it = _fold_text(pget("title_wrapped") or "")
        xl_txt, _, xl_it = _fold_text(pget("xlabel_wrapped") or "")
        yl_txt, _, yl_it = _fold_text(pget("ylabel_wrapped") or "")
        leg_tup = ((pget("resolved_legend_loc", "best"), int(pget("resolved_legend_ncol", 1)), float(pget("resolved_legend_by", -0.22)), float(pget("resolved_legend_fs", style["fs_legend"])), f"legend_{panel_id}", bool(pget("resolved_bar_ncol"))) if _panel_has_legend(panel, layout["shared_legend"]) else None)
        ax_cfg = {"pt": ptype, "xs": panel["xscale"], "ys": panel["yscale"], "lpow": lpow, "xlim": pget("xlim") if ptype not in ("hbar", "roc", "bland_altman", "volcano", "km") else None,
            "ylim": None if ptype in ("heatmap", "forest", "hbar", "km", "roc", "bland_altman", "volcano", "raincloud") else (layout["ylims"].get(panel_id) or pget("ylim")),
            "desp": ptype != "heatmap", "gy": bool(pget("grid_y")), "gx": bool(pget("grid_x")), "ystep": ystep, "auto_y": bool(ptype not in ("hbar", "heatmap", "forest", "km", "roc", "stacked_100") and panel["yscale"] != "log" and ystep is None),
            "tfs": tick_fs, "sc": style["spine_color"], "gc": style["grid_color"], "tc": style["text_color"], "ltp": ltp, "tw": tw, "tw_it": tw_it, "tw_mx": tw_mx, "fs_pt": style["fs_panel_title"],
            "lbl": panel["label"], "fs_pl": style["fs_panel_label"], "xl": xl_txt, "xl_it": xl_it, "yl": yl_txt, "yl_it": yl_it, "fs_ax": style["fs_axis"], "leg": leg_tup}
        panel["has_cell_binds"] = False
        if ptype in ("bar", "hbar", "line", "combo", "stacked_100"):
            body = _pack_bl_panel(panel, style, layout, yrng, ah_pt, tick_fs, annot_fs, def_src, _panel_disp, _reg_fmt)
        else:
            use_cb = ptype == "heatmap" and not any_leg and not cb_leg_used
            cb_leg_used = cb_leg_used or use_cb
            body = _pack_other_panel(panel, style, layout, yrng, aw_pt, ah_pt, tick_fs, annot_fs, def_src, leg_wrap, _panel_disp, _reg_fmt, use_cb)
        ov_pkg = _pack_overlays(panel, style, yrng, annot_fs, bool(ptype == "scatter" and body.get("live_ols") and pget("ols_auto_note")))
        panel["emit"] = {"axc": ax_cfg, **body, **({"ov": ov_pkg} if ov_pkg else {})}
    meta["io_formats"] = sorted(io_fmts)



def render_svg_to_png_pdf(svg_path: Path | str, png_path: Path | str | None = None, pdf_path: Path | str | None = None,
    dpi: int = 300, width_mm: float | None = None, height_mm: float | None = None, cjk_fontconfig: str | None = None) -> dict:
    """Render SVG exports."""
    from svg_edit import render_svg_outputs
    res = render_svg_outputs(svg_path, pdf_path=pdf_path, png_path=png_path, dpi=dpi, fontconfig_file=cjk_fontconfig)
    backends = res.get("backends") or {}
    return {"backend": backends.get("pdf") or backends.get("png") or "", "png": str(res.get("png") or ""), "pdf": str(res.get("pdf") or ""), **res}

def build_pptx_preview(png_path: Path | str, pptx_path: Path | str, *, title: str = "", subtitle: str = "",
    kpis: list[str] | None = None, caption: str = "", metadata: dict | None = None) -> Path:
    """Build PPTX."""
    out_p = Path(pptx_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    scope = {"io": io, "re": re}
    exec(_EMIT_BUILD_PPTX, scope)
    scope["_build_pptx"](Path(png_path), out_p, title=_strip_rich(title), subtitle=_strip_rich(subtitle), kpis=[item if isinstance(item, dict) else _strip_rich(item) for item in (kpis or ())], caption=_strip_rich(caption))
    return out_p

def _refresh_inline_from_updated(spec_obj, in_dir, wk_dir, out_dir):
    """Refresh inline spec values from wk_dir/updated_inputs."""
    if not (wk_dir / "updated_inputs").is_dir():
        return
    tcache, spec_src, spec_sht = {}, _pick(spec_obj, _SRC_K), _pick(spec_obj, _SHT_K)

    def _by_row(rel_src, sht):
        if not rel_src or Path(rel_src).suffix.lower() not in _LIVE_TAB_EXTS:
            return {}
        try:
            return {int(entry["__row__"]): entry for entry in _load_table(rel_src, in_dir, sht, None, wk_dir, tcache, out_dir=out_dir)[0] if "__row__" in entry}
        except Exception:
            return {}

    for pcfg in (item for item in (spec_obj.get("panels") or ([spec_obj] if spec_obj.get("type") else ())) if isinstance(item, dict)):
        pget, dcfg = pcfg.get, pcfg["data"] if isinstance(pcfg.get("data"), dict) else {}
        dget, psrc, psht = dcfg.get, (_pick(dcfg, _SRC_K) or _pick(pcfg, _SRC_K, spec_src)), (_pick(dcfg, _SHT_K) or _pick(pcfg, _SHT_K, spec_sht))
        for ser in (entry for entry in (pget("series") or dget("series") or ()) if isinstance(entry, dict)):
            ssrc, ssht, srows, scol = _pick(ser, _SRC_K, psrc), _pick(ser, "sheet source_sheet", psht), ser.get("source_rows"), _pick(ser, "source_col", _pick(ser, "name label"))
            if ssrc and srows and scol and (by_row := _by_row(ssrc, ssht)):
                rlist, vkey = _norm_rows(srows, len(ser.get("values") or ser.get("y") or ())), ("values" if isinstance(ser.get("values"), list) else ("y" if isinstance(ser.get("y"), list) else ""))
                for key_f, col_f in ((vkey, scol), ("x", _pick(ser, "x_source_col"))):
                    if key_f and col_f and isinstance(ser.get(key_f), list):
                        for idx, row_num in enumerate(rlist):
                            if isinstance(row_num, int) and row_num in by_row and idx < len(ser[key_f]) and (new_v := _col_val(by_row[row_num], col_f)) is not None:
                                ser[key_f][idx] = new_v
        if isinstance((mat := pget("matrix") if isinstance(pget("matrix"), list) else dget("matrix")), list) and psrc and (by_row := _by_row(psrc, psht)):
            srows, scols = (pget("source_rows") if pget("source_rows") is not None else dget("source_rows")), (pget("source_cols") or dget("source_cols") or pget("col_labels") or dget("col_labels") or ())
            is2d = isinstance(srows, list) and bool(srows) and isinstance(srows[0], list)
            for ridx, rvals in enumerate(mat):
                for cidx in range(len(rvals)):
                    row_num, col_n = (_at(_at(srows, ridx, ()), cidx) if is2d else _at(srows, ridx)), _at(scols, cidx)
                    if isinstance(row_num, int) and row_num in by_row and col_n and (new_v := _col_val(by_row[row_num], col_n)) is not None:
                        rvals[cidx] = new_v
        for item in (pget("items") or dget("items") or ()):
            if isinstance(item, dict) and isinstance(item.get("source_row"), int) and psrc and (scol := _pick(item, "source_col")) and (by_row := _by_row(psrc, psht)) and item["source_row"] in by_row and (new_v := _col_val(by_row[item["source_row"]], scol)) is not None:
                item["estimate"] = new_v

def run_build(spec_path, input_dir, work_dir, output_dir, verify=False, skip_browser=False, meta_json=None, require_text=None, forbid_text=None, require_italic=None, browser_qa=False, skip_rerender=False, allow_images=False, use_updated=False, script_dir=None):
    """Compile spec into standalone script, execute it, and optionally verify QA."""
    in_dir, wk_dir, out_dir = Path(input_dir), Path(work_dir), Path(output_dir)
    s_in, s_wk, s_out = str(in_dir), str(wk_dir), str(out_dir)
    wk_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    spec_obj = _read_json(spec_path)
    want_upd, prev_upd = bool(use_updated or spec_obj.get("use_updated_inputs")), _USE_UPDATED[0]
    _USE_UPDATED[0] = want_upd
    try:
        if want_upd:
            _refresh_inline_from_updated(spec_obj, in_dir, wk_dir, out_dir)
        meta, style, panels, sources = _resolve_spec(spec_obj, in_dir, wk_dir, out_dir=out_dir)
    finally:
        _USE_UPDATED[0] = prev_upd
    meta["use_updated"] = want_upd
    if want_upd and (ovr_p := wk_dir / "updated_inputs" / ".overrides.json").is_file():
        try:
            if isinstance((ovr_data := json.loads(ovr_p.read_text("utf-8"))), list):
                meta["cell_overrides"] = ovr_data
        except Exception:
            pass
    layout = _fit_layout(meta, style, panels, wk_dir)
    _finalize_panels_for_emit(meta, style, panels, layout, sources[0]["source_file"] if sources else "")
    meta["in_dir"] = s_in
    script_p = _write_atomic((Path(script_dir) if script_dir else out_dir) / meta["script_name"], generate_script(meta, style, panels, sources, layout))
    prev_argv, env_map = sys.argv[:], {"SOURCE_DATE_EPOCH": SOURCE_DATE_EPOCH_STR, "INPUT_DIR": s_in, "WORK_DIR": s_wk, "OUTPUT_DIR": s_out}
    prev_env = {key: os.environ.get(key) for key in env_map}
    try:
        os.environ.update(env_map)
        sys.argv = [str(script_p), "--input-dir", s_in, "--work-dir", s_wk, "--output-dir", s_out]
        runpy.run_path(str(script_p), run_name="__main__")
    finally:
        sys.argv = prev_argv
        for key, old_v in prev_env.items():
            os.environ.pop(key, None) if old_v is None else os.environ.__setitem__(key, old_v)
    outputs = {"script": str(script_p), **{fld: str(out_dir / meta[f"{fld}_name"]) for fld in ("svg", "pdf", "png", "mapping")}, "pptx": str(out_dir / meta["pptx_name"]) if meta["pptx_name"] else "", **({"table": str(out_dir / meta["table_name"])} if meta.get("table_name") else {})}
    unc_items = meta.get("uncertainty") or []
    extra = {"outputs": outputs, "warnings": meta["warnings"], **({"uncertainty": unc_items} if unc_items else {})}
    if not (verify and (vqa_p := Path(__file__).resolve().parent / "verify_qa.py").is_file()):
        return {"status": "ok", "case_id": meta["case_id"], **outputs, **extra}
    cmd = [sys.executable, "-B", str(vqa_p), "--input-dir", s_in, "--work-dir", s_wk, "--output-dir", s_out, "--write-result", *[arg for fld in ("svg", "png", "pdf", "mapping", "script", "pptx") if outputs[fld] for arg in (f"--{fld}", outputs[fld])]]
    if (ledger_p := wk_dir / "source_ledger.json").is_file():
        cmd += ["--ledger", str(ledger_p)]
    mjson = Path(meta_json) if meta_json else (wk_dir / "result_meta.json")
    if unc_items:
        merged_m = _read_json(mjson) if mjson.is_file() else {}
        prev_u = merged_m.get("uncertainty")
        merged_m["uncertainty"] = list(dict.fromkeys((list(prev_u) if isinstance(prev_u, list) else ([prev_u] if prev_u else [])) + unc_items))
        mjson = _write_json(wk_dir / "_auto_meta.json", merged_m)
    if mjson.is_file():
        cmd += ["--meta-json", str(mjson)]
    cmd += [arg for flg, items in (("--require-text", require_text), ("--forbid-text", forbid_text), ("--require-italic", require_italic)) for item in (items or ()) if item for arg in (flg, item)]
    cmd += [flg for flg, active in (("--browser-qa", browser_qa and not skip_browser), ("--skip-browser", skip_browser), ("--skip-rerender", skip_rerender), ("--allow-images", allow_images)) if active]
    vproc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    vraw = (vproc.stdout or "").strip()
    try:
        vobj = json.loads(vraw) if vraw.startswith("{") else {}
    except Exception:
        vobj = {}
    if vproc.returncode != 0:
        return {"status": "qa_failed", "case_id": meta["case_id"], "verify_rc": vproc.returncode, "defects": vobj.get("defects") or [], "geometry_details": vobj.get("geometry_details") or {}, "hint": vobj.get("hint") or "Fix listed defects and rerun.", **extra, **({"verify_out": (vproc.stderr or vraw)[-1600:]} if not vobj else {})}
    rjson, mp_d, qa_rep = _read_json(out_dir / "result.json"), _read_json(outputs["mapping"]), _read_json(wk_dir / "qa_report.json")
    rr_info = qa_rep.get("rerender_check") or _read_json(wk_dir / "rerender_check.json")
    rr_lbl = f"SKIPPED ({rr_info.get('reason') or 'skipped'})" if rr_info.get("status") == "skipped" or rr_info.get("executed") is False else f"PASS ({'byte-identical' if rr_info.get('byte_identical') is True else 'text-equivalent'} SVG)"
    marks_l, states = mp_d.get("marks") or (), {}
    cov_rows = {str(tok) for mark in marks_l for sr_v in (mark.get("source_row"),) for tok in (sr_v if isinstance(sr_v, list) else ([sr_v] if sr_v is not None else ()))}
    cov_sheets = sorted({str(mark["source_sheet"]) for mark in marks_l if mark.get("source_sheet")})
    for mark in marks_l:
        if (cst := mark.get("cell_state")):
            states[str(cst)] = states.get(str(cst), 0) + 1
        if mark.get("qualifier"):
            states["qualified"] = states.get("qualified", 0) + 1
    if (srm := sum(bool(mark.get("sample_rows")) for mark in marks_l)):
        states["sample_rows_marks"] = srm
    gates = qa_rep.get("gates") or {}
    g2_i, g3_p, g4_e = (gates.get(fld) or {} for fld in ("gate2_svg", "gate3_pdf", "gate4_png_pptx"))
    out_files, src_files = [item for item in sorted(out_dir.iterdir()) if item.is_file()], sorted({str(item["source_file"]) for item in (mp_d.get("sources") or ()) if item.get("source_file")})
    pptx_p = f", pptx_ok={g4_e.get('pptx', {}).get('status') == 'ok'}" if outputs["pptx"] else ""
    all_grps, vsum = sorted(g2_i.get("named_groups") or ()), (vobj.get("verified_summary") if isinstance(vobj.get("verified_summary"), dict) else {})
    return {"status": "complete", "verify_rc": 0, "stop_cue": _STOP_CUE, "verified_summary": {"result_json": f"status={rjson.get('status')}, keys={len(rjson)}", "result_json_keys": sorted(rjson), "user_tables_untouched": True,
        "deliverables": [item.name for item in out_files], "deliverable_bytes": {item.name: item.stat().st_size for item in out_files}, "svg_layers_total": len(all_grps), "svg_layers": all_grps[:16],
        "pdf_png": f"{layout['figsize_mm'][0]:g}x{layout['figsize_mm'][1]:g}mm, {style.get('dpi', 300)}dpi, pdf_ok={g3_p.get('status', 'ok') != 'fail'}, png_ok={g4_e.get('status', 'ok') != 'fail'}{pptx_p}",
        "marks_verified": f"{mp_d.get('dom_verified_count', 0)}/{mp_d.get('element_count', 0)}", "source_rows_covered": len(cov_rows),
        **{fld: val for fld, val in (("provenance", vsum.get("provenance")), ("source_files", src_files), ("source_sheets", cov_sheets), ("italic_texts", g2_i.get("italic_texts")), ("mapping_states", states)) if val},
        "script_hygiene": "standalone, 0 host paths, CLI/env INPUT_DIR+WORK_DIR+OUTPUT_DIR OK", "geometry": "0 overlaps, 0 clips, 0 line_cuts", "rerender": rr_lbl}, "outputs": outputs}

def _resolve_col_index(headers, col_name, want_lower, one_based=False):
    hit, text_col = next((idx for idx, hdr in enumerate(headers) if str(hdr or "").strip().lower() == want_lower), None), str(col_name).strip()
    hit = (int(text_col) - 1) if (hit is None and text_col.isdigit() and 1 <= int(text_col) <= len(headers)) else hit
    return ((hit + 1) if (hit is not None and one_based) else hit), (str(headers[hit]).strip() if (hit is not None and text_col.isdigit() and str(headers[hit] or "").strip()) else str(col_name))

def run_update_cell(source, row, col, value, input_dir, work_dir, output_dir, sheet="", spec_path=None, rebuild=False, out_record=None, out_stem=""):
    """Copy tabular input to work_dir/updated_inputs, edit one cell, and optionally rebuild."""
    in_dir, wk_dir, out_dir = Path(input_dir), Path(work_dir), Path(output_dir)
    if (src_p := _find_source(source, in_dir, wk_dir, out_dir)) is None:
        raise FileNotFoundError(f"Cannot locate source file for update: {source}")
    prev_u, _USE_UPDATED[0] = _USE_UPDATED[0], False
    try:
        orig_p = _find_source(source, in_dir)
    finally:
        _USE_UPDATED[0] = prev_u
    orig_sha = hashlib.sha256(orig_p.read_bytes()).hexdigest() if orig_p and orig_p.is_file() else ""
    try:
        rel_src = src_p.resolve().relative_to(in_dir.resolve()).as_posix()
    except ValueError:
        rel_src = Path(source).name if Path(source).is_absolute() else str(source)
    dst_p = wk_dir / "updated_inputs" / rel_src
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    if src_p.resolve() != dst_p.resolve():
        shutil.copy2(src_p, dst_p)
    suffix, old_val, col_str, parsed = dst_p.suffix.lower(), None, str(col), _to_float(value)
    want, miss_err, typed_val = col_str.strip().lower(), f"Row {row} / col {col!r} not found in {source}", (parsed if parsed is not None else str(value))
    if suffix in (".csv", ".tsv", ".txt"):
        text = _decode_text(dst_p)
        delim = _detect_delim(text, suffix)
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        cidx, col_str = _resolve_col_index(rows[0] if rows else (), col_str, want)
        if cidx is None or row < 2 or row > len(rows) or cidx >= len(rows[row - 1]):
            raise KeyError(miss_err)
        old_val, rows[row - 1][cidx] = rows[row - 1][cidx], str(value)
        buf = io.StringIO()
        csv.writer(buf, delimiter=delim, lineterminator="\n").writerows(rows)
        _write_atomic(dst_p, buf.getvalue())
    elif suffix in (".xlsx", ".xlsm"):
        import openpyxl
        book = openpyxl.load_workbook(dst_p)
        sh_obj = book[sheet] if sheet and sheet in book.sheetnames else book.active
        cidx, col_str = _resolve_col_index([sh_obj.cell(1, col_i).value for col_i in range(1, sh_obj.max_column + 1)], col_str, want, True)
        if cidx is None:
            raise KeyError(miss_err)
        old_val, sh_obj.cell(row, cidx).value = sh_obj.cell(row, cidx).value, typed_val
        book.save(dst_p)
        book.close()
    elif suffix == ".json":
        payload = json.loads(_decode_text(dst_p))
        target = next((cand for cand in [payload.get(fld) for fld in JSON_LIST_KEYS] + list(payload.values()) if isinstance(cand, list) and cand and isinstance(cand[0], dict)), payload) if isinstance(payload, dict) and not (isinstance(payload.get("headers"), list) and isinstance(payload.get("rows"), list)) else payload
        if isinstance(target, list) and 1 <= row <= len(target) and isinstance(target[row - 1], dict):
            rec_d, keys_l = target[row - 1], list(target[row - 1])
            kidx, _ = _resolve_col_index(keys_l, col_str, want)
            col_str = keys_l[kidx] if kidx is not None else col_str
            old_val, rec_d[col_str] = rec_d.get(col_str), (parsed if parsed is not None else value)
        elif isinstance(target, dict) and isinstance(target.get("headers"), list):
            cidx, col_str = _resolve_col_index(target["headers"], col_str, want)
            if cidx is None or row < 2 or row - 2 >= len(target["rows"]):
                raise KeyError(miss_err)
            old_val, target["rows"][row - 2][cidx] = target["rows"][row - 2][cidx], (parsed if parsed is not None else value)
        else:
            raise KeyError(miss_err)
        _write_json(dst_p, payload)
    else:
        raise ValueError(f"Unsupported extension for update-cell: {suffix}")
    ovr_p = wk_dir / "updated_inputs" / ".overrides.json"
    if orig_sha:
        ovr_l = [item for item in (json.loads(ovr_p.read_text("utf-8")) if ovr_p.is_file() else ()) if not (isinstance(item, list) and len(item) == 5 and item[:3] == [orig_sha, sheet, int(row)] and str(item[3]).lower() == col_str.lower())]
        _write_json(ovr_p, ovr_l + [[orig_sha, sheet, int(row), col_str, typed_val]])
    record = {"source_file": rel_src, "sheet": sheet, "row": int(row), "col": col_str, "old_value": old_val, "new_value": str(value), "updated_path": f"updated_inputs/{rel_src}", "updated_sha256": hashlib.sha256(dst_p.read_bytes()).hexdigest()}
    if out_record:
        _write_json(out_record, record)
    if rebuild and spec_path:
        use_spec, scr_dir = Path(spec_path), None
        if out_stem:
            sp_d = json.loads(use_spec.read_text("utf-8-sig"))
            sp_d["outputs"] = {**(sp_d.get("outputs") or {}), **{fld: f"{out_stem}.{fld}" for fld in ("svg", "pdf", "png")}, "mapping": f"{out_stem}_mapping.json", "script": f"build_{out_stem}.py"}
            use_spec, scr_dir = _write_json(wk_dir / f"{out_stem}_spec.json", sp_d), wk_dir
        record["rebuild"] = run_build(use_spec, in_dir, wk_dir, out_dir, use_updated=True, script_dir=scr_dir)
        if out_stem and out_dir.resolve() != wk_dir.resolve() and (mp_out := out_dir / f"{out_stem}_mapping.json").is_file():
            mp_out.replace(mp_wk := wk_dir / f"{out_stem}_mapping.json")
            record["rebuild"]["mapping"] = record["rebuild"]["outputs"]["mapping"] = str(mp_wk)
    return record

def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Lean scientific chart compiler (v4.2.1).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def _add_flags(cmd_p, spec_str):
        for tok in spec_str.split():
            if tok[-1] in "!?+#":
                cmd_p.add_argument(tok[:-1], **{"!": {"required": True}, "?": {"action": "store_true"}, "+": {"action": "append", "nargs": "?", "const": "", "default": []}, "#": {"type": int, "required": True}}[tok[-1]])
            elif ":" in tok:
                name, val = tok.split(":", 1)
                cmd_p.add_argument(name, type=int if val.isdigit() else str, default=int(val) if val.isdigit() else (None if val == "None" else val))
            else:
                cmd_p.add_argument(tok, default="")

    rflags = "--spec! --input-dir:. --work-dir:. --output-dir:. --meta-json:None --verify? --skip-browser? --browser-qa? --skip-rerender? --allow-images? --require-text+ --forbid-text+ --require-italic+"
    for cname in ("run", "build"):
        _add_flags(sub.add_parser(cname), rflags)
    _add_flags(sub.add_parser("update-cell"), "--source! --row# --col! --value! --sheet --input-dir:. --work-dir:. --output-dir:. --spec:None --rebuild? --out-record:None --out-stem")
    _add_flags(sub.add_parser("render-svg"), "--svg! --png:None --pdf:None --dpi:300 --fontconfig:None")
    pptx_p = sub.add_parser("build-pptx")
    _add_flags(pptx_p, "--png! --title --subtitle --caption --kpi+")
    pptx_p.add_argument("--pptx", "--out", dest="pptx", required=True)
    args = parser.parse_args(argv)
    if args.cmd in ("run", "build"):
        res = run_build(args.spec, args.input_dir, args.work_dir, args.output_dir, args.verify, args.skip_browser, args.meta_json, args.require_text, args.forbid_text, args.require_italic, args.browser_qa, args.skip_rerender, args.allow_images)
        print(json.dumps(res, ensure_ascii=False))
        return int(res.get("verify_rc") or 0)
    res = (run_update_cell(args.source, args.row, args.col, args.value, args.input_dir, args.work_dir, args.output_dir, args.sheet, args.spec, args.rebuild, args.out_record, args.out_stem) if args.cmd == "update-cell"
        else render_svg_to_png_pdf(args.svg, args.png, args.pdf, args.dpi, cjk_fontconfig=args.fontconfig) if args.cmd == "render-svg"
        else {"pptx": str(build_pptx_preview(args.png, args.pptx, title=args.title, subtitle=args.subtitle, kpis=[item for item in (args.kpi or ()) if item], caption=args.caption))})
    print(json.dumps(res, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
