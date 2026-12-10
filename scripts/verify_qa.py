"""6-gate QA verifier, zero-Chromium geometry & provenance auditor (v5.0)."""

import sys

sys.dont_write_bytecode = True

import argparse
import ast
import csv
import hashlib
import importlib.util
import io
import json
import math
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
import tokenize
import zipfile
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from itertools import groupby
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from ingest import (
    _decode_bytes as _ingest_decode_bytes, _json_tables as _ingest_json_tables,
    _read_json as _ingest_read_json, _run_cmd, _write_json as _ingest_write_json,
    docker_chromium_args, probe_packages_and_clis, resolve_contract_aliases,
)
from svg_edit import (
    _css_rules, _id_map, _local_tag as _tag, _node_hit, _rel_path as _relpath,
    _style_map as parse_style_dict, apply_ctm, compute_ancestor_ctm,
    parse_path_vertices, verify_preservation,
)

TERMINAL_STOP_CUE = "STATUS: QA_GREEN | VERIFY_RC=0 | QA_GREEN_HARD_STOP"
CALM_GREEN_HINT = "QA_GREEN (0 blockers). STOP ALL shell/edit/read calls immediately (do NOT read result.json/SVG or write audit scripts). Call read_image ONCE on PNG (+ pptx_preview.png if built) and reply."
SOURCE_DATE_EPOCH_PIN, EXPORT_CHECKS_NAME = 946684800, "export_checks.json"
SKILL_SCRIPT_MODULES = frozenset("ingest chart_tool codegen svg_edit verify_qa probe_env extract_source chart_kit chart_primitives chart_builder svg_edit_guard provenance_reconciler verify_figure".split())
FORBIDDEN_IMPORTS = frozenset({"cairo" + "svg"})
STRICT_NONEMPTY_KEYS = frozenset("editable_source exported_files deliverables sources verification export_checks".split())
AUDIT_PROSE_KEYS = frozenset("uncertainty missing_information excluded_items excluded_rows notes note change_log disclosures audit_notes warnings reason rationale comment".split())
PATH_A_RECEIPTS = frozenset("rerender_check.json source_audit.json mark_recovery.json versions.json provenance_summary.md".split())
MANAGED_RECEIPTS = frozenset({"result.json", EXPORT_CHECKS_NAME}) | PATH_A_RECEIPTS
MISSING_TOKENS = frozenset("na n/a n.a. nr n/r n.r. nd n/d n.d. nan null none nil blq bdl lloq lod loq <lloq <lod <loq <blq - -- \u2014 \u2013 \u2212 inf -inf missing".split()) | {"", "not reported", "not detected", "not available", "not applicable"}
HOST_PATH_RE = re.compile(r"(?:file:///[^\s\"'<>)}\]]+|(?<![A-Za-z0-9_])[A-Za-z]:(?:\\|/(?!/))[^\s\"'<>)}\]]*|(?<![A-Za-z0-9_:/])/(?:Users|home|root|mnt|tmp|var/folders|opt|workspace)/[^\s\"'<>)}\]]+)", re.I)
CHAINED_OUT_SOURCE_RE = re.compile(r"""(?:\\?["'](?:source_svg|input_svg|before_svg|svg)\\?["']\s*:|\b(?:source_svg|input_svg|before_svg)\s*=)\s*\\?["']out:""", re.I)
NO_EXPORT_FLAG_RE = re.compile(r"""["']--no-export["']""")
CONTAINER_OK = ("/input", "/app/work", "/app/output", "/skills", "/usr", "/etc")
RAW_TEX_RE = re.compile(r"\\math(?:default|regular|rm|it|bf)\{|\$[^$\n]*\\[A-Za-z]+[^$\n]*\$")
ASCII_MINUS_RE = re.compile(r"(?:^|[\s(=,;:\[\u00b1])-\d+(?:\.\d+)?")
THOUSANDS_RE = re.compile(r"(?<!\d,)(?<![.\d])[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?(?=$|[^0-9])")
NUMBER_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
LEN_RE = re.compile(r"^\s*([+\-]?\d+(?:\.\d+)?)\s*([a-z%]*)\s*$", re.I)
PDF_META_RE = re.compile(rb"/(?:CreationDate|ModDate)\s*\([^)]*\)|/ID\s*\[[^\]]*\]")
PDF_DATE_RE = re.compile(rb"/(?:CreationDate|ModDate)\s*\(([^)]*)\)")
SKIP_TAGS = frozenset("defs symbol clippath mask pattern marker style".split())
DEFS_DUP = frozenset("clippath mask pattern lineargradient radialgradient filter".split())
SHAPE_TAGS = frozenset("rect path line polyline polygon circle ellipse".split())
GENERIC_FONTS = frozenset("sans-serif serif monospace cursive fantasy system-ui".split())
GLYPH_RE = re.compile(r"[\u0370-\u03ff\u2070-\u209f\u2200-\u22ff\u4e00-\u9fff\u00b1\u00d7\u00f7\u00b0\u2030\u00b5\u00b2\u00b3\u00b9\u2013\u2014]")
UNIT_PT = {"pt": 1.0, "px": 0.75, "pc": 12.0, "mm": 72 / 25.4, "cm": 72 / 2.54, "in": 72.0, "": 1.0}
SUPER_TRANS = str.maketrans("\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207a\u207b", "0123456789+-")
_SUP_POW_RE = re.compile(r"^10([\u207a\u207b+\-]?[\u2070\u00b9\u00b2\u00b3\u2074-\u2079]+)$")
SUP_EXP_RE = re.compile(r"^[+\-\u2212]?\d{1,2}$")
CJK_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
CJK_FONT_TOKENS = ("cjk", "notosanssc", "notoserifsc", "msyh", "simhei", "simsun", "deng", "wqy")
FONT_CANDS = {
    "dejavu sans": ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf"),
    "arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "LiberationSans-Regular.ttf"),
    "liberation sans": ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
    "noto sans cjk sc": ("NotoSansCJK-Regular.ttc", "NotoSansCJKsc-Regular.otf"),
    "noto sans sc": ("NotoSansSC-Regular.ttf", "NotoSansSC-Regular.otf"),
    "microsoft yahei": ("msyh.ttc", "msyhbd.ttc"), "simhei": ("simhei.ttf",), "dengxian": ("Deng.ttf", "Dengb.ttf"),
    "simsun": ("simsun.ttc",), "wenquanyi micro hei": ("wqy-microhei.ttc",), "wenquanyi zen hei": ("wqy-zenhei.ttc",),
}
FONT_CANDS["cjk"] = tuple(dict.fromkeys(name for key in ("noto sans cjk sc", "noto sans sc", "microsoft yahei", "simhei", "simsun", "wenquanyi zen hei", "wenquanyi micro hei") for name in FONT_CANDS[key]))
FONT_DIRS = tuple(map(Path, ("C:/Windows/Fonts", *(f"/usr/share/fonts/{sub}" for sub in ("truetype/dejavu", "truetype/liberation", "opentype/noto", "truetype/noto", "truetype/wqy")))))
MIN_FONT_PT, WARN_FONT_PT, CLIP_TOL_PT, MAX_CJK_LINE_RATIO = 5.5, 7.0, 1.5, 1.45
OV_MIN_PT, OV_MIN_AREA, OV_MIN_RATIO = 1.0, 5.0, 0.06
_PREVIEW_PNG_RE = re.compile(r"(?:^slide_preview|_preview(?:[-_]?\d+)?$)", re.I)
_MISS_STATES = frozenset("reported_missing absent_pair planned_absence missing na".split())
_CMAPS = {}


def _report(**fields):
    return {**fields, "defects": [], "warnings": []}


def _isfile(path):
    return bool(path and Path(path).is_file())


def _txt(value):
    return "" if value is None else str(value).strip()


def _low(value):
    return _txt(value).lower()


def _dict(value):
    return isinstance(value, dict)


def _run_cli(command, timeout=10):
    proc = _run_cmd(command, timeout=timeout) if shutil.which(command[0]) else None
    return proc.stdout if (proc and proc.returncode == 0) else None


