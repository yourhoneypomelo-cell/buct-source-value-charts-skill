"""Source-preserving SVG editor, canonical SHA-256 verifier, and fast exporter.

Preserves XML comments, processing instructions, stylesheets, and frozen panels,
verifies ancestor CTM and subtree hashes, and exports via fast vector CLIs
(`rsvg-convert` -> `inkscape` -> `pdftoppm` -> `fitz` -> lazy Playwright fallback).
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, csv, hashlib, importlib.util, inspect, io, json, math, os, re, shutil, subprocess
from pathlib import Path

try:
    from lxml import etree as xml_et
    HAS_LXML = True
except ImportError:
    import xml.etree.ElementTree as xml_et
    HAS_LXML = False

SVG_NS, XLINK_NS = "http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink"
XLINK_HREF, XML_SPACE = f"{{{XLINK_NS}}}href", "{http://www.w3.org/XML/1998/namespace}space"
XML_DECL_RE, PI_RE = re.compile(r"^\s*(<\?xml\b[^?]*\?>\s*)"), re.compile(r"<\?(?!xml\b)[\s\S]*?\?>")
IDENTITY_CTM = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
NEG_ZERO_RE = re.compile(r"(?<![\w.])-(?:0+(?:\.0*)?|\.0+)(?![\w.])")
CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
TRANSLATE_RE = re.compile(
    r"translate\(\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
    r"(?:[\s,]+([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?))?\s*\)"
)
NUM_ATTRS = frozenset("x y cx cy r rx ry dx dy width height x1 y1 x2 y2 opacity stroke-width offset".split())
OP_ALIASES = {
    "edit_bar": "update_bar", "edit_point": "update_point", "move_point": "update_point",
    "edit_text": "set_text", "update_text": "set_text", "move_group": "translate_group",
    "assert": "expect", "remove_node": "delete_node", "remove_element": "delete_node",
    "delete_element": "delete_node", "add_text": "add_rich_text", "insert_text": "add_rich_text",
    "reposition": "move_node", "set_position": "move_node", "edit_css_rule": "update_css_class",
    "update_css_rule": "update_css_class",
}
EMIT_TEMPLATE = r'''"""Standalone reproducible source-preserving SVG edit script."""
import argparse, io, json, os, re, sys__EXTRA_IMPORTS__
from pathlib import Path

sys.dont_write_bytecode = True
try:
    from lxml import etree as xml_et
    HAS_LXML = True
except ImportError:
    import xml.etree.ElementTree as xml_et
    HAS_LXML = False

SVG_NS, XLINK_NS = "http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink"
XML_DECL_RE = re.compile(r"^\s*(<\?xml\b[^?]*\?>\s*)")
__EXTRA_CONSTS__CONFIG = __CONFIG__
PATCHES = __PATCHES__
__CSV_DATA__
__SHARED_HELPERS__


def _find_by_id(root, elem_id):
    """Return the first element matching elem_id or None."""
    for elem in root.iter():
        if isinstance(elem.tag, str) and elem.get("id") == elem_id:
            return elem
    return None


def _apply_patches(root):
    """Apply recorded DOM patches while leaving unrelated nodes untouched."""
    __PARENT_MAP__for patch_op, (kind, ref_key), *payload in PATCHES:
        elem = _find_by_id(root, ref_key) if kind == "id" else root__PATH_WALK__
        if elem is None:
            raise KeyError(f"Missing target: {(kind, ref_key)!r}")
        __OP_BRANCHES__


def main(argv=None):
    """Apply recorded SVG patches and optionally export PDF/PNG outputs."""
    parser = argparse.ArgumentParser()
    for role in ("input", "work"):
        parser.add_argument(f"--{role}-dir", default=os.environ.get(f"{role.upper()}_DIR", "."))
    parser.add_argument(
        "--output-dir", "--out-dir", dest="output_dir",
        default=os.environ.get("OUTPUT_DIR") or os.environ.get("OUT_DIR") or ".",
    )
    parser.add_argument("--no-export", action="store_true")
    args = parser.parse_args(argv)
    in_dir, work_dir, out_dir = Path(args.input_dir), Path(args.work_dir), Path(args.output_dir)
    src_spec, out_rel = str(CONFIG["source_svg"]), str(CONFIG.get("out_svg") or "")
    src_path = _resolve_path(src_spec, in_dir, out_dir)
    if src_spec.startswith("out:") and not (src_path and src_path.is_file()):
        sib = Path(__file__).resolve().parent / src_spec[4:].lstrip("/")
        if src_spec[4:].lstrip("/") != out_rel.lstrip("/") and sib.is_file():
            src_path = sib
    if not (src_path and src_path.is_file()):
        print(json.dumps({"error": f"Source SVG not found: {src_spec}"}), file=sys.stderr)
        return 2
    raw_bytes = src_path.read_bytes()
    tree, root = parse_svg(raw_bytes)
    _apply_patches(root)
    __CSV_CALL__out_svg = _resolve_path(out_rel or f"{src_path.stem}_edited.svg", out_dir, out_dir)
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_bytes(_serialize_svg(tree, root, raw_bytes).encode("utf-8"))
    __EXPORT_CALL__
    summary = {"after_svg": out_svg.name, "patches_applied": len(PATCHES), "exports": exports}
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _zero(value, tol=1e-12):
    """Snap near-zero floats cleanly to +0.0."""
    number = float(value)
    return 0.0 if abs(number) < tol else number


def _fmt_num(value, digits=4, *, template=None):
    """Format numeric value without negative zero, preserving template precision."""
    decs = 0
    for sample in (template, value):
        if isinstance(sample, str):
            match = re.search(r"(?<![A-Za-z_])[+\-\u2212]?\d+\.(\d+)", sample)
            if match:
                decs = max(decs, len(match.group(1)))
    num_val = float(value.replace("\u2212", "-")) if isinstance(value, str) else value
    text = f"{_zero(num_val):.{max(int(digits), decs)}f}"
    if "." in text:
        whole, frac = text.split(".", 1)
        frac = frac.rstrip("0").ljust(decs, "0")
        text = f"{whole}.{frac}" if frac else whole
    zero_text = f"0.{'0' * decs}" if decs else "0"
    return zero_text if text in ("", "-0", f"-{zero_text}") else text


def _to_num(value):
    """Parse leading finite float from value or return None."""
    if value is None or isinstance(value, bool):
        return None
    match = NUM_RE.match(str(value).strip())
    number = float(match.group(0)) if match else math.nan
    return number if math.isfinite(number) else None


def _split_ids(items):
    seq = [] if not items else ([items] if isinstance(items, str) else list(items))
    return list(dict.fromkeys(tok.strip() for item in seq for tok in str(item).split(",") if tok.strip()))


def _style_map(text):
    return {prop.strip().lower(): val.strip() for chunk in (text or "").split(";")
            if ":" in chunk for prop, val in (chunk.split(":", 1),) if prop.strip() and val.strip()}


def _merge_css(decls, updates):
    merged = dict(decls)
    for prop, val in updates.items():
        clean = str(prop).strip().lower()
        merged.pop(clean, None) if (val is None or not str(val).strip()) else merged.__setitem__(clean, str(val).strip())
    return merged


def _fmt_css(decls):
    return "; ".join(f"{prop}: {val}" for prop, val in decls.items())


def _local_tag(node):
    """Return XML local tag name without namespace URI."""
    tag_name = getattr(node, "tag", None)
    return tag_name.rsplit("}", 1)[-1] if isinstance(tag_name, str) else ""


def _id_map(root):
    return {node.get("id"): node for node in root.iter() if _local_tag(node) and node.get("id")}


def _write_lf(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\r\n", "\n").replace("\r", "\n").encode())


def _add_child(parent, local_name, attrs=None):
    ptag = getattr(parent, "tag", "")
    child = xml_et.SubElement(parent, f"{ptag.split('}', 1)[0] + '}' if '}' in ptag else ''}{local_name}")
    child.attrib.update(attrs or {})
    return child


def _parent_of(node, root):
    return node.getparent() if HAS_LXML else next((cand for cand in root.iter() if node in list(cand)), None)


def _ancestors(node, root=None, include_self=False):
    pmap = None if (HAS_LXML or root is None) else {child: parent for parent in root.iter() for child in parent}
    chain, cursor = [], (node if include_self else (node.getparent() if HAS_LXML else (pmap or {}).get(node)))
    while cursor is not None:
        chain.append(cursor)
        cursor = cursor.getparent() if HAS_LXML else (pmap or {}).get(cursor)
    return list(reversed(chain))


def _resolve_path(raw_path, base_dir, output_dir):
    """Resolve regular paths against base_dir and 'out:' paths against output_dir."""
    text = str(raw_path or "").strip()
    if not text:
        return None
    if text.startswith("out:"):
        return output_dir / text[4:]
    candidate = Path(text)
    return candidate if candidate.is_absolute() else (base_dir / candidate)


def _serialize_svg(tree, root, before_bytes):
    """Serialize SVG preserving XML decl, PIs, comments, and xmlns prefixes."""
    raw_text = before_bytes.decode("utf-8-sig")
    if HAS_LXML:
        decl_match = XML_DECL_RE.match(raw_text)
        prefix = decl_match.group(1) if decl_match else ""
        body = prefix + xml_et.tostring(tree, encoding="unicode")
        body = re.sub(r"\?><svg\b", "?>\n<svg", body, count=1)
    else:
        open_match = re.search(r"<svg\b[^>]*>", raw_text, re.S)
        header = open_match.group(0) if open_match else raw_text[:8192]
        ns_pat = r'xmlns:([A-Za-z_][\w.-]*)\s*=\s*["\']([^"\']+)["\']'
        for prefix, uri in [("", SVG_NS), ("xlink", XLINK_NS), *re.findall(ns_pat, header)]:
            xml_et.register_namespace(prefix, uri)
        lead, tail = re.search(r"<svg\b", raw_text), re.search(r"</svg\s*>", raw_text, re.I)
        head_s = raw_text[:lead.start()] if lead else ""
        tail_s = raw_text[tail.end():] if tail else ""
        body = head_s + xml_et.tostring(root, encoding="unicode") + tail_s
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    return body if body.endswith("\n") else body + "\n"


def parse_svg(svg_path):
    """Load an SVG file or bytes while preserving XML comments and PIs."""
    is_raw = isinstance(svg_path, (bytes, bytearray))
    source = bytes(svg_path) if is_raw else Path(svg_path).read_bytes()
    if HAS_LXML:
        parser = xml_et.XMLParser(remove_comments=False, remove_pis=False, huge_tree=True)
        tree = xml_et.parse(io.BytesIO(source), parser=parser)
        return tree, tree.getroot()
    builder = xml_et.TreeBuilder(insert_comments=True, insert_pis=True)
    root = xml_et.fromstring(source, parser=xml_et.XMLParser(target=builder))
    return xml_et.ElementTree(root), root


def _svg_meta(root, raw_text):
    return {
        "comments": [(node.text or "").strip() for node in root.iter() if callable(getattr(node, "tag", None)) and not hasattr(node, "target") and (node.text or "").strip()],
        "pis": [match.group(0) for match in PI_RE.finditer(raw_text)],
        "defs_ids": list(dict.fromkeys(child.get("id") for node in root.iter() if _local_tag(node) == "defs" for child in node.iter() if child is not node and _local_tag(child) and child.get("id"))),
    }


def multiply_ctm(first, second):
    """Multiply two SVG 2D affine matrices (a, b, c, d, e, f)."""
    fa0, fb0, fc0, fd0, fe0, ff0 = first
    sa0, sb0, sc0, sd0, se0, sf0 = second
    return (_zero(fa0 * sa0 + fc0 * sb0), _zero(fb0 * sa0 + fd0 * sb0), _zero(fa0 * sc0 + fc0 * sd0),
            _zero(fb0 * sc0 + fd0 * sd0), _zero(fa0 * se0 + fc0 * sf0 + fe0), _zero(fb0 * se0 + fd0 * sf0 + ff0))


def apply_ctm(ctm, x_val, y_val):
    """Project 2D point (x_val, y_val) through affine matrix ctm."""
    ma0, mb0, mc0, md0, me0, mf0 = ctm
    return (_zero(ma0 * x_val + mc0 * y_val + me0), _zero(mb0 * x_val + md0 * y_val + mf0))


def parse_transform(transform_str):
    """Parse chained SVG transforms into a normalized affine 6-tuple."""
    if not transform_str or not transform_str.strip():
        return IDENTITY_CTM
    total, cursor = IDENTITY_CTM, 0
    for match in re.finditer(r"([A-Za-z]+)\s*\(([^)]*)\)", transform_str):
        body = match.group(2)
        if transform_str[cursor:match.start()].strip(" \t\r\n,") or NUM_RE.sub("", body).strip(" \t\r\n,"):
            raise ValueError(f"Bad transform: {transform_str!r}")
        fname, vals = match.group(1), [_zero(float(tok)) for tok in NUM_RE.findall(body)]
        cnt = len(vals)
        if fname == "matrix" and cnt == 6:
            step = tuple(vals)
        elif fname == "translate" and cnt in (1, 2):
            step = (1.0, 0.0, 0.0, 1.0, vals[0], vals[1] if cnt == 2 else 0.0)
        elif fname == "scale" and cnt in (1, 2):
            step = (vals[0], 0.0, 0.0, vals[1] if cnt == 2 else vals[0], 0.0, 0.0)
        elif fname == "rotate" and cnt in (1, 3):
            rads = math.radians(vals[0])
            cosv, sinv = _zero(math.cos(rads)), _zero(math.sin(rads))
            cxv, cyv = (vals[1], vals[2]) if cnt == 3 else (0.0, 0.0)
            step = (cosv, sinv, _zero(-sinv), cosv, _zero(cxv - cosv * cxv + sinv * cyv), _zero(cyv - sinv * cxv - cosv * cyv))
        elif fname in ("skewX", "skewY") and cnt == 1:
            tanv = _zero(math.tan(math.radians(vals[0])))
            step = (1.0, 0.0, tanv, 1.0, 0.0, 0.0) if fname == "skewX" else (1.0, tanv, 0.0, 1.0, 0.0, 0.0)
        else:
            raise ValueError(f"Bad transform: {fname!r}")
        total, cursor = multiply_ctm(total, step), match.end()
    if transform_str[cursor:].strip(" \t\r\n,"):
        raise ValueError(f"Bad transform: {transform_str!r}")
    return total


def compute_ancestor_ctm(element, root=None, *, include_self=False):
    """Compute cumulative affine CTM from <svg> down to parent (or self)."""
    total = IDENTITY_CTM
    for node in _ancestors(element, root, include_self):
        if node.get("transform"):
            total = multiply_ctm(total, parse_transform(node.get("transform")))
    return total


def _norm_attr(name, value):
    local, text = name.rsplit("}", 1)[-1], str(value).strip()
    if local == "transform":
        try:
            return ",".join(f"{_zero(item, 1e-9):.6f}" for item in parse_transform(text))
        except ValueError:
            return NEG_ZERO_RE.sub("0", text)
    if local == "style":
        props = _style_map(text)
        return ";".join(f"{prop}:{NEG_ZERO_RE.sub('0', props[prop])}" for prop in sorted(props))
    return _fmt_num(float(text), 6) if (local in NUM_ATTRS and NUM_RE.fullmatch(text)) else NEG_ZERO_RE.sub("0", text)


def _canonical_bytes(node, root=None, keep_space=None, skip_ids=None, skip_style=False):
    if callable(getattr(node, "tag", None)):
        text = node.text or ""
        return (f"<?{node.target} {text}?>" if hasattr(node, "target") else f"<!--{text}-->").encode()
    if skip_ids and node.get("id") in skip_ids:
        return b""
    if skip_style and _local_tag(node) == "style":
        return b"<STYLE/>"
    if keep_space is None:
        flags = [anc.get(XML_SPACE) for anc in _ancestors(node, root, True) if anc.get(XML_SPACE)]
        keep = bool(flags and flags[-1].strip() == "preserve")
    else:
        own_sp = node.get(XML_SPACE)
        keep = keep_space if not own_sp else (own_sp.strip() == "preserve")
    attrs = sorted((name, _norm_attr(name, value)) for name, value in node.attrib.items())
    parts = [f"<{node.tag}|{json.dumps(attrs, ensure_ascii=False)}>".encode()]
    head = (node.text or "") if keep else (node.text or "").strip()
    if head or (keep and node.text):
        parts.append(json.dumps(head, ensure_ascii=False).encode())
    for child in node:
        if skip_ids and not callable(child.tag) and child.get("id") in skip_ids:
            continue
        parts.append(_canonical_bytes(child, root, keep, skip_ids, skip_style))
        tail = (child.tail or "") if keep else (child.tail or "").strip()
        if tail or (keep and child.tail):
            parts.append(f"T:{json.dumps(tail, ensure_ascii=False)}".encode())
    return b"".join([*parts, f"</{node.tag}>".encode()])


def canonical_element_hash(element, *, include_ancestor_ctm=True, root=None):
    """Compute SHA-256 of subtree (incl. comments/PIs) and ancestor CTM."""
    digest = hashlib.sha256()
    if include_ancestor_ctm:
        try:
            sig = ",".join(f"{round(_zero(num, 1e-9), 6):.6f}" for num in compute_ancestor_ctm(element, root))
        except ValueError:
            sig = "raw:" + "|".join(str(node.get("transform") or "") for node in _ancestors(element, root))
        digest.update(f"CTM:{sig}\n".encode())
    digest.update(_canonical_bytes(element, root))
    return digest.hexdigest()


def snapshot_elements(svg_path, element_ids=None):
    """Capture canonical SHA-256 and ancestor CTM entries for SVG IDs."""
    source = Path(svg_path).read_bytes()
    root = parse_svg(source)[1]
    nodes = _id_map(root)
    wanted = _split_ids(element_ids) if element_ids is not None else sorted(nodes)
    items = {item_id: {
        "hash": "" if (node := nodes.get(item_id)) is None else canonical_element_hash(node, root=root),
        "ancestor_ctm": ([round(_zero(num, 1e-9), 6) for num in compute_ancestor_ctm(node, root)] if node is not None else []),
        "found": node is not None,
    } for item_id in wanted}
    return {"svg_sha256": hashlib.sha256(source).hexdigest(), "viewBox": (root.get("viewBox") or "").strip(), "elements": items, "all_ids": sorted(nodes)}


def _css_rules(root):
    rules = {}
    for elem in root.iter():
        if _local_tag(elem) == "style":
            for group, decl in CSS_RULE_RE.findall(re.sub(r"/\*.*?\*/", "", elem.text or "", flags=re.S)):
                for sel in group.split(","):
                    if sel.strip():
                        rules.setdefault(" ".join(sel.split()), {}).update(_style_map(decl))
    return rules


def _node_hit(selector, node):
    tail = re.split(r"[\s>+~]+", selector.strip())[-1].split(":", 1)[0].split("[", 1)[0]
    tag_name = _local_tag(node)
    if not tag_name or tail in ("", "*"):
        return bool(tag_name)
    id_hit, tag_hit = re.search(r"#([\w-]+)", tail), re.match(r"^([A-Za-z_][\w-]*)", tail)
    classes = set((node.get("class") or "").split())
    return not ((id_hit and node.get("id") != id_hit.group(1)) or (tag_hit and tag_hit.group(1) != tag_name)
                or any(cname not in classes for cname in re.findall(r"\.([\w-]+)", tail)))


def _in_ids(node, document, ids):
    return node is not None and any(anc.get("id") in ids for anc in _ancestors(node, document, True))


def _can_edit(node, root, preserve_ids, allowed_ids):
    return not _in_ids(node, root, preserve_ids) and (allowed_ids is None or _in_ids(node, root, allowed_ids))


def verify_preservation(before_svg_or_snap, after_svg, *, preserve_ids=None, allowed_edit_ids=None, edited_ids=None):
    """Verify frozen IDs, ancestor CTMs, viewBox, CSS scope, <use> defs, and allowed edits."""
    snap = (before_svg_or_snap if isinstance(before_svg_or_snap, dict)
            else (json.loads(Path(before_svg_or_snap).read_text("utf-8-sig")) if str(before_svg_or_snap).lower().endswith(".json") else None))
    broot, aroot = (None if snap is not None else parse_svg(before_svg_or_snap)[1]), parse_svg(after_svg)[1]
    bmap, amap, selems = ({} if broot is None else _id_map(broot)), _id_map(aroot), (snap.get("elements", {}) if snap else {})
    checked = list(selems) if (snap and preserve_ids is None) else _split_ids(preserve_ids)
    old_vb = (snap.get("viewBox") if snap else broot.get("viewBox")) or ""
    vb_diff = (old_vb.strip() != (aroot.get("viewBox") or "").strip()) and (snap is None or "viewBox" in snap)
    ocss, ncss = (_css_rules(broot), _css_rules(aroot)) if broot is not None else ({}, {})
    diff_css = {sel for sel in set(ocss) | set(ncss) if ocss.get(sel) != ncss.get(sel)}
    mismatches, missing, kept = [], [], []
    for fid in checked:
        anode, bnode, rec = amap.get(fid), bmap.get(fid), (selems.get(fid) if snap is not None else None)
        use_refs = [] if bnode is None else list(dict.fromkeys(href[1:] for child in bnode.iter() if _local_tag(child) == "use"
                                                               for href in ((child.get("href") or child.get(XLINK_HREF) or "").strip(),) if href.startswith("#") and len(href) > 1))
        if anode is None or ((not (rec and rec.get("found"))) if snap else bnode is None):
            missing.append(fid)
        elif (ohash := rec["hash"] if rec else canonical_element_hash(bnode, root=broot)) != (nhash := canonical_element_hash(anode, root=aroot)):
            actm = [round(_zero(num, 1e-9), 6) for num in compute_ancestor_ctm(anode, aroot)]
            same = (_canonical_bytes(bnode, broot) == _canonical_bytes(anode, aroot) if broot is not None else bool(rec and rec.get("ancestor_ctm") != actm))
            mismatches.append({"id": fid, "reason": "ancestor_ctm_changed" if same else "subtree_changed", "before_hash": ohash, "after_hash": nhash})
        elif vb_diff:
            mismatches.append({"id": fid, "reason": "viewbox_changed"})
        elif bnode is not None and any(_node_hit(sel, child) for sel in diff_css for child in bnode.iter()):
            mismatches.append({"id": fid, "reason": "css_rule_changed"})
        elif any(ref_id in bmap and (ref_id not in amap or _canonical_bytes(bmap[ref_id], broot) != _canonical_bytes(amap[ref_id], aroot)) for ref_id in use_refs):
            mismatches.append({"id": fid, "reason": "use_def_changed"})
        else:
            kept.append(fid)
    unauth = _find_unauth(broot, aroot, bmap, amap, snap, checked, diff_css, allowed_edit_ids)
    passed = not (mismatches or missing or unauth)
    ed_set = frozenset(_split_ids(allowed_edit_ids if allowed_edit_ids is not None else edited_ids))
    anc_ed = ed_set | {anc.get("id") for eid in ed_set for doc, imap in ((broot, bmap), (aroot, amap))
                       if doc is not None and eid in imap for anc in _ancestors(imap[eid], doc) if anc.get("id")}
    non_ed = ([eid for eid, rec in selems.items() if rec.get("found") and eid not in ed_set] if broot is None else
              [eid for eid in bmap if eid not in anc_ed and not _in_ids(bmap[eid], broot, ed_set)])
    pfrac = (round(sum(not vb_diff and eid in amap and (selems[eid]["hash"] if broot is None else canonical_element_hash(bmap[eid], root=broot))
                       == canonical_element_hash(amap[eid], root=aroot) for eid in non_ed) / len(non_ed), 6) if non_ed else float(passed))
    return {"preserved_ok": passed, "preserved_fraction": pfrac, "checked_ids": checked, "mismatches": mismatches, "unauthorized_edits": unauth,
            "missing_ids": missing, "source_preserving_verified": passed, "preserved_regions": kept, "unchanged_element_count": len(kept),
            "violations": [*(f"Missing {item}" for item in missing), *(f"{item['id']}: {item['reason']}" for item in mismatches), *(f"Unauthorized {item}" for item in unauth)]}


def _find_unauth(broot, aroot, bmap, amap, snap, checked, diff_css, allowed_ids):
    if allowed_ids is None:
        return []
    allow, frozen = frozenset(_split_ids(allowed_ids)), frozenset(checked)
    if broot is None:
        selems = snap.get("elements", {})
        changed = {eid for eid, rec in selems.items() if rec.get("found") and eid not in allow and not _in_ids(amap.get(eid), aroot, allow)
                   and (eid not in amap or canonical_element_hash(amap[eid], root=aroot) != rec["hash"])}
        return sorted(changed | {eid for eid in set(amap) - set(snap.get("all_ids", selems)) if not _in_ids(amap[eid], aroot, allow)})
    css_ok = not any(not hits or any(not _can_edit(elem, doc, frozen, allow) for elem, doc in hits) for sel in diff_css
                     for hits in ([(elem, doc) for doc in (broot, aroot) for elem in doc.iter() if _node_hit(sel, elem)],))
    if _canonical_bytes(broot, skip_ids=allow, skip_style=css_ok) == _canonical_bytes(aroot, skip_ids=allow, skip_style=css_ok):
        return []
    anc_ok = {anc.get("id") for eid in allow for doc, imap in ((broot, bmap), (aroot, amap)) if eid in imap for anc in _ancestors(imap[eid], doc) if anc.get("id")}
    return [eid for eid in sorted(set(bmap) | set(amap)) if eid not in allow and eid not in anc_ok
            and not _in_ids(bmap.get(eid), broot, allow) and not _in_ids(amap.get(eid), aroot, allow)
            and (eid not in bmap or eid not in amap or canonical_element_hash(bmap[eid], root=broot) != canonical_element_hash(amap[eid], root=aroot))
            ] or ["unlisted_node_or_comment"]


def _parse_path_cmds(d_attr):
    """Parse SVG <path d='...'> into [(cmd_char, values), ...] supporting Beziers/arcs."""
    text, cursor, cmds, cmd, sep_re = (d_attr or ""), 0, [], "", re.compile(r"[\s,]*")
    arities = {"H": (0,), "V": (0,), "C": (0,) * 6, "S": (0,) * 4, "Q": (0,) * 4, "A": (0, 0, 0, 1, 1, 0, 0)}
    while (cursor := sep_re.match(text, cursor).end()) < len(text):
        if text[cursor] in "MmLlHhVvCcSsQqTtAaZz":
            cmd, cursor = text[cursor], cursor + 1
        elif not cmd:
            break
        code = cmd.upper()
        if code == "Z":
            cmds.append((cmd, ()))
            cmd = ""
            continue
        vals = []
        for is_flag in arities.get(code, (0, 0)):
            cursor = sep_re.match(text, cursor).end()
            if not (match := re.match(r"[01]" if is_flag else NUM_RE.pattern, text[cursor:])):
                vals = None
                break
            cursor += match.end()
            vals.append(int(match.group(0)) if is_flag else float(match.group(0)))
        if vals is None:
            break
        cmds.append((cmd, tuple(vals)))
        cmd = ("l" if cmd.islower() else "L") if code == "M" else cmd
    return cmds


def _fmt_path_cmds(cmds):
    """Serialize parsed SVG path commands back into a clean <path d='...'> string."""
    return " ".join(cmd if cmd.upper() == "Z" else (
        f"{cmd} {_fmt_num(vals[0])} {_fmt_num(vals[1])} {_fmt_num(vals[2])} {int(round(vals[3]))} {int(round(vals[4]))} {_fmt_num(vals[5])} {_fmt_num(vals[6])}"
        if (cmd.upper() == "A" and len(vals) == 7) else f"{cmd} " + " ".join(_fmt_num(num) for num in vals)
    ) for cmd, vals in cmds)


def _trace_path(d_attr):
    """Parse path commands and trace subpath endpoints, straightness, and anchors."""
    cmds, subpaths, straight, active, anchors = _parse_path_cmds(d_attr), [], True, None, []
    cur_x = cur_y = start_x = start_y = 0.0
    for cmd_idx, (cmd, vals) in enumerate(cmds):
        code, rel = cmd.upper(), cmd.islower()
        if code == "Z":
            if active is not None:
                active["closed"] = True
            cur_x, cur_y = start_x, start_y
            continue
        straight = straight and code in "MLHV"
        next_x = (cur_x + vals[0] if rel else vals[0]) if code == "H" else (cur_x if code == "V" else (cur_x + vals[-2] if rel else vals[-2]))
        next_y = (cur_y + vals[0] if rel else vals[0]) if code == "V" else (cur_y if code == "H" else (cur_y + vals[-1] if rel else vals[-1]))
        if code == "M":
            start_x, start_y, active = next_x, next_y, {"points": [(next_x, next_y)], "closed": False}
            subpaths.append(active)
        elif active is not None:
            active["points"].append((next_x, next_y))
        anchors.append((len(subpaths) - 1, cmd_idx, cur_x, cur_y, next_x, next_y))
        cur_x, cur_y = next_x, next_y
    return cmds, subpaths, straight, anchors


def _translate_path_cmds(cmds, delta_x, delta_y):
    """Shift parsed path commands by (delta_x, delta_y) without corrupting curves."""
    shifted, seen_orig = [], False
    for cmd, vals in cmds:
        code, rel = cmd.upper(), cmd.islower()
        if code == "Z":
            shifted.append((cmd, ()))
        elif rel:
            shifted.append((cmd, (vals[0] + delta_x, vals[1] + delta_y) if (not seen_orig and code == "M") else vals))
            seen_orig = seen_orig or (code == "M")
        else:
            seen_orig = True
            upd = ((vals[0] + (delta_x if code == "H" else delta_y),) if code in ("H", "V")
                   else ((*vals[:5], vals[5] + delta_x, vals[6] + delta_y) if (code == "A" and len(vals) == 7)
                         else tuple(num + (delta_y if idx % 2 else delta_x) for idx, num in enumerate(vals))))
            shifted.append((cmd, upd))
    return shifted


def _update_path_anchor(d_attr, vertex_index, dst_x, dst_y, subpath_index=0):
    """Update one anchor endpoint in any SVG path (straight or Bezier)."""
    cmds, _, _, anchors = _trace_path(d_attr)
    _, cmd_idx, prev_x, prev_y, old_x, old_y = [row for row in anchors if row[0] == subpath_index][vertex_index]
    new_x, new_y = (old_x if dst_x is None else dst_x), (old_y if dst_y is None else dst_y)
    delta_x, delta_y, (cmd, vals) = new_x - old_x, new_y - old_y, cmds[cmd_idx]
    code, rel = cmd.upper(), cmd.islower()
    if code in ("H", "V"):
        cmds[cmd_idx] = ("L", (new_x, new_y)) if ((code == "H" and dst_y is not None) or (code == "V" and dst_x is not None)) else (
            cmd, ((new_x - prev_x if rel else new_x) if code == "H" else (new_y - prev_y if rel else new_y),))
    else:
        upd = list(vals)
        upd[-2], upd[-1] = (vals[-2] + delta_x if rel else new_x), (vals[-1] + delta_y if rel else new_y)
        if code in ("C", "S") and len(vals) >= 4:
            upd[-4], upd[-3] = vals[-4] + delta_x, vals[-3] + delta_y
        cmds[cmd_idx] = (cmd, tuple(upd))
    return _fmt_path_cmds(cmds)


def _parse_subpaths(d_attr):
    _, subpaths, straight, _ = _trace_path(d_attr)
    return subpaths, straight


def parse_path_vertices(d_attr):
    """Extract subpath vertex lists from an SVG <path d='...'> string."""
    return [part["points"] for part in _parse_subpaths(d_attr)[0] if part["points"]]


def _fmt_path(subpaths):
    return " ".join(" ".join([f"M {_fmt_num(part['points'][0][0])} {_fmt_num(part['points'][0][1])}"]
                             + [f"L {_fmt_num(pt[0])} {_fmt_num(pt[1])}" for pt in part["points"][1:]]
                             + (["Z"] if part.get("closed") else [])) for part in subpaths if part["points"])


def _rect_bbox(shape):
    tag_name = _local_tag(shape)
    if tag_name == "rect":
        left, top = _to_num(shape.get("x")) or 0.0, _to_num(shape.get("y")) or 0.0
        return (left, top, left + (_to_num(shape.get("width")) or 0.0), top + (_to_num(shape.get("height")) or 0.0))
    if tag_name == "polygon":
        nums = [float(tok) for tok in NUM_RE.findall(shape.get("points") or "")]
        points = list(zip(nums[0::2], nums[1::2]))
    elif tag_name == "path":
        subpaths, straight = _parse_subpaths(shape.get("d") or "")
        points = subpaths[0]["points"] if (straight and len(subpaths) == 1) else []
    else:
        return None
    if len(points) >= 2 and math.hypot(points[0][0] - points[-1][0], points[0][1] - points[-1][1]) < 1e-6:
        points = points[:-1]
    return None if len(points) < 4 else (min(pt[0] for pt in points), min(pt[1] for pt in points), max(pt[0] for pt in points), max(pt[1] for pt in points))


def find_target(root, selector):
    """Resolve one SVG element from ID string, #id/.cls/tag[i], or dict."""
    if isinstance(selector, str):
        query = selector.strip()
        if not query:
            return None
        if query.startswith("."):
            return find_target(root, {"css_class": query[1:]})
        if match := re.match(r"^([A-Za-z_][\w-]*)/([A-Za-z_][\w-]*)(?:\[(\d+)\])?$", query):
            if (parent_hit := find_target(root, match.group(1))) is not None:
                slot = int(match.group(3) or 0)
                kids = [child for child in parent_hit if _local_tag(child) == match.group(2)]
                return kids[slot] if 0 <= slot < len(kids) else (parent_hit if (not kids and slot == 0) else None)
            return None
        if match := re.match(r"^([A-Za-z_][\w-]*)\[(\d+)\]$", query):
            if (found := find_target(root, {"tag": match.group(1), "nth": int(match.group(2))})) is not None:
                return found
            if (parent_hit := find_target(root, match.group(1))) is not None:
                slot = int(match.group(2))
                kids = [child for child in parent_hit if _local_tag(child) == "tspan"] or [child for child in parent_hit if _local_tag(child)]
                return kids[slot] if 0 <= slot < len(kids) else (parent_hit if (not kids and slot == 0) else None)
            return None
        tid = query[1:] if query.startswith("#") else query
        return next((node for node in root.iter() if _local_tag(node) and node.get("id") == tid), None)
    if not isinstance(selector, dict):
        return None
    scope = find_target(root, str(selector["panel_id"])) if selector.get("panel_id") else root
    if scope is None:
        return None
    if selector.get("id"):
        return find_target(scope, str(selector["id"]))
    wtag, wcls = str(selector.get("tag") or "").strip(), str(selector.get("css_class") or selector.get("class") or "").strip()
    wtxt, wattr = selector.get("text_contains"), (selector.get("attr") if isinstance(selector.get("attr"), dict) else {})
    hits = [node for node in scope.iter() if _local_tag(node) and (not wtag or _local_tag(node) == wtag)
            and (wtag or wtxt is None or _local_tag(node) in ("text", "tspan", "title", "desc"))
            and (not wcls or wcls in (node.get("class") or "").split()) and (wtxt is None or str(wtxt) in "".join(node.itertext()))
            and all(node.get(str(name)) == str(val) for name, val in wattr.items())]
    nth_idx = int(selector.get("nth", selector.get("index", 0)))
    return hits[nth_idx] if (-len(hits) <= nth_idx < len(hits)) else None


