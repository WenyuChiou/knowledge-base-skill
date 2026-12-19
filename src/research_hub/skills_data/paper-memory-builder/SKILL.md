---
name: paper-memory-builder
description: Convert a paper draft + figures + Zotero metadata into reusable .paper/claims.yml and .paper/figures.yml files so the academic-writing-skills skill can do writing, revision, and audit passes without re-reading the manuscript every time. Use when the user asks to "build paper memory", "extract claims from this manuscript", "extract claims, supporting evidence, and figure key numbers", or "prepare this paper for AI-assisted writing". NOT for summarizing cited papers in a literature cluster — that's `paper-summarize`. This skill is for the user's own manuscript draft only.
---

# paper-memory-builder

Bridge between research-hub and `academic-writing-skills`. Reads a
manuscript draft (Word, LaTeX, Markdown, Obsidian paper folder) plus the
figures it references, and writes structured `.paper/claims.yml` +
`.paper/figures.yml` so the writing skill can reason about the paper
without parsing the manuscript on every call.

This skill **does not edit the manuscript itself**. That's the writing
skill's job. We just produce the memory layer it consumes.

## When to use

Trigger phrases:

- "Build paper memory for this manuscript."
- "Extract claims, figures, and evidence from this paper folder."
- "Prepare reusable memory for writing and revision."
- "I'm starting a rebuttal — give me the claims layer first."
- "Verify and categorize citations in this manuscript, enrich gaps, and sync to Zotero/Obsidian."

Not for:

- Writing the rebuttal itself — `academic-writing-skills`.
- Building the orientation memo — `research-project-orienter`.
- Comparing papers — `literature-triage-matrix`.
- Verifying a NotebookLM brief — `notebooklm-brief-verifier`.

## Inputs

In priority order:

1. **`.paper/` existing files** — if `claims.yml` already exists, parse
   it; this run should refresh, not replace human edits.
2. **The manuscript file** — usually one of:
   - `paper/manuscript.docx` / `manuscript.tex` / `manuscript.md`
   - Obsidian paper note under `raw/<paper-cluster>/manuscript.md`
   - Word/LaTeX in a sibling repo specified by the user
3. **Figure files** under `figures/` or `outputs/figures/` — read
   filenames + captions; don't OCR images.
4. **`.research/project_manifest.yml`** — for project context (research
   question, datasets, current_stage). Use to anchor claims in the
   project's overall question.
5. **`.research/literature_matrix.md`** — for citation key lookup if the
   manuscript references "Smith 2024" but you need to disambiguate.

### Scanning the paper repo for evidence artifacts (v0.3.16+)

Beyond the manuscript + figures, real research repos typically contain
sibling artifacts that populate `claims[].evidence_artifacts` for
non-figure evidence. When scanning, look for:

- **Simulation / experiment outputs** — `*.csv`, `*.parquet`, `*.npz`,
  `*.h5`, `*.json` log files under `outputs/`, `results/`, or
  repo-root sibling dirs. Common patterns: `<experiment_id>_log.csv`,
  `run_log.csv`, `adaptation_log.csv`. These back claims like
  *"χ²=891, p<0.0001 across 50 runs"* (the chi-squared output came from
  the per-agent decision log, not from a figure).
- **Analysis scripts** — `*.py`, `*.R`, `*.jl`, `*.ipynb` files that
  produce evidence numbers. The script itself is rarely the evidence
  artifact, but its OUTPUT path is. Trace the script → output pairing
  if the manuscript cites a number computed by a script.
- **Drawio / SVG framework diagrams** — `*.drawio`, `*.svg` sources for
  conceptual figures (e.g. framework architecture, decision-flow
  diagrams). These often back claim text like *"Figure 1 shows the
  module architecture"* even when the embedded image in the .docx is
  rendered from the drawio source.
- **Reviewer-response artifacts** — `Review Response-YYYYMMDD.docx`
  files (operator-side response prep). Not consumed by
  `paper-memory-builder` directly but listed here as a typical sibling
  artifact; `academic-writing-skills` reviewer-response workflow uses
  these.

Populate `claims[].evidence_artifacts` with **repo-relative artifact PATHs** (files under the paper repo root) and `claims[].manuscript_anchors` with non-filesystem section/passage locators (like `"Result section §4.2"`). Also record `evidence_type` (`run_receipt`, `dataset_output`, `source_passage`, `formal_proof`, `qualitative_coding`, or `conceptual_mapping`), `run_ids`, `execution_status`, and `scientific_outcome` where applicable so null or falsified findings stay cleanly separated from editorial `rejected` drops:

```yaml
- id: C8
  text: "Chi-squared test on coping-appraisal keywords yields χ²=891, p<0.0001..."
  evidence_type: "dataset_output"
  execution_status: "completed"
  scientific_outcome: "supporting"
  evidence_artifacts:
    - "outputs/llm-abm_decision_log.csv"        # raw per-agent text used in chi-sq
    - "scripts/analyze_appraisal_keywords.py"   # script that ran the test
  manuscript_anchors:
    - "Result section §4.2 (chi-squared paragraph)"
  figure_or_table: ["TabS5"]
  status: draft
```

This makes the audit trail traceable end-to-end: claim → manuscript
sentence → figure/table reference → underlying data file → analysis
code. Cross-plugin consumers like `academic-writing-skills` (claim-
evidence audit) can then verify the chain is intact before accepting
the claim as supported.

## Outputs

Write to the project's single `.paper/` authority:

- **Single-project workspace (or explicitly designated root `.paper/`):** `<project-root>/.paper/` (when `.research/projects/<id>/project.json` sets `"paper_dir_scope": "root"`, or when only a single project exists and root `.paper/` is the sole authority).
- **Multi-project workspace (`.research/projects/<id>/`):** `<project-root>/.research/projects/<id>/.paper/` is the canonical `.paper/` authority for project `<id>`. Do not maintain parallel `.paper/` files at both workspace root and `.research/projects/<id>/.paper/` unless `project.json` explicitly sets `paper_dir_scope` (`"project"`, `"root"`, or `"none"`).

Inside the authoritative `.paper/` directory, write:

- `claims.yml` — every paper-level claim, with evidence pointers + status. Schema: `references/yaml-schemas.md`.
- `figures.yml` — every figure inventory, with key numbers + supported claims. Schema: `references/yaml-schemas.md`.
- `revision_history.yml` — append-only log of revision rounds. Schema + append-vs-overwrite rules: `references/revision_history_schema.md`.
- `citation_audit.yml`, `citation_audit.md`, `manuscript_citations.bib` — optional categorized citation verification report & bibliography written by `context verify-citations --write-local`. Schema: `references/citation_audit.schema.json`.

Do **not** touch `journal_format.md`, `reviewer_comments.md`, or `style_overrides.md` — those belong to `academic-writing-skills`.

## Manuscript Citation Verification & Sync (4-Step Workflow)

Run the interactive citation audit via `research-hub context verify-citations` / `context sync-citations` (or MCP `verify_manuscript_citations` / `sync_manuscript_citations`). It operates cleanly across **4 environment modes**: **standalone `.paper/` only** (`--zotero off --obsidian off`. The environment flag `RESEARCH_HUB_NO_ZOTERO=1` disables Zotero alone.), **Obsidian-only** (`--obsidian-vault` or project `raw/`/`.obsidian/`, no global vault fallback), **Zotero-only** (`--zotero auto|require`), and **Zotero + Obsidian full stack**.

For a first check, use MCP `verify_manuscript_citations(view="summary")` when supported or the local CLI without `--json`. For a manuscript-only request use `--inputs-only` or `inputs_only=True` and supply the requested files explicitly. Without this option, both connector modes set to `off` still permit automatic bibliography and project source reads. Report the most consequential issue, its occurrence ID, coverage and one next action in the researcher's language. Keep the full audit available locally. Use `view="full"` only when manuscript passages and paths may be shared with this host. A summary limits returned data, not what the selected backends read.

Every in-text citation is tagged with one of **6 categories** (`background_framing`, `theory_mechanism`, `methodology_model`, `data_benchmark`, `empirical_comparison`, `limitation_counterevidence`) and **`cited_aspect`** (*which specific part/claim of the cited paper is referenced here*):

1. **Read-only scan (`context verify-citations`):** extracts `.md`/`.txt`/`.tex`/`.docx` citations + `.bib`/References, checks `cited_not_in_references` & `uncited_references`, and matches local Zotero/Obsidian/workspace sources.
2. **Deep-search enrichment (`--enrich-from <path> --write-local`):** Use authorized local sources or scholarly search for `assessments` and `candidate_additions`. A supplied quote that differs from available text downgrades `"supported"` → `"nuance_needed"`. Missing text leaves that quote unverified. Check the original before treating a match in a note as evidence. The command writes `.paper/citation_audit.yml`, `.paper/citation_audit.md`, and `.paper/manuscript_citations.bib`.
3. **Single human-approval checkpoint (`context sync-citations --dry-run`):** preview verified/flagged citations, proposed `candidate_additions` (`--approve-candidates`), planned writes, and `zotero_backup_reminder` (`zotero.sqlite` + `storage/`) — stop and wait for approval before `--apply`.
4. **Fail-closed clean sync (`--apply` / `--clean`):** requires verified DOI/arXiv ID for new items (`quarantined_items` blocks unverified entries) and idempotently updates Zotero (`Manuscripts/<slug>`, `rh:*` tags, single owned `research-hub:citation-audit:<slug>:v1` child note + `zotero://open-pdf/...`) and/or Obsidian (`manuscripts/<slug>/00_citation_map.md`, `citations.base`, `raw/` managed blocks with stale cleanup).

