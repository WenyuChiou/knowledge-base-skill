import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { translator } from "./i18n";
import { LiteratureLibrary } from "./LiteratureLibrary";
import { ProjectPages } from "./Pages";
import type { ProjectDetail, ResearchRecord, Workspace } from "./types";
import { ResearchStageStepper } from "./VisualInsights";

// The offline review demo has two included sources, no downloaded text,
// a linked placeholder claim and an outline + manuscript scaffold.
const sources: ResearchRecord[] = ["Goldberg", "Ogita"].map((id) => ({
  id,
  kind: "source",
  data: { title: id, identity_status: "unverified" },
}));
const screenings = sources.map(({ id }) => ({
  id: "screen-" + id,
  kind: "screening",
  data: { source_id: id, decision: "include", rationale: "Demo seed" },
}));
const claim = {
  id: "demo-claim",
  kind: "claim",
  data: {
    text: "Compare these sources.",
    source_ids: sources.map((s) => s.id),
    verification_status: "unverified",
    human_acceptance: "pending",
  },
};
const workspace: Workspace = {
  ok: true,
  projects: [],
  protection_scope: "local",
  capabilities: {
    codex: { status: "unavailable", message: "off" },
    writing: { status: "unavailable", message: "off" },
    approval: { status: "unavailable", message: "off" },
  },
};
const demo: ProjectDetail = {
  ok: true,
  project: { id: "demo", title: "DEMO", archetype: "review", goal: "Compare" },
  records: [
    { id: "q", kind: "question", data: { text: "Which assumptions?" } },
    ...sources,
    ...screenings,
    claim,
    { id: "outline", kind: "outline", data: { section: "Scope" } },
  ],
  artifacts: [
    {
      id: "m",
      role: "main_manuscript",
      sha256: "a".repeat(64),
      path: "manuscript.md",
      registered_at: "2026-12-03T10:00:00Z",
      current: true,
    },
  ],
  tasks: [],
  actions: [],
  manuscript: null,
  workflow: null,
  warnings: [],
};

describe("evidence progress in the offline review demo", () => {
  it.each(["en", "zh-TW", "zh-CN"] as const)(
    "labels inclusion separately from reading in %s",
    (locale) => {
      const t = translator(locale);
      const { container } = render(
        <LiteratureLibrary
          sources={sources}
          screenings={screenings}
          t={t}
          onScreen={vi.fn()}
          onPrepare={vi.fn()}
        />,
      );
      const pill = container.querySelector(
        ".catalog-health-disclosure summary",
      )!;
      expect(pill).toHaveTextContent(t("catalogHealthIncluded"));
      expect(pill).toHaveTextContent("2/2");
      fireEvent.click(pill);
      expect(container.querySelector(".catalog-health-kpis")).toHaveTextContent(
        "0/2",
      );
      expect(
        screen.getByRole("button", {
          name: new RegExp(t("catalogUnknownScope")),
        }),
      ).toBeVisible();
    },
  );

  it("takes the researcher to the unverified claim when no reading scope is known", () => {
    const navigate = vi.fn();
    const props = {
      detail: demo,
      workspace,
      locale: "zh-TW" as const,
      t: translator("zh-TW"),
      onSaved: vi.fn(),
      navigate,
    };
    const { container, rerender } = render(
      <ProjectPages {...props} page="overview" />,
    );
    const step = screen.getByRole("button", { name: /3\. 證據主張/ });
    expect(step).toHaveTextContent("已連結 1/1");
    expect(step).toHaveTextContent(/已確認支持\s*0\/1/);
    expect(step).not.toHaveClass("is-ok");
    expect(screen.queryByText("僅摘要支撐主張")).not.toBeInTheDocument();
    const next = within(container.querySelector<HTMLElement>(".next-step")!);
    fireEvent.click(next.getByRole("button", { name: "檢視證據" }));
    expect(navigate).toHaveBeenCalledWith("evidence", "record-demo-claim");
    rerender(<ProjectPages {...props} page="evidence" />);
    expect(
      screen.getByText("含未聲明全文的來源").nextElementSibling,
    ).toHaveTextContent("1");
  });

  it("keeps human review first and leaves the normal writing route available with text", () => {
    const navigate = vi.fn();
    const props = {
      workspace,
      page: "overview" as const,
      t: translator("en"),
      onSaved: vi.fn(),
      navigate,
    };
    const { container, rerender } = render(
      <ProjectPages
        {...props}
        detail={{
          ...demo,
          tasks: [
            {
              id: "task",
              operation: "frame",
              mode: "handoff",
              status: "awaiting_human",
              action_hash: "a".repeat(64),
            },
          ],
        }}
      />,
    );
    const next = within(container.querySelector<HTMLElement>(".next-step")!);
    fireEvent.click(
      next.getByRole("button", { name: "Open review & delivery" }),
    );
    expect(navigate).toHaveBeenCalledWith("review");
    rerender(
      <ProjectPages
        {...props}
        detail={{
          ...demo,
          records: demo.records.map((record) =>
            record.kind === "source"
              ? {
                  ...record,
                  data: { ...record.data, reading_scope: "full-text" },
                }
              : record,
          ),
        }}
      />,
    );
    expect(
      next.getByRole("button", { name: "Prepare agent task" }),
    ).toBeVisible();
    expect(
      screen.getByRole("button", { name: /3\. Evidence/ }),
    ).toHaveTextContent(/Supported\s*0\/1/);
  });

  it("counts only current explicit support, never the link or full-text scope alone", () => {
    const linked = sources.map((s) => ({
      ...s,
      data: {
        ...s.data,
        identity_status: "verified",
        reading_scope: "full-text",
      },
    }));
    const supported = {
      ...claim,
      data: { ...claim.data, verification_status: "supported" },
    };
    const props = { sources: linked, screenings, onNavigate: vi.fn() };
    const { rerender } = render(
      <ResearchStageStepper {...props} claims={[claim]} />,
    );
    const step = screen.getByRole("button", { name: /3\. Evidence/ });
    expect(step).toHaveTextContent(/Supported\s*0\/1/);
    rerender(<ResearchStageStepper {...props} claims={[supported]} />);
    expect(step).toHaveTextContent(/Supported\s*1\/1/);
    expect(step).toHaveClass("is-ok");
    rerender(
      <ResearchStageStepper
        {...props}
        claims={[supported]}
        sources={linked.slice(1)}
      />,
    );
    expect(step).toHaveTextContent(/Supported\s*0\/1/);
    expect(step).not.toHaveClass("is-ok");
    rerender(
      <ResearchStageStepper
        {...props}
        claims={[supported]}
        staleImpact={{
          dependency_count: 1,
          has_stale: true,
          stale_count: 1,
          stale_nodes: [],
          stale_artifact_ids: [],
          stale_claim_ids: [claim.id],
          stale_figure_ids: [],
          stale_manuscript_ids: [],
          dependencies_digest: "a".repeat(64),
        }}
      />,
    );
    expect(step).toHaveTextContent(/Supported\s*0\/1/);
  });
});
