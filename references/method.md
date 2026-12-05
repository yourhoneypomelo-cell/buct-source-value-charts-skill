# `source-value-charts` Technical Reference, Schemas & QA Thresholds

Offline reference: architecture, JSON schemas, Gate 1–6 thresholds, non-bar SVG edits, reverse-lookup CLI, dependencies, and fair evaluation.

## 1. Architecture Overview

1. **`scripts/probe_env.py`**: Resolves `case.json` aliases (`output_contract`/`result_schema`/`figure_spec`), reads `resources.yaml`, reports `python_packages` & CLIs, routes CJK fonts (`fc-list :lang=zh` + `fontTools` + `$WORK/.fonts.conf`), smoke-checks Chromium, writes early `status="partial"` skeleton `result.json` + verbatim `work/output_contract.snapshot.json`, runs `--extract`, prints `<= 5.5 KB` JSON stdout.
2. **`scripts/extract_source.py`**: Produces `work/source_ledger.json`: CSV/TSV (`utf-8-sig`/GB18030/decimal-comma), XLSX/XLS (all sheets, merged-cell fill, uncached formulas, 1-based `_row_number`), DOCX/PPTX, JSON, SVG (comment-safe canonical layer SHA-256), PDF (`fitz`+`pdfplumber`+Symbol `mM -> μM`+Poppler+`tesseract` OCR+stitching). Caps `missing_cells` sample at `150` while keeping exact `missing_cells_total` & `missing_cells_by_column`. Non-fatal aux errors -> `partial_parse_error`.
3. **`scripts/chart_primitives.py`**: Core helpers (`setup_journal_style`, `apply_axes_style(..., xlabel=None, ylabel=None, grid_x=False)`, `draw_rich_text`, `annotate_stacked_above`, `add_sig_bracket`, `save_clean_svg`), polish helpers (`fmt_minus`, `fmt_pvalue`, `mark_missing_point`, `wcag_text_color`, `add_clean_colorbar`), `render-svg` (`playwright -> rsvg-convert -> inkscape -> fitz`, no `cairosvg`), and `build-pptx` (16:9 slide, normalized ZIP/core.xml timestamps, `--preview-png`). Merges `draw_rich_text()` into one `<text xml:space="preserve">` + `<tspan>`s, unrasterizes colorbars, enables `axes.unicode_minus=True`, routes log/`U+207B` (`⁻`) via `DejaVu Sans`, emits bidirectional `element_mapping.json`.
4. **`scripts/svg_edit_guard.py`**: In-place XML editor keeping namespaces, comments, `viewBox`, and ancestor CTMs. `update_bar(..., label_offset=None)` supports `<rect>`, 4-vertex/zero-height `<path>`, `<polygon>`, `<g>` wraps, nested CTMs, and `<line>`/2-pt `<path>`/compound I-beam `<path>`/`<use>` error bars. Non-bar helpers: `update_point`, `update_polyline_vertex`, `update_heatmap_cell`, `update_legend_swatch`. Read-only `check_axis_overflow`; CTM-locked `verify_preservation_and_diff` (`allowed_edit_ids`).
5. **`scripts/provenance_reconciler.py`**: Tier-A `TTFont` cmap audit (`U+2070..U+209F`, Greek, math), Tier-B reconciler (raw `Decimal` reread + ledger checks + Y-tick OLS bar read-back + design audit), `--reverse-lookup` CLI.
6. **`scripts/verify_figure.py`**: 6-gate offline QA writing `work/qa_report.json`, `output/export_checks.json`, and `output/result.json` (`verification_proof`, `six_checkpoints`).
7. **`tests/test_skill_selftest.py`**: Synthetic unit self-test suite.

## 2. Artifact JSON Schemas

### 2.1 `work/output_contract.snapshot.json`
Verbatim snapshot of resolved `case.json` (`case_id`, `required_files`, `required_result_keys`, `constraints`) written at Step 1.

### 2.2 `work/source_ledger.json`
```json
{
  "parse_status": "ok | partial_parse_error | partial_ocr | degraded_fallback | parse_error",
  "source_count": 2, "missing_cells_total": 4,
  "missing_cells": [{"source_file": "materials/data.csv", "source_sheet": null, "row_number": 5, "column": "mean", "raw_value": "NA"}],
  "sources": [{"relpath": "materials/data.csv", "sha256": "<64-hex>", "ext": ".csv", "size_bytes": 1024,
    "extracted": {"kind": "table|workbook|pdf|docx|pptx|json|svg", "headers": ["group","mean","sd"], "row_count": 16,
      "rows": [{"_row_number": 2, "group": "Control", "mean": 100.0, "sd": 3.2}],
      "sheets": {}, "pages": [], "tables": [], "merged_tables": [], "layers": [], "texts": [], "missing_cells": [], "missing_cells_by_column": {"mean": 4}}}]
}
```
*Note*: `rows` caps previews at 50 rows; read raw CSV (`utf-8-sig`), XLSX, JSON directly from `input_dir / "materials/..."`.

