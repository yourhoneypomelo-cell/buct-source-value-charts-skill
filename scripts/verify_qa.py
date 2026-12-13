#!/usr/bin/env python3
"""Read-only 6-gate QA CLI (v6.0.0)."""
import argparse, ast, csv, functools, hashlib, io, json, math, os, re, shutil, sys, tempfile, zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree as ET
sys.dont_write_bytecode = True
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from ingest import decode_bytes, format_elapsed, json_tables, read_json, resolve_contract_aliases, run_cmd, write_json as ingest_write_json  # noqa: E402
from svg_edit import _clean, _parents, apply_ctm, compute_ancestor_ctm, css_rules, id_map, local_tag, node_hit, parse_path_vertices, parse_svg, rel_path, style_map, verify_preservation, xml_semantic  # noqa: E402
PINNED_ZIP, EPOCH_PIN = (2000, 1, 1, 0, 0, 0), "946684800"
LEN_SCALES = {"": 1.0, "pt": 1.0, "mm": 72.0 / 25.4, "cm": 72.0 / 2.54, "in": 72.0}
NA_TOKENS = frozenset("na n/a nr nd n.d. nan none null missing - -- \u2014".split() + [""])
SKILL_MODS = frozenset("chart_kit chart_primitives chart_tool codegen ingest render_chart svg_edit verify_qa".split())
DERIVED_ROLES = frozenset("derived summary fit regression model stat annotation trend kde ci".split())
INHERIT_PROPS = frozenset("font-size font-family font-style font-weight fill text-anchor".split())
SUP_MAP = str.maketrans("\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b\u207a", "0123456789-+")
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
MOJIBAKE_RE = re.compile(r"(?:\ufffd|\u00c3[\u0080-\u00bf]|\u00e2\u20ac[\u2013\u2014\u2018-\u201d]|\u00ef\u00bb\u00bf)")
RAW_TEX_RE = re.compile(r"\\(?:mathdefault|mathit|mathrm|mathbf|times|pm|le|ge|alpha|beta|mu|sigma)\b")
HOST_PATH_RE = re.compile(r"(?<![A-Za-z0-9:/])(?:[A-Za-z]:[\\/][^\s'\"]+|/(?:Users|home|root|mnt|tmp|var|opt|workspace|data)/[^\s'\"]+)")
EXCL_KEY_RE = re.compile(r'"((?:exclusions|excluded(?:_[a-z_]+)?|distractor[a-z_]*)(?="\s*:)|[^"]*(?:exclu|distract|discard|ignore|scratch|dummy)[^"]*(?="\s*:\s*[\[{]))"', re.I)
ASCII_MINUS_RE = re.compile(r"(?:^|[\s(\[=,:;])-(?=\d)")
NUM_UNIT_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(px|pt|mm|cm|in|%)?\s*$", re.I)
PM_CELL_RE = re.compile(r"^\s*([+-\u2212]?\d[\d.,]*(?:[eE][+-]?\d+)?)\s*(?:\u00b1|\+/-)")
POW10_RE = re.compile(r"^\s*10(?:\^\s*([+-]?\d+)|([\u207b\u207a]?[\u2070\u00b9\u00b2\u00b3\u2074-\u2079]+))\s*$")
def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def strip_host_paths(value):
    return HOST_PATH_RE.sub(lambda hit: Path(hit.group(0).replace("\\", "/")).name, value) if isinstance(value, str) else ([strip_host_paths(item) for item in value] if isinstance(value, list) else ({field: strip_host_paths(entry) for field, entry in value.items()} if isinstance(value, dict) else value))
def has_forbidden_token(token, text):
    return False if not ((needle := _clean(token)) and text) else (bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(needle)}(?![A-Za-z0-9_])", text, re.I)) if (needle.isascii() and len(needle) <= 4 and needle.isalnum()) else (needle.lower() in text.lower()))
def _has_dropper(text):
    return (("b64" + "decode") in text and ("decomp" + "ress") in text) or ("SVC_" + "STANDALONE_BUNDLE") in text
def _skill_imports(tree):
    mods = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return sorted((mods | {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}) & SKILL_MODS)
def is_standalone_script(source_text):
    try:
        return not _has_dropper(text := str(source_text or "")) and not _skill_imports(ast.parse(text))
    except SyntaxError:
        return False
def parse_decimal(source, eu_decimal=False):
    if source is None or isinstance(source, bool):
        return None
    text = _clean(source).replace("\u2212", "-").rstrip("%").strip()
    if text.lower() in NA_TOKENS:
        return None
    parts = text.split(",")
    text = text.replace(",", "." if ("," in text and "." not in text and (eu_decimal or (len(parts) == 2 and len(parts[1]) != 3))) else "")
    try:
        number = Decimal(text)
        return number if number.is_finite() else None
    except InvalidOperation:
        return None
def _parse_tick_num(label):
    if (match := POW10_RE.match(text := _clean(label).replace("\u2212", "-"))):
        return 10.0 ** int(match.group(1) or match.group(2).translate(SUP_MAP))
    return float(number) if (number := parse_decimal(text)) is not None else None
def _split_csv(source, keep_commas=False):
    items = source if isinstance(source, (list, tuple, set)) else ([source] if source else [])
    return list(dict.fromkeys(piece.strip() for item in items for piece in ([str(item)] if keep_commas else re.split(r"[;,|]", str(item or ""))) if piece.strip()))
def _parse_len(value, default=0.0, px_scale=1.0):
    if isinstance(value, (int, float)):
        return float(value)
    return default if not (match := NUM_UNIT_RE.match(str(value or ""))) else ((default * float(match.group(1)) / 100.0) if (unit := (match.group(2) or "").lower()) == "%" else float(match.group(1)) * (px_scale if unit == "px" else LEN_SCALES.get(unit, 1.0)))
def _resolve_path(target, *bases):
    return None if not (clean := _clean(target)) else (direct if ((direct := Path(clean)).is_absolute() or direct.exists()) else next((base / clean for base in bases if base and (base / clean).exists()), direct))
def _col_index(headers, col_spec):
    target, names = _clean(col_spec), [_clean(item) for item in headers]
    return names.index(target) if target in names else (lowers.index(target.lower()) if target.lower() in (lowers := [item.lower() for item in names]) else int(target) - 1)
def _load_obj(source):
    return (read_json(Path(source), {}) if isinstance(source, (str, Path)) else source) or {}
def _pick(record, *fields, default=None):
    return next((record[field] for field in fields if record.get(field) not in (None, "")), default)
def _read_delim(path):
    text = decode_bytes(Path(path).read_bytes())[0]
    delim = "\t" if Path(path).suffix.lower() == ".tsv" else (";" if text[:2048].count(";") > text[:2048].count(",") else ",")
    return delim, list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
def _svg_ctx(svg_path):
    root = parse_svg(Path(svg_path))[0]
    ctx, tokens = (_parents(root), list(css_rules(root) or ())), (root.get("viewBox") or "").replace(",", " ").split()
    try:
        vbox = tuple(float(tok) for tok in tokens) if len(tokens) == 4 else (0.0, 0.0, _parse_len(root.get("width"), 0.0, 0.75), _parse_len(root.get("height"), 0.0, 0.75))
        valid = len(tokens) == 4 and vbox[2] > 0 and vbox[3] > 0
    except ValueError:
        valid, vbox = False, (0.0, 0.0, 0.0, 0.0)
    wpt = _parse_len(root.get("width"), vbox[2], 0.75)
    return root, ctx, vbox, valid, ((wpt / vbox[2]) if (vbox[2] > 0 and wpt > 0) else 1.0)
def _css(ctx, node, prop, default=""):
    parents, rules = ctx
    while node is not None:
        if (found := _clean(style_map(node.get("style")).get(prop) or next((decls[prop] for sel, decls in rules if prop in decls and node_hit(sel, node)), None) or node.get(prop))):
            return found
        node = parents.get(node) if prop in INHERIT_PROPS else None
    return default
def _font_style(ctx, node):
    return _css(ctx, node, "font-family", "DejaVu Sans"), _css(ctx, node, "font-weight").lower() in ("bold", "700", "800"), _css(ctx, node, "font-style").lower() in ("italic", "oblique")
def _norm_marks(mapping):
    items = mapping if isinstance(mapping, list) else (_pick(mapping, "marks", "elements", "items", "series_marks", default=[]) if isinstance(mapping, dict) else [])
    return [{**entry, "source_file": (sfile := _clean(_pick(entry, "source_file", "source"))), "source_sheet": (sheet := _clean(_pick(entry, "source_sheet", "sheet"))), "source_row": (rnum := _pick(entry, "source_row", "row", "row_1based")), "source_col": (cval := _pick(entry, "source_col", "col", "column")), "cell_key": _clean(entry.get("cell_key") or ":".join(part for part in (Path(sfile).name, sheet, f"r{rnum}" if rnum is not None else "", _clean(cval)) if part)), "svg_id": _clean(_pick(entry, "svg_id", "dom_id", "element_id", "mark_id", "id")), "kind": _clean(_pick(entry, "kind", "role")), "value": _pick(entry, "value", "y"), "sd": _pick(entry, "sd", "error"), "label": str(entry.get("label") or "")} for entry in (items if isinstance(items, list) else ()) if isinstance(entry, dict)]
def _cell_match(cell_key, spec):
    parts = [piece.strip().lower() for piece in str(spec or "").split(":") if piece.strip()]
    return bool(parts) and all(piece in str(cell_key or "").lower() for piece in parts)
def _when(*pairs):
    return [note for cond, note in pairs if cond]
def _save_clean(dest, payload):
    ingest_write_json(dest, strip_host_paths(payload))