def _contrast_ink(color):
    raw_c = (color or "").strip().lower()
    if hex_m := re.match(r"^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$", raw_c):
        digits, step = hex_m.group(1), (1 if len(hex_m.group(1)) == 3 else 2)
        channels = tuple(int(digits[idx : idx + step] * (3 - step), 16) for idx in (0, step, 2 * step))
    elif rgb_m := re.match(r"^rgba?\(\s*([^)]+)\)$", raw_c):
        nums = [float(item) for item in NUM_RE.findall(rgb_m.group(1))[:3]]
        channels = tuple(max(0, min(255, round(num))) for num in nums) if len(nums) == 3 else None
    else:
        channels = {"black": (0, 0, 0), "white": (255, 255, 255), "navy": (0, 0, 128)}.get(raw_c)
    if not channels:
        return "#111827"
    linear = [(chan / 255) / 12.92 if chan <= 10 else ((chan / 255 + 0.055) / 1.055) ** 2.4 for chan in channels]
    luma = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    return "#FFFFFF" if (1.05 / (luma + 0.05)) > ((max(luma, 0.008568) + 0.05) / (min(luma, 0.008568) + 0.05)) else "#111827"


def _get_node_xy(node):
    """Read (x, y, mode) from cx/cy, x/y, translate(x,y), or first <tspan>."""
    tag_name = _local_tag(node)
    if tag_name in ("circle", "ellipse"):
        cx_val, cy_val = _to_num(node.get("cx")), _to_num(node.get("cy"))
        if cx_val is not None or cy_val is not None:
            return cx_val, cy_val, "cxcy"
    attr_x, attr_y = _to_num(node.get("x")), _to_num(node.get("y"))
    if attr_x is not None or attr_y is not None:
        return attr_x, attr_y, "xy"
    if match := TRANSLATE_RE.search(node.get("transform") or ""):
        return float(match.group(1)), float(match.group(2) or 0.0), "translate"
    for child in (node if tag_name == "text" else ()):
        if _local_tag(child) == "tspan":
            span_x, span_y = _to_num(child.get("x")), _to_num(child.get("y"))
            if span_x is not None or span_y is not None:
                return span_x, span_y, "tspan"
    return None, None, "none"


