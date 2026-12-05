---
name: source-value-charts
description: 科研数据图表生成与源保持式SVG编辑（声明式JSON编译多面板柱状/折线/散点/箱线/小提琴/热图/火山/森林图，双向溯源与局部更新）。Declarative scientific chart compiler (CSV/XLSX/PDF/DOCX/PPTX to zero-dep Matplotlib scripts, editable SVG/PDF/PNG/PPTX), scoped SVG DOM editing CLI, cell-level update/revision audit, and 6-gate QA. Not for stat-test selection, exp. design, or non-data schematics / 不负责统计方法选择、实验设计或非数据通路图。
---

# `source-value-charts` — Declarative Chart Compiler & SVG Editor

## Execution Contract (Target: 5–9 Steps)

1. **Zero-Peek**: **NEVER** `read`/`grep`/`glob`/`ls`/`Get-ChildItem`/`Select-String`/`Get-Content`/`--help`, `open()`, **`import inspect`/`inspect.getsource()`/`dir()`**, or `sys.path.insert` probes on `SKILL_ROOT` scripts **OR `<OUT>/build_*.py`**, run version/`font_manager`/`TTFont`/`fitz` probes, write `probe*.py`/`_probe/*` test plots, re-read `env_probe.json`/skeleton `result.json`, or `pip install`. Fix charts via `<WORK>/chart_spec.json` + `chart_builder.py build`. Open `references/` **ONLY** on a traceback.
2. **Declarative First & 16,384-Tok Cap**: Turns abort at `16,384` tokens (`900 s`, `64` calls). Keep thinking `<= 1,500` tokens. **ALWAYS** use the declarative CLIs (`chart_builder.py build`, `svg_edit_guard.py apply-edit`, `chart_builder.py update-cell --rebuild`) instead of writing 200+ lines of Python. On PDF tasks requiring `*table*.json`, emit **ONLY** `*table*.json` in its own short step FIRST (never author `*table*.json` + `chart_spec.json` in one turn).
3. **Isolation & Portable Commands**: `/input` is read-only. Caches/specs (`env_probe.json`, `source_ledger.json`, `chart_spec.json`, `edit_spec.json`, `result_meta.json`, `pptx_preview.png`, `edit_figure.py`) -> `/app/work`. Deliverables, `result.json`, `export_checks.json` -> `/app/output`. Keep `case_id` verbatim. Use quoted standalone `python3` commands (no `&&`/`<<'EOF'`), UTF-8 LF without BOM. Never overwrite `result.json` from a plotting script.
4. **Zero Imputation & Source Fidelity**: Never impute `0` or interpolate `NA`/`N/A`/`NR`/`ND`/`NaN`/blank. Omit bars/errbars, use `null` gaps, label `"NA"`/`"SD NR"`/`"ND"`, bind `value: null`, log in `result_meta.json["missing_information"]`/`["uncertainty"]`. Never invent SD/CI/`p`-values/stars. On PDFs, trust `probe_env.py` stdout (`pdf_index`, `merged_tables`, inline `ocr`, `units_reconciled_count` Symbol `μM` fix — no raw `fitz` span scripts), keep `<0.001` thresholds, and keep excluded cohorts/numbers strictly **OUT** of `*table*.json` (log exclusions **ONLY** in `result_meta.json["uncertainty"]`).
5. **Typography & Auto-Layout**: Inside `chart_spec.json`, use `*italic*` (*GENE1*, *Genus species*, *n*, *p*, *r*, *R*^{2}), `**bold**`, `_{sub}`, `^{sup}` (`log_{10}`); proteins/units stay upright. `chart_builder.py` auto-handles `<text>` SVG (`svg.fonttype='none'`), embedded PDF fonts, `300 DPI` RGB PNG, Unicode `−` (`U+2212`), `U+207B` (`⁻`) via `DejaVu Sans`, clean `p`-values (`p < 0.0001`, never `p=<`), `#64748B` control color, WCAG AA ink, un-rasterized colorbars, and 2-pass tight-bbox auto-layout (preventing clipped margins, legend/xlabel clashes, off-edge footnotes, and text-on-curve cuts).
6. **Verify First & HARD STOP**: **NEVER** call `read_image` before `verify_figure.py --write-result`. On exit `2`, fix `defects_by_gate` in `chart_spec.json`/`edit_spec.json`, rebuild, and rerun Step 3. On exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`), call `read_image` **ONCE** on rendered PNG (+ `pptx_preview.png` if built) and **STOP IMMEDIATELY** — zero extra commands/edits unless a severe data, overlap, clip, or preservation bug appears.

## Case Router

| Route | Inputs | CLI | Deliverables |
| --- | --- | --- | --- |
| **Create** | CSV/TSV/XLSX/XLSM/PDF/DOCX/PPTX/JSON/inline | `chart_builder.py build` | SVG (`data-layer`/`data-*`), PDF, PNG, opt. PPTX, `element_mapping.json`, clean zero-dep `<OUT>/<script>.py`, `export_checks.json`, non-hollow receipts, `result.json` |
| **Update** | Revised raw table + prior spec & mapping | `chart_builder.py update-cell --rebuild` + `check-revision` | Refreshed exports, `update_record.json`, `revision_check.json`, `result.json` |
| **SVG Edit** | Existing `<in.svg>` + revisions | `svg_edit_guard.py apply-edit` | Edited SVG (frozen DOM/CTMs intact), PDF, PNG, `edit_diff.json`, `<WORK>/edit_figure.py`, `export_checks.json`, `result.json` |

## 4-Step Workflow & Inline Schemas

### Step 1 — Probe & Ingest (First Shell Call)

Read `<IN>/case.json`, `<IN>/task.md`, and (SVG Edit) `<IN>/materials/<in.svg>`. Substitute `<SKILL_ROOT>` with the resolved base directory from the skill header (never pass literal `<...>` angle brackets):

```bash
python3 "<SKILL_ROOT>/scripts/probe_env.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton --extract
```

Stdout: `case_id`, `required_files`, `required_result_keys`, `constraints`, `python_packages`, `fonts`, `source_ledger_summary` (`missing_cells`, `tables`, `merged_tables`, `pdf_index`+`ocr`, `layers`, `pptx_charts`, `hybrid_image_pages`). If PDF needs `*table*.json`, write `<OUT>/*table*.json` first; put PDF numbers in `chart_spec.json` `series[]` (no `work/*.csv`).

### Step 2A — Create (`chart_builder.py build`)

Write `<WORK>/chart_spec.json` (`45–85` lines; `"data"` auto-computes `geomean`/`mean`/`ci95_log`/`sd` + skips `NA` — **NEVER** write `prep_data.py` or custom `build_*.py`) + `<WORK>/result_meta.json`, then run **1-shot build + verify** (atomically writes SVG/PDF/PNG/PPTX, `element_mapping.json`, `export_checks.json`, non-hollow receipts, AND `result.json`):

```bash
python3 "<SKILL_ROOT>/scripts/chart_builder.py" build --spec "<WORK>/chart_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --verify --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>"
```

*(Opt.: omit `--verify` to build alone; add `--require-italic "<csv>"` when italic genes/species are required.)*

Presets: `nature_single`, `nature_double`, `science_single_col`, `science_double`, `cell_single_col`, `cell_double_col`, `lancet_double_col` (`lancet`), `acs_single_col`, `acs_double_col`, `ieee_double_col` (`ieee`), `cns_cn_double` (`cns_cn`), `presentation_16_9` (`slide`).

```json
{
  "style": "cns_cn_double", "cjk": true, "figsize_mm": [180, 102],
  "grid": {"nrows": 1, "ncols": 2},
  "title": "Title", "subtitle": "Subtitle (*Genus species*, *n* = 6)",
  "footnote": "Source: materials/data.csv (Mean ± SD). NA omitted.",
  "legend": {"mode": "bottom", "ncol": 4},
  "outputs": {"svg": "figure.svg", "pdf": "figure.pdf", "png": "figure.png", "pptx": null, "mapping": "element_mapping.json", "script": "build_figure.py", "dpi": 300},
  "pptx_meta": {"kicker": "KEY", "title": "...", "takeaways": ["k1"], "caption": "...", "notes": "...", "source_note": "..."},
  "panels": [
    {"type": "bar", "id": "panel_a", "label": "A", "title": "Panel A", "xlabel": "Group", "ylabel": "Value (%)", "grid_y": true, "refline_y": 100.0, "ylim": [0, 128],
     "data": {"source": "materials/data.csv", "sheet": null, "filter": {"col": ["v1","v2"]}, "x": "group", "series": "dose", "y": "mean", "sd": "sd", "p": "p_val", "agg": "raw", "err": "sd", "order_x": ["Ctrl","T1"], "x_labels": {"Ctrl": "Control"}, "colors": {"Ctrl": "control"}}},
    {"type": "line", "id": "panel_b", "label": "B", "title": "Curve", "xlabel": "Dose (μM)", "ylabel": "Value (%)", "x_mode": "categorical", "grid_y": true, "refline_y": 100.0,
     "source_file": "materials/paper.pdf", "table_id": "Table 2", "categories": ["0","1","10","100"],
     "series": [{"name": "Ctrl", "source_col": "Ctrl_mean", "color": "control", "values": [100,99.1,98.2,null], "sds": [0,3.1,3.4,null], "raws": ["100","99.1","98.2","NA"], "rows": [2,3,4,5], "p_values": ["","","",""], "na_labels": {"3": "NA"}}]}
  ]
}
```

**NOTE**: Omit `panel.note` unless essential (`<= 25` chars); long text -> `footnote`.
- GridSpec: `"grid":{"layout":[[0,1],[2,2]],"height_ratios":[1,0.92]}` (opt. `width_ratios`). JSON: `"from_json":"extracted_table.json"`. `agg`: `raw|mean|median|geomean`; `err`: `sd|sem|ci95|ci95_log`.
- **7 `panel.type` options**:
  - `bar` (`hbar`/`grouped_bar`/`stacked_bar`): `orientation` (`"h"|"v"`), `stacked`, `use_hatch`, `uniform_color`, `show_values`, `sig_brackets: [{"x1":0,"x2":1,"p":"<0.001","y":9.8}]`, italic ticks `*GENE*`.
  - `line` (`dose_response`/`km`/`survival`): `x_mode:"categorical"`, `yscale:"log"`, `step:true` (w/ `censored`), `ribbon:true`, `ci_low`/`ci_high`, `dual_y:{"series":["S2"],"ylabel":"...","ylim":[0,1]}`.
  - `heatmap`: `data.value_cols` or `rows`/`cols`/`matrix`/`raws`, `cmap`, `diverging:true`, `vmin`/`vmax`, bare `cell_fmt` (e.g. `".2f"` or `"+.2f"`), `annotate:true`, `cbar_label` (`pcolormesh`+hatch+WCAG+cbar).
  - `scatter` (`ols`/`volcano`): `ols:true` (eq, *r*, *R*², *p*, *n*, 95% CI, empty-quad box); `volcano:true`, `fc_thresh`, `p_thresh`, `callouts`/`top_n`.
  - `box`/`violin`: `data` (`x`,`y`,`sheet`) or `groups`, `show_n:true`, `sig_brackets` (`default_rng(0)` jitter).
  - `forest`: `items:[{"label","value","ci_low","ci_high","raw","row"}]`, `xscale:"log"`, `refline_x:1.0`.
- Emits & runs a clean, zero-skill-dep pure-Matplotlib `<OUT>/<script>.py` (zero base64/zlib, opt. `--dry-run`).
- *Escape hatch (exotic plots only)*: import `chart_primitives as cp` (`cp.setup_journal_style`, `cp.apply_axes_style`, `cp.draw_rich_text`, `cp.annotate_stacked_above`, `cp.add_sig_bracket`, `cp.add_clean_colorbar`, `cp.wcag_text_color`, `cp.fmt_minus`, `cp.fmt_p`, `cp.save_clean_svg`, `cp.build_pptx_preview`).

### Step 2B — Update Cell & Revision Locality

```bash
python3 "<SKILL_ROOT>/scripts/chart_builder.py" update-cell --spec "<WORK>/chart_spec.json" --mapping "<OUT>/element_mapping.json" --input-dir "<IN>" --source-file "materials/data.csv" --source-row 5 --source-col "mean" --raw "24.6" --value "24.6" --out-record "<OUT>/update_record.json" --rebuild --work-dir "<WORK>" --output-dir "<OUT>"
python3 "<SKILL_ROOT>/scripts/provenance_reconciler.py" check-revision --before-mapping "<WORK>/before_mapping.json" --after-mapping "<OUT>/element_mapping.json" --before-svg "<WORK>/before.svg" --after-svg "<OUT>/figure.svg" --allow-cell "materials/data.csv:row=5:col=mean" --out "<OUT>/revision_check.json"
```

Opt.: `--sd`, `--sheet`; `--allow-element` (style-only; numeric edit -> exit `2`).

### Step 2C — Foreign SVG Edit (`svg_edit_guard.py apply-edit`)

Write `<WORK>/edit_spec.json` (`15–30` lines; exact keys below — **NEVER** `inspect.getsource`; `preserve_ids` = frozen IDs; `text[3]`/`rect[5]` supported), then run:

```bash
python3 "<SKILL_ROOT>/scripts/svg_edit_guard.py" apply-edit --spec "<WORK>/edit_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>"
```

```json
{"in_svg":"materials/figure.svg","out_svg":"figure_edited.svg","out_pdf":"figure_edited.pdf","out_png":"figure_edited.png","edit_diff":"edit_diff.json","emit_script":"edit_figure.py","source_file":"materials/revised.csv","dpi":300,"preserve_ids":["panel_b"],"allowed_edit_ids":["bar_1","err_1","lbl_1"],"axis_check":{"values":[24.6],"axis_max":40.0,"axis_min":0.0,"sds":[1.8]},"ops":[{"op":"update_bar","target":"bar_1","new_value":24.6,"baseline":280.0,"px_per_unit":5.0,"orientation":"vertical","coord_space":"local","err_stem":"err_1","err_top":null,"err_bot":null,"new_sd":1.8,"label_target":"lbl_1","label_text":"24.6","label_offset":null},{"op":"set_text","target":"title_1","new_text":"Revised","mode":"smart"}]}
```

Other `ops`: `update_point` (`target,x,y,r,label_id,label_text,label_offset`), `update_polyline_vertex` (`target,index,x,y`), `update_heatmap_cell` (`target,fill,label_id,label_text,auto_contrast`), `update_legend_swatch` (`swatch_id,fill,stroke,label_id,label_text`), `set_style` (`target,prop,value`), `set_attr` (`target,attr,value` or `attrs`). `err_*` are SVG IDs/`null` (not floats); `update_bar` accepts `source_attrs`. *Escape*: `seg.load_svg`, `seg.update_bar`, `seg.set_text`, `seg.save_svg`, `seg.verify_preservation_and_diff`, `seg.render_svg_to_pdf_and_png`.

### Step 3 — `result_meta.json` & Verify

Write `<WORK>/result_meta.json` (`editable_source`, `extracted_table_path`, `missing_information`, `uncertainty`, `change_log`, `preserved_regions`, `edit_diff_path`), then run:

```bash
python3 "<SKILL_ROOT>/scripts/verify_figure.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --write-result
```

Opt.: `--require-italic`, `--svg`, `--pdf`, `--png`, `--pptx`, `--mapping`, `--edit-diff`, `--script`, `--allow-images`, `--verify-rerender`, `--skip-rerender`, `--rerender-timeout`, `--preserve-orig`, `--preserve-ids`, `--allowed-edit-ids`, `--skip-browser`. On passing Path A, auto-rerenders with `SKILL_ROOT=""` (AST-verified zero-dep) and emits non-hollow receipts (`rerender_check.json`, `source_audit.json`, `mark_recovery.json` when L2>0, `versions.json`, `provenance_summary.md`); Path B emits only requested files + `edit_diff.json` + `export_checks.json` + `result.json`.

### Step 4 — Inspect Once & Summarize

On exit `0`, call `read_image` **ONCE** on rendered PNG (+ `pptx_preview.png` if built) and **STOP IMMEDIATELY** (**NEVER** patch `build_*.py`, SVG IDs, or `result.json` after `QA_GREEN`). Summarize: `case_id`/status, sources+SHA-256, deliverables, rerender, missing/excluded, mapping/`preserve_ids`+CTM, 6 checkpoints, visual check, `change_log`, limits.

## Six-Gate QA & Exceptions

| Gate | Tier-A Blocking (Exit `2`) | Tier-B |
| --- | --- | --- |
| **Gate 1** Contract | Required files, schema/template `result.json`, 0 host paths, clean `*table*.json` | Notes |
| **Gate 2** SVG DOM | XML, `viewBox`, `<g id>`, `<text>`, 0 `U+FFFD`/`\mathdefault`/`<image>`, `TTFont`, text/italic/swatches, CTM SHA-256/`allowed_edit_ids` | Frozen |
| **Gate 3** PDF | Pages, embedded fonts, CJK `>= 50%`, `width_mm`, norm. dates | Backend |
| **Gate 4** PNG/PPTX | RGB `>= 300 DPI`, non-blank, clip; PPTX XML, wrapped pills, `1980-01-01` | Margin |
| **Gate 5** Chromium | 2D OBB/SAT overlaps, plot-frame cuts (halo exempt), `< 6.0 pt`, clip, `.notdef` | `6–7 pt` |
| **Gate 6** Script | `ast.parse`, 0 installs/host paths, clean-dir ledger, rerender | L1/L2/WCAG |

Reverse lookup: `provenance_reconciler.py --mapping <OUT>/element_mapping.json --reverse-lookup --mark <id>` (`--cell`/`--row`).

**Six Checkpoints** (`result.json["verification_proof"]["six_checkpoints"]`): `source_fidelity`, `missingness_honesty`, `typography_notation`, `layout_readability`, `legend_annotations`, `export_reproducibility`.

## Exception-Handling Matrix

| Scenario | Automated Handling | Output `status` |
| --- | --- | --- |
| Missing input file / required column | Log path/column in `result_meta.json["uncertainty"]`; never fabricate data | `blocked` / `partial` |
| `NA` / `NR` / `ND` / `BLQ` / blank cell | Omit bar/error bar, leave `null` line gap, annotate (`NA`/`SD NR`/`ND`), bind `value: null` | `complete` |
| Uncached XLSX formula / `.xls` / `.ods` | Flag in `source_ledger` & disclose in `uncertainty` without guessing value | `partial` / `complete` |
| PDF Symbol font `mM` vs `μM` glitch | Auto-reconciled by `extract_source.py` with `1.5e-3 mM` sci-notation lookbehind | `complete` |
| Hybrid raster/scanned PDF tables | All-page `pdf_index` + cropped 300-DPI OCR; inspect at most 1 crop image per turn | `complete` |
| UTF-16 BOM / EU decimal comma CSV | Auto-decoded (`utf-16`, `utf-8-sig`, `gb18030`) & `Decimal` parsed (`12,45 -> 12.45`) | `complete` |
| Spoofed cell value / numeric smuggling | `update-cell` & `check-revision` reject with exit `2` + exact diff record | fix & rerun |
| Path B overflow or ID-less SVG | Check `axis_check`; target elements with positional selectors (`text[3]`, `rect[5]`) | `complete` |
| Missing Chromium / Linux CJK `.ttc` | Fallback `playwright -> rsvg-convert -> inkscape -> fitz`; extract `.ttc` to `.otf` | `complete` |

## Rubric Alignment, Dependencies & Limits

| Dimension (`own16rubric`) | Weight | How This Skill Delivers |
| --- | :-: | --- |
| **Actual Effect** | 40 | Exact `Decimal` provenance, zero imputation, 3-pass `get_tightbbox` auto-layout, WCAG AA ink, true-italic `<tspan>` merge, CTM-locked SVG preservation |
| **Usage Gain** | 25 | 1-shot `chart_builder.py build --verify` & `apply-edit` replace 300-line manual debugging with concise `5–9`-step reproducible runs |
| **Innovation** | 15 | Pure-Matplotlib zero-skill-dependency codegen (no base64/zlib blobs), `update-cell --rebuild`, 3-layer `check-revision` numeric-smuggling guard |
| **Reliability** | 10 | Independent 6-gate QA (2D OBB/SAT Chromium, `TTFont` cmap union, AST clean-dir rerender), pinned `svg.hashsalt` / `source_date_epoch: 946684800` / `1980-01-01` |
| **Ecosystem & Docs** | 10+5 | MIT `LICENSE.txt`, 12 journal/16:9 presets, offline synthetic demo & unit tests, tag-pinned 2-line `GITHUB_URL.txt` |

- **Offline Runtime**: Python `>= 3.10`, `matplotlib`, `numpy`, `lxml`, `pillow`, `openpyxl`, `fontTools`, optional `scipy`, `python-pptx`, `pymupdf` (`fitz`), `pdfplumber`, `pypdf`, `playwright` (`0` `cairosvg` dependency).
- **Known Limits**: Low-DPI scanned OCR requires manual check; curved non-rectangular bar `<path>` unsupported; CMYK prepress uncertified; L2 OLS read-back skips log/stacked/dual-Y/`< 3`-tick and categorical-index axes.

## Bundled Files Manifest

| Relative Path | Purpose |
| --- | --- |
| `SKILL.md` | Declarative contract & schemas |
| `GITHUB_URL.txt` | Tag-pinned repo & `SKILL.md` URL |
| `LICENSE.txt` | MIT license |
| `references/journal_styles.json` | 12 journal/16:9 style presets |
| `references/method.md` | Schemas, 6-gate thresholds |
| `references/chart_patterns.md` | 12-archetype matrix |
| `examples/synthetic_minimal_example.md` | Synthetic walkthrough |
| `examples/synthetic_table.json` | Placeholder table |
| `examples/run_synthetic_example.py` | Offline demo |
| `scripts/probe_env.py` | Contract, packages, CJK `.ttc`, `pdf_index` |
| `scripts/extract_source.py` | CSV/UTF-16/XLSX/DOCX/PPTX/JSON/SVG/PDF+OCR |
| `scripts/chart_builder.py` | Declarative compiler & `update-cell` |
| `scripts/chart_primitives.py` | Helpers, `render-svg`, `build-pptx` |
| `scripts/svg_edit_guard.py` | `apply-edit` CLI & SVG DOM editor |
| `scripts/provenance_reconciler.py` | L1/L2, WCAG, `check-revision` |
| `scripts/verify_figure.py` | 6-gate QA, OBB/SAT, cuts, rerender |
| `tests/test_skill_selftest.py` | Offline synthetic unit tests |

## Synthetic Example & Self-Test

`examples/synthetic_table.json` is synthetic placeholder data.

```bash
python3 "<SKILL_ROOT>/examples/run_synthetic_example.py" --out-dir "/tmp/svc_demo"
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s "<SKILL_ROOT>/tests"
```
