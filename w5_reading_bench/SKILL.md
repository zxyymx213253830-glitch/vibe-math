---
name: reading-bench-eval
description: >-
  Verifiable, leakage-free, reproducible scientific-reading benchmark authoring,
  0/1/2 rubric evaluation, statistical significance testing, failure-library
  attribution, version-diff comparability, and zero-trust grounding verification
  under Harbor runtime contracts.
---

# Scientific Reading Benchmark & Evaluation Skill (`reading-bench-eval`)

Use this Skill whenever constructing, auditing, versioning, or running a scientific-literature reading benchmark and evaluation pipeline over fixed scientific papers, passages, tables, draft workorders, or candidate model/system outputs.

It operationalizes the four core evaluation engineering requirements:
- **Gradable (`判得动`)**: Standardized item cards (`benchmark_items.jsonl`) with grounded verbatim evidence spans, unambiguous `0 / 1 / 2` rubrics, `[UNANSWERABLE_TRAP]` negative items, and inter-annotator Cohen's kappa (`κ`).
- **Reproducible (`跑得一致`)**: Deterministic pure-stdlib scoring with pinned seeds, `run_config` SHA-256 hashing, repetition flip-rate tracking, seeded bootstrap 95% CIs, exact McNemar, and paired sign-flip permutation tests.
- **Traceable (`查得回`)**: Full audit chain linking every aggregate score back to `item_id`, `item_hash`, `raw_output`, `run_config_hash`, `grading_rationale`, and verified source locators.
- **Evolvable (`改得动`)**: Granular 11-bucket error taxonomy exported to `failure_library.jsonl` with next-version regression actions, explicit `version_diff` historical comparability declarations, and incremental re-scoring (`--incremental-from`) of only affected items.

---

## 1. Harbor Runtime Contract & Non-Negotiable Grounding Rules

1. **Paths**:
   - Skill scripts & resources live at `/skills/weekly-skill/scripts/` and `/skills/weekly-skill/resources/`.
   - Read-only case inputs live at `/input/case.json`, `/input/task.md`, and sibling source/draft/prediction files under `/input/`.
   - Write all intermediate indexes and audit logs under `/app/work/`.
   - Write all final deliverables under `/app/output/`, including `/app/output/result.json` with verbatim `case_id`, **every** required key from `/input/case.json -> output_contract`, plus honest `status`, `sources`, `uncertainty`, and `change_records`.
2. **Actual Bytes Are Ground Truth**:
   - Read actual source bytes via `bench_corpus_intake.py`; **never** fabricate scientific facts or backfill missing values from folder names or domain metadata labels.
   - Respect `has_native_pages` in `/app/work/bench_index.json`: when sources are paragraph/table text (`.md`, `.txt`, `.tex`, `.xml`/JATS, `.csv`, `.tsv`, structured JSON), cite exact `paragraph`/`section`/`table`/`row` locators and **NEVER** invent PDF page numbers (`#page:N`, `p. N`).
3. **Strict Anti-Fabrication & Honesty**:
   - **NEVER** invent candidate model predictions, external leaderboard numbers, or fake DSH scores. When `/input/` contains zero prediction files (e.g., a source-conditioned benchmark-drafting or workorder-audit case), run curation & integrity verification cleanly and leave candidate evaluation honestly marked `[NOT_EXECUTED]`.
   - Automated rule-based scores and `bench_integrity_verify.py` logs verify structural grounding, leakage absence, and arithmetic consistency only — **never** represent them as official DSH scores or independent human semantic validation.
4. **Execution Budget & Early Checkpointing**:
   - Budget ceiling: **64 model requests**, **900 seconds**, **16384 tokens per response (including reasoning)**.
   - Persist an honest, schema-valid Stage-2 early checkpoint to `/app/output/result.json` (`--init-checkpoint /app/output/result.json --checkpoint-status partial_checkpoint`) as soon as items are curated/normalized, then refine and finalize to `status="completed"` after strict verification passes.

---

## 2. Deterministic 5-Stage Execution Workflow

### Stage 0 — Corpus, Workorder & Prediction Preflight (Script 1)

Always run Script 1 first to parse all actual `/input/` files, assign stable source locators with SHA-256 digests, detect whether sources have native PDF pages, inventory existing/draft items & predictions, and flag duplicates or leakage:

```bash
python3 /skills/weekly-skill/scripts/bench_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --case-json /input/case.json \
  --task-md /input/task.md
```

Inspect `/app/work/case_brief.json` immediately:
- Check `case_id`, `output_contract_keys`, `detected_mode` (`benchmark_draft_or_audit` vs `full_evaluation`), `any_native_pages`, and `critical_alerts`.
- Read `/skills/weekly-skill/resources/benchmark_design_rubric.json` for canonical item-card fields, `0/1/2` rubric definitions, and error taxonomy.

