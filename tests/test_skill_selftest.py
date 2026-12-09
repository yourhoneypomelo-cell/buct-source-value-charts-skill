"""Standalone self-tests for the source-value-charts v4.0.0 Skill package.

Runs hermetically inside the Skill directory using only stdlib + standard
scientific Python libraries (matplotlib, numpy, PIL, lxml, openpyxl, python-pptx).
"""
from __future__ import annotations

import ast, hashlib, json, os, re, shutil, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

EXPECTED_FILES = {
    "SKILL.md", "GITHUB_URL.txt", "LICENSE.txt", "scripts/ingest.py", "scripts/chart_tool.py",
    "scripts/codegen.py", "scripts/svg_edit.py", "scripts/verify_qa.py",
    "references/journal_styles.json", "references/chart_patterns.md", "references/method.md",
    "examples/run_synthetic_example.py", "tests/test_skill_selftest.py",
}


class SkillSelfTests(unittest.TestCase):
    """Comprehensive unit and E2E self-tests for source-value-charts v4.2.1."""

    def test_01_manifest_and_frontmatter(self) -> None:
        repo_wrappers = {"README.md", "LICENSE", ".gitignore", "tests/test_public_smoke.py"}
        actual = {
            p.relative_to(SKILL_ROOT).as_posix()
            for p in SKILL_ROOT.rglob("*")
            if p.is_file()
            and "__pycache__" not in p.parts
            and ".git" not in p.parts
        }
        if (SKILL_ROOT / ".git").exists() or (SKILL_ROOT / "README.md").is_file():
            actual -= repo_wrappers
        self.assertEqual(actual, EXPECTED_FILES)
        skill_bytes = (SKILL_ROOT / "SKILL.md").read_bytes()
        self.assertLessEqual(len(skill_bytes), 15_000)
        self.assertFalse(skill_bytes.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r\n", skill_bytes)
        txt = skill_bytes.decode("utf-8")
        self.assertTrue(txt.startswith("---\nname: source-value-charts\ndescription:"))
        total_bytes = sum((SKILL_ROOT / rel).stat().st_size for rel in actual)
        self.assertLessEqual(total_bytes, 760_000)
        self.assertLessEqual((SCRIPTS_DIR / "chart_tool.py").stat().st_size, 200_000)
        for rel in actual:
            raw = (SKILL_ROOT / rel).read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"BOM in {rel}")
            self.assertNotIn(b"\r\n", raw, f"CRLF in {rel}")
            raw.decode("utf-8")

    def test_02_pep8_readability_and_zero_bytecode(self) -> None:
        import io
        import tokenize

        profanity = {
            "shit", "fuck", "fucking", "damn", "crap",
            "bitch", "dick", "cock", "piss", "wtf", "slut",
        }
        pycaches = list(SKILL_ROOT.rglob("__pycache__")) + list(SKILL_ROOT.rglob("*.pyc"))
        self.assertEqual(pycaches, [])
        tot_ids = tot_le2 = tot_le3 = tot_chars = tot_funcs = tot_docs = 0
        for script in sorted(SCRIPTS_DIR.glob("*.py")):
            src = script.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(script))
            self.assertTrue(ast.get_docstring(tree), f"Missing docstring in {script.name}")
            self.assertNotIn("cairosvg", src.lower(), f"Forbidden cairosvg in {script.name}")
            for lineno, line in enumerate(src.splitlines(), 1):
                self.assertNotIn("\t", line, f"Tab at {script.name}:{lineno}")
            semi_counts: dict[int, int] = {}
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type == tokenize.OP and tok.string == ";":
                    semi_counts[tok.start[0]] = semi_counts.get(tok.start[0], 0) + 1
            self.assertEqual(sorted(ln for ln, cnt in semi_counts.items() if cnt >= 2), [], f"Dense semicolons in {script.name}")
            names, funcs, docs = [], 0, 0
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
                    self.fail(f"E731 lambda assignment in {script.name}:{node.lineno}")
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    funcs += 1; docs += int(bool(ast.get_docstring(node)))
                    self.assertNotIn(node.name.lower(), profanity, f"{script.name}:{node.lineno}")
                    names.extend(arg.arg for arg in (node.args.posonlyargs + node.args.args + node.args.kwonlyargs) if arg.arg not in ("self", "cls"))
                    if node.args.vararg: names.append(node.args.vararg.arg)
                    if node.args.kwarg: names.append(node.args.kwarg.arg)
                elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    names.append(node.id)
            cleaned = [ident for ident in names if ident != "_"]
            for ident in cleaned:
                self.assertNotIn(ident.lower(), profanity, f"Bad id {ident!r} in {script.name}")
            denom = max(len(cleaned), 1)
            le2_c, le3_c, char_s = sum(len(i) <= 2 for i in cleaned), sum(len(i) <= 3 for i in cleaned), sum(len(i) for i in cleaned)
            self.assertLessEqual(100.0 * le2_c / denom, 12.0, f"{script.name} le2 code-golf")
            self.assertLessEqual(100.0 * le3_c / denom, 25.0, f"{script.name} le3 code-golf")
            self.assertGreaterEqual(char_s / denom, 4.85, f"{script.name} avg_len too short")
            if funcs >= 5:
                self.assertGreaterEqual(docs / funcs, 0.15, f"{script.name} doc_ratio too low")
            tot_ids += len(cleaned); tot_le2 += le2_c; tot_le3 += le3_c; tot_chars += char_s; tot_funcs += funcs; tot_docs += docs
        self.assertGreater(tot_funcs, 10)
        self.assertLessEqual(100.0 * tot_le2 / max(tot_ids, 1), 10.0, "pooled le2 > 10%")
        self.assertLessEqual(100.0 * tot_le3 / max(tot_ids, 1), 22.0, "pooled le3 > 22%")
        self.assertGreaterEqual(tot_chars / max(tot_ids, 1), 5.15, "pooled avg_len < 5.15")
        self.assertGreaterEqual(tot_docs / max(tot_funcs, 1), 0.25, "pooled doc_ratio < 0.25")

    def test_03_presets_and_color_assignment(self) -> None:
        import chart_tool as ct
        style = ct._resolve_style({"preset": "nature"}, None, False, 1, 2)
        self.assertEqual(style["preset"], "nature_double")
        used: set[str] = set()
        c_neg = ct._assign_color("Vehicle", 0, None, style, used)
        c_pos = ct._assign_color("Positive Control", 1, None, style, used)
        c_drug = ct._assign_color("Drug A", 2, None, style, used)
        self.assertEqual(c_neg.upper(), "#64748B")
        self.assertTrue(c_pos.upper() != "#64748B" and c_pos != c_drug)
        self.assertEqual((ct.wcag_text_color("#111827"), ct.wcag_text_color("#F8FAFC"), ct.fmt_minus("-1.25")), ("#FFFFFF", "#111827", "\u22121.25"))
        self.assertIn("0.0002", ct.fmt_pvalue(0.0002))
        self.assertIn("10\u207b\u2075", ct.fmt_pvalue(0.00005))

    def test_04_linux_cff_ttc_addfont_before_ttflist_mock(self) -> None:
        import matplotlib.font_manager as fm
        import chart_tool as ct

        with tempfile.TemporaryDirectory(prefix="svc_cff_") as td:
            wk = Path(td)
            mpl_dir = wk / ".mpl_fonts"
            mpl_dir.mkdir()
            fake_otf = mpl_dir / "NotoSansCJK_face0.otf"
            fake_otf.write_bytes(b"OTTO-MOCK")
            call_order: list[str] = []
            added_entries: list[mock.MagicMock] = []

            def fake_addfont(path_str: str) -> None:
                call_order.append("addfont")
                ent = mock.MagicMock(); ent.name = "Noto Sans CJK SC"; ent.fname = path_str
                added_entries.append(ent)

            class _TrackedFM:
                addfont = staticmethod(fake_addfont)
                @property
                def ttflist(self) -> list[mock.MagicMock]:
                    call_order.append("ttflist"); return list(added_entries)

            style = {"cjk": True, "latin_fonts": ["Arial", "DejaVu Sans"], "cjk_fonts": ["Noto Sans CJK SC", "Microsoft YaHei"], "extra_fonts": [str(fake_otf)]}
            with mock.patch.object(fm, "fontManager", _TrackedFM()):
                ct._register_cjk_fonts(wk, style)
            self.assertIn("addfont", call_order); self.assertIn("ttflist", call_order)
            self.assertLess(call_order.index("addfont"), call_order.index("ttflist"))
            self.assertEqual(style["cjk_fonts"], ["Noto Sans CJK SC"])

    def test_05_ingest_utf16_eu_csv_and_compact_stdout(self) -> None:
        with tempfile.TemporaryDirectory(prefix="svc_ing_") as td:
            base = Path(td)
            inp, wk, out = base / "in", base / "wk", base / "out"
            (inp / "materials").mkdir(parents=True); wk.mkdir(); out.mkdir()
            (inp / "case.json").write_text(json.dumps({"case_id": "t_eu", "required_files": ["result.json", "fig.svg"]}), encoding="utf-8")
            (inp / "materials" / "eu.csv").write_bytes("group;mean;sd\nControl;1,00;0,12\nDrug;0,00;0,00\nBlank;NA;NR\n".encode("utf-16"))
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "ingest.py"), "--input-dir", str(inp), "--work-dir", str(wk), "--output-dir", str(out), "--init-skeleton"],
                capture_output=True, text=True, check=True,
            )
            self.assertLessEqual(len(proc.stdout.encode("utf-8")), 8_000)
            self.assertTrue((wk / "env_profile.json").is_file() and (wk / "source_ledger.json").is_file() and (out / "result.json").is_file())
            ledger = json.loads((wk / "source_ledger.json").read_text(encoding="utf-8"))
            self.assertEqual(ledger["file_count"], 1)
            tbl = ledger["sources"][0]["table"]
            self.assertEqual((tbl["encoding"], tbl["delimiter"], tbl["eu_decimal_columns"]), ("utf-16", ";", ["mean", "sd"]))
            self.assertGreaterEqual(len(tbl["na_cells"]), 2)

    def test_06_svg_xml_cleanliness_rich_stars_and_dual_seed_determinism(self) -> None:
        from lxml import etree
        import chart_tool as ct

        spec = {
            "case_id": "det_check", "preset": "nature_single",
            "title": "Assay (*n* = 4)\nSecond Line Check",
            "subtitle": "*Homo sapiens* (*p* < 0.05, **p < 0.01, ***p < 0.001)",
            "outputs": {"svg": "fig.svg", "pdf": "fig.pdf", "png": "fig.png", "script": "build_det.py", "mapping": "map.json"},
            "panels": [{"label": "A", "type": "bar", "title": "Fold Change", "categories": ["*TP53*", "*BAX*"],
                        "show_values": True, "series": [{"name": "Dox", "values": [1.0, 0.0], "err": [0.1, None]}]}],
        }
        with tempfile.TemporaryDirectory(prefix="svc_det_") as td:
            base = Path(td)
            sp = base / "spec.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            digests, svg_sample = [], b""
            for seed in ("1", "99991"):
                sub = base / f"run_{seed}"
                inp, wk, out = sub / "in", sub / "wk", sub / "out"
                inp.mkdir(parents=True); wk.mkdir(); out.mkdir()
                subprocess.run(
                    [sys.executable, "-B", str(SCRIPTS_DIR / "chart_tool.py"), "run", "--spec", str(sp),
                     "--input-dir", str(inp), "--work-dir", str(wk), "--output-dir", str(out)],
                    env={**os.environ, "PYTHONHASHSEED": seed}, check=True, capture_output=True, text=True,
                )
                svg_sample = (out / "fig.svg").read_bytes()
                digests.append(hashlib.sha256(svg_sample).hexdigest())
            self.assertEqual(digests[0], digests[1])
            self.assertTrue(svg_sample.endswith(b"\n") and b"\r\n" not in svg_sample)
            txt = svg_sample.decode("utf-8")
            for bad in ("ns2:", "rotate(-0 ", "fill: #1f77b4"):
                self.assertNotIn(bad, txt)
            for req in ('data-value="0.0"', 'data-layer="panel"', 'space="preserve"', "**p &lt; 0.01, ***p &lt; 0.001", "font-style: italic"):
                self.assertIn(req, txt)
            root = etree.fromstring(svg_sample)
            self.assertEqual([el for el in root.iter() if isinstance(el.tag, str) and el.tag.endswith("}path") and not (el.get("d") or "").strip()], [])
            self.assertTrue(ct.RICH_RE.search("*Homo sapiens*"))
            self.assertIsNone(ct.RICH_RE.search("**p < 0.01, ***p < 0.001"))

    def test_07_deterministic_pptx_and_word_wrap(self) -> None:
        from PIL import Image
        import chart_tool as ct

        with tempfile.TemporaryDirectory(prefix="svc_pptx_") as td:
            base = Path(td)
            png_p = base / "fig.png"
            Image.new("RGB", (600, 320), (240, 244, 248)).save(png_p)
            p1, p2 = base / "a.pptx", base / "b.pptx"
            for dst in (p1, p2):
                ct.build_pptx_preview(png_p, dst, title="Headline", subtitle="Sub", kpis=["n = 6", "p = 0.001"], caption="Source: synthetic.csv")
            self.assertEqual(hashlib.sha256(p1.read_bytes()).hexdigest(), hashlib.sha256(p2.read_bytes()).hexdigest())
            with zipfile.ZipFile(p1, "r") as zf:
                for info in zf.infolist():
                    self.assertEqual(info.date_time, (2000, 1, 1, 0, 0, 0))
                self.assertIn('wrap="square"', zf.read("ppt/slides/slide1.xml").decode("utf-8"))

    def test_08_svg_edit_apply_and_ctm_preservation(self) -> None:
        import svg_edit as se

        orig_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n<?custom-pi keep="yes"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 120">\n'
            '  <g id="frozen" transform="translate(10, 5)"><!-- preserve comment --><rect x="5" y="10" width="20" height="40"/></g>\n'
            '  <g id="edit_grp"><rect id="bar1" x="60" y="60" width="20" height="40"/><text id="lbl1" x="70" y="55">40</text>'
            '<polyline id="line1" points="10,90 50,70 90,50"/><circle id="pt1" cx="50" cy="70" r="3"/></g>\n</svg>\n'
        )
        with tempfile.TemporaryDirectory(prefix="svc_se_") as td:
            base = Path(td)
            inp, wk, out = base / "in", base / "wk", base / "out"
            inp.mkdir(); wk.mkdir(); out.mkdir()
            (inp / "orig.svg").write_text(orig_xml, encoding="utf-8")
            spec = {
                "source_svg": "orig.svg", "out_svg": "edited.svg",
                "preserve_ids": ["frozen"], "allowed_edit_ids": ["bar1", "lbl1", "line1", "pt1"],
                "ops": [
                    {"op": "update_bar", "target": "bar1", "new_value": 60.0, "baseline": 100.0, "px_per_unit": 1.0, "label_target": "lbl1", "label_text": "60"},
                    {"op": "update_polyline_vertex", "target": "line1", "index": 1, "x": 50, "y": 42.5},
                    {"op": "update_point", "target": "pt1", "x": 50, "y": 42.5, "r": 3.5},
                ],
            }
            res = se.apply_edit_spec(spec, input_dir=inp, work_dir=wk, output_dir=out)
            self.assertTrue(res["preserved_ok"])
            edited_txt = (out / "edited.svg").read_text(encoding="utf-8")
            for req in ("preserve comment", "custom-pi", ">60<", "50,42.5", 'cy="42.5"', 'r="3.5"'):
                self.assertIn(req, edited_txt)
            tampered = out / "tampered.svg"
            tampered.write_text(edited_txt.replace("translate(10, 5)", "translate(11, 5)"), encoding="utf-8")
            self.assertFalse(se.verify_preservation(inp / "orig.svg", tampered, preserve_ids=["frozen"])["preserved_ok"])
            script_lines = (wk / "edit_figure.py").read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(max((len(ln) for ln in script_lines), default=0), 100)

    def test_09_e2e_verify_qa_and_synthetic_demo(self) -> None:
        import verify_qa as vqa

        with tempfile.TemporaryDirectory(prefix="svc_e2e_") as td:
            out = Path(td) / "demo"
            proc = subprocess.run(
                [
                    sys.executable, "-B",
                    str(SKILL_ROOT / "examples" / "run_synthetic_example.py"),
                    "--out-dir", str(out), "--skip-browser",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            res = json.loads((out / "output" / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res.get("case_status"), "complete")
            src = (out / "output" / "build_synthetic.py").read_text(encoding="utf-8")
            self.assertTrue(vqa.is_standalone_script(src))
            rev = vqa.reverse_lookup(out / "output" / "element_mapping.json", "panel_a_bar_s0_c0")
            self.assertTrue(rev["matches"])

    def test_10_update_cell_and_check_revision_guard(self) -> None:
        import verify_qa as vqa

        with tempfile.TemporaryDirectory(prefix="svc_rev_") as td:
            base = Path(td)
            inp, wk, out = base / "in", base / "wk", base / "out"
            inp.mkdir(); wk.mkdir(); out.mkdir()
            (inp / "data.csv").write_text("group,val\nCtrl,1.0\nDrug,2.0\n", encoding="utf-8")
            rec_p = out / "update_record.json"
            subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "chart_tool.py"), "update-cell",
                 "--source", "data.csv", "--row", "3", "--col", "val", "--value", "3.5",
                 "--input-dir", str(inp), "--work-dir", str(wk), "--output-dir", str(out), "--out-record", str(rec_p)],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(json.loads(rec_p.read_text(encoding="utf-8"))["new_value"], "3.5")
            svg_a, svg_b = base / "a.svg", base / "b.svg"
            hdr = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><g id="p0"><rect id="b1" x="10" y="50" width="10" height="50"/></g>'
            svg_a.write_text(hdr + '<g id="p1"><rect id="b2" x="40" y="60" width="10" height="40"/></g></svg>', encoding="utf-8")
            svg_b.write_text(hdr + '<g id="p1"><rect id="b2" x="40" y="30" width="10" height="70"/></g></svg>', encoding="utf-8")
            map_a = {"marks": [{"svg_id": "b1", "value": 1.0, "source_row": 2, "source_col": "val"}, {"svg_id": "b2", "value": 2.0, "source_row": 3, "source_col": "val"}]}
            map_b = {"marks": [{"svg_id": "b1", "value": 1.0, "source_row": 2, "source_col": "val"}, {"svg_id": "b2", "value": 3.5, "source_row": 3, "source_col": "val"}]}
            chk_ok = vqa.check_revision_locality(
                before_svg=svg_a, after_svg=svg_b, before_mapping=map_a, after_mapping=map_b,
                change_record={"row": 3, "col": "val", "new_value": 3.5, "source_file": "", "sheet": ""}, preserve_ids=["p0"],
            )
            self.assertTrue(chk_ok["passed"], chk_ok)
            map_bad = {"marks": [{"svg_id": "b1", "value": 9.9, "source_row": 2, "source_col": "val"}, {"svg_id": "b2", "value": 3.5, "source_row": 3, "source_col": "val"}]}
            chk_bad = vqa.check_revision_locality(
                before_svg=svg_a, after_svg=svg_b, before_mapping=map_a, after_mapping=map_bad,
                change_record={"row": 3, "col": "val", "new_value": 3.5}, preserve_ids=["p0"],
            )
            self.assertFalse(chk_bad["passed"])

    def test_11_v40_zero_chromium_fast_gate5_and_ood_features(self) -> None:
        import chart_tool as ct
        import ingest as ing

        with tempfile.TemporaryDirectory(prefix="svc_v40_") as td:
            base = Path(td)
            inp, wk, out = base / "in", base / "wk", base / "out"
            (inp / "materials").mkdir(parents=True)
            wk.mkdir(); out.mkdir()
            mat = {"study": "OOD Smoke", "measurements": [
                {"pathway": "Oxidative phosphorylation and mitochondrial electron transport", "group": "Vehicle control baseline medium", "val": 1.2, "lo": 0.9, "hi": 1.5},
                {"pathway": "Oxidative phosphorylation and mitochondrial electron transport", "group": "Compound X 10 uM inhibitor treatment", "val": 4.8, "lo": 4.2, "hi": None},
                {"pathway": "DNA double-strand break homologous recombination repair", "group": "Vehicle control baseline medium", "val": 1.0, "lo": 0.8, "hi": 1.2},
                {"pathway": "DNA double-strand break homologous recombination repair", "group": "Compound X 10 uM inhibitor treatment", "val": 3.4, "lo": 2.9, "hi": 3.9},
            ]}
            (inp / "materials" / "material.json").write_text(json.dumps(mat), encoding="utf-8")
            (inp / "materials" / "nested.csv").write_text("grp,sample_id,score\nCtrl,S1,10\nCtrl,S1,10\nCtrl,S1,10\nCtrl,S2,20\nCtrl,S2,20\n", encoding="utf-8")
            (inp / "materials" / "heat.csv").write_text("st,per,fc\nS1,P1,0.0\nS1,P2,3.6\nS2,P1,-1.2\nS2,P2,NA\nS3,P1,NA\nS3,P2,NA\n", encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({
                "case_id": "v40_ood_unit",
                "output_contract": {
                    "required_files": ["result.json", "fig.svg", "fig.pdf", "fig.png", "element_mapping.json", "build_fig.py"],
                    "required_result_keys": ["case_id", "status", "deliverables", "verification"],
                },
            }), encoding="utf-8")
            self.assertFalse(ing.probe_environment(inp, wk, out).get("chromium_probed"))
            led = ing.extract_all(inp, wk)
            m_src = next(s for s in led["sources"] if s["relative_path"].endswith("material.json"))
            self.assertEqual(m_src.get("table", {}).get("row_count", 0), 4)
            spec = {
                "case_id": "v40_ood_unit", "preset": "nature_double", "width_mm": 180.0, "height_mm": 100.0,
                "grid": [1, 3], "title": "*Homo sapiens* OOD Check",
                "outputs": {"svg": "fig.svg", "pdf": "fig.pdf", "png": "fig.png", "script": "build_fig.py", "mapping": "element_mapping.json"},
                "panels": [
                    {"label": "A", "type": "hbar", "title": "Pathways", "data": {"source_file": "materials/material.json", "x": "pathway", "y": "val", "group": "group", "ci_low_col": "lo", "ci_high_col": "hi"}},
                    {"label": "B", "type": "bar", "title": "Nested", "data": {"source_file": "materials/nested.csv", "x": "grp", "y": "score", "sample_col": "sample_id", "agg": "mean", "error": "sd"}},
                    {"label": "C", "type": "heatmap", "title": "Diverging", "vmin": -1.2, "vmax": 3.6, "center": 0.0, "cmap": "RdBu_r", "data": {"source_file": "materials/heat.csv", "x": "per", "series": "st", "y": "fc"}},
                ],
            }
            spec_p = wk / "chart_spec.json"
            spec_p.write_text(json.dumps(spec), encoding="utf-8")
            res = ct.run_build(spec_p, inp, wk, out, verify=True, require_text=["Homo sapiens"], forbid_text=["Mus musculus"], require_italic=["Homo sapiens"])
            self.assertEqual(res.get("verify_rc"), 0, res)
            script_txt = (out / "build_fig.py").read_text(encoding="utf-8")
            self.assertNotIn("sync_playwright", script_txt)
            script_lines = script_txt.splitlines()
            self.assertLessEqual(len(script_lines), 230)
            self.assertLessEqual(max((len(line) for line in script_lines), default=0), 100)
            self.assertEqual(json.loads((out / "export_checks.json").read_text(encoding="utf-8"))["browser_geometry"]["backend"], "pure_python_fonttools")
            nested_m = [m for m in json.loads((out / "element_mapping.json").read_text(encoding="utf-8"))["marks"] if m.get("panel") == "panel_b"]
            self.assertEqual(len(nested_m), 1)
            self.assertAlmostEqual(float(nested_m[0]["value"]), 15.0, places=2)
            self.assertIn("sample_rows", nested_m[0])

    def test_12_dynamic_input_dir_mutation_parity_and_clean_lines(self) -> None:
        import verify_qa as vqa

        with tempfile.TemporaryDirectory(prefix="svc_dyn_mut_") as td:
            base = Path(td)
            inp, wk, out = base / "in", base / "wk", base / "out"
            (inp / "materials").mkdir(parents=True)
            wk.mkdir(); out.mkdir()
            (inp / "materials" / "assay.csv").write_text(
                "group,dose,viability,sd\nCtrl,0,100.0,3.2\nDrug,10,58.4,4.1\nDrug,100,24.6,2.8\n",
                encoding="utf-8",
            )
            endpoint = {"records": [
                {"pathway": "Glycolysis", "group": "Ctrl", "score": 1.4, "sd": 0.2},
                {"pathway": "Glycolysis", "group": "Drug", "score": 4.2, "sd": 0.4},
                {"pathway": "Apoptosis", "group": "Ctrl", "score": 1.1, "sd": 0.15},
                {"pathway": "Apoptosis", "group": "Drug", "score": 3.6, "sd": 0.35},
            ]}
            (inp / "materials" / "endpoint.json").write_text(json.dumps(endpoint), encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({
                "case_id": "v42_dyn_selftest",
                "output_contract": {
                    "required_files": ["result.json", "fig_dyn.svg", "fig_dyn.pdf", "fig_dyn.png", "element_mapping.json", "build_fig_dyn.py"],
                    "required_result_keys": ["case_id", "status", "deliverables", "verification"],
                },
            }), encoding="utf-8")
            spec = {
                "case_id": "v42_dyn_selftest", "preset": "nature_double", "width_mm": 180.0, "height_mm": 95.0,
                "grid": [1, 2], "title": "Dynamic Input Parity Check",
                "outputs": {"svg": "fig_dyn.svg", "pdf": "fig_dyn.pdf", "png": "fig_dyn.png", "script": "build_fig_dyn.py", "mapping": "element_mapping.json"},
                "panels": [
                    {"id": "panel_a", "label": "A", "type": "bar", "title": "Dose Response", "ylabel": "Viability (%)", "show_values": True,
                     "data": {"source_file": "materials/assay.csv", "x": "dose", "y": "viability", "err_col": "sd", "group": "group"}},
                    {"id": "panel_b", "label": "B", "type": "hbar", "title": "Pathway Score", "xlabel": "Score", "show_values": True,
                     "data": {"source_file": "materials/endpoint.json", "x": "pathway", "y": "score", "err_col": "sd", "group": "group"}},
                ],
            }
            spec_p = wk / "chart_spec.json"
            spec_p.write_text(json.dumps(spec), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "chart_tool.py"), "run", "--spec", str(spec_p),
                 "--input-dir", str(inp), "--work-dir", str(wk), "--output-dir", str(out), "--verify"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            script_p = out / "build_fig_dyn.py"
            script_txt = script_p.read_text(encoding="utf-8")
            self.assertTrue(vqa.is_standalone_script(script_txt))
            max_line_len = max((len(line) for line in script_txt.splitlines()), default=0)
            self.assertLessEqual(max_line_len, 100, f"max_line_len={max_line_len} > 100")

            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            env.update(PYTHONDONTWRITEBYTECODE="1", MPLBACKEND="Agg", SOURCE_DATE_EPOCH="946684800")
            orig_svg = (out / "fig_dyn.svg").read_bytes()

            unmut_wk, unmut_out = base / "u_wk", base / "u_out"
            unmut_wk.mkdir(); unmut_out.mkdir()
            p_unmut = subprocess.run(
                [sys.executable, "-B", str(script_p), "--input-dir", str(inp), "--work-dir", str(unmut_wk), "--output-dir", str(unmut_out)],
                cwd=str(unmut_out), env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_unmut.returncode, 0, msg=p_unmut.stdout + p_unmut.stderr)
            self.assertEqual((unmut_out / "fig_dyn.svg").read_bytes(), orig_svg)

            mut_in = base / "mut_in"
            shutil.copytree(inp, mut_in)
            mut_csv, mut_json_val = round(58.4 * 1.35, 2), round(4.2 * 1.35, 2)
            (mut_in / "materials" / "assay.csv").write_text(
                f"group,dose,viability,sd\nCtrl,0,100.0,3.2\nDrug,10,{mut_csv},4.1\nDrug,100,24.6,2.8\n",
                encoding="utf-8",
            )
            ep_mut = json.loads((mut_in / "materials" / "endpoint.json").read_text(encoding="utf-8"))
            ep_mut["records"][1]["score"] = mut_json_val
            (mut_in / "materials" / "endpoint.json").write_text(json.dumps(ep_mut), encoding="utf-8")
            mut_wk, mut_out = base / "m_wk", base / "m_out"
            mut_wk.mkdir(); mut_out.mkdir()
            p_mut = subprocess.run(
                [sys.executable, "-B", str(script_p), "--input-dir", str(mut_in), "--work-dir", str(mut_wk), "--output-dir", str(mut_out)],
                cwd=str(mut_out), env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(p_mut.returncode, 0, msg=p_mut.stdout + p_mut.stderr)
            mut_svg = (mut_out / "fig_dyn.svg").read_bytes()
            self.assertNotEqual(mut_svg, orig_svg)
            self.assertIn("78.8", mut_svg.decode("utf-8"))
            mut_map = json.loads((mut_out / "element_mapping.json").read_text(encoding="utf-8"))
            pa = [float(m["value"]) for m in mut_map.get("marks", []) if m.get("panel") == "panel_a" and m.get("value") is not None]
            pb = [float(m["value"]) for m in mut_map.get("marks", []) if m.get("panel") == "panel_b" and m.get("value") is not None]
            self.assertTrue(any(abs(v - mut_csv) < 0.05 for v in pa) and not any(abs(v - 58.4) < 0.05 for v in pa))
            self.assertTrue(any(abs(v - mut_json_val) < 0.05 for v in pb) and not any(abs(v - 4.2) < 0.05 for v in pb))


if __name__ == "__main__":
    unittest.main()
