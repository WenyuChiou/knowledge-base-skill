import { useEffect, useId, useRef, useState } from "react";
import { api, safeSourceUrl, segment } from "./api";
import { ErrorMessage } from "./components";
import type { Translate } from "./i18n";
import type { SearchResult } from "./types";

export interface ParsedBibtexSource {
  kind: "bibtex";
  title: string;
  authors: string;
  year: string;
  venue: string;
  doi: string;
  locator: string;
  abstract: string;
}

export interface ParsedDoiQuickPaste {
  kind: "doi";
  doi: string;
  locator: string;
}

export type QuickPasteResult = ParsedBibtexSource | ParsedDoiQuickPaste;
export type QuickPasteWarningCode = "multi_entry" | "unclosed";

export interface QuickPasteInspection {
  result: QuickPasteResult | null;
  warnings: QuickPasteWarningCode[];
}

export interface SourceEntryPayload {
  title: string;
  locator: string;
  identity_status?: "unverified";
  doi?: string;
  year?: string;
  authors?: string[];
  venue?: string;
  category?: string;
  reading_scope?: string;
  tags?: string[];
  relevance?: string;
  abstract?: string;
  summary?: string;
}

const COMBINING_ACCENTS: Record<string, string> = {
  '"': "\u0308",
  "'": "\u0301",
  "`": "\u0300",
  "^": "\u0302",
  "~": "\u0303",
  "=": "\u0304",
  ".": "\u0307",
  u: "\u0306",
  v: "\u030c",
  c: "\u0327",
  H: "\u030b",
  r: "\u030a",
  k: "\u0328",
  d: "\u0323",
  b: "\u0331",
};

const NAMED_LATEX_CHARS: Record<string, string> = {
  ss: "ß",
  ae: "æ",
  AE: "Æ",
  oe: "œ",
  OE: "Œ",
  o: "ø",
  O: "Ø",
  aa: "å",
  AA: "Å",
  l: "ł",
  L: "Ł",
  i: "ı",
  j: "ȷ",
  dh: "ð",
  DH: "Ð",
  th: "þ",
  TH: "Þ",
  ng: "ŋ",
  NG: "Ŋ",
};

