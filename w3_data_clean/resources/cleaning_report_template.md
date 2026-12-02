# Literature Data Cleaning & Standardization Report

> **Case ID**: `{{CASE_ID}}`
> **Run Status**: `{{RUN_STATUS}}`
> **Rulebook Version**: `{{RULEBOOK_VERSION}}`
> **Generated At (UTC)**: `{{GENERATED_AT}}`

---

## 1. Executive Summary & Row Accountability

| Metric | Count | Verification Invariant |
|---|---:|---|
| Input Source Files Parsed | {{INPUT_FILES_COUNT}} | All readable data files under `/input/` |
| Total Input Records (`input_rows`) | {{INPUT_ROWS}} | Exact source count |
| Retained Canonical Records (`retained_rows`) | {{RETAINED_ROWS}} | Exported to `cleaned_dataset.csv` / `.json` |
| Merged Duplicate Extractions (`logged_deduped_rows`) | {{DEDUPED_ROWS}} | Every absorbed row logged in `merge_log` |
| Quarantined / Conflicting Records (`logged_quarantined_rows`) | {{QUARANTINED_ROWS}} | Preserved verbatim in `quarantined_records.json` |
| Accountability Conservation (`input == retained + deduped + quarantined`) | {{CONSERVATION_CHECK}} | Zero silent row drops |

---

## 2. Input Data Quality Profile

- **Encoding & Mojibake Findings**: {{ENCODING_SUMMARY}}
- **Locale Detection**: {{LOCALE_SUMMARY}}
- **Missing-Value Sentinel Variants Detected**: {{MISSING_SENTINELS_SUMMARY}}
- **Compound Measurement Cells Detected**: {{COMPOUND_CELLS_SUMMARY}}
- **Unit Heterogeneity Detected**: {{UNIT_HETEROGENEITY_SUMMARY}}

---

## 3. Field Mapping & Unmapped Fields (`规得齐`)

{{FIELD_MAPPING_TABLE}}

**Unmapped Fields (Preserved Verbatim)**: {{UNMAPPED_FIELDS}}

---

## 4. Unit & Numeric Format Standardization Ledger (`换得准`)

All converted fields retain `raw_value` verbatim alongside `unit_raw`, `unit_std`, exact `formula`, `conversion_factor`, and `rule_id`.

{{UNIT_CONVERSION_LEDGER}}

---

## 5. Deduplication & Context-Isolation Log (`合得对`)

- **Auto-Merged Duplicate Extractions (`R-DEDUP-001` / `R-DEDUP-002`)**: {{MERGED_GROUPS_COUNT}} groups ({{DEDUPED_ROWS}} absorbed rows).
- **Distinct Experimental Contexts Protected from Merge (`R-DEDUP-004`)**: {{DISTINCT_PROTECTED_COUNT}} clusters.
- **Same-Context Conflicts Quarantined (`R-DEDUP-003`)**: {{CONFLICT_GROUPS_COUNT}} groups ({{CONFLICT_ROWS_COUNT}} rows).

{{DEDUP_AND_CONFLICT_SUMMARY}}

---

## 6. Quarantine, Uncertainty & Human-Review Register (`追得回`)

Items below were **NOT** silently imputed, coerced, or resolved by guesswork. Each item retains its exact input locator and explicit uncertainty tag (`[UNCONVERTIBLE_UNIT]`, `[AMBIGUOUS_VALUE]`, `[NOT_REPORTED]`, `[BELOW_DETECTION_LIMIT]`, `[CONFLICT_IN_SOURCE]`, `[OUT_OF_RANGE]`, `[UNREADABLE]`).

{{HUMAN_REVIEW_REGISTER}}

---

## 7. Provenance & Reproducibility

- Cleaned Dataset (CSV): `cleaned_dataset.csv`
- Cleaned Dataset (JSON): `cleaned_dataset.json`
- Cell-Level Transformation Log: `transformation_log.json`
- Quarantined Records & Conflicts: `quarantined_records.json`
- Structured Deliverable: `result.json`
- Independent Verification Gate: run `clean_data_verify.py` to independently audit row accountability, unit conversion math, anti-fabrication, and `output_contract` compliance.
