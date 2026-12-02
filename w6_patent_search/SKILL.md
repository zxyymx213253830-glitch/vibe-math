---
name: patent-tech-lit-search-auditor
description: >-
  Deterministic patent and technical-literature retrieval, IPC/CPC query auditing,
  patent-number/kind-code normalization, observed patent-family deduplication,
  prior-art cutoff enforcement, source-located claim-version mapping (X/Y/E/A),
  PDF facsimile/WO-OCR boundary preservation, Green/Yellow/Red authorization gating,
  and strict anti-hallucination verification for R&D search tasks.
---

# Patent & Technical Literature Search Auditor (`w6_patent_search`)

## 1. Mission, Scope & Hard Legal/Integrity Boundaries

Execute reproducible, source-grounded **patent and non-patent scientific literature (NPL)** retrieval and claim-feature auditing across `/input` materials (USPTO/WO/EP/CN PDF facsimiles, structured metadata exports, and scientific comparison papers).

**What this Skill DOES:**
1. **Normalize & disambiguate patent identifiers**: strictly separates application numbers (`Appl. No.`), publication numbers (`A`/`A1`/`A2`), PCT publications (`WO...A1/A2`), and granted patents (`B`/`B1`/`B2`/`U`), tagging exact `claim_version_tag` and page/line `source_locator`.
2. **Parse actual source files without guessing**: reads original PDFs (multi-backend `pymupdf -> pdfplumber -> pypdf -> pdftotext -> pdftoppm+tesseract` OCR fallback) and `.csv/.tsv/.json/.jsonl/.xml/.bib/.ris/.md/.txt` exports; merges metadata + original PDF facsimiles on canonical patent ID and surfaces any `SOURCE_FIELD_CONFLICT`.
3. **Preserve PDF facsimile & WO merged-OCR boundaries**: detects image-only facsimiles, merged-token/column-merge artifacts (`WO_MERGED_OCR_BOUNDARY`), and CID/garbled glyphs, retaining `[OCR_BOUNDARY_UNCERTAIN]` with exact `file#page` locators instead of fabricating clean text.
4. **Deduplicate observed patent families honestly**: groups local patent members via auditable priority/PCT/stage-pair links (`OFAM-001`, ...), computes deduplicated landscape counts, and explicitly records `[FAMILY_COVERAGE_OBSERVED_ONLY]` and `[CLAIM_SCOPE_NOT_EQUIVALENT_ACROSS_FAMILY]` (never treating observed links as exhaustive INPADOC families or equal claim scope across jurisdictions/stages).
5. **Separate number-lookup vs. topic/NPL queries & enforce prior-art date cutoffs**: runs deterministic Boolean/IPC-CPC/date queries (`IPC:`, `CPC:`, `TI:`, `AB:`, `CLM:`, `PA:`, `PD<=YYYY-MM-DD`, `TYPE:patent/npl`), excludes post-dated documents (`POST_DATED_NOT_PRIOR_ART`), flags earlier-filed/later-published conflicting-application candidates (`E`-category), and constructs an element-by-element `X / Y / E / A` claim-feature matrix with minimal cross-family `Y + Y` pairs.
6. **Enforce authorization & legal-status boundaries**: tracks Green/Yellow/Red source tiers, separates historical snapshot status from unknown current official legal status (`[LEGAL_STATUS_UNVERIFIED]`), tags unexecuted live patent-DB queries (`[NOT_EXECUTED_OFFLINE]`), and appends `[NOT_LEGAL_ADVICE]`.

**What this Skill NEVER does:**
- NEVER draft patents, issue legal Freedom-to-Operate (FTO) clearance, determine legal infringement, or value patents (`[NOT_LEGAL_ADVICE]`).
- NEVER infer "currently active / in force" legal status from an older grant facsimile or secondary aggregator (`[LEGAL_STATUS_UNVERIFIED]`).
- NEVER claim live online USPTO/Espacenet/CNIPA/WIPO/Google Patents query execution or hit counts when operating offline (`[NOT_EXECUTED_OFFLINE]`).
- NEVER bypass paywalls, upload restricted data externally, or expose RED-tier confidential full text.
- NEVER invent patent numbers, kind codes, IPC/CPC codes, dates, claim passages, or benchmark scores.

---

## 2. Harbor Runtime Contract & Budget Discipline

- **Installed Skill path**: `/skills/weekly-skill` (scripts under `/skills/weekly-skill/scripts/`, reusable templates under `/skills/weekly-skill/resources/`).
- **Inputs (read actual files first)**: `/input/case.json`, `/input/task.md`, and all patent/NPL files under `/input/` (PDF facsimiles have no pre-extracted answer layer; inspect actual extracted text and never assume content from labels).
- **Scratch workspace**: `/app/work` (`case_brief.json`, `patent_index.json`, `patent_audit.json`, `verify_report.json`, optional `features.json` / `queries.json`).
- **Final deliverables**: `/app/output/result.json` (verbatim `case_id`, ALL original `output_contract` fields, plus honest `status`, `sources`, `uncertainty`, `change_records`) and editable report `/app/output/patent_search_report.md` (plus rendered PDF/PNG previews if any Office/diagram/slide artifact is produced).
- **Execution budget**: `64` model requests, `900s` wall time, `16,384` tokens/response.
  - **Mandatory early checkpointing**: Run Stage 1 + Stage 2 immediately (first 2-4 tool calls) with `--init-checkpoint /app/output/result.json` so a valid, schema-compliant, honest partial `result.json` is safely persisted early, then enrich in Stage 3 and strictly verify in Stage 4.

