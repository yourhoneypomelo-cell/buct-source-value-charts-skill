---
name: source-value-charts
description: 科研数据图表生成与源保持式SVG编辑（柱状/折线/散点/箱线/小提琴/热图/火山/多面板）。Publication-grade scientific chart generation, CSV/XLSX/PDF/DOCX/PPTX extraction, journal styling, source-preserving SVG DOM editing, editable SVG/PDF/PNG/PPTX + provenance & 6-gate QA. Not for statistical method selection, experimental design, or non-data pathway/apparatus schematics / 不负责统计方法选择、实验设计或非数据通路图。
---

# `source-value-charts` — Scientific Chart Generation & Editing

## Deterministic Execution Contract (Target: 8–12 Steps)

1. **Zero-Peek**: **NEVER** `read`/`grep`/`glob`/`ls`/`inspect`/`--help` **or Python `open()`** any file under `SKILL_ROOT`, run `python --version`/font queries, write `probe*.py`/`dump*.py`/`inspect*.py`/`_sig.py`, read `env_probe.json`/skeleton `result.json`, or `pip install`. Write `<script>.py` **by Step 4–5**! All APIs & `--meta-json` keys are verbatim below; open a `SKILL_ROOT` file **ONLY** on traceback.
2. **16,384-Token Hard Stop**: Each response (`thinking` + tool call) aborts the entire session at `16,384` tokens (`reason: max-tokens`). Keep planning brief (`<= 1,500` tokens of reasoning — pick the first sensible default, never debate variants or simulate pixel geometry in thinking) and emit `write()` promptly (`<= 140` lines, loop `element_bindings`). When a task requires a separate `*table*.json`, write it first in a quick short step before `build_*.py`. Gate 5 checks geometry in ~2 s.
3. **Portable Commands**: Standalone `python3` calls with quoted paths (no `&&`/`<<'EOF'`). `SKILL_ROOT` is literal (Harbor `/skills/weekly-skill`), not an env var.
4. **No Fabricated Missing Data or Stats**: For `NA`/`N/A`/`NR`/`ND`/`NaN`/blank cells, never impute `0` or interpolate. Omit bars/errbars, keep `np.nan` gaps, place `NA`/`SD NR` horizontally (`rotation=0, fontsize=7.5`) at the omitted slot (never over a present bar), bind `value: None`, and log in `missing_information`/`uncertainty`. Never invent unstated error bars or `*`/`**`/`***` stars.
5. **Visual Polish & Typography**: Editable `<text>` (`svg.fonttype='none'`), embedded PDF fonts, `300 DPI` PNG, `axes.unicode_minus=True` (`cp.fmt_minus()` for `−`). Use `draw_rich_text()` for mixed upright+italic genes (*GENE1*)/species (*Genus species*), not `$...$`; proteins, units upright; `U+207B` (`⁻`) auto-routed via `DejaVu Sans`. Default styling: `cfg["semantic"]["control"]` (`#64748B`) for Control/Vehicle/Sham, `grid_y=True`, dashed `refline_y=1.0`/`100.0`, matched Y-axes on same-metric panels, `MaxNLocator(nbins=5)`, italic stats (*n*, *p*, *r*, *R*²), exact `p`-values. Heatmaps: `pcolormesh()` (no `imshow`), `cmap.set_bad("#E5E7EB")`, `cp.wcag_text_color(rgba)`, white pill `bbox` behind `"NA"`, `cp.add_clean_colorbar(...)`, `set_gid()` on per-cell `<text>`. Box/dot legends: `#4B5563` swatches; `default_rng(0)` jitter; no `rasterized=True`. Labels above error bars via `annotate_stacked_above(halo=True, zorder=6)`; OLS slope/eq + *r*/*R*²/*p*/*n*.
6. **Verify First & HARD STOP**: **NEVER** call `read_image` before `verify_figure.py --write-result`. On exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`), call `read_image` **ONCE** on rendered PNG (+ `pptx_preview.png` if created) and **STOP IMMEDIATELY** — do NOT re-edit for Tier-B warnings or minor aesthetic polish. Re-edit ONLY if a severe overlap/clip/wrong-data bug is visible (never delete an informative subtitle).

## Case Router, Rubric & Failure Matrix *(Out of scope: stat-test selection, exp. design, pathway schematics)*

- **Routes**: **Create** (CSV/XLSX/PDF/DOCX/PPTX/JSON/inline -> Path A: SVG/PDF/PNG/PPTX + `element_mapping.json` + `<script>.py`) | **Update** (reread raw file -> mapping + `change_log`) | **SVG edit** (Path B: in-place XML, frozen IDs+CTMs + `edit_diff.json`).

| Rubric (Wt) | 6-Checkpoint Gate | Condition -> Action |
| --- | --- | --- |
| **Effect (40)** | 1. Entities/italics/units; 2. Spatial/0 clip | Missing col/fail -> `partial`/`blocked` |
| **Use Gain (25)** | 3. Zero bars, matched axes, raw `NA` | `NA`/`NR`/blank -> omit/gap, `None` |
| **Innovation (15)** | 4. Legend/swatches, error def, *n* | Unit mismatch -> preserve/Symbol-fix |
| **Reliability (10)** | 5. Editable `<text>` SVG + mapping | Undefined SD/`p` -> omit errbars/stars |
| **Ecosystem (10)** | 6. Vector PDF, 300-DPI PNG, det. PPTX | Missing font/tool -> fallback, `partial` |

## Bundled Files Manifest

| Relative Path | Purpose |
| --- | --- |
| `SKILL.md` | Contract & APIs |
| `GITHUB_URL.txt` | Repo URL |
| `LICENSE.txt` | MIT License |
| `references/journal_styles.json` | 12 presets |
| `references/method.md` | Schemas & QA |
| `references/chart_patterns.md` | Chart matrix |
| `examples/synthetic_minimal_example.md` | CLI guide |
| `examples/synthetic_table.json` | Sample data |
| `examples/run_synthetic_example.py` | Demo script |
| `scripts/probe_env.py` | Probe & pkgs |
| `scripts/extract_source.py` | Ingestion |
| `scripts/chart_primitives.py` | Plot & PPTX |
| `scripts/svg_edit_guard.py` | SVG DOM edit |
| `scripts/provenance_reconciler.py` | Reconciler |
| `scripts/verify_figure.py` | 6-gate QA |
| `tests/test_skill_selftest.py` | Self-test |

## Layout Table & Contracts

| Form | `W × H (mm)` | `subplots_adjust(...)` | Notes |
| --- | --- | --- | --- |
| **1-panel** | `89–120 × 75–95` | `top=0.81, bottom=0.21, left=0.14, right=0.95` | `left=0.18..0.24` h-bar/forest/heatmap |
| **1-row multi** | `175–185 × 95–115` | `top=0.81, bottom=0.22, left=0.11..0.14, right=0.96, wspace=0.36` | `ax.legend(frameon=False)` inside axes (or shared `fig.legend` `y=0.09` + `bottom=0.29`); `wspace=0.46` w/ Panel A cbar |
| **2-row grid** | `180 × 140–170` | `top=0.88, bottom=0.15, hspace=0.44, wspace=0.38` | Legend `y=0.045`; `twinx` `right=0.88` + right spine |
| **Type scale** | `setup_journal_style()` | Suptitle `11.5–12 pt` bold `y=0.955`; sub `8.5 pt` `y=0.895` | Panel `9.5 pt` med; legend `y=0.095`; note **`7.0 pt`** `#4B5563` |

