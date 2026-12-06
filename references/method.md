# `source-value-charts` Technical Reference & QA Thresholds (`v3.2.0`)

Offline reference for the 12-file, 4-script clean 4-space PEP-8 package.

## 1. Consolidated 4-Script Architecture

1. **`scripts/ingest.py`**: Resolves `case.json` aliases (`output_contract`/`result_schema`/`figure_spec`/template dicts), probes packages/CLIs/Chromium, extracts Linux CFF/glyf `.ttc` CJK faces + `.fonts.conf`, writes `work/env_profile.json`, `work/output_contract.snapshot.json`, `work/source_ledger.json`, and skeleton `output/result.json`. Handles CSV/TSV (`utf-8-sig`/UTF-16/GB18030/EU decimal-comma), XLSX/XLS (merged fill, colliding sheets, `>50`-row `group_summaries` incl. `geomean`/`ci95_log`, isolated `soffice -env:UserInstallation`), DOCX (filters tracked deletions), PPTX, JSON, SVG (layer SHA-256), and PDF (`fitz` + `pdfplumber` + Symbol `mM -> μM` + scanned & hybrid embedded-image `tesseract` OCR). Prints `<= 6 KB` compact stdout.
2. **`scripts/chart_tool.py`**: Declarative partial-evaluation Matplotlib compiler covering 8 archetypes (`bar`/`hbar`/`combo`, `line`, `heatmap`, `scatter`/OLS/volcano, `box`, `violin`, `forest`). Performs 3-pass in-memory Agg auto-layout, 28-digit `Decimal` table aggregation (`mean`/`geomean`/`median`, `sd`/`sem`/`ci95`/`ci95_log`), Linux CFF `.ttc` `addfont()` before `ttflist`, single-anchor `<tspan xml:space="preserve">` rich text + `*GENE*` italic axis ticks, unrasterized vector heatmaps with WCAG contrast, matched `twinx`/colorbar tick sizes, clean SVG XML (`LF`-only, zero `ns2:`, `data-layer="panel"`, `data-value="0.0"`, `DejaVu Sans` first for `U+2070..209F`), Chromium `in`-unit PDF+PNG export, deterministic 16:9 `build_pptx_preview` (`word_wrap=True`), `update-cell --rebuild`, and 1-shot `run --spec ... --verify`. Emits clean zero-dep pure-Matplotlib standalone scripts.
3. **`scripts/svg_edit.py`**: Declarative `apply-edit --spec <edit_spec.json> [--verify]` plus `inspect`, `snapshot`, `verify` CLIs. 9 ops (`update_bar`, `update_point`, `update_polyline_vertex`, `update_heatmap_cell`, `update_legend_swatch`, `set_text`, `set_style`, `set_attr`, `translate_group`), XML comment/PI preservation, positional selectors, ancestor-CTM tamper check, zero `copy.deepcopy`, host-path-free `edit_diff.json`, clean emitted `edit_figure.py`.
4. **`scripts/verify_qa.py`**: Default 6-gate `verify`, `check-revision` (smuggling guard + unaffected SVG/CTM check), and `reverse-lookup`. Emits `work/qa_report.json`, `output/export_checks.json`, `output/result.json`, `verified_summary` on green pass, and non-hollow Path A receipts (`rerender_check.json`, `source_audit.json`, `mark_recovery.json`, `versions.json`, `provenance_summary.md`).

## 2. Artifact Schemas

### `output/element_mapping.json`
```json
{"schema_version":"1.1","svg_file":"figure.svg","svg_sha256":"<64-hex>","dom_verified_count":2,
 "marks":[{"svg_id":"panel_a_bar_s0_c0","panel":"panel_a","kind":"bar","layer":"data","series":"Control",
  "value":1.0,"raw_value":"1","source_file":"materials/data.xlsx","source_sheet":"Assay","source_row":2,"source_col":"mean"}],
 "cell_to_marks":{"materials/data.xlsx|Assay|2|mean":["panel_a_bar_s0_c0"]},
 "mark_to_cells":{"panel_a_bar_s0_c0":["materials/data.xlsx|Assay|2|mean"]}}
```
Both `marks` and legacy `elements` are accepted. True `0.0` is preserved verbatim (`is not None`); `NA`/`NR` binds `"value": null`. Aggregated marks (`>50` rows) include `source_rows` + `aggregation`.

