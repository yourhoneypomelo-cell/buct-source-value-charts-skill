---
name: source-value-charts
description: Publication-grade scientific chart generation, DOM-level source-preserving SVG editing, raw PDF/table/Office primary data extraction, structured source provenance, editable SVG/PDF/300-DPI PNG/PPTX export, and tiered Chromium/Poppler QA for scientific figure workflows.
---

# `source-value-charts` — Scientific Chart Generation & Editing

Publication-grade scientific charts, source-preserving SVG edits, and PDF/Office reconstruction.

## Deterministic Execution Contract

1. **Zero-Peek & Zero-Probe**: **NEVER** `read`/`grep`/`glob`/`inspect` (`inspect.signature`, `inspect.getsource`, `.__doc__`, `--help`) any file under `SKILL_ROOT`, and **NEVER** run `python --version`/`font_manager`/throwaway probes (`probe_env.py` already checked Python/matplotlib/fonts & printed PDF text previews). All flags, signatures, and `--meta-json` keys are below; open a script ONLY on a Python traceback. Never `pip install`.
2. **Compact Script & Output Discipline**: Keep scripts concise (`<= 160` lines) via `draw_rich_text()` & `annotate_stacked_above()` (no custom collision loops or verbose row literals) and keep reasoning brief (trust layout constants below; Gate 5 measures exact geometry in 2 s). Emit `<WORK>/result_meta.json` (`<= 1 KB`) at script end (`verify_figure.py` auto-fills all other `result.json` keys).
3. **Portable Commands**: Standalone `python3` calls with quoted paths (no `&&`/`<<'EOF'`). `SKILL_ROOT` is the literal path (`Base directory for this skill` above; Harbor `/skills/weekly-skill`), NOT an env var.
4. **Never Fabricate Missing Data**: For `NA`/`N/A`/`NR`/`ND`/`NaN`/blank numeric cells, NEVER substitute `0` or interpolate. Omit the missing bar/error bar, mark `NA`/`SD NR` horizontally (`rotation=0`, `fontsize=7.5`), and log in `missing_information`/`uncertainty`.
5. **Typography & Mixed Italics (No `$...$`)**: Editable `<text>` (`svg.fonttype='none'`), embedded PDF fonts, `300 DPI` PNG, `linespacing=1.5`, text `>= 7.5 pt` (Tier-A floor `6.0 pt`). Use `draw_rich_text()` for mixed upright + italic HGNC genes (*GENE1*) or species (*Genus species*) — NEVER italicize a whole subtitle or use `$...$`. Keep proteins, cell lines, units, and times upright.
6. **Collision-Free Layout**:
   - Bold panel letters (**A**, **B**) via `apply_axes_style()`; title `y=0.94` (subtitle `y=0.88`, never `>= 0.96`).
   - Bottom legends + footnotes (`85–120 mm` height, passes Gate 4 & 5 first try): `subplots_adjust(left=0.10, right=0.97, top=0.79, bottom=0.35, wspace=0.32)`, single-line x-ticks (long/bilingual names in legend), `fig.legend(..., loc="lower center", bbox_to_anchor=(0.5, 0.115), borderaxespad=0.0, borderpad=0.2, frameon=False)`, `fig.text(0.03, 0.018, note, va="bottom", ha="left", fontsize=6.5, linespacing=1.35)` (wrap `<= 90` Latin / `<= 50` CJK chars/line).
   - Label only key bars/endpoints via `annotate_stacked_above()`; zero debug/distractor prose. Secondary-factor legends use **neutral grayscale or hatching**; heatmaps use `ax.pcolormesh()` (never `ax.imshow()`).
