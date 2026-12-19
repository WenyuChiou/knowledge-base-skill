import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  fetchSubmissionReadiness,
  mutateSubmissionWaiver,
  runManuscriptLedger,
  runRevisionTriad,
  runScopedPass,
} from "./api";
import { SubmissionReadinessPanel } from "./Delivery";
import { en, readinessCategoryLabel, translator, zhTW } from "./i18n";
import { ManuscriptTools } from "./ManuscriptTools";
import { ProjectPages } from "./Pages";
import type {
  ProjectDetail,
  SubmissionReadinessResponse,
  Workspace,
} from "./types";

const sha = "b".repeat(64);

const jsonResponse = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });

function setMeta(name: string, content: string) {
  let meta = document.querySelector<HTMLMetaElement>(`meta[name="${name}"]`);
  if (!meta) {
    meta = document.createElement("meta");
    meta.name = name;
    document.head.appendChild(meta);
  }
  meta.content = content;
}

const baseDetail: ProjectDetail = {
  ok: true,
  project: {
    id: "proj-v170",
    title: "v1.7.0 Study",
    archetype: "empirical",
    goal: "Validate writing 1.8.0 and readiness panel.",
  },
  artifacts: [],
  records: [],
  tasks: [],
  actions: [],
  manuscript: { project: { id: "proj-v170" } },
  workflow: null,
  warnings: [],
};

const baseWorkspace: Workspace = {
  ok: true,
  projects: [baseDetail.project],
  capabilities: {
    codex: { status: "available", message: "ok" },
    writing: { status: "available", message: "ok" },
    approval: { status: "available", message: "ok" },
  },
  protection_scope: "local",
};

