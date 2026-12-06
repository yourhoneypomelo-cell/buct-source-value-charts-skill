"""Consolidated 6-gate QA verifier and provenance auditor (v3.2)."""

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
import zipfile
from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext
from itertools import groupby
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

TERMINAL_STOP_CUE = "QA_GREEN_INSPECT_ONCE_AND_STOP"
CALM_GREEN_HINT = (
    "QA_GREEN (0 Tier-A blockers). Call read_image ONCE on the rendered PNG; "
    "if visually clean, stop and present your concise summary."
)
SOURCE_DATE_EPOCH_PIN = 946684800
EXPORT_CHECKS_NAME = "export_checks.json"
SKILL_SCRIPT_MODULES = frozenset((
    "ingest chart_tool svg_edit verify_qa probe_env extract_source chart_kit "
    "chart_primitives chart_builder svg_edit_guard provenance_reconciler verify_figure"
).split())
FORBIDDEN_IMPORTS = frozenset({"cairo" + "svg"})
AUDIT_PROSE_KEYS = frozenset((
    "uncertainty missing_information excluded_items excluded_rows notes note "
    "change_log disclosures audit_notes warnings reason rationale comment"
).split())
MANAGED_RECEIPTS = frozenset((
    "result.json export_checks.json rerender_check.json source_audit.json "
    "mark_recovery.json versions.json provenance_summary.md"
).split())
MISSING_TOKENS = frozenset((
    "na n/a n.a. nr n/r n.r. nd n/d n.d. nan null none nil blq bdl lloq lod loq "
    "<lloq <lod <loq <blq - -- \u2014 \u2013 \u2212 inf -inf missing"
).split()) | {"", "not reported", "not detected", "not available", "not applicable"}
HOST_PATH_RE = re.compile(
    r"(?:file:///\S+|(?<!\w)[A-Za-z]:[\\/][\w.\-\u4e00-\u9fff]+"
    r"|(?<!\w)/(?:home|Users|root|tmp|var/folders)/[\w.\-]+)",
    re.I,
)
CONTAINER_OK = ("/input", "/app/work", "/app/output", "/skills", "/usr", "/etc")
RAW_TEX_RE = re.compile(r"\\math(?:default|regular|rm|it|bf)\{|\$[^$\n]*\\[A-Za-z]+[^$\n]*\$")
ASCII_MINUS_RE = re.compile(r"(?:^|[\s(=,;:\[\u00b1])-\d+(?:\.\d+)?")
THOUSANDS_RE = re.compile(r"(?<!\d,)(?<![.\d])[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?(?=$|[^0-9])")
NUMBER_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)")
PDF_META_RE = re.compile(rb"/(?:CreationDate|ModDate)\s*\([^)]*\)|/ID\s*\[[^\]]*\]")
SKIP_TAGS = frozenset("defs symbol clippath mask pattern".split())
DEFS_DUP = frozenset("clippath mask pattern lineargradient radialgradient filter".split())
SHAPE_TAGS = frozenset("rect path line polyline polygon circle ellipse".split())
GENERIC_FONTS = frozenset("sans-serif serif monospace cursive fantasy system-ui".split())
SCI_CHARS = frozenset("\u00b1\u00d7\u00f7\u00b0\u2030\u00b5\u00b2\u00b3\u00b9\u2013\u2014")
UNIT_PT = {"pt": 1, "px": 0.75, "pc": 12, "mm": 72 / 25.4, "cm": 72 / 2.54, "in": 72, "": 1}
SUPER_TRANS = str.maketrans(
    "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207a\u207b",
    "0123456789+-",
)
RUN_KW = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace"}
_CMAPS, _FONTS, _FCLIST = {}, {}, None

# Lazy public imports from sibling ingest.py and svg_edit.py.
try:
    from ingest import (
        docker_chromium_args,
        probe_packages_and_clis,
        resolve_contract_aliases,
    )
except Exception:
    def docker_chromium_args():
        """Return safe headless Chromium flags."""
        return ["--no-sandbox",
            "--disable-dev-shm-usage"] if sys.platform.startswith("linux") else []

    def probe_packages_and_clis():
        """Probe available scientific Python packages."""
        pkgs = "matplotlib numpy PIL lxml fitz pypdf openpyxl pptx fontTools".split()
        return {"python_packages": {name: bool(importlib.util.find_spec(name)) for name in pkgs}}

    def resolve_contract_aliases(case_data):
        """Fallback contract parser when sibling ingest.py is absent."""
        data = case_data if isinstance(case_data, dict) else {}
        block = data.get("output_contract") or {}
        reqs = [str(it.get("file") if isinstance(it, dict) else it).strip().lstrip("./")
            for it in (block.get("required_files") or data.get("required_files") or []) if it]
        opts = [str(it.get("file") if isinstance(it, dict) else it).strip().lstrip("./")
            for it in (block.get("optional_files") or data.get("optional_files") or []) if it]
        if "result.json" not in reqs:
            reqs.append("result.json")
        return {"required_files": list(dict.fromkeys(reqs)), "optional_files": opts,
            "constraints": dict(data.get("constraints") or {})}

try:
    from svg_edit import (
        apply_ctm,
        canonical_element_hash,
        compute_ancestor_ctm,
        parse_path_vertices,
        parse_transform,
        verify_preservation,
    )
except Exception:
    import xml.etree.ElementTree as _fallback_et

    def parse_transform(text):
        """Parse translate SVG transform fallback."""
        hit = re.search(r"translate\s*\(([^)]*)\)", text or "", re.I)
        nums = [float(item) for item in NUMBER_RE.findall(hit.group(1))] if hit else []
        return (1, 0, 0, 1, nums[0] if nums else 0, nums[1] if len(nums) > 1 else 0)

    def apply_ctm(mat, xpos, ypos):
        """Transform point by 6-tuple affine matrix."""
        return mat[0] * xpos + mat[2] * ypos + mat[4], mat[1] * xpos + mat[3] * ypos + mat[5]

    def compute_ancestor_ctm(node, root=None, *, include_self=False):
        """Sum ancestor translate shifts when svg_edit is absent."""
        chain = _ancestors(node, root)
        steps = [parse_transform(el.get("transform")) for el in (chain if include_self
            else chain[:-1])]
        return (1, 0, 0, 1, sum(step[4] for step in steps), sum(step[5] for step in steps))

    def parse_path_vertices(data):
        """Extract numeric (x, y) pairs from SVG path data."""
        nums = [float(item) for item in NUMBER_RE.findall(data or "")]
        return [(nums[pos], nums[pos + 1]) for pos in range(0, len(nums) - 1, 2)]

    def canonical_element_hash(node, *, root=None, **_kw):
        """Hash serialized XML bytes plus ancestor shift signature."""
        sig = str(compute_ancestor_ctm(node, root)).encode()
        return hashlib.sha256(sig + _fallback_et.tostring(node)).hexdigest()

    def verify_preservation(before_svg, after_svg, *, preserve_ids=None, allowed_edit_ids=None):
        """Compare preserved SVG element hashes when svg_edit is absent."""
        b_root, a_root = load_svg_root(before_svg)[0], load_svg_root(after_svg)[0]
        b_map = {el.get("id"): canonical_element_hash(el, root=b_root)
            for el in b_root.iter() if el.get("id")}
        a_map = {el.get("id"): canonical_element_hash(el, root=a_root)
            for el in a_root.iter() if el.get("id")}
        kept = [{"id": name, "preserved": name in b_map and b_map[name] == a_map.get(name)}
            for name in (preserve_ids or [])]
        viols = [f"Preserved id {item['id']!r} altered" for item in kept if not item["preserved"]]
        return {"source_preserving_verified": not viols, "violations": viols,
            "preserved_regions": kept,
            "unchanged_element_count": sum(b_map[k] == a_map.get(k) for k in b_map)}


# Shared I/O, formatting, and SVG tree helpers.
def _report(**fields):
    return {**fields, "defects": [], "warnings": []}


def _isfile(path):
    return bool(path and Path(path).is_file())


def _run_cli(command, timeout=10):
    if not shutil.which(command[0]):
        return None
    proc = subprocess.run(command, timeout=timeout, **RUN_KW)
    return proc.stdout if proc.returncode == 0 else None


def sha256_file(path):
    """Return SHA-256 hex digest of a file."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _file_meta(path, base):
    return {"file": _relpath(path, base), "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path)}


def write_json(path, payload):
    """Atomically write UTF-8 LF JSON via sibling temp file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.parent / f".{target.name}.{os.getpid()}.tmp"
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8", newline="\n")
    os.replace(temp, target)


def load_json(path, default=None, encoding="utf-8"):
    """Load JSON safely, returning default when missing or invalid."""
    try:
        if _isfile(path):
            return json.loads(Path(path).read_text(encoding=encoding))
    except Exception:
        pass
    return {} if default is None else default


def strip_host_paths(value):
    """Replace leaked host filesystem paths recursively with basenames."""
    if isinstance(value, str):
        pat = rf"(?:{HOST_PATH_RE.pattern})[^\s'\",}}\]]*"
        return re.sub(pat, lambda hit: Path(hit.group(0).replace("\\", "/")).name, value, 0, re.I)
    if isinstance(value, list):
        return [strip_host_paths(item) for item in value]
    if isinstance(value, dict):
        return {name: strip_host_paths(entry) for name, entry in value.items()}
    return value


def strip_audit_prose(value):
    """Omit narrative audit keys so --forbid-text scans data rows only."""
    if isinstance(value, dict):
        return {name: strip_audit_prose(entry) for name, entry in value.items()
            if str(name).lower() not in AUDIT_PROSE_KEYS}
    return [strip_audit_prose(item) for item in value] if isinstance(value, list) else value


def parse_style_dict(text):
    """Parse inline CSS style text into a lowercase property dict."""
    pairs = (part.split(":", 1) for part in (text or "").split(";") if ":" in part)
    return {name.strip().lower(): val.strip() for name, val in pairs if name.strip()
        and val.strip()}


def _split_csv(source, keep_thousands=False):
    tokens = []
    for entry in ([source] if isinstance(source, str) else list(source or [])):
        text = str(entry or "")
        if keep_thousands:
            text = THOUSANDS_RE.sub(lambda hit: hit.group(0).replace(",", "\x00"), text)
        for chunk in text.split(","):
            token = chunk.replace("\x00", ",").strip()
            if token and token not in tokens:
                tokens.append(token)
    return tokens


def has_forbidden_token(token, haystack):
    """Check forbidden token with numeric and short-word boundaries."""
    if not token:
        return False
    esc = re.escape(token)
    if token.isascii() and token.isdigit():
        return bool(re.search(rf"(?<![\w.])(?<!\d\.){esc}(?!\w)(?!\.\d)", haystack))
    if len(token) <= 4 and re.fullmatch(r"[A-Za-z0-9]+", token):
        return bool(re.search(rf"(?<!\w){esc}(?!\w)", haystack))
    return token in haystack


def load_svg_root(svg_path, *, recover=False):
    """Parse SVG XML via lxml.etree or stdlib ElementTree fallback."""
    data = Path(svg_path).read_bytes()
    if importlib.util.find_spec("lxml"):
        from lxml import etree
        return etree.fromstring(data, etree.XMLParser(recover=recover, huge_tree=True)), None
    import xml.etree.ElementTree as std_et
    root = std_et.fromstring(data)
    return root, {id(child): parent for parent in root.iter() for child in parent}


def _tag(node):
    name = getattr(node, "tag", None)
    return name.rsplit("}", 1)[-1] if isinstance(name, str) else ""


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


def _prop(node, prop, parents):
    for item in reversed(_ancestors(node, None, parents)):
        if isinstance(getattr(item, "tag", None), str):
            found = (parse_style_dict(item.get("style")).get(prop) or item.get(prop) or "").strip()
            if found and found.lower() != "inherit":
                return found
    return ""


def _num_pt(source, *, unit=False):
    if source is None or isinstance(source, bool):
        return None
    text = str(source).strip().replace("\u2212", "-")
    if unit:
        hit = re.match(r"(?i)^([+-]?(?:\d+\.?\d*|\.\d+))\s*(pt|px|mm|cm|in|pc|)$", text)
        return float(hit.group(1)) * UNIT_PT[hit.group(2).lower()] if hit else None
    hit = re.match(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)", text)
    return float(hit.group(1)) if hit and math.isfinite(float(hit.group(1))) else None


