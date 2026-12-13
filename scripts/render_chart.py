#!/usr/bin/env python3
"""Spec-to-chart CLI (v6.0.0)."""
import argparse, inspect, json, os, re, subprocess, sys
from pathlib import Path
sys.dont_write_bytecode = True
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from ingest import detect_ref_sources, format_elapsed, has_match, humanize_label, normalize_panel_inputs, pack_json_lines, read_json, resolve_contract_aliases, run_verify_cli, write_json
CJK_RE, RICH_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]"), re.compile(r"(?<!\*)\*[A-Za-z][^*\n<>;=,]*?\*(?!\*)")
VALID_TYPES = frozenset("bar grouped_bar hbar line scatter scatter_ols heatmap box violin".split())
PALETTE = "#0072B2 #E69F00 #009E73 #D55E00 #CC79A7 #56B4E9".split()
def _filter_tpl(block, flags):
    kept, stack = [], []
    for line in block.strip().splitlines():
        if line.startswith("@IF "):
            stack.append(all(ch in flags for ch in line[4:].strip()))
        elif line == "@END":
            stack and stack.pop()
        elif all(stack):
            tags, sep, body = line[1:].partition(":") if line.startswith("@") else ("", "", line)
            (not sep or all(ch in flags for ch in tags)) and kept.append(body)
    return "\n".join(kept)