- **`--meta-json` (`<WORK>/result_meta.json`)**: merges top-level keys (`editable_source`, `extracted_table_path`, `missing_information`, `uncertainty`, `change_log`, `preserved_regions`, `edit_diff_path`, custom keys); auto-fills `case_id`, `status`, `case_status`, `parse_status`, `deliverables`, `exported_files`, `sources`, `source_records`, `element_mapping`, `export_checks`, `verification`, `verification_proof` (`provenance_reconciler`, `design_audit`, `six_checkpoints`).
- **6-Gate QA** *(Tier-B never flips `case_status`; details in `references/method.md`)*: **Gate 1 Contract** | **Gate 2 SVG DOM** (XML, `viewBox`, `<g id>`, `<text>`, `0` `U+FFFD`/`\mathdefault`/`<image>`, `TTFont` chain, text/italic, swatches, CTM SHA-256) | **Gate 3 PDF** (pages, embedded fonts, CJK, `width_mm`) | **Gate 4 PNG/PPTX** (RGB, DPI/px, std, border clip) | **Gate 5 Chromium** (2D OBB/SAT, halo cut, font floor, clip, `.notdef`; frozen Path B -> Tier-B) | **Gate 6 Script** (`ast.parse`, 0 installs/host paths, Tier-B `>50`-row `Decimal` reread + OLS + WCAG).

