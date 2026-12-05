#!/usr/bin/env python3
"""Bundled standalone synthetic regression tests for `source-value-charts` (v3.0.0).

All fixtures run in temp dirs as synthetic checks (never official cases).
Run: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s /skills/weekly-skill/tests -v
"""
from __future__ import annotations
import sys
sys.dont_write_bytecode = True
import hashlib, json, os, re, subprocess, tempfile, unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
  sys.path.insert(0, str(SCRIPTS_DIR))

_sha256 = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
_rj = lambda p: json.loads(p.read_text("utf-8"))
_td = lambda: tempfile.TemporaryDirectory(prefix="svc_st_")
def _wt(p: Path, s: str) -> Path:
  p.write_text(s, "utf-8"); return p
def _wj(p: Path, o) -> Path:
  return _wt(p, json.dumps(o))
def _py(args, **kw):
  return subprocess.run([sys.executable, "-B", *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


class BundledSkillSelfTests(unittest.TestCase):
  """Fast, offline, clean-room self-tests."""

  def test_01_frontmatter_manifest_and_utf8_hygiene(self) -> None:
    t, le = self.assertTrue, self.assertLessEqual; sm = SKILL_ROOT / "SKILL.md"; t(sm.is_file()); raw = sm.read_text("utf-8")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", raw, re.DOTALL); self.assertIsNotNone(m); fm = m.group(1)
    dm = re.search(r"^description:\s*(.+)$", fm, re.MULTILINE); t("name: source-value-charts" in fm and dm)
    le(len(dm.group(1).strip()), 450); le(sm.stat().st_size, 22_000)
    sec = re.search(r"^##\s+Bundled Files Manifest\s*$(.*?)(?=^##\s+|\Z)", raw, re.MULTILINE | re.DOTALL); self.assertIsNotNone(sec)
    mp = set(re.findall(r"^\|\s*`([^`]+)`\s*\|", sec.group(1), re.MULTILINE)); self.assertEqual(len(mp), 17)
    for rel in sorted(mp):
      p = SKILL_ROOT / rel; t(p.is_file(), rel); d = p.read_bytes(); t(not d.startswith(b"\xef\xbb\xbf"), rel)
      txt = d.decode("utf-8", errors="strict")
      if p.suffix == ".py": t("sys.dont_write_bytecode = True" in txt[:900], rel)

  def test_02_all_script_clis_help_from_unrelated_cwd(self) -> None:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    with _td() as td:
      for py in sorted(SCRIPTS_DIR.glob("*.py")):
        pr = _py([py, "--help"], cwd=td, env=env, timeout=20)
        self.assertEqual(pr.returncode, 0, f"{py.name}: {pr.stderr}")

  def test_03_probe_env_schema_typed_skeleton_and_inline_table(self) -> None:
    eq, isi, t = self.assertEqual, self.assertIsInstance, self.assertTrue
    with _td() as td:
      r = Path(td); inp, wrk, out = r / "i", r / "w", r / "o"; (inp / "materials").mkdir(parents=True); wrk.mkdir(); out.mkdir()
      _wt(inp / "task.md", "# Task\nDose is 10 mM (not 10 mm width!).\n\n| Group | Mean | SD |\n| --- | --- | --- |\n| Ctrl | 10.0 | 0.8 |\n| Drug | 18.5 | 1.2 |\n")
      _wj(inp / "case.json", {"case_id": "syn_in_01", "output_contract": {"required_files": [{"path": "result.json", "required": True}, {"path": "fig.svg", "required": True}, {"path": "opt.pptx", "required": False}], "result_schema": {"type": "object", "required": ["case_id", "status", "metrics", "count"], "properties": {"case_id": {"type": "string"}, "status": {"type": "string", "enum": ["partial", "complete"]}, "metrics": {"type": "object"}, "count": {"type": "integer"}}}}})
      sm = json.loads(_py([SCRIPTS_DIR / "probe_env.py", "--input-dir", inp, "--work-dir", wrk, "--output-dir", out, "--init-skeleton", "--extract"], check=True).stdout)
      eq(sm["parse_status"], "ok"); isi(sm.get("python_packages"), list)
      t("fig.svg" in sm["required_files"] and "opt.pptx" not in sm["required_files"])
      t(((sm.get("constraints") or {}).get("advisory_task_hints") or {}).get("mentioned_width_mm") != 10.0)
      sk = _rj(out / "result.json"); eq(sk["status"], "partial"); isi(sk["metrics"], dict); isi(sk["count"], int)

  def test_04_journal_styles_hierarchy_and_chart_utilities(self) -> None:
    import chart_primitives as cp; eq = self.assertEqual
    st = _rj(SKILL_ROOT / "references" / "journal_styles.json"); self.assertIn("semantic", st)
    for n, p in st["presets"].items():
      self.assertTrue(p["font_size_suptitle"] > p["font_size_panel_title"] and p["font_size_footnote"] >= 7.0, n)
    eq((cp.fmt_minus("-1.85"), cp.fmt_minus("Sample-1"), cp.wcag_text_color("#111827"), cp.wcag_text_color("#F8FAFC")), ("\u22121.85", "Sample-1", "#FFFFFF", "#111827"))
    with _td() as td:
      d = Path(td)
      w, h = cp.parse_svg_dimensions_mm(_wt(d / "d.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="180mm" viewBox="0 0 600 300"></svg>'))
      cl = cp.sanitize_svg_for_html5(_wt(d / "n.svg", '<svg:svg xmlns:svg="http://www.w3.org/2000/svg"><svg:rect width="10" height="10"/></svg:svg>'))
    self.assertAlmostEqual(w, 180.0, places=2); self.assertAlmostEqual(h, 90.0, places=2)
    self.assertTrue("<svg" in cl and "<svg:svg" not in cl)

  def test_05_svg_edit_guard_bars_nonbar_and_scoped_preservation(self) -> None:
    import svg_edit_guard as g
    src = (
      '<?xml version="1.0" encoding="utf-8"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180">'
      '<style>.s-ctrl{fill:#64748B;} .s-treat{stroke:#0072B2;}</style>'
      '<g id="frozen_panel"><!-- KEEP --><rect id="f_bar" class="s-ctrl" x="20" y="60" width="24" height="80"/><text id="f_lbl" x="32" y="54">40.0</text></g>'
      '<g id="edit_panel" transform="translate(100,0)">'
      '<path id="bar_zero" d="M 10 140 L 34 140 L 34 140 L 10 140 Z" fill="#0072B2"/>'
      '<line id="err_stem" x1="22" y1="140" x2="22" y2="140" stroke="#111"/><text id="bar_lbl" x="22" y="134">0.0</text>'
      '<polyline id="curve_a" class="s-treat" points="60,120 90,100 120,80" fill="none"/><circle id="pt_1" cx="90" cy="100" r="4" fill="#0072B2"/>'
      '<rect id="hm_c1" x="140" y="40" width="30" height="24" fill="#F8FAFC"/><text id="hm_t1" x="155" y="55" fill="#111827">0.1</text>'
      '<rect id="leg_sw" x="140" y="90" width="12" height="8" fill="#0072B2"/><text id="leg_tx" x="158" y="97">Series A</text>'
      '</g><text id="watermark" x="10" y="170">Archive</text></svg>'
    )
    with _td() as td:
      d = Path(td); po, pe_ = _wt(d / "o.svg", src), d / "e.svg"; tr, rt = g.load_svg(po)
      g.update_bar(rt, "bar_zero", 25.0, baseline=140.0, px_per_unit=2.0, new_sd=2.0, err_stem="err_stem", label_target="bar_lbl", label_text="25.0", label_offset=None)
      g.update_polyline_vertex(rt, "curve_a", 1, 90.0, 72.0); g.update_point(rt, "pt_1", x=90.0, y=72.0)
      g.update_heatmap_cell(rt, "hm_c1", "#1B365D", label_id="hm_t1", label_text="2.4", auto_contrast=True)
      g.update_legend_swatch(rt, "leg_sw", fill="#D55E00", label_id="leg_tx", label_text="Series A (v2)")
      g.save_svg(tr, pe_); _, r2 = g.load_svg(pe_)
      self.assertAlmostEqual(float(g.find_by_id(r2, "bar_lbl").get("y")), 80.0, places=2)
      self.assertEqual(g.find_by_id(r2, "hm_t1").get("fill"), "#FFFFFF")
      al = "bar_zero err_stem bar_lbl curve_a pt_1 hm_c1 hm_t1 leg_sw leg_tx".split()
      df = g.verify_preservation_and_diff(po, pe_, ["frozen_panel"], allowed_edit_ids=al)
      self.assertTrue(df["source_preserving_verified"] and df["scope_verified"] and not df["out_of_scope_ids"], df)
      g.set_text(r2, "watermark", "Tampered"); pb = d / "b.svg"; g.save_svg(r2.getroottree(), pb)
      db = g.verify_preservation_and_diff(po, pb, ["frozen_panel"], allowed_edit_ids=al)
      self.assertTrue(not db["scope_verified"] and "watermark" in db["out_of_scope_ids"])

  def test_06_reconciler_raw_gt50_decimal_reread_and_reverse_lookup(self) -> None:
    import provenance_reconciler as pr; t = self.assertTrue
    with _td() as td:
      r = Path(td); inp = r / "in"; (inp / "materials").mkdir(parents=True)
      _wt(inp / "materials" / "large.csv", "\n".join(["id,value"] + [f"S{i},{i * 1.25:.2f}" for i in range(1, 81)]) + "\n")
      lp = _wj(r / "source_ledger.json", {"input_dir": str(inp), "parse_status": "ok", "sources": [{"relpath": "materials/large.csv", "kind": "csv", "parse_status": "ok", "tables": [{"headers": ["id", "value"], "total_rows": 80, "rows": []}]}]})
      sp = _wt(r / "fig.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><text font-family="Arial, DejaVu Sans, sans-serif">IC\u2085\u2080 = 10\u207b\u00b3 \u03bcM</text><rect id="mark_75" x="10" y="10" width="10" height="20"/></svg>')
      ck = "materials/large.csv:row=76:col=value"
      mp = _wj(r / "element_mapping.json", {"elements": [{"svg_id": "mark_75", "source_file": "materials/large.csv", "source_row": 76, "source_col": "value", "value": 93.75, "raw": "93.75"}], "cell_to_marks": {ck: ["mark_75"]}, "mark_to_cells": {"mark_75": [ck]}})
      res = pr.reconcile_provenance(sp, mp, lp, input_dir=inp); gl = pr.audit_svg_font_glyphs(sp)
      t(res.get("raw_source_reread") and res["layer1_checked"] == 1 and not res["warnings"], res)
      t(not gl["defects"] and not gl["missing_glyphs"], gl)
      rl = json.loads(_py([SCRIPTS_DIR / "provenance_reconciler.py", "--mapping", mp, "--reverse-lookup", "--mark", "mark_75", "--input-dir", inp], check=True).stdout)
      t(any(rl.get(k) for k in ("matches", "marks", "elements", "results")), rl)

  def test_07_synthetic_example_script_and_deterministic_pptx(self) -> None:
    import chart_primitives as cp
    with _td() as td:
      out = Path(td)
      info = json.loads(_py([SKILL_ROOT / "examples" / "run_synthetic_example.py", "--out-dir", out], cwd=td, check=True, timeout=60).stdout)
      self.assertTrue(all((out / f).is_file() for f in ("synthetic_fig.svg", "synthetic_fig.png", "element_mapping.json")) and info["bindings"] >= 3)
      try: import pptx  # noqa: F401
      except ImportError: return
      p1, p2 = out / "s1.pptx", out / "s2.pptx"
      for tg in (p1, p2):
        cp.build_pptx_preview(out / "synthetic_fig.png", tg, title="Synthetic dose response", caption="Synthetic (n = 3; 100 \u03bcM NA omitted).", kicker="DEMO", takeaways=["Max: 72%", "NA: 1", "n = 3"], source_note="examples/synthetic_table.json")
      self.assertEqual(_sha256(p1), _sha256(p2))

  def test_08_template_contract_pipe_enum(self) -> None:
    import probe_env as pe, verify_figure as vf; eq = self.assertEqual
    raw = {"case_id": "syn_tpl", "output_contract": {"result_json": {"case_id": "string", "status": "complete|partial|blocked", "metrics": {}, "tags": [], "count": 0}}}
    cf = pe.contract_fields(raw)
    eq((cf["status"]["enum"], pe.schema_empty(cf["metrics"]), pe.schema_empty(cf["count"])), (["complete", "partial", "blocked"], {}, 0))
    with _td() as td:
      eq(_rj(pe.write_skeleton_result(Path(td), {**pe.resolve_contract_aliases(raw), "case_id": "syn_tpl", "case_json_raw": raw}))["status"], "partial")
    asm = {"status": "incomplete", "count": 3.0, "tags": "x"}; vf._coerce_asm(asm, cf, "partial")
    eq((asm["status"], asm["count"], asm["tags"], "metrics" in asm), ("partial", 3, ["x"], False))

  def test_09_utf16_csv_and_symbol_lookbehind(self) -> None:
    import extract_source as es; eq = self.assertEqual
    with _td() as td:
      inp = Path(td) / "i"; (inp / "materials").mkdir(parents=True); tx = "group,mean\nCtrl,12.5\nDrug,24.0\n"
      (inp / "materials" / "le.csv").write_bytes(tx.encode("utf-16"))
      (inp / "materials" / "be.csv").write_bytes(b"\xfe\xff" + tx.encode("utf-16-be"))
      led = es.extract_all(inp); bn = {Path(s["relpath"]).name: s["extracted"] for s in led["sources"]}
      eq((led["parse_status"], bn["le.csv"]["headers"], len(bn["le.csv"]["rows"]), bn["be.csv"]["headers"], len(bn["be.csv"]["rows"])), ("ok", ["group", "mean"], 2, ["group", "mean"], 2))
    eq((es._reconcile_symbol_units("1.5e-3 mM", "10 \u03bcM"), es._reconcile_symbol_units("10 mM", "10 \u03bcM")), ("1.5e-3 mM", "10 \u03bcM"))

  def test_10_arc_forbid_rgba_and_selector(self) -> None:
    from lxml import etree; import svg_edit_guard as seg, verify_figure as vf; eq = self.assertEqual
    self.assertTrue(vf._norm_geom(etree.fromstring('<path d="M 0 0 A 5 5 0 0110 5 L 10 10 Z"/>'), "path"))
    eq((vf._has_forbid("12", "12.5"), vf._has_forbid("12", "n = 12 ok")), (False, True))
    rt = etree.fromstring('<svg xmlns="http://www.w3.org/2000/svg"><rect id="c1" width="20" height="20" fill="#000"/><text id="t0">a</text><text id="t1">b</text></svg>')
    eq(seg.find_target(rt, selector="text[0]").get("id"), "t0")
    seg.update_heatmap_cell(rt, "c1", "rgba(0,0,0,0.12)", label_id="t0", label_text="0.5", auto_contrast=True)
    eq(seg.find_by_id(rt, "t0").get("fill"), "#111827")

  def test_11_builder_codegen_standalone_rot90_and_pdf_norm(self) -> None:
    import ast, matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt, chart_primitives as cp, verify_figure as vf; t = self.assertTrue
    with _td() as td:
      d = Path(td); i, w, o = d / "i", d / "w", d / "o"; (i / "materials").mkdir(parents=True); w.mkdir(); o.mkdir()
      _wt(i / "materials" / "syn.csv", "group,mean,sd\nCtrl,10.0,0.8\nTreat,24.5,1.4\nNA_grp,NA,NA\n")
      spec = {
        "style": "nature_single", "cjk": False, "title": "Synthetic *In Vitro* Assay",
        "outputs": {"svg": "fig.svg", "pdf": "fig.pdf", "png": "fig.png", "mapping": "element_mapping.json", "script": "build_fig.py", "dpi": 150},
        "panels": [{"type": "bar", "label": "A", "title": "Signal", "xlabel": "Group", "ylabel": "Value", "data": {"source": "materials/syn.csv", "x": "group", "y": "mean", "sd": "sd"}}],
      }
      sp = _wj(w / "chart_spec.json", spec)
      res = json.loads(_py([SCRIPTS_DIR / "chart_builder.py", "build", "--spec", sp, "--input-dir", i, "--work-dir", w, "--output-dir", o], check=True, timeout=60).stdout)
      sc = o / "build_fig.py"; src = sc.read_text("utf-8")
      t(sc.is_file() and (o / "fig.svg").is_file() and (o / "element_mapping.json").is_file(), res)
      t("base64" not in src and "zlib" not in src and "SVC_STANDALONE_BUNDLE_V1" not in src)
      t(vf._is_standalone_script(src)[0] if isinstance(vf._is_standalone_script(src), tuple) else vf._is_standalone_script(src))
      ast.parse(src)
      rr = vf.verify_rerender(sc, i, o, ["fig.svg"], timeout_s=45); t(rr["standalone_zero_skill_dep"] and rr["status"] == "ok", rr)
      self.assertEqual(cp.fmt_p("<0.0001"), "p < 0.0001")
      self.assertEqual(cp.fmt_p("p=<0.05"), "p < 0.05")
      cp.setup_journal_style(cjk=False); fig, ax = plt.subplots(figsize=(3, 2))
      cp.apply_axes_style(ax, xlim=(0, 2), ylim=(0, 5))
      cp.draw_rich_text(ax, -0.18, 0.5, [("Signal", {"italic": True}), (" (a.u.)", {})], rotation=90, coords="axes")
      rs = d / "r.svg"; cp.save_clean_svg(fig, rs); plt.close(fig); rt = rs.read_text("utf-8"); t("rotate(-90" in rt and "<tspan" in rt)
      mk = lambda dt, h: f"%PDF-1.4\n1 0 obj<</CreationDate (D:{dt}+00'00')>>endobj\ntrailer<</ID [<{h*16}><{h*16}>]>>\n%%EOF\n".encode()
      p1, p2, r1 = d / "a.pdf", d / "b.pdf", mk("20250102030405", "1")
      p1.write_bytes(r1); p2.write_bytes(mk("20261205173000", "a")); t(cp._normalize_pdf_file(p1) and cp._normalize_pdf_file(p2))
      self.assertEqual((len(p1.read_bytes()), _sha256(p1)), (len(r1), _sha256(p2)))

  def test_12_receipts_attrs_six_cp_and_helpers(self) -> None:
    import extract_source as es, probe_env as pe, provenance_reconciler as pr, verify_figure as vf; t, eq = self.assertTrue, self.assertEqual
    t(es._is_valid_text_table([["Group", "Mean", "SD"], ["Ctrl", "10.0", "0.8"], ["Drug", "22.5", "1.4"]]) and not es._is_valid_text_table([["a", "b"], ["c", "d"]]))
    idx = pe._build_pdf_index({"pages": [{"page": 1, "text": "Table 1. Pilot screen\nSome prose\nTable 2. Main assay cohort"}], "tables": []})
    t("Table 1" in idx[0]["cap"] and "Table 2" in idx[0]["cap"], idx)
    rc_meta = pe.resolve_contract_aliases({"case_id": "cm", "output_contract": {"expected_outputs": ["f.svg"], "notes": "ignore"}})
    t("expected_outputs" not in rc_meta["required_result_keys"] and "notes" not in rc_meta["required_result_keys"], rc_meta)
    with _td() as td:
      d = Path(td); ft = d / "b.ttc"; ft.write_bytes(b"BAD"); ok = {"defects": [], "warnings": []}
      eq(pe.extract_ttc_face_for_mpl(str(ft), 0, d), (None, None))
      six = vf._six_cp("ok", [], [], [], {"valid_xml": True, "viewBox": "0 0 10 10", "text_count": 8, **ok}, ok, ok, {"executed": True, "tier_b_small_texts": [{"text": "s", "font_pt": 6.5}], "tiny_texts": []}, ok, None, False, False, {}, {"duplicate_ids": [], "wcag_warnings": 0, "hairline_warnings": 0, "ascii_minus_count": 0, "blank_band_pct": 0.0}, None)
      eq((six["legend_annotations"]["status"], six["legend_annotations"]["tier_b_small_label_count"]), ("pass", 1))
      t(not any("snake_case" in w for w in pr.audit_svg_design(_wt(d / "s.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 40"><text x="5" y="20" fill="#111">sample_group_a</text></svg>'))["warnings"]))
      i, w, o = d / "i", d / "w", d / "o"; (i / "materials").mkdir(parents=True); w.mkdir(); o.mkdir()
      _wt(i / "materials" / "v.csv", "g,v\nCtrl,10\nDrug,20\n"); _wj(i / "case.json", {"case_id": "syn_v30", "output_contract": {"required_files": ["f.svg", "result.json"]}})
      sp = _wj(w / "spec.json", {"style": "nature_single", "cjk": False, "outputs": {"svg": "f.svg", "mapping": "element_mapping.json", "script": "bf.py"}, "panels": [{"type": "bar", "title": "Syn Bar", "xlabel": "G", "ylabel": "V", "data": {"source": "materials/v.csv", "x": "g", "y": "v"}}]})
      _py([SCRIPTS_DIR / "chart_builder.py", "build", "--spec", sp, "--input-dir", i, "--work-dir", w, "--output-dir", o], check=True, timeout=60)
      st = (o / "f.svg").read_text("utf-8"); t("data-mapping-id=" in st and "data-layer=" in st); _wj(w / "source_ledger.json", es.extract_all(i))
      ec = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}; ec["PYTHONDONTWRITEBYTECODE"] = "1"
      vp = _py([SCRIPTS_DIR / "verify_figure.py", "--input-dir", i, "--work-dir", w, "--output-dir", o, "--script", o / "bf.py", "--skip-browser", "--write-result"], env=ec, check=True)
      vout = json.loads(vp.stdout); t("warnings_preview" not in vout and vout.get("all_gates_passed") is True, vout)
      t(all((o / f).is_file() for f in ("rerender_check.json", "source_audit.json", "versions.json", "provenance_summary.md")))
      vj, rj = _rj(o / "versions.json"), _rj(o / "result.json")
      eq((vj["timestamp_mode"], vj["source_date_epoch"]), ("deterministic_pinned", 946684800))
      t("<OUT>" not in vj.get("rerun_command", "") and "/app/output/bf.py" in vj.get("rerun_command", ""), vj)
      t((o / "provenance_summary.md").stat().st_size <= 1500 and "result.json" not in rj["exported_files"] and "versions.json" in rj["exported_files"])

  def test_13_apply_edit_and_update_cell_check_revision(self) -> None:
    t = self.assertTrue
    with _td() as td:
      d = Path(td); i, w, o = d / "i", d / "w", d / "o"; (i / "materials").mkdir(parents=True); w.mkdir(); o.mkdir()
      src_svg = '<?xml version="1.0" encoding="utf-8"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 140"><g id="keep"><rect id="r_k" x="15" y="40" width="20" height="80" fill="#64748B"/><text id="t_k" x="25" y="34">40</text></g><g id="ed"><rect id="r_e" x="70" y="60" width="20" height="60" fill="#0072B2"/><text id="t_e" x="80" y="54">30</text></g><text id="ttl" x="110" y="18">Old</text></svg>'
      _wt(i / "materials" / "orig.svg", src_svg)
      espec = _wj(w / "edit_spec.json", {"in_svg": "materials/orig.svg", "out_svg": "edited.svg", "edit_diff": "edit_diff.json", "emit_script": "edit_figure.py", "preserve_ids": ["keep"], "allowed_edit_ids": ["r_e", "t_e", "ttl"], "ops": [{"op": "update_bar", "target": "r_e", "new_value": 45.0, "baseline": 120.0, "px_per_unit": 2.0, "label_target": "t_e", "label_text": "45"}, {"op": "set_text", "target": "ttl", "new_text": "New"}]})
      er = json.loads(_py([SCRIPTS_DIR / "svg_edit_guard.py", "apply-edit", "--spec", espec, "--input-dir", i, "--work-dir", w, "--output-dir", o], check=True).stdout)
      t(er["preserved_ok"] and (o / "edited.svg").is_file() and (o / "edit_diff.json").is_file() and (w / "edit_figure.py").is_file(), er)
      # update-cell + check-revision
      i2, w2, o2 = d / "i2", d / "w2", d / "o2"; (i2 / "materials").mkdir(parents=True); w2.mkdir(); o2.mkdir()
      csv_p = _wt(i2 / "materials" / "d.csv", "group,mean\nCtrl,10.0\nDrug,20.0\n")
      sp2 = _wj(w2 / "spec.json", {"style": "nature_single", "cjk": False, "outputs": {"svg": "f.svg", "mapping": "element_mapping.json", "script": "bf.py"}, "panels": [{"type": "bar", "title": "T", "xlabel": "G", "ylabel": "M", "data": {"source": "materials/d.csv", "x": "group", "y": "mean"}}]})
      _py([SCRIPTS_DIR / "chart_builder.py", "build", "--spec", sp2, "--input-dir", i2, "--work-dir", w2, "--output-dir", o2], check=True, timeout=60)
      bm, bs = w2 / "bm.json", w2 / "bs.svg"; bm.write_bytes((o2 / "element_mapping.json").read_bytes()); bs.write_bytes((o2 / "f.svg").read_bytes())
      # Spoofed update must exit 2
      bad = _py([SCRIPTS_DIR / "chart_builder.py", "update-cell", "--spec", sp2, "--mapping", o2 / "element_mapping.json", "--input-dir", i2, "--source-file", "materials/d.csv", "--source-row", "3", "--source-col", "mean", "--raw", "99.0", "--value", "99.0"])
      self.assertEqual(bad.returncode, 2)
      # Valid raw CSV edit + rebuild + check-revision
      _wt(csv_p, "group,mean\nCtrl,10.0\nDrug,28.0\n")
      _py([SCRIPTS_DIR / "chart_builder.py", "update-cell", "--spec", sp2, "--mapping", o2 / "element_mapping.json", "--input-dir", i2, "--source-file", "materials/d.csv", "--source-row", "3", "--source-col", "mean", "--raw", "28.0", "--value", "28.0", "--out-record", o2 / "update_record.json", "--rebuild", "--work-dir", w2, "--output-dir", o2], check=True, timeout=60)
      t((o2 / "update_record.json").is_file())
      cr = _py([SCRIPTS_DIR / "provenance_reconciler.py", "check-revision", "--before-mapping", bm, "--after-mapping", o2 / "element_mapping.json", "--allow-cell", "materials/d.csv:row=3:col=mean", "--out", o2 / "revision_check.json"], check=True)
      t(json.loads(cr.stdout)["passed"] and (o2 / "revision_check.json").is_file())


if __name__ == "__main__":
  unittest.main()