---

## 3. Four-Stage Operational Workflow

### Stage 1 — Deterministic Corpus Intake, Facsimile/OCR Audit & Observed Family Grouping
Run Script 1 immediately on `/input` to read `case.json`, `task.md`, and all patent/NPL source files:

```bash
python3 /skills/weekly-skill/scripts/patent_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --max-ocr-pages 12
```

**Inspect outputs immediately**:
- `/app/work/case_brief.json`: check verbatim `case_id`, exact `output_contract_keys`, `search_type`, `priority_cutoff_date`, `mentioned_patent_numbers`, `available_tools`, and `source_inventory` (Green/Yellow/Red tiers).
- `/app/work/patent_index.json`: check `stats`, `observed_families`, `source_field_conflicts`, `ocr_boundary_flags` (especially `WO_MERGED_OCR_BOUNDARY` / `FACSIMILE_IMAGE_PDF`), and extracted `claims` per document (`claim_version_tag`, independent vs. dependent).
- Also read `/input/task.md` and `/input/case.json` directly to verify every case-specific question, number lookup, topic query, comparison paper, and claim-version requirement.

### Stage 2 — Reproducible Queries, Cutoff Enforcement, Claim-Feature Matrix & Early Checkpoint
If `/input/case.json` or `/input/task.md` specifies technical features (or you decompose the target invention into elements `F1..Fk`), write `/app/work/features.json` (list of `{"id", "name", "description", "keywords", "required_terms", "ipc_hints"}`). Write `/app/work/queries.json` if running multiple structured queries.

Run Script 2 with `--init-checkpoint /app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/patent_search_claim_audit.py \
  --index /app/work/patent_index.json \
  --case-brief /app/work/case_brief.json \
  --out /app/work/patent_audit.json \
  --query "IPC:H01M 10/0525 AND (TI:sulfide OR AB:sulfide OR CLM:sulfide) AND PD<=2023-06-01" \
  --target-numbers "US10123456B2,WO2021123456A1" \
  --cutoff-date 2023-06-01 \
  --features-json /app/work/features.json \
  --init-checkpoint /app/output/result.json
```

**Query Grammar Reference**:
- Field prefixes: `PN:`/`DOC:`, `IPC:`, `CPC:`, `CLS:`, `TI:`, `AB:`, `CLM:`, `DESC:`, `PA:`/`AS:`, `IN:`/`AU:`, `PR:`, `FAM:`, `TYPE:patent`, `TYPE:npl`, `KIND:`, `CC:`.
- Date operators: `PD<=YYYY-MM-DD`, `PD<...`, `FD<=...`, `PRD<=...`, `GD<=...`, `PY<=YYYY`.
- Boolean & matching: `AND`, `OR`, `NOT`, `(...)`, exact phrases `"..."`, trailing wildcards `electrolyt*`.
- Note: Omit `--cutoff-date`, `--target-numbers`, or `--features-json` if not applicable to the case (Script 2 auto-loads `priority_cutoff_date`, `mentioned_patent_numbers`, `explicit_queries`, and `target_features` from `case_brief.json`).

**Audit Script 2 output (`/app/work/patent_audit.json`)**:
- Confirm number-lookup hits vs. stage-only pairs vs. `NOT_FOUND_IN_LOCAL_CORPUS`.
- Confirm `prior_art_cutoff_audit.post_dated_excluded_ids` and `conflicting_e_category_ids`.
- Confirm `deduplicated_landscape.family_deduplicated_counts` (`unique_observed_patent_families` vs. raw `patent_documents`).
- Confirm `claim_feature_matrix` (`X`, `Y`, `E`, `A`, `POST_DATED_EXCLUDED`, cross-family `suggested_y_combinations`).

### Stage 3 — Synthesize Traceable Deliverables (`/app/output/patent_search_report.md` & `/app/output/result.json`)
Using `/skills/weekly-skill/resources/patent_report_template.md` and `/skills/weekly-skill/resources/patent_search_rubric.json` as structural guides:
1. Write `/app/output/patent_search_report.md`:
   - Ground EVERY patent number, kind code, application number, IPC/CPC code, assignee, date, claim number, and verbatim quotation in `/app/work/patent_index.json` and `/app/work/patent_audit.json`.
   - Keep **number-lookup queries** distinct from **topic queries** and **patent records** distinct from **scientific comparison papers (NPL)**.
   - Separate **qualifying prior art** (`X`/`Y`/`A`) from **conflicting applications (`E`)**, **unverified-date items**, and **excluded post-dated documents** (`POST_DATED_NOT_PRIOR_ART`).
   - Report BOTH raw document counts AND deduplicated observed-family counts; explicitly list collapsed family members and link evidence.
   - Cite exact `claim_version_tag` (`<doc_id>:<stage>_CLAIMS`) and `file#page` / `claim_N` locators; never assert equal claim scope across family members.
   - Surface all OCR/facsimile boundary flags (`[OCR_BOUNDARY_UNCERTAIN]`), `SOURCE_FIELD_CONFLICT` items, Green/Yellow/Red authorization boundaries, `[LEGAL_STATUS_UNVERIFIED]`, `[NOT_EXECUTED_OFFLINE]`, and `[NOT_LEGAL_ADVICE]`.