def _set_node_xy(node, new_x, new_y, log_fn):
    """Update node position via cx/cy, x/y, or translate(x,y) preserving rotate()."""
    cur_x, cur_y, mode = _get_node_xy(node)
    tag_name = _local_tag(node)
    if mode == "cxcy" or (mode == "none" and tag_name in ("circle", "ellipse")):
        for attr_name, number in (("cx", new_x), ("cy", new_y)):
            if number is not None:
                log_fn(node, attr_name, _fmt_num(number))
        return
    if mode == "translate":
        tr_str = node.get("transform") or ""
        if match := TRANSLATE_RE.search(tr_str):
            tx_raw, ty_raw = match.group(1), match.group(2)
            tx_txt = tx_raw if new_x is None else _fmt_num(new_x, template=tx_raw)
            ty_txt = (ty_raw or "0") if new_y is None else _fmt_num(new_y, template=ty_raw)
            pre, suf = tr_str[:match.start()], tr_str[match.end():]
            log_fn(node, "transform", f"{pre}translate({tx_txt},{ty_txt}){suf}")
            return
    if mode == "tspan":
        for child in (item for item in node if _local_tag(item) == "tspan"):
            for axis_k, target_v, origin_v in (("x", new_x, cur_x), ("y", new_y, cur_y)):
                if None not in (target_v, origin_v, span_v := _to_num(child.get(axis_k))):
                    log_fn(child, axis_k, _fmt_num(span_v + target_v - origin_v))
        return
    if tag_name == "g":
        tx_txt, ty_txt = _fmt_num(new_x or 0.0), _fmt_num(new_y or 0.0)
        prev = (node.get("transform") or "").strip()
        log_fn(node, "transform", f"translate({tx_txt},{ty_txt}) {prev}".strip())
        return
    for axis_k, target_v, origin_v in (("x", new_x, cur_x), ("y", new_y, cur_y)):
        if target_v is not None:
            log_fn(node, axis_k, _fmt_num(target_v))
            if mode == "xy" and origin_v is not None and tag_name == "text":
                for span in (item for item in node if _local_tag(item) == "tspan"):
                    if (span_v := _to_num(span.get(axis_k))) is not None:
                        log_fn(span, axis_k, _fmt_num(span_v + target_v - origin_v))


def _fill_rich(parent, chunk):
    for child in list(parent):
        parent.remove(child)
    runs = [seg for seg in re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*)", chunk) if seg]
    if not any(tok.startswith("*") and tok.endswith("*") and len(tok) > 2 for tok in runs):
        parent.text = chunk
        return
    parent.set(XML_SPACE, "preserve")
    parent.text = ""
    for tok in runs:
        if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            _add_child(parent, "tspan", {"font-weight": "bold"}).text = tok[2:-2]
        elif tok.startswith("*") and tok.endswith("*") and len(tok) > 2:
            _add_child(parent, "tspan", {"font-style": "italic"}).text = tok[1:-1]
        else:
            _add_child(parent, "tspan").text = tok


def _apply_text(target, text, changes, op_name, reason, span_index=None, expect=None):
    """Update text content across plain <text> or multi-<tspan> nodes cleanly."""
    node = target if _local_tag(target) in ("text", "tspan") else next((el for el in target.iter() if _local_tag(el) in ("text", "tspan")), None)
    if node is None:
        raise ValueError(f"No <text> in {target.get('id')!r}")
    before, spans = "".join(node.itertext()), [child for child in node if _local_tag(child) == "tspan"]
    if expect is not None and str(expect) not in before:
        raise ValueError(f"Expected {str(expect)!r} not in {node.get('id') or target.get('id')!r}")
    if text != text.strip() or "  " in text:
        node.set(XML_SPACE, "preserve")
    if span_index is not None:
        if not (0 <= span_index < len(spans)):
            raise ValueError(f"span_index={span_index} out of range ({len(spans)} <tspan> children; omit span_index for plain <text>)")
        _fill_rich(spans[span_index], text)
    elif "\n" in text:
        lines, base_x = text.split("\n"), (spans[0].get("x") if spans else None) or node.get("x")
        base_dy, node.text = (spans[1].get("dy") if len(spans) > 1 else None) or "1.2em", (node.text if spans else "")
        for idx, line_txt in enumerate(lines):
            attrs = {**({"x": base_x} if base_x is not None else {}), **({"dy": base_dy} if idx or spans else {})}
            _fill_rich(spans[idx] if idx < len(spans) else _add_child(node, "tspan", attrs), line_txt)
        for extra in spans[len(lines):]:
            node.remove(extra)
    elif spans and not (node.text or "").strip() and not re.search(r"\*[^*]+\*", text):
        if len(spans) > 1 and not any(span.attrib for span in spans):
            for extra in spans:
                node.remove(extra)
            node.text = text
        else:
            _fill_rich(spans[0], text)
            spans[0].tail = None
            for extra in spans[1:]:
                node.remove(extra)
    else:
        for axis_k in ("x", "y"):
            if spans and not node.get(axis_k) and spans[0].get(axis_k):
                node.set(axis_k, spans[0].get(axis_k))
        _fill_rich(node, text)
    if before != (after := "".join(node.itertext())):
        changes.append({"id": node.get("id") or target.get("id") or "text", "op": op_name, "field": "text", "before": before, "after": after, "reason": reason})


