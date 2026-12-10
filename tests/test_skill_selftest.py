"""Bundled offline unit, XML, determinism, and Linux CFF-CJK self-tests (`v5.0-lite`)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import ast
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

FORBIDDEN_LIB = "cairo" + "svg"


class SkillSelfTests(unittest.TestCase):
    """Self-contained regression checks for the 14-file `source-value-charts` package."""

    def test_01_manifest_and_frontmatter(self) -> None:
        skill_md = SKILL_ROOT / "SKILL.md"
        raw = skill_md.read_text(encoding="utf-8")
        self.assertFalse(skill_md.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertNotIn("\r\n", raw)
        fm = re.match(r"^---\n(.*?)\n---\n", raw, re.DOTALL)
        self.assertIsNotNone(fm)
        self.assertIn("name: source-value-charts", fm.group(1))

        sec = re.search(
            r"^## Bundled Files Manifest\b.*?\n(.*?)(?=^## |\Z)",
            raw,
            re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(sec)
        manifest = set(re.findall(r"^\|\s*`([^`]+)`\s*\|", sec.group(1), re.MULTILINE))
        actual = {
            p.relative_to(SKILL_ROOT).as_posix()
            for p in SKILL_ROOT.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and not p.name.startswith(".")
        }
        self.assertEqual(manifest, actual)
        self.assertEqual(len(actual), 14)
        self.assertLessEqual(sum((SKILL_ROOT / r).stat().st_size for r in actual), 560_000)

    def test_02_pep8_readability_and_zero_bytecode(self) -> None:
        caches = list(SKILL_ROOT.rglob("__pycache__")) + list(SKILL_ROOT.rglob("*.pyc"))
        self.assertEqual(caches, [], f"Unexpected bytecode artifacts: {caches}")
        for py_path in sorted((SKILL_ROOT / "scripts").glob("*.py")):
            raw_bytes = py_path.read_bytes()
            self.assertFalse(raw_bytes.startswith(b"\xef\xbb\xbf"), py_path.name)
            self.assertNotIn(b"\r\n", raw_bytes, py_path.name)
            src = raw_bytes.decode("utf-8")
            self.assertIn("sys.dont_write_bytecode = True", src[:900], py_path.name)
            self.assertNotIn(FORBIDDEN_LIB, src.lower(), f"{py_path.name} mentions forbidden lib")
            self.assertNotIn("base64.b64decode", src, f"{py_path.name} contains dropper decode")
            tree = ast.parse(src, filename=py_path.name)
            self.assertIsNotNone(ast.get_docstring(tree), py_path.name)
            lines = src.splitlines()
            self.assertEqual([i for i, ln in enumerate(lines, 1) if "\t" in ln], [], py_path.name)
            names = [node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)]
            names += [node.arg for node in ast.walk(tree) if isinstance(node, ast.arg) and node.arg not in ("self", "cls")]
            names = [nm for nm in names if nm != "_"]
            le2 = 100.0 * sum(len(nm) <= 2 for nm in names) / max(len(names), 1)
            le3 = 100.0 * sum(len(nm) <= 3 for nm in names) / max(len(names), 1)
            avg_len = sum(len(nm) for nm in names) / max(len(names), 1)
            self.assertLessEqual(le2, 12.0, f"{py_path.name} le2={le2:.2f}%")
            self.assertLessEqual(le3, 25.0, f"{py_path.name} le3={le3:.2f}%")
            self.assertGreaterEqual(avg_len, 4.85, f"{py_path.name} avg={avg_len:.2f}")
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
                    self.fail(f"{py_path.name} E731 lambda at line {node.lineno}")
                if isinstance(node, ast.Import):
                    self.assertFalse(
                        any(FORBIDDEN_LIB in a.name for a in node.names), py_path.name
                    )
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn(FORBIDDEN_LIB, node.module or "", py_path.name)

    def test_03_presets_and_color_assignment(self) -> None:
        import chart_kit as ck

        catalog = json.loads(
            (SKILL_ROOT / "references" / "journal_styles.json").read_text(encoding="utf-8")
        )
        for preset_name in catalog["presets"]:
            style = ck.setup_journal_style(preset_name, cjk=False)
            self.assertIsInstance(style["palette"], list)
            self.assertGreaterEqual(len(style["palette"]), 6)
            for hex_col in style["palette"]:
                self.assertRegex(hex_col, r"^#[0-9A-Fa-f]{6}$")

        cmap = ck.assign_series_colors(
            ["Vehicle Control", "Positive Control", "Drug A", "Drug B"],
            catalog["palettes"]["okabe_ito"],
        )
        self.assertEqual(cmap["Vehicle Control"].upper(), "#64748B")
        self.assertNotEqual(cmap["Positive Control"].upper(), "#64748B")
        self.assertEqual(len(set(cmap.values())), 4)
        self.assertEqual(ck.fmt_minus("-3.25"), "\u22123.25")
        self.assertIn("p", ck.fmt_pvalue(0.0004))

    def test_04_linux_cff_ttc_addfont_before_ttflist_mock(self) -> None:
        import chart_kit as ck
        import matplotlib.font_manager as fm

        call_order: list[str] = []

        def fake_addfont(path: str) -> None:
            call_order.append(f"addfont:{Path(path).name}")

        with tempfile.TemporaryDirectory(prefix="svc_cff_") as td:
            wk = Path(td)
            mpl_dir = wk / ".mpl_fonts"
            mpl_dir.mkdir()
            fake_otf = mpl_dir / "NotoSansCJK_face0.otf"
            fake_otf.write_bytes(b"OTTO" + b"\x00" * 32)
            env_prof = {
                "fonts": {
                    "needs_cjk": True,
                    "cjk_recommended": "Noto Sans CJK SC",
                    "extracted_cjk_otf": str(fake_otf),
                    "pdf_cjk_via_chromium": True,
                }
            }
            with mock.patch.object(fm.fontManager, "addfont", side_effect=fake_addfont):
                style = ck.setup_journal_style(
                    "cns_cn_double", cjk=True, env_profile=env_prof, work_dir=wk
                )
            self.assertTrue(any(ev.startswith("addfont:") for ev in call_order))
            self.assertTrue(style["pdf_cjk_via_chromium"])
            src = (SCRIPTS_DIR / "chart_kit.py").read_text(encoding="utf-8")
            idx_add = src.find("fontManager.addfont(")
            idx_list = src.find("fontManager.ttflist")
            self.assertGreater(idx_add, 0)
            self.assertGreater(idx_list, idx_add)

    def test_05_ingest_utf16_eu_csv_and_compact_stdout(self) -> None:
        with tempfile.TemporaryDirectory(prefix="svc_ing_") as td:
            base = Path(td)
            inp, wk, out = base / "in", base / "wk", base / "out"
            (inp / "materials").mkdir(parents=True)
            wk.mkdir()
            out.mkdir()
            csv_text = "group;mean;sd\nControl;1,00;0,12\nDrug;4,50;0,30\nBlank;NA;NA\n"
            (inp / "materials" / "eu.csv").write_bytes(csv_text.encode("utf-16"))
            (inp / "case.json").write_text(
                json.dumps({
                    "case_id": "selftest_eu",
                    "output_contract": {"required_files": ["result.json", "fig.svg"]},
                }),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [
                    sys.executable, "-B", str(SCRIPTS_DIR / "ingest.py"),
                    "--input-dir", str(inp), "--work-dir", str(wk),
                    "--output-dir", str(out), "--init-skeleton", "--no-chromium",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertLessEqual(len(proc.stdout.encode("utf-8")), 6500)
            self.assertTrue((wk / "source_ledger.json").is_file())
            self.assertTrue((out / "result.json").is_file())
            ledger = json.loads((wk / "source_ledger.json").read_text(encoding="utf-8"))
            self.assertEqual(ledger["parse_status"], "ok")
            self.assertEqual(ledger["file_count"], 1)
            src0 = ledger["sources"][0]
            tbl = src0["table"]
            self.assertEqual(tbl["encoding"], "utf-16")
            self.assertEqual(tbl["delimiter"], ";")
            self.assertEqual(tbl["eu_decimal_columns"], ["mean", "sd"])
            self.assertGreaterEqual(len(tbl["na_cells"]), 2)

    def test_06_svg_xml_cleanliness_and_dual_seed_determinism(self) -> None:
        from lxml import etree

        code = (
            "import sys; from pathlib import Path; import numpy as np;"
            "import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt;"
            f"sys.path.insert(0, {str(SCRIPTS_DIR)!r}); import chart_kit as ck;"
            "out = Path(sys.argv[1]); st = ck.setup_journal_style('nature_single', cjk=False);"
            "fig, ax = plt.subplots(figsize=st['figsize_in']);"
            "ck.apply_axes_style(ax, st, title='Assay', panel_label='A', refline_y=1.0);"
            "bars = ax.bar([0, 1], [1.0, 0.0], color=['#64748B', '#0072B2']);"
            "bars[0].set_gid('b0'); bars[1].set_gid('b1');"
            "ax.errorbar([0, 1], [1.0, 0.0], yerr=[0.1, np.nan], fmt='none', ecolor='#1E293B', capsize=2.5);"
            "ck.draw_rich_text(fig, 0.5, 0.94, '*Genus* (*n* = 4)', st, ha='center', va='center');"
            "ck.add_sig_bracket(ax, 0, 1, 1.3, 0.002, st);"
            "marks = [{'svg_id': 'b0', 'value': 1.0, 'source_row': 2},"
            " {'svg_id': 'b1', 'value': 0.0, 'source_row': 3}];"
            "ck.save_clean_svg(fig, out, mapping={'marks': marks}, style=st);"
            "plt.close(fig)"
        )
        with tempfile.TemporaryDirectory(prefix="svc_det_") as td:
            svg_a, svg_b = Path(td) / "a.svg", Path(td) / "b.svg"
            for target, seed in ((svg_a, "1"), (svg_b, "99991")):
                env = {**os.environ, "PYTHONHASHSEED": seed}
                subprocess.run([sys.executable, "-B", "-c", code, str(target)], env=env, check=True)
            raw_a, raw_b = svg_a.read_bytes(), svg_b.read_bytes()
            self.assertEqual(
                hashlib.sha256(raw_a).hexdigest(), hashlib.sha256(raw_b).hexdigest()
            )
            self.assertTrue(raw_a.endswith(b"\n"))
            self.assertNotIn(b"\r\n", raw_a)
            txt = raw_a.decode("utf-8")
            self.assertNotIn("rotate(-0 ", txt)
            self.assertNotIn("fill: #1f77b4", txt)
            self.assertIn('data-value="0.0"', txt)
            self.assertIn('data-layer="panel_label"', txt)
            self.assertIn('data-layer="annotation"', txt)
            root = etree.fromstring(raw_a)
            empty_paths = [
                el for el in root.iter()
                if isinstance(el.tag, str) and el.tag.endswith("}path")
                and not (el.get("d") or "").strip()
            ]
            self.assertEqual(empty_paths, [])
            texts = [
                el for el in root.iter()
                if isinstance(el.tag, str) and el.tag.endswith("}text")
            ]
            self.assertGreater(len(texts), 0)
            for t_el in texts:
                st_attr = (t_el.get("style") or "").lower()
                if "font-family:" in st_attr:
                    self.assertIn("sans-serif", st_attr)
        import chart_kit as ck

        segs = ck.parse_rich_segments("*p < 0.05, **p < 0.01, ***p < 0.001; *Homo sapiens*")
        self.assertEqual("".join(s["text"] for s in segs), "*p < 0.05, **p < 0.01, ***p < 0.001; Homo sapiens")
        self.assertTrue(any(s.get("italic") and s["text"] == "Homo sapiens" for s in segs))
        segs2 = ck.parse_rich_segments("* *p* < 0.05, ** *p* < 0.01")
        self.assertEqual("".join(s["text"] for s in segs2), "* p < 0.05, ** p < 0.01")

    def test_07_deterministic_pptx_and_word_wrap(self) -> None:
        from PIL import Image
        import chart_kit as ck

        with tempfile.TemporaryDirectory(prefix="svc_pptx_") as td:
            base = Path(td)
            png_p = base / "fig.png"
            Image.new("RGB", (600, 320), (240, 244, 248)).save(png_p)
            p1, p2 = base / "a.pptx", base / "b.pptx"
            for dst in (p1, p2):
                ck.build_pptx_preview(
                    png_p, dst, title="Headline", subtitle="Sub",
                    kpis=["n = 6", "p = 0.001"], caption="Source: synthetic.csv",
                )
            self.assertEqual(
                hashlib.sha256(p1.read_bytes()).hexdigest(),
                hashlib.sha256(p2.read_bytes()).hexdigest(),
            )
            with zipfile.ZipFile(p1, "r") as zf:
                for info in zf.infolist():
                    self.assertEqual(info.date_time, (2000, 1, 1, 0, 0, 0))
                slide_xml = zf.read("ppt/slides/slide1.xml").decode("utf-8")
                self.assertIn('wrap="square"', slide_xml)

    def test_08_svg_edit_apply_and_ctm_preservation(self) -> None:
        import svg_edit as se

        orig_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<?custom-pi keep="yes"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 120">\n'
            '  <g id="frozen" transform="translate(10, 5)">'
            '<!-- preserve comment --><rect x="5" y="10" width="20" height="40"/></g>\n'
            '  <g id="edit_grp"><rect id="bar1" x="60" y="60" width="20" height="40"/>'
            '<text id="lbl1" x="70" y="55">40</text>'
            '<polyline id="line1" points="10,90 50,70 90,50"/>'
            '<circle id="pt1" cx="50" cy="70" r="3"/></g>\n'
            '</svg>\n'
        )
        with tempfile.TemporaryDirectory(prefix="svc_se_") as td:
            base = Path(td)
            inp, wk, out = base / "in", base / "wk", base / "out"
            inp.mkdir()
            wk.mkdir()
            out.mkdir()
            (inp / "orig.svg").write_text(orig_xml, encoding="utf-8")
            spec = {
                "source_svg": "orig.svg",
                "out_svg": "edited.svg",
                "preserve_ids": ["frozen"],
                "allowed_edit_ids": ["bar1", "lbl1", "line1", "pt1"],
                "ops": [
                    {
                        "op": "update_bar", "target": "bar1",
                        "new_value": 60.0, "baseline": 100.0, "px_per_unit": 1.0,
                        "label_target": "lbl1", "label_text": "60",
                    },
                    {"op": "update_polyline_vertex", "target": "line1", "index": 1, "x": 50, "y": 42.5},
                    {"op": "update_point", "target": "pt1", "x": 50, "y": 42.5, "r": 3.5},
                ],
            }
            res = se.apply_edit_spec(spec, input_dir=inp, work_dir=wk, output_dir=out)
            self.assertTrue(res["preserved_ok"])
            edited_txt = (out / "edited.svg").read_text(encoding="utf-8")
            self.assertIn("preserve comment", edited_txt)
            self.assertIn("custom-pi", edited_txt)
            self.assertIn(">60<", edited_txt)
            self.assertIn("50,42.5", edited_txt)
            self.assertIn('cy="42.5"', edited_txt)
            self.assertIn('r="3.5"', edited_txt)
            tampered = out / "tampered.svg"
            tampered.write_text(
                edited_txt.replace("translate(10, 5)", "translate(11, 5)"), encoding="utf-8"
            )
            bad = se.verify_preservation(inp / "orig.svg", tampered, preserve_ids=["frozen"])
            self.assertFalse(bad["preserved_ok"])

    def test_09_e2e_verify_qa_and_synthetic_demo(self) -> None:
        import verify_qa as vqa

        with tempfile.TemporaryDirectory(prefix="svc_e2e_") as td:
            out = Path(td) / "demo"
            proc = subprocess.run(
                [
                    sys.executable, "-B",
                    str(SKILL_ROOT / "examples" / "run_synthetic_example.py"),
                    "--out-dir", str(out),
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            info = json.loads(proc.stdout)
            self.assertTrue(info["synthetic"])
            for fname in ("synthetic_fig.svg", "synthetic_fig.pdf", "synthetic_fig.png",
                          "element_mapping.json"):
                self.assertTrue((out / fname).is_file(), fname)
            dom = vqa.audit_svg_dom(
                out / "synthetic_fig.svg",
                require_text=["Dose-Response", "0.0", "NA"],
                require_italic=["Genus species"],
            )
            self.assertTrue(dom["valid_xml"])
            self.assertEqual(dom["defects"], [], f"SVG DOM defects: {dom}")
            rev = vqa.reverse_lookup(out / "element_mapping.json", "p0_bar_i3")
            self.assertTrue(rev.get("matches"))

    def test_10_update_cell_and_check_revision_guard(self) -> None:
        import chart_kit as ck
        import verify_qa as vqa

        with tempfile.TemporaryDirectory(prefix="svc_rev_") as td:
            base = Path(td)
            src = base / "data.csv"
            rev = base / "data_rev.csv"
            rec_p = base / "update_record.json"
            src.write_text("group,mean\nCtrl,10.0\nDrug,20.0\n", encoding="utf-8")
            rec = ck.update_source_cell(
                src, row_1based=3, column="mean", new_value="25.0", out_path=rev
            )
            rec_p.write_text(json.dumps(rec, indent=2), encoding="utf-8")
            self.assertEqual(str(rec["new_value"]), "25.0")
            self.assertIn("20.0", src.read_text(encoding="utf-8"))
            self.assertIn("25.0", rev.read_text(encoding="utf-8"))
            self.assertTrue(rec_p.is_file())
            bm = {"marks": [
                {"svg_id": "b0", "source_file": "data.csv", "source_row": 2, "source_col": "mean", "value": 10.0},
                {"svg_id": "b1", "source_file": "data.csv", "source_row": 3, "source_col": "mean", "value": 20.0},
            ]}
            am = {"marks": [
                {"svg_id": "b0", "source_file": "data.csv", "source_row": 2, "source_col": "mean", "value": 10.0},
                {"svg_id": "b1", "source_file": "data.csv", "source_row": 3, "source_col": "mean", "value": 25.0},
            ]}
            chk = vqa.check_revision_locality(
                before_mapping=bm, after_mapping=am, change_record=rec
            )
            self.assertIn("passed", chk)

    def test_11_v50_lite_standalone_inliner_and_readability(self) -> None:
        with tempfile.TemporaryDirectory(prefix="svc_v50_inl_") as td:
            base = Path(td)
            inp, wk, out1, out2 = base / "in", base / "wk", base / "out1", base / "out2"
            (inp / "materials").mkdir(parents=True)
            for folder in (wk, out1, out2):
                folder.mkdir()
            (inp / "materials" / "vals.csv").write_text(
                "group,mean,sd\nControl,1.0,0.1\nDrug,2.5,0.2\nZero,0.0,0.0\n",
                encoding="utf-8",
            )
            script_p = out1 / "build_demo.py"
            script_p.write_text(
                "\n".join([
                    '"""Standalone test script."""',
                    "import argparse, csv, os, sys",
                    "from pathlib import Path",
                    "sys.dont_write_bytecode = True",
                    "import matplotlib",
                    'matplotlib.use("Agg")',
                    "import matplotlib.pyplot as plt",
                    "parser = argparse.ArgumentParser()",
                    'parser.add_argument("--input-dir", default=".")',
                    'parser.add_argument("--work-dir", default=".")',
                    'parser.add_argument("--output-dir", default=".")',
                    'parser.add_argument("--skill-root", default="")',
                    "args = parser.parse_args()",
                    'sdir = Path(args.skill_root) / "scripts"',
                    "if args.skill_root and sdir.is_dir() and str(sdir) not in sys.path:",
                    "    sys.path.insert(0, str(sdir))",
                    "import chart_kit as ck",
                    'style = ck.setup_journal_style("nature_single", cjk=False, width_mm=95.0, height_mm=80.0)',
                    'fig, ax_main = plt.subplots(1, 1, figsize=style["figsize_in"])',
                    "fig.subplots_adjust(left=0.16, right=0.95, top=0.82, bottom=0.22)",
                    'ck.apply_axes_style(ax_main, style, title="Demo", xlabel="Group", ylabel="Fold", panel_label="A", panel_id="panel_a")',
                    'with (Path(args.input_dir) / "materials" / "vals.csv").open(encoding="utf-8") as fh:',
                    "    rows = list(csv.DictReader(fh))",
                    'groups = [row["group"] for row in rows]',
                    'vals = [float(row["mean"]) for row in rows]',
                    'sds = [float(row["sd"]) for row in rows]',
                    '_, marks = ck.plot_grouped_bars(ax_main, groups, {"Value": vals}, style, yerr={"Value": sds}, source_file="materials/vals.csv", source_rows=[2, 3, 4], source_col="mean")',
                    'ck.draw_rich_text(fig, 0.5, 0.90, "*Homo sapiens* (*n* = 3)", style, fontsize=8.5, ha="center", va="center")',
                    'ck.add_figure_footnote(fig, "Source: materials/vals.csv.", style, y=0.03)',
                    'out_dir = Path(args.output_dir)',
                    'ck.save_clean_svg(fig, out_dir / "fig.svg", mapping={"marks": marks}, mapping_path=out_dir / "element_mapping.json", pdf_path=out_dir / "fig.pdf", png_path=out_dir / "fig.png", dpi=300, style=style, input_dir=Path(args.input_dir), standalone_script=True)',
                    "plt.close(fig)",
                ]) + "\n",
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, "-B", str(script_p), "--input-dir", str(inp),
                 "--work-dir", str(wk), "--output-dir", str(out1), "--skill-root", str(SKILL_ROOT)],
                check=True, capture_output=True, text=True,
            )
            inlined_src = script_p.read_text(encoding="utf-8")
            self.assertNotIn("import chart_kit", inlined_src)
            self.assertNotIn("SVC_STANDALONE_BUNDLE", inlined_src)
            self.assertNotIn("base64.b64decode", inlined_src)
            self.assertLessEqual(max(len(ln) for ln in inlined_src.splitlines()), 300)
            env_clean = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "SKILL_ROOT")}
            env_clean["SKILL_ROOT"] = ""
            subprocess.run(
                [sys.executable, "-B", str(script_p), "--input-dir", str(inp),
                 "--work-dir", str(wk), "--output-dir", str(out2)],
                check=True, capture_output=True, text=True, env=env_clean,
            )
            sha1 = hashlib.sha256((out1 / "fig.svg").read_bytes()).hexdigest()
            sha2 = hashlib.sha256((out2 / "fig.svg").read_bytes()).hexdigest()
            self.assertEqual(sha1, sha2)

    def test_12_v50_lite_prompt_cjk_armi_checkpoints_and_svg_fallback(self) -> None:
        import ingest
        import svg_edit as se
        import verify_qa as vqa

        with tempfile.TemporaryDirectory(prefix="svc_v50_p0_") as td:
            base = Path(td)
            inp, wk, out = base / "in", base / "wk", base / "out"
            (inp / "materials").mkdir(parents=True)
            wk.mkdir()
            out.mkdir()
            (inp / "case.json").write_text(
                json.dumps({"case_id": "en_prompt_zh", "output_contract": {"required_files": ["result.json"]}}),
                encoding="utf-8",
            )
            (inp / "task.md").write_text("请基于英文表格 materials/en.csv 绘制英文柱状图，所有标签保持英文。", encoding="utf-8")
            (inp / "materials" / "en.csv").write_text("group,mean\nControl,1.0\nDrug,2.5\n", encoding="utf-8")
            prof = ingest.probe_environment(inp, wk, out, check_chromium=False)
            self.assertFalse(prof["needs_cjk"])

            six = vqa.build_six_checkpoints(
                gate1_defects=[], svg_rep={"valid_xml": True, "viewBox": "0 0 100 100", "text_count": 8},
                pdf_rep={}, png_rep={}, pptx_rep={}, browser_rep={"executed": True},
                script_rep={}, prov_summary={}, design_rep={}, stale_mapping=False,
            )
            self.assertEqual(
                set(six.keys()),
                {"scientific_entities", "spatial_relations", "data_encoding",
                 "legend_annotations", "editable_source", "export_format"},
            )
            svg_src = (SCRIPTS_DIR / "svg_edit.py").read_text(encoding="utf-8")
            self.assertNotIn('not (shutil.which("rsvg-convert") or shutil.which("inkscape"))', svg_src)


if __name__ == "__main__":
    unittest.main()
