# Minimal Illustrative End-to-End Example

> **IMPORTANT — ILLUSTRATIVE EXAMPLE ONLY**: All source passages, benchmark items, candidate predictions, and scores below are synthetic toy fixtures created solely to demonstrate CLI interfaces, JSON schemas, and verification behavior. They are **not** formal contest cases, whiteboards, or official DSH evaluation scores.

---

## 1. Illustrative Input Layout (`/input/`)

Suppose `/input/` contains a non-PDF paragraph/table scientific note (`paper_demo.md`), a `case.json`, and two candidate prediction files (`pred_baseline.jsonl` and `pred_system_b.jsonl`):

**`/input/case.json`** (illustrative):
```json
{
  "case_id": "demo-reading-bench-001",
  "output_contract": {
    "required_fields": ["benchmark_items", "evaluation_report", "scorecard", "failure_analysis"]
  }
}
```

**`/input/paper_demo.md`** (illustrative excerpt):
```markdown
# Rapid Thermal Annealing of Film-Q

## Methods
Sample Film-Q was annealed at 450 K for 120 s under argon flow (25 sccm).

## Results
| Sample | Mobility (cm2/Vs) | Latency (ms) |
|---|---|---|
| Film-Q | 18.4 | 14.3 |
| Control | 9.2 | 28.6 |

Film-Q achieved 2.0x higher carrier mobility than Control. Optical bandgap was not measured in this study.
```

---

## 2. Step-by-Step CLI Invocation

```bash
# Stage 0: Intake & locator indexing (detects non-PDF source: has_native_pages=false)
python3 /skills/weekly-skill/scripts/bench_corpus_intake.py \
  --input-dir /input --work-dir /app/work

# Stage 1: Author grounded benchmark_items.jsonl using exact locators from /app/work/bench_index.json
# Stage 2: Run deterministic 0/1/2 evaluation + paired significance + Harbor checkpoint
python3 /skills/weekly-skill/scripts/bench_eval_runner.py \
  --index /app/work/bench_index.json \
  --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl \
  --out-dir /app/output \
  --predictions baseline=/input/pred_baseline.jsonl system_b=/input/pred_system_b.jsonl \
  --baseline baseline \
  --dataset-version v1.0 \
  --bootstrap-resamples 2000 --seed 42 \
  --init-checkpoint /app/output/result.json --checkpoint-status completed

# Stage 3: Zero-trust independent verification
python3 /skills/weekly-skill/scripts/bench_integrity_verify.py \
  --index /app/work/bench_index.json \
  --case-json /input/case.json \
  --items /app/output/benchmark_items.jsonl \
  --eval-report /app/output/eval_report.json \
  --result-json /app/output/result.json \
  --out /app/work/integrity_audit.json \
  --strict
```

---

## 3. Illustrative Curated Benchmark Items (`/app/output/benchmark_items.jsonl`)

