import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "./App";
import { exportSvgElement } from "./chartHelpers";
import {
  buildYearBrickColumns,
  flattenBrickRecords,
  YearCategoryBrickChart,
} from "./YearCategoryBrickChart";
import { computeResearchSankey, ResearchFlowSankey } from "./ResearchFlowSankey";
import {
  PrismaFlowDiagram,
  SmartVisualStudio,
  TopicLandscapeChart,
} from "./SmartSynthesisCharts";
import type { ProjectDetail, ResearchRecord, Workspace } from "./types";

function makeSource(
  id: string,
  title: string,
  opts: {
    year?: string;
    category?: string;
    scope?: string;
    kind?: "source" | "library-note";
  } = {},
): ResearchRecord {
  return {
    id,
    kind: opts.kind ?? "source",
    data: {
      title,
      authors: ["Alex Researcher"],
      year: opts.year ?? "",
      category: opts.category ?? "",
      reading_scope: opts.scope ?? "abstract",
      summary: `Summary for ${title}`,
    },
  };
}

function makeScreening(
  id: string,
  sourceId: string,
  decision: "include" | "exclude",
  rationale = "Meets criteria",
): ResearchRecord {
  return {
    id,
    kind: "screening",
    data: { source_id: sourceId, decision, rationale },
  };
}

