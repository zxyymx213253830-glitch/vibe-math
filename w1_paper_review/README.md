# Scientific Paper Quality Review Skill (`paper-quality-review`)

An evidence-bound, calibration-first Harbor Agent Skill for structured scientific manuscript quality review (`论文质量审查：发现问题，也给出证据`). Designed to eliminate vague summaries, unstable output schemas, ungrounded citation claims, runaway false positives, and silent parsing skips.

## 1. What Problem This Solves (vs. Baseline Agents)

| Baseline Agent Failure Mode | How This Skill Eliminates It |
|---|---|
| **Vague prose summaries without locators** | Deterministic paragraph/section/table indexing (`manuscript_evidence_index.py`) assigns stable locators (`S01\|p.2\|sec:methods\|S01:P008\|L42-L50`) enforced on every finding. |
| **Unstable schema across runs** | Fixed 6-facet taxonomy (`factual_verification`, `citation_support`, `methodology_design`, `statistical_reporting`, `argumentation_logic`, `academic_norms`), reusable JSON rubric, Markdown template, and strict `output_contract` checking. |
| **Ungrounded critiques / hallucinated quotes** | Automated post-draft grounding gate (`peer_review_verify.py`) cross-checks every quote, locator, page/section ID, and manuscript-attributed number against `paper_index.json`. |
| **Runaway false positives & forced defects** | Manuscript-type classification (`empirical_experimental` vs `theoretical_analytical` vs `survey_review`), human/animal subject detection, attrition awareness, and explicit `method_flaw` vs `incomplete_reporting` separation. Clean papers produce verified strengths and zero fabricated defects. |
| **Silent failure on broken PDFs / missing refs** | Multi-backend PDF/OCR fallback chain with explicit `parse_warnings` (`LOW_TEXT_PAGE`, `GARBLED_GLYPHS`), honesty tags (`[UNREADABLE]`, `[NOT_REPORTED]`, `[CITATION_SOURCE_UNAVAILABLE]`), and verification check catching hidden parse failures. |

## 2. Package Layout

```text
submission/
├── SKILL.md                                # Agent execution contract & 5-stage workflow
├── README.md                               # Documentation, dependency matrix, methodology & reuse guide
├── GITHUB_URL.txt                          # Public repository link for verification
├── scripts/
│   ├── manuscript_evidence_index.py        # Script 1: Multi-format parser & evidence indexer
│   ├── paper_consistency_audit.py          # Script 2: Deterministic 6-facet auditor & early checkpointer
│   └── peer_review_verify.py               # Script 3: Quote/locator/number/calibration/contract verifier
├── resources/
│   ├── peer_review_rubric.json             # Reusable 6-facet + 5-axis rubric, severity & FP guardrails
│   └── review_report_template.md           # Reusable structured Markdown peer review template
└── examples/
    └── minimal_example.md                  # Clearly labeled illustrative synthetic walkthrough
```

## 3. Dependencies & Installation Matrix

- **Hard Baseline**: Python **3.8+** standard library only (all 3 scripts run with zero third-party packages on `.md`, `.tex`, `.txt`, `.xml`, `.json`, `.bib`, `.csv`, `.tsv` inputs).
- **Optional PDF & OCR Accelerations** (auto-detected with graceful fallback, never crashes if absent):

| Capability | Optional Backend(s) | Install Example (Optional) | Fallback Behavior if Missing |
|---|---|---|---|
| PDF text extraction (primary) | `pymupdf` (`fitz`) | `pip install pymupdf` | Falls back to `pdfplumber` -> `pypdf` -> `pdftotext` |
| PDF text extraction (secondary) | `pdfplumber` / `pypdf` | `pip install pdfplumber pypdf` | Falls back to `pdftotext` CLI |
| PDF text extraction (CLI) | `pdftotext` (Poppler) | `apt install poppler-utils` | Marks `PDF_UNREADABLE` honestly in `parse_warnings` |
| Scanned PDF OCR | `pdftoppm` + `tesseract` | `apt install poppler-utils tesseract-ocr` | Records `OCR_UNAVAILABLE` + `[UNREADABLE]` gap instead of skipping silently |

## 4. Quickstart

