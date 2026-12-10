#!/usr/bin/env python3
"""Offline SYNTHETIC 2-panel demo using `chart_kit.py` (placeholder data only)."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import tempfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import chart_kit as ck  # noqa: E402

SYNTHETIC_ROWS = [
    {"row": 2, "group": "Control", "dose": "Ctrl", "mean": 100.0, "sd": 4.2},
    {"row": 3, "group": "Compound_X", "dose": "1 μM", "mean": 82.5, "sd": 3.8},
    {"row": 4, "group": "Compound_X", "dose": "10 μM", "mean": 44.0, "sd": 2.9},
    {"row": 5, "group": "Compound_X", "dose": "50 μM", "mean": 0.0, "sd": 0.0},
    {"row": 6, "group": "Compound_X", "dose": "100 μM", "mean": None, "sd": None},
]


def build_demo(out_dir: Path, preset: str = "nature_double") -> dict[str, object]:
    """Render a synthetic 2-panel SVG/PDF/PNG figure with bidirectional mapping."""
    out_dir.mkdir(parents=True, exist_ok=True)
    style = ck.setup_journal_style(
        preset, cjk=False, width_mm=180.0, height_mm=98.0
    )
    color_map = ck.assign_series_colors(
        ["Control", "Compound_X"],
        style["palette"],
        control_color=style["control_color"],
    )
    ctrl_color = color_map["Control"]
    treat_color = color_map["Compound_X"]

    fig, (ax_bar, ax_line) = plt.subplots(1, 2, figsize=style["figsize_in"])
    fig.subplots_adjust(left=0.09, right=0.96, top=0.80, bottom=0.22, wspace=0.34)
    ck.apply_axes_style(
        ax_bar,
        style,
        title="Dose-Response (Bar)",
        xlabel="Compound X dose",
        ylabel="Activity (% control)",
        panel_label="A",
        panel_id="panel_a",
        grid_y=True,
        refline_y=100.0,
    )
    ck.apply_axes_style(
        ax_line,
        style,
        title="Response Trajectory",
        xlabel="Compound X dose",
        ylabel="Activity (% control)",
        panel_label="B",
        panel_id="panel_b",
        grid_y=True,
        refline_y=100.0,
    )

    x_positions = np.arange(len(SYNTHETIC_ROWS), dtype=float)
    x_labels = [str(item["dose"]) for item in SYNTHETIC_ROWS]
    for axis in (ax_bar, ax_line):
        axis.set_xlim(-0.55, len(x_positions) - 0.45)
        axis.set_ylim(0.0, 148.0)
        axis.set_yticks([0, 40, 80, 120])
        ck.fit_category_ticks(axis, x_labels, style)

    marks: list[dict[str, object]] = []
    means: list[float] = []
    sds: list[float] = []
    pill_box = {
        "boxstyle": "round,pad=0.22",
        "facecolor": "#FFFFFF",
        "edgecolor": "#CBD5E1",
        "linewidth": 0.6,
    }
    for idx, record in enumerate(SYNTHETIC_ROWS):
        val = record["mean"]
        sd_val = record["sd"]
        row_num = int(record["row"])
        gid = f"p0_bar_i{idx}"
        if val is None:
            means.append(np.nan)
            sds.append(np.nan)
            na_lbl = ax_bar.text(
                x_positions[idx], 6.0, "NA", ha="center", va="bottom",
                fontsize=7.5, color="#475569", bbox=pill_box, zorder=6,
            )
            na_lbl.set_gid(gid)
            ax_line.text(
                x_positions[idx], 6.0, "NA", ha="center", va="bottom",
                fontsize=7.5, color="#475569", bbox=pill_box, zorder=6,
            )
            marks.append({
                "svg_id": gid, "layer": "data_mark", "panel": "panel_a",
                "series": str(record["group"]), "source_file": "synthetic_inline",
                "source_row": row_num, "source_col": "mean",
                "value": None, "sd": None,
            })
            continue
        mean_val = float(val)
        err_val = float(sd_val or 0.0)
        means.append(mean_val)
        sds.append(err_val)
        bar_color = ctrl_color if record["group"] == "Control" else treat_color
        bar_patch = ax_bar.bar(
            [x_positions[idx]], [mean_val], width=0.58,
            color=bar_color, edgecolor="none", zorder=3,
        )[0]
        bar_patch.set_gid(gid)
        if err_val > 0.0:
            ax_bar.errorbar(
                [x_positions[idx]], [mean_val], yerr=[err_val], fmt="none",
                ecolor="#1E293B", elinewidth=0.9, capsize=2.6, capthick=0.9, zorder=4,
            )
        label_str = "0.00" if mean_val == 0.0 else f"{mean_val:.1f}"
        ax_bar.text(
            x_positions[idx], mean_val + err_val + 3.0, label_str,
            ha="center", va="bottom", fontsize=7.5, color="#1E293B", zorder=5,
        )
        marks.append({
            "svg_id": gid, "layer": "data_mark", "panel": "panel_a",
            "series": str(record["group"]), "source_file": "synthetic_inline",
            "source_row": row_num, "source_col": "mean",
            "value": mean_val, "sd": err_val,
        })

    ck.add_sig_bracket(ax_bar, 0.0, 2.0, 110.0, 0.0003, style, fontsize=7.5)
    ax_line.set_ylim(ax_bar.get_ylim())
    ax_line.set_yticks(ax_bar.get_yticks())
    mean_arr = np.array(means, dtype=float)
    sd_arr = np.array(sds, dtype=float)
    valid_mask = ~np.isnan(mean_arr)
    line_artist = ax_line.plot(
        x_positions, mean_arr, color=treat_color, linewidth=1.5,
        marker="o", markersize=4.8, clip_on=False, zorder=4,
    )[0]
    line_artist.set_gid("p1_line_s0")
    pos_sd = valid_mask & (sd_arr > 0.0)
    if np.any(pos_sd):
        ax_line.errorbar(
            x_positions[pos_sd], mean_arr[pos_sd], yerr=sd_arr[pos_sd],
            fmt="none", ecolor="#1E293B", elinewidth=0.9, capsize=2.5, zorder=3,
        )
    ax_line.fill_between(
        x_positions, mean_arr - sd_arr, mean_arr + sd_arr,
        where=valid_mask, color=treat_color, alpha=0.14, zorder=2,
    )

    fig.text(
        0.5, 0.955, "Synthetic Dose-Response Assay",
        ha="center", va="center", fontsize=11.5, fontweight="bold", color="#0F172A",
    )
    ck.draw_rich_text(
        fig, 0.5, 0.895, "*Genus species* (*n* = 3 replicates, mean ± SD)",
        style, fontsize=8.5, color="#475569", ha="center", va="center",
    )
    footnote_text = (
        "SYNTHETIC PLACEHOLDER DATA — 50 μM is true zero (0.00); "
        "100 μM is NA (omitted, not imputed)."
    )
    if hasattr(ck, "add_figure_footnote"):
        ck.add_figure_footnote(fig, footnote_text, style, y=0.03)
    else:
        fig.text(
            0.03, 0.03, footnote_text,
            ha="left", va="bottom", fontsize=7.5, linespacing=1.45, color="#475569",
        )

    svg_path = out_dir / "synthetic_fig.svg"
    pdf_path = out_dir / "synthetic_fig.pdf"
    png_path = out_dir / "synthetic_fig.png"
    map_path = out_dir / "element_mapping.json"
    summary = ck.save_clean_svg(
        fig, svg_path, mapping={"marks": marks}, mapping_path=map_path,
        pdf_path=pdf_path, png_path=png_path, dpi=300, style=style,
    )
    plt.close(fig)
    return {"synthetic": True, "out_dir": str(out_dir.resolve()), **summary}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for the offline synthetic 2-panel demo."""
    parser = argparse.ArgumentParser(description="Run synthetic 2-panel demo.")
    parser.add_argument("--out-dir", default="")
    parser.add_argument("--preset", default="nature_double")
    args = parser.parse_args(argv)
    target_dir = Path(args.out_dir) if args.out_dir else Path(tempfile.mkdtemp(prefix="svc_demo_"))
    print(json.dumps(build_demo(target_dir, args.preset), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
