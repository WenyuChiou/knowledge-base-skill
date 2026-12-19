# CLI Reference

Generated against research-hub v1.x. 35+ subcommands grouped by
workflow stage.

For legacy summary writes, see [Zotero summary note ownership](zotero-summary-note-ownership.md)
for preservation, migration warnings, and unknown-write recovery limits.

## Setup

### `init`
Interactive setup wizard.

```bash
research-hub init [--vault PATH] [--zotero-key KEY] [--zotero-library-id ID]
                  [--non-interactive] [--persona researcher|analyst]
```

| Flag | Description |
|---|---|
| `--vault PATH` | Vault root directory (default: ~/knowledge-base) |
| `--zotero-key KEY` | Zotero API key (researcher persona only) |
| `--zotero-library-id ID` | Zotero library ID |
| `--non-interactive` | Skip prompts; require values via flags |
| `--persona` | researcher (default) or analyst (skip Zotero) |

Example:
```bash
research-hub init --persona analyst --vault ~/my-vault
```

### `doctor`
Health check (config, vault, Zotero, dedup, Chrome, NLM session).

```bash
research-hub doctor
```

### `install`
Install portable `SKILL.md` packs for hosts with known default skill
directories, or auto-configure STDIO MCP server connections with `--mcp`.

```bash
research-hub install --platform claude-code|codex|cursor|gemini|antigravity [--dry-run]
research-hub install --list
research-hub install --mcp [--platform claude-desktop|claude-code|cursor|antigravity|codex] [--dry-run] [--mcp-target PATH]
```

| Flag | Description |
|---|---|
| `--platform` | Skill target (`claude-code`, `codex`, `cursor`, `gemini`, `antigravity` -> `~/.agents/skills`), or MCP host when paired with `--mcp` (also accepts `claude-desktop`) |
| `--list` | List skill-pack platforms and install status |
| `--mcp` | Write the `research-hub` STDIO MCP entry (`claude-desktop` default `claude_desktop_config.json`, `claude-code` `~/.claude.json`, `cursor` `~/.cursor/mcp.json`, `antigravity` `~/.gemini/antigravity/mcp_config.json`, `codex` `~/.codex/config.toml`) |
| `--dry-run` | Preview skill paths or MCP config changes without writing to disk |
| `--mcp-target PATH` | Explicit MCP config file path override (requires `--mcp`) |

For Codex, installation and `--list` use `$CODEX_HOME/skills`. The MCP installer
uses `$CODEX_HOME/config.toml` unless you supply `--mcp-target`. An unset or
empty `CODEX_HOME` defaults to `~/.codex`. Use `--dry-run` to check either path.

OpenClaw, Hermes, and other agents can use research-hub through MCP/REST
or manual `SKILL.md` loading, but they are not built-in installer targets
yet.

### `dashboard`
Generate a personal HTML dashboard for the vault.

```bash
research-hub dashboard [--open]
```

| Flag | Description |
|---|---|
| `--open` | Open the dashboard in your default browser after generation |

Output: `<vault>/.research_hub/dashboard.html` — single self-contained
file with stat cards, cluster table, status badges, and NotebookLM
links. Works offline.

## Search & verification

### `source fetch`

Fetch credential-free public source evidence into a new output directory. At
least one of `--doi` or `--url` is required; both may be supplied to check the
retrieved identity against the expected DOI and title.

```bash
research-hub source fetch --doi 10.1234/example --title "Expected title" \
  --output-dir runs/example-source --json
research-hub source fetch --url https://example.org/public-article \
  --output-dir runs/example-html --json
research-hub source validate runs/example-html/source-fetch-result.json --json
```

The command preserves every HTTP response, extracted text, SHA-256 hashes,
page or section locators, and a versioned `source-fetch-result.json`. Its
receipt hash binds the normalized request to every response-body hash and the
extracted-text hash. `source validate` checks containment and all hashes, then
re-extracts the saved selected response without network access and verifies
every locator's exact `[start, end)` range. Metadata evidence identifies a work but is not full-text
claim evidence. The command uses
only public HTTP endpoints: no Zotero write, login, institutional proxy, or
authenticated session is attempted. Fetch sessions ignore netrc credentials,
environment proxies, and cookies; redirect targets and resolved IP addresses
must remain public. Responses are streamed only through the recorded size cap.
Existing output directories are rejected.

