# Academic Ethics, Integrity & Compliance Audit Skill (`w4_ethics_norm`)

A self-contained, deterministic, applicability-gated Harbor Agent Skill for scholarly compliance auditing (**学术规范与合规检查**). Built to eliminate the two classic failure modes of generic LLM paper reviewers:

1. **Vague hand-waving** (*"Please verify your references and ethics statements"*) with no locators or actionable fixes.
2. **False-positive overreach** (demanding human IRB approval on a pure mathematics paper, accusing authors of plagiarism without external corpus proof, or fabricating journal word limits).

---

## 1. Architecture & Package Contents

| Path | Purpose |
|---|---|
| `SKILL.md` | Agent runtime contract, guardrails, 4-stage CLI workflow, and exception matrix. |
| `scripts/compliance_intake_extract.py` | **Script 1**: Multi-format ingestion (`.pdf`, `.tex`, `.md`, `.txt`, `.xml`/JATS, `.docx`, `.csv`, `.tsv`, `.json`, `.bib`), study-type applicability classifier, PII leak scanner, disclosure extractor, citation/asset/placeholder indexer. |
| `scripts/ethics_norm_audit.py` | **Script 2**: Applicability-gated deterministic compliance auditor across all 6 core compliance directions + draft hygiene, with Stage-2 early checkpointing (`--init-checkpoint`). |
| `scripts/compliance_grounding_verify.py` | **Script 3**: Independent 8-gate strict verifier checking `case_id`, `output_contract`, exact locators, verbatim quotes, anti-defamation rules, applicability guardrails, fabricated approval IDs/URLs, and corpus-disclosure consistency. |
| `resources/ethics_compliance_rubric.json` | Reusable machine-readable COPE / ICMJE / EQUATOR / NSFC compliance rubric, study-domain trigger gates, PII taxonomy, and anti-defamation rules. |
| `resources/compliance_report_template.md` | Reusable report & ready-to-paste declaration template (`[AUTHOR_TO_FILL]` placeholders). |
| `examples/minimal_example.md` | Clearly labeled illustrative end-to-end walkthrough (both non-compliant clinical study and clean pure-theory paper). |
| `GITHUB_URL.txt` | Public GitHub repository link for this Skill package. |

---

## 2. Dependencies & Graceful Acceleration Matrix

- **Baseline requirement**: Python 3.8+ standard library ONLY (`json`, `re`, `csv`, `zipfile`, `xml.etree.ElementTree`, `pathlib`, `argparse`, `subprocess`, `hashlib`). Runs zero-dependency on `.md`, `.txt`, `.tex`, `.docx`, `.xml`/JATS, `.csv`, `.tsv`, `.json`, and `.bib`.
- **Optional PDF / OCR accelerators** (automatically probed in priority order without crashing if absent):

| Backend | Priority | Role | Fallback Behavior if Missing |
|---|---|---|---|
| `pymupdf` (`import pymupdf` / `fitz`) | 1 | Fast native PDF text extraction | Falls through to `pdfplumber` |
| `pdfplumber` | 2 | Layout-aware PDF text extraction | Falls through to `pypdf` |
| `pypdf` / `PyPDF2` | 3 | Pure-Python PDF text extraction | Falls through to `pdftotext` CLI |
| `pdftotext` (Poppler) | 4 | System CLI PDF extractor | Marks PDF `[UNREADABLE_OR_SCANNED]` |
| `pdftoppm` + `tesseract` | OCR | Scanned-page fallback (`<25` chars/page) | Marks page `[UNREADABLE_OR_SCANNED]` in `uncertainty` |

Optional installation:
```bash
pip install pymupdf pypdf pdfplumber
```

---

## 3. Compliance Coverage & Standards Provenance

Every deterministic rule is anchored to widely accepted international and national scholarly standards (without fabricating clause numbers or journal-specific thresholds):

1. **Research Ethics (Applicability-Gated)**:
   - Human subjects: IRB/Ethics Committee approval + protocol ID/exemption, informed consent/waiver (**WMA Declaration of Helsinki**, **ICMJE**, **COPE**).
   - Clinical trials: Prospective registry ID (`NCT`, `ChiCTR`, `ISRCTN`, `ACTRN`, `EudraCT`, `UMIN`, `DRKS`) & **CONSORT** awareness.
   - Animal models: IACUC/animal welfare approval & **ARRIVE 2.0** awareness (explicitly excludes false triggers like *"mouse cursor"* or *"ant colony optimization"*).
   - Biosafety & dual-use: Institutional Biosafety Committee (IBC) & BSL-2/3/4 containment oversight.
