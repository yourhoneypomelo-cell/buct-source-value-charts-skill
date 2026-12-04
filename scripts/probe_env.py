#!/usr/bin/env python3
"""Step 0: Contract-first environment, font, CLI, and input-contract probe (v1.5)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


def ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


ensure_utf8_stdio()

SKILL_ROOT = Path(__file__).resolve().parent.parent
STYLES_PATH = SKILL_ROOT / "references" / "journal_styles.json"
LATIN_TEST_CHARS = [ord(c) for c in "ABCxyz0123456789.-%()"]
SCIENTIFIC_UNICODE_CHARS = [ord(c) for c in "μ±²×−≤≥"]
CJK_TEST_CHARS = [ord(c) for c in "细胞浓度对照组实验数据"]
DOCKER_CHROMIUM_ARGS = [
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--no-zygote",
    "--font-render-hinting=none",
]
EXCLUDED_TOP_DIRS = {"environment"}
EXCLUDED_ROOT_FILES = {"case.json", "task.md"}
NON_REGULAR_STYLE_TOKENS = ("bold", "italic", "oblique", "light", "thin", "black", "heavy", "condensed", "narrow")


def ensure_writable_mplconfig(work_dir: Path | None = None) -> Path:
    existing = os.environ.get("MPLCONFIGDIR")
    if existing:
        ep = Path(existing)
        try:
            ep.mkdir(parents=True, exist_ok=True)
            probe = ep / ".write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return ep
        except Exception:
            pass
    uid = getattr(os, "getuid", lambda: os.getpid())()
    cands = ([work_dir / ".mplconfig"] if work_dir else []) + [Path(tempfile.gettempdir()) / f"mplconfig_{uid}"]
    for cand in cands:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            os.environ["MPLCONFIGDIR"] = str(cand)
            return cand
        except Exception:
            continue
    return Path(tempfile.gettempdir())


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_print_json(payload: Any) -> None:
    try:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    except UnicodeEncodeError:
        print(json.dumps(payload, ensure_ascii=True, indent=2))


def parse_style_dict(style_str: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (style_str or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def load_styles() -> dict[str, Any]:
    if STYLES_PATH.is_file():
        return json.loads(STYLES_PATH.read_text(encoding="utf-8"))
    return {"font_priority": {"latin": ["Arial", "Liberation Sans", "DejaVu Sans"], "cjk": ["WenQuanYi Micro Hei", "Noto Sans CJK SC", "Noto Sans SC", "Microsoft YaHei", "SimHei"]}}


def walk_material_files(input_dir: Path) -> list[tuple[Path, str]]:
    """Cycle-guarded symlink walk strictly excluding `/input/environment/`."""
    results: list[tuple[Path, str]] = []
    visited: set[tuple[int, int]] = set()
    root = input_dir.resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        cur = Path(dirpath)
        try:
            st = os.stat(cur)
            key = (st.st_dev, st.st_ino)
            if key in visited:
                dirnames[:] = []
                continue
            visited.add(key)
        except OSError:
            dirnames[:] = []
            continue
        rel_dir = cur.relative_to(root)
        dirnames[:] = [
            d for d in sorted(dirnames)
            if not d.startswith(".") and d != "__pycache__" and not (rel_dir == Path(".") and d.lower() in EXCLUDED_TOP_DIRS)
        ]
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            fp = cur / fn
            if rel_dir == Path(".") and fn.lower() in EXCLUDED_ROOT_FILES:
                continue
            if fp.is_file():
                results.append((fp, fp.relative_to(root).as_posix()))
    results.sort(key=lambda item: item[1])
    return results


def _simple_yaml_fallback(text: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    stack: list[tuple[int, Any]] = [(-1, root)]
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if line.startswith("- "):
            val = line[2:].strip().strip('"').strip("'")
            if isinstance(parent, list):
                parent.append(val)
            elif isinstance(parent, dict):
                parent.setdefault("_items", []).append(val)
        elif ":" in line and isinstance(parent, dict):
            k, v = [x.strip().strip('"').strip("'") for x in line.split(":", 1)]
            if not v or v in ("|", ">", "|-", ">-"):
                child: dict[str, Any] = {}
                parent[k] = child
                stack.append((indent, child))
            elif v.startswith("[") and v.endswith("]"):
                parent[k] = [x.strip().strip('"').strip("'") for x in v[1:-1].split(",") if x.strip()]
            else:
                parent[k] = v
    return root


def parse_resources_yaml(yaml_path: Path, input_dir: Path) -> dict[str, Any]:
    if not yaml_path.is_file():
        return {"present": False, "parsed": {}, "font_dirs": [], "schema_paths": [], "raw_preview": ""}
    raw_text = yaml_path.read_text(encoding="utf-8-sig", errors="replace")
    parser_used = "fallback"
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(raw_text)
        parsed: Any = loaded if loaded is not None else {}
        parser_used = "pyyaml"
    except Exception:
        parsed = _simple_yaml_fallback(raw_text)

    font_dirs: list[str] = []
    schema_paths: list[str] = []

    def _walk(obj: Any, hint: str = "") -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                _walk(v, str(k).lower())
        elif isinstance(obj, list):
            for it in obj:
                _walk(it, hint)
        elif isinstance(obj, str):
            val = obj.strip()
            if not val or "\n" in val or len(val) > 300:
                return
            for base in (yaml_path.parent, input_dir):
                cand = Path(val) if Path(val).is_absolute() else (base / val)
                if cand.is_dir() and "font" in hint:
                    p_str = cand.resolve().as_posix()
                    if p_str not in font_dirs:
                        font_dirs.append(p_str)
                elif cand.is_file() and any(t in hint for t in ("schema", "interface", "example", "contract")):
                    p_str = cand.resolve().as_posix()
                    if p_str not in schema_paths:
                        schema_paths.append(p_str)

    _walk(parsed)
    return {
        "present": True,
        "parser": parser_used,
        "parsed": parsed if isinstance(parsed, (dict, list)) else {"value": parsed},
        "font_dirs": font_dirs,
        "schema_paths": schema_paths,
        "raw_preview": raw_text[:1000],
    }


def _inspect_font_file(font_path: str, req_cps: list[int], sci_cps: list[int], face_index: int | None = None) -> dict[str, Any]:
    info: dict[str, Any] = {
        "req_cov": -1.0,
        "sci_cov": -1.0,
        "outline": "unknown",
        "face_index": 0 if face_index is None else int(face_index),
        "is_ttc": Path(font_path).suffix.lower() in (".ttc", ".otc"),
        "sc_face_index": None,
    }
    try:
        from fontTools.ttLib import TTCollection, TTFont  # type: ignore

        p = Path(font_path)
        if not p.is_file():
            return {**info, "req_cov": 0.0, "sci_cov": 0.0}

        def _eval_f(fobj: Any) -> tuple[float, float, str, str]:
            cmap = fobj.getBestCmap() or {}
            r = sum(1 for cp in req_cps if cp in cmap) / max(len(req_cps), 1)
            s = sum(1 for cp in sci_cps if cp in cmap) / max(len(sci_cps), 1)
            outline = "CFF" if ("CFF " in fobj or "CFF2" in fobj) else ("glyf" if "glyf" in fobj else "other")
            fam_str = ""
            try:
                fam_str = " ".join(str(rec.toUnicode()) for rec in fobj["name"].names if rec.nameID in (1, 4, 16))
            except Exception:
                pass
            return r, s, outline, fam_str

        if info["is_ttc"]:
            ttc = TTCollection(str(p), lazy=True)
            try:
                indices = [face_index] if (face_index is not None and 0 <= face_index < len(ttc.fonts)) else list(range(len(ttc.fonts)))
                best: tuple[float, int, float, str, int] | None = None
                for idx in indices:
                    r, s, outline, fam_str = _eval_f(ttc.fonts[idx])
                    is_sc = 1 if any(t in fam_str.lower() for t in (" sc", "hans", "gb", "micro hei", "zen hei", "yahei", "simhei")) else 0
                    key = (round(r, 3), is_sc, 1 if outline == "glyf" else 0, -idx)
                    if best is None or key > (best[0], best[1], 1 if best[3] == "glyf" else 0, -best[4]):
                        best = (round(r, 3), is_sc, round(s, 3), outline, idx)
                if best is not None:
                    info.update({"req_cov": best[0], "sci_cov": best[2], "outline": best[3], "face_index": best[4], "sc_face_index": best[4]})
                return info
            finally:
                ttc.close()

        font = TTFont(str(p), lazy=True)
        try:
            r, s, outline, _ = _eval_f(font)
            info.update({"req_cov": round(r, 3), "sci_cov": round(s, 3), "outline": outline, "face_index": 0})
            return info
        finally:
            font.close()
    except Exception:
        return info


def _is_regular_style(style_str: str, fname: str) -> bool:
    st = (style_str or "").lower()
    if st:
        if any(tok in st for tok in NON_REGULAR_STYLE_TOKENS):
            return False
        for m in re.finditer(r"\b(\d{3})\b", st):
            w = int(m.group(1))
            if w >= 600 or w <= 300:
                return False
        return True
    base = Path(fname).stem.lower()
    return not (any(tok in base for tok in ("bold", "italic", "oblique", "light", "thin", "black")) or re.search(r"(?:^|[-_])(bd|bi|it|ob)$", base))


def _write_linux_fontconfig(work_dir: Path, extra_dirs: list[str]) -> str | None:
    if not sys.platform.startswith("linux"):
        return None
    dirs: list[str] = []
    try:
        import matplotlib  # type: ignore

        mpl_ttf = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
        if mpl_ttf.is_dir():
            dirs.append(mpl_ttf.resolve().as_posix())
    except Exception:
        pass
    local_fonts = work_dir / ".fonts"
    local_fonts.mkdir(parents=True, exist_ok=True)
    dirs.append(local_fonts.resolve().as_posix())
    for d in extra_dirs:
        if d and Path(d).is_dir() and d not in dirs:
            dirs.append(d)
    cache_dir = work_dir / ".fc-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    conf_path = work_dir / ".fonts.conf"
    dir_lines = "\n".join(f"  <dir>{d}</dir>" for d in dirs)
    conf_path.write_text(
        '<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n<fontconfig>\n'
        '  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>\n'
        f"  <cachedir>{cache_dir.resolve().as_posix()}</cachedir>\n{dir_lines}\n</fontconfig>\n",
        encoding="utf-8",
    )
    return conf_path.resolve().as_posix()


def probe_fonts(styles: dict[str, Any], work_dir: Path | None = None, extra_font_dirs: list[str] | None = None) -> dict[str, Any]:
    ensure_writable_mplconfig(work_dir)
    latin_prio = styles.get("font_priority", {}).get("latin", ["Arial", "Liberation Sans", "DejaVu Sans"])
    cjk_prio = styles.get("font_priority", {}).get("cjk", ["WenQuanYi Micro Hei", "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei", "SimHei"])
    by_name: dict[str, list[tuple[str, str, int | None]]] = {}
    try:
        from matplotlib import font_manager  # type: ignore

        for fe in font_manager.fontManager.ttflist:
            st = f"{getattr(fe, 'style', '')} {getattr(fe, 'weight', '')}".strip()
            lst = by_name.setdefault(fe.name, [])
            if all(e[0] != fe.fname for e in lst):
                lst.append((fe.fname, st, None))
    except Exception:
        pass

    fontconfig_file = _write_linux_fontconfig(work_dir, extra_font_dirs or []) if work_dir is not None else None
    fc_env = {**os.environ, **({"FONTCONFIG_FILE": fontconfig_file} if fontconfig_file else {})}
    if shutil.which("fc-list"):
        try:
            out = subprocess.check_output(["fc-list", "-f", "%{file}\t%{family}\t%{style}\t%{index}\n"], env=fc_env, text=True, encoding="utf-8", errors="replace", timeout=8)
            for line in out.splitlines():
                parts = line.split("\t")
                if len(parts) < 2:
                    continue
                fpath, fams = parts[0].strip(), parts[1].strip()
                style_s = parts[2].strip() if len(parts) >= 3 else ""
                idx_val = int(parts[3].strip()) if (len(parts) >= 4 and parts[3].strip().isdigit()) else None
                if not fpath or not Path(fpath).is_file():
                    continue
                for fam in (x.strip() for x in fams.split(",") if x.strip()):
                    lst = by_name.setdefault(fam, [])
                    if all((e[0], e[2]) != (fpath, idx_val) for e in lst):
                        lst.append((fpath, style_s, idx_val))
        except Exception:
            pass

    def _pick(cands: list[str], req_cps: list[int], is_cjk: bool = False) -> list[dict[str, Any]]:
        all_names = list(by_name.keys())
        ordered: list[str] = []
        for cand in cands:
            for n in all_names:
                if n.lower() == cand.lower() and n not in ordered:
                    ordered.append(n)
            for n in all_names:
                if cand.lower() in n.lower() and n not in ordered:
                    ordered.append(n)
        if is_cjk:
            hints = ("wenquanyi", "noto sans cjk", "noto sans sc", "source han", "yahei", "simhei", "simsun", "heiti", "songti", "dengxian", "pingfang", "kaiti", "fangsong", "droid sans fallback")
            for n in all_names:
                if any(h in n.lower() for h in hints) and n not in ordered:
                    ordered.append(n)
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        for name in ordered:
            if name in seen or not by_name.get(name):
                continue
            entries = by_name[name]
            chosen = next((e for e in entries if _is_regular_style(e[1], e[0])), entries[0])
            meta = _inspect_font_file(chosen[0], req_cps, SCIENTIFIC_UNICODE_CHARS, face_index=chosen[2])
            cov = float(meta["req_cov"])
            if cov >= 0.9 or (cov < 0 and name in cands):
                seen.add(name)
                found.append({
                    "family": name, "path": chosen[0], "face_index": meta["face_index"],
                    "is_ttc": meta["is_ttc"], "outline": meta["outline"],
                    "required_coverage": cov if cov >= 0 else None,
                    "sci_unicode_coverage": meta["sci_cov"] if meta["sci_cov"] >= 0 else None,
                })
                if len(found) >= 6:
                    break
        if is_cjk:
            found.sort(key=lambda it: (0 if (it["outline"] == "glyf" and it["face_index"] == 0) else (1 if it["outline"] == "glyf" else 2), ordered.index(it["family"]) if it["family"] in ordered else 999))
        return found[:5]

    latin_fonts = _pick(latin_prio, LATIN_TEST_CHARS, False)
    cjk_fonts = _pick(cjk_prio, CJK_TEST_CHARS, True)
    extracted_cjk_ttf: str | None = None
    cjk_ttf_path: str | None = None
    pdf_cjk_via_chromium = False
    if cjk_fonts:
        top = cjk_fonts[0]
        if top["outline"] == "glyf" and top["is_ttc"] and int(top["face_index"]) > 0 and work_dir is not None:
            try:
                from fontTools.ttLib import TTCollection  # type: ignore
                from matplotlib import font_manager  # type: ignore

                fdir = work_dir / ".fonts"
                fdir.mkdir(parents=True, exist_ok=True)
                out_ttf = fdir / "cjk_sc_extracted.ttf"
                ttc = TTCollection(top["path"])
                try:
                    ttc.fonts[int(top["face_index"])].save(str(out_ttf))
                finally:
                    ttc.close()
                font_manager.fontManager.addfont(str(out_ttf))
                extracted_cjk_ttf = out_ttf.resolve().as_posix()
            except Exception:
                pdf_cjk_via_chromium = True
        elif top["outline"] == "CFF":
            pdf_cjk_via_chromium = True
        elif top["outline"] == "glyf" and Path(top["path"]).is_file():
            cjk_ttf_path = Path(top["path"]).resolve().as_posix()
            try:
                from matplotlib import font_manager  # type: ignore
                from matplotlib.font_manager import FontProperties  # type: ignore

                try:
                    font_manager.findfont(FontProperties(family=top["family"]), fallback_to_default=False)
                except Exception:
                    font_manager.fontManager.addfont(cjk_ttf_path)
                    font_manager.findfont(FontProperties(family=top["family"]), fallback_to_default=False)
            except Exception:
                pdf_cjk_via_chromium = True

    latin_chain = list(dict.fromkeys([x["family"] for x in latin_fonts[:2]] + ["DejaVu Sans"]))[:4]
    cjk_chain = list(dict.fromkeys([x["family"] for x in cjk_fonts[:2]] + latin_chain[:2]))[:4]
    return {
        "latin_recommended": latin_chain[0] if latin_chain else "DejaVu Sans",
        "cjk_recommended": cjk_fonts[0]["family"] if cjk_fonts else None,
        "cjk_recommended_outline": cjk_fonts[0]["outline"] if cjk_fonts else None,
        "pdf_cjk_via_chromium": pdf_cjk_via_chromium,
        "extracted_cjk_ttf": extracted_cjk_ttf,
        "cjk_ttf_path": cjk_ttf_path,
        "fontconfig_file": fontconfig_file,
        "latin_candidates": latin_fonts[:3],
        "cjk_candidates": cjk_fonts[:3],
        "font_fallback_chain_latin": latin_chain,
        "font_fallback_chain_cjk": cjk_chain,
    }


def _find_system_chromium() -> str | None:
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return found
    for root in (os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), "/ms-playwright", "/opt/playwright"):
        if root and Path(root).is_dir():
            for pat in ("chromium-*/chrome-linux/chrome", "chromium_headless_shell-*/chrome-linux/headless_shell"):
                matches = sorted(Path(root).glob(pat))
                if matches:
                    return str(matches[-1])
    return None


def launch_chromium_safe(playwright_obj: Any, fontconfig_file: str | None = None) -> Any:
    """Launch Chromium safely on Linux root Docker (merged FONTCONFIG_FILE, NO --disable-software-rasterizer)."""
    launch_kw: dict[str, Any] = {"headless": True}
    if sys.platform.startswith("linux"):
        launch_kw["args"] = list(DOCKER_CHROMIUM_ARGS)
        env = dict(os.environ)
        if fontconfig_file and Path(fontconfig_file).is_file():
            env["FONTCONFIG_FILE"] = str(fontconfig_file)
        tmp_home = Path(tempfile.gettempdir()) / f"svc_chrome_home_{os.getpid()}"
        tmp_home.mkdir(parents=True, exist_ok=True)
        for ev, sub in (("HOME", tmp_home), ("XDG_CONFIG_HOME", tmp_home / ".config"), ("XDG_CACHE_HOME", tmp_home / ".cache")):
            cur_v = env.get(ev, "")
            if not cur_v or not os.access(cur_v, os.W_OK):
                sub.mkdir(parents=True, exist_ok=True)
                env[ev] = str(sub)
        launch_kw["env"] = env
    else:
        launch_kw["args"] = ["--font-render-hinting=none"]
    try:
        return playwright_obj.chromium.launch(**launch_kw)
    except Exception:
        sys_exe = _find_system_chromium()
        if sys_exe:
            launch_kw["executable_path"] = sys_exe
            return playwright_obj.chromium.launch(**launch_kw)
        raise


def probe_packages_and_clis(fontconfig_file: str | None = None) -> dict[str, Any]:
    py_mods = ["matplotlib", "numpy", "pandas", "scipy", "PIL", "lxml", "fitz", "pdfplumber", "pypdf", "openpyxl", "xlrd", "pptx", "docx", "playwright", "fontTools", "pytesseract", "seaborn", "yaml"]
    pkgs = {m: bool(importlib.util.find_spec(m)) for m in py_mods}
    cli_names = ["pdftotext", "pdftoppm", "pdffonts", "pdfinfo", "tesseract", "rsvg-convert", "inkscape", "soffice", "libreoffice", "xelatex", "pdflatex", "fc-list", "fc-match"]
    clis = {c: (shutil.which(c) is not None) for c in cli_names}
    pw_ok, pw_pdf_ok, pw_err = False, False, None
    if pkgs["playwright"]:
        try:
            from playwright.sync_api import sync_playwright  # type: ignore

            with sync_playwright() as p:
                browser = launch_chromium_safe(p, fontconfig_file=fontconfig_file)
                try:
                    page = browser.new_page(viewport={"width": 320, "height": 120})
                    page.set_default_timeout(12000)
                    page.route("**/*", lambda r: r.abort() if r.request.url.startswith(("http://", "https://")) else r.continue_())
                    page.set_content("<!doctype html><html><body style='margin:0;background:#fff;'><svg width='100' height='30' viewBox='0 0 100 30'><text x='5' y='20' font-size='12'>A测</text></svg></body></html>", wait_until="load")
                    w = page.evaluate("async () => { await document.fonts.ready; const t = document.querySelector('svg text'); return t ? t.getBoundingClientRect().width : 0; }")
                    pw_ok = float(w or 0) > 0.0
                    pdf_b = page.pdf(width="50mm", height="20mm", page_ranges="1", print_background=True)
                    pw_pdf_ok = bool(pdf_b and pdf_b.startswith(b"%PDF"))
                finally:
                    browser.close()
        except Exception as exc:
            pw_err = f"{type(exc).__name__}: {exc}"

    cascade = [b for b, ok in (("playwright_chromium", pw_ok and pw_pdf_ok), ("rsvg-convert", clis["rsvg-convert"]), ("inkscape", clis["inkscape"]), ("fitz", pkgs["fitz"])) if ok]
    return {
        "python_version": platform.python_version(),
        "os": platform.system(),
        "python_packages": pkgs,
        "cli_tools": clis,
        "playwright_launch_ok": pw_ok,
        "playwright_pdf_ok": pw_pdf_ok,
        "playwright_chromium_ready": pw_ok,
        "playwright_error": pw_err,
        "recommended_generated_chart_backend": "matplotlib_dual_export" if pkgs["matplotlib"] else "svg_only",
        "recommended_edited_svg_export_cascade": cascade,
    }


def _extract_advisory_task_hints(task_text: str) -> dict[str, Any]:
    hints: dict[str, Any] = {}
    m_mm = re.search(r"(\d+(?:\.\d+)?)\s*mm\b", task_text, re.IGNORECASE)
    if m_mm:
        hints["mentioned_width_mm"] = float(m_mm.group(1))
    elif (m_cm := re.search(r"(\d+(?:\.\d+)?)\s*cm\b", task_text, re.IGNORECASE)):
        hints["mentioned_width_mm"] = round(float(m_cm.group(1)) * 10.0, 2)
    if (m_dpi := re.search(r"(\d{3,4})\s*dpi\b", task_text, re.IGNORECASE)):
        hints["mentioned_dpi"] = int(m_dpi.group(1))
    if re.search(r"\bpptx\b|powerpoint", task_text, re.IGNORECASE):
        hints["mentions_pptx"] = True
    return hints


def resolve_contract_aliases(case_data: dict[str, Any]) -> dict[str, Any]:
    oc = case_data.get("output_contract") or {}
    rschema = case_data.get("result_schema") or {}
    fspec = case_data.get("figure_spec") or {}
    cons = dict(case_data.get("constraints") or {})
    req_files = [str(f) for f in (oc.get("required_files") or case_data.get("deliverables") or case_data.get("expected_outputs") or case_data.get("required_outputs") or []) if str(f).strip()]
    if "result.json" not in req_files:
        req_files.append("result.json")
    req_keys = [str(k) for k in (oc.get("required_result_keys") or rschema.get("required") or rschema.get("required_fields") or case_data.get("required_result_keys") or []) if str(k).strip()]
    w_mm = cons.get("target_width_mm") if cons.get("target_width_mm") is not None else cons.get("width_mm")
    if w_mm is None:
        if fspec.get("width_mm") is not None:
            w_mm = float(fspec["width_mm"])
        elif fspec.get("width_cm") is not None:
            w_mm = round(float(fspec["width_cm"]) * 10.0, 3)
        elif case_data.get("width_mm") is not None:
            w_mm = float(case_data["width_mm"])
    if w_mm is not None:
        cons.setdefault("width_mm", float(w_mm))
    frozen = cons.get("frozen_untouched_ids") or cons.get("preserve_ids") or case_data.get("preserve_ids") or []
    if frozen and "frozen_untouched_ids" not in cons:
        cons["frozen_untouched_ids"] = list(frozen)
    return {"required_files": req_files, "required_result_keys": req_keys, "constraints": cons}


def inspect_input_contract(input_dir: Path) -> dict[str, Any]:
    case_path = input_dir / "case.json"
    case_data = json.loads(case_path.read_text(encoding="utf-8-sig")) if case_path.is_file() else {}
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8-sig", errors="replace") if task_path.is_file() else ""
    env_dir = input_dir / "environment"
    environment_files: list[str] = []
    if env_dir.is_dir():
        for dp, _, fns in os.walk(env_dir, followlinks=False):
            for fn in sorted(fns):
                environment_files.append((Path(dp) / fn).relative_to(input_dir).as_posix())
    resources_info = parse_resources_yaml(env_dir / "resources.yaml", input_dir)

    materials: list[dict[str, Any]] = []
    material_cjk = False
    for fp, rel in walk_material_files(input_dir):
        ext, size_b = fp.suffix.lower(), fp.stat().st_size
        materials.append({"relpath": rel, "abs_path": fp.resolve().as_posix(), "ext": ext, "size_bytes": size_b, "sha256": sha256_file(fp)})
        if not material_cjk and ext in (".csv", ".tsv", ".json", ".svg", ".txt", ".md") and size_b < 512_000:
            try:
                if any("\u4e00" <= ch <= "\u9fff" for ch in fp.read_bytes()[:4096].decode("utf-8", errors="ignore")):
                    material_cjk = True
            except Exception:
                pass

    exts = {m["ext"] for m in materials}
    modalities = [k for k, ok in (("table", bool(exts & {".csv", ".tsv", ".xlsx", ".xls", ".json"})), ("svg", ".svg" in exts), ("pdf", ".pdf" in exts), ("office", bool(exts & {".docx", ".pptx"}))) if ok]
    mode_hint, task_low = str(case_data.get("mode") or "").lower(), task_text.lower()
    is_edit = "edit" in mode_hint or (".svg" in exts and ("preserve" in task_low or "编辑" in task_text or "保留" in task_text))
    archetype = "preserve_edit_svg" if is_edit else ("extract_from_pdf" if (".pdf" in exts and not (exts & {".csv", ".tsv", ".xlsx", ".xls"})) else ("create_from_table" if (exts & {".csv", ".tsv", ".xlsx", ".xls", ".json"}) else "general_scientific_figure"))
    needs_cjk = "zh" in str(case_data.get("language") or "").lower() or any("\u4e00" <= ch <= "\u9fff" for ch in task_text) or material_cjk
    resolved = resolve_contract_aliases(case_data)
    return {
        "case_id": case_data.get("case_id", input_dir.name),
        "workorder": case_data.get("workorder", "source_value_chart"),
        "mode": case_data.get("mode", archetype),
        "detected_archetype": archetype,
        "input_modalities": modalities,
        "is_edit_task": is_edit,
        "language": case_data.get("language", "zh-CN" if needs_cjk else "en"),
        "needs_cjk": needs_cjk,
        "constraints": resolved["constraints"],
        "required_files": resolved["required_files"],
        "required_result_keys": resolved["required_result_keys"],
        "advisory_hints": _extract_advisory_task_hints(task_text),
        "materials": materials,
        "environment_files": environment_files,
        "resources_yaml": resources_info,
        "has_task_md": task_path.is_file(),
        "has_resources_yaml": resources_info["present"],
        "case_json_raw": case_data,
    }


def write_skeleton_result(output_dir: Path, contract: dict[str, Any], parse_status: str = "ok") -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    res_path = output_dir / "result.json"
    if res_path.is_file() and res_path.stat().st_size > 10:
        try:
            existing = json.loads(res_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and existing.get("status") == "complete":
                return res_path
        except Exception:
            pass
    req = contract.get("required_files") or []
    src_records = [{"file": m["relpath"], "sha256": m["sha256"], "size_bytes": m["size_bytes"]} for m in contract["materials"]]
    defaults: dict[str, Any] = {
        "case_id": contract["case_id"], "parse_status": parse_status, "case_status": "incomplete", "status": "incomplete",
        "editable_source": next((f for f in req if f.lower().endswith(".svg")), ""),
        "exported_files": [], "deliverables": [], "sources": src_records, "source_records": src_records,
        "element_mapping": {},
        "element_mapping_path": next((f for f in req if "mapping" in f.lower() and f.lower().endswith(".json")), ""),
        "edit_diff_path": next((f for f in req if "diff" in f.lower() and f.lower().endswith(".json")), ""),
        "extracted_table_path": next((f for f in req if "table" in f.lower() and f.lower().endswith(".json")), ""),
        "export_checks": {"verified": False, "note": "Initial skeleton; final QA pending."},
        "verification": {"all_gates_passed": False, "gates": {}},
        "change_log": ["Initialized skeleton result.json via probe_env.py"],
        "uncertainty": ["Figure generation and 6-gate verification have not yet completed."],
        "missing_information": [], "anomalies_detected": [], "preserved_regions": [], "extracted_cohort": {},
    }
    skeleton: dict[str, Any] = {"case_id": contract["case_id"]}
    for k in contract["required_result_keys"]:
        skeleton[k] = defaults.get(k, [])
    for k in ("parse_status", "case_status", "status", "sources", "export_checks", "verification", "uncertainty", "change_log"):
        skeleton.setdefault(k, defaults[k])
    res_path.write_text(json.dumps(skeleton, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return res_path


def _compact_stdout(compact: dict[str, Any], max_bytes: int = 5400) -> dict[str, Any]:
    if len(json.dumps(compact, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= max_bytes:
        return compact
    trimmed = dict(compact)
    if "constraints" in trimmed:
        trimmed.pop("constraints", None)
        if len(json.dumps(trimmed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= max_bytes:
            return trimmed
    sl = trimmed.get("source_ledger")
    if isinstance(sl, dict) and isinstance(sl.get("sources"), list):
        slim = [{k: v for k, v in s.items() if k != "pages_text_preview"} for s in sl["sources"]]
        trimmed["source_ledger"] = {**sl, "sources": slim}
        if len(json.dumps(trimmed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= max_bytes:
            return trimmed
        slim2 = [{k: v for k, v in s.items() if k not in ("rows", "pages_text_preview", "merged_tables")} for s in sl["sources"]]
        trimmed["source_ledger"] = {**sl, "sources": slim2, "stdout_note": "Full tables/text saved in source_ledger.json"}
    return trimmed


def main() -> int:
    ap = argparse.ArgumentParser(description="Probe contract, materials, fonts, and tools in one step.")
    ap.add_argument("--input-dir", required=True)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--output-dir", required=True)
    ap.add_argument("--init-skeleton", action="store_true")
    ap.add_argument("--extract", action="store_true")
    args = ap.parse_args()

    input_dir, work_dir, output_dir = Path(args.input_dir).resolve(), Path(args.work_dir).resolve(), Path(args.output_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    ensure_writable_mplconfig(work_dir)

    styles = load_styles()
    contract = inspect_input_contract(input_dir)
    fonts = probe_fonts(styles, work_dir=work_dir, extra_font_dirs=(contract.get("resources_yaml") or {}).get("font_dirs") or [])
    env = probe_packages_and_clis(fontconfig_file=fonts.get("fontconfig_file"))

    parse_status = "ok"
    ledger_summary: dict[str, Any] | None = None
    if args.extract:
        scripts_dir = Path(__file__).resolve().parent
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import extract_source

        ledger = extract_source.extract_all(input_dir)
        parse_status = str(ledger.get("parse_status") or "ok")
        ledger_path = work_dir / "source_ledger.json"
        ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        src_summaries = []
        for s in ledger["sources"]:
            ex = s.get("extracted") or {}
            item: dict[str, Any] = {"relpath": s["relpath"], "kind": ex.get("kind"), "sha256": s["sha256"]}
            if ex.get("kind") == "table":
                item.update({"headers": ex.get("headers"), "row_count": ex.get("row_count")})
                if (ex.get("row_count") or 0) <= 20:
                    item["rows"] = ex.get("rows")
            elif ex.get("kind") == "workbook":
                item["sheets"] = [{"sheet": sh["sheet"], "rows": sh["row_count"], "headers": sh["headers"]} for sh in ex.get("sheets", [])]
            elif ex.get("kind") == "svg":
                item.update({"viewBox": ex.get("viewBox"), "width": ex.get("width"), "height": ex.get("height"), "layers": [ly["id"] for ly in ex.get("layers", [])[:25]], "text_count": ex.get("text_count")})
            elif ex.get("kind") == "pdf":
                item.update({
                    "page_count": ex.get("page_count"), "ocr_used": ex.get("ocr_used"),
                    "merged_tables": ex.get("merged_tables") or ex.get("tables", [])[:2],
                    "italic_spans_by_page": {str(pg["page"]): pg.get("italic_spans", [])[:15] for pg in ex.get("pages", [])[:4]},
                    "pages_text_preview": {str(pg["page"]): str(pg.get("text") or "")[:650] for pg in ex.get("pages", [])[:3]},
                })
            src_summaries.append(item)
        ledger_summary = {"ledger_path": ledger_path.as_posix(), "parse_status": parse_status, "missing_cells_total": ledger["missing_cells_total"], "missing_cells": ledger["missing_cells"][:12], "sources": src_summaries}

    skeleton_path = write_skeleton_result(output_dir, contract, parse_status=parse_status).as_posix() if args.init_skeleton else None
    report = {
        "skill_root": SKILL_ROOT.as_posix(), "input_dir": input_dir.as_posix(), "work_dir": work_dir.as_posix(),
        "output_dir": output_dir.as_posix(), "parse_status": parse_status,
        "contract": {k: v for k, v in contract.items() if k != "case_json_raw"},
        "fonts": fonts, "environment": env, "skeleton_result_json": skeleton_path,
        "ledger_path": ledger_summary["ledger_path"] if ledger_summary else None,
    }
    out_probe = work_dir / "env_probe.json"
    out_probe.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    compact: dict[str, Any] = {
        "probe_file": out_probe.as_posix(), "case_id": contract["case_id"], "detected_archetype": contract["detected_archetype"],
        "input_modalities": contract["input_modalities"], "needs_cjk": contract["needs_cjk"], "parse_status": parse_status,
        "required_files": contract["required_files"], "required_result_keys": contract["required_result_keys"],
        "constraints": contract["constraints"],
        "materials": [{"relpath": m["relpath"], "ext": m["ext"], "bytes": m["size_bytes"], "sha256": m["sha256"]} for m in contract["materials"]],
        "latin_font": fonts["latin_recommended"], "cjk_font": fonts["cjk_recommended"], "pdf_cjk_via_chromium": fonts["pdf_cjk_via_chromium"],
        "playwright_chromium_ready": env["playwright_chromium_ready"], "edited_svg_export_cascade": env["recommended_edited_svg_export_cascade"],
        "skeleton_result_json": skeleton_path,
    }
    if ledger_summary is not None:
        compact["source_ledger"] = ledger_summary
    out_obj = _compact_stdout(compact)
    try:
        print(json.dumps(out_obj, ensure_ascii=False, separators=(",", ":")))
    except UnicodeEncodeError:
        print(json.dumps(out_obj, ensure_ascii=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