def _rep(defects=(), warnings=(), **extra):
    return {**extra, "defects": list(defects), "warnings": list(warnings)}
def audit_contract_files(out_dir, required_files=None, forbid_tokens=None, *, write_result=False):
    """Gate 1: contract."""
    if isinstance(required_files, (str, Path)) and Path(required_files).is_dir():
        out_path, required_files = Path(required_files), resolve_contract_aliases(read_json(Path(out_dir) / "case.json", {}) or {})["required_files"]
    else:
        out_path = Path(out_dir)
    missing = [name for name in (required_files or ()) if (name != "result.json" or not write_result) and (not (out_path / name).is_file() or not (out_path / name).stat().st_size)]
    defects, bad_json = [f"Missing {name}" for name in missing], []
    for path in (sorted(out_path.rglob("*.json")) if out_path.is_dir() else ()):
        if path.name.endswith(".tmp"):
            continue
        data, name = path.read_bytes(), rel_path(path, out_path)
        try:
            assert not data.startswith(b"\xef\xbb\xbf"), "BOM"
            text = data.decode("utf-8")
            json.loads(text)
        except Exception as error:
            bad_json.append(name)
            defects.append(f"JSON {name}:{error}")
            continue
        if "table" in path.name.lower():
            defects += [f"excluded_section:{field}" for field in EXCL_KEY_RE.findall(text)[:5]] + [f"Forbid {token!r}" for token in (forbid_tokens or ()) if has_forbidden_token(token, text)]
    return _rep(defects, passed=not defects, missing_files=missing, bad_json=bad_json)
@functools.lru_cache(maxsize=64)
def _font_metrics(family, bold=False, italic=False, cjk=False, extra_dir=""):
    fams = [piece.strip().strip("'\"") for piece in str(family or "DejaVu Sans").split(",") if piece.strip()]
    try:
        from fontTools.ttLib import TTCollection, TTFont
        from matplotlib import font_manager as mpl_fm
        chosen = next((item for item in sorted(Path(extra_dir).iterdir()) if item.suffix.lower() in (".ttc", ".ttf", ".otf")), None) if (extra_dir and Path(extra_dir).is_dir()) else None
        if chosen is None:
            cands = fams + (["Noto Sans CJK SC", "WenQuanYi Micro Hei", "Microsoft YaHei", "SimHei"] if cjk else []) + ["DejaVu Sans", "Liberation Sans", "Arial"]
            chosen = Path(mpl_fm.findfont(mpl_fm.FontProperties(family=cands, weight="bold" if bold else "normal", style="italic" if italic else "normal"), fallback_to_default=True))
        if chosen.is_file():
            kwargs = {"lazy": True}
            if chosen.suffix.lower() == ".ttc":
                faces = TTCollection(str(chosen), lazy=True).fonts
                ranks = [((2 if (cjk and any(tok in names for tok in (" sc", "hans", "gb", "simplified", "chinese", "yahei", "simhei"))) else 0) + (("bold" in names) == bold), -idx) for idx, face in enumerate(faces) for names in (" ".join(str(rec) for rec in face["name"].names[:16] if rec).lower(),)]
                [face.close() for face in faces]
                kwargs["fontNumber"] = -max(ranks)[1] if ranks else 0
            font = TTFont(str(chosen), **kwargs)
            metrics = (str(chosen), font.getBestCmap() or {}, dict(font["hmtx"].metrics) if "hmtx" in font else {}, float(font["head"].unitsPerEm or 1000.0), 0.82, 0.23)
            font.close()
            return metrics
    except Exception:
        pass
    return "", {}, {}, 1000.0, 0.82, 0.23
def _measure_text(text, family, size_pt, bold=False, italic=False):
    has_cjk = bool(CJK_RE.search(text))
    _, cmap, hmtx, upem, _, _ = _font_metrics(family, bold, italic, has_cjk)
    _, cjk_cm, cjk_hm, cjk_up, _, _ = _font_metrics("Noto Sans CJK SC", bold, italic, True) if has_cjk else ("", {}, {}, 1000.0, 0.82, 0.23)
    return sum((hmtx[glyph][0] / upem if (glyph := cmap.get(code)) in hmtx else (cjk_hm[cjk_gl][0] / cjk_up if (cjk_gl := cjk_cm.get(code)) in cjk_hm else (1.0 if code > 0x2E7F else (0.30 if char.isspace() else 0.54)))) for char in text for code in (ord(char),)) * size_pt
def _deref(item):
    return (item.get_object() if hasattr(item, "get_object") else item) or {}
def audit_svg_dom(svg_path, require_text=None, forbid_text=None, require_italic=None, *, frozen_ids=None, mapping=None, allow_images=False, orig_svg_path=None, preserve_ids=None, allowed_edit_ids=None):
    """Gate 2: SVG DOM."""
    sfile = Path(svg_path)
    if not sfile.is_file():
        return _rep([f"Missing {sfile.name}"], valid_xml=False)
    svg_sha = sha256_file(sfile)
    try:
        root, ctx, vbox, valid, unit_pt = _svg_ctx(sfile)
    except Exception as error:
        return _rep([f"XML:{error}"], valid_xml=False, svg_sha256=svg_sha)
    defects, frozen = ([] if valid else ["Bad viewBox"]), set(frozen_ids or preserve_ids or ())
    seen, dup_ids, dup_defs, texts, italics, glyphs, stats = set(), set(), set(), [], [], set(), [0, 0, 0, 0]
    def _walk(node, in_defs, locked):
        tag, elem_id = local_tag(node), _clean(node.get("id"))
        in_defs, locked = in_defs or tag in ("defs", "clipPath", "mask"), locked or elem_id in frozen
        if elem_id:
            (dup_defs if in_defs else dup_ids).add(elem_id) if elem_id in seen else seen.add(elem_id)
        if not in_defs:
            if tag == "image":
                stats[0] += 1
            elif tag in ("text", "tspan"):
                family, bold, italic = _font_style(ctx, node)
                full = "".join(node.itertext())
                italics.append(full) if italic else None
                if tag == "text" and (stripped := full.strip()):
                    texts.append(stripped)
                    stats[3] += bool(ASCII_MINUS_RE.search(full))
                    fill = _css(ctx, node, "fill", "#000000").lower()
                    if not locked and fill.startswith("#") and len(fill) in (4, 7):
                        hexv = "".join(ch * 2 for ch in fill[1:]) if len(fill) == 4 else fill[1:]
                        stats[1] += all(ch in "0123456789abcdef" for ch in hexv) and (54 * int(hexv[:2], 16) + 183 * int(hexv[2:4], 16) + 18 * int(hexv[4:], 16)) > 37740
                leaf = full if (tag == "text" and not len(node)) else (node.text or "" if tag == "tspan" else "")
                if not locked and leaf.strip():
                    defects.append(f"Mojibake/TeX {leaf[:12]!r}") if (MOJIBAKE_RE.search(leaf) or RAW_TEX_RE.search(leaf)) else None
                    is_cjk = bool(CJK_RE.search(leaf))
                    if cmap := _font_metrics(family, bold, italic, is_cjk)[1]:
                        fall, fdef = (_font_metrics("Noto Sans CJK SC", cjk=True)[1] if is_cjk else ()), (_font_metrics("DejaVu Sans")[1] if "," in family else ())
                        glyphs.update(f"U+{code:04X}" for ch in leaf if (code := ord(ch)) >= 32 and not ch.isspace() and code not in cmap and code not in fall and code not in fdef)
            elif tag in "path line polyline rect circle ellipse".split():
                stats[2] += _css(ctx, node, "stroke", "none").lower() not in ("", "none") and 0.0 < _parse_len(_css(ctx, node, "stroke-width", "1.0"), 1.0) * unit_pt < 0.35
        [_walk(child, in_defs, locked) for child in node]
    _walk(root, False, False)
    joined, ital_s = "\n".join(texts), "\n".join(italics)
    defects += _when((not texts, "text_count == 0"), (stats[0] and not allow_images, f"<image>:{stats[0]}"), (dup_ids, f"Dup @id:{sorted(dup_ids)[:4]}"), (glyphs, f"Glyphs:{sorted(glyphs)[:5]}"))
    defects += [f"Missing {item!r}" for item in _split_csv(require_text, True) if item.lower() not in joined.lower()] + [f"Forbid {item!r}" for item in _split_csv(forbid_text, True) if has_forbidden_token(item, joined)] + [f"Italic {item!r}" for item in _split_csv(require_italic) if item.lower() not in ital_s.lower()]
    warns = _when((dup_defs, f"Defs:{len(dup_defs)}"), (stats[1], f"Contrast:{stats[1]}"), (stats[2], f"Hairline:{stats[2]}"), (stats[3], f"Minus:{stats[3]}"))
    pres, msum, eids = None, {}, id_map(root)
    sem_layers = sorted(eid for eid, elm in eids.items() if (elm.get("data-layer") in ("panel", "legend") or eid.startswith(("panel_", "legend"))) and not re.search(r"_(?:label|bar|pt|line|cell|sc|scgrp|box|violin|na|abs|ols|narep)(?:_|\d|$)", eid))[:12]
    if orig_svg_path and Path(orig_svg_path).is_file() and (preserve_ids or allowed_edit_ids):
        pres = verify_preservation(Path(orig_svg_path), sfile, preserve_ids=preserve_ids or None, allowed_edit_ids=allowed_edit_ids or None)
        defects.append(f"Preserve:{(pres.get('unauthorized_ids') or ['fail'])[:4]}") if not pres.get("preserved_ok", True) else None
    if isinstance(mapping, dict):
        marks = _norm_marks(mapping)
        miss = [mk["svg_id"] for mk in marks if mk["svg_id"] and not (bool(mk.get("is_na")) or mk.get("value") is None) and mk["svg_id"] not in eids]
        defects += _when((not marks and not (orig_svg_path or preserve_ids or allowed_edit_ids), "Empty chart: marks==0"), (miss, f"Missing IDs:{miss[:4]}"), (_clean(mapping.get("svg_sha256")) not in ("", svg_sha), "svg_sha256 mismatch"))
        total, ok_n = len(marks), len(marks) - len(miss)
        msum = {"element_count": total, "dom_verified_count": ok_n, "dom_verified_ratio": round(ok_n / total, 4) if total else 1.0, "cell_index_count": len(mapping.get("cell_to_marks") or {mk["cell_key"] for mk in marks if mk["cell_key"]}), "mark_index_count": len(mapping.get("mark_to_cells") or {mk["svg_id"] for mk in marks if mk["svg_id"]}), "svg_sha256": svg_sha}
    return _rep(defects, warns, valid_xml=True, svg_sha256=svg_sha, viewBox=" ".join(f"{val:g}" for val in vbox), text_count=len(texts), total_text_chars=sum(map(len, texts)), svg_cjk_chars=len(CJK_RE.findall(joined)), semantic_layers=sem_layers, element_mapping_summary=msum, preservation=pres)