7. **Verify First & HARD STOP on GREEN**: **NEVER** call `read_image` or loop `edit -> re-render` BEFORE `verify_figure.py --write-result`. On exit `2`, fix ALL Tier-A defects in **ONE** edit/write + ONE re-verify. On exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`), call `read_image` **ONCE**; if clean, emit summary and **STOP IMMEDIATELY** — **NEVER** polish or run `_final_check.py`/`Get-ChildItem`/`Get-Content result.json` (Windows `Get-Content` misdisplays `±`/`μ`).

## Bundled Files Manifest

`SKILL_ROOT` = `Base directory for this skill` above (Harbor default `/skills/weekly-skill`).

| Relative Path | Purpose |
| --- | --- |
| `SKILL.md` | Workflow contract & API signatures |
| `GITHUB_URL.txt` | Public repo URL |
| `scripts/probe_env.py` | Step 1 probe, skeleton, `--extract` |
| `scripts/extract_source.py` | Multi-format ingestion -> `source_ledger.json` |
| `scripts/chart_primitives.py` | 6 helpers + `render-svg` / `build-pptx` CLIs |
| `scripts/svg_edit_guard.py` | 5 DOM edit helpers + `snapshot`/`verify` CLI |
| `scripts/verify_figure.py` | 6-gate QA + `result.json` assembler |
| `references/journal_styles.json` | Journal style presets |
| `references/method.md` | Architecture & fallbacks |
| `examples/synthetic_minimal_example.md` | Synthetic CLI example |
| `examples/synthetic_table.json` | Synthetic fixture |

## Exact `source_ledger.json`, `--meta-json`, & 6-Gate QA

- **`work/source_ledger.json`**: `parse_status`, `source_count`, `missing_cells_total`, `missing_cells[]`, `sources[]` (`relpath`, **`sha256` 64-hex**, `ext`, `size_bytes`, `extracted`: `kind`, `headers`, `rows`, `sheets`, `pages`, `tables`, `merged_tables`, `layers`, `texts`, `missing_cells`).
- **`--meta-json` -> `result.json`**: `verify_figure.py --write-result` merges **all top-level keys** (`editable_source`, `extracted_table_path`, `missing_information`, `uncertainty`, `change_log`, `preserved_regions`, `edit_diff_path`) and auto-fills `case_id`, `status`, `case_status`, `parse_status`, `deliverables`, `exported_files`, `sources`, `source_records`, `element_mapping`, `export_checks`, `verification`, `verification_proof`.
- **6-Gate Tier-A vs. Tier-B** *(Tier-B never flips `case_status`)*:
  - **Gate 1 (Contract)**: Required files/JSON valid (`result.json` excluded from `deliverables[]`), required keys non-null; table JSON `>= 1` numeric leaf & zero `--forbid-text`.
  - **Gate 2 (SVG DOM)**: Strict XML, `viewBox`, `>= 2` `<g id>`, `>= 6` `<text>`, `0` U+FFFD/`<image>`, `--require-text`/zero `--forbid-text`, leaf-`<tspan>` `--require-italic`, distinct legend swatches, `frozen_untouched_ids` SHA-256, fresh `element_mapping.svg_sha256`.
  - **Gate 3 (PDF)**: `pages == 1`, `>= 1` embedded font, `>= 10` chars, `>= 50%` SVG CJK retention, physical `width_mm`.
  - **Gate 4 (PNG/PPTX)**: RGBA->white, width-proportional `px_width`, `dpi >= min_dpi - 10`, `std > 4.0`, border dark `< 1.5%` (Tier-B `0.3–1.5%`).
  - **Gate 5 (Chromium)**: Overlap `ox,oy > 0.8 pt & area > 5 pt² & ratio > 0.06`; unshielded Text-vs-Graphic line cuts; font `< 6 pt` (Tier-B `6–7 pt`); clip `> 2.5 pt`; `.notdef` tofu.
  - **Gate 6 (Script & `result.json`)**: `ast.parse()`, zero installs, zero host/temp paths.

## 4-Step Execution Workflow (Target: 8–12 Steps)

`IN`, `WORK`, `OUT`, `SKILL_ROOT` = literal input, work, output, and skill paths.

### Step 1 — Probe + Ingestion (First Shell Call)

Read `<IN>/case.json` and `<IN>/task.md` (plus `<IN>/materials/<in.svg>` ONLY for SVG edit), then run `probe_env.py` FIRST (never read `env_probe.json`/skeleton `result.json`):

```bash
python3 "<SKILL_ROOT>/scripts/probe_env.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --init-skeleton --extract
```

Stdout prints contract, fonts, missing cells, tables/layers, and PDF `pages_text_preview`.

### Step 2 — Write Deterministic Script (Emits `result_meta.json`)

Use `argparse` (`--input-dir`, `--work-dir`, `--output-dir`, `--skill-root`, defaulting to env / `/skills/weekly-skill`; zero host paths). Save Path A to `<OUT>/<required_script.py>`, Path B to `<WORK>/edit_figure.py`, writing `<WORK>/result_meta.json` (`<= 1 KB`) at script end. For PDFs, read `ledger["sources"][0]["extracted"]["merged_tables"]` from `work_dir / "source_ledger.json"` (fallback `extract_source.extract_all(input_dir)`).

#### Path A — Create Chart (`chart_primitives.py`, Exact 6 Helpers)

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
cp.apply_axes_style(ax2, panel_label="B", title="Secondary Panel", gid="panel_b")
# Native Matplotlib stays unconstrained (bar, plot, scatter, boxplot, pcolormesh, GridSpec, twinx).
# 3. draw_rich_text(target, x, y, segments, fontsize=9.0, ha="center", va="center", coords=None)
cp.draw_rich_text(fig, 0.5, 0.94, [("Genus species", {"italic": True}), (" cohort (", {}), ("n", {"italic": True}), (" = 6, 24 h)", {})], fontsize=9.0)
# 4. annotate_stacked_above(ax, x, y_top, lines, base_pt=4.0, step_pt=10.5, halo=True, zorder=6, fontsize=8.0)
cp.annotate_stacked_above(ax1, x_pos, mean + sd, [f"{mean:.2f}", "**"], base_pt=4.0, step_pt=10.5, halo=True, zorder=6, fontsize=8.0)
# 5. add_sig_bracket(ax, x1, x2, y, text, h_pt=4.0, text_offset_pt=2.5, fontsize=8.0)
# Bottom legend (y=0.115) + wrapped footnote (y=0.018):
# leg = fig.legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, 0.115), ncol=4, borderaxespad=0.0, borderpad=0.2, frameon=False); leg.set_gid("legend")
# fig.text(0.03, 0.018, note, va="bottom", ha="left", fontsize=6.5, linespacing=1.35)
# 6. save_clean_svg(fig, out_svg, *, out_pdf=None, out_png=None, dpi=300, group_renames=None, element_bindings=None, mapping_out=None, env_probe_path=None)
cp.save_clean_svg(fig, out_svg, out_pdf=out_pdf, out_png=out_png, dpi=300, group_renames={"legend_1": "legend"},
    element_bindings=[{"svg_id": "bar_ctrl", "source_file": "materials/data.csv", "source_row": 2, "source_col": "mean", "value": 12.5, "sd": 0.8}],
    mapping_out=out_mapping, env_probe_path=work_dir / "env_probe.json")
plt.close(fig)
(work_dir / "result_meta.json").write_text(json.dumps({"change_log": ["..."], "uncertainty": ["..."]}, ensure_ascii=False, indent=2), encoding="utf-8")
```

