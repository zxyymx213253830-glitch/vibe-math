# Literature Data Cleaning & Standardization Skill (`lit-data-clean-standardize`)

A deterministic, zero-dependency (Python 3.8+ stdlib baseline), provenance-preserving Agent Skill for cleaning, standardizing, deduplicating, and independently verifying structured scientific datasets extracted from research literature.

---

## 1. Architecture & Package Contents

```text
submission/
├── SKILL.md                               # Harbor Agent operational workflow & runtime contract
├── README.md                              # Documentation, rulebook specification, and reuse guide
├── GITHUB_URL.txt                         # Public repository URL
├── scripts/
│   ├── lit_data_profile.py                # Script 1: Multi-format profiler & source document indexer
│   ├── lit_data_standardize.py            # Script 2: Rule-driven standardization & quarantine engine
│   └── clean_data_verify.py               # Script 3: Independent zero-trust verification gate
├── resources/
│   ├── unit_schema_rules.json             # Versioned, priority-ordered rulebook & SI/schema dictionaries
│   └── cleaning_report_template.md        # Reusable Markdown cleaning & audit report template
└── examples/
    └── minimal_example.md                 # Illustrative end-to-end messy-literature cleaning walkthrough
```

---

## 2. Installation & Dependency Matrix

| Component | Baseline (Zero External Dependencies) | Optional Accelerators (Auto-Detected with Graceful Fallback) |
|---|---|---|
| Core Pipeline (`lit_data_profile.py`, `lit_data_standardize.py`, `clean_data_verify.py`) | **Python 3.8+ standard library only** (`csv`, `json`, `re`, `math`, `zipfile`, `xml.etree.ElementTree`, `argparse`) | None required |
| Tabular & Structured Inputs | `.csv`, `.tsv`, `.json`, `.jsonl`, `.xlsx` (stdlib ZIP+XML), `.md` tables, `.tex` tabular, `.xml`, `.txt` | `openpyxl` (optional faster `.xlsx` reader) |
| Original Paper PDF Cross-Check | Graceful unavailable notice (never crashes) | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` / `PyPDF2` -> `pdftotext` CLI |

No `pip install` step is required to run the full cleaning and verification pipeline on tabular/structured literature extractions.

---

## 3. Quickstart

Given an input directory containing `case.json`, `task.md`, and extracted literature tables:

```bash
# Step 1: Profile all input files and extract the case contract
python3 scripts/lit_data_profile.py \
  --input-dir /input \
  --work-dir /app/work

# Step 2: Standardize records, generate logs/quarantine/report, and save early result.json checkpoint
python3 scripts/lit_data_standardize.py \
  --work-dir /app/work \
  --output-dir /app/output \
  --init-checkpoint /app/output/result.json

# Step 3: Run independent zero-trust verification gate
python3 scripts/clean_data_verify.py \
  --input-dir /input \
  --work-dir /app/work \
  --output-dir /app/output \
  --result-json /app/output/result.json \
  --strict
