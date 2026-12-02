# Minimal End-to-End Walkthrough (Illustrative Example Only)

> **IMPORTANT NOTICE — ILLUSTRATIVE EXAMPLE ONLY**
> Every patent identifier, paper record, date, and output excerpt below is a **synthetic illustrative example** designed solely to demonstrate the interface, query grammar, deduplication logic, prior-art cutoff gating, and strict verification workflow of `w6_patent_search`. It is **NOT** an official competition test case or pre-baked answer.

---

## 1. Illustrative Input Directory (`/input`)

Suppose a solid-state battery R&D team provides a local offline `/input/` bundle for a prior-art check with priority cutoff `2023-06-01`:

- `/input/case.json`:
  ```json
  {
    "case_id": "example-sse-prior-art-001",
    "search_type": "prior_art",
    "priority_cutoff_date": "2023-06-01",
    "invention_summary": "Halide-doped argyrodite sulfide solid electrolyte with LiNbO3 cathode interfacial coating for high-rate all-solid-state lithium batteries.",
    "target_features": [
      {
        "id": "F1",
        "name": "Argyrodite sulfide solid electrolyte",
        "required_terms": ["argyrodite"],
        "keywords": ["Li6PS5Cl", "sulfide", "solid electrolyte"],
        "ipc_hints": ["H01M 10/0562"]
      },
      {
        "id": "F2",
        "name": "LiNbO3 cathode coating layer",
        "required_terms": ["LiNbO3"],
        "keywords": ["coating", "cathode", "interfacial"],
        "ipc_hints": ["H01M 4/62"]
      },
      {
        "id": "F3",
        "name": "High ionic conductivity above 3 mS/cm",
        "keywords": ["conductivity", "mS/cm", "ionic"],
        "ipc_hints": ["H01M 10/0525"]
      }
    ],
    "output_contract": {
      "required_fields": [
        "search_strategy",
        "observed_families",
        "prior_art_candidates",
        "claim_feature_matrix",
        "legal_status_and_boundaries"
      ]
    }
  }
  ```
- `/input/corpus_patents.json`: 4 synthetic patent records:
  1. `US11234567B2` (granted 2022-01-25, priority `CN201910111222`, IPC `H01M 10/0562; H01M 4/62`, discloses `F1 + F2 + F3` in Claim 1).
  2. `CN111222333A` (published 2020-05-29, same priority `CN201910111222`, IPC `H01M 10/0562`, shares observed family `OFAM-001` with `US11234567B2` — must be deduplicated, NOT counted as a second independent invention!).
  3. `WO2022098765A1` (published 2022-05-12, independent family `OFAM-002`, discloses `F1 + F3`, with a synthetic merged-OCR boundary note in its text layer triggering `WO_MERGED_OCR_BOUNDARY` / `[OCR_BOUNDARY_UNCERTAIN]`).
  4. `US20240111222A1` (published 2024-04-11, filed 2023-10-05 — **post-dated** after `2023-06-01` cutoff; must be marked `POST_DATED_NOT_PRIOR_ART` and excluded from prior art!).
- `/input/comparison_papers.bib`: 1 synthetic open-access scientific comparison paper (`NPL:10.1000/sse.2021.042`, published `2021-08-14`, discussing `LiNbO3` cathode coatings `F2` + sulfide electrolytes `F1`).

---

## 2. Exact CLI Execution Sequence

### Step 1: Corpus Intake & Observed Family Grouping
```bash
python3 /skills/weekly-skill/scripts/patent_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --max-ocr-pages 12
```
**Illustrative stdout**:
```text
[OK] Intake complete: case_id=example-sse-prior-art-001 | patents=4 | npl=1 | observed_families=3 | claims=6 | ocr_flags=1 | conflicts=0
[OUT] /app/work/patent_index.json
[OUT] /app/work/case_brief.json
```
- Notice `patents=4` collapsed cleanly into `observed_families=3` (`OFAM-001` groups `US11234567B2` + `CN111222333A` via `shared_priority_or_parent_app_number` = `CN201910111222`, with `exhaustive_family_verified: false` and `claim_scope_equal_across_members: false`).

