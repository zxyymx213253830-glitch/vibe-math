---
name: search-coverage-omission-audit
description: >-
  Deterministic literature-search coverage measurement, per-missed-paper Boolean AST
  root-cause diagnosis, targeted supplementary retrieval & citation-snowball delta
  verification, and strict anti-fabrication grounding audit for scientific retrieval
  tasks. Activate whenever evaluating recall/coverage against a reference/seed set,
  diagnosing missed papers, auditing Crossref/EuropePMC/publisher snapshots or local
  incremental import states, or improving Boolean search strategies with verifiable
  before-vs-after evidence.
---

# Search Coverage & Omission Analysis Skill

## 1. Purpose, Scope & Non-Negotiable Invariants

This skill executes a **reproducible, auditable, closed-loop literature retrieval coverage workflow**:
1. **Reference-Set Freeze**: Ingest and deduplicate known-relevant reference/seed papers from `/input/`, detect retracted/unavailable/conflicting records, and freeze a SHA-256 `reference_set_version`.
2. **Exact Coverage Measurement**: Match retrieved snapshots (or locally executed Boolean queries) against the frozen reference set using deterministic multi-tier rules (Tier 1 Exact Canonical ID, Tier 2 Normalized Title+Author+Year fuzzy match, Tier 3 Manual Adjudication flag).
3. **Mechanical Omission Root-Cause Attribution**: Execute a deterministic Boolean AST + counterfactual relaxation engine (`DATE_FILTER_CUTOFF`, `NOT_EXCLUSION_COLLATERAL`, `FIELD_SCOPE_TOO_NARROW`, `OVER_RESTRICTIVE_AND`, `MISSING_SYNONYM`, `LANGUAGE_OR_PREPRINT_GAP`, `DOCUMENT_TYPE_OR_ACCESS_FILTER`, `DATABASE_INDEX_GAP`, `SOURCE_TIMEOUT_OR_IMPORT_STATE`, `IDENTIFIER_OR_METADATA_ANOMALY`) tying every missed paper to exact `query_id`, field scope, date window, and source.
4. **Targeted Supplementary Retrieval & Citation Snowballing**: Evaluate revised Boolean queries and local retained reference-graph snowballing on the exact same frozen reference set, reporting strict set-difference gains (`new_ref_hits`), marginal precision/NNR, empty-spin flags, and stopping rules.
5. **Closed-Loop Grounding Audit**: Machine-verify every count, percentage, DOI/PMID/arXiv ID, Boolean query syntax tree, root-cause claim, offline boundary tag, and `output_contract` key before delivery.

### Four Anti-Failure Invariants
- **No Circular Denominator**: NEVER define the recall denominator from retrieved results. If `/input/` contains no gold/seed reference set, report `[NOT_REPORTED: no_gold_seed_set]` and run structural PRESS 2015 + overlap auditing instead.
- **No Silent Dropping**: EVERY record in the frozen reference set (including missed, retracted, paywalled, or conflicting entries) MUST appear in the per-item hit/miss ledger.
- **No Generic Hand-Waving**: NEVER attribute misses vaguely to "poor keywords" or "incomplete databases" without citing the exact `query_id`, failing AST clause/field/date filter, or missing local source snapshot.
- **No Empty-Spin Claims**: If a supplementary query yields `0` strictly new reference hits (`new_ref_hits == 0`), flag `EMPTY_SPIN_WARNING` and NEVER claim omission decreased.

---

## 2. Harbor Runtime Contract & Budget Discipline

- **Installed Skill Root**: `/skills/weekly-skill/`
  - Scripts: `/skills/weekly-skill/scripts/search_corpus_intake.py`, `/skills/weekly-skill/scripts/coverage_omission_audit.py`, `/skills/weekly-skill/scripts/coverage_grounding_verify.py`
  - Resources: `/skills/weekly-skill/resources/omission_taxonomy_rubric.json`, `/skills/weekly-skill/resources/coverage_report_template.md`
- **Runtime Inputs**: Read ACTUAL files under `/input/` (`/input/case.json`, `/input/task.md`, Crossref/EuropePMC/publisher JSON/XML, BibTeX, RIS, CSV/TSV, JSONL, Markdown, reference graphs, import-state logs, and real PDFs with no pre-extracted answer layer). Never guess content from filenames or domain labels.
- **Scratch Directory**: `/app/work/` (`case_brief.json`, `search_index.json`, `coverage_audit.json`, `verification_report.json`).
- **Final Deliverables**: `/app/output/result.json` (verbatim `case_id`, EVERY required `output_contract` field from `/input/case.json`, plus honest `status`, `sources`, `uncertainty`, and `change_records`) and `/app/output/coverage_report.md`.
- **Execution Budget**: `<= 64` model requests, `<= 900s` wall time, `<= 16384` tokens per response. Always emit an honest Stage-2 checkpoint via `--init-checkpoint /app/output/result.json` early (typically by request 3-4) before drafting narrative prose.
- **Strict Offline Anti-Fabrication**: Never execute or fabricate live remote database hit counts, global novelty/latest-publication claims, ungrounded DOIs/PMIDs/arXiv IDs, or unobserved full-text statuses. Tag unexecuted remote recommendations `[NOT_EXECUTED_OFFLINE]`.

