---
name: source-value-charts
description: 科研数据图表生成与源保持式SVG编辑（柱状/折线/散点/热图/多面板，双向溯源）。Scientific chart generation (CSV/XLSX/PDF/DOCX/PPTX/JSON) via lean CLIs + native Matplotlib, source-preserving SVG editing, and 6-gate QA.
---

# `source-value-charts`

Black-box CLIs in `/skills/weekly-skill/scripts/`: `ingest.py`, `render_chart.py`, `svg_edit.py`, `verify_qa.py`.

## 1. Execution Discipline (6–12 Steps, `<16,384` Tokens/Turn)

- **NEVER Peek Skill Tree**: All flags/schemas are below. **NEVER** read/grep/list/`--help` `/skills/weekly-skill/` unless a traceback occurs.
- **ALWAYS Ingest First**: Read `case.json` + `task.md`, run `ingest.py --init-result`. **NEVER** run `ls`/`Get-ChildItem`, `python --version`, read `resources.yaml`/`source_ledger.json`/skeleton `result.json`, or write `openpyxl`/`fitz` probes.
- **ALWAYS Use 1-Shot CLIs (NEVER Write `trial/`/`proto`, Hand SVG Editors, or Native Built-Ins)**:
  - **Path A (DEFAULT — NEVER hand-code Matplotlib for these 8 types, incl. CJK)**: `bar`, `grouped_bar`, `hbar`, `line` (`agg`/`error`, `sample_col`, `schedule_file`, `<LOD`/`>ULOD`, `"x_mode":"categorical"`), `scatter_ols` (`x_err_col`/`y_err_col`), `heatmap` (`TwoSlopeNorm` `vcenter:0`, all-NA rows, `reported_missing` vs `absent_pair`), `box`, `violin` — write `<WORK>/chart_spec.json` + `result_meta.json`, run `render_chart.py --verify`. Emits `.svg`/`.pdf`(CJK)/300-DPI `.png`/16:9 `.pptx`(`pptx_kpis`)/`build_*.py`/`element_mapping.json`/`result.json`. Revisions: `update-cell --verify`.
  - **Path B**: Write `<WORK>/edit_spec.json` (`emit_script` matching required `.py`) + `result_meta.json`, run `svg_edit.py apply-edit --verify` (`edit_diff.json`, `.svg`/`.pdf`/`.png`, `edit_figure.py`, `result.json`). **NEVER** import `cairosvg`.
  - **`<WORK>/result_meta.json`**: `{"uncertainty":[],"missing_information":[],"anomalies_detected":[],"excluded_items":[],"change_log":[],"preserved_regions":[],"modified_regions":[]}` (`--verify` fills `source_records`, `deliverables`, `export_checks`, `verification`).
  - **PDF Tables**: `ingest.py` resolves `μM` Symbol units, `ITALICS`, & hybrid `OCR_PNGS` — read ONLY target `work/pdf_pages/page_*.txt` (+ `OCR_PNGS` via `read_image`), skip distractor/ref pages, **NEVER** write `fitz`/`pdfplumber` scripts; write `<OUT>/*table*.json` **alone in 1 turn** (per-row 1-based `page` + verbatim `source_quote` w/ `μM`, NO `|` pipes; **NEVER** mention excluded cohorts/tables in `*table*.json` or footnote — log ONLY in `result_meta.json`), then `chart_spec.json` (`draw_bar` auto-labels `SD NR` & `NA`/`ND`).
- **ALWAYS Stop on `QA_GREEN | VERIFY_RC=0` (`TERMINAL_STOP`)**: Skip `read_image` before `--verify`. `verified_proof` proves bytes, keys, layers, `0` host paths, provenance (`srcs`/`rows`/`max_row`), and clean rerun. **NEVER** run manual reruns, audit scripts, `Get-ChildItem`/`Select-String`, revert `height_mm`, or re-read/edit any output file after `QA_GREEN`. Call `read_image` **ONCE** on PNG and **STOP (0 more calls)**; fix ONLY wrong data or severe overlap/clip (max 1).

1. **Ingest** (`/input` RO, `/app/work`, `/app/output`; `SK=/skills/weekly-skill/scripts`; `DIR=--input-dir <IN> --work-dir <WORK> --output-dir <OUT>`): `python3 SK/ingest.py DIR --init-result` (`--grep "<t>"`/`--page N` for PDFs).
2. **Generate/Edit** *(step 2–5)*:
   - **Path A**: `python3 SK/render_chart.py --spec <WORK>/chart_spec.json DIR --meta <WORK>/result_meta.json --verify` (revisions: omit `--verify`, then `update-cell --verify`).
   - **Update cell**: `python3 SK/render_chart.py update-cell --source <F> --row <N> --col <C> --value <V> --spec <WORK>/chart_spec.json --out-stem <STEM> --preserve-ids panel_b DIR --meta <WORK>/result_meta.json --verify`
   - **Native** *(outside 8 built-ins ONLY: KM+risk, Forest, Volcano, Dual-Y, Raincloud, ROC/BA, schematics)*: 4-space PEP-8 `<OUT>/<script>.py` (0 skill imports), run it, then `SK/verify_qa.py DIR --ledger <WORK>/source_ledger.json --meta-json <WORK>/result_meta.json --write-result`.
   - **Path B**: `python3 SK/svg_edit.py apply-edit --spec <WORK>/edit_spec.json DIR --meta <WORK>/result_meta.json --verify`

## 2. `render_chart.py` Spec

