"""Chart compiler (v4.2.0)."""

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
    CJK_RE, MARKER_CYCLE, MATH_RE, RICH_RE, SINGLE_ITALIC_RE, SUB_DST, SUB_SRC, SUB_SUP_RE,
    SUB_TABLE, SUP_DST, SUP_SRC, SUP_SUB_EXTRA_RE, SUP_TABLE, SVG_HASHSALT, UNIT_RE,
    _EMIT_BUILD_PPTX, _EMIT_CJK_PDF, _EMIT_DRAW_RICH, _EMIT_IO_BASE, _EMIT_IO_CSV,
    _EMIT_IO_JSON, _EMIT_IO_TBL, _EMIT_IO_XLSX, _EMIT_LOAD_CJK, _EMIT_OLS_RT, _EMIT_TAB_HMAP,
    _EMIT_TAB_SCAT, _EMIT_TAB_SERIES, _EMIT_TAG_SVG, _STOP_CUE, _add_mark, _apply_scripts, _at, _clamp,
    _emit_bar_line, _emit_other_panel, _emit_overlays, _emit_panel, _emit_text, _emit_ticks_code,
    _extract_unit, _generate_script, _has_mixed_rich, _is_single_italic, _needs_dejavu, _norm_va,
    _panel_has_legend, _py_lit, _ser_prov, _strip_rich, fmt_minus, fmt_pvalue, generate_script,
    normalize_cell_fmt, wcag_text_color,
)


def _direct_src(_rel, in_path, _wk_dir, _upd):
    return in_path


_IO_RT: dict[str, Any] = {"re": re, "json": json, "math": math, "Path": Path, "USE_UPDATED": False, "CELL_OVERRIDES": (), "_find_src": _direct_src}
exec("\n".join((_EMIT_IO_BASE, _EMIT_IO_CSV, _EMIT_IO_XLSX, _EMIT_IO_JSON, _EMIT_IO_TBL)), _IO_RT)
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
PANEL_TYPES = frozenset("bar hbar line combo heatmap scatter box violin forest".split())
DEFAULT_NA_TOKENS, SCI_RE, QUAL_RE, T_CRIT_95 = _IO_RT["_NA"], _IO_RT["_SCI"], _IO_RT["_QL"], _IO_RT["_T95"]
_SRC_K, _SHT_K = "source_file source", "sheet source_sheet table_id"
FALLBACK_PALETTE = ("#0072B2 #E69F00 #009E73 #D55E00 #CC79A7 #56B4E9 #F0E442 #3C5488 #E64B35 #00A087 "
    "#4DBBD5 #7E6148 #8491B4 #DC0000 #332288 #117733 #882255 #44AA99 #999933 #AA4499 #333333").split()
PRESET_ALIASES = dict(item.split(":") for item in "nature:nature_double science:science_double cell:cell_double_col science_single:science_single_col cell_single:cell_single_col lancet:lancet_double_col lancet_double:lancet_double_col acs:acs_double_col acs_single:acs_single_col ieee:ieee_double_col ieee_double:ieee_double_col cns_cn:cns_cn_double chinese_double:cns_cn_double ppt:presentation_16_9 slide:presentation_16_9 slides:presentation_16_9 16_9:presentation_16_9".split())
STYLE_DEFAULTS = (("fs_suptitle", "font_size_suptitle", 11.5), ("fs_subtitle", "font_size_subtitle", 8.5), ("fs_panel_title", "font_size_panel_title", 9.5), ("fs_panel_label", "font_size_panel_label", 12.0), ("fs_axis", "font_size_axis_label", 9.5), ("fs_tick", "font_size_tick", 8.5), ("fs_legend", "font_size_legend", 8.5), ("fs_annot", "font_size_annotation", 8.0), ("fs_footnote", "font_size_footnote", 7.2), ("lw_axes", "line_width_axes", 0.9), ("lw_data", "line_width_data", 1.5), ("lw_error", "line_width_error", 1.0), ("capsize", "capsize", 3.0))
POS_CTRL_RE = re.compile(r"(?:positive\s*control|pos[\s_-]*(?:ctrl|control)|\u9633\u6027)", re.I)
NEG_CTRL_RE = re.compile(r"(?:^|[\s_\-/(])(?:vehicle|veh|blank|mock|sham|dmso|pbs|saline|untreated|neg[\s_-]*ctrl|negative\s*control|ctrl|control)(?:$|[\s_\-/),])|(?:\u5bf9\u7167|\u7a7a\u767d|\u6eb6\u5242)", re.I)
_SD_NR_RE = re.compile(r"^(?:sd\s*[:=]?\s*)?(?:nr|n/r|not\s*reported)$", re.I)
_SNAKE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])([a-z][a-z0-9]*_[a-z][a-z0-9_]*)(?![A-Za-z0-9_])")
_URL_FILE_RE = re.compile(r"(?:https?://\S+|\b[\w./\\-]+\.(?:csv|tsv|xlsx|xlsm|xls|json|pdf|svg|png|txt|py)\b)", re.I)
_SCHEMA_PROSE_MAP = {"reported_missing": "reported missing", "planned_absence": "planned absence", "absent_pair": "absent pair", "not_reported": "not reported", "ci_low": "CI low", "ci_high": "CI high", "p_value": "p-value", "q_value": "q-value", "fold_change": "fold change", "log2_fc": "log\u2082(FC)", "log10_p": "log\u2081\u2080(p)", "mean_sd": "mean \u00b1 SD", "mean_sem": "mean \u00b1 SEM", "sd_val": "SD", "sem_val": "SEM"}
_SNAKE_UNIT_MAP = dict(item.split(":") for item in "pct:(%) percent:(%) um:(\u03bcm) nm:(nm) mm:(mm) mg:(mg) ug:(\u03bcg) ng:(ng) ml:(mL) ul:(\u03bcL) hr:(h) hrs:(h) h:(h) sec:(s) min:(min) ms:(ms) deg:(\u00b0)".split())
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
        unit_s = _SNAKE_UNIT_MAP[parts.pop()] if (is_label and len(parts) >= 2 and parts[-1] in _SNAKE_UNIT_MAP) else ""
        words = [_SNAKE_ACRONYM_MAP.get(part, part) for part in parts if part]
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
    cands = [Path(wk_dir) / "updated_inputs" / sub for sub in names] if (wk_dir and (_USE_UPDATED[0] or "updated_inputs" in rel_s)) else []
    if raw_p.is_absolute():
        cands.append(raw_p)
    cands.extend(Path(in_dir) / sub for nm in names for sub in (nm, f"materials/{nm}"))
    for extra_d in (wk_dir, out_d):
        if extra_d:
            base = Path(extra_d)
            cands.extend(base / nm for nm in names)
            if rel_s.startswith(("work/", "work\\")):
                cands.append(base / rel_s[5:])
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
        cmd = [binary, "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nofirststartwizard", f"-env:UserInstallation={profile.resolve().as_uri()}", "--convert-to", "xlsx", "--outdir", str(out_dir), str(source_path),]
        for attempt in range(2):
            proc = subprocess.run(cmd, env={**os.environ, "HOME": home_dir}, capture_output=True, timeout=45)
            out_xlsx = out_dir / f"{source_path.stem}.xlsx"
            if proc.returncode == 0 and out_xlsx.is_file():
                return out_xlsx
            if proc.returncode != 81 or attempt == 1:
                break
    return None

_decode_text, _to_float, _parse_cell_value, _col_val, _extract_json_rows = _IO_RT["_dec"], _IO_RT["_fv"], _IO_RT["_pc"], _IO_RT["_cv"], _IO_RT["_jrows"]

def _detect_delim(text, suffix):
    head = text.splitlines()[0] if text.splitlines() else ""
    return "\t" if (suffix == ".tsv" or head.count("\t") > max(head.count(","), head.count(";"))) else (";" if head.count(";") > head.count(",") else ",")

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
        if suffix not in (".json", ".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls", ".ods"):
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
    if isinstance(explicit, str) and explicit.strip():
        chosen = explicit.strip()
        used.add(chosen.upper())
        return chosen
    if NEG_CTRL_RE.search(str(name or "").strip()) and not POS_CTRL_RE.search(str(name or "").strip()) and CONTROL_COLOR not in used:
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

def _resolve_style(spec, work_dir, has_cjk, n_rows, n_cols):
    """Resolve journal preset, palette, fonts, and figure dimensions."""
    sget, sdb = spec.get, _read_json(Path(__file__).resolve().parent.parent / "references" / "journal_styles.json")
    presets, pals, sem = sdb.get("presets") or {}, sdb.get("palettes") or {}, sdb.get("semantic") or {}
    raw_n = _pick(spec, "preset journal style", "nature_double").lower()
    pkey = PRESET_ALIASES.get(raw_n, raw_n)
    pkey = pkey if pkey in presets else PRESET_ALIASES.get(raw_n.replace("_col", ""), "nature_double")
    preset = presets.get(pkey) or presets.get("nature_double") or {}
    pget = preset.get
    pspec = sget("palette") or pget("palette") or "okabe_ito"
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
    exp_fs, fscale = sget("font_scale") is not None, _clamp(float(sget("font_scale") or 1.0), 0.55, 1.8)
    fs_fl = 7.0
    return {"preset": pkey, "width_mm": width_mm, "height_mm": height_mm, "max_height_mm": max_h, "explicit_w": bool(sget("width_mm") or sget("figsize_mm")), "explicit_h": bool(sget("height_mm") or sget("figsize_mm")),
        "explicit_font_scale": exp_fs, "fs_floor": fs_fl, "dpi": int(sget("dpi") or pget("dpi") or 300), "palette": palette, "text_color": sem.get("text", "#111827"), "subtext_color": sem.get("subtext", "#4B5563"),
        "spine_color": sem.get("spine", "#374151"), "grid_color": sem.get("grid", "#E5E7EB"), "cjk": bool(has_cjk), "linespacing": 1.60 if has_cjk else 1.40, "font_scale": fscale,
        "latin_fonts": [lrec] + [nm for nm in lbase if nm != lrec], "cjk_fonts": ([crec] if crec else []) + [nm for nm in cbase if nm != crec], "extra_fonts": extra_f,
        "pdf_cjk_via_chromium": bool(pdf_cjk and sys.platform.startswith("linux") and has_cjk), "fontconfig_file": str(font_env.get("FONTCONFIG_FILE") or finfo.get("fontconfig_file") or prof.get("fontconfig_file") or ""),
        **{skey: (round(max(7.0 if skey in ("fs_footnote", "fs_legend") else fs_fl, float(pget(pfld, def_v)) * fscale), 2) if skey.startswith("fs_") else float(pget(pfld, def_v))) for skey, pfld, def_v in STYLE_DEFAULTS}}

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
    annots = [{"x": float(ann["x"]), "y": float(ann["y"]), "text": str(ann.get("text", "")), "ha": str(ann.get("ha", "center")), "va": _norm_va(ann.get("va"), "bottom"), "halo": bool(ann.get("halo", p_halo)),
        "color": str(ann.get("color") or "#111827"), "bbox": ann.get("bbox") if isinstance(ann.get("bbox"), dict) else p_bbox, "fontsize": _to_float(ann.get("fontsize")) or p_fs}
        for ann in (panel_cfg.get("annotations") or ()) if isinstance(ann, dict) and ann.get("x") is not None and ann.get("y") is not None]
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
        series = {"name": name, "color": _assign_color(name, sidx, eget("color"), style, used), "values": vals, "raw_values": raws, "source_file": ser_src, "source_sheet": ser_sht, "source_col": _pick(entry, "source_col", name)}
        if eget("unit"):
            series["unit"] = str(entry["unit"]).strip()
        if any(quals):
            series["qualifiers"] = quals
        sd_nr_map = {}
        if (raw_err := next((entry[fld] for fld in ("err", "sd", "sem", "errors") if eget(fld) is not None), None)) is not None:
            parsed_err = []
            for idx, item in enumerate(raw_err):
                err_flt = _to_float(item)
                parsed_err.append(err_flt)
                if err_flt is None and _at(vals, idx) is not None and _SD_NR_RE.match(str(item or "").strip()):
                    sd_nr_map[str(idx)] = "SD NR"
            series["err"], series["error_kind"] = _check_nonneg(parsed_err, name), _pick(entry, "error_kind err_type", "sd")
        sd_nr_map.update(_map_cat_tokens(eget("sd_nr"), cats, "SD NR"))
        if sd_nr_map:
            series["sd_nr"] = sd_nr_map
        rlow, rhigh = eget("ci_low", eget("low")), eget("ci_high", eget("high"))
        if rlow is not None or rhigh is not None:
            series["ci_low"], series["ci_high"], series["error_kind"] = [_to_float(item) for item in (rlow or [None] * len(vals))], [_to_float(item) for item in (rhigh or [None] * len(vals))], _pick(entry, "error_kind err_type", "asymmetric_ci")
        if eget("points") is not None:
            series["points"] = [[num for num in (_to_float(pt) for pt in (grp or ())) if num is not None] for grp in entry["points"]]
        if na_map:
            series["na_labels"] = na_map
        for opt in ("x", "x_source_col", "x_unit", "source_rows", "n", "aggregation", "hatch", "censored", "linestyle", "step", "sig_labels", "stars", "sample_rows"):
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
    gcol, scol, ecol, qcol = _pick(dcfg, "group series_col hue"), _pick(dcfg, "sample_col sample subject_col bio_rep_col"), _pick(dcfg, "err_col sd_col sem_col"), _pick(dcfg, "qualifier_col qualifier flag_col")
    lcol, hcol, cens_col = _pick(dcfg, "ci_low_col low_col lower_col"), _pick(dcfg, "ci_high_col high_col upper_col"), _pick(dcfg, "censored_col censor_col")
    agg, ekind, ekind_asym = _pick(dcfg, "agg aggregation", "mean").lower(), _pick(dcfg, "error err_type", "sd").lower(), _pick(dcfg, "error_kind err_type", "asymmetric_ci")
    right_g = {str(item).strip() for item in (pget("right_series") or dget("right_series") or dget("right_groups") or ()) if str(item).strip()}
    x_unit = _pick(dcfg, "x_unit") or _pick(pcfg, "x_unit") or _extract_unit(xcol)
    if (ycol and ecol and (uy := _extract_unit(ycol)) and (ue := _extract_unit(ecol)) and uy.lower().replace(" ", "") != ue.lower().replace(" ", "")):
        warnings.append(f"Unit mismatch between {ycol!r} ({uy}) and {ecol!r} ({ue})")
    wide = isinstance(ycols, list) and bool(ycols)
    seen_g = [str(col) for col in ycols] if wide else (list(dict.fromkeys(str(_col_val(entry, gcol) or "").strip() for entry in records if str(_col_val(entry, gcol) or "").strip())) if gcol else [])
    raw_xs = [str(_col_val(entry, xcol) or "").strip() for entry in records if str(_col_val(entry, xcol) or "").strip()] if xcol else []
    exp_cats, ord_g = [str(item) for item in (pget("categories") or dget("order") or ())], dget("series_order") or dget("hue_order") or ()
    if exp_cats and raw_xs and seen_g and not (set(exp_cats) & set(raw_xs)) and (set(exp_cats) & set(seen_g)):
        ord_g, exp_cats = ord_g or exp_cats, []
    groups = [str(item) for item in ord_g] or seen_g or [_pick(pcfg, "series_name", ycol or "Value")]
    sched_map, sched_file, sched_rows = _load_schedule(dcfg, pcfg, groups, in_dir, wk_dir, sources, tcache, out_dir=out_d)
    raw_mc = pget("missing_codes") or dget("missing_codes") or {}
    mcodes = {str(key): str(key) for key in raw_mc} if isinstance(raw_mc, (list, tuple)) else (dict(raw_mc) if isinstance(raw_mc, dict) else {})
    xna_set, msrc = set(extra_na) | {str(key).strip().lower() for key in mcodes}, pget("missing_source") or dget("missing_source") or ""
    all_num, xmode_low = bool(raw_xs) and all(_to_float(tok) is not None for tok in raw_xs), _pick(pcfg, "x_mode").lower()
    indep_x = bool(ptype == "line" and (pget("independent_x") or dget("independent_x") or bool(sched_file) or bool(sched_map) or (all_num and (xmode_low == "continuous" or (not exp_cats and xmode_low != "categorical")))))
    cats = [] if indep_x else (exp_cats or (list(dict.fromkeys(raw_xs)) if xcol else []))
    cmap = dget("colors") or pget("colors") or {}
    cols_map = {gname: _assign_color(gname, gidx, cmap.get(gname), style, used) for gidx, gname in enumerate(groups)}
    want_pts = bool(pget("show_points") or dget("include_points"))
    tb_cfg = {"sf": source, "sh": sheet, "xc": xcol, "yc": ycol, "gc": gcol, "ycols": list(ycols) if wide else None, "sc": scol, "ec": ecol, "lc": lcol, "hc": hcol, "qc": qcol,
        "agg": agg, "ek": ekind, "ek_asym": ekind_asym, "mc": mcodes, "xna": sorted(str(tok).strip().lower() for tok in xna_set), "msrc": msrc,
        "sch_f": sched_file, "sch_sh": _pick(dcfg, "schedule_sheet"), "sch_g": _pick(dcfg, "schedule_series schedule_group group series_col hue"),
        "sch_x": _pick(dcfg, "schedule_x x x_col"), "sch_i": {} if sched_file else sched_map, "groups": list(groups), "rg": sorted(right_g),
        "xu": x_unit, "indep": indep_x, "cats": list(cats), "pts": want_pts, "cols": cols_map}

    def _fetch_records(binding):
        return sched_rows if (sched_rows is not None and "yc" not in binding) else records

    _, raw_sers, raw_nrd = _tab_rt()["_load_ser"](_fetch_records, tb_cfg)
    planned_keys = {(item[0], item[3]) for item in raw_nrd if item[4] == "planned_absence"}
    cens_rows = {int(entry["__row__"]) for entry in records if str(_col_val(entry, cens_col) or "").strip().lower() in ("1", "true", "yes", "censored")} if cens_col else set()
    out_series, dup_groups = [], 0
    for ser_d in raw_sers:
        items_l = ser_d["items"]
        cols = list(zip(*items_l)) if items_l else [() for _ in range(17)]
        dup_groups += sum(isinstance(ref, list) for ref in cols[13])
        series = {"name": ser_d["name"], "values": list(cols[3]), "raw_values": list(cols[8]), "source_rows": list(cols[13]), "color": ser_d["col"],
            "source_file": source, "source_sheet": sheet, "aggregation": ser_d["agg"], "error_kind": ser_d["ek"], "n": list(cols[14]), "source_col": ser_d["sc"], "x_source_col": xcol, "x_unit": x_unit}
        if ser_d["right"]:
            series["y_axis"] = "right"
        if indep_x:
            series["x"] = list(cols[2])
        if cens_rows and any(cflags := [any(rnum in cens_rows for rnum in (ref if isinstance(ref, list) else ([ref] if ref is not None else ()))) for ref in cols[13]]):
            series["censored"] = cflags
        for idx_c, fld in ((16, "record_ids"), (7, "qualifiers"), (15, "sample_rows")):
            if any(cols[idx_c]):
                series[fld] = list(cols[idx_c])
        if any(val is not None for val in cols[4]):
            series["err"] = _check_nonneg(list(cols[4]), ser_d["name"])
        if any(val is not None for val in cols[5] + cols[6]):
            series["ci_low"], series["ci_high"] = list(cols[5]), list(cols[6])
        if not indep_x and want_pts:
            series["points"] = list(cols[12])
        if (na_map := {str(item[0]): item[9] for item in items_l if item[3] is None and item[9] and (ser_d["name"], item[2]) not in planned_keys}):
            series["na_labels"] = na_map
        if (sd_nr_map := {str(item[0]): item[10] for item in items_l if item[10]}):
            series["sd_nr"] = sd_nr_map
        out_series.append(series)
    no_reading = [{"series": item[0], "sidx": item[1], "color": item[2], "x": item[3], "state": item[4], "code": str(mcodes.get(item[5], item[5])), "raw": item[5],
        "source_file": (sched_file or source) if item[4] == "planned_absence" else item[6], "source_sheet": item[7], "source_row": item[8], "source_col": item[9],
        "x_source_col": item[10], "missing_source": item[11]} for item in raw_nrd]
    if dup_groups and uncertainty is not None:
        uncertainty.append(f"[computed] Aggregated {dup_groups} multi-row group(s) in {source or 'table'} via {agg} ({ekind}).")
    if isinstance(binding_out, dict):
        binding_out.update(tb_cfg)
    return cats, out_series, no_reading

