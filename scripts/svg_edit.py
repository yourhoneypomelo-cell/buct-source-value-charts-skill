"""Source-preserving SVG editor and canonical SHA-256 integrity verifier.

Preserves XML comments, processing instructions, stylesheets, and frozen
panels while verifying ancestor CTM and canonical subtree digests.
"""

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import importlib
import io
import json
import math
import os
import pprint
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

# Prefer lxml for full XML comment, PI, namespace, and parent-pointer fidelity.
try:
    from lxml import etree as xml_et

    HAS_LXML = True
except ImportError:
    import xml.etree.ElementTree as xml_et  # type: ignore[no-redef]

    HAS_LXML = False

# Shared XML constants and compiled regular expressions.
SVG_NS = "http://www.w3.org/2000/svg"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
IDENTITY_CTM = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
NEG_ZERO_RE = re.compile(r"(?<![\w.])-(?:0+(?:\.0*)?|\.0+)(?![\w.])")
CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
NUM_ATTRS = frozenset(
    "x y cx cy r rx ry dx dy width height x1 y1 x2 y2 opacity stroke-width offset".split()
)

# Standalone runner template emitted by apply_edit_spec (34-48 lines typical).
EMIT_TEMPLATE = '''"""Reproducible source-preserving SVG figure edit script."""

import sys

sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path

# Declarative edit spec run via sibling svg_edit module.
EDIT_SPEC = {spec_literal}


def main(argv=None):
    """Apply EDIT_SPEC via svg_edit.py and print JSON summary."""
    # Parse standard input, working, and output directories.
    parser = argparse.ArgumentParser()
    for flag in ("--input-dir", "--work-dir", "--output-dir"):
        parser.add_argument(flag, default=".")
    parser.add_argument("--skill-root", default="")
    parsed = parser.parse_args(argv)
    # Locate svg_edit.py under --skill-root or adjacent scripts folders.
    here = Path(__file__).resolve().parent
    roots = [Path(parsed.skill_root) / "scripts"] if parsed.skill_root else []
    for folder in roots + [here, here / "scripts", here.parent / "scripts"]:
        if (folder / "svg_edit.py").is_file() and str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
            break
    from svg_edit import apply_edit_spec

    # Keep emitted script untouched during reruns.
    summary = apply_edit_spec(
        dict(EDIT_SPEC, emit_script=None),
        parsed.input_dir, parsed.work_dir, parsed.output_dir,
    )
    # Emit structured JSON summary and exit 2 if preservation fails.
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary.get("preserved_ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
'''


# --- Numeric, XML, and style helpers ---

def _zero(value, tol=1e-12):
    """Normalize -0.0 to +0.0."""
    number = float(value)
    return 0.0 if (abs(number) < tol or number == 0.0) else number


def _fmt_num(value, digits=4):
    """Format finite float."""
    text = f"{_zero(value):.{digits}f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _to_num(value):
    """Parse finite float."""
    if value is None or isinstance(value, bool):
        return None
    match = NUM_RE.match(str(value).strip())
    parsed = float(match.group(0)) if match else None
    return parsed if (parsed is not None and math.isfinite(parsed)) else None


def _split_ids(items):
    """Flatten unique IDs."""
    seq = [] if not items else ([items] if isinstance(items, str) else list(items))
    return list(dict.fromkeys(
        token.strip() for item in seq for token in str(item).split(",") if token.strip()
    ))


def _style_map(text):
    """Parse inline CSS map."""
    props = {}
    for chunk in (text or "").split(";"):
        if ":" in chunk:
            name, value = chunk.split(":", 1)
            if name.strip() and value.strip():
                props[name.strip().lower()] = value.strip()
    return props


def _merge_css(decls, updates):
    """Merge CSS dict updates."""
    merged = dict(decls)
    for name, value in updates.items():
        prop = str(name).strip().lower()
        if value is None or not str(value).strip():
            merged.pop(prop, None)
        else:
            merged[prop] = str(value).strip()
    return merged


def _local_tag(node):
    """Return local XML tag."""
    name = getattr(node, "tag", None)
    return name.rsplit("}", 1)[-1] if isinstance(name, str) else ""


