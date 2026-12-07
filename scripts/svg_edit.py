"""Source-preserving SVG editor, canonical SHA-256 verifier, and fast exporter.

Preserves XML comments, processing instructions, stylesheets, and frozen panels,
verifies ancestor CTM and subtree hashes, and exports via fast vector CLIs
(`rsvg-convert` -> `inkscape` -> `pdftoppm` -> Playwright Chromium fallback).
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import importlib.util
import io
import json
import math
import os
import pprint
import re
import shutil
import subprocess
from pathlib import Path

try:
    from lxml import etree as xml_et

    HAS_LXML = True
except ImportError:
    import xml.etree.ElementTree as xml_et

    HAS_LXML = False

SVG_NS = "http://www.w3.org/2000/svg"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
IDENTITY_CTM = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
NEG_ZERO_RE = re.compile(r"(?<![\w.])-(?:0+(?:\.0*)?|\.0+)(?![\w.])")
CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
NUM_ATTRS = frozenset(
    "x y cx cy r rx ry dx dy width height x1 y1 x2 y2 opacity stroke-width offset".split()
)
OP_ALIASES = {
    "edit_bar": "update_bar", "edit_point": "update_point", "move_point": "update_point",
    "edit_text": "set_text", "update_text": "set_text", "move_group": "translate_group",
}
EMIT_TEMPLATE = '''"""Reproducible source-preserving SVG figure edit script."""
import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path

EDIT_SPEC = {spec_literal}


def main(argv=None):
    """Apply EDIT_SPEC via svg_edit.py and print JSON summary."""
    parser = argparse.ArgumentParser()
    for flag in ("--input-dir", "--work-dir", "--output-dir"):
        parser.add_argument(flag, default=".")
    parser.add_argument("--skill-root", default="")
    args = parser.parse_args(argv)
    here = Path(__file__).resolve().parent
    roots = [Path(args.skill_root) / "scripts"] if args.skill_root else []
    for folder in roots + [here, here / "scripts", here.parent / "scripts"]:
        if (folder / "svg_edit.py").is_file() and str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
            break
    from svg_edit import apply_edit_spec

    res = apply_edit_spec(
        dict(EDIT_SPEC, emit_script=None), args.input_dir, args.work_dir, args.output_dir
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("preserved_ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _zero(value, tol=1e-12):
    number = float(value)
    return 0.0 if abs(number) < tol else number


def _fmt_num(value, digits=4):
    text = f"{_zero(value):.{digits}f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _to_num(value):
    if value is None or isinstance(value, bool):
        return None
    match = NUM_RE.match(str(value).strip())
    number = float(match.group(0)) if match else None
    return number if (number is not None and math.isfinite(number)) else None


def _split_ids(items):
    seq = [] if not items else ([items] if isinstance(items, str) else list(items))
    return list(dict.fromkeys(
        token.strip() for item in seq for token in str(item).split(",") if token.strip()
    ))


def _style_map(text):
    props = {}
    for chunk in (text or "").split(";"):
        if ":" in chunk:
            prop, value = chunk.split(":", 1)
            if prop.strip() and value.strip():
                props[prop.strip().lower()] = value.strip()
    return props


def _merge_css(decls, updates):
    merged = dict(decls)
    for prop, value in updates.items():
        clean = str(prop).strip().lower()
        if value is None or not str(value).strip():
            merged.pop(clean, None)
        else:
            merged[clean] = str(value).strip()
    return merged


def _fmt_css(decls):
    return "; ".join(f"{prop}: {value}" for prop, value in decls.items())


def _local_tag(node):
    tag = getattr(node, "tag", None)
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _id_map(root):
    return {node.get("id"): node for node in root.iter() if _local_tag(node) and node.get("id")}


def _dump_json(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _write_lf(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\r\n", "\n").replace("\r", "\n").encode())


def _add_child(parent, local, attrs=None):
    ptag = getattr(parent, "tag", "")
    prefix = (ptag.split("}", 1)[0] + "}") if "}" in ptag else ""
    child = xml_et.SubElement(parent, f"{prefix}{local}")
    child.attrib.update(attrs or {})
    return child


def _ancestors(node, root=None, include_self=False):
    pmap = None if (HAS_LXML or root is None) else {
        child: parent for parent in root.iter() for child in parent
    }
    chain, cur = [], (
        node if include_self else (node.getparent() if HAS_LXML else (pmap or {}).get(node))
    )
    while cur is not None:
        chain.append(cur)
        cur = cur.getparent() if HAS_LXML else (pmap or {}).get(cur)
    return list(reversed(chain))


def parse_svg(svg_path):
    """Load an SVG file or bytes while preserving XML comments and PIs."""
    raw = (
        bytes(svg_path) if isinstance(svg_path, (bytes, bytearray))
        else Path(svg_path).read_bytes()
    )
    if HAS_LXML:
        parser = xml_et.XMLParser(remove_comments=False, remove_pis=False, huge_tree=True)
        tree = xml_et.parse(io.BytesIO(raw), parser=parser)
        return tree, tree.getroot()
    builder = xml_et.TreeBuilder(insert_comments=True, insert_pis=True)
    root = xml_et.fromstring(raw, parser=xml_et.XMLParser(target=builder))
    return xml_et.ElementTree(root), root


def multiply_ctm(first, second):
    """Multiply two SVG 2D affine matrices (a, b, c, d, e, f)."""
    fa0, fb0, fc0, fd0, fe0, ff0 = first
    sa0, sb0, sc0, sd0, se0, sf0 = second
    return (
        _zero(fa0 * sa0 + fc0 * sb0), _zero(fb0 * sa0 + fd0 * sb0),
        _zero(fa0 * sc0 + fc0 * sd0), _zero(fb0 * sc0 + fd0 * sd0),
        _zero(fa0 * se0 + fc0 * sf0 + fe0), _zero(fb0 * se0 + fd0 * sf0 + ff0),
    )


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
        if (transform_str[cursor : match.start()].strip(" \t\r\n,")
                or NUM_RE.sub("", body).strip(" \t\r\n,")):
            raise ValueError(f"Bad transform: {transform_str!r}")
        func, vals = match.group(1), [_zero(float(token)) for token in NUM_RE.findall(body)]
        count = len(vals)
        if func == "matrix" and count == 6:
            step = tuple(vals)
        elif func == "translate" and count in (1, 2):
            step = (1.0, 0.0, 0.0, 1.0, vals[0], vals[1] if count == 2 else 0.0)
        elif func == "scale" and count in (1, 2):
            step = (vals[0], 0.0, 0.0, vals[1] if count == 2 else vals[0], 0.0, 0.0)
        elif func == "rotate" and count in (1, 3):
            rad = math.radians(vals[0])
            cosv, sinv = _zero(math.cos(rad)), _zero(math.sin(rad))
            cxv, cyv = (vals[1], vals[2]) if count == 3 else (0.0, 0.0)
            step = (
                cosv, sinv, _zero(-sinv), cosv,
                _zero(cxv - cosv * cxv + sinv * cyv), _zero(cyv - sinv * cxv - cosv * cyv),
            )
        elif func in ("skewX", "skewY") and count == 1:
            tanv = _zero(math.tan(math.radians(vals[0])))
            step = ((1.0, 0.0, tanv, 1.0, 0.0, 0.0) if func == "skewX"
                    else (1.0, tanv, 0.0, 1.0, 0.0, 0.0))
        else:
            raise ValueError(f"Bad transform: {func!r}")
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
    if local in NUM_ATTRS and NUM_RE.fullmatch(text):
        return _fmt_num(float(text), 6)
    return NEG_ZERO_RE.sub("0", text)


def _canonical_bytes(node, root=None, keep_space=None, skip_ids=None, skip_style=False):
    if callable(getattr(node, "tag", None)):
        text = node.text or ""
        return (f"<?{node.target} {text}?>" if hasattr(node, "target")
                else f"<!--{text}-->").encode()
    if skip_ids and node.get("id") in skip_ids:
        return b""
    if skip_style and _local_tag(node) == "style":
        return b"<STYLE/>"
    if keep_space is None:
        flags = [anc.get(XML_SPACE) for anc in _ancestors(node, root, True) if anc.get(XML_SPACE)]
        keep = bool(flags and flags[-1].strip() == "preserve")
    else:
        own = node.get(XML_SPACE)
        keep = keep_space if not own else (own.strip() == "preserve")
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
    parts.append(f"</{node.tag}>".encode())
    return b"".join(parts)


def canonical_element_hash(element, *, include_ancestor_ctm=True, root=None):
    """Compute SHA-256 of subtree (incl. comments/PIs) and ancestor CTM."""
    digest = hashlib.sha256()
    if include_ancestor_ctm:
        try:
            sig = ",".join(
                f"{round(_zero(number, 1e-9), 6):.6f}"
                for number in compute_ancestor_ctm(element, root)
            )
        except ValueError:
            sig = "raw:" + "|".join(
                str(node.get("transform") or "") for node in _ancestors(element, root)
            )
        digest.update(f"CTM:{sig}\n".encode())
    digest.update(_canonical_bytes(element, root))
    return digest.hexdigest()


def snapshot_elements(svg_path, element_ids=None):
    """Capture canonical SHA-256 and ancestor CTM entries for SVG IDs."""
    raw = Path(svg_path).read_bytes()
    root = parse_svg(raw)[1]
    nodes = _id_map(root)
    wanted = _split_ids(element_ids) if element_ids is not None else sorted(nodes)
    items = {}
    for item_id in wanted:
        node = nodes.get(item_id)
        ctm = ([round(_zero(number, 1e-9), 6) for number in compute_ancestor_ctm(node, root)]
               if node is not None else [])
        items[item_id] = {
            "hash": "" if node is None else canonical_element_hash(node, root=root),
            "ancestor_ctm": ctm, "found": node is not None,
        }
    return {
        "svg_sha256": hashlib.sha256(raw).hexdigest(),
        "viewBox": (root.get("viewBox") or "").strip(),
        "elements": items, "all_ids": sorted(nodes),
    }


def _css_rules(root):
    rules = {}
    for elem in root.iter():
        if _local_tag(elem) == "style":
            stripped = re.sub(r"/\*.*?\*/", "", elem.text or "", flags=re.S)
            for group, decl in CSS_RULE_RE.findall(stripped):
                for selector in group.split(","):
                    if selector.strip():
                        rules.setdefault(" ".join(selector.split()), {}).update(_style_map(decl))
    return rules


def _node_hit(selector, node):
    tail = re.split(r"[\s>+~]+", selector.strip())[-1].split(":", 1)[0].split("[", 1)[0]
    tag = _local_tag(node)
    if not tag or tail in ("", "*"):
        return bool(tag)
    id_hit, tag_hit = re.search(r"#([\w-]+)", tail), re.match(r"^([A-Za-z_][\w-]*)", tail)
    classes = set((node.get("class") or "").split())
    return not (
        (id_hit and node.get("id") != id_hit.group(1))
        or (tag_hit and tag_hit.group(1) != tag)
        or any(cls not in classes for cls in re.findall(r"\.([\w-]+)", tail))
    )


def verify_preservation(
    before_svg_or_snap, after_svg, *, preserve_ids=None, allowed_edit_ids=None
):
    """Verify frozen IDs, ancestor CTMs, viewBox, CSS scope, and allowed edits."""
    snap = (
        before_svg_or_snap if isinstance(before_svg_or_snap, dict)
        else (json.loads(Path(before_svg_or_snap).read_text("utf-8"))
              if str(before_svg_or_snap).lower().endswith(".json") else None)
    )
    broot = None if snap is not None else parse_svg(before_svg_or_snap)[1]
    aroot = parse_svg(after_svg)[1]
    bmap, amap = ({} if broot is None else _id_map(broot)), _id_map(aroot)
    selems = snap.get("elements", {}) if snap else {}
    checked = list(selems) if (snap and preserve_ids is None) else _split_ids(preserve_ids)
    old_vb = (snap.get("viewBox") if snap else broot.get("viewBox")) or ""
    vb_diff = (old_vb.strip() != (aroot.get("viewBox") or "").strip()) and (
        snap is None or "viewBox" in snap
    )
    ocss, ncss = (_css_rules(broot), _css_rules(aroot)) if broot is not None else ({}, {})
    diff_css = {
        selector for selector in set(ocss) | set(ncss) if ocss.get(selector) != ncss.get(selector)
    }
    mismatches, missing, kept = [], [], []
    for frozen_id in checked:
        anode, bnode = amap.get(frozen_id), bmap.get(frozen_id)
        record = selems.get(frozen_id) if snap is not None else None
        if anode is None or ((not (record and record.get("found"))) if snap else bnode is None):
            missing.append(frozen_id)
            continue
        ohash = record["hash"] if record else canonical_element_hash(bnode, root=broot)
        nhash = canonical_element_hash(anode, root=aroot)
        if ohash != nhash:
            actm = [round(_zero(number, 1e-9), 6) for number in compute_ancestor_ctm(anode, aroot)]
            same = (
                _canonical_bytes(bnode, broot) == _canonical_bytes(anode, aroot)
                if broot is not None else bool(record and record.get("ancestor_ctm") != actm)
            )
            mismatches.append({
                "id": frozen_id, "reason": "ancestor_ctm_changed" if same else "subtree_changed",
                "before_hash": ohash, "after_hash": nhash,
            })
        elif vb_diff:
            mismatches.append({"id": frozen_id, "reason": "viewbox_changed"})
        elif bnode is not None and any(
            _node_hit(selector, child) for selector in diff_css for child in bnode.iter()
        ):
            mismatches.append({"id": frozen_id, "reason": "css_rule_changed"})
        else:
            kept.append(frozen_id)
    unauth = _find_unauth(broot, aroot, bmap, amap, snap, checked, diff_css, allowed_edit_ids)
    passed = not (mismatches or missing or unauth)
    return {
        "preserved_ok": passed, "checked_ids": checked, "mismatches": mismatches,
        "unauthorized_edits": unauth, "missing_ids": missing,
        "source_preserving_verified": passed, "preserved_regions": kept,
        "unchanged_element_count": len(kept),
        "violations": [
            *(f"Missing {item}" for item in missing),
            *(f"{item['id']}: {item['reason']}" for item in mismatches),
            *(f"Unauthorized {item}" for item in unauth),
        ],
    }


def _find_unauth(broot, aroot, bmap, amap, snap, checked, diff_css, allowed_ids):
    if allowed_ids is None:
        return []
    allow, frozen = frozenset(_split_ids(allowed_ids)), frozenset(checked)

    def _in_ids(node, doc, ids):
        return node is not None and any(anc.get("id") in ids for anc in _ancestors(node, doc, True))

    if broot is None:
        selems = snap.get("elements", {})
        changed = {
            elem_id for elem_id, record in selems.items()
            if (record.get("found") and elem_id not in allow
                    and not _in_ids(amap.get(elem_id), aroot, allow)
                    and (elem_id not in amap
                         or canonical_element_hash(amap[elem_id], root=aroot) != record["hash"]))
        }
        return sorted(changed | {
            elem_id for elem_id in set(amap) - set(snap.get("all_ids", selems))
            if not _in_ids(amap[elem_id], aroot, allow)
        })
    css_ok = True
    for selector in diff_css:
        hits = [
            (elem, doc) for doc in (broot, aroot) for elem in doc.iter()
            if _node_hit(selector, elem)
        ]
        if not hits or any(
            not _in_ids(elem, doc, allow) or _in_ids(elem, doc, frozen) for elem, doc in hits
        ):
            css_ok = False
            break
    if (_canonical_bytes(broot, skip_ids=allow, skip_style=css_ok)
            == _canonical_bytes(aroot, skip_ids=allow, skip_style=css_ok)):
        return []
    anc_ok = {
        anc.get("id") for elem_id in allow for doc, imap in ((broot, bmap), (aroot, amap))
        if elem_id in imap for anc in _ancestors(imap[elem_id], doc) if anc.get("id")
    }
    return [
        elem_id for elem_id in sorted(set(bmap) | set(amap))
        if elem_id not in allow and elem_id not in anc_ok
        and not _in_ids(bmap.get(elem_id), broot, allow)
        and not _in_ids(amap.get(elem_id), aroot, allow)
        and (elem_id not in bmap or elem_id not in amap
             or canonical_element_hash(bmap[elem_id], root=broot)
             != canonical_element_hash(amap[elem_id], root=aroot))
    ] or ["unlisted_node_or_comment"]


def _parse_subpaths(d_attr):
    text, cursor, subs, straight = (d_attr or ""), 0, [], True
    cur_x = cur_y = start_x = start_y = 0.0
    active, command, sep_re = None, "", re.compile(r"[\s,]*")
    arities = {
        "H": (0,), "V": (0,), "C": (0,) * 6, "S": (0,) * 4,
        "Q": (0,) * 4, "A": (0, 0, 0, 1, 1, 0, 0),
    }
    while True:
        cursor = sep_re.match(text, cursor).end()
        if cursor >= len(text):
            break
        if text[cursor] in "MmLlHhVvCcSsQqTtAaZz":
            command, cursor = text[cursor], cursor + 1
        elif not command:
            break
        code, rel = command.upper(), command.islower()
        if code == "Z":
            if active:
                active["closed"] = True
            cur_x, cur_y, command = start_x, start_y, ""
            continue
        vals = []
        for flag in arities.get(code, (0, 0)):
            cursor = sep_re.match(text, cursor).end()
            match = re.match(r"[01]" if flag else NUM_RE.pattern, text[cursor:])
            if not match:
                vals = None
                break
            cursor += match.end()
            vals.append(float(match.group(0)))
        if vals is None:
            break
        straight = straight and code in "MLHV"
        if code == "H":
            cur_x = cur_x + vals[0] if rel else vals[0]
        elif code == "V":
            cur_y = cur_y + vals[0] if rel else vals[0]
        else:
            cur_x = cur_x + vals[-2] if rel else vals[-2]
            cur_y = cur_y + vals[-1] if rel else vals[-1]
        if code == "M":
            active = {"points": [(cur_x, cur_y)], "closed": False}
            subs.append(active)
            start_x, start_y, command = cur_x, cur_y, ("l" if rel else "L")
        elif active is not None:
            active["points"].append((cur_x, cur_y))
    return subs, straight


def parse_path_vertices(d_attr):
    """Extract subpath vertex lists from an SVG <path d='...'> string."""
    return [part["points"] for part in _parse_subpaths(d_attr)[0] if part["points"]]


def _fmt_path(subs):
    return " ".join(
        " ".join(
            [f"M {_fmt_num(part['points'][0][0])} {_fmt_num(part['points'][0][1])}"]
            + [f"L {_fmt_num(point[0])} {_fmt_num(point[1])}" for point in part["points"][1:]]
            + (["Z"] if part.get("closed") else [])
        )
        for part in subs if part["points"]
    )


def _rect_bbox(shape):
    tag = _local_tag(shape)
    if tag == "rect":
        left, top = _to_num(shape.get("x")) or 0.0, _to_num(shape.get("y")) or 0.0
        wide, tall = _to_num(shape.get("width")) or 0.0, _to_num(shape.get("height")) or 0.0
        return (left, top, left + wide, top + tall)
    if tag == "polygon":
        nums = [float(token) for token in NUM_RE.findall(shape.get("points") or "")]
        points = list(zip(nums[0::2], nums[1::2]))
    elif tag == "path":
        subs, straight = _parse_subpaths(shape.get("d") or "")
        points = subs[0]["points"] if (straight and len(subs) == 1) else []
    else:
        return None
    if len(points) >= 2 and math.hypot(
        points[0][0] - points[-1][0], points[0][1] - points[-1][1]
    ) < 1e-6:
        points = points[:-1]
    if len(points) < 4:
        return None
    return (
        min(point[0] for point in points), min(point[1] for point in points),
        max(point[0] for point in points), max(point[1] for point in points),
    )


def find_target(root, selector):
    """Resolve one SVG element from ID string, #id/.cls/tag[i], or dict."""
    if isinstance(selector, str):
        query = selector.strip()
        if not query:
            return None
        if query.startswith("."):
            return find_target(root, {"css_class": query[1:]})
        match = re.match(r"^([A-Za-z_][\w-]*)\[(\d+)\]$", query)
        if match:
            return find_target(root, {"tag": match.group(1), "nth": int(match.group(2))})
        want = query[1:] if query.startswith("#") else query
        return next(
            (node for node in root.iter() if _local_tag(node) and node.get("id") == want), None
        )
    if not isinstance(selector, dict):
        return None
    scope = find_target(root, str(selector["panel_id"])) if selector.get("panel_id") else root
    if scope is None:
        return None
    if selector.get("id"):
        return find_target(scope, str(selector["id"]))
    wtag = str(selector.get("tag") or "").strip()
    wcls = str(selector.get("css_class") or selector.get("class") or "").strip()
    wtxt = selector.get("text_contains")
    wattr = selector.get("attr") if isinstance(selector.get("attr"), dict) else {}
    hits = [
        node for node in scope.iter()
        if _local_tag(node) and (not wtag or _local_tag(node) == wtag)
        and (wtag or wtxt is None or _local_tag(node) in ("text", "tspan", "title", "desc"))
        and (not wcls or wcls in (node.get("class") or "").split())
        and (wtxt is None or str(wtxt) in "".join(node.itertext()))
        and all(node.get(str(name)) == str(value) for name, value in wattr.items())
    ]
    nth = int(selector.get("nth", selector.get("index", 0)))
    return hits[nth] if (-len(hits) <= nth < len(hits)) else None


