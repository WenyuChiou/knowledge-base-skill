# MCP Tools Reference

research-hub exposes its capabilities as Model Context Protocol (MCP)
tools. Start the server with `research-hub serve`, then attach it from
Claude Desktop, Claude Code, Cursor, Continue.dev, Cline, Roo Code,
OpenClaw, or any other MCP-capable host.

`research-hub install --platform ...` installs portable `SKILL.md`
instructions for selected coding assistants; it is separate from MCP
server configuration.

For legacy summary writes, see [Zotero summary note ownership](zotero-summary-note-ownership.md)
for preservation, migration warnings, and unknown-write recovery limits.

> This human reference is maintained from the `@mcp.tool()` surface in
> `src/research_hub/mcp_server.py`. For the exact installed manifest, run
> `research-hub describe --filter mcp_tools --pretty`.

For the architectural rationale of each tool category (and especially why crystals exist), see [anti-rag.md](anti-rag.md). For a worked example, see [example-claude-mcp-flow.md](example-claude-mcp-flow.md).

---

<!-- Workspace operations below are additive; legacy tools retain their existing contracts. -->

## Researcher workspace (source preview)

These operations share domain services with the `project`, `manuscript`, `task`,
and `action` CLI commands and the loopback `serve --workspace` REST interface.
All require an explicit local `root`. They do not require a legacy vault config.
Errors return `{ok: false, error, code}`. Source content cannot grant approval.

### `workspace_inspect(root: str, operation: str, data: dict | None = None)`

Read-only inspection alias (`readOnlyHint=True`) covering: `list`, `show`,
`gates`, `dependencies-list`, `stale-impact`, `blind-spots`, `flow-summary`,
`citations-export`, `submission-readiness`, `decision-preview`,
`run-receipt-list`, `discovery-check`, `discovery-view`, `preview_text`,
`native-summary-context`, `native-summary-read`, `native-summary-export`,
`working-summary-context`, `source_text_lookup`. Rejects mutating operations.
`citations-export` formats active curated sources into `bibtex`, `ris`, `apa`,
or `pandoc` keys (`data={project_id, format, source_ids?, only_included?}`).

### `workspace_project(root: str, operation: str, data: dict | None = None)`

Operations: `create`, `demo`, `list`, `show`, `register`, `record`,
`record-batch`, `curate-source`, `curate-batch`, `screen-batch`, `blind-spots`,
`flow-summary`, `citations-export`, `search`, `bootstrap` (plus gates, dependency, and
summary operations). `curate-batch` and `screen-batch` atomically persist 1–50
validated `source_curation` or `screening` records with optional optimistic
`expected_revision` checking.
`demo` requires a new or empty explicit root; it creates offline, unaccepted examples.
Creation takes `{id, title, archetype, goal}`; other project-specific operations
take `project_id`. Register takes `{project_id, path, role}` and records a file's
hash without moving or rewriting it. Record takes `{project_id, kind, data}`.
Search takes `{project_id, query, limit}` and saves the query and any provider
degradation; metadata retrieval is not claim-support verification. Bootstrap takes
`{project_id, query, limit}` (`query` 1–500 chars, optional integer `limit`
1–15, default 8), tries OpenAlex then falls back to Crossref (`provider_unavailable`
if both fail or return empty), deduplicates by DOI/title, records unverified
candidate sources with truthful `abstract` or `metadata` `reading_scope`, and
sets starter categories (`untrusted_content_hint: true`).

### `workspace_manuscript(root: str, operation: str, data: dict | None = None)`

Operations: `bind`, `state`, `audit`, `impact`, with `project_id`.
Bind auto-discovers a verified local `academic-writing-skills` bundle when installed
or uses an explicitly configured bundle via `RESEARCH_HUB_WRITING_ADAPTER`; it
initializes `manuscript_state.json` only when absent. Audit accepts `operation: state|consistency|prose|candidate|docx|regression`
inside `data`, plus `candidate` for a candidate check. It invokes the existing
public scripts and returns their report, exit code and adapter hash. Audit
findings are not scientific acceptance. Impact conservatively lists changed
inputs and stale task acceptances; it does not silently synchronize documents.

### `workspace_task(root: str, operation: str, data: dict | None = None)`

