# Publication Chart Patterns & Composition Playbook

Design reference for `source-value-charts` (chart selection, `>= 4`-panel GridSpec, 16:9 slides, non-bar SVG edits).

## 1. Chart-Selection Matrix (Use / Avoid)

| Archetype | Use For | Avoid When | Encoding & Layout |
| --- | --- | --- | --- |
| **Bar + error bar** | Zero-anchored treatment vs. control | Truncated baseline or skewed raw data | Baseline `0`; slate `#64748B` Control; state SD/SEM/CI; labels above caps (`halo=True`). |
| **Grouped/stacked/h-bar** | Two-factor groups, shares, long labels | `> 4` stacked slices | Horizontal bars for labels `> 14` chars (`left=0.18..0.24`); pair hue + hatching. |
| **Line + CI / time-course** | Longitudinal curves, dose kinetics | Unordered categories | Keep `np.nan` gaps; translucent `± SD`/`95% CI` band + markers. |
| **Scatter + OLS + CI** | Correlation, calibration, parity | Severe overplot without alpha | CI band -> fit line -> dots; show slope/eq + *r*, *R*², exact *p*, *n*. |
| **Box / violin + jitter** | Replicate spread, skew (`n >= 5`) | `n <= 3` (show dots + mean) | Hide fliers; `default_rng(0)` jitter (no sorted streaks); define whiskers. |
| **Heatmap + colorbar** | Expression, z-score, correlation | 1D single vector | `ax.pcolormesh()` (no `imshow()`); `RdBu_r` at `0`; `#E5E7EB` NA + white pill `"NA"`; `wcag_text_color`; `add_clean_colorbar`. |
| **Volcano plot** | Screens (`log2 FC` vs `−log10 p`) | `< 15` features | Dashed FC/FDR lines; vector scatter (no `rasterized=True`); label top hits. |
| **Kaplan-Meier + risk** | Survival time-to-event | Non-survival percentages | Right-censored `|` ticks; aligned risk table via shared-x `GridSpec`. |
| **Forest plot** | OR / HR / effect + 95% CI | Raw group means | Log-x for ratios (`refline=1.0`, diff `0.0`); `left=0.22..0.30`; `[CI]` column. |
| **ROC / PR curve** | Threshold trade-offs (PR for rare +) | Single-cutoff accuracy | Square aspect; chance (ROC) / prevalence (PR) line; AUC `[CI]` in legend. |
| **Dual-Y (`twinx`)** | Paired series, distinct units | Unrelated series | `right=0.88`; show right spine/ticks; color-match labels to series. |
| **Spectra (XRD/FTIR/NMR/HPLC/CV)** | Peak positions, shifts, cycles | Coarse peak-erasing bins | Invert x where standard (FTIR `cm⁻¹`, NMR `ppm`); offset stacked traces. |

## 2. Eight Scientific Encoding Guardrails

1. **Zero baseline** for bar/area lengths; switch to dot/line charts when zooming non-zero ranges.
2. **Matched Y-scales** on paired panels sharing a metric (`MaxNLocator(nbins=5)`, `>= 4` ticks).
3. **Explicit dispersion**: label SD, SEM, 95% CI, or IQR and replicate count (*n*).
4. **Un-imputed `NA`/`NR`**: omit bars, keep `np.nan` gaps, mask heatmap tiles `#E5E7EB` + horizontal `"NA"`, log in `missing_information`.
5. **No fabricated stats**: plot only source or replicate-computed stats; prefer exact `p`-values over unstated stars.
6. **Redundant colorblind-safe coding**: Okabe-Ito/NPG hues + shape/linestyle/hatching; `#64748B` for Control; `#4B5563` for structural legend keys.
7. **WCAG AA `4.5:1` contrast**: dynamic tile ink (`wcag_text_color`), white pill behind `"NA"`, white halo (`halo=True, zorder=6`) near lines.
8. **Unicode & italics**: true minus `−` (`U+2212`), spaces around `=`, `<`, `±`, italic *n*, *p*, *r*, *R*², italic genes/species via `draw_rich_text()`, upright proteins/units/times, `DejaVu Sans` for `⁻` (`U+207B`).

## 3. Five Composition Patterns

- **Single panel (`89–120 × 75–95 mm`)**: `top=0.81, bottom=0.21, left=0.14, right=0.95`; suptitle `11.5 pt` bold `y=0.955`, optional muted subtitle `8.5 pt` `y=0.895`, `#4B5563` footnote `7.0 pt`.
- **Multi-panel GridSpec (`1x2`, `1x3`, `2x2`, small multiples)**: 1-row (`175–185 × 95–115 mm`) `top=0.81, bottom=0.25, wspace=0.36` (`0.46` with Panel A colorbar; `<=90 mm`: `top=0.76`, omit redundant subtitle). 2-row (`180 × 140–170 mm`) `top=0.88, bottom=0.15, hspace=0.44, wspace=0.38`, legend `y=0.045`. Share outer labels on `>= 4` facets.
- **Inset / zoom / secondary strip**: `ax.inset_axes([x0, y0, w, h])` (`>= 7.0 pt` ticks); stack residual or KM risk strips via `GridSpec(2, 1, height_ratios=[3.6, 1.0], hspace=0.08)` sharing `xlim`.
- **Source-preserving partial edit**: mutate authorized marks via `svg_edit_guard.py`; freeze `viewBox`, comments, ancestor CTMs, `frozen_untouched_ids`; use `label_offset=None` and `allowed_edit_ids`.
- **16:9 academic slide (`13.333 × 7.5 in`)**: `build-pptx` with `--kicker`, action `--title` (distinct from baked-in title), `--takeaways "k1 | k2 | k3"`, figure card, `--caption`/`--source-note`, `--notes`, `--preview-png`.

## 4. Capability-Boundary Matrix (Innovation Evidence)

| Dimension | `source-value-charts` | Zero-Skill Matplotlib | Static Templates |
| --- | --- | --- | --- |
| **Ingestion** | BOM-safe CSV, multi-sheet XLSX, PDF Symbol `μ` + OCR, Office, SVG SHA-256 | Ad-hoc; fragile on BOM/PDF | Manual paste |
| **Provenance** | `element_mapping.json` (`svg_id <-> cell`), raw `Decimal` reread, OLS read-back | None | None |
| **SVG DOM edit** | In-place rect/path/polygon/`<g>`/CTM, I-beam errbars, non-bar marks, CTM lock | Full re-plot | GUI editing |
| **Visual QA** | 6-gate offline: Chromium OBB/SAT, paint-order halo, `TTFont` cmap, PDF CJK | Eyeballing | None |
| **Determinism** | Normalized SVG/PDF/PPTX metadata & ZIP timestamps; editable `<text>` | Volatile timestamps | GUI-dependent |
| **Negative scope** | **No** statistical test selection, experimental design, or pathway schematics | Unbounded | Fixed style |