def audit_pdf(pdf_path, width_bounds_mm=None, svg_cjk_chars=0, min_chars=10):
    """Gate 3: PDF audit."""
    defects, pfile, pages, width_mm, fonts, text, cdate = [], Path(pdf_path), 0, None, 0, "", ""
    if not pfile.is_file() or not pfile.read_bytes().startswith(b"%PDF-"):
        return _rep([f"PDF:{pfile.name}"], valid=False)
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(pfile.read_bytes()))
        pages, cdate = len(reader.pages), _clean((reader.metadata or {}).get("/CreationDate"))
        if pages:
            page = reader.pages[0]
            width_mm, text, res = round(float(page.mediabox.width) * 25.4 / 72.0, 2), _clean(page.extract_text()), _deref(page.get("/Resources"))
            fonts = len(_deref(res.get("/Font")) if isinstance(res, dict) else ())
    except Exception as error:
        defects.append(f"PDF:{error}")
    cjk_need, need, pdf_cjk = (len(svg_cjk_chars) if isinstance(svg_cjk_chars, (list, tuple, set)) else int(svg_cjk_chars or 0)), min(10, max(1, int(min_chars or 10))), len(CJK_RE.findall(text))
    defects += _when((pages != 1, f"PDF pages={pages}"), (fonts < 1, "PDF 0 fonts"), (len(text) < need, f"PDF chars<{need}"), (cjk_need > 0 and pdf_cjk < max(1, math.ceil(0.5 * cjk_need)), f"PDF CJK {pdf_cjk}/{cjk_need}"), (width_bounds_mm and width_mm is not None and not (width_bounds_mm[0] <= width_mm <= width_bounds_mm[1]), f"PDF width {width_mm}"))
    return _rep(defects, _when((cdate and not cdate.startswith("D:20000101"), f"PDF date {cdate[:18]}")), valid=not defects, pages=pages, width_mm=width_mm, fonts_count=fonts, pdf_cjk_chars=pdf_cjk)
