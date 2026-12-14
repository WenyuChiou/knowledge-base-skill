import { useEffect, useRef, useState } from "react";
import { HumanApproveNotice } from "./HumanApproveNotice";
import {
  ApiError,
  api,
  fetchSubmissionReadiness,
  metaToken,
  mutateSubmissionWaiver,
  segment,
} from "./api";
import {
  EmptyState,
  ErrorMessage,
  InspectJson,
  MutationForm,
  Panel,
  ReadText,
  SmallLabel,
} from "./components";
import {
  apiErrorCodeHint,
  operationLabel,
  readinessCategoryLabel,
  statusLabel,
  statusTone,
  type Translate,
} from "./i18n";
import type {
  DeliveryAction,
  DeliveryPreviewEntry,
  DeliveryPreviewResponse,
  ReadinessCheckStatus,
  ReadinessVerdict,
  SubmissionReadinessCheck,
  SubmissionReadinessResponse,
  Task,
} from "./types";
import { taskFreshnessStatus } from "./taskFreshness";

export function candidateArtifacts(
  task: Task,
): { path: string; sha256: string }[] {
  if (
    !task.result ||
    typeof task.result !== "object" ||
    !("artifacts" in task.result)
  )
    return [];
  const artifacts = task.result.artifacts;
  if (!Array.isArray(artifacts)) return [];
  return artifacts.filter(
    (artifact): artifact is { path: string; sha256: string } =>
      Boolean(
        artifact &&
        typeof artifact === "object" &&
        typeof artifact.path === "string" &&
        artifact.path.trim() &&
        typeof artifact.sha256 === "string" &&
        /^[0-9a-f]{64}$/i.test(artifact.sha256),
      ),
  );
}
export function deliveryEligible(task: Task): boolean {
  return (
    task.status === "completed" &&
    task.acceptance_current !== false &&
    taskFreshnessStatus(task) === "current" &&
    candidateArtifacts(task).length > 0
  );
}

export interface DeliveryPanelProps {
  projectId: string;
  tasks: Task[];
  actions: DeliveryAction[];
  workspaceRoot?: string;
  t: Translate;
  onSaved: (message: string) => Promise<void>;
}
export function DeliveryPanel({
  projectId,
  tasks,
  actions,
  workspaceRoot,
  t,
  onSaved,
}: DeliveryPanelProps) {
  const eligible = tasks.filter(deliveryEligible);
  const unavailableCandidates = tasks.some(
    (task) =>
      task.status === "completed" &&
      candidateArtifacts(task).length > 0 &&
      !deliveryEligible(task),
  );
  return (
    <Panel title={t("proposalDelivery")} className="delivery-panel">
      <p className="tool-intro">{t("deliveryScopeNote")}</p>
      {unavailableCandidates && (
        <p className="tool-intro">{t("deliveryFreshnessBlocked")}</p>
      )}
      {eligible.length ? (
        <MutationForm
          t={t}
          fields={[]}
          submit={t("prepareDelivery")}
          successMessage={false}
          note={t("deliverySelectionNote")}
          onSubmit={async (data) => {
            const ids = data.getAll("task_ids").map(String);
            if (
              !ids.length ||
              ids.some((id) => !eligible.some((task) => task.id === id))
            )
              throw new Error(t("selectAcceptedTask"));
            await api(`/projects/${segment(projectId)}/delivery`, {
              task_ids: ids,
            });
            await onSaved(t("deliveryPrepared"));
          }}
        >
          <fieldset className="candidate-selection">
            <legend>{t("acceptedCandidates")}</legend>
            {eligible.map((task) => (
              <label key={task.id} className="candidate-option">
                <input type="checkbox" name="task_ids" value={task.id} />
                <span>
                  <strong>{t(operationLabel(task.operation))}</strong>
                  <code>{task.id}</code>
                  {candidateArtifacts(task).map((artifact) => (
                    <span
                      className="candidate-path"
                      key={`${artifact.path}-${artifact.sha256}`}
                    >
                      {artifact.path}
                      <code>{artifact.sha256}</code>
                    </span>
                  ))}
                </span>
              </label>
            ))}
          </fieldset>
        </MutationForm>
      ) : (
        <EmptyState>{t("noAcceptedCandidates")}</EmptyState>
      )}
      <div className="delivery-actions">
        {actions.map((action) => (
          <DeliveryCard
            key={action.id}
            projectId={projectId}
            action={action}
            workspaceRoot={workspaceRoot}
            t={t}
            onSaved={onSaved}
          />
        ))}
      </div>
    </Panel>
  );
}

