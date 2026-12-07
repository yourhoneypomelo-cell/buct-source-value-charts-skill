---
name: source-value-charts
description: 科研数据图表生成与源保持式SVG编辑（柱状/水平柱/折线/散点/箱线/小提琴/热图/森林/多面板，双向源数据溯源）。Publication-grade scientific chart generation from CSV/XLSX/JSON/PDF/DOCX/PPTX, clean pure-Matplotlib codegen, source-preserving SVG DOM editing, editable SVG/PDF/PNG/PPTX with cell-level provenance and fast 6-gate QA. Not for statistical test selection, experimental design, or non-data pathway schematics / 不负责统计方法选择、实验设计或非数据通路图。
---

# `source-value-charts` — Traceable Scientific Chart Generation & Editing

## Deterministic Execution Contract (6–10 Steps, Zero-Chromium)

1. **Zero-Peek (HARD BAN — NEVER BREAK)**: **NEVER** `read`/`grep`/`glob`/`ls`/`Get-ChildItem`/`Select-String`/`Get-Content`/`--help` or Python `open()` on **ANY** file under `<SKILL_ROOT>` (`chart_tool.py`, `verify_qa.py`, `svg_edit.py`, `references/`, `examples/`). **NEVER** run `python --version`, package probes, or manual `openpyxl`/`pdfplumber`/`fitz` probes before/after `ingest.py`, and never re-read `env_profile.json` or skeleton `result.json`. Read `<IN>/case.json`, `<IN>/task.md`, `<IN>/artifacts/figure-workorder.json` (if present), and (Path B) `<IN>/materials/<in.svg>`, then run `scripts/ingest.py` as your **VERY FIRST shell call** and write `<WORK>/chart_spec.json` (or `<WORK>/edit_spec.json`) **by Step 3–4**. Open a `<SKILL_ROOT>` file **ONLY** on an actual runtime traceback.
2. **16,384-Token Discipline & 1-Shot Build (HARD BAN on Custom Scripts)**: Each turn caps at `16,384` tokens. **NEVER** hand-write `build_figure*.py`, `proto.py`, `calc_stats.py`, or `make_extracted_table.py` for any of the 8 archetypes (incl. log10 PK `geomean`+`ci95_log`, dual-Y, heatmaps, box/violin, forest, 16:9 PPTX) — ALWAYS write `<WORK>/chart_spec.json` (`40–90` lines) by Step 3–4 and call `chart_tool.py run --verify` (`~2–4s`, zero Chromium; emits `80–185`-line `<OUT>/<script>.py`, SVG/PDF/PNG/PPTX with literal `panel_*`/`legend` groups, `element_mapping.json`, and 6-gate `result.json` with ALL keys auto-filled). For PDF tables, read `work/pdf_pages/page_*.txt`, use `μM` (`U+03BC`, no codepoint audit), write `*table*.json` ALONE in 1 turn, then `chart_spec.json` next turn (<16k cap; included rows + 1-based pages + verbatim `source_quote`, NO `|` pipes; omit excluded cohorts; pass `--forbid-text` and log in `result_meta.json["uncertainty"]`).
3. **Layout Knobs & Escape Hatch**: Leave `margins`/`wspace`/`hspace`/`title_y`/`subtitle_y`/`legend_y` unset on Pass 1 (`chart_tool.py` auto-solves them). **HARD BAN**: **NEVER** spawn `probe*.json`, `inspect_probe*.py`, `final_check*.py`, or tweak `title_y`/`subtitle_y`/`legend_y` after `QA_GREEN`! Tune knobs ONLY when `verify_qa.py` exits `2` with geometry defects. Hand-write scripts ONLY outside all 8 archetypes (polar/broken-axis/inset/editable Office XML), then run `verify_qa.py --write-result`.
4. **Scientific Data Fidelity**:
   - **Zero vs. Missing vs. Absent vs. Qualified**: Plot true `0.0` as numeric `0.0` (`data-value="0.0"`). For `NA`/`NR`/`ND`/blank, never impute `0` or interpolate: pass `null` + `na_labels: {"3": "ND"}` (no duplicate manual `"ND"`/`"NA"` annotation) and disclose in `result_meta.json`. In heatmaps, `0.0` uses color scale, reported missing renders hatched (`///`) with source locators, absent `(row, col)` renders dotted (`...`) without locators, and all-missing rows stay visible. Keep `<LOD`/`>ULOD` bounds (`<0.5`, `>100`) as distinct qualified markers (`v`/`^` + raw text) via `qualifier_col` or inline `"<0.5"`/`">100"`.
   - **Nested Replicates**: For technical replicates of independent samples, set `"sample_col": "SampleID"`, `"agg": "mean"`, `"error": "sd"|"sem"` (`sample_rows` auto-recorded); never pool replicates flat.
   - **Asymmetric Intervals & Schedules**: Pass `"ci_low_col"`/`"ci_high_col"` (or inline `"ci_low"`/`"ci_high"`); one blank bound draws a 1-sided whisker without fabricating the other. Independently sampled lines set `"independent_x": true`; pass `"schedule_file"`, `"schedule_x"`, `"schedule_series"`, `"missing_codes"`, `"missing_source"` for a no-reading track (square = reported missing, circle = planned absence).
   - **Diverging Scales & Typography**: Set `"center": 0.0` with asymmetric `vmin`/`vmax` (`TwoSlopeNorm`). Use `hbar` for long categories (auto-wrapped; unsplit in `element_mapping.json`); legends auto-wrap. Never invent SD/CI/*p*/stars; preserve Unicode `−`/`μM`/`±`, italic `*genes*`/`*species*`/`*n*`/`*p*`/`*r*`/`*R*^{2}`, upright proteins/units, and per-series `sig_labels`.
