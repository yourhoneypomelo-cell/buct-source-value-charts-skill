#!/usr/bin/env python3
"""Step 2B: DOM-level source-preserving SVG edit engine & guard (v2.6)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import inspect
import json
import math
import re
from pathlib import Path
from lxml import etree

_SD = str(Path(__file__).resolve().parent)
if _SD not in sys.path:
    sys.path.insert(0, _SD)

from probe_env import _atomic_write_text, ensure_utf8_stdio, parse_style_dict, safe_print_json, sha256_file

ensure_utf8_stdio()

_ID = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_WSC = " \t\r\n,"
_XS = "{http://www.w3.org/XML/1998/namespace}space"
_XH = "{http://www.w3.org/1999/xlink}href"
_NP = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_NRE = re.compile(_NP)
_URE = re.compile(rf"^\s*({_NP})\s*(px|pt|pc|mm|cm|in|em|rem|ex|%)?(?=[\s,;]|$)", re.I)
_UPX = {"pt": 4 / 3, "pc": 16.0, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0}
_TRE = re.compile(r"([A-Za-z_]\w*)\s*\(([^)]*)\)")
_PRE = re.compile(rf"[MmLlHhVvZzCcSsQqTtAa]|{_NP}")
_URL = re.compile(r"url\(\s*['\"]?#([^)'\"\s]+)['\"]?\s*\)", re.I)
_CRE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_POS = re.compile(r"^([A-Za-z][\w-]*)\[(-?\d+)\]$")
_ATS = re.compile(r"\s*(@[A-Za-z-]+[^{;]*;)")
_SRU = re.compile(r"\s*([^{};]+?)\s*\{([^{}]*)\}")
_UNS = re.compile(r"[+~\[\]]|:(?:not|is|where|has)\(|(?:^|[\s>]):", re.I)
_CLN = re.compile(r"\*|(?:[A-Za-z][\w-]*)?(?:[#.][\w-]+)*")
_TA = tuple("font-style font-weight font-family font-size fill stroke text-decoration baseline-shift letter-spacing opacity class".split())
_SA = frozenset("fill stroke stroke-width stroke-dasharray opacity fill-opacity stroke-opacity font-family font-size font-style font-weight text-anchor visibility display".split())


def _parser():
    return etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False)


def _clone_el(el):
    return etree.fromstring(etree.tostring(el), _parser())


def _is_el(n):
    return isinstance(getattr(n, "tag", None), str)


def _tag(el):
    return etree.QName(el).localname if _is_el(el) else ""


def _txt(el):
    return "".join(el.itertext())


def _sd(el):
    return parse_style_dict(el.get("style") or "")


def _tspans(el):
    return [c for c in el.iter() if c is not el and _tag(c) == "tspan"]


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _check_space(sp):
    if sp not in ("local", "root"):
        raise ValueError(f"Bad coord_space: {sp!r}")


def _parse_float_str(raw, default=None, *, convert_units=False):
    """Parse first numeric token (units & list tails supported)."""
    if raw is None or isinstance(raw, bool):
        return default
    if not (m := _URE.match(str(raw).strip())) or not math.isfinite(val := float(m.group(1))):
        return default
    return val * _UPX.get((m.group(2) or "").lower(), 1.0) if convert_units else val


def _parse_float_attr(el, attr, default=0.0, *, convert_units=False):
    """Read numeric SVG attr safely."""
    return default if (v := _parse_float_str(el.get(attr), convert_units=convert_units)) is None else v


_f = _parse_float_attr


def _fmt(val, prec=3):
    r = round(float(val), prec)
    s = f"{(0.0 if abs(r) == 0 else r):.{prec}f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _shift_coords(raw, delta, prec=3):
    toks = [t for t in re.split(r"[\s,]+", raw.strip()) if t]
    return " ".join(f"{_fmt(float(m.group(1)) + delta, prec)}{m.group(2) or ''}" if (m := _URE.match(t)) else t for t in toks) if toks else _fmt(delta, prec)


def _anc(el, root=None):
    out, cur = [], el
    while cur is not None:
        out.append(cur)
        if cur is root:
            break
        cur = cur.getparent()
    return out[::-1]


def _mul(a, b):
    return (
        a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1],
        a[0] * b[2] + a[2] * b[3], a[1] * b[2] + a[3] * b[3],
        a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5],
    )


def _parse_tf(tf):
    if not tf or not tf.strip():
        return _ID
    cur, pos = _ID, 0
    for m in _TRE.finditer(tf):
        if tf[pos:m.start()].strip(_WSC) or _NRE.sub("", arg := m.group(2)).strip(_WSC):
            raise ValueError(f"Bad transform: {tf!r}")
        pos, fn, v = m.end(), m.group(1), [float(x) for x in _NRE.findall(arg)]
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
    if not pos or tf[pos:].strip(_WSC):
        raise ValueError(f"Bad transform: {tf!r}")
    return cur


def _lead_translate(tf):
    if not tf or not (st := tf.lstrip()) or not (m := _TRE.match(st)) or m.group(1) != "translate" or _NRE.sub("", m.group(2)).strip(_WSC):
        return None
    v, off = [float(x) for x in _NRE.findall(m.group(2))], len(tf) - len(st)
    return (v[0], v[1] if len(v) == 2 else 0.0, off + m.start(), off + m.end()) if len(v) in (1, 2) else None


def compute_ctm(el, root=None, *, require_axis_aligned=True):
    """Compute cumulative affine transform (a, b, c, d, e, f) from root to el."""
    ctm = _ID
    for n in _anc(el, root):
        if _is_el(n) and (tf := n.get("transform")) and tf.strip():
            ctm = _mul(ctm, _parse_tf(tf))
    a, b, c, d, e, f = ctm
    if require_axis_aligned and (abs(b) > 1e-6 or abs(c) > 1e-6 or abs(a * d - b * c) <= 1e-12):
        raise ValueError(f"Invalid CTM ({a:.4g}, {b:.4g}, {c:.4g}, {d:.4g})")
    return tuple(0.0 if abs(x) < 1e-12 else float(x) for x in (a, b, c, d, e, f))


def local_to_root(x, y, ctm):
    """Map local (x, y) to root coords."""
    return (ctm[0] * x + ctm[2] * y + ctm[4], ctm[1] * x + ctm[3] * y + ctm[5])


def root_to_local(x, y, ctm):
    """Map root (x, y) to local coords via inverse CTM."""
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
        if _is_el(n) and (v := n.get(_XS)) in ("preserve", "default"):
            st = v == "preserve"
    return st


def canonical_element_bytes(el, *, _stop_id=False, _top=True, _ws=None, _skip_ids=None):
    """Canonical XML bytes preserving xml:space='preserve'."""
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
    own = el.get(_XS)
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
    """CTM-locked SHA-256 hex digest for an SVG subtree."""
    return _sha(canonical_element_bytes(el) + f"|ctm={_ctm_fp(el, root)}".encode())


def load_svg(svg_path):
    """Parse SVG preserving whitespace, comments, and PIs."""
    t = etree.parse(str(svg_path), _parser())
    return t, t.getroot()


def save_svg(tree, out_path):
    """Write SVG tree atomically as UTF-8 XML without reformatting."""
    _atomic_write_text(Path(out_path), etree.tostring(tree, encoding="utf-8", xml_declaration=True, pretty_print=False).decode("utf-8"))


def find_by_id(root, element_id):
    """Return first element matching @id, or None."""
    return hits[0] if (hits := root.xpath(".//*[@id=$eid]", eid=str(element_id))) else None


def _kv(spec, seps):
    ns = lambda v: None if v is None else str(v)
    if isinstance(spec, dict):
        return [(str(k), ns(v)) for k, v in spec.items()]
    if isinstance(spec, (tuple, list)) and len(spec) == 2:
        return [(str(spec[0]), ns(spec[1]))]
    if isinstance(spec, str):
        s = spec.strip()
        p = min((s.index(c) for c in seps if c in s), default=-1)
        return [(s[:p].strip(), s[p + 1:].strip())] if p >= 0 else [(s, None)]
    raise ValueError(f"Bad selector: {spec!r}")


def find_target(root, *, id=None, xpath=None, css_class=None, text_regex=None, data_attr=None, tag=None, style_prop=None, index=0, selector=None):
    """Locate SVG element by ID, tag[i], XPath, tag, class, data-*, style, or text."""
    if not any(x is not None for x in (id, xpath, css_class, text_regex, data_attr, tag, style_prop, selector)):
        raise ValueError("Selector required")
    if selector is not None:
        if not (ss := str(selector).strip()):
            raise ValueError("Blank selector")
        if _POS.fullmatch(ss):
            tag = ss
        elif ss.startswith("#"):
            id = ss[1:]
        elif ss.startswith("."):
            css_class = ss[1:]
        else:
            id = ss
    if tag is not None and (m := _POS.fullmatch(str(tag).strip())):
        tag, index = m.group(1), int(m.group(2))
    pool = root.xpath(xpath) if xpath is not None else (root.xpath(".//*[@id=$eid]", eid=str(id)) if id is not None else root.iter())
    hits = [n for n in pool if _is_el(n)]
    if xpath is None and id is not None and not hits and (m := _POS.fullmatch(str(id).strip())):
        hits, index = [n for n in root.iter() if _is_el(n) and _tag(n).lower() == m.group(1).lower()], int(m.group(2))
    if xpath is not None and id is not None:
        hits = [n for n in hits if n.get("id") == str(id)]
    if tag is not None:
        if not (w := str(tag).strip().lower()):
            raise ValueError("Blank tag")
        hits = [n for n in hits if _tag(n).lower() == w]
    if css_class is not None:
        if not (rq := set(str(css_class).split())):
            raise ValueError("Blank css_class")
        hits = [n for n in hits if rq.issubset((n.get("class") or "").split())]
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
    if not d or _PRE.sub("", d).strip(_WSC) or not (toks := _PRE.findall(d)) or toks[0] not in "Mm":
        raise ValueError(f"Bad <path d>: {str(d)[:40]!r}")
    subs, raw, cx, cy, sx, sy, cmd, cl, i, n = [], [], 0.0, 0.0, 0.0, 0.0, "", False, 0, len(toks)
    while i < n:
        if toks[i].isalpha():
            cmd, i = toks[i], i + 1
        elif not cmd:
            raise ValueError(f"Bad token {toks[i]!r}")
        if cmd in "CcSsQqTtAa":
            raise ValueError(f"Curved {cmd!r} unsupported")
        if cmd in "Zz":
            cl, cx, cy, cmd = True, sx, sy, ""
            continue
        if cl or (cmd in "Mm" and raw):
            if cmd not in "Mm":
                raise ValueError(f"Expected M/m after Z, got {cmd!r}")
            subs.append((raw, cl))
            raw, cl = [], False
        st = 1 if cmd in "HhVv" else 2
        if i + st > n or any(toks[j].isalpha() for j in range(i, i + st)):
            raise ValueError(f"Truncated {cmd!r}")
        vs, i = [float(x) for x in toks[i:i + st]], i + st
        if cmd in "Hh":
            cx = vs[0] if cmd == "H" else cx + vs[0]
        elif cmd in "Vv":
            cy = vs[0] if cmd == "V" else cy + vs[0]
        else:
            cx, cy = (vs[0], vs[1]) if cmd in "ML" else (cx + vs[0], cy + vs[1])
            if cmd in "Mm":
                sx, sy, cmd = cx, cy, ("L" if cmd == "M" else "l")
        raw.append((cx, cy))
    return subs + ([(raw, cl)] if raw else [])


def _dedup_pts(raw):
    pts = []
    for p in raw:
        if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-6:
            pts.append(p)
    return pts


def _parse_points(s):
    if not s or _NRE.sub("", s).strip(_WSC):
        raise ValueError(f"Bad @points: {str(s)[:40]!r}")
    ns = [float(x) for x in _NRE.findall(s)]
    if len(ns) < 2 or len(ns) % 2:
        raise ValueError(f"Bad @points count: {len(ns)}")
    return [(ns[i], ns[i + 1]) for i in range(0, len(ns), 2)]


def format_points(points, *, precision=3):
    """Format (x, y) tuples as SVG @points."""
    return " ".join(f"{_fmt(x, precision)},{_fmt(y, precision)}" for x, y in points)


def _rect_bbox(raw, kind):
    pts = _dedup_pts(raw)
    if len(pts) >= 2 and math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]) <= 1e-6:
        pts.pop()
    ortho = lambda a, b: ("H" if abs(b[1] - a[1]) <= 1e-4 else "V") if (abs(b[1] - a[1]) <= 1e-4 and abs(b[0] - a[0]) > 1e-6) or (abs(b[0] - a[0]) <= 1e-4 and abs(b[1] - a[1]) > 1e-6) else ""
    if len(pts) == 2 and len(raw) >= 4:
        if not ortho(pts[0], pts[1]):
            raise ValueError(f"Diagonal collapsed {kind}")
    elif len(pts) != 4 or "".join(ortho(pts[k], pts[(k + 1) % 4]) for k in range(4)) not in ("HVHV", "VHVH"):
        raise ValueError(f"Non-rectangular {kind}")
    xs, ys = zip(*pts)
    return (min(xs), min(ys), max(xs), max(ys))


def parse_rect_path(d):
    """Parse rect <path d> to (xmin, ymin, xmax, ymax)."""
    if len(subs := _parse_subpaths(d)) != 1:
        raise ValueError("Multi-subpath unsupported")
    return _rect_bbox(subs[0][0], "<path>")


def parse_rect_points(points_str):
    """Parse 4-pt <polygon points> to (xmin, ymin, xmax, ymax)."""
    return _rect_bbox(_parse_points(points_str), "<polygon>")


def format_rect_path(xmin, ymin, xmax, ymax, *, precision=3):
    """Format bbox as closed 4-pt <path d>."""
    x0, x1, y0, y1 = (_fmt(v, precision) for v in (xmin, xmax, ymin, ymax))
    return f"M {x0} {y1} L {x1} {y1} L {x1} {y0} L {x0} {y0} Z"


def _set_a(el, eid, attr, val, chg):
    if (old := el.get(attr)) != val:
        chg.append(dict(id=eid, field=f"@{attr}", before=old, after=val))
    el.set(attr, val)


def _compound_matches(tok, el):
    if not (tok := re.sub(r"::?[\w-]+(?:\([^)]*\))?|\[[^\]]*\]", "", tok.strip())):
        return False
    if tok == "*":
        return True
    si, sc, mt = re.findall(r"#([\w-]+)", tok), re.findall(r"\.([\w-]+)", tok), re.match(r"^([A-Za-z][\w-]*)", tok)
    return bool(si or sc or mt) and all((el.get("id") or "") == i for i in si) and set(sc).issubset((el.get("class") or "").split()) and (not mt or mt.group(1).lower() == _tag(el).lower())


def _match_parts(parts, idx, el):
    if idx < 0 or not _is_el(el) or not _compound_matches(parts[idx], el):
        return False
    if idx == 0 or parts[idx - 1] in ("+", "~"):
        return True
    if parts[idx - 1] == ">":
        return idx >= 2 and _match_parts(parts, idx - 2, el.getparent())
    return any(_match_parts(parts, idx - 1, a) for a in _anc(el)[:-1] if _is_el(a))


def _selector_matches_element(sel, el):
    ps = [p for p in re.split(r"\s*([>+~])\s*|\s+", sel.strip()) if p]
    return bool(ps) and ps[-1] not in (">", "+", "~") and _match_parts(ps, len(ps) - 1, el)


def _parse_style_strict(css):
    s = re.sub(r"/\*.*?\*/", "", css or "", flags=re.S)
    if "/*" in s or "*/" in s:
        return None
    rules, ats, pos, n = [], [], 0, len(s)
    while pos < n and s[pos:].strip():
        if (ma := _ATS.match(s, pos)):
            ats.append(re.sub(r"\s+", " ", ma.group(1).strip()))
            pos = ma.end()
            continue
        if not (mr := _SRU.match(s, pos)):
            return None
        hd, body, pos = mr.group(1).strip(), mr.group(2).strip(), mr.end()
        if hd.startswith("@"):
            ats.append(re.sub(r"\s+", " ", f"{hd}{{{body}}}"))
            continue
        if "@" in hd:
            return None
        dc = {}
        for ch in body.split(";"):
            if not (ch := ch.strip()):
                continue
            if ":" not in ch or not (k := ch.split(":", 1)[0].strip().lower()) or not (v := ch.split(":", 1)[1].strip()) or not re.fullmatch(r"[-a-z0-9_]+", k):
                return None
            dc[k] = v
        if not (sels := [re.sub(r"\s+", " ", x.strip()) for x in hd.split(",")]) or any(not x for x in sels):
            return None
        if dc:
            rules.extend((sel, tuple(sorted(dc.items()))) for sel in sels)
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
    for mp, rs in ((om_r, op[0]), (em_r, ep[0])):
        for s, d in rs:
            mp.setdefault(s, []).append(d)
    add, rem = sorted(s for s in em_r if s not in om_r), sorted(s for s in om_r if s not in em_r)
    mod = sorted(s for s in om_r if s in em_r and om_r[s] != em_r[s])
    chs = set(add) | set(rem) | set(mod)
    if not chs or [r for r in op[0] if r[0] not in chs] != [r for r in ep[0] if r[0] not in chs]:
        return None
    ok_n = lambda n: bool((ids := {a.get("id") for a in _anc(n) if _is_el(a) and a.get("id")}) & allow) and not (ids & pres)
    oa, ea = [n for n in o_r.iter() if _is_el(n)], [n for n in e_r.iter() if _is_el(n)]
    for sel in sorted(chs):
        ps = [p for p in re.split(r"\s*(>)\s*|\s+", sel) if p]
        if _UNS.search(sel) or not ps or ps[0] == ">" or ps[-1] == ">" or any(a == ">" == b for a, b in zip(ps, ps[1:])):
            return None
        if any(p != ">" and (not (cp := re.sub(r"::?[\w-]+(?:\([^)]*\))?", "", p)) or not _CLN.fullmatch(cp)) for p in ps):
            return None
        oh, eh = [n for n in oa if _match_parts(ps, len(ps) - 1, n)], [n for n in ea if _match_parts(ps, len(ps) - 1, n)]
        if not (oh or eh) or any(not ok_n(n) for n in oh + eh):
            return None
    return dict(id=f"unided:{u['id']}", selectors=sorted(chs), added=add, removed=rem, modified=mod)


def _style_rules(root):
    return [(s.strip(), dc) for sty in root.xpath(".//*[local-name()='style']") for m in _CRE.finditer(re.sub(r"/\*.*?\*/", "", _txt(sty), flags=re.S)) if (dc := parse_style_dict(m.group(2))) for s in m.group(1).split(",") if s.strip()]


def set_style_prop(el, prop, value, *, root=None, sync_attr=True):
    """Update CSS property in @style; sync valid SVG presentation attrs."""
    if not _is_el(el) or not prop.strip():
        raise ValueError("Invalid element/prop")
    k, st = prop.strip().lower(), _sd(el)
    bs, ba, val = st.get(k), el.get(k), "" if value is None else str(value).strip()
    if val:
        st[k] = val
    else:
        st.pop(k, None)
    el.set("style", "; ".join(f"{p}:{v}" for p, v in st.items())) if st else el.attrib.pop("style", None)
    if sync_attr and k in _SA:
        av = re.sub(r"\s*!important\s*$", "", val, flags=re.I).strip()
        el.set(k, av) if av else el.attrib.pop(k, None)
    doc = root if root is not None else (tr.getroot() if (tr := el.getroottree()) is not None else None)
    ws = [f"<style> '{sel}' '{k}:{dv}'" + (" (!important)" if "!important" in dv.lower() else "") for sel, dc in (_style_rules(doc) if doc is not None else ()) if (dv := dc.get(k)) is not None and _selector_matches_element(sel, el) and ("!important" in dv.lower() or "#" in sel or "." in sel)]
    return dict(id=el.get("id"), prop=k, before_style=bs, before_attr=ba, after=val, warnings=ws)


def _resolve_el(root, tgt):
    if isinstance(tgt, dict):
        return find_target(root, **tgt)
    if isinstance(tgt, str):
        return None if not (s := tgt.strip()) else (el if (el := find_by_id(root, s)) is not None else find_target(root, selector=s))
    return tgt


def _rshape(root, tgt, alw):
    if (el := _resolve_el(root, tgt)) is None:
        raise KeyError(f"Not found: {tgt}")
    eid, tg = el.get("id") or str(tgt), _tag(el)
    if tg in alw:
        return el, el, eid
    if tg == "g":
        hits = [c for c in el if _tag(c) in alw] or [c for c in el.iter() if c is not el and _tag(c) in alw]
        if len(hits) == 1:
            return el, hits[0], el.get("id") or hits[0].get("id") or str(tgt)
        raise ValueError(f"Group '{eid}' needs 1 {alw}, got {len(hits)}")
    raise ValueError(f"Target '{eid}' is <{tg}>; expected {alw}")


def set_text(root, element_id, new_text, *, mode="smart", span_index=None):
    """Update <text> safely, guarding mixed-style, nested, and multiline <tspan>s."""
    if mode not in ("smart", "replace"):
        raise ValueError(f"Bad mode {mode!r}")
    _, el, eid = _rshape(root, element_id, ("text",))
    old, ret = _txt(el), lambda f, af, **kw: dict(id=eid, field=f, mode=mode, before=old, after=af, **kw)
    if mode == "replace":
        del el[:]
        el.text = new_text
        return ret("text", new_text)
    dr = [c for c in el if _tag(c) == "tspan"]
    if span_index is not None:
        if not dr:
            raise ValueError(f"'{eid}' has no <tspan>")
        ts = dr[span_index]
        sb = _txt(ts)
        del ts[:]
        ts.text = new_text
        return ret(f"tspan[{span_index}]", _txt(el), span_index=span_index, span_before=sb, span_after=new_text)
    if not dr:
        el.text = new_text
        return ret("text", new_text)
    ats = _tspans(el)
    if len(ats) > 1:
        ys = [(ry, _parse_float_str(ry)) for t in ats if (ry := (t.get("y") or "").strip())]
        yn, yr = [v for _, v in ys if v is not None], {r for r, v in ys if v is None}
        if (len(yn) > 1 and max(yn) - min(yn) > 1e-4) or len(yr) > 1 or (yn and yr) or any(abs(_parse_float_str(t.get("dy"), 0.0)) > 1e-6 for t in ats[1:]):
            raise ValueError(f"'{eid}' multiline <tspan>s; use span_index or mode='replace'")
    sig = lambda nd: tuple(sorted({k: v.strip() for a in _anc(nd, el) if _is_el(a) for k, v in [(k, a.get(k)) for k in _TA if a.get(k) is not None] + list(_sd(a).items())}.items()))
    sigs = {sig(t) for t in ats} | ({sig(el)} if (el.text or "").strip() or any((c.tail or "").strip() for c in dr) else set())
    if len(sigs) > 1:
        raise ValueError(f"'{eid}' mixed-style <tspan>s; use span_index or mode='replace'")
    f0 = dr[0]
    del f0[:]
    for ex in dr[1:]:
        el.remove(ex)
    f0.text, f0.tail, el.text = new_text, None, None
    return ret("text", new_text, consolidated_tspans=len(ats))


def _loc(val, sh, root, rx0, ry0, iv):
    ctm = compute_ctm(sh, root)
    rx, ry = local_to_root(rx0, ry0, ctm)
    return root_to_local(rx, val, ctm)[1] if iv else root_to_local(val, ry, ctm)[0]


def _seg_pair(rw, eid):
    dd = _dedup_pts(rw)
    if len(dd) == 2:
        return (dd[0], dd[1])
    if len(dd) == 1 and len(rw) >= 2:
        return (rw[0], rw[-1])
    raise ValueError(f"Need 2-pt error <path> on '{eid}', got {len(dd)}")


def _err_pts_safe(root, tgt, sp):
    try:
        _, es, _ = _rshape(root, tgt, ("line", "path", "use"))
        tg = _tag(es)
        pts = [(_f(es, "x"), _f(es, "y"))] if tg == "use" else ([(_f(es, "x1"), _f(es, "y1")), (_f(es, "x2"), _f(es, "y2"))] if tg == "line" else [p for rw, _ in _parse_subpaths(es.get("d") or "") for p in rw])
        return [local_to_root(*p, compute_ctm(es, root)) for p in pts] if sp == "root" else pts
    except Exception:
        return ()


def _update_error_segment(root, tgt, p1, p2, *, orientation="vertical", coord_space="local", prec=3):
    _, sh, eid = _rshape(root, tgt, ("line", "path", "use"))
    tg, iv, ir, chg = _tag(sh), orientation == "vertical", coord_space == "root", []
    if tg == "use":
        mid = 0.5 * (p1 + p2)
        _set_a(sh, eid, "y" if iv else "x", _fmt(_loc(mid, sh, root, _f(sh, "x"), _f(sh, "y"), iv) if ir else mid, prec), chg)
        return chg
    ctm = compute_ctm(sh, root) if ir else _ID
    tr, tl = ((lambda p: local_to_root(*p, ctm)), (lambda p: root_to_local(*p, ctm))) if ir else ((lambda p: p), (lambda p: p))
    put = lambda p, v: (p[0], v) if iv else (v, p[1])
    fs = lambda a, b: f"M {_fmt(a[0], prec)} {_fmt(a[1], prec)} L {_fmt(b[0], prec)} {_fmt(b[1], prec)}"
    if tg == "path" and len(subs := _parse_subpaths(sh.get("d") or "")) > 1:
        wk = [(tr(a), tr(b)) for a, b in (_seg_pair(rw, eid) for rw, _ in subs)]
        ax, cx = int(iv), int(not iv)
        st = [i for i, (a, b) in enumerate(wk) if abs(a[cx] - b[cx]) <= 1e-4]
        cp = [i for i, (a, b) in enumerate(wk) if i not in st and abs(a[ax] - b[ax]) <= 1e-4]
        if len(st) != 1 or not (1 <= len(cp) <= 2) or len(st) + len(cp) != len(wk):
            raise ValueError(f"Bad I-beam '{eid}'")
        lo, hi, (sa, sb) = min(p1, p2), max(p1, p2), wk[st[0]]
        wk[st[0]] = (put(sa, hi if sa[ax] > sb[ax] else lo), put(sb, lo if sa[ax] > sb[ax] else hi))
        cm = lambda i: wk[i][0][ax] + wk[i][1][ax]
        for ci, tv in (zip(sorted(cp, key=cm), (lo, hi)) if len(cp) == 2 else [(cp[0], lo if cm(cp[0]) <= sa[ax] + sb[ax] else hi)]):
            wk[ci] = (put(wk[ci][0], tv), put(wk[ci][1], tv))
        _set_a(sh, eid, "d", " ".join(fs(tl(a), tl(b)) for a, b in wk), chg)
        return chg
    a0, b0 = ((_f(sh, "x1"), _f(sh, "y1")), (_f(sh, "x2"), _f(sh, "y2"))) if tg == "line" else _seg_pair(subs[0][0], eid)
    na, nb = tl(put(tr(a0), p1)), tl(put(tr(b0), p2))
    if tg == "line":
        for a, v in (("y1", na[1]), ("y2", nb[1])) if iv else (("x1", na[0]), ("x2", nb[0])):
            _set_a(sh, eid, a, _fmt(v, prec), chg)
    else:
        _set_a(sh, eid, "d", fs(na, nb), chg)
    return chg


def _parent_ctm(el, root):
    return compute_ctm(p, root) if (p := el.getparent()) is not None else _ID


def _label_pos(lbl, root, ax, sp):
    iy = ax == "y"
    own, lead = _parse_float_str(lbl.get(ax)), _lead_translate(lbl.get("transform"))
    ft = next((v for c in _tspans(lbl) if (v := _parse_float_str(c.get(ax))) is not None), None)
    if own is None and lead is not None:
        tx, ty, inn = lead[0], lead[1], 0.0 if ft is None else ft
        pt = (tx, ty + inn) if iy else (tx + inn, ty)
        return (local_to_root(*pt, _parent_ctm(lbl, root))[iy] if sp == "root" else pt[iy], True, lead[iy], inn)
    if (loc := ft if own is None else own) is None:
        return (None, False, None, 0.0)
    if sp != "root":
        return (loc, False, loc, 0.0)
    oth = _f(lbl, "x" if iy else "y")
    return (local_to_root(*((oth, loc) if iy else (loc, oth)), compute_ctm(lbl, root))[iy], False, loc, 0.0)


def _move_label(lbl, leid, root, ax, tpos, sp, chg, prec=3):
    iy = ax == "y"
    _, utf, oloc, inn = _label_pos(lbl, root, ax, sp)
    if utf:
        tf = lbl.get("transform") or ""
        tx, ty, s, e = _lead_translate(tf)
        if sp == "root":
            pc = _parent_ctm(lbl, root)
            rx, ry = local_to_root(tx, ty, pc)
            tpos = root_to_local(*((rx, tpos) if iy else (tpos, ry)), pc)[iy]
        ntx, nty = (tx, tpos - inn) if iy else (tpos - inn, ty)
        _set_a(lbl, leid, "transform", f"{tf[:s]}translate({_fmt(ntx, prec)},{_fmt(nty, prec)}){tf[e:]}", chg)
        return
    nloc = _loc(tpos, lbl, root, _f(lbl, "x"), _f(lbl, "y"), iy) if sp == "root" else tpos
    dl, sv = (None if oloc is None else nloc - oloc), _fmt(nloc, prec)
    _set_a(lbl, leid, ax, sv, chg)
    for i, t in enumerate(_tspans(lbl)):
        if (rt := (t.get(ax) or "").strip()):
            _set_a(t, t.get("id") or f"{leid}:tspan[{i}]", ax, sv if dl is None else _shift_coords(rt, dl, prec), chg)


def _log_style(sh, eid, k, v, root, chg):
    r = set_style_prop(sh, k, v, root=root)
    chg.append(dict(id=eid, field=f"style:{k}", before=r["before_style"], after=r["after"], **({"warnings": r["warnings"]} if r["warnings"] else {})))


def _set_lbl_text(root, tgt, text, chg):
    if text is None:
        return
    s = str(text)
    try:
        if (tr := set_text(root, tgt, s, mode="smart"))["before"] != tr["after"]:
            chg.append(tr)
        return
    except ValueError as exc:
        if "multiline <tspan>" not in str(exc):
            raise
    _, el, eid = _rshape(root, tgt, ("text",))
    if not (dr := [c for c in el if _tag(c) == "tspan"]):
        raise ValueError(f"'{eid}' has no <tspan>")
    old, lns = _txt(el), s.splitlines() or [""]
    for i, ln in enumerate(lns[:len(dr)]):
        set_text(root, el, ln, mode="smart", span_index=i)
    for ex in dr[len(lns):]:
        el.remove(ex)
    for ln in lns[len(dr):]:
        cl = _clone_el(dr[-1])
        del cl[:]
        for k in ("id", "y"):
            cl.attrib.pop(k, None)
        if not (cl.get("dy") or "").strip():
            cl.set("dy", "1.2em")
        cl.text, cl.tail = ln, None
        el.append(cl)
    if (af := _txt(el)) != old:
        chg.append(dict(id=eid, field="text", mode="multiline", before=old, after=af))


def update_bar(root, bar_target, new_value, baseline, px_per_unit, *, orientation="vertical", coord_space="local", err_stem=None, err_top=None, err_bot=None, new_sd=None, clamp_zero=None, label_target=None, label_text=None, label_offset=None, style_updates=None, source_attrs=None):
    """Update bar (<rect>, 4-pt <path>/<polygon>, or <g>), error bar, and label."""
    _check_space(coord_space)
    if orientation not in ("vertical", "horizontal") or px_per_unit <= 0:
        raise ValueError("Bad update_bar params")
    meta, sh, eid = _rshape(root, bar_target, ("rect", "path", "polygon"))
    tg, iv, ir, u, nv, chg = _tag(sh), orientation == "vertical", coord_space == "root", float(px_per_unit), float(new_value), []
    if tg == "rect":
        rx, ry = _f(sh, "x"), _f(sh, "y")
        lx0, ly0, lx1, ly1 = rx, ry, rx + _f(sh, "width"), ry + _f(sh, "height")
    else:
        lx0, ly0, lx1, ly1 = parse_rect_path(sh.get("d") or "") if tg == "path" else parse_rect_points(sh.get("points") or "")
    ax, inf = "y" if iv else "x", None
    if label_target is not None and label_offset is None:
        ctm = compute_ctm(sh, root) if ir else _ID
        cs = [local_to_root(cx, cy, ctm)[iv] for cx in (lx0, lx1) for cy in (ly0, ly1)] if ir else ((ly0, ly1) if iv else (lx0, lx1))
        bmin, bmax = min(cs), max(cs)
        oneg = (abs(bmin - baseline) <= 1e-3 and bmax > baseline + 1e-3) if iv else (abs(bmax - baseline) <= 1e-3 and bmin < baseline - 1e-3)
        ec = [p[iv] for et in (err_stem, err_top, err_bot) if et is not None for p in _err_pts_safe(root, et, coord_space)]
        anc = (max(ec) if (iv == oneg) else min(ec)) if ec else (bmax if (iv == oneg) else bmin)
        if (ol := _label_pos(_rshape(root, label_target, ("text",))[1], root, ax, coord_space)[0]) is not None:
            gap = (anc - ol) if (iv ^ oneg) else (ol - anc)
            if math.isfinite(gap) and abs(gap) <= max(250.0, 2.0 * (bmax - bmin)):
                inf = gap
    pa, pb = (baseline - nv * u, baseline) if iv else (baseline, baseline + nv * u)
    tip = min(pa, pb) if (iv ^ (nv < 0)) else max(pa, pb)
    va, vb = (_loc(pa, sh, root, lx0, ly0, iv), _loc(pb, sh, root, lx0, ly0, iv)) if ir else (pa, pb)
    nx0, nx1, ny0, ny1 = (lx0, lx1, min(va, vb), max(va, vb)) if iv else (min(va, vb), max(va, vb), ly0, ly1)
    if tg == "rect":
        for a, av in (("y", ny0), ("height", ny1 - ny0)) if iv else (("x", nx0), ("width", nx1 - nx0)):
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
        eh, el_ = (baseline - hv * u, baseline - lv * u) if iv else (baseline + hv * u, baseline + lv * u)
        tip = eh if nv >= 0 else el_
        for te, s1, s2 in ((err_stem, eh if iv else el_, el_ if iv else eh), (err_top, eh, eh), (err_bot, el_, el_)):
            if te is not None:
                chg.extend(_update_error_segment(root, te, s1, s2, orientation=orientation, coord_space=coord_space))
    if label_target is not None:
        lm, lbl, leid = _rshape(root, label_target, ("text",))
        off = float(label_offset) if label_offset is not None else (6.0 if inf is None else inf)
        _set_lbl_text(root, lm, label_text, chg)
        _move_label(lbl, leid, root, ax, tip + (-off if (iv ^ (nv < 0)) else off), coord_space, chg)
    return chg


def update_vertical_bar_and_errorbar(root, bar_id, new_value, baseline_y, y_per_unit, err_stem_id=None, err_top_id=None, err_bot_id=None, new_sd=None, label_id=None, label_text=None, label_offset_y=None, source_attrs=None, clamp_zero=None):
    """Vertical bar & error-bar wrapper."""
    return update_bar(root, bar_id, new_value, baseline_y, y_per_unit, err_stem=err_stem_id, err_top=err_top_id, err_bot=err_bot_id, new_sd=new_sd, clamp_zero=(float(new_value) >= 0.0) if clamp_zero is None else bool(clamp_zero), label_target=label_id, label_text=label_text, label_offset=label_offset_y, source_attrs=source_attrs)


def update_point(root, target_id, x=None, y=None, r=None, coord_space="local", label_id=None, label_text=None, label_offset=None):
    """Update <circle>/<ellipse>/<use>/<g> marker & optional label."""
    _check_space(coord_space)
    _, sh, eid = _rshape(root, target_id, ("circle", "ellipse", "use"))
    tg, chg = _tag(sh), []
    xa, ya = ("x", "y") if tg == "use" else ("cx", "cy")
    ctm = compute_ctm(sh, root) if coord_space == "root" else _ID
    oax, oay = local_to_root(_f(sh, xa), _f(sh, ya), ctm)
    nax, nay = (oax if x is None else float(x)), (oay if y is None else float(y))
    nx, ny = root_to_local(nax, nay, ctm)
    for fl, at, val in ((x, xa, nx), (y, ya, ny)):
        if fl is not None:
            _set_a(sh, eid, at, _fmt(val), chg)
    sx, sy = max(abs(ctm[0]), 1e-12), max(abs(ctm[3]), 1e-12)
    rp = (float(r[0]), float(r[1])) if isinstance(r, (tuple, list)) else ((float(r), float(r)) if r is not None else None)
    ery = 0.0
    if tg in ("circle", "ellipse"):
        sa = math.sqrt(sx * sy)
        ery = (rp[0] if tg == "circle" else rp[1]) if rp is not None else (_f(sh, "r") * sa if tg == "circle" else _f(sh, "ry") * sy)
        if rp is not None:
            for at, val in (("r", rp[0] / sa),) if tg == "circle" else (("rx", rp[0] / sx), ("ry", rp[1] / sy)):
                _set_a(sh, eid, at, _fmt(val), chg)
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
    """Update vertex index on <polyline>, <polygon>, or straight <path>."""
    _check_space(coord_space)
    _, sh, eid = _rshape(root, target_id, ("polyline", "polygon", "path"))
    pt = root_to_local(float(x), float(y), compute_ctm(sh, root)) if coord_space == "root" else (float(x), float(y))
    chg = []
    if _tag(sh) in ("polyline", "polygon"):
        pts = _parse_points(sh.get("points") or "")
        pts[index] = pt
        _set_a(sh, eid, "points", format_points(pts), chg)
        return chg
    if len(subs := _parse_subpaths(sh.get("d") or "")) != 1:
        raise ValueError(f"Multi-subpath <path> '{eid}' unsupported")
    pts, cl = list(subs[0][0]), subs[0][1]
    pts[index] = pt
    _set_a(sh, eid, "d", " ".join([f"M {_fmt(pts[0][0])} {_fmt(pts[0][1])}"] + [f"L {_fmt(a)} {_fmt(b)}" for a, b in pts[1:]] + (["Z"] if cl else [])), chg)
    return chg


def _parse_color_rgba(s):
    s = (s or "").strip().lower()
    if not s or s in ("none", "transparent") or s.startswith("url("):
        return None
    if (m := re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})", s)):
        h = m.group(1)
        vs = [int(c * 2, 16) for c in h] if len(h) <= 4 else [int(h[i:i + 2], 16) for i in range(0, len(h), 2)]
        a = 1.0 if len(vs) == 3 else vs[3] / 255.0
        return None if a <= 0 else (vs[0], vs[1], vs[2], a)
    if (m := re.fullmatch(r"rgba?\(([^)]+)\)", s)):
        rw = m.group(1).strip()
        ps = [p.strip() for p in (rw.split(",") if "," in rw else re.split(r"[\s/]+", rw)) if p.strip()]
        if len(ps) not in (3, 4):
            return None
        a = (_parse_float_str(ps[3], 1.0) / (100.0 if ps[3].endswith("%") else 1.0)) if len(ps) == 4 else 1.0
        return None if a <= 0 else (*tuple(max(0, min(255, int(round(_parse_float_str(p, 0.0) * (2.55 if p.endswith("%") else 1))))) for p in ps[:3]), min(1.0, a))
    try:
        from matplotlib.colors import to_rgba
        c = to_rgba(s)
        return (*tuple(int(round(v * 255)) for v in c[:3]), min(1.0, float(c[3]))) if c[3] > 0 else None
    except Exception:
        return None


def _parse_color_rgb(s, bg=(255, 255, 255)):
    if (ca := _parse_color_rgba(s)) is None:
        return None
    r, g, b, a = ca
    return (r, g, b) if a >= 1.0 else tuple(int(round(c * a + bc * (1.0 - a))) for c, bc in zip((r, g, b), bg))


def _wcag_contrast_ratio(c1, c2):
    ls = sorted(sum(w * (v / 3294.6 if v <= 10.0164 else ((v / 255 + 0.055) / 1.055) ** 2.4) for w, v in zip((0.2126, 0.7152, 0.0722), r)) for r in (c1, c2))
    return (ls[1] + 0.05) / (ls[0] + 0.05)


def update_heatmap_cell(root, target_id, fill, label_id=None, label_text=None, auto_contrast=True):
    """Update heatmap cell fill & optional WCAG AA label."""
    _, sh, eid = _rshape(root, target_id, ("rect", "path", "polygon"))
    chg = []
    _log_style(sh, eid, "fill", str(fill), root, chg)
    if label_id is None:
        return chg
    lm, lbl, leid = _rshape(root, label_id, ("text",))
    _set_lbl_text(root, lm, label_text, chg)
    if auto_contrast and (bg := _parse_color_rgb(str(fill))) is not None:
        dc, lc = _wcag_contrast_ratio(bg, (17, 24, 39)), _wcag_contrast_ratio(bg, (255, 255, 255))
        ch = "#111827" if dc >= lc else "#FFFFFF"
        lr = set_style_prop(lbl, "fill", ch, root=root)
        chg.append(dict(id=leid, field="style:fill", before=lr["before_style"] or lr["before_attr"], after=ch, contrast_ratio=round(max(dc, lc), 2)))
        for i, t in enumerate(_tspans(lbl)):
            if "fill" in _sd(t) or t.get("fill") is not None:
                _log_style(t, t.get("id") or f"{leid}:tspan[{i}]", "fill", ch, root, chg)
    return chg


def update_legend_swatch(root, swatch_id, fill=None, stroke=None, label_id=None, label_text=None):
    """Update legend swatch style & optional label."""
    _, sh, eid = _rshape(root, swatch_id, ("rect", "path", "polygon", "line", "polyline", "circle", "ellipse", "use"))
    chg = []
    for k, v in (("fill", fill), ("stroke", stroke)):
        if v is not None:
            _log_style(sh, eid, k, str(v), root, chg)
    if label_id is not None:
        _set_lbl_text(root, label_id, label_text, chg)
    return chg


def check_axis_overflow(values, axis_max, *, axis_min=0.0, sds=None, frozen_ids=None):
    """Check if values (+/- SD) exceed fixed axis bounds."""
    up, lo_l, bs, r4 = [], [], [], lambda v: round(v, 4)
    for i, rv in enumerate(values):
        if rv is None:
            continue
        v, sd = float(rv), abs(float(sds[i])) if sds and i < len(sds) and sds[i] is not None else 0.0
        lo, hi = v - sd, v + sd
        bs.extend((lo, hi))
        if hi > axis_max:
            up.append(dict(index=i, value=v, sd=sd, upper_bound=r4(hi), excess=r4(hi - axis_max)))
        if lo < axis_min:
            lo_l.append(dict(index=i, value=v, sd=sd, lower_bound=r4(lo), deficit=r4(axis_min - lo)))
    ov, fids, am, ax = bool(up or lo_l), list(frozen_ids or ()), float(axis_min), float(axis_max)
    dmin, dmax = (min(bs), max(bs)) if bs else (None, None)
    hr = 100.0 if dmax is None else round((ax - dmax) / max(ax - am, 1e-9) * 100, 2)
    rec = "ok" if not ov else (f"Overflow; do NOT mutate frozen {fids}." if fids else f"Overflow; widen to [{round(min(am, dmin), 3)},{round(max(ax, dmax * 1.1), 3)}].")
    return dict(overflow=ov, axis_min=am, axis_max=ax, data_min=None if dmin is None else r4(dmin), data_max=None if dmax is None else r4(dmax), headroom_pct=hr, upper_overflows=up, lower_overflows=lo_l, frozen_ids=fids, recommendation=rec)


def _id_map(root):
    return {i: e for e in reversed(root.xpath(".//*[@id]")) if _is_el(e) and (i := e.get("id"))}


def _collect_refs(el, idm):
    found, stack, seen = set(), [el], set()
    while stack:
        if id(cur := stack.pop()) in seen:
            continue
        seen.add(id(cur))
        for n in cur.iter():
            for k, rv in (n.attrib.items() if _is_el(n) else ()):
                s = str(rv or "").strip()
                for rid in _URL.findall(s) + ([s[1:]] if k in ("href", _XH) and s.startswith("#") else []):
                    if rid and rid not in found:
                        found.add(rid)
                        if (t := idm.get(rid)) is not None:
                            stack.append(t)
    return found


def _ediff(oe, ee, o_r, e_r, eid, desc=True):
    if oe is None or ee is None:
        return dict(id=eid, status="added" if oe is None else "removed", tag=_tag(ee if oe is None else oe))
    tg = _tag(ee)
    ds = [dict(field=f"@{k}", before=oe.get(k), after=ee.get(k)) for k in sorted(set(oe.attrib) | set(ee.attrib)) if oe.get(k) != ee.get(k)]
    if tg in ("text", "tspan", "style"):
        gt = _txt if (_keep_ws(oe) or _keep_ws(ee)) else (lambda n: _txt(n).strip())
        if (ot := gt(oe)) != (et := gt(ee)):
            ds.append(dict(field="text", before=ot, after=et))
    if (oc := _ctm_fp(oe, o_r)) != (ec := _ctm_fp(ee, e_r)) and all(d["field"] != "@transform" for d in ds):
        ds.append(dict(field="ancestor_ctm", before=oc, after=ec))
    if desc and not ds and (oo := _sha(canonical_element_bytes(oe, _stop_id=True))[:12]) != (eo := _sha(canonical_element_bytes(ee, _stop_id=True))[:12]):
        ds.append(dict(field="descendant_dom", before=oo, after=eo))
    return dict(id=eid, status="modified", tag=tg, changes=ds) if ds else None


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
    """Capture CTM-locked SHA-256 snapshot for ID'd SVG elements."""
    p = Path(svg_path)
    _, r = load_svg(p)
    es = {i: dict(tag=_tag(e), sha256=canonical_element_hash(e, r), ctm=_ctm_fp(e, r), attrib=dict(e.attrib), text=_txt(e).strip() if _tag(e) == "text" else None) for i, e in _id_map(r).items()}
    return dict(svg_file=p.name, svg_sha256=sha256_file(p), viewBox=r.get("viewBox"), width=r.get("width"), height=r.get("height"), element_count=len(es), elements=es)


