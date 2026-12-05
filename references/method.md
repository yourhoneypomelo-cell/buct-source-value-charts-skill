# `source-value-charts` Technical Reference, Schemas & QA Thresholds

Offline reference: architecture, schemas, `/app/output/` receipts, Gate 1–6 thresholds, SVG edits, CLIs, dependencies, and fair evaluation.

## 1. Architecture Overview

1. **`scripts/probe_env.py`**: Resolves `case.json` aliases (`output_contract`/`result_schema`/`figure_spec`) and template dicts (`contract_fields`/`schema_empty`), probes packages/CLIs/Chromium, routes CJK fonts (`fc-list`+`fontTools`+`.fonts.conf`), writes `status="partial"` skeleton `result.json` + `work/output_contract.snapshot.json`, runs `--extract`, prints `<= 5.5 KB` JSON.
2. **`scripts/extract_source.py`**: Builds `work/source_ledger.json`: CSV/TSV (`utf-8-sig`/UTF-16/GB18030/decimal-comma), XLSX/XLS (all sheets, merged fill, formulas, `_row_number`), DOCX/PPTX, JSON, SVG (layer SHA-256), PDF (`fitz`+`pdfplumber`+Symbol `mM->μM` with `1.5e-3 mM` lookbehind+Poppler+OCR). Caps `missing_cells` sample at `150` with exact `missing_cells_total`; aux errors -> `partial_parse_error`.
3. **`scripts/chart_builder.py`**: Declarative `chart_spec.json` -> clean, zero-skill-dependency pure-Matplotlib codegen compiler (`build`, 7 archetypes + asymmetric GridSpec + rich-text shorthand + 2-pass tight-bbox auto-layout + empty-quadrant note placement + zero base64/zlib blobs) and anti-spoofing raw-`Decimal` cell updater (`update-cell [--rebuild]`, emits `update_record.json`).
4. **`scripts/chart_primitives.py`**: Escape-hatch composable helpers (`load_style`, `setup_journal_style`, `apply_axes_style` w/ `xlim`/`ylim`, `draw_rich_text` w/ `coords` aliases, `annotate_stacked_above`, `add_sig_bracket`, `save_clean_svg`, `fmt_minus`, `fmt_p`, `wcag_text_color`, `add_clean_colorbar`), `render-svg` (`playwright->rsvg-convert->inkscape->fitz`), `build-pptx` (`--preview-png`). Merges `draw_rich_text()` into `<text xml:space="preserve">`+`<tspan>`s, stamps `data-mapping-id`/`data-layer`, routes log/`⁻` via `DejaVu Sans`, writes `element_mapping.json`.
5. **`scripts/svg_edit_guard.py`**: Declarative `apply-edit --spec <edit_spec.json>` CLI + in-place XML editor (safe XML roundtrip cloning, zero `copy.deepcopy`) preserving namespaces, comments, `viewBox`, ancestor CTMs. `update_bar(..., label_offset=None)` supports `<rect>`/`<path>`/`<polygon>`/`<g>`, CTMs, and `<line>`/`<path>`/I-beam/`<use>` error bars. Helpers: `update_point`, `update_polyline_vertex`, `update_heatmap_cell` (`rgba()` `auto_contrast`), `update_legend_swatch`, `find_target(..., selector="text[0]")`, `check_axis_overflow`, CTM-locked `verify_preservation_and_diff`.
6. **`scripts/provenance_reconciler.py`**: Tier-A `TTFont` cmap audit (`U+2070..U+209F`, Greek, math), Tier-B reconciler (raw `Decimal` reread + ledger checks + Y-tick OLS read-back + `source_audit`/`recovered_marks` + design audit), 3-layer `check-revision` CLI (cell diff, L2 + numeric smuggling guard, unaffected SVG/CTM preservation -> `revision_check.json`), and `--reverse-lookup` CLI.
7. **`scripts/verify_figure.py`**: 6-gate QA with honest AST `standalone_zero_skill_dep` clean-dir rerender (`--skip-rerender`, `--rerender-timeout 45`), writing `work/qa_report.json`, `output/export_checks.json`, `output/result.json`, and non-hollow Path A receipts (Path B stays free of hollow unrequested receipts).
8. **`tests/test_skill_selftest.py`**: Offline synthetic self-test suite.

