# Scientific Reading Benchmark & Evaluation Toolkit (`w5_reading_bench`)

A self-contained, zero-dependency Harbor Agent Skill and deterministic Python CLI suite for building, auditing, versioning, and evaluating verifiable scientific-reading benchmarks.

---

## 1. Core Design: Solving the Four Benchmark Engineering Pillars

| Pillar | Problem Solved | Implemented Mechanism |
|---|---|---|
| **Gradable (`判得动`)** | Ambiguous prompts, missing rubrics, subjective scoring | Versioned item-card schema (`benchmark_items.jsonl`), explicit `0/1/2` rubric criteria, unit-aware SI numeric tolerance, verbatim evidence grounding, `[UNANSWERABLE_TRAP]` items, and dual-annotator **Cohen's κ** (unweighted, linear, quadratic). |
| **Reproducible (`跑得一致`)** | Score drift across runs and undocumented configs | 100% deterministic pure-stdlib grading, `run_config` SHA-256 pinning, multi-run repetition flip-rate reporting, seeded bootstrap 95% CIs (`--seed 42 --bootstrap-resamples 2000`), exact McNemar test, and exact/seeded paired sign-flip permutation test. |
| **Traceable (`查得回`)** | Unverifiable headline scores disconnected from raw outputs | Full lineage chain: aggregate metric -> `per_item_results[item_id]` -> `raw_output`, `item_hash`, `pred_sha256`, `run_config_hash`, `grading_rationale`, and verified source locator; independently recomputed by `bench_integrity_verify.py`. |
| **Evolvable (`改得动`)** | Failures stay anecdotal; edits invalidate whole leaderboards | Automated 11-bucket `failure_library.jsonl` mapping each error to a concrete next-version regression action, hash-based `version_diff` declaring `comparable_item_ids` vs `invalidated_item_ids`, and `--incremental-from` selective re-scoring of only affected items. |

---

## 2. Package Layout & Dependencies

```text
submission/
├── SKILL.md                                # Harbor Agent Skill entrypoint & 5-stage contract
├── README.md                               # Architecture, methodology, installation & reuse guide
├── GITHUB_URL.txt                          # Public repository pointer
├── scripts/
│   ├── bench_corpus_intake.py              # Script 1: multi-format corpus/draft/prediction intake & leakage preflight
│   ├── bench_eval_runner.py                # Script 2: curation, 0/1/2 grading, stats, failure library & incremental rescoring
│   └── bench_integrity_verify.py           # Script 3: independent zero-trust grounding, trap & anti-fabrication verifier
├── resources/
│   ├── benchmark_design_rubric.json        # Reusable item schema, 0/1/2 rubric, guardrails & error taxonomy
│   └── eval_report_template.md             # Reusable benchmark specification & comparative report template
└── examples/
    └── minimal_example.md                  # Clearly labeled illustrative end-to-end walkthrough
```

### Dependency Matrix

| Component | Requirement | Fallback Behavior |
|---|---|---|
| Core CLI suite (`scripts/*.py`) | **Python 3.8+ standard library only** (`json`, `csv`, `re`, `math`, `random`, `hashlib`, `xml.etree.ElementTree`, `pathlib`, `argparse`) | Works out-of-the-box with zero `pip install`. |
| Optional PDF acceleration | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` / `PyPDF2` -> `pdftotext` CLI | Cascades automatically; if an actual `.pdf` is provided with none installed, never crashes — records `[UNREADABLE_PDF_NO_BACKEND]` honestly. |
| Optional scanned-PDF OCR | `tesseract` CLI (detected in `available_backends`) | Flags near-zero text PDFs with `[SCANNED_PDF_NEEDS_OCR]`. |

No installation step is required beyond Python 3.8+. Optional PDF accelerators can be installed if needed via `pip install pymupdf` or `pip install pdfplumber pypdf`.

---

## 3. Quickstart

### A. Benchmark Drafting / Workorder Audit (Zero Prediction Files)

```bash
python3 scripts/bench_corpus_intake.py --input-dir /input --work-dir /app/work
python3 scripts/bench_eval_runner.py --index /app/work/bench_index.json --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl --out-dir /app/output --scaffold --no-auto-predictions
# (Curate/ground benchmark_items.jsonl using /app/work/bench_index.json)
python3 scripts/bench_eval_runner.py --index /app/work/bench_index.json --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl --out-dir /app/output --no-auto-predictions \
  --init-checkpoint /app/output/result.json --checkpoint-status completed
python3 scripts/bench_integrity_verify.py --index /app/work/bench_index.json --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl --eval-report /app/output/eval_report.json \
  --result-json /app/output/result.json --out /app/work/integrity_audit.json --strict
```

### B. Full Multi-System Evaluation, Paired Significance, Cohen's Kappa & Version Diff

```bash
python3 scripts/bench_corpus_intake.py --input-dir /input --work-dir /app/work
python3 scripts/bench_eval_runner.py --index /app/work/bench_index.json --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl --out-dir /app/output \
  --predictions baseline=/input/pred_baseline.jsonl system_b=/input/pred_system_b.jsonl \
  --baseline baseline --dual-annotations /input/human_grades.jsonl \
  --prev-items /input/benchmark_v0.jsonl --incremental-from /input/eval_v0.json \
  --dataset-version v1.1 --bootstrap-resamples 2000 --seed 42 \
  --init-checkpoint /app/output/result.json --checkpoint-status completed