_SVG_SKIP = frozenset("defs clipPath mask symbol marker pattern metadata".split())
_SVG_SHP = frozenset("path line rect circle ellipse polygon polyline".split())
_SVG_GEOM = tuple("x y width height d points cx cy r rx ry x1 y1 x2 y2".split())
_SVG_DNUM = frozenset("data-value data-x data-y data-sd data-sem data-raw data-ci-low data-ci-high data-n".split())


def _ctm_safe(el, root):
    try:
        return compute_ctm(el, root, require_axis_aligned=False)
    except ValueError:
        return None


_fs, _l2r = _parse_float_str, local_to_root


def _txy(el, r):
    if not (c := _ctm_safe(el, r)):
        return None
    ts = next((n for n in el if _tag(n) == "tspan"), el)
    return _l2r(*(_fs((el.get(k) or ts.get(k) or "0").strip(), 0.0) for k in "xy"), c)


def _rbb(el, r):
    if (tg := _tag(el)) not in ("rect", "path", "polygon"):
        return None
    try:
        if tg == "rect":
            w, h = _fs(el.get("width")), _fs(el.get("height"))
            bx = None if w is None or h is None else (x := _f(el, "x"), y := _f(el, "y"), x + w, y + h)
        else:
            bx = parse_rect_path(el.get("d") or "") if tg == "path" else parse_rect_points(el.get("points") or "")
        c = compute_ctm(el, r) if bx is not None else None
    except Exception:
        return None
    if c is None:
        return None
    xs, ys = zip(*(_l2r(cx, cy, c) for cx in bx[::2] for cy in bx[1::2]))
    return (min(xs), min(ys), max(xs), max(ys))


