# `source-value-charts` Technical Reference & QA Thresholds (`v4.0.0`)

Offline reference for the 12-file, 4-script lean zero-Chromium PEP-8 package.

## 1. Four-Script Architecture

1. **`scripts/ingest.py`**: Zero-Chromium probe (`--check-chromium` opt-in), `case.json`/`figure-workorder.json` aliases, Linux CFF/glyf `.ttc` `.fonts.conf`, atomic skeleton `result.json`, and lossless extraction of `material.json` / nested JSON, inline markdown tables, CSV/TSV (`utf-8-sig`/UTF-16/GB18030/EU commas), XLSX/XLS (`>50`-row `group_summaries`, isolated `soffice`), DOCX, PPTX (slides + embedded `ppt/charts/chart*.xml` + notes), SVG, and PDF (`fitz` + `pdfplumber` + Symbol `mM -> μM` + `work/pdf_pages/` previews).
2. **`scripts/chart_tool.py`**: Zero-Chromium native-Matplotlib compiler (`<= 2s`) for 8 archetypes (`bar`/`hbar`/`combo`, `line`, `heatmap`, `scatter`/OLS/volcano, `box`/`violin`, `forest`), 3-pass Agg dry-fit + 14 layout override knobs, emitting clean `80–175 L` standalone scripts. Supports `material.json`, nested `sample_col`, partial-blank `ci_low`/`ci_high`, per-series `x` + `schedule` no-reading tracks, `<LOD`/`>ULOD` bounds, wide/long heatmaps (`0.0` vs hatched `reported_missing` vs dotted `absent_pair`, `TwoSlopeNorm`), wrapped `hbar`/legends, `update-cell --rebuild`, `render-svg`, and deterministic 16:9 `build-pptx`.
3. **`scripts/svg_edit.py`**: Declarative 9-op source-preserving SVG DOM editor (`apply-edit`, `inspect`, `snapshot`, `verify`), XML comment/PI preservation, ancestor-CTM SHA-256 verification, `rsvg-convert` -> `inkscape` -> Chromium cascade, and clean `edit_figure.py`.
4. **`scripts/verify_qa.py`**: Fast 6-gate QA (`~0.1s` pure-Python `fontTools` 2D OBB/SAT Gate 5 default, `--browser-qa` opt-in), `pre_ok`-gated clean-dir `verify_rerender`, `Decimal` L1 + L2 ruler read-back, contract-safe `result.json`, `check-revision`, and `reverse-lookup`.

## 2. Six-Gate QA Thresholds (Tier-A Exit `2` vs. Tier-B Advisory)

- **Gate 1 (Contract)**: Non-empty `required_files`, valid UTF-8 JSON, `result.json` excluded from `deliverables[]`, `required_result_keys` non-null, zero host paths, clean `*table*.json` (no `NA -> 0`).
- **Gate 2 (SVG DOM)**: Strict `lxml` XML, 4-num `viewBox`, `<g id>`, editable `<text>`, zero `U+FFFD`/`\mathdefault`/unexpected `<image>`, `TTFont` cmap, wrapped-text `--require-text`/`--forbid-text`/`--require-italic`, CTM-locked SHA-256 on `--preserve-ids`, optional `--allowed-edit-ids`.
- **Gate 3 (PDF)**: Page count, embedded non-Base-14 fonts, `>= 10` chars, `>= 50%` SVG CJK retention, `width_mm` tolerance.
- **Gate 4 (PNG/PPTX)**: Opaque RGB `>= 300 DPI` (`-10` tol), `pixel_std > 4.0`, border clip; PPTX picture shape, `word_wrap`, pinned ZIP timestamps `(2000,1,1)`.
- **Gate 5 (Geometry)**: Pure-Python `fontTools` 2D OBB/SAT overlaps (`x_pt`/`y_pt`/`ratio`), interior H/V cuts (`frozen_ids`/halo exempt; diagonal curves Tier-B), font floor (`< 5.5 pt` Tier-A; `5.5–7 pt` Tier-B), `viewBox` clip.
- **Gate 6 (Script & Recon)**: `ast.parse()`, zero forbidden libs/skill imports/host paths, `pre_ok`-gated clean-dir `verify_rerender` (`SOURCE_DATE_EPOCH=946684800`, `FONTCONFIG_FILE`), Tier-A `NA->0` guard, Tier-B `Decimal` L1 + L2 ruler + WCAG `4.5:1` / dup-ID / hairline audit.

## 3. Render Cascade

Direct Matplotlib `Agg` (`svg`/`pdf`/`png`, `0` Chromium) on standard charts; `rsvg-convert` -> `inkscape` -> Chromium strictly for Linux CFF `.ttc` CJK PDF or Path B export. Isolated `soffice -env:UserInstallation=file:///<tmp>`. MIT License, Python `>= 3.10`, zero `cairosvg`.