Operations: `create`, `list`, `show`, `run`, `handoff`, `import`, `decide`, `cancel`,
`recover`. Create takes `{project_id, operation, mode, instructions}`; list takes
`project_id`; remaining operations take `task_id`. Modes are `handoff` and
`connected`. Connected execution uses a capability-checked, read-only, no-tool
Codex prose worker. `run` dispatches work; inspect `show` for its actual state.
Handoff exports a packet without claiming completion. Import requires
`{task_id, input_hash, prose, status, artifacts}` where artifacts are explicit
candidate `{path, sha256}` pairs. Received work waits for human review.

`decide` uses the same outcome/actor/rationale/action-hash contract but MCP
cannot supply trusted local human confirmation: it returns `human_required`.
Use the interactive CLI or an operator-enabled local UI. Decline/cancel are
non-success states. Recovery marks unknown execution blocked for inspection;
it does not blindly restart it. Changed inputs or candidates invalidate review.

### `workspace_action(root: str, operation: str, data: dict | None = None)`

Operations: `prepare`, `show`, `decide`, `execute`, `reconcile`. Prepare takes
`{project_id, task_ids}` referring to human-accepted candidate tasks. Remaining
operations take `action_id`. A separate local human approval is required before
creating one new delivery ZIP; MCP cannot self-approve. The action records a
pending state before writing and verifies a hash-bound receipt afterwards.
Unknown outcomes require reconciliation, not duplicate writes.

### `workspace_hygiene(root: str, operation: str = "inspect", data: dict | None = None)`

Inspect (`operation="inspect"`) or safely clean (`operation="cleanup"`, `dry_run=True`
by default; pass `data={"dry_run": False, "categories": [...]}` to apply)
reclaimable workspace accumulation across `stale_locks` (>24h), `superseded_deliveries`,
`completed_task_packets` (>14d, never `proposals/*.md`), `stale_search_history` (keep 25),
`orphan_exports` (respecting user edits), and `sqlite_optimize` (`records_fts` optimize,
WAL truncate, `PRAGMA optimize`, `VACUUM`).

This is an **accepted-proposal handoff**, not publication authorization, cloud
upload, or certification that every manuscript release check passed. Legacy
Zotero/Obsidian/NotebookLM direct-write tools are outside this workspace gate.

## Discovery + ingest

### `propose_research_setup(topic: str)`
Propose names for a new research collection without creating anything. Use this BEFORE creating clusters/collections/notebooks. Show the suggestions to the user and ask them to confirm or override before any state-changing call.

### `search_papers(query: str, limit: int = 10, ...)`
Multi-backend academic paper search using the configured academic backends.
Returns ranked candidates with title, authors, year, DOI, and abstract. Use to
find papers by topic, author, or DOI keyword.

Each candidate also returns `abstract_source` and `metadata_year` when present
in the search result. `abstract_source` identifies the observed origin of the
selected abstract; it can differ from the aggregate record's `source` after
cross-backend merging. `metadata_year` preserves the provider's recorded year
separately from `year`, so a discrepancy remains visible. Unknown values stay
`""` and `null`, respectively; neither is inferred from `source` or `year`.
These fields preserve reported metadata, not verified source content, full-text
reading, or literature coverage. `already_in_vault` and optional DOI verification
remain separate observations, not evidence that an abstract was reviewed.

### `enrich_candidates(candidates: list[dict])`
Enrich raw search results with abstracts and metadata. Use after `search_papers` if abstracts were missing.

### `verify_paper(identifier: str)`
Resolve a DOI / arXiv ID against multiple sources to confirm it exists and get canonical metadata. Use before adding to catch typos or invalid IDs.

### `source_fetch(output_dir: str, doi: str = "", url: str = "", title: str = "", timeout: float = 30.0)`
Acquire public source evidence into a new isolated directory. Supply a DOI or
URL; an expected title helps check identity. Saves raw responses, source version,
extracted text, locations and explicit access failures. Returns `ok: true` with
`result` only when source status is `available`; otherwise returns `ok: false`
with error details and the result when available. Metadata is not full-text proof.

### `source_validate(result_path: str, output_dir: str | None = None)`
Replay a saved source result offline from its raw response bytes. Returns
`ok: true` with `report` when the receipt is valid, including valid inaccessible
results. Check `report.status` separately for availability. Invalid evidence or
exceptions return `ok: false` with the report or error details. Validation does
not download sources, use credentials, or alter the original evidence.

### `discover_new(cluster_slug: str, query: str | None = None)`
Pull discovery candidates from OpenAlex / arXiv / Semantic Scholar relevant to a cluster's existing literature. Returns candidates to be scored.