### Step 2: Boolean/IPC-CPC Query, Cutoff Enforcement, Claim-Feature Matrix & Early Checkpoint
```bash
python3 /skills/weekly-skill/scripts/patent_search_claim_audit.py \
  --index /app/work/patent_index.json \
  --case-brief /app/work/case_brief.json \
  --out /app/work/patent_audit.json \
  --query "IPC:H01M 10/0562 AND (TI:argyrodite OR AB:argyrodite OR CLM:argyrodite) AND PD<=2023-06-01" \
  --query "TYPE:npl AND (LiNbO3 OR sulfide) AND PD<=2023-06-01" \
  --target-numbers "US11234567B2,EP9999999B1" \
  --cutoff-date 2023-06-01 \
  --init-checkpoint /app/output/result.json
```
**Illustrative stdout**:
```text
[CHECKPOINT] Initialized /app/output/result.json
[OK] Audit complete: case_id=example-sse-prior-art-001 | number_lookups=2 | topic_queries=2 | families=3 | post_dated_excluded=1 | matrix_cats={'X': 2, 'Y': 2, 'POST_DATED_EXCLUDED': 1}
[OUT] /app/work/patent_audit.json
```
- `EP9999999B1` is logged honestly as `NOT_FOUND_IN_LOCAL_CORPUS [NOT_EXECUTED_OFFLINE]`.
- `US20240111222A1` is cleanly gated as `POST_DATED_NOT_PRIOR_ART` / `POST_DATED_EXCLUDED` and excluded from `X`/`Y`/`A` prior art.
- `WO2022098765A1` (`OFAM-002`, `F1 + F3`) + `NPL:10.1000/sse.2021.042` (`F1 + F2`) is identified as a cross-family `Y + Y` combination, whereas `US11234567B2` and `CN111222333A` are never paired with each other because they share `OFAM-001`.

### Step 3: Draft Report & Finalize `result.json`
Using `/skills/weekly-skill/resources/patent_report_template.md`, synthesize `/app/output/patent_search_report.md` and upgrade `/app/output/result.json` (`status: "completed"`), preserving:
- Exact verbatim `case_id` (`example-sse-prior-art-001`) and all 5 `output_contract` fields
- Deduplicated counts (`4` raw patent documents -> `3` unique observed patent families + `1` NPL paper)
- Claim-version tags (`US11234567B2:GRANT_CLAIMS` vs `CN111222333A:APPLICATION_PUBLICATION_CLAIMS`)
- Mandatory honesty markers: `[NOT_LEGAL_ADVICE]`, `[LEGAL_STATUS_UNVERIFIED]`, `[NOT_EXECUTED_OFFLINE]`, `[FAMILY_COVERAGE_OBSERVED_ONLY]`, `[CLAIM_SCOPE_NOT_EQUIVALENT_ACROSS_FAMILY]`, and `[OCR_BOUNDARY_UNCERTAIN]`.

### Step 4: Independent Strict Grounding Verification
```bash
python3 /skills/weekly-skill/scripts/patent_grounding_verify.py \
  --index /app/work/patent_index.json \
  --audit /app/work/patent_audit.json \
  --case /input/case.json \
  --report /app/output/patent_search_report.md \
  --result /app/output/result.json \
  --out /app/work/verify_report.json \
  --strict
```
**Illustrative stdout**:
```text
[PASS] Verification complete | errors=0 | warnings=0 | codes=[]
[OUT] /app/work/verify_report.json
```

---

## 3. Illustrative Excerpt of Final `result.json` (Abbreviated)

```json
{
  "case_id": "example-sse-prior-art-001",
  "status": "completed",
  "search_strategy": {
    "number_lookups": [
      { "query_number": "US11234567B2", "lookup_status": "EXACT_MATCH_IN_CORPUS", "observed_family_id": "OFAM-001" },
      { "query_number": "EP9999999B1", "lookup_status": "NOT_FOUND_IN_LOCAL_CORPUS", "note": "[NOT_EXECUTED_OFFLINE]" }
    ],
    "topic_queries": [
      { "query_id": "Q1", "query": "IPC:H01M 10/0562 AND (TI:argyrodite OR AB:argyrodite OR CLM:argyrodite) AND PD<=2023-06-01", "patent_document_hits": 3, "unique_observed_family_hits": 2 }
    ]
  },
  "deduplicated_summary": {
    "raw_patent_documents": 4,
    "unique_observed_patent_families": 3,
    "unique_npl_documents": 1,
    "post_dated_excluded_ids": ["US20240111222A1"]
  },
  "uncertainty": [
    "[NOT_LEGAL_ADVICE] R&D technical retrieval only; not an FTO or patentability legal opinion.",
    "[LEGAL_STATUS_UNVERIFIED] Current official legal status of all patents is unknown offline.",
    "[NOT_EXECUTED_OFFLINE] Only files under /input were searched; external databases were not queried.",
    "[FAMILY_COVERAGE_OBSERVED_ONLY] Observed links are not exhaustive INPADOC families.",
    "[OCR_BOUNDARY_UNCERTAIN] WO2022098765A1 contains a flagged WO merged OCR boundary."
  ],
  "sources": [
    { "doc_id": "US11234567B2", "doc_stage": "GRANT", "source_locators": ["corpus_patents.json#patents[0]"], "authorization_tier": "GREEN" }
  ],
  "change_records": [
    { "stage": "stage_4_strict_verify", "summary": "Verified PASS with 0 errors via patent_grounding_verify.py --strict." }
  ]
}
```
