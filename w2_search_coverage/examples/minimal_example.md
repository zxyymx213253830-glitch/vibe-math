# Minimal Illustrative Example (`[EXAMPLE_ONLY]`)

> **IMPORTANT NOTICE (`[EXAMPLE_ONLY]`)**: All records, DOIs, counts, and outputs in this file are **synthetic illustrative examples** demonstrating the CLI interface and end-to-end workflow. They are NOT formal evaluation cases or pre-computed answers.

---

## 1. Illustrative Input Layout (`/input/`)

Suppose `/input/` contains four small files:

1. `/input/case.json`:
```json
{
  "case_id": "EXAMPLE-SYNTH-001",
  "output_contract": {
    "required": [
      "case_id",
      "coverage_summary",
      "hit_miss_ledger",
      "omission_analysis",
      "supplementary_retrieval",
      "database_overlap"
    ]
  }
}
```

2. `/input/seed_papers.csv` (frozen gold-standard reference set, 5 eligible papers):
```csv
ref_id,doi,title,authors,year,abstract,keywords,database,inclusion_reason
REF-001,10.1000/ex.001,Graph neural networks for molecular property prediction,Zhang L,2022,We apply graph neural networks to molecular property prediction.,graph neural network; molecular property,PubMed,Benchmark anchor
REF-002,10.1000/ex.002,Message passing architectures for drug discovery,Chen W,2023,Message passing neural architectures improve drug discovery screening.,message passing; drug discovery,PubMed,Known synonym paper
REF-003,10.1000/ex.003,Molecular solubility estimation using geometric deep learning,Li M,2022,Our graph neural network predicts aqueous solubility reliably.,geometric deep learning; solubility,PubMed,Term only in abstract
REF-004,10.1000/ex.004,Early molecular graph representations for toxicity,Wang H,2018,Graph neural network applied to molecular property toxicity.,graph neural network; toxicity,PubMed,Pre-2020 foundational work
REF-005,10.1000/ex.005,Graph neural network review and benchmark for molecular property,Liu Y,2023,Comprehensive graph neural network benchmark and review for molecular property.,benchmark; molecular property,PubMed,Excluded by NOT review
```

3. `/input/queries.json` (baseline strategy with intentional flaws):
```json
{
  "queries": [
    {
      "query_id": "Q1",
      "query_string": "TI:(\"graph neural network\" OR \"graph neural networks\") AND \"molecular property\" NOT review",
      "databases": ["PubMed"],
      "field_scope": "TI+AB+KW+FT",
      "date_from": 2020,
      "date_to": 2024,
      "stage": "baseline"
    }
  ]
}
```

4. `/input/pubmed_hits.json` (retrieved baseline snapshot — only `REF-001` plus 2 non-seed candidates).

---

## 2. Exact CLI Execution Commands

### Stage 1: Intake & Reference-Set Freeze
```bash
python3 -B /skills/weekly-skill/scripts/search_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work
```

### Stage 2: Coverage Audit, Omission Diagnosis & Supplementary Simulation
```bash
python3 -B /skills/weekly-skill/scripts/coverage_omission_audit.py \
  --index /app/work/search_index.json \
  --work-dir /app/work \
  --case-json /input/case.json \
  --revised-query '("graph neural network*" OR "message passing") AND ("molecular property" OR "drug discovery" OR solubility)' \
  --init-checkpoint /app/output/result.json
```

### Stage 4: Strict Grounding & Contract Verification (after drafting `/app/output/coverage_report.md` and finalizing `/app/output/result.json`)
```bash
python3 -B /skills/weekly-skill/scripts/coverage_grounding_verify.py \
  --index /app/work/search_index.json \
  --audit /app/work/coverage_audit.json \
  --report /app/output/coverage_report.md \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --out /app/work/verification_report.json \
  --strict
```

---

## 3. Illustrative Output Excerpt (`[EXAMPLE_ONLY]`)

### Script 2 Console Summary (Illustrative)
```json
{
  "status": "ok",
  "case_id": "EXAMPLE-SYNTH-001",
  "execution_mode": "LOCAL_SNAPSHOT_VERIFIED",
  "reference_set_version": "refset-a1b2c3d4e5f60718",
  "baseline_coverage": {
    "reference_set_total": 5,
    "reference_set_eligible": 5,
    "hits_eligible": 1,
    "misses_eligible": 4,
    "coverage_rate_eligible_pct": 20.0,
    "omission_rate_eligible_pct": 80.0
  },
  "omission_causes": [
    {"cause": "MISSING_SYNONYM", "count": 1, "ref_ids": ["REF-002"]},
    {"cause": "FIELD_SCOPE_TOO_NARROW", "count": 1, "ref_ids": ["REF-003"]},
    {"cause": "DATE_FILTER_CUTOFF", "count": 1, "ref_ids": ["REF-004"]},
    {"cause": "NOT_EXCLUSION_COLLATERAL", "count": 1, "ref_ids": ["REF-005"]}
  ],
  "stopping_decision": "STOP_SATURATED_LOCAL"
}
```

### Before-vs-After Coverage Delta Table (Illustrative `[LOCAL_CORPUS_SIMULATION]`)

| Stage / Iteration | Cumulative Ref Hits | New Ref Hits Added | Recall Before (%) | Recall After (%) | Recall Gain (pp) | Empty-Spin Flag |
|---|---:|---:|---:|---:|---:|---|
| Baseline (`Q1`) | 1/5 | 0 | 20.0% | 20.0% | 0.0 | NO |
| Revised (`S_ARG_1`) | 5/5 | +4 | 20.0% | 100.0% | +80.0 | NO |

### Script 3 Strict Verification Verdict (Illustrative)
```json
{
  "verdict": "PASS",
  "strict_mode": true,
  "error_count": 0,
  "warning_count": 0,
  "gates": {
    "gate_1_contract_and_case_id": "PASS",
    "gate_2_reference_completeness": "PASS",
    "gate_3_arithmetic_consistency": "PASS",
    "gate_4_identifier_anti_fabrication": "PASS",
    "gate_5_omission_attribution_grounding": "PASS",
    "gate_6_boolean_query_syntax": "PASS",
    "gate_7_offline_honesty_guard": "PASS",
    "gate_8_empty_seed_and_anomaly_honesty": "PASS"
  }
}
```