2. **Privacy & Data De-identification**:
   - Scans both manuscript prose and tabular data (`.csv`, `.tsv`, `.json` record lists, `.docx` tables) for unredacted emails, phone numbers, SSNs, Chinese Resident IDs, MRNs, patient names, street addresses, and exact DOBs (**ICMJE**, **HIPAA Safe Harbor**, **GDPR** pseudonymization principles).
   - Explicitly separates corresponding author contact blocks from patient/participant PII leaks.
3. **Academic Integrity**:
   - Conflict of interest (COI) & funding disclosures (**ICMJE**, **COPE**, **NSFC Research Integrity Norms**).
   - Automated **COI-vs-Funding contradiction detection** (e.g., declaring *"no competing interests"* while acknowledging commercial/pharma sponsorship).
   - Intra-manuscript exact/near-exact duplicate text block detection (**COPE**).
   - Authorship (**CRediT**) and generative AI usage disclosure inventory.
4. **Copyright, Licensing & Data/Code Reproducibility**:
   - Detects third-party figure/table adaptations (*"adapted from"*, *"reproduced from"*, *"改编自"*) lacking bibliographic attribution or reuse license/permission (**COPE**, **Creative Commons / SPDX**).
   - Flags placeholder URLs (`github.com/user/repo`, `example.com`) and availability claims with zero valid repository URL/DOI.
5. **Citation & Reference Integrity**:
   - Deterministic cross-check of in-text numeric citations `[k]` and LaTeX `\cite{key}` against the Reference list / `.bib` file (catches orphan citations and uncited references).
   - Flags mixed citation styles (numeric + parenthetical author-year) and incomplete reference metadata (missing year/venue).
   - Honestly marks external DOI/PubMed existence `[UNVERIFIED_EXTERNAL_LOOKUP_REQUIRED]` offline.
6. **Target Submission Guidelines & Draft Hygiene**:
   - Parses quantitative limits (`max_words`, `max_abstract_words`, `max_pages`, `max_references`, `max_figures`, `max_tables`), required citation styles, and double-blind anonymization requirements ONLY when supplied in `/input/` guide files or `task.md` (recording guide version/date verbatim).
   - Flags residual draft placeholders (`TODO`, `TBD`, `FIXME`, `[INSERT ...]`, `XXXX`).

---

## 4. Quickstart (Standalone CLI Usage)

```bash
# Stage 1: Intake & multi-format indexing
python3 scripts/compliance_intake_extract.py \
  --input-dir /input \
  --out-index /app/work/compliance_index.json \
  --out-brief /app/work/case_brief.json \
  --rubric resources/ethics_compliance_rubric.json

# Stage 2: Applicability-gated audit + early checkpoint
python3 scripts/ethics_norm_audit.py \
  --index /app/work/compliance_index.json \
  --out-audit /app/work/compliance_audit.json \
  --out-draft-md /app/work/draft_report.md \
  --rubric resources/ethics_compliance_rubric.json \
  --init-checkpoint /app/output/result.json

# Stage 3: Agent synthesizes final /app/output/compliance_report.md,
# /app/output/compliance_findings.json, and /app/output/result.json

# Stage 4: Strict independent grounding & anti-defamation verification
python3 scripts/compliance_grounding_verify.py \
  --index /app/work/compliance_index.json \
  --audit /app/work/compliance_audit.json \
  --report-md /app/output/compliance_report.md \
  --result-json /app/output/result.json \
  --findings-json /app/output/compliance_findings.json \
  --case-json /input/case.json \
  --rubric resources/ethics_compliance_rubric.json \
  --out-verify /app/work/verify_report.json \
  --strict
```

---

## 5. Limitations & Honest Boundaries

- **Offline citation existence**: Without live network access to CrossRef/PubMed/OpenAlex, external reference existence and retraction status remain `[UNVERIFIED_EXTERNAL_LOOKUP_REQUIRED]`.
- **Visual figure forensics**: Binary image files (`.png`, `.jpg`, `.tif`) are inventoried as uninspected binary assets; image splicing or unredacted facial photographs inside figures require visual inspection.
- **Not legal or institutional counsel**: Output reports are structured pre-submission compliance diagnostics and do not replace formal IRB, IACUC, IBC, publisher legal counsel, or university integrity committee rulings.

---

## 6. Reuse & Extension Guide

- **Custom institutional or journal rubrics**: Extend `resources/ethics_compliance_rubric.json` with domain-specific trigger regexes, sponsor lists, or institutional disclosure requirements and pass `--rubric /path/to/custom_rubric.json` to all three scripts.
- **CI / pre-submission hook**: Integrate Scripts 1–3 into a manuscript Git repository to catch unredacted PII in `.csv` files, placeholder GitHub links, `TODO` markers, and missing disclosures before submission.
- **Maintenance**: All scripts use pure Python 3.8+ standard library with UTF-8 LF encoding and deterministic JSON schemas (`schema_version: "1.0.0"`).
