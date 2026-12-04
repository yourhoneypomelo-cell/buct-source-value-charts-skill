#!/usr/bin/env python3
"""Step 2B: DOM-level source-preserving SVG edit helper and preservation guard (v1.5)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from lxml import etree  # type: ignore

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from probe_env import ensure_utf8_stdio, safe_print_json, sha256_file  # noqa: E402

ensure_utf8_stdio()


def canonical_element_bytes(el: Any) -> bytes:
    """XML-comment/PI-safe deterministic canonicalization for structural comparison."""
    if not isinstance(el.tag, str):
        return b""
    tag = etree.QName(el).localname
    parts = [f"<{tag}"] + [f" {k}={json.dumps(str(v), ensure_ascii=False)}" for k, v in sorted((str(k), str(v)) for k, v in el.attrib.items())] + [">"]
    if el.text and el.text.strip():
        parts.append(el.text.strip())
    for ch in el:
        if not isinstance(ch.tag, str):
            if ch.tail and ch.tail.strip():
                parts.append(ch.tail.strip())
            continue
        parts.append(canonical_element_bytes(ch).decode("utf-8"))
        if ch.tail and ch.tail.strip():
            parts.append(ch.tail.strip())
    parts.append(f"</{tag}>")
    return "".join(parts).encode("utf-8")


def canonical_element_hash(el: Any) -> str:
    return hashlib.sha256(canonical_element_bytes(el)).hexdigest()


def load_svg(svg_path: str | Path) -> tuple[Any, Any]:
    tree = etree.parse(str(svg_path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False))
    return tree, tree.getroot()


def save_svg(tree: Any, out_path: str | Path) -> None:
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tree.write(str(p), encoding="utf-8", xml_declaration=True, pretty_print=False)


def find_by_id(root: Any, element_id: str) -> Any | None:
    found = root.xpath(".//*[@id=$eid]", eid=str(element_id))
    return found[0] if found else None


def set_text(root: Any, element_id: str, new_text: str) -> dict[str, Any]:
    el = find_by_id(root, element_id)
    if el is None:
        raise KeyError(f"SVG element id not found: {element_id}")
    old_text = "".join(el.itertext())
    for ch in list(el):
        el.remove(ch)
    el.text = new_text
    return {"id": element_id, "field": "text", "before": old_text, "after": new_text}


def update_vertical_bar_and_errorbar(
    root: Any,
    bar_id: str,
    new_value: float,
    baseline_y: float,
    y_per_unit: float,
    err_stem_id: str | None = None,
    err_top_id: str | None = None,
    err_bot_id: str | None = None,
    new_sd: float | None = None,
    label_id: str | None = None,
    label_text: str | None = None,
    label_offset_y: float = 8.0,
    source_attrs: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    bar = find_by_id(root, bar_id)
    if bar is None:
        raise KeyError(f"Bar rect id not found: {bar_id}")
    if not isinstance(bar.tag, str):
        raise ValueError(f"Element '{bar_id}' is not an SVG element")
    tag = etree.QName(bar).localname
    if tag != "rect":
        raise ValueError(f"Target '{bar_id}' is <{tag}> rather than <rect>; update its <path d> coordinates directly instead of writing inert @y/@height.")

    def _set_attr(el: Any, eid: str, attr: str, val: str) -> None:
        old = el.get(attr)
        el.set(attr, val)
        if old != val:
            changes.append({"id": eid, "field": f"@{attr}", "before": old, "after": val})

    raw_h = round(new_value * y_per_unit, 3)
    if raw_h >= 0:
        bar_y, bar_h = round(baseline_y - raw_h, 3), raw_h
    else:
        bar_y, bar_h = round(baseline_y, 3), abs(raw_h)
    _set_attr(bar, bar_id, "y", f"{bar_y:g}")
    _set_attr(bar, bar_id, "height", f"{bar_h:g}")
    for k, v in (source_attrs or {}).items():
        _set_attr(bar, bar_id, k if k.startswith("data-") else f"data-{k}", str(v))

    top_y = bar_y
    if new_sd is not None:
        err_top = round(baseline_y - (new_value + new_sd) * y_per_unit, 3)
        err_bot = round(baseline_y - max(0.0, new_value - new_sd) * y_per_unit, 3)
        top_y = err_top
        for eid, y1v, y2v in ((err_stem_id, err_top, err_bot), (err_top_id, err_top, err_top), (err_bot_id, err_bot, err_bot)):
            if eid and (node := find_by_id(root, eid)) is not None:
                _set_attr(node, eid, "y1", f"{y1v:g}")
                _set_attr(node, eid, "y2", f"{y2v:g}")

    if label_id and (lbl := find_by_id(root, label_id)) is not None:
        _set_attr(lbl, label_id, "y", f"{round(top_y - label_offset_y, 3):g}")
        if label_text is not None:
            old_t = "".join(lbl.itertext())
            for ch in list(lbl):
                lbl.remove(ch)
            lbl.text = label_text
            if old_t != label_text:
                changes.append({"id": label_id, "field": "text", "before": old_t, "after": label_text})
    return changes


def snapshot_svg(svg_path: Path) -> dict[str, Any]:
    _, root = load_svg(svg_path)
    elements: dict[str, dict[str, Any]] = {}
    for el in root.xpath(".//*[@id]"):
        if not isinstance(el.tag, str) or not el.get("id"):
            continue
        eid, tag = el.get("id"), etree.QName(el).localname
        elements[eid] = {"tag": tag, "sha256": canonical_element_hash(el), "attrib": dict(el.attrib), "text": "".join(el.itertext()).strip() if tag == "text" else None}
    return {"svg_file": svg_path.name, "svg_sha256": sha256_file(svg_path), "viewBox": root.get("viewBox"), "width": root.get("width"), "height": root.get("height"), "element_count": len(elements), "elements": elements}


def verify_preservation_and_diff(orig_svg: str | Path, edited_svg: str | Path, preserve_ids: list[str], source_file: str = "") -> dict[str, Any]:
    orig_svg, edited_svg = Path(orig_svg), Path(edited_svg)
    _, orig_root = load_svg(orig_svg)
    _, edit_root = load_svg(edited_svg)
    preserved_regions: list[dict[str, Any]] = []
    violations: list[str] = []
    for pid in preserve_ids:
        o_el, e_el = find_by_id(orig_root, pid), find_by_id(edit_root, pid)
        if o_el is None:
            violations.append(f"Preserved id '{pid}' not found in original SVG")
            preserved_regions.append({"id": pid, "preserved": False, "reason": "missing_in_original"})
        elif e_el is None:
            violations.append(f"Preserved id '{pid}' MISSING in edited SVG")
            preserved_regions.append({"id": pid, "preserved": False, "reason": "missing_in_edited"})
        else:
            oh, eh = canonical_element_hash(o_el), canonical_element_hash(e_el)
            if oh != eh:
                violations.append(f"Preserved id '{pid}' WAS MODIFIED (orig={oh[:12]} != edited={eh[:12]})")
                preserved_regions.append({"id": pid, "preserved": False, "orig_sha256": oh, "edited_sha256": eh})
            else:
                preserved_regions.append({"id": pid, "preserved": True, "sha256": oh})

    orig_by_id = {el.get("id"): el for el in orig_root.xpath(".//*[@id]") if isinstance(el.tag, str) and el.get("id")}
    edit_by_id = {el.get("id"): el for el in edit_root.xpath(".//*[@id]") if isinstance(el.tag, str) and el.get("id")}
    changed: list[dict[str, Any]] = []
    for eid in sorted(set(orig_by_id) | set(edit_by_id)):
        o_el, e_el = orig_by_id.get(eid), edit_by_id.get(eid)
        if o_el is None and e_el is not None:
            changed.append({"id": eid, "status": "added", "tag": etree.QName(e_el).localname})
        elif o_el is not None and e_el is None:
            changed.append({"id": eid, "status": "removed", "tag": etree.QName(o_el).localname})
        elif o_el is not None and e_el is not None:
            tag = etree.QName(e_el).localname
            diffs = [{"field": f"@{k}", "before": o_el.get(k), "after": e_el.get(k)} for k in sorted(set(o_el.attrib) | set(e_el.attrib)) if o_el.get(k) != e_el.get(k)]
            if tag == "text":
                ot, et = "".join(o_el.itertext()).strip(), "".join(e_el.itertext()).strip()
                if ot != et:
                    diffs.append({"field": "text", "before": ot, "after": et})
            if diffs:
                changed.append({"id": eid, "status": "modified", "tag": tag, "changes": diffs})

    return {
        "schema_version": "1.5", "original_svg": orig_svg.name, "edited_svg": edited_svg.name,
        "original_sha256": sha256_file(orig_svg), "edited_sha256": sha256_file(edited_svg),
        "source_file": source_file, "source_preserving_verified": len(violations) == 0,
        "preserved_regions": preserved_regions, "violations": violations,
        "changed_element_count": len(changed), "changed_elements": changed,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Source-preserving SVG DOM snapshot & preservation verifier.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_snap = sub.add_parser("snapshot")
    p_snap.add_argument("--svg", required=True)
    p_snap.add_argument("--out", required=True)
    p_ver = sub.add_parser("verify")
    p_ver.add_argument("--orig", required=True)
    p_ver.add_argument("--edited", required=True)
    p_ver.add_argument("--preserve-ids", default="")
    p_ver.add_argument("--source-file", default="")
    p_ver.add_argument("--diff-out", default="")
    args = ap.parse_args()

    if args.cmd == "snapshot":
        snap = snapshot_svg(Path(args.svg).resolve())
        out = Path(args.out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        safe_print_json({"snapshot_out": out.as_posix(), "element_count": snap["element_count"], "viewBox": snap["viewBox"]})
        return 0
    pids = [x.strip() for x in args.preserve_ids.split(",") if x.strip()]
    diff = verify_preservation_and_diff(Path(args.orig).resolve(), Path(args.edited).resolve(), pids, source_file=args.source_file)
    if args.diff_out:
        dp = Path(args.diff_out).resolve()
        dp.parent.mkdir(parents=True, exist_ok=True)
        dp.write_text(json.dumps(diff, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    safe_print_json({"source_preserving_verified": diff["source_preserving_verified"], "preserved_count": sum(1 for r in diff["preserved_regions"] if r.get("preserved")), "changed_element_count": diff["changed_element_count"], "violations": diff["violations"]})
    return 0 if diff["source_preserving_verified"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
