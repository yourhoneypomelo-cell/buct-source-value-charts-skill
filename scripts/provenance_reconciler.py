#!/usr/bin/env python3
"""Tier-B provenance reconciler, TTFont glyph & SVG design auditor (v2.2)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, csv, io, json, math, re
from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from types import SimpleNamespace as _NS

_SD = str(Path(__file__).resolve().parent)
if _SD not in sys.path:
    sys.path.insert(0, _SD)
from probe_env import ensure_utf8_stdio, safe_print_json, walk_material_files
from svg_edit_guard import (
    _anc, _is_el, _parse_color_rgb as _rgb, _parse_color_rgba as _rgba,
    _parse_float_attr as _fa, _parse_float_str as _fs, _parse_points, _sd,
    _selector_matches_element as _sel_ok, _style_rules, _tag, _txt,
    _wcag_contrast_ratio as _wcag, _wjson, compute_ctm, load_svg,
    local_to_root as _l2r, parse_rect_path, parse_rect_points,
)

ensure_utf8_stdio()

_EP = r"10(?:\^\{?([+-]?\d+)\}?|([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+))"
_UP = r"(?:%|‰|°[CF]?|[μµA-Za-z]{1,6}(?:\.[A-Za-z]{1,3}\.?)?(?:[·/][μµA-Za-z0-9²³⁴⁵⁶⁷⁸⁹⁰⁺⁻-]+)*)"
_PM_RE = re.compile(r"\s*(?:±|\+/-|\+-)\s*")
_PAREN_RE = re.compile(rf"^\s*(.+?)\s*\(\s*([^()]+?)\s*\)(?:\s*{_UP})?\s*$")
_SHEXP_RE = re.compile(rf"^\s*\(\s*(.+?)\s*\)\s*[×xX*·]\s*{_EP}(?:\s*\S+)?\s*$")
_SCI_RE = re.compile(rf"^\s*([+-]?(?:\d+(?:[.,]\d*)?|\.\d+))\s*[×xX*·]\s*{_EP}\s*$")
_POW_RE = re.compile(rf"^\s*([+-]?)\s*{_EP}\s*$")
_UNIT_RE = re.compile(rf"^(.*?)(?:\s*(?:%|‰|°[CF]?)|\s+{_UP})\s*$")
_SUP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_MISS = set(",na,n/a,nan,inf,-inf,nr,n.r.,nd,n.d.,null,missing,unreported,-,--,–,—,none,未报告,未检出,缺失,#n/a,#value!,#ref!,#div/0!,#name?,#num!,#null!".split(","))
_URL_TOK_RE = re.compile(r"https?://\S+", re.I)
_FILE_TOK_RE = re.compile(r"[^\s,;；，:：()\[\]'\"<>]+\.(?:xlsx?|xlsm|csv|tsv|json|pdf|docx?|pptx?|svg|png|jpe?g|txt|xml|zip|gz|parquet|h5ad?|rds|py)\b", re.I)
_SUP_LOG_RE = re.compile(r"\blog[¹²³⁰⁴⁵⁶⁷⁸⁹]+", re.I)
_T95 = (
    12.706205, 4.302653, 3.182446, 2.776445, 2.570582, 2.446912, 2.364624, 2.306004, 2.262157, 2.228139,
    2.200985, 2.178813, 2.160369, 2.144787, 2.13145, 2.119905, 2.109816, 2.100922, 2.093024, 2.085963,
    2.079614, 2.073873, 2.068658, 2.063899, 2.059539, 2.055529, 2.051831, 2.048407, 2.04523, 2.042272,
)
_META_KEYS = frozenset("svg_id element panel source_file source_sheet sheet source_row source_rows source_range source_filter group_by source_col value raw raw_value sd sem ci_low ci_high ci_level ci_scale ddof n aggregation derived dom_verified unit label label_cn note notes color series_color x y".split())
_LPT = {"pt": 1.0, "px": 0.75, "pc": 12.0, "mm": 72 / 25.4, "cm": 72 / 2.54, "in": 72.0, "": 1.0}
_SCI = set("±×÷≤≥≠≈−°‰∞µ²³¹")
_GEN_F = set("sans-serif serif monospace cursive fantasy system-ui".split())
_SKIP = set("defs clipPath mask symbol marker pattern metadata".split())
_SHAPES = set("path line rect circle ellipse polygon polyline".split())
_BAR_T = ("rect", "path", "polygon")
_CMAPS, _FONTS = {}, {}


def _s(v):
    return "" if v is None else str(v).strip()


def _sp(el, k):
    return _sd(el).get(k) or _s(el.get(k))


def _ip(el, k):
    return next((v for n in reversed(_anc(el)) if (v := _sp(n, k))), "")


def _isf(p):
    try:
        return bool(p) and Path(p).is_file()
    except Exception:
        return False


def _ti(v):
    try:
        return None if v is None or isinstance(v, bool) else int(v)
    except Exception:
        return None


def _ctm(el, root):
    try:
        return compute_ctm(el, root, require_axis_aligned=False)
    except ValueError:
        return None


def _norm_num(s):
    s = s.strip().replace("−", "-").replace("\u00a0", "").replace(" ", "")
    if "," not in s:
        return s
    if re.fullmatch(r"[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", s):
        return s.replace(",", "")
    if re.fullmatch(r"[+-]?[1-9]\d{0,2}(?:\.\d{3})+,\d+", s):
        return s.replace(".", "").replace(",", ".")
    return s.replace(",", ".") if "." not in s and re.fullmatch(r"[+-]?\d+,\d+", s) else "!"


def _exp(a, s):
    t = a or (s.translate(_SUP) if s else "")
    return int(t) if re.fullmatch(r"[+-]?\d+", t) else None


def parse_decimal(raw, *, allow_unit=False):
    """Parse value into finite Decimal (Unicode minus, commas, and 10^k)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float, Decimal)):
        d = Decimal(str(raw) if isinstance(raw, float) else raw)
        return d if d.is_finite() else None
    txt = _s(raw).replace("−", "-")
    if not txt or txt.lower() in _MISS:
        return None
    cs = [txt] + ([u] if allow_unit and (m := _UNIT_RE.match(txt)) and (u := m.group(1).strip()) else [])
    for c in cs:
        if (m := _SCI_RE.match(c)) and (ex := _exp(m.group(2), m.group(3))) is not None:
            s = f"{_norm_num(m.group(1))}E{ex}"
        elif (m := _POW_RE.match(c)) and (ex := _exp(m.group(2), m.group(3))) is not None:
            s = f"{m.group(1) or ''}1E{ex}"
        elif (s := _norm_num(c)) in ("", "!"):
            continue
        try:
            if (d := Decimal(s)).is_finite():
                return d
        except InvalidOperation:
            pass
    return None


def parse_number(raw):
    """Parse numeric token into finite float (EU commas & Unicode minus)."""
    try:
        return None if (d := parse_decimal(raw)) is None or not math.isfinite(v := float(d)) else v
    except (OverflowError, ValueError):
        return None


_f = parse_number


def _lpt(raw):
    m = re.match(r"(?i)^\s*([+-]?(?:\d+\.?\d*|\.\d+))\s*(pt|px|mm|cm|in|pc|)\s*$", raw or "")
    return (float(m.group(1)) * _LPT[u := m.group(2).lower()], u) if m else (None, "")


def _vis(raw):
    return (v := _f(raw)) is None or v > 0


def mpl_display_to_svg_pt(x_disp, y_disp, fig_height_in, dpi=100.0):
    """Convert Matplotlib display pixels (bottom-left) to SVG pt (top-left)."""
    if fig_height_in <= 0 or dpi <= 0:
        raise ValueError("fig_height_in and dpi must be > 0")
    return (float(x_disp) / dpi * 72.0, (float(fig_height_in) - float(y_disp) / dpi) * 72.0)