def _write_lf(path, text):
    """Write UTF-8 LF file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8"))


def _add_child(parent, local, attrs=None):
    """Append namespaced child."""
    ptag = getattr(parent, "tag", "")
    prefix = (ptag.split("}", 1)[0] + "}") if "}" in ptag else ""
    child = xml_et.SubElement(parent, f"{prefix}{local}")
    child.attrib.update(attrs or {})
    return child


def _ancestors(node, root=None, include_self=False):
    """Return root-to-node chain."""
    chain = []
    parents = None if (HAS_LXML or root is None) else {
        child: parent for parent in root.iter() for child in parent
    }
    cursor = node if include_self else (
        node.getparent() if HAS_LXML else (parents or {}).get(node)
    )
    while cursor is not None:
        chain.append(cursor)
        cursor = cursor.getparent() if HAS_LXML else (parents or {}).get(cursor)
    return list(reversed(chain))


def parse_svg(svg_path: Path | bytes) -> tuple[Any, Any]:
    """Load an SVG file or UTF-8 bytes preserving XML comments and PIs."""
    raw_bytes = (
        bytes(svg_path) if isinstance(svg_path, (bytes, bytearray)) else Path(svg_path).read_bytes()
    )
    if HAS_LXML:
        # Parse via BytesIO to keep prolog PIs/comments and avoid lxml copy crashes.
        parser = xml_et.XMLParser(remove_comments=False, remove_pis=False, huge_tree=True)
        tree = xml_et.parse(io.BytesIO(raw_bytes), parser=parser)
        return tree, tree.getroot()
    target = xml_et.TreeBuilder(insert_comments=True, insert_pis=True)
    root = xml_et.fromstring(raw_bytes, parser=xml_et.XMLParser(target=target))
    return xml_et.ElementTree(root), root


# --- 2D affine CTM math ---

def multiply_ctm(
    first: tuple[float, ...], second: tuple[float, ...]
) -> tuple[float, float, float, float, float, float]:
    """Multiply two SVG 2D affine matrices (a, b, c, d, e, f)."""
    fa0, fb0, fc0, fd0, fe0, ff0 = first
    sa0, sb0, sc0, sd0, se0, sf0 = second
    return (
        _zero(fa0 * sa0 + fc0 * sb0), _zero(fb0 * sa0 + fd0 * sb0),
        _zero(fa0 * sc0 + fc0 * sd0), _zero(fb0 * sc0 + fd0 * sd0),
        _zero(fa0 * se0 + fc0 * sf0 + fe0), _zero(fb0 * se0 + fd0 * sf0 + ff0),
    )


def apply_ctm(ctm: tuple[float, ...], x_val: float, y_val: float) -> tuple[float, float]:
    """Project 2D point (x_val, y_val) through affine matrix ctm."""
    ma0, mb0, mc0, md0, me0, mf0 = ctm
    return (_zero(ma0 * x_val + mc0 * y_val + me0), _zero(mb0 * x_val + md0 * y_val + mf0))


def parse_transform(transform_str: str | None) -> tuple[float, float, float, float, float, float]:
    """Parse chained SVG transforms into a normalized affine 6-tuple."""
    if not transform_str or not transform_str.strip():
        return IDENTITY_CTM
    total, cursor = IDENTITY_CTM, 0
    for match in re.finditer(r"([A-Za-z]+)\s*\(([^)]*)\)", transform_str):
        args_text = match.group(2)
        bad_gap = transform_str[cursor : match.start()].strip(" \t\r\n,")
        if bad_gap or NUM_RE.sub("", args_text).strip(" \t\r\n,"):
            raise ValueError(f"Malformed transform: {transform_str!r}")
        func = match.group(1)
        vals = [_zero(float(token)) for token in NUM_RE.findall(args_text)]
        count = len(vals)
        # Convert each SVG transform command into its affine matrix.
        if func == "matrix" and count == 6:
            step = tuple(vals)
        elif func == "translate" and count in (1, 2):
            step = (1.0, 0.0, 0.0, 1.0, vals[0], vals[1] if count == 2 else 0.0)
        elif func == "scale" and count in (1, 2):
            step = (vals[0], 0.0, 0.0, vals[1] if count == 2 else vals[0], 0.0, 0.0)
        elif func == "rotate" and count in (1, 3):
            angle = math.radians(vals[0])
            cosv, sinv = _zero(math.cos(angle)), _zero(math.sin(angle))
            step = (cosv, sinv, _zero(-sinv), cosv, 0.0, 0.0)
            if count == 3:
                step = multiply_ctm(
                    multiply_ctm((1.0, 0.0, 0.0, 1.0, vals[1], vals[2]), step),
                    (1.0, 0.0, 0.0, 1.0, -vals[1], -vals[2]),
                )
        elif func in ("skewX", "skewY") and count == 1:
            tanv = _zero(math.tan(math.radians(vals[0])))
            step = (
                (1.0, 0.0, tanv, 1.0, 0.0, 0.0) if func == "skewX"
                else (1.0, tanv, 0.0, 1.0, 0.0, 0.0)
            )
        else:
            raise ValueError(f"Unsupported transform: {func!r}")
        total, cursor = multiply_ctm(total, step), match.end()
    if transform_str[cursor:].strip(" \t\r\n,"):
        raise ValueError(f"Trailing transform: {transform_str!r}")
    return total


def compute_ancestor_ctm(
    element: Any, root: Any = None, *, include_self: bool = False
) -> tuple[float, float, float, float, float, float]:
    """Compute cumulative affine CTM from <svg> down to parent (or self)."""
    total = IDENTITY_CTM
    for node in _ancestors(element, root, include_self):
        if node.get("transform"):
            total = multiply_ctm(total, parse_transform(node.get("transform")))
    return total


# --- Canonical SHA-256 hashing and preservation verification ---

def _norm_attr(name, value):
    """Normalize XML attribute."""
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
    """Canonical XML byte view."""
    if callable(getattr(node, "tag", None)):
        # Preserve XML processing instructions and comments verbatim.
        if hasattr(node, "target"):
            return f"<?{node.target} {node.text or ''}?>".encode("utf-8")
        return f"<!--{node.text or ''}-->".encode("utf-8")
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
    attrs = sorted((name, _norm_attr(name, val)) for name, val in node.attrib.items())
    parts = [f"<{node.tag}|{json.dumps(attrs, ensure_ascii=False)}>".encode("utf-8")]
    head = (node.text or "") if keep else (node.text or "").strip()
    if head or (keep and node.text):
        parts.append(json.dumps(head, ensure_ascii=False).encode("utf-8"))
    for child in node:
        if skip_ids and not callable(child.tag) and child.get("id") in skip_ids:
            continue
        parts.append(_canonical_bytes(child, root, keep, skip_ids, skip_style))
        tail = (child.tail or "") if keep else (child.tail or "").strip()
        if tail or (keep and child.tail):
            parts.append(f"T:{json.dumps(tail, ensure_ascii=False)}".encode("utf-8"))
    parts.append(f"</{node.tag}>".encode("utf-8"))
    return b"".join(parts)


def canonical_element_hash(
    element: Any, *, include_ancestor_ctm: bool = True, root: Any = None
) -> str:
    """Compute SHA-256 of subtree (incl. comments/PIs) and ancestor CTM."""
    digest = hashlib.sha256()
    if include_ancestor_ctm:
        try:
            ctm = compute_ancestor_ctm(element, root)
            sig = ",".join(f"{round(_zero(item, 1e-9), 6):.6f}" for item in ctm)
        except ValueError:
            chain = [str(node.get("transform") or "") for node in _ancestors(element, root)]
            sig = "raw:" + "|".join(chain)
        digest.update(f"CTM:{sig}\n".encode("utf-8"))
    digest.update(_canonical_bytes(element, root))
    return digest.hexdigest()


def snapshot_elements(svg_path: Path, element_ids: list[str] | None = None) -> dict[str, Any]:
    """Capture canonical SHA-256 and ancestor CTM entries for SVG IDs."""
    raw_bytes = Path(svg_path).read_bytes()
    root = parse_svg(raw_bytes)[1]
    nodes = {node.get("id"): node for node in root.iter() if _local_tag(node) and node.get("id")}
    wanted = _split_ids(element_ids) if element_ids is not None else sorted(nodes)
    items = {}
    for item_id in wanted:
        node = nodes.get(item_id)
        ctm = (
            [round(_zero(item, 1e-9), 6) for item in compute_ancestor_ctm(node, root)]
            if node is not None else []
        )
        items[item_id] = {
            "hash": "" if node is None else canonical_element_hash(node, root=root),
            "ancestor_ctm": ctm, "found": node is not None,
        }
    return {
        "svg_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "viewBox": (root.get("viewBox") or "").strip(),
        "elements": items, "all_ids": sorted(nodes),
    }


def _css_rules(root):
    """Extract normalized CSS declarations keyed by single selector."""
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
    """Test whether a simple CSS selector can match an SVG element."""
    tail = re.split(r"[\s>+~]+", selector.strip())[-1].split(":", 1)[0].split("[", 1)[0]
    tag_name = _local_tag(node)
    if not tag_name or tail in ("", "*"):
        return bool(tag_name)
    id_match = re.search(r"#([\w-]+)", tail)
    tag_match = re.match(r"^([A-Za-z_][\w-]*)", tail)
    classes = set((node.get("class") or "").split())
    return not (
        (id_match and node.get("id") != id_match.group(1))
        or (tag_match and tag_match.group(1) != tag_name)
        or any(cls not in classes for cls in re.findall(r"\.([\w-]+)", tail))
    )


def verify_preservation(
    before_svg_or_snap: Path | str | dict[str, Any],
    after_svg: Path | str,
    *,
    preserve_ids: list[str] | None = None,
    allowed_edit_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Verify frozen IDs, ancestor CTMs, viewBox, CSS scope, and allowed edits."""
    is_json = isinstance(before_svg_or_snap, (str, Path)) and str(
        before_svg_or_snap
    ).lower().endswith(".json")
    snapshot = (
        before_svg_or_snap if isinstance(before_svg_or_snap, dict)
        else (json.loads(Path(before_svg_or_snap).read_text("utf-8")) if is_json else None)
    )
    before_root = None if snapshot is not None else parse_svg(before_svg_or_snap)[1]
    after_root = parse_svg(after_svg)[1]
    before_map = {} if before_root is None else {
        node.get("id"): node
        for node in before_root.iter() if _local_tag(node) and node.get("id")
    }
    after_map = {
        node.get("id"): node
        for node in after_root.iter() if _local_tag(node) and node.get("id")
    }
    snap_elems = snapshot.get("elements", {}) if snapshot else {}
    checked = list(snap_elems) if (snapshot and preserve_ids is None) else _split_ids(preserve_ids)
    # Detect root viewBox changes and modified <style> stylesheet selectors.
    old_vb = (snapshot.get("viewBox") if snapshot else before_root.get("viewBox")) or ""
    vb_changed = old_vb.strip() != (after_root.get("viewBox") or "").strip() and (
        snapshot is None or "viewBox" in snapshot
    )
    old_rules, new_rules = (
        (_css_rules(before_root), _css_rules(after_root)) if before_root is not None else ({}, {})
    )
    diff_css = {
        selector for selector in set(old_rules) | set(new_rules)
        if old_rules.get(selector) != new_rules.get(selector)
    }
    mismatches, missing, kept = [], [], []
    # Check each frozen ID hash, ancestor CTM, viewBox, and stylesheet impact.
    for frozen_id in checked:
        after_node, before_node = after_map.get(frozen_id), before_map.get(frozen_id)
        record = snap_elems.get(frozen_id) if snapshot is not None else None
        absent = (not (record and record.get("found"))) if snapshot else (before_node is None)
        if after_node is None or absent:
            missing.append(frozen_id)
            continue
        old_hash = (
            record["hash"] if record else canonical_element_hash(before_node, root=before_root)
        )
        new_hash = canonical_element_hash(after_node, root=after_root)
        if old_hash != new_hash:
            after_ctm = [
                round(_zero(num, 1e-9), 6)
                for num in compute_ancestor_ctm(after_node, after_root)
            ]
            if before_root is not None:
                body_same = (
                    _canonical_bytes(before_node, before_root)
                    == _canonical_bytes(after_node, after_root)
                )
            else:
                body_same = bool(record and record.get("ancestor_ctm") != after_ctm)
            reason = "ancestor_ctm_changed" if body_same else "subtree_changed"
            mismatches.append({
                "id": frozen_id, "reason": reason,
                "before_hash": old_hash, "after_hash": new_hash,
            })
        elif vb_changed:
            mismatches.append({"id": frozen_id, "reason": "viewbox_changed"})
        elif before_node is not None and any(
            _node_hit(selector, child) for selector in diff_css for child in before_node.iter()
        ):
            mismatches.append({"id": frozen_id, "reason": "css_rule_changed"})
        else:
            kept.append(frozen_id)
    # Enforce edit locality outside allowed_edit_ids using masked hashing.
    unauthorized = []
    if allowed_edit_ids is not None:
        allow, frozen = frozenset(_split_ids(allowed_edit_ids)), frozenset(checked)

        def inside(node, doc, id_set):
            """Check whether node or any ancestor holds an ID in id_set."""
            return node is not None and any(
                anc.get("id") in id_set for anc in _ancestors(node, doc, True)
            )

        if before_root is not None:
            css_ok = True
            for selector in diff_css:
                hits = [
                    (node, doc) for doc in (before_root, after_root)
                    for node in doc.iter() if _node_hit(selector, node)
                ]
                scoped = bool(hits) and all(
                    inside(node, doc, allow) and not inside(node, doc, frozen)
                    for node, doc in hits
                )
                if not scoped:
                    css_ok = False
            before_mask = _canonical_bytes(before_root, skip_ids=allow, skip_style=css_ok)
            after_mask = _canonical_bytes(after_root, skip_ids=allow, skip_style=css_ok)
            if before_mask != after_mask:
                ancestors_ok = {
                    anc.get("id") for elem_id in allow
                    for doc, index_map in ((before_root, before_map), (after_root, after_map))
                    if elem_id in index_map
                    for anc in _ancestors(index_map[elem_id], doc) if anc.get("id")
                }
                unauthorized = [
                    elem_id for elem_id in sorted(set(before_map) | set(after_map))
                    if elem_id not in allow and elem_id not in ancestors_ok
                    and not inside(before_map.get(elem_id), before_root, allow)
                    and not inside(after_map.get(elem_id), after_root, allow)
                    and (
                        elem_id not in before_map or elem_id not in after_map
                        or canonical_element_hash(before_map[elem_id], root=before_root)
                        != canonical_element_hash(after_map[elem_id], root=after_root)
                    )
                ] or ["unlisted_node_or_comment"]
        else:
            prior_ids = set(snapshot.get("all_ids", snap_elems))
            changed_ids = {
                elem_id for elem_id, record in snap_elems.items()
                if record.get("found") and elem_id not in allow
                and not inside(after_map.get(elem_id), after_root, allow)
                and (
                    elem_id not in after_map
                    or canonical_element_hash(after_map[elem_id], root=after_root)
                    != record["hash"]
                )
            }
            added_ids = {
                elem_id for elem_id in set(after_map) - prior_ids
                if not inside(after_map[elem_id], after_root, allow)
            }
            unauthorized = sorted(changed_ids | added_ids)
    passed = not (mismatches or missing or unauthorized)
    # Include sibling verify_qa.py compatibility keys alongside core schema.
    return {
        "preserved_ok": passed, "checked_ids": checked, "mismatches": mismatches,
        "unauthorized_edits": unauthorized, "missing_ids": missing,
        "source_preserving_verified": passed, "preserved_regions": kept,
        "unchanged_element_count": len(kept),
        "violations": [
            *(f"Missing {item}" for item in missing),
            *(f"{item['id']}: {item['reason']}" for item in mismatches),
            *(f"Unauthorized {item}" for item in unauthorized),
        ],
    }