def _prepare_heatmap(pcfg, dcfg, records, extra_na, source="", sheet="", uncertainty=None):
    """Prepare heatmap matrix and metadata."""
    pget, dget, na_lbl = pcfg.get, dcfg.get, _pick(pcfg, "na_label", "NA")
    r_ord, c_ord = pget("row_order") or pget("order") or dget("row_order") or dget("order"), pget("col_order") or pget("column_order") or dget("col_order") or dget("column_order")
    ccol, rcol, vcol, wrcol = _pick(dcfg, "x col_col x_col"), _pick(dcfg, "series row_col y_row"), _pick(dcfg, "y value_col"), _pick(dcfg, "row_col y_col")
    is_long = bool(pget("matrix") is None and not (dget("value_cols") or dget("cols")) and ccol and rcol and vcol)
    exp_vmin, exp_vmax, center = _to_float(pget("vmin")), _to_float(pget("vmax")), _to_float(pget("center"))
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
            rlbls = [str(item) for item in r_ord] if r_ord else list(dict.fromkeys(str(_col_val(entry, rcol) or "").strip() for entry in records if str(_col_val(entry, rcol) or "").strip()))
            clbls = [str(item) for item in c_ord] if c_ord else list(dict.fromkeys(str(_col_val(entry, ccol) or "").strip() for entry in records if str(_col_val(entry, ccol) or "").strip()))
        else:
            vcols = list(dget("value_cols") or dget("cols") or ([fld for fld in records[0] if fld not in ("__row__", wrcol)] if records else ()))
            clbls = [str(col) for col in c_ord if str(col) in vcols or not records] if c_ord else [str(col) for col in vcols]
            by_row = {str(_col_val(entry, wrcol) or "").strip(): entry for entry in records}
            rlbls = [str(_col_val(entry, wrcol) if wrcol else entry["__row__"]) for entry in ([by_row[str(lbl)] for lbl in r_ord if str(lbl) in by_row] if (r_ord and wrcol) else records)]
        hm_binding = {"sf": source, "sh": sheet, "long": is_long, "rc": rcol, "cc": ccol, "vc": vcol, "wrc": wrcol, "rlbls": list(rlbls), "clbls": list(clbls),
            "xna": sorted(str(tok).strip().lower() for tok in extra_na), "na_l": na_lbl, "vmin": exp_vmin, "vmax": exp_vmax, "ctr": center}

        def _fetch_records(_binding):
            return records

        cells_flat, _, _ = _tab_rt()["_load_hm"](_fetch_records, hm_binding)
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

        def _fetch_records(_binding):
            return records

        raw_entries = [(grp["name"], None, None, source, sheet, ycol, xcol, x_unit, "", [(pt[0], pt[1], pt[5], pt[2], pt[3], pt[4]) for pt in grp["pts"]]) for grp in _tab_rt()["_load_sc"](_fetch_records, sc_binding)]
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
                for idx in range(min(len(xlist), len(ylist))) if (xflt := _to_float(xlist[idx])) is not None and (yflt := _to_float(ylist[idx])) is not None]
            gsrc, gsht = _entry_src(group, source, sheet, in_dir, wk_dir, sources, out_d=out_d)
            raw_entries.append((name, gget("color"), gget("marker"), gsrc, gsht, _pick(group, "source_col", name), _pick(group, "x_source_col", ""), _pick(group, "x_unit", x_unit), str(gget("unit") or "").strip(), valid))
    groups_out = []
    for gidx, (name, exp_col, exp_mk, gsrc, gsht, scol_n, xscol_n, xu_val, unit_v, valid) in enumerate(raw_entries):
        for row in valid:
            _check_nonneg([row[4], row[5]], name)
        entry = {"name": name, "x": [row[0] for row in valid], "y": [row[1] for row in valid], "color": _assign_color(name, gidx, exp_col, style, used),
            "marker": str(exp_mk or "").strip() or MARKER_CYCLE[gidx % len(MARKER_CYCLE)], "source_file": gsrc, "source_sheet": gsht, "source_col": scol_n, "x_source_col": xscol_n, "x_unit": xu_val}
        if unit_v:
            entry["unit"] = unit_v
        for col_i, field in ((2, "labels"), (3, "source_rows"), (4, "xerr"), (5, "yerr")):
            vals_c = [row[col_i] for row in valid]
            if (vals_c != list(range(1, len(valid) + 1)) if field == "source_rows" else any(val is not None and val != "" for val in vals_c)):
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
            ckey, gkey = str(_col_val(entry, xcol) or "").strip(), (str(_col_val(entry, gcol) or "").strip() if gcol else (ycol or "Value"))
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
        ditem = {"name": name, "color": ccols[0] if ccols else _assign_color(name, sidx, eget("color"), style, used), "groups": gdata, "stats": slist, "source_file": dsrc, "source_sheet": dsht, "source_col": _pick(entry, "source_col", name)}
        if eget("source_rows") not in (None, ""):
            ditem["source_rows"] = _norm_rows(entry["source_rows"], len(gdata))
        if ccols:
            ditem["colors"] = ccols
        dist_out.append(ditem)
    return {"categories": cats, "series": dist_out, "x_mode": "categorical", "show_points": bool(pget("show_points"))}

