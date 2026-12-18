<!-- mcp-name: io.github.WenyuChiou/research-hub -->

# research-hub

**本機優先的 AI 研究工作站（Local-First Research Workstation）** —— 串聯 **Claude Code**、**Codex**、**Gemini**、**Antigravity**、**Cursor**（[AI Research Skills](https://github.com/WenyuChiou/ai-research-skills)）與 **Zotero**、**Obsidian（含 Bases）**、**NotebookLM**，把文獻、證據與人工審核收斂於 SQLite ＋ SHA-256 帳本。

繁體中文 · [English](README.md) · [工作區指南](docs/workspace-guide.zh-TW.md) · [安裝](docs/setup.md) · [架構](docs/workspace-architecture.md) · [版本紀錄](CHANGELOG.md)

[![CI](https://github.com/WenyuChiou/research-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/WenyuChiou/research-hub/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/research-hub-pipeline.svg)](https://pypi.org/project/research-hub-pipeline/) [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml) [![MIT 授權](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

![Research Hub 生態系：左側 AI 代理協作，中央文獻閱讀臺與證據盲點雷達，右側 Zotero、Obsidian、NotebookLM 同步。](docs/images/hero-ecosystem.zh-TW.png)

## 30 秒快速開始

<a id="start-here"></a>
<a id="workspace-preview"></a>

從 [PyPI](https://pypi.org/project/research-hub-pipeline/) 安裝並啟動離線示範：

```sh
pip install -U research-hub-pipeline
research-hub open --demo
```

`open --demo` 會於 `~/research-hub-workspace` 開啟 [http://127.0.0.1:8765/app/](http://127.0.0.1:8765/app/) 而不覆蓋既有資料；亦支援 `uvx research-hub-pipeline open --demo`。

- **路線 A — 僅用 AI 主機：** 載入[可攜式技能](skills/research-hub/)（[技能載入](docs/setup.md#installed-skill-files) · [主機支援](docs/ai-host-support.md)）。不需要安裝 Hub，也不需要 Zotero、Obsidian 或 NotebookLM；Codex MCP 尚未通過版本發布驗證。試問：「*第一個請求：找 LLM 模擬人類決策的論文，附上連結、相關性與閱讀限制。*」預期在主機中取得來源清單並標明未知項。
- **路線 B — 本機工作站：** 需 Python 3.10+、Git 及本機瀏覽器。開啟上方[工作臺預覽](#workspace-preview)瀏覽範例書目、矩陣與盲點雷達；[成果保存](docs/contracts/native-discovery-view.md)與[任務交接](docs/workspace-guide.zh-TW.md#writing-adapter-preview)僅寫入選定目的地與授權範圍。

<details>
<summary>進階：從原始碼安裝（`git clone`）、啟動參數與雙路徑示意圖</summary>

![兩個起點：在工具可用的相容 AI 主機中研究，不必安裝 Hub；或安裝 Hub，檢視已保存來源與提案。任務交接是選用步驟。由人檢視來源與證據；保存不等於閱讀或核准，也不會自動發布。](docs/images/research-entry-paths.zh-TW.svg)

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

- **啟動與 MCP 選項：** 支援 `--root`、`--port`、`--obsidian-vault`、`RESEARCH_HUB_WRITING_ADAPTER=/path|off`、`research-hub install --mcp --platform {claude-desktop,claude-code,cursor,antigravity,codex} --workspace-root <path> --dry-run`，以及 `research-hub workspace cleanup --root <path> --dry-run`。
- **手動啟動：** 先執行 `python -m research_hub project demo --root ./workspace-demo --json`，再執行 `python -m research_hub serve --workspace --root ./workspace-demo`。
- **畫面出處：** 擷取自 Windows 11（`v1.11.0`／`3622ceb`；歷史示範基線 `45c5fcc`）離線示範與展示範例；詳見[視覺資產來源](docs/workspace-visual-provenance.json)與[驗證與歷史紀錄](docs/readme-verification-history.md#source-demo-first-task-2026-11-07)。

<a id="published-dashboard"></a>

- **舊版靜態儀錶板（`1.2.0`）：** `pip install research-hub-pipeline==1.2.0` 並執行 `research-hub dashboard --sample`（[安裝指南](docs/setup.md) · [導覽](docs/dashboard-walkthrough.md)）。

</details>

## 三步驟上手使用

<a id="first-run-checklist"></a>

1. 在**專案**選擇 `DEMO: floating-point reading and review outline`（`review-demo`），需要時於左下角切換 `繁 / 简 / EN`。
2. 開啟**文獻**並點選 **What Every Computer Scientist Should Know About Floating-Point Arithmetic**。
3. 確認 DOI `10.1145/103162.103163` 顯示**尚未驗證**、**範圍未知**與**尚未保存摘要**；試用**總表**、**矩陣**、`Ctrl+K`、`]` 或 `?`，之後可參考[使用自己的專案](docs/workspace-guide.zh-TW.md#使用自己的專案)。

## 核心功能與實機畫面

| 頁面 | 在研究流程中的分工 |
|---|---|
| **研究總覽** | 顯示四階段進度條、四分頁智慧圖表與證據雷達。 |
| **文獻** | 提供閱讀臺、**Markdown**／CSV 總表、矩陣、時間軸與分流。 |
| **證據** | 將主張綁定已驗證來源，標記單一來源缺口。 |
| **設計與結果** | 追蹤方法、執行收據、研究限制與 SHA-256 產物。 |
| **論文** | 管理 **Word**、**LaTeX**、**Markdown** 稿件、`.paper/` 與 Writing 介接檢查（相容 `1.8.0`–`2.3.0`；截圖基線 `1.8.0`）。 |
| **審閱與交付** | 審核 AI 提案（`awaiting_human`）、整備清單與交付 ZIP。 |

[![Research Hub 淺色模式文獻閱讀工作臺](docs/images/workspace-ui.zh-TW.png)](docs/images/workspace-ui.zh-TW.png)

<details>
<summary>更多實機畫面與架構圖（`2880×1800`）：總覽雷達、深色閱讀臺、Writing（1.8.0 基線）、整備清單、矩陣、同步與流程</summary>

[![淺色模式研究總覽與證據盲點雷達](docs/images/showcase-overview-radar.zh-TW.png)](docs/images/showcase-overview-radar.zh-TW.png)

[![深色模式文獻閱讀工作臺](docs/images/showcase-dark-desk.zh-TW.png)](docs/images/showcase-dark-desk.zh-TW.png)

[![論文頁面 Writing 工具（1.8.0 截圖基線）](docs/images/showcase-v170-writing-tools.en.png)](docs/images/showcase-v170-writing-tools.en.png)

[![審閱與交付投稿整備清單](docs/images/showcase-v170-submission-readiness.en.png)](docs/images/showcase-v170-submission-readiness.en.png)

[![深色模式文獻交叉矩陣](docs/images/showcase-dark-matrix.zh-TW.png)](docs/images/showcase-dark-matrix.zh-TW.png)

[![設定中心與同步中樞](docs/images/showcase-settings-sync.zh-TW.png)](docs/images/showcase-settings-sync.zh-TW.png)

![研究生命週期概念圖](docs/images/workspace-lifecycle.zh-TW.png)

![寫作交接概念圖](docs/images/workspace-writing.zh-TW.png)

</details>

## 外部工具整合與 AI 協作

<a id="connect-your-ai-host"></a>

| 整合項目 | 快速設定（`⚙ 設定` 或 CLI） | 同步與輸出 |
|---|---|---|
| **Zotero** | 儲存 `ZOTERO_LIBRARY_ID` 與 `ZOTERO_API_KEY` | Dry-run 預覽並同步 `[Research Hub] <專案名稱>` |
| **Obsidian（＋ Bases）** | 帶入 `--obsidian-vault` 或於**設定**填寫 Vault | 於 `.research/exports/` 產生 `.md` 與 `.base` |
| **NotebookLM** | `notebooklm login --auto-detect` 或 `state.json` | 建立限定來源包並產生 `upload_receipt.json` |
| **MCP、WebMCP 與匯出** | 掛載 [MCP／WebMCP](docs/ai-integrations.md) 或使用**代理交接** | 查詢流程、整理文獻庫或匯出 APA / BibTeX / RIS / CSL |

- **誠實邊界：** DOI 可解析不等於支持主張；未讀取的 PDF 與並列翻譯不計入全文精讀。
- **Stage 4–6 溯源與引文驗證（`v1.13.0`）：** 以 `context check-scope` 隔離改動、`context record-run` 寫入收據、用 `--strict` 驗證 `.paper/claims.yml` ↔ `.paper/figures.yml`，並支援 4 模式文稿引文查證與 Zotero／Obsidian 潔淨同步（`context verify-citations`、`context sync-citations`）。
- **人類確認：** **可攜式交接**與**已連接 Codex** 提案皆先經 `awaiting_human` 審查再授權匯出；詳見 [paper-summarize](skills/paper-summarize/)（[CLI](docs/cli-reference.md#native-authored-source-summaries) · [契約](docs/native-source-summary.md) · [閱讀器指南](src/research_hub/skills_data/research-hub/references/native-discovery-export.md)）。

## 文件導覽與環境設定

<a id="credential-reference"></a>
<details>
<summary>環境變數與選用套件擴充（`research-hub doctor`）</summary>

執行 `research-hub doctor` 健檢連線。選用擴充：Researcher / Humanities（`[playwright,secrets]`）、Analyst / Internal KM（`[import,secrets]`）。

<!-- env-vars-table-start -->

| 名稱 | 必要性 | 用途 |
|---|---|---|
| `ZOTERO_API_KEY` | 僅 Zotero | Zotero API 驗證 |
| `ZOTERO_LIBRARY_ID` | 僅 Zotero | Zotero 文獻庫識別碼 |
| `SEMANTIC_SCHOLAR_API_KEY` | 否 | 選用搜尋 API key |
| `SEMANTIC_SCHOLAR_RPS` | 否 | 選用搜尋請求頻率設定 |
| `TAVILY_API_KEY` | 否 | 選用網路搜尋服務 |
| `BRAVE_API_KEY` | 否 | 選用網路搜尋服務 |

<!-- env-vars-table-end -->

</details>

- **使用手冊：** [工作區指南](docs/workspace-guide.zh-TW.md) · [工作區架構](docs/workspace-architecture.md) · [CLI 參考](docs/cli-reference.md) · [MCP 工具](docs/mcp-tools.md) · [穩定 API](docs/stable-api.md) · [能力基線](docs/capability-baseline.md)
- **版本與貢獻：** [版本紀錄](CHANGELOG.md) · [升級](UPGRADE.md) · [驗證與歷史紀錄](docs/readme-verification-history.md) · [參與開發](CONTRIBUTING.md) · [發布流程](docs/RELEASING.md) · [MIT 授權](LICENSE)