def _contrast_ink(color):
    raw = (color or "").strip().lower()
    hex_m = re.match(r"^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$", raw)
    rgb_m = re.match(r"^rgba?\(\s*([^)]+)\)$", raw)
    if hex_m:
        digits, step = hex_m.group(1), (1 if len(hex_m.group(1)) == 3 else 2)
        rgb = tuple(int(digits[idx : idx + step] * (3 - step), 16) for idx in (0, step, 2 * step))
    elif rgb_m:
        nums = [float(item) for item in NUM_RE.findall(rgb_m.group(1))[:3]]
        rgb = tuple(max(0, min(255, round(value))) for value in nums) if len(nums) == 3 else None
    else:
        rgb = {"black": (0, 0, 0), "white": (255, 255, 255), "navy": (0, 0, 128)}.get(raw)
    if not rgb:
        return "#111827"
    lin = [
        (chan / 255) / 12.92 if chan <= 10 else ((chan / 255 + 0.055) / 1.055) ** 2.4
        for chan in rgb
    ]
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    dark = (max(lum, 0.008568) + 0.05) / (min(lum, 0.008568) + 0.05)
    return "#FFFFFF" if (1.05 / (lum + 0.05)) > dark else "#111827"


def _fill_rich(parent, chunk):
    for child in list(parent):
        parent.remove(child)
    runs = [seg for seg in re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*)", chunk) if seg]
    if not any(token.startswith("*") and token.endswith("*") and len(token) > 2 for token in runs):
        parent.text = chunk
        return
    parent.set(XML_SPACE, "preserve")
    parent.text, prev = "", None
    for token in runs:
        if token.startswith("**") and token.endswith("**") and len(token) > 4:
            prev = _add_child(parent, "tspan", {"font-weight": "bold"})
            prev.text = token[2:-2]
        elif token.startswith("*") and token.endswith("*") and len(token) > 2:
            prev = _add_child(parent, "tspan", {"font-style": "italic"})
            prev.text = token[1:-1]
        elif prev is None:
            parent.text += token
        else:
            prev.tail = (prev.tail or "") + token


