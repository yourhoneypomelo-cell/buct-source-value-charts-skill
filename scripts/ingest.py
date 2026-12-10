"""Unified contract, environment, font, and scientific source ingestion CLI.

Zero-Chromium default probe and extractor for CSV/TSV, XLSX/XLS/ODS, JSON
tables/workorders, PDF (Symbol units, multi-caption index, OCR, per-PDF page
texts/PNGs), DOCX/PPTX (tables, charts, notes), and SVG into compact stdout.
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
        try:
            _pipe.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

_ROOT_SKIP = frozenset(("case.json", "task.md", "prompt.md"))
_SCAN_SUBDIRS = ("materials", "artifacts", "data", "sources")
_PKGS_SUMMARY = ("scipy", "pandas", "openpyxl", "fitz", "pptx", "docx", "fontTools")
_PY_PKGS = (
    "matplotlib numpy pandas scipy seaborn statsmodels PIL lxml fitz pdfplumber "
    "pypdf openpyxl xlrd pptx docx playwright fontTools pytesseract yaml"
).split()
_CLI_BINS = (
    "pdftotext pdfinfo pdftoppm tesseract fc-list rsvg-convert inkscape "
    "soffice libreoffice chromium google-chrome"
).split()
_CONTRACT_META = frozenset((
    "expected_outputs notes description schema_version format title type "
    "additionalproperties $schema comments required_files optional_files "
    "deliverables outputs expected_files properties required result_schema "
    "result_json constraints required_outputs optional_outputs optional "
    "required_result_keys result_keys result_template schema files artifacts "
    "required_fields result"
).split())
_INLINE_SKIP = _CONTRACT_META | frozenset("output_contract grading rubric scoring checks metadata".split())
_FILE_REC_KEYS = frozenset("file filename path required optional format description type mime".split())
_REQ_KEYS = ("required_files", "required_outputs", "expected_outputs", "expected_files", "deliverables", "outputs")
_OPT_KEYS = ("optional_files", "optional_outputs", "optional")
_JSON_TYPES = frozenset("string integer number boolean array object null".split())
_EXPLICIT_NA = frozenset(
    "na n/a nan nr n.r. nd n.d. blq bql null missing unreported #n/a #value! #ref! #div/0! 未报告 未检出 缺失".split()
    + ["sd nr", "not reported", "not detected"]
)
_BLANK_NA = frozenset(("none", "-", "--", "—", "–", ""))
_SAMPLE_ID_HINTS = frozenset(
    "sample sample_id sampleid subject subject_id subjectid patient patient_id "
    "patientid animal animal_id animalid donor donor_id donorid specimen "
    "specimen_id specimenid bio_rep biological_replicate".split()
)
_ID_HINTS = _SAMPLE_ID_HINTS | frozenset(
    "id row row_id index idx replicate rep tech_rep well record_id note notes comment remark unit units flag status".split()
)
_GROUP_HINTS = frozenset(
    "group arm cohort treatment condition genotype strain species tissue cell marker gene "
    "analyte dose conc time hour day week stage series pathway compound drug station period panel".split()
)
_T_CRIT_95 = (0.0, 12.7062, 4.3027, 3.1824, 2.7764, 2.5706, 2.4469, 2.3646, 2.3060, 2.2622, 2.2281, 2.2010, 2.1788, 2.1604, 2.1448, 2.1314)
_SPACE_RE = re.compile(r"\s+")
_BEZIER_RE = re.compile(r"[CcQqSsTt]")
_ITALIC_STYLE_RE = re.compile(r"font-style\s*:\s*(?:italic|oblique)", re.I)
_EXT_RE = re.compile(r"\.(?:svg|pdf|png|jpe?g|tiff?|pptx?|docx?|xlsx?|csv|tsv|json|txt)$", re.I)
_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_US_THOU_RE = re.compile(r"^[+-]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?$")
_EU_NUM_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+),\d+$")
_CENSOR_RE = re.compile(r"^(?:[<>≤≥]=?\s*\d|n\.?s\.?$|bdl$|lod$)", re.I)
_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?\s*)([mu])(M|g/mL|L|g|m)\b")
_CAP_RE = re.compile(r"^(?:Table|Figure|Fig\.?|Supplementary|表|图)\s*S?\d+", re.I)
_PDF_CAP_RE = re.compile(r"^\s*(?:(?:(?i:Table|Figure|Fig\.?|Supplementary)|[表图]|续表)\s*S?\d+(?!\s+[a-z]{2,}\b)[\s.(:：—–-]|\d+\.\s+[A-Z][a-z]{2,})")
_PDF_BIB_RE = re.compile(r"^\s*\d+\.\s+[A-Z][A-Za-z-]+\s+[A-Z]{1,3}[.,]")
_FOOT_RE = re.compile(r"^(?:Notes?|Abbrev|Data\s+are|Values\s+are|[*†‡§#]|注[：:])", re.I)
_OFFICE_STAT_RE = re.compile(
    r"log-?rank|median\s+os|overall\s+hr|i\^?2|i²|auc\b|p\s*[=<>≤≥]|ci\b|lod\b|footnote|note[s:]|forbidden|required|must|never|italic|heterogeneit|table\s*\d", re.I,
)
_CJK_LABEL_REQ_RE = re.compile(r"中文图|中文标签|中文轴标签|中文标题|中文注释|中文图例|中英双语|chinese\s+(?:labels?|titles?|annotations?|captions?|legends?)", re.I)
_SYM_PUA = str.maketrans("\uf06d\uf0b1\uf0b4\uf0a3\uf0b3\uf061\uf062\uf067\uf064\uf044", "μ±×≤≥αβγδΔ")
_SYM_ASC = str.maketrans("mabgdD\xa3\xb3\xb4\xb0", "μαβγδΔ≤≥×°")
_LIG_MAP = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi"})


def _write_json(path: Path, data: Any, *, sort_keys: bool = False) -> None:
    """Atomically write UTF-8 LF JSON via a sibling temp file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_bytes((json.dumps(data, ensure_ascii=False, indent=2, sort_keys=sort_keys) + "\n").encode("utf-8"))
    os.replace(temp, path)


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


def _read_json(path: Path | str, default: Any = None) -> Any:
    """Read and decode a JSON file safely, returning `default` on failure."""
    try:
        target = Path(path)
        return json.loads(_decode_bytes(target.read_bytes())[0]) if target.is_file() else default
    except Exception:
        return default


def _has_cjk(value: Any) -> bool:
    """Return True if a string or container holds Han ideographs."""
    if isinstance(value, str):
        return any("\u4e00" <= char <= "\u9fff" for char in value)
    if isinstance(value, dict):
        return any(_has_cjk(key) or _has_cjk(val) for key, val in value.items())
    return isinstance(value, list) and any(_has_cjk(item) for item in value)


def _sources_have_cjk(sources):
    """Return True if any supplied material content contains Han ideographs."""
    fields = ("relative_path", "table", "spreadsheet", "pdf", "svg", "office", "json", "text")
    return any(isinstance(item, dict) and any(field in item and _has_cjk(item[field]) for field in fields) for item in sources)


def _xml_tag(node):
    """Return local XML tag name stripped of Clark namespace braces."""
    tag = getattr(node, "tag", None)
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _xml_child(parent, *tags):
    """Return first direct XML child whose local tag is in `tags`."""
    return next((child for child in parent if _xml_tag(child) in tags), None)


def _header_slug(label):
    """Normalize header name (including camelCase like SampleID) to snake_case."""
    return re.sub(r"[^a-z0-9]+", "_", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(label or "")).lower()).strip("_")


def _safe_stem(raw_stem):
    """Sanitize a filename stem for safe deterministic artifact paths."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw_stem or "")).strip("._-") or "pdf"


def _walk_materials(input_dir: Path) -> list[tuple[Path, str]]:
    """Scan input root plus materials/artifacts/data/sources, skipping environment/."""
    root, seen = input_dir.resolve(), {}

    def _collect(base, prefix):
        if not base.is_dir():
            return
        for full in base.rglob("*"):
            if not full.is_file():
                continue
            parts = prefix + full.relative_to(base).parts
            if not parts or parts[0].lower() == "environment" or any(part.startswith(".") or part == "__pycache__" for part in parts):
                continue
            if len(parts) > 1 or parts[0].lower() not in _ROOT_SKIP:
                seen.setdefault("/".join(parts), full)

    _collect(root, ())
    for sub_name in _SCAN_SUBDIRS:
        if (root / sub_name).is_dir():
            _collect(root / sub_name, (sub_name,))
    return sorted(((path, rel) for rel, path in seen.items()), key=lambda pair: pair[1])


def _run_cmd(command, timeout=20, env_map=None):
    """Run a subprocess capturing UTF-8 text safely."""
    return subprocess.run(command, env=env_map, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False)


def _norm_type(spec):
    """Normalize JSON-Schema dicts, pipe-enums (`svg|png`), or literals."""
    if isinstance(spec, dict):
        return dict(spec) if any(kname in spec for kname in ("type", "enum", "const", "default", "items")) else {"type": "object"}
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


def contract_fields(case_raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Extract normalized result.json field schemas from JSON-Schema or template contracts."""
    if not isinstance(case_raw, dict):
        return {}
    contract = case_raw.get("output_contract") if isinstance(case_raw.get("output_contract"), dict) else {}
    for cand in (contract.get("result_schema"), contract.get("result_json"), case_raw.get("result_schema"), contract):
        if isinstance(cand, dict) and isinstance(cand.get("properties"), dict):
            return {str(field).strip(): _norm_type(spec) for field, spec in cand["properties"].items() if str(field).strip()}
    meta_markers = {"properties", "required_fields", "required_result_keys"}
    for cand in (contract.get("result_json"), contract.get("result_template"), contract.get("result"), case_raw.get("result_template")):
        if isinstance(cand, dict) and cand and not (meta_markers & set(cand.keys())):
            return {str(field).strip(): _norm_type(val) for field, val in cand.items() if str(field).strip() and str(field).strip().lower() not in _CONTRACT_META}
    return {str(field).strip(): _norm_type(val) for field, val in contract.items() if str(field).strip() and str(field).strip().lower() not in _CONTRACT_META} if contract else {}


def resolve_contract_aliases(case_data: dict[str, Any]) -> dict[str, Any]:
    """Resolve `case.json` schema variants into normalized deliverables and result keys."""
    data = case_data if isinstance(case_data, dict) else {}
    raw_out = data.get("output_contract")
    contract = raw_out if isinstance(raw_out, dict) else {}
    required, optional = [], []

    def _add(node, is_opt=False):
        if isinstance(node, str):
            norm = re.sub(r"^(?:\./|/?app/output/|/?output/)+", "", node.strip().replace("\\", "/")).lstrip("/")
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
        if not required:
            _add([entry for entry in (contract.get("required") or []) if isinstance(entry, str) and ("/" in entry or _EXT_RE.search(entry))])
    optional = [item for item in optional if item not in required]
    if "result.json" not in required and "result.json" not in optional:
        required.append("result.json")

    excluded = [str(key) for key in contract if str(key).lower() in _CONTRACT_META]
    types = contract_fields(data)
    sub_schema, rschema, res_json = contract.get("result_schema"), data.get("result_schema"), contract.get("result_json")
    if isinstance(res_json, dict):
        excluded.extend(str(key) for key in res_json if str(key).lower() in _CONTRACT_META)
    raw_keys = (
        contract.get("required_result_keys") or contract.get("result_keys")
        or (sub_schema.get("required") if isinstance(sub_schema, dict) else None)
        or (res_json.get("required") if isinstance(res_json, dict) else None)
        or (rschema.get("required") if isinstance(rschema, dict) else None)
        or data.get("required_result_keys")
        or [item for item in (contract.get("required") or []) if isinstance(item, str) and not _EXT_RE.search(item) and "/" not in item]
    )
    listed = [str(item).strip() for item in raw_keys if str(item).strip() and str(item).strip().lower() not in _CONTRACT_META] if isinstance(raw_keys, list) else []
    exp_keys = list(dict.fromkeys(listed + list(types)))
    return {
        "case_id": str(data.get("case_id") or "").strip(), "task_type": str(data.get("task_type") or data.get("mode") or "").strip(),
        "required_files": required, "optional_files": optional, "all_expected_files": list(dict.fromkeys(required + optional)),
        "expected_result_keys": exp_keys, "expected_result_types": types, "schema_meta_excluded": sorted(set(excluded)),
    }


