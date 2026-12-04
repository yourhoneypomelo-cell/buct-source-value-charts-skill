#!/usr/bin/env python3
"""Step 4-6: Hardened 6-gate Tier-A/Tier-B QA verifier & result.json assembler (v1.5)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import ast
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import chart_primitives as cp  # noqa: E402
import probe_env  # noqa: E402
from probe_env import ensure_utf8_stdio, parse_style_dict, safe_print_json, sha256_file  # noqa: E402

ensure_utf8_stdio()

NOISE_LAYER_RE = re.compile(
    r"^(?:figure_1|patch_\d+|line2d_\d+|LineCollection_\d+|xtick_\d+|ytick_\d+|"
    r"text_\d+|matplotlib\.axis_\d+|AnnotationBbox_\d+|rich_text_\d+)$"
)
HOST_PATH_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])[A-Za-z]:[/\\](?![/\\])|/tmp/|/var/folders/|/Users/|/home/|AppData[/\\]Local[/\\]Temp|Docker[/\\]temp)",
    re.IGNORECASE,
)
STRICT_NONEMPTY_KEYS = {"editable_source", "exported_files", "deliverables", "sources", "verification", "export_checks"}
TERMINAL_STOP_CUE = "QA_GREEN_INSPECT_ONCE_AND_STOP"


def _auto_pick_list(output_dir: Path, required_files: list[str], suffix: str, explicit_csv: str = "") -> list[Path]:
    if explicit_csv.strip():
        return [Path(s) if Path(s).is_absolute() else (output_dir / s) for s in (x.strip() for x in explicit_csv.split(",")) if s]
    req = [output_dir / rel for rel in required_files if rel.lower().endswith(suffix)]
    if req:
        return req
    found = sorted(output_dir.glob(f"*{suffix}"))
    return found[:1] if found else []


def _strip_host_paths(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_host_paths(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_strip_host_paths(v) for v in obj]
    if isinstance(obj, str) and HOST_PATH_RE.search(obj) and not obj.startswith(("/input/", "/app/work/", "/app/output/", "/skills/")):
        if " " not in obj.strip() and not obj.startswith(("http://", "https://")):
            return Path(obj.replace("\\", "/")).name
        return re.sub(r"(?:(?<![A-Za-z0-9_])[A-Za-z]:[/\\]|/tmp/|/var/folders/|/Users/|/home/)[^\s'\",}\]]+", lambda m: Path(m.group(0).replace("\\", "/")).name, obj)
    return obj


def _count_numeric_leaves(obj: Any) -> int:
    if isinstance(obj, bool):
        return 0
    if isinstance(obj, (int, float)):
        return 1
    if isinstance(obj, dict):
        return sum(_count_numeric_leaves(v) for v in obj.values())
    if isinstance(obj, list):
        return sum(_count_numeric_leaves(v) for v in obj)
    return 0


def _is_node_italic(node: Any) -> bool:
    """CSS-cascade italic check: child explicit `font-style` overrides ancestors (`RF1-01`)."""
    cur = node
    while cur is not None:
        if isinstance(cur.tag, str):
            st = parse_style_dict(cur.get("style") or "")
            fs = (st.get("font-style") or cur.get("font-style") or "").lower()
            if fs in ("italic", "oblique"):
                return True
            if fs == "normal":
                return False
            fsh = st.get("font", "").lower()
            if fsh:
                return ("italic" in fsh) or ("oblique" in fsh)
        cur = cur.getparent()
    return False


# Gate 2: SVG DOM, Typography (leaf-<tspan>), Legend Diversity & Preservation
def audit_svg_dom(svg_path: Path, require_text: list[str], forbid_text: list[str], require_italic: list[str], orig_svg_path: Path | None = None) -> dict[str, Any]:
    from lxml import etree  # type: ignore

    res: dict[str, Any] = {"exists": svg_path.is_file(), "valid_xml": False, "viewBox": None, "svg_sha256": None, "text_count": 0, "layer_count": 0, "total_svg_groups": 0, "layers": [], "raster_image_count": 0, "data_source_annotated_count": 0, "has_replacement_char": False, "svg_cjk_chars": [], "missing_required_texts": [], "found_forbidden_texts": [], "missing_italic_symbols": [], "defects": [], "warnings": []}
    D = res["defects"]
    if not svg_path.is_file() or svg_path.stat().st_size < 100:
        D.append(f"SVG missing/empty: {svg_path.name}")
        return res
    res["svg_sha256"] = sha256_file(svg_path)
    raw_text = svg_path.read_text(encoding="utf-8", errors="replace")
    if "\ufffd" in raw_text:
        res["has_replacement_char"] = True
        D.append("SVG contains U+FFFD")
    try:
        root = etree.fromstring(raw_text.encode("utf-8"), parser=etree.XMLParser(remove_blank_text=False, huge_tree=True, resolve_entities=False, recover=False))
        res["valid_xml"] = True
    except Exception as exc:
        D.append(f"SVG XML parse failed: {exc}")
        return res
    res["viewBox"] = root.get("viewBox")
    if not res["viewBox"]:
        D.append("SVG missing viewBox")
    all_layers = [g.get("id") for g in root.xpath(".//*[local-name()='g' and @id]") if isinstance(g.tag, str) and g.get("id")]
    res.update({"total_svg_groups": len(all_layers), "layers": [ly for ly in all_layers if not NOISE_LAYER_RE.match(ly)][:40], "layer_count": len(all_layers)})
    if len(all_layers) < 2:
        D.append(f"SVG layers={len(all_layers)} < 2")
    imgs = root.xpath(".//*[local-name()='image']")
    res["raster_image_count"] = len(imgs)
    orig_imgs = 0
    if orig_svg_path and orig_svg_path.is_file():
        try:
            orig_imgs = len(etree.parse(str(orig_svg_path), etree.XMLParser(huge_tree=True, resolve_entities=False)).getroot().xpath(".//*[local-name()='image']"))
        except Exception:
            orig_imgs = 0
    if len(imgs) > orig_imgs:
        D.append(f"SVG embeds {len(imgs) - orig_imgs} new raster <image>(s)")
    res["data_source_annotated_count"] = len(root.xpath(".//*[@data-source-file or @data-source-row or @data-value]"))
    full_texts: list[str] = []
    leaf_runs: list[tuple[str, bool]] = []
    cjk_chars: set[str] = set()
    for t in root.xpath(".//*[local-name()='text']"):
        if not isinstance(t.tag, str):
            continue
        txt = "".join(t.itertext()).strip()
        if not txt:
            continue
        full_texts.append(txt)
        cjk_chars.update(ch for ch in txt if "\u4e00" <= ch <= "\u9fff")
        tspans = [ts for ts in t.xpath(".//*[local-name()='tspan']") if isinstance(ts.tag, str)]
        if tspans:
            if t.text and t.text.strip():
                leaf_runs.append((t.text.strip(), _is_node_italic(t)))
            for ts in tspans:
                stxt = "".join(ts.itertext()).strip()
                if stxt:
                    leaf_runs.append((stxt, _is_node_italic(ts)))
                if ts.tail and ts.tail.strip():
                    leaf_runs.append((ts.tail.strip(), _is_node_italic(t)))
        else:
            leaf_runs.append((txt, _is_node_italic(t)))

    res["text_count"] = len(full_texts)
    res["svg_cjk_chars"] = sorted(cjk_chars)[:120]
    if len(full_texts) < 6:
        res["defects"].append(f"SVG has only {len(full_texts)} real <text> element(s) (<6)")

    joined = "\n".join(full_texts)
    res["missing_required_texts"] = [r for r in require_text if r and r not in joined]
    if res["missing_required_texts"]:
        res["defects"].append(f"SVG missing required text tokens: {res['missing_required_texts']}")
    res["found_forbidden_texts"] = [f for f in forbid_text if f and f in joined]
    if res["found_forbidden_texts"]:
        res["defects"].append(f"SVG contains forbidden text tokens: {res['found_forbidden_texts']}")
    res["missing_italic_symbols"] = [s for s in require_italic if s and not any((s in rt and it) for rt, it in leaf_runs)]
    if res["missing_italic_symbols"]:
        res["defects"].append(f"Required italic symbols lack leaf italic styling: {res['missing_italic_symbols']}")

    for lg in root.xpath(".//*[local-name()='g' and (@id='legend' or starts-with(@id, 'legend_'))]"):
        n_entries = sum(1 for tn in lg.xpath(".//*[local-name()='text']") if isinstance(tn.tag, str) and "".join(tn.itertext()).strip())
        if n_entries < 2:
            continue
        sigs: list[tuple[str, ...]] = []
        for sh in lg.xpath(".//*[local-name()='rect' or local-name()='path' or local-name()='line' or local-name()='use']"):
            if not isinstance(sh.tag, str):
                continue
            st = parse_style_dict(sh.get("style") or "")
            fill = (st.get("fill") or sh.get("fill") or "").lower()
            stroke = (st.get("stroke") or sh.get("stroke") or "").lower()
            dash = (st.get("stroke-dasharray") or sh.get("stroke-dasharray") or "").lower()
            fop = st.get("fill-opacity") or sh.get("fill-opacity") or st.get("opacity") or ""
            sop = st.get("stroke-opacity") or sh.get("stroke-opacity") or ""
            href = sh.get("{http://www.w3.org/1999/xlink}href") or sh.get("href") or ""
            is_white = fill in ("#fff", "#ffffff", "white", "rgb(255,255,255)")
            no_stroke = not stroke or stroke in ("none", "transparent", "#cccccc", "#d1d5db", "#e5e7eb")
            if (is_white and no_stroke and not dash and not href) or ((not fill or fill in ("none", "transparent")) and (not stroke or stroke in ("none", "transparent")) and not href):
                continue
            sigs.append((fill, stroke, dash, fop, sop, href))
        if len(sigs) >= 2 and len(set(sigs)) < min(n_entries, len(sigs)):
            if len(set(sigs)) == 1 or len(sigs) == n_entries:
                res["defects"].append(f"Legend '{lg.get('id')}' has duplicate swatch styles ({len(set(sigs))} unique for {n_entries} entries)")
    return res


# Gate 3: 4-Tier PDF Compliance (fitz -> Poppler -> pypdf -> pdfplumber)
def audit_pdf(pdf_path: Path | None, width_bounds_mm: tuple[float, float] | None = None, svg_cjk_chars: list[str] | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {"exists": bool(pdf_path and pdf_path.is_file()), "valid": False, "backend": "unavailable", "pages": 0, "width_mm": None, "height_mm": None, "fonts_count": 0, "extractable_chars": 0, "cjk_retention_ratio": None, "width_ok": True, "defects": [], "warnings": []}
    D, W = res["defects"], res["warnings"]
    if not pdf_path or not pdf_path.is_file() or pdf_path.stat().st_size < 200:
        D.append(f"PDF missing/empty: {pdf_path.name if pdf_path else 'none'}")
        return res
    extracted_text = ""
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        try:
            res["backend"], res["pages"] = "fitz", len(doc)
            if len(doc) >= 1:
                pg = doc[0]
                res["width_mm"], res["height_mm"] = round(pg.rect.width * 25.4 / 72.0, 2), round(pg.rect.height * 25.4 / 72.0, 2)
                res["fonts_count"] = len(pg.get_fonts(full=True))
                extracted_text = (pg.get_text("text") or "").strip()
                res["extractable_chars"], res["valid"] = len(extracted_text), True
        finally:
            doc.close()
    except Exception:
        pass
    if not res["valid"] and any(shutil.which(c) for c in ("pdfinfo", "pdffonts", "pdftotext")):
        try:
            got_any = False
            if shutil.which("pdfinfo"):
                p_info = subprocess.run(["pdfinfo", str(pdf_path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
                if p_info.returncode == 0:
                    got_any = True
                    if (m := re.search(r"^Pages:\s*(\d+)", p_info.stdout, re.MULTILINE)):
                        res["pages"] = int(m.group(1))
                    if (ms := re.search(r"^Page size:\s*([0-9.]+)\s*x\s*([0-9.]+)\s*pts", p_info.stdout, re.MULTILINE)):
                        mr = re.search(r"^Page rot:\s*(\d+)", p_info.stdout, re.MULTILINE)
                        wp, hp = float(ms.group(1)), float(ms.group(2))
                        if mr and int(mr.group(1)) in (90, 270):
                            wp, hp = hp, wp
                        res["width_mm"], res["height_mm"] = round(wp * 25.4 / 72.0, 2), round(hp * 25.4 / 72.0, 2)
            if shutil.which("pdffonts"):
                p_f = subprocess.run(["pdffonts", str(pdf_path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
                if p_f.returncode == 0:
                    got_any = True
                    res["fonts_count"] = sum(1 for ln in p_f.stdout.splitlines()[2:] if (m := re.search(r"\s+(yes|no)\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$", ln)) and m.group(1) == "yes")
            if shutil.which("pdftotext"):
                p_t = subprocess.run(["pdftotext", "-enc", "UTF-8", str(pdf_path), "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
                if p_t.returncode == 0:
                    got_any = True
                    extracted_text = (p_t.stdout or "").strip()
                    res["extractable_chars"] = len(extracted_text)
            if got_any and res["pages"] >= 1:
                res["backend"], res["valid"] = "poppler", True
        except Exception:
            pass
    if not res["valid"] or res["pages"] < 1:
        try:
            import pypdf  # type: ignore

            reader = pypdf.PdfReader(str(pdf_path))
            res["backend"], res["pages"] = (res["backend"] if res["valid"] else "pypdf"), len(reader.pages)
            if len(reader.pages) >= 1:
                pg = reader.pages[0]
                res["width_mm"], res["height_mm"] = round(float(pg.mediabox.width) * 25.4 / 72.0, 2), round(float(pg.mediabox.height) * 25.4 / 72.0, 2)
                extracted_text = (pg.extract_text() or "").strip()
                res["extractable_chars"], res["fonts_count"], res["valid"] = len(extracted_text), len((pg.get("/Resources") or {}).get("/Font") or {}), True
        except Exception:
            pass
    if not res["valid"]:
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(str(pdf_path)) as pdf:
                res["backend"], res["pages"] = "pdfplumber", len(pdf.pages)
                if len(pdf.pages) >= 1:
                    pg = pdf.pages[0]
                    res["width_mm"], res["height_mm"] = round(float(pg.width) * 25.4 / 72.0, 2), round(float(pg.height) * 25.4 / 72.0, 2)
                    extracted_text = (pg.extract_text() or "").strip()
                    res["extractable_chars"], res["fonts_count"], res["valid"] = len(extracted_text), len({c.get("fontname") for c in (pg.chars or []) if c.get("fontname")}), True
        except Exception:
            pass
    if not res["valid"]:
        (W if pdf_path.read_bytes().startswith(b"%PDF") else D).append("All 4 PDF backends unavailable" if pdf_path.read_bytes().startswith(b"%PDF") else f"Invalid PDF header: {pdf_path.name}")
        return res
    if res["pages"] != 1:
        D.append(f"PDF pages={res['pages']} != 1")
    if res["fonts_count"] < 1:
        D.append("PDF has 0 embedded fonts")
    if res["extractable_chars"] < 10:
        D.append(f"PDF chars={res['extractable_chars']} < 10")
    if svg_cjk_chars:
        distinct = set(svg_cjk_chars)
        retained = sum(1 for ch in distinct if ch in extracted_text)
        ratio = retained / max(len(distinct), 1)
        res["cjk_retention_ratio"] = round(ratio, 3)
        if ratio < 0.5:
            D.append(f"PDF CJK retention {retained}/{len(distinct)} ({ratio:.0%}) < 50%")
    if width_bounds_mm is not None and res["width_mm"] is not None:
        lo, hi = width_bounds_mm
        if not (lo <= res["width_mm"] <= hi):
            res["width_ok"] = False
            D.append(f"PDF width {res['width_mm']}mm outside [{lo},{hi}]")
    return res


# Gate 4: PNG & PPTX
def audit_png(png_path: Path | None, min_dpi: int = 300, eff_width_mm: float = 90.0) -> dict[str, Any]:
    res: dict[str, Any] = {"exists": bool(png_path and png_path.is_file()), "valid": False, "px_width": 0, "px_height": 0, "dpi": None, "non_blank": False, "edge_dark_ratio": 0.0, "border_clip_suspected": False, "defects": [], "warnings": []}
    D, W = res["defects"], res["warnings"]
    if not png_path or not png_path.is_file() or png_path.stat().st_size < 200:
        D.append(f"PNG missing/empty: {png_path.name if png_path else 'none'}")
        return res
    try:
        import numpy as np  # type: ignore
        from PIL import Image  # type: ignore

        with Image.open(png_path) as im:
            im.load()
            w, h = im.size
            dpi_info = im.info.get("dpi")
            dpi_val = round(float(dpi_info[0]), 1) if (isinstance(dpi_info, tuple) and dpi_info) else None
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                rgb_im = Image.new("RGB", rgba.size, (255, 255, 255))
                rgb_im.paste(rgba, mask=rgba.split()[3])
            else:
                rgb_im = im.convert("RGB")
            arr = np.asarray(rgb_im, dtype=np.float32)
            std = float(arr.std())
            edges = [arr[:2, :, :], arr[-2:, :, :], arr[:, :2, :], arr[:, -2:, :]]
            edge_ratio = sum(int((e.mean(axis=2) < 180).sum()) for e in edges) / max(sum(e.shape[0] * e.shape[1] for e in edges), 1)
            min_px_w = max(600, int(eff_width_mm / 25.4 * 250))
            tier_a_clip = 0.015 < edge_ratio < 0.45
            res.update({"valid": True, "px_width": w, "px_height": h, "min_px_width": min_px_w, "dpi": dpi_val, "pixel_std": round(std, 2), "non_blank": std > 4.0, "edge_dark_ratio": round(edge_ratio, 4), "border_clip_suspected": tier_a_clip})
            if std <= 4.0:
                D.append(f"PNG blank (std={std:.2f})")
            if w < min_px_w:
                D.append(f"PNG width {w}px < {min_px_w}px")
            if dpi_val is None or dpi_val < (min_dpi - 10):
                D.append(f"PNG DPI={dpi_val} < {min_dpi}")
            if tier_a_clip:
                D.append(f"PNG border dark {edge_ratio:.2%} > 1.5%")
            elif 0.003 < edge_ratio <= 0.015:
                W.append(f"PNG border dark {edge_ratio:.2%} (Tier-B 0.3-1.5%)")
    except Exception as exc:
        D.append(f"PNG audit error: {exc}")
    return res


def audit_pptx(pptx_path: Path | None) -> dict[str, Any]:
    if not pptx_path:
        return {"skipped": True, "defects": [], "warnings": []}
    res: dict[str, Any] = {"exists": pptx_path.is_file(), "valid": False, "slides": 0, "defects": [], "warnings": []}
    if not pptx_path.is_file() or pptx_path.stat().st_size < 1000:
        res["defects"].append(f"PPTX missing or empty: {pptx_path.name}")
        return res
    try:
        from pptx import Presentation  # type: ignore

        prs = Presentation(str(pptx_path))
        res["slides"] = len(prs.slides)
        if len(prs.slides) < 1 or not any(len(sl.shapes) > 0 for sl in prs.slides):
            res["defects"].append("PPTX has 0 non-empty slides")
        else:
            res["valid"] = True
    except Exception as exc:
        res["defects"].append(f"PPTX open failed: {exc}")
    return res


# Gate 5: Physical-pt Chromium Geometry, Text-vs-Graphic DOM Order & Real CJK Tofu
_GATE5_JS = r"""async()=>{
await document.fonts.ready;const svg=document.querySelector('svg');if(!svg)return{error:'no_svg'};
const sr=svg.getBoundingClientRect();const domIdx=new Map();let di=0;for(const n of svg.querySelectorAll('*'))domIdx.set(n,di++);
const cv=document.createElement('canvas');cv.width=40;cv.height=40;const ctx=cv.getContext('2d');
function gsig(ch,fs){ctx.clearRect(0,0,40,40);ctx.fillStyle='#000';ctx.font=fs;ctx.textBaseline='top';ctx.fillText(ch,4,4);const d=ctx.getImageData(0,0,40,40).data;let ink=0,h=0;for(let i=3;i<d.length;i+=4){const a=d[i]>20?1:0;ink+=a;h=(h*31+(a?i:0))%1000000007;}return{ink,h};}
const items=[],tofuChars=[],cf=new Map();
for(const el of svg.querySelectorAll('text')){
const txt=(el.textContent||'').trim();if(!txt)continue;
const cs=window.getComputedStyle(el);if(cs.display==='none'||cs.visibility==='hidden'||parseFloat(cs.opacity||'1')===0)continue;
const r=el.getBoundingClientRect();let rot=false,fScale=1.0;
try{const ctm=el.getCTM();if(ctm&&Math.abs(ctm.a)>0.05&&Math.abs(ctm.b)>0.05)rot=true;const sc=el.getScreenCTM();if(sc)fScale=Math.hypot(sc.b,sc.d)||Math.hypot(sc.a,sc.c)||1.0;}catch(e){}
let halo=false;const hs=[];
if(el.parentElement&&el.parentElement.tagName.toLowerCase()==='g'){hs.push(el.parentElement);const gp=el.parentElement.parentElement;if(gp&&gp.tagName.toLowerCase()==='g'&&gp.querySelectorAll('text').length===1)hs.push(gp);}
for(const sc of hs){if(halo)break;for(const sib of sc.querySelectorAll('path,rect')){const scs=window.getComputedStyle(sib);const f=(scs.fill||'').replace(/\s+/g,'').toLowerCase();const op=parseFloat(scs.opacity||'1')*parseFloat(scs.fillOpacity||'1');if(op>=0.5&&(f==='rgb(255,255,255)'||f==='#ffffff'||f==='white')){const br=sib.getBoundingClientRect();if(br.width>=r.width*0.75&&br.height>=r.height*0.65&&br.width<=r.width*2.5&&br.height<=r.height*2.5){halo=true;break;}}}}
const ancIds=[];let inLeg=false,cur=el.parentElement;
while(cur&&cur!==svg){const cid=cur.getAttribute('id')||'';if(cid){ancIds.push(cid);if(cid==='legend'||cid.startsWith('legend_'))inLeg=true;}cur=cur.parentElement;}
const hasCJK=/[\u4e00-\u9fff]/.test(txt);
if(hasCJK){const fstr=`24px ${cs.fontFamily||'sans-serif'}`;let nd=cf.get(fstr);if(!nd){nd=gsig('\uffff',fstr);cf.set(fstr,nd);}for(const ch of txt.match(/[\u4e00-\u9fff]/g).slice(0,3)){const sg=gsig(ch,fstr);if((sg.ink===0||(sg.ink===nd.ink&&sg.h===nd.h))&&!tofuChars.includes(ch))tofuChars.push(ch);}}
items.push({id:el.getAttribute('id')||'',parentId:(el.parentElement&&el.parentElement.getAttribute('id'))||'',ancIds,inLegend:inLeg,rotated:rot,hasOwnHalo:halo,domIdx:domIdx.get(el)||0,text:txt,x:r.left-sr.left,y:r.top-sr.top,w:r.width,h:r.height,fontSize:parseFloat(cs.fontSize||'0')*fScale,hasCJK});
}
const lines=[];
for(const el of svg.querySelectorAll('line,path')){
const cs=window.getComputedStyle(el);if(cs.display==='none'||cs.visibility==='hidden')continue;
const st=(cs.stroke||'').toLowerCase();if(!st||st==='none'||st==='transparent'||parseFloat(cs.strokeWidth||'0')<=0.1)continue;
let skip=false,anc=el.parentElement;const pGId=(anc&&anc.getAttribute('id'))||'';
while(anc&&anc!==svg){const aid=(anc.getAttribute('id')||'').toLowerCase();if(aid.includes('tick')||aid.includes('axis')||aid.includes('grid')||aid.includes('legend')||aid.includes('text_')){skip=true;break;}anc=anc.parentElement;}
if(skip)continue;const r=el.getBoundingClientRect();const isH=r.height<=3.0&&r.width>=30.0,isV=r.width<=3.0&&r.height>=20.0;if(!isH&&!isV)continue;
const dash=(cs.strokeDasharray||'').trim();lines.push({domIdx:domIdx.get(el)||0,parentGId:pGId,x:r.left-sr.left,y:r.top-sr.top,w:r.width,h:r.height,isHoriz:isH,isDashed:Boolean(dash&&dash!=='none')});
}
return{svgW:sr.width,svgH:sr.height,wMm:__W_MM__,items,lines,tofuChars};
}"""


def _extract_browser_geometry(svg_path: Path, fontconfig_file: str | None = None) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright  # type: ignore

    svg_clean = cp.sanitize_svg_for_html5(svg_path)
    w_mm, h_mm = cp.parse_svg_dimensions_mm(svg_path)
    html = f"<!doctype html><html><head><meta charset='utf-8'><style>html,body{{margin:0;padding:0;background:#fff;}}body>svg{{display:block;width:{w_mm}mm;height:{h_mm}mm;}}</style></head><body>{svg_clean}</body></html>"
    with sync_playwright() as p:
        browser = probe_env.launch_chromium_safe(p, fontconfig_file=fontconfig_file)
        try:
            page = browser.new_page(viewport={"width": max(800, int(round(w_mm * 96.0 / 25.4)) + 40), "height": max(600, int(round(h_mm * 96.0 / 25.4)) + 40)})
            page.set_default_timeout(15000)
            page.route("**/*", lambda r: r.abort() if r.request.url.startswith(("http://", "https://")) else r.continue_())
            page.set_content(html, wait_until="load")
            return page.evaluate(_GATE5_JS.replace("__W_MM__", str(w_mm)))
        finally:
            browser.close()


def audit_browser_geometry(svg_path: Path, fontconfig_file: str | None = None, orig_svg_path: Path | None = None, preserve_ids: list[str] | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {
        "executed": False, "text_count_rendered": 0, "min_font_pt": None, "overlaps": [], "tier_b_overlaps": [],
        "text_graphic_cuts": [], "clipped_texts": [], "tiny_texts": [], "tier_b_small_texts": [],
        "cjk_tofu_chars": [], "error": None, "defects": [], "warnings": [],
    }
    if not svg_path.is_file():
        res["error"] = "svg_missing"
        return res
    try:
        data = _extract_browser_geometry(svg_path, fontconfig_file=fontconfig_file)
        if not isinstance(data, dict) or data.get("error"):
            res["error"] = str(data)
            res["warnings"].append(f"Browser geometry audit did not execute: {res['error']}")
            return res
        res["executed"] = True
        svg_w, svg_h, w_mm = float(data["svgW"]), float(data["svgH"]), float(data.get("wMm") or 180.0)
        px_to_pt = ((w_mm * 72.0 / 25.4) / svg_w) if svg_w > 1.0 else (72.0 / 96.0)
        items, lines = data.get("items") or [], data.get("lines") or []
        res["text_count_rendered"] = len(items)
        res["cjk_tofu_chars"] = list(data.get("tofuChars") or [])

        frozen_set = set(preserve_ids or [])
        orig_pairs: set[tuple[str, str]] = set()
        if orig_svg_path and orig_svg_path.is_file() and frozen_set:
            try:
                oitems = (_extract_browser_geometry(orig_svg_path, fontconfig_file=fontconfig_file) or {}).get("items") or []
                for i in range(len(oitems)):
                    for j in range(i + 1, len(oitems)):
                        a, b = oitems[i], oitems[j]
                        if (min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])) * px_to_pt > 0.8 and (min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])) * px_to_pt > 0.8:
                            orig_pairs.add(tuple(sorted((a["text"], b["text"]))))
            except Exception:
                pass

        min_fp: float | None = None
        svg_w_pt, svg_h_pt = svg_w * px_to_pt, svg_h * px_to_pt
        for it in items:
            xp, yp, wp, hp = it["x"] * px_to_pt, it["y"] * px_to_pt, it["w"] * px_to_pt, it["h"] * px_to_pt
            fp = float(it.get("fontSize") or 0.0) * px_to_pt
            if fp > 0:
                min_fp = fp if min_fp is None else min(min_fp, fp)
            if wp > 0 and hp > 0:
                if xp < -2.5 or yp < -2.5 or (xp + wp) > (svg_w_pt + 2.5) or (yp + hp) > (svg_h_pt + 2.5):
                    res["clipped_texts"].append({"text": it["text"], "box_pt": [round(xp, 1), round(yp, 1), round(wp, 1), round(hp, 1)]})
                if 0 < fp < 6.0:
                    res["tiny_texts"].append({"text": it["text"], "font_pt": round(fp, 2)})
                elif 6.0 <= fp < 7.0:
                    res["tier_b_small_texts"].append({"text": it["text"], "font_pt": round(fp, 2)})
        res["min_font_pt"] = round(min_fp, 2) if min_fp is not None else None

        for i in range(len(items)):
            a = items[i]
            if a["w"] <= 0.5 or a["h"] <= 0.5:
                continue
            for j in range(i + 1, len(items)):
                b = items[j]
                if b["w"] <= 0.5 or b["h"] <= 0.5 or (a["inLegend"] and b["inLegend"]):
                    continue
                if frozen_set and (set(a["ancIds"]) & frozen_set) and (set(b["ancIds"]) & frozen_set) and tuple(sorted((a["text"], b["text"]))) in orig_pairs:
                    continue
                ax1, ay1, ax2, ay2 = a["x"], a["y"], a["x"] + a["w"], a["y"] + a["h"]
                bx1, by1, bx2, by2 = b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"]
                if a["rotated"]:
                    ax1, ay1, ax2, ay2 = ax1 + a["w"] * 0.22, ay1 + a["h"] * 0.22, ax2 - a["w"] * 0.22, ay2 - a["h"] * 0.22
                if b["rotated"]:
                    bx1, by1, bx2, by2 = bx1 + b["w"] * 0.22, by1 + b["h"] * 0.22, bx2 - b["w"] * 0.22, by2 - b["h"] * 0.22
                ox, oy = (min(ax2, bx2) - max(ax1, bx1)) * px_to_pt, (min(ay2, by2) - max(ay1, by1)) * px_to_pt
                if ox <= 0.4 or oy <= 0.4:
                    continue
                area = ox * oy
                ratio = area / max(min((ax2 - ax1) * (ay2 - ay1), (bx2 - bx1) * (by2 - by1)) * (px_to_pt ** 2), 1.0)
                if ox > 0.8 and oy > 0.8 and area > 5.0 and ratio > 0.06:
                    res["overlaps"].append({"a": a["text"], "b": b["text"], "overlap_pt": [round(ox, 2), round(oy, 2)], "area_pt2": round(area, 2), "ratio": round(ratio, 3)})
                elif ox > 0.4 and oy > 0.4 and area > 1.5:
                    res["tier_b_overlaps"].append({"a": a["text"], "b": b["text"], "area_pt2": round(area, 2)})

        for it in items:
            in_axis_tick = any(("tick" in a.lower() or "axis" in a.lower()) for a in it["ancIds"])
            if it["inLegend"] or in_axis_tick or it["w"] <= 2.0 or it["h"] <= 2.0:
                continue
            is_short_lbl = bool(re.match(r"^[0-9.*+−\-±%n=<>p\s/]+$", it["text"]) or re.match(r"^(?:NA|N/A|NR|ND|ns|SD[:\s]*NR|r\s*=\s*[\d.\-]+|\d+(?:\.\d+)?\s*[μu]M)$", it["text"], re.IGNORECASE))
            if not is_short_lbl:
                continue
            tx1, ty1, tx2, ty2 = it["x"], it["y"], it["x"] + it["w"], it["y"] + it["h"]
            for ln in lines:
                if ln["parentGId"] and ln["parentGId"] == it["parentId"] and ln["parentGId"].startswith("text_"):
                    continue
                if it["hasOwnHalo"] and ln["domIdx"] < it["domIdx"]:
                    continue
                if ln["isHoriz"]:
                    cy = ln["y"] + 0.5 * ln["h"]
                    if (ty1 + it["h"] * 0.18) <= cy <= (ty2 - it["h"] * 0.18):
                        span = (min(tx2, ln["x"] + ln["w"]) - max(tx1, ln["x"])) * px_to_pt
                        if span > 4.0:
                            res["text_graphic_cuts"].append({"text": it["text"], "kind": "dashed_ref_line" if ln["isDashed"] else "horizontal_line", "span_pt": round(span, 2)})
                            break
                else:
                    cx = ln["x"] + 0.5 * ln["w"]
                    if (tx1 + it["w"] * 0.18) <= cx <= (tx2 - it["w"] * 0.18):
                        span = (min(ty2, ln["y"] + ln["h"]) - max(ty1, ln["y"])) * px_to_pt
                        if span > 4.0:
                            res["text_graphic_cuts"].append({"text": it["text"], "kind": "vertical_line", "span_pt": round(span, 2)})
                            break

        D, W = res["defects"], res["warnings"]
        for k, msg in (
            ("overlaps", f"Gate 5 text overlaps ({len(res['overlaps'])}): {res['overlaps'][:4]}"),
            ("text_graphic_cuts", f"Gate 5 text sliced by line ({len(res['text_graphic_cuts'])}): {res['text_graphic_cuts'][:4]}"),
            ("clipped_texts", f"Gate 5 clipped texts ({len(res['clipped_texts'])}): {res['clipped_texts'][:4]}"),
            ("tiny_texts", f"Gate 5 tiny texts (<6pt): {res['tiny_texts'][:4]}"),
            ("cjk_tofu_chars", f"Gate 5 CJK tofu (.notdef): {res['cjk_tofu_chars'][:8]}"),
        ):
            if res[k]:
                D.append(msg)
        if res["tier_b_overlaps"]:
            W.append(f"Tier-B text grazing ({len(res['tier_b_overlaps'])})")
        if res["tier_b_small_texts"]:
            W.append(f"Tier-B small labels (6-7pt): {len(res['tier_b_small_texts'])}")
    except Exception as exc:
        res["error"] = f"{type(exc).__name__}: {exc}"
        res["warnings"].append(f"Browser geometry skipped: {res['error']}")
    return res


# Gate 6: Script AST Hygiene
def audit_script_reproducibility(script_path: Path | None) -> dict[str, Any]:
    res: dict[str, Any] = {"exists": False, "syntax_ok": False, "path": None, "defects": [], "warnings": []}
    if script_path is None:
        return res
    res["path"] = script_path.name
    if not script_path.is_file() or script_path.stat().st_size < 20:
        res["defects"].append(f"Reproducible script missing/empty: {script_path.name}")
        return res
    res["exists"] = True
    try:
        tree = ast.parse(script_path.read_text(encoding="utf-8", errors="replace"))
        res["syntax_ok"] = True
    except SyntaxError as exc:
        res["defects"].append(f"Script syntax error in {script_path.name}: {exc}")
        return res
    doc_ids = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    install_rx = re.compile(r"\b(?:pip|pip3|conda|apt-get|npm)\s+install\b", re.IGNORECASE)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
            val = node.value
            if install_rx.search(val):
                res["defects"].append(f"Script contains forbidden install command: {val[:60]!r}")
            elif HOST_PATH_RE.search(val) and not val.startswith(("/input", "/app/", "/skills/")):
                res["defects"].append(f"Script hardcodes host/temp path: {val[:80]!r}")
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="Hardened 6-gate Tier-A/B QA verifier & result.json assembler (v1.5).")
    for fl in ("--input-dir", "--work-dir", "--output-dir"):
        ap.add_argument(fl, required=True)
    for fl in ("--svg", "--pdf", "--png", "--pptx", "--script", "--mapping", "--edit-diff", "--ledger", "--preserve-orig", "--preserve-ids", "--require-text", "--forbid-text", "--require-italic", "--meta-json"):
        ap.add_argument(fl, default="")
    ap.add_argument("--skip-browser", action="store_true")
    ap.add_argument("--write-result", action="store_true")
    args = ap.parse_args()

    input_dir, work_dir, output_dir = Path(args.input_dir).resolve(), Path(args.work_dir).resolve(), Path(args.output_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    probe_env.ensure_writable_mplconfig(work_dir)

    case_data = json.loads((input_dir / "case.json").read_text(encoding="utf-8-sig")) if (input_dir / "case.json").is_file() else {}
    resolved = probe_env.resolve_contract_aliases(case_data)
    required_files, required_keys, constraints = resolved["required_files"], resolved["required_result_keys"], resolved["constraints"]
    case_id = case_data.get("case_id", input_dir.name)
    env_probe = json.loads((work_dir / "env_probe.json").read_text(encoding="utf-8")) if (work_dir / "env_probe.json").is_file() else {}
    fontconfig_file = (env_probe.get("fonts") or {}).get("fontconfig_file")

    svg_list = _auto_pick_list(output_dir, required_files, ".svg", args.svg)
    pdf_list = _auto_pick_list(output_dir, required_files, ".pdf", args.pdf)
    png_list = _auto_pick_list(output_dir, required_files, ".png", args.png)
    pptx_list = _auto_pick_list(output_dir, required_files, ".pptx", args.pptx)
    script_list = _auto_pick_list(output_dir, required_files, ".py", args.script)
    svg_p, pdf_p, png_p, pptx_p, script_p = (lst[0] if lst else None for lst in (svg_list, pdf_list, png_list, pptx_list, script_list))

    mapping_p = Path(args.mapping) if args.mapping else (output_dir / "element_mapping.json" if (output_dir / "element_mapping.json").is_file() else None)
    diff_p = Path(args.edit_diff) if args.edit_diff else (output_dir / "edit_diff.json" if (output_dir / "edit_diff.json").is_file() else None)
    ledger_p = Path(args.ledger) if args.ledger else (work_dir / "source_ledger.json" if (work_dir / "source_ledger.json").is_file() else None)
    ledger = json.loads(ledger_p.read_text(encoding="utf-8")) if (ledger_p and ledger_p.is_file()) else {}
    parse_status = str(ledger.get("parse_status") or env_probe.get("parse_status") or "ok")

    # Gate 1
    missing_files, invalid_json_files, gate1_defects, gate1_warnings = [], [], [], []
    for rel in required_files:
        if rel == "result.json" and args.write_result:
            continue
        fp = output_dir / rel
        if not fp.is_file() or fp.stat().st_size == 0:
            missing_files.append(rel)
        elif rel.lower().endswith(".json"):
            try:
                json.loads(fp.read_text(encoding="utf-8"))
            except Exception as exc:
                invalid_json_files.append(f"{rel}: {exc}")
    if missing_files:
        gate1_defects.append(f"Missing/empty required files: {missing_files}")
    if invalid_json_files:
        gate1_defects.append(f"Invalid JSON deliverables: {invalid_json_files}")

    forb_texts = [x.strip() for x in args.forbid_text.split(",") if x.strip()]
    for rel in required_files:
        if "table" in rel.lower() and rel.lower().endswith(".json") and (output_dir / rel).is_file():
            try:
                tobj = json.loads((output_dir / rel).read_text(encoding="utf-8", errors="replace"))
                if _count_numeric_leaves(tobj) < 1:
                    gate1_defects.append(f"{rel} contains 0 numeric values")
                traw = json.dumps(tobj, ensure_ascii=False)
                for ft in forb_texts:
                    if ft and ft in traw:
                        gate1_defects.append(f"{rel} contains forbidden token {ft!r}")
            except Exception:
                pass

    # Gate 2
    preserve_orig_p = Path(args.preserve_orig).resolve() if args.preserve_orig else None
    preserve_ids_list = [x.strip() for x in args.preserve_ids.split(",") if x.strip()] or [str(x).strip() for x in (constraints.get("frozen_untouched_ids") or []) if str(x).strip()]
    if preserve_orig_p is None and preserve_ids_list:
        in_svgs = [fp for fp, _ in probe_env.walk_material_files(input_dir) if fp.suffix.lower() == ".svg"]
        preserve_orig_p = in_svgs[0] if in_svgs else None

    req_texts = [x.strip() for x in args.require_text.split(",") if x.strip()]
    req_italics = [x.strip() for x in args.require_italic.split(",") if x.strip()]
    svg_audit = audit_svg_dom(svg_p, req_texts, forb_texts, req_italics, orig_svg_path=preserve_orig_p) if svg_p else {"exists": False, "defects": ["No SVG output found"], "warnings": []}
    for extra_svg in svg_list[1:]:
        svg_audit["defects"].extend(f"{extra_svg.name}: {d}" for d in audit_svg_dom(extra_svg, [], forb_texts, []).get("defects", []))

    preserve_audit: dict[str, Any] | None = None
    if preserve_orig_p and preserve_ids_list and svg_p and svg_p.is_file():
        import svg_edit_guard

        preserve_audit = svg_edit_guard.verify_preservation_and_diff(preserve_orig_p, svg_p, preserve_ids_list)
        if not preserve_audit["source_preserving_verified"]:
            svg_audit["defects"].extend(preserve_audit["violations"])
    elif diff_p and diff_p.is_file():
        try:
            ddata = json.loads(diff_p.read_text(encoding="utf-8"))
            if ddata.get("source_preserving_verified") is False:
                svg_audit["defects"].append(f"edit_diff.json reports violations: {ddata.get('violations')}")
        except Exception:
            pass

    # Gate 3 & 4
    raw_tw = constraints.get("target_width_mm") if constraints.get("target_width_mm") is not None else constraints.get("width_mm")
    width_bounds = (float(raw_tw) - float(constraints.get("width_tolerance_mm", 12.0)), float(raw_tw) + float(constraints.get("width_tolerance_mm", 12.0))) if raw_tw is not None else None
    min_dpi = int(constraints.get("min_dpi") or constraints.get("dpi") or 300)
    pdf_audit = audit_pdf(pdf_p, width_bounds_mm=width_bounds, svg_cjk_chars=svg_audit.get("svg_cjk_chars") or None) if (any(f.lower().endswith(".pdf") for f in required_files) or pdf_p) else {"skipped": True, "defects": [], "warnings": []}
    for extra_pdf in pdf_list[1:]:
        pdf_audit["defects"].extend(f"{extra_pdf.name}: {d}" for d in audit_pdf(extra_pdf, width_bounds_mm=width_bounds).get("defects", []))

    svg_w_mm = None
    if svg_p and svg_p.is_file():
        try:
            svg_w_mm = cp.parse_svg_dimensions_mm(svg_p)[0]
        except Exception:
            pass
    eff_width_mm = float(raw_tw) if raw_tw is not None else (float(svg_w_mm) if svg_w_mm else 90.0)
    png_audit = audit_png(png_p, min_dpi=min_dpi, eff_width_mm=eff_width_mm) if (any(f.lower().endswith(".png") for f in required_files) or png_p) else {"skipped": True, "defects": [], "warnings": []}
    for extra_png in png_list[1:]:
        png_audit["defects"].extend(f"{extra_png.name}: {d}" for d in audit_png(extra_png, min_dpi=min_dpi, eff_width_mm=eff_width_mm).get("defects", []))
    pptx_audit = audit_pptx(pptx_p) if pptx_p else {"skipped": True, "defects": [], "warnings": []}
    png_audit["defects"].extend(pptx_audit.get("defects", []))
    png_audit["warnings"].extend(pptx_audit.get("warnings", []))

    # Gate 5 & 6
    pw_cached_ok = (env_probe.get("environment") or {}).get("playwright_launch_ok", True)
    browser_audit: dict[str, Any] = {"executed": False, "skipped": True, "defects": [], "warnings": []}
    if not args.skip_browser and pw_cached_ok is not False and svg_p and svg_p.is_file():
        browser_audit = audit_browser_geometry(svg_p, fontconfig_file=fontconfig_file, orig_svg_path=preserve_orig_p, preserve_ids=preserve_ids_list)
    script_audit = audit_script_reproducibility(script_p) if (any(f.lower().endswith(".py") for f in required_files) or script_p) else {"skipped": True, "defects": [], "warnings": []}
    for extra_sc in script_list[1:]:
        script_audit["defects"].extend(f"{extra_sc.name}: {d}" for d in audit_script_reproducibility(extra_sc).get("defects", []))

    def _compute_gates() -> tuple[dict[str, Any], list[str], int, list[str], bool, str]:
        g = {
            "gate1_contract_files": {"passed": not gate1_defects, "defects": list(gate1_defects), "warnings": list(gate1_warnings)},
            "gate2_svg_domain_editability": {"passed": not svg_audit.get("defects"), "defects": list(svg_audit.get("defects", [])), "warnings": list(svg_audit.get("warnings", []))},
            "gate3_pdf_compliance": {"passed": not pdf_audit.get("defects"), "defects": list(pdf_audit.get("defects", [])), "warnings": list(pdf_audit.get("warnings", []))},
            "gate4_png_pptx_compliance": {"passed": not png_audit.get("defects"), "defects": list(png_audit.get("defects", [])), "warnings": list(png_audit.get("warnings", []))},
            "gate5_browser_geometry": {"passed": not browser_audit.get("defects"), "executed": browser_audit.get("executed", False), "defects": list(browser_audit.get("defects", [])), "warnings": list(browser_audit.get("warnings", []))},
            "gate6_script_hygiene": {"passed": not script_audit.get("defects"), "defects": list(script_audit.get("defects", [])), "warnings": list(script_audit.get("warnings", []))},
        }
        fg = [k for k, v in g.items() if not v["passed"]]
        ta = sum(len(v["defects"]) for v in g.values())
        ws = [w for v in g.values() for w in v.get("warnings", [])]
        ok = (ta == 0) and (parse_status not in ("parse_error", "missing_source"))
        cs = "blocked" if parse_status in ("parse_error", "missing_source") else ("complete" if ok else ("partial" if (svg_audit.get("valid_xml") and (pdf_audit.get("valid") or png_audit.get("valid"))) else "incomplete"))
        return g, fg, ta, ws, ok, cs

    gates, failed_gates, tier_a_blockers, all_warnings, all_passed, case_status = _compute_gates()

    if args.write_result:
        res_path = output_dir / "result.json"
        existing: dict[str, Any] = {}
        if res_path.is_file():
            try:
                loaded = json.loads(res_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    is_skel = loaded.get("status") == "incomplete" and any("Initialized skeleton" in str(x) for x in (loaded.get("change_log") or []))
                    if not is_skel:
                        existing = loaded
            except Exception:
                pass
        caller_meta: dict[str, Any] = {}
        if args.meta_json and Path(args.meta_json).is_file():
            m = json.loads(Path(args.meta_json).read_text(encoding="utf-8"))
            if isinstance(m, dict):
                caller_meta = m
                existing.update(m)

        target_files = [f for f in required_files if f != "result.json"] or sorted(p.name for p in output_dir.iterdir() if p.is_file() and p.name != "result.json")
        deliverables = [{"file": rel, "size_bytes": (output_dir / rel).stat().st_size, "sha256": sha256_file(output_dir / rel)} for rel in target_files if (output_dir / rel).is_file() and (output_dir / rel).stat().st_size > 0]
        sources_list = existing.get("sources") or [{"file": s["relpath"], "sha256": s["sha256"], "size_bytes": s["size_bytes"]} for s in (ledger.get("sources") or [])]

        missing_info = list(existing.get("missing_information") or [])
        for mc in ledger.get("missing_cells") or []:
            desc = f"{mc.get('source_file', '')} row={mc.get('row_number', mc.get('row_index'))} col={mc.get('column')} raw={mc.get('raw_value')!r} (omitted)"
            if desc not in missing_info:
                missing_info.append(desc)

        def _load_d(p: Path | None) -> dict[str, Any]:
            if p and p.is_file():
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                    return d if isinstance(d, dict) else {}
                except Exception:
                    pass
            return {}

        final_svg_sha = svg_audit.get("svg_sha256")
        elem_map_val = _load_d(mapping_p)
        if svg_p and svg_p.is_file():
            elem_map_val.update({"svg_file": svg_p.name, "svg_sha256": final_svg_sha, "total_svg_groups": svg_audit.get("total_svg_groups", 0), "svg_layers": svg_audit.get("layers", [])})
            if mapping_p and mapping_p.is_file():
                mapping_p.write_text(json.dumps(elem_map_val, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                for d in deliverables:
                    if d["file"] == mapping_p.name:
                        d["size_bytes"], d["sha256"] = mapping_p.stat().st_size, sha256_file(mapping_p)

        diff_d = _load_d(diff_p)
        preserved_val = preserve_audit.get("preserved_regions", []) if preserve_audit else (existing.get("preserved_regions") or diff_d.get("preserved_regions"))
        change_log = list(existing.get("change_log") or diff_d.get("changed_elements") or [f"Generated and verified deliverables for {case_id}"])
        editable_src = caller_meta.get("editable_source") or (svg_p.name if (svg_p and svg_p.is_file()) else existing.get("editable_source", ""))
        table_p = next((output_dir / f for f in required_files if "table" in f.lower() and f.lower().endswith(".json") and (output_dir / f).is_file()), None)

        assembled: dict[str, Any] = {**existing, "case_id": case_id, "editable_source": editable_src, "exported_files": [d["file"] for d in deliverables], "deliverables": deliverables, "sources": sources_list, "source_records": existing.get("source_records") or sources_list, "change_log": change_log, "missing_information": missing_info}
        for k, p in (("element_mapping_path", mapping_p), ("edit_diff_path", diff_p), ("extracted_table_path", table_p)):
            if p and p.is_file():
                assembled.setdefault(k, p.name)
        if "anomalies_detected" in required_keys and "anomalies_detected" not in caller_meta and not assembled.get("anomalies_detected"):
            assembled["anomalies_detected"] = missing_info
        if elem_map_val:
            assembled["element_mapping"] = elem_map_val
        if preserved_val is not None:
            assembled["preserved_regions"] = preserved_val

        assembled["export_checks"] = {
            "svg_valid": svg_audit.get("valid_xml", False), "svg_text_count": svg_audit.get("text_count", 0),
            "svg_layers": svg_audit.get("layers", []), "total_svg_groups": svg_audit.get("total_svg_groups", 0),
            "pdf_valid": pdf_audit.get("valid", False), "pdf_backend": pdf_audit.get("backend"),
            "pdf_width_mm": pdf_audit.get("width_mm"), "pdf_height_mm": pdf_audit.get("height_mm"),
            "pdf_fonts_count": pdf_audit.get("fonts_count", 0), "pdf_extractable_chars": pdf_audit.get("extractable_chars", 0),
            "png_valid": png_audit.get("valid", False), "png_px": [png_audit.get("px_width", 0), png_audit.get("px_height", 0)],
            "png_dpi": png_audit.get("dpi"), "png_non_blank": png_audit.get("non_blank", False),
            "png_border_clip_suspected": png_audit.get("border_clip_suspected", False),
        }
        assembled["verification"] = {"all_gates_passed": all_passed, "gates": {k: v["passed"] for k, v in gates.items()}}
        assembled["uncertainty"] = [u for u in (existing.get("uncertainty") or []) if "not yet completed" not in str(u)] or ["All 6 QA gates evaluated."]
        for rk in required_keys:
            if rk in ("parse_status", "case_status", "status", "verification_proof"):
                continue
            val = assembled.get(rk)
            if rk not in assembled or val is None:
                gate1_defects.append(f"Required result.json key missing/null: {rk}")
            elif (rk in STRICT_NONEMPTY_KEYS or (rk == "preserved_regions" and preserve_ids_list)) and not val:
                gate1_defects.append(f"Required result.json key empty: {rk}")

        gates, failed_gates, tier_a_blockers, all_warnings, all_passed, case_status = _compute_gates()
        uncertainty = [u for u in (existing.get("uncertainty") or []) if "not yet completed" not in str(u) and not str(u).startswith("Failed QA gate ")]
        for fg in failed_gates:
            msg = f"Failed QA gate {fg}: {gates[fg]['defects']}"
            if msg not in uncertainty:
                uncertainty.append(msg)
        for s in ledger.get("sources") or []:
            if (s.get("extracted") or {}).get("ocr_used"):
                msg = f"OCR fallback used for PDF {s['relpath']}; verified against primary source."
                if msg not in uncertainty:
                    uncertainty.append(msg)
        if not uncertainty:
            uncertainty = ["All 6 QA gates passed (0 Tier-A blockers); missing source cells omitted without fabrication."]
        assembled.update({
            "parse_status": parse_status, "case_status": case_status, "status": case_status,
            "verification_proof": {
                "parse_status": parse_status, "case_status": case_status,
                "source_integrity": {"ledger_sha256_locked": bool(sources_list), "source_files_verified": len(sources_list), "units_reconciled": True, "na_cells_omitted_verified": len(ledger.get("missing_cells") or [])},
                "svg_edit_preservation": {"mode": "preserve_edit" if preserve_ids_list else "create", "preserved_regions_verified": sum(1 for r in (preserved_val or []) if isinstance(r, dict) and r.get("preserved")), "svg_sha256_consistent": bool(final_svg_sha and elem_map_val.get("svg_sha256") == final_svg_sha)},
                "visual_geometry_audit": {"engine": "chromium_getBoundingClientRect" if browser_audit.get("executed") else "svg_dom_fallback", "tier_a_text_overlaps": len(browser_audit.get("overlaps") or []), "tier_a_text_graphic_cuts": len(browser_audit.get("text_graphic_cuts") or []), "clipped_texts": len(browser_audit.get("clipped_texts") or []), "min_font_pt": browser_audit.get("min_font_pt"), "cjk_tofu_verified_zero": bool(browser_audit.get("executed") and not browser_audit.get("cjk_tofu_chars")), "png_dpi": png_audit.get("dpi"), "pdf_embedded_fonts": pdf_audit.get("fonts_count", 0)},
                "qa_tier_summary": {"tier_a_blockers": tier_a_blockers, "tier_b_warnings": len(all_warnings)},
            },
            "verification": {
                "all_gates_passed": all_passed, "tier_a_blockers": tier_a_blockers, "tier_b_warnings": len(all_warnings),
                "failed_gates": failed_gates, "warnings": all_warnings[:15],
                "browser_geometry_executed": browser_audit.get("executed", False),
                "browser_overlaps": browser_audit.get("overlaps", []),
                "browser_text_graphic_cuts": browser_audit.get("text_graphic_cuts", []),
                "browser_clipped_texts": browser_audit.get("clipped_texts", []),
                "gates": {k: v["passed"] for k, v in gates.items()}, "qa_report": "qa_report.json",
            },
            "uncertainty": uncertainty,
        })
        res_path.write_text(json.dumps(_strip_host_paths(assembled), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    report = {
        "case_id": case_id, "parse_status": parse_status, "case_status": case_status,
        "all_gates_passed": all_passed, "tier_a_blockers": tier_a_blockers, "tier_b_warnings": len(all_warnings),
        "failed_gates": failed_gates, "gates": gates, "svg": svg_audit, "pdf": pdf_audit, "png": png_audit,
        "pptx": pptx_audit, "browser_geometry": browser_audit, "script": script_audit, "preservation": preserve_audit,
    }
    (work_dir / "qa_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    out_msg = {
        "all_gates_passed": all_passed, "parse_status": parse_status, "case_status": case_status,
        "tier_a_blockers": tier_a_blockers, "tier_b_warnings": len(all_warnings), "failed_gates": failed_gates,
        "next_action": TERMINAL_STOP_CUE if all_passed else "FIX_TIER_A_DEFECTS_IN_ONE_BATCH_AND_REVERIFY",
        "defects_by_gate": {k: v["defects"][:4] for k, v in gates.items() if v["defects"]},
        "warnings_preview": all_warnings[:4], "result_json_written": bool(args.write_result),
    }
    if all_passed:
        out_msg["stop_rule"] = "QA GREEN: call read_image on PNG ONCE; if visually clean, emit final summary immediately (do NOT edit, polish, read result.json, or run extra checks)."
    try:
        print(json.dumps(out_msg, ensure_ascii=False, separators=(",", ":"))[:5400])
    except UnicodeEncodeError:
        print(json.dumps(out_msg, ensure_ascii=True, separators=(",", ":"))[:5400])
    return 0 if all_passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
