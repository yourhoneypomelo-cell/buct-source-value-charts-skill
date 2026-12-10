# `source-value-charts` Technical Reference (`v5.0-lite`)

## 1. Architecture (4 Scripts + Selftest)

1. **`scripts/ingest.py`**: Unified probe + extractor (0 Chromium). Resolves `case.json` aliases & `_CONTRACT_META`; writes skeleton `result.json` + `output_contract.snapshot.json`; extracts CSV/TSV (`utf-8-sig`/UTF-16/EU), XLSX/XLS/ODS, DOCX/PPTX, JSON, SVG, PDF (`fitz`+`pdfplumber`+Symbol `μM`), `<400`-char OCR, lazy `.ttc` `TTFont`, decoupled `needs_cjk`.
2. **`scripts/chart_kit.py`**: Native Matplotlib helpers + clean AST inliner (`# --- Inlined standalone helpers ---`, 0 droppers). CLIs: `build-pptx`, `update-cell`, `inline-script`, `render-svg`.
3. **`scripts/svg_edit.py`**: 9-op source-preserving SVG DOM editor (`apply-edit`, `inspect`, `snapshot`, `verify`); keeps comments/PIs/`viewBox`/CTMs; exports via `rsvg-convert->inkscape->Chromium->fitz`; emits `<OUT>/edit_figure.py`.
4. **`scripts/verify_qa.py`**: 6-gate QA, pure-Python `fontTools` OBB/SAT Gate 5 (`~0.1 s`; `--browser-qa` opt-in), L1/L2 reconciler, `check-revision`, `reverse-lookup`, 6 `ARMI:2611.000059v2` checkpoints, `pre_ok` rerender, Path-A 5 receipts, `STATUS: QA_GREEN | VERIFY_RC=0 | QA_GREEN_HARD_STOP`.
5. **`tests/test_skill_selftest.py`**: Offline unit & Linux mock tests.

## 2. Schemas & Path-A 5 Receipts

- **`work/`**: `output_contract.snapshot.json`, `env_profile.json`, `source_ledger.json`. Scripts read CSV/XLSX/JSON dynamically from `input_dir / "materials/..."`.
- **`output/element_mapping.json`**: `{schema_version:"2.1", svg_file, svg_sha256, total_svg_groups, svg_layers[], dom_verified_count, marks[{svg_id, layer, panel, series, source_file, source_sheet, source_row, source_col, value, sd}], cell_to_marks, mark_to_cells}`. `value: null` (`NA`), `value: 0.0` (`data-value="0.0"`), pooled `source_rows`/`aggregation`.
- **`output/edit_diff.json`**: `{orig_svg, edited_svg, source_file, preserve_ids[], allowed_edit_ids[], preserved_ok, viewbox_changed, preserved_hashes, changed_elements[], violations[]}`.
- **`output/export_checks.json` vs `result.json["export_checks"]`**: Full 6-gate report vs flat summary (`file`, `svg_valid`, `svg_text_count`, `svg_layers`, `pdf_valid`, `pdf_width_mm`, `pdf_fonts_count`, `png_valid`, `png_dpi`, `png_px`, `png_non_blank`, `blank_band_pct`).
- **Path-A-Only 5 Receipts** (omitted on Path B): `rerender_check.json`, `source_audit.json` (L1), `mark_recovery.json` (L2), `versions.json` (`source_date_epoch: 946684800`, portable `rerun_command`), `provenance_summary.md` (`<= 1,500 B`).
- **`output/result.json`**: `case_id`, `status`, `case_status`, `parse_status`, `deliverables[]` (excl. `result.json`), `exported_files`, `sources`, `editable_source`, `element_mapping`, flat `export_checks`, `verification`, `verification_proof.six_checkpoints`: `scientific_entities`, `spatial_relations`, `data_encoding`, `legend_annotations`, `editable_source`, `export_format`.

## 3. Six-Gate Thresholds (Tier-A Exits `2`; Tier-B Advisory)