### 2.3 `output/element_mapping.json`
```json
{
  "schema_version": "2.1", "svg_file": "figure.svg", "svg_sha256": "<64-hex>",
  "total_svg_groups": 14, "svg_layers": ["panel_a", "panel_b", "legend"],
  "rich_text_groups_merged": 1, "dom_verified_count": 12,
  "elements": [{"svg_id": "bar_row_2", "source_file": "materials/data.xlsx", "source_sheet": "DoseResponse",
    "source_row": 2, "source_col": "mean", "value": 84.5, "sd": 4.1, "raw": "84.5 ± 4.1"}],
  "cell_to_marks": {"materials/data.xlsx:DoseResponse:row=2:col=mean": ["bar_row_2"]},
  "mark_to_cells": {"bar_row_2": ["materials/data.xlsx:DoseResponse:row=2:col=mean"]}
}
```
Keys use single-colon format `file:sheet:row=N:col=C` (omitting `sheet` for CSV/single-table files, e.g. `materials/data.csv:row=2:col=mean`). `value: null` is safe for omitted `NA` cells; include `source_sheet` for multi-sheet `.xlsx`; for `pcolormesh`, bind per-cell `<text>` labels via `set_gid()`. For aggregated marks (e.g. replicate datasets `>50` rows), bind `source_rows` (list of 1-based row indices), `source_range` (`[start, end]`), or `source_filter` (`{col: value}`) together with `aggregation` (`mean|geomean|median|sum|sd|sem|ci_low|ci_high`) instead of dumping raw replicate rows.

### 2.4 `output/edit_diff.json`
```json
{
  "orig_svg": "materials/input.svg", "edited_svg": "figure_edited.svg", "source_file": "materials/revised.csv",
  "preserve_ids": ["panel_ref", "series_ctrl"], "allowed_edit_ids": ["bar_t1", "err_t1", "lbl_t1"],
  "source_preserving_verified": true, "viewbox_changed": false, "unided_diff_count": 0,
  "preserved_hashes": {"panel_ref": {"orig": "<sha256>", "edited": "<sha256>", "ctm_match": true, "match": true}},
  "changed_elements": [{"id": "bar_t1", "tag": "rect", "attrs_changed": {"y": ["140","98"], "height": ["60","102"]}}],
  "violations": [], "warnings": []
}
```

### 2.5 `output/export_checks.json` (nested) vs. `result.json["export_checks"]` (flat)
- **`output/export_checks.json`** *(standalone nested report written by `verify_figure.py`)*: `{schema_version, case_id, case_status, all_gates_passed, tier_a_blockers, tier_b_warnings_count, artifacts, gates, six_checkpoints, provenance_reconciler, design_audit, rerender_check}` — where `artifacts` maps each relative file path to its `type`, `sha256`, `size_bytes`, `svg_sha256`, and format metrics (dimensions, fonts, DPI, slides), and `gates` stores per-gate `{passed, defect_count, defects, warning_count, warnings}`.
- **`result.json["export_checks"]`** *(embedded flat summary object)*: `{file: "export_checks.json", svg_valid, svg_text_count, svg_layers, total_svg_groups, pdf_valid, pdf_backend, pdf_width_mm, pdf_height_mm, pdf_fonts_count, pdf_extractable_chars, png_valid, png_px, png_dpi, png_non_blank, png_border_clip_suspected, blank_band_pct}`.

### 2.6 `output/result.json`
Merges `--meta-json` (`editable_source`, `extracted_table_path`, `missing_information`, `uncertainty`, `change_log`, `preserved_regions`, `edit_diff_path`) with: `case_id`, `status`, `case_status` (`partial`->`complete`/`blocked`), `parse_status`, `deliverables[]` (excludes `result.json`; `file`, `sha256`, `size_bytes`), `exported_files`, `sources`, `source_records`, `element_mapping`, flat `export_checks` (pointer to `export_checks.json`), `verification`, `verification_proof` (per-gate flags, `svg_edit_preservation.svg_sha256_consistent`, `visual_geometry_audit`, optional rerender check, and `six_checkpoints`: `scientific_entities`, `spatial_relations`, `data_encoding`, `legend_annotations`, `editable_source`, `export_format`).