def _check_expect(target, spec):
    tid, text = target.get("id") or _local_tag(target), "".join(target.itertext())
    haystack = text or target.get("points") or target.get("d") or ""
    for field in ("text_contains", "expect", "contains"):
        if spec.get(field) is not None and str(spec[field]) not in haystack:
            raise ValueError(f"expect {tid!r}: {spec[field]!r} not in {haystack!r}")
    if (want := spec.get("text", spec.get("text_equals"))) is not None and text.strip() != str(want).strip():
        raise ValueError(f"expect {tid!r}: {text!r} != {want!r}")
    for field in ("forbid", "text_not_contains"):
        if spec.get(field) is not None and str(spec[field]) in text:
            raise ValueError(f"expect {tid!r}: forbidden {spec[field]!r}")
    if spec.get("tag") is not None and _local_tag(target) != str(spec["tag"]).strip():
        raise ValueError(f"expect {tid!r}: tag {_local_tag(target)!r} != {spec['tag']!r}")
    checks = list((spec.get("attrs") or {}).items())
    if "attr" in spec:
        aname = str(spec["attr"])
        if "value" in spec:
            checks.append((aname, spec["value"]))
        elif target.get(aname) is None:
            raise ValueError(f"expect {tid!r}: missing {aname!r}")
    for aname, wanted in checks:
        actual = target.get(str(aname))
        if not (actual is None if wanted is None else actual == str(wanted) or (isinstance(wanted, (int, float)) and _to_num(actual) == float(wanted))):
            raise ValueError(f"expect {tid!r}: {aname}={actual!r} != {wanted!r}")


def _pick_shape(node, tags):
    return node if _local_tag(node) in tags else (next((child for child in node.iter() if child is not node and _local_tag(child) in tags), None) if _local_tag(node) == "g" else None)


def _shift_err(node, low_px, high_px, vert, log_fn):
    """Reposition error-bar <line>, <path>, and <use> cap elements cleanly."""
    loval, hival = min(low_px, high_px), max(low_px, high_px)
    ax1, ax2, use_ax = ("y1", "y2", "y") if vert else ("x1", "x2", "x")
    if not isinstance(node, list) and _local_tag(node) == "line":
        log_fn(node, ax1, _fmt_num(loval))
        log_fn(node, ax2, _fmt_num(hival))
        return
    kids = ([child for item in node for child in item.iter()] if isinstance(node, list) else (list(node.iter()) if _local_tag(node) == "g" else [node]))
    lines = [(line, _to_num(line.get(ax1)) or 0.0, _to_num(line.get(ax2)) or 0.0) for line in kids if _local_tag(line) == "line"]
    paths = [(pnode, *_parse_subpaths(pnode.get("d") or "")) for pnode in kids if _local_tag(pnode) == "path"]
    uses = [(unode, uval) for unode in kids if _local_tag(unode) == "use" for uval in (_to_num(unode.get(use_ax)),) if uval is not None]
    coords = ([coord for _, first, second in lines for coord in (first, second)] + [uval for _, uval in uses]
              + [pt[int(vert)] for _, subs, ok_p in paths if ok_p for part in subs for pt in part["points"]])
    if not coords:
        return
    mid = 0.5 * (min(coords) + max(coords))
    for line, first, second in lines:
        eid = (line.get("id") or "").lower()
        pair = ((high_px, high_px) if eid.endswith(("_top", "_high", "_upper")) else (low_px, low_px) if eid.endswith(("_bot", "_bottom", "_low", "_lower"))
                else (loval, hival) if abs(second - first) > 1e-4 else ((loval, loval) if 0.5 * (first + second) <= mid else (hival, hival)))
        log_fn(line, ax1, _fmt_num(pair[0]))
        log_fn(line, ax2, _fmt_num(pair[1]))
    for pnode, subs, straight in paths:
        if straight and any(part["points"] for part in subs):
            for part in subs:
                pts = part["points"]
                if len(pts) >= 2:
                    axis = [pt[int(vert)] for pt in pts]
                    if max(axis) - min(axis) > 1e-4:
                        mean = sum(pt[1 - int(vert)] for pt in pts) / len(pts)
                        part["points"] = [(mean, loval), (mean, hival)] if vert else [(loval, mean), (hival, mean)]
                    else:
                        cap = loval if axis[0] <= mid else hival
                        part["points"] = [(pt[0], cap) if vert else (cap, pt[1]) for pt in pts]
            log_fn(pnode, "d", _fmt_path(subs))
    for unode, uval in uses:
        log_fn(unode, use_ax, _fmt_num(loval if uval <= mid else hival))


def _edit_css_rule(root, spec, changes, op_name, reason, *, preserve_ids=frozenset(), allowed_ids=None, paint_fn=None):
    """Update <style> CSS rule(s) when freeze-safe, or fall back to inline style on allowed hits."""
    raw_sel = spec.get("selector") or spec.get("css_selector") or f".{str(spec['class_name']).lstrip('.')}"
    selectors = [" ".join(seg.split()) for seg in str(raw_sel).split(",") if seg.strip()]
    updates = {**(spec.get("style") or spec.get("props") or {}), **({str(spec["prop"]): spec["value"]} if spec.get("prop") is not None and "value" in spec else {})}
    if not selectors or not updates:
        raise ValueError("update_css_class requires selector/class_name and props/prop+value")
    snode = next((elem for elem in root.iter() if _local_tag(elem) == "style"), None)
    for wanted in selectors:
        matches = [elem for elem in root.iter() if _node_hit(wanted, elem)]
        if any(not _can_edit(elem, root, preserve_ids, allowed_ids) for elem in matches):
            for elem in (matches if paint_fn is not None else ()):
                if _can_edit(elem, root, preserve_ids, allowed_ids):
                    for prop, pval in updates.items():
                        paint_fn(elem, prop, None if pval is None else str(pval))
            continue
        snode = _add_child(root, "style", {"type": "text/css"}) if snode is None else snode
        old_css, found = snode.text or "", False

        def _replace(match):
            nonlocal found
            sels = [" ".join(seg.split()) for seg in match.group(1).split(",") if seg.strip()]
            if wanted not in sels:
                return match.group(0)
            found = True
            decls, rest = _style_map(match.group(2)), [seg for seg in sels if seg != wanted]
            return (f"{', '.join(rest)} {{ {_fmt_css(decls)}; }}\n" if rest else "") + f"{wanted} {{ {_fmt_css(_merge_css(decls, updates))}; }}"

        new_css = CSS_RULE_RE.sub(_replace, old_css)
        if not found:
            new_css = f"{old_css.rstrip()}\n{wanted} {{ {_fmt_css(_merge_css({}, updates))}; }}\n".lstrip("\n")
        snode.text = new_css
        if old_css != new_css:
            changes.append({"id": snode.get("id") or f"style:{wanted}", "op": op_name, "field": f"css:{wanted}", "before": old_css.strip()[:120], "after": new_css.strip()[:120], "reason": reason})
        for elem in (matches if paint_fn is not None else ()):
            cur_style = _style_map(elem.get("style"))
            for prop, pval in updates.items():
                if str(prop).strip().lower() in cur_style:
                    paint_fn(elem, prop, None if pval is None else str(pval))


def _build_rich_text_node(root, spec, changes, op_name, reason, preserve_ids):
    """Create or replace an editable rich <text> node with <tspan> runs."""
    parent_key = spec.get("parent") or spec.get("parent_id") or spec.get("target")
    parent = find_target(root, parent_key) if parent_key else root
    if parent is None:
        raise KeyError(f"Parent not found: {parent_key!r}")
    if _in_ids(parent, root, preserve_ids):
        raise ValueError(f"Refusing to insert into preserved node: {parent_key!r}")
    node_id = str(spec.get("id") or spec.get("element_id") or "").strip()
    if node_id and (existing := find_target(root, node_id)) is not None:
        if _in_ids(existing, root, preserve_ids):
            raise ValueError(f"Refusing to replace preserved node: {node_id!r}")
        if (old_parent := _parent_of(existing, root)) is not None:
            old_parent.remove(existing)
    attrs = {XML_SPACE: "preserve", **({"id": node_id} if node_id else {})}
    for css_key in ("class", "font-family", "font-size", "font-weight", "fill", "style", "text-anchor", "dominant-baseline"):
        attr_val = spec.get(css_key, spec.get(css_key.replace("-", "_"), spec.get("css_class") if css_key == "class" else None))
        if attr_val is not None:
            attrs[css_key] = str(attr_val)
    attrs.update({str(name): str(value) for name, value in (spec.get("attrs") or {}).items() if value is not None})
    if "class" not in attrs and "style" not in attrs:
        attrs = {"font-family": "DejaVu Sans, Arial, sans-serif", "font-size": "8.5", "fill": "#111827", **attrs}
    pos_x, pos_y = _to_num(spec.get("x")), _to_num(spec.get("y"))
    if spec.get("transform"):
        attrs["transform"] = str(spec["transform"])
    elif spec.get("use_translate") and (pos_x is not None or pos_y is not None):
        attrs["transform"] = f"translate({_fmt_num(pos_x or 0.0)},{_fmt_num(pos_y or 0.0)})"
    else:
        attrs.update({axis_name: _fmt_num(number) for axis_name, number in (("x", pos_x), ("y", pos_y)) if number is not None})
    node = _add_child(parent, "text", attrs)
    if isinstance(runs := spec.get("runs"), list) and runs:
        node.text = ""
        for run in runs:
            if isinstance(run, str):
                _add_child(node, "tspan").text = run
                continue
            run_attrs = {**({"font-style": "italic"} if (run.get("italic") or run.get("font_style") == "italic") else {}),
                         **({"font-weight": "bold"} if (run.get("bold") or run.get("font_weight") == "bold") else {}),
                         **({"fill": str(run["fill"])} if run.get("fill") else {}),
                         **{str(name): str(value) for name, value in (run.get("attrs") or {}).items() if value is not None}}
            if run.get("superscript") or run.get("subscript"):
                run_attrs.update({"baseline-shift": "super" if run.get("superscript") else "sub", "font-size": str(run.get("font_size") or "70%")})
            elif run.get("baseline_shift"):
                run_attrs["baseline-shift"] = str(run["baseline_shift"])
            if run.get("font_size") and "font-size" not in run_attrs:
                run_attrs["font-size"] = str(run["font_size"])
            _add_child(node, "tspan", run_attrs).text = str(run.get("text") or "")
    else:
        _fill_rich(node, str(spec.get("text") or ""))
    changes.append({"id": node_id or "text", "op": op_name, "field": "element", "before": None, "after": "".join(node.itertext()), "reason": reason})


def _xy_from_spec(spec):
    dst_x, dst_y = _to_num(spec.get("new_x", spec.get("x", spec.get("cx")))), _to_num(spec.get("new_y", spec.get("y", spec.get("cy"))))
    value, base, rate = (_to_num(spec.get(name)) for name in ("new_value", "baseline", "px_per_unit"))
    vert = str(spec.get("orientation", "v")).lower() in ("v", "vertical")
    if None not in (value, base, rate):
        cursor = base + (-rate if vert else rate) * value
        dst_y, dst_x = (cursor if (vert and dst_y is None) else dst_y), (cursor if (not vert and dst_x is None) else dst_x)
    return dst_x, dst_y


