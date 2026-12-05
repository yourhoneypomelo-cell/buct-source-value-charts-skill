"""Declarative scientific chart compiler and closed-loop cell updater (v3.1.0)."""
import sys; sys.dont_write_bytecode = True

import argparse, csv, hashlib, inspect, io, json, math, os, pprint, re, subprocess, tempfile, warnings
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

_rc = re.compile
_CJK_RE = _rc(r"[\u4e00-\u9fff]")
_CTRL_RE = _rc(r"(?i)(?!.*(?:positive[\s_-]*(?:control|ctrl)|pos[\s_-]*ctrl|阳性对照))(?:(?:^|[\s_/(-])(?:vehicle|control|ctrl|sham|blank|untreated|mock|baseline|wt)(?:$|[\s_/)-])|对照|空白|阴性)")
_NA_SET = frozenset("na n/a nan inf -inf nr n.r. nd n.d. null none missing unreported - -- – — 未报告 未检出 缺失 #n/a #value! #ref! #div/0! #name? #num! #null!".split()) | {""}
_PM_RE = _rc(r"\s*(?:±|\+/-|\+-)\s*")
_PAR_RE = _rc(r"^\s*(.+?)\s*\(\s*([^()]+?)\s*\)(?:\s*[%‰°A-Za-zμµ²³⁻/·]+)?\s*$")
_SCI_RE = _rc(r"^\s*([+-]?(?:\d+(?:[.,]\d*)?|\.\d+))\s*[×xX*·]\s*10(?:\^\{?([+-]?\d+)\}?|([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+))\s*$")
_UNIT_RE = _rc(r"^(.*?)(?:\s*(?:%|‰|°[CF]?)|\s+[μµA-Za-z]{1,6}(?:[·/][μµA-Za-z0-9²³⁻-]+)*)\s*$")
_REV_SUP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_T95 = (12.7062, 4.3027, 3.1824, 2.7764, 2.5706, 2.4469, 2.3646, 2.3060, 2.2622, 2.2281)
_RICH_RE = _rc(r"\*\*([^\s*](?:[^*]*?[^\s*])?)\*\*|(?<!\*)\*([^\s*](?:[^*]*?[^\s*])?)\*(?!\*)")
_ALIASES = {"nature": "nature_double", "science": "science_double", "cell": "cell_double_col", "lancet": "lancet_double_col", "ieee": "ieee_double_col", "cns_cn": "cns_cn_double", "cn_double": "cns_cn_double", "16_9": "presentation_16_9", "slide": "presentation_16_9", "slides": "presentation_16_9"}
_DEF_SEM = {"control": "#64748B", "primary": "#0072B2", "text": "#111827", "subtext": "#4B5563", "spine": "#374151", "grid": "#E5E7EB", "card_border": "#E2E8F0", "accent_bar": "#3C5488"}
_PR_FS = (("sup", "suptitle", 11.5), ("pt", "panel_title", 9.5), ("sub", "subtitle", 8.5), ("fn", "footnote", 7.0), ("pl", "panel_label", 12.0), ("lbl", "axis_label", 9.5), ("tk", "tick", 8.5), ("leg", "legend", 8.5), ("ann", "annotation", 8.0))
_PR_EX = (("lwa", "line_width_axes", 0.9), ("lwd", "line_width_data", 1.5), ("lwe", "line_width_error", 1.0), ("cap", "capsize", 3.0), ("dpi", "dpi", 300.0))
def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def _write(path, data):
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(dst.parent), prefix=f".{dst.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8"))
        os.replace(tmp, dst)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
def _wjson(path, obj):
    _write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