def _apply_text(target, text, changes, op_name, reason, span_index=None):
    node = target if _local_tag(target) in ("text", "tspan") else next(
        (elem for elem in target.iter() if _local_tag(elem) in ("text", "tspan")), None
    )
    if node is None:
        raise ValueError(f"No <text> in {target.get('id')!r}")
    before = "".join(node.itertext())
    if text != text.strip() or "  " in text:
        node.set(XML_SPACE, "preserve")
    spans = [child for child in node if _local_tag(child) == "tspan"]
    if span_index is not None:
        _fill_rich(spans[span_index], text)
    elif "\n" in text:
        lines = text.split("\n")
        base_x = (spans[0].get("x") if spans else None) or node.get("x")
        base_dy = (spans[1].get("dy") if len(spans) > 1 else None) or "1.2em"
        node.text = node.text if spans else ""
        for idx, line in enumerate(lines):
            attrs = {}
            if base_x is not None:
                attrs["x"] = base_x
            if idx > 0 or spans:
                attrs["dy"] = base_dy
            _fill_rich(spans[idx] if idx < len(spans) else _add_child(node, "tspan", attrs), line)
        for extra in spans[len(lines):]:
            node.remove(extra)
    elif spans and not (node.text or "").strip() and not re.search(r"\*[^*]+\*", text):
        _fill_rich(spans[0], text)
        for extra in spans[1:]:
            _fill_rich(extra, "")
    else:
        _fill_rich(node, text)
    after = "".join(node.itertext())
    if before != after:
        changes.append({
            "id": node.get("id") or target.get("id") or "text", "op": op_name,
            "field": "text", "before": before, "after": after, "reason": reason,
        })


