import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "./api";
import * as identity from "./libraryIdentity";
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

describe("local human assessment and large projects", () => {
  const props = {
    workspace,
    locale: "en" as const,
    t: translator("en"),
    onSaved: vi.fn(),
    navigate: vi.fn(),
  };
  const reviews = sources.map((s) => ({
    claim_id: claim.id, source_id: s.id, id: "review-" + s.id, current: true,
    recorded_at: "2026-01-01", locator: "p. 1", rationale: "local check",
    verdict: "supported" as const, start: 0, end: 2,
  }));
  it("reports unanimous current reader support separately and prioritizes contrary evidence", () => {
    const detail = { ...demo, claim_reviews: reviews };
    const { rerender } = render(<ProjectPages {...props} detail={detail} page="overview" />);
    const step = screen.getByRole("button", { name: /3\. Evidence/ });
    expect(step).toHaveTextContent(/Supported\s*0\/1/);
    expect(step).toHaveTextContent(/Reader support\s*1\/1/);
    expect(step).not.toHaveClass("is-ok");
    rerender(<ProjectPages {...props} page="overview" detail={{
      ...detail, claim_reviews: [reviews[0], { ...reviews[1], current: false }],
    }} />);
    expect(step).not.toHaveTextContent("Reader support");
    rerender(<ProjectPages {...props} page="overview" detail={{
      ...detail, records: [...demo.records, { ...claim, id: "conflict" }],
      claim_reviews: [{...reviews[0], claim_id: "conflict", verdict: "contradicted"}],
    }} />);
    fireEvent.click(screen.getByRole("button", {name: "Inspect evidence"}));
    expect(props.navigate).toHaveBeenLastCalledWith("evidence", "record-conflict");
  });
  it("shows a local title without exposing its internal id or inventing a citation", () => {
    const local = {...sources[0], data: {title: "風險差", locator: "hub-source:internal", reading_scope: "abstract"}};
    const {container} = render(<ProjectPages {...props} page="evidence"
      detail={{...demo, records: [local, claim]}} />);
    const card = container.querySelector(".evidence-source-card")!;
    expect(card).toHaveTextContent("風險差");
    expect(card).not.toHaveTextContent("hub-source:");
    expect(card.querySelector(".cite-key-chip")).toBeNull();
    expect(container.querySelector(".evidence-links")).toHaveTextContent("Linked sources");
  });
  it("reuses the library index for UI updates and refreshes it for new source data", () => {
    const matches = vi.spyOn(identity, "identityMatches");
    const {rerender} = render(<ProjectPages {...props} detail={demo} page="literature" />);
    const calls = matches.mock.calls.length;
    expect(calls).toBeGreaterThan(0);
    rerender(<ProjectPages {...props} detail={{...demo}} page="literature" inspectorDockedOpen />);
    expect(matches).toHaveBeenCalledTimes(calls);
    const updated = {...demo, records: [...demo.records, {
      id: "edit", kind: "source_curation", data: {source_id: "Goldberg", doi: "10.1234/updated"},
    }]};
    rerender(<ProjectPages {...props} detail={updated} page="literature" inspectorDockedOpen />);
    expect(matches.mock.calls.length).toBeGreaterThan(calls);
    expect(matches.mock.calls.at(-1)?.[0][0].data.doi).toBe("10.1234/updated");
  });
  it("shows a newly recorded claim immediately even after the first batch", async () => {
    const many = Array.from({length: 50}, (_, i) => ({...claim, id: "c"+i}));
    const detail = {...demo, records: [...sources, ...screenings, ...many]};
    const record = {...claim, id: "added", data: {...claim.data, text: "A new claim"}};
    const onSaved = vi.fn();
    const navigate = vi.fn();
    const {container, rerender} = render(
      <ProjectPages {...props} onSaved={onSaved} navigate={navigate} page="evidence" detail={detail} />,
    );
    const request = vi.spyOn(client, "api").mockResolvedValue({ok: true, record});
    try {
      const input = container.querySelector<HTMLTextAreaElement>('textarea[name="text"]')!;
      fireEvent.change(input, {target: {value: record.data.text}});
      fireEvent.submit(input.form!);
      await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
      expect(request).toHaveBeenCalledWith("/projects/demo/records", expect.objectContaining({kind: "claim"}));
      rerender(<ProjectPages {...props} onSaved={onSaved} navigate={navigate} page="evidence"
        detail={{...detail, records: [...detail.records, record]}} />);
      expect(container.querySelector("#record-added")).toBeVisible();
      expect(container.querySelectorAll(".evidence-claim-card")).toHaveLength(21);
      expect(screen.getByText("Show more claims (30 remaining)")).toBeVisible();
      expect(navigate).not.toHaveBeenCalled();
    } finally {
      request.mockRestore();
    }
  });
  it("keeps total counts, direct jumps and open readers when mounting in batches", () => {
    const many = Array.from({length: 50}, (_, i) => ({...claim, id: "c"+i}));
    const detail = {...demo, records: [...sources, ...screenings, ...many]};
    const {container, rerender} = render(<ProjectPages {...props} page="overview" detail={detail} />);
    const cards = () => container.querySelectorAll(".evidence-claim-card");
    expect(cards()).toHaveLength(0);
    expect(container.querySelectorAll(".page-content")).toHaveLength(1);
    rerender(<ProjectPages {...props} detail={detail} page="evidence" evidenceTarget="c44" />);
    expect(cards()).toHaveLength(21);
    const focused = container.querySelector<HTMLElement>("#record-c44")!;
    const toggle = within(focused).getAllByRole("button", { name: /Review passage/ })[0];
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    rerender(<ProjectPages {...props} detail={detail} page="overview" />);
    rerender(<ProjectPages {...props} detail={detail} page="evidence" evidenceTarget="c48" />);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(container.querySelector("#record-c48")).toBeVisible();
    fireEvent.click(screen.getByText("Show more claims (28 remaining)"));
    fireEvent.click(screen.getByText("Show more claims (8 remaining)"));
    expect(cards()).toHaveLength(50);
    expect(screen.queryByText(/Show more claims/)).toBeNull();
  });
});
