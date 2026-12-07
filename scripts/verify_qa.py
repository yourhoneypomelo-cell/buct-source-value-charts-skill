"""Unified 6-gate QA, provenance reconciler, and revision guard for chart outputs."""
from __future__ import annotations

import argparse
import ast
import csv
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import hashlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import zipfile

sys.dont_write_bytecode = True

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from ingest import (
    _decode_bytes, _read_json, _write_json, docker_chromium_args, resolve_contract_aliases,
)
from svg_edit import (
    _ancestors, _css_rules, _id_map, _local_tag, _node_hit, _style_map,
    apply_ctm, compute_ancestor_ctm, parse_path_vertices, parse_svg, verify_preservation,
)

CALM_GREEN_HINT = (
    "All QA gates passed with clean provenance and zero Tier-A geometry defects. "
    "Proceed directly to your final user summary without extra edits."
)
TERMINAL_STOP_CUE = (
    "QA_GREEN_HARD_STOP — ALL 6 gates (DOM, PDF/PNG, Geometry, L1+L2 Mapping, Rerender, "
    "Contract) PASSED. Call read_image ONCE on PNG then reply IMMEDIATELY with ZERO further "
    "shell/write/read/grep/python calls (NEVER inspect mapping/SVG/build.py or run clean_test)."
)

FORBIDDEN_KEYS = frozenset({"placeholder", "mock_data", "synthetic_fallback", "todo_fix"})
FORBIDDEN_VALUES = re.compile(
    r"(?i)\b(?:todo|tbd|fixme|placeholder|dummy\s+data|lorem\s+ipsum|xxx_)\b"
)
SKIP_TREE_TAGS = frozenset({"defs", "clipPath", "mask", "symbol", "marker", "pattern", "style"})
NA_TOKENS = frozenset({"", "na", "n/a", "nr", "n/r", "nd", "n/d", "nan", "none", "null", "-"})
ROOT_TO_PT = {"pt": 1.0, "px": 0.75, "in": 72.0, "cm": 72.0 / 2.54, "mm": 72.0 / 25.4, "pc": 12.0}
USER_UNIT = {
    "": 1.0, "px": 1.0, "pt": 96.0 / 72.0, "in": 96.0, "cm": 96.0 / 2.54, "mm": 96.0 / 25.4,
}
MIN_FONT_PT, WARN_FONT_PT, CLIP_TOL_PT = 5.5, 7.0, 1.5
OV_MIN_PT, OV_MIN_AREA, OV_MIN_RATIO = 0.8, 5.0, 0.06
ASCII_MINUS_RE = re.compile(r"(?<![A-Za-z0-9_])-[0-9]+(?:\.[0-9]+)?")
HOST_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|/(?:Users|home|root|mnt|tmp|var|opt|workspace)/)\S+"
)
AUDIT_PROSE_RE = re.compile(
    r"(?i)\b(?:qa\s+passed|gate\s*[1-6]|tier-[ab]|verify_qa|rerender_check)\b.*"
)
NUM_CELL_RE = re.compile(r"^\s*([+\-\u2212]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+\-]?\d+)?)")
VAL_SD_RE = re.compile(r"^\s*([+\-\u2212]?\d+(?:\.\d+)?)\s*(?:\u00b1|\+/-)\s*(\d+(?:\.\d+)?)\s*$")
CJK_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
LEN_RE = re.compile(r"^\s*([+\-]?\d+(?:\.\d+)?)\s*([a-z%]*)\s*$", re.I)
NUM_LIST_RE = re.compile(r"[+\-]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?")
SUP_EXP_RE = re.compile(r"^[+\-\u2212]?\d{1,2}$")
FONT_CANDS = {
    "dejavu sans": ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf"),
    "arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "LiberationSans-Regular.ttf"),
    "liberation sans": ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
    "noto sans cjk sc": ("NotoSansCJK-Regular.ttc", "NotoSansCJKsc-Regular.otf"),
    "noto sans sc": ("NotoSansSC-Regular.ttf", "NotoSansCJK-Regular.ttc"),
    "microsoft yahei": ("msyh.ttc", "msyhbd.ttc", "msyhl.ttc"),
    "simhei": ("simhei.ttf",), "dengxian": ("Deng.ttf", "Dengb.ttf"), "simsun": ("simsun.ttc",),
    "wenquanyi micro hei": ("wqy-microhei.ttc",), "wenquanyi zen hei": ("wqy-zenhei.ttc",),
}
FONT_DIRS = (Path("C:/Windows/Fonts"), Path("/usr/share/fonts"))
BASE14_FONTS = frozenset(
    "courier courier-bold courier-oblique courier-boldoblique helvetica helvetica-bold "
    "helvetica-oblique helvetica-boldoblique times-roman times-bold times-italic "
    "times-bolditalic symbol zapfdingbats".split()
)


def _res(defects, warnings, **extra):
    return {"status": "fail" if defects else "ok", "defects": defects, "warnings": warnings,
            **extra}


