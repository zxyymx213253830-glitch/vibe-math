# Academic Presentation Storyboard & Evidence Package Template

> Reusable template for organizing an academic talk with audience calibration, exact pacing, Assertion-Evidence slides, slide-to-source traceability, and Q&A readiness.

## 1. Talk Brief & Constraints

- **Case ID**: `<case_id>`
- **Talk Title**: `<title>`
- **Talk Goal (Verifiable Outcome)**: `<what the audience should accept, decide, or understand by the end>`
- **Target Audience**: `<audience profile>` (Prior knowledge: `<...>`; Primary scrutiny: `<...>`)
- **Format & Time Budget**: `<preset>` | Main Talk: `<MM:SS>` (`<sec>`s) | Q&A Buffer: `<MM:SS>`
- **Slide Count Budget**: `<main_count>` main slides (constraint: `<min>-<max>`) + `<backup_count>` backup slides
- **Template / Starting Deck**: `<template or starting deck path, or "clean 16:9 default">`
- **Honesty & Scope Boundaries**: Only source-grounded claims are included; unavailable data or figures are marked with `[NOT_REPORTED]` or `[FIGURE_UNAVAILABLE_PLACEHOLDER]`.

---

## 2. Narrative Arc & Content Trade-off Ledger (Kept vs Cut)

### Narrative Strategy
Explain why this sequence (Problem -> Method -> Evidence -> Limitations/Takeaway) fits the target audience instead of mirroring the paper TOC mechanically.

### Trade-off Table (Auditable Selection Decisions)

| Source Item | Decision (`kept_main` / `deferred_backup` / `omitted`) | Rationale (Audience / Time Fit) | Source Locator |
|---|---|---|---|
| `<e.g., Main Table 1 benchmark>` | `kept_main` | Directly proves primary claim within 90s | `paper.pdf:p5` |
| `<e.g., Hyperparameter sensitivity Table 4>` | `deferred_backup` | Valuable for reviewer Q&A but exceeds 12-min cognitive budget | `paper.pdf:p8` |
| `<e.g., Extended 2-page related work>` | `omitted` | Conference peers already know baseline family | `paper.pdf:p2` |

---

## 3. Time-Budget & Pacing Summary

| Slide | Role | Arc Stage | Assertion Title | Allocated (s) | Est. Script (s) | Visual Anchor | Evidence Strength |
|---|---|---|---|---:|---:|---|---|
| `S01` | main | `title` | `<Title>` | 30 | 25 | None | `CONTEXT_FRAMING` |
| `S02` | main | `problem_context` | `<Assertion headline>` | 75 | 70 | `Fig. 1` | `STRONG_DIRECT` |
| **Total (Main)** | — | — | — | **`<sum_s>` / `<budget_s>`** | **`<est_s>`** | — | — |

---

## 4. Slide-by-Slide Storyboard & Speaker Notes

### Slide `S02` — `<Assertion Title: complete takeaway sentence>`
- **Role / Stage**: `main` | `problem_context` | **Layout**: `<Master Layout Name>` | **Time**: `75s`
- **Evidence Strength**: `[STRONG_DIRECT]`
- **On-Slide Key Points** (`<= 5` bullets, `<= 65` EN words / `<= 120` ZH chars):
  - `<Concise point 1>`
  - `<Concise point 2>`
- **Visual Element**: `<Fig. 1 / Table 1 / Diagram>` | Asset: `<path or [FIGURE_UNAVAILABLE_PLACEHOLDER]>` | Locator: `<file:pX>`
- **Speaker Notes** (oral explanation, complementary to bullets):
  > `<Natural spoken delivery explaining intuition, significance, and nuance without reading bullets verbatim.>`
- **Transition Cue**: `<One-sentence bridge to S03>`
- **Source Evidence Mapping**:
  - `<Claim fragment>` -> `<file:pX:LY>` (`<exact source metric/quote>`)
- **Linked Q&A**: `Q01`

---

## 5. Anticipated Q&A & Backup Slide Bank

| Q&A ID | Category | Anticipated Question | Grounded Concise Answer | Evidence Strength | Linked Slides | Source Locators | Boundary / Caveat |
|---|---|---|---|---|---|---|---|
| `Q01` | `mechanism` | `<Question>` | `<Concise consistent answer>` | `STRONG_DIRECT` | `S04, B01` | `paper.pdf:p4` | `<Explicit scope limit or [NOT_REPORTED]>` |
| `Q02` | `data_statistics` | `<Question>` | `<Concise consistent answer>` | `MODERATE_CONDITIONAL` | `S06, B02` | `paper.pdf:p6` | `<Variance / dataset scope>` |
| `Q03` | `baselines_controls` | `<Question>` | `<Concise consistent answer>` | `STRONG_DIRECT` | `S07, B02` | `paper.pdf:p6` | `<Compute parity note>` |
| `Q04` | `limitations_scope` | `<Question>` | `<Concise consistent answer>` | `MODERATE_CONDITIONAL` | `S09, B03` | `paper.pdf:p9` | `<Known failure mode>` |

---

## 6. Rendering, Template & Version Audit Record

- **Source Files & Checksums**: `<list>`
- **Editable Deck**: `<presentation.pptx>` (Template/Starting Deck preserved: `<yes/no>`)
- **Fonts Checked (`fc-list`)**: `<template fonts vs installed fonts; substitutions logged>`
- **Rendered Previews**: `<slide_previews.pdf>`, `<slide_previews.png>`, `<previews/slide_preview-*.png>`
- **Change Records**: `<slide-level edit log if adapting a starting deck>`
- **Verification Status**: `<PASS / PARTIAL / FAIL from slides_grounding_verify.py>`