```

---

## 4. Core Methodology

### 4.1 Priority-Ordered Rulebook (`resources/unit_schema_rules.json`)

Every automated transformation and every human-review refusal maps to an explicit numbered rule executed in ascending priority (`10 -> 80`):

| Priority | Rule Family | Scope | Auto vs. Human Review |
|---:|---|---|---|
| 10–15 | `R-ENC-001..003` | BOM/CRLF stripping, verified UTF-8-as-Latin1/CP1252 mojibake repair, `U+FFFD` flagging | Repair auto-logged; `U+FFFD`/malformed rows -> `human_review` |
| 20–22 | `R-FLD-001..002` | Canonical field mapping via alias/override tables, header-embedded unit extraction | Auto-logged; collisions flagged `[AMBIGUOUS_SCHEMA]`; unknowns preserved in `unmapped_fields` |
| 30–32 | `R-MIS-001..003` | Taxonomy of missing sentinels (`not_reported`, `below_detection_limit`, `not_applicable`, `unreadable_or_error`) | Normalized to `null` (NEVER imputed as `0.0`); preserved with reason & tag |
| 40–48 | `R-NUM-001..002`, `R-CMP-001..004` | US/EU numeric locale parsing, scientific notation, `mean ± sd`, `median (IQR)`, `95% CI`, `<LOD`, ranges | Decomposed into typed columns; `raw_value` preserved verbatim |
| 50 | `R-SYN-001` | DOI URL stripping, Greek/whitespace normalization, controlled entity/metric synonyms | Auto-logged; distinct chemical polymorphs/species are never conflated |
| 60–63 | `R-UNIT-001..004` | Exact 7D SI dimensional + affine conversions + CODATA 2018 `eV <-> kJ/mol`; refusal of missing-constant conversions | Exact dimensional conversions auto-logged; molar-mass/density/assay/unknown conversions -> `[UNCONVERTIBLE_UNIT]` |
| 70–73 | `R-DEDUP-001..004` | Exact & format-variant duplicate merging, same-context conflict quarantine, distinct-context protection | Agreeing same-context duplicates merged; conflicts quarantined (`DO_NOT_MERGE`); distinct contexts protected |
| 80 | `R-RNG-001` | Advisory physical domain checks (`T < 0 K`, negative concentration, pH bounds, `[0%, 100%]` bounded rates) | Flagged `[OUT_OF_RANGE]` without silent deletion |

### 4.2 Exact 7D Dimensional & Affine Unit Engine

Units are resolved into 7D SI basis vectors `(kg, m, s, A, K, mol, cd)` plus exact linear scale factors, affine temperature modes (`°C`, `°F`), and special fraction/assay tags (`ratio`, `wt_frac`, `vol_frac`, `mol_frac`, `assay:*`).

- **Composite Expressions Supported**: `mg/L`, `ug/mL`, `μg·mL⁻¹`, `kJ mol^-1`, `kcal/mol`, `eV`, `W/(m·K)`, `mA cm-2`, `g/cm^3`, `mAh/g`, `Pa/kPa/MPa/bar/atm/Torr/mmHg/psi`, `ms/s/min/h/day`, `Å/nm/um/mm/cm/m`, etc.
- **Affine Uncertainty Physics**: Converting `25.0 ± 0.5 °C` to `K` produces `value_std = 298.15` and `error_std = 0.5` (linear scale only; the `+273.15` offset is NEVER applied to uncertainty bars, while both endpoints of a range `20–30 °C` receive `+273.15`).
- **Universal CODATA Conversion**: `1 eV * N_A = 96.48533212331002 kJ/mol` (`e = 1.602176634e-19 C`, `N_A = 6.02214076e23 mol^-1`, exact SI 2019 definitions).
- **Explicit Scientific Refusals**: Dimensional mismatches matching `M/N` (`mM -> mg/L`), `M/L^3` (`wt% -> vol%`, `mg/kg -> mg/L`, `g -> mL`), matrix/gas-law ratios (`ppm -> mg/m^3`), or biological assays (`IU -> mg`) are automatically refused and tagged `[UNCONVERTIBLE_UNIT: requires_molar_mass]` (etc.) with `value_std = null`.

### 4.3 Context-Isolated Deduplication & Row Accountability

Every input record receives a deterministic `input_uid` and a canonical `context_signature` constructed from source provenance (`source_id`, `doi`, `table_id`) and experimental context (`condition`, `method`, `sample_id`, `temperature_cond`, `ph_cond`).

- Every `input_uid` lands in **exactly one** disjoint bucket:
  $$\text{input\_rows} = \text{retained\_rows} + \text{logged\_deduped\_rows} + \text{logged\_quarantined\_rows}$$
- Same-identity or same-context records with conflicting values are **never averaged or silently resolved**; the entire conflict cluster is preserved verbatim in `quarantined_records.json` with `decision = "DO_NOT_MERGE"`.
- Records sharing `(entity, metric)` across different papers, experimental conditions, or replicates are never merged and are explicitly audited under `preserved_distinct_contexts` (`R-DEDUP-004`).

### 4.4 Independent Verification Gate (`scripts/clean_data_verify.py`)

Script 3 re-reads `/input/` directly and executes an independent unit engine (not imported from Script 2) to verify:
1. Exact row accountability conservation and disjoint UID partitioning (catches silent row drops and phantom rows).
2. Verbatim `raw_value` and real `source_locator` preservation.
3. Independent unit conversion arithmetic (scale, affine offset, and error-bar scaling) plus refusal of forbidden dimensional coercions.
4. Zero silent imputation of missing sentinels and preservation of censored inequality qualifiers (`<`, `<=`, `>`, `>=`).
5. Zero IEEE `NaN`/`Infinity` tokens, zero residual mojibake in standardized fields, and rectangular CSV type hygiene.
6. Deduplication/conflict isolation integrity.
7. Harbor `result.json` verbatim `case_id` and full `output_contract` compliance.

---

## 5. Customizing & Reusing for Your Own Datasets

To reuse this Skill on any new literature corpus without editing Python code:

1. **Extend Rules**: Add domain-specific field aliases, metric target units, entity synonyms, or missing sentinels to `resources/unit_schema_rules.json`, or pass a lightweight per-project JSON file via `--config my_rules.json`:
   ```json
   {
     "decimal_locale": "eu",
     "target_units": {
       "ic50": "nM",
       "bandgap": "eV",
       "thermal_conductivity": "W/(m*K)"
     },
     "field_mapping": {
       "Compound_Name": "entity",
       "Measured_Result": "value",
       "Reported_UOM": "unit"
     },
     "synonyms": {
       "anatase titanium(iv) oxide": "TiO2 (anatase)"
     },
     "context_keys": ["doi", "table_id", "condition", "solvent", "sample_id"]
   }
   ```
2. **Switch Table Layout**: Use `--layout wide` for multi-property wide spreadsheets or `--layout long` for tidy `(entity, metric, value, unit)` extraction tables (`--layout auto` detects automatically).
3. **Self-Check**: Always finish with `clean_data_verify.py --strict` to confirm zero silent drops, zero arithmetic drift, and zero imputation leakage.

---

## 6. Known Limitations & Non-Goals

- **No Substance-Specific Physical Constant Lookup**: The Skill deliberately refuses conversions requiring external molecular weight, solution/matrix density, temperature/pressure gas-law state, or biological assay potency (`mM -> mg/L`, `wt% -> vol%`, `IU -> mg`) unless explicit per-substance physical properties are verified separately.
- **No Automated Scientific Conflict Adjudication**: When two records from the same source/context disagree beyond numeric tolerance, the Skill quarantines both records for human/literature adjudication rather than voting or averaging.
- **Scanned Image-Only PDFs**: Without an OCR engine, image-only PDFs yield empty extracted text in `source_docs_index.json` and are reported honestly rather than guessed.
- **Date Ambiguity**: Slash dates such as `03/04/2023` (MM/DD vs. DD/MM) are profiled as format drift rather than guessed without an explicit locale/date specification.
