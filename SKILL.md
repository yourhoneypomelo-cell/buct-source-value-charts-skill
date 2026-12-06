---
name: source-value-charts
description: 科研数据图表生成与源保持式SVG编辑（柱状/折线/散点/箱线/小提琴/热图/火山/森林/多面板，双向源数据映射）。Publication-grade scientific chart generation, CSV/XLSX/PDF/DOCX/PPTX extraction, journal styling, declarative Matplotlib compiler, source-preserving SVG DOM editing, editable SVG/PDF/PNG/PPTX with bidirectional provenance and 6-gate QA. Not for statistical method selection, experimental design, or non-data pathway/apparatus schematics / 不负责统计方法选择、实验设计或非数据通路图。
---

# `source-value-charts` — Scientific Chart Generation & Editing

## Deterministic Execution Contract (Target: 6–12 Steps)

1. **Zero-Peek (HARD BAN — NEVER BREAK)**: **NEVER** `read`/`grep`/`glob`/`ls`/`Select-String`/`Get-Content`/`inspect`/`--help` or Python `open()`/`inspect.getsource()` on **ANY** file under `SKILL_ROOT` — **NOT** `scripts/chart_tool.py`, **NOT** `scripts/verify_qa.py`, **NOT** `scripts/svg_edit.py`, **NOT** `references/method.md`, **NOT** `examples/`. Never write `_peek.py`/`probe*.py`/`peek_pdf.py`, never run `openpyxl`/`fitz`/`pdfplumber`/`TTFont`/`scipy`/`python --version` probes before or after `ingest.py`, never re-read `env_profile.json` or skeleton `result.json`, and never `pip install`. Your VERY FIRST shell call after reading `case.json`/`task.md` MUST be `scripts/ingest.py`, and you MUST write `<WORK>/chart_spec.json` (or `<WORK>/edit_spec.json`) **by Step 3–4**! Open a `SKILL_ROOT` file **ONLY** on an actual runtime traceback.
2. **16,384-Token Hard Stop & 1-Shot Build**: Each turn (`thinking` + tool call) aborts at `16,384` tokens (`reason: max-tokens`). Do **NOT** compute manual Matplotlib `subplots_adjust`/pixel margins or hand-author 200-line plotting scripts when `chart_tool.py` covers the archetype — emit a concise **40–90 line `<WORK>/chart_spec.json`** (`chart_tool.py` solves 3-pass layout, emits a clean zero-dep standalone `<OUT>/<script>.py` that regenerates SVG/PDF/PNG AND any requested 16:9 PPTX deterministically, exports `element_mapping.json`, and runs 6-gate `verify_qa.py --write-result` in ONE command!). When a PDF task requires `*table*.json`, write `*table*.json` directly in one short step copying ONLY included target rows/page numbers verbatim from `ingest.py` stdout / `work/source_ledger.json` (NEVER write a separate `fitz` parser, NEVER add `excluded_rows`/`excluded_tables`/`pilot` keys or quote excluded species/cell lines/numbers inside `*table*.json`, and ALWAYS pass excluded species/cell-line/pilot tokens in `--forbid-text`!). Log brief exclusion notes ONLY in `result_meta.json["uncertainty"]`.
3. **Isolation & Portable Commands**: `/input` read-only; caches in `/app/work`; deliverables + receipts in `/app/output`. Standalone quoted `python3` commands (no `&&`/`<<'EOF'`/`<<'PY'`), literal `/skills/weekly-skill`, UTF-8 LF. Always edit JSON/py files with `write`/`edit` tools (NEVER PowerShell `Get-Content`/`Set-Content`, which corrupts UTF-8 `μ`/`±`/`−` into mojibake!).
4. **Zero Imputation & True Zero**: For `NA`/`NR`/`ND`/blank cells, never impute `0` or interpolate: pass `null` + `na_labels: {"4": "ND"}` (NEVER add a separate manual `"ND"`/`"NA"` annotation on top of a `null` bar!), leave gaps, disclose in `result_meta.json["missing_information"]`/`["uncertainty"]`. For **true `0.0`**, pass numeric `0.0` (retains bar + `data-value="0.0"` + `"0.00"` label; pass `err: null` if `sd == 0`). Never invent unstated SD/CI/*p*/stars.
5. **Typography & Visual Polish**: Editable `<text>` (`svg.fonttype="none"`), embedded PDF fonts, `300 DPI` RGB PNG, Unicode minus `−`, Unicode `μM`/`±` from Turn 1 (never ASCII `uM`/`+/-`). Wrap italic/bold/sub/sup markup (`*Homo sapiens*`, `*n* = 8`, `*p* < 0.001`, `*R*^{2}`, `CO_{2}`, `H^{2+}`) directly in `title`/`subtitle`/`footnote`/`note`/annotations/brackets (significance stars `*p < 0.05, **p < 0.01, ***p < 0.001` are auto-protected!). For italic HGNC gene axis ticks, wrap individual category labels as `"*TP53*"`, `"*CDKN1A*"`, `"*BAX*"`, `"*BCL2*"` (proteins/units stay upright!). Use `sig_brackets` instead of guessing manual `x` star offsets inside grouped bars; `fit_ols: true` automatically places the `Pearson r / R² / p / n` stats box in the empty quadrant! Negative controls auto-color `#64748B` (positive controls protected); `U+2070..209F` auto-routed to `DejaVu Sans`.
6. **Verify First, Never Edit Emitted `build_*.py`, & HARD STOP**: **NEVER** call `read_image` before `verify_qa.py --write-result` (or `chart_tool.py run --verify`), and **NEVER** open, read, or hand-edit `<OUT>/build_*.py` after `chart_tool.py run`! On exit `2`, fix `defects_by_gate` + `browser_details` ONLY in `<WORK>/chart_spec.json` (or `<WORK>/edit_spec.json`) and re-run `chart_tool.py run --verify`. On exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`), trust `verified_summary`, call `read_image` **ONCE** on the rendered PNG, and **STOP IMMEDIATELY and write your final reply (0 more shell/read/write/grep calls!)** — NEVER write `check_svg.py`/`inspect_*.py`/`svg_ids.py`, NEVER run `grep`/`Select-String`/`pypdf`/`Get-ChildItem`, NEVER hand-edit `result.json` or re-read `.pptx`/`.svg` afterward! Re-edit `chart_spec.json` ONLY for wrong data, severe overlap/clip, or broken preservation (max 1 visual fix cycle).

## Case Router, Rubric & Failure Matrix *(Out of scope: stat-test selection, exp. design, pathway schematics)*

- **Routes**: **Create** (CSV/XLSX/PDF/DOCX/PPTX/JSON -> Path A: `chart_tool.py run --spec ... --verify` -> SVG/PDF/PNG/opt. 16:9 PPTX + `element_mapping.json` + standalone `<OUT>/<script>.py`) | **Update** (`chart_tool.py update-cell` + `verify_qa.py check-revision`) | **SVG edit** (Path B: `svg_edit.py apply-edit` + `verify_qa.py`).
- **Custom Matplotlib Escape Hatch**: ONLY if a task demands a geometry outside all 8 archetypes (e.g., polar/radar/Sankey/3D/bespoke inset), write a concise pure-Matplotlib `<OUT>/<script>.py` directly (`svg.fonttype="none"`, `pdf.fonttype=42`, `gid` per mark, `element_mapping.json`) and run `verify_qa.py --write-result`.

| Rubric (Wt) | 6-Checkpoint Gate | Exception -> Action |
| --- | --- | --- |
| **Effect (40)** | 1. Entities/italics/units; 2. Spatial/0 clip | Missing file/col -> `partial`/`blocked` in `uncertainty` |
| **Use Gain (25)** | 3. Zero bars, matched axes, raw `NA` vs `0.0` | `NA`/`NR`/blank -> `null`/`na_labels`; true `0.0` -> `0.0` |
| **Innovation (15)** | 4. Legend/swatches, error def, *n* | Symbol `μM` vs `mM` -> trust `ingest.py` (`mM` preserved) |
| **Reliability (10)** | 5. Editable `<text>` SVG + mapping/CTM | Unstated SD/*p* -> omit err/stars; Path B overflow -> disclose |
| **Ecosystem (10+5)** | 6. Vector PDF, 300-DPI PNG, det. PPTX | Linux CFF `.ttc` / `.xls` -> auto `addfont`+Chromium / `soffice` |

## `--meta-json` & 6-Gate QA Contract

- **`<WORK>/result_meta.json`**: write ONLY semantic metadata (`uncertainty`, `missing_information`, `anomalies_detected`, `change_log`, `preserved_regions`, `excluded_items`, any case-specific keys); **`verify_qa.py --write-result` AUTOMATICALLY fills** `case_id`, `status`, `case_status`, `parse_status`, `deliverables`, `exported_files`, `sources`, `source_records`, `editable_source`, `element_mapping`, `element_mapping_path`, `extracted_table_path`, `edit_diff_path`, `export_checks`, `verification`, `verification_proof` (`six_checkpoints`), `change_log`, and `missing_information`/`anomalies_detected` (from `na_cells` when unset). **Never peek `verify_qa.py` to check schema keys.**
- **6-Gate QA** *(Tier-B never flips `case_status`)*: **Gate 1 Contract** | **Gate 2 SVG DOM** (XML, `viewBox`, `<g id>`, `<text>`, `0` `U+FFFD`/`\mathdefault`/`<image>`, `TTFont`, text/italic, CTM SHA-256/`allowed_edit_ids`) | **Gate 3 PDF** (pages, embedded fonts, CJK `>=50%`, `width_mm`) | **Gate 4 PNG/PPTX** (RGB `>=300 DPI`, `word_wrap`, pinned ZIP) | **Gate 5 Chromium** (2D OBB/SAT overlaps, line cuts, `<5.5 pt`, clip, `.notdef`; prints `browser_details` on fail) | **Gate 6 Script/Recon** (`ast.parse`, 0 skill imports, 0 host paths, clean-dir rerender w/ `FONTCONFIG_FILE`, Tier-B `Decimal` L1 + OLS L2 + WCAG).

## 3-Step Workflow & Verbatim CLIs

### Step 1 — Unified Probe & Ingest (**VERY FIRST Shell Call**)

Read `<IN>/case.json`, `<IN>/task.md`, and (Path B) `<IN>/materials/<in.svg>`, then run `ingest.py` once (prints `<= 6 KB` compact stdout w/ contract, packages, CJK routing, full small tables, `>50`-row XLSX `group_summaries` incl. `geomean`/`ci95_log`, stitched PDF tables, Symbol `μM` fix, and scanned + hybrid embedded-image `tesseract` OCR):

```bash
python3 "<SKILL_ROOT>/scripts/ingest.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton
```

Writes `<WORK>/env_profile.json`, `<WORK>/source_ledger.json`, `<WORK>/output_contract.snapshot.json`, skeleton `<OUT>/result.json`.

### Step 2A — Declarative Chart Build + 6-Gate Verify (`chart_tool.py run --verify`)

Write `<WORK>/result_meta.json` (change_log, uncertainty, missing_information/anomalies_detected) and `<WORK>/chart_spec.json`, then run ONE command:

```bash
python3 "<SKILL_ROOT>/scripts/chart_tool.py" run --spec "<WORK>/chart_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --meta-json "<WORK>/result_meta.json" --verify --require-text "<csv>" --forbid-text "<csv>" --require-italic "<csv>"
```

*(Omit `--require-text`/`--forbid-text`/`--require-italic` or pass empty string if unused. `chart_tool.py run --verify` automatically forwards `work/source_ledger.json`, `work/result_meta.json`, and `--pptx` to `verify_qa.py --write-result`.)*

#### Verbatim `<WORK>/chart_spec.json` Schema

Top-level keys:
- `case_id`, `preset` (`nature_single`, `nature_double`/`nature`, `science_double`/`science`, `cell_double_col`/`cell`, `lancet_double_col`, `acs_double_col`, `ieee_double_col`, `cns_cn_double`/`cns_cn`, `presentation_16_9`), `width_mm`, `height_mm`, `dpi` (`300`), `cjk` (auto-detected if CJK present), `palette` (`okabe_ito`/`npg`/`lancet`/`nejm`/`jco`/`aaas`/`viridis` or hex list).
- `grid`: `[rows, cols]` or `layout` (`"1x2"`, `"2x2"`, `"1x3"`) or per-panel `grid_box: [r0, r1, c0, c1]`; `legend`: `"auto"` | `"top"` | `"shared"` | `"panel"` | `"none"`.
- `title`, `subtitle`, `footnote` (support `*italic*`, `**bold**`, `_{sub}`, `^{sup}`).
- `source_file`, `sheet` (optional default source inherited by panels).
- `outputs`: `{"svg": "figure.svg", "pdf": "figure.pdf", "png": "figure.png", "script": "build_figure.py", "mapping": "element_mapping.json", "pptx": "figure.pptx"}` (match `case.json` `required_files` exactly; omit `"pptx"` unless requested!).
- `pptx_meta` (only if `pptx` requested): `{"title": "<distinct slide headline>", "subtitle": "...", "kpis": ["k1", "k2", "k3"], "caption": "Source: ..."}`.
- `panels`: list of panel dicts (auto-labeled `A`, `B`, `C` when `len > 1`, or explicit `label`, `id`, `title`, `xlabel`, `ylabel`, `ylabel_right`, `xscale`/`yscale` (`"linear"`|`"log"`), `xlim`, `ylim`, `ylim_right`, `grid_x`, `grid_y`, `show_legend`).

All 8 panel `type` schemas:
1. **`bar` / `hbar` / `combo`**:
   - Inline: `"categories": ["*TP53*", "*CDKN1A*", "*BAX*", "*BCL2*"]`, `"series": [{"name": "Control", "values": [1.0, 1.0, 1.0, 1.0], "err": [0.1, 0.1, 0.1, 0.1], "source_file": "...", "source_col": "...", "source_rows": [2,3,4,5]}, {"name": "Dox 2.0 μM", "values": [4.82, 8.64, 0.0, null], "err": [0.42, 0.72, null, null], "sig_labels": ["***", "***", "", ""], "na_labels": {"3": "NA"}, "hatch": "//"}]` (use `sig_labels` per series to auto-center stars right above each grouped bar's error cap — NEVER guess manual `x` offsets in `annotations`!). Optional `stacked: true`, `normalize_100: true`, `show_values: true`, `value_fmt: ".2f"`, `secondary_series: [{"name": "...", "values": [...], "y_axis": "right"}]`.
   - Or table-bound: `"data": {"source_file": "materials/d.csv", "sheet": "...", "filter": {"col": "val"}, "x": "group_col", "y": "val_col", "group": "series_col", "err_col": "sd_col", "ci_low_col": "...", "ci_high_col": "...", "agg": "mean|geomean|median", "error": "sd|sem|ci95|ci95_log", "order": [...], "series_order": [...]}` (or wide `"y_cols": ["c1", "c2"]`).
2. **`line`** (continuous/categorical/log/KM/dual-Y):
   - Inline: `"x_mode": "categorical"|"continuous"`, `"categories": ["0", "1", "10", "100"]` (or per-series `"x": [0.25, 0.5, ...]`), `"series": [{"name": "...", "values": [...], "err": [...] | "ci_low": [...], "ci_high": [...], "linestyle": "-", "step": false, "censored": [[t, y]], "y_axis": "left"|"right"}]`, `"error_style": "bars"|"ribbon"`.
   - Or table-bound `data: {...}` (supports `agg: "geomean"`, `error: "ci95_log"` for PK cohorts!).
3. **`heatmap`** (unrasterized vector cells + auto WCAG text + colorbar + NA hatch):
   - Table-bound: `"data": {"source_file": "materials/data.xlsx", "sheet": "Matrix", "row_col": "pathway", "value_cols": ["C1",...]}`, `"cmap": "RdBu_r"`, `"vmin": -2.5`, `"vmax": 2.5`, `"center": 0.0`, `"cbar_label": "Z-score"`, `"annotate": true`, `"cell_fmt": ".2f"`, `"na_label": "NA"`.
   - Or inline: `"matrix": [[-1.85, null, ...], ...]`, `"row_labels": [...]`, `"col_labels": [...]`, `"source_rows": [...]`.
4. **`scatter`** (grouped scatter / OLS regression / volcano):
   - Table-bound: `"data": {"source_file": "...", "sheet": "...", "x": "x_col", "y": "y_col", "group": "stage_col", "label_col": "..."}`, `"fit_ols": true` (auto-computes slope, intercept, `R^2`, `r`, `p`, 95% CI band, and adds `OLS (R² = ...)` legend!), optional volcano `"x_thresh": 1.0`, `"y_thresh": 1.3`, `"point_size": 24`.
   - Or inline: `"series": [{"name": "Stage I", "x": [...], "y": [...], "labels": [...], "marker": "o"}]`.
5. **`box` / `violin`** (raw replicates or precomputed quartiles + jittered points):
   - Inline single-series: `"categories": ["Sham", "Model", "Low", "High"]`, `"values": [[14.2, 15.1, ...], ...]` (or quartile dicts `[{"med": 15.0, "q1": 14.1, "q3": 15.8, "whislo": 13.5, "whishi": 16.4}, ...]`), `"show_points": true`.
   - Or grouped `series: [...]` or table-bound `data: {"source_file": "...", "x": "group", "y": "val", "group": "hue"}`.
6. **`forest`**:
   - Inline: `"items": [{"label": "Subgroup A", "estimate": 0.72, "ci_low": 0.55, "ci_high": 0.94, "p": 0.014, "is_summary": false}]`, `"xscale": "log"`, `"ref_value": 1.0`, `"value_fmt": ".2f"`.
   - Or table-bound `data: {"source_file": "...", "label_col": "...", "estimate_col": "...", "ci_low_col": "...", "ci_high_col": "...", "p_col": "..."}`.

Panel overlays (any panel):
- `"reflines": [{"y": 1.0, "color": "#94A3B8", "linestyle": "--"}]` (or `"x": 0.0`), `"hbands": [{"low": 0, "high": 1, "color": "#F1F5F9", "alpha": 0.5}]`, `"vbands": [...]`, `"identity_line": true`.
- `"sig_brackets": [{"x0": 0, "x1": 1, "y": 5.4, "p": 0.0004}]` (or `"label": "***"`).
- `"annotations": [{"x": 2.0, "y": 0.5, "text": "SD NR", "ha": "center", "va": "bottom"}]`.
- `"note": {"text": "Slope = 1.83\nR² = 0.977, n = 24", "pos": "auto"}` (auto-picks emptiest quadrant!).

*Single-cell update*: `chart_tool.py update-cell --source <f> --row <N> --col <C> --value <V> [--sheet <S>] --spec <WORK/chart_spec.json> --rebuild --out-record <OUT/update_record.json>`; verify via `verify_qa.py check-revision --before-svg ... --after-svg ... --before-mapping ... --after-mapping ... --change-record <OUT/update_record.json>`.

### Step 2B — Declarative Source-Preserving SVG Edit (`svg_edit.py apply-edit`)

Write `<WORK>/result_meta.json` and `<WORK>/edit_spec.json`, run `svg_edit.py apply-edit`, then `verify_qa.py --write-result` (preserves XML comments/PIs/`viewBox`/ancestor CTMs; renders PDF+PNG; writes host-path-free `edit_diff.json` + clean `edit_figure.py` to `<OUT>` if required):

```json
{"source_svg":"materials/input.svg","out_svg":"figure_edited.svg","out_pdf":"figure_edited.pdf","out_png":"figure_edited.png","dpi":300,
 "preserve_ids":["panel_ref"],"allowed_edit_ids":["bar_t1","err_t1","lbl_t1"],"edit_diff":"edit_diff.json","emit_script":"edit_figure.py",
 "ops":[{"op":"update_bar","target":"bar_t1","new_value":28.5,"baseline":270.0,"px_per_unit":5.0,"orientation":"v","err_target":"err_t1","new_sd":1.9,"label_target":"lbl_t1","label_text":"28.5"},
        {"op":"set_style","target":"bar_t1","props":{"fill":"#D55E00"}}]}
