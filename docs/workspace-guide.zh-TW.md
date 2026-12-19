# 研究工作區指南

繁體中文 · [English](workspace-guide.md) · [README](../README.zh-TW.md) · [開發者架構](workspace-architecture.md)

工作區將研究問題連結至文獻、證據、檔案與稿件提案。你決定 AI 可以提出什麼建議，並在接受之前檢視結果。

## 工作站目前狀態

示範畫面來自開發版。即使版本號相同，從 PyPI 安裝的版本也可能缺少工作區搜尋、DOI 比對、原文判讀或檔案匯入的部分功能。請以 `research-hub open --help` 和工作區實際顯示的選項為準，詳見[能力與設定基線](capability-baseline.md)。

<details>
<summary>選用的寫作介接器、連網檢索與 AI 主機設定</summary>

選用的寫作介接器已透過 [academic-writing-skills PR #17](https://github.com/WenyuChiou/academic-writing-skills/pull/17) 合併，並更新至 [docs/workspace-writing-source.json](workspace-writing-source.json) 實測鎖定之 `2.0.1` producer commit（`92485abbfd94db239d57dd8f817cc921984b0179`；早先 `1.8.0` 固定版本為 `e8bebcef31dcb646a1115b04e1148ef4e90c3469`）。透過 `research-hub open`、`research-hub serve --workspace` 或 `research-hub manuscript ...` 互動啟動時，系統會以 `adapter.json` 內的完整 SHA-256 雜湊校驗並**自動偵測**本機非符號連結目錄（`~/.claude/plugins/cache/...`、`~/.gemini/config/plugins/...`、`~/.agents/skills/...`）之 `academic-writing-skills`（亦可設為 `RESEARCH_HUB_WRITING_ADAPTER=off` 停用自動偵測；注意自動偵測信任該本機目錄內之 `adapter.json` 聲明、上游較新版本如 `v2.3.0` 尚未在本倉庫 CI 另外實測，且介接器可取得不代表安裝或實機主機已就緒）。

新建空白專案時亦可使用「**一鍵檢索初始文獻主題**」（對應 `POST /api/v1/projects/{id}/bootstrap` 與 `workspace_project(..., operation="bootstrap")`，`query` 1–500 字元、`limit` 1–15，由 OpenAlex 優先並自動回退至 Crossref；匯入之來源保留 `identity_status: unverified` 且依真實摘要決定 `abstract`/`metadata` 深度）先建立候選書目與積木牆，並以 `research-hub install --mcp --platform {claude-desktop,claude-code,cursor,antigravity,codex} [--dry-run]` 預覽或寫入 AI 主機 MCP 設定（`antigravity` 技能包安裝至 `~/.agents/skills`）。

</details>

## 先從免帳號示範開始

若已安裝，只需在尚無 `workspace-demo` 資料夾的目錄執行最後一行。從原始碼安裝需要 Python 3.10+ 與 Git。複製後會先開啟儲存庫的預設分支。要試用開發版，請在 `cd research-hub` 之後、安裝之前執行 `git switch --detach origin/codex/research-workflow-review`。

```sh
git clone -c core.autocrlf=false https://github.com/WenyuChiou/research-hub.git
cd research-hub
python -m pip install -e .
python -m research_hub open --demo --root ./workspace-demo
```

示範會自動開啟[本機工作區](http://127.0.0.1:8765/app/)。若連接埠已占用，可加上 `--port 8766`。在終端機按 `Ctrl+C` 即可停止。下次用 `research-hub open --root ./workspace-demo` 重新開啟已儲存的工作區。

| 示範專案 | 檔案與用途 |
|---|---|
| `summation-demo` | `summation.py`、`analysis.json` 與 `manuscript.md`：可檢查輸入與結果的小型數值加總範例。 |
| `review-demo` | `references.json` 與 `manuscript.md`：包含篩選與證據紀錄的文獻回顧教學資料。 |

<details>
<summary>手動兩步驟啟動與歷史 PR #135 基線版本</summary>

若要在空白目錄手動分步啟動、或重現歷史 PR #135 基線 commit：

```sh
git fetch origin 6381dfa7d474dd27cd4adb33f0f59ea8ec395150
git checkout --detach 6381dfa7d474dd27cd4adb33f0f59ea8ec395150
python -m pip install -e '.[mcp]'
research-hub project demo --help
research-hub project demo --root ./workspace-demo --json
research-hub serve --workspace --root ./workspace-demo
```

`workspace-demo` 必須是新建或空白目錄。測試資料標明為教學素材。建立示範不會執行 AI 模型、驗證科學發現、完成服務認證或接受稿件。

</details>

![Research Hub 工作區顯示本機示範資料。](images/workspace-ui.zh-TW.png)

### 找到文獻並核對主張

- **搜尋文獻與指令**（小螢幕顯示「搜尋」，快捷鍵 `Ctrl+K`／`⌘K`）可找指令、切換專案，或依篇名、作者、年份、DOI、`#標籤` 找到目前專案未封存的文獻。在 `review-demo` 試著搜尋 `Goldberg`，點選結果，或按 ↓ 選取後按 Enter。
- **選用的連網比對。** 在「文獻」選取已有 DOI 的文獻，展開「比對 DOI 書目」。按「比對書目」才會將畫面上的公開 DOI 送至 Crossref，必要時再查詢 OpenAlex。原文和筆記留在本機。「書目有差異」表示至少一個可比欄位不同。「書目資料不完整」表示有欄位缺值，已知資料未見衝突。「DOI、篇名與年份相符」不會更改來源身分或判讀狀態。
- **準備原文。** `review-demo` 的文獻起初只有書目資料。要練習判讀，請到「文獻 → 新增來源與進階工具 → 加入現有文字」，貼上有權使用的摘要，選擇「這份內容是摘要」後儲存，再到「證據 → 記錄論述」填寫論述與限制，勾選這筆來源後儲存。

要[記錄人工判讀](claim-review.md)，請先停止示範，用 `research-hub open --root ./workspace-demo --human-approvals` 重新開啟同一個資料夾，並在終端機確認。只想閱讀時不必啟用這項功能。

1. 在「證據」找到主張連結的來源，展開「核對原文」。按「尋找逐字引文」，貼上不含外層引號的原句。若有多處相符，請比較前後文。若只儲存了摘要，搜尋範圍就只限這段摘要。
2. 按「使用這段原文」或自行反白選取，核對位置後，判斷是「支持」、「部分支持」或「與主張相反」，填寫理由再按「儲存判讀」。選「證據不足」只需填寫理由。

## 連接 Zotero、Obsidian 與 NotebookLM

從左側欄開啟 **`設定 → 連線與同步`**（或按 `Ctrl+K`／`⌘K` 搜尋設定），即可設定憑證、檢查即時狀態燈，並觸發連接後的同步流程：

| 整合軟體 | 連接設定方式 | 連接後一鍵同步動作 |
|---|---|---|
| **Zotero** | 在「設定」選擇文獻庫類型（個人或群組），輸入文獻庫 ID 與 API 金鑰，儲存後測試連線。 | 先預覽同步結果並核對目標集合，再決定是否確認寫入。 |
| **Obsidian** | 啟動時帶入 `--obsidian-vault /vault/路徑` 或直接在設定中心儲存 Vault 路徑（單一設定即可同時做純唯讀驗證與「文獻」頁僅讀 YAML frontmatter 瀏覽；`--library-snapshot` 保留為選用靜態 JSON 模式） | 於 `.research/exports/` 產生 `.md` 文獻筆記與 `.base` 資料庫檢視，並支援 `obsidian://` 開啟 |
| **NotebookLM** | 點擊 **檢查 NotebookLM 登入狀態**、匯入 `state.json`，或執行 `research-hub notebooklm login --auto-detect` | 封裝標明「全文／僅摘要」界線的 **NotebookLM 來源包**，並可一鍵觸發 **`☁ 上傳至 NotebookLM`**（產生筆記本網址與 `upload_receipt.json`） |
| **上下文檢視欄與鍵盤篩選（`]`／`?`）** | 按下 **`]`**（或點擊頂部列 **檢視欄**）並按 **`?`** 查看快捷鍵 | 在焦點文獻、**引用釘選籃** 與 **盲點與脈動** 間即時檢視；於文獻頁使用 `j`/`k`/`i`/`x`/`p`/`c` 快速整理（附 5 秒復原）；外部 AI 代理可透過 [MCP](ai-integrations.md) 操作 |

CLI 管線指令（`run`／`ingest`）亦支援 `--no-zotero` 參數跳過 Zotero 寫入；當設定檔 `persona` 為 `"analyst"` 或 `"internal"` 且未設定 Zotero Collection 時會自動啟用 `--no-zotero`。

## 瀏覽已選 Obsidian 中繼資料快照

在原始碼 checkout 中，只匯出 registry 選定的集合至 vault 外的 JSON 檔，
再於啟動工作區時明確選定該檔案：

```sh
python scripts/library_snapshot.py --vault /absolute/research-vault --collection selected --output /absolute/task/library.json
research-hub serve --workspace --root /absolute/task/workspace --library-snapshot /absolute/task/library.json
```

在文獻頁選擇「瀏覽已選 Obsidian Library」。同源的
`GET /api/v1/library/snapshot` 僅讀取啟動時選定的本機 JSON，不接受瀏覽器傳入路徑，
也不需要將檔案複製進 build assets。快照缺失、變更、具有連結、過大或格式無效時，
狀態保持無法讀取；Workspace 來源與已載入的舊快照均不變。
檔案上限為 16 MiB、128 個集合及 1,000 筆筆記。若多個已選集合綁定同一資料夾，
匯出會拒絕此歧義；請只選其中一個集合，不重複列出相同筆記。
筆記仍是唯讀中繼資料，顯示擷取時間及既有 abstract 欄位；
不視為已驗證論文或即時同步。載入不讀取筆記內文、不尋找設定、不登入服務、
也不儲存設定；停止伺服器即結束對該快照的存取。

已選筆記必須是只有一個硬連結的一般檔案；特殊檔案、連結輸入，以及別名連到
已選筆記的輸出，均會在讀取中繼資料前被拒絕。若既有輸出硬連結到未選筆記，
匯出會以原子替換更新輸出，不更動該筆記。匯出錯誤僅顯示通用本機診斷，
不列出 registry 內容或檔案系統路徑。YAML 區塊純量保留縮排，包含已存摘要中
有縮排的 `---` 或 `...`。

這修復了研究者瀏覽已選筆記的既有路徑：原按鈕要求 build assets 中的 JSON，
但乾淨 build 會移除該檔。明確選定啟動檔案可取代手動複製 assets 的步驟。
匯出仍是需明確執行的本機操作，介面重新載入僅會重讀該份匯出；
需要較新中繼資料時，請重新產生匯出。未使用 Obsidian 的研究者仍可直接使用
Workspace 來源，不需此選項。驗收涵蓋乾淨 build 後可讀取選定快照、
無法讀取與重新載入恢復、唯讀來源忠實性，以及既有返回來源工具的導覽；
合成測試成功與真實 vault 或人類驗收分開記錄。

## 六個頁面如何使用

| 頁面 | 從這裡開始 | 仍需由你負責 |
|---|---|---|
| 研究總覽 | 追蹤四階段進度條、年份與覆蓋率圖表，並檢視**證據風險與研究盲點雷達**。 | 決定研究問題、範圍與主張穩健度標準。 |
| 文獻 | 點擊 `+ 新增文獻`、整理 `#domain:*`／`#method:*`／`#risk:*` 標籤、切換 **閱讀／總表／矩陣**，並複製 APA／BibTeX／RIS。 | 閱讀來源原文，確認身分、版本與相關性。 |
| 證據 | 將來源連結到主張，逐一核對原文。 | 判斷每段原文支持或反駁什麼，還有哪些疑點。 |
| 設計與結果 | 記錄問題、方法、結果與限制；登錄分析檔案。 | 在文字工作者之外，執行並驗證實際研究。 |
| 稿件 | 登錄 Word、LaTeX 或 Markdown 檔案、綁定寫作狀態、準備提案並執行稽核。 | 處理科學問題並編輯原始文件。 |
| 審查與交付 | 檢視任務、決定是否接受提案，準備交付檔案。 | 針對確切版本作出接受與交付決定。 |

![研究生命週期概念圖，包含輸入變動後重新檢視的路徑。](images/workspace-lifecycle.zh-TW.png)

### 核對 paper-memory-builder 的交接檔

首次交接時，在「證據」展開「匯入研究檔案」，一次選取 `claims.yml`、可選的 `figures.yml` 和引用的附件。支援範例的 `*-claims.yml` 和 `*-figures.yml` 檔名。核對目標專案、檔案與版本、主張數與第一個缺口，再按「確認匯入」。預覽在本機進行，取消不會寫入專案。若連線中斷，先重新整理確認結果。

請選擇尚無 `.paper/` 資料夾的專案。最多可選 24 個檔案，合計 1 MiB。附件須以檔名直接引用，可用 BIB、TXT、MD、CSV、TSV、PNG、JPG、JPEG 或 PDF。已有資料夾、引用子目錄、內嵌圖表、生成腳本或執行紀錄的研究，請保留完整專案結構，使用下方的既有檔案檢查流程。

確認後，在「證據」按「核對匯入檔案」，用 `.paper/import-receipt.json` 比對本機副本。原始 YAML 存放在專案的 `.paper/originals/`，附件則放在 `.paper/evidence/`。`.paper/` 下的工作副本會調整引用路徑並綁定附件版本。展開「檔案與 SHA-256」，檢查哪些副本已變更、缺少或無法讀取。較早或手動加入的檔案若無匯入紀錄，就無從比對。這項唯讀檢查無法判斷原文真偽或主張是否成立。

選好專案後開啟「證據」。以 `.research/projects/study/.paper/claims.yml` 為例，「檔案主張」會與「工作區主張」分開顯示。唯讀預覽優先列出證據缺口，最多 20 條。修改檔案後請重新整理。多個專案共用工作區時，請使用各專案自己的資料夾，或明確指定要讀取的範圍。若檔案來源有歧義或已停用，系統不會改讀其他專案。

點選「前往投稿檢查」再按「檢查投稿整備狀態」，核對引用檔案、圖表關聯及證據缺口。格式通過時仍可能有缺口。同名檔案被替換時，只有路徑無法偵測變更。需固定版本的證據，請在核對原檔後把 SHA256 記入 `artifact_digests`。發現不符時，先確認變更原因再決定是否更新。

檔案不會自動建立來源連結或核准研究。要記錄逐段判讀，請在[工作區主張連結來源](claim-review.md)。要編輯主稿，請在外部編輯器儲存，再重新整理專案，核對已登錄與已儲存的版本後按「登錄已確認的版本」。若檔案再次變更，請重新整理並核對新版。

## 使用自己的專案

在 `research-hub` 程式碼目錄中，以 `./my-study` 作為工作區。該目錄可包含既有研究檔案。所有登錄檔案必須位於此根目錄內；符號連結與上層路徑跳脫會被拒絕。

```sh
research-hub project create study --root ./my-study --title "My study" --archetype empirical --goal "Assess the evidence for the research question" --json
research-hub project list --root ./my-study --json
```

文獻回顧請使用 `--archetype review`。專案 ID 使用小寫英文字母、數字與連字號。先在 `my-study` 中建立或放入自己的 `manuscript.md` 與 `analysis.csv`，再登錄：

```sh
research-hub project register --root ./my-study --project study --path manuscript.md --role main_manuscript --json
research-hub project register --root ./my-study --project study --path analysis.csv --role evidence --json
research-hub project record --root ./my-study --project study --kind question --data '{"text":"What does the analysis establish, and under which assumptions?"}' --json
research-hub project show --root ./my-study --project study --json
```

登錄使用 SHA256 雜湊值記錄檔案內容，不會搬移、改寫或在科學上驗證檔案。其他角色包括 `analysis`、`figure`、`table`、`supplement` 與 `reviewer_response`。稿件與審查回覆檔必須使用 `.docx`、`.tex` 或 `.md`。

紀錄類型包括 `question`、`source`、`claim`、`screening`、`analysis`、`outline` 與 `review`。來源紀錄需要 `title` 與 `locator`。新增主張連結或篩選決定時，請使用回傳的來源紀錄 ID。來源初始狀態為 `identity_status: unverified`；主張的支持程度未驗證，人工接受狀態待處理。新增紀錄不能自行宣告已驗證或已獲人工接受。明確建立的任務結果另有人工決定流程。

選用的即時中繼資料搜尋：

```sh
research-hub project search --root ./my-study --project study --query "research synthesis methods" --limit 3 --json
```

服務請求失敗時會回報功能降級。搜尋結果是文獻線索，不是主張正確的證據。既有 Zotero、Obsidian、NotebookLM 與檔案匯入設定，仍請參閱[安裝指南](setup.md)、[匯入指南](import-folder.zh-TW.md)及 [AI 主機指南](ai-host-support.md)。

<a id="writing-adapter-preview"></a>

## 驗證並連接公開寫作介接器

介接器提供既有公開的 `academic-writing-skills` 指令，以及僅供審查的 `paper-review` 指令，不含私人專案規則或預設科學領域。信任之前請先檢視原始碼：雜湊值證明套件完整性，不能證明發布者身分。

在 `research-hub` 程式碼目錄中，將已合併的介接器固定版本取得至新的同層目錄。複製儲存庫後，以 detached checkout 指定確切 commit，不需要介接器的功能分支。停用 checkout 的換行轉換，才能保留清單涵蓋的原始位元組：

```sh
git clone -c core.autocrlf=false https://github.com/WenyuChiou/academic-writing-skills.git ../academic-writing-adapter
git -C ../academic-writing-adapter checkout --detach 92485abbfd94db239d57dd8f817cc921984b0179
python ../academic-writing-adapter/scripts/build_adapter_bundle.py --help
python ../academic-writing-adapter/scripts/build_adapter_bundle.py --root ../academic-writing-adapter --check
```

此介接器固定版本的預期清單 SHA256 為 `47a0d0cbc7509f003b876188ad24cb9b4ab91a6da5b92a4452d0a3a94cacbe6c`；可重現套件 ZIP 的 SHA256 為 `0b55ef8b9150a4ab268a183e7555c0046f30baa0a54c6c0611420b4de24c5362`。這些完整性數值識別固定的原始碼與套件，不代表新的即時模型測試或科學判斷驗收結果。

僅在結束碼為 `0` 且輸出 `"status": "PASS"` 後繼續。此指令檢查公開檔案集合、路徑、介面契約與雜湊值，不執行稽核程式。若需可攜式 ZIP，以 `--output ./academic-writing-adapter.zip` 取代 `--check`；目的檔案不得已存在。使用端應指向已檢查的目錄，或另行驗證過的解壓目錄，而不是 ZIP 檔。

在即將執行 research-hub 的終端設定目錄。PowerShell：

```powershell
$env:RESEARCH_HUB_WRITING_ADAPTER = (Resolve-Path ../academic-writing-adapter).Path
```

POSIX shell：

```sh
export RESEARCH_HUB_WRITING_ADAPTER="$(cd ../academic-writing-adapter && pwd)"
```

設定後請重新啟動已在執行的工作區伺服器，再綁定專案：

```sh
research-hub manuscript bind --root ./my-study --project study --json
research-hub manuscript rebind --root ./my-study --project study --json
research-hub manuscript state --root ./my-study --project study --json
research-hub manuscript audit --root ./my-study --project study --check state --json
research-hub manuscript audit --root ./my-study --project study --check candidate --candidate candidates/draft.md --before manuscript.md --prose-diff --json
research-hub manuscript audit --root ./my-study --project study --check docx --docx-mode clean-submission --json
research-hub manuscript envelope --root ./my-study --project study --target "Results" --mode revise --json
research-hub manuscript verify-numbers --root ./my-study --project study --mode curated_salience --after candidates/draft.md --source analysis.csv --json
research-hub manuscript ledger --root ./my-study --project study --action init --json
research-hub manuscript triad --root ./my-study --project study --stage working-draft --clean-revision clean.docx --track-change-final tracked.docx --response response.md --json
research-hub manuscript scoped-pass --root ./my-study --project study --target "Results" --mode revise --verification-mode curated_salience --json
research-hub manuscript check --root ./my-study --project study --stage draft --json
research-hub manuscript apply-pass --root ./my-study --project study --pass-dir .research/projects/study/writing_passes/PASS --dry-run --json
research-hub manuscript figure-style --root ./my-study --project study --min-width 900 --json
```

綁定會使用已驗證的公開範本，初始化 `.research/projects/study/manuscript_state.json`，不代表接受稿件。尚未完成的專案可能合理地產生稽核問題。既有狀態會保留；問題或檔案變動時，`bind` 不會默默更新其權威資料。登錄新版稿件或研究問題而出現 `stale_alignment` 時，請檢視既有 `manuscript_state.json` 並明確執行 `research-hub manuscript rebind`，以更新現行／已取代的成品清單、附加新研究問題、記錄現行 `.paper/` 雜湊，並將變動的 `authority_sources` 重設為 `UNVERIFIED`，同時保留人工撰寫的 `contract`、`alignment`、`sections` 與 `review_rounds`。若需解決歧義的 `.paper/` 目錄，請執行 `research-hub project paper-authority --root ./my-study --project study --scope project|root|none --json`。

可用稽核包括 `state`、`consistency`、`prose`、`candidate`、`docx` 與 `regression`。`candidate` 須指定 `--candidate candidates/proposed-text.md`，使用工作區內含有確切候選文字的 UTF-8 檔案，並可選用 `--before` 與 `--prose-diff` 對照基準檔檢查文字差異。`docx` 檢查已登錄 DOCX 的結構，並支援 `--docx-mode default|clean-submission|clean-labeled|track-changes`。`envelope` 會依單一解析後的 `.paper/` 權威目錄呼叫 `build_context_envelope.py` 建立受限語境封包；`verify-numbers` 則執行 `verify_delegate_numbers.py`。搭配 `1.8.0+`／`2.0.1` 鎖定介接器時，`ledger`（`--action init|sync|record-rule`）可管理寫作規則（`--record-rule`、`--rule-id`、`--rule-kind`、`--rule-severity`、`--scope-roles`、`--supersedes`、`--extended-outline`、`--force`）；`triad` 稽核淨稿／追蹤修訂／審查回覆一致性（`--stage working-draft|final`）；`scoped-pass` 準備嚴格離線 `envelope-only` 分區段落作業（`--target`／`--target-blocks`、`--frozen-blocks`、`--companion`、`--ledger`、`--outbound-guard`、`--verify-reply`、`--pass-dir`；REST 端點為 `POST /api/v1/projects/{id}/ledger`、`/triad`、`/scoped-pass`、`/audit`）。搭配 `academic-writing-skills 2.0.0`（同時將嚴格指導風格疊加層更名為 `advisor-strict-overlay.md`）時，`check` 執行跨格式與階段的整合文稿檢查（`manuscript_check.py`，REST：`POST /api/v1/projects/{id}/check`），`apply-pass` 執行經 `pass_receipt.json` 驗證的 fail-closed 回寫（`apply_verified_pass.py`，REST：`POST /api/v1/projects/{id}/apply-pass`），`figure-style` 則檢查 `.py` 繪圖腳本與 `.png` 圖檔風格（`audit_figure_style.py`，REST：`POST /api/v1/projects/{id}/figure-style`）。稽核與數字驗證成功是機械檢查證據，不代表科學判斷通過或人工接受。

## 準備可攜式任務

![可攜式交接、連接文字工作者及明確人工審查的概念圖。](images/workspace-writing.zh-TW.png)

建立任務之前，先完成輸入登錄與狀態綁定。之後變更這些輸入，可能使任務失效。

```sh
research-hub task create --root ./my-study --project study --operation outline --mode handoff --instructions "Propose a section outline with evidence links and unresolved limitations." --json
research-hub task list --root ./my-study --project study --json
```

將回傳的任務 `id` 填入下方各處的 `TASK_ID`。支援操作為 `frame`、`outline`、`draft`、`review`、`revise`、`rebuttal`、`synthesize` 與 `audit`。

```sh
research-hub task handoff TASK_ID --root ./my-study --json
research-hub task show TASK_ID --root ./my-study --json
```

交接資料存於 `.research/tasks/TASK_ID/packet.json`。將資料包及你明確選定的來源交給 AI 主機。資料包含有路徑、雜湊值、紀錄與已設定的公開技能內容，不是檔案壓縮包。若未設定介接器，它會提醒接收者明確載入公開技能。匯出後狀態仍為 `awaiting_agent`，不會變成 `completed`。

要求對方提供文字、來源定位、未確定事項與修改建議。接收者必須保留來源檔案，也不能核准自己的輸出。後續可用獨立整理步驟將已蒐集證據結構化；JSON 格式本身不能證明證據品質。

### 匯入確切提案

在編輯器中建立以下格式的 `host-result.json`。將兩個雜湊值佔位文字換成實際的小寫 SHA256，並以主機回傳結果取代示例文字：

```json
{
  "input_hash": "COPY_INPUT_HASH_FROM_PACKET",
  "status": "completed",
  "prose": "The proposed outline and its evidence gaps go here.",
  "artifacts": [
    {"path": "candidates/draft-v2.docx", "sha256": "SHA256_OF_CANDIDATE_FILE"}
  ]
}
```

`input_hash` 必須符合資料包，不可自行詮釋後重算。純文字結果可用 `"artifacts": []`。若有 Word、LaTeX 或 Markdown 候選檔，請先用編輯器另存至 `my-study/candidates`，不得覆寫已登錄的輸入。雜湊值可這樣計算：

```sh
python -c "import hashlib,pathlib; print(hashlib.sha256(pathlib.Path('my-study/candidates/draft-v2.docx').read_bytes()).hexdigest())"
research-hub task import TASK_ID --root ./my-study --file ./host-result.json --json
```

`artifacts` 清單將確切候選檔登錄到結果中。不要事先把候選檔登錄為該任務的輸入。成功匯入後，任務進入 `awaiting_human`；結果中的 `completed` 是主機回報，不代表人工接受。輸入或候選檔雜湊不符時會被拒絕。

### 選用：連接 Codex 執行

先設定已驗證的介接器。PATH 中必須有相容且已登入的 Codex CLI。工作區會檢查必要的隔離旗標與停用功能；顯示可用不代表實際任務已成功。其本機狀態可能快取至伺服器重新啟動。

```sh
codex login status
research-hub task create --root ./my-study --project study --operation outline --mode connected --instructions "Propose an outline using only the supplied evidence." --json
research-hub task run TASK_ID --root ./my-study --json
```

將 `TASK_ID` 換成這項新任務的 ID。若尚未登入，請自行完成 `codex login` 並重新啟動伺服器。若 CLI 不相容，使用可攜式交接。連接執行會將選定文字傳送至 Codex，並可能消耗帳號的模型用量。

工作者不使用工具，只產生文字：不瀏覽網頁、不執行實驗，也不編輯來源文件。Word、PDF 與試算表等二進位檔案不會作為內容提供。如有需要，請在此工作者之外準備可檢查的文字摘錄。成功產生的文字另存為 Markdown 提案，等待人工審查。逾時、無效輸出、非預期工具活動與認證失敗，不算成功，也不會自動重試。

## 審查、接受與準備本機交付

檢視完整提案、引用來源、限制與確切候選檔後，由人工在互動終端執行：

```sh
research-hub task decide TASK_ID --root ./my-study --outcome accept --actor researcher --rationale "Reviewed the exact proposal, sources, and stated limitations" --json
```

CLI 會顯示候選內容完整的 `action_hash`，要求輸入該值以確認。標準輸入與錯誤輸出都必須連到終端。沒有 `--yes` 或代理核准憑證。`--actor` 記錄操作者自述姓名，不能驗證身分。其他決定為 `revise`、`decline` 與 `cancel`。要求修訂會將任務交回代理；由於輸入雜湊會變動，請重新匯出資料包。

接受只適用於這個提案版本。若要交付已接受任務的確切候選檔：

```sh
research-hub action prepare --root ./my-study --project study --task-ids TASK_ID --json
research-hub action show ACTION_ID --root ./my-study --json
research-hub action decide ACTION_ID --root ./my-study --outcome accept --actor researcher --rationale "Reviewed the selected files for local handoff" --json
research-hub action execute ACTION_ID --root ./my-study --json
```

將 `ACTION_ID` 換成準備好的動作 ID。交付核准同樣需要在互動終端輸入畫面顯示的確切雜湊。動作會在 `.research/deliveries/` 建立新的 ZIP，並記錄已驗證的收據。至少需要一個候選檔；只有文字的結果無法形成交付壓縮檔。這是**已接受提案的交接**，不等於稿件發布授權、期刊投稿或雲端上傳。

若要執行涵蓋五大支柱（`manuscript_binding`、`delivery_candidates`、`paper_memory`、`bibliography`、`run_receipts`）的選用投稿整備檢核，請執行：

```sh
research-hub project submission-readiness --root ./my-study --project study --json
research-hub project submission-waiver --root ./my-study --project study --check-id paper_memory.unresolved_gaps --action record --actor researcher --rationale "Documented in limitations" --json
```

`submission-readiness`（`GET /api/v1/projects/{id}/submission-readiness`）嚴格唯讀（`publication_authorized: false`），絕不改動 Tier A `action prepare` 流程。明確的人工豁免（HTTP 端點 `POST /api/v1/projects/{id}/submission-waiver` 須附帶 `X-Human-Token`，CLI 則須在互動終端輸入確認）會綁定當前的 `snapshot_fingerprint`，只要專案輸入變動便會自動失效為過時狀態。

若要執行確定性的階段 1–3 閘門檢核與上下游產物譜系追蹤（`v1.8.0`）：

- **`project gates`（`GET /api/v1/projects/{id}/gates`）** 會檢查階段 1 覆蓋度與正文完整度（`assess_body_completeness`）、主張對來源憑證的等級上限（`claim_level <= source receipt`）、選用的五軸階段 2 方向審查（`POST .../direction-review`）、`design_brief.md` 整備度，以及選用的結構化研究計畫 `Stage3ResearchPlan` v1.1（`POST .../research-plan`）；當項目啟用或違規時，會同步回報至 `submission-readiness` 的 `stage_gates` 與 `lineage` 檢查項。
- **`project dependencies`（`GET/POST /api/v1/projects/{id}/dependencies`）** 可紀錄無環的 `artifact_dependencies`（`derived_from`、`cites`、`supports`、`renders`、`feeds`、`validates`）；一旦上游檔案位元組或紀錄異動，系統會在 `snapshot()`、`decision-preview` 與 `manuscript impact` 自動標記下游項目為 `需重檢`（`stale / needs review`）。

<a id="boundaries-and-recovery"></a>

## 邊界與復原

| 狀況 | 檢查與後續處理 |
|---|---|
| 已登錄檔案變動 | 執行 `manuscript impact`，登錄預定使用的版本，再建立新任務。舊接受紀錄不涵蓋新內容。 |
| 稿件權威資料變動 | 檢查稿件狀態與對齊警告，明確執行 `manuscript rebind` 更新成品與問題，同時保留人工撰寫的契約與對齊資料。 |
| 中斷任務仍顯示 `running` | 檢查保留輸出。僅在執行主機程序退出後使用 `task recover`；仍在執行的擁有者會阻止復原。 |
| 交付中斷 | 使用 `action reconcile` 或 `action recover --resolution inspect|retry|abandon` 檢視、安全完成或放棄中斷的 ZIP 寫入，絕不覆寫衝突檔案。 |
| NotebookLM 認證失敗 | 在新的可見登入與操作成功前，視為功能降級／未檢查。詳見 [NotebookLM 疑難排解](notebooklm-troubleshooting.md)。 |

```sh
research-hub manuscript impact --root ./my-study --project study --json
research-hub task recover TASK_ID --root ./my-study --json
research-hub action reconcile ACTION_ID --root ./my-study --json
```

僅執行符合已檢查狀態的指令。復原會將中斷任務移至 `blocked`，並標示結果未知；不會重新執行或接受保留文字。調查時請保留 `.research/tasks/TASK_ID/`。

SQLite 帳本參照既有工作流程 YAML 與公開稿件 JSON，不會自動推進工作流程的八個階段，也不會取代寫作技能的權威資料。影響報告以保守方式列出需要人工檢視的章節，不會理解並同步科學意義。

工作區核准涵蓋工作區提案任務與本機交付動作。既有 CLI、MCP、儀表板與雲端直接寫入工具，不會自動進入此核准流程。本機核准工作階段聲明操作者在場，不能確認共用電腦上的個人身分。確切邊界請參閱[開發者架構](workspace-architecture.md)。

<a id="verification"></a>

## 驗證與待完成檢查

**2026-10-07：更新原始碼固定版本。** 安裝方式改用上方已合併的介接器 commit 與完整性數值。目前整合檢查請參閱[驗證報告](workspace-verification.md)。本次文件更新未使用新介接器重跑下列歷史即時測試。

**2026-09-08：歷史預覽版證據；科學判斷驗收待完成。** 公開介接器 commit `1b2ca75c0bd68d10a939edb4039525322fe2a837` 的清單檢查通過。清單 SHA256 為 `9341d6a87a3f01a5f9d3c705e8f6f4bcd5fa88b4fa6d67ade70d81801b9726f6`。已執行離線契約、真實瀏覽器流程及兩項即時提案任務。[驗證報告](workspace-verification.md)分開列出通過、失敗、針對性修正與尚待確認的乾淨安裝。

上述兩項歷史即時 Codex 任務已回傳待人工審閱的提案；這不表示完整科學工作流程或 NotebookLM 操作已成功。最近記錄的 NotebookLM 認證嘗試失敗，尚未重新驗證。示範資料與截圖僅呈現所展示的本機行為。

請在自己的安裝環境檢查 `research-hub project demo --help`，於空目錄執行示範，並以 `--check` 驗證選定介接器。連接任務前，先確認實際服務可用狀態。開發者應依[架構指南](workspace-architecture.md)及[實際操作檢查表](live-smoke.md)，記錄程式碼版本、確切指令、結果與剩餘限制。