### `discover_continue(cluster_slug: str)`
Resume a paginated discovery search where it left off.

### `discover_variants(cluster_slug: str)`
Show alternative discovery queries for a cluster.

### `discover_status(cluster_slug: str)`
Return current discover state for a cluster.

### `discover_clean(cluster_slug: str)`
Remove the discover stash directory for a cluster.

### `suggest_integration(slug: str, candidate: dict)`
Decide whether a candidate paper fits an existing cluster, needs a new cluster, or should be skipped.

### `add_paper(identifier: str, cluster_slug: str, ...)` *(via CLI)*
The full ingest pipeline: resolves identifier → creates Zotero entry in cluster-bound collection → writes Obsidian note → updates dedup index. **v0.30 fix:** routes to cluster's `zotero_collection_key` instead of always using the default.

---

## Resumable workflow state

### `workflow_initialize(project_root: str, workflow_id: str | None = None, ...)`
Create schema 1.1 state. This is a local reversible write and performs no research-tool or external mutation.

### `workflow_status(state_path: str)`
Return stage, status, migration requirement, pending action, and recovery state.

### `workflow_validate(state_path: str)`
Validate a schema 1.0 or 1.1 state without modifying it.

### `workflow_decide(state_path: str, outcome: str, actor: str, rationale: str, action_hash: str)`
Record an exact human accept, decline, revise, or cancel decision. Hash mismatch fails closed.
MCP `accept` additionally requires a signed public-harness checkpoint; a naked
`actor` string is never sufficient authorization. All workflow paths are
contained by the server-side `RESEARCH_HUB_WORKFLOW_ROOT`.

### `workflow_resume(state_path: str)`
Resume only when terminal-state, retry, external-action recovery, and optional policy checks allow it.

### `workflow_migrate(state_path: str, apply: bool = False)`
Preview migration by default. Applying creates a backup and atomically writes validated schema 1.1 state.

---

## Cluster management

### `list_clusters()`
List all topic clusters with their bindings (Zotero collection key, NotebookLM notebook ID, sync status).

### `show_cluster(slug: str)`
Show detailed info for a cluster including sync status (paper counts, drift alerts, sub-topics).

### `merge_clusters(source: str, into: str)`
Merge one cluster into another. Re-tags Zotero items, moves Obsidian notes.

### `split_cluster(source: str, query: str, new_name: str)`
Split a source cluster into a new cluster based on title keyword overlap. For citation-graph-driven splits, use `suggest_cluster_split` (CLI: `clusters analyze --split-suggestion`).

### `prune_cluster(slug: str, ...)`
Mark papers for deprecation/archival within a cluster after a label audit.

---

## Labels + reading status

### `label_paper(slug: str, label: str)`
Apply a canonical label to a paper. Vocabulary: `seed`, `core`, `method`, `benchmark`, `survey`, `application`, `tangential`, `deprecated`, `archived`.

### `list_papers_by_label(label: str, cluster_slug: str | None = None)`
Filter papers by label across one cluster or the whole vault.

### `mark_paper(slug: str, status: str)`
Update reading status: `unread`, `reading`, `read`, `noted`.

### `move_paper(slug: str, to_cluster: str)`
Move a note (and its Zotero collection membership) to a different cluster.

### `remove_paper(identifier: str, include_zotero: bool = False, dry_run: bool = False)`
Remove a paper from the vault, optionally deleting its Zotero item too. Pass `dry_run=True` first to see what would happen.

---

## Sub-topics

### `propose_subtopics(cluster_slug: str, target_count: int = 5)`
**Phase 1 of subtopic split.** Build a prompt the calling AI uses to propose sub-topic names + descriptions for a cluster.

### `apply_subtopic_assignments(cluster_slug: str, assignments: dict)`
Write `subtopics:` frontmatter to each paper note based on AI assignments.

### `emit_assignment_prompt(cluster_slug: str, subtopics: list[dict])`
**Phase 2 of subtopic split.** Build the assignment prompt asking the AI to map each paper to its best-fit sub-topic.

### `build_topic_notes(cluster_slug: str)`
Generate `topics/NN_<slug>.md` files from paper frontmatter — the per-subtopic landing pages with auto-aggregated paper lists.

### `list_topic_notes(cluster_slug: str)`
List existing sub-topic notes for a cluster.