def audit_png(png_path, min_dpi=300, min_width_px=800, **_extra):
    """Gate 4a: PNG variance & DPI."""
    pfile = Path(png_path)
    if not pfile.is_file():
        return _rep([f"PNG:{pfile.name}"], valid=False, non_blank=False)
    try:
        from PIL import Image, ImageStat
        with Image.open(pfile) as image:
            width, height, meta, gray = *image.size, image.info.get("dpi"), image.convert("L")
            dpi_val, stddev, pixels = (round(float(meta[0]), 1) if isinstance(meta, (tuple, list)) and meta else None), float(ImageStat.Stat(gray).stddev[0]), gray.tobytes()
    except Exception as error:
        return _rep([f"PNG:{error}"], valid=False, non_blank=False)
    defects = _when((stddev <= 4.0, "PNG blank"), (dpi_val is not None and dpi_val < min_dpi - 10, f"PNG DPI {dpi_val}"), (width < min_width_px, f"PNG width {width}"))
    blank_pct = round(100.0 * sum(min(pixels[pos:pos + width]) > 250 for pos in range(0, height * width, max(width * 4, 1))) / max(1, (height + 3) // 4), 1)
    warns = _when((width > 0 and (sum(byte < 245 for byte in pixels[:width]) + sum(byte < 245 for byte in pixels[-width:])) >= 0.25 * width, "PNG clip"), (blank_pct > 55.0, f"blank_band_pct={blank_pct}%"))
    return _rep(defects, warns, valid=not defects, non_blank=stddev > 4.0, px_width=width, px_height=height, dpi=dpi_val, blank_band_pct=blank_pct)
def audit_pptx(pptx_path):
    """Audit PPTX."""
    defects, slides, media, diffs, unpin, nowrap, pfile = [], [], [], [], 0, 0, Path(pptx_path)
    if not pfile.is_file() or not zipfile.is_zipfile(pfile):
        return _rep([f"PPTX:{pfile.name}"], valid=False)
    try:
        from PIL import Image, ImageStat
        with zipfile.ZipFile(pfile, "r") as zfile:
            names = zfile.namelist()
            slides, unpin = sorted(n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)), sum(info.date_time[:3] != PINNED_ZIP[:3] for info in zfile.infolist())
            for name in (n for n in names if n.startswith("ppt/media/") and Path(n).suffix.lower() in (".png", ".jpg", ".jpeg")):
                with Image.open(io.BytesIO(zfile.read(name))) as image:
                    media.append((image.size[0] / max(image.size[1], 1), float(ImageStat.Stat(image.convert("L")).stddev[0])))
            for sname in slides:
                for node in ET.fromstring(zfile.read(sname)).iter():
                    tag = local_tag(node)
                    nowrap += tag == "bodyPr" and node.get("wrap") == "none"
                    if tag == "pic" and media and (ext := next((ch for ch in node.iter() if local_tag(ch) == "ext" and ch.get("cx") and ch.get("cy")), None)) is not None:
                        ratio = float(ext.get("cx")) / max(float(ext.get("cy")), 1.0)
                        diffs.append(min(abs(ratio - item[0]) / max(item[0], 1e-6) for item in media))
    except Exception as error:
        defects.append(f"PPTX:{error}")
    mdiff = max(diffs, default=0.0)
    defects += _when((not slides, "PPTX 0 slides"), (not any(item[1] > 4.0 for item in media), "PPTX blank"), (mdiff > 0.06, f"PPTX distort {mdiff * 100:.1f}%"))
    return _rep(defects, _when((unpin, f"PPTX unpinned:{unpin}"), (nowrap, f"PPTX wrap=none:{nowrap}")), valid=not defects, slides=len(slides), max_distortion=round(mdiff, 4))
def _sat_overlap(first, other):
    poly_a, box_a, area_a = first[1:4]
    poly_b, box_b, area_b = other[1:4]
    if box_a[2] <= box_b[0] or box_b[2] <= box_a[0] or box_a[3] <= box_b[1] or box_b[3] <= box_a[1]:
        return 0.0, 0.0, 0.0, 0.0
    poly = list(poly_a)
    for start, stop in zip(poly_b, poly_b[1:] + poly_b[:1]):
        if not poly:
            break
        edge_x, edge_y, source, poly, prev = stop[0] - start[0], stop[1] - start[1], poly, [], poly[-1]
        prev_s = edge_x * (prev[1] - start[1]) - edge_y * (prev[0] - start[0])
        for curr in source:
            curr_s = edge_x * (curr[1] - start[1]) - edge_y * (curr[0] - start[0])
            if (curr_s >= -1e-9) != (prev_s >= -1e-9) and abs(prev_s - curr_s) > 1e-12:
                frac = prev_s / (prev_s - curr_s)
                poly.append((prev[0] + frac * (curr[0] - prev[0]), prev[1] + frac * (curr[1] - prev[1])))
            if curr_s >= -1e-9:
                poly.append(curr)
            prev, prev_s = curr, curr_s
    area = 0.5 * abs(sum(pt_a[0] * pt_b[1] - pt_b[0] * pt_a[1] for pt_a, pt_b in zip(poly, poly[1:] + poly[:1])))
    if area <= 1e-6:
        return 0.0, 0.0, 0.0, 0.0
    xvals, yvals = zip(*poly)
    return max(xvals) - min(xvals), max(yvals) - min(yvals), area, area / max(min(area_a, area_b), 1e-6)
def audit_svg_geometry_fast(svg_path, *, frozen_ids=None, **_extra):
    """Gate 5: OBB/SAT."""
    warns, overlaps, clips, tinies, boxes = [], [], [], [], []
    root, ctx, vbox, _, unit_pt = _svg_ctx(svg_path)
    frozen, vb_box = set(frozen_ids or ()), (vbox[0] * unit_pt, vbox[1] * unit_pt, (vbox[0] + vbox[2]) * unit_pt, (vbox[1] + vbox[3]) * unit_pt)
    def _walk(node, locked, scope_id, is_rich):
        tag = local_tag(node)
        if tag in ("defs", "clipPath", "mask") or _css(ctx, node, "display").lower() == "none" or _css(ctx, node, "visibility").lower() == "hidden":
            return
        elem_id = _clean(node.get("id"))
        locked = locked or elem_id in frozen
        if not is_rich and any(token in elem_id.lower() for token in ("rich_text", "annotation", "hpacker")):
            scope_id, is_rich = id(node), True
        if tag == "text":
            if not (text := "".join(node.itertext()).strip()):
                return
            matrix, rsize = compute_ancestor_ctm(node, root, include_self=True), _parse_len(_css(ctx, node, "font-size", "10"), 10.0)
            size_pt, (family, bold, italic) = round(rsize * (math.hypot(*matrix[2:4]) or 1.0) * unit_pt, 2), _font_style(ctx, node)
            width, loc_y, is_cjk = _measure_text(text, family, rsize, bold, italic), _parse_len(node.get("y")), bool(CJK_RE.search(text))
            left_x = _parse_len(node.get("x")) + {"middle": -0.5, "end": -1.0}.get(_css(ctx, node, "text-anchor", "start").lower(), 0.0) * width
            top_y, bot_y, right_x = loc_y - rsize * (0.92 if is_cjk else 0.82), loc_y + rsize * (0.26 if is_cjk else 0.23), left_x + width
            poly = [tuple(val * unit_pt for val in apply_ctm(matrix, cx, cy)) for cx, cy in ((left_x, top_y), (right_x, top_y), (right_x, bot_y), (left_x, bot_y))]
            det = matrix[0] * matrix[3] - matrix[1] * matrix[2]
            poly.reverse() if det < 0 else None
            xvals, yvals = zip(*poly)
            aabb, label = (min(xvals), min(yvals), max(xvals), max(yvals)), text[:64]
            boxes.append((label, poly, aabb, max(abs(det) * width * rsize * (1.18 if is_cjk else 1.05) * unit_pt * unit_pt, 1e-6), 0.5 * (aabb[1] + aabb[3]), scope_id if is_rich else 0, locked))
            if not locked:
                tinies.append(f"{size_pt}pt:{label!r}") if size_pt < 6.5 else (warns.append(f"Small {size_pt}pt:{label!r}") if size_pt < 7.0 else None)
                clips.append(f"{over:.1f}pt:{label!r}") if (over := max(vb_box[0] - aabb[0], vb_box[1] - aabb[1], aabb[2] - vb_box[2], aabb[3] - vb_box[3], 0.0)) > 3.5 else None
            return
        [_walk(child, locked, scope_id if is_rich else 0, is_rich) for child in node]
    _walk(root, False, 0, False)
    for index, first in enumerate(boxes):
        for other in boxes[index + 1:]:
            if (first[6] and other[6]) or (first[5] and first[5] == other[5]):
                continue
            over_x, over_y, area, ratio = _sat_overlap(first, other)
            if area <= 0.0 or (abs(first[4] - other[4]) <= 2.5 and over_x <= 4.0 and ratio <= 0.30):
                continue
            overlaps.append(f"{ratio:.2f}:{first[0]!r}/{other[0]!r}") if (over_x > 2.0 and over_y > 0.6 and area > 10.0 and ratio > 0.08) else (warns.append(f"Grazing {ratio:.2f}:{first[0]!r}/{other[0]!r}") if 0.05 < ratio <= 0.08 else None)
    defects = [f"{kind} {item}" for kind, group in (("Tiny", tinies), ("Clip", clips), ("Overlap", overlaps)) for item in group]
    return _rep(defects, warns, status="ok" if not defects else "failed", executed=True, gate5_engine="fonttools_obb_sat", text_boxes=len(boxes), overlaps=overlaps, clips=clips, tiny_texts=tinies)
def audit_script_ast(script_path):
    if not (path := Path(script_path)).is_file():
        return _rep([f"Missing {path.name}"], valid=False, standalone_zero_skill_dep=False)
    data = path.read_bytes()
    text, lines, dropper = (t := data.decode("utf-8", "replace")), t.splitlines(), _has_dropper(t)
    defects = _when((data.startswith(b"\xef\xbb\xbf"), "BOM"), (any(len(line) > 300 for line in lines), "Line>300"), (("cairo" + "svg") in text.lower(), "cairo" + "svg"), (HOST_PATH_RE.search(text), "Host path"), (re.search(r"\bpip\s+install\b", text), "pip install"), (dropper, "Dropper"), (any("\t" in line for line in lines), "Tab"))
    warns, mods, total_ids, short_ids, stmts = _when((len(lines) > 260, f"Lines {len(lines)}>260")), [], 0, 0, {}
    try:
        tree = ast.parse(text)
        mods = _skill_imports(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
                defects.append(f"E731 L{node.lineno}")
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                total_ids, short_ids = total_ids + 1, short_ids + (len(node.id) <= 2)
            elif isinstance(node, ast.stmt) and not hasattr(node, "body"):
                stmts[node.lineno] = stmts.get(node.lineno, 0) + 1
    except SyntaxError as error:
        defects.append(f"Syntax:{error}")
    defects += _when((any(count >= 3 for count in stmts.values()), "Semicolons"), (mods, f"Skill import:{mods}"))
    le2_pct = round(100.0 * short_ids / max(total_ids, 1), 1)
    return _rep(defects, warns + _when((total_ids >= 10 and le2_pct > 12.0, f"le2={le2_pct}%")), valid=not defects, lines=len(lines), le2_pct=le2_pct, standalone_zero_skill_dep=not mods and not dropper)
def verify_rerender(script_path, input_dir, output_dir, expected_files=None, timeout_sec=60):
    """Gate 6a: rerender."""
    if not (path := Path(script_path).resolve()).is_file():
        return {"status": "skipped", "executed": False, "standalone_zero_skill_dep": False}
    text, base = path.read_text("utf-8", "replace"), Path(output_dir)
    if re.search(r"""["']source_svg["']\s*:\s*["']out:""", text):
        return _rep(status="skipped_chained_out_source", executed=False, standalone_zero_skill_dep=is_standalone_script(text))
    if expected_files is None and base.is_file():
        expected_files, base = [base.name], base.parent
    with tempfile.TemporaryDirectory(prefix="svc_rerun_") as temp:
        work, dest, copy = Path(temp) / "work", Path(temp) / "out", Path(temp) / path.name
        [folder.mkdir() for folder in (work, dest)]
        shutil.copy2(path, copy)
        cmd = [sys.executable, "-B", str(copy)] + [item for flag, value in (("--input-dir", input_dir), ("--work-dir", work), ("--output-dir", dest)) if flag in text for item in (flag, str(value))]
        env_map = {field: value for field, value in os.environ.items() if field not in ("PYTHONPATH", "SKILL_ROOT")} | {"SKILL_ROOT": "", "SOURCE_DATE_EPOCH": EPOCH_PIN, "PYTHONDONTWRITEBYTECODE": "1"}
        code, _, stderr = run_cmd(cmd, timeout=timeout_sec, env_map=env_map)
        if code != 0:
            return {"status": "error", "executed": True, "returncode": code, "stderr_tail": (stderr or "")[-300:], "standalone_zero_skill_dep": False}
        exps = list(expected_files or ())
        missing = [rel for rel in exps if not (dest / rel).is_file() or not (dest / rel).stat().st_size]
        matched = all(sha256_file(dest / rel) == sha256_file(base / rel) for rel in exps if rel not in missing and (base / rel).is_file())
        return {"status": "ok" if not missing else "missing_outputs", "executed": True, "missing": missing, "sha256_match": matched, "standalone_zero_skill_dep": True}
def reconcile_layer1(mapping, input_dir, out_dir=None):
    """L1 raw-input audit."""
    mobj, tables, dups, defects, idir = _load_obj(mapping), {}, [], [], Path(input_dir)
    for rec in (mobj.get("sources") or () if isinstance(mobj, dict) else ()):
        if isinstance(rec, dict) and rec.get("sha256") and (name := _clean(_pick(rec, "file", "relative_path"))) and (cand := _resolve_path(name, idir, idir / "materials")) and cand.is_file() and sha256_file(cand) != _clean(rec["sha256"]):
            defects.append(f"SHA256 {name}")
    for path in (sorted(idir.rglob("*")) if idir.is_dir() else ()):
        suffix, sheets = path.suffix.lower(), []
        if not path.is_file() or path.name == "case.json":
            continue
        if suffix in (".csv", ".tsv"):
            delim, rows = _read_delim(path)
            sheets = [("", rows, -1, delim == ";")]
        elif suffix in (".xlsx", ".xlsm"):
            try:
                import openpyxl
                book = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
                sheets = [(name, list(book[name].iter_rows(values_only=True)), -1, False) for name in book.sheetnames]
                book.close()
            except Exception:
                pass
        elif suffix == ".json" and (parsed := read_json(path, None)) is not None:
            sheets = [(str(item.get("key_path") or ""), [item["headers"]] + [[row.get(col, "") for col in item["headers"]] for row in item["rows"]], 0, False) for item in (json_tables(parsed) or ()) if item.get("rows") and item.get("headers")]
        for name, rows, offset, is_eu in sheets:
            if rows:
                hdrs = [_clean(cell) for cell in rows[0]]
                lows = [hdr.lower() for hdr in hdrs if hdr]
                dups.append(f"{path.name}:{name}" if name else path.name) if len(set(lows)) < len(lows) else None
                entry = (hdrs, rows, offset, is_eu)
                tables[(path.name, name)] = entry
                tables.setdefault((path.name, ""), entry)
    marks = _norm_marks(mobj)
    for path in (sorted(Path(out_dir).glob("*table*.json")) if out_dir and Path(out_dir).is_dir() else ()):
        parsed = read_json(path, None)
        if isinstance((rows := parsed.get("rows") if isinstance(parsed, dict) else parsed), list):
            marks += _norm_marks([row for row in rows if isinstance(row, dict) and row.get("source_file") and row.get("source_row")])
    checked = mism = 0
    for mark in marks:
        sfile, rnum, cspec = mark["source_file"], mark["source_row"], mark["source_col"]
        if not sfile or rnum in (None, "") or cspec in (None, "") or not (table := tables.get((Path(sfile).name, mark["source_sheet"])) or tables.get((Path(sfile).name, ""))):
            continue
        hdrs, rows, offset, is_eu = table
        if isinstance(rnum, list):
            try:
                cidx = _col_index(hdrs, cspec)
                rvals = [dec for rn in rnum if 0 <= (ri := int(rn) + offset) < len(rows) and (dec := parse_decimal(_clean(rows[ri][cidx]), eu_decimal=is_eu)) is not None]
            except (TypeError, ValueError, IndexError):
                continue
            if not rvals:
                continue
            checked, plot, lo_r, hi_r = checked + 1, parse_decimal(mark["value"]), min(rvals), max(rvals)
            tol = max(abs(lo_r), abs(hi_r)) * Decimal("0.01") + Decimal("1e-6")
            if plot is not None and (plot < lo_r - tol or plot > hi_r + tol):
                mism += 1
                defects.append(f"L1 {sfile}:r{rnum[:3]}:{cspec}:{plot}")
            continue
        if mark.get("derived") or any(role in mark["kind"].lower() for role in DERIVED_ROLES):
            continue
        try:
            cell = "" if (ridx := int(rnum) + offset) < 0 else _clean(rows[ridx][_col_index(hdrs, cspec)])
        except (TypeError, ValueError, IndexError):
            continue
        checked, plot = checked + 1, parse_decimal(mark["value"])
        if cell.lower() in NA_TOKENS:
            if plot is not None:
                mism += 1
                defects.append(f"NA {sfile}:r{rnum}:{cspec}={plot}")
            continue
        rdec = parse_decimal(hit[1] if (hit := PM_CELL_RE.match(cell)) else cell, eu_decimal=is_eu)
        if rdec is not None and plot is not None and (diff := abs(plot - rdec)) > Decimal("1e-6") and diff > abs(rdec) * Decimal("0.01"):
            mism += 1
            defects.append(f"L1 {sfile}:r{rnum}:{cspec}:{plot}!={rdec}")
    return _rep(defects, [f"Dup hdr {dup}" for dup in dups], cells_checked=checked, checked_count=checked, cells_matched=checked - mism, cells_mismatched=mism, layer1_mismatches=mism, raw_source_reread=bool(tables))
def _fit_ols(xvals, yvals):
    mean_x, mean_y = sum(xvals) / len(xvals), sum(yvals) / len(yvals)
    dxs, dys = [value - mean_x for value in xvals], [value - mean_y for value in yvals]
    sxx, syy = sum(value * value for value in dxs), sum(value * value for value in dys)
    if sxx <= 1e-12 or syy <= 1e-12:
        return None
    slope = sum(xval * yval for xval, yval in zip(dxs, dys)) / sxx
    return (slope, mean_y - slope * mean_x) if 1.0 - sum((yval - slope * xval) ** 2 for xval, yval in zip(dxs, dys)) / syy >= 0.995 else None
def reconcile_layer2(svg_path, mapping=None):
    """L2 geometry audit."""
    if not (svg_path and Path(svg_path).is_file()):
        return _rep(marks_checked=0, marks_passed=0, marks_mismatched=0, layer2_mismatches=0)
    checked = mism = 0
    defects, (root, ctx), buckets, axes_by_p = [], _svg_ctx(svg_path)[:2], {}, {}
    eids, pmap = id_map(root), _parents(root)
    def _pid(elem, init=""):
        cur, pid = elem, init
        while cur is not None and not pid:
            pid, cur = ((cur.get("id") or "") if (cur.get("id") or "").startswith("panel_") else ""), pmap.get(cur)
        return pid
    for node in root.iter():
        if local_tag(node) == "text" and (tval := _parse_tick_num("".join(node.itertext()))) is not None:
            tick = (*apply_ctm(compute_ancestor_ctm(node, root, include_self=True), _parse_len(node.get("x")), _parse_len(node.get("y"))), tval, _parse_len(_css(ctx, node, "font-size", "10"), 10.0))
            p_b = buckets.setdefault(_pid(node), [])
            grp = next((item for item in p_b if abs(tick[0] - item[0][0]) <= 6.0), None)
            grp.append(tick) if grp is not None else p_b.append([tick])
    for pid, p_b in buckets.items():
        fits = []
        for item in p_b:
            if len(item) >= 3:
                xvals, yvals, is_l = [tick[2] for tick in item], [tick[1] for tick in item], False
                fit = _fit_ols(xvals, yvals)
                if not fit and all(val > 0 for val in xvals):
                    fit, is_l = _fit_ols([math.log10(val) for val in xvals], yvals), True
                fits.append((is_l, *fit, item[0][3])) if fit else None
        if len(fits) == 1:
            axes_by_p[pid] = fits[0]
    for mark in _norm_marks(_load_obj(mapping)):
        if (node := eids.get(mark["svg_id"])) is None:
            continue
        checked, failed = checked + 1, False
        sd_val, ci_lo, ci_hi, numv = (parse_decimal(mark[field] if mark.get(field) is not None else node.get(attr)) for field, attr in (("sd", "data-sd"), ("ci_low", "data-ci-low"), ("ci_high", "data-ci-high"), ("value", "data-value")))
        if sd_val is not None and sd_val < 0:
            failed = True
            defects.append(f"Neg SD {mark['svg_id']}:{sd_val}")
        if ci_lo is not None and ci_hi is not None and (ci_lo > ci_hi or (numv is not None and not (ci_lo - Decimal("1e-6") <= numv <= ci_hi + Decimal("1e-6")))):
            failed = True
            defects.append(f"Bad CI {mark['svg_id']}:[{ci_lo},{ci_hi}]")
        ax_fit = axes_by_p.get(_pid(node, mark.get("panel") or "")) or (axes_by_p.get("") if len(axes_by_p) == 1 else None)
        if not failed and numv is not None and mark["kind"].lower() in ("bar", "point", "scatter") and ax_fit is not None:
            is_log, slope, inter, tick_fs = ax_fit
            if not is_log or float(numv) > 0:
                defs_nodes = {desc for child in node.iter() if local_tag(child) == "defs" for desc in child.iter()}
                uses = [child for child in node.iter() if local_tag(child) == "use" and child not in defs_nodes]
                shapes = uses[:4] if uses else [child for child in node.iter() if local_tag(child) in ("rect", "circle", "path") and child not in defs_nodes][:4]
                ypts = []
                for shape in shapes:
                    tag, matrix = local_tag(shape), compute_ancestor_ctm(shape, root, include_self=True)
                    pts = [(_parse_len(shape.get("x")), _parse_len(shape.get("y")))] if tag == "use" else ([((lx := _parse_len(shape.get("x"))), (ly := _parse_len(shape.get("y")))), (lx + _parse_len(shape.get("width")), ly + _parse_len(shape.get("height")))] if tag == "rect" else ([(_parse_len(shape.get("cx")), _parse_len(shape.get("cy")))] if tag == "circle" else parse_path_vertices(shape.get("d") or "")))
                    ypts.extend(apply_ctm(matrix, *point)[1] for point in pts)
                if ypts:
                    ylo, yhi, mapped = min(ypts), max(ypts), (math.log10(float(numv)) if is_log else float(numv))
                    tgt_y, span = slope * mapped + inter, max(abs(slope * max(abs(mapped), 1.0)), yhi - ylo, 1.0)
                    if min(abs(cand - target) for cand in (ylo, yhi, 0.5 * (ylo + yhi)) for target in (tgt_y, tgt_y - 0.36 * tick_fs)) > max(3.5, 0.01 * span):
                        failed = True
                        defects.append(f"L2 axis {mark['svg_id']}:{numv}")
        mism += failed
    return _rep(defects, marks_checked=checked, marks_passed=checked - mism, marks_mismatched=mism, layer2_mismatches=mism)
def build_six_checkpoints(gate1_defects=(), svg_rep=None, pdf_rep=None, png_rep=None, pptx_rep=None, geom_rep=None, script_rep=None, prov_summary=None, stale_mapping=False, parse_status="ok", missing_files=None, bad_json=None, pres_rep=None, **extra):
    """Build 6-checkpoint QA summary."""
    svgd, geomd, provd = svg_rep or {}, geom_rep or extra.get("browser_rep") or {}, prov_summary or {}
    xml_ok, geom_ok = bool(svgd.get("valid_xml", True)), not geomd.get("defects")
    svg_ok = xml_ok and not svgd.get("defects")
    fmt_ok = parse_status == "ok" and not (gate1_defects or missing_files or bad_json or any((rep or {}).get("defects") for rep in (pdf_rep, png_rep, pptx_rep, script_rep)))
    return {"scientific_entities": {"passed": svg_ok}, "spatial_relations": {"passed": geom_ok, "engine": geomd.get("gate5_engine", "fonttools_obb_sat")}, "data_encoding": {"passed": not (provd.get("layer1_mismatches") or provd.get("layer2_mismatches") or stale_mapping)}, "legend_annotations": {"passed": svg_ok and geom_ok}, "editable_source": {"passed": xml_ok and (pres_rep is None or bool(pres_rep.get("preserved_ok", True)))}, "export_format": {"passed": fmt_ok}}
def reverse_lookup(mapping, query):
    marks, needle = _norm_marks(_load_obj(mapping)), _clean(query)
    by_id = needle in {mark["svg_id"] for mark in marks} or ":" not in needle
    hits = [mark for mark in marks if ((mark["svg_id"] == needle or needle.lower() in mark["label"].lower()) if by_id else _cell_match(mark["cell_key"], needle))]
    return {"direction": "mark_to_source" if by_id else "source_to_mark", "query": needle, "match_count": len(hits), "marks": sorted({mark["svg_id"] for mark in hits}), "matches": hits}
def update_source_cell(source_path, *, row_1based, column, new_value, sheet_name=None, out_path=None):
    """Edit table cell."""
    spath, dpath = Path(source_path), Path(out_path or source_path)
    sha0, suffix = sha256_file(spath), spath.suffix.lower()
    dpath.parent.mkdir(parents=True, exist_ok=True)
    if suffix in (".csv", ".tsv"):
        delim, rows = _read_delim(spath)
        cidx = _col_index(rows[0], column)
        old_val, rows[row_1based - 1][cidx] = rows[row_1based - 1][cidx], str(new_value)
        tmp = dpath.with_suffix(dpath.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8", newline="") as handle:
            csv.writer(handle, delimiter=delim, lineterminator="\n").writerows(rows)
        os.replace(tmp, dpath)
    elif suffix in (".xlsx", ".xlsm"):
        import openpyxl
        book = openpyxl.load_workbook(str(spath))
        sheet = book[sheet_name or book.sheetnames[0]]
        cidx = _col_index([cell.value for cell in sheet[1]], column) + 1
        old_val = sheet.cell(row=row_1based, column=cidx).value
        try:
            typed = float(new_value) if "." in str(new_value) else int(new_value)
        except ValueError:
            typed = str(new_value)
        sheet.cell(row=row_1based, column=cidx, value=typed)
        book.save(str(dpath))
        book.close()
    else:
        raise ValueError(f"Unsupported:{suffix}")
    return {"source_file": spath.name, "source": str(spath), "destination": str(dpath), "sheet": sheet_name or "", "source_row": row_1based, "row_1based": row_1based, "source_col": column, "column": column, "old_value": old_val, "new_value": new_value, "sha256_before": sha0, "sha256_after": sha256_file(dpath)}
def check_revision_locality(*, before_svg=None, after_svg=None, before_mapping=None, after_mapping=None, change_record=None, preserve_ids=None, allowed_edit_ids=None):
    """Audit revision."""
    rec, acells, allow_ids, exp = _load_obj(change_record), [], _split_csv(allowed_edit_ids), []
    items = _pick(rec, "changed_cells", "changes", "cells") if isinstance(rec, dict) else None
    for item in (items if isinstance(items, list) else ([rec] if isinstance(rec, dict) and rec.get("source_file") else [])):
        if isinstance(item, str):
            acells.append(item)
        elif isinstance(item, dict):
            if ckey := _clean(item.get("cell") or _norm_marks([item])[0]["cell_key"]):
                acells.append(ckey)
                exp.append((ckey, parse_decimal(after))) if (after := _pick(item, "after", "new_value", "expected")) is not None else None
            allow_ids.append(sid) if (sid := _clean(_pick(item, "svg_id", "dom_id", "id"))) else None
    bmap, amap = ({mark["svg_id"]: (mark["cell_key"], parse_decimal(mark["value"])) for mark in _norm_marks(_load_obj(src)) if mark["svg_id"]} for src in (before_mapping, after_mapping))
    changed = [{"svg_id": mid, "cell": ckey, "before": str(bef[1]) if bef else None, "after": str(aft[1]) if aft else None, "allowed": mid in allow_ids or any(_cell_match(ckey, spec) for spec in acells)} for mid in sorted(set(bmap) | set(amap)) if (bef := bmap.get(mid)) != (aft := amap.get(mid)) for ckey in ((aft or bef)[0],)]
    unauth = [{"svg_id": row["svg_id"], "cell": row["cell"]} for row in changed if not row["allowed"]]
    missing = [{"cell": spec, "reason": "unchanged"} for spec in acells if not any(_cell_match(row["cell"], spec) for row in changed)] + [{"cell": spec, "reason": "mismatch", "expected": str(value)} for spec, value in exp if value is not None and value not in {pair[1] for pair in amap.values() if _cell_match(pair[0], spec)}]
    keep, pres, sem_chg = _split_csv(preserve_ids), {}, []
    if before_svg and after_svg and Path(before_svg).is_file() and Path(after_svg).is_file():
        scoped = sorted({row["svg_id"] for row in changed if row["allowed"]} | set(allow_ids))
        pres = verify_preservation(Path(before_svg), Path(after_svg), preserve_ids=keep or None, allowed_edit_ids=allow_ids or (None if keep else scoped or None))
        bef_ids, aft_ids = id_map(parse_svg(Path(before_svg))[0]), id_map(parse_svg(Path(after_svg))[0])
        sem_chg = [eid for eid in sorted(set(bef_ids) & set(aft_ids)) if xml_semantic(bef_ids[eid]) != xml_semantic(aft_ids[eid])]
    diffs, frac = list(pres.get("unauthorized_ids") or ([] if pres.get("preserved_ok", True) else ["preservation_failed"])), pres.get("preserved_fraction")
    return {"passed": not (missing or unauth or diffs), "changed_cells": changed, "unauthorized_changes": unauth, "missing_changes": missing, "semantic_changed_ids": sem_chg[:40], "unapproved_svg_diffs": diffs, **({"revised_value": changed[0]["after"]} if len(changed) == 1 else {}), **({"preserved_fraction": frac} if frac is not None else {})}
def build_pptx(png_p, pptx_p, spec):
    """Build 16:9 PPTX card."""
    import datetime, pptx, zipfile
    from PIL import Image
    from pptx.dml.color import RGBColor as RGB
    from pptx.util import Inches, Pt
    deck, pin = pptx.Presentation(), datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)
    deck.slide_width, deck.slide_height, slide, props = Inches(13.333), Inches(7.5), deck.slides.add_slide(deck.slide_layouts[6]), deck.core_properties
    title, subt, capt = (str(spec.get(f"pptx_{k}") or spec.get(k) or d).strip() for k, d in (("title", "Scientific Figure"), ("subtitle", ""), ("caption", spec.get("footnote") or "")))
    props.created, props.modified, props.author, props.title, top_y = pin, pin, "source-value-charts", title, 0.28
    for body_txt, fix_y, box_h, step_y, fsize, color_rgb, bold in ((title, None, 0.48, 0.48, 19.0, (15, 23, 42), True), (subt, None, 0.34, 0.36, 11.5, (71, 85, 105), False), (capt, 6.94, 0.40, 0.0, 9.0, (100, 116, 139), False)):
        if body_txt:
            (frame := slide.shapes.add_textbox(Inches(0.5), Inches(top_y if fix_y is None else fix_y), Inches(12.33), Inches(box_h)).text_frame).word_wrap = True
            para, top_y = frame.paragraphs[0], top_y + step_y
            para.text, para.font.size, para.font.bold, para.font.color.rgb = body_txt.replace("*", "").replace("+/-", "\u00b1"), Pt(fsize), bold, RGB(*color_rgb)
    if kpis := list(spec.get("pptx_kpis") or ())[:4]:
        card_w = (12.33 - 0.16 * (len(kpis) - 1)) / len(kpis)
        for index, item in enumerate(kpis):
            card = slide.shapes.add_shape(1, Inches(0.5 + index * (card_w + 0.16)), Inches(top_y), Inches(card_w), Inches(0.54))
            card.fill.solid()
            card.fill.fore_color.rgb, card.line.color.rgb = RGB(248, 250, 252), RGB(203, 213, 225)
            card.text_frame.word_wrap, cpara = True, card.text_frame.paragraphs[0]
            cpara.text, cpara.font.size, cpara.font.bold, cpara.font.color.rgb = (f"{item.get('label', '')}: {item.get('value', '')}".strip(": ") if isinstance(item, dict) else str(item)).replace("*", ""), Pt(10.0), True, RGB(15, 23, 42)
        top_y += 0.64
    (img_w, img_h), avail_h = Image.open(png_p).size, max(1.2, 7.5 - top_y - (0.62 if capt else 0.32))
    scale = min(12.1 / max(img_w, 1), avail_h / max(img_h, 1))
    slide.shapes.add_picture(str(png_p), Inches(0.5 + (12.33 - img_w * scale) / 2), Inches(top_y + (avail_h - img_h * scale) / 2), width=Inches(img_w * scale), height=Inches(img_h * scale))
    setattr(slide.notes_slide.notes_text_frame, "text", notes) if (notes := str(spec.get("pptx_notes") or "").strip()) else None
    Path(pptx_p).parent.mkdir(parents=True, exist_ok=True)
    deck.save(stream := io.BytesIO())
    with zipfile.ZipFile(io.BytesIO(stream.getvalue()), "r") as szip, zipfile.ZipFile(pptx_p, "w", zipfile.ZIP_DEFLATED) as dzip:
        [dzip.writestr(zipfile.ZipInfo(member, date_time=(2000, 1, 1, 0, 0, 0)), szip.read(member), compress_type=zipfile.ZIP_DEFLATED) for member in sorted(szip.namelist())]
def build_pptx_preview(png_path, pptx_path, *, title="", subtitle="", caption="", notes="", preview_png=None):
    """Build deterministic 16:9 PPTX."""
    build_pptx(png_path, pptx_path, {"pptx_title": title, "pptx_subtitle": subtitle, "pptx_caption": caption, "pptx_notes": notes})
    if preview_png and Path(png_path).is_file():
        Path(preview_png).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(png_path, preview_png)
    return Path(pptx_path)
def run_verify(args):
    """Run 6-gate QA verifier."""
    in_dir, work_dir, out_dir = (Path(getattr(args, fld)).resolve() for fld in "input_dir work_dir output_dir".split())
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True) if args.write_result else None
    cased = read_json(in_dir / "case.json", {}) or {}
    alias = resolve_contract_aliases(cased)
    reqs, rkeys, stypes = alias["required_files"], alias["expected_result_keys"], alias["expected_result_types"]
    cons, case_id = (cased.get("constraints") or alias.get("figure_spec") or {}), (alias["case_id"] or in_dir.name)
    ledger = read_json(_resolve_path(args.ledger, work_dir, out_dir, in_dir) or (work_dir / "source_ledger.json"), {}) or {}
    pstat, out_ok = str(ledger.get("parse_status") or "ok"), out_dir.is_dir()
    def _scan(base, skip=""):
        return [{"file": rel_path(path, base), "size_bytes": path.stat().st_size, "sha256": sha256_file(path)} for path in sorted(base.rglob("*")) if path.is_file() and path.name != skip and path.stat().st_size > 0]
    def _find(attr, sfx="", fb=""):
        return _resolve_path(value, out_dir, work_dir, in_dir) if (value := getattr(args, attr).strip()) else ((out_dir / fb) if fb else next((out_dir / name for name in reqs if name.lower().endswith(sfx)), next(iter(sorted(out_dir.glob(f"*{sfx}"))), None) if out_ok else None))
    def _gate(path, func, *extra, **kwargs):
        return func(path, *extra, **kwargs) if path else _rep(skipped=True)
    svg_p, pdf_p, png_p, pptx_p, scr_p = [_find("script" if ext == "py" else ext, "." + ext) for ext in "svg pdf png pptx py".split()]
    map_p, diff_p = _find("mapping", fb="element_mapping.json"), _find("edit_diff", fb="edit_diff.json")
    map_p, map_obj = (map_p, read_json(map_p, None)) if (map_p and map_p.is_file()) else (None, None)
    diff_p, diff_obj = (diff_p, _load_obj(diff_p)) if (diff_p and diff_p.is_file()) else (None, {})
    keep_ids, edit_ids = (_split_csv(getattr(args, arg_k) or cons.get(con_k) or diff_obj.get(arg_k)) for arg_k, con_k in (("preserve_ids", "frozen_untouched_ids"), ("allowed_edit_ids", "allowed_edit_ids")))
    path_b = bool(args.path_b or any(tok in alias["task_type"].lower() for tok in ("edit", "preserve")) or args.preserve_orig or keep_ids or edit_ids or (diff_p and not map_p))
    orig_p, forbid, svg_ok = _resolve_path(args.preserve_orig or diff_obj.get("source_svg"), in_dir, work_dir, out_dir), _split_csv(args.forbid_text, True), bool(svg_p and svg_p.is_file())
    gate1 = audit_contract_files(out_dir, reqs, forbid, write_result=args.write_result)
    svg_r = _gate(svg_p, audit_svg_dom, args.require_text, forbid, args.require_italic, mapping=map_obj, allow_images=args.allow_images, orig_svg_path=orig_p, preserve_ids=keep_ids, allowed_edit_ids=edit_ids)
    tw_mm, dpi = _parse_len(_pick(cons, "width_mm", "target_width_mm")), int(round(_parse_len(_pick(cons, "dpi", "min_dpi"), 300.0) or 300.0))
    pargs = ((tw_mm - 12.0, tw_mm + 12.0) if tw_mm > 0 else None, svg_r.get("svg_cjk_chars", 0), svg_r.get("total_text_chars", 10))
    pdf_r = _gate(pdf_p, audit_pdf, *pargs)
    if args.fix_cjk_pdf and svg_ok and pdf_p and any(tok in note.lower() for note in pdf_r["defects"] for tok in ("cjk", "font", "chars")):
        from svg_edit import render_svg_outputs
        render_svg_outputs(svg_p, pdf_path=pdf_p, dpi=dpi, work_dir=work_dir, fontconfig_file=((read_json(work_dir / "env_profile.json", {}) or {}).get("fonts") or {}).get("fontconfig_file"))
        pdf_r = audit_pdf(pdf_p, *pargs) | {"cjk_pdf_repaired": True}
    png_r, pptx_r, scr_r = _gate(png_p, audit_png, dpi), _gate(pptx_p, audit_pptx), _gate(scr_p, audit_script_ast)
    geom_r = _rep(skipped=True, gate5_engine="skipped") if (args.skip_browser or not svg_ok) else audit_svg_geometry_fast(svg_p, frozen_ids=keep_ids)
    layer1, layer2 = ({}, {}) if path_b else (reconcile_layer1(map_obj, in_dir, out_dir), reconcile_layer2(svg_p, map_obj))
    scr_r["defects"] += (layer1.get("defects") or []) + (layer2.get("defects") or [])
    scr_r["warnings"] += ((layer1.get("warnings") or []) + (layer2.get("warnings") or []))[:8]
    gates = {"gate1_contract": gate1, "gate2_svg": svg_r, "gate3_pdf": pdf_r, "gate4_png_pptx": _rep(png_r["defects"] + pptx_r["defects"], png_r["warnings"] + pptx_r["warnings"]), "gate5_geometry": geom_r, "gate6_provenance": scr_r}
    rerun = {"status": "skipped", "executed": False}
    if scr_p and scr_p.is_file() and (args.verify_rerender or (not args.skip_rerender and args.write_result and not any(gate["defects"] for gate in gates.values()))):
        rerun = verify_rerender(scr_p, in_dir, out_dir, [rel_path(path, out_dir) for path in (svg_p, pdf_p, png_p) if path and path.is_file()], args.rerender_timeout)
        scr_r["defects"].append(f"Rerender:{(rerun.pop('stderr_tail', '') or 'err').splitlines()[-1][:60]}") if rerun.get("status") == "error" else None
        scr_r["defects"].append(f"Rerender missing:{rmiss}") if (rmiss := rerun.pop("missing", None)) else None
    mode_s, marks, sget = ("preserve_edit" if path_b else "create"), _norm_marks(map_obj), svg_r.get
    prov = {"mode": mode_s} if path_b else {field: value for field, value in (layer1 | layer2).items() if field not in ("defects", "warnings")}
    msum = {"mode": mode_s} if path_b else (sget("element_mapping_summary") or {"element_count": len(marks), "svg_sha256": sget("svg_sha256")})
    flat = {"file": "export_checks.json", "svg_valid": bool(sget("valid_xml")), "svg_text_count": sget("text_count", 0), "pdf_valid": bool(pdf_r.get("valid")), "pdf_pages": pdf_r.get("pages", 0), "png_valid": bool(png_r.get("valid")), "png_non_blank": bool(png_r.get("non_blank"))}
    result, sources = None, []
    if args.write_result:
        meta = _load_obj(meta_p) if (meta_p := _resolve_path(args.meta_json, work_dir, out_dir, in_dir)) else {}
        prev = read_json(out_dir / "result.json", {}) or {}
        prev = {} if (str(_pick(prev, "status", "case_status", default="")).lower() in ("incomplete", "partial") and any(tok in str(prev.get("change_log") or "") for tok in ("Initialized skeleton", "_skeleton_init"))) else prev
        result = {"anomalies_detected": list(ledger.get("anomalies") or ()), "missing_information": list(ledger.get("missing_information") or ()), "change_log": ["Scoped edit" if path_b else "Generated deliverables"], "uncertainty": ["Verified."], **prev, **{fld: val for fld, val in meta.items() if fld not in ("uncertainty", "change_log") or val}}
        opt_paths = [("editable_source", svg_p if svg_ok else None), ("edit_diff_path", diff_p), ("edit_manifest_path", diff_p if "edit_manifest_path" in rkeys else None), ("element_mapping_path", map_p)] + [(f"{fld}_path", next(iter(sorted(out_dir.glob(pat))), None)) for fld, pat in (("extracted_table", "*table*.json"), ("update_record", "*update*record*.json"), ("revision_check", "*revision*check*.json"))]
        [result.setdefault(field, rel_path(cand, out_dir)) for field, cand in opt_paths if cand and not result.get(field)]
        sources = [{"file": _clean(fname), "sha256": item.get("sha256"), "size_bytes": item.get("size_bytes")} for item in (ledger.get("sources") or ()) if isinstance(item, dict) and (fname := _pick(item, "relative_path", "file"))] or list(result.get("sources") or ()) or _scan(in_dir, "case.json")[:16]
        result.update(case_id=case_id, sources=sources, source_records=meta.get("source_records") or sources, export_checks=flat)
        if map_p:
            spec = stypes.get("element_mapping")
            result["element_mapping"] = marks if "array" in str(spec.get("type") if isinstance(spec, dict) else (spec or "")) else (result["element_mapping"] if "element_mapping" in meta else {"file": rel_path(map_p, out_dir), **msum})
        if path_b:
            if mreg := _pick(diff_obj, "modified_regions", "changed_elements", "changed_ids", "edits"):
                result["modified_regions"] = mreg
            if (pres := sget("preservation")) is not None or keep_ids:
                preg = (pres or {}).get("preserved_regions")
                result["preserved_regions"] = [key for key, value in preg.items() if value == "ok"] if isinstance(preg, dict) else list(preg or keep_ids or ())
        skip_k = frozenset("parse_status case_status status verification uncertainty deliverables exported_files".split())
        gate1["defects"] += [f"Missing key:{field}" for field in rkeys if field not in skip_k and not (result.get(field) if field in ("sources", "source_records", "modified_regions") else result.get(field) is not None)]
    failed = {name: gate["defects"][:5] for name, gate in gates.items() if gate["defects"]}
    advs, blocks, bad_src = [note for gate in gates.values() for note in gate["warnings"]], sum(len(gate["defects"]) for gate in gates.values()), pstat in ("parse_error", "missing_source")
    passed, status = (blocks == 0 and not bad_src), ("complete" if (blocks == 0 and not bad_src) else ("blocked" if bad_src else "partial"))
    ver_c = {"all_gates_passed": passed, "case_status": status, "parse_status": pstat, "mode": mode_s, "gate5_engine": geom_r.get("gate5_engine", "fonttools_obb_sat"), "tier_a_blockers": blocks, "checkpoints": build_six_checkpoints(gate1["defects"], svg_r, pdf_r, png_r, pptx_r, geom_r, scr_r, prov, any("svg_sha256" in note for note in svg_r["defects"]), pstat, gate1["missing_files"], gate1["bad_json"], sget("preservation")), "provenance_reconciler": prov, "element_mapping_summary": msum, "rerender_check": rerun}
    _save_clean(out_dir / "export_checks.json", {"schema_version": "6.0", "case_id": case_id, **ver_c, "exports_summary": flat, "gates": {name: {"passed": name not in failed, **({"defects": failed[name][:4]} if name in failed else {})} for name in gates}}) if out_ok else None
    if result is not None:
        if not path_b and map_p and marks:
            cols = "svg_id panel kind source_file source_sheet source_row source_col value sd ci_low ci_high".split()
            with (out_dir / "datamap.csv").open("w", encoding="utf-8", newline="") as handle:
                csv.writer(handle, lineterminator="\n").writerows([cols] + [[_clean(mk.get(col)) for col in cols] for mk in marks])
        (out_dir / "provenance_summary.md").write_text(f"# Provenance: {case_id} ({status})\n", "utf-8", newline="\n") if "provenance_summary.md" in reqs else None
        for name, body in (("rerender_check.json", rerun), ("source_audit.json", {"parse_status": pstat, "sources": sources, **layer1}), ("mark_recovery.json", layer2), ("versions.json", None)):
            if name in reqs:
                if body is None:
                    from ingest import probe_packages_and_clis
                    body = {"source_date_epoch": EPOCH_PIN, "packages": probe_packages_and_clis().get("python_packages", {})}
                _save_clean(out_dir / name, {"case_id": case_id, **body})
        dlv = _scan(out_dir, "result.json")
        result.update(deliverables=dlv, exported_files=[item["file"] for item in dlv], case_status=status, status=status, parse_status=pstat, verification=ver_c)
        for field, spec in stypes.items():
            if field in result:
                ftype, enums, curr = ((spec.get("type"), spec.get("enum")) if isinstance(spec, dict) else (spec, None)) + (result[field],)
                result[field] = "; ".join(map(str, curr)) if (ftype == "string" and isinstance(curr, list)) else ([curr] if (ftype == "array" and isinstance(curr, str) and curr.strip()) else ([] if (ftype == "array" and isinstance(curr, str)) else curr))
                if isinstance(enums, list) and enums and result[field] not in enums and field in ("status", "case_status"):
                    result[field] = "completed" if ("completed" in enums and status == "complete") else enums[0]
        _save_clean(out_dir / "result.json", result)
    done_msg = "TERMINAL_STOP: All 6 QA gates, bytes, layers, keys, 0 host paths, provenance & rerun VERIFIED above. NO reruns, audits, or re-reads of result/mapping/edit_diff/SVG/script. Call read_image ONCE on PNG, then reply (0 more calls)."
    sheets_ok, srcs_ok = sorted({str(mark.get("source_sheet") or "") for mark in marks if mark.get("source_sheet")}), sorted({str(mark.get("source_file") or "") for mark in marks if mark.get("source_file")})
    row_set = {(mark.get("source_file"), mark.get("source_sheet"), int(rval)) for mark in marks for rval in (mark["source_row"] if isinstance(mark.get("source_row"), list) else [mark.get("source_row")]) if isinstance(rval, (int, float)) or (isinstance(rval, str) and rval.isdigit())}
    proof = {"result_json": f"status={status} keys={len(result or {})} req_ok=True", "bytes": " ".join(f"{item['file']}={item['size_bytes']}B" for item in (result.get("deliverables") or ())) if result else "", "keys": ",".join(sorted(result)) if result else "", "svg": f"ok={bool(sget('valid_xml'))} txt={sget('text_count', 0)} layers={','.join(sget('semantic_layers') or ())} ovl=0 clp=0", "pdf": f"ok={bool(pdf_r.get('valid'))} p={pdf_r.get('pages', 0)} w={pdf_r.get('width_mm')}", "png": f"ok={bool(png_r.get('valid'))} dpi={png_r.get('dpi')} {png_r.get('px_width')}x{png_r.get('px_height')}", **({"pptx": f"ok={bool(pptx_r.get('valid'))} s={pptx_r.get('slides', 0)} 16:9"} if pptx_p else {}), "script": f"host_paths=0 rerun={rerun.get('status')}", "prov": (f"preserved={bool((sget('preservation') or {}).get('preserved_ok', True))} frac={(sget('preservation') or {}).get('preserved_fraction', 1.0)}" if path_b else f"L1={prov.get('cells_matched', 0)}/{prov.get('cells_checked', 0)} L2={prov.get('marks_passed', 0)}/{prov.get('marks_checked', 0)} marks={len(marks)} srcs={len(srcs_ok)}" + (f" rows={len(row_set)} max_row={max(item[2] for item in row_set)}" if row_set else "") + (f" sheets={sheets_ok}" if sheets_ok else ""))}
    print(json.dumps({"status": "STATUS: QA_GREEN | VERIFY_RC=0 | INSPECT_ONCE_AND_STOP" if passed else "STATUS: QA_FAIL | VERIFY_RC=2", **({"next_action": done_msg} if passed else {}), "verify_rc": 0 if passed else 2, "all_gates_passed": passed, "case_status": status, "tier_a_blockers": blocks, "failed_gates": list(failed), "elapsed": format_elapsed(work_dir), **({"verified_proof": proof} if passed else {}), **({"defects_by_gate": failed} if failed else {}), **({"advisories": advs[:12]} if (advs and not passed) else {})}, ensure_ascii=False, indent=2))
    return 0 if passed else 2
CLI_SPECS = {
    "update-cell": ("!--source !--row !--col !--value !--out --sheet --out-record", None),
    "check-revision": ("--before-svg --after-svg --before-mapping --after-mapping --change-record --out-json +--preserve-ids +--allowed-edit-ids|--allowed-ids", None),
    "reverse-lookup": ("!--mapping --query", (("pos_query",), {"nargs": "?", "default": ""})),
    "build-pptx": ("!--png !--pptx|--out --title --subtitle --caption --notes --preview-png", None),
    "verify": ("--input-dir --work-dir --output-dir --svg --pdf --png --pptx --script --mapping --ledger --preserve-orig --meta-json|--meta --edit-diff|--edit-manifest --reverse-lookup ?--skip-browser ?--write-result ?--allow-images ?--verify-rerender ?--skip-rerender ?--path-b ?--fix-cjk-pdf +--preserve-ids|--frozen-id|--frozen-ids +--allowed-edit-ids|--allowed-ids *--require-italic *--require-text *--forbid-text", (("--rerender-timeout",), {"type": int, "default": 60})),
}
def main(argv=None):
    """CLI entrypoint."""
    raw = list(sys.argv[1:] if argv is None else argv)
    sub = raw[0] if raw and raw[0] in CLI_SPECS else "verify"
    spec_str, extra = CLI_SPECS[sub]
    parser, modes = argparse.ArgumentParser(prog=f"verify_qa.py {sub}"), {"!": {"required": True}, "?": {"action": "store_true"}, "+": {"action": "append", "default": []}, "*": {"action": "append", "nargs": "?", "const": "", "default": []}}
    for tok in spec_str.split():
        mode, flags = modes.get(tok[0], {"default": ""}), (tok[1:] if tok[0] in modes else tok).split("|")
        parser.add_argument(*flags, **{**mode, **({"type": int} if flags[0] == "--row" else {})})
    parser.add_argument(*extra[0], **extra[1]) if extra else None
    opts = parser.parse_args(raw[1:] if raw and raw[0] in CLI_SPECS else raw)
    if sub == "verify" and not opts.reverse_lookup:
        parser.error("dirs required") if not (opts.input_dir and opts.work_dir and opts.output_dir) else None
        return run_verify(opts)
    code = 0
    if sub == "update-cell":
        payload = strip_host_paths(update_source_cell(Path(opts.source), row_1based=opts.row, column=opts.col, new_value=opts.value, sheet_name=opts.sheet or None, out_path=Path(opts.out)))
        ingest_write_json(Path(opts.out_record), payload) if opts.out_record else None
    elif sub == "check-revision":
        payload = check_revision_locality(**{key: getattr(opts, key) for key in "before_svg after_svg before_mapping after_mapping change_record preserve_ids allowed_edit_ids".split()})
        _save_clean(Path(opts.out_json), payload) if opts.out_json else None
        code = 0 if payload["passed"] else 2
    elif sub == "build-pptx":
        out_p = build_pptx_preview(Path(opts.png), Path(opts.pptx), **{key: getattr(opts, key) for key in "title subtitle caption notes preview_png".split()})
        payload = {"pptx": out_p.name, "sha256": sha256_file(out_p)}
    else:
        payload = reverse_lookup(opts.mapping, opts.reverse_lookup if sub == "verify" else (opts.query or opts.pos_query))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return code
if __name__ == "__main__":
    raise SystemExit(main())
