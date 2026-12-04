---
name: source-value-charts
description: 科研数据图表生成与编辑（柱状图/折线图/散点+OLS/箱线/小提琴/热图/火山图/多面板与源保持式SVG编辑）。Publication-grade scientific chart generation (bar, line, scatter+OLS, boxplot, violin, heatmap, volcano, multi-panel), source-preserving SVG DOM editing, raw PDF/OCR/XLSX/CSV/Office extraction, bidirectional provenance, editable SVG/PDF/300-DPI PNG/PPTX export, and 6-gate closed-loop Chromium/TTFont QA.
---

# `source-value-charts` — Scientific Chart Generation & Editing

## Deterministic Execution Contract

1. **Zero-Peek & Zero-Probe**: **NEVER** `read`/`grep`/`glob`/`inspect` (`inspect.*`, `.__doc__`, `--help`) under `SKILL_ROOT`, run `python --version`/`font_manager`, write throwaway `probe*.py`/font-probe scripts (`probe_env.py` already probed Python/fonts & printed PDF previews), or `pip install`. All flags, signatures, and `--meta-json` keys are below; open a script ONLY on traceback.
2. **Compact Script & Loop Bindings**: Keep scripts `<= 160` lines via `draw_rich_text()` & `annotate_stacked_above()` (no custom collision loops); build `element_bindings` in a Python loop over rows/marks (**NEVER** hand-type per-cell literal dicts) to avoid output-token spikes. Trust layout constants (Gate 5 checks geometry in 2 s); emit `<WORK>/result_meta.json` (`<= 1 KB`).
3. **Portable Commands**: Standalone `python3` calls with quoted paths (no `&&`/`<<'EOF'`). `SKILL_ROOT` is a literal path (skill header; Harbor `/skills/weekly-skill`), not an env var.
4. **No Fabricated Missing Data**: For `NA`/`N/A`/`NR`/`ND`/`NaN`/blank numeric cells, NEVER substitute `0` or interpolate. Omit missing bars/error bars, keep `np.nan` line gaps, mark `NA`/`SD NR` horizontally (`rotation=0, fontsize=7.5`), and log in `missing_information`/`uncertainty`.
5. **Typography & Mixed Italics (No `$...$`)**: Editable `<text>` (`svg.fonttype='none'`), embedded PDF fonts, `300 DPI` PNG, `linespacing=1.5`, text `>= 7.5 pt` (Tier-A floor `6.0 pt`). Use `draw_rich_text()` for mixed upright+italic genes (*GENE1*) or species (*Genus species*) — NEVER italicize whole subtitles or use `$...$`; keep proteins, cell lines, units, times upright. No bare `U+207B` (`⁻`) under Arial/Liberation Sans (`save_clean_svg()` routes log/`⁻` via `DejaVu Sans`).
6. **Layout, Margins & Guardrails**:
   - Bold panel letters (**A**, **B**) via `apply_axes_style()`; 1-row title `y=0.955`, subtitle `y=0.885` (never `>= 0.97`).
   - **1-row** (`85–120 mm` tall): bar/line `subplots_adjust(left=0.10, right=0.97, top=0.79, bottom=0.35, wspace=0.32)`; **heatmaps/h-bars/forest** `left=0.16..0.22` (if Panel A has a colorbar, use `wspace=0.46..0.52`); **`twinx()`** `right=0.88` + keep right spine & ticks (`ax2.spines["right"].set_visible(True); ax2.tick_params(right=True)`). **2-row GridSpec** (`2x2`/`2x3`, `135–175 mm` tall): `top=0.88, bottom=0.15, hspace=0.44, title y=0.955, legend y=0.04`.
   - Single-line x-ticks (long/bilingual names in legend); `fig.legend(..., loc="lower center", bbox_to_anchor=(0.5, 0.115), borderaxespad=0.0, borderpad=0.2, frameon=False)` (`y=0.04` for 2-row); `fig.text(0.02, 0.018, note, va="bottom", ha="left", fontsize=6.5, linespacing=1.35)` (`<= 95` Latin / `<= 50` CJK chars/line, `x=0.02..0.98`).
   - Label key bars/endpoints ABOVE error bars via `annotate_stacked_above()` (never inside bars); for linear regression/OLS fits, report slope/equation alongside *r*/*R*²/*p*/*n* in figure annotation or `result_meta.json`. Zero debug/distractor prose; secondary-factor legends use neutral grayscale/hatching; heatmaps use `ax.pcolormesh()` + `cmap.set_bad("#E5E7EB")` + masked NA hatch/label (no `imshow()`; colorbars auto-unrasterized). **NEVER** set `rasterized=True` on dense scatter/volcano/violin (Gate 2 fails any new `<image>`).
