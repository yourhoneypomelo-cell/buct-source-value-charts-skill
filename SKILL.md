---
name: source-value-charts
description: 科研数据图表生成与源保持式SVG编辑（柱/折线/散点/火山/生存/森林/雨云/ROC/BA/热图/箱线/多面板，双向溯源）。Publication-grade scientific chart generation from CSV/XLSX/JSON/PDF/DOCX/PPTX, dynamic pure-Matplotlib codegen, source-preserving SVG DOM editing, editable SVG/PDF/PNG/PPTX with cell-level provenance and 6-gate QA. Not for statistical test selection, experimental design, or non-data pathway schematics / 不负责统计方法选择、实验设计或非数据通路图。
---

# `source-value-charts` — Traceable Scientific Chart Generation & Editing

## Deterministic Execution Contract (6–10 Steps, Zero-Chromium)

1. **Zero-Peek (HARD BAN — NEVER BREAK)**: **NEVER** `read`/`grep`/`glob`/`ls`/`Get-ChildItem`/`Select-String`/`Get-Content`/`--help` or `open()` on **ANY** `<SKILL_ROOT>` file (`chart_tool.py`, `codegen.py`, `verify_qa.py`, `svg_edit.py`, `references/`, `examples/`). **NEVER** run `python --version`, package probes, or manual `openpyxl`/`pdfplumber`/`fitz` probes, and never re-read `env_profile.json` or skeleton `result.json`. Read `<IN>/case.json`, `<IN>/task.md`, `<IN>/artifacts/figure-workorder.json` (if present), and (Path B) `<IN>/materials/<in.svg>`, then run `scripts/ingest.py` as your **VERY FIRST shell call** and write `<WORK>/chart_spec.json` (or `edit_spec.json`) **by Step 3–4**. Open `<SKILL_ROOT>` **ONLY** on a traceback.
2. **16,384-Token Discipline & 1-Shot Build (HARD BAN on Custom Scripts)**: Cap turns at `16,384` tokens. **NEVER** hand-write `build_figure*.py`/`proto.py`/`calc_stats.py`/`make_extracted_table.py` for the 14 archetypes (`bar`/`hbar`/`combo`/`stacked_100`/`line`/`km`/`heatmap`/`scatter`/`volcano`/`roc`/`bland_altman`/`box`/`violin`/`raincloud`/`forest`, log10 PK `geomean`+`ci95_log`, dual-Y, 3-state heatmaps, `<LOD`/`>ULOD` bounds, `.docx`/`.pptx` tables, 16:9 PPTX) — ALWAYS write `<WORK>/chart_spec.json` (`40–90` L) and run `chart_tool.py run --verify` (`~2–4s`, zero Chromium; emits dynamic `--input-dir` `<OUT>/<script>.py`, SVG/PDF/PNG/PPTX with literal `panel_*`/`legend` groups, `element_mapping.json`, and 6-gate `result.json`). For PDF tables, read `work/pdf_pages/page_*.txt`, use `μM` (`U+03BC`), write `*table*.json` ALONE in 1 turn, then `chart_spec.json` next turn (included rows + 1-based pages + verbatim `source_quote`, NO `|` pipes; **NEVER** put excluded/distractor items in `*table*.json`, pass `--forbid-text`, log exclusions ONLY in `result_meta.json`).
3. **Layout Knobs & Escape Hatch**: Leave `margins`/`wspace`/`hspace`/`title_y`/`subtitle_y`/`legend_y` unset on Pass 1 (`chart_tool.py` auto-solves them). **HARD BAN**: **NEVER** write throwaway `.py`/`.json` helpers (`inspect*`/`check*`/`audit*`/`probe*`/`test*`/`size*`/`scratch*`) — edit `work/chart_spec.json` / `work/edit_spec.json` directly, never tweak after `QA_GREEN`. Tune knobs ONLY on exit `2` geometry defects. Hand-write scripts ONLY outside all 14 archetypes (polar/broken-axis/inset/raw Office XML), then run `verify_qa.py --write-result`.
4. **Scientific Data Fidelity**:
   - **Zero vs. Missing vs. Absent vs. Qualified**: Plot true `0.0` as numeric `0.0` (`data-value="0.0"`). For `NA`/`NR`/`ND`/blank, never impute `0` or interpolate: pass `null` + `na_labels: {"3": "ND"}` (no duplicate manual text) and disclose in `result_meta.json`. Heatmaps color `0.0`, hatch (`///`) reported missing with locators, dot (`...`) absent `(row, col)` without locators, and keep all-NA rows visible. Keep `<LOD`/`>ULOD` bounds (`<0.5`, `>100`) as distinct hollow/qualified markers (`v`/`^` + raw text, excluded from raincloud KDE/box quantiles) via `qualifier_col` or inline `"<0.5"`/`">100"`.
   - **Nested Replicates & Asymmetric Intervals**: Technical replicates use `"sample_col": "SampleID"`, `"agg": "mean"`, `"error": "sd"|"sem"` (`sample_rows` auto-recorded); never pool flat. Pass `"ci_low_col"`/`"ci_high_col"` (or inline `"ci_low"`/`"ci_high"`); one blank bound draws a 1-sided whisker. Independent lines set `"independent_x": true` + `"schedule_file"`, `"schedule_x"`, `"schedule_series"`, `"missing_codes"`, `"missing_source"` (no-reading track: square = missing, circle = planned absence).
   - **Diverging Scales & Typography**: Set `"center": 0.0` with asymmetric `vmin`/`vmax` (`TwoSlopeNorm`). Use `hbar` for long categories (auto-wrapped; unsplit in `element_mapping.json`). Never invent SD/CI/*p*/stars; preserve Unicode `−`/`μM`/`±` (auto `DejaVu Sans` sub/superscripts, zero tofu), italic `*genes*`/`*species*`/`*n*`/`*p*`/`*r*`/`*R*^{2}`, upright proteins/units, and per-series `sig_labels`.