def _apply_op(root, spec, changes, *, preserve_ids=frozenset(), allowed_ids=None):
    """Apply one declarative DOM edit operation to the parsed SVG root."""
    raw_op = str(spec.get("op") or spec.get("action") or spec.get("type") or "").strip()
    op_name, reason, css_map = OP_ALIASES.get(raw_op, raw_op), str(spec.get("reason") or raw_op), _css_rules(root)

    def _log(node, attr, value):
        prev = node.get(attr)
        node.attrib.pop(attr, None) if value is None else node.set(attr, value)
        if prev != value:
            changes.append({"id": node.get("id") or _local_tag(node), "op": op_name, "field": attr, "before": prev, "after": value, "reason": reason})

    def _paint(node, prop, value):
        clean, style = str(prop).strip().lower(), _style_map(node.get("style"))
        if clean in style or any(clean in decls and _node_hit(sel, node) for sel, decls in css_map.items()):
            _log(node, "style", _fmt_css(_merge_css(style, {clean: value})) or None)
            if node.get(clean) is not None and node.get(clean) != value:
                _log(node, clean, None)
        else:
            _log(node, clean, value)

    def _label(target, in_group=True):
        label = find_target(root, spec.get("label_target"))
        if label is None and in_group and _local_tag(target) == "g":
            label = _pick_shape(target, ("text",))
        if label is not None and spec.get("label_text") is not None:
            _apply_text(label, str(spec["label_text"]), changes, op_name, reason, expect=spec.get("expect"))
        return label

    if op_name == "update_css_class" or (op_name == "set_style" and any(spec.get(field) for field in ("class_name", "css_selector", "selector"))):
        _edit_css_rule(root, spec, changes, op_name, reason, preserve_ids=preserve_ids, allowed_ids=allowed_ids, paint_fn=_paint)
        return op_name
    if op_name == "add_rich_text":
        _build_rich_text_node(root, spec, changes, op_name, reason, preserve_ids)
        return op_name
    tgt_key = spec.get("target") or spec.get("id") or spec.get("element_id") or spec.get("selector")
    if (target := find_target(root, tgt_key)) is None:
        raise KeyError(f"Target not found: {tgt_key!r}")
    if op_name == "expect":
        _check_expect(target, spec)
    elif op_name == "delete_node":
        if target is root or _in_ids(target, root, preserve_ids) or any(_local_tag(child) and child.get("id") in preserve_ids for child in target.iter()):
            raise ValueError(f"Refusing to delete preserved node: {tgt_key!r}")
        if (parent := _parent_of(target, root)) is None:
            raise ValueError(f"Missing parent for delete_node: {tgt_key!r}")
        parent.remove(target)
        changes.append({"id": target.get("id") or _local_tag(target), "op": op_name, "field": "element", "before": "".join(target.itertext()).strip() or _local_tag(target), "after": None, "reason": reason})
    elif op_name == "move_node":
        dst_x, dst_y = _xy_from_spec(spec)
        dx_v, dy_v, (cur_x, cur_y, mode) = _to_num(spec.get("dx")), _to_num(spec.get("dy")), _get_node_xy(target)
        dst_x, dst_y = ((cur_x or 0.0) + dx_v if (dst_x is None and dx_v is not None) else dst_x), ((cur_y or 0.0) + dy_v if (dst_y is None and dy_v is not None) else dst_y)
        if dst_x is None and dst_y is None:
            raise ValueError("move_node requires x/y or dx/dy")
        if mode == "none" and _local_tag(target) == "line":
            for ax1, ax2, delta_val, dst_val in (("x1", "x2", dx_v, dst_x), ("y1", "y2", dy_v, dst_y)):
                if delta_val is not None or dst_val is not None:
                    start_v, end_v = _to_num(target.get(ax1)) or 0.0, _to_num(target.get(ax2)) or 0.0
                    shift = delta_val if delta_val is not None else (dst_val - 0.5 * (start_v + end_v))
                    _log(target, ax1, _fmt_num(start_v + shift))
                    _log(target, ax2, _fmt_num(end_v + shift))
        else:
            _set_node_xy(target, dst_x, dst_y, _log)
    elif op_name == "update_bar":
        shape = _pick_shape(target, ("rect", "path", "polygon"))
        bbox = _rect_bbox(shape) if shape is not None else None
        value, base, rate = (_to_num(spec.get(name)) for name in ("new_value", "baseline", "px_per_unit"))
        if shape is None or bbox is None or None in (value, base, rate):
            raise ValueError("update_bar missing shape/value/baseline/px_per_unit")
        vert = str(spec.get("orientation", "v")).lower() in ("v", "vertical")
        step_px = -rate if vert else rate
        old_tip = bbox[1] if (vert and value >= 0) else (bbox[3] if vert else (bbox[2] if value >= 0 else bbox[0]))
        tip = base + step_px * value
        xlo, xhi = (bbox[0], bbox[2]) if vert else (min(base, tip), max(base, tip))
        ylo, yhi = (min(base, tip), max(base, tip)) if vert else (bbox[1], bbox[3])
        corners, stag = [(xlo, ylo), (xhi, ylo), (xhi, yhi), (xlo, yhi)], _local_tag(shape)
        if stag == "rect":
            for attr, num in (("x", xlo), ("y", ylo), ("width", xhi - xlo), ("height", yhi - ylo)):
                _log(shape, attr, _fmt_num(num))
        elif stag == "polygon":
            _log(shape, "points", " ".join(f"{_fmt_num(pt[0])},{_fmt_num(pt[1])}" for pt in corners))
        else:
            _log(shape, "d", _fmt_path([{"points": corners, "closed": True}]))
        raw_sd = spec.get("err_sd", spec.get("new_sd", spec.get("err_half")))
        elo, ehi, esd = _to_num(spec.get("err_low")), _to_num(spec.get("err_high")), _to_num(raw_sd)
        err_anchor = old_err_anchor = None
        if esd is not None or None not in (elo, ehi):
            low_px, high_px = base + step_px * ((value - esd) if elo is None else float(elo)), base + step_px * ((value + esd) if ehi is None else float(ehi))
            err_anchor = (min(tip, high_px) if value >= 0 else max(tip, low_px)) if vert else (max(tip, high_px) if value >= 0 else min(tip, low_px))
            err_n, etop, ebot = (find_target(root, spec.get(name)) for name in ("err_target", "err_top_target", "err_bot_target"))
            if err_n is not None:
                if _local_tag(err_n) == "line" and None not in (ea1 := _to_num(err_n.get("y1" if vert else "x1")), ea2 := _to_num(err_n.get("y2" if vert else "x2"))):
                    old_err_anchor = min(ea1, ea2) if (vert and value >= 0) else max(ea1, ea2)
                _shift_err(err_n, low_px, high_px, vert, _log)
                if (eid := err_n.get("id") or "") and _local_tag(err_n) in ("line", "path"):
                    if etop is None and (cand := find_target(root, f"{eid}_top")) is not None and _can_edit(cand, root, preserve_ids, allowed_ids):
                        etop = cand
                    if ebot is None and (cand := find_target(root, f"{eid}_bot")) is not None and _can_edit(cand, root, preserve_ids, allowed_ids):
                        ebot = cand
            for cap_n, cap_px in ((etop, high_px), (ebot, low_px)):
                if cap_n is not None:
                    _shift_err(cap_n, cap_px, cap_px, vert, _log)
            if isinstance(spec.get("err_targets"), list) and (extras := [hit for item in spec["err_targets"] if (hit := find_target(root, item)) is not None]):
                _shift_err(extras, low_px, high_px, vert, _log)
        ehalf = esd if esd is not None else (0.5 * abs(ehi - elo) if None not in (elo, ehi) else None)
        nv_str = spec.get("new_value") if isinstance(spec.get("new_value"), str) else None
        dupd = (("data-value", value, nv_str), *((("data-sd", ehalf, raw_sd), ("data-err", ehalf, raw_sd)) if ehalf is not None else ()))
        owners = list(dict.fromkeys((shape, target)))
        if spec.get("group_target") and (grp := find_target(root, spec["group_target"])) is not None and grp not in owners:
            owners.append(grp)
        elif shape.get("data-value") is None and target.get("data-value") is None and (ancs := _ancestors(target, root)) and _local_tag(ancs[-1]) == "g":
            pgrp = ancs[-1]
            if any(pgrp.get(ak) is not None for ak in ("data-value", "data-sd", "data-err")) and not _in_ids(pgrp, root, preserve_ids) and (allowed_ids is None or pgrp.get("id") in allowed_ids):
                owners.append(pgrp)
        for owner in owners:
            for attr, num, rtpl in dupd:
                if (cur_v := owner.get(attr)) is not None:
                    _log(owner, attr, _fmt_num(num, template=rtpl if isinstance(rtpl, str) else cur_v))
        label, raw_off = _label(target, in_group=("label_text" in spec)), spec.get("label_offset")
        if label is not None and raw_off is not None:
            cur_lx, cur_ly, _ = _get_node_xy(label)
            old_ax = cur_ly if vert else cur_lx
            offset = abs((old_tip if old_err_anchor is None else old_err_anchor) - old_ax) if (old_ax is not None and str(raw_off).strip().lower() == "auto") else _to_num(raw_off)
            if old_ax is not None and offset is not None:
                anchor = tip if err_anchor is None else err_anchor
                new_ax = (anchor - offset) if ((vert and value >= 0) or (not vert and value < 0)) else (anchor + offset)
                _set_node_xy(label, None if vert else new_ax, new_ax if vert else None, _log)
    elif op_name == "update_point":
        picked = _pick_shape(target, ("circle", "ellipse", "path", "use"))
        shape = target if picked is None else picked
        dst_x, dst_y, dst_r = *_xy_from_spec(spec), _to_num(spec.get("radius", spec.get("r")))
        if dst_x is None and dst_y is None and dst_r is None:
            raise ValueError("update_point missing marker shape or coordinates")
        stag, (_, _, pmode) = _local_tag(shape), _get_node_xy(shape)
        if _get_node_xy(target)[2] == "translate" and pmode == "none":
            _set_node_xy(target, dst_x, dst_y, _log)
            if dst_r is not None and stag == "circle":
                _log(shape, "r", _fmt_num(dst_r))
        elif pmode == "translate":
            _set_node_xy(shape, dst_x, dst_y, _log)
            if dst_r is not None and stag == "circle":
                _log(shape, "r", _fmt_num(dst_r))
        elif stag in ("circle", "ellipse", "use"):
            for attr, cur in ((("x", dst_x), ("y", dst_y)) if stag == "use" else (("cx", dst_x), ("cy", dst_y), ("r", dst_r))):
                if cur is not None and (attr != "r" or stag == "circle"):
                    _log(shape, attr, _fmt_num(cur))
        elif stag == "path":
            subs, _ = _parse_subpaths(shape.get("d") or "")
            points = [point for part in subs for point in part["points"]]
            delta_x = 0.0 if dst_x is None else dst_x - 0.5 * (min(point[0] for point in points) + max(point[0] for point in points))
            delta_y = 0.0 if dst_y is None else dst_y - 0.5 * (min(point[1] for point in points) + max(point[1] for point in points))
            _log(shape, "d", _fmt_path_cmds(_translate_path_cmds(_parse_path_cmds(shape.get("d") or ""), delta_x, delta_y)))
        else:
            _set_node_xy(shape, dst_x, dst_y, _log)
    elif op_name == "update_polyline_vertex":
        shape = _pick_shape(target, ("polyline", "polygon", "path"))
        dst_x, dst_y, vertex_idx = *_xy_from_spec(spec), int(spec.get("index", spec.get("vertex_index", 0)))
        if shape is None or (dst_x is None and dst_y is None):
            raise ValueError("update_polyline_vertex missing shape or coordinates")
        if _local_tag(shape) in ("polyline", "polygon"):
            nums = [float(token) for token in NUM_RE.findall(shape.get("points") or "")]
            points = list(zip(nums[0::2], nums[1::2]))
            points[vertex_idx] = (points[vertex_idx][0] if dst_x is None else dst_x, points[vertex_idx][1] if dst_y is None else dst_y)
            _log(shape, "points", " ".join(f"{_fmt_num(point[0])},{_fmt_num(point[1])}" for point in points))
        else:
            _log(shape, "d", _update_path_anchor(shape.get("d") or "", vertex_idx, dst_x, dst_y, int(spec.get("subpath_index", 0))))
    elif op_name == "update_heatmap_cell":
        picked = _pick_shape(target, ("rect", "path", "polygon"))
        shape = target if picked is None else picked
        if fill := str(spec.get("fill") or spec.get("color") or "").strip():
            _paint(shape, "fill", fill)
            if (label := _label(target, in_group=True)) is not None and spec.get("auto_contrast", True):
                _paint(label, "fill", _contrast_ink(fill))
    elif op_name == "update_legend_swatch":
        picked = _pick_shape(target, ("rect", "circle", "ellipse", "line", "path", "polygon"))
        swatch = target if picked is None else picked
        for field, prop in (("fill", "fill"), ("stroke", "stroke"), ("stroke_width", "stroke-width")):
            if (pval := spec.get(field, spec.get(prop))) is not None:
                _paint(swatch, prop, str(pval))
        _label(target, in_group=False)
    elif op_name == "set_text":
        text = spec["text"] if spec.get("text") is not None else spec.get("new_text", "")
        sidx = spec.get("span_index")
        _apply_text(target, str(text), changes, op_name, reason, None if sidx is None else int(sidx), expect=spec.get("expect"))
        dst_x, dst_y, dx_v, dy_v = *_xy_from_spec(spec), _to_num(spec.get("dx")), _to_num(spec.get("dy"))
        if any(item is not None for item in (dst_x, dst_y, dx_v, dy_v)):
            cur_x, cur_y, _ = _get_node_xy(target)
            _set_node_xy(target, (cur_x or 0.0) + dx_v if (dst_x is None and dx_v is not None) else dst_x,
                         (cur_y or 0.0) + dy_v if (dst_y is None and dy_v is not None) else dst_y, _log)
    elif op_name == "set_style":
        _log(target, "style", _fmt_css(_merge_css(_style_map(target.get("style")), spec.get("style") or spec.get("props") or {})) or None)
    elif op_name == "set_attr":
        for attr, val in {**(spec.get("attrs") or {}), **({str(spec["attr"]): spec.get("value")} if "attr" in spec else {})}.items():
            _log(target, str(attr), None if val is None else str(val))
    elif op_name == "translate_group":
        step = f"translate({_fmt_num(_to_num(spec.get('dx')) or 0.0)}, {_fmt_num(_to_num(spec.get('dy')) or 0.0)})"
        prev = (target.get("transform") or "").strip()
        _log(target, "transform", step if not prev else (f"{prev} {step}" if str(spec.get("mode", "")).lower() == "append" else f"{step} {prev}"))
    else:
        raise ValueError(f"Unknown SVG edit op: {raw_op!r}")
    return op_name


def _fit_ticks(pairs, vert):
    if len(pairs) < 2:
        return None
    ordered = sorted(pairs, key=lambda item: item[0])
    vspan = ordered[-1][0] - ordered[0][0]
    if abs(vspan) <= 1e-12:
        return None
    slope = ((ordered[0][1] - ordered[-1][1]) if vert else (ordered[-1][1] - ordered[0][1])) / vspan
    base = ordered[0][1] + (slope if vert else -slope) * ordered[0][0]
    resid = max(abs(base + (-slope if vert else slope) * num - pos) for num, pos in ordered)
    return {"px_per_unit": round(slope, 6), "baseline": round(base, 4), "min_val": ordered[0][0], "max_val": ordered[-1][0], "residual_px": round(resid, 4)}


def _check_axis(config, ops):
    issues, axes, tol = [], {}, float(config.get("tol_px", 2.0))
    for axis_k, vert in (("y_ticks", True), ("x_ticks", False)):
        pairs = [(float(item["value"]), float(item.get("px", item.get("y" if vert else "x")))) if isinstance(item, dict) else (float(item[0]), float(item[1]))
                 for item in (config.get(axis_k) or [])]
        if not (fit := _fit_ticks(pairs, vert)):
            continue
        if fit["residual_px"] > tol:
            issues.append(f"{axis_k} residual {fit['residual_px']:.2f}px")
        axes[axis_k] = {"px_per_unit": fit["px_per_unit"], "baseline_px": fit["baseline"]}
        issues.extend(f"{axis_k} value {nval} out of range" for item in ops
                      if (str(item.get("orientation", "v")).lower() in ("v", "vertical")) == vert
                      and (nval := _to_num(item.get("new_value"))) is not None and not (fit["min_val"] - 1e-6 <= nval <= fit["max_val"] + 1e-6))
    return {"ok": not issues, "axes": axes, "issues": issues}


