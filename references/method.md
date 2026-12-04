# `source-value-charts` Methodology, Dependencies & QA Matrix (v2.0)

## 1. Architecture Overview (v2.0)

Offline pipeline: Thin-Prompt (`SKILL.md`), 6 primitives, SVG DOM guard, Tier-B reconciler, 6-gate QA:

1. `scripts/probe_env.py`: Resolves `case.json` aliases (`output_contract`/`result_schema`/`figure_spec`), `resources.yaml`, `fc-list :lang=zh` + `fontTools` `glyf`/CFF CJK routing + `$WORK/.fonts.conf`, Chromium smoke check, skeleton `result.json`, compact JSON stdout (`<=5.4 KB`).
2. `scripts/extract_source.py`: Lossless CSV/TSV (UTF-8/BOM/GB18030, decimal-comma), XLSX/XLS (merged-cell fill, uncached formula, banner/dup-header guard, 1-based rows), DOCX/PPTX, JSON, SVG (comment/PI-safe SHA-256), PDF (`fitz`+`pdfplumber`+Symbol-`μM`+Poppler+`tesseract` OCR+stitching); `missing_cells<=150`; aux failures -> `partial_parse_error`.
3. `scripts/chart_primitives.py`: 6 helpers (`setup_journal_style`, `apply_axes_style`, `draw_rich_text`, `annotate_stacked_above`, `add_sig_bracket`, `save_clean_svg`), zero-`cairosvg` `render-svg` (`playwright->rsvg-convert->inkscape->fitz`), `build-pptx` (`word_wrap`, notes, `--env-probe`). Merges `draw_rich_text()` into `<text>`+`<tspan>` (true Latin italic under `cjk=True`), unrasterizes colorbars, routes log/`U+207B` (`⁻`) via `DejaVu Sans`, writes bidirectional `element_mapping.json`.
4. `scripts/svg_edit_guard.py` (v2): `load_svg`, `find_by_id`, `find_target`, `set_text(mode="smart",span_index=...)`, `set_style_prop`, `update_bar` (`<rect>`/4-pt `<path>`/`<g>`/CTM/`<line>`/`<path>` error bars, negative-safe), `check_axis_overflow`, `save_svg`, `verify_preservation_and_diff` (CTM-locked SHA-256), `update_vertical_bar_and_errorbar`, CLI `snapshot`/`verify`.
5. `scripts/provenance_reconciler.py`: Tier-B Layer 1 ledger-vs-mapping (`NA`/`NR` traps), Layer 2 Y-tick OLS bar-height read-back (`|y1-y0|/|slope|`; auto-skips `<3` ticks, log, dual-Y, stacked), Tier-A `TTFont` glyph audit (`U+2070..U+209F`/Greek/math; CJK verified via Gate 3 PDF retention + Gate 5 Chromium `.notdef`), and Tier-B design audit (WCAG/dup-ID/hairline).
6. `scripts/verify_figure.py`: 6-gate QA + `result.json` assembler (`QA_GREEN_INSPECT_ONCE_AND_STOP`).

## 2. Dependency, Version, Install & Fallback Matrix

Runtime: **Python >= 3.10** (offline Linux/macOS/Windows; never run `pip install` during evaluation).
- Python: `pip install "matplotlib>=3.8" "numpy>=1.24" "lxml>=4.9" "Pillow>=10.0" "fonttools>=4.40" "openpyxl>=3.1" "xlrd>=2.0" "python-docx>=1.0" "python-pptx>=0.6.23" "PyYAML>=6.0" "PyMuPDF>=1.23" "pdfplumber>=0.10" "pypdf>=3.17" "playwright>=1.40" && playwright install chromium`
- System (Ubuntu/Debian): `apt-get install -y poppler-utils tesseract-ocr tesseract-ocr-chi-sim librsvg2-bin fontconfig fonts-wqy-microhei fonts-noto-cjk` *(optional: `inkscape`, `libreoffice`)*

| Capability | Primary | Fallback Chain | Degraded Behavior |
| --- | --- | --- | --- |
| Core Plotting | `matplotlib>=3.8`, `numpy>=1.24`, `lxml>=4.9`, `Pillow>=10.0` | Native Matplotlib (6 helpers) | Required core |
| Fonts & Glyphs | `fonttools>=4.40`, `fc-list :lang=zh` | `font_manager` + `.fonts.conf` | CFF via Chromium; Gate 5 `.notdef` |
| Tables & Office | `openpyxl>=3.1`, `csv`, `python-docx`, `python-pptx`, `PyYAML` | `xlrd`, isolated `soffice`, `zipfile` | Aux fail -> `partial_parse_error` |
| Raw PDF | `PyMuPDF>=1.23` + `pdfplumber>=0.10` | `pdftotext -enc UTF-8` + `tesseract` | `partial_ocr` or `degraded_fallback` |
| SVG Export | `playwright>=1.40` (`DOCKER_CHROMIUM_ARGS`) | `rsvg-convert (96dpi)->inkscape->fitz` | Zero `cairosvg`; RGBA->white + `300 DPI` |
| PDF/Geom QA | `fitz` + Chromium OBB/SAT | Poppler/`pypdf`/`pdfplumber` + DOM | Logs backend/skipped honestly |