def normalize_spec(raw_spec, input_dir, output_dir=None, work_dir=None):
    if not isinstance(raw_spec, dict) or not isinstance(raw_spec.get("panels"), list) or not raw_spec["panels"]:
        raise ValueError("Need 'panels'")
    case_doc = read_json(input_dir / "case.json", {}) or {}
    aliases = resolve_contract_aliases(case_doc)
    req_files, cons, panels = (aliases.get("required_files") or ()), (case_doc.get("constraints") or aliases.get("figure_spec") or {}), []
    for index, item in enumerate(raw_spec["panels"]):
        if not isinstance(item, dict):
            raise ValueError(f"Panel {index} bad")
        ptype = {"grouped_bar": "bar", "scatter": "scatter_ols"}.get(raw_t := str(item.get("type") or "bar").strip().lower(), raw_t)
        if ptype not in VALID_TYPES:
            raise ValueError(f"Bad type '{ptype}'")
        panel = {**item, "type": ptype, "id": str(item.get("id") or f"panel_{chr(97 + index)}")}
        panel.setdefault("label", chr(65 + index)) if len(raw_spec["panels"]) > 1 else None
        normalize_panel_inputs(panel, ptype, input_dir, output_dir, work_dir)
        panels.append(panel)
    spec_g, layout, count = raw_spec.get, dict(raw_spec.get("layout") or {}), len(panels)
    cols = max(1, int(layout.get("cols") or (count if count <= 3 else 2)))
    layout.update(rows=(rows := max(1, int(layout.get("rows") or ((count + cols - 1) // cols)))), cols=cols)
    width_mm = float(spec_g("width_mm") or cons.get("width_mm") or cons.get("target_width_mm") or (180.0 if cols >= 2 else 125.0))
    req = {sfx: next((str(name) for name in req_files if str(name).lower().endswith(sfx)), "") for sfx in ".svg .pdf .png .pptx .py".split()}
    out_svg = str(spec_g("out_svg") or req[".svg"] or "figure.svg")
    stem = Path(out_svg).stem
    has_cjk = bool(spec_g("cjk")) or has_match({key: val for key, val in raw_spec.items() if not key.startswith("pptx_")}, CJK_RE) or any(cand.is_file() and cand.suffix.lower() in ".csv .tsv .json .txt".split() and CJK_RE.search(cand.read_bytes()[:8192].decode("utf-8", "ignore")) for panel in panels if (sname := str(panel.get("source_file") or "").strip()) for cand in (input_dir / sname, input_dir / "materials" / Path(sname).name))
    fw_ch, foot_txt, ref_srcs = max(58, int((width_mm - 14.0) * 2.835 / (5.8 if has_cjk else 4.3))), humanize_label(spec_g("footnote") or "", True), detect_ref_sources(raw_spec, panels, input_dir)
    foot_lns = sum(max(1, (len(seg) + fw_ch - 1) // fw_ch) for seg in foot_txt.splitlines()) if foot_txt else 0
    chrome_mm = (14.5 if spec_g("subtitle") else (7.0 if spec_g("title") else 2.0)) + ((10.5 if spec_g("legend_title") else 7.5) if spec_g("shared_legend") else 0.0) + (3.6 * foot_lns + 3.5 if foot_lns else 0.0)
    base_h = (72.0 if width_mm <= 135 else 118.0) if rows == 1 else 68.0 * rows
    height_mm = max(float(spec_g("height_mm") or 0.0), base_h if rows == 1 else max(142.0, 84.0 * rows), chrome_mm + base_h)
    return {**raw_spec, **({"footnote": foot_txt} if foot_txt else {}), **({"ref_sources": ref_srcs} if ref_srcs else {}), "panels": panels, "layout": layout, "width_mm": round(width_mm, 2), "height_mm": round(height_mm, 2), "dpi": max(150, int(spec_g("dpi") or cons.get("dpi") or 300)), "cjk": has_cjk, "palette": list(spec_g("palette") or PALETTE), "out_svg": out_svg, **{f"out_{ext}": str(spec_g(f"out_{ext}") or req[f".{ext}"] or f"{stem}.{ext}") for ext in ("pdf", "png")}, "out_pptx": str(raw_spec["out_pptx"]) if "out_pptx" in raw_spec else req[".pptx"], "out_mapping": str(spec_g("out_mapping") or "element_mapping.json"), "out_script": str(spec_g("out_script") or req[".py"] or "build_figure.py")}
CORE_TPL = '''#!/usr/bin/env python3
"""Standalone figure generator."""
from __future__ import annotations
import argparse, csv, hashlib, io, json, math, os, re, shutil, subprocess, sys, textwrap
from pathlib import Path
from xml.etree import ElementTree as ET
sys.dont_write_bytecode = True
os.environ["SOURCE_DATE_EPOCH"] = "946684800"
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt, numpy as np
NA_SET = frozenset("na n/a nr nan none null missing - -- \\u2014".split() + [""])
CTRL_SET = frozenset("control ctrl vehicle baseline wt mock pbs saline sham 对照组 空白对照".split())
ITAL_KW, ERR_KW = {"fontstyle": "italic", "fontfamily": "DejaVu Sans"}, {"fmt": "none", "elinewidth": 0.95, "capsize": 2.8, "zorder": 3}
@T:MARKERS, MK_KW = "os^DvPX", {"ms": 5.2, "mec": "white", "mew": 0.6}
SUP_MAP, SUB_MAP = str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"), str.maketrans("0123456789+-", "₀₁₂₃₄₅₆₇₈₉₊₋")
QUAL_RE, PM_RE = re.compile(r"^\\s*([<>]=?|\\u2264|\\u2265)\\s*(.+)$"), re.compile(r"^\\s*([+-\\u2212]?\\d[\\d.,]*(?:[eE][+-]?\\d+)?)\\s*(?:\\u00b1|\\+/-)")
ITAL_RE, CJK_RE, RICH_RE = re.compile(r"^\\*([^*\\n]+)\\*$"), re.compile(r"[\\u3400-\\u4dbf\\u4e00-\\u9fff\\uf900-\\ufaff]"), re.compile(r"(?<!\\*)\\*[A-Za-z][^*\\n<>;=,]*?\\*(?!\\*)")
def fmt_minus(text):
    clean = re.sub(r"\\^\\{([0-9+-]+)\\}", lambda hit: hit[1].translate(SUP_MAP), re.sub(r"(?<!/)\\+/-(?!/)", "\\u00b1", str(text or "")))
    return re.sub(r"(?<![A-Za-z0-9_])-(?=\\d|\\.)", "\\u2212", re.sub(r"_\\{([0-9+-]+)\\}", lambda hit: hit[1].translate(SUB_MAP), clean))
def parse_num(raw_val, eu_dec=False):
    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
        return (None, "") if (math.isnan(raw_val) or math.isinf(raw_val)) else (float(raw_val), "")
    text = "" if (raw_val is None or isinstance(raw_val, bool)) else str(raw_val).strip()
    lower_txt = text.lower()
    if lower_txt in ("nd", "n.d.") or lower_txt in NA_SET:
        return None, ("ND" if lower_txt in ("nd", "n.d.") else "")
    if lower_txt in ("<lod", "<loq", "bloq", "bdl") or QUAL_RE.match(text):
        return None, text
    clean = ((match_obj := PM_RE.match(text)) and match_obj[1] or text).replace("\\u2212", "-").rstrip("%").strip()
    is_eu = "," in clean and "." not in clean and (eu_dec or (len(parts := clean.split(",")) == 2 and len(parts[1]) != 3))
    try:
        return (None, "") if (math.isnan(parsed_num := float(clean.replace(",", "." if is_eu else ""))) or math.isinf(parsed_num)) else (parsed_num, "")
    except ValueError:
        return None, ""
def pget(panel, *keys, dflt=""):
    return next((str(panel[field_key]).strip() for field_key in keys if panel.get(field_key) not in (None, "")), dflt)
def cell_str(record, col_name):
    return str(record.get(col_name, "")).strip() if (record and col_name) else ""
def col_num(record, col_name, eu_dec=False):
    return parse_num(record.get(col_name), eu_dec)[0] if (record and col_name) else None
def fmt_val(value, decs=2):
    return "0.0" if abs(value) < 1e-12 else fmt_minus(f"{value:.{decs}f}".rstrip("0").rstrip(".") if decs > 2 else f"{value:.{decs}f}")
def pick_color(label, index, palette, cmap):
    return str(cmap[index % len(cmap)]) if (isinstance(cmap, list) and cmap) else (str(cmap[label]) if isinstance(cmap, dict) and label in cmap else ("#64748B" if label.strip().lower() in CTRL_SET else palette[index % len(palette)]))
def order_vals(rows, column, seed=()):
    return list(dict.fromkeys([str(item).strip() for item in (seed or ()) if str(item).strip()] + [value for record in rows if (value := cell_str(record, column))]))
def add_mark(marks, panel, svg_id, kind, series, row_num, col_name, value, **extra):
    base = {"svg_id": svg_id, "panel": panel["id"], "kind": kind, "series": series, "source_file": pget(panel, "source_file"), "source_sheet": pget(panel, "sheet"), "source_row": row_num, "source_col": col_name, "value": round(float(value), 6) if value is not None else None}
    marks.append({**base, **{field_key: value for field_key, value in extra.items() if (value is not None and value != "") or field_key in ("ci_low", "ci_high")}})
def find_src(rel_path, dirs):
    if not (clean := str(rel_path or "").strip()):
        return None
    in_dir, work_dir, out_dir = dirs
    if clean.startswith(("out:", "work:")):
        return candidate if (candidate := (out_dir if clean.startswith("out:") else work_dir) / clean.split(":", 1)[1]).is_file() else None
    return next((target for base in (in_dir, in_dir / "materials", work_dir, work_dir / "updated_inputs", out_dir) for target in (base / clean, base / Path(clean).name) if target.is_file()), Path(clean) if Path(clean).is_file() else None)
'''
READERS_TPL = '''
@IF F
def apply_filters(rows, panel):
    p_get = panel.get
    def norm_v(raw_v):
        text = str("" if raw_v is None else raw_v).strip()
        return f"{float(text):g}" if re.fullmatch(r"[+-]?(?:0|[1-9]\\d*)(?:\\.\\d+)?", text) else text
    for edit in p_get("cell_overrides") or ():
        trow, tcol = int(edit.get("row") or 0), str(edit.get("col") or "")
        for rec in rows:
            if int(rec.get("__row__") or 0) == trow and tcol:
                rec[tcol] = edit.get("value")
    inc_s, exc_s = ({col_k: ({norm_v(item) for item in val_f} if isinstance(val_f, list) else {norm_v(val_f)}) for col_k, val_f in (flt if isinstance(flt, dict) else {}).items()} for flt in (p_get("filter"), p_get("exclude")))
    return [rec for rec in rows if all(norm_v(rec.get(col_k, "")) in want for col_k, want in inc_s.items()) and not any(norm_v(rec.get(col_k, "")) in ban for col_k, ban in exc_s.items())]
@END
@IF C
def read_csv_rows(src_path):
    raw_bytes, text = src_path.read_bytes(), ""
    for codec in (("utf-16",) if raw_bytes.startswith((b"\\xff\\xfe", b"\\xfe\\xff")) else ("utf-8-sig", "gb18030", "latin-1")):
        try:
            text = raw_bytes.decode(codec)
            break
        except UnicodeDecodeError:
            pass
    delim = "\\t" if src_path.suffix.lower() == ".tsv" else (";" if text[:2048].count(";") > text[:2048].count(",") else ",")
    hdrs = [str(cell).strip() for cell in parsed[0]] if (parsed := list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))) else []
    return [{hdrs[index]: (vals[index] if index < len(vals) else "") for index in range(len(hdrs)) if hdrs[index]} | {"__row__": rnum} for rnum, vals in enumerate(parsed[1:], 2) if any(str(cell).strip() for cell in vals)], delim == ";"
@END
@IF X
def read_xlsx_rows(src_path, panel):
    import openpyxl
    book = openpyxl.load_workbook(str(src_path), data_only=True, read_only=True)
    sname = pget(panel, "sheet", dflt=book.sheetnames[0])
    raw_rows = list(book[sname if sname in book.sheetnames else book.sheetnames[0]].iter_rows(values_only=True))
    book.close()
    hidx = int(panel.get("header_row") or 1) - 1
    hdrs = [str(cell).strip() if cell is not None else "" for cell in raw_rows[hidx]] if 0 <= hidx < len(raw_rows) else []
    return [{hdrs[index]: (vals[index] if index < len(vals) else None) for index in range(len(hdrs)) if hdrs[index]} | {"__row__": rnum} for rnum, vals in enumerate(raw_rows[hidx + 1 :], hidx + 2) if any(cell is not None and str(cell).strip() for cell in vals)]
@END
@IF J
def find_json_rows(payload, tkey=""):
    if isinstance(payload, list) and payload and all(isinstance(row, dict) for row in payload):
        return [dict(row) for row in payload]
    if isinstance(payload, dict):
        items = ([(tkey, payload[tkey])] if tkey in payload else []) + list(payload.items())
        return next((found for field_key, child in items if (not tkey or field_key == tkey or tkey.endswith("." + field_key)) and (found := find_json_rows(child, ""))), next((found for child in payload.values() if (found := find_json_rows(child, tkey))), []))
    return []
@END
def load_rows(panel, dirs):
    """Load live rows."""
@J:    if (oname := pget(panel, "override_json")) and (opath := find_src(f"out:{oname}", dirs) or find_src(oname, dirs)):
@J:        if found := find_json_rows(json.loads(opath.read_text("utf-8")), pget(panel, "table_key")):
@J:            rows = [{**item, "__row__": item.get("source_row", item.get("row", index))} for index, item in enumerate(found, 2)]
@J:            return (apply_filters(rows, panel) if "apply_filters" in globals() else rows), False
    src_path, rows, eu_dec = find_src(pget(panel, "source_file"), dirs), [], False
@C:    if src_path and src_path.suffix.lower() in (".csv", ".tsv"):
@C:        rows, eu_dec = read_csv_rows(src_path)
@X:    if not rows and src_path and src_path.suffix.lower() in (".xlsx", ".xlsm"):
@X:        rows = read_xlsx_rows(src_path, panel)
@J:    if not rows and src_path and src_path.suffix.lower() == ".json":
@J:        rows = [{**item, "__row__": item.get("source_row", item.get("row", index))} for index, item in enumerate(find_json_rows(json.loads(src_path.read_text("utf-8-sig")), pget(panel, "table_key")), 1)]
    if not rows and isinstance(panel.get("data"), list):
        rows = [{**item, "__row__": int(item.get("source_row") or item.get("row") or index)} for index, item in enumerate(panel["data"], 2)]
@F:    rows = apply_filters(rows, panel)
    return rows, eu_dec
'''
HELPERS_TPL = '''
@IF E
def calc_err(val_num, std_val, low_val, high_val):
    if (low_val is not None or high_val is not None) and (low_val is None or low_val <= val_num) and (high_val is None or high_val >= val_num):
        yerr = [[max(0.0, val_num - low_val) if low_val is not None else 0.0], [max(0.0, high_val - val_num) if high_val is not None else 0.0]]
        ci_kw = {"ci_low": round(low_val, 6) if low_val is not None else None, "ci_high": round(high_val, 6) if high_val is not None else None}
        return yerr, (high_val if high_val is not None else val_num), ci_kw
    return (([std_val], val_num + std_val, {}) if (std_val is not None and std_val > 0) else (None, val_num, {}))
@END
@IF R
def draw_rich(host, pos_x, pos_y, text, fsize, weight, group_id, xy_coords="axes fraction", align=(0.5, 0.0), subtitle="", max_ch=62):
    from matplotlib.offsetbox import AnnotationBbox, HPacker, TextArea, VPacker
    adj_fs, rows = (min(fsize, 9.8 if "figure" in xy_coords else 8.8) if len(text.replace("*", "")) > (50 if "figure" in xy_coords else 26) else fsize), []
    for line_txt, line_fs, line_wt, line_col, lim in ((text, adj_fs, weight, "#0F172A", max_ch), (subtitle, 8.8, "normal", "#475569", max_ch + 24)):
        masked = RICH_RE.sub(lambda match: match.group(0).replace(" ", "\\x00"), line_txt) if line_txt else ""
        for sub_ln in ([line_s.replace("\\x00", " ") for line_s in textwrap.fill(masked, width=lim).splitlines()] if (line_txt and len(line_txt.replace("*", "")) > lim) else ([line_txt] if line_txt else ())):
            boxes = []
            for chunk in re.split(f"({RICH_RE.pattern})", sub_ln):
                ital = chunk.startswith("*") and chunk.endswith("*") and len(chunk) > 2
                boxes.append(TextArea(chunk[1:-1] if ital else chunk, textprops={"fontsize": line_fs, "fontweight": line_wt, "fontstyle": "italic" if ital else "normal", "color": line_col, **({"fontfamily": "DejaVu Sans"} if ital and not CJK_RE.search(chunk) else {})})) if chunk else None
            rows.append(HPacker(children=boxes, align="baseline", pad=0.0, sep=1.2)) if boxes else None
    if rows:
        host.add_artist(AnnotationBbox(VPacker(children=rows, align="center", pad=0.0, sep=5.4) if len(rows) > 1 else rows[0], (pos_x, pos_y), xycoords=xy_coords, frameon=False, box_alignment=align, gid=group_id))
@END
@IF G
def log_tick_fmt(value, _pos):
    expo = math.log10(value) if value > 0 else 0.0
    return "" if value <= 0 else (f"10{str(int(round(expo))).translate(SUP_MAP)}" if abs(expo - round(expo)) < 1e-6 else fmt_val(value, 2))
@END
def style_axis(axis, panel, is_hm=False):
    """Style axis and annotations."""
    axis.set_gid(panel["id"])
    if not is_hm:
        axis.spines[["top", "right"]].set_visible(False)
        axis.set_axisbelow(True)
        axis.grid(axis="y", color="#E2E8F0", lw=0.65, ls="--", alpha=0.85)
    axis.tick_params(axis="both", labelsize=8.5, length=3.5, width=0.8, colors="#1E293B")
    p_get, ttl_w, yl_w = panel.get, max(24, int(float(SPEC["width_mm"]) / (n_col := max(int(SPEC["layout"]["cols"]), 1)) * 0.34)), (18 if int(SPEC["layout"]["rows"]) >= 2 else 26)
    axis.text(-0.09 if n_col == 1 else -0.13, 1.09, str(panel["label"]), transform=axis.transAxes, fontsize=11.5, fontweight="bold", va="bottom", ha="left", color="#0F172A", gid=f"{panel['id']}_label") if p_get("label") else None
    for field, setter, fsize, weight, title_pad in (("title", axis.set_title, 10.0, "bold", 8), ("xlabel", axis.set_xlabel, 9.0, "normal", 5), ("ylabel", axis.set_ylabel, 9.0, "normal", 5)):
        if text := fmt_minus(p_get(field) or "").strip():
            match_obj = ITAL_RE.match(text)
@R:            if field == "title" and "*" in text and not match_obj:
@R:                axis.set_title(" \\n " if len(text.replace("*", "")) > ttl_w else " ", fontsize=8.8 if len(text.replace("*", "")) > ttl_w - 2 else fsize, pad=10)
@R:                draw_rich(axis, 0.5, 1.07, text, fsize, weight, f"rich_text_{panel['id']}_title", max_ch=ttl_w)
@R:                continue
            body = match_obj[1] if match_obj else text.replace("*", "")
            body = textwrap.fill(body, width=lim_w) if (field in ("title", "ylabel") and len(body) > (lim_w := yl_w if field == "ylabel" else ttl_w) + 2 and not match_obj) else body
            adj_fs = (8.8 if len(body) > ttl_w - 2 else fsize) if field == "title" else (8.2 if field == "ylabel" and "\\n" in body else fsize)
            tkw = {"fontweight": weight, "pad": title_pad, "color": "#0F172A"} if field == "title" else {"labelpad": title_pad, "linespacing": 1.48 if field == "ylabel" else 1.2}
            setter(body, fontsize=adj_fs, fontstyle="italic" if match_obj else "normal", **({"fontfamily": "DejaVu Sans"} if match_obj and not CJK_RE.search(body) else {}), **tkw)
@IF G
    from matplotlib.ticker import FuncFormatter
    for ax_k, setter, ax_o in (("xscale", axis.set_xscale, axis.xaxis), ("yscale", axis.set_yscale, axis.yaxis)):
        if str(p_get(ax_k) or "").lower() == "log":
            setter("log")
            ax_o.set_major_formatter(FuncFormatter(log_tick_fmt))
@END
@IF O
    [setter(*panel[lim_k]) for lim_k, setter in (("xlim", axis.set_xlim), ("ylim", axis.set_ylim)) if p_get(lim_k)]
    for rspec in p_get("reflines") or ():
        ref = {"y": rspec} if isinstance(rspec, (int, float)) else dict(rspec)
        rkw = {"color": str(ref.get("color") or "#64748B"), "ls": str(ref.get("ls") or "--"), "lw": 0.9, "zorder": 2}
        [fn(float(ref[key])) for key, fn in (("y", lambda val: axis.axhline(val, **rkw)), ("x", lambda val: axis.axvline(val, **rkw))) if ref.get(key) is not None]
    xt_lbls = [lbl.get_text().strip().lower() for lbl in axis.get_xticklabels()]
    for aidx, ann in enumerate(p_get("annotations") or ()):
        if atext := fmt_minus(ann.get("text") or ""):
            raw_x = ann.get("x")
            x_pos = parse_num(raw_x)[0]
            x_pos = float(xt_lbls.index(raw_x.strip().lower())) if (x_pos is None and isinstance(raw_x, str) and raw_x.strip().lower() in xt_lbls) else x_pos
            if x_pos is not None and (y_pos := parse_num(ann.get("y"))[0]) is not None:
                dup_na, lsp_a, ann_g = (atext.strip().upper() in ("SD NR", "NA", "ND") and any(txt_a.get_text().strip().upper() in ("SD NR", "NA", "ND", "N/A") and abs(txt_a.get_position()[0] - x_pos) < 0.65 for txt_a in axis.texts)), (1.55 if CJK_RE.search(atext) else 1.25), ann.get
                axis.text(x_pos, y_pos, atext.replace("*", ""), gid=f"annot_{panel['id']}_{aidx}", fontsize=max(7.2, float(ann_g("fontsize") or 8.0)), ha=str(ann_g("ha") or "center"), va=str(ann_g("va") or "bottom"), color=str(ann_g("color") or "#1E293B"), linespacing=lsp_a) if not dup_na else None
@END
def add_leg(axis, panel, count, legend_loc="best"):
    if count > 1 and (p_get := panel.get)("legend", not SPEC.get("shared_legend")) and (pair := axis.get_legend_handles_labels())[0]:
        lkw = {"loc": "upper center", "bbox_to_anchor": (0.5, -0.18), "ncol": min(count, 2)} if (panel["type"] == "hbar" and (not p_get("legend_loc") or max(map(len, pair[1])) > 18)) else {"loc": str(p_get("legend_loc") or legend_loc)}
        lgid = f"legend_{panel['id']}" if any(leg.get_gid() == "legend" for leg in [*axis.figure.legends, *(ax_i.get_legend() for ax_i in axis.figure.axes if ax_i.get_legend() is not None)]) else "legend"
        axis.legend(pair[0], [textwrap.fill(lbl, width=30) for lbl in pair[1]], frameon=False, fontsize=7.8, labelspacing=0.32, title=p_get("legend_title") or None, title_fontsize=7.8, **lkw).set_gid(lgid)
def tag_and_map(svg_p, map_p, marks, spec, dirs):
    """Tag SVG marks and write mapping."""
    [ET.register_namespace(pref, ns_uri) for pref, ns_uri in (("", "http://www.w3.org/2000/svg"), ("xlink", "http://www.w3.org/1999/xlink"))]
    root, by_id, dom_ids = ET.parse(svg_p).getroot(), {item["svg_id"]: item for item in marks if item.get("svg_id")}, set()
    layers = (("panel_", "panel"), ("legend", "legend"), ("title_", "title"), ("footnote", "footnote"), ("annot_", "annotation"), ("rich_text_", "annotation"))
    apairs = [(fkey, f"data-{fkey.replace('_', '-')}") for fkey in "panel series value source_file source_row source_col".split()]
    for elem in root.iter():
        elem_tag, elem_id = (elem.tag.split("}")[-1] if isinstance(elem.tag, str) else ""), elem.get("id", "")
        dom_ids.add(elem_id) if elem_id else None
        if elem_tag == "g" and elem_id and (layer_name := next((value for pref, value in layers if elem_id.startswith(pref)), None)):
            elem.set("data-layer", layer_name)
        if elem_id in by_id:
            elem.attrib.update({"data-layer": "data", "data-mapping-id": elem_id, **{attr_name: str(by_id[elem_id][field_key]) for field_key, attr_name in apairs if by_id[elem_id].get(field_key) not in (None, "")}})
    svg_body = re.sub(r"rotate\\(-0(?:\\.0+)?\\s+", "rotate(0 ", ET.tostring(root, encoding="unicode")).replace("\\r\\n", "\\n").rstrip()
    svg_bytes = ('<?xml version="1.0" encoding="utf-8"?>\\n' + svg_body + "\\n").encode("utf-8")
    svg_p.write_bytes(svg_bytes)
    sources = {}
    for sname in {pget(panel, "source_file") for panel in (spec.get("panels") or ()) if pget(panel, "source_file")} | set(spec.get("ref_sources") or ()):
        sources[sname] = {"file": sname, **({"size_bytes": len(raw_src := res.read_bytes()), "sha256": hashlib.sha256(raw_src).hexdigest()} if (res := find_src(sname, dirs)) and res.is_file() else {})}
@IF Y
    ref_gid = next((cand for cand in ("footnote_main", "title_main", "figure_1") if cand in dom_ids), "figure_1")
    for ref_s in spec.get("ref_sources") or ():
        ref_rows, ref_eu = load_rows(ref_p := {"id": "reference", "source_file": ref_s}, dirs)
        [add_mark(marks, ref_p, ref_gid, "reference", Path(ref_s).stem, rrec.get("__row__", ridx + 2), col_k, num_v) for ridx, rrec in enumerate(ref_rows) for col_k, raw_v in rrec.items() if col_k != "__row__" and (num_v := parse_num(raw_v, ref_eu)[0]) is not None]
@END
    cell_map, mark_map, matched = {}, {}, sum(1 for item in marks if item.get("svg_id") in dom_ids)
    for mark in marks:
        if (sfile := pget(mark, "source_file")) and (srow := mark.get("source_row")) is not None and (scol := pget(mark, "source_col")):
            mark_map.setdefault(mark["svg_id"], []).extend(keys := [":".join(part for part in (sfile, pget(mark, "source_sheet"), str(rval), scol) if part) for rval in (srow if isinstance(srow, list) else [srow])])
            [cell_map.setdefault(ckey, []).append(mark["svg_id"]) for ckey in keys]
    payload = {"schema_version": "2.1", "svg_file": svg_p.name, "svg_sha256": hashlib.sha256(svg_bytes).hexdigest(), "sources": list(sources.values()), "element_count": len(marks), "dom_verified_count": matched, "marks": marks, "cell_to_marks": cell_map, "mark_to_cells": mark_map}
    map_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\\n", "utf-8")
@IF K
def setup_cjk(work_dir):
    import matplotlib.font_manager as font_mgr
    fdir = work_dir / ".mpl_fonts"
    for rdir in ((Path("/usr/share/fonts"), Path("/usr/local/share/fonts")) if sys.platform == "linux" else ()):
        for ttc in (sorted(rdir.rglob("*CJK*.ttc"))[:2] if rdir.is_dir() else ()):
            try:
                from fontTools.ttLib import TTCollection
                fdir.mkdir(parents=1, exist_ok=1)
                (out_otf := fdir / f"{ttc.stem}_sc.otf").is_file() or (coll := TTCollection(str(ttc))).fonts[2 if len(coll.fonts) > 2 else 0].save(str(out_otf))
                font_mgr.fontManager.addfont(str(out_otf))
            except Exception:
                pass
    fdir.is_dir() and (work_dir / ".fonts.conf").write_text(f'<fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf</include><dir>{fdir}</dir></fontconfig>\\n', "utf-8")
    ttfl, cjk_c = font_mgr.fontManager.ttflist, ("WenQuanYi Micro Hei", "SimHei", "Noto Sans CJK SC", "Noto Sans SC", "Microsoft YaHei", "PingFang SC")
    ttf_ok, all_nm = {item.name for item in ttfl if item.fname.lower().endswith(".ttf")}, {item.name for item in ttfl}
    return [font for font in cjk_c if font in ttf_ok] + [font for font in cjk_c if font in all_nm - ttf_ok] + ["DejaVu Sans", "Arial", "Liberation Sans"]
def save_cjk_pdf(svg_p, pdf_p, figure, work_dir):
    env_m = {**os.environ, **({"FONTCONFIG_FILE": str(fc_p)} if (fc_p := work_dir / ".fonts.conf").is_file() else {})}
    if not ((rsvg := shutil.which("rsvg-convert")) and subprocess.run([rsvg, "-f", "pdf", "-o", str(pdf_p), str(svg_p)], capture_output=1, env=env_m, check=0).returncode == 0 and pdf_p.is_file()):
        figure.savefig(pdf_p, metadata={"CreationDate": None, "ModDate": None})
    if pdf_p.is_file():
        raw = pdf_p.read_bytes()
        norm = re.sub(rb"(/ID\\s*\\[\\s*<)([\\da-fA-F]+)(>\\s*<)([\\da-fA-F]+)(>\\s*\\])", lambda hit: hit[1] + b"0" * len(hit[2]) + hit[3] + b"0" * len(hit[4]) + hit[5], raw)
        norm = re.sub(rb"(/(?:CreationDate|ModDate)\\s*\\()([^()]*)\\)", lambda hit: hit[1] + b"D:20000101000000Z"[: len(hit[2])].ljust(len(hit[2]), b" ") + b")", norm)
        pdf_p.write_bytes(norm) if norm != raw else None
@END
@IF N
def aggregate_nested(rows, x_col, y_col, ser_col, samp_col, eu_dec):
    """Average within SampleID."""
    by_samp, grouped, na_seen, summary = {}, {}, {}, []
    for record in rows:
        if x_key := cell_str(record, x_col):
            ser_key, rnum, (vnum, qual) = cell_str(record, ser_col), int(record.get("__row__") or 0), parse_num(record.get(y_col), eu_dec)
            if vnum is None:
                na_seen.setdefault((x_key, ser_key), []).append((rnum, qual or "ND"))
            else:
                by_samp.setdefault((x_key, ser_key, cell_str(record, samp_col)), []).append((vnum, rnum))
    for (x_key, ser_key, sid), pairs in by_samp.items():
        grouped.setdefault((x_key, ser_key), []).append((sid, sum(item[0] for item in pairs) / len(pairs), [item[1] for item in pairs]))
    for (x_key, ser_key), samps in grouped.items():
        vals, rlist, srows = [item[1] for item in samps], sorted({rnum for item in samps for rnum in item[2]}), {item[0]: sorted(item[2]) for item in samps}
        summary.append({x_col: x_key, **({ser_col: ser_key} if ser_col else {}), y_col: float(np.mean(vals)), "__sd__": float(np.std(vals, ddof=1)) if len(vals) >= 2 else None, "__rows__": rlist, "__sample_rows__": srows, "__n_samples__": len(vals), "__sample_vals__": vals, "__derived__": True})
    for (x_key, ser_key), items in na_seen.items():
        if (x_key, ser_key) not in grouped:
            summary.append({x_col: x_key, **({ser_col: ser_key} if ser_col else {}), y_col: next((qval for _, qval in items if qval), "ND"), "__rows__": sorted(rnum for rnum, _ in items), "__derived__": True})
    return summary
@END
@IF U
def aggregate_group(rows, x_col, y_col, ser_col, agg_mode, err_mode, eu_dec):
    """Aggregate replicates."""
    t_tbl, grouped, na_rows, summary = {2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365}, {}, [], []
    for rec in rows:
        if x_key := cell_str(rec, x_col):
            ser_key, rnum, (vnum, qual) = cell_str(rec, ser_col), int(rec.get("__row__") or 0), parse_num(rec.get(y_col), eu_dec)
            na_rows.append((x_key, ser_key, rnum, qual or "NA")) if vnum is None else grouped.setdefault((x_key, ser_key), []).append((vnum, rnum))
    mode, emode = str(agg_mode or "mean").lower(), str(err_mode or ("ci95_log" if str(agg_mode or "").lower() == "geomean" else "sd")).lower()
    for (x_key, ser_key), pairs in grouped.items():
        vals, rlist, lo_v, hi_v, sd_v = [item[0] for item in pairs], sorted(item[1] for item in pairs), None, None, None
        cnt, tcrit = len(vals), t_tbl.get(len(vals), 1.96)
        if cnt >= 2:
            try:
                from scipy import stats as sp_st
                tcrit = float(sp_st.t.ppf(0.975, cnt - 1))
            except Exception:
                pass
        std_raw = float(np.std(vals, ddof=1)) if cnt >= 2 else None
        if mode == "geomean" and all(val > 0 for val in vals):
            logs = np.log(np.array(vals, float))
            ctr = math.exp(mu_l := float(np.mean(logs)))
            half = tcrit * float(np.std(logs, ddof=1)) / math.sqrt(cnt) if cnt >= 2 else 0.0
            lo_v, hi_v, sd_v = (math.exp(mu_l - half), math.exp(mu_l + half), None) if (cnt >= 2 and emode in ("ci95_log", "ci95")) else (None, None, std_raw)
        elif mode == "median":
            ctr, (lo_v, hi_v) = float(np.median(vals)), ((float(np.percentile(vals, 25)), float(np.percentile(vals, 75))) if cnt >= 2 else (None, None))
        else:
            ctr, sem = float(np.mean(vals)), (std_raw / math.sqrt(cnt) if std_raw is not None else None)
            lo_v, hi_v, sd_v = (ctr - tcrit * sem, ctr + tcrit * sem, None) if (sem is not None and emode in ("ci95", "ci95_log")) else (None, None, sem if emode == "sem" else std_raw)
        summary.append({x_col: x_key, **({ser_col: ser_key} if ser_col else {}), y_col: ctr, "__sd__": sd_v, "__lo__": lo_v, "__hi__": hi_v, "__rows__": rlist, "__n__": cnt, "__derived__": True})
    return summary, na_rows
@END
'''
PANELS_TPL = '''
@IF B
def draw_bar(axis, panel, rows, eu_dec, palette, marks, dirs):
    """Render bar/grouped-bar panel."""
    p_get, is_hb, ser_cols, err_cols = panel.get, (panel["type"] == "hbar"), list(panel.get("series_cols") or ()), list(panel.get("err_cols") or ())
    x_col, y_col = pget(panel, "x_col", "group_col", dflt=(list(rows[0])[0] if rows else "group")), pget(panel, "y_col", "value_col", dflt=(ser_cols[0] if ser_cols else "mean"))
    ser_col, err_col, low_col, high_col, sig_col = pget(panel, "series_col"), pget(panel, "err_col", "sd_col"), pget(panel, "low_col"), pget(panel, "high_col"), pget(panel, "sig_col")
    cmap, hmap, decs = (p_get("colors") or {}), dict(p_get("hatch_map") or {}), int(p_get("decimals") if p_get("decimals") is not None else 1)
@N:    rows = aggregate_nested(rows, x_col, y_col, ser_col, str(panel["sample_col"]), eu_dec) if p_get("sample_col") else rows
@U:    rows = aggregate_group(rows, x_col, y_col, ser_col, p_get("agg"), p_get("error"), eu_dec)[0] if (not p_get("sample_col") and (p_get("agg") or p_get("error"))) else rows
@Z:    x_ord = order_vals(load_rows({"source_file": panel["schedule_file"], "sheet": pget(panel, "schedule_sheet")}, dirs)[0], pget(panel, "schedule_col", dflt=x_col), list(p_get("x_order") or ())) if p_get("schedule_file") else list(p_get("x_order") or ())
    x_ord, ser_list = order_vals(rows, x_col, x_ord if "x_ord" in locals() else p_get("x_order")), (list(ser_cols) if ser_cols else (order_vals(rows, ser_col, p_get("series_order")) if ser_col else [""]))
    lookup = {(cell_str(record, x_col), cell_str(record, ser_col)): record for record in rows}
@W:    lookup = {(cell_str(record, x_col), scol): {**record, "__vc__": scol, "__ec__": err_cols[index] if index < len(err_cols) else ""} for record in rows for index, scol in enumerate(ser_cols)} if ser_cols else lookup
@H:    if is_hb and p_get("sort") in ("asc", "desc") and len(ser_list) == 1:
@H:        x_ord.sort(key=lambda item: col_num(lookup.get((item, ser_list[0])), y_col, eu_dec) or -1e9, reverse=panel["sort"] == "desc")
    n_ser, bar_w, (va_t, ha_t) = max(len(ser_list), 1), min(0.68, 0.78 / max(len(ser_list), 1)), (("center", "left") if is_hb else ("bottom", "center"))
    max_ext = max([1.0] + [abs(num_val) for record in lookup.values() if (num_val := col_num(record, record.get("__vc__", y_col), eu_dec)) is not None])
    slot_pt, top_cap = (float(SPEC["width_mm"]) * 2.04 / max(int(SPEC["layout"]["cols"]), 1)) / max(len(x_ord), 1), max_ext
    show_vals = bool(p_get("value_labels", (slot_pt / n_ser) >= 25.5 and len(x_ord) * n_ser <= 12))
    for ser_i, ser_name in enumerate(ser_list):
        offset, ser_color, labeled = (ser_i - (n_ser - 1) / 2.0) * bar_w, pick_color(ser_name, ser_i, palette, cmap), False
        for cat_i, cat_name in enumerate(x_ord):
            bar_pos, record = cat_i + offset, lookup.get((cat_name, ser_name))
            vcol, ecol = (record.get("__vc__", y_col), record.get("__ec__", err_col)) if record else (y_col, err_col)
            row_num, (val_num, qual) = (record.get("__rows__", record.get("__row__")) if record else None), (parse_num(record.get(vcol), eu_dec) if record else (None, ""))
            mark_id, der_kw, bar_col = f"{panel['id']}_bar_{ser_i}_{cat_i}", ({"derived": True} if record and record.get("__derived__") else {}), (pick_color(cat_name, cat_i, palette, cmap) if n_ser == 1 else ser_color)
            if val_num is None:
                if qual and qual.lstrip()[0] in "<>\\u2264\\u2265":
                    bnum, is_lt = parse_num(qual.lstrip("<>\\u2264\\u2265= ").strip(), eu_dec)[0], (qual.lstrip()[0] in "<\\u2264")
                    q_pos = max(bnum or max_ext * 0.08, max_ext * 0.06) if is_lt else (bnum or max_ext * 1.05)
                    top_cap, (q_x, q_y), (t_x, t_y) = max(top_cap, q_pos), ((q_pos, bar_pos) if is_hb else (bar_pos, q_pos)), ((q_pos + max_ext * 0.04, bar_pos) if is_hb else (bar_pos, q_pos + max_ext * 0.045))
                    axis.plot([q_x], [q_y], marker="v" if is_lt else "^", ms=7.2, mfc="#FFFFFF", mec=bar_col, mew=1.4, ls="none", zorder=5, gid=mark_id)
                    axis.text(t_x, t_y, fmt_minus(qual), va=va_t, ha=ha_t, fontsize=8.0, color="#0F172A", fontweight="bold")
                    add_mark(marks, panel, mark_id, "qualified", ser_name or cat_name, row_num, vcol, None, label=cat_name, qualified=True, qualifier=qual, raw_value=qual, **der_kw)
                else:
                    miss_lbl = qual or next((cell_str(record, key) for key in ("missing_status", "qualifier", "status", "note") if cell_str(record, key).upper() in ("ND", "NR", "NA", "N/A", "BLQ", "BQL")), "NA")
                    axis.text(*((max_ext * 0.03, bar_pos) if is_hb else (bar_pos, max_ext * 0.03)), miss_lbl, va=va_t, ha=ha_t, fontsize=7.0 if n_ser > 1 else 8.0, color="#475569", fontweight="bold")
                    add_mark(marks, panel, mark_id, "bar", ser_name or cat_name, row_num, vcol, None, label=cat_name, is_na=True, qualifier=miss_lbl, **der_kw)
                continue
            hatch, std_val = str(hmap.get(ser_name) or hmap.get(cat_name) or ""), (record.get("__sd__") if (record and "__sd__" in record) else col_num(record, ecol, eu_dec))
@E:            low_val, high_val = (record.get("__lo__") if (record and "__lo__" in record) else col_num(record, low_col, eu_dec)), (record.get("__hi__") if (record and "__hi__" in record) else col_num(record, high_col, eu_dec))
@E:            yerr, err_top, ci_kw = calc_err(val_num, std_val, low_val, high_val)
@1:            yerr, err_top, ci_kw = (([std_val], val_num + std_val, {}) if (std_val is not None and std_val > 0) else (None, val_num, {}))
            top_cap, bar_kw = max(top_cap, err_top), {"capsize": 2.8, "color": bar_col, "ec": "#1E293B" if hatch else "none", "lw": 0.75 if hatch else 0.0, "hatch": hatch, "zorder": 3, "error_kw": {"elinewidth": 0.95, "ecolor": "#1E293B"}, "label": ser_name if (n_ser > 1 and not labeled) else None}
            (axis.barh([bar_pos], [val_num], height=bar_w * 0.88, xerr=yerr, **bar_kw) if is_hb else axis.bar([bar_pos], [val_num], width=bar_w * 0.88, yerr=yerr, **bar_kw))[0].set_gid(mark_id)
            labeled = True
@N:            if record and (svals := record.get("__sample_vals__")):
@N:                offs = np.linspace(-bar_w * 0.24, bar_w * 0.24, len(svals)) if len(svals) > 1 else [0.0]
@N:                axis.scatter(*((svals, [bar_pos + off_v for off_v in offs]) if is_hb else ([bar_pos + off_v for off_v in offs], svals)), s=22, color="#0F172A", ec="white", lw=0.5, zorder=5)
@N:                top_cap = max(top_cap, max(svals))
@A:            sig_str = "" if ((raw_s := cell_str(record, sig_col)).lower() in (NA_SET | {"ns"}) or (ser_cols and ser_i < n_ser - 1)) else raw_s
            is_nr, base_t = bool(ecol and std_val is None and not low_col and not high_col and cell_str(record, ecol).lower() in (NA_SET | {""})), ("0.0" if abs(val_num) < 1e-12 else (fmt_val(val_num, decs) if show_vals else ""))
            label_tag = f"{base_t}\\nSD NR".strip() if is_nr else base_t
@A:            label_tag = f"{sig_str}\\n{label_tag}".strip() if (sig_str and label_tag) else (sig_str or label_tag)
            axis.text(*((err_top + max_ext * 0.035, bar_pos) if is_hb else (bar_pos, max(err_top, 0) + max_ext * (0.055 if is_nr else 0.035))), label_tag.replace("\\n", " ") if is_hb else label_tag, va=va_t, ha=ha_t, fontsize=7.0 if is_nr else 7.8, color="#1E293B") if label_tag else None
@N:            sample_kw = {"sample_rows": record["__sample_rows__"], "n_samples": record["__n_samples__"]} if (record and record.get("__sample_rows__")) else {}
            add_mark(marks, panel, mark_id, "bar", ser_name or cat_name, row_num, vcol, val_num, label=cat_name, sd=round(std_val, 6) if std_val is not None else None, **(sample_kw if "sample_kw" in locals() else {}), **ci_kw, **der_kw)
    wrapped = [textwrap.fill(re.sub(r"/(?![0-9])", "/ ", fmt_minus(label)), width=40 if is_hb else max(8, int(slot_pt / 4.6)), break_long_words=False).replace("/ \\n", "/\\n").replace("/ ", "/") for label in x_ord]
    max_lbl = max((len(part) for lbl in wrapped for part in lbl.splitlines()), default=0)
@IF H
    if is_hb:
        axis.set_yticks(range(len(x_ord)), wrapped, fontsize=7.4 if (len(x_ord) >= 7 and max_lbl > 28) else 8.3, linespacing=1.06, **(ITAL_KW if p_get("italic_yticks") else {}))
        axis.set_ylim(max(len(x_ord) - 0.45, 0.55), -0.55)
        axis.grid(axis="x", color="#E2E8F0", lw=0.65, ls="--", alpha=0.85)
        axis.grid(axis="y", visible=False)
        axis.set_xlim(min(0.0, axis.get_xlim()[0]), max(axis.get_xlim()[1], top_cap) * 1.22) if not p_get("xlim") else None
@END
@IF V
    if not is_hb:
        rotation = int(p_get("xtick_rotation") or (0 if max_lbl * 5.5 <= slot_pt * 0.85 else (65 if slot_pt >= 23.0 else 90)))
        lbls_v, fsize_v = ([fmt_minus(label) for label in x_ord] if rotation >= 45 else wrapped), (7.6 if rotation else (8.2 if max_lbl * 5.6 <= slot_pt * 0.88 else 7.3))
        axis.set_xticks(range(len(x_ord)), lbls_v, fontsize=fsize_v, rotation=rotation, ha="right" if 0 < rotation < 90 else "center", **(ITAL_KW if p_get("italic_xticks") else {}))
        axis.set_xlim(-0.55, max(len(x_ord) - 0.45, 0.55))
@END
    add_leg(axis, panel, n_ser)
    style_axis(axis, panel)
@V:    axis.set_ylim(axis.get_ylim()[0] if p_get("ylim") else min(0.0, axis.get_ylim()[0]), max(axis.get_ylim()[1], top_cap * (1.24 if (show_vals or sig_col) else 1.12))) if (not is_hb and pget(panel, "yscale", dflt="linear").lower() != "log") else None
@END
@IF L
def draw_line(axis, panel, rows, eu_dec, palette, marks, dirs):
    """Render line panel."""
    p_get, x_col, ser_cols = panel.get, pget(panel, "x_col", dflt="x"), list(panel.get("series_cols") or ())
    y_col, ser_col, err_col = pget(panel, "y_col", dflt=(ser_cols[0] if ser_cols else "y")), pget(panel, "series_col"), pget(panel, "err_col", "sd_col")
@E:    low_col, high_col, use_band = pget(panel, "low_col"), pget(panel, "high_col"), bool(p_get("ci_band", False))
    cmap, na_rep_rows = (p_get("colors") or {}), []
@N:    rows = aggregate_nested(rows, x_col, y_col, ser_col, str(panel["sample_col"]), eu_dec) if p_get("sample_col") else rows
@U:    if not p_get("sample_col") and (p_get("agg") or p_get("error")):
@U:        rows, na_rep_rows = aggregate_group(rows, x_col, y_col, ser_col, p_get("agg"), p_get("error"), eu_dec)
    ser_list = list(ser_cols) if ser_cols else (order_vals(rows, ser_col, p_get("series_order")) if ser_col else [y_col])
@IF Z
    sched_by_ser = {}
    if p_get("schedule_file"):
        srows, _ = load_rows({"source_file": panel["schedule_file"], "sheet": pget(panel, "schedule_sheet")}, dirs)
        sx_c = pget(panel, "schedule_x", "schedule_col", dflt=("planned_time_h" if srows and "planned_time_h" in srows[0] else x_col))
        ss_c = pget(panel, "schedule_series", dflt=(ser_col if (ser_col and srows and ser_col in srows[0]) else ("group" if srows and "group" in srows[0] else "")))
        [sched_by_ser.setdefault(cell_str(srec, ss_c) if ss_c else ser_list[0], []).append(sxv) for srec in srows if (sxv := cell_str(srec, sx_c))]
        ser_list = list(dict.fromkeys(ser_list + [key for key in sched_by_ser if key]))
@END
    is_num_x = pget(panel, "x_mode").lower() != "categorical" and all(col_num(rec, x_col, eu_dec) is not None for rec in rows if cell_str(rec, x_col))
    x_lbls, na_slots, finite_by_x = (list(p_get("x_order") or ()) if is_num_x else order_vals(rows, x_col, p_get("x_order"))), [], {}
    for ser_i, ser_name in enumerate(ser_list):
        color, marker, vcol, points, seen_x = pick_color(ser_name, ser_i, palette, cmap), MARKERS[ser_i % len(MARKERS)], (ser_name if ser_cols else y_col), [], set()
        for rec in rows:
            if not ser_cols and ser_col and cell_str(rec, ser_col) != ser_name:
                continue
            x_txt = cell_str(rec, x_col)
            if (x_val := col_num(rec, x_col, eu_dec) if is_num_x else (float(x_lbls.index(x_txt)) if x_txt in x_lbls else None)) is None:
                continue
            seen_x.add(round(x_val, 6))
            y_val, qual = parse_num(rec.get(vcol), eu_dec)
            std_val = rec.get("__sd__") if "__sd__" in rec else col_num(rec, err_col, eu_dec)
@E:            low_val, high_val = (rec.get("__lo__") if "__lo__" in rec else col_num(rec, low_col, eu_dec)), (rec.get("__hi__") if "__hi__" in rec else col_num(rec, high_col, eu_dec))
@1:            low_val, high_val = None, None
            points.append((x_val, float("nan") if y_val is None else y_val, std_val, low_val, high_val, rec.get("__rows__", rec.get("__row__")), bool(rec.get("__derived__")), qual, "reported"))
@Z:        for sx_txt in sched_by_ser.get(ser_name, ()):
@Z:            if (sx_v := parse_num(sx_txt, eu_dec)[0] if is_num_x else (float(x_lbls.index(sx_txt)) if sx_txt in x_lbls else None)) is not None and round(sx_v, 6) not in seen_x:
@Z:                points.append((sx_v, float("nan"), None, None, None, None, False, "Absent", "absent"))
        points.sort(key=lambda item: item[0])
        xvals, yvals = np.array([item[0] for item in points], float), np.array([item[1] for item in points], float)
        axis.plot(xvals, yvals, color=color, lw=1.7, marker=marker, label=ser_name if len(ser_list) > 1 else None, zorder=4, gid=f"{panel['id']}_line_{ser_i}", **MK_KW)
        prev_y = None
        for pt_i, (x_val, y_val, std_val, low_val, high_val, row_num, is_der, qual, mkind) in enumerate(points):
            base_kw = {"x_source_col": x_col, "x_value": round(x_val, 6), "label": None if is_num_x else x_lbls[int(x_val)]}
            if math.isnan(y_val):
                na_id, mstat = f"{panel['id']}_{'abs' if mkind == 'absent' else 'na'}_{ser_i}_{pt_i}", ("absent_scheduled" if mkind == "absent" else "reported_missing")
                add_mark(marks, panel, na_id, "point", ser_name, row_num, vcol, None, is_na=True, qualifier=qual, missing_status=mstat, **base_kw)
                na_slots.append((x_val, prev_y, color, qual or ("Absent" if mkind == "absent" else "NA"), na_id, mkind))
                continue
            prev_y, pt_id = y_val, f"{panel['id']}_pt_{ser_i}_{pt_i}"
            finite_by_x.setdefault(x_val, []).append(y_val)
            axis.plot([x_val], [y_val], marker=marker, color=color, ls="none", zorder=5, gid=pt_id, **MK_KW)
@E:            yerr, _etop, ci_kw = calc_err(y_val, std_val, low_val, high_val)
@E:            axis.errorbar([x_val], [y_val], yerr=yerr, ecolor=color, **ERR_KW) if (yerr is not None and not use_band) else None
@1:            ci_kw = {}
@1:            axis.errorbar([x_val], [y_val], yerr=[std_val], ecolor=color, **ERR_KW) if (std_val is not None and std_val > 0) else None
            add_mark(marks, panel, pt_id, "point", ser_name, row_num, vcol, y_val, sd=round(std_val, 6) if std_val is not None else None, derived=True if is_der else None, **base_kw, **ci_kw)
@E:        if use_band and any(item[3] is not None and item[4] is not None for item in points):
@E:            axis.fill_between(xvals, [np.nan if item[3] is None else item[3] for item in points], [np.nan if item[4] is None else item[4] for item in points], color=color, alpha=0.16, lw=0.0, zorder=2)
@U:    [add_mark(marks, panel, f"{panel['id']}_narep_{ni}", "point", ns, nr, y_col, None, x_source_col=x_col, label=nx, is_na=True, qualifier=nq) for ni, (nx, ns, nr, nq) in enumerate(na_rep_rows[:20])]
    leg_loc, sched_ylim = "best", None
    if p_get("mark_na", True) and 0 < len(na_slots) <= 6:
        axis.set_ylim(*panel["ylim"]) if p_get("ylim") else None
        (xlo, xhi), (ylo, yhi), drew_sched = axis.get_xlim(), axis.get_ylim(), False
        xspan, yspan = max(xhi - xlo, 1.0), max(yhi - ylo, 1.0)
@IF Z
        if sched_by_ser:
            drew_sched, y_trk = True, ylo - 0.13 * yspan
            axis.axhline(ylo - 0.04 * yspan, color="#CBD5E1", lw=0.6, ls=":", zorder=1)
            for x_val, _py, col, qtxt, na_id, mkind in na_slots:
                is_abs = mkind == "absent"
                axis.plot([x_val], [y_trk], marker="o" if is_abs else "s", ms=5.8, mfc="#FFFFFF" if is_abs else col, mec=col, mew=1.2, ls="none", zorder=5, gid=na_id)
                axis.text(x_val, y_trk - 0.065 * yspan, qtxt, ha="center", va="top", fontsize=7.4, fontweight="normal" if is_abs else "bold", color=col)
            sched_ylim = (ylo - 0.34 * yspan, yhi + 0.08 * yspan, min(0.0, ylo))
@END
        if not drew_sched:
            for x_val, py_val, col, qtxt, na_id, _mk in na_slots:
                y_pos = py_val if (py_val is not None and all(abs(py_val - val) > 0.12 * yspan for val in (finite_by_x.get(x_val) or ()))) else (yhi - 0.08 * yspan)
                axis.plot([x_val], [y_pos], marker="x", ms=5.5, color=col, ls="none", zorder=4)
                axis.text(x_val, y_pos - 0.07 * yspan, qtxt, ha="center", va="top", fontsize=7.9, fontweight="bold", color=col, gid=na_id)
                leg_loc = "lower left" if (x_val > xlo + 0.55 * xspan and y_pos > ylo + 0.55 * yspan) else leg_loc
    if not is_num_x and x_lbls:
        axis.set_xticks(range(len(x_lbls)), [fmt_minus(lbl) for lbl in x_lbls], fontsize=8.3)
        axis.set_xlim(-0.35, max(len(x_lbls) - 0.55, 0.35)) if not p_get("xlim") else None
    add_leg(axis, {**panel, "legend_loc": "lower left"} if (leg_loc == "lower left" and p_get("legend_loc") == "upper right") else panel, len(ser_list), leg_loc)
    style_axis(axis, panel)
@Z:    if sched_ylim is not None:
@Z:        axis.set_ylim(sched_ylim[0], sched_ylim[1])
@Z:        axis.yaxis.set_major_locator(plt.MaxNLocator(nbins=5))
@Z:        axis.set_yticks([tick_v for tick_v in axis.get_yticks() if tick_v >= sched_ylim[2] - 1e-9])
@END
@IF S
def draw_scatter(axis, panel, rows, eu_dec, palette, marks):
    """Render scatter/OLS."""
    p_get, x_col, y_col, ser_col = panel.get, pget(panel, "x_col", dflt="x"), pget(panel, "y_col", dflt="y"), pget(panel, "series_col", "group_col")
    xe_col, ye_col, cmap, grouped, all_pts = pget(panel, "x_err_col"), pget(panel, "y_err_col"), (p_get("colors") or {}), {}, []
    for rec in rows:
        if (x_val := col_num(rec, x_col, eu_dec)) is not None and (y_val := col_num(rec, y_col, eu_dec)) is not None:
            grouped.setdefault(cell_str(rec, ser_col) or "All", []).append((x_val, y_val, col_num(rec, xe_col, eu_dec), col_num(rec, ye_col, eu_dec), int(rec.get("__row__") or 0)))
            all_pts.append((x_val, y_val))
    ser_ord = list(p_get("series_order") or ())
    ser_names = ser_ord + [key for key in grouped if key not in ser_ord]
    for ser_i, ser_name in enumerate(ser_names):
        pts, color, marker = grouped.get(ser_name) or [], pick_color(ser_name, ser_i, palette, cmap), MARKERS[ser_i % len(MARKERS)]
        if len(pts) <= 80:
            for pt_i, (x_val, y_val, x_sd, y_sd, row_num) in enumerate(pts):
                pt_id, xe_v, ye_v = f"{panel['id']}_sc_{ser_i}_{pt_i}", ([x_sd] if (x_sd and x_sd > 0) else None), ([y_sd] if (y_sd and y_sd > 0) else None)
                axis.errorbar([x_val], [y_val], xerr=xe_v, yerr=ye_v, ecolor=color, **ERR_KW) if (xe_v or ye_v) else None
                axis.scatter([x_val], [y_val], s=30, color=color, marker=marker, ec="white", lw=0.5, alpha=0.9, label=ser_name if (len(ser_names) > 1 and pt_i == 0) else None, zorder=4, gid=pt_id)
                add_mark(marks, panel, pt_id, "scatter", ser_name, row_num, y_col, y_val, x_source_col=x_col, x_value=round(x_val, 6), x_sd=round(x_sd, 6) if x_sd is not None else None, sd=round(y_sd, 6) if y_sd is not None else None)
        elif pts:
            axis.scatter([p[0] for p in pts], [p[1] for p in pts], s=18, color=color, marker=marker, alpha=0.8, label=ser_name if len(ser_names) > 1 else None, zorder=4, gid=(sc_id := f"{panel['id']}_scgrp_{ser_i}"))
            add_mark(marks, panel, sc_id, "bulk_scatter", ser_name, None, y_col, len(pts), x_source_col=x_col)
    stat_txt, slope = "", 1.0
    if p_get("fit_ols", True) and len(all_pts) >= 3:
        x_arr, y_arr = np.array([p[0] for p in all_pts], float), np.array([p[1] for p in all_pts], float)
        slope, intercept = np.polyfit(x_arr, y_arr, 1)
        n_pts, x_mu, x_grid = len(x_arr), float(np.mean(x_arr)), np.linspace(float(x_arr.min()), float(x_arr.max()), 60)
        y_fit, corr, p_str, t_crit = slope * x_grid + intercept, (float(np.corrcoef(x_arr, y_arr)[0, 1]) if np.std(x_arr) > 0 and np.std(y_arr) > 0 else 0.0), "", 1.96
        axis.plot(x_grid, y_fit, color="#0F172A", lw=1.4, ls="--", zorder=3, gid=f"{panel['id']}_ols")
        try:
            from scipy import stats as sp_st
            p_val = float(sp_st.linregress(x_arr, y_arr).pvalue)
            p_str, t_crit = (", p < 0.0001" if p_val < 1e-4 else f", p = {p_val:.{4 if p_val < 0.01 else 3}f}"), (float(sp_st.t.ppf(0.975, n_pts - 2)) if n_pts >= 4 else 1.96)
        except Exception:
            pass
        if p_get("fit_ci", True) and n_pts >= 4 and (s_xx := float(np.sum((x_arr - x_mu) ** 2))) > 1e-12:
            half = t_crit * math.sqrt(float(np.sum((y_arr - (slope * x_arr + intercept)) ** 2)) / (n_pts - 2)) * np.sqrt(1.0 / n_pts + (x_grid - x_mu) ** 2 / s_xx)
            axis.fill_between(x_grid, y_fit - half, y_fit + half, color="#94A3B8", alpha=0.26, lw=0.0, zorder=2)
        p_line, sign = (f"{p_str.lstrip(', ')}, n = {n_pts}" if p_str else f"n = {n_pts}"), ("+" if intercept >= 0 else "-")
        stat_txt = fmt_minus(f"y = {slope:.2f}x {sign} {abs(intercept):.2f}\\nr = {corr:.2f}, R\\u00b2 = {corr * corr:.2f}\\n{p_line}")
    add_leg(axis, panel, len(ser_names), "upper left" if slope >= 0 else "upper right")
    if stat_txt and p_get("show_stats", True):
        (pos_x, ha_s), (pos_y, va_s) = ((0.96, "right") if (slope >= 0) == (len(ser_names) > 1) else (0.04, "left")), ((0.06, "bottom") if len(ser_names) > 1 else (0.94, "top"))
        axis.text(pos_x, pos_y, stat_txt, transform=axis.transAxes, fontsize=7.6, va=va_s, ha=ha_s, linespacing=1.22, bbox={"boxstyle": "round,pad=0.28", "fc": "#F8FAFC", "ec": "#CBD5E1", "lw": 0.7}, gid=f"annot_{panel['id']}_ols")
    style_axis(axis, panel)
@END
@IF M
def draw_heatmap(figure, axis, panel, rows, eu_dec, marks):
    """Render vector heatmap."""
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import Normalize, TwoSlopeNorm
    from matplotlib.patches import Patch, Rectangle
    p_get, row_col, col_col, val_col = panel.get, pget(panel, "row_col", dflt=(list(rows[0])[0] if rows else "row")), pget(panel, "col_col"), pget(panel, "value_col")
    decs, grid, row_lbls, is_long, mflags = int(p_get("decimals") if p_get("decimals") is not None else 2), {}, order_vals(rows, row_col, p_get("row_order")), bool(col_col and val_col), [False, False]
    col_lbls = order_vals(rows, col_col, p_get("col_order")) if is_long else list(p_get("col_order") or p_get("value_cols") or [col_key for col_key in (rows[0] if rows else ()) if col_key not in (row_col, "__row__")])
    for record in rows:
        rkey, rnum = cell_str(record, row_col), int(record.get("__row__") or 0)
        for cname, vkey in ([(cell_str(record, col_col), val_col)] if is_long else [(col_name, col_name) for col_name in col_lbls]):
            vnum, qual = parse_num(record.get(vkey), eu_dec)
            grid[(rkey, cname)] = (vnum, qual or cell_str(record, vkey), rnum, vkey)
    vals = [entry[0] for entry in grid.values() if entry[0] is not None]
    vmin = float(panel["vmin"]) if p_get("vmin") is not None else (min(vals) if vals else -1.0)
    vmax = (raw_hi := max(vmin + 1e-9, float(panel["vmax"])) if p_get("vmax") is not None else (max(vals) if vals else 1.0)) + (1.0 if abs(raw_hi - vmin) < 1e-9 else 0.0)
    vctr, use_div = (vc := float(panel["vcenter"]) if p_get("vcenter") is not None else (0.0 if (p_get("diverging") or vmin < 0.0 < vmax) else None)), (vc is not None and vmin < vc < vmax)
    norm, cmap = (TwoSlopeNorm(vmin=vmin, vcenter=vctr, vmax=vmax) if use_div else Normalize(vmin=vmin, vmax=vmax)), plt.get_cmap(pget(panel, "cmap", dflt=("RdBu_r" if use_div else "viridis")))
    for row_i, rname in enumerate(row_lbls):
        for col_i, cname in enumerate(col_lbls):
            cell_id, present = f"{panel['id']}_cell_{row_i}_{col_i}", (rname, cname) in grid
            vnum, rtxt, rnum, sc_name = grid.get((rname, cname), (None, "", None, val_col or cname))
            if vnum is None:
                mflags[0 if present else 1] = True
                rkw = {"fc": "#E5E7EB", "ec": "#94A3B8", "lw": 0.75, "hatch": "///"} if present else {"fc": "#F8FAFC", "ec": "#94A3B8", "lw": 0.9, "ls": ":", "hatch": "..."}
                axis.add_patch(Rectangle((col_i, row_i), 1.0, 1.0, gid=cell_id, **rkw))
                axis.text(col_i + 0.5, row_i + 0.5, (rtxt if rtxt.startswith(("<", ">")) else "NA") if present else "\\u2014", ha="center", va="center", fontsize=7.6, color="#475569")
                add_mark(marks, panel, cell_id, "heatmap_cell", cname, rnum, sc_name, None, label=f"{rname}/{cname}", is_na=True, cell_state=(cstate := "reported_missing" if present else "absent_pair"), status=cstate)
            else:
                rgba = cmap(norm(vnum))
                lum = sum(weight * (chan / 12.92 if chan <= 0.04045 else ((chan + 0.055) / 1.055) ** 2.4) for weight, chan in zip((0.2126, 0.7152, 0.0722), rgba[:3]))
                axis.add_patch(Rectangle((col_i, row_i), 1.0, 1.0, fc=rgba, ec="white", lw=0.8, gid=cell_id))
                axis.text(col_i + 0.5, row_i + 0.5, f"{0.0:.{decs}f}" if abs(vnum) < 1e-12 else fmt_val(vnum, decs), ha="center", va="center", fontsize=7.6, color="#111827" if (lum + 0.05) ** 2 >= 0.0525 else "#FFFFFF") if len(row_lbls) * len(col_lbls) <= 80 else None
                add_mark(marks, panel, cell_id, "heatmap_cell", cname, rnum, sc_name, vnum, label=f"{rname}/{cname}")
    axis.set(xlim=(0.0, max(len(col_lbls), 1)), ylim=(max(len(row_lbls), 1), 0.0))
    axis.set_xticks(np.arange(len(col_lbls)) + 0.5, [fmt_minus(label) for label in col_lbls], fontsize=8.2, rotation=25 if len(col_lbls) > 4 else 0, ha="right" if len(col_lbls) > 4 else "center")
    axis.set_yticks(np.arange(len(row_lbls)) + 0.5, [fmt_minus(label) for label in row_lbls], fontsize=8.2, **(ITAL_KW if panel.get("italic_yticks") else {}))
    cbar, span_v = figure.colorbar(ScalarMappable(norm=norm, cmap=cmap), ax=axis, fraction=0.046, pad=0.04), vmax - vmin
    [artist.set_rasterized(False) for artist in (cbar.solids, *cbar.ax.collections)]
    cbar.set_ticks(sorted({round(value, 2) for value in (vmin, vctr, vmax)} | ({round(0.5 * (vctr + vmax), 2)} if vmax - vctr > 0.35 * span_v else set()) | ({round(0.5 * (vctr + vmin), 2)} if vctr - vmin > 0.35 * span_v else set()))) if use_div else None
    cbar.ax.tick_params(labelsize=8.0)
    cbar.set_label(fmt_minus(panel["cbar_label"]), fontsize=8.5) if panel.get("cbar_label") else None
    if all(mflags):
        mhdls = [Patch(fc="#E5E7EB", ec="#94A3B8", lw=0.75, hatch="///", label="Reported NA"), Patch(fc="#F8FAFC", ec="#94A3B8", lw=0.9, ls=":", hatch="...", label="Absent pair")]
        axis.legend(handles=mhdls, loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=2, frameon=False, fontsize=7.6).set_gid(f"legend_{panel['id']}" if any(leg.get_gid() == "legend" for leg in figure.legends) else "legend")
    style_axis(axis, panel, is_hm=True)
@END
@IF D
def draw_dist(axis, panel, rows, eu_dec, palette, marks):
    """Render box/violin panel."""
    x_col, y_col = pget(panel, "x_col", "group_col", dflt="group"), pget(panel, "y_col", "value_col", dflt="value")
    cmap, groups, grouped, rng = (panel.get("colors") or {}), order_vals(rows, x_col, panel.get("x_order")), {}, np.random.default_rng(42)
    [grouped.setdefault(gname, []).append((val_num, int(rec.get("__row__") or 0))) for rec in rows if (gname := cell_str(rec, x_col)) and (val_num := col_num(rec, y_col, eu_dec)) is not None]
    for grp_i, gname in enumerate(groups):
        pairs, color = grouped.get(gname) or [], pick_color(gname, grp_i, palette, cmap)
        vals = [item[0] for item in pairs]
        if not vals:
            axis.text(grp_i, 0.0, "NA", ha="center", va="bottom", fontsize=8.0, color="#475569")
            continue
        if panel["type"] == "violin" and len(vals) >= 2:
            [body.set(fc=color, alpha=0.55, ec="#1E293B", gid=f"{panel['id']}_violin_{grp_i}") for body in axis.violinplot([vals], positions=[grp_i], widths=0.62, showmeans=False, showmedians=True, showextrema=False)["bodies"]]
        else:
            w_st = {"color": "#334155", "lw": 0.9}
            axis.boxplot([vals], positions=[grp_i], widths=0.52, patch_artist=True, showfliers=False, medianprops={"color": "#0F172A", "lw": 1.4}, whiskerprops=w_st, capprops=w_st)["boxes"][0].set(fc=color, alpha=0.62, ec="#1E293B", gid=f"{panel['id']}_box_{grp_i}")
        if panel.get("show_points", True) and len(pairs) <= 40:
            for pt_i, ((y_val, row_num), jitter) in enumerate(zip(pairs, rng.uniform(-0.14, 0.14, size=len(pairs)))):
                axis.scatter([grp_i + jitter], [y_val], s=18, color="#0F172A", alpha=0.65, ec="white", lw=0.4, zorder=4, gid=(pt_id := f"{panel['id']}_pt_{grp_i}_{pt_i}"))
                add_mark(marks, panel, pt_id, "point", gname, row_num, y_col, y_val)
        else:
            add_mark(marks, panel, f"{panel['id']}_{panel['type']}_{grp_i}", panel["type"], gname, None, y_col, float(np.median(vals)), derived=True)
    axis.set_xticks(range(len(groups)), [textwrap.fill(fmt_minus(lbl), width=14) for lbl in groups], fontsize=8.3)
    style_axis(axis, panel)
@END
'''
def generate_standalone_script(spec):
    """Build standalone script."""
    panels, spec_g = spec["panels"], spec.get
    ptypes = {panel["type"] for panel in panels}
    srcs = [str(panel.get(key) or "").lower() for panel in panels for key in ("source_file", "schedule_file") if panel.get(key)] + [str(item).lower() for item in (spec_g("ref_sources") or ())]
    def has_key(*keys):
        return any(panel.get(key) for panel in panels for key in keys)
    def has_ext(*exts):
        return any(name.endswith(exts) for name in srcs)
    has_agg = any((panel.get("agg") or panel.get("error")) and not panel.get("sample_col") for panel in panels)
    has_asym = has_key("low_col", "high_col") or any(str(panel.get("error") or "").lower().startswith("ci") or str(panel.get("agg") or "").lower() == "median" for panel in panels)
    flags = {tag for active, tag in ((has_ext(".csv", ".tsv"), "C"), (has_ext(".xlsx", ".xlsm"), "X"), (has_ext(".json") or has_key("override_json"), "J"), (has_key("filter", "exclude", "cell_overrides"), "F"), (any(str(p.get(k)).lower() == "log" for p in panels for k in ("xscale", "yscale")), "G"), (has_key("xlim", "ylim", "reflines", "annotations"), "O"), (has_agg, "U"), (has_match(spec, RICH_RE, mixed=True), "R"), (ptypes & {"bar", "hbar"}, "B"), (has_asym, "E"), (not has_asym, "1"), (ptypes & {"line", "scatter_ols"}, "T"), (ptypes & {"box", "violin"}, "D"), *((has_key(key), tag) for key, tag in zip("sample_col schedule_file series_cols sig_col".split(), "NZWA")), *((spec_g(key), tag) for key, tag in zip("cjk out_pptx pptx_kpis shared_legend ref_sources".split(), "KPQIY")), *((ptype in ptypes, tag) for ptype, tag in zip("bar hbar line scatter_ols heatmap".split(), "VHLSM"))) if active}
    bargs = "axis, panel, rows, eu_dec"
    dispatch = [f'        {"elif" if idx else "if"} {cond}:\n            {call}' for idx, (cond, call) in enumerate((cond, call) for tag, cond, call in (("B", 'ptype in ("bar", "hbar")', f"draw_bar({bargs}, palette, marks, dirs)"), ("L", 'ptype == "line"', f"draw_line({bargs}, palette, marks, dirs)"), ("S", 'ptype == "scatter_ols"', f"draw_scatter({bargs}, palette, marks)"), ("M", 'ptype == "heatmap"', f"draw_heatmap(figure, {bargs}, marks)"), ("D", 'ptype in ("box", "violin")', f"draw_dist({bargs}, palette, marks)")) if tag in flags)]
    fonts_ln = '    fonts = setup_cjk(work_dir)' if "K" in flags else '    fonts = ["DejaVu Sans", "Arial", "Liberation Sans"]'
    pdf_ln = '    save_cjk_pdf(svg_p, pdf_p, figure, work_dir)' if "K" in flags else '    figure.savefig(pdf_p, metadata={"CreationDate": None, "ModDate": None})'
    pptx_ln = '\n    build_pptx(png_p, out_dir / SPEC["out_pptx"], SPEC)' if "P" in flags else ""
    h_mm, w_mm, ttl_s, sub_s = float(spec["height_mm"]), float(spec["width_mm"]), str(spec_g("title") or ""), str(spec_g("subtitle") or "")
    rich_top = "R" in flags and has_match((ttl_s, sub_s), RICH_RE, mixed=True)
    ttl_ch, sub_ch = max(38, int((w_mm - 14.0) * 2.835 / (9.5 if spec_g("cjk") else 7.2))), max(48, int((w_mm - 14.0) * 2.835 / (7.0 if spec_g("cjk") else 5.2)))
    ttl_wrap, sub_wrap = len(ttl_s) > ttl_ch, len(sub_s) > sub_ch
    top_mm = (((21.5 if sub_wrap else 15.2) if sub_s else 8.6) if (rich_top or sub_s) else (7.0 if ttl_s else 2.0)) + (6.5 if ttl_wrap else 0.0)
    leg_y = 1.0 - top_mm / h_mm
    top_mm += (10.5 if spec_g("legend_title") else 7.5) if "I" in flags else 0.0
    sleg_ln = f'\n    s_map = {{lbl: hdl for ax_i in figure.axes for hdl, lbl in zip(*ax_i.get_legend_handles_labels()) if lbl}}\n    s_lbls = [textwrap.fill(lbl, 36, break_long_words=False) for lbl in s_map]\n    if s_map and (sleg := figure.legend(list(s_map.values()), s_lbls, loc="upper center", bbox_to_anchor=(0.5, {leg_y:.4f}), ncol=min(len(s_map), 5), frameon=False, fontsize=8.3, title=SPEC.get("legend_title") or None, title_fontsize=8.3)):\n        sleg.set_gid("legend")\n        figure.get_layout_engine().set(rect=(0.0, 0.0, 1.0, {max(0.70, 1.0 - (top_mm + 4.5) / h_mm):.4f})) if any("\\n" in lbl for lbl in s_lbls) else None' if "I" in flags else ""
    rect_ln = f'\n    figure.get_layout_engine().set(rect=(0.0, 0.0, 1.0, {max(0.72, 1.0 - top_mm / h_mm):.4f}))' if (rich_top or sub_s or ttl_wrap or "I" in flags) else ""
    ty_top = 1.0 - 2.6 / h_mm
    def ftxt(ypos, key, wrap_w=0, fsize=11.5, wt="bold", col="#0F172A", gid="title_main"):
        expr = f'textwrap.fill(fmt_minus(SPEC["{key}"]).replace("*", ""), width={wrap_w})' if wrap_w else f'fmt_minus(SPEC["{key}"]).replace("*", "")'
        return f'    figure.text(0.5, {ypos:.4f}, {expr}, ha="center", va="top", fontsize={fsize}, fontweight="{wt}", color="{col}", linespacing=1.58, gid="{gid}")'
    title_ln = (f'    draw_rich(figure, 0.5, {ty_top:.4f}, fmt_minus(SPEC.get("title") or ""), 11.5, "bold", "title_main", "figure fraction", (0.5, 1.0), fmt_minus(SPEC.get("subtitle") or ""), {ttl_ch})' if rich_top else ((f'{ftxt(ty_top, "title", ttl_ch if ttl_wrap else 0)}\n' if ttl_s else "") + ftxt(1.0 - (17.5 if ttl_wrap else 10.2) / h_mm, "subtitle", sub_ch if sub_wrap else 0, 8.8, "normal", "#475569", "subtitle_main") if sub_s else (ftxt(ty_top, "title", ttl_ch) if ttl_wrap else ('    figure.suptitle(fmt_minus(SPEC["title"]).replace("*", ""), fontsize=11.5, fontweight="bold", color="#0F172A", gid="title_main")' if ttl_s else ""))))
    fw_ch, flsp = max(58, int((w_mm - 14.0) * 2.835 / (5.8 if spec_g("cjk") else 4.3))), (1.45 if spec_g("cjk") else 1.22)
    foot_ln = f'\n    figure.supxlabel(textwrap.fill(RICH_RE.sub(lambda hit: hit[0][1:-1], fmt_minus(SPEC["footnote"])), width={fw_ch}), fontsize=7.4, color="#475569", ha="left", x=0.025, linespacing={flsp}, gid="footnote_main")' if spec_g("footnote") else ""
    map_expr = 'work_dir / SPEC["out_mapping"][5:] if SPEC["out_mapping"].startswith("work:") else out_dir / SPEC["out_mapping"]'
    gk_ln = '\n    figure.canvas.draw()\n    [lbl.set_fontfamily("DejaVu Sans") for ax_i in figure.axes for lbl in (*ax_i.get_xticklabels(), *ax_i.get_yticklabels()) if not CJK_RE.search(lbl.get_text())]' if {"G", "K"} <= flags else ""
    main_block = f'''SPEC = json.loads(\n{pack_json_lines(spec)}\n)\ndef main() -> int:\n    """Render figure."""\n    parser = argparse.ArgumentParser()\n    [parser.add_argument(flag, default=os.environ.get(env_k, dflt)) for flag, env_k, dflt in (("--input-dir", "INPUT_DIR", "/input"), ("--work-dir", "WORK_DIR", "/app/work"), ("--output-dir", "OUTPUT_DIR", "/app/output"))]\n    args = parser.parse_args()\n    dirs = (Path(args.input_dir), work_dir := Path(args.work_dir), out_dir := Path(args.output_dir))\n    [p_dir.mkdir(parents=True, exist_ok=True) for p_dir in (work_dir, out_dir)]\n{fonts_ln}\n    plt.rcParams.update({{"svg.fonttype": "none", "svg.hashsalt": "svc", "pdf.fonttype": 42, "ps.fonttype": 42, "axes.unicode_minus": True, "text.parse_math": False, "font.sans-serif": fonts}})\n    layout, palette, marks = SPEC["layout"], list(SPEC["palette"]), []\n    figure = plt.figure(figsize=(float(SPEC["width_mm"]) / 25.4, float(SPEC["height_mm"]) / 25.4), layout="constrained")\n    figure.set_constrained_layout_pads(w_pad=0.11, h_pad=0.125, wspace=0.07, hspace=0.10){rect_ln}\n    grid = figure.add_gridspec(int(layout["rows"]), int(layout["cols"]), width_ratios=layout.get("width_ratios"), height_ratios=layout.get("height_ratios"))\n    for idx, raw_p in enumerate(SPEC["panels"]):\n        panel, (row_i, col_i) = dict(raw_p), divmod(idx, int(layout["cols"]))\n        axis, (rows, eu_dec), ptype = figure.add_subplot(grid[row_i, col_i]), load_rows(panel, dirs), panel["type"]\n{chr(10).join(dispatch)}{sleg_ln}\n{title_ln}{foot_ln}{gk_ln}\n    svg_p, pdf_p, png_p = (out_dir / SPEC[f"out_{{ext}}"] for ext in ("svg", "pdf", "png"))\n    figure.savefig(svg_p)\n    tag_and_map(svg_p, {map_expr}, marks, SPEC, dirs)\n{pdf_ln}\n    figure.savefig(png_p, dpi=int(SPEC["dpi"]), facecolor="white")\n    plt.close(figure){pptx_ln}\n    return 0\nif __name__ == "__main__":\n    raise SystemExit(main())'''
    pptx_src = ""
    if "P" in flags:
        import verify_qa
        pptx_src = inspect.getsource(verify_qa.build_pptx).strip()
        pptx_src = re.sub(r"\n    if kpis :=[\s\S]*?top_y \+= 0\.64", "", pptx_src) if "Q" not in flags else pptx_src
    return "\n".join(part for part in (_filter_tpl(CORE_TPL, flags), _filter_tpl(READERS_TPL, flags), _filter_tpl(HELPERS_TPL, flags), pptx_src, _filter_tpl(PANELS_TPL, flags), main_block) if part) + "\n"
def render_from_spec(raw_spec, *, input_dir, work_dir, output_dir, script_dir=None):
    """Run chart script."""
    in_dir, wk_dir, out_dir = (Path(item).resolve() for item in (input_dir, work_dir, output_dir))
    [p_dir.mkdir(parents=1, exist_ok=1) for p_dir in (wk_dir, out_dir)]
    spec = normalize_spec(raw_spec, in_dir, out_dir, wk_dir)
    script_text, script_path = generate_standalone_script(spec), Path(script_dir or out_dir) / spec["out_script"]
    script_path.parent.mkdir(parents=1, exist_ok=1)
    script_path.write_text(script_text, "utf-8", newline="\n")
    proc = subprocess.run([sys.executable, "-B", str(script_path), "--input-dir", str(in_dir), "--work-dir", str(wk_dir), "--output-dir", str(out_dir)], capture_output=1, text=1, encoding="utf-8", errors="replace", env={**os.environ, "SOURCE_DATE_EPOCH": "946684800"}, check=0, timeout=90)
    if proc.returncode:
        raise RuntimeError(f"rc={proc.returncode}: {(proc.stderr or proc.stdout).strip()[-400:]}")
    map_p = wk_dir / spec["out_mapping"][5:] if spec["out_mapping"].startswith("work:") else out_dir / spec["out_mapping"]
    return {"ok": True, "script_path": str(script_path), "script_lines": len(script_text.splitlines()), **{f"{ext}_path": str(out_dir / spec[f"out_{ext}"]) for ext in "svg pdf png".split()}, "pptx_path": str(out_dir / spec["out_pptx"]) if spec["out_pptx"] else None, "mapping_path": str(map_p)}
def _qa_extra(args):
    return ["--ledger", str(Path(args.work_dir) / "source_ledger.json")] + (["--skip-rerender"] if args.skip_rerender else [])
def run_update_cell(args):
    """Update cell and audit."""
    import verify_qa as vqa
    in_dir, wk_dir, out_dir = (Path(getattr(args, fld)).resolve() for fld in "input_dir work_dir output_dir".split())
    src_a = Path(args.source)
    clean_p, src_p = vqa.strip_host_paths, next((cand for cand in (src_a, in_dir / args.source, in_dir / "materials" / src_a.name) if cand.is_file()), src_a)
    upd_rec = clean_p(vqa.update_source_cell(src_p, row_1based=args.row, column=args.col, new_value=args.value, sheet_name=args.sheet or None, out_path=wk_dir / "updated_inputs" / src_p.name))
    raw_spec, orig_spec = (rs := read_json(Path(args.spec))), normalize_spec(rs, in_dir, out_dir, wk_dir)
    stem = args.out_stem or f"{Path(orig_spec['out_svg']).stem}_revised"
    rev_spec = {**raw_spec, "panels": [*map(dict, raw_spec.get("panels") or ())], **{f"out_{ext}": f"{stem}.{ext}" for ext in "svg pdf png".split()}, "out_pptx": "", "out_mapping": f"work:{stem}_mapping.json", "out_script": f"build_{stem}.py"}
    [panel.__setitem__("cell_overrides", [*(panel.get("cell_overrides") or ()), {"row": args.row, "col": args.col, "value": args.value}]) for panel in rev_spec["panels"] if Path(str(panel.get("source_file") or "")).name == src_p.name]
    rev_res = render_from_spec(rev_spec, input_dir=in_dir, work_dir=wk_dir, output_dir=out_dir, script_dir=wk_dir)
    rev_chk = vqa.check_revision_locality(before_svg=out_dir / orig_spec["out_svg"], after_svg=Path(rev_res["svg_path"]), before_mapping=out_dir / orig_spec["out_mapping"], after_mapping=Path(rev_res["mapping_path"]), change_record=upd_rec, preserve_ids=args.preserve_ids or None)
    upd_rec.update(modified_ids=[item["svg_id"] for item in (rev_chk.get("changed_cells") or ()) if item.get("svg_id")], revised_svg=f"{stem}.svg")
    rec_path, chk_path = out_dir / args.out_record, out_dir / args.out_check
    [write_json(path, body) for path, body in ((rec_path, upd_rec), (chk_path, clean_p(rev_chk)))]
    result = {"ok": bool(rev_res["ok"] and rev_chk["passed"]), "update_record": str(rec_path), "revision_check": str(chk_path), "revision_passed": rev_chk["passed"], "changed_cells": rev_chk.get("changed_cells"), **{f"revised_{ext}": rev_res[f"{ext}_path"] for ext in "svg pdf png".split()}}
    return _finish(args, result, wk_dir, rev_chk["passed"])
def _finish(args, result, wk_dir, passed=True):
    code = run_verify_cli(SCRIPT_DIR, args, result, _qa_extra(args)) if (args.verify and passed) else (0 if passed else 2)
    print(json.dumps({**result, "elapsed": format_elapsed(wk_dir)}, ensure_ascii=False, indent=2))
    return code
def main(argv=None):
    """CLI entrypoint."""
    raw = list(sys.argv[1:] if argv is None else argv)
    is_upd, parser = bool(raw and raw[0] == "update-cell"), argparse.ArgumentParser()
    add_arg = parser.add_argument
    [add_arg(flag, required=1) for flag in ("--spec --input-dir --work-dir --output-dir" + (" --source --col --value" if is_upd else "")).split()]
    if is_upd:
        add_arg("--row", type=int, required=1)
        [add_arg(flag, default=dflt) for flag, dflt in zip("--sheet --out-stem --out-record --out-check".split(), ("", "", "update_record.json", "revision_check.json"))]
        add_arg("--preserve-ids", action="append", default=[])
    add_arg("--meta", "--meta-json", dest="meta_json", default="")
    [add_arg(flag, action="store_true") for flag in "--verify --skip-rerender".split()]
    [add_arg(flag, action="append", default=[]) for flag in "--require-text --forbid-text --require-italic".split()]
    args = parser.parse_args(raw[1:] if is_upd else raw)
    return run_update_cell(args) if is_upd else _finish(args, render_from_spec(read_json(Path(args.spec)), input_dir=Path(args.input_dir), work_dir=Path(args.work_dir), output_dir=Path(args.output_dir)), Path(args.work_dir))
if __name__ == "__main__":
    raise SystemExit(main())