```
*(In `set_style`, edit inline style via `"target": "id"`, or edit `<style>` CSS via `"class_name": "cls"` / `"css_selector": ".cls"` without touching `preserve_ids`.)*

9 ops (positional selectors `text[3]` supported): `update_bar` (`new_value`, `baseline`, `px_per_unit`, `orientation`, `err_target`, `new_sd`/`err_sd`/`err_low`/`err_high`, `label_target`, `label_text`, `label_offset`), `update_point` (`x`/`new_x`, `y`/`new_y`, `radius`/`r`), `update_polyline_vertex` (`index`, `x`/`new_x`, `y`/`new_y`), `update_heatmap_cell` (`fill`/`color`, `label_target`, `label_text`, `auto_contrast`), `update_legend_swatch` (`fill`, `stroke`, `label_target`, `label_text`), `set_text` (`new_text`, `span_index`), `set_style` (`props`, opt. `class_name`/`css_selector`), `set_attr` (`attrs` or `attr`+`value`), `translate_group` (`dx`, `dy`, `mode`).

```bash
python3 "<SKILL_ROOT>/scripts/svg_edit.py" apply-edit --spec "<WORK>/edit_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --meta "<WORK>/result_meta.json"
python3 "<SKILL_ROOT>/scripts/verify_qa.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --preserve-orig "<IN>/materials/<in.svg>" --preserve-ids "<csv>" --allowed-edit-ids "<csv>" --write-result
```

### Step 3 — Standalone 6-Gate Verify (Only if not run via `chart_tool.py run --verify`)

```bash
python3 "<SKILL_ROOT>/scripts/verify_qa.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --write-result
```

Flags: repeatable `--require-text`, `--forbid-text`, `--require-italic` (safe if empty); `--svg`, `--pdf`, `--png`, `--pptx`, `--mapping`, `--edit-diff`, `--script`, `--allow-images`, `--verify-rerender`, `--skip-rerender`, `--preserve-orig`, `--preserve-ids`, `--allowed-edit-ids`, `--skip-browser`. Lookup: `verify_qa.py reverse-lookup --mapping "<OUT>/element_mapping.json" --query "<id_or_cell>"`.

## Publication Standards & Scientific Ethics

- **Integrity**: Never fabricate values, SD/CI, sample sizes, or *p*-values; never smooth missing cells; keep excluded cohorts out of extracted table JSONs and figures; report `partial`/`blocked` honestly if source files fail.
- **Clarity & Accessibility**: Prefer vector SVG/PDF + 300-DPI RGB PNG; colorblind-safe Okabe-Ito/NPG/diverging `RdBu_r`; WCAG AA `>= 4.5:1` contrast; Unicode minus `−`; upright units (`μM`, `ng/mL`) and proteins, italicized genes (`*TP53*`) and species (`*Homo sapiens*`).
- **Reproducibility**: Emit clean standalone zero-dep pure-Matplotlib scripts with `SOURCE_DATE_EPOCH=946684800`, pinned ZIP timestamps, deterministic RNG seeds, and bidirectional `element_mapping.json`.

## Bundled Files Manifest

| File | Role |
| --- | --- |
| `SKILL.md` | Harbor Skill contract (`source-value-charts`), router, rubric, and verbatim CLIs |
| `GITHUB_URL.txt` | Pinned public GitHub release URL (`tree/v3.2.0`) and root `SKILL.md` pointer |
| `LICENSE.txt` | MIT License |
| `scripts/ingest.py` | Unified env/font probe, lossless multi-format ingestion, compact stdout, skeleton `result.json` |
| `scripts/chart_tool.py` | Declarative 8-archetype partial-evaluation Matplotlib compiler (`run --verify`, `update-cell`, `render-svg`, `build-pptx`) |
| `scripts/svg_edit.py` | Declarative source-preserving SVG DOM editor (`apply-edit`, `inspect`, `snapshot`, `verify`) |
| `scripts/verify_qa.py` | Independent 6-gate Tier-A/B QA verifier (`verify`, `check-revision`, `reverse-lookup`) |
| `references/journal_styles.json` | 12 journal presets, colorblind-safe palettes, semantic tokens, font priority stacks |
| `references/chart_patterns.md` | Archetype selection guide, layout/typography heuristics, and provenance conventions |
| `references/method.md` | Methodology reference for data fidelity, zero-vs-NA handling, and multi-format QA |
| `examples/run_synthetic_example.py` | End-to-end synthetic multi-panel build and 6-gate verification example |
| `tests/test_skill_selftest.py` | 10-case standalone unit & E2E self-test suite |
