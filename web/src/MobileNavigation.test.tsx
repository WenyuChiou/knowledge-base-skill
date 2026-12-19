import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { translator } from "./i18n";

const t = translator("en");
const off = { status: "unavailable", message: "off" };
const project = {
  id: "demo",
  title: "Reading study",
  archetype: "review",
  goal: "Read",
};

async function openWorkspace(width: number) {
  window.history.replaceState({}, "", "#manuscript");
  window.localStorage.setItem("research-hub:locale", "en");
  const listeners = new Set<(event: { matches: boolean }) => void>();
  vi.stubGlobal("matchMedia", (media: string) => ({
    media,
    matches: width <= Number(media.match(/max-width: (\d+)px/)?.[1]),
    addEventListener: (
      _: string,
      fn: (event: { matches: boolean }) => void,
    ) => {
      if (media.includes("max-width")) listeners.add(fn);
    },
    removeEventListener: (
      _: string,
      fn: (event: { matches: boolean }) => void,
    ) => listeners.delete(fn),
  }));
  vi.stubGlobal("fetch", async (url: string) =>
    Response.json(
      url.endsWith("/workspace")
        ? {
            ok: true,
            projects: [project],
            protection_scope: "local",
            capabilities: { codex: off, writing: off, approval: off },
          }
        : {
            ok: true,
            project,
            records: [],
            artifacts: [],
            tasks: [],
            actions: [],
            manuscript: null,
            workflow: null,
            warnings: [],
          },
    ),
  );
  render(<App />);
  await screen.findByText(t("writingChecks"));
  const sidebar = within(document.querySelector<HTMLElement>(".sidebar")!);
  const resize = (matches: boolean) =>
    act(() => {
      listeners.forEach((listener) => listener({ matches }));
    });
  return { sidebar, resize, user: userEvent.setup() };
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  window.history.replaceState({}, "", "/");
});

describe("workspace navigation on small screens", () => {
  it("keeps the project visible, discloses links and tools, and closes on Escape or navigation", async () => {
    const { sidebar, user } = await openWorkspace(390);
    const toggle = sidebar.getByRole("button", {
      name: t("readingNavigation"),
    });
    const links = document.getElementById("workspace-navigation");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveAttribute(
      "aria-controls",
      "workspace-navigation workspace-tools",
    );
    expect(
      sidebar.getByRole("button", { name: t("newProject") }),
    ).toBeVisible();
    expect(links).not.toBeVisible();
    expect(sidebar.queryByRole("group", { name: t("language") })).toBeNull();
    expect(
      sidebar.getByRole("combobox", { name: t("chooseProject") }),
    ).toHaveValue(project.id);
    toggle.focus();
    await user.keyboard("{Enter}");
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(sidebar.getByRole("group", { name: t("language") })).toBeVisible();
    const link = sidebar.getByRole("link", { name: t("evidence") });
    link.focus();
    await user.keyboard("{Escape}");
    expect(toggle).toHaveFocus();
    expect(links).not.toBeVisible();
    await user.keyboard("{Enter}");
    link.focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(document.querySelector("h1")).toHaveFocus());
    expect(document.querySelector("h1")).toHaveTextContent(t("evidence"));
    expect(links).not.toBeVisible();
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  it("keeps focused links available on resize and restores focus when the toggle disappears", async () => {
    const { sidebar, resize, user } = await openWorkspace(960);
    expect(
      sidebar.queryByRole("button", { name: t("readingNavigation") }),
    ).toBeNull();
    const link = sidebar.getByRole("link", { name: t("manuscript") });
    link.focus();
    resize(true);
    const toggle = sidebar.getByRole("button", {
      name: t("readingNavigation"),
    });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(link).toBeVisible();
    expect(link).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(toggle).toHaveFocus();
    resize(false);
    expect(document.querySelector(".brand")).toHaveFocus();
    expect(link).toBeVisible();
    expect(sidebar.getByRole("group", { name: t("language") })).toBeVisible();
  });
});