# --- SVG path parsing and target selector resolution ---

def _parse_subpaths(d_attr):
    """Parse path data vertices."""
    text, cursor, subs, straight = (d_attr or ""), 0, [], True
    cur_x = cur_y = start_x = start_y = 0.0
    active, cmd, sep_re = None, "", re.compile(r"[\s,]*")

    def grab(flag=False):
        """Read number or arc flag."""
        nonlocal cursor
        cursor = sep_re.match(text, cursor).end()
        hit = re.match(r"[01]" if flag else NUM_RE.pattern, text[cursor:])
        if not hit:
            return None
        cursor += hit.end()
        return float(hit.group(0))

    while True:
        cursor = sep_re.match(text, cursor).end()
        if cursor >= len(text):
            break
        if text[cursor] in "MmLlHhVvCcSsQqTtAaZz":
            cmd, cursor = text[cursor], cursor + 1
        elif not cmd:
            break
        code, rel = cmd.upper(), cmd.islower()
        if code == "Z":
            if active:
                active["closed"] = True
            cur_x, cur_y, cmd = start_x, start_y, ""
            continue
        # Handle compact 0/1 SVG arc flags plus line and curve arguments.
        arity = (0, 0, 0, 1, 1, 0, 0) if code == "A" else (
            (0,) * (1 if code in "HV" else (6 if code == "C" else (4 if code in "SQ" else 2)))
        )
        vals = [grab(bool(flag)) for flag in arity]
        if any(item is None for item in vals):
            break
        straight = straight and code in "MLHV"
        cur_x = (cur_x + vals[0] if rel else vals[0]) if code == "H" else (
            cur_x if code == "V" else (cur_x + vals[-2] if rel else vals[-2])
        )
        cur_y = (cur_y + vals[0] if rel else vals[0]) if code == "V" else (
            cur_y if code == "H" else (cur_y + vals[-1] if rel else vals[-1])
        )
        if code == "M":
            active = {"points": [(cur_x, cur_y)], "closed": False}
            subs.append(active)
            start_x, start_y, cmd = cur_x, cur_y, ("l" if rel else "L")
        elif active is not None:
            active["points"].append((cur_x, cur_y))
    return subs, straight


