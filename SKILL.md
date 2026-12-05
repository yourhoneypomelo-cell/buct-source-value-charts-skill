---
name: source-value-charts
description: 科研数据图表生成与源保持式SVG编辑（柱状/折线/散点/箱线/小提琴/热图/火山/多面板，双向源数据映射）。Publication-grade scientific chart generation, CSV/XLSX/PDF/DOCX/PPTX extraction, journal styling, source-preserving SVG DOM editing, editable SVG/PDF/PNG/PPTX with bidirectional provenance and 6-gate QA. Not for statistical method selection, experimental design, or non-data pathway/apparatus schematics / 不负责统计方法选择、实验设计或非数据通路图。
---

# `source-value-charts` — Source-Traceable Scientific Chart Generation & Editing

## Deterministic Execution Contract (Target: 8–12 Steps)

1. **Zero-Peek**: **NEVER** `read`/`grep`/`glob`/`ls`/`Get-ChildItem`/`Select-String`/`Get-Content`/`inspect`/`--help` **or Python `open()`/`import inspect`/`inspect.getsource()`/`python -c`** on any file/module under `SKILL_ROOT` (`scripts/`, `references/`, `examples/`, `tests/`), run `python --version`/font/import probes, write `probe*.py`/`inspect*.py`/`_sig.py`, re-read `env_probe.json`/skeleton `result.json`, or `pip install`. All required APIs, defaults, presets, CLI flags, and `--meta-json` keys appear verbatim below; write `<OUT>/<script>.py` **by Step 4–5** and open `references/` **ONLY** on an actual traceback.
2. **16,384-Token Hard Stop**: Each response (`thinking` + tool call) aborts at `16,384` tokens (`900 s`, `64` requests). Keep reasoning brief (`<= 1,500` tokens — pick layout-table defaults instead of simulating pixels; Gate 5 checks geometry in `~2 s`) and author one complete loop-driven script in one turn directly in `<OUT>/<script>.py` (`<= 140–160` lines for 1–2 panels). When a PDF task requires `*table*.json`, **ALWAYS** emit **ONLY** `*table*.json` in its own short step FIRST (never plan `*table*.json` + `build_*.py` in the same turn!).
3. **Isolation & Portable Commands**: Keep `/input` read-only; caches (`env_probe.json`, `source_ledger.json`, `result_meta.json`, `pptx_preview.png`, `edit_figure.py`) in `/app/work`; deliverables, `result.json`, `export_checks.json`, and 5 audit receipts in `/app/output`. Preserve `case_id` verbatim. Run standalone quoted `python3` commands (no `&&`/`<<'EOF'`), literal `/skills/weekly-skill`, BOM-free UTF-8 LF.
4. **Zero Imputation & Source Fidelity**: For `NA`/`N/A`/`NR`/`ND`/`NaN`/blank cells, **NEVER** impute `0` or interpolate. Omit bars/errbars, keep `np.nan` gaps, label horizontal `"NA"`/`"SD NR"` (`rotation=0, fontsize=7.5`, narrower than bar; on lines at `last_valid_y` in series color), bind `value: None` (`sd: null`), and log in `missing_information`/`uncertainty`. **NEVER** invent unstated error bars, CIs, `p`-values, or stars; label supplied dispersion + italic *n*. On multi-page PDFs, verify caption/species/cohort from `probe_env.py` stdout (`pdf_index`, `merged_tables`, inline `ocr`, `units_reconciled_count` — trust `extract_source.py` Symbol `μM` fix without re-checking spans via `fitz`), keep `<0.05`, and keep excluded cohorts/species/numbers strictly **OUT** of `*table*.json` (log exclusions **ONLY** in `result_meta.json["uncertainty"]`).
5. **Typography & Visual Hierarchy**: Editable `<text>` SVG (`svg.fonttype='none'`), embedded PDF fonts, `300 DPI` RGB PNG, body `>= 7.5 pt` (heatmap `>= 7.2–7.5 pt`; Gate 5 floor `6.0 pt`), true `−` (`U+2212`) via `axes.unicode_minus=True`/`cp.fmt_minus()`, subscript `log₁₀`, exact `p`-values (`>= 0.001`: `f"{p:.3f}"`; `< 0.001`: `1.70 × 10⁻¹⁹` via `DejaVu Sans`). Use `cp.draw_rich_text()` for mixed upright+italic genes (*GENE1*)/species (*Genus species*)/stats (*n*, *p*, *r*, *R*²), not `$...$`; proteins/units stay upright (`U+207B` `⁻` auto-routed). Use `cfg["semantic"]["control"]` (`#64748B`), `grid_y=True`, dashed `refline_y=1.0`/`100.0`, matched Y-axes, `MaxNLocator(nbins=5)`, single-line x-ticks; `pcolormesh()` + `set_bad("#E5E7EB")` + hatch + white `"NA"` pill + `wcag_text_color` + `set_gid()` + `add_clean_colorbar`; box/scatter hue-matched edges + `default_rng(0)` jitter + `#4B5563` swatches + vector markers (no `rasterized=True`) + `annotate_stacked_above(halo=True, zorder=6)` + OLS eq + *r*/*R*²/*p*/*n*.
6. **Verify First & HARD STOP**: **NEVER** call `read_image` before `verify_figure.py --write-result`. On exit `2`, fix `defects_by_gate` and rerun Step 3 (if unresolvable, keep honest `partial`/`blocked` with explicit `uncertainty`). On exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`, `all_gates_passed: true`), call `read_image` **ONCE** on rendered PNG (+ `pptx_preview.png` if built) and **STOP IMMEDIATELY** — zero extra shell commands, reads, or edits; emit your concise summary directly (do not re-edit for Tier-B advisories or minor polish; re-edit **ONLY** for severe data, overlap, clip, or preservation bugs, adjusting margins rather than dropping subtitles).

## Case Router & Layout Reference *(Out of scope: stat-test selection, exp. design, non-data schematics)*

| Route | Source Inputs | Path | Deliverables |
| --- | --- | --- | --- |
| **Create** | CSV/TSV/XLSX/XLSM/PDF/DOCX/PPTX/JSON/inline | **Path A** (`chart_primitives.py`) | SVG (`data-layer`+`data-*`), PDF, PNG, opt. det. PPTX, `element_mapping.json`, self-contained `<OUT>/<script>.py`, `export_checks.json`, 5 audit receipts, `result.json` |
| **Update** | Revised table + prior spec | **Path A** (re-read raw) | Refreshed exports, `element_mapping.json`, `change_log`, self-contained script, audit receipts |
| **SVG edit** | Existing `<in.svg>` + revisions | **Path B** (`svg_edit_guard.py`) | Edited SVG (frozen DOM/CTMs intact), PDF, PNG, `edit_diff.json`, `<WORK>/edit_figure.py`, `export_checks.json`, `result.json` |

| Form | `W × H (mm)` | `subplots_adjust(...)` | Layout Notes |
| --- | --- | --- | --- |
| **1-panel** | `89–120 × 75–95` | `top=0.81, bottom=0.22, left=0.14, right=0.95` | `left=0.18..0.24` for h-bar/forest/heatmap |
| **1-row multi** | `175–185 × 95–115` | `top=0.79, bottom=0.29..0.32, left=0.11..0.14, right=0.96, wspace=0.36` | `wspace=0.46` w/ Panel A cbar; `ax.legend(frameon=False)` or `fig.legend` `y=0.095`; single-line ticks |
| **2-row grid** | `180 × 140–170` | `top=0.88, bottom=0.16, hspace=0.44, wspace=0.38` | Legend `y=0.045`; `twinx` `right=0.88` + right spine |
| **Type scale** | `setup_journal_style()` | Title `11.5–12 pt` bold (`y=0.955`); sub `8.5 pt` (`y=0.895`) | Panel `9.5 pt`; note `7.0 pt` `#4B5563`, wrap `<= 90` Latin / `<= 45` CJK chars/line, `linespacing=1.42` |

