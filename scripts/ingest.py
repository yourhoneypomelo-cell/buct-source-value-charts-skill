"""Unified contract, environment, font, and scientific source ingestion CLI.

Probes environment/fonts and extracts CSV/TSV, XLSX/XLS/ODS, PDF (Symbol units
plus OCR), DOCX, PPTX, JSON, and SVG into <= 6 KB compact LLM-ready stdout.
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

# Force UTF-8 stdio on Windows cp1252 and POSIX C locales.
for _pipe in (sys.stdout, sys.stderr):
    if hasattr(_pipe, "reconfigure"):
        try:
            _pipe.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# Probed Python modules (via find_spec) and external CLI binaries.
_ROOT_SKIP = frozenset(("case.json", "task.md", "prompt.md"))
_PY_PKGS = (
    "matplotlib numpy pandas scipy seaborn statsmodels PIL lxml fitz pdfplumber "
    "pypdf openpyxl xlrd pptx docx playwright fontTools pytesseract yaml"
).split()
_CLI_BINS = (
    "pdftotext pdfinfo pdftoppm tesseract fc-list rsvg-convert inkscape "
    "soffice libreoffice chromium google-chrome"
).split()
# Contract metadata excluded from expected result.json keys.
_CONTRACT_META = frozenset((
    "expected_outputs notes description schema_version format title type "
    "additionalproperties $schema comments required_files optional_files "
    "deliverables outputs expected_files properties required result_schema "
    "result_json constraints required_outputs optional_outputs optional"
).split())
_REQ_KEYS = (
    "required_files", "required_outputs", "expected_outputs",
    "expected_files", "deliverables", "outputs",
)
_OPT_KEYS = ("optional_files", "optional_outputs", "optional")
_JSON_TYPES = frozenset("string integer number boolean array object null".split())
# Missing tokens; censored strings ("<0.001", "n.s.") stay raw text.
_EXPLICIT_NA = frozenset(
    "na n/a nan nr n.r. nd n.d. blq bql null missing unreported "
    "#n/a #value! #ref! #div/0! 未报告 未检出 缺失".split()
    + ["sd nr", "not reported", "not detected"]
)
_BLANK_NA = frozenset(("none", "-", "--", "—", "–", ""))
_ID_HINTS = frozenset(
    "id sample sample_id subject subject_id patient patient_id row row_id "
    "index idx replicate rep well animal_id record_id".split()
)
_GROUP_HINTS = frozenset(
    "group arm cohort treatment condition genotype strain species tissue cell "
    "marker gene analyte dose conc time hour day week stage".split()
)
# Exact 95% Student-t values (df 1..15); Cornish-Fisher handles df > 15.
_T_CRIT_95 = (
    0.0, 12.7062, 4.3027, 3.1824, 2.7764, 2.5706, 2.4469, 2.3646,
    2.3060, 2.2622, 2.2281, 2.2010, 2.1788, 2.1604, 2.1448, 2.1314,
)
# Shared regexes and Symbol-font / ligature translation tables.
_SPACE_RE = re.compile(r"\s+")
_EXT_RE = re.compile(r"\.(?:svg|pdf|png|jpe?g|tiff?|pptx?|docx?|xlsx?|csv|tsv|json|txt)$", re.I)
_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_US_THOU_RE = re.compile(r"^[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?$")
_EU_DEC_RE = re.compile(r"^[+-]?\d+,\d+$")
_EU_THOU_RE = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+,\d+$")
_CENSOR_RE = re.compile(r"^(?:[<>≤≥]=?\s*\d|n\.?s\.?$|bdl$|lod$)", re.I)
_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?\s*)([mu])(M|g/mL|L|g|m)\b")
_CAP_RE = re.compile(r"^(?:Table|Figure|Fig\.?|Supplementary|表|图)\s*\d+", re.I)
_FOOT_RE = re.compile(r"^(?:Notes?|Abbrev|Data\s+are|Values\s+are|[*†‡§#]|注[：:])", re.I)
_SYM_PUA = str.maketrans(
    "\uf06d\uf0b1\uf0b4\uf0a3\uf0b3\uf061\uf062\uf067\uf064\uf044", "μ±×≤≥αβγδΔ",
)
_SYM_ASC = str.maketrans("mabgdD\xa3\xb3\xb4\xb0", "μαβγδΔ≤≥×°")
_LIG_MAP = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi"})


def _write_json(path: Path, data: Any, *, sort_keys: bool = False) -> None:
    """Atomically write UTF-8 LF JSON via a sibling temp file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    body = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=sort_keys) + "\n"
    temp.write_bytes(body.encode())
    os.replace(temp, path)


def _has_cjk(value: Any) -> bool:
    """Return True if a string or container holds CJK ideographs."""
    if isinstance(value, str):
        return any("\u4e00" <= char <= "\u9fff" for char in value)
    if isinstance(value, dict):
        return any(_has_cjk(key) or _has_cjk(val) for key, val in value.items())
    return isinstance(value, list) and any(_has_cjk(item) for item in value)