def parse_path_vertices(d_attr: str) -> list[list[tuple[float, float]]]:
    """Extract subpath vertex lists from an SVG <path d='...'> string."""
    return [part["points"] for part in _parse_subpaths(d_attr)[0] if part["points"]]


def _fmt_path(subs):
    """Format straight subpaths."""
    return " ".join(
        " ".join(
            [f"M {_fmt_num(part['points'][0][0])} {_fmt_num(part['points'][0][1])}"]
            + [f"L {_fmt_num(point[0])} {_fmt_num(point[1])}" for point in part["points"][1:]]
            + (["Z"] if part.get("closed") else [])
        )
        for part in subs if part["points"]
    )


def _rect_bbox(shape):
    """Return rect bounding box."""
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
    xvals, yvals = [point[0] for point in points], [point[1] for point in points]
    return (min(xvals), min(yvals), max(xvals), max(yvals))


def find_target(root: Any, selector: Any) -> Any:
    """Resolve one SVG element from ID string, #id/.cls/tag[i], or dict."""
    if not isinstance(selector, (str, dict)):
        return None
    if isinstance(selector, str):
        query = selector.strip()
        if not query:
            return None
        if query.startswith("."):
            return find_target(root, {"css_class": query[1:]})
        hit = re.match(r"^([A-Za-z_][\w-]*)\[(\d+)\]$", query)
        if hit:
            return find_target(root, {"tag": hit.group(1), "nth": int(hit.group(2))})
        want = query[1:] if query.startswith("#") else query
        return next(
            (node for node in root.iter() if _local_tag(node) and node.get("id") == want), None
        )
    scope = find_target(root, str(selector["panel_id"])) if selector.get("panel_id") else root
    if scope is None:
        return None
    if selector.get("id"):
        return find_target(scope, str(selector["id"]))
    want_tag = str(selector.get("tag") or "").strip()
    want_cls = str(selector.get("css_class") or selector.get("class") or "").strip()
    want_txt = selector.get("text_contains")
    want_attr = selector.get("attr") if isinstance(selector.get("attr"), dict) else {}
    # Restrict bare text_contains queries to text-bearing tags, not <svg>/<g>.
    text_tags = ("text", "tspan", "title", "desc")
    hits = [
        node for node in scope.iter()
        if _local_tag(node)
        and (not want_tag or _local_tag(node) == want_tag)
        and (want_tag or want_txt is None or _local_tag(node) in text_tags)
        and (not want_cls or want_cls in (node.get("class") or "").split())
        and (want_txt is None or str(want_txt) in "".join(node.itertext()))
        and all(node.get(str(name)) == str(val) for name, val in want_attr.items())
    ]
    nth = int(selector.get("nth", selector.get("index", 0)))
    return hits[nth] if (-len(hits) <= nth < len(hits)) else None


# --- Text, contrast, error-bar, and declarative edit operations ---

def _contrast_ink(color):
    """Pick WCAG AA text color."""
    raw = (color or "").strip().lower()
    hex_m = re.match(r"^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$", raw)
    rgb_m = re.match(r"^rgba?\(\s*([^)]+)\)$", raw)
    if hex_m:
        digits = hex_m.group(1)
        step = 1 if len(digits) == 3 else 2
        rgb = tuple(int(digits[i : i + step] * (3 - step), 16) for i in (0, step, 2 * step))
    elif rgb_m:
        nums = [float(item) for item in NUM_RE.findall(rgb_m.group(1))[:3]]
        rgb = tuple(max(0, min(255, round(val))) for val in nums) if len(nums) == 3 else None
    else:
        rgb = {"black": (0, 0, 0), "white": (255, 255, 255), "navy": (0, 0, 128)}.get(raw)
    if not rgb:
        return "#111827"
    # WCAG 2.1 relative luminance against #FFFFFF vs #111827 (lum=0.008568).
    lin = [(ch / 255) / 12.92 if ch <= 10 else ((ch / 255 + 0.055) / 1.055) ** 2.4 for ch in rgb]
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    dark = (max(lum, 0.008568) + 0.05) / (min(lum, 0.008568) + 0.05)
    return "#FFFFFF" if (1.05 / (lum + 0.05)) > dark else "#111827"


