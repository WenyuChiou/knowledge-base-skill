import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentHandoffModal, buildAgentHandoffPrompt } from "./AgentHandoffModal";
import { resolveReadingScope } from "./citations";
import { DeliveryCard, SubmissionReadinessPanel } from "./Delivery";
import { translator } from "./i18n";
import { parseQuickPasteInput, ProjectPages } from "./Pages";
import { TaskCard } from "./Tasks";
import type { DeliveryAction, ProjectDetail, ResearchRecord, Task, Workspace } from "./types";

const sha = "a".repeat(64);
const shaB = "b".repeat(64);
const tEn = translator("en");

const jsonResponse = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });

function ensureCsrfMeta() {
  let meta = document.querySelector<HTMLMetaElement>(
    'meta[name="research-hub-csrf-token"]',
  );
  if (!meta) {
    meta = document.createElement("meta");
    meta.name = "research-hub-csrf-token";
    document.head.appendChild(meta);
  }
  meta.content = "prb-csrf-token";
}

const baseWorkspace: Workspace = {
  ok: true,
  projects: [{ id: "p1", title: "Hydrology Review", archetype: "review", goal: "Test PR B workflows." }],
  capabilities: {
    codex: { status: "unavailable", message: "off" },
    writing: { status: "unavailable", message: "off" },
    approval: { status: "available", message: "local" },
  },
  protection_scope: "local",
};

const baseDetail: ProjectDetail = {
  ok: true,
  project: baseWorkspace.projects[0],
  artifacts: [],
  records: [],
  tasks: [],
  actions: [],
  manuscript: null,
  workflow: null,
  revision: "rev-1",
  warnings: [],
};