5. **Verify First & HARD STOP**: **NEVER** call `read_image` before `--verify` / `verify_qa.py --write-result`, and **NEVER** run `ls`/`Get-ChildItem`/audit scripts or open `build_*.py`/`element_mapping.json`/`result.json`/`figure*.svg`/`verify_qa.py` — or manual reruns — after `QA_GREEN` (`verified_summary` prints all sizes/layers/sheets/keys). On exit `2`, fix `defects` + `geometry_details` and re-run. On exit `0` (`QA_GREEN_HARD_STOP`), call `read_image` **ONCE** on PNG and **STOP IMMEDIATELY (0 more tool calls)**. Re-edit ONLY for wrong data or severe overlap/clip (max 1 fix; NEVER chase micro-aesthetics). Use `write`/`edit` (UTF-8 LF, no PS `Set-Content`), read-only `/input`, `/app/work`, `/app/output`.

## Routes & Verbatim 3-Step CLIs

- **Create**: `ingest.py` -> `chart_tool.py run --verify` | **Update**: `chart_tool.py update-cell --rebuild` + `verify_qa.py check-revision` | **SVG Edit**: `ingest.py` -> `svg_edit.py apply-edit --verify`.

### Step 1 — Unified Probe & Ingest (**VERY FIRST Shell Call**)

Extracts `case.json`, workorder, JSON/inline tables, CSV/TSV (UTF-16/GB18030/`;`/EU comma), XLSX/XLS/ODS (all sheets+`group_summaries`), DOCX/PPTX tables, SVG (CTMs/CSS/`<defs>`/Beziers/comments/PIs), and PDF (`μM`+`work/pdf_pages/` OCR):

```bash
python3 "<SKILL_ROOT>/scripts/ingest.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton
```

### Step 2A — Build & 6-Gate Verify (`chart_tool.py run --verify`)

Write `<WORK>/result_meta.json` (ONLY semantic fields: `uncertainty`, `missing_information`, `anomalies_detected`, `change_log`, `preserved_regions`, `excluded_items`; `verify_qa.py` auto-fills `case_id`, `status`, `deliverables`, `sources`, `element_mapping`, `export_checks`, `verification`, `verification_proof`) and `<WORK>/chart_spec.json`, then run:

```bash
python3 "<SKILL_ROOT>/scripts/chart_tool.py" run --spec "<WORK>/chart_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --meta-json "<WORK>/result_meta.json" --verify --require-text "<csv>" --forbid-text "<csv>" --require-italic "<csv>"
```

*(Omit unused flags; auto-passes ledger, meta, `--pptx`.)*

#### Verbatim `<WORK>/chart_spec.json` Schema (Do Not Peek `chart_tool.py`/`codegen.py`)