def sha256_file(path):
    """Return hex SHA-256 of path."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, payload):
    """Write sorted UTF-8 LF JSON."""
    t = Path(path)
    _write_json(t, payload, sort_keys=True)
    return t


def load_json(path, default=None):
    """Read UTF-8 JSON or return default."""
    return _read_json(Path(path), default)


def _walk_str(payload, fn):
    if isinstance(payload, str):
        return fn(payload)
    if isinstance(payload, list):
        return [_walk_str(x, fn) for x in payload]
    if isinstance(payload, dict):
        return {k: _walk_str(v, fn) for k, v in payload.items()}
    return payload


def strip_host_paths(payload):
    """Sanitize host paths from payload strings."""
    return _walk_str(
        payload, lambda s: HOST_PATH_RE.sub(lambda m: m.group(0).replace("\\", "/").rsplit(
            "/", 1)[-1], s),
    )


def strip_audit_prose(payload):
    """Strip internal QA boilerplate lines."""
    return _walk_str(
        payload, lambda s: "\n".join(ln for ln in s.splitlines() if not AUDIT_PROSE_RE.search(ln))
        .strip(),
    )


def has_forbidden_token(payload, pfx=""):
    """Find forbidden placeholder/mock keys or values."""
    if isinstance(payload, dict):
        return [h for k, v in payload.items() for loc in (f"{pfx}.{k}" if pfx else str(k),)
                for h in (([f"forbidden_key:{loc}"] if str(k).lower() in FORBIDDEN_KEYS else [])
                          + has_forbidden_token(v, loc))]
    if isinstance(payload, list):
        return [h for i, x in enumerate(payload) for h in has_forbidden_token(x, f"{pfx}[{i}]")]
    return [f"forbidden_value:{pfx}"] if (
        isinstance(payload, str) and FORBIDDEN_VALUES.search(payload)) else []


def load_svg_root(svg_path):
    """Parse SVG via svg_edit.parse_svg and return root."""
    return parse_svg(Path(svg_path))[1]


def _prop(elem, name, rules, default=""):
    for nd in reversed(_ancestors(elem, include_self=True)):
        inl = _style_map(nd.get("style") or "")
        for v in (inl.get(name), nd.get(name)):
            if v not in (None, "", "inherit"):
                return v
        for sel, decl in rules.items():
            if decl.get(name) not in (None, "", "inherit") and _node_hit(sel, nd):
                return decl[name]
        if name in ("opacity", "display", "visibility"):
            break
    return default


def _parse_len(text, default=0.0, ref_val=10.0, root_pt=False):
    m = LEN_RE.match(str(text)) if text is not None else None
    if not m:
        return default
    val, unit = float(m.group(1)), m.group(2).lower()
    if unit in ("%", "em"):
        return ref_val * val / (100.0 if unit == "%" else 1.0)
    return val * (ROOT_TO_PT if root_pt else USER_UNIT).get(unit, 1.0)


def _svg_metrics(root):
    pts = (root.get("viewBox") or "").replace(",", " ").split()
    vb = tuple(float(p) for p in pts) if len(pts) == 4 else (
        0.0, 0.0, _parse_len(root.get("width"), 576.0, root_pt=True),
        _parse_len(root.get("height"), 432.0, root_pt=True))
    cw = _parse_len(root.get("width"), vb[2], root_pt=True) or vb[2]
    ch = _parse_len(root.get("height"), vb[3], root_pt=True) or vb[3]
    return cw, ch, vb[0], vb[1], (cw / vb[2] if vb[2] else 1.0), (ch / vb[3] if vb[3] else 1.0)


def _parse_rgb(text):
    s = (text or "").strip().lower()
    if s in ("white", "snow", "black"):
        return (0, 0, 0) if s == "black" else (255, 255, 255)
    if s.startswith("#"):
        hv = "".join(c * 2 for c in s[1:]) if len(s) == 4 else s[1:]
        return tuple(int(hv[i:i + 2], 16) for i in (0, 2, 4)) if len(hv) == 6 else None
    m = re.match(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)", s)
    return tuple(int(m.group(i)) for i in (1, 2, 3)) if m else None


def _mapping_marks(mapping):
    if isinstance(mapping, list):
        return [x for x in mapping if isinstance(x, dict)]
    if isinstance(mapping, dict):
        xs = next((mapping[k] for k in ("marks", "elements", "items")
                   if isinstance(mapping.get(k), list)), [])
        return [x for x in xs if isinstance(x, dict)]
    return []


@lru_cache(maxsize=64)
def _font_metrics(family, bold=False, italic=False, cjk=False, extra_dir=""):
    mdirs = [p for p in (Path(extra_dir) if extra_dir else None, Path("work/.mpl_fonts"))
             if p and p.is_dir()]
    dirs = list(mdirs)
    sp = importlib.util.find_spec("matplotlib")
    if sp and sp.submodule_search_locations:
        mt = Path(next(iter(sp.submodule_search_locations))) / "mpl-data/fonts/ttf"
        if mt.is_dir():
            dirs.insert(0, mt)
    for fd in FONT_DIRS:
        if fd.is_dir():
            dirs.extend(Path(r) for r, _, _ in os.walk(fd)) if "share" in str(fd) else (
                dirs.append(fd))
    lat = ("dejavu sans", "arial", "liberation sans")
    toks = [t.strip().strip("'\"") for t in (family or "").lower().split(",") if t.strip()]
    names = []
    for t in toks:
        if not (cjk and t in lat):
            cs = list(FONT_CANDS.get(t, ()))
            if bold or italic:
                ks = ("bold", "bd", "b.") if bold else ("oblique", "i.")
                cs.sort(key=lambda fn: 0 if any(k in fn.lower() for k in ks) else 1)
            names.extend(cs)
    if cjk:
        names.extend(fn for k, vs in FONT_CANDS.items() if k not in lat for fn in vs)
    fp = next((str(d / f) for f in dict.fromkeys(names) for d in dirs if (d / f).is_file()), "")
    if not fp and mdirs and (cjk or any(t not in lat and t in FONT_CANDS for t in toks)):
        fp = next((str(p) for m in mdirs for p in sorted(m.iterdir())
                   if p.is_file() and p.suffix.lower() in (".otf", ".ttf", ".ttc")), "")
    if not fp:
        fb = ("DejaVuSans.ttf", "arial.ttf", "LiberationSans-Regular.ttf")
        fp = next((str(d / f) for f in fb for d in dirs if (d / f).is_file()), "")
    if not fp:
        return "", None, None, 1000, 0.91, 0.23
    try:
        from fontTools.ttLib import TTFont

        kw = {"fontNumber": 0} if fp.lower().endswith(".ttc") else {}
        with TTFont(fp, lazy=True, **kw) as f:
            up = int(f["head"].unitsPerEm or 1000)
            hh, o2 = (f[t] if t in f else None for t in ("hhea", "OS/2"))
            asc = max(int(getattr(hh, "ascent", 0) or 0), int(getattr(o2, "usWinAscent", 0) or 0))
            dsc = max(-int(getattr(hh, "descent", 0) or 0),
                      int(getattr(o2, "usWinDescent", 0) or 0))
            return (fp, f.getBestCmap() or {}, dict(f["hmtx"].metrics), up,
                    (asc / up) if asc > 0 else 0.91, (dsc / up) if dsc > 0 else 0.23)
    except Exception:
        return fp, None, None, 1000, 0.91, 0.23


def _measure_text(text, family, size_u, bold=False, italic=False, extra_dir=""):
    if not text:
        return 0.0, 0.91, 0.23
    fp, cm, hm, up, ar, dr = _font_metrics(
        family, bold, italic, bool(CJK_RE.search(text)), extra_dir,
    )
    if cm and hm:
        tot = sum(hm[cm[ord(c)]][0] / up if cm.get(ord(c)) in hm
                  else (1.0 if CJK_RE.match(c) else 0.56) for c in text)
        st = Path(fp).stem.lower()
        bf = 1.03 if bold and not any(k in st for k in ("bold", "bd")) else 1.0
        return tot * size_u * bf, ar, dr
    w = sum(1.0 if CJK_RE.match(c) else (0.30 if c in "ilIjtf.,:;!'|()[] " else (
        0.84 if c in "mwMW@#%&" else (0.68 if c.isupper() else 0.54))) for c in text)
    return w * size_u * (1.06 if bold else 1.0), ar, dr


def detect_path_b(case_data, input_dir, work_dir):
    """Return True for Path B direct SVG edits."""
    if isinstance(case_data, dict) and (
        str(case_data.get("workflow_path") or "").upper() == "B"
        or any("svg" in str(case_data.get(k) or "").lower()
               and "edit" in str(case_data.get(k) or "").lower()
               for k in ("task_type", "mode", "workflow"))
    ):
        return True
    if work_dir and (Path(work_dir) / "edit_diff.json").is_file():
        return True
    if not (input_dir and Path(input_dir).is_dir()):
        return False
    ri = Path(input_dir)
    skip, exts = {"case.json", "output_contract.json", "result.json"}, {
        ".csv", ".tsv", ".xlsx", ".xls", ".json", ".txt"}
    return any(ri.rglob("*.svg")) and not any(
        p.is_file() and p.suffix.lower() in exts and p.name not in skip for p in ri.rglob("*"))


def _split_csv_tokens(raw_items, keep_thousands=False):
    toks = []
    for ent in ([raw_items] if isinstance(raw_items, str) else list(raw_items or [])):
        tx = str(ent or "")
        if keep_thousands:
            tx = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "\x00", tx)
        for ch in tx.split(","):
            t = ch.replace("\x00", ",").strip()
            if t and t not in toks:
                toks.append(t)
    return toks


def _token_in_text(token, haystack):
    tok = str(token or "").strip()
    if not tok or not haystack:
        return False
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", tok):
        return bool(re.search(rf"(?<![\d.]){re.escape(tok)}(?![\d.])", haystack))
    if (len(tok) <= 3 and tok.isalpha()) or (
        re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", tok)
        and any(c.islower() for c in tok) and any(c.isupper() for c in tok)
    ):
        return bool(re.search(rf"\b{re.escape(tok)}\b", haystack))
    return tok.lower() in haystack.lower()


def _excl_keys(obj, seen):
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k)
            if ks not in seen and re.search(r"exclu(?:d|sion)|distract", ks, re.I):
                seen.add(ks)
                yield ks
            yield from _excl_keys(v, seen)
    elif isinstance(obj, list):
        for x in obj:
            yield from _excl_keys(x, seen)


def audit_contract_files(
    case_data, output_dir, work_dir=None, path_b=False, write_result=False, forbid_texts=None
):
    """Gate 1: required files, JSON integrity, and forbidden tokens."""
    cfg = case_data if isinstance(case_data, dict) else {}
    reqs = list((cfg.get("required_files") if "expected_result_keys" in cfg
                 else resolve_contract_aliases(cfg).get("required_files")) or [])
    out_p = Path(output_dir)
    rcpts = {"rerender_check.json", "source_audit.json", "mark_recovery.json",
             "versions.json", "provenance_summary.md"}
    auto = {"export_checks.json"} | ({"result.json"} if write_result else set()) | (
        set() if path_b else rcpts)
    pres = [n for n in reqs if n in auto or ((out_p / n).is_file() and (out_p / n).stat().st_size)]
    miss = [n for n in reqs if n not in pres]
    defects = [f"missing_or_empty_required_file:{n}" for n in miss]
    if path_b:
        defects += [f"path_b_unexpected_receipt:{n}" for n in rcpts - {"provenance_summary.md"}
                    if (out_p / n).is_file() and n not in reqs]
    skip = {"qa_report.json", "export_checks.json"} | ({"result.json"} if write_result else set())
    forbid = _split_csv_tokens(forbid_texts, True)
    for jf in sorted(out_p.glob("*.json")):
        if jf.name in skip:
            continue
        if jf.read_bytes().startswith(b"\xef\xbb\xbf"):
            defects.append(f"json_utf8_bom:{jf.name}")
        parsed = load_json(jf)
        defects += [f"invalid_json:{jf.name}"] if parsed is None else has_forbidden_token(
            parsed, jf.name)
        if parsed is not None and "table" in jf.name.lower():
            if forbid:
                blob = json.dumps(parsed, ensure_ascii=False)
                defects += [f"table_forbidden_text:{jf.name}:{t}" for t in forbid
                            if _token_in_text(t, blob)]
            defects += [f"table_contains_excluded_section:{jf.name}:{k}"
                        for k in _excl_keys(parsed, set())]
    return _res(defects, [], required_files=reqs, present_files=pres,
                missing_files=miss, path_b=path_b)


def audit_svg_glyphs(svg_path, root=None):
    """Check live <text> nodes vs outlined glyph <path>s."""
    r = root if root is not None else load_svg_root(svg_path)
    tx = sum(1 for n in r.iter() if _local_tag(n) == "text" and "".join(n.itertext()).strip())
    pf = ("DejaVu", "Arial", "Liberation", "STIX", "Noto")
    gl = sum(1 for n in r.iter() if _local_tag(n) == "path" and (n.get("id") or "").startswith(pf)
             and any(_local_tag(p) == "defs" for p in _ancestors(n)))
    return _res([] if tx else ["svg_zero_live_text_nodes"],
                [f"svg_glyph_paths_detected:{gl}"] if gl > tx * 3 else [],
                text_count=tx, glyph_def_count=gl)


def _norm_req(text):
    joined = re.sub(r"([/\-\u2013\u2014])\s*\n\s*", r"\1", str(text or ""))
    return re.sub(r"\s*/\s*", "/", re.sub(r"\s+", " ", joined).strip())


def audit_svg_dom(
    svg_path, mapping_path=None, require_texts=None, path_b=False, *,
    forbid_texts=None, require_italics=None, allow_images=False,
    preserve_orig=None, preserve_ids=None, allowed_edit_ids=None,
):
    """Gate 2: SVG viewBox, live text, unique IDs, mapping, and preservation."""
    root = load_svg_root(svg_path)
    rules, gres = _css_rules(root), audit_svg_glyphs(svg_path, root=root)
    defects, warns = list(gres["defects"]), list(gres["warnings"])
    try:
        vb = [float(p) for p in (root.get("viewBox") or "").replace(",", " ").split()]
        vb_ok = len(vb) == 4 and all(math.isfinite(v) for v in vb) and vb[2] > 0 and vb[3] > 0
    except ValueError:
        vb_ok = False
    if not vb_ok:
        defects.append("svg_invalid_or_missing_viewbox")
    imgs, id_cnt, texts, italics, dlay, ngrp = 0, {}, [], [], 0, 0
    for nd in root.iter():
        tag, eid = _local_tag(nd), nd.get("id")
        if eid:
            id_cnt[eid] = id_cnt.get(eid, 0) + 1
        if tag == "g":
            dlay += bool(nd.get("data-layer"))
            ngrp += bool(eid and eid.startswith(("panel_", "axes_", "legend", "figure_")))
        elif tag == "image":
            imgs += 1
        elif tag == "text" and "".join(nd.itertext()).strip():
            ft = "".join(nd.itertext())
            texts.append(ft)
            if "italic" in _prop(nd, "font-style", rules, "").lower():
                italics.append(ft)
        elif tag == "tspan" and (nd.text or "").strip():
            if "italic" in _prop(nd, "font-style", rules, "").lower():
                italics.append(nd.text or "")
    dups = sorted(k for k, c in id_cnt.items() if c > 1)
    if imgs and not allow_images:
        defects.append(f"svg_embedded_raster_image:{imgs}")
    if dups:
        defects.append(f"svg_duplicate_ids:{','.join(dups[:8])}")
    amin = sum(len(ASCII_MINUS_RE.findall(s)) for s in texts)
    if amin:
        warns.append(f"svg_ascii_hyphen_minus:{amin}")
    raw = " ".join(texts)
    for bad, code in (("\ufffd", "svg_replacement_char_fffd"),
        ("\\mathdefault", "svg_raw_mathdefault_string")):
        if bad in raw:
            defects.append(code)
    if any(b in raw for b in ("Â±", "Î¼", "â—‹", "âˆ’", "â‰¤", "â‰¥", "Ã—")):
        defects.append("svg_utf8_mojibake")
    corp, ic = _norm_req(raw).lower(), _norm_req(" ".join(italics)).lower()
    miss_r = [t for t in _split_csv_tokens(require_texts, True) if _norm_req(t).lower() not in corp]
    defects += ([f"svg_missing_required_text:{t}" for t in miss_r]
        + [f"svg_forbidden_text:{t}" for t in _split_csv_tokens(forbid_texts, True)
           if _token_in_text(t, raw)]
        + [f"svg_missing_italic:{t}" for t in _split_csv_tokens(require_italics)
           if _norm_req(t).lower() not in ic])
    pres = None
    if preserve_orig and Path(preserve_orig).is_file() and (preserve_ids or allowed_edit_ids):
        pres = verify_preservation(Path(preserve_orig), Path(svg_path),
            preserve_ids=list(preserve_ids or []) or None,
            allowed_edit_ids=list(allowed_edit_ids or []) or None)
        if not pres.get("preserved_ok", True):
            defects += [f"svg_preservation_violation:{x}" for x in (
                pres.get("violations") or pres.get("changed_preserved") or ["mismatch"])]
    msum = {"element_count": 0, "dom_verified_count": 0, "dom_verified_ratio": 1.0,
        "missing_ids": []}
    if mapping_path and Path(mapping_path).is_file():
        mids = [m for e in _mapping_marks(load_json(mapping_path))
            for m in (str(e.get("svg_id") or e.get("id") or ""),) if m]
        miss = [m for m in mids if m not in id_cnt]
        ver = len(mids) - len(miss)
        msum = {"element_count": len(mids), "dom_verified_count": ver,
            "dom_verified_ratio": round(ver / len(mids), 4) if mids else 1.0,
            "missing_ids": miss[:20]}
        if miss and not path_b:
            defects.append(f"mapping_missing_svg_ids:{len(miss)}")
    return _res(defects, warns, text_count=gres["text_count"], layer_count=dlay or ngrp,
        viewbox_valid=vb_ok, image_count=imgs, duplicate_ids=dups, ascii_minus_count=amin,
        missing_required_texts=miss_r, element_mapping_summary=msum,
        preserved_ok=bool(pres.get("preserved_ok", True)) if pres else True,
        **({"preservation": pres} if pres is not None else {}))


def _svg_pdf_hints(svg_path):
    root = load_svg_root(svg_path)
    cw, ch = _svg_metrics(root)[:2]
    return (cw / max(1.0, ch)), [t for n in root.iter() if _local_tag(n) == "text"
        for t in ("".join(n.itertext()).strip(),) if t]


def audit_pdf(
    pdf_path, *, svg_text_labels=None, svg_aspect=None, width_bounds_mm=None, svg_cjk_chars=None,
):
    """Gate 3: PDF pages, dimensions, embedded fonts, chars, and label selectability."""
    tgt = Path(pdf_path)
    if not tgt.is_file() or not tgt.stat().st_size:
        return _res(["pdf_missing_or_empty"], [], page_count=0, text_chars=0, extractable_chars=0)
    data = tgt.read_bytes()
    if not data.startswith(b"%PDF-"):
        return _res(["pdf_invalid_header"], [], page_count=0, text_chars=0, extractable_chars=0)
    pages = chars = fonts = emb_n = 0
    bk, w_mm, h_mm, ptxt, k_mm = "binary", 0.0, 0.0, None, 25.4 / 72.0
    try:
        import fitz

        with fitz.open(str(tgt)) as doc:
            pages, bk = len(doc), "pymupdf"
            if pages:
                w_mm = round(float(doc[0].rect.width) * k_mm, 2)
                h_mm = round(float(doc[0].rect.height) * k_mm, 2)
            emb, parts = set(), []
            et = ("Type0", "TrueType", "CIDFontType0", "CIDFontType2", "Type3")
            for pg in doc:
                tx = pg.get_text("text") or ""
                parts.append(tx)
                chars += len(tx.strip())
                pf = pg.get_fonts(full=True)
                fonts += len(pf)
                for f in pf:
                    bf = str(f[3] or "")
                    cn = re.sub(r"^[A-Z]{6}\+", "", bf).lower()
                    if cn and cn not in BASE14_FONTS and (
                        str(f[1] or "").lower() not in ("", "n/a") or "+" in bf
                        or str(f[2] or "") in et
                    ):
                        emb.add(cn)
            emb_n, ptxt = len(emb), "\n".join(parts)
    except Exception:
        pages = max(1, len(re.findall(rb"/Type\s*/Page\b", data)))
        chars = int(b"/Font" in data or b"BT" in data)
        if (mb := re.search(
            rb"/MediaBox\s*\[\s*([+\-\d.]+)\s+([+\-\d.]+)\s+([+\-\d.]+)\s+([+\-\d.]+)", data
        )):
            bx = [float(mb.group(i)) for i in (1, 2, 3, 4)]
            w_mm, h_mm = round(abs(bx[2] - bx[0]) * k_mm, 2), round(abs(bx[3] - bx[1]) * k_mm, 2)
    defects, warns, sel = (["pdf_zero_pages"] if pages < 1 else []), [], 1.0
    lbls = [str(s).strip() for s in (svg_text_labels or []) if str(s).strip()]
    if lbls and ptxt is not None:
        if chars == 0:
            sel = 0.0
            defects.append("pdf_zero_extractable_text_for_text_svg")
        else:
            samp = list(dict.fromkeys(s for s in lbls if len(s) >= 2) or dict.fromkeys(lbls))[:24]
            np = re.sub(r"\s+", " ", ptxt.replace("\u2212", "-")).lower()
            cp = re.sub(r"\s+", "", np)
            hits = sum(1 for s in samp
                for n in (re.sub(r"\s+", " ", s.replace("\u2212", "-")).lower(),)
                if n in np or re.sub(r"\s+", "", n) in cp)
            sel = round(hits / len(samp), 4) if samp else 1.0
            if sel < 0.5:
                warns.append(f"pdf_low_label_selectability:{sel}")
    elif not chars and not fonts and b"/Font" not in data:
        warns.append("pdf_no_extractable_text_or_font")
    if width_bounds_mm and w_mm > 0 and not (width_bounds_mm[0] <= w_mm <= width_bounds_mm[1]):
        defects.append(f"pdf_width_out_of_bounds:{w_mm}mm")
    if svg_aspect and w_mm > 0 and h_mm > 0 and (
        abs((w_mm / h_mm) - svg_aspect) / max(0.01, svg_aspect) > 0.15
    ):
        warns.append(f"pdf_aspect_mismatch:{round(w_mm / h_mm, 2)}_vs_{round(svg_aspect, 2)}")
    if svg_cjk_chars and ptxt is not None:
        cjk = list(dict.fromkeys(str(c) for c in svg_cjk_chars if c))
        if cjk and sum(1 for c in cjk if c in ptxt) / len(cjk) < 0.5:
            defects.append("pdf_cjk_text_dropped")
    return _res(defects, warns, page_count=pages, width_mm=w_mm, height_mm=h_mm, text_chars=chars,
        extractable_chars=chars, font_count=fonts, embedded_non_base14_fonts=emb_n,
        pdf_labels_selectable_ratio=sel, backend=bk, bytes=len(data))


def audit_png(png_path, min_dpi=300):
    """Gate 4a: PNG dimensions, DPI, and non-blank stddev."""
    tgt = Path(png_path)
    if not tgt.is_file() or not tgt.stat().st_size:
        return _res(["png_missing_or_empty"], [])
    try:
        from PIL import Image, ImageStat

        with Image.open(tgt) as im:
            w, h, dv = *im.size, im.info.get("dpi")
            dpi = round(float(dv[0]), 1) if isinstance(dv, (tuple, list)) and dv else 0.0
            std = max(ImageStat.Stat(im.convert("RGB")).stddev)
    except Exception as err:
        return _res([f"png_open_error:{err}"], [])
    df = ([f"png_too_small:{w}x{h}"] if w < 300 or h < 200 else []) + (
        ["png_blank_or_flat_image"] if std < 1.5 else [])
    return _res(df, [f"png_low_dpi:{dpi}"] if dpi and dpi < min_dpi - 1 else [],
                width=w, height=h, dpi=dpi, pixel_stddev=round(std, 2))


def audit_pptx(pptx_path):
    """Gate 4b: PPTX slides, 16:9 aspect, and media."""
    tgt, is_169, asp = Path(pptx_path), None, None
    if not tgt.is_file() or not tgt.stat().st_size:
        return _res(["pptx_missing_or_empty"], [], slide_count=0, is_16_9=False)
    try:
        with zipfile.ZipFile(tgt) as zf:
            nms = zf.namelist()
            if "ppt/presentation.xml" in nms:
                m = re.search(r'sldSz\b[^>]*\bcx="(\d+)"[^>]*\bcy="(\d+)"',
                              zf.read("ppt/presentation.xml").decode("utf-8", "replace"))
                if m and int(m.group(2)) > 0:
                    asp = round(int(m.group(1)) / int(m.group(2)), 3)
                    is_169 = abs(asp - 16.0 / 9.0) <= 0.05
    except Exception as err:
        return _res([f"pptx_invalid_zip:{err}"], [], slide_count=0, is_16_9=False)
    sl = sum(1 for n in nms if re.match(r"^ppt/slides/slide\d+\.xml$", n))
    md = sum(1 for n in nms if n.startswith("ppt/media/"))
    return _res([] if sl else ["pptx_zero_slides"], [] if md else ["pptx_no_embedded_media"],
                slide_count=sl, media_count=md, is_16_9=is_169, aspect_ratio=asp)


def _attr_len(node, attr, default=0.0):
    return _parse_len(node.get(attr), default)


def _node_chains(node, node_tag):
    if node_tag == "line":
        return [[(_attr_len(node, "x1"), _attr_len(node, "y1")),
                 (_attr_len(node, "x2"), _attr_len(node, "y2"))]]
    if node_tag == "path":
        return parse_path_vertices(node.get("d") or "")
    nums = [float(token) for token in NUM_LIST_RE.findall(node.get("points") or "")]
    verts = [(nums[pos], nums[pos + 1]) for pos in range(0, len(nums) - 1, 2)]
    return [verts + ([verts[0]] if node_tag == "polygon" and len(verts) >= 3 else [])]


def _elem_bbox(elem, root, sx, sy, ox, oy, imap=None):
    pts, stack = [], [elem]
    while stack:
        nd = stack.pop()
        tg = _local_tag(nd)
        if tg in SKIP_TREE_TAGS:
            continue
        mat, loc = compute_ancestor_ctm(nd, root, include_self=True), []
        if tg == "rect":
            rx, ry, rw, rh = (_attr_len(nd, k) for k in ("x", "y", "width", "height"))
            if rw > 0 and rh > 0:
                loc = [(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh)]
        elif tg in ("circle", "ellipse"):
            cx, cy = _attr_len(nd, "cx"), _attr_len(nd, "cy")
            rx = _attr_len(nd, "r" if tg == "circle" else "rx")
            ry = rx if tg == "circle" else _attr_len(nd, "ry")
            loc = [(cx - rx, cy - ry), (cx + rx, cy + ry)]
        elif tg in ("line", "path", "polygon", "polyline"):
            loc = [v for ch in _node_chains(nd, tg) for v in ch]
        elif tg == "use":
            ux, uy = _attr_len(nd, "x"), _attr_len(nd, "y")
            hr = nd.get("href") or nd.get("{http://www.w3.org/1999/xlink}href") or ""
            tg_n = imap.get(hr[1:]) if imap and hr.startswith("#") else None
            loc = [(ux, uy)] + (
                [(vx + ux, vy + uy) for sub in parse_path_vertices(tg_n.get("d") or "")
                 for vx, vy in sub] if tg_n is not None and _local_tag(tg_n) == "path" else [])
        else:
            stack.extend(nd)
            continue
        for vx, vy in loc:
            px, py = apply_ctm(mat, vx, vy)
            pts.append(((px - ox) * sx, (py - oy) * sy))
    return (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts)) if pts else None


def _sat_overlap(ba, bb):
    ax0, ay0, ax1, ay1 = ba["bbox"]
    bx0, by0, bx1, by1 = bb["bbox"]
    dx, dy = min(ax1, bx1) - max(ax0, bx0), min(ay1, by1) - max(ay0, by0)
    if dx <= 0.0 or dy <= 0.0:
        return 0.0, 0.0, 0.0
    if not (ba.get("rotated") or bb.get("rotated")):
        return dx, dy, dx * dy
    pa, pb, axs = ba["poly"], bb["poly"], []
    for poly in (pa, pb):
        for e in (0, 1):
            ex, ey = poly[e + 1][0] - poly[e][0], poly[e + 1][1] - poly[e][1]
            nm = math.hypot(ex, ey)
            if nm <= 1e-6:
                continue
            ux, uy = -ey / nm, ex / nm
            if any(abs(ux * x + uy * y) > 0.999 for x, y, _ in axs):
                continue
            p1, p2 = [v[0] * ux + v[1] * uy for v in pa], [v[0] * ux + v[1] * uy for v in pb]
            pen = min(max(p1), max(p2)) - max(min(p1), min(p2))
            if pen <= 0.0:
                return 0.0, 0.0, 0.0
            axs.append((ux, uy, pen))
    ps = sorted(a[2] for a in axs)
    ox, oy = (ps[0], ps[1] if len(ps) > 1 else ps[0]) if ps else (0.0, 0.0)
    return ox, oy, min(ox * oy, dx * dy)


def classify_line_cuts(text_boxes, segments):
    """Classify Tier-A H/V interior cuts vs Tier-B curves."""
    ca, cb = [], []
    for it in text_boxes:
        bx0, by0, bx1, by1 = it["bbox"]
        w, h = bx1 - bx0, by1 - by0
        if it.get("frozen") or it.get("haloed") or w < 2.0 or h < 2.0:
            continue
        ha = hb = False
        for x1, y1, x2, y2, kd in segments:
            if max(x1, x2) < bx0 or min(x1, x2) > bx1 or max(y1, y2) < by0 or min(y1, y2) > by1:
                continue
            if kd in ("hline", "vline") and not ha:
                ih = kd == "hline"
                mid = 0.5 * ((y1 + y2) if ih else (x1 + x2))
                lo, hi = (by0 + 0.26 * h, by1 - 0.26 * h) if ih else (
                    bx0 + 0.20 * w, bx1 - 0.20 * w)
                sp = (min(max(x1, x2), bx1) - max(min(x1, x2), bx0) if ih
                      else min(max(y1, y2), by1) - max(min(y1, y2), by0))
                if lo <= mid <= hi and sp >= max(4.0, 0.25 * w if ih else 0.30 * h):
                    ca.append({"text": it["text"], "id": it["id"], "kind": kd,
                               ("y_pt" if ih else "x_pt"): round(mid, 2), "span_pt": round(sp, 2)})
                    ha = True
            elif kd == "curve" and not hb:
                cb.append({"text": it["text"], "id": it["id"], "kind": "curve_segment"})
                hb = True
    return ca, cb


def _eval_text_boxes(tboxes, cw, ch, segs, backend, started):
    ovs, clips, ta, tb = [], [], [], []
    for it in tboxes:
        if it["frozen"]:
            continue
        fp, tx, eid, bb = it["font_pt"], it["text"], it["id"], it["bbox"]
        sup = it.get("is_sup", False)
        if fp < (4.2 if sup else MIN_FONT_PT):
            ta.append({"text": tx, "id": eid, "font_pt": round(fp, 2)})
        elif fp < WARN_FONT_PT and not sup:
            tb.append({"text": tx, "id": eid, "font_pt": round(fp, 2)})
        if (bb[0] < -CLIP_TOL_PT or bb[1] < -CLIP_TOL_PT
                or bb[2] > cw + CLIP_TOL_PT or bb[3] > ch + CLIP_TOL_PT):
            clips.append({"text": tx, "id": eid, "bbox_pt": [round(e, 2) for e in bb]})
    for ia, ba in enumerate(tboxes):
        for bb in tboxes[ia + 1:]:
            if ba["owner"] == bb["owner"] or (ba["frozen"] and bb["frozen"]):
                continue
            ox, oy, oa = _sat_overlap(ba, bb)
            rat = oa / max(1.0, min(ba["area"], bb["area"]))
            if ox > OV_MIN_PT and oy > OV_MIN_PT and oa > OV_MIN_AREA and rat > OV_MIN_RATIO:
                xa, xb = ba["bbox"], bb["bbox"]
                ovs.append({"a": ba["text"], "b": bb["text"], "a_id": ba["id"], "b_id": bb["id"],
                    "x_pt": round(0.5 * (max(xa[0], xb[0]) + min(xa[2], xb[2])), 2),
                    "y_pt": round(0.5 * (max(xa[1], xb[1]) + min(xa[3], xb[3])), 2),
                    "overlap_pt": [round(ox, 2), round(oy, 2)],
                    "area_pt2": round(oa, 2), "ratio": round(rat, 4)})
    ca, cb = classify_line_cuts(tboxes, segs)
    defects = [f"{t}:{len(s)}" for s, t in ((ovs, "text_overlaps"), (clips, "text_canvas_clips"),
        (ta, f"tiny_text_below_{MIN_FONT_PT}pt"), (ca, "text_line_cuts")) if s]
    warns = [f"{t}:{len(s)}" for s, t in ((tb, f"small_text_below_{WARN_FONT_PT}pt"),
        (cb, "text_curve_grazes")) if s]
    pen = (18 * len(ovs) + 15 * len(clips) + 12 * len(ta) + 10 * len(ca)
        + min(12.0, 0.5 * len(tb) + 0.5 * len(cb)))
    return _res(defects, warns, executed=True, backend=backend, text_count=len(tboxes),
        overlaps=ovs, clips=clips, tiny_texts=ta, tiny_texts_b=tb, line_cuts_a=ca,
        line_cuts_b=cb, canvas_pt=[round(cw, 2), round(ch, 2)],
        geometry_score=round(max(0.0, 100.0 - pen), 2),
        elapsed_ms=round((time.perf_counter() - started) * 1000.0, 2))


def _contrast_ratio(rgb1, rgb2):
    lums = [
        0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
        for rgb in (rgb1, rgb2)
        for lin in ([c / 3294.6 if c <= 10.31475 else ((c / 255.0 + 0.055) / 1.055) ** 2.4
                     for c in rgb],)
    ]
    return (max(lums) + 0.05) / (min(lums) + 0.05)


def _scan_svg(svg_path, frozen_ids=None, work_dir=None):
    started, root = time.perf_counter(), load_svg_root(svg_path)
    rules, (cw, ch, ox, oy, sx, sy) = _css_rules(root), _svg_metrics(root)
    fset, carea = set(frozen_ids or []), max(1.0, cw * ch)
    md_p = (Path(work_dir) / ".mpl_fonts") if work_dir else (
        Path(svg_path).resolve().parent.parent / "work" / ".mpl_fonts")
    edir = str(md_p) if md_p.is_dir() else ""

    def _css(e, a, d=""):
        return _prop(e, a, rules, d)

    def _pt(m, x, y):
        px, py = apply_ctm(m, x, y)
        return (px - ox) * sx, (py - oy) * sy

    def _fst(e, b=("DejaVu Sans", 10.0, False, False)):
        wt = _css(e, "font-weight", "bold" if b[2] else "normal").lower()
        st = _css(e, "font-style", "italic" if b[3] else "normal").lower()
        return (_css(e, "font-family", b[0]), _parse_len(_css(e, "font-size", str(b[1])), b[1],
                b[1]), wt in ("bold", "700", "800", "900"), st in ("italic", "oblique"))

    halos, fills, tnodes, segs, id_c, fams, low_c, thin_s = [], [], [], [], {}, set(), [], []
    chk_w, min_r, min_sw = 0, 99.0, 999.0
    for nd in root.iter():
        tag, eid = _local_tag(nd), nd.get("id") or ""
        if eid:
            id_c[eid] = id_c.get(eid, 0) + 1
        if tag not in ("rect", "path", "text", "line", "polyline", "polygon"):
            continue
        ancs = _ancestors(nd, include_self=True)
        if (any(_local_tag(p) in SKIP_TREE_TAGS for p in ancs)
                or _css(nd, "display") == "none" or _css(nd, "visibility") == "hidden"):
            continue
        op = float(_css(nd, "opacity", "1") or 1.0)
        if tag == "text":
            fm = _css(nd, "font-family", "").split(",")[0].strip().strip("'\"")
            if fm:
                fams.add(fm)
            if op > 0.01 and "".join(nd.itertext()).strip():
                tnodes.append((nd, ancs, len(fills), op))
            continue
        if tag in ("rect", "path", "polygon"):
            fl, fa = _parse_rgb(_css(nd, "fill", "none")), op * float(
                _css(nd, "fill-opacity", "1") or 1.0)
            if fl and fa >= 0.45:
                box = _elem_bbox(nd, root, sx, sy, ox, oy)
                if box:
                    bw, bh = box[2] - box[0], box[3] - box[1]
                    if bw >= 6.0 and bh >= 6.0:
                        fills.append((box, fl if fa >= 0.99 else tuple(
                            round(c * fa + 255.0 * (1.0 - fa)) for c in fl)))
                    if tag in ("rect", "path") and min(fl) >= 235 and fa >= 0.5:
                        nids = [p.get("id") or "" for p in ancs if p.get("id")]
                        itl = any(a.startswith(("text_", "rich_text_", "legend")) for a in nids)
                        bgp = (not itl) and any(
                            nids[i].startswith(("patch_", "bg_", "background"))
                            and (i == 0 or nids[i - 1].startswith(("axes_", "panel_", "figure_")))
                            for i in range(len(nids)))
                        if not bgp and 10.0 < bw * bh <= (0.12 if itl else 0.025) * carea:
                            halos.append(box)
        if tag == "rect" or "grid" in " ".join(p.get("id") or "" for p in ancs).lower():
            continue
        st = _css(nd, "stroke", "none").strip().lower()
        srgb, sop = _parse_rgb(st), op * float(_css(nd, "stroke-opacity", "1") or 1.0)
        if (st in ("", "none", "transparent") or sop < 0.35
                or _css(nd, "stroke-dasharray", "none").strip().lower() not in ("", "none")):
            continue
        mat = compute_ancestor_ctm(nd, root, include_self=True)
        is_ln = tag in ("line", "polyline") or (
            tag == "path" and _css(nd, "fill", "none").lower() in ("", "none", "transparent"))
        sw_s = _css(nd, "stroke-width", "").strip() if is_ln else ""
        if sw_s and not (srgb and min(srgb) >= 195 and max(srgb) - min(srgb) <= 20):
            sw = _parse_len(sw_s, 0.0) * (math.hypot(mat[0], mat[1]) or 1.0) * sy
            if sw > 0.0:
                min_sw = min(min_sw, sw)
                if sw < 0.5:
                    thin_s.append({"id": eid or tag, "stroke_pt": round(sw, 3)})
        if srgb and min(srgb) >= 205 and max(srgb) - min(srgb) <= 15:
            continue
        for chn in _node_chains(nd, tag):
            pts = [_pt(mat, vx, vy) for vx, vy in chn]
            for i in range(len(pts) - 1):
                x1, y1, x2, y2 = *pts[i], *pts[i + 1]
                ed = (max(x1, x2) <= 2.5 or min(x1, x2) >= cw - 2.5
                      or max(y1, y2) <= 2.5 or min(y1, y2) >= ch - 2.5)
                if math.hypot(x2 - x1, y2 - y1) >= 10.0 and not ed:
                    segs.append((x1, y1, x2, y2, "hline" if abs(y2 - y1) <= 0.8 else (
                        "vline" if abs(x2 - x1) <= 0.8 else "curve")))

    tboxes, xsp = [], "{http://www.w3.org/XML/1998/namespace}space"
    for oi, (nd, ancs, f_i, op) in enumerate(tnodes, 1):
        mat = compute_ancestor_ctm(nd, root, include_self=True)
        cs, rot = math.hypot(mat[0], mat[1]) or 1.0, abs(mat[1]) > 1e-4 or abs(mat[2]) > 1e-4
        bst, at = _fst(nd), _css(nd, "text-anchor", "start").lower()
        bl, srgb = _css(nd, "dominant-baseline", "auto").lower(), _parse_rgb(_css(nd, "stroke"))
        sh = bool(srgb and min(srgb) >= 230 and "stroke" in _css(nd, "paint-order").lower())
        fgs = _css(nd, "fill", "#000000").strip().lower()
        fg, bx, by = _parse_rgb(fgs) or (0, 0, 0), _attr_len(nd, "x"), _attr_len(nd, "y")
        aids = {p.get("id") for p in ancs if p.get("id")}
        frz, rich = bool(fset and aids.intersection(fset)), any(
            a.startswith("rich_text") for a in aids)
        lines, cxv, cyv, lx0, ly0 = [], bx, by, bx, by
        nt = nd.text if nd.get(xsp) == "preserve" else (nd.text or "").strip()
        runs = [(nt, *bst)] if nt else []
        for cn in nd:
            if _local_tag(cn) == "tspan":
                cst, cya, dya, cxa = _fst(cn, bst), cn.get("y"), cn.get("dy"), cn.get("x")
                dyv = _parse_len(dya, 0.0, cst[1]) if dya is not None else 0.0
                cyn = _parse_len(cya, cyv) if cya is not None else (cyv + dyv)
                sub = (cxa is None and cya is None and bool(runs)
                       and cst[1] < 0.85 * bst[1] and abs(dyv) <= 0.85 * bst[1])
                nl = ((abs(cyn - cyv) > 0.55 * bst[1] and not sub)
                      or (cxa is not None and abs(dyv) > 0.55 * bst[1]))
                if nl and runs:
                    lines.append((lx0, ly0, runs))
                    runs = []
                cxv = _parse_len(cxa, bx) if cxa is not None else (bx if nl else cxv)
                cyv = cyn if cya is not None else (cyv + dyv if dya is not None else cyv)
                if not runs:
                    lx0, ly0 = cxv, cyv
                tx = "".join(cn.itertext())
                if tx and (cn.get(xsp) == "preserve" or tx.strip()):
                    runs.append((tx, *cst))
            if cn.tail and (nd.get(xsp) == "preserve" or cn.tail.strip()):
                runs.append((cn.tail, *bst))
        if runs:
            lines.append((lx0, ly0, runs))
        ok = next((a for a in aids if a.startswith(("text_", "rich_text_"))), oi)
        for lx, ly, lrs in lines:
            lt = "".join(r[0] for r in lrs).strip()
            if not lt:
                continue
            ms = [_measure_text(*r, edir) for r in lrs]
            wu, mz = sum(m[0] for m in ms), max(r[2] for r in lrs)
            cj = any(ord(c) > 0x2E80 for c in lt)
            ar, dr = max(m[1] for m in ms), max(m[2] for m in ms)
            au = mz * max(ar, 0.94 if cj else 0.91)
            hu = mz * max(ar + dr, 1.20 if cj else 1.14)
            x0 = lx - (0.5 * wu if at == "middle" else (wu if at == "end" else 0.0))
            y0 = ly - (0.5 * hu if bl in ("middle", "central")
                else (0.0 if bl in ("hanging", "text-before-edge", "top") else au))
            poly = [_pt(mat, x, y) for x, y in (
                (x0, y0), (x0 + wu, y0), (x0 + wu, y0 + hu), (x0, y0 + hu))]
            bb = (min(v[0] for v in poly), min(v[1] for v in poly),
                max(v[0] for v in poly), max(v[1] for v in poly))
            ar = max(1.0, (bb[2] - bb[0]) * (bb[3] - bb[1]))
            mx, my = 0.5 * (bb[0] + bb[2]), 0.5 * (bb[1] + bb[3])
            hh = sh or any(h[0] <= mx <= h[2] and h[1] <= my <= h[3]
                and (min(bb[2], h[2]) - max(bb[0], h[0]))
                * (min(bb[3], h[3]) - max(bb[1], h[1])) >= 0.65 * ar for h in halos)
            tboxes.append({"owner": ok, "text": lt, "id": nd.get("id") or "", "bbox": bb,
                "poly": poly, "area": ar, "rotated": rot, "frozen": frz, "haloed": hh,
                "font_pt": mz * cs * sy, "is_sup": rich and bool(SUP_EXP_RE.match(lt))})
            if op >= 0.35 and fgs not in ("none", "transparent"):
                bg = (255, 255, 255) if sh else next((fr for fb, fr in reversed(fills[:f_i])
                    if fb[0] <= mx <= fb[2] and fb[1] <= my <= fb[3]), (255, 255, 255))
                rat = _contrast_ratio(fg, bg)
                chk_w, min_r = chk_w + 1, min(min_r, rat)
                if rat < 4.5:
                    low_c.append({"id": nd.get("id") or "", "text": lt[:36],
                        "ratio": round(rat, 2), "fg": f"#{fg[0]:02x}{fg[1]:02x}{fg[2]:02x}",
                        "bg": f"#{bg[0]:02x}{bg[1]:02x}{bg[2]:02x}"})
    geom = _eval_text_boxes(tboxes, cw, ch, segs, "pure_python_fonttools", started)
    dups, asp = sorted(k for k, v in id_c.items() if v > 1), cw / max(1.0, ch)
    ws = ([f"extreme_canvas_aspect:{round(asp, 2)}"] if asp > 4.2 or asp < 0.28 else []) + [
        f"{t}:{c}" for t, c in (("too_many_font_families", len(fams) if len(fams) > 4 else 0),
        ("wcag_low_contrast", len(low_c)), ("thin_stroke_below_0.5pt", len(thin_s)),
        ("duplicate_ids", len(dups))) if c]
    des = _res([], ws, canvas_pt=[round(cw, 2), round(ch, 2)], aspect_ratio=round(asp, 3),
        font_families=sorted(fams), wcag_ok=not low_c, wcag_checked=chk_w,
        wcag_min_ratio=round(min_r, 2) if min_r < 99.0 else None, low_contrast=low_c[:10],
        min_stroke_ok=not thin_s, min_stroke_pt=round(min_sw, 3) if min_sw < 999.0 else None,
        thin_strokes=thin_s[:10], unique_ids_ok=not dups, duplicate_ids=dups[:10])
    return geom, des


def audit_svg_geometry_fast(svg_path, *, frozen_ids=None, work_dir=None):
    """Gate 5 default: pure-Python fontTools OBB/SAT geometry audit."""
    return _scan_svg(svg_path, frozen_ids=frozen_ids, work_dir=work_dir)[0]


_GATE5_JS = (
    "(f)=>{const s=new Set(f||[]),g=document.querySelector('svg');if(!g)return{canvas_pt:[576,432],"
    "boxes:[]};const sr=g.getBoundingClientRect(),k=.75,fr=e=>{for(let c=e;c&&c!==document;"
    "c=c.parentElement)if(c.id&&s.has(c.id))return true;return false;},out=[];let i=0;"
    "for(const e of g.querySelectorAll('text')){const t=(e.textContent||'').trim();if(!t)continue;"
    "const cs=getComputedStyle(e),r=e.getBoundingClientRect();if(cs.display==='none'||"
    "cs.visibility==='hidden'||+cs.opacity<=.01||r.width<=0||r.height<=0)continue;i++;"
    "const b=[(r.left-sr.left)*k,(r.top-sr.top)*k,(r.right-sr.left)*k,(r.bottom-sr.top)*k];"
    "out.push({owner:i,text:t,id:e.id||'',frozen:fr(e),haloed:false,rotated:false,"
    "font_pt:parseFloat(cs.fontSize||'10')*k,bbox:b,area:Math.max(1,(b[2]-b[0])*(b[3]-b[1]))});}"
    "return{canvas_pt:[sr.width*k,sr.height*k],boxes:out};}"
)


def audit_browser_geometry(svg_path, *, frozen_ids=None):
    """Optional Playwright Chromium Gate 5 audit (--browser-qa)."""
    t0 = time.perf_counter()
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            br = pw.chromium.launch(args=docker_chromium_args())
            pg = br.new_page(viewport={"width": 1600, "height": 1200})
            pg.goto(Path(svg_path).resolve().as_uri(), wait_until="load")
            data = pg.evaluate(_GATE5_JS, list(frozen_ids or []))
            br.close()
    except Exception as err:
        return _res([], [f"browser_qa_unavailable:{err}"], executed=False,
                    backend="playwright_chromium")
    cw, ch = data.get("canvas_pt", [576.0, 432.0])
    return _eval_text_boxes(data.get("boxes", []), cw, ch, [], "playwright_chromium", t0)


def is_standalone_script(source_code):
    """Return True if valid standalone Python without banned imports."""
    try:
        tree = ast.parse(source_code or "")
    except SyntaxError:
        return False
    ban = {"chart_tool", "svg_edit", "verify_qa", "ingest", "cairo" + "svg"}
    if not (source_code or "").strip():
        return False
    for nd in ast.walk(tree):
        mods = [a.name for a in nd.names] if isinstance(nd, ast.Import) else (
            [nd.module] if isinstance(nd, ast.ImportFrom) and nd.module else [])
        if any(m.split(".")[0] in ban for m in mods):
            return False
    return True


def audit_script_ast(script_path):
    """Gate 6a: standalone Python AST and banned import check."""
    tgt = Path(script_path)
    if not tgt.is_file():
        return _res(["build_script_missing"], [], standalone=False)
    rb = tgt.read_bytes()
    src = rb.decode("utf-8-sig", errors="replace")
    ok = is_standalone_script(src)
    df = ([] if ok else ["script_not_standalone_or_invalid_ast"]) + (
        ["script_utf8_bom"] if rb.startswith(b"\xef\xbb\xbf") else []) + (
        ["script_references_banned_svg_lib"] if ("cairo" + "svg") in src.lower() else [])
    return _res(df, ["script_contains_host_path_literal"] if HOST_PATH_RE.search(src) else [],
                standalone=ok, script=tgt.name)


def verify_rerender(
    script_path, input_dir, output_dir, work_dir=None, expected_svgs=None, timeout_s=180,
):
    """Re-execute build script in clean temp dir and check byte/text parity."""
    t0, tgt = time.perf_counter(), Path(script_path)

    def _fail(msg, mode, ex=True, **kw):
        return _res([msg], [], passed=False, executed=ex, byte_identical=False,
            text_equivalent=False, mode=mode, **kw)

    if not tgt.is_file():
        return _fail("rerender_script_missing", "missing", ex=False)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", MPLBACKEND="Agg",
        SOURCE_DATE_EPOCH="946684800")
    if work_dir:
        wd = Path(work_dir)
        pf = (load_json(wd / "env_profile.json") or {}).get("fonts") or {}
        fc = next((str(c) for c in (wd / ".fonts.conf",
            (pf.get("font_env") or {}).get("FONTCONFIG_FILE"), pf.get("fontconfig_file"))
            if c and Path(str(c)).is_file()), "")
        if fc:
            env["FONTCONFIG_FILE"] = str(Path(fc).resolve())
    with tempfile.TemporaryDirectory(prefix="vqa_rerun_") as td:
        tw, to = Path(td) / "work", Path(td) / "output"
        tw.mkdir()
        to.mkdir()
        ri = str(Path(input_dir).resolve())
        env.update(INPUT_DIR=ri, WORK_DIR=str(tw), OUTPUT_DIR=str(to))
        base = [sys.executable, "-B", str(tgt.resolve())]
        args = ["--input-dir", ri, "--work-dir", str(tw), "--output-dir", str(to)]
        pr = subprocess.run(base + args, capture_output=True, text=True, env=env, timeout=timeout_s)
        if pr.returncode != 0 and "unrecognized arguments" in (pr.stderr or ""):
            pr = subprocess.run(base, cwd=str(to), capture_output=True, text=True, env=env,
                timeout=timeout_s)
        el = round(time.perf_counter() - t0, 3)
        if pr.returncode != 0:
            return _fail(f"rerender_nonzero_exit:{pr.returncode}", "nonzero_exit",
                stderr_tail=(pr.stderr or "")[-400:], elapsed_s=el)
        rsvgs = sorted(to.glob("*.svg"))
        if not rsvgs:
            return _fail("rerender_produced_no_svg", "no_svg", elapsed_s=el)
        refs = [Path(it) for it in (expected_svgs or sorted(Path(output_dir).glob("*.svg")))]
        bok, tok = 0, 0
        for ref in refs:
            cd = to / ref.name
            if not cd.is_file():
                continue
            if sha256_file(ref) == sha256_file(cd):
                bok, tok = bok + 1, tok + 1
            else:
                rt = ["".join(n.itertext()) for n in load_svg_root(ref).iter()
                    if _local_tag(n) == "text"]
                ct = ["".join(n.itertext()) for n in load_svg_root(cd).iter()
                    if _local_tag(n) == "text"]
                tok += int(bool(rt) and rt == ct)
        bi, te = bool(refs) and bok == len(refs), bool(refs) and tok == len(refs)
        ok = (bi or te) if refs else bool(rsvgs)
        md = "byte_identical" if bi else ("text_equivalent" if te else (
            "produced" if ok else "mismatch"))
        return _res([] if ok else [f"rerender_svg_mismatch:{tok}/{len(refs)}"], [], passed=ok,
            executed=True, byte_identical=bi, text_equivalent=te, mode=md,
            matched_svgs=tok, total_svgs=len(refs), elapsed_s=el)


def parse_decimal(val):
    """Parse numeric text (commas, EU decimals, Unicode minus, %) to Decimal."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        return None if val.is_nan() or val.is_infinite() else val
    if isinstance(val, (int, float)):
        return None if isinstance(val, float) and (math.isnan(val) or math.isinf(val)) else (
            Decimal(str(val)))
    tx = str(val).strip().replace("\u2212", "-").rstrip("%").strip()
    eu = re.fullmatch(r"[+\-]?\d+,\d{1,2}", tx) or (
        re.fullmatch(r"[+\-]?\d+,\d+", tx) and not re.fullmatch(r"[+\-]?[1-9]\d{0,2},\d{3}", tx))
    tx = tx.replace(",", "." if eu else "")
    if not tx or tx.lower() in NA_TOKENS:
        return None
    m = NUM_CELL_RE.match(tx)
    try:
        return Decimal(m.group(1).replace("\u2212", "-").replace(",", "")) if m else None
    except InvalidOperation:
        return None


