# Manuscript Citation Verification, Deep-Search Enrichment & Zotero/Obsidian Sync

Detailed protocol for the **4-step Interactive Manuscript Citation Verification & Sync** workflow powered by `research-hub context verify-citations` / `context sync-citations` (CLI) and `verify_manuscript_citations` / `sync_manuscript_citations` (MCP).

---

## 1. Four Environment Modes & Strict Vault Isolation

The workflow adapts gracefully to whatever backends the user has configured — never forcing Zotero or Obsidian on a local-only project:

| Mode | Flags / Environment | Outputs Written |
|---|---|---|
| **1. Standalone `.paper/` only** | `--zotero off --obsidian off` (or `RESEARCH_HUB_NO_ZOTERO=1` in a non-vault repo) | `.paper/citation_audit.yml`, `.paper/citation_audit.md`, `.paper/manuscript_citations.bib` |
| **2. Obsidian-only** | `--obsidian-vault <path>` (or repo with `raw/` or `.obsidian/`), Zotero `off` / unconfigured | `.paper/*` + `<vault_root>/manuscripts/<slug>/00_citation_map.md`, `citations.base`, idempotent `raw/` usage blocks |
| **3. Zotero-only** | `--zotero auto|require`, `--obsidian off` (or no vault) | `.paper/*` + Zotero `Manuscripts/<slug>` collection, `rh:*` tags, single owned child note `research-hub:citation-audit:<slug>:v1` |
| **4. Zotero + Obsidian full stack** | `--zotero auto|require --obsidian auto|require` | All `.paper/`, Obsidian, and Zotero artifacts synchronized cleanly and idempotently |

**Isolation & degradation guarantees:**
- Passing `--zotero off` or setting `RESEARCH_HUB_NO_ZOTERO=1` disables Zotero cleanly (`reason="disabled"`).
- Under `--zotero auto`, missing Zotero credentials degrade gracefully (`available=False, reason="not_configured"`); use `--zotero require` only when Zotero must be present.
- **Strict Obsidian isolation:** for a standalone `--project` directory, the engine **never** falls back to a global `HubConfig` vault. Obsidian activates only when `--obsidian-vault <path>` is explicitly supplied (validated for symlink containment) or when `(project_root / "raw").is_dir()` / `(project_root / ".obsidian").is_dir()` exists.

---

## 2. Six Citation Categories & `cited_aspect`

Every in-text citation occurrence is classified into one of **6 functional categories** and annotated with **`cited_aspect`** — a concise statement of **which specific part or claim of the cited paper is referenced here**:

| Category | Role in Manuscript | Example `cited_aspect` |
|---|---|---|
| `background_framing` | Problem motivation, field prevalence, policy/domain context | `"Global urban flood exposure projection (+42% by 2050) in Introduction §1"` |
| `theory_mechanism` | Conceptual framework, causal mechanism, behavioral/physical theory | `"Protection Motivation Theory coping-appraisal threshold in §2.1"` |
| `methodology_model` | Algorithm, architecture, estimator, simulation equation, protocol | `"GraphSAGE inductive neighbor-aggregation operator (Eq. 3)"` |
| `data_benchmark` | Dataset, corpus, benchmark suite, gauge network, ground-truth labels | `"CAMELS-US 671-basin daily streamflow benchmark split"` |
| `empirical_comparison` | Quantitative baseline, prior effect size, ablation/performance comparison | `"Reported 0.78 F1 baseline on noisy clinical notes (Table 2)"` |
| `limitation_counterevidence` | Caveat, boundary condition, negative result, contradicting finding | `"Demonstrates calibration drift when training window < 10 years"` |

---

## 3. The 4-Step Interactive Workflow

### Step 1: Read-Only Manuscript Scan & Local Grounding

Start with a local summary. For a single manuscript, name each authorized input.
Add `--bib <file>` if the researcher also supplied a separate bibliography.

```bash
research-hub context verify-citations \
  --project . \
  --manuscript paper/manuscript.docx \
  --inputs-only --zotero off --obsidian off
# Or MCP
# verify_manuscript_citations(project_root=".", manuscript="paper/manuscript.docx",
#     inputs_only=True, zotero_mode="off", obsidian_mode="off", view="summary")
```

Use `--inputs-only` for the same scope on subsequent checks. It excludes automatic
bibliographies, referenced LaTeX bibliographies, `sources/`, `.research/`, connectors
and online checks. The summary option only limits the response. If the installed
version lacks these options, use an isolated copy of the authorized inputs and
the local CLI with both connectors off. Keep the full JSON local unless sharing
its excerpts and paths is authorized.

For an authorized project-wide check, omit `--inputs-only` and enable only
the selected connectors. The available checks depend on that scope.