def init_result_skeleton(case_contract: dict[str, Any], output_dir: Path) -> Path:
    """Write schema-typed starter `output_dir/result.json` (`in_progress`)."""
    dest, prior = Path(output_dir) / "result.json", _read_json(Path(output_dir) / "result.json", {})
    if isinstance(prior, dict) and prior.get("case_status") == "complete":
        return dest
    info = case_contract.get("contract", case_contract) if isinstance(case_contract, dict) else {}
    type_map = info.get("expected_result_types") if isinstance(info.get("expected_result_types"), dict) else {}
    blanks = {"object": {}, "array": [], "string": "", "integer": 0, "number": 0.0, "boolean": False, "null": None}
    defaults, body = {"case_id": str(info.get("case_id") or ""), "case_status": "in_progress"}, {}
    for field in dict.fromkeys(["case_id", "case_status", *(info.get("expected_result_keys") or [])]):
        spec = _norm_type(type_map[field]) if field in type_map else {}
        choices = spec.get("enum")
        if "const" in spec or "default" in spec:
            body[field] = spec.get("const", spec.get("default"))
        elif isinstance(choices, list) and choices:
            fallback = next((item for item in (("in_progress", "partial") if "status" in field else ()) if item in choices), choices[0])
            body[field] = defaults[field] if defaults.get(field) in choices else fallback
        else:
            kind = spec.get("type")
            empty = blanks.get(str((kind[0] if isinstance(kind, list) and kind else kind) or "string").lower(), "")
            body[field] = defaults[field] if (field in defaults and isinstance(defaults[field], type(empty))) else empty
    _write_json(dest, body)
    return dest


def docker_chromium_args() -> list[str]:
    """Return headless Chromium flags required inside Linux containers."""
    return ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--font-render-hinting=none"]


def probe_packages_and_clis() -> dict[str, Any]:
    """Probe Python modules via `find_spec` (zero heavy imports) and CLIs."""
    pkgs = {name: bool(importlib.util.find_spec(name)) for name in _PY_PKGS}
    clis = {name: (shutil.which(name) is not None) for name in _CLI_BINS}
    chrome = shutil.which("chromium") or shutil.which("google-chrome")
    if not chrome:
        local = os.environ.get("LOCALAPPDATA", "")
        roots = (os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), "/root/.cache/ms-playwright", str(Path.home() / ".cache/ms-playwright"), f"{local}/ms-playwright" if local else "")
        pats = ("chromium*/chrome-linux*/chrome", "chromium*/chrome-linux*/headless_shell", "chromium*/chrome-win*/chrome.exe")
        chrome = next((str(match) for root in roots if root and Path(root).is_dir() for pattern in pats for match in sorted(Path(root).glob(pattern), reverse=True) if match.is_file()), None)
    return {"python_packages": pkgs, "clis": clis, "chromium_path": chrome}


def extract_ttc_face_for_mpl(ttc_path: str, face_index: int, out_dir: Path) -> tuple[str | None, str | None]:
    """Extract one `.ttc` subfont lazily via `TTFont(fontNumber=slot, lazy=True)`."""
    temp_file = None
    try:
        source, slot, dest_dir = Path(ttc_path), int(face_index), Path(out_dir)
        if not source.is_file() or slot < 0:
            return None, None
        from fontTools.ttLib import TTFont

        with TTFont(str(source), fontNumber=slot, lazy=True) as face:
            kind = "cff" if ("CFF " in face or "CFF2" in face) else "glyf"
            target = dest_dir / f"{source.stem}_face{slot}.{'otf' if kind == 'cff' else 'ttf'}"
            face.recalcTimestamp = False
            dest_dir.mkdir(parents=True, exist_ok=True)
            fdesc, temp_file = tempfile.mkstemp(dir=str(dest_dir), suffix=".tmp")
            os.close(fdesc)
            face.save(temp_file)
        os.replace(temp_file, target)
        return target.resolve().as_posix(), kind
    except Exception:
        if temp_file and os.path.exists(temp_file):
            os.unlink(temp_file)
        return None, None


def _font_outline(font_path, face_index):
    """Return `(outline, best_face_index, is_ttc)` lazily via fontTools."""
    is_ttc = Path(font_path).suffix.lower() in (".ttc", ".otc")
    try:
        from fontTools.ttLib import TTCollection, TTFont

        if not is_ttc:
            with TTFont(font_path, lazy=True) as font:
                return ("cff" if ("CFF " in font or "CFF2" in font or "fvar" in font) else "glyf"), 0, False
        coll = TTCollection(font_path, lazy=True)
        try:
            slots = [face_index] if (face_index is not None and 0 <= face_index < len(coll.fonts)) else range(len(coll.fonts))
            _, kind, best = max(
                (
                    (("CFF " not in face and "CFF2" not in face) * 2 + bool(re.search(r"\bsc\b|hans|yahei|hei", " ".join(str(rec.toUnicode()) for rec in face["name"].names if rec.nameID in (1, 4)), re.I)) * 2),
                    "cff" if ("CFF " in face or "CFF2" in face) else "glyf", slot,
                )
                for slot in slots for face in (coll.fonts[slot],)
            )
            return kind, best, True
        finally:
            coll.close()
    except Exception:
        return "unknown", face_index or 0, is_ttc


def probe_fonts(work_dir: Path) -> dict[str, Any]:
    """Detect Latin/CJK fonts, inspect `.ttc` outlines, and configure Linux fontconfig."""
    work, font_env, candidates, latin = Path(work_dir), {}, [], "DejaVu Sans"
    work.mkdir(parents=True, exist_ok=True)
    is_linux = sys.platform.startswith("linux")
    if is_linux:
        for folder in (".fonts", ".mpl_fonts", ".fc-cache"):
            (work / folder).mkdir(exist_ok=True)
        conf = work / ".fonts.conf"
        conf.write_text(
            '<?xml version="1.0"?><fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf'
            f"</include><cachedir>{(work / '.fc-cache').resolve().as_posix()}</cachedir>"
            f"<dir>{(work / '.fonts').resolve().as_posix()}</dir><dir>{(work / '.mpl_fonts').resolve().as_posix()}</dir></fontconfig>\n", "utf-8",
        )
        font_env["FONTCONFIG_FILE"] = conf.resolve().as_posix()

    if shutil.which("fc-list"):
        env_map = {**os.environ, **font_env}
        fams = _run_cmd(["fc-list", "-f", "%{family}\n"], 8, env_map).stdout
        latin = next((name for name in ("Arial", "Liberation Sans", "DejaVu Sans", "Helvetica") if re.search(rf"(?mi)\b{name}\b", fams)), latin)
        seen = set()
        for line in _run_cmd(["fc-list", ":lang=zh", "-f", "%{file}\t%{family}\t%{index}\n"], 8, env_map).stdout.splitlines():
            parts = line.split("\t")
            family = parts[1].split(",")[0].strip() if len(parts) > 1 else ""
            if family and family not in seen and Path(parts[0]).is_file():
                seen.add(family)
                slot = int(parts[2]) if len(parts) > 2 and parts[2].strip().isdigit() else None
                outline, best_idx, is_ttc = _font_outline(parts[0], slot)
                candidates.append({"family": family, "path": parts[0], "outline": outline, "face_index": best_idx, "is_ttc": is_ttc})
                if len(candidates) >= 8:
                    break
    else:
        win_pairs = (("WINDIR", "Fonts"), ("LOCALAPPDATA", "Microsoft/Windows/Fonts"))
        roots = [Path(os.environ[var]) / sub for var, sub in win_pairs if os.environ.get(var)] if sys.platform == "win32" else [Path("/System/Library/Fonts"), Path("/Library/Fonts")]
        latin = next((fam for fam, fname in (("Arial", "arial.ttf"), ("DejaVu Sans", "DejaVuSans.ttf")) if any((root / fname).is_file() for root in roots)), latin)
        for family, fname in (("Noto Sans SC", "NotoSansSC-Regular.ttf"), ("Noto Sans CJK SC", "NotoSansCJK-Regular.ttc"), ("Source Han Sans SC", "SourceHanSansSC-Regular.otf"), ("Microsoft YaHei", "msyh.ttc"), ("SimHei", "simhei.ttf"), ("PingFang SC", "PingFang.ttc")):
            match = next((root / fname for root in roots if (root / fname).is_file()), None)
            if match:
                outline, best_idx, is_ttc = _font_outline(str(match), None)
                candidates.append({"family": family, "path": str(match), "outline": outline, "face_index": best_idx, "is_ttc": is_ttc})

    pref_idx = {name: idx for idx, name in enumerate(("wenquanyi micro hei", "wenquanyi zen hei", "noto sans cjk sc", "noto sans sc", "source han sans sc", "microsoft yahei", "simhei", "pingfang sc"))}
    candidates.sort(key=lambda item: (item["outline"] != "glyf", pref_idx.get(item["family"].lower(), 99), item["face_index"] != 0))
    extracted, via_chrome = None, False
    if candidates and is_linux:
        first = candidates[0]
        is_linux_cff = first["outline"] == "cff"
        if is_linux_cff or (first["is_ttc"] and first["face_index"] > 0):
            if first["is_ttc"]:
                extracted, _ = extract_ttc_face_for_mpl(first["path"], first["face_index"], work / ".mpl_fonts")
            via_chrome = is_linux_cff
    return {
        "latin_recommended": latin, "cjk_recommended": candidates[0]["family"] if candidates else None,
        "cjk_recommended_outline": candidates[0]["outline"] if candidates else None,
        "pdf_cjk_via_chromium": via_chrome, "extracted_cjk_font": extracted,
        "fontconfig_file": font_env.get("FONTCONFIG_FILE"), "font_env": font_env, "cjk_candidates": candidates[:4],
    }


def probe_environment(input_dir: Path, work_dir: Path, output_dir: Path, *, check_chromium: bool = False) -> dict[str, Any]:
    """Probe contract, workorder, `resources.yaml`, packages, CLIs, and fonts."""
    root, work = Path(input_dir).resolve(), Path(work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    Path(output_dir).resolve().mkdir(parents=True, exist_ok=True)
    raw_case = _read_json(root / "case.json", {})
    case_data = raw_case if isinstance(raw_case, dict) else {}
    prompt = "\n".join((root / name).read_text("utf-8-sig", "replace") for name in ("task.md", "prompt.md") if (root / name).is_file())
    res_info, yaml_file = {"present": False, "parsed": {}}, root / "environment" / "resources.yaml"
    if yaml_file.is_file():
        yaml_text = yaml_file.read_text("utf-8-sig", "replace")
        try:
            import yaml

            res_info = {"present": True, "parsed": yaml.safe_load(yaml_text) or {}}
        except Exception:
            res_info = {"present": True, "parsed": {"raw": yaml_text[:400]}}

    contract = resolve_contract_aliases(case_data)
    contract["case_id"] = contract["case_id"] or root.name
    _write_json(work / "output_contract.snapshot.json", contract, sort_keys=True)
    walked = _walk_materials(root)
    wo_hit = next(
        ((full, rel) for full, rel in walked if rel.lower() == "artifacts/figure-workorder.json"),
        next(((full, rel) for full, rel in walked if full.suffix.lower() == ".json" and "workorder" in full.name.lower()), None),
    )
    workorder = None
    if wo_hit:
        raw_wo = _read_json(wo_hit[0])
        workorder = {"_relative_path": wo_hit[1], **(raw_wo if isinstance(raw_wo, dict) else {"data": raw_wo})}
    materials = [{"relative_path": rel, "ext": full.suffix.lower(), "size_bytes": full.stat().st_size, "sha256": hashlib.sha256(full.read_bytes()).hexdigest()} for full, rel in walked]
    is_edit = "edit" in contract["task_type"].lower() or (any(item["ext"] == ".svg" for item in materials) and bool(re.search(r"\b(?:preserve|update|revise|modif)|编辑|保留|修改", prompt, re.I)))
    tools, fonts = probe_packages_and_clis(), probe_fonts(work)
    chrome_ok = bool(tools["python_packages"].get("playwright") and tools["chromium_path"])
    if check_chromium and tools["python_packages"].get("playwright"):
        chrome_ok = False
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as engine:
                browser = engine.chromium.launch(headless=True, args=docker_chromium_args() if sys.platform.startswith("linux") else [])
                try:
                    chrome_ok = browser.new_page().pdf(width="20mm", height="10mm").startswith(b"%PDF")
                finally:
                    browser.close()
        except Exception:
            chrome_ok = False
    constraints = case_data.get("constraints")
    lang_raw = str(case_data.get("language") or (constraints.get("language") if isinstance(constraints, dict) else "") or "").strip().lower()
    needs_cjk = lang_raw.startswith("zh") or bool(_CJK_LABEL_REQ_RE.search(prompt)) or _has_cjk(workorder) or _has_cjk([item["relative_path"] for item in materials])
    profile = {
        "case_id": contract["case_id"], "recommended_path": "PATH_B_SVG_EDIT" if is_edit else "PATH_A_GENERATE",
        "needs_cjk": needs_cjk, "contract": contract, "materials": materials, "workorder": workorder,
        "resources_yaml": res_info, **tools, "chromium_ok": chrome_ok, "chromium_probed": bool(check_chromium),
        "fontconfig_file": fonts.get("fontconfig_file"), "fonts": fonts,
    }
    _write_json(work / "env_profile.json", profile, sort_keys=True)
    return profile


# --- Tabular parsing, statistics, and group/nested summarization ---

def _round(value):
    """Round floats keeping tiny scientific magnitudes."""
    return 0.0 if (not value or not math.isfinite(value)) else (round(value, 6) if abs(value) >= 1e-3 else float(f"{value:.6g}"))


def _t_crit_95(degrees):
    """Return 95% two-sided Student-t critical value (Cornish-Fisher df > 15)."""
    if degrees <= 0:
        return 1.959964
    if degrees < len(_T_CRIT_95):
        return _T_CRIT_95[degrees]
    zval = 1.959963984540054
    return zval + (zval ** 3 + zval) / (4 * degrees) + (5 * zval ** 5 + 16 * zval ** 3 + 3 * zval) / (96 * degrees ** 2)


def _parse_cell(cell, eu_dec=False):
    """Return `(raw_text, float_or_none, missing_kind)` preserving raw tokens."""
    if cell is None or isinstance(cell, bool):
        return ("" if cell is None else str(cell)), None, ("blank" if cell is None else None)
    if isinstance(cell, (int, float)):
        number = float(cell)
        return (str(cell), None, "explicit") if not math.isfinite(number) else ((str(cell) if isinstance(cell, int) else f"{number:g}"), number, None)
    text = str(cell).strip()
    lower = _SPACE_RE.sub(" ", text).lower()
    if lower in _EXPLICIT_NA or lower in _BLANK_NA:
        return text, None, ("explicit" if lower in _EXPLICIT_NA else "blank")
    if _CENSOR_RE.match(text):
        return text, None, None
    if _NUM_RE.match(text):
        number = float(text)
        return (text, number, None) if math.isfinite(number) else (text, None, "explicit")
    if eu_dec and _EU_NUM_RE.match(text):
        return text, float(text.replace(".", "").replace(",", ".")), None
    if not eu_dec and _US_THOU_RE.match(text):
        return text, float(text.replace(",", "")), None
    return text, None, None


def _dedup_headers(raw_heads):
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


_dedup = _dedup_headers


def _col_stats(values, na_count):
    """Compute parametric, quantile, and positive log-scale CI95 statistics."""
    size, ordered = len(values), sorted(values)
    stdev = statistics.stdev(ordered) if size >= 2 else None
    q1_val, med_val, q3_val = statistics.quantiles(ordered, n=4, method="inclusive") if size >= 2 else (ordered[0],) * 3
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
        "sd": _round(stdev) if stdev is not None else None, "sem": _round(stdev / math.sqrt(size)) if stdev is not None else None,
        "median": _round(med_val), "q1": _round(q1_val), "q3": _round(q3_val), "min": _round(ordered[0]), "max": _round(ordered[-1]),
        "geomean": geomean, "ci95_log_low": ci_low, "ci95_log_high": ci_high,
    }


