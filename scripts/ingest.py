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
from io import BytesIO, StringIO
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
_BEZIER_CMD = re.compile(r"[CcQqSsTt]")
_ITALIC_STYLE = re.compile(r"font-style\s*:\s*(?:italic|oblique)", re.I)
_EXT = re.compile(r"\.(?:svg|pdf|png|jpe?g|tiff?|pptx?|docx?|xlsx?|csv|tsv|json|txt)$", re.I)
_NUM = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_US = re.compile(r"^[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?$")
_EU = re.compile(r"^[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+),\d+$")
_CENS = re.compile(r"^(?:[<>≤≥]=?\s*\d|n\.?s\.?$|bdl$|lod$)", re.I)
_UNIT = re.compile(r"(\d+(?:\.\d+)?\s*)([mu])(M|g/mL|L|g|m)\b")
_CAP = re.compile(r"^(?:Table|Figure|Fig\.?|Supplementary|表|图)\s*\d+", re.I)
_FOOT = re.compile(r"^(?:Notes?|Abbrev|Data\s+are|Values\s+are|[*†‡§#]|注[：:])", re.I)
_OFFICE_STAT = re.compile(
    r"log-?rank|median\s+os|overall\s+hr|i\^?2|i²|auc\b|p\s*[=<>≤≥]|ci\b|lod\b|"
    r"footnote|note[s:]|forbidden|required|must|never|italic|heterogeneit|table\s*\d",
    re.I,
)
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
    """Resolve `case.json` schema variants into normalized deliverables."""
    data = case_data if isinstance(case_data, dict) else {}
    raw_out = data.get("output_contract")
    contract = raw_out if isinstance(raw_out, dict) else {}
    req_k = ("required_files", "required_outputs", "expected_outputs",
             "expected_files", "deliverables", "outputs")
    opt_k = ("optional_files", "optional_outputs", "optional")
    required, optional = [], []

    def _add(node, is_opt=False):
        if isinstance(node, str):
            norm = re.sub(r"^(?:\./|/?app/output/|/?output/)+", "",
                          node.strip().replace("\\", "/")).lstrip("/")
            dest = optional if is_opt else required
            if norm and norm not in dest:
                dest.append(norm)
        elif isinstance(node, list):
            for entry in node:
                _add(entry, is_opt)
        elif isinstance(node, dict) and "properties" not in node:
            flag = is_opt or node.get("required") is False or node.get("optional") is True
            pval = node.get("path") or node.get("file") or node.get("filename")
            if isinstance(pval, str):
                _add(pval, flag)
            elif node.get("type") != "object":
                for field, value in node.items():
                    low = str(field).lower()
                    if low in opt_k or low in req_k or low not in _META:
                        _add(value, True if low in opt_k else flag)

    if isinstance(raw_out, list):
        _add(raw_out)
    else:
        for block in (contract, data):
            for field in req_k:
                _add(block.get(field))
            for field in opt_k:
                _add(block.get(field), True)
        if not required:
            _add([item for item in (contract.get("required") or [])
                  if isinstance(item, str) and ("/" in item or _EXT.search(item))])
    optional = [item for item in optional if item not in required]
    if "result.json" not in required and "result.json" not in optional:
        required.append("result.json")
    excluded = [str(name) for name in contract if str(name).lower() in _META]
    schemas = [src for src in (contract.get("result_schema"), contract.get("result_json"),
                               data.get("result_schema"), contract) if isinstance(src, dict)]
    props = next((src["properties"] for src in schemas
                  if isinstance(src.get("properties"), dict)), None)
    types = {str(name).strip(): _norm_schema(spec) for name, spec in (props or {}).items()}
    if not types:
        source = (contract.get("result_json")
                  if isinstance(contract.get("result_json"), dict) else contract)
        for name, value in source.items():
            clean = str(name).strip()
            (excluded if clean.lower() in _META else []).append(clean)
            if clean and clean.lower() not in _META:
                types[clean] = _norm_schema(value)
    rkeys = (contract.get("required_result_keys") or contract.get("result_keys")
             or next((src["required"] for src in schemas[:-1]
                      if isinstance(src.get("required"), list)), None)
             or data.get("required_result_keys")
             or [item for item in (contract.get("required") or [])
                 if isinstance(item, str) and not _EXT.search(item) and "/" not in item])
    expected = list(dict.fromkeys([str(item).strip() for item in (
        rkeys if isinstance(rkeys, list) else []) if str(item).strip()] + list(types)))
    for field in expected:
        types.setdefault(field, {"type": "string"})
    return {"case_id": str(data.get("case_id") or "").strip(),
        "task_type": str(data.get("task_type") or data.get("mode") or "").strip(),
        "required_files": required, "optional_files": optional,
        "all_expected_files": list(dict.fromkeys(required + optional)),
        "expected_result_keys": expected, "expected_result_types": types,
        "schema_meta_excluded": sorted(set(excluded)),
    }


def init_result_skeleton(case_contract: dict[str, Any], output_dir: Path) -> Path:
    """Write schema-typed starter `output_dir/result.json` (`in_progress`)."""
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
    """Return headless Chromium flags required inside Linux containers."""
    return ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
        "--font-render-hinting=none",
    ]


