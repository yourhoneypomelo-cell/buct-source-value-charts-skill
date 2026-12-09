# `source-value-charts`

A Harbor-compliant DeepSeek Harness (`dsh`) Skill (**v4.2.0 / M11**, 13 files `<= 620 KB`, `SKILL.md <= 15 KB`, 100% 4-space PEP-8) for **publication-grade scientific data chart generation**, **DOM-level source-preserving SVG editing**, and **primary-source PDF/table/JSON/Office figure reconstruction**.

## Architecture (Zero-Chromium Hot Path, 5 Modular Scripts)

- **Specification (`SKILL.md`, `<= 15 KB`)**: Calm, deterministic execution contract covering chart archetypes, 14 layout override knobs, open Matplotlib/Office escape hatch, scientific data rules, and verbatim CLIs.
- **Unified Probe & Lossless Ingestion (`scripts/ingest.py`)**: Zero-Chromium fast environment/font probe, `figure-workorder.json` & `output_contract` alias resolution, full `material.json` / nested JSON record tables, `task.md`/`case.json` inline tables, CSV/TSV (UTF-16/GB18030/EU decimal-comma), XLSX/XLS (colliding sheets, `>50`-row `group_summaries`, isolated `soffice`), DOCX, PPTX (slides + embedded `ppt/charts/chart*.xml` + speaker notes), SVG, and PDF (`fitz` + `pdfplumber` + Symbol `mM -> μM` + persistent `work/pdf_pages/` OCR previews).
- **Zero-Chromium Chart Compiler & Dynamic Codegen (`scripts/chart_tool.py`, `scripts/codegen.py`)**: Native Matplotlib SVG/PDF/PNG hot path (`<= 2s`, `rsvg-convert` -> `inkscape` -> Chromium fallback strictly for Linux CFF-CJK PDF), 2-pass Agg auto-layout modeling colorbars + 14 layout knobs, emitting clean `max_line_len <= 100` dynamic `--input-dir` pure-Matplotlib standalone scripts with live CSV/XLSX/JSON mutation parity. Supports `material.json`, nested independent-sample aggregation (`sample_col` + `sample_rows`), pre-reported partial-blank asymmetric CIs, per-series independent `x` + `schedule` no-reading track (`reported_missing` vs `planned_absence`) + `<LOD` qualified bounds, wide & long-table heatmaps (measured `0.0` vs hatched NA vs dotted absent pair) with true `TwoSlopeNorm(vcenter=center)`, wrapped `hbar` category labels & long series legends, numeric-x bidirectional provenance, scatter `xerr`/`yerr` + auto-OLS box, `update-cell`, and deterministic 16:9 PPTX.
- **Source-Preserving SVG DOM Editor (`scripts/svg_edit.py`)**: One-shot declarative `apply-edit` CLI (9 ops), XML comment/PI preservation, ancestor-CTM SHA-256 verification, fast `rsvg-convert`/`inkscape` -> Chromium cascade, host-path-free `edit_diff.json`, and clean `edit_figure.py`.
- **Fast 6-Gate QA & Provenance Reconciler (`scripts/verify_qa.py`)**: Pure-Python `fontTools` 2D OBB/SAT Gate 5 (`~0.1s`, `0` Chromium; `--browser-qa` opt-in), `pre_ok`-gated clean-dir `verify_rerender`, wrapped-text-safe Gate 2, `frozen_ids` Gate 5 exemption, raw `Decimal` L1 + L2 ruler read-back (`bar`/`hbar`/numeric-x/asymmetric error stems), fresh contract-safe `result.json`, `check-revision`, and `reverse-lookup`.
- **References, Examples & Self-Tests**: `references/journal_styles.json`, `references/method.md`, `references/chart_patterns.md`, `examples/run_synthetic_example.py`, and `tests/test_skill_selftest.py`.

## Quick Verification

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

## License

MIT License (see `LICENSE` / `LICENSE.txt`).
