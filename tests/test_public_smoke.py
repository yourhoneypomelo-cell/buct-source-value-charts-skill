"""Standalone smoke tests for the public `source-value-charts` Skill repository."""
from __future__ import annotations

import json
import re
import subprocess
import sys

sys.dont_write_bytecode = True

import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


class PublicSkillSmokeTests(unittest.TestCase):
    def test_01_packaging_and_frontmatter(self) -> None:
        skill_md = SKILL_ROOT / "SKILL.md"
        self.assertTrue(skill_md.is_file())
        raw = skill_md.read_text(encoding="utf-8")
        m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", raw, re.DOTALL)
        self.assertIsNotNone(m)
        self.assertIn("name: source-value-charts", m.group(1))
        for rel in (
            "GITHUB_URL.txt",
            "LICENSE.txt",
            "scripts/ingest.py",
            "scripts/chart_kit.py",
            "scripts/svg_edit.py",
            "scripts/verify_qa.py",
            "references/journal_styles.json",
            "references/method.md",
            "references/chart_patterns.md",
            "examples/synthetic_minimal_example.md",
            "examples/synthetic_table.json",
            "examples/run_synthetic_example.py",
            "tests/test_skill_selftest.py",
        ):
            self.assertTrue((SKILL_ROOT / rel).is_file(), f"Missing core file {rel}")
            self.assertIn(rel, raw)
        mm = re.search(
            r"^##\s+Bundled Files Manifest\b.*?\r?\n(.*?)(?=^##\s+|\Z)",
            raw,
            re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(mm, "SKILL.md missing Bundled Files Manifest section")
        manifest_paths = re.findall(r"^\|\s*`([^`]+)`\s*\|", mm.group(1), re.MULTILINE)
        self.assertEqual(len(manifest_paths), 14, f"Unexpected manifest: {manifest_paths}")
        for mrel in manifest_paths:
            self.assertTrue((SKILL_ROOT / mrel).is_file(), f"Missing manifest file {mrel}")

    def test_02_end_to_end_synthetic_chart_and_6gate_verify(self) -> None:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import chart_kit as ck
        import svg_edit as se

        with tempfile.TemporaryDirectory(prefix="svc_pub_smoke_") as td:
            td_p = Path(td)
            inp, work, out = td_p / "input", td_p / "work", td_p / "output"
            (inp / "materials").mkdir(parents=True)
            work.mkdir()
            out.mkdir()

            (inp / "materials" / "cohort.csv").write_text(
                "group,mean,sd\nControl,10.0,0.8\nTreatment,18.5,1.2\nZero,0.0,0.0\nMissing,NA,NA\n",
                encoding="utf-8",
            )
            (inp / "case.json").write_text(
                json.dumps({
                    "case_id": "public_smoke_case",
                    "output_contract": {
                        "required_files": ["result.json", "fig.svg", "fig.pdf", "fig.png", "element_mapping.json", "build.py"],
                        "required_result_keys": ["status", "deliverables", "sources", "element_mapping", "export_checks", "verification", "uncertainty"],
                    },
                    "constraints": {"width_mm": 180.0, "dpi": 300},
                }),
                encoding="utf-8",
            )

            p1 = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "ingest.py"), "--input-dir", str(inp), "--work-dir", str(work), "--output-dir", str(out), "--init-skeleton", "--no-chromium"],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertTrue((work / "source_ledger.json").is_file(), p1.stdout)

            style = ck.setup_journal_style("nature_double", cjk=False, work_dir=work, dpi=300, width_mm=180.0, height_mm=100.0)
            fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=style["figsize_in"])
            fig.subplots_adjust(left=0.12, right=0.96, top=0.78, bottom=0.28, wspace=0.38)
            ck.apply_axes_style(ax_l, style, title="Cohort Response", xlabel="Group", ylabel="Response (a.u.)", panel_label="A", panel_id="panel_a")
            _, marks_l = ck.plot_grouped_bars(
                ax_l,
                ["Control", "Treatment", "Zero", "Missing"],
                {"Mean": [10.0, 18.5, 0.0, None]},
                style,
                yerr={"Mean": [0.8, 1.2, None, None]},
                source_file="materials/cohort.csv",
                source_col="mean",
                source_rows=[2, 3, 4, 5],
                panel_id="panel_a",
                prefix="bar_a",
            )
            ck.add_sig_bracket(ax_l, 0, 1, 20.5, 0.002, style)
            ck.apply_axes_style(ax_r, style, title="Secondary View", xlabel="Dose", ylabel="Fold Change", panel_label="B", panel_id="panel_b")
            _, marks_r = ck.plot_lines_ci(
                ax_r,
                [0, 1, 2],
                {"Series A": [1.0, 2.2, 3.8]},
                style,
                x_labels=["0", "1", "2"],
                panel_id="panel_b",
                prefix="pt_b",
            )
            fig.text(0.5, 0.94, "Cohort Response Summary", ha="center", va="center", fontsize=11.5, fontweight="bold")
            ck.draw_rich_text(fig, 0.5, 0.88, "*Genus species* (*n* = 6; *p* = 0.002)", style, fontsize=8.5, color="#475569", ha="center", va="center")
            ck.add_figure_footnote(fig, "Source: materials/cohort.csv (Mean ± SD).", style, y=0.042)
            ck.save_clean_svg(
                fig,
                out / "fig.svg",
                mapping={"marks": marks_l + marks_r},
                mapping_path=out / "element_mapping.json",
                pdf_path=out / "fig.pdf",
                png_path=out / "fig.png",
                dpi=300,
                style=style,
                input_dir=inp,
            )
            plt.close(fig)
            (out / "build.py").write_text('#!/usr/bin/env python3\n"""Synthetic public smoke build script."""\nstatus_msg = "ok"\n', encoding="utf-8")
            p2 = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "verify_qa.py"), "--input-dir", str(inp), "--work-dir", str(work), "--output-dir", str(out), "--ledger", str(work / "source_ledger.json"), "--require-italic", "Genus species", "--skip-rerender", "--skip-browser", "--write-result"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(p2.returncode, 0, f"verify_qa failed: {p2.stdout}\n{p2.stderr}")

            orig_svg = inp / "orig.svg"
            orig_svg.write_text(
                '<?xml version="1.0" encoding="utf-8"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"><g id="frozen"><!-- keep --><rect x="10" y="10" width="20" height="30"/></g><g id="editable"><rect id="bar1" x="60" y="50" width="20" height="40"/><text id="t1" x="70" y="45">Old</text></g></svg>',
                encoding="utf-8",
            )
            res = se.apply_edit_spec(
                {
                    "source_svg": "orig.svg", "out_svg": "edit.svg",
                    "preserve_ids": ["frozen"], "allowed_edit_ids": ["bar1", "t1"],
                    "ops": [{"op": "update_bar", "target": "bar1", "new_value": 25.0, "baseline": 90.0, "px_per_unit": 1.0, "label_target": "t1", "label_text": "New"}],
                },
                input_dir=inp, work_dir=work, output_dir=out,
            )
            self.assertTrue(res["preserved_ok"])


if __name__ == "__main__":
    unittest.main()
