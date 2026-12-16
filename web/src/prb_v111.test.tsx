import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { AgentHandoffModal } from "./AgentHandoffModal";
import { resolveReadingScope } from "./citations";
import { DeliveryCard, SubmissionReadinessPanel } from "./Delivery";
import { translator } from "./i18n";
import { LiteratureLibrary } from "./LiteratureLibrary";
import { ProjectPages } from "./Pages";
import { inspectQuickPasteInput, parseQuickPasteInput, SourceEntryForm } from "./SourceEntryForm";
import { SyncHooksPanel } from "./SyncHooksBar";
import { SynthesisMatrix } from "./SynthesisMatrix";
import { TaskCard } from "./Tasks";
import type { DeliveryAction, ProjectDetail, ResearchRecord, Task, Workspace } from "./types";
import { WorkstationInspectorRail } from "./WorkstationInspectorRail";
import { WorkspaceHygieneCard } from "./WorkspaceHygieneCard";

const tEn = translator("en");
const tTw = translator("zh-TW");
const tCn = translator("zh-CN");
const shaA = "a".repeat(64);
const shaB = "b".repeat(64);

const jsonResponse = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const baseWorkspace: Workspace = {
  ok: true,
  workspace_root: "C:/data/my-research",
  projects: [{ id: "p1", title: "Demo Project", archetype: "empirical", goal: "Test" }],
  capabilities: {
    codex: { status: "unavailable", message: "off" },
    writing: { status: "unavailable", message: "off" },
    approval: { status: "unavailable", message: "CLI approval only" },
  },
  protection_scope: "local",
};

function makeDetail(overrides: Partial<ProjectDetail> = {}): ProjectDetail {
  return {
    ok: true,
    revision: "1",
    project: { id: "p1", title: "Demo Project", archetype: "empirical", goal: "Test" },
    artifacts: [],
    records: [
      {
        id: "src-1",
        kind: "source",
        data: {
          title: "Hydrological Coupling Study",
          year: "2025",
          authors: [{ family: "Chen", given: "Wei" }],
          doi: "10.1000/hydro-1",
          reading_scope: "full-text",
          abstract: "Original abstract preserved.",
          tags: ["hydrology"],
        },
      },
      {
        id: "src-2",
        kind: "source",
        data: {
          title: "Soil Moisture Benchmark",
          year: "2024",
          authors: [{ family: "Lin", given: "Mei" }],
          doi: "10.1000/soil-2",
          reading_scope: "Abstract only",
          tags: ["soil"],
        },
      },
    ],
    tasks: [],
    actions: [],
    manuscript: { project: { id: "p1" } },
    workflow: null,
    warnings: [],
    ...overrides,
  };
}