def _pick_shape(node, tags):
    if _local_tag(node) in tags:
        return node
    return (
        next((sub for sub in node.iter() if sub is not node and _local_tag(sub) in tags), None)
        if _local_tag(node) == "g" else None
    )


def _shift_err(node, low_px, high_px, vert, log_fn):
    loval, hival, etag = min(low_px, high_px), max(low_px, high_px), _local_tag(node)
    ax1, ax2 = ("y1", "y2") if vert else ("x1", "x2")
    if etag in ("line", "g"):
        lines = [node] if etag == "line" else [
            sub for sub in node.iter() if _local_tag(sub) == "line"
        ]
        rows = [
            (line, _to_num(line.get(ax1)) or 0.0, _to_num(line.get(ax2)) or 0.0) for line in lines
        ]
        vals = [number for _, first, second in rows for number in (first, second)]
        mid = 0.5 * (min(vals) + max(vals)) if vals else 0.0
        for line, first, second in rows:
            cap = loval if 0.5 * (first + second) <= mid else hival
            pair = (loval, hival) if (etag == "line" or abs(second - first) > 1e-4) else (cap, cap)
            log_fn(line, ax1, _fmt_num(pair[0]))
            log_fn(line, ax2, _fmt_num(pair[1]))
    elif etag == "path":
        subs, straight = _parse_subpaths(node.get("d") or "")
        coords = [point[1] if vert else point[0] for part in subs for point in part["points"]]
        if not (straight and coords):
            return
        mid = 0.5 * (min(coords) + max(coords))
        for part in subs:
            points = part["points"]
            if len(points) < 2:
                continue
            axis = [point[1] if vert else point[0] for point in points]
            if max(axis) - min(axis) > 1e-4:
                mean = sum(point[0] if vert else point[1] for point in points) / len(points)
                part["points"] = (
                    [(mean, loval), (mean, hival)] if vert else [(loval, mean), (hival, mean)]
                )
            else:
                cap = loval if axis[0] <= mid else hival
                part["points"] = [(point[0], cap) if vert else (cap, point[1]) for point in points]
        log_fn(node, "d", _fmt_path(subs))


def _edit_css_rule(root, spec, changes, op_name, reason):
    want = " ".join(str(
        spec.get("css_selector") or f".{str(spec['class_name']).lstrip('.')}"
    ).split())
    updates = spec.get("style") or spec.get("props") or {}
    snode = next((elem for elem in root.iter() if _local_tag(elem) == "style"), None)
    snode = _add_child(root, "style", {"type": "text/css"}) if snode is None else snode
    old_css, found = snode.text or "", False

    def _repl(match):
        nonlocal found
        sels = [" ".join(seg.split()) for seg in match.group(1).split(",") if seg.strip()]
        if want not in sels:
            return match.group(0)
        found = True
        decls, rest = _style_map(match.group(2)), [seg for seg in sels if seg != want]
        head = f"{', '.join(rest)} {{ {_fmt_css(decls)}; }}\n" if rest else ""
        return f"{head}{want} {{ {_fmt_css(_merge_css(decls, updates))}; }}"

    new_css = CSS_RULE_RE.sub(_repl, old_css)
    if not found:
        body = _fmt_css(_merge_css({}, updates))
        new_css = f"{old_css.rstrip()}\n{want} {{ {body}; }}\n".lstrip("\n")
    snode.text = new_css
    if old_css != new_css:
        changes.append({
            "id": snode.get("id") or f"style:{want}", "op": op_name, "field": f"css:{want}",
            "before": old_css.strip()[:80], "after": new_css.strip()[:80], "reason": reason,
        })