7. **Verify First & HARD STOP**: **NEVER** call `read_image` or iterate `edit -> re-render` before `verify_figure.py --write-result`. On exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`), call `read_image` **ONCE** and **STOP IMMEDIATELY** — NEVER crop, clean-rerun, polish, re-read `result.json`, or run extra shell checks.

## Bundled Files Manifest

| Relative Path | Purpose |
| --- | --- |
| `SKILL.md` | Workflow contract & API signatures |
| `GITHUB_URL.txt` | Public repo URL |
| `references/journal_styles.json` | 12 journal/slide presets & palettes |
| `references/method.md` | Dependencies, QA checklist & recipes |
| `examples/synthetic_minimal_example.md` | Synthetic CLI example |
| `examples/synthetic_table.json` | Synthetic fixture |
| `scripts/probe_env.py` | Step 1 probe, skeleton, `--extract` |
| `scripts/extract_source.py` | Multi-format ingestion -> `source_ledger.json` |
| `scripts/chart_primitives.py` | 6 helpers + `render-svg` / `build-pptx` CLIs |
| `scripts/svg_edit_guard.py` | Universal SVG DOM edit (rect/path/CTM/tspan/CSS) |
| `scripts/verify_figure.py` | 6-gate QA + `result.json` assembler |
| `scripts/provenance_reconciler.py` | Tier-B reconciler, TTFont glyph & design audit |

## Contracts (`source_ledger.json`, `--meta-json`, 6-Gate QA)

- **`work/source_ledger.json`**: `parse_status`, `source_count`, `missing_cells_total`, `missing_cells[]`, `sources[]` (`relpath`, **`sha256`** 64-hex, `ext`, `size_bytes`, `extracted`: `kind`, `headers`, `rows`, `sheets`, `pages`, `tables`, `merged_tables`, `layers`, `texts`, `missing_cells`).
- **`--meta-json` -> `result.json`**: `--write-result` merges all top-level keys (`editable_source`, `extracted_table_path`, `missing_information`, `uncertainty`, `change_log`, `preserved_regions`, `edit_diff_path`) & auto-fills `case_id`, `status`, `case_status`, `parse_status`, `deliverables`, `exported_files`, `sources`, `source_records`, `element_mapping`, `export_checks`, `verification`, `verification_proof`.
- **6-Gate QA** *(Tier-B never flips `case_status`)*:
  - **Gate 1 Contract**: Required files/JSON valid (`result.json` excluded from `deliverables[]`), non-null keys; table JSON `>=1` numeric leaf & `0` `--forbid-text`.
  - **Gate 2 SVG DOM**: Strict XML, `viewBox`, `>=2` `<g id>`, `>=6` `<text>`, `0` U+FFFD/`\mathdefault`/`<image>`, `TTFont` glyph audit, `--require-text`/`0` `--forbid-text`, leaf-`<tspan>` `--require-italic`, distinct legend swatches, `frozen_untouched_ids` SHA-256, bidirectional `element_mapping.svg_sha256`.
  - **Gate 3 PDF**: `pages==1`, `>=1` embedded font, `>=10` chars, `>=50%` SVG CJK retention, physical `width_mm`.
  - **Gate 4 PNG/PPTX**: RGBA->white, width-proportional `px_width`, `dpi>=min_dpi-10`, `std>4.0`, border dark `<1.5%` (Tier-B `0.3–1.5%`), PPTX picture/caption.
  - **Gate 5 Chromium**: OBB/SAT overlap (`ox,oy>0.8pt & area>5pt² & ratio>0.06`); unshielded text-graphic cuts; font `<6pt` (Tier-B `6–7pt`); clip `>2.5pt`; `.notdef` tofu.
  - **Gate 6 Script & Meta**: `ast.parse()`, 0 installs/host paths, Tier-B `provenance_reconciler` + WCAG/dup-ID audit.

## 4-Step Execution Workflow (Target: 8–12 Steps)

`IN`, `WORK`, `OUT`, `SKILL_ROOT` = literal paths.

### Step 1 — Probe + Ingestion (First Shell Call)

Read `<IN>/case.json` & `<IN>/task.md` (plus `<IN>/materials/<in.svg>` ONLY for SVG edit), then run `probe_env.py` FIRST (never read `env_probe.json`/skeleton `result.json`):

```bash
python3 "<SKILL_ROOT>/scripts/probe_env.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton --extract
```

Stdout prints contract, fonts, missing cells, tables/layers, and PDF `pages_text_preview`.

### Step 2 — Write Deterministic Script Directly (Clean-Dir Safe)

Write `<OUT>/<required_script.py>` (Path A) or `<WORK>/edit_figure.py` (Path B) **directly** after Step 1 (`argparse` below, 0 host paths; emit `<WORK>/result_meta.json` `<= 1 KB`).
- **Clean-Dir Reproducibility & Full-Table (>50 rows)**: EVERY `<OUT>/<script.py>` MUST run in a fresh empty `work/` dir with ONLY `--input-dir`. For **CSV/TSV/XLSX/JSON**, ALWAYS read raw `input_dir / "materials/..."` directly (`csv`/`openpyxl`/`json`) — NEVER rely on `source_ledger.json` `rows` (capped at 50-row previews!). For **PDF/DOCX/PPTX**, ALWAYS auto-generate `source_ledger.json` if missing: `lp = work_dir / "source_ledger.json"; ledger = json.loads(lp.read_text("utf-8")) if lp.is_file() else extract_source.extract_all(input_dir)`.

#### Path A — Create Chart (`chart_primitives.py`, Exact 6 Helpers)

Presets (`journal_styles.json`, 12 keys): `nature_single/double`, `science_single_col/double`, `cell_single_col/double_col`, `lancet_double_col`, `acs_single_col/double_col`, `ieee_double_col`, `cns_cn_double`, `presentation_16_9` (short aliases like `science_single`/`cell_double` accepted).

```python
import argparse, json, os, sys
from pathlib import Path
ap = argparse.ArgumentParser()
for k, d in (("input-dir","/input"),("work-dir","/app/work"),("output-dir","/app/output"),("skill-root","/skills/weekly-skill")):
    ap.add_argument(f"--{k}", default=os.environ.get(k.upper().replace("-","_"), d))