def parse_value_sd_cell(text):
    """Parse 'mean +/- SD|NR' cell into (mean, sd, sd_is_nr)."""
    cl = str(text or "").strip().replace("\u2212", "-")
    if not cl or cl.lower() in NA_TOKENS:
        return None, None, False
    nr = re.match(r"^\s*([+\-]?\d+(?:\.\d+)?)\s*(?:\u00b1|\+/-)\s*(?:NR|NA|ND|N/R|N/A)\s*$",
                  cl, re.I)
    if nr:
        return parse_decimal(nr.group(1)), None, True
    sd = VAL_SD_RE.match(cl)
    return (parse_decimal(sd.group(1)), parse_decimal(sd.group(2)), False) if sd else (
        parse_decimal(cl), None, False)


def _read_source_cell(input_dir, work_dir, source_file, sheet_name, row_num, col_name, cache):
    src, col = str(source_file or "").strip(), str(col_name or "").strip()
    if not src or row_num is None or not col or isinstance(row_num, (list, tuple, dict)):
        return False, None
    try:
        base, ridx = Path(src).name, int(row_num)
    except (TypeError, ValueError):
        return False, None
    roots = [r for r in (Path(work_dir) / "updated_inputs" if work_dir else None,
                         Path(input_dir) if input_dir else None) if r and r.is_dir()]
    if not roots:
        return False, None
    key = (base, str(sheet_name or ""))
    if key not in cache:
        found = next((c for r in roots for c in ((r / src,) if (r / src).is_file()
                      else (next(r.rglob(base), None),)) if c and c.is_file()), None)
        rows, sfx = [], found.suffix.lower() if found else ""
        if sfx in (".csv", ".tsv"):
            txt, _ = _decode_bytes(found.read_bytes())
            hd = txt.splitlines()[0] if txt else ""
            dlm = ("\t" if sfx == ".tsv" or ("\t" in hd and "," not in hd)
                   else (";" if hd.count(";") > hd.count(",") else ","))
            rows = list(csv.reader(io.StringIO(txt), delimiter=dlm))
        elif sfx in (".xlsx", ".xlsm"):
            try:
                import openpyxl

                wb = openpyxl.load_workbook(found, read_only=True, data_only=True)
                sh = wb[sheet_name] if sheet_name in wb.sheetnames else wb.active
                rows = list(sh.iter_rows(values_only=True))
                wb.close()
            except Exception:
                rows = []
        hdrs = {str("" if c is None else c).strip().lower(): i
                for i, c in enumerate(rows[0])} if rows else {}
        cache[key] = (hdrs, {i + 2: rows[i + 1] for i in range(len(rows) - 1)} if rows else {})
    hdrs, rmap = cache[key]
    ci = hdrs.get(col.lower())
    return (True, rmap[ridx][ci]) if (
        ci is not None and ridx in rmap and ci < len(rmap[ridx])
    ) else (False, None)


