# `w6_patent_search` — Patent & Technical Literature Search Auditor Skill

A self-contained, deterministic Harbor Agent Skill for reproducible **patent and non-patent scientific literature (NPL)** retrieval, IPC/CPC query execution, patent-number & kind-code normalization, observed patent-family deduplication, prior-art date cutoff gating, element-by-element claim-feature mapping (`X`/`Y`/`E`/`A`), PDF facsimile/OCR boundary preservation, and independent anti-hallucination verification.

---

## 1. Why This Skill Matters (Methodological Gains Over Baseline Agents)

Generic LLM agents frequently treat patent retrieval like keyword web search, creating subtle errors that fail official-register review:
- Conflating application numbers, publication numbers (`A`/`A1`), PCT publications (`WO`), and granted patents (`B`/`B1`/`B2`), or equating claim scope across different family members.
- Confusing priority dates, filing dates, and publication/grant dates — leading to **post-dated patents cited as prior art** or missed `E`-category earlier-filed/later-published conflicting applications.
- **Double-counting patent-family members** (e.g., CN + US + WO members of one invention counted as three independent inventions or paired in `Y+Y` combinations), or conversely overclaiming local priority links as exhaustive global INPADOC families.
- Extrapolating **"currently active / in force"** legal status from an older grant facsimile or secondary aggregator snapshot, or claiming live online USPTO/Espacenet/CNIPA hit counts while running offline.
- Silently glossing over scanned USPTO facsimiles or **WO merged-OCR column boundaries** without preserving uncertainty markers and exact page locators.

This Skill replaces ad-hoc prompting with a **3-script deterministic pipeline + structured audit rubric**:

| Stage | Script / Asset | Deterministic Capability |
|---|---|---|
| 1. Intake | `scripts/patent_corpus_intake.py` | Multi-format ingestion (`.pdf`, `.json`, `.jsonl`, `.csv`, `.tsv`, `.xml`, `.bib`, `.ris`, `.md`, `.txt`), multi-backend PDF/OCR extraction, patent number & kind-code normalization, IPC/CPC normalization, independent/dependent claim-version parsing, metadata-vs-facsimile merge & conflict logging (`SOURCE_FIELD_CONFLICT`), OCR/WO boundary flagging, Green/Yellow/Red authorization classification, and Union-Find observed patent-family grouping. |
| 2. Search & Audit | `scripts/patent_search_claim_audit.py` | Recursive-descent Boolean/IPC-CPC/date query engine (`IPC:`, `CPC:`, `TI:`, `AB:`, `CLM:`, `PA:`, `PD<=`, `TYPE:patent/npl`), separate number-lookup vs. topic-query execution, strict prior-art date cutoff & `E`-category gating, family-deduplicated landscape metrics, element-by-element `X`/`Y`/`E`/`A` claim-feature matrix with cross-family `Y+Y` pair discovery, and early Harbor checkpointing (`--init-checkpoint /app/output/result.json`). |
| 3. Strict Verify | `scripts/patent_grounding_verify.py` | Independent grounding verifier catching fabricated patent numbers, kind-code mismatches, date mismatches, misattributed IPC/CPC codes, post-dated prior-art citations, family double-counting, overclaimed family/claim scope, ungrounded claim/abstract quotes, unexecuted online-DB claims, unverified active legal-status claims, unsupported FTO guarantees, and missing `output_contract` fields. |
| Reuse Assets | `resources/patent_search_rubric.json`<br>`resources/patent_report_template.md` | Machine-readable kind-code reference, IPC/CPC patterns, family/cutoff/X-Y-E-A taxonomy, authorization tiers, honesty tags, and structured Markdown report template. |

---

## 2. Package Layout

```text
submission/
├── SKILL.md                                 # Harbor Agent Skill instructions & runtime contract
├── README.md                                # Installation, methodology, limits & reuse guide
├── GITHUB_URL.txt                           # Public repository link for this Skill
├── scripts/
│   ├── patent_corpus_intake.py              # Script 1: Intake, PDF/OCR, normalization, observed families
│   ├── patent_search_claim_audit.py         # Script 2: Boolean/IPC-CPC search, cutoff, claim chart, checkpoint
│   └── patent_grounding_verify.py           # Script 3: Independent strict grounding & schema verifier
├── resources/
│   ├── patent_search_rubric.json            # Structured patent/NPL audit rubric & honesty tags
│   └── patent_report_template.md            # Reusable traceable search report & claim-chart template
└── examples/
    └── minimal_example.md                   # Illustrative end-to-end walkthrough (not a formal test case)
```