### `source import-saved`

Import already saved public source bytes without making a network request:

```bash
research-hub source import-saved saved-public-source.json \
  --manifest-sha256 SHA256_OF_EXACT_MANIFEST_BYTES \
  --output-dir runs/imported-source --json
research-hub source validate runs/imported-source/source-fetch-result.json --json
```

The input is a strict `saved-public-source-input/v1` JSON object. Its required
fields are `schema_version`, public credential-free `url` and `final_url`,
expected `doi` and `title` strings, contained relative `raw_path`, lowercase
hexadecimal `raw_sha256`, and `content_type`. The sole optional field is
`original_acquired_at`, a timezone-aware ISO-8601 string or `null`; omission is
recorded as `null`. The command verifies the separately supplied manifest hash,
the raw-source hash and 50 MiB limit, containment, and absence of symlinks or
reparse points before creating the output directory.

The bundle preserves the exact input manifest and raw bytes as separate owned
attempt artifacts. Both attempts have a null HTTP status because they record
local reads. Current import times are labeled separately from the optional,
owner-declared original acquisition time. Import does not claim an HTTP 200,
verified historical download, or license, and it performs no DOI lookup or
fallback request. Extraction, evidence level, observed identity, and mismatch
handling use the same deterministic parsers as `source fetch`.

Full-text classification is conservative: HTML needs multiple substantive
sections and enough extracted content; short or abstract-marked PDFs remain
metadata/abstract evidence unless their structure supports a full-text label.
When several public responses parse successfully, selection ranks each response's
own identity evidence before content richness: verified DOI, consistent title,
unverified identity, then explicit mismatch. Within the same identity class,
full text ranks above abstract and metadata. Identity from a landing page is
never transferred to a separately downloaded PDF.
When a DOI is requested, title-only full text does not stop acquisition before
remaining candidates that could supply independently DOI-verified full text.
Explicit HTML abstract containers (for example `class="abstract"` or
`itemprop="abstract"`) are retained as abstract evidence, with section locators;
form, navigation, and script content is excluded. This does not establish
full-text access.

MCP clients can call `source_fetch` with the same DOI, URL, title, output
directory, and timeout fields. `source_validate` replays a saved result and
optionally accepts its output directory. Acquisition failures and invalid
receipts return `ok: false` with structured errors. Validation's `ok: true`
means the receipt is intact, including a valid record of inaccessible evidence;
use `report.status` to determine source availability.

`search`, `enrich`, `verify`, `references`, and `cited-by` accept
`--audit-output NEW_DIRECTORY` to preserve versioned attempt events, raw
responses, result references and explicit failures. The directory cannot be
reused. See [the audit file contract](audit-output.md); a successful empty
response is different from HTTP 404, HTTP 429, timeout or parse failure.

### `search`
Query the configured academic search backends.

```bash
research-hub search "QUERY" [--limit N] [--verify]
research-hub search "QUERY" --backend crossref --exclude-type posted-content --json
```

Crossref queries are not implicitly limited to journal articles. They can
return conference proceedings and other publication types; requested year
bounds, result limits and explicit type exclusions still apply. The existing
`--peer-reviewed` preset remains a metadata filter, not independent proof of
peer review. Inspect the returned `doc_type` and source before deciding what
belongs in the research set. Removing a hidden type filter does not establish
complete search coverage or improved scientific recall.

### `verify`
Check paper exists via DOI / arXiv ID / fuzzy title match.

```bash
research-hub verify --doi 10.1234/x
research-hub verify --arxiv 2502.10978
research-hub verify --paper "Title" [--paper-year 2025] [--paper-author "Last"]
```

### `references`
List papers cited by the given paper (its bibliography).

```bash
research-hub references <doi-or-arxiv-id> [--limit 20] [--json]
```

### `cited-by`
List papers that cite the given paper.

