import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { translator } from "./i18n";
import { LibraryCollection, type LibrarySnapshot } from "./LibraryCollection";
import { LiteratureLibrary } from "./LiteratureLibrary";
import { SynthesisMatrix } from "./SynthesisMatrix";
import type { Project, ProjectDetail, ResearchRecord, Workspace } from "./types";

const t = translator("en");

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  window.history.replaceState({}, "", "#literature");
});

describe("PR-B frontend speed & UX", () => {
  it("unmounts .catalog-workspace outside split mode and searches summary, abstract, working_summary, and reading_scope", async () => {
    const user = userEvent.setup();
    const sources: ResearchRecord[] = [
      {
        id: "src-sum",
        kind: "source",
        data: {
          title: "Alpha Paper",
          authors: ["Alice Lin"],
          year: "2024",
          reading_scope: "full-text",
          summary: "UniqueSummaryToken hydrology calibration",
        },
      },
      {
        id: "src-abs",
        kind: "source",
        data: {
          title: "Beta Paper",
          authors: ["Bob Chen"],
          year: "2023",
          reading_scope: "abstract",
          abstract: "UniqueAbstractToken watershed resilience",
        },
      },
      {
        id: "src-ws",
        kind: "source",
        data: {
          title: "Gamma Paper",
          authors: ["Carol Wu"],
          year: "2022",
          reading_scope: "metadata",
          working_summary: {
            text: "UniqueWorkingSummaryToken agent memory",
            source_revision: "a".repeat(64),
            previous_revision: "0".repeat(64),
            saved_at: "2026-12-01T00:00:00Z",
            artifact_id: "art-1",
            artifact_sha256: "b".repeat(64),
          },
        },
      },
    ];

    const { container } = render(
      <LiteratureLibrary
        sources={sources}
        screenings={[]}
        t={t}
        onScreen={vi.fn()}
        onPrepare={vi.fn()}
      />,
    );

    expect(container.querySelector(".catalog-workspace")).not.toBeNull();

    // Expanded search hits summary, abstract, working_summary, and reading_scope
    const searchBox = screen.getByRole("searchbox", { name: t("catalogSearch") });
    await user.type(searchBox, "UniqueSummaryToken");
    expect(within(container.querySelector(".catalog-list")!).getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Alpha Paper" })).toBeVisible();

    await user.clear(searchBox);
    await user.type(searchBox, "UniqueAbstractToken");
    expect(screen.getByRole("heading", { name: "Beta Paper" })).toBeVisible();

    await user.clear(searchBox);
    await user.type(searchBox, "UniqueWorkingSummaryToken");
    expect(screen.getByRole("heading", { name: "Gamma Paper" })).toBeVisible();

    await user.clear(searchBox);
    await user.type(searchBox, "full-text");
    expect(within(container.querySelector(".catalog-list")!).getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Alpha Paper" })).toBeVisible();

    await user.clear(searchBox);

    // Switching to table / matrix / timeline unmounts .catalog-workspace completely
    await user.click(screen.getByRole("button", { name: t("catalogViewTable") }));
    expect(container.querySelector(".catalog-workspace")).toBeNull();

    await user.click(screen.getByRole("button", { name: t("catalogViewMatrix") }));
    expect(container.querySelector(".catalog-workspace")).toBeNull();

    await user.click(screen.getByRole("button", { name: t("catalogViewTimeline") }));
    expect(container.querySelector(".catalog-workspace")).toBeNull();

    await user.click(screen.getByRole("button", { name: t("catalogViewSplit") }));
    expect(container.querySelector(".catalog-workspace")).not.toBeNull();

    // SynthesisMatrix is wrapped with React.memo
    expect((SynthesisMatrix as unknown as { $$typeof?: symbol }).$$typeof).toBe(
      Symbol.for("react.memo"),
    );
  });

  it("preserves search query across Obsidian scope toggles in LibraryCollection", async () => {
    const user = userEvent.setup();
    const workspaceSources: ResearchRecord[] = [
      {
        id: "ws-1",
        kind: "source",
        data: { title: "Flood Forecasting Study", reading_scope: "abstract" },
      },
      {
        id: "ws-2",
        kind: "source",
        data: { title: "Unrelated Robotics Paper", reading_scope: "abstract" },
      },
    ];
    const snapshot: LibrarySnapshot = {
      schema_version: 1,
      captured_at: "2026-12-01T10:00:00Z",
      vault_label: "VaultOne",
      read_only: true,
      body_read: false,
      collections: [{ id: "c1", name: "Hydrology", note_count: 2 }],
      notes: [
        {
          id: "obsidian:1234567890abcdef12345678",
          kind: "library-note",
          data: {
            title: "Flood Vault Note",
            origin: "obsidian",
            read_only: true,
            note_path: "notes/flood.md",
            reading_level: "note-metadata",
          },
        },
        {
          id: "obsidian:abcdef1234567890abcdef12",
          kind: "library-note",
          data: {
            title: "Compiler Design Note",
            origin: "obsidian",
            read_only: true,
            note_path: "notes/compiler.md",
            reading_level: "note-metadata",
          },
        },
      ],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse(snapshot)),
    );

    render(
      <LibraryCollection
        sources={workspaceSources}
        screenings={[]}
        t={t}
        onScreen={vi.fn()}
        onPrepare={vi.fn()}
      />,
    );

    const searchBox = screen.getByRole("searchbox", { name: t("catalogSearch") });
    await user.type(searchBox, "Flood");
    expect(screen.getByRole("heading", { name: "Flood Forecasting Study" })).toBeVisible();

    // Load Obsidian library (switches scope to "obsidian"): query stays "Flood" and selects matching vault note
    await user.click(screen.getByRole("button", { name: t("libraryLoad") }));
    expect(await screen.findByRole("heading", { name: "Flood Vault Note" })).toBeVisible();
    expect(screen.getByRole("searchbox", { name: t("catalogSearch") })).toHaveValue("Flood");

    // Toggle to "all" and back to "workspace": query still preserved
    await user.selectOptions(screen.getByLabelText(t("libraryScope")), "all");
    expect(screen.getByRole("searchbox", { name: t("catalogSearch") })).toHaveValue("Flood");
    await user.selectOptions(screen.getByLabelText(t("libraryScope")), "workspace");
    expect(screen.getByRole("searchbox", { name: t("catalogSearch") })).toHaveValue("Flood");
    expect(screen.getByRole("heading", { name: "Flood Forecasting Study" })).toBeVisible();
  });

  it("shows in-place preview in Table, Matrix, and Timeline without forcing split mode until Open in Split reader is clicked", async () => {
    const user = userEvent.setup();
    const sources: ResearchRecord[] = [
      {
        id: "src-1",
        kind: "source",
        data: {
          title: "First Study",
          authors: ["Alice Lin"],
          year: "2024",
          reading_scope: "full-text",
          summary: "First summary text.",
        },
      },
      {
        id: "src-2",
        kind: "source",
        data: {
          title: "Second Study",
          authors: ["Bob Chen"],
          year: "2025",
          reading_scope: "abstract",
          abstract: "Second abstract excerpt.",
        },
      },
    ];

    render(
      <LiteratureLibrary
        sources={sources}
        screenings={[]}
        t={t}
        onScreen={vi.fn()}
        onPrepare={vi.fn()}
      />,
    );

    // Table view: click Second Study -> stays in Table view and shows preview
    await user.click(screen.getByRole("button", { name: t("catalogViewTable") }));
    await user.click(screen.getByRole("button", { name: "Second Study" }));
    expect(screen.getByRole("button", { name: t("catalogViewTable") })).toHaveAttribute("aria-pressed", "true");
    const preview = screen.getByRole("region", { name: t("catalogPreviewHint") });
    expect(within(preview).getByRole("heading", { name: "Second Study", level: 3 })).toHaveFocus();
    expect(within(preview).getByText("Second abstract excerpt.")).toBeVisible();
    expect(within(preview).getByText(/Bob Chen · 2025/)).toBeVisible();

    // Matrix view: click First Study -> stays in Matrix view and updates preview
    await user.click(screen.getByRole("button", { name: t("catalogViewMatrix") }));
    const matrix = screen.getByRole("region", { name: /Synthesis Matrix/i });
    await user.click(within(matrix).getByRole("button", { name: /First Study/ }));
    expect(screen.getByRole("button", { name: t("catalogViewMatrix") })).toHaveAttribute("aria-pressed", "true");
    expect(within(screen.getByRole("region", { name: t("catalogPreviewHint") })).getByText("First summary text.")).toBeVisible();

    // Timeline view: click Second Study -> stays in Timeline view and updates preview
    await user.click(screen.getByRole("button", { name: t("catalogViewTimeline") }));
    const col2025 = screen.getByRole("region", { name: "2025" });
    await user.click(within(col2025).getByRole("button", { name: /Second Study/ }));
    expect(screen.getByRole("button", { name: t("catalogViewTimeline") })).toHaveAttribute("aria-pressed", "true");

    // Explicit "Open in Split reader" button transitions to split view
    const updatedPreview = screen.getByRole("region", { name: t("catalogPreviewHint") });
    await user.click(within(updatedPreview).getByRole("button", { name: t("catalogOpenInSplit") }));
    expect(screen.getByRole("button", { name: t("catalogViewSplit") })).toHaveAttribute("aria-pressed", "true");
    const detail = screen.getByRole("complementary", { name: t("catalogDetail") });
    expect(within(detail).getByRole("heading", { name: "Second Study" })).toHaveFocus();
  });

  it("provides standalone manual notes/summary editor when source has no observation artifact", async () => {
    const user = userEvent.setup();
    const onCurate = vi.fn().mockResolvedValue(undefined);
    const sha = "a".repeat(64);
    const artifact = {
      id: "art-obs",
      project_id: "proj-1",
      source_record_id: "src-with-obs",
      role: "evidence",
      path: "reports/obs.md",
      sha256: sha,
      current: true,
    };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({
          ok: true,
          preview: {
            artifact_id: "art-obs",
            sha256: sha,
            path: "reports/obs.md",
            text: "Artifact draft.",
          },
        }),
      ),
    );
    const sources: ResearchRecord[] = [
      {
        id: "src-no-obs",
        kind: "source",
        data: {
          title: "Manual Notes Paper",
          reading_scope: "abstract",
        },
      },
      {
        id: "src-with-obs",
        kind: "source",
        data: {
          id: "src-with-obs",
          title: "Artifact Paper",
          reading_scope: "full-text",
          source_records: [
            {
              observation_id: "obs-1",
              work_id: "w-1",
              source_id: "src-with-obs",
              evidence_level: "generated-summary",
              status: "available",
              text_path: "reports/obs.md",
              text_sha256: sha,
            },
          ],
        },
      },
    ];

    render(
      <LiteratureLibrary
        sources={sources}
        screenings={[]}
        t={t}
        onScreen={vi.fn()}
        onCurate={onCurate}
        onPrepare={vi.fn()}
        observationRead={{ projectId: "proj-1", artifacts: [artifact], active: true, revision: 0 }}
      />,
    );

    // Source without observation artifact shows Edit notes & summary toggle
    const toggleBtn = screen.getByRole("button", { name: t("catalogEditNotes") });
    await user.click(toggleBtn);
    const textarea = screen.getByPlaceholderText(t("catalogNotesPlaceholder"));
    await user.type(textarea, "Windows researcher manual working summary.");
    await user.click(screen.getByRole("button", { name: t("catalogSaveNotes") }));

    await waitFor(() => {
      expect(onCurate).toHaveBeenCalledWith("src-no-obs", {
        summary: "Windows researcher manual working summary.",
      });
    });

    // Source with registered observation artifact uses WorkingSummaryEditor instead
    await user.click(screen.getByRole("button", { name: "Artifact Paper" }));
    expect(screen.queryByRole("button", { name: t("catalogEditNotes") })).toBeNull();
    expect(screen.getByRole("button", { name: `${t("workingSummaryReview")} art-obs` })).toBeVisible();
  });

  it("lands on #overview when creating a project, defaults secondary nav open, and persists p pins cleanly", async () => {
    const user = userEvent.setup();
    const existingProject = {
      id: "proj-1",
      title: "Existing Study",
      archetype: "empirical" as const,
      goal: "Baseline goal.",
    };
    const createdProject = {
      id: "new-study",
      title: "New Study",
      archetype: "review" as const,
      goal: "New study goal.",
    };
    let projects: Project[] = [existingProject];
    const detail1: ProjectDetail = {
      ok: true,
      project: existingProject,
      records: [
        {
          id: "src-pin-1",
          kind: "source",
          data: { title: "Pinnable Paper", reading_scope: "full-text" },
        },
      ],
      artifacts: [],
      tasks: [],
      actions: [],
      manuscript: null,
      workflow: null,
      warnings: [],
    };
    const detail2: ProjectDetail = {
      ok: true,
      project: createdProject,
      records: [],
      artifacts: [],
      tasks: [],
      actions: [],
      manuscript: null,
      workflow: null,
      warnings: [],
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/v1/workspace") {
          return jsonResponse({
            ok: true,
            projects,
            protection_scope: "local",
            capabilities: {
              codex: { status: "unavailable", message: "off" },
              writing: { status: "unavailable", message: "off" },
              approval: { status: "available", message: "on" },
            },
          } satisfies Workspace);
        }
        if (url === "/api/v1/projects" && init?.method === "POST") {
          projects = [existingProject, createdProject];
          return jsonResponse({ ok: true, project: createdProject });
        }
        if (url.includes("/projects/new-study")) return jsonResponse(detail2);
        return jsonResponse(detail1);
      }),
    );

    window.history.replaceState({}, "", "#literature");
    const { unmount } = render(<App />);

    const detail = await screen.findByRole("complementary", { name: t("catalogDetail") });
    expect(within(detail).getByRole("heading", { name: "Pinnable Paper" })).toBeVisible();

    // Critical invariant: zero localStorage writes on initial mount
    expect(window.localStorage.length).toBe(0);

    // Secondary navigation defaults open so all 6 links are visible immediately
    const nav = screen.getByRole("navigation");
    expect(within(nav).getAllByRole("link")).toHaveLength(6);
    for (const link of within(nav).getAllByRole("link")) {
      expect(link).toBeVisible();
    }

    // Pressing 'p' pins the focused paper and persists under "research-hub-pins-v1"
    fireEvent.keyDown(window, { key: "p" });
    await waitFor(() => {
      expect(window.localStorage.getItem("research-hub-pins-v1")).toBe(
        JSON.stringify({ "proj-1": ["src-pin-1"] }),
      );
    });

    // Remount restores persisted pins
    unmount();
    render(<App />);
    const detailAfter = await screen.findByRole("complementary", { name: t("catalogDetail") });
    expect(within(detailAfter).getByRole("heading", { name: "Pinnable Paper" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: t("inspectorOpenBtn") }));
    const rail = screen.getByRole("dialog", { name: t("inspectorTitle") });
    await user.click(within(rail).getByRole("tab", { name: new RegExp(t("inspectorTabPinboard")) }));
    expect(within(rail).getByText("Pinnable Paper")).toBeVisible();
    await user.keyboard("{Escape}");

    // Creating a new project lands on #overview
    await user.click(screen.getByRole("button", { name: t("newProject") }));
    await user.type(screen.getByLabelText(new RegExp(`^${t("title")}`)), "New Study");
    await user.type(screen.getByLabelText(new RegExp(`^${t("goal")}`)), "New study goal.");
    await user.click(screen.getByRole("button", { name: t("createProject") }));

    expect(await screen.findByText("New study goal.")).toBeVisible();
    expect(window.location.hash).toBe("#overview");
    expect(screen.getByRole("heading", { level: 1, name: t("overview") })).toBeVisible();
  });

  it("progressively windows 120 sources in Split and Matrix views with Show more and Show all controls", async () => {
    const user = userEvent.setup();
    const sources: ResearchRecord[] = Array.from({ length: 120 }, (_, idx) => ({
      id: `src-win-${idx + 1}`,
      kind: "source",
      data: {
        title: `Windowed Study ${String(idx + 1).padStart(3, "0")}`,
        authors: [`Author${idx + 1} Lin`],
        year: String(2015 + (idx % 10)),
        reading_scope: idx % 2 === 0 ? "full-text" : "abstract",
        tags: [`topic-${idx % 4}`],
      },
    }));

    const { container } = render(
      <LiteratureLibrary
        sources={sources}
        screenings={[]}
        locale="en"
        t={t}
        onScreen={vi.fn()}
        onPrepare={vi.fn()}
      />,
    );

    // Split view starts bounded to 60 rows
    expect(container.querySelectorAll(".catalog-list tbody tr")).toHaveLength(60);
    expect(screen.getByText("Showing 60 of 120")).toBeVisible();

    // Clicking "Show 60 more" reveals all 120 rows in Split view
    await user.click(screen.getByRole("button", { name: "Show 60 more" }));
    expect(container.querySelectorAll(".catalog-list tbody tr")).toHaveLength(120);
    expect(screen.queryByRole("button", { name: /Show all/i })).toBeNull();

    // Switch to Matrix view: starts bounded to 50 rows
    await user.click(screen.getByRole("button", { name: t("catalogViewMatrix") }));
    const matrix = screen.getByRole("region", { name: /Synthesis Matrix/i });
    expect(matrix.querySelectorAll(".vr-matrix-table tbody tr")).toHaveLength(50);
    expect(within(matrix).getByText("Showing 50 of 120 papers")).toBeVisible();

    // Clicking "Show 50 more" expands Matrix from 50 to 100 rows
    await user.click(within(matrix).getByRole("button", { name: "Show 50 more" }));
    expect(matrix.querySelectorAll(".vr-matrix-table tbody tr")).toHaveLength(100);
    expect(within(matrix).getByText("Showing 100 of 120 papers")).toBeVisible();

    // Clicking "Show all (120)" reveals all 120 rows in Matrix view
    await user.click(within(matrix).getByRole("button", { name: "Show all (120)" }));
    expect(matrix.querySelectorAll(".vr-matrix-table tbody tr")).toHaveLength(120);
    expect(within(matrix).queryByRole("button", { name: /Show all/i })).toBeNull();

    // Switch back to Split view and verify "Show all (120)" works from initial 60 rows after filter reset
    await user.click(screen.getByRole("button", { name: t("catalogViewSplit") }));
    const searchBox = screen.getByRole("searchbox", { name: t("catalogSearch") });
    await user.type(searchBox, "Windowed Study");
    expect(container.querySelectorAll(".catalog-list tbody tr")).toHaveLength(60);
    await user.click(screen.getByRole("button", { name: "Show all (120)" }));
    expect(container.querySelectorAll(".catalog-list tbody tr")).toHaveLength(120);
  });

  it("preserves Split and Table progressive expansion across screening, curation, and locale switches", async () => {
    const user = userEvent.setup();
    const sources: ResearchRecord[] = Array.from({ length: 80 }, (_, idx) => ({
      id: `src-keep-${idx + 1}`,
      kind: "source",
      data: {
        title: `Preserved Paper ${String(idx + 1).padStart(2, "0")}`,
        year: "2024",
        reading_scope: "full-text",
      },
    }));
    const tZhTw = translator("zh-TW");

    const { container, rerender } = render(
      <LiteratureLibrary
        projectId="proj-expand"
        sources={sources}
        screenings={[]}
        locale="en"
        t={t}
        onScreen={vi.fn()}
        onPrepare={vi.fn()}
      />,
    );

    // Expand Split view from 60 -> 80
    expect(container.querySelectorAll(".catalog-list tbody tr")).toHaveLength(60);
    await user.click(screen.getByRole("button", { name: "Show 20 more" }));
    expect(container.querySelectorAll(".catalog-list tbody tr")).toHaveLength(80);

    // Screening mutation + curation + locale switch must NOT collapse Split back to 60
    rerender(
      <LiteratureLibrary
        projectId="proj-expand"
        sources={[...sources]}
        screenings={[
          {
            id: "scr-1",
            kind: "screening",
            data: { source_id: "src-keep-1", decision: "include", rationale: "Fits" },
          },
        ]}
        curations={[
          {
            id: "cur-1",
            kind: "source_curation",
            data: { source_id: "src-keep-1", category: "Hydrology" },
          },
        ]}
        locale="zh-TW"
        t={tZhTw}
        onScreen={vi.fn()}
        onPrepare={vi.fn()}
      />,
    );
    expect(container.querySelectorAll(".catalog-list tbody tr")).toHaveLength(80);

    // Switch to Table view, expand 60 -> 80, then mutate screenings + switch locale back to en
    await user.click(screen.getByRole("button", { name: tZhTw("catalogViewTable") }));
    expect(container.querySelectorAll(".catalog-master-table tbody tr")).toHaveLength(60);
    await user.click(screen.getByRole("button", { name: "顯示更多 20 篇" }));
    expect(container.querySelectorAll(".catalog-master-table tbody tr")).toHaveLength(80);

    rerender(
      <LiteratureLibrary
        projectId="proj-expand"
        sources={[...sources]}
        screenings={[
          {
            id: "scr-1",
            kind: "screening",
            data: { source_id: "src-keep-1", decision: "include", rationale: "Fits" },
          },
          {
            id: "scr-2",
            kind: "screening",
            data: { source_id: "src-keep-2", decision: "exclude", rationale: "Off topic" },
          },
        ]}
        locale="en"
        t={t}
        onScreen={vi.fn()}
        onPrepare={vi.fn()}
      />,
    );
    expect(container.querySelectorAll(".catalog-master-table tbody tr")).toHaveLength(80);
  });
});
