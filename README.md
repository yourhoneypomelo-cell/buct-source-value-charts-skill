# `source-value-charts`

A Harbor-compliant DeepSeek Harness (`dsh`) Skill for **publication-grade scientific data chart generation**, **DOM-level source-preserving SVG editing**, and **primary-source PDF/table/Office figure reconstruction**.

## Architecture

- **Thin-Prompt Contract (`SKILL.md`)**: Concise workflow instructions with verbatim API signatures and editorial rules, avoiding rigid custom-IR lock-in while keeping native Matplotlib 100% unconstrained.
- **Step 1 Contract, Font & Environment Probe (`scripts/probe_env.py`)**: Resolves `case.json` schema aliases, `environment/resources.yaml`, `fc-list` + all-subfont `fontTools` `glyf`/CFF CJK font routing, Linux `FONTCONFIG_FILE`, Docker-safe Chromium SVG/PDF smoke probe, and early skeleton `result.json`.
- **Lossless Source Ingestion (`scripts/extract_source.py`)**: Extracts CSV/TSV, XLSX/XLS (with isolated `soffice` fallback), DOCX/PPTX, JSON, SVG (XML-comment-safe), and raw PDFs (single-pass `pdfplumber` + `fitz` italic/Symbol-font `μM` reconciliation + Poppler + per-page `tesseract` OCR + continuation-table stitching) into `source_ledger.json` without fabricating `NA`/`NR` cells.
- **6 Composable Chart Micro-Primitives (`scripts/chart_primitives.py`)**: `setup_journal_style`, `apply_axes_style`, `draw_rich_text` (post-merged `<text xml:space="preserve">` + styled `<tspan>` children, zero `$...$` outlining), `annotate_stacked_above` (`offset_copy` + tight white halo), `add_sig_bracket`, and `save_clean_svg`, plus zero-`cairosvg` `render-svg` and `build-pptx` CLIs.
- **Source-Preserving SVG Edit Guard (`scripts/svg_edit_guard.py`)**: 5 DOM helpers (`load_svg`, `find_by_id`, `set_text`, `update_vertical_bar_and_errorbar`, `save_svg`) plus canonical SHA-256 preservation verification (`snapshot`/`verify`).
- **Hardened 6-Gate Tier-A/Tier-B QA (`scripts/verify_figure.py`)**: Independent verification across contract completeness, SVG DOM & leaf-`<tspan>` typography, 4-tier PDF compliance (`fitz -> Poppler -> pypdf -> pdfplumber`), PNG/PPTX compliance, physical-`pt` Chromium geometry + Text-vs-Graphic DOM paint-order collision & `.notdef` CJK tofu checks, and script AST hygiene.

## Quick Verification

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

## License

MIT License (see `LICENSE`).