```bash
research-hub cited-by <doi-or-arxiv-id> [--limit 20] [--json]
```

## Save & organize

### `add`
**The one-shot Search → Save command.**

```bash
research-hub add <doi-or-arxiv-id> [--cluster SLUG]
                                    [--no-zotero] [--no-verify]
```

### `ingest` / `run`
Run the full pipeline from `papers_input.json`.

```bash
research-hub ingest [--cluster SLUG] [--no-verify]
research-hub run    [--cluster SLUG]
```

### `suggest`
Cluster + related-paper suggestions.

```bash
research-hub suggest <doi-or-title> [--top 5] [--json]
```

### `find`
Search within vault notes.

```bash
research-hub find "QUERY" [--cluster SLUG] [--status STATUS]
                          [--full] [--json]
```

### `mark`
Update reading status.

```bash
research-hub mark <slug> --status unread|reading|deep-read|cited
research-hub mark --cluster SLUG --status STATUS    # bulk
```

### `move`
Move a paper between clusters.

```bash
research-hub move <slug> --to <cluster>
```

### `remove`
Remove a paper from the vault.

```bash
research-hub remove <doi-or-slug> [--zotero] [--dry-run]
```

### `cite`
Export citations.

```bash
research-hub cite <doi-or-slug> [--format bibtex|biblatex|ris|csljson] [--out FILE]
research-hub cite --cluster <slug> --format bibtex --out cluster.bib
```

## Cluster management

### `clusters list/show/new`

```bash
research-hub clusters list
research-hub clusters show <slug>
research-hub clusters new --query "topic" [--name "Display Name"]
```

### `clusters bind`
Link a cluster to Zotero collection / Obsidian folder / NotebookLM notebook.

```bash
research-hub clusters bind <slug> [--zotero KEY] [--obsidian PATH] [--notebooklm "Name"]
```

### `clusters rename / delete / merge / split`

```bash
research-hub clusters rename <slug> --name "New Name"
research-hub clusters delete <slug> [--dry-run]
research-hub clusters merge <source> --into <target>
research-hub clusters split <source> --query "keywords" --new-name "Name"
```

## Maintenance

### `dedup`

```bash
research-hub dedup invalidate [--doi DOI] [--path PATH]
research-hub dedup rebuild [--obsidian-only]
```

### `index`
Rebuild dedup_index.json from Zotero + Obsidian.

```bash
research-hub index
```

### `status`
Per-cluster reading progress.

```bash
research-hub status [--cluster SLUG]
```

### `sync`

```bash
research-hub sync status [--cluster SLUG]
research-hub sync reconcile --cluster SLUG [--dry-run] [--execute]
```

### `cleanup`
Deduplicate hub page wikilinks.

```bash
research-hub cleanup [--dry-run]
```

### `synthesize`
Generate cluster synthesis pages.

```bash
research-hub synthesize [--cluster SLUG] [--graph-colors]
```

### `migrate-yaml`
Patch legacy notes to current YAML spec.

```bash
research-hub migrate-yaml [--assign-cluster SLUG] [--folder PATH]
                          [--force] [--dry-run]
```

## NotebookLM

### `notebooklm login`

```bash
research-hub notebooklm login --auto-detect [--wait-timeout 300]
research-hub notebooklm login
research-hub notebooklm login --from-browser [chrome|edge|firefox|brave|auto]
research-hub notebooklm login --import-from VAULT_PATH [--overwrite]
```

Normal login and `--auto-detect` use SDK 0.8.6 automatic capture, then verify the
saved session; no ENTER is needed. `--wait-file` is unsupported and fails before
capture, preserving the old external-consent boundary. See [login details](notebooklm.md).

### `notebooklm bundle`

```bash
research-hub notebooklm bundle --cluster SLUG
```

### `notebooklm upload`

```bash
research-hub notebooklm upload --cluster SLUG [--dry-run] [--headless] [--visible]
```

### `notebooklm generate`

```bash
research-hub notebooklm generate --cluster SLUG --type brief|audio|mind-map|video|all
                                  [--headless] [--visible]
```

