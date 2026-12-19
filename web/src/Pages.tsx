import { ImportCheck } from "./ImportCheck";
import { PaperImport } from "./PaperImport";
import { PaperMemory, paperFile, paperLabels } from "./PaperMemory";
import { ClaimReview } from "./ClaimReview";
import { LibraryCollection } from "./LibraryCollection";
import {
  inspectQuickPasteInput,
  parseQuickPasteInput,
  SourceEntryForm,
  type ParsedBibtexSource,
  type ParsedDoiQuickPaste,
  type QuickPasteResult,
} from "./SourceEntryForm";
export {
  inspectQuickPasteInput,
  parseQuickPasteInput,
  type ParsedBibtexSource,
  type ParsedDoiQuickPaste,
  type QuickPasteResult,
};
import { buildShortCiteKeyMap, formatShortCiteKey } from "./citations";
import { applySourceCurations, buildLiteratureSummaryStats, categoryName, latestScreeningMap, readingScopeTone, type ScopeTone } from "./LiteratureLibrary";
import {
  claimEvidenceProgress,
  eligibleClaimSources,
  EvidenceBlindSpotRadar,
  ResearchStageStepper,
} from "./VisualInsights";
import { SmartVisualStudio } from "./SmartSynthesisCharts";
import { DiscoveryPanel } from "./Discovery";
import { ComposerSessions } from "./composerSession";
import { artifactReference } from "./sourceStorage";
import { linkedSourceArtifact, sourceArtifactLabels } from "./sourceArtifact";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  addProjectDependency,
  api,
  getProjectDependencies,
  removeProjectDependency,
  safeSourceUrl,
  segment,
} from "./api";
import {
  Disclosure,
  EmptyState,
  ErrorMessage,
  InspectJson,
  MutationForm,
  Panel,
  ReadText,
  SmallLabel,
  SourceLink,
  StatusBadge,
  type FieldSpec,
} from "./components";
import {
  nextOperation,
  operationLabel,
  pickLocale,
  statusLabel,
  type Translate,
  type MessageKey,
} from "./i18n";
import { TaskCard, TaskComposer } from "./Tasks";
import { deferPanel } from "./deferPanel";
import { WorkspaceHygieneCard } from "./WorkspaceHygieneCard";
import { ReturningWork } from "./ReturningWork";
import { AbstractDraftComposer } from "./AbstractDraft";
import { TextIntakeForm } from "./TextIntakeForm";
import {
  TextIntakeRecoveryPanel,
  useTextIntakeRecovery,
} from "./TextIntakeRecovery";
import type { SavedText } from "./textIntake";
import {
  PreparationRecoveryPanel,
  usePreparationRecovery,
} from "./PrepareRecovery";
import type {
  IntegrationLiveState,
  Locale,
  Operation,
  Page,
  ProjectDetail,
  ResearchRecord,
  SearchResult,
  Workspace,
  Task,
} from "./types";

const ManuscriptTools = deferPanel(
  () => import("./ManuscriptTools").then((module) => module.ManuscriptTools),
);
const SubmissionReadinessPanel = deferPanel(
  () => import("./Delivery").then((module) => module.SubmissionReadinessPanel),
);
const DeliveryPanel = deferPanel(
  () => import("./Delivery").then((module) => module.DeliveryPanel),
);

export interface RecoveredPreparation {
  task: Task;
  workspaceInstance: string;
}

export interface RecoveredText {
  savedText: SavedText;
  workspaceInstance: string;
}
export type RecoveredWork = RecoveredPreparation | RecoveredText;

export interface PagesProps {
  evidenceTarget?: string;
  discoveryArtifact?: string | null;
  invalidDiscoveryLink?: boolean;
  composerSessions?: ComposerSessions;
  navigationEpoch?: { current: number };
  detail: ProjectDetail;
  workspace: Workspace;
  liveIntegrations?: IntegrationLiveState;
  page: Page;
  observationRevision?: number;
  categoryHost?: HTMLElement | null;
  locale?: Locale;
  externalPaperRequest?: {
    projectId: string;
    sourceId?: string;
    archived?: boolean;
    mode?: "split" | "table" | "matrix" | "timeline";
    category?: string;
    year?: string;
    scope?: ScopeTone;
    organization?: "all" | "included" | "excluded" | "unscreened";
    nonce: number;
  } | null;
  t: Translate;
  onSaved: (message: string, recovered?: RecoveredWork) => Promise<void>;
  onOpenSetup?: () => void;
  navigate: (page: Page, focusId?: string) => void;
  inspectorDockedOpen?: boolean;
  onSelectedSourceChange?: (sourceId: string | null) => void;
  onVisibleSourcesChange?: (visibleIds: string[]) => void;
  onLiteratureViewModeChange?: (
    mode: "split" | "table" | "matrix" | "timeline",
  ) => void;
  requestedLiteratureView?: {
    view: "split" | "table" | "matrix" | "timeline";
    nonce: number;
  } | null;
}
const textValue = (value: unknown) => String(value ?? "");

function normalizeCanonicalScope(raw: unknown): string {
  if (typeof raw !== "string") return "";
  const trimmed = raw.trim();
  const key = trimmed.toLowerCase().replace(/[\s_]+/g, "-");
  if (key === "abstract-only" || key === "abstract") return "abstract-only";
  if (key === "metadata-only" || key === "metadata") return "metadata-only";
  if (key === "fulltext" || key === "full-text" || key === "full") return "full-text";
  return trimmed;
}

function ManualAddSourceForm({
  projectId,
  t,
  onSave,
}: {
  projectId: string;
  t: Translate;
  onSave: (data: Record<string, unknown>) => Promise<void>;
}) {
  return (
    <SourceEntryForm
      projectId={projectId}
      t={t}
      idPrefix={`manual-add-${projectId}`}
      showSavedNote={true}
      resetOnSave={true}
      onSubmitSource={(payload) => onSave(payload as unknown as Record<string, unknown>)}
    />
  );
}

// Preserve drafts and scroll positions after a visit. Do not build the DOM
// or start effects for a different page just to hide it on initial load.
function WorkspacePage({ active, children }: { active: boolean; children: () => ReactNode }) {
  const [visited, setVisited] = useState(active);
  if (active && !visited) setVisited(true);
  if (!active && !visited) return null;
  return <div hidden={!active} className="page-content">{children()}</div>;
}

