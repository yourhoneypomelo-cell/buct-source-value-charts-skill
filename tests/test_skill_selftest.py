#!/usr/bin/env python3
"""Bundled standalone synthetic regression tests for `source-value-charts` (v2.2.0).

All fixtures are generated strictly inside temporary directories and clearly
labeled as synthetic checks (never official challenge cases or outputs).
Run from any working directory:
    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s /skills/weekly-skill/tests -v
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import hashlib
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class BundledSkillSelfTests(unittest.TestCase):
    """Fast, offline, clean-room self-tests packaged inside the Skill bundle."""

    def test_01_frontmatter_manifest_and_utf8_hygiene(self) -> None:
        skill_md = SKILL_ROOT / "SKILL.md"
        self.assertTrue(skill_md.is_file())
        raw = skill_md.read_text(encoding="utf-8")
        m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", raw, re.DOTALL)
        self.assertIsNotNone(m, "Missing YAML frontmatter")
        fm = m.group(1)
        self.assertIn("name: source-value-charts", fm)
        desc_m = re.search(r"^description:\s*(.+)$", fm, re.MULTILINE)
        self.assertIsNotNone(desc_m)
        self.assertLessEqual(len(desc_m.group(1).strip()), 450)
        self.assertLessEqual(skill_md.stat().st_size, 14_500)

        sec_m = re.search(
            r"^##\s+Bundled Files Manifest\s*$(.*?)(?=^##\s+|\Z)",
            raw,
            re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(sec_m, "Missing Bundled Files Manifest section")
        manifest_paths = set(re.findall(r"^\|\s*`([^`]+)`\s*\|", sec_m.group(1), re.MULTILINE))
        self.assertGreaterEqual(len(manifest_paths), 12)
        for rel in sorted(manifest_paths):
            p = SKILL_ROOT / rel
            self.assertTrue(p.is_file(), f"Manifest entry missing on disk: {rel}")
            data = p.read_bytes()
            self.assertFalse(data.startswith(b"\xef\xbb\xbf"), f"BOM found in {rel}")
            txt = data.decode("utf-8", errors="strict")
            if p.suffix == ".py":
                self.assertIn("sys.dont_write_bytecode = True", txt[:900], f"Missing bytecode guard in {rel}")

    def test_02_all_script_clis_help_from_unrelated_cwd(self) -> None:
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        with tempfile.TemporaryDirectory(prefix="svc_selftest_cwd_") as td:
            for py_path in sorted(SCRIPTS_DIR.glob("*.py")):
                proc = subprocess.run(
                    [sys.executable, "-B", str(py_path), "--help"],
                    cwd=td,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                )
                self.assertEqual(proc.returncode, 0, f"{py_path.name} --help failed: {proc.stderr}")

    def test_03_probe_env_schema_typed_skeleton_and_inline_table(self) -> None:
        with tempfile.TemporaryDirectory(prefix="svc_selftest_probe_") as td:
            root = Path(td)
            inp, work, out = root / "input", root / "work", root / "output"
            (inp / "materials").mkdir(parents=True)
            work.mkdir()
            out.mkdir()

            (inp / "task.md").write_text(
                "# Synthetic Inline Task\nDose is 10 mM (not 10 mm width!).\n\n"
                "| Group | Mean | SD |\n| --- | --- | --- |\n| Ctrl | 10.0 | 0.8 |\n| Drug | 18.5 | 1.2 |\n",
                encoding="utf-8",
            )
            (inp / "case.json").write_text(
                json.dumps({
                    "case_id": "synthetic_inline_01",
                    "output_contract": {
                        "required_files": [
                            {"path": "result.json", "required": True},
                            {"path": "fig.svg", "required": True},
                            {"path": "optional_deck.pptx", "required": False},
                        ],
                        "result_schema": {
                            "type": "object",
                            "required": ["case_id", "status", "metrics", "count"],
                            "properties": {
                                "case_id": {"type": "string"},
                                "status": {"type": "string", "enum": ["partial", "complete"]},
                                "metrics": {"type": "object"},
                                "count": {"type": "integer"},
                            },
                        },
                    },
                }),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [
                    sys.executable, "-B", str(SCRIPTS_DIR / "probe_env.py"),
                    "--input-dir", str(inp), "--work-dir", str(work), "--output-dir", str(out),
                    "--init-skeleton", "--extract",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["parse_status"], "ok")
            self.assertIn("python_packages", summary)
            self.assertIsInstance(summary["python_packages"], list)
            req_files = summary["required_files"]
            self.assertIn("fig.svg", req_files)
            self.assertNotIn("optional_deck.pptx", req_files)
            hints = (summary.get("constraints") or {}).get("advisory_task_hints") or {}
            self.assertNotEqual(hints.get("mentioned_width_mm"), 10.0)

            skel = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(skel["status"], "partial")
            self.assertIsInstance(skel["metrics"], dict)
            self.assertIsInstance(skel["count"], int)

    def test_04_journal_styles_hierarchy_and_chart_utilities(self) -> None:
        import chart_primitives as cp

        styles = json.loads((SKILL_ROOT / "references" / "journal_styles.json").read_text(encoding="utf-8"))
        self.assertIn("semantic", styles)
        for name, preset in styles["presets"].items():
            self.assertGreater(preset["font_size_suptitle"], preset["font_size_panel_title"], name)
            self.assertGreaterEqual(preset["font_size_footnote"], 7.0, name)

        self.assertEqual(cp.fmt_minus("-1.85"), "\u22121.85")
        self.assertEqual(cp.fmt_minus("Sample-1"), "Sample-1")
        self.assertEqual(cp.wcag_text_color("#111827"), "#FFFFFF")
        self.assertEqual(cp.wcag_text_color("#F8FAFC"), "#111827")
        with tempfile.TemporaryDirectory(prefix="svc_selftest_dim_") as td:
            dim_svg = Path(td) / "dim.svg"
            dim_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="180mm" viewBox="0 0 600 300"></svg>', encoding="utf-8")
            w_mm, h_mm = cp.parse_svg_dimensions_mm(dim_svg)
            ns_svg = Path(td) / "ns.svg"
            ns_svg.write_text('<svg:svg xmlns:svg="http://www.w3.org/2000/svg"><svg:rect width="10" height="10"/></svg:svg>', encoding="utf-8")
            cleaned = cp.sanitize_svg_for_html5(ns_svg)
        self.assertAlmostEqual(w_mm, 180.0, places=2)
        self.assertAlmostEqual(h_mm, 90.0, places=2)
        self.assertIn("<svg", cleaned)
        self.assertNotIn("<svg:svg", cleaned)

    def test_05_svg_edit_guard_bars_nonbar_and_scoped_preservation(self) -> None:
        import svg_edit_guard as seg

        svg_src = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180">'
            '<style>.s-ctrl{fill:#64748B;} .s-treat{stroke:#0072B2;}</style>'
            '<g id="frozen_panel"><!-- KEEP_COMMENT -->'
            '<rect id="f_bar" class="s-ctrl" x="20" y="60" width="24" height="80"/>'
            '<text id="f_lbl" x="32" y="54">40.0</text>'
            '</g>'
            '<g id="edit_panel" transform="translate(100,0)">'
            '<path id="bar_zero" d="M 10 140 L 34 140 L 34 140 L 10 140 Z" fill="#0072B2"/>'
            '<line id="err_stem" x1="22" y1="140" x2="22" y2="140" stroke="#111"/>'
            '<text id="bar_lbl" x="22" y="134">0.0</text>'
            '<polyline id="curve_a" class="s-treat" points="60,120 90,100 120,80" fill="none"/>'
            '<circle id="pt_1" cx="90" cy="100" r="4" fill="#0072B2"/>'
            '<rect id="hm_c1" x="140" y="40" width="30" height="24" fill="#F8FAFC"/>'
            '<text id="hm_t1" x="155" y="55" fill="#111827">0.1</text>'
            '<rect id="leg_sw" x="140" y="90" width="12" height="8" fill="#0072B2"/>'
            '<text id="leg_tx" x="158" y="97">Series A</text>'
            '</g>'
            '<text id="watermark" x="10" y="170">Archive</text>'
            '</svg>'
        )
        with tempfile.TemporaryDirectory(prefix="svc_selftest_svg_") as td:
            p_orig = Path(td) / "orig.svg"
            p_edit = Path(td) / "edit.svg"
            p_orig.write_text(svg_src, encoding="utf-8")

            tree, root = seg.load_svg(p_orig)
            seg.update_bar(
                root, "bar_zero", 25.0, baseline=140.0, px_per_unit=2.0,
                new_sd=2.0, err_stem="err_stem",
                label_target="bar_lbl", label_text="25.0", label_offset=None,
            )
            seg.update_polyline_vertex(root, "curve_a", 1, 90.0, 72.0)
            seg.update_point(root, "pt_1", x=90.0, y=72.0)
            seg.update_heatmap_cell(root, "hm_c1", "#1B365D", label_id="hm_t1", label_text="2.4", auto_contrast=True)
            seg.update_legend_swatch(root, "leg_sw", fill="#D55E00", label_id="leg_tx", label_text="Series A (v2)")
            seg.save_svg(tree, p_edit)

            # Verify auto-preserved 6.0 gap above error-bar top (140 - 27*2 = 86 -> label y = 80)
            _, r2 = seg.load_svg(p_edit)
            self.assertAlmostEqual(float(seg.find_by_id(r2, "bar_lbl").get("y")), 80.0, places=2)
            self.assertEqual(seg.find_by_id(r2, "hm_t1").get("fill"), "#FFFFFF")

            allowed = ["bar_zero", "err_stem", "bar_lbl", "curve_a", "pt_1", "hm_c1", "hm_t1", "leg_sw", "leg_tx"]
            diff = seg.verify_preservation_and_diff(p_orig, p_edit, ["frozen_panel"], allowed_edit_ids=allowed)
            self.assertTrue(diff["source_preserving_verified"], diff)
            self.assertTrue(diff["scope_verified"])
            self.assertEqual(diff["out_of_scope_ids"], [])

            # Tampering out-of-scope watermark must fail scope_verified
            seg.set_text(r2, "watermark", "Tampered")
            p_bad = Path(td) / "bad.svg"
            seg.save_svg(r2.getroottree(), p_bad)
            diff_bad = seg.verify_preservation_and_diff(p_orig, p_bad, ["frozen_panel"], allowed_edit_ids=allowed)
            self.assertFalse(diff_bad["scope_verified"])
            self.assertIn("watermark", diff_bad["out_of_scope_ids"])

    def test_06_reconciler_raw_gt50_decimal_reread_and_reverse_lookup(self) -> None:
        import provenance_reconciler as pr

        with tempfile.TemporaryDirectory(prefix="svc_selftest_rec_") as td:
            root = Path(td)
            inp = root / "input"
            (inp / "materials").mkdir(parents=True)
            rows = ["id,value"] + [f"S{i},{i * 1.25:.2f}" for i in range(1, 81)]
            csv_p = inp / "materials" / "large.csv"
            csv_p.write_text("\n".join(rows) + "\n", encoding="utf-8")

            ledger_p = root / "source_ledger.json"
            ledger_p.write_text(
                json.dumps({
                    "input_dir": str(inp),
                    "parse_status": "ok",
                    "sources": [{
                        "relpath": "materials/large.csv",
                        "kind": "csv",
                        "parse_status": "ok",
                        "tables": [{"headers": ["id", "value"], "total_rows": 80, "rows": []}],
                    }],
                }),
                encoding="utf-8",
            )
            svg_p = root / "fig.svg"
            svg_p.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
                '<text font-family="Arial, DejaVu Sans, sans-serif">IC\u2085\u2080 = 10\u207b\u00b3 \u03bcM</text>'
                '<rect id="mark_75" x="10" y="10" width="10" height="20"/>'
                '</svg>',
                encoding="utf-8",
            )
            map_p = root / "element_mapping.json"
            cell_key = "materials/large.csv:row=76:col=value"
            map_p.write_text(
                json.dumps({
                    "elements": [{
                        "svg_id": "mark_75",
                        "source_file": "materials/large.csv",
                        "source_row": 76,
                        "source_col": "value",
                        "value": 93.75,
                        "raw": "93.75",
                    }],
                    "cell_to_marks": {cell_key: ["mark_75"]},
                    "mark_to_cells": {"mark_75": [cell_key]},
                }),
                encoding="utf-8",
            )
            res = pr.reconcile_provenance(svg_p, map_p, ledger_p, input_dir=inp)
            self.assertTrue(res.get("raw_source_reread"))
            self.assertEqual(res["layer1_checked"], 1)
            self.assertEqual(res["warnings"], [], res)

            # Fallback chain glyph check must NOT false-fail IC50 / 10^-3 when DejaVu Sans is present
            glyph = pr.audit_svg_font_glyphs(svg_p)
            self.assertEqual(glyph["defects"], [], glyph)
            self.assertEqual(glyph["missing_glyphs"], [], glyph)

            # CLI reverse-lookup
            proc = subprocess.run(
                [
                    sys.executable, "-B", str(SCRIPTS_DIR / "provenance_reconciler.py"),
                    "--mapping", str(map_p), "--reverse-lookup", "--mark", "mark_75", "--input-dir", str(inp),
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            rl = json.loads(proc.stdout)
            self.assertTrue(rl.get("matches") or rl.get("marks") or rl.get("elements") or rl.get("results"), rl)

    def test_07_synthetic_example_script_and_deterministic_pptx(self) -> None:
        import chart_primitives as cp

        with tempfile.TemporaryDirectory(prefix="svc_selftest_ex_") as td:
            out = Path(td)
            proc = subprocess.run(
                [sys.executable, "-B", str(SKILL_ROOT / "examples" / "run_synthetic_example.py"), "--out-dir", str(out)],
                cwd=td, capture_output=True, text=True, encoding="utf-8", check=True, timeout=60,
            )
            info = json.loads(proc.stdout)
            self.assertTrue((out / "synthetic_fig.svg").is_file())
            self.assertTrue((out / "synthetic_fig.png").is_file())
            self.assertTrue((out / "element_mapping.json").is_file())
            self.assertGreaterEqual(info["bindings"], 3)

            # Verify deterministic PPTX packaging if python-pptx is installed
            try:
                import pptx  # noqa: F401
            except ImportError:
                return
            p1, p2 = out / "s1.pptx", out / "s2.pptx"
            for target in (p1, p2):
                cp.build_pptx_preview(
                    out / "synthetic_fig.png", target,
                    title="Synthetic dose response confirms clean inhibition",
                    caption="Synthetic example figure (n = 3 per group; 100 \u03bcM NA omitted).",
                    kicker="SYNTHETIC DEMO",
                    takeaways=["Max inhibition: 72%", "NA cells: 1 omitted", "n = 3"],
                    source_note="examples/synthetic_table.json",
                )
            self.assertEqual(_sha256(p1), _sha256(p2), "PPTX output must be byte-deterministic")

    def test_08_fmt_pvalue_and_rotated_rich_text_order(self) -> None:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from lxml import etree
        import chart_primitives as cp

        p_sci = cp.fmt_pvalue(1.7e-19)
        self.assertIn("1.70 \u00d7 10\u207b\u00b9\u2079", p_sci)
        self.assertNotIn("e-", p_sci.lower())
        self.assertNotIn("< 0.001", p_sci)
        p_mid = cp.fmt_pvalue(0.0234)
        self.assertIn("0.023", p_mid)
        self.assertNotIn("\u00d7", p_mid)

        with tempfile.TemporaryDirectory(prefix="svc_selftest_rot_") as td:
            svg_p = Path(td) / "rot.svg"
            cp.setup_journal_style("nature_single")
            fig, ax = plt.subplots(figsize=(3.0, 2.4))
            try:
                ax.plot([0, 1], [0, 1])
                cp.draw_rich_text(
                    ax, -0.14, 0.5,
                    [("Relative ", {}), ("GENE1", {"italic": True}), (" level", {})],
                    rotation=90, gid="rot_y", fontsize=8.5,
                )
                cp.save_clean_svg(fig, svg_p)
            finally:
                plt.close(fig)
            root = etree.parse(str(svg_p)).getroot()
            grps = root.xpath(".//*[local-name()='g' and @id='rot_y']")
            self.assertEqual(len(grps), 1)
            full_txt = "".join("".join(t.itertext()) for t in grps[0].xpath(".//*[local-name()='text']"))
            self.assertEqual(full_txt, "Relative GENE1 level")
            gene_spans = [ts for ts in grps[0].xpath(".//*[local-name()='tspan']") if ts.text == "GENE1"]
            self.assertEqual(len(gene_spans), 1)
            self.assertIn("italic", (gene_spans[0].get("style") or "") + (gene_spans[0].get("font-style") or ""))

    def test_09_reconciler_geomean_source_rows_and_filename_snake_case(self) -> None:
        import provenance_reconciler as pr

        with tempfile.TemporaryDirectory(prefix="svc_selftest_gm_") as td:
            root = Path(td)
            inp = root / "input"
            (inp / "materials").mkdir(parents=True)
            (inp / "materials" / "reps.csv").write_text("group,conc\nA,2\nA,8\nA,32\n", encoding="utf-8")
            ledger_p = root / "source_ledger.json"
            ledger_p.write_text(
                json.dumps({
                    "input_dir": str(inp),
                    "parse_status": "ok",
                    "sources": [{"relpath": "materials/reps.csv", "kind": "csv", "parse_status": "ok", "tables": []}],
                }),
                encoding="utf-8",
            )
            svg_p = root / "fig.svg"
            svg_p.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">'
                '<rect id="pt_gm" x="10" y="10" width="12" height="20" fill="#0072B2"/>'
                '<text x="10" y="55" fill="#111827">Source: my_raw_study_data.csv</text>'
                '<text x="10" y="80" fill="#111827">mean_fold_change_value</text>'
                '</svg>',
                encoding="utf-8",
            )

            def _write_map(name: str, val: float) -> Path:
                p = root / name
                p.write_text(
                    json.dumps({
                        "elements": [{
                            "svg_id": "pt_gm",
                            "source_file": "materials/reps.csv",
                            "source_rows": [2, 3, 4],
                            "source_col": "conc",
                            "aggregation": "geomean",
                            "value": val,
                        }],
                        "cell_to_marks": {"materials/reps.csv:row=2:col=conc": ["pt_gm"]},
                        "mark_to_cells": {"pt_gm": ["materials/reps.csv:row=2:col=conc"]},
                    }),
                    encoding="utf-8",
                )
                return p

            res_ok = pr.reconcile_provenance(svg_p, _write_map("map_ok.json", 8.0), ledger_p, input_dir=inp)
            self.assertEqual(res_ok["layer1_checked"], 1, res_ok)
            self.assertEqual(res_ok["warnings"], [], res_ok)

            res_bad = pr.reconcile_provenance(svg_p, _write_map("map_bad.json", 14.0), ledger_p, input_dir=inp)
            self.assertEqual(res_bad["layer1_checked"], 1, res_bad)
            self.assertTrue(res_bad["warnings"], "Expected spoofed geomean warning")

            da = pr.audit_svg_design(svg_p)
            snakes = da["raw_snake_case_labels"]
            self.assertFalse(any("my_raw_study_data.csv" in s for s in snakes), snakes)
            self.assertTrue(any("mean_fold_change_value" in s for s in snakes), snakes)

    def test_10_rgba_contrast_and_forbid_decimal_boundary(self) -> None:
        import svg_edit_guard as seg
        import verify_figure as vf

        svg_src = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 60">'
            '<rect id="hm_c" x="10" y="10" width="40" height="24" fill="#FFFFFF"/>'
            '<text id="hm_t" x="30" y="25" fill="#FFFFFF">0.12</text>'
            '</svg>'
        )
        with tempfile.TemporaryDirectory(prefix="svc_selftest_rgba_") as td:
            p = Path(td) / "hm.svg"
            p.write_text(svg_src, encoding="utf-8")
            _, root = seg.load_svg(p)
            seg.update_heatmap_cell(root, "hm_c", "rgba(0,0,0,0.12)", label_id="hm_t", label_text="0.12", auto_contrast=True)
            self.assertEqual(seg.find_by_id(root, "hm_t").get("fill"), "#111827")

        self.assertFalse(vf._has_forbid("12", "12.5"))
        self.assertFalse(vf._has_forbid("12", "112"))
        self.assertTrue(vf._has_forbid("12", "n = 12"))


if __name__ == "__main__":
    unittest.main()