def _decode_bytes(blob: bytes) -> tuple[str, str]:
    """Decode UTF-16 (BOM/LE/BE), UTF-8, GB18030, or Latin-1 bytes."""
    sample = blob[:1024]
    tried = ["utf-16"] if blob.startswith((b"\xff\xfe", b"\xfe\xff")) else []
    if not tried and len(sample) >= 4:
        odds, evens = sample[1::2].count(0), sample[0::2].count(0)
        tried = ["utf-16-le"] if odds > evens * 4 else (["utf-16-be"] if evens > odds * 4 else [])
    for codec in (*tried, "utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return blob.decode(codec), codec
        except UnicodeDecodeError:
            pass
    return blob.decode("utf-8", "replace"), "utf-8-replace"


def _walk_materials(input_dir: Path) -> list[tuple[Path, str]]:
    """List material files excluding root metadata and environment/."""
    root = input_dir.resolve()
    pairs = []
    for full in root.rglob("*"):
        parts = full.relative_to(root).parts
        if not full.is_file() or parts[0].lower() == "environment":
            continue
        if any(part.startswith(".") or part == "__pycache__" for part in parts):
            continue
        if len(parts) > 1 or parts[0].lower() not in _ROOT_SKIP:
            pairs.append((full, "/".join(parts)))
    return sorted(pairs, key=lambda pair: pair[1])


def _run_cmd(command: list[str], timeout: int = 20, env_map: dict[str, str] | None = None) -> Any:
    """Run a subprocess capturing UTF-8 text safely."""
    return subprocess.run(
        command, env=env_map, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )


def _norm_type(spec: Any) -> dict[str, Any]:
    """Normalize JSON-Schema dicts, pipe-enums (`svg|png`), or literals."""
    if isinstance(spec, dict):
        keys = ("type", "enum", "const", "default", "items")
        return dict(spec) if any(name in spec for name in keys) else {"type": "object"}
    if isinstance(spec, str):
        token = spec.strip()
        if "|" in token:
            parts = [part.strip() for part in token.split("|") if part.strip()]
            return {"type": "string", "enum": parts} if len(parts) >= 2 else {"type": "string"}
        return {"type": token.lower()} if token.lower() in _JSON_TYPES else {"type": "string"}
    for kind, label in ((list, "array"), (bool, "boolean"), (int, "integer"), (float, "number")):
        if isinstance(spec, kind):
            return {"type": label}
    return {"type": "null" if spec is None else "string"}


def resolve_contract_aliases(case_data: dict[str, Any]) -> dict[str, Any]:
    """Resolve `case.json` schema variants into normalized deliverables."""
    data = case_data if isinstance(case_data, dict) else {}
    raw_out = data.get("output_contract")
    contract = raw_out if isinstance(raw_out, dict) else {}
    required, optional = [], []

    # Strip /app/output/, output/, and ./ prefixes from output paths.
    def _clean(raw_val: Any) -> str:
        text = str(raw_val or "").strip().replace("\\", "/")
        return re.sub(r"^(?:\./|/?app/output/|/?output/)+", "", text).lstrip("/")

    # Gather string paths, lists, and {"path", "required"} entries.
    def _add(node: Any, is_opt: bool = False) -> None:
        if isinstance(node, str):
            norm = _clean(node)
            dest = optional if is_opt else required
            if norm and norm not in dest:
                dest.append(norm)
        elif isinstance(node, list):
            for entry in node:
                _add(entry, is_opt)
        elif isinstance(node, dict) and "properties" not in node:
            flag = is_opt or node.get("required") is False or node.get("optional") is True
            path_val = node.get("path") or node.get("file") or node.get("filename")
            if isinstance(path_val, str):
                _add(path_val, flag)
            elif node.get("type") != "object":
                for field, value in node.items():
                    low = str(field).lower()
                    if low in _OPT_KEYS or low in _REQ_KEYS or low not in _CONTRACT_META:
                        _add(value, True if low in _OPT_KEYS else flag)

    if isinstance(raw_out, list):
        _add(raw_out)
    else:
        for block in (contract, data):
            for field in _REQ_KEYS:
                _add(block.get(field))
            for field in _OPT_KEYS:
                _add(block.get(field), True)
        # Accept filenames placed directly in JSON-Schema `required`.
        if not required:
            for entry in (contract.get("required") or []):
                if isinstance(entry, str) and ("/" in entry or _EXT_RE.search(entry)):
                    _add(entry)
    optional = [item for item in optional if item not in required]
    if "result.json" not in required and "result.json" not in optional:
        required.append("result.json")

    # Exclude metadata wrapper keys and parse result.json property types.
    excluded = [str(key) for key in contract if str(key).lower() in _CONTRACT_META]
    sub_schema, rschema = contract.get("result_schema"), data.get("result_schema")
    sources = (sub_schema, contract.get("result_json"), rschema, contract)
    props = next(
        (
            source["properties"] for source in sources
            if isinstance(source, dict) and isinstance(source.get("properties"), dict)
        ),
        None,
    )
    types = (
        {str(field).strip(): _norm_type(spec) for field, spec in props.items()}
        if props else {}
    )
    if not types:
        res_json = contract.get("result_json")
        flat = res_json if isinstance(res_json, dict) else contract
        for field, value in flat.items():
            clean = str(field).strip()
            if clean.lower() in _CONTRACT_META:
                excluded.append(clean)
            elif clean:
                types[clean] = _norm_type(value)

    # Order expected result keys across JSON-Schema and flat key lists.
    non_file = [
        item for item in (contract.get("required") or [])
        if isinstance(item, str) and not _EXT_RE.search(item) and "/" not in item
    ]
    raw_keys = (
        contract.get("required_result_keys") or contract.get("result_keys")
        or (sub_schema.get("required") if isinstance(sub_schema, dict) else None)
        or (rschema.get("required") if isinstance(rschema, dict) else None)
        or data.get("required_result_keys") or non_file
    )
    listed = (
        [str(item).strip() for item in raw_keys if str(item).strip()]
        if isinstance(raw_keys, list) else []
    )
    exp_keys = list(dict.fromkeys(listed + list(types)))
    for field in exp_keys:
        types.setdefault(field, {"type": "string"})
    return {
        "case_id": str(data.get("case_id") or "").strip(),
        "task_type": str(data.get("task_type") or data.get("mode") or "").strip(),
        "required_files": required, "optional_files": optional,
        "all_expected_files": list(dict.fromkeys(required + optional)),
        "expected_result_keys": exp_keys, "expected_result_types": types,
        "schema_meta_excluded": sorted(set(excluded)),
    }


def init_result_skeleton(case_contract: dict[str, Any], output_dir: Path) -> Path:
    """Write schema-typed starter `output_dir/result.json` (`in_progress`)."""
    dest = Path(output_dir) / "result.json"
    # Keep already finalized result.json untouched.
    try:
        if dest.is_file() and json.loads(dest.read_text("utf-8")).get("case_status") == "complete":
            return dest
    except Exception:
        pass
    info = case_contract.get("contract", case_contract) if isinstance(case_contract, dict) else {}
    raw_types = info.get("expected_result_types")
    type_map = raw_types if isinstance(raw_types, dict) else {}
    blanks = {
        "object": {}, "array": [], "string": "", "integer": 0,
        "number": 0.0, "boolean": False, "null": None,
    }
    defaults = {"case_id": str(info.get("case_id") or ""), "case_status": "in_progress"}
    body: dict[str, Any] = {}
    all_keys = ["case_id", "case_status", *(info.get("expected_result_keys") or [])]
    for field in dict.fromkeys(all_keys):
        spec = _norm_type(type_map[field]) if field in type_map else {}
        choices = spec.get("enum")
        if "const" in spec or "default" in spec:
            body[field] = spec.get("const", spec.get("default"))
        elif isinstance(choices, list) and choices:
            pref = ("in_progress", "partial") if "status" in field else ()
            fallback = next((item for item in pref if item in choices), choices[0])
            body[field] = defaults[field] if defaults.get(field) in choices else fallback
        else:
            kind = spec.get("type")
            label = str((kind[0] if isinstance(kind, list) and kind else kind) or "string").lower()
            empty = blanks.get(label, "")
            keep = field in defaults and isinstance(defaults[field], type(empty))
            body[field] = defaults[field] if keep else empty
    _write_json(dest, body)
    return dest


# --- Packages, Chromium, TTC extraction, and fonts ---

def docker_chromium_args() -> list[str]:
    """Return headless Chromium flags required inside Linux containers."""
    return [
        "--no-sandbox", "--disable-dev-shm-usage",
        "--disable-gpu", "--font-render-hinting=none",
    ]


def probe_packages_and_clis() -> dict[str, Any]:
    """Probe Python modules via `find_spec` (zero heavy imports) and CLIs."""
    pkgs = {name: bool(importlib.util.find_spec(name)) for name in _PY_PKGS}
    clis = {name: (shutil.which(name) is not None) for name in _CLI_BINS}
    chrome = shutil.which("chromium") or shutil.which("google-chrome")
    if not chrome:
        local = os.environ.get("LOCALAPPDATA", "")
        roots = (
            os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), "/root/.cache/ms-playwright",
            str(Path.home() / ".cache/ms-playwright"), f"{local}/ms-playwright" if local else "",
        )
        pats = ("chromium-*/chrome-linux*/chrome", "chromium-*/chrome-win*/chrome.exe")
        chrome = next(
            (
                str(match) for root in roots if root and Path(root).is_dir()
                for pattern in pats for match in sorted(Path(root).glob(pattern), reverse=True)
                if match.is_file()
            ),
            None,
        )
    return {"python_packages": pkgs, "clis": clis, "chromium_path": chrome}


def extract_ttc_face_for_mpl(
    ttc_path: str, face_index: int, out_dir: Path,
) -> tuple[str | None, str | None]:
    """Extract a `.ttc` subfont safely; return `(path, outline)`."""
    temp_file: str | None = None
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
                fdesc, temp_file = tempfile.mkstemp(dir=str(dest_dir), suffix=".tmp")
                os.close(fdesc)
                face.save(temp_file)
            finally:
                coll.close()
        os.replace(temp_file, target)
        return target.resolve().as_posix(), kind
    except Exception:
        if temp_file and os.path.exists(temp_file):
            os.unlink(temp_file)
        return None, None


def _font_outline(font_path: str, face_index: int | None) -> tuple[str, int, bool]:
    """Return `(outline, best_face_index, is_ttc)` via fontTools."""
    is_ttc = Path(font_path).suffix.lower() in (".ttc", ".otc")
    try:
        from fontTools.ttLib import TTCollection, TTFont

        if not is_ttc:
            with TTFont(font_path, lazy=True) as font:
                return ("cff" if ("CFF " in font or "CFF2" in font) else "glyf"), 0, False
        coll = TTCollection(font_path, lazy=True)
        try:
            valid_slot = face_index is not None and 0 <= face_index < len(coll.fonts)
            slots = [face_index] if valid_slot else range(len(coll.fonts))
            scored = []
            # Prefer Simplified Chinese faces with TrueType glyf outlines.
            for slot in slots:
                face = coll.fonts[slot]
                kind = "cff" if ("CFF " in face or "CFF2" in face) else "glyf"
                names = " ".join(
                    str(item.toUnicode()) for item in face["name"].names
                    if item.nameID in (1, 4)
                )
                is_sc = bool(re.search(r"\bsc\b|hans|yahei|hei", names, re.I))
                scored.append(((kind == "glyf") * 2 + is_sc * 2, kind, slot))
            _, kind, best = max(scored)
            return kind, best, True
        finally:
            coll.close()
    except Exception:
        return "unknown", face_index or 0, is_ttc