### Stage 1 — Benchmark Curation / Workorder Grounding & Scaffolding (Script 2 `--scaffold`)

Normalize any existing/draft items from `/input/` (or create a stratified starter scaffold anchored to real locators in `bench_index.json`):

```bash
python3 /skills/weekly-skill/scripts/bench_eval_runner.py \
  --index /app/work/bench_index.json \
  --case-json /input/case.json \
  --out-dir /app/output \
  --items /app/output/benchmark_items.jsonl \
  --dataset-version v1.0 \
  --scaffold \
  --no-auto-predictions
```

Then read the actual indexed passages and tables in `/app/work/bench_index.json` and curate/repair `/app/output/benchmark_items.jsonl` so EVERY item satisfies:
- Stratified coverage across applicable task types: `factoid`, `table_numeric`, `multi_hop`, `formula_reasoning`, `conflict_detection`, and `unanswerable_abstention` (`[UNANSWERABLE_TRAP]`).
- For every **answerable** item: exact `source_id`, exact indexed `locator` (no PDF pages on non-PDF sources!), verbatim `evidence_quote` copied from that exact locator, unambiguous `reference_answer`, `accepted_aliases` where phrasing varies, `numeric_spec` (`{value, unit, rel_tol, abs_tol}`) for quantitative items, and `0/1/2` `grading_rubric`.
- For every **unanswerable trap** item: `answerable: false`, `unanswerable_trap: true`, `reference_answer: "[UNANSWERABLE]"`, and `absent_target_terms` listing the genuinely absent queried concepts/metrics.
- Zero `[NEEDS_AUTHORING]` / `[NEEDS_CURATION]` placeholders remaining, zero duplicate IDs or near-duplicate questions, and zero answer-in-question leakage.

### Stage 2 — Early Checkpoint & Deterministic Evaluation Run (Script 2)

#### Mode A — Benchmark Draft / Audit Case (Zero Prediction Files in `/input/`)

Run quality audit and write an honest early checkpoint with `evaluation_status: "[NOT_EXECUTED]"`:

```bash
python3 /skills/weekly-skill/scripts/bench_eval_runner.py \
  --index /app/work/bench_index.json \
  --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl \
  --out-dir /app/output \
  --dataset-version v1.0 \
  --no-auto-predictions \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status partial_checkpoint
```

#### Mode B — Candidate System Evaluation, Paired Significance, Kappa & Version Diff

When candidate prediction files exist (auto-discovered from `bench_index.json` or explicitly passed via `--predictions systemA=pathA systemB=pathB`):

```bash
python3 /skills/weekly-skill/scripts/bench_eval_runner.py \
  --index /app/work/bench_index.json \
  --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl \
  --out-dir /app/output \
  --predictions baseline=/input/pred_baseline.jsonl system_b=/input/pred_system_b.jsonl \
  --baseline baseline \
  --dataset-version v1.0 \
  --bootstrap-resamples 2000 \
  --seed 42 \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status partial_checkpoint
```

Optional flags when the corresponding inputs are present:
- Dual/human annotations for Cohen's kappa: `--dual-annotations /input/human_grades.jsonl`
- Prior benchmark version snapshot for comparability diff: `--prev-items /input/benchmark_v0.jsonl`
- Incremental re-scoring of only affected items: `--incremental-from /input/eval_v0.json`

Outputs written to `/app/output/`:
- `benchmark_items.jsonl` — versioned, hash-pinned item cards
- `eval_report.json` & `eval_report.md` — full multi-metric scorecard, 95% bootstrap CIs, paired McNemar & permutation p-values, Cohen's κ, error taxonomy, and version comparability
- `failure_library.jsonl` — searchable failure records (`rubric_score < 2`) with targeted next-version regression actions
- `result.json` — Harbor checkpoint containing verbatim `case_id` and all `output_contract` fields

### Stage 3 — Independent Zero-Trust Integrity Verification (Script 3)

Run the independent strict verifier on ALL outputs before finalizing:

```bash
python3 /skills/weekly-skill/scripts/bench_integrity_verify.py \
  --index /app/work/bench_index.json \
  --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl \
  --eval-report /app/output/eval_report.json \
  --result-json /app/output/result.json \
  --out /app/work/integrity_audit.json \
  --strict
```