def _svg_dims_mm(svg_path):
    root = load_svg_root(svg_path, recover=True)[0]
    w_pt, h_pt = _num_pt(root.get("width"), unit=True), _num_pt(root.get("height"), unit=True)
    if not (w_pt and h_pt and w_pt > 0 and h_pt > 0):
        vbox = [float(item) for item in NUMBER_RE.findall(root.get("viewBox") or "")]
        w_pt, h_pt = (vbox[2],
            vbox[3]) if len(vbox) == 4 and vbox[2] > 0 and vbox[3] > 0 else (510.2, 340.2)
    return round(w_pt * 25.4 / 72, 3), round(h_pt * 25.4 / 72, 3)


def _parse_rgb(text):
    clean = re.sub(r"\s+", "", (text or "").strip().lower())
    named = {"black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0), "blue": (0, 0, 255)}
    if clean in named:
        return named[clean]
    if clean.startswith("#") and re.fullmatch(r"[0-9a-f]{3,8}", clean[1:]):
        hex_s = clean[1:]
        if len(hex_s) in (3, 4):
            return tuple(int(hex_s[pos] * 2, 16) for pos in range(3))
        if len(hex_s) in (6, 8):
            return tuple(int(hex_s[pos:pos + 2], 16) for pos in (0, 2, 4))
    hit = re.match(r"^rgba?\((\d+),(\d+),(\d+)", clean)
    return tuple(int(hit.group(pos)) for pos in (1, 2, 3)) if hit else None


def _relpath(path, base):
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name


def _mapping_marks(mapping):
    items = mapping if isinstance(mapping, list) else (
        (mapping.get("marks") or mapping.get("elements") or []) if isinstance(mapping,
            dict) else [])
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


# Gate 1: Contract completeness, Path B detection & prose-safe forbid checks.
def detect_path_b(
    *, output_dir, work_dir, edit_diff_arg="", preserve_orig_arg="",
    preserve_ids=None, allowed_edit_ids=None, mapping_path=None,
):
    """Detect Path B preserve-edit mode and resolve edit_diff.json."""
    diff = Path(edit_diff_arg) if edit_diff_arg else None
    if diff is not None and not (diff.is_absolute() or diff.exists()):
        diff = output_dir / diff
    if diff is None:
        diff = next((base / "edit_diff.json" for base in (output_dir, work_dir)
            if (base / "edit_diff.json").is_file()), None)
    if edit_diff_arg or preserve_orig_arg or preserve_ids or allowed_edit_ids:
        return True, diff
    has_gen = bool(list(output_dir.glob("build_*.py")) and _isfile(mapping_path))
    return bool(_isfile(diff) and not has_gen), diff


def audit_contract_files(out_dir, required, forbid_tokens, *, write_result=False,
    parse_status="ok"):
    """Gate 1: Verify required outputs and scan data rows only."""
    report = _report(missing_files=[])
    errs = report["defects"]
    if parse_status == "partial_parse_error":
        report["warnings"].append("Auxiliary input partial_parse_error.")
    for name in required:
        if write_result and name in MANAGED_RECEIPTS:
            continue
        fpath = out_dir / name
        if not fpath.is_file() or fpath.stat().st_size == 0:
            report["missing_files"].append(name)
            continue
        lower = name.lower()
        if lower.endswith(".json"):
            try:
                parsed = json.loads(fpath.read_text("utf-8"))
            except Exception as exc:
                errs.append(f"Invalid JSON {name}: {exc}")
                continue
            if re.search(r"(?:^|[_/\\-])table", name, re.I):
                bad_keys = []
                def _scan_table_keys(obj):
                    if isinstance(obj, dict):
                        for k_name, v_item in obj.items():
                            if re.match(r"^(?:excluded|distractor|rejected|pilot)", str(k_name), re.I):
                                bad_keys.append(str(k_name))
                            _scan_table_keys(v_item)
                    elif isinstance(obj, list):
                        for elem in obj:
                            _scan_table_keys(elem)
                _scan_table_keys(parsed)
                if bad_keys:
                    errs.append(
                        f"{name} contains excluded/distractor key(s) {sorted(set(bad_keys))} "
                        "(keep excluded cohorts strictly OUT of extracted table JSONs)"
                    )
                if forbid_tokens:
                    blob = json.dumps(parsed, ensure_ascii=False)
                    errs.extend(f"{name} forbidden {tok!r}"
                        for tok in forbid_tokens if has_forbidden_token(tok, blob))
        elif forbid_tokens and lower.endswith((".csv", ".tsv")):
            blob = fpath.read_text("utf-8", errors="replace")
            errs.extend(f"{name} forbidden {tok!r}"
                for tok in forbid_tokens if has_forbidden_token(tok, blob))
    if report["missing_files"]:
        errs.append(f"Missing files: {report['missing_files']}")
    return report


# Gate 2: SVG DOM, typography, TTFont cmap union & duplicate legend swatch.
def _resolve_font(family):
    global _FCLIST
    key = family.strip().lower()
    if key in _FONTS:
        return _FONTS[key]
    found = ""
    try:
        from matplotlib import font_manager
        hits = [item.fname for item in font_manager.fontManager.ttflist if item.name.lower() == key]
        cand = hits[0] if hits else font_manager.findfont(
            font_manager.FontProperties(family=family), fallback_to_default=False)
        found = cand if _isfile(cand) else ""
    except Exception:
        pass
    if not found:
        if _FCLIST is None:
            _FCLIST = {}
            for line in (_run_cli(["fc-list", ":", "family", "file"], 8) or "").splitlines():
                if ":" in line:
                    ffile, fams = line.split(":", 1)
                    for fname in fams.split(","):
                        _FCLIST.setdefault(fname.strip().lower(), ffile.strip())
        found = _FCLIST.get(key, "")
    _FONTS[key] = found
    return found


def audit_svg_glyphs(svg_path, *, frozen_ids=None, _parsed=None):
    """Audit TTFont cmap union across CSS font stack (exempts frozen_ids)."""
    root, parents = _parsed or load_svg_root(Path(svg_path), recover=True)
    frozen, css_font = set(_split_csv(frozen_ids)), ""
    for node in root.iter():
        if _tag(node).lower() == "style":
            for hit in re.finditer(r"text\s*\{([^}]+)\}", "".join(node.itertext()), re.I):
                css_font = parse_style_dict(hit.group(1)).get("font-family") or css_font
    report, seen = _report(checked_chars=0, missing_glyphs=[]), set()

    def scan(node, text, elem_id):
        specials = [(ch, ord(ch)) for ch in text if 0x2070 <= ord(ch) <= 0x209F
            or 0x0370 <= ord(ch) <= 0x03FF or 0x2200 <= ord(ch) <= 0x22FF
            or 0x4E00 <= ord(ch) <= 0x9FFF or ch in SCI_CHARS]
        if not specials:
            return
        spec = _prop(node, "font-family", parents) or css_font
        fams = list(dict.fromkeys(part.strip(" '\"") for part in spec.split(",")
            if part.strip(" '\"") and part.strip(" '\"").lower() not in GENERIC_FONTS))
        union = set()
        for ffile in (_resolve_font(fam) for fam in fams):
            if ffile and ffile not in _CMAPS:
                codes = set()
                try:
                    from fontTools.ttLib import TTCollection, TTFont
                    cls = TTCollection if ffile[-4:].lower() in (".ttc", ".otc") else TTFont
                    with cls(ffile, lazy=True) as fobj:
                        for face in getattr(fobj, "fonts", (fobj,)):
                            codes.update(face.getBestCmap() or {})
                except Exception:
                    pass
                _CMAPS[ffile] = frozenset(codes)
            if ffile:
                union.update(_CMAPS[ffile])
        if not union:
            return
        is_fz = bool(frozen and any(el.get("id") in frozen for el in _ancestors(node, None,
            parents)))
        label = ", ".join(fams)
        for char, code in specials:
            report["checked_chars"] += 1
            if code not in union and (code, label, is_fz) not in seen:
                seen.add((code, label, is_fz))
                rec = {"char": char, "codepoint": f"U+{code:04X}", "font": label, "id": elem_id}
                if is_fz:
                    rec["preserved"] = True
                report["missing_glyphs"].append(rec)
                (report["warnings"] if is_fz else report["defects"]).append(
                    f"Font ({label}) missing {char!r} U+{code:04X}")

    for node in root.iter():
        if _tag(node) == "text" and not _in_defs(node, parents):
            base_id = node.get("id") or ""
            for child in node.iter():
                if (child is node or _tag(child) == "tspan") and child.text:
                    scan(child, child.text, child.get("id") or base_id)
                if child is not node and child.tail:
                    scan(node, child.tail, base_id)
    return report


def audit_svg_dom(
    svg_path, *, require_text=None, forbid_text=None, require_italic=None,
    frozen_ids=None, mapping=None,
):
    """Gate 2: Validate SVG XML, viewBox, text, IDs, legends & glyphs."""
    report = _report(valid_xml=False, viewBox=None, aspect_ratio=None, svg_sha256=None,
        text_count=0, total_text_chars=0, svg_cjk_chars=[], duplicate_ids=[], missing_glyphs=[])
    errs = report["defects"]
    if not _isfile(svg_path) or svg_path.stat().st_size < 40:
        return {**report, "defects": [f"SVG missing/empty: {svg_path.name}"]}
    report["svg_sha256"] = sha256_file(svg_path)
    if "\ufffd" in svg_path.read_text("utf-8", errors="replace"):
        errs.append("SVG contains U+FFFD")
    try:
        root, parents = load_svg_root(svg_path, recover=False)
        report["valid_xml"] = True
    except Exception as exc:
        return {**report, "defects": [*errs, f"SVG XML error: {exc}"]}
    report["viewBox"] = root.get("viewBox")
    vbox = [float(item) for item in NUMBER_RE.findall(report["viewBox"] or "")]
    if len(vbox) == 4 and vbox[2] > 0 and vbox[3] > 0:
        report["aspect_ratio"] = round(vbox[2] / vbox[3], 5)
    else:
        errs.append("SVG missing or zero viewBox")

    def iter_runs(node):
        style = _prop(node, "font-style", parents).lower()
        ital = style in ("italic", "oblique") or "italic" in _prop(node, "font", parents).lower()
        if node.text:
            yield node.text, ital
        for child in node:
            if isinstance(getattr(child, "tag", None), str):
                yield from iter_runs(child)
            if child.tail:
                yield child.tail, ital

    by_id, texts, runs, cjk_set = {}, [], [], set()
    for node in root.iter():
        elem_id = (node.get("id") or "").strip()
        if elem_id:
            by_id.setdefault(elem_id, []).append(node)
        if _tag(node) == "text" and not _in_defs(node, parents):
            body = "".join(node.itertext()).strip()
            if body:
                texts.append(body)
                cjk_set.update(char for char in body if "\u4e00" <= char <= "\u9fff")
                for flag, group in groupby(iter_runs(node), key=lambda pair: pair[1]):
                    runs.append(("".join(pair[0] for pair in group), flag))
    for elem_id, nodes in sorted(by_id.items()):
        if len(nodes) > 1:
            if all(_tag(item).lower() in DEFS_DUP or _in_defs(item, parents) for item in nodes):
                report["warnings"].append(f"Duplicate clipPath @id {elem_id!r}")
            else:
                report["duplicate_ids"].append(elem_id)
                errs.append(f"Duplicate SVG @id {elem_id!r} ({len(nodes)}x)")
    if isinstance(mapping, dict) and isinstance(mapping.get("legend_entries"), list):
        panels = {}
        for entry in mapping["legend_entries"]:
            if isinstance(entry, dict):
                label = str(entry.get("label") or entry.get("name") or "").strip()
                raw_c = entry.get("color") or entry.get("hex") or entry.get("fill") or ""
                color = _parse_rgb(str(raw_c))
                if label and color:
                    hcode = f"#{color[0]:02x}{color[1]:02x}{color[2]:02x}"
                    panel = str(entry.get("panel") or entry.get("panel_id") or "default")
                    panels.setdefault(panel, {}).setdefault(hcode, set()).add(label)
        for panel, swatches in panels.items():
            errs.extend(f"Legend {panel!r} dup color {hcode}: {sorted(labels)}"
                for hcode, labels in swatches.items() if len(labels) >= 2)
    report.update(text_count=len(texts), total_text_chars=sum(len(item) for item in texts),
        svg_cjk_chars=sorted(cjk_set)[:120])
    joined = "\n".join(texts)
    if not texts:
        errs.append("SVG has 0 editable <text> elements")
    if any(RAW_TEX_RE.search(item) for item in texts):
        errs.append("SVG raw TeX markup")
    errs.extend(f"Missing text: {tok!r}" for tok in (require_text or []) if tok
        and tok not in joined)
    errs.extend(f"Forbidden text: {tok!r}"
        for tok in (forbid_text or []) if tok and has_forbidden_token(tok, joined))
    errs.extend(f"Lacks italic: {tok!r}"
        for tok in (require_italic or []) if tok and not any(tok in seg and flg for seg,
            flg in runs))
    glyphs = audit_svg_glyphs(svg_path, frozen_ids=frozen_ids, _parsed=(root, parents))
    report["missing_glyphs"] = glyphs["missing_glyphs"]
    errs.extend(glyphs["defects"])
    report["warnings"].extend(glyphs["warnings"])
    return report


# Gate 3: 4-tier PDF compliance (fitz -> Poppler -> pypdf -> pdfplumber).
def audit_pdf(pdf_path, width_bounds_mm=None, svg_cjk=None, *, svg_aspect=None, min_chars=10):
    """Gate 3: 4-tier PDF audit with Linux CFF-CJK embedded font check."""
    report = _report(valid=False, backend="unavailable", pages=0, width_mm=None, height_mm=None,
        aspect_ratio=None, fonts_count=0, extractable_chars=0, cjk_retention_ratio=None)
    if not _isfile(pdf_path) or pdf_path.stat().st_size < 100:
        return {**report, "defects": ["PDF missing/empty"]}
    if not pdf_path.read_bytes()[:5].startswith(b"%PDF-"):
        return {**report, "defects": ["Invalid %PDF- header"]}
    pdf_str, body = str(pdf_path), ""

    def save(backend, pages, w_pt, h_pt, fonts, text, rot=0):
        nonlocal body
        if int(rot or 0) % 360 in (90, 270):
            w_pt, h_pt = h_pt, w_pt
        body = (text or "").strip()
        w_mm, h_mm = round(float(w_pt) * 25.4 / 72, 2), round(float(h_pt) * 25.4 / 72, 2)
        report.update(backend=backend, pages=pages, width_mm=w_mm, height_mm=h_mm, valid=True,
            aspect_ratio=round(w_mm / h_mm, 5) if h_mm > 0 else None,
            fonts_count=fonts, extractable_chars=len(body))

    pf_out = _run_cli(["pdffonts", pdf_str])
    pf_rows = [ln for ln in pf_out.splitlines()[2:] if ln.strip()] if pf_out is not None else None
    emb_re = r"\s+yes\s+(?:yes|no)\s+(?:yes|no)\s+\d+\s+\d+\s*$"
    emb_cli = sum(bool(re.search(emb_re, ln)) for ln in pf_rows) if pf_rows is not None else None
    tot_cli = len(pf_rows) if pf_rows is not None else None
    for backend in ("fitz", "poppler", "pypdf", "pdfplumber"):
        try:
            if backend == "fitz":
                import fitz
                with fitz.open(pdf_str) as doc:
                    page, rows = doc[0], doc[0].get_fonts(full=True)
                    emb = len({it[0] for it in rows if len(it) > 1
                        and str(it[1]).lower() not in ("", "n/a")})
                    save(backend, len(doc), page.rect.width, page.rect.height,
                        emb_cli or tot_cli or emb or len(rows), page.get_text("text"))
            elif backend == "poppler":
                info = _run_cli(["pdfinfo", pdf_str]) or ""
                pmatch = re.search(r"^Pages:\s*(\d+)", info, re.M)
                if not pmatch or int(pmatch.group(1)) < 1:
                    continue
                smatch = re.search(r"^Page size:\s*([\d.]+)\s*x\s*([\d.]+)\s*pts", info, re.M)
                rmatch = re.search(r"^Page rot:\s*(\d+)", info, re.M)
                text = _run_cli(["pdftotext", "-enc", "UTF-8", pdf_str, "-"]) or ""
                save(backend, int(pmatch.group(1)),
                    float(smatch.group(1)) if smatch else 0.0,
                    float(smatch.group(2)) if smatch else 0.0,
                    emb_cli or tot_cli or int(bool(text.strip())),
                    text, int(rmatch.group(1)) if rmatch else 0)
                report["pdftoppm_available"] = bool(shutil.which("pdftoppm"))
            elif backend == "pypdf":
                import pypdf
                reader = pypdf.PdfReader(pdf_str)
                page = reader.pages[0]
                fonts = len((page.get("/Resources") or {}).get("/Font") or {})
                save(backend, len(reader.pages), page.mediabox.width, page.mediabox.height,
                    fonts, page.extract_text() or "", getattr(page, "rotation", 0))
            else:
                import pdfplumber
                with pdfplumber.open(pdf_str) as doc:
                    page = doc.pages[0]
                    fonts = len({it.get("fontname") for it in (page.chars or [])
                        if it.get("fontname")})
                    save(backend, len(doc.pages), page.width, page.height, fonts,
                        page.extract_text() or "")
            if report["valid"]:
                break
        except Exception:
            pass
    if not report["valid"]:
        report["warnings"].append("All 4 PDF backends unavailable")
        return report
    if emb_cli == 0 and tot_cli:
        report["warnings"].append("PDF uses unembedded base fonts")
    if svg_cjk:
        uniq = set(svg_cjk)
        ratio = sum(char in body for char in uniq) / max(len(uniq), 1)
        if ratio < 0.5:
            alt = _run_cli(["pdftotext", "-enc", "UTF-8", pdf_str, "-"]) or ""
            ratio = max(ratio, sum(char in alt for char in uniq) / max(len(uniq), 1))
        report["cjk_retention_ratio"] = round(ratio, 3)
    report["defects"].extend(msg for fail, msg in (
        (report["pages"] < 1, "PDF has 0 pages"),
        (report["fonts_count"] < 1 or report["extractable_chars"] < max(1, min(min_chars, 10)),
            "PDF lacks extractable vector text/fonts"),
        (report["cjk_retention_ratio"] is not None and report["cjk_retention_ratio"] < 0.5,
            f"PDF CJK retention {report['cjk_retention_ratio'] or 0:.0%} < 50%"),
        (bool(svg_aspect and report["aspect_ratio"]
            and abs(report["aspect_ratio"] - svg_aspect) / svg_aspect > 0.08),
            "PDF aspect diff > 8%"),
        (bool(width_bounds_mm and report["width_mm"] is not None
            and not (width_bounds_mm[0] <= report["width_mm"] <= width_bounds_mm[1])),
            f"PDF width {report['width_mm']}mm outside bounds"),
    ) if fail)
    return report


# Gate 4: PNG (DPI >= 295, white composite, margin band) & PPTX compliance.
def audit_png(png_path, min_dpi=300, svg_w_mm=None):
    """Gate 4 (PNG): Enforce DPI >= 295, width parity, non-blank & margin band."""
    report = _report(valid=False, px_width=0, px_height=0, dpi=None, aspect_ratio=None,
        blank_band_pct=0.0)
    if not _isfile(png_path) or png_path.stat().st_size < 100:
        return {**report, "defects": ["PNG missing/empty"]}
    try:
        from PIL import Image
        with Image.open(png_path) as image:
            image.load()
            width, height, mode = image.size[0], image.size[1], image.mode
            dinfo = image.info.get("dpi")
            dpi = round(float(dinfo[0]), 1) if isinstance(dinfo, tuple) and dinfo else None
            if mode in ("RGBA", "LA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                rgb_img = Image.alpha_composite(
                    Image.new("RGBA", rgba.size, (255, 255, 255, 255)), rgba).convert("RGB")
            else:
                rgb_img = image.convert("RGB")
            blank = 0.0
            try:
                import numpy
                grid = numpy.asarray(rgb_img, dtype=numpy.float32)
                std_val = float(grid.std())
                ink = numpy.flatnonzero(
                    (grid.mean(axis=2)[:, 2:max(3, width - 2)] < 245).mean(axis=1) >= 0.002)
                if len(ink) >= 1 and height > 8:
                    blank = round(100.0 * max(int(ink[0]), int(height - 1 - ink[-1])) / height, 2)
            except ImportError:
                from PIL import ImageStat
                std_val = sum(ImageStat.Stat(rgb_img).stddev) / 3.0
            min_px = max(120, int((svg_w_mm / 25.4) * min_dpi * 0.90)) if svg_w_mm else 120
            report.update(valid=True, mode=mode, px_width=width, px_height=height, dpi=dpi,
                aspect_ratio=round(width / height, 5) if height else None, blank_band_pct=blank)
            report["defects"].extend(msg for fail, msg in (
                (std_val <= 4.0, f"PNG blank (std={std_val:.2f})"),
                (dpi is None or dpi < min_dpi - 5, f"PNG DPI={dpi} < {min_dpi - 5}"),
                (width < min_px, f"PNG width {width}px < {min_px}px"),
            ) if fail)
            if blank > 28.0:
                report["warnings"].append(f"PNG blank band {blank:.1f}% > 28%")
    except Exception as exc:
        report["defects"].append(f"PNG error: {exc}")
    return report


def audit_pptx(pptx_path, ref_png_aspect=None):
    """Gate 4 (PPTX): Validate ZIP, presentation.xml, slide/media & 16:9 ratio."""
    if pptx_path is None:
        return _report(skipped=True)
    report = _report(valid=False, slides=0, media_images=0)
    if not _isfile(pptx_path) or not zipfile.is_zipfile(pptx_path):
        return {**report, "defects": ["PPTX missing/invalid ZIP"]}
    try:
        import xml.etree.ElementTree as std_et
        with zipfile.ZipFile(pptx_path, "r") as archive:
            names = set(archive.namelist())
            slides = [name for name in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
            media = [name for name in names if name.startswith("ppt/media/image")]
            report.update(slides=len(slides), media_images=len(media))
            if "ppt/presentation.xml" not in names or not slides or not media:
                return {**report, "defects": ["PPTX missing presentation.xml/slide/media"]}
            for node in std_et.fromstring(archive.read("ppt/presentation.xml")).iter():
                if _tag(node) == "sldSz":
                    slide_w, slide_h = _num_pt(node.get("cx")) or 0, _num_pt(node.get("cy")) or 0
                    if slide_w and slide_h and abs(slide_w / slide_h - 16 / 9) / (16 / 9) > 0.06:
                        report["warnings"].append("PPTX aspect != 16:9")
            if ref_png_aspect:
                from PIL import Image
                sizes = [Image.open(io.BytesIO(archive.read(item))).size for item in media]
                diffs = [abs(sz[0] / sz[1] - ref_png_aspect) / ref_png_aspect for sz in sizes
                    if sz[1]]
                if diffs and min(diffs) > 0.06:
                    report["defects"].append("PPTX image aspect diff > 6%")
            report["valid"] = not report["defects"]
    except Exception as exc:
        report["defects"].append(f"PPTX error: {exc}")
    return report


# Gate 5: Live Chromium 2D OBB/SAT geometry & paint-order line-cut check.
_GATE5_JS = r"""async()=>{
    await document.fonts.ready;
    const S=document.querySelector('svg');if(!S)return{error:'no_svg'};
    const A=Math.abs,H=Math.hypot,N=Math.min,X=Math.max,F=parseFloat,B=S.getBoundingClientRect();
    const G=(e,k)=>(e&&e.getAttribute(k))||'';
    const M=e=>{try{return e.getScreenCTM()}catch(_){return null}};
    const T=(m,x,y)=>[m.a*x+m.c*y+m.e-B.left,m.b*x+m.d*y+m.f-B.top],fz=new Set(__FZ__),dm=new Map();
    S.querySelectorAll('*').forEach((n,i)=>dm.set(n,i));
    const sat=(p,q)=>{const pr=pl=>{const d=[];for(let k=0;k<2;k++){
        const dx=pl[k+1][0]-pl[k][0],dy=pl[k+1][1]-pl[k][1],L=H(dx,dy);if(L<1e-6)return null;
        const j=a=>a.map(v=>(v[1]*dx-v[0]*dy)/L);
        const o=N(X(...j(p)),X(...j(q)))-X(N(...j(p)),N(...j(q)));
        if(o<=0)return null;d.push(o);}return d;};
        const u=pr(p),v=u&&pr(q);return v?(u[0]*u[1]<=v[0]*v[1]?u:v):null;};
    const items=[],obb=new Map(),tofu=[];
    for(const e of S.querySelectorAll('text')){
        const t=(e.textContent||'').trim(),c=getComputedStyle(e);
        if(!t||c.display==='none'||c.visibility==='hidden')continue;
        const b=e.getBoundingClientRect(),m=M(e),sc=m?(H(m.b,m.d)||1):1;let rot=false;
        try{const l=e.getCTM();rot=!!(l&&A(l.a)>1e-3&&A(l.b)>1e-3);}catch(_){}
        if(rot&&m)try{const r=e.getBBox();obb.set(items.length,[T(m,r.x,r.y),T(m,r.x+r.width,r.y),
            T(m,r.x+r.width,r.y+r.height),T(m,r.x,r.y+r.height)]);}catch(_){}
        if(t.includes('\ufffd'))tofu.push('\ufffd');
        const halo=((c.paintOrder||G(e,'paint-order')).includes('stroke')&&F(c.strokeWidth||0)>=1.5)||!!(e.parentElement&&e.parentElement.querySelector('g[id^="patch_"] path,rect'));
        items.push({pid:G(e.parentElement,'id'),fz:fz.has(G(e,'id')),rot,halo,dom:dm.get(e)||0,
            text:t,x:b.left-B.left,y:b.top-B.top,w:b.width,h:b.height,fs:F(c.fontSize||0)*sc});
    }
    const rv={},bx=(i,a)=>obb.get(i)||[[a.x,a.y],[a.x+a.w,a.y],[a.x+a.w,a.y+a.h],[a.x,a.y+a.h]];
    for(let i=0;i<items.length;i++)for(let j=i+1;j<items.length;j++)if(items[i].rot||items[j].rot){
        const o=sat(bx(i,items[i]),bx(j,items[j]));if(o)rv[i+','+j]=o;}
    const segs=[];
    for(const e of S.querySelectorAll('line,path')){
        const c=getComputedStyle(e),m=M(e),sw=F(c.strokeWidth||0);
        if(!m||!c.stroke||c.stroke==='none'||sw<=0.1)continue;
        if(sw<=0.7&&/rgb\(\s*2[2-4]\d,\s*2[2-4]\d,\s*2[2-5]\d\)/.test(c.stroke))continue;
        const add=(a,b,x,y)=>{const p=T(m,a,b),q=T(m,x,y);
            if(H(q[0]-p[0],q[1]-p[1])>=6)
                segs.push({dom:dm.get(e)||0,x1:p[0],y1:p[1],x2:q[0],y2:q[1]});};
        if(e.tagName==='line')add(+G(e,'x1'),+G(e,'y1'),+G(e,'x2'),+G(e,'y2'));
        else try{
            const L=e.getTotalLength(),n=N(12,X(2,Math.ceil(L/22)));let p=e.getPointAtLength(0);
            for(let k=1;k<=n;k++){const q=e.getPointAtLength(L*k/n);add(p.x,p.y,q.x,q.y);p=q;}
        }catch(_){}
    }
    return{svgW:B.width,svgH:B.height,wMm:__WMM__,items,segs,tofu,rv};
}"""


def classify_line_cuts(items, segments, scale):
    """Classify H/V line cuts (<=1pt) as Tier-A; diagonal curves as Tier-B."""
    cuts_a, cuts_b = [], []
    for item in items:
        label = item.get("text", item.get("t", ""))
        left, top, width, height = item["x"], item["y"], item["w"], item["h"]
        halo, rank = bool(item.get("halo", item.get("hl"))), item.get("dom", item.get("di", 0))
        if width <= 2 or height <= 2:
            continue
        for seg in segments:
            if halo and seg.get("dom", seg.get("di", 0)) < rank:
                continue
            xone, yone = float(seg["x1"]), float(seg["y1"])
            xtwo, ytwo = float(seg["x2"]), float(seg["y2"])
            if max(xone, xtwo) < left or min(xone, xtwo) > left + width:
                continue
            if max(yone, ytwo) < top or min(yone, ytwo) > top + height:
                continue
            dx_pt, dy_pt = abs(xtwo - xone) * scale, abs(ytwo - yone) * scale
            if dy_pt <= 1.0 and dx_pt >= 4.0:
                span = (min(left + width, max(xone, xtwo)) - max(left, min(xone, xtwo))) * scale
                if top + height * 0.18 <= 0.5 * (yone + ytwo) <= top + height * 0.82 and span > 4:
                    cuts_a.append({"text": label, "kind": "horizontal_line", "span_pt": round(span,
                        2)})
                    break
            elif dx_pt <= 1.0 and dy_pt >= 4.0:
                span = (min(top + height, max(yone, ytwo)) - max(top, min(yone, ytwo))) * scale
                if left + width * 0.18 <= 0.5 * (xone + xtwo) <= left + width * 0.82 and span > 4:
                    cuts_a.append({"text": label, "kind": "vertical_line", "span_pt": round(span,
                        2)})
                    break
            else:
                diff_x, diff_y, low_t, high_t = xtwo - xone, ytwo - yone, 0.0, 1.0
                for coef, bnd in ((-diff_x, xone - left), (diff_x, left + width - xone),
                    (-diff_y, yone - (top + height * 0.18)), (diff_y, top + height * 0.82 - yone)):
                    if abs(coef) < 1e-9:
                        low_t = 2.0 if bnd < 0 else low_t
                    elif coef < 0:
                        low_t = max(low_t, bnd / coef)
                    else:
                        high_t = min(high_t, bnd / coef)
                span = math.hypot(diff_x, diff_y) * max(0.0, high_t - low_t) * scale
                if span > 3.5:
                    cuts_b.append({"text": label, "kind": "curve_segment", "span_pt": round(span,
                        2)})
                    break
    return cuts_a, cuts_b


def audit_browser_geometry(svg_path, *, font_env=None, frozen_ids=None):
    """Gate 5: Headless Chromium 2D OBB/SAT overlap, clip, cut & tofu audit."""
    report = _report(status="skipped", executed=False, overlaps=[], clips=[], cuts=[],
        tiny_texts=[], tofu_detected=[], tier_b_curve_cuts=[], tier_b_small_texts=[])
    if not _isfile(svg_path):
        return report
    try:
        from playwright.sync_api import sync_playwright
        opts = {"headless": True, "args": docker_chromium_args()}
        if isinstance(font_env, dict):
            opts["env"] = {**os.environ, **font_env}
        elif _isfile(font_env):
            opts["env"] = {**os.environ, "FONTCONFIG_FILE": str(font_env)}
        with sync_playwright() as driver:
            browser = driver.chromium.launch(**opts)
            try:
                w_mm, h_mm = _svg_dims_mm(svg_path)
                page = browser.new_page(viewport={"width": 1200, "height": 900})
                clean = re.sub(r"<script\b[^>]*>.*?</script>", "",
                    svg_path.read_text("utf-8", "replace"), flags=re.S | re.I)
                css = f"<style>body{{margin:0}}svg{{width:{w_mm}mm;height:{h_mm}mm}}</style>"
                page.set_content(css + clean)
                code = _GATE5_JS.replace("__WMM__", str(w_mm)).replace(
                    "__FZ__", json.dumps(frozen_ids or []))
                data = page.evaluate(code)
            finally:
                browser.close()
    except Exception as exc:
        report["warnings"].append(f"Browser skipped: {exc}")
        return report
    if not isinstance(data, dict) or data.get("error"):
        return report
    svg_w, svg_h = float(data["svgW"] or 0), float(data["svgH"] or 0)
    scale = (float(data["wMm"]) * 72 / 25.4 / svg_w) if svg_w > 1 else 0.75
    items, rot_ov = data["items"], data["rv"]
    report.update(status="ok", executed=True, tofu_detected=list(data.get("tofu") or []))
    for item in items:
        if item.get("fz"):
            continue
        left, top = item["x"] * scale, item["y"] * scale
        width, height = item["w"] * scale, item["h"] * scale
        font_pt = float(item["fs"] or 0) * scale
        if (left < -1.5 or top < -1.5
                or left + width > svg_w * scale + 1.5 or top + height > svg_h * scale + 1.5):
            report["clips"].append({"text": item["text"]})
        if 0 < font_pt < 5.5:
            report["tiny_texts"].append({"text": item["text"], "font_pt": round(font_pt, 2)})
        elif 5.5 <= font_pt < 7.0:
            report["tier_b_small_texts"].append({"text": item["text"], "font_pt": round(font_pt,
                2)})
    for pos_a, first in enumerate(items):
        for pos_b in range(pos_a + 1, len(items)):
            second = items[pos_b]
            if first.get("rot") or second.get("rot"):
                pair = rot_ov.get(f"{pos_a},{pos_b}")
                ov_x, ov_y = (pair[0] * scale, pair[1] * scale) if pair else (0.0, 0.0)
            else:
                ov_x = (min(first["x"] + first["w"], second["x"] + second["w"])
                    - max(first["x"], second["x"])) * scale
                ov_y = (min(first["y"] + first["h"], second["y"] + second["h"])
                    - max(first["y"], second["y"])) * scale
            if ov_x > 1.0 and ov_y > 1.0 and ov_x * ov_y > 5.0:
                report["overlaps"].append({"a": first["text"], "b": second["text"]})
    report["cuts"], report["tier_b_curve_cuts"] = classify_line_cuts(items, data["segs"], scale)
    report["defects"].extend(f"Gate 5 {field} ({len(report[field])})"
        for field in ("overlaps", "cuts", "clips", "tiny_texts", "tofu_detected") if report[field])
    return report


# Gate 6a: Script AST hygiene & clean-dir deterministic rerender.
def is_standalone_script(source, _tree=None):
    """Return True iff script AST imports zero skill script modules."""
    try:
        tree = ast.parse(source) if _tree is None else _tree
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[0] in SKILL_SCRIPT_MODULES for alias in node.names):
                return False
        elif isinstance(node, ast.ImportFrom):
            mods = [(node.module or "").split(".")[0], *(alias.name for alias in node.names)]
            if SKILL_SCRIPT_MODULES.intersection(mods):
                return False
    return "SVC_STANDALONE_BUNDLE" not in source


def audit_script_ast(script_path):
    """Gate 6 AST audit: syntax, host paths, forbidden libs & standalone."""
    report = _report(exists=False, syntax_ok=False, standalone_zero_skill_dep=False)
    if not _isfile(script_path):
        return report
    source, errs = script_path.read_text("utf-8", errors="replace"), report["defects"]
    report["exists"] = True
    try:
        tree = ast.parse(source)
        report["syntax_ok"] = True
    except SyntaxError as exc:
        return {**report, "defects": [f"Syntax error: {exc}"]}
    report["standalone_zero_skill_dep"] = is_standalone_script(source, tree)
    generic = {"root", "user", "app", "home", "ubuntu", "runner", "admin"}
    user = next((name for name in (os.environ.get("USERNAME"), os.environ.get("USER"))
        if name and len(name) >= 4 and name.lower() not in generic), "")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            errs.extend(f"Forbidden import: {alias.name}" for alias in node.names
                if alias.name.split(".")[0].lower() in FORBIDDEN_IMPORTS)
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0].lower() in FORBIDDEN_IMPORTS:
                errs.append(f"Forbidden import: {node.module}")
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            fname = getattr(node.func, "id", "") or getattr(node.func, "attr", "")
            mod = str(node.args[0].value).split(".")[0].lower()
            if fname in ("__import__", "import_module") and mod in FORBIDDEN_IMPORTS:
                errs.append(f"Forbidden import: {node.args[0].value}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value.strip()
            has_user = user and ("/" in text or "\\" in text) and user.lower() in text.lower()
            if not text.startswith(CONTAINER_OK) and (HOST_PATH_RE.search(text) or has_user):
                errs.append(f"Leaked host path: {text[:60]!r}")
    return report


def verify_rerender(
    script_path, input_dir, output_dir, rel_files, timeout_sec=45, *, fontconfig_file=None,
):
    """Run script in clean temp dir (with FONTCONFIG_FILE) & compare SHA-256."""
    if not _isfile(script_path):
        return {"status": "skipped", "sha256_match": False}
    report = {"status": "error", "sha256_match": False, "missing": [], "mismatches": [],
        "files": {}}
    try:
        with tempfile.TemporaryDirectory(prefix="vqa_") as temp_dir:
            base = Path(temp_dir)
            tmp_in, tmp_wk, tmp_out = base / "in", base / "work", base / "out"
            shutil.copytree(input_dir, tmp_in, symlinks=True, ignore_dangling_symlinks=True)
            tmp_wk.mkdir()
            tmp_out.mkdir()
            copied = Path(shutil.copy2(script_path, tmp_wk / script_path.name))
            source = copied.read_text("utf-8", errors="replace")
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
                "SOURCE_DATE_EPOCH": str(SOURCE_DATE_EPOCH_PIN)}
            if _isfile(fontconfig_file):
                env["FONTCONFIG_FILE"] = str(fontconfig_file)
            if is_standalone_script(source):
                env.pop("PYTHONPATH", None)
            else:
                env["PYTHONPATH"] = str(SCRIPTS_DIR)
            env.update(
                INPUT_DIR=str(tmp_in), WORK_DIR=str(tmp_wk), OUTPUT_DIR=str(tmp_out),
            )
            cmd = [sys.executable, "-B", str(copied)]
            for flag, folder in (("input-dir", tmp_in), ("work-dir", tmp_wk), ("output-dir",
                tmp_out)):
                if f"--{flag}" in source or f'"{flag}"' in source or f"'{flag}'" in source:
                    cmd.extend([f"--{flag}", str(folder)])
            proc = subprocess.run(cmd, cwd=str(tmp_wk), env=env, timeout=timeout_sec, **RUN_KW)
            report["returncode"] = proc.returncode
            if proc.returncode:
                tail = (proc.stderr or proc.stdout or "").strip()[-320:]
                report["stderr_tail"] = strip_host_paths(tail)
            for name in rel_files:
                orig, rerun = output_dir / name, tmp_out / name
                if not rerun.is_file() or rerun.stat().st_size == 0:
                    report["missing"].append(name)
                    report["files"][name] = {"exists": False, "sha256_match": False}
                    continue
                same = orig.is_file() and sha256_file(orig) == sha256_file(rerun)
                if not same and orig.is_file() and name.lower().endswith(".pdf"):
                    same = PDF_META_RE.sub(b"", orig.read_bytes()) == PDF_META_RE.sub(b"",
                        rerun.read_bytes())
                report["files"][name] = {"exists": True, "sha256_match": same}
                if orig.is_file() and not same:
                    report["mismatches"].append(name)
            report["status"] = "error" if proc.returncode else (
                "mismatch" if (report["missing"] or report["mismatches"]) else "ok")
            report["sha256_match"] = report["status"] == "ok"
    except Exception as exc:
        report["error"] = strip_host_paths(str(exc))
    return report


