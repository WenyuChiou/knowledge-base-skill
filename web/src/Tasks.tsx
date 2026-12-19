import { useCallback, useEffect, useId, useRef, useState } from "react";
import { ApiError, api, downloadPacket, metaToken, segment } from "./api";
import {
  Disclosure,
  ErrorMessage,
  InspectJson,
  MutationForm,
  ReadText,
  SmallLabel,
  StatusBadge,
} from "./components";
import { apiErrorCodeHint, operationLabel, type Translate } from "./i18n";
import { AbstractDraftReview, uncertainMutation } from "./AbstractDraft";
import type { Operation, Task, TaskPreviewResponse } from "./types";
import { TaskWorkingSummaryEditor } from "./WorkingSummaryEditor";
import { taskFreshnessStatus } from "./taskFreshness";
import { decisionHelp, HumanApproveNotice } from "./HumanApproveNotice";

export interface TaskComposerProps {
  projectId: string;
  operation: Operation;
  t: Translate;
  onSaved: (message: string) => Promise<void>;
}
export function TaskComposer({
  projectId,
  operation,
  t,
  onSaved,
}: TaskComposerProps) {
  const operations: Operation[] = [
    "frame",
    "synthesize",
    "outline",
    "draft",
    "review",
    "revise",
    "rebuttal",
    "audit",
  ];
  return (
    <MutationForm
      key={operation}
      t={t}
      submit={t("createTask")}
      note={t("taskHelp")}
      fields={[
        {
          name: "operation",
          label: t("operation"),
          defaultValue: operation,
          options: operations.map((value) => ({
            value,
            label: t(operationLabel(value)),
          })),
        },
        {
          name: "mode",
          label: t("mode"),
          options: [
            { value: "handoff", label: t("handoff") },
            { value: "connected", label: t("connected") },
          ],
        },
        { name: "instructions", label: t("instructions"), textarea: true },
      ]}
      onSubmit={async (data) => {
        await api(
          `/projects/${segment(projectId)}/tasks`,
          Object.fromEntries(data),
        );
        await onSaved(t("taskCreated"));
      }}
    />
  );
}

export function parseOutputArtifacts(
  value: string,
): { path: string; sha256: string }[] {
  return value
    .split(/\r?\n/)
    .filter((line) => line.trim())
    .map((line) => {
      const separator = line.lastIndexOf("|");
      const path = line.slice(0, separator).trim();
      const sha256 = line.slice(separator + 1).trim();
      if (separator < 1 || !path || !/^[0-9a-fA-F]{64}$/.test(sha256))
        throw new Error("invalid_artifacts");
      return { path, sha256 };
    });
}

const MAX_IMPORT_JSON_BYTES = 2 * 1024 * 1024;

async function readTextFromFile(file: File): Promise<string> {
  if (typeof file.text === "function") {
    return file.text();
  }
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("file_read_failed"));
    reader.readAsText(file);
  });
}

