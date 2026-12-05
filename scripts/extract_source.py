#!/usr/bin/env python3
"""Step 1: Lossless scientific source ingestion into a frozen `source_ledger.json` (v2.1)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, csv, io, json, math, os, posixpath, re, shutil, subprocess, tempfile, time, zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
  sys.path.insert(0, str(SCRIPTS_DIR))

import probe_env as pe
from probe_env import ensure_utf8_stdio, safe_print_json, sha256_file, walk_material_files

ensure_utf8_stdio()

EXPLICIT_MISSING_TOKENS = set("na n/a nan nr n.r. nd n.d. null missing unreported #n/a #value! #ref! #div/0! #name? #num! #null! 未报告 未检出 缺失".split())
NUMERIC_ONLY_MISSING_TOKENS = {"none", "-", "--", "—", "–", ""}
FREE_TEXT_COL_HINTS = set("note notes comment comments remark remarks revision_note description memo".split())
RASTER_IMAGE_EXTS = set(".png .jpg .jpeg .tif .tiff".split())
PRIMARY_DATA_EXTS = set(".csv .tsv .xlsx .xls .xlsm .ods .json .pdf .svg".split())
BINARY_EXTS = set(".png .jpg .jpeg .tif .tiff .gif .bmp .webp .ico .zip .gz .tar .bz2 .xz .7z .rar .h5 .hdf5 .npy .npz .parquet .feather .pkl .pickle .bin .exe .dll .so .dylib .ttf .otf .ttc .woff .woff2 .rds .rdata .mat .sav .pzfx .opju .ai .eps .emf .wmf .svgz .db .sqlite".split())
MAX_PREVIEW_ROWS, PDF_MAX_ROWS, MAX_MISSING_CELLS = 50, 500, 150
_THOUSANDS_RE = re.compile(r"^[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?$")
_DEC_COMMA_RE = re.compile(r"^[+-]?\d+,\d+$")
_SUP_TRANS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_SCI_RE = re.compile(r"^(?:([+-]?(?:\d+(?:[.,]\d+)?|\.\d+))\s*[×xX*·]\s*|([+-]?))10(?:\s*\^\s*\{?\s*([+-]?\d+)\s*\}?|([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+))$")
_PM_SPLIT_RE = re.compile(r"^\s*(.+?)\s*(?:±|\+/-)\s*(.+?)\s*$")
_MD_SEP_CELL_RE = re.compile(r"^:?-{2,}:?$")
_SYMBOL_PUA_MAP = str.maketrans({"\uf06d": "μ", "\uf0b1": "±", "\uf0b4": "×", "\uf0a3": "≤", "\uf0b3": "≥", "\uf061": "α", "\uf062": "β", "\uf067": "γ", "\uf064": "δ", "\uf044": "Δ"})
_LIGATURE_MAP = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"})
_NEW_TABLE_RE = re.compile(r"^\s*(?:Table\s+S?\d+[A-Za-z]?(?!\s*[\.,:：\-—–]?\s*[\(（\[]?\s*cont(?:inued|\.(?!\w)|\b))(?:\s*[\.:：\-—–|]\s*|\s*$|\s+(?!(?-i:[a-z]{2,}\b)))|表\s*S?\d+[A-Za-z]?(?!\s*[\.,，、:：\-—–]?\s*[\(（\[]?\s*(?:续|cont(?:inued|\.(?!\w)|\b))))", re.I | re.M)
_CONT_TABLE_RE = re.compile(r"^\s*(?:续表|Table\s+S?\d+[A-Za-z]?\s*[\.,:：\-—–]?\s*[\(（\[]?\s*cont(?:inued|\.(?!\w)|\b)|表\s*S?\d+[A-Za-z]?\s*[\.,，、:：\-—–]?\s*[\(（\[]?\s*(?:续|cont(?:inued|\.(?!\w)|\b)))", re.I | re.M)
_INLINE_DATA_KEYS = tuple("data table tables rows series values".split())
_CONTRACT_SKIP_KEYS = frozenset("output_contract result_schema constraints deliverables required_files expected_outputs required_outputs artifacts figure_spec requirements metadata".split())
_FILE_SPEC_KEYS = frozenset("path file filename required optional format description type note notes".split())

def _lname(tag: Any) -> str:
  return (tag.rsplit("}", 1)[-1] if "}" in tag else tag) if isinstance(tag, str) else ""

def _parse_scalar_num(text: str) -> tuple[float | None, bool]:
  norm = text.strip().replace("−", "-").replace("–", "-")
  if norm.endswith("%"): norm = norm[:-1].rstrip()
  if not norm: return None, False
  if (sm := _SCI_RE.match(norm)):
    mant = sm.group(1) if sm.group(1) is not None else f"{sm.group(2) or ''}1"
    if "," in mant:
      if not _DEC_COMMA_RE.match(mant): return None, False
      mant = mant.replace(",", ".")
    exp_s = sm.group(3) if sm.group(3) is not None else sm.group(4).translate(_SUP_TRANS)
    try:
      val = float(f"{mant}e{exp_s}") if re.match(r"^[+-]?\d+$", exp_s) else float("nan")
      return (val, False) if math.isfinite(val) else (None, False)
    except (ValueError, OverflowError): return None, False
  if "," in norm:
    norm = norm.replace(",", "") if _THOUSANDS_RE.match(norm) else (norm.replace(",", ".") if _DEC_COMMA_RE.match(norm) else "")
    if not norm: return None, False
  try:
    val = float(norm)
    return (val, False) if math.isfinite(val) else (None, True)
  except (ValueError, OverflowError): return None, False

def _parse_cell(raw: Any) -> tuple[str, float | None, str]:
  if raw is None: return "", None, "numeric_blank"
  s = str(raw).strip(); low = s.lower()
  if low in EXPLICIT_MISSING_TOKENS: return s, None, "explicit"
  if low in NUMERIC_ONLY_MISSING_TOKENS: return s, None, "numeric_blank"
  if ("±" in s or "+/-" in s) and (pm := _PM_SPLIT_RE.match(s)):
    lhs, rhs = pm.group(1).strip(), pm.group(2).strip()
    am = EXPLICIT_MISSING_TOKENS | NUMERIC_ONLY_MISSING_TOKENS
    lm, rm = lhs.lower() in am, rhs.lower() in am
    ln = None if lm else _parse_scalar_num(lhs)[0]
    rn = None if rm else _parse_scalar_num(rhs)[0]
    if ln is not None and rn is not None: return s, ln, ""
    if (ln is not None and rm) or (lm and (rn is not None or rm)): return s, ln, "explicit"
    return s, None, ""
  val, nonfin = _parse_scalar_num(s)
  return (s, None, "explicit") if nonfin else ((s, val, "") if val is not None else (s, None, ""))

def _dedup_headers(raw_headers: list[Any]) -> list[str]:
  out, seen = [], {}
  for i, h in enumerate(raw_headers):
    base = str(h).strip() if (h is not None and str(h).strip()) else f"col_{i}"
    cnt = seen.get(base, 0) + 1; seen[base] = cnt
    cand = base if cnt == 1 else f"{base}_{cnt}"
    while cnt > 1 and cand in seen: cnt += 1; cand = f"{base}_{cnt}"
    seen[cand] = max(seen.get(cand, 0), 1); out.append(cand)
  return out

def _is_numeric_column(col_name: str, raw_col_values: list[Any]) -> bool:
  if col_name.strip().lower() in FREE_TEXT_COL_HINTS: return False
  ne = nc = 0
  for v in raw_col_values:
    s, num, miss = _parse_cell(v)
    if num is not None: nc += 1; ne += 1
    elif s and miss not in ("explicit", "numeric_blank"): ne += 1
  return nc > 0 and (nc / max(ne, 1)) >= 0.5

def _read_text_auto(path: Path) -> tuple[str, str]:
  raw = path.read_bytes()
  if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
    try: return raw.decode("utf-32"), "utf-32"
    except UnicodeDecodeError: pass
  elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
    try: return raw.decode("utf-16"), "utf-16"
    except UnicodeDecodeError: pass
  for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
    try: return raw.decode(enc), enc
    except UnicodeDecodeError: continue
  return raw.decode("utf-8", errors="replace"), "utf-8-replace"

def _compute_numeric_stats(headers: list[str], rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
  return {h: {"count": float(len(ns)), "min": float(min(ns)), "max": float(max(ns))} for h in headers if (ns := [r.get(h) for r in rows if isinstance(r.get(h), (int, float)) and not isinstance(r.get(h), bool)])}

def _mc_fields(mcs: list[dict[str, Any]], m_tot: int, by_col: dict[str, int]) -> dict[str, Any]:
  return {"missing_cells_total": m_tot, "missing_cells_by_column": by_col, "missing_cells_truncated": m_tot > MAX_MISSING_CELLS, "missing_cells": mcs}

def _merge_missing(dst: list[dict[str, Any]], by_col: dict[str, int], mcs: list[dict[str, Any]], m_tot: int, sc: dict[str, int], src_file: str = "") -> int:
  for k, v in sc.items():
    by_col[k] = by_col.get(k, 0) + int(v)
  if (rem := MAX_MISSING_CELLS - len(dst)) > 0 and mcs:
    dst.extend(({"source_file": src_file, **mc} if src_file else mc) for mc in mcs[:rem])
  return m_tot

def _run_txt(cmd: list[str], timeout: int = 20, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
  return subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False)

def _rows_to_records(headers: list[str], data_rows: list[list[Any]], num_cols: dict[str, bool], sheet_name: str = "", row_numbers: list[int] | None = None):
  rows, mcs, m_tot, by_col = [], [], 0, {}
  for idx, r in enumerate(data_rows):
    rn = row_numbers[idx] if (row_numbers and idx < len(row_numbers)) else (idx + 2)
    rec = {"_row_number": rn}
    for ci, h in enumerate(headers):
      rs, num, miss = _parse_cell(r[ci] if ci < len(r) else None)
      rec[h] = rs if ("±" in rs or "+/-" in rs) else (num if num is not None else rs)
      if miss == "explicit" or (miss == "numeric_blank" and num_cols.get(h, False)):
        m_tot += 1
        by_col[h] = by_col.get(h, 0) + 1
        if len(mcs) < MAX_MISSING_CELLS:
          mcs.append({"row_number": rn, "column": h, "raw_value": rs, "row_context": {headers[i]: (str(r[i]).strip() if i < len(r) and r[i] is not None else "") for i in range(min(2, len(headers)))}, **({"sheet": sheet_name} if sheet_name else {})})
    rows.append(rec)
  return rows, mcs, m_tot, by_col

def _build_table_body(headers: list[str], drows: list[list[Any]], rnums: list[int], sheet: str = ""):
  num_cols = {h: _is_numeric_column(h, [r[i] if i < len(r) else None for r in drows]) for i, h in enumerate(headers)}
  rows, mcs, m_tot, by_col = _rows_to_records(headers, drows, num_cols, sheet_name=sheet, row_numbers=rnums)
  return {"headers": headers, "row_count": len(rows), "total_rows": len(rows), "rows_truncated": len(rows) > MAX_PREVIEW_ROWS, "rows": rows[:MAX_PREVIEW_ROWS], "numeric_stats": _compute_numeric_stats(headers, rows), **_mc_fields(mcs, m_tot, by_col)}, mcs, m_tot, by_col

def ingest_delimited(path: Path) -> dict[str, Any]:
  text, enc = _read_text_auto(path)
  sample = "\n".join(text.splitlines()[:5])
  if path.suffix.lower() == ".tsv": delim = "\t"
  else:
    try: delim = csv.Sniffer().sniff(sample, delimiters=",\t;").delimiter
    except Exception:
      tc, sc, cc = sample.count("\t"), sample.count(";"), sample.count(",")
      delim = "\t" if (tc > 0 and tc >= max(sc, cc)) else (";" if sc > cc else ",")
  raw_idx = [(i, r) for i, r in enumerate(csv.reader(io.StringIO(text), delimiter=delim), start=1) if any(c.strip() for c in r)]
  if not raw_idx: return {"kind": "table", "encoding": enc, "delimiter": delim, "headers": [], "row_count": 0, "total_rows": 0, "rows": [], **_mc_fields([], 0, {})}
  body, _, _, _ = _build_table_body(_dedup_headers(raw_idx[0][1]), [r for _, r in raw_idx[1:]], [rn for rn, _ in raw_idx[1:]])
  return {"kind": "table", "encoding": enc, "delimiter": delim, **body}

def run_soffice_isolated(src_path: Path, target_ext: str, out_dir: Path, timeout_s: int = 45) -> Path | None:
  """Run LibreOffice headless with isolated temp HOME + UserInstallation + retry on exit 81."""
  if not (exe := shutil.which("soffice") or shutil.which("libreoffice")): return None
  out_dir.mkdir(parents=True, exist_ok=True)
  for attempt in range(2):
    with tempfile.TemporaryDirectory(prefix="svc_soffice_") as td:
      td_p = Path(td); (prof := td_p / "profile").mkdir(parents=True, exist_ok=True)
      env = {**os.environ, "HOME": str(td_p), "XDG_CONFIG_HOME": str(td_p / ".config"), "XDG_CACHE_HOME": str(td_p / ".cache")}
      cmd = [exe, f"-env:UserInstallation={prof.resolve().as_uri()}", "--headless", "--nologo", "--nodefault", "--nofirststartwizard", "--norestore", "--convert-to", target_ext, "--outdir", str(out_dir), str(src_path)]
      try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s, check=False)
        if proc.returncode == 0 and (exp := out_dir / f"{src_path.stem}.{target_ext}").is_file(): return exp
        if proc.returncode == 81 and attempt == 0: continue
      except Exception: break
  return None

def _col_letter(idx: int) -> str:
  out = ""
  while idx > 0: idx, rem = divmod(idx - 1, 26); out = chr(65 + rem) + out
  return out

def _pack_sheet(name: str, indexed_rows):
  clean = [it for it in indexed_rows if any(v is not None and str(v).strip() != "" for v in it[1])]
  if not clean: return {"sheet": name, "headers": [], "row_count": 0, "total_rows": 0, "rows": [], **_mc_fields([], 0, {})}, [], 0, {}
  bskip = 0
  while len(clean) >= 2 and bskip < 3 and clean[0][2] == 1 and max(clean[1][2], sum(1 for v in clean[1][1] if v is not None and str(v).strip() != "")) >= 3:
    clean.pop(0); bskip += 1
  body, mcs, m_tot, by_col = _build_table_body(_dedup_headers(clean[0][1]), [it[1] for it in clean[1:]], [it[0] for it in clean[1:]], sheet=name)
  return {"sheet": name, "header_row_number": clean[0][0], **body, **({"banner_rows_skipped": bskip} if bskip else {})}, mcs, m_tot, by_col

def _convert_via_soffice(path: Path, prefix: str) -> dict[str, Any] | None:
  with tempfile.TemporaryDirectory(prefix=prefix) as td:
    if (conv := run_soffice_isolated(path, "xlsx", Path(td))) and conv.is_file(): return ingest_xlsx(conv, _recalc_attempted=True)
  return None

def ingest_xlsx(path: Path, _recalc_attempted: bool = False) -> dict[str, Any]:
  ext = path.suffix.lower()
  if ext == ".ods":
    if (conv := _convert_via_soffice(path, "svc_ods_")) is not None: return {**conv, "converted_from_ods": True}
    return {"kind": "binary_asset", "ext": ".ods", "size_bytes": path.stat().st_size, "parse_status": "degraded_fallback", "note": "unsupported_without_soffice", "warnings": ["unsupported_without_soffice: .ods requires soffice"], **_mc_fields([], 0, {})}
  if ext == ".xls":
    try:
      import xlrd
      sheets, all_m, tot_m, by_col = [], [], 0, {}
      for sh in xlrd.open_workbook(str(path)).sheets():
        grid = [[sh.cell_value(r, c) for c in range(sh.ncols)] for r in range(sh.nrows)]
        so, mcs, mt, sc = _pack_sheet(sh.name, [(i + 1, r, sum(1 for v in r if v is not None and str(v).strip() != "")) for i, r in enumerate(grid)])
        sheets.append(so); tot_m += _merge_missing(all_m, by_col, mcs, mt, sc)
      return {"kind": "workbook", "engine": "xlrd", "sheets": sheets, **_mc_fields(all_m, tot_m, by_col)}
    except Exception:
      if (conv := _convert_via_soffice(path, "svc_xls_")) is not None: return {**conv, "converted_from_xls": True}
      raise

  import openpyxl
  use_ro = path.stat().st_size > 5 * 1024 * 1024
  wb = openpyxl.load_workbook(str(path), data_only=True, read_only=use_ro, keep_vba=False)
  sheets, all_m, tot_m, by_col, suspect, by_name = [], [], 0, {}, {}, {}
  try:
    for name in wb.sheetnames:
      ws = wb[name]
      grid = ([list(r) for r in ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=1, max_col=ws.max_column, values_only=True)] if (ws.max_row and ws.max_column) else []) if not use_ro else [list(r) for r in ws.iter_rows(values_only=True)]
      rcnts = [sum(1 for v in r if v is not None and str(v).strip() != "") for r in grid]; mfilled = 0
      if not use_ro and grid:
        for rng in list(ws.merged_cells.ranges):
          c1, r1, c2, r2 = rng.bounds
          if 1 <= r1 <= len(grid) and 1 <= c1 <= len(grid[r1 - 1]) and (tv := grid[r1 - 1][c1 - 1]) is not None and str(tv).strip() != "":
            for rr in range(r1, min(r2, len(grid)) + 1):
              rref = grid[rr - 1]
              for cc in range(c1, min(c2, len(rref)) + 1):
                if (rr, cc) != (r1, c1) and rref[cc - 1] is None: rref[cc - 1] = tv; mfilled += 1
      samp = grid[:1000] if use_ro else grid
      if any(v is None for r in samp for v in r): suspect[name] = samp
      so, mcs, mt, sc = _pack_sheet(name, [(i + 1, grid[i], rcnts[i]) for i in range(len(grid))])
      if mfilled: so["merged_cells_filled"] = mfilled
      sheets.append(so); by_name[name] = so; tot_m += _merge_missing(all_m, by_col, mcs, mt, sc)
  finally: wb.close()

  warns, total_uc, samples = [], 0, []
  if suspect:
    try:
      wb_f = openpyxl.load_workbook(str(path), data_only=False, read_only=True, keep_vba=False)
      try:
        for sn, sg in suspect.items():
          if sn not in wb_f.sheetnames: continue
          uc, sh_s = 0, []
          for ri, fr in enumerate(wb_f[sn].iter_rows(max_row=len(sg), values_only=True)):
            sr = sg[ri]
            for ci, fv in enumerate(fr):
              if (sr[ci] if ci < len(sr) else None) is None and isinstance(fv, str) and fv.startswith("="):
                uc += 1; it = {"sheet": sn, "row": ri + 1, "col": ci + 1, "cell": f"{_col_letter(ci + 1)}{ri + 1}", "formula": fv[:160]}
                if len(sh_s) < 20: sh_s.append(it)
                if len(samples) < 20: samples.append(it)
          if uc:
            total_uc += uc; by_name[sn].update({"uncached_formulas_detected": True, "uncached_formula_count": uc, "sample_formulas": sh_s})
            warns.append(f"uncached_formulas_detected: sheet '{sn}' has {uc} uncached formula cell(s)")
      finally: wb_f.close()
    except Exception: pass

  if total_uc and not _recalc_attempted and (shutil.which("soffice") or shutil.which("libreoffice")):
    try:
      if (rec := _convert_via_soffice(path, "svc_recalc_")) is not None and (nuc := int(rec.get("uncached_formula_count") or 0)) < total_uc:
        return {**rec, "recalculated_via_soffice": True, "original_uncached_formula_count": total_uc, "warnings": list(rec.get("warnings") or []) + [f"recalculated {total_uc - nuc}/{total_uc} formula(s) via soffice"]}
    except Exception:
      pass

  ex_uc = {"uncached_formulas_detected": True, "uncached_formula_count": total_uc, "sample_formulas": samples, "warnings": warns} if total_uc else {}
  return {"kind": "workbook", "engine": "openpyxl", **({"source_ext": ext} if ext == ".xlsm" else {}), "sheets": sheets, **_mc_fields(all_m, tot_m, by_col), **ex_uc}

def _parse_xml_safe(xml_bytes: bytes) -> Any:
  try:
    from lxml import etree
    return etree.fromstring(xml_bytes, etree.XMLParser(huge_tree=True, resolve_entities=False))
  except Exception:
    return ET.fromstring(xml_bytes)

def _cell_text_no_nested_tbl(el: Any) -> str:
  parts = [el.text] if el.text else []
  for ch in el:
    if _lname(ch.tag) != "tbl":
      parts.append(_cell_text_no_nested_tbl(ch))
    if ch.tail:
      parts.append(ch.tail)
  return "".join(parts)

def _xml_raw_tables(root: Any) -> list[list[list[str]]]:
  return [
    rows_raw for tbl in root.iter() if _lname(tbl.tag) == "tbl"
    if (rows_raw := [
      cells for tr in tbl if _lname(tr.tag) == "tr"
      if (cells := [re.sub(r"\s+", " ", _cell_text_no_nested_tbl(tc)).strip() for tc in tr if _lname(tc.tag) == "tc"]) and any(cells)
    ])
  ]

def _pack_office_tables(raw_tables: list[list[list[str]]], limit: int, all_m: list, by_col: dict[str, int], slide: int | None = None) -> tuple[list[dict[str, Any]], int]:
  tables, added = [], 0
  for ti, rt in enumerate(raw_tables, start=1):
    hdr, drows = _dedup_headers(rt[0]), rt[1:]
    ncols = {h: _is_numeric_column(h, [r[i] if i < len(r) else "" for r in drows]) for i, h in enumerate(hdr)}
    mcs, m_tot, sc = [], 0, {}
    for ri, row in enumerate(drows, start=1):
      rh = str(row[0]).strip() if row else ""
      for ci, h in enumerate(hdr):
        rs, _, miss = _parse_cell(row[ci] if ci < len(row) else "")
        if miss == "explicit" or (miss == "numeric_blank" and ncols.get(h, False)):
          m_tot += 1
          sc[h] = sc.get(h, 0) + 1
          if len(mcs) < MAX_MISSING_CELLS:
            mcs.append({**({"slide": slide} if slide is not None else {}), "table_index": ti, "row_index": ri, "column": h, "raw_value": rs, "row_head": rh})
    if len(tables) < limit:
      tables.append({"headers": hdr, "row_count": len(drows), "total_rows": len(drows), "rows_truncated": len(drows) > MAX_PREVIEW_ROWS, "rows": drows[:MAX_PREVIEW_ROWS]})
    added += _merge_missing(all_m, by_col, mcs, m_tot, sc)
  return tables, added

def _collect_docx_tables(tables_iter: Any, out_raw: list[list[list[str]]]) -> None:
  for t in tables_iter:
    rows_raw, nested_q = [], []
    for r in t.rows:
      row_cells, seen_tc = [], set()
      for c in r.cells:
        row_cells.append((c.text or "").strip())
        tid = id(getattr(c, "_tc", c))
        if tid not in seen_tc:
          seen_tc.add(tid)
          if (nt := getattr(c, "tables", None)):
            nested_q.extend(nt)
      if any(row_cells):
        rows_raw.append(row_cells)
    if rows_raw:
      out_raw.append(rows_raw)
    if nested_q:
      _collect_docx_tables(nested_q, out_raw)

def ingest_docx(path: Path) -> dict[str, Any]:
  paras, raw_tables = [], []
  try:
    import docx
    doc = docx.Document(str(path))
    paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    _collect_docx_tables(doc.tables, raw_tables)
  except Exception:
    with zipfile.ZipFile(path, "r") as zf:
      if "word/document.xml" in zf.namelist():
        root = _parse_xml_safe(zf.read("word/document.xml"))
        for parent in list(root.iter()):
          for ch in list(parent):
            if _lname(ch.tag) in ("del", "delText"):
              parent.remove(ch)
        paras = [t for p in root.iter() if _lname(p.tag) == "p" and (t := "".join(p.itertext()).strip())]
        raw_tables = _xml_raw_tables(root)
  all_m, by_col = [], {}
  tables, tot_m = _pack_office_tables(raw_tables, 20, all_m, by_col)
  return {"kind": "docx", "paragraphs": paras[:100], "tables": tables, "table_count": len(raw_tables), **_mc_fields(all_m, tot_m, by_col)}

def _collect_pptx_shapes(shapes, texts, raw_tables) -> None:
  for sh in shapes:
    if getattr(sh, "shape_type", None) == 6 and hasattr(sh, "shapes"):
      _collect_pptx_shapes(sh.shapes, texts, raw_tables)
    elif getattr(sh, "has_table", False) and (tr := [[c.text.strip() for c in r.cells] for r in sh.table.rows if any(c.text.strip() for c in r.cells)]):
      raw_tables.append(tr)
    elif getattr(sh, "has_text_frame", False) and (txt := (sh.text or "").strip()):
      texts.append(txt)

def _pt_map(container: Any, is_num: bool) -> tuple[dict[int, Any], int]:
  pts, mx = {}, -1
  for pt in container:
    if _lname(pt.tag) != "pt":
      continue
    ix = int(s) if (s := pt.attrib.get("idx", "")).isdigit() else len(pts)
    if 0 <= ix < 500:
      v_el = next((c for c in pt if _lname(c.tag) == "v"), None)
      rv = (v_el.text or "").strip() if v_el is not None else ""
      nv = _parse_cell(rv)[1] if is_num else None
      pts[ix] = (nv if nv is not None else (None if rv == "" else rv)) if is_num else rv
      mx = max(mx, ix)
  return pts, mx

def _extract_chart_cache(parent: Any, numeric: bool = False) -> list[Any]:
  if parent is None:
    return []
  order = ("numCache", "numLit") if numeric else ("strCache", "strLit", "numCache", "numLit", "multiLvlStrCache")
  cache = next((el for tn in order if (el := next((c for c in parent.iter() if _lname(c.tag) == tn), None)) is not None), None)
  if cache is None:
    return []
  if _lname(cache.tag) == "multiLvlStrCache":
    lvls = [_pt_map(el, False) for el in cache if _lname(el.tag) == "lvl"]
    return [" / ".join(mp.get(i, "") for mp, _ in reversed(lvls) if mp.get(i, "")) for i in range(max((m for _, m in lvls), default=-1) + 1)]
  pts, mx = _pt_map(cache, numeric or _lname(cache.tag) in ("numCache", "numLit"))
  return [pts.get(i) for i in range(mx + 1)] if mx >= 0 else []

def _extract_pptx_zip_extras(path: Path, slide_count: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[int, str]]:
  """Extract native PPTX chart*.xml series and notesSlide*.xml via stdlib zipfile + ET."""
  ch_of = lambda el, *ns: next((c for c in el if _lname(c.tag) in ns), None)
  ds_of = lambda el, *ns: next((c for c in el.iter() if _lname(c.tag) in ns), None)
  nstem = lambda s: int(m.group(1)) if (m := re.search(r"(\d+)", Path(s).stem)) else 0
  charts, notes, n_by_sl, c2s, n2s = [], [], {}, {}, {}
  try:
    with zipfile.ZipFile(path, "r") as zf:
      names = zf.namelist()
      for rn in names:
        if (mr := re.match(r"^ppt/slides/_rels/slide(\d+)\.xml\.rels$", rn)):
          sn = int(mr.group(1))
          try:
            for rel in ET.fromstring(zf.read(rn)).iter():
              if _lname(rel.tag) != "Relationship":
                continue
              tgt = (rel.attrib.get("Target") or "").strip().replace("\\", "/")
              if tgt and not tgt.startswith(("http://", "https://", "mailto:")):
                norm = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(posixpath.join("ppt/slides", tgt))
                if re.match(r"^ppt/charts/chart\d+\.xml$", norm):
                  c2s.setdefault(norm, sn)
                elif re.match(r"^ppt/notesSlides/notesSlide\d+\.xml$", norm):
                  n2s.setdefault(norm, sn)
          except Exception:
            pass

      for cn in sorted((n for n in names if re.match(r"^ppt/charts/chart\d+\.xml$", n)), key=nstem)[:30]:
        try:
          cr = ET.fromstring(zf.read(cn))
        except Exception:
          continue
        te = ds_of(cr, "title")
        ctitle = " ".join((t.text or "").strip() for t in (te.iter() if te is not None else ()) if _lname(t.tag) in ("t", "v") and (t.text or "").strip())
        pa = ds_of(cr, "plotArea") or cr
        ctype = next((_lname(c.tag) for c in pa if _lname(c.tag).endswith("Chart")), "chart")
        sers = []
        for ser in pa.iter():
          if _lname(ser.tag) != "ser":
            continue
          tx = ch_of(ser, "tx")
          sc = _extract_chart_cache(tx, False) if tx is not None else []
          vd = ds_of(tx, "v") if (tx is not None and not (sc and sc[0] not in (None, ""))) else None
          snm = str(sc[0]) if (sc and sc[0] not in (None, "")) else ((vd.text or "").strip() if vd is not None else "")
          ce, ve = ch_of(ser, "cat", "xVal"), ch_of(ser, "val", "yVal")
          cats = _extract_chart_cache(ce, ce is not None and _lname(ce.tag) == "xVal")
          vals = _extract_chart_cache(ve, True)
          so: dict[str, Any] = {"name": snm, "categories": cats, "values": vals, "point_count": len(vals)}
          if (eb := ch_of(ser, "errBars")) is not None:
            ebi = {k: v for k in ("plus", "minus") if (v := _extract_chart_cache(ch_of(eb, k), True))}
            if not ebi and (fv := ch_of(eb, "val")) is not None and (fn := _parse_cell(fv.attrib.get("val", ""))[1]) is not None:
              ebi["fixed"] = fn
            if ebi:
              so["error_bars"] = ebi
          sers.append(so)
        charts.append({"chart_file": cn, "slide": c2s.get(cn), "chart_type": ctype, "title": ctitle, "series": sers})

      for nn in sorted((n for n in names if re.match(r"^ppt/notesSlides/notesSlide\d+\.xml$", n)), key=nstem):
        try:
          nr = ET.fromstring(zf.read(nn))
        except Exception:
          continue
        ntxt = "\n".join(
          ln for sp in nr.iter() if _lname(sp.tag) == "sp"
          and not any(_lname(ph.tag) == "ph" and ph.attrib.get("type") == "sldNum" for ph in sp.iter())
          for p_el in sp.iter() if _lname(p_el.tag) == "p"
          if (ln := "".join((t.text or "") for t in p_el.iter() if _lname(t.tag) == "t").strip())
        ).strip()
        if ntxt:
          sn = n2s.get(nn, fb if 1 <= (fb := nstem(nn)) <= slide_count else None)
          notes.append({"notes_file": nn, "slide": sn, "text": ntxt[:2000]})
          if sn is not None:
            n_by_sl[sn] = (f"{n_by_sl[sn]}\n{ntxt}" if sn in n_by_sl else ntxt)[:2000]
  except Exception:
    pass
  return charts, notes, n_by_sl

def ingest_pptx(path: Path) -> dict[str, Any]:
  slides, all_m, tot_m, by_col = [], [], 0, {}
  try:
    from pptx import Presentation
    for idx, sl in enumerate(Presentation(str(path)).slides, start=1):
      texts, raw_tables = [], []
      _collect_pptx_shapes(sl.shapes, texts, raw_tables)
      tables, add_m = _pack_office_tables(raw_tables, 10, all_m, by_col, slide=idx)
      tot_m += add_m
      slides.append({"slide": idx, "texts": texts[:40], "tables": tables})
  except Exception:
    with zipfile.ZipFile(path, "r") as zf:
      snames = sorted((n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)), key=lambda s: int(re.search(r"(\d+)", Path(s).stem).group(1)))
      for idx, name in enumerate(snames, start=1):
        root = _parse_xml_safe(zf.read(name))
        texts = [t for a in root.iter() if _lname(a.tag) == "t" and (t := (a.text or "").strip())][:40]
        tables, add_m = _pack_office_tables(_xml_raw_tables(root), 10, all_m, by_col, slide=idx)
        tot_m += add_m
        slides.append({"slide": idx, "texts": texts, "tables": tables})
  charts, notes, notes_by_slide = _extract_pptx_zip_extras(path, len(slides))
  for sl in slides:
    if sl["slide"] in notes_by_slide:
      sl["notes"] = notes_by_slide[sl["slide"]]
  return {"kind": "pptx", "slide_count": len(slides), "slides": slides, "charts": charts, "notes": notes, **_mc_fields(all_m, tot_m, by_col)}

def ingest_svg(path: Path) -> dict[str, Any]:
  """XML-comment/PI-safe SVG inventory parser (`R1-03`)."""
  from lxml import etree
  import svg_edit_guard as seg

  parse_status = "ok"
  try:
    root = etree.parse(str(path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False, recover=False)).getroot()
  except Exception:
    root = etree.parse(str(path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False, recover=True)).getroot()
    parse_status = "degraded_fallback"
  layers = [{"id": g.get("id"), "child_count": sum(1 for c in g if isinstance(c.tag, str)), "sha256": seg.canonical_element_hash(g)} for g in root.xpath(".//*[local-name()='g' and @id]") if isinstance(g.tag, str) and g.get("id")]
  texts = [{"id": t.get("id"), "x": t.get("x"), "y": t.get("y"), "text": c} for t in root.xpath(".//*[local-name()='text']") if isinstance(t.tag, str) and (c := "".join(t.itertext()).strip())]
  return {"kind": "svg", "parse_status": parse_status, "viewBox": root.get("viewBox"), "width": root.get("width"), "height": root.get("height"), "layer_count": len(layers), "layers": layers[:80], "text_count": len(texts), "texts": texts[:120], "raster_image_count": len(root.xpath(".//*[local-name()='image']")), "missing_cells": []}

def _find_tesseract() -> str | None:
  wp = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
  return shutil.which("tesseract") or (str(wp) if sys.platform == "win32" and wp.is_file() else None)

def _detect_tesseract_langs(exe: str = "tesseract") -> list[str]:
  try:
    p = _run_txt([exe, "--list-langs"], timeout=8)
    return [s for ln in f"{p.stdout or ''}\n{p.stderr or ''}".splitlines() if (s := ln.strip()) and not s.lower().startswith("list of") and " " not in s and s.lower() != "osd"]
  except Exception: return []

def _ocr_hybrid_images(path: Path, page_numbers: list[int], max_pages: int = 4, area_min: float = 0.12):
  if not page_numbers or not (exe := _find_tesseract()) or not (ls := _detect_tesseract_langs(exe)): return {}, {}
  la = "chi_sim+eng" if ("chi_sim" in ls and "eng" in ls) else ("eng" if "eng" in ls else ls[0])
  mr = lambda s: [x for l in s.splitlines() if (x := re.sub(r"\s+", " ", l).strip()) and re.search(r"\d", x)]
  try: import fitz
  except Exception:
    om = {o["page"]: t for o in _ocr_selected_pdf_pages(path, page_numbers, max_pages=max_pages)[0] if (t := (o.get("text") or "").strip())}
    return om, {k: mr(v) for k, v in om.items()}
  env, om, rm, ra = {**os.environ, "OMP_THREAD_LIMIT": "1"}, {}, {}, lambda r: float(max(0.0, r.width) * max(0.0, r.height))
  with tempfile.TemporaryDirectory(prefix="svc_ho_") as td:
    try:
      with fitz.open(str(path)) as doc:
        for pn in page_numbers[:max_pages]:
          if not (1 <= pn <= len(doc)): continue
          pg = doc[pn - 1]; pr = pg.rect; pa = max(float(pr.width * pr.height), 1.0); pk = []
          for a, cr in sorted(((a, c) for im in pg.get_images(full=True) for r in pg.get_image_rects(im[0]) if (a := ra(c := r & pr)) / pa >= area_min), key=lambda x: -x[0]):
            if not any(ra(cr & q) / max(min(a, qa), 1.0) > 0.3 for qa, q in pk): pk.append((a, cr))
            if len(pk) >= 2: break
          pts = []
          for ci, (_, c) in enumerate(sorted(pk, key=lambda x: (x[1].y0, x[1].x0))):
            ip = Path(td) / f"p{pn}_{ci}.png"
            try:
              pg.get_pixmap(clip=fitz.Rect(max(pr.x0, c.x0 - 4), max(pr.y0, c.y0 - 4), min(pr.x1, c.x1 + 4), min(pr.y1, c.y1 + 4)), dpi=300, colorspace=fitz.csRGB, alpha=False).save(str(ip))
              bt, bn = "", -1
              for psm in ("6", "4"):
                ct = (_run_txt([exe, str(ip), "stdout", "-l", la, "--psm", psm], timeout=12, env=env).stdout or "").strip()
                cn = len(re.findall(r"\d+(?:\.\d+)?", ct))
                if (cn, len(ct)) > (bn, len(bt)): bt, bn = ct, cn
                if psm == "6" and bn >= 4: break
              if bt: pts.append(bt)
            except Exception: pass
          if pts: om[pn] = ht = "\n".join(pts); rm[pn] = mr(ht)
    except Exception: pass
  return om, rm

def _ocr_selected_pdf_pages(path: Path, page_numbers: list[int], max_pages: int = 6):
  """Per-page OCR (`OMP_THREAD_LIMIT=1`, `--psm 3/4`, `<= 6` pages)."""
  if not shutil.which("tesseract") or not (langs := _detect_tesseract_langs()):
    return [], True
  lang_arg = "chi_sim+eng" if ("chi_sim" in langs and "eng" in langs) else ("eng" if "eng" in langs else langs[0])
  env, pages_ocr, rendered_any = {**os.environ, "OMP_THREAD_LIMIT": "1"}, [], False
  with tempfile.TemporaryDirectory(prefix="svc_ocr_") as td:
    td_p = Path(td)
    for pno in page_numbers[:max_pages]:
      img_p, rendered = td_p / f"p{pno}.png", False
      if shutil.which("pdftoppm"):
        try:
          subprocess.run(["pdftoppm", "-png", "-r", "300", "-f", str(pno), "-l", str(pno), "-singlefile", str(path), str(td_p / f"p{pno}")], check=False, capture_output=True, timeout=30)
          rendered = img_p.is_file()
        except Exception: pass
      if not rendered:
        try:
          import fitz
          with fitz.open(str(path)) as doc:
            if 1 <= pno <= len(doc):
              doc[pno - 1].get_pixmap(dpi=300, colorspace=fitz.csRGB, alpha=False).save(str(img_p))
              rendered = img_p.is_file()
        except Exception: pass
      if not rendered: continue
      rendered_any, best_txt, best_psm = True, "", "3"
      for psm in ("3", "4"):
        try:
          if len(cand := (_run_txt(["tesseract", str(img_p), "stdout", "-l", lang_arg, "--psm", psm], timeout=30, env=env).stdout or "").strip()) > len(best_txt):
            best_txt, best_psm = cand, psm
          if len(best_txt) >= 80: break
        except Exception: continue
      pages_ocr.append({"page": pno, "text": best_txt, "engine": f"tesseract_psm{best_psm}_{lang_arg}"})
  return pages_ocr, (bool(page_numbers) and not rendered_any)

def _reconcile_symbol_units(cell: str, page_fitz_text: str) -> str:
  if not cell: return cell
  out = cell.translate(_SYMBOL_PUA_MAP)
  if not page_fitz_text: return out
  pft = page_fitz_text.translate(_SYMBOL_PUA_MAP)
  for wrong, right in (("mg/mL", "μg/mL"), ("mM", "μM"), ("mL", "μL"), ("mg", "μg"), ("mm", "μm")):
    ra = right.replace("μ", "µ")
    if wrong in out and (right in pft or ra in pft):
      ew, er, era = re.escape(wrong), re.escape(right), re.escape(ra)
      cur = out
      def _fix(m, w=ew, r=right, re_r=er, re_ra=era, src=cur):
        n, ru = re.escape(m.group(1)), f"(?:{re_r}|{re_ra})"
        if (pm := re.search(r"([A-Za-z][A-Za-z0-9_-]{1,15})\s*$", src[:m.start()])):
          ep = re.escape(pm.group(1))
          if re.search(rf"(?<!\w){ep}\s*{n}\s*{w}(?![/\w])", pft): return m.group(0)
          if re.search(rf"(?<!\w){ep}\s*{n}\s*{ru}(?![/\w])", pft): return f"{m.group(1)} {r}"
        if (sm := re.match(r"^\s*([A-Za-z][A-Za-z0-9_-]{1,15})", src[m.end():])):
          es = re.escape(sm.group(1))
          if re.search(rf"(?<![\w.+-]){n}\s*{w}\s*{es}(?!\w)", pft): return m.group(0)
          if re.search(rf"(?<![\w.+-]){n}\s*{ru}\s*{es}(?!\w)", pft): return f"{m.group(1)} {r}"
        return f"{m.group(1)} {r}" if (re.search(rf"(?<![\w.+-]){n}\s*{ru}(?![/\w])", pft) and not re.search(rf"(?<![\w.+-]){n}\s*{w}(?![/\w])", pft)) else m.group(0)
      out = re.sub(rf"(?<![\w.+-])(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*{ew}(?![/\w])", _fix, cur)
      if not re.search(rf"(?<![/\w]){ew}(?![/\w])", pft) or (re.search(rf"[\(（](?:{er}|{era})[\)）]", pft) and not re.search(rf"[\(（]{ew}[\)）]", pft)):
        out = re.sub(rf"([\(（]){ew}([\)）])", rf"\g<1>{right}\g<2>", out)
  return out

def _header_similarity(h1: list[str], h2: list[str]) -> float:
  return (sum(1 for a, b in zip(h1, h2) if a.strip().lower() == b.strip().lower()) / len(h1)) if (h1 and len(h1) == len(h2)) else 0.0

def _scan_pdf_table_missing(hdr: list[str], rows_recs: list[dict[str, Any]], default_pg: int, ti: int, rec_fn) -> None:
  cols = [h or f"col_{ci}" for ci, h in enumerate(hdr)]
  num_cols = {col: _is_numeric_column(col, [r.get(col, "") for r in rows_recs]) for col in cols}
  fcol = cols[0] if cols else ""
  for rec in rows_recs:
    pg = rec.get("_page", default_pg)
    ri = rec.get("_row_index")
    rhead = str(rec.get(fcol, "")) if fcol else ""
    for col in cols:
      rs, _, miss = _parse_cell(rec.get(col, ""))
      if miss == "explicit" or (miss == "numeric_blank" and num_cols.get(col, False)):
        rec_fn(pg, ti, ri, col, rs, rhead)

def _page_has_big_img(page: Any, fitz_mode: bool) -> bool:
  try:
    if fitz_mode:
      pa = max(float(page.rect.width * page.rect.height), 1.0)
      return any(int(im[2] or 0) * int(im[3] or 0) >= 37500 or any(float(r.width * r.height) / pa >= 0.12 for r in page.get_image_rects(im[0])) for im in page.get_images(full=True))
    pa = max(float((getattr(page, "width", 0) or 0) * (getattr(page, "height", 0) or 0)), 1.0)
    for im in (getattr(page, "images", None) or []):
      ss = im.get("srcsize") or (0, 0)
      px = (int(ss[0] or 0) * int(ss[1] or 0)) if isinstance(ss, (tuple, list)) and len(ss) >= 2 else 0
      if px >= 37500 or (float(im.get("width") or 0) * float(im.get("height") or 0)) / pa >= 0.12:
        return True
  except Exception: pass
  return False

_TBL_UNIT_OK = frozenset("sd na nr nd p n h d s mm um μm mg kg wt ko".split())

def _is_valid_text_table(rt: list[list[Any]]) -> bool:
  rs = [r for r in rt if r and any((c or "").strip() for c in r)]
  if len(rs) < 2: return False
  cs = [(c or "").strip() for r in rs for c in r]; ne = [c for c in cs if c]
  if not cs or (len(cs) - len(ne)) / len(cs) >= 0.45 or sum(_parse_cell(c)[1] is not None for c in ne) < max(4, len(rs) - 1): return False
  ts = [t for c in ne for t in c.split()]
  return not ts or sum(bool(re.fullmatch(r"[A-Za-z]{1,2}\.?", t)) and t.rstrip(".").lower() not in _TBL_UNIT_OK for t in ts) / len(ts) < 0.30

def _plumber_find_tables(page: Any, cfg: dict[str, Any] | None = None):
  if hasattr(page, "find_tables"):
    try:
      if (tobjs := (page.find_tables(cfg) if cfg else page.find_tables())):
        return [(to.extract() or [], tuple(to.bbox) if getattr(to, "bbox", None) else None) for to in tobjs]
    except Exception:
      pass
  return [(rt, None) for rt in ((page.extract_tables(cfg) if cfg else page.extract_tables()) or [])]

def ingest_pdf(path: Path) -> dict[str, Any]:
  pages_data, tables_out, raw_blobs, mcs, warns = [], [], [], [], []
  m_tot, m_col, units_rec, total_chars, parse_status, page_count = 0, {}, 0, 0, "ok", 0
  italics_by_pg, fitz_texts, sym_texts, plumber_texts, big_imgs = {}, {}, {}, {}, set()

  def _mk_rec(row, hdr, ri, pg=None):
    rec = {"_row_index": ri, **({"_page": pg} if pg is not None else {})}
    for ci, h in enumerate(hdr):
      rs, nm, _ = _parse_cell(row[ci] if ci < len(row) else "")
      rec[h or f"col_{ci}"] = rs if ("±" in rs or "+/-" in rs) else (nm if nm is not None else rs)
    return rec

  def _rec_mc(pg, ti, ri, col, rs, rhead):
    nonlocal m_tot
    m_tot += 1; m_col[col] = m_col.get(col, 0) + 1
    if len(mcs) < MAX_MISSING_CELLS:
      mcs.append({"page": pg, "table_index": ti, "row_index": ri, "column": col, "raw_value": rs, "row_head": rhead})

  try:
    import fitz
    with fitz.open(str(path)) as doc:
      page_count = len(doc)
      for idx, page in enumerate(doc, start=1):
        pdict = page.get_text("dict")
        fitz_texts[idx] = txt = (page.get_text("text") or "").translate(_SYMBOL_PUA_MAP)
        if any("symbol" in str(sp.get("font") or "").lower() and "m" in str(sp.get("text") or "") for blk in pdict.get("blocks", []) for ln in blk.get("lines", []) for sp in ln.get("spans", [])):
          sym_texts[idx] = "\n".join("".join((str(sp.get("text") or "").replace("m", "μ") if "symbol" in str(sp.get("font") or "").lower() else str(sp.get("text") or "")) for sp in ln.get("spans", [])) for blk in pdict.get("blocks", []) for ln in blk.get("lines", [])).translate(_SYMBOL_PUA_MAP)
        total_chars += len(txt.strip())
        italics_by_pg[idx] = list(dict.fromkeys(
          st.translate(_SYMBOL_PUA_MAP) for blk in pdict.get("blocks", []) for ln in blk.get("lines", []) for sp in ln.get("spans", [])
          if (st := str(sp.get("text") or "").strip()) and ((int(sp.get("flags") or 0) & 2) or "italic" in str(sp.get("font") or "").lower() or "oblique" in str(sp.get("font") or "").lower())
        ))
        if _page_has_big_img(page, True): big_imgs.add(idx)
  except Exception:
    if shutil.which("pdftotext"):
      try:
        proc = _run_txt(["pdftotext", "-enc", "UTF-8", str(path), "-"])
        if proc.returncode == 0 and proc.stdout:
          parts = proc.stdout.split("\f")
          if parts and not parts[-1].strip(): parts.pop()
          page_count = len(parts)
          for idx, ptxt in enumerate(parts, start=1):
            fitz_texts[idx] = np = ptxt.translate(_SYMBOL_PUA_MAP)
            total_chars += len(np.strip())
      except Exception: pass

  t0 = time.monotonic()
  try:
    import pdfplumber
    with pdfplumber.open(str(path)) as pdf:
      page_count = max(page_count, len(pdf.pages))
      for idx, page in enumerate(pdf.pages, start=1):
        if (time.monotonic() - t0) > 25.0:
          parse_status = "degraded_fallback"; break
        plumber_texts[idx] = ptxt = (page.extract_text() or "").translate(_SYMBOL_PUA_MAP)
        if idx not in fitz_texts: total_chars += len(ptxt.strip())
        if idx not in big_imgs and _page_has_big_img(page, False): big_imgs.add(idx)
        ft = _plumber_find_tables(page)
        if not ft:
          cue = fitz_texts.get(idx) or ptxt
          if (re.search(r"\b(Table|±|SD|SEM|Mean|Median|IQR)\b|表\s*\d", cue) or len(re.findall(r"\d+\.\d+", cue)) >= 6) and (time.monotonic() - t0) < 20.0:
            ft = [it for it in _plumber_find_tables(page, {"vertical_strategy": "text", "horizontal_strategy": "text"}) if _is_valid_text_table(it[0])]
        if ft and all(bb is not None for _, bb in ft):
          ft.sort(key=lambda it: (float(it[1][1]), float(it[1][0])))
        fp, prev_b = sym_texts.get(idx) or fitz_texts.get(idx, ""), None
        for ti, (raw_t, bbox) in enumerate(ft, start=1):
          above: str | None = None
          if bbox is not None and hasattr(page, "crop"):
            ty = max(0.0, float(bbox[1]))
            y0 = max(0.0, prev_b - 2.0) if (prev_b is not None and prev_b < ty) else 0.0
            try:
              y1 = min(float(page.height), ty + 0.5)
              above = (page.crop((0.0, y0, float(page.width), y1)).extract_text() or "").translate(_SYMBOL_PUA_MAP) if y1 > y0 else ""
            except Exception: above = None
            prev_b = max(prev_b or 0.0, float(bbox[3]))
          cleaned = []
          for r in raw_t:
            if not (r and any((c or "").strip() for c in r)): continue
            rc_row = []
            for c in r:
              nc = re.sub(r"\s+", " ", (c or "")).strip().translate(_LIGATURE_MAP)
              rc = _reconcile_symbol_units(nc, fp)
              units_rec += int(rc != nc); rc_row.append(rc)
            cleaned.append(rc_row)
          if not cleaned: continue
          raw_blobs.append({"page": idx, "table_index": ti, "raw_rows": cleaned, "text_above": above})
          if len(cleaned) < 2: continue
          hdr = _dedup_headers(cleaned[0])
          srows = [_mk_rec(row, hdr, ri) for ri, row in enumerate(cleaned[1:], start=1)]
          _scan_pdf_table_missing(hdr, srows, idx, ti, _rec_mc)
          tables_out.append({"page": idx, "table_index": ti, "headers": hdr, "row_count": len(srows), "total_rows": len(srows), "rows_truncated": len(srows) > PDF_MAX_ROWS, "rows": srows[:PDF_MAX_ROWS]})
  except Exception: pass

  if total_chars == 0:
    try:
      import pypdf
      rd = pypdf.PdfReader(str(path))
      page_count = max(page_count, len(rd.pages))
      for idx, pg in enumerate(rd.pages, start=1):
        ptxt = (pg.extract_text() or "").translate(_SYMBOL_PUA_MAP)
        if ptxt.strip() and not (fitz_texts.get(idx) or plumber_texts.get(idx)):
          fitz_texts[idx] = ptxt
          total_chars += len(ptxt.strip())
    except Exception:
      pass

  merged_tables = []
  for blob in raw_blobs:
    if not (rr := blob["raw_rows"]):
      continue
    fnum = any((_parse_cell(c)[1] is not None) or bool(re.search(r"\d+\.\d+|\d+\s*[±+]\s*(?:\d|NR|NA)", str(c))) for c in rr[0])
    fmiss = any(_parse_cell(c)[2] == "explicit" for c in rr[0])
    ptxt = fitz_texts.get(blob["page"]) or plumber_texts.get(blob["page"]) or ""
    if (above := blob.get("text_above")) is None:
      anc = next((str(c).strip() for c in rr[0] if str(c).strip()), "")
      pos = ptxt.find(anc) if anc else -1
      above = ptxt[:pos] if pos >= 0 else ptxt
    is_cont = bool(_CONT_TABLE_RE.search(above))
    starts_new = bool(_NEW_TABLE_RE.search(above)) and not (blob["table_index"] == 1 and is_cont)
    cand_hdr = _dedup_headers(rr[0])
    hsim = _header_similarity(cand_hdr, merged_tables[-1]["headers"]) if merged_tables else 0.0
    if merged_tables and blob["page"] == merged_tables[-1]["page_end"] + 1 and len(merged_tables[-1]["headers"]) == len(rr[0]) and not starts_new and (fnum or fmiss or is_cont or hsim >= 0.8):
      tgt = merged_tables[-1]
      tgt["page_end"] = blob["page"]
      cont = rr[1:] if hsim >= 0.8 else rr
      bi = len(tgt["rows"]) + 1
      tgt["rows"].extend(_mk_rec(row, tgt["headers"], bi + off, blob["page"]) for off, row in enumerate(cont))
      tgt["row_count"] = tgt["total_rows"] = len(tgt["rows"])
    elif len(rr) >= 2:
      mrows = [_mk_rec(row, cand_hdr, ri, blob["page"]) for ri, row in enumerate(rr[1:], start=1)]
      merged_tables.append({"page_start": blob["page"], "page_end": blob["page"], "headers": cand_hdr, "row_count": len(mrows), "total_rows": len(mrows), "rows": mrows})

  if merged_tables:
    mcs, m_tot, m_col = [], 0, {}
    for ti, mt in enumerate(merged_tables, start=1):
      _scan_pdf_table_missing(mt["headers"], mt["rows"], mt["page_start"], ti, _rec_mc)
      mt["total_rows"] = len(mt["rows"])
      mt["rows_truncated"] = len(mt["rows"]) > PDF_MAX_ROWS
      mt["rows"] = mt["rows"][:PDF_MAX_ROWS]

  if page_count == 0 and shutil.which("pdfinfo"):
    try:
      if (m := re.search(r"^Pages:\s*(\d+)", _run_txt(["pdfinfo", str(path)], timeout=10).stdout or "", re.MULTILINE)):
        page_count = int(m.group(1))
    except Exception:
      pass

  rich_pgs = [p for p in range(1, page_count + 1) if len((fitz_texts.get(p) or plumber_texts.get(p) or "").strip()) >= 40]
  ocr_targets = [p for p in range(1, max(page_count, 1) + 1) if len((fitz_texts.get(p) or plumber_texts.get(p) or "").strip()) < 40]
  hybrid_pgs = sorted(p for p in rich_pgs if p in big_imgs)

  ocr_used, ocr_pages, ocr_skipped = False, [], 0
  if ocr_targets or page_count == 0:
    tgts = ocr_targets or list(range(1, min(max(page_count, 1), 6) + 1))
    ocr_skipped = max(0, len(tgts) - 6)
    ocr_pages, missing_ocr = _ocr_selected_pdf_pages(path, tgts, max_pages=6)
    ocr_used = any(bool(op.get("text", "").strip()) for op in ocr_pages)
    if ocr_used: parse_status = "partial_ocr"
    elif missing_ocr or (total_chars < 400 and not ocr_used):
      if page_count >= 2 and rich_pgs and (len(rich_pgs) >= len(ocr_targets) or tables_out or merged_tables):
        warns.append(f"low_text_pages {ocr_targets} skipped OCR; {len(rich_pgs)}/{page_count} page(s) extracted cleanly")
      else: parse_status = "degraded_fallback"

  h_ocr_map, h_ocr_rows = _ocr_hybrid_images(path, hybrid_pgs, max_pages=4, area_min=0.12) if hybrid_pgs else ({}, {})
  if hybrid_pgs:
    warns.append(f"hybrid_image_pages {hybrid_pgs}: text + large embedded raster image(s)")
    ocr_used = ocr_used or bool(h_ocr_map)
  ocr_by_pg = {op["page"]: op["text"] for op in ocr_pages}
  for pno in range(1, max(page_count, len(ocr_pages)) + 1):
    txt = fitz_texts.get(pno) or plumber_texts.get(pno) or ""
    if len(txt.strip()) < 40 and pno in ocr_by_pg: txt = ocr_by_pg[pno]
    pages_data.append({"page": pno, "char_count": len(txt), "italic_spans": italics_by_pg.get(pno, []), "text": txt, **({"hybrid_ocr_text": h_ocr_map[pno], "hybrid_ocr_rows": h_ocr_rows.get(pno, [])} if pno in h_ocr_map else {})})
  return {
    "kind": "pdf", "parse_status": parse_status, "page_count": len(pages_data),
    "total_extractable_chars": total_chars, "ocr_used": ocr_used, "ocr_pages_skipped": ocr_skipped,
    "units_reconciled_count": units_rec, "pages": pages_data, "tables": tables_out, "merged_tables": merged_tables,
    **({"hybrid_image_pages": hybrid_pgs} if hybrid_pgs else {}),
    **({"warnings": warns} if warns else {}),
    **_mc_fields(mcs, m_tot, m_col),
  }

def _split_md_pipe_row(line: str) -> list[str]:
  s = line.strip()
  s = s[1:] if s.startswith("|") else s
  s = s[:-1] if (s.endswith("|") and not s.endswith("\\|")) else s
  return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", s)]

def _extract_markdown_tables(text: str):
  lines, tables, all_m, tot_m, by_col = text.splitlines(), [], [], 0, {}
  is_sep = lambda ln, nc: "|" in ln and "-" in ln and len(cs := _split_md_pipe_row(ln)) >= 2 and abs(len(cs) - nc) <= 1 and all(_MD_SEP_CELL_RE.match(c.replace(" ", "")) for c in cs)
  i, n = 0, len(lines)
  while i + 2 < n:
    if "|" in lines[i] and len(hdr := _split_md_pipe_row(lines[i])) >= 2 and any(hdr) and is_sep(lines[i + 1], len(hdr)):
      j, drows, rnums = i + 2, [], []
      while j < n and (bl := lines[j].strip()) and "|" in bl and not is_sep(bl, len(hdr)):
        cs = (_split_md_pipe_row(bl) + [""] * len(hdr))[: len(hdr)]
        if any(cs):
          drows.append(cs)
          rnums.append(j + 1)
        j += 1
      if drows:
        body, mcs, m_tot, sc = _build_table_body(_dedup_headers(hdr), drows, rnums)
        tables.append({"table_index": len(tables) + 1, "line_start": i + 1, **body})
        tot_m += _merge_missing(all_m, by_col, mcs, m_tot, sc)
        i = j
        continue
    i += 1
  return tables, all_m, tot_m, by_col

def _is_scalar(v: Any) -> bool:
  return v is None or isinstance(v, (str, int, float, bool))

def _is_num_scalar(v: Any) -> bool:
  return (not isinstance(v, bool)) and ((isinstance(v, (int, float)) and math.isfinite(v)) or (isinstance(v, str) and _parse_cell(v)[1] is not None))

def _inline_obj_to_tables(obj: Any, kp: str) -> list[tuple[str, list[str], list[list[Any]]]]:
  all_sc = lambda seq: all(_is_scalar(x) for x in seq)
  any_num = lambda seq: any(_is_num_scalar(x) for x in seq)
  if isinstance(obj, list) and obj:
    if all(isinstance(it, dict) for it in obj):
      keys = list(dict.fromkeys(str(k) for it in obj for k in it))
      if not keys or all(k.lower() in _FILE_SPEC_KEYS for k in keys):
        return []
      if any(isinstance(it.get(ak), list) and it[ak] and all_sc(it[ak]) for it in obj for ak in ("values", "data", "y")):
        hx = any(isinstance(it.get("x"), list) for it in obj)
        sr = [[str(it.get("name") or it.get("label") or it.get("id") or f"series_{si}"), (xa[pi] if (xa and pi < len(xa) and _is_scalar(xa[pi])) else pi), v] for si, it in enumerate(obj, 1) for xa in (it.get("x") if isinstance(it.get("x"), list) else None,) for pi, v in enumerate(next((it[ak] for ak in ("values", "data", "y") if isinstance(it.get(ak), list)), ())) if _is_scalar(v)]
        return [(kp, ["series", "x" if hx else "index", "value"], sr)] if sr else []
      if any(_is_scalar(it.get(k)) and it.get(k) is not None for it in obj for k in keys):
        return [(kp, keys, [[it.get(k) if _is_scalar(it.get(k)) else json.dumps(it.get(k), ensure_ascii=False) for k in keys] for it in obj])]
    elif all(isinstance(it, list) and it and all_sc(it) for it in obj):
      mc = max(len(r) for r in obj)
      pad = lambda r: list(r) + [None] * (mc - len(r))
      if len(obj) >= 2 and all(isinstance(x, str) and x.strip() and not _is_num_scalar(x) for x in obj[0]) and any(any_num(r) for r in obj[1:]):
        return [(kp, [str(x).strip() for x in pad(obj[0])], [pad(r) for r in obj[1:]])]
      if any(any_num(r) for r in obj):
        return [(kp, [f"col_{i}" for i in range(mc)], [pad(r) for r in obj])]
    elif len(obj) >= 2 and all_sc(obj) and any_num(obj) and all(x is None or _is_num_scalar(x) or _parse_cell(x)[2] in ("explicit", "numeric_blank") for x in obj):
      return [(kp, ["index", "value"], [[i, v] for i, v in enumerate(obj)])]
  elif isinstance(obj, dict) and obj:
    hdrs = next((obj[k] for k in ("headers", "columns") if isinstance(obj.get(k), list)), None)
    body = next((obj[k] for k in ("rows", "data", "values") if isinstance(obj.get(k), list)), None)
    if hdrs and body and all_sc(hdrs) and all(isinstance(r, list) for r in body):
      hl = [str(h).strip() if h is not None else "" for h in hdrs]
      return [(kp, hl, [list(r) + [None] * max(0, len(hl) - len(r)) for r in body])]
    vals = list(obj.values())
    if vals and all(isinstance(v, list) and v and len(v) == len(vals[0]) and all_sc(v) for v in vals) and any(any_num(v) for v in vals):
      cols = [str(k) for k in obj]
      return [(kp, cols, [[obj[c][i] for c in cols] for i in range(len(vals[0]))])]
  return []

def _extract_case_json_inline_tables(case_data: Any):
  if not isinstance(case_data, dict):
    return [], [], 0, {}
  raw_specs: list[tuple[str, list[str], list[list[Any]]]] = []

  def _walk(d: dict[str, Any], prefix: str, depth: int) -> None:
    if depth > 3:
      return
    for k, v in d.items():
      if (kl := str(k).lower()) in _CONTRACT_SKIP_KEYS:
        continue
      kp = f"{prefix}.{k}" if prefix else str(k)
      if kl in _INLINE_DATA_KEYS:
        if kl == "tables" and isinstance(v, (list, dict)):
          for tk, tv in (enumerate(v) if isinstance(v, list) else v.items()):
            raw_specs.extend(_inline_obj_to_tables(tv, f"{kp}[{tk}]" if isinstance(v, list) else f"{kp}.{tk}"))
        elif (found := _inline_obj_to_tables(v, kp)):
          raw_specs.extend(found)
        elif isinstance(v, dict):
          _walk(v, kp, depth + 1)
      elif isinstance(v, dict):
        _walk(v, kp, depth + 1)

  _walk(case_data, "", 0)
  tables, all_m, tot_m, by_col = [], [], 0, {}
  for idx, (kp, hdr_raw, drows) in enumerate(raw_specs, start=1):
    if drows:
      body, mcs, m_tot, sc = _build_table_body(_dedup_headers(hdr_raw), drows, list(range(1, len(drows) + 1)))
      tables.append({"table_index": idx, "key_path": kp, **body})
      tot_m += _merge_missing(all_m, by_col, mcs, m_tot, sc)
  return tables, all_m, tot_m, by_col

def _inspect_raster_image(path: Path, ext: str, size_bytes: int) -> dict[str, Any]:
  info: dict[str, Any] = {"kind": "binary_asset", "asset_type": "raster_image", "ext": ext, "size_bytes": size_bytes, "valid_image": False}
  if size_bytes <= 0:
    return info
  try:
    from PIL import Image
    with Image.open(path) as im:
      if im.size[0] > 0 and im.size[1] > 0:
        info.update({"valid_image": True, "width": int(im.size[0]), "height": int(im.size[1])})
    return info
  except ImportError:
    try:
      with path.open("rb") as fh: hd = fh.read(16)
      info["valid_image"] = (ext == ".png" and hd.startswith(b"\x89PNG\r\n\x1a\n")) or (ext in (".jpg", ".jpeg") and hd.startswith(b"\xff\xd8\xff")) or (ext in (".tif", ".tiff") and hd[:4] in (b"II*\x00", b"MM\x00*"))
    except OSError: pass
  except Exception:
    pass
  return info

def _cap_json_data(obj: Any) -> dict[str, Any]:
  if isinstance(obj, list) and len(obj) > MAX_PREVIEW_ROWS:
    return {"kind": "json", "item_count": len(obj), "total_rows": len(obj), "data": obj[:MAX_PREVIEW_ROWS]}
  if isinstance(obj, dict):
    lens = {k: len(v) for k, v in obj.items() if isinstance(v, list) and len(v) > MAX_PREVIEW_ROWS}
    return {"kind": "json", "data": {k: (v[:MAX_PREVIEW_ROWS] if k in lens else v) for k, v in obj.items()}, **({"truncated_list_lengths": lens} if lens else {})}
  return {"kind": "json", "data": obj}

def extract_all(input_dir: Path | str) -> dict[str, Any]:
  input_dir = Path(input_dir)
  entries, all_m, warns, failed_files, sub_statuses = [], [], [], [], []
  tot_m, by_col, tot_units, usable_ok = 0, {}, 0, 0
  mat_files = walk_material_files(input_dir)
  dispatch = {
    ".csv": ingest_delimited, ".tsv": ingest_delimited,
    ".xlsx": ingest_xlsx, ".xls": ingest_xlsx, ".xlsm": ingest_xlsx, ".ods": ingest_xlsx,
    ".docx": ingest_docx, ".pptx": ingest_pptx, ".svg": ingest_svg, ".pdf": ingest_pdf,
  }
  for p, rel in mat_files:
    ext = p.suffix.lower()
    sz = p.stat().st_size
    info: dict[str, Any] = {"relpath": rel, "path": rel, "abs_path": p.resolve().as_posix(), "ext": ext, "size_bytes": sz, "sha256": sha256_file(p)}
    try:
      if ext in RASTER_IMAGE_EXTS:
        data = _inspect_raster_image(p, ext, sz)
      elif ext in BINARY_EXTS:
        data = {"kind": "binary_asset", "ext": ext, "size_bytes": sz}
      elif ext in dispatch:
        data = dispatch[ext](p)
      elif ext == ".json":
        data = _cap_json_data(json.loads(p.read_text(encoding="utf-8-sig")))
      elif ext in (".md", ".txt"):
        text, enc = _read_text_auto(p)
        md_tbls, tmcs, tmtot, tby = _extract_markdown_tables(text)
        data = {"kind": "text", "encoding": enc, "preview": text[:4000], "tables": md_tbls, **({"table_count": len(md_tbls), **_mc_fields(tmcs, tmtot, tby)} if md_tbls else {})}
      else:
        text, enc = _read_text_auto(p)
        data = {"kind": "text", "encoding": enc, "preview": text[:4000]}
      info["extracted"] = data
      is_usable_img = data.get("kind") == "binary_asset" and data.get("asset_type") == "raster_image" and bool(data.get("valid_image"))
      usable_ok += int(data.get("kind") != "binary_asset" or is_usable_img)
      sub_statuses.append(str(data.get("parse_status") or "ok"))
      tot_units += int(data.get("units_reconciled_count") or 0)
      warns.extend(f"{rel}: {w}" for w in (data.get("warnings") or []))
      if (sk := int(data.get("ocr_pages_skipped") or 0)) > 0:
        warns.append(f"{rel}: skipped {sk} scanned PDF page(s) beyond 6-page OCR budget")
      smcs = data.get("missing_cells") or []
      tot_m += _merge_missing(all_m, by_col, smcs, int(data.get("missing_cells_total", len(smcs))), data.get("missing_cells_by_column") or {}, src_file=rel)
    except Exception as exc:
      info["error"] = err = f"{type(exc).__name__}: {exc}"
      failed_files.append(rel)
      warns.append(f"Failed to parse {rel}: {err}")
    entries.append(info)

  # Fallback to inline tables in task.md / case.json when materials contain zero tabular/PDF/SVG files.
  if not any(p.suffix.lower() in PRIMARY_DATA_EXTS for p, _ in mat_files):
    for rel, ext, loader in (
      ("task.md", ".md", lambda fp: _extract_markdown_tables(_read_text_auto(fp)[0])),
      ("case.json", ".json", lambda fp: _extract_case_json_inline_tables(json.loads(fp.read_text(encoding="utf-8-sig")))),
    ):
      fp = input_dir / rel
      if not fp.is_file():
        continue
      try:
        tbls, tmcs, tmtot, tby = loader(fp)
      except Exception:
        continue
      if tbls:
        ex_obj = {"kind": "inline_table", "source_kind": "inline_table", "parse_status": "ok", "table_count": len(tbls), "tables": tbls, **_mc_fields(tmcs, tmtot, tby)}
        entries.append({"relpath": rel, "path": rel, "abs_path": fp.resolve().as_posix(), "ext": ext, "size_bytes": fp.stat().st_size, "sha256": sha256_file(fp), "source_kind": "inline_table", "parse_status": "ok", "tables": tbls, "extracted": ex_obj})
        usable_ok += 1
        sub_statuses.append("ok")
        tot_m += _merge_missing(all_m, by_col, tmcs, tmtot, tby, src_file=rel)

  parse_status = "missing_source" if not entries else (("parse_error" if usable_ok == 0 else "partial_parse_error") if failed_files else ("degraded_fallback" if "degraded_fallback" in sub_statuses else ("partial_ocr" if "partial_ocr" in sub_statuses else "ok")))
  return {"schema_version": "2.0", "parse_status": parse_status, "input_dir": input_dir.resolve().as_posix(), "source_count": len(entries), "sources": entries, **_mc_fields(all_m, tot_m, by_col), "units_reconciled_count": tot_units, "failed_files": failed_files, "warnings": warns, "uncertainty": list(warns)}

def main() -> int:
  ap = argparse.ArgumentParser(description="Extract raw scientific input materials into source_ledger.json.")
  ap.add_argument("--input-dir", required=True)
  ap.add_argument("--out", required=True)
  args = ap.parse_args()
  out_p = Path(args.out).resolve()
  out_p.parent.mkdir(parents=True, exist_ok=True)
  lg = extract_all(Path(args.input_dir).resolve())
  pe._atomic_write_text(out_p, json.dumps(lg, ensure_ascii=False, indent=2) + "\n")
  sums = []
  for s in lg["sources"]:
    ex = s.get("extracted") or {}
    k = ex.get("kind")
    it: dict[str, Any] = {"relpath": s["relpath"], "kind": k, "sha256": s["sha256"]}
    if k == "table":
      it.update({"headers": ex.get("headers"), "row_count": ex.get("row_count"), "total_rows": ex.get("total_rows", ex.get("row_count"))})
    elif k == "workbook":
      it["sheets"] = [{"sheet": sh["sheet"], "rows": sh["row_count"], "total_rows": sh.get("total_rows", sh["row_count"]), "headers": sh["headers"]} for sh in ex.get("sheets", [])]
      if ex.get("uncached_formulas_detected"):
        it.update({"uncached_formulas_detected": True, "uncached_formula_count": ex.get("uncached_formula_count", 0)})
    elif k == "svg":
      it.update({"viewBox": ex.get("viewBox"), "layers": [ly["id"] for ly in ex.get("layers", [])[:25]], "text_count": ex.get("text_count")})
    elif k == "pdf":
      it.update({"page_count": ex.get("page_count"), "ocr_used": ex.get("ocr_used"), "table_count": len(ex.get("merged_tables") or ex.get("tables", [])), **({"hybrid_image_pages": ex["hybrid_image_pages"]} if ex.get("hybrid_image_pages") else {})})
    elif k == "pptx":
      it.update({"slide_count": ex.get("slide_count", 0), "chart_count": len(ex.get("charts") or []), "note_count": len(ex.get("notes") or [])})
    elif k == "inline_table":
      tbls = ex.get("tables") or []
      it.update({"source_kind": "inline_table", "table_count": len(tbls), "tables": [{"headers": t.get("headers"), "row_count": t.get("row_count")} for t in tbls[:4]]})
    elif k == "text" and ex.get("tables"):
      it["table_count"] = len(ex.get("tables") or [])
    elif k == "binary_asset" and ex.get("asset_type") == "raster_image":
      it.update({ak: ex[ak] for ak in ("asset_type", "width", "height", "valid_image") if ak in ex})
    sums.append(it)
  pe.safe_print_json({"ledger_path": out_p.as_posix(), "parse_status": lg["parse_status"], "source_count": lg["source_count"], "missing_cells_total": lg["missing_cells_total"], "missing_cells_by_column": lg["missing_cells_by_column"], "missing_cells": lg["missing_cells"][:12], "units_reconciled_count": lg["units_reconciled_count"], "sources_summary": sums, **({"warnings": lg["warnings"][:5]} if lg["warnings"] else {})}, compact_max=5400)
  return 0

if __name__ == "__main__":
  raise SystemExit(main())