describe("YearCategoryBrickChart & computeResearchSankey", () => {
  it("orders numeric years chronologically, flags >3yr gaps, and places undated last", () => {
    const records = [
      makeSource("s-nd", "Undated Paper", { year: "", category: "llm" }),
      makeSource("s-2025", "Future Synthesis", { year: "2025", category: "human", scope: "full-text" }),
      makeSource("s-2019", "Early Foundation", { year: "2019", category: "llm", scope: "full-text" }),
    ];
    const screenings = [makeScreening("scr-1", "s-2025", "include")];

    const built = buildYearBrickColumns(records, screenings, "category", { locale: "en" });
    expect(built.columns.map((c) => c.label)).toEqual(["2019", "2025", "n.d."]);
    expect(built.columns[1].gapBeforeYears).toBe(5);
    expect(built.columns[2].isUndated).toBe(true);

    // Exact delta = 3 produces 0 gap marker; scope & screening modes work
    const gapBoundary = buildYearBrickColumns(
      [
        makeSource("a", "2020", { year: "2020", scope: "full-text" }),
        makeSource("b", "2023", { year: "2023", scope: "abstract" }),
      ],
      [],
      "scope",
      { locale: "en" },
    );
    expect(gapBoundary.columns[1].gapBeforeYears).toBe(0);
    expect(gapBoundary.legend.map((l) => l.key)).toEqual(["full", "abstract"]);

    const flat = flattenBrickRecords(built.columns);
    expect(flat.map((r) => r.id)).toEqual(["s-2019", "s-2025", "s-nd"]);
  });

  it("supports legend dimming, 2D arrow navigation, and brick selection clicks", () => {
    const onSelectRecord = vi.fn();
    const records = [
      makeSource("s-1", "Paper 2019", { year: "2019", category: "llm", scope: "full-text" }),
      makeSource("s-2", "Paper 2024 A", { year: "2024", category: "human", scope: "full-text" }),
      makeSource("s-3", "Paper 2024 B", { year: "2024", category: "llm", scope: "abstract" }),
    ];
    const { container } = render(
      <YearCategoryBrickChart
        records={records}
        screenings={[]}
        locale="en"
        onSelectRecord={onSelectRecord}
      />,
    );

    expect(screen.getByRole("region", { name: "2019" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "2024" })).toBeInTheDocument();

    const legendGroup = screen.getByRole("group", { name: "Series legend" });
    const llmLegendBtn = legendGroup.querySelector("button");
    expect(llmLegendBtn).not.toBeNull();
    fireEvent.click(llmLegendBtn!);
    const bricks = container.querySelectorAll("button.brick-cell");
    expect(bricks.length).toBe(3);
    const dimmed = container.querySelectorAll("button.brick-cell.is-dimmed");
    expect(dimmed.length).toBe(1);

    const firstBrick = bricks[0] as HTMLButtonElement;
    firstBrick.focus();
    fireEvent.keyDown(firstBrick, { key: "ArrowRight" });
    expect(document.activeElement).not.toBe(firstBrick);

    fireEvent.click(firstBrick);
    expect(onSelectRecord).toHaveBeenCalledTimes(1);
  });

  it("conserves counts across all 5 Sankey stages and toggles accessible Table view", () => {
    const empty = computeResearchSankey({
      allSources: [],
      screenings: [],
      claims: [],
      outlines: [],
      locale: "en",
    });
    expect(empty.totalCount).toBe(0);
    expect(empty.nodes).toEqual([]);
    expect(empty.links).toEqual([]);

    const allSources = [
      makeSource("s1", "Alpha Study", { year: "2024", category: "llm", scope: "full-text" }),
      makeSource("s2", "Beta Study", { year: "2024", category: "llm", scope: "abstract" }),
      makeSource("s3", "Note Gamma", { year: "2023", category: "human", kind: "library-note" }),
    ];
    const screenings = [
      makeScreening("sc1", "s1", "include", "Core study"),
      makeScreening("sc2", "s2", "exclude", "Out of scope"),
    ];
    const claims: ResearchRecord[] = [
      { id: "c1", kind: "claim", data: { text: "Agents improve recall", source_ids: ["s1"] } },
    ];
    const outlines: ResearchRecord[] = [
      { id: "o1", kind: "outline", data: { section: "Results", claim: "Agents improve recall", evidence: "See [@alpha2024] and Lin24b." } },
    ];
    const stemSources = [
      ...allSources,
      makeSource("s-lin-a", "Short Stem A", { year: "2024", category: "llm" }),
      makeSource("s-lin-b", "Short Stem B", { year: "2024", category: "llm" }),
    ];
    stemSources[0].data.authors = ["Jane Alpha"];
    stemSources[3].data.authors = ["Wei Lin"];
    stemSources[4].data.authors = ["Wei Lin"];

    const graph = computeResearchSankey({ allSources, screenings, claims, outlines, locale: "en" });
    expect(graph.totalCount).toBe(3);
    for (let stage = 0; stage < 5; stage++) {
      const sum = graph.nodes.filter((n) => n.stage === stage).reduce((acc, n) => acc + n.count, 0);
      expect(sum).toBe(3);
    }

    // Complete token matching: [@alpha2024] matches s1 without substring leak across Lin24 vs Lin24b
    const stemGraph = computeResearchSankey({
      allSources: stemSources,
      screenings,
      claims: [],
      outlines: [
        { id: "o2", kind: "outline", data: { section: "Methods", evidence: "Cited [@lin2024shortb] / Lin24b only" } },
      ],
      locale: "en",
    });
    const mappedNode = stemGraph.nodes.find((n) => n.id === "out-mapped");
    expect(mappedNode?.count).toBe(1);

    render(
      <ResearchFlowSankey
        allSources={allSources}
        screenings={screenings}
        claims={claims}
        outlines={outlines}
        locale="en"
      />,
    );
    expect(document.querySelector("svg.sankey-svg")).toHaveAttribute("role", "group");
    fireEvent.click(screen.getByRole("button", { name: "Data table" }));
    expect(screen.getByRole("table")).toBeInTheDocument();
  });

  it("switches SmartVisualStudio tabs cleanly, copies PRISMA Markdown, and flags Topic white-space", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const sources = [
      makeSource("s1", "Topic Gap 1", { year: "2024", category: "hydrology", scope: "abstract" }),
      makeSource("s2", "Topic Gap 2", { year: "2024", category: "hydrology", scope: "abstract" }),
      makeSource("s3", "Full Paper", { year: "2024", category: "llm", scope: "full-text" }),
    ];
    const screenings = [makeScreening("sc3", "s3", "include")];
    const claims: ResearchRecord[] = [
      { id: "c1", kind: "claim", data: { text: "LLM planning works", source_ids: ["s3"] } },
    ];

    render(
      <SmartVisualStudio
        sources={sources}
        allSources={sources}
        screenings={screenings}
        claims={claims}
        outlines={[]}
        locale="en"
        onSelectYear={vi.fn()}
        onSelectScope={vi.fn()}
        onNavigateLiterature={vi.fn()}
        onNavigate={vi.fn()}
      />,
    );

    // Default tab keeps Overview year distribution intact
    expect(screen.getByRole("button", { name: /Year 2024/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Year x Category Bricks/i }));
    expect(screen.getByRole("region", { name: "2024" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Evidence Flow \(Sankey\)/i }));
    await waitFor(() => expect(document.querySelector("svg.sankey-svg")).toHaveAttribute("role", "group"));

    fireEvent.click(screen.getByRole("tab", { name: /PRISMA & Topic Matrix/i }));
    expect(screen.getByText("Evidence gap")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Copy Markdown" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    expect(writeText.mock.calls[0][0]).toContain("PRISMA Screening & Synthesis Flow");

    // Failed clipboard write reports error instead of false confirmation
    writeText.mockRejectedValueOnce(new Error("Permission denied"));
    fireEvent.click(screen.getByRole("button", { name: "Copied!" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Copy failed" })).toBeInTheDocument());

    // Direct standalone component coverage sanity (zh-TW localization + SVG inline export)
    const { unmount } = render(
      <>
        <PrismaFlowDiagram allSources={sources} screenings={screenings} claims={claims} locale="zh-TW" />
        <TopicLandscapeChart allSources={sources} screenings={screenings} claims={claims} locale="zh-TW" />
      </>,
    );
    expect(screen.getAllByText("證據空白區").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("columnheader", { name: "狀態" })).toBeInTheDocument();

    const capturedBlobs: Blob[] = [];
    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn((blob: Blob) => {
      capturedBlobs.push(blob);
      return "blob:test-svg";
    });
    URL.revokeObjectURL = vi.fn();
    try {
      const svgNode = document.querySelector("svg.prisma-svg") as SVGSVGElement | null;
      expect(exportSvgElement(svgNode, "test-export.svg", "PRISMA Title")).toBe(true);
      expect(capturedBlobs.length).toBe(1);
      const xmlText = await capturedBlobs[0].text();
      expect(xmlText).toContain("PRISMA Title");
      expect(xmlText).toContain("fill=");
    } finally {
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
    }
    unmount();
  });
});

describe("App serialized quick-screening queue", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.history.replaceState({}, "", "#overview");
  });

  it("serializes rapid consecutive keyboard screening POSTs instead of dropping the second one", async () => {
    const jsonResp = (payload: unknown) =>
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });

    const project = {
      id: "queue-test",
      title: "Queue Verification Project",
      archetype: "review" as const,
      goal: "Verify quick screening serialization.",
    };
    const workspace: Workspace = {
      ok: true,
      projects: [project],
      protection_scope: "Local workspace boundary",
      capabilities: {
        codex: { status: "available", message: "Ready" },
        writing: { status: "available", message: "Ready" },
        approval: { status: "available", message: "Ready" },
      },
    };
    const detail: ProjectDetail = {
      ok: true,
      project,
      records: [
        makeSource("src-a", "First Paper", { year: "2024", category: "llm" }),
        makeSource("src-b", "Second Paper", { year: "2024", category: "human" }),
      ],
      tasks: [],
      manuscript: null,
      workflow: null,
      artifacts: [],
      warnings: [],
      actions: [],
    };

    const screeningPosts: Array<{ source_id: string; decision: string }> = [];
    let releaseFirstPost: () => void = () => {};
    const firstPostPending = new Promise<void>((resolve) => {
      releaseFirstPost = resolve;
    });

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/workspace")) return jsonResp(workspace);
        if (url.includes("/projects/queue-test/records") && init?.method === "POST") {
          const body = JSON.parse(String(init.body)) as {
            kind: string;
            data: { source_id: string; decision: string; rationale: string };
          };
          screeningPosts.push({ source_id: body.data.source_id, decision: body.data.decision });
          if (screeningPosts.length === 1) {
            await firstPostPending;
          }
          return jsonResp({
            ok: true,
            id: `scr-${screeningPosts.length}`,
            kind: "screening",
            data: body.data,
          });
        }
        if (url.includes("/projects/queue-test")) return jsonResp(detail);
        return jsonResp({ ok: true });
      }),
    );

    render(<App />);
    const litNav = await screen.findByRole("link", { name: /Literature|文獻/ });
    fireEvent.click(litNav);

    const paper1Btn = await screen.findByRole("button", { name: "First Paper" });
    fireEvent.click(paper1Btn);
    await waitFor(() => expect(paper1Btn).toHaveAttribute("aria-pressed", "true"));
    fireEvent.keyDown(document.body, { key: "i" });
    await waitFor(() => expect(screeningPosts.length).toBe(1));

    // Switch immediately while first POST is still pending and press "x" (exclude)
    const paper2Btn = await screen.findByRole("button", { name: "Second Paper" });
    fireEvent.click(paper2Btn);
    await waitFor(() => expect(paper2Btn).toHaveAttribute("aria-pressed", "true"));
    fireEvent.keyDown(document.body, { key: "x" });

    // Release the first POST so queued second POST executes cleanly in order
    releaseFirstPost();

    await waitFor(() => expect(screeningPosts.length).toBe(2));
    expect(screeningPosts).toEqual([
      { source_id: "src-a", decision: "include" },
      { source_id: "src-b", decision: "exclude" },
    ]);
  });
});