```bash
# 1. Index all sources in /input and inspect case.json / task.md
python3 scripts/manuscript_evidence_index.py \
  --input-dir /input \
  --out-index /app/work/paper_index.json \
  --out-brief /app/work/case_brief.json

# 2. Run deterministic consistency audit and emit early honest checkpoint
python3 scripts/paper_consistency_audit.py \
  --index /app/work/paper_index.json \
  --brief /app/work/case_brief.json \
  --rubric resources/peer_review_rubric.json \
  --out-json /app/work/consistency_audit.json \
  --out-md /app/work/consistency_audit.md \
  --init-checkpoint /app/output/result.json

# 3. After full semantic review updates /app/output/result.json and /app/output/review_report.md,
#    verify all quotes, locators, numbers, severity calibration, and output_contract fields:
python3 scripts/peer_review_verify.py \
  --result /app/output/result.json \
  --report-md /app/output/review_report.md \
  --index /app/work/paper_index.json \
  --audit /app/work/consistency_audit.json \
  --case /input/case.json \
  --out /app/work/verify_report.json
```

## 5. Methodology & Calibration Rubric

The review pipeline combines **deterministic mechanical auditing** with **calibrated semantic expert review**:
1. **Indexing (`manuscript_evidence_index.py`)**: Hashes all actual files (SHA-256), segments sections and paragraphs, parses Markdown/captioned tables, extracts metric mentions with local subject roles (`proposed_subject` vs `baseline_subject` vs `delta_improvement`), indexes Table/Figure/Equation/Citation definitions and references, and inventories methodological/reproducibility statements.
2. **Consistency & Rigor Audit (`paper_consistency_audit.py`)**:
   - **Cross-section numeric reconciliation**: Verifies Abstract and Conclusion figures against Body and Table cells using proposed-method name recognition and rounding tolerances—catching silent contradictions (e.g., `94.2%` in Abstract vs `91.5%` in Table 2) while avoiding false alarms on baseline comparisons or multi-dataset tables.
   - **Structural & reference integrity**: Detects dangling Table/Figure/Equation/Citation references, uncited bibliography entries, empty sections, draft placeholders, and table summary arithmetic errors.
   - **Methodological & statistical calibration**: Distinguishes `method_flaw` from `incomplete_reporting`, checks significance claims against reported tests/CIs, flags unsupported causal/universal overclaims (while exempting formal mathematical proofs and causal designs), and checks ethics disclosures only when human/animal subjects are present.
3. **Verification Gate (`peer_review_verify.py`)**:
   - Blocks hallucinated quotes (`HALLUCINATED_QUOTE`), mismatched page/section/paragraph locators (`LOCATOR_MISMATCH`), ungrounded manuscript numbers (`UNGROUNDED_METRIC_NUMBER`), missing `output_contract` keys (`MISSING_CONTRACT_FIELD`), verbatim `case_id` drift (`CASE_ID_MISMATCH`), severity-to-decision contradiction (`SEVERITY_DECISION_MISCALIBRATION`), and hidden parse failures (`HIDDEN_PARSE_LIMITATION`).

See [`resources/peer_review_rubric.json`](resources/peer_review_rubric.json) and [`resources/review_report_template.md`](resources/review_report_template.md) for the complete reusable scoring anchors and deliverable layout.

## 6. Known Limitations & Boundaries

- **External citation verification**: When full texts of cited papers are not provided in `/input/`, the Skill verifies structural citation integrity and internal claim consistency, and explicitly marks external claim fidelity as `[CITATION_SOURCE_UNAVAILABLE]` / `[NEEDS_REVIEW]` rather than guessing from memory.
- **Complex visual plots & dense equations**: Pure text extraction cannot inspect visual curves or unlabeled axes in raster figures; scanned or garbled pages are flagged with `[UNREADABLE]` so the reviewer inspects rendered page PNGs or discloses the boundary honestly.
- **Non-scope tasks**: Language copyediting, translation, similarity/plagiarism checking, and camera-ready typesetting are outside the scope of this Skill.

## 7. Reusing & Extending the Assets

- **Custom venue/journal checklists**: Extend `resources/peer_review_rubric.json` with discipline-specific facets or thresholds and pass `--rubric <custom.json>` to `paper_consistency_audit.py`.
- **Standalone CI pre-submission check**: Authors can run Scripts 1 & 2 locally on `.tex` or `.md` drafts prior to journal/conference submission to catch dangling Table/Figure/Citation refs, placeholders, and Abstract-vs-Table numeric drift automatically.
- **Automated LLM reviewer QA**: Editorial workflows or multi-agent pipelines can run Script 3 (`peer_review_verify.py`) independently to audit any LLM-generated peer review JSON/Markdown against the source paper index before sharing feedback with authors.

## 8. Maintenance

- **Version**: `1.0.0`
- **Format**: Pure UTF-8 LF text package compliant with Harbor Skill constraints (`<= 50` files, `<= 500 KB/file`, `<= 2 MB` total, zero binaries/symlinks).
- **Repository**: See `GITHUB_URL.txt`.
