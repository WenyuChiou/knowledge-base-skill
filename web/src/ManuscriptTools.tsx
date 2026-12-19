import { useEffect, useId, useRef, useState } from "react";
import {
  ApiError,
  api,
  auditProject,
  runApplyVerifiedPass,
  runFigureStyleAudit,
  runManuscriptCheck,
  runManuscriptLedger,
  runRevisionTriad,
  runScopedPass,
  segment,
  type AuditReport,
} from "./api";
import {
  ErrorMessage,
  InspectJson,
  MutationForm,
  Panel,
  ReadText,
  SmallLabel,
} from "./components";
import {
  apiErrorCodeHint,
  impactReasonLabel,
  impactSectionLabel,
  paperAuthorityLabel,
  pickLocale,
  projectWarningLabel,
  type Translate,
} from "./i18n";
import type {
  ApplyPassDocxMode,
  ApplyVerifiedPassResponse,
  Artifact,
  Capability,
  DocxAuditMode,
  FigureStyleResponse,
  LedgerAction,
  LedgerResponse,
  Locale,
  ManuscriptCheckResponse,
  ManuscriptCheckStage,
  ProjectDetail,
  ScopedPassMode,
  ScopedPassResponse,
  ScopedPassVerificationMode,
  TriadResponse,
  TriadStage,
} from "./types";

interface ImpactReport {
  ok: true;
  impacts: { source: string; affected: string[]; reason: string }[];
  stale_tasks: {
    task_id: string;
    status: string;
    reason: string;
    acceptance_current: false;
  }[];
  stale_impact?: import("./types").StaleImpactSummary;
  automatic_semantic_sync: false;
}

type WritingTab =
  | "audit"
  | "check"
  | "ledger"
  | "triad"
  | "scoped-pass"
  | "figure-style";