def _xy_from_spec(spec):
    dst_x = _to_num(spec.get("new_x", spec.get("x", spec.get("cx"))))
    dst_y = _to_num(spec.get("new_y", spec.get("y", spec.get("cy"))))
    value, base, rate = (
        _to_num(spec.get("new_value")), _to_num(spec.get("baseline")),
        _to_num(spec.get("px_per_unit")),
    )
    vert = str(spec.get("orientation", "v")).lower() in ("v", "vertical")
    if None not in (value, base, rate):
        cursor = (base - value * rate) if vert else (base + value * rate)
        dst_y = cursor if (vert and dst_y is None) else dst_y
        dst_x = cursor if (not vert and dst_x is None) else dst_x
    return dst_x, dst_y


def _apply_op(root, spec, changes):
    raw_op = str(spec.get("op") or spec.get("action") or spec.get("type") or "").strip()
    op_name, reason = OP_ALIASES.get(raw_op, raw_op), str(spec.get("reason") or raw_op)

    def _log(node, attr, value):
        prev = node.get(attr)
        node.attrib.pop(attr, None) if value is None else node.set(attr, value)
        if prev != value:
            changes.append({
                "id": node.get("id") or _local_tag(node), "op": op_name,
                "field": attr, "before": prev, "after": value, "reason": reason,
            })

    def _paint(node, prop, value):
        style = _style_map(node.get("style"))
        if prop in style:
            _log(node, "style", _fmt_css(_merge_css(style, {prop: value})) or None)
        else:
            _log(node, prop, value)

    def _label(target, in_group=True):
        label = find_target(root, spec.get("label_target"))
        if label is None and in_group and _local_tag(target) == "g":
            label = _pick_shape(target, ("text",))
        if label is not None and spec.get("label_text") is not None:
            _apply_text(label, str(spec["label_text"]), changes, op_name, reason)
        return label

    if op_name == "set_style" and (spec.get("class_name") or spec.get("css_selector")):
        _edit_css_rule(root, spec, changes, op_name, reason)
        return op_name
    tgt_key = (spec.get("target") or spec.get("id") or spec.get("element_id")
               or spec.get("selector"))
    target = find_target(root, tgt_key)
    if target is None:
        raise KeyError(f"Target not found: {tgt_key!r}")
    if op_name == "update_bar":
        shape = _pick_shape(target, ("rect", "path", "polygon"))
        bbox = _rect_bbox(shape) if shape is not None else None
        val, base, rate = (
            _to_num(spec.get("new_value")), _to_num(spec.get("baseline")),
            _to_num(spec.get("px_per_unit")),
        )
        if shape is None or bbox is None or None in (val, base, rate):
            raise ValueError("update_bar missing shape/value/baseline/px_per_unit")
        vert = str(spec.get("orientation", "v")).lower() in ("v", "vertical")
        tip = (base - val * rate) if vert else (base + val * rate)
        xlo, xhi = (bbox[0], bbox[2]) if vert else (min(base, tip), max(base, tip))
        ylo, yhi = (min(base, tip), max(base, tip)) if vert else (bbox[1], bbox[3])
        corners, tag = [(xlo, ylo), (xhi, ylo), (xhi, yhi), (xlo, yhi)], _local_tag(shape)
        if tag == "rect":
            box_attrs = (("x", xlo), ("y", ylo), ("width", xhi - xlo), ("height", yhi - ylo))
            for attr, number in box_attrs:
                _log(shape, attr, _fmt_num(number))
        elif tag == "polygon":
            pts_str = " ".join(f"{_fmt_num(point[0])},{_fmt_num(point[1])}" for point in corners)
            _log(shape, "points", pts_str)
        else:
            _log(shape, "d", _fmt_path([{"points": corners, "closed": True}]))
        err_node = find_target(root, spec.get("err_target"))
        elo, ehi = _to_num(spec.get("err_low")), _to_num(spec.get("err_high"))
        esd = _to_num(spec.get("err_sd", spec.get("new_sd")))
        if err_node is not None and (esd is not None or None not in (elo, ehi)):
            dlo = (val - esd) if (elo is None and esd is not None) else float(elo)
            dhi = (val + esd) if (ehi is None and esd is not None) else float(ehi)
            low_px = (base - dlo * rate) if vert else (base + dlo * rate)
            high_px = (base - dhi * rate) if vert else (base + dhi * rate)
            _shift_err(err_node, low_px, high_px, vert, _log)
        label = _label(target, in_group=("label_text" in spec))
        offset, axis = _to_num(spec.get("label_offset")), ("y" if vert else "x")
        if label is not None and offset is not None and _to_num(label.get(axis)) is not None:
            _log(label, axis, _fmt_num((tip - offset) if (vert and val >= 0) else (tip + offset)))
    elif op_name == "update_point":
        shape = _pick_shape(target, ("circle", "ellipse", "path"))
        dst_x, dst_y = _xy_from_spec(spec)
        dst_r = _to_num(spec.get("radius", spec.get("r")))
        if shape is None or (dst_x is None and dst_y is None and dst_r is None):
            raise ValueError("update_point missing marker shape or coordinates")
        if _local_tag(shape) in ("circle", "ellipse"):
            for attr, cursor in (("cx", dst_x), ("cy", dst_y), ("r", dst_r)):
                if cursor is not None and (attr != "r" or _local_tag(shape) == "circle"):
                    _log(shape, attr, _fmt_num(cursor))
        else:
            subs, straight = _parse_subpaths(shape.get("d") or "")
            points = [point for part in subs for point in part["points"]]
            dx_v = 0.0 if dst_x is None else dst_x - 0.5 * (
                min(point[0] for point in points) + max(point[0] for point in points)
            )
            dy_v = 0.0 if dst_y is None else dst_y - 0.5 * (
                min(point[1] for point in points) + max(point[1] for point in points)
            )
            if straight:
                for part in subs:
                    part["points"] = [
                        (point[0] + dx_v, point[1] + dy_v) for point in part["points"]
                    ]
                _log(shape, "d", _fmt_path(subs))
            else:
                prev = (shape.get("transform") or "").strip()
                step = f"translate({_fmt_num(dx_v)}, {_fmt_num(dy_v)})"
                _log(shape, "transform", f"{step} {prev}".strip())
    elif op_name == "update_polyline_vertex":
        shape = _pick_shape(target, ("polyline", "polygon", "path"))
        dst_x, dst_y = _xy_from_spec(spec)
        vidx = int(spec.get("index", spec.get("vertex_index", 0)))
        if shape is None or (dst_x is None and dst_y is None):
            raise ValueError("update_polyline_vertex missing shape or coordinates")
        is_poly = _local_tag(shape) in ("polyline", "polygon")
        if is_poly:
            nums = [float(token) for token in NUM_RE.findall(shape.get("points") or "")]
            points = list(zip(nums[0::2], nums[1::2]))
        else:
            subs, straight = _parse_subpaths(shape.get("d") or "")
            if not straight:
                raise ValueError("update_polyline_vertex requires straight <path>")
            points = subs[int(spec.get("subpath_index", 0))]["points"]
        points[vidx] = (
            points[vidx][0] if dst_x is None else dst_x, points[vidx][1] if dst_y is None else dst_y
        )
        if is_poly:
            pts_str = " ".join(f"{_fmt_num(point[0])},{_fmt_num(point[1])}" for point in points)
            _log(shape, "points", pts_str)
        else:
            _log(shape, "d", _fmt_path(subs))
    elif op_name == "update_heatmap_cell":
        picked = _pick_shape(target, ("rect", "path", "polygon"))
        shape = target if picked is None else picked
        fill = str(spec.get("fill") or spec.get("color") or "").strip()
        if fill:
            _paint(shape, "fill", fill)
        label = _label(target, in_group=True)
        if label is not None and fill and spec.get("auto_contrast", True):
            _paint(label, "fill", _contrast_ink(fill))
    elif op_name == "update_legend_swatch":
        picked = _pick_shape(target, ("rect", "circle", "ellipse", "line", "path", "polygon"))
        swatch = target if picked is None else picked
        for key, prop in (("fill", "fill"), ("stroke", "stroke"), ("stroke_width", "stroke-width")):
            if spec.get(key, spec.get(prop)) is not None:
                _paint(swatch, prop, str(spec.get(key, spec.get(prop))))
        _label(target, in_group=False)
    elif op_name == "set_text":
        text = spec["text"] if spec.get("text") is not None else spec.get("new_text", "")
        sidx = spec.get("span_index")
        _apply_text(
            target, str(text), changes, op_name, reason, None if sidx is None else int(sidx)
        )
    elif op_name == "set_style":
        merged = _merge_css(
            _style_map(target.get("style")), spec.get("style") or spec.get("props") or {}
        )
        _log(target, "style", _fmt_css(merged) or None)
    elif op_name == "set_attr":
        attrs = dict(spec.get("attrs") or {})
        if "attr" in spec:
            attrs[str(spec["attr"])] = spec.get("value")
        for attr, val in attrs.items():
            _log(target, str(attr), None if val is None else str(val))
    elif op_name == "translate_group":
        dx_s = _fmt_num(_to_num(spec.get("dx")) or 0.0)
        dy_s = _fmt_num(_to_num(spec.get("dy")) or 0.0)
        step, prev = f"translate({dx_s}, {dy_s})", (target.get("transform") or "").strip()
        mode = str(spec.get("mode", "prepend")).lower()
        merged = step if not prev else (f"{prev} {step}" if mode == "append" else f"{step} {prev}")
        _log(target, "transform", merged)
    else:
        raise ValueError(f"Unknown SVG edit op: {raw_op!r}")
    return op_name