args = ap.parse_args()
input_dir, work_dir, output_dir = Path(args.input_dir), Path(args.work_dir), Path(args.output_dir)
sys.path.insert(0, str(Path(args.skill_root) / "scripts"))
import chart_primitives as cp, matplotlib.pyplot as plt

# 1. setup_journal_style(style="nature_double", cjk=False, env_probe_path=None) -> dict
cfg = cp.setup_journal_style(style="cns_cn_double" if needs_cjk else "nature_double", cjk=needs_cjk, env_probe_path=work_dir / "env_probe.json")
palette, mm_to_in = cfg["palette"], cfg["mm_to_in"]
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(mm_to_in(180), mm_to_in(90)))
fig.subplots_adjust(left=0.10, right=0.97, top=0.79, bottom=0.35, wspace=0.32)
# 2. apply_axes_style(ax, *, panel_label=None, title=None, gid=None)
cp.apply_axes_style(ax1, panel_label="A", title="Panel Title", gid="panel_a")
bars = ax1.bar([0, 1], [12.5, 18.0], yerr=[0.8, 1.1], capsize=3, color=palette[:2])
bindings = []  # loop rows/marks for element_bindings (NEVER hand-type per-cell dicts)
for i, (b, val, sd) in enumerate(zip(bars, [12.5, 18.0], [0.8, 1.1]), start=2):
    gid = f"bar_{i}"; b.set_gid(gid)
    bindings.append({"svg_id": gid, "source_file": "materials/data.csv", "source_row": i, "source_col": "mean", "value": val, "sd": sd})
# 3. draw_rich_text(target, x, y, segments, fontsize=9.0, ha="center", va="center", coords=None)
cp.draw_rich_text(fig, 0.5, 0.94, [("Genus species", {"italic": True}), (" (", {}), ("n", {"italic": True}), (" = 6)", {})])
# 4. annotate_stacked_above(ax, x, y_top, lines, base_pt=4.0, step_pt=10.5, halo=True, zorder=6, fontsize=8.0)
cp.annotate_stacked_above(ax1, 0, 13.3, ["12.5", "**"], halo=True, zorder=6)
# 5. add_sig_bracket(ax, x1, x2, y, text, h_pt=4.0, text_offset_pt=2.5, fontsize=8.0)
# 6. save_clean_svg(fig, out_svg, *, out_pdf=None, out_png=None, dpi=300, group_renames=None, element_bindings=None, mapping_out=None, env_probe_path=None)
cp.save_clean_svg(fig, out_svg, out_pdf=out_pdf, out_png=out_png, dpi=300, group_renames={"legend_1": "legend"},
    element_bindings=bindings, mapping_out=out_mapping, env_probe_path=work_dir / "env_probe.json")