def _row_spans(numbers):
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
    return ",".join(spans + [str(start) if start == stop else f"{start}-{stop}"])


def _summarize_table(headers, raw_rows, row_nums, *, sheet=None, preview_cap=80):
    """Parse cells, detect EU decimals, track NAs, and summarize groups and nested samples."""
    ncols, nrows = len(headers), len(raw_rows)
    eu_flags = [
        dots == 0 and eu_h > 0 and (us_h == 0 or eu_h > us_h * 2) for col_idx in range(ncols)
        for toks in ([rec[col_idx].strip() for rec in raw_rows[:400] if col_idx < len(rec) and isinstance(rec[col_idx], str) and rec[col_idx].strip()],)
        for eu_h in (sum(bool(_EU_NUM_RE.match(tok) and not _US_THOU_RE.match(tok)) for tok in toks),)
        for us_h in (sum(bool(_US_THOU_RE.match(tok)) for tok in toks),)
        for dots in (sum(bool("." in tok and _NUM_RE.match(tok)) for tok in toks),)
    ]
    text_cols, num_cols = [[] for _ in range(ncols)], [[] for _ in range(ncols)]
    na_counts, expl_na, blank_na, preview = [0] * ncols, [], [], []
    slugs = [_header_slug(name) for name in headers]
    id_col = next((idx for key_name in ("record_id", "sample_id", "subject_id", "id") for idx, slug in enumerate(slugs) if slug == key_name), None)
    for row_pos, record in enumerate(raw_rows):
        excel_row, line_vals = row_nums[row_pos], ([] if row_pos < preview_cap else None)
        row_id = _SPACE_RE.sub(" ", str(record[id_col])).strip() if (id_col is not None and id_col < len(record) and record[id_col] is not None) else ""
        for col_idx in range(ncols):
            text, number, miss_kind = _parse_cell(record[col_idx] if col_idx < len(record) else None, eu_flags[col_idx])
            text_cols[col_idx].append("" if miss_kind else text)
            num_cols[col_idx].append(number)
            if miss_kind:
                na_counts[col_idx] += 1
                dest = expl_na if miss_kind == "explicit" else blank_na
                if len(dest) < 160:
                    dest.append({"row": excel_row, "column": headers[col_idx], "raw_value": text or "<blank>", "kind": miss_kind, **({"row_id": row_id} if row_id and col_idx != id_col else {}), **({"sheet": sheet} if sheet is not None else {})})
            if line_vals is not None:
                line_vals.append(text)
        if line_vals is not None:
            preview.append({"row": excel_row, "values": line_vals})

    col_stats = {
        name: _col_stats(valid, na_counts[index]) for index, name in enumerate(headers)
        for valid in ([value for value in num_cols[index] if value is not None],)
        if valid and len(valid) >= max(1, int(0.5 * (nrows - na_counts[index])))
    }
    ranked = sorted(
        ((name in col_stats) + (not hint and name not in col_stats), uniq, index)
        for index, name in enumerate(headers) for uniq in (len({tok for tok in text_cols[index] if tok}),)
        for hint in (any(part in _GROUP_HINTS for part in slugs[index].split("_")),)
        if nrows >= 2 and slugs[index] not in _ID_HINTS and 2 <= uniq <= 24 and uniq < nrows and (name not in col_stats or (hint and uniq <= 12))
    )
    group_cols = [ranked[0][2]] if ranked else []
    for _, _, second in ranked[1:]:
        if 2 <= len({(text_cols[group_cols[0]][pos], text_cols[second][pos]) for pos in range(nrows) if text_cols[group_cols[0]][pos] and text_cols[second][pos]}) <= 24:
            group_cols.append(second)
            break

    val_cols = sorted((idx for idx, name in enumerate(headers) if name in col_stats and idx not in group_cols and slugs[idx] not in _ID_HINTS), key=lambda idx: (any(part in _GROUP_HINTS for part in slugs[idx].split("_")), idx))[:4]
    sample_idx = next((idx for idx, slug in enumerate(slugs) if slug in _SAMPLE_ID_HINTS and idx not in group_cols and headers[idx] not in col_stats and 2 <= len({tok for tok in text_cols[idx] if tok}) < nrows), None)
    summaries, nested_summaries = [], []
    for val_idx in (val_cols if group_cols else []):
        buckets, grp_samples = {}, {}
        for pos in range(nrows):
            parts = [text_cols[cidx][pos] for cidx in group_cols]
            if not all(parts):
                continue
            gkey, number = " / ".join(parts), num_cols[val_idx][pos]
            slot = buckets.setdefault(gkey, [[], [], 0])
            if number is None:
                slot[2] += 1
            else:
                slot[0].append(number)
                slot[1].append(row_nums[pos])
                if sample_idx is not None and text_cols[sample_idx][pos]:
                    sslot = grp_samples.setdefault(gkey, {}).setdefault(text_cols[sample_idx][pos], [[], []])
                    sslot[0].append(number)
                    sslot[1].append(row_nums[pos])
        groups = [{**_col_stats(vals, miss), "group": label, "source_rows": rids[:200], "source_rows_range": _row_spans(rids)} for label, (vals, rids, miss) in buckets.items() if vals]
        if groups:
            summaries.append({"group_by": [headers[cidx] for cidx in group_cols], "value_column": headers[val_idx], "groups": groups})
        if sample_idx is not None and len(nested_summaries) < 2 and any(len(smap) >= 2 and any(len(pair[0]) >= 2 for pair in smap.values()) for smap in grp_samples.values()):
            nested_groups = [
                {**_col_stats([statistics.fmean(pair[0]) for pair in smap.values() if pair[0]], 0), "group": label, "n_samples": len(smap), "n_rows": sum(len(pair[0]) for pair in smap.values()), "source_rows_range": _row_spans([rid for pair in smap.values() for rid in pair[1]])}
                for label, smap in grp_samples.items() if len(smap) >= 2
            ]
            if nested_groups and any((grp.get("sd") or 0.0) > 0.0 for grp in nested_groups):
                nested_summaries.append({"sample_column": headers[sample_idx], "group_by": [headers[cidx] for cidx in group_cols], "value_column": headers[val_idx], "groups": nested_groups})

    return {
        "headers": headers, "row_count": nrows, "na_cells": (expl_na + blank_na)[:200],
        "eu_decimal_columns": [headers[idx] for idx, flag in enumerate(eu_flags) if flag],
        "column_stats": col_stats, "group_summaries": summaries, "rows": preview,
        **({"sample_column": headers[sample_idx]} if sample_idx is not None else {}),
        **({"nested_summaries": nested_summaries} if nested_summaries else {}),
    }


def _ingest_delimited(path):
    """Decode CSV/TSV, detect delimiter, and summarize table."""
    text, codec = _decode_bytes(path.read_bytes())
    suffix, sample = path.suffix.lower(), [line for line in text[:8192].splitlines() if line.strip()][:25]
    eu_hint = bool(re.search(r";\s*[+-]?\d+,\d+(?:\s*;|\s*$)", "\n".join(sample)))
    scored = []
    for cand in ("\t", ";", ","):
        try:
            widths = [len(next(csv.reader([line], delimiter=cand))) for line in sample]
        except csv.Error:
            continue
        modal = max(set(widths), key=widths.count) if widths else 0
        if modal >= 2:
            bonus = (0.25 if cand == "\t" and suffix == ".tsv" else 0.0) + (0.35 if cand == ";" and eu_hint else 0.0)
            scored.append((widths.count(modal) / len(widths) * 10 + min(modal, 20) * 0.05 + bonus, cand))
    delim = max(scored)[1] if scored else ("\t" if suffix == ".tsv" else ",")
    filled = [(num, rec) for num, rec in enumerate(csv.reader(StringIO(text, newline=""), delimiter=delim), 1) if any(cell.strip() for cell in rec)]
    head, hline = (filled[0][1], filled[0][0]) if filled else ([], 1)
    return {**_summarize_table(_dedup_headers(head), [row[1] for row in filled[1:]], [row[0] for row in filled[1:]]), "encoding": codec, "delimiter": delim, "header_row": hline}