def probe_packages_and_clis() -> dict[str, Any]:
    """Probe Python modules via `find_spec` (zero heavy imports) and CLIs."""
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
    """Extract a `.ttc` subfont atomically for Matplotlib; return `(path, outline)`."""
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
    """Detect Latin/CJK fonts, inspect `.ttc` outlines, and configure Linux fontconfig."""
    work, font_env, found, latin = Path(work_dir), {}, [], "DejaVu Sans"
    work.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("linux"):
        for folder in (".fonts", ".mpl_fonts", ".fc-cache"):
            (work / folder).mkdir(exist_ok=True)
        conf = work / ".fonts.conf"
        conf.write_text(
            '<?xml version="1.0"?><fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf'
            f"</include><cachedir>{(work / '.fc-cache').resolve().as_posix()}</cachedir>"
            f"<dir>{(work / '.fonts').resolve().as_posix()}</dir>"
            f"<dir>{(work / '.mpl_fonts').resolve().as_posix()}</dir></fontconfig>\n",
            "utf-8",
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
    """Probe contract, workorder, `resources.yaml`, packages, CLIs, and fonts."""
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
    """Compute column statistics, NA cells with row IDs, and group summaries."""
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
    id_col = next(
        (col_idx for key_name in ("record_id", "sample_id", "subject_id", "id")
         for col_idx, slug in enumerate(slugs) if slug == key_name),
        None,
    )
    for row_i, record in enumerate(raw_rows):
        ex_row, line_v = row_nums[row_i], ([] if row_i < preview_cap else None)
        row_id = (
            _SP.sub(" ", str(record[id_col])).strip()
            if id_col is not None and id_col < len(record) and record[id_col] is not None
            else ""
        )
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
                                 **({"row_id": row_id} if row_id and col_i != id_col else {}),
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
    def _build_book(packed):
        sheets, col_map = {}, {}
        for name, grid, pre, fsheet in packed:
            if not grid:
                sheets[name] = _summarize_table([], [], [], sheet=name)
                continue
            max_w = max(pre[:15], default=1)
            hrows = [index for index, record in enumerate(grid[:15])
                     if any(cell is not None and str(cell).strip() != "" for cell in record)
                     and not (pre[index] == 1 and max_w >= 2)]
            hidx = max(hrows, default=0, key=lambda index: (sum(
                        isinstance(cell, str) and not _NUM.match(cell.strip())
                        for cell in grid[index])
                    * 2
                    + pre[index]
                    - index * 0.15),
            )
            width = max((index + 1 for record in grid[hidx:] for index, cell in enumerate(record)
                         if cell is not None and str(cell).strip() != ""), default=len(grid[hidx]))
            heads, rows, rnums = _dedup(grid[hidx][:width]), [], []
            for ex_row, record in enumerate(grid[hidx + 1:], hidx + 2):
                trimmed = list(record[:width])
                if fsheet is not None:
                    for col_i, cell in enumerate(trimmed):
                        if cell is None:
                            expr = fsheet.cell(ex_row, col_i + 1).value
                            if isinstance(expr, str) and expr.startswith("="):
                                trimmed[col_i] = expr
                if any(cell is not None and str(cell).strip() != "" for cell in trimmed):
                    rows.append(trimmed)
                    rnums.append(ex_row)
            sheets[name] = {**_summarize_table(heads, rows, rnums, sheet=name, preview_cap=200),
                            "header_row": hidx + 1}
            for column in heads:
                col_map.setdefault(column, []).append(name)
        return {"sheet_names": list(sheets), "sheets": sheets, "colliding_columns": {
                column: list(dict.fromkeys(names))
                for column, names in col_map.items()
                if len(set(names)) >= 2},
        }

    def _load_xlsx(xpath):
        import openpyxl

        book, fbook, packed = openpyxl.load_workbook(xpath, data_only=True), None, []
        try:
            for name in book.sheetnames:
                sheet = book[name]
                mrow, mcol = sheet.max_row or 0, sheet.max_column or 0
                if not mrow or not mcol:
                    packed.append((name, [], [], None))
                    continue
                pre = [sum(sheet.cell(ridx, cidx).value is not None for cidx in range(1, mcol + 1))
                       for ridx in range(1, min(mrow, 15) + 1)]
                for merged in list(sheet.merged_cells.ranges):
                    origin = sheet.cell(merged.min_row, merged.min_col).value
                    sheet.unmerge_cells(str(merged))
                    for ridx in range(merged.min_row, merged.max_row + 1):
                        for cidx in range(merged.min_col, merged.max_col + 1):
                            sheet.cell(ridx, cidx).value = origin
                grid = [
                    list(record) for record in sheet.iter_rows(1, mrow, 1, mcol, values_only=True)
                ]
                if fbook is None and any(cell is None for record in grid[1:] for cell in record):
                    fbook = openpyxl.load_workbook(xpath, data_only=False)
                packed.append((name, grid, pre, fbook[name] if fbook is not None else None))
            return _build_book(packed)
        finally:
            book.close()
            if fbook is not None:
                fbook.close()

    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        return _load_xlsx(path)
    if suffix == ".xls" and importlib.util.find_spec("xlrd"):
        try:
            import xlrd

            book = xlrd.open_workbook(str(path))
            return _build_book([(name, grid,
                        [sum(str(cell).strip() != "" for cell in record) for record in grid[:15]],
                        None,
                    )
                    for name in book.sheet_names()
                    for sheet in (book.sheet_by_name(name),)
                    for grid in ([sheet.row_values(index) for index in range(sheet.nrows)],)])
        except Exception:
            pass
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if binary:
        with tempfile.TemporaryDirectory(prefix="ingest_lo_") as tdir:
            root_t = Path(tdir)
            prof, home, out_dir = root_t / f"lo_{os.getpid()}", root_t / "home", root_t / "out"
            for folder in (prof, home, out_dir):
                folder.mkdir(parents=True, exist_ok=True)
            emap = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home / "cfg"),
                    "XDG_CACHE_HOME": str(home / "cache")}
            command = [binary, f"-env:UserInstallation={prof.resolve().as_uri()}", "--headless",
                   "--norestore", "--nolockcheck", "--nodefault", "--convert-to", "xlsx",
                   "--outdir", str(out_dir), str(path)]
            for attempt in range(2):
                if _run_proc(command, 60, emap).returncode == 81 and attempt == 0:
                    continue
                conv = out_dir / f"{path.stem}.xlsx"
                if conv.is_file() and conv.stat().st_size > 0:
                    return {**_load_xlsx(conv), "converted_via": "soffice"}
                break
    raise RuntimeError(f"Cannot read {suffix}")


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
    """Extract PDF page text (Symbol/PUA/ligature normalized, no italic markup), tables, OCR."""
    def _fix_units(text, micro):
        return _UNIT.sub(
            lambda match: (
                f"{match.group(1)}μ{match.group(3)}"
                if (f"{match.group(1).strip()}|{match.group(3)}" in micro
                    or (match.group(2) == "u" and match.group(3) in ("M", "g/mL", "L")))
                else match.group(0)
            ),
            text.translate(_PUA).translate(_LIG),
        )

    ptexts, pital, pmicro, fdoc, pcount, tables = [], [], [], None, 0, []
    try:
        if importlib.util.find_spec("fitz"):
            import fitz

            fdoc = fitz.open(str(path))
            pcount = len(fdoc)
            for page in fdoc:
                lines, itals, upright, micro = [], [], set(), set()
                for block in page.get_text("dict").get("blocks", []):
                    for lobj in (block.get("lines", []) if block.get("type") == 0 else ()):
                        parts = []
                        for span in lobj.get("spans", []):
                            text = str(span.get("text") or "").translate(_PUA).translate(_LIG)
                            fname = str(span.get("font") or "").lower()
                            text = text.translate(_ASC) if "symbol" in fname else text
                            clean = text.strip()
                            if (clean and len(clean) >= 2 and any(char.isalpha() for char in clean)
                                    and (int(span.get("flags") or 0) & 2 or "italic" in fname
                                         or "oblique" in fname)):
                                itals.append(clean)
                            else:
                                upright.update(re.findall(r"\b[A-Z][A-Z0-9\-]{2,}\b", clean))
                            parts.append(text)
                        ltext = "".join(parts).strip()
                        if ltext:
                            ltext = _UNIT.sub(
                                lambda match: (
                                    f"{match.group(1)}μ{match.group(3)}"
                                    if (match.group(2) == "u"
                                        and match.group(3) in ("M", "g/mL", "L"))
                                    else match.group(0)
                                ),
                                ltext,
                            )
                            lines.append(ltext)
                            for match in re.finditer(
                                r"(\d+(?:\.\d+)?)\s*[μµ](M|g/mL|L|g|m)\b", ltext):
                                micro.add(f"{match.group(1)}|{match.group(2)}")
                ptexts.append("\n".join(lines))
                pital.append([token for token in dict.fromkeys(itals) if token not in upright])
                pmicro.append(micro)
        if importlib.util.find_spec("pdfplumber"):
            import pdfplumber

            opts = {"vertical_strategy": "text", "horizontal_strategy": "text", "snap_tolerance": 3}
            with pdfplumber.open(str(path)) as plumber:
                pcount = max(pcount, len(plumber.pages))
                for pnum, page in enumerate(plumber.pages, 1):
                    micro = pmicro[pnum - 1] if pnum <= len(pmicro) else set()
                    found = page.find_tables()
                    tmode = not found
                    for tobj in (page.find_tables(table_settings=opts) if tmode else found):
                        rows = [[_fix_units(_SP.sub(" ", str(cell or "")).strip(), micro)
                                 for cell in row_data] for row_data in (tobj.extract() or [])
                                if any(str(cell or "").strip() for cell in row_data)]
                        if len(rows) < 2:
                            continue
                        _, top, _, bot = tobj.bbox
                        above = (
                            page.crop((0, max(0.0, top - 48), page.width, top)).extract_text() or ""
                        )
                        below = (page.crop((0, bot, page.width, min(float(page.height), bot + 72))
                            ).extract_text()
                            or "")
                        limit = next((_fix_units(line.strip(), micro)
                                for line in reversed(above.splitlines())
                                if _CAP.match(line.strip()) or "continued" in line.lower()), "",
                        )
                        if tmode:
                            filled = [cell for row_data in rows for cell in row_data if cell]
                            nums = sum(
                                bool(re.match(r"^[+-]?\d|^[<>≤≥]\s*\d", cell)) for cell in filled)
                            if (len(rows[0]) < 2
                                or len(filled) <= 0.4 * sum(len(row_data) for row_data in rows)
                                or (not limit
                                    and (nums < 0.25 * max(len(filled), 1) or len(rows) > 45))):
                                continue
                        notes = [_fix_units(line.strip(), micro)
                                 for line in below.splitlines() if _FOOT.match(line.strip())][:6]
                        heads, body = _dedup(rows[0]), rows[1:]
                        if tables and pnum == tables[-1]["end_page"] + 1:
                            prev = tables[-1]
                            hless = (not limit and top < 180
                                     and any(re.search(r"\d", cell) for cell in rows[0]))
                            is_cont = (heads == prev["headers"] or hless
                                       or re.search(r"cont(?:inued|\.)|续", limit, re.I))
                            if len(heads) == len(prev["headers"]) and is_cont:
                                prev["rows"].extend(body if heads == prev["headers"] else rows)
                                prev["end_page"], prev["row_count"] = pnum, len(prev["rows"])
                                prev["footnotes"].extend(
                                    note for note in notes if note not in prev["footnotes"])
                                continue
                        tables.append({"table_id": f"T{len(tables) + 1}", "start_page": pnum,
                            "end_page": pnum, "caption": limit, "headers": heads,
                                "row_count": len(body), "rows": body[:200], "footnotes": notes,
                            })
        caps = [{"page": number, "text": line.strip()[:180]} for number, txt in enumerate(ptexts, 1)
                for line in txt.splitlines() if _CAP.match(line.strip())][:40]
        lows = [number for number, txt in enumerate(ptexts, 1) if len(_SP.sub("", txt)) < 40]
        tpages = {
            pnum for table in tables for pnum in range(table["start_page"], table["end_page"] + 1)
        }
        hybrids = [(pnum, max(imgs)[1]) for pnum in range(1, pcount + 1)
            if fdoc is not None and pnum not in lows and pnum not in tpages
            for imgs in ([(int(info[2]) * int(info[3]), int(info[0]))
                          for info in fdoc[pnum - 1].get_images(full=True)
                          if int(info[2]) >= 180 and int(info[3]) >= 60],) if imgs]
        tess = shutil.which("tesseract") or next(
            (str(Path(base) / "Tesseract-OCR/tesseract.exe") for base in (
                os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")
            ) if base and (Path(base) / "Tesseract-OCR/tesseract.exe").is_file()), None,
        )
        ocr_pages, rpaths, rcount = [], [], 0
        persist = (Path(work_dir).resolve() / "pdf_pages") if work_dir is not None else None
        targets = [(pnum, 0) for pnum in lows[:6]] + hybrids[:4]
        if targets and (work_dir is not None or tess):
            if persist:
                persist.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="ingest_ocr_") as tdir:
                for pnum, xref in targets:
                    png = ((persist / f"{path.stem}_p{pnum}.png")
                        if persist
                        else (Path(tdir) / f"p{pnum}.png"))
                    if fdoc is not None:
                        fdoc[pnum - 1].get_pixmap(dpi=ocr_dpi).save(str(png))
                    if png.is_file():
                        rcount += 1
                        if persist:
                            rpaths.append(png.as_posix())
                    if tess:
                        img_p = png
                        if xref and fdoc is not None:
                            ext_obj = fdoc.extract_image(xref)
                            img_p = Path(tdir) / f"p{pnum}.{ext_obj.get('ext') or 'png'}"
                            img_p.write_bytes(ext_obj["image"])
                        text = _run_proc([tess, str(img_p), "stdout", "--psm", "6"], 30
                        ).stdout.strip()
                        if text:
                            ocr_pages.append({"page": pnum,
                                    "kind": "hybrid_image" if xref else "scanned",
                                    "text": text[:3000],
                                })
        degraded = bool(lows and (not tess or rcount < min(len(lows), 6)))
        tpaths = []
        if persist is not None:
            persist.mkdir(parents=True, exist_ok=True)
            for number, txt in enumerate(ptexts, 1):
                if txt.strip():
                    page_file = persist / f"page_{number}.txt"
                    page_file.write_text(
                        txt.replace("\r\n", "\n").replace("\r", "\n"),
                        encoding="utf-8", newline="\n",
                    )
                    tpaths.append(f"work/pdf_pages/page_{number}.txt")
        all_italics = list(dict.fromkeys(term for page_list in pital for term in page_list))[:40]
        page_italics = {str(num): terms[:20] for num, terms in enumerate(pital, 1) if terms}
    finally:
        if fdoc is not None:
            fdoc.close()
    return {"page_count": pcount, "tables": tables, "page_texts": [
            {"page": number, "text": txt[:12000]} for number, txt in enumerate(ptexts, 1)],
        "pdf_index": {"page_count": pcount, "table_count": len(tables), "captions": caps,
            "low_text_pages": lows, "hybrid_image_pages": [pair[0] for pair in hybrids],
            "italic_terms": all_italics, "page_italics": page_italics,
        }, "ocr_pages": ocr_pages, "rendered_pages": rpaths, "rendered_page_count": rcount,
        "text_pages": tpaths, "ocr_degraded": degraded,
    }


