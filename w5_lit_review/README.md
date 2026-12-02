# Evidence-Bounded Taxonomic Literature Review Skill (`w5-lit-review`)

A self-contained, auditable Harbor Agent Skill for **evidence-bounded, taxonomic literature review generation** (*文献综述生成：综合证据，也说明边界*).

Instead of concatenating paper-by-paper summaries or forcing generic templates onto heterogeneous literature sets, this Skill couples an explicit four-stage scholarly workflow with **three deterministic Python verification tools** that enforce prospective screening, corpus-derived thematic taxonomies, cross-paper comparative synthesis, conflict & gap surfacing, exact source-locator back-linking, and zero-hallucination citation/metric grounding.

---

## 1. Package Layout

```text
submission/
  SKILL.md                          # Harbor Skill entry point, runtime contract, 4-stage workflow
  README.md                         # Installation, architecture, schemas, limitations & reuse guide
  GITHUB_URL.txt                    # Public repository link
  scripts/
    review_corpus_intake.py         # Script 1: multi-format intake, dedup, depth classification, locators
    taxonomy_synthesis_audit.py     # Script 2: plan scaffold, Stage-2 checkpoint, anti-concatenation audit
    review_grounding_verify.py      # Script 3: independent citation, year, metric, depth & contract verifier
  resources/
    lit_review_rubric.json          # Reusable 6-dimension bilingual literature review rubric & thresholds
    lit_review_template.md          # Reusable bilingual review skeleton, matrices & epistemic lexicon
  examples/
    minimal_example.md              # Clearly labeled illustrative 6-paper end-to-end walkthrough
```

---

## 2. Requirements & Zero-Dependency / Accelerator Matrix

All three CLI scripts run on **Python 3.8+ standard library only** (zero mandatory third-party packages), while automatically taking advantage of preinstalled PDF/DOCX accelerators when present in the container environment:

| Format / Capability | Baseline (Zero Dependencies) | Optional Accelerators (Auto-Detected Fallback Chain) |
|---|---|---|
| `.bib`, `.ris`, `.json`, `.jsonl`, `.csv`, `.tsv`, `.xml` (JATS/PubMed), `.md`, `.txt`, `.tex` | Python 3.8+ stdlib (`json`, `csv`, `re`, `xml.etree.ElementTree`) | None required |
| `.docx` | Python stdlib (`zipfile` + `xml.etree.ElementTree`) | `python-docx` |
| `.pdf` | Pure-stdlib PDF FlateDecode / `Tj`/`TJ` stream extractor (`zlib`) + `[UNREADABLE_SOURCE]` detection | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` / `PyPDF2` -> `pdftotext` CLI |

No internet access, external APIs, or personal local paths are required.

---

## 3. Quickstart

```bash
# Stage 1: Ingest /input/, deduplicate records, classify evidence depth, index locators
python3 scripts/review_corpus_intake.py \
  --input-dir /input \
  --out-index /app/work/review_corpus_index.json \
  --out-brief /app/work/case_brief.json \
  --out-screening /app/work/screening_scaffold.json

# Stage 2: Scaffold prospective screening + taxonomic plan & write early Stage-2 checkpoint
python3 scripts/taxonomy_synthesis_audit.py \
  --index /app/work/review_corpus_index.json \
  --brief /app/work/case_brief.json \
  --scaffold /app/work/review_plan.json \
  --init-checkpoint /app/output/result.json

# Stage 3: After drafting literature_review.md and synthesis_matrix.json, audit taxonomy & anti-concatenation
python3 scripts/taxonomy_synthesis_audit.py \
  --index /app/work/review_corpus_index.json \
  --brief /app/work/case_brief.json \
  --plan /app/work/review_plan.json \
  --draft /app/output/literature_review.md \
  --matrix /app/output/synthesis_matrix.json \
  --out /app/work/taxonomy_audit.json

# Stage 4: Independently verify citations, years, cross-paper metrics, evidence depth & result.json contract
python3 scripts/review_grounding_verify.py \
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

## 4. Core Methodology & What This Skill Prevents

