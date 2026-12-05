#!/usr/bin/env python3
"""Standalone SYNTHETIC 2-panel demo (not real experimental data)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse, json, tempfile
from pathlib import Path
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator
import numpy as np

EX = Path(__file__).resolve().parent
sys.path.insert(0, str(EX.parent / "scripts"))
import chart_primitives as cp  # noqa: E402


def build_demo(out_dir: Path, style: str = "nature_double") -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    src = "examples/synthetic_table.json"
    rows = json.loads((EX / "synthetic_table.json").read_text("utf-8-sig"))["rows"]
    cfg = cp.setup_journal_style(style=style, cjk=False)
    cc, tc, mm = (cfg.get("semantic") or {}).get("control", "#64748B"), cfg["palette"][0], cfg["mm_to_in"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(mm(180), mm(98)))
    fig.subplots_adjust(left=0.10, right=0.96, top=0.81, bottom=0.25, wspace=0.36)
    cp.apply_axes_style(ax1, panel_label="A", title="Dose-Response", gid="panel_a", grid_y=True, refline_y=100.0)
    cp.apply_axes_style(ax2, panel_label="B", title="Trajectory", gid="panel_b", grid_y=True, refline_y=100.0)

    xs = np.arange(len(rows), dtype=float)
    xl = ["Ctrl" if r["group"] == "Control" else f"{r['dose_uM']} μM" for r in rows]
    for ax in (ax1, ax2):
        ax.set_ylim(0, 132); ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
        ax.set_xticks(xs); ax.set_xticklabels(xl, fontsize=8)
        ax.set_xlabel("Compound_X dose", fontsize=9); ax.set_ylabel("Activity (% ctrl)", fontsize=9)

    binds, ms, ss, miss = [], [], [], []
    pill = {"boxstyle": "round,pad=0.2", "fc": "#FFF", "ec": "#D1D5DB", "lw": 0.6}
    for i, r in enumerate(rows, start=1):
        v, s, xp = r.get("mean"), r.get("sd"), float(i - 1)
        if v is None:
            ms.append(np.nan); ss.append(np.nan)
            ax1.text(xp, 8, "NA", ha="center", va="bottom", fontsize=7.5, color="#374151", bbox=pill, zorder=6).set_gid(f"bar_na_{i}")
            ax2.text(xp, 8, "NA", ha="center", va="bottom", fontsize=7.5, color="#374151", bbox=pill, zorder=6)
            binds.append({"svg_id": f"bar_na_{i}", "source_file": src, "source_row": i, "source_col": "mean", "value": None, "sd": None})
            miss.append(f"row {i}: NA"); continue
        fv, fs = float(v), float(s or 0.0)
        ms.append(fv); ss.append(float(s) if s is not None else np.nan)
        b = ax1.bar([xp], [fv], width=0.58, yerr=[fs] if s is not None else None, capsize=3, color=cc if r["group"] == "Control" else tc, ec="#1F2937", lw=0.5, zorder=3)[0]
        b.set_gid(f"bar_{i}")
        pl = [f"{fv:.1f}"] + ([r["p_label"]] if r.get("p_label") not in (None, "", "ns", "NA") else [])
        cp.annotate_stacked_above(ax1, xp, fv + fs, pl, base_pt=4, step_pt=9.5, halo=True, zorder=6, fontsize=7.5)
        binds.append({"svg_id": f"bar_{i}", "source_file": src, "source_row": i, "source_col": "mean", "value": fv, "sd": float(s) if s is not None else None})

    cp.add_sig_bracket(ax1, 0, 2, 114, "***", h_pt=3.5, fontsize=8)
    ya, sa = np.array(ms, float), np.array(ss, float); ok = ~np.isnan(ya)
    ax2.plot(xs, ya, color=tc, lw=1.6, marker="o", ms=5, zorder=4)[0].set_gid("line_act")
    ax2.errorbar(xs[ok], ya[ok], yerr=sa[ok], fmt="none", ecolor="#1F2937", elinewidth=0.9, capsize=2.8, zorder=3)
    ax2.fill_between(xs, ya - sa, ya + sa, where=ok, color=tc, alpha=0.14, zorder=2)

    fig.text(0.5, 0.955, "Synthetic Dose Response", ha="center", va="center", fontsize=11.5, fontweight="bold")
    cp.draw_rich_text(fig, 0.5, 0.895, [("Genus species", {"italic": True}), (" (", {}), ("n", {"italic": True}), (" = 3, mean ± SD)", {})], fontsize=8.5, color="#4B5563")
    fig.text(0.02, 0.02, "SYNTHETIC EXAMPLE — not real data. 100 μM is NA (omitted).", fontsize=7.0, color="#4B5563")

    svg, pdf, png, mp = (out_dir / n for n in ("synthetic_fig.svg", "synthetic_fig.pdf", "synthetic_fig.png", "element_mapping.json"))
    cp.save_clean_svg(fig, svg, out_pdf=pdf, out_png=png, dpi=300, element_bindings=binds, mapping_out=mp)
    plt.close(fig)
    return {"synthetic": True, "out_dir": str(out_dir.resolve()), "files": [svg.name, pdf.name, png.name, mp.name], "bindings": len(binds), "missing": miss}


def main() -> int:
    ap = argparse.ArgumentParser(description="Run synthetic 2-panel demo.")
    ap.add_argument("--out-dir", default=""); ap.add_argument("--style", default="nature_double")
    a = ap.parse_args()
    out = Path(a.out_dir) if a.out_dir else Path(tempfile.mkdtemp(prefix="svc_synth_"))
    print(json.dumps(build_demo(out, a.style), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
