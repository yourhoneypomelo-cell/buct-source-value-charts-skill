# `source-value-charts`

A Harbor-compliant DeepSeek Harness (`dsh`) Skill for **publication-grade scientific data chart generation**, **DOM-level source-preserving SVG editing**, and **primary-source PDF/table/Office figure reconstruction**.

## Architecture

- **Thin-Prompt Contract (`SKILL.md`)**: Concise workflow instructions with verbatim API signatures, chart-type layout margins, and editorial rules, avoiding rigid custom-IR lock-in while keeping native Matplotlib 100% unconstrained.
- **Step 1 Contract, Font & Environment Probe (`scripts/probe_env.py`)**: Defensively resolves `case.json` schema aliases, `environment/resources.yaml`, `fc-list :lang=zh` + all-subfont `fontTools` `glyf`/CFF CJK font routing, Linux `FONTCONFIG_FILE`, Docker-safe Chromium SVG/PDF smoke probe, and early skeleton `result.json`.
- **Lossless Source Ingestion (`scripts/extract_source.py`)**: Extracts CSV/TSV (decimal-comma safe), XLSX/XLS (merged-cell & formula aware + isolated `soffice` fallback), DOCX/PPTX, JSON, SVG (XML-comment-safe), and raw PDFs (single-pass `pdfplumber` + `fitz` italic/Symbol-font `μM` reconciliation + Poppler + per-page `tesseract` OCR + continuation-table stitching) into `source_ledger.json` without fabricating `NA`/`NR` cells.
- **6 Composable Chart Micro-Primitives (`scripts/chart_primitives.py`)**: `setup_journal_style`, `apply_axes_style`, `draw_rich_text` (post-merged `<text xml:space="preserve">` + styled `<tspan>` children, true Latin italic under `cjk=True`, zero `$...$` outlining), `annotate_stacked_above`, `add_sig_bracket`, and `save_clean_svg` (auto-unrasterizes colorbars, handles log axes + superscript `⁻` via `DejaVu Sans`, emits bidirectional `cell_to_marks`/`mark_to_cells`), plus zero-`cairosvg` `render-svg` and `build-pptx` CLIs.
- **Universal Source-Preserving SVG Edit Guard (`scripts/svg_edit_guard.py`)**: DOM helpers (`load_svg`, `find_by_id`, `find_target`, `set_text`, `set_style_prop`, `update_bar`, `check_axis_overflow`, `save_svg`, backward alias `update_vertical_bar_and_errorbar`) handling `<rect>`, 4-vertex `<path>`, `<g>` wraps, affine CTM, smart `<tspan>` edits, CSS styles, and ancestor-CTM-safe canonical SHA-256 verification (`snapshot`/`verify`).
- **Tier-B Provenance Reconciler & Design Auditor (`scripts/provenance_reconciler.py`)**: Closed-loop ledger-vs-mapping and collinear Y-tick OLS bar-height read-back, `TTFont` glyph coverage audit (incl. `U+2070..U+209F`/Greek/CJK), and WCAG contrast / duplicate-ID / stroke-width design audit.
- **Hardened 6-Gate Tier-A/Tier-B QA (`scripts/verify_figure.py`)**: Independent verification across contract completeness, SVG DOM & `TTFont` typography, 4-tier PDF compliance (`fitz -> Poppler -> pypdf -> pdfplumber`), PNG/PPTX compliance, physical-`pt` Chromium 2D OBB/SAT geometry + DOM paint-order collision & `.notdef` tofu checks, and script AST hygiene + Tier-B reconciliation.

## Quick Verification

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

## License

MIT License (see `LICENSE`).