def _ingest_svg(path):
    """Inspect SVG dimensions, defs, comments, PIs, Bezier paths, transforms, CSS, and texts."""
    text, codec = _decode_bytes(path.read_bytes())
    comments, pis = [], []

    def _add_comment(raw_comment):
        cleaned = _SP.sub(" ", str(raw_comment or "")).strip()
        if cleaned and len(comments) < 40 and cleaned[:160] not in comments:
            comments.append(cleaned[:160])

    def _add_pi(target_name, body_text):
        target = str(target_name or "").strip()
        if not target or target.lower() == "xml" or len(pis) >= 20:
            return
        body = _SP.sub(" ", str(body_text or "")).strip()
        rendered = (f"<?{target} {body}?>" if body else f"<?{target}?>")[:160]
        if rendered not in pis:
            pis.append(rendered)

    if importlib.util.find_spec("lxml"):
        from lxml import etree

        parser = etree.XMLParser(
            resolve_entities=False, no_network=True, recover=True,
            remove_comments=False, remove_pis=False,
        )
        root = etree.parse(BytesIO(text.encode("utf-8")), parser=parser).getroot()
        preceding = []
        cursor = root.getprevious()
        while cursor is not None:
            preceding.append(cursor)
            cursor = cursor.getprevious()
        preceding.reverse()
        trailing = []
        cursor = root.getnext()
        while cursor is not None:
            trailing.append(cursor)
            cursor = cursor.getnext()
        for sibling in preceding:
            if isinstance(sibling, etree._Comment):
                _add_comment(sibling.text)
            elif isinstance(sibling, etree._ProcessingInstruction):
                _add_pi(sibling.target, sibling.text)
        for node in root.iter():
            if isinstance(node, etree._Comment):
                _add_comment(node.text)
            elif isinstance(node, etree._ProcessingInstruction):
                _add_pi(node.target, node.text)
        for sibling in trailing:
            if isinstance(sibling, etree._Comment):
                _add_comment(sibling.text)
            elif isinstance(sibling, etree._ProcessingInstruction):
                _add_pi(sibling.target, sibling.text)
    else:
        root = ElementTree.fromstring(text)
        for raw_cmt in re.findall(r"<!--(.*?)-->", text, flags=re.S):
            _add_comment(raw_cmt)
        for pi_target, pi_body in re.findall(r"<\?([^\s?]+)(?:\s+(.*?))?\?>", text, flags=re.S):
            _add_pi(pi_target, pi_body)

    samples = {
        tag_name: [] for tag_name in (
            "rect", "path", "line", "circle", "ellipse", "polyline", "text",
        )
    }
    counts, panels, groups, texts, classes, raster = {}, [], [], [], set(), False
    transforms, css_rules, defs_ids, bezier_ids = [], [], [], []
    for elem in root.iter():
        if not isinstance(elem.tag, str):
            continue
        local = elem.tag.rsplit("}", 1)[-1].lower()
        counts[local] = counts.get(local, 0) + 1
        elem_id = (elem.attrib.get("id") or "").strip()
        classes.update((elem.attrib.get("class") or "").split())
        if local == "image" or any(
            "data:image/" in str(value).lower() for value in elem.attrib.values()
        ):
            raster = True
        if local == "defs":
            for child in elem.iter():
                if child is elem or not isinstance(child.tag, str):
                    continue
                def_id = (child.attrib.get("id") or "").strip()
                if def_id and def_id not in defs_ids and len(defs_ids) < 60:
                    defs_ids.append(def_id)
        if local == "path":
            path_data = elem.attrib.get("d") or ""
            if _BEZIER_CMD.search(path_data) and len(bezier_ids) < 60:
                bezier_ids.append(elem_id or f"path_{counts['path']}")
        if local == "g" and len(transforms) < 24:
            trans_text = _SP.sub(" ", elem.attrib.get("transform") or "").strip()
            y_base = elem.attrib.get("data-y-baseline")
            y_scale = elem.attrib.get("data-y-scale")
            is_non_id = bool(trans_text) and not re.fullmatch(
                r"(?:translate\(0(?:\.0+)?(?:,0(?:\.0+)?)?\)|scale\(1(?:\.0+)?(?:,1(?:\.0+)?)?\))+",
                re.sub(r"\s+", "", trans_text),
            )
            if is_non_id or y_base or y_scale:
                scale_tag = f" [y0={y_base},s={y_scale}]" if (y_base or y_scale) else ""
                transforms.append({
                    "id": elem_id or f"g_{counts['g']}",
                    "transform": f"{trans_text if is_non_id else 'id'}{scale_tag}"[:90],
                })
        elif local == "style" and len(css_rules) < 32:
            css_body = re.sub(r"/\*.*?\*/", "", "".join(elem.itertext()), flags=re.S)
            for selector_group, decl_text in re.findall(r"([^{}]+)\{([^{}]*)\}", css_body):
                selector = _SP.sub(" ", selector_group).strip()
                if selector and len(css_rules) < 32:
                    css_rules.append({
                        "selector": selector[:60],
                        "style": _SP.sub(" ", decl_text).strip()[:80],
                    })
        if elem_id:
            if local == "g" and len(groups) < 80:
                groups.append(elem_id)
            if re.search(r"panel|subplot|fig", elem_id, re.I) and len(panels) < 30:
                panels.append(elem_id)
            if local in samples and len(samples[local]) < 20:
                samples[local].append(elem_id)
        if local == "text" and len(texts) < 500:
            label = _SP.sub(" ", "".join(elem.itertext())).strip()
            if label:
                has_italic_tspan = False
                for sub_node in elem.iter():
                    if sub_node is elem or not isinstance(sub_node.tag, str):
                        continue
                    if sub_node.tag.rsplit("}", 1)[-1].lower() == "tspan":
                        fstyle = (sub_node.attrib.get("font-style") or "").strip().lower()
                        sattr = sub_node.attrib.get("style") or ""
                        if fstyle in ("italic", "oblique") or _ITALIC_STYLE.search(sattr):
                            has_italic_tspan = True
                            break
                texts.append({
                    "id": elem_id, "text": label[:120],
                    "x": elem.attrib.get("x", ""), "y": elem.attrib.get("y", ""),
                    "transform": _SP.sub(" ", elem.attrib.get("transform") or "").strip()[:90],
                    "class": _SP.sub(" ", elem.attrib.get("class") or "").strip()[:60],
                    "italic_tspan": has_italic_tspan,
                })
    return {
        "encoding": codec, "viewBox": root.attrib.get("viewBox", ""),
        "width": root.attrib.get("width", ""), "height": root.attrib.get("height", ""),
        "panel_ids": panels, "group_ids": groups, "transforms": transforms,
        "css_rules": css_rules, "comments": comments, "pis": pis,
        "defs_ids": defs_ids, "bezier_path_ids": bezier_ids,
        "element_counts": counts,
        "sample_ids": {tag_name: vals for tag_name, vals in samples.items() if vals},
        "text_items": texts, "css_classes": sorted(classes)[:40], "has_embedded_raster": raster,
    }


