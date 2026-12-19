import { useEffect, useRef, useState } from "react";
import { api, segment } from "./api";
import { pickLocale } from "./i18n";
import type { Locale } from "./types";

type Copy = {
  kind: "original" | "working" | "attachment";
  name: string;
  status: "match" | "changed" | "missing" | "unavailable";
  expected_sha256: string;
  observed_sha256: string | null;
};
type Receipt = {
  state: "match" | "changed" | "no_baseline" | "unavailable";
  files: Copy[];
};
const strings = {
  "zh-TW": {
    check: "核對匯入檔案",
    checking: "正在核對…",
    same: (n: number) => n + " 份檔案與匯入紀錄相符",
    issues: (n: number) => "有 " + n + " 份檔案需檢查",
    no_baseline: "沒有匯入紀錄，無法比對較早或手動加入的檔案。",
    unavailable: "無法核對，請檢查此專案的匯入紀錄與檔案權限。",
    details: "檔案與 SHA-256",
    original: "原始清單",
    attachment: "附件",
    working: "工作副本",
    match: "相符",
    changed: "已變更",
    missing: "缺少",
    unreadable: "無法讀取",
    expected: "匯入時",
    observed: "本次檢查",
    note: "僅比對本機檔案與匯入時的版本。這項檢查不判斷論文真偽或主張是否成立。",
  },
  "zh-CN": {
    check: "核对导入文件",
    checking: "正在核对…",
    same: (n: number) => n + " 份文件与导入记录相符",
    issues: (n: number) => "有 " + n + " 份文件需检查",
    no_baseline: "没有导入记录，无法比对较早或手动添加的文件。",
    unavailable: "无法核对，请检查此项目的导入记录与文件权限。",
    details: "文件与 SHA-256",
    original: "原始清单",
    attachment: "附件",
    working: "工作副本",
    match: "相符",
    changed: "已更改",
    missing: "缺失",
    unreadable: "无法读取",
    expected: "导入时",
    observed: "本次检查",
    note: "仅比对本地文件与导入时的版本。这项检查不判断论文真伪或论点是否成立。",
  },
  en: {
    check: "Check imported files",
    checking: "Checking…",
    same: (n: number) => n + " files match the import record",
    issues: (n: number) =>
      n === 1 ? "1 file needs attention" : n + " files need attention",
    no_baseline:
      "No import record. Earlier or manually added files cannot be compared.",
    unavailable:
      "Unable to check. Review the project’s import record and file permissions.",
    details: "Files and SHA-256",
    original: "Original list",
    attachment: "Attachment",
    working: "Working copy",
    match: "Matches",
    changed: "Changed",
    missing: "Missing",
    unreadable: "Unreadable",
    expected: "At import",
    observed: "This check",
    note: "Compares local copies with the import record only. It cannot establish authenticity or support for a claim.",
  },
};

// The caller keys this view to the selected project and its current observation.
export function ImportCheck({
  project,
  locale = "en",
}: {
  project: string;
  locale?: Locale;
}) {
  const c = pickLocale(locale, strings);
  const [result, setResult] = useState<Receipt>();
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  async function check() {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setResult(undefined);
    setBusy(true);
    try {
      const view = await api<Receipt>(
        "/projects/" + segment(project) + "/paper-import-check",
        undefined,
        controller.signal,
      );
      if (!controller.signal.aborted) setResult(view);
    } catch {
      if (!controller.signal.aborted)
        setResult({ state: "unavailable", files: [] });
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  const issues = result?.files.filter((file) => file.status !== "match") ?? [];
  return (
    <div className="import-check">
      <button
        type="button"
        disabled={busy}
        className="button secondary small"
        onClick={check}
      >
        {c.check}
      </button>
      <span role="status">
        {busy && c.checking}
        {result &&
          (result.state === "match" && result.files.length && !issues.length
            ? c.same(result.files.length)
            : issues.length
              ? c.issues(issues.length)
              : result.state === "no_baseline"
                ? c.no_baseline
                : c.unavailable)}
      </span>
      {result && result.files.length > 0 && (
        <details open={issues.length > 0}>
          <summary>{c.details}</summary>
          <p className="muted">{c.note}</p>
          {[
            ...issues,
            ...result.files.filter((file) => file.status === "match"),
          ].map((file) => (
            <details key={file.kind + "/" + file.name}>
              <summary>
                <bdi>
                  {c[file.kind]} · {file.name}
                </bdi>{" "}
                <strong className={file.status === "match" ? "" : "has-gaps"}>
                  {file.status === "unavailable"
                    ? c.unreadable
                    : c[file.status]}
                </strong>
              </summary>
              <div>
                {c.expected} <code>{file.expected_sha256}</code>
              </div>
              {file.observed_sha256 && (
                <div>
                  {c.observed} <code>{file.observed_sha256}</code>
                </div>
              )}
            </details>
          ))}
        </details>
      )}
    </div>
  );
}