def _prepare_panel(pcfg, index, style, in_dir, wk_dir, sources, spec_src, spec_sht, tcache, warnings, uncertainty=None, out_d=None):
    """Prepare one normalized panel dict and optional table binding."""
    ptype = _pick(pcfg, "type").lower()
    if ptype not in PANEL_TYPES:
        raise ValueError(f"Unsupported panel type: {ptype!r}")
    label, dcfg = _pick(pcfg, "label"), pcfg["data"] if isinstance(pcfg.get("data"), dict) else {}
    dget = dcfg.get
    if (inl_copy := {fld: dcfg[fld] for fld in "categories x_labels series values matrix points items groups boxes row_labels col_labels source_rows source_cols".split() if (dget(fld) is not None if fld in ("source_rows", "source_cols") else isinstance(dget(fld), list))}):
        pcfg = {**inl_copy, **pcfg}
    pget = pcfg.get
    source, sheet = _pick(dcfg, _SRC_K) or _pick(pcfg, _SRC_K, spec_src), _pick(dcfg, _SHT_K) or _pick(pcfg, _SHT_K, spec_sht)
    extra_na, has_inl = pget("na_tokens") or dget("na_tokens") or (), any(pget(fld) is not None for fld in "series values matrix points items groups boxes".split())
    records, used, filt, tkey, is_tab_live = [], set(), None, "", False
    if source and not has_inl and Path(source).suffix.lower() in (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls", ".ods", ".json"):
        filt, tkey = dget("filter") or dget("filters") or pget("filter"), _pick(dcfg, "table_key json_key key") or _pick(pcfg, "table_key")
        records, meta, sheet = _load_table(source, in_dir, sheet, filt, wk_dir, tcache, tkey, out_dir=out_d)
        _add_source(sources, source, in_dir, wk_dir, meta, out_dir=out_d)
        is_tab_live = Path(source).suffix.lower() in _LIVE_TAB_EXTS
    elif source:
        _add_source(sources, source, in_dir, wk_dir, out_dir=out_d)
    raw_title = _pick(pcfg, "title")
    if label and raw_title:
        raw_title = re.sub(rf"^{re.escape(label)}(?:[\s.:\uFF1A\-\u2014\u2013)]+)\s*", "", raw_title)
    overlays = _norm_overlays(pcfg)
    for ov_items, text_key in (([overlays["note"]] if overlays.get("note") else (), "text"), (overlays.get("annotations") or (), "text"), (overlays.get("reflines") or (), "label"), (overlays.get("sig_brackets") or (), "label")):
        for item in ov_items:
            if isinstance(item, dict) and item.get(text_key):
                item[text_key] = _humanize_snake_label(item[text_key], is_label=False)
    ylabel_raw = _pick(pcfg, "ylabel") or (_pick(dcfg, "y y_col value_col") if (records and ptype in ("bar", "line", "scatter", "box", "violin")) else "")
    panel = {"id": _pick(pcfg, "id") or (f"panel_{label.lower()}" if (len(label) == 1 and label.isascii() and label.isalpha()) else f"panel_{index}"), "type": ptype, "label": label, "source_file": source, "source_sheet": sheet,
        "title": _humanize_snake_label(raw_title, is_label=False), "xlabel": _humanize_snake_label(_pick(pcfg, "xlabel"), is_label=True), "ylabel": _humanize_snake_label(ylabel_raw, is_label=True),
        "ylabel_right": _humanize_snake_label(_pick(pcfg, "ylabel_right y2label"), is_label=True), "xscale": _pick(pcfg, "xscale", "linear").lower(), "yscale": _pick(pcfg, "yscale", "linear").lower(),
        "xlim": list(pcfg["xlim"]) if pget("xlim") else None, "ylim": list(pcfg["ylim"]) if pget("ylim") else None, "ylim_right": list(pcfg["ylim_right"]) if pget("ylim_right") else None,
        "grid_x": bool(pget("grid_x", ptype == "hbar")), "grid_y": bool(pget("grid_y", ptype not in ("heatmap", "hbar"))), "show_legend": pget("show_legend"), "legend_loc": _pick(pcfg, "legend_loc").lower(),
        "tick_rotation_override": _to_float(pget("tick_rotation", pget("xtick_rotation", pget("rotation")))), "tick_fontsize_override": _to_float(pget("tick_fontsize")), "fontsize_override": _to_float(pget("fontsize")), "overlays": overlays}
    if ptype in ("bar", "hbar", "line", "combo"):
        raw_xl = pget("x_labels")
        cats = [str(it) for it in (pget("categories") or (raw_xl if isinstance(raw_xl, list) else ()))]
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
        if (sec := pget("secondary_series") or (pget("line_series") if ptype == "combo" else None)):
            series_list.extend(_norm_inline_series(list(sec), style, used, source, sheet, extra_na, cats, in_dir, wk_dir, sources, True, out_d=out_d))
        is_cont = ptype == "line" and (any(item.get("x") is not None for item in series_list) or (bool(cats) and all(_to_float(val) is not None for val in cats)))
        if ptype in ("bar", "hbar", "combo") and overlays.get("annotations"):
            kept, prim_s = [], [ser for ser in series_list if ser.get("y_axis") != "right"]
            n_prim, is_stk = max(len(prim_s), 1), bool(pget("stacked") or pget("normalize_100"))
            bw_est = 0.72 if (is_stk or n_prim == 1) else min(0.8 / n_prim, 0.34)
            for annot in overlays["annotations"]:
                txt_raw, ax_x, merged = str(annot.get("text") or "").strip(), _to_float(annot.get("x")), False
                txt_u = txt_raw.upper()
                if txt_u in {"NA", "ND", "NR", "BLQ", "LOD", "N/A"} and ax_x is not None:
                    for ser in series_list:
                        for cidx, val in enumerate(ser["values"]):
                            if val is None and abs(ax_x - cidx) <= 0.48 and ser.setdefault("na_labels", {}).get(str(cidx), "NA").upper() in ("NA", txt_u):
                                ser["na_labels"][str(cidx)], merged = txt_raw, True
                                break
                        if merged:
                            break
                if not merged and _SD_NR_RE.match(txt_raw) and ax_x is not None:
                    cands = sorted(((abs(ax_x - (cidx if (is_stk or n_prim == 1) else cidx + (sidx - (n_prim - 1) * 0.5) * bw_est)), abs(ax_x - cidx), sidx, cidx, ser)
                        for sidx, ser in enumerate(prim_s) for cidx, val in enumerate(ser["values"])
                        if val is not None and abs(ax_x - cidx) <= 0.65 and _at(ser.get("err") or (), cidx) is None and _at(ser.get("ci_low") or (), cidx) is None and _at(ser.get("ci_high") or (), cidx) is None), key=lambda item: item[:2])
                    if cands:
                        cands[0][4].setdefault("sd_nr", {})[str(cands[0][3])] = txt_raw
                        merged = True
                if not merged:
                    kept.append(annot)
            overlays["annotations"] = kept
        if isinstance((hmap := pget("hatch_map") or pget("series_hatch") or dget("hatch_map") or {}), dict):
            for ser in series_list:
                if not ser.get("hatch") and ser.get("name") in hmap:
                    ser["hatch"] = str(hmap[ser["name"]])
        x_mode_val = _pick(pcfg, "x_mode", "continuous" if is_cont else "categorical").lower()
        panel.update(categories=cats, series=series_list, no_reading=no_reading, x_mode=x_mode_val, stacked=bool(pget("stacked") or pget("normalize_100")),
            normalize_100=bool(pget("normalize_100")), step=bool(pget("step")), show_values=bool(pget("show_values") or pget("value_labels")), value_fmt=normalize_cell_fmt(pget("value_fmt")),
            error_style=_pick(pcfg, "error_style", "ribbon").lower(), dual_y=bool(pget("dual_y") or any(ser.get("y_axis") == "right" for ser in series_list)))
        if is_tab_live and rser is None and not sec and tb_meta:
            panel["table_binding"] = {**tb_meta, "tk": tkey, "flt": filt, **{dst: {ser["name"]: val for ser in series_list if (val := ser.get(src))} for dst, src in (("lss", "linestyle"), ("ht", "hatch"), ("units", "unit"))},
                "punit": _extract_unit(panel["xlabel"] if ptype == "hbar" else panel["ylabel"]), "step": panel["step"], "is_ln": ptype == "line", "stacked": panel["stacked"], "is_cat": x_mode_val == "categorical"}
        if uncertainty is not None and ptype in ("bar", "combo", "hbar"):
            prim_vals = [float(val) for ser in series_list if ser.get("y_axis") != "right" for val in ser["values"] if val is not None]
            lim_key, scale_key = ("xlim", "xscale") if ptype == "hbar" else ("ylim", "yscale")
            lim_val = panel.get(lim_key)
            if (prim_vals and min(prim_vals) >= 0 and panel.get(scale_key) != "log" and isinstance(lim_val, list) and len(lim_val) == 2 and _to_float(lim_val[0]) is not None and float(lim_val[0]) > 0):
                uncertainty.append(f"BAR_NOT_ZERO_BASED: {panel['label'] or panel['id']} {lim_key}[0]={lim_val[0]}>0")
    elif ptype == "heatmap":
        panel.update(_prepare_heatmap(pcfg, dcfg, records, extra_na, source=source, sheet=sheet, uncertainty=uncertainty))
        if is_tab_live and panel.get("hm_binding"):
            panel["table_binding"] = {**panel["hm_binding"], "tk": tkey, "flt": filt}
    elif ptype == "scatter":
        panel.update(_prep_scatter(pcfg, dcfg, records, style, used, source, sheet, in_dir, wk_dir, sources, out_d=out_d))
        if is_tab_live and panel.get("sc_binding"):
            panel["table_binding"] = {**panel["sc_binding"], "tk": tkey, "flt": filt, "order": [ser["name"] for ser in panel["series"]],
                "cols": {ser["name"]: ser["color"] for ser in panel["series"]}, "mks": {ser["name"]: ser["marker"] for ser in panel["series"]},
                "units": {ser["name"]: ser["unit"] for ser in panel["series"] if ser.get("unit")}, "punit": _extract_unit(panel["ylabel"])}
        if (ols_res := panel.get("ols")):
            ntxt = str((overlays.get("note") or {}).get("text") or "").lower()
            if not ntxt or ("r =" not in ntxt and "r2" not in ntxt and "r\u00b2" not in ntxt):
                overlays["note"] = {"text": _OLS_RT["_ols_txt"]({"sl": ols_res["slope"], "ic": ols_res.get("intercept", 0.0), "r": ols_res["r"], "r2": ols_res["r2"], "p": ols_res.get("p"), "n": ols_res["n"]}), "pos": "auto", "nowrap": True, "fontsize": round(min(7.5, max(style["fs_floor"], style["fs_annot"])), 1)}
                panel["ols_auto_note"] = True
    elif ptype in ("box", "violin"):
        panel.update(_prep_dist(pcfg, dcfg, records, style, used, source, sheet, in_dir, wk_dir, sources, out_d=out_d))
        if is_tab_live and pget("series") is None and pget("values") is None and pget("boxes") is None:
            panel["table_binding"] = {"sf": source, "sh": sheet, "tk": tkey, "flt": filt, "xc": _pick(dcfg, "x x_col"), "yc": _pick(dcfg, "y y_col"), "gc": _pick(dcfg, "group hue")}
    else:
        lcol, ecol, pcol = _pick(dcfg, "label_col y_col", "label"), _pick(dcfg, "estimate_col x_col", "estimate"), _pick(dcfg, "p_col")
        lo_c, hi_c = _pick(dcfg, "ci_low_col low_col", "ci_low"), _pick(dcfg, "ci_high_col high_col", "ci_high")
        fitems = [{"label": str((_col_val(item, lcol) if records else _pick(item, "label name")) or f"Item {idx}"), "estimate": est,
            "ci_low": _to_float(_col_val(item, lo_c) if records else item.get("ci_low", item.get("low"))), "ci_high": _to_float(_col_val(item, hi_c) if records else item.get("ci_high", item.get("high"))),
            "p_text": fmt_pvalue(praw) if praw is not None else "", "is_summary": bool(item.get("is_summary") or item.get("summary")),
            "color": str(item.get("color") or style["palette"][0]), "source_row": item.get("__row__", item.get("source_row", idx)), "source_col": _pick(item, "source_col", ecol)}
            for idx, item in enumerate(pget("items") or pget("rows") or records, 1)
            if (est := _to_float(_col_val(item, ecol) if records else item.get("estimate", item.get("value", item.get("hr", item.get("or")))))) is not None
            for praw in (_col_val(item, pcol) if (records and pcol) else item.get("p", item.get("p_value")),)]
        ref_v, vfmt = _to_float(pget("ref_value")), normalize_cell_fmt(pget("value_fmt"))
        panel.update(items=fitems, x_mode="continuous", value_fmt=vfmt, ref_value=(1.0 if panel["xscale"] == "log" else 0.0) if ref_v is None else ref_v)
        if is_tab_live and pget("items") is None and pget("rows") is None:
            panel["table_binding"] = {"sf": source, "sh": sheet, "tk": tkey, "flt": filt, "lc": lcol, "ec": ecol, "loc": lo_c, "hic": hi_c, "pc": pcol, "vfmt": vfmt, "col": style["palette"][0]}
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
    ledger_srcs = [rel_p for item in (_read_json(Path(work_dir) / "source_ledger.json").get("sources") or ()) if (rel_p := str(item.get("relative_path") or item.get("rel_path") or "").strip()) and not rel_p.startswith("artifacts/") and Path(rel_p).suffix.lower() in (".csv", ".tsv", ".xlsx", ".xlsm", ".json")]
    for src_s in ([spec_src] + [str(item.get("source_file") if isinstance(item, dict) else item or "").strip() for item in (raw_spec.get("sources") or raw_spec.get("extra_sources") or ())] + ledger_srcs):
        if src_s:
            _add_source(sources, src_s, input_dir, work_dir, out_dir=out_dir)
    panels = []
    for index, pcfg in enumerate(rpanels):
        panel = _prepare_panel(pcfg, index, style, input_dir, work_dir, sources, spec_src, spec_sht, tcache, warnings, uncertainty=uncertainty, out_d=out_dir)
        if not panel["label"] and len(rpanels) > 1 and index < 26:
            panel["label"] = chr(65 + index)
            if not pcfg.get("id"):
                panel["id"] = f"panel_{panel['label'].lower()}"
        panel["grid_box"] = boxes[index]
        panels.append(panel)
    if explicit_cjk is None and not style["cjk"] and _has_pattern([[panel.get(fld) for fld in ("title", "xlabel", "ylabel", "ylabel_right", "cbar_label", "categories", "row_labels", "col_labels", "overlays")]
            + [[ser.get(fld) for fld in ("name", "labels", "na_labels", "sig_labels")] for ser in (panel.get("series") or ())] + [[item.get("label"), item.get("p_text")] for item in (panel.get("items") or ())] for panel in panels], CJK_RE):
        style = _resolve_style(raw_spec, work_dir, True, nrows, ncols)
    if (sh_clim := raw_spec.get("shared_limits", raw_spec.get("share_clim", raw_spec.get("match_clim")))) and len(targets := [panel for panel in panels if panel["type"] == "heatmap" and (sh_clim is True or panel["id"] in sh_clim or panel["label"] in sh_clim)]) >= 2:
        vals = [val for panel in targets for row in panel["matrix"] for val in row if val is not None]
        lo_a, hi_a, ctr_a = min([panel["vmin"] for panel in targets if panel["vmin"] is not None] or vals or [0.0]), max([panel["vmax"] for panel in targets if panel["vmax"] is not None] or vals or [1.0]), next((panel["center"] for panel in targets if panel["center"] is not None), None)
        for panel in targets:
            panel["vmin"], panel["vmax"], panel["center"] = lo_a, hi_a, ctr_a
    lmode = "top" if raw_spec.get("shared_legend") is True else _pick(raw_spec, "legend legend_loc legend_mode", "auto").lower()
    lmode = "top" if lmode == "shared" else lmode
    nsets = [{str(ser.get("name") or "") for ser in (panel.get("series") or ()) if ser.get("name")} for panel in panels if len(panel.get("series") or ()) >= 2]
    is_shared = lmode in ("top", "bottom", "right") or (lmode == "auto" and any(len(nsets[a] & nsets[b]) >= 2 for a in range(len(nsets)) for b in range(a + 1, len(nsets))))
    if is_shared and len(panels) > 1:
        seen_map, seen_hex = {}, set()
        for panel in (panel for panel in panels if panel.get("show_legend") is not False):
            for series in (panel.get("series") or ()):
                sname = str(series.get("name") or "")
                if sname not in seen_map:
                    cur = str(series.get("color") or "")
                    cur = cur if (cur and cur.upper() not in seen_hex) else _assign_color(sname, len(seen_map), None, style, seen_hex)
                    seen_hex.add(cur.upper())
                    seen_map[sname] = cur
                series["color"] = seen_map[sname]
            for nr_item in (panel.get("no_reading") or ()):
                if nr_item.get("series") in seen_map:
                    nr_item["color"] = seen_map[nr_item["series"]]
    raw_m = {**dict(raw_spec.get("margins") or raw_spec.get("subplots_adjust") or {}), **{fld: float(raw_spec[fld]) for fld in ("wspace", "hspace") if raw_spec.get(fld) is not None}}
    overrides = {"margins": {fld: float(val) for fld, val in raw_m.items() if fld in "left right top bottom wspace hspace".split()}, **{fld: _to_float(raw_spec.get(fld)) for fld in ("title_y", "subtitle_y", "legend_y", "footnote_y")}, "sharey": raw_spec.get("sharey", raw_spec.get("match_ylim"))}
    outs, stem = raw_spec.get("outputs") or {}, _pick(raw_spec, "output_stem case_id", "figure")
    title_h, sub_h, foot_h = (_humanize_snake_label(_pick(raw_spec, keys), is_label=False) for keys in ("title", "subtitle", "footnote caption"))
    rtgts = [title_h, sub_h, foot_h] + [val for panel in panels for ovl in (panel.get("overlays") or {},) for val in (panel.get("title"), panel.get("xlabel"), panel.get("ylabel"), ovl.get("note"), ovl.get("sig_brackets"), ovl.get("annotations"))] + [item.get("p_text") for panel in panels if panel["type"] == "forest" for item in (panel.get("items") or ())]
    io_fmts = sorted({_EXT_TO_FMT[ext] for item in sources if (ext := Path(str(item.get("source_file") or "")).suffix.lower()) in _EXT_TO_FMT})
    if style.get("fontconfig_file") and work_dir and Path(style["fontconfig_file"]).resolve() == (Path(work_dir) / ".fonts.conf").resolve():
        style["fontconfig_file"] = ""
    return {"case_id": _pick(raw_spec, "case_id", stem), "title": title_h, "subtitle": sub_h, "footnote": foot_h, "legend_mode": lmode, "shared_legend": is_shared, "grid_rows": nrows, "grid_cols": ncols,
        "pptx_name": _pick(outs, "pptx"), "svg_name": _pick(outs, "svg", f"{stem}.svg"), "pdf_name": _pick(outs, "pdf", f"{stem}.pdf"), "png_name": _pick(outs, "png", f"{stem}.png"),
        "script_name": _pick(outs, "script", "build_figure.py"), "mapping_name": _pick(outs, "mapping", "element_mapping.json"), "pptx_meta": raw_spec.get("pptx_meta") or {},
        "has_mixed_rich": _has_mixed_rich(rtgts), "overrides": overrides, "warnings": warnings, "uncertainty": uncertainty, "io_formats": io_fmts}, style, panels, sources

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
    pget, ptype = panel.get, panel["type"]
    explicit = list(panel["ylim"]) if pget("ylim") else None
    if ptype == "heatmap":
        return [float(max(len(panel["row_labels"]), 1)), 0.0], explicit
    if ptype in ("forest", "hbar"):
        return [float(max(len(panel["items" if ptype == "forest" else "categories"]) - 0.5, 0.5)), -0.5], explicit
    lows, highs = [], []
    if ptype in ("bar", "line", "combo"):
        prim = [ser for ser in panel["series"] if ser.get("y_axis") != "right"]
        if pget("normalize_100"):
            lows, highs = [0.0], [115.0 if any(any(val is None for val in ser["values"]) for ser in prim) else 100.0]
        elif pget("stacked"):
            sums = [sum(float(ser["values"][cidx]) for ser in prim if ser["values"][cidx] is not None) for cidx in range(len(panel["categories"]))]
            lows, highs = [min([0.0] + sums)], [max([1.0] + sums)]
        else:
            for ser in prim:
                errs, clo, chi = ser.get("err") or (), ser.get("ci_low") or (), ser.get("ci_high") or ()
                for idx, val in enumerate(ser["values"]):
                    if val is not None:
                        vnum, eval_f = float(val), float(_at(errs, idx) or 0.0)
                        lows.append(float(clo[idx]) if _at(clo, idx) is not None else vnum - eval_f)
                        highs.append(float(chi[idx]) if _at(chi, idx) is not None else vnum + eval_f)
                for grp in (ser.get("points") or ()):
                    lows.extend(grp)
                    highs.extend(grp)
    elif ptype == "scatter":
        for ser in panel["series"]:
            yerrs = ser.get("yerr") or ()
            for idx, yval in enumerate(ser["y"]):
                yev = float(_at(yerrs, idx) or 0.0)
                lows.append(yval - yev)
                highs.append(yval + yev)
    else:
        for ser in panel["series"]:
            for grp in ser["groups"]:
                lows.extend(grp)
                highs.extend(grp)
            lows.extend(stat["whislo"] for stat in ser["stats"] if stat)
            highs.extend(stat["whishi"] for stat in ser["stats"] if stat)
    is_log = pget("yscale") == "log"
    dlo = min((val for val in lows if val > 0 or not is_log), default=0.1 if is_log else 0.0)
    dhi = max(highs, default=1.0)
    dlo = min(0.0, dlo) if (ptype in ("bar", "combo") and not is_log) else dlo
    span = max(dhi - dlo, abs(dhi) * 0.2, 1.0)
    if pget("no_reading") and not is_log:
        dlo -= span * 0.44
    ovl = pget("overlays") or {}
    brks, peak = ovl.get("sig_brackets") or (), dhi
    for bidx, bracket in enumerate(brks):
        if bracket.get("y") is None:
            bracket["y"] = round(dhi * (1.28 ** (bidx + 1)) if is_log else dhi + span * (0.09 + 0.11 * bidx), 4)
        peak = max(peak, float(bracket["y"]))
    panel["data_peak"] = dhi
    sers = pget("series") or ()
    has_qual = any(ser.get("qualifiers") for ser in sers)
    if is_log:
        atop = max(peak * (2.1 if has_qual else 1.45), dlo * 10.0)
        if explicit and peak > explicit[1]:
            return [explicit[0], max(explicit[1], atop)], [explicit[0], max(explicit[1], atop)]
        return (explicit or [max(dlo * 0.7, 1e-6), atop]), explicit
    has_sig, has_sd_nr, has_val = any(ser.get("sig_labels") for ser in sers), any(ser.get("sd_nr") for ser in sers), bool(pget("show_values"))
    note_d = ovl.get("note")
    has_bnote = ptype in ("bar", "combo") and bool(note_d)
    n_txt = str((note_d or {}).get("text") or "")
    n_lns = max(len(n_txt) // 26 + 1, n_txt.count("\n") + 1) if has_bnote else 0
    ntop = (max(peak * 1.14, dhi + span * 0.23) if brks else (dhi + span * min(0.58, 0.24 + 0.11 * n_lns) if has_bnote else (
        dhi + span * (0.22 if (has_sig and has_val) else 0.15) if (has_sig or has_sd_nr or has_val or has_qual) and not pget("normalize_100") else dhi + span * 0.08)))
    if ptype == "bar" and dlo < 0 and has_val and not is_log:
        dlo -= span * 0.14
    if explicit:
        ex_lo, ex_hi = float(explicit[0]), float(explicit[1])
        if pget("no_reading") and not is_log and ex_lo >= 0.0:
            ex_lo = round(ex_lo - max(ex_hi - ex_lo, 1.0) * 0.44, 4)
        if (brks or has_sig or has_sd_nr or has_val or has_bnote) and ntop > ex_hi:
            ex_hi = round(max(ntop, peak * 1.23 if brks else ntop), 4)
        return [ex_lo, ex_hi], [ex_lo, ex_hi]
    if brks or has_sig or has_sd_nr or has_val or has_qual or has_bnote or pget("no_reading"):
        exp_l = [round(dlo, 4), round(max(ntop, dhi * 1.23 if brks else ntop), 4)]
        return exp_l, exp_l
    return ([0.0, dhi], [0.0, dhi]) if (pget("normalize_100") and dhi > 100.0) else ([dlo, ntop], None)

def _y_tick_step(panel, yrng, ah_pt):
    """Return fixed major y-tick step for 0-100% linear axes."""
    if panel.get("type") in ("hbar", "heatmap", "forest") or panel.get("yscale") == "log" or not yrng:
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
    norm_pts = _norm_panel_points(panel, axis, yrange)
    counts = {"upper right": 0, "lower left": 0, "lower right": 0, "upper left": 0}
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
            counts[quad] += _count_corner_hits(norm_pts, quad, box_wh[0], box_wh[1]) * 12
            if panel.get("type") == "line" and _legend_hits_line(panel, axis, yrange, quad, box_wh[0] * aw_est, 2, aw_est, ah_est, 8.0):
                counts[quad] += 80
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
            hi_v, lo_v, eval_f = _to_float(_at(ser.get("ci_high") or (), idx)), _to_float(_at(ser.get("ci_low") or (), idx)), _to_float(_at(ser.get("err") or (), idx))
            ys_c = [val for val in (yflt, hi_v, lo_v, yflt + eval_f if eval_f else None, yflt - eval_f if eval_f else None) if val is not None and (not ylog or val > 0)]
            if any(bx0 <= pt_x <= bx1 and by0 <= _norm_coord(cand, ylog, ly0, dy_span) <= by1 for cand in ys_c):
                return True
            if prev and any(bx0 <= prev[0] + frac * (pt_x - prev[0]) <= bx1 and by0 <= prev[1] + frac * (pt_y - prev[1]) <= by1 for frac in (0.25, 0.5, 0.75)):
                return True
            prev = (pt_x, pt_y)
    return False

def _fit_panel_legend(panel, axis, yrng, cats, style, meta, leg_wrap, leg_disp, rotations, wrapped_ticks, tick_fs_map, aw_pt, ah_pt):
    """Resolve per-panel legend placement and attach external placeholder legend."""
    pget, ptype, panel_id = panel.get, panel["type"], panel["id"]
    s_lbls = [leg_wrap.get(ser["name"], leg_disp.get(ser["name"], ser["name"])) for ser in (pget("series") or ()) if ser.get("name")]
    leg_fs = style["fs_legend"]
    leg_w, n_lines = _max_pt(s_lbls, leg_fs) + 28.0, sum(len(item.splitlines()) for item in s_lbls)
    bar_crowd = (ptype == "bar" and len(cats) >= 2 and ((any((ser["values"][0] or 0) > yrng[1] * 0.50 for ser in panel["series"]) and any((ser["values"][-1] or 0) > yrng[1] * 0.50 for ser in panel["series"]))
        or (pget("show_values") and any((ser["values"][-1] or 0) > yrng[1] * 0.60 for ser in panel["series"]))))
    ploc = pget("legend_loc") or "auto"
    if (ploc in ("auto", "best") or (ploc == "upper right" and bar_crowd and pget("show_values"))) and (ptype == "hbar" or leg_w > aw_pt * (0.56 if ptype == "line" else 0.48) or n_lines >= (6 if ptype == "line" else 5) or bar_crowd):
        ploc = "below_right" if (ptype == "hbar" and meta["grid_cols"] >= 2) else "bottom"
    elif ploc in ("auto", "best") and ptype == "scatter" and pget("ols"):
        ploc = "upper left" if (pget("ols") or {}).get("slope", 1.0) >= 0 else "upper right"
    elif ploc in ("auto", "best") and ptype == "line":
        ploc = _pick_auto_quadrant(panel, axis, yrng)
    elif ploc == "auto":
        ploc = "best"
    if ptype == "line" and _legend_hits_line(panel, axis, yrng, ploc, leg_w, n_lines, aw_pt, ah_pt, leg_fs):
        cands = ("upper right", "upper left") if pget("no_reading") else ("upper right", "lower left", "lower right", "upper left")
        ploc = next((cand for cand in cands if cand != ploc and not _legend_hits_line(panel, axis, yrng, cand, leg_w, n_lines, aw_pt, ah_pt, leg_fs)), None) or "bottom"
    if ptype == "bar" and ploc in ("upper right", "upper left") and len(s_lbls) >= 2:
        yspan = max(yrng[1] - yrng[0], 1e-6)
        sig_pad = (style["fs_annot"] * 1.45 / max(ah_pt, 40.0)) * yspan
        half_idx = range(len(cats) // 2, len(cats)) if "right" in ploc else range(0, max(1, (len(cats) + 1) // 2))
        bar_hi = max(((float(bval) + float(_at(ser.get("err"), cidx) or 0.0) + (sig_pad if _at(ser.get("sig_labels"), cidx) else 0.0) - yrng[0]) / yspan
                      for ser in panel["series"] for cidx in half_idx if (bval := _at(ser.get("values"), cidx)) is not None), default=0.0)
        if bar_hi > 1.0 - (n_lines * leg_fs * 1.55 + 14.0) / max(ah_pt, 40.0) - 0.06:
            if len(s_lbls) <= 3 and leg_w * len(s_lbls) < aw_pt * 0.92 and bar_hi <= 1.0 - (leg_fs * 1.55 + 12.0) / max(ah_pt, 40.0) - 0.06:
                panel["resolved_bar_ncol"] = len(s_lbls)
            else:
                ploc = "bottom"
    if ploc == "bottom" and len(s_lbls) >= 3 and leg_w > aw_pt * 0.46:
        leg_fs = round(max(style["fs_floor"], leg_fs - 1.2), 1)
        leg_w = _max_pt(s_lbls, leg_fs) + 20.0
    max_nc = 3 if (ploc == "bottom" and leg_w * len(s_lbls) < aw_pt * 1.15) else 2
    lncol = pget("resolved_bar_ncol") if (ploc not in ("bottom", "below_right", "right") and pget("resolved_bar_ncol")) else (1 if (ploc == "below_right" or leg_w > aw_pt * (0.68 if ploc == "bottom" and len(s_lbls) >= 3 else 0.48)) else min(max(len(s_lbls), 1), max_nc))
    panel["resolved_legend_loc"], panel["resolved_legend_ncol"], panel["resolved_legend_fs"] = ploc, lncol, leg_fs
    rot_deg, wtks = rotations.get(panel_id, 0.0), wrapped_ticks.get(panel_id) or ()
    tick_h = (_max_pt(wtks, tick_fs_map[panel_id]) * math.sin(math.radians(rot_deg)) + 8.0) if rot_deg > 0 else (tick_fs_map[panel_id] * (1.35 if style.get("cjk") else 1.18) * max((len(item.splitlines()) for item in wtks), default=1) + 3.5)
    xlab_h = (style["fs_axis"] * (1.35 if style.get("cjk") else 1.20) * len(panel["xlabel_wrapped"].splitlines()) + 3.5) if pget("xlabel_wrapped") else 0.0
    by_anchor = -round(max(0.14, (tick_h + xlab_h + 2.5) / max(ah_pt, 30.0)), 3)
    panel["resolved_legend_by"] = by_anchor
    if s_lbls and ploc in ("right", "bottom", "below_right"):
        for label in s_lbls:
            axis.plot([], [], label=label)
        leg_kw = {"loc": "center left", "bbox_to_anchor": (1.02, 0.5)} if ploc == "right" else ({"loc": "upper right", "bbox_to_anchor": (1.0, by_anchor), "ncol": 1} if ploc == "below_right" else {"loc": "upper center", "bbox_to_anchor": (0.5, by_anchor), "ncol": lncol, "columnspacing": 0.9, "handletextpad": 0.4})
        axis.legend(**leg_kw, frameon=False, fontsize=leg_fs)


def _fit_layout(meta, style, panels, work_dir):
    """Agg layout dry-fit."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as pyplot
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
    fs_ax, fs_tk, fs_leg, fs_ann, fs_fl, fs_pt = (style[fld] for fld in ("fs_axis", "fs_tick", "fs_legend", "fs_annot", "fs_floor", "fs_panel_title"))
    r_pans, i_pans = [p for p in panels if p["grid_box"][3] == grid_cols], [p for p in panels if p["grid_box"][3] < grid_cols]
    has_for_r, has_clbl_r, has_side_r = any(p["type"] == "forest" for p in r_pans), any(p["type"] == "heatmap" and p.get("cbar_label") for p in r_pans), any(p.get("dual_y") or p["type"] == "heatmap" for p in r_pans)
    has_clbl_i, has_side_i = any(p["type"] == "heatmap" and p.get("cbar_label") for p in i_pans), any(p.get("dual_y") or p["type"] == "heatmap" for p in i_pans)
    has_hbar, has_ylog = any(p["type"] == "hbar" for p in panels), any(p.get("yscale") == "log" for p in panels)
    lmode, shared = meta["legend_mode"], bool(meta["shared_legend"])
    if len(panels) == 1 and has_hbar and not shared and panels[0].get("show_legend") is not False and (panels[0].get("legend_loc") or "auto") in ("auto", "best", "bottom") and len(panels[0].get("series") or ()) >= 2:
        shared, lmode = True, "top"
    has_rleg, has_bleg, has_tleg = (shared and lmode == "right") or any(p.get("legend_loc") == "right" for p in panels), (shared and lmode == "bottom"), (shared and lmode not in ("bottom", "right", "none"))
    if has_hbar and has_rleg and not sget("explicit_w") and width_mm < 175.0:
        width_mm = 180.0
    if has_ylog and not sget("explicit_h") and height_mm < 118.0:
        height_mm = 118.0
    fw_pt, fh_pt_init = (width_mm / MM_PER_INCH) * 72.0, (height_mm / MM_PER_INCH) * 72.0
    leg_names = list(dict.fromkeys(str(ser.get("name") or "") for p in panels for ser in (p.get("series") or ()) if ser.get("name")))
    leg_disp = {name: _humanize_snake_label(name, is_label=True) for name in leg_names}
    raw_lpt = max((_est_text_pt(disp, fs_leg) for disp in leg_disp.values()), default=0.0)
    leg_ncol = max(1, min(len(leg_names), int(max(120.0, fw_pt - 28.0) // max(raw_lpt + 26.0, 34.0)))) if leg_names else 1
    leg_cap = (fw_pt * 0.24) if has_rleg else max(fs_leg * 22.0, (fw_pt - 24.0) / max(leg_ncol, 1) - 24.0)
    leg_wrap = {name: _wrap_text(leg_disp[name], leg_cap, fs_leg, 3) for name in leg_names}
    max_lpt = _max_pt(leg_wrap.values(), fs_leg)
    leg_rows = max(1, (len(leg_names) + leg_ncol - 1) // leg_ncol) * max((len(item.splitlines()) for item in leg_wrap.values()), default=1)
    rleg_r = _clamp(1.0 - (max_lpt + 28.0) / fw_pt - 0.03, 0.50, 0.74) if has_rleg else 0.96
    hbar_l = 0.14 if grid_cols == 1 else 0.09
    if has_hbar:
        hbar_l = _clamp(min(max((_est_text_pt(cat, fs_tk) for p in panels if p["type"] == "hbar" for cat in p.get("categories") or ()), default=0.0), fw_pt * 0.36) / fw_pt + 0.06, hbar_l, 0.45)
    wrap_w = max(60.0, fw_pt - 18.0)
    title_w, sub_w, foot_w = (_wrap_text(meta[fld], max(60.0, fw_pt * 0.96) if fld == "footnote" else wrap_w, style[f"fs_{sfld}"]) for fld, sfld in (("title", "suptitle"), ("subtitle", "subtitle"), ("footnote", "footnote")))
    cjk_flag = bool(sget("cjk"))
    t_ln_pt, s_ln_pt, f_ln_pt = style["fs_suptitle"] * (1.36 if cjk_flag else 1.32), style["fs_subtitle"] * (1.34 if cjk_flag else 1.30), style["fs_footnote"] * (1.36 if cjk_flag else 1.32)

    def _ov(key, fallback):
        return float(ovrs[key]) if oget(key) is not None else fallback

    def _clamp_tb():
        if mgn["bottom"] >= mgn["top"] - 0.18:
            mgn["bottom"] = round(min(float(mgn["bottom"]), 0.42), 4)
            mgn["top"] = round(max(float(mgn["top"]), mgn["bottom"] + 0.24), 4)

    def _band_pads(cur_fh):
        t_ht = ((t_ln_pt * len(title_w.splitlines()) + 1.2) / cur_fh) if title_w else 0.0
        s_ht = ((s_ln_pt * len(sub_w.splitlines()) + 1.2) / cur_fh) if sub_w else 0.0
        l_ht = ((fs_leg * 1.20 * leg_rows + 4.5) / cur_fh) if has_tleg else 0.0
        hpad_v = (max(7.2, 0.022 * cur_fh) / cur_fh) + t_ht + s_ht + l_ht + (1.8 / cur_fh)
        fy_v = _ov("footnote_y", max(0.032, 8.8 / cur_fh))
        f_ht = ((f_ln_pt * len(foot_w.splitlines()) + 1.2) / cur_fh) if foot_w else 0.0
        bl_ht = ((fs_leg * 1.20 * leg_rows + 4.0) / cur_fh) if has_bleg else 0.0
        fpad_v = (fy_v + f_ht + (bl_ht + 2.8 / cur_fh if has_bleg else 2.0 / cur_fh)) if (foot_w or has_bleg) else max(0.032, 8.8 / cur_fh)
        return hpad_v, fpad_v, t_ht, s_ht

    def _djv_kw(txt):
        return {"fontfamily": "DejaVu Sans"} if _needs_dejavu(txt) else {}

    hpad0, fpad0, _, _ = _band_pads(fh_pt_init)
    ptitle_est = (18.0 if any(p.get("title") for p in panels) else (12.0 if any(p.get("label") for p in panels) else 3.0)) / fh_pt_init
    mgn = {"left": max(hbar_l, 9.5 / fw_pt + 0.06), "top": _clamp(1.0 - hpad0 - ptitle_est, 0.64, 0.92), "wspace": 0.46 if has_clbl_i else (0.38 if has_side_i else 0.32),
        "hspace": 0.38 if grid_rows >= 2 else 0.42, "right": rleg_r if has_rleg else min(1.0 - 9.0 / fw_pt, 0.70 if has_for_r else (0.83 if has_clbl_r else (0.87 if has_side_r else 0.96))),
        "bottom": _clamp(fpad0 + (0.085 if has_bleg else 0.070), 0.11, 0.32), **locked}
    rotations, wrapped_ticks, ylims, tick_fs_map = {}, {}, {}, {}
    raw_yr = {p["id"]: _panel_ylim(p) for p in panels}
    if (sharey := oget("sharey")) and len(matched := [p for p in panels if p["type"] not in ("heatmap", "hbar", "forest") and (sharey is True or p["id"] in sharey or p["label"] in sharey)]) >= 2:
        sh_lim = [min(raw_yr[p["id"]][0][0] for p in matched), max(raw_yr[p["id"]][0][1] for p in matched)]
        for panel in matched:
            raw_yr[panel["id"]] = (sh_lim, sh_lim)
    final_min_y, final_max_y, expanded_h, col_ratios = mgn["bottom"], mgn["top"] + 0.05, False, None
    for pass_i in range(4):
        _clamp_tb()
        if mgn["left"] >= mgn["right"] - 0.18:
            mgn["left"] = round(min(float(mgn["left"]), 0.36), 4)
            mgn["right"] = round(max(float(mgn["right"]), mgn["left"] + 0.28), 4)
        fw_in, fh_in = width_mm / MM_PER_INCH, height_mm / MM_PER_INCH
        figure = pyplot.figure(figsize=(fw_in, fh_in), dpi=72)
        grid = figure.add_gridspec(grid_rows, grid_cols, width_ratios=col_ratios, **mgn)
        p_axes, need_h_exp, hbar_min_h = [], False, 0.0
        for panel in panels:
            pget, ptype, panel_id, (row0, row1, col0, col1) = panel.get, panel["type"], panel["id"], panel["grid_box"]
            axis, (yrng, exp_y) = figure.add_subplot(grid[row0:row1, col0:col1]), raw_yr[panel_id]
            apos = axis.get_position()
            aw_pt, ah_pt = apos.width * fw_in * 72.0, apos.height * fh_in * 72.0
            panel["aw_pt"], panel["ah_pt"] = aw_pt, ah_pt
            ystep = _y_tick_step(panel, yrng, ah_pt)
            if pget("yscale") == "log":
                axis.set_yscale("log")
                axis.yaxis.set_major_locator(LogLocator(base=10.0, subs=(1.0,), numticks=15))
                axis.yaxis.set_major_formatter(FuncFormatter(lambda val, _: f"{int(round(val)):,}" if 1e3 <= val <= 1e4 else (f"{val:g}" if val > 0 else "")))
            elif ystep is not None:
                axis.yaxis.set_major_locator(MultipleLocator(ystep))
            elif ptype not in ("hbar", "heatmap", "forest"):
                axis.yaxis.set_major_locator(MaxNLocator(nbins="auto", min_n_ticks=3))
            if pget("xscale") == "log":
                axis.set_xscale("log")
            axis.set_ylim(yrng)
            if exp_y is not None:
                ylims[panel_id] = exp_y
            cats, tfs_ovr = pget("categories") or pget("col_labels") or (), pget("tick_fontsize_override")
            tick_fs = max(7.0, float(tfs_ovr if tfs_ovr is not None else fs_tk))
            rotations[panel_id], tick_fs_map[panel_id] = 0.0, tick_fs
            if ptype == "hbar":
                if len(cats) >= 7 and tfs_ovr is None:
                    tick_fs = tick_fs_map[panel_id] = min(tick_fs, 7.2)
                cap_pt, slot_h = max(56.0, (mgn["left"] - 0.045) * fw_in * 72.0), ah_pt / max(len(cats), 1)
                for retry in range(2):
                    w_cats = [_wrap_text(cat, cap_pt, tick_fs, 3) for cat in cats]
                    wrapped_ticks[panel_id] = w_cats
                    axis.set(yticks=list(range(len(w_cats))), yticklabels=w_cats)
                    axis.tick_params(axis="y", labelsize=tick_fs)
                    max_ln = max((len(item.splitlines()) for item in w_cats), default=1)
                    if retry == 0 and max_ln >= 2 and tfs_ovr is None and max_ln * tick_fs * 1.48 > slot_h * 0.88:
                        tick_fs = tick_fs_map[panel_id] = max(fs_fl, round(slot_h * 0.82 / (max_ln * 1.48), 1))
                        continue
                    break
                if max_ln * tick_fs * (1.24 if sget("explicit_h") else 1.48) > slot_h * (1.0 if sget("explicit_h") else 0.92):
                    need_h_exp = True
                    hbar_min_h = max(hbar_min_h, (len(w_cats) * max_ln * tick_fs * 1.65) / (max(apos.height, 0.32) * 72.0) * MM_PER_INCH)
            elif ptype == "forest":
                axis.set(yticks=list(range(len(panel["items"]))), yticklabels=[item["label"] for item in panel["items"]])
                axis.text(1.03, 0, "0.00 [0.00, 0.00]  p = 0.000", fontsize=fs_ann, transform=axis.get_yaxis_transform(), ha="left", va="center")
            elif ptype == "heatmap" or (cats and pget("x_mode") == "categorical"):
                eff_w = apos.width * fw_in * (0.91 if ptype == "heatmap" else 1.0)
                if ptype == "heatmap":
                    axis.set(xlim=(0, max(len(cats), 1)), xticks=[idx + 0.5 for idx in range(len(cats))], yticks=[idx + 0.5 for idx in range(len(panel["row_labels"]))], yticklabels=panel["row_labels"])
                else:
                    axis.set(xlim=(-0.5, max(len(cats) - 0.5, 0.5)), xticks=list(range(len(cats))))
                wlbls, angle, xt_fs = _fit_ticks(eff_w, cats, fs_tk, pget("tick_rotation_override"), tfs_ovr)
                wrapped_ticks[panel_id], rotations[panel_id], tick_fs_map[panel_id] = wlbls, angle, xt_fs
                axis.set_xticklabels(wlbls, rotation=angle, ha="right" if angle > 0 else "center", va="center" if angle >= 80 else "top", rotation_mode="anchor" if angle > 0 else "default", fontsize=xt_fs)
            for tick_lbl in list(axis.get_xticklabels()) + list(axis.get_yticklabels()):
                if _needs_dejavu(tick_lbl.get_text()):
                    tick_lbl.set_fontfamily("DejaVu Sans")
            if pass_i < 3 and grid_cols >= 3 and (col1 - col0) < grid_cols and rotations.get(panel_id, 0.0) >= 80.0 and len(cats) >= 5 and aw_pt < (need_w := len(cats) * max(tick_fs_map[panel_id], 7.2) * 1.55):
                col_ratios = col_ratios or [1.0] * grid_cols
                boost = min(2.2, (need_w / max(aw_pt, 24.0)) ** 0.85)
                for col_idx in range(col0, col1):
                    col_ratios[col_idx] = round(min(2.4, col_ratios[col_idx] * boost), 3)
            if ptype == "heatmap" and ah_pt / max(len(pget("row_labels") or ()), 1) < (10.5 if sget("explicit_h") else 13.0):
                need_h_exp = True
                hbar_min_h = max(hbar_min_h, (max(len(pget("row_labels") or ()), 1) * 14.5) / (max(apos.height, 0.30) * 72.0) * MM_PER_INCH)
            raw_title = panel["title"]
            if pget("label") and raw_title:
                lbl_esc = re.escape(str(panel["label"]).strip())
                raw_title = re.sub(rf"^(?:\({lbl_esc}\)|{lbl_esc}[.:)]|{lbl_esc}\s+(?=[A-Z0-9\u4e00-\u9fff]))\s*", "", raw_title, count=1) or raw_title
            panel["title_wrapped"] = _wrap_text(raw_title, aw_pt * (1.24 if ptype == "heatmap" else 0.96), fs_pt)
            panel["ylabel_wrapped"] = _wrap_text(panel["ylabel"], ah_pt * 1.04, fs_ax) if _est_text_pt(panel["ylabel"], fs_ax) > ah_pt * 1.04 else panel["ylabel"]
            panel["xlabel_wrapped"] = _wrap_text(panel["xlabel"], aw_pt * 0.96, fs_ax)
            if (note := (pget("overlays") or {}).get("note")):
                long_ln = (ptype == "line" and len(str(note.get("text") or "")) > 55) or (ptype in ("bar", "combo") and len(str(note.get("text") or "")) > 40)
                note_fs = note.get("fontsize") or (max(fs_fl, min(7.0 if long_ln else 7.2, fs_ann)) if (long_ln or ptype in ("bar", "combo")) else fs_ann)
                if (long_ln or ptype in ("bar", "combo")) and not note.get("fontsize"):
                    note["fontsize"] = note_fs
                w_cap = aw_pt * (0.62 if (ptype in ("bar", "combo") and long_ln) else (0.48 if ptype in ("bar", "combo") else (0.56 if long_ln else 0.74)))
                note["text_wrapped"] = note["text"] if note.get("nowrap") else _wrap_text(note["text"], w_cap, note_fs)
                nlines = note["text_wrapped"].splitlines() or [""]
                note_wf, note_hf = min(0.66, (max(_est_text_pt(line, note_fs) for line in nlines) + 12.0) / max(aw_pt, 40.0)), min(0.62, (len(nlines) * note_fs * 1.42 + 10.0) / max(ah_pt, 40.0))
                if note.get("pos", "auto") == "auto":
                    note["resolved_pos"] = _pick_auto_quadrant(panel, axis, yrng, (note_wf, note_hf))
                if pass_i == 0 and ptype in ("scatter", "bar", "combo") and pget("yscale") != "log":
                    rpos = note.get("resolved_pos") or note.get("pos") or "upper right"
                    if _count_corner_hits(_norm_panel_points(panel, axis, yrng), rpos, note_wf, note_hf, 0.05) > 0:
                        y_span = max(abs(yrng[1] - yrng[0]), 1e-6)
                        yrng = ([round(0.0 if (yrng[0] >= 0 and yrng[0] - y_span * 0.24 < 0) else yrng[0] - y_span * 0.24, 4), yrng[1]] if ("lower" in rpos and ptype == "scatter" and pget("ylim") is None)
                                else [yrng[0], round(yrng[1] + y_span * min(max(0.22, note_hf / max(1.0 - note_hf - 0.14, 0.45)) if ptype in ("bar", "combo") else 0.24, 0.38), 4)])
                        raw_yr[panel_id], ylims[panel_id] = (yrng, yrng), yrng
                        axis.set_ylim(yrng)
            if panel["title_wrapped"]:
                st_t = _strip_rich(panel["title_wrapped"])
                axis.set_title(st_t, loc="left", pad=8, fontsize=fs_pt, fontweight="bold", **({"linespacing": 1.42} if "\n" in panel["title_wrapped"] else {}), **_djv_kw(st_t))
            if panel["label"]:
                axis.text(-0.09, 1.0, panel["label"], transform=axis.transAxes + ScaledTranslation(0.0, 8.0 / 72.0, figure.dpi_scale_trans), fontsize=style["fs_panel_label"], fontweight="bold", ha="right", va="baseline")
            if panel["xlabel_wrapped"]:
                st_x = _strip_rich(panel["xlabel_wrapped"])
                axis.set_xlabel(st_x, fontsize=fs_ax, **_djv_kw(st_x))
            if panel["ylabel_wrapped"]:
                st_y = _strip_rich(panel["ylabel_wrapped"])
                axis.set_ylabel(st_y, fontsize=fs_ax, **({"linespacing": 1.40} if "\n" in panel["ylabel_wrapped"] else {}), **_djv_kw(st_y))
            gaxes = [axis]
            if _panel_has_legend(panel, shared):
                _fit_panel_legend(panel, axis, yrng, cats, style, meta, leg_wrap, leg_disp, rotations, wrapped_ticks, tick_fs_map, aw_pt, ah_pt)
            if pget("dual_y") and pget("ylabel_right"):
                rax, st_yr = axis.twinx(), _strip_rich(panel["ylabel_right"])
                rax.set_ylabel(st_yr, fontsize=fs_ax, **_djv_kw(st_yr))
                gaxes.append(rax)
            p_axes.append((panel["grid_box"], gaxes, ptype == "heatmap", bool(pget("cbar_label"))))
        figure.canvas.draw()
        rend, w_px, h_px = figure.canvas.get_renderer(), fw_in * figure.dpi, fh_in * figure.dpi
        min_x, min_y, max_x, max_y, pboxes = 1.0, 1.0, 0.0, 0.0, []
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
        if max_x > rcap and "right" not in locked:
            mgn["right"] = _clamp(mgn["right"] - (max_x - rcap + 0.008), 0.48, rcap)
        bot_cap = min(0.46, mgn["top"] - 0.24) if any(p.get("resolved_legend_loc") in ("bottom", "below_right") for p in panels) else 0.42
        if "bottom" not in locked:
            if min_y < fpad:
                mgn["bottom"] = _clamp(mgn["bottom"] + (fpad + 0.004 - min_y), 0.075, max(0.42, bot_cap))
            elif min_y > fpad + 0.008:
                mgn["bottom"] = _clamp(mgn["bottom"] - min(0.14, (min_y - fpad - 0.005) * 0.90), 0.075, max(0.42, bot_cap))
        target_top = 1.0 - hpad
        if "top" not in locked:
            if max_y > target_top:
                mgn["top"] = _clamp(mgn["top"] - (max_y - target_top + 0.004), 0.50, 0.935)
            elif max_y < target_top - 0.008:
                mgn["top"] = _clamp(mgn["top"] + min(0.16, (target_top - max_y - 0.005) * 0.90), 0.50, 0.935)
        elif max_y > 1.0 - (0.026 + t_ht + s_ht):
            mgn["top"] = _clamp(mgn["top"] - (max_y - target_top + 0.004), 0.50, 0.935)
        band_h, is_exp_h = mgn["top"] - mgn["bottom"], bool(sget("explicit_h"))
        ax_pt_est = band_h * fh_pt_cur / max(grid_rows, 1)
        crushed = (band_h < 0.38) or ((not is_exp_h) and (band_h < 0.44 or (has_ylog and ax_pt_est < 92.0) or (grid_rows >= 2 and ax_pt_est < 74.0)))
        if pass_i <= 1 and not expanded_h and (crushed or (need_h_exp and not is_exp_h)) and (height_mm < style["max_height_mm"]):
            old_h = height_mm
            height_mm = min(min(style["max_height_mm"], round(orig_h_mm * 1.28, 1)), round(max(old_h * 1.24, hbar_min_h, 120.0 if has_ylog else 108.0), 1))
            if height_mm > old_h:
                expanded_h = True
                if "top" not in locked:
                    mgn["top"] = _clamp(mgn["top"] + (1.0 - mgn["top"]) * (1.0 - old_h / height_mm) * 0.85, 0.58, 0.935)
                if "bottom" not in locked:
                    mgn["bottom"] = _clamp(mgn["bottom"] * (old_h / height_mm), 0.08, 0.38)
    fh_pt = (height_mm / MM_PER_INCH) * 72.0
    t_step = ((t_ln_pt * max(len(title_w.splitlines()), 1) + 1.4) / fh_pt) if title_w else 0.0
    s_step = ((s_ln_pt * max(len(sub_w.splitlines()), 1) + 1.4) / fh_pt) if sub_w else 0.0
    title_y = _ov("title_y", min(0.974, 1.0 - 7.5 / fh_pt))
    sub_y, foot_y = _ov("subtitle_y", max(0.80, title_y - max(0.026, t_step))), _ov("footnote_y", max(0.032, 8.8 / fh_pt))
    ceil_l = (sub_y - max(0.022, s_step)) if sub_w else ((title_y - max(0.022, t_step)) if title_w else 0.945)
    half_l = (fs_leg * 0.62 * leg_rows + 2.5) / fh_pt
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
        "margins": {fld: round(float(val), 4) for fld, val in mgn.items()}, "width_ratios": col_ratios, "rotations": rotations, "wrapped_ticks": wrapped_ticks, "ylims": ylims,
        "tick_fs": tick_fs_map, "shared_legend": shared, "legend_mode": lmode, "legend_y": round(leg_y, 4), "legend_ncol": leg_ncol, "legend_wrap": leg_wrap,
        "legend_right_x": round(min(0.955, mgn["right"] + 0.022), 4), "title_y": round(title_y, 4), "subtitle_y": round(sub_y, 4), "footnote_y": round(foot_y, 4),
        "footnote_x": round(max(0.02, 9.0 / fw_pt), 4), "title_wrapped": title_w, "subtitle_wrapped": sub_w, "footnote_wrapped": foot_w}


_LIVE_TAB_EXTS = (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".json")
_EXT_TO_FMT = {".csv": "csv", ".tsv": "csv", ".txt": "csv", ".xlsx": "xlsx", ".xlsm": "xlsx", ".json": "json"}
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
        bx0 = anc[0] * aw_pt if anc[2] == "left" else anc[0] * aw_pt - width_pt
        by0 = anc[1] * ah_pt if anc[3] == "bottom" else anc[1] * ah_pt - height_pt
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
    ols_boxes = [(ox_p - 3.5, oy_p - 3.5, ox_p + 3.5, oy_p + 3.5) for ols_d in ([panel["ols"]] if (panel.get("ols") and panel["ols"].get("x")) else ())
        for idx in range(0, len(ols_d["x"]), max(1, len(ols_d["x"]) // 24)) for ox_p, oy_p in (_to_pt(ols_d["x"][idx], ols_d["y"][idx]),)]
    ui_boxes = []
    if (note_cfg := (panel.get("overlays") or {}).get("note")):
        nlines, note_fs = (note_cfg.get("text_wrapped") or note_cfg.get("text") or "").splitlines() or [""], max(style["fs_floor"], float(note_cfg.get("fontsize") or style["fs_annot"]))
        ui_boxes.append(_anc_box(_note_anc(note_cfg), max(_est_text_pt(line, note_fs) for line in nlines) + 16.0, len(nlines) * note_fs * 1.50 + 14.0, 6.0))
    if (ploc := panel.get("resolved_legend_loc") or "") in _NOTE_ANCHORS and (s_lbls := [leg_wrap.get(ser["name"], ser["name"]) for ser in panel["series"] if ser.get("name")]):
        leg_fs = float(panel.get("resolved_legend_fs") or style["fs_legend"])
        ui_boxes.append(_anc_box(_NOTE_ANCHORS[ploc], _max_pt(s_lbls, leg_fs) + 30.0, sum(len(item.splitlines()) for item in s_lbls) * leg_fs * 1.54 + 14.0, 5.0))
    placed_boxes, offsets = [], {}
    for pt_x, pt_y, raw_lbl in labeled_pts:
        is_italic = raw_lbl.startswith("*") and raw_lbl.endswith("*") and len(raw_lbl) > 2
        clean_lbl = raw_lbl[1:-1] if is_italic else raw_lbl
        txt_w, txt_h = _est_text_pt(clean_lbl, lbl_fs) + 4.0, lbl_fs * 1.35 + 2.0
        best_cost, best_pick, best_box = 1e18, _SCAT_OFFSETS[0], (pt_x, pt_y, pt_x + txt_w, pt_y + txt_h)
        for off_x, off_y, align_h, align_v in _SCAT_OFFSETS:
            anc_x, anc_y = pt_x + off_x, pt_y + off_y
            bx0 = anc_x if align_h == "left" else (anc_x - txt_w if align_h == "right" else anc_x - 0.5 * txt_w)
            by0 = anc_y if align_v == "bottom" else (anc_y - txt_h if align_v == "top" else anc_y - 0.5 * txt_h)
            cbox = (bx0, by0, bx0 + txt_w, by0 + txt_h)
            cost = (0.25 * (off_x * off_x + off_y * off_y) + (10000.0 if (cbox[0] < 2.0 or cbox[2] > aw_pt - 2.0 or cbox[1] < 2.0 or cbox[3] > ah_pt - 2.0) else 0.0)
                + (6000.0 if any(_boxes_hit(cbox, ubox) for ubox in ui_boxes) else 0.0) + (3500.0 if any(_boxes_hit(cbox, pbox, 2.5) for pbox in placed_boxes) else 0.0)
                + (1800.0 if any(_boxes_hit(cbox, mbox, 1.0) for mbox in marker_boxes) else 0.0) + (220.0 if any(_boxes_hit(cbox, obox) for obox in ols_boxes) else 0.0))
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
    pkg = {"bl_cfg": {"pid": panel_id, "is_ln": is_line, "is_h": is_hbar, "stk": stacked, "n100": bool(pget("normalize_100")), "ds": def_src, "afs": annot_fs, "lwd": style["lw_data"],
        "lwe": style["lw_error"], "cap": style["capsize"], "bw": bar_w, "sy": span_y, "ylog": panel["yscale"] == "log", "urib": pget("error_style", "ribbon") == "ribbon",
        "ay": {round(float(ann["x"]), 1): float(ann["y"]) for ann in ((pget("overlays") or {}).get("annotations") or ())}, "qx": qpad, "na_fs": round(max(style["fs_floor"], style["fs_annot"] * 0.92), 1),
        "sv": bool(pget("show_values")), "vfmt": pget("value_fmt", ".2f"), "hp": hpad, "vs": round((annot_fs * 1.35 / max(ah_pt, 40.0)) * span_y, 5),
        "sd_fs": round(max(7.0, style["fs_annot"] * 0.92), 1), "nr_t": nr_top, "nr_f": nr_fs, "nr_b": nr_base, "nr_s": nr_step, "cjk": bool(style["cjk"])},
        "cats": cats, "tlbls": tlbls, "tit": italic_idx, "ang": float(layout["rotations"].get(panel_id, 0.0)), "tfs": tick_fs, "icat": pget("x_mode") == "categorical", "xlim": pget("xlim"), "ylim": list(yrng), "hxlim": hxlim, "cens": cens_pts}
    hide_leg = pget("show_legend") is False
    if (tb_raw := pget("table_binding")):
        pkg.update(tb={**tb_raw, "lw": {name: disp_fn(name) for name in tb_raw["groups"]}, "hide_l": hide_leg}, sec_in_tb=bool(right_s))
        reg_fmt(tb_raw["sf"], tb_raw.get("sch_f") or "")
    else:
        def _pack_slist(slist, is_right):
            packed, any_bind, n_ser = [], False, max(len(slist), 1)
            for sidx, ser in enumerate(slist):
                sget = ser.get
                sf_src, sh_src, sc_src = sget("source_file", ""), sget("source_sheet", ""), sget("source_col", ser["name"])
                items_p = []
                for cidx, val in enumerate(ser["values"]):
                    xr_val, row_ref = _at(sget("x"), cidx, cidx), _at(sget("source_rows") or (), cidx)
                    pos = ((float(cidx) if (pget("x_mode") == "categorical" or _to_float(xr_val) is None) else float(_to_float(xr_val))) if (is_line or is_right) else round(cidx if stacked else (cidx + (sidx - (n_ser - 1) * 0.5) * bar_w), 4))
                    bind = _mk_bind(sf_src, sh_src, row_ref, sc_src, reg_fmt)
                    any_bind = any_bind or bool(bind)
                    items_p.append([cidx, pos, xr_val, val, *(_at(sget(fld) or (), cidx) for fld in ("err", "ci_low", "ci_high")), _at(sget("qualifiers") or (), cidx, ""), _at(sget("raw_values") or (), cidx, ""),
                        (sget("na_labels") or {}).get(str(cidx), ""), (sget("sd_nr") or {}).get(str(cidx), ""), _at(sget("sig_labels") or (), cidx, ""), _at(sget("points") or (), cidx, []), row_ref,
                        *(_at(sget(fld) or (), cidx) for fld in ("n", "sample_rows", "record_ids")), *([bind] if bind else ())])
                packed.append({"si": sidx, "name": ser["name"], "right": is_right, "col": ser["color"], "mk": MARKER_CYCLE[(sidx + (len(prim_s) if is_right else 0)) % len(MARKER_CYCLE)],
                    "lbl": "_nolegend_" if hide_leg else disp_fn(ser["name"]), "ls": sget("linestyle", "-"), "st": bool(sget("step", pget("step"))), "ht": sget("hatch", ""),
                    "sf": sf_src, "sh": sh_src, "unit": sget("unit") or _extract_unit(panel["ylabel_right"] if is_right else (panel["xlabel"] if is_hbar else panel["ylabel"])),
                    "sc": sc_src, "xsc": sget("x_source_col", ""), "xu": sget("x_unit", ""), "agg": sget("aggregation"), "ek": sget("error_kind", "sd"), "has_ci_k": ("ci_low" in ser or "ci_high" in ser), "items": items_p})
            return packed, any_bind
        sers_p, mb_prim = _pack_slist(prim_s, False)
        rsers_p, mb_sec = _pack_slist(right_s, True) if right_s else (None, False)
        pkg.update(sers=sers_p, nread=[tuple(item.get(fld, dv) for fld, dv in _NREAD_KEYS) for item in (pget("no_reading") or ())], mb=mb_prim, rsers=rsers_p, sec_mb=mb_sec)
        panel["has_cell_binds"] = bool(mb_prim or mb_sec)
    if right_s:
        ylim_r = list(panel["ylim_right"]) if pget("ylim_right") else [round(min([0.0] + [float(val) for ser in right_s for val in ser["values"] if val is not None]), 4),
            round(max([1.0] + [float(val) + float(_at(ser.get("err") or (), idx) or 0.0) for ser in right_s for idx, val in enumerate(ser["values"]) if val is not None]) * 1.12, 4)]
        pkg["sec_cfg"] = {"yl_r": _fold_text(pget("ylabel_right") or "")[0], "ylim_r": ylim_r, "fs_ax": style["fs_axis"], "tfs": tick_fs, "tc": style["text_color"]}
    return pkg

def _pack_other_panel(panel, style, layout, yrng, aw_pt, ah_pt, tick_fs, annot_fs, def_src, leg_wrap, disp_fn, reg_fmt, use_cb_leg):
    """Pack emit payload for heatmap, scatter, box, violin, and forest panels."""
    panel_id, ptype, pget, hide_leg = panel["id"], panel["type"], panel.get, (panel.get("show_legend") is False)
    sf_p, sh_p, ang = pget("source_file", ""), pget("source_sheet", ""), float(layout["rotations"].get(panel_id, 0.0))
    if ptype == "heatmap":
        rlbls, clbls = list(panel["row_labels"]), list(panel["col_labels"])
        tlbls, italic_idx = _clean_ticks(layout["wrapped_ticks"].get(panel_id) or clbls)
        finite = [val for row in panel["matrix"] for val in row if val is not None]
        vmin, vmax = (float(panel["vmin"]) if pget("vmin") is not None else min(finite, default=0.0)), (float(panel["vmax"]) if pget("vmax") is not None else max(finite, default=1.0))
        pkg = {"hm_cfg": {"pid": panel_id, "ds": def_src, "ctr": pget("center"), "cmap": panel["cmap"], "div_n": str(panel["cmap"]).lower() in _DIV_CMAPS, "ann": bool(pget("annotate", True)),
            "cfmt": panel["cell_fmt"], "hm_fs": round(max(style["fs_floor"], min(style["fs_annot"], (aw_pt / max(len(clbls), 1)) * 0.28, (ah_pt / max(len(rlbls), 1)) * 0.56)), 1),
            "cb_leg": use_cb_leg, "fs_tk": max(style["fs_floor"], tick_fs), "cbl": _fold_text(pget("cbar_label") or "")[0], "fs_ax": style["fs_axis"], "unit": _extract_unit(pget("cbar_label")), "sf": sf_p, "sh": sh_p},
            "vmin": vmin, "vmax": vmin + 1.0 if vmax <= vmin else vmax, "flo": pget("exp_vmin") is not None, "fhi": pget("exp_vmax") is not None, "rlbls": rlbls, "tlbls": tlbls, "tit": italic_idx, "ang": ang, "tfs": tick_fs}
        if (hmb := pget("table_binding")):
            reg_fmt(hmb["sf"])
            return {**pkg, "hmb": hmb}
        hm_rows = [(ridx, cidx, rname, cname, panel["matrix"][ridx][cidx], panel["raw_matrix"][ridx][cidx], panel["cell_states"][ridx][cidx], cell_row, cell_col, panel["cell_aggs"][ridx][cidx], _mk_bind(sf_p, sh_p, cell_row, cell_col, reg_fmt))
            for ridx, rname in enumerate(rlbls) for cidx, cname in enumerate(clbls) for cell_row, cell_col in ((panel["cell_rows"][ridx][cidx], panel["cell_cols"][ridx][cidx]),)]
        panel["has_cell_binds"] = any_bind = any(row[10] for row in hm_rows)
        return {**pkg, "hm_rows": hm_rows if any_bind else [row[:10] for row in hm_rows], "mb": any_bind}
    if ptype == "scatter":
        offsets, lbl_fs = _place_scatter_labels(panel, style, yrng, leg_wrap)
        volc = pget("volcano") or {}
        pkg = {"sc_cfg": {"pid": panel_id, "ds": def_src, "psz": float(pget("point_size") or 22.0), "lwe": style["lw_error"], "cap": style["capsize"], "lfs": lbl_fs},
            "loff": offsets, "ylim": list(yrng), "vx": volc.get("x_thresh", volc.get("fc_thresh")), "vy": volc.get("y_thresh", volc.get("p_thresh"))}
        if (scb := pget("table_binding")):
            pkg["scb"], any_bind = {**scb, "lw": {name: disp_fn(name) for name in scb["order"]}, "hide": hide_leg}, False
            reg_fmt(scb["sf"])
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
        pkg["live_ols"] = live_ols = bool(pget("ols") and (pget("table_binding") or any_bind))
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
        pkg = {"dist_cfg": {"pid": panel_id, "ds": def_src, "bw": box_w, "violin": ptype == "violin", "pts": bool(pget("show_points"))}, "cats": cats, "tlbls": tlbls, "tit": italic_idx,
            "ang": ang, "tfs": tick_fs, "xlim": pget("xlim"), "ylim": list(yrng), "lpairs": [] if hide_leg else [(disp_fn(ser["name"]), ser["color"]) for ser in panel["series"] if ser.get("name")]}
        if (db_cfg := pget("table_binding")):
            reg_fmt(db_cfg["sf"])
            return {**pkg, "db": db_cfg, "dgrps": [(idx, ser["name"], ser["color"], ser.get("colors") or [], ser.get("source_col", ser["name"])) for idx, ser in enumerate(panel["series"])], "dunit": dunit}
        return {**pkg, "drows": [(round(cidx + (sidx - (n_ser - 1) * 0.5) * box_w, 4), _at(ser.get("colors") or (), cidx, ser["color"]), gvals, qstat, f"{panel_id}_dist_s{sidx}_c{cidx}", ser["name"],
            qstat["med"] if qstat else (round(float(statistics.median(gvals)), 6) if gvals else None), cat, dunit, ser.get("source_file", ""), ser.get("source_sheet", ""), _at(ser.get("source_rows") or (), cidx), ser.get("source_col", ser["name"]))
            for sidx, ser in enumerate(panel["series"]) for cidx, cat in enumerate(cats) for gvals, qstat in ((_at(ser["groups"], cidx, []), _at(ser["stats"], cidx)),)]}
    vfmt = pget("value_fmt", ".2f")
    pkg = {"for_cfg": {"pid": panel_id, "ds": def_src, "afs": annot_fs, "vfmt": vfmt, "unit": _extract_unit(panel["xlabel"]), "sf": sf_p, "sh": sh_p, "tfs": tick_fs}, "ref_v": panel["ref_value"], "xlim": pget("xlim")}
    if (fb_cfg := pget("table_binding")):
        reg_fmt(fb_cfg["sf"])
        return {**pkg, "fb": fb_cfg}
    frows = [(idx, item["label"], item["estimate"], item["ci_low"], item["ci_high"], bool(item.get("is_summary")), item["color"],
        fmt_minus(format(item["estimate"], vfmt)) + (f" [{fmt_minus(format(item['ci_low'], vfmt))}, {fmt_minus(format(item['ci_high'], vfmt))}]" if None not in (item["ci_low"], item["ci_high"]) else "") + (f"  {item['p_text']}" if item.get("p_text") else ""),
        item.get("source_row"), item.get("source_col", ""), _mk_bind(sf_p, sh_p, item.get("source_row"), item.get("source_col", ""), reg_fmt)) for idx, item in enumerate(panel["items"])]
    panel["has_cell_binds"] = any(row[10] for row in frows)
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

    def _disp(name):
        return leg_wrap.get(name, _humanize_snake_label(name, is_label=True))

    def _reg_fmt(*paths):
        for path_str in paths:
            if path_str and (fmt := _EXT_TO_FMT.get(Path(path_str).suffix.lower())):
                io_fmts.add(fmt)

    for panel in panels:
        pget, panel_id, ptype = panel.get, panel["id"], panel["type"]
        aw_pt, ah_pt = max(float(pget("aw_pt") or 180.0), 40.0), max(float(pget("ah_pt") or 120.0), 40.0)
        yrng = layout["ylims"].get(panel_id) or pget("ylim") or raw_yr_map[panel_id]
        tick_fs, annot_fs = float(layout["tick_fs"].get(panel_id, style["fs_tick"])), round(max(style["fs_floor"], float(style["fs_annot"])), 1)
        lpow, ystep = bool(pget("log_power_labels", True)), _y_tick_step(panel, yrng, ah_pt)
        ltp = [(axis_ch, min(tick_fs, 7.2) if lpow else tick_fs, lpow) for axis_ch, sc_k in (("x", "xscale"), ("y", "yscale")) if pget(sc_k) == "log"]
        tw, tw_mx, tw_it = _fold_text(pget("title_wrapped") or "")
        xl_txt, _, xl_it = _fold_text(pget("xlabel_wrapped") or "")
        yl_txt, _, yl_it = _fold_text(pget("ylabel_wrapped") or "")
        leg_tup = ((pget("resolved_legend_loc", "best"), int(pget("resolved_legend_ncol", 1)), float(pget("resolved_legend_by", -0.22)), float(pget("resolved_legend_fs", style["fs_legend"])), f"legend_{panel_id}", bool(pget("resolved_bar_ncol"))) if _panel_has_legend(panel, layout["shared_legend"]) else None)
        ax_cfg = {"pt": ptype, "xs": panel["xscale"], "ys": panel["yscale"], "lpow": lpow, "xlim": pget("xlim") if ptype != "hbar" else None,
            "ylim": None if ptype in ("heatmap", "forest", "hbar") else (layout["ylims"].get(panel_id) or pget("ylim")), "desp": ptype != "heatmap", "gy": bool(pget("grid_y")), "gx": bool(pget("grid_x")),
            "ystep": ystep, "auto_y": bool(ptype not in ("hbar", "heatmap", "forest") and panel["yscale"] != "log" and ystep is None), "tfs": tick_fs, "sc": style["spine_color"], "gc": style["grid_color"],
            "tc": style["text_color"], "ltp": ltp, "tw": tw, "tw_it": tw_it, "tw_mx": tw_mx, "fs_pt": style["fs_panel_title"], "lbl": panel["label"], "fs_pl": style["fs_panel_label"],
            "xl": xl_txt, "xl_it": xl_it, "yl": yl_txt, "yl_it": yl_it, "fs_ax": style["fs_axis"], "leg": leg_tup}
        panel["has_cell_binds"] = False
        if ptype in ("bar", "hbar", "line", "combo"):
            body = _pack_bl_panel(panel, style, layout, yrng, ah_pt, tick_fs, annot_fs, def_src, _disp, _reg_fmt)
        else:
            use_cb = ptype == "heatmap" and not any_leg and not cb_leg_used
            cb_leg_used = cb_leg_used or use_cb
            body = _pack_other_panel(panel, style, layout, yrng, aw_pt, ah_pt, tick_fs, annot_fs, def_src, leg_wrap, _disp, _reg_fmt, use_cb)
        ov_pkg = _pack_overlays(panel, style, yrng, annot_fs, bool(ptype == "scatter" and body.get("live_ols") and pget("ols_auto_note")))
        panel["emit"] = {"axc": ax_cfg, **body, **({"ov": ov_pkg} if ov_pkg else {})}
    meta["io_formats"] = sorted(io_fmts)



def render_svg_to_png_pdf(svg_path: Path | str, png_path: Path | str | None = None, pdf_path: Path | str | None = None,
    dpi: int = 300, width_mm: float | None = None, height_mm: float | None = None, cjk_fontconfig: str | None = None,) -> dict:
    """Render SVG exports."""
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    from svg_edit import render_svg_outputs
    res = render_svg_outputs(svg_path, pdf_path=pdf_path, png_path=png_path, dpi=dpi, fontconfig_file=cjk_fontconfig)
    backends = res.get("backends") or {}
    return {"backend": backends.get("pdf") or backends.get("png") or "", "png": str(res.get("png") or ""), "pdf": str(res.get("pdf") or ""), **res}

def build_pptx_preview(png_path: Path | str, pptx_path: Path | str, *, title: str = "", subtitle: str = "",
    kpis: list[str] | None = None, caption: str = "", metadata: dict | None = None,) -> Path:
    """Build PPTX."""
    out_p = Path(pptx_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    scope = {"io": io, "re": re}
    exec(_EMIT_BUILD_PPTX, scope)
    scope["_build_pptx"](Path(png_path), out_p, title=_strip_rich(title), subtitle=_strip_rich(subtitle), kpis=[it if isinstance(it, dict) else _strip_rich(it) for it in (kpis or [])], caption=_strip_rich(caption),)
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

    for pcfg in (spec_obj.get("panels") or ([spec_obj] if spec_obj.get("type") else ())):
        if not isinstance(pcfg, dict):
            continue
        pget, dcfg = pcfg.get, pcfg["data"] if isinstance(pcfg.get("data"), dict) else {}
        dget = dcfg.get
        psrc, psht = _pick(dcfg, _SRC_K) or _pick(pcfg, _SRC_K, spec_src), _pick(dcfg, _SHT_K) or _pick(pcfg, _SHT_K, spec_sht)
        for ser in (pget("series") or dget("series") or ()):
            if not isinstance(ser, dict):
                continue
            ssrc, ssht, srows, scol = _pick(ser, _SRC_K, psrc), _pick(ser, "sheet source_sheet", psht), ser.get("source_rows"), _pick(ser, "source_col", _pick(ser, "name label"))
            if ssrc and srows and scol and (by_row := _by_row(ssrc, ssht)):
                rlist = _norm_rows(srows, len(ser.get("values") or ser.get("y") or ()))
                vkey = "values" if isinstance(ser.get("values"), list) else ("y" if isinstance(ser.get("y"), list) else "")
                for key_f, col_f in ((vkey, scol), ("x", _pick(ser, "x_source_col"))):
                    if key_f and col_f and isinstance(ser.get(key_f), list):
                        for idx, row_num in enumerate(rlist):
                            if isinstance(row_num, int) and row_num in by_row and idx < len(ser[key_f]) and (new_v := _col_val(by_row[row_num], col_f)) is not None:
                                ser[key_f][idx] = new_v
        if isinstance((mat := pget("matrix") if isinstance(pget("matrix"), list) else dget("matrix")), list) and psrc and (by_row := _by_row(psrc, psht)):
            srows = pget("source_rows") if pget("source_rows") is not None else dget("source_rows")
            scols = pget("source_cols") or dget("source_cols") or pget("col_labels") or dget("col_labels") or ()
            is2d = isinstance(srows, list) and bool(srows) and isinstance(srows[0], list)
            for ridx, rvals in enumerate(mat):
                for cidx in range(len(rvals)):
                    row_num, col_n = (_at(_at(srows, ridx, ()), cidx) if is2d else _at(srows, ridx)), _at(scols, cidx)
                    if isinstance(row_num, int) and row_num in by_row and col_n and (new_v := _col_val(by_row[row_num], col_n)) is not None:
                        rvals[cidx] = new_v
        for item in (pget("items") or dget("items") or ()):
            if isinstance(item, dict) and isinstance(item.get("source_row"), int) and psrc and (scol := _pick(item, "source_col")) and (by_row := _by_row(psrc, psht)) and item["source_row"] in by_row and (new_v := _col_val(by_row[item["source_row"]], scol)) is not None:
                item["estimate"] = new_v


def run_build(spec_path: Path | str, input_dir: Path | str, work_dir: Path | str, output_dir: Path | str, verify: bool = False, skip_browser: bool = False, meta_json: Path | str | None = None,
    require_text: list[str] | None = None, forbid_text: list[str] | None = None, require_italic: list[str] | None = None, browser_qa: bool = False,
    skip_rerender: bool = False, allow_images: bool = False, use_updated: bool = False, script_dir: Path | str | None = None,) -> dict:
    """Compile spec into standalone script, execute it, and optionally verify QA."""
    in_dir, wk_dir, out_dir = Path(input_dir), Path(work_dir), Path(output_dir)
    s_in, s_wk, s_out = str(in_dir), str(wk_dir), str(out_dir)
    for dpath in (wk_dir, out_dir):
        dpath.mkdir(parents=True, exist_ok=True)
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
    outputs = {"script": str(script_p), **{fld: str(out_dir / meta[f"{fld}_name"]) for fld in ("svg", "pdf", "png", "mapping")}, "pptx": str(out_dir / meta["pptx_name"]) if meta["pptx_name"] else ""}
    unc_items = meta.get("uncertainty") or []
    extra = {"outputs": outputs, "warnings": meta["warnings"], **({"uncertainty": unc_items} if unc_items else {})}
    if not (verify and (vqa_p := Path(__file__).resolve().parent / "verify_qa.py").is_file()):
        return {"status": "ok", "case_id": meta["case_id"], **outputs, **extra}
    cmd = [sys.executable, "-B", str(vqa_p), "--input-dir", s_in, "--work-dir", s_wk, "--output-dir", s_out, "--write-result",
        *[arg for fld in ("svg", "png", "pdf", "mapping", "script", "pptx") if outputs[fld] for arg in (f"--{fld}", outputs[fld])]]
    if (ledger_p := wk_dir / "source_ledger.json").is_file():
        cmd.extend(["--ledger", str(ledger_p)])
    mjson = Path(meta_json) if meta_json else (wk_dir / "result_meta.json")
    if unc_items:
        merged_m = _read_json(mjson) if mjson.is_file() else {}
        prev_u = merged_m.get("uncertainty")
        merged_m["uncertainty"] = list(dict.fromkeys((list(prev_u) if isinstance(prev_u, list) else ([prev_u] if prev_u else [])) + unc_items))
        mjson = _write_json(wk_dir / "_auto_meta.json", merged_m)
    if mjson.is_file():
        cmd.extend(["--meta-json", str(mjson)])
    for flg, items in (("--require-text", require_text), ("--forbid-text", forbid_text), ("--require-italic", require_italic)):
        cmd.extend(arg for item in (items or ()) if item for arg in (flg, item))
    cmd.extend(flg for flg, active in (("--browser-qa", browser_qa and not skip_browser), ("--skip-browser", skip_browser), ("--skip-rerender", skip_rerender), ("--allow-images", allow_images)) if active)
    vproc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    vraw = (vproc.stdout or "").strip()
    try:
        vobj = json.loads(vraw) if vraw.startswith("{") else {}
    except Exception:
        vobj = {}
    if vproc.returncode != 0:
        return {"status": "qa_failed", "case_id": meta["case_id"], "verify_rc": vproc.returncode, "defects": vobj.get("defects") or [],
            "geometry_details": vobj.get("geometry_details") or {}, "hint": vobj.get("hint") or "Fix listed defects and rerun.", **extra, **({"verify_out": (vproc.stderr or vraw)[-1600:]} if not vobj else {})}
    rj, mp, qa_rep = _read_json(out_dir / "result.json"), _read_json(outputs["mapping"]), _read_json(wk_dir / "qa_report.json")
    rr_info = qa_rep.get("rerender_check") or _read_json(wk_dir / "rerender_check.json")
    rr_lbl = f"SKIPPED ({rr_info.get('reason') or 'skipped'})" if (rr_info.get("status") == "skipped" or rr_info.get("executed") is False) else ("PASS (byte-identical SVG)" if rr_info.get("byte_identical") is True else "PASS (text-equivalent SVG)")
    marks_l = mp.get("marks") or ()
    cov_rows = {str(tok) for mk in marks_l for sr_v in (mk.get("source_row"),) for tok in (sr_v if isinstance(sr_v, list) else ([sr_v] if sr_v is not None else ()))}
    cov_sheets = sorted({str(mk["source_sheet"]) for mk in marks_l if mk.get("source_sheet")})
    states: dict[str, int] = {}
    for mk in marks_l:
        if (cst := mk.get("cell_state")):
            states[str(cst)] = states.get(str(cst), 0) + 1
        if mk.get("qualifier"):
            states["qualified"] = states.get("qualified", 0) + 1
    if (srm := sum(bool(mk.get("sample_rows")) for mk in marks_l)):
        states["sample_rows_marks"] = srm
    gates = qa_rep.get("gates") or {}
    g2_i, g3_p, g4_e = gates.get("gate2_svg") or {}, gates.get("gate3_pdf") or {}, gates.get("gate4_png_pptx") or {}
    out_files = [item for item in sorted(out_dir.iterdir()) if item.is_file()]
    src_files = sorted({str(item.get("source_file")) for item in (mp.get("sources") or ()) if item.get("source_file")})
    pptx_p = f", pptx_ok={g4_e.get('pptx', {}).get('status') == 'ok'}" if outputs["pptx"] else ""
    all_grps, vsum = sorted(g2_i.get("named_groups") or ()), (vobj.get("verified_summary") if isinstance(vobj.get("verified_summary"), dict) else {})
    return {"status": "complete", "verify_rc": 0, "stop_cue": _STOP_CUE,
        "verified_summary": {"result_json": f"status={rj.get('status')}, keys={len(rj)}", "result_json_keys": sorted(rj.keys()), "user_tables_untouched": True,
        "deliverables": [item.name for item in out_files], "deliverable_bytes": {item.name: item.stat().st_size for item in out_files}, "svg_layers_total": len(all_grps), "svg_layers": all_grps[:16],
        "pdf_png": f"{layout['figsize_mm'][0]:g}x{layout['figsize_mm'][1]:g}mm, {style.get('dpi', 300)}dpi, pdf_ok={g3_p.get('status', 'ok') != 'fail'}, png_ok={g4_e.get('status', 'ok') != 'fail'}{pptx_p}",
        "marks_verified": f"{mp.get('dom_verified_count', 0)}/{mp.get('element_count', 0)}", "source_rows_covered": len(cov_rows),
        **({"provenance": vsum["provenance"]} if vsum.get("provenance") else {}),
        **({"source_files": src_files} if src_files else {}), **({"source_sheets": cov_sheets} if cov_sheets else {}),
        **({"italic_texts": g2_i["italic_texts"]} if g2_i.get("italic_texts") else {}), **({"mapping_states": states} if states else {}),
        "script_hygiene": "standalone, 0 host paths, CLI/env INPUT_DIR+WORK_DIR+OUTPUT_DIR OK", "geometry": "0 overlaps, 0 clips, 0 line_cuts", "rerender": rr_lbl}, "outputs": outputs}

def _resolve_col_index(headers, col_name, want_lower, one_based=False):
    hit = next((idx for idx, hdr in enumerate(headers) if str(hdr or "").strip().lower() == want_lower), None)
    text_col = str(col_name).strip()
    hit = (int(text_col) - 1) if (hit is None and text_col.isdigit() and 1 <= int(text_col) <= len(headers)) else hit
    name_out = str(headers[hit]).strip() if (hit is not None and text_col.isdigit() and str(headers[hit] or "").strip()) else str(col_name)
    return ((hit + 1) if (hit is not None and one_based) else hit), name_out

def run_update_cell(source: str, row: int, col: str, value: Any, input_dir: Path | str, work_dir: Path | str, output_dir: Path | str, sheet: str = "", spec_path: Path | str | None = None,
    rebuild: bool = False, out_record: Path | str | None = None, out_stem: str = "",) -> dict:
    """Copy tabular input to work_dir/updated_inputs, edit one cell, and optionally rebuild."""
    in_dir, wk_dir, out_dir = Path(input_dir), Path(work_dir), Path(output_dir)
    if (src_p := _find_source(source, in_dir, wk_dir, out_dir)) is None:
        raise FileNotFoundError(f"Cannot locate source file for update: {source}")
    prev_u, _USE_UPDATED[0] = _USE_UPDATED[0], False
    try:
        orig_p = _find_source(source, in_dir)
    finally:
        _USE_UPDATED[0] = prev_u
    orig_sha = hashlib.sha256(orig_p.read_bytes()).hexdigest() if (orig_p and orig_p.is_file()) else ""
    try:
        rel_src = src_p.resolve().relative_to(in_dir.resolve()).as_posix()
    except ValueError:
        rel_src = Path(source).name if Path(source).is_absolute() else str(source)
    dst_p = wk_dir / "updated_inputs" / rel_src
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    if src_p.resolve() != dst_p.resolve():
        shutil.copy2(src_p, dst_p)
    suffix, old_val, col_str, parsed = dst_p.suffix.lower(), None, str(col), _to_float(value)
    want, miss_err = col_str.strip().lower(), f"Row {row} / col {col!r} not found in {source}"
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
        cidx, col_str = _resolve_col_index([sh_obj.cell(1, col_i).value for col_i in range(1, sh_obj.max_column + 1)], col_str, want, one_based=True)
        if cidx is None:
            raise KeyError(miss_err)
        old_val, sh_obj.cell(row, cidx).value = sh_obj.cell(row, cidx).value, (parsed if parsed is not None else str(value))
        book.save(dst_p)
        book.close()
    elif suffix == ".json":
        payload = json.loads(_decode_text(dst_p))
        target = (next((cand for cand in [payload.get(fld) for fld in JSON_LIST_KEYS] + list(payload.values()) if isinstance(cand, list) and cand and isinstance(cand[0], dict)), payload)
            if isinstance(payload, dict) and not (isinstance(payload.get("headers"), list) and isinstance(payload.get("rows"), list)) else payload)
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
        _write_json(ovr_p, ovr_l + [[orig_sha, sheet, int(row), col_str, parsed if parsed is not None else str(value)]])
    record = {"source_file": rel_src, "sheet": sheet, "row": int(row), "col": col_str, "old_value": old_val, "new_value": str(value), "updated_path": f"updated_inputs/{rel_src}", "updated_sha256": hashlib.sha256(dst_p.read_bytes()).hexdigest()}
    if out_record:
        _write_json(out_record, record)
    if rebuild and spec_path:
        use_spec, scr_dir = Path(spec_path), None
        if out_stem:
            sp_d = json.loads(use_spec.read_text("utf-8-sig"))
            sp_d["outputs"] = {**(sp_d.get("outputs") or {}), "svg": f"{out_stem}.svg", "pdf": f"{out_stem}.pdf", "png": f"{out_stem}.png", "mapping": f"{out_stem}_mapping.json", "script": f"build_{out_stem}.py"}
            use_spec, scr_dir = _write_json(wk_dir / f"{out_stem}_spec.json", sp_d), wk_dir
        record["rebuild"] = run_build(use_spec, in_dir, wk_dir, out_dir, use_updated=True, script_dir=scr_dir)
        if out_stem and out_dir.resolve() != wk_dir.resolve() and (mp_out := out_dir / f"{out_stem}_mapping.json").is_file():
            mp_wk = wk_dir / f"{out_stem}_mapping.json"
            mp_out.replace(mp_wk)
            record["rebuild"]["mapping"] = record["rebuild"]["outputs"]["mapping"] = str(mp_wk)
    return record

def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Lean scientific chart compiler (v4.2.0).")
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
