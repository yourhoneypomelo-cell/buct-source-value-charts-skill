"""Source-preserving SVG editor & exporter."""
import sys
sys.dont_write_bytecode = True
import argparse, hashlib, io, json, math, os, re, shutil
from pathlib import Path
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import ingest  # noqa: E402
try:
    from lxml import etree as ET_LIB
    HAS_LXML = True
except ImportError:
    import xml.etree.ElementTree as ET_LIB  # type: ignore[no-redef]
    HAS_LXML = False
SVG_NS, XLINK_NS = "http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink"
XML_SPACE, XLINK_HREF = "{http://www.w3.org/XML/1998/namespace}space", f"{{{XLINK_NS}}}href"
if not HAS_LXML:
    ET_LIB.register_namespace("", SVG_NS)
    ET_LIB.register_namespace("xlink", XLINK_NS)
CMD_ARITY = {"M": 2, "L": 2, "T": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "A": 7, "Z": 0}
NUM_PAT = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
NUM_RE, CSS_RE = re.compile(NUM_PAT), re.compile(r"([^{}]+)\{([^{}]*)\}")
TX_LEAD_RE = re.compile(r"^\s*translate\(\s*([^,)\s]+)(?:[\s,]+([^)\s]+))?\s*\)(.*)$")
PDF_DATE_RE = re.compile(rb"(/(?:CreationDate|ModDate)\s*)\(([^)]*)\)")
PDF_ID_RE = re.compile(rb"(/ID\s*\[\s*)<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>(\s*\])")
def local_tag(node):
    """Return local XML tag."""
    raw_tag = getattr(node, "tag", None)
    return raw_tag.rsplit("}", 1)[-1] if isinstance(raw_tag, str) else ""
def _clean(value):
    return ("" if value is None else str(value)).strip()
def _elem_id(node):
    return _clean(node.get("id")) if local_tag(node) else ""
def _parents(root):
    return {child: parent for parent in root.iter() for child in parent}
def _pick(mapping, *keys, default=None):
    return next((mapping[name] for name in keys if mapping.get(name) is not None), default)
def _nums(text):
    return [float(item) for item in NUM_RE.findall(str(text or "").replace("\u2212", "-"))]
def _num_attr(node, attr, default=0.0):
    vals = _nums(node.get(attr))
    return vals[0] if vals else default
def _fmt_num(value):
    clean = 0.0 if abs(value) < 1e-9 else float(value)
    text = f"{clean:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text
def _set_num(node, attr, value):
    node.set(attr, _fmt_num(value))
def _set_attr(node, attr, value):
    clean = _clean(value)
    node.set(attr, clean) if clean else node.attrib.pop(attr, None)
_uniq = ingest._uniq
def _split_ids(raw_ids):
    items = raw_ids.split(",") if isinstance(raw_ids, str) else (raw_ids or ())
    return _uniq(_clean(item).lstrip("#") for item in items)
def _fmt_pts(nums):
    return " ".join(f"{_fmt_num(nums[slot])},{_fmt_num(nums[slot + 1])}" for slot in range(0, len(nums) - 1, 2))
def id_map(root):
    """Map element IDs under root."""
    return {ident: elem for elem in root.iter() if (ident := _elem_id(elem))}
def style_map(style_text):
    """Parse inline CSS dict."""
    return {prop.strip().lower(): item.strip() for part in (style_text or "").split(";") if ":" in part for prop, item in (part.split(":", 1),) if prop.strip() and item.strip()}
def _merge_style(style_text, updates):
    merged = style_map(style_text)
    for prop, item in updates.items():
        name, clean = _clean(prop).lower().replace("_", "-"), _clean(item)
        merged.__setitem__(name, clean) if clean else merged.pop(name, None)
    return "; ".join(f"{prop}: {item}" for prop, item in merged.items())
def css_rules(root):
    """Extract <style> rules."""
    return [(part.strip(), dict(decls)) for elem in root.iter() if local_tag(elem) == "style" for match in CSS_RE.finditer(re.sub(r"/\*.*?\*/", "", "".join(elem.itertext()), flags=re.DOTALL)) if (decls := style_map(match.group(2))) for part in match.group(1).split(",") if part.strip()]
def node_hit(selector, node):
    """Match CSS selector."""
    if not (tag_name := local_tag(node)):
        return False
    parts = [part for part in re.split(r"[\s>+~]+", re.sub(r"::?[\w-]+(?:\([^)]*\))?", "", _clean(selector))) if part]
    if not parts or parts[-1] == "*":
        return bool(parts)
    checks, base = re.findall(r"\[([\w:-]+)(?:=['\"]?([^'\"\]]+)['\"]?)?\]", parts[-1]), re.sub(r"\[[^\]]+\]", "", parts[-1])
    want_tag = match.group(1).lower() if (match := re.match(r"^([a-zA-Z][\w-]*)", base)) else ""
    want_ids, want_cls, classes = re.findall(r"#([\w-]+)", base), re.findall(r"\.([\w-]+)", base), set((node.get("class") or "").split())
    return bool(want_tag or want_ids or want_cls or checks) and (not want_tag or tag_name.lower() == want_tag) and all(item == _elem_id(node) for item in want_ids) and all(item in classes for item in want_cls) and all((curr := node.get(name)) is not None and (not want or curr == want) for name, want in checks)
def rel_path(target_path, base_dir):
    """POSIX relative path."""
    try:
        return Path(target_path).resolve().relative_to(Path(base_dir).resolve()).as_posix()
    except ValueError:
        return Path(target_path).as_posix()
def _write_atomic(dest_path, data):
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path := dest_path.with_name(f".{dest_path.name}.tmp")).write_bytes(data.replace("\r\n", "\n").encode() if isinstance(data, str) else data)
    os.replace(str(tmp_path), str(dest_path))
_save_json = ingest.write_json
def _to_xml(node, tree=None):
    return ET_LIB.tostring(tree if (HAS_LXML and tree is not None and tree.getroot() is node) else node, encoding="unicode", **({"xml_declaration": False} if HAS_LXML else {}))
def parse_svg(svg_source):
    """Parse SVG with PIs."""
    raw_bytes = svg_source if isinstance(svg_source, bytes) else (Path(svg_source).read_bytes() if isinstance(svg_source, Path) or (not str(svg_source).lstrip().startswith("<") and Path(svg_source).is_file()) else str(svg_source).encode())
    text = raw_bytes.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
    decl, prolog = (match.group(1).strip() if (match := re.match(r"^\s*(<\?xml\b[^?]*\?>)", text)) else ""), (text[:slot] if (slot := text.find("<svg")) > 0 else "")
    if HAS_LXML:
        tree = ET_LIB.parse(io.BytesIO(text.encode()), ET_LIB.XMLParser(remove_blank_text=False, remove_comments=False, resolve_entities=False, huge_tree=True))
        return tree.getroot(), {"tree": tree, "xml_decl": decl, "prolog": prolog}
    return ET_LIB.fromstring(text.encode()), {"tree": None, "xml_decl": decl, "prolog": prolog}
def _mul_ctm(left, right):
    return (left[0] * right[0] + left[2] * right[1], left[1] * right[0] + left[3] * right[1], left[0] * right[2] + left[2] * right[3], left[1] * right[2] + left[3] * right[3], left[0] * right[4] + left[2] * right[5] + left[4], left[1] * right[4] + left[3] * right[5] + left[5])
def _parse_transform(tx_text):
    matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for match in re.finditer(r"([a-zA-Z]+)\s*\(([^)]*)\)", tx_text or ""):
        name, vals = match.group(1).lower(), _nums(match.group(2))
        if not vals:
            continue
        if name == "matrix" and len(vals) >= 6:
            step = tuple(vals[:6])
        elif name == "translate":
            step = (1.0, 0.0, 0.0, 1.0, vals[0], vals[1] if len(vals) > 1 else 0.0)
        elif name == "scale":
            step = (vals[0], 0.0, 0.0, vals[1] if len(vals) > 1 else vals[0], 0.0, 0.0)
        elif name == "rotate":
            cosv, sinv, (cx_v, cy_v) = math.cos(math.radians(vals[0])), math.sin(math.radians(vals[0])), ((vals[1], vals[2]) if len(vals) >= 3 else (0.0, 0.0))
            step = (cosv, sinv, -sinv, cosv, cx_v - cosv * cx_v + sinv * cy_v, cy_v - sinv * cx_v - cosv * cy_v)
        elif name in ("skewx", "skewy"):
            tanv = math.tan(math.radians(vals[0]))
            step = (1.0, 0.0, tanv, 1.0, 0.0, 0.0) if name == "skewx" else (1.0, tanv, 0.0, 1.0, 0.0, 0.0)
        else:
            continue
        matrix = _mul_ctm(matrix, step)
    return matrix