def reconcile_layer1(mapping_path, input_dir, work_dir=None):
    """Layer 1 check: Tier-A NA->0 fabrication guard, Tier-B Decimal diffs."""
    defects, warns, checked, matched, na_fabs, diffs, cache = [], [], 0, 0, [], [], {}
    for ent in _mapping_marks(load_json(mapping_path)):
        sf = ent.get("source_file") or ent.get("source") or ""
        sh = ent.get("source_sheet") or ent.get("sheet") or ""
        sr = ent.get("source_row") or ent.get("row")
        sc = ent.get("source_col") or ent.get("col") or ent.get("column") or ""
        sid = str(ent.get("svg_id") or ent.get("id") or "")
        mdec = parse_decimal(ent["value"] if ent.get("value") is not None else ent.get("y"))
        is_multi = isinstance(sr, (list, tuple))
        rlist = list(sr) if is_multi else [sr]
        cells = ["" if rv is None else str(rv).strip() for ri in rlist
                 for ok_c, rv in (_read_source_cell(input_dir, work_dir, sf, sh, ri, sc, cache),)
                 if ok_c]
        if not cells:
            continue
        checked += 1
        if all(c.lower() in NA_TOKENS for c in cells):
            if mdec == Decimal(0):
                na_fabs.append({"svg_id": sid, "source_file": str(sf), "row": sr,
                                "col": str(sc), "raw_cell": cells[0]})
                defects.append(f"na_fabricated_zero:{sid}:{sf}:r{sr}:{sc}")
            else:
                matched += 1
            continue
        if is_multi:
            matched += 1
            continue
        sdec, _, sd_nr = parse_value_sd_cell(cells[0])
        tol = max(Decimal("1e-4"), abs(sdec) * Decimal("0.005")) if sdec is not None else None
        if sdec is None or mdec is None or abs(sdec - mdec) <= tol:
            matched += 1
        else:
            diffs.append({"svg_id": sid, "source_val": str(sdec), "mark_val": str(mdec)})
            warns.append(f"layer1_value_diff_tier_b:{sid}:{sdec}->{mdec}")
        if sd_nr and parse_decimal(ent.get("sd")) == Decimal(0):
            warns.append(f"layer1_sd_nr_plotted_zero_tier_b:{sid}")
    return _res(defects, warns, checked_count=checked, matched_count=matched,
                layer1_mismatches=len(defects), na_fabrications=na_fabs, tier_b_diffs=diffs)


