# Synthetic Minimal Example (Create, Preserve-Edit, and Verify — v1.5)

> **Synthetic Notice**: All values in `examples/synthetic_table.json` are fabricated minimal placeholders solely to illustrate the `source-value-charts` workflow. Never copy synthetic values into real tasks.

## 1. Create-From-Data Workflow

```bash
SKILL_ROOT=/skills/weekly-skill

# Step 1: One-shot contract probe, font check, skeleton result.json, and source extraction
python3 "$SKILL_ROOT/scripts/probe_env.py" --input-dir /input --work-dir /app/work --output-dir /app/output --init-skeleton --extract

# Step 2: Write /app/work/build_figure.py (<= 180 lines) using the 6 chart_primitives helpers:
#   cfg = cp.setup_journal_style(style="nature_double", cjk=False, env_probe_path="/app/work/env_probe.json")
#   cp.apply_axes_style(ax, panel_label="A", title="Synthetic Response", gid="panel_a")
#   cp.draw_rich_text(fig, 0.5, 0.93, [("Genus species", {"italic": True}), (" cohort (", {}), ("n", {"italic": True}), (" = 6)", {})])
#   cp.annotate_stacked_above(ax, x_pos, mean + sd, [f"{mean:.2f}", "**"], halo=True, zorder=6)
#   cp.save_clean_svg(fig, out_svg, out_pdf=out_pdf, out_png=out_png, dpi=300, element_bindings=bindings, mapping_out=out_mapping, env_probe_path="/app/work/env_probe.json")

# Step 3: Write compact /app/work/result_meta.json (<= 1 KB), run build script, then run 6-gate QA
python3 /app/work/build_figure.py --input-dir /input --work-dir /app/work --output-dir /app/output
python3 "$SKILL_ROOT/scripts/verify_figure.py" --input-dir /input --work-dir /app/work --output-dir /app/output --ledger /app/work/source_ledger.json --meta-json /app/work/result_meta.json --write-result
```

## 2. Source-Preserving SVG Edit Workflow

```bash
SKILL_ROOT=/skills/weekly-skill

# Step 1: One-shot probe + extraction (includes canonical SVG layer hashes)
python3 "$SKILL_ROOT/scripts/probe_env.py" --input-dir /input --work-dir /app/work --output-dir /app/output --init-skeleton --extract

# Step 2: Apply surgical DOM edits using svg_edit_guard (load_svg, find_by_id, set_text, update_vertical_bar_and_errorbar, save_svg)
python3 /app/work/edit_figure.py --input-dir /input --work-dir /app/work --output-dir /app/output

# Step 3: Verify bit-for-bit preservation of frozen layers, export PDF/PNG, and run 6-gate QA
python3 "$SKILL_ROOT/scripts/svg_edit_guard.py" verify --orig /input/materials/input_figure.svg --edited /app/output/figure_edited.svg --preserve-ids panel_ref,series_ctrl --source-file revised_table.csv --diff-out /app/output/edit_diff.json
python3 "$SKILL_ROOT/scripts/chart_primitives.py" render-svg --svg /app/output/figure_edited.svg --pdf /app/output/figure_edited.pdf --png /app/output/figure_edited.png --dpi 300 --env-probe /app/work/env_probe.json
python3 "$SKILL_ROOT/scripts/verify_figure.py" --input-dir /input --work-dir /app/work --output-dir /app/output --ledger /app/work/source_ledger.json --meta-json /app/work/result_meta.json --preserve-orig /input/materials/input_figure.svg --preserve-ids panel_ref,series_ctrl --write-result
```