## 3. Exact 6-Gate Technical Thresholds

Tier-A defects exit `2` (`defects_by_gate`). Tier-B warnings log to `qa_report.json` and do not change `case_status`.

- **Gate 1 (Contract)**: All `required_files` exist & non-empty; strict UTF-8 JSON; `result.json` excluded from `deliverables[]`; `required_result_keys` non-null; `STRICT_NONEMPTY_KEYS` (`editable_source`, `exported_files`, `deliverables`, `sources`, `verification`, `export_checks`) non-empty; `*table*.json`: `>= 1` numeric leaf, `0` `--forbid-text` hits (incl. inside `excluded`), `0` `NA->0`.
- **Gate 2 (SVG DOM)**: Strict XML (`lxml`), 4-num `viewBox`, `>= 2` `<g id>`, `>= 6` `<text>`, `0` `U+FFFD`/`\mathdefault`/new `<image>` (unless `--allow-images`). `TTFont` cmap checks `U+2070..U+209F` (incl. `U+207B`), Greek, math (CJK via Gates 3 & 5). Checks `--require-text`, `0` `--forbid-text`, leaf-`<tspan>` `--require-italic`, distinct swatches, CTM-locked SHA-256 on `--preserve-ids`, opt. `--allowed-edit-ids`, `element_mapping.svg_sha256`, opt. `--verify-rerender`.
- **Gate 3 (PDF)**: `pages == 1`; `>= 1` embedded non-Base14 font; `>= 10` chars; `>= 50%` SVG CJK retention; `width_mm` within `target_width_mm ± width_tolerance_mm`.
- **Gate 4 (PNG/PPTX)**: Opaque RGB (`RGBA`->white); `px_width >= min_px_width`; `dpi >= min_dpi - 10`; `pixel_std > 4.0`; 2-px border dark ratio `< 1.5%` (Tier-B `0.3%–1.5%`; preserve-edit warns if `> 1.5%`). PPTX: picture shape, wrapped text, optional notes, normalized timestamps.
- **Gate 5 (Chromium — 2D OBB/SAT)**:
  - *Overlap*: rotated OBB + SAT; triggers when `ox > mo`, `oy > mo`, `area > 5.0 pt²`, `ratio > 0.06` (`mo = 0.8 pt`; `2.5 pt` same-legend).
  - *Line cut*: stroke crossing `18%–82%` perpendicular interior with span `> 4.0 pt`, unless shielded by white halo painted *after* the stroke in SVG DOM order.
  - *Font floor (CTM-scaled)*: `< 6.0 pt` Tier-A; `6.0 <= pt < 7.0` Tier-B (`>= 7.0 pt` target; footnote `7.0 pt`).
  - *Clip*: outside `[-2.5, width_pt + 2.5]` or `[-2.5, height_pt + 2.5]`. *Tofu*: `.notdef` check.
- **Gate 6 (Script & Tier-B Reconciler)**: `ast.parse()`; `0` runtime installs; `0` host paths (`HOST_PATH_RE`). `parse_error` -> `blocked`; `partial_parse_error`/`partial_ocr`/`degraded_fallback` -> warning + `uncertainty`. Tier-B `provenance_reconciler`: Layer 1 raw `Decimal` reread (`source_sheet`-aware; single-row `source_row` or aggregated `source_rows`/`source_range`/`source_filter` with `aggregation` in `mean|geomean|median|sum|sd|sem|ci_low|ci_high`) + ledger check (`NA->num`, `NR-SD->num`, `rel_tol=0.04`, `abs_tol=0.25`); Layer 2 Y-tick OLS bar read-back (`|y1-y0|/|slope|`, skips `< 3` ticks, log, stacked, dual-Y); Design audit (WCAG `4.5:1`, dup IDs, hairlines `< 0.35 pt`, raw `snake_case` lint exempting filenames).

## 4. Non-Bar SVG DOM Editing Examples (`svg_edit_guard.py`)