- **Table JSON (`*table*.json`)**: `"rows"` with ONLY target rows (`mean`, `sd` [`null` for `NR`/`NA`], `page`); **NEVER** write excluded species/distractor names or numbers anywhere in `*table*.json` (log exclusions ONLY in `result_meta.json` `uncertainty`).
- **PPTX**: `python3 "<SKILL_ROOT>/scripts/chart_primitives.py" build-pptx --png "<OUT>/figure.png" --pptx "<OUT>/figure.pptx" --title "..." --caption "..."`

#### Path B — Source-Preserving SVG Edit (`svg_edit_guard.py`, 5 Helpers)

Pass ONLY `frozen_untouched_ids` to `preserve_ids` (never freeze an edited `<g>`). Signatures: `load_svg(p) -> (tree, root)`, `find_by_id(root, eid)`, `set_text(root, eid, text)`, `update_vertical_bar_and_errorbar(root, bar_id, new_value, baseline_y, y_per_unit, *, err_stem_id=None, err_top_id=None, err_bot_id=None, new_sd=None, label_id=None, label_text=None, label_offset_y=6.0, source_attrs=None)` (`source_attrs` writes `data-*` on `<rect>`; update parent `<g>` via `find_by_id` if present), `save_svg(tree, out)`, `verify_preservation_and_diff(orig, edited, preserve_ids, source_file="")`, `cp.render_svg_to_pdf_and_png(svg, pdf_path=None, png_path=None, dpi=300, env_probe_path=None)`.

```python
# Same argparse header (--input-dir, --work-dir, --output-dir, --skill-root)
sys.path.insert(0, str(Path(args.skill_root) / "scripts"))
import chart_primitives as cp, svg_edit_guard as seg
tree, root = seg.load_svg(orig_svg)
seg.set_text(root, "<axis_id>", "Concentration (μg/mL)")
seg.update_vertical_bar_and_errorbar(root, "<bar_id>", 12.5, 270.0, 5.0, err_stem_id="<e_stem>", err_top_id="<e_top>", err_bot_id="<e_bot>", new_sd=0.8, label_id="<lbl_id>", label_text="12.5", source_attrs={"source-file": "materials/<rev.csv>", "value": "12.5", "sd": "0.8"})
seg.save_svg(tree, out_svg)
diff = seg.verify_preservation_and_diff(orig_svg, out_svg, preserve_ids, source_file="<rev.csv>")
(output_dir / "edit_diff.json").write_text(json.dumps(diff, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
cp.render_svg_to_pdf_and_png(out_svg, pdf_path=out_pdf, png_path=out_png, dpi=300, env_probe_path=work_dir / "env_probe.json")
(work_dir / "result_meta.json").write_text(json.dumps({"change_log": ["..."], "uncertainty": ["..."]}, ensure_ascii=False, indent=2), encoding="utf-8")
```

### Step 3 — Execute & Verify

1. `python3 "<OUT>/<script.py>" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --skill-root "<SKILL_ROOT>"` *(Path B: `<WORK>/edit_figure.py`)*
2. `python3 "<SKILL_ROOT>/scripts/verify_figure.py" --input-dir "<IN>" --work-dir "<WORK>" --output-dir "<OUT>" --ledger "<WORK>/source_ledger.json" --meta-json "<WORK>/result_meta.json" --require-text "<csv>" --forbid-text "<csv>" --require-italic "<csv>" --write-result` *(Path B: add `--preserve-orig "<IN>/materials/<in.svg>" --preserve-ids "<csv>"`)*

### Step 4 — Visual Check & HARD STOP

On exit `2`, fix ALL `defects_by_gate` in ONE edit and re-run Step 3. On exit `0` (`QA_GREEN_INSPECT_ONCE_AND_STOP`), call `read_image` **ONCE**; if clean, emit summary and **STOP IMMEDIATELY**.
