# Search Coverage & Omission Analysis Skill (`w2_search_coverage`)

A self-contained, zero-dependency (Python 3.8+ stdlib baseline) Harbor Agent Skill package for **deterministic scientific literature retrieval coverage auditing, Boolean AST omission root-cause diagnosis, targeted supplementary retrieval verification, and strict anti-fabrication grounding**.

## 1. Package Layout

```text
submission/
├── SKILL.md                                # Runtime contract, invariants, 4-stage CLI workflow & boundary matrix
├── README.md                               # Installation, methodology, dependency matrix, limitations & reuse guide
├── GITHUB_URL.txt                          # Public repository pointer
├── scripts/
│   ├── search_corpus_intake.py             # Script 1: Multi-format intake, dedup, conflict check & reference-set freeze
│   ├── coverage_omission_audit.py          # Script 2: Boolean AST engine, recall/overlap, counterfactual root causes & delta
│   └── coverage_grounding_verify.py        # Script 3: 8-gate arithmetic, DOI grounding, syntax, offline & contract verifier
├── resources/
│   ├── omission_taxonomy_rubric.json       # 10-class omission taxonomy, PRESS 2015 checklist, matching & stopping rules
│   └── coverage_report_template.md         # Reusable report blueprint for any scientific search coverage audit
└── examples/
    └── minimal_example.md                  # Clearly labeled illustrative end-to-end input, commands & sample output
```

## 2. Installation & Dependency Matrix

| Component | Requirement | Notes |
|---|---|---|
| Core CLI Pipeline (`scripts/*.py`) | **Python 3.8+ standard library only** | Zero third-party packages required; runs cleanly offline on Linux/macOS/Windows (`python3 -B`). |
| Optional PDF Accelerators | `pymupdf` (`fitz`), `pdfplumber`, `pypdf` / `PyPDF2`, or `pdftotext` | Auto-detected in priority order with graceful fallback to a pure-Python literal extractor and honest `[UNREADABLE_PDF]` tagging if unavailable. |

No build step or installation script is needed. Copy the directory into `/skills/weekly-skill` (Harbor runtime) or invoke the scripts directly from any working directory:

```bash
python3 -B scripts/search_corpus_intake.py --input-dir <INPUT_DIR> --work-dir <WORK_DIR>
python3 -B scripts/coverage_omission_audit.py --index <WORK_DIR>/search_index.json --work-dir <WORK_DIR> --case-json <INPUT_DIR>/case.json --init-checkpoint <OUT_DIR>/result.json
python3 -B scripts/coverage_grounding_verify.py --index <WORK_DIR>/search_index.json --audit <WORK_DIR>/coverage_audit.json --report <OUT_DIR>/coverage_report.md --result-json <OUT_DIR>/result.json --case-json <INPUT_DIR>/case.json --out <WORK_DIR>/verification_report.json --strict
```

## 3. Methodology

### 3.1 Multi-Format Source-Bound Intake (`search_corpus_intake.py`)
- Natively parses **Crossref API JSON** (including `reference` lists and `update-to` retraction notices), **EuropePMC JSON/XML**, **PubMed/JATS XML**, **BibTeX (`.bib`)**, **RIS (`.ris`)**, **CSV/TSV**, **generic JSON/JSONL**, **Markdown tables/query blocks**, **organizer-local incremental import-state logs**, and **actual scientific PDFs**.
- Canonicalizes persistent identifiers (`DOI`, `PMID`, `PMCID`, `arXiv`), normalizes Latin+CJK titles, deduplicates while preserving multi-source provenance, flags identifier conflicts (`CONFLICT_ID`) and malformed DOIs (`MALFORMED_DOI`), and freezes an immutable SHA-256 `reference_set_version`.