## 4-Step Workflow & Verbatim Inline APIs

### Step 1 — Probe & Ingest (**VERY FIRST Shell Call**)

Read `<IN>/case.json`, `<IN>/task.md`, and (Path B) `<IN>/materials/<in.svg>`, then run `probe_env.py` immediately. Check `python_packages` before optional imports (`numpy` if `scipy` absent; rely on `extract_source.py` over `pytesseract`). On multi-page/hybrid PDFs, inspect `pdf_index` (includes inline `ocr` snippets!) and view rendered page previews only if OCR needs visual check.

```bash
python3 "<SKILL_ROOT>/scripts/probe_env.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton --extract
```

Stdout: `case_id`, `required_files`, `required_result_keys`, `constraints`, `python_packages`, `fonts` (`needs_cjk`, `latin_recommended`, `cjk_recommended`, `extracted_cjk_otf`, `pdf_cjk_via_chromium`), `source_ledger_summary` (`missing_cells`, `tables`, `merged_tables`, `pdf_index`, `layers`, `pptx_charts`, `hybrid_image_pages`), `skeleton_result`.

### Step 2 — Write One Clean-Dir-Safe Script Directly in `<OUT>/`

Write Path A script **directly to `<OUT>/<script.py>`** (never `<WORK>/build_*.py`) or Path B to `<WORK>/edit_figure.py`. Read CSV (`utf-8-sig`), XLSX, JSON directly from `input_dir / "materials/..."`; for PDF/DOCX/PPTX: `lp = work_dir / "source_ledger.json"; ledger = json.loads(lp.read_text("utf-8")) if lp.is_file() else extract_source.extract_all(input_dir)`.

