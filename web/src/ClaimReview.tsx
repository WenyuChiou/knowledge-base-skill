import { useEffect, useId, useRef, useState } from "react";
import { api, ApiError, segment } from "./api";
import { originalRange, uncertainMutation, type TextPreview } from "./AbstractDraft";
import { DoiComparison } from "./DoiComparison";
import { resolveReadingScope } from "./citations";
import { pickLocale } from "./i18n";
import { previewMatchesArtifact, readableArtifact } from "./sourceStorage";
import type { Artifact, ClaimReviewEntry, Locale, ResearchRecord } from "./types";
import { QuoteFinder } from "./QuoteFinder";
import "./ClaimReview.css";

type Props = {
  projectId: string;
  revision?: string;
  claimId: string;
  source: ResearchRecord;
  artifact?: Artifact;
  review?: ClaimReviewEntry;
  canReview: boolean;
  excluded?: boolean;
  locale: Locale;
  onSaved: () => Promise<void>;
};

const en = {
  review: "Review passage",
  previous: "Previous review",
  stale: "Needs review",
  reviewAgain: "Check the current claim against the source again.",
  abstractOnly: "Abstract only",
  passage: "Selected passage",
  supported: "Supports",
  partial: "Partly supports",
  contradicted: "Contradicts",
  insufficient: "Insufficient evidence",
  excluded: "Restore this source or revise its screening before saving a review.",
  unavailable: "To record a decision, reopen this workspace with",
  select: "Select up to 1,500 characters in the saved text with the mouse or Shift + arrows.",
  abstract: "Saved abstract",
  text: "Saved text",
  loading: "Loading passage…",
  noText: "No saved passage. You can record insufficient evidence.",
  loadError: "Saved text unavailable. Check the source version.",
  retry: "Retry",
  length: "Select a shorter passage.",
  chars: "Characters",
  locator: "Location or page",
  verdict: "How does this passage relate to the claim?",
  abstractVerdict: "How does this abstract passage relate to the claim?",
  finding: "Review finding",
  choose: "Choose a finding",
  why: "Reason",
  save: "Save review",
  saving: "Saving…",
  saved: "Review saved",
  recheck: "Check latest version",
  changed: "The project changed. Check the current text and last review before saving.",
  conflict: "The project changed. Refresh and check this passage again.",
  uncertain: "Refresh to check whether the review was saved before trying again.",
  failed: "Review not saved. Check your entries and try again.",
  identity: "Source identity is unverified. Reviewing a passage does not verify the source.",
};

const copy: Record<Locale, typeof en> = {
  en,
  "zh-TW": {
    review: "核對原文",
    previous: "上次判讀",
    stale: "待複核",
    reviewAgain: "請重新核對目前的主張與來源。",
    abstractOnly: "僅摘要",
    passage: "所選段落",
    supported: "支持",
    partial: "部分支持",
    contradicted: "與主張相反",
    insufficient: "證據不足",
    excluded: "這筆來源已封存或排除。請先恢復來源或重新篩選。",
    unavailable: "若要記錄判讀，請用下列指令重新開啟這個工作區",
    select: "以滑鼠或 Shift 加方向鍵在已儲存的文字中選取原文，最多 1,500 字。",
    abstract: "已儲存的摘要",
    text: "已儲存的文字",
    loading: "正在載入原文…",
    noText: "沒有可用的原文。可先記錄「證據不足」。",
    loadError: "無法載入已儲存的文字，請確認來源版本。",
    retry: "重試",
    length: "請縮短選取的原文。",
    chars: "字元",
    locator: "位置或頁碼",
    verdict: "這段原文如何回應主張？",
    abstractVerdict: "這段摘要如何回應主張？",
    finding: "判讀結果",
    choose: "選擇判讀結果",
    why: "理由",
    save: "儲存判讀",
    saving: "正在儲存…",
    saved: "判讀已儲存",
    recheck: "核對最新版本",
    changed: "專案已有變更。儲存前請再次核對原文與上次判讀。",
    conflict: "專案已有變更，請重新整理後再次核對原文。",
    uncertain: "請先重新整理，確認判讀是否已儲存，再決定是否重試。",
    failed: "判讀未儲存，請檢查填寫內容後再試。",
    identity: "來源身分尚未驗證。核對原文不會變更來源驗證狀態。",
  },
  "zh-CN": {
    review: "核对原文",
    previous: "上次判断",
    stale: "待复核",
    reviewAgain: "请重新核对当前论点和来源。",
    abstractOnly: "仅摘要",
    passage: "所选段落",
    supported: "支持",
    partial: "部分支持",
    contradicted: "与论点相反",
    insufficient: "证据不足",
    excluded: "此来源已归档或排除。请先恢复来源或重新筛选。",
    unavailable: "如需记录判断，请用以下命令重新打开此工作区",
    select: "用鼠标或 Shift 加方向键在已保存的文字中选择原文，最多 1,500 字。",
    abstract: "已保存的摘要",
    text: "已保存的文字",
    loading: "正在加载原文…",
    noText: "没有可用的原文。可先记录“证据不足”。",
    loadError: "无法加载已保存的文字，请确认来源版本。",
    retry: "重试",
    length: "请缩短所选原文。",
    chars: "字符",
    locator: "位置或页码",
    verdict: "这段原文如何回应论点？",
    abstractVerdict: "这段摘要如何回应论点？",
    finding: "判断结果",
    choose: "选择判断结果",
    why: "理由",
    save: "保存判断",
    saving: "正在保存…",
    saved: "判断已保存",
    recheck: "核对最新版本",
    changed: "项目已有更改。保存前请再次核对原文与上次判断。",
    conflict: "项目已有更改，请刷新后重新核对原文。",
    uncertain: "请先刷新，确认判断是否已保存，再决定是否重试。",
    failed: "判断未保存，请检查填写内容后重试。",
    identity: "来源身份尚未验证。核对原文不会更改来源验证状态。",
  },
};