## 2. Artifact JSON Schemas & `/app/output/` Receipts

### 2.1 `work/output_contract.snapshot.json`
Verbatim snapshot of resolved `case.json` (`case_id`, `required_files`, `required_result_keys`, `constraints`).

### 2.2 `work/source_ledger.json`
```json
{"parse_status":"ok|partial_parse_error|partial_ocr|degraded_fallback|parse_error","source_count":2,"missing_cells_total":4,
 "missing_cells":[{"source_file":"materials/data.csv","source_sheet":null,"row_number":5,"column":"mean","raw_value":"NA"}],
 "sources":[{"relpath":"materials/data.csv","sha256":"<64-hex>","ext":".csv","size_bytes":1024,
  "extracted":{"kind":"table|workbook|pdf|docx|pptx|json|svg","headers":["group","mean","sd"],"row_count":16,
   "rows":[{"_row_number":2,"group":"Control","mean":100.0,"sd":3.2}],"sheets":{},"pages":[],"tables":[],"merged_tables":[],"layers":[],"texts":[],"missing_cells":[],"missing_cells_by_column":{"mean":4}}}]}
```
`rows` caps at 50 rows; scripts read raw CSV (`utf-8-sig`), XLSX, JSON from `input_dir / "materials/..."`.

### 2.3 `output/element_mapping.json`
```json
{"schema_version":"2.1","svg_file":"figure.svg","svg_sha256":"<64-hex>","total_svg_groups":14,"svg_layers":["panel_a","panel_b","legend"],"dom_verified_count":12,
 "elements":[{"svg_id":"bar_row_2","source_file":"materials/data.xlsx","source_sheet":"DoseResponse","source_row":2,"source_col":"mean","value":84.5,"sd":4.1,"raw":"84.5 ± 4.1"}],
 "cell_to_marks":{"materials/data.xlsx:DoseResponse:row=2:col=mean":["bar_row_2"]},
 "mark_to_cells":{"bar_row_2":["materials/data.xlsx:DoseResponse:row=2:col=mean"]}}
```
Single-colon key format `file:sheet:row=N:col=C` (CSV omits `sheet`: `materials/data.csv:row=2:col=mean`). `value: null` is valid for `NA`; include `source_sheet` for `.xlsx`; bind `pcolormesh` `<text>` labels via `set_gid()`. Aggregated marks (`>50` rows) bind `source_rows` (1-based list), `source_range` (`[start, end]`), or `source_filter` (`{col: value}`) with `aggregation` (`mean|geomean|median|sum|sd|sem|ci_low|ci_high`).

### 2.4 `output/edit_diff.json`
```json
{"orig_svg":"materials/input.svg","edited_svg":"figure_edited.svg","source_file":"materials/revised.csv",
 "preserve_ids":["panel_ref","series_ctrl"],"allowed_edit_ids":["bar_t1","err_t1","lbl_t1"],
 "source_preserving_verified":true,"viewbox_changed":false,"unided_diff_count":0,
 "preserved_hashes":{"panel_ref":{"orig":"<sha256>","edited":"<sha256>","ctm_match":true,"match":true}},
 "changed_elements":[{"id":"bar_t1","tag":"rect","attrs_changed":{"y":["140","98"],"height":["60","102"]}}],"violations":[],"warnings":[]}
```

### 2.5 `output/export_checks.json` (nested) vs. `result.json["export_checks"]` (flat)
- **`output/export_checks.json`** *(nested)*: `{schema_version, case_id, case_status, all_gates_passed, tier_a_blockers, tier_b_warnings_count, artifacts, gates, six_checkpoints, provenance_reconciler, design_audit, rerender_check}` (`artifacts[rel]` stores metrics + `sha256`; `gates[g]` stores `{passed, defect_count, defects, warning_count, warnings}`).
- **`result.json["export_checks"]`** *(flat)*: `{file: "export_checks.json", svg_valid, svg_text_count, svg_layers, total_svg_groups, pdf_valid, pdf_backend, pdf_width_mm, pdf_height_mm, pdf_fonts_count, pdf_extractable_chars, png_valid, png_px, png_dpi, png_non_blank, png_border_clip_suspected, blank_band_pct}`.