# Gate 6b: Decimal L1/L2 provenance reconciliation & SVG design audit.
def parse_decimal(source, *, allow_unit=False):
    """Parse scalar to finite Decimal (Euro comma, minus, 10^k safe)."""
    if source is None or isinstance(source, bool):
        return None
    if isinstance(source, (int, float, Decimal)):
        val = Decimal(str(source) if isinstance(source, float) else source)
        return val if val.is_finite() else None
    text = str(source).strip().replace("\u2212", "-").replace("\u00a0", " ")
    if not text or text.lower() in MISSING_TOKENS:
        return None
    if allow_unit:
        text = re.sub(r"\s*(?:%|\u2030|\u00b0[CF]?|[A-Za-z\u03bc\u00b5/\u00b7]+)$", "",
            text).strip()
    sci = re.match(
        r"^(?:([+-]?\d*(?:[.,]\d+)?)\s*[\u00d7xX*\u00b7]\s*)?"
        r"10(?:\^\{?([+-]?\d+)\}?|([\u2070\u00b9\u00b2\u00b3\u2074-\u207b]+))$", text)
    if sci:
        expo = int(sci.group(2) or sci.group(3).translate(SUPER_TRANS))
        digits = f"{(sci.group(1) or '1').replace(',', '.')}E{expo}"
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
        val = Decimal(digits)
        return val if val.is_finite() else None
    except InvalidOperation:
        return None


