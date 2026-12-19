import { useEffect, useId, useRef, useState } from "react";
import { api, segment } from "./api";
import { cleanBareDoi } from "./citations";
import { pickLocale } from "./i18n";
import type { Locale, ResearchRecord } from "./types";
import "./DoiComparison.css";

const en = {
  open: "Check DOI metadata",
  privacy: "Only this public DOI is sent to Crossref and, if needed, OpenAlex.",
  check: "Compare metadata",
  loading: "Comparing metadata…",
  retry: "Retry",
  error: "Lookup unavailable. Try again later.",
  empty: "No record returned. Check the DOI or try again later.",
  same: "DOI, title and year match",
  different: "Metadata differs",
  capitalization: "DOI and year match. Check title capitalization.",
  incomplete: "Incomplete metadata",
  limit:
    "A match does not verify the claim, certify the source or change review status.",
  saved: "Saved",
  title: "Title",
  year: "Year",
  missing: "Unavailable",
};
const copy: Record<Locale, typeof en> = {
  en,
  "zh-TW": {
    open: "比對 DOI 書目",
    privacy: "只將這個公開 DOI 傳給 Crossref，必要時再查詢 OpenAlex。",
    check: "比對書目",
    loading: "正在比對書目…",
    retry: "重試",
    error: "目前無法查詢，請稍後再試。",
    empty: "未取得書目。請核對 DOI 或稍後再試。",
    same: "DOI、篇名與年份相符",
    different: "書目有差異",
    capitalization: "DOI 與年份相符，請核對篇名大小寫。",
    incomplete: "書目資料不完整",
    limit: "書目相符不代表來源可靠或主張成立，也不會變更判讀狀態。",
    saved: "已儲存",
    title: "篇名",
    year: "年份",
    missing: "無資料",
  },
  "zh-CN": {
    open: "比对 DOI 书目",
    privacy: "仅将这个公开 DOI 发送至 Crossref，必要时再查询 OpenAlex。",
    check: "比对书目",
    loading: "正在比对书目…",
    retry: "重试",
    error: "暂时无法查询，请稍后重试。",
    empty: "未获取书目。请核对 DOI 或稍后重试。",
    same: "DOI、标题与年份相符",
    different: "书目信息有差异",
    capitalization: "DOI 和年份相符，请核对标题大小写。",
    incomplete: "书目信息不完整",
    limit: "书目相符不代表来源可靠或论点成立，也不会改变判断状态。",
    saved: "已保存",
    title: "标题",
    year: "年份",
    missing: "无数据",
  },
};

type Props = { projectId: string; source: ResearchRecord; locale: Locale };
type Fields = { doi: string; title: string; year: string };
type Result = Fields & { provider: "Crossref" | "OpenAlex" };
type Lookup = {
  found: boolean;
  provider?: string;
  result?: { provider_doi?: unknown; title?: unknown; year?: unknown } | null;
};

function doiValue(value: unknown) {
  if (typeof value !== "string") return "";
  const doi = cleanBareDoi(value);
  // Decline arbitrary URLs, query strings and pasted text. Never send the locator itself.
  return doi.length <= 500 && /^10\.\d{4,9}\/[-._;()/:a-z0-9]+$/i.test(doi)
    ? doi.toLowerCase()
    : "";
}

function fields(doi: string, title: unknown, year: unknown): Fields {
  const date =
    typeof year === "string" || typeof year === "number"
      ? String(year).trim()
      : "";
  // Preserve case, punctuation and mathematical symbols in scientific titles.
  return {
    doi,
    title:
      typeof title === "string"
        ? title.normalize("NFC").trim().replace(/\s+/g, " ")
        : "",
    year: /^[1-9]\d{3}$/.test(date) ? date : "",
  };
}