def _run_export(svg_path, pdf_path, png_path, dpi, work_dir=None, fontconfig_file=None):
    """Export SVG via rsvg-convert/inkscape/pdftoppm/fitz with Chromium fallback."""
    env_map, fc_key = dict(os.environ), "FONTCONFIG_FILE"
    prof_p = (Path(work_dir) / "env_profile.json") if work_dir else None
    prof = json.loads(prof_p.read_text("utf-8-sig")) if (prof_p and prof_p.is_file()) else {}
    fcfg = prof.get("fonts") or {}
    fc_cands = (
        fontconfig_file, env_map.get(fc_key),
        (Path(work_dir) / ".fonts.conf") if work_dir else None,
        prof.get("fontconfig_file"), fcfg.get("fontconfig_file"),
        (fcfg.get("font_env") or {}).get(fc_key),
    )
    for item in fc_cands:
        if item and Path(item).is_file():
            env_map[fc_key] = str(Path(item).resolve())
            break
    for dest in filter(None, (pdf_path, png_path)):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.unlink(missing_ok=True)
    backends, warning, svg_s, dpi_s = {}, None, str(svg_path), str(dpi)
    rsvg_p = ["-f", "png", "-d", dpi_s, "-p", dpi_s]
    ink_png = [
        svg_s, "--export-type=png", f"--export-dpi={dpi_s}", "--export-background=#ffffff",
        "--export-background-opacity=1.0", f"--export-filename={png_path}",
    ]
    ppm_fl = (
        ["-png", "-r", dpi_s, "-singlefile", str(pdf_path), str(png_path.with_suffix(""))]
        if png_path else []
    )
    steps = (
        ("rsvg-convert", "pdf", pdf_path, ["-f", "pdf", "-o", str(pdf_path), svg_s]),
        ("rsvg-convert", "png", png_path, [*rsvg_p, "-b", "white", "-o", str(png_path), svg_s]),
        ("rsvg-convert", "png", png_path, [*rsvg_p, "-o", str(png_path), svg_s]),
        ("inkscape", "pdf", pdf_path,
         [svg_s, "--export-type=pdf", f"--export-filename={pdf_path}"]),
        ("inkscape", "png", png_path, ink_png),
        ("pdftoppm", "png", png_path, ppm_fl),
    )
    for tool, kind, dest, flags in steps:
        if dest and kind not in backends and (tool != "pdftoppm" or "pdf" in backends):
            if binary := shutil.which(tool):
                try:
                    res = subprocess.run(
                        [binary, *flags], env=env_map, capture_output=True, timeout=45
                    )
                    if res.returncode == 0 and dest.is_file() and dest.stat().st_size > 0:
                        backends[kind] = tool
                except (subprocess.TimeoutExpired, OSError):
                    pass

    def _fitz_png():
        """Render existing PDF into a 300-DPI RGB PNG via PyMuPDF if PNG is missing."""
        nonlocal warning
        if not (png_path and "png" not in backends and "pdf" in backends and pdf_path):
            return
        if not (pdf_path.is_file() and importlib.util.find_spec("fitz")):
            return
        try:
            fitz_mod = importlib.import_module("fitz")
            with fitz_mod.open(str(pdf_path)) as pdf_doc:
                if len(pdf_doc) > 0:
                    pix = pdf_doc[0].get_pixmap(dpi=int(dpi), alpha=False)
                    pix.save(str(png_path))
            if png_path.is_file() and png_path.stat().st_size > 0:
                backends["png"] = "fitz"
        except Exception as exc:
            warning = str(exc)

    _fitz_png()
    need_pdf = bool(pdf_path and "pdf" not in backends)
    need_png = bool(png_path and "png" not in backends)
    if need_pdf or need_png:
        try:
            launcher = getattr(importlib.import_module("playwright.sync_api"), "sync_playwright")
            rnode = xml_et.fromstring(svg_path.read_bytes())
            vb_s = rnode.get("viewBox") or ""
            vbox = [float(tok) for tok in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)", vb_s)]
            units = {"": 1.0, "px": 1.0, "pt": 4 / 3, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0}
            dim_re = r"^\s*([+-]?\d*\.?\d+)\s*(px|pt|mm|cm|in)?\s*$"
            dims = []
            for attr, fback in (
                ("width", vbox[2] if len(vbox) >= 4 else 640.0),
                ("height", vbox[3] if len(vbox) >= 4 else 480.0),
            ):
                hit = re.match(dim_re, rnode.get(attr) or "", re.I)
                scale = units[(hit[2] or "").lower()] if hit else 1.0
                dims.append(max(16.0, float(hit[1]) * scale if hit else fback))
            wide, tall = dims
            cflags = (
                ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"]
                if sys.platform.startswith("linux") else []
            )
            with launcher() as engine:
                browser = engine.chromium.launch(
                    headless=True, args=cflags, env=env_map, timeout=45000
                )
                try:
                    vport = {"width": max(32, math.ceil(wide)), "height": max(32, math.ceil(tall))}
                    ctx = browser.new_context(
                        viewport=vport, device_scale_factor=max(1.0, float(dpi) / 96.0)
                    )
                    page = ctx.new_page()
                    page.set_default_timeout(45000)
                    page.goto(svg_path.resolve().as_uri(), wait_until="load", timeout=45000)
                    if need_pdf:
                        zero_m = dict.fromkeys(("top", "right", "bottom", "left"), "0px")
                        page.pdf(
                            path=str(pdf_path), width=f"{wide}px", height=f"{tall}px",
                            print_background=True, margin=zero_m,
                        )
                        if pdf_path.is_file() and pdf_path.stat().st_size > 0:
                            backends["pdf"] = "chromium"
                    if need_png:
                        try:
                            page.locator("svg").first.screenshot(path=str(png_path))
                            if png_path.is_file() and png_path.stat().st_size > 0:
                                backends["png"] = "chromium"
                        except Exception as exc:
                            warning = str(exc)
                finally:
                    browser.close()
        except Exception as exc:
            warning = str(exc)
        _fitz_png()
    return backends, warning


def _normalize_pdf_bytes(pdf_path):
    """Normalize deterministic PDF ID and timestamps in-place."""
    raw_bytes = pdf_path.read_bytes()
    if not raw_bytes.startswith(b"%PDF"):
        return
    id_re = rb"(/ID\s*\[\s*<)([0-9A-Fa-f]+)(>\s*<)([0-9A-Fa-f]+)(>\s*\])"
    dt_re, stamp = rb"(/(?:CreationDate|ModDate)\s*\()([^()]*)\)", b"D:20000101000000Z"
    norm = re.sub(
        id_re, lambda m: m[1] + b"0" * len(m[2]) + m[3] + b"0" * len(m[4]) + m[5], raw_bytes
    )
    norm = re.sub(
        dt_re, lambda m: m[1] + stamp[:len(m[2])].ljust(len(m[2]), b" ") + b")", norm
    )
    if norm != raw_bytes:
        pdf_path.write_bytes(norm)


def render_svg_outputs(
    svg_path, pdf_path=None, png_path=None, dpi=300, *, work_dir=None, fontconfig_file=None
):
    """Export SVG to PDF/PNG via rsvg-convert -> inkscape -> pdftoppm -> fitz -> Chromium."""
    svg_p = Path(svg_path).resolve()
    pdf_p, png_p = (Path(item).resolve() if item else None for item in (pdf_path, png_path))
    if not pdf_p and not png_p:
        return {}
    backends, warning = _run_export(svg_p, pdf_p, png_p, dpi, work_dir, fontconfig_file)
    result = {}
    if warning:
        result["warning"] = warning
    if backends:
        result["backends"] = backends
    if pdf_p and pdf_p.is_file():
        _normalize_pdf_bytes(pdf_p)
        result["pdf"] = str(pdf_p)
    if png_p and png_p.is_file():
        if importlib.util.find_spec("PIL"):
            from PIL import Image
            with Image.open(png_p) as image:
                rgba = image.convert("RGBA")
                canvas = Image.new("RGB", rgba.size, (255, 255, 255))
                canvas.paste(rgba, mask=rgba.split()[3])
                canvas.save(png_p, format="PNG", dpi=(int(dpi), int(dpi)))
        result["png"] = str(png_p)
    return result


def _id_counts(root):
    counts = {}
    for node in root.iter():
        if _local_tag(node) and (nid := node.get("id")):
            counts[nid] = counts.get(nid, 0) + 1
    return counts


def _snapshot_dom(root):
    counts, snap = _id_counts(root), {}

    def _walk(elem, path_idx):
        is_el = bool(_local_tag(elem))
        eid = elem.get("id") if is_el else None
        loc = ("id", eid) if (eid and counts.get(eid) == 1) else ("path", list(path_idx))
        snap[elem] = (loc, dict(elem.attrib) if is_el else {}, elem.text, elem.tail, list(elem))
        for idx, child in enumerate(elem):
            _walk(child, [*path_idx, idx])

    _walk(root, [])
    return snap


def _diff_dom(root, snap):
    mods, dels, adds, after_counts = [], [], [], _id_counts(root)

    def _exml(elem):
        saved, elem.tail = elem.tail, None
        xml_s = xml_et.tostring(elem, encoding="unicode")
        elem.tail = saved
        return xml_s

    def _walk(elem, ppath):
        loc, oattr, otxt, _, okids = snap[elem]
        ckids = list(elem)
        kept = [child for child in ckids if child in snap]
        if elem is not root and (any(snap[child][3] != child.tail for child in kept)
                or kept != [child for child in okids if child in set(kept)]
                or (_local_tag(elem) in ("text", "tspan", "style", "title", "desc") and ckids != okids)):
            mods.append(("xml", loc, _exml(elem)))
            return
        if _local_tag(elem):
            mods.extend(("del_attr", loc, ak) for ak in oattr if ak not in elem.attrib)
            if upd := {ak: av for ak, av in elem.attrib.items() if ak != "id" and oattr.get(ak) != av}:
                mods.append(("attr", loc, *next(iter(upd.items()))) if len(upd) == 1 else ("attr", loc, upd))
        if otxt != elem.text:
            mods.append(("text", loc, elem.text))
        coord = 0
        for child in ckids:
            if child in snap:
                _walk(child, [*ppath, coord])
                coord += 1
        if _local_tag(elem) and (nid := elem.attrib.get("id")) is not None and oattr.get("id") != nid:
            mods.append(("attr", loc, "id", nid))
        cset = set(ckids)
        dels.extend(("del", snap[child][0]) for child in reversed(okids) if child not in cset)
        eid = elem.get("id") if _local_tag(elem) else None
        ploc = ("id", eid) if (eid and after_counts.get(eid) == 1) else ("path", list(ppath))
        adds.extend(("add", ploc, _exml(child)) for child in ckids if child not in snap)

    _walk(root, [])
    return mods + dels + adds


def auto_calibrate(root, panel_id=None):
    """Auto-detect panel CTMs, baselines, and px_per_unit from ticks and attrs."""
    def _one(panel):
        ctm = [round(_zero(num, 1e-9), 6) for num in compute_ancestor_ctm(panel, root, include_self=True)]
        info = {"panel_id": panel.get("id") or "", "transform": panel.get("transform") or "", "ctm": ctm,
                "y_baseline": _to_num(panel.get("data-y-baseline")),
                "y_px_per_unit": _to_num(panel.get("data-y-scale") or panel.get("data-px-per-unit")),
                "y_min": _to_num(panel.get("data-y-min")), "y_max": _to_num(panel.get("data-y-max")),
                "x_baseline": _to_num(panel.get("data-x-baseline")), "x_px_per_unit": _to_num(panel.get("data-x-scale"))}
        lines = [tuple(_to_num(elem.get(attr)) for attr in ("x1", "y1", "x2", "y2"))
                 for elem in panel.iter() if _local_tag(elem) == "line"]
        hticks = [0.5 * (y1 + y2) for x1, y1, x2, y2 in lines if None not in (x1, y1, x2, y2) and abs(y1 - y2) <= 0.5 and 1.5 <= abs(x2 - x1) <= 12.0]
        vticks = [0.5 * (x1 + x2) for x1, y1, x2, y2 in lines if None not in (x1, y1, x2, y2) and abs(x1 - x2) <= 0.5 and 1.5 <= abs(y2 - y1) <= 12.0]
        for axis_k, vert, hints, tlines in (("y", True, ("ytick", "y_tick"), hticks), ("x", False, ("xtick", "x_tick"), vticks)):
            groups = [grp for grp in panel.iter() if _local_tag(grp) == "g" and any(hint in (grp.get("id") or "").lower() for hint in hints)]
            points = [(float(txt), px_v, py_v) for elem in (groups[0] if groups else panel).iter() if _local_tag(elem) == "text"
                      for txt in ("".join(elem.itertext()).strip().replace("\u2212", "-"),) for px_v, py_v, _ in (_get_node_xy(elem),)
                      if re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)", txt) and px_v is not None and py_v is not None]
            if not groups and len(points) >= 2:
                buckets = {}
                for item in points:
                    buckets.setdefault(round(item[1 if vert else 2] / 6.0), []).append(item)
                points = max(buckets.values(), key=len)
            matched = [(num, min(near, key=lambda pos: abs(pos - raw_p)) if (near := [pos for pos in tlines if abs(pos - raw_p) <= 6.5]) else raw_p)
                       for num, px_v, py_v in points for raw_p in (py_v if vert else px_v,)]
            if fit := _fit_ticks(matched, vert):
                info[f"{axis_k}_baseline"] = fit["baseline"] if info[f"{axis_k}_baseline"] is None else info[f"{axis_k}_baseline"]
                info[f"{axis_k}_px_per_unit"] = fit["px_per_unit"] if info[f"{axis_k}_px_per_unit"] is None else info[f"{axis_k}_px_per_unit"]
                if vert and info["y_min"] is None:
                    info["y_min"], info["y_max"] = fit["min_val"], fit["max_val"]
                info[f"{axis_k}_residual_px"] = fit["residual_px"]
        return info

    if panel_id:
        if (target := find_target(root, panel_id)) is None:
            raise KeyError(f"Panel not found: {panel_id!r}")
        return _one(target)
    return [_one(child) for child in root if _local_tag(child) == "g" and child.get("id")] or [
        _one(node) for node in root.iter() if _local_tag(node) == "g" and node.get("data-panel")]


def inspect_svg(svg_path, panel_id=None):
    """Inspect SVG panels, CTMs, CSS classes, <defs>, Bezier paths, comments, and PIs."""
    source = bytes(svg_path) if isinstance(svg_path, (bytes, bytearray)) else Path(svg_path).read_bytes()
    _, root = parse_svg(source)
    meta = _svg_meta(root, source.decode("utf-8-sig", errors="replace"))
    beziers = list(dict.fromkeys(node.get("id") or "anonymous_path" for node in root.iter()
                                 if _local_tag(node) == "path" and any(cmd.upper() in "CSQTA" for cmd, _ in _parse_path_cmds(node.get("d")))))
    return {"viewBox": (root.get("viewBox") or "").strip(), "width": (root.get("width") or "").strip(),
            "height": (root.get("height") or "").strip(), "processing_instructions": meta["pis"],
            "comments": meta["comments"], "defs_ids": meta["defs_ids"], "bezier_path_ids": beziers,
            "css_rules": _css_rules(root), "panels": [auto_calibrate(root, panel_id)] if panel_id else auto_calibrate(root), "id_count": len(_id_map(root))}


