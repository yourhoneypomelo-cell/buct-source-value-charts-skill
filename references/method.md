# `source-value-charts` Methodology & Fallback Matrix (v1.5)

## 1. Architecture Overview

`source-value-charts` pairs a **Thin-Prompt Contract** with **6 Composable Scientific Micro-Primitives** and **Hardened 6-Gate Tier-A/Tier-B QA** for offline Linux Harbor containers (64 requests / 900 s / 16,384 output tokens) and local `dsh`:

1. **`scripts/probe_env.py`**: Resolves `case.json` schema aliases, `environment/resources.yaml` (excluded from `materials[]`), symlink-safe material walks, `fc-list` + all-subfont `fontTools` `glyf`/CFF CJK routing + Linux `$WORK/.fonts.conf`, Docker-safe Chromium SVG+`page.pdf()` smoke check, and early skeleton `result.json`.
2. **`scripts/extract_source.py`**: Lossless ingestion for CSV/TSV (BOM/UTF-8/GB18030/Latin-1), XLSX/XLS (`openpyxl`/`xlrd`/isolated `soffice`), DOCX/PPTX (`python-docx`/`python-pptx` + XML fallback), JSON, SVG (comment/PI-safe canonical SHA-256), and PDF (`fitz` + single-pass `pdfplumber` + Symbol-font `μM` reconciliation + Poppler `pdftotext -enc UTF-8` + per-page `tesseract` OCR `<= 6` pages + header-matched continuation-table stitching). Preserves `NA`/`NR`/`ND`/`NaN` explicitly without coercing to `0`.
3. **`scripts/chart_primitives.py`**: Exposes 6 public helpers (`setup_journal_style`, `apply_axes_style`, `draw_rich_text`, `annotate_stacked_above`, `add_sig_bracket`, `save_clean_svg`) keeping native Matplotlib unconstrained, plus zero-`cairosvg` `render-svg` (`playwright_chromium -> rsvg-convert -> inkscape -> fitz`) and `build-pptx` CLIs. `draw_rich_text()` post-merges into ONE `<text xml:space="preserve">` + styled `<tspan>` children (zero `$...$` outlining).
4. **`scripts/svg_edit_guard.py`**: 5 DOM helpers (`load_svg`, `find_by_id`, `set_text`, `update_vertical_bar_and_errorbar`, `save_svg`) + `snapshot`/`verify` CLI verifying bit-for-bit `frozen_untouched_ids` SHA-256. Raises explicit errors on `<path>`/`<g>` bars and omits axis-rescaling mutators.
5. **`scripts/verify_figure.py`**:
   - **Gate 1 (Contract & Table JSON)**: Required files/JSON valid (`result.json` excluded from `deliverables[]`), table JSON numeric leaf check.
   - **Gate 2 (SVG DOM, Typography, Legend & Preservation)**: Strict XML, `viewBox`, `>= 2` `<g id>`, `>= 6` `<text>`, `0` U+FFFD, `0` new `<image>`, `--require-text`/`--forbid-text`, leaf-`<tspan>` `--require-italic`, distinct legend swatches, `frozen_untouched_ids`, fresh `element_mapping.svg_sha256`.
   - **Gate 3 (4-Tier PDF Compliance)**: `fitz -> Poppler -> pypdf -> pdfplumber`: `pages == 1`, `>= 1` embedded font, `>= 10` chars, `>= 50%` SVG CJK retention, physical `width_mm`.
   - **Gate 4 (PNG & PPTX Compliance)**: RGBA->white, width-proportional `px_width`, `dpi >= min_dpi - 10`, `std > 4.0`, border dark Tier-A `< 1.5%` (Tier-B `0.3%–1.5%`), optional `.pptx`.
   - **Gate 5 (Physical-`pt` Chromium Geometry & CJK Tofu)**: Text overlap (`ox > 0.8 pt & oy > 0.8 pt & area > 5.0 pt² & ratio > 0.06`), Text-vs-Graphic DOM paint-order check (white halo shields earlier lines), `getScreenCTM()` physical font floor (`< 6.0 pt` Tier-A, `6.0–7.0 pt` Tier-B), clipping `> 2.5 pt`, `.notdef` CJK tofu check.
   - **Gate 6 (Script AST Hygiene & `result.json`)**: `ast.parse()`, zero installs/host paths, orthogonal `parse_status`/`case_status` (Tier-B never flips `"complete"`), `verification_proof`, `"QA_GREEN_INSPECT_ONCE_AND_STOP"`.

## 2. 12-Resource Dependency & Fallback Matrix

| Capability | Primary | Fallbacks | Behavior If Unavailable |
| --- | --- | --- | --- |
| Table & Office | `openpyxl`, `csv`, `python-docx`, `python-pptx` | `xlrd`, isolated `soffice` (`45 s`), `zipfile`/`lxml` | CSV/TSV/JSON always work |
| Raw PDF | `fitz` + single-pass `pdfplumber` | Poppler `pdftotext -enc UTF-8` + per-page `tesseract` | Sets `partial_ocr` / `degraded_fallback` |
| PDF QA (Gate 3) | `fitz` | Poppler → `pypdf` → `pdfplumber` | Tier-B `pdf_audit_backend="unavailable"` |
| Charting | `matplotlib` + `numpy` + `lxml` | Direct native Matplotlib via 6 helpers | Required for plotting |
| SVG Export (`render-svg`) | `playwright` Chromium (`DOCKER_CHROMIUM_ARGS`) | `rsvg-convert` → `inkscape` → `fitz (+ pdftoppm)` | Zero `cairosvg`; RGBA->white + `300 DPI` |
| Font & CJK | `fc-list` + `fontTools` (`glyf`/CFF) | `font_manager` + Linux `.fonts.conf` | Routes CFF CJK via Chromium; Gate 5 catches tofu |
| Geometry QA (Gate 5) | `playwright` Chromium | Gate 2 SVG DOM + Gate 4 PNG checks | Logs `browser_geometry_executed: false` |
| PPTX (`build-pptx`) | `python-pptx` | None | Invoked only when `.pptx` requested |

## 3. Reproducibility & Limitations

Generated scripts accept `--input-dir`, `--work-dir`, `--output-dir`, `--skill-root` with deterministic metadata (`svg.hashsalt`, `Date: None`, `CreationDate: None`). Known limitations logged in `uncertainty`: OCR decimals on low-DPI scans, missing system CJK fonts surfaced by Gate 5, and external `<path>`/CTM SVG bars raising explicit diagnostics in `svg_edit_guard.py` v1.5.
