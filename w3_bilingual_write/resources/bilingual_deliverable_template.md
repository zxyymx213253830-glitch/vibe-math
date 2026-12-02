# Bilingual Scholarly Manuscript & Traceability Package

> **Template Notice**: Reusable output layout for `w3_bilingual_write` (学术翻译与双语写作).
> Replace bracketed metadata with actual case values produced by `bilingual_align_audit.py`.

## 1. Document Metadata & Run Status

| Field | Value |
|---|---|
| `case_id` | `{{CASE_ID}}` |
| Direction / Mode | `{{DIRECTION}}` / `{{TASK_MODE}}` |
| Target Discipline & Register | `{{DISCIPLINE}}` — Publication-grade scholarly prose |
| Coverage | `{{TRANSLATED_UNITS}}` / `{{TOTAL_UNITS}}` units (`{{COVERAGE_PCT}}%`) |
| Verification Status | `{{VERIFY_STATUS}}` |

---

## 2. Locked Terminology Table (术语锁定表)

| Term ID | Source Term | Locked Target Term | Acronym | Discipline / Disambiguation Note | First Locator | Status |
|---|---|---|---|---|---|---|
| `T001` | {{SRC_TERM}} | {{TGT_TERM}} | {{ACRONYM}} | {{NOTE}} | `P001` | `locked` |

---

## 3. Bilingual Aligned Manuscript (句段级双语对照稿)

### Unit `P001` (`{{SECTION}}` | `{{ROLE}}` | Alignment: `1:1`)

- **Source** (`{{SOURCE_FILE}}:L{{LINE_RANGE}}`):
  > {{SOURCE_TEXT}}
- **Target**:
  > {{TARGET_TEXT}}
- **Locked Terms Applied**: `{{TERMS_USED}}`
- **Structural Adaptation & Fidelity Note**: `{{ADAPTATION_NOTE}}`

---

## 4. Structural Adaptation & Edit Rationale Log (改写与边界保留记录)

| Unit ID | Operation | Rationale | Epistemic / Factual Impact |
|---|---|---|---|
| `P001` | `{{OPERATION}}` | `{{RATIONALE}}` | `preserved` |

---

## 5. Uncertainty, Glossary Conflicts & Author Confirmation Queue (人工确认清单)

| Severity | Marker | Unit / Term ID | Description | Suggested Action |
|---|---|---|---|---|
| `warning` | `[NEEDS_AUTHOR_CONFIRMATION]` | `{{LOCATOR}}` | `{{DETAIL}}` | `{{ACTION}}` |