### 2.6 Standalone `/app/output/` Receipts (Host-Path-Stripped, Non-Hollow Only)
Written by `verify_figure.py --write-result` on Path A when populated (or when explicitly listed in `required_files`; Path B skips hollow unrequested receipts) and registered in `deliverables[]` (alongside `update_record.json` and `revision_check.json` if present):
1. **`rerender_check.json`** *(when run)*: `{status, mode, script, standalone_zero_skill_dep, returncode, timed_out, timeout_sec, elapsed_sec, files, missing, sha_mismatches}` (`ok|drift|missing_outputs|skipped_timeout|error`); `.svg` checks raw then C14N SHA-256 (stripped comments/PIs/`<metadata>`), `.pptx` strict SHA-256, `.png`/`.pdf` header + informational SHA.
2. **`source_audit.json`**: `{parse_status, sources, missing_cells_total, units_reconciled_count}` + L1 `source_audit` (`checked_count`, `matched_count`, `mismatch_count`, `aggregated_count`, `raw_source_reread`, `entries`).
3. **`mark_recovery.json`** *(emitted when `layer2_checked > 0`)*: `{svg_file, svg_sha256, layer2_checked, layer2_mismatches}` + L2 `recovered_marks` (`axes_calibrated`, `skipped_axes`, `marks`).
4. **`versions.json`**: deterministic (`timestamp_mode: "deterministic_pinned"`, `source_date_epoch: 946684800`, zero wall-clock UTC): `inputs`, `script` (`standalone`), `mapping_sha256`, `outputs`, portable placeholder `rerun_command` (`<IN>`, `<WORK>`, `<OUT>`), `runtime` (`importlib.metadata`), `fonts`.
5. **`provenance_summary.md`** (`<= 1,500 B`): 3 compact tables (Sources, Provenance L1/L2/missing, 6 Checkpoints + Rerender; no hollow `0/0/False` rows).

### 2.7 `output/result.json`
Merges `--meta-json` with `case_id`, `status`, `case_status`, `parse_status`, `deliverables[]` (excludes `result.json`; includes receipts & `element_mapping.json`), `exported_files`, `sources`, `source_records`, `element_mapping`, flat `export_checks`, `verification`, `verification_proof` (`six_checkpoints`: `scientific_entities`, `spatial_relations`, `data_encoding`, `legend_annotations`, `editable_source`, `export_format`). Coerces existing keys via `contract_fields()` without fabricating missing custom required keys.

## 3. Exact 6-Gate Technical Thresholds

Tier-A exits `2` (`defects_by_gate`). Tier-B warnings log to `qa_report.json` without changing `case_status`.