2. Upgrade `/app/output/result.json` from `"status": "partial_checkpoint"` to `"status": "completed"` (or `"partial"` honestly if any source failed extraction or remained inaccessible):
   - Preserve exact verbatim `case_id` and EVERY required `output_contract` key from `/input/case.json`.
   - Include complete `sources` (with exact locators & Green/Yellow/Red tier), `uncertainty` (with all applicable mandatory tags), and `change_records`.

### Stage 4 — Independent Strict Grounding Verification (Mandatory Before Finishing!)
Run Script 3 in `--strict` mode against BOTH the Markdown report and `result.json`:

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

- If exit code is non-zero (`FAIL`), read `/app/work/verify_report.json`, fix EVERY reported error (`FABRICATED_PATENT_NUMBER`, `KIND_CODE_MISMATCH`, `DATE_MISMATCH`, `FABRICATED_CLASSIFICATION_CODE`, `POST_DATED_PRIOR_ART_ERROR`, `FAMILY_DOUBLE_COUNTING_ERROR`, `OVERCLAIMED_FAMILY_OR_CLAIM_SCOPE`, `FABRICATED_QUOTE`, `UNEXECUTED_ONLINE_CLAIM`, `UNVERIFIED_LEGAL_STATUS_CLAIM`, `UNSUPPORTED_FTO_LEGAL_OPINION`, `MISSING_MANDATORY_TAG`, `CASE_ID_MISMATCH`, `CONTRACT_SCHEMA_ERROR`), append a fix entry to `change_records`, and re-run until `verdict == "PASS"` with `error_count == 0`!

---

## 4. Exception, Conflict & Graceful Degradation Table

| Condition / Failure Mode | Detection Signal | Required Action & Honesty Tag |
|---|---|---|
| Requested patent number absent in `/input` | `NOT_FOUND_IN_LOCAL_CORPUS` in Script 2 | Report zero-hit lookup honestly; never invent metadata; tag `[NOT_EXECUTED_OFFLINE]`. |
| Only different kind code exists (e.g., `A1` vs `B2`) | `STAGE_OR_APP_MATCH_ONLY_EXACT_KIND_ABSENT` | Report the exact present kind code and stage; never substitute `B2` for `A1` or assume identical claims. |
| Post-dated document (`pub_date > cutoff`) | `POST_DATED_NOT_PRIOR_ART` | Place ONLY in Excluded section; never assign `X`/`Y`/`A` prior-art status. |
| Earlier-filed, later-published patent | `POTENTIAL_CONFLICTING_APP_E_CATEGORY` | Separate as `E`-category conflicting-application candidate for counsel review; do not mix with standard published prior art. |
| Missing or year-only publication date | `DATE_MISSING_UNVERIFIED` / `DATE_YEAR_ONLY_BOUNDARY` | Tag `[DATE_MISSING_UNVERIFIED]` or `[DATE_PRECISION_YEAR_ONLY]`; never invent month/day. |
| Scanned USPTO facsimile / WO merged OCR | `FACSIMILE_IMAGE_PDF` / `WO_MERGED_OCR_BOUNDARY` / `OCR_MERGED_TOKENS_DETECTED` | Use OCR fallback if available; ALWAYS retain `[OCR_BOUNDARY_UNCERTAIN]` + exact `file#page` locator; verify numbers/claims conservatively. |
| Metadata CSV/JSON contradicts PDF facsimile | `SOURCE_FIELD_CONFLICT` in Script 1 | Report both values with exact file locators; prefer original official facsimile for bibliographic dates/claims while logging the discrepancy. |
| Multiple family members match query | `dedup_collapse_log` in Script 2 | Deduplicate at `observed_family_id` level in landscape counts and `Y+Y` pairs; tag `[FAMILY_COVERAGE_OBSERVED_ONLY]` and `[CLAIM_SCOPE_NOT_EQUIVALENT_ACROSS_FAMILY]`. |
| Current legal status requested offline | `UNKNOWN_UNVERIFIED_OFFLINE` | Report historical snapshot status with source & date ONLY; explicitly state current official status is unknown `[LEGAL_STATUS_UNVERIFIED]`. |
| Restricted / paywalled / confidential source | `authorization.tier == "RED"` | Never bypass paywalls or leak full text; degrade to redacted metadata counts and manual-retrieval action item. |
| Zero topic-query hits in local corpus | `ZERO_HITS_IN_LOCAL_CORPUS` | Log the zero-hit query transparently, relax synonyms/IPC subclass in a second logged query (`Q2`), and never fabricate hits. |
