# Publication Chart Patterns (`v4.0.0`)

| Archetype | Use For | Avoid When | Encoding & Layout |
| --- | --- | --- | --- |
| **Bar / Grouped Bar** | Zero-anchored group comparisons | Truncated baseline / skewed raw data | Baseline `0`; `#64748B` neg. control; true `0.00` retained (`data-value="0.0"`); `sample_col` for nested replicates. |
| **Horizontal Bar (`hbar`)** | Long category / pathway names | Ordered time series | Auto-wraps full labels in left margin (up to 45% width), centered beside bar; intact source text in mapping. |
| **Line + CI / Schedule** | Time-course, dose kinetics | Unordered categories | Independent per-series `x`; `np.nan` gaps; `schedule` no-reading track (square=reported missing, circle=planned absence); `<LOD` hollow markers. |
| **Scatter + OLS / Volcano** | Correlation, parity, differential omics | Heavy overplot without alpha | Supports `xerr`/`yerr`; `fit_ols: true` auto-places `r`/`R²`/`p`/`n` stats box + 95% CI ribbon; numeric-x provenance (`x_source_col`). |
| **Box / Violin + Jitter** | Replicate spread (`n >= 5`) | `n <= 3` (plot dots) | Deterministic jitter; explicit whisker rule; matched `sharey` when comparable. |
| **Heatmap (Wide or Long)** | Expression, Z-score, matrix | 1D vector | `pcolormesh()` (never rasterized); `TwoSlopeNorm(vcenter=center)` for asymmetric diverging limits; measured `0.0` vs hatched `reported_missing` vs dotted `absent_pair`; retains all-NA rows. |
| **Forest** | OR / HR + 95% CI | Raw group means | Log-x (`refline=1.0`), summary diamond, aligned right text column. |
| **Dual-Y / Custom** | Paired distinct units, bespoke/Office | Unrelated series | `twinx` matched ticks; use concise pure-Matplotlib or native Office chart editor when outside the 8 archetypes. |

## Core Guardrails

1. **Nested Replicates**: Pass `sample_col` when technical replicates belong to independent biological samples — never pool replicates flat as independent `n`.
2. **Pre-Reported Intervals**: Pass `ci_low_col`/`ci_high_col`; a single blank bound keeps the observation visible without inventing an interval.
3. **Zero vs. Missing vs. Qualified**: Plot true `0.0` on numeric scale; never impute `NA`/`NR`/`ND`; preserve `<LOD`/`>ULOD` bounds with explicit qualifier markers.
4. **Long Labels & Legends**: Both `hbar` categories and right/bottom legends auto-wrap while preserving plotting area and exact source strings in `element_mapping.json`.
5. **Typography & 16:9 Slide**: Editable `<text>` (`svg.fonttype="none"`), true `−` (`U+2212`), italic genes/species/*n*/*p*/*r*/*R*², `DejaVu Sans` for `U+2070..209F`; `chart_tool.py build-pptx` creates deterministic 16:9 slides (`word_wrap=True`, pinned `2000-01-01` ZIP timestamps).
6. **Path B SVG Edit**: `svg_edit.py apply-edit --verify` locks `viewBox`, XML comments/PIs, ancestor CTMs, `preserve_ids`, and `allowed_edit_ids`.