describe("PR B v1.11.0 regression suite", () => {
  beforeEach(() => {
    document.head.innerHTML = "";
    const meta = document.createElement("meta");
    meta.name = "research-hub-csrf-token";
    meta.content = "v111-csrf";
    document.head.appendChild(meta);
    window.localStorage.clear();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("E01: TaskCard rejects missing or mismatched JSON input_hash and atomically resets all fields on valid upload", async () => {
    const { buildHumanApproveCommand } = await import("./HumanApproveNotice");
    expect(buildHumanApproveCommand('C:/data/"my"$ws`test')).toBe(
      'research-hub open --root "C:/data/\\"my\\"\\$ws\\`test" --human-approve',
    );
    const user = userEvent.setup();
    const task: Task = {
      id: "task-e01",
      mode: "handoff",
      operation: "synthesize",
      status: "awaiting_agent",
      action_hash: shaA,
      input_hash: shaB,
    };
    render(
      <TaskCard
        task={task}
        approvalMessage="CLI"
        t={tEn}
        onSaved={vi.fn(async () => {})}
      />,
    );

    await user.click(screen.getByText(tEn("importResult"), { selector: "summary" }));
    const hashInput = screen.getByLabelText(new RegExp(`^${tEn("inputHash")}`));
    const proseInput = screen.getByLabelText(new RegExp(`^${tEn("prose")}`));
    const statusInput = screen.getByLabelText(new RegExp(`^${tEn("outputStatus")}`));
    const artifactsInput = screen.getByLabelText(tEn("outputArtifacts"));
    const fileInput = screen.getByLabelText(tEn("importJsonFile")) as HTMLInputElement;

    await user.type(proseInput, "Prior unsaved prose");
    await user.selectOptions(statusInput, "failed");
    await user.type(artifactsInput, `old/file.md | ${shaA}`);

    const missingHashFile = new File(
      [JSON.stringify({ prose: "Should ignore", status: "completed" })],
      "missing.json",
      { type: "application/json" },
    );
    fireEvent.change(fileInput, { target: { files: [missingHashFile] } });
    expect(await screen.findByRole("alert")).toHaveTextContent(tEn("importJsonMissingHash"));
    expect(proseInput).toHaveValue("Prior unsaved prose");
    expect(statusInput).toHaveValue("failed");
    expect(artifactsInput).toHaveValue(`old/file.md | ${shaA}`);

    const mismatchHashFile = new File(
      [JSON.stringify({ input_hash: shaA, prose: "Wrong task" })],
      "mismatch.json",
      { type: "application/json" },
    );
    fireEvent.change(fileInput, { target: { files: [mismatchHashFile] } });
    expect(await screen.findByRole("alert")).toHaveTextContent(tEn("importJsonHashMismatch"));
    expect(hashInput).toHaveValue(shaB);
    expect(proseInput).toHaveValue("Prior unsaved prose");

    const matchingMinimalFile = new File(
      [JSON.stringify({ input_hash: shaB, prose: "Fresh prose only" })],
      "valid.json",
      { type: "application/json" },
    );
    fireEvent.change(fileInput, { target: { files: [matchingMinimalFile] } });
    await waitFor(() => expect(proseInput).toHaveValue("Fresh prose only"));
    expect(statusInput).toHaveValue("completed");
    expect(artifactsInput).toHaveValue("");
  });

  it("E03: Design dependencies only enable Re-link for relinkable stale triggers and inspect relink response", async () => {
    const { buildHumanApproveCommand } = await import("./HumanApproveNotice");
    expect(buildHumanApproveCommand('C:/data/"my"$ws`test')).toBe(
      'research-hub open --root "C:/data/\\"my\\"\\$ws\\`test" --human-approve',
    );
    const user = userEvent.setup();
    const detail = makeDetail({
      stale_impact: {
        dependency_count: 2,
        has_stale: true,
        stale_count: 2,
        stale_nodes: [
          { kind: "artifact", id: "art-1", status: "stale_needs_review", direct: true, triggers: ["artifact_modified_or_missing"] },
          { kind: "claim", id: "clm-1", status: "stale_needs_review", direct: true, triggers: ["claim_source"] },
        ],
        stale_artifact_ids: ["art-1"],
        stale_claim_ids: ["clm-1"],
        stale_figure_ids: [],
        stale_manuscript_ids: [],
        dependencies_digest: shaA,
      },
    });
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/dependencies") && (!init?.method || init.method === "GET")) {
        return jsonResponse({
          ok: true,
          project_id: "p1",
          dependencies: [
            {
              id: "dep-art",
              project_id: "p1",
              upstream_kind: "artifact",
              upstream_id: "art-1",
              downstream_kind: "figure",
              downstream_id: "fig-1",
              relation: "renders",
              created_at: "2026-12-03T10:00:00Z",
            },
            {
              id: "dep-claim",
              project_id: "p1",
              upstream_kind: "claim",
              upstream_id: "clm-1",
              downstream_kind: "manuscript",
              downstream_id: "ms-1",
              relation: "supports",
              created_at: "2026-12-03T10:00:00Z",
            },
          ],
          stale_impact: detail.stale_impact,
        });
      }
      if (url.endsWith("/dependencies/dep-art/relink")) {
        return jsonResponse({
          ok: true,
          relinked: false,
          hash_updated: false,
          noop_reason: "no_newer_revision_found",
          remaining_stale_reasons: ["manual_review_pending"],
          dependencies: [],
          stale_impact: detail.stale_impact,
        });
      }
      return jsonResponse({ ok: true });
    });
    vi.stubGlobal("fetch", fetchMock);
    const onSaved = vi.fn(async () => {});

    render(
      <ProjectPages
        detail={detail}
        workspace={baseWorkspace}
        page="design"
        locale="en"
        t={tEn}
        onSaved={onSaved}
        navigate={vi.fn()}
      />,
    );

    const relinkButtons = await screen.findAllByRole("button", { name: tEn("staleRelinkLatest") });
    expect(relinkButtons).toHaveLength(2);
    expect(relinkButtons[0]).toBeEnabled();
    expect(relinkButtons[1]).toBeDisabled();
    expect(relinkButtons[1]).toHaveAttribute("title", tEn("dependenciesNotRelinkable"));

    await user.click(relinkButtons[0]);
    expect(
      await screen.findByText(new RegExp(`${tEn("dependenciesRelinkNoop")}.*no_newer_revision_found`)),
    ).toBeVisible();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("E07/E17/E18/U04: SourceEntryForm auto-focuses quick-paste, decodes LaTeX, warns on multi/unclosed BibTeX, and protects unsaved notes", async () => {
    const parsed = parseQuickPasteInput(
      `@article{chen2025, author={{National Research Council} and M{\\"u}ller, H.}, title={Coupled \\'etude}, year={2025}, doi={10.1000/x}}`,
    );
    expect(parsed?.kind).toBe("bibtex");
    if (parsed?.kind === "bibtex") {
      expect(parsed.authors).toBe("National Research Council; Müller, H.");
      expect(parsed.title).toBe("Coupled étude");
    }
    const { parseSourceAuthorsInput } = await import("./SourceEntryForm");
    expect(parseSourceAuthorsInput("Müller, H.")).toEqual(["Müller, H."]);
    expect(parseSourceAuthorsInput("Doe, Jane")).toEqual(["Doe, Jane"]);
    expect(parseSourceAuthorsInput("Elena Vance, Marcus Chen")).toEqual(["Elena Vance", "Marcus Chen"]);
    expect(parseSourceAuthorsInput("Smith, John; Doe, Jane")).toEqual(["Smith, John", "Doe, Jane"]);

    const multiInspection = inspectQuickPasteInput(
      `@article{a, title={First}}\n@article{b, title={Second}}`,
    );
    expect(multiInspection.warnings).toContain("multi_entry");
    const unclosedInspection = inspectQuickPasteInput(`@article{a, title={First}`);
    expect(unclosedInspection.warnings).toContain("unclosed");

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/lookup-doi")) {
        return jsonResponse({
          ok: true,
          found: true,
          doi: "10.1000/new",
          provider: "crossref",
          result: {
            title: "Resolved Paper Title",
            authors: ["Jane Doe"],
            year: "2026",
            venue: "Water Res.",
            doi: "10.1000/new",
            url: "https://doi.org/10.1000/new",
            provider: "crossref",
            already_added: false,
          },
          results: [],
          warnings: [],
        });
      }
      return jsonResponse({ ok: true });
    });
    vi.stubGlobal("fetch", fetchMock);

    const { buildHumanApproveCommand } = await import("./HumanApproveNotice");
    expect(buildHumanApproveCommand('C:/data/"my"$ws`test')).toBe(
      'research-hub open --root "C:/data/\\"my\\"\\$ws\\`test" --human-approve',
    );
    const user = userEvent.setup();
    render(
      <SourceEntryForm
        projectId="p1"
        t={tEn}
        autoFocusQuickPaste
        onSubmitSource={vi.fn(async () => {})}
      />,
    );

    const quickInput = screen.getByLabelText(tEn("quickPasteLabel"));
    expect(quickInput).toHaveFocus();

    await user.type(screen.getByLabelText(new RegExp(`^${tEn("title")}`)), "First Paper");
    await user.type(screen.getByLabelText(tEn("doi")), "10.1000/first");
    await user.type(screen.getByLabelText(tEn("catalogMetaSummary")), "My unsaved research note");
    await user.type(quickInput, "10.1000/new");
    await user.click(screen.getByRole("button", { name: tEn("quickPasteApply") }));

    expect(await screen.findByText(tEn("quickPasteNotesProtected"))).toBeVisible();
    await user.click(screen.getByRole("button", { name: tEn("quickPasteKeepNotes") }));
    expect(screen.getByLabelText(new RegExp(`^${tEn("title")}`))).toHaveValue("Resolved Paper Title");
    expect(screen.getByLabelText(tEn("catalogMetaSummary"))).toHaveValue("My unsaved research note");
  });

  it("E08/E09/E19/U06: AgentHandoffModal shows 3-line All breakdown, blocks >500 cap, uses task-scoped matrix path, and separates Original abstract vs My notes", async () => {
    const { buildHumanApproveCommand } = await import("./HumanApproveNotice");
    expect(buildHumanApproveCommand('C:/data/"my"$ws`test')).toBe(
      'research-hub open --root "C:/data/\\"my\\"\\$ws\\`test" --human-approve',
    );
    const user = userEvent.setup();
    const sources501: ResearchRecord[] = Array.from({ length: 501 }, (_, idx) => ({
      id: `src-${idx + 1}`,
      kind: "source",
      data: { title: `Paper ${idx + 1}`, reading_scope: idx === 0 ? "full-text" : "metadata-only" },
    }));
    const obsidianNote: ResearchRecord = {
      id: "obs-1",
      kind: "library-note",
      data: { title: "Obsidian Note 1" },
    };

    const { rerender } = render(
      <AgentHandoffModal
        open
        onClose={vi.fn()}
        projectId="p1"
        projectTitle="Cap Test"
        initialScope="filtered"
        filteredRecords={[...sources501, obsidianNote]}
        screenings={new Map()}
        citeKeyMap={new Map()}
        locale="en"
        t={tEn}
        onCreateHandoffTask={vi.fn(async () => ({ id: "task-x" }))}
      />,
    );

    expect(screen.getByText(`${tEn("handoffBreakdownFiltered")}: 502`)).toBeVisible();
    expect(screen.getByText(`${tEn("handoffBreakdownWorkspace")}: 501`)).toBeVisible();
    expect(screen.getByText(`${tEn("handoffBreakdownObsidian")}: 1`)).toBeVisible();
    expect(screen.getByRole("alert")).toHaveTextContent(`${tEn("handoffSourceCapExceeded")} (501 / 500)`);

    rerender(
      <AgentHandoffModal
        open
        onClose={vi.fn()}
        projectId="p1"
        projectTitle="Prompt Test"
        initialScope="filtered"
        filteredRecords={sources501.slice(0, 1)}
        screenings={new Map()}
        citeKeyMap={new Map()}
        locale="zh-TW"
        t={tTw}
        onCreateHandoffTask={vi.fn(async () => ({ id: "task-z" }))}
      />,
    );
    await user.click(
      screen.getByRole("button", { name: new RegExp(tTw("handoffPresetSummaryTitle")) }),
    );
    const promptTextarea = document.querySelector("textarea") as HTMLTextAreaElement | null;
    const preText = promptTextarea?.value ?? "";
    expect(preText).toContain("analyst_inference");
    expect(preText).toContain("source_record_id");
    expect(preText).toContain("native-summary-context");

    render(
      <LiteratureLibrary
        sources={[
          {
            id: "src-prov",
            kind: "source",
            data: {
              title: "Provenance Paper",
              abstract: "Publisher abstract verbatim.",
              summary: "Researcher private note.",
            },
          },
        ]}
        screenings={[]}
        t={tEn}
        onScreen={vi.fn(async () => {})}
        onPrepare={vi.fn()}
      />,
    );
    expect(screen.getByText(tEn("catalogMyNotes"))).toBeVisible();
    expect(screen.getByText("Researcher private note.")).toBeVisible();
    expect(screen.queryByText("Publisher abstract verbatim.")).toBeNull();
    await user.click(screen.getByRole("button", { name: tEn("librarySavedAbstract") }));
    expect(screen.getByText("Publisher abstract verbatim.")).toBeVisible();
    expect(tTw("catalogNativeRegistered")).toBe("已綁定證據摘要");
    expect(tCn("catalogNativeRegistered")).toBe("已绑定证据摘要");
  });

  it("E10/E13/U05/U09: Inspector warns and blocks hidden triage, SynthesisMatrix marks rows, pins scope by workspace, and scope normalization handles variants", async () => {
    expect(resolveReadingScope({ reading_scope: "Abstract only" })).toBe("abstract-only");
    expect(resolveReadingScope({ reading_scope: "METADATA ONLY" })).toBe("metadata-only");
    expect(resolveReadingScope({ reading_scope: "full text" })).toBe("full-text");

    const { buildHumanApproveCommand } = await import("./HumanApproveNotice");
    expect(buildHumanApproveCommand('C:/data/"my"$ws`test')).toBe(
      'research-hub open --root "C:/data/\\"my\\"\\$ws\\`test" --human-approve',
    );
    const user = userEvent.setup();
    const detail = makeDetail();
    const onQuickScreen = vi.fn(async () => {});
    const onRevealSource = vi.fn();

    render(
      <WorkstationInspectorRail
        open
        projectId="p1"
        detail={detail}
        focusedSourceId="src-1"
        onSelectSource={vi.fn()}
        pinnedSourceIds={[]}
        onTogglePin={vi.fn()}
        onClearPins={vi.fn()}
        onQuickScreen={onQuickScreen}
        onOpenInReader={vi.fn()}
        onNavigate={vi.fn()}
        onClose={vi.fn()}
        hiddenByFilter
        onRevealSource={onRevealSource}
        t={tEn}
      />,
    );

    expect(screen.getByText(tEn("inspectorHiddenByFilter"))).toBeVisible();
    expect(screen.getByRole("button", { name: new RegExp(tEn("include")) })).toBeDisabled();
    expect(screen.getByRole("button", { name: new RegExp(tEn("exclude")) })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: tEn("inspectorShowInReader") }));
    expect(onRevealSource).toHaveBeenCalledWith("src-1");

    const { container } = render(
      <SynthesisMatrix
        sources={detail.records}
        screenings={[]}
        claims={[]}
        selectedId="src-2"
        onSelectPaper={vi.fn()}
        locale="en"
      />,
    );
    expect(container.querySelector('tr[data-source-id="src-2"]')).not.toBeNull();
  });

  it("U05: isolates localStorage pins by workspace_root across separate workspaces with identical project id", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/workspace")) return jsonResponse(baseWorkspace);
      if (url.includes("/projects/p1")) return jsonResponse(makeDetail());
      return jsonResponse({ ok: true });
    });
    vi.stubGlobal("fetch", fetchMock);
    window.localStorage.setItem(
      "research-hub-pins-v1",
      JSON.stringify({ "C:/other/ws::p1": ["src-2"] }),
    );
    window.history.replaceState({}, "", "#literature");
    render(<App />);
    const detail = await screen.findByRole("complementary", { name: tEn("catalogDetail") });
    expect(within(detail).getByRole("heading", { name: "Hydrological Coupling Study" })).toBeVisible();

    fireEvent.keyDown(window, { key: "p" });
    await waitFor(() => {
      const stored = JSON.parse(window.localStorage.getItem("research-hub-pins-v1") || "{}");
      expect(stored["C:/data/my-research::p1"]).toEqual(["src-1"]);
      expect(stored["C:/other/ws::p1"]).toEqual(["src-2"]);
    });
  });

  it("E20 & E23: SubmissionReadinessPanel ignores stale async responses and DeliveryCard shows receipt snapshot + Re-verify disk ZIP", async () => {
    let resolveFirst!: (res: Response) => void;
    let callNum = 0;
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/submission-readiness")) {
        callNum += 1;
        if (callNum === 1) {
          return new Promise<Response>((resolve) => {
            resolveFirst = resolve;
          });
        }
        return Promise.resolve(
          jsonResponse({
            ok: true,
            project_id: "p1",
            verdict: "ready",
            blocking_count: 0,
            warning_count: 0,
            waived_count: 0,
            snapshot_fingerprint: shaB,
            checks: [],
            waivers: [],
            publication_authorized: false,
            semantic_acceptance: "not_performed",
          }),
        );
      }
      if (url.endsWith("/reconcile")) return Promise.resolve(jsonResponse({ ok: true }));
      if (url.endsWith("/preview")) {
        return Promise.resolve(
          jsonResponse({ ok: true, entries: [{ name: "disk.txt", size: 12 }], total_entries: 1 }),
        );
      }
      return Promise.resolve(jsonResponse({ ok: true }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const { buildHumanApproveCommand } = await import("./HumanApproveNotice");
    expect(buildHumanApproveCommand('C:/data/"my"$ws`test')).toBe(
      'research-hub open --root "C:/data/\\"my\\"\\$ws\\`test" --human-approve',
    );
    const user = userEvent.setup();
    const { rerender } = render(
      <SubmissionReadinessPanel
        projectId="p1"
        projectRevision={1}
        workspaceRoot="C:/data/my-research"
        t={tEn}
      />,
    );

    await user.click(screen.getByRole("button", { name: tEn("loadSubmissionReadiness") }));
    rerender(
      <SubmissionReadinessPanel
        projectId="p1"
        projectRevision={2}
        workspaceRoot="C:/data/my-research"
        t={tEn}
      />,
    );
    await user.click(screen.getByRole("button", { name: tEn("loadSubmissionReadiness") }));
    expect(await screen.findByText(shaB)).toBeVisible();

    resolveFirst(
      jsonResponse({
        ok: true,
        project_id: "p1",
        verdict: "blocked",
        blocking_count: 1,
        warning_count: 0,
        waived_count: 0,
        snapshot_fingerprint: shaA,
        checks: [],
        waivers: [],
        publication_authorized: false,
        semantic_acceptance: "not_performed",
      }),
    );
    await waitFor(() => {
      expect(screen.queryByText(shaA)).toBeNull();
    });
    expect(screen.getByText(shaB)).toBeVisible();

    const action: DeliveryAction = {
      id: "act-1",
      kind: "delivery_bundle",
      status: "completed",
      action_hash: shaA,
      packet: { project: { id: "p1" } },
      receipt: {
        path: "deliveries/bundle.zip",
        sha256: shaA,
        verified_at: "2026-12-13T10:00:00Z",
        entries: [{ name: "manifest.json", size: 64 }],
      },
    };
    const onSaved = vi.fn(async () => {});
    render(
      <DeliveryCard
        projectId="p1"
        action={action}
        workspaceRoot="C:/data/my-research"
        t={tEn}
        onSaved={onSaved}
      />,
    );

    expect(screen.getByText(tEn("deliveryReceiptSnapshotBadge"))).toBeVisible();
    await user.click(screen.getByRole("button", { name: tEn("deliveryReverifyZip") }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(tEn("deliveryReconciled")));
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/actions/act-1/reconcile", expect.anything());
  });

  it("U01/U02/U08/Hygiene: copies --human-approve command, links .md/.txt/.pdf evidence, shows 4-line NLM scope & collisions, and runs two-step Workspace Hygiene cleanup", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/artifacts")) return jsonResponse({ ok: true });
      if (url.endsWith("/notebooklm/upload")) {
        return jsonResponse({
          ok: true,
          status: "uploaded",
          notebook_id: "nb-1",
          notebook_name: "Demo NB",
          notebook_url: "https://notebooklm.google.com/notebook/nb-1",
          uploaded_count: 1,
          skipped_duplicates: 0,
          verified_duplicates: 0,
          title_collision_skipped: 1,
          possible_duplicates: [{ source_id: "src-2", title: "Soil Moisture Benchmark", doi: "10.1000/soil-2", reason: "title_collision" }],
          preserved_count: 1,
          preserved_files: ["exports/notes.md"],
          failed_count: 0,
        });
      }
      if (url.endsWith("/workspace/hygiene")) {
        return jsonResponse({
          ok: true,
          dry_run: true,
          applied: false,
          reclaimable_count: init?.method === "POST" ? 0 : 2,
          reclaimable_bytes: init?.method === "POST" ? 0 : 2048,
          preserved_user_edits: ["exports/human.md"],
          categories: {
            stale_locks: { count: 1, bytes: 128 },
            orphan_exports: { count: 1, bytes: 1920 },
          },
        });
      }
      if (url.endsWith("/workspace/hygiene/cleanup")) {
        const parsedBody = init?.body ? JSON.parse(String(init.body)) : {};
        const dryRun = parsedBody.dry_run ?? true;
        return jsonResponse({
          ok: true,
          dry_run: dryRun,
          applied: !dryRun,
          deleted_count: dryRun ? 0 : 2,
          reclaimed_bytes: dryRun ? 0 : 2048,
          preserved_user_edits: ["exports/human.md"],
        });
      }
      return jsonResponse({ ok: true });
    });
    vi.stubGlobal("fetch", fetchMock);

    const { buildHumanApproveCommand } = await import("./HumanApproveNotice");
    expect(buildHumanApproveCommand('C:/data/"my"$ws`test')).toBe(
      'research-hub open --root "C:/data/\\"my\\"\\$ws\\`test" --human-approve',
    );
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    render(
      <TaskCard
        task={{ id: "t-u01", mode: "handoff", operation: "review", status: "awaiting_human", action_hash: shaA }}
        approvalMessage="CLI"
        workspaceRoot="C:/data/my-research"
        t={tEn}
        onSaved={vi.fn(async () => {})}
      />,
    );
    expect(
      screen.getByText('research-hub open --root "C:/data/my-research" --human-approve'),
    ).toBeVisible();
    await user.click(screen.getByRole("button", { name: tEn("copyCommand") }));
    expect(writeText).toHaveBeenCalledWith(
      'research-hub open --root "C:/data/my-research" --human-approve',
    );

    const detail = makeDetail();
    const onEvidenceLinked = vi.fn(async () => {});
    render(
      <LiteratureLibrary
        projectId="p1"
        sources={detail.records}
        screenings={[]}
        t={tEn}
        onScreen={vi.fn(async () => {})}
        onPrepare={vi.fn()}
        onEvidenceLinked={onEvidenceLinked}
      />,
    );
    await user.click(screen.getByRole("button", { name: tEn("linkFullTextTitle") }));
    await user.type(screen.getByLabelText(tEn("linkFullTextPath")), "sources/paper.exe");
    await user.click(screen.getByRole("button", { name: tEn("linkFullTextAction") }));
    expect(await screen.findByText(tEn("linkFullTextBadExt"))).toBeVisible();

    await user.clear(screen.getByLabelText(tEn("linkFullTextPath")));
    await user.type(screen.getByLabelText(tEn("linkFullTextPath")), "sources/paper.md");
    await user.click(screen.getByRole("button", { name: tEn("linkFullTextAction") }));
    await waitFor(() => expect(onEvidenceLinked).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/projects/p1/artifacts",
      expect.objectContaining({
        body: JSON.stringify({
          path: "sources/paper.md",
          role: "evidence",
          source_record_id: "src-1",
        }),
      }),
    );

    render(
      <SyncHooksPanel
        projectId="p1"
        projectTitle="Demo Project"
        sources={detail.records}
        screeningRecords={[]}
        workspace={{
          ...baseWorkspace,
          capabilities: {
            ...baseWorkspace.capabilities,
            local_integrations: { version: 1, status: "available", nlm_state_present: true },
          },
        }}
        liveIntegrations={{
          credentials: {
            version: 1,
            status: "available",
            nlm_state_present: true,
            zotero_configured: false,
            obsidian_vault_configured: false,
          },
        }}
        locale="en"
      />,
    );
    const breakdown = screen.getByLabelText("NotebookLM upload scope breakdown");
    expect(within(breakdown).getByText(/Target scope: 2 source/)).toBeVisible();
    expect(within(breakdown).getByText(/Full-text declared: 1/)).toBeVisible();
    expect(within(breakdown).getByText(/Abstract-only fallback: 1/)).toBeVisible();
    expect(within(breakdown).getByText(/Metadata-only: 0/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: /Upload to NotebookLM/ }));
    expect(await screen.findByText(/Skipped 1 possible title collision/)).toBeVisible();
    expect(screen.getByText(/Preserved 1 existing edited export file/)).toBeVisible();

    render(<WorkspaceHygieneCard locale="en" t={tEn} />);
    await user.click(screen.getByRole("button", { name: tEn("hygieneInspectBtn") }));
    expect(await screen.findByText(/2 reclaimable item\(s\) · 2\.0 KB/)).toBeVisible();
    expect(screen.getByText("exports/human.md")).toBeVisible();
    await user.click(screen.getByRole("button", { name: tEn("hygieneCleanBtn") }));
    await user.click(screen.getByRole("button", { name: tEn("hygieneConfirmRun") }));
    expect(await screen.findByText(/Cleaned 2 item\(s\), reclaimed 2\.0 KB/)).toBeVisible();
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/workspace/hygiene/cleanup",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ dry_run: false }),
      }),
    );
  });
});
