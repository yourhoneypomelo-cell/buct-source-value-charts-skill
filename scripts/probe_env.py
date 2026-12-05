#!/usr/bin/env python3
"""Step 0: Contract-first environment, font, CLI, and input-contract probe (v2.6)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, hashlib, importlib.util, json, math, os, platform, re, shutil, subprocess, tempfile, zipfile
from pathlib import Path
from typing import Any


def ensure_utf8_stdio() -> None:
  for s in (sys.stdout, sys.stderr):
    try:
      if hasattr(s, "reconfigure"):
        s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
      pass


ensure_utf8_stdio()

SKILL_ROOT = Path(__file__).resolve().parent.parent
STYLES_PATH = SKILL_ROOT / "references" / "journal_styles.json"
LATIN_TEST_CHARS = [ord(c) for c in "ABCxyz0123456789.-%()"]
SCIENTIFIC_UNICODE_CHARS = [ord(c) for c in "αβγΔ°μ±²×−≤≥"]
CJK_TEST_CHARS = [ord(c) for c in "细胞浓度对照组实验数据"]
DOCKER_CHROMIUM_ARGS = [
  "--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage",
  "--disable-gpu", "--no-zygote", "--font-render-hinting=none",
]
EXCLUDED_TOP_DIRS = {"environment"}
EXCLUDED_ROOT_FILES = {"case.json", "task.md"}
NON_REGULAR_STYLE_TOKENS = tuple("bold italic oblique light thin black heavy condensed narrow".split())

_PROTECTED_KEYS = frozenset(
  "probe_file ledger_path case_id parse_status case_status status detected_archetype needs_cjk "
  "constraints required_files required_result_keys all_gates_passed tier_a_blockers tier_b_warnings "
  "failed_gates next_action source_count missing_cells_total sha256 python_packages".split()
)
_ATOMIC_KEYS = frozenset("constraints required_files required_result_keys failed_gates".split())
_FILE_ALIAS_KEYS = tuple("required_files required_outputs expected_outputs deliverables outputs artifacts files".split())
_FILE_META = frozenset(
  "description note notes comment comments type schema properties required_result_keys result_keys "
  "format formats rules title id version schema_version optional optional_files optional_outputs".split()
)
_CONTRACT_META = frozenset(_FILE_ALIAS_KEYS) | _FILE_META | frozenset(
  "required required_fields constraints result_schema result_json result_template $schema "
  "additionalProperties width_mm height_mm max_height_mm target_width_mm target_height_mm "
  "width_tolerance_mm dpi min_dpi preserve_ids frozen_untouched_ids allowed_edit_ids".split()
)
_CONTRACT_META_LC = frozenset(k.lower() for k in _CONTRACT_META)
_SCHEMA_TYPES = frozenset("string integer number boolean array object".split())
_TYPE_MAP = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}
HOST_PATH_RE = re.compile(
  r"(?:file:///[A-Za-z0-9_.:/\-]+"
  r"|(?<![A-Za-z0-9_])[A-Za-z]:\\(?:(?:Users|Windows|Program(?:\s*Files)?|Temp|AppData|home|work|data|AI)(?:\\|\b)"
  r"|[A-Za-z0-9_.\-\u4e00-\u9fff]{2,}\\(?![sdwWbBnrftv](?:[^A-Za-z0-9_.\-\\]|$)))"
  r"|(?<![A-Za-z0-9_])[A-Za-z]:/(?:(?:Users|Windows|Program\s*Files|Temp|AppData|work|data|home)\b|[A-Za-z0-9_.\-\u4e00-\u9fff]{2,}/)"
  r"|(?<![A-Za-z0-9_])/(?:home|Users)/[A-Za-z0-9_.\-]+/"
  r"|(?<![A-Za-z0-9_])/(?:root|tmp|var/folders)/[A-Za-z0-9_.\-]+"
  r"|AppData[/\\]Local[/\\]Temp|Docker[/\\]temp)",
  re.I,
)
_HOST_TOK_RE = re.compile(rf"(?:{HOST_PATH_RE.pattern})[^\s'\",}}\]]*", re.I)


def strip_host_paths(obj: Any) -> Any:
  if isinstance(obj, dict):
    return {k: strip_host_paths(v) for k, v in obj.items()}
  if isinstance(obj, list):
    return [strip_host_paths(v) for v in obj]
  if isinstance(obj, str) and HOST_PATH_RE.search(obj):
    bn = lambda s: Path(re.sub(r"^file:///", "", s, flags=re.I).replace("\\", "/")).name
    st = obj.strip()
    return bn(st) if (" " not in st and not st.startswith(("http://", "https://")) and HOST_PATH_RE.match(st)) else _HOST_TOK_RE.sub(lambda m: bn(m.group(0)), obj)
  return obj


def ensure_writable_mplconfig(work_dir: Path | None = None) -> Path:
  if (ex := os.environ.get("MPLCONFIGDIR")):
    ep = Path(ex)
    try:
      ep.mkdir(parents=True, exist_ok=True)
      p = ep / ".write_test"
      p.write_text("ok", encoding="utf-8")
      p.unlink(missing_ok=True)
      return ep
    except Exception:
      pass
  uid = getattr(os, "getuid", lambda: os.getpid())()
  for cand in ([work_dir / ".mplconfig"] if work_dir else []) + [Path(tempfile.gettempdir()) / f"mplconfig_{uid}"]:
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


def _atomic_write_text(path: Path, text: str) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = None
  try:
    with tempfile.NamedTemporaryFile(
      mode="w", encoding="utf-8", newline="\n", dir=str(path.parent),
      prefix=f".{path.name}.", suffix=".tmp", delete=False,
    ) as tf:
      tmp = tf.name
      tf.write(text)
      tf.flush()
      try:
        os.fsync(tf.fileno())
      except OSError:
        pass
    os.replace(tmp, path)
    tmp = None
  finally:
    if tmp:
      try:
        os.unlink(tmp)
      except OSError:
        pass


def _has_cjk(text: str) -> bool:
  return any("\u4e00" <= c <= "\u9fff" for c in text)


def _bytes_has_cjk(raw: bytes) -> bool:
  head = ("utf-32",) if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")) else (("utf-16",) if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ())
  for enc in (*head, "utf-8-sig", "gb18030"):
    try:
      return _has_cjk(raw.decode(enc))
    except UnicodeDecodeError as e:
      if e.start > 0 and e.end == len(raw) and ("unexpected end" in e.reason or "truncated" in e.reason):
        try:
          return _has_cjk(raw[: e.start].decode(enc))
        except UnicodeDecodeError:
          pass
  return _has_cjk(raw.decode("utf-8", errors="ignore"))


def _obj_has_cjk(obj: Any) -> bool:
  if isinstance(obj, str):
    return _has_cjk(obj)
  if isinstance(obj, dict):
    return any(_obj_has_cjk(k) or _obj_has_cjk(v) for k, v in obj.items())
  return isinstance(obj, list) and any(_obj_has_cjk(x) for x in obj)


def _drop_keys(obj: Any, drop: set[str]) -> Any:
  if isinstance(obj, dict):
    return {k: _drop_keys(v, drop) for k, v in obj.items() if k not in drop}
  return [_drop_keys(x, drop) for x in obj] if isinstance(obj, list) else obj


def _shrink_json(obj: Any, ms: int, ml: int | None, asc: bool = False, key: str = "") -> Any:
  if key in _ATOMIC_KEYS:
    return obj
  if isinstance(obj, dict):
    return {k: _shrink_json(v, ms, ml, asc, k) for k, v in obj.items()}
  if isinstance(obj, list):
    return [_shrink_json(x, ms, ml, asc) for x in (obj if ml is None else obj[:ml])]
  if isinstance(obj, str) and key not in _PROTECTED_KEYS and len(obj) > ms:
    suf = "..." if asc else "…"
    return obj[: max(1, ms - len(suf))] + suf
  return obj


def _jenc(obj: Any, asc: bool = False) -> str:
  return json.dumps(obj, ensure_ascii=asc, separators=(",", ":"))


def _fit_compact_json(obj: Any, compact_max: int, asc: bool = False) -> str:
  lim = max(int(compact_max) - 1, 24)
  ok = lambda s: len(s.encode("utf-8")) <= lim
  if ok(s := _jenc(obj, asc)):
    return s
  cur = obj
  for drop in ({"pages_text_preview", "preview_rows"}, {"rows"}, {"merged_tables", "italic_spans_by_page"}):
    cur = _drop_keys(cur, drop)
    if ok(s := _jenc(cur, asc)):
      return s
  for ms, ml in ((400, 40), (200, 20), (120, 12), (80, 6), (48, 3), (24, 1)):
    cur = _shrink_json(cur, ms, ml, asc)
    if ok(s := _jenc(cur, asc)):
      return s
  if isinstance(cur, dict):
    tr = dict(cur)
    for kp in (True, False):
      while (cs := [k for k in tr if (not kp or k not in _PROTECTED_KEYS)]):
        tr.pop(max(cs, key=lambda k: len(_jenc(tr[k], asc).encode("utf-8"))), None)
        for cd in ({**tr, "stdout_truncated": True}, tr):
          if ok(s := _jenc(cd, asc)):
            return s
  return '{"truncated":true}'


def safe_print_json(obj: Any, compact_max: int | None = None) -> None:
  for asc in (False, True):
    try:
      print(_fit_compact_json(obj, compact_max, asc) if compact_max is not None else json.dumps(obj, ensure_ascii=asc, indent=2))
      return
    except UnicodeEncodeError:
      continue


def parse_style_dict(style_str: str) -> dict[str, str]:
  return {k.strip().lower(): v.strip() for p in (style_str or "").split(";") if ":" in p for k, v in (p.split(":", 1),)}


def load_styles() -> dict[str, Any]:
  if STYLES_PATH.is_file():
    return json.loads(STYLES_PATH.read_text(encoding="utf-8"))
  return {"font_priority": {"latin": ["Arial", "Liberation Sans", "DejaVu Sans"], "cjk": ["WenQuanYi Micro Hei", "Noto Sans CJK SC", "Noto Sans SC", "Microsoft YaHei", "SimHei"]}}


def walk_material_files(input_dir: Path) -> list[tuple[Path, str]]:
  """Cycle-guarded symlink walk excluding `/input/environment/`."""
  res, seen, root = [], set(), input_dir.resolve()
  for dp, dns, fns in os.walk(root, followlinks=True):
    cur = Path(dp)
    try:
      st = os.stat(cur)
      key = (st.st_dev, st.st_ino)
      if key in seen:
        dns[:] = []
        continue
      seen.add(key)
    except OSError:
      dns[:] = []
      continue
    at_root = cur.relative_to(root) == Path(".")
    dns[:] = [d for d in sorted(dns) if not d.startswith(".") and d != "__pycache__" and not (at_root and d.lower() in EXCLUDED_TOP_DIRS)]
    for fn in sorted(fns):
      if not fn.startswith(".") and not (at_root and fn.lower() in EXCLUDED_ROOT_FILES) and (fp := cur / fn).is_file():
        res.append((fp, fp.relative_to(root).as_posix()))
  res.sort(key=lambda x: x[1])
  return res


def _simple_yaml_fallback(text: str) -> dict[str, Any]:
  root: dict[str, Any] = {}
  stk: list[tuple[int, Any]] = [(-1, root)]
  for raw in text.splitlines():
    if not (ln := raw.strip()) or ln.startswith("#"):
      continue
    ind = len(raw) - len(raw.lstrip(" "))
    while len(stk) > 1 and ind <= stk[-1][0]:
      stk.pop()
    par = stk[-1][1]
    if ln.startswith("- "):
      (par if isinstance(par, list) else par.setdefault("_items", [])).append(ln[2:].strip().strip("\"'"))
    elif ":" in ln and isinstance(par, dict):
      k, v = (x.strip().strip("\"'") for x in ln.split(":", 1))
      if not v or v in ("|", ">", "|-", ">-"):
        par[k] = ch = {}
        stk.append((ind, ch))
      elif v.startswith("[") and v.endswith("]"):
        par[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()]
      else:
        par[k] = v
  return root


def _find_resources_yaml(input_dir: Path) -> Path:
  cands = (input_dir / "environment" / "resources.yaml", Path("/app/environment/resources.yaml"), input_dir / "resources.yaml", Path("environment/resources.yaml"))
  for c in cands:
    try:
      if c.is_file():
        return c
    except OSError:
      continue
  return cands[0]


def parse_resources_yaml(yaml_path: Path, input_dir: Path) -> dict[str, Any]:
  if not yaml_path.is_file():
    return {"present": False, "parsed": {}, "font_dirs": [], "schema_paths": [], "raw_preview": ""}
  raw = yaml_path.read_text(encoding="utf-8-sig", errors="replace")
  parser = "fallback"
  try:
    import yaml
    ld = yaml.safe_load(raw)
    parsed, parser = (ld if ld is not None else {}), "pyyaml"
  except Exception:
    parsed = _simple_yaml_fallback(raw)
  fdirs, spaths = [], []

  def _wk(o: Any, h: str = "") -> None:
    if isinstance(o, dict):
      for k, v in o.items():
        _wk(v, str(k).lower())
    elif isinstance(o, list):
      for x in o:
        _wk(x, h)
    elif isinstance(o, str) and (val := o.strip()) and "\n" not in val and len(val) <= 300:
      for base in (yaml_path.parent, input_dir):
        c = Path(val) if Path(val).is_absolute() else (base / val)
        if c.is_dir() and "font" in h and (ps := c.resolve().as_posix()) not in fdirs:
          fdirs.append(ps)
        elif c.is_file() and any(t in h for t in ("schema", "interface", "example", "contract")) and (ps := c.resolve().as_posix()) not in spaths:
          spaths.append(ps)

  _wk(parsed)
  return {
    "present": True, "path": yaml_path.resolve().as_posix(), "parser": parser,
    "parsed": parsed if isinstance(parsed, (dict, list)) else {"value": parsed},
    "font_dirs": fdirs, "schema_paths": spaths, "raw_preview": raw[:1000],
  }


def _inspect_font_file(font_path: str, req_cps: list[int], sci_cps: list[int], face_index: int | None = None) -> dict[str, Any]:
  info: dict[str, Any] = {
    "req_cov": -1.0, "sci_cov": -1.0, "outline": "unknown",
    "face_index": 0 if face_index is None else int(face_index),
    "is_ttc": Path(font_path).suffix.lower() in (".ttc", ".otc"), "sc_face_index": None,
  }
  try:
    from fontTools.ttLib import TTCollection, TTFont
    p = Path(font_path)
    if not p.is_file():
      return {**info, "req_cov": 0.0, "sci_cov": 0.0}

    def _ev(f: Any) -> tuple[float, float, str, str]:
      cm = f.getBestCmap() or {}
      r = round(sum(c in cm for c in req_cps) / max(len(req_cps), 1), 3)
      s = round(sum(c in cm for c in sci_cps) / max(len(sci_cps), 1), 3)
      ol = "CFF" if ("CFF " in f or "CFF2" in f) else ("glyf" if "glyf" in f else "other")
      try:
        fam = " ".join(str(x.toUnicode()) for x in f["name"].names if x.nameID in (1, 4, 16)).lower()
      except Exception:
        fam = ""
      return r, s, ol, fam

    if info["is_ttc"]:
      ttc = TTCollection(str(p), lazy=True)
      try:
        idxs = [face_index] if (face_index is not None and 0 <= face_index < len(ttc.fonts)) else list(range(len(ttc.fonts)))
        best = None
        for idx in idxs:
          r, s, ol, fl = _ev(ttc.fonts[idx])
          sc = int(bool(re.search(r"\bsc\b|cjksc|sanssc|serifsc", fl)) or any(t in fl for t in ("hans", "gb", "micro hei", "zen hei", "yahei", "simhei")))
          cand = ((r, sc, int(ol == "glyf"), s, -idx), r, s, ol, idx)
          if best is None or cand[0] > best[0]:
            best = cand
        if best:
          info.update({"req_cov": best[1], "sci_cov": best[2], "outline": best[3], "face_index": best[4], "sc_face_index": best[4]})
        return info
      finally:
        ttc.close()
    f = TTFont(str(p), lazy=True)
    try:
      r, s, ol, _ = _ev(f)
      return {**info, "req_cov": r, "sci_cov": s, "outline": ol, "face_index": 0}
    finally:
      f.close()
  except Exception:
    return info


def _is_regular_style(style_str: str, fname: str) -> bool:
  if (st := (style_str or "").lower()):
    return not any(t in st for t in NON_REGULAR_STYLE_TOKENS) and all(300 < int(m.group(1)) < 600 for m in re.finditer(r"\b(\d{3})\b", st))
  base = Path(fname).stem.lower()
  return not (any(t in base for t in ("bold", "italic", "oblique", "light", "thin", "black")) or re.search(r"(?:^|[-_])(bd|bi|it|ob)$", base))


def _xml_escape(text: str) -> str:
  return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _write_linux_fontconfig(work_dir: Path, extra_dirs: list[str]) -> str | None:
  if not sys.platform.startswith("linux"):
    return None
  dirs = []
  try:
    import matplotlib
    if (mp := Path(matplotlib.get_data_path()) / "fonts" / "ttf").is_dir():
      dirs.append(mp.resolve().as_posix())
  except Exception:
    pass
  lf, cd = work_dir / ".fonts", work_dir / ".fc-cache"
  lf.mkdir(parents=True, exist_ok=True)
  cd.mkdir(parents=True, exist_ok=True)
  dirs.append(lf.resolve().as_posix())
  dirs.extend(d for d in extra_dirs if d and Path(d).is_dir() and d not in dirs)
  cp = work_dir / ".fonts.conf"
  dl = "\n".join(f"  <dir>{_xml_escape(d)}</dir>" for d in dirs)
  cp.write_text(
    '<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n<fontconfig>\n'
    f'  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>\n  <cachedir>{_xml_escape(cd.resolve().as_posix())}</cachedir>\n{dl}\n</fontconfig>\n',
    encoding="utf-8",
  )
  return cp.resolve().as_posix()


def extract_ttc_face_for_mpl(ttc_path: str, face_index: int, work_dir: Path, outline: str = "CFF") -> tuple[str | None, str | None]:
  tp = None
  try:
    from fontTools.ttLib import TTCollection
    from matplotlib import font_manager as fm
    fi, fdir = int(face_index), Path(work_dir) / ".mpl_fonts"
    op = fdir / f"cjk_mpl_face{fi}.{'otf' if outline == 'CFF' else 'ttf'}"
    with open(str(ttc_path), "rb") as fh:
      ttc = TTCollection(fh, lazy=False)
      try:
        f = ttc.fonts[fi]
        f.recalcTimestamp = False
        fdir.mkdir(parents=True, exist_ok=True)
        fd, tp = tempfile.mkstemp(dir=str(fdir), suffix=".tmp")
        os.close(fd)
        f.save(tp)
      finally:
        ttc.close()
    os.replace(tp, op)
    tp = None
    ors = op.resolve()
    fm.fontManager.addfont(str(ors))
    k = os.path.normcase(str(ors))
    mf = next((e.name for e in reversed(fm.fontManager.ttflist) if os.path.normcase(os.path.realpath(e.fname)) == k), None)
    return ors.as_posix(), mf
  except Exception:
    if tp:
      try:
        os.unlink(tp)
      except OSError:
        pass
    return None, None


def probe_fonts(styles: dict[str, Any], work_dir: Path | None = None, extra_font_dirs: list[str] | None = None) -> dict[str, Any]:
  ensure_writable_mplconfig(work_dir)
  fpc = styles.get("font_priority", {})
  lat_p = fpc.get("latin", ["Arial", "Liberation Sans", "DejaVu Sans"])
  cjk_p = fpc.get("cjk", ["WenQuanYi Micro Hei", "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei", "SimHei"])
  by_name: dict[str, list[tuple[str, str, int | None]]] = {}
  try:
    from matplotlib import font_manager as fm
    for fe in fm.fontManager.ttflist:
      lst = by_name.setdefault(fe.name, [])
      if all(e[0] != fe.fname for e in lst):
        lst.append((fe.fname, f"{getattr(fe, 'style', '')} {getattr(fe, 'weight', '')}".strip(), None))
  except Exception:
    pass

  fc_file = _write_linux_fontconfig(work_dir, extra_font_dirs or []) if work_dir is not None else None
  zh_fams: list[str] = []
  if shutil.which("fc-list"):
    fkw = {"env": {**os.environ, **({"FONTCONFIG_FILE": fc_file} if fc_file else {})}, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 8}

    def _fc(args: list[str]) -> list[str]:
      try:
        return subprocess.check_output(["fc-list", *args], **fkw).splitlines()
      except Exception:
        return []

    for ln in _fc(["-f", "%{file}\t%{family}\t%{style}\t%{index}\n"]):
      p = ln.split("\t")
      if len(p) < 2 or not (fs := p[0].strip()) or not Path(fs).is_file():
        continue
      st_s = p[2].strip() if len(p) >= 3 else ""
      iv = int(p[3].strip()) if (len(p) >= 4 and p[3].strip().isdigit()) else None
      for fam in (x.strip() for x in p[1].split(",") if x.strip()):
        lst = by_name.setdefault(fam, [])
        if all((e[0], e[2]) != (fs, iv) for e in lst):
          lst.append((fs, st_s, iv))
    for ln in _fc([":lang=zh", "-f", "%{family}\n"]):
      for fam in (x.strip() for x in (ln.split("\t")[1] if "\t" in ln else ln).split(",") if x.strip()):
        if fam not in zh_fams:
          zh_fams.append(fam)

  def _pick(cands: list[str], req_cps: list[int], is_cjk: bool = False) -> list[dict[str, Any]]:
    names, ord_ = list(by_name), []
    for c in cands:
      cl = c.lower()
      ord_.extend(n for n in names if n.lower() == cl and n not in ord_)
      ord_.extend(n for n in names if cl in n.lower() and n not in ord_)
    if is_cjk:
      hints = (
        "wenquanyi", "noto sans cjk", "noto serif cjk", "noto sans sc", "source han", "yahei", "simhei",
        "simsun", "heiti", "songti", "dengxian", "pingfang", "kaiti", "fangsong", "droid sans fallback",
        "ar pl", "fandol", "cjk",
      )
      ord_.extend(n for n in names if any(h in n.lower() for h in hints) and n not in ord_)
      lm = {n.lower(): n for n in names}
      ord_.extend(m for z in zh_fams if (m := lm.get(z.lower())) and m not in ord_)
    found, cache = [], {}
    for nm in ord_:
      if not (ents := by_name.get(nm)):
        continue
      ch = next((e for e in ents if _is_regular_style(e[1], e[0])), ents[0])
      ck = (ch[0], ch[2])
      if ck not in cache:
        cache[ck] = _inspect_font_file(ch[0], req_cps, SCIENTIFIC_UNICODE_CHARS, face_index=ch[2])
      mt, cov = cache[ck], float(cache[ck]["req_cov"])
      if cov >= 0.9 or (cov < 0 and nm in cands):
        found.append({
          "family": nm, "path": ch[0], "face_index": mt["face_index"], "is_ttc": mt["is_ttc"], "outline": mt["outline"],
          "required_coverage": cov if cov >= 0 else None, "sci_unicode_coverage": mt["sci_cov"] if mt["sci_cov"] >= 0 else None,
        })
        if not is_cjk and len(found) >= 8:
          break
    sv = lambda x: round(float(x["sci_unicode_coverage"]), 2) if x.get("sci_unicode_coverage") is not None else -1.0
    rk = lambda x: ord_.index(x["family"]) if x["family"] in ord_ else 999
    found.sort(key=(lambda x: (0 if (x["outline"] == "glyf" and x["face_index"] == 0) else (1 if x["outline"] == "glyf" else 2), -sv(x), rk(x))) if is_cjk else (lambda x: (-sv(x), rk(x))))
    return found[:5]

  lat, cjk = _pick(lat_p, LATIN_TEST_CHARS), _pick(cjk_p, CJK_TEST_CHARS, True)
  ext_t = ext_o = cjk_t = None
  pdf_chr = False
  if cjk:
    top = cjk[0]
    ol, is_ttc, fi = top["outline"], top["is_ttc"], int(top["face_index"])
    if ol == "CFF" or (ol == "glyf" and is_ttc and fi > 0):
      pdf_chr = ol == "CFF"
      if is_ttc and work_dir is not None:
        ep, mf = extract_ttc_face_for_mpl(top["path"], fi, work_dir, outline=ol)
        if ol == "CFF":
          ext_o = ep
        else:
          ext_t = ep
        if mf and (ol != "CFF" or mf != top["family"]):
          top["mpl_family"] = mf
      if ol == "glyf" and not ext_t:
        pdf_chr = True
    elif ol == "glyf" and Path(top["path"]).is_file():
      cjk_t = Path(top["path"]).resolve().as_posix()
      try:
        from matplotlib import font_manager as fm2
        from matplotlib.font_manager import FontProperties
        try:
          fm2.findfont(FontProperties(family=top["family"]), fallback_to_default=False)
        except Exception:
          fm2.fontManager.addfont(cjk_t)
          fm2.findfont(FontProperties(family=top["family"]), fallback_to_default=False)
      except Exception:
        pdf_chr = True

  lc = list(dict.fromkeys([x["family"] for x in lat[:2]] + ["DejaVu Sans"]))[:4]
  cn = [n for x in cjk[:2] for n in ((((x["family"], x["mpl_family"]) if x.get("outline") == "CFF" else (x["mpl_family"], x["family"])) if x.get("mpl_family") else (x["family"],)))]
  cc = list(dict.fromkeys(cn + lc[:2]))[:4]
  rec = (cjk[0]["family"] if cjk[0].get("outline") == "CFF" else (cjk[0].get("mpl_family") or cjk[0]["family"])) if cjk else None
  return {
    "latin_recommended": lc[0] if lc else "DejaVu Sans", "cjk_recommended": rec,
    "cjk_recommended_outline": cjk[0]["outline"] if cjk else None, "pdf_cjk_via_chromium": pdf_chr,
    "extracted_cjk_ttf": ext_t, "extracted_cjk_otf": ext_o, "cjk_ttf_path": cjk_t, "fontconfig_file": fc_file,
    "latin_candidates": lat[:3], "cjk_candidates": cjk[:3], "font_fallback_chain_latin": lc, "font_fallback_chain_cjk": cc,
  }


def _find_system_chromium() -> str | None:
  for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
    if (f := shutil.which(name)):
      return f
  try:
    hp = str(Path.home() / ".cache" / "ms-playwright")
  except Exception:
    hp = ""
  pats = ("chromium-*/chrome-linux/chrome", "chromium-*/chrome-linux64/chrome", "chromium_headless_shell-*/chrome-linux/headless_shell", "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")
  for root in dict.fromkeys(r for r in (os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), hp, "/root/.cache/ms-playwright", "/ms-playwright", "/opt/playwright") if r):
    if (rp := Path(root)).is_dir():
      for pat in pats:
        for m in reversed(sorted(rp.glob(pat))):
          if m.is_file():
            return str(m)
  return None


def launch_chromium_safe(playwright_obj: Any, fontconfig_file: str | None = None) -> Any:
  """Launch Chromium safely on Linux root Docker (merged FONTCONFIG_FILE, NO --disable-software-rasterizer)."""
  lin = sys.platform.startswith("linux")
  kw: dict[str, Any] = {"headless": True, "args": list(DOCKER_CHROMIUM_ARGS) if lin else ["--font-render-hinting=none"]}
  if lin:
    env = dict(os.environ)
    if fontconfig_file and Path(fontconfig_file).is_file():
      env["FONTCONFIG_FILE"] = str(fontconfig_file)
    th = Path(tempfile.gettempdir()) / f"svc_chrome_home_{os.getpid()}"
    th.mkdir(parents=True, exist_ok=True)
    for ev, sub in (("HOME", th), ("XDG_CONFIG_HOME", th / ".config"), ("XDG_CACHE_HOME", th / ".cache")):
      if not env.get(ev) or not os.access(env[ev], os.W_OK):
        sub.mkdir(parents=True, exist_ok=True)
        env[ev] = str(sub)
    kw["env"] = env
  try:
    return playwright_obj.chromium.launch(**kw)
  except Exception:
    if (exe := _find_system_chromium()):
      kw["executable_path"] = exe
      return playwright_obj.chromium.launch(**kw)
    raise


def probe_packages_and_clis(fontconfig_file: str | None = None) -> dict[str, Any]:
  pkgs = {m: bool(importlib.util.find_spec(m)) for m in "matplotlib numpy pandas scipy seaborn statsmodels PIL lxml fitz pdfplumber pypdf openpyxl xlrd pptx docx playwright fontTools pytesseract yaml".split()}
  clis = {c: (shutil.which(c) is not None) for c in "pdftotext pdftoppm pdffonts pdfinfo tesseract rsvg-convert inkscape soffice libreoffice xelatex pdflatex fc-list fc-match".split()}
  pw_ok = pw_pdf = False
  pw_err = None
  if pkgs["playwright"]:
    try:
      from playwright.sync_api import sync_playwright
      with sync_playwright() as p:
        br = launch_chromium_safe(p, fontconfig_file=fontconfig_file)
        try:
          pg = br.new_page(viewport={"width": 320, "height": 120})
          pg.set_default_timeout(12000)
          pg.route("**/*", lambda r: r.abort() if r.request.url.startswith(("http://", "https://")) else r.continue_())
          html = "<!doctype html><html><body style='margin:0;background:#fff;'><svg width='100' height='30' viewBox='0 0 100 30'><text x='5' y='20' font-size='12'>A测</text></svg></body></html>"
          pg.set_content(html, wait_until="load")
          pw_ok = float(pg.evaluate("async()=>{await document.fonts.ready;const t=document.querySelector('svg text');return t?t.getBoundingClientRect().width:0;}") or 0) > 0.0
          pb = pg.pdf(width="50mm", height="20mm", page_ranges="1", print_background=True)
          pw_pdf = bool(pb and pb.startswith(b"%PDF"))
        finally:
          br.close()
    except Exception as exc:
      pw_err = f"{type(exc).__name__}: {exc}"
  cas = [b for b, ok in (("playwright_chromium", pw_ok and pw_pdf), ("rsvg-convert", clis["rsvg-convert"]), ("inkscape", clis["inkscape"]), ("fitz", pkgs["fitz"])) if ok]
  return {
    "python_version": platform.python_version(), "os": platform.system(), "python_packages": pkgs, "cli_tools": clis,
    "playwright_launch_ok": pw_ok, "playwright_pdf_ok": pw_pdf, "playwright_chromium_ready": pw_ok, "playwright_error": pw_err,
    "recommended_generated_chart_backend": "matplotlib_dual_export" if pkgs["matplotlib"] else "svg_only",
    "recommended_edited_svg_export_cascade": cas,
  }


_FILE_EXT_RE = re.compile(r"\.(?:svg|pdf|png|jpe?g|tiff?|webp|gif|eps|pptx?|docx?|xlsx?|xls|xlsm|ods|csv|tsv|json|ya?ml|py|r|sh|md|txt|html?|xml|zip)$", re.I)
_UNIT_NUM_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(?:mm|cm|in|inch|inches|pt|px|[dD][pP][iI]|[pP][pP][iI]|%|°)?\s*$")
_EDIT_HINT_RE = re.compile(r"\b(?:preserve[ds]?|preserving|update[ds]?|updating|revise[ds]?|revising|modif(?:y|ied|ies|ying))\b", re.I)
_TABLE_EXTS = frozenset(".csv .tsv .xlsx .xls .xlsm .ods".split())
_IMAGE_EXTS = frozenset(".png .jpg .jpeg .tif .tiff".split())


def _looks_like_filename(s: str) -> bool:
  return bool(st := s.strip()) and ("/" in st or "\\" in st or bool(_FILE_EXT_RE.search(st)))


def _extract_advisory_task_hints(task_text: str) -> dict[str, Any]:
  h: dict[str, Any] = {}
  if (m := re.search(r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(mm|cm)\b", task_text)):
    mul = 10.0 if m.group(3) == "cm" else 1.0
    h["mentioned_width_mm"], h["mentioned_height_mm"] = round(float(m.group(1)) * mul, 2), round(float(m.group(2)) * mul, 2)
  else:
    for dim, fb in (("width", True), ("height", False)):
      dm = re.search(rf"\b(?:(?i:target|max)?[_\s-]*(?i:{dim})\s*(?:<=|[:=≤<]|(?i:of|up to))?\s*)(\d+(?:\.\d+)?)\s*(mm|cm)\b", task_text) or (
        re.search(r"(\d+(?:\.\d+)?)\s*(mm|cm)\b", task_text) if fb else None
      )
      if dm:
        v = float(dm.group(1))
        h[f"mentioned_{dim}_mm"] = round(v * 10.0, 2) if dm.group(2) == "cm" else v
  if (m := re.search(r"(\d{3,4})\s*dpi\b", task_text, re.I)):
    h["mentioned_dpi"] = int(m.group(1))
  if re.search(r"\bpptx\b|powerpoint", task_text, re.I):
    h["mentions_pptx"] = True
  return h


def _norm_req_file(item: Any) -> str:
  raw = (item.get("path") or item.get("file") or item.get("filename") or item.get("name") or "") if isinstance(item, dict) else (item if isinstance(item, str) else "")
  s = re.sub(r"^(?:\./)+", "", str(raw).strip().replace("\\", "/"))
  for pfx in ("/app/output/", "app/output/", "/output/", "output/"):
    if s.startswith(pfx):
      s = s[len(pfx):]
      break
  return re.sub(r"^(?:\./)+", "", s).lstrip("/")


def _flatten_files(o: Any) -> list[str]:
  if isinstance(o, str):
    return [nf] if (nf := _norm_req_file(o)) else []
  if isinstance(o, list):
    return [f for it in o for f in _flatten_files(it)]
  if isinstance(o, dict):
    if o.get("required") is False or o.get("optional") is True or "properties" in o or "required_fields" in o or o.get("type") == "object":
      return []
    if any(isinstance(o.get(k), str) and o[k].strip() for k in ("path", "file", "filename")):
      return [nf] if (nf := _norm_req_file(o)) else []
    nst = any(isinstance(v, (list, dict)) for v in o.values())
    if not nst and isinstance(o.get("name"), str) and o["name"].strip():
      return [nf] if (nf := _norm_req_file(o)) else []
    skip = _FILE_META | ({"name"} if nst else set())
    return [f for k, v in o.items() if str(k).lower() not in skip for f in _flatten_files(v)]
  return []


def _extract_keys(val: Any) -> list[str]:
  its = val if isinstance(val, list) else ([val] if isinstance(val, str) and val.strip() else [])
  return list(dict.fromkeys(
    ks for k in its
    if (ks := (str(k.get("name") or k.get("key") or "").strip() if isinstance(k, dict) else (k.strip() if isinstance(k, str) else "")))
  ))


def _schema_keys(d: Any, allow_props: bool = True, filter_fn: bool = False) -> list[str]:
  if not isinstance(d, dict):
    return []
  for k in ("required_result_keys", "result_keys", "required", "required_fields"):
    ks = _extract_keys(d.get(k))
    if filter_fn and k in ("required", "required_fields"):
      ks = [x for x in ks if not _looks_like_filename(x)]
    if ks:
      return ks
  return list(dict.fromkeys(s for k in d["properties"] if (s := str(k).strip()))) if allow_props and isinstance(d.get("properties"), dict) else []


def _to_float(val: Any) -> float | None:
  if val is None or isinstance(val, bool):
    return None
  if isinstance(val, (int, float)):
    return float(val) if math.isfinite(float(val)) else None
  if isinstance(val, str):
    s = val.strip().replace("−", "-")
    for c in (s, m.group(1) if (m := _UNIT_NUM_RE.match(s)) else None):
      if c is not None:
        try:
          return fv if math.isfinite(fv := float(c)) else None
        except ValueError:
          pass
  return None


def resolve_contract_aliases(case_data: dict[str, Any]) -> dict[str, Any]:
  cd = case_data if isinstance(case_data, dict) else {}
  dg = lambda k: cd[k] if isinstance(cd.get(k), dict) else {}
  oc_r = cd.get("output_contract")
  oc = oc_r if isinstance(oc_r, dict) else {}
  rs, fs, rq, cons = dg("result_schema"), dg("figure_spec"), dg("requirements"), dict(dg("constraints"))

  if isinstance(oc_r, list):
    rfiles = list(dict.fromkeys(_flatten_files(oc_r)))
  else:
    rfiles = list(dict.fromkeys(next((cf for d in (oc, cd, rq) for k in _FILE_ALIAS_KEYS if (cf := _flatten_files(d.get(k)))), [])))
    if not rfiles and isinstance(oc.get("required"), list):
      rfiles = list(dict.fromkeys(nf for it in oc["required"] for nf in _flatten_files(it) if _looks_like_filename(nf)))
  if "result.json" not in rfiles:
    rfiles.append("result.json")

  kc = (
    _extract_keys(oc.get("required_result_keys")), _extract_keys(oc.get("result_keys")),
    _schema_keys(oc.get("result_schema")), _schema_keys(oc.get("result_json")), _schema_keys(rs),
    _extract_keys(cd.get("required_result_keys")), _extract_keys(cd.get("result_keys")),
    _extract_keys(rq.get("required_result_keys")), _extract_keys(rq.get("result_keys")),
    _schema_keys(oc, True, True),
  )
  rkeys = next((ks for ks in kc if ks), None) or list(contract_fields(cd).keys())

  def _mm(raw: Any, mul: float) -> float | None:
    if (v := _to_float(raw)) is None:
      return None
    if mul == 1.0 and isinstance(raw, str):
      sl = raw.strip().lower()
      mul = 10.0 if re.search(r"(?<![a-z])cm\s*$", sl) else (25.4 if re.search(r"(?<![a-z])(?:in|inch|inches)\s*$", sl) else 1.0)
    return round(v * mul, 3) if mul != 1.0 else v

  def _snum(k: str, val: float | int) -> None:
    if k not in cons or isinstance(cons.get(k), str) or cons.get(k) is None:
      cons[k] = val

  srcs = (cons, oc, oc["constraints"] if isinstance(oc.get("constraints"), dict) else {}, fs, rq, cd)
  dims = [
    (f"{b}_mm", (*(([(t, 1.0)] if t else [])), (f"{b}_mm", 1.0), (f"{b}_cm", 10.0), (f"{b}_in", 25.4)))
    for b, t in (("width", "target_width_mm"), ("height", "target_height_mm"), ("max_height", ""))
  ] + [("width_tolerance_mm", (("width_tolerance_mm", 1.0),))]
  for ck, kws in dims:
    if (v := next((val for s in srcs for k, m in kws if (val := _mm(s.get(k), m)) is not None), None)) is not None:
      _snum(ck, v)
  if (dv := next((int(round(v)) for s in srcs for dk in ("dpi", "min_dpi") if (v := _to_float(s.get(dk))) is not None and v > 0), None)) is not None:
    _snum("dpi", dv)
  for ck, aks in (("frozen_untouched_ids", ("frozen_untouched_ids", "preserve_ids")), ("allowed_edit_ids", ("allowed_edit_ids",))):
    if (cand := next((c for s in srcs for ak in aks if (c := s.get(ak))), None)):
      raw_i = cand.split(",") if isinstance(cand, str) else (list(cand.values()) if isinstance(cand, dict) else list(cand))
      if (fl := list(dict.fromkeys(str(x).strip() for x in raw_i if str(x).strip()))):
        cons[ck] = fl
  return {"required_files": rfiles, "required_result_keys": rkeys, "constraints": cons}


def _zip_office_has_cjk(fp: Path, ext: str) -> bool:
  try:
    with zipfile.ZipFile(fp, "r") as zf:
      ns = zf.namelist()
      nset = set(ns)
      if ext in (".xlsx", ".xlsm"):
        ts = [t for t in ("xl/workbook.xml", "xl/sharedStrings.xml") if t in nset]
      elif ext == ".docx":
        ts = ["word/document.xml"] if "word/document.xml" in nset else []
      else:
        ts = sorted(n for n in ns if re.match(r"^ppt/(?:slides|notesSlides|charts)/[^/]+\.xml$", n)) if ext == ".pptx" else []
      for tn in ts:
        with zf.open(tn) as fh:
          if _bytes_has_cjk(fh.read(32768)):
            return True
  except Exception:
    pass
  return False


def inspect_input_contract(input_dir: Path) -> dict[str, Any]:
  cp, tp, ed = input_dir / "case.json", input_dir / "task.md", input_dir / "environment"
  cd: Any = {}
  if cp.is_file():
    try:
      cd = json.loads(cp.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception:
      cd = {}
  cd = cd if isinstance(cd, dict) else {}
  ttxt = tp.read_text(encoding="utf-8-sig", errors="replace") if tp.is_file() else ""
  efiles = [(Path(dp) / fn).relative_to(input_dir).as_posix() for dp, _, fns in (os.walk(ed, followlinks=False) if ed.is_dir() else ()) for fn in sorted(fns)]
  rinfo = parse_resources_yaml(_find_resources_yaml(input_dir), input_dir)

  mats, mcjk = [], False
  for fp, rel in walk_material_files(input_dir):
    ext = fp.suffix.lower()
    mats.append({"relpath": rel, "abs_path": fp.resolve().as_posix(), "ext": ext, "size_bytes": fp.stat().st_size, "sha256": sha256_file(fp)})
    if not mcjk:
      if _has_cjk(rel) or (ext in (".xlsx", ".xlsm", ".docx", ".pptx") and _zip_office_has_cjk(fp, ext)):
        mcjk = True
      elif ext in (".csv", ".tsv", ".json", ".svg", ".txt", ".md"):
        try:
          with fp.open("rb") as fh:
            mcjk = _bytes_has_cjk(fh.read(16384))
        except Exception:
          pass

  exts = {m["ext"] for m in mats}
  mods = [k for k, ok in (("table", bool(exts & (_TABLE_EXTS | {".json"}))), ("svg", ".svg" in exts), ("pdf", ".pdf" in exts), ("office", bool(exts & {".docx", ".pptx"})), ("image", bool(exts & _IMAGE_EXTS))) if ok]
  res = resolve_contract_aliases(cd)
  cue = bool(res["constraints"].get("frozen_untouched_ids")) or bool(_EDIT_HINT_RE.search(ttxt)) or any(t in ttxt for t in ("编辑", "保留", "修改", "更新", "修订"))
  is_ed = "edit" in str(cd.get("mode") or "").lower() or (".svg" in exts and cue)
  arch = "preserve_edit_svg" if is_ed else ("extract_from_pdf" if (".pdf" in exts and not (exts & _TABLE_EXTS)) else ("create_from_table" if (exts & (_TABLE_EXTS | {".json"})) else "general_scientific_figure"))
  ncjk = "zh" in str(cd.get("language") or "").lower() or _has_cjk(ttxt) or mcjk
  return {
    "case_id": cd.get("case_id", input_dir.name), "workorder": cd.get("workorder", "source_value_chart"),
    "mode": cd.get("mode", arch), "detected_archetype": arch, "input_modalities": mods,
    "is_edit_task": is_ed, "language": cd.get("language", "zh-CN" if ncjk else "en"), "needs_cjk": ncjk,
    "constraints": res["constraints"], "required_files": res["required_files"], "required_result_keys": res["required_result_keys"],
    "advisory_hints": _extract_advisory_task_hints(ttxt), "materials": mats, "environment_files": efiles,
    "resources_yaml": rinfo, "has_task_md": tp.is_file(), "has_resources_yaml": rinfo["present"], "case_json_raw": cd,
  }


def _tpl_spec(v: Any) -> dict[str, Any]:
  if isinstance(v, dict):
    return v if any(k in v for k in ("type", "enum", "const", "default")) else {"type": "object"}
  if isinstance(v, str):
    s = v.strip()
    if "|" in s and len(ps := [x.strip() for x in s.split("|") if x.strip()]) >= 2:
      return {"type": "string", "enum": ps}
    return {"type": sl} if (sl := s.lower()) in _SCHEMA_TYPES else {"type": "string"}
  for tp, nm in ((list, "array"), (bool, "boolean"), (int, "integer"), (float, "number")):
    if isinstance(v, tp):
      return {"type": nm}
  return {"type": "null"} if v is None else {}


def contract_fields(case_raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
  if not isinstance(case_raw, dict):
    return {}
  oc = case_raw.get("output_contract") if isinstance(case_raw.get("output_contract"), dict) else {}
  for c in (oc.get("result_schema"), oc.get("result_json"), case_raw.get("result_schema"), oc):
    if isinstance(c, dict) and isinstance(c.get("properties"), dict):
      return c["properties"]
  for c in (oc.get("result_json"), oc.get("result_template"), oc.get("result"), case_raw.get("result_template")):
    if isinstance(c, dict) and c and not ({"properties", "required_fields", "required_result_keys"} & c.keys()):
      return {str(k): _tpl_spec(v) for k, v in c.items()}
  return {str(k): _tpl_spec(v) for k, v in oc.items() if k not in _CONTRACT_META and str(k).lower() not in _CONTRACT_META_LC} if oc else {}


_extract_schema_properties = contract_fields


def schema_empty(prop_schema: Any) -> Any:
  if not isinstance(prop_schema, dict):
    return []
  for k in ("const", "default"):
    if k in prop_schema:
      return prop_schema[k]
  if isinstance(prop_schema.get("enum"), list) and prop_schema["enum"]:
    return prop_schema["enum"][0]
  t = prop_schema.get("type")
  if isinstance(t, list):
    t = next((x for x in t if x != "null"), t[0] if t else None)
  return {"object": {}, "array": [], "string": "", "integer": 0, "number": 0.0, "boolean": False, "null": None}.get(t, [])


_schema_placeholder = schema_empty


def _matches_json_type(val: Any, schema_type: Any) -> bool:
  ts = schema_type if isinstance(schema_type, list) else [schema_type]
  return any((val is None) if t == "null" else (t in _TYPE_MAP and isinstance(val, _TYPE_MAP[t]) and (t not in ("integer", "number") or not isinstance(val, bool))) for t in ts)


def _coerce_for_schema(key: str, default_val: Any, has_default: bool, prop_schema: Any) -> Any:
  if not isinstance(prop_schema, dict):
    return default_val if has_default else []
  if "const" in prop_schema:
    return prop_schema["const"]
  if key in ("status", "case_status") and default_val == "incomplete":
    default_val = "partial"
  if isinstance(ev := prop_schema.get("enum"), list) and ev:
    if has_default and default_val in ev:
      return default_val
    return next((p for p in ("partial", "incomplete") if key in ("status", "case_status") and p in ev), ev[0])
  if has_default and ((st := prop_schema.get("type")) is None or _matches_json_type(default_val, st)):
    return default_val
  return schema_empty(prop_schema)


def coerce_result_to_schema(asm: dict[str, Any], schema_props: Any, case_status: str) -> None:
  if not isinstance(schema_props, dict):
    return
  ep = (
    ("complete", "ok", "pass", "passed", "success", "done") if case_status == "complete"
    else (("blocked", "failed", "fail", "error", "incomplete", "partial") if case_status == "blocked" else ("partial", "incomplete", "failed", "blocked"))
  )
  for k, s in schema_props.items():
    if k not in asm or not isinstance(s, dict):
      continue
    v = asm[k]
    if "const" in s:
      asm[k] = s["const"]
    elif isinstance(en := s.get("enum"), list) and en:
      if v not in en:
        asm[k] = next((c for c in ep if c in en), en[0]) if k in ("status", "case_status") else next((x for x in en if isinstance(v, str) and isinstance(x, str) and x.lower() == v.lower()), v)
    elif (st := s.get("type")):
      ts = st if isinstance(st, list) else [st]
      if _matches_json_type(v, ts):
        continue
      if "string" in ts:
        asm[k] = "; ".join(map(str, v)) if isinstance(v, list) else (str(v.get("file") or json.dumps(v, ensure_ascii=False)) if isinstance(v, dict) else ("" if v is None else str(v)))
      elif "array" in ts:
        asm[k] = [v] if isinstance(v, dict) else (([v] if v else []) if isinstance(v, str) else (list(v) if isinstance(v, tuple) else []))
      elif "object" in ts:
        asm[k] = {"items": v} if isinstance(v, list) else {"value": v}
      elif "boolean" in ts:
        asm[k] = v.lower() in ("true", "1", "yes", "ok", "complete") if isinstance(v, str) else bool(v)
      elif "integer" in ts and isinstance(v, float) and v.is_integer():
        asm[k] = int(v)
      elif "number" in ts and isinstance(v, str) and (nv := _to_float(v)) is not None:
        asm[k] = nv


def write_skeleton_result(output_dir: Path, contract: dict[str, Any], parse_status: str = "ok") -> Path:
  output_dir.mkdir(parents=True, exist_ok=True)
  rp = output_dir / "result.json"
  if rp.is_file() and rp.stat().st_size > 10:
    try:
      ex = json.loads(rp.read_text(encoding="utf-8"))
      if isinstance(ex, dict) and ex.get("status") == "complete":
        return rp
    except Exception:
      pass
  req = contract.get("required_files") or []
  srcs = [{"file": m["relpath"], "sha256": m["sha256"], "size_bytes": m["size_bytes"]} for m in (contract.get("materials") or [])]
  pj = lambda tok: next((f for f in req if tok in f.lower() and f.lower().endswith(".json")), "")
  sp = contract_fields(contract.get("case_json_raw") or {})
  defs: dict[str, Any] = {
    "case_id": contract["case_id"], "parse_status": parse_status, "case_status": "incomplete", "status": "incomplete",
    "editable_source": next((f for f in req if f.lower().endswith(".svg")), ""),
    "exported_files": [], "deliverables": [], "sources": srcs, "source_records": srcs, "element_mapping": {},
    "element_mapping_path": pj("mapping"), "edit_diff_path": pj("diff"), "extracted_table_path": pj("table"),
    "export_checks": {"verified": False, "note": "Initial skeleton; final QA pending."},
    "verification": {"all_gates_passed": False, "gates": {}},
    "change_log": ["Initialized skeleton result.json via probe_env.py"],
    "uncertainty": ["Figure generation and 6-gate verification have not yet completed."],
    "missing_information": [], "anomalies_detected": [], "preserved_regions": [], "extracted_cohort": {},
  }
  sk: dict[str, Any] = {"case_id": _coerce_for_schema("case_id", contract["case_id"], True, sp.get("case_id"))}
  for k in (contract.get("required_result_keys") or []):
    sk[k] = _coerce_for_schema(k, defs.get(k), k in defs, sp.get(k))
  for k in ("parse_status", "case_status", "status", "sources", "export_checks", "verification", "uncertainty", "change_log"):
    if k not in sk:
      sk[k] = _coerce_for_schema(k, defs[k], True, sp.get(k))
  _atomic_write_text(rp, json.dumps(sk, ensure_ascii=False, indent=2) + "\n")
  return rp


_PDF_TFP_RE = re.compile(
  r"^\s*(?:(?:(?i:(?:Supplementary\s+)?(?:Table|Figure|Fig\.))|[表图]|续表)\s*(S?\d+[A-Za-z]?)"
  r"|(?i:Panel)\s+([A-Z]|\d+))(?:\s*\((?i:cont(?:inued)?\.?)\))?[\s.:：—–(（-]"
)
_PDF_PROSE_TFP_RE = re.compile(r"^\s*(?:(?i:(?:Supplementary\s+)?(?:Table|Figure|Fig\.|Panel))\s*(?:S?\d+[A-Za-z]?|[A-Z]))\s+([a-z]{2,})\b")
_PDF_PROSE_STOP = frozenset("and or of to in for from with as at by on into are were was".split())
_PDF_SEC_RE = re.compile(r"^\s*\d+\.\s+[A-Z][a-z]{2,}")
_PDF_BIB_RE = re.compile(r"^\s*\d+\.\s+[A-Z][A-Za-z-]+\s+[A-Z]{1,3}[.,]")


def _join_fair(items: list[str], lim: int) -> str:
  if not items or lim <= 0:
    return ""
  if len(full := " | ".join(items)) <= lim:
    return full
  rb, caps, ri = max(lim - 3 * (len(items) - 1), len(items)), [0] * len(items), list(range(len(items)))
  while ri:
    sh = max(1, rb // len(ri))
    lo = [i for i in ri if len(items[i]) <= sh]
    if not lo:
      for i in ri:
        caps[i] = sh
      break
    for i in lo:
      caps[i] = len(items[i])
      rb -= caps[i]
    ri = [i for i in ri if i not in lo]
  return " | ".join(s[: max(1, c)].rstrip() for s, c in zip(items, caps))[:lim]


def _build_pdf_index(ex: dict[str, Any], max_bytes: int = 3500) -> list[dict[str, Any]]:
  pgs = ex.get("pages") or []
  if not pgs:
    return []
  cl = max(40, min(220, 2200 // len(pgs)))
  ol = max(120, min(600, 1500 // max(sum(bool(str(p.get("hybrid_ocr_text") or "").strip()) for p in pgs), 1)))
  rt, mt, out, hd = ex.get("tables") or [], ex.get("merged_tables") or [], [], []
  for pg in pgs:
    pn, tx = int(pg.get("page") or 0), str(pg.get("text") or "")
    t0, tk, t1, secs = [], set(), [], []
    for rl in tx.splitlines():
      s = re.sub(r"\s+", " ", rl).strip()
      if not s or _PDF_BIB_RE.match(s):
        continue
      if (m := _PDF_TFP_RE.match(s)):
        tg = re.match(r"^(?:supplementary\s+)?(table|figure|fig\.|panel|[表图]|续表)", s, re.I)
        key = f"{(tg.group(1) if tg else '').lower()} {(m.group(1) or m.group(2) or '').lower()}".strip()
        if (pm := _PDF_PROSE_TFP_RE.match(s)):
          if pm.group(1) not in _PDF_PROSE_STOP:
            t1.append((key, s))
        else:
          if s not in t0:
            t0.append(s)
          tk.add(key)
      elif _PDF_SEC_RE.match(s) and s not in secs:
        secs.append(s)
    pri = list(t0)
    for key, s in t1:
      if key not in tk and s not in pri:
        pri.append(s)
        tk.add(key)
    if pri:
      ps = _join_fair(pri, cl)
      rem = cl - len(ps) - 3
      cap = f"{ps} | {_join_fair(secs, rem)}" if (secs and rem >= 24) else ps
    elif secs:
      cap = _join_fair(secs, cl)
    else:
      hd.append(len(out))
      cap = re.sub(r"\s+", " ", tx).strip()[:cl]
    tb = (
      [int(t.get("row_count") or 0) for t in rt if int(t.get("page") or 0) == pn]
      if rt
      else [int(t.get("row_count") or 0) for t in mt if int(t.get("page_start") or 0) <= pn <= int(t.get("page_end") or 0)]
    )
    ho = str(pg.get("hybrid_ocr_text") or "").strip()
    os_ = " | ".join(s for l in ho.splitlines() if (s := re.sub(r"\s+", " ", l).strip()))[:ol] if ho else ""
    out.append({"p": pn, "ch": int(pg["char_count"]) if pg.get("char_count") is not None else len(tx), "it": len(pg.get("italic_spans") or []), "cap": cap, **({"tbl": tb} if tb else {}), **({"ocr": os_} if os_ else {})})
  el = lambda o: len(_jenc(o).encode("utf-8"))
  for i in hd:
    if el(out) <= max_bytes:
      break
    out[i].pop("cap", None)
  while el(out) > max_bytes and any(len(x.get("cap", "")) > 8 for x in out):
    tc = sum(len(x.get("cap", "")) for x in out)
    r = max(0.25, min(0.75, (tc - (el(out) - max_bytes) - len(out) * 2) / max(tc, 1)))
    for x in out:
      if len(x.get("cap", "")) > 8:
        x["cap"] = x["cap"][: max(8, int(len(x["cap"]) * r))]
  while el(out) > max_bytes and any(len(x.get("ocr", "")) > 24 for x in out):
    for x in out:
      if len(x.get("ocr", "")) > 24:
        x["ocr"] = x["ocr"][: max(24, len(x["ocr"]) * 2 // 3)]
  return out


def _compact_stdout(compact: dict[str, Any], max_bytes: int = 5400) -> dict[str, Any]:
  fits = lambda o: len(_jenc(o).encode("utf-8")) <= max_bytes - 1
  if fits(compact):
    return compact
  tr, sl, note = dict(compact), compact.get("source_ledger"), "Full tables/text saved in source_ledger.json"
  if isinstance(sl, dict):
    csl = dict(sl)
    if isinstance(csl.get("sources"), list):
      drop = {"pages_text_preview", "preview_rows"}
      tr["source_ledger"] = {**csl, "sources": _drop_keys(csl["sources"], drop)}
      if fits(tr):
        return tr
      if isinstance(csl.get("missing_cells"), list):
        csl["missing_cells"] = csl["missing_cells"][:6]
      if isinstance(tr.get("constraints"), dict):
        tr["constraints"] = _shrink_json(tr["constraints"], 110, None)
      for st in (set(), {"rows"}, {"merged_tables", "italic_spans_by_page"}, {"sheets", "layers", "headers", "keys"}):
        drop |= st
        tr["source_ledger"] = {**csl, "sources": _drop_keys(csl["sources"], drop), **({"stdout_note": note} if "merged_tables" in drop else {})}
        if fits(tr):
          return tr
      for k in ("advisory_hints", "edited_svg_export_cascade"):
        tr.pop(k, None)
        if fits(tr):
          return tr
      tr["source_ledger"] = {**csl, "sources": _drop_keys(csl["sources"], drop | {"pdf_index"}), "stdout_note": note}
      if fits(tr):
        return tr
    tr["source_ledger"] = {**{k: csl[k] for k in ("ledger_path", "parse_status", "missing_cells_total", "units_reconciled_count", "failed_files") if k in csl}, "stdout_note": note}
    if fits(tr):
      return tr
  for k in ("advisory_hints", "edited_svg_export_cascade", "materials", "source_ledger"):
    if k in tr and k not in _PROTECTED_KEYS:
      if k == "materials" and isinstance(tr[k], list) and len(tr[k]) > 5:
        tr[k] = tr[k][:5]
        if fits(tr):
          return tr
      tr.pop(k, None)
      if fits(tr):
        return tr
  return tr


def _summarize_source(s: dict[str, Any]) -> dict[str, Any]:
  ex = s.get("extracted") or {}
  g, k = ex.get, ex.get("kind")
  it: dict[str, Any] = {"relpath": s["relpath"], "kind": k, "sha256": s["sha256"], **({"error": str(s["error"])[:200]} if s.get("error") else {})}
  if k == "table":
    it.update(headers=g("headers"), row_count=g("row_count"), rows_truncated=bool(g("rows_truncated")), **({"rows": g("rows")} if (g("row_count") or 0) <= 20 else {}))
  elif k == "workbook":
    shs = g("sheets", [])
    it.update(
      rows_truncated=any(bool(sh.get("rows_truncated")) for sh in shs),
      sheets=[{"sheet": sh["sheet"], "rows": sh["row_count"], "rows_truncated": bool(sh.get("rows_truncated")), "headers": sh["headers"], **({"preview_rows": sh["rows"][:3]} if sh.get("rows") else {})} for sh in shs],
      **({"uncached_formulas_detected": True, "uncached_formula_count": g("uncached_formula_count", 0)} if g("uncached_formulas_detected") else {}),
    )
  elif k == "svg":
    it.update(viewBox=g("viewBox"), width=g("width"), height=g("height"), layers=[ly["id"] for ly in g("layers", [])[:25]], text_count=g("text_count"))
  elif k == "pdf":
    at = g("merged_tables") or g("tables", [])
    pv = lambda t: t[:360] + ("\n" + "\n".join(c[:3]) if (c := [l.strip()[:140] for l in t[360:].splitlines() if re.match(r"^\s*(?:Table\s+S?\d+|表\s*S?\d+|续表)", l, re.I)]) else "")
    it.update(
      page_count=g("page_count"), ocr_used=g("ocr_used"), rows_truncated=any(bool(t.get("rows_truncated")) for t in at), merged_tables=at[:5],
      italic_spans_by_page={str(pg["page"]): pg.get("italic_spans", [])[:15] for pg in g("pages", [])[:6]},
      pages_text_preview={str(pg["page"]): pv(str(pg.get("text") or "")) for pg in g("pages", [])[:6]},
      pdf_index=_build_pdf_index(ex), **({"hybrid_image_pages": ex["hybrid_image_pages"]} if g("hybrid_image_pages") else {}),
    )
  elif k == "json":
    d = g("data")
    if isinstance(d, dict):
      it.update(keys=list(d)[:25], item_count=len(d), **({"truncated_list_lengths": ex["truncated_list_lengths"]} if g("truncated_list_lengths") else {}))
    elif isinstance(d, list):
      it.update(item_count=int(g("item_count") or len(d)), **({"keys": list(d[0])[:25]} if d and isinstance(d[0], dict) else {}))
    else:
      it["item_count"] = int(g("item_count") or 0)
  elif k == "docx":
    it.update(paragraph_count=len(g("paragraphs") or []), table_count=len(g("tables") or []))
  elif k == "pptx":
    sls = g("slides") or []
    it.update(
      slide_count=int(g("slide_count") or len(sls)), paragraph_count=sum(len(sl.get("texts") or []) for sl in sls),
      table_count=sum(len(sl.get("tables") or []) for sl in sls), chart_count=len(g("charts") or []), note_count=len(g("notes") or []),
    )
  elif k == "inline_table":
    tbls = g("tables") or []
    rows_fn = lambda t: {"headers": t.get("headers"), "row_count": t.get("row_count"), **({"rows": t.get("rows")} if (t.get("row_count") or 0) <= 10 else {})}
    it.update(source_kind="inline_table", table_count=len(tbls), tables=[rows_fn(t) for t in tbls[:4]])
  elif k == "text" and g("tables"):
    it["table_count"] = len(g("tables") or [])
  elif k == "binary_asset" and g("asset_type") == "raster_image":
    it.update({ak: ex[ak] for ak in ("asset_type", "width", "height", "valid_image") if ak in ex})
  return it


def main() -> int:
  ap = argparse.ArgumentParser(description="Probe contract, materials, fonts, and tools in one step.")
  for fl in ("--input-dir", "--work-dir", "--output-dir"):
    ap.add_argument(fl, required=True)
  ap.add_argument("--init-skeleton", action="store_true")
  ap.add_argument("--extract", action="store_true")
  args = ap.parse_args()

  in_d, wrk_d, out_d = Path(args.input_dir).resolve(), Path(args.work_dir).resolve(), Path(args.output_dir).resolve()
  wrk_d.mkdir(parents=True, exist_ok=True)
  out_d.mkdir(parents=True, exist_ok=True)
  ensure_writable_mplconfig(wrk_d)
  wjson = lambda p, o: _atomic_write_text(p, json.dumps(o, ensure_ascii=False, indent=2) + "\n")

  contract = inspect_input_contract(in_d)
  case_raw = contract.get("case_json_raw") or {}
  wjson(wrk_d / "output_contract.snapshot.json", case_raw.get("output_contract") or case_raw)

  fonts = probe_fonts(load_styles(), work_dir=wrk_d, extra_font_dirs=(contract.get("resources_yaml") or {}).get("font_dirs") or [])
  env = probe_packages_and_clis(fontconfig_file=fonts.get("fontconfig_file"))

  pst, lsum = "ok", None
  if args.extract:
    sdir = str(Path(__file__).resolve().parent)
    if sdir not in sys.path:
      sys.path.insert(0, sdir)
    import extract_source
    led = extract_source.extract_all(in_d)
    pst = str(led.get("parse_status") or "ok")
    if not contract["needs_cjk"] and _obj_has_cjk(led.get("sources", [])):
      contract["needs_cjk"] = True
      if not case_raw.get("language"):
        contract["language"] = "zh-CN"
    lp = wrk_d / "source_ledger.json"
    wjson(lp, led)
    lsum = {
      "ledger_path": lp.as_posix(), "parse_status": pst, "missing_cells_total": led["missing_cells_total"],
      "missing_cells_by_column": led.get("missing_cells_by_column") or {}, "missing_cells": (led.get("missing_cells") or [])[:12],
      "units_reconciled_count": int(led.get("units_reconciled_count") or 0), "warnings": (led.get("warnings") or [])[:5],
      "failed_files": (led.get("failed_files") or [])[:5], "sources": [_summarize_source(s) for s in led["sources"]],
    }

  skel = write_skeleton_result(out_d, contract, parse_status=pst).as_posix() if args.init_skeleton else None
  out_probe = wrk_d / "env_probe.json"
  wjson(out_probe, {
    "skill_root": SKILL_ROOT.as_posix(), "input_dir": in_d.as_posix(), "work_dir": wrk_d.as_posix(), "output_dir": out_d.as_posix(),
    "parse_status": pst, "contract": {k: v for k, v in contract.items() if k != "case_json_raw"},
    "fonts": fonts, "environment": env, "skeleton_result_json": skel, "ledger_path": lsum["ledger_path"] if lsum else None,
  })
  compact = {
    "probe_file": out_probe.as_posix(), "parse_status": pst, "skeleton_result_json": skel,
    **{k: contract[k] for k in ("case_id", "detected_archetype", "input_modalities", "needs_cjk", "required_files", "required_result_keys", "constraints")},
    "materials": [{"relpath": m["relpath"], "ext": m["ext"], "bytes": m["size_bytes"], "sha256": m["sha256"]} for m in contract["materials"]],
    "python_packages": sorted(pk for pk, ok in (env.get("python_packages") or {}).items() if ok),
    "latin_font": fonts["latin_recommended"], "cjk_font": fonts["cjk_recommended"], "pdf_cjk_via_chromium": fonts["pdf_cjk_via_chromium"],
    "playwright_chromium_ready": env["playwright_chromium_ready"], "edited_svg_export_cascade": env["recommended_edited_svg_export_cascade"],
    **({"advisory_hints": contract["advisory_hints"]} if contract.get("advisory_hints") else {}),
    **({"source_ledger": lsum} if lsum is not None else {}),
  }
  safe_print_json(_compact_stdout(compact), compact_max=5400)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
