# Synthetic Minimal Example (Create, Update, Preserve-Edit & Verify)

> **Synthetic Notice**: `examples/synthetic_table.json` (`Control`/`Compound_X`) is placeholder test data only; never copy into real tasks.

## 1. Standalone Demo & Path A Create

```bash
PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/examples/run_synthetic_example.py --out-dir ./svc_synth_out
SKILL_ROOT=/skills/weekly-skill
python3 "$SKILL_ROOT/scripts/ingest.py" --input-dir /input --work-dir /app/work --output-dir /app/output --init-skeleton
python3 /app/output/build_figure.py --input-dir /input --work-dir /app/work --output-dir /app/output --skill-root "$SKILL_ROOT" ; python3 "$SKILL_ROOT/scripts/verify_qa.py" --input-dir /input --work-dir /app/work --output-dir /app/output --ledger /app/work/source_ledger.json --meta-json /app/work/result_meta.json --require-italic "Genus species" --write-result
```

## 2. Update, Revision Check, Reverse Lookup & Path B Edit

```bash
python3 "$SKILL_ROOT/scripts/chart_kit.py" update-cell --source /input/materials/data.csv --row 4 --col mean --value 55.0 --out /app/work/data_rev.csv --out-record /app/output/update_record.json
python3 "$SKILL_ROOT/scripts/verify_qa.py" check-revision --before-svg /app/work/before.svg --after-svg /app/output/figure.svg --before-mapping /app/work/m0.json --after-mapping /app/output/element_mapping.json --change-record /app/output/update_record.json --preserve-ids panel_b --out-json /app/output/revision_check.json
python3 "$SKILL_ROOT/scripts/verify_qa.py" reverse-lookup --mapping /app/output/element_mapping.json --query "p0_bar_i0"
python3 "$SKILL_ROOT/scripts/svg_edit.py" apply-edit --spec /app/work/edit_spec.json --input-dir /input --work-dir /app/work --output-dir /app/output --meta /app/work/result_meta.json --verify
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s /skills/weekly-skill/tests -v
```