def parse_value_sd_cell(source):
    """Return (raw_text, value_dec, sd_dec, is_missing, sd_missing)."""
    text = "" if source is None else str(source).strip()

    def is_miss(chunk):
        low = chunk.strip().lower()
        return low in MISSING_TOKENS or low.startswith(("<lloq", "<lod", "<loq", "<blq"))

    if is_miss(text):
        return text, None, None, True, False
    parts = re.split(r"\s*(?:\u00b1|\+/-|\+-)\s*", text, maxsplit=1)
    if len(parts) == 2:
        main = parse_decimal(parts[0], allow_unit=True)
        spread = parse_decimal(parts[1], allow_unit=True)
        return (
            text, main, spread,
            main is None and is_miss(parts[0]), spread is None and is_miss(parts[1]),
        )
    paren = re.match(r"^\s*(.+?)\s*\(\s*([^()]+?)\s*\)", text)
    if paren and not paren.group(2).strip().endswith("%"):
        main = parse_decimal(paren.group(1), allow_unit=True)
        if main is not None:
            spread = parse_decimal(paren.group(2), allow_unit=True)
            return text, main, spread, False, spread is None and is_miss(paren.group(2))
    return text, parse_decimal(text, allow_unit=True), None, False, False


def _make_reader(input_dir, ledger):
    tables, sheets, files, index = {}, {}, {}, {}
    if input_dir and input_dir.is_dir():
        for path in input_dir.rglob("*"):
            if path.is_file() and path.name != "case.json":
                files.setdefault(_relpath(path, input_dir), path)
                files.setdefault(path.name, path)
    for item in (ledger.get("sources") or ()) if isinstance(ledger, dict) else ():
        rel_name = str(
            item.get("relative_path") or item.get("relpath") or item.get("file") or ""
        ).replace("\\", "/")
        ext = item.get("extracted") or item.get("table") or item.get("pdf") or {}
        wb_sheets = (item.get("workbook") or {}).get("sheets") or ext.get("sheets") or ()
        groups = [
            (str(sh.get("name") or sh.get("sheet") or ""), sh)
            for sh in wb_sheets if isinstance(sh, dict)
        ]
        groups = groups or [("", ext), *[("", tbl) for tbl in (ext.get("tables") or ())]]
        for sname, tbl in groups:
            is_seq = isinstance(tbl, list)
            rows = tbl[1:] if is_seq else (tbl.get("rows") or () if isinstance(tbl, dict) else ())
            heads = tbl[0] if (is_seq and tbl) else (tbl.get("headers") or [] if isinstance(tbl,
                dict) else [])
            for pos, entry in enumerate(rows, 1):
                if isinstance(entry, dict) and "values" in entry and heads:
                    row_d = dict(zip(map(str, heads), entry.get("values") or ()))
                    rnum = entry.get("row", pos)
                else:
                    row_d = entry if isinstance(entry, dict) else dict(zip(map(str, heads), entry))
                    rnum = row_d.get("_row_number")
                    if rnum is None:
                        ridx = row_d.get("_row_index")
                        rnum = ridx if ridx is not None else pos
                for alias in (rel_name, Path(rel_name).name):
                    index.setdefault((alias, int(rnum)), []).append((sname, row_d))

    def pack(rows):
        kept = [(lno, list(vals)) for lno, vals in rows
            if any(str("" if cell is None else cell).strip() for cell in vals)]
        if not kept:
            return {}
        heads = [str(f"col_{pos}" if cell is None else cell).strip()
            for pos, cell in enumerate(kept[0][1])]
        return {lno: dict(zip(heads, vals)) for lno, vals in kept[1:]}

    def read_cell(filename, row_no, column, sheet=""):
        norm, target = filename.strip().replace("\\", "/").lstrip("./"), column.strip().lower()
        disk, cands = files.get(norm) or files.get(Path(norm).name), []
        if disk is not None:
            ckey = str(disk.resolve())
            if ckey not in sheets:
                sfx, sheets[ckey] = disk.suffix.lower(), []
                try:
                    if sfx in (".csv", ".tsv"):
                        text = disk.read_text("utf-8-sig", errors="replace")
                        sep = "\t" if sfx == ".tsv" else max(",\t;", key=text[:400].count)
                        tables[(ckey, "")] = pack(enumerate(csv.reader(io.StringIO(text),
                            delimiter=sep), 1))
                        sheets[ckey] = [""]
                    elif sfx in (".xlsx", ".xlsm"):
                        import openpyxl
                        book = openpyxl.load_workbook(str(disk), data_only=True, read_only=True)
                        sheets[ckey] = list(book.sheetnames)
                        for sname in sheets[ckey]:
                            rows_it = book[sname].iter_rows(values_only=True)
                            tables[(ckey, sname)] = pack(enumerate(rows_it, 1))
                        book.close()
                except Exception:
                    pass
            picked = ([name for name in sheets[ckey] if name.lower() == sheet.lower()]
                if sheet else sheets[ckey])
            cands.extend((True, tables.get((ckey, sname), {}).get(row_no)) for sname in picked)
        cands.extend((False, row_d) for sname, row_d in (
            index.get((norm, row_no)) or index.get((Path(norm).name, row_no)) or ())
            if not sheet or not sname or sname.lower() == sheet.lower())
        for from_raw, row_d in cands:
            if row_d:
                for name, val in row_d.items():
                    if name == column or str(name).strip().lower() == target:
                        return True, val, from_raw
        return False, None, False

    return read_cell


