import {
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEventHandler,
} from "react";
import { originalRange } from "./AbstractDraft";
import { pickLocale } from "./i18n";
import type { Locale } from "./types";
import "./QuoteFinder.css";

const copy = {
  en: {
    find: "Find exact quote",
    input: "Quote to find",
    hint: "Paste the exact wording without outer quotation marks. Check the context before deciding whether it supports the claim.",
    absent:
      "No exact match in this saved text. Check the spelling and spacing.",
    abstractAbsent:
      "No exact match in this saved abstract. Check the full text before drawing conclusions.",
    one: "One match",
    many: "Multiple matches. Compare the context.",
    previous: "Previous match",
    next: "Next match",
    use: "Use this passage",
    long: "Choose a shorter quote for review (up to 1,500 characters).",
  },
  "zh-TW": {
    find: "尋找逐字引文",
    input: "要尋找的引文",
    hint: "貼上原句，略去外層引號。請閱讀前後文，再判斷是否支持主張。",
    absent: "這份已儲存的原文沒有完全相符的文字。請核對用字與空格。",
    abstractAbsent: "這份已儲存的摘要沒有完全相符的文字。請查閱全文再判斷。",
    one: "找到一處相符文字",
    many: "找到多處相符文字。請比較前後文。",
    previous: "上一處",
    next: "下一處",
    use: "使用這段原文",
    long: "請縮短要判讀的引文，最多 1,500 個字元。",
  },
  "zh-CN": {
    find: "查找逐字引文",
    input: "要查找的引文",
    hint: "粘贴原句，省略外层引号。请阅读上下文，再判断是否支持论点。",
    absent: "这份已保存的原文没有完全匹配的文字。请核对用字和空格。",
    abstractAbsent: "这份已保存的摘要没有完全匹配的文字。请查阅全文再判断。",
    one: "找到一处匹配文字",
    many: "找到多处匹配文字。请比较上下文。",
    previous: "上一处",
    next: "下一处",
    use: "使用这段原文",
    long: "请缩短要核对的引文，最多 1,500 个字符。",
  },
};

type Props = {
  text: string;
  label: string;
  locale: Locale;
  abstractOnly: boolean;
  hint?: string;
  canUse: boolean;
  onSelect: (area: HTMLTextAreaElement) => void;
  onKeyDown: KeyboardEventHandler<HTMLTextAreaElement>;
};

// Each displayed character can hide one CR in a CRLF. Only long multiline
// matches need a raw offset lookup before the reader chooses a passage.
function withinLimit(text: string, start: number, query: string) {
  if (query.length <= 750) return true;
  if (query.length > 3000) return false;
  const length = Array.from(query).length;
  if (length > 1500) return false;
  if (!query.includes("\n")) return true;
  const range = originalRange(text, start, start + query.length);
  return !!range && range.end - range.start <= 1500;
}

// Focus and setSelectionRange do not scroll a read-only field in Chromium.
// Measure the wrapped prefix using the same field styles, only on selection.
function revealMatch(area: HTMLTextAreaElement, start: number) {
  if (!area.parentElement || area.scrollHeight <= area.clientHeight) return;
  const measure = area.cloneNode(false) as HTMLTextAreaElement;
  measure.setAttribute("aria-hidden", "true");
  Object.assign(measure.style, {
    position: "absolute",
    visibility: "hidden",
    boxSizing: "border-box",
    width: area.offsetWidth + "px",
    height: "1px",
    minHeight: "0",
    overflowY: "scroll",
  });
  measure.value = area.value.slice(0, start) + " ";
  area.parentElement.append(measure);
  area.scrollTop = Math.max(0, measure.scrollHeight - area.clientHeight / 2);
  measure.remove();
}

