"""Unified contract, environment, font, and scientific source ingestion CLI.

Zero-Chromium default probe and extractor for CSV/TSV, XLSX/XLS/ODS, JSON tables/workorders,
PDF (Symbol units, OCR, persistent PNGs), DOCX/PPTX (charts & notes), and SVG.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import os
import posixpath
import re
import shutil
import statistics
import subprocess
import tempfile
import zipfile
from io import StringIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

for _pipe in (sys.stdout, sys.stderr):
    if hasattr(_pipe, "reconfigure"):
        _pipe.reconfigure(encoding="utf-8", errors="replace")

_PKGS = ("matplotlib numpy pandas scipy seaborn statsmodels PIL lxml fitz pdfplumber "
    "pypdf openpyxl xlrd pptx docx playwright fontTools pytesseract yaml"
).split()
_BINS = ("pdftotext pdfinfo pdftoppm tesseract fc-list rsvg-convert inkscape "
    "soffice libreoffice chromium google-chrome"
).split()
_META = frozenset("expected_outputs notes description schema_version format title type $schema "
    "additionalproperties comments required_files optional_files deliverables outputs "
    "expected_files properties required result_schema result_json constraints "
    "required_outputs optional_outputs optional required_result_keys result_keys".split())
_NA_EXP = frozenset(
    "na n/a nan nr n.r. nd n.d. blq bql null missing unreported #n/a #value! #ref! "
    "#div/0! 未报告 未检出 缺失".split() + ["sd nr", "not reported", "not detected"]
)
_NA_BLK = frozenset(("none", "-", "--", "—", "–", ""))
_IDS = frozenset(
    "id sample sample_id subject subject_id patient row index idx rep replicate "
    "record_id note notes comment remark unit units flag status".split())
_GRPS = frozenset(
    "group arm cohort treatment condition genotype strain species tissue cell marker "
    "gene analyte dose conc time hour day week stage series pathway compound drug "
    "station period panel".split())
_SKIP = _META | frozenset("output_contract grading rubric scoring checks metadata".split())
_FKEYS = frozenset("file filename path required optional format description type mime".split())
_T95 = (0.0, 12.7062, 4.3027, 3.1824, 2.7764, 2.5706, 2.4469, 2.3646, 2.3060)
_SP = re.compile(r"\s+")
_EXT = re.compile(r"\.(?:svg|pdf|png|jpe?g|tiff?|pptx?|docx?|xlsx?|csv|tsv|json|txt)$", re.I)
_NUM = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_US = re.compile(r"^[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?$")
_EU = re.compile(r"^[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+),\d+$")
_CENS = re.compile(r"^(?:[<>≤≥]=?\s*\d|n\.?s\.?$|bdl$|lod$)", re.I)
_UNIT = re.compile(r"(\d+(?:\.\d+)?\s*)([mu])(M|g/mL|L|g|m)\b")
_CAP = re.compile(r"^(?:Table|Figure|Fig\.?|Supplementary|表|图)\s*\d+", re.I)
_FOOT = re.compile(r"^(?:Notes?|Abbrev|Data\s+are|Values\s+are|[*†‡§#]|注[：:])", re.I)
_PUA = str.maketrans("\uf06d\uf0b1\uf0b4\uf0a3\uf0b3\uf061\uf062\uf067\uf064\uf044", "μ±×≤≥αβγδΔ")
_ASC = str.maketrans("mabgdD\xa3\xb3\xb4\xb0", "μαβγδΔ≤≥×°")
_LIG = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi"})


def _write_json(path, payload, *, sort_keys=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_bytes(
        (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=sort_keys) + "\n").encode())
    os.replace(temp, path)


def _decode_bytes(blob):
    head = blob[:1024]
    tried = ["utf-16"] if blob.startswith((b"\xff\xfe", b"\xfe\xff")) else []
    if not tried and len(head) >= 4:
        odds, evens = head[1::2].count(0), head[0::2].count(0)
        tried = ["utf-16-le"] if odds > evens * 4 else (["utf-16-be"] if evens > odds * 4 else [])
    for codec in (*tried, "utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return blob.decode(codec), codec
        except UnicodeDecodeError:
            pass
    return blob.decode("utf-8", "replace"), "utf-8-replace"


def _read_json(path, default=None):
    try:
        target = Path(path)
        return json.loads(_decode_bytes(target.read_bytes())[0]) if target.is_file() else default
    except Exception:
        return default


def _has_cjk(value):
    if isinstance(value, str):
        return any("\u4e00" <= char <= "\u9fff" for char in value)
    if isinstance(value, dict):
        return any(_has_cjk(name) or _has_cjk(item) for name, item in value.items())
    return isinstance(value, list) and any(_has_cjk(item) for item in value)


def _walk_files(root):
    base, skip = root.resolve(), frozenset(("case.json", "task.md", "prompt.md"))
    return sorted(((full, "/".join(parts)) for full in base.rglob("*") if full.is_file()
         for parts in (full.relative_to(base).parts,)
         if parts[0].lower() != "environment"
         and not any(part[0] == "." or part == "__pycache__" for part in parts)
         and (len(parts) > 1 or parts[0].lower() not in skip)), key=lambda pair: pair[1],
    )


def _run_proc(command, timeout=20, env_map=None):
    return subprocess.run(command, env=env_map, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )


def _xml_tag(node):
    return node.tag.rsplit("}", 1)[-1] if isinstance(getattr(node, "tag", None), str) else ""


def _xml_child(parent, *tags):
    return next((item for item in parent if _xml_tag(item) in tags), None)


def _norm_schema(spec):
    if isinstance(spec, dict):
        return dict(spec) if any(
            field in spec for field in ("type", "enum", "const", "default", "items")
        ) else {"type": "object"}
    if isinstance(spec, str):
        parts = [part.strip() for part in spec.split("|") if part.strip()]
        if len(parts) >= 2:
            return {"type": "string", "enum": parts}
        lowered = spec.strip().lower()
        kinds = ("string", "integer", "number", "boolean", "array", "object", "null")
        return {"type": lowered if lowered in kinds else "string"}
    cmap = {list: "array", bool: "boolean", int: "integer", float: "number"}
    return {"type": "null" if spec is None else cmap.get(type(spec), "string")}


def resolve_contract_aliases(case_data: dict[str, Any]) -> dict[str, Any]:
    dt = case_data if isinstance(case_data, dict) else {}
    ro = dt.get("output_contract")
    ct = ro if isinstance(ro, dict) else {}
    rqk = ("required_files", "required_outputs", "expected_outputs",
           "expected_files", "deliverables", "outputs")
    opk = ("optional_files", "optional_outputs", "optional")
    req, opt = [], []

    def _add(nd, is_o=False):
        if isinstance(nd, str):
            nm = re.sub(r"^(?:\./|/?app/output/|/?output/)+", "",
                        nd.strip().replace("\\", "/")).lstrip("/")
            dst = opt if is_o else req
            if nm and nm not in dst:
                dst.append(nm)
        elif isinstance(nd, list):
            for e in nd:
                _add(e, is_o)
        elif isinstance(nd, dict) and "properties" not in nd:
            fl = is_o or nd.get("required") is False or nd.get("optional") is True
            pv = nd.get("path") or nd.get("file") or nd.get("filename")
            if isinstance(pv, str):
                _add(pv, fl)
            elif nd.get("type") != "object":
                for k, v in nd.items():
                    lo = str(k).lower()
                    if lo in opk or lo in rqk or lo not in _META:
                        _add(v, True if lo in opk else fl)

    if isinstance(ro, list):
        _add(ro)
    else:
        for blk in (ct, dt):
            for k in rqk:
                _add(blk.get(k))
            for k in opk:
                _add(blk.get(k), True)
        if not req:
            _add([x for x in (ct.get("required") or [])
                  if isinstance(x, str) and ("/" in x or _EXT.search(x))])
    opt = [x for x in opt if x not in req]
    if "result.json" not in req and "result.json" not in opt:
        req.append("result.json")
    exc = [str(n) for n in ct if str(n).lower() in _META]
    scs = [s for s in (ct.get("result_schema"), ct.get("result_json"), dt.get("result_schema"), ct)
           if isinstance(s, dict)]
    ps = next((s["properties"] for s in scs if isinstance(s.get("properties"), dict)), None)
    tps = {str(n).strip(): _norm_schema(v) for n, v in (ps or {}).items()}
    if not tps:
        src = ct["result_json"] if isinstance(ct.get("result_json"), dict) else ct
        for n, v in src.items():
            cl = str(n).strip()
            if cl.lower() in _META:
                exc.append(cl)
            elif cl:
                tps[cl] = _norm_schema(v)
    rks = (ct.get("required_result_keys") or ct.get("result_keys")
           or next((s["required"] for s in scs[:-1] if isinstance(s.get("required"), list)), None)
           or dt.get("required_result_keys")
           or [x for x in (ct.get("required") or [])
               if isinstance(x, str) and not _EXT.search(x) and "/" not in x])
    exp = list(dict.fromkeys([str(x).strip() for x in (rks if isinstance(rks, list) else [])
                              if str(x).strip()] + list(tps)))
    for f in exp:
        tps.setdefault(f, {"type": "string"})
    return {"case_id": str(dt.get("case_id") or "").strip(),
            "task_type": str(dt.get("task_type") or dt.get("mode") or "").strip(),
            "required_files": req, "optional_files": opt,
            "all_expected_files": list(dict.fromkeys(req + opt)), "expected_result_keys": exp,
            "expected_result_types": tps, "schema_meta_excluded": sorted(set(exc))}


def init_result_skeleton(case_contract: dict[str, Any], output_dir: Path) -> Path:
    dest = Path(output_dir) / "result.json"
    prior = _read_json(dest, {})
    if isinstance(prior, dict) and prior.get("case_status") == "complete":
        return dest
    info = case_contract.get("contract", case_contract) if isinstance(case_contract, dict) else {}
    tmap = info.get("expected_result_types")
    tmap = tmap if isinstance(tmap, dict) else {}
    blanks = {"object": {}, "array": [], "string": "", "integer": 0, "number": 0.0,
        "boolean": False,
    }
    defaults = {"case_id": str(info.get("case_id") or ""), "case_status": "in_progress"}
    body = {}
    for field in dict.fromkeys(
        ["case_id", "case_status", *(info.get("expected_result_keys") or [])]):
        spec = _norm_schema(tmap[field]) if field in tmap else {}
        choices = spec.get("enum")
        if "const" in spec or "default" in spec:
            body[field] = spec.get("const", spec.get("default"))
        elif isinstance(choices, list) and choices:
            pref = ("in_progress", "partial") if "status" in field else ()
            pick = next((item for item in pref if item in choices), choices[0])
            body[field] = defaults[field] if defaults.get(field) in choices else pick
        else:
            kind = spec.get("type")
            first = str((kind[0] if isinstance(kind, list) and kind else kind) or "string").lower()
            empty = None if first == "null" else blanks.get(first, "")
            ok_def = field in defaults and isinstance(defaults[field], type(empty))
            body[field] = defaults[field] if ok_def else empty
    _write_json(dest, body)
    return dest


def docker_chromium_args() -> list[str]:
    return ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
        "--font-render-hinting=none",
    ]


def probe_packages_and_clis() -> dict[str, Any]:
    packages = {name: bool(importlib.util.find_spec(name)) for name in _PKGS}
    binaries = {name: (shutil.which(name) is not None) for name in _BINS}
    chromium = shutil.which("chromium") or shutil.which("google-chrome")
    if not chromium:
        local = os.environ.get("LOCALAPPDATA", "")
        roots = (os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), "/root/.cache/ms-playwright",
            str(Path.home() / ".cache/ms-playwright"), f"{local}/ms-playwright" if local else "",
        )
        globs = ("chromium*/chrome-linux*/chrome", "chromium*/chrome-linux*/headless_shell",
                 "chromium*/chrome-win*/chrome.exe")
        chromium = next((str(match) for root in roots if root and Path(root).is_dir()
                         for pattern in globs for match in sorted(Path(root).glob(pattern),
                         reverse=True) if match.is_file()), None)
    return {"python_packages": packages, "clis": binaries, "chromium_path": chromium}


def extract_ttc_face_for_mpl(ttc_path: str, face_index: int, out_dir: Path,
) -> tuple[str | None, str | None]:
    temp_path = None
    try:
        source, slot, dest_dir = Path(ttc_path), int(face_index), Path(out_dir)
        if not source.is_file():
            return None, None
        from fontTools.ttLib import TTCollection

        with source.open("rb") as handle:
            coll = TTCollection(handle, lazy=False)
            try:
                if not (0 <= slot < len(coll.fonts)):
                    return None, None
                face = coll.fonts[slot]
                kind = "cff" if ("CFF " in face or "CFF2" in face) else "glyf"
                target = dest_dir / f"{source.stem}_face{slot}.{'otf' if kind == 'cff' else 'ttf'}"
                face.recalcTimestamp = False
                dest_dir.mkdir(parents=True, exist_ok=True)
                fdesc, temp_path = tempfile.mkstemp(dir=str(dest_dir), suffix=".tmp")
                os.close(fdesc)
                face.save(temp_path)
            finally:
                coll.close()
        os.replace(temp_path, target)
        return target.resolve().as_posix(), kind
    except Exception:
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)
        return None, None


def probe_fonts(work_dir: Path) -> dict[str, Any]:
    work, font_env, found, latin = Path(work_dir), {}, [], "DejaVu Sans"
    work.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("linux"):
        for folder in (".fonts", ".fc-cache"):
            (work / folder).mkdir(exist_ok=True)
        conf = work / ".fonts.conf"
        conf.write_text(
            '<?xml version="1.0"?><fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf'
            f"</include><cachedir>{(work / '.fc-cache').resolve().as_posix()}</cachedir>"
            f"<dir>{(work / '.fonts').resolve().as_posix()}</dir></fontconfig>\n", "utf-8",
        )
        font_env["FONTCONFIG_FILE"] = conf.resolve().as_posix()
    if shutil.which("fc-list"):
        env_map = {**os.environ, **font_env}
        fams = _run_proc(["fc-list", "-f", "%{family}\n"], 8, env_map).stdout
        latin = next((name for name in ("Arial", "Liberation Sans", "DejaVu Sans", "Helvetica")
                      if re.search(rf"(?mi)\b{name}\b", fams)), latin)
        seen = set()
        for line in _run_proc(["fc-list", ":lang=zh", "-f", "%{file}\t%{family}\t%{index}\n"],
                              8, env_map).stdout.splitlines():
            parts = line.split("\t")
            family = parts[1].split(",")[0].strip() if len(parts) > 1 else ""
            if family and family not in seen and Path(parts[0]).is_file():
                seen.add(family)
                slot = int(parts[2]) if len(parts) > 2 and parts[2].strip().isdigit() else None
                found.append((family, parts[0], slot))
                if len(found) >= 8:
                    break
    else:
        roots = ([Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"]
            if sys.platform == "win32"
            else [Path("/System/Library/Fonts"), Path("/Library/Fonts")])
        latin = "Arial" if any((root / "arial.ttf").is_file() for root in roots) else latin
        for family, fname in (("Noto Sans SC", "NotoSansSC-Regular.ttf"),
            ("Microsoft YaHei", "msyh.ttc"), ("SimHei", "simhei.ttf"),
            ("PingFang SC", "PingFang.ttc"),
        ):
            match = next((root / fname for root in roots if (root / fname).is_file()), None)
            if match:
                found.append((family, str(match), None))
    cands = []
    for family, fpath, slot in found:
        is_ttc, kind, best = Path(fpath).suffix.lower() in (".ttc", ".otc"), "unknown", slot or 0
        try:
            from fontTools.ttLib import TTCollection, TTFont

            if not is_ttc:
                with TTFont(fpath, lazy=True) as font:
                    kind, best = ("cff" if ("CFF " in font or "CFF2" in font) else "glyf"), 0
            else:
                coll = TTCollection(fpath, lazy=True)
                try:
                    slots = ([slot]
                        if (slot is not None and 0 <= slot < len(coll.fonts))
                        else range(len(coll.fonts)))
                    _, kind, best = max(((("CFF " not in face and "CFF2" not in face) * 2
                          + bool(re.search(r"\bsc\b|hans|yahei|hei", " ".join(
                              str(record.toUnicode()) for record in face["name"].names
                              if record.nameID in (1, 4)), re.I)) * 2,
                          "cff" if ("CFF " in face or "CFF2" in face) else "glyf", index)
                         for index in slots for face in (coll.fonts[index],)))
                finally:
                    coll.close()
        except Exception:
            pass
        cands.append({"family": family, "path": fpath, "outline": kind,
                      "face_index": best, "is_ttc": is_ttc})
    ranking = {name: rank for rank, name in enumerate((
        "wenquanyi micro hei", "wenquanyi zen hei", "noto sans cjk sc", "noto sans sc",
        "source han sans sc", "microsoft yahei", "simhei", "pingfang sc", ))}
    cands.sort(key=lambda item: (item["outline"] != "glyf", ranking.get(item["family"].lower(), 99),
                                 item["face_index"] != 0))
    extracted, via_chrome = None, False
    if cands:
        first = cands[0]
        if first["outline"] == "cff" or (
            sys.platform.startswith("linux") and first["is_ttc"] and first["face_index"] > 0):
            if first["is_ttc"]:
                extracted, _ = extract_ttc_face_for_mpl(
                    first["path"], first["face_index"], work / ".mpl_fonts",
                )
            via_chrome = first["outline"] == "cff" or extracted is None
    fc_file = font_env.get("FONTCONFIG_FILE")
    return {"latin_recommended": latin, "cjk_recommended": cands[0]["family"] if cands else None,
        "cjk_recommended_outline": cands[0]["outline"] if cands else None,
        "pdf_cjk_via_chromium": via_chrome, "extracted_cjk_font": extracted,
        "fontconfig_file": fc_file, "font_env": font_env, "cjk_candidates": cands[:4],
    }


def probe_environment(
    input_dir: Path, work_dir: Path, output_dir: Path, *, check_chromium: bool = False,
) -> dict[str, Any]:
    root, work = Path(input_dir).resolve(), Path(work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    Path(output_dir).resolve().mkdir(parents=True, exist_ok=True)
    case_data = _read_json(root / "case.json", {})
    case_data = case_data if isinstance(case_data, dict) else {}
    prompt = "\n".join((root / name).read_text("utf-8-sig", "replace")
                       for name in ("task.md", "prompt.md") if (root / name).is_file())
    res_info, yaml_path = {"present": False, "parsed": {}}, root / "environment" / "resources.yaml"
    if yaml_path.is_file():
        try:
            import yaml

            res_info = {"present": True,
                        "parsed": yaml.safe_load(yaml_path.read_text("utf-8-sig", "replace")) or {}}
        except Exception:
            res_info = {"present": True, "parsed": {}}
    contract = resolve_contract_aliases(case_data)
    contract["case_id"] = contract["case_id"] or root.name
    _write_json(work / "output_contract.snapshot.json", contract, sort_keys=True)
    walked = _walk_files(root)
    wo_hit = next(((full, rel_path)
            for full, rel_path in walked
            if rel_path.lower() == "artifacts/figure-workorder.json"), next(((full, rel_path)
                for full, rel_path in walked
                if full.suffix.lower() == ".json" and "workorder" in full.name.lower()), None,
        ),
    )
    workorder = None
    if wo_hit:
        raw_wo = _read_json(wo_hit[0])
        workorder = {"_relative_path": wo_hit[1],
                     **(raw_wo if isinstance(raw_wo, dict) else {"data": raw_wo})}
    materials = [{"relative_path": rel_path, "ext": full.suffix.lower(),
            "size_bytes": full.stat().st_size,
            "sha256": hashlib.sha256(full.read_bytes()).hexdigest(),
        }
        for full, rel_path in walked]
    is_edit = "edit" in contract["task_type"].lower() or (
        any(item["ext"] == ".svg" for item in materials)
        and bool(re.search(r"\b(?:preserve|update|revise|modif)|编辑|保留|修改", prompt, re.I)))
    tools, fonts = probe_packages_and_clis(), probe_fonts(work)
    chrome_ok = bool(tools["python_packages"].get("playwright") and tools["chromium_path"])
    if check_chromium and tools["python_packages"].get("playwright"):
        chrome_ok = False
        try:
            from playwright.sync_api import sync_playwright

            flags = docker_chromium_args() if sys.platform.startswith("linux") else []
            with sync_playwright() as engine:
                browser = engine.chromium.launch(headless=True, args=flags)
                try:
                    chrome_ok = (
                        browser.new_page().pdf(width="20mm", height="10mm").startswith(b"%PDF"))
                finally:
                    browser.close()
        except Exception:
            chrome_ok = False
    needs_cjk = ("zh" in str(case_data.get("language") or "").lower() or _has_cjk(prompt)
        or _has_cjk(workorder) or _has_cjk([item["relative_path"] for item in materials]))
    profile = {"case_id": contract["case_id"],
        "recommended_path": "PATH_B_SVG_EDIT" if is_edit else "PATH_A_GENERATE",
        "needs_cjk": needs_cjk, "contract": contract, "materials": materials,
        "workorder": workorder, "resources_yaml": res_info, **tools,
        "chromium_ok": chrome_ok, "chromium_probed": bool(check_chromium),
        "fontconfig_file": fonts.get("fontconfig_file"), "fonts": fonts,
    }
    _write_json(work / "env_profile.json", profile, sort_keys=True)
    return profile


def _rval(value):
    return 0.0 if (not value or not math.isfinite(value)) else (
        round(value, 6) if abs(value) >= 1e-3 else float(f"{value:.6g}"))


def _parse_cell(cell, eu_dec=False):
    if cell is None or isinstance(cell, bool):
        return ("" if cell is None else str(cell)), None, ("blank" if cell is None else None)
    if isinstance(cell, (int, float)):
        number = float(cell)
        return (str(cell), None, "explicit") if not math.isfinite(number) else (
            (str(cell) if isinstance(cell, int) else f"{number:g}"), number, None,
        )
    text = str(cell).strip()
    low = _SP.sub(" ", text).lower()
    if low in _NA_EXP or low in _NA_BLK:
        return text, None, ("explicit" if low in _NA_EXP else "blank")
    if _CENS.match(text):
        return text, None, None
    if _NUM.match(text):
        number = float(text)
        return (text, number, None) if math.isfinite(number) else (text, None, "explicit")
    if eu_dec and _EU.match(text):
        return text, float(text.replace(".", "").replace(",", ".")), None
    if not eu_dec and _US.match(text):
        return text, float(text.replace(",", "")), None
    return text, None, None


def _dedup(raw_heads):
    counts, used, output = {}, set(), []
    for index, label in enumerate(raw_heads, 1):
        base = _SP.sub(" ", str("" if label is None else label)).strip() or f"col_{index}"
        count = counts.get(base, 0) + 1
        name = base if count == 1 else f"{base}_{count}"
        while name in used:
            count += 1
            name = f"{base}_{count}"
        counts[base] = count
        used.add(name)
        output.append(name)
    return output


def _col_stats(values, na_count):
    size, ordered = len(values), sorted(values)
    stdev = statistics.stdev(ordered) if size >= 2 else None
    quants = (
        statistics.quantiles(ordered, n=4, method="inclusive") if size >= 2 else (ordered[0],) * 3
    )
    gmean = ci_lo = ci_hi = None
    if ordered[0] > 0.0:
        logs = [math.log(item) for item in ordered]
        lmean = statistics.fmean(logs)
        gmean = _rval(math.exp(lmean))
        if size >= 2:
            deg = size - 1
            tval = (
                _T95[deg] if deg < len(_T95) else (1.959964 + 2.37227 / deg + 2.8225 / (deg * deg))
            )
            half = tval * (statistics.stdev(logs) / math.sqrt(size))
            ci_lo, ci_hi = _rval(math.exp(lmean - half)), _rval(math.exp(lmean + half))
    return {"n": size, "na_count": na_count, "mean": _rval(statistics.fmean(ordered)),
        "sd": _rval(stdev) if stdev is not None else None,
        "sem": _rval(stdev / math.sqrt(size)) if stdev is not None else None,
        "median": _rval(quants[1]), "q1": _rval(quants[0]), "q3": _rval(quants[2]),
        "min": _rval(ordered[0]), "max": _rval(ordered[-1]),
        "geomean": gmean, "ci95_log_low": ci_lo, "ci95_log_high": ci_hi,
    }


def _row_spans(numbers):
    ordered = sorted(set(numbers))
    if not ordered:
        return ""
    spans, start, stop = [], ordered[0], ordered[0]
    for item in ordered[1:]:
        if item != stop + 1:
            spans.append(str(start) if start == stop else f"{start}-{stop}")
            start = item
        stop = item
    return ",".join(spans + [str(start) if start == stop else f"{start}-{stop}"])


def _summarize_table(headers, raw_rows, row_nums, *, sheet=None, preview_cap=80):
    ncols, nrows = len(headers), len(raw_rows)
    eu_flags = [dots == 0 and eu_h > 0 and (us_h == 0 or eu_h > us_h * 2)
        for col_i in range(ncols)
        for toks in ([record[col_i].strip()
                for record in raw_rows[:400]
                if col_i < len(record) and isinstance(record[col_i], str) and record[col_i].strip()
            ],
        )
        for eu_h in (sum(bool(_EU.match(token) and not _US.match(token)) for token in toks),)
        for us_h in (sum(bool(_US.match(token)) for token in toks),)
        for dots in (sum(bool("." in token and _NUM.match(token)) for token in toks),)]
    tcols, num_cols = [[] for _ in range(ncols)], [[] for _ in range(ncols)]
    na_cnt, na_expl, na_blk, preview = [0] * ncols, [], [], []
    slugs = [re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") for name in headers]
    id_col = next((i for w in ("record_id", "sample_id", "subject_id", "id")
                   for i, sl in enumerate(slugs) if sl == w), None)
    for row_i, record in enumerate(raw_rows):
        ex_row, line_v = row_nums[row_i], ([] if row_i < preview_cap else None)
        rid = (_SP.sub(" ", str(record[id_col])).strip()
               if id_col is not None and id_col < len(record) and record[id_col] is not None
               else "")
        for col_i in range(ncols):
            text, number, mkind = _parse_cell(
                record[col_i] if col_i < len(record) else None, eu_flags[col_i])
            tcols[col_i].append("" if mkind else text)
            num_cols[col_i].append(number)
            if mkind:
                na_cnt[col_i] += 1
                dest = na_expl if mkind == "explicit" else na_blk
                if len(dest) < 160:
                    dest.append({"row": ex_row, "column": headers[col_i],
                                 "raw_value": text or "<blank>", "kind": mkind,
                                 **({"row_id": rid} if rid and col_i != id_col else {}),
                                 **({"sheet": sheet} if sheet is not None else {})})
            if line_v is not None:
                line_v.append(text)
        if line_v is not None:
            preview.append({"row": ex_row, "values": line_v})
    col_stats = {name: _col_stats(valid, na_cnt[index]) for index, name in enumerate(headers)
        for valid in ([value for value in num_cols[index] if value is not None],)
        if valid and len(valid) >= max(1, int(0.5 * (nrows - na_cnt[index])))}
    ranked = sorted(((name in col_stats)
            + (
                not any(part in _GRPS for part in slugs[index].split("_")) and name not in col_stats
            ), uniq, index,
        )
        for index, name in enumerate(headers)
        for uniq in (len({token for token in tcols[index] if token}),)
        if nrows >= 2
        and slugs[index] not in _IDS
        and 2 <= uniq <= 24
        and uniq < nrows
        and (name not in col_stats
            or (any(part in _GRPS for part in slugs[index].split("_")) and uniq <= 12)))
    gcols = [ranked[0][2]] if ranked else []
    for _, _, sec in ranked[1:]:
        if 2 <= len({(tcols[gcols[0]][pos], tcols[sec][pos]) for pos in range(nrows)
                     if tcols[gcols[0]][pos] and tcols[sec][pos]}) <= 24:
            gcols.append(sec)
            break
    summaries = []
    for val_i in ([index for index, name in enumerate(headers)
                   if name in col_stats and index not in gcols and slugs[index] not in _IDS][:4]
                  if gcols else []):
        buckets = {}
        for pos in range(nrows):
            parts = [tcols[col_i][pos] for col_i in gcols]
            if all(parts):
                slot = buckets.setdefault(" / ".join(parts), [[], [], 0])
                number = num_cols[val_i][pos]
                if number is None:
                    slot[2] += 1
                else:
                    slot[0].append(number)
                    slot[1].append(row_nums[pos])
        groups = [{**_col_stats(vals, miss), "group": label, "source_rows": rids[:200],
                   "source_rows_range": _row_spans(rids)}
                  for label, (vals, rids, miss) in buckets.items() if vals]
        if groups:
            summaries.append({"group_by": [headers[index] for index in gcols],
                              "value_column": headers[val_i], "groups": groups})
    return {"headers": headers, "row_count": nrows, "na_cells": (na_expl + na_blk)[:200],
        "eu_decimal_columns": [headers[index] for index, flag in enumerate(eu_flags) if flag],
        "column_stats": col_stats, "group_summaries": summaries, "rows": preview,
    }


def _ingest_delimited(path):
    text, codec = _decode_bytes(path.read_bytes())
    suffix, sample = (path.suffix.lower(),
        [line for line in text[:8192].splitlines() if line.strip()][:25],
    )
    eu_hint = bool(re.search(r";\s*[+-]?\d+,\d+(?:\s*;|\s*$)", "\n".join(sample)))
    scored = []
    for cand in ("\t", ";", ","):
        try:
            widths = [len(next(csv.reader([line], delimiter=cand))) for line in sample]
        except csv.Error:
            continue
        modal = max(set(widths), key=widths.count) if widths else 0
        if modal >= 2:
            bonus = (0.25 if cand == "\t" and suffix == ".tsv" else 0.0) + (
                0.35 if cand == ";" and eu_hint else 0.0)
            scored.append(
                (widths.count(modal) / len(widths) * 10 + min(modal, 20) * 0.05 + bonus, cand))
    delim = max(scored)[1] if scored else ("\t" if suffix == ".tsv" else ",")
    filled = [(number, record)
        for number, record in enumerate(csv.reader(StringIO(text, newline=""), delimiter=delim), 1)
        if any(cell.strip() for cell in record)]
    head, hline = (filled[0][1], filled[0][0]) if filled else ([], 1)
    return {**_summarize_table(_dedup(head), [item[1] for item in filled[1:]],
                               [item[0] for item in filled[1:]]),
            "encoding": codec, "delimiter": delim, "header_row": hline}


def _ingest_spreadsheet(path):
    def _build(packed):
        shs, cmap = {}, {}
        for nm, gr, pre, fs in packed:
            if not gr:
                shs[nm] = _summarize_table([], [], [], sheet=nm)
                continue
            mw = max(pre[:15], default=1)
            hrs = [i for i, r in enumerate(gr[:15])
                   if any(c is not None and str(c).strip() != "" for c in r)
                   and not (pre[i] == 1 and mw >= 2)]
            hi = max(hrs, default=0, key=lambda i: sum(
                isinstance(c, str) and not _NUM.match(c.strip()) for c in gr[i]
            ) * 2 + pre[i] - i * 0.15)
            w = max((i + 1 for r in gr[hi:] for i, c in enumerate(r)
                     if c is not None and str(c).strip() != ""), default=len(gr[hi]))
            hds, rs, rns = _dedup(gr[hi][:w]), [], []
            for er, r in enumerate(gr[hi + 1:], hi + 2):
                tr = list(r[:w])
                if fs is not None:
                    for ci, c in enumerate(tr):
                        if c is None and isinstance(ex := fs.cell(er, ci + 1).value, str):
                            if ex.startswith("="):
                                tr[ci] = ex
                if any(c is not None and str(c).strip() != "" for c in tr):
                    rs.append(tr)
                    rns.append(er)
            shs[nm] = {**_summarize_table(hds, rs, rns, sheet=nm, preview_cap=200),
                       "header_row": hi + 1}
            for col in hds:
                cmap.setdefault(col, []).append(nm)
        return {"sheet_names": list(shs), "sheets": shs, "colliding_columns": {
            c: list(dict.fromkeys(ns)) for c, ns in cmap.items() if len(set(ns)) >= 2}}

    def _load_xlsx(xp):
        import openpyxl

        bk, fb, pk = openpyxl.load_workbook(xp, data_only=True), None, []
        try:
            for nm in bk.sheetnames:
                sh = bk[nm]
                mr, mc = sh.max_row or 0, sh.max_column or 0
                if not mr or not mc:
                    pk.append((nm, [], [], None))
                    continue
                pre = [sum(sh.cell(ri, ci).value is not None for ci in range(1, mc + 1))
                       for ri in range(1, min(mr, 15) + 1)]
                for mg in list(sh.merged_cells.ranges):
                    orig = sh.cell(mg.min_row, mg.min_col).value
                    sh.unmerge_cells(str(mg))
                    for ri in range(mg.min_row, mg.max_row + 1):
                        for ci in range(mg.min_col, mg.max_col + 1):
                            sh.cell(ri, ci).value = orig
                gr = [list(r) for r in sh.iter_rows(1, mr, 1, mc, values_only=True)]
                if fb is None and any(c is None for r in gr[1:] for c in r):
                    fb = openpyxl.load_workbook(xp, data_only=False)
                pk.append((nm, gr, pre, fb[nm] if fb is not None else None))
            return _build(pk)
        finally:
            bk.close()
            if fb is not None:
                fb.close()

    sfx = path.suffix.lower()
    if sfx in (".xlsx", ".xlsm"):
        return _load_xlsx(path)
    if sfx == ".xls" and importlib.util.find_spec("xlrd"):
        try:
            import xlrd

            bk = xlrd.open_workbook(str(path))
            return _build([(nm, gr, [sum(str(c).strip() != "" for c in r) for r in gr[:15]], None)
                for nm in bk.sheet_names() for sh in (bk.sheet_by_name(nm),)
                for gr in ([sh.row_values(i) for i in range(sh.nrows)],)])
        except Exception:
            pass
    if bn := (shutil.which("soffice") or shutil.which("libreoffice")):
        with tempfile.TemporaryDirectory(prefix="ingest_lo_") as td:
            rt = Path(td)
            pr, hm, od = rt / f"lo_{os.getpid()}", rt / "home", rt / "out"
            for fd in (pr, hm, od):
                fd.mkdir(parents=True, exist_ok=True)
            em = {**os.environ, "HOME": str(hm), "XDG_CONFIG_HOME": str(hm / "cfg"),
                  "XDG_CACHE_HOME": str(hm / "cache")}
            cmd = [bn, f"-env:UserInstallation={pr.resolve().as_uri()}", "--headless",
                   "--norestore", "--nolockcheck", "--nodefault", "--convert-to", "xlsx",
                   "--outdir", str(od), str(path)]
            for att in range(2):
                if _run_proc(cmd, 60, em).returncode == 81 and att == 0:
                    continue
                cv = od / f"{path.stem}.xlsx"
                if cv.is_file() and cv.stat().st_size > 0:
                    return {**_load_xlsx(cv), "converted_via": "soffice"}
                break
    raise RuntimeError(f"Cannot read {sfx}")


def _scalar(value):
    return value is None or isinstance(value, (str, int, float, bool))


def _is_num(value):
    return (not isinstance(value, bool)) and (
        (isinstance(value, (int, float)) and math.isfinite(value))
        or (isinstance(value, str) and _parse_cell(value, False)[1] is not None))


def _json_tables(node, kpath, skip, depth=0):
    if depth > 4 or not node:
        return []
    if isinstance(node, list):
        if all(isinstance(item, dict) for item in node):
            keys = list(dict.fromkeys(str(name) for item in node for name in item))
            if not keys or (skip and all(name.lower() in _FKEYS for name in keys)):
                return []
            return [(kpath, keys, [[item.get(column) if _scalar(item.get(column))
                                    else json.dumps(item.get(column), ensure_ascii=False)
                                    for column in keys] for item in node])]
        return []
    if not isinstance(node, dict):
        return []
    hdrs = next((node[key_name] for key_name in ("headers", "columns", "fields")
                 if isinstance(node.get(key_name), list) and node[key_name]), None)
    body = next((node[key_name] for key_name in ("rows", "data", "values", "records")
                 if isinstance(node.get(key_name), list) and node[key_name]), None)
    if hdrs and body and all(_scalar(value) for value in hdrs):
        heads = [str(value or "").strip() for value in hdrs]
        if all(isinstance(row_data, list) for row_data in body):
            return [(kpath, heads,
                    [(list(row_data) + [None] * len(heads))[: len(heads)] for row_data in body],
                )]
        if all(isinstance(row_data, dict) for row_data in body):
            cols = list(
                dict.fromkeys(heads + [str(key_name) for row_data in body for key_name in row_data])
            )
            return [(kpath, cols, [[row_data.get(column) if _scalar(row_data.get(column))
                                    else json.dumps(row_data.get(column), ensure_ascii=False)
                                    for column in cols] for row_data in body])]
    pairs = [(str(key_name), value)
        for key_name, value in node.items()
        if str(key_name).lower() not in skip]
    clists = [(key_name, value)
        for key_name, value in pairs
        if isinstance(value, list) and len(value) >= 2 and all(_scalar(cell) for cell in value)]
    if clists and len(clists) == len(pairs) and len({len(value) for _, value in clists}) == 1:
        if any(any(_is_num(cell) for cell in value) for _, value in clists):
            cols = [key_name for key_name, _ in clists]
            return [(kpath, cols, [[node[column][index] for column in cols]
                                   for index in range(len(clists[0][1]))])]
    found = [table for name, item in pairs if isinstance(item, (list, dict))
             for table in _json_tables(item, f"{kpath}.{name}" if kpath != "$" else name,
                                     skip, depth + 1)]
    if not found and len(clists) >= 2 and len({len(value) for _, value in clists}) == 1:
        if any(any(_is_num(cell) for cell in value) for _, value in clists):
            cols = [key_name for key_name, _ in clists]
            found.append((kpath, cols, [[node[column][index] for column in cols]
                                        for index in range(len(clists[0][1]))]))
    return found


def _ingest_json(parsed):
    tables = [
        {"key_path": kpath, **_summarize_table(_dedup(heads), rows, list(range(1, len(rows) + 1)))}
        for kpath, heads, rows in _json_tables(parsed, "$", frozenset())[:12] if rows]
    meta = {str(key_name): value
        for key_name, value in (parsed.items() if isinstance(parsed, dict) else ())
        if (_scalar(value) and value not in (None, ""))
        or (isinstance(value, list) and len(value) <= 8 and all(_scalar(cell) for cell in value))}
    primary = next(
        (table for table in tables if table["column_stats"]), tables[0] if tables else None)
    return {"top_type": type(parsed).__name__, "tables": tables,
        "top_keys": list(parsed)[:30] if isinstance(parsed, dict) else [],
        "length": len(parsed) if isinstance(parsed, (dict, list)) else 1,
        **({"metadata": meta} if meta else {}),
        **({"preview": json.dumps(parsed, ensure_ascii=False)[:1200]} if not tables else {}),
    }, primary


def _extract_md_tables(text, source_name):
    sep_re = re.compile(r"^:?-{2,}:?$")

    def _split(line):
        return [cell.replace("\\|", "|").strip()
                for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]

    lines, tables, index = text.splitlines(), [], 0
    while index + 2 < len(lines):
        head = _split(lines[index]) if "|" in lines[index] else []
        seps = (_split(lines[index + 1])
            if ("|" in lines[index + 1] and "-" in lines[index + 1])
            else [])
        if (len(head) >= 2
            and any(head)
            and len(seps) >= 2
            and all(sep_re.match(cell) for cell in seps)):
            cursor, rows, rnums = index + 2, [], []
            while cursor < len(lines) and "|" in lines[cursor] and lines[cursor].strip():
                cells = (_split(lines[cursor]) + [""] * len(head))[:len(head)]
                if any(cells) and not all(sep_re.match(cell) for cell in cells if cell):
                    rows.append(cells)
                    rnums.append(cursor + 1)
                cursor += 1
            if rows:
                tables.append({"source": source_name, "table_index": len(tables) + 1,
                        "line_start": index + 1, **_summarize_table(_dedup(head), rows, rnums),
                    })
                index = cursor
                continue
        index += 1
    return tables


def _extract_inline_tables(root):
    inline = [table for fname in ("task.md", "prompt.md") if (root / fname).is_file()
        for table in _extract_md_tables(_decode_bytes((root / fname).read_bytes())[0], fname)]
    obj = _read_json(root / "case.json")
    for index, (kpath, heads, rows) in enumerate(_json_tables(obj, "$", _SKIP)[:8], 1):
        summary = (
            _summarize_table(_dedup(heads), rows, list(range(1, len(rows) + 1))) if rows else None
        )
        if summary and (summary["column_stats"] or len(rows) >= 2):
            inline.append(
                {"source": "case.json", "table_index": index, "key_path": kpath, **summary})
    return inline


def _ingest_pdf(path, *, ocr_dpi=220, work_dir=None):
    def _fix(txt, mic):
        return _UNIT.sub(lambda m: (f"{m.group(1)}μ{m.group(3)}"
            if (f"{m.group(1).strip()}|{m.group(3)}" in mic
                or (m.group(2) == "u" and m.group(3) in ("M", "g/mL", "L")))
            else m.group(0)), txt.translate(_PUA).translate(_LIG))

    ptexts, pital, pmicro, fdoc, pcount, tables = [], [], [], None, 0, []
    try:
        if importlib.util.find_spec("fitz"):
            import fitz

            fdoc = fitz.open(str(path))
            pcount = len(fdoc)
            for pg in fdoc:
                raw_txt = str(pg.get_text("text") or "")
                itals, up, mic = [], set(), set()
                for blk in pg.get_text("dict").get("blocks", []):
                    for ln in (blk.get("lines", []) if blk.get("type") == 0 else ()):
                        pts = []
                        for sp in ln.get("spans", []):
                            tx = str(sp.get("text") or "").translate(_PUA).translate(_LIG)
                            fn = str(sp.get("font") or "").lower()
                            tx = tx.translate(_ASC) if "symbol" in fn else tx
                            cl = tx.strip()
                            if (cl and len(cl) >= 2 and any(c.isalpha() for c in cl)
                                    and (int(sp.get("flags") or 0) & 2 or "italic" in fn
                                         or "oblique" in fn)):
                                itals.append(cl)
                            else:
                                up.update(re.findall(r"\b[A-Z][A-Z0-9\-]{2,}\b", cl))
                            pts.append(tx)
                        if lt := "".join(pts).strip():
                            for m in re.finditer(r"(\d+(?:\.\d+)?)\s*[μµ](M|g/mL|L|g|m)\b", lt):
                                mic.add(f"{m.group(1)}|{m.group(2)}")
                ptexts.append(raw_txt)
                pital.append([t for t in dict.fromkeys(itals) if t not in up])
                pmicro.append(mic)
        if importlib.util.find_spec("pdfplumber"):
            import pdfplumber

            opts = {"vertical_strategy": "text", "horizontal_strategy": "text", "snap_tolerance": 3}
            with pdfplumber.open(str(path)) as plm:
                pcount = max(pcount, len(plm.pages))
                for pn, pg in enumerate(plm.pages, 1):
                    mic = pmicro[pn - 1] if pn <= len(pmicro) else set()
                    fd = pg.find_tables()
                    tm = not fd
                    for tb in (pg.find_tables(table_settings=opts) if tm else fd):
                        rs = [[_fix(_SP.sub(" ", str(c or "")).strip(), mic) for c in r]
                              for r in (tb.extract() or []) if any(str(c or "").strip() for c in r)]
                        if len(rs) < 2:
                            continue
                        _, top, _, bot = tb.bbox
                        ab = pg.crop((0, max(0.0, top - 48), pg.width, top)).extract_text() or ""
                        bl = pg.crop((0, bot, pg.width, min(float(pg.height), bot + 72))
                                     ).extract_text() or ""
                        cap = next((_fix(l.strip(), mic) for l in reversed(ab.splitlines())
                                    if _CAP.match(l.strip()) or "continued" in l.lower()), "")
                        if tm:
                            fl = [c for r in rs for c in r if c]
                            nm = sum(bool(re.match(r"^[+-]?\d|^[<>≤≥]\s*\d", c)) for c in fl)
                            if (len(rs[0]) < 2 or len(fl) <= 0.4 * sum(len(r) for r in rs)
                                    or (not cap and (nm < 0.25 * max(len(fl), 1) or len(rs) > 45))):
                                continue
                        ns = [_fix(l.strip(), mic) for l in bl.splitlines()
                              if _FOOT.match(l.strip())][:6]
                        hd, bd = _dedup(rs[0]), rs[1:]
                        if tables and pn == tables[-1]["end_page"] + 1:
                            pv = tables[-1]
                            hl = not cap and top < 180 and any(re.search(r"\d", c) for c in rs[0])
                            ic = hd == pv["headers"] or hl or re.search(
                                r"cont(?:inued|\.)|续", cap, re.I
                            )
                            if len(hd) == len(pv["headers"]) and ic:
                                pv["rows"].extend(bd if hd == pv["headers"] else rs)
                                pv["end_page"], pv["row_count"] = pn, len(pv["rows"])
                                pv["footnotes"].extend(n for n in ns if n not in pv["footnotes"])
                                continue
                        tables.append({"table_id": f"T{len(tables) + 1}", "start_page": pn,
                            "end_page": pn, "caption": cap, "headers": hd, "row_count": len(bd),
                            "rows": bd[:200], "footnotes": ns})
        caps = [{"page": n, "text": l.strip()[:180]} for n, tx in enumerate(ptexts, 1)
                for l in tx.splitlines() if _CAP.match(l.strip())][:40]
        lows = [n for n, tx in enumerate(ptexts, 1) if len(_SP.sub("", tx)) < 40]
        tpgs = {p for tb in tables for p in range(tb["start_page"], tb["end_page"] + 1)}
        hybs = [(pn, max(ims)[1]) for pn in range(1, pcount + 1)
                if fdoc is not None and pn not in lows and pn not in tpgs
                for ims in ([(int(i[2]) * int(i[3]), int(i[0]))
                             for i in fdoc[pn - 1].get_images(full=True)
                             if int(i[2]) >= 180 and int(i[3]) >= 60],) if ims]
        tess = shutil.which("tesseract") or next(
            (str(Path(b) / "Tesseract-OCR/tesseract.exe") for b in (
                os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")
            ) if b and (Path(b) / "Tesseract-OCR/tesseract.exe").is_file()), None,
        )
        ocr_pages, rpaths, rcount = [], [], 0
        pers = (Path(work_dir).resolve() / "pdf_pages") if work_dir is not None else None
        tgts = [(pn, 0) for pn in lows[:6]] + hybs[:4]
        if tgts and (work_dir is not None or tess):
            if pers:
                pers.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="ingest_ocr_") as td:
                for pn, xr in tgts:
                    png = (pers / f"{path.stem}_p{pn}.png") if pers else (Path(td) / f"p{pn}.png")
                    if fdoc is not None:
                        fdoc[pn - 1].get_pixmap(dpi=ocr_dpi).save(str(png))
                    if png.is_file():
                        rcount += 1
                        if pers:
                            rpaths.append(png.as_posix())
                    if tess:
                        ip = png
                        if xr and fdoc is not None:
                            eo = fdoc.extract_image(xr)
                            ip = Path(td) / f"p{pn}.{eo.get('ext') or 'png'}"
                            ip.write_bytes(eo["image"])
                        tx = _run_proc([tess, str(ip), "stdout", "--psm", "6"], 30).stdout.strip()
                        if tx:
                            ocr_pages.append({"page": pn,
                                "kind": "hybrid_image" if xr else "scanned", "text": tx[:3000]})
        deg = bool(lows and (not tess or rcount < min(len(lows), 6)))
        tpaths = []
        if pers is not None:
            pers.mkdir(parents=True, exist_ok=True)
            for n, tx in enumerate(ptexts, 1):
                if tx.strip():
                    (pers / f"page_{n}.txt").write_text(
                        tx.replace("\r\n", "\n").replace("\r", "\n"), encoding="utf-8", newline="\n"
                    )
                    tpaths.append(f"work/pdf_pages/page_{n}.txt")
        all_it = list(dict.fromkeys(t for pl in pital for t in pl))[:40]
        pg_it = {str(n): ts[:20] for n, ts in enumerate(pital, 1) if ts}
    finally:
        if fdoc is not None:
            fdoc.close()
    return {"page_count": pcount, "tables": tables,
        "page_texts": [{"page": n, "text": tx[:12000]} for n, tx in enumerate(ptexts, 1)],
        "pdf_index": {"page_count": pcount, "table_count": len(tables), "captions": caps,
            "low_text_pages": lows, "hybrid_image_pages": [p[0] for p in hybs],
            "italic_terms": all_it, "page_italics": pg_it},
        "ocr_pages": ocr_pages, "rendered_pages": rpaths, "rendered_page_count": rcount,
        "text_pages": tpaths, "ocr_degraded": deg}


def _ingest_svg(path):
    text, codec = _decode_bytes(path.read_bytes())
    if importlib.util.find_spec("lxml"):
        from lxml import etree

        root = etree.fromstring(text.encode(),
            parser=etree.XMLParser(resolve_entities=False, no_network=True, recover=True),
        )
    else:
        root = ElementTree.fromstring(text)
    samples = {
        tag_name: [] for tag_name in ("rect", "path", "circle", "ellipse", "polyline", "text")}
    counts, panels, groups, texts, classes, raster = {}, [], [], [], set(), False
    transforms, css_rules = [], []
    for elem in root.iter():
        if not isinstance(elem.tag, str):
            continue
        local = elem.tag.rsplit("}", 1)[-1].lower()
        counts[local] = counts.get(local, 0) + 1
        elem_id = (elem.attrib.get("id") or "").strip()
        classes.update((elem.attrib.get("class") or "").split())
        if local == "image" or any(
            "data:image/" in str(value).lower() for value in elem.attrib.values()):
            raster = True
        if local == "g" and len(transforms) < 12:
            tr = _SP.sub(" ", elem.attrib.get("transform") or "").strip()
            y0, ys = elem.attrib.get("data-y-baseline"), elem.attrib.get("data-y-scale")
            ok_tr = bool(tr) and not re.fullmatch(
                r"(?:translate\(0(?:\.0+)?(?:,0(?:\.0+)?)?\)|scale\(1(?:\.0+)?(?:,1(?:\.0+)?)?\))+",
                re.sub(r"\s+", "", tr))
            if ok_tr or y0 or ys:
                sc = f" [y0={y0},s={ys}]" if (y0 or ys) else ""
                transforms.append({"id": elem_id or f"g_{counts['g']}",
                                   "transform": f"{tr if ok_tr else 'id'}{sc}"[:90]})
        elif local == "style" and len(css_rules) < 16:
            cl = re.sub(r"/\*.*?\*/", "", "".join(elem.itertext()), flags=re.S)
            for grp, dcl in re.findall(r"([^{}]+)\{([^{}]*)\}", cl):
                if (sel := _SP.sub(" ", grp).strip()) and len(css_rules) < 16:
                    css_rules.append({"selector": sel[:60],
                                      "style": _SP.sub(" ", dcl).strip()[:80]})
        if elem_id:
            if local == "g" and len(groups) < 40:
                groups.append(elem_id)
            if re.search(r"panel|subplot|fig", elem_id, re.I) and len(panels) < 30:
                panels.append(elem_id)
            if local in samples and len(samples[local]) < 12:
                samples[local].append(elem_id)
        if local == "text" and len(texts) < 60:
            label = _SP.sub(" ", "".join(elem.itertext())).strip()
            if label:
                texts.append({"id": elem_id, "text": label[:100],
                              "x": elem.attrib.get("x", ""), "y": elem.attrib.get("y", "")})
    return {"encoding": codec, "viewBox": root.attrib.get("viewBox", ""),
        "width": root.attrib.get("width", ""), "height": root.attrib.get("height", ""),
        "panel_ids": panels, "group_ids": groups, "transforms": transforms, "css_rules": css_rules,
        "element_counts": counts,
        "sample_ids": {tag_name: vals for tag_name, vals in samples.items() if vals},
        "text_items": texts, "css_classes": sorted(classes)[:40], "has_embedded_raster": raster,
    }


def _ingest_office(path, suffix):
    is_doc = suffix == ".docx"

    def _ns(m):
        h = re.search(r"(\d+)", Path(m).stem)
        return int(h.group(1)) if h else 0

    def _tx(nd):
        ps, st = [], [nd]
        while st:
            el = st.pop()
            loc = _xml_tag(el)
            if not loc or (is_doc and loc in ("del", "delText")):
                continue
            ps.append((el.text or "") if loc == "t"
                      else (" " if loc in ("tab", "br", "cr") else ""))
            st.extend(reversed(list(el)))
        return _SP.sub(" ", "".join(ps)).strip()

    def _ca(par, num=False):
        if par is None:
            return []
        tgs = ("numCache", "numLit") if num else ("strCache", "strLit", "numCache", "numLit")
        bx = next((n for tg in tgs for n in par.iter() if _xml_tag(n) == tg), None)
        if bx is None:
            return []
        pts, isn = {}, num or _xml_tag(bx) in ("numCache", "numLit")
        for pn in (n for n in bx.iter() if _xml_tag(n) == "pt"):
            ri = pn.attrib.get("idx", "")
            sl = int(ri) if ri.isdigit() else len(pts)
            vn = _xml_child(pn, "v")
            rb = (vn.text or "").strip() if vn is not None else ""
            nb = _parse_cell(rb, False)[1] if isn else None
            pts[sl] = ((nb if nb is not None else (rb or None)) if isn else rb)
        return [pts.get(i) for i in range(max(pts, default=-1) + 1)]

    paras, tables, notes, charts = [], [], [], []
    with zipfile.ZipFile(path) as zf:
        nms = zf.namelist()
        mbs = ((["word/document.xml"] if "word/document.xml" in nms else []) if is_doc else
               sorted((n for n in nms if re.match(r"^ppt/slides/slide\d+\.xml$", n)), key=_ns))
        for mb in mbs:
            rt = ElementTree.fromstring(zf.read(mb))
            sc = _xml_child(rt, "body") or rt if is_doc else list(rt.iter())
            lns = [t for n in sc if _xml_tag(n) == "p" for t in (_tx(n),) if t]
            paras.extend(lns if is_doc else ([f"[{Path(mb).stem}] {' | '.join(lns)[:500]}"] if lns
                                             else []))
            for tn in (n for n in sc if _xml_tag(n) == "tbl"):
                rs = [[_tx(c) for c in r if _xml_tag(c) == "tc"]
                      for r in tn if _xml_tag(r) == "tr"]
                if rs:
                    tables.append(_summarize_table(_dedup(rs[0]), rs[1:],
                                                   list(range(2, len(rs) + 1))))
        if not is_doc:
            rmap = {}
            for rn in nms:
                if m := re.match(r"^ppt/slides/_rels/slide(\d+)\.xml\.rels$", rn):
                    for rp in ElementTree.fromstring(zf.read(rn)).iter():
                        tg = (rp.attrib.get("Target") or "").strip().replace("\\", "/")
                        if _xml_tag(rp) == "Relationship" and tg and "://" not in tg:
                            nm = tg.lstrip("/") if tg.startswith("/") else posixpath.normpath(
                                posixpath.join("ppt/slides", tg))
                            rmap.setdefault(nm, int(m.group(1)))
            cfs = sorted((n for n in nms if re.match(r"^ppt/charts/chart\d+\.xml$", n)),
                         key=_ns)[:30]
            for cn in cfs:
                try:
                    cr = ElementTree.fromstring(zf.read(cn))
                    tn = next((n for n in cr.iter() if _xml_tag(n) == "title"), None)
                    ti = " ".join(
                        (n.text or "").strip() for n in (tn.iter() if tn is not None else ())
                        if _xml_tag(n) in ("t", "v") and (n.text or "").strip()
                    )
                    pl = next((n for n in cr.iter() if _xml_tag(n) == "plotArea"), cr)
                    ct = next((_xml_tag(c) for c in pl if _xml_tag(c).endswith("Chart")), "chart")
                    ser = []
                    for i, sn in enumerate((n for n in pl.iter() if _xml_tag(n) == "ser"), 1):
                        txn = _xml_child(sn, "tx")
                        tv = _ca(txn, False)
                        vn = next((n for n in txn.iter() if _xml_tag(n) == "v"), None) if (
                            txn is not None
                        ) else None
                        snm = str(tv[0]) if (tv and tv[0]) else (
                            (vn.text or "").strip() if vn is not None else f"series_{i}"
                        )
                        ctn, vln = _xml_child(sn, "cat", "xVal"), _xml_child(sn, "val", "yVal")
                        cts = _ca(ctn, ctn is not None and _xml_tag(ctn) == "xVal")
                        vls = _ca(vln, True)
                        it = {"name": snm, "categories": cts, "values": vls,
                              "point_count": len(vls)}
                        if (en := _xml_child(sn, "errBars")) is not None:
                            if eb := {sd: ev for sd in ("plus", "minus")
                                      for ev in (_ca(_xml_child(en, sd), True),) if ev}:
                                it["error_bars"] = eb
                        ser.append(it)
                    charts.append({"chart_file": cn, "slide": rmap.get(cn), "chart_type": ct,
                                   "title": ti, "series": ser})
                    bs = ser[0]["categories"] if ser else []
                    al = bs and all((it["categories"] or bs) == bs and len(it["values"]) == len(bs)
                                    for it in ser)
                    hd = _dedup(["category", *[it["name"] for it in ser]]) if al else [
                        "series", "category", "value"]
                    rs = ([[bs[i], *[it["values"][i] for it in ser]] for i in range(len(bs))] if al
                          else [[it["name"], it["categories"][i] if i < len(it["categories"])
                                 else i + 1, v] for it in ser for i, v in enumerate(it["values"])])
                    if rs:
                        tables.append({"chart_file": cn, "slide": rmap.get(cn), "chart_title": ti,
                            **_summarize_table(hd, rs, list(range(1, len(rs) + 1)))})
                except Exception:
                    pass
            nfs = sorted((n for n in nms if re.match(r"^ppt/notesSlides/notesSlide\d+\.xml$", n)),
                         key=_ns)
            for nn in nfs:
                try:
                    nr = ElementTree.fromstring(zf.read(nn))
                    nl = [pt for sh in nr.iter() if _xml_tag(sh) == "sp"
                          and not any(_xml_tag(x) == "ph" and x.attrib.get("type") == "sldNum"
                                      for x in sh.iter())
                          for pn in sh.iter() if _xml_tag(pn) == "p"
                          for pt in ("".join((t.text or "") for t in pn.iter()
                                             if _xml_tag(t) == "t").strip(),) if pt]
                    if nl:
                        sl = rmap.get(nn, _ns(nn) if _ns(nn) <= len(mbs) else None)
                        notes.append({"slide": sl, "notes_file": nn, "text": "\n".join(nl)[:2000]})
                except Exception:
                    pass
    return {"paragraphs": paras[:100], "tables": tables,
            **({} if is_doc else {"notes": notes, "charts": charts})}


def extract_all(input_dir: Path, work_dir: Path | None = None, *, ocr_dpi: int = 220,
) -> dict[str, Any]:
    root, sources, errors = Path(input_dir).resolve(), [], 0
    for full, rel_path in _walk_files(root):
        suffix, blob = full.suffix.lower(), full.read_bytes()
        entry = {"relative_path": rel_path, "ext": suffix, "size_bytes": len(blob),
                 "sha256": hashlib.sha256(blob).hexdigest(), "kind": "binary", "parse_error": None}
        try:
            if suffix in (".csv", ".tsv"):
                entry.update(kind="table", table=_ingest_delimited(full))
            elif suffix in (".xlsx", ".xlsm", ".xls", ".ods"):
                entry.update(kind="spreadsheet", spreadsheet=_ingest_spreadsheet(full))
            elif suffix == ".pdf":
                entry.update(kind="pdf", pdf=_ingest_pdf(full, ocr_dpi=ocr_dpi, work_dir=work_dir))
            elif suffix == ".svg":
                entry.update(kind="svg", svg=_ingest_svg(full))
            elif suffix in (".docx", ".pptx"):
                entry.update(kind=suffix[1:], office=_ingest_office(full, suffix))
            elif suffix == ".json":
                jinfo, primary = _ingest_json(json.loads(_decode_bytes(blob)[0]))
                entry.update(kind="json", json=jinfo, **({"table": primary} if primary else {}))
            elif suffix in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"):
                entry["kind"] = "raster"
                if importlib.util.find_spec("PIL"):
                    from PIL import Image

                    with Image.open(full) as image:
                        entry["image"] = {"width": image.width, "height": image.height,
                            "mode": image.mode,
                        }
            elif suffix in (".txt", ".md"):
                raw_txt = _decode_bytes(blob)[0]
                mtbls = _extract_md_tables(raw_txt, rel_path)
                entry.update(kind="text", text={"preview": raw_txt[:1600], "tables": mtbls},
                             **({"table": mtbls[0]} if mtbls else {}))
        except Exception as exc:
            errors += 1
            entry["parse_error"] = f"{type(exc).__name__}: {exc}"
        sources.append(entry)
    inline = _extract_inline_tables(root)
    has_primary = any(item["kind"] in ("table", "spreadsheet", "pdf", "svg", "docx", "pptx")
        or (item["kind"] in ("json", "text") and item.get("table")) for item in sources)
    if inline and not has_primary:
        for table in inline:
            sname = str(table.get("source") or "inline")
            blob = (root / sname).read_bytes() if (root / sname).is_file() else b""
            sources.append({"relative_path": sname, "ext": Path(sname).suffix.lower(),
                            "size_bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(),
                            "kind": "inline_table", "parse_error": None, "table": table})
    status = ("ok"
        if not errors
        else ("error" if sources and errors == len(sources) else "partial_parse_error"))
    ledger = {"input_dir": root.as_posix(), "file_count": len(sources), "error_count": errors,
              "parse_status": status, "sources": sources, "inline_tables": inline}
    if work_dir is not None:
        _write_json(Path(work_dir).resolve() / "source_ledger.json", ledger)
    return ledger


def _md_table(headers, rows, limit, max_rows):
    if not headers:
        return []
    cell_cap = max(limit, 160) if len(headers) == 1 else limit

    def _clip(value):
        cleaned = _SP.sub(" ", str(value or "")).strip().replace("|", "/")
        return cleaned if len(cleaned) <= cell_cap else cleaned[:max(4, cell_cap - 1)] + "…"

    lines = ["| " + " | ".join(_clip(head) for head in headers) + " |",
             "| " + " | ".join("---" for _ in headers) + " |"]
    for record in rows[:max_rows]:
        padded = (list(record) + [""] * len(headers))[:len(headers)]
        lines.append("| " + " | ".join(_clip(cell) for cell in padded) + " |")
    return lines + ([f"({len(rows) - max_rows} more rows)"] if len(rows) > max_rows else [])


def _fmt_table(label, summary, limit, max_grp, prefix=""):
    def _num(value):
        return (
            "-" if value is None else (f"{value:.4g}" if isinstance(value, float) else str(value))
        )

    heads, rcount = summary["headers"], summary["row_count"]
    eu_cols = summary.get("eu_decimal_columns") or []
    output = [
        f"### {label} ({rcount}r x {len(heads)}c)"
        + (f" eu={','.join(eu_cols)}" if eu_cols else ""), "COLS: " + ", ".join(heads),
    ]
    scols = set(summary["column_stats"])
    shown = [item
        for item in summary["na_cells"]
        if item.get("kind") == "explicit" or item["column"] in scols]
    if shown:
        output.append("NA: " + "; ".join(
            f"{prefix}R{it['row']}({it['row_id']}):{it['column']}={it['raw_value']}"
            if it.get("row_id") else f"{prefix}R{it['row']}:{it['column']}={it['raw_value']}"
            for it in shown[:16]))
    if rcount <= 25 and summary["rows"]:
        output.extend(_md_table(["row", *heads],
                [[row_data["row"], *row_data["values"]] for row_data in summary["rows"]], limit,
                25,
            ))
    elif summary["group_summaries"]:
        for blk in summary["group_summaries"][:3]:
            output.append(f"GROUP {blk['value_column']} BY {'+'.join(blk['group_by'])}:")
            mrows = []
            for item in blk["groups"][:max_grp]:
                gmean = ("-" if item["geomean"] is None else
                    f"{_num(item['geomean'])} [{_num(item['ci95_log_low'])},"
                    f"{_num(item['ci95_log_high'])}]")
                med = f"{_num(item['median'])} [{_num(item['q1'])},{_num(item['q3'])}]"
                mrows.append([item["group"], item["n"], f"{_num(item['mean'])}±{_num(item['sd'])}",
                              gmean, med, item["source_rows_range"]])
            gcols = ["group", "n", "mean±sd", "geomean [ci95]", "median [q1,q3]", "rows"]
            output.extend(_md_table(gcols, mrows, limit, max_grp))
    elif summary["column_stats"]:
        srows = [[column, stat["n"], stat["na_count"], f"{_num(stat['mean'])}±{_num(stat['sd'])}",
                  f"{_num(stat['min'])}..{_num(stat['max'])}"]
                 for column, stat in list(summary["column_stats"].items())[:12]]
        output.extend(_md_table(["column", "n", "na", "mean±sd", "range"], srows, limit, 12))
    return output


def format_compact_stdout(
    env_profile: dict[str, Any], ledger: dict[str, Any], max_bytes: int = 6144,
) -> str:
    ctr, fnt = env_profile.get("contract") or {}, env_profile.get("fonts") or {}
    head = [
        f"CASE: {env_profile.get('case_id', '')} | PATH: {env_profile.get('recommended_path')} "
        f"| STATUS: {ledger['parse_status']} | CJK: {bool(env_profile.get('needs_cjk'))} "
        f"| CHROMIUM: {bool(env_profile.get('chromium_ok'))}",
        f"FONTS: latin={fnt.get('latin_recommended')} | cjk={fnt.get('cjk_recommended')} "
        f"({fnt.get('cjk_recommended_outline')}) "
        f"| pdf_cjk_via_chromium={bool(fnt.get('pdf_cjk_via_chromium'))}",
        "REQUIRED: " + (", ".join(ctr.get("required_files") or []) or "none"),
    ]
    for lb, kn in (("OPTIONAL", "optional_files"), ("RESULT_KEYS", "expected_result_keys")):
        if ctr.get(kn):
            head.append(f"{lb}: " + ", ".join(ctr[kn]))
    wo = env_profile.get("workorder")
    wo_rel = str(wo.get("_relative_path") or "") if isinstance(wo, dict) else ""
    if isinstance(wo, dict) and wo:
        wj = json.dumps({k: v for k, v in wo.items() if k != "_relative_path"}, ensure_ascii=False)
        head.append(f"WORKORDER ({wo_rel or 'workorder.json'}): {wj[:420]}")
    out_s, has_in = "", any(i["kind"] == "inline_table" for i in ledger["sources"])
    for lim, grp, tlm, rlm in ((48, 24, 700, 120), (30, 12, 320, 45), (18, 6, 120, 18)):
        ls = list(head)
        for it in ledger["sources"]:
            rp, kd = it["relative_path"], it["kind"]
            if it.get("parse_error"):
                ls.append(f"## {rp} [PARSE_ERROR: {it['parse_error']}]")
            elif kd in ("table", "inline_table"):
                ls.extend(_fmt_table(rp, it["table"], lim, grp))
            elif kd == "spreadsheet":
                bk = it["spreadsheet"]
                ls.append(f"## {rp} sheets={','.join(bk['sheet_names'])}")
                if bk["colliding_columns"]:
                    ls.append("COLLIDING_COLUMNS: " + "; ".join(
                        f"{c}->{','.join(ns)}" for c, ns in bk["colliding_columns"].items()
                    ))
                for sn, sm in bk["sheets"].items():
                    ls.extend(_fmt_table(f"{rp}!{sn}", sm, lim, grp, f"{sn}!"))
            elif kd == "pdf":
                inf = it["pdf"]
                ls.append(f"## {rp} ({inf['page_count']}p, {len(inf['tables'])} tables, "
                          f"ocr_degraded={inf['ocr_degraded']})")
                for tb in inf["tables"]:
                    sp, ep = tb["start_page"], tb["end_page"]
                    pgs = f"p{sp}" if sp == ep else f"p{sp}-{ep}"
                    ls.append(f"### {tb['table_id']} ({pgs}, {tb['row_count']}r) {tb['caption']}"
                              .rstrip())
                    ls.extend(_md_table(tb["headers"], tb["rows"], lim, rlm))
                    ls.extend(f"FN: {n[:tlm]}" for n in tb["footnotes"][:4])
                if inf["pdf_index"]["captions"]:
                    ls.append("CAPTIONS: " + "; ".join(
                        f"p{c['page']}:{c['text'][:68]}" for c in inf["pdf_index"]["captions"][:10]
                    ))
                if it_t := (inf["pdf_index"].get("italic_terms") or []):
                    ls.append("ITALICS: " + ", ".join(it_t[:16]))
                if inf.get("rendered_pages"):
                    ls.append("RENDERED_PAGES: " + ", ".join(inf["rendered_pages"][:6]))
                for oe in inf["ocr_pages"][:4]:
                    ls.append(f"OCR p{oe['page']} ({oe.get('kind', 'ocr')}):\n"
                              f"{oe['text'][:max(tlm, 900)]}")
                if inf.get("text_pages"):
                    ls.append("TEXT_PAGES: " + ", ".join(inf["text_pages"][:8]))
                for pe in inf["page_texts"][:6]:
                    pt = str(pe.get("text") or "").strip()
                    if pt and (not inf["tables"] or re.search(r"table\s*\d|±|\d+\.\d+", pt, re.I)):
                        ls.append(f"TEXT p{pe['page']}:\n{pt[:1400]}")
            elif kd == "svg":
                inf = it["svg"]
                ls.append(f"## {rp} viewBox={inf['viewBox']} size={inf['width']}x{inf['height']}"
                          + (" [EMBEDDED_RASTER]" if inf["has_embedded_raster"] else ""))
                if inf["panel_ids"]:
                    ls.append("PANELS: " + ", ".join(inf["panel_ids"][:12]))
                if inf.get("transforms"):
                    ls.append("TRANSFORMS: " + "; ".join(
                        f"{t['id']}={t['transform']}" for t in inf["transforms"][:6]))
                if inf.get("css_rules"):
                    ls.append("CSS: " + "; ".join(
                        f"{r['selector']}{{{r['style'][:56]}}}" for r in inf["css_rules"][:6]))
                if inf["sample_ids"]:
                    ls.append("IDS: " + "; ".join(
                        f"{t}:{','.join(vs[:6])}" for t, vs in inf["sample_ids"].items()
                    ))
                if inf["text_items"]:
                    ls.append("TEXTS: " + " | ".join(
                        f"{r['id'] or 't'}={r['text'][:28]}" for r in inf["text_items"][:12]
                    ))
            elif kd in ("docx", "pptx"):
                off = it["office"]
                chs, nts = off.get("charts") or [], off.get("notes") or []
                ls.append(f"## {rp} ({len(off['paragraphs'])}p, {len(off['tables'])}t"
                          + (f", {len(chs)}ch, {len(nts)}n)" if kd == "pptx" else ")"))
                ls.extend("  " + p[:tlm] for p in off["paragraphs"][:5])
                ls.extend(f"  [note s{n.get('slide')}] {n['text'][:tlm]}" for n in nts[:4])
                for i, sm in enumerate(off["tables"], 1):
                    ls.extend(_fmt_table(f"{rp}#{sm.get('chart_title') or f'T{i}'}", sm, lim, grp))
            elif kd == "json":
                inf = it["json"]
                if rp == wo_rel and not inf.get("tables"):
                    continue
                ls.append(f"## {rp} json({inf['top_type']},{inf['length']}) "
                          + ",".join(inf["top_keys"]))
                if inf.get("metadata"):
                    ls.append("META: " + json.dumps(inf["metadata"], ensure_ascii=False)[:tlm])
                for tb in inf.get("tables") or []:
                    ls.extend(_fmt_table(f"{rp}:{tb['key_path']}", tb, lim, grp))
                if not inf.get("tables") and inf.get("preview"):
                    ls.append("PREVIEW: " + inf["preview"][:tlm])
            elif kd == "raster" and it.get("image"):
                im = it["image"]
                ls.append(f"## {rp} raster {im['width']}x{im['height']} {im['mode']}")
            elif kd == "text":
                ls.append(f"## {rp}: {it['text']['preview'][:tlm]}")
                for i, tb in enumerate(it["text"].get("tables") or [], 1):
                    ls.extend(_fmt_table(f"{rp}#T{i}", tb, lim, grp))
        if not has_in:
            for tb in ledger.get("inline_tables") or []:
                sk = tb.get("key_path") or tb.get("table_index", 1)
                ls.extend(_fmt_table(f"{tb.get('source', 'inline')}:{sk}", tb, lim, grp))
        out_s = "\n".join(ls).strip() + "\n"
        if len(out_s.encode("utf-8")) <= max_bytes:
            return out_s
    kept, used = [], 0
    for ln in out_s.splitlines():
        bl = (ln + "\n").encode("utf-8")
        if used + len(bl) > max_bytes:
            break
        kept.append(ln)
        used += len(bl)
    if kept:
        return "\n".join(kept) + "\n"
    return out_s.encode()[:max_bytes].decode("utf-8", "ignore")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Unified probe and source ingestion CLI.")
    for flag in ("--input-dir", "--work-dir", "--output-dir"):
        parser.add_argument(flag, required=True)
    for flag in ("--init-skeleton", "--check-chromium", "--no-chromium", "--json"):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--max-stdout-bytes", type=int, default=6144)
    parser.add_argument("--ocr-dpi", type=int, default=220)
    args = parser.parse_args(argv)
    in_dir, work_dir, out_dir = Path(args.input_dir), Path(args.work_dir), Path(args.output_dir)
    profile = probe_environment(in_dir, work_dir, out_dir,
        check_chromium=bool(args.check_chromium and not args.no_chromium),
    )
    if args.init_skeleton:
        init_result_skeleton(profile["contract"], out_dir)
    ledger = extract_all(in_dir, work_dir, ocr_dpi=args.ocr_dpi)
    profile["needs_cjk"] = profile["needs_cjk"] or _has_cjk(ledger["sources"])
    work_root = work_dir.resolve()
    env_file, ledger_path = (work_root / "env_profile.json",
        (work_root / "source_ledger.json").as_posix(),
    )
    profile.update(parse_status=ledger["parse_status"], ledger_path=ledger_path)
    _write_json(env_file, profile, sort_keys=True)
    if args.json:
        sys.stdout.write(json.dumps({"case_id": profile["case_id"],
                    "recommended_path": profile["recommended_path"],
                    "parse_status": ledger["parse_status"], "needs_cjk": profile["needs_cjk"],
                    "file_count": ledger["file_count"], "error_count": ledger["error_count"],
                    "env_profile_path": env_file.as_posix(), "ledger_path": ledger_path,
                }, ensure_ascii=False, indent=2,
            )
            + "\n")
    else:
        sys.stdout.write(format_compact_stdout(profile, ledger, max_bytes=args.max_stdout_bytes))
        srcs = ledger.get("sources") or []
        has_pdf = any(s.get("kind") == "pdf" for s in srcs)
        rtbls = [n for n in ((profile.get("contract") or {}).get("required_files") or [])
                 if n.lower().endswith(".json") and "table" in Path(n).name.lower()]
        lpdf = any(s.get("kind") == "pdf" and int((s.get("pdf") or {}).get("page_count") or 0) >= 3
                   for s in srcs)
        if has_pdf and (rtbls or lpdf):
            pfx = out_dir.as_posix().rstrip("/") or "<OUT>"
            pfx = "<OUT>" if pfx == "." else pfx
            act = (f"Write {', '.join(f'{pfx}/{n.lstrip(chr(47))}' for n in rtbls)} ALONE first"
                   if rtbls else "Extract PDF tables first")
            sys.stdout.write(
                f"NEXT (1-FILE-PER-TURN <16k): {act}, copying source_quote verbatim from "
                "work/pdf_pages/page_*.txt preserving ± exactly; write chart_spec.json + "
                "result_meta.json in the NEXT turn.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