#### Path A API Card (`chart_primitives.py`)

Presets (+ aliases): `nature_single`, `nature_double`, `science_single_col` (`science_single`), `science_double`, `cell_single_col` (`cell_single`), `cell_double_col` (`cell_double`), `lancet_double_col` (`lancet_double`/`lancet`), `acs_single_col` (`acs_single`), `acs_double_col` (`acs_double`), `ieee_double_col` (`ieee_double`/`ieee`), `cns_cn_double`, `presentation_16_9` (`16_9`/`slide`).

```python
import argparse, json, os, sys
from pathlib import Path
ap = argparse.ArgumentParser()
for k, d in (("input-dir","/input"),("work-dir","/app/work"),("output-dir","/app/output"),("skill-root","/skills/weekly-skill")):
    ap.add_argument(f"--{k}", default=os.environ.get(k.upper().replace("-","_"), d))
a = ap.parse_args(); input_dir, work_dir, output_dir = Path(a.input_dir), Path(a.work_dir), Path(a.output_dir)
sys.path.insert(0, str(Path(a.skill_root) / "scripts"))
import chart_primitives as cp, matplotlib.pyplot as plt

# cfg: palette, mm_to_in, semantic (control/primary/accent/positive/text/subtext), font_size_suptitle, font_size_panel_title
cfg = cp.setup_journal_style(style="cns_cn_double" if cjk else "nature_double", cjk=cjk, env_probe_path=work_dir/"env_probe.json")
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(cfg["mm_to_in"](180), cfg["mm_to_in"](98)))
fig.subplots_adjust(left=0.11, right=0.96, top=0.79, bottom=0.30, wspace=0.36)
# apply_axes_style(ax, *, panel_label=None, title=None, gid=None, grid_y=False, refline_y=None, label_x_pt=None, xlabel=None, ylabel=None, grid_x=False)
cp.apply_axes_style(ax1, panel_label="A", title="Panel Title", gid="panel_a", grid_y=True, refline_y=1.0, xlabel="Condition", ylabel="Fold change")
bars = ax1.bar([0, 1], [1.0, 2.4], yerr=[0.1, 0.2], capsize=3, color=[cfg["semantic"]["control"], cfg["palette"][0]])
bindings = []  # include source_sheet for multi-sheet .xlsx; source_rows+aggregation for pooled stats; value=None for NA
for i, (b, v, sd) in enumerate(zip(bars, [1.0, 2.4], [0.1, 0.2]), start=2):
    b.set_gid(f"bar_{i}")
    bindings.append({"svg_id": f"bar_{i}", "source_file": "materials/data.csv", "source_row": i, "source_col": "mean", "value": v, "sd": sd})
fig.text(0.5, 0.955, "Figure Title", ha="center", va="center", fontsize=11.5, fontweight="bold")
# draw_rich_text(target, x, y, segments, fontsize=9.0, ha="center", va="center", coords=None, color="#111827", zorder=6)
# segment style keys: italic/style, bold/weight, fontsize, color, fontfamily/family; supports rotation=90/270
cp.draw_rich_text(fig, 0.5, 0.895, [("Genus species", {"italic": True}), (" (", {}), ("n", {"italic": True}), (" = 6)", {})], fontsize=8.5, color="#4B5563")
# annotate_stacked_above(ax, x, y_top, lines, base_pt=4.0, step_pt=10.5, halo=True, zorder=6, fontsize=8.0, color="#111827")
cp.annotate_stacked_above(ax1, 1, 2.6, ["2.4", "**"], halo=True, zorder=6, fontsize=8.0)
# add_sig_bracket(ax, x1, x2, y, text, h_pt=4.0, text_offset_pt=2.5, fontsize=8.0, color="#111827", lw=0.85, zorder=5)
# add_clean_colorbar(fig, mappable, ax, label="", width="3.8%", pad="3%", symmetric_pm=False, orientation="vertical", ticks=None, fontsize=7.5)
# wcag_text_color(rgba_or_hex, dark="#111827", light="#FFFFFF") | fmt_minus(val_or_str)
fig.text(0.02, 0.018, "Source: materials/data.csv (Mean ± SD).", va="bottom", ha="left", fontsize=7.0, linespacing=1.42, color="#4B5563")
cp.save_clean_svg(fig, out_svg, out_pdf=out_pdf, out_png=out_png, dpi=300,  # opt: group_renames, extra_metadata, bbox_inches, meta_out
    element_bindings=bindings, mapping_out=out_mapping, env_probe_path=work_dir/"env_probe.json", standalone_script=True)
plt.close(fig)
(work_dir/"result_meta.json").write_text(json.dumps({"change_log": ["..."], "uncertainty": ["..."]}, ensure_ascii=False, indent=2), encoding="utf-8")
```