def _check_axis(cfg, ops):
    issues, axes, tol = [], {}, float(cfg.get("tol_px", 2.0))
    for key, vert in (("y_ticks", True), ("x_ticks", False)):
        ticks = cfg.get(key) or []
        if len(ticks) < 2:
            continue
        pairs = sorted(
            (float(item["value"]), float(item.get("px", item.get("y" if vert else "x"))))
            if isinstance(item, dict) else (float(item[0]), float(item[1])) for item in ticks
        )
        vspan = pairs[-1][0] - pairs[0][0]
        pspan = (pairs[0][1] - pairs[-1][1]) if vert else (pairs[-1][1] - pairs[0][1])
        slope = (pspan / vspan) if abs(vspan) > 1e-12 else 0.0
        base = (pairs[0][1] + pairs[0][0] * slope) if vert else (pairs[0][1] - pairs[0][0] * slope)
        resid = max(
            abs(((base - value * slope) if vert else (base + value * slope)) - cursor)
            for value, cursor in pairs
        )
        if resid > tol:
            issues.append(f"{key} residual {resid:.2f}px")
        axes[key] = {"px_per_unit": round(slope, 6), "baseline_px": round(base, 4)}
        for item in ops:
            if (str(item.get("orientation", "v")).lower() in ("v", "vertical")) != vert:
                continue
            nval = _to_num(item.get("new_value"))
            if nval is not None and not (pairs[0][0] - 1e-6 <= nval <= pairs[-1][0] + 1e-6):
                issues.append(f"{key} value {nval} out of range")
    return {"ok": not issues, "axes": axes, "issues": issues}


def _resolve_fontconfig(work_dir=None, fontconfig_file=None):
    cands = [fontconfig_file, os.environ.get("FONTCONFIG_FILE")]
    if work_dir is not None:
        base = Path(work_dir).resolve()
        cands.append(base / ".fonts.conf")
        prof = base / "env_profile.json"
        if prof.is_file():
            try:
                env_cfg = json.loads(prof.read_text("utf-8")).get("fonts", {}).get("font_env", {})
                cands.append(env_cfg.get("FONTCONFIG_FILE"))
            except Exception:
                pass
    for item in cands:
        if item and Path(item).is_file():
            return str(Path(item).resolve())
    return None


def _normalize_pdf_bytes(pdf_path):
    raw = pdf_path.read_bytes()
    if not raw.startswith(b"%PDF"):
        return
    norm = re.sub(
        rb"/ID\s*\[\s*<[0-9A-Fa-f]+>\s*<[0-9A-Fa-f]+>\s*\]",
        lambda match: re.sub(rb"[0-9A-Fa-f]", b"0", match.group(0)), raw,
    )
    norm = re.sub(
        rb"(/(?:CreationDate|ModDate)\s*\()([^()]*)\)",
        lambda match: match.group(1) + b"D:20260101000000Z"[:len(match.group(2))].ljust(
            len(match.group(2)), b" "
        ) + b")",
        norm,
    )
    if norm != raw:
        pdf_path.write_bytes(norm)


def _composite_white_png(png_path, dpi):
    if not importlib.util.find_spec("PIL") or not png_path.is_file():
        return
    from PIL import Image

    with Image.open(png_path) as image:
        rgba = image.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, (255, 255, 255))
        canvas.paste(rgba, mask=rgba.split()[3])
        canvas.save(png_path, format="PNG", dpi=(int(dpi), int(dpi)))


def _svg_px_size(svg_path):
    root = parse_svg(svg_path)[1]
    vbox = [float(token) for token in NUM_RE.findall(root.get("viewBox") or "")]
    scale = {"": 1.0, "px": 1.0, "pt": 96 / 72, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0}
    dims = []
    for attr, fallback in (("width", vbox[2] if len(vbox) >= 4 else 640.0),
                           ("height", vbox[3] if len(vbox) >= 4 else 480.0)):
        dim_re = r"^\s*([+-]?\d*\.?\d+)\s*(px|pt|mm|cm|in)?\s*$"
        match = re.match(dim_re, root.get(attr) or "", re.I)
        value = float(match.group(1)) * scale[(match.group(2) or "").lower()] if match else fallback
        dims.append(max(16.0, value))
    return dims[0], dims[1]