---

## 3. Four-Stage Deterministic Workflow

### Stage 1 — Multi-Format Intake, Deduplication & Reference-Set Freeze

Inspect `/input/case.json` and `/input/task.md`, then run Script 1 to parse all local materials, normalize persistent identifiers, detect anomalies/conflicts, extract retained reference-graph edges and local incremental import states, and freeze `reference_set_version`:

```bash
python3 -B /skills/weekly-skill/scripts/search_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work
```

If automatic role detection needs explicit file disambiguation after reading `/app/work/case_brief.json`, re-run with explicit role flags:

```bash
python3 -B /skills/weekly-skill/scripts/search_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --seed-files /input/seeds.csv \
  --hit-files /input/europepmc_hits.json /input/crossref_hits.json \
  --query-files /input/queries.json \
  --graph-files /input/reference_graph.json \
  --import-state-files /input/import_states.json
```

Inspect `/app/work/case_brief.json` to confirm:
- Exact `case_id` and `output_contract` fields required in `/app/output/result.json`.
- `counts`, `discovered_files`, `import_states`, `anomalies_summary`, and `warnings`.

### Stage 2 — Deterministic Coverage Audit, Boolean AST Diagnosis & Early Checkpoint

Run Script 2 to compute exact baseline recall/omission, per-database overlap, PRESS 2015 structural diagnostics, counterfactual per-missed-paper root-cause proof, local reference-graph snowballing, and an immediate Stage-2 checkpoint at `/app/output/result.json`:

```bash
python3 -B /skills/weekly-skill/scripts/coverage_omission_audit.py \
  --index /app/work/search_index.json \
  --work-dir /app/work \
  --case-json /input/case.json \
  --fuzzy-threshold 0.88 \
  --snowball-hops 1 \
  --init-checkpoint /app/output/result.json
```

Review `/app/work/coverage_audit.json` (`omission_diagnoses`, `press_2015_audit`, `supplementary_delta`, `residual_omissions`, `stopping_decision`).
If you design a targeted revised Boolean query (or load a revised query JSON) addressing the diagnosed local omission causes, re-run Script 2 to **mechanically verify** the exact before-vs-after recall gain and candidate expansion:

```bash
python3 -B /skills/weekly-skill/scripts/coverage_omission_audit.py \
  --index /app/work/search_index.json \
  --work-dir /app/work \
  --case-json /input/case.json \
  --revised-query '("graph neural network*" OR GNN OR "message passing") AND ("drug discovery" OR "molecular property")' \
  --snowball-hops 1 \
  --init-checkpoint /app/output/result.json
```

Or for multiple structured supplementary queries (with explicit `databases`, `field_scope`, `date_from`, `date_to`, `filters`, `target_causes`):

```bash
python3 -B /skills/weekly-skill/scripts/coverage_omission_audit.py \
  --index /app/work/search_index.json \
  --work-dir /app/work \
  --case-json /input/case.json \
  --revised-queries-json /app/work/revised_queries.json \
  --snowball-hops 1 \
  --init-checkpoint /app/output/result.json
```

### Stage 3 — Grounded Report & Final `result.json` Authoring

1. Load `/skills/weekly-skill/resources/coverage_report_template.md` and `/skills/weekly-skill/resources/omission_taxonomy_rubric.json`.
2. Author `/app/output/coverage_report.md` strictly from `/app/work/search_index.json` and `/app/work/coverage_audit.json`:
   - Quote exact `case_id`, `reference_set_version`, and `execution_mode`.
   - Include EVERY frozen reference paper in the per-item hit/miss ledger with its exact match tier/status and mechanical proof for every miss.
   - Include the database/source overlap table, PRESS 2015 audit, before-vs-after delta table, stopping decision, closed-loop audit sample, residual omissions ledger, and explicit `[NOT_EXECUTED_OFFLINE]` disclosures.