function splitCsvList(raw: string): string[] {
  return raw
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

interface ToolReportViewProps {
  ok: boolean;
  passedText: string;
  findingsText: string;
  ariaLabel: string;
  report: unknown;
  exitCode: number;
  adapterSha256: string;
  checkedFiles?: Record<string, string>;
  passDir?: string;
  t: Translate;
}

function formatReportFinding(item: unknown): string | null {
  if (typeof item === "string") {
    const trimmed = item.trim();
    return trimmed || null;
  }
  if (!item || typeof item !== "object" || Array.isArray(item)) return null;
  const rec = item as Record<string, unknown>;
  const code = typeof rec.code === "string" ? rec.code.trim() : "";
  const msg =
    [rec.message, rec.summary, rec.title, rec.detail, rec.reason]
      .find((v): v is string => typeof v === "string" && v.trim().length > 0)
      ?.trim() ?? "";
  if (code && msg) return `${code}: ${msg}`;
  return msg || code || null;
}

interface ReportSummaryData {
  headline: string;
  prose?: string;
  metrics: { label: string; value: string }[];
  findings: string[];
}

function summarizeToolReport(
  report: unknown,
  ok: boolean,
  t: Translate,
): ReportSummaryData {
  const defaultHeadline = ok
    ? t("writingReportSummaryOk")
    : t("writingReportSummaryIssues");
  if (typeof report === "string") {
    const trimmed = report.trim();
    if (!trimmed) return { headline: defaultHeadline, metrics: [], findings: [] };
    const prose =
      trimmed.length > 320 ? `${trimmed.slice(0, 320).trimEnd()}…` : trimmed;
    return { headline: defaultHeadline, prose, metrics: [], findings: [] };
  }
  if (Array.isArray(report)) {
    const findings = report
      .map(formatReportFinding)
      .filter((v): v is string => Boolean(v))
      .slice(0, 5);
    return {
      headline: defaultHeadline,
      metrics: [],
      findings,
    };
  }
  if (!report || typeof report !== "object") {
    return { headline: defaultHeadline, metrics: [], findings: [] };
  }

  const obj = report as Record<string, unknown>;
  const headlineKey = ["summary", "message", "detail"].find(
    (k) => typeof obj[k] === "string" && (obj[k] as string).trim().length > 0,
  );
  const headline = headlineKey
    ? (obj[headlineKey] as string).trim()
    : defaultHeadline;

  const metrics: { label: string; value: string }[] = [];
  const findings: string[] = [];
  const findingKeys = new Set([
    "findings",
    "blocking_findings",
    "diagnostic_findings",
    "warnings",
    "errors",
    "issues",
    "diagnostics",
  ]);

  for (const [key, val] of Object.entries(obj)) {
    if (key === headlineKey) continue;
    if (Array.isArray(val)) {
      if (metrics.length < 8) {
        metrics.push({ label: key.replace(/_/g, " "), value: String(val.length) });
      }
      if (findingKeys.has(key) && findings.length < 5) {
        for (const item of val) {
          if (findings.length >= 5) break;
          const line = formatReportFinding(item);
          if (line) findings.push(line);
        }
      }
      continue;
    }
    if (
      typeof val === "string" ||
      typeof val === "number" ||
      typeof val === "boolean"
    ) {
      const textVal = String(val).trim();
      if (!textVal || textVal.length > 120) continue;
      if (metrics.length < 8) {
        metrics.push({ label: key.replace(/_/g, " "), value: textVal });
      }
    }
  }

  return { headline, metrics, findings };
}

function WritingToolReportView({
  ok,
  passedText,
  findingsText,
  ariaLabel,
  report,
  exitCode,
  adapterSha256,
  checkedFiles,
  passDir,
  t,
}: ToolReportViewProps) {
  const checkedEntries = checkedFiles ? Object.entries(checkedFiles) : [];
  const summary = summarizeToolReport(report, ok, t);
  const rawText =
    typeof report === "string" ? report : JSON.stringify(report, null, 2);
  return (
    <section className="audit-report" aria-label={ariaLabel}>
      <div
        className={`notice ${ok ? "notice-success" : "notice-error"}`}
        role={ok ? "status" : "alert"}
      >
        <strong>{ok ? passedText : findingsText}</strong>
        <span>{t("semanticNotPerformed")}</span>
      </div>
      {passDir && (
        <div className="authority-reference writing-pass-dir">
          <SmallLabel>{t("scopedPassDirLabel")}</SmallLabel>
          <code>{passDir}</code>
        </div>
      )}
      <div className="writing-report-summary">
        <p className="writing-report-headline">{summary.headline}</p>
        {summary.prose && (
          <p className="writing-report-prose">{summary.prose}</p>
        )}
        {summary.metrics.length > 0 && (
          <dl className="writing-report-metrics">
            {summary.metrics.map((m) => (
              <div key={m.label}>
                <dt>{m.label}</dt>
                <dd>{m.value}</dd>
              </div>
            ))}
          </dl>
        )}
        {summary.findings.length > 0 && (
          <ul className="writing-report-findings">
            {summary.findings.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        )}
      </div>
      <details className="inspect writing-raw-report">
        <summary>{t("writingReportRawJson")}</summary>
        <pre>{rawText}</pre>
      </details>
      <details className="inspect">
        <summary>{t("taskDiagnostics")}</summary>
        <dl className="metadata">
          <dt>{t("checkExitCode")}</dt>
          <dd>{exitCode}</dd>
          <dt>{t("adapterFingerprint")}</dt>
          <dd>
            <code>{adapterSha256}</code>
          </dd>
          {checkedEntries.length > 0 && (
            <>
              <dt>{t("checkedFilesLabel")}</dt>
              <dd>
                <ul className="checked-files-list">
                  {checkedEntries.map(([path, hash]) => (
                    <li key={path}>
                      <code>{path}</code>{" "}
                      {hash && (
                        <small className="muted" title={hash}>
                          ({hash.slice(0, 12)}…)
                        </small>
                      )}
                    </li>
                  ))}
                </ul>
              </dd>
            </>
          )}
        </dl>
      </details>
    </section>
  );
}

export interface ManuscriptToolsProps {
  detail: ProjectDetail;
  locale?: Locale;
  writingCapability?: Capability;
  t: Translate;
  onSaved: (message: string) => Promise<void>;
}

function ManuscriptVersion({
  file,
  projectId,
  locale,
  t,
  onSaved,
}: Pick<ManuscriptToolsProps, "t" | "onSaved"> & {
  file: Artifact;
  projectId: string;
  locale: Locale;
}) {
  const observed = file.observed_sha256;
  const changed =
    !file.current &&
    typeof observed === "string" &&
    /^[a-f0-9]{64}$/.test(observed) &&
    observed !== file.sha256;
  const missing = !file.current && observed === null;
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<{
    file: Artifact;
    stale: boolean;
  } | null>(null);
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const copy = pickLocale(locale, {
    en: {
      current: "Matched registered version at last check",
      changed: "File changed since registration",
      missing: "File missing or unreadable",
      unknown: "Changed or unavailable",
      registered: "Registered",
      saved: "On disk",
      edit: `Save in your editor, then use “${t("refresh")}” to compare versions. For a new path, use “${t("registerArtifact")}” below.`,
      restore: `Restore the file at this path and use “${t("refresh")}”. If you moved it, use “${t("registerArtifact")}” below.`,
      review:
        "Check the saved version in your editor. Registration updates Hub only and does not change the file.",
      register: "Register reviewed version",
      done: "Manuscript version registered.",
      stale:
        "The file or registration changed again. Refresh and review the latest version.",
      unknownResult:
        "Could not confirm registration. Refresh to check the version before trying again.",
    },
    "zh-TW": {
      current: "上次核對時與登錄版本相符",
      changed: "檔案在登錄後已變更",
      missing: "找不到或無法讀取檔案",
      unknown: "已變更或無法讀取",
      registered: "登錄版本",
      saved: "檔案版本",
      edit: `用自己的編輯器儲存後，按「${t("refresh")}」比對版本。若路徑變更，請使用下方的「${t("registerArtifact")}」。`,
      restore: `請將檔案放回原路徑，再按「${t("refresh")}」。若已移動檔案，請使用下方的「${t("registerArtifact")}」。`,
      review:
        "請先在編輯器確認已儲存的版本。登錄只會更新 Hub 的紀錄，不會修改原檔。",
      register: "登錄已確認的版本",
      done: "已登錄論文版本。",
      stale: "檔案或登錄紀錄已再次變更。請重新整理後確認最新版本。",
      unknownResult:
        "無法確認登錄結果。請先重新整理並核對版本，再決定是否重試。",
    },
    "zh-CN": {
      current: "上次核对时与登记版本相符",
      changed: "文件在登记后已更改",
      missing: "找不到或无法读取文件",
      unknown: "已更改或无法读取",
      registered: "登记版本",
      saved: "文件版本",
      edit: `用自己的编辑器保存后，点击“${t("refresh")}”比对版本。若路径已更改，请使用下方的“${t("registerArtifact")}”。`,
      restore: `请将文件放回原路径，再点击“${t("refresh")}”。若已移动文件，请使用下方的“${t("registerArtifact")}”。`,
      review:
        "请先在编辑器中确认已保存的版本。登记只会更新 Hub 的记录，不会修改原文件。",
      register: "登记已确认的版本",
      done: "已登记论文版本。",
      stale: "文件或登记记录已再次更改。请刷新后确认最新版本。",
      unknownResult: "无法确认登记结果。请先刷新并核对版本，再决定是否重试。",
    },
  });

  async function register() {
    if (!changed || busy || failure?.file === file) return;
    setBusy(true);
    try {
      const result = await api<{ ok: boolean; artifact: Artifact }>(
        `/projects/${segment(projectId)}/artifacts`,
        {
          path: file.path,
          role: file.role,
          previous_main_id: file.id,
          observed_sha256: observed,
        },
      );
      if (
        !result.ok ||
        result.artifact?.sha256 !== observed ||
        result.artifact.role !== file.role ||
        result.artifact.path !== file.path
      ) {
        throw new Error("Unconfirmed registration");
      }
      if (active.current) await onSaved(copy.done);
    } catch (error) {
      setFailure({
        file,
        stale:
          error instanceof ApiError &&
          ["stale_input", "revision_conflict"].includes(error.code),
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div>
        <code>{file.path}</code>
        {" · "}
        <strong>
          {file.current
            ? copy.current
            : changed
              ? copy.changed
              : missing
                ? copy.missing
                : copy.unknown}
        </strong>
      </div>
      <div>
        {copy.registered}{" "}
        <code title={file.sha256}>{file.sha256.slice(0, 12)}</code>
        {changed && (
          <>
            {" "}
            → {copy.saved} <code title={observed}>{observed.slice(0, 12)}</code>
          </>
        )}
      </div>
      <p>{changed ? copy.review : missing ? copy.restore : copy.edit}</p>
      {changed && (
        <div className="button-row">
          <button
            type="button"
            className="button secondary"
            disabled={busy || failure?.file === file}
            onClick={() => void register()}
          >
            {busy ? t("saving") : copy.register}
          </button>
        </div>
      )}
      {failure?.file === file && (
        <p role="alert" className="notice notice-error">
          {failure.stale ? copy.stale : copy.unknownResult}
        </p>
      )}
    </>
  );
}

/** Uses the writing adapter's current state and reports; scientific rules stay there. */
export function ManuscriptTools({
  detail,
  locale = "en",
  writingCapability,
  t,
  onSaved,
}: ManuscriptToolsProps) {
  const mainFiles = detail.artifacts.filter(
    (file) => file.role === "main_manuscript" && file.path,
  );
  const writingUnavailable = writingCapability?.status === "unavailable";
  const authorityStale = detail.warnings.some((w) =>
    w.startsWith("Manuscript authority needs review:"),
  );
  const [activeTab, setActiveTab] = useState<WritingTab>("audit");
  const [binding, setBinding] = useState<{
    path: string;
    state: unknown;
  } | null>(null);
  const [rebindSummary, setRebindSummary] = useState<Record<string, unknown> | null>(
    null,
  );
  const [audit, setAudit] = useState<AuditReport | null>(null);
  const [checkResult, setCheckResult] = useState<ManuscriptCheckResponse | null>(
    null,
  );
  const [ledgerResult, setLedgerResult] = useState<LedgerResponse | null>(null);
  const [triadResult, setTriadResult] = useState<TriadResponse | null>(null);
  const [scopedPassResult, setScopedPassResult] = useState<ScopedPassResponse | null>(
    null,
  );
  const [applyPassResult, setApplyPassResult] =
    useState<ApplyVerifiedPassResponse | null>(null);
  const [figureStyleResult, setFigureStyleResult] =
    useState<FigureStyleResponse | null>(null);
  const [impact, setImpact] = useState<ImpactReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  // Audit form state
  const [auditOperation, setAuditOperation] = useState<string>("state");
  const [candidatePath, setCandidatePath] = useState("");
  const [beforePath, setBeforePath] = useState("");
  const [proseDiff, setProseDiff] = useState(false);
  const [docxMode, setDocxMode] = useState<DocxAuditMode>("default");

  // Ledger form state
  const [ledgerAction, setLedgerAction] = useState<LedgerAction>("init");
  const [ledgerManuscript, setLedgerManuscript] = useState("");
  const [recordRuleText, setRecordRuleText] = useState("");
  const [ruleId, setRuleId] = useState("");
  const [ruleKind, setRuleKind] = useState("");
  const [ruleSeverity, setRuleSeverity] = useState("");
  const [scopeRoles, setScopeRoles] = useState("");
  const [extendedOutline, setExtendedOutline] = useState(false);
  const [forceLedger, setForceLedger] = useState(false);

  // Triad form state
  const [triadStage, setTriadStage] = useState<TriadStage>("working-draft");
  const [cleanRevision, setCleanRevision] = useState("");
  const [trackChangeFinal, setTrackChangeFinal] = useState("");
  const [triadResponsePath, setTriadResponsePath] = useState("");

  // Scoped pass form state
  const [scopedMode, setScopedMode] = useState<ScopedPassMode>("revise");
  const [verificationMode, setVerificationMode] =
    useState<ScopedPassVerificationMode>("auto");
  const [scopedManuscript, setScopedManuscript] = useState("");
  const [scopedTarget, setScopedTarget] = useState("");
  const [scopedTargetBlocks, setScopedTargetBlocks] = useState("");
  const [scopedFrozenBlocks, setScopedFrozenBlocks] = useState("");
  const [scopedTask, setScopedTask] = useState("");
  const [scopedPassDir, setScopedPassDir] = useState("");
  const [scopedVerifyReply, setScopedVerifyReply] = useState("");
  const [outboundGuard, setOutboundGuard] = useState(false);

  // Unified manuscript check form state
  const [checkStage, setCheckStage] = useState<ManuscriptCheckStage>("draft");
  const [checkManuscript, setCheckManuscript] = useState("");
  const [checkCompanion, setCheckCompanion] = useState("");
  const [checkResponsePath, setCheckResponsePath] = useState("");
  const [checkTrackedPath, setCheckTrackedPath] = useState("");
  const [checkBibPath, setCheckBibPath] = useState("");
  const [checkHighlightsPath, setCheckHighlightsPath] = useState("");
  const [checkAbstractPath, setCheckAbstractPath] = useState("");

  // Apply verified pass form state (dry_run defaults to true so preview precedes write)
  const [applyOutputPath, setApplyOutputPath] = useState("");
  const [applyDocxMode, setApplyDocxMode] =
    useState<ApplyPassDocxMode>("track-changes");
  const [applyDryRun, setApplyDryRun] = useState(true);
  const [applyForce, setApplyForce] = useState(false);

  // Figure style form state
  const [figurePaths, setFigurePaths] = useState("");
  const [figureMinWidth, setFigureMinWidth] = useState("900");

  const idPrefix = useId();

  async function inspect(operation: "bind" | "rebind" | "impact") {
    setBusy(true);
    setError(null);
    try {
      if (operation === "bind") {
        const result = await api<{ ok: true; path: string; state: unknown }>(
          `/projects/${segment(detail.project.id)}/bind`,
          {},
        );
        setBinding(result);
        setRebindSummary(null);
        await onSaved(t("manuscriptBound"));
      } else if (operation === "rebind") {
        const result = await api<{
          ok: true;
          path: string;
          state: unknown;
          rebind_summary?: Record<string, unknown>;
        }>(`/projects/${segment(detail.project.id)}/rebind`, {});
        setBinding(result);
        setRebindSummary(result.rebind_summary ?? null);
        await onSaved(t("manuscriptRebound"));
      } else {
        const result = await api<ImpactReport>(
          `/projects/${segment(detail.project.id)}/impact`,
          {},
        );
        setImpact(result);
        await onSaved(t("impactUpdated"));
      }
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  const errorHint =
    error instanceof ApiError ? apiErrorCodeHint(error.code, t) : null;
  const authorityPath =
    detail.paper_authority?.relative_path ||
    detail.paper_authority?.path ||
    detail.paper_authority?.paper_dir;

  return (
    <Panel title={t("writingChecks")} className="writing-tools">
      <div className="tool-intro">
        {mainFiles.length > 0 && (
          <section className="authority-reference" aria-label={t("main_manuscript")}>
            <SmallLabel>{t("main_manuscript")}</SmallLabel>
            {mainFiles.map((file) => (
              <ManuscriptVersion
                key={`${detail.project.id}:${file.id}:${file.observed_sha256}`}
                file={file}
                projectId={detail.project.id}
                locale={locale}
                t={t}
                onSaved={onSaved}
              />
            ))}
          </section>
        )}
        <p>{t("writingAuthorityNote")}</p>
        {writingUnavailable && (
          <p className="notice" role="status">
            {t("writingAdapterUnavailable")} {t("errorCodeAdapterUnavailable")}
          </p>
        )}
        {detail.paper_authority && (
          <div
            className={`authority-reference ${detail.paper_authority.status === "ambiguous" ? "notice notice-error" : ""}`}
            role={detail.paper_authority.status === "ambiguous" ? "alert" : "status"}
          >
            <SmallLabel>{t("paperAuthorityScope")}</SmallLabel>
            <strong>{paperAuthorityLabel(detail.paper_authority, t)}</strong>
            {authorityPath && <code>{authorityPath}</code>}
            {detail.paper_authority.warning && (
              <p className="small">
                {projectWarningLabel(detail.paper_authority.warning, t)}
              </p>
            )}
          </div>
        )}
        {authorityStale && (
          <p className="notice" role="status">
            {t("writingAuthorityRebindHint")}
          </p>
        )}
        <div className="button-row">
          <button
            className="button secondary"
            disabled={busy || writingUnavailable}
            onClick={() => void inspect("bind")}
          >
            {t("bindManuscript")}
          </button>
          <button
            className={`button ${authorityStale ? "primary" : "secondary"}`}
            disabled={busy || writingUnavailable}
            onClick={() => void inspect("rebind")}
          >
            {t("rebindManuscript")}
          </button>
          <button
            className="button secondary"
            disabled={busy}
            onClick={() => void inspect("impact")}
          >
            {t("inspectImpact")}
          </button>
        </div>
        {error !== null && (
          <>
            <ErrorMessage error={error} t={t} />
            {errorHint && <p className="small muted">{errorHint}</p>}
          </>
        )}
        {rebindSummary && (
          <section className="notice notice-success" aria-label={t("rebindSummaryTitle")}>
            <strong>{t("rebindSummaryTitle")}</strong>
            <dl className="metadata">
              {Object.entries(rebindSummary).map(([key, val]) => (
                <div key={key}>
                  <dt>{key}</dt>
                  <dd>
                    {Array.isArray(val)
                      ? val.length
                        ? val.map(String).join(", ")
                        : "0"
                      : typeof val === "object" && val !== null
                        ? JSON.stringify(val)
                        : String(val)}
                  </dd>
                </div>
              ))}
            </dl>
          </section>
        )}
        {(binding || detail.manuscript) && (
          <div className="authority-reference">
            <SmallLabel>{t("authorityStatePath")}</SmallLabel>
            <code>
              {binding?.path ??
                `.research/projects/${detail.project.id}/manuscript_state.json`}
            </code>
          </div>
        )}
        {(detail.manuscript || binding) && (
          <InspectJson
            title={t("authorityState")}
            value={detail.manuscript ?? binding?.state}
          />
        )}
      </div>

      <div className="writing-tabs" role="tablist" aria-label={t("writingChecks")}>
        {(
          [
            ["audit", t("writingTabAudit")],
            ["check", t("writingTabCheck")],
            ["ledger", t("writingTabLedger")],
            ["triad", t("writingTabTriad")],
            ["scoped-pass", t("writingTabScopedPass")],
            ["figure-style", t("writingTabFigureStyle")],
          ] as const
        ).map(([tabKey, tabLabel]) => (
          <button
            key={tabKey}
            type="button"
            role="tab"
            id={`${idPrefix}-tab-${tabKey}`}
            aria-selected={activeTab === tabKey}
            aria-controls={`${idPrefix}-panel-${tabKey}`}
            className={`writing-tab-btn${activeTab === tabKey ? " is-active" : ""}`}
            onClick={() => setActiveTab(tabKey)}
          >
            {tabLabel}
          </button>
        ))}
      </div>

      {activeTab === "audit" && (
        <div
          id={`${idPrefix}-panel-audit`}
          role="tabpanel"
          aria-labelledby={`${idPrefix}-tab-audit`}
        >
          <MutationForm
            t={t}
            submit={t("runWritingCheck")}
            note={t("auditScopeNote")}
            reset={false}
            successMessage={false}
            disabled={busy || writingUnavailable}
            fields={[]}
            onSubmit={async () => {
              const candidate = candidatePath.trim();
              const before = beforePath.trim();
              const report = await auditProject(detail.project.id, {
                operation: auditOperation,
                ...(candidate ? { candidate } : {}),
                ...(auditOperation === "candidate" && before ? { before } : {}),
                ...(auditOperation === "candidate" && proseDiff
                  ? { prose_diff: true }
                  : {}),
                ...(auditOperation === "docx" ? { docx_mode: docxMode } : {}),
              });
              setAudit(report);
              await onSaved(t("auditUpdated"));
            }}
          >
            <div className="field">
              <label htmlFor={`${idPrefix}-audit-op`}>
                {t("writingCheck")}
                <span aria-hidden="true" className="required-dot">
                  {" "}
                  ·
                </span>
              </label>
              <select
                id={`${idPrefix}-audit-op`}
                name="operation"
                value={auditOperation}
                onChange={(event) => setAuditOperation(event.target.value)}
              >
                <option value="state">{t("checkState")}</option>
                <option value="consistency">{t("checkConsistency")}</option>
                <option value="prose">{t("checkProse")}</option>
                <option value="candidate">{t("checkCandidate")}</option>
                <option value="docx">{t("checkDocx")}</option>
                <option value="regression">{t("checkRegression")}</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-candidate`}>{t("candidatePath")}</label>
              <input
                id={`${idPrefix}-candidate`}
                name="candidate"
                value={candidatePath}
                onChange={(event) => setCandidatePath(event.target.value)}
                aria-describedby={`${idPrefix}-candidate-hint`}
              />
              <small id={`${idPrefix}-candidate-hint`}>{t("candidatePathHint")}</small>
            </div>
            {auditOperation === "candidate" && (
              <>
                <div className="field">
                  <label htmlFor={`${idPrefix}-before`}>{t("beforePath")}</label>
                  <input
                    id={`${idPrefix}-before`}
                    name="before"
                    value={beforePath}
                    onChange={(event) => setBeforePath(event.target.value)}
                    aria-describedby={`${idPrefix}-before-hint`}
                  />
                  <small id={`${idPrefix}-before-hint`}>{t("beforePathHint")}</small>
                </div>
                <div className="field field-checkbox">
                  <label className="checkbox-inline" htmlFor={`${idPrefix}-prose-diff`}>
                    <input
                      id={`${idPrefix}-prose-diff`}
                      type="checkbox"
                      name="prose_diff"
                      checked={proseDiff}
                      onChange={(event) => setProseDiff(event.target.checked)}
                    />
                    <span>{t("proseDiffLabel")}</span>
                  </label>
                </div>
              </>
            )}
            {auditOperation === "docx" && (
              <div className="field">
                <label htmlFor={`${idPrefix}-docx-mode`}>{t("docxModeLabel")}</label>
                <select
                  id={`${idPrefix}-docx-mode`}
                  name="docx_mode"
                  value={docxMode}
                  onChange={(event) =>
                    setDocxMode(event.target.value as DocxAuditMode)
                  }
                >
                  <option value="default">{t("docxModeDefault")}</option>
                  <option value="clean-submission">
                    {t("docxModeCleanSubmission")}
                  </option>
                  <option value="clean-labeled">{t("docxModeCleanLabeled")}</option>
                  <option value="track-changes">{t("docxModeTrackChanges")}</option>
                </select>
              </div>
            )}
          </MutationForm>
          {audit && (
            <WritingToolReportView
              ok={audit.ok}
              passedText={t("auditChecksPassed")}
              findingsText={t("auditFindings")}
              ariaLabel={t("auditReport")}
              report={audit.report}
              exitCode={audit.exit_code}
              adapterSha256={audit.adapter_sha256}
              checkedFiles={audit.checked_files ?? audit.checked_artifacts}
              t={t}
            />
          )}
        </div>
      )}

      {activeTab === "ledger" && (
        <div
          id={`${idPrefix}-panel-ledger`}
          role="tabpanel"
          aria-labelledby={`${idPrefix}-tab-ledger`}
        >
          <MutationForm
            t={t}
            submit={t("ledgerSubmit")}
            note={t("ledgerNote")}
            reset={false}
            successMessage={false}
            disabled={busy || writingUnavailable}
            fields={[]}
            onSubmit={async () => {
              const roles = splitCsvList(scopeRoles);
              const result = await runManuscriptLedger(detail.project.id, {
                action: ledgerAction,
                ...(ledgerManuscript.trim()
                  ? { manuscript: ledgerManuscript.trim() }
                  : {}),
                ...(ledgerAction === "record-rule" && recordRuleText.trim()
                  ? { record_rule: recordRuleText.trim() }
                  : {}),
                ...(ledgerAction === "record-rule" && ruleId.trim()
                  ? { rule_id: ruleId.trim() }
                  : {}),
                ...(ledgerAction === "record-rule" && ruleKind.trim()
                  ? { rule_kind: ruleKind.trim() }
                  : {}),
                ...(ledgerAction === "record-rule" && ruleSeverity.trim()
                  ? { rule_severity: ruleSeverity.trim() }
                  : {}),
                ...(ledgerAction === "record-rule" && roles.length > 0
                  ? { scope_roles: roles }
                  : {}),
                ...(extendedOutline ? { extended_outline: true } : {}),
                ...(forceLedger ? { force: true } : {}),
              });
              setLedgerResult(result);
              await onSaved(t("ledgerUpdated"));
            }}
          >
            <div className="field">
              <label htmlFor={`${idPrefix}-ledger-action`}>
                {t("ledgerAction")}
                <span aria-hidden="true" className="required-dot">
                  {" "}
                  ·
                </span>
              </label>
              <select
                id={`${idPrefix}-ledger-action`}
                name="action"
                value={ledgerAction}
                onChange={(event) =>
                  setLedgerAction(event.target.value as LedgerAction)
                }
              >
                <option value="init">{t("ledgerActionInit")}</option>
                <option value="sync">{t("ledgerActionSync")}</option>
                <option value="record-rule">{t("ledgerActionRecordRule")}</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-ledger-ms`}>
                {t("ledgerManuscriptPath")}
              </label>
              <input
                id={`${idPrefix}-ledger-ms`}
                name="manuscript"
                value={ledgerManuscript}
                onChange={(event) => setLedgerManuscript(event.target.value)}
              />
            </div>
            {ledgerAction === "record-rule" && (
              <>
                <div className="field field-wide">
                  <label htmlFor={`${idPrefix}-rule-text`}>
                    {t("ledgerRecordRuleText")}
                    <span aria-hidden="true" className="required-dot">
                      {" "}
                      ·
                    </span>
                  </label>
                  <textarea
                    id={`${idPrefix}-rule-text`}
                    name="record_rule"
                    rows={2}
                    required
                    value={recordRuleText}
                    onChange={(event) => setRecordRuleText(event.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-rule-id`}>{t("ledgerRuleId")}</label>
                  <input
                    id={`${idPrefix}-rule-id`}
                    name="rule_id"
                    value={ruleId}
                    onChange={(event) => setRuleId(event.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-rule-kind`}>
                    {t("ledgerRuleKind")}
                  </label>
                  <input
                    id={`${idPrefix}-rule-kind`}
                    name="rule_kind"
                    value={ruleKind}
                    onChange={(event) => setRuleKind(event.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-rule-severity`}>
                    {t("ledgerRuleSeverity")}
                  </label>
                  <input
                    id={`${idPrefix}-rule-severity`}
                    name="rule_severity"
                    value={ruleSeverity}
                    onChange={(event) => setRuleSeverity(event.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-scope-roles`}>
                    {t("ledgerScopeRoles")}
                  </label>
                  <input
                    id={`${idPrefix}-scope-roles`}
                    name="scope_roles"
                    value={scopeRoles}
                    onChange={(event) => setScopeRoles(event.target.value)}
                  />
                </div>
              </>
            )}
            <div className="field field-checkbox">
              <label className="checkbox-inline" htmlFor={`${idPrefix}-ext-outline`}>
                <input
                  id={`${idPrefix}-ext-outline`}
                  type="checkbox"
                  name="extended_outline"
                  checked={extendedOutline}
                  onChange={(event) => setExtendedOutline(event.target.checked)}
                />
                <span>{t("ledgerExtendedOutline")}</span>
              </label>
              <label className="checkbox-inline" htmlFor={`${idPrefix}-ledger-force`}>
                <input
                  id={`${idPrefix}-ledger-force`}
                  type="checkbox"
                  name="force"
                  checked={forceLedger}
                  onChange={(event) => setForceLedger(event.target.checked)}
                />
                <span>{t("ledgerForce")}</span>
              </label>
            </div>
          </MutationForm>
          {ledgerResult && (
            <WritingToolReportView
              ok={ledgerResult.ok}
              passedText={t("ledgerPassed")}
              findingsText={t("ledgerFindings")}
              ariaLabel={t("ledgerTitle")}
              report={ledgerResult.report}
              exitCode={ledgerResult.exit_code}
              adapterSha256={ledgerResult.adapter_sha256}
              checkedFiles={ledgerResult.checked_files}
              t={t}
            />
          )}
        </div>
      )}

      {activeTab === "triad" && (
        <div
          id={`${idPrefix}-panel-triad`}
          role="tabpanel"
          aria-labelledby={`${idPrefix}-tab-triad`}
        >
          <MutationForm
            t={t}
            submit={t("triadSubmit")}
            note={t("triadNote")}
            reset={false}
            successMessage={false}
            disabled={busy || writingUnavailable}
            fields={[]}
            onSubmit={async () => {
              const result = await runRevisionTriad(detail.project.id, {
                stage: triadStage,
                ...(cleanRevision.trim()
                  ? { clean_revision: cleanRevision.trim() }
                  : {}),
                ...(trackChangeFinal.trim()
                  ? { track_change_final: trackChangeFinal.trim() }
                  : {}),
                ...(triadResponsePath.trim()
                  ? { response: triadResponsePath.trim() }
                  : {}),
              });
              setTriadResult(result);
              await onSaved(t("triadUpdated"));
            }}
          >
            <div className="field">
              <label htmlFor={`${idPrefix}-triad-stage`}>
                {t("triadStage")}
                <span aria-hidden="true" className="required-dot">
                  {" "}
                  ·
                </span>
              </label>
              <select
                id={`${idPrefix}-triad-stage`}
                name="stage"
                value={triadStage}
                onChange={(event) =>
                  setTriadStage(event.target.value as TriadStage)
                }
              >
                <option value="working-draft">{t("triadStageWorkingDraft")}</option>
                <option value="final">{t("triadStageFinal")}</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-triad-clean`}>
                {t("triadCleanRevision")}
              </label>
              <input
                id={`${idPrefix}-triad-clean`}
                name="clean_revision"
                value={cleanRevision}
                onChange={(event) => setCleanRevision(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-triad-track`}>
                {t("triadTrackChangeFinal")}
              </label>
              <input
                id={`${idPrefix}-triad-track`}
                name="track_change_final"
                value={trackChangeFinal}
                onChange={(event) => setTrackChangeFinal(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-triad-response`}>
                {t("triadResponsePath")}
              </label>
              <input
                id={`${idPrefix}-triad-response`}
                name="response"
                value={triadResponsePath}
                onChange={(event) => setTriadResponsePath(event.target.value)}
              />
            </div>
          </MutationForm>
          {triadResult && (
            <WritingToolReportView
              ok={triadResult.ok}
              passedText={t("triadPassed")}
              findingsText={t("triadFindings")}
              ariaLabel={t("triadTitle")}
              report={triadResult.report}
              exitCode={triadResult.exit_code}
              adapterSha256={triadResult.adapter_sha256}
              checkedFiles={triadResult.checked_files}
              t={t}
            />
          )}
        </div>
      )}

      {activeTab === "scoped-pass" && (
        <div
          id={`${idPrefix}-panel-scoped-pass`}
          role="tabpanel"
          aria-labelledby={`${idPrefix}-tab-scoped-pass`}
        >
          <MutationForm
            t={t}
            submit={t("scopedPassSubmit")}
            note={t("scopedPassNote")}
            reset={false}
            successMessage={false}
            disabled={busy || writingUnavailable}
            fields={[]}
            onSubmit={async () => {
              const targets = splitCsvList(scopedTargetBlocks);
              const frozen = splitCsvList(scopedFrozenBlocks);
              const result = await runScopedPass(detail.project.id, {
                mode: scopedMode,
                verification_mode: verificationMode,
                ...(scopedManuscript.trim()
                  ? { manuscript: scopedManuscript.trim() }
                  : {}),
                ...(scopedTarget.trim() ? { target: scopedTarget.trim() } : {}),
                ...(targets.length > 0 ? { target_blocks: targets } : {}),
                ...(frozen.length > 0 ? { frozen_blocks: frozen } : {}),
                ...(scopedTask.trim() ? { task: scopedTask.trim() } : {}),
                ...(scopedPassDir.trim()
                  ? { pass_dir: scopedPassDir.trim() }
                  : {}),
                ...(scopedVerifyReply.trim()
                  ? { verify_reply: scopedVerifyReply.trim() }
                  : {}),
                ...(outboundGuard ? { outbound_guard: true } : {}),
              });
              setScopedPassResult(result);
              if (result.pass_dir && !scopedPassDir.trim()) {
                setScopedPassDir(result.pass_dir);
              }
              await onSaved(t("scopedPassUpdated"));
            }}
          >
            <div className="writing-form-section">
              <h4 className="writing-section-heading">
                {t("scopedPassCoreHeading")}
              </h4>
              <div className="writing-section-grid">
                <div className="field">
                  <label htmlFor={`${idPrefix}-scoped-mode`}>
                    {t("scopedPassMode")}
                  </label>
                  <select
                    id={`${idPrefix}-scoped-mode`}
                    name="mode"
                    value={scopedMode}
                    onChange={(event) =>
                      setScopedMode(event.target.value as ScopedPassMode)
                    }
                  >
                    <option value="plan">{t("scopedModePlan")}</option>
                    <option value="draft">{t("scopedModeDraft")}</option>
                    <option value="revise">{t("scopedModeRevise")}</option>
                    <option value="proofread">{t("scopedModeProofread")}</option>
                    <option value="review">{t("scopedModeReview")}</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-scoped-target`}>
                    {t("scopedTarget")}
                  </label>
                  <input
                    id={`${idPrefix}-scoped-target`}
                    name="target"
                    value={scopedTarget}
                    onChange={(event) => setScopedTarget(event.target.value)}
                  />
                </div>
                <div className="field field-wide">
                  <label htmlFor={`${idPrefix}-scoped-ms`}>
                    {t("ledgerManuscriptPath")}
                  </label>
                  <input
                    id={`${idPrefix}-scoped-ms`}
                    name="manuscript"
                    value={scopedManuscript}
                    onChange={(event) => setScopedManuscript(event.target.value)}
                  />
                </div>
                <div className="field field-wide">
                  <label htmlFor={`${idPrefix}-scoped-task`}>
                    {t("scopedTask")}
                  </label>
                  <textarea
                    id={`${idPrefix}-scoped-task`}
                    name="task"
                    rows={2}
                    value={scopedTask}
                    onChange={(event) => setScopedTask(event.target.value)}
                  />
                </div>
              </div>
            </div>
            <fieldset className="writing-advanced-fieldset">
              <legend>{t("scopedPassAdvancedHeading")}</legend>
              <div className="writing-section-grid">
                <div className="field">
                  <label htmlFor={`${idPrefix}-scoped-verify-mode`}>
                    {t("scopedVerificationMode")}
                  </label>
                  <select
                    id={`${idPrefix}-scoped-verify-mode`}
                    name="verification_mode"
                    value={verificationMode}
                    onChange={(event) =>
                      setVerificationMode(
                        event.target.value as ScopedPassVerificationMode,
                      )
                    }
                  >
                    <option value="auto">{t("scopedVerifyAuto")}</option>
                    <option value="strict_preservation">
                      {t("scopedVerifyStrict")}
                    </option>
                    <option value="curated_salience">
                      {t("scopedVerifySalience")}
                    </option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-scoped-target-blocks`}>
                    {t("scopedTargetBlocks")}
                  </label>
                  <input
                    id={`${idPrefix}-scoped-target-blocks`}
                    name="target_blocks"
                    value={scopedTargetBlocks}
                    onChange={(event) =>
                      setScopedTargetBlocks(event.target.value)
                    }
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-scoped-frozen-blocks`}>
                    {t("scopedFrozenBlocks")}
                  </label>
                  <input
                    id={`${idPrefix}-scoped-frozen-blocks`}
                    name="frozen_blocks"
                    value={scopedFrozenBlocks}
                    onChange={(event) =>
                      setScopedFrozenBlocks(event.target.value)
                    }
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-scoped-pass-dir`}>
                    {t("scopedPassDir")}
                  </label>
                  <input
                    id={`${idPrefix}-scoped-pass-dir`}
                    name="pass_dir"
                    value={scopedPassDir}
                    onChange={(event) => setScopedPassDir(event.target.value)}
                  />
                </div>
                <div className="field field-wide">
                  <label htmlFor={`${idPrefix}-scoped-verify-reply`}>
                    {t("scopedVerifyReply")}
                  </label>
                  <input
                    id={`${idPrefix}-scoped-verify-reply`}
                    name="verify_reply"
                    value={scopedVerifyReply}
                    onChange={(event) =>
                      setScopedVerifyReply(event.target.value)
                    }
                  />
                </div>
                <div className="field field-checkbox field-wide">
                  <label
                    className="checkbox-inline"
                    htmlFor={`${idPrefix}-outbound-guard`}
                  >
                    <input
                      id={`${idPrefix}-outbound-guard`}
                      type="checkbox"
                      name="outbound_guard"
                      checked={outboundGuard}
                      onChange={(event) =>
                        setOutboundGuard(event.target.checked)
                      }
                    />
                    <span>{t("scopedOutboundGuard")}</span>
                  </label>
                </div>
              </div>
            </fieldset>
          </MutationForm>
          {scopedPassResult && (
            <WritingToolReportView
              ok={scopedPassResult.ok}
              passedText={t("scopedPassPassed")}
              findingsText={t("scopedPassFindings")}
              ariaLabel={t("scopedPassTitle")}
              report={scopedPassResult.report}
              exitCode={scopedPassResult.exit_code}
              adapterSha256={scopedPassResult.adapter_sha256}
              checkedFiles={scopedPassResult.checked_files}
              passDir={scopedPassResult.pass_dir}
              t={t}
            />
          )}
          {scopedPassDir.trim() && (
            <section className="apply-verified-pass" aria-label={t("applyPassHeading")}>
              <h4>{t("applyPassHeading")}</h4>
              <MutationForm
                t={t}
                submit={t("applyPassSubmit")}
                note={t("applyPassNote")}
                reset={false}
                successMessage={false}
                disabled={busy || writingUnavailable}
                fields={[]}
                onSubmit={async () => {
                  const result = await runApplyVerifiedPass(detail.project.id, {
                    pass_dir: scopedPassDir.trim(),
                    ...(scopedManuscript.trim()
                      ? { manuscript: scopedManuscript.trim() }
                      : {}),
                    ...(applyOutputPath.trim()
                      ? { output: applyOutputPath.trim() }
                      : {}),
                    docx_mode: applyDocxMode,
                    dry_run: applyDryRun,
                    ...(applyForce ? { force: true } : {}),
                  });
                  setApplyPassResult(result);
                  await onSaved(t("applyPassUpdated"));
                }}
              >
                <div className="field">
                  <label htmlFor={`${idPrefix}-apply-output`}>
                    {t("applyPassOutputPath")}
                  </label>
                  <input
                    id={`${idPrefix}-apply-output`}
                    name="output"
                    value={applyOutputPath}
                    onChange={(event) => setApplyOutputPath(event.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-apply-docx-mode`}>
                    {t("applyPassDocxMode")}
                  </label>
                  <select
                    id={`${idPrefix}-apply-docx-mode`}
                    name="docx_mode"
                    value={applyDocxMode}
                    onChange={(event) =>
                      setApplyDocxMode(event.target.value as ApplyPassDocxMode)
                    }
                  >
                    <option value="track-changes">
                      {t("applyPassDocxTrackChanges")}
                    </option>
                    <option value="clean-replace">
                      {t("applyPassDocxCleanReplace")}
                    </option>
                  </select>
                </div>
                <div className="field field-checkbox">
                  <label className="checkbox-inline" htmlFor={`${idPrefix}-apply-dry-run`}>
                    <input
                      id={`${idPrefix}-apply-dry-run`}
                      type="checkbox"
                      name="dry_run"
                      checked={applyDryRun}
                      onChange={(event) => setApplyDryRun(event.target.checked)}
                    />
                    <span>{t("applyPassDryRun")}</span>
                  </label>
                </div>
                <div className="field field-checkbox">
                  <label className="checkbox-inline" htmlFor={`${idPrefix}-apply-force`}>
                    <input
                      id={`${idPrefix}-apply-force`}
                      type="checkbox"
                      name="force"
                      checked={applyForce}
                      onChange={(event) => setApplyForce(event.target.checked)}
                    />
                    <span>{t("applyPassForce")}</span>
                  </label>
                </div>
              </MutationForm>
              {applyPassResult && (
                <WritingToolReportView
                  ok={applyPassResult.ok}
                  passedText={
                    applyPassResult.dry_run
                      ? t("applyPassDryRunPassed")
                      : t("applyPassPassed")
                  }
                  findingsText={t("applyPassFindings")}
                  ariaLabel={t("applyPassHeading")}
                  report={applyPassResult.report}
                  exitCode={applyPassResult.exit_code}
                  adapterSha256={applyPassResult.adapter_sha256}
                  checkedFiles={applyPassResult.checked_files}
                  passDir={applyPassResult.pass_dir}
                  t={t}
                />
              )}
            </section>
          )}
        </div>
      )}

      {activeTab === "check" && (
        <div
          id={`${idPrefix}-panel-check`}
          role="tabpanel"
          aria-labelledby={`${idPrefix}-tab-check`}
        >
          <MutationForm
            t={t}
            submit={t("checkSubmit")}
            note={t("checkNote")}
            reset={false}
            successMessage={false}
            disabled={busy || writingUnavailable}
            fields={[]}
            onSubmit={async () => {
              const companions = splitCsvList(checkCompanion);
              const result = await runManuscriptCheck(detail.project.id, {
                stage: checkStage,
                ...(checkManuscript.trim()
                  ? { manuscript: checkManuscript.trim() }
                  : {}),
                ...(companions.length > 0 ? { companion: companions } : {}),
                ...(checkResponsePath.trim()
                  ? { response: checkResponsePath.trim() }
                  : {}),
                ...(checkTrackedPath.trim()
                  ? { tracked: checkTrackedPath.trim() }
                  : {}),
                ...(checkBibPath.trim() ? { bib: checkBibPath.trim() } : {}),
                ...(checkHighlightsPath.trim()
                  ? { highlights: checkHighlightsPath.trim() }
                  : {}),
                ...(checkAbstractPath.trim()
                  ? { abstract: checkAbstractPath.trim() }
                  : {}),
              });
              setCheckResult(result);
              await onSaved(t("checkUpdated"));
            }}
          >
            <div className="field">
              <label htmlFor={`${idPrefix}-check-stage`}>
                {t("checkStageLabel")}
              </label>
              <select
                id={`${idPrefix}-check-stage`}
                name="stage"
                value={checkStage}
                onChange={(event) =>
                  setCheckStage(event.target.value as ManuscriptCheckStage)
                }
              >
                <option value="draft">{t("checkStageDraft")}</option>
                <option value="revision">{t("checkStageRevision")}</option>
                <option value="submission">{t("checkStageSubmission")}</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-check-ms`}>
                {t("checkManuscriptPath")}
              </label>
              <input
                id={`${idPrefix}-check-ms`}
                name="manuscript"
                value={checkManuscript}
                onChange={(event) => setCheckManuscript(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-check-companion`}>
                {t("checkCompanionPaths")}
              </label>
              <input
                id={`${idPrefix}-check-companion`}
                name="companion"
                value={checkCompanion}
                onChange={(event) => setCheckCompanion(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-check-response`}>
                {t("triadResponsePath")}
              </label>
              <input
                id={`${idPrefix}-check-response`}
                name="response"
                value={checkResponsePath}
                onChange={(event) => setCheckResponsePath(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-check-tracked`}>
                {t("triadTrackChangeFinal")}
              </label>
              <input
                id={`${idPrefix}-check-tracked`}
                name="tracked"
                value={checkTrackedPath}
                onChange={(event) => setCheckTrackedPath(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-check-bib`}>
                {t("checkBibPath")}
              </label>
              <input
                id={`${idPrefix}-check-bib`}
                name="bib"
                value={checkBibPath}
                onChange={(event) => setCheckBibPath(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-check-highlights`}>
                {t("checkHighlightsPath")}
              </label>
              <input
                id={`${idPrefix}-check-highlights`}
                name="highlights"
                value={checkHighlightsPath}
                onChange={(event) => setCheckHighlightsPath(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-check-abstract`}>
                {t("checkAbstractPath")}
              </label>
              <input
                id={`${idPrefix}-check-abstract`}
                name="abstract"
                value={checkAbstractPath}
                onChange={(event) => setCheckAbstractPath(event.target.value)}
              />
            </div>
          </MutationForm>
          {checkResult && (
            <WritingToolReportView
              ok={checkResult.ok}
              passedText={t("checkPassed")}
              findingsText={t("checkFindings")}
              ariaLabel={t("checkTitle")}
              report={checkResult.report}
              exitCode={checkResult.exit_code}
              adapterSha256={checkResult.adapter_sha256}
              checkedFiles={checkResult.checked_files}
              t={t}
            />
          )}
        </div>
      )}

      {activeTab === "figure-style" && (
        <div
          id={`${idPrefix}-panel-figure-style`}
          role="tabpanel"
          aria-labelledby={`${idPrefix}-tab-figure-style`}
        >
          <MutationForm
            t={t}
            submit={t("figureStyleSubmit")}
            note={t("figureStyleNote")}
            reset={false}
            successMessage={false}
            disabled={busy || writingUnavailable}
            fields={[]}
            onSubmit={async () => {
              const targetPaths = splitCsvList(figurePaths);
              const parsedMinWidth = Number.parseInt(figureMinWidth, 10);
              const result = await runFigureStyleAudit(detail.project.id, {
                ...(targetPaths.length > 0 ? { paths: targetPaths } : {}),
                ...(Number.isFinite(parsedMinWidth) && parsedMinWidth > 0
                  ? { min_width: parsedMinWidth }
                  : {}),
              });
              setFigureStyleResult(result);
              await onSaved(t("figureStyleUpdated"));
            }}
          >
            <div className="field">
              <label htmlFor={`${idPrefix}-fig-paths`}>
                {t("figureStylePaths")}
              </label>
              <input
                id={`${idPrefix}-fig-paths`}
                name="paths"
                value={figurePaths}
                onChange={(event) => setFigurePaths(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-fig-min-width`}>
                {t("figureStyleMinWidth")}
              </label>
              <input
                id={`${idPrefix}-fig-min-width`}
                name="min_width"
                type="number"
                min={1}
                value={figureMinWidth}
                onChange={(event) => setFigureMinWidth(event.target.value)}
              />
            </div>
          </MutationForm>
          {figureStyleResult && (
            <WritingToolReportView
              ok={figureStyleResult.ok}
              passedText={t("figureStylePassed")}
              findingsText={t("figureStyleFindings")}
              ariaLabel={t("figureStyleTitle")}
              report={figureStyleResult.report}
              exitCode={figureStyleResult.exit_code}
              adapterSha256={figureStyleResult.adapter_sha256}
              checkedFiles={figureStyleResult.checked_files}
              t={t}
            />
          )}
        </div>
      )}

      {impact && (
        <section className="impact-report" aria-label={t("impactReport")}>
          <h3>{t("impactReport")}</h3>
          <p className="muted small">{t("impactScopeNote")}</p>
          {impact.impacts.length ? (
            impact.impacts.map((entry, index) => (
              <article
                className="impact-entry"
                key={`${entry.source}-${index}`}
              >
                <SmallLabel>{t("source")}</SmallLabel>
                <code>{entry.source}</code>
                <SmallLabel>{t("affectedRecords")}</SmallLabel>
                <ReadText
                  value={entry.affected.map((section) =>
                    impactSectionLabel(section, t),
                  )}
                />
                <ReadText value={impactReasonLabel(entry.reason, t)} />
              </article>
            ))
          ) : (
            <p className="small">{t("noImpacts")}</p>
          )}
          <h4>{t("staleAcceptance")}</h4>
          {impact.stale_tasks.length ? (
            impact.stale_tasks.map((task) => (
              <article className="impact-entry" key={task.task_id}>
                <code>{task.task_id}</code>
                <span className="badge warn">{t("acceptanceStale")}</span>
                <ReadText value={impactReasonLabel(task.reason, t)} />
              </article>
            ))
          ) : (
            <p className="small">{t("noStaleTasks")}</p>
          )}
          {impact.stale_impact?.has_stale && (
            <>
              <h4>{t("dependenciesTitle")}</h4>
              <div className="p1-dep-list">
                {impact.stale_impact.stale_nodes.map((node) => (
                  <article className="impact-entry" key={`${node.kind}:${node.id}`}>
                    <code>{node.kind}:{node.id}</code>
                    <span className="badge warn">{t("staleNeedsReview")}</span>
                    <span className="small muted">{node.triggers.join(", ")}</span>
                  </article>
                ))}
              </div>
            </>
          )}
          <InspectJson title={t("inspect")} value={impact} />
        </section>
      )}
    </Panel>
  );
}