def _cell_dec(raw):
    pd = lambda x: parse_decimal(x, allow_unit=True)
    im_s = lambda t: (u := t.strip()).lower() in _MISS or bool((m := _UNIT_RE.match(u)) and m.group(1).strip().lower() in _MISS)
    tf = lambda d: None if d is None or not math.isfinite(v := float(d)) else v
    s = _s(raw)
    mk = lambda vd=None, sd=None, im=False, sm=False, st="text": ({"raw": s, "value": tf(vd), "sd": tf(sd), "is_missing": im, "sd_missing": sm, "status": st}, vd, sd)
    if s.lower() in _MISS:
        return mk(im=True, st="missing")
    m = _SHEXP_RE.match(s.replace("−", "-"))
    ex = _exp(m.group(2), m.group(3)) if m and _PM_RE.search(m.group(1)) else None
    expr, sc = (m.group(1), Decimal(f"1E{ex}")) if ex is not None else (s, Decimal(1))
    if _PM_RE.search(expr):
        lt, rt = (x.strip() for x in _PM_RE.split(expr, 1))
        vd, sd = pd(lt), pd(rt)
        vd, sd = (None if vd is None else vd * sc), (None if sd is None else sd * sc)
        vm, sm = vd is None and im_s(lt), sd is None and im_s(rt)
        st = "missing" if vm else ("value_sd_nr" if vd is not None and sm else ("value_sd" if vd is not None and sd is not None else "unparsed"))
        return mk(vd, sd, vd is None and (vm or not lt), sm, st)
    if (m := _PAREN_RE.match(s)) and (vd := pd(m.group(1))) is not None:
        inn, out = m.group(2).strip(), m.group(1).strip()
        if inn.endswith("%") and not out.endswith("%"):
            return mk(vd, st="numeric")
        if (sd := pd(inn)) is not None and sd >= 0:
            return mk(vd, sd, st="value_sd")
        if im_s(inn):
            return mk(vd, sm=True, st="value_sd_nr")
    vd = pd(s)
    return mk(vd, st="numeric" if vd is not None else "text")


def parse_value_sd_cell(raw):
    """Parse raw cell ('12.5 ± 0.8 μM', '12.5 (1.2)', '1.2×10⁻³', '12,5', '50%', 'NA')."""
    return _cell_dec(raw)[0]


def _dedup_h(raw_h):
    seen, out = set(), []
    for i, c in enumerate(raw_h):
        b = _s(c) or f"col_{i}"
        cand, k = b, 2
        while cand in seen:
            cand, k = f"{b}_{k}", k + 1
        seen.add(cand)
        out.append(cand)
    return out


def _rtxt(p):
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass


def _pcol(row, col):
    return (True, row[col]) if col in row else next(((True, v) for k, v in row.items() if _s(k).lower() == col.strip().lower()), (False, None))


def _load_raw(path, tables, sheets):
    pk, ext = str(path.resolve()), path.suffix.lower()
    if pk in sheets:
        return sheets[pk]
    tmap = lambda rws, pad: {rn: {h: (r[c] if c < len(r) else pad) for c, h in enumerate(hd)} for hd in (_dedup_h(rws[0][1]),) for rn, r in rws[1:]} if rws else {}
    if ext in (".csv", ".tsv"):
        txt = _rtxt(path)
        h5 = "\n".join(txt.splitlines()[:5])
        try:
            dl = "\t" if ext == ".tsv" else csv.Sniffer().sniff(h5, ",\t;").delimiter
        except Exception:
            dl = max(",\t;", key=h5.count)
        tables[(pk, "")], sheets[pk] = tmap([(i, r) for i, r in enumerate(csv.reader(io.StringIO(txt), delimiter=dl), 1) if any(map(_s, r))], ""), [""]
    elif ext == ".json":
        o = json.loads(_rtxt(path))
        its = o if isinstance(o, list) else next((o[k] for k in ("rows", "data", "records") if isinstance(o, dict) and isinstance(o.get(k), list)), ())
        tables[(pk, "")], sheets[pk] = {_ti(r.get("_row_number") or r.get("_row_index")) or i: r for i, r in enumerate(its, 1) if isinstance(r, dict)}, [""]
    elif ext in (".xlsx", ".xlsm"):
        import openpyxl

        ro = path.stat().st_size > 5_242_880
        wb = openpyxl.load_workbook(str(path), data_only=True, read_only=ro)
        sheets[pk] = list(wb.sheetnames)
        for sn in sheets[pk]:
            ws = wb[sn]
            g = [list(r) for r in ws.iter_rows(values_only=True)]
            rc = [sum(map(bool, map(_s, r))) for r in g]
            for c1, r1, c2, r2 in () if ro else (m.bounds for m in ws.merged_cells.ranges):
                if r1 <= len(g) and c1 <= len(g[r1 - 1]) and _s(tv := g[r1 - 1][c1 - 1]):
                    for rw in g[r1 - 1 : r2]:
                        rw[c1 - 1 : c2] = [tv if v is None else v for v in rw[c1 - 1 : c2]]
            cl = [(i + 1, rw, rc[i]) for i, rw in enumerate(g) if any(map(_s, rw))]
            for _ in range(3):
                if len(cl) > 1 and cl[0][2] == 1 and max(cl[1][2], sum(map(bool, map(_s, cl[1][1])))) >= 3:
                    cl.pop(0)
            tables[(pk, sn)] = tmap([(rn, rw) for rn, rw, _ in cl], None)
        wb.close()
    return sheets.get(pk, [])


def _make_reader(input_dir, ledger):
    files, tables, sheets, failed, walked, l_idx, l_sh = {}, {}, {}, set(), False, {}, {}
    isd = lambda x: isinstance(x, dict)
    ld = ledger.get("input_dir") if isd(ledger) else None
    edir = input_dir if input_dir and input_dir.is_dir() else (Path(str(ld)) if ld and Path(str(ld)).is_dir() else None)
    for s in (ledger.get("sources") or ()) if isd(ledger) else ():
        if not isd(s) or not (rel := _s(s.get("relpath") or s.get("file")).replace("\\", "/")):
            continue
        fks = {rel, Path(rel).name}
        if _isf(ap := s.get("abs_path")):
            files.update({k: files.get(k, Path(ap)) for k in fks | {Path(ap).name}})
        ex = s.get("extracted") or {}
        kd, dt = ex.get("kind"), ex.get("data")
        if kd == "workbook":
            shs = [h for h in ex.get("sheets") or () if isd(h)]
            l_sh.update({k: max(l_sh.get(k, 0), len(shs)) for k in fks})
            tbls = [(_s(h.get("sheet")), h) for h in shs]
        elif kd == "table":
            tbls = [("", ex)]
        elif kd == "json":
            rws = dt if isinstance(dt, list) else (dt.get("rows") if isd(dt) else None)
            tbls = [("", {"rows": rws})] if isinstance(rws, list) else ()
        elif kd == "pptx":
            tbls = [(f"slide_{u.get('slide', '')}".strip("_"), t) for u in ex.get("slides") or () if isd(u) for t in u.get("tables") or ()]
        else:
            tbls = [(_s(t.get("sheet")) if isd(t) else "", t) for t in ex.get("merged_tables") or ex.get("tables") or ()]
        for sh, t in tbls:
            il = isinstance(t, list)
            hd = _dedup_h(t[0]) if il and t else (_dedup_h(t["headers"]) if isd(t) and isinstance(t.get("headers"), list) else [])
            for i, r in enumerate(t[1:] if il else (t.get("rows") or () if isd(t) else ()), 1):
                if isd(r) and (rn := _ti(r.get("_row_number") or r.get("_row_index") or (i if kd in ("json", "docx", "pptx") else None))) is not None:
                    rec = r
                elif isinstance(r, list) and hd:
                    rn, rec = i, {h: (r[c] if c < len(r) else "") for c, h in enumerate(hd)}
                else:
                    continue
                for fk in fks:
                    l_idx.setdefault((fk, rn), []).append((sh, rec))

    def _resolve(sf):
        nonlocal walked
        sfn, bn = _s(sf).replace("\\", "/").lstrip("./"), Path(sf).name
        p = next((c for c in (files.get(sfn), edir / sfn if edir else None, files.get(bn)) if _isf(c)), None)
        if not p and edir and not walked:
            walked = True
            for fp, rel in walk_material_files(edir):
                files.setdefault(rel.replace("\\", "/"), fp)
                files.setdefault(fp.name, fp)
            p = files.get(sfn) or files.get(bn)
        return sfn, bn, p

    pick = lambda sns, sheet, sl: ([s for s in sns if s == sheet] or [s for s in sns if s.lower() == sl])[:1] if sheet and sns != [""] else sns

    def read_cell(sf, rn, col, sheet=""):
        sfn, bn, p = _resolve(sf)
        sl, omit, nsh = sheet.lower(), False, 0
        if p and (pk := str(p.resolve())) not in failed:
            try:
                sns = _load_raw(p, tables, sheets)
            except Exception:
                failed.add(pk)
                sns = ()
            if sns:
                omit, nsh = len(sns) > 1 and not sheet, len(sns)
                for sn in pick(sns, sheet, sl):
                    if (rw := tables.get((pk, sn), {}).get(rn)) is not None and (hit := _pcol(rw, col))[0]:
                        return (True, hit[1], True, omit, nsh)
        nl = l_sh.get(sfn) or l_sh.get(bn) or 0
        omit, nsh = omit or (nl > 1 and not sheet), nsh or nl
        for sh, rec in l_idx.get((sfn, rn)) or l_idx.get((bn, rn)) or ():
            if (not sl or not sh or sh.lower() == sl) and (hit := _pcol(rec, col))[0]:
                return (True, hit[1], False, omit, nsh)
        return (False, None, False, omit, nsh)

    def iter_rows(sf, sheet=""):
        sfn, bn, p = _resolve(sf)
        sl, omit, nsh = sheet.lower(), False, 0
        if p and (pk := str(p.resolve())) not in failed:
            try:
                sns = _load_raw(p, tables, sheets)
            except Exception:
                failed.add(pk)
                sns = ()
            if sns:
                omit, nsh = len(sns) > 1 and not sheet, len(sns)
                out = [(rn, rw) for sn in pick(sns, sheet, sl) for rn, rw in sorted(tables.get((pk, sn), {}).items())]
                if out:
                    return (out, True, omit, nsh)
        nl = l_sh.get(sfn) or l_sh.get(bn) or 0
        omit, nsh = omit or (nl > 1 and not sheet), nsh or nl
        seen_r, out = set(), []
        for (fk, rn), recs in sorted(l_idx.items(), key=lambda kv: kv[0][1]):
            if fk in (sfn, bn) and rn not in seen_r:
                for sh, rec in recs:
                    if not sl or not sh or sh.lower() == sl:
                        seen_r.add(rn)
                        out.append((rn, rec))
                        break
        return (out, False, omit, nsh)

    read_cell.iter_rows = iter_rows
    return read_cell, edir