```json
{"title":"T","footnote":"Mean +/- SD.","width_mm":180,"height_mm":110,"dpi":300,"out_svg":"fig.svg","out_pptx":"slide.pptx","out_script":"build.py","layout":{"rows":1,"cols":2},"panels":[
  {"type":"bar","title":"*H. sapiens* V","source_file":"materials/d.csv","x_col":"group","y_col":"mean","err_col":"sd","sig_col":"sig","ylabel":"Viab (%)"},
  {"type":"heatmap","title":"Log2 FC","source_file":"materials/m.xlsx","sheet":"M","row_col":"gene","vcenter":0,"cmap":"RdBu_r","cbar_label":"log2 FC"}]}
```

- **Types**: `bar`, `grouped_bar` (`series_col` or `series_cols`+`err_cols`), `hbar` (`sort` `asc`/`desc`), `line` (`x_mode` `categorical`/`numeric`, `ci_band`, `mark_na`), `scatter_ols` (`x_err_col`/`y_err_col`, `fit_ols`, `fit_ci`, `show_stats`), `heatmap` (`row_col`+`value_cols` or `row_col`+`col_col`+`value_col`), `box`, `violin` (`show_points`).
- **Keys**: top `title`/`subtitle` (`*italic*`), `footnote` (no `snake_case`), `shared_legend`, `legend_title`, `pptx_title`/`pptx_subtitle`/`pptx_kpis`/`pptx_caption`/`pptx_notes`, `layout` (`width_ratios`/`height_ratios`), `out_pdf`/`out_png`; panel `id`, `label`, `title`, `xlabel`, `ylabel`, `italic_xticks`/`italic_yticks`, `legend`/`legend_loc`/`legend_title`, `source_file`, `sheet`, `header_row`, `table_key`, `data`+`override_json`, `filter` (`{"col":["v"]}`), `exclude`, `cell_overrides`, `sample_col` (`SampleID`+`sample_rows`), `agg` (`geomean`/`mean`/`median`), `error` (`ci95_log`/`ci95`/`sd`/`sem`/`iqr`), `schedule_file`+`schedule_x`+`schedule_series`, `x_order`, `series_order`, `low_col`+`high_col`, `hatch_map`, `colors`, `xscale`/`yscale` (`log`), `xlim`, `ylim`, `reflines`, `annotations`, `decimals`, `value_labels`.

## 3. Integrity, Native & Path B

- **Missingness, Bounds & `0.0`**: Omit bars/errorbars for `NA`/`NR`/`ND`/planned-missing (`value:None,is_na:True`); `<LOD`/`>ULOD` (`<0.5`,`>100`) as `v`/`^` + verbatim labels (`qualified:True`, NEVER `0.0`); true `0.0` (`"0.0"`, `value:0.0`, `yerr=np.nan` if `sd==0`). Never invent SD/CI/*p*/stars; log anomalies in `result_meta.json`.
- **Replicates & schedules**: Average within `SampleID` (`sample_col`); `agg:"geomean"`+`error:"ci95_log"` for log PK; separate `schedule_file` missingness (`ND` vs planned absence).
- **Native**: `SOURCE_DATE_EPOCH="946684800"`, `svg.fonttype="none"`, `svg.hashsalt="svc"`, `pdf.fonttype=42`, `ps.fonttype=42`, `axes.unicode_minus=True`, `text.parse_math=False`, `"DejaVu Sans"` first (4-space PEP-8, `>=4`-char IDs, `>=7.5pt`); `set_gid()` (`panel_a`/`legend`/marks); `rasterized=False` heatmaps; `HPacker` italics; CJK SC `.ttc` + `rsvg-convert` PDF; 16:9 PPTX (`13.333×7.5` in, `2000-01-01`).
- **Path B (`svg_edit.py apply-edit`)**:
  `{"source_svg":"materials/in.svg","out_svg":"ed.svg","dpi":300,"preserve_ids":["p_ref"],"allowed_edit_ids":["b1","l1"],"edit_diff":"edit_diff.json","emit_script":"edit_figure.py","ops":[{"op":"update_bar","target":"b1","new_value":28.5,"baseline":270,"px_per_unit":5,"err_target":"e1","err_sd":2.0,"label_target":"l1","label_text":"28.5"},{"op":"set_style","class_name":"s-t","props":{"fill":"#D55E00"}}]}`
  Ops: `update_bar`, `update_point` (`new_x`/`new_y`), `update_polyline_vertex` (`updates:[{"index":i,"new_x":x,"new_y":y,"marker_target":id}]`), `update_heatmap_cell` (`fill`/`label_target`), `update_legend_swatch` (`fill`), `set_text` (`text`/`runs:[{"text":"...","italic":true}]`), `set_style` (`props`), `set_attr` (`attrs`), `translate_group` (`dx`/`dy`), `delete_node`, `add_rich_text`. Helpers: `verify_qa.py update-cell|check-revision|reverse-lookup|build-pptx`.

## Bundled Files Manifest

|Path|Role|
|---|---|
|`SKILL.md`|Spec|
|`GITHUB_URL.txt`|Tag|
|`LICENSE.txt`|MIT|
|`references/method.md`|Ref|
|`examples/synthetic_happy.json`|Pos|
|`examples/synthetic_bad_spec.json`|Neg|
|`scripts/ingest.py`|CLI|
|`scripts/render_chart.py`|CLI|
|`scripts/svg_edit.py`|CLI|
|`scripts/verify_qa.py`|CLI|
|`tests/test_skill_selftest.py`|Test|

MIT (`LICENSE.txt`), Python `>=3.10`. Test: `python3 -B -m unittest discover -s /skills/weekly-skill/tests -v`.