function formatEntryBytes(size: number): string {
  if (!Number.isFinite(size) || size < 0) return "0 B";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

export interface DeliveryCardProps {
  projectId?: string;
  action: DeliveryAction;
  workspaceRoot?: string;
  t: Translate;
  onSaved: (message: string) => Promise<void>;
}
export function DeliveryCard({
  projectId,
  action,
  workspaceRoot,
  t,
  onSaved,
}: DeliveryCardProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [zipDetailsOpen, setZipDetailsOpen] = useState(false);
  const [previewState, setPreviewState] = useState<{
    status: "idle" | "loading" | "ready" | "error";
    entries?: DeliveryPreviewEntry[];
    totalEntries?: number;
  }>({ status: "idle" });
  const previewReqSeqRef = useRef(0);
  const humanEnabled = Boolean(metaToken("research-hub-human-token"));
  const resolvedProjectId =
    projectId ??
    (action.packet &&
    typeof action.packet === "object" &&
    "project" in action.packet &&
    action.packet.project &&
    typeof action.packet.project === "object" &&
    "id" in action.packet.project &&
    typeof (action.packet.project as { id?: unknown }).id === "string"
      ? (action.packet.project as { id: string }).id
      : undefined);

  useEffect(() => {
    previewReqSeqRef.current += 1;
    setPreviewState({ status: "idle" });
  }, [action.id, action.receipt?.sha256, resolvedProjectId]);

  async function loadZipPreview(force = false) {
    if (!resolvedProjectId || (!force && previewState.status === "loading")) return;
    const seq = ++previewReqSeqRef.current;
    setPreviewState({ status: "loading" });
    try {
      const res = await api<DeliveryPreviewResponse>(
        `/projects/${segment(resolvedProjectId)}/actions/${segment(action.id)}/preview`,
      );
      if (previewReqSeqRef.current !== seq) return;
      setPreviewState({
        status: "ready",
        entries: Array.isArray(res?.entries) ? res.entries : [],
        totalEntries:
          typeof res?.total_entries === "number" ? res.total_entries : undefined,
      });
    } catch {
      if (previewReqSeqRef.current !== seq) return;
      setPreviewState({ status: "error" });
    }
  }
  async function operate(operation: "execute" | "reconcile"): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await api(`/actions/${segment(action.id)}/${operation}`, {});
      await onSaved(
        t(
          operation === "execute"
            ? "deliveryExecutionUpdated"
            : "deliveryReconciled",
        ),
      );
      return true;
    } catch (failure) {
      setError(failure);
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function reverifyDiskZip() {
    const ok = await operate("reconcile");
    if (ok && (zipDetailsOpen || previewState.status !== "idle")) {
      void loadZipPreview(true);
    }
  }
  async function recover(resolution: "inspect" | "retry" | "abandon") {
    setBusy(true);
    setError(null);
    try {
      await api(`/actions/${segment(action.id)}/recover`, { resolution });
      await onSaved(
        t(
          resolution === "inspect"
            ? "deliveryRecoveryInspected"
            : resolution === "retry"
              ? "deliveryRecoveryRetried"
              : "deliveryRecoveryAbandoned",
        ),
      );
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }
  const errorHint =
    error instanceof ApiError ? apiErrorCodeHint(error.code, t) : null;
  const label =
    action.status === "completed"
      ? t("deliveryComplete")
      : action.status === "approved"
        ? t("deliveryApproved")
        : action.status === "pending_external_action"
          ? t("deliveryPending")
          : action.status === "awaiting_human"
            ? t("awaiting_human")
            : t(action.status);
  return (
    <article className="delivery-card">
      <div className="task-heading">
        <div>
          <SmallLabel>{t("proposalBundle")}</SmallLabel>
          <code className="record-id">{action.id}</code>
        </div>
        <span className={`badge ${statusTone(action.status)}`}>{label}</span>
      </div>
      {Array.isArray(action.prior_rejected_actions) &&
        action.prior_rejected_actions.length > 0 && (
          <div className="prior-rejected-actions">
            <span className="badge warn">
              {t("priorRejectedActionsBadge")} (
              {action.prior_rejected_actions.length})
            </span>
            <details className="inspect">
              <summary>{t("priorRejectedActionsBadge")}</summary>
              <ul>
                {action.prior_rejected_actions.map((prior, idx) => {
                  const priorId = prior.action_id || prior.id || `prior-${idx}`;
                  return (
                    <li key={`${priorId}-${idx}`}>
                      <code>{priorId}</code> · {statusLabel(prior.status, t)}
                      {prior.rationale && <ReadText value={prior.rationale} />}
                    </li>
                  );
                })}
              </ul>
            </details>
          </div>
        )}
      <InspectJson title={t("deliveryPacket")} value={action.packet} />
      <details className="inspect">
        <summary>{t("taskDetails")}</summary>
        <div className="authority-reference">
          <SmallLabel>{t("actionHash")}</SmallLabel>
          <code>{action.action_hash}</code>
        </div>
      </details>
      {action.status === "awaiting_human" && (
        <section className="decision-box">
          <h4>{t("humanDecision")}</h4>
          {humanEnabled ? (
            <MutationForm
              key={action.action_hash}
              t={t}
              submit={t("recordDecision")}
              successMessage={false}
              fields={[
                {
                  name: "outcome",
                  label: t("outcome"),
                  defaultValue: "",
                  options: [
                    { value: "", label: t("chooseOutcome") },
                    { value: "accept", label: t("approveLocalBundle") },
                    { value: "decline", label: t("decline") },
                    { value: "cancel", label: t("cancelDelivery") },
                  ],
                },
                { name: "actor", label: t("actor") },
                { name: "rationale", label: t("rationale"), textarea: true },
              ]}
              onSubmit={async (data) => {
                await api(`/actions/${segment(action.id)}/decision`, {
                  ...Object.fromEntries(data),
                  action_hash: action.action_hash,
                });
                await onSaved(t("decisionSaved"));
              }}
            />
          ) : (
            <>
              <HumanApproveNotice workspaceRoot={workspaceRoot} className="" t={t} />
              <pre className="cli-instruction">{`research-hub action decide ${action.id} --root <workspace> --outcome accept --actor <name> --rationale <reason>`}</pre>
              <button className="button secondary" disabled>
                {t("recordDecision")}
              </button>
            </>
          )}
        </section>
      )}
      <div className="button-row">
        {action.status === "approved" && (
          <button
            className="button primary"
            disabled={busy}
            onClick={() => void operate("execute")}
          >
            {t("createLocalBundle")}
          </button>
        )}
        {["pending_external_action", "completed"].includes(action.status) && (
          <button
            className="button secondary"
            disabled={busy}
            onClick={() => void operate("reconcile")}
          >
            {t("inspectDeliveryReceipt")}
          </button>
        )}
      </div>
      {action.status === "pending_external_action" && (
        <section
          className="decision-box"
          aria-label={t("deliveryRecoveryTitle")}
        >
          <h4>{t("deliveryRecoveryTitle")}</h4>
          <p className="small muted">{t("deliveryRecoveryNote")}</p>
          <div className="button-row">
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={() => void recover("inspect")}
            >
              {t("recoverInspect")}
            </button>
            <button
              type="button"
              className="button primary"
              disabled={busy}
              onClick={() => void recover("retry")}
            >
              {t("recoverRetry")}
            </button>
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={() => void recover("abandon")}
            >
              {t("recoverAbandon")}
            </button>
          </div>
        </section>
      )}
      {error !== null && (
        <>
          <ErrorMessage error={error} t={t} />
          {errorHint && <p className="small muted">{errorHint}</p>}
        </>
      )}
      {action.receipt && (
        <section className="delivery-receipt">
          <div className="record-title">
            <h4>{t("deliveryReceipt")}</h4>
            <span className="badge neutral">{t("deliveryReceiptSnapshotBadge")}</span>
            <button
              type="button"
              className="button secondary small"
              disabled={busy || previewState.status === "loading"}
              onClick={() => void reverifyDiskZip()}
            >
              {busy ? t("deliveryReverifyingZip") : t("deliveryReverifyZip")}
            </button>
          </div>
          <p className="muted small">{t("localReceiptNote")}</p>
          <dl className="metadata">
            <dt>{t("filePath")}</dt>
            <dd>
              <code>{action.receipt.path}</code>
            </dd>
            <dt>{t("receiptVerifiedAt")}</dt>
            <dd>{action.receipt.verified_at}</dd>
          </dl>
          <details className="inspect">
            <summary>{t("fingerprint")}</summary>
            <code>{action.receipt.sha256}</code>
          </details>
          <details
            className="inspect"
            onToggle={(event) => {
              const isOpen = event.currentTarget.open;
              setZipDetailsOpen(isOpen);
              if (
                isOpen &&
                !Array.isArray(action.receipt?.entries) &&
                previewState.status === "idle" &&
                resolvedProjectId
              ) {
                void loadZipPreview();
              }
            }}
          >
            <summary>{t("deliveryZipContents")}</summary>
            {(() => {
              const entries =
                previewState.status === "ready"
                  ? (previewState.entries ?? [])
                  : Array.isArray(action.receipt.entries)
                    ? action.receipt.entries
                    : null;
              const totalEntries =
                previewState.status === "ready" &&
                typeof previewState.totalEntries === "number"
                  ? previewState.totalEntries
                  : typeof action.receipt.total_entries === "number"
                    ? action.receipt.total_entries
                    : undefined;
              if (entries !== null) {
                if (!entries.length) {
                  return <p className="small muted">{t("deliveryPreviewEmpty")}</p>;
                }
                return (
                  <>
                    <ul className="delivery-zip-entries">
                      {entries.map((entry) => (
                        <li key={entry.name}>
                          <code>{entry.name}</code>{" "}
                          <span className="small muted">
                            ({formatEntryBytes(entry.size)})
                          </span>
                        </li>
                      ))}
                    </ul>
                    {typeof totalEntries === "number" &&
                      totalEntries > entries.length && (
                        <p className="small muted">
                          {t("deliveryPreviewTruncated")} ({entries.length} /{" "}
                          {totalEntries})
                        </p>
                      )}
                  </>
                );
              }
              if (previewState.status === "loading") {
                return <p className="small muted">{t("loadingPreview")}</p>;
              }
              if (previewState.status === "error") {
                return (
                  <div>
                    <p className="small muted" role="status">
                      {t("deliveryPreviewUnavailable")}
                    </p>
                    {resolvedProjectId && (
                      <button
                        type="button"
                        className="button secondary small"
                        onClick={() => void loadZipPreview()}
                      >
                        {t("deliveryPreviewLoad")}
                      </button>
                    )}
                  </div>
                );
              }
              return resolvedProjectId ? (
                <button
                  type="button"
                  className="button secondary small"
                  onClick={() => void loadZipPreview()}
                >
                  {t("deliveryPreviewLoad")}
                </button>
              ) : (
                <p className="small muted">{t("deliveryPreviewUnavailable")}</p>
              );
            })()}
          </details>
        </section>
      )}
    </article>
  );
}

const READINESS_CATEGORY_ORDER = [
  "manuscript_binding",
  "delivery_candidates",
  "paper_memory",
  "bibliography",
  "run_receipts",
  "stage_gates",
  "lineage",
] as const;

function verdictBadgeTone(verdict: ReadinessVerdict): string {
  if (verdict === "ready") return "good";
  if (verdict === "ready_with_waivers") return "warn";
  return "danger";
}

function verdictLabel(verdict: ReadinessVerdict, t: Translate): string {
  if (verdict === "ready") return t("readinessVerdictReady");
  if (verdict === "ready_with_waivers") {
    return t("readinessVerdictReadyWithWaivers");
  }
  return t("readinessVerdictNotReady");
}

function checkStatusTone(status: ReadinessCheckStatus): string {
  if (status === "pass") return "good";
  if (status === "block") return "danger";
  return "warn";
}

function checkStatusLabel(status: ReadinessCheckStatus, t: Translate): string {
  if (status === "pass") return t("readinessStatusPass");
  if (status === "warn") return t("readinessStatusWarn");
  if (status === "block") return t("readinessStatusBlock");
  return t("readinessStatusWaived");
}

function groupReadinessChecks(
  checks: SubmissionReadinessCheck[],
): [string, SubmissionReadinessCheck[]][] {
  const byCategory = new Map<string, SubmissionReadinessCheck[]>();
  for (const check of checks) {
    const key = check.category || "other";
    const bucket = byCategory.get(key);
    if (bucket) bucket.push(check);
    else byCategory.set(key, [check]);
  }
  const ordered: [string, SubmissionReadinessCheck[]][] = [];
  for (const category of READINESS_CATEGORY_ORDER) {
    const items = byCategory.get(category);
    if (items?.length) {
      ordered.push([category, items]);
      byCategory.delete(category);
    }
  }
  for (const [category, items] of byCategory.entries()) {
    ordered.push([category, items]);
  }
  return ordered;
}

export interface SubmissionReadinessPanelProps {
  projectId: string;
  projectRevision?: string | number;
  workspaceRoot?: string;
  t: Translate;
  onSaved?: (message: string) => Promise<void>;
}

/** Tier B opt-in submission readiness checklist with human-gated waivers. */
export function SubmissionReadinessPanel({
  projectId,
  projectRevision,
  workspaceRoot,
  t,
  onSaved,
}: SubmissionReadinessPanelProps) {
  const [readiness, setReadiness] =
    useState<SubmissionReadinessResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [mutatingId, setMutatingId] = useState<string | null>(null);
  const [waiverDraftCheckId, setWaiverDraftCheckId] = useState<string | null>(
    null,
  );
  const [error, setError] = useState<unknown>(null);

  const mountedRef = useRef(true);
  const readinessReqSeqRef = useRef(0);
  const contextRef = useRef({ projectId, projectRevision });
  contextRef.current = { projectId, projectRevision };

  const humanEnabled = Boolean(metaToken("research-hub-human-token"));

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    readinessReqSeqRef.current += 1;
    setReadiness(null);
    setWaiverDraftCheckId(null);
    setError(null);
    setLoading(false);
    setMutatingId(null);
  }, [projectId, projectRevision]);

  async function loadReadiness() {
    const seq = ++readinessReqSeqRef.current;
    const reqProject = projectId;
    const reqRevision = projectRevision;
    const isCurrent = () =>
      mountedRef.current &&
      readinessReqSeqRef.current === seq &&
      contextRef.current.projectId === reqProject &&
      contextRef.current.projectRevision === reqRevision;

    setLoading(true);
    setError(null);
    try {
      const result = await fetchSubmissionReadiness(reqProject);
      if (!isCurrent()) return;
      setReadiness(result);
    } catch (failure) {
      if (!isCurrent()) return;
      setError(failure);
    } finally {
      if (isCurrent()) {
        setLoading(false);
      }
    }
  }

  async function submitWaiver(
    action: "record" | "remove",
    checkId: string,
    actor?: string,
    rationale?: string,
  ) {
    const seq = ++readinessReqSeqRef.current;
    const reqProject = projectId;
    const reqRevision = projectRevision;
    const isCurrent = () =>
      mountedRef.current &&
      readinessReqSeqRef.current === seq &&
      contextRef.current.projectId === reqProject &&
      contextRef.current.projectRevision === reqRevision;

    setMutatingId(checkId);
    setError(null);
    try {
      const result = await mutateSubmissionWaiver(reqProject, {
        action,
        check_id: checkId,
        ...(action === "record" && readiness?.snapshot_fingerprint
          ? { snapshot_fingerprint: readiness.snapshot_fingerprint }
          : {}),
        ...(actor ? { actor } : {}),
        ...(rationale ? { rationale } : {}),
      });
      if (!isCurrent()) return;
      if (result.readiness) {
        setReadiness(result.readiness);
      } else {
        const refreshed = await fetchSubmissionReadiness(reqProject);
        if (!isCurrent()) return;
        setReadiness(refreshed);
      }
      if (!isCurrent()) return;
      if (action === "record") setWaiverDraftCheckId(null);
      await onSaved?.(
        t(action === "record" ? "waiverRecorded" : "waiverRemoved"),
      );
    } catch (failure) {
      if (!isCurrent()) return;
      setError(failure);
    } finally {
      if (isCurrent()) {
        setMutatingId(null);
      }
    }
  }

  const errorHint =
    error instanceof ApiError ? apiErrorCodeHint(error.code, t) : null;
  const groupedChecks = readiness ? groupReadinessChecks(readiness.checks) : [];
  const staleWaiversByCheckId = new Map(
    (readiness?.waivers ?? [])
      .filter((w) => w.status === "stale")
      .map((w) => [w.check_id, w]),
  );

  return (
    <Panel
      title={t("submissionReadinessTitle")}
      className="submission-readiness-panel"
      meta={
        readiness ? (
          <span className={`badge ${verdictBadgeTone(readiness.verdict)}`}>
            <span aria-hidden="true" className="badge-dot" />
            {verdictLabel(readiness.verdict, t)}
          </span>
        ) : undefined
      }
    >
      <div className="tool-intro">
        <p>{t("submissionReadinessScopeNote")}</p>
        <div className="button-row">
          <button
            type="button"
            className="button secondary"
            disabled={loading || mutatingId !== null}
            onClick={() => void loadReadiness()}
          >
            {loading
              ? t("loadingReadiness")
              : readiness
                ? t("refreshSubmissionReadiness")
                : t("loadSubmissionReadiness")}
          </button>
        </div>
        {!humanEnabled && (
          <HumanApproveNotice
            workspaceRoot={workspaceRoot}
            messageKey="waiverHumanUnavailable"
            className="small muted readiness-human-note"
            t={t}
          />
        )}
        {error !== null && (
          <>
            <ErrorMessage error={error} t={t} />
            {errorHint && <p className="small muted">{errorHint}</p>}
          </>
        )}
      </div>

      {!readiness && !loading && (
        <div className="readiness-body">
          <EmptyState compact>{t("readinessIdlePrompt")}</EmptyState>
        </div>
      )}

      {readiness && (
        <div className="readiness-body">
          <div className="notice readiness-nonauth-banner" role="status">
            <strong>{t("readinessPublicationUnauthorized")}</strong>
            <span>{t("semanticNotPerformed")}</span>
          </div>

          <dl className="overview-lit-metrics readiness-metrics">
            <div>
              <dt>{t("readinessBlockingCount")}</dt>
              <dd>{readiness.blocking_count}</dd>
            </div>
            <div>
              <dt>{t("readinessWarningCount")}</dt>
              <dd>{readiness.warning_count}</dd>
            </div>
            <div>
              <dt>{t("readinessWaivedCount")}</dt>
              <dd>{readiness.waived_count}</dd>
            </div>
            <div>
              <dt>{t("readinessSnapshotFingerprint")}</dt>
              <dd className="readiness-fingerprint">
                <code>{readiness.snapshot_fingerprint}</code>
              </dd>
            </div>
          </dl>

          {groupedChecks.length === 0 ? (
            <EmptyState compact>{t("noReadinessChecks")}</EmptyState>
          ) : (
            <div className="readiness-categories">
              {groupedChecks.map(([category, items]) => (
                <section
                  key={category}
                  className="readiness-category"
                  aria-label={readinessCategoryLabel(category, t)}
                >
                  <h3>{readinessCategoryLabel(category, t)}</h3>
                  <div className="readiness-check-list">
                    {items.map((check) => {
                      const staleTargetId = check.id.startsWith("waiver.stale.")
                        ? check.id.slice("waiver.stale.".length)
                        : null;
                      const staleWaiver = staleTargetId
                        ? staleWaiversByCheckId.get(staleTargetId)
                        : undefined;
                      const isStaleWaiver = Boolean(staleTargetId);
                      const canWaive =
                        check.waivable === true &&
                        (check.status === "warn" || check.status === "block");
                      const canRemoveWaiver =
                        check.status === "waived" || isStaleWaiver;
                      const removeTargetId = staleTargetId ?? check.id;
                      const waiverActor =
                        check.waiver?.actor ?? staleWaiver?.actor;
                      const waiverRationale =
                        check.waiver?.rationale ?? staleWaiver?.rationale;
                      const draftOpen = waiverDraftCheckId === check.id;
                      const rowBusy = mutatingId === removeTargetId;
                      return (
                        <article
                          key={check.id}
                          className="readiness-check-row"
                        >
                          <div className="readiness-check-header">
                            <div className="readiness-check-title">
                              <strong>{check.title}</strong>
                              <code>{check.id}</code>
                            </div>
                            <div className="readiness-check-badges">
                              {isStaleWaiver && (
                                <span className="badge warn">
                                  {t("readinessWaiverStale")}
                                </span>
                              )}
                              <span
                                className={`badge ${checkStatusTone(check.status)}`}
                              >
                                <span
                                  aria-hidden="true"
                                  className="badge-dot"
                                />
                                {checkStatusLabel(check.status, t)}
                              </span>
                            </div>
                          </div>
                          <ReadText value={check.detail} />
                          {(waiverActor || waiverRationale) && (
                            <dl className="metadata readiness-waiver-meta">
                              {waiverActor && (
                                <>
                                  <dt>{t("readinessWaivedBy")}</dt>
                                  <dd>{waiverActor}</dd>
                                </>
                              )}
                              {waiverRationale && (
                                <>
                                  <dt>{t("readinessWaiverRationale")}</dt>
                                  <dd>{waiverRationale}</dd>
                                </>
                              )}
                            </dl>
                          )}
                          {(canWaive || canRemoveWaiver) && (
                            <div className="readiness-waiver-controls">
                              <div className="button-row">
                                {canWaive && (
                                  <button
                                    type="button"
                                    className="button secondary small"
                                    disabled={!humanEnabled || rowBusy}
                                    onClick={() =>
                                      setWaiverDraftCheckId(
                                        draftOpen ? null : check.id,
                                      )
                                    }
                                  >
                                    {draftOpen
                                      ? t("cancel")
                                      : t("recordWaiverBtn")}
                                  </button>
                                )}
                                {canRemoveWaiver && (
                                  <button
                                    type="button"
                                    className="button secondary small"
                                    disabled={!humanEnabled || rowBusy}
                                    onClick={() =>
                                      void submitWaiver("remove", removeTargetId)
                                    }
                                  >
                                    {t("removeWaiverBtn")}
                                  </button>
                                )}
                              </div>
                              {draftOpen && humanEnabled && (
                                <div className="decision-box readiness-waiver-form">
                                  <MutationForm
                                    t={t}
                                    submit={t("recordWaiverBtn")}
                                    successMessage={false}
                                    disabled={rowBusy}
                                    fields={[
                                      {
                                        name: "actor",
                                        label: t("waiverActorLabel"),
                                      },
                                      {
                                        name: "rationale",
                                        label: t("waiverRationaleLabel"),
                                        textarea: true,
                                      },
                                    ]}
                                    onSubmit={async (data) => {
                                      await submitWaiver(
                                        "record",
                                        check.id,
                                        String(data.get("actor") ?? "").trim(),
                                        String(
                                          data.get("rationale") ?? "",
                                        ).trim(),
                                      );
                                    }}
                                  />
                                </div>
                              )}
                            </div>
                          )}
                        </article>
                      );
                    })}
                  </div>
                </section>
              ))}
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}
