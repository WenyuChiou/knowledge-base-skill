import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
import { Readiness } from "./Pages";
import { projectWarningLabel, statusLabel, translator } from "./i18n";
import type { ProjectDetail, Workspace } from "./types";

const writingWarning =
  "Bind the public writing adapter to initialize manuscript authority; no manuscript checks have passed yet.";
const translatedWarning =
  "請連結公開寫作介接器，建立稿件的正式狀態來源；目前尚無任何稿件檢查通過。";
const unknownWarning =
  "Manuscript authority needs review: adapter fingerprint changed";
const detail: ProjectDetail = {
  ok: true,
  project: {
    id: "localization",
    title: "Localization fixture",
    archetype: "empirical",
    goal: "UI presentation only.",
  },
  records: [],
  artifacts: [],
  tasks: [],
  actions: [],
  manuscript: null,
  workflow: null,
  warnings: [
    writingWarning,
    unknownWarning,
    `${writingWarning} Diagnostic detail.`,
  ],
};
const workspace: Workspace = {
  ok: true,
  projects: [detail.project],
  capabilities: {
    codex: {
      status: "unavailable",
      message: "Synthetic capability timeout; no live execution verified.",
    },
    writing: {
      status: "unavailable",
      message: "Synthetic adapter check failed: fingerprint differs.",
    },
    approval: {
      status: "unavailable",
      message: "Synthetic approval session absent.",
    },
  },
  protection_scope: "Synthetic scope; no data or connectors.",
};
const response = (value: unknown) => new Response(JSON.stringify(value));
afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("localized readiness and writing-authority warning", () => {
  it("keeps unrelated warnings visible and moves only the writing warning on literature", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", vi.fn(async (url: string) => response(url.endsWith("/workspace") ? workspace : detail)));
    window.history.replaceState({}, "", "#literature");
    render(<App />);
    const summary = await screen.findByText("Writing setup");
    expect(screen.getByText(unknownWarning)).toBeVisible();
    expect(screen.getByText(`${writingWarning} Diagnostic detail.`)).toBeVisible();
    expect(screen.getByText(writingWarning, { exact: true })).not.toBeVisible();
    await user.click(summary);
    expect(screen.getByText(writingWarning, { exact: true })).toBeVisible();
    const sidebar = screen.getByText("EN", { selector: "button" }).closest("aside");
    await user.click(within(sidebar!).getByRole("button", { name: "繁" }));
    expect(screen.getByText(translatedWarning, { exact: true })).toBeVisible();
    expect(screen.getByText(unknownWarning)).toBeVisible();
    await user.click(within(sidebar!).getByRole("link", { name: "研究總覽" }));
    expect(screen.getByText("寫作設定")).toBeInTheDocument();
    expect(screen.getByText("寫作設定").closest(".notice.warnings")).toBeNull();
    expect(screen.getByText(unknownWarning)).toBeVisible();
    await user.click(within(sidebar!).getByRole("link", { name: "論文" }));
    expect(screen.getByText(translatedWarning, { exact: true })).toBeVisible();
    expect(screen.queryByText("寫作設定")).not.toBeInTheDocument();
  });
  it("translates all three unavailable summaries without changing their diagnostic messages", () => {
    render(<Readiness workspace={workspace} t={translator("zh-TW")} />);
    expect(
      screen.getAllByText("目前無法使用", { selector: ".capability-status" }),
    ).toHaveLength(3);
    expect(screen.queryByText("unavailable")).not.toBeInTheDocument();
    [
      workspace.capabilities.codex,
      workspace.capabilities.writing,
      workspace.capabilities.approval,
    ].forEach((capability) => {
      expect(screen.getByText(capability.message)).toBeInTheDocument();
      expect(capability.status).toBe("unavailable");
    });
  });

  it("preserves English status strings, unknown statuses, and task acceptance semantics", () => {
    const en = translator("en");
    const zh = translator("zh-TW");
    expect(statusLabel("unavailable", en)).toBe("unavailable");
    expect(statusLabel("available", en)).toBe("available");
    expect(statusLabel("available", zh)).toBe("可使用");
    expect(statusLabel("future_capability_status", zh)).toBe(
      "future_capability_status",
    );
    expect(statusLabel("completed", en)).toBe("Accepted by human");
    expect(statusLabel("completed", zh)).toBe("人工已接受");
  });

  it("translates only the exact known warning on locale switches, retaining unknown diagnostic details", async () => {
    const user = userEvent.setup();
    const original = JSON.stringify({ workspace, detail });
    const fetch = vi.fn(async (url: string) =>
      response(url.endsWith("/workspace") ? workspace : detail),
    );
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    await screen.findByText(writingWarning, { exact: true });
    // Both capability lists now mount when their page is first visited.
    await user.click(screen.getByRole("link", {name: "Overview"}));
    await user.click(screen.getByRole("link", {name: /^Review & delivery/}));
    const sidebar = screen
      .getByText("EN", { selector: "button" })
      .closest("aside");
    const languages = within(
      within(sidebar!).getByRole("group", { name: "Interface language" }),
    );
    await user.click(languages.getByRole("button", { name: "繁" }));
    expect(
      screen.getByText(translatedWarning, { exact: true }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(writingWarning, { exact: true }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(unknownWarning, { exact: true }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(`${writingWarning} Diagnostic detail.`, { exact: true }),
    ).toBeInTheDocument();
    expect(
      screen.getAllByText("目前無法使用", { selector: ".capability-status" }),
    ).toHaveLength(6);
    await user.click(languages.getByRole("button", { name: "EN" }));
    expect(
      screen.getByText(writingWarning, { exact: true }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(translatedWarning, { exact: true }),
    ).not.toBeInTheDocument();
    expect(
      screen.getAllByText("unavailable", { selector: ".capability-status" }),
    ).toHaveLength(6);
    expect(JSON.stringify({ workspace, detail })).toBe(original);
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("persists chosen language across reload without writing localStorage on initial default render", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", vi.fn(async (url: string) => response(url.endsWith("/workspace") ? workspace : detail)));
    const { unmount } = render(<App />);
    await screen.findByText(writingWarning, { exact: true });
    expect(window.localStorage.length).toBe(0);
    const sidebar = screen.getByText("EN", { selector: "button" }).closest("aside")!;
    await user.click(within(sidebar).getByRole("button", { name: "繁" }));
    expect(window.localStorage.getItem("research-hub:locale")).toBe("zh-TW");
    unmount();

    render(<App />);
    expect(await screen.findByText(translatedWarning, { exact: true })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "研究總覽" })).toBeVisible();
  });

  it("switches to Simplified Chinese via 简, persists zh-CN, updates documentElement.lang, and survives reload", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", vi.fn(async (url: string) => response(url.endsWith("/workspace") ? workspace : detail)));
    const { unmount } = render(<App />);
    await screen.findByText(writingWarning, { exact: true });
    expect(window.localStorage.length).toBe(0);
    const sidebar = screen.getByText("EN", { selector: "button" }).closest("aside")!;
    const zhCnBtn = within(sidebar).getByRole("button", { name: "简" });
    await user.click(zhCnBtn);
    expect(window.localStorage.getItem("research-hub:locale")).toBe("zh-CN");
    expect(document.documentElement.lang).toBe("zh-CN");
    expect(zhCnBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("link", { name: "研究总览" })).toBeVisible();
    unmount();

    render(<App />);
    expect(await screen.findByRole("link", { name: "研究总览" })).toBeVisible();
    expect(document.documentElement.lang).toBe("zh-CN");
  });

  it("supports 1-click sample project loading and optional auto-generated project ID on empty workspace", async () => {
    const user = userEvent.setup();
    const emptyWorkspace: Workspace = { ...workspace, projects: [] };
    const demoProject = { id: "review-demo", title: "DEMO: floating-point reading", archetype: "review" as const, goal: "Demo" };
    let created = false;
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/workspace/demo") && init?.method === "POST") {
        created = true;
        return response({ ok: true, projects: [demoProject] });
      }
      if (url.endsWith("/workspace")) {
        return response(created ? { ...workspace, projects: [demoProject] } : emptyWorkspace);
      }
      return response({ ...detail, project: demoProject });
    });
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    const idInput = await screen.findByLabelText(/Project ID/i);
    expect(idInput).not.toBeRequired();
    expect(() => new RegExp(idInput.getAttribute("pattern")!, "v")).not.toThrow();

    await user.click(screen.getByRole("button", { name: "Load sample project" }));
    expect(await screen.findByRole("option", { name: "DEMO: floating-point reading" })).toBeInTheDocument();
  });
});

it("localizes the precise stale count without dropping unexpected diagnostics", () => {
  const warning = "Downstream items need review: 3 affected item(s) require re-check.";
  expect(projectWarningLabel(warning, translator("zh-TW"))).toBe("請重新核對受影響的 3 個項目。");
  expect(projectWarningLabel(warning + " More.", translator("zh-TW"))).toBe(warning + " More.");
});