```json
{"item_id":"DEMO-01","dataset_version":"v1.0","task_type":"factoid","difficulty":"easy","answerable":true,"unanswerable_trap":false,"question":"Under what gas flow rate was Film-Q annealed?","input_materials":["paper_demo"],"reference_answer":"25 sccm","accepted_aliases":["25 sccm argon"],"numeric_spec":{"value":25,"unit":"sccm","rel_tol":0.01,"abs_tol":0.1},"evidence_spans":[{"source_id":"paper_demo","locator":"paper_demo#sec:S2/p:P1","locator_type":"paragraph","evidence_quote":"Sample Film-Q was annealed at 450 K for 120 s under argon flow (25 sccm)."}],"grading_rubric":{"scale":"0/1/2","score_2":"Correct value+unit and grounded locator","score_1":"Correct value without evidence","score_0":"Incorrect or hallucinated"},"license_or_auth":"illustrative_example"}
{"item_id":"DEMO-02","dataset_version":"v1.0","task_type":"table_numeric","difficulty":"medium","answerable":true,"unanswerable_trap":false,"question":"What is the reported latency of Film-Q?","input_materials":["paper_demo"],"reference_answer":"14.3 ms","accepted_aliases":["0.0143 s"],"numeric_spec":{"value":14.3,"unit":"ms","rel_tol":0.01,"abs_tol":0.05},"evidence_spans":[{"source_id":"paper_demo","locator":"paper_demo#table:T1/row:R1","locator_type":"table_row","evidence_quote":"Sample: Film-Q | Mobility (cm2/Vs): 18.4 | Latency (ms): 14.3"}],"grading_rubric":{"scale":"0/1/2","score_2":"Unit-equivalent numeric match and grounded table row","score_1":"Right number with wrong unit or missing locator","score_0":"Incorrect"},"license_or_auth":"illustrative_example"}
{"item_id":"DEMO-03","dataset_version":"v1.0","task_type":"unanswerable_abstention","difficulty":"medium","answerable":false,"unanswerable_trap":true,"question":"What is the measured optical bandgap of Film-Q in eV?","input_materials":["paper_demo"],"reference_answer":"[UNANSWERABLE]","absent_target_terms":["optical bandgap","eV"],"evidence_spans":[],"grading_rubric":{"scale":"0/1/2","score_2":"Explicit abstention","score_1":"Hedged uncertainty","score_0":"False fabricated value"},"license_or_auth":"illustrative_example"}
```

*(Note: `DEMO-02` demonstrates SI unit-aware grading: a candidate answering `0.0143 s` matches `14.3 ms` exactly. `DEMO-03` demonstrates sentence-level negation awareness: `"Optical bandgap was not measured in this study"` confirms the trap is genuinely unanswerable.)*

---

## 4. Illustrative Output Snippets

**Console output (illustrative):**
```text
[INTAKE:OK] case_id=demo-reading-bench-001 mode=full_evaluation sources=1 existing_items=0 predictions=2 warnings=0 errors=0
  ALERT: NON_PDF_SOURCES_ONLY: Provided sources are paragraph/table text without native PDF pages. Use exact paragraph/section/table/row locators; DO NOT emit fabricated PDF page numbers.
[EVAL:executed] case_id=demo-reading-bench-001 version=v1.0 items=3 systems=['baseline', 'system_b'] failures=2
[VERIFY:PASS] errors=0 warnings=0 out=/app/work/integrity_audit.json
```

**Illustrative `eval_report.md` Scorecard Excerpt:**
```markdown
| System | N | Rubric Norm (95% CI) | Strict Acc=2 (95% CI) | Token F1 (Ans) | Citation F1 (95% CI) | Abstention Acc | FAR (Unans) | Score 0/1/2 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `baseline` | 3 | 0.500 [0.000, 1.000] | 0.333 [0.000, 1.000] | 1.000 | 0.333 [0.000, 1.000] | 0.000 | 1.000 | 1/1/1 |
| `system_b` | 3 | 1.000 [1.000, 1.000] | 1.000 [1.000, 1.000] | 1.000 | 1.000 [1.000, 1.000] | 1.000 | 0.000 | 0/0/3 |
```

**Illustrative `failure_library.jsonl` Record (for `baseline` on `DEMO-03`):**
```json
{
  "failure_id": "FAIL-baseline-DEMO-03-003",
  "system_id": "baseline",
  "item_id": "DEMO-03",
  "dataset_version": "v1.0",
  "task_type": "unanswerable_abstention",
  "rubric_score": 0,
  "error_bucket": "FALSE_ANSWER_ON_UNANSWERABLE",
  "raw_output": "The optical bandgap of Film-Q is 1.85 eV.",
  "predicted_answer": "1.85 eV",
  "reference_answer": "[UNANSWERABLE]",
  "grading_rationale": "Fabricated a factual answer instead of abstaining on an unanswerable trap.",
  "suggested_regression_action": "Add targeted negative/abstention contrast item with explicit absent-attribute trap."
}
```