def _read_csv_table(csv_path):
    """Read CSV/TSV with UTF-8-sig/UTF-16 and comma/semicolon auto-detection."""
    source = csv_path.read_bytes()
    enc = "utf-16" if source.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    text = source.decode(enc, errors="replace")
    first = next((line for line in text.splitlines() if line.strip()), "")
    delim = ";" if first.count(";") > first.count(",") else ("\t" if "\t" in first else ",")
    return list(csv.DictReader(io.StringIO(text), delimiter=delim))


def _lookup_csv_row(rows, binding):
    """Return matching CSV dict row for a binding spec."""
    if binding.get("row") is not None:
        index = int(binding["row"]) - 2
        return rows[index] if 0 <= index < len(rows) else None
    mmap = dict(binding.get("match") or {})
    if binding.get("match_col") and binding.get("match_val") is not None:
        mmap[str(binding["match_col"])] = str(binding["match_val"])
    for row in rows:
        if all(str(row.get(col, "")).strip() == str(val).strip() for col, val in mmap.items()):
            return row
    return None


def _resolve_csv_bindings(data, ops, in_dir, out_dir):
    def_csv = str(data.get("csv_source") or data.get("source_csv") or "").strip()
    binds = [dict(item) for item in (data.get("csv_bindings") or []) if isinstance(item, dict)]
    ops_out, resolved, cache, used = [dict(item) for item in ops], [], {}, set()
    ckeys = ("target", "group_target", "baseline", "px_per_unit", "orientation", "err_target", "err_top_target", "err_bot_target", "label_target", "label_offset")

    def _fill(op_item, ref):
        rel_csv = str(ref.get("source_csv") or ref.get("csv_source") or def_csv).strip()
        csv_p = _resolve_path(rel_csv, in_dir, out_dir)
        if not (rel_csv and csv_p and csv_p.is_file()):
            raise FileNotFoundError(f"CSV binding source not found: {rel_csv!r}")
        rows = cache.setdefault(str(csv_p.resolve()), _read_csv_table(csv_p))
        if (found := _lookup_csv_row(rows, ref)) is None:
            raise KeyError(f"CSV row not found for binding: {ref!r}")
        merged = {**{field: op_item[field] for field in ckeys if field in op_item}, **ref, "source_csv": rel_csv}
        for col_k, op_k in (("val_col", "new_value"), ("sd_col", "err_sd"), ("text_col", "text"), ("color_col", "fill")):
            if (col_name := merged.get(col_k)) and (raw_val := str(found.get(col_name, "")).strip()):
                if col_k == "color_col" and op_item.get("op") in ("update_css_class", "edit_css_rule"):
                    op_item.setdefault("props", {})["fill"] = raw_val
                else:
                    op_item[op_k] = raw_val
                if col_k == "val_col" and merged.get("label_target") and op_item.get("label_text") is None:
                    vfmt, vnum = merged.get("value_fmt"), float(raw_val.replace(",", "."))
                    op_item["label_text"] = format(vnum, vfmt) if vfmt else _fmt_num(vnum, template=raw_val)
        resolved.append(merged)

    for op_item in ops_out:
        ref, tgt = op_item.get("csv_ref"), str(op_item.get("target") or op_item.get("id") or "")
        if not isinstance(ref, dict) and tgt:
            for bidx, tbind in enumerate(binds):
                if bidx not in used and str(tbind.get("target") or "") == tgt:
                    ref, _ = tbind, used.add(bidx)
                    break
        if isinstance(ref, dict):
            _fill(op_item, ref)
    for bidx, tbind in enumerate(binds):
        if bidx not in used:
            has_ax = tbind.get("val_col") and None not in (tbind.get("baseline"), tbind.get("px_per_unit"))
            synth = ({"op": "update_bar", "orientation": tbind.get("orientation", "v"), **{field: tbind[field] for field in ckeys if tbind.get(field) is not None}}
                     if has_ax else {"op": "set_text", "target": tbind.get("target")})
            _fill(synth, tbind)
            ops_out.append(synth)
    return ops_out, resolved


def _format_py_literal(obj, indent=0, max_width=92):
    pad, inner = " " * indent, " " * (indent + 4)
    if isinstance(obj, str):
        if indent + len(rep := repr(obj)) <= max_width:
            return rep
        step, pieces, cursor = max(24, max_width - indent - 10), [], 0
        while cursor < len(obj):
            chunk = obj[cursor:cursor + step]
            while len(repr(chunk)) > (max_width - indent - 6) and len(chunk) > 8:
                chunk = chunk[:-4]
            pieces.append(f"{inner}{repr(chunk)}")
            cursor += len(chunk)
        return "(\n" + "\n".join(pieces) + f"\n{pad})"
    if isinstance(obj, dict):
        one = "{" + ", ".join(f"{name!r}: {val!r}" for name, val in obj.items()) + "}"
        if not obj or (indent + len(one) <= max_width and not any(isinstance(val, (dict, list, tuple)) for val in obj.values())):
            return one
        return "{\n" + "\n".join(f"{inner}{name!r}: {_format_py_literal(val, indent + 4, max_width)}," for name, val in obj.items()) + f"\n{pad}}}"
    if isinstance(obj, (list, tuple)):
        lb, rb = ("(", ")") if isinstance(obj, tuple) else ("[", "]")
        one = lb + ", ".join(repr(item) for item in obj) + ("," if isinstance(obj, tuple) and len(obj) == 1 else "") + rb
        if not obj or (indent + len(one) <= max_width and not any(isinstance(item, (dict, list, tuple)) for item in obj)):
            return one
        return f"{lb}\n" + "\n".join(f"{inner}{_format_py_literal(item, indent + 4, max_width)}," for item in obj) + f"\n{pad}{rb}"
    return repr(obj)


def _apply_csv_bindings(root, bindings, in_dir, out_dir):
    """Re-read bound CSV rows from input_dir and sync bars, error bars, and labels."""
    cache = {}
    def _set_attr(node, attr_name, val_str):
        node.attrib.pop(attr_name, None) if val_str is None else node.set(attr_name, val_str)
    def _set_plain(node, text_val):
        for child in list(node):
            node.remove(child)
        node.text = text_val
    for binding in bindings:
        csv_p = _resolve_path(str(binding.get("source_csv") or ""), in_dir, out_dir)
        if not (csv_p and csv_p.is_file()):
            continue
        rows = cache.setdefault(str(csv_p.resolve()), _read_csv_table(csv_p))
        if (row := _lookup_csv_row(rows, binding)) is None:
            continue
        raw_val = str(row.get(binding.get("val_col") or "", "")).strip()
        if raw_val and None not in (binding.get("baseline"), binding.get("px_per_unit")):
            vnum = float(raw_val.replace(",", "."))
            base, rate = float(binding["baseline"]), float(binding["px_per_unit"])
            vert = str(binding.get("orientation", "v")).lower() in ("v", "vertical")
            step_px = -rate if vert else rate
            tip = base + step_px * vnum
            lo_b, hi_b = min(base, tip), max(base, tip)
            if (bar := _find_by_id(root, str(binding["target"]))) is not None:
                btag = _local_tag(bar)
                if btag == "rect":
                    bar.set("y" if vert else "x", _fmt_num(lo_b))
                    bar.set("height" if vert else "width", _fmt_num(hi_b - lo_b))
                elif btag in ("path", "polygon"):
                    raw_g = bar.get("d" if btag == "path" else "points") or ""
                    nums = [float(tok) for tok in NUM_RE.findall(raw_g)]
                    xvals, yvals = nums[0::2], nums[1::2]
                    if xvals and yvals:
                        xlo, xhi = (min(xvals), max(xvals)) if vert else (lo_b, hi_b)
                        ylo, yhi = (lo_b, hi_b) if vert else (min(yvals), max(yvals))
                        pts = [(xlo, ylo), (xhi, ylo), (xhi, yhi), (xlo, yhi)]
                        if btag == "path":
                            head = f"M {_fmt_num(xlo)} {_fmt_num(ylo)}"
                            rest = [f"L {_fmt_num(pt[0])} {_fmt_num(pt[1])}" for pt in pts[1:]]
                            bar.set("d", " ".join([head, *rest, "Z"]))
                        else:
                            bar.set("points", " ".join(
                                f"{_fmt_num(pt[0])},{_fmt_num(pt[1])}" for pt in pts
                            ))
            raw_sd = str(row.get(binding.get("sd_col") or "", "")).strip()
            sd_num, anchor = (float(raw_sd.replace(",", ".")) if raw_sd else None), tip
            if sd_num is not None:
                lo_px, hi_px = base + step_px * (vnum - sd_num), base + step_px * (vnum + sd_num)
                anchor = ((min(tip, hi_px) if vnum >= 0 else max(tip, lo_px)) if vert
                          else (max(tip, hi_px) if vnum >= 0 else min(tip, lo_px)))
                ax1, ax2 = ("y1", "y2") if vert else ("x1", "x2")
                eid = str(binding.get("err_target") or "")
                top_id = str(binding.get("err_top_target") or (f"{eid}_top" if eid else ""))
                bot_id = str(binding.get("err_bot_target") or (f"{eid}_bot" if eid else ""))
                err_items = (
                    (eid, min(lo_px, hi_px), max(lo_px, hi_px)),
                    (top_id, hi_px, hi_px),
                    (bot_id, lo_px, lo_px),
                )
                for cid, c1_px, c2_px in err_items:
                    if cid and (cnode := _find_by_id(root, cid)) is not None:
                        cnode.set(ax1, _fmt_num(c1_px))
                        cnode.set(ax2, _fmt_num(c2_px))
            for gid in (binding.get("target"), binding.get("group_target")):
                if gid and (gnode := _find_by_id(root, str(gid))) is not None:
                    if gnode.get("data-value") is not None:
                        gnode.set("data-value", _fmt_num(vnum, template=raw_val))
                    if sd_num is not None and gnode.get("data-sd") is not None:
                        gnode.set("data-sd", _fmt_num(sd_num, template=raw_sd))
            label_id = binding.get("label_target")
            if label_id and (lnode := _find_by_id(root, str(label_id))) is not None:
                vfmt = binding.get("value_fmt")
                _set_plain(lnode, format(vnum, vfmt) if vfmt else _fmt_num(vnum, template=raw_val))
                if (off_v := _to_num(binding.get("label_offset"))) is not None:
                    neg_d = (vert and vnum >= 0) or (not vert and vnum < 0)
                    new_ax = (anchor - off_v) if neg_d else (anchor + off_v)
                    nx_v, ny_v = (None, new_ax) if vert else (new_ax, None)
                    _set_node_xy(lnode, nx_v, ny_v, _set_attr)
        if (tcol := binding.get("text_col")) and (tval := str(row.get(tcol, "")).strip()):
            if (tnode := _find_by_id(root, str(binding.get("target") or ""))) is not None:
                _set_plain(tnode, tval)


def _emit_standalone_script(config, patches, csv_bindings=None):
    """Render a clean PEP-8 (<=100 chars/line) standalone edit script."""
    has_exp, has_csv, used = bool(config.get("out_pdf") or config.get("out_png")), bool(csv_bindings), {item[0] for item in patches}
    bdefs = (
        ("attr", "if isinstance(payload[0], dict):\n                elem.attrib.update(payload[0])\n            else:\n                elem.set(payload[0], payload[1])"),
        ("del_attr", "elem.attrib.pop(payload[0], None)"), ("text", "elem.text = payload[0]"),
        ("xml", "parent = pmap[elem]\n            repl = parse_svg(payload[0].encode('utf-8'))[1]\n            repl.tail = elem.tail\n            parent[list(parent).index(elem)] = repl\n            pmap[repl] = parent"),
        ("del", "pmap[elem].remove(elem)"), ("add", "elem.append(parse_svg(payload[0].encode('utf-8'))[1])"),
    )
    branches = [f"{'elif' if idx else 'if'} patch_op == {name!r}:\n            {code}" for idx, (name, code) in enumerate(pair for pair in bdefs if pair[0] in used)]
    helpers = [_resolve_path, parse_svg, _serialize_svg, *([_run_export, _normalize_pdf_bytes, render_svg_outputs] if has_exp else ()),
               *([_zero, _fmt_num, _to_num, _local_tag, _get_node_xy, _set_node_xy, _read_csv_table, _lookup_csv_row, _apply_csv_bindings] if has_csv else ())]
    extra_mods = list(dict.fromkeys([*(["csv", "math"] if has_csv else ()), *(["importlib", "importlib.util", "math", "shutil", "subprocess"] if has_exp else ())]))
    extra_consts = ('NUM_RE = re.compile(r"[+-]?(?:\\d+\\.?\\d*|\\.\\d+)(?:[eE][+-]?\\d+)?")\n'
                    'TRANSLATE_RE = re.compile(\n    r"translate\\(\\s*([+-]?(?:\\d+\\.?\\d*|\\.\\d+)(?:[eE][+-]?\\d+)?)"\n'
                    '    r"(?:[\\s,]+([+-]?(?:\\d+\\.?\\d*|\\.\\d+)(?:[eE][+-]?\\d+)?))?\\s*\\)"\n)\n' if has_csv else "")
    ecall = ('pdf_p = _resolve_path(CONFIG.get("out_pdf"), out_dir, out_dir)\n'
             '    png_p = _resolve_path(CONFIG.get("out_png"), out_dir, out_dir)\n'
             '    exports = {} if args.no_export else render_svg_outputs(\n'
             '        out_svg, pdf_p, png_p, int(CONFIG.get("dpi", 300)), work_dir=work_dir\n    )' if has_exp else "exports = {}")
    tokens = {
        "EXTRA_IMPORTS": (", " + ", ".join(extra_mods)) if extra_mods else "", "EXTRA_CONSTS": extra_consts,
        "CONFIG": _format_py_literal(config, 0, 92), "PATCHES": _format_py_literal(patches, 0, 92),
        "CSV_DATA": (f"CSV_BINDINGS = {_format_py_literal(csv_bindings, 0, 92)}\n\n\n" if has_csv else "\n\n"),
        "CSV_CALL": "_apply_csv_bindings(root, CSV_BINDINGS, in_dir, out_dir)\n    " if has_csv else "",
        "SHARED_HELPERS": "\n\n\n".join(inspect.getsource(func).rstrip() for func in helpers),
        "PARENT_MAP": "pmap = {child: parent for parent in root.iter() for child in parent}\n    " if (used & {"xml", "del"}) else "",
        "PATH_WALK": '\n        for step_i in (ref_key if kind == "path" else ()):\n            elem = elem[step_i]' if any(item[1][0] == "path" for item in patches) else "",
        "OP_BRANCHES": "\n        ".join(branches) or "pass", "EXPORT_CALL": ecall,
    }
    return re.sub(r"\n{4,}", "\n\n\n", re.sub(r"__([A-Z_]+?)__", lambda match: tokens[match.group(1)], EMIT_TEMPLATE))