### Path B `work/edit_spec.json`
```json
{"source_svg":"materials/input.svg","out_svg":"figure_edited.svg","out_pdf":"figure_edited.pdf",
 "out_png":"figure_edited.png","dpi":300,"preserve_ids":["panel_ref"],
 "allowed_edit_ids":["bar_t1","err_t1","lbl_t1"],"edit_diff":"edit_diff.json","emit_script":"edit_figure.py",
 "ops":[{"op":"update_bar","target":"bar_t1","new_value":28.5,"baseline":270.0,"px_per_unit":5.0,
  "orientation":"v","err_target":"err_t1","new_sd":1.9,"label_target":"lbl_t1","label_text":"28.5"}]}
```

## 3. Six-Gate QA Thresholds (Tier-A Exit `2` vs. Tier-B Advisory)

- **Gate 1 (Contract)**: Non-empty `required_files`, valid UTF-8 JSON, `result.json` excluded from `deliverables[]`, `required_result_keys` non-null, zero host paths, clean `*table*.json` (audit prose keys exempted from `--forbid-text`, zero `NA -> 0`).
- **Gate 2 (SVG DOM)**: Strict `lxml` XML, 4-num `viewBox`, `<g id>`, editable `<text>`, zero `U+FFFD`/`\mathdefault`/unexpected `<image>`, `TTFont` cmap (`U+2070..209F`, Greek, math), `--require-text`/`--forbid-text`/`--require-italic`, CTM-locked SHA-256 on `--preserve-ids`, optional `--allowed-edit-ids`.
- **Gate 3 (PDF)**: Expected page count, embedded non-Base-14 fonts, `>= 10` chars, `>= 50%` SVG CJK retention, `width_mm` within tolerance.
- **Gate 4 (PNG/PPTX)**: Opaque RGB `>= 300 DPI` (`-10` tol), `pixel_std > 4.0`, border clip; PPTX XML with picture shape, `word_wrap`, pinned ZIP times `(2000,1,1)`.
- **Gate 5 (Chromium)**: 2D OBB/SAT overlaps (incl. multi-line siblings), interior line/errbar cuts (halo exempt; diagonal `curve_segment` Tier-B), CTM font floor (`< 5.5 pt` Tier-A; `5.5–7 pt` Tier-B), `viewBox` clip, `.notdef` tofu.
- **Gate 6 (Script & Recon)**: `ast.parse()`, zero forbidden libs/skill imports/installs/host paths, clean-dir `verify_rerender` (`SOURCE_DATE_EPOCH=946684800`, `FONTCONFIG_FILE` forwarded), Tier-B L1 raw `Decimal` + L2 OLS read-back (skips log categorical-x) + WCAG `4.5:1` / dup-ID / hairline audit.

## 4. Utility CLIs & Fallbacks

```bash
python3 "<SKILL_ROOT>/scripts/ingest.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton
python3 "<SKILL_ROOT>/scripts/chart_tool.py" run --spec "<WORK>/chart_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --meta-json "<WORK>/result_meta.json" --verify
python3 "<SKILL_ROOT>/scripts/chart_tool.py" render-svg --svg "<OUT>/fig.svg" --png "<OUT>/fig.png" --pdf "<OUT>/fig.pdf" --dpi 300
python3 "<SKILL_ROOT>/scripts/chart_tool.py" build-pptx --png "<OUT>/fig.png" --out "<OUT>/deck.pptx" --title "..." --kpi "n=6"
python3 "<SKILL_ROOT>/scripts/chart_tool.py" update-cell --source "<IN>/materials/data.csv" --row 2 --col mean --value 24.6 --spec "<WORK>/chart_spec.json" --rebuild --out-record "<OUT>/update_record.json"
python3 "<SKILL_ROOT>/scripts/svg_edit.py" apply-edit --spec "<WORK>/edit_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --verify
python3 "<SKILL_ROOT>/scripts/verify_qa.py" check-revision --before-svg "<WORK>/b.svg" --after-svg "<OUT>/fig.svg" --before-mapping "<WORK>/bm.json" --after-mapping "<OUT>/element_mapping.json" --change-record "<OUT>/update_record.json"
python3 "<SKILL_ROOT>/scripts/verify_qa.py" reverse-lookup --mapping "<OUT>/element_mapping.json" --query "panel_a_bar_s0_c0"
```

- **License**: MIT (`LICENSE.txt`), offline Python `>= 3.10`, zero `pip install`, zero native `libcairo` wrapper.
- **Render cascade**: `playwright` Chromium (`in`-unit single-pass PDF+PNG) -> `rsvg-convert` -> `inkscape` -> `pdftoppm`.
- **Office fallback**: `soffice -env:UserInstallation=file:///<tmp>` (exit-81 retry).
