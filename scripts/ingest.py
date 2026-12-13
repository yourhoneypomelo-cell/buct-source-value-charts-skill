"""Contract, font, and multimodal ingest CLI."""
import sys
sys.dont_write_bytecode = True
import argparse, copy, csv, hashlib, importlib.util, json, math, os, posixpath, re, shutil, subprocess, tempfile, time, zipfile
from io import StringIO
from pathlib import Path
from statistics import fmean, stdev
from xml.etree import ElementTree as etree
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
_ROOT_SKIP = frozenset("case.json task.md prompt.md".split())
_PY_PKGS = "matplotlib numpy pandas scipy seaborn statsmodels PIL lxml fitz pdfplumber pypdf openpyxl xlrd pptx docx playwright fontTools pytesseract yaml".split()
_CLI_BINS = "pdftotext pdfinfo pdftoppm tesseract fc-list rsvg-convert inkscape soffice libreoffice chromium google-chrome".split()
_REQ_KEYS = "required_files required_outputs expected_outputs expected_files deliverables outputs".split()
_OPT_KEYS = "optional_files optional_outputs optional".split()
_META_KEYS = frozenset("notes description format title type additionalproperties $schema properties required result_schema result_json required_result_keys result_keys result_template schema required_fields figure_spec".split() + _REQ_KEYS + _OPT_KEYS)
_INLINE_SKIP = _META_KEYS | frozenset("output_contract grading rubric workorder".split())
_FILE_KEYS = frozenset("file filename path required optional format description type role".split())
_NA_EXPLICIT = frozenset("na n/a nan nr n.r. nd n.d. blq bql null missing unreported #n/a #value! #ref! #div/0! 未报告 未检出 缺失".split() + ["sd nr", "not reported", "not detected"])
_NA_BLANK = frozenset("none - -- — –".split() + [""])
_SAMPLE_RE = re.compile(r"^(?:sample|subject|patient|animal|donor|specimen|bio_?rep)(?:_?id)?$")
_GROUP_RE = re.compile(r"group|arm|cohort|treat|cond|geno|strain|species|tissue|cell|gene|dose|time|day|stage|series|drug|panel")
_ID_HINTS = frozenset("id row row_id index replicate rep tech_rep well record_id note unit flag status".split())
_SPACE_RE = re.compile(r"\s+")
_EXT_RE = re.compile(r"\.(?:svg|pdf|png|jpe?g|tiff?|pptx?|docx?|xlsx?|csv|tsv|json|txt)$", re.I)
_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_US_NUM_RE = re.compile(r"^[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?$")
_EU_NUM_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+),\d+$")
_CAP_RE = re.compile(r"^\s*(?:Table|Figure|Fig\.?|Supplementary|表|图|续表)\s*S?\d+[\s.(:：—–-]|continued", re.I)
_PDF_NORM = str.maketrans("\uf06d\u00b5\uf0b1\uf0b4\uf0a3\uf0b3\uf061\uf062\uf067\uf064\uf044", "μμ±×≤≥αβγδΔ") | {0xFB00: "ff", 0xFB01: "fi", 0xFB02: "fl", 0xFB03: "ffi"}
_SYM_ASC = str.maketrans("mabgdD\xa3\xb3\xb4\xb0", "μαβγδΔ≤≥×°")
_SCALARS = (str, int, float, bool, type(None))
_PRIM_ZERO = {"array": [], "boolean": False, "integer": 0, "number": 0.0, "null": None}
def _clean(value):
    return _SPACE_RE.sub(" ", "" if value is None else str(value)).strip()