function ImportHostOutputForm({
  task,
  t,
  onSaved,
}: {
  task: Task;
  t: Translate;
  onSaved: (message: string) => Promise<void>;
}) {
  const formId = useId();
  const [inputHash, setInputHash] = useState(task.input_hash ?? "");
  const inputHashEditedRef = useRef(false);
  const lastTaskIdRef = useRef(task.id);
  const [prose, setProse] = useState("");
  const [status, setStatus] = useState<"completed" | "failed">("completed");
  const [artifactsText, setArtifactsText] = useState("");
  const [fileError, setFileError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [savedNote, setSavedNote] = useState(false);

  useEffect(() => {
    if (lastTaskIdRef.current !== task.id) {
      lastTaskIdRef.current = task.id;
      inputHashEditedRef.current = false;
      setInputHash(task.input_hash ?? "");
      return;
    }
    if (!inputHashEditedRef.current) {
      setInputHash(task.input_hash ?? "");
    }
  }, [task.id, task.input_hash]);

  async function handleJsonFileChange(
    event: React.ChangeEvent<HTMLInputElement>,
  ) {
    const input = event.currentTarget;
    const file = input.files?.[0];
    if (!file) return;
    setFileError(null);
    try {
      if (file.size > MAX_IMPORT_JSON_BYTES) {
        setFileError(t("importJsonInvalid"));
        return;
      }
      const raw = await readTextFromFile(file);
      const parsed: unknown = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setFileError(t("importJsonInvalid"));
        return;
      }
      const obj = parsed as Record<string, unknown>;
      const expectedTaskHash = (task.input_hash ?? "").trim();
      if (typeof obj.input_hash !== "string" || !obj.input_hash.trim()) {
        setFileError(t("importJsonMissingHash"));
        return;
      }
      const nextInputHash = obj.input_hash.trim();
      if (
        !expectedTaskHash ||
        nextInputHash.toLowerCase() !== expectedTaskHash.toLowerCase()
      ) {
        setFileError(t("importJsonHashMismatch"));
        return;
      }

      let nextProse = "";
      if ("prose" in obj && obj.prose !== undefined && obj.prose !== null) {
        if (typeof obj.prose !== "string") {
          setFileError(t("importJsonInvalid"));
          return;
        }
        nextProse = obj.prose;
      }
      let nextStatus: "completed" | "failed" = "completed";
      if ("status" in obj && obj.status !== undefined && obj.status !== null) {
        if (obj.status !== "completed" && obj.status !== "failed") {
          setFileError(t("importJsonInvalid"));
          return;
        }
        nextStatus = obj.status;
      }
      let nextArtifactsText = "";
      if ("artifacts" in obj && obj.artifacts !== undefined && obj.artifacts !== null) {
        if (typeof obj.artifacts === "string") {
          nextArtifactsText = obj.artifacts;
        } else if (Array.isArray(obj.artifacts)) {
          const lines: string[] = [];
          for (const item of obj.artifacts) {
            if (
              !item ||
              typeof item !== "object" ||
              typeof (item as { path?: unknown }).path !== "string" ||
              !(item as { path: string }).path.trim() ||
              typeof (item as { sha256?: unknown }).sha256 !== "string" ||
              !/^[0-9a-fA-F]{64}$/.test((item as { sha256: string }).sha256.trim())
            ) {
              setFileError(t("importJsonInvalid"));
              return;
            }
            const entry = item as { path: string; sha256: string };
            lines.push(`${entry.path.trim()} | ${entry.sha256.trim()}`);
          }
          nextArtifactsText = lines.join("\n");
        } else {
          setFileError(t("importJsonInvalid"));
          return;
        }
      }

      inputHashEditedRef.current = false;
      setInputHash(nextInputHash);
      setProse(nextProse);
      setStatus(nextStatus);
      setArtifactsText(nextArtifactsText);
      setSavedNote(false);
      setError(null);
    } catch {
      setFileError(t("importJsonInvalid"));
    } finally {
      input.value = "";
    }
  }

  return (
    <form
      className="record-form"
      aria-busy={busy}
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy) return;
        setBusy(true);
        setError(null);
        setFileError(null);
        setSavedNote(false);
        try {
          let artifacts: { path: string; sha256: string }[];
          try {
            artifacts = parseOutputArtifacts(artifactsText);
          } catch {
            throw new Error(t("invalidArtifacts"));
          }
          await api(`/tasks/${segment(task.id)}/result`, {
            input_hash: inputHash,
            prose,
            status,
            artifacts,
          });
          inputHashEditedRef.current = false;
          setInputHash(task.input_hash ?? "");
          setProse("");
          setStatus("completed");
          setArtifactsText("");
          setSavedNote(true);
          await onSaved(t("resultImported"));
        } catch (failure) {
          setError(failure);
        } finally {
          setBusy(false);
        }
      }}
    >
      <p className="form-note">{t("importHelp")}</p>
      <div className="field field-wide">
        <label htmlFor={`${formId}-json-file`}>{t("importJsonFile")}</label>
        <input
          id={`${formId}-json-file`}
          type="file"
          accept=".json,application/json"
          disabled={busy}
          onChange={(e) => void handleJsonFileChange(e)}
        />
        {fileError && (
          <p role="alert" className="small bad-text">
            {fileError}
          </p>
        )}
      </div>
      <fieldset disabled={busy}>
        <div className="form-grid">
          <div className="field">
            <label htmlFor={`${formId}-input-hash`}>
              {t("inputHash")}
              <span aria-hidden="true" className="required-dot">
                {" "}
                ·
              </span>
            </label>
            <input
              id={`${formId}-input-hash`}
              name="input_hash"
              required
              pattern="[0-9a-fA-F]{64}"
              maxLength={64}
              value={inputHash}
              aria-describedby={`${formId}-input-hash-hint`}
              onChange={(e) => {
                inputHashEditedRef.current = true;
                setInputHash(e.target.value);
              }}
            />
            <small id={`${formId}-input-hash-hint`}>{t("inputHashHelp")}</small>
          </div>
          <div className="field field-wide">
            <label htmlFor={`${formId}-prose`}>
              {t("prose")}
              <span aria-hidden="true" className="required-dot">
                {" "}
                ·
              </span>
            </label>
            <textarea
              id={`${formId}-prose`}
              name="prose"
              rows={3}
              required
              maxLength={40000}
              value={prose}
              onChange={(e) => setProse(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={`${formId}-status`}>
              {t("outputStatus")}
              <span aria-hidden="true" className="required-dot">
                {" "}
                ·
              </span>
            </label>
            <select
              id={`${formId}-status`}
              name="status"
              required
              value={status}
              onChange={(e) =>
                setStatus(e.target.value === "failed" ? "failed" : "completed")
              }
            >
              <option value="completed">{t("completedOption")}</option>
              <option value="failed">{t("failedOption")}</option>
            </select>
          </div>
          <div className="field field-wide">
            <label htmlFor={`${formId}-artifacts`}>{t("outputArtifacts")}</label>
            <textarea
              id={`${formId}-artifacts`}
              name="artifacts"
              rows={3}
              maxLength={40000}
              value={artifactsText}
              aria-describedby={`${formId}-artifacts-hint`}
              onChange={(e) => setArtifactsText(e.target.value)}
            />
            <small id={`${formId}-artifacts-hint`}>{t("outputArtifactsHelp")}</small>
          </div>
        </div>
        <button className="button primary" type="submit">
          {busy ? t("saving") : t("importAction")}
        </button>
      </fieldset>
      {error !== null && <ErrorMessage error={error} t={t} />}
      {savedNote && (
        <p role="status" className="saved-note">
          ✓ {t("saved")}
        </p>
      )}
    </form>
  );
}

