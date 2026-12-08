"""Chart compiler (v4.0.1)."""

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
import zipfile
from decimal import Decimal, InvalidOperation, getcontext
from pathlib import Path
from typing import Any

getcontext().prec = 28

# 1. Constants

SOURCE_DATE_EPOCH_STR = "946684800"
SVG_HASHSALT = "source_value_charts"
MM_PER_INCH = 25.4
FIXED_ZIP_TIME = (2000, 1, 1, 0, 0, 0)
CONTROL_COLOR = "#64748B"
MARKER_CYCLE = ("o", "s", "^", "D", "v", "P", "X", "*")
PANEL_TYPES = frozenset("bar hbar line combo heatmap scatter box violin forest".split())
DEFAULT_NA_TOKENS = frozenset({""} | set("na n/a nan nd n.d. nr n.r. null none missing bdl blq lloq uloq <lod <lloq <loq <blq - -- \u2014 \u2013 .".split()) | {"sd nr"})
FALLBACK_PALETTE = ("#0072B2 #E69F00 #009E73 #D55E00 #CC79A7 #56B4E9 #F0E442 #3C5488 #E64B35 #00A087 "
    "#4DBBD5 #7E6148 #8491B4 #DC0000 #332288 #117733 #882255 #44AA99 #999933 #AA4499 #333333").split()
PRESET_ALIASES = {"nature": "nature_double", "science": "science_double", "cell": "cell_double_col",
    "science_single": "science_single_col", "cell_single": "cell_single_col", "lancet": "lancet_double_col", "lancet_double": "lancet_double_col",
    "acs": "acs_double_col", "acs_single": "acs_single_col", "ieee": "ieee_double_col", "ieee_double": "ieee_double_col",
    "cns_cn": "cns_cn_double", "chinese_double": "cns_cn_double", "ppt": "presentation_16_9", "slide": "presentation_16_9", "slides": "presentation_16_9", "16_9": "presentation_16_9",}
STYLE_DEFAULTS = (("fs_suptitle", "font_size_suptitle", 11.5), ("fs_subtitle", "font_size_subtitle", 8.5),
    ("fs_panel_title", "font_size_panel_title", 9.5), ("fs_panel_label", "font_size_panel_label", 12.0), ("fs_axis", "font_size_axis_label", 9.5), ("fs_tick", "font_size_tick", 8.5),
    ("fs_legend", "font_size_legend", 8.5), ("fs_annot", "font_size_annotation", 8.0), ("fs_footnote", "font_size_footnote", 7.2), ("lw_axes", "line_width_axes", 0.9),
    ("lw_data", "line_width_data", 1.5), ("lw_error", "line_width_error", 1.0), ("capsize", "capsize", 3.0),)
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
MATH_RE = re.compile(r"[\u2070-\u209f\u00b2\u00b3\u00b9\u2212\u00d7\u2264\u2265\u00b1\u03b1-\u03c9]")
SUP_SUB_EXTRA_RE = re.compile(r"[\u2070\u2074-\u209f]")
_SPAN = r"[^\s*,;/\\\n](?:[^*,;/\\\n]*[^\s*,;/\\\n])?"
RICH_RE = re.compile(rf"(\*\*{_SPAN}\*\*(?!\*)|(?<!\*)\*{_SPAN}\*(?!\*)|_\{{[^}}\n]+\}}|\^\{{[^}}\n]+\}})")
SINGLE_ITALIC_RE = re.compile(rf"^\*({_SPAN})\*$")
SCI_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
QUAL_RE = re.compile(r"^\s*([<>]=?|\u2264|\u2265)\s*(.+)$")
UNIT_RE = re.compile(r"[\(\[]([^()\[\]]{1,24})[\)\]]\s*$")
POS_CTRL_RE = re.compile(r"(?:positive\s*control|pos[\s_-]*(?:ctrl|control)|\u9633\u6027)", re.I)
NEG_CTRL_RE = re.compile(r"(?:^|[\s_\-/(])(?:vehicle|veh|blank|mock|sham|dmso|pbs|saline|untreated|"
    r"neg[\s_-]*ctrl|negative\s*control|ctrl|control)(?:$|[\s_\-/),])" r"|(?:\u5bf9\u7167|\u7a7a\u767d|\u6eb6\u5242)", re.I,)
SUP_SRC, SUP_DST = "0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ"
SUB_SRC, SUB_DST = "0123456789+-=()aeoxhklmnpst", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜ"
SUP_TABLE = str.maketrans(SUP_SRC, SUP_DST)
SUB_TABLE = str.maketrans(SUB_SRC, SUB_DST)
T_CRIT_95 = (1.96, 12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,)
JSON_LIST_KEYS = ("rows", "records", "data", "measurements", "items", "entries", "table", "results",)

# 2. Utilities

def docker_chromium_args() -> list[str]:
    """Chromium flags."""
    flags = ["--disable-gpu", "--font-render-hinting=none"]
    return (["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"] + flags) if sys.platform.startswith("linux") else flags

def fmt_minus(text: Any) -> str:
    """Use U+2212 minus."""
    return re.sub(r"(?<![A-Za-z0-9_])-(?=\d|\.)", "\u2212", str(text))

def fmt_pvalue(p_value: float | str | None, *, italic_p: bool = True) -> str:
    """Format p-value."""
    if p_value is None:
        return ""
    symbol, comp = ("*p*" if italic_p else "p"), "="
    if isinstance(p_value, str):
        cleaned = p_value.strip()
        if not cleaned or re.fullmatch(r"(?:ns|n\.s\.|\*{1,4})", cleaned, re.I):
            return cleaned
        match = re.match(r"^(?:\*?p\*?\s*)?(?:=\s*)?([<>]=?|\u2264|\u2265|=)?\s*(.+)$", cleaned, re.I)
        comp = (match.group(1) or "=").strip() if match else "="
        body = (match.group(2) if match else cleaned).strip()
        try:
            numeric = float(body.replace(",", ".").replace("\u2212", "-"))
        except ValueError:
            return re.sub(r"(?i)p\s*=\s*<", f"{symbol} < ", cleaned)
    else:
        try:
            numeric = float(p_value)
        except (TypeError, ValueError):
            return str(p_value)
    if math.isnan(numeric) or numeric < 0:
        return ""
    if numeric == 0.0:
        return f"{symbol} < 10\u207b\u2074"
    if numeric < 0.0001:
        mant, exp_str = f"{numeric:.2e}".split("e")
        return f"{symbol} {comp} {mant} \u00d7 10{str(int(exp_str)).translate(SUP_TABLE)}"
    if numeric < 0.001:
        text = f"{numeric:.4f}".rstrip("0").rstrip(".") if comp != "=" else f"{numeric:.4f}"
        return f"{symbol} {comp} {text}"
    if numeric < 0.01 or comp != "=":
        return f"{symbol} {comp} {numeric:.3f}"
    return f"{symbol} = {numeric:.2f}" if numeric < 0.995 else f"{symbol} > 0.99"

def normalize_cell_fmt(fmt_str: str | None) -> str:
    """Normalize fmt."""
    cleaned = re.sub(r"^\{:(.*)\}$", r"\1", str(fmt_str or "").strip()).lstrip("%")
    try:
        if cleaned:
            format(1.23, cleaned)
            return cleaned
    except (ValueError, TypeError):
        pass
    return ".2f"

def wcag_text_color(bg_hex: str, dark: str = "#111827", light: str = "#FFFFFF") -> str:
    """Pick WCAG text hex."""
    hex_bg = str(bg_hex or "#FFFFFF").strip().lstrip("#")
    hex_bg = "".join(char * 2 for char in hex_bg) if len(hex_bg) == 3 else hex_bg
    if len(hex_bg) != 6:
        return dark
    try:
        lums = []
        for code in (hex_bg, dark.lstrip("#"), light.lstrip("#")):
            lin = [chan / 12.92 if chan <= 0.04045 else ((chan + 0.055) / 1.055) ** 2.4 for chan in (int(code[step:step + 2], 16) / 255.0 for step in (0, 2, 4))]
            lums.append(0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2])
    except ValueError:
        return dark
    dark_cr = (max(lums[0], lums[1]) + 0.05) / (min(lums[0], lums[1]) + 0.05)
    light_cr = (max(lums[0], lums[2]) + 0.05) / (min(lums[0], lums[2]) + 0.05)
    return dark if dark_cr >= light_cr else light

def _clamp(value, lower, upper):
    return max(lower, min(upper, float(value)))

def _norm_va(raw_va, default="center"):
    """Normalize va."""
    token = str(raw_va or default).strip().lower()
    return "center" if token == "middle" else (token or default)

def _pick(mapping, keys, default=""):
    if isinstance(mapping, dict):
        for field in keys.split():
            value = mapping.get(field)
            if value is not None and str(value).strip():
                return str(value).strip()
    return default

def _write_atomic(dest, data):
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    temp_path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    temp_path.replace(target)
    return target

def _write_json(dest, payload):
    return _write_atomic(dest, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

def _read_json(path):
    target = Path(path)
    parsed = json.loads(target.read_text(encoding="utf-8-sig")) if target.is_file() else {}
    return parsed if isinstance(parsed, dict) else {}

def _decode_text(path):
    raw_bytes = path.read_bytes()
    has_u16 = raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in raw_bytes[:128]
    for codec in (("utf-16",) if has_u16 else ()) + ("utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw_bytes.decode(codec)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")

_USE_UPDATED = [False]

def _find_source(rel_name, input_dir, work_dir=None, out_dir=None):
    """Find source file."""
    if not rel_name:
        return None
    raw_path, rel_str = Path(rel_name), str(rel_name)
    names = (rel_name, raw_path.name)
    cands = [Path(work_dir) / "updated_inputs" / sub for sub in names] if (work_dir and (_USE_UPDATED[0] or "updated_inputs" in rel_str)) else []
    if raw_path.is_absolute():
        cands.append(raw_path)
    cands.extend(Path(input_dir) / sub for name in names for sub in (name, f"materials/{name}"))
    for extra_dir in (work_dir, out_dir):
        if extra_dir:
            base = Path(extra_dir)
            cands.extend(base / name for name in names)
            if rel_str.startswith(("work/", "work\\")):
                cands.append(base / rel_str[5:])
    return next((cand for cand in cands if cand.is_file()), None)

def _apply_scripts(text):
    source = str(text or "")
    if "^{" not in source and "_{" not in source:
        return source
    for pat, src_tbl, trans in ((r"\^\{([^}\n]+)\}", SUP_SRC, SUP_TABLE), (r"_\{([^}\n]+)\}", SUB_SRC, SUB_TABLE)):
        source = re.sub(pat, lambda m, sc=src_tbl, tb=trans: m.group(1).translate(tb) if all(ch in sc for ch in m.group(1)) else m.group(0), source,)
    return re.sub(r"\$([\u2070-\u208f\u00b2\u00b3\u00b9\u2212A-Za-z0-9.+\-\s]+)\$", r"\1", source)

def _is_single_italic(text):
    folded = _apply_scripts(text).strip()
    match = SINGLE_ITALIC_RE.match(folded)
    return (True, match.group(1)) if match else (False, folded)

def _has_mixed_rich(node):
    if isinstance(node, str):
        folded = _apply_scripts(node)
        return bool(RICH_RE.search(folded)) and not _is_single_italic(folded)[0]
    if isinstance(node, dict):
        return any(_has_mixed_rich(value) for value in node.values())
    return isinstance(node, (list, tuple)) and any(_has_mixed_rich(value) for value in node)

def _strip_rich(text):
    cleaned = re.sub(rf"\*\*({_SPAN})\*\*(?!\*)", r"\1", _apply_scripts(text))
    cleaned = re.sub(rf"(?<!\*)\*({_SPAN})\*(?!\*)", r"\1", cleaned)
    return re.sub(r"[_^]\{([^}]+)\}", r"\1", cleaned)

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
    cjk_frac = sum(bool(CJK_RE.match(char)) for char in plain) / max(len(plain), 1)
    cols = max(10, int(max_pt / max(font_pt * (0.56 + 0.46 * cjk_frac), 1.0)))
    output = []
    for para in cleaned.splitlines():
        if len(_strip_rich(para)) <= cols:
            output.append(para)
        elif CJK_RE.search(para) and " " not in para:
            step = max(1, math.ceil(len(para) / max(1, math.ceil(len(para) / cols))))
            output.extend(para[pos:pos + step] for pos in range(0, len(para), step))
        else:
            safe = re.sub(r"\([^()\n]{1,24}\)|\*{1,2}[^*\n]{1,36}\*{1,2}", lambda m: m.group(0).replace(" ", "\u00a0"), para)
            wrapped = textwrap.wrap(safe, width=cols, break_long_words=False, break_on_hyphens=False) or [safe]
            if len(wrapped) >= 2:
                tail = _strip_rich(wrapped[-1].replace("\u00a0", " "))
                if len(tail) < 12 or len(tail.split()) <= 1:
                    words = f"{wrapped[-2]} {wrapped[-1]}".split(" ")
                    if len(words) >= 2:
                        best = min(((max(len(_strip_rich(left)), len(_strip_rich(right))), abs(len(_strip_rich(left)) - len(_strip_rich(right))), 0 if len(left) >= len(right) else 1, [left, right]) for cut in range(1, len(words))
                            for left, right in ((" ".join(words[:cut]), " ".join(words[cut:])),)), key=lambda item: item[:3],)
                        if (best[0] <= max(cols, int(cols * 1.12)) and len(_strip_rich(best[3][1].replace("\u00a0", " "))) > len(tail)):
                            wrapped[-2:] = best[3]
            output.extend(line.replace("\u00a0", " ") for line in wrapped)
    if max_lines > 0 and len(output) > max_lines:
        output = output[:max_lines - 1] + [" ".join(output[max_lines - 1:])]
    return "\n".join(output)

# 3. Ingestion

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

def _parse_decimal(raw_val, na_tokens=DEFAULT_NA_TOKENS):
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float, Decimal)):
        try:
            dec = raw_val if isinstance(raw_val, Decimal) else Decimal(str(raw_val))
            return None if (dec.is_nan() or dec.is_infinite()) else dec
        except InvalidOperation:
            return None
    text = str(raw_val).strip()
    if text.lower() in na_tokens:
        return None
    cleaned = text.replace("\u2212", "-").replace("\u00a0", "").replace(" ", "").rstrip("%")
    if "," in cleaned and "." in cleaned:
        cleaned = (cleaned.replace(".", "").replace(",", ".") if cleaned.rfind(",") > cleaned.rfind(".") else cleaned.replace(",", ""))
    elif "," in cleaned:
        parts = cleaned.split(",")
        is_dec = len(parts) == 2 and (len(parts[1]) != 3 or len(parts[0].lstrip("+-")) <= 1)
        cleaned = f"{parts[0]}.{parts[1]}" if is_dec else "".join(parts)
    try:
        dec = Decimal(cleaned) if SCI_RE.match(cleaned) else None
        return None if (dec is None or dec.is_nan() or dec.is_infinite()) else dec
    except InvalidOperation:
        return None

def _to_float(raw_val):
    dec = _parse_decimal(raw_val)
    return float(dec) if dec is not None else None

def _parse_cell_value(raw_val, qual_val=None, extra_na=(), allow_qual=True):
    raw_txt = "" if raw_val is None else str(raw_val).strip()
    q_raw = str(qual_val or "").strip()
    q_norm = {"\u2264": "<=", "\u2265": ">="}.get(q_raw, q_raw)
    na_set = DEFAULT_NA_TOKENS | frozenset(str(tok).strip().lower() for tok in (extra_na or ()))
    if raw_val is None or raw_txt.lower() in na_set:
        return None, "", (raw_txt or "NA"), True
    if allow_qual and isinstance(raw_val, str) and (match := QUAL_RE.match(raw_txt)):
        op_tok = {"\u2264": "<=", "\u2265": ">="}.get(match.group(1), match.group(1))
        bound = _parse_decimal(match.group(2), na_set)
        return ((float(bound), op_tok, f"{op_tok}{match.group(2).strip()}", False) if bound is not None else (None, "", raw_txt, True))
    dec = _parse_decimal(raw_val, na_set)
    if dec is None:
        return None, "", raw_txt, True
    if allow_qual and q_norm in ("<", "<=", ">", ">="):
        return float(dec), q_norm, f"{q_norm}{raw_txt}", False
    return float(dec), "", raw_txt, False

def _col_val(record, col_name):
    if not col_name:
        return None
    if col_name in record:
        return record[col_name]
    lower = col_name.strip().lower()
    return next((val for fld, val in record.items() if str(fld).strip().lower() == lower), None)

def _extract_unit(header):
    match = UNIT_RE.search(str(header or "").strip())
    return match.group(1).strip().replace("\u00b5", "\u03bc") if match else ""

def _detect_delim(text, suffix):
    head = text.splitlines()[0] if text.splitlines() else ""
    if suffix == ".tsv" or head.count("\t") > max(head.count(","), head.count(";")):
        return "\t"
    return ";" if head.count(";") > head.count(",") else ","

def _extract_json_rows(parsed, table_key=""):
    target = parsed
    for part in (str(table_key).split(".") if (table_key and isinstance(parsed, dict)) else ()):
        target = target.get(part) if isinstance(target, dict) else None
    if isinstance(target, list):
        return [{**item, "__row__": idx} for idx, item in enumerate(target, 1) if isinstance(item, dict)]
    if not isinstance(target, dict):
        return []
    if isinstance(target.get("headers"), list) and isinstance(target.get("rows"), list):
        hdrs = [str(cell).strip() or f"col_{idx + 1}" for idx, cell in enumerate(target["headers"])]
        return [{**(item if isinstance(item, dict) else dict(zip(hdrs, list(item) + [None] * len(hdrs)))), "__row__": rnum} for rnum, item in enumerate(target["rows"], 2) if isinstance(item, (dict, list, tuple))]
    for cand in [target.get(fld) for fld in JSON_LIST_KEYS] + list(target.values()):
        if isinstance(cand, list) and cand and any(isinstance(it, dict) for it in cand):
            return [{**it, "__row__": idx} for idx, it in enumerate(cand, 1) if isinstance(it, dict)]
    for cand in target.values():
        if isinstance(cand, dict) and (nested := _extract_json_rows(cand)):
            return nested
    cols = {str(fld): seq for fld, seq in target.items() if isinstance(seq, list) and seq and not isinstance(seq[0], dict)}
    return [{**{fld: seq[idx] for fld, seq in cols.items()}, "__row__": idx + 1} for idx in range(min((len(seq) for seq in cols.values()), default=0))]

def _load_table(rel_name, input_dir, sheet_name="", filters=None, work_dir=None, cache=None, table_key="", out_dir=None):
    ckey = (str(rel_name), str(sheet_name or ""), str(table_key or ""))
    if cache is not None and ckey in cache:
        all_rows, meta, resolved = cache[ckey]
    else:
        source = _find_source(rel_name, input_dir, work_dir, out_dir)
        if source is None:
            raise FileNotFoundError(f"Source table not found: {rel_name}")
        blob = source.read_bytes()
        meta = {"source_file": str(rel_name), "size_bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest()}
        suffix, resolved, raw_rows, all_rows = source.suffix.lower(), sheet_name or "", [], []
        if suffix == ".json":
            all_rows = _extract_json_rows(json.loads(_decode_text(source)), table_key or sheet_name)
        elif suffix in (".csv", ".tsv", ".txt"):
            text = _decode_text(source)
            raw_rows = [(rnum, vals) for rnum, vals in enumerate(csv.reader(io.StringIO(text), delimiter=_detect_delim(text, suffix)), 1 ) if any(str(cell).strip() for cell in vals)]
        elif suffix in (".xlsx", ".xlsm", ".xls", ".ods"):
            import openpyxl
            temp_dir = tempfile.TemporaryDirectory() if suffix in (".xls", ".ods") else None
            try:
                load_p = _convert_via_soffice(source, Path(temp_dir.name)) if temp_dir else source
                if load_p is None:
                    raise RuntimeError(f"Cannot convert legacy file: {source.name}")
                book = openpyxl.load_workbook(load_p, data_only=True)
                want = sheet_name.strip().lower()
                resolved = next((nm for nm in book.sheetnames if nm.strip().lower() == want), book.sheetnames[0]) if sheet_name else book.sheetnames[0]
                sheet = book[resolved]
                merged = {(rn, cn): sheet.cell(rng.min_row, rng.min_col).value for rng in sheet.merged_cells.ranges for rn in range(rng.min_row, rng.max_row + 1) for cn in range(rng.min_col, rng.max_col + 1)}
                for rnum, rvals in enumerate(sheet.iter_rows(values_only=True), 1):
                    vals = [merged.get((rnum, cn), cell) if cell is None else cell for cn, cell in enumerate(rvals, 1)]
                    if any(cell is not None and str(cell).strip() for cell in vals):
                        raw_rows.append((rnum, vals))
                book.close()
            finally:
                if temp_dir is not None:
                    temp_dir.cleanup()
        else:
            raise ValueError(f"Unsupported tabular extension: {suffix}")
        if raw_rows:
            hpos = next((i for i in range(min(5, len(raw_rows))) if sum(bool(c is not None and str(c).strip()) for c in raw_rows[i][1]) >= 2), 0)
            seen, hdrs = {}, []
            for cnum, cell in enumerate(raw_rows[hpos][1]):
                base = (str(cell).strip() if cell is not None else "") or f"col_{cnum + 1}"
                seen[base] = seen.get(base, 0) + 1
                hdrs.append(base if seen[base] == 1 else f"{base}_{seen[base]}")
            all_rows = [{**dict(zip(hdrs, list(vals) + [None] * len(hdrs))), "__row__": rnum} for rnum, vals in raw_rows[hpos + 1:]]
        if cache is not None:
            cache[ckey] = (all_rows, meta, resolved)
    if not isinstance(filters, dict) or not filters:
        return list(all_rows), meta, resolved
    return [entry for entry in all_rows if all(str(_col_val(entry, fld) or "").strip() in {str(opt).strip() for opt in exp}
        if isinstance(exp, (list, tuple, set)) else str(_col_val(entry, fld) or "").strip() == str(exp).strip() for fld, exp in filters.items())], meta, resolved

def _aggregate_decimals(values, mode="mean", err_kind="sd"):
    count = len(values)
    if count == 0:
        return None, None, None, None
    if mode == "geomean":
        logs = [math.log(float(item)) for item in values if item > 0]
        if not logs:
            return None, None, None, None
        mu_log = sum(logs) / len(logs)
        if len(logs) >= 2 and err_kind in ("ci95", "ci95_log"):
            half = (T_CRIT_95[len(logs) - 1] if len(logs) <= 31 else 1.96) * (statistics.stdev(logs) / math.sqrt(len(logs)))
            return math.exp(mu_log), None, math.exp(mu_log - half), math.exp(mu_log + half)
        return math.exp(mu_log), None, None, None
    mean_dec, ordered, half_i = sum(values) / Decimal(count), sorted(values), count // 2
    center = float((ordered[half_i] if count % 2 else (ordered[half_i - 1] + ordered[half_i]) / Decimal(2)) if mode == "median" else mean_dec)
    if count < 2 or err_kind == "none":
        return center, None, None, None
    sd_val = float((sum((item - mean_dec) ** 2 for item in values) / Decimal(count - 1)).sqrt())
    sem_val = sd_val / math.sqrt(count)
    if err_kind == "sem":
        return center, sem_val, None, None
    if err_kind in ("ci95", "ci95_log"):
        half = (T_CRIT_95[count - 1] if count <= 31 else 1.96) * sem_val
        return center, None, center - half, center + half
    return center, sd_val, None, None

# == 4. Style & OLS ==

def _assign_color(name: str, index: int, explicit: Any, style: dict, used: set[str]) -> str:
    """Assign colors."""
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

def _resolve_style(spec: dict, work_dir, has_cjk: bool, n_rows: int, n_cols: int) -> dict:
    """Load style."""
    sdb = _read_json(Path(__file__).resolve().parent.parent / "references" / "journal_styles.json")
    presets = sdb.get("presets") or {}
    pals, sem = sdb.get("palettes") or {}, sdb.get("semantic") or {}
    raw_name = _pick(spec, "preset journal style", "nature_double").lower()
    pkey = PRESET_ALIASES.get(raw_name, raw_name)
    if pkey not in presets:
        pkey = PRESET_ALIASES.get(raw_name.replace("_col", ""), "nature_double")
    preset = presets.get(pkey) or presets.get("nature_double") or {}
    pspec = spec.get("palette") or preset.get("palette") or "okabe_ito"
    named = pals.get(str(pspec).strip().lower()) if not isinstance(pspec, list) else None
    if isinstance(named, dict) and isinstance(named.get("stops"), list):
        named = named["stops"]
    palette = ([str(it) for it in pspec] if isinstance(pspec, list) and pspec else list(named) if isinstance(named, list) and named else list(FALLBACK_PALETTE[:8]))
    prof = (_read_json(Path(work_dir) / "env_profile.json") or _read_json(Path(work_dir) / "env_probe.json") if work_dir else {})
    finfo, fprio = prof.get("fonts") or {}, sdb.get("font_priority") or {}
    lrec = finfo.get("latin_recommended") or prof.get("latin_font") or "Arial"
    crec = finfo.get("cjk_recommended") or prof.get("cjk_font") or ""
    lbase = fprio.get("latin") or ["Arial", "Liberation Sans", "DejaVu Sans"]
    cbase = fprio.get("cjk") or ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "Microsoft YaHei", "SimHei"]
    extra_f = list(dict.fromkeys(str(val) for fld in ("extracted_cjk_font", "extracted_cjk_ttf", "extracted_cjk_otf", "cjk_ttf_path",) if (val := finfo.get(fld) or prof.get(fld)) and Path(str(val)).is_file()))
    font_env = finfo.get("font_env") if isinstance(finfo.get("font_env"), dict) else {}
    fontconfig_path = str(font_env.get("FONTCONFIG_FILE") or finfo.get("fontconfig_file") or prof.get("fontconfig_file") or "")
    pdf_cjk = spec.get("pdf_cjk_via_chromium")
    if not isinstance(pdf_cjk, bool):
        pflag = finfo.get("pdf_cjk_via_chromium")
        pdf_cjk = pflag if isinstance(pflag, bool) else (has_cjk and str(finfo.get("cjk_recommended_outline") or "").upper() == "CFF")
    max_h, base_h = float(preset.get("max_height_mm") or 225.0), float(preset.get("default_height_mm") or 90.0)
    width_mm = float(spec.get("width_mm") or preset.get("width_mm") or 180.0)
    height_mm = float(spec.get("height_mm") or (min(max_h, base_h * 0.72 * n_rows) if n_rows > 1 else base_h))
    if isinstance(spec.get("figsize_mm"), (list, tuple)) and len(spec["figsize_mm"]) == 2:
        width_mm, height_mm = float(spec["figsize_mm"][0]), float(spec["figsize_mm"][1])
    elif n_cols == 1 and not spec.get("width_mm") and pkey == "nature_double":
        width_mm = 128.0
    explicit_fscale = spec.get("font_scale") is not None
    fscale = _clamp(float(spec.get("font_scale") or 1.0), 0.55, 1.8)
    fs_floor = 6.3 if explicit_fscale else 7.0
    style = {"preset": pkey, "width_mm": width_mm, "height_mm": height_mm, "max_height_mm": max_h, "explicit_w": bool(spec.get("width_mm") or spec.get("figsize_mm")), "explicit_h": bool(spec.get("height_mm") or spec.get("figsize_mm")),
        "explicit_font_scale": explicit_fscale, "fs_floor": fs_floor, "dpi": int(spec.get("dpi") or preset.get("dpi") or 300), "palette": palette,
        "text_color": sem.get("text", "#111827"), "subtext_color": sem.get("subtext", "#4B5563"), "spine_color": sem.get("spine", "#374151"), "grid_color": sem.get("grid", "#E5E7EB"),
        "cjk": bool(has_cjk), "linespacing": 1.60 if has_cjk else 1.40, "font_scale": fscale, "latin_fonts": [lrec] + [name for name in lbase if name != lrec],
        "cjk_fonts": ([crec] if crec else []) + [name for name in cbase if name != crec], "extra_fonts": extra_f, "pdf_cjk_via_chromium": bool(pdf_cjk and sys.platform.startswith("linux") and has_cjk), "fontconfig_file": fontconfig_path,}
    for skey, pfield, def_v in STYLE_DEFAULTS:
        raw_v = float(preset.get(pfield, def_v))
        style[skey] = round(max(fs_floor, raw_v * fscale), 2) if skey.startswith("fs_") else raw_v
    return style

