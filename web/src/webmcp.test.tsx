import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AgentConnectCard, buildMcpClientConfigSnippet } from "./AgentConnectCard";
import { translator } from "./i18n";
import { ApiError, api } from "./api";
import type { ProjectDetail } from "./types";
import {
  buildWebMcpTools,
  detectWebMcpAvailability,
  useWebMcpBridge,
  type WebMcpBindings,
  type WebMcpFilterRequest,
  type WebMcpToolDefinition,
} from "./webmcp";

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return {
    ...actual,
    api: vi.fn(async () => ({ ok: true, count: 1, revision: "rev-next" })),
  };
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  delete (navigator as { modelContext?: unknown }).modelContext;
  delete (document as { modelContext?: unknown }).modelContext;
});

function sampleDetail(): ProjectDetail {
  return {
    ok: true,
    revision: "rev-initial",
    project: {
      id: "basin-study",
      title: "Basin Hydrological Resilience",
      archetype: "empirical",
      goal: "Synthesize catchment management evidence",
    },
    artifacts: [],
    tasks: [],
    actions: [],
    manuscript: null,
    workflow: null,
    warnings: [],
    records: [
      {
        id: "src-1",
        kind: "source",
        data: {
          title: "Streamflow Memory Across Drought Regimes",
          authors: ["Alice Chen"],
          year: 2024,
          venue: "Journal of Hydrology",
          category: "Hydrology",
          reading_scope: "full-text",
          doi: "10.1000/hydro-1",
          locator: "https://example.org/p1",
          summary: "Catchment storage controls multi-year drought recovery.",
        },
      },
      {
        id: "src-2",
        kind: "source",
        data: {
          title: "Urban Runoff Modeling",
          authors: ["Bob Lin"],
          year: 2023,
          category: "",
          sub_category: "Legacy Hydrology",
          reading_scope: "abstract-only",
          locator: "C:\\Users\\wenyu\\private\\paper.pdf",
        },
      },
      {
        id: "scr-1",
        kind: "screening",
        data: {
          source_id: "src-1",
          decision: "include",
          rationale: "Directly addresses drought recovery",
        },
      },
      {
        id: "claim-1",
        kind: "claim",
        data: { text: "Baseflow memory delays meteorological drought termination." },
      },
    ],
  };
}

function makeBindings(overrides: Partial<WebMcpBindings> = {}): WebMcpBindings {
  return {
    detail: sampleDetail(),
    page: "overview",
    selectedSourceId: "src-1",
    navigate: vi.fn(),
    onFilterLiteratureUi: vi.fn(),
    onSelectPaper: vi.fn(),
    onMutated: vi.fn(async () => undefined),
    ...overrides,
  };
}

