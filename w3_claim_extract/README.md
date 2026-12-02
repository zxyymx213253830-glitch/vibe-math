# Scientific Claim & Quantitative Data Extraction Skill (`w3_claim_extract`)

A deterministic, zero-hallucination Agent Skill package for extracting structured **scientific conclusions**, **experimental conditions & comparators**, **quantitative data records**, and **1-to-1 `/input/target-fields.json` readings** from real research papers and supplementary files, with strict field-level provenance and independent automated grounding verification.

## 1. Problem Addressed & Design Principles

General LLM summarization frequently fails on real scientific papers in five reproducible ways:
1. **Orphan numbers detached from conditions**: extracting `94.2%` without the dataset split, temperature, dosage, timepoint, sample size (`n`), or comparison baseline under which it holds.
2. **Author vs. cited-work conflation**: promoting a cited baseline result (`Smith et al., 2022 achieved 88.1%`) as the paper's own finding.
3. **Epistemic inflation**: rewriting hedged or speculative discussion statements (`may suggest`, `preliminary`) as definitive conclusions.
4. **Silent unit conversion, rounding, or zero-imputation**: turning an absent field into `0`, converting units without keeping the verbatim reading, or visually guessing numbers from figure-only plots.
5. **Unverifiable or fabricated locators**: inventing `page: 1` on Markdown/XML/LaTeX inputs, omitting table cell coordinates, or failing to flag Abstract-vs-Table numeric conflicts.

This Skill replaces ad-hoc reading with a **three-script deterministic pipeline** plus a formal extraction rubric (`resources/extraction_schema_rubric.json`) and reusable report template (`resources/extraction_report_template.md`).

## 2. Package Layout

```text
submission/
├── SKILL.md                                 # Harbor agent instructions & 5-stage workflow
├── README.md                                # Installation, methodology, schema, limitations
├── GITHUB_URL.txt                           # Public repository link
├── scripts/
│   ├── claim_data_index.py                  # Script 1: multi-format parser & locator indexer
│   ├── claim_record_builder.py              # Script 2: structuring, cross-checks & export
│   └── extraction_grounding_verify.py       # Script 3: independent strict grounding auditor
├── resources/
│   ├── extraction_schema_rubric.json        # Unified field dictionary, taxonomies & rules
│   └── extraction_report_template.md        # Reusable human-auditable report template
└── examples/
    └── minimal_example.md                   # Clearly labeled illustrative end-to-end walkthrough
```

## 3. Dependency & Optional Accelerator Matrix

All three scripts run on **Python 3.8+ standard library with zero mandatory third-party packages**.

| Capability | Baseline (Stdlib Only) | Optional Accelerators (Auto-Detected) | Behavior When Absent |
|---|---|---|---|
| Markdown, TXT, LaTeX, JATS/XML, HTML, DOCX, CSV, TSV, JSON | Full support (`zipfile`, `xml.etree`, `csv`, `json`, `re`) | None required | Always available |
| PDF text + column-aware blocks + native tables | Graceful error reporting (`extraction_failed`) | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf`/`PyPDF2` -> `pdftotext` CLI | Cascades automatically; never crashes |
| Cross-page PDF table stitching | Full support on any parsed PDF tables | Improved cell geometry with `fitz` / `pdfplumber` | Heuristic booktabs fallback active |
| Scanned / image-only PDF fallback | Detects near-zero text pages (`unreadable_scan`) | `pdftoppm` + `tesseract` CLI (`--ocr-pages N`) | Explicitly tags `[UNREADABLE_SCAN]` / `extraction_failed` |
| Grounding verification & CSV/JSON/MD export | Full support | None required | Always available |

Optional installation (if running outside Harbor):
```bash
pip install pymupdf pdfplumber pypdf
```

## 4. Quickstart (Reproducible 4-Command Run)

```bash
# 1. Index all source materials and /input/target-fields.json
python3 scripts/claim_data_index.py \
  --input-dir /input \
  --out-index /app/work/source_index.json \
  --out-brief /app/work/case_brief.json

