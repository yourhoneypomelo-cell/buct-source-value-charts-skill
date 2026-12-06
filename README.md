# `source-value-charts`

A Harbor-compliant DeepSeek Harness (`dsh`) Skill (**v3.2.0 / M8**, 12 files, 100% 4-space PEP-8) for **publication-grade scientific data chart generation**, **DOM-level source-preserving SVG editing**, and **primary-source PDF/table/Office figure reconstruction**.

## Architecture (4 Clean Consolidated Scripts)

- **Specification (`SKILL.md`)**: Deterministic execution contract with verbatim CLI & `chart_spec.json`/`edit_spec.json` schemas, 8 chart archetypes, 6-checkpoint rubric, and strict Zero-Peek / HARD-STOP discipline.
- **Unified Probe & Lossless Ingestion (`scripts/ingest.py`)**: Resolves `case.json` schema aliases, probes packages/CLIs/Chromium, extracts Linux CFF/glyf `.ttc` CJK faces + `.fonts.conf`, initializes atomic skeleton `result.json`, and extracts CSV/TSV (UTF-16 & European decimal-comma safe), XLSX/XLS (colliding-sheet disambiguation, `>50`-row `group_summaries` incl. `geomean`/`ci95_log`, isolated `soffice -env:UserInstallation`), DOCX (filters tracked deletions), PPTX, JSON, SVG (layer SHA-256), and PDF (`fitz` + `pdfplumber` + Symbol `mM -> μM` reconciliation + OCR) into `source_ledger.json` with `<= 6 KB` compact stdout.
- **Declarative Partial-Evaluation Compiler (`scripts/chart_tool.py`)**: 8 scientific archetypes (`bar`/`hbar`/`combo`, `line`, `heatmap`, `scatter`/OLS/volcano, `box`/`violin`, `forest`), 5-pass in-memory Agg auto-layout, proportional DejaVu-safe horizontal/90-deg tick fitting, log10 decade locators, native italic/bold/sub/sup `<tspan>` rich text (`xml:space="preserve"`), full replicate-row provenance (`element_mapping.json`), zero-dep standalone emitted `build_figure.py`, deterministic Chromium SVG->PDF/PNG + 16:9 `build_pptx_preview`, `update-cell`, and 1-shot `run --verify`.
- **Source-Preserving SVG DOM Editor (`scripts/svg_edit.py`)**: One-shot declarative `apply-edit` CLI (9 edit ops), XML comment/PI preservation, positional selectors, ancestor-CTM tamper detection, zero `copy.deepcopy`, `edit_diff.json`, and clean emitted `edit_figure.py`.
- **6-Gate QA & Provenance Reconciler (`scripts/verify_qa.py`)**: Contract & raw `*table*.json` distractor guard, SVG DOM + `TTFont` cmap, PDF embedded-font/CJK retention, RGB PNG/PPTX, Chromium 2D OBB/SAT geometry + halo-exempt line cuts, AST hygiene + clean-dir rerender (`FONTCONFIG_FILE` forwarded), raw `Decimal` L1 + OLS L2 reconciliation, `check-revision` smuggling guard, `reverse-lookup`, and non-hollow `/app/output/` audit receipts.
- **References, Examples & Self-Tests**: `references/journal_styles.json`, `references/method.md`, `references/chart_patterns.md`, `examples/run_synthetic_example.py`, and `tests/test_skill_selftest.py`.

## Quick Verification

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

## License

MIT License (see `LICENSE` / `LICENSE.txt`).
