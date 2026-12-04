#!/usr/bin/env python3
"""Step 1: Lossless scientific source ingestion into a frozen `source_ledger.json` (v2.0)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, csv, io, json, math, os, re, shutil, subprocess, tempfile, time, zipfile
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
  sys.path.insert(0, str(SCRIPTS_DIR))

import probe_env as pe
from probe_env import ensure_utf8_stdio, safe_print_json, sha256_file, walk_material_files

ensure_utf8_stdio()

EXPLICIT_MISSING_TOKENS = {"na", "n/a", "nan", "nr", "n.r.", "nd", "n.d.", "null", "missing", "unreported"}
NUMERIC_ONLY_MISSING_TOKENS = {"none", "-", "--", "—", ""}
FREE_TEXT_COL_HINTS = {"note", "notes", "comment", "comments", "remark", "remarks", "revision_note", "description", "memo"}
BINARY_EXTS = {
  ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".webp", ".ico",
  ".zip", ".gz", ".tar", ".bz2", ".xz", ".7z", ".rar", ".h5", ".hdf5",
  ".npy", ".npz", ".parquet", ".feather", ".pkl", ".pickle", ".bin", ".exe",
  ".dll", ".so", ".dylib", ".ttf", ".otf", ".ttc", ".woff", ".woff2",
  ".rds", ".rdata", ".mat", ".sav", ".pzfx", ".opju", ".ai", ".eps",
  ".emf", ".wmf", ".svgz", ".db", ".sqlite",
}
MAX_PREVIEW_ROWS = 50
PDF_MAX_ROWS = 500
MAX_MISSING_CELLS = 150
_THOUSANDS_RE = re.compile(r"^[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?$")
_DEC_COMMA_RE = re.compile(r"^[+-]?\d+,\d+$")
_NEW_TABLE_RE = re.compile(
  r"^\s*(?:Table\s+S?\d+(?!\s*\(?\s*cont(?:inued|\.)?)|表\s*S?\d+(?!\s*(?:[\(（]?\s*续|\(?\s*cont)))",
  re.IGNORECASE | re.MULTILINE,
)
_CONT_TABLE_RE = re.compile(
  r"^\s*(?:续表|Table\s+S?\d+\s*\(?\s*cont|表\s*S?\d+\s*[\(（]?\s*续)",
  re.IGNORECASE | re.MULTILINE,
)

def _parse_cell(raw: Any) -> tuple[str, float | None, str]:
  if raw is None:
    return "", None, "numeric_blank"
  s = str(raw).strip()
  low = s.lower()
  if low in EXPLICIT_MISSING_TOKENS:
    return s, None, "explicit"
  if low in NUMERIC_ONLY_MISSING_TOKENS:
    return s, None, "numeric_blank"
  norm = s.replace("−", "-")
  if "," in norm:
    if _THOUSANDS_RE.match(norm):
      norm = norm.replace(",", "")
    elif _DEC_COMMA_RE.match(norm):
      norm = norm.replace(",", ".")
    else:
      return s, None, ""
  try:
    val = float(norm)
    return (s, None, "explicit") if not math.isfinite(val) else (s, val, "")
  except ValueError:
    return s, None, ""

def _dedup_headers(raw_headers: list[Any]) -> list[str]:
  out, seen = [], {}
  for i, h in enumerate(raw_headers):
    base = str(h).strip() if (h is not None and str(h).strip()) else f"col_{i}"
    cnt = seen.get(base, 0) + 1
    seen[base] = cnt
    cand = base if cnt == 1 else f"{base}_{cnt}"
    while cnt > 1 and cand in seen:
      cnt += 1
      cand = f"{base}_{cnt}"
    seen[cand] = max(seen.get(cand, 0), 1)
    out.append(cand)
  return out

def _is_numeric_column(col_name: str, raw_col_values: list[Any]) -> bool:
  if col_name.strip().lower() in FREE_TEXT_COL_HINTS:
    return False
  ne, nc = 0, 0
  for v in raw_col_values:
    s, num, miss = _parse_cell(v)
    if num is not None:
      nc += 1
      ne += 1
    elif s and miss not in ("explicit", "numeric_blank"):
      ne += 1
  return nc > 0 and (nc / max(ne, 1)) >= 0.5

def _read_text_auto(path: Path) -> tuple[str, str]:
  raw = path.read_bytes()
  for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
    try:
      return raw.decode(enc), enc
    except UnicodeDecodeError:
      continue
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
      rec[h] = num if num is not None else rs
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
  return {"headers": headers, "row_count": len(rows), "rows_truncated": len(rows) > MAX_PREVIEW_ROWS, "rows": rows[:MAX_PREVIEW_ROWS], "numeric_stats": _compute_numeric_stats(headers, rows), **_mc_fields(mcs, m_tot, by_col)}, mcs, m_tot, by_col

def ingest_delimited(path: Path) -> dict[str, Any]:
  text, enc = _read_text_auto(path)
  sample = "\n".join(text.splitlines()[:5])
  if path.suffix.lower() == ".tsv":
    delim = "\t"
  else:
    try:
      delim = csv.Sniffer().sniff(sample, delimiters=",\t;").delimiter
    except Exception:
      tc, sc, cc = sample.count("\t"), sample.count(";"), sample.count(",")
      delim = "\t" if (tc > 0 and tc >= max(sc, cc)) else (";" if sc > cc else ",")
  raw_idx = [(i, r) for i, r in enumerate(csv.reader(io.StringIO(text), delimiter=delim), start=1) if any(c.strip() for c in r)]
  if not raw_idx:
    return {"kind": "table", "encoding": enc, "delimiter": delim, "headers": [], "row_count": 0, "rows": [], **_mc_fields([], 0, {})}
  body, _, _, _ = _build_table_body(_dedup_headers(raw_idx[0][1]), [r for _, r in raw_idx[1:]], [rn for rn, _ in raw_idx[1:]])
  return {"kind": "table", "encoding": enc, "delimiter": delim, **body}

def run_soffice_isolated(src_path: Path, target_ext: str, out_dir: Path, timeout_s: int = 45) -> Path | None:
  """Run LibreOffice headless with isolated temp HOME + UserInstallation + retry on exit 81."""
  if not (exe := shutil.which("soffice") or shutil.which("libreoffice")):
    return None
  out_dir.mkdir(parents=True, exist_ok=True)
  for attempt in range(2):
    with tempfile.TemporaryDirectory(prefix="svc_soffice_") as td:
      td_p = Path(td)
      (prof := td_p / "profile").mkdir(parents=True, exist_ok=True)
      env = {**os.environ, "HOME": str(td_p), "XDG_CONFIG_HOME": str(td_p / ".config"), "XDG_CACHE_HOME": str(td_p / ".cache")}
      cmd = [exe, f"-env:UserInstallation={prof.resolve().as_uri()}", "--headless", "--nologo", "--nodefault", "--nofirststartwizard", "--norestore", "--convert-to", target_ext, "--outdir", str(out_dir), str(src_path)]
      try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s, check=False)
        if proc.returncode == 0 and (exp := out_dir / f"{src_path.stem}.{target_ext}").is_file():
          return exp
        if proc.returncode == 81 and attempt == 0:
          continue
      except Exception:
        break
  return None

def _pack_sheet(name: str, indexed_rows):
  clean = [it for it in indexed_rows if any(v is not None and str(v).strip() != "" for v in it[1])]
  if not clean:
    return {"sheet": name, "headers": [], "row_count": 0, "rows": [], **_mc_fields([], 0, {})}, [], 0, {}
  bskip = 0
  while len(clean) >= 2 and bskip < 3 and clean[0][2] == 1 and max(clean[1][2], sum(1 for v in clean[1][1] if v is not None and str(v).strip() != "")) >= 3:
    clean.pop(0)
    bskip += 1
  body, mcs, m_tot, by_col = _build_table_body(_dedup_headers(clean[0][1]), [it[1] for it in clean[1:]], [it[0] for it in clean[1:]], sheet=name)
  out = {"sheet": name, "header_row_number": clean[0][0], **body, **({"banner_rows_skipped": bskip} if bskip else {})}
  return out, mcs, m_tot, by_col

def ingest_xlsx(path: Path) -> dict[str, Any]:
  if path.suffix.lower() == ".xls":
    try:
      import xlrd
      sheets, all_m, tot_m, by_col = [], [], 0, {}
      for sh in xlrd.open_workbook(str(path)).sheets():
        grid = [[sh.cell_value(r, c) for c in range(sh.ncols)] for r in range(sh.nrows)]
        rcnts = [sum(1 for v in r if v is not None and str(v).strip() != "") for r in grid]
        s_obj, mcs, m_tot, sc = _pack_sheet(sh.name, [(i + 1, grid[i], rcnts[i]) for i in range(len(grid))])
        sheets.append(s_obj)
        tot_m += _merge_missing(all_m, by_col, mcs, m_tot, sc)
      return {"kind": "workbook", "engine": "xlrd", "sheets": sheets, **_mc_fields(all_m, tot_m, by_col)}
    except Exception:
      with tempfile.TemporaryDirectory(prefix="svc_xls_") as td:
        if (conv := run_soffice_isolated(path, "xlsx", Path(td))) and conv.is_file():
          return {**ingest_xlsx(conv), "converted_from_xls": True}
      raise

  import openpyxl
  use_ro = path.stat().st_size > 5 * 1024 * 1024
  wb = openpyxl.load_workbook(str(path), data_only=True, read_only=use_ro)
  sheets, all_m, tot_m, by_col, suspect, by_name = [], [], 0, {}, {}, {}
  try:
    for name in wb.sheetnames:
      ws = wb[name]
      if not use_ro:
        mr, mc = ws.max_row or 0, ws.max_column or 0
        grid = [list(r) for r in ws.iter_rows(min_row=1, max_row=mr, min_col=1, max_col=mc, values_only=True)] if (mr and mc) else []
      else:
        grid = [list(r) for r in ws.iter_rows(values_only=True)]
      rcnts = [sum(1 for v in r if v is not None and str(v).strip() != "") for r in grid]
      mfilled = 0
      if not use_ro and grid:
        for rng in list(ws.merged_cells.ranges):
          c1, r1, c2, r2 = rng.bounds
          if 1 <= r1 <= len(grid) and 1 <= c1 <= len(grid[r1 - 1]) and (tv := grid[r1 - 1][c1 - 1]) is not None and str(tv).strip() != "":
            for rr in range(r1, min(r2, len(grid)) + 1):
              rref = grid[rr - 1]
              for cc in range(c1, min(c2, len(rref)) + 1):
                if (rr, cc) != (r1, c1) and rref[cc - 1] is None:
                  rref[cc - 1] = tv
                  mfilled += 1
      samp = grid[:200]
      nfrac = lambda rs: (sum(1 for r in rs for v in r if v is None) / t) if (t := sum(len(r) for r in rs)) else 0.0
      if nfrac(samp) > 0.20 or (len(samp) >= 2 and nfrac(samp[1:]) > 0.20):
        suspect[name] = samp
      s_obj, mcs, m_tot, sc = _pack_sheet(name, [(i + 1, grid[i], rcnts[i]) for i in range(len(grid))])
      if mfilled:
        s_obj["merged_cells_filled"] = mfilled
      sheets.append(s_obj)
      by_name[name] = s_obj
      tot_m += _merge_missing(all_m, by_col, mcs, m_tot, sc)
  finally:
    wb.close()

  warns = []
  if suspect:
    try:
      wb_f = openpyxl.load_workbook(str(path), data_only=False, read_only=True)
      try:
        for sn, sg in suspect.items():
          if sn in wb_f.sheetnames and (uc := sum(1 for ri, fr in enumerate(wb_f[sn].iter_rows(max_row=len(sg), values_only=True)) for ci, fv in enumerate(fr[: len(sg[ri])]) if sg[ri][ci] is None and isinstance(fv, str) and fv.startswith("="))):
            by_name[sn].update({"uncached_formulas_detected": True, "uncached_formula_count": uc})
            warns.append(f"uncached_formulas_detected: sheet '{sn}' has {uc} formula cell(s) with uncached None values")
      finally:
        wb_f.close()
    except Exception:
      pass
  return {"kind": "workbook", "engine": "openpyxl", "sheets": sheets, **_mc_fields(all_m, tot_m, by_col), **({"uncached_formulas_detected": True, "warnings": warns} if warns else {})}

def _xml_tables(root: Any) -> list[dict[str, Any]]:
  return [{"headers": r[0], "row_count": len(r) - 1, "rows": r[1 : MAX_PREVIEW_ROWS + 1]} for tbl in root.xpath(".//*[local-name()='tbl']") if (r := [["".join(tc.itertext()).strip() for tc in tr.xpath("./*[local-name()='tc']")] for tr in tbl.xpath("./*[local-name()='tr']")])]

def ingest_docx(path: Path) -> dict[str, Any]:
  paras, tables = [], []
  try:
    import docx
    doc = docx.Document(str(path))
    paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    tables = [{"headers": tr[0], "row_count": len(tr) - 1, "rows": tr[1 : MAX_PREVIEW_ROWS + 1]} for t in doc.tables if (tr := [[c.text.strip() for c in r.cells] for r in t.rows])]
  except Exception:
    from lxml import etree
    with zipfile.ZipFile(path, "r") as zf:
      if "word/document.xml" in zf.namelist():
        root = etree.fromstring(zf.read("word/document.xml"), etree.XMLParser(huge_tree=True, resolve_entities=False))
        paras = [t for p in root.xpath(".//*[local-name()='p']") if (t := "".join(p.itertext()).strip())]
        tables = _xml_tables(root)
  return {"kind": "docx", "paragraphs": paras[:100], "tables": tables[:10], **_mc_fields([], 0, {})}

def _collect_pptx_shapes(shapes, texts, tables) -> None:
  for sh in shapes:
    if getattr(sh, "shape_type", None) == 6 and hasattr(sh, "shapes"):
      _collect_pptx_shapes(sh.shapes, texts, tables)
    elif getattr(sh, "has_table", False) and (tr := [[c.text.strip() for c in r.cells] for r in sh.table.rows]):
      tables.append({"headers": tr[0], "row_count": len(tr) - 1, "rows": tr[1 : MAX_PREVIEW_ROWS + 1]})
    elif getattr(sh, "has_text_frame", False) and (txt := (sh.text or "").strip()):
      texts.append(txt)

def ingest_pptx(path: Path) -> dict[str, Any]:
  slides = []
  try:
    from pptx import Presentation
    for idx, sl in enumerate(Presentation(str(path)).slides, start=1):
      texts, tables = [], []
      _collect_pptx_shapes(sl.shapes, texts, tables)
      slides.append({"slide": idx, "texts": texts[:40], "tables": tables[:10]})
  except Exception:
    from lxml import etree
    with zipfile.ZipFile(path, "r") as zf:
      snames = sorted((n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)), key=lambda s: int(re.search(r"(\d+)", Path(s).stem).group(1)))
      for idx, name in enumerate(snames, start=1):
        root = etree.fromstring(zf.read(name), etree.XMLParser(huge_tree=True, resolve_entities=False))
        slides.append({"slide": idx, "texts": [t for a in root.xpath(".//*[local-name()='t']") if (t := "".join(a.itertext()).strip())][:40], "tables": _xml_tables(root)[:10]})
  return {"kind": "pptx", "slide_count": len(slides), "slides": slides, **_mc_fields([], 0, {})}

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

def _detect_tesseract_langs() -> list[str]:
  try:
    p = _run_txt(["tesseract", "--list-langs"], timeout=8)
    return [s for ln in ((p.stdout or "") + "\n" + (p.stderr or "")).splitlines() if (s := ln.strip()) and not s.lower().startswith("list of") and " " not in s and s.lower() != "osd"]
  except Exception:
    return []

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
        except Exception:
          pass
      if not rendered:
        try:
          import fitz
          with fitz.open(str(path)) as doc:
            if 1 <= pno <= len(doc):
              doc[pno - 1].get_pixmap(dpi=300, colorspace=fitz.csRGB, alpha=False).save(str(img_p))
              rendered = img_p.is_file()
        except Exception:
          pass
      if not rendered:
        continue
      rendered_any, best_txt, best_psm = True, "", "3"
      for psm in ("3", "4"):
        try:
          if len(cand := (_run_txt(["tesseract", str(img_p), "stdout", "-l", lang_arg, "--psm", psm], timeout=30, env=env).stdout or "").strip()) > len(best_txt):
            best_txt, best_psm = cand, psm
          if len(best_txt) >= 80:
            break
        except Exception:
          continue
      pages_ocr.append({"page": pno, "text": best_txt, "engine": f"tesseract_psm{best_psm}_{lang_arg}"})
  return pages_ocr, (bool(page_numbers) and not rendered_any)

def _reconcile_symbol_units(cell: str, page_fitz_text: str) -> str:
  if not cell or not page_fitz_text:
    return cell
  out = cell
  for wrong, right in (("mg/mL", "μg/mL"), ("mM", "μM"), ("mL", "μL"), ("mg", "μg"), ("mm", "μm")):
    ra = right.replace("μ", "µ")
    if wrong in out and (right in page_fitz_text or ra in page_fitz_text):
      ew, er, era = re.escape(wrong), re.escape(right), re.escape(ra)
      def _fix(m, w=ew, r=right, re_r=er, re_ra=era):
        n = re.escape(m.group(1))
        return f"{m.group(1)} {r}" if (re.search(rf"\b{n}\s*(?:{re_r}|{re_ra})(?![/\w])", page_fitz_text) and not re.search(rf"\b{n}\s*{w}(?![/\w])", page_fitz_text)) else m.group(0)
      out = re.sub(rf"\b(\d+(?:\.\d+)?)\s*{ew}(?![/\w])", _fix, out)
      if not re.search(rf"(?<![/\w]){ew}(?![/\w])", page_fitz_text):
        out = re.sub(rf"([\(（]){ew}([\)）])", rf"\g<1>{right}\g<2>", out)
  return out

def _header_similarity(h1: list[str], h2: list[str]) -> float:
  return (sum(1 for a, b in zip(h1, h2) if a.strip().lower() == b.strip().lower()) / len(h1)) if (h1 and len(h1) == len(h2)) else 0.0

def ingest_pdf(path: Path) -> dict[str, Any]:
  pages_data, tables_out, raw_blobs, mcs = [], [], [], []
  m_tot, m_col, units_rec, total_chars, parse_status, page_count = 0, {}, 0, 0, "ok", 0
  italics_by_pg, fitz_texts, plumber_texts = {}, {}, {}

  def _mk_rec(row, hdr, ri, pg=None):
    rec = {"_row_index": ri, **({"_page": pg} if pg is not None else {})}
    for ci, h in enumerate(hdr):
      rs, nm, _ = _parse_cell(row[ci] if ci < len(row) else "")
      rec[h or f"col_{ci}"] = nm if nm is not None else rs
    return rec

  def _rec_mc(pg, ti, ri, col, rs, rhead):
    nonlocal m_tot
    m_tot += 1
    m_col[col] = m_col.get(col, 0) + 1
    if len(mcs) < MAX_MISSING_CELLS:
      mcs.append({"page": pg, "table_index": ti, "row_index": ri, "column": col, "raw_value": rs, "row_head": rhead})

  try:
    import fitz
    with fitz.open(str(path)) as doc:
      page_count = len(doc)
      for idx, page in enumerate(doc, start=1):
        fitz_texts[idx] = txt = page.get_text("text") or ""
        total_chars += len(txt.strip())
        italics_by_pg[idx] = list(dict.fromkeys(
          st for blk in page.get_text("dict").get("blocks", []) for ln in blk.get("lines", []) for sp in ln.get("spans", [])
          if (st := str(sp.get("text") or "").strip()) and ((int(sp.get("flags") or 0) & 2) or "italic" in str(sp.get("font") or "").lower() or "oblique" in str(sp.get("font") or "").lower())
        ))
  except Exception:
    if shutil.which("pdftotext"):
      try:
        proc = _run_txt(["pdftotext", "-enc", "UTF-8", str(path), "-"])
        if proc.returncode == 0 and proc.stdout:
          parts = proc.stdout.split("\f")
          if parts and not parts[-1].strip():
            parts.pop()
          page_count = len(parts)
          for idx, ptxt in enumerate(parts, start=1):
            fitz_texts[idx] = ptxt
            total_chars += len(ptxt.strip())
      except Exception:
        pass

  t0 = time.monotonic()
  try:
    import pdfplumber
    with pdfplumber.open(str(path)) as pdf:
      page_count = max(page_count, len(pdf.pages))
      for idx, page in enumerate(pdf.pages, start=1):
        if (time.monotonic() - t0) > 25.0:
          parse_status = "degraded_fallback"
          break
        plumber_texts[idx] = ptxt = page.extract_text() or ""
        if idx not in fitz_texts:
          total_chars += len(ptxt.strip())
        raw_tables = page.extract_tables() or []
        if not raw_tables:
          cue = fitz_texts.get(idx) or ptxt
          if (re.search(r"\b(Table|±|SD|SEM|Mean|Median|IQR)\b|表\s*\d", cue) or len(re.findall(r"\d+\.\d+", cue)) >= 6) and (time.monotonic() - t0) < 20.0:
            raw_tables = page.extract_tables({"vertical_strategy": "text", "horizontal_strategy": "text"}) or []
        fp = fitz_texts.get(idx, "")
        for ti, raw_t in enumerate(raw_tables, start=1):
          cleaned = []
          for r in raw_t:
            if not (r and any((c or "").strip() for c in r)):
              continue
            row_c = []
            for c in r:
              nc = re.sub(r"\s+", " ", (c or "")).strip()
              rc = _reconcile_symbol_units(nc, fp)
              units_rec += int(rc != nc)
              row_c.append(rc)
            cleaned.append(row_c)
          if not cleaned:
            continue
          raw_blobs.append({"page": idx, "table_index": ti, "raw_rows": cleaned})
          if len(cleaned) < 2:
            continue
          hdr, srows = cleaned[0], []
          for ri, row in enumerate(cleaned[1:], start=1):
            srows.append(_mk_rec(row, hdr, ri))
            for ci, h in enumerate(hdr):
              rs, _, miss = _parse_cell(row[ci] if ci < len(row) else "")
              if miss == "explicit" or re.search(r"\b(NR|NA|N/A|ND)\b", rs):
                _rec_mc(idx, ti, ri, h or f"col_{ci}", rs, row[0] if row else "")
          tables_out.append({"page": idx, "table_index": ti, "headers": hdr, "row_count": len(srows), "rows_truncated": len(srows) > PDF_MAX_ROWS, "rows": srows[:PDF_MAX_ROWS]})
  except Exception:
    pass

  merged_tables = []
  for blob in raw_blobs:
    if not (rr := blob["raw_rows"]):
      continue
    fnum = any((_parse_cell(c)[1] is not None) or bool(re.search(r"\d+\.\d+|\d+\s*[±+]\s*(?:\d|NR|NA)", str(c))) for c in rr[0])
    ptxt = fitz_texts.get(blob["page"]) or plumber_texts.get(blob["page"]) or ""
    is_cont = bool(_CONT_TABLE_RE.search(ptxt))
    starts_new = bool(_NEW_TABLE_RE.search(ptxt)) and not (blob["table_index"] == 1 and is_cont)
    if merged_tables and blob["page"] == merged_tables[-1]["page_end"] + 1 and len(merged_tables[-1]["headers"]) == len(rr[0]) and not starts_new and (fnum or is_cont or _header_similarity(rr[0], merged_tables[-1]["headers"]) >= 0.8):
      tgt = merged_tables[-1]
      tgt["page_end"] = blob["page"]
      cont = rr[1:] if _header_similarity(rr[0], tgt["headers"]) >= 0.8 else rr
      bi = len(tgt["rows"]) + 1
      tgt["rows"].extend(_mk_rec(row, tgt["headers"], bi + off, blob["page"]) for off, row in enumerate(cont))
      tgt["row_count"] = len(tgt["rows"])
    elif len(rr) >= 2:
      mrows = [_mk_rec(row, rr[0], ri, blob["page"]) for ri, row in enumerate(rr[1:], start=1)]
      merged_tables.append({"page_start": blob["page"], "page_end": blob["page"], "headers": rr[0], "row_count": len(mrows), "rows": mrows})

  if merged_tables:
    mcs, m_tot, m_col = [], 0, {}
    for ti, mt in enumerate(merged_tables, start=1):
      hdr = mt["headers"]
      fcol = (hdr[0] or "col_0") if hdr else ""
      for rec in mt["rows"]:
        for ci, h in enumerate(hdr):
          col = h or f"col_{ci}"
          rs, _, miss = _parse_cell(rec.get(col, ""))
          if miss == "explicit" or re.search(r"\b(NR|NA|N/A|ND)\b", rs):
            _rec_mc(rec.get("_page", mt["page_start"]), ti, rec.get("_row_index"), col, rs, str(rec.get(fcol, "")) if fcol else "")
      mt["rows_truncated"] = len(mt["rows"]) > PDF_MAX_ROWS
      mt["rows"] = mt["rows"][:PDF_MAX_ROWS]

  if page_count == 0 and shutil.which("pdfinfo"):
    try:
      if (m := re.search(r"^Pages:\s*(\d+)", _run_txt(["pdfinfo", str(path)], timeout=10).stdout or "", re.MULTILINE)):
        page_count = int(m.group(1))
    except Exception:
      pass
  ocr_targets = [pno for pno in range(1, max(page_count, 1) + 1) if len((fitz_texts.get(pno) or plumber_texts.get(pno) or "").strip()) < 40]
  ocr_used, ocr_pages, ocr_skipped = False, [], 0
  if ocr_targets or page_count == 0:
    targets = ocr_targets or list(range(1, min(max(page_count, 1), 6) + 1))
    ocr_skipped = max(0, len(targets) - 6)
    ocr_pages, missing_ocr = _ocr_selected_pdf_pages(path, targets, max_pages=6)
    ocr_used = any(bool(op.get("text", "").strip()) for op in ocr_pages)
    if ocr_used:
      parse_status = "partial_ocr"
    elif missing_ocr or (total_chars < 400 and not ocr_used):
      parse_status = "degraded_fallback"

  ocr_by_pg = {op["page"]: op["text"] for op in ocr_pages}
  for pno in range(1, max(page_count, len(ocr_pages)) + 1):
    txt = fitz_texts.get(pno) or plumber_texts.get(pno) or ""
    if len(txt.strip()) < 40 and pno in ocr_by_pg:
      txt = ocr_by_pg[pno]
    pages_data.append({"page": pno, "char_count": len(txt), "italic_spans": italics_by_pg.get(pno, []), "text": txt})
  return {"kind": "pdf", "parse_status": parse_status, "page_count": len(pages_data), "total_extractable_chars": total_chars, "ocr_used": ocr_used, "ocr_pages_skipped": ocr_skipped, "units_reconciled_count": units_rec, "pages": pages_data, "tables": tables_out, "merged_tables": merged_tables, **_mc_fields(mcs, m_tot, m_col)}

def _cap_json_data(obj: Any) -> dict[str, Any]:
  if isinstance(obj, list) and len(obj) > MAX_PREVIEW_ROWS:
    return {"kind": "json", "item_count": len(obj), "data": obj[:MAX_PREVIEW_ROWS]}
  if isinstance(obj, dict):
    lens = {k: len(v) for k, v in obj.items() if isinstance(v, list) and len(v) > MAX_PREVIEW_ROWS}
    return {"kind": "json", "data": {k: (v[:MAX_PREVIEW_ROWS] if k in lens else v) for k, v in obj.items()}, **({"truncated_list_lengths": lens} if lens else {})}
  return {"kind": "json", "data": obj}

def extract_all(input_dir: Path | str) -> dict[str, Any]:
  input_dir = Path(input_dir)
  entries, all_m, warns, failed_files, sub_statuses = [], [], [], [], []
  tot_m, by_col, tot_units, usable_ok = 0, {}, 0, 0
  mat_files = walk_material_files(input_dir)
  dispatch = {".csv": ingest_delimited, ".tsv": ingest_delimited, ".xlsx": ingest_xlsx, ".xls": ingest_xlsx, ".docx": ingest_docx, ".pptx": ingest_pptx, ".svg": ingest_svg, ".pdf": ingest_pdf}
  for p, rel in mat_files:
    ext = p.suffix.lower()
    info = {"relpath": rel, "abs_path": p.resolve().as_posix(), "ext": ext, "size_bytes": p.stat().st_size, "sha256": sha256_file(p)}
    try:
      if ext in BINARY_EXTS:
        data = {"kind": "binary_asset", "ext": ext, "size_bytes": info["size_bytes"]}
      elif ext in dispatch:
        data = dispatch[ext](p)
      elif ext == ".json":
        data = _cap_json_data(json.loads(p.read_text(encoding="utf-8-sig")))
      else:
        text, enc = _read_text_auto(p)
        data = {"kind": "text", "encoding": enc, "preview": text[:4000]}
      info["extracted"] = data
      usable_ok += int(data.get("kind") != "binary_asset")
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

  parse_status = "missing_source" if not mat_files else (("parse_error" if usable_ok == 0 else "partial_parse_error") if failed_files else ("degraded_fallback" if "degraded_fallback" in sub_statuses else ("partial_ocr" if "partial_ocr" in sub_statuses else "ok")))
  return {"schema_version": "2.0", "parse_status": parse_status, "input_dir": input_dir.resolve().as_posix(), "source_count": len(entries), "sources": entries, **_mc_fields(all_m, tot_m, by_col), "units_reconciled_count": tot_units, "failed_files": failed_files, "warnings": warns, "uncertainty": list(warns)}

def main() -> int:
  ap = argparse.ArgumentParser(description="Extract raw scientific input materials into source_ledger.json.")
  ap.add_argument("--input-dir", required=True)
  ap.add_argument("--out", required=True)
  args = ap.parse_args()
  out_p = Path(args.out).resolve()
  out_p.parent.mkdir(parents=True, exist_ok=True)
  lg = extract_all(Path(args.input_dir).resolve())
  out_p.write_text(json.dumps(lg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
  sums = []
  for s in lg["sources"]:
    ex = s.get("extracted") or {}
    k = ex.get("kind")
    it = {"relpath": s["relpath"], "kind": k, "sha256": s["sha256"]}
    if k == "table":
      it.update({"headers": ex.get("headers"), "row_count": ex.get("row_count")})
    elif k == "workbook":
      it["sheets"] = [{"sheet": sh["sheet"], "rows": sh["row_count"], "headers": sh["headers"]} for sh in ex.get("sheets", [])]
    elif k == "svg":
      it.update({"viewBox": ex.get("viewBox"), "layers": [ly["id"] for ly in ex.get("layers", [])[:25]], "text_count": ex.get("text_count")})
    elif k == "pdf":
      it.update({"page_count": ex.get("page_count"), "ocr_used": ex.get("ocr_used"), "table_count": len(ex.get("merged_tables") or ex.get("tables", []))})
    sums.append(it)
  pe.safe_print_json({"ledger_path": out_p.as_posix(), "parse_status": lg["parse_status"], "source_count": lg["source_count"], "missing_cells_total": lg["missing_cells_total"], "missing_cells_by_column": lg["missing_cells_by_column"], "missing_cells": lg["missing_cells"][:12], "units_reconciled_count": lg["units_reconciled_count"], "sources_summary": sums, **({"warnings": lg["warnings"][:5]} if lg["warnings"] else {})}, compact_max=5400)
  return 0

if __name__ == "__main__":
  raise SystemExit(main())