- **Gate 1 (Contract)**: `required_files` non-empty; strict UTF-8 JSON; `result.json` excluded from `deliverables[]`; `required_result_keys` non-null; `STRICT_NONEMPTY_KEYS` (`editable_source`, `exported_files`, `deliverables`, `sources`, `verification`, `export_checks`) non-empty; `*table*.json`: `>= 1` numeric leaf, `0` `--forbid-text` hits (`"12"` != `"12.5"`), `0` `NA->0`.
- **Gate 2 (SVG DOM)**: Strict XML (`lxml`), 4-num `viewBox`, `>= 2` `<g id>`, `>= 6` `<text>`, `0` `U+FFFD`/`\mathdefault`/new `<image>` (unless `--allow-images`). `TTFont` cmap checks `U+2070..U+209F` (`U+207B`), Greek, math; `--require-text`, `0` `--forbid-text`, leaf-`<tspan>` `--require-italic`, distinct swatches (inheriting `<g>` `fill`/`opacity`), CTM-locked SHA-256 on `--preserve-ids`, opt. `--allowed-edit-ids`, `element_mapping.svg_sha256`.
- **Gate 3 (PDF)**: `pages == 1`; `>= 1` embedded non-Base14 font; `>= 10` chars; `>= 50%` SVG CJK retention; `width_mm` within `target_width_mm ± width_tolerance_mm`.
- **Gate 4 (PNG/PPTX)**: Opaque RGB (`RGBA`->white); `px_width >= min_px_width`; `dpi >= min_dpi - 10`; `pixel_std > 4.0`; 2-px border dark `< 1.5%` (Tier-B `0.3%–1.5%`; preserve-edit warns `> 1.5%`). PPTX: picture shape, non-wrapping pill overflow check, wrapped text, normalized timestamps.
- **Gate 5 (Chromium — 2D OBB/SAT)**:
  - *Overlap*: OBB+SAT (`ox > mo`, `oy > mo`, `area > 5.0 pt²`, `ratio > 0.06`; `mo = 0.8 pt`; `2.5 pt` same-legend); reports `(x_pt, y_pt)` + multiline hint.
  - *Line cut*: checks ALL visible `<text>` strictly inside a panel plot frame (plus short numeric tokens anywhere) against plotted strokes crossing `18%–82%` interior (span `> 4.0 pt`), exempting axis ticks/labels/titles/legends/footnotes and white-halo or white-pill labels painted *after* stroke.
  - *Font floor (CTM-scaled)*: `< 6.0 pt` Tier-A (`legend_annotations: fail`); `6.0 <= pt < 7.0` informational (`tier_b_small_label_count`, zero `legend_annotations` warning).
  - *Clip*: outside `[-2.5, width_pt + 2.5]` or `[-2.5, height_pt + 2.5]`. *Tofu*: `.notdef` check.
- **Gate 6 (Script, Auto-Rerender & Reconciler)**: `ast.parse()` (BOM hint); `0` installs; `0` host paths (`HOST_PATH_RE`); `source_ledger.json` read without `extract_source` fallback fails. Auto clean-dir rerender on passing Path A export scripts (`standalone_zero_skill_dep` verified via AST import scan — zero skill imports and zero base64/zlib dropper — runs with `SKILL_ROOT=""`, `SOURCE_DATE_EPOCH=946684800`, `--rerender-timeout 45` -> `skipped_timeout`). Tier-B `provenance_reconciler`: L1 raw `Decimal` reread (`source_sheet`, `source_row`, or aggregated `source_rows`/`source_range`/`source_filter`, `rel_tol=0.04`, `abs_tol=0.25`); L2 Y-tick OLS read-back; Design audit (WCAG `4.5:1`, dup IDs, hairlines `< 0.35 pt`, ASCII minus, inverted titles, `log¹⁰`).

## 4. Non-Bar SVG DOM Editing (`svg_edit_guard.py`)

```python
import svg_edit_guard as seg
tree, root = seg.load_svg(orig_svg)
seg.update_point(root, "pt_s04", x=248.5, y=112.0, label_id="lbl_s04", label_text="14.2")
seg.update_polyline_vertex(root, "series_line", index=2, x=248.5, y=112.0)
seg.update_heatmap_cell(root, "cell_r2_c3", fill="#2166AC", label_id="txt_r2_c3", label_text="−1.42", auto_contrast=True)
seg.update_legend_swatch(root, "leg_t1", fill="#0072B2", stroke="#1F2937")
seg.update_bar(root, "bar_t1", 28.5, baseline=270.0, px_per_unit=5.0, err_stem="err_t1", new_sd=1.9, label_target="lbl_t1", label_text="28.5", label_offset=None)
seg.save_svg(tree, out_svg)
diff = seg.verify_preservation_and_diff(orig_svg, out_svg, preserve_ids=["panel_ref"], allowed_edit_ids=["pt_s04", "lbl_s04", "bar_t1", "err_t1", "lbl_t1"], source_file="materials/revised.csv")
```
Error bars accept `<line>`, `<path>` (2-pt/I-beam), `<use>`; curved/multi-subpath bar `<path>` raises `ValueError`.

## 5. Declarative Build, Edit, Revision & Reverse-Lookup CLIs