def _ebb(el, r):
    if (tg := _tag(el)) not in ("circle", "ellipse") or not (c := _ctm_safe(el, r)):
        return None
    rx = _fs(el.get("r" if tg == "circle" else "rx"))
    ry = rx if tg == "circle" else _fs(el.get("ry"))
    return (*_l2r(_f(el, "cx"), _f(el, "cy"), c), rx * math.hypot(c[0], c[1]), ry * math.hypot(c[2], c[3])) if (rx or 0) > 0 and (ry or 0) > 0 else None


def _bar_bb(el, r, dv):
    if _tag(el) != "g":
        return _rbb(el, r)
    cs, q = [], list(el)
    for ch in q:
        if not _is_el(ch) or ch.get("data-value") is not None or (tg := _tag(ch)) in _SVG_SKIP:
            continue
        if tg == "g":
            q.extend(ch)
        elif (bb := _rbb(ch, r)):
            cs.append(((bb[2] - bb[0]) * (bb[3] - bb[1]), bb))
    pos = [c for c in cs if c[0] > 1e-6] if abs(dv) > 1e-9 else ()
    return (max(pos)[1] if pos else cs[0][1]) if cs else None


def _tick_pos(te, r, xy, iy):
    tg = next((a for a in reversed(_anc(te)[:-1]) if (a.get("id") or "").startswith("ytick_" if iy else "xtick_")), None)
    for n in tg.iter() if tg is not None else ():
        if (nt := _tag(n)) in ("use", "line") and (c := _ctm_safe(n, r)):
            if nt == "use":
                return (_l2r(_f(n, "x"), _f(n, "y"), c)[iy], True)
            a, b = _l2r(_f(n, "x1"), _f(n, "y1"), c)[iy], _l2r(_f(n, "x2"), _f(n, "y2"), c)[iy]
            if abs(a - b) <= 0.5:
                return (0.5 * (a + b), True)
    return (xy[iy], False)