describe("WebMCP bridge & tools", () => {
  it("gracefully becomes a zero-cost no-op when modelContext is absent", () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");
    const getItemSpy = vi.spyOn(Storage.prototype, "getItem");

    expect(detectWebMcpAvailability()).toEqual({
      available: false,
      mode: "unavailable",
      api: null,
    });

    function Harness() {
      useWebMcpBridge(makeBindings());
      return <div>no-op</div>;
    }
    const { unmount } = render(<Harness />);
    unmount();

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(setItemSpy).not.toHaveBeenCalled();
    expect(getItemSpy).not.toHaveBeenCalled();
  });

  it("excludes human-approval tools and supports document.modelContext + StrictMode cleanup", () => {
    const registered: WebMcpToolDefinition[] = [];
    const signals: AbortSignal[] = [];
    const registerTool = vi.fn((tool: WebMcpToolDefinition, opts?: { signal?: AbortSignal }) => {
      registered.push(tool);
      if (opts?.signal) signals.push(opts.signal);
    });
    const unregisterTool = vi.fn();
    (document as { modelContext?: unknown }).modelContext = {
      registerTool,
      unregisterTool,
    };

    function Harness() {
      useWebMcpBridge(makeBindings());
      return <div>active</div>;
    }
    const { unmount } = render(
      <StrictMode>
        <Harness />
      </StrictMode>,
    );

    const names = buildWebMcpTools(() => makeBindings()).map((t) => t.name);
    expect(names).toEqual([
      "research_hub_get_overview",
      "research_hub_list_literature",
      "research_hub_get_evidence_flow",
      "research_hub_export_bibliography",
      "research_hub_filter_literature_ui",
      "research_hub_select_paper",
      "research_hub_curate_papers",
      "research_hub_screen_papers",
    ]);
    for (const n of names) {
      expect(n).not.toMatch(/decide|approve|publish/i);
    }

    expect(registerTool).toHaveBeenCalled();
    unmount();
    expect(unregisterTool).toHaveBeenCalled();
    expect(signals.every((s) => s.aborted)).toBe(true);
  });

  it("supports provideContext / clearContext fallback lifecycle", () => {
    const provideContext = vi.fn();
    const clearContext = vi.fn();
    (navigator as { modelContext?: unknown }).modelContext = {
      provideContext,
      clearContext,
    };

    function Harness() {
      useWebMcpBridge(makeBindings());
      return null;
    }
    const { unmount } = render(<Harness />);
    expect(provideContext).toHaveBeenCalledTimes(1);
    expect(provideContext.mock.calls[0][0].tools).toHaveLength(8);
    unmount();
    expect(clearContext).toHaveBeenCalledTimes(1);
  });

  it("executes all 8 tools with MCP text+structuredContent, local-path redaction, and 409 recovery", async () => {
    const bindings = makeBindings();
    const registeredTools = new Map<string, WebMcpToolDefinition>();
    (document as { modelContext?: unknown }).modelContext = {
      registerTool: (tool: WebMcpToolDefinition) => {
        registeredTools.set(tool.name, tool);
      },
      unregisterTool: (name: string) => {
        registeredTools.delete(name);
      },
    };

    function Harness() {
      useWebMcpBridge(bindings);
      return null;
    }
    const { unmount } = render(<Harness />);

    async function callRegistered<T = Record<string, unknown>>(
      name: string,
      args: Record<string, unknown> = {},
    ): Promise<T> {
      const def = registeredTools.get(name)!;
      const res = await def.execute(args);
      expect(res.content[0].type).toBe("text");
      expect(() => JSON.parse(res.content[0].text)).not.toThrow();
      return res.structuredContent as T;
    }

    // 1. Overview
    const overview = await callRegistered("research_hub_get_overview");
    expect(overview.ok).toBe(true);
    expect(overview.revision).toBe("rev-initial");

    // 2. List literature (filtered + local-path locator redaction)
    const listedAll = await callRegistered<{
      ok: boolean;
      untrusted_content_hint: boolean;
      items: Array<{ id: string; locator: string; has_local_locator: boolean; category: string }>;
    }>("research_hub_list_literature", { organization: "all" });
    expect(listedAll.ok).toBe(true);
    expect(listedAll.untrusted_content_hint).toBe(true);
    const localPaper = listedAll.items.find((i) => i.id === "src-2")!;
    expect(localPaper.locator).toBe("");
    expect(localPaper.has_local_locator).toBe(true);
    expect(localPaper.category).toBe("Legacy Hydrology");
    expect(JSON.stringify(listedAll)).not.toContain("C:\\Users\\wenyu");

    const listedLegacy = await callRegistered<{ ok: boolean; items: Array<{ id: string }> }>(
      "research_hub_list_literature",
      { category: "Legacy Hydrology" },
    );
    expect(listedLegacy.items.map((i) => i.id)).toEqual(["src-2"]);

    // 3. Evidence flow
    const flow = await callRegistered<{
      ok: boolean;
      funnel: { total: number; included: number; full_text: number; claims: number };
    }>("research_hub_get_evidence_flow");
    expect(flow.ok).toBe(true);
    expect(flow.funnel.total).toBe(2);
    expect(flow.funnel.included).toBe(1);
    expect(flow.funnel.full_text).toBe(1);
    expect(flow.funnel.claims).toBe(1);

    // 4. Bibliography export
    const bib = await callRegistered<{
      ok: boolean;
      untrusted_content_hint: boolean;
      count: number;
      content: string;
    }>("research_hub_export_bibliography", { format: "bibtex", scope: "included" });
    expect(bib.ok).toBe(true);
    expect(bib.untrusted_content_hint).toBe(true);
    expect(bib.count).toBe(1);
    expect(bib.content).toContain("Streamflow Memory");

    // Selected scope with null selection must fail closed (never export full cohort)
    const nullBindings = makeBindings({ selectedSourceId: null });
    const nullTools = new Map(buildWebMcpTools(() => nullBindings).map((t) => [t.name, t]));
    const noSelRes = await nullTools
      .get("research_hub_export_bibliography")!
      .execute({ format: "bibtex", scope: "selected" });
    expect(noSelRes.structuredContent.ok).toBe(false);
    expect(noSelRes.structuredContent.code).toBe("no_selection");

    // 5. Filter UI
    const filterRes = await callRegistered<{ ok: boolean; applied: WebMcpFilterRequest }>(
      "research_hub_filter_literature_ui",
      { mode: "matrix", category: "Hydrology", scope: "full", organization: "included" },
    );
    expect(filterRes.ok).toBe(true);
    expect(bindings.onFilterLiteratureUi).toHaveBeenCalledWith({
      mode: "matrix",
      category: "Hydrology",
      year: "",
      scope: "full",
      organization: "included",
    });

    // 6. Select paper (valid + missing)
    const selGood = await callRegistered<{ ok: boolean }>("research_hub_select_paper", {
      source_id: "src-2",
    });
    expect(selGood.ok).toBe(true);
    expect(bindings.onSelectPaper).toHaveBeenCalledWith("src-2", false);
    const selBad = await callRegistered<{ ok: boolean; code: string }>(
      "research_hub_select_paper",
      { source_id: "missing" },
    );
    expect(selBad.ok).toBe(false);
    expect(selBad.code).toBe("not_found");

    // 7. Curate batch validation + API call + structured 409 handling
    const overLimit = Array.from({ length: 21 }, (_, idx) => ({ source_id: `s-${idx}` }));
    const tooMany = await callRegistered<{ ok: boolean; code: string }>(
      "research_hub_curate_papers",
      { items: overLimit },
    );
    expect(tooMany.ok).toBe(false);
    expect(tooMany.code).toBe("invalid_request");

    const curateOk = await callRegistered<{ ok: boolean; revision: string }>(
      "research_hub_curate_papers",
      { items: [{ source_id: "src-2", category: "Urban Water", relevance: "medium" }] },
    );
    expect(curateOk.ok).toBe(true);
    expect(vi.mocked(api)).toHaveBeenCalledWith("/projects/basin-study/curate-batch", {
      items: [{ source_id: "src-2", category: "Urban Water", relevance: "medium" }],
      expected_revision: "rev-initial",
    });

    // Simulate HTTP 409 conflict returned cleanly as structured error (not uncaught throw)
    vi.mocked(api).mockRejectedValueOnce(new ApiError("Revision mismatch", "revision_conflict", 409));
    const curateConflict = await callRegistered<{ ok: boolean; code: string; status: number }>(
      "research_hub_curate_papers",
      { items: [{ source_id: "src-2", category: "Conflict" }] },
    );
    expect(curateConflict.ok).toBe(false);
    expect(curateConflict.code).toBe("revision_conflict");
    expect(curateConflict.status).toBe(409);

    // 8. Screen batch rationale guard + API call
    const missingRationale = await callRegistered<{ ok: boolean; code: string }>(
      "research_hub_screen_papers",
      { items: [{ source_id: "src-2", decision: "exclude", rationale: "   " }] },
    );
    expect(missingRationale.ok).toBe(false);

    const screenOk = await callRegistered<{ ok: boolean }>("research_hub_screen_papers", {
      items: [{ source_id: "src-2", decision: "exclude", rationale: "Urban scope outside basin criteria" }],
    });
    expect(screenOk.ok).toBe(true);
    expect(vi.mocked(api)).toHaveBeenCalledWith("/projects/basin-study/screen-batch", {
      items: [{ source_id: "src-2", decision: "exclude", rationale: "Urban scope outside basin criteria" }],
      expected_revision: "rev-initial",
    });

    unmount();
  });
});

