import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "./api";
import { translator } from "./i18n";
import { ProjectPages } from "./Pages";
import {
  computeResearchBlindSpots,
  EvidenceBlindSpotRadar,
} from "./VisualInsights";
import type { ProjectDetail, Workspace } from "./types";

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
const sha = "a".repeat(64);
const dir = ".research/projects/one/.paper";
const detail: ProjectDetail = {
  ok: true,
  project: { id: "one", title: "Synthesis", archetype: "review", goal: "Check claims" },
  records: [],
  artifacts: [],
  tasks: [],
  actions: [],
  manuscript: null,
  workflow: null,
  warnings: [],
  paper_authority: {
    status: "active",
    scope: "project",
    relative_path: dir,
    files: { "claims.yml": sha },
  },
};
const props = {
  workspace,
  t: translator("zh-TW"),
  locale: "zh-TW" as const,
  onSaved: vi.fn(),
  navigate: vi.fn(),
};
const response = {
  ok: true,
  state: "available",
  sha256: sha,
  relative_path: dir,
  total: 2,
  counts: { gap: 1, draft: 1, supported: 0, rejected: 0 },
  rows: [
    { id: "C4", status: "gap", text: "能否重現？", gap_reason: "需補實驗設定" },
    { id: "C1", status: "draft", text: "只知道研究主題" },
  ],
};

describe("Paper memory and workspace evidence", () => {
  it("shows declared gaps on Evidence, without duplicating them as records or declaring zero risk", async () => {
    const read = vi.spyOn(client, "api").mockResolvedValue(response);
    const { rerender, container } = render(
      <ProjectPages {...props} detail={detail} page="overview" />,
    );
    expect(read).not.toHaveBeenCalledWith(
      "/projects/one/paper-memory",
      undefined,
      expect.anything(),
    );
    rerender(<ProjectPages {...props} detail={detail} page="evidence" />);
    expect(screen.queryByText("無風險")).toBeNull();
    expect(await screen.findByText("能否重現？")).toBeVisible();
    expect(read).toHaveBeenCalledWith(
      "/projects/one/paper-memory",
      undefined,
      expect.anything(),
    );
    expect(screen.getByText("需補實驗設定")).toBeVisible();
    expect(screen.getByText("只知道研究主題")).not.toBeVisible();
    fireEvent.click(container.querySelector(".paper-memory summary")!);
    expect(screen.getByText("只知道研究主題")).toBeVisible();
    expect(container.querySelectorAll(".evidence-claim-card")).toHaveLength(0);
    fireEvent.click(screen.getByText("前往投稿檢查"));
    expect(props.navigate).toHaveBeenCalledWith(
      "review",
      "review-submission-readiness",
    );
    rerender(
      <ProjectPages
        {...props}
        detail={{ ...detail, paper_authority: undefined }}
        page="evidence"
      />,
    );
    expect(screen.queryByText("能否重現？")).toBeNull();
  });

  it.each([
    { state: "invalid" },
    { ...response, sha256: "b".repeat(64) },
    { ...response, relative_path: ".paper" },
  ])(
    "does not show untrusted counts or text if the selected file is invalid or changed",
    async (body) => {
      vi.spyOn(client, "api").mockResolvedValue(body);
      const { container } = render(
        <ProjectPages {...props} detail={detail} page="evidence" />,
      );
      await waitFor(() =>
        expect(
          container.querySelector(".paper-memory [role=alert]"),
        ).toBeVisible(),
      );
      expect(screen.queryByText("能否重現？")).toBeNull();
      expect(screen.queryByText("無風險")).toBeNull();
    },
  );
  it("keeps an out-of-order read from displaying text from a previous project", async () => {
    let resolve!: (v: unknown) => void;
    vi.spyOn(client, "api")
      .mockReturnValueOnce(
        new Promise((r) => {
          resolve = r;
        }),
      )
      .mockResolvedValue({ state: "invalid" });
    const { rerender, container } = render(
      <ProjectPages {...props} detail={detail} page="evidence" />,
    );
    rerender(
      <ProjectPages
        {...props}
        detail={{ ...detail, project: { ...detail.project, id: "two" } }}
        page="evidence"
      />,
    );
    resolve(response);
    await waitFor(() =>
      expect(
        container.querySelector(".paper-memory [role=alert]"),
      ).toBeVisible(),
    );
    expect(screen.queryByText("能否重現？")).toBeNull();
  });
  it("does not score empty evidence or let excluded or archived full text mask a single abstract", () => {
    const sources = [
      { id: "a", kind: "source", data: { reading_scope: "abstract" } },
      {
        id: "b",
        kind: "source",
        data: { reading_scope: "full-text", archived: true },
      },
      { id: "c", kind: "source", data: { reading_scope: "full-text" } },
    ];
    const screening = [
      {
        id: "sc",
        kind: "screening",
        data: {
          source_id: "c",
          decision: "exclude",
          rationale: "outside scope",
        },
      },
    ];
    const claims = [
      { id: "q", kind: "claim", data: { source_ids: ["a", "b", "c"] } },
    ];
    const { container } = render(
      <EvidenceBlindSpotRadar
        compact
        onNavigate={vi.fn()}
        sources={sources}
        screenings={screening}
        claims={[]}
      />,
    );
    expect(container.querySelector(".vr-radar-summary-pill.is-ok")).toBeNull();
    expect(container.querySelector(".vr-radar-health-score")).toBeNull();
    expect(
      computeResearchBlindSpots(sources, screening, []).robustnessScore,
    ).toBe(0);
    const risk = computeResearchBlindSpots(sources, screening, claims);
    expect(risk.robustnessScore).toBe(45);
    expect(risk.singleSourceClaims).toEqual(claims);
    expect(risk.abstractOnlyClaims).toEqual(claims);
  });
});
