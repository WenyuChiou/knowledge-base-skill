<!-- mcp-name: io.github.WenyuChiou/research-hub -->

# research-hub

**Local-First AI Research Workstation** — connect **Claude Code**, **Codex**, **Gemini**, **Antigravity**, **Cursor** ([AI Research Skills](https://github.com/WenyuChiou/ai-research-skills)) with **Zotero**, **Obsidian (+ Bases)**, **NotebookLM**, and human-reviewed drafts in a SQLite + SHA-256 ledger.

[繁體中文](README.zh-TW.md) · [Workspace guide](docs/workspace-guide.md) · [Setup](docs/setup.md) · [Architecture](docs/workspace-architecture.md) · [Changelog](CHANGELOG.md)

[![CI](https://github.com/WenyuChiou/research-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/WenyuChiou/research-hub/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/research-hub-pipeline.svg)](https://pypi.org/project/research-hub-pipeline/) [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml) [![MIT license](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

<a id="workspace-preview"></a>

**Literature · development build** [`21871af2`](https://github.com/WenyuChiou/research-hub/commit/21871af2776864fd018f551c3856f346406d590e). This is the running `review-demo` project. [Install this build](#preview-build) to match the screenshot. The PyPI release may look different.

[![Literature reader with Search workspace and Check DOI metadata](docs/images/workspace-ui.en.png)](docs/images/workspace-ui.en.png)

## Quick start

<a id="start-here"></a>

Install from [PyPI](https://pypi.org/project/research-hub-pipeline/) and launch the offline demo:

```sh
pip install -U research-hub-pipeline
research-hub open --demo
```

`open --demo` opens [http://127.0.0.1:8765/app/](http://127.0.0.1:8765/app/) on `~/research-hub-workspace` and adds samples only to a new or empty folder.

- **Path A — AI host only:** Load the [portable skill](skills/research-hub/) ([skill loading](docs/setup.md#installed-skill-files) · [host support](docs/ai-host-support.md)). No Hub installation, Zotero, Obsidian, or NotebookLM is required; Codex MCP is not release-verified. Ask: *"First request: Find papers on LLMs simulating human decisions with links, relevance, and reading limits."* Expect a source list in your host noting unknowns honestly.
- **Path B — Local workstation:** Requires Python 3.10+, Git, and a local browser. See the [reading desk](#workspace-preview). Both [result saving](docs/contracts/native-discovery-view.md) and [task handoff](docs/workspace-guide.md#writing-adapter-preview) write only to a selected destination and authorization.

<a id="preview-build"></a>

<details>
<summary>Install the pictured development build in a new folder (git clone)</summary>

Run the first block, then the block for your platform. The pinned checkout includes the compiled UI. Use an empty demo folder so existing projects stay separate.

```sh
git clone -c core.autocrlf=false https://github.com/WenyuChiou/research-hub.git
cd research-hub
git checkout --detach 21871af2776864fd018f551c3856f346406d590e
```

**macOS / Linux**

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -e .
./.venv/bin/python -m research_hub open --demo --root ./workspace-demo
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m research_hub open --demo --root ./workspace-demo
```

![Two starting paths: research in a compatible AI host without Hub, or install Hub to review saved sources and proposals; saving is not reading or approval.](docs/images/research-entry-paths.en.svg)

- **Options:** `--root`, `--port`, `--obsidian-vault`, `RESEARCH_HUB_WRITING_ADAPTER=/path|off`, `research-hub install --mcp --platform {claude-desktop,claude-code,cursor,antigravity,codex} --workspace-root <path> --dry-run`, and `research-hub workspace cleanup --root <path> --dry-run`.
- **Manual launch:** `python -m research_hub project demo --root ./workspace-demo --json` then `python -m research_hub serve --workspace --root ./workspace-demo`.
- See [capture details and hashes](docs/workspace-visual-provenance.json) and the [historical demo at `45c5fcc`](docs/readme-verification-history.md#source-demo-first-task-2026-11-07).

<a id="published-dashboard"></a>

- **Legacy HTML dashboard (`1.2.0`):** `pip install research-hub-pipeline==1.2.0` and `research-hub dashboard --sample` ([setup](docs/setup.md) · [tour](docs/dashboard-walkthrough.md)).

</details>

## How to use in 3 steps

<a id="first-run-checklist"></a>

1. Select `DEMO: floating-point reading and review outline` (`review-demo`) in **Projects**.
2. Open **Literature** and click **What Every Computer Scientist Should Know About Floating-Point Arithmetic**.
3. In the pictured build, search for `1991` in **Search workspace**. Check the result and press Enter. The demo DOI is `10.1145/103162.103163`. Expect **Unverified**, **Coverage unknown** and **No summary saved**. The demo papers have bibliographic data only.

## Features & workstation tour

| Page | Role in your workflow |
|---|---|
| **Overview** | Pipeline stepper, 4-tab visual studio, and Evidence Radar. |
| **Literature** | Reader, **Markdown** / CSV table, Matrix, Timeline, and triage. |
| **Evidence** | Read the passages behind a claim and record support, conflicts or gaps. |
| **Design & results** | Track methods, run receipts, limitations, and SHA-256 artifacts. |
| **Manuscript** | Manage **Word**, **LaTeX**, **Markdown** drafts, `.paper/`, and Writing adapter checks (tested with `2.0.1`). |
| **Review & delivery** | Inspect AI proposals (`awaiting_human`), Readiness, and export ZIPs. |

**Search workspace** opens local search. On a phone tap **Search**. Enter `Goldberg`, a DOI or `#tag` to find a paper in the current project. You can also switch projects and run commands. Keyboard users can press `Ctrl+K` or `⌘+K`.

**Checking a citation in the development build**

- **Check DOI metadata** sends only the selected DOI to Crossref and, if needed, OpenAlex when you click **Compare metadata**. Compare the returned DOI, title and year. This leaves the saved source unchanged.
- **Evidence → Review passage → Find exact quote** searches a linked source’s saved text or abstract. Compare the surrounding sentences. A matching quote alone cannot establish support. Saving your decision and reason requires local confirmation with `--human-approvals`.
- **Evidence → Import research files** in a new project previews the [three sample files](https://github.com/WenyuChiou/ai-research-skills/blob/codex/research-workflow-review/docs/examples.md#hub-file-check). After confirmation, the project’s `.paper/` keeps the original lists in `originals/`, attachments in `evidence/` and separate working copies. **Check imported files** compares the copies to the local SHA-256 record. A missing record leaves older imports unverified.

<details>
<summary>See local search and file checks</summary>

[![Search 1991 in review-demo](docs/images/showcase-search.en.png)](docs/images/showcase-search.en.png)

In the separate sample project all five copies match, yet four of its five claims still lack evidence. The other claim is a draft.

[![Checking the original lists, attachment and working copies](docs/images/showcase-import.en.png)](docs/images/showcase-import.en.png)

</details>

<details>
<summary>More screens from the same demo and build</summary>

[![Overview and evidence radar](docs/images/showcase-overview-radar.en.png)](docs/images/showcase-overview-radar.en.png)

[![Literature reader in dark mode](docs/images/showcase-dark-desk.en.png)](docs/images/showcase-dark-desk.en.png)

[![Literature matrix in dark mode](docs/images/showcase-dark-matrix.en.png)](docs/images/showcase-dark-matrix.en.png)

[![Manuscript without an installed writing adapter](docs/images/showcase-writing-tools.en.png)](docs/images/showcase-writing-tools.en.png)

[![Review and submission readiness](docs/images/showcase-submission-readiness.en.png)](docs/images/showcase-submission-readiness.en.png)

[![Setup without connected services](docs/images/showcase-settings-sync.en.png)](docs/images/showcase-settings-sync.en.png)

</details>

<details>
<summary>Workflow diagrams and historical artwork</summary>

[Historical ecosystem illustration](docs/images/hero-ecosystem.en.png)

![Workspace lifecycle diagram](docs/images/workspace-lifecycle.en.png)

![Writing handoff diagram](docs/images/workspace-writing.en.png)

</details>

## Integrations & AI workflow

<a id="connect-your-ai-host"></a>

| Integration | Quick setup (`Setup` or CLI) | Sync & output |
|---|---|---|
| **Zotero** | Save `ZOTERO_LIBRARY_ID` and `ZOTERO_API_KEY` | Dry-run preview and `[Research Hub] <Project>` sync |
| **Obsidian (+ Bases)** | Pass `--obsidian-vault` or set Vault in **Setup** | Export `.md` notes and `.base` views to `.research/exports/` |
| **NotebookLM** | [Browser setup](docs/setup.md) and `research-hub notebooklm login --auto-detect` | Build bounded source packs with `upload_receipt.json` |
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