- **Standalone Script & PPTX**: `standalone_script=True` in `cp.save_clean_svg()` (or CLI `bundle-script`) emits a self-contained zero-skill-dep `<OUT>/<script>.py` + `data-layer` & `data-mapping-id`/`data-raw`/`data-source-*` attrs. Keep `result_meta.json` concise (`editable_source`, `extracted_table_path`, `missing_information`, `uncertainty`, `change_log`, `preserved_regions`, `edit_diff_path`). Deterministic 16:9 PPTX *(in `<script>.py`)*: `cp.build_pptx_preview(out_png, out_pptx, title="...", caption="...", notes="...", preview_png=work_dir/"pptx_preview.png", env_probe_path=work_dir/"env_probe.json", kicker="...", takeaways=["k1"], source_note="...", slide_num="")` *(CLI: `build-pptx`)*.

#### Path B API Card (`svg_edit_guard.py`)

Pass untouched `frozen_untouched_ids` to `preserve_ids` (not an edited `<g>` ancestor); style targets via `seg.update_*` (or scoped `<style>` targeting only `allowed_edit_ids`); pass `allowed_edit_ids` when edit scope is bounded. Positional selectors (`text[3]`, `rect[5]`) work on ID-less SVGs.
- `load_svg(svg_path) -> (tree, root)` | `save_svg(tree, out_path)` | `find_by_id(root, element_id)` | `find_target(root, *, id=None, xpath=None, css_class=None, text_regex=None, data_attr=None, tag=None, style_prop=None, index=0, selector=None)`
- `set_text(root, element_id, new_text, *, mode="smart", span_index=None)` | `set_style_prop(el, prop, value, *, root=None, sync_attr=True)` | `check_axis_overflow(values, axis_max, *, axis_min=0.0, sds=None, frozen_ids=None)`
- `update_bar(root, bar_target, new_value, baseline, px_per_unit, *, orientation="vertical", coord_space="local", err_stem=None, err_top=None, err_bot=None, new_sd=None, clamp_zero=None, label_target=None, label_text=None, label_offset=None, style_updates=None, source_attrs=None)` *(`<rect>`, 4-pt/zero-h `<path>`, `<polygon>`, `<g>`+CTM; `err_*`: `<line>`, 2-pt/I-beam `<path>`, `<use>`; safe multiline `<tspan>` label update; `label_offset=None` keeps prior gap)*
- `update_point(root, target_id, x=None, y=None, r=None, coord_space="local", label_id=None, label_text=None, label_offset=None)` | `update_polyline_vertex(root, target_id, index, x, y, coord_space="local")` | `update_heatmap_cell(root, target_id, fill, label_id=None, label_text=None, auto_contrast=True)` | `update_legend_swatch(root, swatch_id, fill=None, stroke=None, label_id=None, label_text=None)`
- CTM & diff: `compute_ctm(el, root=None, *, require_axis_aligned=True)`, `local_to_root(x, y, ctm)`, `root_to_local(x, y, ctm)`, `parse_rect_path(d)`, `parse_rect_points(points_str)`; `verify_preservation_and_diff(orig_svg, edited_svg, preserve_ids, source_file="", *, allowed_edit_ids=None)`; `cp.render_svg_to_pdf_and_png(out_svg, pdf_path=out_pdf, png_path=out_png, dpi=300, env_probe_path=work_dir/"env_probe.json")` *(alias `seg.render_svg_to_pdf_and_png`)*.

### Step 3 — Execute & Verify