def _ingest_spreadsheet(path):
    """Ingest XLSX/XLSM, XLS, and ODS workbooks (unmerging cells & checking formulas)."""
    def _build_book(items):
        sheets, col_map = {}, {}
        for name, grid, pre_counts, fsheet in items:
            if not grid:
                sheets[name] = _summarize_table([], [], [], sheet=name)
                continue
            max_w = max(pre_counts[:15], default=1)
            hdr_rows = (idx for idx, rec in enumerate(grid[:15]) if any(cell is not None and str(cell).strip() != "" for cell in rec) and not (pre_counts[idx] == 1 and max_w >= 2))
            hdr_idx = max(hdr_rows, default=0, key=lambda idx: sum(isinstance(cell, str) and not _NUM_RE.match(cell.strip()) for cell in grid[idx]) * 2 + pre_counts[idx] - idx * 0.15)
            width = max((idx + 1 for rec in grid[hdr_idx:] for idx, cell in enumerate(rec) if cell is not None and str(cell).strip() != ""), default=len(grid[hdr_idx]))
            headers, rows, row_nums = _dedup_headers(grid[hdr_idx][:width]), [], []
            for excel_row, record in enumerate(grid[hdr_idx + 1:], hdr_idx + 2):
                trimmed = list(record[:width])
                if fsheet is not None:
                    for col_idx, cell in enumerate(trimmed):
                        if cell is None:
                            expr = fsheet.cell(excel_row, col_idx + 1).value
                            if isinstance(expr, str) and expr.startswith("="):
                                trimmed[col_idx] = expr
                if any(cell is not None and str(cell).strip() != "" for cell in trimmed):
                    rows.append(trimmed)
                    row_nums.append(excel_row)
            sheets[name] = {**_summarize_table(headers, rows, row_nums, sheet=name, preview_cap=200), "header_row": hdr_idx + 1}
            for col_name in headers:
                col_map.setdefault(col_name, []).append(name)
        return {"sheet_names": list(sheets), "colliding_columns": {col: list(dict.fromkeys(names)) for col, names in col_map.items() if len(set(names)) >= 2}, "sheets": sheets}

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
                pre = [sum(sheet.cell(row_i, col_i).value is not None for col_i in range(1, mcol + 1)) for row_i in range(1, min(mrow, 15) + 1)]
                for merged in list(sheet.merged_cells.ranges):
                    origin = sheet.cell(merged.min_row, merged.min_col).value
                    sheet.unmerge_cells(str(merged))
                    for row_i in range(merged.min_row, merged.max_row + 1):
                        for col_i in range(merged.min_col, merged.max_col + 1):
                            sheet.cell(row_i, col_i).value = origin
                grid = [list(rec) for rec in sheet.iter_rows(1, mrow, 1, mcol, values_only=True)]
                if fbook is None and any(cell is None for rec in grid[1:] for cell in rec):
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
            return _build_book([(name, grid, [sum(str(cell).strip() != "" for cell in rec) for rec in grid[:15]], None) for name in book.sheet_names() for sheet in (book.sheet_by_name(name),) for grid in ([sheet.row_values(idx) for idx in range(sheet.nrows)],)])
        except Exception:
            pass
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if binary:
        with tempfile.TemporaryDirectory(prefix="ingest_lo_") as temp_dir:
            root_t = Path(temp_dir)
            prof, home, out_dir = root_t / f"lo_{os.getpid()}", root_t / "home", root_t / "out"
            for folder in (prof, home, out_dir):
                folder.mkdir(parents=True, exist_ok=True)
            env_map = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home / "cfg"), "XDG_CACHE_HOME": str(home / "cache")}
            cmd = [binary, f"-env:UserInstallation={prof.resolve().as_uri()}", "--headless", "--norestore", "--nolockcheck", "--nodefault", "--convert-to", "xlsx", "--outdir", str(out_dir), str(path)]
            for attempt in range(2):
                if _run_cmd(cmd, 60, env_map).returncode == 81 and attempt == 0:
                    continue
                conv = out_dir / f"{path.stem}.xlsx"
                if conv.is_file() and conv.stat().st_size > 0:
                    return {**_load_xlsx(conv), "converted_via": "soffice"}
                break
    raise RuntimeError(f"Cannot read {suffix}")


# --- JSON record tables & Markdown inline tables ---

def _is_scalar(value):
    """Return True if value is a JSON scalar."""
    return value is None or isinstance(value, (str, int, float, bool))


def _is_num(value):
    """Return True if value is a finite number or parseable numeric string."""
    return (not isinstance(value, bool)) and ((isinstance(value, (int, float)) and math.isfinite(value)) or (isinstance(value, str) and _parse_cell(value, False)[1] is not None))


def _json_tables(node, key_path, skip_keys, depth=0):
    """Extract nested tabular arrays, `{headers, rows}` objects, or columnar dicts."""
    if depth > 4 or not node:
        return []
    if isinstance(node, list):
        if all(isinstance(item, dict) for item in node):
            keys = list(dict.fromkeys(str(name) for item in node for name in item))
            if not keys or (skip_keys and all(name.lower() in _FILE_REC_KEYS for name in keys)):
                return []
            return [(key_path, keys, [[item.get(col) if _is_scalar(item.get(col)) else json.dumps(item.get(col), ensure_ascii=False) for col in keys] for item in node])]
        return []
    if not isinstance(node, dict):
        return []
    hdrs = next((node[kname] for kname in ("headers", "columns", "fields") if isinstance(node.get(kname), list) and node[kname]), None)
    body = next((node[kname] for kname in ("rows", "data", "values", "records") if isinstance(node.get(kname), list) and node[kname]), None)
    if hdrs and body and all(_is_scalar(val) for val in hdrs):
        heads = [str(val or "").strip() for val in hdrs]
        if all(isinstance(row_data, list) for row_data in body):
            return [(key_path, heads, [(list(row_data) + [None] * len(heads))[:len(heads)] for row_data in body])]
        if all(isinstance(row_data, dict) for row_data in body):
            cols = list(dict.fromkeys(heads + [str(kname) for rec in body for kname in rec]))
            return [(key_path, cols, [[rec.get(col) if _is_scalar(rec.get(col)) else json.dumps(rec.get(col), ensure_ascii=False) for col in cols] for rec in body])]
    pairs = [(str(kname), val) for kname, val in node.items() if str(kname).lower() not in skip_keys]
    clists = [(kname, val) for kname, val in pairs if isinstance(val, list) and len(val) >= 2 and all(_is_scalar(cell) for cell in val)]
    if clists and len(clists) == len(pairs) and len({len(val) for _, val in clists}) == 1 and any(any(_is_num(cell) for cell in val) for _, val in clists):
        cols = [kname for kname, _ in clists]
        return [(key_path, cols, [[node[col][idx] for col in cols] for idx in range(len(clists[0][1]))])]
    found = [tbl for name, item in pairs if isinstance(item, (list, dict)) for tbl in _json_tables(item, f"{key_path}.{name}" if key_path != "$" else name, skip_keys, depth + 1)]
    if not found and len(clists) >= 2 and len({len(val) for _, val in clists}) == 1 and any(any(_is_num(cell) for cell in val) for _, val in clists):
        cols = [kname for kname, _ in clists]
        found.append((key_path, cols, [[node[col][idx] for col in cols] for idx in range(len(clists[0][1]))]))
    return found


def _ingest_json(parsed):
    """Extract metadata and full nested record tables from a JSON document."""
    tables = [{"key_path": kpath, **_summarize_table(_dedup_headers(heads), rows, list(range(1, len(rows) + 1)), preview_cap=200)} for kpath, heads, rows in _json_tables(parsed, "$", frozenset())[:12] if rows]
    meta = {str(kname): val for kname, val in (parsed.items() if isinstance(parsed, dict) else ()) if (_is_scalar(val) and val not in (None, "")) or (isinstance(val, list) and len(val) <= 8 and all(_is_scalar(cell) for cell in val))}
    primary = next((tbl for tbl in tables if tbl["column_stats"]), tables[0] if tables else None)
    return {
        "top_type": type(parsed).__name__, "top_keys": list(parsed)[:30] if isinstance(parsed, dict) else [],
        "length": len(parsed) if isinstance(parsed, (dict, list)) else 1, "tables": tables,
        **({"metadata": meta} if meta else {}), **({"preview": json.dumps(parsed, ensure_ascii=False)[:2400]} if not tables else {}),
    }, primary


def _extract_md_tables(text, source_name):
    """Extract GitHub-flavored Markdown pipe tables from prose text."""
    sep_re = re.compile(r"^:?-{2,}:?$")

    def _split(line):
        return [cell.replace("\\|", "|").strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]

    lines, tables, index = text.splitlines(), [], 0
    while index + 2 < len(lines):
        head = _split(lines[index]) if "|" in lines[index] else []
        seps = _split(lines[index + 1]) if ("|" in lines[index + 1] and "-" in lines[index + 1]) else []
        if len(head) >= 2 and any(head) and len(seps) >= 2 and all(sep_re.match(cell) for cell in seps):
            cursor, rows, rnums = index + 2, [], []
            while cursor < len(lines) and "|" in lines[cursor] and lines[cursor].strip():
                cells = (_split(lines[cursor]) + [""] * len(head))[:len(head)]
                if any(cells) and not all(sep_re.match(cell) for cell in cells if cell):
                    rows.append(cells)
                    rnums.append(cursor + 1)
                cursor += 1
            if rows:
                tables.append({"source": source_name, "table_index": len(tables) + 1, "line_start": index + 1, **_summarize_table(_dedup_headers(head), rows, rnums)})
                index = cursor
                continue
        index += 1
    return tables


def _extract_inline_tables(root):
    """Extract inline Markdown/JSON tables from task.md, prompt.md, or case.json."""
    inline = [table for fname in ("task.md", "prompt.md") if (root / fname).is_file() for table in _extract_md_tables(_decode_bytes((root / fname).read_bytes())[0], fname)]
    for index, (kpath, heads, rows) in enumerate(_json_tables(_read_json(root / "case.json"), "$", _INLINE_SKIP)[:8], 1):
        summary = _summarize_table(_dedup_headers(heads), rows, list(range(1, len(rows) + 1))) if rows else None
        if summary and (summary["column_stats"] or len(rows) >= 2):
            inline.append({"source": "case.json", "table_index": index, "key_path": kpath, **summary})
    return inline


# --- PDF Symbol reconciliation, multi-caption index, tables, and OCR ---

def _reconcile_symbol_units(cell: str, page_fitz_text: str) -> str:
    """Reconcile Symbol-font `mM`/`mg/mL`/`uM` to `μM`/`μg/mL` using page evidence."""
    if not cell:
        return cell
    out = _UNIT_RE.sub(lambda match: f"{match.group(1)}μ{match.group(3)}" if (match.group(2) == "u" and match.group(3) in ("M", "g/mL", "L")) else match.group(0), cell.translate(_SYM_PUA).translate(_LIG_MAP))
    if not page_fitz_text:
        return out
    page_text = page_fitz_text.translate(_SYM_PUA).translate(_LIG_MAP)
    for wrong, right in (("mg/mL", "μg/mL"), ("mM", "μM"), ("mL", "μL"), ("mg", "μg"), ("mm", "μm")):
        alt = right.replace("μ", "µ")
        if wrong not in out or (right not in page_text and alt not in page_text):
            continue
        ew, er, ea, current = re.escape(wrong), re.escape(right), re.escape(alt), out

        def _swap(match, w_esc=ew, r_txt=right, r_esc=er, a_esc=ea, src_txt=current):
            num_esc, micro_re = re.escape(match.group(1)), f"(?:{r_esc}|{a_esc})"
            checks = []
            if pref := re.search(r"([A-Za-z][A-Za-z0-9_-]{1,15})\s*$", src_txt[:match.start()]):
                ep = re.escape(pref.group(1))
                checks.append((rf"(?<!\w){ep}\s*{num_esc}\s*{w_esc}(?![/\w])", rf"(?<!\w){ep}\s*{num_esc}\s*{micro_re}(?![/\w])"))
            if suff := re.match(r"^\s*([A-Za-z][A-Za-z0-9_-]{1,15})", src_txt[match.end():]):
                es = re.escape(suff.group(1))
                checks.append((rf"(?<![\w.+-]){num_esc}\s*{w_esc}\s*{es}(?!\w)", rf"(?<![\w.+-]){num_esc}\s*{micro_re}\s*{es}(?!\w)"))
            for pat_w, pat_r in checks:
                if re.search(pat_w, page_text):
                    return match.group(0)
                if re.search(pat_r, page_text):
                    return f"{match.group(1)} {r_txt}"
            return f"{match.group(1)} {r_txt}" if (re.search(rf"(?<![\w.+-]){num_esc}\s*{micro_re}(?![/\w])", page_text) and not re.search(rf"(?<![\w.+-]){num_esc}\s*{w_esc}(?![/\w])", page_text)) else match.group(0)

        out = re.sub(rf"(?<![\w.+-])(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*{ew}(?![/\w])", _swap, out)
        if not re.search(rf"(?<![/\w]){ew}(?![/\w])", page_text) or (re.search(rf"[\(（](?:{er}|{ea})[\)）]", page_text) and not re.search(rf"[\(（]{ew}[\)）]", page_text)):
            out = re.sub(rf"([\(（]){ew}([\)）])", rf"\g<1>{right}\g<2>", out)
    return out