export interface TaskCardProps {
  active?: boolean;
  task: Task;
  runnerAvailable?: boolean;
  onReturnToSource?: (sourceId: string) => void;
  approvalMessage: string;
  workspaceRoot?: string;
  t: Translate;
  onSaved: (message: string) => Promise<void>;
}
export function TaskCard({
  task,
  active = true,
  approvalMessage,
  workspaceRoot,
  t,
  onSaved,
  runnerAvailable = false,
  onReturnToSource,
}: TaskCardProps) {
  const revisionHeadingId = useId();
  const revision = taskFreshnessStatus(task);
  const abstractDraft = task.operation === "paper-abstract-draft";
  const [busy, setBusy] = useState(false);
  const [inputHashCopied, setInputHashCopied] = useState(false);
  const [summaryOpen, setSummaryOpen] = useState(false);
  // A provenance refresh may unmount the editor while its POST is still in flight.
  // Track those requests separately; an old settlement must not unlock a new editor.
  const [pendingSummarySaves, setPendingSummarySaves] = useState(0);
  const summarySavePending = useCallback((pending: boolean) => {
    setPendingSummarySaves(count => count + (pending ? 1 : -1));
  }, []);
  const summaryOwnsTask = summaryOpen || pendingSummarySaves > 0;
  const [error, setError] = useState<unknown>(null);
  const [runLocked, setRunLocked] = useState(false);
  const runLock = useRef(false);
  const [runUncertain, setRunUncertain] = useState(false);
  const previewKey = `${task.id}:${task.action_hash}`;
  const previewKeyRef = useRef(previewKey);
  previewKeyRef.current = previewKey;
  const [previewState, setPreviewState] = useState<{
    key: string;
    status: "loading" | "ready" | "unavailable";
    data?: TaskPreviewResponse;
  } | null>(null);
  const previewMountedRef = useRef(true);
  useEffect(() => {
    previewMountedRef.current = true;
    return () => {
      previewMountedRef.current = false;
    };
  }, []);
  async function copyInputHash(value: string) {
    if (!navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(value);
      setInputHashCopied(true);
    } catch {
      /* Clipboard blocked; hash remains visible in <code>. */
    }
  }
  async function loadCandidatePreview() {
    if (abstractDraft || !task.result) return;
    const reqKey = previewKey;
    setPreviewState({ key: reqKey, status: "loading" });
    try {
      const data = await api<TaskPreviewResponse>(
        `/tasks/${segment(task.id)}/preview`,
      );
      if (!previewMountedRef.current || previewKeyRef.current !== reqKey) return;
      if (!data || typeof data !== "object" || !Array.isArray(data.candidates)) {
        setPreviewState({ key: reqKey, status: "unavailable" });
        return;
      }
      setPreviewState({ key: reqKey, status: "ready", data });
    } catch {
      if (previewMountedRef.current && previewKeyRef.current === reqKey) {
        setPreviewState({ key: reqKey, status: "unavailable" });
      }
    }
  }
  useEffect(() => {
    // A new object with the same preparable state is not a receipt that an
    // uncertain Run never started. Only observed post-claim/review/terminal
    // state resolves this local uncertainty; never retry the write here.
    if (
      [
        "running",
        "awaiting_human",
        "completed",
        "failed",
        "cancelled",
        "declined",
        "blocked",
      ].includes(task.status)
    ) {
      runLock.current = false;
      setRunLocked(false);
      setRunUncertain(false);
    }
  }, [task]);
  const humanEnabled = Boolean(metaToken("research-hub-human-token"));
  const runnable =
    task.mode === "connected" &&
    ["ready", "awaiting_agent"].includes(task.status);
  const importable =
    !abstractDraft &&
    ["ready", "awaiting_agent", "blocked"].includes(task.status);
  const handoffable =
    !abstractDraft &&
    task.mode === "handoff" &&
    task.status === "awaiting_agent";
  const cancellable = [
    "ready",
    "awaiting_agent",
    "running",
    "awaiting_human",
    "blocked",
  ].includes(task.status);
  async function action(kind: "run" | "handoff" | "cancel" | "recover") {
    if (summaryOwnsTask || busy) return;
    if (abstractDraft && kind === "run" && runLock.current) return;
    setBusy(true);
    setError(null);
    if (abstractDraft && kind === "run") {
      runLock.current = true;
      setRunLocked(true);
    }
    try {
      const value = await api<{ ok: true; task: Task; packet?: unknown }>(
        `/tasks/${segment(task.id)}/${kind}`,
        {},
      );
      if (kind === "handoff") {
        if (!value.packet)
          throw new Error("The handoff response did not contain a packet.");
        downloadPacket(value.packet, task.id);
      }
      const message =
        kind === "run"
          ? "runStarted"
          : kind === "handoff"
            ? "handoffDownloaded"
            : kind === "cancel"
              ? "taskCancelled"
              : "recoveryInspected";
      await onSaved(t(message));
    } catch (failure) {
      setError(failure);
      if (abstractDraft && kind === "run") {
        setRunUncertain(uncertainMutation(failure));
        if (!uncertainMutation(failure)) {
          runLock.current = false;
          setRunLocked(false);
        }
      }
    } finally {
      setBusy(false);
    }
  }
  return (
    <article className="task-card">
      <div className="task-heading">
        <div>
          <SmallLabel>
            {task.mode === "connected" ? t("connected") : t("handoff")}
          </SmallLabel>
          <h3>{t(operationLabel(task.operation))}</h3>
          <code className="record-id">{task.id}</code>
        </div>
        <StatusBadge status={task.status} t={t} />
      </div>
      <section
        className="tool-intro task-revision"
        aria-labelledby={revisionHeadingId}
      >
        <h4 id={revisionHeadingId}>{t("taskRevisionCheck")}</h4>
        <p>
          <strong>
            {t(
              revision === "current"
                ? "taskRevisionCurrent"
                : revision === "stale"
                  ? "taskRevisionStale"
                  : "taskRevisionUnknown",
            )}
          </strong>
        </p>
        <p>
          {t(
            revision === "current"
              ? "taskRevisionCurrentNote"
              : revision === "stale"
                ? "taskRevisionStaleNote"
                : "taskRevisionUnknownNote",
          )}
        </p>
        {task.status === "completed" && revision !== "current" && (
          <p>{t("taskRevisionHistoricalAcceptance")}</p>
        )}
      </section>
      <div className="button-row">
        {runnable && (
          <button
            className="button primary"
            disabled={
              busy || summaryOwnsTask || (abstractDraft && (!runnerAvailable || runLocked))
            }
            onClick={() => void action("run")}
          >
            {busy ? t("preparing") : t("runTask")}{" "}
            <span aria-hidden="true">↗</span>
          </button>
        )}
        {handoffable && (
          <button
            className="button secondary"
            disabled={busy || summaryOwnsTask}
            onClick={() => void action("handoff")}
          >
            {busy ? t("preparing") : t("downloadHandoff")}{" "}
            <span aria-hidden="true">↓</span>
          </button>
        )}
        {cancellable && (
          <button
            className="button secondary"
            disabled={busy || summaryOwnsTask}
            onClick={() => void action("cancel")}
          >
            {t("cancelTask")}
          </button>
        )}
      </div>
      {abstractDraft && (
        <>
          {runUncertain && <p role="status">{t("abstractRunUncertain")}</p>}
          {task.mode === "handoff" && (
            <p role="status">{t("abstractHandoffUnsupported")}</p>
          )}
          {!runnerAvailable && (
            <p role="status">{t("abstractRunnerUnavailable")}</p>
          )}
          {summaryOwnsTask && <p role="status">{t(summaryOpen ? "taskWorkingSummaryFinishFirst" : "taskWorkingSummarySavingFirst")}</p>}
          <TaskWorkingSummaryEditor active={active && !busy} task={task} t={t} onSessionChange={setSummaryOpen} onSavePendingChange={summarySavePending} onSaved={() => onSaved(t("workingSummarySaved"))}/>
          <AbstractDraftReview
            task={task}
            t={t}
            onReturnToSource={onReturnToSource}
          />
        </>
      )}
      {task.status === "running" && (
        <Disclosure title={t("taskRecovery")}>
          <div className="tool-intro">
            <p>{t("taskRecoveryNote")}</p>
            <button
              className="button secondary"
              disabled={busy || summaryOwnsTask}
              onClick={() => void action("recover")}
            >
              {t("inspectInterruptedRun")}
            </button>
          </div>
        </Disclosure>
      )}
      {error !== null && (
        <>
          <ErrorMessage
            error={error}
            t={t}
            guidance={runUncertain ? "uncertain" : "retry"}
          />
          {error instanceof ApiError && apiErrorCodeHint(error.code, t) && (
            <p className="small muted">{apiErrorCodeHint(error.code, t)}</p>
          )}
        </>
      )}
      {task.error && <ErrorMessage error={new Error(task.error)} t={t} />}
      {task.blocker && <p role="status">{task.blocker}</p>}
      {task.execution_provenance && (
        <InspectJson
          title={t("taskDiagnostics")}
          value={task.execution_provenance}
        />
      )}
      <details className="inspect">
        <summary>{t("taskDetails")}</summary>
        <dl className="metadata">
          <dt>{t("actionHash")}</dt>
          <dd>
            <code>{task.action_hash}</code>
          </dd>
          {task.input_hash && (
            <>
              <dt>{t("inputHash")}</dt>
              <dd>
                <code>{task.input_hash}</code>{" "}
                <button
                  type="button"
                  className="button text-button small"
                  onClick={() => void copyInputHash(task.input_hash!)}
                >
                  {t("copyInputHash")}
                </button>
                {inputHashCopied && (
                  <span role="status" className="small muted">
                    {" "}
                    ✓ {t("inputHashCopied")}
                  </span>
                )}
              </dd>
            </>
          )}
          <dt>{t("status")}</dt>
          <dd>{task.status}</dd>
        </dl>
      </details>
      {task.result ? (
        (() => {
          const resultObj =
            typeof task.result === "object" && task.result !== null
              ? (task.result as Record<string, unknown>)
              : null;
          const resultProse =
            resultObj && typeof resultObj.prose === "string"
              ? resultObj.prose.trim()
              : "";
          const activePreview =
            previewState?.key === previewKey ? previewState : null;
          const previewProse =
            !resultProse && activePreview?.data?.prose
              ? activePreview.data.prose.trim()
              : "";
          const displayProse = resultProse || previewProse;
          return (
            <>
              {!abstractDraft && displayProse && (
                <section className="task-prose-preview">
                  <SmallLabel>{t("prose")}</SmallLabel>
                  <ReadText value={displayProse} />
                </section>
              )}
              {!abstractDraft && (
                <div className="candidate-preview-section">
                  <div className="button-row">
                    <button
                      type="button"
                      className="button secondary small"
                      disabled={activePreview?.status === "loading"}
                      onClick={() => void loadCandidatePreview()}
                    >
                      {activePreview?.status === "loading"
                        ? t("loadingPreview")
                        : t("previewCandidates")}
                    </button>
                  </div>
                  {activePreview?.status === "unavailable" && (
                    <p className="small muted" role="status">
                      {t("previewUnavailable")}
                    </p>
                  )}
                  {activePreview?.status === "ready" && activePreview.data && (
                    <div className="candidate-preview-list">
                      {activePreview.data.candidates.length === 0 ? (
                        <p className="small muted">{t("noCandidateFiles")}</p>
                      ) : (
                        activePreview.data.candidates.map((cand, idx) => {
                          const badgeTone =
                            cand.status === "verified"
                              ? "good"
                              : cand.status === "hash_mismatch" ||
                                  cand.status === "missing"
                                ? "danger"
                                : "neutral";
                          const badgeText =
                            cand.status === "verified"
                              ? t("candidateVerificationVerified")
                              : cand.status === "hash_mismatch"
                                ? t("candidateVerificationMismatch")
                                : cand.status === "missing"
                                  ? t("candidateVerificationMissing")
                                  : cand.status;
                          return (
                            <article
                              className="candidate-preview-card"
                              key={`${cand.path}-${idx}`}
                            >
                              <div className="task-heading">
                                <code>{cand.path}</code>
                                {badgeText && (
                                  <span className={`badge ${badgeTone}`}>
                                    {badgeText}
                                  </span>
                                )}
                              </div>
                              {cand.baseline_path && (
                                <p className="small">
                                  <SmallLabel>{t("baselinePath")}</SmallLabel>{" "}
                                  <code>{cand.baseline_path}</code>
                                </p>
                              )}
                              {cand.kind === "docx_structure" && (
                                <div className="notice" role="status">
                                  <strong>{t("docxPreviewDisclaimer")}</strong>
                                  {cand.coverage_notice && (
                                    <p className="small">{cand.coverage_notice}</p>
                                  )}
                                  {(cand.has_tracked_changes ||
                                    cand.has_comments) && (
                                    <div className="button-row">
                                      {cand.has_tracked_changes && (
                                        <span className="badge warn">
                                          {t("docxTrackedChanges")}
                                        </span>
                                      )}
                                      {cand.has_comments && (
                                        <span className="badge warn">
                                          {t("docxComments")}
                                        </span>
                                      )}
                                    </div>
                                  )}
                                </div>
                              )}
                              {cand.kind !== "docx_structure" &&
                                cand.coverage_notice && (
                                  <p className="small muted">
                                    {cand.coverage_notice}
                                  </p>
                                )}
                              {cand.unified_diff && (
                                <div>
                                  <SmallLabel>{t("baselineDiff")}</SmallLabel>
                                  <pre className="candidate-diff">
                                    {cand.unified_diff}
                                  </pre>
                                </div>
                              )}
                              {typeof cand.content === "string" &&
                                cand.content.length > 0 && (
                                  <div>
                                    <SmallLabel>
                                      {t("candidateContent")}
                                    </SmallLabel>
                                    <pre className="candidate-content">
                                      {cand.content}
                                    </pre>
                                  </div>
                                )}
                            </article>
                          );
                        })
                      )}
                    </div>
                  )}
                </div>
              )}
              <InspectJson title={t("taskOutput")} value={task.result} />
            </>
          );
        })()
      ) : !task.error && !task.blocker ? (
        <p className="muted small">{t("noOutput")}</p>
      ) : null}
      {importable && (
        <Disclosure title={t("importResult")}>
          <ImportHostOutputForm task={task} t={t} onSaved={onSaved} />
        </Disclosure>
      )}
      {task.status === "awaiting_human" && (
        <section className="decision-box">
          <h4>{t("humanDecision")}</h4>
          <p>{t("executionNote")}</p>
          {humanEnabled ? (
            <MutationForm
              key={task.action_hash}
              disabled={busy || summaryOwnsTask}
              t={t}
              submit={t("recordDecision")}
              fields={[
                {
                  name: "outcome",
                  label: t("outcome"),
                  options: [
                    { value: "revise", label: t("requestRevision") },
                    { value: "accept", label: t("accept") },
                    { value: "decline", label: t("decline") },
                    { value: "cancel", label: t("cancelTask") },
                  ],
                },
                { name: "actor", label: t("actor") },
                { name: "rationale", label: t("rationale"), textarea: true },
              ]}
              onSubmit={async (data) => {
                if (summaryOwnsTask || busy) return;
                setBusy(true);
                try {
                  await api(`/tasks/${segment(task.id)}/decision`, {
                    ...Object.fromEntries(data),
                    action_hash: task.action_hash,
                  });
                  await onSaved(t("decisionSaved"));
                } finally {
                  setBusy(false);
                }
              }}
            />
          ) : (
            <>
              <HumanApproveNotice workspaceRoot={workspaceRoot} className="" t={t} />
              <pre className="cli-instruction">
                {approvalMessage.includes("research-hub task decide")
                  ? decisionHelp("task", task.id)
                  : approvalMessage}
              </pre>
              <button className="button secondary" disabled>
                {t("recordDecision")}
              </button>
            </>
          )}
        </section>
      )}
    </article>
  );
}
