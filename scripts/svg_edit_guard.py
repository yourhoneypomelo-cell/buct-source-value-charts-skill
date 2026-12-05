#!/usr/bin/env python3
"""Step 2B: DOM-level source-preserving SVG edit engine & guard (v2.2)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, hashlib, json, math, re
from pathlib import Path
from lxml import etree

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
from probe_env import _atomic_write_text, ensure_utf8_stdio, parse_style_dict, safe_print_json, sha256_file

ensure_utf8_stdio()

_IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_WS_COMMA = " \t\r\n,"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_NP = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_NUM_RE = re.compile(_NP)
_UNIT_RE = re.compile(rf"^\s*({_NP})\s*(px|pt|pc|mm|cm|in|em|rem|ex|%)?(?=[\s,;]|$)", re.I)
_UNIT_PX = {"pt": 4 / 3, "pc": 16.0, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0}
_TF_RE = re.compile(r"([A-Za-z_]\w*)\s*\(([^)]*)\)")
_PATH_RE = re.compile(rf"[MmLlHhVvZzCcSsQqTtAa]|{_NP}")
_URL_RE = re.compile(r"url\(\s*['\"]?#([^)'\"\s]+)['\"]?\s*\)", re.I)
_CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_TEXT_ATTRS = tuple("font-style font-weight font-family font-size fill stroke text-decoration baseline-shift letter-spacing opacity class".split())
_SVG_ATTRS = frozenset("fill stroke stroke-width stroke-dasharray opacity fill-opacity stroke-opacity font-family font-size font-style font-weight text-anchor visibility display".split())


def _is_el(node):
    return isinstance(getattr(node, "tag", None), str)


def _tag(el):
    return etree.QName(el).localname if _is_el(el) else ""


def _txt(el):
    return "".join(el.itertext())


def _sd(el):
    return parse_style_dict(el.get("style") or "")


def _tspans(el):
    return [c for c in el.iter() if c is not el and _tag(c) == "tspan"]


def _check_space(space):
    if space not in ("local", "root"):
        raise ValueError(f"Bad coord_space: {space!r}")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _parse_float_str(raw, default=None, *, convert_units=False):
    """Parse first numeric coordinate (strips SVG/CSS units & list tails)."""
    if raw is None or isinstance(raw, bool):
        return default
    if not (m := _UNIT_RE.match(str(raw).strip())) or not math.isfinite(val := float(m.group(1))):
        return default
    return val * _UNIT_PX.get((m.group(2) or "").lower(), 1.0) if convert_units else val


def _parse_float_attr(el, attr, default=0.0, *, convert_units=False):
    """Read numeric SVG attr safely (units & multi-value lists supported)."""
    return default if (v := _parse_float_str(el.get(attr), convert_units=convert_units)) is None else v


_f = _parse_float_attr


def _fmt(val, prec=3):
    r = round(float(val), prec)
    s = f"{(0.0 if abs(r) == 0 else r):.{prec}f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _shift_coords(raw, delta, prec=3):
    toks = [t for t in re.split(r"[\s,]+", raw.strip()) if t]
    return " ".join(f"{_fmt(float(m.group(1)) + delta, prec)}{m.group(2) or ''}" if (m := _UNIT_RE.match(t)) else t for t in toks) if toks else _fmt(delta, prec)


def _anc(el, root=None):
    out, cur = [], el
    while cur is not None:
        out.append(cur)
        if cur is root:
            break
        cur = cur.getparent()
    return out[::-1]


def _mul(a, b):
    return (a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1], a[0] * b[2] + a[2] * b[3], a[1] * b[2] + a[3] * b[3], a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5])


def _parse_tf(tf):
    if not tf or not tf.strip():
        return _IDENT
    cur, pos = _IDENT, 0
    for m in _TF_RE.finditer(tf):
        if tf[pos : m.start()].strip(_WS_COMMA):
            raise ValueError(f"Bad transform: {tf!r}")
        pos, fn, arg = m.end(), m.group(1), m.group(2)
        if _NUM_RE.sub("", arg).strip(_WS_COMMA):
            raise ValueError(f"Bad args: {fn}({arg})")
        v = [float(x) for x in _NUM_RE.findall(arg)]
        n = len(v)
        if fn == "matrix" and n == 6:
            st = tuple(v)
        elif fn == "translate" and n in (1, 2):
            st = (1, 0, 0, 1, v[0], v[1] if n == 2 else 0)
        elif fn == "scale" and n in (1, 2):
            st = (v[0], 0, 0, v[1] if n == 2 else v[0], 0, 0)
        elif fn == "rotate" and n in (1, 3):
            cs, sn = math.cos(r := math.radians(v[0])), math.sin(r)
            cx, cy = (v[1], v[2]) if n == 3 else (0, 0)
            st = (cs, sn, -sn, cs, cx - cs * cx + sn * cy, cy - sn * cx - cs * cy)
        elif fn in ("skewX", "skewY") and n == 1 and abs(math.cos(r := math.radians(v[0]))) > 1e-12:
            t = math.tan(r)
            st = (1, 0, t, 1, 0, 0) if fn == "skewX" else (1, t, 0, 1, 0, 0)
        else:
            raise ValueError(f"Bad transform: {fn}({arg})")
        cur = _mul(cur, st)
    if not pos or tf[pos:].strip(_WS_COMMA):
        raise ValueError(f"Bad transform: {tf!r}")
    return cur


def _lead_translate(tf):
    if not tf or not (st := tf.lstrip()):
        return None
    m = _TF_RE.match(st)
    if not m or m.group(1) != "translate" or _NUM_RE.sub("", m.group(2)).strip(_WS_COMMA):
        return None
    v = [float(x) for x in _NUM_RE.findall(m.group(2))]
    off = len(tf) - len(st)
    return (v[0], v[1] if len(v) == 2 else 0.0, off + m.start(), off + m.end()) if len(v) in (1, 2) else None


def compute_ctm(el, root=None, *, require_axis_aligned=True):
    """Compute cumulative affine transform (a, b, c, d, e, f) from root to el."""
    ctm = _IDENT
    for n in _anc(el, root):
        if _is_el(n) and (tf := n.get("transform")) and tf.strip():
            ctm = _mul(ctm, _parse_tf(tf))
    a, b, c, d, e, f = ctm
    if require_axis_aligned:
        if abs(b) > 1e-6 or abs(c) > 1e-6:
            raise ValueError(f"Non-axis-aligned CTM (b={b:.4g},c={c:.4g})")
        if abs(a * d - b * c) <= 1e-12:
            raise ValueError("Singular CTM")
    return tuple(0.0 if abs(x) < 1e-12 else float(x) for x in (a, b, c, d, e, f))


def local_to_root(x, y, ctm):
    """Map local (x, y) to root coordinates."""
    return (ctm[0] * x + ctm[2] * y + ctm[4], ctm[1] * x + ctm[3] * y + ctm[5])


def root_to_local(x, y, ctm):
    """Map root (x, y) to local coordinates via inverse CTM."""
    a, b, c, d, e, f = ctm
    if abs(det := a * d - b * c) <= 1e-12:
        raise ValueError("Singular CTM")
    return ((d * (x - e) - c * (y - f)) / det, (-b * (x - e) + a * (y - f)) / det)


def _ctm_fp(el, root=None):
    try:
        return ",".join(f"{(0.0 if abs(v) < 1e-9 else v):.6f}" for v in compute_ctm(el, root, require_axis_aligned=False))
    except ValueError:
        return "raw:" + "|".join(str(n.get("transform")).strip() for n in _anc(el, root) if _is_el(n) and n.get("transform"))


def _keep_ws(el):
    st = False
    for n in _anc(el):
        if _is_el(n) and (v := n.get(_XML_SPACE)) in ("preserve", "default"):
            st = v == "preserve"
    return st


def canonical_element_bytes(el, *, _stop_id=False, _top=True, _ws=None, _skip_ids=None):
    """Canonical XML bytes preserving whitespace inside xml:space='preserve'."""
    tg = el.tag
    if tg is etree.Comment:
        return f"<!--{el.text or ''}-->".encode()
    if tg is etree.ProcessingInstruction:
        return f"<?{getattr(el, 'target', '')} {el.text or ''}?>".encode()
    if not isinstance(tg, str):
        return b""
    name, eid = etree.QName(el).localname, el.get("id")
    if _skip_ids and not _top and eid in _skip_ids:
        return b""
    jd = lambda s: json.dumps(str(s), ensure_ascii=False)
    if _stop_id and not _top and eid:
        return f"<{name} id={jd(eid)}/>".encode()
    own = el.get(_XML_SPACE)
    ws = _keep_ws(el) if _ws is None else (own == "preserve" if own in ("preserve", "default") else _ws)
    ft = lambda s: f"T:{jd(s)}" if ws else s.strip()
    ps = [f"<{name}"] + [f" {k}={jd(v)}" for k, v in sorted(el.attrib.items())] + [">"]
    if el.text and (ws or el.text.strip()):
        ps.append(ft(el.text))
    for ch in el:
        if (cb := canonical_element_bytes(ch, _stop_id=_stop_id, _top=False, _ws=ws, _skip_ids=_skip_ids)):
            ps.append(cb.decode())
        if ch.tail and (ws or ch.tail.strip()):
            ps.append(ft(ch.tail))
    return ("".join(ps) + f"</{name}>").encode()


def canonical_element_hash(el, root=None):
    """Return CTM-locked SHA-256 hex digest for an SVG subtree."""
    return _sha(canonical_element_bytes(el) + f"|ctm={_ctm_fp(el, root)}".encode())


def load_svg(svg_path):
    """Parse SVG preserving whitespace, comments, and PIs."""
    t = etree.parse(str(svg_path), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False))
    return t, t.getroot()


def save_svg(tree, out_path):
    """Write SVG tree as UTF-8 XML without reformatting."""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tree.write(str(p), encoding="utf-8", xml_declaration=True, pretty_print=False)


def find_by_id(root, element_id):
    """Return first element matching @id, or None."""
    hits = root.xpath(".//*[@id=$eid]", eid=str(element_id))
    return hits[0] if hits else None


def _kv(spec, seps):
    ns = lambda v: None if v is None else str(v)
    if isinstance(spec, dict):
        return [(str(k), ns(v)) for k, v in spec.items()]
    if isinstance(spec, (tuple, list)) and len(spec) == 2:
        return [(str(spec[0]), ns(spec[1]))]
    if isinstance(spec, str):
        s = spec.strip()
        p = min((s.index(c) for c in seps if c in s), default=-1)
        return [(s[:p].strip(), s[p + 1 :].strip())] if p >= 0 else [(s, None)]
    raise ValueError(f"Bad selector: {spec!r}")


def find_target(root, *, id=None, xpath=None, css_class=None, text_regex=None, data_attr=None, tag=None, style_prop=None, index=0):
    """Locate an SVG element by ID, XPath, tag, class, data-*, style, or text."""
    if (id, xpath, css_class, text_regex, data_attr, tag, style_prop) == (None,) * 7:
        raise ValueError("Selector required")
    pool = root.xpath(xpath) if xpath is not None else (root.xpath(".//*[@id=$eid]", eid=str(id)) if id is not None else root.iter())
    hits = [n for n in pool if _is_el(n)]
    if xpath is not None and id is not None:
        hits = [n for n in hits if n.get("id") == str(id)]
    if tag is not None:
        want = str(tag).strip().lower()
        if not want:
            raise ValueError("Blank tag")
        hits = [n for n in hits if _tag(n).lower() == want]
    if css_class is not None:
        req = set(str(css_class).split())
        if not req:
            raise ValueError("Blank css_class")
        hits = [n for n in hits if req.issubset((n.get("class") or "").split())]
    if data_attr is not None:
        ps = [(k if k.startswith("data-") else f"data-{k}", v) for k, v in _kv(data_attr, "=")]
        hits = [n for n in hits if all((n.get(k) is not None if v is None else n.get(k) == v) for k, v in ps)]
    if style_prop is not None:
        ps = [(k.strip().lower(), None if v is None else v.strip().lower()) for k, v in _kv(style_prop, ":=")]
        if not ps or any(not k for k, _ in ps):
            raise ValueError(f"Bad style_prop: {style_prop!r}")
        hits = [n for n in hits if all((cv := _sd(n).get(k) or n.get(k)) is not None and (v is None or cv.strip().lower() == v) for k, v in ps)]
    if text_regex is not None:
        rx = re.compile(text_regex)
        hits = [n for n in hits if _tag(n) == "text" and rx.search(_txt(n))] or [n for n in hits if _tag(n) == "tspan" and rx.search(_txt(n))]
    return hits[index] if -len(hits) <= index < len(hits) else None


def _parse_subpaths(d):
    if not d or _PATH_RE.sub("", d).strip(_WS_COMMA):
        raise ValueError(f"Bad <path d>: {str(d)[:40]!r}")
    toks = _PATH_RE.findall(d)
    if not toks or toks[0] not in "Mm":
        raise ValueError("Path must start with M/m")
    subs, raw, cx, cy, sx, sy, cmd, closed, i, n = [], [], 0.0, 0.0, 0.0, 0.0, "", False, 0, len(toks)
    while i < n:
        if toks[i].isalpha():
            cmd, i = toks[i], i + 1
        elif not cmd:
            raise ValueError(f"Bad token {toks[i]!r}")
        if cmd in "CcSsQqTtAa":
            raise ValueError(f"Curved {cmd!r} unsupported")
        if cmd in "Zz":
            closed, cx, cy, cmd = True, sx, sy, ""
            continue
        if closed or (cmd in "Mm" and raw):
            if cmd not in "Mm":
                raise ValueError(f"Expected M/m after Z, got {cmd!r}")
            subs.append((raw, closed))
            raw, closed = [], False
        step = 1 if cmd in "HhVv" else 2
        if i + step > n or any(toks[j].isalpha() for j in range(i, i + step)):
            raise ValueError(f"Truncated {cmd!r}")
        vals, i = [float(x) for x in toks[i : i + step]], i + step
        if cmd in "Hh":
            cx = vals[0] if cmd == "H" else cx + vals[0]
        elif cmd in "Vv":
            cy = vals[0] if cmd == "V" else cy + vals[0]
        else:
            cx, cy = (vals[0], vals[1]) if cmd in "ML" else (cx + vals[0], cy + vals[1])
            if cmd in "Mm":
                sx, sy, cmd = cx, cy, ("L" if cmd == "M" else "l")
        raw.append((cx, cy))
    return subs + ([(raw, closed)] if raw else [])


def _dedup_pts(raw):
    pts = []
    for p in raw:
        if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-6:
            pts.append(p)
    return pts


def _parse_points(points_str):
    if not points_str or _NUM_RE.sub("", points_str).strip(_WS_COMMA):
        raise ValueError(f"Bad @points: {str(points_str)[:40]!r}")
    ns = [float(x) for x in _NUM_RE.findall(points_str)]
    if len(ns) < 2 or len(ns) % 2:
        raise ValueError(f"Bad @points count: {len(ns)}")
    return [(ns[i], ns[i + 1]) for i in range(0, len(ns), 2)]


def format_points(points, *, precision=3):
    """Format (x, y) tuples as an SVG @points string."""
    return " ".join(f"{_fmt(x, precision)},{_fmt(y, precision)}" for x, y in points)


def _rect_bbox(raw, kind):
    pts = _dedup_pts(raw)
    if len(pts) >= 2 and math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]) <= 1e-6:
        pts.pop()
    ortho = lambda a, b: ("H" if abs(b[1] - a[1]) <= 1e-4 else "V") if (abs(b[1] - a[1]) <= 1e-4 and abs(b[0] - a[0]) > 1e-6) or (abs(b[0] - a[0]) <= 1e-4 and abs(b[1] - a[1]) > 1e-6) else ""
    if len(pts) == 2 and len(raw) >= 4:
        if not ortho(pts[0], pts[1]):
            raise ValueError(f"Diagonal collapsed {kind}")
    elif len(pts) != 4:
        raise ValueError(f"Expected 4-pt rect {kind}, got {len(pts)}")
    elif (ori := "".join(ortho(pts[k], pts[(k + 1) % 4]) for k in range(4))) not in ("HVHV", "VHVH"):
        raise ValueError(f"Non-rectangular {kind} ({ori!r})")
    xs, ys = zip(*pts)
    return (min(xs), min(ys), max(xs), max(ys))


def parse_rect_path(d):
    """Parse rect <path d> (incl. 0-height/0-width) to (xmin, ymin, xmax, ymax)."""
    subs = _parse_subpaths(d)
    if len(subs) != 1:
        raise ValueError("Multi-subpath unsupported")
    return _rect_bbox(subs[0][0], "<path>")


def parse_rect_points(points_str):
    """Parse 4-vertex <polygon points> to (xmin, ymin, xmax, ymax)."""
    return _rect_bbox(_parse_points(points_str), "<polygon>")


def format_rect_path(xmin, ymin, xmax, ymax, *, precision=3):
    """Format bbox as closed 4-vertex <path d>."""
    x0, x1, y0, y1 = _fmt(xmin, precision), _fmt(xmax, precision), _fmt(ymin, precision), _fmt(ymax, precision)
    return f"M {x0} {y1} L {x1} {y1} L {x1} {y0} L {x0} {y0} Z"


def _set_a(el, eid, attr, val, chg):
    if (old := el.get(attr)) != val:
        chg.append({"id": eid, "field": f"@{attr}", "before": old, "after": val})
    el.set(attr, val)


_AT_STMT_RE = re.compile(r"\s*(@[A-Za-z-]+[^{;]*;)")
_STRICT_RULE_RE = re.compile(r"\s*([^{};]+?)\s*\{([^{}]*)\}")
_UNSAFE_SEL_RE = re.compile(r"[+~\[\]]|:(?:not|is|where|has)\(|(?:^|[\s>]):", re.I)
_CLEAN_CMP_RE = re.compile(r"\*|(?:[A-Za-z][\w-]*)?(?:[#.][\w-]+)*")


def _compound_matches(tok: str, el) -> bool:
    tok = re.sub(r"::?[\w-]+(?:\([^)]*\))?|\[[^\]]*\]", "", tok.strip())
    if not tok:
        return False
    if tok == "*":
        return True
    si, sc, mt = re.findall(r"#([\w-]+)", tok), re.findall(r"\.([\w-]+)", tok), re.match(r"^([A-Za-z][\w-]*)", tok)
    return bool(si or sc or mt) and (not si or all((el.get("id") or "") == i for i in si)) and (not sc or set(sc).issubset((el.get("class") or "").split())) and (not mt or mt.group(1).lower() == _tag(el).lower())


def _match_parts(parts, idx: int, el) -> bool:
    if idx < 0 or not _is_el(el) or not _compound_matches(parts[idx], el):
        return False
    if idx == 0 or parts[idx - 1] in ("+", "~"):
        return True
    if parts[idx - 1] == ">":
        return idx >= 2 and _match_parts(parts, idx - 2, el.getparent())
    cur = el.getparent()
    while _is_el(cur):
        if _match_parts(parts, idx - 1, cur):
            return True
        cur = cur.getparent()
    return False


def _selector_matches_element(sel: str, el) -> bool:
    parts = [p for p in re.split(r"\s*([>+~])\s*|\s+", sel.strip()) if p]
    return bool(parts) and parts[-1] not in (">", "+", "~") and _match_parts(parts, len(parts) - 1, el)


def _parse_style_strict(css: str):
    s = re.sub(r"/\*.*?\*/", "", css or "", flags=re.S)
    if "/*" in s or "*/" in s:
        return None
    rules, ats, pos, n = [], [], 0, len(s)
    while pos < n and s[pos:].strip():
        if (ma := _AT_STMT_RE.match(s, pos)):
            ats.append(re.sub(r"\s+", " ", ma.group(1).strip()))
            pos = ma.end()
            continue
        if not (mr := _STRICT_RULE_RE.match(s, pos)):
            return None
        hd, body, pos = mr.group(1).strip(), mr.group(2).strip(), mr.end()
        if hd.startswith("@"):
            ats.append(re.sub(r"\s+", " ", f"{hd}{{{body}}}"))
            continue
        if "@" in hd:
            return None
        decls = {}
        for ch in body.split(";"):
            if not (ch := ch.strip()):
                continue
            if ":" not in ch:
                return None
            k, v = (x.strip() for x in ch.split(":", 1))
            k = k.lower()
            if not k or not v or not re.fullmatch(r"[-a-z0-9_]+", k):
                return None
            decls[k] = v
        sels = [re.sub(r"\s+", " ", x.strip()) for x in hd.split(",")]
        if not sels or any(not x for x in sels):
            return None
        if decls:
            dt = tuple(sorted(decls.items()))
            rules.extend((sel, dt) for sel in sels)
    return rules, ats


def _scoped_style_edit(u, oe, ee, o_r, e_r, allow, pres):
    if not allow or (oe is None and ee is None):
        return None
    if oe is not None and ee is not None and any(c["field"] != "text" for c in u.get("changes") or ()):
        return None
    if (oe is None or ee is None) and (set((ee if oe is None else oe).attrib) - {"type"}):
        return None
    op, ep = _parse_style_strict(_txt(oe) if oe is not None else ""), _parse_style_strict(_txt(ee) if ee is not None else "")
    if op is None or ep is None or op[1] != ep[1]:
        return None
    om_r, em_r = {}, {}
    for s, d in op[0]:
        om_r.setdefault(s, []).append(d)
    for s, d in ep[0]:
        em_r.setdefault(s, []).append(d)
    added = sorted(s for s in em_r if s not in om_r)
    removed = sorted(s for s in om_r if s not in em_r)
    modified = sorted(s for s in om_r if s in em_r and om_r[s] != em_r[s])
    chs = set(added) | set(removed) | set(modified)
    if not chs or [r for r in op[0] if r[0] not in chs] != [r for r in ep[0] if r[0] not in chs]:
        return None
    def ok_node(n):
        ids = {a.get("id") for a in _anc(n) if _is_el(a) and a.get("id")}
        return bool(ids & allow) and not (ids & pres)
    o_all, e_all = [n for n in o_r.iter() if _is_el(n)], [n for n in e_r.iter() if _is_el(n)]
    for sel in sorted(chs):
        if _UNSAFE_SEL_RE.search(sel):
            return None
        parts = [p for p in re.split(r"\s*(>)\s*|\s+", sel) if p]
        if not parts or parts[0] == ">" or parts[-1] == ">" or any(a == ">" == b for a, b in zip(parts, parts[1:])):
            return None
        for p in parts:
            if p != ">":
                cp = re.sub(r"::?[\w-]+(?:\([^)]*\))?", "", p)
                if not cp or not _CLEAN_CMP_RE.fullmatch(cp):
                    return None
        oh = [n for n in o_all if _match_parts(parts, len(parts) - 1, n)]
        eh = [n for n in e_all if _match_parts(parts, len(parts) - 1, n)]
        if not (oh or eh) or any(not ok_node(n) for n in oh) or any(not ok_node(n) for n in eh):
            return None
    return {"id": f"unided:{u['id']}", "selectors": sorted(chs), "added": added, "removed": removed, "modified": modified}


def _style_rules(root):
    out = []
    for sty in root.xpath(".//*[local-name()='style']"):
        for m in _CSS_RULE_RE.finditer(re.sub(r"/\*.*?\*/", "", _txt(sty), flags=re.S)):
            if (dc := parse_style_dict(m.group(2))):
                out.extend((s.strip(), dc) for s in m.group(1).split(",") if s.strip())
    return out


def set_style_prop(el, prop, value, *, root=None, sync_attr=True):
    """Update CSS property in @style; sync valid SVG presentation attrs only."""
    if not _is_el(el) or not prop.strip():
        raise ValueError("Invalid element/prop")
    k, st = prop.strip().lower(), _sd(el)
    bs, ba, val = st.get(k), el.get(k), "" if value is None else str(value).strip()
    if val:
        st[k] = val
    else:
        st.pop(k, None)
    el.set("style", "; ".join(f"{p}:{v}" for p, v in st.items())) if st else el.attrib.pop("style", None)
    if sync_attr and k in _SVG_ATTRS:
        av = re.sub(r"\s*!important\s*$", "", val, flags=re.I).strip()
        el.set(k, av) if av else el.attrib.pop(k, None)
    doc = root if root is not None else (tr.getroot() if (tr := el.getroottree()) is not None else None)
    warns = []
    for sel, dc in (_style_rules(doc) if doc is not None else ()):
        if (dv := dc.get(k)) is not None and _selector_matches_element(sel, el):
            if "!important" in dv.lower():
                warns.append(f"<style> '{sel}' '{k}:{dv}' (!important)")
            elif "#" in sel or "." in sel:
                warns.append(f"<style> '{sel}' '{k}:{dv}'")
    return {"id": el.get("id"), "prop": k, "before_style": bs, "before_attr": ba, "after": val, "warnings": warns}


def _rshape(root, tgt, allowed):
    el = find_by_id(root, tgt) if isinstance(tgt, str) else tgt
    if el is None:
        raise KeyError(f"Not found: {tgt}")
    eid, tg = el.get("id") or str(tgt), _tag(el)
    if tg in allowed:
        return el, el, eid
    if tg == "g":
        hits = [c for c in el if _tag(c) in allowed] or [c for c in el.iter() if c is not el and _tag(c) in allowed]
        if len(hits) == 1:
            return el, hits[0], el.get("id") or hits[0].get("id") or str(tgt)
        raise ValueError(f"Group '{eid}' needs 1 {allowed}, got {len(hits)}")
    raise ValueError(f"Target '{eid}' is <{tg}>; expected {allowed}")


def set_text(root, element_id, new_text, *, mode="smart", span_index=None):
    """Update <text> safely, guarding mixed-style, nested, and multiline <tspan>s."""
    if mode not in ("smart", "replace"):
        raise ValueError(f"Bad mode {mode!r}")
    _, el, eid = _rshape(root, element_id, ("text",))
    old = _txt(el)
    ret = lambda f, af, **kw: {"id": eid, "field": f, "mode": mode, "before": old, "after": af, **kw}
    if mode == "replace":
        del el[:]
        el.text = new_text
        return ret("text", new_text)
    direct = [c for c in el if _tag(c) == "tspan"]
    if span_index is not None:
        if not direct:
            raise ValueError(f"'{eid}' has no <tspan>")
        ts = direct[span_index]
        sb = _txt(ts)
        del ts[:]
        ts.text = new_text
        return ret(f"tspan[{span_index}]", _txt(el), span_index=span_index, span_before=sb, span_after=new_text)
    if not direct:
        el.text = new_text
        return ret("text", new_text)
    all_ts = _tspans(el)
    if len(all_ts) > 1:
        ys = [(ry, _parse_float_str(ry)) for t in all_ts if (ry := (t.get("y") or "").strip())]
        yn, yr = [v for _, v in ys if v is not None], {r for r, v in ys if v is None}
        if (len(yn) > 1 and max(yn) - min(yn) > 1e-4) or len(yr) > 1 or (yn and yr) or any(abs(_parse_float_str(t.get("dy"), 0.0)) > 1e-6 for t in all_ts[1:]):
            raise ValueError(f"'{eid}' multiline <tspan>s; use span_index or mode='replace'")

    def _sig(node):
        mg = {}
        for a in _anc(node, el):
            if _is_el(a):
                mg.update({k: v.strip() for k in _TEXT_ATTRS if (v := a.get(k)) is not None})
                mg.update({k: v.strip() for k, v in _sd(a).items()})
        return tuple(sorted(mg.items()))

    sigs = {_sig(t) for t in all_ts} | ({_sig(el)} if (el.text or "").strip() or any((c.tail or "").strip() for c in direct) else set())
    if len(sigs) > 1:
        raise ValueError(f"'{eid}' mixed-style <tspan>s; use span_index or mode='replace'")
    f0 = direct[0]
    del f0[:]
    for ex in direct[1:]:
        el.remove(ex)
    f0.text, f0.tail, el.text = new_text, None, None
    return ret("text", new_text, consolidated_tspans=len(all_ts))


def _loc(val: float, sh, root, rx0: float, ry0: float, is_v: bool) -> float:
    ctm = compute_ctm(sh, root)
    rx, ry = local_to_root(rx0, ry0, ctm)
    return root_to_local(rx, val, ctm)[1] if is_v else root_to_local(val, ry, ctm)[0]


def _seg_pair(rw, eid):
    dd = _dedup_pts(rw)
    if len(dd) == 2:
        return (dd[0], dd[1])
    if len(dd) == 1 and len(rw) >= 2:
        return (rw[0], rw[-1])
    raise ValueError(f"Need 2-pt error <path> on '{eid}', got {len(dd)}")


def _err_pts_safe(root, tgt, space):
    try:
        _, es, _ = _rshape(root, tgt, ("line", "path", "use"))
        tg = _tag(es)
        pts = [(_f(es, "x"), _f(es, "y"))] if tg == "use" else ([(_f(es, "x1"), _f(es, "y1")), (_f(es, "x2"), _f(es, "y2"))] if tg == "line" else [p for rw, _ in _parse_subpaths(es.get("d") or "") for p in rw])
        return [local_to_root(*p, compute_ctm(es, root)) for p in pts] if space == "root" else pts
    except Exception:
        return ()


def _update_error_segment(root, tgt, p1, p2, *, orientation="vertical", coord_space="local", prec=3):
    _, sh, eid = _rshape(root, tgt, ("line", "path", "use"))
    tg, iv, ir, chg = _tag(sh), orientation == "vertical", coord_space == "root", []
    if tg == "use":
        mid = 0.5 * (p1 + p2)
        _set_a(sh, eid, "y" if iv else "x", _fmt(_loc(mid, sh, root, _f(sh, "x"), _f(sh, "y"), iv) if ir else mid, prec), chg)
        return chg
    ctm = compute_ctm(sh, root) if ir else _IDENT
    to_r = (lambda p: local_to_root(*p, ctm)) if ir else (lambda p: p)
    to_l = (lambda p: root_to_local(*p, ctm)) if ir else (lambda p: p)
    put = lambda p, v: (p[0], v) if iv else (v, p[1])
    fseg = lambda a, b: f"M {_fmt(a[0], prec)} {_fmt(a[1], prec)} L {_fmt(b[0], prec)} {_fmt(b[1], prec)}"
    if tg == "path" and len(subs := _parse_subpaths(sh.get("d") or "")) > 1:
        wk = [(to_r(a), to_r(b)) for a, b in (_seg_pair(rw, eid) for rw, _ in subs)]
        ax, cx = int(iv), int(not iv)
        st = [i for i, (a, b) in enumerate(wk) if abs(a[cx] - b[cx]) <= 1e-4]
        cp = [i for i, (a, b) in enumerate(wk) if i not in st and abs(a[ax] - b[ax]) <= 1e-4]
        if len(st) != 1 or not (1 <= len(cp) <= 2) or len(st) + len(cp) != len(wk):
            raise ValueError(f"Bad I-beam '{eid}'")
        lo, hi = min(p1, p2), max(p1, p2)
        sa, sb = wk[st[0]]
        wk[st[0]] = (put(sa, hi if sa[ax] > sb[ax] else lo), put(sb, lo if sa[ax] > sb[ax] else hi))
        cm = lambda i: wk[i][0][ax] + wk[i][1][ax]
        for ci, tv in (zip(sorted(cp, key=cm), (lo, hi)) if len(cp) == 2 else [(cp[0], lo if cm(cp[0]) <= sa[ax] + sb[ax] else hi)]):
            wk[ci] = (put(wk[ci][0], tv), put(wk[ci][1], tv))
        _set_a(sh, eid, "d", " ".join(fseg(to_l(a), to_l(b)) for a, b in wk), chg)
        return chg
    a0, b0 = ((_f(sh, "x1"), _f(sh, "y1")), (_f(sh, "x2"), _f(sh, "y2"))) if tg == "line" else _seg_pair(subs[0][0], eid)
    na, nb = to_l(put(to_r(a0), p1)), to_l(put(to_r(b0), p2))
    if tg == "line":
        for a, v in (("y1", na[1]), ("y2", nb[1])) if iv else (("x1", na[0]), ("x2", nb[0])):
            _set_a(sh, eid, a, _fmt(v, prec), chg)
    else:
        _set_a(sh, eid, "d", fseg(na, nb), chg)
    return chg


def _parent_ctm(el, root):
    p = el.getparent()
    return compute_ctm(p, root) if p is not None else _IDENT


def _label_pos(lbl, root, ax, space):
    iy = ax == "y"
    own, lead = _parse_float_str(lbl.get(ax)), _lead_translate(lbl.get("transform"))
    ft = next((v for c in _tspans(lbl) if (v := _parse_float_str(c.get(ax))) is not None), None)
    if own is None and lead is not None:
        tx, ty, inn = lead[0], lead[1], 0.0 if ft is None else ft
        pt = (tx, ty + inn) if iy else (tx + inn, ty)
        return (local_to_root(*pt, _parent_ctm(lbl, root))[iy] if space == "root" else pt[iy], True, lead[iy], inn)
    if (loc := ft if own is None else own) is None:
        return (None, False, None, 0.0)
    if space != "root":
        return (loc, False, loc, 0.0)
    oth = _f(lbl, "x" if iy else "y")
    return (local_to_root(*((oth, loc) if iy else (loc, oth)), compute_ctm(lbl, root))[iy], False, loc, 0.0)


def _move_label(lbl, leid, root, ax, tpos, space, chg, prec=3):
    iy = ax == "y"
    _, use_tf, old_loc, inn = _label_pos(lbl, root, ax, space)
    if use_tf:
        tf = lbl.get("transform") or ""
        tx, ty, s, e = _lead_translate(tf)
        if space == "root":
            pc = _parent_ctm(lbl, root)
            rx, ry = local_to_root(tx, ty, pc)
            tpos = root_to_local(*((rx, tpos) if iy else (tpos, ry)), pc)[iy]
        ntx, nty = (tx, tpos - inn) if iy else (tpos - inn, ty)
        _set_a(lbl, leid, "transform", f"{tf[:s]}translate({_fmt(ntx, prec)},{_fmt(nty, prec)}){tf[e:]}", chg)
        return
    nloc = _loc(tpos, lbl, root, _f(lbl, "x"), _f(lbl, "y"), iy) if space == "root" else tpos
    delta, sp = (None if old_loc is None else nloc - old_loc), _fmt(nloc, prec)
    _set_a(lbl, leid, ax, sp, chg)
    for i, t in enumerate(_tspans(lbl)):
        if (rt := (t.get(ax) or "").strip()):
            _set_a(t, t.get("id") or f"{leid}:tspan[{i}]", ax, sp if delta is None else _shift_coords(rt, delta, prec), chg)


def _log_style(sh, eid, k, v, root, chg):
    r = set_style_prop(sh, k, v, root=root)
    chg.append({"id": eid, "field": f"style:{k}", "before": r["before_style"], "after": r["after"], **({"warnings": r["warnings"]} if r["warnings"] else {})})


def _set_lbl_text(root, tgt, text, chg):
    if text is not None and (tr := set_text(root, tgt, str(text), mode="smart"))["before"] != tr["after"]:
        chg.append(tr)


def update_bar(
    root, bar_target, new_value, baseline, px_per_unit, *,
    orientation="vertical", coord_space="local",
    err_stem=None, err_top=None, err_bot=None, new_sd=None, clamp_zero=None,
    label_target=None, label_text=None, label_offset=None, style_updates=None, source_attrs=None,
):
    """Update bar (<rect>, 4-pt <path>/<polygon>, or <g>), error bar, and label."""
    _check_space(coord_space)
    if orientation not in ("vertical", "horizontal") or px_per_unit <= 0:
        raise ValueError("Bad update_bar params")
    meta, sh, eid = _rshape(root, bar_target, ("rect", "path", "polygon"))
    tg, is_v, is_r, u, nv, chg = _tag(sh), orientation == "vertical", coord_space == "root", float(px_per_unit), float(new_value), []
    if tg == "rect":
        rx, ry = _f(sh, "x"), _f(sh, "y")
        lx0, ly0, lx1, ly1 = rx, ry, rx + _f(sh, "width"), ry + _f(sh, "height")
    else:
        lx0, ly0, lx1, ly1 = parse_rect_path(sh.get("d") or "") if tg == "path" else parse_rect_points(sh.get("points") or "")

    ax_name = "y" if is_v else "x"
    inferred = None
    if label_target is not None and label_offset is None:
        ctm = compute_ctm(sh, root) if is_r else _IDENT
        cs = [local_to_root(cx, cy, ctm)[is_v] for cx in (lx0, lx1) for cy in (ly0, ly1)] if is_r else ((ly0, ly1) if is_v else (lx0, lx1))
        bmin, bmax = min(cs), max(cs)
        oneg = (abs(bmin - baseline) <= 1e-3 and bmax > baseline + 1e-3) if is_v else (abs(bmax - baseline) <= 1e-3 and bmin < baseline - 1e-3)
        ec = [p[is_v] for et in (err_stem, err_top, err_bot) if et is not None for p in _err_pts_safe(root, et, coord_space)]
        anc = (max(ec) if (is_v == oneg) else min(ec)) if ec else (bmax if (is_v == oneg) else bmin)
        if (olbl := _label_pos(_rshape(root, label_target, ("text",))[1], root, ax_name, coord_space)[0]) is not None:
            gap = (anc - olbl) if (is_v ^ oneg) else (olbl - anc)
            if math.isfinite(gap) and abs(gap) <= max(250.0, 2.0 * (bmax - bmin)):
                inferred = gap

    pa, pb = (baseline - nv * u, baseline) if is_v else (baseline, baseline + nv * u)
    tip = min(pa, pb) if (is_v ^ (nv < 0)) else max(pa, pb)
    va, vb = (_loc(pa, sh, root, lx0, ly0, is_v), _loc(pb, sh, root, lx0, ly0, is_v)) if is_r else (pa, pb)
    nx0, nx1, ny0, ny1 = (lx0, lx1, min(va, vb), max(va, vb)) if is_v else (min(va, vb), max(va, vb), ly0, ly1)
    if tg == "rect":
        for a, av in (("y", ny0), ("height", ny1 - ny0)) if is_v else (("x", nx0), ("width", nx1 - nx0)):
            _set_a(sh, eid, a, _fmt(av), chg)
    elif tg == "path":
        _set_a(sh, eid, "d", format_rect_path(nx0, ny0, nx1, ny1), chg)
    else:
        _set_a(sh, eid, "points", format_points([(nx0, ny1), (nx1, ny1), (nx1, ny0), (nx0, ny0)]), chg)
    for k, av in (source_attrs or {}).items():
        _set_a(meta, eid, k if k.startswith("data-") else f"data-{k.replace('_', '-')}", str(av), chg)
    for k, sv in (style_updates or {}).items():
        _log_style(sh, eid, k, sv, root, chg)
    if new_sd is not None:
        sd = abs(float(new_sd))
        hv, lv = nv + sd, nv - sd
        if clamp_zero:
            lv, hv = (max(0.0, lv), hv) if nv >= 0 else (lv, min(0.0, hv))
        eh, el_ = (baseline - hv * u, baseline - lv * u) if is_v else (baseline + hv * u, baseline + lv * u)
        tip = eh if nv >= 0 else el_
        for te, s1, s2 in ((err_stem, eh if is_v else el_, el_ if is_v else eh), (err_top, eh, eh), (err_bot, el_, el_)):
            if te is not None:
                chg.extend(_update_error_segment(root, te, s1, s2, orientation=orientation, coord_space=coord_space))
    if label_target is not None:
        lm, lbl, leid = _rshape(root, label_target, ("text",))
        off = float(label_offset) if label_offset is not None else (6.0 if inferred is None else inferred)
        _set_lbl_text(root, lm, label_text, chg)
        _move_label(lbl, leid, root, ax_name, tip + (-off if (is_v ^ (nv < 0)) else off), coord_space, chg)
    return chg


def update_vertical_bar_and_errorbar(
    root, bar_id, new_value, baseline_y, y_per_unit,
    err_stem_id=None, err_top_id=None, err_bot_id=None, new_sd=None,
    label_id=None, label_text=None, label_offset_y=None, source_attrs=None, clamp_zero=None,
):
    """Backwards-compatible vertical bar & error-bar update wrapper."""
    return update_bar(
        root, bar_id, new_value, baseline_y, y_per_unit,
        err_stem=err_stem_id, err_top=err_top_id, err_bot=err_bot_id, new_sd=new_sd,
        clamp_zero=(float(new_value) >= 0.0) if clamp_zero is None else bool(clamp_zero),
        label_target=label_id, label_text=label_text, label_offset=label_offset_y, source_attrs=source_attrs,
    )


def update_point(root, target_id, x=None, y=None, r=None, coord_space="local", label_id=None, label_text=None, label_offset=None):
    """Update a <circle>, <ellipse>, <use>, or <g> marker and optional paired label."""
    _check_space(coord_space)
    _, sh, eid = _rshape(root, target_id, ("circle", "ellipse", "use"))
    tg, chg = _tag(sh), []
    xa, ya = ("x", "y") if tg == "use" else ("cx", "cy")
    ctm = compute_ctm(sh, root) if coord_space == "root" else _IDENT
    oax, oay = local_to_root(_f(sh, xa), _f(sh, ya), ctm)
    nax, nay = (oax if x is None else float(x)), (oay if y is None else float(y))
    nx, ny = root_to_local(nax, nay, ctm)
    for flag, attr, val in ((x, xa, nx), (y, ya, ny)):
        if flag is not None:
            _set_a(sh, eid, attr, _fmt(val), chg)
    sx, sy = max(abs(ctm[0]), 1e-12), max(abs(ctm[3]), 1e-12)
    rp = (float(r[0]), float(r[1])) if isinstance(r, (tuple, list)) else ((float(r), float(r)) if r is not None else None)
    ery = 0.0
    if tg in ("circle", "ellipse"):
        sa = math.sqrt(sx * sy)
        ery = (rp[0] if tg == "circle" else rp[1]) if rp is not None else (_f(sh, "r") * sa if tg == "circle" else _f(sh, "ry") * sy)
        if rp is not None:
            for attr, val in (("r", rp[0] / sa),) if tg == "circle" else (("rx", rp[0] / sx), ("ry", rp[1] / sy)):
                _set_a(sh, eid, attr, _fmt(val), chg)
    if label_id is None:
        return chg
    lm, lbl, leid = _rshape(root, label_id, ("text",))
    olx, oly = (_label_pos(lbl, root, a, coord_space)[0] for a in "xy")
    _set_lbl_text(root, lm, label_text, chg)
    if isinstance(label_offset, (tuple, list)) and len(label_offset) == 2:
        for a, nv in (("x", nax + float(label_offset[0])), ("y", nay + float(label_offset[1]))):
            _move_label(lbl, leid, root, a, nv, coord_space, chg)
    else:
        if x is not None:
            _move_label(lbl, leid, root, "x", nax + (0.0 if olx is None else olx - oax), coord_space, chg)
        if label_offset is not None or y is not None:
            _move_label(lbl, leid, root, "y", nay - float(label_offset) if label_offset is not None else nay + (-(6.0 + ery) if oly is None else oly - oay), coord_space, chg)
    return chg


def update_polyline_vertex(root, target_id, index, x, y, coord_space="local"):
    """Update vertex index (supports negative) on <polyline>, <polygon>, or straight <path>."""
    _check_space(coord_space)
    _, sh, eid = _rshape(root, target_id, ("polyline", "polygon", "path"))
    pt = root_to_local(float(x), float(y), compute_ctm(sh, root)) if coord_space == "root" else (float(x), float(y))
    chg = []
    if _tag(sh) in ("polyline", "polygon"):
        pts = _parse_points(sh.get("points") or "")
        pts[index] = pt
        _set_a(sh, eid, "points", format_points(pts), chg)
        return chg
    subs = _parse_subpaths(sh.get("d") or "")
    if len(subs) != 1:
        raise ValueError(f"Multi-subpath <path> '{eid}' unsupported")
    pts, closed = list(subs[0][0]), subs[0][1]
    pts[index] = pt
    d_out = " ".join([f"M {_fmt(pts[0][0])} {_fmt(pts[0][1])}"] + [f"L {_fmt(a)} {_fmt(b)}" for a, b in pts[1:]] + (["Z"] if closed else []))
    _set_a(sh, eid, "d", d_out, chg)
    return chg


def _parse_color_rgba(s):
    s = (s or "").strip().lower()
    if not s or s in ("none", "transparent") or s.startswith("url("):
        return None
    if (m := re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})", s)):
        h = m.group(1)
        vs = [int(c * 2, 16) for c in h] if len(h) <= 4 else [int(h[i : i + 2], 16) for i in range(0, len(h), 2)]
        a = 1.0 if len(vs) == 3 else vs[3] / 255.0
        return None if a <= 0 else (vs[0], vs[1], vs[2], a)
    if (m := re.fullmatch(r"rgba?\(([^)]+)\)", s)):
        raw = m.group(1).strip()
        ps = [p.strip() for p in (raw.split(",") if "," in raw else re.split(r"[\s/]+", raw)) if p.strip()]
        if len(ps) not in (3, 4):
            return None
        a = (_parse_float_str(ps[3], 1.0) / (100.0 if ps[3].endswith("%") else 1.0)) if len(ps) == 4 else 1.0
        if a <= 0:
            return None
        rgb = tuple(max(0, min(255, int(round(_parse_float_str(p, 0.0) * (2.55 if p.endswith("%") else 1))))) for p in ps[:3])
        return (*rgb, min(1.0, a))
    try:
        from matplotlib.colors import to_rgba

        c = to_rgba(s)
        return (*tuple(int(round(v * 255)) for v in c[:3]), min(1.0, float(c[3]))) if c[3] > 0 else None
    except Exception:
        return None


def _parse_color_rgb(s, bg=(255, 255, 255)):
    ca = _parse_color_rgba(s)
    if ca is None:
        return None
    r, g, b, a = ca
    return (r, g, b) if a >= 1.0 else tuple(int(round(c * a + bc * (1.0 - a))) for c, bc in zip((r, g, b), bg))


def _wcag_contrast_ratio(c1, c2):
    ls = sorted(sum(w * (v / 3294.6 if v <= 10.0164 else ((v / 255 + 0.055) / 1.055) ** 2.4) for w, v in zip((0.2126, 0.7152, 0.0722), r)) for r in (c1, c2))
    return (ls[1] + 0.05) / (ls[0] + 0.05)


def update_heatmap_cell(root, target_id, fill, label_id=None, label_text=None, auto_contrast=True):
    """Update heatmap cell fill and optional label with automatic WCAG AA text contrast."""
    _, sh, eid = _rshape(root, target_id, ("rect", "path", "polygon"))
    chg = []
    _log_style(sh, eid, "fill", str(fill), root, chg)
    if label_id is None:
        return chg
    lm, lbl, leid = _rshape(root, label_id, ("text",))
    _set_lbl_text(root, lm, label_text, chg)
    if auto_contrast and (bg := _parse_color_rgb(str(fill))) is not None:
        dc, lc = _wcag_contrast_ratio(bg, (17, 24, 39)), _wcag_contrast_ratio(bg, (255, 255, 255))
        chosen = "#111827" if dc >= lc else "#FFFFFF"
        lr = set_style_prop(lbl, "fill", chosen, root=root)
        chg.append({"id": leid, "field": "style:fill", "before": lr["before_style"] or lr["before_attr"], "after": chosen, "contrast_ratio": round(max(dc, lc), 2)})
        for i, t in enumerate(_tspans(lbl)):
            if "fill" in _sd(t) or t.get("fill") is not None:
                _log_style(t, t.get("id") or f"{leid}:tspan[{i}]", "fill", chosen, root, chg)
    return chg


def update_legend_swatch(root, swatch_id, fill=None, stroke=None, label_id=None, label_text=None):
    """Update legend swatch styling and optional paired legend label."""
    _, sh, eid = _rshape(root, swatch_id, ("rect", "path", "polygon", "line", "polyline", "circle", "ellipse", "use"))
    chg = []
    for k, v in (("fill", fill), ("stroke", stroke)):
        if v is not None:
            _log_style(sh, eid, k, str(v), root, chg)
    if label_id is not None:
        _set_lbl_text(root, label_id, label_text, chg)
    return chg


def check_axis_overflow(values, axis_max, *, axis_min=0.0, sds=None, frozen_ids=None):
    """Check whether values (+/- SD) exceed fixed axis bounds (read-only)."""
    up, lo_l, bs = [], [], []
    r4 = lambda v: round(v, 4)
    for i, rv in enumerate(values):
        if rv is None:
            continue
        v = float(rv)
        sd = abs(float(sds[i])) if sds and i < len(sds) and sds[i] is not None else 0.0
        lo, hi = v - sd, v + sd
        bs.extend((lo, hi))
        if hi > axis_max:
            up.append({"index": i, "value": v, "sd": sd, "upper_bound": r4(hi), "excess": r4(hi - axis_max)})
        if lo < axis_min:
            lo_l.append({"index": i, "value": v, "sd": sd, "lower_bound": r4(lo), "deficit": r4(axis_min - lo)})
    ov, fids, am, ax = bool(up or lo_l), list(frozen_ids or ()), float(axis_min), float(axis_max)
    dmin, dmax = (min(bs), max(bs)) if bs else (None, None)
    hr = 100.0 if dmax is None else round((ax - dmax) / max(ax - am, 1e-9) * 100, 2)
    rec = "ok" if not ov else (f"Overflow; do NOT mutate frozen {fids}." if fids else f"Overflow; widen to [{round(min(am, dmin), 3)},{round(max(ax, dmax * 1.1), 3)}].")
    return {"overflow": ov, "axis_min": am, "axis_max": ax, "data_min": None if dmin is None else r4(dmin), "data_max": None if dmax is None else r4(dmax), "headroom_pct": hr, "upper_overflows": up, "lower_overflows": lo_l, "frozen_ids": fids, "recommendation": rec}


def _id_map(root):
    out = {}
    for e in root.xpath(".//*[@id]"):
        if _is_el(e) and (i := e.get("id")):
            out.setdefault(i, e)
    return out


def _collect_refs(el, idm):
    found, stack, seen = set(), [el], set()
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        for n in cur.iter():
            for k, rv in (n.attrib.items() if _is_el(n) else ()):
                s = str(rv or "").strip()
                rids = _URL_RE.findall(s) + ([s[1:]] if k in ("href", _XLINK_HREF) and s.startswith("#") else [])
                for rid in rids:
                    if rid and rid not in found:
                        found.add(rid)
                        if (t := idm.get(rid)) is not None:
                            stack.append(t)
    return found


def _ediff(oe, ee, o_r, e_r, eid, desc=True):
    if oe is None or ee is None:
        return {"id": eid, "status": "added" if oe is None else "removed", "tag": _tag(ee if oe is None else oe)}
    tg = _tag(ee)
    ds = [{"field": f"@{k}", "before": oe.get(k), "after": ee.get(k)} for k in sorted(set(oe.attrib) | set(ee.attrib)) if oe.get(k) != ee.get(k)]
    if tg in ("text", "tspan", "style"):
        gt = _txt if (_keep_ws(oe) or _keep_ws(ee)) else (lambda n: _txt(n).strip())
        if (ot := gt(oe)) != (et := gt(ee)):
            ds.append({"field": "text", "before": ot, "after": et})
    if (oc := _ctm_fp(oe, o_r)) != (ec := _ctm_fp(ee, e_r)) and all(d["field"] != "@transform" for d in ds):
        ds.append({"field": "ancestor_ctm", "before": oc, "after": ec})
    if desc and not ds:
        h = lambda n: _sha(canonical_element_bytes(n, _stop_id=True))[:12]
        if (oo := h(oe)) != (eo := h(ee)):
            ds.append({"field": "descendant_dom", "before": oo, "after": eo})
    return {"id": eid, "status": "modified", "tag": tg, "changes": ds} if ds else None


def _unided_map(root):
    cnt, out = {}, {}
    for el in root.iter():
        if _is_el(el) and el is not root and not el.get("id"):
            pid = next((a.get("id") for a in reversed(_anc(el)[:-1]) if _is_el(a) and a.get("id")), None)
            k2 = (pid or "svg", _tag(el))
            out[(*k2, i := cnt.get(k2, 0))] = (el, pid)
            cnt[k2] = i + 1
    return out


def snapshot_svg(svg_path):
    """Capture CTM-locked SHA-256 snapshot for all ID'd elements in an SVG."""
    p = Path(svg_path)
    _, r = load_svg(p)
    es = {i: {"tag": _tag(e), "sha256": canonical_element_hash(e, r), "ctm": _ctm_fp(e, r), "attrib": dict(e.attrib), "text": _txt(e).strip() if _tag(e) == "text" else None} for i, e in _id_map(r).items()}
    return {"svg_file": p.name, "svg_sha256": sha256_file(p), "viewBox": r.get("viewBox"), "width": r.get("width"), "height": r.get("height"), "element_count": len(es), "elements": es}


