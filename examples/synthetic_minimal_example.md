# Synthetic Minimal Example (Create, Preserve-Edit, and Verify — v2.0)

> **Synthetic Notice**: Values in `examples/synthetic_table.json` (`Control`/`Compound_X`) are fabricated placeholders for workflow illustration only; never copy into real tasks.

## 1. Create-From-Data Workflow (Path A)

```bash
SKILL_ROOT=/skills/weekly-skill

# Step 1: One-shot probe, font check, skeleton result.json & source extraction
python3 "$SKILL_ROOT/scripts/probe_env.py" --input-dir /input --work-dir /app/work --output-dir /app/output --init-skeleton --extract

# Step 2: Write /app/output/build_figure.py directly (<= 160 lines; clean-dir safe, no probe*.py):
#   # Read raw input_dir/"materials/..." for CSV/XLSX/JSON; for PDF/DOCX/PPTX fallback:
#   # lp = work_dir / "source_ledger.json"; ledger = json.loads(lp.read_text("utf-8")) if lp.is_file() else extract_source.extract_all(input_dir)
#   cfg = cp.setup_journal_style(style="nature_double", cjk=False, env_probe_path=work_dir / "env_probe.json")
#   cp.apply_axes_style(ax, panel_label="A", title="Synthetic Response", gid="panel_a")
#   bars = ax.bar([0, 1], [100.0, 84.5], yerr=[3.2, 4.1], capsize=3, color=cfg["palette"][:2])
#   bars[0].set_gid("bar_ctrl")
#   cp.draw_rich_text(fig, 0.5, 0.94, [("Genus species", {"italic": True}), (" cohort (", {}), ("n", {"italic": True}), (" = 3)", {})])
#   cp.annotate_stacked_above(ax, 1, 88.6, ["84.5", "*"], halo=True, zorder=6)
#   # save_clean_svg() writes bidirectional element_mapping.json, unrasterizes colorbars & routes log/⁻:
#   cp.save_clean_svg(fig, out_svg, out_pdf=out_pdf, out_png=out_png, dpi=300,
#       element_bindings=[{"svg_id": "bar_ctrl", "source_file": "examples/synthetic_table.json", "source_row": 1, "source_col": "mean", "value": 100.0, "sd": 3.2}],
#       mapping_out=out_mapping, env_probe_path=work_dir / "env_probe.json")
#   # Emit work_dir / "result_meta.json" (<= 1 KB) at script end.

# Step 3: Run build script and 6-gate QA + Tier-B reconciler
python3 /app/output/build_figure.py --input-dir /input --work-dir /app/work --output-dir /app/output --skill-root "$SKILL_ROOT"
python3 "$SKILL_ROOT/scripts/verify_figure.py" --input-dir /input --work-dir /app/work --output-dir /app/output --ledger /app/work/source_ledger.json --meta-json /app/work/result_meta.json --require-italic "Genus species" --write-result
```

## 2. Source-Preserving SVG Edit Workflow (Path B — `svg_edit_guard.py` v2)

```bash
SKILL_ROOT=/skills/weekly-skill

# Step 1: One-shot probe + extraction (CTM-safe SVG layer hashes)
python3 "$SKILL_ROOT/scripts/probe_env.py" --input-dir /input --work-dir /app/work --output-dir /app/output --init-skeleton --extract

# Step 2: Write /app/work/edit_figure.py (<= 160 lines, svg_edit_guard v2):
#   tree, root = seg.load_svg(orig_svg)
#   seg.set_text(root, "axis_y_lbl", "Activity (% of control)", mode="smart")
#   seg.set_text(root, "title_rich", "Compound_X", mode="smart", span_index=1)
#   seg.update_bar(root, "bar_cmp_x", 52.0, 270.0, 2.0, orientation="vertical", coord_space="local",
#       err_stem="err_stem_x", err_top="err_top_x", err_bot="err_bot_x", new_sd=3.8,
#       label_target="lbl_cmp_x", label_text="52.0", label_offset=8.0,
#       style_updates={"fill": "#0072B2"},
#       source_attrs={"source-file": "examples/synthetic_table.json", "value": "52.0", "sd": "3.8"})
#   seg.save_svg(tree, out_svg)

# Step 3: Run edit script, verify preservation, render PDF/PNG & run 6-gate QA
python3 /app/work/edit_figure.py --input-dir /input --work-dir /app/work --output-dir /app/output --skill-root "$SKILL_ROOT"
python3 "$SKILL_ROOT/scripts/svg_edit_guard.py" verify --orig /input/materials/input_figure.svg --edited /app/output/figure_edited.svg --preserve-ids panel_ref,series_ctrl --source-file synthetic_table.json --diff-out /app/output/edit_diff.json
python3 "$SKILL_ROOT/scripts/chart_primitives.py" render-svg --svg /app/output/figure_edited.svg --pdf /app/output/figure_edited.pdf --png /app/output/figure_edited.png --dpi 300 --env-probe /app/work/env_probe.json
python3 "$SKILL_ROOT/scripts/verify_figure.py" --input-dir /input --work-dir /app/work --output-dir /app/output --ledger /app/work/source_ledger.json --meta-json /app/work/result_meta.json --preserve-orig /input/materials/input_figure.svg --preserve-ids panel_ref,series_ctrl --write-result
```
