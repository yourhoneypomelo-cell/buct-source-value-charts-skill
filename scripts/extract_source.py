#!/usr/bin/env python3
"""Step 1: Lossless scientific source ingestion into a frozen `source_ledger.json` (v1.5)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import csv
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from probe_env import ensure_utf8_stdio, safe_print_json, sha256_file, walk_material_files  # noqa: E402

ensure_utf8_stdio()

EXPLICIT_MISSING_TOKENS = {"na", "n/a", "nan", "nr", "n.r.", "nd", "n.d.", "null", "missing", "unreported"}
NUMERIC_ONLY_MISSING_TOKENS = {"none", "-", "--", "—", ""}
FREE_TEXT_COL_HINTS = {"note", "notes", "comment", "comments", "remark", "remarks", "revision_note", "description", "memo"}
BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".webp", ".ico",
    ".zip", ".gz", ".tar", ".bz2", ".xz", ".7z", ".rar", ".h5", ".hdf5",
    ".npy", ".npz", ".parquet", ".feather", ".pkl", ".pickle", ".bin", ".exe",
    ".dll", ".so", ".dylib", ".ttf", ".otf", ".ttc", ".woff", ".woff2",
}
MAX_PREVIEW_ROWS = 50


def _parse_cell(raw: Any) -> tuple[str, float | None, str]:
    if raw is None:
        return "", None, "numeric_blank"
    s = str(raw).strip()
    low = s.lower()
    if low in EXPLICIT_MISSING_TOKENS:
        return s, None, "explicit"
    if low in NUMERIC_ONLY_MISSING_TOKENS:
        return s, None, "numeric_blank"
    try:
        val = float(s.replace(",", "").replace("−", "-"))
        return (s, None, "explicit") if not math.isfinite(val) else (s, val, "")
    except ValueError:
        return s, None, ""


def _is_numeric_column(col_name: str, raw_col_values: list[Any]) -> bool:
    if col_name.strip().lower() in FREE_TEXT_COL_HINTS:
        return False
    non_empty, num_count = 0, 0
    for v in raw_col_values:
        s, num, miss = _parse_cell(v)
        if num is not None:
            num_count += 1
            non_empty += 1
        elif s and miss not in ("explicit", "numeric_blank"):
            non_empty += 1
    return num_count > 0 and (num_count / max(non_empty, 1)) >= 0.5


def _read_text_auto(path: Path) -> tuple[str, str]:
    raw_bytes = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw_bytes.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace"), "utf-8-replace"


def _compute_numeric_stats(headers: list[str], rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    stats: dict[str, dict[str, float]] = {}
    for h in headers:
        nums = [r.get(h) for r in rows if isinstance(r.get(h), (int, float)) and not isinstance(r.get(h), bool)]
        if nums:
            stats[h] = {"count": float(len(nums)), "min": float(min(nums)), "max": float(max(nums))}
    return stats


def _rows_to_records(headers: list[str], data_rows: list[list[Any]], num_cols: dict[str, bool], sheet_name: str = "") -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    missing_cells: list[dict[str, Any]] = []
    for row_idx, r in enumerate(data_rows, start=2):
        rec: dict[str, Any] = {"_row_number": row_idx}
        for col_idx, h in enumerate(headers):
            raw_s, num, miss = _parse_cell(r[col_idx] if col_idx < len(r) else None)
            rec[h] = num if num is not None else raw_s
            if miss == "explicit" or (miss == "numeric_blank" and num_cols.get(h, False)):
                entry: dict[str, Any] = {"row_number": row_idx, "column": h, "raw_value": raw_s, "row_context": {headers[i]: (str(r[i]).strip() if i < len(r) and r[i] is not None else "") for i in range(min(2, len(headers)))}}
                if sheet_name:
                    entry["sheet"] = sheet_name
                missing_cells.append(entry)
        rows.append(rec)
    return rows, missing_cells


def ingest_delimited(path: Path) -> dict[str, Any]:
    text, encoding = _read_text_auto(path)
    sample = "\n".join(text.splitlines()[:5])
    if path.suffix.lower() == ".tsv":
        delim = "\t"
    else:
        try:
            delim = csv.Sniffer().sniff(sample, delimiters=",\t;").delimiter
        except Exception:
            delim = "\t" if "\t" in sample else ","
    raw_rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    if not raw_rows:
        return {"kind": "table", "encoding": encoding, "delimiter": delim, "headers": [], "row_count": 0, "rows": [], "missing_cells": []}
    headers = [h.strip() for h in raw_rows[0]]
    data_rows = raw_rows[1:]
    num_cols = {h: _is_numeric_column(h, [r[i] if i < len(r) else "" for r in data_rows]) for i, h in enumerate(headers)}
    rows, missing_cells = _rows_to_records(headers, data_rows, num_cols)
    return {
        "kind": "table", "encoding": encoding, "delimiter": delim, "headers": headers,
        "row_count": len(rows), "rows_truncated": len(rows) > MAX_PREVIEW_ROWS,
        "rows": rows[:MAX_PREVIEW_ROWS], "numeric_stats": _compute_numeric_stats(headers, rows),
        "missing_cells": missing_cells,
    }


def run_soffice_isolated(src_path: Path, target_ext: str, out_dir: Path, timeout_s: int = 45) -> Path | None:
    """Run LibreOffice headless with isolated temp HOME + UserInstallation + retry on exit 81."""
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    for attempt in range(2):
        with tempfile.TemporaryDirectory(prefix="svc_soffice_") as td:
            td_p = Path(td)
            prof = td_p / "profile"
            prof.mkdir(parents=True, exist_ok=True)
            env = {**os.environ, "HOME": str(td_p), "XDG_CONFIG_HOME": str(td_p / ".config"), "XDG_CACHE_HOME": str(td_p / ".cache")}
            cmd = [exe, f"-env:UserInstallation={prof.resolve().as_uri()}", "--headless", "--nologo", "--nodefault", "--nofirststartwizard", "--norestore", "--convert-to", target_ext, "--outdir", str(out_dir), str(src_path)]
            try:
                proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout_s, check=False)
                expected = out_dir / f"{src_path.stem}.{target_ext}"
                if proc.returncode == 0 and expected.is_file():
                    return expected
                if proc.returncode == 81 and attempt == 0:
                    continue
            except Exception:
                break
    return None


def _pack_sheet(name: str, raw_rows: list[list[Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    clean = [r for r in raw_rows if any(v is not None and str(v).strip() != "" for v in r)]
    if not clean:
        return {"sheet": name, "headers": [], "row_count": 0, "rows": [], "missing_cells": []}, []
    headers = [str(h).strip() if (h is not None and str(h).strip()) else f"col_{i}" for i, h in enumerate(clean[0])]
    data_rows = clean[1:]
    num_cols = {h: _is_numeric_column(h, [r[i] if i < len(r) else None for r in data_rows]) for i, h in enumerate(headers)}
    rows, mcs = _rows_to_records(headers, data_rows, num_cols, sheet_name=name)
    return {
        "sheet": name, "headers": headers, "row_count": len(rows),
        "rows_truncated": len(rows) > MAX_PREVIEW_ROWS, "rows": rows[:MAX_PREVIEW_ROWS],
        "numeric_stats": _compute_numeric_stats(headers, rows), "missing_cells": mcs,
    }, mcs


def ingest_xlsx(path: Path) -> dict[str, Any]:
    if path.suffix.lower() == ".xls":
        try:
            import xlrd  # type: ignore

            book = xlrd.open_workbook(str(path))
            sheets, all_missing = [], []
            for sh in book.sheets():
                s_obj, mcs = _pack_sheet(sh.name, [[sh.cell_value(r, c) for c in range(sh.ncols)] for r in range(sh.nrows)])
                sheets.append(s_obj)
                all_missing.extend(mcs)
            return {"kind": "workbook", "engine": "xlrd", "sheets": sheets, "missing_cells": all_missing}
        except Exception:
            with tempfile.TemporaryDirectory(prefix="svc_xls_") as td:
                conv = run_soffice_isolated(path, "xlsx", Path(td))
                if conv and conv.is_file():
                    res = ingest_xlsx(conv)
                    res["converted_from_xls"] = True
                    return res
            raise

    import openpyxl  # type: ignore

    wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    sheets, all_missing = [], []
    try:
        for name in wb.sheetnames:
            s_obj, mcs = _pack_sheet(name, [list(r) for r in wb[name].iter_rows(values_only=True)])
            sheets.append(s_obj)
            all_missing.extend(mcs)
    finally:
        wb.close()
    return {"kind": "workbook", "engine": "openpyxl", "sheets": sheets, "missing_cells": all_missing}


def ingest_docx(path: Path) -> dict[str, Any]:
    paragraphs, tables = [], []
    try:
        import docx  # type: ignore

        doc = docx.Document(str(path))
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for t in doc.tables:
            t_rows = [[c.text.strip() for c in r.cells] for r in t.rows]
            if t_rows:
                tables.append({"headers": t_rows[0], "row_count": len(t_rows) - 1, "rows": t_rows[1:MAX_PREVIEW_ROWS + 1]})
    except Exception:
        from lxml import etree  # type: ignore

        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" in zf.namelist():
                root = etree.fromstring(zf.read("word/document.xml"), etree.XMLParser(huge_tree=True, resolve_entities=False))
                for p in root.xpath(".//*[local-name()='p']"):
                    txt = "".join(p.itertext()).strip()
                    if txt:
                        paragraphs.append(txt)
                for tbl in root.xpath(".//*[local-name()='tbl']"):
                    t_rows = [["".join(tc.itertext()).strip() for tc in tr.xpath("./*[local-name()='tc']")] for tr in tbl.xpath("./*[local-name()='tr']")]
                    if t_rows:
                        tables.append({"headers": t_rows[0], "row_count": len(t_rows) - 1, "rows": t_rows[1:MAX_PREVIEW_ROWS + 1]})
    return {"kind": "docx", "paragraphs": paragraphs[:100], "tables": tables[:10], "missing_cells": []}


def ingest_pptx(path: Path) -> dict[str, Any]:
    slides: list[dict[str, Any]] = []
    try:
        from pptx import Presentation  # type: ignore

        prs = Presentation(str(path))
        for idx, sl in enumerate(prs.slides, start=1):
            texts = [sh.text.strip() for sh in sl.shapes if getattr(sh, "has_text_frame", False) and sh.text.strip()]
            slides.append({"slide": idx, "texts": texts[:40]})
    except Exception:
        from lxml import etree  # type: ignore

        with zipfile.ZipFile(path, "r") as zf:
            slide_names = sorted((n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)), key=lambda s: int(re.search(r"(\d+)", Path(s).stem).group(1)))
            for idx, name in enumerate(slide_names, start=1):
                root = etree.fromstring(zf.read(name), etree.XMLParser(huge_tree=True, resolve_entities=False))
                texts = ["".join(a.itertext()).strip() for a in root.xpath(".//*[local-name()='t']") if "".join(a.itertext()).strip()]
                slides.append({"slide": idx, "texts": texts[:40]})
    return {"kind": "pptx", "slide_count": len(slides), "slides": slides, "missing_cells": []}


def ingest_svg(path: Path) -> dict[str, Any]:
    """XML-comment/PI-safe SVG inventory parser (`R1-03`)."""
    from lxml import etree  # type: ignore
    import svg_edit_guard as seg

    parse_status = "ok"
    try:
        root = etree.parse(str(path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False, recover=False)).getroot()
    except Exception:
        root = etree.parse(str(path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False, recover=True)).getroot()
        parse_status = "degraded_fallback"

    layers = [
        {"id": g.get("id"), "child_count": sum(1 for c in g if isinstance(c.tag, str)), "sha256": seg.canonical_element_hash(g)}
        for g in root.xpath(".//*[local-name()='g' and @id]") if isinstance(g.tag, str) and g.get("id")
    ]
    texts = []
    for t in root.xpath(".//*[local-name()='text']"):
        if isinstance(t.tag, str):
            content = "".join(t.itertext()).strip()
            if content:
                texts.append({"id": t.get("id"), "x": t.get("x"), "y": t.get("y"), "text": content})
    return {
        "kind": "svg", "parse_status": parse_status, "viewBox": root.get("viewBox"),
        "width": root.get("width"), "height": root.get("height"),
        "layer_count": len(layers), "layers": layers[:80],
        "text_count": len(texts), "texts": texts[:120],
        "raster_image_count": len(root.xpath(".//*[local-name()='image']")),
        "missing_cells": [],
    }


def _detect_tesseract_langs() -> list[str]:
    try:
        proc = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8, check=False)
        return [ln.strip() for ln in ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines() if ln.strip() and not ln.lower().startswith("list of") and " " not in ln.strip()]
    except Exception:
        return []


def _ocr_selected_pdf_pages(path: Path, page_numbers: list[int], max_pages: int = 6) -> tuple[list[dict[str, Any]], bool]:
    """Per-page OCR (`OMP_THREAD_LIMIT=1`, `--psm 3/4`, `<= 6` pages, `R1-13`, `R4-07`)."""
    if not shutil.which("tesseract"):
        return [], True
    langs = _detect_tesseract_langs()
    lang_arg = "chi_sim+eng" if ("chi_sim" in langs and "eng" in langs) else ("eng" if "eng" in langs else (langs[0] if langs else "eng"))
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    pages_ocr: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="svc_ocr_") as td:
        td_p = Path(td)
        for pno in page_numbers[:max_pages]:
            img_p = td_p / f"p{pno}.png"
            rendered = False
            if shutil.which("pdftoppm"):
                try:
                    subprocess.run(["pdftoppm", "-png", "-r", "300", "-f", str(pno), "-l", str(pno), "-singlefile", str(path), str(td_p / f"p{pno}")], check=False, capture_output=True, timeout=30)
                    rendered = img_p.is_file()
                except Exception:
                    pass
            if not rendered:
                try:
                    import fitz  # type: ignore

                    doc = fitz.open(str(path))
                    try:
                        if 1 <= pno <= len(doc):
                            doc[pno - 1].get_pixmap(dpi=300, colorspace=fitz.csRGB, alpha=False).save(str(img_p))
                            rendered = img_p.is_file()
                    finally:
                        doc.close()
                except Exception:
                    pass
            if not rendered:
                continue
            best_txt, best_psm = "", "3"
            for psm in ("3", "4"):
                try:
                    proc = subprocess.run(["tesseract", str(img_p), "stdout", "-l", lang_arg, "--psm", psm], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
                    cand = (proc.stdout or "").strip()
                    if len(cand) > len(best_txt):
                        best_txt, best_psm = cand, psm
                    if len(best_txt) >= 80:
                        break
                except Exception:
                    continue
            pages_ocr.append({"page": pno, "text": best_txt, "engine": f"tesseract_psm{best_psm}_{lang_arg}"})
    return pages_ocr, False


def _reconcile_symbol_units(cell: str, page_fitz_text: str) -> str:
    if not cell or not page_fitz_text:
        return cell
    out = cell
    for wrong, right in (("mM", "μM"), ("mL", "μL"), ("mg", "μg")):
        right_alt = right.replace("μ", "µ")
        if wrong in out and (right in page_fitz_text or right_alt in page_fitz_text):
            def _fix_num(m: re.Match[str], w: str = wrong, r: str = right, ra: str = right_alt) -> str:
                num = m.group(1)
                has_r = bool(re.search(rf"\b{re.escape(num)}\s*(?:{re.escape(r)}|{re.escape(ra)})\b", page_fitz_text))
                has_w = bool(re.search(rf"\b{re.escape(num)}\s*{re.escape(w)}\b", page_fitz_text))
                return f"{num} {r}" if (has_r and not has_w) else m.group(0)
            out = re.sub(rf"\b(\d+(?:\.\d+)?)\s*{wrong}\b", _fix_num, out)
            if not re.search(rf"\b{wrong}\b", page_fitz_text):
                out = re.sub(rf"\({wrong}\)", f"({right})", out)
    return out


def _header_similarity(h1: list[str], h2: list[str]) -> float:
    return (sum(1 for a, b in zip(h1, h2) if a.strip().lower() == b.strip().lower()) / len(h1)) if (h1 and len(h1) == len(h2)) else 0.0


def ingest_pdf(path: Path) -> dict[str, Any]:
    pages_data, tables_out, raw_table_blobs, missing_cells = [], [], [], []
    total_chars, parse_status, page_count = 0, "ok", 0
    italic_spans_by_page: dict[int, list[str]] = {}
    fitz_texts: dict[int, str] = {}
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(path))
        try:
            page_count = len(doc)
            for idx, page in enumerate(doc, start=1):
                txt = page.get_text("text") or ""
                fitz_texts[idx] = txt
                total_chars += len(txt.strip())
                italics: list[str] = []
                for blk in page.get_text("dict").get("blocks", []):
                    for ln in blk.get("lines", []):
                        for sp in ln.get("spans", []):
                            fn, fl, st = str(sp.get("font") or ""), int(sp.get("flags") or 0), str(sp.get("text") or "").strip()
                            if st and ((fl & 2) or "italic" in fn.lower() or "oblique" in fn.lower()) and st not in italics:
                                italics.append(st)
                italic_spans_by_page[idx] = italics
        finally:
            doc.close()
    except Exception:
        if shutil.which("pdftotext"):
            try:
                proc = subprocess.run(["pdftotext", "-enc", "UTF-8", str(path), "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False)
                if proc.returncode == 0 and proc.stdout:
                    parts = proc.stdout.split("\f")
                    if parts and not parts[-1].strip():
                        parts = parts[:-1]
                    page_count = len(parts)
                    for idx, ptxt in enumerate(parts, start=1):
                        fitz_texts[idx] = ptxt
                        total_chars += len(ptxt.strip())
            except Exception:
                pass

    plumber_texts: dict[int, str] = {}
    t_start = time.monotonic()
    try:
        import pdfplumber  # type: ignore

        with pdfplumber.open(str(path)) as pdf:
            page_count = max(page_count, len(pdf.pages))
            for idx, page in enumerate(pdf.pages, start=1):
                if (time.monotonic() - t_start) > 25.0:
                    parse_status = "degraded_fallback"
                    break
                ptxt = page.extract_text() or ""
                plumber_texts[idx] = ptxt
                if idx not in fitz_texts:
                    total_chars += len(ptxt.strip())
                raw_tables = page.extract_tables() or []
                if not raw_tables:
                    cue_src = fitz_texts.get(idx) or ptxt
                    if (re.search(r"\b(Table|±|SD|SEM|Mean|Median|IQR)\b", cue_src) or len(re.findall(r"\d+\.\d+", cue_src)) >= 6) and (time.monotonic() - t_start) < 20.0:
                        raw_tables = page.extract_tables({"vertical_strategy": "text", "horizontal_strategy": "text"}) or []
                fitz_p = fitz_texts.get(idx, "")
                for t_idx, raw_t in enumerate(raw_tables, start=1):
                    cleaned = [[_reconcile_symbol_units(re.sub(r"\s+", " ", (c or "")).strip(), fitz_p) for c in r] for r in raw_t if r and any((c or "").strip() for c in r)]
                    if not cleaned:
                        continue
                    raw_table_blobs.append({"page": idx, "table_index": t_idx, "raw_rows": cleaned})
                    if len(cleaned) < 2:
                        continue
                    headers = cleaned[0]
                    srows = []
                    for r_idx, row in enumerate(cleaned[1:], start=1):
                        rec: dict[str, Any] = {"_row_index": r_idx}
                        for c_idx, h in enumerate(headers):
                            key = h or f"col_{c_idx}"
                            raw_s, num, miss = _parse_cell(row[c_idx] if c_idx < len(row) else "")
                            rec[key] = num if num is not None else raw_s
                            if miss == "explicit" or re.search(r"\b(NR|NA|N/A|ND)\b", raw_s):
                                missing_cells.append({"page": idx, "table_index": t_idx, "row_index": r_idx, "column": key, "raw_value": raw_s, "row_head": row[0] if row else ""})
                        srows.append(rec)
                    tables_out.append({"page": idx, "table_index": t_idx, "headers": headers, "row_count": len(srows), "rows": srows[:MAX_PREVIEW_ROWS]})
    except Exception:
        pass

    merged_tables: list[dict[str, Any]] = []
    for blob in raw_table_blobs:
        raw_r = blob["raw_rows"]
        if not raw_r:
            continue
        first_has_num = any((_parse_cell(c)[1] is not None) or bool(re.search(r"\d+\.\d+|\d+\s*[±+]\s*(?:\d|NR|NA)", str(c))) for c in raw_r[0])
        ptxt = fitz_texts.get(blob["page"]) or plumber_texts.get(blob["page"]) or ""
        starts_new = bool(re.search(r"^\s*Table\s+\d+(?!\s*\(cont)", ptxt, re.IGNORECASE | re.MULTILINE))
        can_merge = bool(merged_tables) and blob["page"] == merged_tables[-1]["page_end"] + 1 and len(merged_tables[-1]["headers"]) == len(raw_r[0]) and not starts_new and (first_has_num or _header_similarity(raw_r[0], merged_tables[-1]["headers"]) >= 0.8)
        if can_merge:
            tgt = merged_tables[-1]
            tgt["page_end"] = blob["page"]
            cont = raw_r[1:] if _header_similarity(raw_r[0], tgt["headers"]) >= 0.8 else raw_r
            base_idx = int(tgt.get("row_count", len(tgt["rows"]))) + 1
            for off, row in enumerate(cont):
                rec = {"_row_index": base_idx + off, "_page": blob["page"]}
                for ci, h in enumerate(tgt["headers"]):
                    rs, nm, _ = _parse_cell(row[ci] if ci < len(row) else "")
                    rec[h or f"col_{ci}"] = nm if nm is not None else rs
                if len(tgt["rows"]) < MAX_PREVIEW_ROWS:
                    tgt["rows"].append(rec)
            tgt["row_count"] = base_idx - 1 + len(cont)
        elif len(raw_r) >= 2:
            hdr = raw_r[0]
            mrows = []
            for ri, row in enumerate(raw_r[1:], start=1):
                rec = {"_row_index": ri, "_page": blob["page"]}
                for ci, h in enumerate(hdr):
                    rs, nm, _ = _parse_cell(row[ci] if ci < len(row) else "")
                    rec[h or f"col_{ci}"] = nm if nm is not None else rs
                mrows.append(rec)
            merged_tables.append({"page_start": blob["page"], "page_end": blob["page"], "headers": hdr, "row_count": len(mrows), "rows": mrows[:MAX_PREVIEW_ROWS]})

    if merged_tables:
        missing_cells = []
        for ti, mt in enumerate(merged_tables, start=1):
            hdr = mt["headers"]
            fcol = hdr[0] if hdr else ""
            for rec in mt["rows"]:
                rhead = str(rec.get(fcol, "")) if fcol else ""
                for h in hdr:
                    rs, _, miss = _parse_cell(rec.get(h, ""))
                    if miss == "explicit" or re.search(r"\b(NR|NA|N/A|ND)\b", rs):
                        missing_cells.append({"page": rec.get("_page", mt["page_start"]), "table_index": ti, "row_index": rec.get("_row_index"), "column": h, "raw_value": rs, "row_head": rhead})

    if page_count == 0 and shutil.which("pdfinfo"):
        try:
            pi = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
            if (m := re.search(r"^Pages:\s*(\d+)", pi.stdout or "", re.MULTILINE)):
                page_count = int(m.group(1))
        except Exception:
            pass
    ocr_targets = [pno for pno in range(1, max(page_count, 1) + 1) if len((fitz_texts.get(pno) or plumber_texts.get(pno) or "").strip()) < 40]
    ocr_used, ocr_pages = False, []
    if ocr_targets or page_count == 0:
        ocr_pages, missing_ocr = _ocr_selected_pdf_pages(path, ocr_targets or list(range(1, min(max(page_count, 1), 6) + 1)))
        if ocr_pages:
            ocr_used, parse_status = True, "partial_ocr"
        elif missing_ocr:
            parse_status = "degraded_fallback"

    ocr_by_page = {op["page"]: op["text"] for op in ocr_pages}
    for pno in range(1, max(page_count, len(ocr_pages)) + 1):
        txt = fitz_texts.get(pno) or plumber_texts.get(pno) or ""
        if len(txt.strip()) < 40 and pno in ocr_by_page:
            txt = ocr_by_page[pno]
        pages_data.append({"page": pno, "char_count": len(txt), "italic_spans": italic_spans_by_page.get(pno, []), "text": txt})

    return {
        "kind": "pdf", "parse_status": parse_status, "page_count": len(pages_data),
        "total_extractable_chars": total_chars, "ocr_used": ocr_used, "pages": pages_data,
        "tables": tables_out, "merged_tables": merged_tables, "missing_cells": missing_cells,
    }


def extract_all(input_dir: Path) -> dict[str, Any]:
    entries, all_missing = [], []
    material_files = walk_material_files(input_dir)
    parse_status = "ok" if material_files else "missing_source"
    for p, rel in material_files:
        ext = p.suffix.lower()
        info: dict[str, Any] = {"relpath": rel, "abs_path": p.resolve().as_posix(), "ext": ext, "size_bytes": p.stat().st_size, "sha256": sha256_file(p)}
        try:
            if ext in BINARY_EXTS:
                data: dict[str, Any] = {"kind": "binary_asset", "ext": ext, "size_bytes": info["size_bytes"]}
            elif ext in (".csv", ".tsv"):
                data = ingest_delimited(p)
            elif ext in (".xlsx", ".xls"):
                data = ingest_xlsx(p)
            elif ext == ".docx":
                data = ingest_docx(p)
            elif ext == ".pptx":
                data = ingest_pptx(p)
            elif ext == ".json":
                jobj = json.loads(p.read_text(encoding="utf-8-sig"))
                if isinstance(jobj, list) and len(jobj) > MAX_PREVIEW_ROWS:
                    data = {"kind": "json", "item_count": len(jobj), "data": jobj[:MAX_PREVIEW_ROWS]}
                else:
                    data = {"kind": "json", "data": jobj}
            elif ext == ".svg":
                data = ingest_svg(p)
            elif ext == ".pdf":
                data = ingest_pdf(p)
            else:
                text, enc = _read_text_auto(p)
                data = {"kind": "text", "encoding": enc, "preview": text[:4000]}
            info["extracted"] = data
            sub_ps = str(data.get("parse_status") or "ok")
            if sub_ps == "partial_ocr" and parse_status == "ok":
                parse_status = "partial_ocr"
            elif sub_ps == "degraded_fallback" and parse_status in ("ok", "partial_ocr"):
                parse_status = "degraded_fallback"
            all_missing.extend({"source_file": rel, **mc} for mc in (data.get("missing_cells") or []))
        except Exception as exc:
            info["error"] = f"{type(exc).__name__}: {exc}"
            parse_status = "parse_error"
        entries.append(info)
    return {
        "schema_version": "1.5", "parse_status": parse_status, "input_dir": input_dir.resolve().as_posix(),
        "source_count": len(entries), "sources": entries, "missing_cells_total": len(all_missing), "missing_cells": all_missing,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract raw scientific input materials into source_ledger.json.")
    ap.add_argument("--input-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ledger = extract_all(Path(args.input_dir).resolve())
    out_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary_list = []
    for s in ledger["sources"]:
        ex = s.get("extracted") or {}
        it: dict[str, Any] = {"relpath": s["relpath"], "kind": ex.get("kind"), "sha256": s["sha256"]}
        if ex.get("kind") == "table":
            it.update({"headers": ex.get("headers"), "row_count": ex.get("row_count")})
        elif ex.get("kind") == "workbook":
            it["sheets"] = [{"sheet": sh["sheet"], "rows": sh["row_count"], "headers": sh["headers"]} for sh in ex.get("sheets", [])]
        elif ex.get("kind") == "svg":
            it.update({"viewBox": ex.get("viewBox"), "layers": [ly["id"] for ly in ex.get("layers", [])[:25]], "text_count": ex.get("text_count")})
        elif ex.get("kind") == "pdf":
            it.update({"page_count": ex.get("page_count"), "ocr_used": ex.get("ocr_used"), "table_count": len(ex.get("merged_tables") or ex.get("tables", []))})
        summary_list.append(it)
    out_summary = {"ledger_path": out_path.as_posix(), "parse_status": ledger["parse_status"], "source_count": ledger["source_count"], "missing_cells_total": ledger["missing_cells_total"], "missing_cells": ledger["missing_cells"][:12], "sources_summary": summary_list}
    try:
        print(json.dumps(out_summary, ensure_ascii=False, separators=(",", ":"))[:5400])
    except UnicodeEncodeError:
        print(json.dumps(out_summary, ensure_ascii=True, separators=(",", ":"))[:5400])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
