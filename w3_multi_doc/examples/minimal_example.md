# Illustrative Minimal End-to-End Example (Synthetic Corpus)

> **IMPORTANT DISCLAIMER**: All papers, metrics, IDs, and outputs below are **100% synthetic and illustrative**, constructed solely to demonstrate the Skill's CLI interfaces, deduplication, comparability gating, conflict attribution, and grounding verification. They are **not** formal benchmark cases or pre-baked answers.

## 1. Synthetic Input Layout (`/input/`)

Suppose `/input/` contains:
- `case.json`: `case_id = "SYNTH_EXAMPLE_001"`, `output_contract` requiring `comparison_matrix`, `comparability_audit`, `synthesis_findings`, `summary`, `sources`, `status`, `uncertainty`, `change_records`.
- `comparison-workorder.json`: requests common-field comparison and comparability gating over `task`, `metric`, `units`, `material`, `pollutant`, and `budget`.
- 4 corpus files representing **3 distinct canonical papers** (Paper 1 is supplied in BOTH `.json` and `.md` formats to test same-paper deduplication):
  1. `doc_alpha.json` (`source_document_id: "DOC_ALPHA"`, `locator_scheme: "json_para"`): Evaluates `g-C3N4` photocatalyst on **methylene blue** (`10 mg/L`, `pH 7.0`, `catalyst dosage 0.5 g/L`, `300 W Xe lamp`, `60 min`), reporting **removal efficiency 94.2%** (`P2`) and explicit limitation: tested in deionized water only (`P4`).
  2. `doc_alpha_copy.md` (`source_document_id: "doc_alpha_copy"`, `locator_scheme: "markdown_section_para"`): Markdown export of the **exact same paper** (`DOI: 10.9999/synth.alpha.2025`).
  3. `doc_beta.xml` (`source_document_id: "doc_beta"`, `locator_scheme: "jats_xml_para"`): Evaluates `g-C3N4` photocatalyst on **rhodamine B** (`20 mg/L`, `pH 3.0`, `catalyst dosage 0.2 g/L`, `120 min`), reporting **no significant improvement** and **removal efficiency 41.5%** (`jats_p002`); `limitations` is **not reported** in the paper.
  4. `doc_gamma.md` (`source_document_id: "doc_gamma"`, `locator_scheme: "markdown_section_para"`): Evaluates `biochar` adsorbent on **methylene blue** (`pH 7.0`, `60 min`), reporting **adsorption capacity 185.0 mg/g** (`P2`) — same pollutant as `DOC_ALPHA`, but different metric and incommensurable unit (`mg/g` vs `%`).

## 2. Exact CLI Invocations

```bash
# Stage 1: Intake, deduplication & signal extraction
python3 /skills/weekly-skill/scripts/multi_doc_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --verbose

# Stage 2: Common-field matrix, comparability gate & early checkpoint
python3 /skills/weekly-skill/scripts/cross_doc_matrix_engine.py \
  --corpus-index /app/work/corpus_index.json \
  --case-brief /app/work/case_brief.json \
  --dimensions-file /skills/weekly-skill/resources/comparison_rubric.json \
  --out-json /app/work/comparison_matrix.json \
  --out-md /app/work/comparison_matrix.md \
  --init-checkpoint /app/output/result.json

# Stage 4: Strict verification of refined deliverables
python3 /skills/weekly-skill/scripts/synthesis_grounding_verify.py \
  --corpus-index /app/work/corpus_index.json \
  --matrix-json /app/work/comparison_matrix.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --workorder /input/comparison-workorder.json \
  --synthesis-md /app/output/synthesis_report.md \
  --out-report /app/work/verification_report.json \
  --strict
```

## 3. Illustrative Expected Outputs (Synthetic)

### Stage 1 Deduplication Audit (`corpus_index.json` excerpt)