def _shape_bg(el, tg, r):
    if tg in ("rect", "path") and (b := _rbb(el, r)):
        return ("b", b, (b[2] - b[0]) * (b[3] - b[1]))
    if tg in ("circle", "ellipse") and (c := _ebb(el, r)):
        return ("e", c, math.pi * c[2] * c[3])
    if tg == "polygon" and (m := _ctm_safe(el, r)):
        try:
            vs = [_l2r(x, y, m) for x, y in _parse_points(el.get("points") or "")]
            if len(vs) > 2:
                xs, ys = zip(*vs)
                return ("p", vs, (max(xs) - min(xs)) * (max(ys) - min(ys)))
        except ValueError:
            pass
    return None


def _svg_elem_sig(el, r, skip_ids=frozenset()):
    if el is None:
        return None
    da, gs, txs = [], [], []
    for n in el.iter():
        if not _is_el(n) or any(_tag(a) in _SVG_SKIP or (skip_ids and a is not el and a.get("id") in skip_ids) for a in _anc(n, el)):
            continue
        tg, nid = _tag(n), n.get("id") or ""
        da.extend((tg, nid, k, str(n.get(k) or "").strip()) for k in sorted(n.attrib) if k in _SVG_DNUM)
        if tg in _SVG_SHP or tg == "use":
            gs.append((tg, nid, _ctm_fp(n, r), tuple((a, str(n.get(a) or "").strip()) for a in _SVG_GEOM if n.get(a) is not None)))
        if tg == "text" and (tx := _txt(n).strip()):
            txs.append((nid, tx, n.get("data-value") is not None or n.get("data-raw") is not None))
    return (tuple(da), tuple(gs), tuple(txs))