def _csv_ids(raw):
    return [x.strip() for x in raw.split(",") if x.strip()]


def verify_preservation_and_diff(orig_svg, edited_svg, preserve_ids, source_file="", *, allowed_edit_ids=None):
    """Verify frozen regions (CTM, viewBox, <style>, <defs>, xml:space) & diff DOM."""
    op, ep = Path(orig_svg), Path(edited_svg)
    o_r, e_r = load_svg(op)[1], load_svg(ep)[1]
    cb = canonical_element_bytes
    ovb, evb = (o_r.get("viewBox") or "").strip(), (e_r.get("viewBox") or "").strip()
    vb_chg, (o_rs, e_rs) = ovb != evb, (_style_rules(o_r), _style_rules(e_r))
    st_chg, om, em = o_rs != e_rs, _id_map(o_r), _id_map(e_r)
    sig = lambda el, rs: [(s, tuple(sorted(dc.items()))) for s, dc in rs if any(_selector_matches_element(s, n) for n in el.iter() if _is_el(n))]
    pres, p_viols, d_viols = [], [], []
    def fail(pid, msg, **kw):
        p_viols.append(msg)
        pres.append({"id": pid, "preserved": False, **kw})
    pids = [s for x in (preserve_ids or ()) if (s := str(x).strip())]
    if pids and vb_chg:
        p_viols.append(f"Root viewBox MODIFIED ({ovb!r} -> {evb!r})")
    for pid in pids:
        oe, ee = om.get(pid), em.get(pid)
        if oe is None or ee is None:
            r = "missing_in_original" if oe is None else "missing_in_edited"
            fail(pid, f"Preserved '{pid}' {r}", reason=r)
        elif (oh := canonical_element_hash(oe, o_r)) != (eh := canonical_element_hash(ee, e_r)):
            co = cb(oe) == cb(ee)
            fail(pid, f"Preserved '{pid}' MODIFIED{' (ancestor CTM)' if co else ''} ({oh[:12]}!={eh[:12]})", orig_sha256=oh, edited_sha256=eh, **({"reason": "ancestor_ctm_changed"} if co else {}))
        elif st_chg and sig(oe, o_rs) != sig(ee, e_rs):
            fail(pid, f"Preserved '{pid}' affected by modified <style>", sha256=oh, reason="global_style_changed")
        elif (bref := [rid for rid in sorted(_collect_refs(oe, om)) if (orf := om.get(rid)) is not None and ((erf := em.get(rid)) is None or cb(orf) != cb(erf))]):
            msg = f"Preserved '{pid}' def(s) MODIFIED: {bref}"
            d_viols.append(msg)
            fail(pid, msg, sha256=oh, reason="referenced_def_changed", changed_refs=bref)
        else:
            pres.append({"id": pid, "preserved": True, "sha256": oh})
    chg = [d for eid in sorted(set(om) | set(em)) if (d := _ediff(om.get(eid), em.get(eid), o_r, e_r, eid))]
    ou, eu, un_d, u_els = _unided_map(o_r), _unided_map(e_r), [], {}
    for k in sorted(set(ou) | set(eu)):
        a, b = ou.get(k), eu.get(k)
        oe_u, ee_u = (a[0] if a else None), (b[0] if b else None)
        if (d := _ediff(oe_u, ee_u, o_r, e_r, f"{k[0]}/{k[1]}[{k[2]}]", False)):
            d["parent_id"] = (b or a)[1]
            un_d.append(d)
            u_els[d["id"]] = (oe_u, ee_u)
    osh, esh = sha256_file(op), sha256_file(ep)
    if not chg and osh != esh:
        chg.extend(un_d[:25] or ([{"id": "svg[0]", "status": "modified", "tag": "svg", "changes": [{"field": "@viewBox", "before": ovb, "after": evb}]}] if vb_chg else []))
    out_sc, allowed_st = [], []
    if allowed_edit_ids is not None:
        allow, pres_s = frozenset(s for x in allowed_edit_ids if (s := str(x).strip())), frozenset(pids)
        under = lambda n: n is not None and any(_is_el(a) and a.get("id") in allow for a in _anc(n))
        bad = {"svg/@viewBox"} if vb_chg and (o_r.get("id") or "") not in allow else set()
        for it in chg:
            eid, cl = str(it["id"]), it.get("changes") or []
            oe, ee = om.get(eid), em.get(eid)
            if ("/" in eid and "[" in eid) or eid == "svg[0]" or eid in allow or under(oe) or under(ee):
                continue
            if len(cl) == 1 and cl[0]["field"] == "descendant_dom" and oe is not None and ee is not None and cb(oe, _stop_id=True, _skip_ids=allow) == cb(ee, _stop_id=True, _skip_ids=allow):
                continue
            bad.add(eid)
        for u in un_d:
            if (po := u["parent_id"]) and (po in allow or under(em[po] if po in em else om.get(po))):
                continue
            if u["tag"] == "style" and (se := _scoped_style_edit(u, *u_els[u["id"]], o_r, e_r, allow, pres_s)) is not None:
                allowed_st.append(se)
                continue
            bad.add(f"unided:{u['id']}")
        out_sc = sorted(bad)
    sc_ok = not out_sc
    return {"schema_version": "2.1", "original_svg": op.name, "edited_svg": ep.name, "original_sha256": osh, "edited_sha256": esh, "source_file": source_file, "source_preserving_verified": (not p_viols) and sc_ok, "preserved_ok": not p_viols, "scope_verified": sc_ok, "out_of_scope_ids": out_sc, "allowed_style_edits": allowed_st, "viewbox_changed": vb_chg, "global_style_changed": st_chg, "defs_violations": d_viols, "preserved_regions": pres, "violations": p_viols + ([f"Out-of-scope edits: {out_sc[:10]}"] if not sc_ok else []), "changed_element_count": len(chg), "changed_elements": chg, "unided_diff_count": len(un_d), "unided_diffs": un_d[:50]}


