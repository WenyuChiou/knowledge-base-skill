<!-- mcp-name: io.github.WenyuChiou/research-hub -->

# research-hub

**Local-First AI Research Workstation** — connect **Claude Code**, **Codex**, **Gemini**, **Antigravity**, **Cursor** ([AI Research Skills](https://github.com/WenyuChiou/ai-research-skills)) with **Zotero**, **Obsidian (+ Bases)**, **NotebookLM**, and human-reviewed drafts in a SQLite + SHA-256 ledger.

[繁體中文](README.zh-TW.md) · [Workspace guide](docs/workspace-guide.md) · [Setup](docs/setup.md) · [Architecture](docs/workspace-architecture.md) · [Changelog](CHANGELOG.md)

[![CI](https://github.com/WenyuChiou/research-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/WenyuChiou/research-hub/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/research-hub-pipeline.svg)](https://pypi.org/project/research-hub-pipeline/) [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml) [![MIT license](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

![Research Hub ecosystem: AI agents, Reading Desk and Evidence Radar UI, and Zotero, Obsidian, NotebookLM sync.](docs/images/hero-ecosystem.en.png)

## Quick start

<a id="start-here"></a>
<a id="workspace-preview"></a>

Install from [PyPI](https://pypi.org/project/research-hub-pipeline/) and launch the offline demo:

```sh
pip install -U research-hub-pipeline
research-hub open --demo
```

`open --demo` opens [http://127.0.0.1:8765/app/](http://127.0.0.1:8765/app/) on `~/research-hub-workspace` without overwriting existing data; also supports `uvx research-hub-pipeline open --demo`.

- **Path A — AI host only:** Load the [portable skill](skills/research-hub/) ([skill loading](docs/setup.md#installed-skill-files) · [host support](docs/ai-host-support.md)). No Hub installation, Zotero, Obsidian, or NotebookLM is required; Codex MCP is not release-verified. Ask: *"First request: Find papers on LLMs simulating human decisions with links, relevance, and reading limits."* Expect a source list in your host noting unknowns honestly.
- **Path B — Local workstation:** Requires Python 3.10+, Git, and a local browser. Open the [visual preview](#workspace-preview) for sample papers, Matrix, and Evidence Radar; [result saving](docs/contracts/native-discovery-view.md) and [task handoff](docs/workspace-guide.md#writing-adapter-preview) write only to a selected destination and authorization.

<details>
<summary>Alternative: source install (`git clone`), launcher options & two-path diagram</summary>

![Two starting paths: research in a compatible AI host without Hub, or install Hub to review saved sources and proposals; saving is not reading or approval.](docs/images/research-entry-paths.en.svg)

```sh
git clone -c core.autocrlf=false https://github.com/WenyuChiou/research-hub.git
cd research-hub
```

**macOS / Linux**

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -e .
./.venv/bin/python -m research_hub open --demo
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m research_hub open --demo
```

- **Options:** `--root`, `--port`, `--obsidian-vault`, `RESEARCH_HUB_WRITING_ADAPTER=/path|off`, `research-hub install --mcp --platform {claude-desktop,claude-code,cursor,antigravity,codex} --workspace-root <path> --dry-run`, and `research-hub workspace cleanup --root <path> --dry-run`.
- **Manual launch:** `python -m research_hub project demo --root ./workspace-demo --json` then `python -m research_hub serve --workspace --root ./workspace-demo`.
- **Provenance:** Captured on Windows 11 (`v1.11.0` / `3622ceb`; historical demo baseline `45c5fcc`) against demo & showcase fixtures; see [visual provenance](docs/workspace-visual-provenance.json) and [verification history](docs/readme-verification-history.md#source-demo-first-task-2026-11-07).

<a id="published-dashboard"></a>

- **Legacy HTML dashboard (`1.2.0`):** `pip install research-hub-pipeline==1.2.0` and `research-hub dashboard --sample` ([setup](docs/setup.md) · [tour](docs/dashboard-walkthrough.md)).

</details>

## How to use in 3 steps

<a id="first-run-checklist"></a>

1. Select `DEMO: floating-point reading and review outline` (`review-demo`) in **Projects**.
2. Open **Literature** and click **What Every Computer Scientist Should Know About Floating-Point Arithmetic**.
3. Confirm DOI `10.1145/103162.103163` shows **Unverified**, **Coverage unknown**, and **No summary saved**; try **Master table**, **Matrix**, `Ctrl+K`, or `?`, then see [bring your own project](docs/workspace-guide.md#bring-your-own-project).

## Features & workstation tour

| Page | Role in your workflow |
|---|---|
| **Overview** | Pipeline stepper, 4-tab visual studio, and Evidence Radar. |
| **Literature** | Reader, **Markdown** / CSV table, Matrix, Timeline, and triage. |
| **Evidence** | Bind claims to verified sources and flag single-source gaps. |
| **Design & results** | Track methods, run receipts, limitations, and SHA-256 artifacts. |
| **Manuscript** | Manage **Word**, **LaTeX**, **Markdown** drafts, `.paper/`, and Writing adapter checks (`1.8.0`–`2.3.0` compatible; screenshot baseline `1.8.0`). |
| **Review & delivery** | Inspect AI proposals (`awaiting_human`), Readiness, and export ZIPs. |

[![Research Hub Light Mode Literature Reading Desk](docs/images/workspace-ui.en.png)](docs/images/workspace-ui.en.png)

<details>
<summary>More screenshots & diagrams (`2880×1800`): Radar, Dark Desk, Writing (1.8.0 baseline), Readiness, Matrix, Settings & Flows</summary>

[![Overview and Evidence Radar](docs/images/showcase-overview-radar.en.png)](docs/images/showcase-overview-radar.en.png)

[![Dark Mode Literature Reading Desk](docs/images/showcase-dark-desk.en.png)](docs/images/showcase-dark-desk.en.png)

[![Manuscript Writing Tools (1.8.0 baseline)](docs/images/showcase-v170-writing-tools.en.png)](docs/images/showcase-v170-writing-tools.en.png)

[![Submission Readiness Panel](docs/images/showcase-v170-submission-readiness.en.png)](docs/images/showcase-v170-submission-readiness.en.png)

[![Dark Mode Literature Matrix](docs/images/showcase-dark-matrix.en.png)](docs/images/showcase-dark-matrix.en.png)

[![Settings and Sync Center](docs/images/showcase-settings-sync.en.png)](docs/images/showcase-settings-sync.en.png)

![Workspace lifecycle diagram](docs/images/workspace-lifecycle.en.png)

![Writing handoff diagram](docs/images/workspace-writing.en.png)

</details>

## Integrations & AI workflow

<a id="connect-your-ai-host"></a>

| Integration | Quick setup (`⚙ Settings` or CLI) | Sync & output |
|---|---|---|
| **Zotero** | Save `ZOTERO_LIBRARY_ID` and `ZOTERO_API_KEY` | Dry-run preview and `[Research Hub] <Project>` sync |
| **Obsidian (+ Bases)** | Pass `--obsidian-vault` or set Vault in **Settings** | Export `.md` notes and `.base` views to `.research/exports/` |
| **NotebookLM** | `notebooklm login --auto-detect` or `state.json` | Build bounded source packs with `upload_receipt.json` |
| **MCP, WebMCP & Export** | Connect [MCP / WebMCP](docs/ai-integrations.md) or **Agent Handoff** | Query flows, curate collections, or export APA / BibTeX / RIS / CSL |

- **Honest boundaries:** Resolvable DOIs never prove claim support; unparsed PDFs and translations never count as full-text reading.
- **Stage 4–6 & citation verification (`v1.13.0`):** Isolate edits (`context check-scope`), record receipts (`context record-run`), verify `.paper/claims.yml` ↔ `.paper/figures.yml` (`--strict`), and run 4-mode manuscript citation verification & Zotero/Obsidian clean sync (`context verify-citations`, `context sync-citations`).
- **Human review:** **Portable handoff** and **Connected Codex** stage proposals as `awaiting_human` before export; see [paper-summarize](skills/paper-summarize/) ([CLI](docs/cli-reference.md#native-authored-source-summaries) · [contract](docs/native-source-summary.md) · [reader guide](src/research_hub/skills_data/research-hub/references/native-discovery-export.md)).

## Documentation & configuration

<a id="credential-reference"></a>
<details>
<summary>Environment variables & optional extras (`research-hub doctor`)</summary>

Run `research-hub doctor` to inspect connections. Optional extras: Researcher / Humanities (`[playwright,secrets]`), Analyst / Internal KM (`[import,secrets]`).

<!-- env-vars-table-start -->

| Name | Required | Purpose |
|---|---|---|
| `ZOTERO_API_KEY` | Zotero only | Zotero API authentication |
| `ZOTERO_LIBRARY_ID` | Zotero only | Zotero library identifier |
| `SEMANTIC_SCHOLAR_API_KEY` | no | Optional search API key |
| `SEMANTIC_SCHOLAR_RPS` | no | Optional search request-rate override |
| `TAVILY_API_KEY` | no | Optional web search backend |
| `BRAVE_API_KEY` | no | Optional web search backend |

<!-- env-vars-table-end -->

</details>

- **Guides:** [Workspace guide](docs/workspace-guide.md) · [Architecture](docs/workspace-architecture.md) · [CLI](docs/cli-reference.md) · [MCP tools](docs/mcp-tools.md) · [Stable API](docs/stable-api.md) · [Capability baseline](docs/capability-baseline.md)
- **Project:** [Changelog](CHANGELOG.md) · [Upgrade](UPGRADE.md) · [Verification history](docs/readme-verification-history.md) · [Contributing](CONTRIBUTING.md) · [Releasing](docs/RELEASING.md) · [MIT License](LICENSE)
