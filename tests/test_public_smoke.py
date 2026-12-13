"""Standalone smoke tests for the public `source-value-charts` v6.0.0 Skill repository."""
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

EXPECTED_BUNDLE_FILES = (
    "SKILL.md",
    "GITHUB_URL.txt",
    "LICENSE.txt",
    "references/method.md",
    "examples/synthetic_happy.json",
    "examples/synthetic_bad_spec.json",
    "scripts/ingest.py",
    "scripts/render_chart.py",
    "scripts/svg_edit.py",
    "scripts/verify_qa.py",
    "tests/test_skill_selftest.py",
)

NATIVE_BUILD_SCRIPT = """\"\"\"Standalone native Matplotlib smoke figure builder.\"\"\"
import argparse
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
os.environ["SOURCE_DATE_EPOCH"] = "946684800"

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams.update({
    "svg.fonttype": "none",
    "svg.hashsalt": "source_value_charts",
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "axes.unicode_minus": True,
    "text.parse_math": False,
    "font.sans-serif": ["DejaVu Sans", "Arial", "Liberation Sans"],
})


def main() -> int:
    \"\"\"Read cohort.csv live and emit deterministic vector/raster outputs.\"\"\"
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", default="/input")
    parser.add_argument("--work-dir", default="/app/work")
    parser.add_argument("--output-dir", default="/app/output")
    cli_args = parser.parse_args()
    input_dir = Path(cli_args.input_dir)
    output_dir = Path(cli_args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    source_rel = "materials/cohort.csv"
    with (input_dir / source_rel).open(encoding="utf-8-sig") as handle:
        source_rows = list(csv.DictReader(handle))

    panel_fig, panel_axis = plt.subplots(figsize=(180.0 / 25.4, 95.0 / 25.4), layout="constrained")
    panel_axis.set_gid("panel_a")
    panel_axis.spines[["top", "right"]].set_visible(False)
    panel_axis.set_axisbelow(True)
    panel_axis.grid(axis="y", color="#E2E8F0", linewidth=0.6)

    bar_colors = ["#64748B", "#0072B2", "#009E73", "#E69F00"]
    group_labels = [row_item["group"] for row_item in source_rows]
    marks_list = []
    for idx_pos, row_item in enumerate(source_rows):
        row_index = idx_pos + 2
        raw_mean = row_item["mean"].strip()
        raw_err = row_item["sd"].strip()
        mark_id = f"bar_a_{row_index}"
        if raw_mean.upper() == "NA":
            panel_axis.text(idx_pos, 0.8, "NA", ha="center", va="bottom", fontsize=8.5, color="#475569")
            marks_list.append({
                "svg_id": mark_id, "panel": "panel_a", "kind": "bar",
                "source_file": source_rel, "source_row": row_index,
                "source_col": "mean", "value": None, "sd": None,
            })
            continue
        mean_val = float(raw_mean)
        err_val = float(raw_err)
        err_plot = np.nan if err_val == 0.0 else err_val
        bar_box = panel_axis.bar([idx_pos], [mean_val], yerr=[err_plot], capsize=3, color=bar_colors[idx_pos % 4])
        bar_box[0].set_gid(mark_id)
        if mean_val == 0.0:
            panel_axis.text(idx_pos, 0.8, "0.0", ha="center", va="bottom", fontsize=8.5, color="#1E293B")
        marks_list.append({
            "svg_id": mark_id, "panel": "panel_a", "kind": "bar",
            "source_file": source_rel, "source_row": row_index,
            "source_col": "mean", "value": mean_val, "sd": err_val,
        })

    panel_axis.set_xticks(np.arange(len(group_labels)), group_labels)
    panel_axis.set_xlim(-0.55, len(group_labels) - 0.45)
    panel_axis.set_ylim(0.0, 23.0)
    panel_axis.set_title("Cohort Response Summary", fontsize=11.0, fontweight="bold")
    panel_axis.set_xlabel("Treatment Group", fontsize=9.5)
    panel_axis.set_ylabel("Response (a.u.)", fontsize=9.5)

    svg_path = output_dir / "fig.svg"
    panel_fig.savefig(svg_path, format="svg")
    panel_fig.savefig(output_dir / "fig.pdf", format="pdf", metadata={"CreationDate": None, "ModDate": None})
    panel_fig.savefig(output_dir / "fig.png", format="png", dpi=300, facecolor="white")
    plt.close(panel_fig)

    svg_digest = hashlib.sha256(svg_path.read_bytes()).hexdigest()
    mapping_obj = {"schema_version": "2.1", "svg_file": svg_path.name, "svg_sha256": svg_digest, "marks": marks_list}
    (output_dir / "element_mapping.json").write_text(json.dumps(mapping_obj, indent=2) + chr(10), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


class PublicSkillSmokeTests(unittest.TestCase):
    def test_01_packaging_and_frontmatter(self) -> None:
        skill_md = SKILL_ROOT / "SKILL.md"
        self.assertTrue(skill_md.is_file())
        self.assertLessEqual(skill_md.stat().st_size, 9_000, "SKILL.md exceeds 9,000 B cap")
        self.assertFalse((SCRIPTS_DIR / "chart_kit.py").exists(), "chart_kit.py must not exist in v6.0.0")
        raw = skill_md.read_text(encoding="utf-8")
        m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", raw, re.DOTALL)
        self.assertIsNotNone(m)
        self.assertIn("name: source-value-charts", m.group(1))
        for rel in EXPECTED_BUNDLE_FILES:
            self.assertTrue((SKILL_ROOT / rel).is_file(), f"Missing core file {rel}")
        script_names = sorted(p.name for p in SCRIPTS_DIR.glob("*.py"))
        self.assertEqual(script_names, ["ingest.py", "render_chart.py", "svg_edit.py", "verify_qa.py"])
        mm = re.search(
            r"^##\s+Bundled Files Manifest\b.*?\r?\n(.*?)(?=^##\s+|\Z)",
            raw,
            re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(mm, "SKILL.md missing Bundled Files Manifest section")
        manifest_paths = re.findall(r"^\|\s*`([^`]+)`\s*\|", mm.group(1), re.MULTILINE)
        self.assertEqual(len(manifest_paths), 11, f"Unexpected manifest count: {manifest_paths}")
        self.assertEqual(set(manifest_paths), set(EXPECTED_BUNDLE_FILES))
        total_bytes = sum((SKILL_ROOT / rel).stat().st_size for rel in EXPECTED_BUNDLE_FILES)
        self.assertLessEqual(total_bytes, 290_000, f"Bundle total {total_bytes} B > 290,000 B cap")

    def test_02_end_to_end_native_matplotlib_and_3cli_qa(self) -> None:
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

            p_ing = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "ingest.py"), "--input-dir", str(inp), "--work-dir", str(work), "--output-dir", str(out), "--init-result"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(p_ing.returncode, 0, f"ingest.py failed: {p_ing.stdout}\n{p_ing.stderr}")
            self.assertTrue((work / "source_ledger.json").is_file(), p_ing.stdout)

            build_script = out / "build.py"
            build_script.write_text(NATIVE_BUILD_SCRIPT, encoding="utf-8", newline="\n")
            p_build = subprocess.run(
                [sys.executable, "-B", str(build_script), "--input-dir", str(inp), "--work-dir", str(work), "--output-dir", str(out)],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(p_build.returncode, 0, f"build.py failed: {p_build.stdout}\n{p_build.stderr}")

            p_qa = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "verify_qa.py"), "--input-dir", str(inp), "--work-dir", str(work), "--output-dir", str(out), "--ledger", str(work / "source_ledger.json"), "--write-result"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(p_qa.returncode, 0, f"verify_qa.py failed: {p_qa.stdout}\n{p_qa.stderr}")
            self.assertTrue((out / "datamap.csv").is_file(), "Missing datamap.csv")
            self.assertTrue((out / "export_checks.json").is_file(), "Missing export_checks.json")
            res_obj = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res_obj.get("status"), "complete")

            out_b = td_p / "output_b"
            out_b.mkdir()
            orig_svg = inp / "orig.svg"
            orig_svg.write_text(
                '<?xml version="1.0" encoding="utf-8"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"><g id="frozen"><!-- keep --><rect x="10" y="10" width="20" height="30"/></g><g id="editable"><rect id="bar1" x="60" y="50" width="20" height="40"/><text id="t1" x="70" y="45">Old</text></g></svg>',
                encoding="utf-8",
            )
            spec_p = work / "edit_spec.json"
            spec_p.write_text(
                json.dumps({
                    "source_svg": "orig.svg",
                    "out_svg": "edit.svg",
                    "preserve_ids": ["frozen"],
                    "allowed_edit_ids": ["bar1", "t1"],
                    "edit_diff": "edit_diff.json",
                    "ops": [{"op": "update_bar", "target": "bar1", "new_value": 25.0, "baseline": 90.0, "px_per_unit": 1.0, "label_target": "t1", "label_text": "New"}],
                }),
                encoding="utf-8",
            )
            p_edit = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "svg_edit.py"), "apply-edit", "--spec", str(spec_p), "--input-dir", str(inp), "--work-dir", str(work), "--output-dir", str(out_b), "--no-export"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(p_edit.returncode, 0, f"svg_edit.py failed: {p_edit.stdout}\n{p_edit.stderr}")
            edit_res = json.loads(p_edit.stdout)
            self.assertTrue(edit_res.get("preserved_ok"))
            self.assertEqual(float(edit_res.get("preserved_fraction", 0.0)), 1.0)
            self.assertTrue((out_b / "edit_record.md").is_file(), "Missing edit_record.md")


if __name__ == "__main__":
    unittest.main()