export function DoiComparison({ projectId, source, locale }: Props) {
  const { doi, locator, title, year } = source.data;
  const fromLink =
    source.data.locator_kind !== "local-copy" &&
    typeof locator === "string" &&
    /^https?:\/\/(?:dx\.)?doi\.org\//i.test(locator.trim())
      ? locator
      : "";
  const saved = fields(doiValue(doi || fromLink), title, year);
  if (!projectId || source.kind !== "source" || !saved.doi) return null;
  // Revoke the old display and request synchronously whenever its inputs change.
  return (
    <Comparison
      key={JSON.stringify([projectId, source.id, saved])}
      projectId={projectId}
      saved={saved}
      locale={locale}
    />
  );
}

function Comparison({
  projectId,
  saved,
  locale,
}: Omit<Props, "source"> & { saved: Fields }) {
  const c = pickLocale(locale, copy);
  const id = useId();
  const [result, setResult] = useState<
    Result | "loading" | "error" | "empty"
  >();
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function compare() {
    if (active.current) return;
    const request = new AbortController();
    active.current = request;
    setResult("loading");
    // Read-only POST. Bound both provider attempts and never retry automatically.
    const timer = window.setTimeout(() => {
      request.abort();
      active.current = null;
      setResult("error");
    }, 45000);
    request.signal.addEventListener("abort", () => window.clearTimeout(timer), {
      once: true,
    });
    try {
      const value = await api<Lookup>(
        "/projects/" + segment(projectId) + "/lookup-doi",
        { doi: saved.doi },
        request.signal,
      );
      if (request.signal.aborted) return;
      const provider =
        value.provider === "crossref"
          ? "Crossref"
          : value.provider === "openalex"
            ? "OpenAlex"
            : null;
      const paper = value.result;
      if (value.found === false) setResult("empty");
      else if (value.found !== true || !provider || !paper) setResult("error");
      else {
        // Legacy result.doi may echo our request when the provider omitted it.
        setResult({
          provider,
          ...fields(doiValue(paper.provider_doi), paper.title, paper.year),
        });
      }
    } catch {
      if (!request.signal.aborted) setResult("error");
    } finally {
      window.clearTimeout(timer);
      if (active.current === request) active.current = null;
    }
  }

  const record = typeof result === "object" ? result : null;
  const labels = { doi: "DOI", title: c.title, year: c.year };
  const differences = record
    ? (["doi", "title", "year"] as const).filter(
        (key) => !saved[key] || !record[key] || saved[key] !== record[key],
      )
    : [];
  const mismatch =
    record && differences.some((key) => saved[key] && record[key]);

  // Case can distinguish scientific terms. Keep both titles visible for review.
  const caseOnly =
    record &&
    differences.length === 1 &&
    differences[0] === "title" &&
    saved.title !== record.title &&
    saved.title.toLowerCase() === record.title.toLowerCase();
  return (
    <details
      className="doi-comparison"
      onToggle={(event) => {
        if (!event.currentTarget.open && active.current) {
          active.current.abort();
          active.current = null;
          setResult(undefined);
        }
      }}
    >
      <summary>{c.open}</summary>
      <div className="doi-comparison-body">
        <div id={id}>
          {c.privacy} <bdi>{saved.doi}</bdi>
        </div>
        <button
          type="button"
          className="button small secondary"
          aria-describedby={id}
          onClick={compare}
          disabled={result === "loading"}
        >
          {result === "error" || result === "empty" ? c.retry : c.check}
        </button>
        {result === "error" && <div role="alert">{c.error}</div>}
        {result && result !== "error" && (
          <div role="status" aria-label={c.open}>
            {result === "loading" ? (
              c.loading
            ) : result === "empty" ? (
              c.empty
            ) : (
              <>
                <strong>
                  {caseOnly
                    ? c.capitalization
                    : mismatch
                      ? c.different
                      : differences.length
                        ? c.incomplete
                        : c.same}
                </strong>{" "}
                · {result.provider}
              </>
            )}
          </div>
        )}
        {record &&
          differences.map((key) => (
            <div className="doi-difference" key={key}>
              <strong>{labels[key]}</strong>
              <span>{c.saved}</span>
              <bdi>{saved[key] || c.missing}</bdi>
              <span>{record.provider}</span>
              <bdi>{record[key] || c.missing}</bdi>
            </div>
          ))}
        <div>{c.limit}</div>
      </div>
    </details>
  );
}