def _ingest_office(path, suffix):
    is_doc = suffix == ".docx"

    def _nstem(member):
        hit = re.search(r"(\d+)", Path(member).stem)
        return int(hit.group(1)) if hit else 0

    def _text(node):
        parts, stack = [], [node]
        while stack:
            elem = stack.pop()
            local = _xml_tag(elem)
            if not local or (is_doc and local in ("del", "delText")):
                continue
            parts.append(
                (elem.text or "") if local == "t" else (" " if local in ("tab", "br", "cr") else "")
            )
            stack.extend(reversed(list(elem)))
        return _SP.sub(" ", "".join(parts)).strip()

    def _cache(parent, numeric=False):
        if parent is None:
            return []
        tags = ("numCache", "numLit") if numeric else ("strCache", "strLit", "numCache", "numLit")
        box = next(
            (node for tag_name in tags for node in parent.iter() if _xml_tag(node) == tag_name),
            None,
        )
        if box is None:
            return []
        pts, is_num = {}, numeric or _xml_tag(box) in ("numCache", "numLit")
        for pnode in (node for node in box.iter() if _xml_tag(node) == "pt"):
            ridx = pnode.attrib.get("idx", "")
            slot = int(ridx) if ridx.isdigit() else len(pts)
            vnode = _xml_child(pnode, "v")
            raw_bytes = (vnode.text or "").strip() if vnode is not None else ""
            number = _parse_cell(raw_bytes, False)[1] if is_num else None
            pts[slot] = (
                (number if number is not None else (raw_bytes or None)) if is_num else raw_bytes)
        return [pts.get(idx) for idx in range(max(pts, default=-1) + 1)]

    def _non_tbl_paras(node):
        """Extract non-table paragraph texts in document order."""
        found_lines, stack = [], [node]
        while stack:
            elem = stack.pop()
            local = _xml_tag(elem)
            if local == "tbl":
                continue
            if local == "p":
                ptext = _text(elem)
                if ptext:
                    found_lines.append(ptext)
                continue
            stack.extend(reversed(list(elem)))
        return found_lines

    paras, tables, notes, charts = [], [], [], []
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        members = ((["word/document.xml"] if "word/document.xml" in names else [])
            if is_doc
            else sorted((name for name in names if re.match(r"^ppt/slides/slide\d+\.xml$", name)),
                key=_nstem,
            ))
        for member in members:
            root = ElementTree.fromstring(archive.read(member))
            scope = _xml_child(root, "body") or root if is_doc else root
            lines = _non_tbl_paras(scope)
            paras.extend(lines
                if is_doc
                else ([f"[{Path(member).stem}] {' | '.join(lines)[:500]}"] if lines else []))
            tbl_nodes = (
                [node for node in scope if _xml_tag(node) == "tbl"]
                if is_doc else [node for node in root.iter() if _xml_tag(node) == "tbl"]
            )
            for tnode in tbl_nodes:
                rows = [[_text(cell) for cell in row_data if _xml_tag(cell) == "tc"]
                        for row_data in tnode if _xml_tag(row_data) == "tr"]
                if rows:
                    hdr_idx = 1 if (len(rows) >= 2 and len(rows[0]) < len(rows[1])) else 0
                    tables.append(_summarize_table(
                        _dedup(rows[hdr_idx]), rows[hdr_idx + 1:],
                        list(range(hdr_idx + 2, len(rows) + 1)),
                    ))
        if is_doc and "word/footnotes.xml" in names:
            try:
                froot = ElementTree.fromstring(archive.read("word/footnotes.xml"))
                for fnode in froot:
                    fid = next(
                        (val for attr, val in fnode.attrib.items() if attr.endswith("id")), ""
                    )
                    if _xml_tag(fnode) == "footnote" and fid not in ("-1", "0"):
                        ftext = _text(fnode)
                        if ftext:
                            paras.append(f"[footnote] {ftext}")
            except Exception:
                pass
        if not is_doc:
            rel_map = {}
            for rname in names:
                match = re.match(r"^ppt/slides/_rels/slide(\d+)\.xml\.rels$", rname)
                if match:
                    for rel_path in ElementTree.fromstring(archive.read(rname)).iter():
                        tgt = (rel_path.attrib.get("Target") or "").strip().replace("\\", "/")
                        if _xml_tag(rel_path) == "Relationship" and tgt and "://" not in tgt:
                            norm = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(
                                posixpath.join("ppt/slides", tgt))
                            rel_map.setdefault(norm, int(match.group(1)))
            chart_files = sorted(
                (name for name in names if re.match(r"^ppt/charts/chart\d+\.xml$", name)),
                key=_nstem, )[:30]
            for cname in chart_files:
                try:
                    croot = ElementTree.fromstring(archive.read(cname))
                    tnode = next((node for node in croot.iter() if _xml_tag(node) == "title"), None)
                    title = " ".join((node.text or "").strip()
                        for node in (tnode.iter() if tnode is not None else ())
                        if _xml_tag(node) in ("t", "v") and (node.text or "").strip())
                    plot = next(
                        (node for node in croot.iter() if _xml_tag(node) == "plotArea"), croot)
                    ctype = next(
                        (_xml_tag(child) for child in plot if _xml_tag(child).endswith("Chart")),
                        "chart",
                    )
                    series = []
                    ser_nodes = (node for node in plot.iter() if _xml_tag(node) == "ser")
                    for index, series_node in enumerate(ser_nodes, 1):
                        tx_node = _xml_child(series_node, "tx")
                        tx_vals = _cache(tx_node, False)
                        vnode = (
                            next((node for node in tx_node.iter() if _xml_tag(node) == "v"), None)
                            if tx_node is not None else None)
                        sname = str(tx_vals[0]) if (tx_vals and tx_vals[0]) else (
                            (vnode.text or "").strip() if vnode is not None else f"series_{index}"
                        )
                        cat_n = _xml_child(series_node, "cat", "xVal")
                        val_n = _xml_child(series_node, "val", "yVal")
                        cats = _cache(cat_n, cat_n is not None and _xml_tag(cat_n) == "xVal")
                        vals = _cache(val_n, True)
                        item = {"name": sname, "categories": cats, "values": vals,
                                "point_count": len(vals)}
                        err_n = _xml_child(series_node, "errBars")
                        if err_n is not None:
                            ebars = {side: ev for side in ("plus", "minus")
                                     for ev in (_cache(_xml_child(err_n, side), True),) if ev}
                            if ebars:
                                item["error_bars"] = ebars
                        series.append(item)
                    charts.append({"chart_file": cname, "slide": rel_map.get(cname),
                                   "chart_type": ctype, "title": title, "series": series})
                    base = series[0]["categories"] if series else []
                    aligned = base and all(
                        (item["categories"] or base) == base and len(item["values"]) == len(base)
                        for item in series)
                    if aligned:
                        heads = _dedup(["category", *[item["name"] for item in series]])
                        rows = [[base[idx], *[item["values"][idx] for item in series]]
                                for idx in range(len(base))]
                    else:
                        heads = ["series", "category", "value"]
                        rows = [[item["name"],
                             item["categories"][idx] if idx < len(item["categories"]) else idx + 1,
                             value]
                            for item in series for idx, value in enumerate(item["values"])]
                    if rows:
                        tables.append({
                            "chart_file": cname, "slide": rel_map.get(cname), "chart_title": title,
                            **_summarize_table(heads, rows, list(range(1, len(rows) + 1))), })
                except Exception:
                    pass
            note_files = sorted(
                (name for name in names if re.match(r"^ppt/notesSlides/notesSlide\d+\.xml$", name)),
                key=_nstem,
            )
            for nname in note_files:
                try:
                    nroot = ElementTree.fromstring(archive.read(nname))
                    nlines = [ptxt for shape in nroot.iter() if _xml_tag(shape) == "sp"
                        and not any(_xml_tag(item) == "ph" and item.attrib.get("type") == "sldNum"
                                    for item in shape.iter())
                        for pnode in shape.iter() if _xml_tag(pnode) == "p"
                        for ptxt in ("".join((tnode.text or "") for tnode in pnode.iter()
                                             if _xml_tag(tnode) == "t").strip(),) if ptxt]
                    if nlines:
                        slide = rel_map.get(
                            nname, _nstem(nname) if _nstem(nname) <= len(members) else None)
                        notes.append(
                            {"slide": slide, "notes_file": nname, "text": "\n".join(nlines)[:2000]}
                        )
                except Exception:
                    pass
    return {"paragraphs": paras[:100], "tables": tables,
        **({} if is_doc else {"notes": notes, "charts": charts}),
    }


