#!/usr/bin/env python3
"""Step 0: Contract-first environment, font, CLI, and input-contract probe (v2.1)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, hashlib, importlib.util, json, math, os, platform, re, shutil, subprocess, tempfile, zipfile
from pathlib import Path
from typing import Any

def ensure_utf8_stdio() -> None:
  for s in (sys.stdout, sys.stderr):
    try:
      if hasattr(s, "reconfigure"): s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass

ensure_utf8_stdio()

SKILL_ROOT = Path(__file__).resolve().parent.parent
STYLES_PATH = SKILL_ROOT / "references" / "journal_styles.json"
LATIN_TEST_CHARS = [ord(c) for c in "ABCxyz0123456789.-%()"]
SCIENTIFIC_UNICODE_CHARS = [ord(c) for c in "αβγΔ°μ±²×−≤≥"]
CJK_TEST_CHARS = [ord(c) for c in "细胞浓度对照组实验数据"]
DOCKER_CHROMIUM_ARGS = ["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--no-zygote", "--font-render-hinting=none"]
EXCLUDED_TOP_DIRS = {"environment"}
EXCLUDED_ROOT_FILES = {"case.json", "task.md"}
NON_REGULAR_STYLE_TOKENS = tuple("bold italic oblique light thin black heavy condensed narrow".split())

def ensure_writable_mplconfig(work_dir: Path | None = None) -> Path:
  if (ex := os.environ.get("MPLCONFIGDIR")):
    ep = Path(ex)
    try:
      ep.mkdir(parents=True, exist_ok=True); p = ep / ".write_test"; p.write_text("ok", encoding="utf-8"); p.unlink(missing_ok=True); return ep
    except Exception: pass
  uid = getattr(os, "getuid", lambda: os.getpid())()
  for cand in ([work_dir / ".mplconfig"] if work_dir else []) + [Path(tempfile.gettempdir()) / f"mplconfig_{uid}"]:
    try: cand.mkdir(parents=True, exist_ok=True); os.environ["MPLCONFIGDIR"] = str(cand); return cand
    except Exception: continue
  return Path(tempfile.gettempdir())

def sha256_file(path: Path) -> str:
  h = hashlib.sha256()
  with path.open("rb") as f:
    for chunk in iter(lambda: f.read(65536), b""): h.update(chunk)
  return h.hexdigest()

def _atomic_write_text(path: Path, text: str) -> None:
  """Write UTF-8 LF text atomically via a same-directory temp file and os.replace."""
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp_path: str | None = None
  try:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp", delete=False) as tf:
      tmp_path = tf.name; tf.write(text); tf.flush()
      try: os.fsync(tf.fileno())
      except OSError: pass
    os.replace(tmp_path, path); tmp_path = None
  finally:
    if tmp_path:
      try: os.unlink(tmp_path)
      except OSError: pass

_PROTECTED_KEYS = frozenset("probe_file ledger_path case_id parse_status case_status status detected_archetype needs_cjk constraints required_files required_result_keys all_gates_passed tier_a_blockers tier_b_warnings failed_gates next_action source_count missing_cells_total sha256 python_packages".split())
_ATOMIC_KEYS = frozenset("constraints required_files required_result_keys failed_gates".split())
_FILE_META = frozenset("description note notes comment type schema properties required_result_keys result_keys format title id version optional optional_files optional_outputs".split())

def _has_cjk(text: str) -> bool:
  return any("\u4e00" <= ch <= "\u9fff" for ch in text)

def _bytes_has_cjk(raw: bytes) -> bool:
  encs = (("utf-32",) if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")) else (("utf-16",) if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ())) + ("utf-8-sig", "gb18030")
  for enc in encs:
    try: return _has_cjk(raw.decode(enc))
    except UnicodeDecodeError as exc:
      if exc.start > 0 and exc.end == len(raw) and ("unexpected end" in exc.reason or "truncated" in exc.reason):
        try: return _has_cjk(raw[:exc.start].decode(enc))
        except UnicodeDecodeError: pass
  return _has_cjk(raw.decode("utf-8", errors="ignore"))

def _obj_has_cjk(obj: Any) -> bool:
  if isinstance(obj, str): return _has_cjk(obj)
  if isinstance(obj, dict): return any(_obj_has_cjk(k) or _obj_has_cjk(v) for k, v in obj.items())
  return isinstance(obj, list) and any(_obj_has_cjk(x) for x in obj)

def _drop_keys(obj: Any, drop: set[str]) -> Any:
  return {k: _drop_keys(v, drop) for k, v in obj.items() if k not in drop} if isinstance(obj, dict) else ([_drop_keys(x, drop) for x in obj] if isinstance(obj, list) else obj)

def _shrink_json(obj: Any, ms: int, ml: int, ascii_only: bool, key: str = "") -> Any:
  if key in _ATOMIC_KEYS: return obj
  if isinstance(obj, dict): return {k: _shrink_json(v, ms, ml, ascii_only, k) for k, v in obj.items()}
  if isinstance(obj, list): return [_shrink_json(x, ms, ml, ascii_only) for x in obj[:ml]]
  if isinstance(obj, str) and key not in _PROTECTED_KEYS and len(obj) > ms:
    suf = "..." if ascii_only else "…"
    return obj[: max(1, ms - len(suf))] + suf
  return obj

def _fit_compact_json(obj: Any, compact_max: int, ascii_only: bool = False) -> str:
  budget = max(int(compact_max) - 1, 24)
  enc = lambda v: json.dumps(v, ensure_ascii=ascii_only, separators=(",", ":"))
  fits = lambda s: len(s.encode("utf-8")) <= budget
  if fits(s := enc(obj)): return s
  cur = obj
  for drop in ({"pages_text_preview"}, {"preview_rows"}, {"rows"}, {"merged_tables", "italic_spans_by_page"}):
    cur = _drop_keys(cur, drop)
    if fits(s := enc(cur)): return s
  for ms, ml in ((400, 40), (200, 20), (120, 12), (80, 6), (48, 3), (24, 1)):
    cur = _shrink_json(cur, ms, ml, ascii_only)
    if fits(s := enc(cur)): return s
  if isinstance(cur, dict):
    trimmed = dict(cur)
    for keep_prot in (True, False):
      while (cands := [k for k in trimmed if (not keep_prot or k not in _PROTECTED_KEYS)]):
        trimmed.pop(max(cands, key=lambda k: len(enc(trimmed[k]).encode("utf-8"))), None)
        for cand_d in ({**trimmed, "stdout_truncated": True}, trimmed):
          if fits(s := enc(cand_d)): return s
  return '{"truncated":true}'

def safe_print_json(obj: Any, compact_max: int | None = None) -> None:
  for asc in (False, True):
    try:
      print(_fit_compact_json(obj, compact_max, asc) if compact_max is not None else json.dumps(obj, ensure_ascii=asc, indent=2)); return
    except UnicodeEncodeError: continue

def parse_style_dict(style_str: str) -> dict[str, str]:
  return {k.strip().lower(): v.strip() for p in (style_str or "").split(";") if ":" in p for k, v in (p.split(":", 1),)}

def load_styles() -> dict[str, Any]:
  if STYLES_PATH.is_file(): return json.loads(STYLES_PATH.read_text(encoding="utf-8"))
  return {"font_priority": {"latin": ["Arial", "Liberation Sans", "DejaVu Sans"], "cjk": ["WenQuanYi Micro Hei", "Noto Sans CJK SC", "Noto Sans SC", "Microsoft YaHei", "SimHei"]}}

def walk_material_files(input_dir: Path) -> list[tuple[Path, str]]:
  """Cycle-guarded symlink walk strictly excluding `/input/environment/`."""
  results, visited, root = [], set(), input_dir.resolve()
  for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
    cur = Path(dirpath)
    try:
      st = os.stat(cur); key = (st.st_dev, st.st_ino)
      if key in visited: dirnames[:] = []; continue
      visited.add(key)
    except OSError: dirnames[:] = []; continue
    rel_dir = cur.relative_to(root)
    dirnames[:] = [d for d in sorted(dirnames) if not d.startswith(".") and d != "__pycache__" and not (rel_dir == Path(".") and d.lower() in EXCLUDED_TOP_DIRS)]
    for fn in sorted(filenames):
      if fn.startswith(".") or (rel_dir == Path(".") and fn.lower() in EXCLUDED_ROOT_FILES): continue
      if (fp := cur / fn).is_file(): results.append((fp, fp.relative_to(root).as_posix()))
  results.sort(key=lambda item: item[1])
  return results

def _simple_yaml_fallback(text: str) -> dict[str, Any]:
  root, stack = {}, [(-1, None)]
  stack[0] = (-1, root)
  for raw in text.splitlines():
    if not (line := raw.strip()) or line.startswith("#"): continue
    indent = len(raw) - len(raw.lstrip(" "))
    while len(stack) > 1 and indent <= stack[-1][0]: stack.pop()
    parent = stack[-1][1]
    if line.startswith("- "):
      (parent if isinstance(parent, list) else parent.setdefault("_items", [])).append(line[2:].strip().strip("\"'"))
    elif ":" in line and isinstance(parent, dict):
      k, v = [x.strip().strip("\"'") for x in line.split(":", 1)]
      if not v or v in ("|", ">", "|-", ">-"):
        parent[k] = child = {}; stack.append((indent, child))
      elif v.startswith("[") and v.endswith("]"):
        parent[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()]
      else: parent[k] = v
  return root

def _find_resources_yaml(input_dir: Path) -> Path:
  cands = (input_dir / "environment" / "resources.yaml", Path("/app/environment/resources.yaml"), input_dir / "resources.yaml", Path("environment/resources.yaml"))
  for c in cands:
    try:
      if c.is_file(): return c
    except OSError: continue
  return cands[0]

def parse_resources_yaml(yaml_path: Path, input_dir: Path) -> dict[str, Any]:
  if not yaml_path.is_file():
    return {"present": False, "parsed": {}, "font_dirs": [], "schema_paths": [], "raw_preview": ""}
  raw_text = yaml_path.read_text(encoding="utf-8-sig", errors="replace")
  parser_used = "fallback"
  try:
    import yaml
    loaded = yaml.safe_load(raw_text)
    parsed = loaded if loaded is not None else {}
    parser_used = "pyyaml"
  except Exception:
    parsed = _simple_yaml_fallback(raw_text)

  font_dirs, schema_paths = [], []
  def _walk(obj, hint=""):
    if isinstance(obj, dict):
      for k, v in obj.items():
        _walk(v, str(k).lower())
    elif isinstance(obj, list):
      for it in obj:
        _walk(it, hint)
    elif isinstance(obj, str) and (val := obj.strip()) and "\n" not in val and len(val) <= 300:
      for base in (yaml_path.parent, input_dir):
        cand = Path(val) if Path(val).is_absolute() else (base / val)
        if cand.is_dir() and "font" in hint and (ps := cand.resolve().as_posix()) not in font_dirs:
          font_dirs.append(ps)
        elif cand.is_file() and any(t in hint for t in ("schema", "interface", "example", "contract")) and (ps := cand.resolve().as_posix()) not in schema_paths:
          schema_paths.append(ps)

  _walk(parsed)
  return {"present": True, "path": yaml_path.resolve().as_posix(), "parser": parser_used, "parsed": parsed if isinstance(parsed, (dict, list)) else {"value": parsed}, "font_dirs": font_dirs, "schema_paths": schema_paths, "raw_preview": raw_text[:1000]}

def _inspect_font_file(font_path: str, req_cps: list[int], sci_cps: list[int], face_index: int | None = None) -> dict[str, Any]:
  info = {"req_cov": -1.0, "sci_cov": -1.0, "outline": "unknown", "face_index": 0 if face_index is None else int(face_index), "is_ttc": Path(font_path).suffix.lower() in (".ttc", ".otc"), "sc_face_index": None}
  try:
    from fontTools.ttLib import TTCollection, TTFont
    p = Path(font_path)
    if not p.is_file():
      return {**info, "req_cov": 0.0, "sci_cov": 0.0}

    def _eval_f(fobj):
      cmap = fobj.getBestCmap() or {}
      r = sum(1 for cp in req_cps if cp in cmap) / max(len(req_cps), 1)
      s = sum(1 for cp in sci_cps if cp in cmap) / max(len(sci_cps), 1)
      outl = "CFF" if ("CFF " in fobj or "CFF2" in fobj) else ("glyf" if "glyf" in fobj else "other")
      try: fam_str = " ".join(str(rec.toUnicode()) for rec in fobj["name"].names if rec.nameID in (1, 4, 16))
      except Exception: fam_str = ""
      return r, s, outl, fam_str

    if info["is_ttc"]:
      ttc = TTCollection(str(p), lazy=True)
      try:
        idxs = [face_index] if (face_index is not None and 0 <= face_index < len(ttc.fonts)) else list(range(len(ttc.fonts)))
        best = None
        for idx in idxs:
          r, s, outl, fam_str = _eval_f(ttc.fonts[idx]); fl = fam_str.lower()
          is_sc = int(bool(re.search(r"\bsc\b|cjksc|sanssc|serifsc", fl)) or any(t in fl for t in ("hans", "gb", "micro hei", "zen hei", "yahei", "simhei")))
          key = (round(r, 3), is_sc, int(outl == "glyf"), round(s, 3), -idx)
          if best is None or key > (best[0], best[1], int(best[3] == "glyf"), best[2], -best[4]): best = (round(r, 3), is_sc, round(s, 3), outl, idx)
        if best is not None: info.update({"req_cov": best[0], "sci_cov": best[2], "outline": best[3], "face_index": best[4], "sc_face_index": best[4]})
        return info
      finally: ttc.close()

    font = TTFont(str(p), lazy=True)
    try:
      r, s, outl, _ = _eval_f(font)
      return {**info, "req_cov": round(r, 3), "sci_cov": round(s, 3), "outline": outl, "face_index": 0}
    finally: font.close()
  except Exception: return info

def _is_regular_style(style_str: str, fname: str) -> bool:
  if (st := (style_str or "").lower()):
    return not any(t in st for t in NON_REGULAR_STYLE_TOKENS) and all(300 < int(m.group(1)) < 600 for m in re.finditer(r"\b(\d{3})\b", st))
  base = Path(fname).stem.lower()
  return not (any(t in base for t in ("bold", "italic", "oblique", "light", "thin", "black")) or re.search(r"(?:^|[-_])(bd|bi|it|ob)$", base))

def _xml_escape(text: str) -> str:
  return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

def _write_linux_fontconfig(work_dir: Path, extra_dirs: list[str]) -> str | None:
  if not sys.platform.startswith("linux"): return None
  dirs = []
  try:
    import matplotlib
    if (mpl_ttf := Path(matplotlib.get_data_path()) / "fonts" / "ttf").is_dir(): dirs.append(mpl_ttf.resolve().as_posix())
  except Exception: pass
  lf, cd = work_dir / ".fonts", work_dir / ".fc-cache"
  lf.mkdir(parents=True, exist_ok=True); cd.mkdir(parents=True, exist_ok=True)
  dirs.append(lf.resolve().as_posix())
  dirs.extend(d for d in extra_dirs if d and Path(d).is_dir() and d not in dirs)
  cp = work_dir / ".fonts.conf"
  dl = "\n".join(f"  <dir>{_xml_escape(d)}</dir>" for d in dirs)
  cp.write_text(f'<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n<fontconfig>\n  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>\n  <cachedir>{_xml_escape(cd.resolve().as_posix())}</cachedir>\n{dl}\n</fontconfig>\n', encoding="utf-8")
  return cp.resolve().as_posix()

def extract_ttc_face_for_mpl(ttc_path: str, face_index: int, work_dir: Path, outline: str = "CFF") -> tuple[str | None, str | None]:
  tp: str | None = None
  try:
    from fontTools.ttLib import TTCollection
    from matplotlib import font_manager as fm
    fi, fd_p = int(face_index), Path(work_dir) / ".mpl_fonts"
    op = fd_p / f"cjk_mpl_face{fi}.{'otf' if outline == 'CFF' else 'ttf'}"
    with open(str(ttc_path), "rb") as fh:
      ttc = TTCollection(fh, lazy=False)
      try:
        f = ttc.fonts[fi]; f.recalcTimestamp = False
        fd_p.mkdir(parents=True, exist_ok=True)
        fd, tp = tempfile.mkstemp(dir=str(fd_p), suffix=".tmp")
        os.close(fd); f.save(tp)
      finally:
        ttc.close()
    os.replace(tp, op); tp = None
    ors = op.resolve(); fm.fontManager.addfont(str(ors))
    k = os.path.normcase(str(ors))
    mf = next((e.name for e in reversed(fm.fontManager.ttflist) if os.path.normcase(os.path.realpath(e.fname)) == k), None)
    return ors.as_posix(), mf
  except Exception:
    if tp:
      try: os.unlink(tp)
      except OSError: pass
    return None, None

def probe_fonts(styles: dict[str, Any], work_dir: Path | None = None, extra_font_dirs: list[str] | None = None) -> dict[str, Any]:
  ensure_writable_mplconfig(work_dir)
  fp_cfg = styles.get("font_priority", {})
  latin_prio = fp_cfg.get("latin", ["Arial", "Liberation Sans", "DejaVu Sans"])
  cjk_prio = fp_cfg.get("cjk", ["WenQuanYi Micro Hei", "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei", "SimHei"])
  by_name = {}
  try:
    from matplotlib import font_manager
    for fe in font_manager.fontManager.ttflist:
      lst = by_name.setdefault(fe.name, [])
      if all(e[0] != fe.fname for e in lst):
        lst.append((fe.fname, f"{getattr(fe, 'style', '')} {getattr(fe, 'weight', '')}".strip(), None))
  except Exception:
    pass

  fc_file = _write_linux_fontconfig(work_dir, extra_font_dirs or []) if work_dir is not None else None
  fc_kw = {"env": {**os.environ, **({"FONTCONFIG_FILE": fc_file} if fc_file else {})}, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 8}
  zh_fams = []
  if shutil.which("fc-list"):
    try:
      for ln in subprocess.check_output(["fc-list", "-f", "%{file}\t%{family}\t%{style}\t%{index}\n"], **fc_kw).splitlines():
        p = ln.split("\t")
        if len(p) < 2 or not p[0].strip() or not Path(p[0].strip()).is_file(): continue
        fp_s, st_s = p[0].strip(), (p[2].strip() if len(p) >= 3 else "")
        iv = int(p[3].strip()) if (len(p) >= 4 and p[3].strip().isdigit()) else None
        for fam in (x.strip() for x in p[1].split(",") if x.strip()):
          lst = by_name.setdefault(fam, [])
          if all((e[0], e[2]) != (fp_s, iv) for e in lst): lst.append((fp_s, st_s, iv))
    except Exception: pass
    try:
      for ln in subprocess.check_output(["fc-list", ":lang=zh", "-f", "%{family}\n"], **fc_kw).splitlines():
        for fam in (x.strip() for x in (ln.split("\t")[1] if "\t" in ln else ln).split(",") if x.strip()):
          if fam not in zh_fams: zh_fams.append(fam)
    except Exception: pass

  def _pick(cands, req_cps, is_cjk=False):
    names, ordered = list(by_name.keys()), []
    for c in cands:
      cl = c.lower()
      ordered.extend(n for n in names if n.lower() == cl and n not in ordered)
      ordered.extend(n for n in names if cl in n.lower() and n not in ordered)
    if is_cjk:
      hints = ("wenquanyi", "noto sans cjk", "noto serif cjk", "noto sans sc", "source han", "yahei", "simhei", "simsun", "heiti", "songti", "dengxian", "pingfang", "kaiti", "fangsong", "droid sans fallback", "ar pl", "fandol", "cjk")
      ordered.extend(n for n in names if any(h in n.lower() for h in hints) and n not in ordered)
      lmap = {n.lower(): n for n in names}
      ordered.extend(m for zf in zh_fams if (m := lmap.get(zf.lower())) and m not in ordered)
    found, cache = [], {}
    for name in ordered:
      if not (entries := by_name.get(name)): continue
      ch = next((e for e in entries if _is_regular_style(e[1], e[0])), entries[0])
      ck = (ch[0], ch[2])
      if ck not in cache: cache[ck] = _inspect_font_file(ch[0], req_cps, SCIENTIFIC_UNICODE_CHARS, face_index=ch[2])
      meta = cache[ck]; cov = float(meta["req_cov"])
      if cov >= 0.9 or (cov < 0 and name in cands):
        found.append({"family": name, "path": ch[0], "face_index": meta["face_index"], "is_ttc": meta["is_ttc"], "outline": meta["outline"], "required_coverage": cov if cov >= 0 else None, "sci_unicode_coverage": meta["sci_cov"] if meta["sci_cov"] >= 0 else None})
        if not is_cjk and len(found) >= 8: break
    sci_v = lambda it: round(float(it["sci_unicode_coverage"]), 2) if it.get("sci_unicode_coverage") is not None else -1.0
    rk = lambda it: ordered.index(it["family"]) if it["family"] in ordered else 999
    found.sort(key=(lambda it: (0 if (it["outline"] == "glyf" and it["face_index"] == 0) else (1 if it["outline"] == "glyf" else 2), -sci_v(it), rk(it))) if is_cjk else (lambda it: (-sci_v(it), rk(it))))
    return found[:5]

  latin_fonts, cjk_fonts = _pick(latin_prio, LATIN_TEST_CHARS, False), _pick(cjk_prio, CJK_TEST_CHARS, True)
  extracted_cjk_ttf = extracted_cjk_otf = cjk_ttf_path = None
  pdf_cjk_via_chromium = False
  if cjk_fonts:
    top = cjk_fonts[0]
    if top["outline"] == "glyf" and top["is_ttc"] and int(top["face_index"]) > 0:
      if work_dir is not None:
        extracted_cjk_ttf, mf = extract_ttc_face_for_mpl(top["path"], int(top["face_index"]), work_dir, outline="glyf")
        if mf: top["mpl_family"] = mf
      if not extracted_cjk_ttf: pdf_cjk_via_chromium = True
    elif top["outline"] == "CFF":
      pdf_cjk_via_chromium = True
      if top["is_ttc"] and work_dir is not None:
        extracted_cjk_otf, mf = extract_ttc_face_for_mpl(top["path"], int(top["face_index"]), work_dir, outline="CFF")
        if mf and mf != top["family"]: top["mpl_family"] = mf
    elif top["outline"] == "glyf" and Path(top["path"]).is_file():
      cjk_ttf_path = Path(top["path"]).resolve().as_posix()
      try:
        from matplotlib import font_manager
        from matplotlib.font_manager import FontProperties
        try: font_manager.findfont(FontProperties(family=top["family"]), fallback_to_default=False)
        except Exception:
          font_manager.fontManager.addfont(cjk_ttf_path)
          font_manager.findfont(FontProperties(family=top["family"]), fallback_to_default=False)
      except Exception:
        pdf_cjk_via_chromium = True

  latin_chain = list(dict.fromkeys([x["family"] for x in latin_fonts[:2]] + ["DejaVu Sans"]))[:4]
  cjk_names = [n for x in cjk_fonts[:2] for n in ((((x["family"], x["mpl_family"]) if x.get("outline") == "CFF" else (x["mpl_family"], x["family"])) if x.get("mpl_family") else (x["family"],)))]
  cjk_chain = list(dict.fromkeys(cjk_names + latin_chain[:2]))[:4]
  cjk_rec = (cjk_fonts[0]["family"] if cjk_fonts[0].get("outline") == "CFF" else (cjk_fonts[0].get("mpl_family") or cjk_fonts[0]["family"])) if cjk_fonts else None
  return {
    "latin_recommended": latin_chain[0] if latin_chain else "DejaVu Sans",
    "cjk_recommended": cjk_rec, "cjk_recommended_outline": cjk_fonts[0]["outline"] if cjk_fonts else None,
    "pdf_cjk_via_chromium": pdf_cjk_via_chromium, "extracted_cjk_ttf": extracted_cjk_ttf,
    "extracted_cjk_otf": extracted_cjk_otf, "cjk_ttf_path": cjk_ttf_path, "fontconfig_file": fc_file,
    "latin_candidates": latin_fonts[:3], "cjk_candidates": cjk_fonts[:3],
    "font_fallback_chain_latin": latin_chain, "font_fallback_chain_cjk": cjk_chain,
  }

def _find_system_chromium() -> str | None:
  for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
    if (found := shutil.which(name)): return found
  try: home_pw = str(Path.home() / ".cache" / "ms-playwright")
  except Exception: home_pw = ""
  pats = ("chromium-*/chrome-linux/chrome", "chromium-*/chrome-linux64/chrome", "chromium_headless_shell-*/chrome-linux/headless_shell", "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")
  for root in dict.fromkeys(r for r in (os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), home_pw, "/root/.cache/ms-playwright", "/ms-playwright", "/opt/playwright") if r):
    if (rp := Path(root)).is_dir():
      for pat in pats:
        for m in reversed(sorted(rp.glob(pat))):
          if m.is_file(): return str(m)
  return None

def launch_chromium_safe(playwright_obj: Any, fontconfig_file: str | None = None) -> Any:
  """Launch Chromium safely on Linux root Docker (merged FONTCONFIG_FILE, NO --disable-software-rasterizer)."""
  kw: dict[str, Any] = {"headless": True, "args": list(DOCKER_CHROMIUM_ARGS) if sys.platform.startswith("linux") else ["--font-render-hinting=none"]}
  if sys.platform.startswith("linux"):
    env = dict(os.environ)
    if fontconfig_file and Path(fontconfig_file).is_file(): env["FONTCONFIG_FILE"] = str(fontconfig_file)
    th = Path(tempfile.gettempdir()) / f"svc_chrome_home_{os.getpid()}"; th.mkdir(parents=True, exist_ok=True)
    for ev, sub in (("HOME", th), ("XDG_CONFIG_HOME", th / ".config"), ("XDG_CACHE_HOME", th / ".cache")):
      if not env.get(ev) or not os.access(env[ev], os.W_OK): sub.mkdir(parents=True, exist_ok=True); env[ev] = str(sub)
    kw["env"] = env
  try: return playwright_obj.chromium.launch(**kw)
  except Exception:
    if (sys_exe := _find_system_chromium()): kw["executable_path"] = sys_exe; return playwright_obj.chromium.launch(**kw)
    raise

def probe_packages_and_clis(fontconfig_file: str | None = None) -> dict[str, Any]:
  pkgs = {m: bool(importlib.util.find_spec(m)) for m in "matplotlib numpy pandas scipy seaborn statsmodels PIL lxml fitz pdfplumber pypdf openpyxl xlrd pptx docx playwright fontTools pytesseract yaml".split()}
  clis = {c: (shutil.which(c) is not None) for c in "pdftotext pdftoppm pdffonts pdfinfo tesseract rsvg-convert inkscape soffice libreoffice xelatex pdflatex fc-list fc-match".split()}
  pw_ok = pw_pdf_ok = False; pw_err = None
  if pkgs["playwright"]:
    try:
      from playwright.sync_api import sync_playwright
      with sync_playwright() as p:
        br = launch_chromium_safe(p, fontconfig_file=fontconfig_file)
        try:
          pg = br.new_page(viewport={"width": 320, "height": 120}); pg.set_default_timeout(12000)
          pg.route("**/*", lambda r: r.abort() if r.request.url.startswith(("http://", "https://")) else r.continue_())
          pg.set_content("<!doctype html><html><body style='margin:0;background:#fff;'><svg width='100' height='30' viewBox='0 0 100 30'><text x='5' y='20' font-size='12'>A测</text></svg></body></html>", wait_until="load")
          pw_ok = float(pg.evaluate("async () => { await document.fonts.ready; const t = document.querySelector('svg text'); return t ? t.getBoundingClientRect().width : 0; }") or 0) > 0.0
          pw_pdf_ok = bool((pb := pg.pdf(width="50mm", height="20mm", page_ranges="1", print_background=True)) and pb.startswith(b"%PDF"))
        finally: br.close()
    except Exception as exc: pw_err = f"{type(exc).__name__}: {exc}"
  cascade = [b for b, ok in (("playwright_chromium", pw_ok and pw_pdf_ok), ("rsvg-convert", clis["rsvg-convert"]), ("inkscape", clis["inkscape"]), ("fitz", pkgs["fitz"])) if ok]
  return {
    "python_version": platform.python_version(), "os": platform.system(), "python_packages": pkgs, "cli_tools": clis,
    "playwright_launch_ok": pw_ok, "playwright_pdf_ok": pw_pdf_ok, "playwright_chromium_ready": pw_ok, "playwright_error": pw_err,
    "recommended_generated_chart_backend": "matplotlib_dual_export" if pkgs["matplotlib"] else "svg_only",
    "recommended_edited_svg_export_cascade": cascade,
  }

_FILE_EXT_RE = re.compile(r"\.(?:svg|pdf|png|jpe?g|tiff?|webp|gif|eps|pptx?|docx?|xlsx?|xls|xlsm|ods|csv|tsv|json|ya?ml|py|r|sh|md|txt|html?|xml|zip)$", re.I)
_UNIT_NUM_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(?:mm|cm|in|inch|inches|pt|px|[dD][pP][iI]|[pP][pP][iI]|%|°)?\s*$")
_EDIT_HINT_RE = re.compile(r"\b(?:preserve[ds]?|preserving|update[ds]?|updating|revise[ds]?|revising|modif(?:y|ied|ies|ying))\b", re.I)
_TABLE_EXTS = frozenset(".csv .tsv .xlsx .xls .xlsm .ods".split())
_IMAGE_EXTS = frozenset(".png .jpg .jpeg .tif .tiff".split())
_FILE_ALIAS_KEYS = tuple("required_files required_outputs expected_outputs deliverables outputs artifacts files".split())

def _looks_like_filename(s: str) -> bool:
  return bool(st := s.strip()) and (("/" in st) or ("\\" in st) or bool(_FILE_EXT_RE.search(st)))

def _extract_advisory_task_hints(task_text: str) -> dict[str, Any]:
  hints: dict[str, Any] = {}
  if (m := re.search(r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(mm|cm)\b", task_text)):
    mult = 10.0 if m.group(3) == "cm" else 1.0
    hints["mentioned_width_mm"], hints["mentioned_height_mm"] = round(float(m.group(1)) * mult, 2), round(float(m.group(2)) * mult, 2)
  else:
    if (mw := re.search(r"\b(?:(?i:target|max)?[_\s-]*(?i:width)\s*(?:<=|[:=≤<]|(?i:of|up to))?\s*)(\d+(?:\.\d+)?)\s*(mm|cm)\b", task_text)) or (mw := re.search(r"(\d+(?:\.\d+)?)\s*(mm|cm)\b", task_text)):
      v = float(mw.group(1)); hints["mentioned_width_mm"] = round(v * 10.0, 2) if mw.group(2) == "cm" else v
    if (mh := re.search(r"\b(?:(?i:target|max)?[_\s-]*(?i:height)\s*(?:<=|[:=≤<]|(?i:of|up to))?\s*)(\d+(?:\.\d+)?)\s*(mm|cm)\b", task_text)):
      v = float(mh.group(1)); hints["mentioned_height_mm"] = round(v * 10.0, 2) if mh.group(2) == "cm" else v
  if (m := re.search(r"(\d{3,4})\s*dpi\b", task_text, re.I)): hints["mentioned_dpi"] = int(m.group(1))
  if re.search(r"\bpptx\b|powerpoint", task_text, re.I): hints["mentions_pptx"] = True
  return hints

def _norm_req_file(item: Any) -> str:
  raw = (item.get("path") or item.get("file") or item.get("filename") or item.get("name") or "") if isinstance(item, dict) else (item if isinstance(item, str) else "")
  s = re.sub(r"^(?:\./)+", "", str(raw).strip().replace("\\", "/"))
  for pfx in ("/app/output/", "app/output/", "/output/", "output/"):
    if s.startswith(pfx): s = s[len(pfx):]; break
  return re.sub(r"^(?:\./)+", "", s).lstrip("/")

def _as_list(val: Any) -> list[Any]:
  return val if isinstance(val, list) else (list(val.values()) if isinstance(val, dict) else ([val] if isinstance(val, str) and val.strip() else []))

def _flatten_files(o: Any) -> list[str]:
  if isinstance(o, str): return [nf] if (nf := _norm_req_file(o)) else []
  if isinstance(o, list): return [f for it in o for f in _flatten_files(it)]
  if isinstance(o, dict):
    if o.get("required") is False or o.get("optional") is True: return []
    if any(isinstance(o.get(k), str) and o[k].strip() for k in ("path", "file", "filename")): return [nf] if (nf := _norm_req_file(o)) else []
    if "properties" in o or "required_fields" in o or o.get("type") == "object": return []
    nst = any(isinstance(v, (list, dict)) for v in o.values())
    if not nst and isinstance(o.get("name"), str) and o["name"].strip(): return [nf] if (nf := _norm_req_file(o)) else []
    skip = _FILE_META | ({"name"} if nst else set())
    return [f for k, v in o.items() if str(k).lower() not in skip for f in _flatten_files(v)]
  return []

def _extract_keys(val: Any) -> list[str]:
  its = val if isinstance(val, list) else ([val] if isinstance(val, str) and val.strip() else [])
  return list(dict.fromkeys(ks for k in its if (ks := (str(k.get("name") or k.get("key") or "").strip() if isinstance(k, dict) else (k.strip() if isinstance(k, str) else "")))))

def _schema_keys(d: Any, allow_props: bool = True, filter_filenames: bool = False) -> list[str]:
  if not isinstance(d, dict): return []
  for k in ("required_result_keys", "result_keys", "required", "required_fields"):
    ks = _extract_keys(d.get(k))
    if filter_filenames and k in ("required", "required_fields"): ks = [x for x in ks if not _looks_like_filename(x)]
    if ks: return ks
  return list(dict.fromkeys(s for k in d["properties"] if (s := str(k).strip()))) if allow_props and isinstance(d.get("properties"), dict) else []

def _to_float(val: Any) -> float | None:
  if val is None or isinstance(val, bool): return None
  if isinstance(val, (int, float)): return float(val) if math.isfinite(float(val)) else None
  if isinstance(val, str):
    s = val.strip().replace("−", "-")
    try: return fv if math.isfinite(fv := float(s)) else None
    except ValueError:
      if (m := _UNIT_NUM_RE.match(s)):
        try: return fv if math.isfinite(fv := float(m.group(1))) else None
        except ValueError: return None
  return None

def _set_constraint_num(cons: dict[str, Any], key: str, value: float | int) -> None:
  if key not in cons or isinstance(cons.get(key), str) or cons.get(key) is None: cons[key] = value

def resolve_contract_aliases(case_data: dict[str, Any]) -> dict[str, Any]:
  cd = case_data if isinstance(case_data, dict) else {}
  dg = lambda k: cd[k] if isinstance(cd.get(k), dict) else {}
  oc_raw = cd.get("output_contract")
  oc_list = oc_raw if isinstance(oc_raw, list) else None
  oc = oc_raw if isinstance(oc_raw, dict) else {}
  rschema, fspec, reqs, cons = dg("result_schema"), dg("figure_spec"), dg("requirements"), dict(dg("constraints"))

  if oc_list is not None:
    req_files = list(dict.fromkeys(_flatten_files(oc_list)))
  else:
    req_files = list(dict.fromkeys(next((cf for d in (oc, cd, reqs) for k in _FILE_ALIAS_KEYS if (cf := _flatten_files(d.get(k)))), [])))
    if not req_files and isinstance(oc.get("required"), list):
      req_files = list(dict.fromkeys(nf for it in oc["required"] for nf in _flatten_files(it) if _looks_like_filename(nf)))
  if "result.json" not in req_files:
    req_files.append("result.json")

  req_keys = (
    _extract_keys(oc.get("required_result_keys"))
    or _extract_keys(oc.get("result_keys"))
    or _schema_keys(oc.get("result_schema"))
    or _schema_keys(oc.get("result_json"))
    or _schema_keys(rschema)
    or _extract_keys(cd.get("required_result_keys"))
    or _extract_keys(cd.get("result_keys"))
    or _extract_keys(reqs.get("required_result_keys"))
    or _extract_keys(reqs.get("result_keys"))
    or _schema_keys(oc, allow_props=True, filter_filenames=True)
    or list(contract_fields(cd).keys())
  )

  def _to_mm(raw: Any, mult: float) -> float | None:
    if (v := _to_float(raw)) is None: return None
    if mult == 1.0 and isinstance(raw, str):
      sl = raw.strip().lower()
      if re.search(r"(?<![a-z])cm\s*$", sl): mult = 10.0
      elif re.search(r"(?<![a-z])(?:in|inch|inches)\s*$", sl): mult = 25.4
    return round(v * mult, 3) if mult != 1.0 else v

  srcs = (cons, oc, oc["constraints"] if isinstance(oc.get("constraints"), dict) else {}, fspec, reqs, cd)
  for ck, kws in (("width_mm", (("target_width_mm", 1.0), ("width_mm", 1.0), ("width_cm", 10.0), ("width_in", 25.4))), ("height_mm", (("target_height_mm", 1.0), ("height_mm", 1.0), ("height_cm", 10.0), ("height_in", 25.4))), ("max_height_mm", (("max_height_mm", 1.0), ("max_height_cm", 10.0), ("max_height_in", 25.4))), ("width_tolerance_mm", (("width_tolerance_mm", 1.0),))):
    if (v := next((val for s in srcs for k, m in kws if (val := _to_mm(s.get(k), m)) is not None), None)) is not None:
      _set_constraint_num(cons, ck, v)
  if (dv := next((int(round(v)) for s in srcs for dk in ("dpi", "min_dpi") if (v := _to_float(s.get(dk))) is not None and v > 0), None)) is not None:
    _set_constraint_num(cons, "dpi", dv)
  for ck, aks in (("frozen_untouched_ids", ("frozen_untouched_ids", "preserve_ids")), ("allowed_edit_ids", ("allowed_edit_ids",))):
    if (cand := next((c for s in srcs for ak in aks if (c := s.get(ak))), None)):
      items = [x.strip() for x in cand.split(",")] if isinstance(cand, str) else [str(x).strip() for x in _as_list(cand)]
      if (flist := list(dict.fromkeys(x for x in items if x))): cons[ck] = flist
  return {"required_files": req_files, "required_result_keys": req_keys, "constraints": cons}

def _zip_office_has_cjk(fp: Path, ext: str) -> bool:
  try:
    with zipfile.ZipFile(fp, "r") as zf:
      ns = zf.namelist(); nset = set(ns)
      targets = [t for t in ("xl/workbook.xml", "xl/sharedStrings.xml") if t in nset] if ext in (".xlsx", ".xlsm") else (["word/document.xml"] if ext == ".docx" and "word/document.xml" in nset else (sorted(n for n in ns if re.match(r"^ppt/(?:slides|notesSlides|charts)/[^/]+\.xml$", n)) if ext == ".pptx" else []))
      for tn in targets:
        with zf.open(tn) as fh:
          if _bytes_has_cjk(fh.read(32768)): return True
  except Exception: pass
  return False

def inspect_input_contract(input_dir: Path) -> dict[str, Any]:
  cp, tp, ed = input_dir / "case.json", input_dir / "task.md", input_dir / "environment"
  loaded: Any = {}
  if cp.is_file():
    try: loaded = json.loads(cp.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception: loaded = {}
  case_data = loaded if isinstance(loaded, dict) else {}
  task_text = tp.read_text(encoding="utf-8-sig", errors="replace") if tp.is_file() else ""
  env_files = [(Path(dp) / fn).relative_to(input_dir).as_posix() for dp, _, fns in (os.walk(ed, followlinks=False) if ed.is_dir() else ()) for fn in sorted(fns)]
  res_info = parse_resources_yaml(_find_resources_yaml(input_dir), input_dir)

  materials, mat_cjk = [], False
  for fp, rel in walk_material_files(input_dir):
    ext, sz = fp.suffix.lower(), fp.stat().st_size
    materials.append({"relpath": rel, "abs_path": fp.resolve().as_posix(), "ext": ext, "size_bytes": sz, "sha256": sha256_file(fp)})
    if not mat_cjk:
      if _has_cjk(rel) or (ext in (".xlsx", ".xlsm", ".docx", ".pptx") and _zip_office_has_cjk(fp, ext)):
        mat_cjk = True
      elif ext in (".csv", ".tsv", ".json", ".svg", ".txt", ".md"):
        try:
          with fp.open("rb") as fh:
            mat_cjk = _bytes_has_cjk(fh.read(16384))
        except Exception:
          pass

  exts = {m["ext"] for m in materials}
  modalities = [k for k, ok in (
    ("table", bool(exts & (_TABLE_EXTS | {".json"}))),
    ("svg", ".svg" in exts),
    ("pdf", ".pdf" in exts),
    ("office", bool(exts & {".docx", ".pptx"})),
    ("image", bool(exts & _IMAGE_EXTS)),
  ) if ok]
  resolved = resolve_contract_aliases(case_data)
  mode_hint = str(case_data.get("mode") or "").lower()
  has_frozen = bool(resolved["constraints"].get("frozen_untouched_ids"))
  has_svg_edit_cue = has_frozen or bool(_EDIT_HINT_RE.search(task_text)) or any(tok in task_text for tok in ("编辑", "保留", "修改", "更新", "修订"))
  is_edit = "edit" in mode_hint or (".svg" in exts and has_svg_edit_cue)
  archetype = "preserve_edit_svg" if is_edit else ("extract_from_pdf" if (".pdf" in exts and not (exts & _TABLE_EXTS)) else ("create_from_table" if (exts & (_TABLE_EXTS | {".json"})) else "general_scientific_figure"))
  needs_cjk = "zh" in str(case_data.get("language") or "").lower() or _has_cjk(task_text) or mat_cjk
  return {
    "case_id": case_data.get("case_id", input_dir.name), "workorder": case_data.get("workorder", "source_value_chart"),
    "mode": case_data.get("mode", archetype), "detected_archetype": archetype, "input_modalities": modalities,
    "is_edit_task": is_edit, "language": case_data.get("language", "zh-CN" if needs_cjk else "en"), "needs_cjk": needs_cjk,
    "constraints": resolved["constraints"], "required_files": resolved["required_files"], "required_result_keys": resolved["required_result_keys"],
    "advisory_hints": _extract_advisory_task_hints(task_text), "materials": materials, "environment_files": env_files,
    "resources_yaml": res_info, "has_task_md": tp.is_file(), "has_resources_yaml": res_info["present"], "case_json_raw": case_data,
  }

_CONTRACT_META = frozenset("required_files required_result_keys result_keys required required_fields files outputs artifacts constraints result_schema result_json result_template type title description $schema additionalProperties".split())
_SCHEMA_TYPES = frozenset("string integer number boolean array object".split())

def _tpl_spec(v: Any) -> dict[str, Any]:
  if isinstance(v, dict): return v if any(k in v for k in ("type", "enum", "const", "default")) else {"type": "object"}
  if isinstance(v, list): return {"type": "array"}
  if isinstance(v, bool): return {"type": "boolean"}
  if isinstance(v, int): return {"type": "integer"}
  if isinstance(v, float): return {"type": "number"}
  if isinstance(v, str):
    s = v.strip()
    if "|" in s and len(ps := [x.strip() for x in s.split("|") if x.strip()]) >= 2: return {"type": "string", "enum": ps}
    return {"type": sl} if (sl := s.lower()) in _SCHEMA_TYPES else {"type": "string"}
  return {"type": "null"} if v is None else {}

def contract_fields(case_raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
  if not isinstance(case_raw, dict): return {}
  oc = case_raw.get("output_contract") if isinstance(case_raw.get("output_contract"), dict) else {}
  for c in (oc.get("result_schema"), oc.get("result_json"), case_raw.get("result_schema"), oc):
    if isinstance(c, dict) and isinstance(c.get("properties"), dict): return c["properties"]
  for c in (oc.get("result_json"), oc.get("result_template"), oc.get("result"), case_raw.get("result_template")):
    if isinstance(c, dict) and c and not ({"properties", "required_fields", "required_result_keys"} & c.keys()):
      return {str(k): _tpl_spec(v) for k, v in c.items()}
  return {str(k): _tpl_spec(v) for k, v in oc.items() if k not in _CONTRACT_META} if oc else {}

_extract_schema_properties = contract_fields

def schema_empty(prop_schema: Any) -> Any:
  if not isinstance(prop_schema, dict): return []
  if "const" in prop_schema: return prop_schema["const"]
  if "default" in prop_schema: return prop_schema["default"]
  if isinstance(prop_schema.get("enum"), list) and prop_schema["enum"]: return prop_schema["enum"][0]
  t = prop_schema.get("type")
  if isinstance(t, list): t = next((x for x in t if x != "null"), t[0] if t else None)
  return {"object": {}, "array": [], "string": "", "integer": 0, "number": 0.0, "boolean": False, "null": None}.get(t, [])

_schema_placeholder = schema_empty

def _matches_json_type(val: Any, schema_type: Any) -> bool:
  ts = schema_type if isinstance(schema_type, list) else [schema_type]
  return any(
    (t == "object" and isinstance(val, dict)) or (t == "array" and isinstance(val, list))
    or (t == "string" and isinstance(val, str)) or (t == "boolean" and isinstance(val, bool))
    or (t == "integer" and isinstance(val, int) and not isinstance(val, bool))
    or (t == "number" and isinstance(val, (int, float)) and not isinstance(val, bool))
    or (t == "null" and val is None) for t in ts
  )

def _coerce_for_schema(key: str, default_val: Any, has_default: bool, prop_schema: Any) -> Any:
  if not isinstance(prop_schema, dict): return default_val if has_default else []
  if "const" in prop_schema: return prop_schema["const"]
  if key in ("status", "case_status") and default_val == "incomplete": default_val = "partial"
  if isinstance(ev := prop_schema.get("enum"), list) and ev:
    if has_default and default_val in ev: return default_val
    if key in ("status", "case_status"):
      for pref in ("partial", "incomplete"):
        if pref in ev: return pref
    return ev[0]
  if has_default and ((st := prop_schema.get("type")) is None or _matches_json_type(default_val, st)):
    return default_val
  return schema_empty(prop_schema)

def write_skeleton_result(output_dir: Path, contract: dict[str, Any], parse_status: str = "ok") -> Path:
  output_dir.mkdir(parents=True, exist_ok=True)
  res_path = output_dir / "result.json"
  if res_path.is_file() and res_path.stat().st_size > 10:
    try:
      ex = json.loads(res_path.read_text(encoding="utf-8"))
      if isinstance(ex, dict) and ex.get("status") == "complete": return res_path
    except Exception: pass
  req = contract.get("required_files") or []
  src_recs = [{"file": m["relpath"], "sha256": m["sha256"], "size_bytes": m["size_bytes"]} for m in (contract.get("materials") or [])]
  pick_j = lambda tok: next((f for f in req if tok in f.lower() and f.lower().endswith(".json")), "")
  schema_props = contract_fields(contract.get("case_json_raw") or {})
  defaults: dict[str, Any] = {
    "case_id": contract["case_id"], "parse_status": parse_status, "case_status": "incomplete", "status": "incomplete",
    "editable_source": next((f for f in req if f.lower().endswith(".svg")), ""),
    "exported_files": [], "deliverables": [], "sources": src_recs, "source_records": src_recs, "element_mapping": {},
    "element_mapping_path": pick_j("mapping"), "edit_diff_path": pick_j("diff"), "extracted_table_path": pick_j("table"),
    "export_checks": {"verified": False, "note": "Initial skeleton; final QA pending."},
    "verification": {"all_gates_passed": False, "gates": {}},
    "change_log": ["Initialized skeleton result.json via probe_env.py"],
    "uncertainty": ["Figure generation and 6-gate verification have not yet completed."],
    "missing_information": [], "anomalies_detected": [], "preserved_regions": [], "extracted_cohort": {},
  }
  skeleton: dict[str, Any] = {"case_id": _coerce_for_schema("case_id", contract["case_id"], True, schema_props.get("case_id"))}
  for k in (contract.get("required_result_keys") or []):
    skeleton[k] = _coerce_for_schema(k, defaults.get(k), k in defaults, schema_props.get(k))
  for k in ("parse_status", "case_status", "status", "sources", "export_checks", "verification", "uncertainty", "change_log"):
    if k not in skeleton: skeleton[k] = _coerce_for_schema(k, defaults[k], True, schema_props.get(k))
  _atomic_write_text(res_path, json.dumps(skeleton, ensure_ascii=False, indent=2) + "\n")
  return res_path

_PDF_CAP_RE = re.compile(r"^\s*(?:(?:(?i:Table|Figure|Fig\.)|[表图]|续表)\s*S?\d+(?!\s+[a-z]{2,}\b)[\s.(:：—–-]|\d+\.\s+[A-Z][a-z]{2,})")
_PDF_BIB_RE = re.compile(r"^\s*\d+\.\s+[A-Z][A-Za-z-]+\s+[A-Z]{1,3}[.,]")

def _build_pdf_index(ex: dict[str, Any], max_bytes: int = 3500) -> list[dict[str, Any]]:
  pgs = ex.get("pages") or []
  if not pgs: return []
  cl = max(32, min(110, 1400 // len(pgs)))
  ol = max(120, min(600, 1500 // max(sum(bool(str(p.get("hybrid_ocr_text") or "").strip()) for p in pgs), 1)))
  rt, mt, out, hd = ex.get("tables") or [], ex.get("merged_tables") or [], [], []
  for pg in pgs:
    pn, tx = int(pg.get("page") or 0), str(pg.get("text") or "")
    cs = sorted(dict.fromkeys(re.sub(r"\s+", " ", l).strip() for l in tx.splitlines() if _PDF_CAP_RE.match(l) and not _PDF_BIB_RE.match(l)), key=lambda s: s[0].isdigit())
    cap = (cs[0] if len(cs[0]) >= cl * 0.6 else " | ".join(cs[:2]))[:cl] if cs else (hd.append(len(out)) or re.sub(r"\s+", " ", tx).strip()[:cl])
    tb = [int(t.get("row_count") or 0) for t in rt if int(t.get("page") or 0) == pn] if rt else [int(t.get("row_count") or 0) for t in mt if int(t.get("page_start") or 0) <= pn <= int(t.get("page_end") or 0)]
    ho = str(pg.get("hybrid_ocr_text") or "").strip()
    os_ = " | ".join(s for l in ho.splitlines() if (s := re.sub(r"\s+", " ", l).strip()))[:ol] if ho else ""
    out.append({"p": pn, "ch": int(pg["char_count"]) if pg.get("char_count") is not None else len(tx), "it": len(pg.get("italic_spans") or []), "cap": cap, **({"tbl": tb} if tb else {}), **({"ocr": os_} if os_ else {})})
  el = lambda o: len(json.dumps(o, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
  for i in hd:
    if el(out) <= max_bytes: break
    out[i].pop("cap", None)
  while el(out) > max_bytes and any(len(x.get("cap", "")) > 8 for x in out):
    tc = sum(len(x.get("cap", "")) for x in out)
    r = max(0.25, min(0.75, (tc - (el(out) - max_bytes) - len(out) * 2) / max(tc, 1)))
    for x in out:
      if len(x.get("cap", "")) > 8: x["cap"] = x["cap"][:max(8, int(len(x["cap"]) * r))]
  while el(out) > max_bytes and any(len(x.get("ocr", "")) > 24 for x in out):
    for x in out:
      if len(x.get("ocr", "")) > 24: x["ocr"] = x["ocr"][:max(24, len(x["ocr"]) * 2 // 3)]
  return out

def _trim_prose(o: Any, n: int = 110) -> Any:
  return {k: _trim_prose(v, n) for k, v in o.items()} if isinstance(o, dict) else ([_trim_prose(x, n) for x in o] if isinstance(o, list) else (o[:n - 1] + "…" if isinstance(o, str) and len(o) > n else o))

def _compact_stdout(compact: dict[str, Any], max_bytes: int = 5400) -> dict[str, Any]:
  fits = lambda o: len(json.dumps(o, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= max_bytes - 1
  if fits(compact): return compact
  tr, sl, note = dict(compact), compact.get("source_ledger"), "Full tables/text saved in source_ledger.json"
  if isinstance(sl, dict):
    csl = dict(sl)
    if isinstance(csl.get("sources"), list):
      drop = {"pages_text_preview", "preview_rows"}
      tr["source_ledger"] = {**csl, "sources": _drop_keys(csl["sources"], drop)}
      if fits(tr): return tr
      if isinstance(csl.get("missing_cells"), list): csl["missing_cells"] = csl["missing_cells"][:6]
      if isinstance(tr.get("constraints"), dict): tr["constraints"] = _trim_prose(tr["constraints"])
      for st in (set(), {"rows"}, {"merged_tables", "italic_spans_by_page"}, {"sheets", "layers", "headers", "keys"}):
        drop |= st; tr["source_ledger"] = {**csl, "sources": _drop_keys(csl["sources"], drop), **({"stdout_note": note} if "merged_tables" in drop else {})}
        if fits(tr): return tr
      for k in ("advisory_hints", "edited_svg_export_cascade"):
        tr.pop(k, None)
        if fits(tr): return tr
      tr["source_ledger"] = {**csl, "sources": _drop_keys(csl["sources"], drop | {"pdf_index"}), "stdout_note": note}
      if fits(tr): return tr
    tr["source_ledger"] = {**{k: csl[k] for k in ("ledger_path", "parse_status", "missing_cells_total", "units_reconciled_count", "failed_files") if k in csl}, "stdout_note": note}
    if fits(tr): return tr
  for k in ("advisory_hints", "edited_svg_export_cascade", "materials", "source_ledger"):
    if k in tr and k not in _PROTECTED_KEYS:
      if k == "materials" and isinstance(tr[k], list) and len(tr[k]) > 5:
        tr[k] = tr[k][:5]
        if fits(tr): return tr
      tr.pop(k, None)
      if fits(tr): return tr
  return tr

def main() -> int:
  ap = argparse.ArgumentParser(description="Probe contract, materials, fonts, and tools in one step.")
  for fl in ("--input-dir", "--work-dir", "--output-dir"):
    ap.add_argument(fl, required=True)
  ap.add_argument("--init-skeleton", action="store_true")
  ap.add_argument("--extract", action="store_true")
  args = ap.parse_args()

  input_dir, work_dir, output_dir = Path(args.input_dir).resolve(), Path(args.work_dir).resolve(), Path(args.output_dir).resolve()
  work_dir.mkdir(parents=True, exist_ok=True)
  output_dir.mkdir(parents=True, exist_ok=True)
  ensure_writable_mplconfig(work_dir)
  wjson = lambda p, o: _atomic_write_text(p, json.dumps(o, ensure_ascii=False, indent=2) + "\n")

  styles = load_styles()
  contract = inspect_input_contract(input_dir)
  case_raw = contract.get("case_json_raw") or {}
  wjson(work_dir / "output_contract.snapshot.json", case_raw.get("output_contract") or case_raw)

  fonts = probe_fonts(styles, work_dir=work_dir, extra_font_dirs=(contract.get("resources_yaml") or {}).get("font_dirs") or [])
  env = probe_packages_and_clis(fontconfig_file=fonts.get("fontconfig_file"))

  parse_status, ledger_summary = "ok", None
  if args.extract:
    sdir = str(Path(__file__).resolve().parent)
    if sdir not in sys.path:
      sys.path.insert(0, sdir)
    import extract_source

    ledger = extract_source.extract_all(input_dir)
    parse_status = str(ledger.get("parse_status") or "ok")
    if not contract["needs_cjk"] and _obj_has_cjk(ledger.get("sources", [])):
      contract["needs_cjk"] = True
      if not case_raw.get("language"):
        contract["language"] = "zh-CN"
    lp = work_dir / "source_ledger.json"
    wjson(lp, ledger)
    src_summaries = []
    for s in ledger["sources"]:
      ex = s.get("extracted") or {}
      k = ex.get("kind")
      it = {"relpath": s["relpath"], "kind": k, "sha256": s["sha256"], **({"error": str(s["error"])[:200]} if s.get("error") else {})}
      if k == "table":
        it.update({"headers": ex.get("headers"), "row_count": ex.get("row_count"), "rows_truncated": bool(ex.get("rows_truncated")), **({"rows": ex.get("rows")} if (ex.get("row_count") or 0) <= 20 else {})})
      elif k == "workbook":
        shs = ex.get("sheets", [])
        it.update({
          "rows_truncated": any(bool(sh.get("rows_truncated")) for sh in shs),
          "sheets": [{"sheet": sh["sheet"], "rows": sh["row_count"], "rows_truncated": bool(sh.get("rows_truncated")), "headers": sh["headers"], **({"preview_rows": sh["rows"][:3]} if sh.get("rows") else {})} for sh in shs],
          **({"uncached_formulas_detected": True, "uncached_formula_count": ex.get("uncached_formula_count", 0)} if ex.get("uncached_formulas_detected") else {}),
        })
      elif k == "svg":
        it.update({"viewBox": ex.get("viewBox"), "width": ex.get("width"), "height": ex.get("height"), "layers": [ly["id"] for ly in ex.get("layers", [])[:25]], "text_count": ex.get("text_count")})
      elif k == "pdf":
        all_t = ex.get("merged_tables") or ex.get("tables", [])
        _pg_prev = lambda t: t[:360] + ("\n" + "\n".join(c[:3]) if (c := [ln.strip()[:140] for ln in t[360:].splitlines() if re.match(r"^\s*(?:Table\s+S?\d+|表\s*S?\d+|续表)", ln, re.I)]) else "")
        it.update({
          "page_count": ex.get("page_count"), "ocr_used": ex.get("ocr_used"),
          "rows_truncated": any(bool(t.get("rows_truncated")) for t in all_t), "merged_tables": all_t[:5],
          "italic_spans_by_page": {str(pg["page"]): pg.get("italic_spans", [])[:15] for pg in ex.get("pages", [])[:6]},
          "pages_text_preview": {str(pg["page"]): _pg_prev(str(pg.get("text") or "")) for pg in ex.get("pages", [])[:6]},
          "pdf_index": _build_pdf_index(ex), **({"hybrid_image_pages": ex["hybrid_image_pages"]} if ex.get("hybrid_image_pages") else {}),
        })
      elif k == "json":
        d = ex.get("data")
        if isinstance(d, dict):
          it.update({"keys": list(d)[:25], "item_count": len(d), **({"truncated_list_lengths": ex["truncated_list_lengths"]} if ex.get("truncated_list_lengths") else {})})
        elif isinstance(d, list):
          it.update({"item_count": int(ex.get("item_count") or len(d)), **({"keys": list(d[0])[:25]} if d and isinstance(d[0], dict) else {})})
        else:
          it["item_count"] = int(ex.get("item_count") or 0)
      elif k == "docx":
        it.update({"paragraph_count": len(ex.get("paragraphs") or []), "table_count": len(ex.get("tables") or [])})
      elif k == "pptx":
        sls = ex.get("slides") or []
        it.update({"slide_count": int(ex.get("slide_count") or len(sls)), "paragraph_count": sum(len(sl.get("texts") or []) for sl in sls), "table_count": sum(len(sl.get("tables") or []) for sl in sls), "chart_count": len(ex.get("charts") or []), "note_count": len(ex.get("notes") or [])})
      elif k == "inline_table":
        tbls = ex.get("tables") or []
        it.update({"source_kind": "inline_table", "table_count": len(tbls), "tables": [{"headers": t.get("headers"), "row_count": t.get("row_count"), **({"rows": t.get("rows")} if (t.get("row_count") or 0) <= 10 else {})} for t in tbls[:4]]})
      elif k == "text" and ex.get("tables"):
        it["table_count"] = len(ex.get("tables") or [])
      elif k == "binary_asset" and ex.get("asset_type") == "raster_image":
        it.update({ak: ex[ak] for ak in ("asset_type", "width", "height", "valid_image") if ak in ex})
      src_summaries.append(it)
    ledger_summary = {"ledger_path": lp.as_posix(), "parse_status": parse_status, "missing_cells_total": ledger["missing_cells_total"], "missing_cells_by_column": ledger.get("missing_cells_by_column") or {}, "missing_cells": (ledger.get("missing_cells") or [])[:12], "units_reconciled_count": int(ledger.get("units_reconciled_count") or 0), "warnings": (ledger.get("warnings") or [])[:5], "failed_files": (ledger.get("failed_files") or [])[:5], "sources": src_summaries}

  skel_p = write_skeleton_result(output_dir, contract, parse_status=parse_status).as_posix() if args.init_skeleton else None
  report = {
    "skill_root": SKILL_ROOT.as_posix(), "input_dir": input_dir.as_posix(), "work_dir": work_dir.as_posix(),
    "output_dir": output_dir.as_posix(), "parse_status": parse_status,
    "contract": {k: v for k, v in contract.items() if k != "case_json_raw"},
    "fonts": fonts, "environment": env, "skeleton_result_json": skel_p,
    "ledger_path": ledger_summary["ledger_path"] if ledger_summary else None,
  }
  out_probe = work_dir / "env_probe.json"
  wjson(out_probe, report)

  installed_pkgs = sorted(pk for pk, ok in (env.get("python_packages") or {}).items() if ok)
  compact = {
    "probe_file": out_probe.as_posix(), "case_id": contract["case_id"], "detected_archetype": contract["detected_archetype"],
    "input_modalities": contract["input_modalities"], "needs_cjk": contract["needs_cjk"], "parse_status": parse_status,
    "required_files": contract["required_files"], "required_result_keys": contract["required_result_keys"], "constraints": contract["constraints"],
    "materials": [{"relpath": m["relpath"], "ext": m["ext"], "bytes": m["size_bytes"], "sha256": m["sha256"]} for m in contract["materials"]],
    "python_packages": installed_pkgs,
    "latin_font": fonts["latin_recommended"], "cjk_font": fonts["cjk_recommended"], "pdf_cjk_via_chromium": fonts["pdf_cjk_via_chromium"],
    "playwright_chromium_ready": env["playwright_chromium_ready"], "edited_svg_export_cascade": env["recommended_edited_svg_export_cascade"],
    "skeleton_result_json": skel_p,
    **({"advisory_hints": contract["advisory_hints"]} if contract.get("advisory_hints") else {}),
    **({"source_ledger": ledger_summary} if ledger_summary is not None else {}),
  }
  safe_print_json(_compact_stdout(compact), compact_max=5400)
  return 0

if __name__ == "__main__":
  raise SystemExit(main())