def _apply_text(target, text, changes, op_name, reason, span_index=None):
    """Edit text preserving tspans."""
    node = target if _local_tag(target) in ("text", "tspan") else next(
        (elem for elem in target.iter() if _local_tag(elem) in ("text", "tspan")), None
    )
    if node is None:
        raise ValueError(f"Target {target.get('id')!r} has no <text>.")

    def fill(parent, chunk):
        """Write inline bold/italic runs."""
        for child in list(parent):
            parent.remove(child)
        runs = [seg for seg in re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*)", chunk) if seg]
        if not any(tok.startswith("*") and tok.endswith("*") and len(tok) > 2 for tok in runs):
            parent.text = chunk
            return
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

    before = "".join(node.itertext())
    if text != text.strip() or "  " in text:
        node.set(XML_SPACE, "preserve")
    spans = [child for child in node if _local_tag(child) == "tspan"]
    if span_index is not None:
        fill(spans[span_index], text)
    elif "\n" in text:
        lines = text.split("\n")
        base_x = (spans[0].get("x") if spans else None) or node.get("x")
        base_dy = (spans[1].get("dy") if len(spans) > 1 else None) or "1.2em"
        node.text = node.text if spans else ""
        for index, line in enumerate(lines):
            attrs = {}
            if base_x is not None:
                attrs["x"] = base_x
            if index > 0 or spans:
                attrs["dy"] = base_dy
            slot = spans[index] if index < len(spans) else _add_child(node, "tspan", attrs)
            fill(slot, line)
        for extra in spans[len(lines) :]:
            node.remove(extra)
    elif spans and not (node.text or "").strip():
        # Reuse the first positioned <tspan> and clear extra slots.
        fill(spans[0], text)
        for extra in spans[1:]:
            fill(extra, "")
    else:
        fill(node, text)
    after = "".join(node.itertext())
    if before != after:
        changes.append({
            "id": node.get("id") or target.get("id") or "text", "op": op_name,
            "field": "text", "before": before, "after": after, "reason": reason,
        })