def extract_all(input_dir: Path, work_dir: Path | None = None, *, ocr_dpi: int = 220,
) -> dict[str, Any]:
    """Ingest all material files and task/case inline tables into a lossless ledger."""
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
    """Format a compact Markdown table summary with NA cell row IDs."""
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
        na_parts = [
            (f"{prefix}R{item['row']}({item['row_id']}):{item['column']}={item['raw_value']}"
             if item.get("row_id")
             else f"{prefix}R{item['row']}:{item['column']}={item['raw_value']}")
            for item in shown[:16]
        ]
        output.append("NA: " + "; ".join(na_parts))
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


def _select_office_paras(paras, max_count, max_chars, line_cap):
    """Select concise office paragraphs preserving lead text and statistical/footnote rules."""
    if len(paras) <= max_count:
        ordered = list(paras)
    else:
        lead_n = min(3, max_count)
        picked = list(range(lead_n))
        seen = set(picked)
        for index in range(lead_n, len(paras)):
            if len(picked) >= max_count:
                break
            if _OFFICE_STAT.search(paras[index]):
                picked.append(index)
                seen.add(index)
        for index in range(lead_n, len(paras)):
            if len(picked) >= max_count:
                break
            if index not in seen:
                picked.append(index)
        ordered = [paras[index] for index in sorted(picked)]
    selected, used = [], 0
    for para in ordered:
        snippet = para[:line_cap]
        if selected and used + len(snippet) > max_chars:
            remain = max_chars - used
            if remain >= 80:
                selected.append(para[:remain - 1] + "…")
            break
        selected.append(snippet)
        used += len(snippet)
    return selected