```bash
python3 "<SKILL_ROOT>/scripts/chart_builder.py" build --spec "<WORK>/chart_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>"
python3 "<SKILL_ROOT>/scripts/chart_builder.py" update-cell --spec "<WORK>/chart_spec.json" --mapping "<OUT>/element_mapping.json" --input-dir "<IN>" --source-file "materials/data.csv" --source-row 2 --source-col "mean" --raw "24.6" --value "24.6" --out-record "<OUT>/update_record.json" --rebuild --work-dir "<WORK>" --output-dir "<OUT>"
python3 "<SKILL_ROOT>/scripts/svg_edit_guard.py" apply-edit --spec "<WORK>/edit_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>"
python3 "<SKILL_ROOT>/scripts/provenance_reconciler.py" check-revision --before-mapping "<WORK>/before_mapping.json" --after-mapping "<OUT>/element_mapping.json" --before-svg "<WORK>/before.svg" --after-svg "<OUT>/figure.svg" --allow-cell "materials/data.csv:row=2:col=mean" --out "<OUT>/revision_check.json"
python3 "<SKILL_ROOT>/scripts/provenance_reconciler.py" --mapping "<OUT>/element_mapping.json" --reverse-lookup --mark bar_row_2
python3 "<SKILL_ROOT>/scripts/provenance_reconciler.py" --mapping "<OUT>/element_mapping.json" --reverse-lookup --cell "materials/data.xlsx:DoseResponse:row=2:col=mean" --input-dir "<IN>"
```

## 6. Dependencies, Fonts, Licenses & Fallbacks

- **License**: MIT (`LICENSE.txt`), Python `>= 3.10` (offline; no `pip install`).
- **Python**: `matplotlib`, `numpy`, `lxml`, `Pillow`, `fonttools`, `openpyxl`, `xlrd`, `python-docx`, `python-pptx`, `PyYAML`, `PyMuPDF`, `pdfplumber`, `pypdf`, `playwright`.
- **Debian**: `poppler-utils`, `tesseract-ocr`, `tesseract-ocr-chi-sim`, `librsvg2-bin`, `fontconfig`, `fonts-wqy-microhei`, `fonts-noto-cjk` *(opt.: `inkscape`, `libreoffice`)*.
- **Fonts**: Latin `Arial->Liberation Sans->Helvetica->DejaVu Sans->Noto Sans`; math/`⁻`->`DejaVu Sans`; CJK `WenQuanYi Micro Hei->WenQuanYi Zen Hei->Noto Sans CJK SC->Noto Sans SC->Source Han Sans SC->Microsoft YaHei->SimHei`.

| Capability | Primary | Fallback | Degraded |
| --- | --- | --- | --- |
| Plotting | `matplotlib`, `numpy`, `lxml`, `Pillow` | Native Matplotlib | Core required |
| Fonts | `fonttools`, `fc-list :lang=zh` | `font_manager`+`.fonts.conf` | CFF via Chromium |
| Office | `openpyxl`, `csv`, `python-docx`, `python-pptx` | `xlrd`, `soffice`, `zipfile` | `partial_parse_error` |
| PDF | `PyMuPDF`+`pdfplumber` | `pdftotext`+`tesseract` | `partial_ocr` |
| SVG Export | `playwright` | `rsvg-convert->inkscape->fitz` | RGBA->white 300 DPI |
| Geom QA | `fitz`+Chromium OBB/SAT | Poppler/`pypdf`+DOM | Skipped backend |

## 7. Fair Evaluation & Determinism

1. **Identical inputs**: same prompt, `/input/materials/*`, `case.json`, data version, seed.
2. **Clean-dir rerun**: empty `work/` with `--input-dir` only (`SKILL_ROOT=""` for AST-verified zero-dep standalone scripts generated by `chart_builder.py`).
3. **Symmetric grading**: identical 6-gate checks; retain failures/timeouts; never fabricate scores; label synthetic checks.
4. **Determinism & limits**: `svg.hashsalt`, `SOURCE_DATE_EPOCH=946684800`, same-length PDF date normalization, normalized PPTX timestamps. Limits: low-DPI OCR; curved `<path>` bars rejected; OLS skips log/stacked/dual-Y/`< 3`-tick axes.
