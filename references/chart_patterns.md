# Publication Chart Patterns (`v5.0-lite`)

## 1. Twelve-Archetype Matrix

| Archetype | Use For | Avoid | `chart_kit.py` Encoding |
| --- | --- | --- | --- |
| **Bar+error** | Zero-anchored vs control | Skew/trunc | Base `0`; `#64748B` Control; `add_errorbars`, `annotate_stacked_above(halo=True)`. |
| **Grouped/h-bar** | 2-factor, long labels | `>4` stacks | `plot_grouped_bars`; h-bar `>14` chars (`left=0.22..0.28`, `fit_hbar_labels(..., 26)`). |
| **Line+CI** | Time/dose kinetics | Unordered | `np.nan` gaps; translucent CI band; keep missing tracks. |
| **Scatter+OLS** | Correlation, parity | Overplot | `plot_scatter_ols`: CI->fit->dots; *r*, *R*², *p*, *n*. |
| **Box/violin** | Replicates (`n>=5`) | `n<=3` | Hide fliers; `default_rng(0)` jitter; `summarize_nested_samples`. |
| **Heatmap** | Matrix, z-score | 1D vector | `plot_heatmap`: `pcolormesh`, `TwoSlopeNorm(vcenter=0)`, hatched `NA`, dotted `absent`, `wcag_text_color`. |
| **Volcano** | `log2FC` vs `-log10p` | `<15` rows | Dashed thresholds; vector scatter; haloed hits. |
| **KM+risk** | Survival | Non-surv % | Censored `|` ticks; aligned shared-x `GridSpec` risk table. |
| **Forest** | OR/HR + 95% CI | Raw means | Log-x ratios (`refline=1.0`, diff `0.0`); `left=0.22..0.30`. |
| **ROC/PR** | Threshold trade-offs | 1 cutoff | Square aspect; chance line; AUC `[CI]` in legend. |
| **Dual-Y** | Paired distinct units | Unrelated | `right=0.88`; right spine; color-match labels; ticks `>=7.5 pt`. |
| **Spectra** | XRD/FTIR/NMR/CV | Coarse | Invert x (FTIR `cm⁻¹`, NMR `ppm`); stacked traces. |

## 2. Ten Guardrails & Layout

1. **Zero baseline & matched Y**: Anchor bars at `0`; match paired Y-axes (`MaxNLocator(nbins=5)`).
2. **Floors & footnotes**: `top - bottom >= 0.50` (`h_fill >= 0.48`), body/ticks `>= 7.5 pt`, footnote `y >= 0.042` (`add_figure_footnote`, `>= 7.2 pt`), humanized `snake_case`.
3. **H-bar wrap**: `fit_hbar_labels(ax, labels, style, max_chars=26)`; keep raw labels in mapping.
4. **Nested samples**: `summarize_nested_samples(rows, group_col, sample_col, value_col, error="sem")`.
5. **Diverging heatmap**: `vcenter=0.0` (`TwoSlopeNorm`), true `0.0` (`"0.00"`), hatched `NA`, dotted `absent`.
6. **`<LOD` & gaps**: Never cast `<LOD`/`BLQ`/`ND` to `0`; log in `result_meta.json["uncertainty"]`.
7. **Honest stats**: Label SD/SEM/95% CI/IQR + *n*; asymmetric `(lo, hi)` via `add_errorbars`; no invented *p*.
8. **Colorblind-safe**: Okabe-Ito/NPG (`assign_series_colors`) + hatch; `#64748B` neg. control.
9. **WCAG AA `4.5:1`**: `wcag_text_color()`, white pill on `"NA"`, white halo (`halo=True, zorder=6`).
10. **Unicode & italics**: True `−` (`fmt_minus`), spaces around `=`/`<`/`±`, italic *n*/*p*/*r*/*R*²/genes/species (`draw_rich_text`), upright proteins/units, `DejaVu Sans` for `⁻`.
- **Single (`89–120×75–100 mm`)**: `top=0.81, bottom=0.22, left=0.15, right=0.95`. **Multi**: 1-row (`175–185×100–112 mm`) `top=0.78, bottom=0.28, wspace=0.36` (`0.46` cbar); 2-row (`180×145–175 mm`) `top=0.87, bottom=0.16, hspace=0.44, wspace=0.38`.
- **Path B / PPTX / Scope**: 9-op `svg_edit.py apply-edit`; `build_pptx_preview`. **No** stat selection, exp. design, or non-data schematics.