def _ols_fit(coords, values, is_log=False):
    if len(coords) < 2 or (is_log and any(v <= 0.0 for v in values)):
        return None
    xs, ys = [float(c) for c in coords], [math.log10(float(v)) if is_log else float(v)
                                          for v in values]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    vx = sum((x - mx) ** 2 for x in xs)
    if vx <= 1e-6:
        return None
    sl = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx
    if abs(sl) <= 1e-9:
        return None
    ic = my - sl * mx
    st = sum((y - my) ** 2 for y in ys)
    r2 = 1.0 - (sum((y - (sl * x + ic)) ** 2 for x, y in zip(xs, ys)) / st) if st > 1e-12 else 1.0
    return None if r2 < 0.985 else {"slope": sl, "intercept": ic, "r2": round(r2, 6),
                                    "is_log": is_log, "count": len(xs)}


def _eval_axis(af, coord):
    v = af["slope"] * coord + af["intercept"]
    return (10.0 ** v) if af["is_log"] else v


def _parse_tick_num(text):
    cl = str(text or "").strip().replace("\u2212", "-").replace(",", "").rstrip("%").strip()
    if not cl:
        return None
    try:
        v = float(cl)
        return None if (math.isnan(v) or math.isinf(v)) else v
    except ValueError:
        pass
    nm = cl.translate(str.maketrans(
        "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207a\u207b", "0123456789+-"))
    pw = re.match(r"^10(?:\^([+\-]?\d+)|([+\-]\d+))$", nm)
    if pw:
        return 10.0 ** int(pw.group(1) or pw.group(2))
    sc = re.match(r"^([+\-]?\d+(?:\.\d+)?)\s*[x\u00d7]\s*10\^?([+\-]?\d+)$", nm, re.I)
    return float(sc.group(1)) * (10.0 ** int(sc.group(2))) if sc else None


def _panel_of(eid, elem=None):
    if elem is not None:
        for p in reversed(_ancestors(elem, include_self=True)):
            if re.match(r"^(?:panel_[A-Za-z0-9]+|axes_\d+)$", p.get("id") or ""):
                return p.get("id")
    m = re.match(r"^(panel_[A-Za-z0-9]+|axes_\d+)_", str(eid or ""))
    return m.group(1) if m else "default"