def apply_ctm(ctm, x_val, y_val):
    """Apply affine CTM."""
    return (ctm[0] * x_val + ctm[2] * y_val + ctm[4], ctm[1] * x_val + ctm[3] * y_val + ctm[5])
def compute_ancestor_ctm(element, root=None, *, include_self=False):
    """Compute cumulative CTM."""
    pmap = None if (HAS_LXML and hasattr(element, "getparent")) else (_parents(root) if root is not None else {})
    curr, chain, matrix = (element if include_self else (element.getparent() if pmap is None else pmap.get(element))), [], (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    while curr is not None:
        chain.append(curr)
        curr = curr.getparent() if pmap is None else pmap.get(curr)
    for node in reversed(chain):
        if local_tag(node) and (tx_val := node.get("transform")):
            matrix = _mul_ctm(matrix, _parse_transform(tx_val))
    return matrix
def xml_semantic(node):
    """Canonical XML tuple."""
    if not (tag_name := local_tag(node)):
        return None
    attrs = tuple((attr, ";".join(f"{prop}:{item}" for prop, item in sorted(style_map(value).items())) if attr == "style" else _clean(value)) for attr, value in sorted(node.attrib.items()))
    keep = tag_name in ("text", "tspan") or node.get(XML_SPACE) == "preserve"
    return (tag_name, attrs, (node.text or "") if keep else _clean(node.text), (node.tail or "") if (tag_name == "tspan" and node.tail) else _clean(node.tail), tuple(item for child in node if (item := xml_semantic(child)) is not None))
def _digest(payload):
    return hashlib.sha256(ingest._jdump(payload).encode()).hexdigest()
def _snap_map(root, ids_list=None):
    mapping, rules, result = id_map(root), css_rules(root), {}
    for ident in (_split_ids(ids_list) if ids_list else sorted(mapping)):
        if (node := mapping.get(ident)) is None:
            continue
        sem_t, ctm_v, descs = xml_semantic(node), [round(float(item), 4) for item in compute_ancestor_ctm(node, root)], [desc for desc in node.iter() if local_tag(desc)]
        refs = {href[1:] for desc in descs for attr in ("href", XLINK_HREF) if (href := _clean(desc.get(attr))).startswith("#")} | {ref_id for desc in descs for item in desc.attrib.values() for ref_id in re.findall(r"url\(\s*['\"]?#([^)'\"\s]+)['\"]?\s*\)", str(item))}
        css_rows = [[local_tag(desc), _elem_id(desc), sorted({prop: item for rule, decls in rules if node_hit(rule, desc) for prop, item in decls.items()}.items())] for desc in descs]
        anon = tuple(xml_semantic(child) for child in node if local_tag(child) and not _elem_id(child))
        result[ident] = {"tag": sem_t[0], "hash": _digest(sem_t), "ctm": ctm_v, "css": _digest(css_rows), "defs": {ref_id: _digest(xml_semantic(mapping[ref_id])) for ref_id in sorted(refs) if ref_id in mapping}, "_own": (sem_t[0], sem_t[1], sem_t[2], tuple(ctm_v), tuple(css_rows[0][2]), anon)}
    return result
def snapshot_elements(svg_source, element_ids=None):
    """Snapshot SVG elements."""
    root = parse_svg(svg_source)[0]
    return {"viewBox": _clean(root.get("viewBox")), "elements": {ident: {field: item for field, item in record.items() if field != "_own"} for ident, record in _snap_map(root, element_ids).items()}}
def verify_preservation(before_svg, after_svg, *, preserve_ids=None, allowed_edit_ids=None, edited_ids=None):
    """Verify frozen IDs."""
    snap = before_svg if isinstance(before_svg, dict) else (json.loads(Path(before_svg).read_text("utf-8")) if isinstance(before_svg, (Path, str)) and str(before_svg).lower().endswith(".json") and Path(before_svg).is_file() else None)
    after_root, before_root = parse_svg(after_svg)[0], (None if snap is not None else parse_svg(before_svg)[0])
    before_snap, before_vb = ((snap.get("elements") or {}), _clean(snap.get("viewBox"))) if snap is not None else (_snap_map(before_root), _clean(before_root.get("viewBox")))
    after_snap, after_vb = _snap_map(after_root), _clean(after_root.get("viewBox"))
    frozen, allowed = _split_ids(preserve_ids), set(_split_ids(allowed_edit_ids)) | set(_split_ids(edited_ids))
    vb_bad = bool(frozen and before_vb and after_vb != before_vb)
    violations, pres_map = ([{"id": "viewBox", "reason": "viewbox_changed"}] if vb_bad else []), {}
    for keep_id in frozen:
        if keep_id not in after_snap or keep_id not in before_snap:
            pres_map[keep_id] = (reason := "missing" if keep_id not in after_snap else "missing_in_before")
            violations.append({"id": keep_id, "reason": reason})
        else:
            reasons = [lbl for lbl, fld in (("subtree_changed", "hash"), ("ancestor_ctm_changed", "ctm"), ("css_rule_changed", "css"), ("use_def_changed", "defs")) if after_snap[keep_id].get(fld) != before_snap[keep_id].get(fld)]
            violations.extend({"id": keep_id, "reason": reason} for reason in reasons)
            pres_map[keep_id] = reasons or "ok"
    trees, changed, unauth = [(id_map(after_root), _parents(after_root))] + ([(id_map(before_root), _parents(before_root))] if before_root is not None else []), [], []
    for ident in sorted(set(before_snap) | set(after_snap)):
        prev_rec, curr_rec = before_snap.get(ident), after_snap.get(ident)
        if prev_rec and curr_rec and (prev_rec["_own"] == curr_rec["_own"] if "_own" in prev_rec else prev_rec.get("hash") == curr_rec.get("hash")):
            continue
        changed.append(ident)
        if allowed_edit_ids is not None and ident not in allowed:
            found = False
            for nmap, pmap in trees:
                curr = pmap.get(nmap.get(ident))
                while curr is not None and not found:
                    found, curr = (_elem_id(curr) in allowed), pmap.get(curr)
            unauth.append(ident) if not found else None
    unauth_ids = _uniq(unauth + [str(item["id"]) for item in violations if item.get("id")])
    ok_flag = not violations and not unauth_ids
    pres_frac = (0.0 if vb_bad else round(sum(status == "ok" for status in pres_map.values()) / len(frozen), 4)) if frozen else (round(max(0, len(before_snap) - len(set(changed) & set(before_snap))) / len(before_snap), 4) if before_snap else 1.0)
    return {"preserved_ok": ok_flag, "source_preserving_verified": ok_flag, "preserved_fraction": pres_frac, "changed_ids": changed, "unauthorized_ids": unauth_ids, "violations": violations, "preserved_regions": pres_map}
def _parse_path_cmds(path_d):
    cmds, matches = [], list(re.finditer(r"[MmLlHhVvCcSsQqTtAaZz]", path_d or ""))
    for index, match in enumerate(matches):
        code, seg_txt = match.group(0), path_d[match.end():(matches[index + 1].start() if index + 1 < len(matches) else len(path_d))]
        if (arity := CMD_ARITY[code.upper()]) == 0:
            cmds.append((code, []))
            continue
        if code.upper() == "A":
            nums, cursor = [], 0
            while found := re.match(r"[\s,]*([01])" if (len(nums) % 7) in (3, 4) else rf"[\s,]*({NUM_PAT})", seg_txt[cursor:]):
                nums.append(float(found.group(1)))
                cursor += found.end()
        else:
            nums = _nums(seg_txt)
        cur_code = code
        for offset in range(0, len(nums) - arity + 1, arity):
            cmds.append((cur_code, nums[offset:offset + arity]))
            cur_code = "L" if cur_code == "M" else ("l" if cur_code == "m" else cur_code)
    return cmds
def _fmt_path_cmds(cmds):
    return " ".join(code + " ".join(str(int(round(item))) if (code.upper() == "A" and slot in (3, 4)) else _fmt_num(item) for slot, item in enumerate(vals)) for code, vals in cmds)
def _trace_path(cmds):
    cur_x = cur_y = start_x = start_y = 0.0
    trace = []
    for cmd_idx, (code, vals) in enumerate(cmds):
        if (upper := code.upper()) == "Z":
            cur_x, cur_y = start_x, start_y
            continue
        is_rel = code.islower()
        if upper in ("H", "V"):
            cur_x, cur_y = (((cur_x + vals[0]) if is_rel else vals[0]) if upper == "H" else cur_x), (((cur_y + vals[0]) if is_rel else vals[0]) if upper == "V" else cur_y)
        else:
            cur_x, cur_y = ((cur_x + vals[-2]) if is_rel else vals[-2]), ((cur_y + vals[-1]) if is_rel else vals[-1])
            start_x, start_y = (cur_x, cur_y) if upper == "M" else (start_x, start_y)
        trace.append((cmd_idx, code, cur_x, cur_y))
    return trace
def parse_path_vertices(path_d):
    """Parse SVG path vertices."""
    return [(pos_x, pos_y) for _, _, pos_x, pos_y in _trace_path(_parse_path_cmds(path_d))]
def _translate_path_cmds(cmds, delta_x, delta_y):
    shifted = []
    for index, (code, vals) in enumerate(cmds):
        next_v = list(vals)
        if code == "m" and index == 0:
            next_v[0], next_v[1] = next_v[0] + delta_x, next_v[1] + delta_y
        elif code.isupper() and code != "Z":
            if code in ("H", "V"):
                next_v[0] += delta_x if code == "H" else delta_y
            elif code == "A":
                next_v[5], next_v[6] = next_v[5] + delta_x, next_v[6] + delta_y
            else:
                next_v = [item + (delta_y if slot % 2 else delta_x) for slot, item in enumerate(next_v)]
        shifted.append((code, next_v))
    return shifted
def _update_path_anchor(cmds, vertex_idx, new_x, new_y):
    if not (trace := _trace_path(cmds)):
        return cmds
    slot = vertex_idx + len(trace) if vertex_idx < 0 else vertex_idx
    if not (0 <= slot < len(trace)):
        raise IndexError(f"Path vertex {vertex_idx} out of range ({len(trace)})")
    cmd_idx, _, old_x, old_y = trace[slot]
    delta_x, delta_y, updated = new_x - old_x, new_y - old_y, [(code, list(vals)) for code, vals in cmds]
    code, vals = updated[cmd_idx]
    upper = code.upper()
    if upper in ("H", "V"):
        updated[cmd_idx] = ("L", [new_x, new_y]) if code.isupper() else ("l", [vals[0] + delta_x, delta_y] if upper == "H" else [delta_x, vals[0] + delta_y])
    elif upper != "Z":
        vals[-2], vals[-1] = (new_x, new_y) if code.isupper() else (vals[-2] + delta_x, vals[-1] + delta_y)
        if upper in ("C", "S"):
            ctrl = 2 if upper == "C" else 0
            vals[ctrl], vals[ctrl + 1] = vals[ctrl] + delta_x, vals[ctrl + 1] + delta_y
    if cmd_idx + 1 < len(updated):
        ncode, nvals = updated[cmd_idx + 1]
        if ncode.islower() and ncode != "z":
            if ncode in ("h", "v"):
                nvals[0] -= delta_x if ncode == "h" else delta_y
            else:
                nvals[-2], nvals[-1] = nvals[-2] - delta_x, nvals[-1] - delta_y
                if ncode == "c":
                    nvals[2], nvals[3] = nvals[2] - delta_x, nvals[3] - delta_y
        elif ncode == "C":
            nvals[0], nvals[1] = nvals[0] + delta_x, nvals[1] + delta_y
    return updated
def _shape_bbox(node):
    tag_name = local_tag(node)
    if tag_name == "rect":
        pos_x, pos_y = _num_attr(node, "x"), _num_attr(node, "y")
        return (pos_x, pos_y, pos_x + _num_attr(node, "width"), pos_y + _num_attr(node, "height"))
    if tag_name in ("circle", "ellipse"):
        cx_v, cy_v, rx_v = _num_attr(node, "cx"), _num_attr(node, "cy"), _num_attr(node, "r" if tag_name == "circle" else "rx")
        ry_v = rx_v if tag_name == "circle" else _num_attr(node, "ry")
        return (cx_v - rx_v, cy_v - ry_v, cx_v + rx_v, cy_v + ry_v)
    if tag_name == "line":
        coords = [_num_attr(node, attr) for attr in ("x1", "y1", "x2", "y2")]
        return (min(coords[0], coords[2]), min(coords[1], coords[3]), max(coords[0], coords[2]), max(coords[1], coords[3]))
    if tag_name in ("polygon", "polyline") and len(nums := _nums(node.get("points"))) >= 2:
        return (min(nums[0::2]), min(nums[1::2]), max(nums[0::2]), max(nums[1::2]))
    if tag_name == "path" and (verts := parse_path_vertices(node.get("d") or "")):
        xvals, yvals = zip(*verts)
        return (min(xvals), min(yvals), max(xvals), max(yvals))
    return None
def _find_target(root, target, lookup=None):
    query = _clean((target.get("id") or target.get("selector")) if isinstance(target, dict) else target)
    if not query:
        return None
    mapping = id_map(root) if lookup is None else lookup
    if query.startswith("#") or query in mapping:
        return mapping.get(query.lstrip("#"))
    if "/" in query:
        head, tail = query.split("/", 1)
        return None if (parent := _find_target(root, head, mapping)) is None else _find_target(parent, tail)
    match = re.match(r"^(.+?)\[(\d+)\]$", query)
    expr, slot = (match.group(1).strip(), int(match.group(2))) if match else (query, 0)
    hits = [elem for elem in root.iter() if elem is not root and node_hit(expr, elem)]
    return hits[slot] if 0 <= slot < len(hits) else None
def _contrast_ink(color):
    text = _clean(color)
    if match := re.match(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$", text):
        hex_code = match.group(1)
        digits = "".join(char * 2 for char in hex_code) if len(hex_code) == 3 else hex_code
        channels = [int(digits[slot:slot + 2], 16) / 255.0 for slot in (0, 2, 4)]
    elif match := re.match(r"^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)", text):
        channels = [min(255.0, max(0.0, float(match.group(slot)))) / 255.0 for slot in (1, 2, 3)]
    else:
        return None
    linear = [item / 12.92 if item <= 0.03928 else ((item + 0.055) / 1.055) ** 2.4 for item in channels]
    return "#111111" if (0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]) > 0.34 else "#FFFFFF"
def _set_paint(node, prop, value, rules=None):
    clean = _clean(prop).lower().replace("_", "-")
    if _clean(node.get("style")) or any(clean in decls and node_hit(rule, node) for rule, decls in (rules or ())):
        _set_attr(node, "style", _merge_style(node.get("style"), {clean: value}))
        node.attrib.pop(clean, None)
    else:
        _set_attr(node, clean, value)
def _edit_translate(node, new_x=None, new_y=None, delta_x=0.0, delta_y=0.0):
    existing = _clean(node.get("transform"))
    if lead := TX_LEAD_RE.match(existing):
        old_x, old_y = (_nums(lead.group(1)) or [0.0])[0], (_nums(lead.group(2)) or [0.0])[0]
        next_x, next_y = (old_x + delta_x if new_x is None else float(new_x)), (old_y + delta_y if new_y is None else float(new_y))
        node.set("transform", f"translate({_fmt_num(next_x)},{_fmt_num(next_y)}){lead.group(3)}")
        return (next_x - old_x, next_y - old_y)
    shift_x, shift_y = float(delta_x if new_x is None else new_x), float(delta_y if new_y is None else new_y)
    node.set("transform", f"translate({_fmt_num(shift_x)},{_fmt_num(shift_y)})" + (f" {existing}" if existing else ""))
    return (shift_x, shift_y)
def _set_xy(node, new_x=None, new_y=None, delta_x=0.0, delta_y=0.0):
    tag_name = local_tag(node)
    is_cir = tag_name in ("circle", "ellipse")
    if is_cir or (tag_name in ("rect", "text", "tspan", "use", "image") and ("x" in node.attrib or "y" in node.attrib or not TX_LEAD_RE.match(node.get("transform") or ""))):
        shifts = []
        for attr, target_v, diff_v in ((("cx", new_x, delta_x), ("cy", new_y, delta_y)) if is_cir else (("x", new_x, delta_x), ("y", new_y, delta_y))):
            old_v = _num_attr(node, attr)
            next_v = old_v + diff_v if target_v is None else float(target_v)
            _set_num(node, attr, next_v) if (target_v is not None or diff_v or attr in ("cx", "cy")) else None
            shifts.append(next_v - old_v)
        return (shifts[0], shifts[1])
    if tag_name not in ("line", "polygon", "polyline", "path"):
        return _edit_translate(node, new_x, new_y, delta_x, delta_y)
    bbox = _shape_bbox(node)
    shift_x, shift_y = (delta_x if (new_x is None or not bbox) else float(new_x) - 0.5 * (bbox[0] + bbox[2])), (delta_y if (new_y is None or not bbox) else float(new_y) - 0.5 * (bbox[1] + bbox[3]))
    if tag_name == "line":
        [_set_num(node, attr, _num_attr(node, attr) + diff) for attr, diff in (("x1", shift_x), ("y1", shift_y), ("x2", shift_x), ("y2", shift_y))]
    elif tag_name == "path" and node.get("d"):
        node.set("d", _fmt_path_cmds(_translate_path_cmds(_parse_path_cmds(node.get("d")), shift_x, shift_y)))
    elif len(nums := _nums(node.get("points"))) >= 2:
        node.set("points", _fmt_pts([nums[slot] + (shift_y if slot % 2 else shift_x) for slot in range(len(nums))]))
    return (shift_x, shift_y)
def _new_child(parent, tag_name, attrib=None):
    child = ET_LIB.SubElement(parent, f"{{{SVG_NS}}}{tag_name}" if str(getattr(parent, "tag", "")).startswith("{") else tag_name)
    child.attrib.update({str(field): str(item) for field, item in (attrib or {}).items() if item is not None})
    return child
def _apply_text(node, text_val=None, span_index=None, runs=None):
    spans, text = [child for child in node if local_tag(child) == "tspan"], ("" if text_val is None else str(text_val))
    if not runs:
        node.set(XML_SPACE, "preserve") if (text != text.strip() or "  " in text) else None
        if span_index is not None and spans:
            spans[int(span_index)].text = text
            return
        if "\n" not in text and not re.search(r"\*[^*]+\*", text):
            if len(spans) == 1 and not _clean(node.text):
                spans[0].text = text
                return
            [node.remove(child) for child in spans]
            node.text = text
            return
        base_x, runs = node.get("x") or (spans[0].get("x") if spans else None), []
        for row_i, line in enumerate(text.split("\n")):
            for slot, part in enumerate([chunk for chunk in re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*)", line) if chunk] or [""]):
                bold, italic = (len(part) > 4 and part[:2] == "**" == part[-2:]), False
                italic = not bold and len(part) > 2 and part[:1] == "*" == part[-1:]
                runs.append({"text": part[2:-2] if bold else (part[1:-1] if italic else part), "bold": bold, "italic": italic, "x": base_x if "\n" in text and not slot else None, "dy": "1.2em" if "\n" in text and not slot and row_i else None})
    [node.remove(child) for child in spans]
    node.text = ""
    node.set(XML_SPACE, "preserve")
    for item in runs:
        attrs = {prop.replace("_", "-"): str(item[prop]) for prop in ("x", "dx", "dy", "fill", "font_size") if item.get(prop) is not None} | ({"font-style": "italic"} if item.get("italic") else {}) | ({"font-weight": "bold"} if item.get("bold") else {}) | ({"baseline-shift": "super" if item.get("superscript") else "sub", "font-size": str(item.get("font_size") or "75%")} if (item.get("superscript") or item.get("subscript")) else {})
        _new_child(node, "tspan", attrs).text = str(item.get("text", ""))
def _shift_err(root, node, delta_x, delta_y, new_low=None, new_high=None, vert=True, cap_ids=None, lookup=None):
    if node is None:
        return []
    mapping, base_id, tag_el = (id_map(root) if lookup is None else lookup), _elem_id(node), local_tag(node)
    caps = [mapping[name] for name in (_split_ids(cap_ids) or ([f"{base_id}_top", f"{base_id}_bot"] if base_id else [])) if name in mapping]
    touched = _uniq([base_id, *(_elem_id(cap_el) for cap_el in caps)])
    if new_low is not None and new_high is not None and tag_el in ("line", "path"):
        low_v, high_v = sorted((float(new_low), float(new_high)))
        top_v, bot_v, attr_a, attr_b = (low_v, high_v, "y1", "y2") if vert else (high_v, low_v, "x1", "x2")
        if tag_el == "line":
            same = (_num_attr(node, attr_a) <= _num_attr(node, attr_b)) if vert else (_num_attr(node, attr_a) >= _num_attr(node, attr_b))
            _set_num(node, attr_a, top_v if same else bot_v)
            _set_num(node, attr_b, bot_v if same else top_v)
        elif (bbox := _shape_bbox(node)) is not None:
            mid_c = 0.5 * ((bbox[0] + bbox[2]) if vert else (bbox[1] + bbox[3]))
            node.set("d", f"M {_fmt_num(mid_c)} {_fmt_num(top_v)} L {_fmt_num(mid_c)} {_fmt_num(bot_v)}" if vert else f"M {_fmt_num(bot_v)} {_fmt_num(mid_c)} L {_fmt_num(top_v)} {_fmt_num(mid_c)}")
        for cap_el in caps:
            coord = top_v if any(word in _elem_id(cap_el).lower() for word in ("top", "high")) else bot_v
            if local_tag(cap_el) == "line":
                [_set_num(cap_el, attr, coord) for attr in (attr_a, attr_b)]
            elif (cbbox := _shape_bbox(cap_el)) is not None:
                cur_c = 0.5 * ((cbbox[1] + cbbox[3]) if vert else (cbbox[0] + cbbox[2]))
                _set_xy(cap_el, None, None, 0.0 if vert else coord - cur_c, coord - cur_c if vert else 0.0)
        return touched
    [_set_xy(item, None, None, delta_x, delta_y) for item in (node, *caps)]
    return touched
def _edit_css_rule(root, selector, updates, frozen_ids=None):
    if not (parts := [part.strip() for part in str(selector or "").split(",") if part.strip()]):
        return ("noop", [])
    mapping = id_map(root)
    frozen = {desc for keep in _split_ids(frozen_ids) if (elem := mapping.get(keep)) is not None for desc in elem.iter()}
    matched = [elem for elem in root.iter() if local_tag(elem) and any(node_hit(part, elem) for part in parts)]
    if any(elem in frozen for elem in matched):
        [_set_attr(elem, "style", _merge_style(elem.get("style"), updates)) for elem in matched if elem not in frozen]
        return ("inline_fallback", _uniq(_elem_id(elem) for elem in matched if elem not in frozen))
    if (style_el := next((elem for elem in root.iter() if local_tag(elem) == "style"), None)) is None:
        style_el = _new_child(root, "style", {"type": "text/css"})
        root.remove(style_el)
        root.insert(0, style_el)
    found, want = [False], set(parts)
    def _replace_rule(match):
        if {item.strip() for item in match.group(1).split(",") if item.strip()} & want:
            found[0] = True
            return f"{match.group(1)}{{ {_merge_style(match.group(2), updates)}; }}"
        return match.group(0)
    updated = CSS_RE.sub(_replace_rule, "".join(style_el.itertext()))
    style_el.text = updated if found[0] else (updated.rstrip() + f"\n{', '.join(parts)} {{ {_merge_style('', updates)}; }}\n").lstrip("\n")
    return ("css_updated", _uniq(_elem_id(elem) for elem in matched))
def _resolve_coord(spec, step, axis, value):
    axis_cfg, num_val = ((spec.get("axes") or spec.get("axis") or {}).get(axis) or {}), float(value)
    domain, span = _pick(step, f"{axis}_domain", "domain", default=axis_cfg.get("domain")), _pick(step, f"{axis}_range", "range", default=axis_cfg.get("range"))
    if isinstance(domain, (list, tuple)) and len(domain) == 2 and isinstance(span, (list, tuple)) and len(span) == 2:
        lo_d, hi_d = float(domain[0]), float(domain[1])
        use_log = bool(step.get(f"{axis}_log") or step.get("log") or axis_cfg.get("log"))
        frac = ((math.log10(num_val) - math.log10(lo_d)) / (math.log10(hi_d) - math.log10(lo_d))) if (use_log and lo_d > 0 and hi_d > 0 and num_val > 0) else ((num_val - lo_d) / (hi_d - lo_d) if hi_d != lo_d else 0.0)
        return float(span[0]) + frac * (float(span[1]) - float(span[0]))
    base, unit = _pick(step, f"{axis}_baseline", "baseline", default=axis_cfg.get("baseline")), _pick(step, f"{axis}_px_per_unit", "px_per_unit", default=axis_cfg.get("px_per_unit"))
    return (float(base) + (-1.0 if axis == "y" else 1.0) * num_val * float(unit)) if (base is not None and unit is not None) else None
def _sync_label(root, step, anc_x, anc_y, vert, lookup, rules):
    if (node := _find_target(root, _pick(step, "label_target", "label_id"), lookup)) is None:
        return None
    text = step.get("label_text")
    if text is None and ((value := _pick(step, "new_value", "value")) is not None or step.get("label_fmt")):
        base_val = value if value is not None else _pick(step, "y_value", "y", "new_y", "x_value", "x", "new_x")
        if base_val is not None:
            num_val = float(base_val) if isinstance(base_val, (int, float)) else base_val
            text = step["label_fmt"].format(num_val, value=num_val, x=_pick(step, "x_value", "x", "new_x", default=num_val), y=_pick(step, "y_value", "y", "new_y", default=num_val)) if step.get("label_fmt") else (_fmt_num(num_val) if isinstance(num_val, float) else str(num_val))
    if text is not None:
        _apply_text(node, str(text))
    if (offset := step.get("label_offset", "auto" if (anc_y is not None and _clean(step.get("op")).lower() == "update_bar") else None)) not in (None, False):
        margin = 6.0 if str(offset).lower() == "auto" else float(offset)
        _set_xy(node, (anc_x + margin) if (not vert and anc_x is not None) else None, (anc_y - margin) if (vert and anc_y is not None) else None)
    if step.get("label_fill"):
        _set_paint(node, "fill", step["label_fill"], rules)
    return _elem_id(node)
def _apply_op(root, step, spec, lookup, frozen_ids, rules):
    """Apply op."""
    sget, name, touched = step.get, _clean(step.get("op")).lower(), []
    record = {"op": name, "target": sget("target"), "touched_ids": touched}
    def _paint(elem, props):
        for prop in props.split():
            if sget(prop) is not None:
                _set_paint(elem, prop, step[prop], rules)
    def _step_xy(item):
        pos_x, pos_y = _pick(item, "new_x", "x", "cx"), _pick(item, "new_y", "y", "cy")
        if pos_x is None and item.get("x_value") is not None:
            pos_x = _resolve_coord(spec, item, "x", item["x_value"])
        if pos_y is None and (val_y := _pick(item, "y_value", "new_value", "value")) is not None:
            pos_y = _resolve_coord(spec, item, "y", val_y)
        return (None if pos_x is None else float(pos_x), None if pos_y is None else float(pos_y))
    if name == "add_rich_text":
        parent, new_id = (_find_target(root, step["parent"], lookup) if sget("parent") else None), _clean(_pick(step, "id", "target")).lstrip("#")
        if new_id in lookup and (old_p := _parents(root).get(lookup[new_id])) is not None:
            old_p.remove(lookup[new_id])
        attrs = {XML_SPACE: "preserve", **({"id": new_id} if new_id else {}), **{("class" if fld == "class_name" else fld.replace("_", "-")): (_fmt_num(val) if fld in ("x", "y") and isinstance(val, (int, float)) else str(val)) for fld, val in step.items() if fld not in {"op", "parent", "target", "id", "text", "value", "runs"} and val is not None}}
        elem = _new_child(root if parent is None else parent, "text", attrs)
        _apply_text(elem, _pick(step, "text", "value"), runs=sget("runs") or sget("spans"))
        if new_id:
            lookup[new_id] = elem
            touched.append(new_id)
        return record
    if name == "set_style":
        styles = {**dict(_pick(step, "props", "styles", "style", default={})), **{prop: step[prop] for prop in "fill stroke stroke_width opacity font_size font_weight font_style display".split() if prop in step}, **({str(step["prop"]): sget("value")} if sget("prop") is not None else {})}
        if _pick(step, "css_selector", "selector", "class_name") is not None:
            query = str(_pick(step, "css_selector", "selector") or "") or f".{_clean(sget('class_name')).lstrip('.')}"
            mode, hits = _edit_css_rule(root, query, styles, frozen_ids)
            return {**record, "selector": query, "mode": mode, "touched_ids": hits}
        refs = step["targets"] if isinstance(sget("targets"), list) else [sget("target")]
        nodes = [_find_target(root, ref_s, lookup) for ref_s in refs]
        if not nodes or nodes[0] is None:
            raise KeyError(f"Target not found: {refs[0]!r}")
        for elem in (item for item in nodes if item is not None):
            [_set_paint(elem, prop, item_val, rules) for prop, item_val in styles.items()]
            touched.append(_elem_id(elem))
        return {**record, "touched_ids": _uniq(touched)}
    if (node := _find_target(root, sget("target"), lookup)) is None:
        raise KeyError(f"Target not found for {name}: {sget('target')!r}")
    touched.append(_elem_id(node))
    delta_x, delta_y, tag_name = float(sget("dx") or 0.0), float(sget("dy") or 0.0), local_tag(node)
    value = _pick(step, "new_value", "value", "y_value")
    if name == "delete_node":
        frozen = {desc for keep in _split_ids(frozen_ids) if (elem := lookup.get(keep)) is not None for desc in elem.iter()}
        if node in frozen or any(desc in frozen for desc in node.iter()):
            raise ValueError(f"Frozen node: {_elem_id(node) or sget('target')}")
        if (parent := _parents(root).get(node)) is not None:
            parent.remove(node)
    elif name == "update_bar":
        vert, bbox = (_clean(sget("orientation")).lower() != "horizontal"), (_shape_bbox(node) or (0.0, 0.0, 0.0, 0.0))
        axis, old_tip = ("y" if vert else "x"), (bbox[1] if vert else bbox[2])
        base = float(_pick(step, "baseline", f"{axis}_baseline", default=(bbox[3] if vert else bbox[0])))
        tip_pos = _resolve_coord(spec, step, axis, value) if value is not None else None
        tip_pos = float(_pick(step, f"new_{axis}", axis, default=old_tip)) if tip_pos is None else tip_pos
        if tag_name == "rect":
            _set_num(node, axis, min(tip_pos, base))
            _set_num(node, "height" if vert else "width", abs(tip_pos - base))
        elif tag_name in ("polygon", "polyline") and len(nums := _nums(node.get("points"))) >= 4:
            peak = max(nums[1::2] if vert else nums[0::2], key=lambda item: abs(item - base))
            node.set("points", _fmt_pts([tip_pos if (slot % 2 == (1 if vert else 0) and abs(coord - peak) <= 1e-3) else coord for slot, coord in enumerate(nums)]))
        elif tag_name == "path" and (cmds := _parse_path_cmds(node.get("d") or "")):
            trace = _trace_path(cmds)
            peak = max((point[3] if vert else point[2] for point in trace), key=lambda item: abs(item - base))
            for slot, (_, _, cur_x, cur_y) in enumerate(trace):
                if abs((cur_y if vert else cur_x) - peak) <= 1e-3:
                    cmds = _update_path_anchor(cmds, slot, cur_x if vert else tip_pos, tip_pos if vert else cur_y)
            node.set("d", _fmt_path_cmds(cmds))
        err_top = min(tip_pos, base) if vert else max(tip_pos, base)
        if err_ref := sget("err_target"):
            err_lo, err_hi, err_sd = sget("err_low"), sget("err_high"), sget("err_sd")
            if (err_lo is None or err_hi is None) and value is not None and err_sd is not None:
                err_lo, err_hi = _resolve_coord(spec, step, axis, float(value) - float(err_sd)), _resolve_coord(spec, step, axis, float(value) + float(err_sd))
            touched.extend(_shift_err(root, _find_target(root, err_ref, lookup), 0.0 if vert else tip_pos - old_tip, tip_pos - old_tip if vert else 0.0, err_lo, err_hi, vert, sget("err_cap_ids"), lookup))
            if err_lo is not None and err_hi is not None:
                err_top = min(float(err_lo), float(err_hi)) if vert else max(float(err_lo), float(err_hi))
        mid_pos = 0.5 * ((bbox[0] + bbox[2]) if vert else (bbox[1] + bbox[3]))
        if lbl_id := _sync_label(root, step, mid_pos if vert else err_top, err_top if vert else mid_pos, vert, lookup, rules):
            touched.append(lbl_id)
    elif name == "update_point":
        pos_x, pos_y = _step_xy(step)
        shift_x, shift_y = _set_xy(node, pos_x, pos_y, delta_x, delta_y)
        [_set_num(node, attr, float(step[attr])) for attr in "r rx ry".split() if sget(attr) is not None]
        touched.extend(_shift_err(root, _find_target(root, err_ref, lookup), shift_x, shift_y, cap_ids=sget("err_cap_ids"), lookup=lookup)) if (err_ref := sget("err_target")) else None
        center = (0.5 * (bbox[0] + bbox[2]), 0.5 * (bbox[1] + bbox[3])) if (bbox := _shape_bbox(node)) else (pos_x, pos_y)
        touched.append(lbl_id) if (lbl_id := _sync_label(root, step, center[0], center[1], True, lookup, rules)) else None
    elif name == "update_polyline_vertex":
        updates, is_path = (step["updates"] if isinstance(sget("updates"), list) else [step]), (tag_name == "path")
        cmds, nums = (_parse_path_cmds(node.get("d") or "") if is_path else None), ([] if is_path else _nums(node.get("points")))
        pairs = None if is_path else [(nums[slot], nums[slot + 1]) for slot in range(0, len(nums) - 1, 2)]
        for item in updates:
            points = [(vert[2], vert[3]) for vert in _trace_path(cmds)] if is_path else pairs
            slot = (raw_i := int(0 if item.get("index") is None else item["index"])) + (len(points) if raw_i < 0 else 0)
            cand_x, cand_y = _step_xy(item)
            pos_x, pos_y = (points[slot][0] if cand_x is None else cand_x), (points[slot][1] if cand_y is None else cand_y)
            cmds = _update_path_anchor(cmds, slot, pos_x, pos_y) if is_path else (pairs.__setitem__(slot, (pos_x, pos_y)) or cmds)
            if (mark_ref := item.get("marker_target")) and (mark := _find_target(root, mark_ref, lookup)) is not None:
                _set_xy(mark, pos_x, pos_y)
                touched.append(_elem_id(mark))
        node.set("d", _fmt_path_cmds(cmds)) if is_path else (node.set("points", _fmt_pts([coord for pair in pairs for coord in pair])) if tag_name in ("polyline", "polygon") else None)
    elif name in ("update_heatmap_cell", "update_legend_swatch"):
        _set_paint(node, "fill", fill_val, rules) if (fill_val := _pick(step, "fill", "color")) is not None else None
        if label_id := _sync_label(root, step, None, None, True, lookup, rules):
            touched.append(label_id)
            _set_paint(label_el, "fill", ink_hex, rules) if (name == "update_heatmap_cell" and not sget("label_fill") and fill_val and sget("auto_contrast", True) and (ink_hex := _contrast_ink(fill_val)) and (label_el := lookup.get(label_id)) is not None) else None
    elif name == "set_text":
        text_val, runs_v = _pick(step, "text", "value"), sget("runs") or sget("spans")
        _apply_text(node, None if text_val is None else str(text_val), sget("span_index"), runs_v) if (text_val is not None or runs_v) else None
        _set_xy(node, _pick(step, "new_x", "x"), _pick(step, "new_y", "y"), delta_x, delta_y) if any(sget(fld) is not None for fld in "x y new_x new_y dx dy".split()) else None
    elif name == "set_attr":
        [_set_attr(node, str(attr), val) for attr, val in {**dict(sget("attrs") or {}), **({str(step["attr"]): sget("value")} if sget("attr") is not None else {})}.items()]
    elif name == "translate_group":
        _edit_translate(node, _pick(step, "new_x", "x"), _pick(step, "new_y", "y"), delta_x, delta_y)
    else:
        raise ValueError(f"Unsupported op: {name!r}")
    _paint(node, "fill stroke opacity stroke_width stroke_dasharray font_size font_weight font_style text_anchor") if name in ("update_bar", "update_point", "update_heatmap_cell", "update_legend_swatch", "set_text") else None
    if name in ("update_bar", "update_point", "update_heatmap_cell"):
        val_txt = (_fmt_num(float(value)) if isinstance(value, (int, float)) else str(value)) if value is not None else None
        node.set("data-value", val_txt) if (val_txt is not None and (name == "update_heatmap_cell" or "data-value" in node.attrib or sget("set_data_value"))) else None
        if (par_g := _parents(root).get(node)) is not None and (par_id := _elem_id(par_g)) not in frozen_ids:
            [par_g.set(attr_k, attr_v) or touched.append(par_id) for attr_k, attr_v in (("data-value", val_txt), ("data-sd", _fmt_num(float(sget("err_sd"))) if sget("err_sd") is not None else None)) if attr_v is not None and attr_k in par_g.attrib]
    return {**record, "touched_ids": _uniq(touched)}
def _normalize_pdf_bytes(pdf_bytes):
    """Norm PDF."""
    norm = PDF_DATE_RE.sub(lambda match: match.group(1) + b"(" + (b"D:20000101000000Z" + b" " * len(match.group(2)))[:len(match.group(2))] + b")", pdf_bytes)
    digest = hashlib.sha256(PDF_ID_RE.sub(b"", norm)).hexdigest().upper().encode() * 2
    return PDF_ID_RE.sub(lambda match: match.group(1) + b"<" + digest[:len(match.group(2))] + b"> <" + digest[:len(match.group(3))] + b">" + match.group(4), norm)
def render_svg_outputs(svg_path, pdf_path=None, png_path=None, dpi=300, *, work_dir=None, fontconfig_file=None):
    """Export SVG to PDF/PNG."""
    svg_str, dpi_str = str(Path(svg_path)), str(dpi)
    fconf = fontconfig_file or (str((Path(work_dir) / "fonts.conf").resolve()) if work_dir and (Path(work_dir) / "fonts.conf").is_file() else None)
    env_map = {**os.environ, "SOURCE_DATE_EPOCH": "946684800", **({"FONTCONFIG_FILE": str(fconf)} if fconf else {})}
    rsvg, ink, pdftoppm = (shutil.which(tool) for tool in ("rsvg-convert", "inkscape", "pdftoppm"))
    pdf_dest, png_dest, pdf_engine, png_engine, errors = (Path(pdf_path) if pdf_path else None), (Path(png_path) if png_path else None), None, None, []
    def _run_cli(cands, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        for engine, argv in cands:
            if argv[0]:
                rc, out, err = ingest.run_cmd(argv, timeout=90, env_map=env_map)
                if rc == 0 and dest.is_file() and dest.stat().st_size > 0:
                    return engine
                errors.append(f"{engine}:{(err or out).strip()[:20]}")
        return None
    def _css_px(raw_len, fb_v, scales={"mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0, "pt": 96 / 72.0, "px": 1.0, "": 1.0}):
        hit = re.match(r"^\s*([0-9.]+)\s*(mm|cm|in|pt|px)?\s*$", str(raw_len or ""))
        return max(1, int(math.ceil(float(hit[1]) * scales[hit[2] or ""] if hit else fb_v)))
    def _cmds(ext, dest, ropt, iopt):
        return [("rsvg-convert", [rsvg, "-f", ext, *ropt, "-o", str(dest), svg_str]), ("inkscape", [ink, svg_str, f"--export-type={ext}", *iopt, f"--export-filename={dest}"])]
    if pdf_dest and (pdf_engine := _run_cli(_cmds("pdf", pdf_dest, (), ()), pdf_dest)):
        _write_atomic(pdf_dest, _normalize_pdf_bytes(pdf_dest.read_bytes()))
    has_pdf = bool(pdf_dest and pdf_dest.is_file())
    if png_dest:
        cands = _cmds("png", png_dest, ("-d", dpi_str, "-p", dpi_str, "-b", "white"), (f"--export-dpi={dpi}", "--export-background=#FFFFFF")) + ([("pdftoppm", [pdftoppm, "-png", "-r", dpi_str, "-singlefile", str(pdf_dest), str(png_dest.with_suffix(""))])] if has_pdf else [])
        if not (png_engine := _run_cli(cands, png_dest)) and has_pdf:
            try:
                import fitz
                with fitz.open(str(pdf_dest)) as pdf_doc:
                    pdf_doc[0].get_pixmap(dpi=dpi, alpha=False).save(str(png_dest))
                png_engine = "fitz"
            except Exception as err:
                errors.append(f"fitz:{err}")
    need_pdf, need_png = bool(pdf_dest and not pdf_engine), bool(png_dest and not png_engine)
    if need_pdf or need_png:
        try:
            from playwright.sync_api import sync_playwright
            svg_root = parse_svg(svg_path)[0]
            vbox = _nums(svg_root.get("viewBox"))
            wide, tall = (_css_px(svg_root.get(dim), vbox[idx] if len(vbox) >= 4 and vbox[idx] > 0 else fb_d) for dim, idx, fb_d in (("width", 2, 640.0), ("height", 3, 400.0)))
            svg_markup = re.sub(r"^\s*<\?xml[^?]*\?>", "", Path(svg_path).read_text("utf-8-sig", errors="replace"), count=1)
            with sync_playwright() as context:
                browser = context.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
                page = browser.new_page(viewport={"width": wide, "height": tall}, device_scale_factor=max(1.0, min(4.0, dpi / 96.0)))
                page.set_content(f"<!doctype html><body style='margin:0;background:#fff'><style>svg{{display:block;width:{wide}px;height:{tall}px}}</style>{svg_markup}", wait_until="load", timeout=30000)
                if need_pdf:
                    _write_atomic(pdf_dest, _normalize_pdf_bytes(page.pdf(width=f"{wide}px", height=f"{tall}px", print_background=True)))
                    pdf_engine = "chromium"
                if need_png:
                    _write_atomic(png_dest, page.screenshot(type="png"))
                    png_engine = "chromium"
                browser.close()
        except Exception as err:
            errors.append(f"chromium:{err}")
    if png_dest and png_engine and png_dest.is_file():
        try:
            from PIL import Image
            with Image.open(png_dest) as image:
                if image.mode != "RGB" or png_engine == "chromium":
                    rgba, stream = image.convert("RGBA"), io.BytesIO()
                    Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("RGB").save(stream, format="PNG", dpi=(dpi, dpi))
                    _write_atomic(png_dest, stream.getvalue())
        except ImportError:
            pass
    return {"ok": (not pdf_dest or bool(pdf_engine)) and (not png_dest or bool(png_engine)), "dpi": dpi, "errors": errors, "pdf_backend": pdf_engine, "png_backend": png_engine, "pdf_path": str(pdf_dest) if pdf_engine else None, "png_path": str(png_dest) if png_engine else None}
def _diff_dom(orig, root):
    prev_map, curr_map, parents = id_map(orig), id_map(root), _parents(root)
    patches = [["d", ident] for ident in sorted(prev_map) if ident not in curr_map]
    for ident, curr in sorted(curr_map.items()):
        if ident not in prev_map:
            patches.append(["i", _elem_id(parents[curr]) if curr in parents else "", _to_xml(curr)])
        elif local_tag(curr) in ("text", "style") and xml_semantic(prev_map[ident]) != xml_semantic(curr):
            patches.append(["r", ident, _to_xml(curr)])
        else:
            prev = prev_map[ident]
            patches.extend(["a", ident, attr, curr.get(attr)] for attr in sorted(set(prev.attrib) | set(curr.attrib)) if prev.get(attr) != curr.get(attr))
    old_css, new_css = (next((el for el in tree.iter() if local_tag(el) == "style" and not _elem_id(el)), None) for tree in (orig, root))
    patches.append(["r", "", _to_xml(new_css)]) if (new_css is not None and (old_css is None or xml_semantic(old_css) != xml_semantic(new_css))) else None
    return patches
EMIT_SCRIPT_TPL = '''"""Standalone SVG edit script."""
import argparse, io, json, os, re, shutil, subprocess, sys
from pathlib import Path
sys.dont_write_bytecode = True
try:
    from lxml import etree as XML
    PARSE = XML.XMLParser(remove_blank_text=False, remove_comments=False)
except ImportError:
    import xml.etree.ElementTree as XML
    PARSE = None
SRC_SVG, OUT_SVG = __SRC__, __OUT__
PATCHES = json.loads(
__PATCHES__
)
def main() -> int:
    """Apply DOM patches to live SVG and export."""
    parser = argparse.ArgumentParser()
    [parser.add_argument(flag, default=os.environ.get(env_k, ".")) for flag, env_k in (("--input-dir", "INPUT_DIR"), ("--output-dir", "OUTPUT_DIR"), ("--work-dir", "WORK_DIR"))]
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--no-export", action="store_true")
    options = parser.parse_args()
    svg_text = (Path(options.input_dir) / SRC_SVG).read_text("utf-8-sig").replace("\\r\\n", "\\n")
    xml_decl = f"{decl_hit.group(1).strip()}\\n" if (decl_hit := re.match(r"^\\s*(<\\?xml\\b[^?]*\\?>)", svg_text)) else ""
    xml_tree = XML.parse(io.BytesIO(svg_text.encode()), PARSE) if PARSE else None
    svg_root = xml_tree.getroot() if PARSE else XML.fromstring(svg_text.encode())
    parents = {child: parent for parent in svg_root.iter() for child in parent}
    node_map = {elem.get("id"): elem for elem in svg_root.iter() if isinstance(elem.tag, str) and elem.get("id")}
    for op_code, elem_id, *op_args in PATCHES:
        target = node_map.get(elem_id) if elem_id else next((elem for elem in svg_root.iter() if str(elem.tag).endswith("style")), None)
        owner = parents.get(target) if target is not None else None
        if op_code in ("i", "r"):
            fresh_node = XML.fromstring(op_args[0].encode())
            if op_code == "i" and (holder := node_map.get(elem_id) if elem_id else svg_root) is not None:
                holder.append(fresh_node)
            elif op_code == "r" and owner is not None and target in owner:
                fresh_node.tail, owner[list(owner).index(target)] = target.tail, fresh_node
            elif op_code == "r" and not elem_id:
                svg_root.insert(0, fresh_node)
        elif target is not None and op_code == "a":
            target.attrib.pop(op_args[0], None) if op_args[1] is None else target.set(*op_args)
        elif op_code == "d" and owner is not None and target in owner:
            owner.remove(target)
    xml_body = XML.tostring(xml_tree, encoding="unicode", xml_declaration=False) if PARSE else XML.tostring(svg_root, encoding="unicode")
    target_svg = Path(options.output_dir) / OUT_SVG
    target_svg.parent.mkdir(parents=True, exist_ok=True)
    target_svg.write_bytes((xml_decl + xml_body.strip("\\n") + "\\n").encode())
    pdf_out, png_out = target_svg.with_suffix(".pdf"), target_svg.with_suffix(".png")
    [stale_path.unlink(missing_ok=True) for stale_path in (pdf_out, png_out)]
    if options.no_export:
        return 0
    env_map, dpi_str = {**os.environ, "SOURCE_DATE_EPOCH": "946684800"}, str(options.dpi)
    if rsvg_bin := shutil.which("rsvg-convert"):
        [subprocess.run([rsvg_bin, "-f", ext, *opts, "-o", str(target_svg.with_suffix(f".{ext}")), str(target_svg)], env=env_map, check=False) for ext, opts in (("pdf", []), ("png", ["-d", dpi_str, "-p", dpi_str, "-b", "white"]))]
    elif ink_bin := shutil.which("inkscape"):
        [subprocess.run([ink_bin, str(target_svg), f"--export-type={ext}", f"--export-dpi={dpi_str}", f"--export-filename={target_svg.with_suffix(f'.{ext}')}"], env=env_map, check=False) for ext in ("pdf", "png")]
    if not (pdf_out.is_file() and png_out.is_file()):
        try:
            from playwright.sync_api import sync_playwright
            scales, dims = {"mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0, "pt": 96 / 72.0, "px": 1.0, "": 1.0}, [float(item) for item in re.findall(r"\\d+\\.?\\d*", svg_root.get("viewBox") or "")]
            def _to_px(raw_len, fb_v):
                hit = re.match(r"^\\s*([0-9.]+)\\s*(mm|cm|in|pt|px)?\\s*$", str(raw_len or ""))
                return max(1, int((float(hit[1]) * scales[hit[2] or ""] if hit else fb_v) + 0.99))
            view_w, view_h = _to_px(svg_root.get("width"), dims[2] if len(dims) >= 4 else 640.0), _to_px(svg_root.get("height"), dims[3] if len(dims) >= 4 else 400.0)
            with sync_playwright() as context:
                browser = context.chromium.launch(headless=True, args=["--no-sandbox"])
                page = browser.new_page(viewport={"width": view_w, "height": view_h}, device_scale_factor=max(1.0, min(4.0, options.dpi / 96.0)))
                page.set_content(f"<body style='margin:0;background:#fff'><style>svg{{display:block;width:{view_w}px;height:{view_h}px}}</style>{xml_body}", wait_until="load", timeout=30000)
                pdf_out.write_bytes(page.pdf(width=f"{view_w}px", height=f"{view_h}px", print_background=True)) if not pdf_out.is_file() else None
                png_out.write_bytes(page.screenshot(type="png")) if not png_out.is_file() else None
                browser.close()
        except Exception:
            pass
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
'''
def inspect_svg(svg_path):
    """Inspect SVG metadata."""
    path = Path(svg_path)
    text, (root, _) = path.read_bytes().decode("utf-8-sig", errors="replace"), parse_svg(path)
    elems = [elem for elem in root.iter() if local_tag(elem)]
    stags = frozenset("rect circle line polyline polygon path".split())
    return {"svg_path": str(path), "viewBox": _clean(root.get("viewBox")), "element_count": len(elems), "id_count": len(id_map(root)), "processing_instructions": re.findall(r"<\?(?!xml\b)[^?]+\?>", text), "comments": [item.strip() for item in re.findall(r"<!--(.*?)-->", text, re.S)], "css_rules": dict(css_rules(root)), "texts": [{"id": _elem_id(elem), "text": "".join(elem.itertext()).strip()[:80]} for elem in elems if local_tag(elem) == "text"][:40], "shapes": [{"id": ident, "tag": local_tag(elem)} for elem in elems if local_tag(elem) in stags and (ident := _elem_id(elem))][:50]}
def apply_edit_spec(spec, *, input_dir, work_dir, output_dir, meta_path=None, no_export=False):
    """Apply Path-B edit spec."""
    in_dir, wk_dir, out_dir = Path(input_dir), Path(work_dir), Path(output_dir)
    [folder.mkdir(parents=True, exist_ok=True) for folder in (wk_dir, out_dir)]
    sget = spec.get
    src_arg = _pick(spec, "source_svg", "input_svg")
    src_svg = (Path(src_arg) if Path(src_arg).is_absolute() else in_dir / src_arg) if src_arg else next(iter(sorted(in_dir.rglob("*.svg"))), None)
    if src_svg is None or not src_svg.is_file():
        raise FileNotFoundError(f"Source SVG not found: {in_dir}")
    out_svg = out_dir / (_pick(spec, "out_svg", "output_svg") or f"{sget('output_stem') or src_svg.stem}.svg")
    raw_bytes = src_svg.read_bytes()
    orig_root, (root, meta), frozen = parse_svg(raw_bytes)[0], parse_svg(raw_bytes), _split_ids(sget("preserve_ids"))
    allowed = _split_ids(spec["allowed_edit_ids"]) if sget("allowed_edit_ids") is not None else None
    snap_keys = frozenset("x y width height cx cy r x1 y1 x2 y2 d points fill stroke style transform class data-value data-sd".split())
    def _elem_snap(elem):
        return {"tag": local_tag(elem), "text": "".join(elem.itertext()).strip(), "attrs": {key: val for key, val in elem.attrib.items() if key in snap_keys}}
    before_snaps = {eid: _elem_snap(elem) for eid, elem in id_map(orig_root).items()}
    records = [_apply_op(root, step, spec, id_map(root), frozen, css_rules(root)) for step in (sget("ops") or ())]
    after_snaps = {eid: _elem_snap(elem) for eid, elem in id_map(root).items()}
    touched, decl = _uniq(ident for item in records for ident in (item.get("touched_ids") or ())), _clean(meta.get("xml_decl"))
    prefix = (f"{decl}\n" if decl else "") if HAS_LXML else str(meta.get("prolog") or "")
    _write_atomic(out_svg, (prefix + _to_xml(root, meta.get("tree")).lstrip("\n")).replace("\r\n", "\n").rstrip("\n") + "\n")
    out_pdf, out_png = (out_dir / spec["out_pdf"] if sget("out_pdf") else out_svg.with_suffix(".pdf")), (out_dir / spec["out_png"] if sget("out_png") else out_svg.with_suffix(".png"))
    [stale.unlink(missing_ok=True) for stale in {out_pdf, out_png, out_svg.with_suffix(".pdf"), out_svg.with_suffix(".png")}]
    pres = verify_preservation(src_svg, out_svg, preserve_ids=frozen or None, allowed_edit_ids=allowed, edited_ids=touched if allowed is not None else None)
    export = {"ok": True, "pdf_path": None, "png_path": None, "errors": []} if no_export else render_svg_outputs(out_svg, None if sget("export_pdf") is False else out_pdf, None if sget("export_png") is False else out_png, int(sget("dpi") or 300), work_dir=wk_dir, fontconfig_file=sget("fontconfig_file"))
    diff_file, rec_file, scr_file = out_dir / str(_pick(spec, "edit_diff", "out_diff", default="edit_diff.json")), out_dir / str(sget("out_record") or "edit_record.md"), out_dir / str(sget("emit_script") or "edit_figure.py").removeprefix("out:")
    out_map = (("edit_diff_path", diff_file), ("edit_record_path", rec_file), ("script_path", scr_file))
    src_rel, out_rel, patches, flags = rel_path(src_svg, in_dir), rel_path(out_svg, out_dir), _diff_dom(orig_root, root), {key: pres[key] for key in ("preserved_ok", "preserved_fraction")}
    before_after = [{"op": item.get("op"), "target": item.get("target") or item.get("selector"), "touched_ids": (tids := item.get("touched_ids") or []), "before": {eid: before_snaps.get(eid) for eid in tids if eid}, "after": {eid: after_snaps.get(eid) for eid in tids if eid}} for item in records]
    _save_json(diff_file, {"source_svg": src_rel, "output_svg": out_rel, "preserve_ids": frozen, "allowed_edit_ids": allowed or [], "ops_applied": len(records), "before_after": before_after, "op_records": records, **flags, **{fld: pres[fld] for fld in ("preserved_regions", "changed_ids", "unauthorized_ids", "violations")}})
    _write_atomic(rec_file, "\n".join(["# SVG Edit Record", f"- `{src_rel}` -> `{out_rel}` | preserved={pres['preserved_ok']} ({pres['preserved_fraction']})", f"- changed({len(pres['changed_ids'])}): `{', '.join(pres['changed_ids'][:30]) or 'none'}`", *(f"- `{item['op']}` `{item.get('target') or item.get('selector')}` -> `{', '.join(map(str, filter(None, item.get('touched_ids') or ()))) or 'none'}`" for item in records)]) + "\n")
    _write_atomic(scr_file, EMIT_SCRIPT_TPL.replace("__SRC__", json.dumps(src_rel)).replace("__OUT__", json.dumps(out_rel)).replace("__PATCHES__", ingest.pack_json_lines(patches, width=170) or '    "[]"'))
    if meta_path is not None:
        meta_file = Path(meta_path)
        _save_json(meta_file, {**(ingest.read_json(meta_file, {}) or {}), "svg_path": out_rel, **{key: rel_path(path, out_dir) for key, path in out_map}, **flags})
    return {"ok": bool(pres["preserved_ok"] and export["ok"]), **flags, "preservation": pres, "export": export, "pdf_path": export.get("pdf_path"), "png_path": export.get("png_path"), "ops_applied": len(records), "changed_ids": pres["changed_ids"], "svg_path": str(out_svg), **{key: str(path) for key, path in out_map}}
def main(argv=None):
    """CLI entrypoint."""
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="command", required=True)
    for name, reqs, opts, multi, flags in (("apply-edit", "--spec --input-dir --work-dir --output-dir", "--meta", "--require-text --forbid-text --require-italic", "--no-export --verify"), ("inspect", "--svg", "--out", "", ""), ("snapshot", "--svg --out", "--ids", "", ""), ("verify", "--before --after", "--preserve-ids --allowed-edit-ids --out", "", "")):
        sub_p = subs.add_parser(name)
        [sub_p.add_argument(flag, **kw_map) for grp, kw_map in ((reqs, {"required": True}), (opts, {"default": None}), (multi, {"action": "append", "default": []}), (flags, {"action": "store_true"})) for flag in grp.split()]
    args = parser.parse_args(argv)
    cmd = args.command
    if cmd != "apply-edit":
        result = inspect_svg(Path(args.svg)) if cmd == "inspect" else (snapshot_elements(Path(args.svg), _split_ids(args.ids) or None) if cmd == "snapshot" else verify_preservation(Path(args.before), Path(args.after), preserve_ids=_split_ids(args.preserve_ids) or None, allowed_edit_ids=_split_ids(args.allowed_edit_ids) if args.allowed_edit_ids is not None else None))
        _save_json(Path(args.out), result) if args.out else None
        print(json.dumps({"out": args.out, "elements": len(result["elements"])} if cmd == "snapshot" else result, ensure_ascii=False, indent=2))
        return 0 if (cmd != "verify" or result["preserved_ok"]) else 2
    result = apply_edit_spec(ingest.read_json(args.spec, {}) or {}, input_dir=Path(args.input_dir), work_dir=Path(args.work_dir), output_dir=Path(args.output_dir), meta_path=Path(args.meta) if args.meta else None, no_export=args.no_export)
    status = ingest.run_verify_cli(SCRIPT_DIR, args, result, ["--svg", result["svg_path"], "--edit-diff", result["edit_diff_path"], *(item for flag, value in (("--pdf", result.get("pdf_path")), ("--png", result.get("png_path"))) if value for item in (flag, str(value)))]) if (args.verify and result["preserved_ok"]) else (0 if result["preserved_ok"] else 2)
    print(json.dumps({**result, "elapsed": str(ingest.format_elapsed(Path(args.work_dir)))}, ensure_ascii=False, indent=2))
    return status
if __name__ == "__main__":
    raise SystemExit(main())