def render_svg_to_pdf_and_png(svg_path, pdf_path=None, png_path=None, dpi=300, env_probe_path=None, **kwargs):
    """Convenience forwarder to ``chart_primitives.render_svg_to_pdf_and_png``."""
    import chart_primitives as cp
    return cp.render_svg_to_pdf_and_png(svg_path, pdf_path=pdf_path, png_path=png_path, dpi=dpi, env_probe_path=env_probe_path, **kwargs)


def _wjson(out_path, obj):
    p = Path(out_path).resolve()
    _atomic_write_text(p, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    return p


def main():
    ap = argparse.ArgumentParser(description="SVG DOM edit engine & verifier (v2.2).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ps, pv = sub.add_parser("snapshot"), sub.add_parser("verify")
    for p, fls, kw in ((ps, ("--svg", "--out"), {"required": True}), (pv, ("--orig", "--edited"), {"required": True}), (pv, ("--preserve-ids", "--source-file", "--diff-out"), {"default": ""})):
        for f in fls:
            p.add_argument(f, **kw)
    pv.add_argument("--allowed-edit-ids", default=None)
    a, rp = ap.parse_args(), lambda s: Path(s).resolve()
    if a.cmd == "snapshot":
        sn = snapshot_svg(rp(a.svg))
        safe_print_json({"snapshot_out": _wjson(a.out, sn).as_posix(), "element_count": sn["element_count"], "viewBox": sn["viewBox"]})
        return 0
    df = verify_preservation_and_diff(rp(a.orig), rp(a.edited), _csv_ids(a.preserve_ids), source_file=a.source_file, allowed_edit_ids=None if a.allowed_edit_ids is None else _csv_ids(a.allowed_edit_ids))
    if a.diff_out:
        _wjson(a.diff_out, df)
    safe_print_json({k: df[k] for k in ("source_preserving_verified", "scope_verified", "changed_element_count", "unided_diff_count", "violations")} | {"preserved_count": sum(bool(r.get("preserved")) for r in df["preserved_regions"])})
    return 0 if df["source_preserving_verified"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