def reconcile_layer1(mapping, *, ledger=None, input_dir=None):
    """Layer-1 source audit; flags NA/NR/ND/BLQ-to-zero traps as Tier-A."""
    read_cell = _make_reader(input_dir, ledger)
    report = _report(checked_count=0, matched_count=0, mismatch_count=0, raw_source_reread=False,
        entries=[])
    for mark in _mapping_marks(mapping):
        filename, column = str(mark.get("source_file") or ""), str(mark.get("source_col") or "")
        rows = [int(num) for num in (mark.get("source_rows") or []) if isinstance(num, int)
            and num > 0]
        raw_r = mark.get("source_row")
        if not rows and raw_r is not None and str(raw_r).isdigit() and int(raw_r) > 0:
            rows = [int(raw_r)]
        if not (filename and column and rows) or (len(rows) == 1 and mark.get("derived")):
            continue
        sheet = str(mark.get("source_sheet") or mark.get("sheet") or "").strip()
        mark_id, is_na = str(mark.get("svg_id") or "?"), bool(mark.get("is_na"))
        observed = parse_decimal(mark.get("value"), allow_unit=True)
        fetched = [(rno, raw, *parse_value_sd_cell(cval)) for rno in rows
            for found, cval, raw in (read_cell(filename, rno, column, sheet),) if found]
        if not fetched:
            continue
        report["checked_count"] += 1
        report["raw_source_reread"] = report["raw_source_reread"] or any(item[1]
            for item in fetched)
        failed, expected = False, None
        if len(rows) >= 2:
            vals = [item[3] for item in fetched if not item[5] and item[3] is not None]
            mode = str(mark.get("aggregation") or "mean").lower()
            with localcontext() as ctx:
                ctx.prec = 28
                if vals and "med" in mode:
                    ordered = sorted(vals)
                    mid = len(ordered) // 2
                    expected = (ordered[mid] if len(ordered) % 2
                        else (ordered[mid - 1] + ordered[mid]) / 2)
                elif vals and "geo" in mode and all(num > 0 for num in vals):
                    expected = (sum((num.ln() for num in vals), Decimal(0)) / len(vals)).exp()
                elif vals:
                    expected = sum(vals, Decimal(0)) / len(vals)
            if not vals and any(item[5] for item in fetched) and observed is not None and not is_na:
                report["defects"].append(f"L1 NA->num [{mark_id}] all-missing->{observed}")
                failed = True
        else:
            rno, _, rtxt, expected, _, is_miss, sd_miss = fetched[0]
            obs_sd = parse_decimal(mark.get("sd"), allow_unit=True)
            if is_miss and observed is not None and not is_na:
                msg = f"L1 NA->num [{mark_id}] {filename}:r{rno} {rtxt!r}->{observed}"
                report["defects"].append(msg)
                failed = True
            elif sd_miss and obs_sd is not None and not bool(mark.get("sd_is_na")):
                msg = f"L1 NR->SD [{mark_id}] {filename}:r{rno} {rtxt!r}->{obs_sd}"
                report["defects"].append(msg)
                failed = True
        if not failed and observed is not None and expected is not None:
            tol = max(Decimal("1e-6"), Decimal("0.01") * max(abs(observed), abs(expected)))
            if abs(observed - expected) > tol:
                report["warnings"].append(f"L1 drift [{mark_id}] {expected:.5g} vs {observed}")
                failed = True
        report["mismatch_count" if failed else "matched_count"] += 1
        report["entries"].append({"svg_id": mark_id, "status": "mismatch" if failed else "match",
            **({"row": rows[0]} if len(rows) == 1 else {})})
    return report


def _ols_fit(x_vals, y_vals):
    mean_x, mean_y = sum(x_vals) / len(x_vals), sum(y_vals) / len(y_vals)
    sxx = sum((num - mean_x) ** 2 for num in x_vals)
    syy = sum((num - mean_y) ** 2 for num in y_vals)
    sxy = sum((first - mean_x) * (second - mean_y) for first, second in zip(x_vals, y_vals))
    if sxx <= 1e-12 or syy <= 1e-12:
        return 0.0, mean_y, 0.0
    slope = sxy / sxx
    return slope, mean_y - slope * mean_x, sxy * sxy / (sxx * syy)