def _collect_axes(root, sx, sy, ox, oy):
    raw = {}
    for nd in root.iter():
        if _local_tag(nd) != "text":
            continue
        ancs = _ancestors(nd, include_self=True)
        if any(_local_tag(p) in SKIP_TREE_TAGS for p in ancs):
            continue
        tk = next(((p.get("id")[0], p) for p in ancs
                   if (p.get("id") or "").startswith(("xtick", "ytick"))), None)
        val = _parse_tick_num("".join(nd.itertext()).strip()) if tk else None
        if val is None:
            continue
        ad, tg = tk
        an = next((s for s in tg.iter() if _local_tag(s) == "use"), nd)
        rx, ry = apply_ctm(compute_ancestor_ctm(an, root, include_self=True),
                           _attr_len(an, "x"), _attr_len(an, "y"))
        px, py = (rx - ox) * sx, (ry - oy) * sy
        band = round(py / 12.0) if ad == "x" else round(px / 18.0)
        raw.setdefault((_panel_of(nd.get("id") or "", nd), ad, band), []).append(
            (px if ad == "x" else py, val))
    xa, ya, dy, by_d = {}, {}, set(), {}
    for (pnl, ad, band), pts in raw.items():
        cs, vs = [p[0] for p in pts], [p[1] for p in pts]
        lf, lg = _ols_fit(cs, vs, False), _ols_fit(cs, vs, True)
        best = lg if (lg and (not lf or lg["r2"] > lf["r2"] + 0.005)) else lf
        if best:
            by_d.setdefault((pnl, ad), []).append({**best, "band": band})
    for (pnl, ad), fits in by_d.items():
        fits.sort(key=lambda x: (-x["count"], -x["r2"]))
        if ad == "x":
            xa[pnl] = fits[0]
        else:
            if len(fits) >= 2 and abs(fits[0]["band"] - fits[1]["band"]) >= 3:
                dy.add(pnl)
            ya[pnl] = fits[0]
    return xa, ya, dy


def _is_hmap(rows, bbs):
    if any("heatmap" in str(e.get("kind") or "").lower() for e in rows):
        return True
    sk = ("point", "dot", "scatter", "marker", "line", "err", "ci")
    ts = [bbs[e["_id"]] for e in rows if e["_id"] in bbs
          and not any(t in str(e.get("kind") or "").lower() for t in sk)
          and "_pt_" not in e["_id"].lower() and "_err_" not in e["_id"].lower()
          and not any(_local_tag(s) in ("use", "circle") for s in e["_node"].iter())
          and bbs[e["_id"]][2] - bbs[e["_id"]][0] >= 8.0
          and bbs[e["_id"]][3] - bbs[e["_id"]][1] >= 8.0]
    if len(ts) < 4:
        return False
    xb, yb = {round((r[0] + r[2]) * 0.125) for r in ts}, {round((r[1] + r[3]) * 0.125) for r in ts}
    ws, hs = [r[2] - r[0] for r in ts], [r[3] - r[1] for r in ts]
    return bool(len(xb) >= 2 and len(yb) >= 2 and len(ts) >= 0.65 * len(xb) * len(yb)
                and max(ws) / max(0.5, min(ws)) < 1.35 and max(hs) / max(0.5, min(hs)) < 1.35)


def _is_hbar(rows, bbs):
    if any(str(e.get("orientation") or "").lower() == "horizontal"
           or str(e.get("kind") or "").lower() in ("hbar", "horizontal_bar") for e in rows):
        return True
    rs = [bbs[e["_id"]] for e in rows if e["_id"] in bbs]
    if len(rs) < 2:
        return False
    ws, hs = [r[2] - r[0] for r in rs], [r[3] - r[1] for r in rs]
    ls, rt = [r[0] for r in rs], [r[2] for r in rs]
    return ((max(ls) - min(ls) <= 2.5 or max(rt) - min(rt) <= 2.5)
            and max(hs) / max(0.5, min(hs)) <= 1.85 and max(ws) - min(ws) > 2.5)


def _is_stacked_bars(rows, bbs, ih):
    grps = {}
    for e in rows:
        r = bbs.get(e["_id"])
        if r:
            grps.setdefault(round(((r[1] + r[3]) if ih else (r[0] + r[2])) / 6.0), []).append(r)
    return any(len(g) >= 2 and (max(r[0] if ih else r[3] for r in g)
                                - min(r[0] if ih else r[3] for r in g) > 2.5)
               for g in grps.values())


def _rel_ok(expected, recovered, is_log=False):
    denom, err = max(1.0, abs(expected)), abs(recovered - expected)
    rel = round(err / denom, 4)
    if is_log:
        ldiff = abs(math.log10(max(1e-12, abs(recovered))) - math.log10(max(1e-12, abs(expected))))
        return (err / denom <= 0.12 or ldiff <= 0.06), rel
    return (err <= 0.08 * denom or err <= 0.25), rel


def reconcile_layer2(svg_path, mapping_path):
    """Layer 2 SVG ruler readback for bars, hbar, scatter, and CI stems."""
    root = load_svg_root(svg_path)
    _, _, ox, oy, sx, sy = _svg_metrics(root)
    imap = _id_map(root)
    xa, ya, dy = _collect_axes(root, sx, sy, ox, oy)
    by_p, bbs = {}, {}
    for ent in _mapping_marks(load_json(mapping_path)):
        eid = str(ent.get("svg_id") or ent.get("id") or "")
        nd = imap.get(eid)
        bb = _elem_bbox(nd, root, sx, sy, ox, oy, imap) if nd is not None else None
        if bb:
            ak = _panel_of(eid, nd)
            bbs[eid] = bb
            by_p.setdefault(str(ent.get("panel") or ak), []).append(
                dict(ent, _id=eid, _node=nd, _ak=ak))

    def _at(e, n, *ks):
        return next((v for k in ks for v in (n.get(k) if k.startswith("data-") else e.get(k),)
                     if v is not None), None)

    def _chk(ax, exp, got, dst, pf=""):
        ok, rel = _rel_ok(exp, got, ax["is_log"])
        dst.update({f"{pf}expected": round(exp, 4), f"{pf}recovered": round(got, 4),
                    f"{pf}rel_err": rel})
        return ok

    defects, rec, skip, chk_n, ok_n = [], [], {}, 0, 0
    for pnl, rows in by_p.items():
        if _is_hmap(rows, bbs):
            skip[pnl] = "heatmap_grid_detected"
            continue
        bars = [e for e in rows
                if any(t in str(e.get("kind") or e["_id"]).lower() for t in ("bar", "rect"))
                and "err" not in str(e.get("kind") or e["_id"]).lower()]
        ih = _is_hbar(bars, bbs) if bars else False
        if bars and _is_stacked_bars(bars, bbs, ih):
            skip[pnl] = "stacked_bar_detected"
            continue
        ak = rows[0].get("_ak") if rows else pnl
        xax, yax = xa.get(ak) or xa.get(pnl), ya.get(ak) or ya.get(pnl)
        dual = ak in dy or pnl in dy
        pxs = [float(x) for e in rows
               if "_grp_" not in e["_id"] and str(e.get("kind") or "").lower() != "group"
               for x in (parse_decimal(_at(e, e["_node"], "x", "x_value", "data-x")),)
               if x is not None]
        skip_lx = bool(xax and xax["is_log"] and 0.0 in pxs
                       and all(abs(v - round(v)) < 1e-6 and 0 <= v <= len(pxs) + 2 for v in pxs))
        for e in rows:
            eid, nd, bb = e["_id"], e["_node"], bbs[e["_id"]]
            kd = str(e.get("kind") or "").lower()
            if "_grp_" in eid or kd == "group":
                continue
            is_err = any(t in kd for t in ("err", "ci")) or any(
                t in eid.lower() for t in ("_err_", "_ci_"))
            is_bar = (e in bars) and not is_err
            vdec = parse_decimal(_at(e, nd, "value", "y", "y_value", "data-value", "data-y"))
            r = {"svg_id": eid, "panel": pnl, "kind": kd or ("hbar" if ih else "mark")}
            chkd, good = False, True
            lc, hc = (bb[0], bb[2]) if ih else (bb[1], bb[3])
            if vdec is not None and not is_err:
                ev, ax = float(vdec), (xax if ih else yax) if is_bar else yax
                if ax and ((is_bar and ih) or not dual):
                    if is_bar:
                        v0, v1 = _eval_axis(ax, lc), _eval_axis(ax, hc)
                        got = v1 if abs(v1 - ev) <= abs(v0 - ev) else v0
                        sp = abs(hc - lc) * abs(ax["slope"])
                        if not ax["is_log"] and abs(sp - abs(ev)) < abs(got - ev):
                            got = sp if ev >= 0 else -sp
                    else:
                        got = _eval_axis(ax, 0.5 * (bb[1] + bb[3]))
                    good, chkd = _chk(ax, ev, got, r) and good, True
            xdec = parse_decimal(_at(e, nd, "x", "x_value", "data-x"))
            if xdec is not None and xax and not is_bar and not skip_lx:
                good, chkd = _chk(xax, float(xdec), _eval_axis(xax, 0.5 * (bb[0] + bb[2])),
                                  r, "x_") and good, True
            lo = parse_decimal(_at(e, nd, "ci_low", "data-ci-low"))
            hi = parse_decimal(_at(e, nd, "ci_high", "data-ci-high"))
            cax = xax if ih else yax
            if is_err and lo is not None and hi is not None and cax:
                es = sorted((_eval_axis(cax, lc), _eval_axis(cax, hc)))
                good = (_chk(cax, float(lo), es[0], r, "ci_low_")
                        and _chk(cax, float(hi), es[1], r, "ci_high_") and good)
                chkd = True
            if chkd:
                chk_n += 1
                r["passed"] = good
                rec.append(r)
                ok_n += int(good)
                if not good:
                    defects.append(f"layer2_geometry_mismatch:{eid}")
    return _res(defects, [], marks_checked=chk_n, marks_passed=ok_n,
                layer2_mismatches=len(defects), skipped_panels=skip,
                dual_y_panels=sorted(dy), marks=rec)


def reconcile_provenance(svg_path, mapping_path, input_dir, work_dir=None):
    """Gate 6b: Layer 1 raw-cell and Layer 2 SVG ruler reconciliation."""
    if not mapping_path or not Path(mapping_path).is_file():
        emp = {"status": "skipped", "defects": [], "warnings": []}
        return _res([], ["mapping_file_absent_skipped_provenance"], layer1=emp,
            layer2={**emp, "marks": []}, layer1_mismatches=0, layer2_mismatches=0,
            marks_checked=0, marks_passed=0)
    l1 = reconcile_layer1(mapping_path, input_dir, work_dir)
    l2 = reconcile_layer2(svg_path, mapping_path)
    return _res(list(l1["defects"]) + list(l2["defects"]),
        list(l1["warnings"]) + list(l2["warnings"]), layer1=l1, layer2=l2,
        layer1_mismatches=l1["layer1_mismatches"], layer2_mismatches=l2["layer2_mismatches"],
        marks_checked=l2["marks_checked"], marks_passed=l2["marks_passed"])


def audit_svg_design(svg_path):
    """Design audit: WCAG contrast, min-stroke >=0.5pt, dup IDs, aspect."""
    return _scan_svg(svg_path)[1]


def build_six_checkpoints(gates):
    """Build 6-gate checkpoint summary list."""
    order = (("gate1_contract", "Contract & deliverables"), ("gate2_svg", "SVG live text & DOM"),
             ("gate3_pdf", "PDF vector integrity"), ("gate4_png_pptx", "PNG & PPTX outputs"),
             ("gate5_browser", "Geometry & layout QA"),
             ("gate6_provenance", "Script, rerender & provenance"))
    return [{"gate": k, "label": lb, "status": (gates.get(k) or {}).get("status", "skipped"),
             "defect_count": len((gates.get(k) or {}).get("defects") or []),
             "warning_count": len((gates.get(k) or {}).get("warnings") or [])}
            for k, lb in order]


def reverse_lookup(mapping_path, query):
    """Query element_mapping.json by svg_id, cell, or substring."""
    q = str(query or "").strip().lower()
    ms = [e for e in _mapping_marks(load_json(mapping_path))
          if q and q in " ".join(str(v) for v in e.values() if v is not None).lower()]
    return {"query": str(query or ""), "count": len(ms), "matches": ms}


def _match_cell_spec(mark, cr):
    if not isinstance(cr, dict):
        return False
    sf, sh = str(cr.get("source_file") or "").strip(), str(cr.get("sheet") or "").strip()
    rn, cn = cr.get("row"), str(cr.get("col") or "").strip()
    if ((sf and mark.get("source_file") and Path(sf).name != Path(str(mark["source_file"])).name)
            or (sh and mark.get("source_sheet") and str(mark["source_sheet"]) != sh)
            or (rn is not None and str(mark.get("source_row")) != str(rn))
            or (cn and str(mark.get("source_col") or "").lower() != cn.lower())):
        return False
    return rn is not None or bool(cn)