def _chromium_export(svg_p, pdf_p, png_p, dpi, env_map, backends):
    from playwright.sync_api import sync_playwright

    wide, tall = _svg_px_size(svg_p)
    flags = (["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
              "--font-render-hinting=none"] if sys.platform.startswith("linux") else [])
    with sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, args=flags, env=env_map)
        try:
            ctx = browser.new_context(
                viewport={"width": max(32, math.ceil(wide)), "height": max(32, math.ceil(tall))},
                device_scale_factor=max(1.0, float(dpi) / 96.0),
            )
            page = ctx.new_page()
            page.route(
                "**/*",
                lambda route: route.continue_()
                if route.request.url.startswith(("file://", "data:")) else route.abort(),
            )
            page.goto(svg_p.as_uri(), wait_until="load")
            if png_p and "png" not in backends:
                page.locator("svg").first.screenshot(path=str(png_p))
                backends["png"] = "chromium"
            if pdf_p and "pdf" not in backends:
                zero = {side: "0px" for side in ("top", "right", "bottom", "left")}
                page.pdf(
                    path=str(pdf_p), width=f"{wide}px", height=f"{tall}px",
                    margin=zero, print_background=True, prefer_css_page_size=False,
                )
                backends["pdf"] = "chromium"
        finally:
            browser.close()


def render_svg_outputs(
    svg_path, pdf_path=None, png_path=None, dpi=300, *, work_dir=None, fontconfig_file=None
):
    """Export SVG to PDF/PNG via `rsvg-convert` -> `inkscape` -> `pdftoppm` -> Chromium."""
    svg_p = Path(svg_path).resolve()
    pdf_p = Path(pdf_path).resolve() if pdf_path else None
    png_p = Path(png_path).resolve() if png_path else None
    if not pdf_p and not png_p:
        return {}
    env_map = dict(os.environ)
    fc_path = _resolve_fontconfig(work_dir, fontconfig_file)
    if fc_path:
        env_map["FONTCONFIG_FILE"] = fc_path
    result, backends, steps = {}, {}, []
    for dest in (pdf_p, png_p):
        if dest is not None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.is_file():
                dest.unlink()
    rsvg = shutil.which("rsvg-convert")
    inkscape, pdftoppm = shutil.which("inkscape"), shutil.which("pdftoppm")
    if rsvg:
        if pdf_p:
            steps.append(
                ("pdf", "rsvg-convert", pdf_p, [rsvg, "-f", "pdf", "-o", str(pdf_p), str(svg_p)])
            )
        if png_p:
            base = [rsvg, "-f", "png", "-d", str(dpi), "-p", str(dpi)]
            steps.append((
                "png", "rsvg-convert", png_p, base + ["-b", "white", "-o", str(png_p), str(svg_p)]
            ))
            steps.append(("png", "rsvg-convert", png_p, base + ["-o", str(png_p), str(svg_p)]))
    if inkscape:
        if pdf_p:
            ink_pdf = [inkscape, str(svg_p), "--export-type=pdf", f"--export-filename={pdf_p}"]
            steps.append(("pdf", "inkscape", pdf_p, ink_pdf))
        if png_p:
            steps.append(("png", "inkscape", png_p, [
                inkscape, str(svg_p), "--export-type=png", f"--export-dpi={dpi}",
                "--export-background=#ffffff", "--export-background-opacity=1.0",
                f"--export-filename={png_p}",
            ]))
    for kind, label, dest, command in steps:
        if kind not in backends:
            proc = subprocess.run(command, env=env_map, capture_output=True, check=False)
            if proc.returncode == 0 and dest.is_file():
                backends[kind] = label
    if pdftoppm and pdf_p and "pdf" in backends and png_p and "png" not in backends:
        command = [
            pdftoppm, "-png", "-r", str(dpi), "-singlefile", str(pdf_p), str(png_p.with_suffix(""))
        ]
        proc = subprocess.run(command, env=env_map, capture_output=True, check=False)
        if proc.returncode == 0 and png_p.is_file():
            backends["png"] = "pdftoppm"
    if (pdf_p and "pdf" not in backends) or (png_p and "png" not in backends):
        try:
            _chromium_export(svg_p, pdf_p, png_p, dpi, env_map, backends)
        except Exception as exc:
            result["warning"] = str(exc)
    if pdf_p and pdf_p.is_file():
        _normalize_pdf_bytes(pdf_p)
        result["pdf"] = str(pdf_p)
    if png_p and png_p.is_file():
        _composite_white_png(png_p, dpi)
        result["png"] = str(png_p)
    if backends:
        result["backends"] = backends
    return result