### `notebooklm download`
Pull a generated briefing back to the vault as plain text. v0.9.0
supports `--type brief`; audio/mind-map/video downloads land in
v0.9.1.

```bash
research-hub notebooklm download --cluster SLUG [--type brief] [--visible]
```

Output: `<vault>/.research_hub/artifacts/<cluster_slug>/brief-<UTC>.txt`
with a small header (notebook name, source URL, timestamp, saved
briefing titles) followed by the briefing body.

### `notebooklm read-briefing`
Print the most recently downloaded briefing for a cluster.

```bash
research-hub notebooklm read-briefing --cluster SLUG
```

## AI integration

### `open`
Open the local visual researcher workspace in your default browser with zero legacy vault configuration required. Routed through the fast-path `cli_entry.py` dispatcher without importing legacy `research_hub.cli`.

```bash
research-hub open --demo          # creates ~/research-hub-workspace and seeds offline sample projects if empty
research-hub open                 # opens ~/research-hub-workspace (or creates an empty workspace)
research-hub open --root ./my-ws --port 8766 --no-browser
```

| Flag | Description |
|---|---|
| `--root`, `--dir PATH` | Workspace directory (default: `~/research-hub-workspace`) |
| `--demo` | Seed two offline sample projects only when directory is new or empty |
| `--port PORT` | Loopback port for workspace UI (default: `8765`) |
| `--no-browser` | Print workspace URL without opening a browser tab |
| `--obsidian-vault PATH` | Authorize read-only metadata validation of an existing local vault |
| `--library-snapshot PATH` | Read an explicit local Library metadata JSON snapshot |
| `--human-approvals`, `--human-approve` | Enable local UI human-decision buttons after interactive operator confirmation |

`--demo` only populates a new or empty directory and never overwrites an existing workspace.

### `serve` & `research-hub-mcp`
Start the MCP server (default STDIO) or the legacy dashboard / `--workspace` HTTP server:

```bash
research-hub serve [--mcp-transport stdio|streamable-http|sse] [--host 127.0.0.1] [--port 8765]
research-hub-mcp [--root PATH] [--transport stdio|streamable-http|sse] [--host 127.0.0.1] [--port 8765]
```

`research-hub-mcp --root <path>` validates that `<path>` is an existing non-symlink/non-reparse directory and sets `RESEARCH_HUB_WORKSPACE_ROOT` at startup so `workspace_*` MCP tools default to that workspace. HTTP transports (`streamable-http`, `sse`) bind loopback hosts only (`127.0.0.1`).

Add this to your MCP host config (or run `research-hub install --mcp --platform <host>`):

```json
{
  "mcpServers": {
    "research-hub": {
      "command": "research-hub-mcp",
      "args": ["--root", "/path/to/workspace"]
    }
  }
}
```

### `project bootstrap`, `source curate-batch`, & `source screen-batch`
Fast-path workspace CLI commands routed directly through `cli_entry.py`:

```bash
research-hub project bootstrap --root ROOT --project PROJECT --topic "QUERY" [--limit 8] [--dry-run] [--json]
research-hub source curate-batch --root ROOT --project PROJECT --file curate.json [--expected-revision DIGEST] [--json]
research-hub source screen-batch --root ROOT --project PROJECT --file screen.json [--expected-revision DIGEST] [--json]
```

- `project bootstrap`: validates `--topic` (1–500 chars) and `--limit` (1–15, default `8`), retrieves candidates from OpenAlex with Crossref fallback, deduplicates by DOI/title, and records unverified starter candidates. `--dry-run` validates inputs and project existence without external search or DB writes.
- `source curate-batch` / `source screen-batch`: reads a JSON file (`<= 2,100,000` bytes) containing either a 1–50 item array or `{"items": [...], "expected_revision": "..."}` and atomically writes `source_curation` or `screening` records (`--expected-revision` enables optimistic concurrency checks).

21 MCP tools exposed. See [docs/mcp-tools.md](mcp-tools.md) for the
full list.

## Offline workspace audit

### `task audit-batch`