- **Gate 1 (Contract)**: `required_files` non-empty; UTF-8 JSON; `result.json` excluded from `deliverables[]`; `STRICT_NONEMPTY_KEYS`; `*table*.json` clean (0 forbidden, 0 `NA->0`).
- **Gate 2 (SVG)**: Valid XML, 4-num `viewBox`, `>=2` `<g id>`, `>=6` `<text>`, 0 `U+FFFD`/`\mathdefault`/new `<image>`, `TTFont` cmap, `--require-text`/`--forbid-text`/`--require-italic`, CTM SHA-256 on `--preserve-ids`, `element_mapping.svg_sha256`.
- **Gate 3 (PDF)**: `pages==1`, `>=1` embedded non-Base-14 font, `>=10` chars, `>=50%` SVG CJK retention, `width_mm` tol, pinned dates (`D:20000101000000Z`).
- **Gate 4 (PNG/PPTX)**: Opaque RGB (`>=300 DPI`, `pixel_std>4.0`, border dark `<1.5%`); PPTX 16:9 XML, picture, `word_wrap`, pinned ZIP dates.
- **Gate 5 (Geometry)**: Pure-Python `fontTools` OBB/SAT (`~0.1 s`, 0 Chromium; `--browser-qa` opt-in): overlaps, cuts (halo), `<6.0 pt`, clip, `.notdef`.
- **Gate 6 (Script/Recon)**: `ast.parse()`, 0 installs/host paths/droppers, line `<=300` chars, `le2<=12%`; `pre_ok` rerender (`SKILL_ROOT=""`, `SOURCE_DATE_EPOCH=946684800`); Tier-B L1 `Decimal` + L2 OLS/heatmap/errorbar + WCAG/dup-ID/hairline.

## 4. CLIs, Dependencies & Readability Lock

```bash
python3 "<SKILL_ROOT>/scripts/svg_edit.py" inspect --svg /input/materials/input.svg
python3 "<SKILL_ROOT>/scripts/svg_edit.py" apply-edit --spec /app/work/edit_spec.json --input-dir /input --work-dir /app/work --output-dir /app/output --meta /app/work/result_meta.json
python3 "<SKILL_ROOT>/scripts/chart_kit.py" update-cell --source /input/materials/data.csv --row 4 --col mean --value 52.0 --out /app/work/data_rev.csv --out-record /app/output/update_record.json
python3 "<SKILL_ROOT>/scripts/verify_qa.py" check-revision --before-svg /app/work/before.svg --after-svg /app/output/figure.svg --before-mapping /app/work/m0.json --after-mapping /app/output/element_mapping.json --change-record /app/output/update_record.json
python3 "<SKILL_ROOT>/scripts/verify_qa.py" reverse-lookup --mapping /app/output/element_mapping.json --query "bar_row_2"
```
- **MIT (`LICENSE.txt`), Python `>= 3.10`**: `matplotlib`, `numpy`, `lxml`, `Pillow`, `fonttools`, `openpyxl`, `xlrd`, `python-docx/pptx`, `PyYAML`, `PyMuPDF`, `pdfplumber`, `pypdf` (opt. `scipy`, `playwright`; 0 `libcairo` wrapper).
- **Fonts & Fallbacks**: Latin `Arial->Liberation Sans->Helvetica->DejaVu Sans`; `⁻`->`DejaVu Sans`; CJK `WQY->Noto Sans CJK SC->Source Han Sans SC->Microsoft YaHei->SimHei` (CFF via Chromium); Office `xlrd`/`soffice`; PDF `pdftotext`+`tesseract` (`<400`).
- **Readability Lock**: Bundled & emitted `.py` enforce 4-space PEP-8 (`le2<=12%`, `le3<=25%`, `avg_len>=4.85`, `<=300` chars/line, 0 tabs/E731/droppers/`np.float64(` reprs). Visual & raw SVG XML audit mandatory.