## 4-Step Workflow

### Step 1 — Probe & Ingest (**VERY FIRST Shell Call**)

Read `<IN>/case.json` & `<IN>/task.md` (+ `<IN>/materials/<in.svg>` ONLY for SVG edit), then immediately run `probe_env.py` (stdout includes contract, installed `python_packages` — do NOT probe `import scipy`/`pytesseract` — fonts, missing cells, tables/layers, PPTX charts/notes, PDF previews):

```bash
python3 "<SKILL_ROOT>/scripts/probe_env.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton --extract
```

### Step 2 — Write Deterministic Script Directly (One Turn, Clean-Dir Safe)

Write `<OUT>/<script.py>` (Path A) or `<WORK>/edit_figure.py` (Path B) right after Step 1. Clean-dir rule (empty `work/`, 0 host paths): read CSV (`encoding="utf-8-sig"`), XLSX, JSON directly from `input_dir/"materials/..."` (bypassing 50-row previews). For PDF/DOCX/PPTX: `lp = work_dir/"source_ledger.json"; ledger = json.loads(lp.read_text("utf-8")) if lp.is_file() else extract_source.extract_all(input_dir)`.

#### Path A — Create Chart (`chart_primitives.py`)

Presets (+ aliases): `nature_single/double`, `science_single_col/double`, `cell_single_col/double_col`, `lancet_double_col`, `acs_single_col/double_col`, `ieee_double_col`, `cns_cn_double`, `presentation_16_9`.

```python
import argparse, json, os, sys
from pathlib import Path
ap = argparse.ArgumentParser()
for k, d in (("input-dir","/input"),("work-dir","/app/work"),("output-dir","/app/output"),("skill-root","/skills/weekly-skill")):
    ap.add_argument(f"--{k}", default=os.environ.get(k.upper().replace("-","_"), d))
a = ap.parse_args(); input_dir, work_dir, output_dir = Path(a.input_dir), Path(a.work_dir), Path(a.output_dir)
sys.path.insert(0, str(Path(a.skill_root) / "scripts"))
import chart_primitives as cp, matplotlib.pyplot as plt

# cfg keys: palette, mm_to_in, semantic (control/primary/accent/positive/text/subtext), font_size_suptitle, font_size_panel_title
cfg = cp.setup_journal_style(style="cns_cn_double" if cjk else "nature_double", cjk=cjk, env_probe_path=work_dir/"env_probe.json")
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(cfg["mm_to_in"](180), cfg["mm_to_in"](98)))
fig.subplots_adjust(left=0.11, right=0.96, top=0.81, bottom=0.25, wspace=0.36)
cp.apply_axes_style(ax1, panel_label="A", title="Panel Title", gid="panel_a", grid_y=True, refline_y=1.0)
bars = ax1.bar([0, 1], [1.0, 2.4], yerr=[0.1, 0.2], capsize=3, color=[cfg["semantic"]["control"], cfg["palette"][0]])
bindings = []  # include source_sheet for multi-sheet .xlsx; value=None ok for NA
for i, (b, v, sd) in enumerate(zip(bars, [1.0, 2.4], [0.1, 0.2]), start=2):
    b.set_gid(f"bar_{i}")
    bindings.append({"svg_id": f"bar_{i}", "source_file": "materials/data.csv", "source_row": i, "source_col": "mean", "value": v, "sd": sd})
fig.text(0.5, 0.955, "Figure Title", ha="center", va="center", fontsize=11.5, fontweight="bold")
# draw_rich_text keys: italic/style, bold/weight, fontsize, color, fontfamily/family
cp.draw_rich_text(fig, 0.5, 0.895, [("Genus species", {"italic": True}), (" (", {}), ("n", {"italic": True}), (" = 6)", {})], fontsize=8.5, color="#4B5563")
cp.annotate_stacked_above(ax1, 1, 2.6, ["2.4", "**"], halo=True, zorder=6, fontsize=8.0)
# add_sig_bracket(ax, x1, x2, y, text, h_pt=4.0, text_offset_pt=2.5, fontsize=8.0)
# add_clean_colorbar(fig, mappable, ax, label="", width="3.8%", pad="3%", symmetric_pm=False, orientation="vertical", ticks=None, fontsize=7.5)
# wcag_text_color(rgba_or_hex, dark="#111827", light="#FFFFFF") | fmt_minus(val_or_str)
fig.text(0.02, 0.018, "Source note (mean ± SD).", va="bottom", ha="left", fontsize=7.0, color="#4B5563")
cp.save_clean_svg(fig, out_svg, out_pdf=out_pdf, out_png=out_png, dpi=300,  # group_renames optional
    element_bindings=bindings, mapping_out=out_mapping, env_probe_path=work_dir/"env_probe.json")
plt.close(fig)
(work_dir/"result_meta.json").write_text(json.dumps({"change_log": ["..."], "uncertainty": ["..."]}, ensure_ascii=False, indent=2), encoding="utf-8")
```

