# `source-value-charts`

A Harbor-compliant DeepSeek Harness (`dsh`) Skill (**v2.2.0 / M5**) for **publication-grade scientific data chart generation**, **DOM-level source-preserving SVG editing**, and **primary-source PDF/table/Office figure reconstruction**.

## Architecture

- **Specification (`SKILL.md`)**: Complete workflow specification (`<= 22 KB`) with verbatim API signatures, chart-type layout margins, exception handling, and rubric-aligned quality gates, avoiding rigid custom-IR lock-in while keeping native Matplotlib 100% unconstrained.
- **Step 1 Contract, Font & Environment Probe (`scripts/probe_env.py`)**: Defensively resolves `case.json` schema aliases (including JSON-Schema `output_contract` and `optional_files`), `environment/resources.yaml`, `fc-list :lang=zh` + all-subfont `fontTools` `glyf`/CFF CJK font routing, Linux `FONTCONFIG_FILE`, Docker-safe Chromium SVG/PDF smoke probe, and early skeleton `result.json`.
- **Lossless Source Ingestion (`scripts/extract_source.py`)**: Extracts CSV/TSV (semicolon & European decimal-comma safe), XLSX/XLS (merged-cell & formula aware, full `>50`-row `Decimal` raw reread without preview truncation, colliding-column `source_sheet` disambiguation, isolated `soffice` fallback), DOCX/PPTX, JSON, SVG (XML-comment-safe), and raw PDFs (single-pass `pdfplumber` + `fitz` italic/Symbol-font `μM` reconciliation + Poppler + per-page `tesseract` OCR + continuation-table stitching) into `source_ledger.json` without fabricating `NA`/`NR` cells.
- **Composable Chart Micro-Primitives & Deterministic 16:9 PPTX (`scripts/chart_primitives.py`)**: `setup_journal_style`, `apply_axes_style`, `draw_rich_text` (post-merged `<text xml:space="preserve">` + styled `<tspan>` children, true Latin italic under `cjk=True`, zero `$...$` outlining), `annotate_stacked_above`, `add_sig_bracket`, and `save_clean_svg` (auto-unrasterizes colorbars, handles log axes + asymmetric CI + superscript `⁻` via `DejaVu Sans`, emits bidirectional `cell_to_marks`/`mark_to_cells`), plus zero-`cairosvg` `render-svg` and deterministic 16:9 PPTX card builder (`build-pptx` with action headline, KPI summary, aspect-ratio parity, and pinned metadata/ZIP timestamps).
- **Universal Source-Preserving SVG Edit Guard (`scripts/svg_edit_guard.py`)**: DOM helpers handling both bar (`<rect>`, 4-vertex `<path>`, `<g>` wraps) and **non-bar SVG edits** (`<polyline>`/`<path>` curves, `<circle>`/`<ellipse>` markers, legend swatch/label synchronization, global `<style>` CSS class updates, affine CTM, smart `<tspan>` edits, `allowed_edit_ids` locality checks, and ancestor-CTM-safe canonical SHA-256 verification preserving XML comments).
- **Tier-B Provenance Reconciler & Design Auditor (`scripts/provenance_reconciler.py`)**: Closed-loop ledger-vs-mapping and collinear Y-tick OLS bar-height read-back, `TTFont` glyph coverage audit (incl. `U+2070..U+209F`/Greek/CJK), and WCAG contrast / duplicate-ID / stroke-width design audit.
- **Hardened 6-Gate Tier-A/Tier-B QA (`scripts/verify_figure.py`)**: Independent verification across contract completeness, SVG DOM & `TTFont` typography, 4-tier PDF compliance (`fitz -> Poppler -> pypdf -> pdfplumber`), PNG/PPTX compliance, physical-`pt` Chromium 2D OBB/SAT geometry + DOM paint-order collision & `.notdef` tofu checks, script AST hygiene + Tier-B reconciliation, and structured `export_checks.json` emission.
- **References, Examples & Bundled Self-Tests**: `references/journal_styles.json`, `references/method.md`, `references/chart_patterns.md`, `examples/run_synthetic_example.py`, and bundled `tests/test_skill_selftest.py`.

## Quick Verification

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

## License

MIT License (see `LICENSE` / `LICENSE.txt`).
