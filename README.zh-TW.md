<!-- mcp-name: io.github.WenyuChiou/research-hub -->

# research-hub

**本機優先的 AI 研究工作站（Local-First Research Workstation）** —— 串聯 **Claude Code**、**Codex**、**Gemini**、**Antigravity**、**Cursor**（[AI Research Skills](https://github.com/WenyuChiou/ai-research-skills)）與 **Zotero**、**Obsidian（含 Bases）**、**NotebookLM**，把文獻、證據與人工審核收斂於 SQLite ＋ SHA-256 帳本。

繁體中文 · [English](README.md) · [工作區指南](docs/workspace-guide.zh-TW.md) · [安裝](docs/setup.md) · [架構](docs/workspace-architecture.md) · [版本紀錄](CHANGELOG.md)

[![CI](https://github.com/WenyuChiou/research-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/WenyuChiou/research-hub/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/research-hub-pipeline.svg)](https://pypi.org/project/research-hub-pipeline/) [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml) [![MIT 授權](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

<a id="workspace-preview"></a>

**文獻閱讀臺 · 開發版** [`21871af2`](https://github.com/WenyuChiou/research-hub/commit/21871af2776864fd018f551c3856f346406d590e)。下圖是 `review-demo` 實際畫面。[安裝圖中版本](#preview-build)可重現此介面。PyPI 發行版的畫面與功能可能不同。

[![文獻閱讀臺，可見搜尋文獻與指令、比對 DOI 書目](docs/images/workspace-ui.zh-TW.png)](docs/images/workspace-ui.zh-TW.png)

## 30 秒快速開始

<a id="start-here"></a>

從 [PyPI](https://pypi.org/project/research-hub-pipeline/) 安裝並啟動離線示範：

```sh
pip install -U research-hub-pipeline
research-hub open --demo
```

`open --demo` 會於 `~/research-hub-workspace` 開啟 [http://127.0.0.1:8765/app/](http://127.0.0.1:8765/app/)，只在全新或空白資料夾建立範例。

- **路線 A — 僅用 AI 主機：** 載入[可攜式技能](skills/research-hub/)（[技能載入](docs/setup.md#installed-skill-files) · [主機支援](docs/ai-host-support.md)）。不需要安裝 Hub，也不需要 Zotero、Obsidian 或 NotebookLM；Codex MCP 尚未通過版本發布驗證。試問：「*第一個請求：找 LLM 模擬人類決策的論文，附上連結、相關性與閱讀限制。*」預期在主機中取得來源清單並標明未知項。
- **路線 B — 本機工作站：** 需 Python 3.10+、Git 及本機瀏覽器。從[工作臺預覽](#workspace-preview)認識閱讀臺；[成果保存](docs/contracts/native-discovery-view.md)與[任務交接](docs/workspace-guide.zh-TW.md#writing-adapter-preview)僅寫入選定目的地與授權範圍。

<a id="preview-build"></a>

<details>
<summary>在新資料夾安裝截圖中的開發版（git clone）</summary>

先執行第一段，再選作業系統對應的指令。此修訂版已內含編譯好的介面。使用空白示範資料夾，與既有專案分開。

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

![兩個起點：在工具可用的相容 AI 主機中研究，不必安裝 Hub；或安裝 Hub，檢視已保存來源與提案。任務交接是選用步驟。由人檢視來源與證據；保存不等於閱讀或核准，也不會自動發布。](docs/images/research-entry-paths.zh-TW.svg)

- **啟動與 MCP 選項：** 支援 `--root`、`--port`、`--obsidian-vault`、`RESEARCH_HUB_WRITING_ADAPTER=/path|off`、`research-hub install --mcp --platform {claude-desktop,claude-code,cursor,antigravity,codex} --workspace-root <path> --dry-run`，以及 `research-hub workspace cleanup --root <path> --dry-run`。
- **手動啟動：** 先執行 `python -m research_hub project demo --root ./workspace-demo --json`，再執行 `python -m research_hub serve --workspace --root ./workspace-demo`。
- 可查閱[截圖環境與雜湊值](docs/workspace-visual-provenance.json)及[早期示範紀錄 `45c5fcc`](docs/readme-verification-history.md#source-demo-first-task-2026-11-07)。

<a id="published-dashboard"></a>

- **舊版靜態儀錶板（`1.2.0`）：** `pip install research-hub-pipeline==1.2.0` 並執行 `research-hub dashboard --sample`（[安裝指南](docs/setup.md) · [導覽](docs/dashboard-walkthrough.md)）。

</details>

## 三步驟上手使用

<a id="first-run-checklist"></a>

1. 在**專案**選擇 `DEMO: floating-point reading and review outline`（`review-demo`），需要時於左下角切換 `繁 / 简 / EN`。
2. 開啟**文獻**並點選 **What Every Computer Scientist Should Know About Floating-Point Arithmetic**。
3. 使用圖中版本時，點選**搜尋文獻與指令**並輸入 `1991`，核對結果後按 Enter。示範 DOI 為 `10.1145/103162.103163`。書目應顯示**尚未驗證**、**範圍未知**與**尚未保存摘要**。這個示範沒有收錄原文。

## 核心功能與實機畫面

| 頁面 | 在研究流程中的分工 |
|---|---|
| **研究總覽** | 顯示四階段進度條、四分頁智慧圖表與證據雷達。 |
| **文獻** | 提供閱讀臺、**Markdown**／CSV 總表、矩陣、時間軸與分流。 |
| **證據** | 比對主張與原文，記錄支持、矛盾或證據缺口。 |
| **設計與結果** | 追蹤方法、執行收據、研究限制與 SHA-256 產物。 |
| **論文** | 管理 **Word**、**LaTeX**、**Markdown** 稿件、`.paper/` 與 Writing 介接檢查（測試鎖定 `2.0.1`）。 |
| **審閱與交付** | 審核 AI 提案（`awaiting_human`）、整備清單與交付 ZIP。 |

點選**搜尋文獻與指令**，手機上點**搜尋**。輸入 `Goldberg`、DOI 或 `#標籤` 可找目前專案的文獻，也能切換專案或執行指令。鍵盤快捷鍵是 `Ctrl+K`，Mac 使用 `⌘+K`。

**在開發版核對引文**

- 在文獻頁展開**比對 DOI 書目**，按下**比對書目**才會將該 DOI 傳給 Crossref，必要時再查 OpenAlex。核對 DOI、篇名、年份後，原有書目保持不變。
- 在**證據 → 核對原文 → 尋找逐字引文**，可搜尋已連結來源的原文或摘要。請閱讀前後文，判斷是否支持主張。要儲存判讀與理由，需用 `--human-approvals` 啟動並在本機確認。
- 新專案的**證據 → 匯入研究檔案**可預覽[三個範例檔](https://github.com/WenyuChiou/ai-research-skills/blob/codex/research-workflow-review/docs/examples.zh-TW.md#hub-file-check)。確認後，專案的 `.paper/` 會將原始清單放在 `originals/`、附件放在 `evidence/`，另建工作副本。按**核對匯入檔案**可比較本機 SHA-256 紀錄。早期匯入若無紀錄，無法回溯比對。

<details>
<summary>查看搜尋與核對檔案的實際畫面</summary>

[![在 review-demo 搜尋 1991](docs/images/showcase-search.zh-TW.png)](docs/images/showcase-search.zh-TW.png)

另一個範例專案的五份檔案都與匯入時相符。五條主張仍有四條缺少證據、一條是草稿。

[![比對原始清單、附件和工作副本](docs/images/showcase-import.zh-TW.png)](docs/images/showcase-import.zh-TW.png)

</details>

<details>
<summary>同一版示範工作臺的其他畫面</summary>

[![研究總覽與證據雷達](docs/images/showcase-overview-radar.zh-TW.png)](docs/images/showcase-overview-radar.zh-TW.png)

[![深色文獻閱讀臺](docs/images/showcase-dark-desk.zh-TW.png)](docs/images/showcase-dark-desk.zh-TW.png)

[![深色文獻矩陣](docs/images/showcase-dark-matrix.zh-TW.png)](docs/images/showcase-dark-matrix.zh-TW.png)

[![論文頁，未連接寫作介接器](docs/images/showcase-writing-tools.zh-TW.png)](docs/images/showcase-writing-tools.zh-TW.png)

[![審閱與投稿整備檢查](docs/images/showcase-submission-readiness.zh-TW.png)](docs/images/showcase-submission-readiness.zh-TW.png)

[![尚未連接服務的設定頁](docs/images/showcase-settings-sync.zh-TW.png)](docs/images/showcase-settings-sync.zh-TW.png)

</details>

<details>
<summary>研究流程圖與早期示意圖</summary>

[早期生態系示意圖](docs/images/hero-ecosystem.zh-TW.png)

![研究生命週期概念圖](docs/images/workspace-lifecycle.zh-TW.png)

![寫作交接概念圖](docs/images/workspace-writing.zh-TW.png)

</details>

## 外部工具整合與 AI 協作

<a id="connect-your-ai-host"></a>

| 整合項目 | 快速設定（`設定` 或 CLI） | 同步與輸出 |
|---|---|---|
| **Zotero** | 儲存 `ZOTERO_LIBRARY_ID` 與 `ZOTERO_API_KEY` | Dry-run 預覽並同步 `[Research Hub] <專案名稱>` |
| **Obsidian（＋ Bases）** | 帶入 `--obsidian-vault` 或於**設定**填寫 Vault | 於 `.research/exports/` 產生 `.md` 與 `.base` |
| **NotebookLM** | [設定瀏覽器](docs/setup.md)後執行 `research-hub notebooklm login --auto-detect` | 建立限定來源包並產生 `upload_receipt.json` |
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