- **`*table*.json`**: target rows only (`sd: null` for `NR`/`NA`; distractors only in `result_meta.json` `uncertainty`).
- **PPTX** *(call in `<script>.py` for clean rerun; det. ZIP/`core.xml`)*: `cp.build_pptx_preview(out_png, out_pptx, title="...", caption="...", notes="...", preview_png=work_dir/"pptx_preview.png", env_probe_path=work_dir/"env_probe.json", kicker="...", takeaways=["k1","k2"], source_note="...")` *(CLI: `build-pptx`)*

#### Path B — Source-Preserving SVG Edit (`svg_edit_guard.py`)

Pass ONLY untouched `frozen_untouched_ids` to `preserve_ids` (never an edited `<g>`). Verbatim signatures:
- `load_svg(path)->(tree,root)` | `save_svg(tree,path)` | `find_by_id(root,eid)` | `find_target(root,*,id=None,xpath=None,css_class=None,text_regex=None,data_attr=None,tag=None,style_prop=None,index=0)`
- `set_text(root,element_id,new_text,*,mode="smart",span_index=None)` | `set_style_prop(el,prop,value,*,root=None,sync_attr=True)` | `check_axis_overflow(values,axis_max,*,axis_min=0.0,sds=None,frozen_ids=None)`
- `update_bar(root,bar_target,new_value,baseline,px_per_unit,*,orientation="vertical",coord_space="local",err_stem=None,err_top=None,err_bot=None,new_sd=None,clamp_zero=None,label_target=None,label_text=None,label_offset=None,style_updates=None,source_attrs=None)` *(`<rect>`/4-pt & zero-h `<path>`/`<polygon>`/`<g>`/CTM; `err_*` accepts `<line>`, 2-pt & I-beam `<path>`, `<use>`; `label_offset=None` auto-preserves prior gap)*
- `update_point(root,target_id,x=None,y=None,r=None,coord_space="local",label_id=None,label_text=None,label_offset=None)`
- `update_polyline_vertex(root,target_id,index,x,y,coord_space="local")` *(`<polyline>`/`<polygon>`/`M..L` `<path>`)*
- `update_heatmap_cell(root,target_id,fill,label_id=None,label_text=None,auto_contrast=True)`
- `update_legend_swatch(root,swatch_id,fill=None,stroke=None,label_id=None,label_text=None)`
- `diff = verify_preservation_and_diff(orig_svg,edited_svg,preserve_ids,source_file="",*,allowed_edit_ids=None)` -> write `<OUT>/edit_diff.json`
- `cp.render_svg_to_pdf_and_png(out_svg,pdf_path=out_pdf,png_path=out_png,dpi=300,env_probe_path=work_dir/"env_probe.json")`

### Step 3 — Execute & Verify

1. `python3 "<OUT>/<script.py>" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --skill-root "<SKILL_ROOT>"` *(Path B: `<WORK>/edit_figure.py`)*
2. `python3 "<SKILL_ROOT>/scripts/verify_figure.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --require-italic "<csv>" --write-result` *(opt.: `--svg`, `--pdf`, `--png`, `--pptx`, `--mapping`, `--edit-diff`, `--script`, `--allow-images`, `--verify-rerender`, `--preserve-orig`, `--preserve-ids`, `--allowed-edit-ids`; emits `<OUT>/export_checks.json`)*

### Step 4 — Visual Check & Stop

Exit `2`: fix all `defects_by_gate` in one edit and re-run Step 3. Exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`): call `read_image` **ONCE** on rendered PNG (+ `pptx_preview.png` if built) and **STOP IMMEDIATELY** — ignore Tier-B warnings; re-edit only for severe overlap/clip/wrong-data defects.

*Offline self-test*: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s /skills/weekly-skill/tests -v`