5. **Verify First & HARD STOP**: **NEVER** call `read_image` before `--verify` / `verify_qa.py --write-result`, and **NEVER** open/inspect `<OUT>/build_*.py`, `element_mapping.json`, `result.json`, `figure*.svg`, or `verify_qa.py` — or run manual clean-dir rehearsals (auto-run by `verify_qa.py`) — after `QA_GREEN`! On exit `2`, fix `defects` + `geometry_details` in `chart_spec.json`/`edit_spec.json` and re-run. On exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`), call `read_image` **ONCE** on the PNG and **STOP IMMEDIATELY (0 more shell/read/grep/edit calls)**! Only re-edit for wrong data or severe overlap/clip (max 1 fix). Use `write`/`edit` (UTF-8 LF, no PowerShell `Set-Content`), read-only `/input`, `/app/work`, `/app/output`.

## Routes & Verbatim 3-Step CLIs

- **Create**: `ingest.py` -> `chart_tool.py run --verify` | **Update**: `chart_tool.py update-cell --rebuild` + `verify_qa.py check-revision` | **SVG Edit**: `ingest.py` -> `svg_edit.py apply-edit` + `verify_qa.py --write-result`.

### Step 1 — Unified Probe & Ingest (**VERY FIRST Shell Call**)

Extracts `case.json`, `figure-workorder.json`, `material.json`/JSON, inline `task.md`/`case.json` tables, CSV/TSV (UTF-16/GB18030/`;`/EU comma), XLSX/XLS/ODS (all sheets + `group_summaries`), DOCX, PPTX (slides/charts/notes), SVG, and PDF (Symbol `μM` + `work/pdf_pages/` OCR):

```bash
python3 "<SKILL_ROOT>/scripts/ingest.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton
```

### Step 2A — Build & 6-Gate Verify (`chart_tool.py run --verify`)

Write `<WORK>/result_meta.json` (ONLY semantic fields: `uncertainty`, `missing_information`, `anomalies_detected`, `change_log`, `preserved_regions`, `excluded_items`; `verify_qa.py --write-result` auto-fills ALL contract keys — `case_id`, `status`, `deliverables`, `sources`, `element_mapping`, `export_checks`, `verification`, `verification_proof`) and `<WORK>/chart_spec.json`, then run:

```bash
python3 "<SKILL_ROOT>/scripts/chart_tool.py" run --spec "<WORK>/chart_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --meta-json "<WORK>/result_meta.json" --verify --require-text "<csv>" --forbid-text "<csv>" --require-italic "<csv>"
```

*(Omit unused `--require-text`/`--forbid-text`/`--require-italic`; `run --verify` auto-passes `source_ledger.json`, `result_meta.json`, and `--pptx`.)*

#### Verbatim `<WORK>/chart_spec.json` Schema (All Keys Verified — Do Not Peek `chart_tool.py`)

- **Top-level**: `case_id`, `preset` (`nature_single`, `nature_double`/`nature`, `science_double`/`science`, `cell_double_col`/`cell`, `lancet_double_col`, `acs_double_col`, `ieee_double_col`, `cns_cn_double`/`cns_cn`, `presentation_16_9`), `width_mm`, `height_mm`, `dpi` (`300`), `cjk`, `palette` (`okabe_ito`/`npg`/`lancet`/`nejm`/`jco`/`aaas`/`viridis` or hex list), `grid` (`[r, c]`) or `layout` (`"1x2"`), `legend` (`"auto"|"top"|"bottom"|"right"|"panel"|"none"`), `sharey`, `title`, `subtitle`, `footnote`, `source_file`, `sheet`, `outputs` (`{"svg", "pdf", "png", "script", "mapping", opt. "pptx"}`), `pptx_meta` (`{"title", "subtitle", "kpis": [...], "caption"}`).
- **Layout knobs**: top-level `margins` (`{"left", "right", "top", "bottom", "wspace", "hspace"}`), `wspace`, `hspace`, `title_y`, `subtitle_y`, `legend_y`, `footnote_y`, `font_scale`; per-panel `grid_box: [r0, r1, c0, c1]`, `tick_rotation`, `tick_fontsize`, `fontsize`, `halo` (`true`), `bbox`, `legend_loc`.
- **8 Panel `type`s** (auto-labeled `A, B, C` when `len > 1`; optional `label`, `id`, `title`, `xlabel`, `ylabel`, `ylabel_right`, `xscale`/`yscale`, `xlim`, `ylim`, `ylim_right`, `grid_x`, `grid_y`, `show_legend`):
  1. **`bar`/`hbar`/`combo`**: `{"type": "hbar", "hatch_map": {"Drug_X": "///"}, "data": {"source_file": "materials/material.json", "sheet": "", "filter": {"panel": "endpoint_cohort"}, "x": "pathway", "y": "value", "group": "series", "sample_col": "SampleID", "err_col": "sd", "ci_low_col": "ci_low", "ci_high_col": "ci_high", "qualifier_col": "qualifier", "agg": "mean|geomean|median", "error": "sd|sem|ci95|ci95_log", "order": [...], "series_order": [...]}}` (or wide `"y_cols"`; or inline `"categories": ["*TP53*", "*BAX*"], "series": [{"name", "values": [1.0, 0.0], "err": [0.1, null], "sig_labels": ["***", ""], "na_labels": {"1": "ND"}, "hatch": "///", "source_file", "source_col", "source_rows"}]`; opt. `stacked`, `normalize_100`, `show_values`, `value_fmt`, `secondary_series`).
  2. **`line`**: `{"type": "line", "x_mode": "continuous"|"categorical", "yscale": "linear|log", "independent_x": true, "error_style": "bars"|"ribbon", "data": {"source_file": "...", "sheet": "...", "filter": {"panel": "timecourse"}, "x": "time_h", "y": "value", "group": "compound", "sample_col": "SampleID", "agg": "mean|geomean|median", "error": "sd|sem|ci95|ci95_log", "schedule_file": "materials/planned_schedule.csv", "schedule_x": "planned_time_h", "schedule_series": "group", "missing_codes": {"ND": "hemolyzed"}, "missing_source": "protocol_notes.txt", "qualifier_col": "qualifier"}}` (or inline `categories`/per-series `x`, `values`, `err`|`ci_low`/`ci_high`, `linestyle`, `step`, `censored`, `na_labels`, `y_axis`).
  3. **`heatmap`**: Long: `{"type": "heatmap", "cmap": "RdBu_r", "vmin": -1.2, "vmax": 3.6, "center": 0.0, "cbar_label": "Log2FC", "annotate": true, "cell_fmt": ".2f", "na_label": "NA", "data": {"source_file": "materials/matrix_long.csv", "x": "Period", "series": "Station", "y": "Log2FC", "order": [...], "column_order": [...]}}` (auto-retains all-NA rows, hatched `reported_missing`, dotted `absent_pair`). Wide: `row_col` + `value_cols`, or inline `matrix` + `row_labels` + `col_labels`.
  4. **`scatter`**: `{"type": "scatter", "fit_ols": true, "data": {"source_file": "...", "filter": {"panel": "panel_b"}, "x": "x_conc_uM", "y": "y_activity_U", "x_err_col": "x_sd", "y_err_col": "y_sd", "group": "stage", "label_col": "gene"}}` (or inline `series: [{"name", "x", "y", "xerr", "yerr", "labels", "marker"}]`; `fit_ols` adds OLS + 95% CI + `r/R²/p/n`; volcano `x_thresh`, `y_thresh`, `point_size`).
  5. **`box`/`violin`**: `categories` + `values` (raw lists or quartile dicts), grouped `series`, OR `data: {"source_file", "x", "y", "group"}`; `show_points: true`.
  6. **`forest`**: `items: [{"label", "estimate", "ci_low", "ci_high", "p", "is_summary"}]` OR `data: {"source_file", "label_col", "estimate_col", "ci_low_col", "ci_high_col", "p_col"}`, `xscale: "log"`, `ref_value: 1.0`.
- **Overlays**: `reflines` (`[{"y": 1.0, "label": "..."}]` / `{"x": 0.0}`), `hbands`/`vbands` (`[{"low", "high", "color", "alpha"}]`), `identity_line`, `sig_brackets` (`[{"x0", "x1", "y", "p"}]`), `annotations` (`[{"x", "y", "text", "ha", "va", "halo": true}]`), `note` (`{"text", "pos": "auto"}`).
- **Update cell (Complete Surgical Flow — NO hand SVG/Playwright or PS `Out-File`)**: `chart_tool.py update-cell --source <f> --row <N> --col <C> --value <V> [--sheet <S>] --spec <WORK/chart_spec.json> --rebuild [--out-stem figure13_revised] --out-record <OUT/update_record.json>`, then `verify_qa.py check-revision --before-svg ... --after-svg ... --before-mapping ... --after-mapping ... --change-record <OUT/update_record.json> --out-json <OUT/revision_check.json>`, then `verify_qa.py --write-result` -> `read_image` ONCE & **STOP**.

### Step 2B — Source-Preserving SVG Edit (`svg_edit.py apply-edit --verify`)

Write `<WORK>/result_meta.json` and `<WORK>/edit_spec.json` (NEVER hand-write a custom SVG editor script):

```json
{"source_svg": "materials/<in.svg>", "out_svg": "<out.svg>", "out_pdf": "<out.pdf>", "out_png": "<out.png>", "edit_diff": "edit_diff.json", "emit_script": "out:<edit.py>", "preserve_ids": ["<frozen_id>"], "allowed_edit_ids": ["<edit_id>"], "ops": [
  {"op": "update_bar", "target": "<id>", "new_value": 12.4, "baseline": 260.0, "px_per_unit": 2.0, "err_target": "<err_id>", "err_sd": 1.1, "label_target": "<lbl_id>", "label_text": "12.4", "label_offset": 6},
  {"op": "update_point", "target": "<id>", "new_x": 160.0, "new_y": 96.4},
  {"op": "update_polyline_vertex", "target": "<id>", "index": 2, "new_x": 160.0, "new_y": 96.4},
  {"op": "set_text", "target": "<id_or_text[3]>", "text": "New *italic* label"},
  {"op": "set_style", "target": "<id>", "style": {"fill": "#0072B2"}},
  {"op": "set_style", "class_name": "cls", "style": {"stroke": "#D55E00"}},
  {"op": "update_heatmap_cell", "target": "<id>", "fill": "#B2182B", "label_text": "3.4"},
  {"op": "update_legend_swatch", "target": "<id>", "fill": "#0072B2"},
  {"op": "set_attr", "target": "<id>", "attrs": {"data-value": "12.4"}},
  {"op": "translate_group", "target": "<id>", "dx": 0, "dy": -8}
]}
```

Run in 1 command (preserves comments/PIs/`viewBox`/CTMs & runs 6-gate `verify_qa.py --write-result`):

```bash
python3 "<SKILL_ROOT>/scripts/svg_edit.py" apply-edit --spec "<WORK>/edit_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --meta "<WORK>/result_meta.json" --verify
```

### Step 3 — Standalone 6-Gate Verify (Custom Scripts / Revisions)

```bash
python3 "<SKILL_ROOT>/scripts/verify_qa.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --write-result
```

Flags: repeatable `--require-text`, `--forbid-text`, `--require-italic`; `--svg`, `--pdf`, `--png`, `--pptx`, `--mapping`, `--edit-diff`, `--script`, `--allow-images`, `--verify-rerender`, `--skip-rerender`, `--preserve-orig`, `--preserve-ids`, `--allowed-edit-ids`, `--browser-qa`. Lookup: `verify_qa.py reverse-lookup --mapping "<OUT>/element_mapping.json" --query "<id_or_cell>"`.

## Bundled Files Manifest

| File | Role |
| --- | --- |
| `SKILL.md` | Skill contract |
| `GITHUB_URL.txt` | Pinned release URL |
| `LICENSE.txt` | MIT License |
| `scripts/ingest.py` | Probe & ingest |
| `scripts/chart_tool.py` | Pure-Matplotlib compiler |
| `scripts/svg_edit.py` | SVG DOM editor |
| `scripts/verify_qa.py` | 6-gate QA verifier |
| `references/journal_styles.json` | 12 presets & palettes |
| `references/chart_patterns.md` | Archetypes & OOD |
| `references/method.md` | QA & zero-Chromium |
| `examples/run_synthetic_example.py` | E2E synthetic demo |
| `tests/test_skill_selftest.py` | 11 standalone tests |
