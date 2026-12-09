# `source-value-charts`

A Harbor-compliant DeepSeek Harness (`dsh`) Skill (**v4.2.1 / M12**, 13 files `<= 760 KB`, `SKILL.md <= 15 KB`, 100% 4-space PEP-8) for **publication-grade scientific data chart generation**, **DOM-level source-preserving SVG editing**, and **primary-source PDF/table/JSON/Office figure reconstruction**.

## Architecture (Zero-Chromium Hot Path, 5 Modular Scripts)

- **Specification (`SKILL.md`, `<= 15 KB`)**: Calm, deterministic execution contract covering 14 chart archetypes, 14 layout override knobs, open Matplotlib/Office escape hatch, scientific data rules, and verbatim CLIs.
- **Unified Probe & Lossless Ingestion (`scripts/ingest.py`)**: Zero-Chromium fast environment/font probe, `figure-workorder.json` & `output_contract` alias resolution, full `material.json` / nested JSON record tables, `task.md`/`case.json` inline tables, CSV/TSV (UTF-16/GB18030/EU decimal-comma), XLSX/XLS (colliding sheets, `>50`-row `group_summaries`, isolated `soffice`), DOCX, PPTX (slides + embedded `ppt/charts/chart*.xml` + speaker notes), SVG (complete text/defs/clip/gradient inventory), and PDF (`fitz` + `pdfplumber` + Symbol `mM -> μM` + persistent `work/pdf_pages/` OCR previews).
- **Zero-Chromium Chart Compiler & Dynamic Codegen (`scripts/chart_tool.py`, `scripts/codegen.py`)**: Native Matplotlib SVG/PDF/PNG hot path (`<= 2s`, `rsvg-convert` -> `inkscape` -> Chromium fallback strictly for Linux CFF-CJK PDF), multi-pass Agg auto-layout modeling colorbars/risk tables + 14 layout knobs, emitting clean `max_line_len <= 100` dynamic `--input-dir` pure-Matplotlib standalone scripts with live CSV/XLSX/JSON/DOCX/PPTX mutation parity. Supports 14 publication archetypes including `volcano` (Up/Down/NS + repelled gene callouts), `km` (step-post + CI + censored ticks + aligned bottom risk table), upgraded `forest` (headers/weights/diamond/heterogeneity `I²`), `raincloud` (half-violin + mini-box + jitter + hollow `<LOD`/`>ULOD`), `roc` (live trapezoidal AUC + optional Youden), `bland_altman` (live bias + `±1.96 SD` LoA), `stacked_100`, `bar`/`hbar`/`combo`/`line`/`scatter`/`box`/`violin`/`heatmap`, nested independent-sample aggregation, independent per-series schedules, `update-cell`, and deterministic 16:9 PPTX.
- **Source-Preserving SVG DOM Editor (`scripts/svg_edit.py`)**: One-shot declarative `apply-edit` CLI (`update_bar`, `update_css_class`, `delete_node`, `add_rich_text`, `move_node`, `update_point`, `update_polyline_vertex`, `set_text`, `set_style`, `set_attr`, `translate_group`, `update_heatmap_cell`, `update_legend_swatch`, `expect`), `transform="translate"` & Bezier path geometry, dynamic `csv_ref`/`csv_bindings`, XML comment/PI preservation, ancestor-CTM SHA-256 verification, `edit_manifest.json`, and clean `edit_figure.py`.
- **Fast 6-Gate QA & Scientific Integrity Engine (`scripts/verify_qa.py`)**: Pure-Python `fontTools` 2D OBB/SAT Gate 5 (`~0.1s`, `0` Chromium; `--browser-qa` opt-in), `pre_ok`-gated clean-dir `verify_rerender`, wrapped-text-safe Gate 2, `frozen_ids` Gate 5 exemption, full L1 (CSV/EU-CSV/XLSX/JSON/DOCX/PPTX) + Extended L2 ruler read-back (bar/hbar/heatmap/stacked/dual-Y/errorbar/bulk-scatter), 0%-FP Scientific Integrity checks, fresh contract-safe `result.json`, `check-revision`, and `reverse-lookup`.
- **References, Examples & Self-Tests**: `references/journal_styles.json`, `references/method.md`, `references/chart_patterns.md`, `examples/run_synthetic_example.py`, and `tests/test_skill_selftest.py`.

## Quick Verification

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

## License

MIT License (see `LICENSE` / `LICENSE.txt`).