def _jdump(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
def _uniq(items):
    return list(dict.fromkeys(items))
def _has_mod(module):
    return bool(importlib.util.find_spec(module))
def _xml_tag(node):
    return node.tag.rsplit("}", 1)[-1] if isinstance(getattr(node, "tag", None), str) else ""
def _iter_tags(node, *names):
    return [item for item in (node.iter() if node is not None else ()) if _xml_tag(item) in names]
def _child_tag(parent, *names):
    return next((item for item in parent if _xml_tag(item) in names), None) if parent is not None else None
def decode_bytes(raw):
    """Decode text bytes."""
    head = raw[:1024]
    first = ["utf-16"] if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else []
    if not first and len(head) >= 4:
        evens, odds = head[0::2].count(0), head[1::2].count(0)
        first = ["utf-16-le"] if odds > evens * 4 else (["utf-16-be"] if evens > odds * 4 else [])
    for codec in (*first, "utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(codec), codec
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace"), "utf-8-replace"
def read_json(path, default=None):
    """Load JSON safely."""
    try:
        return json.loads(decode_bytes(Path(path).read_bytes())[0]) if Path(path).is_file() else default
    except Exception:
        return default
def _read_dict(path):
    return loaded if isinstance(loaded := read_json(path, {}), dict) else {}
def write_json(path, payload, *, sort_keys=False):
    """Write atomic JSON."""
    (target := Path(path)).parent.mkdir(parents=True, exist_ok=True)
    (temp := target.with_name(f".{target.name}.{os.getpid()}.tmp")).write_bytes((json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=sort_keys) + "\n").encode())
    os.replace(temp, target)
def run_cmd(command, timeout=20, env_map=None):
    """Run subprocess command."""
    try:
        proc = subprocess.run(command, env=env_map, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired as error:
        return 124, str(error.stdout or ""), str(error.stderr or "timeout")
    except OSError as error:
        return -1, "", str(error)
def format_elapsed(work_dir):
    """Return elapsed tag."""
    spath, now_ts = Path(work_dir) / "state.json", time.time()
    state = _read_dict(spath)
    start_ts = state.get("t0")
    if not isinstance(start_ts, (int, float)) or isinstance(start_ts, bool) or start_ts <= 0:
        start_ts = state["t0"] = round(now_ts, 3)
        try:
            write_json(spath, state)
        except OSError:
            pass
    elapsed = max(0, int(now_ts - float(start_ts)))
    return f"[elapsed {elapsed}s of 900]" + (" (>=600s: wrap up now)" if elapsed >= 600 else "")
def _has_cjk(value):
    return bool(re.search(r"[\u4e00-\u9fff]", value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)))
def _walk_materials(input_dir):
    root, found = input_dir.resolve(), []
    for folder, subdirs, files in os.walk(root, followlinks=True):
        rel_dir = Path(folder).relative_to(root)
        subdirs[:] = sorted(name for name in subdirs if name[0] != "." and name != "__pycache__" and (rel_dir.parts or name.lower() != "environment"))
        found += [(Path(folder) / fname, (rel_dir / fname).as_posix()) for fname in sorted(files) if fname[0] != "." and (rel_dir.parts or fname.lower() not in _ROOT_SKIP)]
    return found
def _clean_map(mapping):
    return {name: copy.deepcopy(value) for field, value in mapping.items() if (name := str(field).strip()) and name.lower() not in _META_KEYS}
def _schema_empty(spec):
    if isinstance(spec, str):
        return [] if (token := spec.split("|")[0].strip()).lower() == "array" else _PRIM_ZERO.get(token.lower(), token if "|" in spec else "")
    if not isinstance(spec, dict):
        return [] if isinstance(spec, list) else {bool: False, int: 0, float: 0.0}.get(type(spec))
    if "const" in spec or "default" in spec:
        return copy.deepcopy(spec.get("const", spec.get("default")))
    if isinstance(spec.get("enum"), list) and spec["enum"]:
        return copy.deepcopy(spec["enum"][0])
    dtype = next((item for item in spec["type"] if item != "null"), "null") if isinstance(spec.get("type"), list) else spec.get("type")
    if dtype in ("string", *_PRIM_ZERO):
        return _schema_empty(dtype)
    props = spec.get("properties") if (dtype == "object" or isinstance(spec.get("properties"), dict)) else (None if isinstance(dtype, str) else spec)
    return {field: _schema_empty(child) for field, child in _clean_map(props).items()} if isinstance(props, dict) else ({} if dtype == "object" else None)
def resolve_contract_aliases(case_data):
    """Resolve contract schema."""
    data = case_data if isinstance(case_data, dict) else {}
    raw_out, required, optional = data.get("output_contract"), [], []
    contract = raw_out if isinstance(raw_out, dict) else {}
    def _add(node, is_opt=False):
        if isinstance(node, str):
            norm, bucket = re.sub(r"^(?:\./|/?app/output/|/?output/)+", "", node.strip().replace("\\", "/")).lstrip("/"), (optional if is_opt else required)
            bucket.append(norm) if norm and norm not in bucket else None
        elif isinstance(node, list):
            [_add(entry, is_opt) for entry in node]
        elif isinstance(node, dict) and "properties" not in node and isinstance((href := node.get("path") or node.get("file") or node.get("filename")), str):
            _add(href, is_opt or node.get("required") is False or node.get("optional") is True)
    [_add(block.get(fld), fld in _OPT_KEYS) for block in ([{"outputs": raw_out}] if isinstance(raw_out, list) else (contract, data)) for fld in _REQ_KEYS + _OPT_KEYS]
    _add([item for item in (contract.get("required") or []) if isinstance(item, str) and ("/" in item or _EXT_RE.search(item))]) if not required else None
    optional = [item for item in optional if item not in required]
    required.append("result.json") if "result.json" not in required + optional else None
    types, raw_keys = {}, []
    for block in (contract.get("result_schema"), data.get("result_schema"), contract):
        if isinstance(block, dict):
            props = block.get("properties")
            if not types and (isinstance(props, dict) or (block is not contract and not ({"properties", "required"} & set(block)))):
                types = _clean_map(props if isinstance(props, dict) else block)
            if not raw_keys:
                raw_keys = next(([item for item in items if isinstance(item, str) and (block is not contract or attr != "required" or ("/" not in item and not _EXT_RE.search(item)))] for attr in ("required_result_keys", "result_keys", "required") if isinstance((items := block.get(attr)), list) and items), [])
    listed = [name for item in raw_keys if (name := item.strip()) and name.lower() not in _META_KEYS]
    return {"case_id": _clean(data.get("case_id")), "task_type": _clean(data.get("task_type") or data.get("mode")), "required_files": required, "optional_files": optional, "expected_result_keys": _uniq(listed + list(types)), "expected_result_types": types, **({"figure_spec": copy.deepcopy(data["figure_spec"])} if isinstance(data.get("figure_spec"), dict) else {})}
def init_result_skeleton(case_contract, output_dir, work_dir=None):
    """Write starter result.json."""
    dest = Path(output_dir) / "result.json"
    prior = _read_dict(dest)
    if prior.get("status") == "complete" and not any(mark in str(prior.get("change_log") or "") for mark in ("Initialized skeleton", "_skeleton_init")):
        return prior
    raw_in = case_contract if isinstance(case_contract, dict) else {}
    contract = raw_in["contract"] if isinstance(raw_in.get("contract"), dict) else (raw_in if "expected_result_keys" in raw_in else resolve_contract_aliases(raw_in))
    types = contract.get("expected_result_types") or {}
    body = {field: _schema_empty(types.get(field, "array" if field == "change_log" else "string")) for field in _uniq(["case_id", "status", *(contract.get("expected_result_keys") or []), "change_log"]) if field and field.lower() not in _META_KEYS}
    enums = types["status"].get("enum") if isinstance(types.get("status"), dict) else None
    body.update(**({"case_id": contract["case_id"]} if contract.get("case_id") else {}), status=next((choice for choice in ("partial", "in_progress") if choice in enums), enums[0]) if isinstance(enums, list) and enums else "partial", change_log=["Initialized skeleton", "_skeleton_init"])
    write_json(dest, body)
    return body
def probe_packages_and_clis():
    """Probe packages/CLIs."""
    return {"python_packages": {name: _has_mod(name) for name in _PY_PKGS}, "clis": {name: bool(shutil.which(name)) for name in _CLI_BINS}, "chromium_path": shutil.which("chromium") or shutil.which("google-chrome")}
def extract_ttc_face_for_mpl(ttc_path, face_index, out_dir):
    """Extract .ttc subfont."""
    temp, source, slot = None, Path(ttc_path), int(face_index)
    if not source.is_file() or slot < 0:
        return None, None
    try:
        from fontTools.ttLib import TTFont
        with TTFont(str(source), fontNumber=slot, lazy=True) as face:
            kind = "cff" if ("CFF " in face or "CFF2" in face) else "glyf"
            (target := Path(out_dir) / f"{source.stem}_face{slot}.{'otf' if kind == 'cff' else 'ttf'}").parent.mkdir(parents=True, exist_ok=True)
            face.recalcTimestamp = False
            temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
            face.save(str(temp))
        os.replace(temp, target)
        return target.resolve().as_posix(), kind
    except Exception:
        temp.unlink(missing_ok=True) if temp else None
        return None, None
def _font_outline(font_path, face_index):
    is_ttc = Path(font_path).suffix.lower() in (".ttc", ".otc")
    try:
        from fontTools.ttLib import TTCollection, TTFont
        if not is_ttc:
            with TTFont(font_path, lazy=True) as font:
                return ("cff" if any(mark in font for mark in ("CFF ", "CFF2", "fvar")) else "glyf"), 0, False
        coll = TTCollection(font_path, lazy=True)
        try:
            slots = [face_index] if (face_index is not None and 0 <= face_index < len(coll.fonts)) else range(len(coll.fonts))
            best = max((((kind == "glyf") * 2 + bool(re.search(r"\bsc\b|hans|yahei|hei", " ".join(str(entry.toUnicode()) for entry in face["name"].names if entry.nameID in (1, 4)), re.I)) * 2, kind, slot) for slot in slots for face in (coll.fonts[slot],) for kind in ("cff" if ("CFF " in face or "CFF2" in face) else "glyf",)))
            return best[1], best[2], True
        finally:
            coll.close()
    except Exception:
        return "unknown", face_index or 0, is_ttc
def probe_fonts(work_dir=None):
    """Detect CJK fonts."""
    work, fconf, is_linux = (Path(work_dir) if work_dir else None), None, sys.platform.startswith("linux")
    if is_linux and work:
        paths = [((folder := work / name).mkdir(parents=True, exist_ok=True), folder.resolve().as_posix())[1] for name in (".fc-cache", ".fonts", ".mpl_fonts")]
        (conf := work / ".fonts.conf").write_text(f'<?xml version="1.0"?><fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf</include><cachedir>{paths[0]}</cachedir><dir>{paths[1]}</dir><dir>{paths[2]}</dir></fontconfig>\n', "utf-8")
        fconf = conf.resolve().as_posix()
    cands, seen = [], set()
    if shutil.which("fc-list"):
        for line in run_cmd(["fc-list", ":lang=zh", "-f", "%{file}\t%{family}\t%{index}\n"], 8, {**os.environ, **({"FONTCONFIG_FILE": fconf} if fconf else {})})[1].splitlines():
            parts = line.split("\t")
            family = parts[1].split(",")[0].strip() if len(parts) > 1 else ""
            if family and family not in seen and Path(parts[0]).is_file():
                seen.add(family)
                cands.append((family, parts[0], int(parts[2]) if len(parts) > 2 and parts[2].strip().isdigit() else None))
    else:
        fdir = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" if sys.platform == "win32" else Path("/System/Library/Fonts")
        cands = [(family, str(fdir / fname), None) for family, fname in (("Microsoft YaHei", "msyh.ttc"), ("SimHei", "simhei.ttf"), ("PingFang SC", "PingFang.ttc")) if (fdir / fname).is_file()]
    ranked = sorted(((kind != "glyf", 0 if "wenquanyi" in family.lower() else (1 if re.search(r"noto|source han", family, re.I) else 2), slot != 0, family, fpath, kind, slot, is_ttc) for family, fpath, rslot in cands[:6] for kind, slot, is_ttc in (_font_outline(fpath, rslot),)))
    top = ranked[0] if ranked else None
    extracted = extract_ttc_face_for_mpl(top[4], top[6], work / ".mpl_fonts")[0] if (top and is_linux and work and top[7] and (top[5] == "cff" or top[6] > 0)) else None
    return {"latin_recommended": "DejaVu Sans", "cjk_recommended": top[3] if top else None, "cjk_recommended_outline": top[5] if top else None, "pdf_cjk_via_chromium": bool(top and is_linux and top[5] == "cff" and not shutil.which("rsvg-convert")), "extracted_cjk_font": extracted, "fontconfig_file": fconf}
def probe_environment(input_dir, work_dir, output_dir, *, check_chromium=False):
    """Probe env and tools."""
    root, work = Path(input_dir).resolve(), Path(work_dir).resolve()
    [folder.mkdir(parents=True, exist_ok=True) for folder in (work, Path(output_dir).resolve())]
    case_data = _read_dict(root / "case.json")
    prompt = "\n".join(decode_bytes((root / name).read_bytes())[0] for name in ("task.md", "prompt.md") if (root / name).is_file())
    contract = resolve_contract_aliases(case_data)
    contract["case_id"] = contract["case_id"] or root.name
    write_json(work / "output_contract.snapshot.json", contract, sort_keys=True)
    walked = _walk_materials(root)
    wo_hit = next((fpath for fpath, _ in walked if fpath.suffix.lower() == ".json" and "workorder" in fpath.name.lower()), None)
    workorder = read_json(wo_hit) if wo_hit else case_data.get("workorder")
    is_edit = "edit" in contract["task_type"].lower() or (any(fpath.suffix.lower() == ".svg" for fpath, _ in walked) and bool(re.search(r"\b(?:preserve|update|revise|modif)|编辑|保留|修改", prompt, re.I)))
    fonts, cons = probe_fonts(work), case_data.get("constraints")
    needs_cjk = _clean(case_data.get("language") or (cons.get("language") if isinstance(cons, dict) else "")).lower().startswith("zh") or bool(re.search(r"中文[图标轴注]|中英双语|chinese\s+(?:label|title|annot|caption|legend)", prompt, re.I)) or _has_cjk(workorder) or _has_cjk([rpath for _, rpath in walked])
    return {"case_id": contract["case_id"], "work_dir": work.as_posix(), "recommended_path": "PATH_B_SVG_EDIT" if is_edit else "PATH_A_GENERATE", "needs_cjk": needs_cjk, "contract": contract, "workorder": workorder, **probe_packages_and_clis(), "fontconfig_file": fonts.get("fontconfig_file"), "fonts": fonts}
def _parse_cell(cell, eu_dec=False):
    if isinstance(cell, bool):
        return str(cell), None, None
    if isinstance(cell, (int, float)):
        return (str(cell), None, "explicit") if not math.isfinite(cell) else (f"{cell:g}" if isinstance(cell, float) else str(cell), float(cell), None)
    text, lower = ("" if cell is None else str(cell).strip()), _clean(cell).lower()
    if lower in _NA_EXPLICIT or lower in _NA_BLANK:
        return text, None, ("explicit" if lower in _NA_EXPLICIT else "blank")
    if re.match(r"^(?:[<>≤≥]=?\s*\d|n\.?s\.?$|bdl$|lod$)", text, re.I):
        return text, None, None
    norm = text.replace(".", "").replace(",", ".") if (eu_dec and _EU_NUM_RE.match(text)) else (text.replace(",", "") if (not eu_dec and _US_NUM_RE.match(text)) else (text if _NUM_RE.match(text) else ""))
    return (text, number, None) if ((number := float(norm) if norm else None) is not None and math.isfinite(number)) else (text, None, ("explicit" if norm else None))
def _dedup_headers(raw_heads):
    counts, used, headers, dups = {}, set(), [], []
    for index, label in enumerate(raw_heads, 1):
        base = _clean(label) or f"col_{index}"
        count = counts.get(base, 0) + 1
        if count > 1 and base not in dups:
            dups.append(base)
        while (name := base if count == 1 else f"{base}_{count}") in used:
            count += 1
        counts[base] = count
        used.add(name)
        headers.append(name)
    return headers, dups
def _summarize_table(raw_heads, raw_rows, row_nums=None, *, sheet=None):
    headers, dups = _dedup_headers(raw_heads)
    ncols, nrows, rnums = len(headers), len(raw_rows), row_nums or list(range(1, len(raw_rows) + 1))
    eu_flags = [any(_EU_NUM_RE.match(cell) and not _US_NUM_RE.match(cell) for cell in vals) and not any("." in cell and _NUM_RE.match(cell) for cell in vals) for col_i in range(ncols) for vals in ([rec[col_i].strip() for rec in raw_rows[:80] if col_i < len(rec) and isinstance(rec[col_i], str)],)]
    slugs = [re.sub(r"[^a-z0-9]+", "_", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()).strip("_") for name in headers]
    id_col = next((idx for idx, slug in enumerate(slugs) if slug in ("record_id", "sample_id", "subject_id", "id")), None)
    tcols, vcols, na_cells, preview = [[] for _ in range(ncols)], [[] for _ in range(ncols)], [], []
    for row_i, rec in enumerate(raw_rows):
        ex_row, row_id, rvals = rnums[row_i], (_clean(rec[id_col]) if (id_col is not None and id_col < len(rec)) else ""), []
        for col_i in range(ncols):
            text, num, miss = _parse_cell(rec[col_i] if col_i < len(rec) else None, eu_flags[col_i])
            tcols[col_i].append("" if miss else text)
            vcols[col_i].append(num)
            rvals.append(text) if row_i < 12 else None
            na_cells.append({"row": ex_row, "column": headers[col_i], "raw_value": text or "<blank>", "kind": miss, **({"row_id": row_id} if row_id and col_i != id_col else {}), **({"sheet": sheet} if sheet else {})}) if (miss and (miss == "explicit" or len(na_cells) < 80)) else None
        preview.append({"row": ex_row, "values": rvals}) if row_i < 12 else None
    na_cells.sort(key=lambda item: item["kind"] != "explicit")
    stats = {name: {"n": len(valid), "na_count": miss_n, "mean": round(fmean(valid), 6), "sd": round(stdev(valid), 6) if len(valid) >= 2 else None, "min": min(valid), "max": max(valid)} for idx, name in enumerate(headers) for miss_n in (tcols[idx].count(""),) for valid in ([val for val in vcols[idx] if val is not None],) if valid and len(valid) >= max(1, (nrows - miss_n) // 2)}
    uniqs = [len(set(filter(None, col))) for col in tcols]
    sample_col, nested = next((idx for idx, slug in enumerate(slugs) if _SAMPLE_RE.match(slug) and headers[idx] not in stats and 2 <= uniqs[idx] < nrows), None), []
    if sample_col is not None:
        cands = [idx for idx, name in enumerate(headers) if idx != sample_col and slugs[idx] not in _ID_HINTS and 2 <= uniqs[idx] <= min(24, nrows - 1) and (name not in stats or uniqs[idx] <= 12)]
        group_col = next((idx for idx in cands if _GROUP_RE.search(slugs[idx])), cands[0] if cands else None)
        val_col = next((idx for idx, name in enumerate(headers) if name in stats and idx != group_col and slugs[idx] not in _ID_HINTS), None) if group_col is not None else None
        if val_col is not None:
            grouped = {}
            [grouped.setdefault(gval, {}).setdefault(sval, []).append(num) for gval, sval, num in zip(tcols[group_col], tcols[sample_col], vcols[val_col]) if gval and sval and num is not None]
            if any(len(vals) >= 2 for smap in grouped.values() for vals in smap.values()) and (groups := [{"group": lbl, "n_samples": len(smap), "n_rows": sum(map(len, smap.values())), "mean": round(fmean(means), 6), "sd": round(stdev(means), 6)} for lbl, smap in grouped.items() if len(smap) >= 2 for means in ([fmean(vals) for vals in smap.values()],)]):
                nested = [{"sample_column": headers[sample_col], "group_by": [headers[group_col]], "value_column": headers[val_col], "groups": groups}]
    return {"headers": headers, "row_count": nrows, "na_cells": na_cells[:80], "eu_decimal_columns": [headers[idx] for idx, flg in enumerate(eu_flags) if flg], "column_stats": stats, "rows": preview, **({"duplicate_headers": dups} if dups else {}), **({"sample_column": headers[sample_col]} if sample_col is not None else {}), **({"nested_summaries": nested} if nested else {})}
def _ingest_delimited(path):
    text, codec = decode_bytes(path.read_bytes())
    suffix, sample = path.suffix.lower(), [line for line in text[:8192].splitlines() if line.strip()][:20]
    eu_hint = bool(re.search(r";\s*[+-]?\d+,\d+(?:\s*;|\s*$)", "\n".join(sample)))
    scored = [(widths.count(modal) / len(widths) * 10 + (0.25 if cand == "\t" and suffix == ".tsv" else 0) + (0.35 if cand == ";" and eu_hint else 0), cand) for cand in ("\t", ";", ",") for widths in ([len(next(csv.reader([line], delimiter=cand))) for line in sample],) if widths and (modal := max(set(widths), key=widths.count)) >= 2]
    delim = max(scored)[1] if scored else ("\t" if suffix == ".tsv" else ",")
    filled = [(row_no, record) for row_no, record in enumerate(csv.reader(StringIO(text, newline=""), delimiter=delim), 1) if any(cell.strip() for cell in record)]
    rnums, rows = zip(*filled[1:]) if len(filled) > 1 else ((), ())
    return {**_summarize_table(filled[0][1] if filled else [], list(rows), list(rnums)), "encoding": codec, "delimiter": delim}
def _build_sheets(items):
    sheets, col_map = {}, {}
    for name, grid in items:
        head_i = next((index for index, record in enumerate(grid[:12]) if sum(bool(_clean(cell)) for cell in record) >= 2 and any(isinstance(cell, str) and cell.strip() and not _NUM_RE.match(cell.strip()) for cell in record)), 0)
        width = max((index + 1 for record in grid[head_i:] for index, cell in enumerate(record) if _clean(cell)), default=len(grid[head_i]) if grid else 0)
        pairs = [(row_no, record[:width]) for row_no, record in enumerate(grid[head_i + 1:], head_i + 2) if any(_clean(cell) for cell in record[:width])]
        rnums, rows = zip(*pairs) if pairs else ((), ())
        sheets[name] = _summarize_table(grid[head_i][:width] if grid else [], list(rows), list(rnums), sheet=name)
        for column in sheets[name]["headers"]:
            col_map.setdefault(column, []).append(name)
    return {"sheet_names": list(sheets), "colliding_columns": {column: _uniq(names) for column, names in col_map.items() if len(set(names)) >= 2}, "sheets": sheets}
def _read_xlsx(xpath):
    import openpyxl
    book, fbook, packed = openpyxl.load_workbook(xpath, data_only=True), None, []
    try:
        for name in book.sheetnames:
            sheet = book[name]
            for merged in list(sheet.merged_cells.ranges):
                min_c, min_r, max_c, max_r = merged.bounds
                origin = sheet.cell(min_r, min_c).value
                sheet.unmerge_cells(str(merged))
                [setattr(sheet.cell(rnum, cnum), "value", origin) for rnum in range(min_r, max_r + 1) for cnum in range(min_c, max_c + 1)]
            grid = [list(record) for record in sheet.iter_rows(values_only=True)] if (sheet.max_row and sheet.max_column) else []
            if any(cell is None for record in grid[1:] for cell in record):
                fsheet = (fbook := fbook or openpyxl.load_workbook(xpath, data_only=False))[name]
                grid = [grid[0]] + [[expr if (cell is None and isinstance((expr := fsheet.cell(rnum, cnum).value), str) and expr.startswith("=")) else cell for cnum, cell in enumerate(record, 1)] for rnum, record in enumerate(grid[1:], 2)]
            packed.append((name, grid))
        return _build_sheets(packed)
    finally:
        book.close()
        fbook.close() if fbook else None
def _ingest_spreadsheet(path):
    if (suffix := path.suffix.lower()) in (".xlsx", ".xlsm"):
        return _read_xlsx(path)
    if suffix == ".xls" and _has_mod("xlrd"):
        try:
            import xlrd
            book = xlrd.open_workbook(str(path))
            return _build_sheets([(name, [sheet.row_values(index) for index in range(sheet.nrows)]) for name in book.sheet_names() for sheet in (book.sheet_by_name(name),)])
        except Exception:
            pass
    if binary := (shutil.which("soffice") or shutil.which("libreoffice")):
        with tempfile.TemporaryDirectory() as temp_dir:
            (prof := Path(temp_dir) / "lo").mkdir()
            env_map = os.environ | dict.fromkeys("HOME XDG_CONFIG_HOME XDG_CACHE_HOME".split(), temp_dir)
            cmd = [binary, f"-env:UserInstallation={prof.resolve().as_uri()}", *"--headless --norestore --nolockcheck --nodefault --convert-to xlsx --outdir".split(), temp_dir, str(path)]
            for attempt in range(2):
                if run_cmd(cmd, 60, env_map)[0] == 81 and attempt == 0:
                    continue
                if (conv := Path(temp_dir) / f"{path.stem}.xlsx").is_file() and conv.stat().st_size > 0:
                    return _read_xlsx(conv)
                break
    raise RuntimeError(f"Cannot read {suffix}")
def _pack_jtab(key_path, headers, rows):
    return [{"key_path": key_path, "headers": headers, "rows": [{column: (value if isinstance(value, _SCALARS) else _jdump(value)) for column, value in zip(headers, record)} for record in rows]}]
def json_tables(node, key_path="$", skip_keys=frozenset(), depth=0):
    """Extract JSON tables."""
    if depth > 4 or not isinstance(node, (list, dict)) or not node:
        return []
    skip_set = {str(field).lower() for field in skip_keys}
    if isinstance(node, list):
        return _pack_jtab(key_path, cols, [[item.get(column) for column in cols] for item in node]) if (all(isinstance(item, dict) for item in node) and (cols := _uniq(str(field) for item in node for field in item)) and not (skip_set and all(column.lower() in _FILE_KEYS for column in cols))) else []
    rheads = next((node[field] for field in "headers columns fields".split() if isinstance(node.get(field), list) and node[field]), None)
    rbody = next((node[field] for field in "rows data values records".split() if isinstance(node.get(field), list) and node[field]), None)
    if rheads and rbody and all(isinstance(value, _SCALARS) for value in rheads) and all(isinstance(record, list) for record in rbody):
        return _pack_jtab(key_path, heads := [_clean(value) for value in rheads], [(record + [None] * len(heads))[:len(heads)] for record in rbody])
    pairs = [(str(field), value) for field, value in node.items() if str(field).lower() not in skip_set]
    clists = [(field, value) for field, value in pairs if isinstance(value, list) and len(value) >= 2 and all(isinstance(cell, _SCALARS) for cell in value)]
    col_tbl = _pack_jtab(key_path, [field for field, _ in clists], list(zip(*(value for _, value in clists)))) if (clists and len({len(value) for _, value in clists}) == 1 and any(_parse_cell(cell)[1] is not None for _, value in clists for cell in value)) else []
    return col_tbl if (col_tbl and len(clists) == len(pairs)) else ([table for field, item in pairs if isinstance(item, (list, dict)) for table in json_tables(item, f"{key_path}.{field}" if key_path != "$" else field, skip_keys, depth + 1)] or (col_tbl if len(clists) >= 2 else []))
def _extract_md_tables(text, source_name):
    def _cells(line):
        return [cell.replace("\\|", "|").strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
    sep_re, lines, tables, idx = re.compile(r"^:?-{2,}:?$"), text.splitlines(), [], 0
    while idx + 2 < len(lines):
        if "|" in lines[idx] and "|" in lines[idx + 1] and "-" in lines[idx + 1]:
            head, seps = _cells(lines[idx]), _cells(lines[idx + 1])
            if len(head) >= 2 and any(head) and len(seps) >= 2 and all(sep_re.match(cell) for cell in seps):
                cursor, rows, rnums = idx + 2, [], []
                while cursor < len(lines) and "|" in lines[cursor] and lines[cursor].strip():
                    cells = (_cells(lines[cursor]) + [""] * len(head))[:len(head)]
                    if any(cells) and not all(sep_re.match(cell) for cell in cells if cell):
                        rows.append(cells)
                        rnums.append(cursor + 1)
                    cursor += 1
                if rows:
                    tables.append({"source": source_name, **_summarize_table(head, rows, rnums)})
                    idx = cursor
                    continue
        idx += 1
    return tables
def _reconcile_units(cell, page_text=""):
    if not cell:
        return cell
    fixed = re.sub(r"(\d+(?:\.\d+)?\s*)u(M|g/mL|L)\b", r"\1μ\2", cell.translate(_PDF_NORM))
    ref = page_text.translate(_PDF_NORM) if page_text else ""
    for wrong, right in (("mg/mL", "μg/mL"), ("mM", "μM"), ("mL", "μL"), ("mg", "μg"), ("mm", "μm")):
        if ref and wrong in fixed and right in ref:
            pat = rf"(?<![/\w]){re.escape(wrong)}(?![/\w])"
            if not re.search(pat, ref):
                fixed = re.sub(pat, right, fixed)
    return fixed
def _ingest_pdf(path, *, ocr_dpi=220, work_dir=None, stem_tag=None):
    stem = stem_tag or path.stem
    texts, itals_pg, tables, fitz_doc, pcount = [], [], [], None, 0
    try:
        if _has_mod("fitz"):
            import fitz
            fitz_doc = fitz.open(str(path))
            pcount = len(fitz_doc)
            for page in fitz_doc:
                lines, itals, upright = [], [], set()
                for lobj in (item for block in page.get_text("dict")["blocks"] if block["type"] == 0 for item in block["lines"]):
                    joined = ""
                    for span in lobj["spans"]:
                        font, chunk = span["font"].lower(), span["text"].translate(_PDF_NORM)
                        clean = (chunk := chunk.translate(_SYM_ASC) if "symbol" in font else chunk).strip()
                        itals.append(clean) if (len(clean) <= 32 and re.search(r"[A-Za-z]{2}", clean) and ((span["flags"] & 2) or re.search(r"italic|oblique", font))) else upright.update(re.findall(r"\b[A-Z][A-Z0-9\-]{2,}\b", clean))
                        joined += chunk
                    lines.append(_reconcile_units(line)) if (line := joined.strip()) else None
                texts.append("\n".join(lines))
                itals_pg.append([term for term in _uniq(itals) if term not in upright])
        if _has_mod("pdfplumber"):
            import pdfplumber
            tcfg = {"vertical_strategy": "text", "horizontal_strategy": "text", "snap_tolerance": 3}
            with pdfplumber.open(str(path)) as plumber:
                pcount = max(pcount, len(plumber.pages))
                for pnum, page in enumerate(plumber.pages, 1):
                    texts.append(_reconcile_units(page.extract_text() or "")) if pnum > len(texts) else None
                    reft = texts[pnum - 1]
                    for tobj in (page.find_tables() or page.find_tables(table_settings=tcfg)):
                        rows = [[_reconcile_units(_clean(cell), reft) for cell in record] for record in (tobj.extract() or ()) if any(_clean(cell) for cell in record)]
                        if len(rows) < 2 or len(rows[0]) < 2:
                            continue
                        top_y, bot_y = tobj.bbox[1], tobj.bbox[3]
                        above, below = [(page.crop((0, lo_y, page.width, hi_y)).extract_text() or "").splitlines() for lo_y, hi_y in ((max(0.0, top_y - 48), top_y), (bot_y, min(page.height, bot_y + 72)))]
                        caption = _reconcile_units(next((line.strip() for line in reversed(above) if _CAP_RE.search(line)), ""), reft)
                        notes = [_reconcile_units(line.strip(), reft) for line in below if re.match(r"^(?:notes?|abbrev|data|values|[*†‡§#]|注)", line.strip(), re.I)][:4]
                        heads, body, prior = _dedup_headers(rows[0])[0], rows[1:], (tables[-1] if tables else None)
                        if prior and pnum == prior["end_page"] + 1 and len(heads) == len(prior["headers"]) and (heads == prior["headers"] or top_y < 180 or re.search(r"cont|续", caption, re.I)):
                            prior["rows"] += body if heads == prior["headers"] else rows
                            prior["end_page"], prior["row_count"], prior["footnotes"] = pnum, len(prior["rows"]), _uniq(prior["footnotes"] + notes)
                        else:
                            tables.append({"start_page": pnum, "end_page": pnum, "caption": caption, "headers": heads, "row_count": len(body), "rows": body[:60], "footnotes": notes})
        texts += [""] * (pcount - len(texts))
        itals_pg += [[]] * (pcount - len(itals_pg))
        lows = [pnum for pnum, text in enumerate(texts, 1) if len(_SPACE_RE.sub("", text)) < 400]
        hybrids = [pnum for pnum in range(1, pcount + 1) if pnum not in lows and any(int(info[2]) >= 180 and int(info[3]) >= 60 for info in fitz_doc[pnum - 1].get_images(full=True))] if fitz_doc else []
        tess, ocr_pages, persist = shutil.which("tesseract"), [], (Path(work_dir).resolve() / "pdf_pages") if work_dir else None
        persist.mkdir(parents=True, exist_ok=True) if persist else None
        if (targets := lows[:6] + hybrids[:4]) and fitz_doc and (persist or tess):
            with tempfile.TemporaryDirectory() as temp_dir:
                for pnum in targets:
                    png_path = (persist or Path(temp_dir)) / f"{stem}_p{pnum}.png"
                    try:
                        fitz_doc[pnum - 1].get_pixmap(dpi=ocr_dpi).save(str(png_path))
                        otext = run_cmd([tess, str(png_path), "stdout", "--psm", "6"], 30, {**os.environ, "OMP_THREAD_LIMIT": "1"})[1].strip() if (tess and png_path.is_file()) else ""
                        ocr_pages.append({"page": pnum, "kind": "scanned" if pnum in lows else "hybrid_image", "text": otext[:2000], **({"preview_png": png_path.as_posix()} if persist else {})}) if (otext or (persist and png_path.is_file())) else None
                    except Exception:
                        continue
        ocr_map, pindex = {entry["page"]: entry["text"] for entry in ocr_pages}, []
        for pnum, text in enumerate(texts, 1):
            ocr_txt = ocr_map.get(pnum, "")
            page_body = f"{text.rstrip()}\n\n--- OCR ---\n{ocr_txt}" if (text.strip() and ocr_txt) else (text if text.strip() else ocr_txt)
            if persist and page_body.strip():
                norm_txt, p_alt = page_body.replace("\r", ""), persist / f"page_{pnum}.txt"
                [(dest.write_text(norm_txt, "utf-8", newline="\n")) for dest in (persist / f"page_{stem}_{pnum}.txt", *( () if p_alt.exists() else (p_alt,) ))]
            caps = _uniq(_clean(line) for line in text.splitlines() if _CAP_RE.match(line))
            trows = [table["row_count"] for table in tables if table["start_page"] <= pnum <= table["end_page"]]
            pindex.append({"p": pnum, "ch": len(text), "it": len(itals_pg[pnum - 1]), "cap": (" | ".join(entry[:40] for entry in caps[:3]) if caps else _clean(text))[:88], **({"tbl": trows} if trows else {}), **({"ocr": _clean(ocr_txt)[:180]} if ocr_txt else {})})
    finally:
        fitz_doc.close() if fitz_doc else None
    return {"page_count": pcount, "tables": tables, "pdf_index": pindex, "italic_terms": _uniq(term for group in itals_pg for term in group)[:32], "ocr_pages": ocr_pages}
def _ingest_svg(path):
    root = etree.fromstring(text := decode_bytes(path.read_bytes())[0])
    rattr, samples, panels, groups, defs_ids, beziers, texts, xforms, css_rules, raster = root.attrib, {}, [], [], [], [], [], [], [], False
    for elem in root.iter():
        attrs, local, elem_id = elem.attrib, _xml_tag(elem).lower(), (elem.attrib.get("id") or "").strip()
        defs_ids = [val for node in elem.iter() if (val := (node.attrib.get("id") or "").strip())][:24] if local == "defs" else defs_ids
        raster = raster or local == "image" or any("data:image/" in str(val).lower() for val in attrs.values())
        if local == "g" and (trval := _clean(attrs.get("transform"))) and not re.fullmatch(r"(?:translate\(0[, ]0\)|scale\(1(?:[, ]1)?\))+", trval):
            xforms.append(f"{elem_id or 'g'}={trval}"[:80])
        elif local == "style":
            css_rules += [f"{_clean(sn)[:40]}{{{_clean(dc)[:40]}}}" for sn, dc in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", "".join(elem.itertext()), flags=re.S)) if _clean(sn)]
        if elem_id:
            groups.append(elem_id) if local == "g" else None
            panels.append(elem_id) if re.search(r"panel|subplot|fig", elem_id, re.I) else None
            beziers.append(elem_id) if (local == "path" and re.search(r"[CcQqSsTt]", attrs.get("d") or "")) else None
            samples.setdefault(local, []).append(elem_id) if (local in "rect path line circle ellipse polyline text".split() and len(samples.get(local, ())) < 10) else None
        texts.append({"id": elem_id, "text": label[:80]}) if (local == "text" and len(texts) < 20 and (label := _clean("".join(elem.itertext())))) else None
    return {**{key: rattr.get(key, "") for key in "viewBox width height".split()}, "panel_ids": panels[:16], "group_ids": groups[:32], "defs_ids": defs_ids, "bezier_path_ids": beziers[:16], "transforms": xforms[:12], "css_rules": css_rules[:14], "comment_count": text.count("<!--"), "pi_count": sum(1 for item in re.findall(r"<\?([^\s?]+)", text) if item.lower() != "xml"), "has_embedded_raster": raster, "sample_ids": samples, "text_items": texts}
def _office_text(node, skip_del):
    if not (local := _xml_tag(node)) or (skip_del and local in ("del", "delText")):
        return ""
    return _clean(((node.text or "") if local in ("t", "v") else (" " if local in ("tab", "br", "cr") else "")) + "".join(_office_text(child, skip_del) for child in node))
def _chart_cache(parent, numeric=False):
    if (box := next(iter(_iter_tags(parent, *(("numCache", "numLit") if numeric else ("strCache", "strLit", "numCache", "numLit")))), None)) is None:
        return []
    is_num = numeric or _xml_tag(box).startswith("num")
    pts = sorted(enumerate(_iter_tags(box, "pt")), key=lambda pair: int(pair[1].attrib["idx"]) if pair[1].attrib.get("idx", "").isdigit() else pair[0])
    vals = [(vnode.text or "").strip() if (vnode := _child_tag(pnode, "v")) is not None else "" for _, pnode in pts]
    return [(parsed if (parsed := _parse_cell(val)[1]) is not None else (val or None)) if is_num else val for val in vals]
def _ingest_office(path, suffix):
    paras, tables, notes, charts = [], [], [], []
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        def _pnum(item):
            return int(re.search(r"\d+", Path(item).stem).group())
        def _parts(pattern):
            return sorted((name for name in names if re.match(pattern, name)), key=_pnum)
        def _rxml(member):
            return etree.fromstring(archive.read(member))
        def _add_tbls(nodes, skip_del):
            [tables.append(_summarize_table(rows[0], rows[1:], list(range(2, len(rows) + 1)))) for tnode in nodes if _xml_tag(tnode) == "tbl" and (rows := [[_office_text(cell, skip_del) for cell in record if _xml_tag(cell) == "tc"] for record in tnode if _xml_tag(record) == "tr"])]
        if suffix == ".docx":
            if "word/document.xml" in names:
                body = _child_tag(doc := _rxml("word/document.xml"), "body") or doc
                paras = [line for node in body if _xml_tag(node) == "p" and (line := _office_text(node, True))]
                _add_tbls(body, True)
            paras += [f"[footnote] {ftext}" for fnode in _rxml("word/footnotes.xml") if _xml_tag(fnode) == "footnote" and next((value for attr, value in fnode.attrib.items() if attr.endswith("id")), "") not in ("-1", "0") and (ftext := _office_text(fnode, True))] if "word/footnotes.xml" in names else []
            return {"paragraphs": paras[:60], "tables": tables}
        for member in _parts(r"^ppt/slides/slide\d+\.xml$"):
            root = _rxml(member)
            paras.append(f"[{Path(member).stem}] {' | '.join(lines)[:240]}") if (lines := [line for node in _iter_tags(root, "p") if (line := _office_text(node, False))]) else None
            _add_tbls(_iter_tags(root, "tbl"), False)
        rel_map = {posixpath.normpath("ppt/slides/" + target).lstrip("/"): _pnum(rname) for rname in _parts(r"^ppt/slides/_rels/slide\d+\.xml\.rels$") for rnode in _iter_tags(_rxml(rname), "Relationship") if (target := (rnode.attrib.get("Target") or "").strip().replace("\\", "/")) and "://" not in target}
        for cname in _parts(r"^ppt/charts/chart\d+\.xml$")[:20]:
            croot, series = _rxml(cname), []
            for index, snode in enumerate(_iter_tags(next(iter(_iter_tags(croot, "plotArea")), croot), "ser"), 1):
                tx_nd, cnode, vnode = _child_tag(snode, "tx"), _child_tag(snode, "cat", "xVal"), _child_tag(snode, "val", "yVal")
                ebars = {side: vals for side in ("plus", "minus") if (vals := _chart_cache(_child_tag(enode, side), True))} if (enode := _child_tag(snode, "errBars")) is not None else {}
                series.append({"name": str((_chart_cache(tx_nd) or [_office_text(tx_nd, False)])[0] or f"series_{index}"), "categories": _chart_cache(cnode, cnode is not None and _xml_tag(cnode) == "xVal"), "values": _chart_cache(vnode, True), **({"error_bars": ebars} if ebars else {})})
            charts.append({"slide": rel_map.get(cname), "title": _office_text(next(iter(_iter_tags(croot, "title")), None), False), "series": series})
        notes = [{"slide": rel_map.get(nname, _pnum(nname)), "text": "\n".join(nlines)[:1200]} for nname in _parts(r"^ppt/notesSlides/notesSlide\d+\.xml$") if (nlines := [ptext for shape in _iter_tags(_rxml(nname), "sp") if not any(item.attrib.get("type") == "sldNum" for item in _iter_tags(shape, "ph")) for pnode in _iter_tags(shape, "p") if (ptext := _office_text(pnode, False))])]
    return {"paragraphs": paras[:60], "tables": tables, "notes": notes, "charts": charts}
def _sum_jtab(table):
    return _summarize_table(table["headers"], [[record.get(column) for column in table["headers"]] for record in table["rows"]])
def extract_all(input_dir, work_dir=None, *, ocr_dpi=220):
    """Ingest materials."""
    root, sources, errors, stems = Path(input_dir).resolve(), [], 0, {}
    for fpath, rpath in _walk_materials(root):
        suffix, blob = fpath.suffix.lower(), fpath.read_bytes()
        entry = {"relative_path": rpath, "size_bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(), "kind": "binary", "parse_error": None}
        try:
            if suffix in (".csv", ".tsv"):
                entry.update(kind="table", table=_ingest_delimited(fpath))
            elif suffix in ".xlsx .xlsm .xls .ods".split():
                entry.update(kind="spreadsheet", spreadsheet=_ingest_spreadsheet(fpath))
            elif suffix == ".pdf":
                stem = re.sub(r"[^A-Za-z0-9._-]+", "_", fpath.stem).strip("._-") or "pdf"
                stems[stem] = stems.get(stem, 0) + 1
                entry.update(kind="pdf", pdf=_ingest_pdf(fpath, ocr_dpi=ocr_dpi, work_dir=work_dir, stem_tag=stem if stems[stem] == 1 else f"{stem}_{stems[stem]}"))
            elif suffix == ".svg":
                entry.update(kind="svg", svg=_ingest_svg(fpath))
            elif suffix in (".docx", ".pptx"):
                entry.update(kind=suffix[1:], office=_ingest_office(fpath, suffix))
            elif suffix == ".json":
                jtabs = [{"key_path": tbl["key_path"], **_sum_jtab(tbl)} for tbl in json_tables(json.loads(decode_bytes(blob)[0]))[:10] if tbl["rows"]]
                entry.update(kind="json", json={"tables": jtabs}, **({"table": jtabs[0]} if jtabs else {}))
            elif suffix in (".txt", ".md"):
                entry.update(kind="text", **({"table": mtabs[0]} if (mtabs := _extract_md_tables(decode_bytes(blob)[0], rpath)) else {}))
            elif suffix in ".png .jpg .jpeg .tif .tiff .webp".split():
                entry["kind"] = "raster"
        except Exception as error:
            errors += 1
            entry["parse_error"] = f"{type(error).__name__}: {error}"
        sources.append(entry)
    if not any(item["kind"] in "table spreadsheet pdf svg docx pptx".split() or item.get("table") for item in sources):
        sources += [{"relative_path": tbl.get("source", "inline"), "kind": "inline_table", "table": tbl} for tbl in ([tbl for name in ("task.md", "prompt.md") if (root / name).is_file() for tbl in _extract_md_tables(decode_bytes((root / name).read_bytes())[0], name)] + [{"source": "case.json", "key_path": tbl["key_path"], **_sum_jtab(tbl)} for tbl in json_tables(read_json(root / "case.json"), "$", _INLINE_SKIP)[:6] if tbl["rows"]])]
    ledger = {"file_count": len(sources), "parse_status": "ok" if not errors else ("error" if sources and errors == len(sources) else "partial_parse_error"), "sources": sources}
    write_json(Path(work_dir).resolve() / "source_ledger.json", ledger) if work_dir else None
    return ledger
def _fmt_table(label, summary, prefix=""):
    heads, nrows, stats = summary["headers"], summary["row_count"], summary["column_stats"]
    extra = "".join(f" {kind}={','.join(vals)}" for kind, vals in (("eu", summary["eu_decimal_columns"]), ("dup", summary.get("duplicate_headers"))) if vals)
    lines = [f"### {label} ({nrows}r x {len(heads)}c){extra}", "COLS: " + ", ".join(heads)]
    lines.append("NA: " + "; ".join(f"{prefix}R{cell['row']}" + (f"({cell['row_id']})" if cell.get("row_id") else "") + f":{cell['column']}={cell['raw_value']}" for cell in shown[:10]) + (f" (+{len(shown) - 10})" if len(shown) > 10 else "")) if (shown := [cell for cell in summary["na_cells"] if cell["kind"] == "explicit" or cell["column"] in stats]) else None
    lines.append(f"NESTED_SAMPLES ({nested[0]['sample_column']}): " + "; ".join(f"{group['group']}(ns={group['n_samples']},nr={group['n_rows']})={group['mean']:.4g}±{(group['sd'] or 0):.4g}" for group in nested[0]["groups"][:8])) if (nested := summary.get("nested_summaries")) else None
    if nrows <= 12 and summary["rows"]:
        lines += ["  " + " | ".join(str(cell)[:24] for cell in (record["row"], *record["values"])) for record in summary["rows"][:12]]
    elif stats:
        lines.append("STATS: " + "; ".join(f"{name}(n={stat['n']},na={stat['na_count']}):{stat['mean']:.4g}[{stat['min']:.4g}..{stat['max']:.4g}]" for name, stat in list(stats.items())[:6]))
    return lines
def _clip_bytes(text, limit):
    if len(text.encode()) <= limit:
        return text
    kept, used = [], 0
    for line in text.splitlines():
        if (used := used + len(line.encode()) + 1) > limit:
            break
        kept.append(line)
    return ("\n".join(kept) + "\n") if kept else text.encode()[:limit].decode("utf-8", "ignore")
def format_compact_stdout(env_profile, ledger, max_bytes=3850):
    """Format <4KB summary."""
    pget = env_profile.get
    contract, fonts, pkgs = pget("contract") or {}, pget("fonts") or {}, pget("python_packages") or {}
    lines = [f"CASE: {pget('case_id', '')} | PATH: {pget('recommended_path')} | STATUS: {ledger['parse_status']} | needs_cjk={bool(pget('needs_cjk'))}", f"FONTS: {fonts.get('latin_recommended')}/{fonts.get('cjk_recommended')}({fonts.get('cjk_recommended_outline')}) | PKGS: " + ",".join(name for name in "scipy pandas openpyxl fitz pptx docx fontTools".split() if pkgs.get(name)), "REQUIRED_FILES: " + (", ".join(contract.get("required_files") or ()) or "none")]
    lines.append("REQUIRED_RESULT_KEYS: " + ", ".join(rkeys)) if (rkeys := contract.get("expected_result_keys")) else None
    lines.append(f"WORKORDER: {_jdump(worder)[:220]}") if isinstance((worder := pget("workorder")), dict) else None
    for item in ledger["sources"]:
        rpath, kind = item["relative_path"], item["kind"]
        if item.get("parse_error"):
            lines.append(f"## {rpath} [ERR: {item['parse_error']}]")
        elif kind in ("table", "inline_table"):
            lines += _fmt_table(rpath, item["table"])
        elif kind == "spreadsheet":
            lines.append(f"## {rpath} sheets={','.join((book := item['spreadsheet'])['sheet_names'])}" + (f" colliding={list(book['colliding_columns'])}" if book["colliding_columns"] else ""))
            [lines.extend(_fmt_table(f"{rpath}!{sname}", summ, f"{sname}!")) for sname, summ in book["sheets"].items()]
        elif kind == "pdf":
            info = item["pdf"]
            ocr_pngs = [entry["preview_png"] for entry in info.get("ocr_pages") or () if entry.get("preview_png")]
            pdf_dir = f"{Path(pget('work_dir')).as_posix()}/pdf_pages" if pget("work_dir") else "work/pdf_pages"
            page_hint = (f"  PDF_PAGES: {pdf_dir}/page_N.txt (--page/--grep)" if any(entry.get("ch") or entry.get("ocr") for entry in info["pdf_index"]) else "  PDF_PAGES: image-only") + (f" OCR_PNGS={ocr_pngs[:4]}" if ocr_pngs else "")
            lines += [f"## {rpath} ({info['page_count']}p,{len(info['tables'])}t) ITALICS={info['italic_terms'][:12]} PDF_INDEX={_jdump(info['pdf_index'])[:720]}", page_hint] + [f"  T{idx} p{tbl['start_page']}-{tbl['end_page']}({tbl['row_count']}r) {tbl['caption'][:40]} | {','.join(tbl['headers'][:8])}" for idx, tbl in enumerate(info["tables"][:3], 1)]
        elif kind == "svg":
            lines.append(f"## {rpath} SVG: {_jdump({fld: val for fld, val in item['svg'].items() if val})[:820]}")
        elif kind in ("docx", "pptx"):
            lines.append(f"## {rpath} ({len((office := item['office'])['paragraphs'])}p,{len(office['tables'])}t): " + _jdump({fld: office[fld][:3] for fld in "paragraphs notes charts".split() if office.get(fld)})[:520])
            [lines.extend(_fmt_table(f"{rpath}#T{idx}", summ)) for idx, summ in enumerate(office["tables"][:3], 1)]
        elif kind == "json":
            [lines.extend(_fmt_table(f"{rpath}:{tbl['key_path']}", tbl)) for tbl in (item["json"].get("tables") or ())]
    return _clip_bytes("\n".join(lines).strip() + "\n", max_bytes)
def _query_work_dir(work_dir, *, grep_term=None, page_num=None, max_bytes=3850):
    work = Path(work_dir).resolve()
    files = sorted((work / "pdf_pages").glob("page_*.txt")) if (work / "pdf_pages").is_dir() else []
    blobs = [(path.name, int(match.group(1)), path.read_text("utf-8", "replace").splitlines()) for path in ([item for item in files if re.search(r"page_.+_\d+\.txt$", item.name)] or files) if (match := re.search(r"_(\d+)\.txt$", path.name))]
    for item in _read_dict(work / "source_ledger.json").get("sources", ()):
        rpath, kind = item.get("relative_path", "source"), item.get("kind")
        blobs += [(f"{rpath}:p{entry['page']}", entry["page"], entry["text"].splitlines()) for entry in item["pdf"].get("ocr_pages", ())] if kind == "pdf" else ([(rpath, None, item["office"].get("paragraphs", []) + [note["text"] for note in item["office"].get("notes", ())])] if kind in ("docx", "pptx") else [])
    output = [f"=== {lbl} ===\n" + "\n".join(lines).strip() for lbl, pnum, lines in blobs if page_num is not None and pnum == page_num and lines] or ([f"No content for page {page_num}."] if page_num is not None else [])
    if grep_term:
        try:
            regex = re.compile(grep_term, re.I)
        except re.error:
            regex = re.compile(re.escape(grep_term), re.I)
        output += [f"[{lbl}:L{idx + 1}] {line.strip()[:200]}" for lbl, _, lines in blobs for idx, line in enumerate(lines) if regex.search(line)][:25] or [f"No matches for {grep_term!r}."]
    return _clip_bytes("\n".join(output).strip() + "\n", max_bytes)
def has_match(node, pattern, mixed=False):
    """Test nested spec regex."""
    return (bool(pattern.search(text := node.strip())) and not (mixed and text.startswith("*") and text.endswith("*") and text.count("*") == 2)) if isinstance(node, str) else any(has_match(val, pattern, mixed) for val in (node.values() if isinstance(node, dict) else (node if isinstance(node, (list, tuple)) else ())))
def humanize_label(name, inline=False):
    """Humanize snake_case."""
    text = str(name or "").strip()
    return re.sub(r"(?<![A-Za-z0-9_/.])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?![A-Za-z0-9_/.])", lambda hit: humanize_label(hit[1]), text) if inline else (" ".join(part.capitalize() if part.islower() else part for part in text.split("_") if part) if ("_" in text and " " not in text) else text)
def pack_json_lines(spec, width=210):
    """Pack JSON string lines."""
    text, chunks, cursor = json.dumps(spec, ensure_ascii=False, separators=(", ", ": ")), [], 0
    while cursor < len(text):
        limit = (cut + 2) if ((limit := min(len(text), cursor + width)) < len(text) and (cut := text.rfind(", ", cursor + 65, limit)) > cursor) else limit
        chunks.append(f"    {json.dumps(text[cursor:limit], ensure_ascii=False)}")
        cursor = limit
    return "\n".join(chunks)
def read_local_rows(path, table_key=""):
    """Read local fallback rows."""
    if not path.is_file():
        return []
    if (sfx := path.suffix.lower()) == ".json":
        return list(next((tab["rows"] for tab in json_tables(read_json(path, {})) if tab["rows"] and (not table_key or tab["key_path"].endswith(table_key))), ()))
    if sfx in (".csv", ".tsv"):
        text = decode_bytes(path.read_bytes())[0]
        delim = "\t" if sfx == ".tsv" else (";" if text[:2048].count(";") > text[:2048].count(",") else ",")
        return [dict(row) for row in csv.DictReader(StringIO(text, newline=""), delimiter=delim) if any(str(val or "").strip() for val in row.values())]
    return []
def normalize_panel_inputs(panel, ptype, input_dir, output_dir=None, work_dir=None):
    """Normalize panel data, filters, labels."""
    pget = panel.get
    if isinstance(x_ord := pget("x_order"), list) and x_ord and all(isinstance(item, str) and item.strip()[:1] == "*" == item.strip()[-1:] for item in x_ord):
        panel["x_order"], panel["italic_xticks"] = [item.strip()[1:-1] for item in x_ord], pget("italic_xticks", True)
    x_col, y_col = _clean(pget("x_col") or pget("group_col")), _clean(pget("y_col") or pget("value_col") or (pget("series_cols") or [""])[0])
    if isinstance(raw_d := pget("data"), dict) and raw_d:
        x_key, y_key = (x_col or "group"), (y_col or "value")
        jtabs = json_tables(raw_d) if (x_key in raw_d or y_key in raw_d or any(isinstance(vals, list) and vals and isinstance(vals[0], dict) for vals in raw_d.values())) else ()
        panel["data"] = jtabs[0]["rows"] if jtabs else [{x_key: str(gkey), y_key: elem, "row": ridx} for ridx, (gkey, elem) in enumerate(((kgrp, item) for kgrp, vals in raw_d.items() for item in (vals if isinstance(vals, list) else [vals])), 2)]
    for fkey in ("exclude", "filter"):
        if isinstance(raw_f := pget(fkey), list):
            conv_f = {}
            for rule in (item for item in raw_f if isinstance(item, dict)):
                if (col_k := _clean(rule.get("col") or rule.get("column") or rule.get("field"))) and (rval := next((rule[kn] for kn in ("value", "values", "eq", "in") if kn in rule), None)) is not None:
                    (panel.setdefault("exclude", {}) if (fkey == "filter" and _clean(rule.get("op")).lower() in ("!=", "ne", "not_in", "exclude")) else conv_f)[col_k] = rval
            panel[fkey] = conv_f
    if (sname := _clean(pget("source_file"))) and not pget("data") and not any((base / relp).is_file() for base, relp in ((input_dir, sname), (input_dir / "materials", Path(sname).name))):
        if (scratch_p := next((base / relp for base in (work_dir, output_dir) if base for relp in (sname, Path(sname).name) if (base / relp).is_file()), None)) and (fb_rows := read_local_rows(scratch_p, _clean(pget("table_key")))):
            panel["data"] = fb_rows
    [panel.setdefault(key_n, humanize_label(src_k)) for cond, key_n, src_k in ((ptype == "hbar" and y_col, "xlabel", y_col), (ptype in ("bar", "box", "violin") and y_col, "ylabel", y_col), (ptype in ("line", "scatter_ols"), "xlabel", x_col), (ptype in ("line", "scatter_ols"), "ylabel", y_col)) if cond]
    [panel.__setitem__(lbl_k, humanize_label(panel[lbl_k], True)) for lbl_k in ("xlabel", "ylabel", "cbar_label") if isinstance(pget(lbl_k), str)]
def detect_ref_sources(spec, panels, input_dir):
    """Detect auxiliary tables."""
    mat_d, used = input_dir / "materials", {Path(str(pnl.get(key) or "")).name for pnl in panels for key in ("source_file", "schedule_file") if pnl.get(key)}
    txt = json.dumps([spec.get(key) for key in "title subtitle footnote pptx_caption pptx_notes pptx_kpis".split()], ensure_ascii=False).lower()
    auto = [f"materials/{cand.name}" for cand in sorted(mat_d.iterdir()) if cand.is_file() and cand.suffix.lower() in (".csv", ".tsv") and cand.stat().st_size <= 16384 and cand.name not in used and (cand.name.lower() in txt or any(tok in txt for tok in re.findall(r"[a-z]{4,}", cand.stem.lower())))] if mat_d.is_dir() else []
    raw = spec.get("ref_sources")
    expl = [item for item in ([raw] if isinstance(raw, str) else (raw or ())) if isinstance(item, str) and Path(item).name not in used and ((input_dir / item).is_file() or (mat_d / Path(item).name).is_file())]
    return _uniq(expl + auto)
def run_verify_cli(script_dir, args, result, extra_flags=()):
    """Run verify_qa.py CLI."""
    meta_arg = getattr(args, "meta_json", None) or getattr(args, "meta", None) or ""
    qa_cmd = [sys.executable, "-B", str(Path(script_dir) / "verify_qa.py"), "--input-dir", args.input_dir, "--work-dir", args.work_dir, "--output-dir", args.output_dir, "--write-result", *extra_flags] + (["--meta-json", str(meta_arg)] if meta_arg else []) + [part for flag, attr in (("--require-text", "require_text"), ("--forbid-text", "forbid_text"), ("--require-italic", "require_italic")) for token in getattr(args, attr, ()) for part in (flag, token)]
    rc, out_s, err_s = run_cmd(qa_cmd, timeout=180)
    result["verify_rc"] = rc
    try:
        qa_doc = json.loads(out_s)
        merged = {**{field: qa_doc[field] for field in ("status", "next_action", "case_status", "defects_by_gate", "verified_proof") if qa_doc.get(field)}, **result}
        result.clear()
        result.update(merged)
    except Exception:
        result.update(verify_stdout=out_s.strip()[:900], **({"verify_stderr": err_s.strip()[:400]} if err_s.strip() else {}))
    return rc
def main(argv=None):
    """CLI entrypoint."""
    parser = argparse.ArgumentParser()
    [parser.add_argument(opt) for opt in "--input-dir --output-dir --grep".split()]
    parser.add_argument("--work-dir", required=True)
    [parser.add_argument(flag, action="store_true") for flag in "--init-result --init-skeleton --no-chromium".split()]
    parser.add_argument("--page", type=int)
    args = parser.parse_args(argv)
    format_elapsed(work_dir := Path(args.work_dir).resolve())
    if args.grep is not None or args.page is not None:
        extract_all(Path(args.input_dir), work_dir) if (not (work_dir / "source_ledger.json").is_file() and args.input_dir) else None
        body = _query_work_dir(work_dir, grep_term=args.grep, page_num=args.page)
    else:
        parser.error("--input-dir and --output-dir required.") if not (args.input_dir and args.output_dir) else None
        in_dir, out_dir = Path(args.input_dir), Path(args.output_dir)
        profile = probe_environment(in_dir, work_dir, out_dir)
        init_result_skeleton(profile["contract"], out_dir, work_dir) if (args.init_result or args.init_skeleton) else None
        ledger = extract_all(in_dir, work_dir)
        profile["needs_cjk"] = bool(profile["needs_cjk"] or _has_cjk(ledger["sources"]))
        profile["fonts"]["pdf_cjk_via_chromium"] = False if not profile["needs_cjk"] else profile["fonts"]["pdf_cjk_via_chromium"]
        profile["parse_status"] = ledger["parse_status"]
        write_json(work_dir / "env_profile.json", profile, sort_keys=True)
        body = format_compact_stdout(profile, ledger)
    elapsed = format_elapsed(work_dir) + "\n"
    sys.stdout.write(_clip_bytes(body, 3950 - len(elapsed.encode())) + elapsed)
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