def format_compact_stdout(
    env_profile: dict[str, Any], ledger: dict[str, Any], max_bytes: int = 6144, ) -> str:
    """Format actionable environment, workorder, and source facts within `max_bytes`."""
    ctr, fonts = env_profile.get("contract") or {}, env_profile.get("fonts") or {}
    cjk_via_chr = bool(fonts.get("pdf_cjk_via_chromium"))
    head = [
        f"CASE: {env_profile.get('case_id', '')} | PATH: {env_profile.get('recommended_path')} "
        f"| STATUS: {ledger['parse_status']} | CJK: {bool(env_profile.get('needs_cjk'))} "
        f"| CHROMIUM: {bool(env_profile.get('chromium_ok'))}",
        f"FONTS: latin={fonts.get('latin_recommended')} | cjk={fonts.get('cjk_recommended')} "
        f"({fonts.get('cjk_recommended_outline')}) | pdf_cjk_via_chromium={cjk_via_chr}",
        "REQUIRED: " + (", ".join(ctr.get("required_files") or []) or "none"),
    ]
    for label, key_name in (("OPTIONAL", "optional_files"),
                            ("RESULT_KEYS", "expected_result_keys")):
        if ctr.get(key_name):
            head.append(f"{label}: " + ", ".join(ctr[key_name]))
    workorder = env_profile.get("workorder")
    wo_rel = str(workorder.get("_relative_path") or "") if isinstance(workorder, dict) else ""
    if isinstance(workorder, dict) and workorder:
        wo_body = {k: v for k, v in workorder.items() if k != "_relative_path"}
        wo_json = json.dumps(wo_body, ensure_ascii=False)[:420]
        head.append(f"WORKORDER ({wo_rel or 'workorder.json'}): {wo_json}")
    rendered, has_inline = "", any(item["kind"] == "inline_table" for item in ledger["sources"])
    for limit, groups, tlim, rlim in ((48, 24, 700, 120), (30, 12, 320, 45), (18, 6, 120, 18)):
        lines = list(head)
        for item in ledger["sources"]:
            rel_path, kind = item["relative_path"], item["kind"]
            if item.get("parse_error"):
                lines.append(f"## {rel_path} [PARSE_ERROR: {item['parse_error']}]")
            elif kind in ("table", "inline_table"):
                lines.extend(_fmt_table(rel_path, item["table"], limit, groups))
            elif kind == "spreadsheet":
                book = item["spreadsheet"]
                lines.append(f"## {rel_path} sheets={','.join(book['sheet_names'])}")
                if book["colliding_columns"]:
                    cstr = "; ".join(f"{column}->{','.join(names)}"
                                     for column, names in book["colliding_columns"].items())
                    lines.append("COLLIDING_COLUMNS: " + cstr)
                for sname, summary in book["sheets"].items():
                    lines.extend(
                        _fmt_table(f"{rel_path}!{sname}", summary, limit, groups, f"{sname}!"))
            elif kind == "pdf":
                info = item["pdf"]
                lines.append(f"## {rel_path} ({info['page_count']}p, {len(info['tables'])} tables, "
                             f"ocr_degraded={info['ocr_degraded']})")
                for table in info["tables"]:
                    spg, epg = table["start_page"], table["end_page"]
                    pages_str = f"p{spg}" if spg == epg else f"p{spg}-{epg}"
                    hdr = f"### {table['table_id']} ({pages_str}, {table['row_count']}r) "
                    lines.append((hdr + str(table["caption"])).rstrip())
                    lines.extend(_md_table(table["headers"], table["rows"], limit, rlim))
                    lines.extend(f"FN: {note[:tlim]}" for note in table["footnotes"][:4])
                if info["pdf_index"]["captions"]:
                    caps = "; ".join(f"p{ci['page']}:{ci['text'][:68]}"
                                     for ci in info["pdf_index"]["captions"][:10])
                    lines.append("CAPTIONS: " + caps)
                italic_terms = info["pdf_index"].get("italic_terms") or []
                if italic_terms:
                    lines.append("ITALICS: " + ", ".join(italic_terms[:16]))
                if info.get("rendered_pages"):
                    lines.append("RENDERED_PAGES: " + ", ".join(info["rendered_pages"][:6]))
                for ocr_entry in info["ocr_pages"][:4]:
                    okind, otxt = ocr_entry.get("kind", "ocr"), ocr_entry["text"][:max(tlim, 900)]
                    lines.append(f"OCR p{ocr_entry['page']} ({okind}):\n{otxt}")
                if info.get("text_pages"):
                    lines.append("TEXT_PAGES: " + ", ".join(info["text_pages"][:8]))
                for pt_ent in info["page_texts"][:6]:
                    ptxt = str(pt_ent.get("text") or "").strip()
                    has_num = bool(re.search(r"table\s*\d|±|\d+\.\d+", ptxt, re.I))
                    if ptxt and (not info["tables"] or has_num):
                        lines.append(f"TEXT p{pt_ent['page']}:\n{ptxt[:1400]}")
            elif kind == "svg":
                info = item["svg"]
                lines.append(
                    f"## {rel_path} viewBox={info['viewBox']} size={info['width']}x{info['height']}"
                    + (" [EMBEDDED_RASTER]" if info["has_embedded_raster"] else ""))
                if info["panel_ids"]:
                    lines.append("PANELS: " + ", ".join(info["panel_ids"][:12]))
                if info.get("defs_ids"):
                    lines.append("DEFS: " + ", ".join(info["defs_ids"][:12]))
                if info.get("bezier_path_ids"):
                    lines.append("BEZIER: " + ", ".join(info["bezier_path_ids"][:12]))
                if info.get("comments"):
                    cmt_line = "; ".join(cmt[:60] for cmt in info["comments"][:6])
                    lines.append("COMMENTS: " + cmt_line[:240])
                if info.get("pis"):
                    pi_line = "; ".join(pi_txt[:60] for pi_txt in info["pis"][:6])
                    lines.append("PIS: " + pi_line[:240])
                if info.get("transforms"):
                    trans_line = "; ".join(
                        f"{entry['id']}={entry['transform']}" for entry in info["transforms"][:8]
                    )
                    lines.append("TRANSFORMS: " + trans_line[:300])
                if info.get("css_rules"):
                    css_cap = 10 if tlim >= 600 else 6
                    css_line = "; ".join(
                        f"{rule['selector']}{{{rule['style'][:52]}}}"
                        for rule in info["css_rules"][:css_cap]
                    )
                    lines.append("CSS: " + css_line[:(420 if tlim >= 600 else 280)])
                if info["sample_ids"]:
                    sid_cap = 10 if tlim >= 600 else 6
                    sids = "; ".join(f"{tag_name}:{','.join(vals[:sid_cap])}"
                                     for tag_name, vals in info["sample_ids"].items())
                    lines.append("IDS: " + sids[:(520 if tlim >= 600 else 320)])
                if info["text_items"]:
                    txt_cap = 20 if tlim >= 600 else 12
                    tparts = []
                    for record in info["text_items"][:txt_cap]:
                        ital_tag = "[i]" if record.get("italic_tspan") else ""
                        tparts.append(f"{record['id'] or 't'}{ital_tag}={record['text'][:26]}")
                    extra_txt = (
                        f" (+{len(info['text_items']) - txt_cap} more)"
                        if len(info["text_items"]) > txt_cap else ""
                    )
                    lines.append(
                        "TEXTS: " + (" | ".join(tparts))[:(720 if tlim >= 600 else 380)] + extra_txt
                    )
            elif kind in ("docx", "pptx"):
                off = item["office"]
                charts, notes = off.get("charts") or [], off.get("notes") or []
                lines.append(f"## {rel_path} ({len(off['paragraphs'])}p, {len(off['tables'])}t"
                             + (f", {len(charts)}ch, {len(notes)}n)" if kind == "pptx" else ")"))
                para_max = 16 if tlim >= 600 else (10 if tlim >= 300 else 6)
                para_chars = 2200 if tlim >= 600 else (1200 if tlim >= 300 else 650)
                note_cap = 1100 if tlim >= 600 else (560 if tlim >= 300 else 280)
                chosen = _select_office_paras(
                    off["paragraphs"], para_max, para_chars, max(tlim, 180)
                )
                lines.extend("  " + para for para in chosen)
                lines.extend(
                    f"  [note s{note.get('slide')}] {note['text'][:note_cap]}"
                    for note in notes[:8]
                )
                for index, summary in enumerate(off["tables"], 1):
                    tlabel = f"{rel_path}#{summary.get('chart_title') or f'T{index}'}"
                    lines.extend(_fmt_table(tlabel, summary, limit, groups))
            elif kind == "json":
                info = item["json"]
                if rel_path == wo_rel and not info.get("tables"):
                    continue
                jkeys = ",".join(info["top_keys"])
                lines.append(f"## {rel_path} json({info['top_type']},{info['length']}) {jkeys}")
                if info.get("metadata"):
                    lines.append("META: " + json.dumps(info["metadata"], ensure_ascii=False)[:tlim])
                for table in info.get("tables") or []:
                    jlabel = f"{rel_path}:{table['key_path']}"
                    lines.extend(_fmt_table(jlabel, table, limit, groups))
                if not info.get("tables") and info.get("preview"):
                    lines.append("PREVIEW: " + info["preview"][:tlim])
            elif kind == "raster" and item.get("image"):
                img = item["image"]
                lines.append(f"## {rel_path} raster {img['width']}x{img['height']} {img['mode']}")
            elif kind == "text":
                lines.append(f"## {rel_path}: {item['text']['preview'][:tlim]}")
                for index, table in enumerate(item["text"].get("tables") or [], 1):
                    lines.extend(_fmt_table(f"{rel_path}#T{index}", table, limit, groups))
        if not has_inline:
            for table in ledger.get("inline_tables") or []:
                sub_key = table.get("key_path") or table.get("table_index", 1)
                tag_name = f"{table.get('source', 'inline')}:{sub_key}"
                lines.extend(_fmt_table(tag_name, table, limit, groups))
        rendered = "\n".join(lines).strip() + "\n"
        if len(rendered.encode("utf-8")) <= max_bytes:
            return rendered
    kept, used = [], 0
    for line in rendered.splitlines():
        blob = (line + "\n").encode("utf-8")
        if used + len(blob) > max_bytes:
            break
        kept.append(line)
        used += len(blob)
    if kept:
        return "\n".join(kept) + "\n"
    return rendered.encode()[:max_bytes].decode("utf-8", "ignore")