describe("AgentConnectCard", () => {
  it("shows live registered count when bridge succeeds, reports failure honestly when rejected, and handles clipboard", async () => {
    const failingContext = {
      registerTool: vi.fn(() => {
        throw new Error("blocked by policy");
      }),
    };
    (navigator as { modelContext?: unknown }).modelContext = failingContext;
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");
    const getItemSpy = vi.spyOn(Storage.prototype, "getItem");
    const t = translator("en");

    function FailingHarness() {
      useWebMcpBridge(makeBindings());
      return <AgentConnectCard locale="en" t={t} />;
    }
    const first = render(<FailingHarness />);
    expect(screen.getByText(t("agentConnectWebMcpFailed"))).toBeInTheDocument();
    first.unmount();

    (navigator as { modelContext?: unknown }).modelContext = { registerTool: vi.fn() };
    function SucceedingHarness() {
      useWebMcpBridge(makeBindings());
      return <AgentConnectCard locale="en" t={t} />;
    }
    render(<SucceedingHarness />);
    expect(screen.getByText(`${t("agentConnectWebMcpLive")} · 8`)).toBeInTheDocument();

    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("denied"));
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    expect(setItemSpy).not.toHaveBeenCalled();
    expect(getItemSpy).not.toHaveBeenCalled();
    expect(screen.getByText(buildMcpClientConfigSnippet().trim(), { collapseWhitespace: false })).toBeInTheDocument();

    const copyBtn = screen.getByRole("button", { name: t("agentConnectCopy") });
    await userEvent.click(copyBtn);
    expect(await screen.findByText(t("agentConnectCopied"))).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: t("agentConnectCopy") }));
    expect(await screen.findByText(t("agentConnectCopyFailed"))).toBeInTheDocument();
  });

  it("shows standby WebMCP status in zh-TW without Simplified Chinese", () => {
    const t = translator("zh-TW");
    render(<AgentConnectCard locale="zh-TW" t={t} compact />);
    expect(screen.getByText(t("agentConnectWebMcpStandby"))).toBeInTheDocument();
    expect(screen.getByText(t("agentConnectStdioReady"))).toBeInTheDocument();
  });

  it("emits research-hub-mcp config with placeholder or typed/supplied --root argument without touching localStorage", async () => {
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");
    const getItemSpy = vi.spyOn(Storage.prototype, "getItem");

    expect(JSON.parse(buildMcpClientConfigSnippet())).toEqual({
      mcpServers: {
        "research-hub": {
          command: "research-hub-mcp",
          args: ["--root", "/path/to/your/workspace"],
        },
      },
    });
    expect(JSON.parse(buildMcpClientConfigSnippet("  C:\\ws\\study  "))).toEqual({
      mcpServers: {
        "research-hub": {
          command: "research-hub-mcp",
          args: ["--root", "C:\\ws\\study"],
        },
      },
    });

    const t = translator("en");
    const { rerender } = render(<AgentConnectCard locale="en" t={t} />);
    expect(
      screen.getByText(buildMcpClientConfigSnippet().trim(), { collapseWhitespace: false }),
    ).toBeInTheDocument();
    expect(screen.getByText(t("agentConnectRootHint"))).toBeInTheDocument();

    const rootInput = screen.getByLabelText(t("agentConnectRootLabel"));
    await userEvent.type(rootInput, "D:\\research\\basin");
    expect(
      screen.getByText(buildMcpClientConfigSnippet("D:\\research\\basin").trim(), {
        collapseWhitespace: false,
      }),
    ).toBeInTheDocument();
    expect(screen.queryByText(t("agentConnectRootHint"))).not.toBeInTheDocument();

    rerender(<AgentConnectCard locale="en" t={t} workspaceRoot={"C:\\ws\\study"} />);
    expect(
      screen.getByText(buildMcpClientConfigSnippet("C:\\ws\\study").trim(), {
        collapseWhitespace: false,
      }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText(t("agentConnectRootLabel"))).not.toBeInTheDocument();
    expect(setItemSpy).not.toHaveBeenCalled();
    expect(getItemSpy).not.toHaveBeenCalled();
  });
});