export function ProjectPages({
  evidenceTarget,
  discoveryArtifact = null,
  invalidDiscoveryLink = false,
  composerSessions: providedSessions,
  navigationEpoch: providedEpoch,
  detail,
  workspace,
  liveIntegrations,
  page,
  observationRevision = 0,
  categoryHost = null,
  locale,
  externalPaperRequest = null,
  t,
  onSaved,
  onOpenSetup,
  navigate: parentNavigate,
  inspectorDockedOpen,
  onSelectedSourceChange,
  onVisibleSourcesChange,
  onLiteratureViewModeChange,
  requestedLiteratureView,
}: PagesProps) {
  const file = paperFile(detail.paper_authority);
  const [claimLimit, setClaimLimit] = useState(20);
  // A direct jump can land beyond the initial batch. Keep its editor mounted
  // even after a second jump, without rendering all intervening cards.
  const [revealed, setRevealed] = useState<Set<string>>(() => new Set(evidenceTarget ? [evidenceTarget] : []));
  if (evidenceTarget && !revealed.has(evidenceTarget)) {
    setRevealed(new Set(revealed).add(evidenceTarget));
  }
  const localEpoch = useRef(0);
  const navigationEpoch = providedEpoch ?? localEpoch;
  const [localSessions] = useState(() => new ComposerSessions());
  const composerSessions = providedSessions ?? localSessions;
  const composerScope = composerSessions.scope(workspace);
  const navigate: PagesProps["navigate"] = (...args) => {
    navigationEpoch.current++;
    parentNavigate(...args);
  };
  const recovery = usePreparationRecovery(
    detail.project.id,
    workspace.capabilities.prepare_reconciliation,
    detail.tasks,
    async (task, key) => {
      composerSessions.settlePreparation(
        composerScope,
        detail.project.id,
        key,
        task.id,
      );
      await onSaved(t("taskCreated"), {
        task,
        workspaceInstance:
          workspace.capabilities.prepare_reconciliation!.workspace_instance_id,
      });
    },
    (key) =>
      composerSessions.settlePreparation(composerScope, detail.project.id, key),
  );
  const intake = useTextIntakeRecovery(
    detail.project.id,
    workspace.capabilities.text_intake,
    detail,
    async (savedText) => {
      await onSaved(t("saved"), {
        savedText,
        workspaceInstance:
          workspace.capabilities.text_intake!.workspace_instance_id,
      });
    },
  );
  const [catalogToolsOpen, setCatalogToolsOpen] = useState(false);
  const [catalogToolsMounted, setCatalogToolsMounted] = useState(false);
  useEffect(() => {
    if (catalogToolsOpen) setCatalogToolsMounted(true);
  }, [catalogToolsOpen]);
  const catalogAdvancedRef = useRef<HTMLDivElement>(null);
  const [addedSearchIds, setAddedSearchIds] = useState<string[]>([]);
  const [intakeOpen, setIntakeOpen] = useState(false);
  const [intakeIntent, setIntakeIntent] = useState(0);
  const [prepareIntent, setPrepareIntent] = useState(0);
  const [dependencies, setDependencies] = useState<
    import("./types").ArtifactDependency[]
  >([]);
  const [depLoading, setDepLoading] = useState(false);
  const [depBusy, setDepBusy] = useState(false);
  const [depError, setDepError] = useState<string | null>(null);
  const [bootstrapQuery, setBootstrapQuery] = useState(detail.project.title);
  const [bootstrapBusy, setBootstrapBusy] = useState(false);
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);
  const [depForm, setDepForm] = useState({
    upstream_kind: "artifact",
    upstream_id: "",
    downstream_kind: "figure",
    downstream_id: "",
    relation: "derived_from",
    note: "",
  });

  useEffect(() => {
    setBootstrapQuery(detail.project.title);
    setBootstrapError(null);
  }, [detail.project.id]);

  useEffect(() => {
    setDependencies([]);
    if (page !== "design") return;
    let active = true;
    const ctrl = new AbortController();
    setDepLoading(true);
    setDepError(null);
    getProjectDependencies(detail.project.id, ctrl.signal)
      .then((res) => {
        if (active && res?.dependencies) {
          setDependencies(res.dependencies);
        }
      })
      .catch((err) => {
        if (!active || ctrl.signal.aborted) return;
        const msg = err instanceof Error ? err.message : String(err ?? "");
        const status = typeof err === "object" && err !== null && "status" in err ? (err as { status?: number }).status : undefined;
        /* Legacy/mocked project test endpoints that return 404 for /dependencies stay quiet; real errors surface. */
        if (status !== 404 && !msg.includes("(404)")) {
          setDepError(msg || "Failed to load dependencies");
        }
      })
      .finally(() => {
        if (active) setDepLoading(false);
      });
    return () => {
      active = false;
      ctrl.abort();
    };
  }, [page, detail.project.id, detail.stale_impact?.dependencies_digest]);
  const [sourceOpenVersion, setSourceOpenVersion] = useState(0);
  const [literatureViewRequest, setLiteratureViewRequest] = useState<{
    mode: "split" | "table" | "matrix" | "timeline";
    category?: string;
    year?: string;
    scope?: ScopeTone;
    organization?: "all" | "included" | "excluded" | "unscreened";
    sourceId?: string;
    archived?: boolean;
    nonce: number;
  }>({ mode: "split", nonce: 0 });
  const lastExternalPaperNonce = useRef(0);
  useEffect(() => {
    if (
      !externalPaperRequest ||
      externalPaperRequest.projectId !== detail.project.id ||
      externalPaperRequest.nonce <= lastExternalPaperNonce.current
    ) {
      return;
    }
    lastExternalPaperNonce.current = externalPaperRequest.nonce;
    setLiteratureViewRequest((prev) => ({
      mode: externalPaperRequest.mode ?? "split",
      ...(externalPaperRequest.category !== undefined
        ? { category: externalPaperRequest.category }
        : {}),
      ...(externalPaperRequest.year !== undefined
        ? { year: externalPaperRequest.year }
        : {}),
      ...(externalPaperRequest.scope !== undefined
        ? { scope: externalPaperRequest.scope }
        : {}),
      ...(externalPaperRequest.organization !== undefined
        ? { organization: externalPaperRequest.organization }
        : {}),
      ...(externalPaperRequest.sourceId !== undefined
        ? { sourceId: externalPaperRequest.sourceId }
        : {}),
      archived: externalPaperRequest.archived === true,
      nonce: prev.nonce + 1,
    }));
  }, [detail.project.id, externalPaperRequest]);
  function openLiteratureTable(category = "") {
    setLiteratureViewRequest((prev) => ({
      mode: "table",
      category,
      nonce: prev.nonce + 1,
    }));
    navigate("literature");
  }
  function openLiteratureByYear(year: string) {
    setLiteratureViewRequest((prev) => ({
      mode: "split",
      year,
      nonce: prev.nonce + 1,
    }));
    navigate("literature");
  }
  function openLiteratureByScope(
    scope?: ScopeTone,
    organization?: "included" | "excluded" | "unscreened",
  ) {
    setLiteratureViewRequest((prev) => ({
      mode: "split",
      scope,
      organization,
      nonce: prev.nonce + 1,
    }));
    navigate("literature");
  }
  function openLiteratureSource(source: ResearchRecord) {
    setLiteratureViewRequest((prev) => ({
      mode: "split",
      sourceId: source.id,
      archived: source.data.archived === true,
      nonce: prev.nonce + 1,
    }));
    navigate("literature");
  }
  function openAddSourceTools() {
    setCatalogToolsOpen(true);
    requestAnimationFrame(() => {
      catalogAdvancedRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      catalogAdvancedRef.current
        ?.querySelector<HTMLElement>("textarea, input")
        ?.focus();
    });
  }
  function openSavedText(saved: SavedText) {
    setCatalogToolsOpen(true);
    setSourceOpenVersion((value) => value + 1);
    setIntakeOpen(false);
    setAbstractSourceId(saved.record.id);
    navigate("literature", "record-" + saved.record.id);
  }
  function linkedArtifact(record: ResearchRecord) {
    return linkedSourceArtifact(record, detail.artifacts, detail.project.id);
  }
  function savedPreview(record: ResearchRecord) {
    const artifact = linkedArtifact(record);
    const saved = intake.entries.find(
      (e) => e.saved?.record.id === record.id,
    )?.saved;
    return artifact?.current &&
      saved?.preview_status === "available" &&
      saved.preview?.sha256 === artifact.sha256
      ? saved.preview
      : undefined;
  }
  const [operation, setOperation] = useState<Operation>("frame");
  const [abstractSourceId, setAbstractSourceId] = useState<string | null>(null);
  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [searchWarnings, setSearchWarnings] = useState<string[]>([]);
  // Keep inputs to the library's selection, citation and search indexes
  // stable across UI-only renders, including projects with no curations.
  const records = useMemo(() => {
    const groups = new Map<string, ResearchRecord[]>();
    for (const record of detail.records) {
      const group = groups.get(record.kind);
      if (group) group.push(record);
      else groups.set(record.kind, [record]);
    }
    const empty: ResearchRecord[] = [];
    return (kind: string) => groups.get(kind) ?? empty;
  }, [detail.records]);
  const sources = records("source");
  const sourceById = useMemo(
    () => new Map(sources.map((item) => [item.id, item])),
    [sources],
  );
  const allCuratedSources = useMemo(
    () => applySourceCurations(sources, records("source_curation")),
    [sources, records],
  );
  const shortCiteKeyMap = useMemo(
    () => buildShortCiteKeyMap(allCuratedSources),
    [allCuratedSources],
  );
  const curatedActiveSources = useMemo(
    () => allCuratedSources.filter((item) => item.data.archived !== true),
    [allCuratedSources],
  );
  const { sourceOptions, sourceOptionLabelById } = useMemo(() => {
    const titleCounts = new Map<string, number>();
    for (const source of curatedActiveSources) {
      const label = textValue(source.data.title).trim();
      titleCounts.set(label, (titleCounts.get(label) ?? 0) + 1);
    }
    const baseSourceOptions = curatedActiveSources.map((source) => {
      const title = textValue(source.data.title).trim();
      const fallback =
        textValue(source.data.year || source.data.doi || source.data.locator).trim() ||
        source.id.slice(0, 6);
      const label = !title
        ? source.id
        : (titleCounts.get(title) ?? 0) > 1
          ? `${title} (${fallback})`
          : title;
      return { source, title, label };
    });
    const baseCounts = new Map<string, number>();
    for (const option of baseSourceOptions) {
      baseCounts.set(option.label, (baseCounts.get(option.label) ?? 0) + 1);
    }
    const refinedSourceOptions = baseSourceOptions.map(({ source, title, label }) => {
      if ((baseCounts.get(label) ?? 0) <= 1) {
        return { source, label };
      }
      const detailPart = [
        textValue(source.data.year).trim(),
        textValue(source.data.doi || source.data.locator).trim() || source.id.slice(0, 6),
      ]
        .filter(Boolean)
        .join(" · ");
      return { source, label: `${title || source.id} (${detailPart})` };
    });
    const refinedCounts = new Map<string, number>();
    for (const option of refinedSourceOptions) {
      refinedCounts.set(option.label, (refinedCounts.get(option.label) ?? 0) + 1);
    }
    const nextOptions = refinedSourceOptions.map(({ source, label }) => ({
      value: source.id,
      label: (refinedCounts.get(label) ?? 0) > 1 ? `${label} · ${source.id.slice(0, 6)}` : label,
    }));
    return {
      sourceOptions: nextOptions,
      sourceOptionLabelById: new Map(nextOptions.map((option) => [option.value, option.label])),
    };
  }, [curatedActiveSources]);
  const next = nextOperation(detail);
  const reviewByLink = useMemo(() => {
    const map = new Map<string, NonNullable<ProjectDetail["claim_reviews"]>[number]>();
    for (const entry of detail.claim_reviews ?? []) map.set(entry.claim_id + "/" + entry.source_id, entry);
    return map;
  }, [detail.claim_reviews]);
  const claimProgress = useMemo(
    () => claimEvidenceProgress(
      records("claim"), allCuratedSources,
      detail.stale_impact, detail.stage_gates, reviewByLink, records("screening"),
    ),
    [records, allCuratedSources, detail.stale_impact, detail.stage_gates, reviewByLink],
  );
  const inspectClaim = next.operation !== "frame" && claimProgress.firstReviewId;
  const pending =
    detail.tasks.find((task) => task.status === "awaiting_human") ??
    detail.tasks.find((task) => ["running", "blocked"].includes(task.status));
  const needSources = records("question").length > 0 && sources.length === 0;
  const recordFields = (names: string[], labels?: MessageKey[]): FieldSpec[] =>
    names.map((name, index) => ({
      name,
      label: t(labels?.[index] ?? (name as MessageKey)),
      textarea: true,
    }));
  async function saveRecord(
    kind: string,
    data: Record<string, unknown>,
  ): Promise<ResearchRecord | undefined> {
    const res = await api<{ ok: true; record?: ResearchRecord }>(
      `/projects/${segment(detail.project.id)}/records`,
      {
        kind,
        data,
      },
    );
    await onSaved(t("saved"));
    return res?.record;
  }
  async function createHandoffTask(payload: {
    operation: "synthesize" | "frame";
    instructions: string;
    selected_source_ids?: string[];
    skill?: string;
  }) {
    const body: Record<string, unknown> = {
      operation: payload.operation,
      mode: "handoff",
      instructions: payload.instructions,
    };
    if (payload.selected_source_ids?.length) {
      body.selected_source_ids = payload.selected_source_ids;
    }
    if (payload.skill) {
      body.skill = payload.skill;
    }
    const response = await api<{ ok: true; task: Task }>(
      `/projects/${segment(detail.project.id)}/tasks`,
      body,
    );
    await onSaved(t("taskCreated"));
    return { id: response.task.id };
  }
  const genericForm = (
    kind: string,
    fields: FieldSpec[],
    submit: MessageKey,
    extra: Record<string, unknown> = {},
  ) => (
    <MutationForm
      t={t}
      fields={fields}
      submit={t(submit)}
      onSubmit={async (data) => {
        await saveRecord(kind, { ...Object.fromEntries(data), ...extra });
      }}
    />
  );
  function recordList(
    items: ResearchRecord[],
    empty: MessageKey,
    render: (record: ResearchRecord) => ReactNode,
  ) {
    return items.length ? (
      <div className="record-list">
        {items.map((record) => (
          <article
            className="research-record"
            key={record.id}
            id={`record-${record.id}`}
            tabIndex={-1}
          >
            {render(record)}
          </article>
        ))}
      </div>
    ) : (
      <EmptyState>{t(empty)}</EmptyState>
    );
  }
  const artifactPanel = (
    <Panel
      title={t("artifacts")}
      meta={<span className="count">{detail.artifacts.length}</span>}
    >
      {detail.artifacts.length ? (
        <div className="file-list">
          {detail.artifacts.map((artifact) => (
            <article key={artifact.id} className="file-row">
              <span className="file-icon" aria-hidden="true">
                ↳
              </span>
              <div>
                <SmallLabel>
                  {artifact.role in roleLabels
                    ? t(roleLabels[artifact.role])
                    : artifact.role}
                </SmallLabel>
                <p className="file-path">{artifactReference(artifact)}</p>
              </div>
              <span
                className={`badge ${artifact.current ? "neutral" : "warn"}`}
              >
                {artifact.current ? t("current") : t("changed")}
              </span>
            </article>
          ))}
        </div>
      ) : (
        <EmptyState>{t("noArtifacts")}</EmptyState>
      )}
      <Disclosure title={t("registerArtifact")}>
        <MutationForm
          t={t}
          submit={t("registerArtifact")}
          fields={[
            { name: "path", label: t("filePath"), hint: t("filePathHint") },
            {
              name: "role",
              label: t("fileRole"),
              options: Object.entries(roleLabels).map(([value, key]) => ({
                value,
                label: t(key),
              })),
            },
          ]}
          onSubmit={async (data) => {
            await api(
              `/projects/${segment(detail.project.id)}/artifacts`,
              Object.fromEntries(data),
            );
            await onSaved(t("saved"));
          }}
        />
      </Disclosure>
    </Panel>
  );

  const selectedDiscovery = Boolean(discoveryArtifact || invalidDiscoveryLink);
  const discoveryPanel = <DiscoveryPanel projectId={detail.project.id}
    artifacts={detail.artifacts} selected={discoveryArtifact}
    invalid={invalidDiscoveryLink} active={page === "literature"} t={t} />;
  return (
    <>
      <TextIntakeRecoveryPanel
        recovery={intake}
        t={t}
        onOpen={openSavedText}
        onSeparate={() => {
          if (intake.blocked) return;
          setCatalogToolsOpen(true);
          setIntakeIntent((v) => v + 1);
          setIntakeOpen(true);
          navigate("literature");
        }}
      />
      <PreparationRecoveryPanel
        recovery={recovery}
        onSeparate={() => {
          if (recovery.blocked) return;
          setCatalogToolsOpen(true);
          setPrepareIntent((v) => v + 1);
          navigate("literature");
        }}
        t={t}
        onReview={(taskId) => navigate("review", `review-task-${taskId}`)}
      />
      <WorkspacePage active={page === "overview"}>{() => <>
        {file && <button className="button secondary small" type="button" onClick={() => navigate("evidence")}>
          {paperLabels(locale).open} · claims.yml
        </button>}
        {page === "overview" &&
          (() => {
            const staleCount = detail.stale_impact?.stale_count ?? 0;
            const gateBlockers = detail.stage_gates?.blocking_reasons ?? [];
            if (staleCount === 0 && gateBlockers.length === 0) return null;
            return (
              <details className="p1-stale-banner">
                <summary>
                  <span className="p1-banner-left">
                    <span className="badge stale-amber">{t("staleNeedsReview")}</span>
                    <span>
                      {t("staleBannerTitle")} — {t("staleBannerDetail")}{" "}
                      <strong>{staleCount + gateBlockers.length}</strong>{" "}
                      {t("staleBannerItemsUnit")}
                    </span>
                  </span>
                </summary>
                <div className="p1-stale-banner-body">
                  {(detail.stale_impact?.stale_nodes ?? []).map((node) => (
                    <div key={`${node.kind}:${node.id}`} className="p1-dep-row">
                      <code>{node.kind}:{node.id}</code>
                      <span className="small muted">{node.triggers.join(", ")}</span>
                    </div>
                  ))}
                  {gateBlockers.map((reason) => (
                    <div key={reason} className="p1-dep-row">
                      <span className="badge warn">{t("gateBlocked")}</span>
                      <span className="small muted">{reason}</span>
                    </div>
                  ))}
                </div>
              </details>
            );
          })()}
        {page === "overview" && (
          <ResearchStageStepper
            sources={curatedActiveSources}
            screenings={records("screening")}
            claims={records("claim")}
            outlines={records("outline")}
            manuscript={detail.manuscript}
            artifacts={detail.artifacts}
            warnings={detail.warnings}
            actions={detail.actions}
            tasks={detail.tasks}
            staleImpact={detail.stale_impact}
            stageGates={detail.stage_gates}
            progress={claimProgress}
            currentPage={page}
            locale={locale}
            onNavigate={(targetPage) => navigate(targetPage)}
          />
        )}
        <section className="next-step">
          <div className="next-step-copy">
            <SmallLabel>{t("nextStep")}</SmallLabel>
            <h2>
              {pending
                ? statusLabel(pending.status, t)
                : needSources
                  ? t("search")
                  : inspectClaim ? t("audit") : t(operationLabel(next.operation))}
            </h2>
            <p>
              {pending
                ? t("executionNote")
                : needSources
                  ? t("noSources")
                  : inspectClaim ? t("checkClaimHint") : t(next.hint)}
            </p>
          </div>
          <div className="next-step-actions">
            <button
              className="button primary small"
              onClick={() => {
                if (pending) navigate("review");
                else if (needSources) navigate("literature");
                else if (inspectClaim) navigate("evidence", `record-${inspectClaim}`);
                else {
                  setOperation(next.operation);
                  navigate("review");
                }
              }}
            >
              {pending
                ? t("viewReview")
                : needSources
                  ? t("viewLiterature")
                  : inspectClaim ? t("browseEvidence") : t("prepareTask")}
            </button>
          </div>
          {page === "overview" && curatedActiveSources.length === 0 && !pending && (
            <form
              className="bootstrap-starter"
              onSubmit={(event) => {
                event.preventDefault();
                const q = bootstrapQuery.trim();
                if (!q || bootstrapBusy) return;
                setBootstrapBusy(true);
                setBootstrapError(null);
                void api<{
                  ok: boolean;
                  added_count?: number;
                  notice?: string;
                  error?: string;
                }>(
                  `/projects/${encodeURIComponent(detail.project.id)}/bootstrap`,
                  { query: q, limit: 8 },
                )
                  .then(async (res) => {
                    if (!res.ok) {
                      setBootstrapError(
                        pickLocale(locale ?? "en", {
                          en:
                            res.error ||
                            "External search providers are temporarily unavailable.",
                          "zh-TW": "外部檢索服務暫時無法使用，請稍後再試。",
                          "zh-CN": "外部检索服务暂时不可用，请稍后再试。",
                        }),
                      );
                      return;
                    }
                    if (res.notice === "no_results") {
                      setBootstrapError(t("noResults"));
                      return;
                    }
                    await onSaved(
                      t("bootstrapAddedSummary").replace(
                        "{count}",
                        String(res.added_count ?? 0),
                      ),
                    );
                  })
                  .catch((err) =>
                    setBootstrapError(
                      pickLocale(locale ?? "en", {
                        en:
                          err instanceof Error && err.message
                            ? err.message
                            : "External search providers are temporarily unavailable.",
                        "zh-TW": "外部檢索服務暫時無法使用，請稍後再試。",
                        "zh-CN": "外部检索服务暂时不可用，请稍后再试。",
                      }),
                    ),
                  )
                  .finally(() => setBootstrapBusy(false));
              }}
            >
              <input
                type="text"
                value={bootstrapQuery}
                onChange={(e) => setBootstrapQuery(e.target.value)}
                placeholder={t("bootstrapTopicLabel")}
                aria-label={t("bootstrapTopicLabel")}
                maxLength={500}
                disabled={bootstrapBusy}
              />
              <button
                type="submit"
                className="button secondary small"
                disabled={bootstrapBusy || !bootstrapQuery.trim()}
              >
                {bootstrapBusy ? t("bootstrapRunning") : t("bootstrapEmptyAction")}
              </button>
              {bootstrapError && <p className="small muted">{bootstrapError}</p>}
            </form>
          )}
        </section>
        {page === "overview" && curatedActiveSources.length > 0 && (
          <SmartVisualStudio
            sources={curatedActiveSources}
            allSources={allCuratedSources}
            screenings={records("screening")}
            claims={records("claim")}
            outlines={records("outline")}
            locale={locale}
            selectedYear={literatureViewRequest.year}
            onSelectYear={openLiteratureByYear}
            onSelectScope={openLiteratureByScope}
            onSelectCategory={(cat) => openLiteratureTable(cat)}
            onNavigateLiterature={() => navigate("literature")}
            onNavigate={navigate}
            onSelectPaper={openLiteratureSource}
          />
        )}
        {page === "overview" &&
          (curatedActiveSources.length > 0 || records("claim").length > 0) && (
            <EvidenceBlindSpotRadar
              sources={allCuratedSources}
              screenings={records("screening")}
              claims={records("claim")}
              locale={locale}
              onNavigate={navigate}
              onOpenPaper={openLiteratureSource}
            />
          )}
        <div className="page-grid">
          <div className="main-column">
            <Panel title={t("projectBrief")}>
              <div className="brief">
                <SmallLabel>{t("goal")}</SmallLabel>
                <p className="goal-text">
                  {detail.project.goal || t("noGoal")}
                </p>
                <div className="question-block">
                  <SmallLabel>{t("researchQuestion")}</SmallLabel>
                  {records("question").length ? (
                    records("question").map((record) => (
                      <ReadText key={record.id} value={record.data.text} />
                    ))
                  ) : (
                    <p className="muted">{t("noQuestion")}</p>
                  )}
                </div>
              </div>
              <Disclosure title={t("addQuestion")}>
                {genericForm(
                  "question",
                  [{ name: "text", label: t("question"), textarea: true }],
                  "addQuestion",
                )}
              </Disclosure>
            </Panel>
            <Panel
              title={t("overviewLiteratureTitle")}
              meta={
                <button
                  type="button"
                  className="button secondary small"
                  onClick={() => openLiteratureTable("")}
                >
                  {t("overviewOpenMasterTable")} <span aria-hidden="true">→</span>
                </button>
              }
            >
              {(() => {
                const stats = buildLiteratureSummaryStats(
                  curatedActiveSources,
                  records("screening"),
                );
                if (!stats.total) {
                  return <EmptyState compact>{t("noSources")}</EmptyState>;
                }
                return (
                  <div className="overview-literature-summary">
                    <dl className="overview-lit-metrics">
                      <div>
                        <dt>{t("overviewTotalSources")}</dt>
                        <dd>{stats.total}</dd>
                      </div>
                      <div>
                        <dt>{t("overviewCategorized")}</dt>
                        <dd>{stats.categorized}</dd>
                      </div>
                      <div>
                        <dt>{t("overviewIncluded")}</dt>
                        <dd>{stats.included}</dd>
                      </div>
                      <div>
                        <dt>{t("overviewWithSummary")}</dt>
                        <dd>{stats.withSummary}</dd>
                      </div>
                    </dl>
                    <div className="overview-category-wrap">
                      <table className="overview-category-table">
                        <thead>
                          <tr>
                            <th scope="col">{t("catalogCategory")}</th>
                            <th scope="col">{t("overviewTotalSources")}</th>
                            <th scope="col">{t("overviewIncluded")}</th>
                            <th scope="col">{t("catalogTableAwaiting")}</th>
                            <th scope="col">{t("overviewWithSummary")}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {stats.groups.map((group) => (
                            <tr key={group.key}>
                              <td>
                                <button
                                  type="button"
                                  className="overview-cat-row-btn"
                                  onClick={() => openLiteratureTable(group.key)}
                                >
                                  <span>
                                    {group.isUnclassified
                                      ? t("catalogUnclassified")
                                      : categoryName(group.key, t)}
                                  </span>
                                  <span aria-hidden="true" className="overview-cat-arrow">
                                    →
                                  </span>
                                </button>
                              </td>
                              <td className="num">
                                <span className="overview-cat-count">{group.total}</span>
                                <span className="overview-cat-bar" aria-hidden="true">
                                  <span style={{ width: `${Math.max(6, Math.round((group.total / stats.total) * 100))}%` }} />
                                </span>
                              </td>
                              <td className="num">{group.included}</td>
                              <td className="num">{group.awaiting}</td>
                              <td className="num">{group.withSummary}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                );
              })()}
            </Panel>
            <ReturningWork detail={detail} t={t} navigate={navigate} />
          </div>
          <aside className="side-column">
            <Panel title={t("workbench")}>
              <dl className="inventory">
                <div>
                  <dt>{t("literature")}</dt>
                  <dd>
                    {curatedActiveSources.length}
                    <span>{t("sourceCount")}</span>
                  </dd>
                </div>
                <div>
                  <dt>{t("evidence")}</dt>
                  <dd>
                    {records("claim").length}
                    <span>{t("claimCount")}</span>
                  </dd>
                </div>
                <div>
                  <dt>{t("artifacts")}</dt>
                  <dd>
                    {detail.artifacts.length}
                    <span>{t("artifactCount")}</span>
                  </dd>
                </div>
              </dl>
            </Panel>
            <Readiness workspace={workspace} t={t} />
            <Panel title={t("hygieneTitle")}>
              <WorkspaceHygieneCard locale={locale} t={t} />
            </Panel>
          </aside>
        </div>
      </>}</WorkspacePage>

      <WorkspacePage active={page === "literature"}>{() => <>
        <LibraryCollection sources={sources} screenings={records("screening")} curations={records("source_curation")} claims={records("claim")} locale={locale} t={t} categoryHost={categoryHost}
          projectId={detail.project.id}
          projectTitle={detail.project.title}
          projectRevision={detail.revision}
          workspace={workspace} liveIntegrations={liveIntegrations}
          requestedView={literatureViewRequest}
          pageSuspended={page !== "literature"}
          onWorkingSummarySaved={() => onSaved(t("workingSummarySaved"))}
          onEvidenceLinked={() => onSaved(t("linkFullTextDone"))}
          observationRead={{projectId:detail.project.id, artifacts:detail.artifacts, active:page === "literature", revision:observationRevision}}
          onScreen={async (sourceId, decision, rationale) => {
            await saveRecord("screening", {source_id:sourceId, decision, rationale});
          }}
          onCurate={async (sourceId, curation) => {
            await saveRecord("source_curation", {source_id:sourceId, ...curation});
          }}
          onAddSource={async (source) => {
            const created = await saveRecord("source", {
              ...source,
              identity_status: "unverified",
            });
            if (created) openLiteratureSource(created);
          }}
          onCreateHandoffTask={createHandoffTask}
          onNavigateReview={(taskId) => navigate("review", taskId ? `review-task-${taskId}` : undefined)}
          onOpenSetup={onOpenSetup}
          onOpenAddTools={openAddSourceTools}
          inspectorDockedOpen={inspectorDockedOpen}
          onSelectedSourceChange={onSelectedSourceChange}
          onVisibleSourcesChange={onVisibleSourcesChange}
          onLiteratureViewModeChange={onLiteratureViewModeChange}
          requestedLiteratureView={requestedLiteratureView}
          onPrepare={(record) => {
            setCatalogToolsOpen(true);
            setIntakeOpen(false);
            setSourceOpenVersion((value) => value + 1);
            setAbstractSourceId(record.id);
            navigate("literature", "record-" + record.id);
          }} />
        {selectedDiscovery && discoveryPanel}
        <div ref={catalogAdvancedRef} className="catalog-advanced">
          <button
            type="button"
            className="catalog-advanced-toggle"
            aria-expanded={catalogToolsOpen}
            onClick={() => setCatalogToolsOpen((open) => !open)}
          >
            {t("catalogAdvanced")}
          </button>
          {(catalogToolsMounted || catalogToolsOpen) && (
            <div className="catalog-advanced-body" hidden={!catalogToolsOpen}>

        <Panel
          title={t("search")}
          className="search-panel"
          meta={
            <svg className="search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" aria-hidden="true" focusable="false">
              <circle cx="10.5" cy="10.5" r="6.5" />
              <path d="m15.5 15.5 4.5 4.5" />
            </svg>
          }
        >
          <MutationForm
            t={t}
            submit={t("searchAction")}
            reset={false}
            fields={[{ name: "query", label: t("searchQuery"), hint: t("searchPrivacy") }]}
            onSubmit={async (data) => {
              const value = await api<{
                ok: true;
                results: SearchResult[];
                warnings: string[];
              }>(`/projects/${segment(detail.project.id)}/search`, {
                query: data.get("query"),
                limit: 10,
              });
              setResults(value.results);
              setAddedSearchIds([]);
              setSearchWarnings(value.warnings ?? []);
              await onSaved(t("saved"));
            }}
          />
          {searchWarnings.map((warning, index) => (
            <p className="notice" key={index}>
              {warning}
            </p>
          ))}
          {results !== null && (() => {
            const normalizeDoi = (value: unknown) =>
              typeof value === "string"
                ? value.trim().replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, "").toLowerCase()
                : "";
            const normalizeLocator = (value: unknown) =>
              typeof value === "string" ? value.trim().replace(/\/+$/, "").toLowerCase() : "";
            const savedDois = new Set(curatedActiveSources.map((s) => normalizeDoi(s.data.doi)).filter(Boolean));
            const savedLocators = new Set(curatedActiveSources.map((s) => normalizeLocator(s.data.locator)).filter(Boolean));
            return (
            <section className="search-results">
              <h3>{t("searchResults")}</h3>
              {results.length ? (
                results.map((result) => {
                  const resultDoi = normalizeDoi(result.doi);
                  const resultLocator = normalizeLocator(result.locator);
                  const alreadyAdded =
                    addedSearchIds.includes(result.source_id) ||
                    (Boolean(resultDoi) && savedDois.has(resultDoi)) ||
                    (Boolean(resultLocator) && savedLocators.has(resultLocator));
                  return (
                  <div key={result.source_id} className="search-result">
                    <div>
                      <h4>{result.title}</h4>
                      <SourceLink locator={result.locator} />
                      <p className="small muted">{result.doi}</p>
                    </div>
                    {alreadyAdded ? (
                      <span className="badge good">✓ {t("searchAdded")}</span>
                    ) : (
                      <MutationForm
                        t={t}
                        fields={[]}
                        submit={t("addSource")}
                        onSubmit={async () => {
                          const sourceData: Record<string, unknown> = {
                            title: result.title,
                            locator: result.locator ?? "",
                            doi: result.doi ?? "",
                            identity_status: "unverified",
                          };
                          if (Array.isArray(result.authors) && result.authors.length > 0) {
                            sourceData.authors = result.authors;
                          }
                          if (
                            result.year !== undefined &&
                            result.year !== null &&
                            String(result.year).trim()
                          ) {
                            sourceData.year = String(result.year).trim();
                          }
                          const resolvedVenue = (result.venue ?? result.journal ?? "").trim();
                          if (resolvedVenue) {
                            sourceData.venue = resolvedVenue;
                          }
                          if (typeof result.journal === "string" && result.journal.trim()) {
                            sourceData.journal = result.journal.trim();
                          }
                          if (typeof result.abstract === "string" && result.abstract.trim()) {
                            sourceData.abstract = result.abstract.trim();
                          }
                          if (
                            typeof result.reading_scope === "string" &&
                            result.reading_scope.trim()
                          ) {
                            sourceData.reading_scope = normalizeCanonicalScope(result.reading_scope);
                          } else if (sourceData.abstract) {
                            sourceData.reading_scope = "abstract-only";
                          }
                          const created = await saveRecord("source", sourceData);
                          setAddedSearchIds((prev) =>
                            prev.includes(result.source_id) ? prev : [...prev, result.source_id],
                          );
                          if (created) {
                            openLiteratureSource(created);
                          }
                        }}
                      />
                    )}
                  </div>
                  );
                })
              ) : (
                <EmptyState compact>{t("noResults")}</EmptyState>
              )}
            </section>
            );
          })()}
        </Panel>
        {!selectedDiscovery && discoveryPanel}
        <div>
          <button
            className="button secondary"
            disabled={!intake.supported || intakeOpen}
            aria-describedby={!intake.supported ? "text-intake-unavailable" : undefined}
            onClick={() => {
              setIntakeOpen(true);
              setAbstractSourceId(null);
            }}
          >
            {t("intakeAdd")}
          </button>
          {!intake.supported && (
            <div>
              <p id="text-intake-unavailable" role="status">{t("intakeUnavailable")}</p>
              {workspace.capabilities.text_intake?.message && (
                <details>
                  <summary>{t("intakeDetails")}</summary>
                  <p>{workspace.capabilities.text_intake.message}</p>
                </details>
              )}
            </div>
          )}
        </div>
        {intakeOpen && (
          <TextIntakeForm
            key={intakeIntent}
            recovery={intake}
            t={t}
            onClose={() => setIntakeOpen(false)}
            onOpen={openSavedText}
          />
        )}

        <div className="page-grid">
          <Panel
            title={t("sources")}
            meta={<span className="count">{sources.length}</span>}
          >
            {recordList(sources, "noSources", (record) => (
              <>
                <div className="record-title">
                  <h3>{textValue(record.data.title)}</h3>
                  <span className="badge neutral">
                    {statusLabel(
                      textValue(record.data.identity_status || "unverified"),
                      t,
                    )}
                  </span>
                </div>
                {record.data.locator_kind === "local-copy" ? (
                  <p>{t("intakeLocalLocator")}</p>
                ) : (
                  <SourceLink locator={record.data.locator} />
                )}
                <p className="small muted">{textValue(record.data.doi)}</p>
                {record.data.intake != null && (
                  <p>
                    {t("intakeDeclaredScope")}:{" "}
                    {t(
                      record.data.reading_scope === "abstract"
                        ? "intakeScopeAbstract"
                        : "intakeScopeUnknown",
                    )}
                  </p>
                )}
                <button
                  className="button secondary"
                  onClick={() => {
                    navigationEpoch.current++;
                    setIntakeOpen(false);
                    setSourceOpenVersion((value) => value + 1);
                    setAbstractSourceId(record.id);
                  }}
                >
                  {t("abstractOpen")}
                </button>
                {abstractSourceId === record.id && (
                  <AbstractDraftComposer
                    key={JSON.stringify([composerScope, record.id])}
                    navigationEpoch={navigationEpoch}
                    sessions={composerSessions}
                    sessionKey={
                      composerScope.startsWith("invalid:")
                        ? undefined
                        : JSON.stringify([
                            composerScope,
                            detail.project.id,
                            record.id,
                          ])
                    }
                    projectId={detail.project.id}
                    source={record}
                    artifacts={detail.artifacts}
                    artifactLabels={sourceArtifactLabels(
                      detail.records,
                      detail.artifacts,
                      detail.project.id,
                      t,
                    )}
                    separateIntentVersion={prepareIntent}
                    restoreVersion={sourceOpenVersion}
                    initialArtifactId={linkedArtifact(record)?.id}
                    initialPreview={savedPreview(record)}
                    capability={workspace.capabilities.codex}
                    recovery={recovery}
                    t={t}
                    onReview={(taskId) =>
                      navigate(
                        "review",
                        taskId ? `review-task-${taskId}` : undefined,
                      )
                    }
                    onCancel={() => {
                      setAbstractSourceId(null);
                      navigate("literature", `record-${record.id}`);
                    }}
                    onPrepared={async () => {
                      await onSaved(t("taskCreated"));
                    }}
                  />
                )}
              </>
            ))}
            <Disclosure title={t("addSource")}>
              <ManualAddSourceForm
                projectId={detail.project.id}
                t={t}
                onSave={async (data) => {
                  const created = await saveRecord("source", data);
                  if (created) openLiteratureSource(created);
                }}
              />
            </Disclosure>
          </Panel>
        </div>
        <Panel title={t("screening")}>
            {recordList(records("screening"), "noScreening", (record) => {
              const source = sourceById.get(String(record.data.source_id));
              const scopeTone = source ? readingScopeTone(source) : "metadata";
              return (
                <>
                  <div className="record-title">
                    {source ? (
                      <h3>
                        {textValue(source.data.title).trim() ||
                          t("screeningSourceUntitled")}
                      </h3>
                    ) : (
                      <p>{t("screeningSourceUnavailable")}</p>
                    )}
                    <span className="badge neutral">
                      {statusLabel(textValue(record.data.decision), t)}
                    </span>
                  </div>
                  {source && (
                    <>
                      <p>
                        {t("intakeDeclaredScope")}:{" "}
                        {t(
                          scopeTone === "abstract"
                            ? "intakeScopeAbstract"
                            : scopeTone === "full"
                              ? "catalogFullTextDeclared"
                              : "intakeScopeUnknown",
                        )}
                      </p>
                      <button
                        className="button secondary"
                        onClick={() => {
                          setCatalogToolsOpen(true);
                          navigate("literature", `record-${source.id}`);
                        }}
                      >
                        {t("abstractReturnSource")}
                      </button>
                    </>
                  )}
                  <ReadText value={record.data.rationale} />
                </>
              );
            })}
            <Disclosure title={t("screenSource")}>
              <MutationForm
                t={t}
                submit={t("screenSource")}
                note={t("sourceHelp")}
                disabled={!curatedActiveSources.length}
                fields={[
                  {
                    name: "source_id",
                    label: t("source"),
                    options: sourceOptions,
                  },
                  {
                    name: "decision",
                    label: t("decision"),
                    options: [
                      { value: "include", label: t("include") },
                      { value: "exclude", label: t("exclude") },
                    ],
                  },
                  { name: "rationale", label: t("rationale"), textarea: true },
                ]}
                onSubmit={async (data) => {
                  await saveRecord("screening", Object.fromEntries(data));
                }}
              />
            </Disclosure>
        </Panel>
            </div>
          )}
        </div>
      </>}</WorkspacePage>

      <WorkspacePage active={page === "evidence"}>{() => <>
        {(() => {
          const claimRecords = records("claim");
          const curatedById = new Map(allCuratedSources.map((s) => [s.id, s]));
          const linkedCount = claimProgress.linked;
          const staleNodes = new Map(detail.stale_impact?.stale_nodes?.filter((n) => n.kind === "claim").map((n) => [n.id, n]));
          const staleIds = new Set(detail.stale_impact?.stale_claim_ids);
          const violations = new Map(detail.stage_gates?.claim_grounding?.violations?.map((v) => [v.claim_id, v]));
          const artifactsById = new Map(detail.artifacts.map((a) => [a.id, a]));
          const screened = latestScreeningMap(detail.records);
          const eligible = eligibleClaimSources(allCuratedSources, screened);
          const remaining = claimRecords.slice(claimLimit).filter((r) => !revealed.has(r.id)).length;
          let cautionCount = 0;
          for (const cl of claimRecords) {
            const ids = Array.isArray(cl.data.source_ids) ? cl.data.source_ids : [];
            const linked = ids.filter((id) => eligible.has(String(id)));
            if (linked.some((id) => readingScopeTone(eligible.get(String(id))!) !== "full")) {
              cautionCount++;
            }
          }
          const unlinkedCount = claimRecords.length - linkedCount;
          const scopeLabelFor = (s: ResearchRecord) => {
            const tone = readingScopeTone(s);
            return tone === "full"
              ? t("catalogFullTextDeclared")
              : tone === "abstract"
                ? t("catalogAbstractOnly")
                : tone === "metadata"
                  ? t("catalogMetadataOnly")
                  : t("catalogUnknownScope");
          };
          return (
            <>
              {page === "evidence" && detail.paper_authority?.status === "absent"
                && detail.paper_authority.warning && detail.paper_authority.configured_scope == null && (
                  <p className="muted">{pickLocale(locale ?? "en", {
                    en: "Shared paper files found. To use a separate folder for this project, run this from the workspace root.",
                    "zh-TW": "找到共用的論文檔案。若要使用此專案的獨立資料夾，請在工作區根目錄執行下列指令。",
                    "zh-CN": "找到共享的论文文件。若要使用本项目的独立文件夹，请在工作区根目录运行以下命令。",
                  })} <code>research-hub project paper-authority --root . --project {detail.project.id} --scope project</code></p>
                )}
              {page === "evidence" && detail.paper_authority?.status === "absent"
                && (detail.paper_authority.configured_scope === "project" ||
                  (detail.paper_authority.configured_scope == null && !detail.paper_authority.warning))
                && workspace.capabilities.prepare_reconciliation?.workspace_instance_id && (
                  <PaperImport
                    key={JSON.stringify([detail.project.id, workspace.capabilities.prepare_reconciliation.workspace_instance_id])}
                    project={detail.project.id}
                    title={detail.project.title}
                    observationRevision={observationRevision}
                    namespace={workspace.capabilities.prepare_reconciliation.workspace_instance_id}
                    locale={locale}
                    onSaved={onSaved}
                  />
                )}
              {page === "evidence" && file && (
                <PaperMemory
                  key={JSON.stringify([detail.project.id, file.dir, file.hash, observationRevision])}
                  project={detail.project.id}
                  dir={file.dir}
                  hash={file.hash}
                  locale={locale}
                  onCheck={() => navigate("review", "review-submission-readiness")}
                />
              )}
              {page === "evidence" && detail.paper_authority?.status === "active"
                && detail.paper_authority.scope === "project" && (
                  <ImportCheck
                    key={JSON.stringify(["receipt", detail.project.id, file?.dir, file?.hash, observationRevision])}
                    project={detail.project.id}
                    locale={locale}
                  />
                )}
              {page === "evidence" && (claimRecords.length > 0 || curatedActiveSources.length > 0) && (
                <EvidenceBlindSpotRadar
                  sources={allCuratedSources}
                  screenings={records("screening")}
                  claims={claimRecords}
                  locale={locale}
                  compact
                  currentPage="evidence"
                  onNavigate={navigate}
                  onOpenPaper={openLiteratureSource}
                />
              )}
              <div className="page-grid">
                <Panel
                  title={file ? paperLabels(locale).workspace : t("claims")}
                  meta={<span className="count">{claimRecords.length}</span>}
                >
                  {(!file || claimRecords.length > 0) && <dl className="evidence-summary-inline">
                    <div>
                      <dt>{t("evidenceTotalClaims")}</dt>
                      <dd>{claimRecords.length}</dd>
                    </div>
                    <div>
                      <dt>{t("evidenceSupportedClaims")}</dt>
                      <dd>{linkedCount}</dd>
                    </div>
                    <div>
                      <dt>{t("evidenceAbstractCaution")}</dt>
                      <dd>{cautionCount}</dd>
                    </div>
                    <div>
                      <dt>{t("evidenceUnsupportedClaims")}</dt>
                      <dd>{unlinkedCount}</dd>
                    </div>
                  </dl>}
                  {claimRecords.length ? (
                    <div className="record-list evidence-claim-list">
                      {claimRecords.map((record, index) => {
                        if (index >= claimLimit && !revealed.has(record.id)) return null;
                        const linkedIds = Array.isArray(record.data.source_ids)
                          ? [...new Set(record.data.source_ids)]
                          : [];
                        const staleNode = staleNodes.get(record.id);
                        const claimViolation = violations.get(record.id);
                        const isStaleClaim = Boolean(staleNode) || staleIds.has(record.id);
                        return (
                          <article
                            className="research-record evidence-claim-card"
                            key={record.id}
                            id={`record-${record.id}`}
                            tabIndex={-1}
                          >
                            <div className="evidence-claim-header">
                              <span className="evidence-claim-num">
                                {t("evidenceClaimLabel")} #{index + 1}
                              </span>
                              <div className="evidence-claim-badges">
                                {isStaleClaim && (
                                  <span
                                    className="badge stale-amber"
                                    title={staleNode?.triggers?.join(", ")}
                                  >
                                    {t("staleNeedsReview")}
                                  </span>
                                )}
                                {claimViolation && (
                                  <span
                                    className="badge danger"
                                    title={claimViolation.message}
                                  >
                                    {t("claimGroundingMismatch")}
                                  </span>
                                )}
                                <StatusBadge
                                  status={textValue(record.data.verification_status || "unverified")}
                                  t={t}
                                />
                              </div>
                            </div>
                            {claimViolation && (
                              <p className="small muted">{claimViolation.message}</p>
                            )}
                            <ReadText value={record.data.text} />
                            <div className="evidence-links">
                              <SmallLabel>{t("sourceIds")}</SmallLabel>
                              {linkedIds.length ? (
                                <div className="evidence-source-list">
                                  {linkedIds.map((id) => {
                                    const source = curatedById.get(String(id));
                                    if (!source) {
                                      return (
                                        <span key={String(id)} className="missing-evidence">
                                          {t("screeningSourceUnavailable")}
                                        </span>
                                      );
                                    }
                                    const binding = source.data.intake as {artifact_id?: string} | undefined;
                                    const candidate = binding?.artifact_id && artifactsById.get(binding.artifact_id);
                                    const file = candidate ? linkedSourceArtifact(source, [candidate], detail.project.id) : undefined;
                                    const tone = readingScopeTone(source);
                                    const year = textValue(source.data.year).trim();
                                    const showKey = Boolean(year || textValue(source.data.authors).trim());
                                    return (
                                      <div key={String(id)} className="evidence-source-card">
                                        <div className="evidence-source-main">
                                          {safeSourceUrl(source.data.locator) ? (
                                            <SourceLink locator={source.data.locator} title={textValue(source.data.title)} />
                                          ) : (
                                            <button className="button text-button evidence-source-title" type="button"
                                              onClick={() => openLiteratureSource(source)}>
                                              {textValue(source.data.title) || t("screeningSourceUnavailable")}
                                            </button>
                                          )}
                                          <div className="evidence-source-badges">
                                            {!eligible.has(source.id) && (
                                              <span className="badge warn">
                                                {source.data.archived === true
                                                  ? pickLocale(locale ?? "en", { en: "Archived", "zh-TW": "已封存", "zh-CN": "已归档" })
                                                  : t("catalogExcludedTab")}
                                              </span>
                                            )}
                                            {showKey && (
                                              <button
                                                type="button"
                                                className={`cite-key-chip${tone === "full" ? " is-fulltext" : ""}`}
                                                aria-label={`${t("evidenceJumpToPaper")}: ${textValue(source.data.title)}`}
                                                onClick={() => openLiteratureSource(source)}
                                              >
                                                {formatShortCiteKey(source, shortCiteKeyMap)}
                                              </button>
                                            )}
                                            {year && (
                                              <>
                                                <span className="evidence-source-sep" aria-hidden="true">
                                                  ·
                                                </span>
                                                <span className="evidence-source-year">
                                                  {year}
                                                </span>
                                              </>
                                            )}
                                            {showKey && (
                                              <span className="evidence-source-sep" aria-hidden="true">·</span>
                                            )}
                                            <span className={`catalog-scope-text is-${tone}`}>
                                              {scopeLabelFor(source)}
                                            </span>
                                          </div>
                                        </div>
                                        <button
                                          type="button"
                                          className="button text-button small evidence-source-jump"
                                          onClick={() => openLiteratureSource(source)}
                                        >
                                          {t("evidenceJumpToPaper")}
                                        </button>
                                        <ClaimReview
                                          projectId={detail.project.id}
                                          revision={detail.revision}
                                          claimId={record.id}
                                          source={"intake" in source.data && !file
                                            ? { ...source, data: { ...source.data, abstract: undefined } }
                                            : source}
                                          artifact={file}
                                          review={reviewByLink.get(record.id + "/" + source.id)}
                                          excluded={!eligible.has(source.id)}
                                          canReview={workspace.capabilities.approval.status === "available"}
                                          locale={locale ?? "en"}
                                          onSaved={() => onSaved(t("saved"))}
                                        />
                                      </div>
                                    );
                                  })}
                                </div>
                              ) : (
                                <span className="missing-evidence">{t("unsupported")}</span>
                              )}
                            </div>
                            {textValue(record.data.uncertainty).trim() && (
                              <div className="limitation">
                                <SmallLabel>{t("uncertainty")}</SmallLabel>
                                <ReadText value={record.data.uncertainty} />
                              </div>
                            )}
                          </article>
                        );
                      })}
                      {remaining > 0 && (
                        <button type="button" className="button secondary" onClick={() => setClaimLimit((n) => n + 20)}>
                          {pickLocale(locale ?? "en", {
                            en: `Show more claims (${remaining} remaining)`,
                            "zh-TW": `顯示更多主張（還有 ${remaining} 條）`,
                            "zh-CN": `显示更多主张（还有 ${remaining} 条）`,
                          })}
                        </button>
                      )}
                    </div>
                  ) : (
                    <EmptyState>{file ? pickLocale(locale ?? "en", {
                      en: "You can record separate workspace claims linked to your sources.",
                      "zh-TW": "可另外記錄工作區主張並連結來源。",
                      "zh-CN": "可单独记录工作区论点并关联来源。",
                    }) : t("noClaims")}</EmptyState>
                  )}
                </Panel>
                <Panel title={t("addClaim")}>
                  <MutationForm
                    t={t}
                    submit={t("addClaim")}
                    fields={[
                      { name: "text", label: t("claim"), textarea: true },
                      {
                        name: "uncertainty",
                        label: t("uncertainty"),
                        textarea: true,
                      },
                    ]}
                    onSubmit={async (data) => {
                      const created = await saveRecord("claim", {
                        text: data.get("text"),
                        source_ids: data.getAll("source_ids"),
                        uncertainty: data.get("uncertainty"),
                      });
                      if (created?.id) {
                        setRevealed((ids) => new Set(ids).add(created.id));
                      }
                    }}
                  >
                    <div className="field field-wide">
                      <span className="evidence-picker-label">{t("sourceIds")}</span>
                      <small>{t("evidenceSelectSourcesHint")}</small>
                      {curatedActiveSources.length ? (
                        <div className="evidence-source-picker" role="group" aria-label={t("sourceIds")}>
                          {curatedActiveSources.map((src) => (
                            <label key={src.id} className="evidence-picker-item">
                              <input type="checkbox" name="source_ids" value={src.id} />
                              <span className="evidence-picker-title">
                                {sourceOptionLabelById.get(src.id) ||
                                  textValue(src.data.title) ||
                                  src.id}
                              </span>
                              <span className={`scope-pill scope-${readingScopeTone(src)}`}>
                                {scopeLabelFor(src)}
                              </span>
                            </label>
                          ))}
                        </div>
                      ) : (
                        <p className="small muted">{t("noSources")}</p>
                      )}
                    </div>
                  </MutationForm>
                </Panel>
              </div>
            </>
          );
        })()}
      </>}</WorkspacePage>

      <WorkspacePage active={page === "design"}>{() => <>
        <div className="page-grid">
          <Panel title={t("stageGatesTitle")}>
            {(() => {
              const gates = detail.stage_gates;
              const stale = detail.stale_impact;
              const preview = detail.decision_preview;
              const gateRows = [
                {
                  key: "s1",
                  label: t("stageGatesStage1Coverage"),
                  tone:
                    gates?.stage1_coverage?.status === "ready"
                      ? "good"
                      : gates?.stage1_coverage?.status === "incomplete"
                        ? "warn"
                        : "neutral",
                  text:
                    gates?.stage1_coverage?.status === "ready"
                      ? t("gateReady")
                      : gates?.stage1_coverage?.status === "incomplete"
                        ? t("gateIncomplete")
                        : t("gateMissing"),
                  detail: (gates?.stage1_coverage?.blockers ?? []).join(", "),
                },
                {
                  key: "cg",
                  label: t("stageGatesClaimGrounding"),
                  tone:
                    gates?.claim_grounding?.status === "block"
                      ? "danger"
                      : gates?.claim_grounding?.status === "warn"
                        ? "warn"
                        : "good",
                  text:
                    gates?.claim_grounding?.status === "block"
                      ? t("gateBlocked")
                      : t("gateReady"),
                  detail: (gates?.claim_grounding?.violations ?? [])
                    .map((v) => v.message)
                    .join("; "),
                },
                {
                  key: "dr",
                  label: t("stageGatesDirectionReview"),
                  tone: !gates?.direction_review?.exists
                    ? "neutral"
                    : gates.direction_review.valid &&
                        gates.direction_review.eligible_for_design
                      ? "good"
                      : "warn",
                  text: !gates?.direction_review?.exists
                    ? t("gateMissing")
                    : gates.direction_review.valid &&
                        gates.direction_review.eligible_for_design
                      ? t("gateReady")
                      : t("gateBlocked"),
                  detail: gates?.direction_review?.error || "",
                },
                {
                  key: "db",
                  label: t("stageGatesDesignBrief"),
                  tone:
                    preview?.readiness_level === "confirmatory_ready" ||
                    preview?.readiness_level === "scaffold_ready"
                      ? "good"
                      : gates?.design_brief?.exists
                        ? "warn"
                        : "neutral",
                  text:
                    preview?.readiness_level === "confirmatory_ready"
                      ? t("briefLevelConfirmatory")
                      : preview?.readiness_level === "scaffold_ready"
                        ? t("briefLevelScaffold")
                        : preview?.readiness_level === "draft"
                          ? t("briefLevelDraft")
                          : preview?.readiness_level === "unavailable"
                            ? t("briefLevelUnavailable")
                            : gates?.design_brief?.exists
                              ? t("gateIncomplete")
                              : t("gateMissing"),
                  detail: (gates?.design_brief?.blocking_reasons ?? []).join("; "),
                },
                {
                  key: "rp",
                  label: t("stageGatesResearchPlan"),
                  tone: !gates?.research_plan?.exists
                    ? "neutral"
                    : gates.research_plan.ready_for_execution_gate
                      ? "good"
                      : "warn",
                  text: !gates?.research_plan?.exists
                    ? t("gateMissing")
                    : gates.research_plan.ready_for_execution_gate
                      ? t("gateReady")
                      : t("gateBlocked"),
                  detail: (gates?.research_plan?.blocking_reasons ?? []).join("; "),
                },
              ];
              const staleNodesByKey = new Map(
                (stale?.stale_nodes ?? []).map((n) => [`${n.kind}:${n.id}`, n]),
              );
              const relinkableUpstreamKinds = new Set([
                "artifact",
                "figure",
                "table",
                "manuscript",
                "source",
                "analysis",
              ]);
              const isRelinkableTrigger = (trigger: string) =>
                trigger.startsWith("upstream_superseded:") ||
                trigger.startsWith("superseded_by:") ||
                trigger === "upstream_artifact_stale" ||
                trigger === "upstream_hash_changed" ||
                trigger === "artifact_modified_or_missing" ||
                trigger === "upstream_source_changed" ||
                trigger === "evidence_artifact_stale" ||
                trigger === "upstream_record_changed" ||
                trigger === "upstream_manuscript_changed" ||
                trigger === "manuscript_alignment_stale";
              return (
                <>
                  <div className="p1-gate-strip">
                    {gateRows.map((row) => (
                      <div key={row.key} className="p1-gate-row">
                        <span className="p1-gate-label">{row.label}</span>
                        <span className={`badge ${row.tone}`} title={row.detail || undefined}>
                          {row.text}
                        </span>
                      </div>
                    ))}
                  </div>
                  <div className="p1-deps-section">
                    <div className="p1-deps-header">
                      <SmallLabel>{t("dependenciesTitle")}</SmallLabel>
                      <span className="count">{dependencies.length}</span>
                    </div>
                    {depLoading && <p className="small muted">…</p>}
                    {depError && <p className="small" role="status">{depError}</p>}
                    {dependencies.length ? (
                      <div className="p1-dep-list">
                        {dependencies.map((dep) => {
                          const upstreamNode = staleNodesByKey.get(
                            `${dep.upstream_kind}:${dep.upstream_id}`,
                          );
                          const downstreamNode = staleNodesByKey.get(
                            `${dep.downstream_kind}:${dep.downstream_id}`,
                          );
                          const isStale = Boolean(upstreamNode || downstreamNode);
                          const canRelink =
                            Boolean(upstreamNode) &&
                            relinkableUpstreamKinds.has(dep.upstream_kind) &&
                            upstreamNode!.triggers.some(isRelinkableTrigger);
                          return (
                            <div key={dep.id} className="p1-dep-row">
                              <span className="p1-dep-edge">
                                <code>{dep.upstream_kind}:{dep.upstream_id}</code>
                                <span aria-hidden="true"> → </span>
                                <code>{dep.downstream_kind}:{dep.downstream_id}</code>
                                <span className="small muted"> ({dep.relation})</span>
                              </span>
                              <span className="p1-dep-actions">
                                {isStale && (
                                  <>
                                    <span className="badge stale-amber">
                                      {t("dependenciesStaleNode")}
                                    </span>
                                    {upstreamNode && (
                                      <button
                                        type="button"
                                        className="button secondary small"
                                        disabled={depBusy || !canRelink}
                                        title={
                                          !canRelink
                                            ? t("dependenciesNotRelinkable")
                                            : undefined
                                        }
                                        onClick={async () => {
                                          if (!canRelink) return;
                                          setDepError(null);
                                          setDepBusy(true);
                                          try {
                                            const res = await api<{
                                              ok: true;
                                              dependency?: import("./types").ArtifactDependency;
                                              dependencies?: import("./types").ArtifactDependency[];
                                              relinked?: boolean;
                                              hash_updated?: boolean;
                                              noop_reason?: string;
                                              remaining_stale_reasons?: string[];
                                            }>(
                                              `/projects/${segment(detail.project.id)}/dependencies/${segment(dep.id)}/relink`,
                                              {},
                                            );
                                            if (Array.isArray(res?.dependencies)) {
                                              setDependencies(res.dependencies);
                                            } else if (res?.dependency) {
                                              const updated = res.dependency;
                                              setDependencies((prev) =>
                                                prev.map((item) =>
                                                  item.id === dep.id ? updated : item,
                                                ),
                                              );
                                            }
                                            const remaining = Array.isArray(
                                              res?.remaining_stale_reasons,
                                            )
                                              ? res.remaining_stale_reasons.filter(Boolean)
                                              : [];
                                            if (
                                              res?.relinked === false &&
                                              res?.hash_updated === false
                                            ) {
                                              const detailText =
                                                res?.noop_reason || remaining.join(", ");
                                              setDepError(
                                                detailText
                                                  ? `${t("dependenciesRelinkNoop")} (${detailText})`
                                                  : t("dependenciesRelinkNoop"),
                                              );
                                            } else if (remaining.length > 0) {
                                              await onSaved(
                                                `${t("dependenciesRelinkedRemaining")} (${remaining.join(", ")})`,
                                              );
                                            } else if (
                                              res?.hash_updated &&
                                              res?.relinked === false
                                            ) {
                                              await onSaved(t("dependenciesHashRefreshed"));
                                            } else {
                                              await onSaved(t("dependenciesRelinked"));
                                            }
                                          } catch (err) {
                                            setDepError(err instanceof Error ? err.message : String(err));
                                          } finally {
                                            setDepBusy(false);
                                          }
                                        }}
                                      >
                                        {t("staleRelinkLatest")}
                                      </button>
                                    )}
                                  </>
                                )}
                                <button
                                  type="button"
                                  className="button text-button small"
                                  disabled={depBusy}
                                  onClick={async () => {
                                    setDepError(null);
                                    setDepBusy(true);
                                    try {
                                      const res = await removeProjectDependency(
                                        detail.project.id,
                                        dep.id,
                                      );
                                      setDependencies(res.dependencies);
                                      await onSaved(t("dependenciesRemoved"));
                                    } catch (err) {
                                      setDepError(err instanceof Error ? err.message : String(err));
                                    } finally {
                                      setDepBusy(false);
                                    }
                                  }}
                                >
                                  {t("dependenciesRemove")}
                                </button>
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <p className="small muted">{t("dependenciesEmpty")}</p>
                    )}
                    <Disclosure title={t("dependenciesAdd")}>
                      <form
                        className="p1-dep-form"
                        onSubmit={async (event) => {
                          event.preventDefault();
                          setDepError(null);
                          setDepBusy(true);
                          try {
                            const res = await addProjectDependency(detail.project.id, depForm);
                            setDependencies(res.dependencies);
                            setDepForm((prev) => ({
                              ...prev,
                              upstream_id: "",
                              downstream_id: "",
                              note: "",
                            }));
                            await onSaved(t("dependenciesRecorded"));
                          } catch (err) {
                            setDepError(err instanceof Error ? err.message : String(err));
                          } finally {
                            setDepBusy(false);
                          }
                        }}
                      >
                        <div className="field">
                          <label>{t("dependenciesUpstream")}</label>
                          <select
                            aria-label={t("dependenciesUpstream")}
                            value={depForm.upstream_kind}
                            onChange={(e) =>
                              setDepForm((p) => ({ ...p, upstream_kind: e.target.value }))
                            }
                          >
                            {["artifact", "source", "analysis", "claim", "figure", "table", "run"].map(
                              (k) => (
                                <option key={k} value={k}>
                                  {k}
                                </option>
                              ),
                            )}
                          </select>
                          <input
                            aria-label={`${t("dependenciesUpstream")} ID`}
                            placeholder="ID"
                            value={depForm.upstream_id}
                            onChange={(e) =>
                              setDepForm((p) => ({ ...p, upstream_id: e.target.value }))
                            }
                            required
                          />
                        </div>
                        <div className="field">
                          <label>{t("dependenciesDownstream")}</label>
                          <select
                            aria-label={t("dependenciesDownstream")}
                            value={depForm.downstream_kind}
                            onChange={(e) =>
                              setDepForm((p) => ({ ...p, downstream_kind: e.target.value }))
                            }
                          >
                            {["figure", "table", "claim", "manuscript", "artifact", "analysis"].map(
                              (k) => (
                                <option key={k} value={k}>
                                  {k}
                                </option>
                              ),
                            )}
                          </select>
                          <input
                            aria-label={`${t("dependenciesDownstream")} ID`}
                            placeholder="ID"
                            value={depForm.downstream_id}
                            onChange={(e) =>
                              setDepForm((p) => ({ ...p, downstream_id: e.target.value }))
                            }
                            required
                          />
                        </div>
                        <div className="field">
                          <label>{t("dependenciesRelation")}</label>
                          <select
                            aria-label={t("dependenciesRelation")}
                            value={depForm.relation}
                            onChange={(e) =>
                              setDepForm((p) => ({ ...p, relation: e.target.value }))
                            }
                          >
                            {["derived_from", "cites", "supports", "renders", "feeds", "validates"].map(
                              (r) => (
                                <option key={r} value={r}>
                                  {r}
                                </option>
                              ),
                            )}
                          </select>
                        </div>
                        <div className="field">
                          <label>{t("dependenciesNote")}</label>
                          <input
                            aria-label={t("dependenciesNote")}
                            value={depForm.note}
                            onChange={(e) =>
                              setDepForm((p) => ({ ...p, note: e.target.value }))
                            }
                          />
                        </div>
                        <button type="submit" className="button secondary small" disabled={depBusy}>
                          {t("dependenciesAdd")}
                        </button>
                      </form>
                    </Disclosure>
                  </div>
                </>
              );
            })()}
          </Panel>
          <Panel title={t("analysis")}>
            {recordList(records("analysis"), "noAnalysis", (record) => (
              <>
                <h3>{textValue(record.data.question)}</h3>
                {(["method", "result", "limitation"] as const).map((key) => (
                  <div
                    key={key}
                    className={
                      key === "limitation" ? "limitation" : "record-part"
                    }
                  >
                    <SmallLabel>{t(key)}</SmallLabel>
                    <ReadText value={record.data[key]} />
                  </div>
                ))}
              </>
            ))}
            <Disclosure title={t("addAnalysis")}>
              {genericForm(
                "analysis",
                recordFields(["question", "method", "result", "limitation"]),
                "addAnalysis",
              )}
            </Disclosure>
          </Panel>
          {artifactPanel}
        </div>
      </>}</WorkspacePage>

      <WorkspacePage active={page === "manuscript"}>{() => <>
        <ManuscriptTools
          when={page === "manuscript"}
          locale={locale}
          detail={detail}
          writingCapability={workspace.capabilities.writing}
          t={t}
          onSaved={onSaved}
        />
        <div className="page-grid">
          <Panel title={t("argument")}>
            {recordList(records("outline"), "noOutline", (record) => (
              <>
                <h3>{textValue(record.data.section)}</h3>
                {(["function", "claim", "evidence", "bridge"] as const).map(
                  (key) => (
                    <div className="record-part" key={key}>
                      <SmallLabel>{t(key)}</SmallLabel>
                      <ReadText value={record.data[key]} />
                    </div>
                  ),
                )}
              </>
            ))}
            <Disclosure title={t("addOutline")}>
              {genericForm(
                "outline",
                recordFields([
                  "section",
                  "function",
                  "claim",
                  "evidence",
                  "bridge",
                ]),
                "addOutline",
              )}
            </Disclosure>
          </Panel>
          <div className="side-column">
            <Panel title={t("manuscriptState")}>
              {detail.manuscript ? (
                <InspectJson title={t("inspect")} value={detail.manuscript} />
              ) : detail.artifacts.some((a) => a.role === "main_manuscript" && a.path) ? null : (
                <EmptyState>{t("noManuscript")}</EmptyState>
              )}
              <button
                className="button secondary panel-button"
                onClick={() => {
                  setOperation(records("outline").length ? "draft" : "outline");
                  navigate("review");
                }}
              >
                {t("prepareTask")}
              </button>
            </Panel>
            {detail.workflow && (
              <Panel title={t("workflowState")}>
                <InspectJson title={t("inspect")} value={detail.workflow} />
              </Panel>
            )}
            <Panel title={t("registerArtifact")}>
              <MutationForm
                t={t}
                submit={t("registerArtifact")}
                fields={[
                  {
                    name: "path",
                    label: t("filePath"),
                    hint: t("filePathHint"),
                  },
                ]}
                onSubmit={async (data) => {
                  await api(
                    `/projects/${segment(detail.project.id)}/artifacts`,
                    { path: data.get("path"), role: "main_manuscript" },
                  );
                  await onSaved(t("saved"));
                }}
              />
            </Panel>
          </div>
        </div>
      </>}</WorkspacePage>

      <WorkspacePage active={page === "review"}>{() => <>
        <button
          className="button secondary"
          onClick={() => navigate("overview")}
        >
          {t("returnOverview")}
        </button>
        <div className="notice execution-note">
          <span aria-hidden="true">↳</span>
          <p>{t("executionNote")}</p>
        </div>
        <div className="page-grid">
          <div className="main-column">
            <Panel
              title={t("recentActivity")}
              meta={<span className="count">{detail.tasks.length}</span>}
            >
              {detail.tasks.length ? (
                <div className="task-list">
                  {detail.tasks.map((task) => (
                    <div
                      key={task.id}
                      id={`review-task-${task.id}`}
                      tabIndex={-1}
                    >
                      <TaskCard
                        active={page === "review"}
                        runnerAvailable={
                          workspace.capabilities.codex.status === "available"
                        }
                        onReturnToSource={(sourceId) => {
                          setCatalogToolsOpen(true);
                          setAbstractSourceId(sourceId);
                          navigate("literature", `record-${sourceId}`);
                        }}
                        task={task}
                        approvalMessage={
                          workspace.capabilities.approval.message
                        }
                        workspaceRoot={workspace.workspace_root}
                        t={t}
                        onSaved={onSaved}
                      />
                    </div>
                  ))}
                </div>
              ) : (
                <EmptyState>{t("noTasks")}</EmptyState>
              )}
            </Panel>
            <Panel title={t("comments")}>
              {recordList(records("review"), "noComments", (record) => (
                <>
                  <div className="record-title">
                    <span className="badge neutral">
                      {statusLabel(textValue(record.data.severity), t)}
                    </span>
                    <span className="badge neutral">
                      {statusLabel(textValue(record.data.status), t)}
                    </span>
                  </div>
                  <ReadText value={record.data.comment} />
                </>
              ))}
              <Disclosure title={t("addComment")}>
                {genericForm(
                  "review",
                  [
                    { name: "comment", label: t("comment"), textarea: true },
                    {
                      name: "severity",
                      label: t("severity"),
                      options: ["S0", "S1", "S2", "S3", "S4"].map((value) => ({
                        value,
                        label: value,
                      })),
                    },
                  ],
                  "addComment",
                  { status: "OPEN" },
                )}
              </Disclosure>
            </Panel>
          </div>
          <aside className="side-column">
            <Panel title={t("prepareTask")}>
              <TaskComposer
                projectId={detail.project.id}
                operation={operation}
                t={t}
                onSaved={onSaved}
              />
            </Panel>
            <Readiness workspace={workspace} t={t} />
            <Panel title={t("hygieneTitle")}>
              <WorkspaceHygieneCard locale={locale} t={t} />
            </Panel>
          </aside>
        </div>
        <div id="review-submission-readiness" tabIndex={-1}>
          <SubmissionReadinessPanel
            when={page === "review"}
            locale={locale}
            projectId={detail.project.id}
            projectRevision={detail.revision}
            workspaceRoot={workspace.workspace_root}
            t={t}
            onSaved={onSaved}
          />
        </div>
        <div id="review-local-delivery" tabIndex={-1}>
          <DeliveryPanel
            when={page === "review"}
            locale={locale}
            projectId={detail.project.id}
            tasks={detail.tasks}
            actions={detail.actions ?? []}
            workspaceRoot={workspace.workspace_root}
            t={t}
            onSaved={onSaved}
          />
        </div>
      </>}</WorkspacePage>
    </>
  );
}

const roleLabels: Record<string, MessageKey> = {
  evidence: "evidence",
  main_manuscript: "main_manuscript",
  figure: "figure",
  table: "table",
  supplement: "supplement",
  analysis: "analysis",
  reviewer_response: "reviewer_response",
};

export function Readiness({
  workspace,
  t,
}: {
  workspace: Workspace;
  t: Translate;
}) {
  return (
    <Panel title={t("readiness")} className="readiness-panel">
      <div className="capability-list">
        {(["codex", "writing", "approval"] as const).map((key) => {
          const capability = workspace.capabilities[key];
          return (
            <details key={key} className="capability">
              <summary>
                <span>{t(key)}</span>
                <span className="capability-status">
                  {statusLabel(capability?.status || t("noCapability"), t)}
                </span>
              </summary>
              <p>{capability?.message}</p>
            </details>
          );
        })}
      </div>
      <SetupSnapshotView workspace={workspace} t={t} />
      <details className="protection">
        <summary>{t("protection")}</summary>
        <p>{workspace.protection_scope}</p>
      </details>
    </Panel>
  );
}

function SetupSnapshotView({
  workspace,
  t,
}: {
  workspace: Workspace;
  t: Translate;
}) {
  const snapshot = workspace.setup_snapshot;
  const freshnessLabels = {
    missing: "snapshotMissing",
    invalid: "snapshotInvalid",
    clock_skew: "snapshotClockSkew",
    stale: "snapshotStale",
    saved: "snapshotSaved",
  } as const;
  const labels = {
    environment: "snapshotEnvironment",
    vault: "snapshotVault",
    zotero: "snapshotZotero",
    notebooklm_auth: "snapshotNlm",
    llm_cli: "snapshotCli",
    skills: "snapshotSkills",
  } as const;
  const statuses = {
    passed: "snapshotPassed",
    failed: "snapshotFailed",
    cancelled: "snapshotCancelled",
    skipped: "snapshotSkipped",
    unknown: "snapshotUnknown",
  } as const;
  const freshness = snapshot?.freshness || "missing";
  return (
    <details className="protection">
      <summary>
        {t("setupSnapshot")}:{" "}
        {t(freshnessLabels[freshness] || "snapshotInvalid")}
      </summary>
      <p>{t("snapshotScope")}</p>
      {snapshot?.observed_at && (
        <p>
          {t("snapshotObserved")}: <time>{snapshot.observed_at}</time>
        </p>
      )}
      {snapshot && (
        <p>
          {t("snapshotWindow")}: {snapshot.display_max_age_seconds}
        </p>
      )}
      <ul>
        {Object.entries(labels).map(([key, label]) => {
          const status =
            freshness === "saved" ? snapshot?.components?.[key] : "unknown";
          const message =
            statuses[status as keyof typeof statuses] || "snapshotUnknown";
          return (
            <li key={key}>
              {t(label)}: {t(message)}
            </li>
          );
        })}
      </ul>
      <p>{t("snapshotNext")}</p>
    </details>
  );
}
