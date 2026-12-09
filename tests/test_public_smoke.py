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
            "scripts/chart_tool.py",
            "scripts/codegen.py",
            "scripts/svg_edit.py",
            "scripts/verify_qa.py",
            "references/journal_styles.json",
            "references/method.md",
            "references/chart_patterns.md",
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
        self.assertEqual(len(manifest_paths), 13, f"Unexpected manifest: {manifest_paths}")
        for mrel in manifest_paths:
            self.assertTrue((SKILL_ROOT / mrel).is_file(), f"Missing manifest file {mrel}")

    def test_02_end_to_end_synthetic_chart_and_6gate_verify(self) -> None:
        import chart_tool as ct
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

            spec = {
                "case_id": "public_smoke_case", "preset": "nature_double",
                "width_mm": 180.0, "height_mm": 85.0, "grid": [1, 2],
                "title": "Cohort Response in *Genus species* (*n* = 6)",
                "outputs": {"svg": "fig.svg", "pdf": "fig.pdf", "png": "fig.png", "script": "build.py", "mapping": "element_mapping.json"},
                "panels": [
                    {
                        "id": "panel_a", "label": "A", "type": "bar", "title": "Cohort Response",
                        "ylabel": "Response (a.u.)", "categories": ["Control", "Treatment", "Zero", "Missing"],
                        "series": [{"name": "Mean", "values": [10.0, 18.5, 0.0, None], "err": [0.8, 1.2, None, None], "source_file": "materials/cohort.csv", "source_col": "mean", "source_rows": [2, 3, 4, 5]}],
                        "sig_brackets": [{"x0": 0, "x1": 1, "p": 0.002}],
                    },
                    {
                        "id": "panel_b", "label": "B", "type": "line", "title": "Secondary View",
                        "xlabel": "Dose", "ylabel": "Fold Change", "categories": ["0", "1", "2"],
                        "series": [{"name": "Series A", "values": [1.0, 2.2, 3.8]}],
                    },
                ],
            }
            spec_p = work / "chart_spec.json"
            spec_p.write_text(json.dumps(spec), encoding="utf-8")
            summ = ct.run_build(spec_p, inp, work, out, verify=True, skip_browser=True, require_italic=["Genus species"], skip_rerender=True)
            self.assertEqual(int(summ.get("verify_rc", 0)), 0, f"chart_tool run --verify failed: {summ}")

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