def _apply_op(root, spec, changes):
    """Apply one declarative SVG edit operation."""
    raw_op = str(spec.get("op") or "").strip()
    aliases = {
        "edit_bar": "update_bar", "edit_point": "update_point", "move_point": "update_point",
        "edit_text": "set_text", "update_text": "set_text", "move_group": "translate_group",
    }
    op_name = aliases.get(raw_op, raw_op)
    reason = str(spec.get("reason") or op_name)

    def log(node, attr, value):
        """Set or drop attribute and record diff."""
        prev = node.get(attr)
        node.attrib.pop(attr, None) if value is None else node.set(attr, value)
        if prev != value:
            changes.append({
                "id": node.get("id") or _local_tag(node), "op": op_name,
                "field": attr, "before": prev, "after": value, "reason": reason,
            })

    def set_css(node, updates):
        """Merge inline CSS declarations."""
        merged = _merge_css(_style_map(node.get("style")), updates)
        log(node, "style", "; ".join(f"{name}: {val}" for name, val in merged.items()) or None)

    def paint(node, prop, value):
        """Write fill/stroke via inline style when present, else attribute."""
        if prop in _style_map(node.get("style")):
            set_css(node, {prop: value})
        else:
            log(node, prop, value)

    def pick(node, tags):
        """Return node or first child matching tags."""
        if _local_tag(node) in tags:
            return node
        return next(
            (sub for sub in node.iter() if sub is not node and _local_tag(sub) in tags), None
        ) if _local_tag(node) == "g" else None

    def shift_err(node, low_px, high_px, vert):
        """Shift line, multi-subpath path, or group error bar."""
        loval, hival = min(low_px, high_px), max(low_px, high_px)
        etag, ax1, ax2 = _local_tag(node), ("y1" if vert else "x1"), ("y2" if vert else "x2")
        if etag == "line":
            log(node, ax1, _fmt_num(loval))
            log(node, ax2, _fmt_num(hival))
        elif etag == "path":
            subs, straight = _parse_subpaths(node.get("d") or "")
            coords = [pt[1] if vert else pt[0] for part in subs for pt in part["points"]]
            if not (straight and coords):
                return
            mid = 0.5 * (min(coords) + max(coords))
            for part in subs:
                pts = part["points"]
                axis = [pt[1] if vert else pt[0] for pt in pts]
                if len(pts) < 2:
                    continue
                if max(axis) - min(axis) > 1e-4:
                    mean = sum(pt[0] if vert else pt[1] for pt in pts) / len(pts)
                    part["points"] = [(mean, loval), (mean, hival)] if vert else [
                        (loval, mean), (hival, mean)
                    ]
                else:
                    cap = loval if axis[0] <= mid else hival
                    part["points"] = [(pt[0], cap) if vert else (cap, pt[1]) for pt in pts]
            log(node, "d", _fmt_path(subs))
        elif etag == "g":
            rows = [
                (line, _to_num(line.get(ax1)) or 0.0, _to_num(line.get(ax2)) or 0.0)
                for line in node.iter() if _local_tag(line) == "line"
            ]
            flat = [num for _, first, second in rows for num in (first, second)]
            mid = 0.5 * (min(flat) + max(flat)) if flat else 0.0
            for line, first, second in rows:
                lo_to, hi_to = (loval, hival) if abs(second - first) > 1e-4 else (
                    (loval, loval) if 0.5 * (first + second) <= mid else (hival, hival)
                )
                log(line, ax1, _fmt_num(lo_to))
                log(line, ax2, _fmt_num(hi_to))

    def target_xy():
        """Resolve explicit or calibrated coordinates."""
        raw_x = spec.get("new_x")
        if raw_x is None:
            raw_x = spec.get("x", spec.get("cx"))
        raw_y = spec.get("new_y")
        if raw_y is None:
            raw_y = spec.get("y", spec.get("cy"))
        dst_x, dst_y = _to_num(raw_x), _to_num(raw_y)
        val, base, rate = (
            _to_num(spec.get("new_value")), _to_num(spec.get("baseline")),
            _to_num(spec.get("px_per_unit")),
        )
        vert = str(spec.get("orientation", "v")).lower() in ("v", "vertical")
        if None not in (val, base, rate):
            pos = (base - val * rate) if vert else (base + val * rate)
            dst_y = pos if (vert and dst_y is None) else dst_y
            dst_x = pos if (not vert and dst_x is None) else dst_x
        return dst_x, dst_y

    # Update or append a <style> CSS rule, splitting comma-grouped selectors.
    if op_name == "set_style" and (spec.get("class_name") or spec.get("css_selector")):
        want = " ".join(
            str(spec.get("css_selector") or f".{str(spec['class_name']).lstrip('.')}").split()
        )
        updates = spec.get("style") or spec.get("props") or {}
        snode = next((elem for elem in root.iter() if _local_tag(elem) == "style"), None)
        snode = _add_child(root, "style", {"type": "text/css"}) if snode is None else snode
        old_css, found, parts, cursor = snode.text or "", False, [], 0
        for match in CSS_RULE_RE.finditer(old_css):
            sels = [" ".join(seg.split()) for seg in match.group(1).split(",") if seg.strip()]
            if want not in sels:
                continue
            found = True
            parts.append(old_css[cursor : match.start()])
            decls = _style_map(match.group(2))
            rest = [seg for seg in sels if seg != want]
            if rest:
                kept = "; ".join(f"{name}: {val}" for name, val in decls.items())
                parts.append(f"{', '.join(rest)} {{ {kept}; }}\n")
            body = "; ".join(f"{name}: {val}" for name, val in _merge_css(decls, updates).items())
            parts.append(f"{want} {{ {body}; }}")
            cursor = match.end()
        new_css = (
            ("".join(parts) + old_css[cursor:]) if found else (
                f"{old_css.rstrip()}\n{want} {{ "
                + "; ".join(f"{name}: {val}" for name, val in _merge_css({}, updates).items())
                + "; }\n"
            ).lstrip("\n")
        )
        snode.text = new_css
        if old_css != new_css:
            changes.append({
                "id": snode.get("id") or f"style:{want}", "op": op_name, "field": f"css:{want}",
                "before": old_css.strip()[:80], "after": new_css.strip()[:80], "reason": reason,
            })
        return op_name

    target = find_target(root, spec.get("target"))
    if target is None:
        raise KeyError(f"Target not found for {op_name!r}: {spec.get('target')!r}")

    if op_name == "update_bar":
        shape = pick(target, ("rect", "path", "polygon"))
        bbox = _rect_bbox(shape) if shape is not None else None
        val, base, rate = (
            _to_num(spec.get("new_value")), _to_num(spec.get("baseline")),
            _to_num(spec.get("px_per_unit")),
        )
        if shape is None or bbox is None or None in (val, base, rate):
            raise ValueError("update_bar requires bar shape, new_value, baseline, px_per_unit.")
        vert = str(spec.get("orientation", "v")).lower() in ("v", "vertical")
        tip = (base - val * rate) if vert else (base + val * rate)
        xlo, xhi = (bbox[0], bbox[2]) if vert else (min(base, tip), max(base, tip))
        ylo, yhi = (min(base, tip), max(base, tip)) if vert else (bbox[1], bbox[3])
        corners = [(xlo, ylo), (xhi, ylo), (xhi, yhi), (xlo, yhi)]
        tag = _local_tag(shape)
        if tag == "rect":
            for attr, num in (("x", xlo), ("y", ylo), ("width", xhi - xlo), ("height", yhi - ylo)):
                log(shape, attr, _fmt_num(num))
        elif tag == "polygon":
            log(shape, "points", " ".join(f"{_fmt_num(p[0])},{_fmt_num(p[1])}" for p in corners))
        else:
            log(shape, "d", _fmt_path([{"points": corners, "closed": True}]))
        # Safe selector guard ignores scalar floats passed as err_target.
        err_node = find_target(root, spec.get("err_target"))
        elo, ehi = _to_num(spec.get("err_low")), _to_num(spec.get("err_high"))
        esd = _to_num(spec.get("err_sd", spec.get("new_sd")))
        if err_node is not None and (esd is not None or None not in (elo, ehi)):
            dlo = (val - esd) if (elo is None and esd is not None) else float(elo)
            dhi = (val + esd) if (ehi is None and esd is not None) else float(ehi)
            low_px = (base - dlo * rate) if vert else (base + dlo * rate)
            high_px = (base - dhi * rate) if vert else (base + dhi * rate)
            shift_err(err_node, low_px, high_px, vert)
        label = find_target(root, spec.get("label_target"))
        if label is None and _local_tag(target) == "g" and "label_text" in spec:
            label = pick(target, ("text",))
        if label is not None and spec.get("label_text") is not None:
            _apply_text(label, str(spec["label_text"]), changes, op_name, reason)
        offset = _to_num(spec.get("label_offset"))
        axis_attr = "y" if vert else "x"
        if label is not None and offset is not None and _to_num(label.get(axis_attr)) is not None:
            dest = (tip - offset) if (vert and val >= 0) else (tip + offset)
            log(label, axis_attr, _fmt_num(dest))
    elif op_name == "update_point":
        shape = pick(target, ("circle", "ellipse", "path"))
        dst_x, dst_y = target_xy()
        dst_r = _to_num(spec.get("radius", spec.get("r")))
        if shape is None:
            raise ValueError("update_point target has no marker shape.")
        if dst_x is None and dst_y is None and dst_r is None:
            raise ValueError("update_point requires x/y (or new_x/new_y) or radius.")
        if _local_tag(shape) in ("circle", "ellipse"):
            for attr, coord in (("cx", dst_x), ("cy", dst_y), ("r", dst_r)):
                if coord is not None and (attr != "r" or _local_tag(shape) == "circle"):
                    log(shape, attr, _fmt_num(coord))
        else:
            subs, straight = _parse_subpaths(shape.get("d") or "")
            points = [point for part in subs for point in part["points"]]
            mid_x = 0.5 * (min(point[0] for point in points) + max(point[0] for point in points))
            mid_y = 0.5 * (min(point[1] for point in points) + max(point[1] for point in points))
            delta_x = 0.0 if dst_x is None else (dst_x - mid_x)
            delta_y = 0.0 if dst_y is None else (dst_y - mid_y)
            if straight:
                for part in subs:
                    part["points"] = [
                        (point[0] + delta_x, point[1] + delta_y) for point in part["points"]
                    ]
                log(shape, "d", _fmt_path(subs))
            else:
                prev = (shape.get("transform") or "").strip()
                step = f"translate({_fmt_num(delta_x)}, {_fmt_num(delta_y)})"
                log(shape, "transform", f"{step} {prev}".strip())
    elif op_name == "update_polyline_vertex":
        shape = pick(target, ("polyline", "polygon", "path"))
        if shape is None:
            raise ValueError("update_polyline_vertex requires polyline, polygon, or path.")
        vertex_index = int(spec.get("index", spec.get("vertex_index", 0)))
        dst_x, dst_y = target_xy()
        if dst_x is None and dst_y is None:
            raise ValueError("update_polyline_vertex requires x/y (or new_x/new_y).")
        if _local_tag(shape) in ("polyline", "polygon"):
            nums = [float(token) for token in NUM_RE.findall(shape.get("points") or "")]
            points = list(zip(nums[0::2], nums[1::2]))
            old_x, old_y = points[vertex_index]
            points[vertex_index] = (
                old_x if dst_x is None else dst_x, old_y if dst_y is None else dst_y,
            )
            pts_str = " ".join(f"{_fmt_num(pair[0])},{_fmt_num(pair[1])}" for pair in points)
            log(shape, "points", pts_str)
        else:
            subs, straight = _parse_subpaths(shape.get("d") or "")
            if not straight:
                raise ValueError("update_polyline_vertex requires straight-segment <path>.")
            points = subs[int(spec.get("subpath_index", 0))]["points"]
            old_x, old_y = points[vertex_index]
            points[vertex_index] = (
                old_x if dst_x is None else dst_x, old_y if dst_y is None else dst_y,
            )
            log(shape, "d", _fmt_path(subs))
    elif op_name == "update_heatmap_cell":
        picked = pick(target, ("rect", "path", "polygon"))
        shape = picked if picked is not None else target
        fill = str(spec.get("fill") or spec.get("color") or "").strip()
        if fill:
            paint(shape, "fill", fill)
        label = find_target(root, spec.get("label_target"))
        if label is None and _local_tag(target) == "g":
            label = pick(target, ("text",))
        if label is not None and spec.get("label_text") is not None:
            _apply_text(label, str(spec["label_text"]), changes, op_name, reason)
        if label is not None and fill and spec.get("auto_contrast", True):
            paint(label, "fill", _contrast_ink(fill))
    elif op_name == "update_legend_swatch":
        swatch_tags = ("rect", "circle", "ellipse", "line", "path", "polygon")
        picked = pick(target, swatch_tags)
        shape = picked if picked is not None else target
        for key, prop in (("fill", "fill"), ("stroke", "stroke"), ("stroke_width", "stroke-width")):
            if spec.get(key, spec.get(prop)) is not None:
                paint(shape, prop, str(spec.get(key, spec.get(prop))))
        label = find_target(root, spec.get("label_target"))
        if label is not None and spec.get("label_text") is not None:
            _apply_text(label, str(spec["label_text"]), changes, op_name, reason)
    elif op_name == "set_text":
        text = spec["text"] if spec.get("text") is not None else spec.get("new_text", "")
        span_idx = spec.get("span_index")
        _apply_text(
            target, str(text), changes, op_name, reason,
            None if span_idx is None else int(span_idx),
        )
    elif op_name == "set_style":
        set_css(target, spec.get("style") or spec.get("props") or {})
    elif op_name == "set_attr":
        attrs = dict(spec.get("attrs") or {})
        if "attr" in spec:
            attrs[str(spec["attr"])] = spec.get("value")
        for attr, value in attrs.items():
            log(target, str(attr), None if value is None else str(value))
    elif op_name == "translate_group":
        delta_x = _to_num(spec.get("dx")) or 0.0
        delta_y = _to_num(spec.get("dy")) or 0.0
        step = f"translate({_fmt_num(delta_x)}, {_fmt_num(delta_y)})"
        prev = (target.get("transform") or "").strip()
        mode = str(spec.get("mode", "prepend")).lower()
        joined = step if not prev else (f"{prev} {step}" if mode == "append" else f"{step} {prev}")
        log(target, "transform", joined)
    else:
        raise ValueError(f"Unknown SVG edit op: {raw_op!r}")
    return op_name