def reconcile_layer2(svg_path, *, rel_tol=0.04, abs_tol=0.25):
    """Layer-2 SVG ruler read-back; skips <3 ticks, stacked, dual-Y & log10 cat-X."""
    root, parents = load_svg_root(Path(svg_path), recover=True)
    y_ticks, x_ticks, bars, points, skipped, warnings, recovered = [], [], [], [], [], [], []
    for node in root.iter():
        if _in_defs(node, parents):
            continue
        kind = _tag(node)
        ancs = [(el.get("id") or "", _tag(el)) for el in reversed(_ancestors(node, root,
            parents)[:-1])]
        panel = next((nm for nm, tg in ancs if tg == "g" and re.fullmatch(r"axes_\d+|panel_\w+",
            nm)), "")
        if kind == "text":
            dec = parse_decimal("".join(node.itertext()).strip().rstrip("% "))
            if dec is not None:
                mat = compute_ancestor_ctm(node, root, include_self=True)
                raw_x, raw_y = _num_pt(node.get("x")), _num_pt(node.get("y"))
                pos_x, pos_y = apply_ctm(mat, 0.0 if raw_x is None else raw_x, 0.0
                    if raw_y is None else raw_y)
                anchor = _prop(node, "text-anchor", parents).lower()
                if not any(nm.startswith("xtick_") for nm, _ in ancs):
                    y_ticks.append((panel, pos_x, pos_y, float(dec), anchor))
                if not any(nm.startswith("ytick_") for nm, _ in ancs):
                    x_ticks.append((panel, pos_y, pos_x, float(dec), anchor))
        elif kind == "rect" and node.get("data-value") is not None:
            dval, height = parse_decimal(node.get("data-value")), _num_pt(node.get("height"))
            if dval is not None and height is not None:
                mat = compute_ancestor_ctm(node, root, include_self=True)
                raw_y = _num_pt(node.get("y"))
                base_y = 0.0 if raw_y is None else raw_y
                y_top, y_bot = apply_ctm(mat, 0.0, base_y)[1], apply_ctm(mat, 0.0,
                    base_y + height)[1]
                bars.append((node.get("id") or "?", panel, float(dval), min(y_top, y_bot),
                    max(y_top, y_bot)))
        elif kind in ("circle", "use", "path") and (
            node.get("data-x") is not None or node.get("data-y") is not None):
            mat = compute_ancestor_ctm(node, root, include_self=True)
            if kind == "path":
                nested = parse_path_vertices(node.get("d") or "")
                verts = [pair for sub in nested for pair in (sub if isinstance(sub, list)
                    else [sub])]
                if not verts:
                    continue
                loc_x = sum(pt[0] for pt in verts) / len(verts)
                loc_y = sum(pt[1] for pt in verts) / len(verts)
            else:
                fx = _num_pt(node.get("cx" if kind == "circle" else "x"))
                fy = _num_pt(node.get("cy" if kind == "circle" else "y"))
                loc_x, loc_y = (0.0 if fx is None else fx), (0.0 if fy is None else fy)
            real_x, real_y = apply_ctm(mat, loc_x, loc_y)
            dxd, dyd = parse_decimal(node.get("data-x")), parse_decimal(node.get("data-y"))
            points.append((node.get("id") or "?", panel, None if dxd is None else float(dxd),
                None if dyd is None else float(dyd), real_x, real_y))

    def fit_axes(ticks, prefix):
        groups, fitted = [], []
        for entry in sorted(ticks, key=lambda item: item[:3]):
            grp = next((item for item in groups if item[0] == entry[0]
                and abs(item[1] - entry[1]) <= 6), None)
            grp[2].append(entry) if grp else groups.append([entry[0], entry[1], [entry]])
        for pos, (pan, align, rows) in enumerate(groups):
            rows.sort(key=lambda item: item[2])
            coords, vals, name = [row[2] for row in rows], [row[3]
                for row in rows], pan or f"{prefix}_{pos}"
            signs = {(after > before) - (after < before) for before, after in zip(vals, vals[1:])}
            if len(rows) < 2 or len(signs) != 1:
                continue
            reason, mode, slope, bias = ("fewer_than_3_ticks" if len(rows) < 3
                else None), "linear", 0.0, 0.0
            if reason is None:
                slope, bias, r_sq = _ols_fit(vals, coords)
                if r_sq < 0.99:
                    if all(num > 0 for num in vals):
                        slope, bias, log_r2 = _ols_fit([math.log10(num) for num in vals], coords)
                        mode, reason = ("log10", None) if log_r2 >= 0.99 else ("linear",
                            "nonlinear")
                    else:
                        reason = "nonlinear"
            if reason:
                skipped.append({"axis": name, "reason": reason})
            fitted.append([name, pan, align, coords[0], coords[-1], rows[0][4], reason, mode,
                slope, bias])
        return fitted

    def pick_axis(axes, panel):
        return next((item for item in axes if not item[6] and (not panel or item[1] == panel)),
            None)

    y_axes, x_axes = fit_axes(y_ticks, "y"), fit_axes(x_ticks, "x")
    for pos_a, ax_a in enumerate(y_axes):
        for ax_b in y_axes[pos_a + 1:]:
            if abs(ax_a[2] - ax_b[2]) > 15 and min(ax_a[4], ax_b[4]) > max(ax_a[3], ax_b[3]):
                if (ax_a[1] and ax_a[1] == ax_b[1]) or "start" in (ax_a[5], ax_b[5]):
                    ax_a[6] = ax_b[6] = "dual_y_overlapping_band"
                    skipped.append({"axis": ax_a[0], "reason": "dual_y_overlapping_band"})
    checked = matched = mismatched = 0

    def check_mark(mark_id, dval, axis, tip, span, attr):
        nonlocal checked, matched, mismatched
        mode, slope, bias = axis[7], axis[8], axis[9]
        if mode == "log10":
            if dval <= 0:
                return
            lval = (tip - bias) / slope
            failed, got = abs(lval - math.log10(dval)) > 0.15, 10.0 ** lval
        else:
            got = span / abs(slope) if span is not None else (tip - bias) / slope
            exp = abs(dval) if span is not None else dval
            failed = abs(got - exp) > max(abs_tol, rel_tol * abs(exp))
        checked += 1
        matched += int(not failed)
        mismatched += int(failed)
        if failed:
            warnings.append(f"L2 [{mark_id}] {attr}={dval} vs {got:.3f}")
        recovered.append({"svg_id": mark_id, "attr": attr, "status": "mismatch" if failed
            else "match"})

    for panel in dict.fromkeys(entry[1] for entry in bars):
        pbars = [entry for entry in bars if entry[1] == panel]
        bases = [entry[4] for entry in pbars if entry[2] > 0]
        if len(bases) > 1 and max(bases) - min(bases) > 2.5:
            skipped.append({"axis": panel or "y", "reason": "stacked_bars_detected"})
            continue
        axis = pick_axis(y_axes, panel)
        if axis:
            for mark_id, _, dval, y_top, y_bot in pbars:
                check_mark(mark_id, dval, axis, y_top if axis[8] < 0 else y_bot,
                    abs(y_bot - y_top), "data-value")
    cat_panels = set()
    for panel in {entry[1] for entry in points}:
        pxs = [entry[2] for entry in points if entry[1] == panel and entry[2] is not None]
        if len(pxs) >= 2 and all(abs(num - round(num)) < 1e-6 and num >= 0 for num in pxs):
            idxs, axis = sorted({int(round(num)) for num in pxs}), pick_axis(x_axes, panel)
            if axis and axis[7] == "log10" and len(idxs) >= 2 and idxs == list(range(len(idxs))):
                cat_panels.add(panel)
                skipped.append({"axis": panel or "x", "reason": "log10_categorical_x_index"})
    for mark_id, panel, data_x, data_y, pos_x, pos_y in points:
        if data_y is not None and pick_axis(y_axes, panel):
            check_mark(mark_id, data_y, pick_axis(y_axes, panel), pos_y, None, "data-y")
        if data_x is not None and panel not in cat_panels and pick_axis(x_axes, panel):
            check_mark(mark_id, data_x, pick_axis(x_axes, panel), pos_x, None, "data-x")
    return {"checked_count": checked, "matched_count": matched, "mismatch_count": mismatched,
        "skipped_axes": skipped, "warnings": warnings, "marks": recovered[:200]}


def reconcile_provenance(mapping, svg_path=None, *, ledger=None, input_dir=None):
    """Run Layer-1 source audit plus optional Layer-2 SVG ruler read-back."""
    return {"layer1": reconcile_layer1(mapping, ledger=ledger, input_dir=input_dir),
        "layer2": reconcile_layer2(svg_path) if _isfile(svg_path) else {}}


def audit_svg_design(svg_path, *, blank_band_pct=0.0):
    """Tier-B design audit: WCAG AA, dup IDs, hairlines & ASCII minus."""
    root, parents = load_svg_root(Path(svg_path), recover=True)
    counts = Counter(node.get("id") for node in root.iter() if node.get("id"))
    wcag = hair = minus = 0
    for node in root.iter():
        if _in_defs(node, parents):
            continue
        kind = _tag(node)
        if kind == "text":
            text = "".join(node.itertext()).strip()
            minus += len(ASCII_MINUS_RE.findall(text))
            color = _parse_rgb(_prop(node, "fill", parents) or "#000")
            if text and color:
                lum = sum(wt * (ch / 3294.6 if ch <= 10 else ((ch / 255 + 0.055) / 1.055) ** 2.4)
                    for wt, ch in zip((0.2126, 0.7152, 0.0722), color))
                wcag += int(1.05 / (lum + 0.05) < 4.5)
        elif kind in SHAPE_TAGS and "grid" not in (node.get("id") or "").lower():
            style_sw = parse_style_dict(node.get("style")).get("stroke-width")
            raw_sw = style_sw or node.get("stroke-width")
            width_pt = _num_pt(raw_sw, unit=True)
            hair += int(width_pt is not None and 0 < width_pt < 0.35)
    return {"duplicate_ids": sorted(name for name, freq in counts.items() if freq > 1)[:25],
        "wcag_warnings": wcag, "hairline_warnings": hair,
        "ascii_minus_count": minus, "blank_band_pct": round(blank_band_pct, 2)}


def build_six_checkpoints(
    *, gate1_defects, svg_rep, pdf_rep, png_rep, pptx_rep,
    browser_rep, script_rep, prov_summary, design_rep, stale_mapping=False,
):
    """Return structured status dicts for the 6 canonical QA checkpoints."""
    def pack(fails, warns=()):
        bad, note = [msg for msg in fails if msg], [msg for msg in warns if msg]
        return {"status": "fail", "issues": bad[:4]} if bad else (
            {"status": "warning", "issues": note[:4]} if note else {"status": "pass", "issues": []})

    bad_g = any(not item.get("preserved") for item in svg_rep.get("missing_glyphs") or [])
    return {
        "source_integrity": pack(list(prov_summary.get("defects") or [])[:2],
            [f"l1:{prov_summary['layer1_mismatches']}" if prov_summary.get("layer1_mismatches")
                else ""]),
        "mapping_completeness": pack(["stale_sha" if stale_mapping else ""]),
        "vector_typography": pack([
            "zero_text" if not svg_rep.get("skipped") and not svg_rep.get("text_count") else "",
            "glyphs" if bad_g else ""],
            [f"minus:{design_rep['ascii_minus_count']}" if design_rep.get("ascii_minus_count")
                else ""]),
        "legend_annotations": pack([*[msg for msg in svg_rep.get("defects") or []
            if "Legend" in msg][:2],
            "tiny" if browser_rep.get("tiny_texts") else ""],
            [f"wcag:{design_rep['wcag_warnings']}" if design_rep.get("wcag_warnings") else ""]),
        "layout_geometry": pack([
            "overlaps" if browser_rep.get("overlaps") else "",
            "hv_cuts" if browser_rep.get("cuts") else "",
            "clips" if browser_rep.get("clips") else "",
            "dup_ids" if svg_rep.get("duplicate_ids") else ""],
            ["curve_cuts" if browser_rep.get("tier_b_curve_cuts") else ""]),
        "export_reproducibility": pack([*gate1_defects[:2], *(pdf_rep.get("defects") or [])[:2],
            *(png_rep.get("defects") or [])[:2], *(pptx_rep.get("defects") or [])[:1],
            *(script_rep.get("defects") or [])[:2]]),
    }


