import { ImportCheck } from "./ImportCheck";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, segment } from "./api";
import { pickLocale } from "./i18n";
import type { Locale } from "./types";
import "./PaperImport.css";

const copy = {
  "zh-TW": {
    open: "匯入研究檔案",
    choose: "選擇交接檔案",
    help: "一起選取 claims.yml、選用的 figures.yml 和引用的附件。支援範例檔名。最多 24 檔，共 1 MiB。",
    preview: "只在本機預覽，確認後才寫入專案。",
    reading: "正在核對檔案…",
    saving: "正在匯入…",
    apply: "確認匯入",
    cancel: "取消",
    claims: "檔案主張",
    gaps: "證據缺口",
    drafts: "草稿",
    files: "檔案與版本",
    note: "原始清單存入 originals/，附件存入 evidence/。只調整工作副本的引用路徑，不會驗證原文或建立工作區主張。",
    selection:
      "請只選有效的主張、圖表清單與所引用的非空附件，勿重複或加選其他檔案。附件限 BIB、TXT、MD、CSV、TSV、PNG、JPG、JPEG、PDF。",
    done: "研究檔案已匯入。",
    saved: "已匯入。請重新整理以查看主張。",
    conflict: "已有論文資料或範圍衝突。請確認專案與檔案設定，原檔會保留。",
    stale: "預覽已失效，請重新整理後再選取檔案。",
    invalid: "請檢查 YAML 格式、重複欄位與主張編號。",
    links:
      "請核對附件檔名、版本與圖表連結。附件請用檔名引用。執行紀錄、生成腳本及內嵌圖表需用完整專案。",
    retry: "無法預覽，請重新選取檔案。",
    uncertain: "無法確認匯入結果。請先重新整理，確認專案內的檔案。",
  },
  "zh-CN": {
    open: "导入研究文件",
    choose: "选择交接文件",
    help: "一起选取 claims.yml、可选的 figures.yml 和引用的附件。支持示例文件名。最多 24 个文件，共 1 MiB。",
    preview: "仅在本地预览，确认后才写入项目。",
    reading: "正在核对文件…",
    saving: "正在导入…",
    apply: "确认导入",
    cancel: "取消",
    claims: "文件论点",
    gaps: "证据缺口",
    drafts: "草稿",
    files: "文件与版本",
    note: "原始清单存入 originals/，附件存入 evidence/。只调整工作副本的引用路径，不会验证原文或创建工作区论点。",
    selection:
      "请仅选择有效的论点、图表清单和所引用的非空附件，勿重复或加选其他文件。附件限 BIB、TXT、MD、CSV、TSV、PNG、JPG、JPEG、PDF。",
    done: "研究文件已导入。",
    saved: "已导入。请刷新以查看论点。",
    conflict: "已有论文资料或范围冲突。请确认项目与文件设置，原文件会保留。",
    stale: "预览已失效，请刷新后重新选择文件。",
    invalid: "请检查 YAML 格式、重复字段与论点编号。",
    links:
      "请核对附件文件名、版本与图表链接。附件请用文件名引用。运行记录、生成脚本和内嵌图表需使用完整项目。",
    retry: "无法预览，请重新选择文件。",
    uncertain: "无法确认导入结果。请先刷新并确认项目内的文件。",
  },
  en: {
    open: "Import research files",
    choose: "Select handoff files",
    help: "Select claims.yml, optional figures.yml and referenced attachments together. Example filenames also work. Up to 24 files, 1 MiB total.",
    preview: "Preview locally. Files are saved only after confirmation.",
    reading: "Checking files…",
    saving: "Importing…",
    apply: "Confirm import",
    cancel: "Cancel",
    claims: "File claims",
    gaps: "Evidence gaps",
    drafts: "Drafts",
    files: "Files and versions",
    note: "Original lists go in originals/ and attachments in evidence/. Only working copies use new paths. This does not verify passages or create workspace claims.",
    selection:
      "Select only the lists and their nonempty attachments, with no duplicates. Attachments can be BIB, TXT, MD, CSV, TSV, PNG, JPG, JPEG or PDF.",
    done: "Research files imported.",
    saved: "Imported. Refresh to view the claims.",
    conflict:
      "Existing paper files or a scope conflict. Check the project and its file settings. Existing files are preserved.",
    stale: "Preview expired. Refresh and select your files again.",
    invalid: "Check YAML formatting, duplicate fields and claim IDs.",
    links:
      "Check attachment names, versions and figure links. Use filenames only. Run receipts, scripts and embedded figures need the full project.",
    retry: "Preview unavailable. Select files again.",
    uncertain:
      "Import outcome unknown. Refresh and check the project files before retrying.",
  },
};

