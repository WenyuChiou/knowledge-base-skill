import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { translator } from "./i18n";
import { ProjectPages } from "./Pages";
import type { ProjectDetail, Workspace } from "./types";

const off = { status: "unavailable" as const, message: "off" };
const workspace: Workspace = {
  ok: true,
  projects: [],
  protection_scope: "local",
  capabilities: { codex: off, writing: off, approval: off },
};
const path = "review-demo/manuscript.md";
const main = {
  id: "main",
  role: "main_manuscript",
  path,
  sha256: "a".repeat(64),
  current: true,
};
const evidence = { ...main, id: "source", role: "evidence", path: "notes.md" };
const demo: ProjectDetail = {
  ok: true,
  project: {
    id: "review-demo",
    title: "DEMO",
    archetype: "review",
    goal: "Read",
  },
  records: [],
  artifacts: [evidence, main],
  tasks: [],
  actions: [],
  manuscript: null,
  workflow: null,
  warnings: [],
};

describe("registered manuscripts without a writing adapter", () => {
  it.each([
    [
      "en",
      "Matched registered version at last check",
      "Changed or unavailable",
      /your editor/,
    ],
    ["zh-TW", "上次核對時與登錄版本相符", "已變更或無法讀取", /自己的編輯器/],
    ["zh-CN", "上次核对时与登记版本相符", "已更改或无法读取", /自己的编辑器/],
  ] as const)(
    "shows the file and the next step in %s",
    async (locale, current, stale, edit) => {
      const t = translator(locale);
      const props = {
        locale,
        t,
        workspace,
        page: "manuscript" as const,
        onSaved: vi.fn(),
        navigate: vi.fn(),
      };
      const { rerender } = render(<ProjectPages {...props} detail={demo} />);
      await screen.findByText(t("writingChecks"));
      const file = () =>
        within(screen.getByRole("region", { name: t("main_manuscript") }));
      expect(file().getByText(path)).toBeVisible();
      expect(file().getByText(current)).toBeVisible();
      expect(file().getByText(edit)).toHaveTextContent(t("registerArtifact"));
      expect(file().queryByText(evidence.path)).not.toBeInTheDocument();
      expect(screen.queryByText(t("noManuscript"))).not.toBeInTheDocument();

      rerender(
        <ProjectPages
          {...props}
          detail={{
            ...demo,
            artifacts: [{ ...main, current: false }],
          }}
        />,
      );
      expect(file().getByText(path)).toBeVisible();
      expect(file().getByText(stale)).toBeVisible();
      expect(file().queryByText(current)).not.toBeInTheDocument();
      expect(screen.queryByText(t("noManuscript"))).not.toBeInTheDocument();

      rerender(
        <ProjectPages {...props} detail={{ ...demo, artifacts: [evidence] }} />,
      );
      expect(screen.getByText(t("noManuscript"))).toBeVisible();
      expect(screen.queryByText(path)).not.toBeInTheDocument();
    },
  );
});
