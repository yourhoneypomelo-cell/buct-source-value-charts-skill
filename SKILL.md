---
name: source-value-charts
description: 科研数据图表生成与源保持式SVG编辑（柱状/折线/散点/箱线/小提琴/热图/火山/多面板，双向源数据映射）。Publication-grade scientific chart generation, CSV/XLSX/PDF/DOCX/PPTX extraction, journal styling, source-preserving SVG DOM editing, editable SVG/PDF/PNG/PPTX with bidirectional provenance and 6-gate QA. Not for statistical method selection, experimental design, or non-data pathway/apparatus schematics / 不负责统计方法选择、实验设计或非数据通路图。
---

# `source-value-charts` — Scientific Chart Generation & Editing

## Deterministic Execution Contract (Target: 8–12 Steps)

1. **Zero-Peek**: **NEVER** `read`/`grep`/`glob`/`ls`/`Get-ChildItem`/`Select-String`/`inspect`/`--help` or Python `open()`/`inspect.getsource()`/`python -c` on `SKILL_ROOT` (`scripts/`, `references/`, `examples/`, `tests/`), run `python --version`/font/import probes, write `probe*.py`/`inspect*.py`/`debug*.py`/`verify_contract.py`, re-read `env_profile.json`/skeleton `result.json`, or `pip install`. Read `<IN>/case.json`, `<IN>/task.md`, and (Path B) `<IN>/materials/<in.svg>`, then run `scripts/ingest.py --init-skeleton` as your **VERY FIRST** shell call. All APIs, presets, CLI flags, and schemas appear verbatim below; write `<OUT>/<script>.py` (or `<WORK>/edit_spec.json`) **by Step 4–5**, opening `references/` **ONLY** on an actual traceback.
2. **16,384-Token Hard Stop (`<= 800` Tokens Thinking/Turn)**: Each response aborts at `16,384` tokens (`reason: max-tokens`). **NEVER** do millimeter/inch/pt/bar-width arithmetic or debate layout/p-value sub-tables in thinking — use `plt.subplots(1, N)` with `height_mm=max(case height, 100)` (`106` for 3 panels; only `width_mm` is checked!), place multi-group `p` stars (`*`/`**`/`***`, not long `p=0.0001` strings) directly above each treated bar (`y = mean + sd + 0.04*ymax`), call `write()` immediately (`<= 135` lines, lines `<= 120` chars, loop `marks`, `>= 4`-char var names, `set_gid(svg_id)` on every bar/point/cell), and let Gate 5 (`~0.1 s`) verify! On PDF `*table*.json` tasks, write **ONLY** `*table*.json` in its own short turn (**DO NOT** plan figure layout or `build_*.py` in that turn; exclude distractors, log in `result_meta.json["uncertainty"]`).
3. **Isolation & Portable Commands**: `/input` read-only; caches in `/app/work`; deliverables, `result.json`, `export_checks.json`, and (Path A) 5 receipts in `/app/output`. Preserve `case_id`; use quoted `python3`, `;` (not `&&`), `edit` tool (never shell string-replace), literal `/skills/weekly-skill`, UTF-8 LF (0 BOM).
4. **Source Fidelity, `NA` vs. `0.0` & Replicates**: Never impute `0` or interpolate `NA`/`NR`/`ND`/`SD NR`/blank: omit bars/errbars, keep `np.nan` gaps, call `ax.set_xlim(-0.55, n - 0.45)`, label horizontal `"NA"`/`"SD NR"` (`7.5 pt`), bind `"value": None` (`"sd": None`), log in `missing_information`/`uncertainty`. Keep **true `0.0`** plotted, labeled `"0.00"`, bound `"value": 0.0` (`data-value="0.0"`), `yerr=np.nan` if `sd == 0`. Preserve `<LOD`/qualified strings; aggregate nested `SampleID` via `ck.summarize_nested_samples()`; never invent unstated SD/CI/*p*/stars.
5. **Typography & Layout Floors**: Only `width_mm` is checked — use `height_mm=max(case height, 100)` (`106` for 3 panels) so title/legend/footnote never crowd; keep `top - bottom >= 0.50` (`h_fill >= 0.48`), one footnote at `y >= 0.042` via `ck.add_figure_footnote()`, all text `>= 7.5 pt` (`footnote >= 7.2 pt`; Gate 5 floor `6.0 pt`). Humanize `snake_case` headers & state words everywhere incl. footnotes (`p_vs_vehicle`, `reported_missing`, `absent_pair` -> plain prose like `"p vs Vehicle"`) while keeping data entity IDs (`Pathway_A`, `Dose_Low`) verbatim. Export editable `<text>` SVG (`svg.fonttype="none"`), embedded PDF fonts, `300 DPI` RGB PNG. Use `ck.fmt_minus()`, `ck.fmt_pvalue()`, `ck.draw_rich_text()` for italic/sub/sup (`*GENE1*`, `*Genus species*`, `*n*`, `*p*`, `*r*`, `*R*^{2}`, `CO_{2}`, `H^{2+}`; never `$...$`; proteins/units upright; `U+207B` routed via `DejaVu Sans`). Use `ck.assign_series_colors()` (`#64748B` neg. control), `grid_y=True`, dashed `refline_y=1.0`/`100.0`, matched Y-axes, `MaxNLocator(nbins=5)`, `ck.wcag_text_color()`, `halo=True`; heatmaps use `pcolormesh` (never `ax.imshow`, 0 `<image>`).
6. **Verify First & HARD STOP**: **NEVER** call `read_image` before `verify_qa.py --write-result`. On exit `2`, fix `defects_by_gate` and rerun (keep honest `partial`/`blocked` + `uncertainty` if unresolvable). On exit `0` (`STATUS: QA_GREEN | VERIFY_RC=0`), call `read_image` **ONCE** on PNG (+ `pptx_preview.png` if built) and **STOP IMMEDIATELY** — **NEVER** write `audit.py`/`normalize_pdf.py`/`compose_result.py`/`check_outputs.py`, re-read `result.json`/`figure*.svg`, or re-edit for Tier-B advisories (re-edit **ONLY** for severe data/overlap/clip/preservation bugs).