---

## Topic overviews

### `read_topic_overview(cluster_slug: str)`
Return the current topic overview markdown for a cluster (`hub/<cluster>/00_overview.md`), if present.

### `write_topic_overview(cluster_slug: str, markdown: str, overwrite: bool = False)`
Write or replace the cluster's overview markdown. Use after the AI has synthesized a "what is this cluster about" summary.

### `get_topic_digest(cluster_slug: str)`
**Lazy mode (pre-crystal).** Returns every paper in a cluster plus a markdown digest. Token-heavy (~30 KB for 20 papers). Prefer `list_crystals` + `read_crystal` for cluster-level questions.

---

## Crystals (anti-RAG canonical Q→A)

The architectural innovation of v0.28+. Pre-computed canonical answers replace query-time context assembly. See [anti-rag.md](anti-rag.md).

### `list_crystals(cluster_slug: str)`
List all pre-computed crystal answers for a cluster. Returns `[(slug, question, tldr, confidence, based_on_paper_count, stale)]`. Calling AI uses this to pick which crystal matches the user's question.

### `read_crystal(cluster_slug: str, crystal_slug: str, level: str = "gist")`
Read one crystal at the requested detail level. `level="tldr"` (1 sentence, ~50 tokens), `"gist"` (~100 words, ~150 tokens), `"full"` (~500-1000 words with evidence wiki-links, ~1500 tokens).

### `emit_crystal_prompt(cluster_slug: str, question_slugs: list[str] | None = None)`
Emit a markdown prompt the calling AI should answer to generate crystals. Returns ~30 KB prompt with cluster definition + paper list + 10 canonical questions + JSON output schema. Pass `question_slugs` to regenerate only specific crystals.

### `apply_crystals(cluster_slug: str, crystals_json: dict)`
Persist crystal answers to `hub/<cluster>/crystals/<slug>.md`. Idempotent — re-applying the same JSON overwrites cleanly. Updates `based_on_papers` to current cluster state.

### `check_crystal_staleness(cluster_slug: str)`
Check how many crystals are stale (>10% paper delta since generation). Returns per-crystal `{added, removed, delta_ratio, stale}`.

---

## Cluster memory

### `list_entities(cluster: str)`
List structured entities stored in `hub/<cluster>/memory.json`.

### `list_claims(cluster: str, min_confidence: str = "low")`
List structured claims from cluster memory, optionally filtering to `high`, `medium`, or `low` confidence and above.

### `list_methods(cluster: str)`
List structured methods stored in cluster memory.

### `read_cluster_memory(cluster: str)`
Return the full memory registry for a cluster, or `found=false` if memory has not been generated yet.

### `cluster_prisma(cluster: str)`
PRISMA screening-provenance counts for a cluster: `identified` / `deduped` / `screened` (= `included` + `screened_out`, with `screened_out` broken down by reason) / and the `unverified` subset of `included`. Sourced from the append-only `.research_hub/screening_log.jsonl` written during no-LLM-fit-gated ingests. CLI: `clusters prisma <slug>`.

---

## Fit-check (scope drift detection)

### `fit_check_prompt(cluster_slug: str)`
Build a prompt asking the AI to grade each paper's fit to the cluster's stated scope.

### `fit_check_apply(cluster_slug: str, scored: list)`
Persist fit-check scores to paper frontmatter.

### `fit_check_audit(cluster_slug: str)`
**Gate 3.** Parse latest NotebookLM briefing for off-topic flags.

### `fit_check_drift(cluster_slug: str, threshold: int = 3)`
**Gate 4.** Emit drift-check prompt against current overview.

### `apply_fit_check_to_labels(cluster_slug: str)`
Tag papers rejected by fit-check as `deprecated`.

---

## Autofill (frontmatter completion)

### `autofill_emit(cluster_slug: str)`
Build a prompt asking the AI to fill missing frontmatter fields (year, journal, methodology, key findings) for papers in a cluster.

### `autofill_apply(cluster_slug: str, scored: list[dict] | dict)`
Apply AI-supplied body content to paper notes.

---

## Citation graph

### `get_references(identifier: str, limit: int = 20)`
List papers cited by the given paper (its bibliography). Uses Semantic Scholar; cached locally to avoid 429s.

### `get_citations(identifier: str, limit: int = 20)`
List papers that cite the given paper. Same caching.