```json
{
  "corpus_stats": {
    "total_ingested_documents": 4,
    "distinct_canonical_papers": 3,
    "duplicate_groups_count": 1
  },
  "duplicate_groups": [
    {
      "canonical_paper_id": "PAPER_01",
      "primary_document_id": "DOC_ALPHA",
      "member_document_ids": ["DOC_ALPHA", "doc_alpha_copy"],
      "dedup_reasons": ["matching_doi"],
      "flag": "SAME_PAPER_MULTI_FORMAT_NOT_CORROBORATION"
    }
  ]
}
```

### Stage 2 Comparison Matrix & Comparability Gate (`comparison_matrix.md` excerpt)

| Paper (`source_document_id`) | Material & Pollutant/Dye | Evaluation Protocol & Budget | Metric & Unit | Main Findings | Limitations |
|---|---|---|---|---|---|
| `DOC_ALPHA` (`json_para`) | Material: `g-C3N4` \| Pollutant/Dye: `methylene blue` `[DOC_ALPHA \| P1]` | `pH=7.0; initial_concentration=10 mg/L; catalyst_dosage=0.5 g/L; reaction_time=60 min` `[DOC_ALPHA \| P2]` | `removal_efficiency=94.2 %` `[DOC_ALPHA \| P2]` | Positive improvement on methylene blue degradation `[DOC_ALPHA \| P2]` | Tested in deionized water only `[DOC_ALPHA \| P4]` |
| `doc_beta` (`jats_xml_para`) | Material: `g-C3N4` \| Pollutant/Dye: `rhodamine B` `[doc_beta \| jats_p001]` | `pH=3.0; initial_concentration=20 mg/L; catalyst_dosage=0.2 g/L; reaction_time=120 min` `[doc_beta \| jats_p002]` | `removal_efficiency=41.5 %` `[doc_beta \| jats_p002]` | No significant improvement on rhodamine B `[doc_beta \| jats_p002]` | `[NOT_REPORTED]` |
| `doc_gamma` (`markdown_section_para`) | Material: `biochar` \| Pollutant/Dye: `methylene blue` `[doc_gamma \| P1]` | `pH=7.0; reaction_time=60 min` `[doc_gamma \| P2]` | `adsorption_capacity=185.0 mg/g` `[doc_gamma \| P2]` | High equilibrium uptake via adsorption `[doc_gamma \| P2]` | Regeneration stability not tested `[doc_gamma \| P3]` |

### Stage 2 Pairwise Comparability & Conflict Attribution (Illustrative)

- **`DOC_ALPHA` vs `doc_beta`**:
  - Verdict: `non_comparable` (`pooling_allowed: false`)
  - Flags: `INCOMPARABLE_POLLUTANT_OR_DYE`, `PROTOCOL_DIVERGENCE`, `INCOMPARABLE_BUDGET`
  - Relation: `conditional_divergence_different_setting` — opposing outcomes (`94.2%` improvement vs `41.5%` no significant improvement) are **not** a pure same-setting contradiction because the studies test **different dyes** (`methylene blue` vs `rhodamine B`), different `pH` (`7.0` vs `3.0`), different initial concentrations (`10 mg/L` vs `20 mg/L`), and different catalyst dosages (`0.5 g/L` vs `0.2 g/L`). Quantitative pooling is forbidden.
- **`DOC_ALPHA` vs `doc_gamma`**:
  - Verdict: `non_comparable` (`pooling_allowed: false`)
  - Flags: `INCOMPARABLE_MATERIAL`, `INCOMPARABLE_METRIC`, `UNIT_MISMATCH` (`%` vs `mg/g`)
  - Relation: `complementary` — photocatalytic removal percentage (`94.2%`) and adsorption equilibrium capacity (`185.0 mg/g`) have incommensurable units and must not be pooled or ranked directly.

### Stage 4 Verification Result (`verification_report.json` excerpt)

```json
{
  "verdict": "PASS",
  "error_count": 0,
  "warning_count": 0,
  "checks_passed": [
    "case_id_verbatim_match",
    "output_contract_keys_present(8)",
    "multi_doc_coverage(3/3)",
    "matrix_attribution_and_grounding_checked"
  ]
}
```