# 2. Write early Harbor checkpoint + zero-hallucination draft skeleton
python3 scripts/claim_record_builder.py \
  --source-index /app/work/source_index.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json \
  --auto-seed /app/work/extraction_draft.json

# 3. After semantic review & completion of /app/work/extraction_draft.json, build outputs
python3 scripts/claim_record_builder.py \
  --source-index /app/work/source_index.json \
  --case-brief /app/work/case_brief.json \
  --draft /app/work/extraction_draft.json \
  --out-json /app/output/claims_and_data.json \
  --out-csv /app/output/extracted_data.csv \
  --out-md /app/output/extraction_report.md \
  --out-result /app/output/result.json

# 4. Run independent strict grounding & Harbor contract verification
python3 scripts/extraction_grounding_verify.py \
  --source-index /app/work/source_index.json \
  --case-json /input/case.json \
  --claims-json /app/output/claims_and_data.json \
  --csv /app/output/extracted_data.csv \
  --result-json /app/output/result.json \
  --out-audit /app/work/verification_audit.json
```

## 5. Unified Extraction Schema Summary

Full formal definitions reside in [resources/extraction_schema_rubric.json](resources/extraction_schema_rubric.json).

- **`field_results` (1-to-1 with `/input/target-fields.json`)**: `field_id`, `status` (`reported` | `not_reported` | `source_conflict` | `extraction_failed`), `scalar`, `raw_value`, `units`, `error_value`, `error_type`, `statistic`, `sample_size`, `experimental_condition`, `comparator`, `attribution`, `paragraph_id`, `source_locator`, `verbatim_quote`, `conflict_details`, `notes`.
- **`claims`**: `claim_id`, `claim_text`, `claim_stance` (`author_finding` | `cited_prior_work` | `methodological_note` | `limitation` | `speculative_hypothesis`), `epistemic_strength` (`definitive` | `qualified` | `suggestive` | `speculative`), `conditions`, `scope_boundaries`, `linked_data_ids`, `evidence`.
- **`data_records`**: `data_id`, `field_id`, `status`, `attribution`, `subject_or_method`, `metric`, `raw_value`, `numeric_value`, `unit`, `error_value`, `error_type`, `sample_size`, `baseline`, `delta_vs_baseline`, `p_value`, `condition`, `source_locator`, `verbatim_quote`.
- **`conflicts`**: `[CONFLICT_IN_SOURCE]` cross-source numeric discrepancy log (`rounding_difference` vs. `material_conflict`).
- **`unreported_and_figure_only`**: explicit separation of `[NOT_REPORTED]` vs. `[FIGURE_ONLY_UNREADABLE]` / `[UNREADABLE_SCAN]` / `[EXTRACTION_FAILED]`.

## 6. Known Limitations & Scope Boundaries

- **Vector/Raster Plot Digitization**: This Skill deliberately refuses to guess numeric coordinates from unlabeled plot pixels; figure-only numbers without printed text/caption annotations are marked `[FIGURE_ONLY_UNREADABLE]` (`extraction_failed`).
- **Complex Multi-Tier Borderless PDF Tables**: Heuristic booktabs parsing captures standard academic tables, while irregular nested headers without ruling lines should be cross-checked against the raw page text preserved in `source_index.json`.
- **Semantic Equivalence**: Automated grounding guarantees that numbers, units, quotes, locators, attribution clauses, and explicit conditions match the cited source text; the reading agent remains responsible for confirming domain-specific semantic alignment with each target field's definition.

## 7. Reusing & Extending the Skill

- Adapt `resources/extraction_schema_rubric.json` for domain-specific extraction campaigns (biomedical clinical trials, ML benchmarks, materials science, chemistry, physics).
- Supply any custom field list via `/input/target-fields.json` (list of objects, dict with `"fields"`, or `{field_id: spec}` mapping) and rerun the identical 4-command workflow for reproducible, auditable batch extraction.