## Router, Layout, Checkpoints & Rubric *(Out of scope: stat selection, exp. design, non-data schematics)*

- **Routes**: **Create** (CSV/XLSX/PDF/DOCX/PPTX/JSON/inline -> Path A `chart_kit.py`: SVG/PDF/PNG/opt. PPTX + `element_mapping.json` + `<OUT>/<script>.py` + `export_checks.json` + 5 receipts + `result.json`) | **Update** (`chart_kit.py update-cell` + `verify_qa.py check-revision`) | **SVG edit** (Path B `svg_edit.py apply-edit`: frozen DOM/CTMs/comments + `edit_diff.json` + `<OUT>/edit_figure.py`).

| Form | `W × H (mm)` | `subplots_adjust(...)` *(`top - bottom >= 0.50`)* | Layout Notes |
| --- | --- | --- | --- |
| **1-panel** | `89–120 × 75–95` | `top=0.81, bottom=0.22, left=0.15, right=0.95` | `left=0.22..0.28` h-bar/forest/heatmap; `fit_hbar_labels` |
| **1-row multi** | `175–185 × 100–112` | `top=0.78, bottom=0.28, left=0.12, right=0.96, wspace=0.36` | `3-panel`: `height_mm=108, wspace=0.44, bottom=0.30`, shared `fig.legend` `y=0.13`, vertical `ax.bar` w/ single-line `45°` ticks (never 2-line `90°` ticks or `barh` on vertical-bar tasks); `wspace=0.46` cbar |
| **2-row grid** | `180 × 145–175` | `top=0.87, bottom=0.16, left=0.10, right=0.96, hspace=0.44, wspace=0.38` | Legend `y=0.055`; `twinx` `right=0.88` + right spine |
| **Type scale** | `setup_journal_style()` | Title `11.5 pt` bold (`y=0.94`); sub `8.5 pt` (`y=0.88`) | Panel `9.5 pt`; text `>= 7.5 pt`; footnote `>= 7.2 pt` (`y=0.032`) |