| Common Baseline Agent Failure | How `w5-lit-review` Prevents & Audits It |
|---|---|
| **Sequential abstract concatenation** (`"Smith (2021) proposed... Lee (2022) proposed..."`) | `taxonomy_synthesis_audit.py` tracks consecutive single-paper lead-ins, multi-paper synthesis ratio, and 5-gram abstract copy overlap (`SEQUENTIAL_ABSTRACT_CONCATENATION`, `ABSTRACT_CONCATENATION_COPY`). |
| **Generic boilerplate themes** (*Background / Methods / Challenges / Future Work*) | Enforces `>= 2` corpus-derived thematic axes with multi-paper groupings and explicit theme boundaries (`INSUFFICIENT_TAXONOMIC_THEMES`, `SINGLETON_PAPER_PER_THEME_TAXONOMY`). |
| **Fabricated citations or wrong years** | `review_grounding_verify.py` resolves every `[N]`, `[P01]`, `[key]`, `\cite{key}`, English `(Author et al., Year)`, Chinese `作者等（年份）`, and References line against `review_corpus_index.json` (`FABRICATED_OR_UNRESOLVED_CITATION`, `CITATION_YEAR_MISMATCH`). |
| **Cross-paper metric misattribution** | Extracts quantitative metrics per sentence/table/matrix row and verifies that each metric belongs to the cited paper—specifically flagging metrics stolen from a different corpus paper (`CROSS_PAPER_METRIC_MISATTRIBUTION`). |
| **Overclaiming on `metadata_only` / `abstract_only` records** | Classifies every paper's evidence depth deterministically at intake and flags experimental/ablation claims on `metadata_only` records or full-text artifact citations (`Table 3`, `Appendix`) on `abstract_only` records (`METADATA_ONLY_OVERCLAIM`, `ABSTRACT_ONLY_FULLTEXT_OVERCLAIM`). |
| **Smoothing over conflicts & cliché future work** | Separates Corpus-Supported Consensus, Genuine Conflicts/Tensions, Evidence-Grounded Gaps, and Scope Boundaries, and detects unexplained omission of corpus papers (`MISSING_CONFLICT_SYNTHESIS`, `UNEXPLAINED_CORPUS_OMISSION`). |
| **Budget timeout with no deliverable** | Stage-2 `--init-checkpoint` writes an honest, schema-valid `/app/output/result.json` early, then upgrades it upon Stage-4 verification. |

---

## 5. Output Deliverable Schemas

1. **`/app/output/literature_review.md`**: Structured Markdown review containing prospective screening protocol & ledger, `>= 2` taxonomic themes, Markdown comparison matrix (`>= 4` columns), Consensus / Conflict / Evidence-Gap / Scope-Boundary sections, and corpus-verified References.
2. **`/app/output/synthesis_matrix.json`**: Machine-verifiable JSON evidence table (`records[]`) carrying `paper_id`, `cite_key`, `title`, `year`, `theme_id`, `method_paradigm`, `dataset_setting`, `key_findings`, `evidence_depth`, `evidence_strength`, `limitations`, and exact `locator`.
3. **`/app/output/result.json`**: Harbor runtime result JSON containing verbatim `case_id`, every required field from `/input/case.json`'s `output_contract`, plus `status`, `sources`, `uncertainty`, and `change_records`.

---

## 6. Known Limitations & Explicit Non-Goals

- **Bounded to `/input/`**: This Skill verifies truth strictly against files supplied under `/input/`; it does not query live bibliographic databases or assert global completeness/novelty.
- **Scanned image-only PDFs**: When a PDF contains only raster images and no OCR backend is invoked, Script 1 honestly labels it `unreadable` (`[UNREADABLE_SOURCE]`) rather than guessing content.
- **Out-of-scope adjacent tasks**: Per the task boundary, this Skill does **not** perform single-paper line-by-line deep reading, full-text translation, prose copy-editing/polishing, target-journal recommendation, or external factual peer review.

---

## 7. Reusing & Adapting Resources

- Copy `resources/lit_review_rubric.json` into any domain evaluation workflow to audit or score literature reviews across six weighted dimensions.
- Adapt `resources/lit_review_template.md` for English, Chinese, or bilingual domain reviews, systematic scoping reviews, or research-gap proposals.
- Run the three standalone CLI scripts directly against any local folder of `.pdf`/`.bib`/`.ris`/`.json`/`.csv`/`.md` literature files.