---

## 3. Dependencies & Optional Accelerator Matrix

All three scripts run on **Python 3.8+ standard library with zero mandatory third-party packages**. When PDF facsimiles are present in `/input/`, Script 1 automatically probes optional extractors in priority order and degrades gracefully:

| Capability | Baseline (Zero-Dep) | Optional Accelerators (Auto-Detected in Priority Order) | Graceful Degradation Behavior |
|---|---|---|---|
| Structured exports (`.json`, `.jsonl`, `.csv`, `.tsv`, `.xml`, `.bib`, `.ris`, `.md`, `.txt`) | Python 3.8+ stdlib (`json`, `csv`, `xml.etree.ElementTree`, `re`) | None required | Always works offline |
| Boolean/IPC-CPC query engine, family dedup, cutoff & claim matrix, grounding verification | Python 3.8+ stdlib | None required | Always works offline |
| Text-layer PDF extraction (patents & NPL papers) | N/A | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` / `PyPDF2` -> `pdftotext` CLI | If no PDF extractor is installed, logs `PDF_EXTRACTION_UNAVAILABLE` without crashing |
| Scanned USPTO/WO PDF facsimile OCR fallback | N/A | `pdftoppm` + `tesseract` CLI (auto-triggered when text density `< 40` chars/page, bounded by `--max-ocr-pages`) | If absent, logs `FACSIMILE_IMAGE_PDF` + `OCR_PIPELINE_NOTE` and preserves `[OCR_BOUNDARY_UNCERTAIN]` |

---

## 4. Quickstart (Harbor Container or Local CLI)

```bash
# Stage 1: Parse /input/case.json, task.md, and all patent + NPL corpus files
python3 /skills/weekly-skill/scripts/patent_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --max-ocr-pages 12

# Stage 2: Execute number lookups + Boolean/IPC-CPC topic queries + cutoff + X/Y/A claim matrix + early checkpoint
python3 /skills/weekly-skill/scripts/patent_search_claim_audit.py \
  --index /app/work/patent_index.json \
  --case-brief /app/work/case_brief.json \
  --out /app/work/patent_audit.json \
  --query "IPC:H01M 10/0525 AND (TI:sulfide OR AB:sulfide OR CLM:sulfide) AND PD<=2023-06-01" \
  --cutoff-date 2023-06-01 \
  --features-json /app/work/features.json \
  --init-checkpoint /app/output/result.json

# Stage 3: Draft /app/output/patent_search_report.md (using resources/patent_report_template.md)
#          and finalize /app/output/result.json with all output_contract keys.

# Stage 4: Strict independent grounding & output_contract verification (must return PASS / exit 0)
python3 /skills/weekly-skill/scripts/patent_grounding_verify.py \
  --index /app/work/patent_index.json \
  --audit /app/work/patent_audit.json \
  --case /input/case.json \
  --report /app/output/patent_search_report.md \
  --result /app/output/result.json \
  --out /app/work/verify_report.json \
  --strict
