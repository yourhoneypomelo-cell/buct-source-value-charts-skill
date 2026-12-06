# Publication Chart Patterns (`v2.6.0`)

| Archetype | Use For | Avoid When | Encoding & Layout |
| --- | --- | --- | --- |
| **Bar + error** | Zero-anchored group comparisons | Truncated baseline / skewed raw data | Baseline `0`; `#64748B` neg. control (`assign_series_colors`); label true `0.00`, `yerr=np.nan` if `sd==0`. |
| **Grouped/stacked/h-bar** | Two-factor shares, long labels | `> 4` stacked slices | Horizontal bar for labels `> 14` chars (`left=0.20..0.26`); pair hue + hatching. |
| **Line + CI** | Time-course, dose kinetics | Unordered categories | Keep `np.nan` gaps; translucent `± SD`/`95% CI` band + vector markers. |
| **Scatter + OLS** | Correlation, parity | Heavy overplot w/o alpha | Band -> fit -> dots; label equation, *r*, *R*², exact *p*, *n*. |
| **Box/violin + jitter** | Replicate spread (`n >= 5`) | `n <= 3` (plot dots) | Hide fliers; `default_rng(0)` jitter; state whisker rule. |
| **Heatmap** | Expression, z-score, corr. | 1D single vector | `ax.pcolormesh()` (no `imshow()`); `RdBu_r` at `0`; `#E5E7EB` NA hatch + white `"NA"` pill; `wcag_text_color`; `add_clean_colorbar`. |
| **Volcano** | `log₂ FC` vs `−log₁₀ p` | `< 15` features | Dashed FC/FDR cutoffs; vector scatter; non-overlapping top labels. |
| **Kaplan-Meier** | Survival time-to-event | Non-survival shares | Step curve + `|` censors; shared-x `GridSpec` risk table. |
| **Forest** | OR/HR + 95% CI | Raw group means | Log-x for ratios (`refline=1.0`); `left=0.22..0.30`; summary diamond. |
| **ROC / PR** | Threshold trade-offs | Single cutoff | Square aspect; chance/prevalence ref line; AUC `[CI]`. |
| **Dual-Y (`twinx`)** | Paired distinct units | Unrelated series | `right=0.88`; show right spine; match tick fontsize to `style["font_sizes"]["tick"]`. |
| **Spectra** | XRD/FTIR/NMR/HPLC/CV | Coarse peak bins | Invert x where standard (`cm⁻¹`, `ppm`); offset stacked traces. |

## Core Guardrails & Composition

1. **Zero baseline** for bar lengths; **matched Y-axes** on paired panels (sync `ylim`/`yticks` after `add_sig_bracket`).
2. **True zero vs. `NA`**: keep `0.0` plotted (`"0.00"`, `data-value="0.0"`); omit `NA` bars, keep `np.nan` line gaps, call `ax.set_xlim(-0.55, len(xs) - 0.45)` for edge `NA` categories.
3. **Never fabricate** unstated SD, CI, *p*, or stars; state supplied dispersion + italic *n*.
4. **Colorblind-safe + WCAG AA `4.5:1`**: Okabe-Ito/NPG; `#64748B` only for negative/vehicle controls; opaque white halo behind labels near strokes.
5. **Typography**: true `−` (`U+2212`) via `fmt_minus()`, italic genes/species/*n*/*p*/*r*/*R*² via `draw_rich_text()`, `DejaVu Sans` auto-routed first for `U+2070..209F`.
6. **16:9 Slide**: `chart_kit.py build-pptx --png <PNG> --out <PPTX> --title "<distinct headline>" --subtitle "..." --kpi "..." --caption "..."` (`word_wrap=True`, pinned `2000-01-01` timestamps).
7. **Path B SVG Edit**: declarative 9-op `svg_edit.py apply-edit --verify` locking `viewBox`, XML comments/PIs, ancestor CTMs, `preserve_ids`, and `allowed_edit_ids`.
