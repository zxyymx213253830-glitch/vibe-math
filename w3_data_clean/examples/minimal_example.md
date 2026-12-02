# Minimal End-to-End Example

> **[ILLUSTRATIVE EXAMPLE — NOT A FORMAL BENCHMARK CASE]**
> All records, DOIs, and outputs below are synthetic illustrative data created solely to demonstrate the interface, rulebook behavior, and verification workflow of `lit-data-clean-standardize`.

---

## 1. Illustrative Input Files

### `/input/case.json`
```json
{
  "case_id": "DEMO-LIT-CLEAN-001",
  "output_contract": {
    "required_fields": [
      "case_id",
      "cleaned_records",
      "quarantined_and_conflicts",
      "field_mapping_summary",
      "change_records",
      "summary"
    ]
  },
  "target_units": {
    "temperature": "K",
    "concentration": "ug/mL",
    "activation_energy": "kJ/mol"
  }
}
```

### `/input/extracted_papers.csv` (contains mojibake, compound cells, mixed units, `<LOD`, missing sentinel, unconvertible `mM`, duplicate extraction, same-ID conflict, and distinct experimental conditions)
```csv
row_id,doi,material,property,reported_value,reported_unit,condition,page
R01,https://doi.org/10.1000/demo.1,Titanium dioxide,Conc.,12.5 Â± 0.4,mg/L,pH 7.0; 25 C,p.4
R02,10.1000/demo.1,TiO2,Concentration,12.5 ± 0.4,ug/mL,pH 7.0; 25 C,p.4
R03,10.1000/demo.1,TiO2,Temp,25.0 ± 0.5,°C,Ambient,p.5
R04,10.1000/demo.1,TiO2,Concentration,<0.01,mg/L,Blank control,p.5
R05,10.1000/demo.1,TiO2,Concentration,N/A,mg/L,Dark control,p.6
R06,10.1000/demo.2,ZnO,Concentration,10,mM,pH 7.0,p.3
R07,10.1000/demo.2,ZnO,Ea,1.0,eV,Annealed 400 C,p.7
R08,10.1000/demo.2,ZnO,Ea,1.2,eV,Annealed 600 C,p.7
R09,10.1000/demo.3,Al2O3,Temp,300,K,Run A,p.2
R09,10.1000/demo.3,Al2O3,Temp,345,K,Run A,p.2
```

---

## 2. Exact CLI Invocation

```bash
# Stage 1: Profile inputs and extract case contract
python3 /skills/weekly-skill/scripts/lit_data_profile.py \
  --input-dir /input \
  --work-dir /app/work

# Stage 2: Standardize with provenance preservation and Stage-2 checkpoint
python3 /skills/weekly-skill/scripts/lit_data_standardize.py \
  --work-dir /app/work \
  --output-dir /app/output \
  --init-checkpoint /app/output/result.json

# Stage 3: Independent zero-trust verification gate
python3 /skills/weekly-skill/scripts/clean_data_verify.py \
  --input-dir /input \
  --work-dir /app/work \
  --output-dir /app/output \
  --result-json /app/output/result.json \
  --strict
```

---

## 3. Illustrative Console Output

```text
[PROFILE OK] case_id=DEMO-LIT-CLEAN-001 tables=1 input_rows=10 source_docs=0 mojibake=1 exact_dup_extra=0
[STANDARDIZE OK] case_id=DEMO-LIT-CLEAN-001 input=10 retained=7 deduped=1 quarantined=2 conservation=PASS changes=26 review_items=4
[VERIFY PASS] case_id=DEMO-LIT-CLEAN-001 errors=0 warnings=0 input=10 retained=7 deduped=1 quarantined=2 unit_checks=5
```

---

## 4. Key Illustrative Results Demonstrated

| Input Rows | Rule(s) Triggered | Outcome |
|---|---|---|
| `R01` + `R02` (`12.5 Â± 0.4 mg/L` vs `12.5 ± 0.4 ug/mL`, same DOI & condition) | `R-ENC-002`, `R-SYN-001`, `R-CMP-001`, `R-UNIT-001`, `R-DEDUP-002` | Mojibake repaired (`raw_value` preserved), `Titanium dioxide -> TiO2`, `mg/L -> ug/mL` (`factor=1.0`), merged into 1 canonical record with `merged_from=["extracted_papers.csv#t0#r2"]`. |
| `R03` (`25.0 ± 0.5 °C -> K`) | `R-CMP-001`, `R-UNIT-001` | `value_std = 298.15`, `error_std = 0.5` (affine `+273.15` applied ONLY to value, NEVER to uncertainty). |
| `R04` (`<0.01 mg/L -> ug/mL`) | `R-CMP-003`, `R-UNIT-001` | `qualifier_op = "<"`, `value_std = 0.01`, `unit_std = "ug/mL"` (censored inequality preserved). |
| `R05` (`N/A`) | `R-MIS-001` | `value_num = null`, `value_std = null`, `missing_reason = "not_reported"`, `uncertainty_tags = ["[NOT_REPORTED]"]` (NEVER imputed as `0.0`). |
| `R06` (`10 mM -> ug/mL`) | `R-UNIT-003` | Conversion refused; `value_std = null`, `unit_std = null`, `uncertainty_tags = ["[UNCONVERTIBLE_UNIT: requires_molar_mass]"]`. |
| `R07` vs `R08` (`1.0 eV` at `400 C` vs `1.2 eV` at `600 C`) | `R-UNIT-001`, `R-DEDUP-004` | Converted via CODATA `e*N_A` (`96.4853321233` & `115.782398548 kJ/mol`); **NOT merged** because `condition` differs (`preserved_distinct_contexts`). |
| `R09` + `R09` (`300 K` vs `345 K`, same ID & context) | `R-DEDUP-003` | **DO NOT MERGE**; both rows segregated verbatim to `quarantined_records.json` with `[CONFLICT_IN_SOURCE]`. |

**Row Accountability Conservation Check**:
`input_rows (10) == retained_rows (7) + logged_deduped_rows (1) + logged_quarantined_rows (2)` -> **PASS (zero silent row drops)**.