```

---

## 5. Core Methodology & Domain Rules

### 5.1 Patent Number Normalization & Claim-Version Tracking
- Every patent identifier is normalized into `(country, serial, kind_code, base_doc_number, canonical_id, doc_stage)`.
- Application numbers (`Appl. No. 16/123,456`, `PCT/US2021/012345`, `CN202010123456.7`) are stored strictly separately from publication numbers (`A`/`A1`/`A2`) and grant numbers (`B`/`B1`/`B2`/`U`).
- Every extracted claim is classified as `independent` or `dependent` (with `depends_on` references) and tagged with `claim_version_tag` (`<canonical_id>:<doc_stage>_CLAIMS`) and exact `source_locator`.

### 5.2 IPC / CPC Query Construction
- Classification codes are canonicalized (`H01M 10/0525` and compact `H01M10/0525`) so prefix matching (`IPC:H01M`, `IPC:H01M 10/`, `IPC:H01M 10/0525`) works consistently across USPTO, EPO, WIPO, and CNIPA formats.
- Supported Boolean syntax: `AND`, `OR`, `NOT`, parentheses `(...)`, exact phrases `"..."`, wildcards `*`, field prefixes (`PN:`, `IPC:`, `CPC:`, `CLS:`, `TI:`, `AB:`, `CLM:`, `DESC:`, `PA:`, `IN:`, `PR:`, `FAM:`, `TYPE:`, `KIND:`, `CC:`), and ISO date operators (`PD<=`, `PD<`, `FD<=`, `PRD<=`, `GD<=`, `PY<=`).

### 5.3 Observed Patent-Family Deduplication vs. Exhaustive Families
- Script 1 groups patents via deterministic Union-Find using auditable link keys: explicit `source_family_id`, shared normalized `priority_number` / parent application number, shared `PCT/WO` reference, same `base_doc_number` stage pair (`A`/`B`), or exact `(earliest_priority_date, normalized_title, primary_assignee)`.
- Every family explicitly sets `exhaustive_family_verified: false` and `claim_scope_equal_across_members: false` (`[FAMILY_COVERAGE_OBSERVED_ONLY]`, `[CLAIM_SCOPE_NOT_EQUIVALENT_ACROSS_FAMILY]`).
- Landscape counts (assignees, IPC/CPC codes, earliest priority years) and `Y+Y` combinations are deduplicated at the family level to prevent double-counting.

### 5.4 Prior-Art Date Cutoffs & `E`-Category Handling
- `publication_date < cutoff_date` -> `QUALIFIES_PRIOR_ART_PUBLISHED`.
- `publication_date >= cutoff_date` AND (`filing_date < cutoff_date` OR `earliest_priority_date < cutoff_date`) -> `POTENTIAL_CONFLICTING_APP_E_CATEGORY` (`E`-category review; NOT lumped into standard published `X`/`Y` prior art).
- `publication_date > cutoff_date` with no earlier filing/priority -> `POST_DATED_NOT_PRIOR_ART` (strictly excluded from `X`/`Y`/`A`; Script 3 raises `POST_DATED_PRIOR_ART_ERROR` if violated).
- Year-only or missing dates -> flagged `[DATE_PRECISION_YEAR_ONLY]` / `[DATE_MISSING_UNVERIFIED]`; never guessed to month/day.

### 5.5 Authorization Boundaries, Legal Status & Offline Honesty
- **Green / Yellow / Red tiers**: Official facsimiles & open scientific papers (`GREEN`), secondary aggregators or OCR-degraded snapshots (`YELLOW`), and paywalled/confidential/restricted inputs (`RED` — never bypass paywalls or leak full text).
- **Legal status**: Local files record historical snapshot stages only; current official legal status (maintenance, lapse, opposition, invalidation) is always marked `UNKNOWN_UNVERIFIED_OFFLINE` (`[LEGAL_STATUS_UNVERIFIED]`) unless an official register export with query date is provided.
- **Non-legal advice**: All deliverables carry `[NOT_LEGAL_ADVICE]`.

---

## 6. Limitations & Reuse Guide

- **Offline Recall Ceiling**: Without authorized live API access to EPO OPS, USPTO Patent Center, WIPO Patentscope, or CNIPA, recall is strictly bounded by `/input`. Use the generated Boolean/IPC-CPC query strings to re-run live verification on official databases.
- **OCR / Facsimile Fidelity**: Complex multi-column patent PDFs, chemical Markush structures, mathematical formulas, and WO merged-OCR pages may contain boundary errors; always inspect flagged `file#page` locators visually before formal patent decisions.
- **Reusing This Skill Outside Harbor**: Point `--input-dir` to any folder containing patent CSV/JSON/XML/PDF exports and BibTeX/RIS/PDF scientific papers, `--work-dir` to a scratch directory, and run the 3 scripts sequentially. Customize `resources/patent_search_rubric.json` and `resources/patent_report_template.md` for domain-specific R&D search SOPs (e.g., battery materials, pharmaceuticals, semiconductors, AI systems).
