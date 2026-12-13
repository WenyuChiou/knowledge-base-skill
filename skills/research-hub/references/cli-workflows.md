# research-hub CLI & Headless Workflows Reference

Use this reference when an authorized Hub CLI workflow is explicitly selected, when no interactive AI host search tool is available, or for vault/library maintenance.

For interactive AI hosts (Claude Code, Codex, Gemini CLI, Cursor), prefer **host-native search & reading** -> **`research-hub ingest`** / **`project record`** -> **`paper-summarize`** -> **`notebooklm`**.

## Setup & Destination Checks

Only run setup when using Hub storage or external integrations:

```bash
pip install research-hub-pipeline[playwright,secrets]
research-hub setup --persona researcher   # or analyst | humanities | internal
research-hub doctor
```

For local files without Zotero:

```bash
pip install research-hub-pipeline[import,secrets]
research-hub setup --persona analyst
research-hub import-folder ./papers --cluster my-local-review
```

Missing credentials adapt per selected destination:
- **Interactive Workspace UI (`research-hub serve --workspace`):** Open the bottom-left **Integrations & setup** panel to save encrypted API keys (Zotero API key/Library ID, Unpaywall email, Semantic Scholar API key, stored with `secret_box` `0600` ACLs), run live Zotero/NotebookLM checks, trigger or import NotebookLM browser logins, recover automatically on idle restarts (`refreshSessionTokens`), and copy or download `#288` portable Markdown summaries from the Literature reader.
- **Missing Zotero:** use `import-folder`, `research-hub open --demo`, configure credentials in **Integrations & setup**, or set `ZOTERO_API_KEY` / `ZOTERO_LIBRARY_ID` (`ZoteroDualClient` auto-retries the local API after transient disconnects).
- **Missing NotebookLM auth:** pass `--no-nlm`, use **Integrations & setup** in `--workspace` (`browser_window`, `browser_cookies`, or `import_state`), or run `research-hub notebooklm login --auto-detect` (expired PSIDTS cookies refresh automatically during `ensure_session_health` checks).
- **Missing LLM CLI for batch relevance/summary:** pass `--no-fit-check` or use host-native evaluation/summarization instead of spawning a subprocess CLI (`claude`, `codex`, `gemini`, `opencode`, `aichat`, `cursor`).

## Headless / Batch CLI Discovery (`auto` & `discover`)

Use `auto` or `discover` only when the researcher explicitly asks for CLI-managed search or no interactive AI host is driving discovery:

```bash
research-hub plan "TOPIC"
research-hub auto "TOPIC" --max-papers 3 --no-nlm
research-hub auto "TOPIC" --max-papers 3 --no-nlm --no-fit-check
research-hub auto "TOPIC" --max-papers 3 --no-nlm --llm-cli codex
```

Interactive two-phase discovery with external relevance scoring:

```bash
research-hub discover new --cluster project-topic --query "agent-based modeling flood adaptation"
# -> emits search results + a fit-check scoring prompt; stashes state

# Evaluate the emitted prompt in your host or chosen AI, then apply:
research-hub discover continue --cluster project-topic --scored scores.json
```

`research-hub fit-check emit --cluster project-topic --candidates candidates.json` (plus `apply`/`audit`/`drift`) exposes the underlying gates separately; `discover variants` widens recall before narrowing.

## Local Folder Import & Synthesis

```bash
research-hub import-folder ./sources --cluster project-topic
research-hub open
research-hub crystal emit --cluster project-topic
research-hub synthesize --cluster project-topic --graph-colors
```

Run `synthesize` after per-paper notes are populated; it reads cluster memory and paper summaries to refresh Obsidian overview notes.

## Workspace Fast-Path & Batch CLI (`open`, `bootstrap`, `curate-batch`, `screen-batch`)

`cli_entry.py` dispatches `open`, `project bootstrap`, `source curate-batch`, and `source screen-batch` directly without importing the legacy `research_hub.cli` module:

```bash
# Open visual workspace in ~/research-hub-workspace (seeds offline demo projects only if empty)
research-hub open --demo
research-hub open --root ./my-ws --port 8766 --no-browser

# One-shot topic bootstrap (1..500 char topic, limit 1..15, OpenAlex -> Crossref fallback)
research-hub project bootstrap --root ./my-ws --project my-proj --topic "flood surrogate" --limit 8 --dry-run --json
research-hub project bootstrap --root ./my-ws --project my-proj --topic "flood surrogate" --limit 8 --json

# Atomic batch curation / screening (1..50 items, JSON file <= 2,100,000 bytes)
research-hub source curate-batch --root ./my-ws --project my-proj --file curate.json --expected-revision REV --json
research-hub source screen-batch --root ./my-ws --project my-proj --file screen.json --expected-revision REV --json
```

For `curate-batch` and `screen-batch`, `--file` accepts either a JSON array of items or `{"items": [...], "expected_revision": "..."}`; `--expected-revision` overrides or supplies the optimistic concurrency digest.

## Cluster Memory & Vault Maintenance

```bash
research-hub memory list --cluster project-topic
research-hub memory read --cluster project-topic
research-hub memory emit --cluster project-topic
research-hub memory apply --cluster project-topic --scored memory.json

research-hub doctor --autofix
research-hub tidy
research-hub clusters rebind --emit
research-hub cleanup --all
```

## MCP Server & Host Skill Installers

MCP config for compatible STDIO hosts (or use `research-hub-mcp --root <path>` to pin `RESEARCH_HUB_WORKSPACE_ROOT` to an existing non-symlink workspace directory):

```json
{ "mcpServers": { "research-hub": { "command": "research-hub-mcp", "args": ["--root", "/path/to/workspace"] } } }
```

Loopback HTTP / SSE transport options (`stdio` wraps stdout with `_StdioProtocolGuard` to keep JSON-RPC clean; HTTP modes bind loopback hosts only):

```bash
research-hub serve --mcp-transport stdio
research-hub serve --mcp-transport streamable-http --port 8000
research-hub serve --mcp-transport sse --port 8000
research-hub-mcp --root /path/to/workspace --transport stdio
```

Auto-configure MCP server connections (`claude-desktop` default, `claude-code`, `cursor`, `antigravity`, `codex`):

```bash
research-hub install --mcp --platform claude-desktop --dry-run
research-hub install --mcp --platform claude-code
research-hub install --mcp --platform cursor
research-hub install --mcp --platform antigravity
research-hub install --mcp --platform codex
```

Built-in platform skill installers (`antigravity` installs to `~/.agents/skills/`):

```bash
research-hub install --platform claude-code
research-hub install --platform codex
research-hub install --platform cursor
research-hub install --platform gemini
research-hub install --platform antigravity
```

For hosts without a built-in installer (such as Hermes or OpenClaw), copy `skills/<name>/` manually or connect over MCP/REST.