def _cell_key(item):
    sheet = item.get("source_sheet") if item.get("source_sheet") is not None else item.get("sheet")
    row_v = item.get("source_row") if item.get("source_row") is not None else item.get("row")
    col_v = item.get("source_col") if item.get("source_col") is not None else item.get("col")
    parts = ["" if val is None else str(val).strip()
        for val in (item.get("source_file"), sheet, row_v, col_v)]
    return ":".join(parts) if any(parts) else ""


def _cell_matches(cell_key, spec):
    left, right = cell_key.lower().replace("\\", "/"), spec.lower().replace("\\", "/")
    if not (left and right):
        return False
    if left == right:
        return True
    cparts = left.split(":")
    qparts = [re.sub(r"^(?:row|col)=", "", tok.strip()) for tok in right.split(":")]
    if len(cparts) == 4 and len(qparts) == 4:
        return all((not qval) or qval == cval or (pos == 0 and Path(cval).name == Path(qval).name)
            for pos, (cval, qval) in enumerate(zip(cparts, qparts)))
    bag = {tok for tok in cparts if tok} | ({Path(cparts[0]).name} if cparts[0] else set())
    return all(tok in bag for tok in qparts if tok)


def reverse_lookup(mapping, query):
    """Bidirectional lookup between svg_id and source_file:sheet:row:col."""
    loaded = load_json(Path(mapping), None, "utf-8-sig") if isinstance(mapping, (str,
        Path)) else mapping
    marks, needle = _mapping_marks(loaded), (query or "").strip()
    by_id = needle in {str(item.get("svg_id") or "") for item in marks} or ":" not in needle
    hits = [{"svg_id": item.get("svg_id"), "cell_key": _cell_key(item),
        "source_file": item.get("source_file"),
        "source_sheet": (
            item.get("source_sheet") if item.get("source_sheet") is not None else item.get("sheet")
        ),
        "source_row": item.get("source_row"), "source_col": item.get("source_col"),
        "value": item.get("value"), "sd": item.get("sd")} for item in marks
        if (str(item.get("svg_id") or "") == needle if by_id else _cell_matches(_cell_key(item),
            needle))]
    return {"direction": "mark_to_source" if by_id else "source_to_mark", "query": needle,
        "match_count": len(hits), "marks": sorted({str(hit["svg_id"])
            for hit in hits}), "matches": hits}


def check_revision_locality(
    *, before_svg=None, after_svg=None, before_mapping=None,
    after_mapping=None, change_record=None, preserve_ids=None,
):
    """3-layer revision audit: expected update, anti-smuggling & SVG DOM/CTM."""
    def snap(source):
        data = load_json(Path(source), {}, "utf-8-sig") if isinstance(source, (str,
            Path)) else (source or {})
        out = {}
        for item in _mapping_marks(data):
            mark_id = str(item.get("svg_id") or "").strip()
            if mark_id:
                main = parse_decimal(item.get("value"), allow_unit=True)
                spread = parse_decimal(item.get("sd"), allow_unit=True)
                out[mark_id] = (_cell_key(item), item.get("value") if main is None
                    else round(float(main), 8),
                    item.get("sd") if spread is None else round(float(spread), 8))
        return out

    record = (load_json(Path(change_record), {}, "utf-8-sig")
        if isinstance(change_record, (str, Path)) else (change_record or {}))
    allow_cells, allow_ids, exp_vals = [], [], []
    for field in ("changed_cells", "allowed_cells", "cells", "changes"):
        for entry in (record.get(field) or []) if isinstance(record, dict) else []:
            if isinstance(entry, str):
                allow_cells.append(entry)
            elif isinstance(entry, dict):
                ckey = str(entry.get("cell") or _cell_key(entry))
                if ckey:
                    allow_cells.append(ckey)
                    for vkey in ("after", "new_value", "expected"):
                        if vkey in entry:
                            exp_vals.append((ckey, entry[vkey]))
                            break
                if entry.get("svg_id"):
                    allow_ids.append(str(entry["svg_id"]))
    if isinstance(record, dict) and not allow_cells and any(
        record.get(k) is not None for k in ("row", "source_row", "col", "source_col", "cell")
    ):
        ckey = str(record.get("cell") or _cell_key(record))
        if ckey:
            allow_cells.append(ckey)
            for vkey in ("after", "new_value", "expected"):
                if vkey in record:
                    exp_vals.append((ckey, record[vkey]))
                    break
    before_m, after_m = snap(before_mapping), snap(after_mapping)
    scoped = {mid for tbl in (before_m, after_m) for mid, tup in tbl.items()
        if any(_cell_matches(tup[0], spec) for spec in allow_cells)} | set(allow_ids)
    changed, smuggling, missing = [], [], []
    for mid in sorted(set(before_m) | set(after_m)):
        if before_m.get(mid) != after_m.get(mid):
            ckey = (after_m.get(mid) or before_m[mid])[0]
            allowed = any(_cell_matches(ckey, spec) for spec in allow_cells)
            changed.append({"svg_id": mid, "cell": ckey, "allowed": allowed})
            if not allowed:
                smuggling.append({"svg_id": mid, "cell": ckey,
                    "reason": "unrequested_numeric_change"})
    missing.extend({"cell": spec, "reason": "expected_cell_unchanged"}
        for spec in allow_cells if not any(_cell_matches(item["cell"], spec) for item in changed))
    for spec, tval in exp_vals:
        parsed = parse_decimal(tval, allow_unit=True)
        seen = [tup[1] for tup in after_m.values() if _cell_matches(tup[0], spec)]
        if seen and (tval if parsed is None else round(float(parsed), 8)) not in seen:
            missing.append({"cell": spec, "reason": "value_mismatch", "expected": tval})
    svg_diffs, unchanged = [], 0
    if _isfile(before_svg) and _isfile(after_svg):
        pres = verify_preservation(Path(before_svg), Path(after_svg),
            preserve_ids=_split_csv(preserve_ids), allowed_edit_ids=sorted(scoped) or None)
        unchanged = int(pres.get("unchanged_element_count", 0))
        svg_diffs = list(pres.get("violations") or [])
    return {"passed": not (missing or smuggling or svg_diffs), "missing_expected_changes": missing,
        "changed_cells": changed, "numeric_smuggling_hits": smuggling,
        "unchanged_svg_count": unchanged, "unapproved_svg_diffs": svg_diffs}