plt.close(fig)
(work_dir / "result_meta.json").write_text(json.dumps({"change_log": ["..."], "uncertainty": ["..."]}, ensure_ascii=False, indent=2), encoding="utf-8")
```

- **Table JSON (`*table*.json`)**: `"rows"` with target rows ONLY (`mean`, `sd` [`null` for `NR`/`NA`], `page`); **NEVER** put excluded/distractor names/numbers here (log only in `result_meta.json` `uncertainty`).
- **PPTX**: `python3 "<SKILL_ROOT>/scripts/chart_primitives.py" build-pptx --png "<OUT>/figure.png" --pptx "<OUT>/figure.pptx" --title "..." --caption "..." --notes "..." --env-probe "<WORK>/env_probe.json"`

#### Path B — Source-Preserving SVG Edit (`svg_edit_guard.py` v2)

Pass ONLY `frozen_untouched_ids` to `preserve_ids` (never freeze an edited `<g>`). Signatures: `load_svg`, `find_by_id`, `find_target(root,*,id=None,xpath=None,css_class=None,text_regex=None,data_attr=None,tag=None,style_prop=None,index=0)`, `set_text(root,element_id,new_text,*,mode="smart",span_index=None)`, `set_style_prop(el,prop,value,*,root=None,sync_attr=True)`, `update_bar(root,bar_target,new_value,baseline,px_per_unit,*,orientation="vertical",coord_space="local",err_stem=None,err_top=None,err_bot=None,new_sd=None,clamp_zero=False,label_target=None,label_text=None,label_offset=8.0,style_updates=None,source_attrs=None)` *(rect/4-pt path/g/CTM; alias `update_vertical_bar_and_errorbar(..., label_offset_y=8.0)`)*, `check_axis_overflow(values,axis_max,*,axis_min=0.0,sds=None,frozen_ids=None)`, `save_svg`, `verify_preservation_and_diff`, `cp.render_svg_to_pdf_and_png(svg_path,pdf_path=None,png_path=None,dpi=300,env_probe_path=None)`.

```python
# Same argparse + sys.path.insert(0, str(Path(args.skill_root)/"scripts"))
import chart_primitives as cp, svg_edit_guard as seg
tree, root = seg.load_svg(orig_svg)
seg.set_text(root, "<axis_id>", "Concentration (μg/mL)", mode="smart")
seg.update_bar(root, "<bar_id>", 12.5, 270.0, 5.0, err_stem="<stem>", err_top="<top>", err_bot="<bot>", new_sd=0.8, label_target="<lbl>", label_text="12.5", source_attrs={"source-file": "materials/<rev.csv>", "value": "12.5", "sd": "0.8"})
seg.save_svg(tree, out_svg)
diff = seg.verify_preservation_and_diff(orig_svg, out_svg, preserve_ids, source_file="<rev.csv>")
(output_dir / "edit_diff.json").write_text(json.dumps(diff, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
cp.render_svg_to_pdf_and_png(out_svg, pdf_path=out_pdf, png_path=out_png, dpi=300, env_probe_path=work_dir / "env_probe.json")
# Emit result_meta.json as in Path A
```

### Step 3 — Execute & Verify

1. `python3 "<OUT>/<script.py>" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --skill-root "<SKILL_ROOT>"` *(Path B: `<WORK>/edit_figure.py`)*
2. `python3 "<SKILL_ROOT>/scripts/verify_figure.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --require-italic "<csv>" --write-result` *(Optional: `--svg`, `--pdf`, `--png`, `--pptx`, `--mapping`, `--edit-diff`, `--script`; Path B: `--preserve-orig "<IN>/materials/<in.svg>" --preserve-ids "<csv>"`)*

### Step 4 — Visual Check & HARD STOP

On exit `2`, fix ALL `defects_by_gate` in ONE edit and re-run Step 3. On exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`), call `read_image` **ONCE**; if clean, emit summary and **STOP IMMEDIATELY**.