- **Top-level**: `case_id`, `preset` (`nature_single`, `nature_double`/`nature`, `science_double`/`science`, `cell_double_col`/`cell`, `lancet_double_col`, `acs_double_col`, `ieee_double_col`, `cns_cn_double`/`cns_cn`, `presentation_16_9`), `width_mm`, `height_mm`, `dpi` (`300`), `cjk`, `palette` (`okabe_ito`/`npg`/`lancet`/`nejm`/`jco`/`aaas`/`viridis` or hex list), `grid` (`[r, c]`; prefer `[1, 3]` for 3-panel figures) or `layout` (`"1x2"`), `legend` (`"auto"|"top"|"bottom"|"right"|"panel"|"none"`), `sharey`, `title`, `subtitle`, `footnote`, `source_file` (CSV/TSV/XLSX/JSON/DOCX/PPTX), `sheet`, `table_index`/`slide_index`, `outputs` (dict: `{"svg","pdf","png","script","mapping"}`, opt. `pptx`,`table`), `pptx_meta` (`title`, `subtitle`, `kpis`, `caption`).
- **Layout knobs**: `margins` (`left`/`right`/`top`/`bottom`/`wspace`/`hspace`), `wspace`, `hspace`, `title_y`, `subtitle_y`, `legend_y`, `footnote_y`, `font_scale`; per-panel `grid_box`, `tick_rotation`, `tick_fontsize`, `fontsize`, `halo`, `bbox`, `legend_loc`, `series_rename`.
- **14 Panel `type`s** (auto-labeled `A, B, C` when `len > 1`; opt. `label`, `id`, `title`, `xlabel`, `ylabel`, `ylabel_right`, `xscale`/`yscale`, `xlim`, `ylim`, `ylim_right`, `grid_x`, `grid_y`, `show_legend`):
  1. **`bar`/`hbar`/`combo`/`stacked_100`**: `data: {"source_file": "...csv|xlsx|json|docx|pptx", "sheet": "T1|T2|slide1|slide2", "filter": {...}, "x", "y", "group", "sample_col", "err_col", "sig_col", "ci_low_col", "ci_high_col", "qualifier_col", "agg": "mean|geomean|median", "error": "sd|sem|ci95|ci95_log", "order", "series_order", "series_rename"}` (dual-Y wide: `y_cols`+`right_series`; transposed `stacked_100`: omit `x`, set `group`+`x_cols`; or inline `"categories":["*TP53*"],"series":[{"name","values":[1.0,null],"err":[0.1,null],"sig_labels":["***",""],"na_labels":{"1":"ND"},"sd_nr":{"1":"SD NR"},"source_file","source_col","source_rows"}]`; opt. `hatch_map` **only if asked**, `stacked`, `normalize_100`, `show_values`, `value_fmt`, `secondary_series`).
  2. **`line`/`km`**: `line`: `x_mode: "continuous"|"categorical"`, `yscale: "linear|log"`, `independent_x`, `error_style: "bars"|"ribbon"`, `schedule_file`/`schedule_x`/`schedule_series`/`missing_codes`/`missing_source`/`qualifier_col` or inline `series`. `km`: step-post + CI + censored `|` + bottom `ax_rt` (prefer `grid: [1, 2]` with `forest`): `data: {"source_file", "sheet", "time_col", "surv_col", "group", "ci_low_col", "ci_high_col", "n_at_risk_col", "censored_col"}`, `risk_times`, `logrank_p`, `median_os`, `stats_text`.
  3. **`heatmap`**: `cmap: "RdBu_r"`, `vmin`, `vmax`, `center: 0.0`, `cbar_label`, `annotate`, `cell_fmt`, `na_label`, `data: {"source_file", "x", "series", "y", "order", "column_order"}` (retains all-NA rows; hatched missing + locators, dotted absent; or wide `row_col`+`value_cols` / inline `matrix`+`row_labels`+`col_labels`).
  4. **`scatter`/`volcano`**: `scatter`: `fit_ols`, `x_err_col`, `y_err_col`, `label_col`. `volcano`: Up/Down/NS (`fc_col`/`x`, `p_col`/`y`, `fc_thresh`, `p_thresh`, `highlight_genes`, `top_n`, `label_col`), repelled callouts, `_grp_` bulk pts.
  5. **`roc`/`bland_altman`**: `roc`: `[0,1]` curves+identity+live AUC+opt. `show_youden` (`fpr_col`, `tpr_col`, `group`). `bland_altman`: live `(a+b)/2` vs `a-b` (`method_a_col`, `method_b_col`), bias+`±1.96 SD` LoA.
  6. **`box`/`violin`/`raincloud`**: `categories`+`values`, grouped `series`, or `data: {"source_file", "x", "y", "group", "qualifier_col"}`; `show_points`. `raincloud`: half-violin+mini-box+jitter+hollow `<LOD`/`>ULOD` excluded from KDE/box.
  7. **`forest`**: `items` or `data: {"source_file", "label_col", "sublabel_col", "estimate_col", "ci_low_col", "ci_high_col", "weight_col", "p_col", "summary_col"}`, `xscale: "log"`, `ref_value: 1.0`, `heterogeneity`, auto headers (`Subgroup`/`HR (95% CI)`/`Weight (%)`/`*p*`), weights+diamond.
