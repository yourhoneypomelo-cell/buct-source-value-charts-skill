# `source-value-charts`

A Harbor-compliant DeepSeek Harness (`dsh`) Skill (**v6.0.0 / M14**, 11 files `<= 290 KB`, `SKILL.md <= 9 KB`, 100% 4-space PEP-8) for **publication-grade scientific data chart generation**, **DOM-level source-preserving SVG editing**, and **primary-source PDF/table/JSON/Office figure reconstruction**.

## Architecture (Lean Hybrid 4-CLI Boundary, Zero Imported Libraries, Open Native Matplotlib Fallback)

- **Specification (`SKILL.md`, `<= 9 KB`)**: Calm, self-contained 3-step workflow pairing a compact JSON-spec fast path (`render_chart.py --verify`) with a zero-restriction open native Matplotlib escape hatch (`DejaVu Sans` first, `layout="constrained"`, Okabe-Ito palette), missingness (`NA`/`NR`/`ND`/`<LOD`) vs true `0.0` fidelity rules, nested biological replicate aggregation, vector heatmap/colorbar rules, and Path-B 11-op SVG editing.
- **Unified Probe & Lossless Ingestion CLI (`scripts/ingest.py`)**: Zero-Chromium environment/font probe, `case.json` contract alias resolution, `--init-result` partial skeleton init, `--grep` / `--page` targeted PDF/document retrieval, CSV/TSV (UTF-16/GB18030/EU decimal-comma), XLSX/XLS/ODS, DOCX/PPTX, nested JSON tables, SVG inventory, and multi-page PDF (`fitz` + `pdfplumber` + Symbol `mM -> μM` + OCR).
- **Compact Spec-to-Chart Codegen CLI (`scripts/render_chart.py`)**: Pure black-box CLI (never imported by generated scripts) compiling compact multi-panel JSON specs (`bar`, `grouped_bar`, `hbar`, `line`, `scatter_ols`, `heatmap`, `box`, `violin`, CJK `.ttc`/`rsvg-convert`, deterministic 16:9 PPTX) into clean standalone live-reading Matplotlib `build_*.py` scripts (`0` skill imports, `0` droppers) and optional 1-shot `--verify` QA.
- **Source-Preserving SVG DOM Editor CLI (`scripts/svg_edit.py`)**: One-shot declarative `apply-edit` CLI supporting 11 ops (`update_bar`, `update_point`, `update_polyline_vertex`, `update_heatmap_cell`, `update_legend_swatch`, `set_text`, `set_style`, `set_attr`, `translate_group`, `delete_node`, `add_rich_text`), XML comment/PI preservation, ancestor-CTM canonical SHA-256 verification, `edit_diff.json`, `edit_record.md`, and standalone `edit_figure.py`.
- **Read-Only Multi-Gate QA Verifier CLI (`scripts/verify_qa.py`)**: Strictly read-only toward deliverables; calibrated Two-Tier QA (Tier-A exit `2` blockers vs Tier-B non-blocking stdout `advisories[]`), pure-Python `fontTools` 2D OBB/SAT geometry (`0` Chromium), clean-dir rerender verification, L1/L2 provenance reconciliation, compact `export_checks.json` + Path-A `datamap.csv` + `result.json`, plus helper subcommands `update-cell`, `check-revision`, `reverse-lookup`, and `build-pptx`.
- **References, Synthetic Fixtures & Self-Tests**: `references/method.md` (CLI flags, schemas, self-contained Linux CFF-CJK & deterministic 16:9 PPTX recipes, Two-Tier QA table), `examples/synthetic_happy.json`, `examples/synthetic_bad_spec.json`, `tests/test_skill_selftest.py`, `LICENSE.txt`, and `GITHUB_URL.txt`.

## Quick Verification

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_public_smoke.py -v
```

## License

MIT License (see `LICENSE` / `LICENSE.txt`).
