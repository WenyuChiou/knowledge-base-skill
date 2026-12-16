import { useState } from "react";
import { cleanupWorkspaceHygiene, fetchWorkspaceHygiene } from "./api";
import { ErrorMessage } from "./components";
import { pickLocale, type Translate } from "./i18n";
import type {
  Locale,
  WorkspaceHygieneCleanupResponse,
  WorkspaceHygieneReport,
} from "./types";

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

const CATEGORY_LABELS: Record<
  string,
  Record<Locale, string>
> = {
  stale_locks: {
    en: "Stale locks",
    "zh-TW": "過期鎖定檔",
    "zh-CN": "过期锁文件",
  },
  superseded_deliveries: {
    en: "Superseded delivery packets",
    "zh-TW": "舊版交付封包",
    "zh-CN": "旧版交付包",
  },
  completed_task_packets: {
    en: "Completed task packets",
    "zh-TW": "已完成任務封包",
    "zh-CN": "已完成任务包",
  },
  stale_search_history: {
    en: "Stale search caches",
    "zh-TW": "過期搜尋快取",
    "zh-CN": "过期搜索缓存",
  },
  orphan_exports: {
    en: "Orphan auto-exports",
    "zh-TW": "孤立自動匯出檔",
    "zh-CN": "孤立自动导出文件",
  },
  sqlite_optimize: {
    en: "SQLite freelist / WAL",
    "zh-TW": "SQLite 可回收空間",
    "zh-CN": "SQLite 可回收空间",
  },
};

export function WorkspaceHygieneCard({
  locale = "en",
  t,
  onCleaned,
}: {
  locale?: Locale;
  t: Translate;
  onCleaned?: (deletedCount: number, reclaimedBytes: number) => void | Promise<void>;
}) {
  const [report, setReport] = useState<WorkspaceHygieneReport | null>(null);
  const [cleanupResult, setCleanupResult] =
    useState<WorkspaceHygieneCleanupResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [cleaning, setCleaning] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const summary = pickLocale(locale, {
    en: {
      reclaimable: (n: number, b: number) =>
        `${n} reclaimable item(s) · ${formatBytes(b)}`,
      cleaned: (n: number, b: number) =>
        `✓ Cleaned ${n} item(s), reclaimed ${formatBytes(b)}.`,
    },
    "zh-TW": {
      reclaimable: (n: number, b: number) =>
        `可清理 ${n} 項（約 ${formatBytes(b)}）`,
      cleaned: (n: number, b: number) =>
        `✓ 已清理 ${n} 項，釋放 ${formatBytes(b)}。`,
    },
    "zh-CN": {
      reclaimable: (n: number, b: number) =>
        `可清理 ${n} 项（约 ${formatBytes(b)}）`,
      cleaned: (n: number, b: number) =>
        `✓ 已清理 ${n} 项，释放 ${formatBytes(b)}。`,
    },
  });

  async function inspect() {
    if (loading || cleaning) return;
    setLoading(true);
    setError(null);
    setConfirming(false);
    try {
      const next = await fetchWorkspaceHygiene();
      setReport(next);
    } catch (failure) {
      setError(failure);
    } finally {
      setLoading(false);
    }
  }

  async function runCleanup() {
    if (cleaning) return;
    setCleaning(true);
    setError(null);
    try {
      const res = await cleanupWorkspaceHygiene({ dry_run: false });
      setCleanupResult(res);
      setConfirming(false);
      const refreshed = await fetchWorkspaceHygiene().catch(() => null);
      if (refreshed) setReport(refreshed);
      await onCleaned?.(res.deleted_count ?? 0, res.reclaimed_bytes ?? 0);
    } catch (failure) {
      setError(failure);
    } finally {
      setCleaning(false);
    }
  }

  const categoryEntries = report?.categories
    ? Object.entries(report.categories)
    : [];
  const reclaimableCount = report?.reclaimable_count ?? 0;
  const reclaimableBytes = report?.reclaimable_bytes ?? 0;
  const hasReclaimable = reclaimableCount > 0 || reclaimableBytes > 0;
  const preservedEdits =
    cleanupResult?.preserved_user_edits ?? report?.preserved_user_edits ?? [];

  return (
    <section className="workspace-hygiene-card" aria-label={t("hygieneTitle")}>
      <div className="record-title">
        <h4>{t("hygieneTitle")}</h4>
        <button
          type="button"
          className="button secondary small"
          disabled={loading || cleaning}
          onClick={() => void inspect()}
        >
          {loading ? t("hygieneLoading") : t("hygieneInspectBtn")}
        </button>
      </div>

      {error !== null && <ErrorMessage error={error} t={t} />}

      {report && (
        <div className="hygiene-report-body">
          <p className="small">
            {hasReclaimable
              ? summary.reclaimable(reclaimableCount, reclaimableBytes)
              : t("hygieneEmpty")}
          </p>
          {hasReclaimable && categoryEntries.length > 0 && (
            <ul className="hygiene-category-list small muted">
              {categoryEntries.map(([key, info]) => {
                const count =
                  typeof info.count === "number"
                    ? info.count
                    : info.eligible
                      ? 1
                      : 0;
                const bytes =
                  typeof info.reclaimable_bytes === "number"
                    ? info.reclaimable_bytes
                    : typeof info.bytes === "number"
                      ? info.bytes
                      : 0;
                if (count === 0 && bytes === 0) return null;
                const label =
                  CATEGORY_LABELS[key]?.[locale] ?? key.replace(/_/g, " ");
                return (
                  <li key={key}>
                    <span>{label}</span>: <strong>{count}</strong> (
                    {formatBytes(bytes)})
                  </li>
                );
              })}
            </ul>
          )}

          {hasReclaimable && !confirming && (
            <button
              type="button"
              className="button secondary small"
              disabled={cleaning || loading}
              onClick={() => setConfirming(true)}
            >
              {t("hygieneCleanBtn")}
            </button>
          )}

          {hasReclaimable && confirming && (
            <div className="decision-box hygiene-confirm-box" role="region" aria-label={t("hygieneConfirmRun")}>
              <p className="small">{t("hygieneConfirmPrompt")}</p>
              <div className="button-row">
                <button
                  type="button"
                  className="button primary small"
                  disabled={cleaning}
                  onClick={() => void runCleanup()}
                >
                  {cleaning ? t("hygieneCleaning") : t("hygieneConfirmRun")}
                </button>
                <button
                  type="button"
                  className="button secondary small"
                  disabled={cleaning}
                  onClick={() => setConfirming(false)}
                >
                  {t("cancel")}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {preservedEdits.length > 0 && (
        <p className="small muted">
          {t("hygienePreservedEdits")}:{" "}
          <code>{preservedEdits.slice(0, 5).join(", ")}</code>
        </p>
      )}

      {cleanupResult && cleanupResult.applied && (
        <p className="saved-note" role="status">
          {summary.cleaned(
            cleanupResult.deleted_count ?? 0,
            cleanupResult.reclaimed_bytes ?? 0,
          )}
        </p>
      )}
    </section>
  );
}