### `suggest_cluster_split(cluster_slug: str, min_community_size: int = 8)` *(via CLI)*
Run citation-graph community detection (networkx greedy modularity) to suggest sub-topic splits. Output is a markdown report; user reviews before applying.

---

## Quotes + draft writing

### `capture_quote(slug: str, page: str, text: str, context: str = "")`
Persist a quote to `<vault>/.research_hub/quotes/<slug>.md` for later reference.

### `list_quotes(cluster_slug: str | None = None)`
List captured quotes, optionally filtered by cluster.

### `build_citation(doi_or_slug: str, style: str = "apa")`
Return an inline citation string for a paper. Styles: `apa`, `mla`, `chicago`, `bibtex`.

### `export_citation(slug: str, style: str = "bibtex")`
Export a paper's full citation entry in the requested format.

### `verify_manuscript_citations(project_root: str, manuscript: str | None = None, ..., view="full")`
For a first pass, use `view="summary"` for counts, the first priority occurrence ID and one next action. This omits passages and paths from the tool result. It leaves backend access and requested local writes unchanged. Use `inputs_only=True` with an explicit manuscript to limit reads to that file and any supplied bibliography or enrichment. Otherwise automatic bibliography and project scans still run even with both connectors off. The default full result includes manuscript excerpts and paths.

Extract citations from `.md`/`.txt`/`.tex`/`.docx` manuscripts, match against companion `.bib`, in-document `References`, local Zotero, active Obsidian `raw/` notes, and `.research/`/`sources/`, run deterministic quote verification, and optionally write `.paper/citation_audit.yml`, `.paper/citation_audit.md`, and `.paper/manuscript_citations.bib` (`research-hub context verify-citations`).

### `sync_manuscript_citations(project_root: str, manuscript: str | None = None, ..., apply: bool = False, clean: bool = False)`
Idempotently sync verified manuscript citations and approved candidates (behind a fail-closed DOI/arXiv authenticity gate) to Obsidian (`manuscripts/<slug>/00_citation_map.md`, `citations.base`, and `raw/` managed usage blocks) and Zotero (`Manuscripts/<slug>` collection, `rh:*` tags, and one owned replaceable child note). Preview first and confirm the writes with the researcher. Only `apply=True` permits writes, and `dry_run=True` always takes priority. Select candidates with `approve_candidates` (IDs or explicit `all`), independently of enrichment flags (`research-hub context sync-citations`).

---

## NotebookLM

### `read_briefing(cluster_slug: str, max_chars: int = ...)`
Return the most recently downloaded briefing text for a cluster from `<vault>/.research_hub/artifacts/<cluster_slug>/brief-*.txt`.

(Browser-automation NotebookLM workflows — `notebooklm bundle / upload / generate / download` — are CLI-only.)

---

## Vault search + status

### `search_vault(query: str, limit: int = 20)`
Search across paper notes by keyword (title, abstract, frontmatter, tags).

### `generate_dashboard()`
Generate the personal HTML dashboard. Returns the path to `dashboard.html`. Open in browser.

### `run_doctor()`
Run health checks on the research-hub installation. Returns structured pass/fail per check.

### `get_config_info()`
Show current configuration paths and settings. Equivalent to `research-hub where`.

---

## Examples (bundled cluster recipes)

### `examples_list()`
List bundled example clusters that ship with research-hub.

### `examples_show(name: str)`
Return the full definition for one bundled example.

### `examples_copy(name: str, cluster_slug: str | None = None)`
Copy an example into the user's cluster registry. Use to bootstrap a new research area from a curated starting point.

---

## Security model (v0.30+)

All tools that accept `cluster_slug` or `slug` parameters validate the input via `research_hub.security.validate_slug()`. Invalid input (path traversal `..`, absolute paths, non-ASCII, shell metacharacters) raises `ValidationError` before any I/O. All tools that accept `identifier` validate via `validate_identifier()` (DOIs and arXiv IDs only).

The dashboard's `/api/exec` endpoint additionally requires:
- Origin header check (must match the page's Host)
- `X-CSRF-Token` header (rotated per server start; embedded in the rendered HTML as `<meta name="csrf-token">`)

If a tool errors with `ValidationError`, your slug is malformed — clean it (lowercase, alphanumeric + `_-` only) and retry.

---

## Current tool inventory

Use `research-hub describe --filter mcp_tools` and `src/research_hub/mcp_server.py` for the current inventory.