def _csv_ids(raw):
    return [s for it in ([raw] if isinstance(raw, str) else list(raw or ())) for x in str(it).split(",") if (s := x.strip())]


def verify_preservation_and_diff(orig_svg, edited_svg, preserve_ids, source_file="", *, allowed_edit_ids=None):
    """Verify frozen regions (CTM, viewBox, style, defs, xml:space) & diff DOM."""
    op, ep = Path(orig_svg), Path(edited_svg)
    o_r, e_r, cb = load_svg(op)[1], load_svg(ep)[1], canonical_element_bytes
    ovb, evb = (o_r.get("viewBox") or "").strip(), (e_r.get("viewBox") or "").strip()
    vb_c, (o_rs, e_rs) = ovb != evb, (_style_rules(o_r), _style_rules(e_r))
    st_c, om, em = o_rs != e_rs, _id_map(o_r), _id_map(e_r)
    sig = lambda el, rs: [(s, tuple(sorted(dc.items()))) for s, dc in rs if any(_selector_matches_element(s, n) for n in el.iter() if _is_el(n))]
    pres, pv, dv = [], [], []
    fail = lambda pid, msg, **kw: (pv.append(msg), pres.append(dict(id=pid, preserved=False, **kw)))
    pids = _csv_ids(preserve_ids)
    if pids and vb_c:
        pv.append(f"Root viewBox MODIFIED ({ovb!r} -> {evb!r})")
    for pid in pids:
        oe, ee = om.get(pid), em.get(pid)
        if oe is None or ee is None:
            r = "missing_in_original" if oe is None else "missing_in_edited"
            fail(pid, f"Preserved '{pid}' {r}", reason=r)
        elif (oh := canonical_element_hash(oe, o_r)) != (eh := canonical_element_hash(ee, e_r)):
            co = cb(oe) == cb(ee)
            fail(pid, f"Preserved '{pid}' MODIFIED{' (ancestor CTM)' if co else ''} ({oh[:12]}!={eh[:12]})", orig_sha256=oh, edited_sha256=eh, **({"reason": "ancestor_ctm_changed"} if co else {}))
        elif st_c and sig(oe, o_rs) != sig(ee, e_rs):
            fail(pid, f"Preserved '{pid}' affected by modified <style>", sha256=oh, reason="global_style_changed")
        elif (br := [rid for rid in sorted(_collect_refs(oe, om)) if (orf := om.get(rid)) is not None and ((erf := em.get(rid)) is None or cb(orf) != cb(erf))]):
            msg = f"Preserved '{pid}' def(s) MODIFIED: {br}"
            dv.append(msg)
            fail(pid, msg, sha256=oh, reason="referenced_def_changed", changed_refs=br)
        else:
            pres.append(dict(id=pid, preserved=True, sha256=oh))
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
        chg.extend(un_d[:25] or ([dict(id="svg[0]", status="modified", tag="svg", changes=[dict(field="@viewBox", before=ovb, after=evb)])] if vb_c else []))
    osc, ast_ = [], []
    if allowed_edit_ids is not None:
        alw, prs = frozenset(_csv_ids(allowed_edit_ids)), frozenset(pids)
        und = lambda n: n is not None and any(_is_el(a) and a.get("id") in alw for a in _anc(n))
        bad = {"svg/@viewBox"} if vb_c and (o_r.get("id") or "") not in alw else set()
        for it in chg:
            eid, cl = str(it["id"]), it.get("changes") or []
            oe, ee = om.get(eid), em.get(eid)
            if ("/" in eid and "[" in eid) or eid == "svg[0]" or eid in alw or und(oe) or und(ee):
                continue
            if len(cl) == 1 and cl[0]["field"] == "descendant_dom" and oe is not None and ee is not None and cb(oe, _stop_id=True, _skip_ids=alw) == cb(ee, _stop_id=True, _skip_ids=alw):
                continue
            bad.add(eid)
        for u in un_d:
            if (po := u["parent_id"]) and (po in alw or und(em[po] if po in em else om.get(po))):
                continue
            if u["tag"] == "style" and (se := _scoped_style_edit(u, *u_els[u["id"]], o_r, e_r, alw, prs)) is not None:
                ast_.append(se)
                continue
            bad.add(f"unided:{u['id']}")
        osc = sorted(bad)
    sk_a = frozenset(_csv_ids(allowed_edit_ids)) if allowed_edit_ids is not None else frozenset()
    unch = sum(1 for eid, oe in om.items() if eid not in sk_a and not (sk_a and any(_is_el(a) and a.get("id") in sk_a for a in _anc(oe))) and (ee := em.get(eid)) is not None and _ctm_fp(oe, o_r) == _ctm_fp(ee, e_r) and cb(oe, _stop_id=True, _skip_ids=sk_a) == cb(ee, _stop_id=True, _skip_ids=sk_a))
    sok = not osc
    return dict(schema_version="2.1", original_svg=op.name, edited_svg=ep.name, original_sha256=osh, edited_sha256=esh, source_file=source_file, source_preserving_verified=(not pv) and sok, preserved_ok=not pv, scope_verified=sok, out_of_scope_ids=osc, allowed_style_edits=ast_, viewbox_changed=vb_c, global_style_changed=st_c, defs_violations=dv, preserved_regions=pres, violations=pv + ([f"Out-of-scope edits: {osc[:10]}"] if not sok else []), unchanged_element_count=unch, changed_element_count=len(chg), changed_elements=chg, unided_diff_count=len(un_d), unided_diffs=un_d[:50])