def _build_pdf_index(extracted: dict[str, Any], max_bytes: int = 3500) -> list[dict[str, Any]]:
    """Build compact multi-caption per-page PDF index within `max_bytes`."""
    pages = extracted.get("pages") or extracted.get("page_texts") or []
    if not pages:
        return []
    cap_lim = max(48, min(160, 1800 // len(pages)))
    ocr_lim = max(120, min(600, 1500 // max(sum(bool(str(pg.get("hybrid_ocr_text") or "").strip()) for pg in pages), 1)))
    tbl_src = extracted.get("tables") or extracted.get("merged_tables") or []
    out, fallback_idx = [], []
    for pg in pages:
        pnum, text = int(pg.get("page") or 0), str(pg.get("text") or "")
        caps = sorted(
            dict.fromkeys(_SPACE_RE.sub(" ", ln).strip() for ln in text.splitlines() if _PDF_CAP_RE.match(ln) and not _PDF_BIB_RE.match(ln)),
            key=lambda item: item[0].isdigit(),
        )
        if len(caps) >= 2:
            slot = max(24, (cap_lim - 3 * (min(len(caps), 3) - 1)) // min(len(caps), 3))
            cap_str = " | ".join(item[:slot] for item in caps[:3])[:cap_lim]
        elif caps:
            cap_str = caps[0][:cap_lim]
        else:
            fallback_idx.append(len(out))
            cap_str = _SPACE_RE.sub(" ", text).strip()[:cap_lim]
        tbl_rows = [
            int(tbl.get("row_count") or 0) for tbl in tbl_src
            if int(tbl.get("page") or tbl.get("start_page") or tbl.get("page_start") or 0)
            <= pnum <= int(tbl.get("page") or tbl.get("end_page") or tbl.get("page_end") or 0)
        ]
        ocr_raw = str(pg.get("hybrid_ocr_text") or "").strip()
        ocr_str = " | ".join(seg for ln in ocr_raw.splitlines() if (seg := _SPACE_RE.sub(" ", ln).strip()))[:ocr_lim] if ocr_raw else ""
        out.append({
            "p": pnum, "ch": int(pg["char_count"]) if pg.get("char_count") is not None else len(text),
            "it": len(pg.get("italic_spans") or []), "cap": cap_str,
            **({"tbl": tbl_rows} if tbl_rows else {}), **({"ocr": ocr_str} if ocr_str else {}),
        })

    def _enc_len(obj):
        return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    for idx in fallback_idx:
        if _enc_len(out) <= max_bytes:
            break
        out[idx].pop("cap", None)
    for field, floor in (("cap", 8), ("ocr", 24)):
        while _enc_len(out) > max_bytes and any(len(item.get(field, "")) > floor for item in out):
            for item in out:
                if len(item.get(field, "")) > floor:
                    item[field] = item[field][:max(floor, len(item[field]) * 2 // 3)]
    return out


def _ingest_pdf(path, *, ocr_dpi=220, work_dir=None, stem_tag=None):
    """Extract verbatim PDF text, stitched tables, multi-caption index, and OCR."""
    unique_stem, ptexts, pital, tables, fdoc, pcount = _safe_stem(stem_tag or path.stem), [], [], [], None, 0
    try:
        if importlib.util.find_spec("fitz"):
            import fitz

            fdoc = fitz.open(str(path))
            pcount = len(fdoc)
            for page in fdoc:
                lines, itals, upright = [], [], set()
                for block in page.get_text("dict").get("blocks", []):
                    for lobj in (block.get("lines", []) if block.get("type") == 0 else ()):
                        parts = []
                        for span in lobj.get("spans", []):
                            text = str(span.get("text") or "").translate(_SYM_PUA).translate(_LIG_MAP)
                            fname = str(span.get("font") or "").lower()
                            text = text.translate(_SYM_ASC) if "symbol" in fname else text
                            clean = text.strip()
                            if clean and len(clean) >= 2 and any(ch.isalpha() for ch in clean) and ((int(span.get("flags") or 0) & 2) or "italic" in fname or "oblique" in fname):
                                itals.append(clean)
                            else:
                                upright.update(re.findall(r"\b[A-Z][A-Z0-9\-]{2,}\b", clean))
                            parts.append(text)
                        if ltext := "".join(parts).strip():
                            lines.append(_reconcile_symbol_units(ltext, ""))
                ptexts.append("\n".join(lines))
                pital.append([tok for tok in dict.fromkeys(itals) if tok not in upright])
        elif shutil.which("pdftotext"):
            ptexts = [chunk.strip() for chunk in _run_cmd(["pdftotext", "-enc", "UTF-8", str(path), "-"], 30).stdout.split("\f") if chunk.strip()]
            pcount = len(ptexts)
        elif importlib.util.find_spec("pypdf"):
            from pypdf import PdfReader

            pages = PdfReader(str(path)).pages
            pcount, ptexts = len(pages), [(pg.extract_text() or "").strip() for pg in pages]

        if importlib.util.find_spec("pdfplumber"):
            import pdfplumber

            opts = {"vertical_strategy": "text", "horizontal_strategy": "text", "snap_tolerance": 3}
            with pdfplumber.open(str(path)) as plumber:
                pcount = max(pcount, len(plumber.pages))
                for pnum, page in enumerate(plumber.pages, 1):
                    page_txt = ptexts[pnum - 1] if pnum <= len(ptexts) else ""
                    found = page.find_tables()
                    tmode = not found
                    for tobj in (page.find_tables(table_settings=opts) if tmode else found):
                        rows = [[_reconcile_symbol_units(_SPACE_RE.sub(" ", str(cell or "")).strip(), page_txt) for cell in rec] for rec in (tobj.extract() or []) if any(str(cell or "").strip() for cell in rec)]
                        if len(rows) < 2:
                            continue
                        _, top, _, bot = tobj.bbox
                        above = page.crop((0, max(0.0, top - 48), page.width, top)).extract_text() or ""
                        below = page.crop((0, bot, page.width, min(float(page.height), bot + 72))).extract_text() or ""
                        caption = next((_reconcile_symbol_units(line.strip(), page_txt) for line in reversed(above.splitlines()) if _CAP_RE.match(line.strip()) or "continued" in line.lower()), "")
                        if tmode:
                            filled = [cell for rec in rows for cell in rec if cell]
                            nums = sum(bool(re.match(r"^[+-]?\d|^[<>≤≥]\s*\d", cell)) for cell in filled)
                            if len(rows[0]) < 2 or len(filled) <= 0.4 * max(sum(len(rec) for rec in rows), 1) or (not caption and (nums < 0.25 * max(len(filled), 1) or len(rows) > 45)):
                                continue
                        notes = [_reconcile_symbol_units(line.strip(), page_txt) for line in below.splitlines() if _FOOT_RE.match(line.strip())][:6]
                        heads, body = _dedup_headers(rows[0]), rows[1:]
                        if tables and pnum == tables[-1]["end_page"] + 1:
                            prev = tables[-1]
                            headless = not caption and top < 180 and any(re.search(r"\d", cell) for cell in rows[0])
                            if len(heads) == len(prev["headers"]) and (heads == prev["headers"] or headless or re.search(r"cont(?:inued|\.)|续", caption, re.I)):
                                prev["rows"].extend(body if heads == prev["headers"] else rows)
                                prev["end_page"], prev["row_count"] = pnum, len(prev["rows"])
                                prev["footnotes"].extend(note for note in notes if note not in prev["footnotes"])
                                continue
                        tables.append({"table_id": f"T{len(tables) + 1}", "start_page": pnum, "end_page": pnum, "caption": caption, "headers": heads, "row_count": len(body), "rows": body[:200], "footnotes": notes})

        ptexts.extend("" for _ in range(max(0, pcount - len(ptexts))))
        caps = [{"page": num, "text": line.strip()[:180]} for num, txt in enumerate(ptexts, 1) for line in txt.splitlines() if _CAP_RE.match(line.strip())][:40]
        lows = [num for num, txt in enumerate(ptexts, 1) if len(_SPACE_RE.sub("", txt)) < 400]
        table_pages = {pnum for tbl in tables for pnum in range(tbl["start_page"], tbl["end_page"] + 1)}
        hybrids = [
            (pnum, max(imgs)[1])
            for pnum in range(1, pcount + 1)
            if fdoc is not None and pnum not in lows and pnum not in table_pages
            for imgs in ([(int(info[2]) * int(info[3]), int(info[0]))
                          for info in fdoc[pnum - 1].get_images(full=True)
                          if int(info[2]) >= 180 and int(info[3]) >= 60],)
            if imgs
        ]
        tess = shutil.which("tesseract") or next((str(Path(base) / "Tesseract-OCR/tesseract.exe") for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")) if base and (Path(base) / "Tesseract-OCR/tesseract.exe").is_file()), None)
        ocr_pages, rendered_paths, rendered_count = [], [], 0
        persist = (Path(work_dir).resolve() / "pdf_pages") if work_dir is not None else None
        targets = [(pnum, 0) for pnum in lows[:6]] + hybrids[:4]
        if targets and (work_dir is not None or tess):
            if persist is not None:
                persist.mkdir(parents=True, exist_ok=True)
            pppm, tess_env = shutil.which("pdftoppm"), {**os.environ, "OMP_THREAD_LIMIT": "1"}
            with tempfile.TemporaryDirectory(prefix="ingest_ocr_") as tdir:
                for pnum, xref in targets:
                    png_p = (persist if persist is not None else Path(tdir)) / f"{unique_stem}_p{pnum}.png"
                    try:
                        if fdoc is not None:
                            fdoc[pnum - 1].get_pixmap(dpi=ocr_dpi).save(str(png_p))
                        elif pppm:
                            _run_cmd([pppm, "-r", str(ocr_dpi), "-f", str(pnum), "-l", str(pnum), "-png", "-singlefile", str(path), str(png_p.with_suffix(""))], 30)
                        if png_p.is_file():
                            rendered_count += 1
                            if persist is not None:
                                rendered_paths.append(png_p.as_posix())
                        if tess:
                            img_p = png_p
                            if xref and fdoc is not None:
                                ext_obj = fdoc.extract_image(xref)
                                img_p = Path(tdir) / f"{unique_stem}_p{pnum}_emb.{ext_obj.get('ext') or 'png'}"
                                img_p.write_bytes(ext_obj["image"])
                            if img_p.is_file() and (ocr_text := _run_cmd([tess, str(img_p), "stdout", "--psm", "6"], 30, tess_env).stdout.strip()):
                                ocr_pages.append({"page": pnum, "kind": "hybrid_image" if xref else "scanned", "text": ocr_text[:3000]})
                    except Exception:
                        continue

        degraded = bool(lows and (not tess or rendered_count < min(len(lows), 6)))
        text_pages = []
        if persist is not None:
            persist.mkdir(parents=True, exist_ok=True)
            work_label = Path(work_dir).name or "work"
            for number, txt in enumerate(ptexts, 1):
                if txt.strip():
                    fname = f"page_{unique_stem}_{number}.txt"
                    (persist / fname).write_text(txt.replace("\r\n", "\n").replace("\r", "\n"), encoding="utf-8", newline="\n")
                    text_pages.append(f"{work_label}/pdf_pages/{fname}")

        ocr_map = {entry["page"]: entry["text"] for entry in ocr_pages}
        page_index = _build_pdf_index({"pages": [{"page": num, "text": txt, "char_count": len(txt), "italic_spans": pital[num - 1] if num <= len(pital) else [], "hybrid_ocr_text": ocr_map.get(num, "")} for num, txt in enumerate(ptexts, 1)], "tables": tables})
    finally:
        if fdoc is not None:
            fdoc.close()
    return {
        "page_count": pcount, "stem_tag": unique_stem, "tables": tables,
        "page_texts": [{"page": num, "text": txt[:12000]} for num, txt in enumerate(ptexts, 1)],
        "pdf_index": {
            "page_count": pcount, "table_count": len(tables), "captions": caps, "page_index": page_index,
            "low_text_pages": lows, "hybrid_image_pages": [pair[0] for pair in hybrids],
            "italic_terms": list(dict.fromkeys(term for plist in pital for term in plist))[:40],
            "page_italics": {str(num): terms[:20] for num, terms in enumerate(pital, 1) if terms},
        },
        "ocr_pages": ocr_pages, "rendered_pages": rendered_paths, "rendered_page_count": rendered_count,
        "text_pages": text_pages, "ocr_degraded": degraded,
    }


# --- SVG, DOCX/PPTX, and unified extract_all ---

def _ingest_svg(path):
    """Inspect SVG dimensions, defs, comments, PIs, Bezier paths, transforms, CSS, and texts."""
    text, codec = _decode_bytes(path.read_bytes())
    comments, pis = [], []

    def _add_comment(raw_comment):
        cleaned = _SPACE_RE.sub(" ", str(raw_comment or "")).strip()
        if cleaned and len(comments) < 40 and cleaned[:160] not in comments:
            comments.append(cleaned[:160])

    def _add_pi(target_name, body_text):
        target = str(target_name or "").strip()
        if target and target.lower() != "xml" and len(pis) < 20:
            body = _SPACE_RE.sub(" ", str(body_text or "")).strip()
            rendered = (f"<?{target} {body}?>" if body else f"<?{target}?>")[:160]
            if rendered not in pis:
                pis.append(rendered)

    if importlib.util.find_spec("lxml"):
        from lxml import etree

        root = etree.parse(BytesIO(text.encode("utf-8")), parser=etree.XMLParser(resolve_entities=False, no_network=True, recover=True, remove_comments=False, remove_pis=False)).getroot()
        preceding, cursor = [], root.getprevious()
        while cursor is not None:
            preceding.append(cursor)
            cursor = cursor.getprevious()
        trailing, cursor = [], root.getnext()
        while cursor is not None:
            trailing.append(cursor)
            cursor = cursor.getnext()
        for node in (*reversed(preceding), *root.iter(), *trailing):
            if isinstance(node, etree._Comment):
                _add_comment(node.text)
            elif isinstance(node, etree._ProcessingInstruction):
                _add_pi(node.target, node.text)
    else:
        root = ElementTree.fromstring(text)
        for raw_cmt in re.findall(r"<!--(.*?)-->", text, flags=re.S):
            _add_comment(raw_cmt)
        for pi_target, pi_body in re.findall(r"<\?([^\s?]+)(?:\s+(.*?))?\?>", text, flags=re.S):
            _add_pi(pi_target, pi_body)

    samples = {tag_name: [] for tag_name in ("rect", "path", "line", "circle", "ellipse", "polyline", "text")}
    counts, panels, groups, texts, classes, raster = {}, [], [], [], set(), False
    transforms, css_rules, defs_ids, bezier_ids = [], [], [], []
    for elem in root.iter():
        if not isinstance(elem.tag, str):
            continue
        local = elem.tag.rsplit("}", 1)[-1].lower()
        counts[local] = counts.get(local, 0) + 1
        elem_id = (elem.attrib.get("id") or "").strip()
        classes.update((elem.attrib.get("class") or "").split())
        if local == "image" or any("data:image/" in str(val).lower() for val in elem.attrib.values()):
            raster = True
        if local == "defs":
            for child in elem.iter():
                if child is not elem and isinstance(child.tag, str) and (def_id := (child.attrib.get("id") or "").strip()) and def_id not in defs_ids and len(defs_ids) < 60:
                    defs_ids.append(def_id)
        if local == "path" and _BEZIER_RE.search(elem.attrib.get("d") or "") and len(bezier_ids) < 60:
            bezier_ids.append(elem_id or f"path_{counts['path']}")
        if local == "g" and len(transforms) < 24:
            trans_text = _SPACE_RE.sub(" ", elem.attrib.get("transform") or "").strip()
            y_base, y_scale = elem.attrib.get("data-y-baseline"), elem.attrib.get("data-y-scale")
            is_non_id = bool(trans_text) and not re.fullmatch(r"(?:translate\(0(?:\.0+)?(?:,0(?:\.0+)?)?\)|scale\(1(?:\.0+)?(?:,1(?:\.0+)?)?\))+", re.sub(r"\s+", "", trans_text))
            if is_non_id or y_base or y_scale:
                transforms.append({"id": elem_id or f"g_{counts['g']}", "transform": f"{trans_text if is_non_id else 'id'}{f' [y0={y_base},s={y_scale}]' if (y_base or y_scale) else ''}"[:90]})
        elif local == "style" and len(css_rules) < 32:
            for selector_group, decl_text in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", "".join(elem.itertext()), flags=re.S)):
                if (selector := _SPACE_RE.sub(" ", selector_group).strip()) and len(css_rules) < 32:
                    css_rules.append({"selector": selector[:60], "style": _SPACE_RE.sub(" ", decl_text).strip()[:80]})
        if elem_id:
            if local == "g" and len(groups) < 80:
                groups.append(elem_id)
            if re.search(r"panel|subplot|fig", elem_id, re.I) and len(panels) < 30:
                panels.append(elem_id)
            if local in samples and len(samples[local]) < 20:
                samples[local].append(elem_id)
        if local == "text" and len(texts) < 500 and (label := _SPACE_RE.sub(" ", "".join(elem.itertext())).strip()):
            has_ital = any(
                sub is not elem and isinstance(sub.tag, str) and sub.tag.rsplit("}", 1)[-1].lower() == "tspan"
                and ((sub.attrib.get("font-style") or "").strip().lower() in ("italic", "oblique") or _ITALIC_STYLE_RE.search(sub.attrib.get("style") or ""))
                for sub in elem.iter()
            )
            texts.append({
                "id": elem_id, "text": label[:120],
                "x": elem.attrib.get("x", ""), "y": elem.attrib.get("y", ""),
                "transform": _SPACE_RE.sub(" ", elem.attrib.get("transform") or "").strip()[:90],
                "class": _SPACE_RE.sub(" ", elem.attrib.get("class") or "").strip()[:60],
                "italic_tspan": has_ital,
            })
    return {
        "encoding": codec, "viewBox": root.attrib.get("viewBox", ""), "width": root.attrib.get("width", ""), "height": root.attrib.get("height", ""),
        "panel_ids": panels, "group_ids": groups, "transforms": transforms, "css_rules": css_rules, "comments": comments, "pis": pis,
        "defs_ids": defs_ids, "bezier_path_ids": bezier_ids, "element_counts": counts,
        "sample_ids": {tag_name: vals for tag_name, vals in samples.items() if vals},
        "text_items": texts, "css_classes": sorted(classes)[:40], "has_embedded_raster": raster,
    }


def _ingest_office(path, suffix):
    """Extract DOCX (skip tracked deletions + footnotes) and PPTX slides, tables, charts, notes."""
    is_doc = suffix == ".docx"

    def _num_stem(member):
        hit = re.search(r"(\d+)", Path(member).stem)
        return int(hit.group(1)) if hit else 0

    def _text(node):
        parts, stack = [], [node]
        while stack:
            elem = stack.pop()
            local = _xml_tag(elem)
            if not local or (is_doc and local in ("del", "delText")):
                continue
            parts.append((elem.text or "") if local == "t" else (" " if local in ("tab", "br", "cr") else ""))
            stack.extend(reversed(list(elem)))
        return _SPACE_RE.sub(" ", "".join(parts)).strip()

    def _cache(parent, numeric=False):
        if parent is None:
            return []
        tags = ("numCache", "numLit") if numeric else ("strCache", "strLit", "numCache", "numLit")
        box = next((node for tag_name in tags for node in parent.iter() if _xml_tag(node) == tag_name), None)
        if box is None:
            return []
        pts, is_num = {}, numeric or _xml_tag(box) in ("numCache", "numLit")
        for pnode in (node for node in box.iter() if _xml_tag(node) == "pt"):
            slot = int(raw_idx) if (raw_idx := pnode.attrib.get("idx", "")).isdigit() else len(pts)
            raw_val = ((vnode.text or "").strip() if (vnode := _xml_child(pnode, "v")) is not None else "")
            number = _parse_cell(raw_val, False)[1] if is_num else None
            pts[slot] = (number if number is not None else (raw_val or None)) if is_num else raw_val
        return [pts.get(idx) for idx in range(max(pts, default=-1) + 1)]

    def _non_tbl_paras(node):
        found_lines, stack = [], [node]
        while stack:
            elem = stack.pop()
            local = _xml_tag(elem)
            if local == "tbl":
                continue
            if local == "p":
                if ptext := _text(elem):
                    found_lines.append(ptext)
                continue
            stack.extend(reversed(list(elem)))
        return found_lines

    paras, tables, notes, charts = [], [], [], []
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        members = (["word/document.xml"] if "word/document.xml" in names else []) if is_doc else sorted((name for name in names if re.match(r"^ppt/slides/slide\d+\.xml$", name)), key=_num_stem)
        for member in members:
            root = ElementTree.fromstring(archive.read(member))
            scope = (_xml_child(root, "body") or root) if is_doc else root
            lines = _non_tbl_paras(scope)
            paras.extend(lines if is_doc else ([f"[{Path(member).stem}] {' | '.join(lines)[:500]}"] if lines else []))
            for tnode in (node for node in (scope if is_doc else root.iter()) if _xml_tag(node) == "tbl"):
                rows = [[_text(cell) for cell in row_data if _xml_tag(cell) == "tc"] for row_data in tnode if _xml_tag(row_data) == "tr"]
                if rows:
                    hdr_idx = 1 if (len(rows) >= 2 and len(rows[0]) < len(rows[1])) else 0
                    tables.append(_summarize_table(_dedup_headers(rows[hdr_idx]), rows[hdr_idx + 1:], list(range(hdr_idx + 2, len(rows) + 1))))
        if is_doc and "word/footnotes.xml" in names:
            try:
                for fnode in ElementTree.fromstring(archive.read("word/footnotes.xml")):
                    fid = next((val for attr, val in fnode.attrib.items() if attr.endswith("id")), "")
                    if _xml_tag(fnode) == "footnote" and fid not in ("-1", "0") and (ftext := _text(fnode)):
                        paras.append(f"[footnote] {ftext}")
            except Exception:
                pass
        if not is_doc:
            rel_map = {}
            for rname in names:
                if match := re.match(r"^ppt/slides/_rels/slide(\d+)\.xml\.rels$", rname):
                    for rel_node in ElementTree.fromstring(archive.read(rname)).iter():
                        tgt = (rel_node.attrib.get("Target") or "").strip().replace("\\", "/")
                        if _xml_tag(rel_node) == "Relationship" and tgt and "://" not in tgt:
                            rel_map.setdefault(tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(posixpath.join("ppt/slides", tgt)), int(match.group(1)))
            for cname in sorted((name for name in names if re.match(r"^ppt/charts/chart\d+\.xml$", name)), key=_num_stem)[:30]:
                try:
                    croot = ElementTree.fromstring(archive.read(cname))
                    tnode = next((node for node in croot.iter() if _xml_tag(node) == "title"), None)
                    title = " ".join((node.text or "").strip() for node in (tnode.iter() if tnode is not None else ()) if _xml_tag(node) in ("t", "v") and (node.text or "").strip())
                    plot = next((node for node in croot.iter() if _xml_tag(node) == "plotArea"), croot)
                    ctype = next((_xml_tag(child) for child in plot if _xml_tag(child).endswith("Chart")), "chart")
                    series = []
                    for index, series_node in enumerate((node for node in plot.iter() if _xml_tag(node) == "ser"), 1):
                        tx_node = _xml_child(series_node, "tx")
                        tx_vals = _cache(tx_node, False)
                        vnode = next((node for node in tx_node.iter() if _xml_tag(node) == "v"), None) if tx_node is not None else None
                        sname = str(tx_vals[0]) if (tx_vals and tx_vals[0]) else ((vnode.text or "").strip() if vnode is not None else f"series_{index}")
                        cat_n, val_n = _xml_child(series_node, "cat", "xVal"), _xml_child(series_node, "val", "yVal")
                        cats, vals = _cache(cat_n, cat_n is not None and _xml_tag(cat_n) == "xVal"), _cache(val_n, True)
                        sitem = {"name": sname, "categories": cats, "values": vals, "point_count": len(vals)}
                        if (err_n := _xml_child(series_node, "errBars")) is not None:
                            if ebars := {side: evals for side in ("plus", "minus") for evals in (_cache(_xml_child(err_n, side), True),) if evals}:
                                sitem["error_bars"] = ebars
                        series.append(sitem)
                    charts.append({"chart_file": cname, "slide": rel_map.get(cname), "chart_type": ctype, "title": title, "series": series})
                    base = series[0]["categories"] if series else []
                    if base and all((item["categories"] or base) == base and len(item["values"]) == len(base) for item in series):
                        heads, rows = _dedup_headers(["category", *[item["name"] for item in series]]), [[base[idx], *[item["values"][idx] for item in series]] for idx in range(len(base))]
                    else:
                        heads, rows = ["series", "category", "value"], [[item["name"], item["categories"][idx] if idx < len(item["categories"]) else idx + 1, val] for item in series for idx, val in enumerate(item["values"])]
                    if rows:
                        tables.append({"chart_file": cname, "slide": rel_map.get(cname), "chart_title": title, **_summarize_table(heads, rows, list(range(1, len(rows) + 1)))})
                except Exception:
                    pass
            for nname in sorted((name for name in names if re.match(r"^ppt/notesSlides/notesSlide\d+\.xml$", name)), key=_num_stem):
                try:
                    nroot = ElementTree.fromstring(archive.read(nname))
                    nlines = [
                        ptxt for shape in nroot.iter()
                        if _xml_tag(shape) == "sp"
                        and not any(
                            _xml_tag(item) == "ph" and item.attrib.get("type") == "sldNum"
                            for item in shape.iter()
                        )
                        for pnode in shape.iter() if _xml_tag(pnode) == "p"
                        for ptxt in ("".join(
                            (tnode.text or "") for tnode in pnode.iter() if _xml_tag(tnode) == "t"
                        ).strip(),)
                        if ptxt
                    ]
                    if nlines:
                        notes.append({"slide": rel_map.get(nname, _num_stem(nname) if _num_stem(nname) <= len(members) else None), "notes_file": nname, "text": "\n".join(nlines)[:2000]})
                except Exception:
                    pass
    return {"paragraphs": paras[:100], "tables": tables, **({} if is_doc else {"notes": notes, "charts": charts})}


def extract_all(input_dir: Path, work_dir: Path | None = None, *, ocr_dpi: int = 220) -> dict[str, Any]:
    """Ingest all material files and task/case inline tables into a lossless ledger."""
    root, sources, errors, pdf_stems = Path(input_dir).resolve(), [], 0, {}
    for full, rel_path in _walk_materials(root):
        suffix, blob = full.suffix.lower(), full.read_bytes()
        entry: dict[str, Any] = {"relative_path": rel_path, "ext": suffix, "size_bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(), "kind": "binary", "parse_error": None}
        try:
            if suffix in (".csv", ".tsv"):
                entry.update(kind="table", table=_ingest_delimited(full))
            elif suffix in (".xlsx", ".xlsm", ".xls", ".ods"):
                entry.update(kind="spreadsheet", spreadsheet=_ingest_spreadsheet(full))
            elif suffix == ".pdf":
                base_stem = _safe_stem(full.stem)
                seen_n = pdf_stems.get(base_stem, 0) + 1
                pdf_stems[base_stem] = seen_n
                entry.update(kind="pdf", pdf=_ingest_pdf(full, ocr_dpi=ocr_dpi, work_dir=work_dir, stem_tag=base_stem if seen_n == 1 else f"{base_stem}_{seen_n}"))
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
                        entry["image"] = {"width": image.width, "height": image.height, "mode": image.mode}
            elif suffix in (".txt", ".md"):
                raw_txt = _decode_bytes(blob)[0]
                mtbls = _extract_md_tables(raw_txt, rel_path)
                entry.update(kind="text", text={"preview": raw_txt[:1600], "tables": mtbls}, **({"table": mtbls[0]} if mtbls else {}))
        except Exception as exc:
            errors += 1
            entry["parse_error"] = f"{type(exc).__name__}: {exc}"
        sources.append(entry)

    inline = _extract_inline_tables(root)
    if inline and not any(item["kind"] in ("table", "spreadsheet", "pdf", "svg", "docx", "pptx") or (item["kind"] in ("json", "text") and item.get("table")) for item in sources):
        for table in inline:
            sname = str(table.get("source") or "inline")
            blob = (root / sname).read_bytes() if (root / sname).is_file() else b""
            sources.append({"relative_path": sname, "ext": Path(sname).suffix.lower(), "size_bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(), "kind": "inline_table", "parse_error": None, "table": table})
    status = "ok" if not errors else ("error" if sources and errors == len(sources) else "partial_parse_error")
    ledger = {"input_dir": root.as_posix(), "file_count": len(sources), "error_count": errors, "parse_status": status, "sources": sources, "inline_tables": inline}
    if work_dir is not None:
        _write_json(Path(work_dir).resolve() / "source_ledger.json", ledger)
    return ledger


# --- Compact Markdown stdout formatter ---

def _md_table(headers, rows, cell_cap, max_rows):
    """Render Markdown table; widen single-column three-line PDF tables verbatim."""
    if not headers:
        return []
    limit = max(cell_cap, 160) if len(headers) == 1 else cell_cap

    def _clip(value):
        text = _SPACE_RE.sub(" ", str(value or "")).strip().replace("|", "/")
        return text if len(text) <= limit else text[:max(4, limit - 1)] + "…"

    lines = ["| " + " | ".join(_clip(head) for head in headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for record in rows[:max_rows]:
        lines.append("| " + " | ".join(_clip(cell) for cell in (list(record) + [""] * len(headers))[:len(headers)]) + " |")
    return lines + ([f"({len(rows) - max_rows} more rows)"] if len(rows) > max_rows else [])


def _fmt_table(label, summary, cell_cap, max_groups, prefix=""):
    """Render one tabular summary with NA row IDs and nested-sample replicate hints."""
    def _num(value):
        return "-" if value is None else (f"{value:.4g}" if isinstance(value, float) else str(value))

    heads, rcount, eu_cols = summary["headers"], summary["row_count"], summary.get("eu_decimal_columns") or []
    output = [f"### {label} ({rcount}r x {len(heads)}c)" + (f" eu={','.join(eu_cols)}" if eu_cols else ""), "COLS: " + ", ".join(heads)]
    stat_cols = set(summary["column_stats"])
    shown = [item for item in summary["na_cells"] if item.get("kind") == "explicit" or item["column"] in stat_cols]
    if shown:
        tags = [f"{prefix}R{item['row']}({item['row_id']}):{item['column']}={item['raw_value']}" if item.get("row_id") else f"{prefix}R{item['row']}:{item['column']}={item['raw_value']}" for item in shown[:16]]
        output.append("NA: " + "; ".join(tags) + (f" (+{len(shown) - 16})" if len(shown) > 16 else ""))

    nested_blocks = summary.get("nested_summaries") or []
    if nested_blocks:
        scol = nested_blocks[0]["sample_column"]
        output.append(f"NESTED_SAMPLES (sample_col={scol}): average within {scol} first, then across independent samples (avoid flat technical-replicate pooling).")
        for block in nested_blocks[:2]:
            output.append(f"NESTED {block['value_column']} BY {'+'.join(block['group_by'])} (within {scol}):")
            nrows_md = [[grp["group"], grp["n_samples"], grp["n_rows"], f"{_num(grp['mean'])}±{_num(grp['sd'])}", _num(grp["sem"]), grp["source_rows_range"]] for grp in block["groups"][:max_groups]]
            output.extend(_md_table(["group", "n_samples", "n_rows", "nested_mean±sd", "sem", "rows"], nrows_md, cell_cap, max_groups))

    if rcount <= 25 and summary["rows"]:
        output.extend(_md_table(["row", *heads], [[item["row"], *item["values"]] for item in summary["rows"]], cell_cap, 25))
    elif summary["group_summaries"] and not nested_blocks:
        for block in summary["group_summaries"][:3]:
            output.append(f"GROUP {block['value_column']} BY {'+'.join(block['group_by'])}:")
            md_rows = [
                [
                    grp["group"], grp["n"], f"{_num(grp['mean'])}±{_num(grp['sd'])}",
                    "-" if grp["geomean"] is None else (
                        f"{_num(grp['geomean'])} [{_num(grp['ci95_log_low'])}, {_num(grp['ci95_log_high'])}]"
                    ),
                    f"{_num(grp['median'])} [{_num(grp['q1'])}, {_num(grp['q3'])}]",
                    grp["source_rows_range"],
                ]
                for grp in block["groups"][:max_groups]
            ]
            output.extend(_md_table(["group", "n", "mean±sd", "geomean [ci95]", "median [q1,q3]", "rows"], md_rows, cell_cap, max_groups))
    elif summary["column_stats"] and not nested_blocks:
        stat_rows = [[name, stats["n"], stats["na_count"], f"{_num(stats['mean'])}±{_num(stats['sd'])}", f"{_num(stats['median'])} [{_num(stats['q1'])},{_num(stats['q3'])}]", f"{_num(stats['min'])}..{_num(stats['max'])}"] for name, stats in list(summary["column_stats"].items())[:12]]
        output.extend(_md_table(["column", "n", "na", "mean±sd", "median [q1,q3]", "range"], stat_rows, cell_cap, 12))
    return output


def _select_office_paras(paras, max_count, max_chars, line_cap):
    """Select office paragraphs keeping lead text and statistical/footnote cues."""
    if len(paras) <= max_count:
        ordered = list(paras)
    else:
        lead_n = min(3, max_count)
        picked = list(range(lead_n))
        for idx in range(lead_n, len(paras)):
            if len(picked) < max_count and _OFFICE_STAT_RE.search(paras[idx]):
                picked.append(idx)
        for idx in range(lead_n, len(paras)):
            if len(picked) < max_count and idx not in picked:
                picked.append(idx)
        ordered = [paras[idx] for idx in sorted(picked)]
    selected, used = [], 0
    for para in ordered:
        snippet = para[:line_cap]
        if selected and used + len(snippet) > max_chars:
            if max_chars - used >= 80:
                selected.append(para[:max_chars - used - 1] + "…")
            break
        selected.append(snippet)
        used += len(snippet)
    return selected


def format_compact_stdout(env_profile: dict[str, Any], ledger: dict[str, Any], max_bytes: int = 6144) -> str:
    """Format actionable environment, packages, workorder, and source facts within `max_bytes`."""
    contract, fonts, py_pkgs = env_profile.get("contract") or {}, env_profile.get("fonts") or {}, env_profile.get("python_packages") or {}
    needs_cjk = bool(env_profile.get("needs_cjk"))
    head = [
        f"CASE: {env_profile.get('case_id', '')} | PATH: {env_profile.get('recommended_path')} | STATUS: {ledger['parse_status']} | CJK: {needs_cjk} | CHROMIUM: {bool(env_profile.get('chromium_ok'))}",
        f"FONTS: latin={fonts.get('latin_recommended')} | cjk={fonts.get('cjk_recommended')} ({fonts.get('cjk_recommended_outline')}) | pdf_cjk_via_chromium={bool(needs_cjk and fonts.get('pdf_cjk_via_chromium'))}",
        "PKGS: " + ", ".join(f"{name}={'ok' if py_pkgs.get(name) else 'no'}" for name in _PKGS_SUMMARY),
        "REQUIRED: " + (", ".join(contract.get("required_files") or []) or "none"),
        *(f"{lbl}: " + ", ".join(contract[key_n]) for lbl, key_n in (("OPTIONAL", "optional_files"), ("RESULT_KEYS", "expected_result_keys")) if contract.get(key_n)),
    ]
    workorder = env_profile.get("workorder")
    wo_rel = str(workorder.get("_relative_path") or "") if isinstance(workorder, dict) else ""
    wo_body = {key: val for key, val in workorder.items() if key != "_relative_path"} if (isinstance(workorder, dict) and workorder) else None
    has_inline, rendered = any(item["kind"] == "inline_table" for item in ledger["sources"]), ""
    for cell_cap, max_groups, max_text, max_rows, wo_cap, page_cap in ((72, 24, 700, 120, 2500, 2000), (42, 12, 340, 45, 1600, 1000), (22, 6, 140, 18, 900, 450)):
        lines = list(head)
        if wo_body is not None:
            lines.append(f"WORKORDER ({wo_rel or 'workorder.json'}): {json.dumps(wo_body, ensure_ascii=False)[:wo_cap]}")
        for item in ledger["sources"]:
            rel_path, kind = item["relative_path"], item["kind"]
            if item.get("parse_error"):
                lines.append(f"## {rel_path} [PARSE_ERROR: {item['parse_error']}]")
            elif kind in ("table", "inline_table"):
                lines.extend(_fmt_table(rel_path, item["table"], cell_cap, max_groups))
            elif kind == "spreadsheet":
                book = item["spreadsheet"]
                lines.append(f"## {rel_path} sheets={','.join(book['sheet_names'])}")
                if book["colliding_columns"]:
                    lines.append("COLLIDING_COLUMNS: " + "; ".join(f"{col}->{','.join(names)}" for col, names in book["colliding_columns"].items()))
                for sname, summary in book["sheets"].items():
                    lines.extend(_fmt_table(f"{rel_path}!{sname}", summary, cell_cap, max_groups, f"{sname}!"))
            elif kind == "pdf":
                info = item["pdf"]
                lines.append(f"## {rel_path} ({info['page_count']}p, {len(info['tables'])} tables, ocr_degraded={info['ocr_degraded']})")
                for table in info["tables"]:
                    pages = f"p{table['start_page']}" if table["start_page"] == table["end_page"] else f"p{table['start_page']}-{table['end_page']}"
                    lines.append(f"### {table['table_id']} ({pages}, {table['row_count']}r) {table['caption']}".rstrip())
                    lines.extend(_md_table(table["headers"], table["rows"], cell_cap, max_rows))
                    lines.extend(f"FN: {note[:max_text]}" for note in table["footnotes"][:4])
                if info["pdf_index"]["captions"]:
                    lines.append("CAPTIONS: " + "; ".join(f"p{entry['page']}:{entry['text'][:68]}" for entry in info["pdf_index"]["captions"][:10]))
                if info["pdf_index"].get("italic_terms"):
                    lines.append("ITALICS: " + ", ".join(info["pdf_index"]["italic_terms"][:16]))
                if info.get("rendered_pages"):
                    lines.append("RENDERED_PAGES: " + ", ".join(info["rendered_pages"][:6]))
                lines.extend(f"OCR p{entry['page']} ({entry.get('kind', 'ocr')}):\n{entry['text'][:max(max_text, 900)]}" for entry in info["ocr_pages"][:4])
                if info.get("text_pages"):
                    lines.append("TEXT_PAGES: " + ", ".join(info["text_pages"][:8]))
                for pt_ent in info["page_texts"][:6]:
                    ptxt = str(pt_ent.get("text") or "").strip()
                    if ptxt and (not info["tables"] or re.search(r"table\s*\d|±|\d+\.\d+", ptxt, re.I)):
                        lines.append(f"TEXT p{pt_ent['page']}:\n{ptxt[:page_cap]}")
            elif kind == "svg":
                info = item["svg"]
                lines.append(f"## {rel_path} viewBox={info['viewBox']} size={info['width']}x{info['height']}" + (" [EMBEDDED_RASTER]" if info["has_embedded_raster"] else ""))
                lines.extend(f"{lbl}: " + ", ".join(info[key_n][:12]) for lbl, key_n in (("PANELS", "panel_ids"), ("DEFS", "defs_ids"), ("BEZIER", "bezier_path_ids")) if info.get(key_n))
                lines.extend(f"{lbl}: " + "; ".join(val[:60] for val in info[key_n][:6])[:240] for lbl, key_n in (("COMMENTS", "comments"), ("PIS", "pis")) if info.get(key_n))
                if info.get("transforms"):
                    lines.append("TRANSFORMS: " + "; ".join(f"{entry['id']}={entry['transform']}" for entry in info["transforms"][:8])[:300])
                if info.get("css_rules"):
                    lines.append("CSS: " + "; ".join(f"{rule['selector']}{{{rule['style'][:52]}}}" for rule in info["css_rules"][:(10 if max_text >= 600 else 6)])[:(420 if max_text >= 600 else 280)])
                if info["sample_ids"]:
                    sid_cap = 10 if max_text >= 600 else 6
                    lines.append("IDS: " + "; ".join(f"{tag}:{','.join(ids[:sid_cap])}" for tag, ids in info["sample_ids"].items())[:(520 if max_text >= 600 else 320)])
                if info["text_items"]:
                    txt_cap = 20 if max_text >= 600 else 12
                    tparts = [f"{row['id'] or 't'}{'[i]' if row.get('italic_tspan') else ''}={row['text'][:26]}" for row in info["text_items"][:txt_cap]]
                    lines.append("TEXTS: " + (" | ".join(tparts))[:(720 if max_text >= 600 else 380)] + (f" (+{len(info['text_items']) - txt_cap} more)" if len(info["text_items"]) > txt_cap else ""))
            elif kind in ("docx", "pptx"):
                off = item["office"]
                charts, notes = off.get("charts") or [], off.get("notes") or []
                lines.append(f"## {rel_path} ({len(off['paragraphs'])}p, {len(off['tables'])}t" + (f", {len(charts)}ch, {len(notes)}n)" if kind == "pptx" else ")"))
                para_max, para_chars = (16, 2200) if max_text >= 600 else ((10, 1200) if max_text >= 300 else (6, 650))
                lines.extend("  " + para for para in _select_office_paras(off["paragraphs"], para_max, para_chars, max(max_text, 180)))
                lines.extend(f"  [note s{note.get('slide')}] {note['text'][:(1100 if max_text >= 600 else (560 if max_text >= 300 else 280))]}" for note in notes[:8])
                for index, summary in enumerate(off["tables"], 1):
                    lines.extend(_fmt_table(f"{rel_path}#{summary.get('chart_title') or f'T{index}'}", summary, cell_cap, max_groups))
            elif kind == "json":
                info = item["json"]
                if rel_path == wo_rel and not info.get("tables"):
                    continue
                lines.append(f"## {rel_path} json({info['top_type']},{info['length']}) {','.join(info['top_keys'])}")
                if info.get("metadata"):
                    lines.append("META: " + json.dumps(info["metadata"], ensure_ascii=False)[:max_text])
                for table in info.get("tables") or []:
                    lines.extend(_fmt_table(f"{rel_path}:{table['key_path']}", table, cell_cap, max_groups))
                if not info.get("tables") and info.get("preview"):
                    lines.append("PREVIEW: " + info["preview"][:max_text])
            elif kind == "raster" and item.get("image"):
                img = item["image"]
                lines.append(f"## {rel_path} raster {img['width']}x{img['height']} {img['mode']}")
            elif kind == "text":
                lines.append(f"## {rel_path}: {item['text']['preview'][:max_text]}")
                for index, table in enumerate(item["text"].get("tables") or [], 1):
                    lines.extend(_fmt_table(f"{rel_path}#T{index}", table, cell_cap, max_groups))
        if not has_inline:
            for table in ledger.get("inline_tables") or []:
                lines.extend(_fmt_table(f"{table.get('source', 'inline')}:{table.get('key_path') or table.get('table_index', 1)}", table, cell_cap, max_groups))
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
    return ("\n".join(kept) + "\n") if kept else rendered.encode("utf-8")[:max_bytes].decode("utf-8", "ignore")


def _build_next_hint(profile, ledger, work_dir, out_dir):
    """Build concise postscript cue for PDF, revision, Path-A, or Path-B workflows."""
    sources = ledger.get("sources") or []
    req_files = list((profile.get("contract") or {}).get("required_files") or [])
    req_tables = [fname for fname in req_files if fname.lower().endswith(".json") and "table" in Path(fname).name.lower()]
    if not req_tables and isinstance(profile.get("workorder"), dict):
        seen_mats = {item.get("relative_path", "") for item in sources}
        for match in re.findall(r'"([A-Za-z0-9_./-]*table[A-Za-z0-9_.-]*\.json)"', json.dumps(profile["workorder"], ensure_ascii=False), re.I):
            cleaned = re.sub(r"^(?:\./|/?app/output/|/?output/)+", "", match.replace("\\", "/")).lstrip("/")
            if cleaned and not cleaned.lower().startswith("materials/") and cleaned not in seen_mats and cleaned not in req_tables:
                req_tables.append(cleaned)
    out_prefix = "<OUT>" if (out_dir.as_posix().rstrip("/") or "<OUT>") == "." else (out_dir.as_posix().rstrip("/") or "<OUT>")
    table_paths = ", ".join(f"{out_prefix}/{name.lstrip('/')}" for name in req_tables)
    if any(item.get("kind") == "pdf" for item in sources) and (req_tables or any(item.get("kind") == "pdf" and int((item.get("pdf") or {}).get("page_count") or 0) >= 3 for item in sources)):
        action_hint = f"ONLY WRITE {table_paths}" if req_tables else "ONLY extract PDF tables"
        pdf_shas = ", ".join(f"{item.get('relative_path')}={item.get('sha256')}" for item in sources if item.get("kind") == "pdf" and item.get("sha256"))
        return (
            f"NEXT (<=600 TOK THINKING — THIS TURN {action_hint}; DO NOT PLAN ANY FIGURE/LAYOUT/SCRIPT YET): "
            f"Read ONLY target-table {work_dir.name or 'work'}/pdf_pages/page_*.txt (and p*.png ONLY for image tables; skip distractor/boilerplate pages; NEVER run Get-FileHash or read result.json/output_contract.snapshot.json; PDF SHA-256: {pdf_shas}). "
            f"OMIT excluded cohorts/species/values completely from {table_paths or 'extracted table'} (log exclusions ONLY in result_meta.json['uncertainty']); copy source_quote verbatim preserving ±. Write {table_paths or 'table'} NOW.\n"
        )
    if req_tables:
        return f"TABLE_OUTPUT: {table_paths}\n"
    is_revision = any("revised" in fname.lower() or "update_record" in fname.lower() or "revision_check" in fname.lower() for fname in req_files)
    if is_revision:
        return (
            "NEXT (2-STAGE REVISION — 1 PHASE PER TURN, THINKING <=1,000 TOK): "
            "1) Write build_*.py (~130L) accepting --data-override <csv> & --suffix '' (or '_revised') with FIXED ax_a.set_ylim(...) so unaffected marks & Panel B stay bit-identical; run it ONCE for initial figure + element_mapping.json. "
            "2) Run chart_kit.py update-cell --source <csv> --row <N> --col <C> --value <V> --out <WORK>/revised.csv --out-record <OUT>/update_record.json. "
            "3) Re-run build_*.py --data-override <WORK>/revised.csv --suffix _revised -> revised SVG/PDF/PNG + <WORK>/mapping_revised.json. "
            "4) Chain verify_qa.py check-revision --before-svg <OUT>/<fig>.svg --after-svg <OUT>/<fig>_revised.svg --before-mapping <OUT>/element_mapping.json --after-mapping <WORK>/mapping_revised.json --change-record <OUT>/update_record.json --preserve-ids panel_b --out-json <OUT>/revision_check.json AND verify_qa.py --write-result in ONE command BEFORE read_image.\n"
        )
    if profile.get("recommended_path") == "PATH_B_PRESERVE_EDIT":
        return (
            "NEXT (PATH B — FAST 1-SHOT): Write <WORK>/edit_spec.json (use set_style with 'class_name' to update <style> CSS rules directly so no stale hex remains) & <WORK>/result_meta.json, then run "
            "svg_edit.py apply-edit --spec <WORK>/edit_spec.json --input-dir <IN> --work-dir <WORK> --output-dir <OUT> --meta <WORK>/result_meta.json --require-text '<csv>' --forbid-text '<csv>' --verify "
            "(auto-runs verify_qa.py --write-result). Once verify exits 0, call read_image ONCE on PNG and STOP immediately — zero re-reads, re-runs, or audit scripts.\n"
        )
    if profile.get("recommended_path") == "PATH_A_GENERATE":
        return "NEXT (<=800 TOK THINKING — NO MM/INCH/PT ARITHMETIC OR DESIGN DEBATES, WRITE DRAFT NOW): Use height_mm=max(case height, 100) (only width_mm is checked), ONE shared group palette across panels via ck.assign_series_colors(), 1-row subplots, and ck helpers (plot_lines_ci/plot_heatmap/summarize_nested_samples). Pick the FIRST clean layout immediately; keep lines <= 120 chars & variable names >= 4 chars. Write <OUT>/<script>.py (~120L) now, then CHAIN build_*.py AND verify_qa.py --write-result in ONE command BEFORE read_image.\n"
    return ""


def main(argv: list[str] | None = None) -> int:
    """CLI entry point combining zero-Chromium environment probe and source ingestion."""
    parser = argparse.ArgumentParser(description="Unified probe and source ingestion CLI.")
    for flag in ("--input-dir", "--work-dir", "--output-dir"):
        parser.add_argument(flag, required=True)
    for flag in ("--init-skeleton", "--check-chromium", "--no-chromium", "--json"):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--max-stdout-bytes", type=int, default=6144)
    parser.add_argument("--ocr-dpi", type=int, default=220)
    args = parser.parse_args(argv)

    in_dir, work_dir, out_dir = Path(args.input_dir), Path(args.work_dir), Path(args.output_dir)
    profile = probe_environment(in_dir, work_dir, out_dir, check_chromium=bool(args.check_chromium and not args.no_chromium))
    if args.init_skeleton:
        init_result_skeleton(profile["contract"], out_dir)
    ledger = extract_all(in_dir, work_dir, ocr_dpi=args.ocr_dpi)
    profile["needs_cjk"] = bool(profile["needs_cjk"] or _sources_have_cjk(ledger["sources"]))
    if not profile["needs_cjk"] and isinstance(profile.get("fonts"), dict):
        profile["fonts"]["pdf_cjk_via_chromium"] = False
    work_root = work_dir.resolve()
    env_file, ledger_path = work_root / "env_profile.json", (work_root / "source_ledger.json").as_posix()
    profile.update(parse_status=ledger["parse_status"], ledger_path=ledger_path)
    _write_json(env_file, profile, sort_keys=True)
    if args.json:
        sys.stdout.write(json.dumps({
            "case_id": profile["case_id"], "recommended_path": profile["recommended_path"], "parse_status": ledger["parse_status"],
            "needs_cjk": profile["needs_cjk"], "file_count": ledger["file_count"], "error_count": ledger["error_count"],
            "env_profile_path": env_file.as_posix(), "ledger_path": ledger_path,
        }, ensure_ascii=False, indent=2) + "\n")
    else:
        hint = _build_next_hint(profile, ledger, work_dir, out_dir)
        sys.stdout.write(format_compact_stdout(profile, ledger, max_bytes=max(512, args.max_stdout_bytes - len(hint.encode("utf-8")))) + hint)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
