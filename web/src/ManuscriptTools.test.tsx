import {
  act,
  fireEvent,
  waitFor,
  render,
  screen,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "./api";
import { ManuscriptTools } from "./ManuscriptTools";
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

describe("external manuscript changes", () => {
  const checked = "b".repeat(64);
  const changed = { ...main, current: false, observed_sha256: checked };
  const detail = { ...demo, artifacts: [changed] };
  const onSaved = vi.fn(async () => {});
  const props = {
    t: translator("en"),
    writingCapability: off,
    onSaved,
    detail,
  };

  it("registers only the displayed version after explicit review", async () => {
    const post = vi.spyOn(client, "api").mockResolvedValue({
      ok: true,
      artifact: { ...main, id: "new", sha256: checked },
    });
    render(<ManuscriptTools {...props} />);
    const region = within(
      screen.getByRole("region", { name: props.t("main_manuscript") }),
    );
    expect(region.getByText(path)).toBeVisible();
    expect(region.getByText("File changed since registration")).toBeVisible();
    expect(region.getByText("aaaaaaaaaaaa")).toBeVisible();
    expect(region.getByText("bbbbbbbbbbbb")).toBeVisible();
    expect(region.getByText(/does not change the file/i)).toBeVisible();
    expect(post).not.toHaveBeenCalled();
    fireEvent.click(
      region.getByRole("button", { name: "Register reviewed version" }),
    );
    expect(post).toHaveBeenCalledWith("/projects/review-demo/artifacts", {
      role: main.role,
      path,
      previous_main_id: main.id,
      observed_sha256: checked,
    });
    await waitFor(() =>
      expect(onSaved).toHaveBeenCalledWith("Manuscript version registered."),
    );
    expect(post).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["en", "File missing or unreadable", "Register reviewed version"],
    ["zh-TW", "找不到或無法讀取檔案", "登錄已確認的版本"],
    ["zh-CN", "找不到或无法读取文件", "登记已确认的版本"],
  ] as const)(
    "offers recovery for an unavailable file in %s",
    (locale, status, action) => {
      const t = translator(locale);
      render(
        <ManuscriptTools
          {...props}
          locale={locale}
          t={t}
          detail={{
            ...demo,
            artifacts: [{ ...changed, observed_sha256: null }],
          }}
        />,
      );
      const region = within(
        screen.getByRole("region", { name: t("main_manuscript") }),
      );
      expect(region.getByText(status)).toBeVisible();
      expect(region.getByText(new RegExp(t("refresh")))).toHaveTextContent(
        t("registerArtifact"),
      );
      expect(
        region.queryByRole("button", { name: action }),
      ).not.toBeInTheDocument();
    },
  );

  it("shows a localized recovery step without replaying a stale update", async () => {
    const post = vi
      .spyOn(client, "api")
      .mockRejectedValue(
        new client.ApiError("private location", "stale_input", 409),
      );
    const t = translator("zh-TW");
    const saved = vi.fn();
    const view = (data: ProjectDetail) => (
      <ManuscriptTools
        {...props}
        detail={data}
        onSaved={saved}
        locale="zh-TW"
        t={t}
      />
    );
    const { rerender } = render(view(detail));
    const button = screen.getByRole("button", { name: "登錄已確認的版本" });
    fireEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /已再次變更.*重新整理/,
    );
    expect(screen.queryByText(/private location/)).not.toBeInTheDocument();
    expect(button).toBeDisabled();
    expect(post).toHaveBeenCalledTimes(1);
    expect(saved).not.toHaveBeenCalled();
    rerender(
      view({
        ...demo,
        artifacts: [{ ...changed, observed_sha256: "c".repeat(64) }],
      }),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("cccccccccccc")).toBeVisible();
  });

  it("does not report a lost response as success or replay the write", async () => {
    const post = vi
      .spyOn(client, "api")
      .mockRejectedValue(new Error("offline"));
    const saved = vi.fn();
    render(<ManuscriptTools {...props} onSaved={saved} />);
    const button = screen.getByRole("button", {
      name: "Register reviewed version",
    });
    fireEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /Could not confirm registration.*Refresh/,
    );
    expect(button).toBeDisabled();
    expect(saved).not.toHaveBeenCalled();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("does not attribute a late registration to a different project", async () => {
    let finish!: (result: unknown) => void;
    vi.spyOn(client, "api").mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const saved = vi.fn();
    const { rerender } = render(<ManuscriptTools {...props} onSaved={saved} />);
    fireEvent.click(
      screen.getByRole("button", { name: "Register reviewed version" }),
    );
    rerender(
      <ManuscriptTools
        {...props}
        onSaved={saved}
        detail={{
          ...detail,
          project: { ...detail.project, id: "other" },
        }}
      />,
    );
    await act(async () =>
      finish({ ok: true, artifact: { ...main, id: "new", sha256: checked } }),
    );
    expect(saved).not.toHaveBeenCalled();
  });
});