- Parses `.md`, `.txt`, `.tex`, and `.docx` (reading `word/document.xml` directly and skipping `<w:del>` tracked deletions).
- Tracks `manuscript_section` headings and extracts author-year parenthetical/narrative `(Smith, 2023; Chen & Lin, 2024, p. 7)` / `Smith et al. (2023)`, Pandoc `[@key]`, numeric `[1]`, `[2, 4-6]`, and LaTeX `\cite{...}` / `\citep{...}` / `\citet{...}` / `\parencite{...}` / `\textcite{...}`.
- Parses companion `.bib` (`--bib` or auto-discovered `.bib` alongside the manuscript) and/or in-document `References` / `Bibliography` / `參考文獻` / `参考文献` sections (DOIs, arXiv IDs, years, authors, titles).
- Computes bidirectional mismatches: `cited_not_in_references` and `uncited_references`.
- In project mode, matches references against authorized Zotero items (normalized DOI, arXiv ID, or fuzzy title >= 88 + year; captures child PDF key `contentType == "application/pdf"`), active Obsidian `raw/**/*.md` notes, and workspace `sources/` or `.research/` metadata.
- Runs initial 6-category + `cited_aspect` inference. Pass `--verify-online` if online DOI/arXiv checks (`research_hub.verify`) are wanted at scan time.

### Step 2: AI Host Deep-Search & Enrichment Packet (`--enrich-from`)

Combine local full text (Zotero PDFs / Obsidian `raw/` notes) with host-native scholarly search (**Undermind**, **OpenAlex**, or host web/scholarly search) to produce an enrichment JSON file for `--enrich-from <path>`:

```json
{
  "assessments": [
    {
      "ref_key": "smith2023",
      "manuscript_section": "2. Methods",
      "category": "methodology_model",
      "cited_aspect": "Two-stage stratified bootstrap estimator (Eq. 4, p. 11)",
      "verdict": "supported",
      "evidence_quote": "We resample within geographic strata using B = 1000 replicates.",
      "pdf_page": 11,
      "section_locator": "Section 3.2, Eq. 4",
      "revision_note": "Exact match; keep as cited."
    }
  ],
  "candidate_additions": [
    {
      "candidate_id": "cand-01",
      "target_section": "4. Discussion",
      "target_claim": "C4: Long-horizon surrogate calibration remains sensitive to regime shifts.",
      "category": "limitation_counterevidence",
      "cited_aspect": "Out-of-distribution rainfall-runoff degradation under non-stationarity",
      "rationale": "Addresses missing counterevidence noted during deep search.",
      "title": "Non-stationary Hydrological Surrogates Fail Under Extreme Shift",
      "authors": ["Doe, Jane", "Lee, Kai"],
      "year": 2024,
      "venue": "Water Resources Research",
      "doi": "10.1029/2024WR000001",
      "arxiv_id": null,
      "url": "https://doi.org/10.1029/2024WR000001",
      "pdf_url": null,
      "approved": false
    }
  ]
}
```

Valid `verdict` values: `"supported"`, `"nuance_needed"`, `"contradicted"`, `"unverified_no_fulltext"`.

**Deterministic Quote Verification (anti-hallucination):**
Check each proposed `evidence_quote` against the cited version. The local check requires a contiguous Unicode match after NFC and whitespace normalization. It preserves numbers, signs, case and units. Hub-generated citation usage blocks and Markdown frontmatter are excluded. A conflicting DOI takes precedence over similar titles. Resolve ambiguous author-year citations before relying on their assessments.

- `quote_verified: true` indicates a match in available text, which may be a note or excerpt. Check the original passage for meaning and scope before using it.
- A mismatch changes a proposed `supported` verdict to `nuance_needed`. No readable local text for a supplied quote leaves the check null and changes `supported` to `unverified_no_fulltext`.
- Without a proposed quote, a supplied verdict remains an assessment. Never describe it as a checked quotation. Never invent quotes or page numbers.

For a project-wide check, use `--write-local` to save the audit. This example
uses the project corpus with both connectors off.

```bash
research-hub context verify-citations \
  --project . \
  --manuscript paper/manuscript.docx \
  --enrich-from .paper/enrichment_packet.json \
  --zotero off --obsidian off \
  --write-local
```

This writes `.paper/citation_audit.yml` (schema: `references/citation_audit.schema.json`), `.paper/citation_audit.md` (categorized tables + `cited_aspect`), and `.paper/manuscript_citations.bib`.

### Step 3: Single Human-Approval Checkpoint (`--dry-run` Preview)

Run `sync-citations` in default `--dry-run` mode (or MCP `sync_manuscript_citations` with `apply=False`) **before** any Zotero or Obsidian write:

```bash
research-hub context sync-citations \
  --project . \
  --manuscript paper/manuscript.docx \
  --enrich-from .paper/enrichment_packet.json \
  --manuscript-slug my-paper \
  --dry-run \
  --json
```

