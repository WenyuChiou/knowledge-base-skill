# AI research skills index

research-hub ships a small set of skills that an AI assistant can load to
operate a research workspace. This page is the directory: which skill to
use when, what it reads, what it writes, and what it deliberately doesn't
cover.

## Stages of a research project

| Stage | What it is | Owner | Skill(s) |
|---|---|---|---|
| **0. Coordinate + resume** | Persist stage, provenance, gates, and next action | shared | `research-workflow-orchestrator` |
| 1. Discover sources | Find papers / data | research-hub | `research-hub`, `literature-triage-matrix` |
| 2. Ingest + tag | Pull into Zotero / Obsidian | research-hub | `research-hub`, `zotero-library-curator` |
| **2.5. Decide the topic** | 3-gate go/no-go on a candidate topic; produces a decision dossier | shared | `gap-to-topic` (emits `.gaps.yml` for the chosen candidate — read by Stage 3a in plugin v0.3.12+) |
| **3a. Frame the problem** | Sharpen RQ; design study | **YOU** (creative) | `research-design-helper` (Socratic guide; pre-fills segments 1 + 5 from `gap-to-topic`'s `.gaps.yml` if present, v0.3.12+) |
| **3b. Plan artifacts** | Manifest + experiment matrix | mechanical | `research-context-compressor`, `research-project-orienter` |
| 4. Design & build the model | Implement | YOU + research-hub | `research-analysis-verifier` (`DATA` & `STATS` sanity checks) |
| 5. Run experiments | Execute | YOU + research-hub | `research-analysis-verifier` (`RUNS` & `STATS` provenance gates) |
| 6. Synthesize | Brief / claims | research-hub | `research-analysis-verifier`, `paper-memory-builder`, `notebooklm-brief-verifier` |
| 7. Write & revise | Manuscript | external skill | `academic-writing-skills` |
| 8. Submission ops | Cover letter, response | mixed | external |

> **Stage 3a is intentionally human work.** AI skills cannot invent your
> research question — `research-context-compressor` will leave
> `research_question:` empty and add the gap to `.research/open_questions.md`
> rather than guess. The `research-design-helper` skill (v0.68) guides you
> through 5 Socratic segments to sharpen the question yourself; it does not
> write the answer for you.

## Cross-cutting tools (used at every stage)

These four skills are NOT stage-bound. They route work by **task character**
(token-heavy / long-context / CJK / mechanical bulk), not by pipeline
position:

- `research-workflow-orchestrator` — resumes the eight-stage workflow,
  automates read-only/reversible work, and pauses at consequential human gates.
- `research-hub-multi-ai` — when to keep work in the primary AI vs hand
  bounded mechanical work to Codex or Antigravity.
- `codex-delegate` (external skill) — Codex CLI handoff when Claude
  would otherwise spend many turns on mechanical scaffolding.
- `antigravity-delegate` (external skill) — verified cheap lane for narrowly
  scoped mechanical work only; never long-context/CJK semantics or review.

Examples per stage where delegation matters:

- **Stage 1**: the primary model reviews a long systematic review; a delegate
  may only perform bounded preprocessing.
- **Stage 2**: Codex batch-rewrites frontmatter on 100 cluster notes.
- **Stage 3a**: keep in primary AI (creative thinking, low token cost).
- **Stage 6**: primary model drafts semantic synthesis; a leaf may format an
  already-approved table.
- **Stage 8**: primary model writes the cover letter; Codex can scaffold the
  reviewer-response table.

The `research-hub-multi-ai` SKILL.md lists the routing rules.

## When to use which skill

| Situation | Skill | Effort |
|---|---|---|
| Run or resume the full workflow with explicit human gates | `research-workflow-orchestrator` | continuous |
| New repo, AI asked to "understand this project" | `research-context-compressor` then `research-project-orienter` | one-time setup |
| Project already has `.research/` manifests, just need orientation | `research-project-orienter` | seconds |
| Comparing 5–30 papers for a literature review | `literature-triage-matrix` | minutes |
| Preparing a manuscript for AI-assisted writing/revision | `paper-memory-builder` | minutes |
| Checking Stage 4–6 data splits, statistical bounds, run provenance & figures | `research-analysis-verifier` | seconds |
| Just downloaded a NotebookLM brief, want to verify it | `notebooklm-brief-verifier` | minutes |
| Want a Zotero audit / dedupe / tag hygiene plan (no writes) | `zotero-library-curator` | minutes |
| Deciding whether a research gap is worth pursuing (open / a contribution / feasible) | `gap-to-topic` | one session |
| Starting a new study, want to sharpen the RQ + design before coding | `research-design-helper` | one session |
| General research workflow (search → ingest → organize) | `research-hub` (the original CLI-operating skill) | continuous |
| Multi-agent handoff for bounded research artifacts | `research-hub-multi-ai` | as needed |

## All packaged skills

### `research-hub`
The CLI-operating skill — drives `research-hub auto`, `import-folder`,
`zotero backfill`, `notebooklm bundle/upload/generate/download`, `dashboard`,
and maintenance commands. **Reads**: user intent + Zotero/Obsidian/NotebookLM
state. **Writes**: through the CLI; no direct file output.

Trigger phrases: "find papers about X", "ingest this folder", "build a
notebook for cluster X", "show me the dashboard".

### `research-hub-multi-ai`
Multi-agent delegation playbook. Routes bounded mechanical tasks to Codex or
Antigravity while keeping long-context, CJK, judgment, and review work with the
primary model. **Reads**: tool health and task scope. **Writes**:
`.coord/multi_ai_plan.md` plus bounded briefs.

Trigger phrases: "coordinate multiple delegates", "this is a parallel task",
"who should write this section?".

### `research-workflow-orchestrator` (plugin v0.5.0)
Resumable controller for `orient`, `scope`, `discover`, `synthesize`, `design`,
`execute`, `write`, and `release`. It records artifact hashes and scoped human
decisions in `.research/workflow_state.yml`; read-only and reversible work can
continue automatically, while external writes, costly experiments, semantic
changes, and release require explicit approval.

**Reads**: `.research/` manifests, current workflow state, tool capabilities,
and stage evidence. **Writes**: workflow state and only the artifacts already
authorized for the current stage.

Trigger phrases: "run the whole research workflow", "resume this research
project", "automate it but keep me in the loop".

### `research-context-compressor` (v0.66)
Inspects the repository and produces `.research/project_manifest.yml`,
`.research/experiment_matrix.yml`, `.research/data_dictionary.yml`. Future
sessions read these instead of rescanning the repo.

**Reads**: README, top-level docs, scripts, notebooks, data dirs.
**Writes**: `.research/*.yml` and an entry in `.research/run_log.md`.

Trigger phrases: "compress this project context for future agents",
"create a research manifest", "save the project context".

See: [research-workspace-manifest.md](research-workspace-manifest.md) for
the full schema.

### `research-project-orienter` (v0.66)
Reads the `.research/` manifests and produces a single orientation memo:
research question, datasets, current stage, key entrypoints, open
questions, where the live work is happening.

**Reads**: `.research/project_manifest.yml` and siblings.
**Writes**: nothing by default; the orientation memo lives in the
conversation.

Trigger phrases: "orient me in this project", "what is this repo about",
"build a context map for this paper".

### `literature-triage-matrix` (v0.66)
Turns a list of papers (Zotero collection, Obsidian cluster, manual list)
into a comparison matrix instead of generic per-paper summaries. Output is
a Markdown table at `.research/literature_matrix.md`.

**Reads**: Zotero metadata via local API or web API; Obsidian paper notes
under `raw/<cluster>/`; research-hub cluster manifests; NotebookLM
downloaded briefs if present.
**Writes**: `.research/literature_matrix.md`.

Trigger phrases: "make a literature matrix", "compare these papers by
method/data/limitations", "help me decide which papers are central".

### `paper-memory-builder` (v0.66)
Bridge between research-hub and `academic-writing-skills`. Reads the
manuscript (or Obsidian paper folder) plus relevant figures and
emits structured `.paper/claims.yml` and `.paper/figures.yml` so the
writing skill can do its work without re-reading the whole paper.

**Reads**: manuscript files; figure files; existing Obsidian notes about
the paper.
**Writes**: `.paper/claims.yml`, `.paper/figures.yml`.

Trigger phrases: "build paper memory for this manuscript", "extract the
claims and supporting evidence", "prepare this paper for AI-assisted
writing".

### `notebooklm-brief-verifier` (v0.66)
After `research-hub notebooklm download` produces a brief, this skill
verifies the brief faithfully reflects the source bundle research-hub
uploaded. Catches missed sources and unsupported claims.

**Reads**: `research-hub` bundle manifest, downloaded NotebookLM brief,
underlying source files only when needed for spot-checks.
**Writes**: nothing on disk; returns a structured report in the conversation
listing source coverage, missing sources, unsupported claims, contradictions,
and recommended follow-up prompts.

Trigger phrases: "verify this NotebookLM brief", "does the brief miss
anything", "compare the downloaded notes to the cluster papers".

### `research-design-helper` (v0.68)
Stage 3a / front-of-Stage 4 helper. Domain-agnostic Socratic guide that
walks the user through 5 segments — research question sharpening,
expected mechanism, identifiability check, validation plan, risk
register — and saves the result to `.research/design_brief.md`.

Does NOT invent the research question or model design; like
`research-context-compressor`, it leaves blanks rather than guess.

**Reads**: `.research/project_manifest.yml`, optional
`.research/topic_dossier.gaps.yml` (Stage 2 handoff, v0.3.12+ — pre-fills
segments 1 and 5 from the chosen `gaps[]` entry + `open_questions[]`),
optional `design_brief.md` (refresh mode), optional `literature_matrix.md`
(for prior-art context during identifiability discussion).
**Writes**: `.research/design_brief.md`.

Trigger phrases: "frame this research question", "design my study",
"help me think through what model to build", "sharpen my hypothesis",
"walk me through the design".

### `gap-to-topic` (v0.3.11)
Sits between Stage 2 and Stage 3a. Turns a research area into a go/no-go
decision dossier for 1–N candidate thesis/proposal topics — a 3-gate
verdict (is the gap **open**? is it a **contribution**? is it
**feasible**?) with the evidence laid out so the researcher can verify
it. Deliberately stops short of "is it worth doing" — that call is
handed back to the researcher + advisor.

**Reads**: user intent (Socratic §0), `research-hub search --adversarial
--screen --json` results (§1), `.research/literature_matrix.md` (§1
step 2 output), optional `.paper/claims.yml` for cross-link.
**Writes**: `.research/topic_dossier.md` + `.docx` (research-grade
Word memo via `scripts/dossier_to_docx.js`, v0.3.10+),
`.research/topic_dossier.bib`, `.research/topic_dossier.gaps.yml`,
`.research/literature_matrix.md`.

**Handoff to Stage 3a (plugin v0.3.12+)**: `.gaps.yml` is the
machine-readable contract that `research-design-helper` reads to
pre-fill its Socratic dialog — chosen candidate's `statement` →
segment 1 RQ; `open_questions[]` → segment 5 risks. Candidate
selection is verdict-aware (filters `gaps[]` to
`verdict in {conditional-go, go}`). The schema (with the forward-compat
`downstream_consumer: research-design-helper` top-level key) is
documented in `references/dossier-template.md` Schema reference
section. Provenance flows forward: `design_brief.md` frontmatter
gets `source: topic_dossier.gaps.yml#<gap-id>` + a `gap_verdict`
snapshot.

Trigger phrases: "is this research gap worth pursuing", "help me pick
a thesis topic", "is this idea already taken", "find me a defensible
research gap", "vet this research idea before I commit".

### `zotero-library-curator` (v0.67)
Sits one layer above the standalone `zotero-skills` skill. Reads the
Zotero library, runs **audit + hygiene** checks (duplicate DOIs, items
missing required tags, cluster/collection mismatches, tag near-duplicates,
collection bloat), and emits a **preview-only plan**. For any actual
create/update/delete, it defers to `zotero-skills` or
`research-hub zotero backfill`.

**Reads**: research-hub cluster registry, Zotero library state via local
API, dedup index. **Writes**: nothing on disk by default; can save report
to `.research_hub/curator-<ts>.md` on request.

Trigger phrases: "audit my Zotero library", "find duplicate DOIs",
"propose a tag hygiene cleanup plan", "Zotero cleanup preview".

### `research-analysis-verifier` (plugin v0.5.54)
Deterministic Stage 4–6 gatekeeper before manuscript claims are extracted. Runs `research-hub context check-analysis` across four empirical gates (`DATA`, `STATS`, `RUNS`, `FIGURES`), applies domain checklists from `references/domain-packs.md`, and stops leakage, impossible bounds, orphan figures, or missing provenance early.

**Reads**: `.research/data_dictionary.yml`, `.research/experiment_matrix.yml`, `.research/runs/*.json`, `data/`, `results/`, `.paper/claims.yml`, `.paper/figures.yml`.
**Writes**: read-only by default (optional `.research/analysis_audit.json` via `--write-report`).

Trigger phrases: "verify my experiments", "check for split leakage", "audit data and stats before writing", "validate results and figures".

## What these skills deliberately don't cover

The boundary is important enough to repeat from the brief
(`docs/research-hub-research-skills-brief.md`):

- **Domain-specific model governance, audit traces, or coupling contracts** —
  those live in the model repositories, not in the public research-hub skill
  pack.
- **Manuscript editing without research-workspace context** — handled by
  the standalone `academic-writing-skills` skill.
- **Full Zotero CRUD** — handled by the standalone `zotero-skills` repo.
  research-hub's Zotero integration is the lightweight, pipeline-aware
  half (tags, notes, collection sync); deep CRUD (item-level edit, batch
  rename, tag merge) belongs elsewhere.

## Installation

All packaged skills install together:

```bash
research-hub install --platform claude-code
research-hub install --platform cursor
research-hub install --platform codex
research-hub install --platform gemini
```

Each platform gets every skill under its respective skills directory
(`~/.claude/skills/<name>/SKILL.md`, `~/.cursor/skills/<name>/SKILL.md`,
etc). `research-hub install --list` shows install status per platform.
For Hermes, OpenClaw, or other hosts without a verified installer target,
copy the relevant `skills/<name>/` directory manually or inline the
`SKILL.md` text into the host's rules/instructions. Use MCP/REST for the
actual tool calls.

## Combinations that work well

- **Cold start a new repo** — load `research-context-compressor`, then
  `research-project-orienter` in the same session. Compressor writes
  manifests, orienter immediately reads them and gives a memo.
- **Literature review** — load `research-context-compressor` first so
  the project knows its own scope, then `literature-triage-matrix` to
  pull in candidate papers and produce the matrix.
- **Pre-submission check** — load `paper-memory-builder` to extract
  claims, then call `academic-writing-skills` to do the audit / banned
  word / mechanism-for-every-result checks.
- **Post-NLM-run sanity check** — after `research-hub notebooklm
  generate brief && download brief`, load `notebooklm-brief-verifier`
  to confirm coverage before sharing the brief with collaborators.

## Versioning

These skills are versioned alongside the research-hub package.

- v0.66: `research-context-compressor`, `research-project-orienter`,
  `literature-triage-matrix`, `paper-memory-builder`,
  `notebooklm-brief-verifier`.
- v0.67: `zotero-library-curator` (audit layer above the standalone
  `zotero-skills` CRUD skill).
- v0.68: `research-design-helper` (Stage 3a Socratic design guide).