Audit explicitly selected existing abstract tasks across local workspaces without
config, accounts, provider calls, database initialization, or workspace writes.

```bash
research-hub task audit-batch manifest.json [--format json|csv] [--output report.json]
```

The JSON manifest supplies project/source/task identities and expected hashes;
there is no automatic workspace discovery. Output defaults to JSON on stdout.
`--output` creates a new report outside all selected workspaces and never
replaces a file. Exit 0 means all bindings passed, 1 means the report contains
unprepared/missing/blocked rows, and 2 means invalid input or report destination.
Binding success is not provider execution, scientific or human acceptance.
See [manifest format and safety boundaries](workspace-batch-audit.md).


### Web-search excerpt provenance

The `websearch --json` command and MCP `web_search` tool retain the legacy
`abstract` key for search-result compatibility. For generic web results this
text is an excerpt, not a publisher abstract; the additive `abstract_source`
field is `web-search-snippet`. Discovery preserves this classification through
merges, prefers an available non-snippet abstract, and does not use snippets
as paper abstracts or abstract-based note summaries. DOI recovery can still be
attempted when an abstract is missing.

Legacy candidates with `source: "web"` or `source: "websearch"` and an empty
`abstract_source` are also treated as excerpts. Older CLI/MCP JSON that omitted
both source fields cannot be reliably identified and is not reclassified by
this change.
When a non-web abstract with unknown provenance replaces an excerpt in a
web-origin merged record, `abstract_source: "unknown"` explicitly preserves
that uncertainty instead of borrowing the merged record's backend. Ordinary
unknown academic provenance remains compatible with an empty source field.
Neither marker certifies content truth, publisher authorship, or scientific
support. Existing saved data is not migrated by this change.

### Native authored source summaries

`research-hub project native-summary-context --root ROOT --project PROJECT --source-record-id DBID --selections JSON --json`
returns exact current source/evidence bindings and bounded selected text.
`research-hub project native-summary-compose --root ROOT --project PROJECT --source-record-id DBID --context-path context.json --sections-path sections.json`
optionally composes an authored envelope from two explicit snapshot/section files
without opening or writing the DB. Only exact unique quotes gain omitted Unicode
offsets. Default stdout is compact import-ready JSON; `--json` adds an inspection
wrapper with `binding: snapshot_only`. Neither is a save or live binding check.
Keep output private and never redirect over inputs. Context/section input limits
are 512/256 KiB; safe reads and the 256 KiB saved-envelope limit remain enforced.
`research-hub project native-summary-import --root ROOT --project PROJECT --path authored.json --json`
imports one explicit authored seven-section envelope from a workspace-relative
file. `research-hub project native-summary-read --root ROOT --project PROJECT --source-record-id DBID --json`
reads it only while the source/evidence binding remains current. These commands
run no model and do not mark human acceptance. See
[native source summaries](native-source-summary.md) for schema, scope, Unicode
coordinates, history limits, platform-specific safe-read limits, and revision
semantics.

## Workspace manuscript & readiness (`v1.6.0`–`v1.7.x`)

### `manuscript`
Operate on a project's bound `manuscript_state.json` and configured `RESEARCH_HUB_WRITING_ADAPTER` (tested `academic-writing-skills 2.0.1` pin, backward-compatible with `1.8.0` / `2.0.0`):

