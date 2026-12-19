import { useEffect, useState } from "react";
import { api, segment } from "./api";
import { pickLocale } from "./i18n";
import type { Locale, PaperAuthority } from "./types";
import "./PaperMemory.css";

const text = {
  "zh-TW": {
    label: "檔案主張",
    workspace: "工作區主張",
    open: "在證據頁檢視檔案主張",
    loading: "正在讀取主張清單…",
    gap: "證據缺口",
    draft: "草稿",
    supported: "檔案標記支持",
    rejected: "已移除",
    more: "其他檔案主張",
    note: "只讀取檔案中的標記，未加入工作區統計。請另行檢查引用檔案。",
    review: "前往投稿檢查",
    invalid: "無法讀取主張。請檢查 claims.yml 格式及重複的 ID 或欄位。",
    changed: "主張檔案已變更，請重新整理專案。",
    unavailable: "目前讀不到主張清單，請重新整理專案。",
    too_large: "主張檔超過 1 MiB，請直接查閱原檔。",
    limited: "僅列前 20 條，優先顯示證據缺口。",
  },
  "zh-CN": {
    label: "文件论点",
    workspace: "工作区论点",
    open: "在证据页查看文件论点",
    loading: "正在读取论点清单…",
    gap: "证据缺口",
    draft: "草稿",
    supported: "文件标记支持",
    rejected: "已移除",
    more: "其他文件论点",
    note: "仅读取文件中的标记，未加入工作区统计。请另行检查引用文件。",
    review: "前往投稿检查",
    invalid: "无法读取论点。请检查 claims.yml 格式及重复的 ID 或字段。",
    changed: "论点文件已更改，请刷新项目。",
    unavailable: "目前无法读取论点清单，请刷新项目。",
    too_large: "论点文件超过 1 MiB，请直接查阅原文件。",
    limited: "仅列前 20 条，优先显示证据缺口。",
  },
  en: {
    label: "Claims in file",
    workspace: "Workspace claims",
    open: "View file claims in Evidence",
    loading: "Reading the claim list…",
    gap: "Evidence gaps",
    draft: "Drafts",
    supported: "Marked supported in file",
    rejected: "Removed",
    more: "Other file claims",
    note: "File labels only. Workspace totals are separate. Check referenced files before relying on a claim.",
    review: "Go to submission checks",
    invalid:
      "Check claims.yml for invalid formatting or duplicate IDs or fields.",
    changed: "The claim file changed. Refresh the project.",
    unavailable: "Claim list unavailable. Refresh the project.",
    too_large: "The claim file exceeds 1 MiB. Open the file directly.",
    limited: "Showing the first 20, gaps first.",
  },
};

type State = "gap" | "draft" | "supported" | "rejected";
type Row = { id: string; text: string; status: State; gap_reason?: string };
type Preview = {
  state: "available";
  sha256: string;
  relative_path: string;
  total: number;
  counts: Record<State, number>;
  rows: Row[];
};
type Result =
  | Preview
  | { state: "invalid" | "changed" | "too_large" | "unavailable" };

export function paperFile(authority?: PaperAuthority | null) {
  const files = authority?.files as Record<string, string> | undefined;
  const hash = files?.["claims.yml"];
  if (authority?.status !== "active" || !authority.relative_path || !hash)
    return;
  return { hash, dir: authority.relative_path };
}

export function paperLabels(locale: Locale = "en") {
  return pickLocale(locale, text);
}

// Mounted only while viewing Evidence. Identity changes remount this component.
export function PaperMemory({
  project,
  hash,
  dir,
  locale,
  onCheck,
}: {
  project: string;
  hash: string;
  dir: string;
  locale?: Locale;
  onCheck: () => void;
}) {
  const c = paperLabels(locale);
  const [result, setResult] = useState<Result>();
  useEffect(() => {
    const request = new AbortController();
    api<Result>(
      "/projects/" + segment(project) + "/paper-memory",
      undefined,
      request.signal,
    )
      .then((view) => {
        if (request.signal.aborted) return;
        if (view.state === "available") {
          setResult(
            view.sha256 === hash && view.relative_path === dir
              ? view
              : { state: "changed" },
          );
        } else if (view.state === "invalid" || view.state === "too_large") {
          setResult(view);
        } else {
          setResult({ state: "changed" });
        }
      })
      .catch(() => {
        if (!request.signal.aborted) setResult({ state: "unavailable" });
      });
    return () => request.abort();
  }, [project, hash, dir]);
  const renderRow = (row: Row) => (
    <div className="file-claim" key={row.id}>
      <strong>
        {row.id} · {c[row.status]}
      </strong>
      <span>{row.text}</span>
      {row.gap_reason && <div>{row.gap_reason}</div>}
    </div>
  );
  return (
    <section className="paper-memory" aria-label={c.label}>
      <div className="paper-memory-title">
        <h3>
          {c.label}
          {result?.state === "available" && " · " + result.total}
        </h3>
        {result?.state === "available" && (
          <>
            <strong className={result.counts.gap ? "has-gaps" : undefined}>
              {c.gap} {result.counts.gap}
            </strong>
            <span>
              {c.draft} {result.counts.draft}
            </span>
          </>
        )}
        <button
          className="button secondary small"
          type="button"
          onClick={onCheck}
        >
          {c.review}
        </button>
      </div>
      {!result ? (
        <p role="status">{c.loading}</p>
      ) : result.state !== "available" ? (
        <p role="alert">{c[result.state]}</p>
      ) : (
        <>
          {result.rows.length > 0 && renderRow(result.rows[0])}
          {result.rows.length > 1 && (
            <details>
              <summary>
                {c.more} ({result.total - 1})
              </summary>
              {result.rows.slice(1).map(renderRow)}
              {result.total > result.rows.length && <p>{c.limited}</p>}
            </details>
          )}
          <p className="small muted">{c.note}</p>
        </>
      )}
      <code>{dir}/<wbr />claims.yml</code>
    </section>
  );
}