def apply_edit_spec(spec, input_dir=None, work_dir=None, output_dir=None):
    """Apply declarative edit spec, verify integrity, write diff and script."""
    data = (
        json.loads(Path(spec).read_text("utf-8")) if isinstance(spec, (Path, str)) else dict(spec)
    )
    in_dir = Path(input_dir or ".")
    work_base = Path(work_dir) if work_dir is not None else in_dir
    out_dir = Path(output_dir) if output_dir is not None else work_base

    def _res(raw_path, base):
        txt = str(raw_path or "").strip()
        if not txt:
            return None
        cand = (out_dir / txt[4:]) if txt.startswith("out:") else Path(txt)
        return cand if cand.is_absolute() else (base / cand)

    def _rel(path_obj, base):
        try:
            return path_obj.resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            return path_obj.name

    outs = data.get("outputs") if isinstance(data.get("outputs"), dict) else {}
    src = _res(data.get("source_svg") or data.get("input_svg") or data.get("before_svg")
               or data.get("svg"), in_dir)
    if not src or not src.is_file():
        raise FileNotFoundError(f"Source SVG not found: {src!r}")
    out_svg = _res(data.get("out_svg") or data.get("output_svg") or outs.get("svg"), out_dir) or (
        out_dir / f"{src.stem}_edited.svg"
    )
    before_raw = src.read_bytes()
    tree, root = parse_svg(before_raw)
    ops = list(data.get("ops") or data.get("edits") or data.get("operations") or [])
    changes = []
    applied = [_apply_op(root, item, changes) for item in ops]
    if not HAS_LXML:
        xml_et.register_namespace("", SVG_NS)
    body = xml_et.tostring(tree if HAS_LXML else root, encoding="unicode")
    _write_lf(out_svg, body if body.endswith("\n") else body + "\n")
    after_raw = out_svg.read_bytes()
    check = verify_preservation(
        before_raw, out_svg, preserve_ids=_split_ids(data.get("preserve_ids")),
        allowed_edit_ids=data.get("allowed_edit_ids", data.get("allowed_ids")),
    )
    pdf_nm = data.get("out_pdf") or data.get("output_pdf") or outs.get("pdf")
    png_nm = data.get("out_png") or data.get("output_png") or outs.get("png")
    exports = render_svg_outputs(
        out_svg, _res(pdf_nm, out_dir), _res(png_nm, out_dir),
        int(data.get("dpi", 300)), work_dir=work_base,
    )
    clean_exp = {
        key: (
            _rel(Path(value), out_dir)
            if isinstance(value, str) and ("/" in value or "\\" in value)
            else value
        )
        for key, value in (exports or {}).items()
    }
    acfg = data.get("axis_check")
    payload = {
        "before_svg": _rel(src, in_dir), "after_svg": _rel(out_svg, out_dir),
        "before_sha256": hashlib.sha256(before_raw).hexdigest(),
        "after_sha256": hashlib.sha256(after_raw).hexdigest(),
        "preserved_ok": bool(check["preserved_ok"]), "preserve_check": check,
        "ops_applied": applied, "modified_regions": changes,
        "axis_check": _check_axis(acfg, ops) if isinstance(acfg, dict) else None,
        **({"exports": clean_exp} if clean_exp else {}),
    }
    diff_path = _res(
        data.get("edit_diff") or data.get("diff_json") or outs.get("edit_diff") or "edit_diff.json",
        out_dir,
    )
    if diff_path:
        _write_lf(diff_path, _dump_json(payload) + "\n")
        payload["edit_diff"] = _rel(diff_path, out_dir)
    emit_raw = (data.get("emit_script") if "emit_script" in data
                else (data.get("output_script") or outs.get("script") or "edit_figure.py"))
    emit_name = str(emit_raw or "").strip()
    if emit_name:
        reqs = {Path(str(item)).name for item in (data.get("required_files") or [])}
        snap = work_base / "output_contract.snapshot.json"
        if snap.is_file():
            try:
                snap_obj = json.loads(snap.read_text("utf-8", errors="replace"))
                reqs.update(Path(str(item)).name for item in (snap_obj.get("required_files") or []))
            except Exception:
                pass
        to_out = (
            bool(data.get("emit_to_output")) or emit_name.startswith("out:")
            or Path(emit_name).name in reqs
        )
        script_path = _res(emit_name, out_dir if to_out else work_base)
        clean = {key: value for key, value in data.items() if key != "emit_script"}
        lines = pprint.pformat(clean, indent=4, width=84, sort_dicts=False).splitlines()
        snapped = "\n".join(
            " " * (((len(line) - len(line.lstrip(" ")) + 3) // 4) * 4) + line.lstrip(" ")
            for line in lines
        )
        _write_lf(script_path, EMIT_TEMPLATE.format(spec_literal=snapped))
        payload["emitted_script"] = str(script_path)
    return payload


def inspect_svg(svg_path):
    """Return compact JSON inventory of SVG groups, panels, shapes, and CSS."""
    root = parse_svg(Path(svg_path))[1]
    groups, texts, bars, marks, polys, classes, rasters = [], [], [], [], [], set(), []
    for node in root.iter():
        tag = _local_tag(node)
        if not tag:
            continue
        nid = node.get("id") or ""
        classes.update((node.get("class") or "").split())
        box = _rect_bbox(node)
        if tag == "g" and nid:
            groups.append(nid)
        elif tag == "text":
            texts.append({"id": nid, "text": " ".join("".join(node.itertext()).split())[:80]})
        elif tag in ("circle", "ellipse"):
            marks.append(nid or tag)
        elif tag == "image":
            rasters.append(nid or "image")
        if box is not None:
            bars.append({"id": nid, "tag": tag, "bbox": [round(value, 2) for value in box]})
        elif tag in ("polyline", "path"):
            polys.append(nid or tag)
    return {
        "svg": str(svg_path), "viewBox": (root.get("viewBox") or "").strip(), "groups": groups,
        "panels": [name for name in groups if "panel" in name.lower() or len(name) == 1],
        "text_nodes": texts, "bars": bars, "markers": marks, "polylines": polys,
        "css_classes": sorted(classes), "embedded_rasters": rasters,
    }


def main(argv=None):
    """CLI entry for apply-edit, snapshot, verify, and inspect commands."""
    parser = argparse.ArgumentParser(prog="svg_edit.py")
    subs = parser.add_subparsers(dest="command", required=True)
    for name, req, opts in (
        ("apply-edit", ("--spec",), ("--input-dir", "--work-dir", "--output-dir")),
        ("snapshot", ("--svg", "--out"), ()),
        ("verify", ("--before", "--after"), ()),
        ("inspect", ("--svg",), ()),
    ):
        subp = subs.add_parser(name)
        for flag in req:
            subp.add_argument(flag, required=True)
        for flag in opts:
            subp.add_argument(flag, default=".")
        if name == "apply-edit":
            subp.add_argument("--meta", default="")
            subp.add_argument("--verify", action="store_true")
            subp.add_argument("--skip-browser", action="store_true")
        elif name == "snapshot":
            subp.add_argument("--ids", action="append", default=[])
        elif name == "verify":
            subp.add_argument("--preserve-ids", action="append", default=[])
            subp.add_argument("--allowed-ids", action="append", default=[])
    args = parser.parse_args(argv)
    if args.command == "apply-edit":
        result = apply_edit_spec(Path(args.spec), args.input_dir, args.work_dir, args.output_dir)
        qa_py = Path(__file__).resolve().parent / "verify_qa.py"
        if not result.get("preserved_ok"):
            print(_dump_json(result))
            return 2
        if args.verify and qa_py.is_file():
            spec_d = json.loads(Path(args.spec).read_text("utf-8"))
            src_raw = str(spec_d.get("source_svg") or spec_d.get("input_svg")
                          or spec_d.get("before_svg") or spec_d.get("svg") or "").strip()
            src_p = (
                Path(src_raw) if Path(src_raw).is_absolute() else (Path(args.input_dir) / src_raw)
            )
            pids = ",".join(_split_ids(spec_d.get("preserve_ids")))
            aids = ",".join(_split_ids(spec_d.get("allowed_edit_ids", spec_d.get("allowed_ids"))))
            led_p = Path(args.work_dir) / "source_ledger.json"
            command = [
                sys.executable, "-B", str(qa_py), "--input-dir", args.input_dir,
                "--work-dir", args.work_dir, "--output-dir", args.output_dir, "--write-result",
                *(["--preserve-orig", str(src_p)] if src_raw and src_p.is_file() else []),
                *(["--preserve-ids", pids] if pids else []),
                *(["--allowed-edit-ids", aids] if aids else []),
                *(["--ledger", str(led_p)] if led_p.is_file() else []),
                *(["--edit-diff", str(Path(args.output_dir) / result["edit_diff"])]
                  if result.get("edit_diff") else []),
                *(["--meta", args.meta] if args.meta else []),
                *(["--skip-browser"] if args.skip_browser else []),
            ]
            proc = subprocess.run(
                command, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
                capture_output=True, text=True,
            )
            if proc.returncode != 0:
                print(_dump_json(result))
            if proc.stdout:
                print(proc.stdout.rstrip())
            if proc.stderr:
                print(proc.stderr.rstrip(), file=sys.stderr)
            return proc.returncode
        print(_dump_json(result))
        return 0
    if args.command == "snapshot":
        snap = snapshot_elements(Path(args.svg), _split_ids(args.ids) if args.ids else None)
        _write_lf(Path(args.out), _dump_json(snap) + "\n")
        print(json.dumps({"out": args.out, "count": len(snap["elements"])}))
        return 0
    if args.command == "verify":
        check = verify_preservation(
            Path(args.before), Path(args.after),
            preserve_ids=_split_ids(args.preserve_ids) if args.preserve_ids else None,
            allowed_edit_ids=_split_ids(args.allowed_ids) if args.allowed_ids else None,
        )
        print(_dump_json(check))
        return 0 if check.get("preserved_ok") else 2
    print(_dump_json(inspect_svg(Path(args.svg))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