def _rtxt(path):
    raw = Path(path).read_bytes()
    encs = (("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ()) + ("utf-8-sig", "gb18030", "latin-1")
    for enc in encs:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", errors="replace")
def _fsrc(rel, in_d, wk_d=None, out_d=None):
    p = Path(str(rel))
    if p.is_absolute() and p.is_file():
        return p
    for b in (in_d, Path(in_d) / "materials" if in_d else None, out_d, wk_d):
        if b and (c := Path(b) / p).is_file():
            return c
    return Path(in_d) / p if in_d else p
def _pdec(raw, miss=_NA_SET):
    if raw is None or isinstance(raw, bool):
        return None
    t = str(raw).strip().replace("\u2212", "-")
    if not t or t.lower() in miss:
        return None
    mu = _UNIT_RE.match(t)
    for c in [t] + ([mu.group(1).strip()] if mu and mu.group(1).strip() else []):
        if ms := _SCI_RE.match(c):
            ex = ms.group(2) or (ms.group(3).translate(_REV_SUP) if ms.group(3) else "")
            s = f"{ms.group(1).replace(',', '.')}E{ex}" if re.fullmatch(r"[+-]?\d+", ex) else ""
        else:
            s = c.replace("\u00a0", "").replace(" ", "")
            if "," in s:
                s = (s.replace(",", "") if re.fullmatch(r"[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", s)
                     else s.replace(".", "").replace(",", ".") if re.fullmatch(r"[+-]?[1-9]\d{0,2}(?:\.\d{3})+,\d+", s)
                     else s.replace(",", ".") if ("." not in s and re.fullmatch(r"[+-]?\d+,\d+", s)) else "")
        try:
            if s and (d := Decimal(s)).is_finite():
                return d
        except InvalidOperation:
            pass
    return None
def _pcell(raw, na_t=()):
    miss, rs = _NA_SET | {str(x).strip().lower() for x in na_t}, ("" if raw is None else str(raw).strip())
    if rs.lower() in miss:
        return None, None, True, False, rs
    if _PM_RE.search(rs):
        lt, rt = (x.strip() for x in _PM_RE.split(rs, 1))
        vd, sd = _pdec(lt, miss), _pdec(rt, miss)
        return vd, sd, (vd is None and (not lt or lt.lower() in miss)), (sd is None and rt.lower() in miss), rs
    if (mp := _PAR_RE.match(rs)) and (vd := _pdec(mp.group(1), miss)) is not None:
        inn = mp.group(2).strip()
        if not (inn.endswith("%") and not mp.group(1).strip().endswith("%")):
            if (sd := _pdec(inn, miss)) is not None and sd >= 0:
                return vd, sd, False, False, rs
            return vd, None, False, inn.lower() in miss, rs
        return vd, None, False, False, rs
    d = _pdec(raw, miss)
    return d, None, d is None and not rs, False, rs
def _df(d):
    try:
        return fv if (d is not None and math.isfinite(fv := float(d))) else None
    except (ValueError, OverflowError):
        return None
def _dedup(hdr):
    seen, out = set(), []
    for i, c in enumerate(hdr):
        b = ca = ("" if c is None else str(c).strip()) or f"col_{i}"
        k = 2
        while ca in seen:
            ca, k = f"{b}_{k}", k + 1
        seen.add(ca)
        out.append(ca)
    return out
def _pcol(row, col):
    return (row[col] if col in row else next((v for k, v in row.items() if str(k).strip().lower() == str(col).strip().lower()), None)) if col else None
def _load_csv(sp):
    txt = _rtxt(sp)
    h5 = "\n".join(txt.splitlines()[:5])
    try:
        dl = "\t" if sp.suffix.lower() == ".tsv" else csv.Sniffer().sniff(h5, delimiters=",\t;").delimiter
    except Exception:
        dl = max(",\t;", key=h5.count)
    rows = [(i, r) for i, r in enumerate(csv.reader(io.StringIO(txt), delimiter=dl), 1) if any(str(c).strip() for c in r)]
    hdr = _dedup(rows[0][1]) if rows else []
    return hdr, [(rn, {h: (r[i] if i < len(r) else "") for i, h in enumerate(hdr)}) for rn, r in rows[1:]], ""
def _load_xlsx(sp, sheet=""):
    import openpyxl
    wb = openpyxl.load_workbook(str(sp), data_only=True)
    try:
        sh = next((s for s in wb.sheetnames if s.lower() == sheet.lower()), wb.sheetnames[0]) if sheet else wb.sheetnames[0]
        ws = wb[sh]
        g = [list(r) for r in ws.iter_rows(values_only=True)]
        cnt = [sum(1 for c in r if c is not None and str(c).strip()) for r in g]
        for m in ws.merged_cells.ranges:
            c1, r1, c2, r2 = m.bounds
            if r1 <= len(g) and c1 <= len(g[r1 - 1]) and (v := g[r1 - 1][c1 - 1]) is not None and str(v).strip():
                for rw in g[r1 - 1:r2]:
                    for ci in range(c1 - 1, min(c2, len(rw))):
                        if rw[ci] is None:
                            rw[ci] = v
        cl = [(i + 1, rw, cnt[i]) for i, rw in enumerate(g) if cnt[i]]
        while len(cl) > 1 and cl[0][2] == 1 and cl[1][2] >= 2:
            cl.pop(0)
        hdr = _dedup(cl[0][1]) if cl else []
        return hdr, [(rn, {h: (r[i] if i < len(r) else None) for i, h in enumerate(hdr)}) for rn, r, _ in cl[1:]], sh
    finally:
        wb.close()
def _load_json_tbl(sp):
    o = json.loads(_rtxt(sp))
    its = o if isinstance(o, list) else next((o[k] for k in ("rows", "data", "records") if isinstance(o, dict) and isinstance(o.get(k), list)), [])
    hdr = list(its[0].keys()) if (its and isinstance(its[0], dict)) else []
    return hdr, [(int(r.get("_row_number") or r.get("_row_index") or i), r) for i, r in enumerate(its, 1) if isinstance(r, dict)], ""
def _load_src(rel, in_d, sheet="", flt=None, wk_d=None, out_d=None):
    sp = _fsrc(rel, in_d, wk_d, out_d)
    ext = sp.suffix.lower()
    hdr, recs, sh = _load_xlsx(sp, sheet) if ext in (".xlsx", ".xlsm") else (_load_json_tbl(sp) if ext == ".json" else _load_csv(sp))
    if isinstance(flt, dict) and flt:
        fs = {k: {str(x).strip() for x in (v if isinstance(v, list) else [v])} for k, v in flt.items()}
        recs = [(rn, rw) for rn, rw in recs if all(("" if _pcol(rw, k) is None else str(_pcol(rw, k)).strip()) in vs for k, vs in fs.items())]
    return hdr, recs, sh, {"source_file": str(rel).replace("\\", "/"), "sha256": _sha256(sp), "sheet": sh or None}
def _agg(dvs, agg="mean", err="sd"):
    if not dvs:
        return None, None, None, None
    with localcontext() as ctx:
        ctx.prec = 28
        n, dn, sv = len(dvs), Decimal(len(dvs)), sorted(dvs)
        mu = sum(dvs, Decimal(0)) / dn
        med = sv[n // 2] if n % 2 else (sv[n // 2 - 1] + sv[n // 2]) / Decimal(2)
        sd = (sum(((d - mu) ** 2 for d in dvs), Decimal(0)) / Decimal(n - 1)).sqrt() if n >= 2 else None
        sem = sd / dn.sqrt() if sd is not None else None
        val, lo, hi = (med if agg == "median" else mu), None, None
        tc = Decimal(str(_T95[n - 2] if n < 12 else 1.96 + 2.37 / (n - 1) + 2.8 / ((n - 1) ** 2))) if n >= 2 else None
        if (agg == "geomean" or err == "ci95_log") and all(d > 0 for d in dvs):
            lvs = [d.ln() for d in dvs]
            lmu = sum(lvs, Decimal(0)) / dn
            val = lmu.exp() if agg == "geomean" else val
            if n >= 2 and err in ("ci95_log", "ci95"):
                hf = tc * (sum(((x - lmu) ** 2 for x in lvs), Decimal(0)) / Decimal(n - 1)).sqrt() / dn.sqrt()
                lo, hi = (lmu - hf).exp(), (lmu + hf).exp()
        elif n >= 2 and err == "ci95" and sem is not None:
            lo, hi = mu - tc * sem, mu + tc * sem
        return _df(val), _df(sem if err == "sem" else (sd if err in ("sd", "std", None, "") else None)), _df(lo), _df(hi)


_T_CORE = r'''
_rc = re.compile
_SCI_CH = _rc(r"[\u2070-\u209f\u0370-\u03ff\u2212±×÷≤≥≠≈°‰∞µ²³¹]")
_MINUS_RE = _rc(r"(?<![A-Za-z0-9_])-(?=\d)")
_EXP_RE = _rc(r"^[+-]?\d+(?:\.\d+)?[eE][+-]?\d+$")
_SUP_T = str.maketrans("-+0123456789()ni", "⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾ⁿⁱ")
_SUB_T = str.maketrans("-+0123456789()aehijklmnoprstuvx", "₋₊₀₁₂₃₄₅₆₇₈₉₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ")
_MK, _LS, _HT = ("o", "s", "^", "D", "v", "P", "X", "*"), ("-", "--", "-.", ":"), ("", "///", "...", "xxx", "\\\\\\", "+++")
_HALO = {"boxstyle": "round,pad=0.12", "facecolor": "white", "alpha": 0.94, "edgecolor": "none"}

_at = lambda s, i, d=None: s[i] if (s and i < len(s)) else d
def _meta(p):
    sf = str(p.get("source_file") or "")
    return sf, str(p.get("source_sheet") or p.get("sheet") or (p.get("table_id") if sf.lower().endswith((".xlsx", ".xlsm")) else "") or ""), str(p.get("source_col") or "")
_fm = lambda v: _MINUS_RE.sub("\u2212", str(v))
_srich = lambda t: "".join(p for p, _ in _prich(t))
_scol = lambda nm, i, c=None: STYLE["sem"].get(str(c).lower(), str(c)) if c else (STYLE["sem"]["control"] if _CTRL_RE.search(str(nm or "")) else STYLE["pal"][i % len(STYLE["pal"])])
_gt = lambda rw, c: str(_pcol(rw, c) or "").strip()
_gc = lambda rw, c, na=(): _pcell(_pcol(rw, c), na)
def _flt(v):
    if v is None or str(v).strip().lower() in _NA_SET:
        return None
    f = float(str(v).replace("\u2212", "-"))
    return f if math.isfinite(f) else None
def _fsci(v, sig=2):
    if not (v := float(v)):
        return "0"
    sgn, e = ("\u2212" if v < 0 else ""), math.floor(math.log10(abs(v)))
    m = abs(v) / (10.0 ** e)
    m, e = (m / 10.0, e + 1) if round(m, sig) >= 10.0 else (m, e)
    return f"{sgn}{m:.{sig}f} × 10{str(e).translate(_SUP_T)}"
def _fp(pv, rich=False):
    if pv is None or not (s := str(pv).strip()):
        return ""
    if re.fullmatch(r"n\.?s\.?|\*+", s, re.I):
        return "ns" if s[0].lower() == "n" else s
    pt, b = ("*p*" if rich else "p"), re.sub(r"^[pP]\s*(?:=\s*)?", "", s).strip()
    if m := re.match(r"^([<>≤≥]=?)\s*(.+)$", b):
        op, r = {"<=": "≤", ">=": "≥"}.get(m.group(1), m.group(1)), m.group(2).strip()
        return f"{pt} {op} {_fsci(float(r)) if _EXP_RE.match(r) else _fm(r)}"
    try:
        if math.isfinite(fv := float(b.replace("\u2212", "-"))):
            if fv < 1e-300:
                return f"{pt} < 10⁻³⁰⁰"
            if fv < 0.0001 or "e" in b.lower():
                return f"{pt} = {_fsci(fv)}"
            return f"{pt} = {fv:.4f}".rstrip("0").rstrip(".") if (type(pv) in (int, float) and fv < 0.001) else (f"{pt} = {fv:.3f}" if type(pv) in (int, float) else f"{pt} = {_fm(b)}")
    except ValueError:
        pass
    return _fm(s)
def _prich(txt):
    s = _fm(re.sub(r"\^\{([^{}]+)\}", lambda m: m.group(1).translate(_SUP_T), re.sub(r"_\{([^{}]+)\}", lambda m: m.group(1).translate(_SUB_T), "" if txt is None else str(txt))))
    if "*" not in s:
        return [(s, {})]
    out, pos = [], 0
    for m in _RICH_RE.finditer(s):
        if m.start() > pos:
            out.append((s[pos:m.start()], {}))
        out.append((m.group(1), {"b": 1}) if m.group(1) is not None else (m.group(2), {"i": 1}))
        pos = m.end()
    return (out + ([(s[pos:], {})] if pos < len(s) else [])) or [(s, {})]
def _rf(txt, _=0):
    eff = list(STYLE["lat"] if (STYLE["cjk"] and not _CJK_RE.search(txt)) else STYLE["fc"])
    return (["DejaVu Sans"] + [f for f in eff if f.lower() != "dejavu sans"]) if _SCI_CH.search(txt) else eff
_LP = 1.62 if STYLE["cjk"] else 1.42
def _dtext(tgt, x, y, txt, *, fs=9.0, ha="center", va="center", coords=None, color="#111827", fw="normal", rot=None, zorder=6, bbox=None, gid=None):
    segs = _prich(txt)
    if len(segs) > 1 and any(st for _, st in segs) and "_dtext_rich" in globals():
        return _dtext_rich(tgt, x, y, segs, fs, ha, va, coords, color, fw, rot, zorder, bbox, gid)
    pl, st = "".join(p for p, _ in segs), (segs[0][1] if len(segs) == 1 else {})
    tr = (tgt.transAxes if coords in (None, "axes fraction") else (tgt.transData if coords == "data" else coords)) if hasattr(tgt, "transData") else None
    a = tgt.text(x, y, pl, fontsize=fs, color=color, ha=ha, va=va, linespacing=_LP, zorder=zorder, fontstyle="italic" if st.get("i") else "normal", fontweight="bold" if st.get("b") else fw, fontfamily=_rf(pl), **({"rotation": rot} if rot is not None else {}), **({"bbox": dict(bbox)} if bbox else {}), **({"transform": tr, "clip_on": False} if tr is not None else {}))
    if gid:
        a.set_gid(gid)
    return a
def _ticks(ax, wh, lbls, fs, off=0.0, rot=0):
    ix, sgs = (wh == "x"), [_prich(lb) for lb in lbls]
    pl = [sg[0][0] if (len(sg) == 1 and not sg[0][1].get("b")) else ("" if any(st for _, st in sg) else (sg[0][0] if sg else "")) for sg in sgs]
    getattr(ax, f"set_{wh}ticks")([i + off for i in range(len(lbls))])
    getattr(ax, f"set_{wh}ticklabels")(pl, fontsize=fs, linespacing=_LP, **({"rotation": rot, "ha": "right", "rotation_mode": "anchor"} if rot and ix else {}))
    objs = getattr(ax, f"get_{wh}ticklabels")()
    for i, (lb, sg) in enumerate(zip(lbls, sgs)):
        if len(sg) == 1 and not sg[0][1].get("b") and i < len(objs):
            objs[i].set(**({"fontstyle": "italic"} if sg[0][1].get("i") else {}), **({"fontfamily": _rf(sg[0][0])} if STYLE["cjk"] and not _CJK_RE.search(sg[0][0]) else {}))
        elif any(st for _, st in sg):
            _dtext(ax, i + off if ix else -0.03, -0.04 if ix else i + off, str(lb), fs=fs, ha="center" if ix else "right", va="top" if ix else "center", coords=ax.get_xaxis_transform() if ix else ax.get_yaxis_transform())
def _off(ax, x=0.0, y=0.0, tr=None):
    from matplotlib.transforms import offset_copy
    return offset_copy(tr or ax.transData, fig=ax.figure, x=x, y=y, units="points")
def _ann_stack(ax, x, y, lns, fs=7.5):
    ll = [str(s) for s in lns if str(s).strip()]
    eff = max(10.5, fs * (1.46 if any(_CJK_RE.search(s) for s in ll) else 1.32))
    for i, s in enumerate(ll):
        _dtext(ax, x, y, s, fs=fs, va="bottom", coords=_off(ax, 0.0, 4.0 + i * eff), bbox=_HALO)
def _pt(ax, x, y, col, mk="o", ms=4.8, gid=None, alpha=0.88):
    return ax.plot([float(x)], [float(y)], marker=mk, markersize=ms, color=col, markeredgecolor="white", markeredgewidth=0.5, ls="none", alpha=alpha, zorder=4, gid=gid)[0]
def _psrc(p, in_d, srcs):
    dc = p.get("data") if isinstance(p.get("data"), dict) else {}
    if "_load_src" not in globals() or not (src := dc.get("source") or p.get("source")):
        return None
    hdr, recs, sh, sm = _load_src(src, in_d, str(dc.get("sheet") or p.get("source_sheet") or ""), dc.get("filter"), globals().get("_WKD"), globals().get("_OUTD"))
    srcs.append(sm)
    return dc, hdr, recs, sm["source_file"], sh, dc.get("na_tokens") or p.get("na_tokens") or ()
def _mk_bind(bds, pi, sf, sh, tid):
    base = {k: str(v) for k, v in (("source_file", sf), ("source_sheet", sh), ("table_id", tid)) if v not in (None, "")}
    sk = dict(x.split(":") for x in "col:source_col ser:series_id agg:aggregation raw:raw".split())
    fk = dict(x.split(":") for x in "x:x y:y sd:sd lo:ci_low hi:ci_high".split())
    def bind(sid, val, kind, **kw):
        r = {"svg_id": sid, "mark_id": sid, "mapping_id": sid, "panel": f"panel_{pi}", "kind": kind, "value": None if val is None else float(val), **base}
        for k, v in kw.items():
            if v in (None, ""):
                continue
            if k in sk:
                r[sk[k]] = str(v)
            elif k in fk:
                r[fk[k]] = float(v)
            elif k == "n":
                r["n"] = int(v)
            elif k == "row":
                rws = [int(z) for z in (v if isinstance(v, (list, tuple)) else [v]) if z is not None]
                if len(rws) == 1:
                    r["source_row"] = rws[0]
                if isinstance(v, (list, tuple)) and rws:
                    r["source_rows"] = rws
        bds.append(r)
    return bind
'''
_T_RICH = r'''
_RSEQ = 0
def _dtext_rich(tgt, x, y, segs, fs, ha, va, coords, color, fw, rot, zorder, bbox, gid):
    global _RSEQ
    from matplotlib.offsetbox import AnnotationBbox, HPacker, TextArea, VPacker
    _RSEQ += 1
    lns = [[]]
    for p, st in segs:
        for i, sub in enumerate(p.split("\n")):
            lns.append([]) if i else None
            lns[-1].append((sub, st)) if sub else None
    if len(lns) > 1 and not lns[-1]:
        lns.pop()
    rv = float(rot) if (rot is not None and len(lns) <= 1 and float(rot) % 360) else None
    vert = bool(rv and abs(rv % 180 - 90) < 1)
    ta = lambda p, st: TextArea(p, textprops={"fontsize": fs, "color": color, "fontstyle": "italic" if st.get("i") else "normal", "fontweight": "bold" if st.get("b") else fw, "fontfamily": _rf(p), **({"rotation": rv} if rv else {})})
    mk = lambda its: (VPacker if vert else HPacker)(children=[ta(p, st) for p, st in (reversed(its or [(" ", {})]) if vert else (its or [(" ", {})]))], align="center" if vert else "baseline", pad=0, sep=0)
    pk = mk(lns[0]) if len(lns) <= 1 else VPacker(children=[mk(r) for r in lns], align=ha if ha in ("left", "center", "right") else "center", pad=0, sep=max(1.8, fs * 0.34))
    ub = bool(isinstance(bbox, dict) and bbox)
    am = {"l": 0.0, "c": 0.5, "r": 1.0, "b": 0.0, "t": 1.0}
    ab = AnnotationBbox(pk, (x, y), xycoords=coords if coords is not None else (tgt.transFigure if not hasattr(tgt, "transData") else "axes fraction"), box_alignment=(am.get(ha[:1], 0.5), am.get(va[:1], 0.5)), frameon=ub, pad=0.24 if ub else 0.0, zorder=zorder, **({"bboxprops": dict(bbox)} if ub else {}))
    ab.set(clip_on=False, gid=f"rich_text_{_RSEQ}__{gid}" if gid else f"rich_text_{_RSEQ}")
    tgt.add_artist(ab)
    return ab
'''
_T_LOG = r'''
def _flog(v):
    if not math.isfinite(v):
        return ""
    if v == 0.0:
        return "0"
    sgn, av = ("\u2212" if v < 0 else ""), abs(v)
    if 0.009999 <= av <= 10000.1:
        return f"{sgn}{av:.6g}"
    e = math.floor(math.log10(av) + 1e-12)
    m = av / (10.0 ** e)
    if abs(m - 10.0) < 1e-6:
        e, m = e + 1, 1.0
    sp = str(e).translate(_SUP_T)
    return f"{sgn}10{sp}" if abs(m - 1.0) < 1e-6 else f"{sgn}{m:.3g}×10{sp}"
'''
_T_OLS = r'''
def _ols(xs, ys):
    import numpy as np
    xa, ya = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    m = np.isfinite(xa) & np.isfinite(ya)
    xa, ya = xa[m], ya[m]
    if (n := len(xa)) < 3:
        return None
    xm, ym = float(xa.mean()), float(ya.mean())
    dx, dy = xa - xm, ya - ym
    sxx, syy, sxy = float((dx * dx).sum()), float((dy * dy).sum()), float((dx * dy).sum())
    if sxx <= 1e-15 or syy <= 1e-15:
        return None
    sl, r = sxy / sxx, max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy)))
    ic, r2, df = ym - sl * xm, r * r, n - 2
    ts = abs(r) * math.sqrt(df / max(1.0 - r2, 1e-300))
    try:
        from scipy.stats import t as _st
        pv, tc = float(2.0 * _st.sf(ts, df)), float(_st.ppf(0.975, df))
    except Exception:
        pv, tc = float(math.erfc(ts / math.sqrt(2))), 1.96 + 2.37 / df + 2.8 / (df * df)
    se = math.sqrt(float(((ya - (sl * xa + ic)) ** 2).sum()) / df)
    xg = np.linspace(float(xa.min()), float(xa.max()), 80)
    yh, ci = sl * xg + ic, tc * se * np.sqrt(1.0 / n + ((xg - xm) ** 2) / sxx)
    return dict(n=n, slope=sl, intercept=ic, r=r, r2=r2, p=pv, xg=xg, yh=yh, lo=yh - ci, hi=yh + ci)
'''
_T_BRK = r'''
def _brackets(ax, p, c2x, tops, fs=7.5):
    y0, y1 = ax.get_ylim()
    sp, mx, used = max(y1 - y0, 1e-6), y1, []
    for br in p.get("sig_brackets") or ():
        x1 = c2x.get(str(br["x1"]), float(br["x1"]) if isinstance(br["x1"], (int, float)) else 0.0)
        x2 = c2x.get(str(br["x2"]), float(br["x2"]) if isinstance(br["x2"], (int, float)) else 1.0)
        by = float(br["y"]) if br.get("y") is not None else max([v for k, v in tops.items() if min(x1, x2) - 0.5 <= k <= max(x1, x2) + 0.5] or [y1 * 0.8]) + 0.06 * sp
        if br.get("y") is None:
            for py in used:
                if abs(by - py) < 0.09 * sp:
                    by = py + 0.10 * sp
        used.append(by)
        mx = max(mx, by + 0.14 * sp)
        dy = 0.025 * sp
        ax.plot([x1, x1, x2, x2], [by - dy, by, by, by - dy], color="#111827", lw=0.85, clip_on=False, zorder=5)
        _dtext(ax, 0.5 * (x1 + x2), by, _fp(br.get("text", br.get("p", "")), True), fs=fs, va="bottom", coords=_off(ax, 0.0, 2.5), bbox=_HALO)
    if mx > y1 and not p.get("ylim"):
        ax.set_ylim(y0, mx)
'''
_T_PREP = r'''
def _prep(p, in_d, srcs):
    dy = set((p.get("dual_y") or {}).get("series") or ())
    pd = lambda a, n, d=None: (list(a or ()) + [d] * n)[:n]
    if ps := _psrc(p, in_d, srcs):
        dc, _, recs, sf, sh, na = ps
        dg = dc.get
        xc, yc, sc = dg("x") or dg("category"), dg("y") or dg("value"), dg("series") or dg("group")
        sdc, loc, hic, pc = (dg(k) for k in "sd ci_low ci_high p".split())
        agg, em = str(dg("agg") or "").lower(), str(dg("err") or ("sd" if sdc else ("ci95" if loc else "sd"))).lower()
        xks = list(dg("order_x") or dict.fromkeys(_gt(rw, xc) for _, rw in recs))
        sks = list(dg("order_series") or (dict.fromkeys(_gt(rw, sc) for _, rw in recs) if sc else [p.get("series_name") or yc or "Series"]))
        bkt = {}
        for rn, rw in recs:
            bkt.setdefault((_gt(rw, sc) if sc else sks[0], _gt(rw, xc)), []).append((rn, rw))
        xm, sm, cm = (dg(k) or {} for k in ("x_labels", "series_labels", "colors"))
        cats, raw_s = [xm.get(x, x) for x in xks], []
        ks10 = "values sds ci_lows ci_highs raws rows p_values na_labels aggregations ns".split()
        for sk in sks:
            rs_l = []
            for xk in xks:
                cr = bkt.get((sk, xk), ())
                if not cr:
                    rs_l.append((None, None, None, None, "NA", None, None, "NA", None, 0))
                elif len(cr) == 1 and agg in ("", "raw"):
                    rn, rw = cr[0]
                    vd, sdi, im, smi, rs = _gc(rw, yc, na)
                    sdv, smc = ((None if (t := _gc(rw, sdc, na))[2] else t[0]), t[2]) if sdc else (sdi, smi)
                    rs_l.append((None if im else _df(vd), _df(sdv), _df(_gc(rw, loc, na)[0]) if loc else None, _df(_gc(rw, hic, na)[0]) if hic else None, rs, rn, _pcol(rw, pc) if pc else None, "NA" if im else ("SD NR" if smc else None), None, 0 if im else 1))
                else:
                    dvs = [vd for _, rw in cr for vd, _, im, _, _ in (_gc(rw, yc, na),) if not im and vd is not None]
                    ua = agg if agg in ("mean", "median", "geomean") else "mean"
                    mv, ev, lf, hf = _agg(dvs, ua, em)
                    rs_l.append((mv, ev, lf, hf, "NA" if mv is None else f"{mv:.6g}", [rn for rn, _ in cr], None, "NA" if mv is None else None, ua, len(dvs)))
            raw_s.append(dict(zip(ks10, zip(*rs_l) if rs_l else [()] * 10), name=sm.get(sk, sk), source_col=yc, color=cm.get(sk)))
    else:
        sf, sh, yc = _meta(p)
        xm, raw_s = (p.get("x_labels") if isinstance(p.get("x_labels"), dict) else {}), list(p.get("series") or ())
        cats = [xm.get(str(x), x) for x in (p.get("categories") or p.get("x") or p.get("labels") or ())]
        sh = sh or next((str(s.get("source_sheet") or s.get("sheet")) for s in raw_s if isinstance(s, dict) and (s.get("source_sheet") or s.get("sheet"))), "")
    sers, used_c = [], set()
    for si, s in enumerate(raw_s):
        sg = s.get
        g = lambda *ks: next((s[k] for k in ks if sg(k) is not None), None)
        rv = list(g("values", "y") or ())
        n, nm, c = max(len(cats), len(rv)), str(sg("name") or f"S{si + 1}"), sg("color")
        vs = pd([_flt(v) for v in rv], n)
        ex = lambda pl, s_: pd(sg(pl) or ([s[s_]] * n if sg(s_) is not None else None), n)
        rws = pd(sg("raws") or ["NA" if v is None else str(v) for v in rv], n, "NA")
        rsd = pd(g("sds", "sd", "yerr"), n)
        raw_nal = sg("na_labels")
        if isinstance(raw_nal, dict):
            nal = [raw_nal.get(str(i), raw_nal.get(i)) for i in range(n)]
        else:
            nal = pd(raw_nal, n)
        for i in range(n):
            if nal[i] is None:
                if vs[i] is None:
                    tk = str(rws[i] or "NA").strip()
                    nal[i] = tk if tk.lower() in ("na", "n/a", "nd", "nr", "blq", "lod") else "NA"
                elif rsd[i] is not None and str(rsd[i]).strip().lower() in ("nr", "nd", "na", "n/a"):
                    nal[i] = "SD NR"
        sr = sg("source_rows")
        rr = sr if (isinstance(sr, list) and any(isinstance(z, (list, tuple)) for z in sr)) else g("rows", "source_rows")
        col_c = _scol(nm, si, c)
        if not c and col_c.lower() in used_c:
            col_c = next((pc for pc in STYLE["pal"] if pc.lower() not in used_c), col_c)
        used_c.add(col_c.lower())
        scol_ = sg("source_col") or yc or (nm if len(raw_s) > 1 and sf.lower().endswith(".pdf") else "")
        sers.append(dict(nm=nm, vs=vs, sds=[_flt(v) for v in rsd], lo=pd(g("ci_lows", "ci_low"), n), hi=pd(g("ci_highs", "ci_high"), n), x=sg("x"), ya="right" if (sg("y_axis") == "right" or nm in dy) else "left", rws=rws, rn=pd(rr, n), pv=pd(g("p_values", "pvals"), n), ann=pd(sg("annotations"), n), nal=nal, agg=ex("aggregations", "aggregation"), ns=ex("ns", "n"), cen=list(sg("censored") or ()), col=scol_, c=col_c, ce=bool(c), mk=sg("marker") or _MK[si % len(_MK)], ls=sg("linestyle") or _LS[si % len(_LS)], ht=sg("hatch") or (_HT[si % len(_HT)] if p.get("use_hatch") else "")))
    return cats, sers, sf, sh
'''
_T_BAR = r'''
def _draw_bar(ax, p, pi, in_d, bds, srcs, hr):
    pg = p.get
    import numpy as np
    f, (cats, sers, sf, sh) = STYLE["f"], _prep(p, in_d, srcs)
    bind, nc, ns, ih, stk = _mk_bind(bds, pi, sf, sh, pg("table_id")), len(cats), max(1, len(sers)), bool(pg("_ih")), bool(pg("_stk"))
    bw, bots, tops, allv, leg = (0.62 if (ns == 1 or stk) else min(0.78 / ns, 0.34)), np.zeros(nc), {}, [], []
    for si, s in enumerate(sers):
        off = 0.0 if (ns == 1 or stk) else (si - 0.5 * (ns - 1)) * bw
        if ns > 1 or pg("show_legend"):
            leg.append({"label": s["nm"], "color": s["c"], "hatch": s["ht"], "kind": "bar"})
        for ci in range(nc):
            val, sd, lo, hi, nal = s["vs"][ci], s["sds"][ci], s["lo"][ci], s["hi"][ci], s["nal"][ci]
            pos, gid = ci + off, f"p{pi}_bar_s{si}_c{ci}"
            col = STYLE["sem"]["control"] if (ns == 1 and _CTRL_RE.search(str(cats[ci]))) else (_scol(cats[ci], ci) if (ns == 1 and not pg("uniform_color") and not s["ce"]) else s["c"])
            bind(gid, val, "bar", row=s["rn"][ci], col=s["col"], raw=s["rws"][ci], sd=sd, lo=lo, hi=hi, n=s["ns"][ci], agg=s["agg"][ci], ser=s["nm"])
            if val is None:
                ax.text(0.04 if ih else pos, pos if ih else 0.04, nal or "NA", ha="left" if ih else "center", va="center" if ih else "bottom", fontsize=max(7.2, f["ann"] - 0.4), color="#4B5563", zorder=6, bbox=_HALO, transform=ax.get_yaxis_transform() if ih else ax.get_xaxis_transform()).set_gid(gid)
                continue
            base = float(bots[ci]) if stk else 0.0
            (ax.barh if ih else ax.bar)(pos, val, bw, base, color=col, edgecolor="#1F2937", lw=0.6, hatch=s["ht"], zorder=3)[0].set_gid(gid)
            tip = base + val
            if stk:
                bots[ci] = tip
            ehi, ea = (hi - val, [[max(0.0, val - lo)], [max(0.0, hi - val)]]) if (lo is not None and hi is not None and hi >= val >= lo) else ((sd, sd) if (sd and sd > 0) else (0.0, None))
            if ea is not None:
                ax.errorbar(tip if ih else pos, pos if ih else tip, fmt="none", ecolor="#1F2937", elinewidth=f["lwe"], capsize=f["cap"], zorder=4, **{"xerr" if ih else "yerr": ea})
            allv.extend((base, tip + ehi, tip - ehi if (not ih and val < 0) else base))
            tops[pos] = max(tops.get(pos, -1e9), tip + ehi)
            ann, pv = s["ann"][ci], s["pv"][ci]
            lns = ([_fm(ann)] if ann else ([_fm(f"{val:.2f}".rstrip("0").rstrip("."))] if pg("show_values") else [])) + (["SD NR"] if nal == "SD NR" else []) + ([_fp(pv, True)] if pv not in (None, "") else [])
            if lns:
                _dtext(ax, tip + ehi, pos, " ".join(lns), fs=f["ann"], ha="left", coords="data", bbox=_HALO) if ih else _ann_stack(ax, pos, tip + ehi, lns, f["ann"])
    def _wtk(c):
        s = str(c)
        if ih or nc < 4 or "\n" in s or len(s.replace("*", "")) <= 8:
            return c
        return s.replace("/", "/\n", 1) if "/" in s else (s[:(k := min(sp_, key=lambda i: abs(i - len(s) / 2)))] + "\n" + s[k + 1:] if (sp_ := [i for i, ch in enumerate(s) if ch == " "]) else c)
    dcats = [_wtk(c) for c in cats]
    ml = max((len(ln.replace("*", "")) for c in dcats for ln in str(c).splitlines()), default=0)
    tfs = max(7.0, f["tk"] - (1.2 if (not ih and nc >= 6 and ml >= 7) else 0.8 if (not ih and nc >= 4 and ml >= 9) else 0.0))
    sw = ax.get_position().width * ax.figure.get_figwidth() * 72 / max(nc, 1)
    rot = 35 if (not ih and nc >= 4 and ml * tfs * 0.66 > sw * 0.96) else 0
    _ticks(ax, "y" if ih else "x", [str(c).replace("\n", " ") for c in cats] if rot else dcats, tfs, rot=rot)
    mx, mn = (max(allv) if allv else 1.0), (min(0.0, min(allv)) if allv else 0.0)
    if ih:
        ax.invert_yaxis()
        if not pg("xlim"):
            ax.set_xlim(mn, mx * hr if mx > 0 else 1.0)
    else:
        pv_l, yl, lin = [v for v in allv if v > 0], pg("ylim"), ax.get_yscale() == "linear"
        yl = [yl[0], max(float(yl[1]), mx * hr)] if (yl and lin and hr > 1.23 and mx > 0) else yl
        ax.set_ylim(yl or ((mn, mx * hr if mx > 0 else 1.0) if lin else (max(min(pv_l) * 0.5, 1e-6) if pv_l else 0.1, mx * hr if mx > 0 else 10.0)))
        if pg("sig_brackets") and "_brackets" in globals():
            _brackets(ax, p, {str(c): float(i) for i, c in enumerate(cats)}, tops, f["ann"])
    return leg, None
'''
_T_LINE = r'''
def _draw_line(ax, p, pi, in_d, bds, srcs, hr):
    pg = p.get
    import numpy as np
    f, (cats, sers, sf, sh) = STYLE["f"], _prep(p, in_d, srcs)
    bind, ist, rib = _mk_bind(bds, pi, sf, sh, pg("table_id")), bool(pg("_step")), bool(pg("ribbon") or pg("err_style") == "ribbon")
    nx = None
    if pg("x_mode") != "categorical" and cats:
        try:
            nx = [float(str(c).replace("\u2212", "-")) for c in cats]
        except ValueError:
            pass
    ax_r = None
    if any(s["ya"] == "right" for s in sers):
        ax_r, dy = ax.twinx(), pg("dual_y") or {}
        ax_r.spines["top"].set_visible(False)
        ax_r.spines["right"].set(visible=True, color=STYLE["sem"]["spine"])
        ax_r.tick_params(direction="out", labelsize=f["tk"])
        if ryl := pg("ylabel_right") or dy.get("ylabel"):
            ryt = _srich(ryl)
            ax_r.set_ylabel(ryt, fontsize=f["lbl"], fontfamily=_rf(ryt), linespacing=_LP)
        if rym := pg("ylim_right") or dy.get("ylim"):
            ax_r.set_ylim(rym)
    leg, nac = [], {}
    for si, s in enumerate(sers):
        tgt, yr, col, mk, ls = (ax_r if (s["ya"] == "right" and ax_r) else ax), s["vs"], s["c"], s["mk"], s["ls"]
        xs = np.asarray(([float(v) for v in s["x"]] if s["x"] is not None else (nx if nx is not None else list(range(len(yr)))))[:len(yr)], dtype=float)
        ys = np.array([np.nan if v is None else v for v in yr], dtype=float)
        leg.append({"label": s["nm"], "color": col, "marker": "" if ist else mk, "linestyle": ls, "kind": "line"})
        if ist:
            tgt.step(xs, ys, where="post", color=col, ls=ls, lw=f["lwd"], zorder=3)
            for cx in s["cen"]:
                if (cy := next((ys[k] for k in range(len(xs) - 1, -1, -1) if xs[k] <= float(cx) + 1e-9 and math.isfinite(ys[k])), None)) is not None:
                    tgt.plot([float(cx)], [cy], marker="|", markersize=6.5, color=col, ls="none", zorder=4)
        else:
            tgt.plot(xs, ys, color=col, ls=ls, lw=f["lwd"], zorder=3)
        sds, los, his = s["sds"], s["lo"], s["hi"]
        hci = any(a is not None and b is not None for a, b in zip(los, his))
        if rib or hci:
            bd = lambda bs, sg: np.array([np.nan if yr[k] is None else (float(bs[k]) if bs[k] is not None else (ys[k] + sg * sds[k] if sds[k] is not None else np.nan)) for k in range(len(ys))], dtype=float)
            ylo, yhi = bd(los, -1), bd(his, 1)
            if (ok := np.isfinite(xs) & np.isfinite(ylo) & np.isfinite(yhi)).any():
                tgt.fill_between(xs, ylo, yhi, where=ok, color=col, alpha=0.18, lw=0, zorder=2)
        ly = next((v for v in yr if v is not None), 0.0)
        for ci, (xv, yv) in enumerate(zip(xs, yr)):
            gid = f"p{pi}_pt_s{si}_i{ci}"
            bind(gid, yv, "point", row=s["rn"][ci], col=s["col"], raw=s["rws"][ci], x=xv, y=yv, sd=sds[ci], lo=los[ci], hi=his[ci], n=s["ns"][ci], agg=s["agg"][ci] or pg("agg"), ser=s["nm"])
            if yv is None:
                kx = round(float(xv), 4)
                nac[kx] = (bp := nac.get(kx, 0)) + 1
                tgt.text(xv, ly, "NA", transform=_off(tgt, 0.0, bp * 10.0), ha="center", va="center", fontsize=max(7.2, f["ann"] - 0.4), color=col, fontweight="bold", zorder=6, bbox=_HALO).set_gid(gid)
                continue
            ly = yv
            _pt(tgt, xv, yv, col, "." if ist else mk, 1.0 if ist else 4.8, gid, 0.01 if ist else 1.0)
            if not (ist or rib or hci) and sds[ci] and sds[ci] > 0:
                tgt.errorbar([xv], [yv], yerr=[sds[ci]], fmt="none", ecolor=col, elinewidth=f["lwe"], capsize=f["cap"], zorder=3)
    if nx is None and cats:
        _ticks(ax, "x", cats, f["tk"])
    if not pg("ylim") and ax.get_yscale() == "linear":
        y0, y1 = ax.get_ylim()
        ax.set_ylim(y0 - 0.04 * max(y1 - y0, 1e-6) if y0 != 0 else 0.0, y0 + (y1 - y0) * hr)
    return leg, None
'''
_T_HEATMAP = r'''
def _draw_heatmap(ax, p, pi, in_d, bds, srcs, hr):
    pg = p.get
    import matplotlib as mpl, matplotlib.ticker as mt, numpy as np
    from matplotlib import colors as mc_, patches as mp_
    from mpl_toolkits.axes_grid1 import make_axes_locatable
    f, fc, cm_m, raws = STYLE["f"], max(7.2, STYLE["f"]["ann"] - 0.3), pg("cell_meta"), pg("raws")
    if ps := _psrc(p, in_d, srcs):
        dc, hdr, recs, sf, sh, na = ps
        idc = dc.get("x") or (hdr[0] if hdr else "")
        cols, rows = list(dc.get("value_cols") or [h for h in hdr if h != idc]), [_gt(rw, idc) for _, rw in recs]
        prs = [[_gc(rw, vc, na) for vc in cols] for _, rw in recs]
        mat, raws, cm_m = [[None if t[2] else _df(t[0]) for t in cs] for cs in prs], [[t[4] for t in cs] for cs in prs], [[(rn, vc) for vc in cols] for rn, _ in recs]
    else:
        sf, sh, _ = _meta(p)
        rows, cols = list(pg("rows") or pg("y_labels") or ()), list(pg("cols") or pg("x_labels") or pg("categories") or ())
        mat = [[_flt(v) for v in rw] for rw in (pg("matrix") or pg("values") or ())]
    bind, nr, nc = _mk_bind(bds, pi, sf, sh, pg("table_id")), len(mat), len(mat[0]) if mat else 0
    arr = np.array([[np.nan if v is None else v for v in rw] for rw in mat], dtype=float) if nr and nc else np.zeros((1, 1))
    va = arr[np.isfinite(arr)]
    neg, amx = bool(va.size and va.min() < 0 < va.max()), float(np.nanmax(np.abs(va))) if va.size else 1.0
    cm = mpl.colormaps.get_cmap(pg("cmap") or ("RdBu_r" if neg or pg("diverging") else "viridis")).copy()
    cm.set_bad("#E5E7EB")
    lo = float(p["vmin"]) if pg("vmin") is not None else (-amx if neg else (float(va.min()) if va.size else 0.0))
    hi = max(lo + 1e-6, float(p["vmax"]) if pg("vmax") is not None else (amx if neg else (float(va.max()) if va.size else 1.0)))
    norm = mc_.TwoSlopeNorm(0.0, vmin=lo, vmax=hi) if neg and lo < 0 < hi else mc_.Normalize(lo, hi)
    qm = ax.pcolormesh(np.ma.masked_invalid(arr), cmap=cm, norm=norm, edgecolors="white", lw=0.6, shading="flat", zorder=2)
    qm.set_rasterized(False)
    fsc = re.sub(r"^\{:\s*|\}$|^%", "", str(pg("cell_fmt") or ".2f").strip()) or ".2f"
    try:
        format(1.0, fsc)
    except ValueError:
        fsc = ".2f"
    for r in range(nr):
        for c in range(nc):
            gid, val = f"p{pi}_cell_r{r}_c{c}", (float(arr[r, c]) if math.isfinite(arr[r, c]) else None)
            raw, (rn, sc), na_c = _at(_at(raws, r), c) or ("NA" if val is None else f"{val:{fsc}}"), _at(_at(cm_m, r), c) or (None, _at(cols, c, "")), val is None
            pa = mp_.Rectangle((c, r), 1, 1, facecolor="#E5E7EB" if na_c else "none", edgecolor="#9CA3AF" if na_c else "white", hatch="////" if na_c else None, lw=0.5, zorder=3)
            pa.set_gid(gid)
            ax.add_patch(pa)
            cv = dict(ha="center", va="center", fontsize=fc, zorder=5)
            if na_c:
                ax.text(c + 0.5, r + 0.5, "NA", color="#111827", bbox={**_HALO, "edgecolor": "#CBD5E1", "lw": 0.5}, **cv)
            elif pg("annotate", True):
                lb = sum(w * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4) for w, v in zip((0.2126, 0.7152, 0.0722), cm(norm(val))[:3]))
                ax.text(c + 0.5, r + 0.5, _fm(f"{val:{fsc}}"), color="#111827" if lb >= 0.197 else "#FFFFFF", **cv)
            bind(gid, val, "cell", row=rn, col=sc, raw=raw, ser=_at(rows, r, ""))
    ax.set(xlim=(0, nc), ylim=(nr, 0))
    _ticks(ax, "x", cols, f["tk"], 0.5)
    _ticks(ax, "y", rows, f["tk"], 0.5)
    for sp in ax.spines.values():
        sp.set(visible=True, linewidth=0.6)
    cax = make_axes_locatable(ax).append_axes("right", size="4.2%", pad="3.5%")
    cb = ax.figure.colorbar(qm, cax=cax, format=mt.FuncFormatter(lambda v, _p=None: "0" if abs(v) < 1e-12 else _fm(f"{v:.3g}")))
    for a in (getattr(cb, "solids", None), *cax.collections, *cax.patches):
        if a is not None:
            a.set_rasterized(False)
    cb.outline.set(linewidth=0.5, edgecolor="#6B7280")
    cb.ax.tick_params(labelsize=max(7.2, f["tk"] - 0.5), length=2.5, width=0.5)
    if pg("cbar_label"):
        cbt = _srich(p["cbar_label"])
        cb.set_label(cbt, fontsize=max(7.2, f["tk"] - 0.2), labelpad=4.0, fontfamily=_rf(cbt))
    return [], None
'''
_T_SCATTER = r'''
def _draw_scatter(ax, p, pi, in_d, bds, srcs, hr):
    pg = p.get
    f = STYLE["f"]
    if ps := _psrc(p, in_d, srcs):
        dc, _, recs, sf, sh, na = ps
        dg = dc.get
        xc, yc, sc, lc = dg("x"), dg("y"), dg("series") or dg("group"), dg("label")
        grps = {}
        for rn, rw in recs:
            xv, _, xm, _, _ = _gc(rw, xc, na)
            yv, _, ym, _, yrs = _gc(rw, yc, na)
            if not xm and not ym and xv is not None and yv is not None:
                sk = _gt(rw, sc) if sc else "Data"
                g = grps.setdefault(sk, {"name": sk, "x": [], "y": [], "labels": [], "rows": [], "raws": [], "source_col": yc})
                for k, v in zip("x y labels rows raws".split(), (_df(xv), _df(yv), _gt(rw, lc) if lc else "", rn, yrs)):
                    g[k].append(v)
        rs = [grps[k] for k in (dg("order_series") or grps) if k in grps]
    else:
        sf, sh, yc = _meta(p)
        rs = list(pg("series") or ([{"name": "Data", "x": p["x"], "y": pg("y") or (), "labels": pg("labels") or (), "rows": pg("rows") or ()}] if pg("x") is not None else ()))
    bind, iv, dols = _mk_bind(bds, pi, sf, sh, pg("table_id")), bool(pg("_volc")), bool(pg("_ols"))
    fct, ptv = float(pg("fc_thresh", 1.0)), -math.log10(max(float(pg("p_thresh", 0.05)), 1e-300))
    ax_x, ax_y, hits, call = [], [], [], set(pg("callouts") or pg("highlight") or ())
    leg = [{"label": lb, "color": c, "marker": "o", "kind": "scatter"} for lb, c in (("Up", "#D55E00"), ("Down", "#0072B2"), ("NS", "#94A3B8"))] if iv else []
    if iv:
        for fn, vl in ((ax.axvline, fct), (ax.axvline, -fct), (ax.axhline, ptv)):
            fn(vl, color="#9CA3AF", lw=0.8, ls="--", zorder=1)
    vc = lambda x, y, d: ("#D55E00" if (x >= fct and y >= ptv) else ("#0072B2" if (x <= -fct and y >= ptv) else "#94A3B8")) if iv else d
    tot = sum(len(s.get("x") or ()) for s in rs)
    for si, s in enumerate(rs):
        sg = s.get
        xs, ys, nm = [float(v) for v in (sg("x") or ())], [float(v) for v in (sg("y") or ())], str(sg("name") or f"G{si + 1}")
        col, mk, scol = _scol(nm, si, sg("color")), sg("marker") or _MK[si % len(_MK)], sg("source_col") or yc
        lbs, rns, rws = sg("labels") or (), sg("rows") or sg("source_rows") or (), sg("raws") or ()
        ax_x.extend(xs)
        ax_y.extend(ys)
        leg.append({"label": nm, "color": col, "marker": mk, "kind": "scatter"}) if (not iv and (len(rs) > 1 or pg("show_legend"))) else None
        if tot > 250:
            ax.scatter(xs, ys, c=[vc(x, y, col) for x, y in zip(xs, ys)], marker=mk, s=22, alpha=0.82, edgecolors="white", linewidths=0.4, zorder=3).set_rasterized(False)
        for ci, (xv, yv) in enumerate(zip(xs, ys)):
            if tot <= 250:
                gid = f"p{pi}_pt_s{si}_i{ci}"
                _pt(ax, xv, yv, vc(xv, yv, col), mk, 4.8, gid)
                bind(gid, yv, "point", row=_at(rns, ci), col=scol, raw=_at(rws, ci, str(yv)), x=xv, y=yv, ser=nm)
            if iv and (lb := _at(lbs, ci, "")) and (lb in call or (abs(xv) >= fct and yv >= ptv)):
                hits.append((abs(xv) * yv, xv, yv, lb))
    for _, xv, yv, lb in (sorted(hits, key=lambda t: (-int(t[3] in call), -t[0]))[:int(pg("top_n", 6))] if iv else ()):
        _ann_stack(ax, xv, yv, [lb], max(7.2, f["ann"] - 0.3))
    ols_n = None
    if dols and len(ax_x) >= 3 and (st := _ols(ax_x, ax_y)):
        fc = STYLE["sem"]["primary"]
        ax.fill_between(st["xg"], st["lo"], st["hi"], color=fc, alpha=0.16, lw=0, zorder=2)
        ax.plot(st["xg"], st["yh"], color=fc, lw=1.4, zorder=3)
        sl, ic, rv = st["slope"], st["intercept"], st["r"]
        sgn = "+" if ic >= 0 else "\u2212"
        ols_n = f"{_fm(f'*y* = {sl:.3g}*x* {sgn} {abs(ic):.3g}')}\n*r* = {_fm(f'{rv:.3f}')}, *R*^{{2}} = {st['r2']:.3f}\n{_fp(st['p'], True)}, *n* = {st['n']}"
    return leg, ols_n
'''
_T_BOXV = r'''
def _draw_boxv(ax, p, pi, in_d, bds, srcs, hr):
    pg = p.get
    import numpy as np
    f, iv, rng = STYLE["f"], p["_ptype"] == "violin", np.random.default_rng(0)
    if ps := _psrc(p, in_d, srcs):
        dc, _, recs, sf, sh, na = ps
        dg = dc.get
        xc, yc = dg("x") or dg("category"), dg("y") or dg("value")
        cats = list(dg("order_x") or dict.fromkeys(_gt(rw, xc) for _, rw in recs))
        gs = [{"name": ck, "values": [x[1] for x in ok], "rows": [x[0] for x in ok], "raws": [x[2] for x in ok], "source_col": yc}
              for ck in cats for ok in ([(rn, _df(vd), rs) for rn, rw in recs if _gt(rw, xc) == ck for vd, _, im, _, rs in (_gc(rw, yc, na),) if not im and vd is not None],)]
    else:
        sf, sh, yc = _meta(p)
        gs = list(pg("groups") or pg("series") or ())
    bind, tops, allv, names, ns_l = _mk_bind(bds, pi, sf, sh, pg("table_id")), {}, [], [], []
    for gi, g in enumerate(gs):
        gg = g.get
        nm, vs = str(gg("name") or gg("label") or f"G{gi + 1}"), [fv for v in (gg("values") or ()) if (fv := _flt(v)) is not None]
        names.append(nm)
        ns_l.append(len(vs))
        if not vs:
            continue
        col, gcol, rns, rws = _scol(nm, gi, gg("color")), gg("source_col") or yc, gg("rows") or gg("source_rows") or (), gg("raws") or ()
        allv.extend(vs)
        tops[float(gi)] = max(vs)
        if iv:
            vp = ax.violinplot([vs], positions=[gi], widths=0.62, showmedians=True, showextrema=False)
            for b in vp["bodies"]:
                b.set(facecolor=col, edgecolor=col, alpha=0.28, lw=1.0)
            vp["cmedians"].set(color="#111827", lw=1.5)
            ax.plot([gi, gi], np.percentile(vs, [25, 75]), color=col, lw=3.2, zorder=3)
        else:
            bp = ax.boxplot([vs], positions=[gi], widths=0.52, patch_artist=True, showfliers=False)
            bp["boxes"][0].set(facecolor=col, alpha=0.28, edgecolor=col, lw=1.1)
            for it in (*bp["whiskers"], *bp["caps"]):
                it.set(color=col, lw=1.0)
            bp["medians"][0].set(color="#111827", lw=1.5)
        for ri, (xj, yv) in enumerate(zip(gi + rng.uniform(-0.14, 0.14, len(vs)), vs)):
            gid = f"p{pi}_{'v' if iv else 'b'}_g{gi}_r{ri}"
            _pt(ax, xj, yv, col, "o", 4.0, gid)
            bind(gid, yv, "point", row=_at(rns, ri), col=gcol, raw=_at(rws, ri, str(yv)), x=float(gi), y=yv, ser=nm)
    _ticks(ax, "x", [f"{nm}\n(*n* = {nv})" if pg("show_n", True) else nm for nm, nv in zip(names, ns_l)], f["tk"])
    if pg("ylim"):
        ax.set_ylim(p["ylim"])
    elif allv:
        lo, hi = min(allv), max(allv)
        sp = max(hi - lo, 1e-6)
        ax.set_ylim(lo - 0.08 * sp, lo + (hi - lo) * hr + 0.04 * sp)
    _brackets(ax, p, {nm: float(i) for i, nm in enumerate(names)}, tops, f["ann"]) if (pg("sig_brackets") and "_brackets" in globals()) else None
    return [], None
'''
_T_FOREST = r'''
def _draw_forest(ax, p, pi, in_d, bds, srcs, hr):
    pg = p.get
    f, col = STYLE["f"], STYLE["sem"]["primary"]
    if ps := _psrc(p, in_d, srcs):
        dc, _, recs, sf, sh, na = ps
        dg = dc.get
        lc, yc, loc, hic, pc = dg("label") or dg("x"), dg("y") or dg("value"), dg("ci_low"), dg("ci_high"), dg("p")
        its = [dict(label=_gt(rw, lc), value=None if (c := _gc(rw, yc, na))[2] else _df(c[0]), ci_low=_df(_gc(rw, loc, na)[0]) if loc else None, ci_high=_df(_gc(rw, hic, na)[0]) if hic else None, p=_pcol(rw, pc) if pc else None, row=rn, raw=c[4], col=yc) for rn, rw in recs]
    else:
        sf, sh, yc = _meta(p)
        lbs, vs = pg("labels") or pg("categories") or (), pg("values") or pg("estimates") or ()
        los, his, pvs, rns, rws = (pg(k) or () for k in "ci_lows ci_highs p_values rows raws".split())
        its = list(p["items"]) if pg("items") else [dict(label=lb, value=_at(vs, i), ci_low=_at(los, i), ci_high=_at(his, i), p=_at(pvs, i), row=_at(rns, i), raw=_at(rws, i, ""), col=yc) for i, lb in enumerate(lbs)]
    bind, rx = _mk_bind(bds, pi, sf, sh, pg("table_id")), pg("refline_x", 1.0 if pg("xscale") == "log" else 0.0)
    ax.axvline(float(rx), color="#9CA3AF", lw=0.85, ls="--", zorder=1) if (pg("refline_x") is None and rx is not None) else None
    xs = [float(rx)] if rx is not None else []
    for i, it in enumerate(its):
        if it.get("value") is None:
            continue
        val, lo, hi, gid = float(it["value"]), it.get("ci_low"), it.get("ci_high"), f"p{pi}_forest_{i}"
        xs.append(val)
        if lo is not None and hi is not None:
            lo, hi = float(lo), float(hi)
            xs.extend([lo, hi])
            ax.errorbar([val], [i], xerr=[[max(0.0, val - lo)], [max(0.0, hi - val)]], fmt="none", ecolor="#1F2937", elinewidth=1.2, capsize=3.0, zorder=3)
        _pt(ax, val, i, col, "s", 5.2, gid, 1.0)
        bind(gid, val, "point", row=it.get("row"), col=it.get("col") or it.get("source_col") or yc, raw=it.get("raw") or str(val), x=val, y=float(i), lo=lo, hi=hi, ser=it.get("label", ""))
        ct = _fm(f"{val:.2f} [{lo:.2f}, {hi:.2f}]") if (lo is not None and hi is not None) else _fm(f"{val:.2f}")
        ax.text(1.03, i, f"{ct} ({_fp(it['p'])})" if it.get("p") not in (None, "") else ct, transform=ax.get_yaxis_transform(), ha="left", va="center", fontsize=max(7.2, f["ann"] - 0.3), color="#111827", clip_on=False)
    _ticks(ax, "y", [it.get("label", "") for it in its], f["tk"])
    ax.set_ylim(len(its) - 0.5, -0.5)
    if not pg("xlim") and xs:
        lo_x, hi_x = min(xs), max(xs)
        pad = max((hi_x - lo_x) * 0.15, 0.2)
        ax.set_xlim((max(lo_x * 0.75, 1e-4), hi_x * 1.35) if ax.get_xscale() == "log" else (lo_x - pad, hi_x + pad))
    return [], None
'''
_T_EXPORT = r'''
def _style_ax(ax, p, pi):
    import matplotlib.ticker as mt
    f, pt, ih = STYLE["f"], p["_ptype"], bool(p.get("_ih"))
    _lb = str(p.get("label") or "").strip()
    pid = str(p.get("id") or (f"panel_{_lb.lower()}" if len(_lb) == 1 and _lb.isascii() and _lb.isalpha() else f"panel_{pi}"))
    ax.set_gid(pid)
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(direction="out", top=False, right=False)
    gy, gx = p.get("grid_y", pt not in ("heatmap", "forest") and not ih), p.get("grid_x", pt in ("forest", "scatter") or ih)
    if gy or gx:
        ax.set_axisbelow(True)
        ax.grid(axis="both" if (gy and gx) else ("y" if gy else "x"), color=STYLE["sem"]["grid"], lw=0.5, zorder=0)
    for fn, k in ((ax.axhline, "refline_y"), (ax.axvline, "refline_x")):
        if p.get(k) is not None:
            fn(float(p[k]), color="#9CA3AF", lw=0.8, ls="--", zorder=1)
    for k, x, y, fs, kw in (("xlabel", 0.5, -0.18, f["lbl"], {"va": "top"}), ("ylabel", -0.16, 0.5, f["lbl"], {"rot": 90}), ("title", 0.0, 1.03, f["pt"], {"ha": "left", "va": "bottom", "fw": "medium", "color": "#1F2937"})):
        if txt := p.get(k):
            ts = str(txt)
            if k == "ylabel" and "\n" not in ts and len(ts) > 26:
                ts = ts.replace(" (", "\n(", 1) if " (" in ts else ts
            elif k == "title" and "\n" not in ts and sum(1.8 if ord(ch) > 0x2E80 else 1.0 for ch in ts) > 34:
                mi = len(ts) // 2
                sp_i = ts.rfind(" ", 0, mi + 6)
                ts = (ts[:sp_i] + "\n" + ts[sp_i + 1:]) if sp_i > 6 else ts
            sg = _prich(ts)
            mix = len(sg) > 1 and any(st for _, st in sg)
            pl, st = (" " if mix else "".join(s for s, _ in sg)), ({} if mix else sg[0][1])
            gid = f"panel_{pi}_title" if k == "title" else f"p{pi}_{k}"
            a = ax.set_title(pl, pad=7, loc="left", fontsize=fs, fontweight="medium", color="#1F2937", linespacing=_LP) if k == "title" else getattr(ax, f"set_{k}")(pl, fontsize=fs, linespacing=_LP)
            if mix:
                _dtext(ax, x, y, ts, fs=fs, gid=gid, **kw)
            else:
                a.set(gid=gid, fontfamily=_rf(pl), **({"fontstyle": "italic"} if st.get("i") else {}), **({"fontweight": "bold"} if st.get("b") else {}))
    if lb := p.get("label"):
        ax.text(0.0, 1.0, str(lb), transform=_off(ax, float(p.get("label_x_pt", -26.0)), 7.0, ax.transAxes), fontsize=f["pl"], fontweight="bold", va="baseline", ha="left", clip_on=False).set_gid(f"panel_label_{pi}")
    for axo, fn, k in ((ax.xaxis, ax.set_xscale, "xscale"), (ax.yaxis, ax.set_yscale, "yscale")):
        if (sc := p.get(k)) in ("log", "symlog"):
            fn(sc)
            axo.set_major_formatter(mt.FuncFormatter(lambda v, _p=None: _flog(v)))
            axo.set_minor_formatter(mt.NullFormatter())
            if _SCI_CH.search("⁻"):
                for _tl in (ax.get_xticklabels() if k == "xscale" else ax.get_yticklabels()):
                    _tl.set_fontfamily(["DejaVu Sans", *STYLE["lat"]])
    if pt not in ("heatmap", "forest") and ax.get_yscale() == "linear" and not ih:
        ax.yaxis.set_major_locator(mt.MaxNLocator(nbins=5))
def _post_svg(svg_p, bds):
    from lxml import etree
    tree = etree.parse(str(svg_p), etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False))
    root = tree.getroot()
    ns_svg = "{http://www.w3.org/2000/svg}" if root.tag.startswith("{") else ""
    _txy = lambda tn: (float(tn.get("x")), float(tn.get("y"))) if (tn.get("x") and tn.get("y")) else ((float(m.group(1)), float(m.group(2))) if (m := re.search(r"translate\(\s*([+-]?\d*\.?\d+)[,\s]+([+-]?\d*\.?\d+)", tn.get("transform") or "")) else None)
    for g in [e for e in root.iter() if isinstance(e.tag, str) and e.tag.rsplit("}", 1)[-1] == "g" and (e.get("id") or "").startswith("rich_text_")]:
        rb = {}
        for t in g.iter():
            if isinstance(t.tag, str) and t.tag.rsplit("}", 1)[-1] == "text" and not any(abs(float(a)) > 1e-6 for a in re.findall(r"rotate\(\s*([+-]?\d*\.?\d+)", t.get("transform") or "")) and (xy := _txy(t)):
                rb.setdefault(round(xy[1] / 1.5), []).append((*xy, t))
        for its in rb.values():
            if len(its) < 2:
                continue
            its.sort(key=lambda z: z[0])
            x0, y0, f0 = its[0]
            mt = etree.Element(f"{ns_svg}text", {"{http://www.w3.org/XML/1998/namespace}space": "preserve", **({"transform": f0.get("transform")} if f0.get("transform") and not f0.get("x") else {"x": f"{x0:.4f}", "y": f"{y0:.4f}"})})
            if f0.get("style"):
                mt.set("style", re.sub(r"text-anchor\s*:[^;]+;?", "", f0.get("style")).strip() + "; text-anchor: start")
            for _, _, tn in its:
                sp = etree.SubElement(mt, f"{ns_svg}tspan", {"style": re.sub(r"text-anchor\s*:[^;]+;?", "", tn.get("style") or "").strip()} if tn.get("style") else {})
                sp.text = "".join(tn.itertext())
                if (pr_ := tn.getparent()) is not None:
                    pr_.remove(tn)
            g.append(mt)
    els, imap = [e for e in root.iter() if isinstance(e.tag, str)], {}
    for el in els:
        gid = el.get("id") or ""
        if (el.tag.endswith("}g") or el.tag == "g") and gid.startswith("rich_text_") and "__" in gid:
            gid = gid.split("__", 1)[1]
            el.set("id", gid)
        if gid:
            imap.setdefault(gid, el)
    dom_ok, recs = 0, []
    ak = "mark_id mapping_id source_file source_sheet source_row source_col raw value x y sd series_id table_id".split()
    for b in bds:
        sid = str(b.get("svg_id") or "")
        if (e := imap.get(sid)) is not None:
            dom_ok += 1
            for k in ak:
                if (v := b.get(k) or (sid if k == "mapping_id" else None)) not in (None, ""):
                    e.set("data-" + k.replace("_", "-"), str(v))
            if b.get("source_rows"):
                e.set("data-source-rows", ",".join(map(str, b["source_rows"][:200])))
        recs.append({**b, "dom_verified": e is not None})
    cnt = dict.fromkeys(("layer-legend", "layer-axes", "layer-labels", "layer-data"), 0)
    lp = (("layer-legend", ("legend_", "legend-")), ("layer-axes", ("matplotlib.axis_", "xtick_", "ytick_", "grid_", "spine_")), ("layer-labels", ("text_", "rich_text_", "panel_label_", "fig_")))
    for el in els:
        tg, gid = el.tag.rsplit("}", 1)[-1].lower(), (el.get("id") or "").lower()
        if tg in ("g", "text") or el.get("data-mapping-id"):
            if ly := ("layer-data" if el.get("data-mapping-id") else "layer-legend" if gid == "legend" else next((nm for nm, pf in lp if gid.startswith(pf)), "layer-labels" if tg == "text" else None)):
                el.set("data-layer", ly)
                cnt[ly] += 1
    _write(svg_p, etree.tostring(tree, encoding="utf-8", xml_declaration=True))
    return recs, dom_ok, cnt
def _save_all(fig, meta, out_d, wk_d):
    import matplotlib as mpl, matplotlib.pyplot as plt
    from PIL import Image
    od, outs = Path(out_d), SPEC["outputs"]
    od.mkdir(parents=True, exist_ok=True)
    dpi, svg_p = int(outs["dpi"]), od / outs["svg"]
    pdf_p, png_p, map_p, pptx_p = (od / outs[k] if outs.get(k) else None for k in "pdf png mapping pptx".split())
    def _buf(fmt, **kw):
        b = io.BytesIO()
        fig.savefig(b, format=fmt, facecolor="white", **kw)
        return b.getvalue()
    fig.canvas.draw()
    _write(svg_p, _buf("svg", metadata={"Date": None}))
    recs, dom_ok, lcnt = _post_svg(svg_p, meta["bindings"])
    if pdf_p:
        md = {"CreationDate": None, "ModDate": None}
        try:
            raw = _buf("pdf", metadata=md)
        except Exception:
            with mpl.rc_context({"pdf.fonttype": 3}):
                raw = _buf("pdf", metadata=md)
        o = re.sub(rb"/(CreationDate|ModDate)\s*\((D:[^)]{6,32})\)", lambda m: m.group(0).replace(m.group(2), b"D:20000101000000Z"[:len(m.group(2))].ljust(len(m.group(2)), b" "), 1), raw)
        o = re.sub(rb"/ID\s*\[\s*<([0-9A-Fa-f]{16,64})>\s*<([0-9A-Fa-f]{16,64})>\s*\]", lambda m: m.group(0).replace(m.group(1), b"0" * len(m.group(1)), 1).replace(m.group(2), b"0" * len(m.group(2)), 1), o)
        _write(pdf_p, o if len(o) == len(raw) else raw)
    if png_p:
        ob = io.BytesIO()
        with Image.open(io.BytesIO(_buf("png", dpi=dpi))) as im:
            im.convert("RGB").save(ob, format="PNG", dpi=(dpi, dpi))
        _write(png_p, ob.getvalue())
    plt.close(fig)
    res = {"svg": svg_p.name, "svg_sha256": _sha256(svg_p), "marks_count": len(recs), "dom_verified_count": dom_ok, **{k: p.name for k, p in (("pdf", pdf_p), ("png", png_p)) if p and p.is_file()}}
    if map_p:
        c2m, m2c = {}, {}
        for el in recs:
            eg = el.get
            if sid := str(eg("svg_id") or ""):
                pf = [str(el[k]) for k in ("source_file", "source_sheet") if eg(k)]
                sf = [f"col={el['source_col']}"] if eg("source_col") else []
                rws = list(dict.fromkeys(r for r in [eg("source_row"), *(eg("source_rows") or ())] if r is not None))
                el["source_refs"] = [":".join([*pf, f"row={r}", *sf]) for r in rws] or ([":".join([*pf, *sf])] if (pf or sf) else [])
                for rf in el["source_refs"]:
                    c2m.setdefault(rf, []).append(sid) if sid not in c2m.get(rf, ()) else None
                    m2c.setdefault(sid, []).append(rf) if rf not in m2c.get(sid, ()) else None
        _wjson(map_p, {"schema_version": "3.0", "svg_file": svg_p.name, "svg_sha256": res["svg_sha256"], "sources": meta["sources"], "binding_count": len(recs), "dom_verified_count": dom_ok, "marks": recs, "elements": recs, "cell_to_marks": c2m, "mark_to_cells": m2c, "scales": meta["scales"], "legend_entries": meta["legend_entries"], "metadata": {"semantic_layers": lcnt}})
        res["mapping"] = map_p.name
    if pptx_p and png_p and png_p.is_file() and "build_pptx" in globals():
        build_pptx(png_p, pptx_p, SPEC.get("pptx_meta") or {"title": SPEC.get("title", "")}, wk_d)
        res["pptx"] = pptx_p.name
    return res
'''
_T_PPTX = r'''
def build_pptx(png_p, pptx_p, pm, wk_d=None):
    import zipfile
    from PIL import Image
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE as MS
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN as PA
    from pptx.util import Inches as I, Pt as P
    rgb, sem, lat, pm = (lambda h: RGBColor.from_string(h.lstrip("#"))), STYLE["sem"], STYLE["lat"][0], pm or {}
    g = lambda k: str(pm.get(k) or "").strip()
    tk = pm.get("takeaways") or ()
    pls = [s for x in (tk if isinstance(tk, (list, tuple)) else str(tk).split("|")) if (s := str(x).strip())][:5]
    hw, x0, prs = 11.9, 0.716, Presentation()
    prs.slide_width, prs.slide_height = I(13.333), I(7.5)
    sl = prs.slides.add_slide(prs.slide_layouts[6])
    def box(x, y, w, h, tx="", bg="", ln="", rnd=0, sz=9, fg="111827", bd=0, al=0):
        sh = sl.shapes.add_shape(MS.ROUNDED_RECTANGLE if rnd else MS.RECTANGLE, I(x), I(y), I(w), I(h)) if bg else sl.shapes.add_textbox(I(x), I(y), I(w), I(max(0.18, h)))
        tf = sh.text_frame
        if bg:
            sh.fill.solid()
            sh.fill.fore_color.rgb = rgb(bg)
            (setattr(sh.line.color, "rgb", rgb(ln)), setattr(sh.line, "width", P(0.7))) if ln else sh.line.fill.background()
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        if tx:
            tf.word_wrap = True
            p0 = tf.paragraphs[0]
            p0.alignment = (PA.LEFT, PA.CENTER, PA.RIGHT)[al]
            r = p0.add_run()
            rf = r.font
            r.text, rf.size, rf.bold, rf.color.rgb, rf.name = tx, P(sz), bool(bd), rgb(fg), lat
    box(0, 0, 13.333, 7.5, bg="F8FAFC")
    box(x0, 0, hw, 0.06, bg=sem["accent_bar"])
    cy = 0.20
    for k, hb, sz, fg in (("kicker", 0.20, 8.5, sem["accent_bar"]), ("title", 0.42, 16.5, sem["text"])):
        if v := g(k):
            box(x0, cy, hw, hb, v, sz=sz, fg=fg, bd=1)
            cy += hb + 0.02
    if pls:
        pw, ph = (hw - 0.1 * (len(pls) - 1)) / len(pls), 0.44 if any(len(s) > 26 for s in pls) else 0.30
        for i, s in enumerate(pls):
            box(x0 + i * (pw + 0.1), cy + 0.06, pw, ph, s, "EEF2F7", "CBD5E1", 1, 8, "1E293B", 1, 1)
        cy += ph + 0.16
    cp, sn, snum = g("caption"), g("source_note"), g("slide_num")
    fy, ch = (7.16 if (sn or snum) else 7.34), (0.46 if cp else 0.0)
    cb = max(2.2, fy - cy - ch - 0.16)
    box(x0, cy, hw, cb, bg="FFFFFF", ln=sem["card_border"])
    with Image.open(png_p) as im:
        asp = im.size[0] / max(im.size[1], 1)
    mw, mh = hw - 0.24, cb - 0.22
    dw, dh = (mw, mw / asp) if mw / asp <= mh else (mh * asp, mh)
    sl.shapes.add_picture(str(png_p), I(x0 + (hw - dw) / 2), I(cy + (cb - dh) / 2), width=I(dw), height=I(dh))
    for x, y, w, h, tx, sz, fg, al in ((x0, cy + cb + 0.08, hw, ch, cp, 9, sem["subtext"], 0), (x0, fy, hw - 1, 0.22, sn, 7.5, sem["control"], 0), (x0 + hw - 0.9, fy, 0.9, 0.22, snum, 7.5, sem["control"], 2)):
        if tx:
            box(x, y, w, h, tx, sz=sz, fg=fg, al=al)
    if nt := g("notes"):
        sl.notes_slide.notes_text_frame.text = nt
    rb, ob = io.BytesIO(), io.BytesIO()
    prs.save(rb)
    rb.seek(0)
    ts = ' xsi:type="dcterms:W3CDTF">2000-01-01T00:00:00Z'
    core = f'<?xml version="1.0" encoding="UTF-8"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dcterms:created{ts}</dcterms:created><dcterms:modified{ts}</dcterms:modified></cp:coreProperties>'.encode()
    with zipfile.ZipFile(rb) as zin, zipfile.ZipFile(ob, "w", zipfile.ZIP_DEFLATED) as zo:
        for nm in sorted(set(zin.namelist())):
            zi = zipfile.ZipInfo(nm, (1980, 1, 1, 0, 0, 0))
            zi.compress_type, zi.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            zo.writestr(zi, core if nm == "docProps/core.xml" else zin.read(nm))
    _write(pptx_p, ob.getvalue())
    if wk_d:
        import shutil, subprocess
        if lo := (shutil.which("soffice") or shutil.which("libreoffice")):
            try:
                with tempfile.TemporaryDirectory() as td:
                    subprocess.run([lo, "--headless", "--convert-to", "png", "--outdir", td, str(pptx_p)], capture_output=True, timeout=35)
                    if (c := Path(td) / f"{Path(pptx_p).stem}.png").is_file():
                        _write(Path(wk_d) / "pptx_preview.png", c.read_bytes())
            except Exception:
                pass
'''
_T_MAIN = r'''
def build_figure(lo, in_d, wk_d, out_d):
    import matplotlib
    matplotlib.use("Agg")
    warnings.filterwarnings("ignore", message=r"Glyph .* missing from font")
    import matplotlib as mpl, matplotlib.pyplot as plt
    from matplotlib import font_manager as fm, gridspec as mg, lines as ml_, patches as mp_
    if wk_d:
        wd = Path(wk_d)
        fi = _rjson(wd / "env_probe.json").get("fonts", {})
        for fp in [*(wd / ".mpl_fonts").glob("*.[ot]tf"), *(Path(fi[k]) for k in ("extracted_cjk_otf", "extracted_cjk_ttf", "cjk_ttf_path") if fi.get(k))]:
            if fp.is_file():
                try:
                    fm.fontManager.addfont(str(fp))
                except Exception:
                    pass
    f, sp, tx = STYLE["f"], STYLE["sem"]["spine"], STYLE["sem"]["text"]
    mpl.rcParams.update({"svg.fonttype": "none", "svg.hashsalt": "source-value-charts-v3", "pdf.fonttype": 42, "text.parse_math": False, "font.sans-serif": list(dict.fromkeys([*STYLE["fc"], "DejaVu Sans"])), "font.size": f["lbl"], "axes.titlesize": f["pt"], "axes.labelsize": f["lbl"], "axes.labelpad": 6.5 if STYLE["cjk"] else 4.8, "axes.linewidth": f["lwa"], "legend.fontsize": f["leg"], "hatch.linewidth": 0.5, **dict.fromkeys(("axes.edgecolor", "xtick.color", "ytick.color"), sp), **dict.fromkeys(("axes.labelcolor", "text.color"), tx), **dict.fromkeys(("xtick.labelsize", "ytick.labelsize"), f["tk"])})
    fig = plt.figure(figsize=(lo["figsize_mm"][0] / 25.4, lo["figsize_mm"][1] / 25.4))
    grid, (nr, nc, spans) = SPEC["grid"], lo["gs"]
    gs = mg.GridSpec(nr, nc, figure=fig, **{k: lo[k] for k in "left right top bottom wspace hspace".split()}, **{k: grid[k] for k in ("width_ratios", "height_ratios") if grid.get(k)})
    bds, aleg, scales, srcs, axl, gd = [], [], {}, [], [], globals()
    gd["_WKD"], gd["_OUTD"] = wk_d, out_d
    for pi, rpan in enumerate(SPEC["panels"]):
        pan = dict(rpan)
        if not pan.get("source_file") and SPEC.get("source_file"):
            pan["source_file"] = SPEC["source_file"]
        if pan.get("from_json") and "_fsrc" in gd and (fj := _fsrc(pan["from_json"], in_d, wk_d, out_d)).is_file():
            ld = _rjson(fj)
            ld = ld.get(pan["from_json_key"], ld) if (pan.get("from_json_key") and isinstance(ld, dict)) else ld
            pan = {**ld, **pan} if isinstance(ld, dict) else pan
            srcs.append({"source_file": str(pan["from_json"]), "sha256": _sha256(fj), "sheet": None})
        if (isf := pan.get("source_file")) and not (pan.get("data") or {}).get("source") and "_fsrc" in gd:
            _sfp = _fsrc(isf, in_d, wk_d, out_d)
            if _sfp.is_file():
                srcs.append({"source_file": str(isf).replace("\\", "/"), "sha256": _sha256(_sfp), "sheet": pan.get("source_sheet") or pan.get("sheet") or None})
        r0, r1, c0, c1, pg = *spans[pi], pan.get
        ax = fig.add_subplot(gs[r0:r1 + 1, c0:c1 + 1])
        axl.append((pi, ax, (r0, r1, c0, c1)))
        _style_ax(ax, pan, pi)
        pt = pan["_ptype"]
        fn = gd.get(f"_draw_{'boxv' if pt in ('box', 'violin') else pt}")
        if fn is None:
            raise ValueError(f"Unsupported panel.type {pan.get('type')!r}; supported: bar, line, heatmap, scatter, box, violin, forest")
        pl, on = fn(ax, pan, pi, in_d, bds, srcs, float(lo["hd"].get(str(pi), 1.18)))
        if pg("xlim"):
            ax.set_xlim(pan["xlim"])
        if pg("ylim") and pt not in ("bar", "box", "violin"):
            ax.set_ylim(pan["ylim"])
        aleg.extend(pl)
        p_note = (lo.get("wn") or {}).get(str(pi), pg("note"))
        if nt := "\n".join(x for x in (p_note, on) if x):
            loc = lo["np"].get(str(pi), pg("note_loc") or "upper_left")
            nx, ny, ha, va = (0.99, 1.03, "right", "bottom") if loc == "outside_top" else (0.04 if "left" in loc else 0.96, 0.95 if "upper" in loc else 0.05, "left" if "left" in loc else "right", "top" if "upper" in loc else "bottom")
            _dtext(ax, nx, ny, nt, fs=max(6.8, f["ann"] - 0.8), ha=ha, va=va, color="#1F2937", bbox={"boxstyle": "round,pad=0.24", "facecolor": "#FFFFFF", "alpha": 0.94, "edgecolor": "#CBD5E1", "lw": 0.6}, zorder=7)
        scales[f"panel_{pi}"] = {"type": pt, "xlim": [round(float(v), 6) for v in ax.get_xlim()], "ylim": [round(float(v), 6) for v in ax.get_ylim()], "xscale": ax.get_xscale(), "yscale": ax.get_yscale()}
    wt, wsub = lo.get("wt") or SPEC.get("title") or "", lo.get("wsub") or SPEC.get("subtitle") or ""
    sup = _dtext(fig, 0.5, lo["sy"], wt, fs=f["sup"], fw="bold", gid="fig_suptitle") if wt else None
    sub = _dtext(fig, 0.5, lo["suby"], wsub, fs=f["sub"], color="#4B5563", gid="fig_subtitle") if wsub else None
    lcfg, seen, hs, cleg, leg_art = SPEC["legend"], set(), [], [], None
    for it in (lcfg.get("items") or aleg):
        ig = it.get
        if (lb := str(ig("label") or "").strip()) and lb not in seen:
            seen.add(lb)
            kd = str(ig("kind") or "bar")
            d = {"label": lb, "color": str(ig("color") or "#0072B2"), "kind": kd, "marker": str(ig("marker") or ""), "linestyle": str(ig("linestyle") or ("-" if kd == "line" else "none")), "hatch": str(ig("hatch") or "")}
            hs.append(mp_.Patch(facecolor=d["color"], edgecolor="#1F2937", lw=0.6, hatch=d["hatch"], label=lb) if kd == "bar" else ml_.Line2D([0], [0], marker=d["marker"] or ("o" if kd == "scatter" else None), color="none" if kd == "scatter" else d["color"], markerfacecolor=d["color"], markeredgecolor="white", ls=d["linestyle"], lw=1.5, markersize=5.2, label=lb))
            cleg.append(d)
    if hs and lcfg["mode"] != "none":
        nc_l, in_p = int(lcfg.get("ncol") or min(len(hs), 4)), lcfg["mode"] == "panel" and bool(axl)
        leg_art = axl[0][1].legend(handles=hs, frameon=False, fontsize=f["leg"], loc=lcfg.get("loc", "best"), ncol=min(nc_l, 2)) if in_p else fig.legend(handles=hs, loc="center", bbox_to_anchor=(0.5, lo["legend_y"] if lcfg["mode"] != "top" else lo["top"] + 0.03), ncol=nc_l, frameon=False, fontsize=f["leg"], columnspacing=1.2, handletextpad=0.5)
        leg_art.set_gid("legend_panel_0" if in_p else "legend")
    fnt = lo.get("wfn") or SPEC.get("footnote") or ""
    fn_art = _dtext(fig, 0.02, lo["footnote_y"], fnt, fs=max(7.0, f["fn"]), ha="left", va="bottom", color="#4B5563", gid="fig_footnote") if fnt else None
    dsrc = list({(sr.get("source_file"), sr.get("sheet")): sr for sr in srcs if sr.get("source_file")}.values())
    return fig, {"axes": axl, "sup": sup, "sub": sub, "fn": fn_art, "leg": leg_art, "bindings": bds, "scales": scales, "legend_entries": cleg, "sources": dsrc}
def main():
    for s in (sys.stdout, sys.stderr):
        hasattr(s, "reconfigure") and s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    for fl, ev in (("--input-dir", "INPUT_DIR"), ("--work-dir", "WORK_DIR"), ("--output-dir", "OUTPUT_DIR"), ("--skill-root", "SKILL_ROOT")):
        ap.add_argument(fl, default=os.environ.get(ev, "" if ev == "SKILL_ROOT" else "."))
    a = ap.parse_args()
    fig, meta = build_figure(LAYOUT, a.input_dir, a.work_dir, a.output_dir)
    print(json.dumps({"status": "ok", **_save_all(fig, meta, a.output_dir, a.work_dir)}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
'''

_PT_MAP = {a: k for k, s in (("bar", "hbar horizontal_bar grouped_bar stacked_bar bars"), ("line", "lines dose_response time_course km survival"), ("heatmap", "matrix"), ("scatter", "volcano ols"), ("box", "boxplot"), ("violin", "violinplot"), ("forest", "forestplot")) for a in s.split()}
def _has_cjk(o):
    return bool(_CJK_RE.search(json.dumps(o, ensure_ascii=False)))
def _rjson(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig")) if (p and Path(p).is_file()) else {}
    except Exception:
        return {}
def _wrap_fn(text, max_pt, fs=7.0):
    if not text:
        return ""
    lim, out, tw = max(24.0, (max_pt / max(fs, 5.0)) * 1.02), [], (lambda s: sum(1.04 if ord(c) > 0x2E80 else 0.56 for c in s))
    for para in str(text).splitlines():
        cur, cw = [], 0.0
        for tok in re.findall(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]|[^\s\u4e00-\u9fff]+|\s+", para):
            w = tw(tok)
            if cur and cw + w > lim and tok.strip():
                out.append("".join(cur).rstrip())
                cur, cw = ([tok.lstrip()], tw(tok.lstrip())) if tok.strip() else ([], 0.0)
            else:
                cur.append(tok)
                cw += w
        out.append("".join(cur).rstrip())
    return "\n".join(out)
def _resolve_spec(raw, in_d, wk_d, out_d):
    spec = json.loads(json.dumps(raw))
    spec.setdefault("title", spec.pop("suptitle", ""))
    spec.setdefault("footnote", spec.get("source_note", ""))
    ps_ = list(spec.get("panels") or ())
    if not ps_:
        raise ValueError("chart_spec.json requires non-empty 'panels'")
    rp = [spec]
    for p in ps_:
        t0 = str(p.get("type") or "bar").lower()
        p.update(_ptype=_PT_MAP.get(t0, t0), _ih=str(p.get("orientation", "v")).lower().startswith("h") or t0 in ("hbar", "horizontal_bar"), _stk=bool(p.get("stacked") or t0 == "stacked_bar"), _step=bool(p.get("step") or t0 in ("km", "survival")), _volc=bool(p.get("volcano") or t0 == "volcano"), _ols=bool(p.get("ols") or t0 == "ols"))
        for d, a in (("xlabel", "x_label"), ("ylabel", "y_label"), ("label", "panel_label"), ("xscale", "x_scale"), ("yscale", "y_scale"), ("refline_y", "hline"), ("refline_x", "vline")):
            if d not in p and p.get(a) is not None:
                p[d] = p[a]
        if fj := p.get("from_json"):
            ld = _rjson(_fsrc(fj, in_d, wk_d, out_d))
            ld = ld.get(p["from_json_key"], ld) if (p.get("from_json_key") and isinstance(ld, dict)) else ld
            if isinstance(ld, dict) and ld:
                rp.append(ld)
            p["from_json"] = Path(str(fj)).name if Path(str(fj)).is_absolute() else fj
        dc = p.get("data") or {}
        if (src := dc.get("source") or p.get("source")) and _fsrc(src, in_d, wk_d, out_d).is_file():
            try:
                rp.append(_load_src(src, in_d, str(dc.get("sheet") or p.get("source_sheet") or ""))[1][:30])
            except Exception:
                pass
    lr = spec.get("legend")
    spec["legend"] = {**lr, "mode": str(lr.get("mode", "bottom")).lower()} if isinstance(lr, dict) else {"mode": "none" if lr is False else str(lr or "bottom").lower()}
    grid = dict(spec.get("grid") or {})
    if mat := grid.get("layout"):
        nr, nc, sd = len(mat), len(mat[0]), {}
        for r, rw in enumerate(mat):
            for c, pid in enumerate(rw):
                if pid is not None and pid >= 0:
                    s = sd.setdefault(pid, [r, r, c, c])
                    s[:] = [min(s[0], r), max(s[1], r), min(s[2], c), max(s[3], c)]
        spans = [sd.get(i, [0, 0, 0, 0]) for i in range(len(ps_))]
    else:
        n = len(ps_)
        nr = int(grid.setdefault("nrows", 1 if n <= 3 else math.ceil(n / 2)))
        nc = int(grid.setdefault("ncols", n if n <= 3 else max(1, math.ceil(n / max(1, nr)))))
        spans = [[i // nc, i // nc, i % nc, i % nc] for i in range(n)]
    spec["grid"] = grid
    db = _rjson(Path(__file__).resolve().parent.parent / "references" / "journal_styles.json")
    ps, s0 = db.get("presets") or {}, str(spec.get("style") or "nature_double").strip()
    sk = _ALIASES.get(s0, _ALIASES.get(s0.lower(), s0))
    sk = f"{sk}_col" if sk not in ps and f"{sk}_col" in ps else sk
    pr = ps.get(sk) or ps.get("nature_double") or {}
    g_ = pr.get
    pal = list((db.get("palettes") or {}).get(g_("palette", "okabe_ito")) or ("#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9"))
    sem = {**_DEF_SEM, **(db.get("semantic") or {})}
    ep = _rjson(Path(wk_d) / "env_probe.json" if wk_d else None).get("fonts") or {}
    cjk = bool(spec["cjk"]) if spec.get("cjk") is not None else bool(g_("cjk_preferred") or _has_cjk(rp) or ep.get("needs_cjk"))
    fp, av = db.get("font_priority") or {}, set()
    try:
        from matplotlib import font_manager as fm
        av = {f.name for f in fm.fontManager.ttflist}
    except Exception:
        pass
    flt = lambda seq: ([f for f in seq if f in av] if av else list(seq))
    lat = list(dict.fromkeys([*flt(ep.get("font_fallback_chain_latin") or fp.get("latin") or ["Arial", "DejaVu Sans"])[:3], "DejaVu Sans"]))
    fc = list(dict.fromkeys([*flt(ep.get("font_fallback_chain_cjk") or fp.get("cjk") or ["WenQuanYi Micro Hei", "Noto Sans CJK SC", "Microsoft YaHei", "SimHei"])[:3], *lat]))[:5] if cjk else lat
    fm_ = {k: float(g_(f"font_size_{pk}", dv)) for k, pk, dv in _PR_FS} | {k: float(g_(pk, dv)) for k, pk, dv in _PR_EX}
    ro = dict(spec.get("outputs") or {})
    rg = ro.get
    on = lambda k, d, rq=0: None if (not rq and rg(k) is False) else ((d if rq else None) if Path(v := str(rg(k) if rg(k) not in (None, True) else d)).name.lower() == "result.json" else v)
    px = on("pptx", "slides.pptx") if (rg("pptx") or (rg("pptx") is None and spec.get("pptx_meta"))) else None
    spec["outputs"] = {k: on(k, d, r) for k, d, r in (("svg", "figure.svg", 1), ("pdf", "figure.pdf", 0), ("png", "figure.png", 0), ("mapping", "element_mapping.json", 0), ("script", "build_figure.py", 1))} | {"pptx": px, "dpi": int(rg("dpi") or fm_["dpi"])}
    if sz := (spec.get("figsize_mm") or spec.get("size_mm")):
        fmm, lk = [float(v) for v in sz], True
    else:
        wm, hm = max(float(g_("width_mm", 180.0)), 180.0 if nc >= 2 else 0.0), float(g_("default_height_mm", 95.0))
        hm = max(hm, 102.0) if (nr == 1 and nc >= 2) else (min(float(g_("max_height_mm", 225.0)), max(148.0, 68.0 * nr + 28.0)) if nr >= 2 else hm)
        fmm, lk = [round(wm, 1), round(hm + (8.0 if spec.get("footnote") else 0.0), 1)], False
    hr = bool(_RICH_RE.search(json.dumps(rp, ensure_ascii=False))) or any(p.get("_ols") or p.get("sig_brackets") or (p["_ptype"] in ("box", "violin") and p.get("show_n", True)) or (p.get("data") or {}).get("p") or any(s.get("p_values") or s.get("pvals") for s in (p.get("series") or ())) for p in ps_)
    return spec, {"style": sk, "f": fm_, "pal": pal, "sem": sem, "cjk": cjk, "fc": fc, "lat": lat, "figsize_mm": fmm, "locked_size": lk, "has_rich": hr}, (nr, nc, spans)
def _emit_script(spec, scfg, layout):
    panels, pts = spec["panels"], {p["_ptype"] for p in spec["panels"]}
    srcs = [str((p.get("data") or {}).get("source") or p.get("source") or "").lower() for p in panels]
    raw, xl, js, cs = any(srcs), any(s.endswith((".xlsx", ".xlsm")) for s in srcs), any(s.endswith(".json") for s in srcs), any(s and not s.endswith((".xlsx", ".xlsm", ".json")) for s in srcs)
    imps = sorted(["argparse", "hashlib", "io", "json", "math", "os", "re", "tempfile", "warnings"] + (["csv"] if cs else []))
    sc = {k: v for k, v in scfg.items() if k not in ("locked_size", "has_rich")}
    res = lambda ns: "\n".join(f"{n} = re.compile({globals()[n].pattern!r})" for n in ns)
    gs = lambda fn: inspect.getsource(fn).rstrip()
    _pp = lambda o: pprint.pformat(o, width=96, sort_dicts=False)
    ch = [
        '"""Standalone zero-dependency Matplotlib figure script (generated by source-value-charts v3.1.0)."""',
        'import sys; sys.dont_write_bytecode = True', '',
        f'import {", ".join(imps)}', 'from pathlib import Path',
        *(('from decimal import Decimal, InvalidOperation, localcontext',) if raw else ()), '',
        f'STYLE = {_pp(sc)}', f'LAYOUT = {_pp(layout)}', f'SPEC = {_pp(spec)}',
        res(("_CJK_RE", "_CTRL_RE", "_RICH_RE")) + f"\n_NA_SET = frozenset({sorted(_NA_SET)!r})",
        gs(_sha256), gs(_write), gs(_wjson), gs(_rjson), gs(_fsrc), _T_CORE.strip(),
    ]
    if any(p.get("from_json") for p in panels) and not raw:
        ch.append(gs(_rtxt))
    if raw:
        ch.append(res("_PM_RE _PAR_RE _SCI_RE _UNIT_RE".split()) + f"\n_REV_SUP = str.maketrans('⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻', '0123456789+-')\n_T95 = {_T95!r}")
        fns = [_rtxt, _pdec, _pcell, _df, _dedup, _pcol] + ([_load_csv] if cs else []) + ([_load_xlsx] if xl else []) + ([_load_json_tbl] if js else []) + [_load_src, _agg]
        ch.extend(gs(fn) for fn in fns)
    mods = (
        (scfg.get("has_rich"), _T_RICH),
        (any(p.get(k) in ("log", "symlog") for p in panels for k in ("xscale", "yscale")), _T_LOG),
        (any(p.get("_ols") for p in panels), _T_OLS),
        (any(p.get("sig_brackets") for p in panels), _T_BRK),
        ("bar" in pts or "line" in pts, _T_PREP),
        ("bar" in pts, _T_BAR), ("line" in pts, _T_LINE), ("heatmap" in pts, _T_HEATMAP),
        ("scatter" in pts, _T_SCATTER), ("box" in pts or "violin" in pts, _T_BOXV),
        ("forest" in pts, _T_FOREST), (True, _T_EXPORT),
        (bool(spec["outputs"].get("pptx")), _T_PPTX), (True, _T_MAIN),
    )
    ch.extend(tpl.strip() for fl, tpl in mods if fl)
    return "\n\n".join(ch) + "\n"
def _empty_quad(ax, pt):
    inv, tr = ax.transAxes.inverted(), lambda x, y: inv.transform(ax.transData.transform((float(x), float(y))))
    raw = [p for ln in ax.lines if ln.get_visible() and ln.get_transform() == ax.transData for p in zip(ln.get_xdata(orig=False), ln.get_ydata(orig=False))]
    raw += [p for c in ax.collections for p in c.get_offsets()]
    raw += [(px, bb.y1) for pa in ax.patches if (bb := pa.get_bbox() if hasattr(pa, "get_bbox") else pa.get_path().get_extents(pa.get_patch_transform())).width > 0 and bb.height > 0 for px in (bb.x0, 0.5 * (bb.x0 + bb.x1), bb.x1)]
    pts = [tr(x, y) for x, y in raw if math.isfinite(float(x)) and math.isfinite(float(y))]
    qs = (("upper_left", 0.0, 0.48, 0.63, 1.0), ("upper_right", 0.52, 1.0, 0.63, 1.0), ("lower_right", 0.52, 1.0, 0.0, 0.37), ("lower_left", 0.0, 0.48, 0.0, 0.37))
    hits, best = min(((sum(1 for x, y in pts if a <= x <= b and c <= y <= d), nm) for nm, a, b, c, d in qs), key=lambda t: t[0])
    return "outside_top" if (hits > 0 and pt == "scatter") else best
def _fit_layout(spec, scfg, gs, in_d, wk_d, out_d):
    import matplotlib.pyplot as plt
    nr, nc, spans = gs
    ps_, pts, lm = spec["panels"], [p["_ptype"] for p in spec["panels"]], spec["legend"]["mode"]
    w_mm, h_mm = scfg["figsize_mm"]
    w_pt = (w_mm / 25.4) * 72.0
    wfn = _wrap_fn(spec.get("footnote") or "", w_pt * 0.94, max(7.0, scfg["f"]["fn"]))
    wt = _wrap_fn(spec.get("title") or "", w_pt * 0.90, scfg["f"]["sup"])
    wsub = _wrap_fn(spec.get("subtitle") or "", w_pt * 0.92, scfg["f"]["sub"])
    wn = {str(i): _wrap_fn(p["note"], w_pt * ((spans[i][3] - spans[i][2] + 1) / max(nc, 1)) * 0.62, 6.8) for i, p in enumerate(ps_) if p.get("note")}
    fln = len(wfn.splitlines()) if wfn else 0
    r4 = lambda v: round(float(v), 4)
    cl = lambda v, a, b: r4(min(b, max(a, float(v))))
    hd = {str(i): 1.22 for i in range(len(ps_))}
    np_ = {str(i): (p.get("note_loc") or "upper_left") for i, p in enumerate(ps_)}
    lo = {"figsize_mm": [float(w_mm), float(h_mm)], "gs": [nr, nc, spans], "wspace": 0.42, "hspace": 0.48 if nr >= 2 else 0.36, "left": 0.21 if (pts[0] in ("forest", "heatmap") or ps_[0].get("_ih")) else 0.13, "right": 0.80 if "forest" in pts else (0.90 if ("heatmap" in pts or any(p.get("dual_y") for p in ps_)) else 0.96), "top": 0.82 if (wt or wsub) else 0.92, "bottom": min(0.38, 0.20 + (0.07 if lm == "bottom" else 0.0) + 0.025 * fln), "sy": 0.955, "suby": 0.90 if len(wt.splitlines()) <= 1 else 0.875, "legend_y": 0.05 + 0.024 * fln, "footnote_y": 0.015, "wfn": wfn, "wt": wt, "wsub": wsub, "wn": wn, "hd": hd, "np": np_}
    ns = {"__name__": "_cc"}
    exec(compile(_emit_script(spec, scfg, lo), "<cc>", "exec"), ns)
    for it in range(3):
        fig, meta = ns["build_figure"](lo, str(in_d), str(wk_d), str(out_d))
        fig.canvas.draw()
        rd, fw, fh = fig.canvas.get_renderer(), float(fig.bbox.width), float(fig.bbox.height)
        bb = lambda a: ((b.x0 / fw, b.y0 / fh, b.x1 / fw, b.y1 / fh) if (a is not None and (b := (a.get_tightbbox(rd) if hasattr(a, "label") else a.get_window_extent(rd))) is not None and (b.width > 0 or b.height > 0)) else None)
        if it == 0:
            for pi, ax, _ in meta["axes"]:
                if not ps_[pi].get("note_loc"):
                    np_[str(pi)] = _empty_quad(ax, pts[pi])
        abx, mnx, mxx, ty1, by0 = {}, 1.0, 0.0, 0.0, 1.0
        for pi, ax, spn in meta["axes"]:
            pb, lt = bb(ax) or (0.1, 0.1, 0.9, 0.9), ax._left_title
            ex = [ax.xaxis, ax.yaxis, lt, ax.title, *ax.texts, *ax.artists]
            for ch in fig.axes:
                if ch is not ax and (cb := bb(ch)) and ((getattr(ch, "_colorbar", None) is not None and abs(cb[0] - pb[2]) < 0.08 and cb[3] > pb[1] and cb[1] < pb[3]) or all(abs(cb[k] - pb[k]) < 0.01 for k in (0, 1, 2))):
                    ex.extend([ch, ch.yaxis])
            bs = [pb, *(ab for a in ex if (ab := bb(a)))]
            x0, y0, x1, y1 = min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)
            abx[pi], mnx, mxx = (x0, y0, x1, y1, *spn), min(mnx, x0), max(mxx, x1)
            ty1, by0 = (max(ty1, y1) if spn[0] == 0 else ty1), (min(by0, y0) if spn[1] == nr - 1 else by0)
            skip, tbb = (f"panel_{pi}_title", f"panel_label_{pi}"), bb(lt) or bb(ax.title)
            cy_ = (tbb[1] - 0.008) if tbb else (pb[3] + 0.002)
            if pts[pi] not in ("heatmap", "forest") and any((tb := bb(a)) and tb[3] > cy_ and tb[1] < pb[3] + 0.08 and not any((gd := getattr(a, "get_gid", lambda: "")() or "") == s or gd.endswith("__" + s) for s in skip) for a in (*ax.texts, *ax.artists)):
                hd[str(pi)] = round(min(1.56, hd[str(pi)] + 0.14), 2)
        if mnx < 0.018:
            lo["left"] = cl(lo["left"] + 0.022 - mnx, 0.05, 0.36)
        if mxx > 0.982:
            lo["right"] = cl(lo["right"] - mxx + 0.978, 0.66, 0.98)
        sb, sub_b, cy = bb(meta["sup"]), bb(meta["sub"]), 0.985
        if sb:
            lo["sy"], cy = r4(lo["sy"] - max(0.0, sb[3] - 0.985) if sb[3] > 0.988 else lo["sy"]), sb[1] - 0.015
        if sub_b:
            sh = max(0.0, sub_b[3] - (sb[1] - 0.010)) if sb else 0.0
            lo["suby"], cy = r4(lo["suby"] - sh), sub_b[1] - sh - 0.015
        if ty1 > cy:
            lo["top"] = cl(lo["top"] - ty1 + cy - 0.008, 0.56, 0.95)
        fb, lb, fy = bb(meta["fn"]), bb(meta["leg"]), 0.018
        if fb:
            lo["footnote_y"], fy = r4(lo["footnote_y"] + max(0.0, 0.015 - fb[1]) if fb[1] < 0.012 else lo["footnote_y"]), fb[3] + 0.012
        if lb and lm == "bottom":
            sh = max(0.0, fy - lb[1] + 0.006)
            lo["legend_y"], fy = r4(lo["legend_y"] + sh), lb[3] + sh + 0.014
        if by0 < fy:
            lo["bottom"] = cl(lo["bottom"] + fy - by0 + 0.008, 0.10, 0.44)
        aw, ah = max(0.12, (lo["right"] - lo["left"]) / max(nc, 1)), max(0.12, (lo["top"] - lo["bottom"]) / max(nr, 1))
        for i, bi in abx.items():
            for j, bj in abx.items():
                if i != j and bi[5] >= bj[4] and bj[5] >= bi[4] and bi[7] < bj[6] and bi[2] > bj[0] - 0.014:
                    lo["wspace"] = cl(lo["wspace"] + (bi[2] - bj[0] + 0.022) / aw, 0.12, 0.88)
                if i != j and bi[7] >= bj[6] and bj[7] >= bi[6] and bi[5] < bj[4] and bj[3] > bi[1] - 0.016:
                    lo["hspace"] = cl(lo["hspace"] + (bj[3] - bi[1] + 0.024) / ah, 0.12, 0.92)
        if lo["top"] - lo["bottom"] < 0.34 and not scfg.get("locked_size"):
            lo["figsize_mm"][1], lo["bottom"], lo["top"] = round(lo["figsize_mm"][1] * 1.16, 1), cl(lo["bottom"] * 0.88, 0.16, 0.44), cl(lo["top"] + 0.04, 0.56, 0.90)
        plt.close(fig)
    return lo
def run_build(spec_path, input_dir, work_dir, output_dir, dry_run=False):
    in_d, wk_d, out_d = Path(input_dir).resolve(), Path(work_dir).resolve(), Path(output_dir).resolve()
    spec, scfg, gs = _resolve_spec(_rjson(spec_path), in_d, wk_d, out_d)
    lo = _fit_layout(spec, scfg, gs, in_d, wk_d, out_d)
    src = _emit_script(spec, scfg, lo)
    sn, sb = spec["outputs"]["script"], len(src.encode("utf-8"))
    if dry_run:
        return {"status": "dry_run", "script": sn, "script_bytes": sb, "layout": lo, "style": scfg["style"], "cjk": scfg["cjk"], "standalone_zero_skill_dep": True}
    out_d.mkdir(parents=True, exist_ok=True)
    wk_d.mkdir(parents=True, exist_ok=True)
    _write(sp := out_d / sn, src)
    si, sw_, so = map(str, (in_d, wk_d, out_d))
    env = {**os.environ, "SKILL_ROOT": "", "INPUT_DIR": si, "WORK_DIR": sw_, "OUTPUT_DIR": so, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "SOURCE_DATE_EPOCH": "946684800"}
    pr = subprocess.run([sys.executable, "-B", str(sp), "--input-dir", si, "--work-dir", sw_, "--output-dir", so, "--skill-root", ""], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    if pr.returncode:
        raise RuntimeError(f"Generated script failed (rc={pr.returncode}): {pr.stderr[-800:]}")
    cr = json.loads(lns[-1]) if (lns := [x for x in (pr.stdout or "").splitlines() if x.strip()]) else {}
    return {"status": "ok", "script": sn, "script_bytes": sb, "outputs": {k: cr[k] for k in "svg pdf png pptx mapping svg_sha256".split() if k in cr}, "layout": {k: lo[k] for k in "figsize_mm left right top bottom wspace hspace legend_y footnote_y".split()}, "marks_count": cr.get("marks_count", 0), "dom_verified_count": cr.get("dom_verified_count", 0), "standalone_zero_skill_dep": True}
def run_update_cell(a):
    in_d, spec_p, map_p = Path(a.input_dir).resolve(), Path(a.spec).resolve(), Path(a.mapping).resolve()
    if not (src_p := _fsrc(a.source_file, in_d)).is_file():
        return 2, {"status": "rejected", "reason": f"source_file_not_found: {a.source_file}"}
    sha, (_, recs, used_sh, _) = _sha256(src_p), _load_src(a.source_file, in_d, a.sheet or "")
    low, ri, cl_ = (lambda s: str(s or "").strip().lower()), int(a.source_row), str(a.source_col or "").strip().lower()
    rej = lambda r, **kw: (2, {"status": "rejected", "reason": r, "source_sha256": sha, **kw})
    if (rd := next((rw for rn, rw in recs if rn == ri), None)) is None:
        return rej(f"row_not_found: row={ri}")
    if cl_ not in {low(k) for k in rd}:
        return rej(f"col_not_found: col={a.source_col}")
    cell = _pcol(rd, a.source_col)
    av, asd, am, asdm, araw = _pcell(cell)
    craw = str(a.raw).strip()

    def cdec(s):
        if s is None or low(s) in ("null", "none", "") or low(s) in _NA_SET:
            return None, True
        if (d := _pdec(str(s).strip())) is None:
            raise ValueError(f"Non-numeric value: {s!r}")
        return d, False
    try:
        cv, cn = cdec(a.value)
        csd, csdn = cdec(a.sd) if a.sd is not None else (None, True)
    except ValueError as exc:
        return rej(str(exc))
    if craw.replace("\u2212", "-") != araw.replace("\u2212", "-") and not (isinstance(cell, (int, float)) and not isinstance(cell, bool) and _pdec(craw) == av and av is not None):
        return rej("raw_mismatch_with_source", expected_raw=araw, provided_raw=craw)
    if am and not cn:
        return rej("na_imputation_rejected", expected_raw=araw)
    tol = lambda x: max(Decimal("1e-6"), Decimal("0.001") * abs(x))
    if not am and av is not None and (cn or cv is None or abs(cv - av) > tol(av)):
        return rej("numeric_dropped_to_null" if (cn or cv is None) else "value_mismatch_with_raw_source", expected_value=float(av))
    if a.sd is not None and ((asdm and not csdn) or (asd is not None and not csdn and csd is not None and abs(csd - asd) > tol(asd))):
        return rej("sd_nr_imputation_rejected" if asdm else "sd_mismatch_with_raw_source")
    rel, sh = str(a.source_file).replace("\\", "/"), a.sheet or used_sh
    nv, nsd = (None if cn else _df(cv)), (None if csdn else _df(csd))
    same = lambda a: bool(na := str(a or "").replace("\\", "/").lstrip("./")) and (na == rel.lstrip("./") or Path(na).name == Path(rel).name)
    upd = {"raw": araw, "value": nv, **({"sd": nsd} if a.sd is not None else {})}
    mp, bef, aff = _rjson(map_p), [], []
    for el in [*(mp.get("elements") or ()), *(mp.get("marks") or ())]:
        if isinstance(el, dict) and same(el.get("source_file")) and (not sh or not el.get("source_sheet") or low(el["source_sheet"]) == low(sh)) and low(el.get("source_col")) == cl_ and ri in [int(x) for x in [el.get("source_row"), *(el.get("source_rows") or ())] if x is not None]:
            if (sid := el.get("svg_id") or el.get("mark_id")) not in aff:
                bef.append({"svg_id": sid, **{k: el.get(k) for k in ("raw", "value", "sd")}})
                aff.append(sid)
            el.update(upd)
    for se in mp.get("sources") or ():
        if isinstance(se, dict) and same(se.get("source_file")):
            se["sha256"] = sha
    _wjson(map_p, mp)
    spec, patched = _rjson(spec_p), False
    pairs = (("values", nv), ("raws", araw), *((("sds", nsd),) if a.sd is not None else ()))
    for pan in spec.get("panels") or ():
        if (pan.get("data") or {}).get("source") or pan.get("source"):
            continue
        pf, pc = pan.get("source_file"), pan.get("source_col") or ""
        for ser in [pan, *(pan.get("series") or ()), *(pan.get("groups") or ())]:
            if same(ser.get("source_file") or pf) and not ((sc := ser.get("source_col") or pc) and low(sc) != cl_):
                for idx, rn in enumerate(ser.get("rows") or ser.get("source_rows") or ()):
                    if rn is not None and not isinstance(rn, list) and int(rn) == ri:
                        for fk, fv in pairs:
                            if fk in ser and idx < len(ser[fk]):
                                ser[fk][idx], patched = fv, True
        for it in pan.get("items") or ():
            if same(it.get("source_file") or pf) and it.get("row") == ri:
                it["value"], it["raw"], patched = nv, araw, True
        if same(pf) and isinstance(pan.get("cell_meta"), list):
            for r_i, mrw in enumerate(pan["cell_meta"]):
                for c_i, mcl in enumerate(mrw or ()):
                    if isinstance(mcl, list) and len(mcl) >= 2 and mcl[0] == ri and low(mcl[1]) == cl_:
                        for fk, fv in (("matrix", nv), ("raws", araw)):
                            if isinstance(pan.get(fk), list) and r_i < len(pan[fk]) and c_i < len(pan[fk][r_i]):
                                pan[fk][r_i][c_i], patched = fv, True
    if patched:
        _wjson(spec_p, spec)
    rb = run_build(spec_p, in_d, Path(a.work_dir) if a.work_dir else spec_p.parent, Path(a.output_dir) if a.output_dir else map_p.parent) if a.rebuild else None
    rec = {"status": "ok", "source_file": rel, "source_sha256": sha, "cell_key": ":".join([rel, *([sh] if sh else []), f"row={ri}", f"col={a.source_col}"]), "before": bef, "after": {"raw": araw, "value": nv, "sd": nsd}, "affected_marks": aff, "spec_patched": patched, "rebuilt": bool(a.rebuild), **({"rebuild_summary": rb} if rb is not None else {})}
    if a.out_record:
        _wjson(a.out_record, rec)
    return 0, rec
def main():
    for s in (sys.stdout, sys.stderr):
        hasattr(s, "reconfigure") and s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    pb = sub.add_parser("build").add_argument
    pb("--spec", required=True)
    for fl, ev in (("--input-dir", "INPUT_DIR"), ("--work-dir", "WORK_DIR"), ("--output-dir", "OUTPUT_DIR")):
        pb(fl, default=os.environ.get(ev, "."))
    pb("--dry-run", action="store_true")
    pb("--verify", action="store_true")
    pb("--meta-json", default="")
    pb("--require-text", default="")
    pb("--forbid-text", default="")
    pb("--require-italic", default="")
    pb("--skip-browser", action="store_true")
    pb("--skip-rerender", action="store_true")
    pu = sub.add_parser("update-cell").add_argument
    for fl in "--spec --mapping --input-dir --source-file --source-col --raw --value".split():
        pu(fl, required=True)
    pu("--source-row", type=int, required=True)
    pu("--sd", default=None)
    for fl in "--sheet --out-record --work-dir --output-dir".split():
        pu(fl, default="")
    pu("--rebuild", action="store_true")
    a = ap.parse_args()
    if a.cmd == "build":
        rec = run_build(a.spec, a.input_dir, a.work_dir, a.output_dir, dry_run=a.dry_run)
        rc = 0
        if a.verify and not a.dry_run:
            vf_p = Path(__file__).resolve().parent / "verify_figure.py"
            vcmd = [sys.executable, "-B", str(vf_p), "--input-dir", a.input_dir, "--work-dir", a.work_dir, "--output-dir", a.output_dir, "--write-result"]
            led = Path(a.work_dir) / "source_ledger.json"
            if led.is_file():
                vcmd += ["--ledger", str(led)]
            if a.meta_json:
                vcmd += ["--meta-json", a.meta_json]
            for fl, vl in (("--require-text", a.require_text), ("--forbid-text", a.forbid_text), ("--require-italic", a.require_italic)):
                if vl:
                    vcmd += [fl, vl]
            if a.skip_browser:
                vcmd.append("--skip-browser")
            if a.skip_rerender:
                vcmd.append("--skip-rerender")
            vp = subprocess.run(vcmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
            rc = vp.returncode
            try:
                rec["verify"] = json.loads(vp.stdout)
            except Exception:
                rec["verify"] = {"returncode": vp.returncode, "stdout": vp.stdout[-500:], "stderr": vp.stderr[-400:]}
    else:
        rc, rec = run_update_cell(a)
    print(json.dumps(rec, ensure_ascii=False, indent=2))
    return rc

if __name__ == "__main__":
    raise SystemExit(main())