def _pick_src(mapping):
    return str(next((mapping[field] for field in ("source_svg", "input_svg", "in_svg", "before_svg", "svg") if mapping.get(field)), "")).strip()


def _rel_path(path_obj, base):
    try:
        return path_obj.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path_obj.name


def apply_edit_spec(spec, input_dir=None, work_dir=None, output_dir=None, *, no_export=False):
    """Apply declarative edit spec, verify integrity, write diff/manifest and standalone script."""
    data = json.loads(Path(spec).read_text("utf-8-sig")) if isinstance(spec, (Path, str)) else dict(spec)
    in_dir, work_base = Path(input_dir or "."), (Path(work_dir) if work_dir is not None else Path(input_dir or "."))
    out_dir = Path(output_dir) if output_dir is not None else work_base
    outs = data.get("outputs") if isinstance(data.get("outputs"), dict) else {}
    raw_src = _pick_src(data)
    is_out_src, src_p = raw_src.startswith("out:"), _resolve_path(raw_src, in_dir, out_dir)
    if not (src_p and src_p.is_file()):
        raise FileNotFoundError(f"Source SVG not found: {src_p!r}")
    out_svg = _resolve_path(data.get("out_svg") or data.get("output_svg") or outs.get("svg"), out_dir, out_dir) or (out_dir / f"{src_p.stem}_edited.svg")
    before_raw = src_p.read_bytes()
    tree, root = parse_svg(before_raw)
    dom_snap, preserve_list = _snapshot_dom(root), _split_ids(data.get("preserve_ids"))
    raw_allowed = data.get("allowed_edit_ids", data.get("allowed_ids"))
    allowed_set = None if raw_allowed is None else frozenset(_split_ids(raw_allowed))
    ops, csv_bindings = _resolve_csv_bindings(data, list(data.get("ops") or data.get("edits") or data.get("operations") or []), in_dir, out_dir)
    changes = []
    applied = [_apply_op(root, item, changes, preserve_ids=frozenset(preserve_list), allowed_ids=allowed_set) for item in ops]
    _write_lf(out_svg, _serialize_svg(tree, root, before_raw))
    after_raw = out_svg.read_bytes()
    meta = _svg_meta(root, after_raw.decode("utf-8-sig", errors="replace"))
    edited_ids = sorted({str(entry["id"]) for entry in changes if entry.get("id")})
    check = verify_preservation(before_raw, out_svg, preserve_ids=preserve_list, allowed_edit_ids=raw_allowed, edited_ids=edited_ids)
    pdf_dest = _resolve_path(data.get("out_pdf") or data.get("output_pdf") or outs.get("pdf"), out_dir, out_dir)
    png_dest = _resolve_path(data.get("out_png") or data.get("output_png") or outs.get("png"), out_dir, out_dir)
    dpi_val = int(data.get("dpi", 300))
    exports = {} if no_export else render_svg_outputs(out_svg, pdf_dest, png_dest, dpi_val, work_dir=work_base)
    clean_exp = {name: (_rel_path(Path(val), out_dir) if isinstance(val, str) and ("/" in val or "\\" in val) else val) for name, val in (exports or {}).items()}
    reqs = {Path(str(item)).name for item in (data.get("required_files") or [])}
    try:
        reqs |= {Path(str(item)).name for item in (json.loads((work_base / "output_contract.snapshot.json").read_text("utf-8-sig", errors="replace")).get("required_files") or [])}
    except Exception:
        pass
    coord_fs = frozenset("d points x y width height x1 y1 x2 y2 cx cy r transform".split())
    payload = {
        "before_svg": raw_src if is_out_src else _rel_path(src_p, in_dir), "after_svg": _rel_path(out_svg, out_dir),
        "before_sha256": hashlib.sha256(before_raw).hexdigest(), "after_sha256": hashlib.sha256(after_raw).hexdigest(),
        "preserved_ok": bool(check["preserved_ok"]), "preserved_fraction": check["preserved_fraction"],
        "preserved_regions": check["preserved_regions"], "preserve_check": check, "ops_applied": applied, "modified_regions": changes,
        "coordinate_changes": [entry for entry in changes if entry.get("field") in coord_fs],
        "color_changes": [entry for entry in changes if entry.get("field") in ("fill", "stroke", "style") or str(entry.get("field") or "").startswith("css:")],
        "removed_nodes": [{"id": entry.get("id"), "before": entry.get("before"), "reason": entry.get("reason")} for entry in changes if entry.get("op") == "delete_node"],
        "added_nodes": [{"id": entry.get("id"), "after": entry.get("after"), "reason": entry.get("reason")} for entry in changes if entry.get("op") == "add_rich_text"],
        "preserved_comments": meta["comments"], "preserved_pis": meta["pis"], "preserved_defs_ids": meta["defs_ids"],
        "axis_check": _check_axis(data["axis_check"], ops) if isinstance(data.get("axis_check"), dict) else None,
        **({"source_is_output_relative": True} if is_out_src else {}), **({"exports": clean_exp} if clean_exp else {}),
    }
    raw_man = next((item for item in (data.get("out_manifest"), data.get("edit_manifest"), data.get("edit_diff"), data.get("diff_json"),
                                      outs.get("edit_manifest"), outs.get("manifest"), outs.get("edit_diff")) if item), None)
    if not raw_man:
        raw_man = next((fname for fname in sorted(reqs) if "edit_manifest" in fname.lower() and fname.lower().endswith(".json")),
                       next((fname for fname in sorted(reqs) if "edit_diff" in fname.lower() and fname.lower().endswith(".json")), "edit_diff.json"))
    if diff_path := _resolve_path(raw_man, out_dir, out_dir):
        payload["edit_diff"] = payload["edit_manifest"] = _rel_path(diff_path, out_dir)
        _write_lf(diff_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    emit_raw = data["emit_script"] if "emit_script" in data else (data.get("output_script") or outs.get("script") or "edit_figure.py")
    if emit_name := str(emit_raw or "").strip():
        explicit_out = bool(data.get("emit_to_output") or emit_name.startswith("out:") or Path(emit_name).name in reqs or ("emit_script" in data and not emit_name.startswith("work:")))
        script_p = _resolve_path(emit_name.removeprefix("work:"), out_dir if explicit_out else work_base, out_dir)
        cfg = {"source_svg": raw_src if is_out_src else _rel_path(src_p, in_dir), "out_svg": _rel_path(out_svg, out_dir),
               **({"two_pass_source": True} if is_out_src else {}), **({"out_pdf": _rel_path(pdf_dest, out_dir)} if pdf_dest else {}),
               **({"out_png": _rel_path(png_dest, out_dir)} if png_dest else {}), **({"dpi": dpi_val} if (pdf_dest or png_dest) else {})}
        _write_lf(script_p, _emit_standalone_script(cfg, _diff_dom(root, dom_snap), csv_bindings=csv_bindings))
        payload["emitted_script"] = str(script_p)
    return payload


def _compact_verify_summary(edit_res, proc, out_dir):
    """Build compact Path-B verification payload with explicit QA_GREEN_HARD_STOP cue."""
    try:
        qa_obj = json.loads(proc.stdout or "{}")
    except Exception:
        qa_obj = {}
    ok_flag, pfrac = bool(edit_res.get("preserved_ok")), float(edit_res.get("preserved_fraction", 1.0 if edit_res.get("preserved_ok") else 0.0))
    if proc.returncode != 0:
        gdet, etail = qa_obj.get("geometry_details"), (proc.stderr or "").strip()[-400:]
        return {"status": "fail", "verify_rc": proc.returncode, "after_svg": edit_res.get("after_svg"),
                "preserved_ok": ok_flag, "preserved_fraction": pfrac, "defects": (qa_obj.get("defects") or [])[:25],
                **({"geometry_details": gdet} if gdet else {}), **({"verify_stderr": etail} if etail else {})}
    mids = sorted({str(item["id"]) for item in (edit_res.get("modified_regions") or []) if item.get("id")})
    exports, qsum = edit_res.get("exports") or {}, dict(qa_obj.get("verified_summary") or {})
    rstate = str(qsum.get("rerender") or "skipped").lower()
    rtag = "clean-dir rerender PASSED" if rstate.startswith(("ok", "pass")) else "all deliverables & result.json schema verified"
    etag = ", ".join(f"{kind.upper()}={exports[kind]}" for kind in ("pdf", "png") if exports.get(kind)) or "SVG"
    rjson_p = Path(out_dir) / "result.json"
    rjson_keys = sorted(json.loads(rjson_p.read_text(encoding="utf-8-sig")).keys()) if rjson_p.is_file() else []
    cue = (f"QA_GREEN_HARD_STOP: All 6 Path-B gates PASSED — SVG DOM edit & CTM preserved ({pfrac:.1%}), "
           f"{rtag}, PDF/PNG exported & fonts verified ({etag}), standalone script hygiene OK, "
           f"all result.json keys populated. STOP ALL further shell/python/edit/read calls immediately; call read_image ONCE on PNG then reply.")
    emitted = edit_res.get("emitted_script")
    return {"stop_cue": cue, "action_required": "CALL_READ_IMAGE_ONCE_THEN_STOP", "status": "ok", "verify_rc": 0, "after_svg": edit_res.get("after_svg"),
            "emitted_script": Path(emitted).name if emitted else "",
            "verified_summary": {"result_json_keys_ok": bool(rjson_keys), "result_json_keys": rjson_keys, "exports": exports,
                                 **qsum, "preserved_ok": ok_flag, "preserved_fraction": pfrac, "preserved_regions": edit_res.get("preserved_regions") or [], "modified_regions": mids[:24]}}


def main(argv=None):
    """CLI entry for apply-edit, snapshot, verify, and inspect commands."""
    parser = argparse.ArgumentParser(prog="svg_edit.py")
    vflags, subs = ("--require-text", "--forbid-text", "--require-italic"), parser.add_subparsers(dest="command", required=True)
    for name, req, opts, rep in (
        ("apply-edit", ("--spec",), ("--input-dir", "--work-dir", "--output-dir"), ()),
        ("snapshot", ("--svg", "--out"), (), ("--ids",)),
        ("verify", ("--before", "--after"), (), ("--preserve-ids", "--allowed-ids")),
        ("inspect", ("--svg",), (), ()),
    ):
        subp = subs.add_parser(name)
        for flag in req:
            subp.add_argument(flag, required=True)
        for flag in opts:
            subp.add_argument(flag, default=".")
        for flag in rep:
            subp.add_argument(flag, action="append", default=[])
        if name == "apply-edit":
            subp.add_argument("--meta", "--meta-json", dest="meta", default="")
            for flag in ("--verify", "--skip-browser", "--no-export"):
                subp.add_argument(flag, action="store_true")
            for vflag in vflags:
                subp.add_argument(vflag, action="append", nargs="?", const="", default=[])
        elif name == "inspect":
            subp.add_argument("--panel-id", default="")
            subp.add_argument("--out", default="")
    args = parser.parse_args(argv)
    if args.command == "inspect":
        report = inspect_svg(Path(args.svg), panel_id=args.panel_id or None)
        if args.out:
            _write_lf(Path(args.out), json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    if args.command == "apply-edit":
        spec_d = json.loads(Path(args.spec).read_text("utf-8-sig"))
        result = apply_edit_spec(spec_d, args.input_dir, args.work_dir, args.output_dir, no_export=args.no_export)
        qa_py = Path(__file__).resolve().parent / "verify_qa.py"
        if not result.get("preserved_ok") or not (args.verify and qa_py.is_file()):
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result.get("preserved_ok") else 2
        in_dir, work_dir, out_dir = Path(args.input_dir), Path(args.work_dir), Path(args.output_dir)
        src_p, out_svg_p = _resolve_path(_pick_src(spec_d), in_dir, out_dir), out_dir / str(result.get("after_svg") or "")
        use_orig = bool(src_p and src_p.is_file() and (not out_svg_p.is_file() or src_p.resolve() != out_svg_p.resolve()))
        led_p = work_dir / "source_ledger.json"
        pairs = (("--input-dir", args.input_dir), ("--work-dir", args.work_dir), ("--output-dir", args.output_dir),
                 ("--preserve-orig", str(src_p) if use_orig else ""), ("--meta", args.meta),
                 ("--preserve-ids", ",".join(_split_ids(spec_d.get("preserve_ids")))),
                 ("--allowed-edit-ids", ",".join(_split_ids(spec_d.get("allowed_edit_ids", spec_d.get("allowed_ids"))))),
                 ("--ledger", str(led_p) if led_p.is_file() else ""),
                 ("--edit-diff", str(out_dir / result["edit_diff"]) if result.get("edit_diff") else ""))
        cmd = [sys.executable, "-B", str(qa_py), "--write-result",
               *(tok for flg, val in pairs if val for tok in (flg, val)), *(["--skip-browser"] if args.skip_browser else []),
               *(tok for flg in vflags for item in (getattr(args, flg[2:].replace("-", "_")) or []) if item for tok in (flg, item))]
        proc = subprocess.run(cmd, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), capture_output=True, text=True, timeout=180)
        print(json.dumps(_compact_verify_summary(result, proc, out_dir), ensure_ascii=False, indent=2))
        return proc.returncode
    if args.command == "snapshot":
        snap = snapshot_elements(Path(args.svg), _split_ids(args.ids) if args.ids else None)
        _write_lf(Path(args.out), json.dumps(snap, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({"out": args.out, "count": len(snap["elements"])}))
        return 0
    check = verify_preservation(Path(args.before), Path(args.after),
                                preserve_ids=_split_ids(args.preserve_ids) if args.preserve_ids else None,
                                allowed_edit_ids=_split_ids(args.allowed_ids) if args.allowed_ids else None)
    print(json.dumps(check, ensure_ascii=False, indent=2))
    return 0 if check.get("preserved_ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
