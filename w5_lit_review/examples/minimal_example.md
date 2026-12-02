# Minimal End-to-End Walkthrough

> **[ILLUSTRATIVE SYNTHETIC EXAMPLE ONLY — NOT A FORMAL BENCHMARK CASE OR ANSWER]**
> This walkthrough demonstrates the exact input layout, CLI invocation sequence, and expected output structure on a small, completely synthetic 6-paper corpus (`7` raw records -> `6` deduplicated canonical papers across `.pdf`, `.md`, `.bib`, and `.json`, spanning `full_text`, `abstract_only`, and `metadata_only` evidence depths in English + Chinese).

---

## 1. Illustrative Input Directory (`/input/`)

```text
/input/
  case.json                  # case_id="demo_rag_clin_001", topic, output_contract
  task.md                    # Research question + bilingual scope constraints
  chen2023_dense_rag.pdf     # Full text PDF (dense retrieval clinical QA, 87.4% accuracy on PubMedQA)
  lin2024_graph_rag.md       # Full text Markdown (graph-guided retrieval, 91.2% accuracy, 2.4x latency overhead)
  wang2024_zh_eval.md        # Full text Chinese Markdown (中文临床评测：领域迁移时准确率下降 11.5%，提示冲突证据)
  corpus_refs.bib            # 3 BibTeX entries: 1 duplicate of chen2023 (same DOI) + 2 abstract_only papers (patel2022, zhao2023)
  extra_metadata.json        # 1 metadata_only record (miller2021, title/authors/year/venue only, no abstract/full text)
```

---

## 2. Exact 4-Stage CLI Invocation Sequence

### Stage 1 — Corpus Intake, Deduplication & Locator Indexing
```bash
python3 /skills/weekly-skill/scripts/review_corpus_intake.py \
  --input-dir /input \
  --out-index /app/work/review_corpus_index.json \
  --out-brief /app/work/case_brief.json \
  --out-screening /app/work/screening_scaffold.json
```

**Illustrative stdout summary**:
```json
{
  "status": "ok",
  "case_id": "demo_rag_clin_001",
  "scanned_files": 5,
  "raw_records": 7,
  "unique_papers": 6,
  "duplicates_merged": 1,
  "evidence_depth_counts": {
    "full_text": 3,
    "abstract_only": 2,
    "metadata_only": 1,
    "unreadable": 0
  },
  "potential_conflict_candidates": 2
}
```
Notice how `chen2023` in `corpus_refs.bib` merged automatically with `chen2023_dense_rag.pdf` via exact DOI, retaining `full_text` from the PDF plus venue/cite-key metadata from `.bib`!

### Stage 2 — Scaffold Taxonomic Plan & Early Harbor Checkpoint
```bash
python3 /skills/weekly-skill/scripts/taxonomy_synthesis_audit.py \
  --index /app/work/review_corpus_index.json \
  --brief /app/work/case_brief.json \
  --scaffold /app/work/review_plan.json \
  --init-checkpoint /app/output/result.json
```
Edit `/app/work/review_plan.json` to refine the prospective inclusion/exclusion criteria, per-paper screening decisions, 3 corpus-derived taxonomic themes (e.g., *T1: Dense vs. Structured-Graph Retrieval*, *T2: Citation Verification & Calibration*, *T3: Cross-Domain Robustness & Latency Trade-Offs*), consensus points, conflict points, and evidence gaps.

### Stage 3 — Draft Review + Matrix + Audit Anti-Concatenation & Coverage
After drafting `/app/output/literature_review.md` and `/app/output/synthesis_matrix.json`, run:
```bash
python3 /skills/weekly-skill/scripts/taxonomy_synthesis_audit.py \
  --index /app/work/review_corpus_index.json \
  --brief /app/work/case_brief.json \
  --plan /app/work/review_plan.json \
  --draft /app/output/literature_review.md \
  --matrix /app/output/synthesis_matrix.json \
  --out /app/work/taxonomy_audit.json
```

### Stage 4 — Finalize `/app/output/result.json` & Run Independent Strict Grounding Verifier
```bash
python3 /skills/weekly-skill/scripts/review_grounding_verify.py \
  --index /app/work/review_corpus_index.json \
  --brief /app/work/case_brief.json \
  --draft /app/output/literature_review.md \
  --matrix /app/output/synthesis_matrix.json \
  --result /app/output/result.json \
  --taxonomy-audit /app/work/taxonomy_audit.json \
  --strict \
  --out /app/work/verification_report.json
```

---

## 3. Illustrative Taxonomic Output Excerpt *(Example Only)*

### Bad Pattern (Rejected by Script 2: `SEQUENTIAL_ABSTRACT_CONCATENATION`)
> Chen et al. (2023) proposed a dense RAG pipeline and evaluated it on PubMedQA.
>
> Lin et al. (2024) proposed a graph-guided RAG pipeline and measured latency overhead.
>
> Wang et al. (2024) studied Chinese clinical QA transfer and observed accuracy degradation.

### Good Pattern (Passes Script 2 & Script 3 with 0 Errors, 0 Warnings)
> **2.1 Dense vs. Structured-Graph Clinical Retrieval**
> Across the full-text clinical QA studies, structured graph retrieval improves factual accuracy over flat dense retrieval, but at a measurable compute penalty: whereas Chen et al. (2023) [P01] achieve 87.4% accuracy on PubMedQA using dense passage indexing, Lin et al. (2024) [P02] reach 91.2% accuracy via entity-graph traversal while incurring a 2.4x latency overhead. In contrast, cross-lingual evaluation by Wang et al. (2024) [P03] exposes an 11.5% accuracy drop when dense retrieval is transferred to Chinese clinical queries without domain-adapted embeddings, challenging any assumption that English benchmark gains generalize uniformly. Abstract-only evidence from Patel et al. (2022) [P04] (`[ABSTRACT_ONLY_LIMITATION]`) aligns with the sensitivity of biomedical retrieval to query terminology, though full ablation tables are `[NOT_REPORTED]`. Miller (2021) [P06] is retained solely for early bibliographic scope mapping (`[METADATA_ONLY_LIMITATION]`); empirical metrics and architecture details are `[NOT_REPORTED]` and cannot be verified from the provided record.

---

## 4. Illustrative Strict Verification Output (`verification_report.json`)

```json
{
  "verdict": "PASS",
  "case_id": "demo_rag_clin_001",
  "error_count": 0,
  "warning_count": 0,
  "summary": {
    "corpus_papers": 6,
    "unique_cited_papers": 6,
    "resolved_inline_citations": 18,
    "checked_metrics": 5,
    "grounded_metrics": 5,
    "taxonomy_audit_integrated": true,
    "matrix": { "present": true, "row_count": 6 },
    "result_json": { "present": true, "case_id_matched": true, "status_value": "completed" }
  }
}
```