def probe_fonts(work_dir: Path) -> dict[str, Any]:
    """Detect Latin/CJK fonts, check `.ttc` outlines, and configure Linux."""
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    font_env: dict[str, str] = {}
    # Write a merged Linux FONTCONFIG_FILE scoped inside work_dir.
    if sys.platform.startswith("linux"):
        (work / ".fonts").mkdir(exist_ok=True)
        (work / ".fc-cache").mkdir(exist_ok=True)
        conf = work / ".fonts.conf"
        conf.write_text(
            '<?xml version="1.0"?><fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf'
            f"</include><cachedir>{(work / '.fc-cache').resolve().as_posix()}</cachedir>"
            f"<dir>{(work / '.fonts').resolve().as_posix()}</dir></fontconfig>\n", "utf-8",
        )
        font_env["FONTCONFIG_FILE"] = conf.resolve().as_posix()
    candidates, latin = [], "DejaVu Sans"

    def _add_font(family: str, path_text: str, slot: int | None) -> None:
        outline, best_idx, is_ttc = _font_outline(path_text, slot)
        candidates.append({
            "family": family, "path": path_text, "outline": outline,
            "face_index": best_idx, "is_ttc": is_ttc,
        })

    if shutil.which("fc-list"):
        env_map = {**os.environ, **font_env}
        fams = _run_cmd(["fc-list", "-f", "%{family}\n"], 8, env_map).stdout
        latin_order = ("Arial", "Liberation Sans", "DejaVu Sans", "Helvetica")
        latin = next(
            (name for name in latin_order if re.search(rf"(?mi)\b{name}\b", fams)), latin,
        )
        seen = set()
        query = ["fc-list", ":lang=zh", "-f", "%{file}\t%{family}\t%{index}\n"]
        for line in _run_cmd(query, 8, env_map).stdout.splitlines():
            parts = line.split("\t")
            family = parts[1].split(",")[0].strip() if len(parts) > 1 else ""
            if family and family not in seen and Path(parts[0]).is_file():
                seen.add(family)
                slot = int(parts[2]) if len(parts) > 2 and parts[2].strip().isdigit() else None
                _add_font(family, parts[0], slot)
                if len(candidates) >= 8:
                    break
    else:
        # Cross-platform desktop scan using dynamic environment variables.
        win_pairs = (("WINDIR", "Fonts"), ("LOCALAPPDATA", "Microsoft/Windows/Fonts"))
        roots = (
            [Path(os.environ[var]) / sub for var, sub in win_pairs if os.environ.get(var)]
            if sys.platform == "win32" else [Path("/System/Library/Fonts"), Path("/Library/Fonts")]
        )
        for family, fname in (("Arial", "arial.ttf"), ("DejaVu Sans", "DejaVuSans.ttf")):
            if any((root / fname).is_file() for root in roots):
                latin = family
                break
        cjk_files = (
            ("Noto Sans SC", "NotoSansSC-Regular.ttf"),
            ("Noto Sans CJK SC", "NotoSansCJK-Regular.ttc"),
            ("Source Han Sans SC", "SourceHanSansSC-Regular.otf"),
            ("Microsoft YaHei", "msyh.ttc"),
            ("SimHei", "simhei.ttf"),
            ("PingFang SC", "PingFang.ttc"),
        )
        for family, fname in cjk_files:
            match = next((root / fname for root in roots if (root / fname).is_file()), None)
            if match:
                _add_font(family, str(match), None)
    # Prefer TrueType glyf, breaking ties by shared CJK family priority then face 0.
    cjk_pref = (
        "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Noto Sans CJK SC",
        "Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei", "SimHei", "PingFang SC",
    )
    pref_idx = {name.lower(): idx for idx, name in enumerate(cjk_pref)}
    candidates.sort(
        key=lambda item: (
            item["outline"] != "glyf",
            pref_idx.get(item["family"].lower(), 99),
            item["face_index"] != 0,
        )
    )
    extracted, via_chrome = None, False
    if candidates:
        first = candidates[0]
        if first["outline"] == "cff" or (
            sys.platform.startswith("linux") and first["is_ttc"] and first["face_index"] > 0
        ):
            if first["is_ttc"]:
                extracted, _ = extract_ttc_face_for_mpl(
                    first["path"], first["face_index"], work / ".mpl_fonts",
                )
            via_chrome = first["outline"] == "cff" or extracted is None
    return {
        "latin_recommended": latin,
        "cjk_recommended": candidates[0]["family"] if candidates else None,
        "cjk_recommended_outline": candidates[0]["outline"] if candidates else None,
        "pdf_cjk_via_chromium": via_chrome, "extracted_cjk_font": extracted,
        "font_env": font_env, "cjk_candidates": candidates[:4],
    }