describe("PR B Frontend Workflows", () => {
  beforeEach(() => {
    document.head.innerHTML = "";
    ensureCsrfMeta();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  describe("1. BibTeX / DOI quick-paste, rich Crossref metadata, and save-and-open", () => {
    it("parses BibTeX entries (@article, @inproceedings, @book, @misc) and bare/URL DOIs cleanly", () => {
      const bib = `@article{park2023generative,
  title = {Generative {Agents}: Interactive Simulacra},
  author = {Park, Joon Sung and O'Brien, Joseph C.},
  year = {2023},
  journal = "Proceedings of {UIST} 2023",
  doi = {https://doi.org/10.1145/3586183.3606763},
  url = {https://dl.acm.org/doi/10.1145/3586183.3606763},
  abstract = {Simulates believable human behavior with memory streams.}
}`;
      expect(parseQuickPasteInput(bib)).toEqual({
        kind: "bibtex",
        title: "Generative Agents: Interactive Simulacra",
        authors: "Park, Joon Sung; O'Brien, Joseph C.",
        year: "2023",
        venue: "Proceedings of UIST 2023",
        doi: "10.1145/3586183.3606763",
        locator: "https://dl.acm.org/doi/10.1145/3586183.3606763",
        abstract: "Simulates believable human behavior with memory streams.",
      });

      const inproc = parseQuickPasteInput(
        `@inproceedings{k1, title={Benchmarks}, booktitle={NeurIPS}, year=2024, author={Lin, Wei}}`,
      );
      expect(inproc).toMatchObject({
        kind: "bibtex",
        title: "Benchmarks",
        venue: "NeurIPS",
        year: "2024",
        authors: "Lin, Wei",
      });

      expect(parseQuickPasteInput("https://doi.org/10.1029/2024WR037001")).toEqual({
        kind: "doi",
        doi: "10.1029/2024WR037001",
        locator: "https://doi.org/10.1029/2024WR037001",
      });
      expect(parseQuickPasteInput("10.1038/s41586-024-00001-1")).toEqual({
        kind: "doi",
        doi: "10.1038/s41586-024-00001-1",
        locator: "https://doi.org/10.1038/s41586-024-00001-1",
      });
      expect(parseQuickPasteInput("10.1000/abc(def)")).toEqual({
        kind: "doi",
        doi: "10.1000/abc(def)",
        locator: "https://doi.org/10.1000/abc(def)",
      });
      expect(parseQuickPasteInput("https://doi.org/10.1000/abc(def).")).toEqual({
        kind: "doi",
        doi: "10.1000/abc(def)",
        locator: "https://doi.org/10.1000/abc(def)",
      });
      expect(parseQuickPasteInput("(10.1000/abc).")).toEqual({
        kind: "doi",
        doi: "10.1000/abc",
        locator: "https://doi.org/10.1000/abc",
      });
      expect(parseQuickPasteInput("https://doi.org/10.1000/abc).")).toEqual({
        kind: "doi",
        doi: "10.1000/abc",
        locator: "https://doi.org/10.1000/abc",
      });
      expect(parseQuickPasteInput("10.1000/abc(def)).")).toEqual({
        kind: "doi",
        doi: "10.1000/abc(def)",
        locator: "https://doi.org/10.1000/abc(def)",
      });
      expect(parseQuickPasteInput("not a doi or bibtex")).toBeNull();

      // Non-http(s) BibTeX URL schemes are rejected; falls back to DOI or empty locator
      const unsafeWithDoi = parseQuickPasteInput(
        `@article{x1, title={Safe Check}, doi={10.1000/safe1}, url={javascript:alert(1)}}`,
      );
      expect(unsafeWithDoi).toMatchObject({
        kind: "bibtex",
        locator: "https://doi.org/10.1000/safe1",
      });
      const unsafeNoDoi = parseQuickPasteInput(
        `@misc{x2, title={FTP Only}, url={ftp://example.com/file.pdf}}`,
      );
      expect(unsafeNoDoi).toMatchObject({
        kind: "bibtex",
        locator: "",
      });

      // Backward-compatible underscore reading_scope aliases resolve to canonical hyphenated values
      expect(resolveReadingScope({ reading_scope: "abstract_only" })).toBe("abstract-only");
      expect(resolveReadingScope({ reading_scope: "metadata_only" })).toBe("metadata-only");
    });

    it("populates manual + Add source from BibTeX, preserves metadata, and opens the newly saved paper", async () => {
      const user = userEvent.setup();
      let currentDetail = structuredClone(baseDetail);
      const createdRecord: ResearchRecord = {
        id: "src-bib-1",
        kind: "source",
        data: {
          title: "Basin Governance Under Drought",
          locator: "https://doi.org/10.1029/2024WR037001",
          doi: "10.1029/2024WR037001",
          authors: ["Chen, Wei", "Patel, Asha"],
          year: "2024",
          venue: "Water Resources Research",
          abstract: "Coupled agent-based hydrological simulation.",
          reading_scope: "abstract",
          identity_status: "unverified",
        },
      };

      const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/records") && init?.method === "POST") {
          const body = JSON.parse(String(init.body));
          currentDetail = {
            ...currentDetail,
            records: [{ id: "src-bib-1", kind: body.kind, data: body.data }],
          };
          return jsonResponse({ ok: true, record: currentDetail.records[0] });
        }
        return jsonResponse({ ok: true });
      });
      vi.stubGlobal("fetch", fetchMock);

      let rerenderFn: ((ui: React.ReactElement) => void) | undefined;
      const handleSaved = async () => {
        rerenderFn?.(
          <ProjectPages
            detail={currentDetail}
            workspace={baseWorkspace}
            page="literature"
            locale="en"
            t={tEn}
            onSaved={handleSaved}
            navigate={vi.fn()}
          />,
        );
      };
      const { rerender } = render(
        <ProjectPages
          detail={currentDetail}
          workspace={baseWorkspace}
          page="literature"
          locale="en"
          t={tEn}
          onSaved={handleSaved}
          navigate={vi.fn()}
        />,
      );
      rerenderFn = rerender;

      await user.click(screen.getByRole("button", { name: tEn("catalogAdvanced") }));
      await user.click(screen.getByText(tEn("addSource"), { selector: "summary" }));

      const pasteArea = screen.getByLabelText(tEn("quickPasteLabel"));
      fireEvent.change(pasteArea, {
        target: {
          value: `@article{chen2024basin,
  title = {Basin Governance Under Drought},
  author = {Chen, Wei and Patel, Asha},
  year = {2024},
  journal = {Water Resources Research},
  doi = {10.1029/2024WR037001},
  abstract = {Coupled agent-based hydrological simulation.}
}`,
        },
      });
      await user.click(screen.getByRole("button", { name: tEn("quickPasteApply") }));

      const addForm = pasteArea.closest("form")!;
      expect(within(addForm).getByLabelText(new RegExp(`^${tEn("title")}`))).toHaveValue(
        "Basin Governance Under Drought",
      );
      expect(within(addForm).getByLabelText(tEn("doi"))).toHaveValue("10.1029/2024WR037001");
      expect(within(addForm).getByLabelText(tEn("catalogMetaVenue"))).toHaveValue(
        "Water Resources Research",
      );

      await user.click(within(addForm).getByRole("button", { name: tEn("addSource") }));

      await waitFor(() => {
        const postCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/records"));
        expect(postCall).toBeDefined();
        expect(JSON.parse(String(postCall![1]?.body)).data).toMatchObject({
          title: "Basin Governance Under Drought",
          authors: ["Chen, Wei", "Patel, Asha"],
          year: "2024",
          venue: "Water Resources Research",
          abstract: "Coupled agent-based hydrological simulation.",
          reading_scope: "abstract",
        });
      });

      const reader = screen.getByRole("complementary", { name: tEn("catalogDetail") });
      expect(
        within(reader).getByRole("heading", { name: createdRecord.data.title as string }),
      ).toBeVisible();
    });

    it("looks up bare DOI in + Add source and preserves Crossref rich metadata with limit=10", async () => {
      const user = userEvent.setup();
      let currentDetail = structuredClone(baseDetail);
      const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if ((url.endsWith("/lookup-doi") || url.endsWith("/search")) && init?.method === "POST") {
          return jsonResponse({
            ok: true,
            warnings: [],
            results: [
              {
                source_id: "cr-rich-1",
                title: "Hydrological Coupling Benchmark",
                locator: "https://doi.org/10.1029/2024WR099999",
                doi: "10.1029/2024WR099999",
                authors: ["Du, Hao", "Wei, Lin"],
                year: 2025,
                venue: "Journal of Hydrology",
                abstract: "Full abstract returned from Crossref.",
                reading_scope: "abstract-only",
              },
              {
                source_id: "cr-meta-2",
                title: "Minimal Metadata Paper",
                locator: "https://doi.org/10.1029/2024WR088888",
                doi: "10.1029/2024WR088888",
                authors: [],
                reading_scope: "metadata-only",
              },
            ],
          });
        }
        if (url.endsWith("/records") && init?.method === "POST") {
          const body = JSON.parse(String(init.body));
          currentDetail = {
            ...currentDetail,
            records: [{ id: "src-cr-1", kind: body.kind, data: body.data }],
          };
          return jsonResponse({ ok: true, record: currentDetail.records[0] });
        }
        return jsonResponse({ ok: true });
      });
      vi.stubGlobal("fetch", fetchMock);

      let rerenderFn: ((ui: React.ReactElement) => void) | undefined;
      const handleSaved = async () => {
        rerenderFn?.(
          <ProjectPages
            detail={currentDetail}
            workspace={baseWorkspace}
            page="literature"
            locale="en"
            t={tEn}
            onSaved={handleSaved}
            navigate={vi.fn()}
          />,
        );
      };
      const { rerender } = render(
        <ProjectPages
          detail={currentDetail}
          workspace={baseWorkspace}
          page="literature"
          locale="en"
          t={tEn}
          onSaved={handleSaved}
          navigate={vi.fn()}
        />,
      );
      rerenderFn = rerender;

      await user.click(screen.getByRole("button", { name: tEn("catalogAdvanced") }));
      // 1. Crossref search sends limit: 10 and preserves rich metadata on Add
      const searchInput = screen.getByRole("textbox", {
        name: new RegExp(`^${tEn("searchQuery")}`),
      });
      await user.type(searchInput, "hydrological coupling");
      await user.click(screen.getByRole("button", { name: tEn("searchAction") }));

      const searchCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/search"));
      expect(JSON.parse(String(searchCall![1]?.body))).toEqual({
        query: "hydrological coupling",
        limit: 10,
      });

      const searchSection = (
        await screen.findByRole("heading", { level: 3, name: tEn("searchResults") })
      ).closest("section")!;
      await user.click(within(searchSection).getAllByRole("button", { name: tEn("addSource") })[0]);

      await waitFor(() => {
        const recCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/records"));
        expect(JSON.parse(String(recCall![1]?.body)).data).toMatchObject({
          title: "Hydrological Coupling Benchmark",
          authors: ["Du, Hao", "Wei, Lin"],
          year: "2025",
          venue: "Journal of Hydrology",
          abstract: "Full abstract returned from Crossref.",
          reading_scope: "abstract-only",
        });
      });

      // Verify abstract-only renders proper scope label in LiteratureLibrary reader
      const reader = screen.getByRole("complementary", { name: tEn("catalogDetail") });
      expect(await within(reader).findByText(tEn("catalogAbstractOnly"))).toBeVisible();

      // 2. DOI quick paste in + Add source triggers Crossref pre-fill & maps abstract-only -> <select> "abstract"
      await user.click(screen.getByText(tEn("addSource"), { selector: "summary" }));
      const pasteArea = screen.getByLabelText(tEn("quickPasteLabel"));
      fireEvent.change(pasteArea, { target: { value: "10.1029/2024WR099999" } });
      await user.click(screen.getByRole("button", { name: tEn("quickPasteApply") }));

      const addForm = pasteArea.closest("form")!;
      await waitFor(() => {
        expect(within(addForm).getByLabelText(new RegExp(`^${tEn("title")}`))).toHaveValue(
          "Hydrological Coupling Benchmark",
        );
      });
      expect(within(addForm).getByLabelText(tEn("catalogMetaAuthors"))).toHaveValue(
        "Du, Hao; Wei, Lin",
      );
      expect(within(addForm).getByLabelText(tEn("librarySavedAbstract"))).toHaveValue(
        "Full abstract returned from Crossref.",
      );
      expect(within(addForm).getByLabelText(tEn("catalogDeclareScope"))).toHaveValue("abstract");

      // 3. Re-applying a second BibTeX paste without submitting clears stale fields from the first paste
      fireEvent.change(pasteArea, {
        target: {
          value: `@misc{minimal2026, title = {Second Entry Only}, url = {https://example.org/second}}`,
        },
      });
      await user.click(screen.getByRole("button", { name: tEn("quickPasteApply") }));
      expect(within(addForm).getByLabelText(new RegExp(`^${tEn("title")}`))).toHaveValue(
        "Second Entry Only",
      );
      expect(within(addForm).getByLabelText(new RegExp(`^${tEn("locator")}`))).toHaveValue(
        "https://example.org/second",
      );
      expect(within(addForm).getByLabelText(tEn("doi"))).toHaveValue("");
      expect(within(addForm).getByLabelText(tEn("catalogMetaAuthors"))).toHaveValue("");
      expect(within(addForm).getByLabelText(tEn("catalogYear"))).toHaveValue("");
      expect(within(addForm).getByLabelText(tEn("catalogMetaVenue"))).toHaveValue("");
      expect(within(addForm).getByLabelText(tEn("librarySavedAbstract"))).toHaveValue("");
      expect(within(addForm).getByLabelText(tEn("catalogDeclareScope"))).toHaveValue("metadata");
    });

    it("keeps pasted DOI and locator when Crossref returns only non-matching results", async () => {
      const user = userEvent.setup();
      const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if ((url.endsWith("/lookup-doi") || url.endsWith("/search")) && init?.method === "POST") {
          return jsonResponse({
            ok: true,
            warnings: [],
            results: [
              {
                source_id: "unrelated-1",
                title: "Unrelated Paper Should Not Substitute",
                locator: "https://doi.org/10.9999/unrelated",
                doi: "10.9999/unrelated",
                authors: ["Wrong, Author"],
                year: 2021,
                venue: "Wrong Journal",
                abstract: "Unrelated abstract.",
                reading_scope: "abstract-only",
              },
            ],
          });
        }
        return jsonResponse({ ok: true });
      });
      vi.stubGlobal("fetch", fetchMock);

      render(
        <ProjectPages
          detail={structuredClone(baseDetail)}
          workspace={baseWorkspace}
          page="literature"
          locale="en"
          t={tEn}
          onSaved={vi.fn(async () => {})}
          navigate={vi.fn()}
        />,
      );

      await user.click(screen.getByRole("button", { name: tEn("catalogAdvanced") }));
      await user.click(screen.getByText(tEn("addSource"), { selector: "summary" }));

      const pasteArea = screen.getByLabelText(tEn("quickPasteLabel"));
      fireEvent.change(pasteArea, { target: { value: "10.1029/2024WR012345" } });
      await user.click(screen.getByRole("button", { name: tEn("quickPasteApply") }));

      expect(await screen.findByText(tEn("quickPasteLookupEmpty"))).toBeVisible();
      const addForm = pasteArea.closest("form")!;
      expect(within(addForm).getByLabelText(tEn("doi"))).toHaveValue("10.1029/2024WR012345");
      expect(within(addForm).getByLabelText(new RegExp(`^${tEn("locator")}`))).toHaveValue(
        "https://doi.org/10.1029/2024WR012345",
      );
      expect(within(addForm).getByLabelText(new RegExp(`^${tEn("title")}`))).toHaveValue("");
      expect(within(addForm).getByLabelText(tEn("catalogMetaAuthors"))).toHaveValue("");
      expect(within(addForm).getByLabelText(tEn("librarySavedAbstract"))).toHaveValue("");
    });
  });

  describe("2. Stale dependency one-click relink", () => {
    it("renders Re-link to latest for stale dependencies and calls POST /dependencies/<id>/relink", async () => {
      const user = userEvent.setup();
      const staleDetail: ProjectDetail = {
        ...baseDetail,
        stale_impact: {
          dependency_count: 2,
          has_stale: true,
          stale_count: 1,
          stale_nodes: [
            {
              kind: "artifact",
              id: "art-stale",
              status: "stale_needs_review",
              direct: true,
              triggers: ["artifact_modified_or_missing"],
            },
          ],
          stale_artifact_ids: ["art-stale"],
          stale_claim_ids: [],
          stale_figure_ids: [],
          stale_manuscript_ids: [],
          dependencies_digest: sha,
        },
      };

      const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/dependencies") && (!init?.method || init.method === "GET")) {
          return jsonResponse({
            ok: true,
            project_id: "p1",
            dependencies: [
              {
                id: "dep-stale",
                project_id: "p1",
                upstream_kind: "artifact",
                upstream_id: "art-stale",
                downstream_kind: "figure",
                downstream_id: "fig-1",
                relation: "renders",
                created_at: "2026-12-03T10:00:00Z",
              },
              {
                id: "dep-clean",
                project_id: "p1",
                upstream_kind: "artifact",
                upstream_id: "art-fresh",
                downstream_kind: "table",
                downstream_id: "tbl-1",
                relation: "renders",
                created_at: "2026-12-03T10:00:00Z",
              },
            ],
            stale_impact: staleDetail.stale_impact,
          });
        }
        if (url.endsWith("/dependencies/dep-stale/relink") && init?.method === "POST") {
          return jsonResponse({
            ok: true,
            dependency: {
              id: "dep-stale",
              project_id: "p1",
              upstream_kind: "artifact",
              upstream_id: "art-latest",
              downstream_kind: "figure",
              downstream_id: "fig-1",
              relation: "renders",
              created_at: "2026-12-03T10:00:00Z",
            },
          });
        }
        return jsonResponse({ ok: true });
      });
      vi.stubGlobal("fetch", fetchMock);
      const onSaved = vi.fn(async () => {});

      render(
        <ProjectPages
          detail={staleDetail}
          workspace={baseWorkspace}
          page="design"
          locale="en"
          t={tEn}
          onSaved={onSaved}
          navigate={vi.fn()}
        />,
      );

      const relinkButtons = await screen.findAllByRole("button", {
        name: tEn("staleRelinkLatest"),
      });
      expect(relinkButtons).toHaveLength(1);
      await user.click(relinkButtons[0]);

      await waitFor(() =>
        expect(onSaved).toHaveBeenCalledWith(tEn("dependenciesRelinked")),
      );
      expect(
        fetchMock.mock.calls.some(
          ([u, init]) =>
            String(u) === "/api/v1/projects/p1/dependencies/dep-stale/relink" &&
            init?.method === "POST",
        ),
      ).toBe(true);
      expect(screen.getByText("artifact:art-latest")).toBeInTheDocument();
    });
  });

  describe("3. AgentHandoffModal prompt & skill routing", () => {
    const sampleSource: ResearchRecord = {
      id: "src-1",
      kind: "source",
      data: { title: "Sample Paper", year: "2024", reading_scope: "full-text" },
    };

    it.each(["en", "zh-TW", "zh-CN"] as const)(
      "removes legacy library_snapshot.py and wires summarize & matrix presets cleanly in %s",
      (locale) => {
        const syncPrompt = buildAgentHandoffPrompt({
          preset: "zotero-obsidian",
          records: [sampleSource],
          screenings: new Map(),
          projectId: "p1",
          projectTitle: "Demo",
          locale,
        });
        expect(syncPrompt.prompt).not.toContain("scripts/library_snapshot.py");
        expect(syncPrompt.prompt).toContain("research-hub project show");

        const sumPrompt = buildAgentHandoffPrompt({
          preset: "seven-section-summary",
          records: [sampleSource],
          screenings: new Map(),
          projectId: "p1",
          projectTitle: "Demo",
          locale,
        });
        expect(sumPrompt.operation).toBe("synthesize");
        expect(sumPrompt.skill).toBe("paper-summarize");
        expect(sumPrompt.prompt).toMatch(/5-section|5 段式/);

        const matPrompt = buildAgentHandoffPrompt({
          preset: "triage-gap",
          records: [sampleSource],
          screenings: new Map(),
          projectId: "p1",
          projectTitle: "Demo",
          locale,
        });
        expect(matPrompt.operation).toBe("synthesize");
        expect(matPrompt.skill).toBe("literature-triage-matrix");
        expect(matPrompt.prompt).toMatch(/proposals\/.*-literature-matrix\.md/);
      },
    );

    it("forwards skill from AgentHandoffModal through createHandoffTask", async () => {
      const user = userEvent.setup();
      const onCreateHandoffTask = vi.fn().mockResolvedValue({ id: "task-matrix-1" });
      render(
        <AgentHandoffModal
          open
          initialScope="filtered"
          filteredRecords={[sampleSource]}
          screenings={new Map()}
          projectId="p1"
          projectTitle="Demo"
          locale="en"
          t={tEn}
          onClose={vi.fn()}
          onCreateHandoffTask={onCreateHandoffTask}
        />,
      );

      const dialog = screen.getByRole("dialog", { name: tEn("handoffModalTitle") });
      await user.click(
        within(dialog).getByRole("button", { name: new RegExp(tEn("handoffPresetMatrixTitle")) }),
      );
      await user.click(within(dialog).getByRole("button", { name: tEn("handoffCreateTask") }));

      expect(onCreateHandoffTask).toHaveBeenCalledWith(
        expect.objectContaining({
          operation: "synthesize",
          skill: "literature-triage-matrix",
          selected_source_ids: ["src-1"],
        }),
      );
    });
  });

  describe("4. TaskCard input_hash copy & JSON file upload", () => {
    const taskWithInputHash: Task = {
      id: "task-ih-1",
      operation: "synthesize",
      mode: "handoff",
      status: "awaiting_agent",
      action_hash: sha,
      input_hash: shaB,
    };

    it("shows input_hash with copy button, pre-fills Import host output, and loads valid/invalid JSON files", async () => {
      const user = userEvent.setup();
      const writeText = vi.fn().mockResolvedValue(undefined);
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: { writeText },
      });
      const fetchMock = vi.fn(
        async (_input: RequestInfo | URL, _init?: RequestInit) =>
          jsonResponse({
            ok: true,
            task: { ...taskWithInputHash, status: "awaiting_human" },
          }),
      );
      vi.stubGlobal("fetch", fetchMock);
      const onSaved = vi.fn().mockResolvedValue(undefined);

      render(
        <TaskCard
          task={taskWithInputHash}
          approvalMessage="CLI"
          t={tEn}
          onSaved={onSaved}
        />,
      );

      await user.click(screen.getByText(tEn("taskDetails"), { selector: "summary" }));
      expect(screen.getByText(shaB)).toBeVisible();
      await user.click(screen.getByRole("button", { name: tEn("copyInputHash") }));
      expect(writeText).toHaveBeenCalledWith(shaB);
      expect(await screen.findByText(new RegExp(tEn("inputHashCopied")))).toBeVisible();

      await user.click(screen.getByText(tEn("importResult"), { selector: "summary" }));
      const hashInput = screen.getByLabelText(new RegExp(`^${tEn("inputHash")}`));
      expect(hashInput).toHaveValue(shaB);

      const fileInput = screen.getByLabelText(tEn("importJsonFile")) as HTMLInputElement;

      // Invalid JSON shows inline error
      const badFile = new File(["{not json"], "bad.json", { type: "application/json" });
      fireEvent.change(fileInput, { target: { files: [badFile] } });
      expect(await screen.findByRole("alert")).toHaveTextContent(tEn("importJsonInvalid"));

      // Valid JSON populates fields and submits cleanly
      const goodPayload = {
        input_hash: shaB,
        prose: "Uploaded matrix prose.",
        status: "failed",
        artifacts: [{ path: "proposals/literature-matrix.md", sha256: shaB }],
      };
      const goodFile = new File([JSON.stringify(goodPayload)], "out.json", {
        type: "application/json",
      });
      fireEvent.change(fileInput, { target: { files: [goodFile] } });

      await waitFor(() => {
        expect(hashInput).toHaveValue(shaB);
      });
      expect(screen.getByLabelText(new RegExp(`^${tEn("prose")}`))).toHaveValue(
        "Uploaded matrix prose.",
      );
      expect(screen.getByLabelText(new RegExp(`^${tEn("outputStatus")}`))).toHaveValue("failed");
      expect(screen.getByLabelText(tEn("outputArtifacts"))).toHaveValue(
        `proposals/literature-matrix.md | ${shaB}`,
      );

      await user.click(screen.getByRole("button", { name: tEn("importAction") }));
      await waitFor(() => expect(onSaved).toHaveBeenCalledWith(tEn("resultImported")));
      expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
        input_hash: shaB,
        prose: "Uploaded matrix prose.",
        status: "failed",
        artifacts: [{ path: "proposals/literature-matrix.md", sha256: shaB }],
      });
    });

    it("rejects oversized JSON uploads before reading, clears fileError on manual submit, and tracks task.input_hash updates", async () => {
      const user = userEvent.setup();
      const fetchMock = vi.fn(async () =>
        jsonResponse({ ok: true, task: { ...taskWithInputHash, status: "awaiting_human" } }),
      );
      vi.stubGlobal("fetch", fetchMock);
      const onSaved = vi.fn().mockResolvedValue(undefined);

      const { rerender } = render(
        <TaskCard
          task={taskWithInputHash}
          approvalMessage="CLI"
          t={tEn}
          onSaved={onSaved}
        />,
      );

      await user.click(screen.getByText(tEn("importResult"), { selector: "summary" }));
      const hashInput = screen.getByLabelText(new RegExp(`^${tEn("inputHash")}`));
      expect(hashInput).toHaveValue(shaB);

      // Task update with new input_hash updates unedited inputHash cleanly
      const shaC = "c".repeat(64);
      rerender(
        <TaskCard
          task={{ ...taskWithInputHash, input_hash: shaC }}
          approvalMessage="CLI"
          t={tEn}
          onSaved={onSaved}
        />,
      );
      expect(hashInput).toHaveValue(shaC);

      // Oversized file (>2 MB) fails immediately without reading text()
      const fileInput = screen.getByLabelText(tEn("importJsonFile")) as HTMLInputElement;
      const bigFile = new File(["{}"], "huge.json", { type: "application/json" });
      Object.defineProperty(bigFile, "size", { value: 2 * 1024 * 1024 + 1 });
      const textSpy = vi.fn(async () => "{}");
      Object.defineProperty(bigFile, "text", { value: textSpy });
      fireEvent.change(fileInput, { target: { files: [bigFile] } });
      expect(await screen.findByRole("alert")).toHaveTextContent(tEn("importJsonInvalid"));
      expect(textSpy).not.toHaveBeenCalled();

      // Manual submit clears fileError and preserves manually edited inputHash across task re-renders
      await user.clear(hashInput);
      await user.type(hashInput, sha);
      rerender(
        <TaskCard
          task={{ ...taskWithInputHash, input_hash: "d".repeat(64) }}
          approvalMessage="CLI"
          t={tEn}
          onSaved={onSaved}
        />,
      );
      expect(hashInput).toHaveValue(sha);

      await user.type(screen.getByLabelText(new RegExp(`^${tEn("prose")}`)), "Manual prose.");
      await user.click(screen.getByRole("button", { name: tEn("importAction") }));
      await waitFor(() => expect(onSaved).toHaveBeenCalledWith(tEn("resultImported")));
      expect(screen.queryByRole("alert")).toBeNull();
    });

    it("keeps existing form fields and inputHash tracking untouched when JSON upload has valid prose but invalid artifacts", async () => {
      const user = userEvent.setup();
      const onSaved = vi.fn().mockResolvedValue(undefined);
      const { rerender } = render(
        <TaskCard
          task={taskWithInputHash}
          approvalMessage="CLI"
          t={tEn}
          onSaved={onSaved}
        />,
      );

      await user.click(screen.getByText(tEn("importResult"), { selector: "summary" }));
      const hashInput = screen.getByLabelText(new RegExp(`^${tEn("inputHash")}`));
      const proseInput = screen.getByLabelText(new RegExp(`^${tEn("prose")}`));
      const statusInput = screen.getByLabelText(new RegExp(`^${tEn("outputStatus")}`));
      const artifactsInput = screen.getByLabelText(tEn("outputArtifacts"));

      await user.type(proseInput, "Existing prose.");
      await user.selectOptions(statusInput, "failed");
      await user.type(artifactsInput, `existing/out.md | ${sha}`);

      const invalidArtifactsPayload = {
        input_hash: shaB,
        prose: "Should NOT overwrite prose",
        status: "completed",
        artifacts: [{ path: 123, sha256: "bad" }],
      };
      const fileInput = screen.getByLabelText(tEn("importJsonFile")) as HTMLInputElement;
      const mixedFile = new File([JSON.stringify(invalidArtifactsPayload)], "mixed-invalid.json", {
        type: "application/json",
      });
      fireEvent.change(fileInput, { target: { files: [mixedFile] } });

      expect(await screen.findByRole("alert")).toHaveTextContent(tEn("importJsonInvalid"));
      expect(hashInput).toHaveValue(shaB);
      expect(proseInput).toHaveValue("Existing prose.");
      expect(statusInput).toHaveValue("failed");
      expect(artifactsInput).toHaveValue(`existing/out.md | ${sha}`);

      // Verify rejected upload did not mark inputHashEditedRef as dirty
      const shaF = "f".repeat(64);
      rerender(
        <TaskCard
          task={{ ...taskWithInputHash, input_hash: shaF }}
          approvalMessage="CLI"
          t={tEn}
          onSaved={onSaved}
        />,
      );
      expect(hashInput).toHaveValue(shaF);
    });
  });

  describe("5. Delivery ZIP preview & readiness revision reset", () => {
    it("resets readiness state when projectRevision changes", async () => {
      const user = userEvent.setup();
      const fetchMock = vi.fn(async () =>
        jsonResponse({
          ok: true,
          project_id: "p1",
          verdict: "ready",
          blocking_count: 0,
          warning_count: 0,
          waived_count: 0,
          snapshot_fingerprint: "snap-1",
          checks: [],
          waivers: [],
          publication_authorized: false,
          semantic_acceptance: "not_performed",
        }),
      );
      vi.stubGlobal("fetch", fetchMock);

      const { rerender } = render(
        <SubmissionReadinessPanel projectId="p1" projectRevision="rev-1" t={tEn} />,
      );
      await user.click(screen.getByRole("button", { name: tEn("loadSubmissionReadiness") }));
      expect(await screen.findByText(tEn("readinessVerdictReady"))).toBeVisible();

      rerender(<SubmissionReadinessPanel projectId="p1" projectRevision="rev-2" t={tEn} />);
      expect(screen.getByText(tEn("readinessIdlePrompt"))).toBeVisible();
      expect(screen.queryByText(tEn("readinessVerdictReady"))).toBeNull();
    });

    it("renders ZIP entries from receipt.entries and fetches /preview when omitted", async () => {
      const user = userEvent.setup();
      const actionWithEntries: DeliveryAction = {
        id: "act-entries",
        kind: "delivery_bundle",
        status: "completed",
        action_hash: sha,
        packet: {},
        receipt: {
          path: "deliveries/bundle.zip",
          sha256: sha,
          verified_at: "2026-12-13T00:00:00Z",
          entries: [
            { name: "manifest.json", size: 512 },
            { name: "proposals/literature-matrix.md", size: 2048 },
          ],
        },
      };

      const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith("/actions/act-fetch/preview")) {
          return jsonResponse({
            ok: true,
            action_id: "act-fetch",
            entries: [{ name: "manuscript.md", size: 4096 }],
            total_entries: 1,
          });
        }
        return jsonResponse({ ok: true });
      });
      vi.stubGlobal("fetch", fetchMock);

      const { unmount } = render(
        <DeliveryCard
          projectId="p1"
          action={actionWithEntries}
          t={tEn}
          onSaved={vi.fn()}
        />,
      );
      await user.click(screen.getByText(tEn("deliveryZipContents"), { selector: "summary" }));
      expect(screen.getByText("manifest.json")).toBeVisible();
      expect(screen.getByText("(512 B)")).toBeVisible();
      expect(screen.getByText("proposals/literature-matrix.md")).toBeVisible();
      expect(screen.getByText("(2.0 KB)")).toBeVisible();
      expect(fetchMock).not.toHaveBeenCalled();
      unmount();

      const actionNeedsFetch: DeliveryAction = {
        id: "act-fetch",
        kind: "delivery_bundle",
        status: "completed",
        action_hash: sha,
        packet: {},
        receipt: {
          path: "deliveries/bundle2.zip",
          sha256: shaB,
          verified_at: "2026-12-13T00:00:00Z",
        },
      };
      render(
        <DeliveryCard
          projectId="p1"
          action={actionNeedsFetch}
          t={tEn}
          onSaved={vi.fn()}
        />,
      );
      await user.click(screen.getByText(tEn("deliveryZipContents"), { selector: "summary" }));
      expect(await screen.findByText("manuscript.md")).toBeVisible();
      expect(screen.getByText("(4.0 KB)")).toBeVisible();
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/v1/projects/p1/actions/act-fetch/preview",
        expect.anything(),
      );
    });

    it("renders ZIP truncation notice when total_entries exceeds displayed entries", async () => {
      const user = userEvent.setup();
      const truncatedAction: DeliveryAction = {
        id: "act-trunc",
        kind: "delivery_bundle",
        status: "completed",
        action_hash: sha,
        packet: {},
        receipt: {
          path: "deliveries/large.zip",
          sha256: sha,
          verified_at: "2026-12-13T00:00:00Z",
          entries: Array.from({ length: 200 }, (_, i) => ({
            name: `candidates/f_${String(i).padStart(3, "0")}.txt`,
            size: 16,
          })),
          total_entries: 205,
        },
      };
      render(
        <DeliveryCard
          projectId="p1"
          action={truncatedAction}
          t={tEn}
          onSaved={vi.fn()}
        />,
      );
      await user.click(screen.getByText(tEn("deliveryZipContents"), { selector: "summary" }));
      expect(screen.getByText(`${tEn("deliveryPreviewTruncated")} (200 / 205)`)).toBeVisible();
    });
  });
});