See `references/citation-verification-and-sync.md` for full flags, JSON packet shape, and `--clean` reversibility.

## Token-saving behavior

- Read manuscript ONCE per session, extract claims + figures, then
  reference `.paper/*.yml` in subsequent writing turns.
- Pass-through claim text exactly as in the manuscript; do not rephrase.
  The writing skill will polish later.
- For figures, read just the caption + filename; don't OCR or describe
  visual content.
- After running, hand off cleanly: tell the user "claims.yml and
  figures.yml ready. Load `academic-writing-skills` next for any
  writing/revision/audit pass."

## Output format for the user

```
[paper-memory-builder]
  Read manuscript: paper/manuscript.docx (8 pages, 12 figures)
  Wrote: .paper/claims.yml (9 claims; 2 marked at risk)
  Wrote: .paper/figures.yml (12 figures; 8 mapped to claims, 4 are context)
  Suggested next: load academic-writing-skills for revision/audit passes.
```

## What NOT to do

- Don't edit the manuscript file. Read-only.
- Don't paraphrase claim text. Copy exactly from the manuscript.
- Don't fabricate figures or claims that aren't in the source.
- Don't emit an unsupported claim as `status: draft` (never self-anchor an
  unbacked claim to its own sentence/section) — see the anti-leakage rule below.
- Don't write to `.paper/journal_format.md`, `reviewer_comments.md`, or
  `style_overrides.md`. Those are owned by `academic-writing-skills`.
- Don't write to `.research/` — that's the workspace layer, not the
  paper layer.
- Don't extract claims from cited works — only from THIS paper.

## Anti-leakage rule (binding contract)

> - **Empirical claims** (`dataset_output` / `run_receipt`, or any experimental/quantitative assertion) with empty or absent `evidence_artifacts` MUST use `status: gap` plus a non-empty `gap_reason` — **never** `status: draft` or `status: supported` (never use `manuscript_anchors` like `"Introduction §1"` to self-anchor an unbacked empirical claim; `sentence_in_manuscript` records where a claim is stated, whereas `manuscript_anchors` is strictly for evidence-bearing passages).
> - **Non-empirical claims** (`evidence_type` in `source_passage | formal_proof | qualitative_coding | conceptual_mapping`, including untyped `status: draft` non-empirical claims) may omit `evidence_artifacts` (or use `[]`) only when `manuscript_anchors` (`minItems: 1`) points to the supporting passage, proof, coding excerpt, or conceptual mapping.
> - **`status: supported`** always requires explicit `evidence_type` plus verifiable `evidence_artifacts` (or typed `manuscript_anchors` for those four non-empirical types; `evidence_type: run_receipt` requires a valid run receipt).
> - **Editorially removed claims** use `status: rejected` and may omit evidence or use `[]`, without `gap_reason`.

This contract prevents unsupported claims from leaking into the downstream
writing/audit pipeline as evidenced prose:

- **Unbacked empirical claim** (e.g., intro claim with no matching experiment/artifact output) → `status: gap` with a non-empty `gap_reason` (surfaced downstream as `[MATERIAL GAP]`).
- **Provisional claim** (empirical claim with `evidence_artifacts`, or non-empirical claim with evidence-bearing `manuscript_anchors`, whose support is not yet confirmed) → `status: draft`; record caveats in `risk:` rather than stripping evidence/anchors.
- **Removed claim** (editorial removal, not scientific contradiction) → keep its ID and row as `status: rejected` for the audit trail; record the removal reason in revision history and do not resurrect it on extraction refresh.

Preserve existing IDs and unknown fields when refreshing memory. Evidence
pointers alone do not establish scientific support or trigger promotion; a
`gap` may retain pointers but still requires `gap_reason`. Surface contrary
evidence for human assessment, not automatic rejection. On validation
failure, report diagnostics and leave the original file unchanged; do not
coerce statuses (including invalid `dropped`) or renumber claims.

The structural rules are enforced by `research-hub-check-claims` (and `check_claims_schema.py` in a source checkout) against
the JSON Schema at `references/claims.schema.json`. Run the validator
manually after editing `.paper/claims.yml` by hand:

```bash
research-hub-check-claims --strict <path-to-claims.yml>
```

## See also

- `references/yaml-schemas.md` — `.paper/claims.yml` and `.paper/figures.yml` schemas
- `references/revision_history_schema.md` — `.paper/revision_history.yml` schema + append-only audit-trail rules
- `references/citation-verification-and-sync.md` — 4-step manuscript citation verification, deep-search enrichment & Zotero/Obsidian sync
- `references/citation_audit.schema.json` — JSON Schema (Draft 2020-12) for `.paper/citation_audit.yml`