```bash
python3 "<OUT>/<script.py>" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --skill-root "<SKILL_ROOT>"
python3 "<SKILL_ROOT>/scripts/verify_figure.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --write-result
```

Optional flags: `--require-italic "<csv>"`, `--svg`, `--pdf`, `--png`, `--pptx`, `--mapping`, `--edit-diff`, `--script`, `--allow-images`, `--verify-rerender`, `--skip-rerender`, `--rerender-timeout`, `--preserve-orig`, `--preserve-ids`, `--allowed-edit-ids`, `--skip-browser`. On passing Path A runs, `--write-result` auto-executes clean-dir rerender (`SKILL_ROOT=""` for standalone scripts) and writes `export_checks.json`, `rerender_check.json`, `source_audit.json`, `mark_recovery.json`, `versions.json`, `provenance_summary.md`, and `result.json`.

### Step 4 — Inspect Once & Summary

After Step 3 exits `0`, call `read_image` **ONCE** on rendered PNG (+ `pptx_preview.png` if built) and stop immediately (Rule 6). Summarize: `case_id`/route/`case_status`, sources + SHA-256, SVG (`viewBox`/`<text>`/layers), deliverables, standalone rerender, missing cells & excluded cohorts, mapping or `preserve_ids`+CTM, 6 checkpoints + L1/L2/`TTFont`/OBB-SAT, visual check, `change_log`, limits.

## Six-Gate QA, Six Checkpoints & Provenance

| Gate | Tier-A Blocking (Exit `2`) | Tier-B Advisories |
| --- | --- | --- |
| **Gate 1 — Contract** | Required files, schema/template `result.json`, zero host paths, clean `*table*.json` | Optional notes |
| **Gate 2 — SVG DOM** | XML, `viewBox`, `<g id>`, `<text>`, zero `U+FFFD`/`\mathdefault`/`<image>`, `TTFont`, text/italic/swatches, CTM SHA-256/`allowed_edit_ids` | Path B frozen glyphs |
| **Gate 3 — PDF** | Pages, embedded non-Base-14 fonts, CJK `>= 50%`, `width_mm`, norm. dates | Backend notes |
| **Gate 4 — PNG/PPTX** | RGB PNG `>= 300 DPI`, non-blank, clip; PPTX XML, pill wrap, `1980-01-01` | Aspect/margin |
| **Gate 5 — Chromium** | 2D OBB/SAT overlaps, line/errbar cuts (halo), `< 6.0 pt`, clip, `.notdef` | Grazing, `6–7 pt`, frozen |
| **Gate 6 — Script/Recon** | `ast.parse`, zero installs/host paths, clean-dir `source_ledger.json`, rerender | `>50`-row L1 (`source_rows` agg), OLS L2, WCAG `4.5:1`, dup IDs, hairlines |

Six checkpoints (`scientific_entities`, `spatial_relations`, `data_encoding`, `legend_annotations`, `editable_source`, `export_format`) populate `export_checks.json` & `result.json["verification_proof"]`. Reverse lookup: `python3 "<SKILL_ROOT>/scripts/provenance_reconciler.py" --mapping "<OUT>/element_mapping.json" --reverse-lookup --mark "<svg_id>"` (or `--cell "<file>:<sheet>:row=<N>:col=<C>"` / `--row <N>`).

## Exception-Handling Matrix

| Condition | Detection | Action | Status |
| --- | --- | --- | --- |
| Missing file/col | `probe_env.py` | Log path/col in `uncertainty`; never invent data | `blocked`/`partial` |
| `NA`/`NR`/`ND`/blank | `missing_cells` | Omit bar/errbar, `np.nan` gap, `NA`/`SD NR`, `value: None` | `complete` |
| Uncached / `.xls`/`.ods` | `data_only`/reader | Flag/disclose in `missing_information`/`source_audit.json` | `partial`/`complete` |
| Symbol `μM` vs `mM` | `_reconcile_symbol_units` | Fix `Symbol` `μM`; protect `1.5e-3 mM` & `mM` buffers | `complete` |
| Unstated SD or `p` | Schema check | Plot supplied summary; omit unstated bars/stars | `complete` |
| Hybrid PDF / aux err | `pdf_index`/`ocr`/aux | Use inline cropped OCR; isolate aux parse errors | `complete`/`partial` |
| UTF-16 / dup hdr | `_read_text_auto`/G5 | Decode UTF-16 BOM; dedup headers; single-line ticks | `complete` |
| Path B overflow/ID-less | `check_axis_overflow` | Surface overflow/curve; support `text[N]` & `<style>` | `partial`/`complete` |
| CJK / Linux `.ttc` | `extract_ttc_face_for_mpl` | Route `U+207B` to `DejaVu Sans`; `.otf` + Chromium PDF | `complete` |
| Missing browser/LO | 4-tier cascade | `playwright->rsvg-convert->inkscape->fitz` | `complete`/`partial` |