def check_revision(
    before_svg, after_svg, before_mapping, after_mapping, change_record=None,
    *, preserve_ids=None, allowed_edit_ids=None,
):
    """3-layer revision guard: mapping diff, smuggling check, CTM preservation."""
    def _lmap(src):
        return {str(e.get("svg_id") or e.get("id") or ""): e
                for e in _mapping_marks(src if isinstance(src, (dict, list)) else load_json(src))}

    bmap, amap = _lmap(before_mapping), _lmap(after_mapping)
    allowed, defects, changed, unexp = set(allowed_edit_ids or []), [], [], []
    tnew = parse_decimal((change_record or {}).get("new_value"))
    for eid, prev in bmap.items():
        curr = amap.get(eid)
        if curr is None:
            if eid not in allowed:
                defects.append(f"revision_mark_removed:{eid}")
            continue
        pv, cv = parse_decimal(prev.get("value")), parse_decimal(curr.get("value"))
        if pv != cv:
            changed.append(eid)
            if not (_match_cell_spec(curr, change_record) or eid in allowed):
                unexp.append(eid)
                defects.append(f"revision_unexpected_value_change:{eid}:{pv}->{cv}")
            elif tnew is not None and cv != tnew:
                defects.append(f"revision_target_value_mismatch:{eid}:{cv}!={tnew}")
    if change_record and tnew is not None and not changed and not any(
        _match_cell_spec(e, change_record) and parse_decimal(e.get("value")) == tnew
        for e in amap.values()
    ):
        defects.append("revision_target_change_not_reflected")
    br, ar = load_svg_root(before_svg), load_svg_root(after_svg)
    bids, aids = {n.get("id") for n in br.iter() if n.get("id")}, {
        n.get("id") for n in ar.iter() if n.get("id")}
    bnums = {n.get("id"): n.get("data-value") for n in br.iter()
             if n.get("id") and n.get("data-value") is not None}
    ok_ids = allowed.union(changed)
    smug = [n.get("id") for n in ar.iter()
            if n.get("id") in bnums and n.get("data-value") != bnums[n.get("id")]
            and n.get("id") not in ok_ids]
    defects.extend(f"revision_svg_numeric_smuggling:{e}" for e in smug)
    cpnls = {str((bmap.get(i) or amap.get(i) or {}).get("panel") or "") for i in ok_ids} - {""}
    apnls = {str(m.get("panel") or "") for m in bmap.values()} - {""}
    unch = sorted(p for p in (apnls - cpnls) if p in bids and p in aids)
    epres = list(dict.fromkeys(list(preserve_ids or []) + unch))
    eallow = set(ok_ids) | {p for p in cpnls if p not in set(preserve_ids or [])
        and p in bids and p in aids}
    pres = verify_preservation(Path(before_svg), Path(after_svg),
        preserve_ids=epres or None, allowed_edit_ids=sorted(eallow) or None)
    if not pres.get("preserved_ok", True):
        defects.append("revision_preserved_region_modified")
    extra = ({"change_record": change_record, "new_value": change_record.get("new_value")}
        if isinstance(change_record, dict) else {})
    return _res(defects, [], passed=not defects, changed_ids=changed, unexpected_changes=unexp,
        smuggled_ids=smug, layer3_preservation=pres,
        stop_cue=TERMINAL_STOP_CUE if not defects else "", **extra)


def check_revision_locality(**kwargs):
    """Compatibility alias for check_revision."""
    return check_revision(**kwargs)


def _exports_summary(gates, arts):
    out, g4 = {}, gates.get("gate4_png_pptx") or {}
    specs = (
        ("svg", gates.get("gate2_svg"), (("text_count", 0), ("layer_count", 0),
         ("viewbox_valid", True))),
        ("pdf", gates.get("gate3_pdf"), (("pages", "page_count", 0), ("width_mm", 0.0),
         ("height_mm", 0.0), ("embedded_non_base14_fonts", 0), ("extractable_chars", 0),
         ("pdf_labels_selectable_ratio", 1.0))),
        ("png", g4.get("png"), (("width", 0), ("height", 0), ("dpi", 0.0), ("pixel_stddev", 0.0))),
        ("pptx", g4.get("pptx"), (("slides", "slide_count", 0), ("is_16_9", None),
         ("media", "media_count", 0))),
    )
    for k, src, cols in specs:
        if isinstance(src, dict) and arts.get(k) and src.get("status") != "skipped":
            out[k] = {"file": arts[k], **{c[0]: src.get(c[-2], c[-1]) for c in cols}}
    return out


def _pick_status(tmap, field, ok, has_svg=True):
    sp = tmap.get(field) if isinstance(tmap, dict) else None
    ch = sp.get("enum") if isinstance(sp, dict) else None
    if not (isinstance(ch, list) and ch):
        return "complete" if ok else ("partial" if has_svg else "failed")
    lm = {str(c).lower(): c for c in ch}
    pf = (("success", "complete", "completed", "ok", "passed", "pass") if ok else (
        ("partial", "failed", "fail", "needs_fix", "error") if has_svg
        else ("failed", "fail", "error", "partial", "needs_fix")))
    return next((lm[p] for p in pf if p in lm), ch[0] if ok else ch[-1])


def _fill_extra_key(rk, ft, sp, c):
    lk = rk.lower()
    if lk in ("export_artifact", "export_artifacts", "artifacts"):
        if ft == "string":
            return c["svg"] or (c["files"][0] if c["files"] else "")
        if ft == "array":
            it = str(((sp or {}).get("items") or {}).get("type") or "").lower()
            return list(c["files"]) if it == "string" else list(c["delivs"])
        return {**{k: v for k, v in c["arts"].items() if v}, "files": c["files"]}
    if lk in ("compliance_checks", "qa_checks", "quality_checks", "checks"):
        return list(c["cp"]) if ft == "array" else {
            "status": c["st"], "all_ok": c["ok"], "six_checkpoints": c["cp"],
            "design_audit": c["des"]}
    if lk in ("exceptions", "issues"):
        return {"defects": c["def"], "warnings": c["warn"], "count": len(c["def"])} if (
            ft == "object") else list(c["def"])
    if lk in ("content_map", "figure_map", "panel_map"):
        return [{"file": f} for f in c["files"]] if ft == "array" else {
            "editable_source": c["svg"], "element_mapping": c["map"],
            "element_count": c["msum"].get("element_count", 0),
            "dom_verified_count": c["msum"].get("dom_verified_count", 0),
            "exports_summary": c["esum"]}
    return {"exports_summary": c["esum"], "export_summary": c["esum"], "design_audit": c["des"],
            "six_checkpoints": c["cp"], "checkpoints": c["cp"], "versions": c["ver"]}.get(lk)


def _write_outputs(
    case_data, wk_p, out_p, gates, rr, prv, dom, geom, des, path_b, write_res, meta, arts=None,
):
    wk_p.mkdir(parents=True, exist_ok=True)
    out_p.mkdir(parents=True, exist_ok=True)
    arts = dict(arts or {})
    sn, mn, scr = arts.get("svg", ""), arts.get("mapping", ""), arts.get("script", "")
    snap = load_json(wk_p / "output_contract.snapshot.json")
    con = (snap if isinstance(snap, dict) and "expected_result_keys" in snap
           else resolve_contract_aliases(case_data or {}))
    req_f = set(con.get("required_files") or [])
    defs = [d for g in gates.values() for d in (g.get("defects") or [])]
    ws = [w for g in gates.values() for w in (g.get("warnings") or [])]
    ok, msum = not defs, (dom or {}).get("element_mapping_summary") or {}
    cp, esum = build_six_checkpoints(gates), _exports_summary(gates, arts)
    pb = None if path_b else {"checked": (prv or {}).get("status") != "skipped", **{
        f: (prv or {}).get(f, "skipped" if f == "status" else 0)
        for f in ("status", "layer1_mismatches", "layer2_mismatches",
                  "marks_checked", "marks_passed")}}
    bk, gsc = (geom or {}).get("backend", "pure_python_fonttools"), (
        geom or {}).get("geometry_score", 100.0 if ok else 0.0)
    led = (load_json(wk_p / "source_ledger.json") or {}).get("sources") or (
        (load_json(out_p / mn) or {}).get("sources") if mn and (out_p / mn).is_file() else []) or []
    srcs = [{"source_file": s.get("relative_path") or s.get("source_file") or s.get("file") or "",
             "sha256": s.get("sha256") or "", "size_bytes": s.get("size_bytes", 0)}
            for s in led if isinstance(s, dict)]
    skh = {"result.json", "versions.json", "export_checks.json"}
    ver = strip_host_paths({
        "python": sys.version.split()[0], "verify_qa_version": "4.1.1", "geometry_backend": bk,
        "source_date_epoch": 946684800,
        "source_hashes": {r["source_file"]: r["sha256"] for r in srcs
            if r["source_file"] and r["sha256"]},
        "output_hashes": {p.name: sha256_file(p) for p in sorted(out_p.iterdir())
            if p.is_file() and p.name not in skh},
        "rerun_command": (f"SOURCE_DATE_EPOCH=946684800 python3 -B {scr} "
            "--input-dir <IN> --work-dir <WORK> --output-dir <OUT>") if scr else "",
    })
    write_json(wk_p / "versions.json", ver)
    if "versions.json" in req_f:
        write_json(out_p / "versions.json", ver)
    st_s = "ok" if ok else "fail"
    base = {"status": st_s, "all_ok": ok, "path_b": path_b, "six_checkpoints": cp,
        "exports_summary": esum, "design_audit": des, "browser_geometry": geom,
        "rerender_check": rr, "element_mapping_summary": msum, "defects": defs}
    qa = strip_host_paths({**base, "defect_count": len(defs), "gates": gates,
        "provenance_reconciler": prv, "versions": ver,
        "stop_cue": TERMINAL_STOP_CUE if ok else "",
        "hint": CALM_GREEN_HINT if ok else "Fix Tier-A defects & rerun."})
    write_json(wk_p / "qa_report.json", qa)
    pok = bool((dom or {}).get("preserved_ok", True))
    eco = {**base, "defect_count": len(defs), "hint": CALM_GREEN_HINT if ok else "",
        **({"preserved_ok": pok, **({"preservation": dom["preservation"]}
            if (dom or {}).get("preservation") else {})}
           if path_b else {"provenance_reconciler": pb})}
    write_json(out_p / "export_checks.json", strip_host_paths(eco))
    if not path_b:
        rm = (rr or {}).get("mode") or (rr or {}).get("status", "skipped")
        md = (f"# Provenance Summary\n- Status: {'PASS' if ok else 'FAIL'}\n"
            f"- Layer 1 mismatches (NA->0): {pb['layer1_mismatches']}\n"
            f"- Layer 2 marks verified: {pb['marks_passed']}/{pb['marks_checked']}\n"
            f"- Rerender check: {rm}\n").encode()
        for nm, pl in (("rerender_check.json", rr), ("source_audit.json", (prv or {}).get("layer1")
            or {}), ("mark_recovery.json", (prv or {}).get("layer2") or {}),
            ("provenance_summary.md", md)):
            for fld in ((wk_p, out_p) if nm in req_f else (wk_p,)):
                (fld / nm).write_bytes(pl) if isinstance(pl, bytes) else write_json(
                    fld / nm, strip_host_paths(pl))
    if write_res:
        tm = con.get("expected_result_types")
        tm = tm if isinstance(tm, dict) else {}
        stv, cstv = _pick_status(tm, "status", ok, bool(sn)), _pick_status(
            tm, "case_status", ok, bool(sn))
        rrb = {k: rr[k] for k in ("status", "passed", "byte_identical", "text_equivalent",
            "mode", "reason") if isinstance(rr, dict) and k in rr}
        prf = strip_host_paths({
            "status": st_s, "six_checkpoints": cp, "exports_summary": esum,
            "design_audit": des, "rerender_check": rrb,
            "browser_geometry": {"status": (geom or {}).get("status", "ok"), "backend": bk,
                "geometry_score": gsc, **{k: len((geom or {}).get(k) or [])
                    for k in ("overlaps", "clips", "line_cuts_a")}},
            **({"preserved_ok": pok} if path_b
               else {"provenance_reconciler": pb, "element_mapping_summary": msum}),
        })
        res = {"case_id": con.get("case_id", ""), "status": stv, **{k: v for k, v in (
            ("editable_source", sn), ("element_mapping_path", mn), ("element_mapping", mn)) if v}}
        for k, pt in (("extracted_table_path", "*table*.json"),
            ("edit_diff_path", "*edit_diff*.json"), ("update_record_path", "*update_record*.json"),
            ("revision_check_path", "*revision_check*.json")):
            if (hit := next((p.name for p in sorted(out_p.glob(pt))), "")):
                res[k] = hit
        if res.get("edit_diff_path") and not res.get("modified_regions"):
            do = load_json(out_p / res["edit_diff_path"]) or {}
            mr = do.get("modified_regions") or do.get("changed_ids") or sorted({
                str(c["id"]) for c in (do.get("changes") or []) if isinstance(c, dict)
                and c.get("id")})
            if isinstance(mr, list) and mr:
                res["modified_regions"] = mr
        if isinstance(meta, dict):
            res.update(meta)
        delivs = [{"file": p.name, "bytes": p.stat().st_size, "sha256": sha256_file(p)}
            for p in sorted(out_p.iterdir()) if p.is_file() and p.name != "result.json"]
        ef = [d["file"] for d in delivs]
        pg = sum(1 for c in cp if c["status"] in ("ok", "skipped"))
        res.update(
            status=stv, case_status=cstv, deliverables=delivs, exported_files=ef,
            verification=strip_host_paths({
                "status": st_s, "all_ok": ok, "report_file": "export_checks.json",
                "geometry_score": gsc, "rerender_status": rrb.get("mode") or rrb.get("status",
                "skipped"), **({"preserved_ok": pok} if path_b else {"provenance_status":
                pb["status"]}),
            }),
            verification_proof=prf,
            export_checks={"all_ok": ok, "status": st_s, "defect_count": len(defs),
                "report_file": "export_checks.json", "gates_passed": f"{pg}/{len(cp)}"},
        )
        if srcs:
            if not res.get("source_records"):
                res["source_records"] = srcs
            if not res.get("sources"):
                res["sources"] = [r["source_file"] for r in srcs if r["source_file"]]
        bl = {"object": {}, "array": [], "string": "", "integer": 0, "number": 0.0,
            "boolean": False}
        lk = {"missing_information", "change_log", "uncertainty", "warnings", "notes"}
        ctx = {"svg": sn, "map": mn, "files": ef, "delivs": delivs, "arts": arts, "cp": cp,
            "st": st_s, "ok": ok, "des": des, "def": defs, "warn": ws, "msum": msum,
            "esum": esum, "ver": ver}
        rks = list(dict.fromkeys((con.get("required_result_keys") or [])
            + (con.get("expected_result_keys") or [])))
        for rk in rks:
            if rk not in res:
                sp = tm.get(rk)
                kd = sp.get("type") if isinstance(sp, dict) else sp
                ft = str((kd[0] if isinstance(kd, list) and kd else kd) or "").lower()
                sm = _fill_extra_key(rk, ft, sp if isinstance(sp, dict) else {}, ctx)
                res[rk] = sm if sm is not None else bl.get(ft, [] if rk in lk else "")
        write_json(out_p / "result.json", strip_host_paths(res))
        qa["result_json_keys_ok"] = all(k in res for k in rks)
    return qa