def _check_axis(cfg, ops):
    """Validate tick calibration."""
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
            abs(((base - value * slope) if vert else (base + value * slope)) - coord)
            for value, coord in pairs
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


def _render_exports(svg_path, pdf_path, png_path, dpi=300):
    """Export optional PDF/PNG."""
    if not pdf_path and not png_path:
        return {}
    for mod_name in ("chart_kit", "chart_tool"):
        try:
            func = getattr(importlib.import_module(mod_name), "render_svg_to_png_pdf", None)
            if callable(func):
                func(svg_path, png_path=png_path, pdf_path=pdf_path, dpi=dpi)
                return {
                    kind: str(dest) for kind, dest in (("pdf", pdf_path), ("png", png_path))
                    if dest and dest.is_file()
                }
        except Exception:
            continue
    rsvg, result = shutil.which("rsvg-convert"), {}
    if rsvg:
        for fmt, dest in (("pdf", pdf_path), ("png", png_path)):
            if dest:
                dest.parent.mkdir(parents=True, exist_ok=True)
                args = ["-d", str(dpi), "-p", str(dpi)] if fmt == "png" else []
                subprocess.run([rsvg, "-f", fmt, *args, "-o", str(dest), str(svg_path)], check=True)
                result[fmt] = str(dest)
        return result
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as engine:
            browser = engine.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = browser.new_page(device_scale_factor=max(1.0, float(dpi) / 96.0))
            page.goto(svg_path.resolve().as_uri(), wait_until="load")
            if png_path:
                png_path.parent.mkdir(parents=True, exist_ok=True)
                page.locator("svg").first.screenshot(path=str(png_path))
                result["png"] = str(png_path)
            if pdf_path:
                pdf_path.parent.mkdir(parents=True, exist_ok=True)
                page.pdf(path=str(pdf_path), print_background=True)
                result["pdf"] = str(pdf_path)
            browser.close()
    except Exception as exc:
        result["warning"] = str(exc)
    return result