### 3.2 Deterministic Boolean AST & Counterfactual Omission Diagnosis (`coverage_omission_audit.py`)
- Implements a full lexer and recursive-descent Boolean query parser supporting `AND`, `OR`, `NOT`, `(...)`, exact phrases `"..."`, proximity `"..."~N`, wildcards `*`/`?`, prefix field qualifiers (`TI:`, `AB:`, `TIAB:`, `KW:`, `MH:`, `AU:`, `JO:`, `PY:`, `LA:`, `PT:`, `DB:`), date ranges (`PY:2018-2023`, `PY>=2020`, `PY:[2018 TO 2023]`), and PubMed suffix tags (`[ti]`, `[tiab]`, `[mh]`, `[dp]`, `[la]`, `[pt]`).
- Evaluates multi-tier matching (Tier 1 Exact Canonical ID -> Tier 2 Normalized Title+Author+Year with configurable `--fuzzy-threshold` -> Tier 3 `NEEDS_ADJUDICATION` borderline band `[0.75, threshold)`).
- Runs **counterfactual AST relaxation** on every missed reference paper (individually lifting date filters, `NOT` clauses, field-scope restrictions, language/document-type filters, and evaluating each top-level `AND` block) alongside source-coverage and incremental import-state checks. This mechanically distinguishes all 10 taxonomy causes (`MISSING_SYNONYM`, `OVER_RESTRICTIVE_AND`, `NOT_EXCLUSION_COLLATERAL`, `FIELD_SCOPE_TOO_NARROW`, `DATE_FILTER_CUTOFF`, `DATABASE_INDEX_GAP`, `IDENTIFIER_OR_METADATA_ANOMALY`, `LANGUAGE_OR_PREPRINT_GAP`, `DOCUMENT_TYPE_OR_ACCESS_FILTER`, `SOURCE_TIMEOUT_OR_IMPORT_STATE`).
- Simulates supplementary Boolean queries and N-hop local retained reference-graph citation snowballing (`--snowball-hops`) against the exact same frozen denominator, measuring strict set-difference gains (`new_ref_hits`), marginal precision, NNR, empty-spin warnings (`EMPTY_SPIN_WARNING`), and quantitative stopping rules.

### 3.3 Eight-Gate Grounding & Anti-Fabrication Verifier (`coverage_grounding_verify.py`)
Audits both `/app/output/result.json` and `/app/output/coverage_report.md` across 8 strict gates:
1. Harbor `output_contract` & verbatim `case_id` integrity
2. Frozen reference-set completeness (zero silent drops)
3. Exact recall/omission/delta arithmetic & anti-empty-spin guard
4. Persistent-identifier whitelist anti-fabrication (`DOI`, `PMID`, `PMCID`, `arXiv`)
5. Per-missed-paper root-cause grounding (catches contradicted causes)
6. Boolean query syntax balance verification
7. Offline honesty guard (catches fabricated live database API claims)
8. Empty-seed-set & anomaly/conflict disclosure guard

## 4. Known Limitations & Honest Boundaries

- **Offline-Only Execution**: Scripts operate strictly on local `/input/` snapshots, retained reference graphs, and local corpora. They do not perform live network calls to PubMed, EuropePMC, Crossref, Web of Science, or Scopus; any suggested external database run is tagged `[NOT_EXECUTED_OFFLINE]`.
- **No Substitution for Full-Text Systematic Screening**: This skill audits retrieval coverage, omission causes, and supplementary search marginal gain; it does not replace PRISMA full-text screening, risk-of-bias appraisal, or meta-analysis.
- **Scanned / Image-Only PDFs**: Without an OCR engine pre-processing scanned PDFs, pure-text extractors cannot recover image text and will honestly flag `[UNREADABLE_PDF]`.
- **Precision Scope Without Full Negative Labels**: When non-seed candidates lack human relevance annotations, precision is explicitly labeled `seed_enrichment_precision_pct` (reference hits / total candidates) rather than claiming true corpus-wide precision.

## 5. Reusing on New Research Topics

1. Place your frozen reference/seed list (`.csv`, `.bib`, `.ris`, `.json`), database export snapshots (Crossref, EuropePMC, PubMed, Scopus, WoS, IEEE, arXiv, CNKI), query definitions, and optional citation graph or import-state files in a fresh directory.
2. Adapt `resources/coverage_report_template.md` and `resources/omission_taxonomy_rubric.json` directly—neither contains topic-specific hardcoding.
3. Run Scripts 1 -> 2 -> 3 to obtain an independently recomputable coverage ledger, mechanical omission attribution, verified supplementary delta, and strict audit verdict.