export function QuoteFinder({
  text,
  label,
  locale,
  abstractOnly,
  hint,
  canUse,
  onSelect,
  onKeyDown,
}: Props) {
  const c = pickLocale(locale, copy);
  const id = useId();
  const reader = useRef<HTMLTextAreaElement>(null);
  const details = useRef<HTMLDetailsElement>(null);
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const searching = !!query.trim();
  // Match the textarea's line endings and UTF-16 indices, preserving all other
  // characters. Never normalize case, punctuation, spaces or Unicode forms.
  const displayed = useMemo(
    () => (searching ? text.replace(/\r\n?/g, "\n") : ""),
    [searching, text],
  );
  const start = searching ? displayed.indexOf(query, offset) : -1;
  const end = start + query.length;
  // Look one occurrence in each direction, including overlapping matches.
  const previous = start > 0 ? displayed.lastIndexOf(query, start - 1) : -1;
  const next = start >= 0 ? displayed.indexOf(query, start + 1) : -1;
  const multiple = previous >= 0 || next >= 0;
  const fits = start >= 0 && withinLimit(text, start, query);
  const highlight = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    // Scroll only the preview. scrollIntoView would move the page while typing.
    const mark = highlight.current;
    if (!mark?.parentElement) return;
    const hit = mark.getBoundingClientRect();
    const box = mark.parentElement.getBoundingClientRect();
    mark.parentElement.scrollTop += hit.top - box.top - Math.max(0, (box.height - hit.height) / 2);
  }, [start, end]);
  // Bound the preview without cutting surrogate pairs at its outer edges.
  const before =
    start > 0
      ? Array.from(displayed.slice(Math.max(0, start - 200), start))
          .slice(-96)
          .join("")
      : "";
  const after =
    start >= 0
      ? Array.from(displayed.slice(end, end + 200))
          .slice(0, 96)
          .join("")
      : "";

  function changeQuery(value: string) {
    setQuery(value);
    setOffset(0);
  }

  function selectMatch() {
    const area = reader.current;
    if (!area || !canUse || !fits || area.value !== displayed) return;
    if (details.current) details.current.open = false;
    area.focus();
    area.setSelectionRange(start, end);
    revealMatch(area, start);
    onSelect(area);
  }

  return (
    <>
      <label>
        {label}
        <textarea
          ref={reader}
          readOnly
          rows={5}
          value={text}
          aria-describedby={hint}
          onSelect={(event) => onSelect(event.currentTarget)}
          onKeyDown={onKeyDown}
        />
      </label>
      <details
        ref={details}
        className="quote-finder"
        onToggle={(event) => {
          if (!event.currentTarget.open) changeQuery("");
        }}
      >
        <summary>{c.find}</summary>
        <label>
          {c.input}
          <textarea
            rows={2}
            autoComplete="off"
            spellCheck={false}
            autoCapitalize="off"
            aria-describedby={id}
            value={query}
            onChange={(event) => changeQuery(event.target.value)}
          />
        </label>
        <span id={id}>{c.hint}</span>
        <div role="status" aria-atomic="true">
          {searching &&
            (start < 0
              ? abstractOnly
                ? c.abstractAbsent
                : c.absent
              : multiple
                ? c.many
                : c.one)}
        </div>
        {start >= 0 && (
          <>
            <blockquote aria-live="polite">
              {before.length < start && "…"}
              {before}
              <mark ref={highlight}>{displayed.slice(start, end)}</mark>
              {after}
              {end + after.length < displayed.length && "…"}
            </blockquote>
            {canUse && !fits && <span>{c.long}</span>}
            <div className="claim-review-actions">
              {multiple && (
                <>
                  <button
                    className="button secondary small"
                    type="button"
                    disabled={previous < 0}
                    onClick={() => setOffset(previous)}
                  >
                    {c.previous}
                  </button>
                  <button
                    className="button secondary small"
                    type="button"
                    disabled={next < 0}
                    onClick={() => setOffset(next)}
                  >
                    {c.next}
                  </button>
                </>
              )}
              {canUse && fits && (
                <button
                  className="button secondary small"
                  type="button"
                  onClick={selectMatch}
                >
                  {c.use}
                </button>
              )}
            </div>
          </>
        )}
      </details>
    </>
  );
}