| `own16rubric` (Wt) | 6 Official `ARMI:2611.000059v2` Checkpoints | Exception -> Action (`status`) |
| --- | --- | --- |
| **Actual Effect (40)** | `scientific_entities`, `spatial_relations` | Missing file/col -> log `uncertainty` (`blocked`/`partial`) |
| **Usage Gain (25)** | `data_encoding` (L1 `Decimal`, OLS L2, 0 imputation) | `NA`/`NR`/`ND`/blank -> omit/gap, `value: None`; true `0.0` -> `"0.00"` (`complete`) |
| **Innovation (15)** | `legend_annotations` (`fontTools` OBB/SAT `~0.1 s`, 0 Chromium) | Unstated SD/*p* -> omit errbars/stars; nested `SampleID` -> `summarize_nested_samples` (`complete`) |
| **Reliability (10)** | `editable_source` (`<text>`, `data-*`, CTM SHA-256) | Symbol `μM` vs `mM` -> fixed; `< 400`-char PDF -> inline OCR; `.xls`/`.ods` -> `soffice` (`complete`/`partial`) |
| **Ecosystem (10+5)** | `export_format` (PDF/PNG/det. PPTX + `pre_ok` rerender + 5 receipts) | Path B overflow/ID-less -> `text[N]`/`<style>`; CJK `.ttc` -> lazy `TTFont` (`complete`/`partial`) |

- **`--meta-json` (`<WORK>/result_meta.json`)**: Merges `uncertainty`, `missing_information`, `anomalies_detected`, `change_log`, `preserved_regions`, `excluded_items`; `verify_qa.py --write-result` fills all contract & `verification_proof` (`six_checkpoints`) keys. **NEVER** hand-write `result.json` or custom PPTX builders inside `build_*.py`.

## 4-Step Workflow & Verbatim Inline APIs

### Step 1 — Unified Probe & Ingest (First Shell Call)

```bash
python3 "<SKILL_ROOT>/scripts/ingest.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton
```

Prints `case_id`, `required_files`, `required_result_keys`, `PKGS`, `ITALICS`, `TEXT_PAGES`, `figure-workorder.json`, full tables & `GROUP` summaries (incl. `geomean [ci95]`, row ranges, `NA` cells), nested `SampleID` hints, `pdf_index`, OCR, and decoupled `needs_cjk`. Writes `env_profile.json`, `source_ledger.json`, `output_contract.snapshot.json`, skeleton `result.json`.

### Step 2 — Author Clean Native Matplotlib Script (`Path A`) or Edit Spec (`Path B`)

#### Path A — Native Matplotlib + `chart_kit.py` (Write directly to `<OUT>/<script>.py`)

**ALWAYS** read CSV (`utf-8-sig`), XLSX, JSON dynamically from `input_dir / "materials/..."` (NEVER hardcode tabular numbers into `build_*.py` so `--input-dir` data updates re-render live). Only for PDF/DOCX/PPTX, embed the verified extracted rows as a fallback constant inside `build_*.py` (reading `output_dir / "*table*.json"` only if present) so clean-dir rerender passes with empty `output_dir`/`work_dir`; **OMIT** excluded/distractor cohorts, species, cell lines & values completely from `*table*.json` (log exclusions ONLY in `result_meta.json["uncertainty"]`). Presets: `nature_single`, `nature_double` (`nature`/`double`/`nejm`/`pnas`), `science_single_col`, `science_double`, `cell_single_col`, `cell_double_col`, `lancet_double_col`, `acs_single_col`, `acs_double_col`, `ieee_double_col`, `cns_cn_double` (`chinese`), `presentation_16_9` (`16_9`).

```python
import argparse, json, os, sys
from pathlib import Path
sys.dont_write_bytecode = True
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt, numpy as np

parser = argparse.ArgumentParser()
for flag, envk, dval in (("--input-dir", "INPUT_DIR", "/input"), ("--work-dir", "WORK_DIR", "/app/work"),
                         ("--output-dir", "OUTPUT_DIR", "/app/output"), ("--skill-root", "SKILL_ROOT", "/skills/weekly-skill")):
    parser.add_argument(flag, default=os.environ.get(envk, dval))
args = parser.parse_args()
input_dir, work_dir, output_dir = Path(args.input_dir), Path(args.work_dir), Path(args.output_dir)
scripts_dir = Path(args.skill_root) / "scripts"
if scripts_dir.is_dir() and str(scripts_dir) not in sys.path:
    sys.path.insert(0, str(scripts_dir))
import chart_kit as ck

env_path = work_dir / "env_profile.json"
env_profile = json.loads(env_path.read_text("utf-8")) if env_path.is_file() else None
style = ck.setup_journal_style("nature_double", cjk=False, env_profile=env_profile, work_dir=work_dir, dpi=300, width_mm=180.0, height_mm=98.0)
fig, (ax_left, ax_right) = plt.subplots(1, 2, figsize=style["figsize_in"])
fig.subplots_adjust(left=0.12, right=0.96, top=0.78, bottom=0.29, wspace=0.36)
ck.apply_axes_style(ax_left, style, title="Assay", xlabel="Condition", ylabel="Fold change", panel_label="A", panel_id="panel_a", refline_y=1.0)
bars = ax_left.bar([0, 1], [1.0, 2.4], yerr=[0.1, 0.2], capsize=3, color=[style["control_color"], style["palette"][0]])
marks = []  # pooled: source_rows=[2..6], aggregation="geom_mean_95ci", ci_low, ci_high; NA: value=None, is_na=True
for row_idx, (bar_art, val, sd_val) in enumerate(zip(bars, [1.0, 2.4], [0.1, 0.2]), start=2):
    bar_art.set_gid(f"bar_{row_idx}")
    marks.append({"svg_id": f"bar_{row_idx}", "panel": "panel_a", "kind": "bar", "source_file": "materials/data.csv", "source_row": row_idx, "source_col": "mean", "value": val, "sd": sd_val})
fig.text(0.5, 0.94, "Figure Title", ha="center", va="center", fontsize=11.5, fontweight="bold")
ck.draw_rich_text(fig, 0.5, 0.88, "*Genus species* (*n* = 6; *p* < 0.001)", style, fontsize=8.5, color="#475569", ha="center", va="center")
ck.add_figure_footnote(fig, "Source: materials/data.csv (Mean ± SD).", style, y=0.032)
ck.save_clean_svg(fig, output_dir / "figure.svg", mapping={"marks": marks}, mapping_path=output_dir / "element_mapping.json",
    pdf_path=output_dir / "figure.pdf", png_path=output_dir / "figure.png", dpi=300, style=style, input_dir=input_dir)
plt.close(fig)
(work_dir / "result_meta.json").write_text(json.dumps({"change_log": ["Generated figure"], "uncertainty": []}, ensure_ascii=False, indent=2), encoding="utf-8")
```

**`chart_kit.py` Core Primitives** *(style keys: `figsize_in`, `palette`, `control_color`, `font_sizes` [`suptitle`/`subtitle`/`panel_label`/`panel_title`/`axis`/`tick`/`legend`/`annotation`/`footnote`], `latin_font`, `cjk_font`, `linespacing`, `cjk`, `dpi`)*:
- `setup_journal_style(preset, *, cjk=False, env_profile=None, work_dir=None, dpi=300, width_mm=None, height_mm=None) -> style` | `apply_axes_style(ax, style, *, title="", xlabel="", ylabel="", panel_label="", panel_id=None, grid_y=True, grid_x=False, refline_y=None)`
- `assign_series_colors(series_names, palette=None, *, control_color="#64748B", explicit_colors=None) -> dict` | `fit_category_ticks(ax, labels, style, *, fig_width_in=None, italic=False)` | `fit_hbar_labels(ax, labels, style, *, max_chars=26)`
- `draw_rich_text(target, x, y, markup_or_segments, style, *, fontsize=None, color="#111827", ha="center", va="bottom", rotation=0.0, transform=None, gid=None, zorder=6)` *(pass `transform=ax.transAxes` for `[0,1]` axes coords)* | `annotate_stacked_above(ax, x_vals, y_vals, labels, style, *, dy_frac=0.025, fontsize=None, halo=True)` | `add_sig_bracket(ax, x_start, x_end, y_base, p_value, style, *, height_frac=0.04, text_override=None, fontsize=None)`
- `add_errorbars(ax, xs, ys, yerr, *, color="#1E293B", lw=0.9, capsize=2.8, zorder=4)` | `add_clean_colorbar(fig, mappable, ax, style, *, label="", pad=0.025, fraction=0.045)` *(sets `cbar.ax.set_gid("colorbar")`; never call `cbar.set_gid`)* | `add_figure_footnote(fig, text, style, *, y=0.032, wrap_latin=92, wrap_cjk=44)` | `wcag_text_color(bg_hex)` | `fmt_minus(text)` | `fmt_pvalue(p_value, *, italic_p=True)` | `summarize_nested_samples(rows, group_col, sample_col, value_col, *, error="sem")`
- Optional composites: `plot_grouped_bars(ax, groups, series_dict, style, *, yerr=None, na_mask=None, sig_labels=None, source_file="", source_sheet=None, source_rows=None, source_col="", panel_id="panel_a", prefix="bar") -> (artists, marks)` | `plot_lines_ci(ax, x_vals, series_dict, style, *, yerr=None, ci_bounds=None, yscale="linear", x_labels=None, source_file="", source_sheet=None, source_rows=None, source_col="", panel_id="panel_a", prefix="pt") -> (artists, marks)` | `plot_heatmap(ax, matrix, row_labels, col_labels, style, *, cmap="RdBu_r", vmin=None, vmax=None, vcenter=None, na_mask=None, absent_mask=None, cbar_label="", cell_fmt="{:.2f}", source_file="", source_sheet=None, panel_id="panel_a", prefix="hm") -> (mappable, marks)` | `plot_scatter_ols(ax, x_vals, y_vals, style, *, fit_line=True, ci95=True, annotate_stats=True, color=None, label=None, source_file="", source_sheet=None, source_rows=None, x_col="", y_col="", panel_id="panel_a", prefix="pt") -> (stats_dict, marks)` *(pass `fit_line=False` for per-group scatter points + one pooled `fit_line=True` call)*
- `save_clean_svg(fig, svg_path, *, mapping=None, mapping_path=None, pdf_path=None, png_path=None, dpi=300, style=None, input_dir=None, auto_margin=True, standalone_script=False)` *(`verify_qa.py --write-result` AST-inlines helpers once Gates 1–5 pass)* | `build_pptx_preview(png_path, pptx_path, *, title="", subtitle="", kpis=None, caption="", notes="", preview_png=None)` | CLI `chart_kit.py update-cell --source <f> --row <N> --col <C> --value <V> [--sheet <S>] --out <WORK/rev> --out-record <OUT/update_record.json>`

#### Path B — Source-Preserving SVG Edit (`svg_edit.py apply-edit`)

Write `<WORK>/edit_spec.json` and run once (keeps comments/PIs/`viewBox`/CTMs; writes `edit_diff.json` and `<OUT>/edit_figure.py` when `"emit_script"` set):

```json
{"source_svg":"materials/input.svg","out_svg":"figure_edited.svg","out_pdf":"figure_edited.pdf","out_png":"figure_edited.png","dpi":300,
 "preserve_ids":["panel_ref"],"allowed_edit_ids":["bar_t1","err_t1","lbl_t1"],"edit_diff":"edit_diff.json","emit_script":"edit_figure.py",
 "ops":[{"op":"update_bar","target":"bar_t1","new_value":28.5,"baseline":270.0,"px_per_unit":5.0,"orientation":"v","err_target":"err_t1","new_sd":1.9,"label_target":"lbl_t1","label_text":"28.5"},
        {"op":"set_style","class_name":"s-treat","props":{"stroke":"#D55E00"}},{"op":"set_style","target":"bar_t1","props":{"fill":"#D55E00"}}]}
```

9 ops (`text[3]` selectors; `set_style` accepts `"target"`/`"class_name"`/`"css_selector"`; `set_attr` accepts `"attrs":{"y1":"90.5","y2":"90.5"}`; NEVER write temp `probe*.svg` specs): `update_bar`, `update_point` (`x`,`y`,`radius`), `update_polyline_vertex` (`index`,`x`,`y`), `update_heatmap_cell` (`fill`,`label_target`,`label_text`,`auto_contrast`), `update_legend_swatch` (`fill`,`stroke`,`label_target`,`label_text`), `set_text` (`new_text`, optional `span_index` only when `<tspan>` children exist), `set_style` (`props`), `set_attr` (`attrs`), `translate_group` (`dx`,`dy`,`mode`).

```bash
python3 "<SKILL_ROOT>/scripts/svg_edit.py" apply-edit --spec "<WORK>/edit_spec.json" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --meta "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --verify
```

### Step 3 — Execute & 6-Gate Verify (CHAIN IN ONE COMMAND!)

**ALWAYS** chain `<script>.py` and `verify_qa.py --write-result` in **ONE** shell call (never run `<script>.py` alone or call `read_image` before `verify_qa.py` returns `QA_GREEN`):

```bash
python3 "<OUT>/<script>.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --skill-root "<SKILL_ROOT>" ; python3 "<SKILL_ROOT>/scripts/verify_qa.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --write-result
```

Flags: `--require-text`, `--forbid-text`, `--require-italic`, `--svg`, `--pdf`, `--png`, `--pptx`, `--mapping`, `--edit-diff`, `--script`, `--allow-images`, `--verify-rerender`, `--skip-rerender`, `--rerender-timeout`, `--preserve-orig`, `--preserve-ids`, `--allowed-edit-ids`, `--browser-qa`, `--skip-browser`. Subcommands: `verify_qa.py check-revision --before-svg <f> --after-svg <f> --before-mapping <m> --after-mapping <m> --change-record <r> --preserve-ids <ids> --out-json <o>` | `verify_qa.py reverse-lookup --mapping <m> --query <q>`.

### Step 4 — Inspect Once & Stop

Exit `2`: fix `defects_by_gate` and rerun Step 3. Exit `0` (`STATUS: QA_GREEN | VERIFY_RC=0`): call `read_image` **ONCE** on PNG (+ `pptx_preview.png` if built) and **STOP IMMEDIATELY**. Summarize `case_id`/status, sources+SHA-256, deliverables, rerender, `NA`/`0.0`/exclusions, mapping/`preserve_ids`, 6 checkpoints + L1/L2, visual note, `change_log`, limits.

## Bundled Files Manifest

| Relative Path | Purpose |
| --- | --- |
| `SKILL.md` | Execution contract, inline APIs, rubric |
| `GITHUB_URL.txt` | Pinned GitHub URL & `SKILL.md` path |
| `LICENSE.txt` | MIT license |
| `references/journal_styles.json` | 12 presets & semantic tokens |
| `references/method.md` | Schemas, QA thresholds, receipts |
| `references/chart_patterns.md` | 12-archetype matrix & guardrails |
| `examples/synthetic_minimal_example.md` | Synthetic Path A/B guide |
| `examples/synthetic_table.json` | Synthetic CLI test data |
| `examples/run_synthetic_example.py` | Offline 4-space 2-panel demo |
| `scripts/ingest.py` | Unified probe, `.ttc` CJK, ingest, OCR |
| `scripts/chart_kit.py` | Helpers, AST inliner, SVG/PDF/PNG/PPTX |
| `scripts/svg_edit.py` | 9-op source-preserving SVG editor CLI |
| `scripts/verify_qa.py` | 6-gate QA, OBB/SAT, L1/L2, lookup |
| `tests/test_skill_selftest.py` | Offline unit & Linux mock tests |

MIT (`LICENSE.txt`); offline Python `>= 3.10` (`matplotlib`, `numpy`, `lxml`, `Pillow`, `fonttools`, `openpyxl`, `PyMuPDF`, `pdfplumber`, `python-docx`, `python-pptx`; opt. `scipy`, `playwright`; 0 `libcairo` wrapper); det. `svg.hashsalt`/`SOURCE_DATE_EPOCH=946684800`/PPTX ZIP. Self-test: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s "<SKILL_ROOT>/tests" -v`.