```bash
research-hub manuscript bind --root ROOT --project PROJECT --json
research-hub manuscript rebind --root ROOT --project PROJECT --json
research-hub manuscript state --root ROOT --project PROJECT --json
research-hub manuscript impact --root ROOT --project PROJECT --json
research-hub manuscript audit --root ROOT --project PROJECT --check state|consistency|prose|candidate|docx|regression [--candidate PATH] [--before PATH] [--prose-diff] [--docx-mode default|clean-submission|clean-labeled|track-changes] --json
research-hub manuscript check --root ROOT --project PROJECT [--manuscript PATH] [--stage draft|revision|submission] [--companion PATH ...] [--response PATH] [--tracked PATH] [--bib PATH] [--highlights PATH] [--abstract PATH] --json
research-hub manuscript envelope --root ROOT --project PROJECT [--manuscript PATH] [--target SECTION] [--mode plan|draft|revise|proofread|review] [--task TEXT] [--companion PATH ...] [--max-tokens 4500] --json
research-hub manuscript verify-numbers --root ROOT --project PROJECT --mode strict_preservation|curated_salience [--before PATH] [--after PATH] [--reply-json PATH] [--source PATH ...] [--spine PATH] --json
research-hub manuscript ledger --root ROOT --project PROJECT --action init|sync|record-rule [--manuscript PATH] [--record-rule TEXT] [--rule-id ID] [--rule-kind KIND] [--rule-severity SEV] [--scope-roles ROLE ...] [--supersedes ID] [--extended-outline] [--force] --json
research-hub manuscript triad --root ROOT --project PROJECT [--clean-revision PATH] [--track-change-final PATH] [--response PATH] [--stage working-draft|final] --json
research-hub manuscript scoped-pass --root ROOT --project PROJECT [--manuscript PATH] [--target SECTION] [--target-blocks B ...] [--frozen-blocks B ...] [--mode plan|draft|revise|proofread|review] [--verification-mode auto|strict_preservation|curated_salience] [--task TEXT] [--companion PATH ...] [--ledger PATH] [--max-tokens 4500] [--outbound-guard] [--verify-reply PATH] [--pass-dir DIR] --json
research-hub manuscript apply-pass --root ROOT --project PROJECT --pass-dir DIR [--manuscript PATH] [--output PATH | --in-place] [--force] [--docx-mode track-changes|clean-replace] [--author NAME] [--allow-flatten] [--dry-run] --json
research-hub manuscript figure-style --root ROOT --project PROJECT [--paths PATH ...] [--min-width 900] --json
```

`manuscript scoped-pass` always invokes `run_scoped_manuscript_pass.py` in strictly offline `--backend envelope-only` mode (never calling external CLIs or `--cmd-template`) and checks `.paper/` authority before running. With `academic-writing-skills 2.0.0` (`2.0.1` tested pin), `manuscript check` runs unified stage/extension routing via `manuscript_check.py`, `manuscript apply-pass` performs fail-closed write-back verified against `pass_receipt.json` via `apply_verified_pass.py`, `manuscript figure-style` audits `.py` plotting scripts and `.png` images via `audit_figure_style.py`, and `paper-review` uses the de-personalized `advisor-strict-overlay.md`.

### `project submission-readiness` & `project submission-waiver`
Assess Tier B opt-in readiness across five pillars (`manuscript_binding`, `delivery_candidates`, `paper_memory`, `bibliography`, `run_receipts`) and manage explicit human waivers:

```bash
research-hub project submission-readiness --root ROOT --project PROJECT --json
research-hub project submission-waiver --root ROOT --project PROJECT --check-id CHECK_ID --action record|remove [--actor NAME] [--rationale TEXT] [--snapshot-fingerprint SHA256] --json
```

`submission-readiness` is strictly read-only (`publication_authorized: false`) and never modifies Tier A delivery preparation. `submission-waiver` requires an interactive terminal (or `X-Human-Token` over local HTTP) and binds waivers to the current `snapshot_fingerprint`. See [Workspace guide](workspace-guide.md) for REST endpoints.

### `project gates`, `project dependencies`, `project direction-review`, & `project research-plan`
Evaluate deterministic Stage 1–3 gates (`body_completeness`, claim-to-receipt grounding, 5-axis direction review, `design_brief.md`, and `Stage3ResearchPlan` v1.1) and manage acyclic `artifact_dependencies` for `stale / needs review` propagation:

```bash
research-hub project gates --root ROOT --project PROJECT --json
research-hub project direction-review --root ROOT --project PROJECT [--path PATH] --json
research-hub project research-plan --root ROOT --project PROJECT [--path PATH] --json
research-hub project dependencies --root ROOT --project PROJECT --action list|add|remove [--upstream-kind KIND --upstream-id ID --downstream-kind KIND --downstream-id ID --relation derived_from|cites|supports|renders|feeds|validates] [--dependency-id DEP_ID] --json
```