type Range = { start: number; end: number };
const outcomes = ["supported", "partial", "contradicted", "insufficient"] as const;

function quote(text: string, range?: Partial<Range>) {
  const { start, end } = range ?? {};
  if (
    start == null ||
    end == null ||
    !Number.isInteger(start) ||
    !Number.isInteger(end) ||
    start < 0 ||
    end <= start ||
    end - start > 1500
  )
    return "";
  const points = Array.from(text);
  return end <= points.length ? points.slice(start, end).join("") : "";
}

export function ClaimReview(props: Props) {
  const { projectId, claimId, source, artifact, canReview } = props;
  // A revision change keeps the draft. A different source or saved file starts fresh.
  const identity = JSON.stringify([
    projectId,
    claimId,
    source.id,
    canReview,
    artifact?.id,
    artifact?.sha256,
    artifact?.path,
    artifact?.source_record_id,
    artifact?.project_id,
  ]);
  return <ReviewSession key={identity} {...props} />;
}

function ReviewSession({
  projectId,
  revision,
  claimId,
  source,
  artifact,
  review,
  canReview,
  excluded,
  locale,
  onSaved,
}: Props) {
  const c = pickLocale(locale, copy);
  const id = useId();
  const toggle = useRef<HTMLButtonElement>(null);
  const path = "/projects/" + segment(projectId);
  const [open, setOpen] = useState(false);
  const version = JSON.stringify([revision, review?.id, review?.current]);
  const [basis, setBasis] = useState<string | null>();
  const changed = basis !== undefined && basis !== version;
  const [attempt, setAttempt] = useState(0);
  const [preview, setPreview] = useState<{ text: string } | "unavailable" | "retrying">();
  const needsPreview = preview === "unavailable" || preview === "retrying";
  const [range, setRange] = useState<Range>();
  const [locator, setLocator] = useState("");
  const [rationale, setRationale] = useState("");
  const [verdict, setVerdict] = useState<ClaimReviewEntry["verdict"] | "">("");
  const [status, setStatus] = useState<"saving" | "saved" | "conflict" | "uncertain" | "failed">();
  // Availability can change twice without a project revision. Invalidate the
  // selection before rendering, keeping the reason until an explicit recheck.
  const [current, setCurrent] = useState(artifact?.current);
  if (current !== artifact?.current) {
    setCurrent(artifact?.current);
    setPreview(artifact?.current ? "retrying" : "unavailable");
    setRange(undefined);
    setLocator("");
    if (basis !== undefined) setBasis(null);
  }

  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    if (!open || !artifact) return;
    const controller = new AbortController();
    const { signal } = controller;
    async function read(a: Artifact) {
      if (!a.current || !readableArtifact(a, projectId, source.id)) {
        setPreview("unavailable");
        return;
      }
      try {
        const result = await api<{ preview: TextPreview }>(
          path + "/artifacts/" + segment(a.id) + "/text",
          undefined,
          signal,
        );
        if (!signal.aborted)
          setPreview(previewMatchesArtifact(result.preview, a) ? { text: result.preview.text } : "unavailable");
      } catch {
        if (!signal.aborted) setPreview("unavailable");
      }
    }
    void read(artifact);
    return () => controller.abort();
    // The session key binds the artifact. Polling may recreate identical objects.
  }, [open, attempt, artifact?.current]);

  const text = artifact
    ? (typeof preview === "object" ? preview.text : "")
    : !("intake" in source.data) && typeof source.data.abstract === "string"
      ? source.data.abstract
      : "";
  // A source may declare full text even when the only selectable field is its
  // abstract. Conversely, text intake can itself contain just an abstract.
  const abstractOnly =
    !artifact || ["abstract", "abstract-only", "abstract-snippet"].includes(resolveReadingScope(source.data).toLowerCase());
  const hasPassage = review?.start != null && review.end != null;
  const canLocate = artifact ? artifact.current && !needsPreview : !!text.trim();
  const reviewCurrent =
    review?.current && !excluded && (hasPassage ? canLocate : review.verdict === "insufficient");
  const prior = reviewCurrent && open ? quote(text, review) : "";
  const selected = open && !changed ? quote(text, range) : "";
  const insufficient = verdict === "insufficient";
  const whyLength = Array.from(rationale).length;
  const locked = changed || (!!status && status !== "failed");
  // A fresh server entry confirms a save. Keep drafts from competing updates until reviewed.
  useEffect(() => {
    if (!changed || status !== "saved") return;
    // Keep keyboard users at this source when the saved editor closes.
    // A delayed reply must not steal focus from another page or field.
    const button = toggle.current;
    if (button && !button.closest("[hidden]") &&
        (document.activeElement === document.body || button.parentElement?.contains(document.activeElement))) {
      button.focus();
    }
    setOpen(false);
    setBasis(undefined);
    setPreview(undefined);
    setStatus(undefined);
    setRange(undefined);
    setLocator("");
    setRationale("");
    setVerdict("");
  }, [changed, status]);
  const valid =
    !!revision &&
    !excluded &&
    canReview &&
    !locked &&
    !!verdict &&
    !!rationale.trim() &&
    whyLength <= 600 &&
    (insufficient || (!!selected.trim() && !!locator.trim() && Array.from(locator).length <= 160));

  function updateSelection(area: HTMLTextAreaElement) {
    if (!canReview || locked || excluded) return;
    const r = originalRange(text, area.selectionStart, area.selectionEnd);
    setRange(r ?? undefined);
    setLocator(r && r.end - r.start <= 1500 ? c.chars + " " + (r.start + 1) + "–" + r.end : "");
  }

  // Some browsers scroll a read-only textarea instead of moving its caret.
  // Work in displayed UTF-16 here. Convert to raw Unicode offsets only once
  // the selection is known, using the same CRLF mapping as the reading desk.
  function moveCaret(event: React.KeyboardEvent<HTMLTextAreaElement>) {
    const { key, currentTarget: area, shiftKey, ctrlKey, altKey, metaKey } = event;
    if (altKey || metaKey || event.nativeEvent.isComposing) return;
    const { value, selectionStart: left, selectionEnd: right } = area;
    const backwards = area.selectionDirection === "backward";
    const anchor = backwards ? right : left;
    const cursor = backwards ? left : right;
    let next = cursor;
    if (key === "Home") {
      next = ctrlKey || cursor === 0 ? 0 : value.lastIndexOf("\n", cursor - 1) + 1;
    } else if (key === "End") {
      const lineEnd = value.indexOf("\n", cursor);
      next = ctrlKey || lineEnd < 0 ? value.length : lineEnd;
    } else if (!ctrlKey && key === "ArrowLeft") {
      const step = (value.codePointAt(cursor - 2) ?? 0) > 0xffff ? 2 : 1;
      next = !shiftKey && left !== right ? left : Math.max(0, cursor - step);
    } else if (!ctrlKey && key === "ArrowRight") {
      const step = (value.codePointAt(cursor) ?? 0) > 0xffff ? 2 : 1;
      next = !shiftKey && left !== right ? right : Math.min(value.length, cursor + step);
    } else return;
    event.preventDefault();
    const start = shiftKey ? anchor : next;
    area.setSelectionRange(Math.min(start, next), Math.max(start, next), next < start ? "backward" : "forward");
    updateSelection(area);
  }

  async function save() {
    if (!valid) return;
    setStatus("saving");
    try {
      await api(path + "/claim-review", {
        expected_revision: revision,
        claim_id: claimId,
        source_id: source.id,
        previous_id: review?.id ?? null,
        verdict,
        rationale: rationale.trim(),
        locator: insufficient ? "" : locator.trim(),
        start: insufficient ? null : range?.start,
        end: insufficient ? null : range?.end,
      });
    } catch (err) {
      setStatus(
        err instanceof ApiError && err.status === 409
          ? "conflict"
          : uncertainMutation(err)
            ? "uncertain"
            : "failed",
      );
      return;
    }
    if (!mounted.current) return;
    setStatus("saved");
    try {
      await onSaved();
    } catch {
      setStatus("uncertain");
    }
  }

  return (
    <div className="claim-review">
      <button
        type="button"
        ref={toggle}
        className="claim-review-toggle"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          if (!open && basis === undefined) setBasis(version);
          setOpen(!open);
          // Drop private text on close. After a failed read, only a matching
          // preview can restore a passage verdict, even across reopen or retry.
          setPreview(needsPreview ? "retrying" : undefined);
        }}
      >
        <span aria-hidden="true">{open ? "▾" : "▸"}</span> {c.review}
        {review && (
          <span
            className="claim-review-result"
            data-verdict={reviewCurrent ? review.verdict : "stale"}
            data-scope={reviewCurrent && hasPassage && abstractOnly ? "abstract" : undefined}
          >
            {reviewCurrent && hasPassage && (abstractOnly ? c.abstractOnly : c.passage) + " · "}
            <span>{reviewCurrent ? c[review.verdict] : c.stale}</span>
          </span>
        )}
      </button>
      <div id={id} hidden={!open}>
        {open && (
          <div className="claim-review-panel">
            {review && (
              <div>
                <strong>{c.previous}</strong>
                {!reviewCurrent && " · " + c[review.verdict]} · {review.recorded_at.slice(0, 10)} {review.locator}
                {prior && <blockquote>{prior}</blockquote>}
                <div>{review.rationale}</div>
                {!reviewCurrent && !excluded && !changed && <div>{c.reviewAgain}</div>}
              </div>
            )}
            {changed && canReview && status !== "saving" && (
              <div role="alert">
                {c.changed}{" "}
                <button
                  type="button"
                  className="button secondary small"
                  onClick={() => {
                    setBasis(version);
                    setRange(undefined);
                    setLocator("");
                    setStatus(undefined);
                  }}
                >
                  {c.recheck}
                </button>
              </div>
            )}
            {source.data.identity_status !== "verified" && <span>{c.identity}</span>}
            <DoiComparison projectId={projectId} source={source} locale={locale} />
            {artifact && (preview === undefined || preview === "retrying") ? (
              <span role="status">{c.loading}</span>
            ) : artifact && preview === "unavailable" ? (
              <div role="alert">
                {c.loadError}{" "}
                <button
                  type="button"
                  className="button small secondary"
                  onClick={() => {
                    setPreview("retrying");
                    setAttempt((a) => a + 1);
                  }}
                >
                  {c.retry}
                </button>
              </div>
            ) : !text.trim() ? (
              <span>{c.noText}</span>
            ) : (
              <QuoteFinder
                key={version}
                text={text}
                label={abstractOnly ? c.abstract : c.text}
                locale={locale}
                abstractOnly={abstractOnly}
                hint={!excluded && canReview && revision && !insufficient ? id + "-hint" : undefined}
                canUse={!!revision && !excluded && canReview && !locked && !insufficient}
                onSelect={updateSelection}
                onKeyDown={moveCaret}
              />
            )}
            {excluded ? (
              <span>{c.excluded}</span>
            ) : !canReview ? (
              <div>
                {c.unavailable} <code>research-hub open --human-approvals</code>
              </div>
            ) : !revision ? (
              <span role="alert">{c.conflict}</span>
            ) : (
              <>
                {text.trim() && !insufficient && (
                  <div id={id + "-hint"} aria-live="polite">
                    {range && range.end - range.start > 1500 ? (
                      c.length
                    ) : selected.trim() ? (
                      <blockquote>{selected}</blockquote>
                    ) : (
                      c.select
                    )}
                  </div>
                )}
                {selected.trim() && !insufficient && (
                  <label>
                    {c.locator}
                    {Array.from(locator).length > 160 && " · " + Array.from(locator).length + "/160"}
                    <input
                      value={locator}
                      required
                      disabled={locked}
                      onChange={(e) => setLocator(e.target.value)}
                      aria-invalid={Array.from(locator).length > 160}
                    />
                  </label>
                )}
                <label>
                  {!text.trim() ? c.finding : abstractOnly ? c.abstractVerdict : c.verdict}
                  <select
                    required
                    value={verdict}
                    disabled={locked}
                    onChange={(e) => setVerdict(e.target.value as typeof verdict)}
                  >
                    <option value="">{c.choose}</option>
                    {outcomes.map((v) => (
                      <option key={v} value={v} disabled={v !== "insufficient" && !text.trim()}>
                        {c[v]}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  {c.why} · {whyLength}/600
                  <textarea
                    required
                    rows={2}
                    value={rationale}
                    disabled={locked}
                    aria-invalid={whyLength > 600}
                    onChange={(e) => setRationale(e.target.value)}
                  />
                </label>
                <div className="claim-review-actions">
                  <button type="button" className="button small" disabled={!valid} onClick={save}>
                    {status === "saving" ? c.saving : c.save}
                  </button>
                  {!changed && status && status !== "saving" && (
                    <span role={status === "saved" ? "status" : "alert"}>{c[status]}</span>
                  )}
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
