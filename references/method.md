# `source-value-charts` Technical Reference & QA Thresholds (`v4.1.0`)

Offline reference for the 12-file, 4-script zero-Chromium PEP-8 package.

## 1. Four-Script Architecture

1. **`scripts/ingest.py`**: Zero-Chromium probe (`--check-chromium`), `case.json`/workorder aliases, Linux `.ttc` `.fonts.conf`, skeleton `result.json`, lossless ingest of JSON, CSV/TSV (`utf-8-sig`/UTF-16/GB18030/`;`/EU comma), XLSX/XLS (`group_summaries`, `soffice`), DOCX, PPTX (`chart*.xml`), SVG, PDF (Symbol `μM`, verbatim `work/pdf_pages/page_*.txt`, PNGs).
2. **`scripts/chart_tool.py`**: Native-Matplotlib compiler (`<= 2s`, 0 Chromium) for 8 archetypes (`bar`/`hbar`/`combo`, `line`, `heatmap`, `scatter`/OLS/volcano, `box`/`violin`, `forest`), 3-pass dry-fit + layout knobs, `80–185 L` standalone scripts. Handles `material.json`, `sample_col`, partial CI, per-series `x` + `schedule`, `<LOD`/`>ULOD`, heatmaps (`0.0`/hatched/dotted, `TwoSlopeNorm`), `update-cell --rebuild`, `render-svg`, 16:9 `build-pptx`.
3. **`scripts/svg_edit.py`**: 14-op source-preserving SVG editor (`replace_text`, `recolor`, `delete`, `add_text`, `expect`, etc.), `--require-text`/`--forbid-text`/`--require-italic`, comment/PI preservation, ancestor-CTM SHA-256 check, `rsvg-convert` -> `inkscape` -> Chromium cascade, standalone stdlib `edit_*.py`.
4. **`scripts/verify_qa.py`**: Single-pass 6-gate QA (`~0.1s` `fontTools` OBB/SAT Gate 5 + WCAG/min-stroke design audit; `--browser-qa` opt-in), `pre_ok` clean-dir `verify_rerender` (`byte_identical`/`text_equivalent`), `Decimal` L1 + L2 ruler, contract-enum `result.json`, `versions.json`, `check-revision`, `reverse-lookup`.

## 2. Six-Gate QA Thresholds (Tier-A Exit `2` vs. Tier-B Advisory)

- **Gate 1 (Contract)**: Non-empty `required_files`, UTF-8 (no BOM) JSON without placeholders, no unexpected Path-B receipts, `--forbid-text` on `*table*.json` (audit-prose stripped), `result.json` excluded from `deliverables[]`, contract `status` enum & extra keys filled, zero host paths (`C:\`/`C:/`/`/Users/`).
- **Gate 2 (SVG DOM)**: `lxml` XML, 4-num `viewBox`, unique `@id`, live `<text>`, zero `U+FFFD`/mojibake/`\mathdefault`/`<image>`, ASCII minus warn, `--require-text`/`--forbid-text`/`--require-italic`, `element_mapping` `@id` parity, CTM SHA-256 on `--preserve-ids`/`--allowed-edit-ids`.
- **Gate 3 (PDF)**: `%PDF-`, `>= 1` page, `width_mm x height_mm` vs SVG aspect (`> 15%` warn; opt. `width_bounds_mm`), embedded non-Base-14 fonts, `extractable_chars` (`0` on text SVG = Tier-A), `pdf_labels_selectable_ratio` (`< 0.5` warn; opt. CJK `>= 50%`).
- **Gate 4 (PNG/PPTX)**: PNG `>= 300x200 px`, `pixel_stddev >= 1.5` (Tier-A), `DPI >= 300` (`-1` warn); PPTX ZIP `>= 1` slide (Tier-A), `ppt/media/` warn, `16:9` check (`build-pptx` pins `(2000,1,1)` timestamps & `word_wrap`).
- **Gate 5 (Geometry)**: `fontTools` OBB/SAT overlaps, `viewBox` clip (`1.5 pt`), interior H/V cuts (`frozen_ids` & small non-bg halos exempt; subplot `patch_*` excluded; curves Tier-B), font floor (`< 5.5 pt` Tier-A, `< 4.2 pt` sup; `5.5–7.0 pt` Tier-B), Tier-B penalty `<= 12 pt` (clean `>= 88`).
- **Gate 6 (Script/Rerender/Provenance/Design)**: `ast.parse()` standalone (no BOM/banned/skill imports; host-path warn), `pre_ok` clean-dir `verify_rerender` (`SOURCE_DATE_EPOCH=946684800`, `FONTCONFIG_FILE`; `byte_identical` vs `text_equivalent`), Tier-A `NA->0` + Tier-B `Decimal` L1 (`updated_inputs/`, UTF-16/GB18030/`;` CSV) + L2 ruler, Tier-B `design_audit` (WCAG `>= 4.5:1`, min-stroke `>= 0.5 pt`, dup `@id`, aspect/fonts), `versions.json`.

## 3. Render Cascade

Matplotlib `Agg` (`svg`/`pdf`/`png`, `0` Chromium) on standard charts; `rsvg-convert` -> `inkscape` -> Chromium only for Linux CFF `.ttc` CJK PDF or Path B. Isolated `soffice`. MIT, Python `>= 3.10`, zero `cairosvg`.