```python
import svg_edit_guard as seg

tree, root = seg.load_svg(orig_svg)
seg.update_point(root, "pt_s04", x=248.5, y=112.0, label_id="lbl_s04", label_text="14.2")
seg.update_polyline_vertex(root, "series_line", index=2, x=248.5, y=112.0)
seg.update_heatmap_cell(root, "cell_r2_c3", fill="#2166AC", label_id="txt_r2_c3", label_text="−1.42", auto_contrast=True)
seg.update_legend_swatch(root, "leg_t1", fill="#0072B2", stroke="#1F2937")
seg.update_bar(root, "bar_t1", 28.5, baseline=270.0, px_per_unit=5.0, err_stem="err_t1",
               new_sd=1.9, label_target="lbl_t1", label_text="28.5", label_offset=None)
seg.save_svg(tree, out_svg)
diff = seg.verify_preservation_and_diff(
    orig_svg, out_svg, preserve_ids=["panel_ref"],
    allowed_edit_ids=["pt_s04", "lbl_s04", "series_line", "cell_r2_c3", "txt_r2_c3", "leg_t1", "bar_t1", "err_t1", "lbl_t1"],
    source_file="materials/revised.csv",
)
```
Error bars accept `<line>`, 2-pt `<path>`, compound I-beam `<path>`, and `<use>` caps. Curved/multi-subpath bar `<path>` elements raise `ValueError`.

## 5. Reverse-Lookup CLI

```bash
python3 "<SKILL_ROOT>/scripts/provenance_reconciler.py" --mapping /app/output/element_mapping.json --reverse-lookup --mark bar_row_2
python3 "<SKILL_ROOT>/scripts/provenance_reconciler.py" --mapping /app/output/element_mapping.json --reverse-lookup --cell "materials/data.xlsx:DoseResponse:row=2:col=mean" --input-dir /input
python3 "<SKILL_ROOT>/scripts/provenance_reconciler.py" --mapping /app/output/element_mapping.json --reverse-lookup --row 2 --input-dir /input
```

## 6. Dependencies, Fonts, Licenses & Fallbacks

- **License**: MIT (`LICENSE.txt`). Runtime: Python `>= 3.10` (offline; no `pip install`).
- **Python** (MIT/BSD/PSF/Apache; PyMuPDF dual AGPL/commercial): `matplotlib>=3.8`, `numpy>=1.24`, `lxml>=4.9`, `Pillow>=10.0`, `fonttools>=4.40`, `openpyxl>=3.1`, `xlrd>=2.0`, `python-docx>=1.0`, `python-pptx>=0.6.23`, `PyYAML>=6.0`, `PyMuPDF>=1.23`, `pdfplumber>=0.10`, `pypdf>=3.17`, `playwright>=1.40`.
- **Ubuntu/Debian**: `poppler-utils`, `tesseract-ocr`, `tesseract-ocr-chi-sim`, `librsvg2-bin`, `fontconfig`, `fonts-wqy-microhei`, `fonts-noto-cjk` *(opt.: `inkscape`, `libreoffice`)*.
- **Fonts**: Latin `Arial->Liberation Sans->Helvetica->DejaVu Sans->Noto Sans`; math/`⁻` -> `DejaVu Sans`; CJK `WenQuanYi Micro Hei->WenQuanYi Zen Hei->Noto Sans CJK SC->Noto Sans SC->Source Han Sans SC->Microsoft YaHei->SimHei`.

| Capability | Primary | Fallback | Degraded |
| --- | --- | --- | --- |
| Plotting | `matplotlib`, `numpy`, `lxml`, `Pillow` | Native Matplotlib | Core required |
| Fonts | `fonttools`, `fc-list :lang=zh` | `font_manager` + `.fonts.conf` | CFF via Chromium |
| Office | `openpyxl`, `csv`, `python-docx`, `python-pptx` | `xlrd`, `soffice`, `zipfile` | `partial_parse_error` |
| PDF | `PyMuPDF` + `pdfplumber` | `pdftotext` + `tesseract` | `partial_ocr` |
| SVG Export | `playwright` (Chromium) | `rsvg-convert->inkscape->fitz` | RGBA->white 300 DPI |
| Geom QA | `fitz` + Chromium OBB/SAT | Poppler/`pypdf` + DOM | Logs skipped backend |

## 7. Fair Baseline-vs-Skill Protocol & Determinism

1. **Identical inputs**: same prompt, raw `/input/materials/*`, `case.json`, data version, seed.
2. **Clean-dir rerun**: execute scripts in an empty `work/` dir with `--input-dir` only.
3. **Symmetric grading**: apply identical 6-gate checks & rubric weights; retain all failures/timeouts.
4. **Honest reporting**: never fabricate formal scores; label synthetic fixture tests explicitly as synthetic checks.
5. **Determinism & limits**: fixed `svg.hashsalt`, cleared PDF `Date`/`CreationDate`, normalized PPTX ZIP/`core.xml` timestamps. Known limits (`uncertainty`): low-DPI OCR ambiguity; curved `<path>` bars rejected loudly; OLS read-back skips log/stacked/dual-Y/`< 3`-tick axes.