describe("v1.7.0 UI: Writing 1.8.0 Tools & Submission Readiness", () => {
  beforeEach(() => {
    document.head.innerHTML = "";
    setMeta("research-hub-csrf-token", "v170-csrf-token");
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  describe("1. API helpers & human token gating", () => {
    it("sends X-Human-Token only on submission-waiver when present and preserves structured ok:false findings", async () => {
      setMeta("research-hub-human-token", "v170-human-token");
      const readinessFixture: SubmissionReadinessResponse = {
        ok: true,
        project_id: "proj-v170",
        verdict: "ready",
        blocking_count: 0,
        warning_count: 0,
        waived_count: 0,
        snapshot_fingerprint: "snap-1",
        checks: [],
        waivers: [],
        publication_authorized: false,
        semantic_acceptance: "not_performed",
      };
      const ledgerFindings = {
        ok: false,
        action: "sync",
        report: { findings: ["Rule R1 violated"] },
        exit_code: 2,
        adapter_sha256: sha,
        checked_files: { "manuscript.md": sha },
        semantic_acceptance: "not_performed",
      };
      const triadFindings = {
        ok: false,
        stage: "final",
        report: { mismatches: ["Clean vs track-changes mismatch"] },
        exit_code: 1,
        adapter_sha256: sha,
        checked_files: { "clean.docx": sha, "tracked.docx": sha },
        semantic_acceptance: "not_performed",
      };
      const scopedFindings = {
        ok: false,
        report: { errors: ["Frozen block modified"] },
        exit_code: 1,
        pass_dir: ".research/projects/proj-v170/writing_passes/pass-1",
        adapter_sha256: sha,
        checked_files: { "manuscript.md": sha },
        semantic_acceptance: "not_performed",
      };

      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(jsonResponse(readinessFixture))
        .mockResolvedValueOnce(jsonResponse({ ok: true }))
        .mockResolvedValueOnce(jsonResponse(ledgerFindings, 400))
        .mockResolvedValueOnce(jsonResponse(triadFindings, 200))
        .mockResolvedValueOnce(jsonResponse(scopedFindings, 400))
        .mockResolvedValueOnce(
          jsonResponse({ ok: false, error: "Adapter offline", code: "adapter_missing" }, 503),
        );
      vi.stubGlobal("fetch", fetchMock);

      await expect(fetchSubmissionReadiness("proj-v170")).resolves.toEqual(
        readinessFixture,
      );
      await mutateSubmissionWaiver("proj-v170", {
        action: "record",
        check_id: "chk-1",
        actor: "Alice",
        rationale: "Verified manually.",
        snapshot_fingerprint: "snap-1",
      });
      await expect(
        runManuscriptLedger("proj-v170", { action: "sync" }),
      ).resolves.toEqual(ledgerFindings);
      await expect(
        runRevisionTriad("proj-v170", { stage: "final" }),
      ).resolves.toEqual(triadFindings);
      await expect(
        runScopedPass("proj-v170", { mode: "revise", verify_reply: "reply.md" }),
      ).resolves.toEqual(scopedFindings);
      await expect(
        runScopedPass("proj-v170", { mode: "revise" }),
      ).rejects.toBeInstanceOf(ApiError);

      expect(fetchMock.mock.calls[0][0]).toBe(
        "/api/v1/projects/proj-v170/submission-readiness",
      );
      expect(fetchMock.mock.calls[0][1].headers["X-Human-Token"]).toBeUndefined();
      expect(fetchMock.mock.calls[1][0]).toBe(
        "/api/v1/projects/proj-v170/submission-waiver",
      );
      expect(fetchMock.mock.calls[1][1].headers["X-Human-Token"]).toBe(
        "v170-human-token",
      );
      expect(fetchMock.mock.calls[1][1].headers["X-CSRF-Token"]).toBe(
        "v170-csrf-token",
      );
    });
  });

  describe("2. Writing 1.8.0 tools in ManuscriptTools", () => {
    it("supports candidate before + prose_diff and docx_mode options in Audit checks", async () => {
      const user = userEvent.setup();
      const tEn = translator("en");
      const onSaved = vi.fn().mockResolvedValue(undefined);
      const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
        const parsed = JSON.parse(String(init?.body));
        return jsonResponse({
          ok: true,
          operation: parsed.operation,
          report: { mode: parsed.docx_mode ?? "candidate-diff", passed: true },
          exit_code: 0,
          adapter_sha256: sha,
          checked_files: { "candidates/rev.md": sha, "manuscript.md": sha },
          semantic_acceptance: "not_performed",
        });
      });
      vi.stubGlobal("fetch", fetchMock);

      render(<ManuscriptTools detail={baseDetail} t={tEn} onSaved={onSaved} />);

      // Select candidate -> before + prose_diff controls appear
      await user.selectOptions(screen.getByLabelText(/^Check/), "candidate");
      await user.type(
        screen.getByLabelText(/Candidate path/),
        "candidates/rev.md",
      );
      await user.type(screen.getByLabelText(/Baseline path/), "manuscript.md");
      await user.click(screen.getByLabelText(tEn("proseDiffLabel")));
      await user.click(
        screen.getByRole("button", { name: tEn("runWritingCheck") }),
      );

      await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
        operation: "candidate",
        candidate: "candidates/rev.md",
        before: "manuscript.md",
        prose_diff: true,
      });
      expect(screen.getByText("candidates/rev.md")).toBeInTheDocument();
      expect(screen.getByText("manuscript.md")).toBeInTheDocument();

      // Select docx -> docx_mode select appears
      await user.selectOptions(screen.getByLabelText(/^Check/), "docx");
      await user.clear(screen.getByLabelText(/Candidate path/));
      await user.type(screen.getByLabelText(/Candidate path/), "paper.docx");
      await user.selectOptions(
        screen.getByLabelText(tEn("docxModeLabel")),
        "clean-submission",
      );
      await user.click(
        screen.getByRole("button", { name: tEn("runWritingCheck") }),
      );

      await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
      expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
        operation: "docx",
        candidate: "paper.docx",
        docx_mode: "clean-submission",
      });
    });

    it("supports Writing Ledger, Revision Triad, and Scoped Multi-Block Pass tabs", async () => {
      const user = userEvent.setup();
      const tEn = translator("en");
      const onSaved = vi.fn().mockResolvedValue(undefined);
      const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
        const parsed = JSON.parse(String(init?.body));
        if (url.endsWith("/ledger")) {
          return jsonResponse({
            ok: true,
            action: parsed.action,
            report: { ledger_status: "recorded", rule: parsed.record_rule },
            exit_code: 0,
            adapter_sha256: sha,
            checked_files: { "manuscript.md": sha },
            semantic_acceptance: "not_performed",
          });
        }
        if (url.endsWith("/triad")) {
          return jsonResponse({
            ok: false,
            stage: parsed.stage,
            report: { findings: ["Missing tracked edit"] },
            exit_code: 2,
            adapter_sha256: sha,
            checked_files: {
              "clean.docx": sha,
              "tracked.docx": sha,
              "response.md": sha,
            },
            semantic_acceptance: "not_performed",
          });
        }
        return jsonResponse({
          ok: true,
          report: {
            mode: parsed.mode,
            verified: Boolean(parsed.verify_reply),
          },
          exit_code: 0,
          pass_dir:
            parsed.pass_dir || ".research/projects/proj-v170/writing_passes/pass-01",
          adapter_sha256: sha,
          checked_files: { "manuscript.md": sha },
          semantic_acceptance: "not_performed",
        });
      });
      vi.stubGlobal("fetch", fetchMock);

      render(<ManuscriptTools detail={baseDetail} t={tEn} onSaved={onSaved} />);

      // 1. Writing Ledger tab -> record-rule
      await user.click(screen.getByRole("tab", { name: tEn("writingTabLedger") }));
      await user.selectOptions(
        screen.getByLabelText(new RegExp(`^${tEn("ledgerAction")}`)),
        "record-rule",
      );
      await user.type(
        screen.getByLabelText(new RegExp(`^${tEn("ledgerRecordRuleText")}`)),
        "Keep methods concise.",
      );
      await user.type(screen.getByLabelText(tEn("ledgerRuleId")), "R-01");
      await user.type(
        screen.getByLabelText(tEn("ledgerScopeRoles")),
        "methods, results",
      );
      await user.click(screen.getByLabelText(tEn("ledgerExtendedOutline")));
      await user.click(
        screen.getByRole("button", { name: tEn("ledgerSubmit") }),
      );

      await waitFor(() =>
        expect(onSaved).toHaveBeenCalledWith(tEn("ledgerUpdated")),
      );
      expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/projects/proj-v170/ledger");
      expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
        action: "record-rule",
        record_rule: "Keep methods concise.",
        rule_id: "R-01",
        scope_roles: ["methods", "results"],
        extended_outline: true,
      });
      expect(screen.getByText(tEn("ledgerPassed"))).toBeVisible();

      // 2. Revision Triad tab -> final stage with findings
      await user.click(screen.getByRole("tab", { name: tEn("writingTabTriad") }));
      await user.selectOptions(
        screen.getByLabelText(new RegExp(`^${tEn("triadStage")}`)),
        "final",
      );
      await user.type(
        screen.getByLabelText(tEn("triadCleanRevision")),
        "clean.docx",
      );
      await user.type(
        screen.getByLabelText(tEn("triadTrackChangeFinal")),
        "tracked.docx",
      );
      await user.type(
        screen.getByLabelText(tEn("triadResponsePath")),
        "response.md",
      );
      await user.click(
        screen.getByRole("button", { name: tEn("triadSubmit") }),
      );

      await waitFor(() =>
        expect(onSaved).toHaveBeenCalledWith(tEn("triadUpdated")),
      );
      expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/projects/proj-v170/triad");
      expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
        stage: "final",
        clean_revision: "clean.docx",
        track_change_final: "tracked.docx",
        response: "response.md",
      });
      expect(screen.getByText(tEn("triadFindings"))).toBeVisible();

      // 3. Scoped Multi-Block Pass tab -> prepare then verify-reply
      await user.click(
        screen.getByRole("tab", { name: tEn("writingTabScopedPass") }),
      );
      await user.selectOptions(
        screen.getByLabelText(tEn("scopedPassMode")),
        "revise",
      );
      await user.selectOptions(
        screen.getByLabelText(tEn("scopedVerificationMode")),
        "strict_preservation",
      );
      await user.type(
        screen.getByLabelText(tEn("scopedTargetBlocks")),
        "B2, B3",
      );
      await user.type(
        screen.getByLabelText(tEn("scopedFrozenBlocks")),
        "B1",
      );
      await user.click(screen.getByLabelText(tEn("scopedOutboundGuard")));
      await user.click(
        screen.getByRole("button", { name: tEn("scopedPassSubmit") }),
      );

      await waitFor(() =>
        expect(onSaved).toHaveBeenCalledWith(tEn("scopedPassUpdated")),
      );
      expect(fetchMock.mock.calls[2][0]).toBe(
        "/api/v1/projects/proj-v170/scoped-pass",
      );
      expect(JSON.parse(String(fetchMock.mock.calls[2][1]?.body))).toEqual({
        mode: "revise",
        verification_mode: "strict_preservation",
        target_blocks: ["B2", "B3"],
        frozen_blocks: ["B1"],
        outbound_guard: true,
      });

      // pass_dir is auto-populated from prepare result for subsequent verify-reply
      expect(screen.getByLabelText(tEn("scopedPassDir"))).toHaveValue(
        ".research/projects/proj-v170/writing_passes/pass-01",
      );
      await user.type(
        screen.getByLabelText(tEn("scopedVerifyReply")),
        "reply.md",
      );
      await user.click(
        screen.getByRole("button", { name: tEn("scopedPassSubmit") }),
      );

      await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
      expect(JSON.parse(String(fetchMock.mock.calls[3][1]?.body))).toMatchObject({
        pass_dir: ".research/projects/proj-v170/writing_passes/pass-01",
        verify_reply: "reply.md",
      });
    });
  });

  describe("3. Submission Readiness & Human-Gated Waivers", () => {
    const initialReadiness: SubmissionReadinessResponse = {
      ok: true,
      project_id: "proj-v170",
      verdict: "not_ready",
      blocking_count: 1,
      warning_count: 1,
      waived_count: 0,
      snapshot_fingerprint: "fp-1234567890",
      checks: [
        {
          id: "bind-current",
          category: "manuscript_binding",
          title: "Manuscript state bound and aligned",
          status: "pass",
          detail: "manuscript_state.json matches registered artifacts.",
          waivable: true,
        },
        {
          id: "delivery-ready",
          category: "delivery_candidates",
          title: "Accepted delivery candidates",
          status: "block",
          detail: "No current accepted delivery bundle candidates found.",
          waivable: true,
        },
        {
          id: "paper-claims",
          category: "paper_memory",
          title: "Paper memory claims verified",
          status: "warn",
          detail: "1 claim has status: gap.",
          waivable: true,
        },
        {
          id: "bib-doi",
          category: "bibliography",
          title: "Bibliography & DOI verification",
          status: "pass",
          detail: "All 5 cited sources have verified DOIs.",
          waivable: true,
        },
        {
          id: "run-confirmatory",
          category: "run_receipts",
          title: "Confirmatory run receipts",
          status: "pass",
          detail: "2 confirmatory runs recorded.",
          waivable: true,
        },
      ],
      waivers: [],
      publication_authorized: false,
      semantic_acceptance: "not_performed",
    };

    const waivedReadiness: SubmissionReadinessResponse = {
      ...initialReadiness,
      verdict: "ready_with_waivers",
      blocking_count: 0,
      warning_count: 1,
      waived_count: 1,
      checks: initialReadiness.checks.map((c) =>
        c.id === "delivery-ready"
          ? {
              ...c,
              status: "waived",
              original_status: "block",
              waiver: {
                actor: "Dr. Chen",
                rationale: "Submitting camera-ready directly via Overleaf.",
                snapshot_fingerprint: "fp-1234567890",
                recorded_at: "2026-12-02T17:00:00Z",
              },
            }
          : c,
      ),
      waivers: [
        {
          check_id: "delivery-ready",
          actor: "Dr. Chen",
          rationale: "Submitting camera-ready directly via Overleaf.",
          snapshot_fingerprint: "fp-1234567890",
          status: "active",
        },
      ],
    };

    it("renders Submission Readiness separated from DeliveryPanel in Review view and gates waivers on human token", async () => {
      const user = userEvent.setup();
      const tZh = translator("zh-TW");
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(initialReadiness));
      vi.stubGlobal("fetch", fetchMock);

      const { container } = render(
        <ProjectPages
          detail={baseDetail}
          workspace={baseWorkspace}
          page="review"
          locale="zh-TW"
          t={tZh}
          onSaved={vi.fn().mockResolvedValue(undefined)}
          navigate={vi.fn()}
        />,
      );

      const readinessWrapper = container.querySelector("#review-submission-readiness");
      const deliveryWrapper = container.querySelector("#review-local-delivery");
      expect(readinessWrapper).toBeTruthy();
      expect(deliveryWrapper).toBeTruthy();
      expect(
        readinessWrapper!.compareDocumentPosition(deliveryWrapper!) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();

      expect(await screen.findByText(tZh("submissionReadinessTitle"))).toBeVisible();
      expect(screen.getByText(tZh("waiverHumanUnavailable"))).toBeVisible();

      await user.click(
        screen.getByRole("button", { name: tZh("loadSubmissionReadiness") }),
      );
      expect(await screen.findByText(tZh("readinessVerdictNotReady"))).toBeVisible();
      expect(screen.getByText(tZh("readinessPublicationUnauthorized"))).toBeVisible();
      expect(screen.getByText(tZh("readinessCategoryManuscriptBinding"))).toBeVisible();
      expect(screen.getByText(tZh("readinessCategoryDeliveryCandidates"))).toBeVisible();
      expect(screen.getByText(tZh("readinessCategoryPaperMemory"))).toBeVisible();
      expect(screen.getByText(tZh("readinessCategoryBibliography"))).toBeVisible();
      expect(screen.getByText(tZh("readinessCategoryRunReceipts"))).toBeVisible();

      // Without human token, Record waiver buttons are disabled
      const waiverButtons = screen.getAllByRole("button", {
        name: tZh("recordWaiverBtn"),
      });
      expect(waiverButtons.length).toBeGreaterThan(0);
      for (const btn of waiverButtons) {
        expect(btn).toBeDisabled();
      }
    });

    it("records and removes human-gated waivers and refreshes readiness verdict", async () => {
      setMeta("research-hub-human-token", "v170-human-token");
      const user = userEvent.setup();
      const tEn = translator("en");
      const onSaved = vi.fn().mockResolvedValue(undefined);
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(jsonResponse(initialReadiness))
        .mockResolvedValueOnce(
          jsonResponse({ ok: true, readiness: waivedReadiness }),
        )
        .mockResolvedValueOnce(
          jsonResponse({ ok: true, readiness: initialReadiness }),
        );
      vi.stubGlobal("fetch", fetchMock);

      render(
        <SubmissionReadinessPanel
          projectId="proj-v170"
          t={tEn}
          onSaved={onSaved}
        />,
      );

      await user.click(
        screen.getByRole("button", { name: tEn("loadSubmissionReadiness") }),
      );
      expect(await screen.findByText(tEn("readinessVerdictNotReady"))).toBeVisible();

      // Open waiver form on the blocked delivery-ready check
      const deliveryCategory = screen.getByRole("region", {
        name: tEn("readinessCategoryDeliveryCandidates"),
      });
      await user.click(
        within(deliveryCategory).getByRole("button", {
          name: tEn("recordWaiverBtn"),
        }),
      );

      await user.type(
        within(deliveryCategory).getByLabelText(
          new RegExp(`^${tEn("waiverActorLabel")}`),
        ),
        "Dr. Chen",
      );
      await user.type(
        within(deliveryCategory).getByLabelText(
          new RegExp(`^${tEn("waiverRationaleLabel")}`),
        ),
        "Submitting camera-ready directly via Overleaf.",
      );
      const submitBtns = within(deliveryCategory).getAllByRole("button", {
        name: tEn("recordWaiverBtn"),
      });
      await user.click(submitBtns[submitBtns.length - 1]);

      await waitFor(() =>
        expect(onSaved).toHaveBeenCalledWith(tEn("waiverRecorded")),
      );
      expect(fetchMock.mock.calls[1][0]).toBe(
        "/api/v1/projects/proj-v170/submission-waiver",
      );
      expect(fetchMock.mock.calls[1][1].headers["X-Human-Token"]).toBe(
        "v170-human-token",
      );
      expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
        action: "record",
        check_id: "delivery-ready",
        actor: "Dr. Chen",
        rationale: "Submitting camera-ready directly via Overleaf.",
        snapshot_fingerprint: "fp-1234567890",
      });

      expect(
        await screen.findByText(tEn("readinessVerdictReadyWithWaivers")),
      ).toBeVisible();
      expect(screen.getByText("Dr. Chen")).toBeVisible();
      expect(
        screen.getByText("Submitting camera-ready directly via Overleaf."),
      ).toBeVisible();

      // Remove waiver
      await user.click(
        within(deliveryCategory).getByRole("button", {
          name: tEn("removeWaiverBtn"),
        }),
      );
      await waitFor(() =>
        expect(onSaved).toHaveBeenCalledWith(tEn("waiverRemoved")),
      );
      expect(JSON.parse(String(fetchMock.mock.calls[2][1]?.body))).toEqual({
        action: "remove",
        check_id: "delivery-ready",
      });
      expect(
        await screen.findByText(tEn("readinessVerdictNotReady")),
      ).toBeVisible();
    });

    it("hides Record waiver when waivable=false and lets users remove stale waivers", async () => {
      setMeta("research-hub-human-token", "v170-human-token");
      const user = userEvent.setup();
      const tEn = translator("en");
      const onSaved = vi.fn().mockResolvedValue(undefined);
      const staleReadiness: SubmissionReadinessResponse = {
        ...initialReadiness,
        snapshot_fingerprint: "fp-new",
        checks: [
          {
            id: "waivers.integrity",
            category: "manuscript_binding",
            title: "Submission waivers store integrity",
            status: "block",
            detail: "Non-waivable integrity block.",
            waivable: false,
          },
          ...initialReadiness.checks.filter((c) => c.id !== "bind-current"),
          {
            id: "waiver.stale.delivery-ready",
            category: "delivery_candidates",
            title: "Stale waiver for delivery-ready",
            status: "warn",
            detail: "Stored waiver was recorded against an older snapshot.",
            waivable: false,
          },
        ],
        waivers: [
          {
            check_id: "delivery-ready",
            actor: "Dr. Chen",
            rationale: "Old rationale",
            snapshot_fingerprint: "fp-old",
            status: "stale",
          },
        ],
      };

      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(jsonResponse(staleReadiness))
        .mockResolvedValueOnce(jsonResponse({ ok: true, readiness: initialReadiness }));
      vi.stubGlobal("fetch", fetchMock);

      render(
        <SubmissionReadinessPanel
          projectId="proj-v170"
          t={tEn}
          onSaved={onSaved}
        />,
      );

      await user.click(
        screen.getByRole("button", { name: tEn("loadSubmissionReadiness") }),
      );
      expect(await screen.findByText("Non-waivable integrity block.")).toBeVisible();

      const bindingCategory = screen.getByRole("region", {
        name: tEn("readinessCategoryManuscriptBinding"),
      });
      expect(
        within(bindingCategory).queryByRole("button", {
          name: tEn("recordWaiverBtn"),
        }),
      ).toBeNull();

      const deliveryCategory = screen.getByRole("region", {
        name: tEn("readinessCategoryDeliveryCandidates"),
      });
      expect(within(deliveryCategory).getByText(tEn("readinessWaiverStale"))).toBeVisible();
      expect(within(deliveryCategory).getByText("Dr. Chen")).toBeVisible();
      await user.click(
        within(deliveryCategory).getByRole("button", {
          name: tEn("removeWaiverBtn"),
        }),
      );
      await waitFor(() =>
        expect(onSaved).toHaveBeenCalledWith(tEn("waiverRemoved")),
      );
      expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
        action: "remove",
        check_id: "delivery-ready",
      });
    });
  });

  describe("4. i18n completeness for v1.7.0", () => {
    it("includes non-empty zh-TW translations for all keys and localizes readiness categories", () => {
      const tZh = translator("zh-TW");
      for (const key of Object.keys(en) as (keyof typeof en)[]) {
        expect(typeof zhTW[key]).toBe("string");
        expect(zhTW[key].trim().length).toBeGreaterThan(0);
      }
      expect(readinessCategoryLabel("manuscript_binding", tZh)).toBe(
        "文稿狀態綁定",
      );
      expect(readinessCategoryLabel("run_receipts", tZh)).toBe("執行收據");
      expect(readinessCategoryLabel("custom_pillar", tZh)).toBe("custom_pillar");
    });
  });
});