def _print_json(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def run_verify(args):
    """Execute 6-gate QA verification, emit receipts & print stdout JSON."""
    in_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir).resolve()
    out_dir = Path(args.output_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    if args.write_result:
        out_dir.mkdir(parents=True, exist_ok=True)
    case_d = load_json(in_dir / "case.json", {}, "utf-8-sig")
    ctr = resolve_contract_aliases(case_d)
    reqs, cons = ctr["required_files"], ctr.get("constraints") or {}
    wanted = set(reqs) | set(ctr.get("optional_files") or [])
    case_id = str(case_d.get("case_id") or in_dir.name)
    env_d = load_json(work_dir / "env_profile.json") or load_json(work_dir / "env_probe.json")
    font_cfg = (env_d.get("fonts") or {}).get("fontconfig_file") or env_d.get("fontconfig_file")
    ledger = load_json(Path(args.ledger) if args.ledger else work_dir / "source_ledger.json")
    pstat = str(ledger.get("parse_status") or env_d.get("parse_status") or "ok")

    def pick(sfx, exp):
        if exp.strip():
            cand = Path(exp.strip())
            return cand if (cand.is_absolute() or cand.is_file()) else out_dir / exp.strip()
        hits = [out_dir / nm for nm in reqs
            if nm.lower().endswith(sfx)] or sorted(out_dir.glob(f"*{sfx}"))
        return hits[0] if hits else None

    svg_p, pdf_p, png_p = pick(".svg", args.svg), pick(".pdf", args.pdf), pick(".png", args.png)
    pptx_p, script_p = pick(".pptx", args.pptx), pick(".py", args.script)
    map_c = Path(args.mapping) if args.mapping else out_dir / "element_mapping.json"
    map_p = map_c if map_c.is_file() else None
    map_obj = load_json(map_p, None, "utf-8-sig") if map_p else None
    keep_ids = _split_csv(args.preserve_ids) or _split_csv(cons.get("frozen_untouched_ids"))
    edit_ids = _split_csv(args.allowed_edit_ids) or _split_csv(cons.get("allowed_edit_ids"))
    path_b, diff_p = detect_path_b(output_dir=out_dir, work_dir=work_dir,
        edit_diff_arg=args.edit_diff,
        preserve_orig_arg=args.preserve_orig, preserve_ids=keep_ids,
        allowed_edit_ids=edit_ids, mapping_path=map_p)
    orig_p = Path(args.preserve_orig).resolve() if args.preserve_orig else None
    forbid = _split_csv(args.forbid_text, True)
    gate1 = audit_contract_files(out_dir, reqs, forbid, write_result=args.write_result,
        parse_status=pstat)
    svg_r = audit_svg_dom(svg_p, require_text=_split_csv(args.require_text, True),
        forbid_text=forbid,
        require_italic=_split_csv(args.require_italic), frozen_ids=keep_ids,
        mapping=map_obj) if svg_p else _report(skipped=True)
    pres_r = verify_preservation(orig_p, svg_p, preserve_ids=keep_ids,
        allowed_edit_ids=edit_ids or None) if (_isfile(orig_p) and _isfile(svg_p) and (keep_ids
            or edit_ids)) else None
    if pres_r and not pres_r["source_preserving_verified"]:
        svg_r["defects"].extend(pres_r["violations"])
    twidth = _num_pt(cons.get("width_mm") or cons.get("target_width_mm"))
    min_dpi = int(round(_num_pt(cons.get("dpi") or cons.get("min_dpi")) or 300))
    pdf_r = audit_pdf(pdf_p, (twidth - 12, twidth + 12) if twidth else None,
        svg_r.get("svg_cjk_chars"),
        svg_aspect=svg_r.get("aspect_ratio"),
        min_chars=svg_r.get("total_text_chars") or 10) if pdf_p else _report(skipped=True)
    png_r = audit_png(png_p, min_dpi, _svg_dims_mm(svg_p)[0] if _isfile(svg_p)
        else twidth) if png_p else _report(skipped=True)
    pptx_r = audit_pptx(pptx_p, png_r.get("aspect_ratio")) if pptx_p else _report(skipped=True)
    gate4 = {"defects": png_r["defects"] + pptx_r["defects"],
        "warnings": png_r["warnings"] + pptx_r["warnings"]}
    br_r = audit_browser_geometry(svg_p, font_env=font_cfg, frozen_ids=keep_ids) if (
        not args.skip_browser and _isfile(svg_p)) else _report(status="skipped", executed=False)
    scr_r = audit_script_ast(script_p) if script_p else _report(skipped=True)
    map_sha = map_obj.get("svg_sha256") if isinstance(map_obj, dict) else None
    stale = bool(map_p and map_sha and svg_r.get("svg_sha256") and map_sha != svg_r["svg_sha256"])
    if stale:
        svg_r["defects"].append("element_mapping.json svg_sha256 stale")
    rerun_sc = script_p if _isfile(script_p) else next(iter(sorted(out_dir.glob("build_*.py"))),
        None)
    rerun_r = None
    auto_rr = (
        not args.skip_rerender and not path_b and args.write_result
        and rerun_sc and not scr_r["defects"]
    )
    if args.verify_rerender or auto_rr:
        rels = [_relpath(path, out_dir) for path in (svg_p, pdf_p, png_p) if _isfile(path)]
        rerun_r = verify_rerender(rerun_sc, in_dir, out_dir, rels, args.rerender_timeout,
            fontconfig_file=font_cfg)
        if rerun_r["status"] == "error":
            scr_r["defects"].append("Rerender failed")
    layer1 = reconcile_layer1(map_obj, ledger=ledger or None, input_dir=in_dir) if (not path_b
        and map_obj is not None) else {}
    layer2 = reconcile_layer2(svg_p) if (not path_b and _isfile(svg_p)) else {}
    scr_r["defects"].extend(layer1.get("defects") or [])
    scr_r["warnings"].extend((layer1.get("warnings") or [])[:5] + (layer2.get("warnings")
        or [])[:4])
    prov = {"mode": "preserve_edit"} if path_b else {
        "layer1_checked": layer1.get("checked_count",
            0), "layer1_mismatches": layer1.get("mismatch_count", 0),
        "layer2_checked": layer2.get("checked_count",
            0), "layer2_mismatches": layer2.get("mismatch_count", 0),
        "raw_source_reread": bool(layer1.get("raw_source_reread")),
        "defects": (layer1.get("defects") or [])[:5]}
    design = audit_svg_design(svg_p, blank_band_pct=png_r.get("blank_band_pct",
        0.0)) if _isfile(svg_p) else {
        "wcag_warnings": 0, "hairline_warnings": 0, "ascii_minus_count": 0, "blank_band_pct": 0.0}
    gates = {nm: {"passed": not dt["defects"], "defects": list(dt["defects"]),
        "warnings": list(dt["warnings"])}
        for nm, dt in (("gate1_contract", gate1), ("gate2_svg", svg_r), ("gate3_pdf", pdf_r),
            ("gate4_png_pptx", gate4), ("gate5_browser", br_r), ("gate6_provenance", scr_r))}
    blockers = sum(len(entry["defects"]) for entry in gates.values())
    warns = [msg for entry in gates.values() for msg in entry["warnings"]]
    passed = blockers == 0 and pstat not in ("parse_error", "missing_source")
    status = "complete" if passed else "partial"
    six = build_six_checkpoints(gate1_defects=gate1["defects"], svg_rep=svg_r, pdf_rep=pdf_r,
        png_rep=png_r,
        pptx_rep=pptx_r, browser_rep=br_r, script_rep=scr_r, prov_summary=prov,
        design_rep=design, stale_mapping=stale)
    core = {"all_gates_passed": passed, "case_status": status, "parse_status": pstat,
        "tier_a_blockers": blockers, "tier_b_warnings": len(warns)}
    proof = {**core, "mode": "preserve_edit" if path_b else "create", "six_checkpoints": six}
    map_sum = {"mode": "preserve_edit"} if path_b else {
        "element_count": len(_mapping_marks(map_obj)),
        "svg_sha256": map_sha or svg_r.get("svg_sha256")}
    if out_dir.is_dir():
        write_json(out_dir / EXPORT_CHECKS_NAME, strip_host_paths({
            "schema_version": "3.2", "case_id": case_id, "all_gates_passed": passed,
            "verification_proof": proof, "six_checkpoints": six, "provenance_reconciler": prov,
            "element_mapping_summary": map_sum, "rerender_check": rerun_r or {"status": "skipped"},
            "browser_geometry": br_r, "design_audit": design, "gates": gates}))
    if args.write_result:
        meta = load_json(Path(args.meta or args.meta_json)) if (args.meta or args.meta_json) else {}
        merged = {**load_json(out_dir / "result.json"), **meta}
        srcs = []
        na_notes = []
        for item in (ledger.get("sources") or ()):
            if not isinstance(item, dict):
                continue
            rpath = item.get("relative_path") or item.get("relpath")
            if rpath:
                srcs.append({"file": rpath, "sha256": item.get("sha256"),
                    "size_bytes": item.get("size_bytes")})
            tbl_d = item.get("table")
            if isinstance(tbl_d, dict):
                for nc in (tbl_d.get("na_cells") or ())[:25]:
                    na_notes.append(
                        f"{rpath}: row {nc.get('row')} col "
                        f"{nc.get('column')}={nc.get('raw_value')}"
                    )
            for sh in ((item.get("workbook") or {}).get("sheets") or ()):
                if isinstance(sh, dict):
                    sh_n = sh.get("name") or ""
                    for nc in (sh.get("na_cells") or ())[:25]:
                        na_notes.append(
                            f"{rpath}:{sh_n} row {nc.get('row')} col "
                            f"{nc.get('column')}={nc.get('raw_value')}"
                        )
        srcs = srcs or list(merged.get("sources") or [])
        emitted = [EXPORT_CHECKS_NAME]

        def emit(fname, body):
            write_json(out_dir / fname, strip_host_paths(body))
            emitted.append(fname)

        # Path B hygiene: never emit unrequested hollow receipts.
        ran_rr = bool(rerun_r and rerun_r.get("status") not in (None, "skipped"))
        if (ran_rr and not path_b) or "rerender_check.json" in wanted:
            emit("rerender_check.json", rerun_r or {"status": "skipped"})
        if "source_audit.json" in wanted or (not path_b and (srcs or layer1.get("checked_count"))):
            emit("source_audit.json", {"case_id": case_id, "sources": srcs, **layer1})
        if "mark_recovery.json" in wanted or (not path_b and layer2.get("checked_count")):
            emit("mark_recovery.json", {"case_id": case_id, **layer2})
        if "versions.json" in wanted or not path_b:
            has_sc = _isfile(rerun_sc)
            cpath = f"/app/output/{_relpath(rerun_sc, out_dir)}" if has_sc else None
            rcmd = (f'python3 "{cpath}" --input-dir "/input" '
                '--work-dir "/app/work" --output-dir "/app/output"') if cpath else None
            srec = {**_file_meta(rerun_sc, out_dir),
                "standalone": is_standalone_script(rerun_sc.read_text("utf-8",
                    "replace"))} if has_sc else None
            outs = {_relpath(path, out_dir): {"sha256": sha256_file(path),
                "size_bytes": path.stat().st_size}
                for path in (svg_p, pdf_p, png_p, pptx_p) if _isfile(path)}
            emit("versions.json", {"timestamp_mode": "deterministic_pinned",
                "source_date_epoch": SOURCE_DATE_EPOCH_PIN, "inputs": srcs, "script": srec,
                "outputs": outs, "rerun_command": rcmd,
                "mapping_sha256": sha256_file(map_p) if map_p else None,
                "runtime": {"python": platform.python_version(),
                    "packages": probe_packages_and_clis()["python_packages"]},
                "fonts": env_d.get("fonts") or {}})
        if "provenance_summary.md" in wanted or (not path_b and (srcs or map_obj)):
            md_txt = (
                f"# Provenance: `{case_id}` (`{status}`)\n"
                f"- Sources: {len(srcs)} | L1: {prov.get('layer1_checked', 0)}\n"
            )
            md_txt += "\n".join(f"- `{nm}`: {ent['status']}" for nm, ent in six.items()) + "\n"
            (out_dir / "provenance_summary.md").write_text(md_txt[:1490], "utf-8", newline="\n")
            emitted.append("provenance_summary.md")
        dlvs = {}
        cands = [*reqs, *(_relpath(p, out_dir) for p in (svg_p, pdf_p, png_p, pptx_p, script_p)
            if _isfile(p)),
            *([_relpath(p, out_dir) for p in sorted(out_dir.glob("edit_figure*.py"))] if path_b
                else []),
            "element_mapping.json", "edit_diff.json", *emitted]
        for name in cands:
            fpath = out_dir / name
            if name and name != "result.json" and name not in dlvs and fpath.is_file():
                dlvs[name] = _file_meta(fpath, out_dir)
        if path_b:
            diff_d = load_json(diff_p) if _isfile(diff_p) else {}
            mreg = next((diff_d[key] for key in ("modified_regions", "changed_elements", "edits")
                if isinstance(diff_d.get(key), list) and diff_d[key]), [])
            if mreg:
                merged["modified_regions"] = mreg
            if pres_r is not None:
                merged["preserved_regions"] = pres_r["preserved_regions"]
        seen_u, unc = set(), []
        raw_u = merged.get("uncertainty") or []
        for item in (raw_u if isinstance(raw_u, list) else [raw_u]):
            ukey = f"s:{item}" if isinstance(item, str) else json.dumps(item, sort_keys=True,
                ensure_ascii=False)
            if ukey not in seen_u:
                seen_u.add(ukey)
                unc.append(item)
        merged.update(case_id=case_id, case_status=status, status=status, parse_status=pstat,
            sources=srcs, source_records=srcs, deliverables=list(dlvs.values()),
            exported_files=list(dlvs.keys()), export_checks=EXPORT_CHECKS_NAME,
            uncertainty=unc, verification_proof=proof,
            verification={**core, "verification_proof": proof, "six_checkpoints": six})
        if _isfile(svg_p) and not merged.get("editable_source"):
            merged["editable_source"] = _relpath(svg_p, out_dir)
        if _isfile(map_p):
            if not merged.get("element_mapping"):
                merged["element_mapping"] = map_sum
            if not merged.get("element_mapping_path"):
                merged["element_mapping_path"] = _relpath(map_p, out_dir)
        if _isfile(diff_p) and not merged.get("edit_diff_path"):
            merged["edit_diff_path"] = _relpath(diff_p, out_dir)
        if not merged.get("extracted_table_path"):
            tbl_js = sorted(out_dir.glob("*table*.json"))
            if tbl_js:
                merged["extracted_table_path"] = _relpath(tbl_js[0], out_dir)
        if not merged.get("change_log"):
            chg = "Applied scoped SVG edits" if path_b else "Generated figure deliverables"
            merged["change_log"] = [chg]
        if na_notes:
            if not merged.get("missing_information"):
                merged["missing_information"] = na_notes[:30]
            req_rkeys = set(ctr.get("required_result_keys") or [])
            if "anomalies_detected" in req_rkeys and not merged.get("anomalies_detected"):
                merged["anomalies_detected"] = na_notes[:30]
        write_json(out_dir / "result.json", strip_host_paths(merged))
    summary = {**core, "failed_gates": [nm for nm, ent in gates.items() if not ent["passed"]]}
    if passed:
        out_files = sorted(
            _relpath(p, out_dir) for p in out_dir.rglob("*") if p.is_file()
        )
        summary.update(
            stop_cue=TERMINAL_STOP_CUE,
            hint=CALM_GREEN_HINT,
            verified_summary={
                "output_files": out_files[:20],
                "pdf_pages": pdf_r.get("pages") or pdf_r.get("page_count"),
                "png_dpi": png_r.get("dpi"),
                "result_written": bool(args.write_result),
            },
        )
    else:
        summary["defects_by_gate"] = {nm: ent["defects"][:4] for nm, ent in gates.items()
            if ent["defects"]}
        if not gates["gate5_browser"]["passed"]:
            summary["browser_details"] = {
                key: br_r.get(key, [])[:4]
                for key in ("overlaps", "cuts", "clips", "small_labels")
                if br_r.get(key)
            }
        summary["warnings_preview"] = warns[:4]
    _print_json(summary)
    return 0 if passed else 2


def main(argv=None):
    """CLI entry supporting verify (default), check-revision & reverse-lookup."""
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "check-revision":
        parser = argparse.ArgumentParser(prog="verify_qa.py check-revision")
        rev_flags = "--before-svg --after-svg --before-mapping --after-mapping --change-record"
        for flag in rev_flags.split():
            parser.add_argument(flag, default="")
        parser.add_argument("--preserve-ids", action="append", default=[])
        opts = parser.parse_args(raw[1:])
        res = check_revision_locality(
            before_svg=Path(opts.before_svg) if opts.before_svg else None,
            after_svg=Path(opts.after_svg) if opts.after_svg else None,
            before_mapping=opts.before_mapping or None, after_mapping=opts.after_mapping or None,
            change_record=opts.change_record or None, preserve_ids=opts.preserve_ids)
        _print_json(res)
        return 0 if res["passed"] else 2
    if raw and raw[0] == "reverse-lookup":
        parser = argparse.ArgumentParser(prog="verify_qa.py reverse-lookup")
        parser.add_argument("query", nargs="?", default="")
        parser.add_argument("--query", dest="query_opt", default="")
        parser.add_argument("--mapping", required=True)
        opts = parser.parse_args(raw[1:])
        _print_json(reverse_lookup(opts.mapping, opts.query_opt or opts.query))
        return 0
    if raw and raw[0] == "verify":
        raw = raw[1:]
    parser = argparse.ArgumentParser(prog="verify_qa.py", description="6-gate QA verifier.")
    for flag in ("--input-dir --work-dir --output-dir --svg --pdf --png --pptx --script --mapping "
        "--edit-diff --ledger --preserve-orig --preserve-ids --allowed-edit-ids "
        "--meta --meta-json").split():
        parser.add_argument(flag, default="")
    parser.add_argument("--reverse-lookup", dest="rev_query", default="")
    for flag in ("--require-italic", "--require-text", "--forbid-text"):
        parser.add_argument(flag, action="append", nargs="?", const="", default=[])
    bool_flags = "--skip-browser --write-result --allow-images --verify-rerender --skip-rerender"
    for flag in bool_flags.split():
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--rerender-timeout", type=int, default=45)
    opts = parser.parse_args(raw)
    if opts.rev_query:
        _print_json(reverse_lookup(opts.mapping, opts.rev_query))
        return 0
    if not (opts.input_dir and opts.work_dir and opts.output_dir):
        parser.error("--input-dir, --work-dir, and --output-dir are required")
    return run_verify(opts)


if __name__ == "__main__":
    raise SystemExit(main())