def _l1_tol(bd, cd):
    mx = max(abs(bd), abs(cd))
    return Decimal("0.01") * mx if Decimal(0) < mx < Decimal("1e-4") else max(Decimal("1e-6"), Decimal("0.01") * mx)


def _canon_agg(raw):
    t = _s(raw).lower()
    if not t:
        return None
    if t == "gm" or re.search(r"\b(?:geo(?:metric)?[\s_-]*mean|geomean|gmean)\b", t) or "几何均值" in t or "几何平均" in t:
        return "geomean"
    if t == "med" or re.search(r"\b(?:median|p50)\b", t) or "中位数" in t:
        return "median"
    if re.search(r"\b(?:arithmetic[\s_-]*mean|mean|avg|average)\b", t) or "均值" in t or "平均" in t:
        return "mean"
    if re.search(r"\b(?:sum|total)\b", t):
        return "sum"
    if t == "se" or re.search(r"\b(?:sem|std[\s_-]*err(?:or)?|standard[\s_-]*error)\b|s\.e\.m\.", t):
        return "sem"
    if re.search(r"\b(?:sd|std(?:dev)?|stdev|standard[\s_-]*dev(?:iation)?)\b|s\.d\.", t):
        return "sd"
    if re.search(r"\b(?:ci[\s_-]*(?:low|lo|lower|min)|lower[\s_-]*(?:\d+%?[\s_-]*)?ci|lcl)\b", t):
        return "ci_low"
    if re.search(r"\b(?:ci[\s_-]*(?:high|hi|upper|max)|upper[\s_-]*(?:\d+%?[\s_-]*)?ci|ucl)\b", t):
        return "ci_high"
    return None


def _val_eq(a, b):
    if _s(a).lower() == _s(b).lower():
        return True
    da, db = parse_decimal(a), parse_decimal(b)
    return da is not None and db is not None and da == db


def _explicit_rows(b, max_span=50000):
    if isinstance(sr := b.get("source_rows"), (list, tuple)):
        rs = list(dict.fromkeys(v for x in sr if (v := _ti(x)) is not None and v > 0))
        if rs:
            return rs, False
    if (rg := b.get("source_range")) is not None:
        lo = hi = None
        if isinstance(rg, dict):
            lo, hi = _ti(rg.get("start")), _ti(rg.get("end"))
        elif isinstance(rg, str) and (m := re.fullmatch(r"\s*(\d+)\s*(?:-|\.\.|:)\s*(\d+)\s*", rg)):
            lo, hi = int(m.group(1)), int(m.group(2))
        if lo is not None and hi is not None and 0 < lo <= hi:
            return (None, True) if hi - lo > max_span else (list(range(lo, hi + 1)), False)
    return None, False


def _t_crit(df, level=0.95):
    try:
        from scipy.stats import t as _st

        v = float(_st.ppf(0.5 + level / 2.0, df))
        if math.isfinite(v):
            return Decimal(str(v))
    except Exception:
        pass
    return Decimal(str(_T95[df - 1] if 1 <= df <= 30 else 1.959964)) if abs(level - 0.95) < 1e-6 else None