Stop at **ONE human-approval checkpoint** and present a single concise preview covering:
1. **Citation audit summary:** counts of `supported`, `nuance_needed`, `contradicted`, `unverified_no_fulltext`, plus any `cited_not_in_references` / `uncited_references`.
2. **Candidate additions:** list each `candidate_id`, `title`, `doi`/`arxiv_id`, `target_section`, `category`, and `cited_aspect`, asking the researcher which IDs to approve (`--approve-candidates cand-01,cand-02` or `all`).
3. **Exact planned writes:** `.paper/` files, Obsidian `manuscripts/<slug>/` + `raw/` usage blocks (if active), and Zotero `Manuscripts/<slug>` collection / tags / audit note (if active).
4. **Zotero backup reminder (when Zotero is active):** surface `zotero_backup_reminder` from the dry-run payload and remind the user to back up `zotero.sqlite` + `storage/` before running `--apply`.

The preview lists candidates and their selection status. The packet's `approved` field carries no permission. Select only the IDs the researcher approved for this packet. Reserve `all` for explicit approval of every candidate. If the packet or selection changes, refresh the preview with the selected IDs and confirm the exact scope before applying. Do not run `--apply` until the researcher explicitly approves. A preview can query configured services and verify identifiers online, so use the authorized backend scope even for a dry run.

### Step 4: Fail-Closed Gate & Clean Idempotent Sync (`--apply` / `--clean`)

After explicit approval, run with `--apply`:

```bash
research-hub context sync-citations \
  --project . \
  --manuscript paper/manuscript.docx \
  --enrich-from .paper/enrichment_packet.json \
  --manuscript-slug my-paper \
  --approve-candidates cand-01 \
  --apply \
  --json
```

What Step 4 enforces:
- **Fail-closed authenticity gate:** Before creating **any** new Zotero item or Obsidian note for missing references or approved candidates, the item must carry a `doi` or `arxiv_id` and pass `research_hub.verify` (unless `--offline-trust-identifiers` is explicitly supplied for offline fixtures). Items failing verification are diverted to `quarantined_items` and **never written**.
- **Obsidian sync (when active):**
  - Writes `<vault_root>/manuscripts/<slug>/00_citation_map.md` (grouped by the 6 categories with `[[wikilinks]]`, section, `cited_aspect`, quote/locator, `zotero://select/...`, `zotero://open-pdf/...`) and `<vault_root>/manuscripts/<slug>/citations.base` (Obsidian Bases YAML with 3 views).
  - Reuses existing `raw/**/<slug>.md` notes inside their current cluster (**0 duplicate notes**), upgrades `status` from `unread`/`reading` to `cited`, and updates **only** the delimited block:
    `<!-- research-hub:citation-usage:<slug>:start --> ... <!-- research-hub:citation-usage:<slug>:end -->`
  - Creates new notes at `raw/<cluster or ms-<slug>>/<slug>.md` only for verified new items, and strips stale usage blocks from papers no longer cited in this manuscript.
- **Zotero sync (when active & `write_capable`):**
  - Finds or creates `Manuscripts` parent + `<slug>` sub-collection case-insensitively (**0 duplicate collections**) and reuses existing library items by normalized DOI / title+year (**0 duplicate items**).
  - Applies clean tags (`rh:ms:<slug>`, `rh:cite:<verdict>`, `rh:role:<cat>`) and maintains **ONE owned replaceable child note** tagged `research-hub:citation-audit:<slug>:v1` containing section, category, `cited_aspect`, manuscript sentence, verdict, quote + `p. N`, and `<a href="zotero://open-pdf/library/items/{pdf_key}?page={page}">` (plus `zotero://select/library/items/{item_key}`). Unchanged HTML is skipped (`noop`); unrelated user notes are never touched.
  - Pass `--attach-pdfs` only when requested to run `research_hub.zotero.pdf_attach`.
- **Reversible cleanup (`--clean`):** removes only the `manuscripts/<slug>/` map/base and managed Obsidian usage blocks, and trashes only Zotero notes tagged `research-hub:citation-audit:<slug>:v1` plus `rh:ms:<slug>` tags.

---

## 4. CLI & MCP Reference

- **CLI commands:** `research-hub context verify-citations` (`research-hub-verify-citations`) and `research-hub context sync-citations` (`research-hub-sync-citations`).
- **Common flags:** `--project`, `--manuscript`, `--bib`, `--manuscript-slug`, `--zotero (auto|off|require)`, `--obsidian (auto|off|require)`, `--obsidian-vault`, `--enrich-from`, `--verify-online`, `--write-local`, `--cluster`, `--approve-candidates`, `--attach-pdfs`, `--offline-trust-identifiers`, `--dry-run`, `--apply`, `--clean`, `--json`.
- **MCP tools:** `verify_manuscript_citations` and `sync_manuscript_citations`.