def render_svg_to_pdf_and_png(svg_path, pdf_path=None, png_path=None, dpi=300, env_probe_path=None, **kwargs):
    """Forwarder to chart_primitives.render_svg_to_pdf_and_png."""
    import chart_primitives as cp
    return cp.render_svg_to_pdf_and_png(svg_path, pdf_path=pdf_path, png_path=png_path, dpi=dpi, env_probe_path=env_probe_path, **kwargs)


def _wjson(out_path, obj):
    p = Path(out_path).resolve()
    _atomic_write_text(p, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    return p


_OP_ALIASES = {"bar_target": "target", "bar_id": "target", "target_id": "target", "element_id": "target", "baseline_y": "baseline", "y_per_unit": "px_per_unit", "err_stem_id": "err_stem", "err_top_id": "err_top", "err_bot_id": "err_bot", "label_offset_y": "label_offset", "text": "new_text", "property": "prop"}
_OP_MAP = {
    "update_bar": (update_bar, ("target", "new_value", "baseline", "px_per_unit"), {"label_id": "label_target"}),
    "update_vertical_bar_and_errorbar": (update_bar, ("target", "new_value", "baseline", "px_per_unit"), {"label_id": "label_target"}),
    "update_point": (update_point, ("target",), {"label_target": "label_id"}),
    "update_polyline_vertex": (update_polyline_vertex, ("target", "index", "x", "y"), {}),
    "update_heatmap_cell": (update_heatmap_cell, ("target", "fill"), {"label_target": "label_id"}),
    "update_legend_swatch": (update_legend_swatch, ("swatch_id",), {"target": "swatch_id", "label_target": "label_id"}),
    "set_text": (set_text, ("target", "new_text"), {}),
}


def _apply_op(root, op):
    kind, norm = str(op.get("op") or "").strip().lower(), {_OP_ALIASES.get(k, k): v for k, v in op.items() if k != "op"}
    if kind in ("set_style", "set_style_prop"):
        if (el := _resolve_el(root, tgt := norm.get("target"))) is None:
            raise KeyError(f"Not found: {tgt}")
        sync = bool(norm.get("sync_attr", True))
        return [set_style_prop(el, k, v, root=root, sync_attr=sync) for k, v in (norm["props"].items() if isinstance(norm.get("props"), dict) else [(norm["prop"], norm.get("value"))])]
    if kind in ("set_attr", "set_attrs"):
        if (el := _resolve_el(root, tgt := norm.get("target"))) is None:
            raise KeyError(f"Not found: {tgt}")
        pairs = norm["attrs"].items() if isinstance(norm.get("attrs"), dict) else [(norm.get("attr") or norm.get("name") or norm["prop"], norm.get("value"))]
        for k, v in pairs:
            el.attrib.pop(str(k), None) if v is None else el.set(str(k), str(v))
        return {"target": tgt, "attrs": dict(pairs)}
    if kind not in _OP_MAP:
        raise ValueError(f"Unknown edit op: {kind!r}")
    fn, req, extra = _OP_MAP[kind]
    for src, dst in extra.items():
        if src in norm and norm.get(dst) is None:
            norm[dst] = norm.pop(src)
    if kind in ("update_bar", "update_vertical_bar_and_errorbar"):
        for ek in ("err_stem", "err_top", "err_bot"):
            if isinstance(norm.get(ek), (int, float)) and not isinstance(norm.get(ek), bool):
                norm[ek] = None
    args = [int(norm[k]) if k == "index" else (str(norm[k]) if k == "new_text" else norm[k]) for k in req]
    return fn(root, *args, **{k: v for k, v in norm.items() if k in set(inspect.signature(fn).parameters) - set(req)})


def _res_p(raw, bases):
    p = Path(str(raw))
    return p.resolve() if p.is_absolute() else next((c.resolve() for b in bases if b and (c := b / p).exists()), (next((b for b in bases if b), Path.cwd()) / p).resolve())


def _rel_p(raw, res, anc):
    if not raw or not (s := str(raw).strip()):
        return None
    if not (p := Path(s)).is_absolute():
        return p.as_posix()
    try:
        return res.relative_to(anc).as_posix() if anc else res.name
    except ValueError:
        return res.name


def apply_edit_spec(spec_or_path, *, input_dir=None, work_dir=None, output_dir=None):
    """Apply declarative JSON edit spec, verify preservation, render, and emit script."""
    if isinstance(spec_or_path, dict):
        sdir, spec = None, dict(spec_or_path)
    elif isinstance(spec_or_path, (str, Path)):
        sp = Path(spec_or_path).resolve()
        sdir, spec = sp.parent, json.loads(sp.read_text("utf-8-sig"))
    else:
        raise TypeError("spec_or_path must be dict or JSON path")
    if not spec.get("in_svg"):
        raise ValueError("edit_spec missing 'in_svg'")
    in_d, wrk_d, out_d = (Path(d).resolve() if d else None for d in (input_dir, work_dir, output_dir))
    ob, wb = out_d or wrk_d or sdir or Path.cwd(), wrk_d or out_d or sdir or Path.cwd()
    in_svg = _res_p(spec["in_svg"], [in_d, (in_d / "materials") if in_d else None, sdir, Path.cwd()])
    out_svg = _res_p(spec["out_svg"], [ob]) if spec.get("out_svg") else (ob / f"{in_svg.stem}_edited.svg").resolve()
    out_pdf, out_png = (_res_p(spec[k], [ob]) if spec.get(k) else None for k in ("out_pdf", "out_png"))
    ed_diff = (_res_p(spec["edit_diff"], [ob]) if spec["edit_diff"] else None) if "edit_diff" in spec else (ob / "edit_diff.json").resolve()
    emit_sc = (_res_p(spec["emit_script"], [wb]) if spec["emit_script"] else None) if "emit_script" in spec else ((wrk_d / "edit_figure.py").resolve() if wrk_d else None)
    pids, alw = _csv_ids(spec.get("preserve_ids")), None if spec.get("allowed_edit_ids") is None else _csv_ids(spec.get("allowed_edit_ids"))
    ov = None
    if (ac := spec.get("axis_check")):
        rac = lambda c: check_axis_overflow(c["values"], c["axis_max"], axis_min=c.get("axis_min", 0.0), sds=c.get("sds"), frozen_ids=c.get("frozen_ids") or pids)
        ov = [rac(c) for c in ac] if isinstance(ac, list) else rac(ac)
    tree, root = load_svg(in_svg)
    ops_n = sum(1 for op in spec.get("ops") or () if (_apply_op(root, op), True)[1])
    save_svg(tree, out_svg)
    diff = verify_preservation_and_diff(in_svg, out_svg, pids, source_file=str(spec.get("source_file") or ""), allowed_edit_ids=alw)
    ed_diff is not None and _wjson(ed_diff, diff)
    ep = (wrk_d / "env_probe.json") if wrk_d and (wrk_d / "env_probe.json").is_file() else None
    ren = render_svg_to_pdf_and_png(out_svg, pdf_path=out_pdf, png_path=out_png, dpi=int(spec.get("dpi") or 300), env_probe_path=ep) if (out_pdf or out_png) else None
    if emit_sc is not None:
        ss = {**spec, "in_svg": _rel_p(spec.get("in_svg"), in_svg, in_d), "out_svg": _rel_p(spec.get("out_svg") or out_svg.name, out_svg, ob), "emit_script": None}
        for k, rp_ in (("out_pdf", out_pdf), ("out_png", out_png), ("edit_diff", ed_diff)):
            if rp_ is not None:
                ss[k] = _rel_p(spec.get(k) or rp_.name, rp_, ob)
        _atomic_write_text(emit_sc, _EMIT_TMPL.format(sj=repr(json.dumps(ss, ensure_ascii=False, indent=2))))
    pok, px = bool(diff["source_preserving_verified"]), lambda q: q.as_posix() if q else None
    return dict(status="ok" if pok else "preservation_failed", out_svg=px(out_svg), out_pdf=px(out_pdf), out_png=px(out_png), edit_diff=px(ed_diff), ops_applied=ops_n, preserved_ok=pok, scope_verified=bool(diff["scope_verified"]), changed_ids=[c["id"] for c in diff.get("changed_elements") or ()], violations=diff["violations"], overflow_check=ov, emit_script=px(emit_sc), render=ren)


_EMIT_TMPL = '''#!/usr/bin/env python3
"""Reproducible declarative SVG edit script."""
import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
from pathlib import Path

EDIT_SPEC = json.loads({sj})


def main():
    ap = argparse.ArgumentParser(description="Apply declarative SVG edit spec.")
    for fl, ev, dv in (("--input-dir", "INPUT_DIR", "."), ("--work-dir", "WORK_DIR", "."), ("--output-dir", "OUTPUT_DIR", "."), ("--skill-root", "SKILL_ROOT", "")):
        ap.add_argument(fl, default=os.environ.get(ev, dv))
    a = ap.parse_args()
    if a.skill_root and (sc := str(Path(a.skill_root) / "scripts")) not in sys.path:
        sys.path.insert(0, sc)
    import svg_edit_guard as seg

    res = seg.apply_edit_spec(EDIT_SPEC, input_dir=a.input_dir, work_dir=a.work_dir, output_dir=a.output_dir)
    seg.safe_print_json(res)
    return 0 if res["preserved_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
'''


def main():
    ap = argparse.ArgumentParser(description="SVG DOM edit engine & verifier (v2.6).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ps, pv, pa = sub.add_parser("snapshot"), sub.add_parser("verify"), sub.add_parser("apply-edit")
    for p, fls, kw in ((ps, ("--svg", "--out"), {"required": True}), (pv, ("--orig", "--edited"), {"required": True}), (pv, ("--preserve-ids", "--source-file", "--diff-out"), {"default": ""}), (pa, ("--spec",), {"required": True}), (pa, ("--input-dir", "--work-dir", "--output-dir"), {"default": None})):
        for f in fls:
            p.add_argument(f, **kw)
    pv.add_argument("--allowed-edit-ids", default=None)
    a, rp = ap.parse_args(), lambda s: Path(s).resolve()
    if a.cmd == "snapshot":
        sn = snapshot_svg(rp(a.svg))
        safe_print_json(dict(snapshot_out=_wjson(a.out, sn).as_posix(), element_count=sn["element_count"], viewBox=sn["viewBox"]))
        return 0
    if a.cmd == "apply-edit":
        res = apply_edit_spec(rp(a.spec), input_dir=a.input_dir, work_dir=a.work_dir, output_dir=a.output_dir)
        safe_print_json(res)
        return 0 if res["preserved_ok"] else 2
    df = verify_preservation_and_diff(rp(a.orig), rp(a.edited), _csv_ids(a.preserve_ids), source_file=a.source_file, allowed_edit_ids=None if a.allowed_edit_ids is None else _csv_ids(a.allowed_edit_ids))
    if a.diff_out:
        _wjson(a.diff_out, df)
    safe_print_json({k: df[k] for k in ("source_preserving_verified", "scope_verified", "changed_element_count", "unided_diff_count", "violations")} | {"preserved_count": sum(bool(r.get("preserved")) for r in df["preserved_regions"])})
    return 0 if df["source_preserving_verified"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