def _compute_agg_stats(vals, agg, is_log, want_ci, ddof, ci_lv):
    with localcontext() as ctx:
        ctx.prec = 28
        k, dk = len(vals), Decimal(len(vals))
        sm = sum(vals, Decimal(0))
        mu, sv = sm / dk, sorted(vals)
        st = {"sum": sm, "mean": mu, "median": sv[k // 2] if k % 2 else (sv[k // 2 - 1] + sv[k // 2]) / Decimal(2)}
        if k > ddof >= 0:
            st["sd"] = (sum(((d - mu) ** 2 for d in vals), Decimal(0)) / Decimal(k - ddof)).sqrt()
        if k >= 2:
            sd1 = st["sd"] if ddof == 1 and "sd" in st else (sum(((d - mu) ** 2 for d in vals), Decimal(0)) / Decimal(k - 1)).sqrt()
            st["sem"] = sd1 / dk.sqrt()
        nonpos = (agg == "geomean" or (is_log and want_ci)) and any(d <= 0 for d in vals)
        if not nonpos and (agg == "geomean" or (is_log and want_ci and k >= 2)):
            lvs = [d.ln() for d in vals]
            lmu = sum(lvs, Decimal(0)) / dk
            st["geomean"] = lmu.exp()
            if is_log and want_ci and k >= 2 and (tc := _t_crit(k - 1, ci_lv)) is not None:
                hf = tc * (sum(((x - lmu) ** 2 for x in lvs), Decimal(0)) / Decimal(k - 1)).sqrt() / dk.sqrt()
                st["ci_low"], st["ci_high"] = (lmu - hf).exp(), (lmu + hf).exp()
        elif not is_log and want_ci and k >= 2 and "sem" in st and (tc := _t_crit(k - 1, ci_lv)) is not None:
            hf = tc * st["sem"]
            st["ci_low"], st["ci_high"] = mu - hf, mu + hf
        return st, nonpos


def _reconcile_l1(mapping, read_cell, warns):
    chk = raw_n = lit_n = agg_n = 0
    seen_ms, pd, ir_fn = set(), lambda x: parse_decimal(x, allow_unit=True), getattr(read_cell, "iter_rows", None)
    for b in (mapping.get("elements") if isinstance(mapping, dict) else mapping) or ():
        if not isinstance(b, dict):
            continue
        sf, sc, rsh = _s(b.get("source_file")), _s(b.get("source_col")), _s(b.get("source_sheet") or b.get("sheet"))
        if not (sf and sc):
            continue
        bn, sid, raw_agg = Path(sf).name, _s(b.get("svg_id")) or "?", _s(b.get("aggregation"))
        agg, sh_tag = _canon_agg(raw_agg), f"[{rsh}]" if rsh else ""
        rows, over = _explicit_rows(b)
        if over:
            warns.append(f"L1 range-limit [{sid}] {bn}{sh_tag}[{sc}] {b.get('source_range')!r}")
            continue
        spec_flt = False
        if rows is None and isinstance(flt := b.get("source_filter") or b.get("group_by"), dict) and flt and ir_fn:
            spec_flt = True
            trows, _, omit, nsh = ir_fn(sf, rsh)
            if omit and (bn, sid) not in seen_ms:
                seen_ms.add((bn, sid))
                warns.append(f"L1 multi-sheet {bn!r} [{sid}] omits source_sheet ({nsh})")
            rows = list(dict.fromkeys(r for r, rw in trows if all((h := _pcol(rw, str(k)))[0] and _val_eq(h[1], v) for k, v in flt.items())))
        if rows is None and not spec_flt and raw_agg and ir_fn:
            trows, _, _, _ = ir_fn(sf, rsh)
            if trows:
                s0 = trows[0][1]
                af = {k: v for k, v in b.items() if k not in _META_KEYS and k.lower() != sc.lower() and v is not None and not isinstance(v, (dict, list, bool)) and _pcol(s0, k)[0]}
                if af:
                    cand = list(dict.fromkeys(r for r, rw in trows if all((h := _pcol(rw, k))[0] and _val_eq(h[1], v) for k, v in af.items())))
                    if len(cand) >= 2:
                        rows = cand
        is_multi = rows is not None and len(rows) >= 2
        if b.get("derived") and not (is_multi and agg is not None):
            continue
        if is_multi and agg is None:
            warns.append(f"L1 agg-unknown [{sid}] {bn}{sh_tag}:{len(rows)}rows[{sc}] agg={raw_agg!r}")
            continue
        if is_multi or (rows and len(rows) == 1 and agg is not None):
            vals, read_c, any_raw, miss_c = [], 0, False, 0
            for r in rows:
                ok, rc, fraw, omit, nsh = read_cell(sf, r, sc, rsh)
                if omit and (bn, sid) not in seen_ms:
                    seen_ms.add((bn, sid))
                    warns.append(f"L1 multi-sheet {bn!r} [{sid}] omits source_sheet ({nsh})")
                if not ok:
                    continue
                read_c, any_raw = read_c + 1, any_raw or fraw
                p, cv, _ = _cell_dec(rc)
                if p["is_missing"]:
                    miss_c += 1
                elif cv is not None:
                    vals.append(cv)
            if not read_c:
                continue
            chk, raw_n, agg_n = chk + 1, raw_n + int(any_raw), agg_n + 1
            contig = rows == list(range(rows[0], rows[-1] + 1))
            ref = f"{bn}{sh_tag}:r{rows[0]}-{rows[-1]}({len(rows)})[{sc}]" if contig else f"{bn}{sh_tag}:rows({len(rows)})[{sc}]"
            bv, bn_n = pd(b.get("value")), _ti(b.get("n"))
            if len(rows) >= 2 and bn_n is not None and bn_n != len(vals):
                warns.append(f"L1 n-drift [{sid}] {ref} n={len(vals)} vs {bn_n}")
            if not vals:
                if miss_c and bv is not None:
                    warns.append(f"L1 NA->num [{sid}] {ref} all-missing->{b.get('value')}")
                continue
            is_log = agg == "geomean" or _s(b.get("ci_scale")).lower() in ("log", "log10", "ln") or bool(re.search(r"\blog(?:10|2|e)?\b|\bln\b", raw_agg.lower()))
            want_ci = agg in ("ci_low", "ci_high") or b.get("ci_low") is not None or b.get("ci_high") is not None
            ddof = 1 if (dd := _ti(b.get("ddof"))) is None else dd
            clv = _f(b.get("ci_level"))
            ci_lv = clv / 100.0 if clv is not None and 1.0 < clv < 100.0 else (clv if clv is not None and 0.0 < clv < 1.0 else 0.95)
            st, nonpos = _compute_agg_stats(vals, agg, is_log, want_ci, ddof, ci_lv)
            if nonpos:
                warns.append(f"L1 geomean-nonpos [{sid}] {ref}")
            pairs = [("drift", bv, st.get(agg))] + [(f"{ck}-drift", pd(b.get(ck)), st.get(ck)) for ck in ("ci_low", "ci_high", "sd", "sem") if ck != agg and b.get(ck) is not None]
            for lb, bd, cd in pairs:
                if bd is not None and cd is not None and abs(bd - cd) > _l1_tol(bd, cd):
                    warns.append(f"L1 {lb} [{sid}] {ref}={cd:.8g} vs {bd}")
            continue
        if spec_flt:
            continue
        rn = rows[0] if (rows and len(rows) == 1) else _ti(b.get("source_row"))
        if not (rn and rn > 0):
            continue
        ok, rc, fraw, omit, nsh = read_cell(sf, rn, sc, rsh)
        if omit and (bn, sid) not in seen_ms:
            seen_ms.add((bn, sid))
            warns.append(f"L1 multi-sheet {bn!r} [{sid}] omits source_sheet ({nsh})")
        if not ok:
            continue
        chk, raw_n = chk + 1, raw_n + fraw
        p, cv, csd = _cell_dec(rc)
        er = b["raw"] if "raw" in b else b.get("raw_value", b.get("value"))
        lit_n += er is not None and _s(er) == p["raw"]
        bv, bsd, ref = pd(b.get("value")), pd(b.get("sd")), f"{bn}{sh_tag}:r{rn}[{sc}]"
        if p["is_missing"] and bv is not None:
            warns.append(f"L1 NA->num [{sid}] {ref} {p['raw']!r}->{b.get('value')}")
        elif p["sd_missing"] and bsd is not None:
            warns.append(f"L1 NR->SD [{sid}] {ref} {p['raw']!r}->{b.get('sd')}")
        else:
            for lb, bd, cd in (("drift", bv, cv), ("sd-drift", bsd, csd)):
                if bd is not None and cd is not None and abs(bd - cd) > _l1_tol(bd, cd):
                    warns.append(f"L1 {lb} [{sid}] {ref}={cd} vs {bd}")
    return chk, raw_n, lit_n, agg_n


def _txy(el, root):
    if not (c := _ctm(el, root)):
        return None
    ts = next((n for n in el if _tag(n) == "tspan"), el)
    return _l2r(*(_fs((el.get(k) or ts.get(k) or "0").strip(), 0.0) for k in "xy"), c)


def _rbb(el, root):
    if (tg := _tag(el)) not in _BAR_T:
        return None
    try:
        if tg == "rect":
            if (w := _fs(el.get("width"))) is None or (h := _fs(el.get("height"))) is None:
                return None
            x, y = _fa(el, "x"), _fa(el, "y")
            bx = (x, y, x + w, y + h)
        else:
            bx = parse_rect_path(el.get("d") or "") if tg == "path" else parse_rect_points(el.get("points") or "")
        c = compute_ctm(el, root)
    except Exception:
        return None
    xs, ys = zip(*(_l2r(cx, cy, c) for cx in bx[::2] for cy in bx[1::2]))
    return (min(xs), min(ys), max(xs), max(ys))


def _ebb(el, root):
    if (tg := _tag(el)) not in ("circle", "ellipse") or not (c := _ctm(el, root)):
        return None
    rx = _fs(el.get("r" if tg == "circle" else "rx"))
    ry = rx if tg == "circle" else _fs(el.get("ry"))
    return (*_l2r(_fa(el, "cx"), _fa(el, "cy"), c), rx * math.hypot(c[0], c[1]), ry * math.hypot(c[2], c[3])) if (rx or 0) > 0 and (ry or 0) > 0 else None


def _bar_bb(el, root, dv):
    if _tag(el) != "g":
        return _rbb(el, root)
    cands, q = [], list(el)
    for ch in q:
        if not _is_el(ch) or ch.get("data-value") is not None or (tg := _tag(ch)) in _SKIP:
            continue
        if tg == "g":
            q.extend(ch)
        elif (bb := _rbb(ch, root)):
            cands.append(((bb[2] - bb[0]) * (bb[3] - bb[1]), bb))
    pos = [c for c in cands if c[0] > 1e-6] if abs(dv) > 1e-9 else ()
    return (max(pos)[1] if pos else cands[0][1]) if cands else None


def _tick_num(el):
    ts, raw = [c for c in el if _tag(c) == "tspan"], _txt(el).strip()
    if len(ts) > 1:
        inf = [(_lpt(_ip(c, "font-size"))[0] or 10.0, _fs(c.get("y")), _txt(c).strip().replace("−", "-")) for c in ts]
        mf, y0 = max(x[0] for x in inf), inf[0][1]
        is_s = lambda x: x[0] < mf * 0.9 or (y0 is not None and x[1] is not None and x[1] < y0 - 1)
        b, s = "".join(x[2] for x in inf if not is_s(x)), "".join(x[2] for x in inf if is_s(x))
        if b in ("10", "+10", "-10") and s:
            raw = f"{b}^{s}"
    return _f(raw.replace("−", "-").rstrip("% "))


def _tick_pos(te, root, xy, iy):
    tg = next((a for a in reversed(_anc(te)[:-1]) if (a.get("id") or "").startswith("ytick_" if iy else "xtick_")), None)
    for n in tg.iter() if tg is not None else ():
        if (nt := _tag(n)) in ("use", "line") and (c := _ctm(n, root)):
            if nt == "use":
                return (_l2r(_fa(n, "x"), _fa(n, "y"), c)[iy], True)
            a, b = _l2r(_fa(n, "x1"), _fa(n, "y1"), c)[iy], _l2r(_fa(n, "x2"), _fa(n, "y2"), c)[iy]
            if abs(a - b) <= 0.5:
                return (0.5 * (a + b), True)
    return (xy[iy], False)


def _ols(xs, ys):
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    dx, dy = [v - mx for v in xs], [v - my for v in ys]
    sxx, syy, sxy = sum(a * a for a in dx), sum(a * a for a in dy), sum(a * b for a, b in zip(dx, dy))
    return (sl := sxy / sxx, my - sl * mx, sxy * sxy / (sxx * syy)) if sxx > 1e-12 and syy > 1e-12 else (0.0, my, 0.0)


def _ov(a0, a1, b0, b1):
    return (min(a1, b1) - max(a0, b0)) / max(min(a1 - a0, b1 - b0), 1e-6)


def _is_hmap(bs):
    if len(bs) < 4:
        return False
    nc = lambda sv: 1 + sum(b - a > 2.5 for a, b in zip(sv, sv[1:]))
    nx, ny = nc(sorted(0.5 * (b[3] + b[5]) for b in bs)), nc(sorted(0.5 * (b[4] + b[6]) for b in bs))
    ws, hs, av = [b[5] - b[3] for b in bs], [b[6] - b[4] for b in bs], [abs(b[2]) for b in bs]
    return nx > 1 and ny > 1 and max(ws) - min(ws) <= 2.5 and max(hs) - min(hs) <= 2.5 and max(av) > min(av) * 1.05 + 1e-6 and len(bs) >= max(4, int(0.6 * nx * ny))


def _is_hbar(bs):
    if len(bs) < 2:
        return False
    px, nx = [b[3] for b in bs if b[2] > 0], [b[5] for b in bs if b[2] < 0]
    sl, sr = bool(px) and max(px) - min(px) <= 2.5, bool(nx) and max(nx) - min(nx) <= 2.5
    if not ((sl and sr and abs(px[0] - nx[0]) <= 2.5) if (px and nx) else (sl or sr)):
        return False
    py = [b[6] for b in bs if b[2] > 0]
    return not (len(py) > 1 and max(py) - min(py) <= 2.5) and not any(_ov(a[4], a[6], b[4], b[6]) >= 0.5 for i, a in enumerate(bs) for b in bs[i + 1 :])


def _build_axes(pts, kind, skipped):
    cls = []
    for p in sorted(pts, key=lambda q: q[:3]):
        if (h := next((c for c in cls if c[0] == p[0] and abs(c[1] - p[1]) <= 6 and all(abs(q[2] - p[2]) > 1.5 for q in c[2])), None)):
            h[2].append(p)
            h[1] = sum(q[1] for q in h[2]) / len(h[2])
        else:
            cls.append([p[0], p[1], [p]])
    out, sk = [], (lambda **kw: skipped.append(kw)) if skipped is not None else (lambda **kw: None)
    for i, (pan, al, cp) in enumerate(cls):
        cp.sort(key=lambda q: q[2])
        cs, vs, n = [q[2] for q in cp], [q[4] for q in cp], len(cp)
        if n < 2 or vs[0] == vs[1] or len({(b > a) - (b < a) for a, b in zip(vs, vs[1:])}) != 1 or (n < 3 and not any(q[6] for q in cp) and cs[-1] - cs[0] < 30):
            continue
        nm, sr, md, sl, it = pan or f"{kind}_axis_{i}", None, "linear", 0.0, 0.0
        if n < 3:
            sr = "fewer_than_3_ticks"
            sk(axis=nm, reason=sr, tick_count=n)
        elif (ls := _ols(vs, cs))[2] >= 0.99 and abs(ls[0]) >= 1e-9:
            sl, it = ls[0], ls[1]
        elif all(v > 0 for v in vs) and (lg := _ols([math.log10(v) for v in vs], cs))[2] >= 0.99 and abs(lg[0]) >= 1e-9:
            md, sl, it = "log10", lg[0], lg[1]
            sk(axis=nm, reason="nonlinear_or_log_axis", r2=round(ls[2], 4), log10_r2=round(lg[2], 4), log10_verified=True)
        else:
            sr = "nonlinear_or_log_axis"
            sk(axis=nm, reason=sr, r2=round(ls[2], 4))
        out.append(_NS(name=nm, pan=pan, al=al, lo=cs[0], hi=cs[-1], anc=next((q[5] for q in cp if q[5]), ""), skip=sr, mode=md, sl=sl, it=it, ex=all(q[3] for q in cp)))
    return out


def _reconcile_l2(svg_path, rtol, atol, warns, skipped):
    root = load_svg(svg_path)[1]
    def meta(el):
        ps = [(n.get("id") or "", _tag(n)) for n in reversed(_anc(el)[:-1])]
        return any(g in _SKIP for _, g in ps), next((i for i, g in ps if g == "g" and re.fullmatch(r"axes_\d+|panel_\w+", i)), ""), any(i.startswith("xtick_") for i, _ in ps), any(i.startswith("ytick_") for i, _ in ps)
    yp, xp, bars, circs = [], [], [], []
    for e in root.iter():
        if not _is_el(e):
            continue
        tg = _tag(e)
        if tg == "text":
            sk0, pan, xt, yt = meta(e)
            if sk0 or (vn := _tick_num(e)) is None or (xy := _txy(e, root)) is None:
                continue
            anc = _ip(e, "text-anchor").lower()
            xt or yp.append((pan, xy[0], *_tick_pos(e, root, xy, True), vn, anc, yt))
            yt or xp.append((pan, xy[1], *_tick_pos(e, root, xy, False), vn, anc, xt))
        elif any(e.get(a) is not None for a in ("data-value", "data-x", "data-y")):
            sk0, pan, _, _ = meta(e)
            if sk0:
                continue
            eid, (dv, dxv, dyv) = e.get("id") or "?", (_f(e.get(a)) for a in ("data-value", "data-x", "data-y"))
            if dv is not None and (bb := _bar_bb(e, root, dv)):
                bars.append((eid, pan, dv, *bb))
            elif (dxv, dyv, dv) != (None, None, None):
                mxy = lambda n: _ebb(n, root) if _tag(n) == "circle" else ((*_l2r(_fa(n, "x"), _fa(n, "y"), cm), 0.0, 0.0) if _tag(n) == "use" and (cm := _ctm(n, root)) else None)
                ci = mxy(e) if tg in ("circle", "use") else None
                if ci is None and tg == "g":
                    for want in ("circle", "use"):
                        cs = [b for c in e.iter() if c is not e and _is_el(c) and _tag(c) == want and c.get("data-value") is None and all(_tag(a) not in _SKIP for a in _anc(c, e)) and (b := mxy(c))]
                        if cs:
                            if all(math.hypot(p[0] - cs[0][0], p[1] - cs[0][1]) <= 0.5 for p in cs[1:]):
                                ci = cs[0]
                            break
                if ci:
                    circs.append((eid, pan, dxv, dv if dyv is None else dyv, ci[0], ci[1]))
    ya, xa, sk = _build_axes(yp, "y", skipped), _build_axes(xp, "x", None), lambda ax, rs, **kw: skipped.append({"axis": ax, "reason": rs, **kw})
    for i, a in enumerate(ya):
        for b in ya[i + 1 :]:
            if _ov(a.lo, a.hi, b.lo, b.hi) >= 0.5 and abs(a.al - b.al) > 15:
                lo, hi = (a, b) if a.al < b.al else (b, a)
                rb = any(0.5 * (q[3] + q[5]) > hi.al for q in bars if q[6] >= min(lo.lo, hi.lo) - 25 and q[4] <= max(lo.hi, hi.hi) + 25)
                if (lo.pan and lo.pan == hi.pan) or (hi.anc == "start" and lo.anc in ("end", "") and not rb):
                    for z in (lo, hi):
                        if not z.skip:
                            z.skip = "dual_y_overlapping_band"
                            sk(z.name, z.skip)
    match = lambda axes, pan, x0, y0, x1, y1, iy: (sm[0] if len(sm := [k for k, z in enumerate(axes) if z.pan == pan]) == 1 else None) if pan else min((k for k, z in enumerate(axes) if (z.al <= x0 + 15 and z.lo - 30 <= y0 and (y1 <= z.hi + 30 or (z.mode == "log10" and y0 <= z.hi + 30)) if iy else z.lo - 30 <= x0 and x1 <= z.hi + 30 and abs(z.al - y1) <= 350)), key=lambda k: (x0 - axes[k].al if iy else abs(axes[k].al - y1)), default=None)
    def chk_v(mid, dv, z, tip, span, lbl):
        if z.mode == "log10":
            if dv <= 0:
                return 0
            if abs((il := (tip - z.it) / z.sl) - math.log10(dv)) > (0.05 if z.ex else 0.15):
                warns.append(f"L2 [{mid}] (log10) {lbl}={dv} vs {10 ** il:.4g}")
            return 1
        inf, exp = (span / abs(z.sl), abs(dv)) if span is not None else ((tip - z.it) / z.sl, dv)
        if abs(inf - exp) > (tol := max(atol, rtol * abs(exp))):
            warns.append(f"L2 [{mid}] {lbl}={dv} vs {'h' if lbl == 'data-value' else lbl}={inf:.3f} (tol={tol:.3f})")
        return 1
    chk, by_p = 0, {}
    for b in bars:
        by_p.setdefault(b[1], []).append(b)
    for pan, pbs in by_p.items():
        if _is_hmap(pbs):
            sk(pan or "panel", "heatmap_grid_detected", cell_count=len(pbs))
            continue
        iy = not _is_hbar(pbs)
        axes, grp = (ya if iy else xa), {}
        for b in pbs:
            if (ai := match(axes, b[1], b[3], b[4], b[5], b[6], iy)) is not None:
                grp.setdefault(ai, []).append(b)
        if not iy and not grp:
            sk(pan or "x_axis", "horizontal_bars_no_xaxis", bar_count=len(pbs))
        for ai, gbs in grp.items():
            if (z := axes[ai]).skip:
                continue
            if iy and _is_hmap(gbs):
                sk(z.name, "heatmap_grid_detected", cell_count=len(gbs))
                continue
            pb = [b[6] for b in gbs if b[2] > 0]
            if iy and z.mode == "linear" and ((len(pb) > 1 and max(pb) - min(pb) > 2.5) or any(_ov(a[3], a[5], b[3], b[5]) >= 0.5 and min(a[6], b[6]) - max(a[4], b[4]) <= 2.5 and a[2] * b[2] > 0 for i, a in enumerate(gbs) for b in gbs[i + 1 :])):
                sk(z.name, "stacked_bars_detected")
                continue
            for b in gbs:
                lc, hc = (b[4], b[6]) if iy else (b[3], b[5])
                chk += chk_v(b[0], b[2], z, (lc if z.sl < 0 else hc) if iy else (hc if z.sl > 0 else lc), abs(hc - lc), "data-value")
    for cid, pan, dxv, dyv, cx, cy in circs:
        for val, co, axes, iy, lb in ((dyv, cy, ya, True, "data-y"), (dxv, cx, xa, False, "data-x")):
            if val is not None and (ai := match(axes, pan, cx, cy, cx, cy, iy)) is not None and not axes[ai].skip:
                chk += chk_v(cid, val, axes[ai], co, None, lb)
    return chk


def _jload(v):
    return v if v is None or isinstance(v, (dict, list)) else (json.loads(Path(v).read_text("utf-8-sig")) if _isf(v) else None)


def reconcile_provenance(svg_path, mapping_path=None, ledger_path=None, input_dir=None, *, ledger=None, mapping=None, rel_tol=0.04, abs_tol=0.25):
    """Run Tier-B Layer 1 (raw source + ledger) and Layer 2 (SVG geometry)."""
    mo, lo = _jload(mapping_path if mapping is None else mapping), _jload(ledger_path if ledger is None else ledger)
    if mapping is None and ledger is None:
        il = isinstance(mo, dict) and bool({"sources", "parse_status"} & mo.keys()) and "elements" not in mo
        im = isinstance(lo, list) or (isinstance(lo, dict) and bool({"elements", "mark_to_cells"} & lo.keys()) and "sources" not in lo)
        if (il and (lo is None or im)) or (mo is None and im):
            lo, mo = mo, lo
    reader, edir = _make_reader(Path(input_dir) if input_dir else None, lo if isinstance(lo, dict) else None)
    warns, sk, l1, raw_n, lit_n, agg_n, l2 = [], [], 0, 0, 0, 0, 0
    if isinstance(mo, (dict, list)) and (isinstance(lo, dict) or edir):
        try:
            l1, raw_n, lit_n, agg_n = _reconcile_l1(mo, reader, warns)
        except Exception as e:
            warns.append(f"L1:{e}")
    if _isf(svg_path):
        try:
            l2 = _reconcile_l2(Path(svg_path), rel_tol, abs_tol, warns, sk)
        except Exception as e:
            warns.append(f"L2:{e}")
    return {"skipped": not (l1 or l2 or warns or sk), "layer1_checked": l1, "layer1_aggregated_checked": agg_n, "layer2_checked": l2, "raw_source_reread": raw_n > 0, "raw_rows_checked": raw_n, "raw_literal_matches": lit_n, "skipped_axes": sk, "warnings": warns}


def _cmap(fp):
    if fp not in _CMAPS:
        cps = set()
        try:
            from fontTools.ttLib import TTCollection, TTFont

            with (TTCollection if fp[-4:].lower() in (".ttc", ".otc") else TTFont)(fp, lazy=True) as o:
                for f in getattr(o, "fonts", (o,)):
                    cps.update(f.getBestCmap() or {})
        except Exception:
            pass
        _CMAPS[fp] = frozenset(cps)
    return _CMAPS[fp]


def _rfont(fam):
    if (k := fam.lower()) not in _FONTS:
        res = ""
        try:
            from matplotlib import font_manager as fm

            hits = sorted(((e.style != "normal", e.weight not in ("normal", 400), e.fname) for e in fm.fontManager.ttflist if e.name.lower() == k and _isf(e.fname)))
            res = hits[0][2] if hits else (fp if _isf(fp := fm.findfont(fm.FontProperties(family=fam), fallback_to_default=False)) else "")
        except Exception:
            pass
        _FONTS[k] = res
    return _FONTS[k]


def audit_svg_font_glyphs(svg_path, preserve_ids=None):
    """Audit scientific glyphs (U+2070..U+209F, Greek, math) via union cmap."""
    root = load_svg(svg_path)[1]
    frz_ids = {s for x in ([preserve_ids] if isinstance(preserve_ids, str) else (preserve_ids or ())) for p in str(x).split(",") if (s := p.strip())}
    fspec = lambda d: d.get("font-family") or (m.group(1) if d.get("font") and (m := re.search(r"(?i)\b\d+(?:\.\d+)?(?:px|pt|em|rem|%|mm|cm|in)(?:/\S+)?\s+(.+)$", d["font"])) else "")
    rules = [(s, fam) for s, dc in _style_rules(root) if (fam := fspec(dc))]
    def_cf, rules = next((f for s, f in reversed(rules) if s.lower() == "text"), ""), [(s, f) for s, f in rules if s.lower() != "text"]
    chk, mis, defs, warns, seen = 0, [], [], [], set()
    def go(nd, txt, full, eid):
        nonlocal chk
        cs = [(c, o) for c in txt if 0x2070 <= (o := ord(c)) <= 0x209F or 0x0370 <= o <= 0x03FF or c in _SCI]
        if not cs:
            return
        ancs = _anc(nd)
        spec = next((v for n in reversed(ancs) if (v := fspec(_sd(n)) or n.get("font-family"))), "") or next((f for s, f in reversed(rules) if _sel_ok(s, nd)), def_cf)
        ch = list(dict.fromkeys(f for p in spec.split(",") if (f := p.strip(" '\"")) and f.lower() not in _GEN_F))
        if not (ps := [(f, p) for f in ch if (p := _rfont(f))]) or not (ucm := {cp for _, p in ps for cp in _cmap(p)}):
            return
        frz, fs, sn = bool(frz_ids and any(a.get("id") in frz_ids for a in ancs)), ", ".join(ch), full.strip()[:80]
        for c, cp in cs:
            chk += 1
            if cp not in ucm and (dk := (hx := f"U+{cp:04X}", fs, sn[:40], frz)) not in seen:
                seen.add(dk)
                mis.append({"char": c, "codepoint": hx, "font_family": fs, "element_id": eid, "text_snippet": sn, **({"preserved": True} if frz else {})})
                (warns if frz else defs).append(f"Font {ps[0][0]!r} ({fs}) missing {c!r} ({hx}) in {sn[:55]!r}")
    for t in (n for n in root.iter() if _tag(n) == "text" and all(_tag(a) not in _SKIP for a in _anc(n)[:-1])):
        full, eid = _txt(t), t.get("id") or ""
        for n in t.iter():
            if (n is t or _tag(n) == "tspan") and n.text:
                go(n, n.text, full, n.get("id") or eid)
            if n is not t and n.tail:
                go(n.getparent(), n.tail, full, eid)
    return {"checked_chars": chk, "missing_glyphs": mis, "defects": defs, "warnings": warns}


def _shape_bg(e, tg, r):
    if tg in ("rect", "path") and (b := _rbb(e, r)):
        return ("b", b, (b[2] - b[0]) * (b[3] - b[1]))
    if tg in ("circle", "ellipse") and (c := _ebb(e, r)):
        return ("e", c, math.pi * c[2] * c[3])
    if tg == "polygon" and (m := _ctm(e, r)):
        try:
            vs = [_l2r(x, y, m) for x, y in _parse_points(e.get("points") or "")]
            xs, ys = zip(*vs)
            if len(vs) > 2:
                return ("p", vs, (max(xs) - min(xs)) * (max(ys) - min(ys)))
        except ValueError:
            pass


def audit_svg_design(svg_path, preserve_ids=None):
    """Tier-B audit: dup IDs, WCAG AA (<4.5), viewBox hairlines (<0.35pt), lints."""
    r = load_svg(svg_path)[1]
    frz_ids = {s for x in ([preserve_ids] if isinstance(preserve_ids, str) else (preserve_ids or ())) for p in str(x).split(",") if (s := p.strip())}
    cnt = Counter(i for e in r.xpath(".//*[@id]") if (i := e.get("id")))
    dup = sorted(k for k, v in cnt.items() if v > 1)
    warns = [f"Dup @id {k!r} ({cnt[k]}x)" for k in dup]
    vb = [_f(x) for x in (r.get("viewBox") or "").replace(",", " ").split()]
    vba, vb_pt = 0.0, 1.0
    if len(vb) == 4 and (vb[2] or 0) > 0 and (vb[3] or 0) > 0:
        vba = vb[2] * vb[3]
        scs = [w / d for w, d in ((_lpt(r.get("width"))[0], vb[2]), (_lpt(r.get("height"))[0], vb[3])) if (w or 0) > 0]
        vb_pt = math.sqrt(scs[0] * scs[1]) if len(scs) == 2 else (scs[0] if scs else 1.0)
    to_pt = lambda raw, el: None if (vp := _lpt(raw))[0] is None else (_fs(raw, vp[0]) * vb_pt if vp[1] in ("", "px") else vp[0]) * (sc if (sc := (abs(c[0] * c[3] - c[1] * c[2]) ** 0.5 if (c := _ctm(el, r)) else 1.0)) > 1e-6 else 1.0)
    in_p = lambda px, py, vs: sum(((yi > py) != (yj > py)) and px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi for (xi, yi), (xj, yj) in zip(vs, vs[-1:] + vs[:-1])) % 2 == 1
    blend = lambda rgb, a, bg: tuple(int(round(c * a + bc * (1.0 - a))) for c, bc in zip(rgb, bg)) if a < 0.999 else rgb
    clmp = lambda v: 1.0 if v is None else max(0.0, min(1.0, v))
    bg0, bgs, lc, th, asc_m, snakes, sups, fpts, ppts, st = (255, 255, 255), [], [], [], 0, [], [], [], [], [(r, "", 1.0, False, False)]
    hit_bg = lambda px, py: next((cl for kd, g, cl in reversed(bgs) if (kd == "b" and g[0] <= px <= g[2] and g[1] <= py <= g[3]) or (kd == "e" and ((px - g[0]) / g[2]) ** 2 + ((py - g[1]) / g[3]) ** 2 <= 1) or (kd == "p" and in_p(px, py, g))), bg0)
    while st:
        e, acid, eop, is_frz, is_wm = st.pop()
        if not _is_el(e) or (tg := _tag(e)) in _SKIP or _sp(e, "display").lower() == "none" or _sp(e, "visibility").lower() == "hidden" or (op := eop * clmp(_f(_sp(e, "opacity")))) <= 0:
            continue
        eid, cid = e.get("id"), f"{acid} {e.get('id') or ''} {e.get('class') or ''}".lower()
        frz, wm = is_frz or bool(eid and eid in frz_ids), is_wm or ("watermark" in (eid or "").lower())
        if (fa := _rgba(_sp(e, "fill"))) and (al := fa[3] * clmp(_f(_sp(e, "fill-opacity"))) * op) > 0 and (sb := _shape_bg(e, tg, r)):
            if sb[0] == "b" and vba > 0 and sb[2] >= 0.85 * vba and not bgs:
                bg0 = blend(fa[:3], al, bg0)
            elif sb[2] > 4 and al >= 0.05:
                g = sb[1]
                cx, cy = (0.5 * (g[0] + g[2]), 0.5 * (g[1] + g[3])) if sb[0] == "b" else ((g[0], g[1]) if sb[0] == "e" else (sum(p[0] for p in g) / len(g), sum(p[1] for p in g) / len(g)))
                bgs.append((sb[0], g, blend(fa[:3], al, hit_bg(cx, cy) if al < 0.999 else bg0)))
        if tg == "text" and (txt := _txt(e).strip()):
            asc_m += len(re.findall(r"(?:^|[\s(=,;:\[])-(\d)", txt))
            ct = _FILE_TOK_RE.sub(" ", _URL_TOK_RE.sub(" ", txt))
            if re.search(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+){2,}\b", ct) and txt[:60] not in snakes and len(snakes) < 20:
                snakes.append(txt[:60])
            if _SUP_LOG_RE.search(txt) and txt[:60] not in sups and len(sups) < 20:
                sups.append(txt[:60])
            fs_s = _ip(e, "font-size")
            if (efs := to_pt(fs_s, e)) is not None:
                if re.search(r"suptitle|(?:fig(?:ure)?|main)_title", cid):
                    fpts.append(efs)
                elif len(txt) > 2 and re.search(r"(?:panel|ax(?:es)?|subplot)_title", cid):
                    ppts.append(efs)
            if not (frz or wm) and (fwa := _rgba(fw) if (fw := _ip(e, "fill")) else (0, 0, 0, 1.0)) and (tal := fwa[3] * clmp(_f(_ip(e, "fill-opacity"))) * op) > 0:
                bg = bg0
                if (xy := _txy(e, r)):
                    fs, bl = _fs(fs_s, 8.0) or 8.0, _ip(e, "dominant-baseline").lower()
                    px = xy[0] + {"end": -2, "middle": 0}.get(_ip(e, "text-anchor").lower(), 2)
                    dy = _s(e.get("dy") or next((c.get("dy") for c in e if _tag(c) == "tspan" and c.get("dy")), ""))
                    py = xy[1] if bl in ("central", "middle") else xy[1] + (0.35 * fs if bl in ("hanging", "text-before-edge") else _fs(dy, 0.0) * (fs if dy.lower().endswith("em") else 1) - 0.3 * fs)
                    bg = hit_bg(px, py)
                fg = blend(fwa[:3], tal, bg)
                if (rt := _wcag(fg, bg)) < 4.5 and len(lc) < 25:
                    lc.append({"id": eid, "text": txt[:50], "fg_rgb": list(fg), "bg_rgb": list(bg), "contrast_ratio": round(rt, 2)})
                    warns.append(f"Low contrast {rt:.2f} (<4.5) on {txt[:30]!r}")
        if tg in _SHAPES and (sr := _rgb(_sp(e, "stroke"))) and _vis(so := _sp(e, "stroke-opacity")):
            gd = "grid" in cid or (sr[0] == sr[1] == sr[2] >= 195 and (_sp(e, "stroke-dasharray") or (_f(so) or 1) <= 0.5))
            if not gd and (sw := to_pt(_sp(e, "stroke-width"), e)) and 0 < sw < 0.35 and len(th) < 25:
                th.append({"id": eid, "tag": tg, "stroke_width_pt": round(sw, 3)})
                warns.append(f"Hairline {sw:.3f}pt on <{tg} id={eid!r}>")
        st.extend((c, cid, op, frz, wm) for c in reversed(e))
    inv_t = bool(fpts and ppts and max(ppts) > max(fpts) + 0.1)
    warns.extend(f"Advisory: {m}" for ok, m in ((asc_m, f"{asc_m} ASCII minus '-'"), (inv_t, f"inverted titles ({max(ppts, default=0):.1f}>{max(fpts, default=0):.1f}pt)"), (snakes, f"snake_case: {snakes[:3]}"), (sups, f"Use subscript log₁₀, not superscript log¹⁰: {sups[:3]}")) if ok)
    return {"duplicate_ids": dup, "low_contrast": lc, "thin_strokes": th, "ascii_minus_count": asc_m, "inverted_title_hierarchy": inv_t, "raw_snake_case_labels": snakes, "superscript_log": sups, "warnings": warns}


def _cell_key(el, row_override=None):
    rv = el.get("source_row") if row_override is None else row_override
    ps = [f"{px}{sv}" for v, px in ((el.get("source_file"), ""), (el.get("source_sheet") or el.get("sheet"), ""), (rv, "row="), (el.get("source_col"), "col=")) if (sv := _s(v))]
    return ":".join(ps or ([f"entity={_s(el['entity'])}"] if el.get("entity") is not None else ()))


def _cell_keys(el):
    srows, _ = _explicit_rows(el, max_span=5000)
    if srows:
        out = [ck for r in srows if (ck := _cell_key(el, r))]
        if (base := _cell_key(el)) and base not in out:
            out.append(base)
        return out, srows
    return ([ck] if (ck := _cell_key(el)) else []), []


def reverse_lookup(mapping, *, mark=None, cell=None, row=None, ledger=None, input_dir=None):
    """Trace SVG mark IDs <-> source file/sheet/row/col/value/raw literal."""
    if (mo := _jload(mapping)) is None:
        raise FileNotFoundError(f"Mapping not found: {mapping!r}")
    lo, isd = _jload(ledger), isinstance(mo, dict)
    nd = lambda k: {str(x): [str(y) for y in (v if isinstance(v, list) else [v])] for x, v in (mo.get(k) or {}).items()} if isd else {}
    m2c, c2m, by_id = nd("mark_to_cells"), nd("cell_to_marks"), {}
    for el in (mo.get("elements") if isd else mo) or ():
        if isinstance(el, dict) and (sid := _s(el.get("svg_id"))):
            by_id.setdefault(sid, []).append(el)
            for ck in _cell_keys(el)[0]:
                ck in m2c.setdefault(sid, []) or m2c[sid].append(ck)
                sid in c2m.setdefault(ck, []) or c2m[ck].append(sid)
    reader = _make_reader(Path(input_dir) if input_dir else None, lo if isinstance(lo, dict) else None)[0]
    mq, cq, rq = _s(mark) or None, _s(cell) or None, None if row is None else int(row)
    exact, aids = bool(cq and cq in c2m), set(m2c) | set(by_id)
    cids = (aids & {mq}) if mq else aids
    if cq:
        cids &= set(c2m[cq]) if exact else {s for ck, ss in c2m.items() if cq.lower() in ck.lower() for s in ss}
    hits = []
    for sid in sorted(cids):
        recs, scs = by_id.get(sid) or [{"svg_id": sid}], m2c.get(sid, [])
        for rec in recs:
            rn, (rk_l, srows) = _ti(rec.get("source_row")), _cell_keys(rec)
            chk_ks = rk_l if len(recs) > 1 and rk_l else scs
            if rq is not None and rn != rq and rq not in srows and not any((km := re.search(r"(?:^|:)row=(\d+)(?:$|:)", k)) and int(km.group(1)) == rq for k in chk_ks):
                continue
            if cq and len(recs) > 1 and rk_l and not any((k == cq if exact else cq.lower() in k.lower()) for k in rk_l):
                continue
            sf, sc, sh = _s(rec.get("source_file")) or None, _s(rec.get("source_col")) or None, _s(rec.get("source_sheet") or rec.get("sheet")) or None
            rlit = rec["raw"] if "raw" in rec else rec.get("raw_value")
            if rlit is None and sf and sc and rn and rn > 0 and (res := reader(sf, rn, sc, sh or ""))[0]:
                rlit = _s(res[1])
            rcs = rk_l if rk_l and len(recs) > 1 else (list(scs) or rk_l)
            row_hit = {"svg_id": sid, "cell_keys": rcs, "source_file": sf, "source_sheet": sh, "source_row": rn, "source_col": sc, "value": rec.get("value"), "sd": rec.get("sd"), "raw_literal": rlit, "derived": bool(rec.get("derived"))}
            if srows:
                row_hit["source_rows"] = srows
            hits.append(row_hit)
    return {"query": {"mark": mq, "cell": cq, "row": rq}, "match_count": len(hits), "marks": sorted({h["svg_id"] for h in hits}), "cells": sorted({c for h in hits for c in h["cell_keys"]}), "matches": hits}


def main():
    ap = argparse.ArgumentParser(description="Provenance reconciler, glyph & design auditor (v2.2).")
    for fl in "--svg --ledger --mapping --input-dir --out --preserve-ids --mark --cell".split():
        ap.add_argument(fl, default="")
    for fl in "--glyphs --design --reverse-lookup".split():
        ap.add_argument(fl, action="store_true")
    for fl, tp, dv in (("--row", int, None), ("--rel-tol", float, 0.04), ("--abs-tol", float, 0.25)):
        ap.add_argument(fl, type=tp, default=dv)
    a = ap.parse_args()
    emit = lambda o, rc=0: (a.out and not rc and _wjson(a.out, o), safe_print_json(o), rc)[2]
    idir, sp, rep = Path(a.input_dir) if a.input_dir else None, Path(a.svg) if a.svg else None, {}
    if a.reverse_lookup:
        if not _isf(a.mapping):
            return emit({"error": "Valid --mapping required"}, 2)
        rl = reverse_lookup(a.mapping, mark=a.mark, cell=a.cell, row=a.row, ledger=a.ledger if _isf(a.ledger) else None, input_dir=idir)
        if not (a.svg or a.glyphs or a.design):
            return emit(rl)
        rep["reverse_lookup"] = rl
    lo, mo = _jload(a.ledger), _jload(a.mapping)
    if lo is not None or mo is not None or (sp and not (a.glyphs or a.design)):
        rep["provenance"] = reconcile_provenance(sp, mo, lo, idir, rel_tol=a.rel_tol, abs_tol=a.abs_tol)
    if _isf(sp):
        if a.glyphs:
            rep["glyphs"] = audit_svg_font_glyphs(sp, a.preserve_ids.split(","))
        if a.design:
            rep["design"] = audit_svg_design(sp, a.preserve_ids.split(",") if a.preserve_ids else None)
    return emit(rep or {"skipped": True})


if __name__ == "__main__":
    raise SystemExit(main())