function decodeLatexAccents(raw: string): string {
  let out = raw
    .replace(/\\textendash(?:\{\}|\b)/g, "–")
    .replace(/\\textemdash(?:\{\}|\b)/g, "—")
    .replace(/\\textbackslash(?:\{\}|\b)/g, "\\")
    .replace(/\\textasciitilde(?:\{\}|\b)/g, "~")
    .replace(/\\textasciicircum(?:\{\}|\b)/g, "^")
    .replace(/\\([{}$&#_%])/g, "$1")
    .replace(/---/g, "—")
    .replace(/--/g, "–");

  // Named Latin glyphs like {\ss}, \ss{}, {\o}, \ae
  out = out.replace(
    /\\(ss|AE|ae|OE|oe|AA|aa|DH|dh|TH|th|NG|ng|O|o|L|l|i|j)(?:\{\}|\s+|(?=[\\{}.,;:!?)\]\s]|$))/g,
    (_, cmd: string) => NAMED_LATEX_CHARS[cmd] ?? cmd,
  );

  // Symbol accent commands: \"o, \"{o}, \"{\i}, \'e, \`a, \^o, \~n, \=a, \.z
  out = out.replace(
    /\\(["'`^~=.])\s*(?:\{\s*([A-Za-zıȷ])\s*\}|([A-Za-zıȷ]))/g,
    (_, cmd: string, braced: string | undefined, bare: string | undefined) => {
      const base = (braced ?? bare ?? "") === "ı" ? "i" : (braced ?? bare ?? "") === "ȷ" ? "j" : (braced ?? bare ?? "");
      const mark = COMBINING_ACCENTS[cmd];
      return mark && base ? (base + mark).normalize("NFC") : base;
    },
  );

  // Letter accent commands: \c{c}, \c c, \v{c}, \u{g}, \H{o}, \r{a}, \k{a}, \d{s}, \b{b}
  out = out.replace(
    /\\([uvcHrkdb])(?:\s*\{\s*([A-Za-zıȷ])\s*\}|\s+([A-Za-zıȷ]))/g,
    (_, cmd: string, braced: string | undefined, bare: string | undefined) => {
      const rawBase = braced ?? bare ?? "";
      const base = rawBase === "ı" ? "i" : rawBase === "ȷ" ? "j" : rawBase;
      const mark = COMBINING_ACCENTS[cmd];
      return mark && base ? (base + mark).normalize("NFC") : base;
    },
  );

  return out;
}

export function cleanBibtexValue(raw: string): string {
  return decodeLatexAccents(raw)
    .replace(/[{}]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function cleanBibtexIdentifier(raw: string): string {
  return raw
    .replace(/\\([{}"'])/g, "$1")
    .replace(/[{}]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function splitBibtexAuthors(rawAuthors: string): string {
  const parts: string[] = [];
  let braceDepth = 0;
  let start = 0;
  for (let i = 0; i < rawAuthors.length; i++) {
    const ch = rawAuthors[i];
    if (ch === "\\" && i + 1 < rawAuthors.length) {
      i++;
      continue;
    }
    if (ch === "{") {
      braceDepth++;
      continue;
    }
    if (ch === "}") {
      braceDepth = Math.max(0, braceDepth - 1);
      continue;
    }
    if (braceDepth === 0 && /\s/.test(ch)) {
      const rest = rawAuthors.slice(i);
      const match = rest.match(/^\s+and\s+/i);
      if (match) {
        const segmentText = cleanBibtexValue(rawAuthors.slice(start, i));
        if (segmentText) parts.push(segmentText);
        i += match[0].length - 1;
        start = i + 1;
      }
    }
  }
  const tail = cleanBibtexValue(rawAuthors.slice(start));
  if (tail) parts.push(tail);
  return parts.join("; ");
}

function countChar(text: string, ch: string): number {
  let count = 0;
  for (let i = 0; i < text.length; i++) {
    if (text[i] === ch) count++;
  }
  return count;
}

function unwrapOuterPair(text: string, open: string, close: string): string {
  if (!text.startsWith(open) || !text.endsWith(close)) return text;
  let depth = 0;
  for (let i = 0; i < text.length; i++) {
    if (text[i] === open) depth++;
    else if (text[i] === close) depth--;
    if (depth === 0) {
      return i === text.length - 1 ? text.slice(1, -1).trim() : text;
    }
  }
  return text;
}

export function normalizeBareDoi(raw: string): string {
  let doi = raw.trim().replace(/[.,;]+$/, "").trim();
  while (
    (doi.startsWith("(") && doi.endsWith(")")) ||
    (doi.startsWith("[") && doi.endsWith("]"))
  ) {
    const next =
      doi.startsWith("(") ? unwrapOuterPair(doi, "(", ")") : unwrapOuterPair(doi, "[", "]");
    if (next === doi) break;
    doi = next;
  }
  doi = doi
    .replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, "")
    .replace(/^doi:\s*/i, "")
    .trim();
  while (doi) {
    const trimmed = doi.replace(/[.,;]+$/, "").trimEnd();
    if (trimmed !== doi) {
      doi = trimmed;
      continue;
    }
    if (doi.endsWith(")") && countChar(doi, ")") > countChar(doi, "(")) {
      doi = doi.slice(0, -1).trimEnd();
      continue;
    }
    if (doi.endsWith("]") && countChar(doi, "]") > countChar(doi, "[")) {
      doi = doi.slice(0, -1).trimEnd();
      continue;
    }
    break;
  }
  return doi;
}

export function inspectQuickPasteInput(rawInput: string): QuickPasteInspection {
  const input = rawInput.trim();
  if (!input) return { result: null, warnings: [] };

  const bibMatch = input.match(/^@([a-zA-Z]+)\s*([{(])/);
  if (bibMatch) {
    const openChar = bibMatch[2];
    const closeChar = openChar === "{" ? "}" : ")";
    const startIdx = bibMatch[0].length;
    const fields: Record<string, string> = {};
    const warnings: QuickPasteWarningCode[] = [];
    let unclosed = false;
    let i = startIdx;
    let depth = 0;
    while (i < input.length) {
      const ch = input[i];
      if (ch === "{") depth++;
      else if (ch === "}") depth = Math.max(0, depth - 1);
      else if (ch === "," && depth === 0) {
        i++;
        break;
      } else if (ch === closeChar && depth === 0) {
        break;
      }
      i++;
    }

    while (i < input.length) {
      while (i < input.length && /[\s,]/.test(input[i])) i++;
      if (i >= input.length) {
        unclosed = true;
        break;
      }
      if (input[i] === closeChar) break;

      const nameStart = i;
      while (i < input.length && /[a-zA-Z0-9_-]/.test(input[i])) i++;
      const fieldName = input.slice(nameStart, i).toLowerCase();
      while (i < input.length && /\s/.test(input[i])) i++;
      if (!fieldName || input[i] !== "=") {
        while (i < input.length && input[i] !== "," && input[i] !== closeChar) i++;
        continue;
      }
      i++;
      while (i < input.length && /\s/.test(input[i])) i++;

      let value = "";
      if (input[i] === "{") {
        const valStart = i + 1;
        i++;
        let braceDepth = 1;
        while (i < input.length && braceDepth > 0) {
          if (input[i] === "\\" && i + 1 < input.length) {
            i += 2;
            continue;
          }
          if (input[i] === "{") braceDepth++;
          else if (input[i] === "}") braceDepth--;
          i++;
        }
        if (braceDepth > 0) unclosed = true;
        value = input.slice(valStart, braceDepth === 0 ? i - 1 : i);
      } else if (input[i] === '"') {
        i++;
        const valStart = i;
        let braceDepth = 0;
        let closedQuote = false;
        while (i < input.length) {
          if (input[i] === "\\" && i + 1 < input.length) {
            i += 2;
            continue;
          }
          if (input[i] === "{") braceDepth++;
          else if (input[i] === "}") braceDepth = Math.max(0, braceDepth - 1);
          else if (input[i] === '"' && braceDepth === 0) {
            closedQuote = true;
            break;
          }
          i++;
        }
        if (!closedQuote) unclosed = true;
        value = input.slice(valStart, i);
        if (input[i] === '"') i++;
      } else {
        const valStart = i;
        while (i < input.length && input[i] !== "," && input[i] !== closeChar) i++;
        value = input.slice(valStart, i);
      }

      if (fieldName) {
        fields[fieldName] = value.trim();
      }
      while (i < input.length && input[i] !== "," && input[i] !== closeChar) i++;
      if (input[i] === ",") i++;
    }

    if (i >= input.length || input[i] !== closeChar) {
      unclosed = true;
    } else {
      const trailing = input.slice(i + 1).trim();
      if (/(?:^|[\r\n])\s*@[a-zA-Z]+\s*[{(]/.test(trailing)) {
        warnings.push("multi_entry");
      }
    }
    if (unclosed) {
      warnings.push("unclosed");
    }

    const doi = fields.doi ? normalizeBareDoi(cleanBibtexIdentifier(fields.doi)) : "";
    const rawUrl = fields.url ? cleanBibtexIdentifier(fields.url) : "";
    const url = rawUrl && safeSourceUrl(rawUrl) ? rawUrl : "";
    const authors = fields.author ? splitBibtexAuthors(fields.author) : "";
    const yearMatch = (fields.year ?? "").match(/\b(\d{4})\b/);
    return {
      result: {
        kind: "bibtex",
        title: fields.title ? cleanBibtexValue(fields.title) : "",
        authors,
        year: yearMatch ? yearMatch[1] : "",
        venue: cleanBibtexValue(fields.journal || fields.booktitle || fields.publisher || ""),
        doi,
        locator: url || (doi ? `https://doi.org/${doi}` : ""),
        abstract: fields.abstract ? cleanBibtexValue(fields.abstract) : "",
      },
      warnings,
    };
  }

  const candidateDoi = normalizeBareDoi(input);
  if (/^10\.\d{4,9}\/\S+$/.test(candidateDoi)) {
    return {
      result: {
        kind: "doi",
        doi: candidateDoi,
        locator: `https://doi.org/${candidateDoi}`,
      },
      warnings: [],
    };
  }

  return { result: null, warnings: [] };
}

export function parseQuickPasteInput(rawInput: string): QuickPasteResult | null {
  return inspectQuickPasteInput(rawInput).result;
}

export function parseSourceAuthorsInput(raw: string): string[] {
  const trimmed = raw.trim();
  if (!trimmed) return [];
  if (/[;；\n]/.test(trimmed)) {
    return trimmed
      .split(/[;；\n]+/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  const parts = trimmed
    .split(/[,，]+/)
    .map((item) => item.trim())
    .filter(Boolean);
  // Preserve single "Family, Given" / "van der Waals, J. D." authors while splitting "First Last, First Last".
  if (parts.length === 2) {
    const [left, right] = parts;
    const rightTokens = right.split(/[\s-]+/).filter(Boolean);
    const isInitials =
      rightTokens.length > 0 &&
      rightTokens.every((tok) => /^[A-Za-zÀ-ÖØ-öø-ÿ](?:\.[A-Za-zÀ-ÖØ-öø-ÿ])*\.?$/.test(tok) && tok.replace(/\./g, "").length <= 2 && (tok.includes(".") || tok.length === 1));
    if (!/\s/.test(left) || isInitials) {
      return [trimmed];
    }
  }
  return parts;
}

export function parseSourceTagsInput(raw: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of raw.split(/[,，;；\n]+/)) {
    const cleaned = part.trim().replace(/^#+/, "").trim();
    if (!cleaned) continue;
    const key = cleaned.toLocaleLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      out.push(cleaned);
    }
  }
  return out;
}

export function normalizeReadingScopeOption(raw: unknown): string {
  if (typeof raw !== "string") return "";
  const key = raw.trim().toLowerCase();
  if (key === "full-text" || key === "fulltext") return "full-text";
  if (key === "abstract" || key === "abstract-only" || key === "abstract_only") return "abstract";
  if (key === "metadata" || key === "metadata-only" || key === "metadata_only") return "metadata";
  return "";
}

type PendingNotesDecision = {
  parsed: QuickPasteResult;
  warnings: QuickPasteWarningCode[];
};

export function SourceEntryForm({
  projectId,
  categories = [],
  t,
  onSubmitSource,
  onCancel,
  autoFocusQuickPaste = false,
  resetOnSave = true,
  showSavedNote = false,
  idPrefix,
  className = "record-form",
  defaultScope = "",
}: {
  projectId?: string;
  categories?: string[];
  t: Translate;
  onSubmitSource: (payload: SourceEntryPayload) => Promise<void>;
  onCancel?: () => void;
  autoFocusQuickPaste?: boolean;
  resetOnSave?: boolean;
  showSavedNote?: boolean;
  idPrefix?: string;
  className?: string;
  defaultScope?: string;
}) {
  const autoId = useId();
  const baseId = idPrefix || autoId;
  const quickPasteRef = useRef<HTMLTextAreaElement>(null);

  const [quickPaste, setQuickPaste] = useState("");
  const [quickPasteNote, setQuickPasteNote] = useState<{
    tone: "neutral" | "warn" | "error";
    text: string;
  } | null>(null);
  const [pendingNotesDecision, setPendingNotesDecision] =
    useState<PendingNotesDecision | null>(null);
  const [lookupBusy, setLookupBusy] = useState(false);

  const [title, setTitle] = useState("");
  const [locator, setLocator] = useState("");
  const [doi, setDoi] = useState("");
  const [readingScope, setReadingScope] = useState(defaultScope);
  const [category, setCategory] = useState("");
  const [tags, setTags] = useState("");
  const [year, setYear] = useState("");
  const [authors, setAuthors] = useState("");
  const [venue, setVenue] = useState("");
  const [relevance, setRelevance] = useState("");
  const [abstractText, setAbstractText] = useState("");
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [savedNote, setSavedNote] = useState(false);

  useEffect(() => {
    if (autoFocusQuickPaste) {
      quickPasteRef.current?.focus();
    }
  }, [autoFocusQuickPaste]);

  function isDifferentPaper(parsed: QuickPasteResult): boolean {
    const curDoi = normalizeBareDoi(doi).toLowerCase();
    const curTitle = title.trim().toLowerCase();
    if (!curDoi && !curTitle) return false;
    const nextDoi = normalizeBareDoi(parsed.doi).toLowerCase();
    if (curDoi && nextDoi) return curDoi !== nextDoi;
    if (parsed.kind === "bibtex") {
      const nextTitle = parsed.title.trim().toLowerCase();
      if (curTitle && nextTitle) return curTitle !== nextTitle;
    }
    return Boolean(curDoi || curTitle);
  }

  function formatWarnings(warnings: QuickPasteWarningCode[]): string {
    return warnings
      .map((code) =>
        code === "multi_entry"
          ? t("quickPasteWarnMultiEntry")
          : t("quickPasteWarnUnclosed"),
      )
      .join(" ");
  }

  async function executeQuickPaste(
    parsed: QuickPasteResult,
    warnings: QuickPasteWarningCode[],
    clearResearcherNotes: boolean,
  ) {
    setPendingNotesDecision(null);
    if (clearResearcherNotes) {
      setSummary("");
      setRelevance("");
    }
    const warningMsg = warnings.length > 0 ? formatWarnings(warnings) : "";
    if (parsed.kind === "bibtex") {
      setTitle(parsed.title);
      setLocator(parsed.locator);
      setDoi(parsed.doi);
      setYear(parsed.year);
      setAuthors(parsed.authors);
      setVenue(parsed.venue);
      setAbstractText(parsed.abstract);
      setReadingScope(parsed.abstract ? "abstract" : "metadata");
      if (warningMsg) {
        setQuickPasteNote({ tone: "warn", text: warningMsg });
      }
      return;
    }

    setTitle("");
    setDoi(parsed.doi);
    setLocator(parsed.locator);
    setAuthors("");
    setYear("");
    setVenue("");
    setAbstractText("");
    setReadingScope("metadata");
    if (!projectId) {
      setQuickPasteNote({ tone: "neutral", text: t("quickPasteLookupEmpty") });
      return;
    }
    setLookupBusy(true);
    try {
      const value = await api<{
        ok: true;
        found?: boolean;
        result?: SearchResult | null;
        paper?: SearchResult | null;
        results?: SearchResult[];
      }>(`/projects/${segment(projectId)}/lookup-doi`, {
        doi: parsed.doi,
      });
      const normDoi = parsed.doi.toLowerCase();
      const candidates = [
        ...(value.result ? [value.result] : []),
        ...(value.paper ? [value.paper] : []),
        ...(Array.isArray(value.results) ? value.results : []),
      ];
      const match = candidates.find(
        (item) => normalizeBareDoi(item.doi ?? "").toLowerCase() === normDoi,
      );
      if (!match) {
        setQuickPasteNote({ tone: "neutral", text: t("quickPasteLookupEmpty") });
        return;
      }
      setTitle(match.title || "");
      setLocator(match.locator || parsed.locator);
      setDoi(match.doi ? normalizeBareDoi(match.doi) : parsed.doi);
      setAuthors(
        Array.isArray(match.authors) && match.authors.length > 0
          ? match.authors.join("; ")
          : "",
      );
      setYear(
        match.year !== undefined && match.year !== null && String(match.year).trim()
          ? String(match.year).trim()
          : "",
      );
      setVenue((match.venue ?? match.journal ?? "").trim());
      const abs = typeof match.abstract === "string" ? match.abstract.trim() : "";
      setAbstractText(abs);
      const normScope = normalizeReadingScopeOption(match.reading_scope);
      setReadingScope(abs ? normScope || "abstract" : normScope || "metadata");
    } catch (failure) {
      setQuickPasteNote({
        tone: "error",
        text: failure instanceof Error ? failure.message : String(failure),
      });
    } finally {
      setLookupBusy(false);
    }
  }

  async function handleQuickPasteApply() {
    const { result: parsed, warnings } = inspectQuickPasteInput(quickPaste);
    setQuickPasteNote(null);
    setPendingNotesDecision(null);
    if (!parsed) {
      setQuickPasteNote({ tone: "error", text: t("quickPasteInvalid") });
      return;
    }
    const hasUnsavedNotes = Boolean(summary.trim() || relevance.trim());
    if (hasUnsavedNotes && isDifferentPaper(parsed)) {
      setPendingNotesDecision({ parsed, warnings });
      return;
    }
    await executeQuickPaste(parsed, warnings, false);
  }

  return (
    <form
      className={className}
      aria-busy={busy || lookupBusy}
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy || lookupBusy) return;
        setBusy(true);
        setError(null);
        setSavedNote(false);
        try {
          const payload: SourceEntryPayload = {
            title: title.trim(),
            locator: locator.trim(),
            identity_status: "unverified",
          };
          if (doi.trim()) payload.doi = doi.trim();
          if (category.trim()) payload.category = category.trim();
          const parsedTags = parseSourceTagsInput(tags);
          if (parsedTags.length) payload.tags = parsedTags;
          if (year.trim()) payload.year = year.trim();
          const parsedAuthors = parseSourceAuthorsInput(authors);
          if (parsedAuthors.length) payload.authors = parsedAuthors;
          if (venue.trim()) payload.venue = venue.trim();
          if (relevance.trim()) payload.relevance = relevance.trim();
          if (abstractText.trim()) payload.abstract = abstractText.trim();
          if (summary.trim()) payload.summary = summary.trim();
          if (readingScope.trim()) payload.reading_scope = readingScope.trim();
          await onSubmitSource(payload);
          if (resetOnSave) {
            setQuickPaste("");
            setQuickPasteNote(null);
            setPendingNotesDecision(null);
            setTitle("");
            setLocator("");
            setDoi("");
            setReadingScope(defaultScope);
            setCategory("");
            setTags("");
            setYear("");
            setAuthors("");
            setVenue("");
            setRelevance("");
            setAbstractText("");
            setSummary("");
          }
          if (showSavedNote) {
            setSavedNote(true);
          }
        } catch (failure) {
          setError(failure);
        } finally {
          setBusy(false);
        }
      }}
    >
      <div className="quick-paste-box">
        <div className="field field-wide">
          <label htmlFor={`${baseId}-quick-paste`}>{t("quickPasteLabel")}</label>
          <textarea
            ref={quickPasteRef}
            id={`${baseId}-quick-paste`}
            rows={2}
            value={quickPaste}
            placeholder={t("quickPastePlaceholder")}
            disabled={busy || lookupBusy}
            onChange={(e) => {
              setQuickPaste(e.target.value);
              setPendingNotesDecision(null);
            }}
          />
        </div>
        <div className="button-row">
          <button
            type="button"
            className="button secondary small"
            disabled={busy || lookupBusy || !quickPaste.trim()}
            onClick={() => void handleQuickPasteApply()}
          >
            {lookupBusy ? t("quickPasteLookingUp") : t("quickPasteApply")}
          </button>
        </div>
        {pendingNotesDecision && (
          <div className="notice" role="status">
            <p className="small">{t("quickPasteNotesProtected")}</p>
            <div className="button-row">
              <button
                type="button"
                className="button secondary small"
                onClick={() =>
                  void executeQuickPaste(
                    pendingNotesDecision.parsed,
                    pendingNotesDecision.warnings,
                    false,
                  )
                }
              >
                {t("quickPasteKeepNotes")}
              </button>
              <button
                type="button"
                className="button secondary small"
                onClick={() =>
                  void executeQuickPaste(
                    pendingNotesDecision.parsed,
                    pendingNotesDecision.warnings,
                    true,
                  )
                }
              >
                {t("quickPasteClearNotes")}
              </button>
              <button
                type="button"
                className="button text-button small"
                onClick={() => setPendingNotesDecision(null)}
              >
                {t("cancel")}
              </button>
            </div>
          </div>
        )}
        {quickPasteNote && (
          <p
            role={quickPasteNote.tone === "error" ? "alert" : "status"}
            className={
              quickPasteNote.tone === "error"
                ? "small bad-text"
                : quickPasteNote.tone === "warn"
                  ? "small warn-text"
                  : "small muted"
            }
          >
            {quickPasteNote.text}
          </p>
        )}
      </div>
      <fieldset disabled={busy || lookupBusy}>
        <div className="form-grid">
          <div className="field">
            <label htmlFor={`${baseId}-title`}>
              {t("title")} <span aria-hidden="true" className="required-dot"> ·</span>
            </label>
            <input
              id={`${baseId}-title`}
              name="title"
              required
              maxLength={2000}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={`${baseId}-locator`}>
              {t("locator")} <span aria-hidden="true" className="required-dot"> ·</span>
            </label>
            <input
              id={`${baseId}-locator`}
              name="locator"
              required
              maxLength={2000}
              value={locator}
              placeholder="https://doi.org/..."
              onChange={(e) => setLocator(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={`${baseId}-doi`}>{t("doi")}</label>
            <input
              id={`${baseId}-doi`}
              name="doi"
              maxLength={2000}
              value={doi}
              placeholder="10.1000/..."
              onChange={(e) => setDoi(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={`${baseId}-scope`}>{t("catalogDeclareScope")}</label>
            <select
              id={`${baseId}-scope`}
              name="reading_scope"
              value={readingScope}
              onChange={(e) => setReadingScope(e.target.value)}
            >
              <option value="">{t("catalogUnknownScope")}</option>
              <option value="full-text">{t("catalogFullTextDeclared")}</option>
              <option value="abstract">{t("catalogAbstractOnly")}</option>
              <option value="metadata">{t("catalogMetadataOnly")}</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor={`${baseId}-category`}>{t("catalogCategory")}</label>
            <input
              id={`${baseId}-category`}
              name="category"
              list={categories.length ? `${baseId}-cat-list` : undefined}
              maxLength={2000}
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            />
            {categories.length > 0 && (
              <datalist id={`${baseId}-cat-list`}>
                {categories.map((c) => (
                  <option key={c} value={c} />
                ))}
              </datalist>
            )}
            <small>{t("catalogMetaCategoryHint")}</small>
          </div>
          <div className="field">
            <label htmlFor={`${baseId}-tags`}>{t("catalogMetaTags")}</label>
            <input
              id={`${baseId}-tags`}
              name="tags"
              maxLength={2000}
              value={tags}
              placeholder="multi-agent, method:abm"
              onChange={(e) => setTags(e.target.value)}
            />
            <small>{t("catalogMetaTagsHint")}</small>
          </div>
          <div className="field">
            <label htmlFor={`${baseId}-year`}>{t("catalogYear")}</label>
            <input
              id={`${baseId}-year`}
              name="year"
              pattern="[0-9]{4}"
              maxLength={2000}
              placeholder="2024"
              value={year}
              onChange={(e) => setYear(e.target.value)}
            />
            <small>{t("catalogMetaYearHint")}</small>
          </div>
          <div className="field">
            <label htmlFor={`${baseId}-authors`}>{t("catalogMetaAuthors")}</label>
            <input
              id={`${baseId}-authors`}
              name="authors"
              maxLength={2000}
              placeholder="Park, Joon Sung; Bernstein, M."
              value={authors}
              onChange={(e) => setAuthors(e.target.value)}
            />
            <small>{t("catalogMetaAuthorsHint")}</small>
          </div>
          <div className="field">
            <label htmlFor={`${baseId}-venue`}>{t("catalogMetaVenue")}</label>
            <input
              id={`${baseId}-venue`}
              name="venue"
              maxLength={2000}
              value={venue}
              onChange={(e) => setVenue(e.target.value)}
            />
          </div>
          <div className="field field-wide">
            <label htmlFor={`${baseId}-relevance`}>{t("catalogRelevance")}</label>
            <textarea
              id={`${baseId}-relevance`}
              name="relevance"
              rows={2}
              maxLength={40000}
              value={relevance}
              onChange={(e) => setRelevance(e.target.value)}
            />
          </div>
          <div className="field field-wide">
            <label htmlFor={`${baseId}-abstract`}>{t("librarySavedAbstract")}</label>
            <textarea
              id={`${baseId}-abstract`}
              name="abstract"
              rows={3}
              maxLength={40000}
              value={abstractText}
              onChange={(e) => setAbstractText(e.target.value)}
            />
          </div>
          <div className="field field-wide">
            <label htmlFor={`${baseId}-summary`}>{t("catalogMetaSummary")}</label>
            <textarea
              id={`${baseId}-summary`}
              name="summary"
              rows={3}
              maxLength={40000}
              value={summary}
              onChange={(e) => setSummary(e.target.value)}
            />
          </div>
        </div>
        <div className="catalog-curation-actions" style={{ marginTop: "10px" }}>
          <button className="button primary" type="submit">
            {busy ? t("saving") : t("addSource")}
          </button>
          {onCancel && (
            <button
              type="button"
              className="button secondary small"
              disabled={busy}
              onClick={onCancel}
            >
              {t("cancel")}
            </button>
          )}
        </div>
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
