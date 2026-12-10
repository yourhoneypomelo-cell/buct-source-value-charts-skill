# `source-value-charts`

A Harbor-compliant DeepSeek Harness (`dsh`) Skill (**v5.0.0 / M13**, 14 files `<= 560 KB`, `SKILL.md <= 22 KB`, 100% 4-space PEP-8) for **publication-grade scientific data chart generation**, **DOM-level source-preserving SVG editing**, and **primary-source PDF/table/JSON/Office figure reconstruction**.

## Architecture (Imperative Native Matplotlib, Zero-Chromium Hot Path, 4 Modular Scripts)

- **Specification (`SKILL.md`, `<= 22 KB`)**: High-salience execution contract with verbatim inline Python/CLI APIs, 12 journal presets, 12-archetype patterns, scientific data fidelity rules (`NA`/`NR`/`ND`/`SD NR` vs true `0.0`), 6 official `ARMI:2611.000059v2` checkpoints, and Path A/B workflows.
- **Unified Probe & Lossless Ingestion (`scripts/ingest.py`)**: Zero-Chromium fast environment/font probe, `figure-workorder.json` & `output_contract` alias resolution, full `material.json` / nested JSON record tables, `task.md`/`case.json` inline tables, CSV/TSV (UTF-16/GB18030/EU decimal-comma), XLSX/XLS (colliding sheets, `>50`-row `group_summaries`, isolated `soffice`), DOCX, PPTX (slides + embedded charts + notes), SVG inventory, and multi-page PDF (`fitz` + `pdfplumber` + Symbol `mM -> μM` + persistent `work/pdf_pages/` OCR previews + direct SHA-256 printout).
- **Imperative Scientific Chart Helpers & Clean AST Inliner (`scripts/chart_kit.py`)**: Composable publication-grade Matplotlib primitives (`setup_journal_style`, `apply_axes_style`, `assign_series_colors`, `draw_rich_text`, `add_sig_bracket`, `add_clean_colorbar`, `add_figure_footnote`, `plot_grouped_bars`, `plot_lines_ci`, `plot_heatmap`, `plot_scatter_ols`, `summarize_nested_samples`, `save_clean_svg`, `build_pptx_preview`, `update-cell`), zero-Chromium SVG/PDF/PNG hot path (`rsvg-convert` -> `inkscape` -> Chromium strictly for Linux CFF-CJK PDF), and clean AST helper inliner (zero `base64+zlib` dropper; emits readable 4-space standalone `<OUT>/*.py` scripts).
- **Source-Preserving SVG DOM Editor (`scripts/svg_edit.py`)**: One-shot declarative `apply-edit` CLI (`update_bar`, `update_point`, `update_polyline_vertex`, `update_heatmap_cell`, `update_legend_swatch`, `set_text`, `set_style`, `set_attr`, `translate_group`), XML comment/PI preservation, ancestor-CTM canonical SHA-256 verification, `edit_diff.json`, and standalone `edit_figure.py`.
- **Fast 6-Gate QA & Provenance Verifier (`scripts/verify_qa.py`)**: Pure-Python `fontTools` 2D OBB/SAT Gate 5 (`~0.1s`, `0` Chromium, exact Chrome-parity CJK & rotated-tick bounding boxes; `--browser-qa` opt-in), `pre_ok`-gated clean-dir `verify_rerender`, L1/L2 numeric & visual-geometry reconciliation, 6 official `ARMI:2611.000059v2` checkpoints, 5 Path-A audit receipts (`datamap.csv`, `provenance_summary.md`, `mapping_validation.json`, `versions.json`, `export_checks.json`), fresh contract-safe `result.json`, `check-revision`, and `reverse-lookup`.
- **References, Examples & Self-Tests**: `references/journal_styles.json`, `references/method.md`, `references/chart_patterns.md`, `examples/synthetic_minimal_example.md`, `examples/synthetic_table.json`, `examples/run_synthetic_example.py`, and `tests/test_skill_selftest.py`.

## Quick Verification

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_public_smoke.py -v
```

## License

MIT License (see `LICENSE` / `LICENSE.txt`).