def emit_draft_spec(env_profile: dict[str, Any], ledger: dict[str, Any], out_path: Path) -> Path:
    """Write minimal starter `chart_spec.json` from first tabular source."""
    sfile, sname, heads, ncols, gby = "", None, [], [], []
    for item in ledger["sources"]:
        table = item.get("table")
        if table is None and item["kind"] == "spreadsheet" and item["spreadsheet"]["sheets"]:
            sname = next(iter(item["spreadsheet"]["sheets"]))
            table = item["spreadsheet"]["sheets"][sname]
        elif table is None and item["kind"] in ("docx", "pptx") and item["office"]["tables"]:
            table = item["office"]["tables"][0]
        elif table is None and item["kind"] == "pdf" and item["pdf"]["tables"]:
            sfile, heads = item["relative_path"], item["pdf"]["tables"][0]["headers"]
            break
        if table is not None:
            sfile, heads, ncols = (item["relative_path"], table["headers"],
                list(table["column_stats"]),
            )
            gby = table["group_summaries"][0]["group_by"] if table["group_summaries"] else []
            break
    if not heads and ledger.get("inline_tables"):
        first = ledger["inline_tables"][0]
        sfile, heads, ncols = first.get("source", ""), first["headers"], list(first["column_stats"])
        gby = first["group_summaries"][0]["group_by"] if first["group_summaries"] else []
    fonts, reqs = env_profile["fonts"], env_profile["contract"]["required_files"]
    xcol = gby[0] if gby else (heads[0] if heads else "")
    family = ((fonts["cjk_recommended"] if env_profile["needs_cjk"] else None)
              or fonts["latin_recommended"] or "DejaVu Sans")
    draft = {"case_id": env_profile["case_id"], "status": "draft",
        "recommended_path": env_profile["recommended_path"], "source_file": sfile, "sheet": sname,
        "chart_type": "grouped_bar" if len(gby) >= 2 else "bar_with_points", "x_column": xcol,
        "y_columns": [column for column in ncols if column != xcol][:2] or heads[1:2],
        "group_by": gby, "font_family": family,
        "pdf_cjk_via_chromium": bool(fonts["pdf_cjk_via_chromium"]),
        "primary_output": next((name for name in reqs if name != "result.json"), "figure.svg"),
    }
    _write_json(Path(out_path), draft)
    return Path(out_path)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point combining environment probe and source ingestion."""
    parser = argparse.ArgumentParser(description="Unified probe and source ingestion CLI.")
    for flag in ("--input-dir", "--work-dir", "--output-dir"):
        parser.add_argument(flag, required=True)
    for flag in ("--init-skeleton", "--check-chromium", "--no-chromium", "--json"):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--emit-draft", default="")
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
    draft = (emit_draft_spec(profile, ledger, Path(args.emit_draft)).resolve().as_posix()
             if args.emit_draft else None)
    if args.json:
        sys.stdout.write(json.dumps({"case_id": profile["case_id"],
                    "recommended_path": profile["recommended_path"],
                    "parse_status": ledger["parse_status"], "needs_cjk": profile["needs_cjk"],
                    "file_count": ledger["file_count"], "error_count": ledger["error_count"],
                    "env_profile_path": env_file.as_posix(), "ledger_path": ledger_path,
                    "draft_spec_path": draft,
                }, ensure_ascii=False, indent=2,
            )
            + "\n")
    else:
        sys.stdout.write(format_compact_stdout(profile, ledger, max_bytes=args.max_stdout_bytes))
        sources = ledger.get("sources") or []
        has_pdf = any(item.get("kind") == "pdf" for item in sources)
        req_files = (profile.get("contract") or {}).get("required_files") or []
        req_tables = [
            fname for fname in req_files
            if fname.lower().endswith(".json") and "table" in Path(fname).name.lower()
        ]
        if not req_tables and isinstance(profile.get("workorder"), dict):
            wo_text = json.dumps(profile["workorder"], ensure_ascii=False)
            seen_mats = {item.get("relative_path", "") for item in sources}
            for match in re.findall(r'"([A-Za-z0-9_./-]*table[A-Za-z0-9_.-]*\.json)"', wo_text, re.I):
                cleaned = re.sub(
                    r"^(?:\./|/?app/output/|/?output/)+", "", match.replace("\\", "/")
                ).lstrip("/")
                if (cleaned and not cleaned.lower().startswith("materials/")
                        and cleaned not in seen_mats and cleaned not in req_tables):
                    req_tables.append(cleaned)
        long_pdf = any(
            item.get("kind") == "pdf" and int((item.get("pdf") or {}).get("page_count") or 0) >= 3
            for item in sources
        )
        out_prefix = out_dir.as_posix().rstrip("/") or "<OUT>"
        out_prefix = "<OUT>" if out_prefix == "." else out_prefix
        if has_pdf and (req_tables or long_pdf):
            table_paths = ", ".join(f"{out_prefix}/{name.lstrip('/')}" for name in req_tables)
            action_hint = (
                f"Write {table_paths} ALONE first" if req_tables else "Extract PDF tables first"
            )
            sys.stdout.write(
                f"NEXT (1-FILE-PER-TURN <16k): {action_hint}, copying source_quote verbatim from "
                "work/pdf_pages/page_*.txt preserving ± exactly; write chart_spec.json + "
                "result_meta.json in the NEXT turn.\n"
            )
        elif req_tables:
            table_paths = ", ".join(f"{out_prefix}/{name.lstrip('/')}" for name in req_tables)
            sys.stdout.write(f"TABLE_OUTPUT: {table_paths}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