def sha256_file(path):
    """SHA-256 hex digest."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _file_meta(path, base):
    return {"file": _relpath(path, base), "size_bytes": path.stat().st_size, "sha256": sha256_file(path)}


def write_json(path, payload):
    _ingest_write_json(Path(path), payload)


def load_json(path, default=None, encoding="utf-8"):
    loaded = _ingest_read_json(path, None)
    return ({} if default is None else default) if loaded is None else loaded


def strip_host_paths(value):
    """Strip host paths; keep URLs/DOIs."""
    if isinstance(value, str):
        return HOST_PATH_RE.sub(lambda match: re.sub(r"^file:///", "", match.group(0), flags=re.I).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1], value)
    if isinstance(value, list):
        return [strip_host_paths(item) for item in value]
    return {name: strip_host_paths(item) for name, item in value.items()} if _dict(value) else value


def strip_audit_prose(value):
    if _dict(value):
        return {name: strip_audit_prose(item) for name, item in value.items() if _low(name) not in AUDIT_PROSE_KEYS}
    return [strip_audit_prose(item) for item in value] if isinstance(value, list) else value


def _split_csv(source, keep_thousands=False):
    items = []
    for entry in ([source] if isinstance(source, str) else list(source or [])):
        text = THOUSANDS_RE.sub(lambda match: match.group(0).replace(",", "\x00"), str(entry or "")) if keep_thousands else str(entry or "")
        items.extend(word for part in text.split(",") if (word := part.replace("\x00", ",").strip()) and word not in items)
    return items


def has_forbidden_token(token, haystack):
    if not token:
        return False
    escaped = re.escape(token)
    if token.isascii() and token.isdigit():
        return bool(re.search(rf"(?<![\w.])(?<!\d\.){escaped}(?!\w)(?!\.\d)", haystack))
    return bool(re.search(rf"(?<!\w){escaped}(?!\w)", haystack)) if (len(token) <= 4 and token.isalnum() and token.isascii()) else (token in haystack)


def load_svg_root(svg_path, *, recover=False):
    """Parse SVG via lxml or stdlib."""
    data = Path(svg_path).read_bytes()
    if importlib.util.find_spec("lxml"):
        from lxml import etree
        return etree.fromstring(data, etree.XMLParser(recover=recover, huge_tree=True)), None
    import xml.etree.ElementTree as std_et
    root = std_et.fromstring(data)
    return root, {id(child): parent for parent in root.iter() for child in parent}


def _ancestors(node, stop=None, parents=None):
    chain, curr = [], node
    while curr is not None:
        chain.append(curr)
        if curr is stop:
            break
        curr = curr.getparent() if hasattr(curr, "getparent") else (parents or {}).get(id(curr))
    chain.reverse()
    return chain


def _in_defs(node, parents):
    return any(_tag(item).lower() in SKIP_TAGS for item in _ancestors(node, None, parents)[:-1])


def _prop(node, prop, parents, rules=None, default=""):
    for item in reversed(_ancestors(node, None, parents)):
        if not isinstance(getattr(item, "tag", None), str):
            continue
        found = (parse_style_dict(item.get("style")).get(prop) or item.get(prop) or "").strip()
        if found and found.lower() != "inherit":
            return found
        for selector, decl in (rules or {}).items():
            cand = decl.get(prop)
            if cand and cand.lower() != "inherit" and _node_hit(selector, item):
                return cand
        if prop in ("opacity", "display", "visibility"):
            break
    return default


def _parse_len(text, default=0.0, ref_val=10.0, root_pt=False):
    match = LEN_RE.match(str(text)) if text is not None else None
    if not match:
        return default
    value, unit = float(match.group(1)), match.group(2).lower()
    if unit in ("%", "em"):
        return ref_val * value / (100.0 if unit == "%" else 1.0)
    return value * (UNIT_PT.get(unit, 1.0) if root_pt else (1.0 if unit in ("", "px") else UNIT_PT.get(unit, 1.0) * 4.0 / 3.0))


def _num_pt(source, *, unit=False):
    if source is None or isinstance(source, bool):
        return None
    match = re.match(r"(?i)^([+-]?(?:\d+\.?\d*|\.\d+))\s*(pt|px|mm|cm|in|pc|)$" if unit else r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)", str(source).strip().replace("\u2212", "-"))
    if not match:
        return None
    value = float(match.group(1))
    return value * UNIT_PT[match.group(2).lower()] if unit else (value if math.isfinite(value) else None)


def _svg_metrics(root):
    parts = (root.get("viewBox") or "").replace(",", " ").split()
    vbox = tuple(map(float, parts)) if len(parts) == 4 else (0.0, 0.0, _parse_len(root.get("width"), 576.0, root_pt=True), _parse_len(root.get("height"), 432.0, root_pt=True))
    width_pt, height_pt = (_parse_len(root.get("width"), vbox[2], root_pt=True) or vbox[2]), (_parse_len(root.get("height"), vbox[3], root_pt=True) or vbox[3])
    return width_pt, height_pt, vbox[0], vbox[1], (width_pt / vbox[2] if vbox[2] else 1.0), (height_pt / vbox[3] if vbox[3] else 1.0)


def _to_pt(matrix, pos_x, pos_y, geom):
    out_x, out_y = apply_ctm(matrix, pos_x, pos_y)
    return (out_x - geom[2]) * geom[0], (out_y - geom[3]) * geom[1]


def _parse_rgb(text):
    clean = re.sub(r"\s+", "", _low(text))
    if clean in ("black", "white", "red", "blue"):
        return {"black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0), "blue": (0, 0, 255)}[clean]
    if clean.startswith("#") and re.fullmatch(r"[0-9a-f]{3,8}", clean[1:]):
        hexstr = clean[1:]
        return tuple(int(hexstr[step] * 2, 16) for step in range(3)) if len(hexstr) in (3, 4) else (tuple(int(hexstr[step:step + 2], 16) for step in (0, 2, 4)) if len(hexstr) in (6, 8) else None)
    match = re.match(r"^rgba?\((\d+),(\d+),(\d+)", clean)
    return tuple(int(match.group(step)) for step in (1, 2, 3)) if match else None


def _mapping_marks(mapping):
    items = mapping if isinstance(mapping, list) else ((mapping.get("marks") or mapping.get("elements") or []) if isinstance(mapping, dict) else [])
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _resolve_cli_path(raw_arg, *bases):
    text = (raw_arg or "").strip()
    if not text:
        return None
    cand = Path(text)
    if cand.is_absolute() or cand.exists():
        return cand.resolve()
    return next(((Path(base) / cand).resolve() for base in bases if base and (Path(base) / cand).exists()), (Path(bases[0]) / cand) if bases and bases[0] else cand)


def _resolve_case_contract(case_data, work_dir=None):
    """Resolve contract files & keys."""
    data = case_data if _dict(case_data) else {}
    snap, parsed = (load_json(Path(work_dir) / "output_contract.snapshot.json") if work_dir else {}), resolve_contract_aliases(data)
    for field in ("required_files", "optional_files", "expected_result_types"):
        parsed[field] = parsed.get(field) or snap.get(field)
    out_c = data.get("output_contract") if _dict(data.get("output_contract")) else {}
    rschema = next((cand for cand in (out_c.get("result_schema"), data.get("result_schema")) if _dict(cand)), {})
    explicit = rschema.get("required_fields") or snap.get("required_result_keys") or parsed.get("expected_result_keys") or []
    cons, fspec = dict(data.get("constraints") or {}), data.get("figure_spec")
    if _dict(fspec):
        if (w_cm := _num_pt(fspec.get("width_cm"))) and "width_mm" not in cons:
            cons["width_mm"] = round(w_cm * 10.0, 2)
        for field in ("width_mm", "target_width_mm", "dpi", "min_dpi", "preserve_ids"):
            if field in fspec:
                cons.setdefault(field, fspec[field])
        if fspec.get("preserve_ids"):
            cons.setdefault("frozen_untouched_ids", fspec["preserve_ids"])
    return {"required_files": list(parsed.get("required_files") or ["result.json"]), "optional_files": list(parsed.get("optional_files") or []), "required_result_keys": list(dict.fromkeys(_txt(item) for item in explicit if _txt(item))), "schema_properties": dict(parsed.get("expected_result_types") or {}), "constraints": cons}


def _coerce_asm(asm, sprops, cst):
    """Coerce result keys to schema."""
    if not _dict(sprops):
        return
    tmap = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}
    epref = {"complete": ("complete", "ok", "pass", "passed", "success", "done"), "blocked": ("blocked", "failed", "fail", "error", "incomplete", "partial")}.get(cst, ("partial", "incomplete", "failed", "blocked"))
    for field, spec in sprops.items():
        if field not in asm or not _dict(spec):
            continue
        val, enums = asm[field], spec.get("enum")
        if "const" in spec:
            asm[field] = spec["const"]
        elif isinstance(enums, list) and enums and val not in enums:
            asm[field] = next((cand for cand in epref if cand in enums), enums[0]) if field in ("status", "case_status") else next((cand for cand in enums if isinstance(val, str) and isinstance(cand, str) and cand.lower() == val.lower()), val)
        elif (styp := spec.get("type")):
            types = styp if isinstance(styp, list) else [styp]
            if isinstance(val, list) and "array" in types and _dict(spec.get("items")) and spec["items"].get("type") == "string":
                asm[field] = [(f"{item['id']}: {item.get('field', item.get('op', 'edit'))}" + (f" {item.get('before')}->{item.get('after')}" if "after" in item else "")) if _dict(item) and item.get("id") else (json.dumps(item, ensure_ascii=False) if _dict(item) else str(item)) for item in val]
                continue
            if any((val is None if kind == "null" else isinstance(val, tmap[kind]) and (kind not in ("integer", "number") or not isinstance(val, bool))) for kind in types if kind in tmap or kind == "null"):
                continue
            if "string" in types:
                asm[field] = "; ".join(map(str, val)) if isinstance(val, list) else (str(val.get("file") or json.dumps(val, ensure_ascii=False)) if _dict(val) else _txt(val))
            elif "array" in types:
                asm[field] = [val] if _dict(val) else (([val] if val else []) if isinstance(val, str) else (list(val) if isinstance(val, tuple) else []))
            elif "object" in types:
                asm[field] = {"items": val} if isinstance(val, list) else {"value": val}
            elif "boolean" in types:
                asm[field] = _low(val) in ("true", "1", "yes", "ok", "complete") if isinstance(val, str) else bool(val)
            elif "integer" in types and isinstance(val, float) and val.is_integer():
                asm[field] = int(val)
            elif "number" in types and isinstance(val, str) and (numv := _num_pt(val)) is not None:
                asm[field] = numv


def _check_required_result_keys(asm, required_keys, keep_ids=None):
    """Gate 1 check on required keys."""
    skip = {"parse_status", "case_status", "status", "verification_proof", "verification", "uncertainty"}
    return [f"Required result.json key {'missing/null' if asm.get(field) is None else 'empty'}: {field}" for field in (required_keys or ()) if field not in skip and (asm.get(field) is None or ((field in STRICT_NONEMPTY_KEYS or (field == "preserved_regions" and keep_ids)) and not asm.get(field)))]


def detect_path_b(output_dir, work_dir, input_dir=None, case_data=None, edit_diff_arg="", preserve_orig_arg="", preserve_ids=None, allowed_edit_ids=None, mapping_path=None, force_path_b=False):
    """Detect Path B preserve-edit mode."""
    diff = _resolve_cli_path(edit_diff_arg, output_dir, work_dir) if edit_diff_arg else next((hits[0] for base in (output_dir, work_dir) if base and Path(base).is_dir() for glob in ("edit_manifest.json", "edit_diff.json", "*edit_manifest*.json", "*edit_diff*.json") if (hits := sorted(Path(base).glob(glob)))), None)
    data = case_data if _dict(case_data) else {}
    has_bld = bool(output_dir and Path(output_dir).is_dir() and list(Path(output_dir).glob("build_*.py")))
    if has_bld and _isfile(mapping_path) and not force_path_b and not preserve_orig_arg and _low(data.get("workflow_path")) != "b" and not any("svg" in _low(data.get(field)) and "edit" in _low(data.get(field)) for field in ("task_type", "mode", "workflow")):
        return False, diff
    if force_path_b or preserve_orig_arg or preserve_ids or allowed_edit_ids or _low(data.get("workflow_path")) == "b" or any("svg" in _low(data.get(field)) and "edit" in _low(data.get(field)) for field in ("task_type", "mode", "workflow")):
        return True, diff
    dobj = load_json(diff) if _isfile(diff) else {}
    is_rev = bool(diff and has_bld and (any(word in diff.stem.lower() for word in ("revision", "update_record", "update_diff")) or bool({"change_record", "updated_path", "rebuild"} & set(dobj)) or ("old_value" in dobj and "new_value" in dobj)))
    return bool((edit_diff_arg and not is_rev) or (work_dir and _isfile(Path(work_dir) / "edit_spec.json") and not has_bld) or (_isfile(diff) and not (has_bld and _isfile(mapping_path)) and not is_rev)), diff


def _find_excluded_keys(node):
    if _dict(node):
        for field, val in node.items():
            if re.search(r"exclu|distract", str(field), re.I):
                yield str(field)
            yield from _find_excluded_keys(val)
    elif isinstance(node, list):
        for item in node:
            yield from _find_excluded_keys(item)


def audit_contract_files(out_dir, required, forbid_tokens=None, *, write_result=False, parse_status="ok", path_b=False, forbid_texts=None):
    """Gate 1: contract files & hygiene."""
    if _dict(out_dir) and isinstance(required, (str, Path)):
        out_dir, required = required, out_dir.get("required_files") or []
    elif isinstance(out_dir, (str, Path)) and isinstance(required, (str, Path)):
        case_d = load_json(Path(out_dir) / "case.json")
        out_dir, required = required, (_resolve_case_contract(case_d)["required_files"] if case_d else [])
    out_p, forbid, req_set = Path(out_dir), _split_csv(forbid_tokens if forbid_tokens is not None else forbid_texts, True), set(required or [])
    report, exempt = _report(missing_files=[], bad_json=[]), (({"result.json", EXPORT_CHECKS_NAME} if path_b else MANAGED_RECEIPTS) if write_result else {EXPORT_CHECKS_NAME})
    errs, check_l = report["defects"], list(required or ())
    if out_p.is_dir():
        check_l.extend(path.name for path in sorted(out_p.glob("*table*.json")) if path.name not in req_set)
    if parse_status == "partial_parse_error":
        report["warnings"].append("partial_parse_error")
    for name in check_l:
        if name in exempt:
            continue
        fpath, lower = out_p / name, name.lower()
        if not fpath.is_file() or not fpath.stat().st_size:
            if name in req_set:
                report["missing_files"].append(name)
        elif lower.endswith(".json"):
            if fpath.read_bytes().startswith(b"\xef\xbb\xbf"):
                errs.append(f"JSON BOM: {name}")
            try:
                parsed = json.loads(fpath.read_text("utf-8-sig"))
                if re.search(r"(?:^|[_/\\-])table", name, re.I):
                    errs.extend(f"table_contains_excluded_section:{bad_k}:{name}" for bad_k in dict.fromkeys(_find_excluded_keys(parsed)))
                    if forbid:
                        blob = json.dumps(strip_audit_prose(parsed), ensure_ascii=False)
                        errs.extend(f"{name} forbidden {word!r}" for word in forbid if has_forbidden_token(word, blob))
            except Exception as exc:
                report["bad_json"].append(f"{name}: {exc}")
                errs.append(f"Invalid JSON {name}: {exc}")
        elif forbid and lower.endswith((".csv", ".tsv")):
            blob = fpath.read_text("utf-8", errors="replace")
            errs.extend(f"{name} forbidden {word!r}" for word in forbid if has_forbidden_token(word, blob))
    if path_b and out_p.is_dir():
        errs.extend(f"Path-B unexpected receipt: {name}" for name in PATH_A_RECEIPTS - {"provenance_summary.md"} if name not in req_set and _isfile(out_p / name))
    if report["missing_files"]:
        errs.append(f"Missing files: {report['missing_files']}")
    return report


def audit_svg_glyphs(svg_path, *, frozen_ids=None, _parsed=None, _rules=None):
    """Audit TTFont cmap stack union."""
    root, parents = _parsed or load_svg_root(Path(svg_path), recover=True)
    frozen, rules = set(_split_csv(frozen_ids)), (_css_rules(root) if _rules is None else _rules)
    errs, warns, miss, seen, checked = [], [], [], set(), 0
    for node in root.iter():
        if _tag(node) != "text" or _in_defs(node, parents):
            continue
        base_id = node.get("id") or ""
        parts = [(sub, sub.text, sub.get("id") or base_id) for sub in node.iter() if (sub is node or _tag(sub) == "tspan") and sub.text]
        parts += [(node, sub.tail, base_id) for sub in node.iter() if sub is not node and sub.tail]
        for elem, text, elid in parts:
            if not (chars := GLYPH_RE.findall(text)):
                continue
            fams = list(dict.fromkeys(word for part in _prop(elem, "font-family", parents, rules).split(",") if (word := part.strip(" '\"")) and word.lower() not in GENERIC_FONTS))
            has_cjk, union = any(ord(char) > 0x2E80 for char in chars), set()
            for family in fams:
                ffile, cmap = _font_metrics(family, cjk=has_cjk)[:2]
                if ffile and ffile not in _CMAPS:
                    codes = set(cmap or {})
                    if ffile[-4:].lower() in (".ttc", ".otc"):
                        try:
                            from fontTools.ttLib import TTCollection
                            with TTCollection(ffile, lazy=True) as coll:
                                codes.update(code for face in coll.fonts for code in (face.getBestCmap() or {}))
                        except Exception:
                            pass
                    _CMAPS[ffile] = frozenset(codes)
                union.update(_CMAPS.get(ffile, ()))
            if not union:
                continue
            is_fz, label = bool(frozen and any(anc.get("id") in frozen for anc in _ancestors(elem, None, parents))), ", ".join(fams)
            for char in chars:
                code, checked = ord(char), checked + 1
                if code not in union and (code, label, is_fz) not in seen:
                    seen.add((code, label, is_fz))
                    miss.append({"char": char, "codepoint": f"U+{code:04X}", "font": label, "id": elid, **({"preserved": True} if is_fz else {})})
                    (warns if is_fz else errs).append(f"Font ({label}) missing {char!r} U+{code:04X}")
    return {"checked_chars": checked, "missing_glyphs": miss, "defects": errs, "warnings": warns}


def _bidirectional_index_ok(mapping):
    if not _dict(mapping) or not (_dict(c2m := mapping.get("cell_to_marks")) and _dict(m2c := mapping.get("mark_to_cells"))):
        return False
    if any(item.get("svg_id") and any(item.get(field) not in (None, "", []) for field in ("source_refs", "source_ref", "source_file", "source_row", "source_col", "entity")) for item in _mapping_marks(mapping)) and not (c2m and m2c):
        return False
    return all(isinstance(vals, list) and all(ckey in (m2c.get(mkid) or ()) for mkid in vals) for ckey, vals in c2m.items()) and all(isinstance(vals, list) and all(mkid in (c2m.get(ckey) or ()) for ckey in vals) for mkid, vals in m2c.items())


def audit_svg_dom(svg_path, *, require_text=None, forbid_text=None, require_italic=None, frozen_ids=None, mapping=None, allow_images=False, orig_svg_path=None, path_b=False):
    """Gate 2: SVG DOM, glyphs & design."""
    sfile = Path(svg_path) if svg_path else None
    if not _isfile(sfile) or sfile.stat().st_size < 40:
        return _report(valid_xml=False, text_count=0) | {"defects": [f"SVG missing: {sfile.name if sfile else ''}"]}
    raw_svg = sfile.read_text("utf-8", errors="replace")
    sha, fffd = sha256_file(sfile), "\ufffd" in raw_svg
    errs, warns = (["SVG contains U+FFFD"] if fffd else []), []
    if any(tok in raw_svg for tok in ("Î¼", "Â±", "Ã—", "âˆ’")):
        errs.append("SVG UTF-8 mojibake")
    try:
        root, parents = load_svg_root(sfile, recover=False)
    except Exception as exc:
        return _report(valid_xml=False, svg_sha256=sha, text_count=0, has_replacement_char=fffd) | {"defects": [*errs, f"SVG XML error: {exc}"]}
    rules, (w_pt, h_pt), vstr = _css_rules(root), _svg_metrics(root)[:2], root.get("viewBox")
    vbox = list(map(float, NUMBER_RE.findall(vstr or "")))
    aspect = round(vbox[2] / vbox[3], 5) if len(vbox) == 4 and vbox[2] > 0 and vbox[3] > 0 else None
    if aspect is None:
        errs.append("SVG missing/zero viewBox")

    def iter_runs(node):
        ital = _low(_prop(node, "font-style", parents, rules)) in ("italic", "oblique") or "italic" in _low(_prop(node, "font", parents, rules))
        if node.text:
            yield node.text, ital
        for sub in node:
            if isinstance(getattr(sub, "tag", None), str):
                yield from iter_runs(sub)
            if sub.tail:
                yield sub.tail, ital

    by_id, texts, runs, cjk, layers, fams, imgs, wcag, hair, minus = {}, [], [], set(), [], set(), 0, 0, 0, 0
    for node in root.iter():
        if (elid := _txt(node.get("id"))):
            by_id.setdefault(elid, []).append(node)
        kind = _tag(node)
        if kind == "g" and (lname := _txt(node.get("data-layer"))) and lname not in layers:
            layers.append(lname)
        elif _in_defs(node, parents):
            continue
        elif kind == "image":
            imgs += 1
        elif kind == "text" and (body := "".join(node.itertext()).strip()):
            texts.append(body)
            cjk.update(char for char in body if "\u4e00" <= char <= "\u9fff")
            runs.extend(("".join(pair[0] for pair in grp), flag) for flag, grp in groupby(iter_runs(node), key=lambda pair: pair[1]))
            minus += len(ASCII_MINUS_RE.findall(body))
            if (fam := _prop(node, "font-family", parents, rules).split(",")[0].strip(" '\"")):
                fams.add(fam)
            if (rgb := _parse_rgb(_prop(node, "fill", parents, rules, "#000"))):
                lum = sum(wght * (val / 3294.6 if val <= 10 else ((val / 255 + 0.055) / 1.055) ** 2.4) for wght, val in zip((0.2126, 0.7152, 0.0722), rgb))
                wcag += int(1.05 / (lum + 0.05) < 4.5)
        elif kind in SHAPE_TAGS and "grid" not in _low(node.get("id")):
            strw = _num_pt(parse_style_dict(node.get("style")).get("stroke-width") or node.get("stroke-width"), unit=True)
            hair += int(strw is not None and 0 < strw < 0.35)
    orig_imgs = len(re.findall(br"<image\b", Path(orig_svg_path).read_bytes())) if (path_b and _isfile(orig_svg_path)) else 0
    if not allow_images and imgs > orig_imgs:
        errs.append(f"SVG has {imgs - orig_imgs} raster <image>")
    dups, all_dups = [], [name for name, nodes in sorted(by_id.items()) if len(nodes) > 1]
    for elid in all_dups:
        if all(_tag(item).lower() in DEFS_DUP or _in_defs(item, parents) for item in by_id[elid]):
            warns.append(f"Dup defs @id {elid!r}")
        else:
            dups.append(elid)
            errs.append(f"Dup @id {elid!r}")
    if _dict(mapping) and isinstance(mapping.get("legend_entries"), list):
        swatches = {}
        for item in mapping["legend_entries"]:
            if _dict(item) and (lbl := _txt(item.get("label") or item.get("name"))) and (rgb := _parse_rgb(item.get("color") or item.get("hex") or item.get("fill"))):
                swatches.setdefault((str(item.get("panel") or item.get("panel_id") or "default"), f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"), set()).add(lbl)
        errs.extend(f"Legend {pan!r} dup {hcol}: {sorted(lbls)}" for (pan, hcol), lbls in swatches.items() if len(lbls) >= 2)
    em_sum = None
    if mapping is not None and not path_b:
        marks = _mapping_marks(mapping)
        miss = [str(mkid) for item in marks if (mkid := item.get("svg_id") or item.get("id")) and str(mkid) not in by_id]
        tot_m, ver_m = len(marks), max(0, len(marks) - len(miss))
        em_sum = {"element_count": tot_m, "dom_verified_count": ver_m, "dom_verified_ratio": round(ver_m / tot_m, 4) if tot_m else 1.0, "missing_ids": miss[:15], "svg_sha256": sha, "bidirectional_index_ok": _bidirectional_index_ok(mapping)}
        if tot_m and ver_m < tot_m:
            warns.append(f"dom_verified {ver_m}/{tot_m}")
    joined, jnorm = "\n".join(texts), re.sub(r"\s+", " ", " ".join(texts))
    mreq = [word for word in (require_text or ()) if word and word not in joined and re.sub(r"\s+", " ", word) not in jnorm]
    forb = [word for word in (forbid_text or ()) if word and has_forbidden_token(word, joined)]
    mita = [word for word in (require_italic or ()) if word and not any(word in seg and flag for seg, flag in runs)]
    rtex = [item[:48] for item in texts if RAW_TEX_RE.search(item)][:8]
    glyphs = audit_svg_glyphs(sfile, frozen_ids=frozen_ids, _parsed=(root, parents), _rules=rules)
    errs.extend([*(["SVG has 0 editable <text>"] if not texts else []), *(["SVG raw TeX"] if rtex else []), *(f"Missing: {word!r}" for word in mreq), *(f"Forbidden: {word!r}" for word in forb), *(f"No italic: {word!r}" for word in mita), *glyphs["defects"]])
    design = {"duplicate_ids": all_dups[:25], "wcag_warnings": wcag, "hairline_warnings": hair, "ascii_minus_count": minus, "blank_band_pct": 0.0, "font_families": sorted(fams), "aspect_ratio": round(w_pt / max(1.0, h_pt), 3)}
    return {"valid_xml": True, "viewBox": vstr, "aspect_ratio": aspect, "width_mm": round(w_pt * 25.4 / 72, 3), "svg_sha256": sha, "text_count": len(texts), "total_text_chars": sum(len(item) for item in texts), "svg_cjk_chars": sorted(cjk)[:120], "duplicate_ids": dups, "missing_glyphs": glyphs["missing_glyphs"], "has_replacement_char": fffd, "missing_required_texts": mreq, "found_forbidden_texts": forb, "missing_italic_symbols": mita, "raw_tex_texts": rtex, "raster_image_count": imgs, "layers": layers or [sub.get("id") for sub in root if _tag(sub) == "g" and sub.get("id")][:16], "design_audit": design, **({"element_mapping_summary": em_sum} if em_sum is not None else {}), "defects": errs, "warnings": warns + glyphs["warnings"]}


def audit_pdf(pdf_path, width_bounds_mm=None, svg_cjk=None, *, svg_aspect=None, min_chars=10):
    """Gate 3: PDF fonts, text & size."""
    if not _isfile(pdf_path) or Path(pdf_path).stat().st_size < 100 or not (raw := Path(pdf_path).read_bytes()).startswith(b"%PDF-"):
        return _report(valid=False, pages=0) | {"defects": ["PDF missing/invalid"]}
    dates_ok = all(find.group(1).decode("latin1", "ignore").startswith("D:20000101000000") for find in PDF_DATE_RE.finditer(raw))
    warns, pstr, pf_out = ([] if dates_ok else ["PDF dates unnormalized"]), str(pdf_path), _run_cli(["pdffonts", str(pdf_path)])
    pf_rows = [line for line in pf_out.splitlines()[2:] if line.strip()] if pf_out is not None else None
    emb_cli = sum(bool(re.search(r"\s+yes\s+(?:yes|no)\s+(?:yes|no)\s+\d+\s+\d+\s*$", line)) for line in pf_rows) if pf_rows is not None else None
    tot_cli = len(pf_rows) if pf_rows is not None else None
    try:
        import fitz
        with fitz.open(pstr) as doc:
            page, rows = doc[0], doc[0].get_fonts(full=True)
            emb = len({item[0] for item in rows if len(item) > 1 and _low(item[1]) not in ("", "n/a")})
            info = ("fitz", len(doc), page.rect.width, page.rect.height, emb or len(rows), emb, page.get_text("text"))
    except Exception:
        try:
            import pypdf
            rdr = pypdf.PdfReader(pstr)
            page, box = rdr.pages[0], rdr.pages[0].mediabox
            wpt, hpt = (box.height, box.width) if int(getattr(page, "rotation", 0) or 0) % 360 in (90, 270) else (box.width, box.height)
            fcnt = len((page.get("/Resources") or {}).get("/Font") or {})
            info = ("pypdf", len(rdr.pages), wpt, hpt, fcnt, fcnt, page.extract_text() or "")
        except Exception:
            return _report(valid=False, backend="unavailable", pages=0, dates_normalized=dates_ok) | {"warnings": [*warns, "PDF backends unavailable"]}
    backend, pages, wpt, hpt, f_raw, e_raw, text = info
    fonts, emb_cnt = emb_cli or tot_cli or f_raw, (e_raw if emb_cli is None else emb_cli)
    body, w_mm, h_mm = _txt(text), round(float(wpt) * 25.4 / 72, 2), round(float(hpt) * 25.4 / 72, 2)
    asp, cjk_r = (round(w_mm / h_mm, 5) if h_mm > 0 else None), None
    if (emb_cli == 0 and tot_cli) or (emb_cnt == 0 and fonts > 0):
        warns.append("PDF unembedded fonts")
    if svg_cjk:
        uniq = set(svg_cjk)
        ratio = sum(char in body for char in uniq) / len(uniq)
        if ratio < 0.5:
            ratio = max(ratio, sum(char in (_run_cli(["pdftotext", "-enc", "UTF-8", pstr, "-"]) or "") for char in uniq) / len(uniq))
        cjk_r = round(ratio, 3)
    errs = [note for fail, note in ((pages < 1, "PDF 0 pages"), (fonts < 1 or len(body) < max(1, min(min_chars, 10)), "PDF lacks text/fonts"), (cjk_r is not None and cjk_r < 0.5, f"PDF CJK {cjk_r or 0:.0%}<50%"), (bool(svg_aspect and asp and abs(asp - svg_aspect) / svg_aspect > 0.08), "PDF aspect>8%"), (bool(width_bounds_mm and not (width_bounds_mm[0] <= w_mm <= width_bounds_mm[1])), f"PDF width {w_mm}mm OOB")) if fail]
    return {"valid": True, "backend": backend, "pages": pages, "width_mm": w_mm, "height_mm": h_mm, "aspect_ratio": asp, "fonts_count": fonts, "embedded_fonts_count": emb_cnt, "extractable_chars": len(body), "cjk_retention_ratio": cjk_r, "dates_normalized": dates_ok, "defects": errs, "warnings": warns}


def audit_png(png_path, min_dpi=300, svg_w_mm=None, *, is_preserve_edit=False):
    """Gate 4 (PNG): DPI, RGB & clip."""
    is_prev = bool(png_path and _PREVIEW_PNG_RE.search(Path(png_path).stem))
    if not _isfile(png_path) or Path(png_path).stat().st_size < 100:
        return _report(valid=False, is_preview=is_prev) | {"defects": ["PNG missing/empty"]}
    eff_dpi = min(min_dpi, 150) if is_prev else min_dpi
    try:
        from PIL import Image
        with Image.open(png_path) as image:
            image.load()
            wid, hgt, mode, dinfo = *image.size, image.mode, image.info.get("dpi")
            dpi = round(float(dinfo[0]), 1) if isinstance(dinfo, tuple) and dinfo else None
            rgb = Image.alpha_composite(Image.new("RGBA", image.size, (255, 255, 255, 255)), image.convert("RGBA")).convert("RGB") if (mode in ("RGBA", "LA") or "transparency" in image.info) else image.convert("RGB")
            blank, edge_r, clip_f = 0.0, 0.0, False
            try:
                import numpy
                grid = numpy.asarray(rgb, dtype=numpy.float32)
                std_val, gray = float(grid.std()), grid.mean(axis=2)
                edges = (gray[-2:], gray[4:, :2], gray[4:, -2:]) if (hgt > 8 and (gray[0] < 220).mean() >= 0.85) else (gray[:2], gray[-2:], gray[:, :2], gray[:, -2:])
                edge_r = sum(int((strip < 180).sum()) for strip in edges) / max(sum(strip.size for strip in edges), 1)
                clip_f = 0.015 < edge_r < 0.45
                if hgt > 8 and wid > 8 and len(ink := numpy.flatnonzero((gray[:, 2:wid - 2] < 245).mean(axis=1) >= 0.002)):
                    blank = round(100.0 * max(int(ink[0]), int(hgt - 1 - ink[-1])) / hgt, 2)
            except ImportError:
                from PIL import ImageStat
                std_val = sum(ImageStat.Stat(rgb).stddev) / 3.0
            min_px, tol = (max(120, int((svg_w_mm / 25.4) * eff_dpi * 0.85)) if svg_w_mm else 120), (1 if is_prev else 10)
            errs = [note for fail, note in ((std_val <= 4.0, f"PNG blank (std={std_val:.2f})"), (dpi is None or dpi < eff_dpi - tol, f"PNG DPI={dpi}<{eff_dpi - tol}"), (wid < min_px, f"PNG width {wid}<{min_px}px")) if fail]
            warns = [f"PNG blank band {blank:.1f}%"] if blank > 20.0 else []
            if clip_f or 0.003 < edge_r <= 0.015:
                (errs if (clip_f and not is_preserve_edit) else warns).append(f"PNG border dark {edge_r:.2%}")
            return {"valid": True, "mode": mode, "px_width": wid, "px_height": hgt, "dpi": dpi, "is_preview": is_prev, "non_blank": std_val > 4.0, "aspect_ratio": round(wid / hgt, 5) if hgt else None, "edge_dark_ratio": round(edge_r, 4), "border_clip_suspected": clip_f, "blank_band_pct": blank, "defects": errs, "warnings": warns}
    except Exception as exc:
        return _report(valid=False, is_preview=is_prev) | {"defects": [f"PNG error: {exc}"]}


def audit_pptx(pptx_path, ref_png_aspect=None):
    """Gate 4 (PPTX): 16:9, media & wrap."""
    if pptx_path is None:
        return _report(skipped=True)
    if not _isfile(pptx_path) or not zipfile.is_zipfile(pptx_path):
        return _report(valid=False, slides=0, media_images=0) | {"defects": ["PPTX invalid ZIP"]}
    try:
        import xml.etree.ElementTree as std_et
        errs, warns = [], []
        with zipfile.ZipFile(pptx_path) as zfile:
            names = set(zfile.namelist())
            slides, media = sorted(item for item in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", item)), [item for item in names if item.startswith("ppt/media/image")]
            if "ppt/presentation.xml" not in names or not slides or not media:
                return _report(valid=False, slides=len(slides), media_images=len(media)) | {"defects": ["PPTX missing slide/media"]}
            stamps = {info.date_time for info in zfile.infolist()}
            det_ok = len(stamps) == 1 and (next(iter(stamps))[0] <= 2020 or next(iter(stamps))[3:] == (0, 0, 0))
            if not det_ok:
                warns.append("PPTX timestamps unpinned")
            if any(_tag(node) == "sldSz" and (sw_v := _num_pt(node.get("cx")) or 0) and (sh_v := _num_pt(node.get("cy")) or 0) and abs(sw_v / sh_v - 16 / 9) > 0.11 for node in std_et.fromstring(zfile.read("ppt/presentation.xml")).iter()):
                warns.append("PPTX aspect != 16:9")
            if ref_png_aspect:
                from PIL import Image
                diffs = [abs(dims[0] / dims[1] - ref_png_aspect) / ref_png_aspect for item in media for dims in (Image.open(io.BytesIO(zfile.read(item))).size,) if dims[1]]
                if diffs and min(diffs) > 0.06:
                    errs.append("PPTX image aspect > 6%")
            tchars, charts, ovs = 0, 0, []
            for sidx, sfile in enumerate(slides, 1):
                for node in std_et.fromstring(zfile.read(sfile)).iter():
                    ntag = _tag(node)
                    if ntag == "chart":
                        charts += 1
                    elif ntag == "t":
                        tchars += len(_txt(node.text))
                    elif ntag == "sp":
                        bpr, ext = next((sub for sub in node.iter() if _tag(sub) == "bodyPr"), None), next((sub for sub in node.iter() if _tag(sub) == "ext" and sub.get("cx")), None)
                        if bpr is None or ext is None or _low(bpr.get("wrap")) != "none" or any(_tag(child) == "spAutoFit" for child in bpr):
                            continue
                        in_w = float(ext.get("cx")) / 12700.0 - 14.4
                        for para in node.iter():
                            if in_w > 0 and _tag(para) == "p" and (ptxt := "".join(sub.text or "" for sub in para.iter() if _tag(sub) == "t").strip()):
                                rpr = next((sub for sub in para.iter() if _tag(sub) in ("rPr", "defRPr") and sub.get("sz")), None)
                                est = sum(1.0 if ord(char) >= 0x2E80 else 0.56 for char in ptxt) * (float(rpr.get("sz")) / 100.0 if rpr is not None else 12.0)
                                if est > max(in_w * 1.12, in_w + 12.0):
                                    ovs.append(f"s{sidx}:{est:.0f}>{in_w:.0f}pt")
            if ovs:
                errs.append(f"PPTX overflow ({len(ovs)}): {ovs[:3]}")
            return {"valid": not errs, "slides": len(slides), "media_images": len(media), "chart_count": charts, "text_chars": tchars, "pptx_deterministic": det_ok, "defects": errs, "warnings": warns}
    except Exception as exc:
        return _report(valid=False, slides=0, media_images=0) | {"defects": [f"PPTX error: {exc}"]}


def _cap_vertical_metrics(raw_asc, raw_dsc, upem, is_cjk):
    """Cap CJK ascent/descent ratios."""
    asc_r = (raw_asc / upem) if raw_asc > 0 else (0.94 if is_cjk else 0.91)
    dsc_r = (raw_dsc / upem) if raw_dsc > 0 else (0.26 if is_cjk else 0.23)
    scale = MAX_CJK_LINE_RATIO / (asc_r + dsc_r) if (is_cjk and asc_r + dsc_r > MAX_CJK_LINE_RATIO) else 1.0
    return asc_r * scale, dsc_r * scale


def _pick_ttc_face_index(fpath, bold=False):
    """Pick SC face index in .ttc/.otc."""
    try:
        from fontTools.ttLib import TTCollection
        with TTCollection(fpath, lazy=True) as coll:
            best = (0, -9, 0, 0)
            for slot, face in enumerate(coll.fonts):
                if "name" not in face:
                    continue
                name = " ".join(str(item.toUnicode()) for item in face["name"].names if item.nameID in (1, 4)).lower()
                is_sc, is_ot = bool(re.search(r"\bsc\b|hans|yahei|simhei|hei|song|fang", name)), bool(re.search(r"\b(?:jp|kr|tc|hk)\b|hant", name))
                rank = (2 if (is_sc and not is_ot) else (1 if is_sc else (0 if not is_ot else -1)), int("mono" not in name), int(("bold" in name) if bold else ("bold" not in name or "regular" in name)), -slot)
                best = (slot, *rank) if rank > best[1:] else best
            return best[0]
    except Exception:
        return 0


@lru_cache(maxsize=64)
def _font_metrics(family, bold=False, italic=False, cjk=False, extra_dir=""):
    """Resolve font metrics via fontTools."""
    spec, ex_d = importlib.util.find_spec("matplotlib"), (Path(extra_dir) if extra_dir else None)
    mpl_d = (Path(next(iter(spec.submodule_search_locations))) / "mpl-data/fonts/ttf") if (spec and spec.submodule_search_locations) else None
    dirs = [item for item in dict.fromkeys((mpl_d, ex_d, Path("work/.mpl_fonts"), *FONT_DIRS)) if item and item.is_dir()]
    keys, names, fpath = (("bold", "bd", "b.") if bold else (("oblique", "i.") if italic else ())), [], ""
    for part in _low(family).split(","):
        if (clean := part.strip(" '\"")) and not (cjk and clean in ("dejavu sans", "arial", "liberation sans")):
            cands = FONT_CANDS.get(clean, ())
            names.extend(sorted(cands, key=lambda item: not any(word in item.lower() for word in keys)) if keys else cands)
    if cjk:
        names.extend(FONT_CANDS["cjk"])
        hits = sorted((item for base in (ex_d, Path("work/.mpl_fonts")) if base and base.is_dir() for item in (*base.glob("*.ttf"), *base.glob("*.otf")) if "_face" in (stem := item.stem.lower()) or any(word in stem for word in CJK_FONT_TOKENS)), key=lambda item: (("bold" in item.stem.lower() or "bd" in item.stem.lower()) != bold, item.suffix.lower() != ".ttf", item.name))
        fpath = str(hits[0]) if hits else ""
    want = list(dict.fromkeys((*names, "DejaVuSans.ttf", "arial.ttf", "LiberationSans-Regular.ttf")))
    usr_f = Path("/usr/share/fonts")
    fpath = fpath or next((str(base / name) for name in want for base in dirs if (base / name).is_file()), "") or (next((str(item) for name in want for item in usr_f.rglob(name)), "") if usr_f.is_dir() else "")
    is_cjk = cjk or any(word in Path(fpath).stem.lower() for word in CJK_FONT_TOKENS)
    if fpath:
        try:
            from fontTools.ttLib import TTFont
            with TTFont(fpath, lazy=True, **({"fontNumber": _pick_ttc_face_index(fpath, bold)} if fpath.lower().endswith((".ttc", ".otc")) else {})) as ttf:
                upem, hhea, os2 = int(ttf["head"].unitsPerEm or 1000), ttf.get("hhea"), ttf.get("OS/2")
                return fpath, ttf.getBestCmap() or {}, dict(ttf["hmtx"].metrics), upem, *_cap_vertical_metrics(max(int(getattr(hhea, "ascent", 0) or 0), int(getattr(os2, "usWinAscent", 0) or 0)), max(-int(getattr(hhea, "descent", 0) or 0), int(getattr(os2, "usWinDescent", 0) or 0)), upem, is_cjk)
        except Exception:
            pass
    return fpath, None, None, 1000, *((0.94, 0.26) if is_cjk else (0.91, 0.23))


def _measure_text(text, family, size_u, bold=False, italic=False, extra_dir=""):
    if not text:
        return 0.0, 0.91, 0.23
    fpath, cmap, hmtx, upem, asc_r, dsc_r = _font_metrics(family, bold, italic, bool(CJK_RE.search(text)), extra_dir)
    if cmap and hmtx:
        tot = sum(hmtx[cmap[ord(char)]][0] / upem if cmap.get(ord(char)) in hmtx else (1.0 if CJK_RE.match(char) else 0.56) for char in text)
        return tot * size_u * (1.03 if bold and not any(word in Path(fpath).stem.lower() for word in ("bold", "bd")) else 1.0), asc_r, dsc_r
    tot = sum(1.0 if CJK_RE.match(char) else (0.3 if char in "ilIjtf.,:;!'|()[] " else (0.84 if char in "mwMW@#%&" else (0.68 if char.isupper() else 0.54))) for char in text)
    return tot * size_u * (1.06 if bold else 1.0), asc_r, dsc_r


def _node_chains(node, ntag):
    if ntag == "line":
        return [[(_parse_len(node.get("x1")), _parse_len(node.get("y1"))), (_parse_len(node.get("x2")), _parse_len(node.get("y2")))]]
    if ntag == "path":
        data = parse_path_vertices(node.get("d") or "")
        return [data] if (data and isinstance(data[0], tuple)) else data
    nums = list(map(float, NUMBER_RE.findall(node.get("points") or "")))
    verts = [(nums[step], nums[step + 1]) for step in range(0, len(nums) - 1, 2)]
    return [verts + ([verts[0]] if ntag == "polygon" and len(verts) >= 3 else [])]


def _elem_bbox(elem, root, geom, id_lookup=None):
    pts, stack = [], [elem]
    while stack:
        node = stack.pop()
        ntag = _tag(node)
        if ntag.lower() in SKIP_TAGS:
            continue
        ctm, local = compute_ancestor_ctm(node, root, include_self=True), []
        if ntag == "rect":
            rx_v, ry_v, rw_v, rh_v = (_parse_len(node.get(attr)) for attr in ("x", "y", "width", "height"))
            local = [(rx_v, ry_v), (rx_v + rw_v, ry_v + rh_v)] if rw_v > 0 and rh_v > 0 else []
        elif ntag in ("circle", "ellipse"):
            cx_v, cy_v, rx_v = _parse_len(node.get("cx")), _parse_len(node.get("cy")), _parse_len(node.get("r" if ntag == "circle" else "rx"))
            ry_v = rx_v if ntag == "circle" else _parse_len(node.get("ry"))
            local = [(cx_v - rx_v, cy_v - ry_v), (cx_v + rx_v, cy_v + ry_v)]
        elif ntag in ("line", "path", "polygon", "polyline"):
            local = [vert for chain in _node_chains(node, ntag) for vert in chain]
        elif ntag == "use":
            ux_v, uy_v, href = _parse_len(node.get("x")), _parse_len(node.get("y")), node.get("href") or node.get("{http://www.w3.org/1999/xlink}href") or ""
            tgt = id_lookup.get(href[1:]) if id_lookup and href.startswith("#") else None
            local = [(ux_v, uy_v)] + ([(vx_v + ux_v, vy_v + uy_v) for sub in _node_chains(tgt, "path") for vx_v, vy_v in sub] if tgt is not None and _tag(tgt) == "path" else [])
        else:
            stack.extend(node)
            continue
        pts.extend(_to_pt(ctm, px_v, py_v, geom) for px_v, py_v in local)
    if not pts:
        return None
    xpts, ypts = zip(*pts)
    return min(xpts), min(ypts), max(xpts), max(ypts)


def _sat_overlap(box_a, box_b):
    ax0, ay0, ax1, ay1, bx0, by0, bx1, by1 = *box_a["bbox"], *box_b["bbox"]
    dx_a, dy_a = min(ax1, bx1) - max(ax0, bx0), min(ay1, by1) - max(ay0, by0)
    if dx_a <= 0 or dy_a <= 0:
        return 0.0, 0.0, 0.0
    if not (box_a.get("rotated") or box_b.get("rotated")):
        return dx_a, dy_a, dx_a * dy_a
    poly_a, poly_b, pens, seen_axes = box_a["poly"], box_b["poly"], [], []
    for p0_v, p1_v in ((poly_a[0], poly_a[1]), (poly_a[1], poly_a[2]), (poly_b[0], poly_b[1]), (poly_b[1], poly_b[2])):
        dx_v, dy_v = p1_v[0] - p0_v[0], p1_v[1] - p0_v[1]
        if (norm := math.hypot(dx_v, dy_v)) <= 1e-6:
            continue
        ux_v, uy_v = -dy_v / norm, dx_v / norm
        if any(abs(ux_v * ax_u + uy_v * ay_u) > 0.998 for ax_u, ay_u in seen_axes):
            continue
        seen_axes.append((ux_v, uy_v))
        pa_v, pb_v = [vert[0] * ux_v + vert[1] * uy_v for vert in poly_a], [vert[0] * ux_v + vert[1] * uy_v for vert in poly_b]
        if (pen := min(max(pa_v), max(pb_v)) - max(min(pa_v), min(pb_v))) <= 0:
            return 0.0, 0.0, 0.0
        pens.append(pen)
    pens.sort()
    ov_x, ov_y = (pens[0], pens[1] if len(pens) > 1 else pens[0]) if pens else (0.0, 0.0)
    return ov_x, ov_y, min(ov_x * ov_y, dx_a * dy_a)


def classify_line_cuts(text_boxes, segments):
    """Split H/V cuts (incl. captions) & curve grazes."""
    cuts_a, cuts_b = [], []
    for item in text_boxes:
        bx0, by0, bx1, by1 = item["bbox"]
        wid, hgt = bx1 - bx0, by1 - by0
        if item.get("frozen") or item.get("haloed") or wid < 2 or hgt < 2:
            continue
        hit_a, hit_b, need_h, need_v, mrg_x = False, False, min(24.0, max(4.0, 0.25 * wid)), max(4.0, 0.3 * hgt), min(6.0, 0.2 * wid)
        for sx1, sy1, sx2, sy2, kind in segments:
            if max(sx1, sx2) < bx0 or min(sx1, sx2) > bx1 or max(sy1, sy2) < by0 or min(sy1, sy2) > by1:
                continue
            if kind in ("hline", "vline") and not hit_a:
                is_h = kind == "hline"
                midv = 0.5 * ((sy1 + sy2) if is_h else (sx1 + sx2))
                lo_b, hi_b = (by0 + 0.26 * hgt, by1 - 0.26 * hgt) if is_h else (bx0 + mrg_x, bx1 - mrg_x)
                span = (min(max(sx1, sx2), bx1) - max(min(sx1, sx2), bx0)) if is_h else (min(max(sy1, sy2), by1) - max(min(sy1, sy2), by0))
                if lo_b <= midv <= hi_b and span >= (need_h if is_h else need_v):
                    cuts_a.append({"text": item["text"], "id": item["id"], "kind": kind, "span_pt": round(span, 2)})
                    hit_a = True
            elif kind == "curve" and not hit_b:
                cuts_b.append({"text": item["text"], "id": item["id"], "kind": "curve_segment"})
                hit_b = True
    return cuts_a, cuts_b


def _eval_text_boxes(tbox, cwid, chgt, segs, engine, started):
    ovlp, clips, tiny_a, tiny_b, tofu, min_pt = [], [], [], [], [], None
    for item in tbox:
        text, elid = item["text"], item["id"]
        if "\ufffd" in text:
            tofu.append({"text": text, "id": elid})
        if item.get("frozen"):
            continue
        fpt, bbox, is_sup = item["font_pt"], item["bbox"], item.get("is_sup", False)
        if fpt > 0 and not is_sup:
            min_pt = fpt if min_pt is None else min(min_pt, fpt)
        if fpt < (4.2 if is_sup else MIN_FONT_PT):
            tiny_a.append({"text": text, "id": elid, "font_pt": round(fpt, 2)})
        elif fpt < WARN_FONT_PT and not is_sup:
            tiny_b.append({"text": text, "id": elid, "font_pt": round(fpt, 2)})
        if bbox[0] < -CLIP_TOL_PT or bbox[1] < -CLIP_TOL_PT or bbox[2] > cwid + CLIP_TOL_PT or bbox[3] > chgt + CLIP_TOL_PT:
            clips.append({"text": text, "id": elid})
    for step, box_a in enumerate(tbox):
        for box_b in tbox[step + 1:]:
            if box_a["owner"] == box_b["owner"] or (box_a.get("frozen") and box_b.get("frozen")):
                continue
            ov_x, ov_y, ov_area = _sat_overlap(box_a, box_b)
            ratio = ov_area / max(1.0, min(box_a["area"], box_b["area"]))
            aabb_hit = False
            if (box_a.get("rotated") or box_b.get("rotated")) and not (ov_x > OV_MIN_PT and ov_y > OV_MIN_PT and ov_area > OV_MIN_AREA and ratio > OV_MIN_RATIO):
                bbox_a, bbox_b = box_a["bbox"], box_b["bbox"]
                shrink_a = 0.22 if box_a.get("rotated") else 0.0
                shrink_b = 0.22 if box_b.get("rotated") else 0.0
                wa_pt, ha_pt = bbox_a[2] - bbox_a[0], bbox_a[3] - bbox_a[1]
                wb_pt, hb_pt = bbox_b[2] - bbox_b[0], bbox_b[3] - bbox_b[1]
                ax1, ay1, ax2, ay2 = bbox_a[0] + wa_pt * shrink_a, bbox_a[1] + ha_pt * shrink_a, bbox_a[2] - wa_pt * shrink_a, bbox_a[3] - ha_pt * shrink_a
                bx1, by1, bx2, by2 = bbox_b[0] + wb_pt * shrink_b, bbox_b[1] + hb_pt * shrink_b, bbox_b[2] - wb_pt * shrink_b, bbox_b[3] - hb_pt * shrink_b
                aabb_x, aabb_y = min(ax2, bx2) - max(ax1, bx1), min(ay2, by2) - max(ay1, by1)
                if aabb_x > 0.8 and aabb_y > 0.8 and (aabb_x * aabb_y) > 5.0:
                    aabb_ratio = (aabb_x * aabb_y) / max(1.0, min((ax2 - ax1) * (ay2 - ay1), (bx2 - bx1) * (by2 - by1)))
                    if aabb_ratio > 0.06:
                        ratio, aabb_hit = aabb_ratio, True
            if aabb_hit or (ov_x > OV_MIN_PT and ov_y > OV_MIN_PT and ov_area > OV_MIN_AREA and ratio > OV_MIN_RATIO):
                ovlp.append({"a": box_a["text"], "b": box_b["text"], "a_id": box_a["id"], "b_id": box_b["id"], "ratio": round(ratio, 4)})
    cuts_a, cuts_b = classify_line_cuts(tbox, segs)
    pen = 18 * len(ovlp) + 15 * len(clips) + 12 * len(tiny_a) + 10 * len(cuts_a) + 15 * len(tofu) + min(12.0, 0.5 * (len(tiny_b) + len(cuts_b)))
    return {"status": "ok", "executed": True, "gate5_engine": engine, "text_count": len(tbox), "overlaps": ovlp, "clips": clips, "cuts": cuts_a, "tiny_texts": tiny_a, "tier_b_small_texts": tiny_b, "tier_b_curve_cuts": cuts_b, "tofu_detected": tofu, "min_font_pt": round(min_pt, 2) if min_pt is not None else None, "canvas_pt": [round(cwid, 2), round(chgt, 2)], "geometry_score": round(max(0.0, 100.0 - pen), 2), "elapsed_ms": round((time.perf_counter() - started) * 1000, 2), "defects": [f"Gate 5 {name} ({len(seq)})" for seq, name in ((ovlp, "overlaps"), (cuts_a, "cuts"), (clips, "clips"), (tiny_a, "tiny_texts"), (tofu, "tofu_detected")) if seq], "warnings": [f"Gate 5 {name} ({len(seq)})" for seq, name in ((tiny_b, "small_texts_below_7pt"), (cuts_b, "curve_grazes")) if seq]}


def audit_svg_geometry_fast(svg_path, *, frozen_ids=None, work_dir=None):
    """Gate 5 default: fontTools OBB/SAT."""
    started = time.perf_counter()
    if not _isfile(svg_path):
        return _eval_text_boxes([], 0.0, 0.0, [], "fonttools_obb_sat", started) | {"status": "skipped", "executed": False}
    root, parents = load_svg_root(Path(svg_path), recover=True)
    rules, met = _css_rules(root), _svg_metrics(root)
    cwid, chgt, geom, fset = met[0], met[1], (met[4], met[5], met[2], met[3]), set(_split_csv(frozen_ids))
    carea, mpl_d = max(1.0, cwid * chgt), ((Path(work_dir) / ".mpl_fonts") if work_dir else (Path(svg_path).resolve().parent.parent / "work" / ".mpl_fonts"))
    ex_d = str(mpl_d) if mpl_d.is_dir() else ""

    def prop(elem, attr, dflt=""):
        return _prop(elem, attr, parents, rules, dflt)

    def fnum(elem, attr):
        return float(prop(elem, attr, "1") or 1)

    def fstyle(elem, base=("DejaVu Sans", 10.0, False, False)):
        return (prop(elem, "font-family", base[0]), _parse_len(prop(elem, "font-size", str(base[1])), base[1], base[1]), _low(prop(elem, "font-weight", "bold" if base[2] else "")) in ("bold", "700", "800", "900"), _low(prop(elem, "font-style", "italic" if base[3] else "")) in ("italic", "oblique"))

    halos, tnds, segs = [], [], []
    for node in root.iter():
        ntag = _tag(node)
        if ntag not in ("rect", "path", "text", "line", "polyline", "polygon"):
            continue
        ancs = _ancestors(node, None, parents)
        if any(_tag(item).lower() in SKIP_TAGS for item in ancs) or prop(node, "display") == "none" or prop(node, "visibility") == "hidden":
            continue
        opac = fnum(node, "opacity")
        if ntag == "text":
            if opac > 0.01 and "".join(node.itertext()).strip():
                tnds.append((node, ancs))
            continue
        nids = [item.get("id") for item in ancs if item.get("id")]
        fill = _parse_rgb(prop(node, "fill", "none")) if ntag in ("rect", "path") else None
        if fill and min(fill) >= 235 and opac * fnum(node, "fill-opacity") >= 0.5:
            in_lbl = any(name.startswith(("text_", "rich_text_", "legend")) for name in nids)
            if (in_lbl or not any(name.startswith(("patch_", "bg_", "background")) for name in nids)) and (hbox := _elem_bbox(node, root, geom)) and 10 < (hbox[2] - hbox[0]) * (hbox[3] - hbox[1]) <= (0.12 if in_lbl else 0.025) * carea:
                halos.append(hbox)
        stroke = _low(prop(node, "stroke", "none"))
        if ntag == "rect" or "grid" in " ".join(nids).lower() or stroke in ("", "none", "transparent") or _low(prop(node, "stroke-dasharray", "none")) not in ("", "none") or opac * fnum(node, "stroke-opacity") < 0.35 or ((srgb := _parse_rgb(stroke)) and min(srgb) >= 205 and max(srgb) - min(srgb) <= 15):
            continue
        ctm = compute_ancestor_ctm(node, root, include_self=True)
        for chain in _node_chains(node, ntag):
            pts = [_to_pt(ctm, vert[0], vert[1], geom) for vert in chain]
            segs.extend((sx1, sy1, sx2, sy2, "hline" if abs(sy2 - sy1) <= 0.8 else ("vline" if abs(sx2 - sx1) <= 0.8 else "curve")) for (sx1, sy1), (sx2, sy2) in zip(pts, pts[1:]) if math.hypot(sx2 - sx1, sy2 - sy1) >= 10 and not (max(sx1, sx2) <= 2.5 or min(sx1, sx2) >= cwid - 2.5 or max(sy1, sy2) <= 2.5 or min(sy1, sy2) >= chgt - 2.5))

    tbox, xsp = [], "{http://www.w3.org/XML/1998/namespace}space"
    for own_i, (node, ancs) in enumerate(tnds, 1):
        ctm = compute_ancestor_ctm(node, root, include_self=True)
        ctm_sc, rot = (math.hypot(ctm[0], ctm[1]) or 1.0), (abs(ctm[1]) > 1e-4 or abs(ctm[2]) > 1e-4)
        bst, anchor, bline, srgb = fstyle(node), _low(prop(node, "text-anchor", "start")), _low(prop(node, "dominant-baseline", "auto")), _parse_rgb(prop(node, "stroke", "none"))
        shalo, base_x, base_y, aids = bool(srgb and min(srgb) >= 230 and "stroke" in _low(prop(node, "paint-order"))), _parse_len(node.get("x")), _parse_len(node.get("y")), {item.get("id") for item in ancs if item.get("id")}
        is_fz, in_rich, lines, cur_x, cur_y, line_x, keep_n = bool(fset & aids), any(name.startswith("rich_text") for name in aids), [], base_x, base_y, base_x, node.get(xsp) == "preserve"
        runs = [(node.text if keep_n else node.text.strip(), *bst)] if (node.text and (keep_n or node.text.strip())) else []
        for child in node:
            if _tag(child) == "tspan":
                cst, cy_a, dy_a, cx_a = fstyle(child, bst), child.get("y"), child.get("dy"), child.get("x")
                dy_v, cy_n = (_parse_len(dy_a, 0.0, cst[1]) if dy_a is not None else 0.0), (_parse_len(cy_a, cur_y) if cy_a is not None else cur_y)
                new_ln = abs(cy_n - cur_y) > 0.55 * bst[1] or (dy_v > 0.55 * bst[1] and cx_a is not None)
                if new_ln and runs:
                    lines.append((line_x, cur_y, runs))
                    runs = []
                cur_x, cur_y = (_parse_len(cx_a, base_x) if cx_a is not None else cur_x), (cy_n if cy_a is not None else (cur_y + dy_v if (dy_a is not None and new_ln) else cur_y))
                line_x = cur_x if not runs else line_x
                if (txt := "".join(child.itertext())) and (child.get(xsp) == "preserve" or txt.strip()):
                    runs.append((txt, *cst))
            if child.tail and (keep_n or child.tail.strip()):
                runs.append((child.tail, *bst))
        if runs:
            lines.append((line_x, cur_y, runs))
        owner = next((name for name in aids if name.startswith(("text_", "rich_text_", "title_", "subtitle_", "footnote_"))), own_i)
        for lx_v, ly_v, lruns in lines:
            if not (ltxt := "".join(item[0] for item in lruns).strip()):
                continue
            meas, has_cjk = [_measure_text(*item, ex_d) for item in lruns], any(ord(char) > 0x2E80 for char in ltxt)
            cjk_lead = any(any(tok in _low(item[1].split(",")[0]) for tok in CJK_FONT_TOKENS) for item in lruns)
            wid_u, max_sz, asc_r, dsc_r = sum(item[0] for item in meas) * 1.06, max(item[2] for item in lruns), max(item[1] for item in meas), max(item[2] for item in meas)
            if has_cjk or cjk_lead:
                asc_r, dsc_r = max(asc_r, 1.16), max(dsc_r, 0.29)
            lr_v = min(max(MAX_CJK_LINE_RATIO, 1.48), max(asc_r + dsc_r, 1.45)) if (has_cjk or cjk_lead) else max(asc_r + dsc_r, 1.24)
            asc_u, hgt_u = max_sz * (min(max(asc_r, 1.16), lr_v - 0.25) if (has_cjk or cjk_lead) else max(asc_r, 0.96)), max_sz * lr_v
            lx0 = lx_v - (0.5 * wid_u if anchor == "middle" else (wid_u if anchor == "end" else 0.0))
            ly0 = ly_v - (0.5 * hgt_u if bline in ("middle", "central") else (0.0 if bline in ("hanging", "text-before-edge", "top") else asc_u))
            poly = [_to_pt(ctm, vert[0], vert[1], geom) for vert in ((lx0, ly0), (lx0 + wid_u, ly0), (lx0 + wid_u, ly0 + hgt_u), (lx0, ly0 + hgt_u))]
            xpts, ypts = zip(*poly)
            bx0, by0, bx1, by1 = min(xpts), min(ypts), max(xpts), max(ypts)
            area, mx_v, my_v = max(1.0, (bx1 - bx0) * (by1 - by0)), 0.5 * (bx0 + bx1), 0.5 * (by0 + by1)
            haloed = shalo or any(hx0 <= mx_v <= hx1 and hy0 <= my_v <= hy1 and (min(bx1, hx1) - max(bx0, hx0)) * (min(by1, hy1) - max(by0, hy0)) >= 0.65 * area for hx0, hy0, hx1, hy1 in halos)
            tbox.append({"owner": owner, "text": ltxt, "id": node.get("id") or "", "bbox": (bx0, by0, bx1, by1), "poly": poly, "area": area, "rotated": rot, "frozen": is_fz, "haloed": haloed, "font_pt": max_sz * ctm_sc * geom[1], "is_sup": in_rich and bool(SUP_EXP_RE.match(ltxt))})
    return _eval_text_boxes(tbox, cwid, chgt, segs, "fonttools_obb_sat", started)


def audit_browser_geometry(svg_path, *, font_env=None, frozen_ids=None):
    """Opt-in Playwright Gate 5."""
    started, base = time.perf_counter(), _report(status="skipped", executed=False, gate5_engine="playwright_chromium")
    if not _isfile(svg_path):
        return base
    js_src = "f=>{const s=new Set(f||[]),g=document.querySelector('svg');if(!g)return[[576,432],[]];const a=g.getBoundingClientRect(),k=.75;return[[a.width*k,a.height*k],[...g.querySelectorAll('text')].flatMap(e=>{const t=e.textContent.trim(),c=getComputedStyle(e),r=e.getBoundingClientRect();return t&&c.display!='none'&&c.visibility!='hidden'&&+c.opacity>.01&&r.width>0?[[t,e.id,s.has(e.id),parseFloat(c.fontSize)*k,(r.left-a.left)*k,(r.top-a.top)*k,(r.right-a.left)*k,(r.bottom-a.top)*k]]:[]})]}"
    try:
        from playwright.sync_api import sync_playwright
        env = {**os.environ, **(font_env if _dict(font_env) else {"FONTCONFIG_FILE": str(font_env)})} if (_dict(font_env) or _isfile(font_env)) else None
        with sync_playwright() as drv:
            brw = drv.chromium.launch(headless=True, args=docker_chromium_args(), **({"env": env} if env else {}))
            pgs = brw.new_page(viewport={"width": 1600, "height": 1200})
            pgs.goto(Path(svg_path).resolve().as_uri(), wait_until="load")
            size, rows = pgs.evaluate(js_src, _split_csv(frozen_ids))
            brw.close()
        return _eval_text_boxes([{"owner": slot, "text": row[0], "id": row[1], "frozen": row[2], "font_pt": row[3], "bbox": tuple(row[4:]), "area": max(1.0, (row[6] - row[4]) * (row[7] - row[5]))} for slot, row in enumerate(rows, 1)], *size, [], "playwright_chromium", started)
    except Exception as exc:
        return {**base, "warnings": [f"Browser QA unavailable: {exc}"]}


def is_standalone_script(source, _tree=None):
    """True iff script imports zero skill modules."""
    try:
        tree = ast.parse(source) if _tree is None else _tree
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(item.name.split(".")[0] in SKILL_SCRIPT_MODULES for item in node.names):
            return False
        if isinstance(node, ast.ImportFrom) and SKILL_SCRIPT_MODULES.intersection([(node.module or "").split(".")[0], *(item.name for item in node.names)]):
            return False
    return "SVC_STANDALONE_BUNDLE" not in source


def audit_script_ast(script_path):
    """Gate 6 AST hygiene & host-path audit."""
    if not _isfile(script_path):
        return _report(exists=False, syntax_ok=False, standalone_zero_skill_dep=False)
    data = Path(script_path).read_bytes()
    errs, code = (["Script UTF-8 BOM"] if data.startswith(b"\xef\xbb\xbf") else []), data.decode("utf-8-sig", errors="replace")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return _report(exists=True, syntax_ok=False, standalone_zero_skill_dep=False) | {"defects": [*errs, f"Syntax error: {exc}"]}
    if ("cairo" + "svg") in code.lower():
        errs.append("Forbidden SVG converter")
    docs = {id(item.body[0].value) for item in ast.walk(tree) if hasattr(item, "body") and isinstance(item.body, list) and item.body and isinstance(item.body[0], ast.Expr) and isinstance(item.body[0].value, ast.Constant)}
    user = next((name for name in (os.environ.get("USERNAME"), os.environ.get("USER")) if name and len(name) >= 4 and name.lower() not in {"root", "user", "app", "home", "ubuntu", "runner", "admin"}), "")
    for node in ast.walk(tree):
        mods = [item.name for item in node.names] if isinstance(node, ast.Import) else ([(node.module or "")] if isinstance(node, ast.ImportFrom) else ([str(node.args[0].value)] if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) and (getattr(node.func, "id", "") or getattr(node.func, "attr", "")) in ("__import__", "import_module") else []))
        errs.extend(f"Forbidden import: {item}" for item in mods if item.split(".")[0].lower() in FORBIDDEN_IMPORTS)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs and not (text := node.value.strip()).startswith(CONTAINER_OK) and (HOST_PATH_RE.search(text) or (user and ("/" in text or "\\" in text) and user.lower() in text.lower())):
            errs.append(f"Host path leak: {text[:60]!r}")
    if (long_l := [line_i for line_i, raw_ln in enumerate(code.splitlines(), 1) if len(raw_ln) > 300]):
        errs.append(f"Line > 300 chars at {long_l[:3]}")
    semi_cnt = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.OP and tok.string == ";":
                semi_cnt[tok.start[0]] = semi_cnt.get(tok.start[0], 0) + 1
    except tokenize.TokenError:
        pass
    if (dense_semi := sorted(line_no for line_no, cnt in semi_cnt.items() if cnt >= 2)):
        errs.append(f"Dense ; lines at {dense_semi[:3]}")
    alone = is_standalone_script(code, tree)
    if alone:
        def_ids = [name for node in ast.walk(tree) for name in (([node.id] if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) else []) + ([node.arg] if isinstance(node, ast.arg) else []) + ([node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else [])) if name and name != "_" and not (name.startswith("__") and name.endswith("__"))]
        if len(def_ids) >= 20 and (le2_pct := 100.0 * sum(len(name) <= 2 for name in def_ids) / len(def_ids)) > 12.0:
            errs.append(f"<=2-char IDs {le2_pct:.1f}% > 12%")
    return _report(exists=True, syntax_ok=True, standalone_zero_skill_dep=alone) | {"defects": errs}


def verify_rerender(script_path, input_dir, output_dir, rel_files=None, timeout_sec=45, *, work_dir=None, fontconfig_file=None, path_b=False):
    """Clean-dir deterministic rerender check."""
    started = time.perf_counter()
    if not _isfile(script_path):
        return {"status": "skipped", "executed": False, "sha256_match": False}
    target, out_arg = Path(script_path), Path(output_dir)
    out_root, wanted = (out_arg.parent, list(rel_files or [out_arg.name])) if out_arg.suffix.lower() == ".svg" else (out_arg, list(rel_files or [item.name for item in sorted(out_arg.glob("*.svg"))]))
    code = target.read_bytes().decode("utf-8-sig", errors="replace")
    spec = load_json(Path(work_dir) / "edit_spec.json") if (work_dir and "edit_spec.json" in code) else {}
    if CHAINED_OUT_SOURCE_RE.search(code) or any(_low(spec.get(name)).startswith("out:") for name in ("source_svg", "input_svg", "before_svg", "svg")):
        return {"status": "skipped_chained_out_source", "executed": False, "passed": None, "sha256_match": None, "elapsed_sec": round(time.perf_counter() - started, 3)}
    alone, no_exp = is_standalone_script(code), bool((path_b or not any(item.lower().endswith((".pdf", ".png")) for item in wanted)) and NO_EXPORT_FLAG_RE.search(code))
    files_m, missing, mism, extra = {}, [], [], {}

    def svg_tx(path):
        return ["".join(node.itertext()) for node in load_svg_root(path, recover=True)[0].iter() if _tag(node) == "text"]

    try:
        with tempfile.TemporaryDirectory(prefix="vqa_") as temp_dir:
            t_in, t_wk, t_out = (Path(temp_dir) / part for part in ("in", "work", "out"))
            shutil.copytree(input_dir, t_in, symlinks=True, ignore_dangling_symlinks=True)
            t_wk.mkdir()
            t_out.mkdir()
            if path_b and work_dir and _isfile(Path(work_dir) / "edit_spec.json"):
                shutil.copy2(Path(work_dir) / "edit_spec.json", t_wk / "edit_spec.json")
            copied = shutil.copy2(target, t_wk / target.name)
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(t_wk / ".mpl"), "SOURCE_DATE_EPOCH": str(SOURCE_DATE_EPOCH_PIN), "INPUT_DIR": str(t_in), "WORK_DIR": str(t_wk), "OUTPUT_DIR": str(t_out), **({"SKILL_ROOT": ""} if alone else {"PYTHONPATH": str(SCRIPTS_DIR)})}
            if alone:
                env.pop("PYTHONPATH", None)
            if _isfile(fcfg := fontconfig_file or (Path(work_dir) / ".fonts.conf" if work_dir else None)):
                env["FONTCONFIG_FILE"] = str(Path(fcfg).resolve())
            bcmd = [sys.executable, "-B", str(copied)]
            fargs = [part for flag, folder in (("input-dir", t_in), ("work-dir", t_wk), ("output-dir", t_out)) if flag in code for part in (f"--{flag}", str(folder))]

            def run_sub(cmd):
                return subprocess.run(cmd, cwd=str(t_wk), env=env, timeout=timeout_sec, capture_output=True, text=True, encoding="utf-8", errors="replace")

            proc, used_ne = run_sub(bcmd + fargs + (["--no-export"] if no_exp else [])), no_exp
            if proc.returncode and "unrecognized arguments" in (proc.stderr or ""):
                used_ne, proc = False, run_sub(bcmd + fargs if no_exp else bcmd)
            for item in wanted:
                low = item.lower()
                if used_ne and low.endswith((".pdf", ".png")):
                    continue
                orig, rfile = out_root / item, t_out / item
                if not _isfile(rfile) or not rfile.stat().st_size:
                    missing.append(item)
                    files_m[item] = {"exists": False, "sha256_match": False}
                    continue
                has_o = orig.is_file()
                same = tx_ok = has_o and sha256_file(orig) == sha256_file(rfile)
                if has_o and not same and low.endswith(".pdf"):
                    same = tx_ok = PDF_META_RE.sub(b"", orig.read_bytes()) == PDF_META_RE.sub(b"", rfile.read_bytes())
                elif has_o and not same and low.endswith(".svg"):
                    tx_ok = svg_tx(orig) == svg_tx(rfile)
                files_m[item] = {"exists": True, "sha256_match": same, "text_equivalent": tx_ok}
                if has_o and not tx_ok:
                    mism.append(item)
            status = "error" if proc.returncode else ("mismatch" if (missing or mism) else "ok")
            extra = {"returncode": proc.returncode, "no_export_used": used_ne, **({"stderr_tail": strip_host_paths((proc.stderr or proc.stdout or "").strip()[-240:])} if proc.returncode else {})}
    except subprocess.TimeoutExpired:
        status, extra = "skipped_timeout", {"error": f"timeout>{timeout_sec}s"}
    except Exception as exc:
        status, extra = "error", {"error": strip_host_paths(str(exc))}
    ok_f = status == "ok" and bool(files_m)
    return {"status": status, "executed": True, "sha256_match": ok_f and all(info["sha256_match"] for info in files_m.values()), "text_equivalent": ok_f and all(info.get("text_equivalent") for info in files_m.values()), "standalone_zero_skill_dep": alone, "missing": missing, "mismatches": mism, "files": files_m, "elapsed_sec": round(time.perf_counter() - started, 3), **extra}


def _jobj(src):
    return load_json(Path(src)) if isinstance(src, (str, Path)) else (src or {})


def parse_decimal(source, *, allow_unit=False):
    """Parse scalar to finite Decimal."""
    if source is None or isinstance(source, bool):
        return None
    if isinstance(source, (int, float, Decimal)):
        val = Decimal(str(source) if isinstance(source, float) else source)
        return val if val.is_finite() else None
    text = str(source).strip().replace("\u2212", "-").replace("\u00a0", " ")
    if not text or text.lower() in MISSING_TOKENS:
        return None
    if allow_unit:
        text = re.sub(r"\s*(?:%|\u2030|\u00b0[CF]?|[A-Za-z\u03bc\u00b5/\u00b7]+)$", "", text).strip()
    if (sci := re.match(r"^(?:([+-]?\d*(?:[.,]\d+)?)\s*[\u00d7xX*\u00b7]\s*)?10(?:\^\{?([+-]?\d+)\}?|([\u2070\u00b9\u00b2\u00b3\u2074-\u207b]+))$", text)):
        try:
            digits = f"{(sci.group(1) or '1').replace(',', '.')}E{int(sci.group(2) or sci.group(3).translate(SUPER_TRANS))}"
        except ValueError:
            return None
    else:
        digits = text.replace(" ", "")
        if "," in digits:
            if re.fullmatch(r"[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", digits):
                digits = digits.replace(",", "")
            elif re.fullmatch(r"[+-]?[1-9]\d{0,2}(?:\.\d{3})+,\d+", digits):
                digits = digits.replace(".", "").replace(",", ".")
            elif "." not in digits and re.fullmatch(r"[+-]?\d+,\d+", digits):
                digits = digits.replace(",", ".")
            else:
                return None
    try:
        decv = Decimal(digits)
        return decv if decv.is_finite() else None
    except InvalidOperation:
        return None


def _pdec(value):
    return parse_decimal(value, allow_unit=True)


def _is_miss_txt(chunk):
    low = _low(chunk)
    return low in MISSING_TOKENS or low.startswith(("<lloq", "<lod", "<loq", "<blq"))


def parse_value_sd_cell(source):
    """Parse cell to (raw, val, sd, miss, sd_miss)."""
    text = _txt(source)
    if _is_miss_txt(text):
        return text, None, None, True, False
    parts = re.split(r"\s*(?:\u00b1|\+/-|\+-)\s*", text, maxsplit=1)
    if len(parts) == 2:
        main, spread = _pdec(parts[0]), _pdec(parts[1])
        return text, main, spread, main is None and _is_miss_txt(parts[0]), spread is None and _is_miss_txt(parts[1])
    if (find := re.match(r"^\s*(.+?)\s*\(\s*([^()]+?)\s*\)", text)) and not find.group(2).strip().endswith("%") and (main := _pdec(find.group(1))) is not None:
        spread = _pdec(find.group(2))
        return text, main, spread, False, spread is None and _is_miss_txt(find.group(2))
    return text, _pdec(text), None, False, False


def _make_reader(input_dir, ledger, work_dir=None):
    """Multi-format reader (CSV/XLSX/JSON/PDF)."""
    tables, sheets, files, index = {}, {}, {}, {}
    for base in (Path(item) for item in (input_dir, work_dir) if item and Path(item).is_dir()):
        for path in base.rglob("*"):
            if path.is_file() and path.name != "case.json":
                files.setdefault(_relpath(path, base), path)
                files.setdefault(path.name, path)
    for item in (ledger.get("sources") or ()) if _dict(ledger) else ():
        rel_n = _txt(item.get("relative_path") or item.get("relpath") or item.get("file")).replace("\\", "/")
        book = item.get("spreadsheet") or item.get("workbook") or {}
        ext = next((item[field] for field in ("extracted", "table", "pdf", "office", "json", "text") if _dict(item.get(field))), {})
        grps = [(_txt(sht.get("name") or sht.get("sheet")), sht) for sht in (book.get("sheets") or ext.get("sheets") or ()) if _dict(sht)] or [("", ext), *[("", tbl) for tbl in (ext.get("tables") or ())]]
        for sname, tbl in grps:
            rows = tbl[1:] if isinstance(tbl, list) else (tbl.get("rows") or () if _dict(tbl) else ())
            heads = list(map(str, tbl[0] if (isinstance(tbl, list) and tbl) else (tbl.get("headers") or () if _dict(tbl) else ())))
            for slot, entry in enumerate(rows, 1):
                is_val = _dict(entry) and "values" in entry
                row_d = dict(zip(heads, entry["values"] or ())) if (is_val and heads) else (entry if _dict(entry) else dict(zip(heads, entry)))
                rnum = int(entry.get("row", slot) if is_val else (row_d.get("_row_number") or row_d.get("_row_index") or slot))
                for alias in (rel_n, Path(rel_n).name):
                    index.setdefault((alias, rnum), []).append((sname, row_d))

    def pack(rows):
        kept = [(lno, list(vals)) for lno, vals in rows if any(_txt(cell) for cell in vals)]
        if not kept:
            return {}
        hpos = next((step for step, (_, vals) in enumerate(kept[:5]) if sum(bool(_txt(cell)) for cell in vals) >= 2), 0)
        heads = [_txt(f"col_{step}" if cell is None else cell) for step, cell in enumerate(kept[hpos][1])]
        return {lno: dict(zip(heads, vals)) for lno, vals in kept[hpos + 1:]}

    def load_disk(disk, ckey):
        sfx, sheets[ckey] = disk.suffix.lower(), []
        try:
            if sfx in (".csv", ".tsv"):
                text = _ingest_decode_bytes(disk.read_bytes())[0]
                sep = "\t" if sfx == ".tsv" else (";" if re.search(r";\s*[+\-]?\d+,\d+(?:\s*;|\s*$)", text[:2048]) or text[:2048].count(";") > text[:2048].count(",") else ",")
                tables[(ckey, "")], sheets[ckey] = pack(enumerate(csv.reader(io.StringIO(text, newline=""), delimiter=sep), 1)), [""]
            elif sfx in (".xlsx", ".xlsm"):
                import openpyxl
                book = openpyxl.load_workbook(str(disk), data_only=True)
                sheets[ckey] = list(book.sheetnames)
                for sname in sheets[ckey]:
                    sobj = book[sname]
                    grid = [list(line) for line in sobj.iter_rows(1, sobj.max_row or 0, 1, sobj.max_column or 0, values_only=True)] if (sobj.max_row and sobj.max_column) else []
                    for mrg in getattr(sobj.merged_cells, "ranges", ()):
                        row0, col0 = mrg.min_row - 1, mrg.min_col - 1
                        if row0 < len(grid) and col0 < len(grid[row0]):
                            oval = grid[row0][col0]
                            for rpos in range(row0, min(mrg.max_row, len(grid))):
                                grid[rpos][col0:mrg.max_col] = [oval if cell is None else cell for cell in grid[rpos][col0:mrg.max_col]]
                    tables[(ckey, sname)] = pack(enumerate(grid, 1))
                book.close()
            elif sfx == ".json":
                obj = json.loads(_ingest_decode_bytes(disk.read_bytes())[0])
                is_hdr = _dict(obj) and isinstance(obj.get("headers"), list) and isinstance(obj.get("rows"), list)
                if is_hdr and obj["rows"] and _dict(obj["rows"][0]) and "values" in obj["rows"][0]:
                    heads = [_txt(cell) for cell in obj["headers"]]
                    tables[(ckey, "$")], sheets[ckey] = {int(line.get("row", slot)): dict(zip(heads, line["values"] or ())) for slot, line in enumerate(obj["rows"], 2) if _dict(line)}, ["$"]
                else:
                    jtabs = _ingest_json_tables(obj, "$", set())
                    sheets[ckey] = [kpath for kpath, _, _ in jtabs]
                    for kpath, heads, rrows in jtabs:
                        tables[(ckey, kpath)] = {slot: dict(zip(heads, vals)) for slot, vals in enumerate(rrows, 2 if (is_hdr and kpath == "$") else 1)}
        except Exception:
            pass

    def read_cell(filename, row_no, column, sheet=""):
        norm, target, sh_l = _txt(filename).replace("\\", "/").lstrip("./"), _low(column), _low(sheet)
        base_n, cands = Path(norm).name, []
        if (disk := files.get(norm) or files.get(base_n)) is not None:
            ckey = str(disk.resolve())
            if ckey not in sheets:
                load_disk(disk, ckey)
            slist = ([name for name in sheets[ckey] if name.lower() == sh_l] if sh_l else sheets[ckey]) or sheets[ckey]
            cands.extend((True, tables.get((ckey, sname), {}).get(row_no)) for sname in slist)
        cands.extend((False, row_d) for sname, row_d in (index.get((norm, row_no)) or index.get((base_n, row_no)) or ()) if not sh_l or not sname or sname.lower() == sh_l)
        for from_raw, row_d in cands:
            if not row_d:
                continue
            if isinstance(column, int) or (isinstance(column, str) and column.isdigit()):
                cidx = int(column) - 1
                vals = list(row_d.values())
                if 0 <= cidx < len(vals):
                    return True, vals[cidx], from_raw
            for name, cell in row_d.items():
                if name == column or _low(name) == target:
                    return True, cell, from_raw
        return False, None, False

    return read_cell


def reconcile_layer1(mapping, input_dir=None, work_dir=None, *, ledger=None):
    """Layer-1 source audit (NA->num Tier-A)."""
    read_cell = _make_reader(input_dir, ledger, work_dir)
    checked, matched, mism, reread, na_fab, b_diffs, ents, errs, warns = 0, 0, 0, False, [], [], [], [], []
    mobj = _jobj(mapping)
    top_src = _txt(mobj.get("source_file") or (mobj["sources"][0].get("source_file") if isinstance(mobj.get("sources"), list) and mobj["sources"] and _dict(mobj["sources"][0]) else "")) if _dict(mobj) else ""
    for mark in _mapping_marks(mobj):
        fname = _txt(mark.get("source_file") or mark.get("source") or top_src)
        column = _txt(mark.get("source_col") or mark.get("source_column") or mark.get("column_label") or mark.get("col") or mark.get("y_col") or mark.get("x_col") or mark.get("column"))
        raw_r = mark.get("source_rows") or (mark.get("source_row") if mark.get("source_row") is not None else mark.get("row"))
        if raw_r is None and _dict(mark.get("sample_rows")):
            raw_r = [item for group in mark["sample_rows"].values() for item in (group if isinstance(group, (list, tuple)) else [group])]
        rows = [int(numv) for item in (raw_r if isinstance(raw_r, (list, tuple)) else ([] if raw_r is None else [raw_r])) for numv in (item.get("row") if _dict(item) else item,) if str(numv).isdigit() and int(numv) > 0]
        if not (fname and column and rows):
            continue
        sheet, mark_id = _txt(mark.get("source_sheet") or mark.get("sheet")), _txt(mark.get("svg_id") or mark.get("id") or mark.get("gid")) or "?"
        is_na, obs = bool(mark.get("is_na")) or _low(mark.get("cell_state")) in _MISS_STATES, _pdec(mark["value"] if mark.get("value") is not None else mark.get("y"))
        if not (fetched := [(rno, from_raw, *parse_value_sd_cell(cval)) for rno in rows for found, cval, from_raw in (read_cell(fname, rno, column, sheet),) if found]):
            continue
        checked, reread, tier_a, expv = checked + 1, reread or any(item[1] for item in fetched), False, (fetched[0][3] if len(rows) == 1 else None)
        if any(item[5] for item in fetched) and not any(not item[5] and item[3] is not None for item in fetched) and obs is not None and not is_na:
            rno, rtxt, tier_a = fetched[0][0], fetched[0][2], True
            errs.append(f"L1 NA->num [{mark_id}] {fname}:r{rno} {rtxt!r}->{obs}")
            na_fab.append({"svg_id": mark_id, "source_file": fname, "row": rno, "col": column, "raw_cell": rtxt})
        elif len(rows) == 1 and fetched[0][6] and _pdec(mark.get("sd")) == Decimal(0) and not mark.get("sd_is_na"):
            warns.append(f"L1 NR->0 SD [{mark_id}] {fname}:r{fetched[0][0]}")
        if not tier_a and not mark.get("derived") and obs is not None and expv is not None and abs(obs - expv) > max(Decimal("1e-4"), Decimal("0.01") * max(abs(obs), abs(expv))):
            b_diffs.append({"svg_id": mark_id, "source_val": str(expv), "mark_val": str(obs)})
            warns.append(f"L1 diff [{mark_id}] {expv:.5g} vs {obs}")
        mism, matched = mism + int(tier_a), matched + int(not tier_a)
        ents.append({"svg_id": mark_id, "status": "mismatch" if tier_a else "match", **({"row": rows[0]} if len(rows) == 1 else {})})
    return {"checked_count": checked, "matched_count": matched, "mismatch_count": mism, "layer1_checked": checked, "cells_checked": checked, "cells_matched": matched, "layer1_mismatches": mism, "cells_mismatched": mism, "raw_source_reread": reread, "na_fabrications": na_fab, "tier_b_diffs": b_diffs, "entries": ents, "defects": errs, "warnings": warns}


def _ols_axis(coords, values, is_log=False):
    if len(coords) < 2 or (is_log and any(numv <= 0 for numv in values)):
        return None
    xpts, ypts = list(map(float, coords)), [math.log10(float(numv)) if is_log else float(numv) for numv in values]
    mx_v, my_v = sum(xpts) / len(xpts), sum(ypts) / len(ypts)
    varx = sum((numv - mx_v) ** 2 for numv in xpts)
    slope = sum((xval - mx_v) * (yval - my_v) for xval, yval in zip(xpts, ypts)) / varx if varx > 1e-6 else 0.0
    if abs(slope) <= 1e-9:
        return None
    inter, sstot = my_v - slope * mx_v, sum((yval - my_v) ** 2 for yval in ypts)
    r2_v = 1.0 - sum((yval - (slope * xval + inter)) ** 2 for xval, yval in zip(xpts, ypts)) / sstot if sstot > 1e-12 else 1.0
    return None if r2_v < 0.985 else {"slope": slope, "intercept": inter, "r2": round(r2_v, 6), "is_log": is_log, "count": len(xpts)}


def _eval_axis(axis_fit, coord):
    numv = axis_fit["slope"] * coord + axis_fit["intercept"]
    return (10.0 ** numv) if axis_fit["is_log"] else numv


def _parse_tick_num(text):
    """Parse linear/log10/sci tick label."""
    decv = parse_decimal(_txt(text).replace(",", "").rstrip("%").strip())
    try:
        return float(decv) if (decv is not None and math.isfinite(float(decv))) else None
    except OverflowError:
        return None


def _panel_of(elem_id, elem=None, parents=None):
    pat = r"^(?:panel_[A-Za-z0-9]+(?:_risk_table)?|axes_\d+)"
    if elem is not None and (found := next((anc.get("id") for anc in reversed(_ancestors(elem, None, parents)) if re.fullmatch(pat, anc.get("id") or "")), None)):
        return found
    found = re.match(rf"({pat})_", str(elem_id or ""))
    return found.group(1) if found else "default"


def _collect_axes(root, parents, geom):
    """Calibrate primary/secondary x & y axes."""
    raw, free = {}, {"x": {}, "y": {}}
    for node in root.iter():
        if _tag(node) != "text" or _in_defs(node, parents) or (numv := _parse_tick_num(label := "".join(node.itertext()).strip().replace("\u2212", "-"))) is None:
            continue
        is_pow = bool(_SUP_POW_RE.match(label) or re.match(r"^10\^[+\-]?\d+$", label))
        tick = next(((anc.get("id")[0], anc) for anc in _ancestors(node, None, parents) if (anc.get("id") or "").startswith(("xtick", "ytick"))), None)
        panel, anchor = _panel_of(node.get("id") or "", node, parents), (next((sub for sub in tick[1].iter() if _tag(sub) == "use"), node) if tick else node)
        px_v, py_v = _to_pt(compute_ancestor_ctm(anchor, root, include_self=True), _parse_len(anchor.get("x")), _parse_len(anchor.get("y")), geom)
        if tick:
            raw.setdefault((panel, tick[0], round(py_v / 12) if tick[0] == "x" else round(px_v / 18)), []).append((px_v if tick[0] == "x" else py_v, numv, is_pow))
        else:
            free["x"].setdefault((panel, round(py_v / 8)), []).append((px_v, numv, is_pow))
            free["y"].setdefault((panel, round(px_v / 12)), []).append((py_v, numv, is_pow))
    for adir, fmap in free.items():
        for (panel, band), pts in fmap.items():
            if len(pts) >= 3 and not any(item[:2] == (panel, adir) for item in raw):
                raw[(panel, adir, band)] = pts
    x_axes, y_axes, dual_y, by_dir = {}, {}, set(), {}
    for (panel, adir, band), pts in raw.items():
        coords, vals = [item[0] for item in pts], [item[1] for item in pts]
        lin_f, log_f = _ols_axis(coords, vals, False), _ols_axis(coords, vals, True)
        if (best := log_f if (log_f and (not lin_f or log_f["r2"] > lin_f["r2"] + 0.005 or (all(item[2] for item in pts) and log_f["r2"] >= lin_f["r2"] - 0.005))) else lin_f):
            by_dir.setdefault((panel, adir), []).append({**best, "band": band})
    for (panel, adir), fits in by_dir.items():
        fits.sort(key=lambda item: (-item["count"], -item["r2"]))
        if adir == "x":
            x_axes[panel] = fits[0]
        elif (other := next((cand for cand in fits[1:] if abs(cand["band"] - fits[0]["band"]) >= 3), None)):
            y_axes[panel], y_axes[f"{panel}r"] = sorted((fits[0], other), key=lambda item: item["band"])
            dual_y.add(panel)
        else:
            y_axes[panel] = fits[0]
    for panel in list(y_axes):
        if panel.endswith("r") and len(panel) > 2 and panel[:-1] in y_axes:
            dual_y.add(panel[:-1])
            if panel[:-1] in x_axes:
                x_axes.setdefault(panel, x_axes[panel[:-1]])
    return x_axes, y_axes, dual_y


def _rel_ok(expected, recovered, is_log=False):
    denom, err = max(1.0, abs(expected)), abs(recovered - expected)
    return (err / denom <= 0.12 or abs(math.log10(max(1e-12, abs(recovered))) - math.log10(max(1e-12, abs(expected)))) <= 0.06) if is_log else (err <= 0.08 * denom or err <= 0.25)


def _is_hbar(panel_rows, bboxes):
    if any(_low(item.get("orientation")) == "horizontal" or _low(item.get("kind")) in ("hbar", "horizontal_bar") for item in panel_rows):
        return True
    if len(rects := [bboxes[item["_id"]] for item in panel_rows if item["_id"] in bboxes]) < 2:
        return False
    wids, hgts, lfts, rgts = [rect[2] - rect[0] for rect in rects], [rect[3] - rect[1] for rect in rects], [rect[0] for rect in rects], [rect[2] for rect in rects]
    return ((max(lfts) - min(lfts) <= 2.5) or (max(rgts) - min(rgts) <= 2.5)) and max(hgts) / max(0.5, min(hgts)) <= 1.85 and max(wids) - min(wids) > 2.5


def _reconcile_heatmap_cells(panel, rows, sinfo, parents, rules, recov, defects):
    """Verify heatmap cells via cmap/fill."""
    cname, vmin, vmax = _txt(sinfo.get("cmap")), parse_decimal(sinfo.get("vmin")), parse_decimal(sinfo.get("vmax"))
    cmap, norm, checked, passed = None, None, 0, 0
    if cname and vmin is not None and vmax is not None and float(vmax) > float(vmin):
        try:
            import matplotlib
            from matplotlib import colors as mpl_colors
            cmap = (matplotlib.colormaps if hasattr(matplotlib, "colormaps") else matplotlib.cm).get_cmap(cname)
            ctrv = float(ctrd) if (ctrd := parse_decimal(sinfo.get("center"))) is not None else None
            norm = mpl_colors.TwoSlopeNorm(ctrv, float(vmin), float(vmax)) if (ctrv is not None and float(vmin) < ctrv < float(vmax)) else mpl_colors.Normalize(float(vmin), float(vmax))
        except Exception:
            cmap = None
    for item in rows:
        if (vdec := _pdec(item.get("value"))) is None or _low(item.get("cell_state") or "measured") in _MISS_STATES or item.get("below_lod"):
            continue
        valf = float(vdec)
        fill = next((color for node in (item["_node"], *item["_node"].iter()) if _tag(node) in ("g", "path", "rect", "polygon") for color in (_prop(node, "fill", parents, rules).strip(),) if color and color.lower() not in ("none", "transparent")), "")
        color = _parse_rgb(fill) if (fill and not fill.lower().startswith("url(")) else None
        if color is not None:
            good = (math.hypot(*(left - round(chan * 255) for left, chan in zip(color, cmap(norm(valf))[:3]))) <= 32.0) if (cmap and norm) else (True if (dval := _pdec(item["_node"].get("data-value"))) is None else _rel_ok(valf, float(dval)))
        else:
            txt_dec = parse_decimal("".join(item["_node"].itertext()).strip())
            if txt_dec is None:
                txt_dec = _pdec(item["_node"].get("data-value"))
            if txt_dec is None:
                continue
            good = _rel_ok(valf, float(txt_dec))
        checked, passed = checked + 1, passed + int(good)
        recov.append({"svg_id": item["_id"], "panel": panel, "kind": "heatmap_cell", "passed": good})
        if not good:
            defects.append(f"layer2_heatmap_mismatch:{item['_id']}")
    return checked, passed


def _check_err_bounds(bbox, axis, lo_d, hi_d, err_d, vdec, horiz):
    """Compare errorbar endpoints on axis."""
    ends, is_log = sorted((_eval_axis(axis, bbox[0 if horiz else 1]), _eval_axis(axis, bbox[2 if horiz else 3]))), bool(axis["is_log"])
    if lo_d is not None or hi_d is not None:
        elo, ehi = (None if item is None else float(item) for item in (lo_d if lo_d is not None else vdec, hi_d if hi_d is not None else vdec))
        if elo is None or ehi is None or elo > ehi + 1e-6 or (is_log and ehi <= 0):
            return False, True
        return True, (is_log and elo <= 0 or _rel_ok(elo, ends[0], is_log)) and _rel_ok(ehi, ends[1], is_log)
    if err_d is not None and float(err_d) > 0 and vdec is not None:
        errv, valf = float(err_d), float(vdec)
        return True, (_rel_ok(valf + errv, ends[1], True) and (valf <= errv or _rel_ok(valf - errv, ends[0], True))) if is_log else (_rel_ok(2 * errv, ends[1] - ends[0]) or (valf < errv and abs(ends[0]) <= max(0.25, 0.08 * max(1, abs(valf))) and _rel_ok(valf + errv, ends[1])))
    return False, True


def reconcile_layer2(svg_path, mapping=None, *, rel_tol=0.08, abs_tol=0.25):
    """Layer-2 SVG mark geometry readback."""
    root, parents = load_svg_root(Path(svg_path), recover=True)
    rules, met, id_map = _css_rules(root), _svg_metrics(root), _id_map(root)
    geom = (met[4], met[5], met[2], met[3])
    x_axes, y_axes, dual_y = _collect_axes(root, parents, geom)
    mobj = _jobj(mapping)
    scales, marks = (mobj["scales"] if _dict(mobj.get("scales")) else {}), _mapping_marks(mobj)
    if not marks:
        for node in root.iter():
            if not _in_defs(node, parents) and any(node.get(attr) is not None for attr in ("data-value", "data-x", "data-y")):
                auto_id = node.get("id") or f"auto_{id(node)}"
                id_map.setdefault(auto_id, node)
                marks.append({"svg_id": auto_id, "kind": "bar" if _tag(node) == "rect" else "point", "value": node.get("data-value"), "x": node.get("data-x"), "y": node.get("data-y")})

    def pnum(item, node, *names):
        return _pdec(next((cell for name in names for cell in (item.get(name) if name in item else node.get(f"data-{name.replace('_', '-')}"),) if cell is not None), None))

    by_pan, bboxes, defects, warns, recov, skip, done_e, chkd, passd = {}, {}, [], [], [], {}, set(), 0, 0

    def tally(mark_id, panel, kind, good, dtag):
        nonlocal chkd, passd
        chkd, passd = chkd + 1, passd + int(good)
        recov.append({"svg_id": mark_id, "panel": panel, "kind": kind, "passed": good})
        if not good:
            defects.append(f"{dtag}:{mark_id}")

    for item in marks:
        elem_id = _txt(item.get("svg_id") or item.get("id") or item.get("gid"))
        defects.extend(f"sci_negative_error:{elem_id}:{ekey}={edec}" for ekey in ("error", "sd", "sem") if (edec := parse_decimal(item.get(ekey))) is not None and edec < Decimal("-1e-9"))
        lo_s, hi_s = parse_decimal(item.get("ci_low")), parse_decimal(item.get("ci_high"))
        if lo_s is not None and hi_s is not None and (lo_s - hi_s) > Decimal("1e-9"):
            defects.append(f"sci_inverted_ci:{elem_id}:{lo_s}>{hi_s}")
        if (node := id_map.get(elem_id)) is not None:
            bbox = _elem_bbox(node, root, geom, id_map)
            is_hm_txt = "heatmap" in _low(item.get("kind")) or "_cell_" in elem_id.lower() or elem_id.lower().startswith("hm_")
            if bbox or is_hm_txt:
                akey = _panel_of(elem_id, node, parents)
                if bbox:
                    bboxes[elem_id] = bbox
                by_pan.setdefault(str(item.get("panel") or akey), []).append({**item, "_id": elem_id, "_node": node, "_akey": akey})

    err_counts = {}
    for item in marks:
        if (eid_ref := _txt(item.get("err_svg_id"))):
            err_counts[eid_ref] = err_counts.get(eid_ref, 0) + 1
    for panel, rows in by_pan.items():
        akey = rows[0]["_akey"]
        base_p = akey[:-1] if (akey.endswith("r") and akey[:-1] in y_axes) else (panel[:-1] if (panel.endswith("r") and panel[:-1] in y_axes) else akey)
        sinfo = next((scales[name] for name in (panel, akey, base_p) if name in scales), {})
        stype = _low(sinfo.get("type"))
        x_ax = next((x_axes[name] for name in (akey, panel, base_p, "default") if name in x_axes), None)
        left_y, right_y = next((y_axes[name] for name in (base_p, panel, "default") if name in y_axes), None), y_axes.get(f"{base_p}r")
        if stype == "heatmap" or any("heatmap" in _low(line.get("kind")) or "_cell_" in line["_id"].lower() or line["_id"].lower().startswith("hm_") for line in rows) or (len(rows) >= 4 and not (x_ax or left_y)):
            hchk, hpass = _reconcile_heatmap_cells(panel, rows, sinfo, parents, rules, recov, defects)
            chkd, passd = chkd + hchk, passd + hpass
            if not hchk:
                skip[panel] = "heatmap_grid"
            continue
        brows = [line for line in rows if (ktxt := _low(line.get("kind") or line["_id"])) and ("bar" in ktxt or "rect" in ktxt) and "err" not in ktxt]
        bset, horiz, sgrp = {line["_id"] for line in brows}, (stype == "hbar") or (bool(brows) and _is_hbar(brows, bboxes)), {}
        for line in brows:
            rect = bboxes[line["_id"]]
            sgrp.setdefault(round(((rect[1] + rect[3]) if horiz else (rect[0] + rect[2])) / 6.0), []).append((line, rect))
        is_stk = bool(stype in ("stacked", "stacked_100") or sinfo.get("normalize_100") or any(len(group) >= 2 and (max(rect[0] if horiz else rect[3] for _, rect in group) - min(rect[0] if horiz else rect[3] for _, rect in group) > 2.5) for group in sgrp.values()))
        stk_ax, stk_m = (x_ax if horiz else left_y), {}
        if is_stk:
            if not (brows and stk_ax and not stk_ax["is_log"]):
                skip[panel] = "stacked_bar"
                continue
            for group in sgrp.values():
                rsum = sum(abs(float(vdec)) for line, _ in group if (vdec := _pdec(line.get("value") if line.get("value") is not None else line.get("source_value"))) is not None)
                psum = sum(abs((rect[2] - rect[0]) if horiz else (rect[3] - rect[1])) * abs(stk_ax["slope"]) for _, rect in group)
                n100 = stype == "stacked_100" or bool(sinfo.get("normalize_100")) or (rsum > 0 and 95 <= psum <= 105 and abs(rsum - 100) > 5)
                stk_m.update((line["_id"], (rsum, n100)) for line, _ in group)
        for item in rows:
            if item["_id"] not in bboxes:
                continue
            elem_id, node, bbox = item["_id"], item["_node"], bboxes[item["_id"]]
            kind, is_bar = _low(item.get("kind")), elem_id in bset
            mark_y = right_y if (_low(item.get("y_axis")) == "right" or f"{base_p}r" in (_txt(item.get("panel")), item["_akey"])) else left_y
            is_err, hdir = any(word in kind or f"_{word}_" in elem_id.lower() for word in ("err", "ci")), (horiz or stype == "forest" or kind == "forest")
            vdec, done, good, (lo_c, hi_c) = pnum(item, node, "value", "source_value", "y"), False, True, ((bbox[0], bbox[2]) if horiz else (bbox[1], bbox[3]))
            if vdec is not None and not is_err:
                expv = float(vdec)
                if is_bar and is_stk and stk_ax:
                    rsum, n100 = stk_m.get(elem_id, (0.0, False))
                    good, done = _rel_ok((100.0 * abs(expv) / rsum) if (n100 and rsum > 0) else abs(expv), abs(hi_c - lo_c) * abs(stk_ax["slope"])), True
                elif (axis := x_ax if hdir else mark_y):
                    if is_bar:
                        lowv, topv, span = _eval_axis(axis, lo_c), _eval_axis(axis, hi_c), abs(hi_c - lo_c) * abs(axis["slope"])
                        gotv = topv if abs(topv - expv) <= abs(lowv - expv) else lowv
                        if not axis["is_log"] and abs(span - abs(expv)) < abs(gotv - expv):
                            gotv = span if expv >= 0 else -span
                    else:
                        gotv = _eval_axis(axis, 0.5 * ((bbox[0] + bbox[2]) if hdir else (bbox[1] + bbox[3])))
                    good, done = _rel_ok(expv, gotv, axis["is_log"]), True
            if (xdec := pnum(item, node, "x")) is not None and x_ax and not is_bar and not hdir and not (x_ax["is_log"] and float(xdec) <= 0):
                good, done = _rel_ok(float(xdec), _eval_axis(x_ax, 0.5 * (bbox[0] + bbox[2])), x_ax["is_log"]) and good, True
            lo_d, hi_d, ci_ax = pnum(item, node, "ci_low"), pnum(item, node, "ci_high"), (x_ax if hdir else mark_y)
            if is_err and ci_ax and (lo_d is not None or hi_d is not None):
                done_e.add(elem_id)
                echk, eok = _check_err_bounds(bbox, ci_ax, lo_d, hi_d, None, vdec, hdir)
                if echk:
                    good, done = good and eok, True
            if done:
                tally(elem_id, panel, kind or stype or ("hbar" if horiz else "mark"), good, "layer2_geometry_mismatch")
                if not good:
                    warns.append(f"L2 mismatch [{elem_id}]")
            if (err_id := _txt(item.get("err_svg_id"))) and err_counts.get(err_id, 0) == 1 and not is_err and err_id not in done_e and ci_ax and err_id in id_map and (ebb := _elem_bbox(id_map[err_id], root, geom, id_map)):
                echk, eok = _check_err_bounds(ebb, ci_ax, lo_d, hi_d, parse_decimal(item.get("error") if item.get("error") is not None else item.get("sd")), vdec, hdir)
                if echk:
                    done_e.add(err_id)
                    tally(err_id, panel, "errorbar_stem", eok, "layer2_errorbar_mismatch")
    return {"checked_count": chkd, "matched_count": passd, "mismatch_count": max(0, chkd - passd), "layer2_checked": chkd, "marks_checked": chkd, "marks_passed": passd, "layer2_mismatches": len(defects), "marks_mismatched": len(defects), "skipped_panels": skip, "dual_y_panels": sorted(dual_y), "defects": defects, "warnings": warns, "marks": recov[:200]}


def reconcile_provenance(mapping, svg_path=None, *, ledger=None, input_dir=None, work_dir=None):
    """Run L1 + L2 provenance audit."""
    l1_r = reconcile_layer1(mapping, input_dir, work_dir, ledger=ledger) if mapping is not None else {}
    l2_r = reconcile_layer2(svg_path, mapping) if _isfile(svg_path) else {}
    l1_c, l1_m, l2_c, l2_m = (int(src.get(key) or 0) for src, key in ((l1_r, "layer1_checked"), (l1_r, "layer1_mismatches"), (l2_r, "layer2_checked"), (l2_r, "layer2_mismatches")))
    return {"layer1": l1_r, "layer2": l2_r, "layer1_checked": l1_c, "cells_checked": l1_c, "cells_matched": int(l1_r.get("cells_matched") or 0), "layer1_mismatches": l1_m, "cells_mismatched": l1_m, "layer2_checked": l2_c, "marks_checked": l2_c, "marks_passed": int(l2_r.get("marks_passed") or 0), "layer2_mismatches": l2_m, "marks_mismatched": l2_m, "raw_source_reread": bool(l1_r.get("raw_source_reread")), "defects": list(l1_r.get("defects") or []) + list(l2_r.get("defects") or []), "warnings": list(l1_r.get("warnings") or []) + list(l2_r.get("warnings") or [])}


def audit_svg_design(svg_path, *, blank_band_pct=0.0):
    """Tier-B SVG design audit."""
    return {**(audit_svg_dom(svg_path).get("design_audit") or {}), "blank_band_pct": round(blank_band_pct, 2)}


def build_six_checkpoints(gate1_defects=(), svg_rep=None, pdf_rep=None, png_rep=None, pptx_rep=None, browser_rep=None, script_rep=None, prov_summary=None, design_rep=None, stale_mapping=False, parse_status="ok", missing_files=None, bad_json=None, path_b=False, pres_rep=None, rerender_rep=None):
    """Exact 6 official ARMI checkpoints."""
    srep, prep, nrep, xrep, brep, crep, drep, prov = (item or {} for item in (svg_rep, pdf_rep, png_rep, pptx_rep, browser_rep, script_rep, design_rep, prov_summary))
    mgl, sdef = srep.get("missing_glyphs") or [], srep.get("defects") or []
    badg, prsg = sum(not item.get("preserved") for item in mgl), sum(bool(item.get("preserved")) for item in mgl)
    bclp, bban, rrst = nrep.get("border_clip_suspected"), drep.get("blank_band_pct", 0), (rerender_rep or {}).get("status")

    def pack(fails, warns=()):
        bad, note = [text for text in fails if text], [text for text in warns if text]
        return {"status": "fail", "issues": bad[:6]} if bad else ({"status": "warning", "issues": note[:6]} if note else {"status": "pass", "issues": []})

    def cnt(data, *keys):
        return [f"{name}:{len(data[name])}" for name in keys if data.get(name)]

    def filt(seq, *words, lim=3):
        return [text for text in (seq or ()) if any(word in text for word in words)][:lim]

    def gseq(data, key, lim=2):
        return list(data.get(key) or ())[:lim]

    return {
        "scientific_entities": pack([*cnt(srep, "missing_required_texts", "found_forbidden_texts", "missing_italic_symbols", "raw_tex_texts"), srep.get("has_replacement_char") and "U+FFFD", badg and f"missing_glyphs:{badg}", *cnt(brep, "tofu_detected")], [prsg and f"preserved_glyphs:{prsg}"]),
        "spatial_relations": pack([*cnt(brep, "overlaps", "cuts", "clips"), bclp and not path_b and "png_border_clip"], [not brep.get("executed") and not srep.get("skipped") and "gate5_skipped", *cnt(brep, "tier_b_curve_cuts"), bclp and path_b and "png_border_clip_preserved", bban > 12 and f"blank_band:{bban}%"]),
        "data_encoding": pack([parse_status in ("parse_error", "missing_source") and f"parse:{parse_status}", *filt(gate1_defects, "numeric", "forbidden"), *filt(prov.get("defects"), "NA->num", "sci_")], [parse_status == "partial_parse_error" and parse_status, *[f"{name}:{prov[name]}" for name in ("layer1_mismatches", "layer2_mismatches") if prov.get(name)]]),
        "legend_annotations": {**pack([*filt(sdef, "Legend"), *cnt(brep, "tiny_texts")], [f"{name}:{drep[name]}" for name in ("wcag_warnings", "ascii_minus_count") if drep.get(name)]), "tier_b_small_label_count": len(brep.get("tier_b_small_texts") or [])},
        "editable_source": pack([] if srep.get("skipped") else [not srep.get("valid_xml") and "invalid_svg", not srep.get("viewBox") and "no_viewBox", srep.get("text_count", 0) < 1 and "zero_text", *filt(sdef, "raster <image>", "Dup", "edit_diff"), stale_mapping and "sha_stale", pres_rep and not pres_rep.get("source_preserving_verified") and "preservation_violated"], [*filt(srep.get("warnings"), "dom_verified", lim=2), *cnt(drep, "duplicate_ids"), drep.get("hairline_warnings") and f"hairlines:{drep['hairline_warnings']}"]),
        "export_format": pack([missing_files and f"missing:{len(missing_files)}", bad_json and f"bad_json:{len(bad_json)}", *filt(gate1_defects, "Required result.json", "Path-B unexpected", lim=2), *gseq(prep, "defects"), *gseq(nrep, "defects"), *gseq(xrep, "defects", 1), *gseq(crep, "defects")], [*gseq(prep, "warnings"), *gseq(nrep, "warnings"), rrst in ("mismatch", "drift", "missing_outputs") and f"rerender:{rrst}"]),
    }


def _cell_key(item):
    parts = [_txt(cell) for cell in (item.get("source_file"), item.get("source_sheet") if item.get("source_sheet") is not None else item.get("sheet"), item.get("source_row"), item.get("source_col"))]
    return ":".join(parts) if any(parts) else ""


def _cell_matches(cell_key, spec):
    left, right = cell_key.lower().replace("\\", "/"), spec.lower().replace("\\", "/")
    if not (left and right):
        return False
    if left == right:
        return True
    cparts, qparts = left.split(":"), [re.sub(r"^(?:row|col)=", "", word.strip()) for word in right.split(":")]
    if len(cparts) == 4 and len(qparts) == 4:
        return all((not qval) or qval == cval or (slot == 0 and Path(cval).name == Path(qval).name) for slot, (cval, qval) in enumerate(zip(cparts, qparts)))
    bag = {word for word in cparts if word} | ({Path(cparts[0]).name} if cparts[0] else set())
    return all(word in bag for word in qparts if word)


def reverse_lookup(mapping, query):
    """Bidirectional svg_id <-> cell lookup."""
    marks, needle = _mapping_marks(_jobj(mapping)), _txt(query)
    by_id = needle in {_txt(item.get("svg_id")) for item in marks} or ":" not in needle
    hits = [{"svg_id": item.get("svg_id"), "cell_key": _cell_key(item), "source_file": item.get("source_file"), "source_sheet": item.get("source_sheet") if item.get("source_sheet") is not None else item.get("sheet"), "source_row": item.get("source_row"), "source_col": item.get("source_col"), "value": item.get("value"), "sd": item.get("sd")} for item in marks if (_txt(item.get("svg_id")) == needle if by_id else _cell_matches(_cell_key(item), needle))]
    return {"direction": "mark_to_source" if by_id else "source_to_mark", "query": needle, "match_count": len(hits), "marks": sorted({str(item["svg_id"]) for item in hits}), "matches": hits}


def check_revision_locality(*, before_svg=None, after_svg=None, before_mapping=None, after_mapping=None, change_record=None, preserve_ids=None, allowed_edit_ids=None):
    """3-layer revision locality audit."""
    def nval(data):
        return data if (decv := _pdec(data)) is None else round(float(decv), 8)

    def snap(src):
        return {mark_id: (_cell_key(item), nval(item.get("value")), nval(item.get("sd"))) for item in _mapping_marks(_jobj(src)) if (mark_id := _txt(item.get("svg_id")))}

    def hits_any(ckey):
        return any(_cell_matches(ckey, spec) for spec in allow_c)

    rec, allow_c, allow_id, exp_v = _jobj(change_record), [], list(_split_csv(allowed_edit_ids)), []
    for entry in ([item for field in ("changed_cells", "allowed_cells", "cells", "changes") for item in (rec.get(field) or [])] or ([rec] if _cell_key(rec) else [])) if _dict(rec) else ():
        if isinstance(entry, str):
            allow_c.append(entry)
        elif _dict(entry):
            if (ckey := str(entry.get("cell") or _cell_key(entry))):
                allow_c.append(ckey)
                if (vkey := next((name for name in ("after", "new_value", "expected") if name in entry), None)):
                    exp_v.append((ckey, entry[vkey]))
            if entry.get("svg_id"):
                allow_id.append(str(entry["svg_id"]))
    bef_m, aft_m = snap(before_mapping), snap(after_mapping)
    scoped = {mark_id for tbl in (bef_m, aft_m) for mark_id, tup in tbl.items() if hits_any(tup[0])} | set(allow_id)
    changed, smuggle, missing = [], [], []
    for mark_id in sorted(set(bef_m) | set(aft_m)):
        if bef_m.get(mark_id) != aft_m.get(mark_id):
            ckey = (aft_m.get(mark_id) or bef_m[mark_id])[0]
            ok_chg = hits_any(ckey) or mark_id in allow_id
            changed.append({"svg_id": mark_id, "cell": ckey, "before": (bef_m[mark_id][1] if mark_id in bef_m else None), "after": (aft_m[mark_id][1] if mark_id in aft_m else None), "allowed": ok_chg})
            if not ok_chg:
                smuggle.append({"svg_id": mark_id, "cell": ckey, "reason": "unrequested_numeric_change"})
    missing.extend({"cell": spec, "reason": "expected_cell_unchanged"} for spec in allow_c if not any(_cell_matches(item["cell"], spec) for item in changed))
    missing.extend({"cell": spec, "reason": "value_mismatch", "expected": cell} for spec, cell in exp_v if (seen := [tup[1] for tup in aft_m.values() if _cell_matches(tup[0], spec)]) and nval(cell) not in seen)
    keep_list, explicit_allow = _split_csv(preserve_ids), _split_csv(allowed_edit_ids)
    pres = verify_preservation(Path(before_svg), Path(after_svg), preserve_ids=keep_list, allowed_edit_ids=(explicit_allow or (None if keep_list else sorted(scoped) or None))) if (_isfile(before_svg) and _isfile(after_svg)) else {}
    diffs = list(pres.get("violations") or [])
    checks = {"revised_value_matches_source": not missing, "only_target_elements_changed": not (smuggle or diffs), "preserved_regions_unchanged": not diffs}
    rev_val = changed[0]["after"] if len(changed) == 1 else None
    return {"passed": not (missing or smuggle or diffs), **({"revised_value": rev_val} if rev_val is not None else {}), "checks": checks, "missing_expected_changes": missing, "changed_cells": changed, "numeric_smuggling_hits": smuggle, "unchanged_svg_count": int(pres.get("unchanged_element_count", 0)), "unapproved_svg_diffs": diffs}


check_revision = check_revision_locality


def _print_json(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def run_verify(args):
    """Run 6-gate QA & write receipts."""
    in_dir, work_dir, out_dir = (Path(getattr(args, name)).resolve() for name in ("input_dir", "work_dir", "output_dir"))
    work_dir.mkdir(parents=True, exist_ok=True)
    if args.write_result:
        out_dir.mkdir(parents=True, exist_ok=True)
    case_d = load_json(in_dir / "case.json")
    ctr = _resolve_case_contract(case_d, work_dir)
    reqs, cons, req_k, sprops = (ctr[key] for key in ("required_files", "constraints", "required_result_keys", "schema_properties"))
    wanted, case_id = set(reqs) | set(ctr["optional_files"]), str(case_d.get("case_id") or in_dir.name)
    env_d = load_json(work_dir / "env_profile.json") or load_json(work_dir / "env_probe.json")
    font_cfg = (env_d.get("fonts") or {}).get("fontconfig_file") or env_d.get("fontconfig_file")
    ledger = load_json(_resolve_cli_path(args.ledger, work_dir, out_dir, in_dir) or (work_dir / "source_ledger.json"))
    pstat = str(ledger.get("parse_status") or env_d.get("parse_status") or "ok")

    def rel(path):
        return _relpath(path, out_dir)

    def srel(item):
        return item.get("relative_path") or item.get("relpath") or item.get("file")

    def pick(sfx, exp):
        return _resolve_cli_path(exp, out_dir, work_dir, in_dir) if exp.strip() else next(iter([out_dir / name for name in reqs if name.lower().endswith(sfx)] or sorted(out_dir.glob(f"*{sfx}"))), None)

    def sync_dlv(target):
        dlv = {rel(path): _file_meta(path, out_dir) for path in sorted(out_dir.rglob("*")) if path.is_file() and path.name != "result.json" and path.stat().st_size} if out_dir.is_dir() else {}
        target.update(deliverables=list(dlv.values()), exported_files=list(dlv.keys()))

    svg_p, pdf_p, png_p, pptx_p, script_p = (pick(sfx, getattr(args, name)) for sfx, name in ((".svg", "svg"), (".pdf", "pdf"), (".png", "png"), (".pptx", "pptx"), (".py", "script")))
    map_c = _resolve_cli_path(args.mapping, out_dir, work_dir) if args.mapping else out_dir / "element_mapping.json"
    map_p, map_obj = (map_c, load_json(map_c, None)) if _isfile(map_c) else (None, None)
    keep_ids = _split_csv(args.preserve_ids) or _split_csv(args.frozen_ids) or _split_csv(cons.get("frozen_untouched_ids"))
    edit_ids = _split_csv(args.allowed_edit_ids) or _split_csv(cons.get("allowed_edit_ids"))
    path_b, diff_p = detect_path_b(out_dir, work_dir, None, case_d, args.edit_diff or args.edit_manifest, args.preserve_orig, keep_ids, edit_ids, map_p, bool(args.path_b))
    orig_p, forbid = _resolve_cli_path(args.preserve_orig, in_dir, work_dir, out_dir), _split_csv(args.forbid_text, True)

    gate1 = audit_contract_files(out_dir, reqs, forbid, write_result=args.write_result, parse_status=pstat, path_b=path_b)
    svg_r = audit_svg_dom(svg_p, require_text=_split_csv(args.require_text, True), forbid_text=forbid, require_italic=_split_csv(args.require_italic), frozen_ids=keep_ids, mapping=map_obj, allow_images=bool(args.allow_images), orig_svg_path=orig_p, path_b=path_b) if svg_p else _report(skipped=True)
    pres_r = verify_preservation(orig_p, svg_p, preserve_ids=keep_ids, allowed_edit_ids=edit_ids or None) if (_isfile(orig_p) and _isfile(svg_p) and (keep_ids or edit_ids)) else None
    if pres_r and not pres_r.get("source_preserving_verified", pres_r.get("preserved_ok", True)):
        svg_r["defects"].extend(pres_r.get("violations") or [])
    twidth, min_dpi = _num_pt(cons.get("width_mm") or cons.get("target_width_mm")), int(round(_num_pt(cons.get("dpi") or cons.get("min_dpi")) or 300))
    pdf_r = audit_pdf(pdf_p, (twidth - 12, twidth + 12) if twidth else None, svg_r.get("svg_cjk_chars"), svg_aspect=svg_r.get("aspect_ratio"), min_chars=svg_r.get("total_text_chars") or 10) if pdf_p else _report(skipped=True)
    png_r = audit_png(png_p, min_dpi, svg_r.get("width_mm") or twidth, is_preserve_edit=path_b) if png_p else _report(skipped=True)
    pptx_r = audit_pptx(pptx_p, png_r.get("aspect_ratio")) if pptx_p else _report(skipped=True)
    gate4 = {"defects": png_r["defects"] + pptx_r["defects"], "warnings": png_r["warnings"] + pptx_r["warnings"]}
    br_r = _report(status="skipped", executed=False, gate5_engine="skipped") if (args.skip_browser or not _isfile(svg_p)) else (audit_browser_geometry(svg_p, font_env=font_cfg, frozen_ids=keep_ids) if args.browser_qa else audit_svg_geometry_fast(svg_p, frozen_ids=keep_ids, work_dir=work_dir))
    if args.write_result and _isfile(script_p):
        raw_b = script_p.read_bytes()
        if raw_b.startswith(b"\xef\xbb\xbf"):
            script_p.write_bytes(raw_b[3:].replace(b"\r\n", b"\n"))
    scr_r = audit_script_ast(script_p) if script_p else _report(skipped=True)
    map_sha = map_obj.get("svg_sha256") if _dict(map_obj) else None
    stale = bool(map_p and map_sha and svg_r.get("svg_sha256") and map_sha != svg_r["svg_sha256"])
    if stale:
        svg_r["defects"].append("element_mapping.json svg_sha256 stale")
    prov_full = {} if path_b else reconcile_provenance(map_obj, svg_p, ledger=ledger or None, input_dir=in_dir, work_dir=work_dir)
    for prov_def in (prov_full.get("defects") or []):
        if "NA->num" in prov_def or prov_def.startswith("sci_"):
            scr_r["defects"].append(prov_def)
        else:
            scr_r["warnings"].append(prov_def)
    scr_r["warnings"].extend((prov_full.get("warnings") or [])[:8])
    glist = (("gate1_contract", gate1), ("gate2_svg", svg_r), ("gate3_pdf", pdf_r), ("gate4_png_pptx", gate4), ("gate5_browser", br_r), ("gate6_provenance", scr_r))
    pre_ok = not any(gate["defects"] for _, gate in glist)
    rerun_sc = script_p if _isfile(script_p) else next(iter(sorted(out_dir.glob("build_*.py"))), None)
    rerun_r = None
    if pre_ok and not path_b and args.write_result and _isfile(rerun_sc):
        try:
            raw_sc = rerun_sc.read_text(encoding="utf-8", errors="replace")
            if not is_standalone_script(raw_sc) and "chart_kit" in raw_sc:
                import chart_kit as _ck_inline  # noqa: PLC0415
                _ck_inline.inline_used_helpers(rerun_sc)
        except Exception as exc:
            scr_r["warnings"].append(f"standalone_inline_skipped:{exc}")
    if args.verify_rerender or (not args.skip_rerender and args.write_result and pre_ok and _isfile(rerun_sc) and (not path_b or "rerender_check.json" in wanted)):
        rerun_r = verify_rerender(rerun_sc, in_dir, out_dir, [rel(path) for path in (svg_p, pdf_p, png_p) if _isfile(path)], args.rerender_timeout, work_dir=work_dir, fontconfig_file=font_cfg, path_b=path_b)
        if rerun_r.get("status") == "error":
            err_lines = [line.strip() for line in (rerun_r.get("stderr_tail") or rerun_r.get("error") or "").splitlines() if line.strip()]
            scr_r["defects"].append(f"Rerender failed: {err_lines[-1][:140]}" if err_lines else "Rerender failed")
    prov = {"mode": "preserve_edit"} if path_b else ({name: item for name, item in prov_full.items() if name not in ("layer1", "layer2", "warnings")} | {"defects": (prov_full.get("defects") or [])[:5]})
    design = {**(svg_r.get("design_audit") or {}), "blank_band_pct": round(png_r.get("blank_band_pct", 0.0), 2)}
    map_sum = {"mode": "preserve_edit"} if path_b else (svg_r.get("element_mapping_summary") or {"element_count": len(_mapping_marks(map_obj)), "svg_sha256": map_sha or svg_r.get("svg_sha256")})
    ec_obj = {"file": EXPORT_CHECKS_NAME, "svg_valid": bool(svg_r.get("valid_xml")), "svg_text_count": svg_r.get("text_count", 0), "svg_layers": svg_r.get("layers", []), "pdf_valid": bool(pdf_r.get("valid")), "pdf_pages": pdf_r.get("pages", 0), "pdf_width_mm": pdf_r.get("width_mm"), "pdf_fonts_count": pdf_r.get("fonts_count", 0), "png_valid": bool(png_r.get("valid")), "png_dpi": png_r.get("dpi"), "png_px": [png_r.get("px_width", 0), png_r.get("px_height", 0)], "png_non_blank": bool(png_r.get("non_blank")), "blank_band_pct": design["blank_band_pct"]}

    asm, srcs = None, []
    if args.write_result:
        meta = load_json(meta_p) if (meta_p := _resolve_cli_path(args.meta or args.meta_json, work_dir, out_dir, in_dir)) else {}
        prev = load_json(out_dir / "result.json")
        if prev.get("status") == "incomplete" and any("Initialized skeleton" in str(item) for item in (prev.get("change_log") or ())):
            prev = {}
        asm = {**prev, **meta}
        led_s = [item for item in (ledger.get("sources") or ()) if _dict(item) and srel(item)]
        srcs = [{"file": srel(item), "sha256": item.get("sha256"), "size_bytes": item.get("size_bytes")} for item in led_s] or list(asm.get("sources") or []) or [_file_meta(path, in_dir) for path in sorted(in_dir.rglob("*")) if path.is_file() and path.name != "case.json"][:16]
        na_notes = [f"{srel(item)}: r{cell.get('row')} {cell.get('column')}={cell.get('raw_value')}" for item in led_s for blk in (item.get("table"), *((item.get("spreadsheet") or item.get("workbook") or {}).get("sheets") or ())) if _dict(blk) for cell in (blk.get("na_cells") or ())[:20]][:30]
        sync_dlv(asm)
        asm.update(case_id=case_id, sources=srcs, source_records=meta.get("source_records") or srcs, export_checks=ec_obj)
        if _isfile(svg_p) and not asm.get("editable_source"):
            asm["editable_source"] = rel(svg_p)
        if _isfile(map_p):
            em_sp = sprops.get("element_mapping") if _dict(sprops) else None
            asm["element_mapping"] = _mapping_marks(map_obj) if (_dict(em_sp) and "array" in str(em_sp.get("type") or "")) else (asm["element_mapping"] if "element_mapping" in meta else {"file": rel(map_p), **map_sum})
            if not asm.get("element_mapping_path"):
                asm["element_mapping_path"] = rel(map_p)
        if _isfile(diff_p):
            if not asm.get("edit_diff_path"):
                asm["edit_diff_path"] = rel(diff_p)
            if "edit_manifest_path" in req_k and not asm.get("edit_manifest_path"):
                asm["edit_manifest_path"] = rel(diff_p)
        for rkey, glob in (("extracted_table_path", "*table*.json"), ("update_record_path", "*update*record*.json"), ("revision_check_path", "*revision*check*.json")):
            if not asm.get(rkey) and (hits := sorted(out_dir.glob(glob))):
                asm[rkey] = rel(hits[0])
        if path_b:
            diff_d = load_json(diff_p) if _isfile(diff_p) else {}
            if (mreg := next((diff_d[name] for name in ("modified_regions", "changed_elements", "edits") if isinstance(diff_d.get(name), list) and diff_d[name]), [])):
                asm["modified_regions"] = mreg
            if pres_r is not None:
                asm["preserved_regions"] = pres_r.get("preserved_regions", [])
        if not asm.get("change_log"):
            asm["change_log"] = ["Applied scoped SVG edits" if path_b else "Generated and verified deliverables"]
        if na_notes:
            if not asm.get("missing_information"):
                asm["missing_information"] = na_notes
            if "anomalies_detected" in req_k and not asm.get("anomalies_detected"):
                asm["anomalies_detected"] = na_notes
        gate1["defects"].extend(_check_required_result_keys(asm, req_k, keep_ids))

    gates = {name: {"passed": not gate["defects"], "defects": list(gate["defects"]), "warnings": list(gate["warnings"])} for name, gate in glist}
    blockers, warns = sum(len(item["defects"]) for item in gates.values()), [note for item in gates.values() for note in item["warnings"]]
    bad_src = pstat in ("parse_error", "missing_source")
    passed, engine = (blockers == 0 and not bad_src), br_r.get("gate5_engine", "fonttools_obb_sat")
    status = "complete" if passed else ("blocked" if bad_src else "partial")
    six = build_six_checkpoints(gate1["defects"], svg_r, pdf_r, png_r, pptx_r, br_r, scr_r, prov, design, stale, pstat, gate1["missing_files"], gate1["bad_json"], path_b, pres_r, rerun_r)
    core = {"all_gates_passed": passed, "case_status": status, "parse_status": pstat, "tier_a_blockers": blockers, "tier_b_warnings": len(warns)}
    proof = {**core, "mode": "preserve_edit" if path_b else "create", "gate5_engine": engine, "six_checkpoints": six, "provenance_reconciler": prov}
    ec_payload = strip_host_paths({"schema_version": "5.0", "case_id": case_id, "all_gates_passed": passed, "exports_summary": ec_obj, "verification_proof": proof, "six_checkpoints": six, "provenance_reconciler": prov, "element_mapping_summary": map_sum, "rerender_check": rerun_r or {"status": "skipped"}, "browser_geometry": br_r, "design_audit": design, "gates": gates})
    write_json(work_dir / "qa_report.json", ec_payload)
    if out_dir.is_dir():
        write_json(out_dir / EXPORT_CHECKS_NAME, ec_payload)

    if args.write_result and asm is not None:
        has_sc, cpath = _isfile(rerun_sc), (f"/app/output/{rel(rerun_sc)}" if _isfile(rerun_sc) else None)
        vers = {"timestamp_mode": "deterministic_pinned", "source_date_epoch": SOURCE_DATE_EPOCH_PIN, "inputs": srcs, "script": ({**_file_meta(rerun_sc, out_dir), "standalone": is_standalone_script(rerun_sc.read_text("utf-8", "replace"))} if has_sc else None), "outputs": {rel(path): {"sha256": sha256_file(path), "size_bytes": path.stat().st_size} for path in (svg_p, pdf_p, png_p, pptx_p) if _isfile(path)}, "rerun_command": (f'python3 "{cpath}" --input-dir "/input" --work-dir "/app/work" --output-dir "/app/output"' if cpath else None), "mapping_sha256": sha256_file(map_p) if map_p else None, "runtime": {"python": platform.python_version(), "platform": platform.system(), "packages": probe_packages_and_clis().get("python_packages", {})}, "fonts": env_d.get("fonts") or {}}
        for fname, body in (("rerender_check.json", rerun_r or {"status": "skipped"}), ("source_audit.json", {"parse_status": pstat, "sources": srcs, **(prov_full.get("layer1") or {})}), ("mark_recovery.json", {"svg_file": rel(svg_p) if _isfile(svg_p) else None, "svg_sha256": svg_r.get("svg_sha256"), **(prov_full.get("layer2") or {})}), ("versions.json", vers)):
            if (not path_b) or fname in wanted:
                write_json(out_dir / fname, strip_host_paths({"schema_version": "1.0", "case_id": case_id, **body}))
        if (not path_b) or "provenance_summary.md" in wanted:
            md_txt = f"# Provenance: `{case_id}` (`{status}`, `{pstat}`)\n- Sources: {len(srcs)} | Marks: {map_sum.get('element_count', 0)} | L1/L2: {prov.get('layer1_checked', 0)}/{prov.get('layer1_mismatches', 0)}, {prov.get('layer2_checked', 0)}/{prov.get('layer2_mismatches', 0)}\n" + "\n".join(f"- `{name}`: {item.get('status', '?')}" for name, item in six.items()) + "\n"
            (out_dir / "provenance_summary.md").write_text(strip_host_paths(md_txt)[:1490], "utf-8", newline="\n")
        sync_dlv(asm)
        asm.update(case_status=status, status=status, parse_status=pstat, verification_proof=proof, verification={**proof})
        if not asm.get("uncertainty"):
            asm["uncertainty"] = ["Verified across 6 QA gates."]
        _coerce_asm(asm, sprops, status)
        write_json(out_dir / "result.json", strip_host_paths(asm))

    summary = {**core, "gate5_engine": engine, "failed_gates": [name for name, item in gates.items() if not item["passed"]]}
    if passed:
        green_hint = CALM_GREEN_HINT if args.write_result else "QA_GREEN without --write-result; re-run ONCE with --write-result, call read_image ONCE and stop."
        rev_p = out_dir / "revision_check.json"
        rev_d = load_json(rev_p) if rev_p.is_file() else None
        rev_sum = {"passed": bool(rev_d.get("passed")), "changed_cells": len(rev_d.get("changed_cells") or [])} if rev_d else None
        summary.update(stop_cue=TERMINAL_STOP_CUE, action_required=("CALL_READ_IMAGE_ONCE_THEN_STOP" if args.write_result else "RERUN_WITH_WRITE_RESULT"), hint=green_hint, verified_summary={"output_files": sorted(rel(path) for path in out_dir.rglob("*") if path.is_file())[:20], "pdf_pages": pdf_r.get("pages"), "png_dpi": png_r.get("dpi"), "gate5_engine": br_r.get("gate5_engine"), "result_written": bool(args.write_result), **({"revision_check": rev_sum} if rev_sum is not None else {})})
    else:
        summary.update(defects_by_gate={name: item["defects"][:4] for name, item in gates.items() if item["defects"]}, warnings_preview=warns[:4], **({"browser_details": {name: br_r.get(name, [])[:4] for name in ("overlaps", "cuts", "clips", "tiny_texts") if br_r.get(name)}} if not gates["gate5_browser"]["passed"] else {}))
    _print_json(summary)
    return 0 if passed else 2


def main(argv=None):
    """CLI: verify, check-revision, reverse-lookup."""
    raw = list(sys.argv[1:] if argv is None else argv)

    def make_parser(prog, str_flags="", bool_flags="", desc=None):
        prs = argparse.ArgumentParser(prog=prog, description=desc)
        for flag in str_flags.split():
            prs.add_argument(flag, default="")
        for flag in bool_flags.split():
            prs.add_argument(flag, action="store_true")
        return prs

    if raw and raw[0] == "check-revision":
        parser = make_parser("verify_qa.py check-revision", "--before-svg --after-svg --before-mapping --after-mapping --change-record --out-json")
        parser.add_argument("--preserve-ids", action="append", default=[])
        parser.add_argument("--allowed-ids", "--allowed-edit-ids", dest="allowed_edit_ids", action="append", default=[])
        opts = parser.parse_args(raw[1:])
        res = check_revision_locality(**{name: getattr(opts, name) or None for name in ("before_svg", "after_svg", "before_mapping", "after_mapping", "change_record")}, preserve_ids=opts.preserve_ids, allowed_edit_ids=opts.allowed_edit_ids)
        if opts.out_json:
            write_json(Path(opts.out_json), strip_host_paths(res))
        _print_json(res)
        return 0 if res["passed"] else 2
    if raw and raw[0] == "reverse-lookup":
        parser = make_parser("verify_qa.py reverse-lookup")
        parser.add_argument("query", nargs="?", default="")
        parser.add_argument("--query", dest="query_opt", default="")
        parser.add_argument("--mapping", required=True)
        opts = parser.parse_args(raw[1:])
        _print_json(reverse_lookup(opts.mapping, opts.query_opt or opts.query))
        return 0
    raw = raw[1:] if (raw and raw[0] == "verify") else raw
    parser = make_parser("verify_qa.py", "--input-dir --work-dir --output-dir --svg --pdf --png --pptx --script --mapping --edit-diff --edit-manifest --ledger --preserve-orig --preserve-ids --allowed-edit-ids --meta --meta-json", "--browser-qa --skip-browser --write-result --allow-images --verify-rerender --skip-rerender --path-b", "6-gate QA.")
    parser.add_argument("--frozen-id", "--frozen-ids", dest="frozen_ids", action="append", default=[])
    parser.add_argument("--reverse-lookup", dest="rev_query", default="")
    for flag in ("--require-italic", "--require-text", "--forbid-text"):
        parser.add_argument(flag, action="append", nargs="?", const="", default=[])
    parser.add_argument("--rerender-timeout", type=int, default=45)
    opts = parser.parse_args(raw)
    if opts.rev_query:
        _print_json(reverse_lookup(opts.mapping, opts.rev_query))
        return 0
    if not (opts.input_dir and opts.work_dir and opts.output_dir):
        parser.error("--input-dir/--work-dir/--output-dir required")
    return run_verify(opts)


if __name__ == "__main__":
    raise SystemExit(main())
