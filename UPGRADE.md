# Upgrade Guide

**For any recent upgrade the path is just:**

```bash
pip install -U research-hub-pipeline
research-hub doctor
```

Per-release migration steps (when a release needs one) live in the
[CHANGELOG](CHANGELOG.md) under each version's entry — search the
CHANGELOG for "Migration" / "migrate". The CHANGELOG is the
authoritative, always-current source; this file is the cross-major
backup checklist + a historical appendix for very old releases.

> **Backup first.** Before any upgrade that crosses a major version: copy your `~/.research_hub/` config dir AND your vault's `.research_hub/` dir somewhere safe. The vault `.md` files don't need backup (they're never destructively modified by upgrades).

## Unreleased citation sync changes

Preview the proposed changes and candidate IDs. Pass the approved IDs again with
`--approve-candidates` (MCP `approve_candidates`) on the apply call. The
enrichment file cannot approve its own suggestions. Existing clients that send
only `dry_run=False` now receive a preview. Request writes with `apply=True`
after review. An explicit dry run always wins.

## v1.7 -> v1.13

### Released through v1.13.0 (Tested Writing 2.0.1 Pin, Analysis Verifier & 4-Mode Citation Sync)

- Upgrade directly with `pip install -U research-hub-pipeline` (no manual migration for existing vaults, SQLite workspace ledgers, or `.research/` manifests).
- **Writing adapter (`2.0.1` tested pin):** Auto-discovery inspects local `adapter.json` SHA-256 manifests. The CI-tested baseline in [`docs/workspace-writing-source.json`](docs/workspace-writing-source.json) is `academic-writing-skills` `2.0.1` (`92485abbfd94db239d57dd8f817cc921984b0179`, manifest SHA-256 `47a0d0cbc7509f003b876188ad24cb9b4ab91a6da5b92a4452d0a3a94cacbe6c`); newer upstream releases such as `v2.3.0` are not separately exercised by `research-hub` CI.
- **`v1.13.0` 4-mode citation verification & clean sync:** Run `research-hub context verify-citations` / `research-hub context sync-citations` (or MCP `verify_manuscript_citations` / `sync_manuscript_citations`) across standalone `.paper/`, Obsidian-only, Zotero-only, or Zotero + Obsidian workflows (`--clean` removes generated artifacts safely).

## v1.6 -> v1.7

### Released in v1.7.0 (Writing 1.8.0 Integration & Opt-In Submission Readiness)

- Upgrade directly with `pip install -U research-hub-pipeline` (existing vaults, SQLite workspace ledgers, and workflow state need no automatic migration).
- **Optional writing adapter upgraded to `academic-writing-skills 1.8.0`:** If you configure `RESEARCH_HUB_WRITING_ADAPTER`, update your detached producer checkout to commit `e8bebcef31dcb646a1115b04e1148ef4e90c3469` (manifest SHA-256 `2308adfbd6349087c891e3dd73a07ff1acbd75b63cd7aafb66db663b9447d780`) and re-run `build_adapter_bundle.py --check` to enable `manuscript ledger`, `manuscript triad`, `manuscript scoped-pass`, and `audit --before` / `--prose-diff` / `--docx-mode`.
- **Opt-in Tier B Submission Readiness & Waivers:** `research-hub project submission-readiness` and the **Submission Readiness** panel in **Review & delivery** perform strictly read-only 5-pillar assessments (`publication_authorized: false`). Human-gated waivers (`project submission-waiver`) are stored per project in `submission_waivers.json`, bind to the current `snapshot_fingerprint`, go stale automatically on input changes, and never alter Tier A `prepare_delivery()` approval requirements.

## v1.2 -> v1.3

### Released in v1.3.0 (Visual Research Workstation, Sync Hub & AI Assistant Console)

- Upgrade directly with `pip install -U research-hub-pipeline` (no automatic migration of existing vaults or workflow state).
- Launch the interactive workstation with `research-hub open` (or `--demo` for offline sample projects), optionally passing `--obsidian-vault <vault>` or configuring Vault / Zotero / NotebookLM inside **`⚙ Settings → Connections & Sync`**.
- **Explicit Zotero credential precedence (`1.3.0`):** Credentials saved inside `config.json` via the Settings panel now override ambient `ZOTERO_API_KEY` / `ZOTERO_LIBRARY_ID` environment variables instead of being shadowed by them.
- **NotebookLM upgrade (`notebooklm-py==0.8.6`):** Re-authenticate via **`⚙ Settings → Connections & Sync`** or `research-hub setup` / `notebooklm login --auto-detect` if an older `state.json` Google session has expired.
- **Historical provenance retained:** Prior preview snapshot `dda3cee30f43e7eca658bfeb9b20aac35ec19ce8` ([PR #135](https://github.com/WenyuChiou/research-hub/pull/135)) and public writing adapter producer commit `bc15e29e976cd6ade3484aeaa4f1230444697f8a` ([academic-writing-skills PR #17](https://github.com/WenyuChiou/academic-writing-skills/pull/17), configured via `RESEARCH_HUB_WRITING_ADAPTER`) remain documented; SQLite workspace receipts and `.research_hub/` vaults remain independent authorities.

### Published v1.2 workflow migration

- Existing research data needs no migration.
- Workflow state schema 1.0 is still readable. Run
  `research-hub workflow migrate --state .research/workflow_state.yml --json`
  to preview, then repeat with `--apply` to create a backup and write schema
  1.1. Recording decisions and resuming require schema 1.1.
- The public agent harness is optional. Configure `RESEARCH_HUB_AGENT_POLICY`
  only after installing `agent-collab-harness` v0.4.x; a configured but
  unavailable harness fails closed by design.

## v0.89 → v0.95

- **v0.89.1**: `research-hub vault rebuild-overviews --force` once to
  refresh `_HOME.md`'s dashboard link (HTTP, iOS-friendly).
- **v0.90.0**: no migration. Silent-failure breadcrumbs +
  resource-leak + dashboard-injection fixes are transparent.
- **v0.91.0**: hidden state files (`clusters.yaml`,
  `dedup_index.json`, `manifest.jsonl`) gained a `schema_version`
  field — old files load fine (treated as 1.0); no action needed.
  Third-party tools parsing those files: see
  [docs/file-formats.md](docs/file-formats.md).
- **v0.95.0**: dependency upper bounds tightened. If you pin
  transitive deps, reconcile against `constraints.txt`. Windows:
  config/secret files are now ACL-restricted to your user on first
  write (no action needed).
- **v0.95.0rc2 — BREAKING (behavioural), fit_check fail-closed**:
  the literature authenticity gate makes `fit_check`
  **fail-closed**. Previously, if no LLM relevance judge was on
  PATH, an `auto`/`ingest` run that requested fit-check kept ALL
  papers (silent fail-open). Now those papers are **quarantined**
  (`relevance_unjudged`), not ingested. Action: either run with
  `--no-fit-check` (explicit, unchanged behaviour), or configure
  an LLM CLI (`claude`/`codex`/`gemini`) so fit-check can score,
  then `research-hub quarantine list` → `restore` anything wrongly
  held. A genuinely unresolvable DOI / failed `doi.org` HEAD also
  now quarantines (`doi_unresolved` / `doi_check_unavailable`)
  rather than entering the vault — inspect with `quarantine show`.
  CLI/MCP renames are non-breaking: old names keep working as
  warning-emitting wrappers and are retained for the whole 1.x
  line — removed no earlier than the next major (v2.0.0). See
  `docs/stable-api.md`.

Older version-specific sections below are kept for anyone upgrading
from a pre-v0.30 release; most users never need them.

---

---

## Quick path: upgrading from v0.28 or v0.29

```bash
pip install -U research-hub-pipeline
research-hub doctor
```

That's it. v0.30 only adds; nothing breaks. New since v0.29:

- `pipeline.py` Zotero collection routing now respects per-cluster `zotero_collection_key` (was ignored). If you bound a cluster to a specific Zotero collection but papers were going to your default collection, the next ingest will route correctly. **No manual fix needed** — existing papers stay where they are; only future ingests change.
- All MCP tools now reject path-traversal slugs (`../etc`). If you had any tooling that passed slug strings through unchecked, it'll now error with `ValidationError`. Fix: pass clean slugs.
- Dashboard now requires CSRF token + Origin check on `/api/exec`. Browsers handle this automatically when loading from `/`. Custom HTTP clients hitting `/api/exec` directly need to read `X-CSRF-Token` from the page meta tag and send it back.
- Config files now `chmod 600` (POSIX). If you have weird file ownership issues post-upgrade, `chmod 600 ~/.config/research-hub/config.json` manually.

---

## Upgrading from v0.20–v0.27

You're upgrading across the **anti-RAG crystals shift** (v0.28) and the **onboarding UX rework** (v0.29).

### Step 1 — install + run doctor

```bash
pip install -U research-hub-pipeline
research-hub doctor
```

If `doctor` reports `[XX] config: not found`, your config is in a legacy location. Run `research-hub init` to migrate; the wizard detects existing vaults and writes a fresh config without overwriting your data.

### Step 2 — new commands available

- `research-hub where` — quick "where's my stuff" status (<0.1s)
- `research-hub install --mcp` — auto-write Claude Desktop MCP config
- `research-hub crystal emit/apply/list/read/check` — pre-computed Q→A for clusters
- `research-hub clusters analyze --split-suggestion` — auto-suggest sub-topics for big clusters
- `research-hub serve --dashboard` — live HTTP dashboard with direct execution

### Step 3 — generate crystals (optional but recommended)

If you have a stable cluster you query often:

```bash
research-hub crystal emit --cluster <slug> > /tmp/prompt.md
# Feed prompt.md to Claude/GPT/Gemini, save the response as crystals.json
research-hub crystal apply --cluster <slug> --scored crystals.json
```

After this, AI agents querying your cluster get pre-written ~100-word answers (~30× token compression). See [docs/anti-rag.md](docs/anti-rag.md).

### Step 4 — refresh Obsidian graph colors

```bash
research-hub vault graph-colors --refresh
```

v0.27 added 14 graph color groups (5 cluster paths + 9 label tags). The refresh writes to `.obsidian/graph.json` non-destructively (preserves your other settings).

---

## Upgrading from v0.10–v0.19

You're crossing **all** the breaking-ish changes. The most important ones:

### Changes you may notice

| Change | Released in | Effect |
|---|---|---|
| `topic_cluster:` frontmatter as primary cluster membership | v0.20 | Older papers without this field still work via folder-name fallback |
| Labels canonicalized to 9 values | v0.21 | Old free-form labels still readable; `paper prune` migrates to canonical |
| Dedup index extended with title-norm key | v0.22 | Auto-rebuilt on first run; old DOI-only entries preserved |
| Vault layout: `raw/<cluster>/`, `hub/<cluster>/`, `topics/<cluster>/` | v0.20 | Old flat `raw/` still readable; new ingests use cluster subdirs |
| Config moves to `platformdirs` location | v0.18 | Old config auto-detected and migrated by `research-hub init` |
| MCP server (`research-hub-mcp` entry) | v0.15 | Optional dep `[mcp]`; install via `pip install research-hub-pipeline[mcp]` |

### Recommended migration sequence

```bash
# 1. Backup
cp -r ~/.research_hub ~/.research_hub.bak.v0.10
cp -r <your-vault>/.research_hub <your-vault>/.research_hub.bak.v0.10

# 2. Upgrade
pip install -U research-hub-pipeline

# 3. Run init in --reconfigure mode (interactive; preserves vault data)
research-hub init --reconfigure

# 4. Health check
research-hub doctor

# 5. Rebuild dedup index (DOIs + titles)
research-hub dedup rebuild

# 6. Refresh dashboard + graph
research-hub dashboard
research-hub vault graph-colors --refresh

# 7. (Optional) Generate crystals for your most-queried clusters
research-hub crystal emit --cluster <slug> > prompt.md
# ... feed to your AI, save as crystals.json
research-hub crystal apply --cluster <slug> --scored crystals.json
```

### What CAN break going from v0.10–v0.19 → v0.30

- **Custom scripts** that imported internal modules at the old paths. v0.30 split `cli.py` and `mcp_server.py` into packages. Public APIs preserved (`from research_hub.cli import main`, `from research_hub.mcp_server import main, mcp`), but if you imported internal helpers like `from research_hub.cli import _build_clusters_parser`, those moved. Update imports as needed.
- **Custom MCP tool wrappers** that didn't pass slug strings through validation will now hit `ValidationError` when called with non-slug-shaped input. Fix: clean the input or use `research_hub.security.validate_slug()` explicitly.
- **Direct edits to `.research_hub/clusters.yaml`** that used the old `collection_id` key (instead of `zotero_collection_key`) will be silently ignored. Re-run `research-hub clusters bind --slug X --zotero KEY` to set it via CLI.

### What CANNOT break

- Your `.md` paper notes — never destructively modified by upgrades
- Your Obsidian vault structure — research-hub writes alongside, never overwrites
- Your Zotero library — research-hub creates items, never deletes

---

## Upgrading from v0.1–v0.9

Treat as a fresh install. The schema differences are large and we don't guarantee data migration paths back this far.

```bash
# 1. Save your old vault somewhere safe
mv ~/knowledge-base ~/knowledge-base.v0.5

# 2. Fresh install
pip install -U research-hub-pipeline
research-hub init  # creates new vault

# 3. Re-import papers from Zotero one cluster at a time:
#    - in Zotero, list papers in a collection
#    - for each paper, get the DOI
#    - research-hub add <DOI> --cluster <new-slug>

# 4. Old vault remains read-only; you can browse it in Obsidian as a reference
```

If you have <50 papers, just re-ingest. If you have hundreds, contact via [issues](https://github.com/WenyuChiou/research-hub/issues) for a custom migration script.

---

## Rollback procedure

If a v0.30 upgrade goes wrong:

```bash
# 1. Pin to a known-good earlier version
pip install research-hub-pipeline==0.29.0

# 2. Restore the .research_hub config you backed up
cp -r ~/.research_hub.bak.v0.10 ~/.research_hub
cp -r <vault>/.research_hub.bak.v0.10 <vault>/.research_hub

# 3. Verify
research-hub doctor
```

Vault data (the `.md` files) doesn't need rollback — it's never destructively modified.

---

## Reporting upgrade problems

If something breaks: open an issue at https://github.com/WenyuChiou/research-hub/issues with:

1. Old version (`pip show research-hub-pipeline | grep Version` before the upgrade, or check `~/.research_hub/config.json` `__version__` field)
2. New version (`research-hub --version`)
3. The exact error message + traceback
4. Output of `research-hub doctor`
5. Output of `research-hub where`

We aim to keep upgrade paths working even across many minor versions; if yours doesn't, we want to fix it.