## 3. Reusable 6-Checkpoint QA Checklist

- **Gate 1 (Contract)**: Required files non-empty; valid JSON; `result.json` excluded from `deliverables[]`; `required_result_keys` non-null; `*table*.json` numeric, 0 `--forbid-text`, 0 `NA->0`.
- **Gate 2 (SVG DOM)**: Strict XML + `viewBox`; `>=2` `<g id>`, `>=6` `<text>`; 0 `U+FFFD`/`\mathdefault`/new `<image>`; `TTFont` glyph audit (`U+2070..U+209F`/Greek/math; CJK via Gate 3/5); `--require-text`/0 `--forbid-text`; leaf-`<tspan>` `--require-italic`; distinct legend swatches; CTM-safe `frozen_untouched_ids`; fresh bidirectional `element_mapping.json`.
- **Gate 3 (PDF)**: `pages==1`, `>=1` embedded non-Base14 font, `>=10` chars, `>=50%` CJK retention, physical `width_mm`.
- **Gate 4 (PNG/PPTX)**: Opaque RGB, width-proportional `px_width`, `dpi>=min_dpi-10`, `std>4.0`, border dark `<1.5%`; PPTX picture + wrapped text + notes.
- **Gate 5 (Chromium)**: 2D OBB/SAT overlap (rotated-tick safe), legend overlap, halo-aware line-cut, font floor (`<6pt` Tier-A, `6-7pt` Tier-B), clip `<=2.5pt`, `.notdef` tofu.
- **Gate 6 (Script/Reconciler)**: `ast.parse()`, 0 installs/host paths, orthogonal `parse_status`/`case_status`, Tier-B `provenance_reconciler` + WCAG/dup-ID/hairline audit.

## 4. Multi-Archetype Chart Recipe Matrix

| Archetype | Margins & Layout | Primitives & Guardrails |
| --- | --- | --- |
| Bar / Line | `left=0.10, right=0.97, top=0.79, bottom=0.35` | `apply_axes_style`, `annotate_stacked_above`, `add_sig_bracket`, `set_gid`; `np.nan` line gaps |
| 2-Row GridSpec (`2x2`/`2x3`) | `135–175 mm` tall; `top=0.88, bottom=0.15, hspace=0.44` | Title `y=0.955`, legend `y=0.04`; ban `rasterized=True` (Gate 2 rejects new `<image>`) |
| Heatmap / H-Bar / Forest | `left=0.16..0.22, right=0.95, top=0.80, bottom=0.22` | `ax.pcolormesh`, `cmap.set_bad("#E5E7EB")` + NA hatch/label; auto-unrasterized colorbar |
| Scatter + OLS + CI | `left=0.11, right=0.96, top=0.80, bottom=0.24` | Points + CI + OLS; slope/eq + *r*/*R*²/*p*/*n* via `draw_rich_text` (no bare Arial `U+207B`) |
| Box / Violin + Jitter | `left=0.10..0.14, right=0.97, top=0.80, bottom=0.28` | `default_rng(0)` jitter, hide fliers, state `n=` & whisker definition |
| Log & Dual-Y (`twinx`) | `right=0.88`, keep `ax2.spines["right"]` & right ticks | `save_clean_svg` auto-replaces log mathtext with `DejaVu Sans` exponents |
| Source-Preserving SVG Edit | Preserve `viewBox` & ancestor transforms | `seg.load_svg->find_target->set_text(mode="smart")/update_bar/set_style_prop->verify` |
| PPTX Preview | 16:9 (`13.333x7.5 in`) | `chart_primitives.py build-pptx --png ... --pptx ... --title ... --caption ... --notes ... --env-probe ...` |

## 5. Reproducibility & Limitations

- Clean-dir safe: scripts run in an empty `work/` dir with only `--input-dir` (+ `--work-dir`/`--output-dir`/`--skill-root`), reading raw CSV/TSV/XLSX/JSON directly (avoiding 50-row `source_ledger.json` previews) and falling back to `extract_source.extract_all(input_dir)` for PDF/DOCX/PPTX; deterministic SVG/PDF metadata (`svg.hashsalt`, `Date: None`, `CreationDate: None`).
- Known limits (`uncertainty`): low-DPI PDF OCR decimals; curved/multi-subpath `<path>` bars rejected loudly by `svg_edit_guard.py`; Tier-B bar-height OLS auto-skips log/stacked/dual-Y panels.