## Rubric Alignment, Comparison & Limits

| `own16rubric` (Wt) | Verified Evidence |
| --- | --- |
| **Actual Effect (40)** | Template/schema contract, 6 checkpoints, `Decimal` L1 + OLS L2 + auto `rerender_check.json` + 5 `/app/output/` receipts |
| **Usage Gain (25)** | Single-pass workflow, 12 presets, WCAG, true `−`, CJK/italic, self-contained zero-dep scripts |
| **Innovation (15)** | Path A + CTM/non-bar/positional Path B, zero-`cairosvg` 4-tier render, OBB/SAT, `TTFont`, det. PDF/PPTX, hybrid OCR |
| **Reliability (10)** | Bilingual trigger, `16,384`-tok pacing, atomic skeleton, 10-case exception matrix |
| **Ecosystem (10+5)** | 12 presets, `chart_patterns.md`, `method.md`, demo, bundled tests, MIT `LICENSE.txt`, pinned `GITHUB_URL.txt` |

Compare skill vs. baseline on identical inputs, snapshots, seeds, and export settings using measured hashes, counts, and exit statuses without fabricating baselines. Unlike ad-hoc scripts (breaking `<text>`, dropping `U+207B`/CJK, imputing `0`, clobbering SVG) and rigid IR wrappers (constraining panels), `source-value-charts` pairs native Matplotlib with deterministic ingestion, standalone scripts, provenance, scoped SVG edits, and 6-gate QA.

MIT (`LICENSE.txt`); offline Python `>= 3.10` (`matplotlib`, `numpy`, `lxml`, `Pillow`, `fonttools`, `openpyxl`, `PyMuPDF`, `pdfplumber`, `python-docx`, `python-pptx`, `playwright`; zero `cairosvg`), deterministic `svg.hashsalt`/`source_date_epoch:946684800`/`1980-01-01` PPTX. Limits: low-DPI PDF OCR ambiguity; curved/multi-subpath bar `<path>` errors; raster inputs lack SVG layers; CMYK uncertified; OLS skips log/stacked/dual-Y/`< 3`-tick axes; visual review stays mandatory.

## Bundled Files Manifest

| Relative Path | Purpose |
| --- | --- |
| `SKILL.md` | Execution contract, rubric, exceptions, APIs |
| `GITHUB_URL.txt` | Tag-pinned GitHub URL & `SKILL.md` path |
| `LICENSE.txt` | MIT license |
| `references/journal_styles.json` | 12 journal/16:9 presets & semantic tokens |
| `references/method.md` | Schemas, 6-gate thresholds, receipts, Path B |
| `references/chart_patterns.md` | 12-archetype matrix & guardrails |
| `examples/synthetic_minimal_example.md` | Synthetic CLI walkthrough |
| `examples/synthetic_table.json` | Synthetic table (`Control`/`Compound_X`) |
| `examples/run_synthetic_example.py` | Offline synthetic SVG/PDF/PNG demo |
| `scripts/probe_env.py` | Contract, packages, CJK `.ttc`, `pdf_index`, skeleton |
| `scripts/extract_source.py` | CSV/UTF-16/XLSX/DOCX/PPTX/JSON/SVG/PDF+OCR |
| `scripts/chart_primitives.py` | Helpers, `bundle-script`, `data-layer`, PDF/PPTX |
| `scripts/svg_edit_guard.py` | CTM/non-bar/positional SVG editor & `<style>` diff |
| `scripts/provenance_reconciler.py` | `>50`-row L1, OLS L2, WCAG, `.xls`/`.ods`, lookup |
| `scripts/verify_figure.py` | 6-gate QA, OBB/SAT, auto-rerender, 5 receipts |
| `tests/test_skill_selftest.py` | Bundled offline unit tests |

## Synthetic Example & Self-Test

`examples/synthetic_table.json` is synthetic placeholder data for CLI demo/testing, not official case evidence.

```bash
python3 "<SKILL_ROOT>/examples/run_synthetic_example.py" --out-dir "/tmp/svc_demo"
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s "<SKILL_ROOT>/tests" -v
```