python3 scripts/bench_integrity_verify.py --index /app/work/bench_index.json --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl --eval-report /app/output/eval_report.json \
  --result-json /app/output/result.json --out /app/work/integrity_audit.json --strict
```

---

## 4. Evaluation & Verification Methodology

1. **Multi-Format Locator Indexing (`bench_corpus_intake.py`)**:
   - Indexes `.pdf`, `.md`, `.txt`, `.tex`, `.xml`/JATS, `.csv`/`.tsv`, structured paragraph/table `.json`/`.jsonl`, and inline sources embedded in `case.json`.
   - Tracks `has_native_pages` strictly per source so non-PDF paragraph/table sources use native locators (`source_id#sec:S1/p:P2`, `source_id#table:T1/row:R3`) and never fabricate PDF page numbers.
   - Screens existing/draft benchmark files for duplicate `item_id`, exact/near-duplicate questions (Jaccard >= 0.85), split overlap leakage, answer-in-question leakage, and missing rubric/evidence fields.
2. **Stratified Item Taxonomy & 0/1/2 Rubric (`bench_eval_runner.py`)**:
   - Covers `factoid`, `table_numeric`, `multi_hop`, `formula_reasoning`, `conflict_detection`, and `unanswerable_abstention` across `easy`, `medium`, `hard` tiers.
   - Scores every `(system, item)` on an interpretable **0 / 1 / 2** scale combining answer accuracy (exact/alias, Unicode Latin+CJK token F1, SI unit-aware numeric conversion e.g. `0.0143 s == 14.3 ms`, `0.942 == 94.2%`, `298.15 K == 25 °C`) with source-verified citation grounding F1, plus abstention accuracy / false-answer rate (FAR) / over-abstention rate (OAR) / abstention F1 on unanswerable traps.
3. **Statistical Rigor (Pure Stdlib)**:
   - **Seeded Bootstrap 95% CIs** over items (`random.Random(seed)`), with explicit `[SMALL_SAMPLE_CI_UNSTABLE]` caveat when `N < 5`.
   - **Exact Two-Sided McNemar Test** (using exact `math.comb` binomial tail + continuity-corrected chi-square) on paired strict pass (`rubric_score == 2`).
   - **Paired Sign-Flip Permutation Test** (exact `2^N` enumeration for `N <= 16`; seeded 5000-trial Monte Carlo for `N > 16`) on paired normalized rubric deltas.
   - **Inter-Annotator Cohen's κ** (unweighted, linear-weighted, and quadratic-weighted on 0/1/2) for both `human_vs_human` and `auto_vs_human` calibration.
4. **Independent Zero-Trust Audit (`bench_integrity_verify.py`)**:
   - Verifies every gold `evidence_quote` verbatim at its exact stated locator (distinguishing `QUOTE_LOCATOR_MISMATCH` from `FABRICATED_EVIDENCE_QUOTE`).
   - Rejects fabricated PDF page references on non-PDF sources (`FABRICATED_PDF_PAGE_ON_NON_PDF_SOURCE`).
   - Audits unanswerable traps against all source passages/tables with sentence-level negation guards (`UNANSWERABLE_TRAP_ACTUALLY_ANSWERABLE`).
   - Independently recomputes all aggregate metrics, score histograms, and McNemar `b/c` counts from `per_item_results` (`AGGREGATE_METRIC_MISMATCH`, `PAIRED_STATS_MISMATCH`) and blocks unbacked system scores (`FABRICATED_MODEL_EVALUATION`).
   - Audits verbatim `case_id`, all `output_contract` fields, and Harbor honesty fields in `result.json`.

---

## 5. Limitations & Honest Boundaries

- **Not Official DSH Scores or Semantic Gold**: Automated rule-based grading and synthetic integrity checks verify structural grounding, unit equivalence, leakage absence, and arithmetic integrity; they do **not** replace official platform evaluation or independent human semantic review (borderline cases are explicitly surfaced via `dispute_flag` and `needs_human_review_items`).
- **Lexical/Paraphrase Recall**: Free-text answers phrased differently from `reference_answer` may score lower on token F1 unless covered by `accepted_aliases` or adjudicated by human reviewers.
- **Small-N Power**: Small benchmark suites (e.g., 4–8 items) cannot establish statistical significance on McNemar/permutation p-values alone; always inspect per-item error buckets and qualitative failure records alongside p-values.

---

## 6. Reuse Guide

- Copy `resources/benchmark_design_rubric.json` into any new scientific reading domain to standardize item cards, `0/1/2` rubrics, and error buckets.
- Copy `resources/eval_report_template.md` for paper appendices, lab evaluation dashboards, or dataset release cards.
- Use `--prev-items` + `--incremental-from` when growing a benchmark from `v1.0` -> `v1.1` after converting `failure_library.jsonl` records into targeted regression items, ensuring reproducible historical comparability without redundant re-scoring.