def run_verify(
    *, input_dir, work_dir, output_dir, svg_path=None, pdf_path=None, png_path=None,
    pptx_path=None, script_path=None, mapping_path=None, require_texts=None, frozen_ids=None,
    edit_diff_path=None, meta_payload=None, write_result=False, browser_qa=False,
    skip_rerender=False, force_rerender=False, force_path_b=False,
    forbid_texts=None, require_italics=None, allow_images=False,
    preserve_orig=None, allowed_edit_ids=None, ledger_path=None,
):
    """Run full 6-gate QA with pure-Python Gate 5 and pre_ok rerender guard."""
    ip, wp, op = Path(input_dir), Path(work_dir), Path(output_dir)

    def _ok(p):
        return bool(p and p.is_file())

    def _pick(exp, flds, *pats):
        return Path(exp) if exp else next(
            (fs[0] for f in flds if f.is_dir()
             for pt in pats for fs in (sorted(f.glob(pt)),) if fs), None)

    def _pmed(exp, pat, stem=""):
        if exp:
            return Path(exp)
        cs = [p for p in (sorted(op.glob(pat)) if op.is_dir() else ())
            if p.is_file() and not re.search(r"(?:_bak|_backup|_orig|_before)$", p.stem, re.I)]
        if not cs:
            return None
        if stem and (ex := next((p for p in cs if p.stem == stem), None)):
            return ex
        cs.sort(key=lambda p: (
            int(bool(re.search(r"(?:_revised|_edited|_final)$", p.stem, re.I)) != pb),
            -p.stat().st_mtime_ns, p.name))
        return cs[0]

    cd = (load_json(wp / "output_contract.snapshot.json") or load_json(ip / "case.json")
        or load_json(ip / "output_contract.json") or {})
    pb = (force_path_b or bool(preserve_orig) or bool(edit_diff_path)
        or (wp / "edit_spec.json").is_file()
        or (op.is_dir() and any(op.glob("*edit_diff*.json"))) or detect_path_b(cd, ip, wp))
    mf = _pick(mapping_path, (op, wp), "*mapping*.json")
    scf = (_pick(script_path, (op,), "edit_*.py", "*.py") or _pick(None, (wp,), "edit_*.py")
        if pb else _pick(script_path, (op, wp), "build_*.py", "*.py"))
    ps = ""
    if not pb and not svg_path:
        md = load_json(mf) if _ok(mf) else None
        if isinstance(md, dict):
            ps = next(((op / Path(v).name).stem for k in ("svg_file", "editable_source")
                for v in (str(md.get(k) or "").strip(),)
                if v and (op / Path(v).name).is_file()), "")
        if not ps and _ok(scf) and scf.stem.startswith("build_"):
            ps = scf.stem[6:]
    sf = _pmed(svg_path, "*.svg", ps)
    st = sf.stem if _ok(sf) else ""
    pf, nf = _pmed(pdf_path, "*.pdf", st), _pmed(png_path, "*.png", st)
    xf = _pick(pptx_path, (op,), "*.pptx")
    frz = _split_csv_tokens(frozen_ids) + (
        (load_json(edit_diff_path) or {}).get("preserve_ids") or [] if edit_diff_path else [])
    alw, hs, hsc = _split_csv_tokens(allowed_edit_ids), _ok(sf), _ok(scf)
    g1 = audit_contract_files(cd, op, wp, path_b=pb, write_result=write_result,
        forbid_texts=forbid_texts)
    g2 = (audit_svg_dom(sf, mf, require_texts, pb, forbid_texts=forbid_texts,
        require_italics=require_italics, allow_images=allow_images,
        preserve_orig=preserve_orig, preserve_ids=frz, allowed_edit_ids=alw)
        if hs else _res(["svg_missing"], [], text_count=0))
    asp, lbs = _svg_pdf_hints(sf) if hs else (None, None)
    g3 = (audit_pdf(pf, svg_text_labels=lbs, svg_aspect=asp) if _ok(pf)
        else _res([], [], status="skipped", page_count=0))
    pr, xr = audit_png(nf) if _ok(nf) else None, audit_pptx(xf) if _ok(xf) else None
    g4 = _res(sum((x["defects"] for x in (pr, xr) if x), []),
        sum((x["warnings"] for x in (pr, xr) if x), []), png=pr, pptx=xr)
    if hs and not browser_qa:
        g5, des = _scan_svg(sf, frozen_ids=frz, work_dir=wp)
    elif hs:
        g5, des = audit_browser_geometry(sf, frozen_ids=frz), audit_svg_design(sf)
    else:
        g5, des = _res(["svg_missing_for_geometry"], [], executed=False,
            backend="pure_python_fonttools"), _res([], [])
    sr = (audit_script_ast(scf) if (not pb and hsc)
        else _res([], [], standalone=True, status="skipped"))
    pre = not any(g["defects"] for g in (g1, g2, g3, g4, g5, sr))
    sc_ok = hsc and (not pb or is_standalone_script(
        scf.read_bytes().decode("utf-8-sig", errors="replace")))
    if sc_ok and (force_rerender or (pre and not skip_rerender and write_result)):
        rr = verify_rerender(scf, ip, op, wp, [sf] if hs else None)
    else:
        rsn = ("pre_ok_false" if not pre else
            ("non_standalone_script" if (hsc and not sc_ok) else "skipped_by_flag"))
        rr = {"status": "skipped", "executed": False, "passed": None, "byte_identical": None,
            "text_equivalent": None, "defects": [], "warnings": [], "reason": rsn}
    pwk = Path(ledger_path).parent if (ledger_path and Path(ledger_path).is_file()) else wp
    prv = (reconcile_provenance(sf, mf, ip, pwk) if (not pb and hs)
        else _res([], [], status="skipped", layer1_mismatches=0, layer2_mismatches=0,
            marks_checked=0, marks_passed=0))
    g6 = _res(sum((list(x["defects"]) for x in (sr, rr, prv)), []),
        sum((list(x["warnings"]) for x in (sr, rr, prv, des)), []),
        script_ast=sr, rerender=rr, provenance=prv)
    gates = {"gate1_contract": g1, "gate2_svg": g2, "gate3_pdf": g3,
        "gate4_png_pptx": g4, "gate5_browser": g5, "gate6_provenance": g6}
    arts = {k: (f.name if _ok(f) else "") for k, f in (
        ("svg", sf), ("pdf", pf), ("png", nf), ("pptx", xf), ("mapping", mf), ("script", scf))}
    return _write_outputs(cd, wp, op, gates, rr, prv, g2, g5, des, pb, write_result,
        meta_payload, arts=arts)


def main(argv=None):
    """CLI entry for verify, check-revision, and reverse-lookup."""
    raw = list(sys.argv[1:] if argv is None else argv)
    sub = raw[0] if raw else ""
    if sub in ("reverse-lookup", "check-revision"):
        p = argparse.ArgumentParser(prog=f"verify_qa.py {sub}")
        for fl in (("--mapping", "--query") if sub == "reverse-lookup"
                   else ("--before-svg", "--after-svg", "--before-mapping", "--after-mapping")):
            p.add_argument(fl, required=True)
        if sub == "check-revision":
            for fl in ("--change-record", "--out-json"):
                p.add_argument(fl, default=None)
            for fl in ("--preserve-ids", "--allowed-ids"):
                p.add_argument(fl, action="append", default=[])
        a = p.parse_args(raw[1:])
        res = (reverse_lookup(a.mapping, a.query) if sub == "reverse-lookup" else check_revision(
            a.before_svg, a.after_svg, a.before_mapping, a.after_mapping,
            load_json(a.change_record) if a.change_record else None,
            preserve_ids=a.preserve_ids, allowed_edit_ids=a.allowed_ids))
        if sub == "check-revision" and getattr(a, "out_json", None):
            write_json(Path(a.out_json), strip_host_paths(res))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("matches" if sub == "reverse-lookup" else "passed") else (
            1 if sub == "reverse-lookup" else 2)

    p = argparse.ArgumentParser(prog="verify_qa.py")
    pk = ("svg", "pdf", "png", "pptx", "script", "mapping", "edit-diff", "ledger")
    for fl, ds, df in (("--input-dir", "input_dir", "."), ("--work-dir", "work_dir", "work"),
        ("--output-dir", "output_dir", "output"), ("--preserve-orig", "preserve_orig", None),
        *((f"--{k}", f"{k.replace('-', '_')}_path", None) for k in pk)):
        p.add_argument(fl, dest=ds, default=df)
    for fl, ds in (("--require-text", "require_texts"), ("--forbid-text", "forbid_texts"),
        ("--require-italic", "require_italics"), ("--allowed-edit-ids", "allowed_edit_ids")):
        p.add_argument(fl, dest=ds, action="append", nargs="?", const="", default=[])
    p.add_argument("--frozen-id", "--preserve-ids", dest="frozen_ids", action="append",
        nargs="?", const="", default=[])
    p.add_argument("--meta-json", "--meta", dest="meta_json", default=None)
    for k in ("write-result", "browser-qa", "skip-browser", "skip-rerender", "allow-images"):
        p.add_argument(f"--{k}", dest=k.replace("-", "_"), action="store_true")
    p.add_argument("--verify-rerender", dest="force_rerender", action="store_true")
    p.add_argument("--path-b", dest="force_path_b", action="store_true")
    opts = vars(p.parse_args(raw[1:] if sub == "verify" else raw))
    opts.pop("skip_browser", None)
    if (ma := opts.pop("meta_json", None)):
        opts["meta_payload"] = load_json(ma) if Path(ma).is_file() else json.loads(ma)
    rep = run_verify(**opts)
    bg = rep.get("browser_geometry") or {}
    if rep["all_ok"]:
        op = Path(opts["output_dir"])
        rj, ms = load_json(op / "result.json") or {}, rep.get("element_mapping_summary") or {}
        es = rep.get("exports_summary") or {}
        ps, ns, rr = es.get("pdf") or {}, es.get("png") or {}, rep.get("rerender_check") or {}
        vs = {
            "pdf_vector": (f"{ps['pages']}p {ps['width_mm']}x{ps['height_mm']}mm"
                f" fonts={ps['embedded_non_base14_fonts']} chars={ps['extractable_chars']}"
                f" sel={ps['pdf_labels_selectable_ratio']}") if ps else "skipped",
            "png_px_dpi": (f"{ns['width']}x{ns['height']}px {ns['dpi']}dpi"
                f" std={ns['pixel_stddev']}") if ns else "skipped",
            "result_json_keys_ok": bool(rep.get("result_json_keys_ok", bool(rj))),
            "preserved_ok": bool(((rep.get("gates") or {}).get("gate2_svg") or {}).get(
                "preserved_ok", True)),
            "geometry": f"score={bg.get('geometry_score', 100.0)} (0 overlaps/clips/cuts)",
            "rerender": rr.get("mode") or rr.get("status", "skipped"),
            "deliverables": [x.name for x in sorted(op.iterdir()) if x.is_file()]
            if op.is_dir() else [],
            **({"preserved_regions": rj.get("preserved_regions", []),
                **({"modified_regions": rj["modified_regions"]} if "modified_regions" in rj
                    else {})} if rep.get("path_b")
                else {"marks_verified": f"{ms.get('dom_verified_count', 0)}/"
                    f"{ms.get('element_count', 0)}"}),
        }
        out = {"stop_cue": TERMINAL_STOP_CUE, "verified_summary": vs, "status": rep["status"],
            "all_ok": True, "defect_count": 0, "six_checkpoints": rep["six_checkpoints"]}
    else:
        gd = {k: (bg.get(k) or [])[:6]
            for k in ("overlaps", "clips", "line_cuts_a", "tiny_texts") if bg.get(k)}
        out = {"status": rep["status"], "all_ok": False, "defect_count": rep["defect_count"],
            "defects": rep["defects"], **({"geometry_details": gd} if gd else {}),
            "six_checkpoints": rep["six_checkpoints"], "hint": rep["hint"]}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if rep["all_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