type Props = {
  project: string;
  title: string;
  namespace: string;
  observationRevision?: number;
  locale?: Locale;
  onSaved: (message: string) => Promise<void>;
};
type Item = { name: string; content: string };
type Preview = {
  preview_id: string;
  files: Record<string, string>;
  destination: string;
  total: number;
  gaps: number;
  drafts: number;
  first_gap: string | null;
};
type Notice =
  | "conflict"
  | "stale"
  | "invalid"
  | "links"
  | "help"
  | "selection"
  | "retry"
  | "uncertain";

function read(file: File): Promise<Item> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () =>
      resolve({
        name: file.name,
        content: String(reader.result).split(",")[1],
      });
    reader.onerror = reader.onabort = () => reject(new Error("Read failed"));
    reader.readAsDataURL(file);
  });
}

export function PaperImport({
  project,
  title,
  namespace,
  observationRevision,
  locale = "en",
  onSaved,
}: Props) {
  const c = pickLocale(locale, copy);
  const [selection, setSelection] = useState<{
    files: Item[];
    view: Preview;
  }>();
  const [busy, setBusy] = useState<"reading" | "saving" | "saved">();
  const [notice, setNotice] = useState<Notice>();
  const active = useRef(0);
  useEffect(
    () => () => {
      active.current++;
    },
    [],
  );
  const path = "/projects/" + segment(project) + "/paper-import-";

  function clear() {
    active.current++;
    setSelection(undefined);
    setBusy(undefined);
    setNotice(undefined);
  }

  function failed(error: unknown, applying = false) {
    const code = error instanceof ApiError ? error.code : "";
    const messages: Record<string, Notice> = {
      paper_invalid: "invalid",
      paper_links: "links",
      paper_conflict: "conflict",
      paper_selection: "selection",
      revision_conflict: "stale",
    };
    setNotice(messages[code] ?? (applying ? "uncertain" : "retry"));
    setBusy(undefined);
    setSelection(undefined);
  }

  async function preview(chosen: File[]) {
    clear();
    if (!chosen.length) return;
    if (
      chosen.length > 24 ||
      chosen.reduce((n, f) => n + f.size, 0) > 1048576
    ) {
      setNotice("help");
      return;
    }
    const id = active.current;
    setBusy("reading");
    try {
      const files = await Promise.all(chosen.map(read));
      if (id !== active.current) return;
      const view = await api<Preview>(path + "preview", {
        workspace_instance_id: namespace,
        files,
      });
      if (id !== active.current) return;
      setSelection({ files, view });
      setBusy(undefined);
    } catch (error) {
      if (id === active.current) failed(error);
    }
  }

  async function apply() {
    if (!selection || busy) return;
    const id = active.current;
    setBusy("saving");
    try {
      await api(path + "apply", {
        workspace_instance_id: namespace,
        files: selection.files,
        preview_id: selection.view.preview_id,
      });
    } catch (error) {
      if (id === active.current) failed(error, true);
      return;
    }
    if (id !== active.current) return;
    setSelection(undefined);
    setBusy("saved");
    // A failed follow-up refresh must not become an invitation to replay the write.
    try {
      await onSaved(c.done);
    } catch {
      /* The saved notice remains visible. */
    }
  }

  return (
    <details
      className="paper-import"
      onToggle={(event) => {
        if (!event.currentTarget.open && busy !== "saving" && busy !== "saved")
          clear();
      }}
    >
      <summary>{c.open}</summary>
      <div className="paper-import-body">
        {!busy && !selection && (
          <>
            <p>
              {c.help} {c.preview}
            </p>
            <label>
              {c.choose}
              <input
                type="file"
                multiple
                onChange={(event) => {
                  const files = Array.from(event.target.files ?? []);
                  event.target.value = "";
                  void preview(files);
                }}
              />
            </label>
            <ImportCheck key={observationRevision} project={project} locale={locale} />
          </>
        )}
        {busy && <p role="status">{c[busy]}</p>}
        {notice && <p role="alert">{c[notice]}</p>}
        {selection && (
          <>
            <strong>
              {title} · {project}
            </strong>
            <div role="status" className="paper-memory-title">
              <span>
                {c.claims} {selection.view.total}
              </span>
              <strong className={selection.view.gaps ? "has-gaps" : undefined}>
                {c.gaps} {selection.view.gaps}
              </strong>
              <span>
                {c.drafts} {selection.view.drafts}
              </span>
            </div>
            {selection.view.first_gap && <p>{selection.view.first_gap}</p>}
            <details>
              <summary>
                {c.files} ({selection.files.length})
              </summary>
              <code>{selection.view.destination}</code>
              {Object.entries(selection.view.files).map(([name, hash]) => (
                <div key={name}>
                  {name} · <code>{hash}</code>
                </div>
              ))}
            </details>
            <p>{c.note}</p>
            <div className="paper-import-actions">
              <button
                className="button primary"
                type="button"
                disabled={!!busy}
                onClick={apply}
              >
                {c.apply}
              </button>
              <button
                className="button secondary"
                type="button"
                disabled={!!busy}
                onClick={clear}
              >
                {c.cancel}
              </button>
            </div>
          </>
        )}
      </div>
    </details>
  );
}
