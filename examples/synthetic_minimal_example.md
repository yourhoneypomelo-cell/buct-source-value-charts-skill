# Synthetic Minimal Example (Create, Preserve-Edit & Verify)

> **Synthetic Notice**: `examples/synthetic_table.json` (`Control` / `Compound_X`) holds fabricated placeholders for workflow testing only; do not copy into real tasks.

## 1. Runnable Standalone Demo

Generates a synthetic 2-panel figure (`synthetic_fig.svg/pdf/png` + `element_mapping.json`) with matched y-axes and an un-imputed `100 μM` `NA` marker:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/examples/run_synthetic_example.py --out-dir ./svc_synth_out
```

## 2. Create-From-Data Workflow (Path A)

```bash
SKILL_ROOT=/skills/weekly-skill

# Step 1: Probe (prints python_packages/fonts/previews), skeleton result.json & extraction
python3 "$SKILL_ROOT/scripts/probe_env.py" --input-dir /input --work-dir /app/work --output-dir /app/output --init-skeleton --extract

# Step 2: Write /app/output/build_figure.py in one turn (clean-dir safe):
#   # Read CSV with encoding="utf-8-sig"; XLSX/JSON directly from input_dir/"materials/..."
#   cfg = cp.setup_journal_style(style="nature_double", cjk=False, env_probe_path=work_dir / "env_probe.json")
#   fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(cfg["mm_to_in"](180), cfg["mm_to_in"](98)))
#   fig.subplots_adjust(left=0.10, right=0.96, top=0.81, bottom=0.25, wspace=0.36)
#   cp.apply_axes_style(ax1, panel_label="A", title="Synthetic Response", gid="panel_a")
#   bars = ax1.bar([0, 1], [100.0, 84.5], yerr=[3.2, 4.1], capsize=3, color=[cfg["semantic"]["control"], cfg["palette"][0]])
#   bars[0].set_gid("bar_ctrl")
#   fig.text(0.5, 0.955, "Synthetic Enzyme Activity", ha="center", va="center", fontsize=11.5, fontweight="bold")
#   cp.draw_rich_text(fig, 0.5, 0.895, [("Genus species", {"italic": True}), (" (", {}), ("n", {"italic": True}), (" = 3)", {})], fontsize=8.5, color="#4B5563")
#   cp.annotate_stacked_above(ax1, 1, 88.6, ["84.5", "*"], halo=True, zorder=6)
#   fig.text(0.02, 0.02, "SYNTHETIC EXAMPLE — 100 μM is NA (omitted).", fontsize=7.0, color="#4B5563")
#   # Include "source_sheet" for multi-sheet .xlsx; value=None is safe for NA cells:
#   bindings = [
#       {"svg_id": "bar_ctrl", "source_file": "examples/synthetic_table.json", "source_row": 1, "source_col": "mean", "value": 100.0, "sd": 3.2},
#       {"svg_id": "bar_x1", "source_file": "materials/data.xlsx", "source_sheet": "Sheet1", "source_row": 2, "source_col": "mean", "value": 84.5, "sd": 4.1},
#       {"svg_id": "bar_na_4", "source_file": "examples/synthetic_table.json", "source_row": 4, "source_col": "mean", "value": None, "sd": None},
#   ]
#   cp.save_clean_svg(fig, out_svg, out_pdf=out_pdf, out_png=out_png, dpi=300,
#       element_bindings=bindings, mapping_out=out_mapping, env_probe_path=work_dir / "env_probe.json")

# Step 3: Execute & run 6-gate QA
python3 /app/output/build_figure.py --input-dir /input --work-dir /app/work --output-dir /app/output --skill-root "$SKILL_ROOT"
python3 "$SKILL_ROOT/scripts/verify_figure.py" --input-dir /input --work-dir /app/work --output-dir /app/output --ledger /app/work/source_ledger.json --meta-json /app/work/result_meta.json --require-italic "Genus species" --write-result
```

## 3. Source-Preserving SVG Edit (Path B)

```bash
# In /app/work/edit_figure.py (label_offset=None preserves original label-to-error-bar gap):
#   tree, root = seg.load_svg(orig_svg)
#   seg.set_text(root, "axis_y_lbl", "Activity (% of control)", mode="smart")
#   seg.update_bar(root, "bar_cmp_x", 52.0, 270.0, 2.0, err_stem="err_x", new_sd=3.8,
#       label_target="lbl_x", label_text="52.0", label_offset=None,
#       source_attrs={"source-file": "examples/synthetic_table.json", "value": "52.0", "sd": "3.8"})
#   seg.save_svg(tree, out_svg)

python3 /app/work/edit_figure.py --input-dir /input --work-dir /app/work --output-dir /app/output --skill-root "$SKILL_ROOT"
python3 "$SKILL_ROOT/scripts/svg_edit_guard.py" verify --orig /input/materials/input.svg --edited /app/output/figure_edited.svg --preserve-ids panel_ref,series_ctrl --source-file synthetic_table.json --diff-out /app/output/edit_diff.json
python3 "$SKILL_ROOT/scripts/chart_primitives.py" render-svg --svg /app/output/figure_edited.svg --pdf /app/output/figure_edited.pdf --png /app/output/figure_edited.png --dpi 300 --env-probe /app/work/env_probe.json
python3 "$SKILL_ROOT/scripts/verify_figure.py" --input-dir /input --work-dir /app/work --output-dir /app/output --ledger /app/work/source_ledger.json --meta-json /app/work/result_meta.json --preserve-orig /input/materials/input.svg --preserve-ids panel_ref,series_ctrl --write-result
```

## 4. Synthetic Self-Test

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s /skills/weekly-skill/tests -v
```