def probe_environment(
    input_dir: Path, work_dir: Path, output_dir: Path, *, check_chromium: bool = True,
) -> dict[str, Any]:
    """Probe contract, `resources.yaml`, packages, CLIs, fonts, and Chromium."""
    root, work = Path(input_dir).resolve(), Path(work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    Path(output_dir).resolve().mkdir(parents=True, exist_ok=True)
    # Read case.json and task markdown safely.
    case_data: dict[str, Any] = {}
    try:
        loaded = json.loads((root / "case.json").read_text("utf-8-sig"))
        case_data = loaded if isinstance(loaded, dict) else {}
    except Exception:
        pass
    prompt = "\n".join(
        (root / name).read_text("utf-8-sig", "replace")
        for name in ("task.md", "prompt.md") if (root / name).is_file()
    )
    # Read environment/resources.yaml without exposing it as material.
    res_info: dict[str, Any] = {"present": False, "parsed": {}}
    yaml_file = root / "environment" / "resources.yaml"
    if yaml_file.is_file():
        yaml_text = yaml_file.read_text("utf-8-sig", "replace")
        try:
            import yaml

            res_info = {"present": True, "parsed": yaml.safe_load(yaml_text) or {}}
        except Exception:
            res_info = {"present": True, "parsed": {"raw": yaml_text[:400]}}
    contract = resolve_contract_aliases(case_data)
    contract["case_id"] = contract["case_id"] or root.name
    materials = [
        {
            "relative_path": rel_path, "ext": full.suffix.lower(),
            "size_bytes": full.stat().st_size,
            "sha256": hashlib.sha256(full.read_bytes()).hexdigest(),
        }
        for full, rel_path in _walk_materials(root)
    ]
    # Recommend PATH_B_SVG_EDIT when revising an input SVG figure.
    has_svg = any(item["ext"] == ".svg" for item in materials)
    edit_re = bool(re.search(r"\b(?:preserve|update|revise|modif)|编辑|保留|修改", prompt, re.I))
    is_edit = "edit" in contract["task_type"].lower() or (has_svg and edit_re)
    tools, fonts, chrome_ok = probe_packages_and_clis(), probe_fonts(work), False
    # Run optional offline Playwright Chromium PDF launch probe.
    if check_chromium and tools["python_packages"].get("playwright"):
        try:
            from playwright.sync_api import sync_playwright

            flags = docker_chromium_args() if sys.platform.startswith("linux") else []
            with sync_playwright() as engine:
                browser = engine.chromium.launch(headless=True, args=flags)
                try:
                    sample = browser.new_page().pdf(width="20mm", height="10mm")
                    chrome_ok = sample.startswith(b"%PDF")
                finally:
                    browser.close()
        except Exception:
            chrome_ok = False
    needs_cjk = (
        "zh" in str(case_data.get("language") or "").lower()
        or _has_cjk(prompt) or _has_cjk([item["relative_path"] for item in materials])
    )
    profile = {
        "case_id": contract["case_id"],
        "recommended_path": "PATH_B_SVG_EDIT" if is_edit else "PATH_A_GENERATE",
        "needs_cjk": needs_cjk, "contract": contract, "materials": materials,
        "resources_yaml": res_info, "python_packages": tools["python_packages"],
        "clis": tools["clis"], "chromium_path": tools["chromium_path"],
        "chromium_ok": chrome_ok, "fonts": fonts,
    }
    _write_json(work / "env_profile.json", profile, sort_keys=True)
    return profile


# --- Tabular parsing, statistics, and group summarization ---

def _round(value: float) -> float:
    """Round floats keeping tiny scientific magnitudes."""
    if not value or not math.isfinite(value):
        return 0.0
    return round(value, 6) if abs(value) >= 1e-3 else float(f"{value:.6g}")


def _t_crit_95(degrees: int) -> float:
    """Return 95% two-sided Student-t critical value (Cornish-Fisher df>15)."""
    if degrees <= 0:
        return 1.959964
    if degrees < len(_T_CRIT_95):
        return _T_CRIT_95[degrees]
    zval = 1.959963984540054
    return (
        zval + (zval ** 3 + zval) / (4 * degrees)
        + (5 * zval ** 5 + 16 * zval ** 3 + 3 * zval) / (96 * degrees ** 2)
        + (3 * zval ** 7 + 19 * zval ** 5 + 17 * zval ** 3 - 15 * zval) / (384 * degrees ** 3)
    )


def _parse_cell(cell: Any, eu_dec: bool) -> tuple[str, float | None, str | None]:
    """Return `(raw_text, float_or_none, missing_kind)` keeping raw tokens."""
    if cell is None or isinstance(cell, bool):
        return ("" if cell is None else str(cell)), None, ("blank" if cell is None else None)
    if isinstance(cell, (int, float)):
        number = float(cell)
        if not math.isfinite(number):
            return str(cell), None, "explicit"
        return (str(cell) if isinstance(cell, int) else f"{number:g}"), number, None
    text = str(cell).strip()
    lower = _SPACE_RE.sub(" ", text).lower()
    if lower in _EXPLICIT_NA or lower in _BLANK_NA:
        return text, None, ("explicit" if lower in _EXPLICIT_NA else "blank")
    if _CENSOR_RE.match(text):
        return text, None, None
    # Fast path handles standard ASCII floats in large tables.
    if _NUM_RE.match(text):
        number = float(text)
        return (text, number, None) if math.isfinite(number) else (text, None, "explicit")
    if eu_dec and (_EU_THOU_RE.match(text) or _EU_DEC_RE.match(text)):
        return text, float(text.replace(".", "").replace(",", ".")), None
    if not eu_dec and _US_THOU_RE.match(text):
        return text, float(text.replace(",", "")), None
    return text, None, None


def _dedup_headers(raw_heads: list[Any]) -> list[str]:
    """Clean whitespace and suffix duplicate headers with `_2`, `_3`."""
    counts, used, output = {}, set(), []
    for index, label in enumerate(raw_heads, 1):
        base = _SPACE_RE.sub(" ", str("" if label is None else label)).strip() or f"col_{index}"
        count = counts.get(base, 0) + 1
        name = base if count == 1 else f"{base}_{count}"
        while name in used:
            count += 1
            name = f"{base}_{count}"
        counts[base] = count
        used.add(name)
        output.append(name)
    return output


def _col_stats(values: list[float], na_count: int) -> dict[str, Any]:
    """Compute parametric, quantile, and positive log-scale CI95 stats."""
    size, ordered = len(values), sorted(values)
    stdev = statistics.stdev(ordered) if size >= 2 else None
    # Inclusive quartiles match NumPy linear percentile interpolation.
    q1_val, med_val, q3_val = (
        statistics.quantiles(ordered, n=4, method="inclusive")
        if size >= 2 else (ordered[0], ordered[0], ordered[0])
    )
    geomean = ci_low = ci_high = None
    if ordered[0] > 0.0:
        logs = [math.log(item) for item in ordered]
        log_mean = statistics.fmean(logs)
        geomean = _round(math.exp(log_mean))
        if size >= 2:
            half = _t_crit_95(size - 1) * (statistics.stdev(logs) / math.sqrt(size))
            ci_low, ci_high = _round(math.exp(log_mean - half)), _round(math.exp(log_mean + half))
    return {
        "n": size, "na_count": na_count, "mean": _round(statistics.fmean(ordered)),
        "sd": _round(stdev) if stdev is not None else None,
        "sem": _round(stdev / math.sqrt(size)) if stdev is not None else None,
        "median": _round(med_val), "q1": _round(q1_val), "q3": _round(q3_val),
        "min": _round(ordered[0]), "max": _round(ordered[-1]),
        "geomean": geomean, "ci95_log_low": ci_low, "ci95_log_high": ci_high,
    }


def _row_spans(numbers: list[int]) -> str:
    """Compress sorted 1-based row numbers into spans (`2-4,7`)."""
    ordered = sorted(set(numbers))
    if not ordered:
        return ""
    spans, start, stop = [], ordered[0], ordered[0]
    for item in ordered[1:]:
        if item != stop + 1:
            spans.append(str(start) if start == stop else f"{start}-{stop}")
            start = item
        stop = item
    spans.append(str(start) if start == stop else f"{start}-{stop}")
    return ",".join(spans)


def _summarize_table(
    headers: list[str], raw_rows: list[list[Any]], row_nums: list[int],
    *, sheet: str | None = None, preview_cap: int = 80,
) -> dict[str, Any]:
    """Parse cells, detect EU decimals, track NAs, and summarize groups."""
    ncols, nrows = len(headers), len(raw_rows)
    eu_flags = []
    # Detect EU decimal commas without mistaking US thousands (`1,200`).
    for col_idx in range(ncols):
        tokens = [
            record[col_idx].strip() for record in raw_rows[:400]
            if col_idx < len(record) and isinstance(record[col_idx], str)
            and record[col_idx].strip()
        ]
        eu_hits = sum(
            bool(_EU_THOU_RE.match(tok) or (_EU_DEC_RE.match(tok) and not _US_THOU_RE.match(tok)))
            for tok in tokens
        )
        us_hits = sum(bool(_US_THOU_RE.match(tok)) for tok in tokens)
        dots = sum(bool("." in tok and _NUM_RE.match(tok)) for tok in tokens)
        eu_flags.append(dots == 0 and eu_hits > 0 and (us_hits == 0 or eu_hits > us_hits * 2))
    text_cols, num_cols = [[] for _ in range(ncols)], [[] for _ in range(ncols)]
    na_counts, expl_na, blank_na, preview = [0] * ncols, [], [], []
    # Single pass parses cells, logs explicit-first NAs, and keeps preview.
    for row_pos, record in enumerate(raw_rows):
        excel_row = row_nums[row_pos]
        line_vals = [] if row_pos < preview_cap else None
        for col_idx in range(ncols):
            cell_val = record[col_idx] if col_idx < len(record) else None
            text, number, miss_kind = _parse_cell(cell_val, eu_flags[col_idx])
            text_cols[col_idx].append("" if miss_kind else text)
            num_cols[col_idx].append(number)
            if miss_kind:
                na_counts[col_idx] += 1
                dest = expl_na if miss_kind == "explicit" else blank_na
                if len(dest) < 160:
                    entry = {
                        "row": excel_row, "column": headers[col_idx],
                        "raw_value": text or "<blank>", "kind": miss_kind,
                    }
                    if sheet is not None:
                        entry["sheet"] = sheet
                    dest.append(entry)
            if line_vals is not None:
                line_vals.append(text)
        if line_vals is not None:
            preview.append({"row": excel_row, "values": line_vals})
    # Compute stats for columns where >= 50% of non-missing cells parse.
    col_stats = {
        name: _col_stats(valid, na_counts[index])
        for index, name in enumerate(headers)
        for valid in ([value for value in num_cols[index] if value is not None],)
        if valid and len(valid) >= max(1, int(0.5 * (nrows - na_counts[index])))
    }
    # Auto-pick 1-2 low-cardinality grouping columns (<= 24 groups).
    slugs = [re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") for name in headers]
    ranked = sorted(
        ((name in col_stats) + (not hint and name not in col_stats), uniq, index)
        for index, name in enumerate(headers)
        for uniq in (len({token for token in text_cols[index] if token}),)
        for hint in (any(part in _GROUP_HINTS for part in slugs[index].split("_")),)
        if nrows >= 2 and slugs[index] not in _ID_HINTS and 2 <= uniq <= 24 and uniq < nrows
        and (name not in col_stats or (hint and uniq <= 12))
    )
    group_cols = [ranked[0][2]] if ranked else []
    for _, _, second in ranked[1:]:
        pairs = {
            (text_cols[group_cols[0]][pos], text_cols[second][pos])
            for pos in range(nrows)
            if text_cols[group_cols[0]][pos] and text_cols[second][pos]
        }
        if 2 <= len(pairs) <= 24:
            group_cols.append(second)
            break
    # Aggregate up to 4 numeric columns keeping exact 1-based source rows.
    summaries = []
    val_cols = [
        index for index, name in enumerate(headers)
        if name in col_stats and index not in group_cols and slugs[index] not in _ID_HINTS
    ][:4]
    for val_idx in (val_cols if group_cols else []):
        buckets: dict[str, list[Any]] = {}
        for pos in range(nrows):
            parts = [text_cols[col_idx][pos] for col_idx in group_cols]
            if all(parts):
                slot = buckets.setdefault(" / ".join(parts), [[], [], 0])
                number = num_cols[val_idx][pos]
                if number is None:
                    slot[2] += 1
                else:
                    slot[0].append(number)
                    slot[1].append(row_nums[pos])
        groups = [
            {
                **_col_stats(vals, miss), "group": label,
                "source_rows": rids[:200], "source_rows_range": _row_spans(rids),
            }
            for label, (vals, rids, miss) in buckets.items() if vals
        ]
        if groups:
            summaries.append({
                "group_by": [headers[col_idx] for col_idx in group_cols],
                "value_column": headers[val_idx], "groups": groups,
            })
    return {
        "headers": headers, "row_count": nrows, "na_cells": (expl_na + blank_na)[:200],
        "eu_decimal_columns": [headers[index] for index, flag in enumerate(eu_flags) if flag],
        "column_stats": col_stats, "group_summaries": summaries, "rows": preview,
    }


def _ingest_delimited(path: Path) -> dict[str, Any]:
    """Decode CSV/TSV, detect delimiter, and summarize table."""
    text, codec = _decode_bytes(path.read_bytes())
    suffix = path.suffix.lower()
    sample = [line for line in text[:8192].splitlines() if line.strip()][:25]
    eu_hint = bool(re.search(r";\s*[+-]?\d+,\d+(?:\s*;|\s*$)", "\n".join(sample)))
    scored = []
    for cand in ("\t", ";", ","):
        try:
            widths = [len(next(csv.reader([line], delimiter=cand))) for line in sample]
        except csv.Error:
            continue
        modal = max(set(widths), key=widths.count) if widths else 0
        if modal >= 2:
            bonus = (0.25 if cand == "\t" and suffix == ".tsv" else 0.0)
            bonus += 0.35 if cand == ";" and eu_hint else 0.0
            ratio = widths.count(modal) / len(widths)
            scored.append((ratio * 10 + min(modal, 20) * 0.05 + bonus, cand))
    delim = max(scored)[1] if scored else ("\t" if suffix == ".tsv" else ",")
    rows_iter = csv.reader(StringIO(text, newline=""), delimiter=delim)
    filled = [
        (num, rec) for num, rec in enumerate(rows_iter, 1) if any(cell.strip() for cell in rec)
    ]
    head, hline = (filled[0][1], filled[0][0]) if filled else ([], 1)
    summary = _summarize_table(
        _dedup_headers(head), [row[1] for row in filled[1:]], [row[0] for row in filled[1:]],
    )
    return {**summary, "encoding": codec, "delimiter": delim, "header_row": hline}


def _soffice_convert(source: Path, target_ext: str, temp_root: Path) -> Path | None:
    """Convert Office files via isolated LibreOffice profile + exit-81 retry."""
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        return None
    prof, home, out_dir = temp_root / f"lo_{os.getpid()}", temp_root / "home", temp_root / "out"
    for folder in (prof, home, out_dir):
        folder.mkdir(parents=True, exist_ok=True)
    # Isolate UserInstallation, HOME, and XDG paths against lock contention.
    env_map = {
        **os.environ, "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "cfg"), "XDG_CACHE_HOME": str(home / "cache"),
    }
    command = [
        binary, f"-env:UserInstallation={prof.resolve().as_uri()}", "--headless",
        "--norestore", "--nolockcheck", "--nodefault", "--convert-to", target_ext,
        "--outdir", str(out_dir), str(source),
    ]
    for attempt in range(2):
        if _run_cmd(command, 60, env_map).returncode == 81 and attempt == 0:
            continue
        output = out_dir / f"{source.stem}.{target_ext}"
        return output if output.is_file() and output.stat().st_size > 0 else None
    return None


def _build_book(items: list[tuple[str, list[list[Any]], list[int], Any]]) -> dict[str, Any]:
    """Skip banners, recover uncached formulas, and flag colliding columns."""
    sheets, col_map = {}, {}
    for name, grid, pre_counts, fsheet in items:
        if not grid:
            sheets[name] = _summarize_table([], [], [], sheet=name)
            continue
        max_width = max(pre_counts[:15], default=1)
        # Skip single-cell title banners when a wider header row follows.
        hdr_rows = (
            index for index, record in enumerate(grid[:15])
            if any(cell is not None and str(cell).strip() != "" for cell in record)
            and not (pre_counts[index] == 1 and max_width >= 2)
        )
        hdr_idx = max(
            hdr_rows,
            key=lambda index: sum(
                isinstance(cell, str) and not _NUM_RE.match(cell.strip()) for cell in grid[index]
            ) * 2 + pre_counts[index] - index * 0.15,
            default=0,
        )
        width = max(
            (
                index + 1 for record in grid[hdr_idx:] for index, cell in enumerate(record)
                if cell is not None and str(cell).strip() != ""
            ),
            default=len(grid[hdr_idx]),
        )
        headers, rows, row_nums = _dedup_headers(grid[hdr_idx][:width]), [], []
        for excel_row, record in enumerate(grid[hdr_idx + 1:], hdr_idx + 2):
            trimmed = list(record[:width])
            # Fall back to raw formula text when cached value is None.
            if fsheet is not None:
                for col_idx, cell in enumerate(trimmed):
                    if cell is None:
                        expr = fsheet.cell(excel_row, col_idx + 1).value
                        if isinstance(expr, str) and expr.startswith("="):
                            trimmed[col_idx] = expr
            if any(cell is not None and str(cell).strip() != "" for cell in trimmed):
                rows.append(trimmed)
                row_nums.append(excel_row)
        sheets[name] = _summarize_table(headers, rows, row_nums, sheet=name, preview_cap=200)
        sheets[name]["header_row"] = hdr_idx + 1
        for col_name in headers:
            col_map.setdefault(col_name, []).append(name)
    colliding = {
        col_name: list(dict.fromkeys(names))
        for col_name, names in col_map.items() if len(set(names)) >= 2
    }
    return {"sheet_names": list(sheets), "colliding_columns": colliding, "sheets": sheets}


def _load_xlsx(path: Path) -> dict[str, Any]:
    """Load XLSX/XLSM, unmerge ranges, and inspect formulas."""
    import openpyxl

    book, fbook, packed = openpyxl.load_workbook(path, data_only=True), None, []
    try:
        for name in book.sheetnames:
            sheet = book[name]
            mrow, mcol = sheet.max_row or 0, sheet.max_column or 0
            if not mrow or not mcol:
                packed.append((name, [], [], None))
                continue
            pre = [
                sum(sheet.cell(row_i, col_i).value is not None for col_i in range(1, mcol + 1))
                for row_i in range(1, min(mrow, 15) + 1)
            ]
            for merged in list(sheet.merged_cells.ranges):
                origin = sheet.cell(merged.min_row, merged.min_col).value
                sheet.unmerge_cells(str(merged))
                for row_i in range(merged.min_row, merged.max_row + 1):
                    for col_i in range(merged.min_col, merged.max_col + 1):
                        sheet.cell(row_i, col_i).value = origin
            grid = [
                list(rec) for rec in sheet.iter_rows(1, mrow, 1, mcol, values_only=True)
            ]
            if fbook is None and any(cell is None for rec in grid[1:] for cell in rec):
                fbook = openpyxl.load_workbook(path, data_only=False)
            packed.append((name, grid, pre, fbook[name] if fbook is not None else None))
        return _build_book(packed)
    finally:
        book.close()
        if fbook is not None:
            fbook.close()


def _ingest_spreadsheet(path: Path) -> dict[str, Any]:
    """Ingest XLSX/XLSM, XLS, and ODS workbooks."""
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        return _load_xlsx(path)
    if suffix == ".xls" and importlib.util.find_spec("xlrd"):
        try:
            import xlrd

            book = xlrd.open_workbook(str(path))
            packed = []
            for name in book.sheet_names():
                sheet = book.sheet_by_name(name)
                grid = [sheet.row_values(index) for index in range(sheet.nrows)]
                pre = [sum(str(cell).strip() != "" for cell in rec) for rec in grid[:15]]
                packed.append((name, grid, pre, None))
            return _build_book(packed)
        except Exception:
            pass
    with tempfile.TemporaryDirectory(prefix="ingest_lo_") as temp_dir:
        conv = _soffice_convert(path, "xlsx", Path(temp_dir))
        if conv is not None:
            return {**_load_xlsx(conv), "converted_via": "soffice"}
    raise RuntimeError(f"Cannot read {suffix}")


# --- PDF rich text, Symbol reconciliation, stitching, and OCR ---

def _fitz_spans(page: Any) -> tuple[str, list[str], set[str]]:
    """Extract PyMuPDF text with `*italic*` markers and Symbol unit pairs."""
    lines, italics, upright_syms, micro = [], [], set(), set()
    note_re = re.compile(r"^(?:note|notes|footnote|abbreviation|source|注|说明)\s*[:：]", re.I)
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line_obj in block.get("lines", []):
            segs: list[tuple[str, bool]] = []
            # Translate Symbol fonts and merge contiguous italic spans.
            for span in line_obj.get("spans", []):
                text = str(span.get("text") or "").translate(_SYM_PUA).translate(_LIG_MAP)
                if not text:
                    continue
                fname = str(span.get("font") or "").lower()
                if "symbol" in fname:
                    text = text.translate(_SYM_ASC)
                flags = int(span.get("flags") or 0)
                ital = bool((flags & 2) or "italic" in fname or "oblique" in fname)
                ital = ital and any(char.isalpha() for char in text)
                if segs and (segs[-1][1] == ital or (segs[-1][1] and not text.strip())):
                    segs[-1] = (segs[-1][0] + text, segs[-1][1])
                else:
                    segs.append((text, ital))
            raw_line = "".join(seg for seg, _ in segs).strip()
            is_note = bool(note_re.match(raw_line))
            built = []
            for seg, ital in segs:
                clean = seg.strip()
                if ital and len(clean) >= 2:
                    lead = seg[: len(seg) - len(seg.lstrip())]
                    built.append(f"{lead}*{clean}*{seg[len(seg.rstrip()):]}")
                    if not is_note:
                        italics.append(clean)
                else:
                    built.append(seg)
                    if not is_note and clean:
                        for tok in re.findall(r"\b[A-Z][A-Z0-9\-]{2,}\b", clean):
                            upright_syms.add(tok)
            ltext = "".join(built).strip()
            if ltext:
                lines.append(ltext)
                for hit in re.finditer(r"(\d+(?:\.\d+)?)\s*[μµ](M|g/mL|L|g|m)\b", ltext):
                    micro.add(f"{hit.group(1)}|{hit.group(2)}")
    dedup_ital = [tok for tok in dict.fromkeys(italics) if tok not in upright_syms]
    return "\n".join(lines), dedup_ital, micro


def _fix_pdf_cell(text: str, micro: set[str], italics: list[str]) -> str:
    """Reconcile Symbol `mM`/`uM -> μM` using page evidence and `*italics*`."""
    def _swap(match: re.Match[str]) -> str:
        pref, char, unit = match.group(1), match.group(2), match.group(3)
        hit = f"{pref.strip()}|{unit}" in micro or (char == "u" and unit in ("M", "g/mL", "L"))
        return f"{pref}μ{unit}" if hit else match.group(0)

    clean = _UNIT_RE.sub(_swap, text.translate(_SYM_PUA).translate(_LIG_MAP))
    if "*" not in clean:
        for phrase in sorted(italics, key=len, reverse=True)[:35]:
            if len(phrase) >= 3 and re.match(r"^[A-Za-z][A-Za-z0-9\- ]+$", phrase):
                pat = rf"(?<![A-Za-z0-9_*]){re.escape(phrase)}(?![A-Za-z0-9_*])"
                clean = re.sub(pat, f"*{phrase}*", clean)
    return clean


def _ingest_pdf(path: Path, *, ocr_dpi: int = 220) -> dict[str, Any]:
    """Extract PDF text, stitched tables, captions, footnotes, and OCR."""
    ptexts, pital, pmicro, fdoc, pcount = [], [], [], None, 0
    try:
        # Prefer PyMuPDF spans; fall back to pdftotext or pypdf.
        if importlib.util.find_spec("fitz"):
            import fitz

            fdoc = fitz.open(str(path))
            pcount = len(fdoc)
            for page in fdoc:
                rich, itals, micro = _fitz_spans(page)
                ptexts.append(rich)
                pital.append(itals)
                pmicro.append(micro)
        elif shutil.which("pdftotext"):
            raw = _run_cmd(["pdftotext", "-enc", "UTF-8", str(path), "-"], 30).stdout
            ptexts = [chunk.strip() for chunk in raw.split("\f") if chunk.strip()]
            pcount = len(ptexts)
        elif importlib.util.find_spec("pypdf"):
            from pypdf import PdfReader

            pages = PdfReader(str(path)).pages
            pcount, ptexts = len(pages), [(pg.extract_text() or "").strip() for pg in pages]

        # Extract tables with pdfplumber; stitch adjacent-page continuations.
        tables: list[dict[str, Any]] = []
        if importlib.util.find_spec("pdfplumber"):
            import pdfplumber

            opts = {"vertical_strategy": "text", "horizontal_strategy": "text", "snap_tolerance": 3}
            with pdfplumber.open(str(path)) as plumber:
                pcount = max(pcount, len(plumber.pages))
                for pnum, page in enumerate(plumber.pages, 1):
                    micro = pmicro[pnum - 1] if pnum <= len(pmicro) else set()
                    itals = pital[pnum - 1] if pnum <= len(pital) else []
                    found = page.find_tables()
                    tmode = not found
                    for tobj in (page.find_tables(table_settings=opts) if tmode else found):
                        rows = [
                            [
                                _fix_pdf_cell(
                                    _SPACE_RE.sub(" ", str(cell or "")).strip(), micro, itals,
                                )
                                for cell in record
                            ]
                            for record in (tobj.extract() or [])
                            if any(str(cell or "").strip() for cell in record)
                        ]
                        if len(rows) < 2:
                            continue
                        _, top, _, bot = tobj.bbox
                        above_box = (0, max(0.0, top - 48), page.width, top)
                        above = page.crop(above_box).extract_text() or ""
                        below_h = min(float(page.height), bot + 72)
                        below = page.crop((0, bot, page.width, below_h)).extract_text() or ""
                        caption = next((
                            _fix_pdf_cell(line.strip(), micro, itals)
                            for line in reversed(above.splitlines())
                            if _CAP_RE.match(line.strip()) or "continued" in line.lower()
                        ), "")
                        # Skip sparse or 2-column prose blocks in text fallback mode.
                        if tmode:
                            filled = [cell for record in rows for cell in record if cell]
                            total = max(sum(len(record) for record in rows), 1)
                            nums = sum(
                                bool(re.match(r"^[+-]?\d|^[<>≤≥]\s*\d", cell)) for cell in filled
                            )
                            low_num = nums / max(len(filled), 1) < 0.25 or len(rows) > 45
                            sparse = (total - len(filled)) / total >= 0.60
                            if len(rows[0]) < 2 or sparse or (not caption and low_num):
                                continue
                        notes = [
                            _fix_pdf_cell(line.strip(), micro, itals)
                            for line in below.splitlines() if _FOOT_RE.match(line.strip())
                        ][:6]
                        heads, body = _dedup_headers(rows[0]), rows[1:]
                        # Stitch adjacent-page continuation tables (headed or headless).
                        if tables and pnum == tables[-1]["end_page"] + 1:
                            prev = tables[-1]
                            has_digit = any(re.search(r"\d", cell) for cell in rows[0])
                            headless = not caption and top < 180 and has_digit
                            cont_cap = bool(re.search(r"cont(?:inued|\.)|续", caption, re.I))
                            is_cont = heads == prev["headers"] or headless or cont_cap
                            if len(heads) == len(prev["headers"]) and is_cont:
                                prev["rows"].extend(body if heads == prev["headers"] else rows)
                                prev["end_page"], prev["row_count"] = pnum, len(prev["rows"])
                                prev["footnotes"].extend(
                                    note for note in notes if note not in prev["footnotes"]
                                )
                                continue
                        tables.append({
                            "table_id": f"T{len(tables) + 1}", "start_page": pnum,
                            "end_page": pnum, "caption": caption, "headers": heads,
                            "row_count": len(body), "rows": body[:200], "footnotes": notes,
                        })

        caps = [
            {"page": num, "text": line.strip()[:180]} for num, txt in enumerate(ptexts, 1)
            for line in txt.splitlines() if _CAP_RE.match(line.strip())
        ][:40]
        lows = [num for num, txt in enumerate(ptexts, 1) if len(_SPACE_RE.sub("", txt)) < 40]
        table_pages: set[int] = set()
        for tbl in tables:
            table_pages.update(range(tbl["start_page"], tbl["end_page"] + 1))
        hybrids: list[tuple[int, int]] = []
        if fdoc is not None:
            for pnum in range(1, pcount + 1):
                if pnum in lows or pnum in table_pages:
                    continue
                try:
                    imgs = fdoc[pnum - 1].get_images(full=True)
                except Exception:
                    imgs = []
                best_xref, best_area = 0, 0
                for info in imgs:
                    xref, img_w, img_h = int(info[0]), int(info[2]), int(info[3])
                    if img_w >= 180 and img_h >= 60 and img_w * img_h > best_area:
                        best_xref, best_area = xref, img_w * img_h
                if best_xref:
                    hybrids.append((pnum, best_xref))
        hybrid_nums = [pnum for pnum, _ in hybrids]
        # Run Tesseract OCR on scanned and hybrid embedded-image pages.
        tess = shutil.which("tesseract")
        if not tess and sys.platform == "win32":
            win_dirs = (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"))
            win_bins = (Path(base) / "Tesseract-OCR/tesseract.exe" for base in win_dirs if base)
            tess = next((str(cand) for cand in win_bins if cand.is_file()), None)
        ocr_pages, rendered = [], 0
        ocr_targets = [(pnum, 0) for pnum in lows[:6]] + hybrids[:4]
        if tess and ocr_targets:
            pppm = shutil.which("pdftoppm")
            with tempfile.TemporaryDirectory(prefix="ingest_ocr_") as tdir:
                for pnum, xref in ocr_targets:
                    img_p = Path(tdir) / f"page_{pnum}.png"
                    try:
                        if xref and fdoc is not None:
                            extracted = fdoc.extract_image(xref)
                            ext_name = str(extracted.get("ext") or "png")
                            img_p = Path(tdir) / f"page_{pnum}_emb.{ext_name}"
                            img_p.write_bytes(extracted["image"])
                        elif fdoc is not None:
                            fdoc[pnum - 1].get_pixmap(dpi=ocr_dpi).save(str(img_p))
                        elif pppm:
                            ppm_cmd = [
                                pppm, "-r", str(ocr_dpi), "-f", str(pnum), "-l", str(pnum),
                                "-png", "-singlefile", str(path), str(img_p.with_suffix("")),
                            ]
                            _run_cmd(ppm_cmd, 30)
                        if img_p.is_file():
                            rendered += 1
                            tess_cmd = [tess, str(img_p), "stdout", "--psm", "6"]
                            text = _run_cmd(tess_cmd, 30).stdout.strip()
                            if text:
                                kind_lbl = "hybrid_image" if xref else "scanned"
                                ocr_pages.append({
                                    "page": pnum, "kind": kind_lbl, "text": text[:3000],
                                })
                    except Exception:
                        continue
        degraded = bool(lows and (not tess or rendered < min(len(lows), 6)))
    finally:
        if fdoc is not None:
            fdoc.close()
    return {
        "page_count": pcount, "tables": tables,
        "page_texts": [{"page": num, "text": txt[:4000]} for num, txt in enumerate(ptexts, 1)],
        "pdf_index": {
            "page_count": pcount, "table_count": len(tables),
            "captions": caps, "low_text_pages": lows,
            "hybrid_image_pages": hybrid_nums,
        },
        "ocr_pages": ocr_pages, "rendered_pages": rendered, "ocr_degraded": degraded,
    }


# --- SVG, DOCX/PPTX, and unified extract_all ---

def _ingest_svg(path: Path) -> dict[str, Any]:
    """Inspect SVG structure safely (XML-comment safe, flags rasters)."""
    text, codec = _decode_bytes(path.read_bytes())
    if importlib.util.find_spec("lxml"):
        from lxml import etree

        parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True)
        root = etree.fromstring(text.encode(), parser=parser)
    else:
        root = ElementTree.fromstring(text)
    samples = {name: [] for name in ("rect", "path", "circle", "ellipse", "polyline", "text")}
    counts, panels, groups, texts, classes, raster = {}, [], [], [], set(), False
    for elem in root.iter():
        if not isinstance(elem.tag, str):
            continue
        local = elem.tag.rsplit("}", 1)[-1].lower()
        counts[local] = counts.get(local, 0) + 1
        elem_id = (elem.attrib.get("id") or "").strip()
        classes.update((elem.attrib.get("class") or "").split())
        if local == "image" or any(
            attr.endswith("href") and "data:image/" in str(val).lower()
            for attr, val in elem.attrib.items()
        ):
            raster = True
        if elem_id:
            if local == "g" and len(groups) < 40:
                groups.append(elem_id)
            if re.search(r"panel|subplot|fig", elem_id, re.I) and len(panels) < 30:
                panels.append(elem_id)
            if local in samples and len(samples[local]) < 12:
                samples[local].append(elem_id)
        if local == "text" and len(texts) < 60:
            label = _SPACE_RE.sub(" ", "".join(elem.itertext())).strip()
            if label:
                texts.append({
                    "id": elem_id, "text": label[:100],
                    "x": elem.attrib.get("x", ""), "y": elem.attrib.get("y", ""),
                })
    attr = root.attrib
    return {
        "encoding": codec, "viewBox": attr.get("viewBox", ""), "width": attr.get("width", ""),
        "height": attr.get("height", ""), "panel_ids": panels, "group_ids": groups,
        "element_counts": counts, "sample_ids": {key: val for key, val in samples.items() if val},
        "text_items": texts, "css_classes": sorted(classes)[:40], "has_embedded_raster": raster,
    }


def _ingest_office(path: Path, suffix: str) -> dict[str, Any]:
    """Extract DOCX (skip tracked deletions) and PPTX text/tables."""
    is_doc = suffix == ".docx"

    def _text(node: Any) -> str:
        parts, stack = [], [node]
        while stack:
            elem = stack.pop()
            local = elem.tag.rsplit("}", 1)[-1] if isinstance(elem.tag, str) else ""
            if not local or (is_doc and local in ("del", "delText")):
                continue
            if local == "t":
                parts.append(elem.text or "")
            elif local in ("tab", "br", "cr"):
                parts.append(" ")
            stack.extend(reversed(list(elem)))
        return _SPACE_RE.sub(" ", "".join(parts)).strip()

    paras, tables = [], []
    with zipfile.ZipFile(path) as archive:
        pat = r"^ppt/slides/slide\d+\.xml$"
        members = ["word/document.xml"] if is_doc else sorted(
            name for name in archive.namelist() if re.match(pat, name)
        )
        for member in members:
            root = ElementTree.fromstring(archive.read(member))
            scope = (
                next((kid for kid in root if kid.tag.endswith("}body")), root)
                if is_doc else list(root.iter())
            )
            lines = [_text(node) for node in scope if node.tag.endswith("}p")]
            lines = [text for text in lines if text]
            if is_doc:
                paras.extend(lines)
            elif lines:
                paras.append(f"[{Path(member).stem}] {' | '.join(lines)[:500]}")
            for tnode in (node for node in scope if node.tag.endswith("}tbl")):
                rows = [
                    [_text(cell) for cell in row if cell.tag.endswith("}tc")]
                    for row in tnode if row.tag.endswith("}tr")
                ]
                if rows:
                    rnums = list(range(2, len(rows) + 1))
                    tables.append(_summarize_table(_dedup_headers(rows[0]), rows[1:], rnums))
    return {"paragraphs": paras[:100], "tables": tables}


def extract_all(
    input_dir: Path, work_dir: Path | None = None, *, ocr_dpi: int = 220,
) -> dict[str, Any]:
    """Ingest all material files under `input_dir` into a lossless ledger."""
    # Compact multi-file dispatch table for secondary text/raster/json items.
    root, sources, errors = Path(input_dir).resolve(), [], 0
    for full, rel_path in _walk_materials(root):
        suffix, blob = full.suffix.lower(), full.read_bytes()
        entry: dict[str, Any] = {
            "relative_path": rel_path, "ext": suffix, "size_bytes": len(blob),
            "sha256": hashlib.sha256(blob).hexdigest(), "kind": "binary", "parse_error": None,
        }
        try:
            if suffix in (".csv", ".tsv"):
                entry.update(kind="table", table=_ingest_delimited(full))
            elif suffix in (".xlsx", ".xlsm", ".xls", ".ods"):
                entry.update(kind="spreadsheet", spreadsheet=_ingest_spreadsheet(full))
            elif suffix == ".pdf":
                entry.update(kind="pdf", pdf=_ingest_pdf(full, ocr_dpi=ocr_dpi))
            elif suffix == ".svg":
                entry.update(kind="svg", svg=_ingest_svg(full))
            elif suffix in (".docx", ".pptx"):
                entry.update(kind=suffix[1:], office=_ingest_office(full, suffix))
            elif suffix == ".json":
                parsed = json.loads(_decode_bytes(blob)[0])
                is_map = isinstance(parsed, dict)
                length = len(parsed) if isinstance(parsed, (dict, list)) else 1
                entry.update(kind="json", json={
                    "top_type": type(parsed).__name__,
                    "top_keys": list(parsed)[:30] if is_map else [], "length": length,
                })
            elif suffix in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"):
                entry["kind"] = "raster"
                if importlib.util.find_spec("PIL"):
                    from PIL import Image

                    with Image.open(full) as image:
                        entry["image"] = {
                            "width": image.width, "height": image.height, "mode": image.mode,
                        }
            elif suffix in (".txt", ".md"):
                entry.update(kind="text", text={"preview": _decode_bytes(blob)[0][:1600]})
        except Exception as exc:
            errors += 1
            entry["parse_error"] = f"{type(exc).__name__}: {exc}"
        sources.append(entry)
    status = (
        "ok" if not errors
        else ("error" if sources and errors == len(sources) else "partial_parse_error")
    )
    ledger = {
        "input_dir": root.as_posix(), "file_count": len(sources),
        "error_count": errors, "parse_status": status, "sources": sources,
    }
    if work_dir is not None:
        _write_json(Path(work_dir).resolve() / "source_ledger.json", ledger)
    return ledger


def _md_table(headers: list[str], rows: list[list[Any]], cell_cap: int, max_rows: int) -> list[str]:
    """Render Markdown table; widen 1-column three-line PDF tables verbatim."""
    if not headers:
        return []
    # Preserve horizontal-rule single-column scientific PDF rows verbatim.
    limit = max(cell_cap, 160) if len(headers) == 1 else cell_cap

    def _clip(value: Any) -> str:
        text = _SPACE_RE.sub(" ", str(value or "")).strip().replace("|", "/")
        return text if len(text) <= limit else text[: max(4, limit - 1)] + "…"

    lines = [
        "| " + " | ".join(_clip(head) for head in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for record in rows[:max_rows]:
        padded = (list(record) + [""] * len(headers))[: len(headers)]
        lines.append("| " + " | ".join(_clip(cell) for cell in padded) + " |")
    return lines + ([f"({len(rows) - max_rows} more rows)"] if len(rows) > max_rows else [])


def _fmt_table(
    label: str, summary: dict[str, Any], cell_cap: int, max_groups: int, prefix: str = "",
) -> list[str]:
    """Render one CSV/XLSX table prioritizing explicit NA cells."""
    def _num(value: Any) -> str:
        if value is None:
            return "-"
        return f"{value:.4g}" if isinstance(value, float) else str(value)

    heads, rcount = summary["headers"], summary["row_count"]
    eu_cols = summary.get("eu_decimal_columns") or []
    eu_note = f" eu={','.join(eu_cols)}" if eu_cols else ""
    output = [f"### {label} ({rcount}r x {len(heads)}c){eu_note}", "COLS: " + ", ".join(heads)]
    stat_cols, na_all = set(summary["column_stats"]), summary["na_cells"]
    shown = [item for item in na_all if item.get("kind") == "explicit"] + [
        item for item in na_all if item.get("kind") != "explicit" and item["column"] in stat_cols
    ]
    if shown:
        tags = [
            f"{prefix}R{item['row']}:{item['column']}={item['raw_value']}"
            for item in shown[:16]
        ]
        more = f" (+{len(shown) - 16})" if len(shown) > 16 else ""
        output.append("NA: " + "; ".join(tags) + more)
    if rcount <= 25 and summary["rows"]:
        matrix = [[item["row"], *item["values"]] for item in summary["rows"]]
        output.extend(_md_table(["row", *heads], matrix, cell_cap, 25))
    elif summary["group_summaries"]:
        cols = ["group", "n", "mean±sd", "geomean [ci95]", "median [q1,q3]", "rows"]
        for block in summary["group_summaries"][:3]:
            output.append(f"GROUP {block['value_column']} BY {'+'.join(block['group_by'])}:")
            md_rows = [
                [
                    group["group"], group["n"], f"{_num(group['mean'])}±{_num(group['sd'])}",
                    "-" if group["geomean"] is None else (
                        f"{_num(group['geomean'])} [{_num(group['ci95_log_low'])}, "
                        f"{_num(group['ci95_log_high'])}]"
                    ),
                    f"{_num(group['median'])} [{_num(group['q1'])}, {_num(group['q3'])}]",
                    group["source_rows_range"],
                ]
                for group in block["groups"][:max_groups]
            ]
            output.extend(_md_table(cols, md_rows, cell_cap, max_groups))
    elif summary["column_stats"]:
        stat_rows = [
            [
                name, stats["n"], stats["na_count"], f"{_num(stats['mean'])}±{_num(stats['sd'])}",
                f"{_num(stats['median'])} [{_num(stats['q1'])},{_num(stats['q3'])}]",
                f"{_num(stats['min'])}..{_num(stats['max'])}",
            ]
            for name, stats in list(summary["column_stats"].items())[:12]
        ]
        cols = ["column", "n", "na", "mean±sd", "median [q1,q3]", "range"]
        output.extend(_md_table(cols, stat_rows, cell_cap, 12))
    return output


def format_compact_stdout(
    env_profile: dict[str, Any], ledger: dict[str, Any], max_bytes: int = 6144,
) -> str:
    """Format actionable environment and source facts within `max_bytes`."""
    contract, fonts = env_profile.get("contract") or {}, env_profile.get("fonts") or {}
    head = [
        f"CASE: {env_profile.get('case_id', '')} | PATH: {env_profile.get('recommended_path')} | "
        f"STATUS: {ledger['parse_status']} | CJK: {bool(env_profile.get('needs_cjk'))} | "
        f"CHROMIUM: {bool(env_profile.get('chromium_ok'))}",
        f"FONTS: latin={fonts.get('latin_recommended')} | cjk={fonts.get('cjk_recommended')} "
        f"({fonts.get('cjk_recommended_outline')}) | "
        f"pdf_cjk_via_chromium={bool(fonts.get('pdf_cjk_via_chromium'))}",
        "REQUIRED: " + (", ".join(contract.get("required_files") or []) or "none"),
    ]
    if contract.get("optional_files"):
        head.append("OPTIONAL: " + ", ".join(contract["optional_files"]))
    if contract.get("expected_result_keys"):
        head.append("RESULT_KEYS: " + ", ".join(contract["expected_result_keys"]))

    rendered = ""
    for cell_cap, max_groups, max_text, max_rows in (
        (48, 24, 700, 120), (30, 12, 320, 45), (18, 6, 120, 18),
    ):
        lines = list(head)
        for item in ledger["sources"]:
            rel_path, kind = item["relative_path"], item["kind"]
            if item.get("parse_error"):
                lines.append(f"## {rel_path} [PARSE_ERROR: {item['parse_error']}]")
            elif kind == "table":
                lines.extend(_fmt_table(rel_path, item["table"], cell_cap, max_groups))
            elif kind == "spreadsheet":
                book = item["spreadsheet"]
                lines.append(f"## {rel_path} sheets={','.join(book['sheet_names'])}")
                if book["colliding_columns"]:
                    lines.append("COLLIDING_COLUMNS: " + "; ".join(
                        f"{col}->{','.join(names)}"
                        for col, names in book["colliding_columns"].items()
                    ))
                for sname, summary in book["sheets"].items():
                    title = f"{rel_path}!{sname}"
                    lines.extend(_fmt_table(title, summary, cell_cap, max_groups, f"{sname}!"))
            elif kind == "pdf":
                info = item["pdf"]
                lines.append(
                    f"## {rel_path} ({info['page_count']}p, {len(info['tables'])} tables, "
                    f"ocr_degraded={info['ocr_degraded']})"
                )
                for table in info["tables"]:
                    pages = (
                        f"p{table['start_page']}" if table["start_page"] == table["end_page"]
                        else f"p{table['start_page']}-{table['end_page']}"
                    )
                    cap_txt = f" {table['caption']}" if table["caption"] else ""
                    tid, rcnt = table["table_id"], table["row_count"]
                    lines.append(f"### {tid} ({pages}, {rcnt}r){cap_txt}")
                    lines.extend(_md_table(table["headers"], table["rows"], cell_cap, max_rows))
                    lines.extend(f"FN: {note[:max_text]}" for note in table["footnotes"][:4])
                caps = info["pdf_index"]["captions"]
                if caps:
                    lines.append("CAPTIONS: " + "; ".join(
                        f"p{entry['page']}:{entry['text'][:68]}" for entry in caps[:10]
                    ))
                ocr_cap = max(max_text, 900)
                lines.extend(
                    f"OCR p{entry['page']} ({entry.get('kind', 'ocr')}):\n{entry['text'][:ocr_cap]}"
                    for entry in info["ocr_pages"][:4]
                )
                if not info["tables"] and info["page_texts"]:
                    lines.append(f"TEXT p1: {info['page_texts'][0]['text'][:max_text]}")
            elif kind == "svg":
                info = item["svg"]
                flag = " [EMBEDDED_RASTER]" if info["has_embedded_raster"] else ""
                lines.append(
                    f"## {rel_path} viewBox={info['viewBox']} "
                    f"size={info['width']}x{info['height']}{flag}"
                )
                if info["panel_ids"]:
                    lines.append("PANELS: " + ", ".join(info["panel_ids"][:12]))
                if info["sample_ids"]:
                    items = [
                        f"{tag}:{','.join(ids[:6])}" for tag, ids in info["sample_ids"].items()
                    ]
                    lines.append("IDS: " + "; ".join(items))
                if info["text_items"]:
                    items = [
                        f"{row['id'] or 't'}={row['text'][:28]}"
                        for row in info["text_items"][:12]
                    ]
                    lines.append("TEXTS: " + " | ".join(items))
            elif kind in ("docx", "pptx"):
                off = item["office"]
                lines.append(f"## {rel_path} ({len(off['paragraphs'])}p, {len(off['tables'])}t)")
                lines.extend("  " + para[:max_text] for para in off["paragraphs"][:5])
                for index, summary in enumerate(off["tables"], 1):
                    lines.extend(_fmt_table(f"{rel_path}#T{index}", summary, cell_cap, max_groups))
            elif kind == "json":
                info = item["json"]
                ktext = ",".join(info["top_keys"])
                lines.append(f"## {rel_path} json({info['top_type']},{info['length']}) {ktext}")
            elif kind == "raster" and item.get("image"):
                img = item["image"]
                lines.append(f"## {rel_path} raster {img['width']}x{img['height']} {img['mode']}")
            elif kind == "text":
                lines.append(f"## {rel_path}: {item['text']['preview'][:max_text]}")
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
    source_file, sheet_name, heads, num_cols, group_by = "", None, [], [], []
    for item in ledger["sources"]:
        if item["kind"] == "table":
            table, source_file = item["table"], item["relative_path"]
        elif item["kind"] == "spreadsheet" and item["spreadsheet"]["sheets"]:
            sheet_name = next(iter(item["spreadsheet"]["sheets"]))
            table, source_file = item["spreadsheet"]["sheets"][sheet_name], item["relative_path"]
        elif item["kind"] == "pdf" and item["pdf"]["tables"]:
            source_file, heads = item["relative_path"], item["pdf"]["tables"][0]["headers"]
            break
        else:
            continue
        heads, num_cols = table["headers"], list(table["column_stats"])
        group_by = table["group_summaries"][0]["group_by"] if table["group_summaries"] else []
        break
    fonts, reqs = env_profile["fonts"], env_profile["contract"]["required_files"]
    x_col = group_by[0] if group_by else (heads[0] if heads else "")
    cjk_fam = fonts["cjk_recommended"] if env_profile["needs_cjk"] else None
    family = cjk_fam or fonts["latin_recommended"] or "DejaVu Sans"
    draft = {
        "case_id": env_profile["case_id"], "status": "draft",
        "recommended_path": env_profile["recommended_path"], "source_file": source_file,
        "sheet": sheet_name,
        "chart_type": "grouped_bar" if len(group_by) >= 2 else "bar_with_points",
        "x_column": x_col,
        "y_columns": [name for name in num_cols if name != x_col][:2] or heads[1:2],
        "group_by": group_by, "font_family": family,
        "pdf_cjk_via_chromium": bool(fonts["pdf_cjk_via_chromium"]),
        "primary_output": next((name for name in reqs if name != "result.json"), "figure.svg"),
    }
    dest = Path(out_path)
    _write_json(dest, draft)
    return dest


def main(argv: list[str] | None = None) -> int:
    """CLI entry point combining environment probe and source ingestion."""
    parser = argparse.ArgumentParser(description="Unified probe and source ingestion CLI.")
    for flag in ("--input-dir", "--work-dir", "--output-dir"):
        parser.add_argument(flag, required=True)
    for flag in ("--init-skeleton", "--no-chromium", "--json"):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--emit-draft", default="")
    parser.add_argument("--max-stdout-bytes", type=int, default=6144)
    parser.add_argument("--ocr-dpi", type=int, default=220)
    args = parser.parse_args(argv)
    in_dir, work_dir, out_dir = Path(args.input_dir), Path(args.work_dir), Path(args.output_dir)
    profile = probe_environment(in_dir, work_dir, out_dir, check_chromium=not args.no_chromium)
    if args.init_skeleton:
        init_result_skeleton(profile["contract"], out_dir)
    ledger = extract_all(in_dir, work_dir, ocr_dpi=args.ocr_dpi)
    # Refresh env_profile.json once extracted sources confirm CJK and status.
    profile["needs_cjk"] = profile["needs_cjk"] or _has_cjk(ledger["sources"])
    # Collapse long verbose helper imports/defaults cleanly in main.
    work_root = work_dir.resolve()
    env_file = work_root / "env_profile.json"
    ledger_path = (work_root / "source_ledger.json").as_posix()
    profile.update(parse_status=ledger["parse_status"], ledger_path=ledger_path)
    _write_json(env_file, profile, sort_keys=True)
    draft = (
        emit_draft_spec(profile, ledger, Path(args.emit_draft)).resolve().as_posix()
        if args.emit_draft else None
    )
    if args.json:
        summary = {
            "case_id": profile["case_id"], "recommended_path": profile["recommended_path"],
            "parse_status": ledger["parse_status"], "needs_cjk": profile["needs_cjk"],
            "file_count": ledger["file_count"], "error_count": ledger["error_count"],
            "env_profile_path": env_file.as_posix(), "ledger_path": ledger_path,
            "draft_spec_path": draft,
        }
        sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(format_compact_stdout(profile, ledger, max_bytes=args.max_stdout_bytes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