3. Finalize `/app/output/result.json`:
   - Update `"status"` from `"partial_checkpoint"` to `"completed"` (or `"partial"` if material/source limits block completion, explaining exact limits in `"uncertainty"`).
   - Ensure EVERY required key in `/input/case.json`'s `output_contract` is populated with grounded data (zero `PENDING_FINAL_SYNTHESIS` / `TODO` placeholders).
   - Append a `stage_3_finalization` entry to `"change_records"`.

### Stage 4 — Strict Grounding, Arithmetic, Syntax & Contract Verification

Run Script 3 in `--strict` mode against both `/app/output/result.json` and `/app/output/coverage_report.md`:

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

If `verdict != "PASS"` (exit code 1):
- Inspect `/app/work/verification_report.json` (`errors` and `warnings` grouped by gate).
- Fix every discrepancy directly from `/app/work/coverage_audit.json` (never guess or silence an error).
- Re-run Script 3 until `verdict == "PASS"` with `error_count == 0` and `warning_count == 0`.

---

## 4. Exception & Boundary Handling Matrix

| Condition / Anomaly | Detection Mechanism | Mandatory Action & Tag |
|---|---|---|
| No gold/seed reference set in `/input/` | `counts.reference_set_total == 0` | Set recall/omission to `[NOT_REPORTED: no_gold_seed_set]`; deliver PRESS 2015 audit + source overlap + distribution gaps. NEVER compute circular recall from hits. |
| Retracted / withdrawn reference paper | Crossref `update-to`, EuropePMC `pubType`, status field, or PDF banner | Keep in frozen ledger with `FLAGGED_RETRACTED`; report both `eligible` and `all` denominators transparently. |
| Full-text unavailable / paywalled paper | `fulltext_available=false`, `is_open_access=false`, or status note | Retain as eligible for retrieval coverage; tag `[FULLTEXT_UNAVAILABLE]` in ledger and uncertainty; do not fabricate full-text claims. |
| Identifier conflict or malformed DOI | Same DOI on dissimilar titles (`sim < 0.65`) or same title+year with different DOIs | Flag `CONFLICT_ID` / `MALFORMED_DOI`, route to mandatory closed-loop audit sample (`NEEDS_ADJUDICATION`), preserve both raw locators. |
| Unreadable / image-only PDF | All PDF extractors (`pymupdf` -> `pdfplumber` -> `pypdf` -> `pdftotext` -> stdlib) fail | Tag `[UNREADABLE_PDF]`, log in `uncertainty`, never invent title/abstract/references from filename. |
| Unbalanced Boolean query in input | Recursive-descent AST syntax checker | Report exact error code (`UNBALANCED_PARENTHESES_*`, `UNCLOSED_QUOTE`, `DANGLING_*`) under `PRESS-5` and fix syntax in revised query. |
| Source timeout / incomplete incremental import | `import_states` entries with `timeout`/`partial`/`pending`/`truncated`/`failed` | Attribute affected misses to `SOURCE_TIMEOUT_OR_IMPORT_STATE`, tag `[SOURCE_IMPORT_INCOMPLETE]` + `[NOT_EXECUTED_OFFLINE]`. |
| Supplementary search yields 0 new hits | `len(iter_hits - cumulative_hits) == 0` | Emit `EMPTY_SPIN_WARNING`; do NOT claim omission dropped; evaluate stopping criterion (`STOP_DIMINISHING_RETURNS`). |
| Live remote database coverage requested | Offline Harbor sandbox | Mark recommended external queries `[NOT_EXECUTED_OFFLINE]`; never invent live API counts or global novelty claims. |

---

## 5. Honesty & Provenance Tag Reference

Use the standardized tags defined in `/skills/weekly-skill/resources/omission_taxonomy_rubric.json`:
- `[LOCAL_SNAPSHOT_VERIFIED]` — counts proven from local `/input/` retrieval exports.
- `[LOCAL_CORPUS_SIMULATION]` — counts proven by deterministic Boolean AST execution on local indexed documents.
- `[LOCAL_REFERENCE_GRAPH_SNOWBALL]` — misses recovered via backward/forward citation hops over local retained reference graphs.
- `[NOT_EXECUTED_OFFLINE]` — external database search, live API re-fetch, or global novelty verification not executed offline.
- `[NOT_REPORTED: no_gold_seed_set]` — recall/omission intentionally withheld due to absent external reference set.
- `[UNVERIFIED_EXTERNAL]` — external identifier or citation mentioned strictly as an unverified suggestion (never mixed into grounded counts).
- `[FLAGGED_RETRACTED]`, `[FULLTEXT_UNAVAILABLE]`, `[NEEDS_ADJUDICATION]`, `[SOURCE_IMPORT_INCOMPLETE]`, `[UNREADABLE_PDF]`.