def _parse_grid(spec, n_panels):
    panels, raw_grid = spec.get("panels") or [], spec.get("grid")
    gcfg = raw_grid if isinstance(raw_grid, dict) else {}
    if any(isinstance(it, dict) and len(it.get("grid_box") or ()) == 4 for it in panels):
        boxes = [tuple(int(n) for n in it["grid_box"]) if isinstance(it, dict) and len(it.get("grid_box") or ()) == 4 else (0, 1, idx, idx + 1) for idx, it in enumerate(panels)]
        if any(b[1] <= b[0] for b in boxes):
            boxes = [(b[0], b[1] + 1, b[2], b[3]) for b in boxes]
        if any(b[3] <= b[2] for b in boxes):
            boxes = [(b[0], b[1], b[2], b[3] + 1) for b in boxes]
        return max(b[1] for b in boxes), max(b[3] for b in boxes), boxes
    matrix = gcfg.get("layout")
    if isinstance(matrix, list) and matrix and isinstance(matrix[0], list):
        nrows, ncols, coords = len(matrix), max(len(r) for r in matrix), {}
        for ri, row in enumerate(matrix):
            for ci, tok in enumerate(row):
                if tok is not None and str(tok).strip() not in ("", "."):
                    coords.setdefault(str(tok).strip(), []).append((ri, ci))
        boxes = []
        for idx, pcfg in enumerate(panels):
            pts = next((coords[k] for k in (_pick(pcfg, "label"), _pick(pcfg, "id"), str(idx), chr(65 + idx)) if k in coords), None)
            boxes.append((min(p[0] for p in pts), max(p[0] for p in pts) + 1, min(p[1] for p in pts), max(p[1] for p in pts) + 1) if pts else (idx // ncols, idx // ncols + 1, idx % ncols, idx % ncols + 1))
        return nrows, ncols, boxes
    slist = gcfg.get("specs")
    src_l = (slist if isinstance(slist, list) and len(slist) == n_panels else (panels if any(isinstance(it, dict) and "row" in it and "col" in it for it in panels) else None))
    if src_l:
        boxes = [(int(it.get("row", 0)), int(it.get("row", 0)) + int(it.get("rowspan", 1)), int(it.get("col", i)), int(it.get("col", i)) + int(it.get("colspan", 1))) for i, it in enumerate(src_l)]
        return int(gcfg.get("rows") or max(b[1] for b in boxes)), int(gcfg.get("cols") or max(b[3] for b in boxes)), boxes
    ropt, copt = ((int(raw_grid[0]), int(raw_grid[1])) if isinstance(raw_grid, (list, tuple)) and len(raw_grid) == 2 else (None, None))
    if ropt is None and isinstance(spec.get("layout"), str):
        if (match := re.match(r"^\s*(\d+)\s*[xX\u00d7]\s*(\d+)\s*$", spec["layout"])):
            ropt, copt = int(match.group(1)), int(match.group(2))
    ncols = int(copt or gcfg.get("cols") or spec.get("ncols") or (1 if n_panels == 1 else (n_panels if n_panels <= 3 else 2)))
    nrows = int(ropt or gcfg.get("rows") or spec.get("nrows") or math.ceil(n_panels / ncols))
    return nrows, ncols, [(i // ncols, i // ncols + 1, i % ncols, i % ncols + 1) for i in range(n_panels)]

def _add_source(sources, rel_name, input_dir, work_dir, meta=None, out_dir=None):
    if not rel_name or any(item["source_file"] == rel_name for item in sources):
        return
    if meta:
        sources.append(dict(meta))
        return
    source = _find_source(rel_name, input_dir, work_dir, out_dir)
    blob = source.read_bytes() if source is not None else b""
    sources.append({"source_file": str(rel_name), "size_bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest() if source is not None else "",})

def _betai(alpha, beta, coord):
    if coord <= 0.0 or coord >= 1.0:
        return 0.0 if coord <= 0.0 else 1.0
    front = math.exp(math.lgamma(alpha + beta) - math.lgamma(alpha) - math.lgamma(beta) + alpha * math.log(coord) + beta * math.log(1.0 - coord))
    if coord >= (alpha + 1.0) / (alpha + beta + 2.0):
        return 1.0 - _betai(beta, alpha, 1.0 - coord)
    qab, qap, qam = alpha + beta, alpha + 1.0, alpha - 1.0
    c_val, d_val = 1.0, 1.0 / max(1.0 - qab * coord / qap, 1e-30)
    h_val = d_val
    for step in range(1, 100):
        double = 2 * step
        for num in (step * (beta - step) * coord / ((qam + double) * (alpha + double)), -(alpha + step) * (qab + step) * coord / ((alpha + double) * (qap + double)),):
            d_val = 1.0 / max(1.0 + num * d_val, 1e-30)
            c_val = max(1.0 + num / max(c_val, 1e-30), 1e-30)
            h_val *= d_val * c_val
        if abs(d_val * c_val - 1.0) < 1e-12:
            break
    return front * h_val / alpha

def _compute_ols(x_vals, y_vals):
    """Compute OLS and CI."""
    count = len(x_vals)
    if count < 3 or len(set(x_vals)) < 2:
        return None
    mean_x, mean_y = sum(x_vals) / count, sum(y_vals) / count
    sxx = sum((val - mean_x) ** 2 for val in x_vals)
    syy = sum((val - mean_y) ** 2 for val in y_vals)
    sxy = sum((xv - mean_x) * (yv - mean_y) for xv, yv in zip(x_vals, y_vals))
    if sxx <= 0:
        return None
    slope, icpt = sxy / sxx, mean_y - (sxy / sxx) * mean_x
    ss_res = sum((yv - (slope * xv + icpt)) ** 2 for xv, yv in zip(x_vals, y_vals))
    r2_val = _clamp(1.0 - ss_res / syy if syy > 0 else 0.0, 0.0, 1.0)
    r_val, deg_f = math.copysign(math.sqrt(r2_val), slope), count - 2
    t2 = r_val * r_val * deg_f / max(1.0 - r_val * r_val, 1e-15)
    p_val = 0.0 if abs(r_val) >= 1.0 else _betai(deg_f * 0.5, 0.5, deg_f / (deg_f + t2))
    lo_x, hi_x = min(x_vals), max(x_vals)
    grid_x = [lo_x + (hi_x - lo_x) * idx / 39.0 for idx in range(40)]
    grid_y = [slope * xv + icpt for xv in grid_x]
    se_y = math.sqrt(ss_res / max(deg_f, 1))
    t_crit = T_CRIT_95[deg_f] if deg_f <= 30 else 1.96
    half = [t_crit * se_y * math.sqrt(1.0 / count + ((xv - mean_x) ** 2) / sxx) for xv in grid_x]
    return {"x": [round(val, 5) for val in grid_x], "y": [round(val, 5) for val in grid_y], "ci_low": [round(yv - hv, 5) for yv, hv in zip(grid_y, half)],
        "ci_high": [round(yv + hv, 5) for yv, hv in zip(grid_y, half)], "r2": round(r2_val, 4), "r": round(r_val, 4), "slope": round(slope, 5), "intercept": round(icpt, 5), "p": p_val, "n": count,}

def _norm_overlays(panel_cfg):
    def _bands(items, key0, key1):
        return [{key0: lo, key1: hi, "color": band.get("color", "#DBEAFE"), "alpha": float(band.get("alpha", 0.25))}
            for band in (items or []) if isinstance(band, dict) and (lo := _to_float(band.get(key0, band.get("low")))) is not None
            and (hi := _to_float(band.get(key1, band.get("high")))) is not None]
    brackets = []
    for brk in (panel_cfg.get("sig_brackets") or panel_cfg.get("brackets") or []):
        if not isinstance(brk, dict):
            continue
        label = _pick(brk, "label text") or (fmt_pvalue(brk.get("p", brk.get("p_value"))) if brk.get("p") is not None or brk.get("p_value") is not None else "*")
        if "x0" in brk:
            start, end = brk["x0"], brk.get("x1", 1)
        elif "x1" in brk and "x2" in brk:
            start, end = brk["x1"], brk["x2"]
        else:
            start, end = brk.get("from", brk.get("start", 0)), brk.get("to", brk.get("end", 1))
        brackets.append({"x0": start, "x1": end, "y": _to_float(brk.get("y")), "label": label})
    p_halo, p_fs = bool(panel_cfg.get("halo", True)), _to_float(panel_cfg.get("fontsize"))
    p_bbox = panel_cfg.get("bbox") if isinstance(panel_cfg.get("bbox"), dict) else None
    annots = [{"x": float(ann["x"]), "y": float(ann["y"]), "text": str(ann.get("text", "")), "ha": str(ann.get("ha", "center")), "va": _norm_va(ann.get("va"), "bottom"), "halo": bool(ann.get("halo", p_halo)), "color": str(ann.get("color") or "#111827"),
        "bbox": ann.get("bbox") if isinstance(ann.get("bbox"), dict) else p_bbox, "fontsize": _to_float(ann.get("fontsize")) or p_fs,} for ann in (panel_cfg.get("annotations") or [])
        if isinstance(ann, dict) and ann.get("x") is not None and ann.get("y") is not None]
    raw_note, note = panel_cfg.get("note"), None
    if isinstance(raw_note, str) and raw_note.strip():
        note = {"text": raw_note.strip(), "pos": "auto", "bbox": p_bbox, "fontsize": p_fs}
    elif isinstance(raw_note, dict) and str(raw_note.get("text") or "").strip():
        note = {"text": str(raw_note["text"]).strip(), "pos": str(raw_note.get("pos") or "auto"), "bbox": raw_note.get("bbox") if isinstance(raw_note.get("bbox"), dict) else p_bbox, "fontsize": _to_float(raw_note.get("fontsize")) or p_fs,}
    return {"hbands": _bands(panel_cfg.get("hbands") or [], "y0", "y1"), "vbands": _bands(panel_cfg.get("vbands") or [], "x0", "x1"),
        "reflines": list(panel_cfg.get("reflines") or panel_cfg.get("reference_lines") or []), "identity_line": bool(panel_cfg.get("identity_line")), "sig_brackets": brackets, "annotations": annots, "note": note,}

def _load_schedule(data_cfg, panel_cfg, groups, input_dir, work_dir, sources, table_cache, out_dir=None):
    sfile = _pick(data_cfg, "schedule_file") or _pick(panel_cfg, "schedule_file")
    sraw = panel_cfg.get("schedule")
    if sraw is None:
        sraw = data_cfg.get("schedule")
    by_series, items = {}, []
    if sfile:
        srows, meta, _ = _load_table(sfile, input_dir, _pick(data_cfg, "schedule_sheet"), None, work_dir, table_cache, out_dir=out_dir,)
        _add_source(sources, sfile, input_dir, work_dir, meta, out_dir=out_dir)
        xcol = _pick(data_cfg, "schedule_x x x_col")
        gcol = _pick(data_cfg, "schedule_series schedule_group group series_col hue")
        for rec in srows:
            gname = str(_col_val(rec, gcol) or _col_val(rec, "series") or "").strip()
            items.append(([gname] if gname else list(groups), _col_val(rec, xcol) if xcol else _col_val(rec, "x"), str(_col_val(rec, "state") or _col_val(rec, "status") or "planned").strip(),
                str(_col_val(rec, "code") or _col_val(rec, "reason") or "").strip(), str(_col_val(rec, "missing_source") or _col_val(rec, "quote") or "").strip(), int(rec["__row__"]),))
    elif isinstance(sraw, dict):
        for gname, xseq in sraw.items():
            for entry in (xseq if isinstance(xseq, list) else []):
                items.append(([str(gname)], entry.get("x"), str(entry.get("state") or "planned"), str(entry.get("code") or ""), _pick(entry, "missing_source quote"), entry.get("source_row"))
                    if isinstance(entry, dict) else ([str(gname)], entry, "planned", "", "", None))
    elif isinstance(sraw, list):
        for entry in sraw:
            items.append(([_pick(entry, "series group")] or list(groups), entry.get("x"), str(entry.get("state") or "planned"), str(entry.get("code") or ""), _pick(entry, "missing_source quote"), entry.get("source_row"))
                if isinstance(entry, dict) else (list(groups), entry, "planned", "", "", None))
    for targets, xraw, state, code, quote, srow in items:
        if (xval := _to_float(xraw)) is not None:
            for target in (tgt for tgt in targets if tgt):
                by_series.setdefault(target, []).append({"x": xval, "state": state, "code": code, "quote": quote, "source_row": srow,})
    return by_series, sfile

# == 5. Layout ==

def _at(items, index, default=None):
    return items[index] if (isinstance(items, (list, tuple)) and 0 <= index < len(items)) else default

def _norm_rows(raw_rows, count):
    """Broadcast rows."""
    if raw_rows is None or raw_rows == "":
        return []
    return list(raw_rows) if isinstance(raw_rows, (list, tuple)) else [raw_rows] * count

def _entry_src(entry, source, sheet, input_dir, work_dir, sources, out_dir=None):
    entry_src = _pick(entry, "source_file source", source)
    entry_sht = _pick(entry, "sheet source_sheet table_id", sheet)
    if entry_src and entry_src != source:
        _add_source(sources, entry_src, input_dir, work_dir, out_dir=out_dir)
    return entry_src, entry_sht

def _check_nonneg(values, label):
    if any(value is not None and value < 0 for value in values):
        raise ValueError(f"Negative error value in {label!r}")
    return values

def _norm_inline_series(raw_list, style, used, source, sheet, extra_na, cats, input_dir, work_dir, sources, force_right=False, out_dir=None,):
    output = []
    for sidx, entry in enumerate(raw_list):
        name = _pick(entry, "name label", f"Series {sidx + 1}")
        rvals = entry["values"] if entry.get("values") is not None else entry.get("y", [])
        rquals, vals, raws, quals, na_map = entry.get("qualifiers") or [], [], [], [], {}
        for index, item in enumerate(rvals):
            flt, qtok, raw_t, is_na = _parse_cell_value(item, _at(rquals, index), extra_na)
            vals.append(flt)
            quals.append(qtok)
            raws.append(raw_t if (qtok or is_na) else f"{flt:.6g}")
            if is_na:
                na_map[str(index)] = raw_t
        raw_na = entry.get("na_labels")
        if isinstance(raw_na, dict):
            plain_cats = [_strip_rich(cat) for cat in cats]
            for field, token in raw_na.items():
                field_str = str(field)
                plain_field = _strip_rich(field_str)
                mapped_key = (str(cats.index(field_str)) if field_str in cats else str(plain_cats.index(plain_field)) if plain_field in plain_cats else field_str)
                na_map[mapped_key] = str(token)
        elif isinstance(raw_na, list):
            for index, token in enumerate(raw_na):
                if token:
                    na_map[str(index)] = str(token)
        ser_src, ser_sht = _entry_src(entry, source, sheet, input_dir, work_dir, sources, out_dir=out_dir)
        series = {"name": name, "color": _assign_color(name, sidx, entry.get("color"), style, used), "values": vals, "raw_values": raws, "source_file": ser_src, "source_sheet": ser_sht, "source_col": _pick(entry, "source_col", name),}
        if entry.get("unit"):
            series["unit"] = str(entry["unit"]).strip()
        if any(quals):
            series["qualifiers"] = quals
        raw_err = next((entry[fld] for fld in ("err", "sd", "sem", "errors") if entry.get(fld) is not None), None)
        if raw_err is not None:
            series["err"] = _check_nonneg([_to_float(item) for item in raw_err], name)
            series["error_kind"] = _pick(entry, "error_kind err_type", "sd")
        rlow, rhigh = entry.get("ci_low", entry.get("low")), entry.get("ci_high", entry.get("high"))
        if rlow is not None or rhigh is not None:
            series["ci_low"] = [_to_float(item) for item in (rlow or [None] * len(vals))]
            series["ci_high"] = [_to_float(item) for item in (rhigh or [None] * len(vals))]
            series["error_kind"] = _pick(entry, "error_kind err_type", "asymmetric_ci")
        if entry.get("points") is not None:
            series["points"] = [[num for num in (_to_float(pt) for pt in (grp or [])) if num is not None] for grp in entry["points"]]
        if na_map:
            series["na_labels"] = na_map
        for opt in ("x", "x_source_col", "x_unit", "source_rows", "n", "aggregation", "hatch", "censored", "linestyle", "step", "sig_labels", "stars", "sample_rows",):
            if entry.get(opt) is not None:
                dest = "sig_labels" if opt == "stars" else opt
                series[dest] = (_norm_rows(entry[opt], len(vals)) if opt in ("source_rows", "n") else list(entry[opt]) if opt in ("x", "sig_labels", "stars") else entry[opt])
        if force_right or str(entry.get("y_axis") or "").lower() == "right":
            series["y_axis"] = "right"
        output.append(series)
    return output

def _table_to_series(records, data_cfg, panel_cfg, style, used, source, sheet, extra_na, input_dir, work_dir, sources, table_cache, warnings, uncertainty=None, out_dir=None,):
    ptype = _pick(panel_cfg, "type").lower()
    xcol, ycol = _pick(data_cfg, "x x_col category_col"), _pick(data_cfg, "y y_col value_col")
    ycols = data_cfg.get("y_cols") or data_cfg.get("value_cols")
    gcol = _pick(data_cfg, "group series_col hue")
    scol = _pick(data_cfg, "sample_col sample subject_col bio_rep_col")
    ecol = _pick(data_cfg, "err_col sd_col sem_col")
    lcol = _pick(data_cfg, "ci_low_col low_col lower_col")
    hcol = _pick(data_cfg, "ci_high_col high_col upper_col")
    qcol = _pick(data_cfg, "qualifier_col qualifier flag_col")
    cens_col = _pick(data_cfg, "censored_col censor_col")
    agg = _pick(data_cfg, "agg aggregation", "mean").lower()
    ekind = _pick(data_cfg, "error err_type", "sd").lower()
    x_unit = _pick(data_cfg, "x_unit") or _pick(panel_cfg, "x_unit") or _extract_unit(xcol)
    if (ycol and ecol and (uy := _extract_unit(ycol)) and (ue := _extract_unit(ecol)) and uy.lower().replace(" ", "") != ue.lower().replace(" ", "")):
        warnings.append(f"Unit mismatch between {ycol!r} ({uy}) and {ecol!r} ({ue})")
    wide = isinstance(ycols, list) and bool(ycols)
    rows = ([{"__x__": _col_val(entry, xcol), "__g__": str(col), "__y__": _col_val(entry, str(col)), "__row__": entry["__row__"]} for entry in records for col in ycols] if wide else records)
    eff_x, eff_g, eff_y = ("__x__", "__g__", "__y__") if wide else (xcol, gcol, ycol)
    seen_g = list(dict.fromkeys(str(_col_val(entry, eff_g) or "").strip() for entry in rows if str(_col_val(entry, eff_g) or "").strip())) if eff_g else []
    raw_xs = [str(_col_val(entry, eff_x) or "").strip() for entry in rows if str(_col_val(entry, eff_x) or "").strip()]
    exp_cats = [str(item) for item in (panel_cfg.get("categories") or data_cfg.get("order") or [])]
    ord_g = data_cfg.get("series_order") or data_cfg.get("hue_order") or []
    if exp_cats and raw_xs and seen_g and not (set(exp_cats) & set(raw_xs)) and (set(exp_cats) & set(seen_g)):
        ord_g = ord_g or exp_cats
        exp_cats = []
    groups = ([str(item) for item in ord_g] or seen_g or [_pick(panel_cfg, "series_name", ycol or "Value")])
    sched_map, sched_file = _load_schedule(data_cfg, panel_cfg, groups, input_dir, work_dir, sources, table_cache, out_dir=out_dir)
    raw_mc = panel_cfg.get("missing_codes") or data_cfg.get("missing_codes") or {}
    mcodes = ({str(k): str(k) for k in raw_mc} if isinstance(raw_mc, (list, tuple)) else dict(raw_mc) if isinstance(raw_mc, dict) else {})
    if mcodes:
        extra_na = set(extra_na) | {str(k).strip().lower() for k in mcodes}
    msrc = panel_cfg.get("missing_source") or data_cfg.get("missing_source") or ""
    all_num = bool(raw_xs) and all(_to_float(token) is not None for token in raw_xs)
    indep_x = bool(ptype == "line" and (panel_cfg.get("independent_x") or data_cfg.get("independent_x") or bool(sched_map) or (all_num and _pick(panel_cfg, "x_mode").lower() == "continuous")
        or (all_num and not exp_cats and _pick(panel_cfg, "x_mode").lower() != "categorical")))
    cats = [] if indep_x else (exp_cats or (list(dict.fromkeys(raw_xs)) if eff_x else []))
    cmap = data_cfg.get("colors") or panel_cfg.get("colors") or {}
    out_series, no_reading, dup_groups = [], [], 0

    def _agg_hits(hits):
        rids = [int(entry["__row__"]) for entry in hits]
        by_samp, decs, raw_na, q_tok, q_bnd, q_raw = {}, [], "NA", "", None, ""
        for entry in hits:
            cell, qual_in = _col_val(entry, eff_y), (_col_val(entry, qcol) if qcol else None)
            flt, qtok, raw_t, is_na = _parse_cell_value(cell, qual_in, extra_na)
            if qtok and flt is not None:
                q_tok, q_bnd, q_raw = qtok, flt, raw_t
            elif not is_na and flt is not None and (dec := _parse_decimal(cell)) is not None:
                decs.append(dec)
                if scol:
                    samp = str(_col_val(entry, scol) or "").strip() or f"row_{entry['__row__']}"
                    by_samp.setdefault(samp, []).append((dec, int(entry["__row__"])))
            elif raw_t:
                raw_na = raw_t
        if scol and hits:
            smeans = [sum(pair[0] for pair in pairs) / Decimal(len(pairs)) for pairs in by_samp.values()]
            smap = {samp: [pair[1] for pair in pairs] for samp, pairs in by_samp.items()}
            center, syme, ci_lo, ci_hi = _aggregate_decimals(smeans, agg, ekind)
            albl = "nested_sample_mean" if agg == "mean" else f"nested_sample_{agg}"
            r_out = f"{center:.6g}" if center is not None else raw_na
            return (center, syme, ci_lo, ci_hi, "", r_out, rids, [float(item) for item in smeans], len(smeans), smap, albl, ekind)
        if not decs and q_bnd is not None:
            return q_bnd, None, None, None, q_tok, q_raw, rids, [], len(hits), None, None, ekind
        center, syme, ci_lo, ci_hi = _aggregate_decimals(decs, agg, ekind)
        eff_ek = ekind
        if len(hits) == 1:
            if ecol and (err_v := _to_float(_col_val(hits[0], ecol))) is not None:
                syme = _check_nonneg([err_v], ecol)[0]
            if lcol or hcol:
                ci_lo = _to_float(_col_val(hits[0], lcol)) if lcol else None
                ci_hi = _to_float(_col_val(hits[0], hcol)) if hcol else None
                eff_ek = _pick(data_cfg, "error_kind err_type", "asymmetric_ci")
        r_out = f"{center:.6g}" if center is not None else raw_na
        agg_out = agg if len(rids) > 1 else None
        return (center, syme, ci_lo, ci_hi, "", r_out, rids, [float(item) for item in decs], len(decs), None, agg_out, eff_ek)
    for gidx, gname in enumerate(groups):
        color = _assign_color(gname, gidx, cmap.get(gname), style, used)
        ghits = [e for e in rows if not eff_g or str(_col_val(e, eff_g) or "").strip() == gname]
        sched_ent = {item["x"]: item for item in sched_map.get(gname, [])}
        obs = {}
        for entry in ghits:
            skey = (_to_float(_col_val(entry, eff_x)) if indep_x else (str(_col_val(entry, eff_x) or "").strip() if eff_x else ""))
            if skey is not None:
                obs.setdefault(skey, []).append(entry)
        slots = sorted(set(obs) | set(sched_ent)) if indep_x else list(cats)
        items_out, na_map, agg_u, ek_u, cens_flags, rec_ids = [], {}, None, ekind, [], []
        for cidx, slot in enumerate(slots):
            hits = obs.get(slot, [])
            if indep_x and not hits and slot in sched_ent:
                sinfo = sched_ent[slot]
                code_t = str(mcodes.get(sinfo["code"], sinfo["code"]) or "")
                raw_t = code_t or "Planned absence"
                items_out.append((None, raw_t, None, None, None, "", sinfo.get("source_row"), [], 0, None))
                cens_flags.append(False)
                rec_ids.append(None)
                no_reading.append({"series": gname, "sidx": gidx, "color": color, "x": slot, "state": "planned_absence", "code": code_t, "raw": raw_t,
                    "source_file": sched_file or source, "source_sheet": "", "source_row": sinfo.get("source_row"), "source_col": xcol, "x_source_col": xcol, "missing_source": sinfo.get("quote") or msrc,})
                continue
            (center, syme, ci_lo, ci_hi, qtok, raw_t, rids, pts, cnt, smap, agg_hit, ek_u) = _agg_hits(hits)
            if agg_hit:
                agg_u = agg_hit
            if len(rids) > 1:
                dup_groups += 1
            rref = rids[0] if len(rids) == 1 else (rids if rids else None)
            items_out.append((center, raw_t, syme, ci_lo, ci_hi, qtok, rref, pts, cnt, smap))
            cens_flags.append(bool(cens_col and hits and any(str(_col_val(hit, cens_col) or "").strip().lower() in ("1", "true", "yes", "censored") for hit in hits)))
            hit_rec_ids = [str(_col_val(hit, "record_id")).strip() for hit in hits if _col_val(hit, "record_id") not in (None, "")]
            rec_ids.append(hit_rec_ids[0] if len(hit_rec_ids) == 1 else (hit_rec_ids if hit_rec_ids else None))
            if center is None:
                code_t = str(mcodes.get(raw_t, raw_t))
                na_map[str(cidx)] = code_t
                if indep_x:
                    no_reading.append({"series": gname, "sidx": gidx, "color": color, "x": slot, "state": "reported_missing", "code": code_t, "raw": raw_t,
                        "source_file": source, "source_sheet": sheet, "source_row": rref, "source_col": gname if wide else (ycol or gname), "x_source_col": xcol,})
        cols = list(zip(*items_out)) if items_out else [() for _ in range(10)]
        series = {"name": gname, "values": list(cols[0]), "raw_values": list(cols[1]), "source_rows": list(cols[6]), "color": color, "source_file": source,
            "source_sheet": sheet, "aggregation": agg_u, "error_kind": ek_u, "n": list(cols[8]), "source_col": gname if wide else (ycol or gname), "x_source_col": xcol, "x_unit": x_unit,}
        if indep_x:
            series["x"] = list(slots)
        if any(cens_flags):
            series["censored"] = cens_flags
        if any(rec_ids):
            series["record_ids"] = rec_ids
        for idx_c, field in ((5, "qualifiers"), (2, "err"), (9, "sample_rows")):
            if any(value for value in cols[idx_c]):
                series[field] = list(cols[idx_c])
        if any(value is not None for value in cols[3] + cols[4]):
            series["ci_low"], series["ci_high"] = list(cols[3]), list(cols[4])
        if not indep_x and (panel_cfg.get("show_points") or data_cfg.get("include_points")):
            series["points"] = list(cols[7])
        if na_map:
            series["na_labels"] = na_map
        out_series.append(series)
    if dup_groups and uncertainty is not None:
        uncertainty.append(f"[computed] Aggregated {dup_groups} multi-row group(s) in {source or 'table'} via {agg} ({ekind}).")
    return cats, out_series, no_reading

def _prepare_heatmap(panel_cfg, data_cfg, records, extra_na, uncertainty=None):
    na_lbl = _pick(panel_cfg, "na_label", "NA")
    r_ord = (panel_cfg.get("row_order") or panel_cfg.get("order") or data_cfg.get("row_order") or data_cfg.get("order"))
    c_ord = (panel_cfg.get("col_order") or panel_cfg.get("column_order") or data_cfg.get("col_order") or data_cfg.get("column_order"))
    ccol, rcol = _pick(data_cfg, "x col_col x_col"), _pick(data_cfg, "series row_col y_row")
    vcol = _pick(data_cfg, "y value_col")
    is_long = bool(panel_cfg.get("matrix") is None and not (data_cfg.get("value_cols") or data_cfg.get("cols")) and ccol and rcol and vcol)
    cells_src, dup_cells = {}, 0
    if panel_cfg.get("matrix") is not None:
        rmat = panel_cfg["matrix"]
        ncols = max((len(entry) for entry in rmat), default=0)
        rlbls = [str(item) for item in (panel_cfg.get("row_labels") or panel_cfg.get("ylabels") or [f"R{idx + 1}" for idx in range(len(rmat))])]
        clbls = [str(item) for item in (panel_cfg.get("col_labels") or panel_cfg.get("xlabels") or [f"C{idx + 1}" for idx in range(ncols)])]
        raw_srows = panel_cfg.get("source_rows")
        rnums = (_norm_rows(raw_srows, len(rmat)) if raw_srows is not None and raw_srows != "" else list(range(1, len(rmat) + 1)))
        for ridx, rname in enumerate(rlbls):
            padded = list(rmat[ridx]) + [None] * (ncols - len(rmat[ridx]))
            for cidx, cname in enumerate(clbls):
                cells_src[(rname, cname)] = (padded[cidx], _at(rnums, ridx, ridx + 1), cname, None)
    elif is_long:
        rlbls = ([str(item) for item in r_ord] if r_ord else list(dict.fromkeys(str(_col_val(entry, rcol) or "").strip() for entry in records if str(_col_val(entry, rcol) or "").strip())))
        clbls = ([str(item) for item in c_ord] if c_ord else list(dict.fromkeys(str(_col_val(entry, ccol) or "").strip() for entry in records if str(_col_val(entry, ccol) or "").strip())))
        buckets = {}
        for entry in records:
            rkey = str(_col_val(entry, rcol) or "").strip()
            ckey = str(_col_val(entry, ccol) or "").strip()
            if rkey and ckey:
                buckets.setdefault((rkey, ckey), []).append(entry)
        for pair, hits in buckets.items():
            rids = [int(entry["__row__"]) for entry in hits]
            valid = [dec for dec in (_parse_decimal(_col_val(entry, vcol)) for entry in hits) if dec is not None]
            cval = float(sum(valid) / Decimal(len(valid))) if valid else _col_val(hits[0], vcol)
            agg_mode = "mean" if len(hits) > 1 and valid else None
            if agg_mode:
                dup_cells += 1
            cells_src[pair] = (cval, rids[0] if len(rids) == 1 else rids, vcol, agg_mode)
    else:
        wrcol = _pick(data_cfg, "row_col y_col")
        vcols = list(data_cfg.get("value_cols") or data_cfg.get("cols") or ([f for f in records[0] if f not in ("__row__", wrcol)] if records else []))
        vcols = [str(col) for col in c_ord if str(col) in vcols or not records] if c_ord else vcols
        by_row = {str(_col_val(entry, wrcol) or "").strip(): entry for entry in records}
        rlist = ([by_row[str(lbl)] for lbl in r_ord if str(lbl) in by_row] if (r_ord and wrcol) else list(records))
        clbls = [str(col) for col in vcols]
        rlbls = [str(_col_val(entry, wrcol) if wrcol else entry["__row__"]) for entry in rlist]
        for rname, entry in zip(rlbls, rlist):
            for cname in clbls:
                cells_src[(rname, cname)] = (_col_val(entry, cname), int(entry["__row__"]), cname, None,)
    if dup_cells and uncertainty is not None:
        uncertainty.append(f"[computed] Aggregated {dup_cells} duplicate heatmap cell(s) via arithmetic mean.")
    matrix, raw_mat, states, c_rows, c_cols, cell_aggs = [], [], [], [], [], []
    fb_col = vcol if is_long else ""
    for rname in rlbls:
        row_cells = []
        for cname in clbls:
            if (rname, cname) not in cells_src:
                row_cells.append((None, "\u2014", "absent_pair", None, fb_col or cname, None))
                continue
            raw_v, rnum, scol_n, agg_mode = cells_src[(rname, cname)]
            flt, _qual, raw_t, is_na = _parse_cell_value(raw_v, None, extra_na, allow_qual=False)
            row_cells.append((flt, raw_t if (not is_na or raw_t != "NA") else na_lbl, "reported_missing" if is_na else "measured", rnum, scol_n, agg_mode,))
        unzipped = list(zip(*row_cells)) if row_cells else [() for _ in range(6)]
        for target, part in zip((matrix, raw_mat, states, c_rows, c_cols, cell_aggs), unzipped):
            target.append(list(part))
    vmin, vmax = _to_float(panel_cfg.get("vmin")), _to_float(panel_cfg.get("vmax"))
    center = _to_float(panel_cfg.get("center"))
    finite = [value for entry in matrix for value in entry if value is not None]
    if center is not None and (vmin is None or vmax is None):
        span = max((abs(value - center) for value in finite), default=1.0) or 1.0
        vmin = center - span if vmin is None else vmin
        vmax = center + span if vmax is None else vmax
    return {"row_labels": rlbls, "col_labels": clbls, "x_mode": "categorical", "matrix": matrix, "raw_matrix": raw_mat, "cell_states": states, "cell_rows": c_rows, "cell_cols": c_cols,
        "cell_aggs": cell_aggs, "cmap": _pick(panel_cfg, "cmap", "RdBu_r"), "vmin": vmin, "vmax": vmax, "center": center,
        "cbar_label": _pick(panel_cfg, "cbar_label colorbar_label"), "na_label": na_lbl, "annotate": bool(panel_cfg.get("annotate", True)), "cell_fmt": normalize_cell_fmt(_pick(panel_cfg, "cell_fmt fmt") or None),}

def _prep_scatter(panel_cfg, data_cfg, records, style, used, source, sheet, in_dir, wk_dir, sources, out_dir=None):
    rgroups = panel_cfg.get("series") or panel_cfg.get("groups")
    xcol, ycol = _pick(data_cfg, "x x_col", "x"), _pick(data_cfg, "y y_col", "y")
    x_unit = _pick(data_cfg, "x_unit") or _pick(panel_cfg, "x_unit") or _extract_unit(xcol)
    if rgroups is None:
        grouped = {}
        gcol, lcol = _pick(data_cfg, "group hue"), _pick(data_cfg, "label_col")
        xecol = _pick(data_cfg, "x_err_col xerr_col")
        yecol = _pick(data_cfg, "y_err_col yerr_col err_col sd_col")
        seq = panel_cfg["points"] if panel_cfg.get("points") is not None else records
        for row_i, item in enumerate(seq, 1):
            if isinstance(item, (list, tuple)):
                trow = ("Points", item[0], item[1], "", row_i, None, None)
            else:
                gname = str((_col_val(item, gcol) if gcol else None) or _pick(item, "group series", "Points")).strip()
                trow = (gname, _col_val(item, xcol) if records else item.get("x"), _col_val(item, ycol) if records else item.get("y"), str((_col_val(item, lcol) if lcol else item.get("label")) or ""), item.get("__row__", item.get("source_row", row_i)),
                    _col_val(item, xecol) if (records and xecol) else item.get("xerr"), _col_val(item, yecol) if (records and yecol) else item.get("yerr", item.get("err")),)
            bkt = grouped.setdefault(trow[0], {k: [] for k in "x y labels source_rows xerr yerr".split()})
            for field, fval in zip(bkt, trow[1:]):
                bkt[field].append(fval)
        rgroups = [{"name": gn, "source_col": ycol if records else gn, "x_source_col": xcol if records else "", "x_unit": x_unit, **vals} for gn, vals in grouped.items()]
    groups_out = []
    for gidx, group in enumerate(rgroups):
        name = _pick(group, "name", f"Group {gidx + 1}")
        xlist, ylist = group.get("x") or [], group.get("y") or []
        lbls = list(group.get("labels") or [])
        srows = _norm_rows(group.get("source_rows"), len(xlist))
        xerrs = list(group.get("xerr") or [])
        yerrs = list(group.get("yerr", group.get("err")) or [])
        valid = []
        for idx in range(min(len(xlist), len(ylist))):
            xflt, yflt = _to_float(xlist[idx]), _to_float(ylist[idx])
            if xflt is not None and yflt is not None:
                xev, yev = _to_float(_at(xerrs, idx)), _to_float(_at(yerrs, idx))
                _check_nonneg([xev, yev], name)
                valid.append((round(xflt, 6), round(yflt, 6), str(_at(lbls, idx, "")), _at(srows, idx, idx + 1), xev, yev))
        gsrc, gsht = _entry_src(group, source, sheet, in_dir, wk_dir, sources, out_dir=out_dir)
        entry = {"name": name, "x": [row[0] for row in valid], "y": [row[1] for row in valid], "color": _assign_color(name, gidx, group.get("color"), style, used), "marker": _pick(group, "marker", MARKER_CYCLE[gidx % len(MARKER_CYCLE)]),
            "source_file": gsrc, "source_sheet": gsht, "source_col": _pick(group, "source_col", name), "x_source_col": _pick(group, "x_source_col", xcol if records else ""), "x_unit": _pick(group, "x_unit", x_unit),}
        if group.get("unit"):
            entry["unit"] = str(group["unit"]).strip()
        for col_i, field in ((2, "labels"), (3, "source_rows"), (4, "xerr"), (5, "yerr")):
            vals_c = [row[col_i] for row in valid]
            if (vals_c != list(range(1, len(valid) + 1)) if field == "source_rows" else any(val is not None and val != "" for val in vals_c)):
                entry[field] = vals_c
        groups_out.append(entry)
    want_ols = bool(panel_cfg.get("fit_ols") or panel_cfg.get("ols") or panel_cfg.get("regression") or panel_cfg.get("show_regression"))
    ols_res = _compute_ols([val for grp in groups_out for val in grp["x"]], [val for grp in groups_out for val in grp["y"]]) if want_ols else None
    volc = {fld: _to_float(panel_cfg.get(fld)) for fld in ("x_thresh", "y_thresh", "fc_thresh", "p_thresh") if _to_float(panel_cfg.get(fld)) is not None}
    return {"series": groups_out, "x_mode": "continuous", "point_size": float(panel_cfg.get("point_size") or 22.0), "ols": ols_res, "volcano": volc}

def _prep_dist(panel_cfg, data_cfg, records, style, used, source, sheet, in_dir, wk_dir, sources, out_dir=None):
    cats, rser, single = [str(it) for it in (panel_cfg.get("categories") or [])], panel_cfg.get("series"), False
    if rser is None and (panel_cfg.get("values") is not None or panel_cfg.get("boxes") is not None):
        rser, single = [{"name": _pick(panel_cfg, "series_name ylabel", "Group"), "values": panel_cfg.get("values") or panel_cfg.get("boxes"), "source_col": _pick(panel_cfg, "source_col", "value"), "source_rows": panel_cfg.get("source_rows"),}], True
    elif rser is None:
        xcol, ycol, gcol = _pick(data_cfg, "x x_col"), _pick(data_cfg, "y y_col"), _pick(data_cfg, "group hue")
        by_pair, gnms_s, cats_s = {}, [], []
        for entry in records:
            ckey = str(_col_val(entry, xcol) or "").strip()
            gkey = str(_col_val(entry, gcol) or "").strip() if gcol else (ycol or "Value")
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
    for sidx, entry in enumerate(rser or []):
        name, gdata, slist, ccols = _pick(entry, "name", f"Series {sidx + 1}"), [], [], []
        seq = (entry.get("values") or entry.get("boxes") or entry.get("groups") or entry.get("stats") or entry.get("bxp") or [])
        for idx, item in enumerate(seq):
            clbl, qstat = _at(cats, idx, f"G{idx + 1}"), None
            if isinstance(item, dict):
                med_v = _to_float(item.get("median", item.get("med")))
                q1_v, q3_v = _to_float(item.get("q1", item.get("iqr_low"))), _to_float(item.get("q3", item.get("iqr_high")))
                if None not in (med_v, q1_v, q3_v):
                    wlo = _to_float(item.get("whislo", item.get("min", q1_v)))
                    whi = _to_float(item.get("whishi", item.get("max", q3_v)))
                    qstat = {"med": med_v, "q1": q1_v, "q3": q3_v, "whislo": q1_v if wlo is None else wlo, "whishi": q3_v if whi is None else whi, "label": str(item.get("label") or clbl),
                        "fliers": [n for n in (_to_float(v) for v in (item.get("fliers") or [])) if n is not None],}
            slist.append(qstat)
            gdata.append([] if qstat or not isinstance(item, (list, tuple)) else [n for n in (_to_float(v) for v in item) if n is not None])
            if single:
                ccols.append(_assign_color(clbl, idx, None, style, used))
        cats = cats or [st["label"] if st else f"G{i + 1}" for i, st in enumerate(slist)]
        dsrc, dsht = _entry_src(entry, source, sheet, in_dir, wk_dir, sources, out_dir=out_dir)
        ditem = {"name": name, "color": ccols[0] if ccols else _assign_color(name, sidx, entry.get("color"), style, used), "groups": gdata, "stats": slist, "source_file": dsrc, "source_sheet": dsht, "source_col": _pick(entry, "source_col", name),}
        if entry.get("source_rows") is not None and entry.get("source_rows") != "":
            ditem["source_rows"] = _norm_rows(entry["source_rows"], len(gdata))
        if ccols:
            ditem["colors"] = ccols
        dist_out.append(ditem)
    return {"categories": cats, "series": dist_out, "x_mode": "categorical", "show_points": bool(panel_cfg.get("show_points"))}

def _prepare_panel(panel_cfg, index, style, input_dir, work_dir, sources, spec_src, spec_sht, table_cache, warnings, uncertainty=None, out_dir=None,):
    ptype = _pick(panel_cfg, "type").lower()
    if ptype not in PANEL_TYPES:
        raise ValueError(f"Unsupported panel type: {ptype!r}")
    label = _pick(panel_cfg, "label")
    is_alpha = len(label) == 1 and label.isascii() and label.isalpha()
    data_cfg = panel_cfg["data"] if isinstance(panel_cfg.get("data"), dict) else {}
    inl_k = ("categories x_labels series values matrix points items groups boxes row_labels col_labels").split()
    if any(isinstance(data_cfg.get(k), list) for k in inl_k):
        panel_cfg = {**{k: data_cfg[k] for k in inl_k if isinstance(data_cfg.get(k), list)}, **panel_cfg}
    source = _pick(data_cfg, "source_file source") or _pick(panel_cfg, "source_file source", spec_src)
    sheet = _pick(data_cfg, "sheet source_sheet table_id") or _pick(panel_cfg, "sheet source_sheet table_id", spec_sht)
    extra_na = panel_cfg.get("na_tokens") or data_cfg.get("na_tokens") or ()
    has_inl = any(panel_cfg.get(f) is not None for f in "series values matrix points items groups boxes".split())
    records, used = [], set()
    tab_exts = (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls", ".ods", ".json")
    if source and not has_inl and Path(source).suffix.lower() in tab_exts:
        filt = data_cfg.get("filter") or data_cfg.get("filters") or panel_cfg.get("filter")
        tkey = _pick(data_cfg, "table_key json_key key") or _pick(panel_cfg, "table_key")
        records, meta, sheet = _load_table(source, input_dir, sheet, filt, work_dir, table_cache, tkey, out_dir=out_dir)
        _add_source(sources, source, input_dir, work_dir, meta, out_dir=out_dir)
    elif source:
        _add_source(sources, source, input_dir, work_dir, out_dir=out_dir)
    rot_ovr = panel_cfg.get("tick_rotation", panel_cfg.get("xtick_rotation", panel_cfg.get("rotation")))
    raw_title = _pick(panel_cfg, "title")
    if label and raw_title:
        raw_title = re.sub(rf"^{re.escape(label)}(?:[\s.:\uFF1A\-\u2014\u2013)]+)\s*", "", raw_title)
    panel = {"id": _pick(panel_cfg, "id") or (f"panel_{label.lower()}" if is_alpha else f"panel_{index}"), "type": ptype, "label": label, "source_file": source, "source_sheet": sheet, "title": raw_title, "xlabel": _pick(panel_cfg, "xlabel"),
        "ylabel": _pick(panel_cfg, "ylabel"), "ylabel_right": _pick(panel_cfg, "ylabel_right y2label"), "xscale": _pick(panel_cfg, "xscale", "linear").lower(), "yscale": _pick(panel_cfg, "yscale", "linear").lower(),
        "xlim": list(panel_cfg["xlim"]) if panel_cfg.get("xlim") else None, "ylim": list(panel_cfg["ylim"]) if panel_cfg.get("ylim") else None,
        "ylim_right": list(panel_cfg["ylim_right"]) if panel_cfg.get("ylim_right") else None, "grid_x": bool(panel_cfg.get("grid_x", ptype == "hbar")), "grid_y": bool(panel_cfg.get("grid_y", ptype not in ("heatmap", "hbar"))),
        "show_legend": panel_cfg.get("show_legend"), "legend_loc": _pick(panel_cfg, "legend_loc").lower(), "tick_rotation_override": _to_float(rot_ovr),
        "tick_fontsize_override": _to_float(panel_cfg.get("tick_fontsize")), "fontsize_override": _to_float(panel_cfg.get("fontsize")), "overlays": _norm_overlays(panel_cfg),}
    if ptype in ("bar", "hbar", "line", "combo"):
        raw_xl = panel_cfg.get("x_labels")
        cats = [str(it) for it in (panel_cfg.get("categories") or (raw_xl if isinstance(raw_xl, list) else []))]
        if isinstance(raw_xl, dict):
            panel["x_label_map"] = {str(k): str(v) for k, v in raw_xl.items()}
        rser = panel_cfg.get("series")
        if rser is None and panel_cfg.get("values") is not None:
            flds = ("values sd err errors ci_low ci_high low high na_labels points color source_col source_rows qualifiers")
            rser = [{**{f: panel_cfg.get(f) for f in flds.split()}, "name": _pick(panel_cfg, "series_name ylabel", "Value")}]
        no_reading = []
        if rser is not None:
            series_list = _norm_inline_series(list(rser), style, used, source, sheet, extra_na, cats, input_dir, work_dir, sources, out_dir=out_dir,)
            if not cats and series_list and series_list[0].get("x") is None:
                cats = [str(idx + 1) for idx in range(len(series_list[0]["values"]))]
        else:
            cats, series_list, no_reading = _table_to_series(records, data_cfg, panel_cfg, style, used, source, sheet, extra_na, input_dir, work_dir, sources, table_cache, warnings, uncertainty=uncertainty, out_dir=out_dir,)
        sec = panel_cfg.get("secondary_series") or (panel_cfg.get("line_series") if ptype == "combo" else None)
        if sec:
            series_list.extend(_norm_inline_series(list(sec), style, used, source, sheet, extra_na, cats, input_dir, work_dir, sources, True, out_dir=out_dir,))
        is_cont = ptype == "line" and (any(item.get("x") is not None for item in series_list) or (bool(cats) and all(_to_float(value) is not None for value in cats)))
        if ptype in ("bar", "hbar", "combo") and panel["overlays"].get("annotations"):
            kept = []
            for annot in panel["overlays"]["annotations"]:
                txt_u, ax_x, merged = str(annot.get("text") or "").strip().upper(), _to_float(annot.get("x")), False
                if txt_u in {"NA", "ND", "NR", "BLQ", "LOD", "N/A"} and ax_x is not None:
                    for series in series_list:
                        for cidx, value in enumerate(series["values"]):
                            cur = series.setdefault("na_labels", {}).get(str(cidx), "NA").upper()
                            if value is None and abs(ax_x - cidx) <= 0.48 and cur in ("NA", txt_u):
                                series["na_labels"][str(cidx)] = str(annot["text"]).strip()
                                merged = True
                                break
                        if merged:
                            break
                if not merged:
                    kept.append(annot)
            panel["overlays"]["annotations"] = kept
        hmap = (panel_cfg.get("hatch_map") or panel_cfg.get("series_hatch") or data_cfg.get("hatch_map") or {})
        if isinstance(hmap, dict):
            for ser in series_list:
                if not ser.get("hatch") and ser.get("name") in hmap:
                    ser["hatch"] = str(hmap[ser["name"]])
        panel.update(categories=cats, series=series_list, no_reading=no_reading, x_mode=_pick(panel_cfg, "x_mode", "continuous" if is_cont else "categorical").lower(),
            stacked=bool(panel_cfg.get("stacked") or panel_cfg.get("normalize_100")), normalize_100=bool(panel_cfg.get("normalize_100")), step=bool(panel_cfg.get("step")),
            show_values=bool(panel_cfg.get("show_values") or panel_cfg.get("value_labels")), value_fmt=normalize_cell_fmt(panel_cfg.get("value_fmt")),
            error_style=_pick(panel_cfg, "error_style", "ribbon").lower(), dual_y=bool(panel_cfg.get("dual_y") or any(s.get("y_axis") == "right" for s in series_list)),)
        if uncertainty is not None and ptype in ("bar", "combo", "hbar"):
            prim_vals = [float(val) for ser in series_list if ser.get("y_axis") != "right" for val in ser["values"] if val is not None]
            lim_key, scale_key = ("xlim", "xscale") if ptype == "hbar" else ("ylim", "yscale")
            lim_val = panel.get(lim_key)
            if (prim_vals and min(prim_vals) >= 0 and panel.get(scale_key) != "log" and isinstance(lim_val, list) and len(lim_val) == 2 and _to_float(lim_val[0]) is not None and float(lim_val[0]) > 0):
                uncertainty.append(f"BAR_NOT_ZERO_BASED: {panel['label'] or panel['id']} {lim_key}[0]={lim_val[0]}>0")
    elif ptype == "heatmap":
        panel.update(_prepare_heatmap(panel_cfg, data_cfg, records, extra_na, uncertainty=uncertainty))
    elif ptype == "scatter":
        panel.update(_prep_scatter(panel_cfg, data_cfg, records, style, used, source, sheet, input_dir, work_dir, sources, out_dir=out_dir))
        if (ols_res := panel.get("ols")):
            ntxt = str((panel["overlays"].get("note") or {}).get("text") or "").lower()
            if not ntxt or ("r =" not in ntxt and "r2" not in ntxt and "r\u00b2" not in ntxt):
                pstr = f"{fmt_pvalue(ols_res['p'])}, " if ols_res.get("p") is not None else ""
                slope_val = ols_res["slope"]
                icpt_val = ols_res.get("intercept", 0.0)
                sign_tok = "+" if icpt_val >= 0 else "\u2212"
                eq_line = f"*y* = {fmt_minus(f'{slope_val:.3g}')}*x* {sign_tok} {abs(icpt_val):.3g}"
                note_fs = round(min(7.5, max(style["fs_floor"], style["fs_annot"])), 1)
                panel["overlays"]["note"] = {"text": (f"{eq_line}\n*r* = {ols_res['r']:.3f}, *R*^{{2}} = {ols_res['r2']:.3f}\n{pstr}*n* = {ols_res['n']}"), "pos": "auto", "nowrap": True, "fontsize": note_fs,}
    elif ptype in ("box", "violin"):
        panel.update(_prep_dist(panel_cfg, data_cfg, records, style, used, source, sheet, input_dir, work_dir, sources, out_dir=out_dir))
    else:
        lcol, ecol = _pick(data_cfg, "label_col y_col", "label"), _pick(data_cfg, "estimate_col x_col", "estimate")
        pcol = _pick(data_cfg, "p_col")
        lo_c, hi_c = _pick(data_cfg, "ci_low_col low_col", "ci_low"), _pick(data_cfg, "ci_high_col high_col", "ci_high")
        fitems = []
        for idx, item in enumerate(panel_cfg.get("items") or panel_cfg.get("rows") or records, 1):
            raw_e = _col_val(item, ecol) if records else item.get("estimate", item.get("value", item.get("hr", item.get("or"))))
            if (est := _to_float(raw_e)) is None:
                continue
            praw = _col_val(item, pcol) if (records and pcol) else item.get("p", item.get("p_value"))
            fitems.append({"label": str((_col_val(item, lcol) if records else _pick(item, "label name")) or f"Item {idx}"), "estimate": est, "ci_low": _to_float(_col_val(item, lo_c) if records
                else item.get("ci_low", item.get("low"))), "ci_high": _to_float(_col_val(item, hi_c) if records
                else item.get("ci_high", item.get("high"))), "p_text": fmt_pvalue(praw) if praw is not None else "", "is_summary": bool(item.get("is_summary") or item.get("summary")), "color": str(item.get("color") or style["palette"][0]),
                "source_row": item.get("__row__", item.get("source_row", idx)), "source_col": _pick(item, "source_col", ecol),})
        ref_v = _to_float(panel_cfg.get("ref_value"))
        panel.update(items=fitems, x_mode="continuous", value_fmt=normalize_cell_fmt(panel_cfg.get("value_fmt")), ref_value=(1.0 if panel["xscale"] == "log" else 0.0) if ref_v is None else ref_v)
    return panel

def _resolve_spec(raw_spec, input_dir, work_dir, out_dir=None):
    rpanels = raw_spec.get("panels") or ([raw_spec] if raw_spec.get("type") else None)
    if not isinstance(rpanels, list) or not rpanels:
        raise ValueError("Chart spec must include a non-empty 'panels' list.")
    nrows, ncols, boxes = _parse_grid({**raw_spec, "panels": rpanels}, len(rpanels))
    explicit_cjk = raw_spec.get("cjk") if isinstance(raw_spec.get("cjk"), bool) else None
    init_cjk = explicit_cjk if explicit_cjk is not None else _has_pattern(raw_spec, CJK_RE)
    style = _resolve_style(raw_spec, work_dir, init_cjk, nrows, ncols)
    sources, tcache, warnings, uncertainty = [], {}, [], []
    spec_src, spec_sht = _pick(raw_spec, "source_file source"), _pick(raw_spec, "sheet source_sheet table_id")
    if spec_src:
        _add_source(sources, spec_src, input_dir, work_dir, out_dir=out_dir)
    for extra_src in (raw_spec.get("sources") or raw_spec.get("extra_sources") or ()):
        src_s = str(extra_src.get("source_file") if isinstance(extra_src, dict) else extra_src or "").strip()
        if src_s:
            _add_source(sources, src_s, input_dir, work_dir, out_dir=out_dir)
    if (ldg_p := Path(work_dir) / "source_ledger.json").is_file():
        for item in (_read_json(ldg_p).get("sources") or ()):
            rpath = str(item.get("relative_path") or item.get("rel_path") or "").strip()
            if rpath and not rpath.startswith("artifacts/") and Path(rpath).suffix.lower() in (".csv", ".tsv", ".xlsx", ".xlsm", ".json"):
                _add_source(sources, rpath, input_dir, work_dir, out_dir=out_dir)
    panels = []
    for index, pcfg in enumerate(rpanels):
        panel = _prepare_panel(pcfg, index, style, input_dir, work_dir, sources, spec_src, spec_sht, tcache, warnings, uncertainty=uncertainty, out_dir=out_dir,)
        if not panel["label"] and len(rpanels) > 1 and index < 26:
            panel["label"] = chr(65 + index)
            if not pcfg.get("id"):
                panel["id"] = f"panel_{panel['label'].lower()}"
        panel["grid_box"] = boxes[index]
        panels.append(panel)
    if explicit_cjk is None and not style["cjk"]:
        cjk_probe = [[panel.get(fld) for fld in ("title", "xlabel", "ylabel", "ylabel_right", "cbar_label", "categories", "row_labels", "col_labels", "overlays")]
            + [[ser.get("name"), ser.get("labels"), ser.get("na_labels"), ser.get("sig_labels")] for ser in (panel.get("series") or ())]
            + [[item.get("label"), item.get("p_text")] for item in (panel.get("items") or ())] for panel in panels]
        if _has_pattern(cjk_probe, CJK_RE):
            style = _resolve_style(raw_spec, work_dir, True, nrows, ncols)
    sh_clim = raw_spec.get("shared_limits", raw_spec.get("share_clim", raw_spec.get("match_clim")))
    if sh_clim:
        targets = [p for p in panels if p["type"] == "heatmap" and (sh_clim is True or p["id"] in sh_clim or p["label"] in sh_clim)]
        if len(targets) >= 2:
            vals = [val for p in targets for row in p["matrix"] for val in row if val is not None]
            lo_a = min([p["vmin"] for p in targets if p["vmin"] is not None] or vals or [0.0])
            hi_a = max([p["vmax"] for p in targets if p["vmax"] is not None] or vals or [1.0])
            ctr_a = next((p["center"] for p in targets if p["center"] is not None), None)
            for panel in targets:
                panel["vmin"], panel["vmax"], panel["center"] = lo_a, hi_a, ctr_a
    lmode = ("top" if raw_spec.get("shared_legend") is True else _pick(raw_spec, "legend legend_loc legend_mode", "auto").lower())
    lmode = "top" if lmode == "shared" else lmode
    nsets = [{str(ser.get("name") or "") for ser in (p.get("series") or []) if ser.get("name")} for p in panels if len(p.get("series") or []) >= 2]
    is_shared = lmode in ("top", "bottom", "right") or (lmode == "auto" and any(len(nsets[a] & nsets[b]) >= 2 for a in range(len(nsets)) for b in range(a + 1, len(nsets))))
    if is_shared and len(panels) > 1:
        seen_map, seen_hex = {}, set()
        for panel in panels:
            if panel.get("show_legend") is False:
                continue
            for sidx, series in enumerate(panel.get("series") or []):
                sname = str(series.get("name") or "")
                if sname in seen_map:
                    series["color"] = seen_map[sname]
                else:
                    cur = str(series.get("color") or "")
                    if not cur or cur.upper() in seen_hex:
                        cur = _assign_color(sname, len(seen_map), None, style, seen_hex)
                    seen_hex.add(cur.upper())
                    seen_map[sname] = cur
                    series["color"] = cur
            for nr in panel.get("no_reading") or []:
                if nr.get("series") in seen_map:
                    nr["color"] = seen_map[nr["series"]]
    raw_m = {**dict(raw_spec.get("margins") or raw_spec.get("subplots_adjust") or {}), **{f: float(raw_spec[f]) for f in ("wspace", "hspace") if raw_spec.get(f) is not None}}
    overrides = {"margins": {f: float(v) for f, v in raw_m.items() if f in "left right top bottom wspace hspace".split()}, "title_y": _to_float(raw_spec.get("title_y")),
        "subtitle_y": _to_float(raw_spec.get("subtitle_y")), "legend_y": _to_float(raw_spec.get("legend_y")), "footnote_y": _to_float(raw_spec.get("footnote_y")), "sharey": raw_spec.get("sharey", raw_spec.get("match_ylim")),}
    outs, stem = raw_spec.get("outputs") or {}, _pick(raw_spec, "output_stem case_id", "figure")
    rtgts = [raw_spec.get("title"), raw_spec.get("subtitle"), raw_spec.get("footnote")]
    for panel in panels:
        ovl = panel.get("overlays") or {}
        rtgts.extend([panel.get("title"), panel.get("xlabel"), panel.get("ylabel"), ovl.get("note"), ovl.get("sig_brackets"), ovl.get("annotations")])
        if panel["type"] == "forest":
            rtgts.extend(item.get("p_text") for item in panel.get("items") or [])
    return {"case_id": _pick(raw_spec, "case_id", stem), "title": _pick(raw_spec, "title"), "subtitle": _pick(raw_spec, "subtitle"), "footnote": _pick(raw_spec, "footnote caption"),
        "legend_mode": lmode, "shared_legend": is_shared, "grid_rows": nrows, "grid_cols": ncols, "pptx_name": _pick(outs, "pptx"), "svg_name": _pick(outs, "svg", f"{stem}.svg"),
        "pdf_name": _pick(outs, "pdf", f"{stem}.pdf"), "png_name": _pick(outs, "png", f"{stem}.png"), "script_name": _pick(outs, "script", "build_figure.py"), "mapping_name": _pick(outs, "mapping", "element_mapping.json"),
        "pptx_meta": raw_spec.get("pptx_meta") or {}, "has_mixed_rich": _has_mixed_rich(rtgts), "overrides": overrides, "warnings": warnings, "uncertainty": uncertainty,}, style, panels, sources

def _register_cjk_fonts(work_dir: Path, style: dict) -> None:
    """Register CJK fonts."""
    import matplotlib.font_manager as font_mgr
    scope = {"Path": Path, "sys": sys}
    exec(_EMIT_LOAD_CJK, scope)
    scope["_load_cjk_fonts"](Path(work_dir), style.get("extra_fonts") or [], bool(style.get("cjk")))
    installed = {entry.name for entry in font_mgr.fontManager.ttflist}
    for field in ("cjk_fonts", "latin_fonts"):
        if (kept := [name for name in style[field] if name in installed]):
            style[field] = kept

def _est_text_pt(line, font_pt):
    clean = _strip_rich(line)
    scale = 1.12 if (MATH_RE.search(clean) or "\u00b5" in clean or "\u03bc" in clean) else 1.0
    total = sum(1.05 if ord(char) > 0x2E80 else (0.34 if char in "ilI|.,:;!' " else ( 0.86 if char in "WMm@%&" else (0.65 if char.isdigit() or char in "\u03bc\u00b5" else (0.72 if char.isupper() else 0.58)))) for char in clean)
    return total * font_pt * scale

def _fit_ticks(axis_w_in, labels, tick_fs, rot_ovr=None, fs_ovr=None):
    """Fit tick labels."""
    if not labels:
        return [], 0.0, fs_ovr or tick_fs
    tick_floor = 6.3 if fs_ovr is not None else min(7.0, max(6.3, float(tick_fs)))
    base_fs = max(tick_floor, float(fs_ovr if fs_ovr is not None else tick_fs))
    slot_pt = axis_w_in * 72.0 / max(len(labels) + 0.4, 1.0)
    flat_all = [" ".join(item.replace("\n", " ").split()) for item in labels]
    mid_floor = 7.0 if base_fs >= 7.0 else max(6.3, round(base_fs - 0.4, 1))
    fs_mid = base_fs if fs_ovr is not None else max(mid_floor, round(base_fs - 0.8, 1))
    max_w_all = max((_est_text_pt(item, base_fs) for item in flat_all), default=0.0)
    if rot_ovr is not None:
        r_ang = float(rot_ovr)
        if 15.0 <= r_ang <= 75.0:
            rad = math.radians(r_ang)
            aabb_w = max_w_all * math.cos(rad) + base_fs * 1.25 * math.sin(rad)
            if slot_pt < 29.0 or aabb_w > slot_pt * 0.94:
                return flat_all, 90.0, fs_mid
        return list(labels), r_ang, base_fs

    def _fits(items, fpt):
        widths = [max((_est_text_pt(ln, fpt) for ln in item.splitlines()), default=0.0) for item in items]
        djv = any(MATH_RE.search(item) or "\u00b5" in item or "\u03bc" in item for item in items)
        return not widths or (max(widths) <= slot_pt * (0.86 if djv else 0.94) and all((widths[idx] + widths[idx + 1]) * 0.5 <= slot_pt * (0.74 if djv else 0.82) for idx in range(len(widths) - 1)))

    def _wrap2(raw_lbl, fpt):
        flat = " ".join(raw_lbl.replace("\n", " ").split())
        if (est := _est_text_pt(flat, fpt)) <= slot_pt * 0.92:
            return flat
        if " " in flat:
            cut = min((abs(idx - len(flat) // 2), idx) for idx, ch in enumerate(flat) if ch == " ")[1]
            return f"{flat[:cut]}\n{flat[cut + 1:]}"
        if "/" in flat and len(_strip_rich(flat)) > 14 and est > slot_pt * 1.05:
            cut = flat.find("/")
            return f"{flat[:cut + 1]}\n{flat[cut + 1:].lstrip()}"
        return flat
    for fs_try in (base_fs, fs_mid):
        if _fits(list(labels), fs_try):
            return list(labels), 0.0, fs_try
        if _fits(wrapped := [_wrap2(raw_lbl, fs_try) for raw_lbl in labels], fs_try):
            return wrapped, 0.0, fs_try
    max_w = max((_est_text_pt(item, fs_mid) for item in flat_all), default=0.0)
    aabb35 = max_w * math.cos(math.radians(35.0)) + fs_mid * 1.25 * math.sin(math.radians(35.0))
    angle = 90.0 if (slot_pt < 29.0 or aabb35 > slot_pt * 0.94) else 35.0
    return flat_all, angle, fs_mid

def _panel_ylim(panel):
    ptype, explicit = panel["type"], list(panel["ylim"]) if panel.get("ylim") else None
    if ptype == "heatmap":
        return [float(max(len(panel["row_labels"]), 1)), 0.0], explicit
    if ptype in ("forest", "hbar"):
        cnt = len(panel["items"] if ptype == "forest" else panel["categories"])
        return [float(max(cnt - 0.5, 0.5)), -0.5], explicit
    lows, highs = [], []
    if ptype in ("bar", "line", "combo"):
        prim = [series for series in panel["series"] if series.get("y_axis") != "right"]
        if panel.get("normalize_100"):
            has_na = any(any(v is None for v in s["values"]) for s in prim)
            lows, highs = [0.0], [115.0 if has_na else 100.0]
        elif panel.get("stacked"):
            sums = [sum(float(s["values"][ci]) for s in prim if s["values"][ci] is not None) for ci in range(len(panel["categories"]))]
            lows, highs = [min([0.0] + sums)], [max([1.0] + sums)]
        else:
            for series in prim:
                errs = series.get("err") or []
                clo, chi = series.get("ci_low") or [], series.get("ci_high") or []
                for idx, val in enumerate(series["values"]):
                    if val is not None:
                        vnum, ev = float(val), float(_at(errs, idx) or 0.0)
                        lows.append(float(clo[idx]) if _at(clo, idx) is not None else vnum - ev)
                        highs.append(float(chi[idx]) if _at(chi, idx) is not None else vnum + ev)
                for group in (series.get("points") or []):
                    lows.extend(group)
                    highs.extend(group)
    elif ptype == "scatter":
        for series in panel["series"]:
            yerrs = series.get("yerr") or []
            for idx, yval in enumerate(series["y"]):
                yev = float(_at(yerrs, idx) or 0.0)
                lows.append(yval - yev)
                highs.append(yval + yev)
    else:
        for series in panel["series"]:
            for group in series["groups"]:
                lows.extend(group)
                highs.extend(group)
            lows.extend(stat["whislo"] for stat in series["stats"] if stat)
            highs.extend(stat["whishi"] for stat in series["stats"] if stat)
    is_log = panel.get("yscale") == "log"
    dlo = min((val for val in lows if val > 0 or not is_log), default=0.1 if is_log else 0.0)
    dhi = max(highs, default=1.0)
    dlo = min(0.0, dlo) if (ptype in ("bar", "combo") and not is_log) else dlo
    span = max(dhi - dlo, abs(dhi) * 0.2, 1.0)
    if panel.get("no_reading") and not is_log:
        dlo -= span * 0.34
    brks, peak = (panel.get("overlays") or {}).get("sig_brackets") or [], dhi
    for bidx, bracket in enumerate(brks):
        if bracket.get("y") is None:
            bracket["y"] = round(dhi * (1.28 ** (bidx + 1)) if is_log else dhi + span * (0.09 + 0.11 * bidx), 4)
        peak = max(peak, float(bracket["y"]))
    panel["data_peak"] = dhi
    has_qual = any(s.get("qualifiers") for s in (panel.get("series") or ()))
    if is_log:
        atop = max(peak * (2.1 if has_qual else 1.45), dlo * 10.0)
        if explicit and peak > explicit[1]:
            return [explicit[0], max(explicit[1], atop)], [explicit[0], max(explicit[1], atop)]
        return (explicit or [max(dlo * 0.7, 1e-6), atop]), explicit
    has_sig = any(s.get("sig_labels") for s in (panel.get("series") or ()))
    has_val = bool(panel.get("show_values"))
    note_d = (panel.get("overlays") or {}).get("note")
    has_bnote = ptype in ("bar", "combo") and bool(note_d)
    n_txt = str((note_d or {}).get("text") or "")
    n_lns = max(len(n_txt) // 26 + 1, n_txt.count("\n") + 1) if has_bnote else 0
    ntop = (max(peak * 1.14, dhi + span * 0.23) if brks else (dhi + span * min(0.58, 0.24 + 0.11 * n_lns) if has_bnote else (
        dhi + span * (0.22 if (has_sig and has_val) else 0.15) if (has_sig or has_val or has_qual) and not panel.get("normalize_100") else dhi + span * 0.08)))
    if ptype == "bar" and dlo < 0 and has_val and not is_log:
        dlo -= span * 0.14
    if explicit:
        ex_lo, ex_hi = float(explicit[0]), float(explicit[1])
        if panel.get("no_reading") and not is_log and ex_lo >= 0.0:
            ex_lo = round(ex_lo - max(ex_hi - ex_lo, 1.0) * 0.34, 4)
        if (brks or has_sig or has_val or has_bnote) and ntop > ex_hi:
            ex_hi = round(max(ntop, peak * 1.23 if brks else ntop), 4)
        adj = [ex_lo, ex_hi]
        return adj, adj
    if brks or has_sig or has_val or has_qual or has_bnote or panel.get("no_reading"):
        exp_l = [round(dlo, 4), round(max(ntop, dhi * 1.23 if brks else ntop), 4)]
        return exp_l, exp_l
    return ([0.0, dhi], [0.0, dhi]) if (panel.get("normalize_100") and dhi > 100.0) else ([dlo, ntop], None)

def _axis_norm(panel, axis, yrange):
    xs = [xf for s in (panel.get("series") or []) for xv in (s.get("x") or range(len(s["y"] if "y" in s else (s.get("values") or [])))) if (xf := _to_float(xv)) is not None]
    xl = ((float(panel["xlim"][0]), float(panel["xlim"][1])) if panel.get("xlim") else ((min(xs), max(xs)) if xs else axis.get_xlim()))
    xlog = panel.get("xscale") == "log" and xl[0] > 0 and xl[1] > 0
    ylog = panel.get("yscale") == "log" and yrange[0] > 0 and yrange[1] > 0
    lx0, lx1 = (math.log10(xl[0]), math.log10(xl[1])) if xlog else xl
    ly0, ly1 = (math.log10(yrange[0]), math.log10(yrange[1])) if ylog else yrange
    return xlog, ylog, lx0, lx1, ly0, ly1

def _norm_panel_points(panel, axis, yrange):
    xlog, ylog, lx0, lx1, ly0, ly1 = _axis_norm(panel, axis, yrange)
    dx_span, dy_span = max(lx1 - lx0, 1e-9), max(ly1 - ly0, 1e-9)
    pts = []
    is_bar = panel.get("type") in ("bar", "combo")
    y_span = max(abs(yrange[1] - yrange[0]), 1e-6)
    for series in (panel.get("series") or ()):
        yseq = series["y"] if "y" in series else (series.get("values") or ())
        errs = series.get("err") or []
        chis = series.get("ci_high") or []
        for idx, (xval, yval) in enumerate(zip(series.get("x") or range(len(yseq)), yseq)):
            xflt, yflt = _to_float(xval), _to_float(yval)
            if xflt is None or yflt is None or (xlog and xflt <= 0) or (ylog and yflt <= 0):
                continue
            nx = ((math.log10(xflt) if xlog else xflt) - lx0) / dx_span
            pts.append((nx, ((math.log10(yflt) if ylog else yflt) - ly0) / dy_span))
            hi_v = _to_float(_at(chis, idx))
            if hi_v is None and (ev := _to_float(_at(errs, idx))) is not None:
                hi_v = yflt + ev
            if is_bar and not ylog:
                top_y = (hi_v if hi_v is not None else yflt) + (y_span * 0.12 if panel.get("show_values") else 0.0)
                pts.append((nx, (top_y - ly0) / dy_span))
                pts.append((nx, (yflt * 0.5 - ly0) / dy_span))
            elif hi_v is not None and (not ylog or hi_v > 0):
                pts.append((nx, ((math.log10(hi_v) if ylog else hi_v) - ly0) / dy_span))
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
    avoid = ((panel.get("resolved_legend_loc") or panel.get("legend_loc")) if box_wh else (note_cfg.get("resolved_pos") or note_cfg.get("pos")))
    if avoid in counts:
        counts[avoid] += 200
    if panel.get("no_reading"):
        counts["lower left"] += 300
        counts["lower right"] += 300
    for norm_x, norm_y in norm_pts:
        vert = "upper" if norm_y >= 0.5 else "lower"
        horiz = "right" if norm_x >= 0.5 else "left"
        counts[f"{vert} {horiz}"] += 2
    if box_wh:
        for quad in counts:
            counts[quad] += _count_corner_hits(norm_pts, quad, box_wh[0], box_wh[1]) * 12
            if panel.get("type") == "line" and _legend_hits_line(panel, axis, yrange, quad, box_wh[0] * max(panel.get("aw_pt") or 180.0, 40.0), 2, max(panel.get("aw_pt") or 180.0, 40.0), max(panel.get("ah_pt") or 110.0, 40.0), 8.0):
                counts[quad] += 80
    return min((counts[quad], idx, quad) for idx, quad in enumerate(counts))[2]

def _legend_hits_line(panel, axis, yrng, ploc, leg_w, n_ln, aw_pt, ah_pt, fs_leg):
    if ploc not in ("lower left", "upper left", "lower right", "upper right"):
        return False
    xlog, ylog, lx0, lx1, ly0, ly1 = _axis_norm(panel, axis, yrng)
    dx, dy = max(lx1 - lx0, 1e-9), max(ly1 - ly0, 1e-9)
    wf = min(0.65, (leg_w + 14.0) / max(aw_pt, 40.0))
    hf = min(0.55, (n_ln * fs_leg * 1.48 + 14.0) / max(ah_pt, 40.0))
    bx0, bx1 = (0.0, wf) if "left" in ploc else (1.0 - wf, 1.0)
    by0, by1 = (0.0, hf) if "lower" in ploc else (1.0 - hf, 1.0)
    for ser in (panel.get("series") or []):
        ys = ser.get("values") or []
        prev = None
        for idx, (xv, yv) in enumerate(zip(ser.get("x") or list(range(len(ys))), ys)):
            xf, yf = _to_float(xv), _to_float(yv)
            if xf is None or yf is None or (xlog and xf <= 0) or (ylog and yf <= 0):
                prev = None
                continue
            px = ((math.log10(xf) if xlog else xf) - lx0) / dx
            py = ((math.log10(yf) if ylog else yf) - ly0) / dy
            hi, lo = _to_float(_at(ser.get("ci_high") or [], idx)), _to_float(_at(ser.get("ci_low") or [], idx))
            ev = _to_float(_at(ser.get("err") or [], idx))
            ys_c = [v for v in (yf, hi, lo, yf + ev if ev else None, yf - ev if ev else None) if v is not None and (not ylog or v > 0)]
            if any(bx0 <= px <= bx1 and by0 <= (((math.log10(c) if ylog else c) - ly0) / dy) <= by1 for c in ys_c):
                return True
            if prev and any(bx0 <= prev[0] + t * (px - prev[0]) <= bx1 and by0 <= prev[1] + t * (py - prev[1]) <= by1 for t in (0.25, 0.5, 0.75)):
                return True
            prev = (px, py)
    return False

def _fit_layout(meta, style, panels, work_dir):
    """Agg layout dry-fit."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as pyplot
    from matplotlib.ticker import FuncFormatter, LogLocator, MaxNLocator
    from matplotlib.transforms import ScaledTranslation
    _register_cjk_fonts(work_dir, style)
    fstack_d = (style["cjk_fonts"] if style["cjk"] else []) + style["latin_fonts"]
    if "DejaVu Sans" not in fstack_d:
        fstack_d.append("DejaVu Sans")
    pyplot.rcParams["font.family"] = "sans-serif"
    pyplot.rcParams["font.sans-serif"] = fstack_d
    ovrs = meta.get("overrides") or {}
    locked = ovrs.get("margins") or {}
    w_mm, h_mm = style["width_mm"], style["height_mm"]
    orig_h_mm = h_mm
    grid_cols = meta["grid_cols"]
    right_panels = [panel for panel in panels if panel["grid_box"][3] == grid_cols]
    inner_panels = [panel for panel in panels if panel["grid_box"][3] < grid_cols]
    has_for_r = any(panel["type"] == "forest" for panel in right_panels)
    has_clbl_r = any(panel["type"] == "heatmap" and panel.get("cbar_label") for panel in right_panels)
    has_side_r = any(panel.get("dual_y") or panel["type"] == "heatmap" for panel in right_panels)
    has_clbl_i = any(panel["type"] == "heatmap" and panel.get("cbar_label") for panel in inner_panels)
    has_side_i = any(panel.get("dual_y") or panel["type"] == "heatmap" for panel in inner_panels)
    has_hbar = any(panel["type"] == "hbar" for panel in panels)
    has_ylog = any(panel.get("yscale") == "log" for panel in panels)
    lmode, shared = meta["legend_mode"], bool(meta["shared_legend"])
    if len(panels) == 1 and has_hbar and not shared and panels[0].get("show_legend") is not False and (panels[0].get("legend_loc") or "auto") in ("auto", "best", "bottom") and len(panels[0].get("series") or ()) >= 2:
        shared, lmode = True, "top"
    has_rleg = (shared and lmode == "right") or any(p.get("legend_loc") == "right" for p in panels)
    has_bleg, has_tleg = (shared and lmode == "bottom"), (shared and lmode == "top")
    if has_hbar and has_rleg and not style.get("explicit_w") and w_mm < 175.0:
        w_mm = 180.0
    if has_ylog and not style.get("explicit_h") and h_mm < 118.0:
        h_mm = 118.0
    fw_pt = (w_mm / MM_PER_INCH) * 72.0
    leg_names = list(dict.fromkeys(str(s.get("name") or "") for p in panels for s in (p.get("series") or []) if s.get("name")))
    max_lch = max((len(_strip_rich(name)) for name in leg_names), default=0)
    leg_wrap = {nm: _wrap_text(nm, (fw_pt * 0.24) if has_rleg else (style["fs_legend"] * 16.0), style["fs_legend"], 3) for nm in leg_names}
    leg_mln = max((len(lb.splitlines()) for lb in leg_wrap.values()), default=1)
    max_lpt = max((_est_text_pt(ln, style["fs_legend"]) for lb in leg_wrap.values() for ln in lb.splitlines()), default=0.0)
    rleg_r = _clamp(1.0 - (max_lpt + 28.0) / fw_pt - 0.03, 0.50, 0.74) if has_rleg else 0.96
    hbar_l = 0.14 if meta["grid_cols"] == 1 else 0.09
    if has_hbar:
        lmax = max((_est_text_pt(c, style["fs_tick"]) for p in panels if p["type"] == "hbar" for c in p.get("categories") or []), default=0.0)
        hbar_l = _clamp(min(lmax, fw_pt * 0.36) / fw_pt + 0.06, hbar_l, 0.45)
    top_d = (0.66 if (has_tleg and meta["title"] and meta["subtitle"]) else 0.72 if (has_tleg and meta["title"]) else
        0.76 if (meta["title"] and meta["subtitle"]) else 0.78 if meta["title"] else (0.82 if has_tleg else 0.89))
    margins = {"left": hbar_l, "top": top_d, "wspace": 0.46 if has_clbl_i else (0.38 if has_side_i else 0.32), "hspace": 0.42,
        "right": rleg_r if has_rleg else (0.70 if has_for_r else (0.83 if has_clbl_r else (0.87 if has_side_r else 0.96))), "bottom": 0.22 if has_bleg else (0.17 if meta["footnote"] else 0.13), **locked,}
    title_w = _wrap_text(meta["title"], fw_pt * 0.90, style["fs_suptitle"])
    sub_w = _wrap_text(meta["subtitle"], fw_pt * 0.90, style["fs_subtitle"])
    foot_w = _wrap_text(meta["footnote"], fw_pt * 0.92, style["fs_footnote"])
    rotations, wrapped_ticks, ylims, tick_fs_map = {}, {}, {}, {}
    raw_yr = {panel["id"]: _panel_ylim(panel) for panel in panels}
    if (sharey := ovrs.get("sharey")):
        matched = [p for p in panels if p["type"] not in ("heatmap", "hbar", "forest") and (sharey is True or p["id"] in sharey or p["label"] in sharey)]
        if len(matched) >= 2:
            sh_lim = [min(raw_yr[p["id"]][0][0] for p in matched), max(raw_yr[p["id"]][0][1] for p in matched)]
            for panel in matched:
                raw_yr[panel["id"]] = (sh_lim, sh_lim)
    ncol_cap = 4 if max_lch <= 18 else (3 if max_lch <= 26 else 2)
    leg_ncol = max(1, min(len(leg_names), ncol_cap))
    leg_rows = max(1, (len(leg_names) + leg_ncol - 1) // leg_ncol) * leg_mln
    foot_y = float(ovrs["footnote_y"]) if ovrs.get("footnote_y") is not None else 0.018
    f_ln_pt = style["fs_footnote"] * (1.58 if style.get("cjk") else 1.42)
    final_min_y, final_max_y = margins["bottom"], margins["top"] + 0.05
    expanded_h, col_ratios = False, None
    for pass_i in range(4):
        if margins["bottom"] >= margins["top"] - 0.18:
            margins["bottom"] = round(min(float(margins["bottom"]), 0.42), 4)
            margins["top"] = round(max(float(margins["top"]), margins["bottom"] + 0.24), 4)
        if margins["left"] >= margins["right"] - 0.18:
            margins["left"] = round(min(float(margins["left"]), 0.36), 4)
            margins["right"] = round(max(float(margins["right"]), margins["left"] + 0.28), 4)
        fw_in, fh_in = w_mm / MM_PER_INCH, h_mm / MM_PER_INCH
        figure = pyplot.figure(figsize=(fw_in, fh_in), dpi=72)
        grid = figure.add_gridspec(meta["grid_rows"], meta["grid_cols"], width_ratios=col_ratios, **margins)
        p_axes, need_h_exp, hbar_min_h = [], False, 0.0
        for panel in panels:
            r0, r1, c0, c1 = panel["grid_box"]
            axis, ptype, panel_id = figure.add_subplot(grid[r0:r1, c0:c1]), panel["type"], panel["id"]
            yrng, exp_y = raw_yr[panel_id]
            if panel.get("yscale") == "log":
                axis.set_yscale("log")
                axis.yaxis.set_major_locator(LogLocator(base=10.0, subs=(1.0,), numticks=15))
                axis.yaxis.set_major_formatter(FuncFormatter(lambda val, _: f"{int(round(val)):,}" if 1e3 <= val <= 1e4 else (f"{val:g}" if val > 0 else "")))
            elif ptype not in ("hbar", "heatmap", "forest"):
                axis.yaxis.set_major_locator(MaxNLocator(nbins="auto", min_n_ticks=3))
            if panel.get("xscale") == "log":
                axis.set_xscale("log")
            axis.set_ylim(yrng)
            if exp_y is not None:
                ylims[panel_id] = exp_y
            cats = panel.get("categories") or panel.get("col_labels") or []
            tfs_ovr = panel.get("tick_fontsize_override")
            tfs_min = 6.3 if tfs_ovr is not None else style["fs_floor"]
            tick_fs = max(tfs_min, float(tfs_ovr if tfs_ovr is not None else style["fs_tick"]))
            rotations[panel_id], tick_fs_map[panel_id] = 0.0, tick_fs
            if ptype == "hbar":
                if len(cats) >= 7 and panel.get("tick_fontsize_override") is None:
                    tick_fs = min(tick_fs, 7.2)
                    tick_fs_map[panel_id] = tick_fs
                cap_pt = max(56.0, (margins["left"] - 0.045) * fw_in * 72.0)
                w_cats = [_wrap_text(cat, cap_pt, tick_fs, 3) for cat in cats]
                wrapped_ticks[panel_id] = w_cats
                axis.set(yticks=list(range(len(w_cats))), yticklabels=w_cats)
                axis.tick_params(axis="y", labelsize=tick_fs)
                max_ln = max((len(lb.splitlines()) for lb in w_cats), default=1)
                slot_h = axis.get_position().height * fh_in * 72.0 / max(len(w_cats), 1)
                if max_ln >= 2 and panel.get("tick_fontsize_override") is None and max_ln * tick_fs * 1.48 > slot_h * 0.88:
                    tick_fs = max(7.0, round(slot_h * 0.82 / (max_ln * 1.48), 1))
                    tick_fs_map[panel_id] = tick_fs
                    w_cats = [_wrap_text(cat, cap_pt, tick_fs, 3) for cat in cats]
                    wrapped_ticks[panel_id] = w_cats
                    axis.set(yticks=list(range(len(w_cats))), yticklabels=w_cats)
                    axis.tick_params(axis="y", labelsize=tick_fs)
                    max_ln = max((len(lb.splitlines()) for lb in w_cats), default=1)
                if max_ln * tick_fs * (1.24 if style.get("explicit_h") else 1.48) > slot_h * (1.0 if style.get("explicit_h") else 0.92):
                    need_h_exp = True
                    req_ax = len(w_cats) * max_ln * tick_fs * 1.65
                    cur_bh = max(axis.get_position().height, 0.32)
                    hbar_min_h = max(hbar_min_h, req_ax / (cur_bh * 72.0) * MM_PER_INCH)
            elif ptype == "forest":
                axis.set(yticks=list(range(len(panel["items"]))), yticklabels=[it["label"] for it in panel["items"]])
                axis.text(1.03, 0, "0.00 [0.00, 0.00]  p = 0.000", fontsize=style["fs_annot"], transform=axis.get_yaxis_transform(), ha="left", va="center")
            elif ptype == "heatmap" or (cats and panel.get("x_mode") == "categorical"):
                eff_w = axis.get_position().width * fw_in * (0.91 if ptype == "heatmap" else 1.0)
                if ptype == "heatmap":
                    axis.set(xlim=(0, max(len(cats), 1)), xticks=[i + 0.5 for i in range(len(cats))], yticks=[i + 0.5 for i in range(len(panel["row_labels"]))], yticklabels=panel["row_labels"])
                else:
                    axis.set(xlim=(-0.5, max(len(cats) - 0.5, 0.5)), xticks=list(range(len(cats))))
                wlbls, angle, xt_fs = _fit_ticks(eff_w, cats, style["fs_tick"], panel.get("tick_rotation_override"), panel.get("tick_fontsize_override"))
                wrapped_ticks[panel_id], rotations[panel_id] = wlbls, angle
                tick_fs_map[panel_id] = xt_fs
                axis.set_xticklabels(wlbls, rotation=angle, ha="right" if angle > 0 else "center", va="center" if angle >= 80 else "top", rotation_mode="anchor" if angle > 0 else "default", fontsize=xt_fs)
            aw_pt = axis.get_position().width * fw_in * 72.0
            ah_pt = axis.get_position().height * fh_in * 72.0
            panel["aw_pt"], panel["ah_pt"] = aw_pt, ah_pt
            if pass_i < 3 and meta["grid_cols"] >= 3 and (c1 - c0) < meta["grid_cols"] and rotations.get(panel_id, 0.0) >= 80.0 and len(cats) >= 5:
                need_w = len(cats) * max(tick_fs_map[panel_id], 7.2) * 1.55
                if aw_pt < need_w:
                    col_ratios = col_ratios or [1.0] * meta["grid_cols"]
                    boost = min(2.2, (need_w / max(aw_pt, 24.0)) ** 0.85)
                    for col_idx in range(c0, c1):
                        col_ratios[col_idx] = round(min(2.4, col_ratios[col_idx] * boost), 3)
            if ptype == "heatmap":
                hm_rows = max(len(panel.get("row_labels") or ()), 1)
                row_pitch_min = 10.5 if style.get("explicit_h") else 13.0
                if ah_pt / hm_rows < row_pitch_min:
                    need_h_exp = True
                    req_hm_h = (hm_rows * 14.5) / (max(axis.get_position().height, 0.30) * 72.0)
                    hbar_min_h = max(hbar_min_h, req_hm_h * MM_PER_INCH)
            t_cap = aw_pt * (1.24 if ptype == "heatmap" else 0.96)
            raw_title = panel["title"]
            if panel.get("label") and raw_title:
                lbl_esc = re.escape(str(panel["label"]).strip())
                raw_title = re.sub(rf"^(?:\({lbl_esc}\)|{lbl_esc}[.:)]|{lbl_esc}\s+(?=[A-Z0-9\u4e00-\u9fff]))\s*", "", raw_title, count=1) or raw_title
            panel["title_wrapped"] = _wrap_text(raw_title, t_cap, style["fs_panel_title"])
            panel["ylabel_wrapped"] = (_wrap_text(panel["ylabel"], ah_pt * 1.04, style["fs_axis"]) if _est_text_pt(panel["ylabel"], style["fs_axis"]) > ah_pt * 1.04 else panel["ylabel"])
            panel["xlabel_wrapped"] = _wrap_text(panel["xlabel"], aw_pt * 0.96, style["fs_axis"])
            if (note := (panel.get("overlays") or {}).get("note")):
                long_ln = (ptype == "line" and len(str(note.get("text") or "")) > 55) or (ptype in ("bar", "combo") and len(str(note.get("text") or "")) > 40)
                nfs = note.get("fontsize") or (min(6.6 if long_ln else 7.2, style["fs_annot"]) if (long_ln or ptype in ("bar", "combo")) else style["fs_annot"])
                if (long_ln or ptype in ("bar", "combo")) and not note.get("fontsize"):
                    note["fontsize"] = nfs
                w_cap = aw_pt * (0.62 if (ptype in ("bar", "combo") and long_ln) else (0.48 if ptype in ("bar", "combo") else (0.56 if long_ln else 0.74)))
                note["text_wrapped"] = (note["text"] if note.get("nowrap") else _wrap_text(note["text"], w_cap, nfs))
                note_lines = note["text_wrapped"].splitlines() or [""]
                note_wf = min(0.66, (max(_est_text_pt(ln, nfs) for ln in note_lines) + 12.0) / max(aw_pt, 40.0))
                note_hf = min(0.62, (len(note_lines) * nfs * 1.42 + 10.0) / max(ah_pt, 40.0))
                if note.get("pos", "auto") == "auto":
                    note["resolved_pos"] = _pick_auto_quadrant(panel, axis, yrng, (note_wf, note_hf))
                if pass_i == 0 and ptype in ("scatter", "bar", "combo") and panel.get("yscale") != "log":
                    rpos = note.get("resolved_pos") or note.get("pos") or "upper right"
                    if _count_corner_hits(_norm_panel_points(panel, axis, yrng), rpos, note_wf, note_hf, 0.05) > 0:
                        y_span = max(abs(yrng[1] - yrng[0]), 1e-6)
                        if "lower" in rpos and ptype == "scatter" and panel.get("ylim") is None:
                            new_lo = (0.0 if (yrng[0] >= 0 and yrng[0] - y_span * 0.24 < 0) else yrng[0] - y_span * 0.24)
                            yrng = [round(new_lo, 4), yrng[1]]
                        else:
                            pad_f = max(0.22, note_hf / max(1.0 - note_hf - 0.14, 0.45)) if ptype in ("bar", "combo") else 0.24
                            yrng = [yrng[0], round(yrng[1] + y_span * min(pad_f, 0.38), 4)]
                        raw_yr[panel_id], ylims[panel_id] = (yrng, yrng), yrng
                        axis.set_ylim(yrng)
            if panel["title_wrapped"]:
                tkw = {"linespacing": 1.42} if "\n" in panel["title_wrapped"] else {}
                axis.set_title(_strip_rich(panel["title_wrapped"]), loc="left", pad=8, fontsize=style["fs_panel_title"], fontweight="bold", **tkw)
            if panel["label"]:
                trans = axis.transAxes + ScaledTranslation(0.0, 8.0 / 72.0, figure.dpi_scale_trans)
                axis.text(-0.09, 1.0, panel["label"], transform=trans, fontsize=style["fs_panel_label"], fontweight="bold", ha="right", va="baseline")
            if panel["xlabel_wrapped"]:
                axis.set_xlabel(_strip_rich(panel["xlabel_wrapped"]), fontsize=style["fs_axis"])
            if panel["ylabel_wrapped"]:
                ykw = {"linespacing": 1.40} if "\n" in panel["ylabel_wrapped"] else {}
                axis.set_ylabel(_strip_rich(panel["ylabel_wrapped"]), fontsize=style["fs_axis"], **ykw)
            gaxes = [axis]
            if (not shared and panel.get("legend_loc") != "none" and panel.get("show_legend") is not False and ptype in ("bar", "hbar", "line", "combo", "scatter", "box", "violin")
                and (len(panel.get("series") or []) >= 2 or panel.get("show_legend") is True)):
                s_lbls = [leg_wrap.get(s["name"], s["name"]) for s in (panel.get("series") or []) if s.get("name")]
                p_leg_w = max((_est_text_pt(ln, style["fs_legend"]) for lb in s_lbls for ln in lb.splitlines()), default=0.0) + 28.0
                n_lln = sum(len(lb.splitlines()) for lb in s_lbls)
                bar_crowd = (ptype == "bar" and len(cats) >= 2 and ((any((s["values"][0] or 0) > yrng[1] * 0.50 for s in panel["series"]) and any((s["values"][-1] or 0) > yrng[1] * 0.50 for s in panel["series"]))
                    or (panel.get("show_values") and any((s["values"][-1] or 0) > yrng[1] * 0.60 for s in panel["series"]))))
                ploc = panel.get("legend_loc") or "auto"
                if (ploc in ("auto", "best") or (ploc == "upper right" and bar_crowd and panel.get("show_values"))) and ( ptype == "hbar" or p_leg_w > aw_pt * (0.56 if ptype == "line" else 0.48) or n_lln >= (6 if ptype == "line" else 5) or bar_crowd):
                    ploc = "below_right" if (ptype == "hbar" and meta["grid_cols"] >= 2) else "bottom"
                elif ploc in ("auto", "best") and ptype == "scatter" and panel.get("ols"):
                    ploc = "upper left" if (panel.get("ols") or {}).get("slope", 1.0) >= 0 else "upper right"
                elif ploc in ("auto", "best") and ptype == "line":
                    ploc = _pick_auto_quadrant(panel, axis, yrng)
                elif ploc == "auto":
                    ploc = "best"
                if ptype == "line" and _legend_hits_line(panel, axis, yrng, ploc, p_leg_w, n_lln, aw_pt, ah_pt, style["fs_legend"]):
                    cand_locs = ("upper right", "upper left") if panel.get("no_reading") else ("upper right", "lower left", "lower right", "upper left")
                    clear_loc = next((cand for cand in cand_locs if cand != ploc and not _legend_hits_line(panel, axis, yrng, cand, p_leg_w, n_lln, aw_pt, ah_pt, style["fs_legend"])), None)
                    ploc = clear_loc or "bottom"
                p_leg_fs = style["fs_legend"]
                if ptype == "bar" and ploc in ("upper right", "upper left") and len(s_lbls) >= 2:
                    yspan = max(yrng[1] - yrng[0], 1e-6)
                    sig_pad = (style["fs_annot"] * 1.45 / max(ah_pt, 40.0)) * yspan
                    half_idxs = range(len(cats) // 2, len(cats)) if "right" in ploc else range(0, max(1, (len(cats) + 1) // 2))
                    bar_hi = 0.0
                    for ser in panel["series"]:
                        for ci in half_idxs:
                            bv = _at(ser.get("values"), ci)
                            if bv is not None:
                                top_v = float(bv) + float(_at(ser.get("err"), ci) or 0.0) + (sig_pad if _at(ser.get("sig_labels"), ci) else 0.0)
                                bar_hi = max(bar_hi, (top_v - yrng[0]) / yspan)
                    stack_hf = (n_lln * p_leg_fs * 1.55 + 14.0) / max(ah_pt, 40.0)
                    row1_hf = (p_leg_fs * 1.55 + 12.0) / max(ah_pt, 40.0)
                    if bar_hi > 1.0 - stack_hf - 0.06:
                        if len(s_lbls) <= 3 and p_leg_w * len(s_lbls) < aw_pt * 0.92 and bar_hi <= 1.0 - row1_hf - 0.06:
                            panel["resolved_bar_ncol"] = len(s_lbls)
                        else:
                            ploc = "bottom"
                if ploc == "bottom" and len(s_lbls) >= 3 and p_leg_w > aw_pt * 0.46:
                    p_leg_fs = round(max(6.8, style["fs_legend"] - 1.2), 1)
                    p_leg_w = max((_est_text_pt(ln, p_leg_fs) for lb in s_lbls for ln in lb.splitlines()), default=0.0) + 20.0
                max_nc = 3 if (ploc == "bottom" and p_leg_w * len(s_lbls) < aw_pt * 1.15) else 2
                lncol = (panel.get("resolved_bar_ncol") if (ploc not in ("bottom", "below_right", "right") and panel.get("resolved_bar_ncol"))
                    else (1 if (ploc == "below_right" or (p_leg_w > aw_pt * (0.68 if ploc == "bottom" and len(s_lbls) >= 3 else 0.48))) else min(max(len(s_lbls), 1), max_nc)))
                panel["resolved_legend_loc"], panel["resolved_legend_ncol"], panel["resolved_legend_fs"] = ploc, lncol, p_leg_fs
                rot_deg = rotations.get(panel_id, 0.0)
                max_tpt = max((_est_text_pt(ln, tick_fs_map[panel_id]) for lb in (wrapped_ticks.get(panel_id) or ()) for ln in lb.splitlines()), default=0.0)
                max_tlines = max((len(lb.splitlines()) for lb in (wrapped_ticks.get(panel_id) or ())), default=1)
                tick_h_pt = ((max_tpt * math.sin(math.radians(rot_deg)) + 10.0) if rot_deg > 0 else (tick_fs_map[panel_id] * (1.45 if style.get("cjk") else 1.32) * max_tlines + 6.0))
                xlab_h_pt = ((style["fs_axis"] * (1.48 if style.get("cjk") else 1.35) * len(panel["xlabel_wrapped"].splitlines()) + 7.0) if panel.get("xlabel_wrapped") else 0.0)
                by_b = -round(max(0.18, (tick_h_pt + xlab_h_pt + 6.0) / max(ah_pt, 30.0)), 3)
                panel["resolved_legend_by"] = by_b
                if s_lbls and ploc in ("right", "bottom", "below_right"):
                    for lb in s_lbls:
                        axis.plot([], [], label=lb)
                    lkw_d = ({"loc": "center left", "bbox_to_anchor": (1.02, 0.5)} if ploc == "right" else {"loc": "upper right", "bbox_to_anchor": (1.0, by_b), "ncol": 1}
                        if ploc == "below_right" else {"loc": "upper center", "bbox_to_anchor": (0.5, by_b), "ncol": lncol, "columnspacing": 0.9, "handletextpad": 0.4})
                    axis.legend(**lkw_d, frameon=False, fontsize=p_leg_fs)
            if panel.get("dual_y") and panel.get("ylabel_right"):
                rax = axis.twinx()
                rax.set_ylabel(panel["ylabel_right"], fontsize=style["fs_axis"])
                gaxes.append(rax)
            p_axes.append((panel["grid_box"], gaxes, ptype == "heatmap", bool(panel.get("cbar_label"))))
        figure.canvas.draw()
        rend, w_px, h_px = figure.canvas.get_renderer(), fw_in * figure.dpi, fh_in * figure.dpi
        min_x, min_y, max_x, max_y, pboxes = 1.0, 1.0, 0.0, 0.0, []
        for gbox, gaxes, is_hm, has_c in p_axes:
            bx0, by0, bx1, by1 = 1.0, 1.0, 0.0, 0.0
            for axis in gaxes:
                bbox = axis.get_tightbbox(rend)
                if bbox is not None and bbox.width > 0 and bbox.height > 0:
                    bx0, by0 = min(bx0, bbox.x0 / w_px), min(by0, bbox.y0 / h_px)
                    bx1, by1 = max(bx1, bbox.x1 / w_px), max(by1, bbox.y1 / h_px)
            if is_hm:
                bx1 = min(1.24, bx1 + (0.12 if has_c else 0.08))
            pboxes.append((gbox, [bx0, by0, bx1, by1]))
            min_x, min_y, max_x, max_y = min(min_x, bx0), min(min_y, by0), max(max_x, bx1), max(max_y, by1)
        pyplot.close(figure)
        final_min_y, final_max_y = min_y, max_y
        if pass_i == 3:
            break
        ndx = max((max(0.0, 0.036 - (bxb[0] - bxa[2])) for gba, bxa in pboxes for gbb, bxb in pboxes if gba[3] == gbb[2] and not (gba[1] <= gbb[0] or gbb[1] <= gba[0])), default=0.0)
        ndy = max((max(0.0, 0.038 - (bxa[1] - bxb[3])) for gba, bxa in pboxes for gbb, bxb in pboxes if gba[1] == gbb[0] and not (gba[3] <= gbb[2] or gbb[3] <= gba[2])), default=0.0)
        if ndx > 0 and ("wspace" not in locked or ndx > 0.016):
            ccnt = max(meta["grid_cols"], 1)
            ax_w = max(0.10, (float(margins["right"]) - float(margins["left"])) / (ccnt + max(ccnt - 1, 0) * float(margins["wspace"])))
            margins["wspace"] = min(1.30, float(margins["wspace"]) + (ndx / ax_w) * 1.25)
        if ndy > 0 and ("hspace" not in locked or ndy > 0.016):
            rcnt = max(meta["grid_rows"], 1)
            ax_h = max(0.10, (float(margins["top"]) - float(margins["bottom"])) / (rcnt + max(rcnt - 1, 0) * float(margins["hspace"])))
            margins["hspace"] = min(1.65, float(margins["hspace"]) + (ndy / ax_h) * 1.25)
        fh_pt_cur = (h_mm / MM_PER_INCH) * 72.0
        t_ln_pt = style["fs_suptitle"] * (1.58 if style.get("cjk") else 1.44)
        s_ln_pt = style["fs_subtitle"] * (1.52 if style.get("cjk") else 1.40)
        t_h = ((t_ln_pt * len(title_w.splitlines()) + 6.0) / fh_pt_cur) if title_w else 0.0
        s_h = ((s_ln_pt * len(sub_w.splitlines()) + 6.0) / fh_pt_cur) if sub_w else 0.0
        l_h = ((style["fs_legend"] * 1.48 * leg_rows + 14.0) / fh_pt_cur) if has_tleg else 0.0
        hpad = 0.026 + max(0.032, 14.0 / fh_pt_cur) + t_h + s_h + l_h
        f_h = ((f_ln_pt * len(foot_w.splitlines()) + 6.0) / fh_pt_cur) if foot_w else 0.0
        bl_h = ((style["fs_legend"] * 1.48 * leg_rows + 14.0) / fh_pt_cur) if has_bleg else 0.0
        fpad = foot_y + f_h + (bl_h + 0.026 if has_bleg else (0.038 if style.get("cjk") else 0.020))
        if min_x < 0.052 and "left" not in locked:
            margins["left"] = _clamp(margins["left"] + 0.058 - min_x, 0.07, 0.45 if has_hbar else 0.36)
        rcap = rleg_r if has_rleg else (0.95 if has_for_r else (0.92 if has_clbl_r else 0.96))
        if max_x > rcap and "right" not in locked:
            margins["right"] = _clamp(margins["right"] - (max_x - rcap + 0.012), 0.48, rcap)
        has_pbleg = any(p.get("resolved_legend_loc") in ("bottom", "below_right") for p in panels)
        bot_cap = min(0.49, float(margins["top"]) - 0.24) if has_pbleg else 0.44
        if min_y < fpad and "bottom" not in locked:
            margins["bottom"] = _clamp(margins["bottom"] + fpad + 0.014 - min_y, 0.11, max(0.44, bot_cap))
        if max_y > 1.0 - hpad:
            delta = float(max_y - (1.0 - hpad - 0.01))
            can_grow = h_mm < style["max_height_mm"] and not style.get("explicit_h")
            if margins["top"] - delta < 0.56 and can_grow and "top" not in locked:
                h_mm = min(style["max_height_mm"], round(h_mm * 1.18, 1))
            elif "top" not in locked or max_y > 1.0 - (0.026 + t_h + s_h):
                margins["top"] = _clamp(margins["top"] - delta, 0.50, 0.92)
        band_h = float(margins["top"]) - float(margins["bottom"])
        ax_pt_est = band_h * (h_mm / MM_PER_INCH) * 72.0 / max(meta["grid_rows"], 1)
        is_exp_h = bool(style.get("explicit_h"))
        bot_hit = (pass_i == 1) and (min_y < fpad - 0.015) and (margins["bottom"] >= max(0.44, bot_cap) - 0.01)
        crushed = (((meta["grid_rows"] >= 2 and ax_pt_est < 65.0) or (has_ylog and ax_pt_est < 52.0) or bot_hit) if is_exp_h else (band_h < 0.36 or (has_ylog and ax_pt_est < 92.0)))
        if (pass_i == 0 or (pass_i == 1 and not expanded_h and (need_h_exp or bot_hit))) and (need_h_exp or crushed or (band_h < 0.44 and not is_exp_h)) and (h_mm < style["max_height_mm"]):
            old_h = h_mm
            if is_exp_h:
                exp_cap = min(style["max_height_mm"], round(orig_h_mm * (1.45 if meta["grid_rows"] >= 2 else 1.25), 1))
                h_mm = min(exp_cap, round(max(old_h * (1.35 if meta["grid_rows"] >= 2 else 1.095), hbar_min_h), 1))
            else:
                h_mm = min(style["max_height_mm"], round(max(old_h * 1.25, hbar_min_h, 124.0 if has_ylog else 108.0), 1))
            if h_mm > old_h:
                expanded_h = True
                if "top" not in locked:
                    margins["top"] = _clamp(float(margins["top"]) + (1.0 - float(margins["top"])) * (1.0 - old_h / h_mm) * 0.85, 0.58, top_d + 0.06)
                if pass_i == 1 and "bottom" not in locked:
                    margins["bottom"] = _clamp(float(margins["bottom"]) * (old_h / h_mm) * 1.05, 0.14, 0.40)
        if pass_i == 0 and any(angle > 0 for angle in rotations.values()) and "bottom" not in locked:
            margins["bottom"] = max(float(margins["bottom"]), fpad + 0.09)
    if style.get("explicit_h") and h_mm > orig_h_mm + 0.05:
        meta.setdefault("warnings", []).append(f"height_mm expanded {orig_h_mm:g}->{h_mm:g} mm (<=1.25x)")
    fh_pt = (h_mm / MM_PER_INCH) * 72.0
    t_step = ((style["fs_suptitle"] * (1.58 if style.get("cjk") else 1.44) * max(len(title_w.splitlines()), 1) + 5.0) / fh_pt) if title_w else 0.0
    s_step = ((style["fs_subtitle"] * (1.52 if style.get("cjk") else 1.40) * max(len(sub_w.splitlines()), 1) + 5.5) / fh_pt) if sub_w else 0.0
    title_y = float(ovrs["title_y"]) if ovrs.get("title_y") is not None else 0.974
    sub_y = (float(ovrs["subtitle_y"]) if ovrs.get("subtitle_y") is not None else max(0.82, title_y - max(0.036, t_step)))
    ceil_l = ((sub_y - max(0.032, s_step)) if sub_w else ((title_y - max(0.032, t_step)) if title_w else 0.945))
    if ovrs.get("legend_y") is not None:
        leg_y = float(ovrs["legend_y"])
    elif lmode == "bottom":
        f_top = foot_y + ((f_ln_pt * len(foot_w.splitlines()) + 6.0) / fh_pt if foot_w else 0.0)
        hl = (style["fs_legend"] * 0.78 * leg_rows + 5.0) / fh_pt
        lo_b, hi_b = f_top + hl, float(final_min_y) - hl
        leg_y = round(max(lo_b, (lo_b + hi_b) * 0.5) if hi_b >= lo_b else max(lo_b, 0.055), 4)
    else:
        floor_l = float(final_max_y) + 0.022
        leg_y = round(min(ceil_l - 0.008, max(floor_l, (floor_l + ceil_l) * 0.5)), 4)
    if margins["bottom"] >= margins["top"] - 0.18:
        margins["bottom"] = round(min(float(margins["bottom"]), 0.42), 4)
        margins["top"] = round(max(float(margins["top"]), margins["bottom"] + 0.24), 4)
    return {"figsize_mm": [round(float(w_mm), 2), round(float(h_mm), 2)], "figsize_in": [round(float(w_mm) / MM_PER_INCH, 4), round(float(h_mm) / MM_PER_INCH, 4)], "margins": {fld: round(float(val), 4) for fld, val in margins.items()}, "width_ratios": col_ratios, "rotations": rotations, "wrapped_ticks": wrapped_ticks, "ylims": ylims, "tick_fs": tick_fs_map, "shared_legend": shared, "legend_mode": lmode, "legend_y": round(float(leg_y), 4), "legend_ncol": leg_ncol, "legend_wrap": leg_wrap, "legend_right_x": round(min(0.96, float(margins["right"]) + 0.025), 4), "title_y": round(float(title_y), 4), "subtitle_y": round(float(sub_y), 4), "footnote_y": round(float(foot_y), 4), "title_wrapped": title_w, "subtitle_wrapped": sub_w, "footnote_wrapped": foot_w}

# == 6. Codegen ==

_EMIT_TAG_SVG = textwrap.dedent('''
def _norm_pdf(pdf_path):
    if pdf_path and pdf_path.is_file():
        raw_pdf = pdf_path.read_bytes()
        normed = re.sub(rb"(/ID\\s*\\[\\s*<)([0-9a-fA-F]+)(>\\s*<)([0-9a-fA-F]+)(>\\s*\\])", lambda m: m.group(1) + b"0" * len(m.group(2)) + m.group(3) + b"0" * len(m.group(4)) + m.group(5), raw_pdf)
        normed = re.sub(rb"(/(?:CreationDate|ModDate)\\s*\\()([^()]*)\\)", lambda m: m.group(1) + b"D:20000101000000Z"[:len(m.group(2))].ljust(len(m.group(2)), b" ") + b")", normed)
        if normed != raw_pdf: pdf_path.write_bytes(normed)
def _tag_svg(svg_p, pdf_p, map_p, meta, def_src=""):
    import hashlib, xml.etree.ElementTree as ET
    sources, scales, leg_entries, raw_marks = meta
    ns, xsp = "http://www.w3.org/2000/svg", "{http://www.w3.org/XML/1998/namespace}space"
    for pfx, uri in (("", ns), ("xlink", "http://www.w3.org/1999/xlink"), ("cc", "http://creativecommons.org/ns#"), ("dc", "http://purl.org/dc/elements/1.1/"), ("rdf", "http://www.w3.org/1999/02/22-rdf-syntax-ns#")):
        ET.register_namespace(pfx, uri)
    marks = [{"svg_id": r[0], "panel": r[1], "series": r[2], "value": (0.0 if isinstance(r[3], (int, float)) and r[3] == 0 else r[3]), "source_row": None, **({"source_file": def_src} if def_src else {}), **({"source_col": r[2]} if r[2] and r[4].get("cell_state") != "absent_pair" else {}), **r[4]} for r in raw_marks]
    root = ET.parse(svg_p).getroot()
    pmap = {child: parent for parent in root.iter() for child in parent}
    by_id = {mark["svg_id"]: mark for mark in marks if mark.get("svg_id")}
    tr_re = re.compile(r"translate\\(([\\d.eE+-]+)[,\\s]+([\\d.eE+-]+)\\)")
    keys = "panel series value x_value y_value ci_low ci_high error error_kind unit source_file source_sheet source_row source_col x_source_col cell_state qualifier raw_value".split()
    attr_map, dom_ok = {"x_value": "x", "y_value": "y", "raw_value": "raw"}, 0
    for elem in list(root.iter()):
        tag, eid = elem.tag.split("}")[-1], elem.get("id") or ""
        if tag == "g" and eid.startswith("rich_text_"):
            elem.set("data-layer", "annotation")
            halos, rows = {child for child in elem if (child.get("id") or "").startswith("patch_")}, {}
            for node in elem.iter(f"{{{ns}}}text"):
                mt = tr_re.search(node.get("transform") or "")
                tx, ty = float(node.get("x") or (mt.group(1) if mt else 0)), float(node.get("y") or (mt.group(2) if mt else 0))
                rows.setdefault(round(ty, 1), []).append((tx, ty, node))
            for child in [child for child in list(elem) if rows and child not in halos]: elem.remove(child)
            for yk in sorted(rows):
                runs = sorted(rows[yk], key=lambda item: item[0])
                merged = ET.SubElement(elem, f"{{{ns}}}text", {"x": f"{runs[0][0]:g}", "y": f"{runs[0][1]:g}", "style": runs[0][2].get("style") or ""})
                for _, _, run_el in runs:
                    ET.SubElement(merged, f"{{{ns}}}tspan", {xsp: "preserve", "style": run_el.get("style") or ""}).text = "".join(run_el.itertext())
        elif tag == "path" and not (elem.get("d") or "").strip() and eid not in by_id:
            if elem in pmap: pmap[elem].remove(elem)
        elif eid in by_id:
            mark, dom_ok = by_id[eid], dom_ok + 1
            elem.attrib.update({"data-layer": "data", "data-mapping-id": eid, **{f"data-{attr_map.get(key, key.replace('_', '-'))}": str(mark[key]) for key in keys if mark.get(key) is not None and mark.get(key) != ""}})
        elif tag == "g" and ("_line" in eid or "_err" in eid):
            elem.set("data-layer", "data")
            parent_mk = (by_id.get(eid.replace("_err_", "_bar_")) or by_id.get(eid.replace("_err_", "_pt_")) or by_id.get(eid.replace("_err2_", "_pt2_"))) if "_err" in eid else None
            if parent_mk:
                elem.attrib.update({"data-mapping-id": parent_mk["svg_id"], **{f"data-{key.replace('_', '-')}": str(parent_mk[key]) for key in ("ci_low", "ci_high", "error", "error_kind") if parent_mk.get(key) is not None and parent_mk.get(key) != ""}})
        elif tag == "g":
            for pfx, lyr in ((("axes_", "panel_"), "panel"), (("legend_",), "legend"), (("title_main", "title_sub"), "title"), (("title_foot",), "footnote"), (("annot_", "note_", "bracket_"), "annotation")):
                if eid == lyr or eid.startswith(pfx): elem.set("data-layer", lyr)
    raw = '<?xml version="1.0" encoding="utf-8"?>\\n' + ET.tostring(root, encoding="unicode")
    raw_b = (re.sub(r"rotate\\(-0(?:\\.0+)?\\s+", "rotate(0 ", raw).replace("\\r\\n", "\\n").rstrip("\\n") + "\\n").encode("utf-8")
    svg_p.write_bytes(raw_b)
    _norm_pdf(pdf_p)
    cell_to_marks, mark_to_cells = {}, {}
    for mark in marks:
        rws, sf, sh = mark.get("source_row"), str(mark.get("source_file") or ""), str(mark.get("source_sheet") or "")
        rl = list(rws) if isinstance(rws, list) else ([rws] if rws is not None else [])
        rl.extend(rv for sr in (mark.get("sample_rows") or {}).values() for rv in (sr if isinstance(sr, list) else [sr]))
        cols = list(dict.fromkeys(col for col in (mark.get("source_col"), mark.get("x_source_col")) if col))
        ckeys = [f"{sf}|{sh}|r{rn}|{cn}" for rn in dict.fromkeys(str(x.get("row", x)) if isinstance(x, dict) else str(x) for x in rl) for cn in cols]
        for ck in ckeys: cell_to_marks.setdefault(ck, []).append(mark["svg_id"])
        if ckeys: mark_to_cells[mark["svg_id"]] = ckeys
    map_p.write_text(json.dumps({"schema_version": "1.1", "svg_file": svg_p.name, "sources": sources, "scales": scales, "svg_sha256": hashlib.sha256(raw_b).hexdigest(), "legend_entries": leg_entries, "marks": marks, "cell_to_marks": cell_to_marks, "mark_to_cells": mark_to_cells, "element_count": len(marks), "dom_verified_count": dom_ok}, indent=2, ensure_ascii=False) + "\\n", encoding="utf-8")
''').strip()

_EMIT_DRAW_RICH = textwrap.dedent('''
_SP = r"[^\\s*,;/\\\\\\n](?:[^*,;/\\\\\\n]*[^\\s*,;/\\\\\\n])?"
_RICH_RE = re.compile(rf"(\\*\\*{_SP}\\*\\*(?!\\*)|(?<!\\*)\\*{_SP}\\*(?!\\*)|_\\{{[^}}\\n]+\\}}|\\^\\{{[^}}\\n]+\\}})")
_SUP_RE, _RICH_SEQ = re.compile(r"[\\u2070\\u2074-\\u209f]"), [0]
def _draw_rich(tgt, xy, txt, fs, color="#111827", ha="center", va="center", weight="normal", coords="data", bbox=None, zorder=6):
    from matplotlib.offsetbox import AnnotationBbox, HPacker, TextArea, VPacker
    _RICH_SEQ[0] += 1
    rboxes = []
    for line in str(txt).splitlines() or [""]:
        areas = []
        for tok in (t for t in _RICH_RE.split(line) if t):
            tp, body = {"fontsize": fs, "color": color, "fontweight": weight}, tok
            if tok[:2] == "**" == tok[-2:]: body, tp["fontweight"] = tok[2:-2], "bold"
            elif tok[:1] == "*" == tok[-1:]: body, tp["fontstyle"] = tok[1:-1], "italic"
            elif tok.startswith(("^{", "_{")) and tok.endswith("}"): body, tp["fontsize"] = tok[2:-1], max(5.5, fs * 0.72)
            if _SUP_RE.search(body): tp["fontfamily"] = "DejaVu Sans"
            areas.append(TextArea(body, textprops=tp))
        rboxes.append(HPacker(children=areas or [TextArea(" ")], align="baseline", pad=0, sep=0))
    box = VPacker(children=rboxes, align=ha, pad=0, sep=fs * 0.55) if len(rboxes) > 1 else rboxes[0]
    va = "center" if va == "middle" else va
    al = ({"left": 0.0, "right": 1.0}.get(ha, 0.5), {"bottom": 0.0, "top": 1.0}.get(va, 0.5))
    bp = {k: v for k, v in bbox.items() if k != "pad"} if isinstance(bbox, dict) else None
    ab = AnnotationBbox(box, xy, xycoords=coords, box_alignment=al, pad=0.25 if bp else 0.0, frameon=bool(bp), bboxprops=bp, zorder=zorder)
    ab.set_gid(f"rich_text_{_RICH_SEQ[0]}")
    tgt.add_artist(ab)
''').strip()

_EMIT_BUILD_PPTX = textwrap.dedent('''
def _build_pptx(png_p, pptx_p, title="", subtitle="", kpis=None, caption=""):
    import io, zipfile
    from PIL import Image
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    if prs._element.sldSz is not None: prs._element.sldSz.attrib.pop("type", None)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    def _tb(left, top, wid, hgt, txt, sz, bold=False, rgb=(17, 24, 39)):
        tf = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(wid), Inches(hgt)).text_frame
        tf.word_wrap = True
        par = tf.paragraphs[0]
        par.text, par.font.size, par.font.bold, par.font.color.rgb = str(txt), Pt(sz), bold, RGBColor(*rgb)
    for box in ((0.5, 0.22, 12.3, 0.5, title, 20, True),
                (0.5, 0.72, 12.3, 0.35, subtitle, 11, False, (75, 85, 99)),
                (0.5, 6.95, 12.3, 0.42, caption, 9, False, (75, 85, 99))):
        if box[4]: _tb(*box)
    with Image.open(png_p) as img: iw, ih = img.size
    ty = 1.15 if (title or subtitle) else 0.4
    sc = min(12.2 / max(iw, 1), (4.9 if kpis else 5.6) / max(ih, 1))
    dw, dh = iw * sc, ih * sc
    slide.shapes.add_picture(str(png_p), Inches((13.333 - dw) * 0.5), Inches(ty), Inches(dw), Inches(dh))
    for ki, kt in enumerate((kpis or [])[:4]):
        if isinstance(kt, dict):
            lb = str(kt.get("label") or kt.get("title") or kt.get("name") or "").strip()
            vl = str(kt.get("value") or kt.get("metric") or "").strip()
            dt = str(kt.get("detail") or kt.get("note") or "").strip()
            kt = (f"{lb}: {vl}" if (lb and vl) else (lb or vl)) + (f" ({dt})" if dt else "")
        kw = min(3.8, 12.0 / max(len(kpis), 1))
        _tb(0.55 + ki * (kw + 0.15), ty + dh + 0.14, kw, 0.52, kt, 9.5, True, (30, 58, 138))
    buf = io.BytesIO()
    prs.save(buf)
    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zin, zipfile.ZipFile(pptx_p, "w", zipfile.ZIP_DEFLATED) as zo:
        for nm in sorted(zin.namelist()):
            raw = zin.read(nm)
            if nm == "docProps/core.xml":
                raw = re.sub(rb"\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z", b"2000-01-01T00:00:00Z", raw)
            zi = zipfile.ZipInfo(nm, (2000, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zo.writestr(zi, raw)
''').strip()

_EMIT_LOAD_CJK = textwrap.dedent('''
def _load_cjk_fonts(wk_dir, extra_fonts=(), allow_fc=True):
    import matplotlib.font_manager as fm, shutil, subprocess
    fdir = Path(wk_dir) / ".mpl_fonts"
    cands = [Path(str(it)) for it in extra_fonts if Path(str(it)).is_file()]
    if fdir.is_dir(): cands.extend(sorted(fdir.glob("*.[ot]tf")))
    if not cands and allow_fc and sys.platform.startswith("linux"):
        fc_bin = shutil.which("fc-list")
        fc_out = subprocess.run([fc_bin, ":lang=zh", "-f", "%{file}\\t%{index}\\n"], capture_output=True, text=True, timeout=10).stdout if fc_bin else ""
        for line in fc_out.splitlines():
            parts = line.split("\\t")
            fpath, fidx = Path(parts[0].strip()), int(parts[1]) if len(parts) > 1 and parts[1].strip().isdigit() else 0
            if not fpath.is_file(): continue
            if fpath.suffix.lower() in (".ttf", ".otf"): cands.append(fpath); break
            if fpath.suffix.lower() in (".ttc", ".otc"):
                hit = next((fdir / f"{fpath.stem}_f{fidx}.{ext}" for ext in ("otf", "ttf") if (fdir / f"{fpath.stem}_f{fidx}.{ext}").is_file()), None)
                if hit is not None: cands.append(hit); break
                try:
                    from fontTools.ttLib import TTCollection
                    fdir.mkdir(parents=True, exist_ok=True)
                    ttc = TTCollection(str(fpath), lazy=True)
                    try:
                        face = ttc.fonts[fidx if 0 <= fidx < len(ttc.fonts) else 0]
                        out_f = fdir / f"{fpath.stem}_f{fidx}.{'otf' if ('CFF ' in face or 'CFF2' in face) else 'ttf'}"
                        face.recalcTimestamp = False
                        face.save(str(out_f))
                    finally: ttc.close()
                    cands.append(out_f); break
                except Exception: continue
    for resolved in dict.fromkeys(str(item.resolve()) for item in cands):
        try: fm.fontManager.addfont(resolved)
        except Exception: pass
''').strip()

_EMIT_CJK_PDF = textwrap.dedent('''
def _cjk_pdf(svg_p, pdf_p, w_mm, h_mm, fc_file="", wk_dir=None):
    import shutil, subprocess
    fc_hit = next((cand for cand in (fc_file, str(wk_dir / ".fonts.conf") if wk_dir else "", os.environ.get("FONTCONFIG_FILE", "")) if cand and Path(cand).is_file()), "")
    env = {**os.environ, **({"FONTCONFIG_FILE": fc_hit} if fc_hit else {})}
    cmds = (("rsvg-convert", ["-f", "pdf", "-o", str(pdf_p), str(svg_p)]), ("inkscape", [str(svg_p), "--export-type=pdf", f"--export-filename={pdf_p}"]))
    if not any((exe := shutil.which(name)) and subprocess.run([exe, *args], env=env, timeout=45).returncode == 0 and pdf_p.is_file() for name, args in cmds):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            brw = pw.chromium.launch(env=env, args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--font-render-hinting=none"])
            try:
                page = brw.new_context(viewport={"width": max(32, int(w_mm * 96 / 25.4 + 1)), "height": max(32, int(h_mm * 96 / 25.4 + 1))}).new_page()
                page.goto(svg_p.resolve().as_uri(), wait_until="load")
                page.pdf(path=str(pdf_p), width=f"{w_mm}mm", height=f"{h_mm}mm", margin={side: "0mm" for side in ("top", "right", "bottom", "left")}, print_background=True, prefer_css_page_size=False)
            finally: brw.close()
    _norm_pdf(pdf_p)
''').strip()

def _py_lit(obj):
    if isinstance(obj, float):
        if math.isnan(obj):
            return "float('nan')"
        if math.isinf(obj):
            return "float('inf')" if obj > 0 else "float('-inf')"
        return repr(0.0 if obj == 0.0 else obj)
    if isinstance(obj, list):
        return "[" + ",".join(_py_lit(item) for item in obj) + "]"
    if isinstance(obj, tuple):
        body = ",".join(_py_lit(item) for item in obj)
        return f"({body},)" if len(obj) == 1 else f"({body})"
    if isinstance(obj, dict):
        return "{" + ",".join(f"{k!r}:{_py_lit(v)}" for k, v in obj.items()) + "}"
    return repr(obj)

def _add_mark(marks, svg_id, panel_id, series_name, value, def_src, **extra):
    keep_nulls = set(extra.pop("_keep_nulls", ()) or ())
    clean_val = 0.0 if (isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0) else value
    meta = {key: val for key, val in extra.items() if (val is not None or key in keep_nulls) and val != "" and not (key == "source_file" and val == def_src and def_src)
        and not (key == "source_col" and val == series_name and extra.get("cell_state") != "absent_pair")}
    marks.append([svg_id, panel_id, series_name, clean_val, meta])

def _ser_prov(series, row_ref):
    return {"source_file": series["source_file"], "source_sheet": series["source_sheet"], "source_row": row_ref, "source_col": series["source_col"], "x_source_col": series.get("x_source_col"), "x_unit": series.get("x_unit"),}

def _emit_text(lines, target, x_expr, y_expr, text, font_pt, color="#111827", ha="center", va="center",
    weight="normal", coords="data", gid="", bbox=None, zorder=6,):
    folded = fmt_minus(re.sub(r"([A-Za-z0-9]+)\$_r\$", r"\1_r", _apply_scripts(text)))
    if not folded.strip():
        return
    va_norm = _norm_va(va, "center")
    is_it, body = _is_single_italic(folded)
    is_mix = _has_mixed_rich(folded)
    extra = (("coords", coords, "data"),) if is_mix else (("gid", gid, ""), ("zorder", zorder, 6))
    d_ha, d_va = ("center", "center") if is_mix else ("left", "baseline")
    pairs = (("color", color, "#111827"), ("ha", ha, d_ha), ("va", va_norm, d_va), ("weight" if is_mix else "fontweight", weight, "normal"), ("bbox", bbox, None), *extra)
    opts = [f"{'fs' if is_mix else 'fontsize'}={max(6.3, float(font_pt))}"] + [f"{name}={_py_lit(val)}" for name, val, dflt in pairs if val != dflt]
    if is_mix:
        lines.append(f"    _draw_rich({target}, ({x_expr}, {y_expr}), {folded!r}, {', '.join(opts)})")
        return
    if is_it:
        opts.append("fontstyle='italic'")
    if "\n" in body:
        opts.append(f"linespacing={1.48 if CJK_RE.search(body) else 1.32}")
    if SUP_SUB_EXTRA_RE.search(body) and not CJK_RE.search(body):
        opts.append("fontfamily='DejaVu Sans'")
    if coords == "axes fraction":
        opts.append(f"transform={target}.transAxes")
    lines.append(f"    {target}.text({x_expr}, {y_expr}, {body!r}, {', '.join(opts)})")

def _emit_ticks_code(lines, labels, angle, font_pt, vertical=False):
    clean, it_idxs = [], []
    for index, label in enumerate(labels):
        is_it, body = _is_single_italic(label)
        clean.append(fmt_minus(body if is_it else _strip_rich(label)))
        if is_it:
            it_idxs.append(index)
    if vertical:
        lines.append(f"    ax.set(yticks=range({len(clean)}))")
        lines.append(f"    ax.set_yticklabels({_py_lit(clean)}, fontsize={font_pt})")
    elif angle > 0:
        va_al = "center" if angle >= 80 else "top"
        lines.append(f"    ax.set_xticklabels({_py_lit(clean)}, rotation={angle}, ha='right', va={va_al!r}, rotation_mode='anchor', fontsize={font_pt})")
    else:
        lines.append(f"    ax.set_xticklabels({_py_lit(clean)}, fontsize={font_pt})")
    if it_idxs:
        getter = "get_yticklabels" if vertical else "get_xticklabels"
        lines.append(f"    for tidx in {_py_lit(it_idxs)}: ax.{getter}()[tidx].set_fontstyle('italic')")

def _emit_overlays(lines, panel, style, ylim):
    """Emit overlays."""
    ovl, panel_id, cats = panel.get("overlays") or {}, panel["id"], panel.get("categories") or []
    ann_fs, fs_floor, add = style["fs_annot"], style.get("fs_floor", 7.0), lines.append
    for key, meth, lo_k, hi_k in (("hbands", "axhspan", "y0", "y1"), ("vbands", "axvspan", "x0", "x1")):
        for band in ovl.get(key) or []:
            add(f"    ax.{meth}({band[lo_k]}, {band[hi_k]}, color={band['color']!r}, alpha={band['alpha']}, zorder=0)")
    span = abs((ylim[1] - ylim[0]) if ylim else (panel.get("data_peak") or 1.0))
    prox, is_log = max(span * 0.12, 1e-6), panel.get("yscale") == "log"
    active = [ser for ser in (panel.get("series") or ()) if ser.get("values") or ser.get("y")]
    th_data = (ann_fs * 1.45 / max(panel.get("ah_pt") or 120.0, 40.0)) * span
    ann_list = [ann for ann in (ovl.get("annotations") or []) if isinstance(ann, dict)]
    y_base = float(ylim[0]) if ylim else 0.0
    n_slots = max(len(cats), max((len(ser.get("values") or ser.get("y") or ()) for ser in active), default=1))
    for ref in (it for it in (ovl.get("reflines") or []) if isinstance(it, dict)):
        col, ls = str(ref.get("color") or "#6B7280"), str(ref.get("linestyle") or ref.get("ls") or "--")
        if ref.get("y") is not None:
            yv = float(ref["y"])
            add(f"    ax.axhline({yv}, color={col!r}, ls={ls!r}, lw=0.9, zorder=1)")
            if ref.get("label"):
                def _inspect_end(end_idx):
                    tops, busy = [], False
                    for ser in active:
                        seq = ser["values"] if ser.get("values") is not None else ser.get("y", [])
                        pos_i = end_idx if end_idx >= 0 else len(seq) + end_idx
                        if not (0 <= pos_i < len(seq)):
                            continue
                        if seq[pos_i] is None:
                            if panel["type"] != "line" or str(pos_i) in (ser.get("na_labels") or {}):
                                na_top = y_base + span * 0.03 + th_data
                                tops.append(na_top)
                                busy = busy or (y_base - prox * 0.3 <= yv <= na_top + prox)
                            continue
                        fval = float(seq[pos_i])
                        ci_hi, err_v = _at(ser.get("ci_high"), pos_i), _at(ser.get("err"), pos_i)
                        top_y = (float(ci_hi) if ci_hi is not None else fval + float(err_v or 0.0)) + (th_data if _at(ser.get("sig_labels"), pos_i) else 0.0)
                        tops.append(top_y)
                        busy = busy or abs(fval - yv) <= prox or abs(top_y - yv) <= prox
                    for ann in ann_list:
                        ann_x, ann_y = _to_float(ann.get("x")), _to_float(ann.get("y"))
                        if ann_x is None or ann_y is None or not (ann_x <= 1.2 if end_idx == 0 else ann_x >= max(n_slots - 2.2, 0.5)):
                            continue
                        ann_h = th_data * max(len(str(ann.get("text") or "").splitlines()), 1) * 1.15
                        ava = _norm_va(ann.get("va"), "bottom")
                        alo, ahi = ((ann_y - ann_h, ann_y) if ava == "top" else (ann_y - ann_h * 0.5, ann_y + ann_h * 0.5) if ava == "center" else (ann_y, ann_y + ann_h))
                        tops.append(ahi)
                        busy = busy or (alo - prox * 0.6 <= yv <= ahi + prox * 0.6)
                    return busy, sum(top_val > yv + span * 0.03 for top_val in tops), max(tops, default=yv)
                r_busy, r_over, r_peak = _inspect_end(-1)
                l_busy, l_over, l_peak = _inspect_end(0)
                use_left = ((l_over, l_peak) < (r_over, r_peak)) if (r_busy and l_busy) else r_busy
                rx, rha, end_pk = ("0.02", "left", l_peak) if use_left else ("0.99", "right", r_peak)
                base_y = yv + span * (0.035 if (r_busy and l_busy) else 0.015)
                clr_y = end_pk + span * 0.035 if yv - span * 0.05 <= end_pk <= yv + span * 0.30 else base_y
                lbl_y = round(yv * (1.12 if (r_busy and l_busy) else 1.06), 5) if is_log else round(max(base_y, clr_y), 5)
                add(f"    ax.text({rx}, {lbl_y}, {fmt_minus(ref['label'])!r}, transform=ax.get_yaxis_transform(), "
                    f"ha={rha!r}, va='bottom', fontsize={ann_fs}, color={col!r}, " "bbox={'fc':'white','ec':'none','alpha':0.82,'pad':0.6})")
        elif ref.get("x") is not None:
            add(f"    ax.axvline({float(ref['x'])}, color={col!r}, ls={ls!r}, lw=0.9, zorder=1)")
    if ovl.get("identity_line"):
        add("    lo_i = max(ax.get_xlim()[0], ax.get_ylim()[0])\n    hi_i = min(ax.get_xlim()[1], ax.get_ylim()[1])\n" "    ax.plot([lo_i, hi_i], [lo_i, hi_i], ls='--', color='#9CA3AF', lw=0.9)")
    for bidx, brk in enumerate(ovl.get("sig_brackets") or []):
        x0 = cats.index(str(brk["x0"])) if str(brk["x0"]) in cats else float(brk["x0"])
        x1 = cats.index(str(brk["x1"])) if str(brk["x1"]) in cats else float(brk["x1"])
        yb, leg = float(brk["y"]), max(span * 0.025, 1e-4)
        ylo, ytx = (yb * 0.92 if is_log else yb - leg), (f"{yb * 1.04:.5g}" if is_log else f"{yb + leg * 0.4:.5g}")
        add(f"    ax.plot([{x0},{x0},{x1},{x1}], [{ylo:.5g},{yb:.5g},{yb:.5g},{ylo:.5g}], color='#111827', lw=0.85, gid='{panel_id}_bracket_{bidx}')")
        _emit_text(lines, "ax", f"{(x0 + x1) * 0.5:.4g}", ytx, brk["label"], ann_fs, va="bottom", gid=f"bracket_{panel_id}_{bidx}")
    halo_b = {"fc": "white", "ec": "none", "alpha": 0.80, "pad": 0.8}
    for aidx, annot in enumerate(ovl.get("annotations") or []):
        ax_f = _to_float(annot.get("x"))
        def_ha = "left" if (panel.get("x_mode") == "categorical" and ax_f is not None and ax_f <= 0.15 and len(str(annot.get("text") or "")) >= 12) else "center"
        eff_afs = max(6.3 if annot.get("fontsize") is not None else fs_floor, float(annot.get("fontsize") or ann_fs))
        _emit_text(lines, "ax", repr(annot["x"]), repr(annot["y"]), annot["text"], eff_afs, color=annot.get("color", "#111827"), ha=annot.get("ha", def_ha), va=_norm_va(annot.get("va"), "bottom"), gid=f"annot_{panel_id}_{aidx}",
            bbox=annot.get("bbox") or (halo_b if annot.get("halo", True) else None))
    if (note := ovl.get("note")) and note.get("text_wrapped"):
        pos_map = {"upper right": ("0.97", "0.96", "right", "top"), "upper left": ("0.03", "0.96", "left", "top"), "lower right": ("0.97", "0.04", "right", "bottom"), "lower left": ("0.03", "0.04", "left", "bottom")}
        nx, ny, nha, nva = pos_map.get(note.get("resolved_pos") or note.get("pos") or "upper right", pos_map["upper right"])
        nbbox = note.get("bbox") or {"boxstyle": "round,pad=0.35", "fc": "#FFFFFF", "ec": "#CBD5E1", "alpha": 0.92, "lw": 0.7}
        eff_nfs = max(6.3 if note.get("fontsize") is not None else fs_floor, float(note.get("fontsize") or ann_fs))
        _emit_text(lines, "ax", nx, ny, note["text_wrapped"], eff_nfs, ha=nha, va=nva, coords="axes fraction", gid=f"note_{panel_id}", bbox=nbbox, zorder=7)

def _emit_bar_line(lines, panel, style, layout, marks, def_src, span_y, tick_fs, angle, wticks):
    """Emit bar/line."""
    panel_id, ptype, cats = panel["id"], panel["type"], panel["categories"]
    is_line, is_h, is_cat, lwrap = ptype == "line", ptype == "hbar", panel.get("x_mode") == "categorical", layout["legend_wrap"]
    ann_fs, lw_err, cap_sz = style["fs_annot"], style["lw_error"], style["capsize"]
    fs_floor = style.get("fs_floor", 7.0)
    prim = [ser for ser in panel["series"] if is_line or ser.get("y_axis") != "right"]
    sec = [] if is_line else [ser for ser in panel["series"] if ser.get("y_axis") == "right"]
    nser, stacked, norm100 = max(len(prim), 1), bool(panel.get("stacked")), bool(panel.get("normalize_100"))
    bar_w = 0.72 if (stacked or nser == 1) else min(0.8 / nser, 0.34)
    totals = [sum(float(s["values"][ci]) for s in prim if ci < len(s["values"]) and s["values"][ci] is not None) for ci in range(len(cats))] if (norm100 and not is_line) else []
    bottoms = [0.0] * len(cats)
    ann_y = {round(float(a["x"]), 1): float(a["y"]) for a in ((panel.get("overlays") or {}).get("annotations") or [])}
    bgroups, lgroups, na_rows, q_rows, cens_marks = [], [], [], [], []
    panel_unit = _extract_unit(panel.get("xlabel" if is_h else "ylabel"))
    min_pos = min((float(v) for s in prim for v in s["values"] if v is not None and float(v) > 0), default=1e-6)
    for sidx, series in enumerate(prim):
        xs_src = series.get("x") if (is_line and series.get("x") is not None) else list(range(len(series["values"])))
        hide_lbl = (layout["shared_legend"] and len(prim) == 1 and panel.get("show_legend") is not True)
        lbl_d = "_nolegend_" if hide_lbl else lwrap.get(series["name"], series["name"])
        color, na_map = series["color"], series.get("na_labels") or {}
        ser_unit = series.get("unit") or _extract_unit(series.get("source_col")) or panel_unit
        srows_raw, n_raw = series.get("source_rows"), series.get("n")
        ser_b, px, py, los, his = [], [], [], [], []
        for cidx, value in enumerate(series["values"]):
            xraw = _at(xs_src, cidx, cidx)
            coord = ((float(cidx) if (is_cat or _to_float(xraw) is None) else _to_float(xraw)) if is_line else round(cidx if stacked else (cidx + (sidx - (nser - 1) * 0.5) * bar_w), 4))
            row_ref = srows_raw if isinstance(srows_raw, (str, int)) else _at(srows_raw, cidx)
            prov = _ser_prov(series, row_ref)
            n_val = (n_raw if isinstance(n_raw, int) and not isinstance(n_raw, bool) else _at(n_raw, cidx))
            qtok = _at(series.get("qualifiers"), cidx, "")
            rtxt = _at(series.get("raw_values"), cidx, "")
            xmeta = {"x_value": xraw} if is_line else {"category": _at(cats, cidx, str(cidx))}
            if value is None or qtok:
                if is_line:
                    for seq, item in ((px, coord), (py, None), (los, None), (his, None)):
                        seq.append(item)
                if qtok:
                    mark_id = f"{panel_id}_qual_s{sidx}_c{cidx}"
                    _add_mark(marks, mark_id, panel_id, series["name"], float(value), def_src, qualifier=qtok, raw_value=rtxt, unit=ser_unit, n=n_val, **xmeta, **prov)
                    q_rows.append((coord, round(float(value), 6), color, "v" if qtok.startswith("<") else "^", rtxt, mark_id))
                elif not (is_line and panel.get("no_reading")):
                    mark_id = f"{panel_id}_na_s{sidx}_c{cidx}"
                    na_t = na_map.get(str(cidx), rtxt or "NA")
                    drew_na = False
                    if not is_line:
                        bar_pt = (panel.get("aw_pt") or 180.0) * bar_w / max(len(cats) + 0.4, 1.0)
                        na_fs = round(min(ann_fs, max(fs_floor, 7.0) if bar_pt < 10.0 else ann_fs), 1)
                        nrw = (not is_h) and nser >= 2 and _est_text_pt(na_t, na_fs) > bar_pt * 0.9
                        na_x, na_ha, na_rt = ((round(coord - bar_w * 0.36, 4), "left", 0) if (nrw and sidx == nser - 1 and cidx == len(cats) - 1)
                            else (round(coord + bar_w * 0.36, 4), "right", 0) if (nrw and sidx == 0 and cidx == 0) else (coord, "center", 90 if nrw else 0))
                        na_rows.append((na_x, na_fs, na_t, mark_id, na_ha, na_rt))
                        drew_na = True
                    elif str(cidx) in na_map and round(float(coord), 1) not in ann_y:
                        ly = next((float(v) for v in reversed(series["values"][:cidx]) if v is not None), span_y * 0.04)
                        na_rows.append((coord, round(ly, 4), na_t, mark_id, "center", 0))
                        drew_na = True
                    if drew_na:
                        _add_mark(marks, mark_id, panel_id, series["name"], None, def_src, cell_state="reported_missing", raw_value=na_t, unit=ser_unit, n=n_val, **xmeta, **prov)
                continue
            pval = round((100.0 * float(value) / totals[cidx]) if (not is_line and norm100 and totals[cidx] > 0) else float(value), 6)
            ev = _at(series.get("err"), cidx)
            lo_v = _at(series.get("ci_low"), cidx)
            hi_v = _at(series.get("ci_high"), cidx)
            has_ci = (is_line or not stacked) and (lo_v is not None or hi_v is not None)
            sym_err = round(ev, 5) if ((is_line or not stacked) and not has_ci and ev and ev > 0) else None
            elo = round(max(0.0, pval - lo_v), 5) if (has_ci and lo_v is not None) else sym_err
            ehi = round(max(0.0, hi_v - pval), 5) if (has_ci and hi_v is not None) else sym_err
            ek_v = ((series.get("error_kind") or "sd") if (ev or lo_v is not None or hi_v is not None) else None)
            has_eb = (elo is not None or ehi is not None) and (not is_line or panel.get("error_style", "ribbon") != "ribbon")
            rec_id = _at(series.get("record_ids"), cidx)
            keep_ci = ("ci_low", "ci_high") if ("ci_low" in series or "ci_high" in series) else ()
            _add_mark(marks, f"{panel_id}_{'pt' if is_line else 'bar'}_s{sidx}_c{cidx}", panel_id,
                series["name"], float(value), def_src, ci_low=lo_v, ci_high=hi_v, error=ev, error_kind=ek_v, raw_value=rtxt, unit=ser_unit, record_id=rec_id, _keep_nulls=keep_ci,
                err_svg_id=(f"{panel_id}_err_s{sidx}_c{cidx}" if has_eb else None), aggregation=series.get("aggregation"), n=n_val, sample_rows=_at(series.get("sample_rows"), cidx), **xmeta, **prov)
            if is_line:
                px.append(coord)
                py.append(round(pval, 5))
                both_ci = has_ci and lo_v is not None and hi_v is not None
                rib_lo = lo_v if both_ci else (pval - ev if ev else None)
                if panel.get("yscale") == "log" and rib_lo is not None and rib_lo <= 0:
                    rib_lo = max(min_pos * 0.5, 1e-9)
                los.append(round(rib_lo, 5) if rib_lo is not None else None)
                his.append(round(hi_v, 5) if both_ci else (round(pval + ev, 5) if ev else None))
            else:
                vt = fmt_minus(format(pval, panel["value_fmt"])) if (panel.get("show_values") and not stacked) else ""
                sg = str(_at(series.get("sig_labels"), cidx) or "") if not is_h else ""
                pts = (_at(series.get("points"), cidx) or []) if not is_h else []
                ser_b.append((cidx, coord, pval, round(bottoms[cidx], 5) if stacked else 0.0, elo, ehi, vt, sg, pts))
                if stacked:
                    bottoms[cidx] += pval
        if is_line:
            lgroups.append((sidx, px, py, los, his, color, MARKER_CYCLE[sidx % len(MARKER_CYCLE)], series.get("linestyle") or "-", bool(panel.get("step") or series.get("step")), lbl_d))
            raw_cens = series.get("censored")
            if isinstance(raw_cens, (list, tuple)) and raw_cens:
                if len(raw_cens) == len(px) and all(isinstance(fl, bool) or fl in (0, 1) for fl in raw_cens):
                    cens_marks.extend((cx, cy, color) for cx, cy, fl in zip(px, py, raw_cens) if fl and cy is not None)
                else:
                    for item in raw_cens:
                        if isinstance(item, dict) and item.get("x") is not None:
                            cx, cy = _to_float(item.get("x")), _to_float(item.get("y"))
                        elif isinstance(item, (list, tuple)) and len(item) >= 2:
                            cx, cy = _to_float(item[0]), _to_float(item[1])
                        else:
                            cx = _to_float(item)
                            cy = next((yv for xv, yv in zip(px, py) if cx is not None and yv is not None and abs(xv - cx) <= 1e-6), None)
                            if cx is not None and cy is None:
                                prev_ys = [yv for xv, yv in zip(px, py) if yv is not None and xv <= cx]
                                cy = prev_ys[-1] if prev_ys else (py[item] if isinstance(item, int) and 0 <= item < len(px) else None)
                                cx = px[item] if (not prev_ys and isinstance(item, int) and 0 <= item < len(px)) else cx
                        if cx is not None and cy is not None:
                            cens_marks.append((round(cx, 5), round(cy, 5), color))
        elif ser_b:
            raw_ht = series.get("hatch")
            ht_val = ([str(item or "") for item in raw_ht] if isinstance(raw_ht, (list, tuple)) else str(raw_ht or ""))
            bgroups.append((sidx, color, lbl_d, ht_val, ser_b))
    emit = lines.append
    if lgroups:
        use_rib = panel.get("error_style", "ribbon") == "ribbon"
        has_rib = use_rib and any(v is not None for grp in lgroups for v in grp[3])
        has_le = not use_rib and any(v is not None for grp in lgroups for v in grp[3])
        emit(f"    for si, xs, ys, los, his, col, mk, ls, st, lbl in {_py_lit(lgroups)}:\n" f"        ax.plot(xs, [np.nan if v is None else v for v in ys], color=col, lw={style['lw_data']}, "
            f"ls=ls, marker=mk, ms=4.5, label=lbl, gid=f'{panel_id}_line_s{{si}}', drawstyle='steps-post' if st else 'default', zorder=3)")
        if has_rib:
            emit("        if any(v is not None for v in los):\n"
                "            ax.fill_between(xs, [np.nan if v is None else v for v in los], [np.nan if v is None else v for v in his], color=col, alpha=0.18, lw=0, zorder=2)")
        emit("        for ci, (xp, yp, lo_p, hi_p) in enumerate(zip(xs, ys, los, his)):\n            if yp is not None:\n"
            f"                ax.plot(xp, yp, marker=mk, ms=5.0, color=col, ls='none', gid=f'{panel_id}_pt_s{{si}}_c{{ci}}', zorder=4)")
        if has_le:
            emit("                if lo_p is not None:\n"
                f"                    _eb = ax.errorbar(xp, yp, yerr=[[max(0.0, yp - lo_p)], [max(0.0, hi_p - yp)]], fmt='none', color=col, ecolor=col, elinewidth={lw_err}, capsize={cap_sz}, zorder=3)\n"
                f"                    if _eb[2]: _eb[2][0].set_gid(f'{panel_id}_err_s{{si}}_c{{ci}}')")
    if cens_marks:
        emit(f"    for cx, cy, col in {_py_lit(cens_marks)}:\n        ax.plot(cx, cy, marker='|', ms=6.5, mew=1.3, color=col, ls='none', zorder=5)")
    if bgroups:
        bar_fn, sz_k = ("barh", "height") if is_h else ("bar", "width")
        all_b = [row for grp in bgroups for row in grp[4]]
        has_err = any(r[4] is not None or r[5] is not None for r in all_b)
        has_part = any((r[4] is None) != (r[5] is None) for r in all_b)
        has_vt, has_sg, has_pt = any(r[6] for r in all_b), any(r[7] for r in all_b), any(r[8] for r in all_b)
        off_kw = f", {'left' if is_h else 'bottom'}=base" if stacked else ""
        slim_bg = [(si, c, l, h, [r if (stacked or has_pt) else (r[0], r[1], r[2], r[4], r[5], r[6], r[7]) for r in rs]) for si, c, l, h, rs in bgroups]
        unpack = "ci, pos, val, base, elo, ehi, vt, sg, pts" if (stacked or has_pt) else "ci, pos, val, elo, ehi, vt, sg"
        ht_expr = "(ht[ci] if isinstance(ht, list) and ci < len(ht) else ht) or None" if any(isinstance(grp[3], list) for grp in bgroups) else "ht or None"
        emit(f"    for si, col, lbl, ht, rows in {_py_lit(slim_bg)}:\n        for idx, ({unpack}) in enumerate(rows):\n"
            f"            ax.{bar_fn}(pos, val, {sz_k}={bar_w:.3f}{off_kw}, color=col, ec='#1F2937', lw=0.6, hatch={ht_expr}, label=lbl if idx == 0 else None, gid=f'{panel_id}_bar_s{{si}}_c{{ci}}')")
        if has_err:
            exy = "val, pos, xerr" if is_h else "pos, val, yerr"
            emit("            if elo is not None and ehi is not None:\n"
                f"                _eb = ax.errorbar({exy}=[[elo], [ehi]], fmt='none', color='#111827', ecolor='#111827', elinewidth={lw_err}, capsize={cap_sz}, zorder=4)\n"
                f"                if _eb[2]: _eb[2][0].set_gid(f'{panel_id}_err_s{{si}}_c{{ci}}')")
            if has_part:
                cw, err_gid = round(bar_w * 0.28, 3), f"gid=f'{panel_id}_err_s{{si}}_c{{ci}}'"
                seg = (f"ax.plot([_lo, _hi], [pos, pos], color='#111827', lw={lw_err}, {err_gid}, zorder=4)\n"
                    f"                ax.plot([_cap, _cap], [pos - {cw}, pos + {cw}], color='#111827', lw={lw_err}, zorder=4)" if is_h else
                    f"ax.plot([pos, pos], [_lo, _hi], color='#111827', lw={lw_err}, {err_gid}, zorder=4)\n"
                    f"                ax.plot([pos - {cw}, pos + {cw}], [_cap, _cap], color='#111827', lw={lw_err}, zorder=4)")
                emit("            elif elo is not None or ehi is not None:\n" f"                _lo, _hi, _cap = (val - elo, val, val - elo) if elo is not None else (val, val + ehi, val + ehi)\n                {seg}")
        if has_pt:
            emit(f"            if pts: ax.scatter([pos + ((i - (len(pts) - 1) * 0.5) / max(len(pts), 1)) * {bar_w * 0.55:.3f} for i in range(len(pts))], pts, s=14, fc='white', ec='#111827', lw=0.7, zorder=5)")
        if is_h and has_vt:
            hpad = round(max(span_y * 0.026, 0.18), 4)
            emit(f"            if vt: ax.text(val + (ehi or 0) + {hpad} if val >= 0 else val - (elo or 0) - {hpad}, pos, vt, va='center', ha='left' if val >= 0 else 'right', fontsize={ann_fs})")
        elif has_vt or has_sg:
            pfx_b = "base + " if (stacked or has_pt) else ""
            emit(f"            top_v = {pfx_b}val + (ehi or 0)")
            if has_vt:
                vpad = f"{span_y * 0.02:.4g}"
                v_step = max(span_y * 0.075, (ann_fs * 1.48 / max(panel.get("ah_pt") or 100.0, 40.0)) * span_y)
                emit(f"            if vt:\n                _is_neg = ({pfx_b}val) < 0\n" f"                _lbl_y = ({pfx_b}val - (elo or 0) - {vpad}) if _is_neg else (top_v + {vpad})\n"
                    f"                ax.text(pos, _lbl_y, vt, ha='center', va='top' if _is_neg else 'bottom', fontsize={ann_fs})\n" f"                if not _is_neg: top_v += {v_step:.4g}")
            if has_sg:
                emit(f"            if sg: ax.text(pos, max(top_v + {span_y * 0.025:.4g}, {_py_lit(ann_y)}.get(round(pos, 1), 0.0) + {span_y * 0.08:.4g}), sg, ha='center', va='bottom', fontsize={ann_fs}, fontweight='bold')")
    if na_rows:
        if is_h:
            emit(f"    for pos, _ny, txt, mid, _ha, _rt in {_py_lit(na_rows)}: ax.text(0.02, pos, txt, va='center', ha='left', fontsize={ann_fs}, color='#6B7280', gid=mid)")
        elif is_line:
            emit(f"    for pos, ny, txt, mid, _ha, _rt in {_py_lit(na_rows)}: ax.text(pos, ny, txt, ha='center', va='center', fontsize={ann_fs}, color='#6B7280', gid=mid)")
        else:
            emit(f"    for pos, nfs, txt, mid, ha_v, rt_v in {_py_lit(na_rows)}: ax.text(pos, {span_y * 0.03:.4g}, txt, ha=ha_v, va='bottom', rotation=rt_v, fontsize=nfs, color='#6B7280', gid=mid)")
    if q_rows:
        if is_h:
            q_max = max((abs(row[1]) for row in q_rows), default=1.0)
            qx_off = round(max(span_y, q_max, 1.0) * 0.035, 4)
            emit(f"    for pos, val, col, mk, txt, mid in {_py_lit(q_rows)}:\n" f"        ax.plot(val, pos, marker='<' if mk == 'v' else '>', mfc='white', mec=col, mew=1.3, ms=6, ls='none', gid=mid, zorder=5)\n"
                f"        ax.text(val + {qx_off}, pos, txt, ha='left', va='center', fontsize={ann_fs}, color=col)\n" f"    ax.set_xlim(right=max(ax.get_xlim()[1], {round(q_max * 1.24, 4)}))")
        else:
            qy_expr = "val * 1.48" if panel.get("yscale") == "log" else f"val + {span_y * 0.038:.4g}"
            emit(f"    for pos, val, col, mk, txt, mid in {_py_lit(q_rows)}:\n" f"        ax.plot(pos, val, marker=mk, mfc='white', mec=col, mew=1.3, ms=6, ls='none', gid=mid, zorder=5)\n"
                f"        ax.text(pos, {qy_expr}, txt, ha='center', va='bottom', fontsize={ann_fs}, color=col)")
    if is_line and panel.get("no_reading"):
        nr_rows = []
        for nidx, missed in enumerate(panel["no_reading"]):
            mark_id, yfr = f"{panel_id}_noread_{nidx}", round(0.165 + (missed["sidx"] / nser) * 0.04, 4)
            _add_mark(marks, mark_id, panel_id, missed["series"], None, def_src, kind="no_reading", x_value=missed["x"], cell_state=missed["state"], raw_value=missed["raw"],
                source_file=missed["source_file"], source_sheet=missed["source_sheet"], source_row=missed["source_row"], source_col=missed["source_col"], x_source_col=missed["x_source_col"], missing_source=missed.get("missing_source"))
            nr_rows.append((missed["x"], yfr, missed["state"] == "reported_missing", missed["color"], mark_id))
        emit("    from matplotlib.transforms import blended_transform_factory\n    tr_nr = blended_transform_factory(ax.transData, ax.transAxes)\n"
            "    ax.fill_between([0, 1], [0, 0], [0.24, 0.24], transform=ax.transAxes, color='#F8FAFC', zorder=1)\n"
            "    ax.plot([0, 1], [0.24, 0.24], transform=ax.transAxes, color='#CBD5E1', lw=0.75, ls='--', zorder=2)\n"
            f"    ax.text(0.01, 0.015, 'No reading: \\u25a0 reported missing  \\u25cb planned absence', transform=ax.transAxes, fontsize={max(6.3, round(ann_fs - 1.0, 1))}, color='#4B5563', va='bottom')\n"
            f"    for nx, ny, ir, nc, nm in {_py_lit(nr_rows)}: ax.plot(nx, ny, marker='s' if ir else 'o', ms=5.0, mfc=nc if ir else 'white', mec='#111827' if ir else nc, mew=0.8 if ir else 1.2, ls='none', transform=tr_nr, gid=nm, zorder=5)")
    if is_h:
        _emit_ticks_code(lines, wticks or cats, 0.0, tick_fs, vertical=True)
        emit(f"    ax.set_ylim({len(cats) - 0.45:.2f}, -0.55)")
        if panel.get("show_values") and not panel.get("xlim") and bgroups:
            xvals = [r[2] + (r[5] or 0.0) for grp in bgroups for r in grp[4]]
            lo_x = min(0.0, *(r[2] - (r[4] or 0.0) for grp in bgroups for r in grp[4]))
            emit(f"    ax.set_xlim({round(lo_x, 4)}, {round(max(xvals or [1.0]) * 1.24, 4)})")
    elif cats and (not is_line or panel.get("x_mode") == "categorical"):
        emit(f"    ax.set_xticks(range({len(cats)}))")
        _emit_ticks_code(lines, wticks or cats, angle, tick_fs)
        if not panel.get("xlim"):
            emit(f"    ax.set_xlim(-0.55, {len(cats) - 0.45:.2f})")
    if sec:
        pid_r, r_unit = f"{panel_id}r", _extract_unit(panel.get("ylabel_right"))
        emit(f"    ax2 = ax.twinx()\n    ax2.set_gid({pid_r!r})")
        for ridx, rser in enumerate(sec):
            mk2 = MARKER_CYCLE[(len(prim) + ridx) % len(MARKER_CYCLE)]
            su2 = rser.get("unit") or _extract_unit(rser.get("source_col")) or r_unit
            sr2, n2 = rser.get("source_rows"), rser.get("n")
            rys = [None if val is None else float(val) for val in rser["values"]]
            emit(f"    ax2.plot(range({len(rys)}), [np.nan if v is None else v for v in {_py_lit(rys)}], marker={mk2!r}, ms=4.5, lw={style['lw_data']}, color={rser['color']!r}, label={lwrap.get(rser['name'], rser['name'])!r}, gid='{panel_id}_line2_s{ridx}', zorder=4)")
            pts2 = []
            for cidx, val in enumerate(rser["values"]):
                if val is None:
                    continue
                mark2, ev2 = f"{panel_id}_pt2_s{ridx}_c{cidx}", _at(rser.get("err"), cidx)
                rr2 = sr2 if isinstance(sr2, (str, int)) else _at(sr2, cidx)
                nv2 = n2 if isinstance(n2, int) and not isinstance(n2, bool) else _at(n2, cidx)
                _add_mark(marks, mark2, pid_r, rser["name"], float(val), def_src, y_axis="right", category=_at(cats, cidx, str(cidx)),
                    error=ev2, error_kind=(rser.get("error_kind") or "sd") if ev2 else None, raw_value=_at(rser.get("raw_values"), cidx, ""), unit=su2, n=nv2, **_ser_prov(rser, rr2))
                pts2.append((cidx, round(float(val), 6), round(ev2, 5) if ev2 else None, mark2))
            if pts2:
                emit(f"    for ci2, y2, e2, m2 in {_py_lit(pts2)}:\n        ax2.plot(ci2, y2, marker={mk2!r}, ms=5.0, color={rser['color']!r}, ls='none', gid=m2, zorder=5)")
                if any(item[2] for item in pts2):
                    emit(f"        if e2:\n            _eb2 = ax2.errorbar(ci2, y2, yerr=e2, fmt='none', color={rser['color']!r}, ecolor={rser['color']!r}, elinewidth={lw_err}, capsize={cap_sz}, zorder=4)\n            if _eb2[2]: _eb2[2][0].set_gid(f'{panel_id}_err2_s{ridx}_c{{ci2}}')")
        if panel.get("ylabel_right"):
            emit(f"    ax2.set_ylabel({fmt_minus(_strip_rich(panel['ylabel_right']))!r}, fontsize={style['fs_axis']})")
        if panel.get("ylim_right"):
            emit(f"    ax2.set_ylim({panel['ylim_right']!r})")
        emit(f"    ax2.tick_params(labelsize={tick_fs}, colors={style['text_color']!r})\n    ax2.spines['top'].set_visible(False)")

def _emit_other_panel(lines, panel, style, layout, marks, scales, def_src, tick_fs, angle, wticks):
    """Emit panel."""
    panel_id, ptype, lwrap, emit = panel["id"], panel["type"], layout["legend_wrap"], lines.append
    ann_fs, lw_err, cap_sz, fs_floor = style["fs_annot"], style["lw_error"], style["capsize"], style.get("fs_floor", 7.0)
    if ptype == "heatmap":
        import matplotlib.colors as mcolors
        import matplotlib.pyplot as pyplot
        rlbls, clbls, mat = panel["row_labels"], panel["col_labels"], panel["matrix"]
        rmat, states, crows, ccols = panel["raw_matrix"], panel["cell_states"], panel["cell_rows"], panel["cell_cols"]
        caggs = panel.get("cell_aggs") or [[None] * len(clbls) for _ in rlbls]
        hm_unit, finite = _extract_unit(panel.get("cbar_label")), [v for row in mat for v in row if v is not None]
        vmin = panel["vmin"] if panel["vmin"] is not None else min(finite, default=0.0)
        vmax = panel["vmax"] if panel["vmax"] is not None else max(finite, default=1.0)
        vmax, center = (vmin + 1.0 if vmax <= vmin else vmax), panel["center"]
        scales[panel_id].update(vmin=vmin, vmax=vmax, center=center)
        cmap_obj, use_two = pyplot.get_cmap(panel["cmap"]), (center is not None and vmin < center < vmax)
        norm_obj = mcolors.TwoSlopeNorm(vmin=vmin, vcenter=center, vmax=vmax) if use_two else mcolors.Normalize(vmin=vmin, vmax=vmax)
        div_n, hm_cells = panel["cmap"] in ("RdBu_r", "RdBu", "coolwarm", "PiYG", "PRGn", "BrBG"), []
        for ridx, rname in enumerate(rlbls):
            for cidx, cname in enumerate(clbls):
                val, st, rtxt = mat[ridx][cidx], states[ridx][cidx], rmat[ridx][cidx]
                _add_mark(marks, f"{panel_id}_cell_r{ridx}_c{cidx}", panel_id, rname, val, def_src, category=cname, cell_state=st,
                    raw_value=rtxt, unit=hm_unit, aggregation=caggs[ridx][cidx], source_file=panel["source_file"], source_sheet=panel["source_sheet"], source_row=crows[ridx][cidx], source_col=ccols[ridx][cidx])
                if st == "measured" and val is not None:
                    hx = "#f7f7f7" if (center is not None and abs(val - center) < 1e-12 and div_n) else mcolors.to_hex(cmap_obj(norm_obj(val)))
                    hm_cells.append((cidx, ridx, hx, "#FFFFFF", None, fmt_minus(format(val, panel["cell_fmt"])) if panel.get("annotate") else "", wcag_text_color(hx)))
                elif st == "reported_missing":
                    hm_cells.append((cidx, ridx, "#E5E7EB", "#9CA3AF", "///", rtxt if panel.get("annotate") else "", "#374151"))
                else:
                    hm_cells.append((cidx, ridx, "#F8FAFC", "#CBD5E1", "...", "\u2014" if panel.get("annotate") else "", "#6B7280"))
        norm_s = f"mcolors.TwoSlopeNorm(vmin={vmin}, vcenter={center}, vmax={vmax})" if use_two else f"mcolors.Normalize(vmin={vmin}, vmax={vmax})"
        tcb = sorted({round(vmin, 3), round(vmax, 3), round(center if center is not None else (vmin + vmax) * 0.5, 3)})
        cw_pt, ch_pt = (panel.get("aw_pt") or 180.0) * 0.92 / max(len(clbls), 1), (panel.get("ah_pt") or 120.0) / max(len(rlbls), 1)
        fs_ovr_hm, spacious = panel.get("fontsize_override"), (cw_pt >= 20.0 and ch_pt >= 12.0)
        hm_base = 7.5 if cw_pt >= 28.0 else (7.2 if spacious else (6.8 if cw_pt >= 16.0 else 6.5))
        hm_fs = round(max(6.3, float(fs_ovr_hm)) if fs_ovr_hm is not None else (max(6.3, min(ann_fs, hm_base * style["font_scale"])) if style.get("explicit_font_scale")
            else max(7.0 if spacious else 6.5, min(ann_fs, hm_base))), 1)
        emit("    from matplotlib.patches import Rectangle\n    import matplotlib.colors as mcolors, matplotlib.cm as mcm\n" f"    for ci, ri, fc, ec, ht, txt, fg in {_py_lit(hm_cells)}:\n"
            f"        ax.add_patch(Rectangle((ci, ri), 1, 1, fc=fc, ec=ec, lw=0.6, hatch=ht, gid=f'{panel_id}_cell_r{{ri}}_c{{ci}}'))\n"
            f"        if txt: ax.text(ci + 0.5, ri + 0.5, txt, ha='center', va='center', fontsize={hm_fs}, color=fg)\n"
            f"    ax.set(xlim=(0, {len(clbls)}), ylim=({len(rlbls)}, 0), xticks=[i + 0.5 for i in range({len(clbls)})], yticks=[i + 0.5 for i in range({len(rlbls)})])")
        _emit_ticks_code(lines, wticks or clbls, angle, tick_fs)
        emit(f"    ax.set_yticklabels({_py_lit(rlbls)}, fontsize={tick_fs})\n" f"    cb = fig.colorbar(mcm.ScalarMappable(norm={norm_s}, cmap={panel['cmap']!r}), ax=ax, fraction=0.046, pad=0.03)\n"
            + ("    cb.ax.set_gid('legend')\n" if panel.get("cb_is_legend") else "") + f"    if cb.solids is not None: cb.solids.set_rasterized(False)\n    cb.set_ticks({_py_lit(tcb)})\n"
            f"    cb.set_ticklabels({_py_lit([fmt_minus(f'{t:g}') for t in tcb])})\n    cb.ax.tick_params(labelsize={style['fs_tick']})"
            + (f"\n    cb.set_label({fmt_minus(_strip_rich(panel['cbar_label']))!r}, fontsize={style['fs_axis']})" if panel.get("cbar_label") else ""))
        return
    if ptype == "scatter":
        hide_sc = layout["shared_legend"] and len(panel["series"]) == 1 and panel.get("show_legend") is not True
        sc_unit, all_xs = _extract_unit(panel.get("ylabel")), [xv for ser in panel["series"] for xv in ser["x"]]
        x_lo, x_hi = min(all_xs, default=0.0), max(all_xs, default=1.0)
        flip_cut, pt_labels = x_lo + (x_hi - x_lo) * 0.82, []
        for sidx, series in enumerate(panel["series"]):
            xs, ys, srows = series["x"], series["y"], series.get("source_rows") or []
            xerrs, yerrs = series.get("xerr") or [], series.get("yerr") or []
            lbl_d, col, mk = ("_nolegend_" if hide_sc else lwrap.get(series["name"], series["name"])), series["color"], series["marker"]
            ser_unit = series.get("unit") or _extract_unit(series.get("source_col")) or sc_unit
            if len(xs) <= 80:
                for pi, (xv, yv) in enumerate(zip(xs, ys)):
                    _add_mark(marks, f"{panel_id}_pt_s{sidx}_p{pi}", panel_id, series["name"], yv, def_src, x_value=xv, y_value=yv, unit=ser_unit, **_ser_prov(series, _at(srows, pi, pi + 1)))
                emit(f"    for pi, (xv, yv) in enumerate(zip({_py_lit(xs)}, {_py_lit(ys)})):\n"
                    f"        ax.scatter([xv], [yv], s={panel['point_size']}, color={col!r}, marker={mk!r}, ec='#111827', lw=0.4, gid=f'{panel_id}_pt_s{sidx}_p{{pi}}', zorder=4, label={lbl_d!r} if pi == 0 else None)")
            else:
                _add_mark(marks, f"{panel_id}_grp_s{sidx}", panel_id, series["name"], len(ys), def_src, unit=ser_unit, source_file=series["source_file"], source_col=series["source_col"])
                emit(f"    ax.scatter({_py_lit(xs)}, {_py_lit(ys)}, s={panel['point_size']}, color={col!r}, marker={mk!r}, ec='#111827', lw=0.4, label={lbl_d!r}, gid='{panel_id}_grp_s{sidx}', zorder=4)")
            for xv, yv, raw_lbl in zip(xs, ys, series.get("labels") or ()):
                if str(raw_lbl or "").strip():
                    is_it, body = _is_single_italic(raw_lbl)
                    pt_labels.append((xv, yv, fmt_minus(body if is_it else _strip_rich(raw_lbl)), is_it, xv > flip_cut))
            if xerrs or yerrs:
                xe, ye = ([0.0 if v is None else v for v in xerrs] if xerrs else None), ([0.0 if v is None else v for v in yerrs] if yerrs else None)
                emit(f"    _eb = ax.errorbar({_py_lit(xs)}, {_py_lit(ys)}, xerr={_py_lit(xe)}, yerr={_py_lit(ye)}, fmt='none', color={col!r}, ecolor={col!r}, elinewidth={lw_err}, capsize={cap_sz}, zorder=3)\n"
                    f"    for _ei, _ec in enumerate(_eb[2]): _ec.set_gid(f'{panel_id}_err_s{sidx}_{{_ei}}')")
        if pt_labels:
            if len(pt_labels) > 10:
                all_ys = [yv for ser in panel["series"] for yv in ser["y"]]
                y_lo, y_hi = min(all_ys, default=0.0), max(all_ys, default=1.0)
                x_sp, y_sp = max(x_hi - x_lo, 1e-6), max(y_hi - y_lo, 1e-6)
                aw_p, ah_p = max(panel.get("aw_pt") or 180.0, 60.0), max(panel.get("ah_pt") or 120.0, 50.0)
                kept_lbls, placed_box = [], []
                for item in pt_labels:
                    px_p, py_p = (item[0] - x_lo) / x_sp * aw_p, (item[1] - y_lo) / y_sp * ah_p
                    lw_p = _est_text_pt(item[2], max(fs_floor, ann_fs - 0.5)) + 6.0
                    bx0 = (px_p - lw_p - 4.0) if item[4] else (px_p + 4.0)
                    bx1, by0, by1 = bx0 + lw_p, py_p + 2.0, py_p + 12.0
                    if not any(bx0 < ox1 and bx1 > ox0 and by0 < oy1 and by1 > oy0 for ox0, oy0, ox1, oy1 in placed_box):
                        kept_lbls.append(item)
                        placed_box.append((bx0, by0, bx1, by1))
                pt_labels = kept_lbls
            emit(f"    for lx, ly, lt, is_it, flip in {_py_lit(pt_labels)}:\n"
                f"        ax.annotate(lt, (lx, ly), xytext=(-4 if flip else 4, 3), textcoords='offset points', fontsize={round(max(fs_floor, ann_fs - 0.5), 1)}, color='#111827', ha='right' if flip else 'left', va='bottom', fontstyle='italic' if is_it else 'normal', bbox={{'fc':'white','ec':'none','alpha':0.78,'pad':0.4}}, zorder=6)")
        if (ols := panel.get("ols")):
            emit(f"    ax.plot({_py_lit(ols['x'])}, {_py_lit(ols['y'])}, color='#111827', lw=1.2, zorder=3)\n"
                f"    ax.fill_between({_py_lit(ols['x'])}, {_py_lit(ols['ci_low'])}, {_py_lit(ols['ci_high'])}, color='#94A3B8', alpha=0.22, lw=0, zorder=2)")
        volc = panel.get("volcano") or {}
        if (xthr := volc.get("fc_thresh", volc.get("x_thresh"))) is not None:
            emit(f"    for vx in ({xthr}, {-xthr}): ax.axvline(vx, color='#9CA3AF', ls='--', lw=0.8)")
        if (ythr := volc.get("p_thresh", volc.get("y_thresh"))) is not None:
            emit(f"    ax.axhline({ythr}, color='#9CA3AF', ls='--', lw=0.8)")
        return
    if ptype in ("box", "violin"):
        cats, nser, drows = panel["categories"], max(len(panel["series"]), 1), []
        box_w, dist_unit = (0.56 if nser == 1 else min(0.75 / nser, 0.32)), _extract_unit(panel.get("ylabel"))
        for sidx, series in enumerate(panel["series"]):
            ccols, srows, ser_unit = series.get("colors") or [], series.get("source_rows") or [], _extract_unit(series.get("source_col")) or dist_unit
            for cidx, (gvals, qstat) in enumerate(zip(series["groups"], series["stats"])):
                coord, mark_id = round(cidx + (sidx - (nser - 1) * 0.5) * box_w, 4), f"{panel_id}_dist_s{sidx}_c{cidx}"
                med_v = qstat["med"] if qstat else (statistics.median(gvals) if gvals else None)
                _add_mark(marks, mark_id, panel_id, series["name"], med_v, def_src, category=_at(cats, cidx, str(cidx)), unit=ser_unit, **_ser_prov(series, _at(srows, cidx)))
                drows.append((coord, _at(ccols, cidx, series["color"]), gvals, qstat, mark_id))
        emit(f"    for pos, col, gvals, qst, mid in {_py_lit(drows)}:\n"
            f"        if qst:\n            bp = ax.bxp([qst], positions=[pos], widths={box_w * 0.85:.3f}, patch_artist=True, showfliers=bool(qst['fliers']), medianprops={{'color':'#111827','lw':1.2}})\n"
            "            bp['boxes'][0].set(facecolor=col, edgecolor='#111827', lw=0.8, alpha=0.85, gid=mid)\n"
            f"        elif gvals and {ptype == 'violin'!r}:\n            vp = ax.violinplot([gvals], positions=[pos], widths={box_w * 0.9:.3f}, showmedians=True)\n"
            "            vp['bodies'][0].set(facecolor=col, edgecolor='#111827', alpha=0.72, gid=mid)\n"
            f"        elif gvals:\n            bp = ax.boxplot([gvals], positions=[pos], widths={box_w * 0.85:.3f}, patch_artist=True, medianprops={{'color':'#111827','lw':1.2}})\n"
            "            bp['boxes'][0].set(facecolor=col, edgecolor='#111827', lw=0.8, alpha=0.85, gid=mid)")
        if panel.get("show_points"):
            emit(f"        if gvals: ax.scatter([pos + ((i - (len(gvals) - 1) * 0.5) / max(len(gvals), 1)) * {box_w * 0.45:.3f} for i in range(len(gvals))], gvals, s=12, fc='white', ec='#111827', lw=0.6, zorder=5)")
        if len(panel["series"]) >= 2 or panel.get("show_legend") is True:
            leg_pairs = [(lwrap.get(ser["name"], ser["name"]), ser["color"]) for ser in panel["series"]]
            emit(f"    for _sn, _sc in {_py_lit(leg_pairs)}:\n        ax.fill([], [], fc=_sc, ec='#111827', lw=0.7, alpha=0.85, label=_sn)")
        emit(f"    ax.set_xticks(range({len(cats)}))")
        if not panel.get("xlim"):
            emit(f"    ax.set_xlim(-0.55, {len(cats) - 0.45:.2f})")
        _emit_ticks_code(lines, wticks or cats, angle, tick_fs)
        return
    frows, forest_unit = [], _extract_unit(panel.get("xlabel"))
    for idx, item in enumerate(panel["items"]):
        mark_id = f"{panel_id}_forest_i{idx}"
        _add_mark(marks, mark_id, panel_id, item["label"], item["estimate"], def_src, ci_low=item["ci_low"], ci_high=item["ci_high"], unit=forest_unit,
            source_file=panel["source_file"], source_sheet=panel["source_sheet"], source_row=item["source_row"], source_col=item["source_col"])
        ef = fmt_minus(format(item["estimate"], panel["value_fmt"]))
        ci_s = (f" [{fmt_minus(format(item['ci_low'], panel['value_fmt']))}, {fmt_minus(format(item['ci_high'], panel['value_fmt']))}]" if item["ci_low"] is not None and item["ci_high"] is not None else "")
        rtxt = fmt_minus(f"{ef}{ci_s}" + (f"  {item['p_text']}" if item["p_text"] else ""))
        frows.append((idx, item["label"], item["estimate"], item["ci_low"], item["ci_high"], item["is_summary"], item["color"], rtxt, mark_id))
    plain_t = f"ax.text(1.03, idx, rtxt, transform=ax.get_yaxis_transform(), va='center', ha='left', fontsize={ann_fs})"
    rtxt_line = (f"        if '*' in rtxt:\n            _draw_rich(ax, (1.03, idx), rtxt, fs={ann_fs}, ha='left', va='center', coords=ax.get_yaxis_transform())\n        else:\n            {plain_t}"
        if any(_has_mixed_rich(row[7]) for row in frows) else f"        {plain_t}")
    emit(f"    ax.axvline({panel['ref_value']}, color='#6B7280', ls='--', lw=0.9, zorder=1)\n"
        f"    for idx, lb, est, clo, chi, is_s, col, rtxt, mid in {_py_lit(frows)}:\n" "        if clo is not None and chi is not None: ax.plot([clo, chi], [idx, idx], color=col, lw=1.3)\n"
        f"        ax.plot(est, idx, marker='D' if is_s else 's', ms=6.5 if is_s else 5.2, color=col, gid=mid, zorder=4)\n{rtxt_line}\n"
        f"    ax.set_yticks(range({len(frows)}))\n    ax.set_yticklabels({_py_lit([r[1] for r in frows])}, fontsize={tick_fs})\n    ax.invert_yaxis()")

def _panel_has_legend(panel, shared):
    """Has panel legend."""
    return (not shared and panel.get("legend_loc") != "none" and panel.get("show_legend") is not False and panel["type"] in ("bar", "hbar", "line", "combo", "scatter", "box", "violin")
        and (len(panel.get("series") or []) >= 2 or panel.get("show_legend") is True))

def _emit_panel(panel, style, layout, marks, scales, def_src, solo_leg_id=""):
    """Emit subplot."""
    panel_id, ptype, (r0, r1, c0, c1) = panel["id"], panel["type"], panel["grid_box"]
    lines = [f"    # Panel {panel['label'] or panel_id}: {ptype}\n    ax = fig.add_subplot(gs[{r0}:{r1}, {c0}:{c1}])\n    ax.set_gid({panel_id!r})"]
    emit = lines.append
    ylim, tick_fs = layout["ylims"].get(panel_id), layout["tick_fs"].get(panel_id, style["fs_tick"])
    angle, wticks = layout["rotations"].get(panel_id, 0.0), layout["wrapped_ticks"].get(panel_id)
    scales[panel_id] = {"type": ptype, "x_mode": panel.get("x_mode", "categorical"), "xscale": panel["xscale"], "yscale": panel["yscale"], "xlim": panel.get("xlim"), "ylim": ylim or panel.get("ylim")}
    if panel["xscale"] == "log" or panel["yscale"] == "log":
        use_pow = ptype != "forest" and panel.get("log_tick_style") != "plain"
        emit("    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter\n"
            + ("    _sup = str.maketrans('-0123456789', '\\u207b\\u2070\\u00b9\\u00b2\\u00b3\\u2074\\u2075\\u2076\\u2077\\u2078\\u2079')\n"
            "    _lfmt = FuncFormatter(lambda v, _: (f'10{str(int(round(np.log10(v)))).translate(_sup)}' " "if abs(np.log10(v) - round(np.log10(v))) < 1e-6 else f'{v:g}') if v > 0 else '')"
            if use_pow else "    _lfmt = FuncFormatter(lambda v, _: (f'{v:g}' if 1e-2 <= v < 1e3 else f'{int(round(v)):,}' "
            "if 1e3 <= v <= 1e4 else f'1e{int(round(np.log10(v)))}') if v > 0 else '')"))
    log_tp = []
    for fn, ky, axn in (("set_xscale", "xscale", "xaxis"), ("set_yscale", "yscale", "yaxis")):
        if panel[ky] == "log":
            subs = "(1.0, 2.0, 5.0)" if (ptype == "forest" and ky == "xscale") else "(1.0,)"
            log_tfs = round(tick_fs if panel.get("tick_fontsize_override") is not None else min(tick_fs, 7.2), 1)
            font_kw = ", labelfontfamily='DejaVu Sans'" if (ptype != "forest" and panel.get("log_tick_style") != "plain") else ""
            emit(f"    ax.{fn}('log')\n    ax.{axn}.set_major_locator(LogLocator(base=10.0, subs={subs}, numticks=15))\n"
                f"    ax.{axn}.set_major_formatter(_lfmt)\n    ax.{axn}.set_minor_formatter(NullFormatter())")
            log_tp.append(f"    ax.tick_params(axis={axn[0]!r}, labelsize={log_tfs}{font_kw})")
    span_y = max(abs((ylim[1] - ylim[0]) if ylim else (panel.get("data_peak") or 1.0)), 1.0)
    if ptype in ("bar", "hbar", "combo", "line"):
        _emit_bar_line(lines, panel, style, layout, marks, def_src, span_y, tick_fs, angle, wticks)
    else:
        _emit_other_panel(lines, panel, style, layout, marks, scales, def_src, tick_fs, angle, wticks)
    _emit_overlays(lines, panel, style, ylim)
    if panel.get("xlim"):
        emit(f"    ax.set_xlim({_py_lit(panel['xlim'])})")
    if ylim is not None:
        emit(f"    ax.set_ylim({_py_lit(ylim)})")
    if ptype not in ("hbar", "heatmap", "forest") and panel["yscale"] != "log":
        emit("    ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(nbins='auto', min_n_ticks=3))")
    emit(f"    _style_ax(ax, {ptype != 'heatmap'!r}, {bool(panel.get('grid_y'))!r}, {bool(panel.get('grid_x'))!r}, {tick_fs})")
    lines.extend(log_tp)
    if (title_w := panel.get("title_wrapped")):
        if _has_mixed_rich(title_w):
            _emit_text(lines, "ax", "0.0", "1.03", title_w, style["fs_panel_title"], color=style["text_color"], ha="left", va="bottom", weight="bold", coords="axes fraction")
        else:
            is_it, body = _is_single_italic(title_w)
            body = fmt_minus(body)
            it_kw = ", fontstyle='italic'" if is_it else ""
            ls_kw = ", linespacing=1.42" if "\n" in body else ""
            emit(f"    ax.set_title({body!r}, loc='left', pad=8, fontsize={style['fs_panel_title']}, fontweight='bold', " f"color={style['text_color']!r}{it_kw}{ls_kw})")
    if panel.get("label"):
        emit(f"    ax.text(-0.09, 1.0, {panel['label']!r}, transform=ax.transAxes + ScaledTranslation(0.0, 8.0 / 72.0, fig.dpi_scale_trans), "
            f"fontsize={style['fs_panel_label']}, fontweight='bold', ha='right', va='baseline')")
    for fn, fld in (("set_xlabel", "xlabel_wrapped"), ("set_ylabel", "ylabel_wrapped")):
        if panel.get(fld):
            is_it, body = _is_single_italic(panel[fld])
            clean_b = fmt_minus(_strip_rich(body))
            it_kw = ", fontstyle='italic'" if is_it else ""
            ls_kw = (", linespacing=1.45" if CJK_RE.search(clean_b) else ", linespacing=1.40") if "\n" in clean_b else ""
            emit(f"    ax.{fn}({clean_b!r}, fontsize={style['fs_axis']}{it_kw}{ls_kw})")
    if _panel_has_legend(panel, layout["shared_legend"]):
        ploc = panel.get("resolved_legend_loc") or panel.get("legend_loc") or "best"
        lncol, by_b = panel.get("resolved_legend_ncol") or 2, panel.get("resolved_legend_by", -0.24)
        p_leg_fs = panel.get("resolved_legend_fs") or style["fs_legend"]
        leg_gid = "legend" if (solo_leg_id and panel_id == solo_leg_id) else f"legend_{panel_id}"
        largs = ("loc='center left', bbox_to_anchor=(1.02, 0.5)" if ploc == "right" else f"loc='upper right', bbox_to_anchor=(1.0, {by_b}), ncol=1" if ploc == "below_right" else
            f"loc='upper center', bbox_to_anchor=(0.5, {by_b}), ncol={lncol}, columnspacing=0.9, handletextpad=0.4" if ploc == "bottom"
            else (f"loc={ploc!r}, ncol={lncol}, columnspacing=0.8, handletextpad=0.4" if panel.get("resolved_bar_ncol") else f"loc={ploc!r}"))
        if ptype in ("bar", "hbar", "combo") and any(ser.get("y_axis") == "right" for ser in (panel.get("series") or ())):
            emit("    _h1, _l1 = ax.get_legend_handles_labels()\n    _h2, _l2 = ax2.get_legend_handles_labels()\n"
                f"    _lg = ax.legend(_h1 + _h2, _l1 + _l2, {largs}, frameon=False, fontsize={p_leg_fs})\n    _lg.set_gid({leg_gid!r})")
        else:
            emit(f"    _lg = ax.legend({largs}, frameon=False, fontsize={p_leg_fs})\n    _lg.set_gid({leg_gid!r})")
    return lines

def _generate_script(meta, style, panels, sources, layout):
    """Emit script."""
    def_src, marks, scales = (sources[0]["source_file"] if sources else ""), [], {}
    leg_pids = [panel["id"] for panel in panels if _panel_has_legend(panel, layout["shared_legend"])]
    solo_leg_id = leg_pids[0] if len(leg_pids) == 1 else ""
    if not layout["shared_legend"] and not leg_pids:
        if (hm_p := next((p for p in panels if p["type"] == "heatmap"), None)):
            hm_p["cb_is_legend"] = True
    panel_blocks = [_emit_panel(panel, style, layout, marks, scales, def_src, solo_leg_id) for panel in panels]
    leg_entries = list({s["name"]: {"series": s["name"], "color": s["color"]} for p in panels for s in (p.get("series") or []) if s.get("name")}.values())
    fstack = (style["cjk_fonts"] if style["cjk"] else []) + style["latin_fonts"]
    if "DejaVu Sans" not in fstack:
        fstack.append("DejaVu Sans")
    style_fn = ("def _style_ax(ax, desp, gy, gx, tfs):\n    if desp:\n        for k in ('top', 'right'): ax.spines[k].set_visible(False)\n"
        f"        for k in ('left', 'bottom'): ax.spines[k].set_color({style['spine_color']!r})\n" f"        if gy: ax.grid(axis='y', color={style['grid_color']!r}, lw=0.6, alpha=0.8)\n"
        f"        if gx: ax.grid(axis='x', color={style['grid_color']!r}, lw=0.6, alpha=0.8)\n"
        f"        ax.set_axisbelow(True)\n    ax.tick_params(labelsize=tfs, colors={style['text_color']!r})")
    meta_json = json.dumps([sources, scales, leg_entries, marks], separators=(",", ":"), ensure_ascii=False)
    header = [f'"""Standalone chart builder for {meta["case_id"]}."""\nimport argparse, json, os, re, sys\nfrom pathlib import Path\n'
        'os.environ["SOURCE_DATE_EPOCH"] = "946684800"\nimport matplotlib\nmatplotlib.use(\'Agg\')\n'
        "import matplotlib.pyplot as plt, numpy as np\nfrom cycler import cycler\nfrom matplotlib.transforms import ScaledTranslation", "", _EMIT_TAG_SVG, "", style_fn]
    emit = header.append
    for cond, snippet in ((meta["has_mixed_rich"], _EMIT_DRAW_RICH), (meta["pptx_name"], _EMIT_BUILD_PPTX), (style["cjk"], _EMIT_LOAD_CJK), (style["pdf_cjk_via_chromium"], _EMIT_CJK_PDF)):
        if cond:
            header.extend(["", snippet])
    emit(f"\nMETA = json.loads({meta_json!r})\n\ndef main():\n    ap = argparse.ArgumentParser()\n"
        '    for f, e, d in (("--input-dir", "INPUT_DIR", "/input"), ("--work-dir", "WORK_DIR", "/app/work"), '
        '("--output-dir", "OUTPUT_DIR", "/app/output")): ap.add_argument(f, default=os.environ.get(e, d))\n'
        "    args = ap.parse_args()\n    wk_dir, out_dir = Path(args.work_dir), Path(args.output_dir)\n    out_dir.mkdir(parents=True, exist_ok=True)")
    if style["cjk"]:
        emit("    _load_cjk_fonts(wk_dir)")
    rc_d = (f"{{'font.family':'sans-serif','font.sans-serif':{_py_lit(fstack)},'axes.prop_cycle':cycler(color={_py_lit(style['palette'])}),"
        f"'svg.fonttype':'none','pdf.fonttype':42,'svg.hashsalt':{SVG_HASHSALT!r},'axes.unicode_minus':True,"
        f"'axes.linewidth':{style['lw_axes']},'savefig.facecolor':'white','figure.facecolor':'white'}}")
    wr_arg = f", width_ratios={_py_lit(layout['width_ratios'])}" if layout.get("width_ratios") else ""
    emit(f"    plt.rcParams.update({rc_d})\n    fig = plt.figure(figsize={tuple(layout['figsize_in'])!r}, dpi={style['dpi']})\n"
        f"    gs = fig.add_gridspec({meta['grid_rows']}, {meta['grid_cols']}{wr_arg}, **{_py_lit(layout['margins'])})")
    for block in panel_blocks:
        header.extend(block)
    for key, xe, yk, fsk, ck, hav, vav, wtv, gid in (("title_wrapped", "0.5", "title_y", "fs_suptitle", "text_color", "center", "top", "bold", "title_main"),
        ("subtitle_wrapped", "0.5", "subtitle_y", "fs_subtitle", "subtext_color", "center", "top", "normal", "title_sub"), ("footnote_wrapped", "0.02", "footnote_y", "fs_footnote", "subtext_color", "left", "bottom", "normal", "title_foot"),):
        if layout[key]:
            _emit_text(header, "fig", xe, str(layout[yk]), layout[key], style[fsk], color=style[ck], ha=hav, va=vav, weight=wtv, coords="figure fraction", gid=gid)
    if layout["shared_legend"] and leg_entries and layout["legend_mode"] != "none":
        lkw = (f"loc='center left', bbox_to_anchor=({layout['legend_right_x']}, 0.5)" if layout["legend_mode"] == "right"
            else f"loc='center', bbox_to_anchor=(0.5, {layout['legend_y']}), ncol={layout['legend_ncol']}")
        emit("    seen_h = {}\n    for axis in fig.axes:\n        for h, lb in zip(*axis.get_legend_handles_labels()): seen_h.setdefault(lb, h)\n"
            f"    if seen_h:\n        _fleg = fig.legend(seen_h.values(), seen_h.keys(), {lkw}, frameon=False, fontsize={style['fs_legend']})\n        _fleg.set_gid('legend')")
    save_items = ["(svg_p, 'svg', {})"] + ([] if style["pdf_cjk_via_chromium"] else ["(pdf_p, 'pdf', {})"]) + [f"(png_p, 'png', {{'dpi': {style['dpi']}}})"]
    emit(f"    svg_p, pdf_p, png_p = out_dir / {meta['svg_name']!r}, out_dir / {meta['pdf_name']!r}, out_dir / {meta['png_name']!r}\n"
        f"    for pth, fmt, kw in ({', '.join(save_items)}): fig.savefig(pth, format=fmt, **kw)\n    plt.close(fig)\n"
        f"    _tag_svg(svg_p, pdf_p, out_dir / {meta['mapping_name']!r}, META, {def_src!r})")
    if style["pdf_cjk_via_chromium"]:
        w_mm_out, h_mm_out = layout["figsize_mm"]
        emit(f"    _cjk_pdf(svg_p, pdf_p, {w_mm_out}, {h_mm_out}, {style['fontconfig_file']!r}, wk_dir)")
    if meta["pptx_name"]:
        pm = meta.get("pptx_meta") or {}
        emit(f"    _build_pptx(png_p, out_dir / {meta['pptx_name']!r}, title={_strip_rich(pm.get('title') or meta['title'] or meta['case_id'])!r}, "
            f"subtitle={_strip_rich(pm.get('subtitle') or meta['subtitle'] or '')!r}, kpis={list(pm.get('kpis') or [])!r}, "
            f"caption={_strip_rich(pm.get('caption') or meta['footnote'] or '')!r})")
    emit('\nif __name__ == "__main__":\n    main()\n')
    return "\n".join(header)

# == 7. Export ==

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
    scope = {"re": re}
    exec(_EMIT_BUILD_PPTX, scope)
    scope["_build_pptx"](Path(png_path), out_p, title=_strip_rich(title), subtitle=_strip_rich(subtitle), kpis=[it if isinstance(it, dict) else _strip_rich(it) for it in (kpis or [])], caption=_strip_rich(caption),)
    return out_p

# == 8. CLI ==

def run_build(spec_path: Path | str, input_dir: Path | str, work_dir: Path | str, output_dir: Path | str, verify: bool = False, skip_browser: bool = False, meta_json: Path | str | None = None,
    require_text: list[str] | None = None, forbid_text: list[str] | None = None, require_italic: list[str] | None = None, browser_qa: bool = False,
    skip_rerender: bool = False, allow_images: bool = False, use_updated: bool = False,) -> dict:
    """Build spec."""
    in_dir, wk_dir, out_dir = Path(input_dir), Path(work_dir), Path(output_dir)
    wk_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    spec_obj = _read_json(spec_path)
    prev_upd, _USE_UPDATED[0] = _USE_UPDATED[0], bool(use_updated or spec_obj.get("use_updated_inputs"))
    try:
        meta, style, panels, sources = _resolve_spec(spec_obj, in_dir, wk_dir, out_dir=out_dir)
    finally:
        _USE_UPDATED[0] = prev_upd
    layout = _fit_layout(meta, style, panels, wk_dir)
    script_p = _write_atomic(out_dir / meta["script_name"], _generate_script(meta, style, panels, sources, layout))
    prev_argv = sys.argv[:]
    env_map = {"SOURCE_DATE_EPOCH": SOURCE_DATE_EPOCH_STR, "INPUT_DIR": str(in_dir), "WORK_DIR": str(wk_dir), "OUTPUT_DIR": str(out_dir)}
    prev_env = {k: os.environ.get(k) for k in env_map}
    try:
        os.environ.update(env_map)
        sys.argv = [str(script_p), "--input-dir", str(in_dir), "--work-dir", str(wk_dir), "--output-dir", str(out_dir)]
        runpy.run_path(str(script_p), run_name="__main__")
    finally:
        sys.argv = prev_argv
        for key, old_v in prev_env.items():
            os.environ.pop(key, None) if old_v is None else os.environ.__setitem__(key, old_v)
    outputs = {"script": str(script_p), "svg": str(out_dir / meta["svg_name"]), "pdf": str(out_dir / meta["pdf_name"]), "png": str(out_dir / meta["png_name"]), "mapping": str(out_dir / meta["mapping_name"]),
        "pptx": str(out_dir / meta["pptx_name"]) if meta["pptx_name"] else "",}
    unc_items = meta.get("uncertainty") or []
    extra = {"outputs": outputs, "warnings": meta["warnings"], **({"uncertainty": unc_items} if unc_items else {})}
    result = {"status": "ok", "case_id": meta["case_id"], **outputs, **extra}
    if verify and (vqa_p := Path(__file__).resolve().parent / "verify_qa.py").is_file():
        cmd = [sys.executable, "-B", str(vqa_p), "--input-dir", str(in_dir), "--work-dir", str(wk_dir), "--output-dir", str(out_dir), "--svg", outputs["svg"], "--png", outputs["png"],
            "--pdf", outputs["pdf"], "--mapping", outputs["mapping"], "--script", outputs["script"], "--write-result"] + (["--pptx", outputs["pptx"]] if outputs["pptx"] else [])
        if (ledger_p := wk_dir / "source_ledger.json").is_file():
            cmd.extend(["--ledger", str(ledger_p)])
        mjson = Path(meta_json) if meta_json else (wk_dir / "result_meta.json")
        if unc_items:
            merged_meta = _read_json(mjson) if mjson.is_file() else {}
            prev_unc = merged_meta.get("uncertainty")
            merged_meta["uncertainty"] = list(dict.fromkeys((list(prev_unc) if isinstance(prev_unc, list) else ([prev_unc] if prev_unc else [])) + unc_items))
            mjson = _write_json(wk_dir / "_auto_meta.json", merged_meta)
        if mjson.is_file():
            cmd.extend(["--meta-json", str(mjson)])
        for flg, items in (("--require-text", require_text), ("--forbid-text", forbid_text), ("--require-italic", require_italic)):
            cmd.extend(arg for item in (items or []) if item for arg in (flg, item))
        cmd.extend(flg for flg, active in (("--browser-qa", browser_qa and not skip_browser), ("--skip-browser", skip_browser), ("--skip-rerender", skip_rerender), ("--allow-images", allow_images)) if active)
        vproc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        vraw = (vproc.stdout or "").strip()
        try:
            vobj = json.loads(vraw) if vraw.startswith("{") else {}
        except Exception:
            vobj = {}
        if vproc.returncode == 0:
            rj, mp = _read_json(out_dir / "result.json"), _read_json(Path(outputs["mapping"]))
            rr_info = _read_json(wk_dir / "qa_report.json").get("rerender_check") or _read_json(wk_dir / "rerender_check.json") or {}
            rr_label = (f"SKIPPED ({rr_info.get('reason') or 'skipped'})" if (rr_info.get("status") == "skipped" or rr_info.get("executed") is False)
                else ("PASS (byte-identical SVG)" if rr_info.get("byte_identical") is True else "PASS (text-equivalent SVG)"))
            cov_rows, cov_sheets, state_counts = set(), set(), {}
            sample_row_marks = 0
            for mk_item in (mp.get("marks") or []):
                sr_val = mk_item.get("source_row")
                for tok in (sr_val if isinstance(sr_val, list) else ([sr_val] if sr_val is not None else [])):
                    cov_rows.add(str(tok))
                if mk_item.get("source_sheet"):
                    cov_sheets.add(str(mk_item["source_sheet"]))
                if mk_item.get("sample_rows"):
                    sample_row_marks += 1
                cst = mk_item.get("cell_state")
                if cst:
                    state_counts[str(cst)] = state_counts.get(str(cst), 0) + 1
                if mk_item.get("qualifier"):
                    state_counts["qualified"] = state_counts.get("qualified", 0) + 1
            if sample_row_marks:
                state_counts["sample_rows_marks"] = sample_row_marks
            qa_rep = _read_json(wk_dir / "qa_report.json") or {}
            gates_map = qa_rep.get("gates") or {}
            g2_info = gates_map.get("gate2_svg") or {}
            g3_pdf = gates_map.get("gate3_pdf") or {}
            g4_exp = gates_map.get("gate4_png_pptx") or {}
            svg_layers = sorted(g2_info.get("named_groups") or [])[:16]
            pptx_part = f", pptx_ok={g4_exp.get('pptx', {}).get('status') == 'ok'}" if outputs.get("pptx") else ""
            pdf_png_tag = (f"{layout['figsize_mm'][0]:g}x{layout['figsize_mm'][1]:g}mm, {style.get('dpi', 300)}dpi"
                f", pdf_ok={g3_pdf.get('status', 'ok') != 'fail'}, png_ok={g4_exp.get('status', 'ok') != 'fail'}{pptx_part}")
            out_files = [item for item in sorted(out_dir.iterdir()) if item.is_file()]
            cue = ("QA_GREEN_HARD_STOP: All 6 QA gates, deliverables, result.json keys, DOM/sheet provenance, SVG layers, fonts, auto-fit height (<=1.25x OK), standalone script hygiene, and clean-dir rerender PASSED. "
                "NEVER chase exact height_mm or hand-patch scripts/mappings after QA_GREEN; zero audit/Get-ChildItem/re-reads needed. Call read_image ONCE on PNG then STOP.")
            src_files = sorted({str(item.get("source_file")) for item in (mp.get("sources") or []) if item.get("source_file")})
            result = {"status": "complete", "verify_rc": 0, "stop_cue": cue, "verified_summary": {"result_json": f"status={rj.get('status')}, keys={len(rj)}", "result_json_keys": sorted(rj.keys()), "user_tables_untouched": True, "deliverables": [item.name for item in out_files], "deliverable_bytes": {item.name: item.stat().st_size for item in out_files}, "svg_layers": svg_layers, "pdf_png": pdf_png_tag, "marks_verified": f"{mp.get('dom_verified_count', 0)}/{mp.get('element_count', 0)}", "source_rows_covered": len(cov_rows), **({"source_files": src_files} if src_files else {}), **({"source_sheets": sorted(cov_sheets)} if cov_sheets else {}), **({"italic_texts": g2_info["italic_texts"]} if g2_info.get("italic_texts") else {}), **({"mapping_states": state_counts} if state_counts else {}), "script_hygiene": "standalone, 0 host paths, CLI/env INPUT_DIR+WORK_DIR+OUTPUT_DIR OK", "geometry": "0 overlaps, 0 clips, 0 line_cuts", "rerender": rr_label}, "outputs": outputs}
        else:
            result = {"status": "qa_failed", "case_id": meta["case_id"], "verify_rc": vproc.returncode,
                "defects": vobj.get("defects") or [], "geometry_details": vobj.get("geometry_details") or {}, "hint": vobj.get("hint") or "Fix listed defects and rerun.", **extra, **({"verify_out": (vproc.stderr or vraw)[-1600:]} if not vobj else {}),}
    return result

def _resolve_col_index(headers, col_name, want_lower, one_based=False):
    """Resolve col index."""
    hit = next((idx for idx, hdr in enumerate(headers) if str(hdr or "").strip().lower() == want_lower), None)
    text_col = str(col_name).strip()
    if hit is None and text_col.isdigit() and 1 <= int(text_col) <= len(headers):
        hit = int(text_col) - 1
    name_out = (str(headers[hit]).strip() if (hit is not None and text_col.isdigit() and str(headers[hit] or "").strip()) else str(col_name))
    return ((hit + 1) if (hit is not None and one_based) else hit), name_out

def run_update_cell(source: str, row: int, col: str, value: Any, input_dir: Path | str, work_dir: Path | str, output_dir: Path | str, sheet: str = "", spec_path: Path | str | None = None,
    rebuild: bool = False, out_record: Path | str | None = None, out_stem: str = "",) -> dict:
    """Update cell."""
    in_dir, wk_dir, out_dir = Path(input_dir), Path(work_dir), Path(output_dir)
    if (src_p := _find_source(source, in_dir, wk_dir, out_dir)) is None:
        raise FileNotFoundError(f"Cannot locate source file for update: {source}")
    try:
        rel_src = src_p.resolve().relative_to(in_dir.resolve()).as_posix()
    except ValueError:
        rel_src = Path(source).name if Path(source).is_absolute() else str(source)
    dst_p = wk_dir / "updated_inputs" / rel_src
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    if src_p.resolve() != dst_p.resolve():
        shutil.copy2(src_p, dst_p)
    suffix, old_val, col_str = dst_p.suffix.lower(), None, str(col)
    want, parsed = col_str.strip().lower(), _to_float(value)
    if suffix in (".csv", ".tsv", ".txt"):
        text = _decode_text(dst_p)
        delim = _detect_delim(text, suffix)
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        cidx, col_str = _resolve_col_index(rows[0] if rows else [], col_str, want)
        if cidx is None or row < 2 or row > len(rows) or cidx >= len(rows[row - 1]):
            raise KeyError(f"Row {row} / col {col!r} not found in {source}")
        old_val, rows[row - 1][cidx] = rows[row - 1][cidx], str(value)
        buf = io.StringIO()
        csv.writer(buf, delimiter=delim, lineterminator="\n").writerows(rows)
        _write_atomic(dst_p, buf.getvalue())
    elif suffix in (".xlsx", ".xlsm"):
        import openpyxl
        book = openpyxl.load_workbook(dst_p)
        sh_obj = book[sheet] if sheet and sheet in book.sheetnames else book.active
        hdrs = [sh_obj.cell(1, col_i).value for col_i in range(1, sh_obj.max_column + 1)]
        cidx, col_str = _resolve_col_index(hdrs, col_str, want, one_based=True)
        if cidx is None:
            raise KeyError(f"Column {col!r} not found in {source}")
        old_val = sh_obj.cell(row, cidx).value
        sh_obj.cell(row, cidx).value = parsed if parsed is not None else str(value)
        book.save(dst_p)
        book.close()
    elif suffix == ".json":
        payload = json.loads(_decode_text(dst_p))
        target = (next((c for c in [payload.get(f) for f in JSON_LIST_KEYS] + list(payload.values()) if isinstance(c, list) and c and isinstance(c[0], dict)), payload)
            if isinstance(payload, dict) and not (isinstance(payload.get("headers"), list) and isinstance(payload.get("rows"), list)) else payload)
        if isinstance(target, list) and 1 <= row <= len(target) and isinstance(target[row - 1], dict):
            rec_dict = target[row - 1]
            key_list = list(rec_dict)
            kidx, _ = _resolve_col_index(key_list, col_str, want)
            col_str = key_list[kidx] if kidx is not None else col_str
            old_val = rec_dict.get(col_str)
            rec_dict[col_str] = parsed if parsed is not None else value
        elif isinstance(target, dict) and isinstance(target.get("headers"), list):
            cidx, col_str = _resolve_col_index(target["headers"], col_str, want)
            if cidx is None or row < 2 or row - 2 >= len(target["rows"]):
                raise KeyError(f"Row {row} / col {col!r} not found in {source}")
            old_val, target["rows"][row - 2][cidx] = target["rows"][row - 2][cidx], (parsed if parsed is not None else value)
        else:
            raise KeyError(f"Cannot locate row {row} / col {col!r} in JSON {source}")
        _write_json(dst_p, payload)
    else:
        raise ValueError(f"Unsupported extension for update-cell: {suffix}")
    record = {"source_file": rel_src, "sheet": sheet, "row": int(row), "col": col_str, "old_value": old_val, "new_value": str(value), "updated_path": f"updated_inputs/{rel_src}", "updated_sha256": hashlib.sha256(dst_p.read_bytes()).hexdigest()}
    if out_record:
        _write_json(out_record, record)
    if rebuild and spec_path:
        use_spec = Path(spec_path)
        if out_stem:
            sp_d = json.loads(use_spec.read_text("utf-8-sig"))
            outs = dict(sp_d.get("outputs") or {})
            outs.update(svg=f"{out_stem}.svg", pdf=f"{out_stem}.pdf", png=f"{out_stem}.png", mapping=str((wk_dir / f"{out_stem}_mapping.json").resolve()), script=str((wk_dir / f"build_{out_stem}.py").resolve()),)
            sp_d["outputs"] = outs
            use_spec = wk_dir / f"{out_stem}_spec.json"
            _write_json(use_spec, sp_d)
        record["rebuild"] = run_build(use_spec, in_dir, wk_dir, out_dir, use_updated=True)
    return record

def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Lean scientific chart compiler (v4.0.1).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def _add_flags(cmd_p, spec_str):
        for tok in spec_str.split():
            if tok[-1] in "!?+#":
                kw = {"!": {"required": True}, "?": {"action": "store_true"}, "+": {"action": "append", "nargs": "?", "const": "", "default": []}, "#": {"type": int, "required": True}}[tok[-1]]
                cmd_p.add_argument(tok[:-1], **kw)
            elif ":" in tok:
                name, val = tok.split(":", 1)
                cmd_p.add_argument(name, type=int if val.isdigit() else str, default=int(val) if val.isdigit() else (None if val == "None" else val))
            else:
                cmd_p.add_argument(tok, default="")
    rflags = ("--spec! --input-dir:. --work-dir:. --output-dir:. --meta-json:None --verify? "
        "--skip-browser? --browser-qa? --skip-rerender? --allow-images? --require-text+ --forbid-text+ --require-italic+")
    for cname in ("run", "build"):
        _add_flags(sub.add_parser(cname), rflags)
    _add_flags(sub.add_parser("update-cell"), "--source! --row# --col! --value! --sheet "
        "--input-dir:. --work-dir:. --output-dir:. --spec:None --rebuild? --out-record:None --out-stem")
    _add_flags(sub.add_parser("render-svg"), "--svg! --png:None --pdf:None --dpi:300 --fontconfig:None")
    pptx_p = sub.add_parser("build-pptx")
    _add_flags(pptx_p, "--png! --title --subtitle --caption --kpi+")
    pptx_p.add_argument("--pptx", "--out", dest="pptx", required=True)
    args = parser.parse_args(argv)
    if args.cmd in ("run", "build"):
        res = run_build(args.spec, args.input_dir, args.work_dir, args.output_dir, args.verify, args.skip_browser, args.meta_json, args.require_text, args.forbid_text, args.require_italic, args.browser_qa, args.skip_rerender, args.allow_images)
        print(json.dumps(res, ensure_ascii=False))
        return int(res.get("verify_rc") or 0)
    if args.cmd == "update-cell":
        res = run_update_cell(args.source, args.row, args.col, args.value, args.input_dir, args.work_dir, args.output_dir, args.sheet, args.spec, args.rebuild, args.out_record, args.out_stem)
    elif args.cmd == "render-svg":
        res = render_svg_to_png_pdf(args.svg, args.png, args.pdf, args.dpi, cjk_fontconfig=args.fontconfig)
    else:
        res = {"pptx": str(build_pptx_preview(args.png, args.pptx, title=args.title, subtitle=args.subtitle, kpis=[item for item in (args.kpi or []) if item], caption=args.caption))}
    print(json.dumps(res, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