def apply_edit_spec(
    spec: dict[str, Any] | Path | str,
    input_dir: Path | str | None = None,
    work_dir: Path | str | None = None,
    output_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Apply declarative edit spec, verify integrity, write diff and script."""
    data = (
        json.loads(Path(spec).read_text("utf-8")) if isinstance(spec, (Path, str)) else dict(spec)
    )
    in_dir = Path(input_dir or ".")
    work_base = Path(work_dir) if work_dir is not None else in_dir
    out_dir = Path(output_dir) if output_dir is not None else work_base

    def resolve(raw_path, base_dir):
        """Resolve path with out:."""
        text = str(raw_path or "").strip()
        if not text:
            return None
        cand = (out_dir / text[4:]) if text.startswith("out:") else Path(text)
        return cand if cand.is_absolute() else (base_dir / cand)

    src = resolve(data.get("source_svg") or data.get("input_svg") or data.get("before_svg"), in_dir)
    if not src or not src.is_file():
        raise FileNotFoundError(f"Source SVG not found: {src!r}")
    out_svg = resolve(data.get("out_svg") or data.get("output_svg"), out_dir) or (
        out_dir / f"{src.stem}_edited.svg"
    )
    # Keep raw input bytes in memory so in-place saves verify cleanly.
    before_raw = src.read_bytes()
    tree, root = parse_svg(before_raw)
    ops = list(data.get("ops") or data.get("operations") or [])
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
    def rel_disp(path_obj: Path, base: Path) -> str:
        """Return portable relative POSIX path with zero host-dir leakage."""
        try:
            return path_obj.resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            return path_obj.name

    exports = _render_exports(
        out_svg, resolve(data.get("out_pdf"), out_dir),
        resolve(data.get("out_png"), out_dir), int(data.get("dpi", 300)),
    )
    clean_exports = {}
    for key, val in (exports or {}).items():
        if isinstance(val, str) and ("/" in val or "\\" in val):
            clean_exports[key] = rel_disp(Path(val), out_dir)
        else:
            clean_exports[key] = val
    acfg = data.get("axis_check")
    payload = {
        "before_svg": rel_disp(src, in_dir), "after_svg": rel_disp(out_svg, out_dir),
        "before_sha256": hashlib.sha256(before_raw).hexdigest(),
        "after_sha256": hashlib.sha256(after_raw).hexdigest(),
        "preserved_ok": bool(check["preserved_ok"]), "preserve_check": check,
        "ops_applied": applied, "modified_regions": changes,
        "axis_check": _check_axis(acfg, ops) if isinstance(acfg, dict) else None,
        **({"exports": clean_exports} if clean_exports else {}),
    }
    diff_path = resolve(data.get("edit_diff", "edit_diff.json"), out_dir)
    if diff_path:
        _write_lf(diff_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        payload["edit_diff"] = rel_disp(diff_path, out_dir)
    # Emit clean 4-space PEP-8 edit_figure.py unless emit_script is None.
    emit_name = str(data.get("emit_script", "edit_figure.py") or "").strip()
    if emit_name:
        reqs = {Path(str(item)).name for item in (data.get("required_files") or [])}
        snap = work_base / "output_contract.snapshot.json"
        if snap.is_file():
            try:
                snap_obj = json.loads(snap.read_text(encoding="utf-8", errors="replace"))
                reqs.update(Path(str(item)).name for item in (snap_obj.get("required_files") or []))
            except Exception:
                pass
        to_out = bool(data.get("emit_to_output")) or emit_name.startswith("out:") or (
            Path(emit_name).name in reqs
        )
        script_path = resolve(emit_name, out_dir if to_out else work_base)
        clean = {name: val for name, val in data.items() if name != "emit_script"}
        pretty = pprint.pformat(clean, indent=4, width=84, sort_dicts=False)
        snapped = "\n".join(
            " " * (((len(line) - len(line.lstrip(" ")) + 3) // 4) * 4) + line.lstrip(" ")
            for line in pretty.splitlines()
        )
        _write_lf(script_path, EMIT_TEMPLATE.format(spec_literal=snapped))
        payload["emitted_script"] = str(script_path)
    return payload


def inspect_svg(svg_path: Path | str) -> dict[str, Any]:
    """Return compact JSON inventory of SVG groups, panels, shapes, and CSS."""
    root = parse_svg(Path(svg_path))[1]
    nodes = [node for node in root.iter() if _local_tag(node)]
    groups = [node.get("id") for node in nodes if _local_tag(node) == "g" and node.get("id")]
    return {
        "svg": str(svg_path), "viewBox": (root.get("viewBox") or "").strip(), "groups": groups,
        "panels": [name for name in groups if "panel" in name.lower() or len(name) == 1],
        "text_nodes": [
            {"id": node.get("id") or "", "text": " ".join("".join(node.itertext()).split())[:80]}
            for node in nodes if _local_tag(node) == "text"
        ],
        "bars": [
            {
                "id": node.get("id") or "", "tag": _local_tag(node),
                "bbox": [round(coord, 2) for coord in _rect_bbox(node)],
            }
            for node in nodes if _rect_bbox(node) is not None
        ],
        "markers": [
            node.get("id") or _local_tag(node)
            for node in nodes if _local_tag(node) in ("circle", "ellipse")
        ],
        "polylines": [
            node.get("id") or _local_tag(node) for node in nodes
            if _local_tag(node) == "polyline"
            or (_local_tag(node) == "path" and _rect_bbox(node) is None)
        ],
        "css_classes": sorted({cls for node in nodes for cls in (node.get("class") or "").split()}),
        "embedded_rasters": [
            node.get("id") or "image" for node in nodes if _local_tag(node) == "image"
        ],
    }


def main(argv: list[str] | None = None) -> int:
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
        res = apply_edit_spec(Path(args.spec), args.input_dir, args.work_dir, args.output_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        qa_py = Path(__file__).resolve().parent / "verify_qa.py"
        if not res.get("preserved_ok"):
            return 2
        if args.verify and qa_py.is_file():
            cmd = [
                sys.executable, "-B", str(qa_py), "--input-dir", args.input_dir,
                "--work-dir", args.work_dir, "--output-dir", args.output_dir, "--write-result",
                *(["--edit-diff", str(res["edit_diff"])] if res.get("edit_diff") else []),
                *(["--meta", args.meta] if args.meta else []),
                *(["--skip-browser"] if args.skip_browser else []),
            ]
            return subprocess.run(cmd, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1")).returncode
        return 0
    if args.command == "snapshot":
        snap = snapshot_elements(Path(args.svg), _split_ids(args.ids) if args.ids else None)
        _write_lf(Path(args.out), json.dumps(snap, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({"out": args.out, "count": len(snap["elements"])}))
        return 0
    if args.command == "verify":
        check = verify_preservation(
            Path(args.before), Path(args.after),
            preserve_ids=_split_ids(args.preserve_ids) if args.preserve_ids else None,
            allowed_edit_ids=_split_ids(args.allowed_ids) if args.allowed_ids else None,
        )
        print(json.dumps(check, ensure_ascii=False, indent=2))
        return 0 if check.get("preserved_ok") else 2
    print(json.dumps(inspect_svg(Path(args.svg)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
