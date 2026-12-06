"""Self-contained synthetic example for source-value-charts v3.2.0.

Demonstrates the complete declarative workflow using synthetic data only:
1. Writes a synthetic CSV containing true 0.0 and NA cells.
2. Runs scripts/ingest.py to build env_profile.json and source_ledger.json.
3. Builds a 2-panel figure via scripts/chart_tool.py run --spec ... --verify.
4. Emits standalone build_synthetic.py, editable SVG/PDF/PNG, element_mapping.json,
   and contract-complete result.json with zero skill imports in the emitted script.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"

SYNTHETIC_CSV = (
    "group,mean_a,sd_a,mean_b,sd_b,p_val\n"
    "Control,1.00,0.12,1.00,0.10,1.0\n"
    "Positive Control,4.60,0.31,4.20,0.28,0.0004\n"
    "Compound X,0.00,0.00,2.45,0.22,0.006\n"
    "Compound Y,NA,NA,1.80,0.19,0.041\n"
)


def run_demo(out_dir: Path, *, skip_browser: bool = False) -> dict[str, object]:
    """Run the end-to-end synthetic declarative chart build and return QA summary."""
    base = out_dir.resolve()
    inp, wk, out = base / "input", base / "work", base / "output"
    (inp / "materials").mkdir(parents=True, exist_ok=True)
    wk.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)

    (inp / "materials" / "synthetic_assay.csv").write_text(
        SYNTHETIC_CSV, encoding="utf-8", newline="\n"
    )
    case_obj = {
        "case_id": "synthetic_demo_v32",
        "output_contract": {
            "required_files": [
                "result.json",
                "synthetic_fig.svg",
                "synthetic_fig.pdf",
                "synthetic_fig.png",
                "element_mapping.json",
                "build_synthetic.py",
            ],
            "required_result_keys": [
                "case_id",
                "status",
                "editable_source",
                "exported_files",
                "element_mapping_path",
                "missing_information",
                "verification",
                "change_log",
            ],
        },
    }
    (inp / "case.json").write_text(
        json.dumps(case_obj, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    subprocess.run(
        [
            sys.executable, "-B", str(SCRIPTS_DIR / "ingest.py"),
            "--input-dir", str(inp), "--work-dir", str(wk),
            "--output-dir", str(out), "--init-skeleton",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    meta = {
        "missing_information": [
            "Compound Y Panel A cell is NA (evaporated well); omitted without imputation."
        ],
        "uncertainty": [
            "Synthetic benchmark data; error bars show Mean +/- SD (n = 6); Compound X Panel A is true 0.00."
        ],
        "change_log": [
            "Generated 2-panel synthetic figure via chart_tool.py declarative compiler."
        ],
    }
    (wk / "result_meta.json").write_text(
        json.dumps(meta, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    spec = {
        "case_id": "synthetic_demo_v32",
        "preset": "nature_double",
        "width_mm": 180.0,
        "height_mm": 96.0,
        "title": "Synthetic Dose Assay (*n* = 6)",
        "subtitle": "*Homo sapiens* synthetic model; *p* < 0.001, **p < 0.01",
        "footnote": "True zero (0.00) retained vs NA omitted; *TP53*/*BAX* synthetic demo.",
        "source_file": "materials/synthetic_assay.csv",
        "outputs": {
            "svg": "synthetic_fig.svg",
            "pdf": "synthetic_fig.pdf",
            "png": "synthetic_fig.png",
            "script": "build_synthetic.py",
            "mapping": "element_mapping.json",
        },
        "panels": [
            {
                "label": "A",
                "type": "bar",
                "title": "Primary Assay (True 0 vs NA)",
                "ylabel": "Fold change vs control",
                "ylim": [0.0, 6.4],
                "show_values": True,
                "value_fmt": ".2f",
                "reflines": [{"y": 1.0, "color": "#94A3B8", "linestyle": "--"}],
                "sig_brackets": [{"x0": 0, "x1": 1, "y": 5.65, "p": 0.0004}],
                "data": {
                    "source_file": "materials/synthetic_assay.csv",
                    "x": "group",
                    "y": "mean_a",
                    "err_col": "sd_a",
                },
            },
            {
                "label": "B",
                "type": "bar",
                "title": "Orthogonal Readout",
                "ylabel": "Fold change vs control",
                "ylim": [0.0, 6.4],
                "show_values": True,
                "value_fmt": ".2f",
                "reflines": [{"y": 1.0, "color": "#94A3B8", "linestyle": "--"}],
                "data": {
                    "source_file": "materials/synthetic_assay.csv",
                    "x": "group",
                    "y": "mean_b",
                    "err_col": "sd_b",
                },
            },
        ],
    }
    spec_p = wk / "chart_spec.json"
    spec_p.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8", newline="\n")

    cmd = [
        sys.executable, "-B", str(SCRIPTS_DIR / "chart_tool.py"), "run",
        "--spec", str(spec_p),
        "--input-dir", str(inp),
        "--work-dir", str(wk),
        "--output-dir", str(out),
        "--meta-json", str(wk / "result_meta.json"),
        "--verify",
    ]
    if skip_browser:
        cmd.append("--skip-browser")
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"chart_tool.py failed (rc={proc.returncode}):\n{proc.stdout[-800:]}\n{proc.stderr[-600:]}"
        )
    return json.loads(proc.stdout)


def main() -> int:
    """CLI entry point for the synthetic demonstration."""
    parser = argparse.ArgumentParser(description="Run source-value-charts v3.2.0 synthetic demo.")
    parser.add_argument("--out-dir", default="synthetic_demo_out")
    parser.add_argument("--skip-browser", action="store_true")
    args = parser.parse_args()
    summary = run_demo(Path(args.out_dir), skip_browser=args.skip_browser)
    print(json.dumps({"status": summary.get("status"), "svg": summary.get("outputs", {}).get("svg")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
