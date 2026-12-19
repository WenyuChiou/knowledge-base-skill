# Research workspace guide

[繁體中文](workspace-guide.zh-TW.md) · [README](../README.md) · [Developer architecture](workspace-architecture.md)

The workspace connects a research question to literature, evidence, files, and manuscript proposals. You choose what an AI may propose and review the result before accepting it.

## Workstation status

These demo screens show a development build. PyPI builds can have the same version number but different controls for workspace search, DOI comparison, passage review and file import. Check `research-hub open --help` and the controls in your workspace. See the [capability and setup baseline](capability-baseline.md).

<details>
<summary>Optional writing adapter, online discovery and AI hosts</summary>

The optional writing adapter was merged in [academic-writing-skills PR #17](https://github.com/WenyuChiou/academic-writing-skills/pull/17) and updated for the tested `2.0.1` producer pin in [docs/workspace-writing-source.json](workspace-writing-source.json) (commit `92485abbfd94db239d57dd8f817cc921984b0179`; earlier `1.8.0` pin was `e8bebcef31dcb646a1115b04e1148ef4e90c3469`). When launched interactively via `research-hub open`, `research-hub serve --workspace`, or `research-hub manuscript ...`, any non-symlinked local `academic-writing-skills` bundle (`~/.claude/plugins/cache/...`, `~/.gemini/config/plugins/...`, `~/.agents/skills/...`) whose files match its `adapter.json` SHA-256 hashes is auto-discovered unless overridden or opted out via `RESEARCH_HUB_WRITING_ADAPTER=off`; note that auto-discovery trusts the installed `adapter.json` in those user-writable directories, newer upstream releases such as `v2.3.0` are not separately exercised by this repository's CI, and producer availability does not establish installation or native-host readiness.

You can also seed a new empty project with unverified candidate records in one step via the **Auto-seed literature topic** field (or `POST /api/v1/projects/{id}/bootstrap` / `workspace_project(..., operation="bootstrap")` with `query` 1–500 chars and `limit` 1–15, falling back from OpenAlex to Crossref), and connect skill packs (`antigravity` installs to `~/.agents/skills`) or host MCP configs via `research-hub install --mcp --platform {claude-desktop,claude-code,cursor,antigravity,codex} [--dry-run]`.

</details>

## Start with the account-free demo

Already installed? Run only the last command in a directory where `workspace-demo` is new. For a source install, use Python 3.10+ and Git. Cloning selects the repository’s default branch. To try the development build, run `git switch --detach origin/codex/research-workflow-review` after `cd research-hub` and before installing.

```sh
git clone -c core.autocrlf=false https://github.com/WenyuChiou/research-hub.git
cd research-hub
python -m pip install -e .
python -m research_hub open --demo --root ./workspace-demo
```

The demo opens [the local workspace](http://127.0.0.1:8765/app/). Use `--port 8766` if the port is busy. Press `Ctrl+C` in the terminal to stop. Reopen saved work with `research-hub open --root ./workspace-demo`.

| Demo project | Files and purpose |
|---|---|
| `summation-demo` | `summation.py`, `analysis.json`, and `manuscript.md`: a small numerical summation example with inspectable inputs and results. |
| `review-demo` | `references.json` and `manuscript.md`: a literature-review teaching fixture with screening and evidence records. |

<details>
<summary>Manual two-step startup &amp; historical PR #135 pin</summary>

For isolated blank-directory rehearsal without auto-opening a browser, or to reproduce the historical PR #135 baseline commit:

```sh
git fetch origin 6381dfa7d474dd27cd4adb33f0f59ea8ec395150
git checkout --detach 6381dfa7d474dd27cd4adb33f0f59ea8ec395150
python -m pip install -e '.[mcp]'
research-hub project demo --help
research-hub project demo --root ./workspace-demo --json
research-hub serve --workspace --root ./workspace-demo
```

`workspace-demo` must be new or empty. Fixtures are labeled teaching material. Creating them does not run an AI model, verify a scientific finding, authenticate a provider, or accept a manuscript.

</details>

![Research Hub workspace showing local demo records.](images/workspace-ui.en.png)

### Find a paper and check a claim

- **Search workspace** (**Search** on small screens, `Ctrl+K` / `⌘K`) finds commands and projects. It searches unarchived papers in the current project by title, author, year, DOI or `#tag`. Try `Goldberg` in `review-demo`. Select a result or press ↓ then Enter.
- **Optional online check.** In Literature, select a saved paper with a DOI. Open **Check DOI metadata**. Press **Compare metadata** to send only the displayed public DOI to Crossref and, if needed, OpenAlex. The paper text and notes stay local. **Metadata differs** means at least one available field conflicts. **Incomplete metadata** means a value is missing with no known conflict. **DOI, title and year match** leaves source identity and review status unchanged.
- **Prepare a passage.** The papers in `review-demo` start with metadata only. For a practice review, use **Literature → Add sources & batch tools → Add existing text** to enter an abstract you have permission to use. Choose **This material is an abstract** before saving. In **Evidence → Record claim**, enter your claim and a limitation, select the new source and save.

To save a [human review](claim-review.md), stop the demo, reopen the same folder with `research-hub open --root ./workspace-demo --human-approvals` and confirm in the terminal. Reading alone needs no confirmation.

1. In Evidence, open **Review passage** under the linked source. Use **Find exact quote** without outer quotation marks. Compare matches in context. A search of a saved abstract covers only that abstract.
2. Select **Use this passage** or highlight the text. Check the location and decide whether it **Supports**, **Partly supports** or **Contradicts** the claim. Give a reason and select **Save review**. You can record **Insufficient evidence** with a reason alone.

## Connect Zotero, Obsidian, and NotebookLM

Open **`Setup → Connections & Sync`** from the sidebar (or press `Ctrl+K` / `⌘K` and choose Settings) to configure credentials, verify live status LEDs, and run connected sync hooks:

| Integration | How to connect | Post-connection Sync Hook |
|---|---|---|
| **Zotero** | In Settings, choose the library type (user or group), enter the library ID and API key, then save and test the connection. | Preview the sync and verify the destination collection before confirming any write. |
| **Obsidian** | Pass `--obsidian-vault /path/to/vault` at launch or save Vault path directly in Settings (automatically enables both read-only validation and read-only YAML frontmatter browsing in Literature; `--library-snapshot` stays optional for frozen JSON files) | Generate `.md` literature notes + `.base` table views inside `.research/exports/` and open notes with `obsidian://` |
| **NotebookLM** | Click **Check NotebookLM session**, import `state.json`, or run `research-hub notebooklm login --auto-detect` | Build evidence-bounded **NotebookLM source packs** and trigger **`☁ Upload to NotebookLM`** (returns notebook URL & `upload_receipt.json`) |
| **Context Inspector & Keyboard Triage (`]` / `?`)** | Press **`]`** (or click **Inspector** in the top bar) and press **`?`** for the shortcut sheet | Inspect metadata, linked claims, **Citation Pinboard**, and **Evidence Pulse**; press `j`/`k`/`i`/`x`/`p`/`c` (with 5s Undo) to triage rapidly; external agents operate via [MCP](ai-integrations.md) |

CLI pipelines (`run` / `ingest`) also accept `--no-zotero` to skip Zotero writes cleanly; when `persona` is configured as `"analyst"` or `"internal"` with no Zotero collection set, `--no-zotero` is applied automatically.

## Browse a selected Obsidian metadata snapshot

From a source checkout, export only registry-selected collections to a JSON file
outside the vault, then explicitly select that file when starting the workspace:

```sh
python scripts/library_snapshot.py --vault /absolute/research-vault --collection selected --output /absolute/task/library.json
research-hub serve --workspace --root /absolute/task/workspace --library-snapshot /absolute/task/library.json
```

In Literature, choose **Browse selected Obsidian Library**. The same-origin
`GET /api/v1/library/snapshot` reads only the startup-selected local JSON; it
accepts no browser-supplied path. No copying into build assets is required.
Missing, changed, linked, oversized or invalid snapshots remain unavailable;
Workspace sources and any previously loaded dated snapshot remain unchanged.
The file is bounded to 16 MiB, 128 collections and 1,000 note rows. Exporting
multiple selected collections bound to the same folder is rejected as ambiguous;
select one collection instead of duplicating the same notes. Notes remain read-only
metadata, with their capture time and saved abstract when available. They are
not counted as verified papers or live sync. Loading does not read note bodies,
discover configuration, authenticate providers, or save settings. Stop the
server to end access to the selected snapshot.

Selected note inputs must be regular files with one hard link; special files,
linked inputs and an output aliasing a selected note are rejected before reading
metadata. An existing output linked to an unselected note is replaced atomically
without changing that note. Export errors use a generic local diagnostic and do
not print registry contents or filesystem paths. YAML block-scalar indentation
is preserved, including indented `---` or `...` inside saved abstracts.

This repairs the existing path for researchers browsing selected notes: the old
button requested a JSON file from build assets, where a clean build removes it.
The explicit startup file replaces that manual asset-copy step. Export remains
an explicit local operation and refreshing the UI only rereads that export;
regenerate it when newer metadata is needed. Researchers without Obsidian can
continue using Workspace sources without this option. Acceptance checks cover
the selected export appearing after a clean build, unavailable/reload recovery,
read-only source fidelity, and existing source-tool return navigation; synthetic
test success is separate from real-vault or human acceptance.

## Navigate the six pages

| Page | Start here | What remains your responsibility |
|---|---|---|
| Overview | Follow the 4-stage stepper, inspect year/coverage charts, and review the **Evidence Blind-Spot Radar**. | Decide the research question, scope, and claim robustness criteria. |
| Literature | Add papers (`+ Add source`), curate `#domain:*` / `#method:*` / `#risk:*` labels, switch **Reader / Master table / Matrix**, and copy APA/BibTeX/RIS. | Read the primary source and verify identity, version, and relevance. |
| Evidence | Link sources to a claim and review each passage. | Decide what each passage supports, contradicts or leaves unresolved. |
| Design & results | Record methods, measured outputs, and limitations; register analysis files. | Execute and validate the actual research outside the prose worker. |
| Manuscript | Register Word, LaTeX, or Markdown files, bind writing state, prepare proposals, and run audits. | Resolve scientific issues and edit the original document. |
| Review & delivery | Inspect tasks, decide on proposals, and prepare accepted files for handoff. | Make acceptance and delivery decisions for the exact revision. |

![Concept diagram of the research lifecycle and return paths after changed inputs.](images/workspace-lifecycle.en.png)

### Check a handoff from paper-memory-builder

For a first handoff, open **Evidence → Import research files**. Select `claims.yml`, optional `figures.yml` and referenced attachments together. The sample names `*-claims.yml` and `*-figures.yml` work too. Review the project, file versions, counts and first gap before **Confirm import**. The preview runs locally. Cancel to leave the project untouched. If the connection drops, refresh and check the project before retrying.

Use a project without a `.paper/` folder. Select up to 24 files totaling 1 MiB. Reference attachments by filename only (BIB, TXT, MD, CSV, TSV, PNG, JPG, JPEG or PDF). For existing folders, nested references, embedded displays, scripts or run receipts, keep the full project structure and use the existing-file checks below.

After confirmation, **Evidence → Check imported files** compares local copies against `.paper/import-receipt.json`. The project keeps the original YAML in `.paper/originals/`, attachments in `.paper/evidence/` and working lists in `.paper/` with adjusted paths and version pins. Expand **Files and SHA-256** to inspect changed, missing or unreadable copies. Earlier or manually added files without a receipt have no baseline. This read-only check cannot establish authenticity or support for a claim.

Open **Evidence** in the selected project. A file such as `.research/projects/study/.paper/claims.yml` appears separately from workspace records. The read-only preview shows the first 20 claims, gaps first. Refresh after editing the file. If more than one project uses the same workspace, keep each paper in its own project folder or explicitly select the intended scope. An ambiguous or disabled paper folder is never a reason to import a different one.

Use **Go to submission checks** and **Check submission readiness** to check the referenced files, figure links and open gaps. A clean format check can coexist with unresolved gaps. A path alone cannot detect a replacement with the same name. For evidence that must stay fixed, record its SHA256 in `artifact_digests` after checking the original. Investigate mismatches before changing a digest.

The file does not create source links or approve research. To record an assessment of a saved passage, use a [workspace claim linked to a source](claim-review.md). For a manuscript, save the registered file in its editor, refresh the project, compare the registered and saved versions, then choose **Register reviewed version**. If the file changed again, refresh and review the new version first.

## Bring your own project

From the `research-hub` checkout, choose `./my-study` as a workspace directory. It can contain existing research files. Every registered file must be inside that root; linked paths and parent traversal are rejected.

```sh
research-hub project create study --root ./my-study --title "My study" --archetype empirical --goal "Assess the evidence for the research question" --json
research-hub project list --root ./my-study --json
```

Use `--archetype review` for a literature review. Project IDs use lowercase letters, digits, and hyphens. Create or place your own `manuscript.md` and `analysis.csv` inside `my-study`, then register them:

```sh
research-hub project register --root ./my-study --project study --path manuscript.md --role main_manuscript --json
research-hub project register --root ./my-study --project study --path analysis.csv --role evidence --json
research-hub project record --root ./my-study --project study --kind question --data '{"text":"What does the analysis establish, and under which assumptions?"}' --json
research-hub project show --root ./my-study --project study --json
```

Registration records file bytes through a SHA256 hash. It does not relocate, rewrite, or scientifically validate the file. Other roles are `analysis`, `figure`, `table`, `supplement`, and `reviewer_response`. Manuscript and reviewer-response files must be `.docx`, `.tex`, or `.md`.

Record types include `question`, `source`, `claim`, `screening`, `analysis`, `outline`, and `review`. Source records require `title` and `locator`. Use the returned source record ID when adding claim links or screening decisions. Sources start with `identity_status: unverified`; claims start with unverified support and pending human acceptance. Adding a record cannot declare it verified or human-accepted. Explicit task results have a separate human decision path.

Optional live metadata search:

```sh
research-hub project search --root ./my-study --project study --query "research synthesis methods" --limit 3 --json
```

A failed provider request is reported as degraded. Search results are metadata leads, not evidence that a claim is correct. Existing Zotero, Obsidian, NotebookLM, and file-import setup remains in the [setup guide](setup.md), [import guide](import-folder.md), and [AI host guide](ai-host-support.md).

<a id="writing-adapter-preview"></a>

## Verify and connect the public writing adapter

The adapter supplies the existing public `academic-writing-skills` instructions and the review-only `paper-review` instructions. It includes no private project rules or scientific domain defaults. Review its source before trusting it: hashes establish bundle integrity, not publisher authenticity.

From the `research-hub` checkout, obtain the pinned, merged producer in a new sibling directory. Clone the repository and detach at the exact commit; no producer feature branch is required. Disabling checkout line-ending conversion preserves the bytes covered by the manifest:

```sh
git clone -c core.autocrlf=false https://github.com/WenyuChiou/academic-writing-skills.git ../academic-writing-adapter
git -C ../academic-writing-adapter checkout --detach 92485abbfd94db239d57dd8f817cc921984b0179
python ../academic-writing-adapter/scripts/build_adapter_bundle.py --help
python ../academic-writing-adapter/scripts/build_adapter_bundle.py --root ../academic-writing-adapter --check
```

The expected manifest SHA256 for this producer pin is `47a0d0cbc7509f003b876188ad24cb9b4ab91a6da5b92a4452d0a3a94cacbe6c`; its reproducible bundle ZIP SHA256 is `0b55ef8b9150a4ab268a183e7555c0046f30baa0a54c6c0611420b4de24c5362`. These integrity values identify the pinned source and bundle, not a new live-model or scientific acceptance result.

Continue only after exit code `0` and `"status": "PASS"`. The command verifies the public file closure, paths, contracts, and hashes without running audits. For an optional portable ZIP, use `--output ./academic-writing-adapter.zip` instead of `--check`; its destination must not already exist. Point the consumer at the checked directory or an independently verified extracted bundle, not a ZIP file.

Set the directory in the terminal that will run research-hub. In PowerShell:

```powershell
$env:RESEARCH_HUB_WRITING_ADAPTER = (Resolve-Path ../academic-writing-adapter).Path
```

In a POSIX shell:

```sh
export RESEARCH_HUB_WRITING_ADAPTER="$(cd ../academic-writing-adapter && pwd)"
```

Restart an already running workspace server after setting the variable. Then bind the project:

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

Binding initializes `.research/projects/study/manuscript_state.json` from the verified public template. It does not accept the manuscript. An incomplete project can correctly produce audit findings. Existing state is preserved; `bind` does not silently refresh its authority when questions or files change. When `stale_alignment` is reported after registering a new manuscript revision or question, inspect existing `manuscript_state.json` and explicitly run `research-hub manuscript rebind` to update active/superseded artifacts, append new questions, record active `.paper/` hashes, and reset changed `authority_sources` to `UNVERIFIED` while preserving human-authored `contract`, `alignment`, `sections`, and `review_rounds`. Use `research-hub project paper-authority --root ./my-study --project study --scope project|root|none --json` when resolving an ambiguous `.paper/` directory.

Available audit checks are `state`, `consistency`, `prose`, `candidate`, `docx`, and `regression`. For `candidate`, supply `--candidate candidates/proposed-text.md`, an exact UTF-8 text file inside the workspace, and optionally `--before` + `--prose-diff` to audit prose deltas against a baseline. The `docx` check inspects registered DOCX structure and supports `--docx-mode default|clean-submission|clean-labeled|track-changes`. `envelope` builds a bounded context envelope via `build_context_envelope.py` against the single resolved `.paper/` authority, and `verify-numbers` runs `verify_delegate_numbers.py`. With the `1.8.0+` / `2.0.1` pinned adapter, `ledger` (`--action init|sync|record-rule`) manages writing rules (`--record-rule`, `--rule-id`, `--rule-kind`, `--rule-severity`, `--scope-roles`, `--supersedes`, `--extended-outline`, `--force`), `triad` audits clean/tracked/response alignment (`--stage working-draft|final`), and `scoped-pass` prepares strictly offline `envelope-only` multi-block passes (`--target` / `--target-blocks`, `--frozen-blocks`, `--companion`, `--ledger`, `--outbound-guard`, `--verify-reply`, `--pass-dir`; REST: `POST /api/v1/projects/{id}/ledger`, `/triad`, `/scoped-pass`, `/audit`). With `academic-writing-skills 2.0.0` (which also renames the explicit strict reviewer overlay to `advisor-strict-overlay.md`), `check` runs unified stage/extension routing (`manuscript_check.py`, REST: `POST /api/v1/projects/{id}/check`), `apply-pass` executes fail-closed write-back verified against `pass_receipt.json` (`apply_verified_pass.py`, REST: `POST /api/v1/projects/{id}/apply-pass`), and `figure-style` audits `.py` plotting scripts and `.png` images (`audit_figure_style.py`, REST: `POST /api/v1/projects/{id}/figure-style`). Audit and verifier success is mechanical evidence, not scientific or human acceptance.

## Prepare a portable task

![Concept diagram of portable handoff, connected prose execution, and explicit human review.](images/workspace-writing.en.png)

Finish recording inputs and binding state before creating a task. Later changes to these inputs can invalidate it.

```sh
research-hub task create --root ./my-study --project study --operation outline --mode handoff --instructions "Propose a section outline with evidence links and unresolved limitations." --json
research-hub task list --root ./my-study --project study --json
```

Copy the returned task `id` wherever `TASK_ID` appears below. Supported operations are `frame`, `outline`, `draft`, `review`, `revise`, `rebuttal`, `synthesize`, and `audit`.

```sh
research-hub task handoff TASK_ID --root ./my-study --json
research-hub task show TASK_ID --root ./my-study --json
```

The handoff is saved under `.research/tasks/TASK_ID/packet.json`. Give that packet and the deliberately selected source material to your AI host. The packet includes paths, hashes, records, and configured public skill material; it is not a file archive. Without an adapter it warns that the recipient must explicitly load the public skill. Export leaves status `awaiting_agent`, never `completed`.

Ask for prose, source locators, uncertainty, and proposed changes. The recipient must preserve source files and cannot approve its own output. A separate synthesis step may structure gathered evidence; JSON formatting alone does not establish evidence quality.

### Import the exact proposal

In your editor, create `host-result.json` with the following shape. Replace both hash placeholders with actual lowercase SHA256 values and replace the example prose with the host's result:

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

The `input_hash` must match the packet, not a manually recomputed interpretation. Use `"artifacts": []` for a prose-only result. For a Word, LaTeX, or Markdown candidate, first save the separate file inside `my-study/candidates` using your editor. Do not overwrite a registered input. Compute its hash, for example:

```sh
python -c "import hashlib,pathlib; print(hashlib.sha256(pathlib.Path('my-study/candidates/draft-v2.docx').read_bytes()).hexdigest())"
research-hub task import TASK_ID --root ./my-study --file ./host-result.json --json
```

The artifact list registers the exact candidate with the result. Do not pre-register that candidate as a task input. A successful result import moves the task to `awaiting_human`; the result's `completed` status is the host's report, not human acceptance. Mismatched input or candidate hashes are rejected.

### Optional connected Codex execution

Configure the verified adapter first. A compatible Codex CLI must be on PATH and authenticated. The workspace checks required isolation flags and disabled features; availability is not proof of a successful live task. Its local status may be cached until the server restarts.

```sh
codex login status
research-hub task create --root ./my-study --project study --operation outline --mode connected --instructions "Propose an outline using only the supplied evidence." --json
research-hub task run TASK_ID --root ./my-study --json
```

Replace `TASK_ID` with this new task's ID. If authentication is missing, complete `codex login` yourself and restart the server. If the CLI is incompatible, use portable handoff. Connected execution sends selected text to Codex and may consume your account's model usage.

The worker produces prose without tools: it does not browse, execute experiments, or edit source documents. Binary files such as Word, PDFs, and spreadsheets are not supplied as content. Prepare inspectable text excerpts outside this worker when needed. Successful prose is saved as a separate Markdown proposal and waits for human review. Timeouts, invalid output, unexpected tool activity, and authentication failures do not count as success or trigger automatic retries.

## Review, accept, and prepare a local delivery

Inspect the full proposal, cited sources, limitations, and exact candidate file. Then a human runs this in an interactive terminal:

```sh
research-hub task decide TASK_ID --root ./my-study --outcome accept --actor researcher --rationale "Reviewed the exact proposal, sources, and stated limitations" --json
```

The CLI displays the candidate's complete `action_hash` and requires typing it to confirm. Both input and error streams must be terminals. There is no `--yes` or agent approval proof. `--actor` records the operator's stated name; it does not authenticate identity. Other decisions are `revise`, `decline`, and `cancel`. Requesting revision returns the task to the agent; export a fresh packet because its input hash changes.

Acceptance applies to this proposal revision. To deliver exact candidate files from accepted tasks:

```sh
research-hub action prepare --root ./my-study --project study --task-ids TASK_ID --json
research-hub action show ACTION_ID --root ./my-study --json
research-hub action decide ACTION_ID --root ./my-study --outcome accept --actor researcher --rationale "Reviewed the selected files for local handoff" --json
research-hub action execute ACTION_ID --root ./my-study --json
```

Replace `ACTION_ID` with the prepared action's ID. Delivery approval also requires typing the exact displayed hash in an interactive terminal. The action creates a new ZIP under `.research/deliveries/` and records a verified receipt. At least one candidate file is required; prose-only results cannot form a delivery archive. This is an **accepted-proposal handoff**, not manuscript publication authorization, journal submission, or a cloud upload.

For an opt-in pre-submission checklist across five pillars (`manuscript_binding`, `delivery_candidates`, `paper_memory`, `bibliography`, and `run_receipts`), run:

```sh
research-hub project submission-readiness --root ./my-study --project study --json
research-hub project submission-waiver --root ./my-study --project study --check-id paper_memory.unresolved_gaps --action record --actor researcher --rationale "Documented in limitations" --json
```

`submission-readiness` (`GET /api/v1/projects/{id}/submission-readiness`) is strictly read-only (`publication_authorized: false`) and never alters Tier A `action prepare`. Explicit human waivers (`POST /api/v1/projects/{id}/submission-waiver` with `X-Human-Token`, or interactive terminal confirmation on CLI) bind to the current `snapshot_fingerprint` and become stale automatically whenever project inputs change.

For deterministic Stage 1–3 gates and upstream-to-downstream lineage tracking (`v1.8.0`):

- **`project gates` (`GET /api/v1/projects/{id}/gates`)** evaluates Stage 1 operational coverage & body completeness (`assess_body_completeness`), claim-to-source receipt ceilings (`claim_level <= source receipt`), optional 5-axis Stage 2 direction reviews (`POST .../direction-review`), `design_brief.md` readiness, and optional `Stage3ResearchPlan` v1.1 (`POST .../research-plan`), emitting `stage_gates` / `lineage` checks into `submission-readiness` whenever active or violated.
- **`project dependencies` (`GET/POST /api/v1/projects/{id}/dependencies`)** tracks acyclic `artifact_dependencies` (`derived_from`, `cites`, `supports`, `renders`, `feeds`, `validates`) and propagates `stale / needs review` across `snapshot()`, `decision-preview`, and `manuscript impact` when upstream files or records change.

<a id="boundaries-and-recovery"></a>

## Boundaries and recovery

| Situation | Inspect and continue |
|---|---|
| Registered files changed | Run `manuscript impact`; register the intended revision and prepare a new task. Old acceptance does not cover new bytes. |
| Manuscript authority changed | Inspect manuscript state and alignment warnings. Run `manuscript rebind` explicitly to update artifacts/questions while preserving human-authored contract/alignment. |
| Interrupted task still says `running` | Inspect retained output. Use `task recover` only after the executor host exits; a live owner blocks recovery. |
| Delivery was interrupted | Use `action reconcile` or `action recover --resolution inspect|retry|abandon` to inspect, safely complete, or abandon an interrupted ZIP write without overwriting conflicting files. |
| NotebookLM authentication failed | Treat it as degraded/unchecked until a fresh visible login and operation succeeds. See [NotebookLM troubleshooting](notebooklm-troubleshooting.md). |

```sh
research-hub manuscript impact --root ./my-study --project study --json
research-hub task recover TASK_ID --root ./my-study --json
research-hub action reconcile ACTION_ID --root ./my-study --json
```

Run only the command matching the state you have inspected. Recovery moves an interrupted task to `blocked` with an unknown outcome; it does not rerun it or accept retained text. Preserve `.research/tasks/TASK_ID/` when investigating.

The SQLite ledger references the existing workflow YAML and public manuscript JSON. It does not automatically advance the workflow's eight stages or replace the writing skill's authority. Impact reporting conservatively lists sections that need human review; it does not understand and synchronize scientific meaning.

Workspace approval covers workspace proposal tasks and the local delivery action. Legacy direct-write CLI, MCP, dashboard, and cloud tools do not automatically enter that approval path. Local approval sessions assert operator presence; they do not establish user identity on a shared machine. See [developer architecture](workspace-architecture.md) for the precise boundaries.

<a id="verification"></a>

## Verification and remaining checks

**2026-10-07 — source pin update.** Installation now uses the merged producer commit and integrity values above. See the [verification report](workspace-verification.md) for current integration checks. The historical live runs below were not rerun against the new producer by this documentation update.

**2026-09-08 — historical preview evidence; scientific acceptance pending.** The public adapter manifest check passed for commit `1b2ca75c0bd68d10a939edb4039525322fe2a837`. Its manifest SHA256 was `9341d6a87a3f01a5f9d3c705e8f6f4bcd5fa88b4fa6d67ade70d81801b9726f6`. Offline contracts, real browser flows and two live proposal tasks have been exercised. The [verification report](workspace-verification.md) separates passes, failures, targeted corrections and remaining clean-installation checks.

Those two historical live Codex tasks returned proposals awaiting human review; this is not a claim that a complete scientific workflow or NotebookLM operation succeeded. The last recorded NotebookLM authentication attempt failed and was not reverified. Demo fixtures and screenshots establish only the illustrated local behavior.

For your installation, inspect `research-hub project demo --help`, run the demo in an empty directory, and verify the chosen adapter with `--check`. Inspect actual provider readiness before a connected task. Developers should record the checkout revision, exact commands, outcomes, and remaining limits using the [architecture guide](workspace-architecture.md) and [live smoke checklist](live-smoke.md).