If exit code != `0`, inspect `/app/work/integrity_audit.json` and fix **every** reported error (`FABRICATED_EVIDENCE_QUOTE`, `QUOTE_LOCATOR_MISMATCH`, `FABRICATED_PDF_PAGE_ON_NON_PDF_SOURCE`, `UNGROUNDED_GOLD_ANSWER`, `UNANSWERABLE_TRAP_ACTUALLY_ANSWERABLE`, `DUPLICATE_ITEM_ID`, `AGGREGATE_METRIC_MISMATCH`, `FABRICATED_MODEL_EVALUATION`, `MISSING_OUTPUT_CONTRACT_KEY`, etc.), then re-run Stages 2 and 3.

### Stage 4 — Finalize Deliverables & Output Contract Check

1. If `/input/case.json -> output_contract` requires any case-specific narrative or structured fields beyond the defaults, populate them accurately in `/app/output/result.json` using `/skills/weekly-skill/resources/eval_report_template.md` as structural reference, preserving every verified locator and honesty tag.
2. Re-run Stage 2 with `--checkpoint-status completed` (which preserves custom fields already written in `result.json` while refreshing `change_records` and metrics), then re-run Stage 3 (`bench_integrity_verify.py --strict`) to confirm `[VERIFY:PASS]` with `errors=0`.

---

## 3. Exception, Boundary & Degraded-Input Handling

| Condition / Failure Mode | Automated Detection | Mandatory Action & Output Status |
|---|---|---|
| Missing or corrupt `/input/case.json` | Script 1 records `intake_errors` & `intake_status="degraded"` | Continue inspecting `/input/task.md` & raw files; set `case_id="[NOT_REPORTED]"` and document in `uncertainty`. |
| Unreadable / permission-denied / 0-byte / corrupt source file | Script 1 catches `PermissionError`/`OSError`/JSON/XML errors without crashing | Log exact `rel_path` and `status` in `file_inventory` and `sources`; never fabricate missing text. |
| PDF source with no Python/CLI PDF backend installed | Script 1 cascades `pymupdf -> pdfplumber -> pypdf -> pdftotext` | Mark source `status="unreadable_no_pdf_backend"` and emit `[UNREADABLE_PDF_NO_BACKEND]` in `uncertainty`. |
| Scanned / image-only PDF (< 30 chars extracted) | Script 1 flags `status="needs_ocr"` | Emit `[SCANNED_PDF_NEEDS_OCR]`; use OCR if available or escalate to partial result with clear handoff. |
| Non-PDF sources (paragraph/table text, MD, XML, JSON, CSV) | Script 1 sets `has_native_pages=false` + `NON_PDF_SOURCES_ONLY` alert | Use exact `sec`/`p`/`table`/`row` locators; Script 3 rejects any fabricated `#page:` / `p. N` citation. |
| Zero candidate prediction files in `/input/` | Script 1 sets `detected_mode="benchmark_draft_or_audit"` | Script 2 sets `evaluation_status="[NOT_EXECUTED]"`; zero fake model scores; Script 3 enforces anti-fabrication. |
| Draft benchmark item missing `reference_answer` or `evidence_spans` | Script 1 flags `completeness_issues`; Script 2 tags `[NEEDS_CURATION]` | Curate directly from verified source spans or flag unresolvable item honestly in `uncertainty`. |
| Candidate prediction missing an `item_id`, empty, or > 16000 chars | Script 2 normalizer tags `missing_item` / `empty_output` / `overlong_output` | Grade deterministically (`MISSING_PREDICTION`, `EMPTY_OR_MALFORMED_OUTPUT`, `TRUNCATED_OVERLONG`) without crashing; log in `failure_library.jsonl`. |
| Small benchmark sample (`N < 5`) | Script 2 appends `[SMALL_SAMPLE_CI_UNSTABLE]` | Report exact metrics & CIs transparently with explicit statistical power caveat. |
| Borderline free-text paraphrase (`0.45 <= F1 < 0.78`) or hedged abstention | Script 2 sets `dispute_flag=true` & `needs_human_review_items` | Surface disputed `item_id`s in `eval_report.md` and `result.json -> uncertainty` for human semantic adjudication. |

---

## 4. Honest Uncertainty & Provenance Tag Dictionary

Always preserve these exact machine-readable tags where applicable:
- `[NOT_EXECUTED]` — Automated candidate-system evaluation not run due to absent prediction inputs.
- `[NOT_REPORTED]` — Requested fact or run configuration absent from input materials.
- `[UNANSWERABLE]` / `[UNANSWERABLE_TRAP]` — Verified unanswerable negative benchmark item.
- `[UNREADABLE_PDF_NO_BACKEND]` / `[SCANNED_PDF_NEEDS_OCR]` — PDF extraction boundary.
- `[SMALL_SAMPLE_CI_UNSTABLE]` — Confidence intervals on fewer than 5 items.
- `[NEEDS_HUMAN_VALIDATION]` — Borderline semantic grading or human adjudication handoff.
