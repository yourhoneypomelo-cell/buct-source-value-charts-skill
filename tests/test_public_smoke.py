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
            "scripts/probe_env.py",
            "scripts/extract_source.py",
            "scripts/chart_primitives.py",
            "scripts/svg_edit_guard.py",
            "scripts/verify_figure.py",
            "scripts/provenance_reconciler.py",
            "references/journal_styles.json",
            "references/method.md",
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
        self.assertGreaterEqual(len(manifest_paths), 10, f"Unexpectedly small manifest: {manifest_paths}")
        for mrel in manifest_paths:
            self.assertTrue((SKILL_ROOT / mrel).is_file(), f"Missing manifest file {mrel}")

    def test_02_end_to_end_synthetic_chart_and_6gate_verify(self) -> None:
        import chart_primitives as cp
        import matplotlib.pyplot as plt
        import svg_edit_guard as seg

        with tempfile.TemporaryDirectory(prefix="svc_pub_smoke_") as td:
            td_p = Path(td)
            inp, work, out = td_p / "input", td_p / "work", td_p / "output"
            (inp / "materials").mkdir(parents=True)
            work.mkdir()
            out.mkdir()

            (inp / "materials" / "cohort.csv").write_text(
                "group,mean,sd\nControl,10.0,0.8\nTreatment,18.5,1.2\nMissing,NA,NA\n",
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
            (out / "build.py").write_text("# deterministic synthetic smoke script\nprint('ok')\n", encoding="utf-8")

            # Step 1: probe_env --init-skeleton --extract
            p1 = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "probe_env.py"), "--input-dir", str(inp), "--work-dir", str(work), "--output-dir", str(out), "--init-skeleton", "--extract"],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            s1 = json.loads(p1.stdout)
            self.assertEqual(s1["parse_status"], "ok")
            self.assertGreaterEqual(s1["source_ledger"]["missing_cells_total"], 2)

            # Step 2: chart_primitives 6 helpers
            cfg = cp.setup_journal_style(style="nature_double", cjk=False, env_probe_path=work / "env_probe.json")
            mm_to_in = cfg["mm_to_in"]
            fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(mm_to_in(180), mm_to_in(85)))
            fig.subplots_adjust(left=0.10, right=0.96, top=0.80, bottom=0.20, wspace=0.35)
            cp.apply_axes_style(ax1, panel_label="A", title="Cohort Response", gid="panel_a")
            cp.apply_axes_style(ax2, panel_label="B", title="Secondary View", gid="panel_b")
            cp.draw_rich_text(fig, 0.5, 0.93, [("Genus species", {"italic": True}), (" (", {}), ("n", {"italic": True}), (" = 6)", {})], fontsize=9.0)
            bars = ax1.bar([0, 1], [10.0, 18.5], yerr=[0.8, 1.2], capsize=3, color=cfg["palette"][:2])
            bars[0].set_gid("bar_ctrl")
            ax1.set_xticks([0, 1])
            ax1.set_xticklabels(["Control", "Treatment"])
            ax1.set_ylabel("Response (a.u.)")
            ax1.set_ylim(0, 25)
            cp.annotate_stacked_above(ax1, 1, 19.7, ["18.5", "**"])
            cp.add_sig_bracket(ax1, 0, 1, 21.8, "**")
            ax2.plot([0, 1, 2], [1.0, 2.2, 3.8], marker="o", color=cfg["palette"][0])
            ax2.set_xlabel("Dose")
            ax2.set_ylabel("Fold Change")
            cp.save_clean_svg(
                fig, out / "fig.svg", out_pdf=out / "fig.pdf", out_png=out / "fig.png", dpi=300,
                element_bindings=[{"svg_id": "bar_ctrl", "source_file": "materials/cohort.csv", "source_row": 2, "value": 10.0}],
                mapping_out=out / "element_mapping.json", env_probe_path=work / "env_probe.json",
            )
            plt.close(fig)

            # Step 3: verify_figure --write-result
            p3 = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_figure.py"), "--input-dir", str(inp), "--work-dir", str(work), "--output-dir", str(out), "--ledger", str(work / "source_ledger.json"), "--require-italic", "Genus species", "--write-result"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(p3.returncode, 0, f"verify_figure failed: {p3.stdout}\n{p3.stderr}")
            rj = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(rj["case_status"], "complete")

            # Step 4: svg_edit_guard preservation smoke
            orig_svg = td_p / "orig.svg"
            edit_svg = td_p / "edit.svg"
            orig_svg.write_text(
                '<?xml version="1.0" encoding="utf-8"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"><g id="frozen"><!-- keep --><rect x="10" y="10" width="20" height="30"/></g><g id="editable"><rect id="bar1" x="60" y="50" width="20" height="40"/><text id="t1" x="70" y="45">Old</text></g></svg>',
                encoding="utf-8",
            )
            tree, root = seg.load_svg(orig_svg)
            seg.set_text(root, "t1", "New")
            seg.update_vertical_bar_and_errorbar(root, "bar1", 25.0, 90.0, 2.0)
            seg.save_svg(tree, edit_svg)
            diff = seg.verify_preservation_and_diff(orig_svg, edit_svg, ["frozen"])
            self.assertTrue(diff["source_preserving_verified"])


if __name__ == "__main__":
    unittest.main()