- **Overlays**: `reflines` (`[{"y":1.0,"label":"..."}]`), `hbands`/`vbands` (`[{"low","high","color","alpha"}]`), `identity_line`, `sig_brackets` (`[{"x0","x1","y","p"}]`), `annotations` (`[{"x","y","text","ha","va","halo":true}]`), `note` (`{"text","pos":"auto"}`).
- **Update cell (NO hand SVG/Playwright)**: `chart_tool.py update-cell --source <f> --row <N> --col <C> --value <V> [--sheet <S>] --spec <WORK/chart_spec.json> --rebuild [--out-stem figure13_revised] --out-record <OUT/update_record.json>`, then `verify_qa.py check-revision --before-svg ... --after-svg ... --before-mapping ... --after-mapping ... --change-record <OUT/update_record.json> --out-json <OUT/revision_check.json>`, then `verify_qa.py --write-result` -> `read_image` ONCE & **STOP**.

### Step 2B — Source-Preserving SVG Edit (`svg_edit.py apply-edit --verify`)

Optional CTM/baseline/CSS/Bezier probe: `python3 "<SKILL_ROOT>/scripts/svg_edit.py" inspect --svg "<IN>/materials/<in.svg>"`.
Write `<WORK>/result_meta.json` and `<WORK>/edit_spec.json` (NEVER hand-write SVG editor scripts; use `csv_bindings`/`csv_ref` for dynamic SVG+CSV parity):

```json
{"source_svg": "materials/<in.svg>", "csv_source": "materials/<rev.csv>", "out_svg": "<out.svg>", "out_pdf": "<out.pdf>", "out_png": "<out.png>", "out_manifest": "edit_manifest.json", "emit_script": "out:<edit.py>", "preserve_ids": ["<frozen>"], "allowed_edit_ids": ["<edit>"], "ops": [
  {"op":"update_bar","target":"<id>","group_target":"<grp>","new_value":31.5,"baseline":190.0,"px_per_unit":3.0,"err_target":"<err>","err_sd":2.8,"label_target":"<lbl>","label_offset":6,"csv_ref":{"match_col":"bar_id","match_val":"<id>","val_col":"new_value","sd_col":"new_sd"}},
  {"op":"update_css_class","selector":".bar-drug,.swatch-drug","prop":"fill","value":"#0072B2"}, {"op":"delete_node","target":"old_draft_callout"},
  {"op":"add_rich_text","parent":"panel_a_nested","id":"sig_p_callout","x":92,"y":28,"text":"*p* = 0.004"}, {"op":"move_node","target":"<id>","x":88,"y":81.1},
  {"op":"update_point","target":"<id>","new_x":160.0,"new_y":96.4}, {"op":"update_polyline_vertex","target":"<id>","index":2,"new_x":160.0,"new_y":96.4},
  {"op":"set_text","target":"<id_or_text[3]>","text":"New *italic*"}, {"op":"set_style","target":"<id>","style":{"fill":"#0072B2"}},
  {"op":"update_heatmap_cell","target":"<id>","fill":"#B2182B","label_text":"3.4"}, {"op":"update_legend_swatch","target":"<id>","fill":"#0072B2"},
  {"op":"set_attr","target":"<id>","attrs":{"data-value":"31.5"}}, {"op":"translate_group","target":"<id>","dx":0,"dy":-8}, {"op":"expect","target":"<id>","text_contains":"31.5"}
]}
```

Run (preserves comments/PIs/`<defs>`/Beziers/`viewBox`/CTMs + 6-gate QA; freeze-safe `update_css_class`):

```bash
python3 "<SKILL_ROOT>/scripts/svg_edit.py" apply-edit --spec "<WORK>/edit_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --meta "<WORK>/result_meta.json" --verify
```

### Step 3 — Standalone Verify (Custom Scripts / Revisions)

```bash
python3 "<SKILL_ROOT>/scripts/verify_qa.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --write-result
```

Flags: `--require-text`, `--forbid-text`, `--require-italic`, `--svg`/`--pdf`/`--png`/`--pptx`/`--mapping`/`--edit-diff`/`--script`, `--allow-images`, `--verify-rerender`/`--skip-rerender`, `--preserve-orig`/`--preserve-ids`/`--allowed-edit-ids`, `--browser-qa`. Lookup: `verify_qa.py reverse-lookup --mapping "<OUT>/element_mapping.json" --query "<id_or_cell>"`.

## Bundled Files Manifest

| File | Role |
| --- | --- |
| `SKILL.md` | Contract |
| `GITHUB_URL.txt` | Release URL |
| `LICENSE.txt` | MIT |
| `scripts/ingest.py` | Ingest |
| `scripts/chart_tool.py` | Compiler |
| `scripts/codegen.py` | Codegen |
| `scripts/svg_edit.py` | SVG edit |
| `scripts/verify_qa.py` | 6-gate QA |
| `references/journal_styles.json` | Styles |
| `references/chart_patterns.md` | Patterns |
| `references/method.md` | Method |
| `examples/run_synthetic_example.py` | Demo |
| `tests/test_skill_selftest.py` | Selftest |
