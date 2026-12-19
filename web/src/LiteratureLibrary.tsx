import { DoiComparison } from "./DoiComparison";
import { NativeSummaryReader } from "./NativeSummaryReader";
import {
  AgentHandoffModal,
  buildBibtexExport,
  computeDestinationStatuses,
  type HandoffScope,
} from "./AgentHandoffModal";
import {
  classifyLabelTone,
  DestinationBrandChip,
  GitHubLabelText,
} from "./BrandIcons";
import {
  buildCiteKeyMap,
  buildObsidianUri,
  buildRisExport,
  buildShortCiteKeyMap,
  formatApaReference,
  formatInTextCitation,
  formatPandocCite,
  formatShortCiteKey,
  makeCiteKey,
  resolveObsidianVaultName,
  resolveReadingScope,
} from "./citations";
import { type Dispatch, type SetStateAction, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, safeSourceUrl, segment } from "./api";
import { useCompactReadingLayout } from "./readingLayout";
import { MutationForm, ReadText, SourceLink, ErrorMessage } from "./components";
import { SourceEntryForm, type SourceEntryPayload } from "./SourceEntryForm";
import { obsidianStatusLabel, pickLocale, statusLabel, type Translate } from "./i18n";
import type { IntegrationLiveState, Locale, ResearchRecord, Workspace } from "./types";
import { SourceObservations } from "./ObservationHistory";
import type { ObservationTextContext } from "./sourceObservations";
import { ObservationPreview, observationArtifacts, type ObservationReadScope } from "./ObservationPreview";
import { SavedWorkingSummary, WorkingSummaryEditor, workingSummary, type ObservationDraftEntry, type ObservationDraftMap } from "./WorkingSummaryEditor";
import { SynthesisMatrix } from "./SynthesisMatrix";
import {
  buildYearBrickColumns,
  flattenBrickRecords,
  YearCategoryBrickChart,
} from "./YearCategoryBrickChart";

const text = (value: unknown) => typeof value === "string" || typeof value === "number" ? String(value) : "";
export const sourceCategory = (record: ResearchRecord) => text(record.data.category).trim() || text(record.data.sub_category).trim();
const category = sourceCategory;
const strings = (value: unknown) => Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
const savedSummary = (record: ResearchRecord) => [record.data.summary, record.data.abstract]
  .find((value): value is string => typeof value === "string" && Boolean(value.trim())) || "";
// Presence is intentionally separate from the guarded reader's current/stale/
// unavailable result and from human or scientific acceptance.
const registeredNativeSummary = (record: ResearchRecord) => record.kind === "source" &&
  "native_summary_available" in record && record.native_summary_available === true;
const missingSummary = (record: ResearchRecord) => !savedSummary(record) &&
  !workingSummary(record) && !registeredNativeSummary(record);
type Organization =
  | "all"
  | "included"
  | "excluded"
  | "unclassified"
  | "missing-summary"
  | "unscreened"
  | "archived";
type ViewMode = "split" | "table" | "matrix" | "timeline";
type SortKey = "default" | "year-desc" | "year-asc" | "title-asc" | "category-asc";

export interface CategorySummaryGroup {
  key: string;
  isUnclassified: boolean;
  total: number;
  included: number;
  excluded: number;
  awaiting: number;
  withSummary: number;
}

export interface LiteratureSummaryStats {
  total: number;
  categorized: number;
  included: number;
  excluded: number;
  awaiting: number;
  withSummary: number;
  groups: CategorySummaryGroup[];
}

export function latestScreeningMap(screenings: ResearchRecord[]): Map<string, ResearchRecord> {
  const map = new Map<string, ResearchRecord>();
  for (const screening of screenings) {
    if (screening.kind === "screening" && typeof screening.data.source_id === "string") {
      map.set(screening.data.source_id, screening);
    }
  }
  return map;
}

export function screeningDecisionFor(record: ResearchRecord, latest: Map<string, ResearchRecord>): "include" | "exclude" | null {
  const decision = latest.get(record.id)?.data;
  if (decision && (decision.decision === "include" || decision.decision === "exclude") && typeof decision.rationale === "string" && decision.rationale.trim()) {
    return decision.decision;
  }
  return null;
}

export function buildLiteratureSummaryStats(sources: ResearchRecord[], screenings: ResearchRecord[]): LiteratureSummaryStats {
  const latest = latestScreeningMap(screenings);
  const byKey = new Map<string, CategorySummaryGroup>();
  let categorized = 0;
  let included = 0;
  let excluded = 0;
  let awaiting = 0;
  let withSummary = 0;
  for (const record of sources) {
    const cat = sourceCategory(record);
    const key = cat || "__unclassified__";
    const isUnclassified = !cat;
    if (!isUnclassified) categorized++;
    const decision = screeningDecisionFor(record, latest);
    const hasSummary = !missingSummary(record);
    if (decision === "include") included++;
    else if (decision === "exclude") excluded++;
    else if (record.kind === "source") awaiting++;
    if (hasSummary) withSummary++;
    let group = byKey.get(key);
    if (!group) {
      group = { key, isUnclassified, total: 0, included: 0, excluded: 0, awaiting: 0, withSummary: 0 };
      byKey.set(key, group);
    }
    group.total++;
    if (decision === "include") group.included++;
    else if (decision === "exclude") group.excluded++;
    else if (record.kind === "source") group.awaiting++;
    if (hasSummary) group.withSummary++;
  }
  const groups = [...byKey.values()].sort((a, b) => {
    if (a.isUnclassified !== b.isUnclassified) return a.isUnclassified ? 1 : -1;
    if (b.total !== a.total) return b.total - a.total;
    return a.key.localeCompare(b.key);
  });
  return { total: sources.length, categorized, included, excluded, awaiting, withSummary, groups };
}

function escapeMarkdownCell(value: string): string {
  return value.replace(/\r?\n/g, " ").replace(/\|/g, "\\|").trim() || "—";
}

function escapeCsvCell(value: string): string {
  const cleaned = value.replace(/\r?\n/g, " ").trim();
  const safe = /^[=+\-@\t\r]/.test(cleaned) ? `'${cleaned}` : cleaned;
  return `"${safe.replace(/"/g, '""')}"`;
}

function numericYear(value: unknown): number {
  const parsed = Number.parseInt(text(value), 10);
  return Number.isFinite(parsed) ? parsed : -Infinity;
}

function authorNames(value: unknown): string[] {
  if (typeof value === "string") {
    return value.trim() ? [value.trim()] : [];
  }
  if (!Array.isArray(value)) return [];
  return value.map((item) => {
    if (typeof item === "string") return item.trim();
    if (item && typeof item === "object") {
      const obj = item as Record<string, unknown>;
      const direct = text(obj.name).trim();
      if (direct) return direct;
      const family = text(obj.family).trim();
      const given = text(obj.given).trim();
      return [family, given].filter(Boolean).join(", ");
    }
    return "";
  }).filter(Boolean);
}

function formatAuthors(value: unknown): string {
  const names = authorNames(value);
  if (!names.length) return "";
  return names.length > 2 ? `${names[0]} et al.` : names.join(", ");
}

export function categoryName(value: string, t: Translate) {
  if (value === "human") return t("catalogHuman");
  if (value === "human-review") return t("catalogHumanReview");
  if (value === "llm") return t("catalogLlm");
  return value || t("catalogUnclassified");
}

export type ScopeTone = "full" | "abstract" | "metadata" | "unknown";

export function readingScopeTone(record: ResearchRecord): ScopeTone {
  const scope = resolveReadingScope(record.data);
  if (scope === "full-text") return "full";
  if (
    scope === "abstract" ||
    scope === "abstract-only" ||
    scope === "abstract-snippet" ||
    scope === "selected-sections" ||
    scope === "partial-body" ||
    scope === "excerpt"
  )
    return "abstract";
  if (
    scope === "metadata" ||
    scope === "metadata-only" ||
    scope === "note-metadata" ||
    scope === "title-only"
  )
    return "metadata";
  return "unknown";
}

function readingScope(record: ResearchRecord, t: Translate) {
  const scope = resolveReadingScope(record.data);
  if (scope === "abstract-snippet") return t("catalogAbstractSnippet");
  if (scope === "abstract" || scope === "abstract-only") return t("catalogAbstractOnly");
  if (scope === "metadata" || scope === "metadata-only" || scope === "title-only")
    return t("catalogMetadataOnly");
  if (scope === "note-metadata") return t("libraryMetadataOnly");
  if (scope === "full-text") return t("catalogFullTextDeclared");
  if (scope === "selected-sections" || scope === "partial-body" || scope === "excerpt")
    return t("catalogAbstractSnippet");
  return t("catalogUnknownScope");
}

function readingScopeTip(record: ResearchRecord, t: Translate) {
  const tone = readingScopeTone(record);
  if (tone === "full") return t("catalogScopeFullTip");
  if (tone === "abstract") return t("catalogScopeAbstractTip");
  if (tone === "metadata") return t("catalogScopeMetaTip");
  return t("catalogScopeUnknownTip");
}

export function sourceTags(record: ResearchRecord): string[] {
  const seen = new Set<string>();
  const tags: string[] = [];
  for (const raw of [...strings(record.data.tags), ...strings(record.data.labels)]) {
    const cleaned = raw.trim().replace(/^#+/, "").trim();
    if (!cleaned) continue;
    const key = cleaned.toLocaleLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      tags.push(cleaned);
    }
  }
  return tags;
}

function parseTagsInput(value: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of value.split(/[;；,，\n]+/)) {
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

export interface SourceCurationInput {
  category?: string;
  year?: string;
  authors?: string[];
  venue?: string;
  doi?: string;
  relevance?: string;
  summary?: string;
  tags?: string[];
  archived?: boolean;
}

export type QuickAddSourceInput = SourceEntryPayload;

const CURATION_KEYS = ["category", "year", "authors", "venue", "doi", "relevance", "summary", "tags", "archived"] as const;

export function applySourceCurations(
  sources: ResearchRecord[],
  curations?: ResearchRecord[],
): ResearchRecord[] {
  if (!curations?.length) return sources;
  const overlays = new Map<string, Record<string, unknown>>();
  for (const record of curations) {
    if (record.kind !== "source_curation" || typeof record.data.source_id !== "string") continue;
    const current = overlays.get(record.data.source_id) ?? {};
    for (const key of CURATION_KEYS) {
      if (key in record.data) current[key] = record.data[key];
    }
    overlays.set(record.data.source_id, current);
  }
  if (!overlays.size) return sources;
  return sources.map((record) => {
    if (record.kind !== "source") return record;
    const overlay = overlays.get(record.id);
    if (!overlay) return record;
    const nextData: Record<string, unknown> = { ...record.data, ...overlay };
    if ("category" in overlay && !text(overlay.category).trim()) {
      nextData.sub_category = "";
    }
    if ("venue" in overlay && !text(overlay.venue).trim()) {
      nextData.journal = "";
    }
    if ("tags" in overlay) {
      nextData.labels = [];
    }
    return { ...record, data: nextData };
  });
}

function formatAuthorsInput(value: unknown): string {
  const names = authorNames(value);
  return names.some((name) => /[,，]/.test(name)) ? names.join("; ") : names.join(", ");
}

function parseAuthorsInput(value: string): string[] {
  const delimiter = /[;；\n]/.test(value) ? /[;；\n]+/ : /[,，]+/;
  return value
    .split(delimiter)
    .map((item) => item.trim())
    .filter(Boolean);
}

interface CurationDraft {
  category: string;
  year: string;
  authors: string;
  venue: string;
  doi: string;
  tags: string;
  relevance: string;
  summary: string;
  changed: {
    category?: boolean;
    year?: boolean;
    authors?: boolean;
    venue?: boolean;
    doi?: boolean;
    tags?: boolean;
    relevance?: boolean;
    summary?: boolean;
  };
}

function baseCurationDraft(record: ResearchRecord): CurationDraft {
  return {
    category: sourceCategory(record),
    year: text(record.data.year),
    authors: formatAuthorsInput(record.data.authors),
    venue: text(record.data.venue) || text(record.data.journal),
    doi: text(record.data.doi),
    tags: sourceTags(record).join(", "),
    relevance: text(record.data.relevance),
    summary: savedSummary(record),
    changed: {},
  };
}

function isDraftDirty(draft: CurationDraft | undefined): boolean {
  return Boolean(draft && Object.values(draft.changed).some(Boolean));
}

export interface CurationStateEntry {
  draft?: CurationDraft;
  saving?: boolean;
  saved?: boolean;
  error?: unknown;
}

export type CurationStateMap = Record<string, CurationStateEntry>;

function SourceCurationForm({
  draft,
  dirty,
  busy,
  saved,
  error,
  categories,
  t,
  onChange,
  onDiscard,
  onSave,
}: {
  draft: CurationDraft;
  dirty: boolean;
  busy: boolean;
  saved: boolean;
  error: unknown;
  categories: string[];
  t: Translate;
  onChange: (next: CurationDraft) => void;
  onDiscard: () => void;
  onSave: (curation: SourceCurationInput) => Promise<void>;
}) {
  const listId = useId();
  const suggestions = [...new Set(["llm", "human", "human-review", ...categories])];

  return (
    <form
      className="record-form catalog-curation-form"
      aria-busy={busy}
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy) return;
        const payload: SourceCurationInput = {};
        if (draft.changed.category) payload.category = draft.category.trim();
        if (draft.changed.year) payload.year = draft.year.trim();
        if (draft.changed.authors) payload.authors = parseAuthorsInput(draft.authors);
        if (draft.changed.venue) payload.venue = draft.venue.trim();
        if (draft.changed.doi) payload.doi = draft.doi.trim();
        if (draft.changed.tags) payload.tags = parseTagsInput(draft.tags);
        if (draft.changed.relevance) payload.relevance = draft.relevance.trim();
        if (draft.changed.summary) payload.summary = draft.summary.trim();
        if (!Object.keys(payload).length) return;
        await onSave(payload);
      }}
    >
      <fieldset disabled={busy}>
        <div className="form-grid">
          <div className="field">
            <label htmlFor={`${listId}-cat`}>{t("catalogCategory")}</label>
            <input
              id={`${listId}-cat`}
              list={listId}
              value={draft.category}
              onChange={(e) => onChange({ ...draft, category: e.target.value, changed: { ...draft.changed, category: true } })}
              maxLength={120}
            />
            <datalist id={listId}>
              {suggestions.map((item) => (
                <option key={item} value={item} />
              ))}
            </datalist>
            <small>{t("catalogMetaCategoryHint")}</small>
          </div>
          <div className="field">
            <label htmlFor={`${listId}-year`}>{t("catalogYear")}</label>
            <input
              id={`${listId}-year`}
              value={draft.year}
              onChange={(e) => onChange({ ...draft, year: e.target.value, changed: { ...draft.changed, year: true } })}
              pattern="[0-9]{4}"
              maxLength={4}
              placeholder="2024"
            />
            <small>{t("catalogMetaYearHint")}</small>
          </div>
          <div className="field field-wide">
            <label htmlFor={`${listId}-authors`}>{t("catalogMetaAuthors")}</label>
            <input
              id={`${listId}-authors`}
              value={draft.authors}
              onChange={(e) => onChange({ ...draft, authors: e.target.value, changed: { ...draft.changed, authors: true } })}
              maxLength={1000}
            />
            <small>{t("catalogMetaAuthorsHint")}</small>
          </div>
          <div className="field">
            <label htmlFor={`${listId}-venue`}>{t("catalogMetaVenue")}</label>
            <input
              id={`${listId}-venue`}
              value={draft.venue}
              onChange={(e) => onChange({ ...draft, venue: e.target.value, changed: { ...draft.changed, venue: true } })}
              maxLength={300}
            />
          </div>
          <div className="field">
            <label htmlFor={`${listId}-doi`}>{t("doi")}</label>
            <input
              id={`${listId}-doi`}
              value={draft.doi}
              onChange={(e) => onChange({ ...draft, doi: e.target.value, changed: { ...draft.changed, doi: true } })}
              placeholder="10.1000/xyz123"
              maxLength={200}
            />
          </div>
          <div className="field field-wide">
            <label htmlFor={`${listId}-tags`}>{t("catalogMetaTags")}</label>
            <input
              id={`${listId}-tags`}
              value={draft.tags}
              onChange={(e) => onChange({ ...draft, tags: e.target.value, changed: { ...draft.changed, tags: true } })}
              placeholder="multi-agent, benchmark"
              maxLength={800}
            />
            <small>{t("catalogMetaTagsHint")}</small>
          </div>
          <div className="field field-wide">
            <label htmlFor={`${listId}-rel`}>{t("catalogRelevance")}</label>
            <textarea
              id={`${listId}-rel`}
              rows={2}
              value={draft.relevance}
              onChange={(e) => onChange({ ...draft, relevance: e.target.value, changed: { ...draft.changed, relevance: true } })}
              maxLength={4000}
            />
          </div>
          <div className="field field-wide">
            <label htmlFor={`${listId}-sum`}>{t("catalogMetaSummary")}</label>
            <textarea
              id={`${listId}-sum`}
              rows={3}
              value={draft.summary}
              onChange={(e) => onChange({ ...draft, summary: e.target.value, changed: { ...draft.changed, summary: true } })}
              maxLength={20000}
            />
          </div>
        </div>
        <div className="catalog-curation-actions">
          <button className="button primary" type="submit">
            {busy ? t("saving") : t("catalogSaveMeta")}
          </button>
          {dirty && (
            <button
              className="button secondary small"
              type="button"
              onClick={onDiscard}
            >
              {t("catalogResetMeta")}
            </button>
          )}
        </div>
      </fieldset>
      {error !== undefined && error !== null && <ErrorMessage error={error} t={t} />}
      {saved && (
        <p role="status" className="saved-note">
          ✓ {t("saved")}
        </p>
      )}
    </form>
  );
}

function QuickAddSourceDrawer({
  drawerId,
  projectId,
  categories,
  t,
  onAdd,
  onClose,
}: {
  drawerId: string;
  projectId?: string;
  categories: string[];
  t: Translate;
  onAdd: (source: QuickAddSourceInput) => Promise<void>;
  onClose: () => void;
}) {
  return (
    <div
      id={drawerId}
      className="catalog-quick-add-card"
      role="region"
      aria-label={t("catalogQuickAddTitle")}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="catalog-quick-add-header">
        <strong>{t("catalogQuickAddTitle")}</strong>
        <button
          type="button"
          className="button text-button small icon-btn"
          aria-label={t("catalogQuickAddClose")}
          onClick={onClose}
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true" focusable="false">
            <path d="M18 6 6 18" />
            <path d="m6 6 12 12" />
          </svg>
        </button>
      </div>
      <SourceEntryForm
        projectId={projectId}
        categories={categories}
        t={t}
        autoFocusQuickPaste={true}
        defaultScope="abstract"
        resetOnSave={false}
        className="record-form catalog-quick-add-form"
        onCancel={onClose}
        onSubmitSource={async (payload) => {
          await onAdd(payload);
          onClose();
        }}
      />
    </div>
  );
}

const PAGE_SIZE = 60;

interface LibraryWindowCopy {
  showingCount: (shown: number, total: number) => string;
  showMore: (step: number) => string;
  showAll: (total: number) => string;
}

const LIBRARY_WINDOW_COPY: Record<Locale, LibraryWindowCopy> = {
  "zh-TW": {
    showingCount: (shown, total) => `顯示前 ${shown} / ${total} 篇`,
    showMore: (step) => `顯示更多 ${step} 篇`,
    showAll: (total) => `顯示全部 (${total})`,
  },
  "zh-CN": {
    showingCount: (shown, total) => `显示前 ${shown} / ${total} 篇`,
    showMore: (step) => `显示更多 ${step} 篇`,
    showAll: (total) => `显示全部 (${total})`,
  },
  en: {
    showingCount: (shown, total) => `Showing ${shown} of ${total}`,
    showMore: (step) => `Show ${step} more`,
    showAll: (total) => `Show all (${total})`,
  },
};

export function LiteratureLibrary({ sources: rawSources, screenings, curations, claims, locale = "en", t, projectId, projectTitle, projectRevision, onScreen, onCurate, onAddSource, onCreateHandoffTask, onNavigateReview, onOpenSetup, onPrepare, onOpenAddTools, matches, snapshotVaultLabel, observationText, observationRead, pageSuspended, categoryHost, onWorkingSummarySaved, onEvidenceLinked, workspace, liveIntegrations, libraryScope, requestedView, curationState: externalCurationState, onCurationStateChange, workspaceSources, observationDrafts: externalObservationDrafts, onObservationDraftChange: externalOnObservationDraftChange, onReturnToWorkspaceScope, inspectorDockedOpen, onSelectedSourceChange, onVisibleSourcesChange, onLiteratureViewModeChange, requestedLiteratureView }: {
  sources: ResearchRecord[];
  screenings: ResearchRecord[];
  curations?: ResearchRecord[];
  claims?: ResearchRecord[];
  locale?: Locale;
  t: Translate;
  projectId?: string;
  projectTitle?: string;
  projectRevision?: string;
  onScreen: (sourceId: string, decision: string, rationale: string) => Promise<void>;
  onCurate?: (sourceId: string, curation: SourceCurationInput) => Promise<void>;
  onAddSource?: (source: QuickAddSourceInput) => Promise<void>;
  onCreateHandoffTask?: (payload: { operation: "synthesize" | "frame"; instructions: string; selected_source_ids?: string[] }) => Promise<{ id: string }>;
  onNavigateReview?: (taskId?: string) => void;
  onOpenSetup?: () => void;
  onPrepare: (record: ResearchRecord) => void;
  onOpenAddTools?: () => void;
  matches?: Map<string, ResearchRecord[]>;
  snapshotVaultLabel?: string | null;
  observationText?: ObservationTextContext;
  observationRead?: ObservationReadScope;
  pageSuspended?: boolean;
  categoryHost?: HTMLElement | null;
  onWorkingSummarySaved?: () => Promise<void>;
  onEvidenceLinked?: () => Promise<void>;
  workspace?: Workspace | null;
  liveIntegrations?: IntegrationLiveState;
  libraryScope?: string;
  requestedView?: { mode: ViewMode; category?: string; year?: string; scope?: ScopeTone; organization?: Organization; sourceId?: string; archived?: boolean; nonce: number };
  curationState?: CurationStateMap;
  onCurationStateChange?: Dispatch<SetStateAction<CurationStateMap>>;
  workspaceSources?: ResearchRecord[];
  observationDrafts?: ObservationDraftMap;
  onObservationDraftChange?: (key: string, entry: ObservationDraftEntry | null) => void;
  onReturnToWorkspaceScope?: () => void;
  inspectorDockedOpen?: boolean;
  onSelectedSourceChange?: (sourceId: string | null) => void;
  onVisibleSourcesChange?: (sourceIds: string[]) => void;
  onLiteratureViewModeChange?: (mode: ViewMode) => void;
  requestedLiteratureView?: { view: ViewMode; nonce: number } | null;
}) {
  const rawSourceById = useMemo(
    () => new Map(rawSources.map((record) => [record.id, record])),
    [rawSources],
  );
  const rawWorkspaceSourceById = useMemo(
    () => new Map((workspaceSources ?? rawSources).map((record) => [record.id, record])),
    [workspaceSources, rawSources],
  );
  const allCuratedSources = useMemo(
    () => applySourceCurations(rawSources, curations),
    [rawSources, curations],
  );
  const curatedById = useMemo(
    () => new Map(allCuratedSources.map((record) => [record.id, record])),
    [allCuratedSources],
  );
  const curatedWorkspaceById = useMemo(() => {
    const list = workspaceSources ? applySourceCurations(workspaceSources, curations) : allCuratedSources;
    return new Map(list.map((record) => [record.id, record]));
  }, [workspaceSources, curations, allCuratedSources]);
  const citeKeyMap = useMemo(
    () => buildCiteKeyMap(allCuratedSources),
    [allCuratedSources],
  );
  const shortCiteKeyMap = useMemo(
    () => buildShortCiteKeyMap(allCuratedSources),
    [allCuratedSources],
  );
  const sources = useMemo(
    () => allCuratedSources.filter((record) => record.data.archived !== true),
    [allCuratedSources],
  );
  const archivedSources = useMemo(
    () => allCuratedSources.filter((record) => record.data.archived === true),
    [allCuratedSources],
  );
  const [query, setQuery] = useState("");
  const [selectedCategory, setSelectedCategory] = useState("");
  const [selectedScope, setSelectedScope] = useState<ScopeTone | "">("");
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [selectedYear, setSelectedYear] = useState("");
  const [showAllTags, setShowAllTags] = useState(false);
  const [quickAddOpen, setQuickAddOpen] = useState(false);
  const quickAddDrawerId = useId();
  const quickAddTriggerRef = useRef<HTMLButtonElement>(null);
  const closeQuickAdd = useCallback(() => {
    setQuickAddOpen(false);
    requestAnimationFrame(() => quickAddTriggerRef.current?.focus());
  }, []);
  const [citeCopiedText, setCiteCopiedText] = useState<string | null>(null);
  const [citeCopyError, setCiteCopyError] = useState<string | null>(null);
  const [organization, setOrganization] = useState<Organization>("all");
  const [viewMode, setViewMode] = useState<ViewMode>("split");
  useEffect(() => {
    onLiteratureViewModeChange?.(viewMode);
  }, [viewMode, onLiteratureViewModeChange]);
  const handledLiteratureViewNonce = useRef(requestedLiteratureView?.nonce ?? 0);
  useEffect(() => {
    if (!requestedLiteratureView || requestedLiteratureView.nonce <= handledLiteratureViewNonce.current) return;
    handledLiteratureViewNonce.current = requestedLiteratureView.nonce;
    setViewMode(requestedLiteratureView.view);
  }, [requestedLiteratureView]);
  const [timelineColorBy, setTimelineColorBy] = useState<"category" | "scope" | "screening">("category");
  const [sortBy, setSortBy] = useState<SortKey>("default");
  const [exportNotice, setExportNotice] = useState<{ tone: "good" | "bad"; text: string } | null>(null);
  const [handoffOpen, setHandoffOpen] = useState(false);
  const [handoffScope, setHandoffScope] = useState<HandoffScope>("filtered");
  useEffect(() => {
    if (pageSuspended) setHandoffOpen(false);
  }, [pageSuspended]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [curationOpen, setCurationOpen] = useState(false);
  const [showOriginalAbstract, setShowOriginalAbstract] = useState(false);
  const [linkOpen, setLinkOpen] = useState(false);
  const [linkPathsBySource, setLinkPathsBySource] = useState<Record<string, string>>({});
  const [linkBusyBySource, setLinkBusyBySource] = useState<Record<string, boolean>>({});
  const [linkDoneBySource, setLinkDoneBySource] = useState<Record<string, boolean>>({});
  const [linkErrorsBySource, setLinkErrorsBySource] = useState<Record<string, unknown>>({});
  const [manualNotesOpen, setManualNotesOpen] = useState(false);
  const [manualNotesDrafts, setManualNotesDrafts] = useState<Record<string, string>>({});
  const [manualNotesSaving, setManualNotesSaving] = useState<Record<string, boolean>>({});
  const [manualNotesSaved, setManualNotesSaved] = useState<Record<string, boolean>>({});
  const [manualNotesError, setManualNotesError] = useState<Record<string, unknown>>({});
  const [localCurationState, setLocalCurationState] = useState<CurationStateMap>({});
  const curationState = externalCurationState ?? localCurationState;
  const setCurationState = onCurationStateChange ?? setLocalCurationState;
  const [localObservationDrafts, setLocalObservationDrafts] = useState<ObservationDraftMap>({});
  const observationDrafts = externalObservationDrafts ?? localObservationDrafts;
  const handleObservationDraftChange = useCallback(
    (key: string, entry: ObservationDraftEntry | null) => {
      if (externalOnObservationDraftChange) {
        externalOnObservationDraftChange(key, entry);
        return;
      }
      setLocalObservationDrafts((prev) => {
        if (entry === null) {
          if (!Object.hasOwn(prev, key)) return prev;
          const { [key]: _, ...rest } = prev;
          return rest;
        }
        return { ...prev, [key]: entry };
      });
    },
    [externalOnObservationDraftChange],
  );
  const [openSummaryIds, setOpenSummaryIds] = useState<string[]>([]);
  const [readerOpen, setReaderOpen] = useState(false);
  const [selectionMissing, setSelectionMissing] = useState(false);
  const handleSummarySessionChange = useCallback((open: boolean, sourceRecordId: string) => {
    setOpenSummaryIds((prev) => {
      const has = prev.includes(sourceRecordId);
      if (open) return has ? prev : [...prev, sourceRecordId];
      return has ? prev.filter((id) => id !== sourceRecordId) : prev;
    });
  }, []);
  const handledRequestNonce = useRef(0);
  useEffect(() => {
    if (!requestedView || requestedView.nonce <= handledRequestNonce.current) return;
    handledRequestNonce.current = requestedView.nonce;
    setViewMode(requestedView.mode);
    setQuery("");
    setSelectedScope(requestedView.scope ?? "");
    setSelectedTags([]);
    setSelectedYear(requestedView.year ?? "");
    if (requestedView.sourceId) {
      setSelectedCategory("");
      setOrganization(requestedView.archived ? "archived" : "all");
      setSelectionMissing(false);
      setSelectedId(requestedView.sourceId);
      setReaderOpen(true);
      focusRequested.current = true;
    } else if (requestedView.category === "__unclassified__") {
      setSelectedCategory("");
      setOrganization("unclassified");
    } else if (typeof requestedView.category === "string") {
      setSelectedCategory(requestedView.category);
      setOrganization(requestedView.organization ?? "all");
    } else {
      setSelectedCategory("");
      setOrganization(requestedView.organization ?? "all");
    }
  }, [requestedView]);
  const prevLibraryScopeRef = useRef(libraryScope);
  useEffect(() => {
    const prev = prevLibraryScopeRef.current;
    prevLibraryScopeRef.current = libraryScope;
    if (prev !== libraryScope && (prev === "obsidian" || libraryScope === "obsidian")) {
      setSelectedCategory("");
      setOrganization("all");
      setViewMode("split");
      setCurationOpen(false);
      setManualNotesOpen(false);
    }
  }, [libraryScope]);
  const detailId = useId();
  const detailHeading = useRef<HTMLHeadingElement>(null);
  const previewHeading = useRef<HTMLHeadingElement>(null);
  const selectedButton = useRef<HTMLButtonElement>(null);
  const observationReader = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const categorySelect = useRef<HTMLSelectElement>(null);
  const categoryControls = useRef<HTMLDivElement>(null);
  const reader = useRef<HTMLElement>(null);
  const lastReadingFocus = useRef<Element | null>(null);
  const moveFilterFocus = useRef<"select" | "buttons" | null>(null);
  const compact = useCompactReadingLayout(next => {
    if (!active) return;
    const focused = document.activeElement === document.body ? lastReadingFocus.current : document.activeElement;
    if (next && active) {
      if (reader.current?.contains(focused) && selected) {
        setSelectedId(selected.id); setReaderOpen(true);
      } else if (list.current?.contains(focused) ||
        searchInput.current === focused || categoryControls.current?.contains(focused)) {
        setReaderOpen(false);
      }
    }
    if (next && categoryControls.current?.contains(focused)) moveFilterFocus.current = "select";
    else if (!next && categorySelect.current === focused) moveFilterFocus.current = "buttons";
  });
  const returnRequested = useRef(false);
  const openDraftRequested = useRef(false);
  const returnPosition = useRef({page: 0, list: 0});
  const active = observationRead?.active !== false;
  const focusRequested = useRef(false);
  useEffect(() => {
    if (!focusRequested.current) return;
    if (viewMode === "split") {
      focusRequested.current = false;
      detailHeading.current?.focus();
      if (openDraftRequested.current) { openDraftRequested.current = false; openDrafts(false); }
    } else if (!inspectorDockedOpen) {
      focusRequested.current = false;
      previewHeading.current?.focus();
    }
  }, [selectedId, readerOpen, viewMode, inspectorDockedOpen]);
  const latestScreenings = useMemo(() => latestScreeningMap(screenings), [screenings]);
  const screenedDecision = useCallback(
    (record: ResearchRecord): "include" | "exclude" | null =>
      screeningDecisionFor(record, latestScreenings),
    [latestScreenings],
  );
  const screened = useCallback(
    (record: ResearchRecord) => screenedDecision(record) !== null,
    [screenedDecision],
  );
  const summaryStats = useMemo(
    () => buildLiteratureSummaryStats(sources, screenings),
    [sources, screenings],
  );
  const matchesOrganization = useCallback(
    (record: ResearchRecord, value: Organization) =>
      value === "included" ? screenedDecision(record) === "include"
        : value === "excluded" ? screenedDecision(record) === "exclude"
          : value === "unclassified" ? !category(record)
            : value === "missing-summary" ? missingSummary(record)
              : value === "unscreened" ? record.kind === "source" && !screened(record)
                : value === "archived" ? record.data.archived === true : true,
    [screenedDecision, screened],
  );
  const organizationViews = useMemo(
    () =>
      [
        ["all", "catalogAllMaterial"],
        ...(summaryStats.included > 0 || organization === "included" ? ([["included", "catalogIncludedTab"]] as const) : []),
        ...(summaryStats.excluded > 0 || organization === "excluded" ? ([["excluded", "catalogExcludedTab"]] as const) : []),
        ["unclassified", "catalogNeedsCategory"],
        ["missing-summary", "catalogNeedsSummary"],
        ["unscreened", "catalogNeedsScreening"],
        ...(archivedSources.length > 0 || organization === "archived" ? ([["archived", "catalogArchivedTab"]] as const) : []),
      ] as const,
    [summaryStats.included, summaryStats.excluded, organization, archivedSources.length],
  );
  const organizationCounts = useMemo(() => {
    const counts: Record<Organization, number> = {
      all: sources.length,
      included: 0,
      excluded: 0,
      unclassified: 0,
      "missing-summary": 0,
      unscreened: 0,
      archived: archivedSources.length,
    };
    for (const record of sources) {
      const dec = screenedDecision(record);
      if (dec === "include") counts.included++;
      else if (dec === "exclude") counts.excluded++;
      else if (record.kind === "source") counts.unscreened++;
      if (!category(record)) counts.unclassified++;
      if (missingSummary(record)) counts["missing-summary"]++;
    }
    return counts;
  }, [sources, archivedSources.length, screenedDecision]);
  const poolSources = organization === "archived" ? archivedSources : sources;
  const { categories, categoryCountMap } = useMemo(() => {
    const counts = new Map<string, number>();
    for (const record of poolSources) {
      const cat = category(record);
      if (cat) counts.set(cat, (counts.get(cat) ?? 0) + 1);
    }
    return {
      categories: [...counts.keys()].sort(),
      categoryCountMap: counts,
    };
  }, [poolSources]);
  const { distinctYears, yearCountMap } = useMemo(() => {
    const counts = new Map<string, number>();
    for (const record of poolSources) {
      const yr = text(record.data.year).trim();
      if (/^\d{4}$/.test(yr)) counts.set(yr, (counts.get(yr) ?? 0) + 1);
    }
    const years = new Set(counts.keys());
    if (selectedYear) years.add(selectedYear);
    return {
      distinctYears: [...years].sort((a, b) => Number(b) - Number(a)),
      yearCountMap: counts,
    };
  }, [poolSources, selectedYear]);
  const activeScopeCounts = useMemo(() => {
    const counts: Record<ScopeTone, number> = { full: 0, abstract: 0, metadata: 0, unknown: 0 };
    for (const record of sources) {
      counts[readingScopeTone(record)]++;
    }
    return counts;
  }, [sources]);
  const { scopeCounts, allTags } = useMemo(() => {
    const counts: Record<ScopeTone, number> = { full: 0, abstract: 0, metadata: 0, unknown: 0 };
    const tagMap = new Map<string, { label: string; count: number }>();
    for (const record of poolSources) {
      counts[readingScopeTone(record)]++;
      for (const tag of sourceTags(record)) {
        const key = tag.toLocaleLowerCase();
        const existing = tagMap.get(key);
        if (existing) existing.count++;
        else tagMap.set(key, { label: tag, count: 1 });
      }
    }
    return {
      scopeCounts: counts,
      allTags: [...tagMap.values()].sort(
        (a, b) => b.count - a.count || a.label.localeCompare(b.label),
      ),
    };
  }, [poolSources]);
  const visibleTagChips = showAllTags ? allTags : allTags.slice(0, 8);
  const search = query.trim().toLocaleLowerCase();
  const selectedTagSet = useMemo(
    () => new Set(selectedTags.map((item) => item.toLocaleLowerCase())),
    [selectedTags],
  );
  const toggleTag = useCallback((tagLabel: string) => {
    const key = tagLabel.toLocaleLowerCase();
    setSelectedTags((prev) =>
      prev.some((item) => item.toLocaleLowerCase() === key)
        ? prev.filter((item) => item.toLocaleLowerCase() !== key)
        : [...prev, tagLabel],
    );
  }, []);
  const isTagSelected = (tagLabel: string) => selectedTagSet.has(tagLabel.toLocaleLowerCase());
  const searchIndex = useMemo(() => {
    const map = new Map<string, string>();
    for (const record of poolSources) {
      const wsRaw = record.data.working_summary;
      const wsText =
        typeof wsRaw === "string"
          ? wsRaw
          : wsRaw && typeof wsRaw === "object"
            ? text((wsRaw as Record<string, unknown>).text)
            : "";
      const haystack = [
        record.data.title,
        ...authorNames(record.data.authors),
        record.data.year,
        record.data.doi,
        record.data.venue,
        record.data.journal,
        record.data.relevance,
        category(record),
        ...sourceTags(record),
        record.data.summary,
        record.data.abstract,
        wsText,
        record.data.reading_scope,
        readingScope(record, t),
      ]
        .map(text)
        .join(" ")
        .toLocaleLowerCase();
      map.set(record.id, haystack);
    }
    return map;
  }, [poolSources, t]);
  const visible = useMemo(
    () =>
      poolSources.filter(
        (record) =>
          matchesOrganization(record, organization) &&
          (!selectedCategory || category(record) === selectedCategory) &&
          (!selectedScope || readingScopeTone(record) === selectedScope) &&
          (!selectedYear || text(record.data.year).trim() === selectedYear) &&
          (selectedTagSet.size === 0 ||
            [...selectedTagSet].every((sel) =>
              sourceTags(record).some((tag) => tag.toLocaleLowerCase() === sel),
            )) &&
          (!search || (searchIndex.get(record.id) ?? "").includes(search)),
      ),
    [
      poolSources,
      organization,
      matchesOrganization,
      selectedCategory,
      selectedScope,
      selectedYear,
      selectedTagSet,
      search,
      searchIndex,
    ],
  );
  const exactSelected = visible.find((record) => record.id === selectedId);
  const selected = compact && readerOpen ? exactSelected : exactSelected ?? visible[0];
  useEffect(() => {
    if (!pageSuspended) {
      onSelectedSourceChange?.(selected?.id ?? null);
    }
  }, [pageSuspended, selected?.id, onSelectedSourceChange]);
  useEffect(() => {
    setShowOriginalAbstract(false);
  }, [selected?.id]);
  const visibleIdsKey = visible.map((record) => record.id).join("\0");
  useEffect(() => {
    if (!pageSuspended) {
      onVisibleSourcesChange?.(visibleIdsKey ? visibleIdsKey.split("\0") : []);
    }
  }, [pageSuspended, visibleIdsKey, onVisibleSourcesChange]);
  const activeProjectId = observationRead?.projectId ?? observationText?.projectId ?? projectId ?? "";
  const openSummaryIdSet = useMemo(() => {
    const ids = new Set<string>(openSummaryIds);
    for (const entry of Object.values(observationDrafts)) {
      if (!activeProjectId || entry.projectId === activeProjectId) {
        ids.add(entry.sourceId);
      }
    }
    return [...ids];
  }, [openSummaryIds, observationDrafts, activeProjectId]);
  const openSummaryRecords = openSummaryIdSet
    .map((id) => curatedById.get(id) ?? curatedWorkspaceById.get(id))
    .filter((record): record is ResearchRecord => Boolean(record && record.kind !== "library-note"));
  const hiddenDraftRecords = openSummaryRecords.filter((record) => record.id !== selected?.id);
  const bannerDraftRecords = viewMode !== "split" || (compact && !readerOpen) ? openSummaryRecords : hiddenDraftRecords;
  const editorRecords: ResearchRecord[] = [];
  if (selected && selected.kind !== "library-note") editorRecords.push(selected);
  for (const draftRecord of hiddenDraftRecords) editorRecords.push(draftRecord);
  useEffect(() => {
    if (compact && readerOpen && viewMode === "split" && !exactSelected) {
      setSelectionMissing(true); returnRequested.current = true; setReaderOpen(false);
    }
  }, [compact, readerOpen, viewMode, exactSelected]);
  useEffect(() => {
    if (!active) return;
    if (moveFilterFocus.current === "select" && compact) categorySelect.current?.focus();
    if (moveFilterFocus.current === "buttons" && !compact) categoryControls.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus();
    moveFilterFocus.current = null;
    if (!readerOpen && returnRequested.current) {
      returnRequested.current = false;
      if (exactSelected) {
        selectedButton.current?.focus({preventScroll: true});
        if (list.current) list.current.scrollTop = returnPosition.current.list;
        window.scrollTo({top: returnPosition.current.page, behavior: "instant"});
      } else searchInput.current?.focus();
    }
  }, [readerOpen, compact, active, exactSelected]);
  const latest = selected ? latestScreenings.get(selected.id) : undefined;
  const selectedDecision = selected ? screenedDecision(selected) : null;
  const summary = selected && savedSummary(selected);
  const note = selected?.kind === "library-note";
  // Registered references are discoverable without fetching every row. They do
  // not assert that the report body is readable or that a summary was accepted.
  const draftScope = useMemo(
    () =>
      observationRead ??
      (observationText
        ? {
            projectId: observationText.projectId,
            artifacts: observationText.artifacts,
            active: true,
          }
        : undefined),
    [observationRead, observationText],
  );
  const registeredDrafts = useMemo(() => {
    if (!draftScope?.active || !draftScope.artifacts.length) return new Set<string>();
    const bySource = new Map<string, typeof draftScope.artifacts>();
    for (const artifact of draftScope.artifacts) {
      if (artifact.project_id === draftScope.projectId && artifact.source_record_id) {
        const list = bySource.get(artifact.source_record_id);
        if (list) list.push(artifact);
        else bySource.set(artifact.source_record_id, [artifact]);
      }
    }
    const ids = new Set<string>();
    for (const record of allCuratedSources) {
      const owned = bySource.get(record.id);
      if (owned && observationArtifacts(record, { ...draftScope, artifacts: owned }).length > 0) {
        ids.add(record.id);
      }
    }
    return ids;
  }, [allCuratedSources, draftScope]);
  function openDrafts(focus = true) {
    const entries = observationReader.current?.querySelectorAll<HTMLDetailsElement>('.source-observation[data-generated="true"]');
    entries?.forEach(entry => { entry.open = true; });
    if (focus) entries?.[0]?.querySelector<HTMLElement>(":scope > summary")?.focus();
  }
  const categoryFilters = <div ref={categoryControls} className="catalog-categories" role="group" aria-label={t("catalogCategories")} hidden={compact}>
    <h3>{t("catalogCategories")}</h3>
    <button type="button" title={t("catalogAllCategories")} aria-pressed={!selectedCategory} onClick={() => setSelectedCategory("")}>
      <span className="cat-nav-item"><span className="cat-nav-dot label-tone-slate" aria-hidden="true" /><span className="cat-nav-label">{t("catalogAllCategories")}</span></span>{" "}
      <span className="cat-nav-count">{poolSources.length}</span>
    </button>
    {categories.map(value => {
      const label = categoryName(value, t);
      return (
        <button type="button" key={value} title={label} aria-pressed={selectedCategory === value} onClick={() => setSelectedCategory(value)}>
          <span className="cat-nav-item"><span className={`cat-nav-dot label-tone-${classifyLabelTone(value)}`} aria-hidden="true" /><span className="cat-nav-label">{label}</span></span>{" "}
          <span className="cat-nav-count">{categoryCountMap.get(value) ?? 0}</span>
        </button>
      );
    })}
  </div>;

  async function copyCitationText(sourceId: string, kind: string, value: string) {
    setCiteCopyError(null);
    if (!navigator.clipboard?.writeText) {
      setCiteCopyError(t("handoffCopyFailed"));
      return;
    }
    try {
      const token = `${sourceId}:${kind}`;
      await navigator.clipboard.writeText(value);
      setCiteCopiedText(token);
      setTimeout(() => setCiteCopiedText((c) => (c === token ? null : c)), 1800);
    } catch {
      setCiteCopyError(t("handoffCopyFailed"));
    }
  }

  async function runArchiveToggle(sourceId: string, archived: boolean) {
    if (!onCurate || curationState[sourceId]?.saving) return;
    setCurationState((prev) => ({
      ...prev,
      [sourceId]: { ...prev[sourceId], saving: true, saved: false, error: undefined },
    }));
    try {
      await onCurate(sourceId, { archived });
      setCurationState((prev) => ({
        ...prev,
        [sourceId]: { ...prev[sourceId], saving: false, error: undefined },
      }));
      if (!archived && archivedSources.length <= 1) {
        setOrganization("all");
      }
    } catch (failure) {
      setCurationState((prev) => ({
        ...prev,
        [sourceId]: { ...prev[sourceId], saving: false, saved: false, error: failure },
      }));
    }
  }

  const selectedAuthors = selected ? formatAuthors(selected.data.authors) : "";
  const selectedVenue = selected ? (text(selected.data.venue) || text(selected.data.journal)) : "";
  const sortedVisible = useMemo(() => {
    if (sortBy === "default") return visible;
    return [...visible].sort((a, b) => {
      if (sortBy === "year-desc") {
        const ay = numericYear(a.data.year);
        const by = numericYear(b.data.year);
        if (ay === -Infinity && by === -Infinity) return 0;
        if (ay === -Infinity) return 1;
        if (by === -Infinity) return -1;
        return by - ay;
      }
      if (sortBy === "year-asc") {
        const ay = numericYear(a.data.year);
        const by = numericYear(b.data.year);
        if (ay === -Infinity && by === -Infinity) return 0;
        if (ay === -Infinity) return 1;
        if (by === -Infinity) return -1;
        return ay - by;
      }
      if (sortBy === "category-asc") {
        const ac = categoryName(category(a), t);
        const bc = categoryName(category(b), t);
        return ac.localeCompare(bc) || text(a.data.title).localeCompare(text(b.data.title));
      }
      return text(a.data.title).localeCompare(text(b.data.title));
    });
  }, [visible, sortBy, t]);
  const windowCopy = useMemo(() => pickLocale(locale, LIBRARY_WINDOW_COPY), [locale]);
  const listFilterKey = useMemo(
    () =>
      JSON.stringify([
        projectId ?? "",
        libraryScope ?? "",
        organization,
        selectedCategory,
        selectedScope,
        selectedYear,
        selectedTags,
        query,
      ]),
    [
      projectId,
      libraryScope,
      organization,
      selectedCategory,
      selectedScope,
      selectedYear,
      selectedTags,
      query,
    ],
  );
  const tableFilterKey = `${listFilterKey}::${sortBy}`;
  const [splitLimit, setSplitLimit] = useState(PAGE_SIZE);
  const [prevListFilterKey, setPrevListFilterKey] = useState(listFilterKey);
  if (listFilterKey !== prevListFilterKey) {
    setPrevListFilterKey(listFilterKey);
    setSplitLimit(PAGE_SIZE);
  }
  const selectedSplitIndex = useMemo(
    () => (selected ? visible.findIndex((record) => record.id === selected.id) : -1),
    [visible, selected],
  );
  const displayedSplit = useMemo(() => {
    const base = visible.slice(0, splitLimit);
    if (selectedSplitIndex >= splitLimit && selectedSplitIndex < visible.length) {
      base.push(visible[selectedSplitIndex]);
    }
    return base;
  }, [visible, splitLimit, selectedSplitIndex]);

  const [tableLimit, setTableLimit] = useState(PAGE_SIZE);
  const [prevTableFilterKey, setPrevTableFilterKey] = useState(tableFilterKey);
  if (tableFilterKey !== prevTableFilterKey) {
    setPrevTableFilterKey(tableFilterKey);
    setTableLimit(PAGE_SIZE);
  }
  const selectedTableIndex = useMemo(
    () => (selected ? sortedVisible.findIndex((record) => record.id === selected.id) : -1),
    [sortedVisible, selected],
  );
  const displayedTable = useMemo(() => {
    const base = sortedVisible.slice(0, tableLimit);
    if (selectedTableIndex >= tableLimit && selectedTableIndex < sortedVisible.length) {
      base.push(sortedVisible[selectedTableIndex]);
    }
    return base;
  }, [sortedVisible, tableLimit, selectedTableIndex]);

  const selectFromNonSplitView = useCallback(
    (record: ResearchRecord) => {
      setSelectionMissing(false);
      setReaderOpen(true);
      if (selected?.id === record.id) {
        setSelectedId(record.id);
        if (!inspectorDockedOpen) {
          previewHeading.current?.focus();
        }
      } else {
        focusRequested.current = true;
        setSelectedId(record.id);
      }
    },
    [selected?.id, inspectorDockedOpen],
  );
  const brickOrderedRecords = useMemo(() => {
    if (viewMode !== "timeline") return [];
    const built = buildYearBrickColumns(sortedVisible, screenings, timelineColorBy, {
      locale,
      noYearLabel: t("catalogTimelineNoYear"),
      uncategorizedLabel: t("catalogUnclassified"),
      shortCiteKeyMap,
    });
    return flattenBrickRecords(built.columns);
  }, [viewMode, sortedVisible, screenings, timelineColorBy, locale, t, shortCiteKeyMap]);
  const pendingScrollIdRef = useRef<string | null>(null);
  const stepContextRef = useRef({
    pageSuspended,
    viewMode,
    visible,
    sortedVisible,
    brickOrderedRecords,
    selectedId: selected?.id ?? null,
    curatedById,
    curatedWorkspaceById,
    libraryScope,
  });
  stepContextRef.current = {
    pageSuspended,
    viewMode,
    visible,
    sortedVisible,
    brickOrderedRecords,
    selectedId: selected?.id ?? null,
    curatedById,
    curatedWorkspaceById,
    libraryScope,
  };
  useLayoutEffect(() => {
    const targetId = pendingScrollIdRef.current;
    if (!targetId || selected?.id !== targetId) return;
    pendingScrollIdRef.current = null;
    const safeId =
      typeof CSS !== "undefined" && typeof CSS.escape === "function"
        ? CSS.escape(targetId)
        : targetId;
    const rowEl = document.querySelector(`[data-source-id="${safeId}"]`);
    if (rowEl && typeof rowEl.scrollIntoView === "function") {
      rowEl.scrollIntoView({ block: "nearest" });
    }
  }, [selected?.id, viewMode, displayedSplit.length, displayedTable.length]);
  useEffect(() => {
    const onStepLiterature = (event: Event) => {
      const detail = (event as CustomEvent<{ delta?: number; sourceId?: string }>).detail;
      const ctx = stepContextRef.current;
      if (ctx.pageSuspended) return;
      if (detail?.sourceId) {
        if (!ctx.visible.some((record) => record.id === detail.sourceId)) return;
        setSelectionMissing(false);
        pendingScrollIdRef.current = detail.sourceId;
        setSelectedId(detail.sourceId);
        return;
      }
      const delta = detail?.delta ?? 0;
      if (!delta) return;
      const listItems =
        ctx.viewMode === "split"
          ? ctx.visible
          : ctx.viewMode === "timeline"
            ? ctx.brickOrderedRecords
            : ctx.sortedVisible;
      if (listItems.length === 0) return;
      const curIdx = listItems.findIndex((record) => record.id === ctx.selectedId);
      const nextIdx =
        curIdx < 0
          ? delta > 0
            ? 0
            : listItems.length - 1
          : Math.max(0, Math.min(listItems.length - 1, curIdx + delta));
      const next = listItems[nextIdx];
      if (!next) return;
      setSelectionMissing(false);
      pendingScrollIdRef.current = next.id;
      setSelectedId(next.id);
    };
    const onRevealLiterature = (event: Event) => {
      const detail = (event as CustomEvent<{ sourceId?: string }>).detail;
      const targetId = detail?.sourceId;
      if (!targetId) return;
      const ctx = stepContextRef.current;
      const targetRecord = ctx.curatedById.get(targetId) ?? ctx.curatedWorkspaceById.get(targetId);
      if (ctx.libraryScope === "obsidian" && targetRecord?.kind === "source") {
        onReturnToWorkspaceScope?.();
      }
      setQuery("");
      setSelectedCategory("");
      setSelectedScope("");
      setSelectedTags([]);
      setSelectedYear("");
      setOrganization(targetRecord?.data.archived === true ? "archived" : "all");
      setSelectionMissing(false);
      pendingScrollIdRef.current = targetId;
      setSelectedId(targetId);
      setReaderOpen(true);
      focusRequested.current = true;
    };
    window.addEventListener("research-hub:step-literature", onStepLiterature);
    window.addEventListener("research-hub:reveal-literature-source", onRevealLiterature);
    return () => {
      window.removeEventListener("research-hub:step-literature", onStepLiterature);
      window.removeEventListener("research-hub:reveal-literature-source", onRevealLiterature);
    };
  }, [onReturnToWorkspaceScope]);

  function screeningLabelText(record: ResearchRecord): string {
    if (record.kind !== "source") return t("catalogReadOnlyItem");
    const decision = screenedDecision(record);
    if (decision === "include") return t("include");
    if (decision === "exclude") return t("exclude");
    return t("catalogNeedsScreening");
  }

  function summaryLabelText(record: ResearchRecord): string {
    if (registeredNativeSummary(record)) return t("catalogNativeRegistered");
    if (!missingSummary(record)) return t("catalogTableHasSummary");
    return t("catalogNeedsSummary");
  }

  function buildMarkdownTable(records: ResearchRecord[] = sortedVisible): string {
    const header = [
      t("title"),
      t("catalogCategory"),
      t("catalogYear"),
      t("catalogCoverage"),
      t("catalogTableScreening"),
      t("catalogTableSummary"),
      t("catalogTableLink"),
    ];
    const lines = [
      `| ${header.map(escapeMarkdownCell).join(" | ")} |`,
      `| ${header.map(() => "---").join(" | ")} |`,
    ];
    for (const record of records) {
      const authors = formatAuthors(record.data.authors);
      const titleCell = authors ? `${text(record.data.title)} (${authors})` : text(record.data.title);
      const safeUrl = record.data.locator_kind !== "local-copy" ? safeSourceUrl(record.data.locator) : null;
      lines.push(
        `| ${[
          escapeMarkdownCell(titleCell),
          escapeMarkdownCell(categoryName(category(record), t)),
          escapeMarkdownCell(text(record.data.year) || "—"),
          escapeMarkdownCell(readingScope(record, t)),
          escapeMarkdownCell(screeningLabelText(record)),
          escapeMarkdownCell(summaryLabelText(record)),
          safeUrl ? escapeMarkdownCell(safeUrl) : "—",
        ].join(" | ")} |`,
      );
    }
    return lines.join("\n");
  }

  async function copyMasterMarkdown(records: ResearchRecord[] = sortedVisible): Promise<boolean> {
    if (!navigator.clipboard?.writeText) {
      setExportNotice({ tone: "bad", text: t("catalogTableCopyFailed") });
      return false;
    }
    try {
      await navigator.clipboard.writeText(buildMarkdownTable(records));
      setExportNotice({ tone: "good", text: t("catalogTableCopied") });
      return true;
    } catch {
      setExportNotice({ tone: "bad", text: t("catalogTableCopyFailed") });
      return false;
    }
  }

  function exportMasterCsv(records: ResearchRecord[] = sortedVisible) {
    const header = [
      t("title"),
      t("catalogCategory"),
      t("catalogYear"),
      t("catalogCoverage"),
      t("catalogTableScreening"),
      t("catalogTableSummary"),
      "DOI",
      t("catalogTableLink"),
    ];
    const rows = [header.map(escapeCsvCell).join(",")];
    for (const record of records) {
      const authors = formatAuthors(record.data.authors);
      const venue = text(record.data.venue) || text(record.data.journal);
      const titleText = [text(record.data.title), authors, venue].filter(Boolean).join(" — ");
      const safeUrl = record.data.locator_kind !== "local-copy" ? safeSourceUrl(record.data.locator) : null;
      rows.push(
        [
          titleText,
          categoryName(category(record), t),
          text(record.data.year),
          readingScope(record, t),
          screeningLabelText(record),
          summaryLabelText(record),
          text(record.data.doi),
          safeUrl || "",
        ].map(escapeCsvCell).join(","),
      );
    }
    const blob = new Blob(["\uFEFF" + rows.join("\r\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "literature-master-table.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <section className={`literature-library${compact && readerOpen && viewMode === "split" ? " is-reading" : ""}`} aria-label={t("catalogTitle")}
      onFocusCapture={event => { lastReadingFocus.current = event.target as Element; }}
      onBlurCapture={event => {
        const next = event.relatedTarget;
        if (next instanceof Node && !event.currentTarget.contains(next) && !categoryControls.current?.contains(next)) {
          lastReadingFocus.current = null;
        }
      }}>
      {categoryHost && active && !compact && createPortal(categoryFilters, categoryHost)}
      <div className="catalog-browse-controls" hidden={compact && readerOpen && viewMode === "split"}>
      <div className="catalog-heading">
        <h2 className="sr-only">{t("catalogTitle")}</h2>
        <div className="catalog-heading-actions">
          <span className="catalog-total">{sources.length} {t("catalogItems")}</span>
          {allCuratedSources.length > 0 && (() => {
            const total = Math.max(1, sources.length);
            const pct = (count: number) => `${Math.round((count / total) * 1000) / 10}%`;
            const dest = computeDestinationStatuses(workspace, liveIntegrations);
            const destStatusText = (state: "ok" | "configured" | "error" | "idle") =>
              state === "ok"
                ? t("pipelineStatusOk")
                : state === "configured"
                  ? t("pipelineStatusConfigured")
                  : state === "error"
                    ? t("pipelineStatusError")
                    : onOpenSetup
                      ? t("pipelineStatusIdle")
                      : t("pipelineStatusIdleReadOnly");
            const scopeButtons: [ScopeTone, string, number][] = [
              ["full", t("catalogFullTextDeclared"), scopeCounts.full],
              ["abstract", t("catalogAbstractOnly"), scopeCounts.abstract],
              ["metadata", t("catalogMetadataOnly"), scopeCounts.metadata],
              ["unknown", t("catalogUnknownScope"), scopeCounts.unknown],
            ];
            return (
              <details className={`catalog-disclosure catalog-health-disclosure${selectedScope ? " has-active" : ""}`}>
                <summary className="catalog-disclosure-pill">
                  <span>{t("catalogHealthIncluded")}</span>
                  <span className="catalog-disclosure-meta">{summaryStats.included}/{sources.length}</span>
                </summary>
                <div className="catalog-health-strip">
                  <div className="catalog-health-coverage">
                    <div className="catalog-health-header">
                      <span className="catalog-health-label">{t("catalogHealthCoverage")}</span>
                      <span className="catalog-health-kpis">
                        <span>{t("catalogHealthIncluded")} <strong>{summaryStats.included}/{sources.length}</strong></span>
                        <span aria-hidden="true">·</span>
                        <span>{t("catalogHealthSummary")} <strong>{summaryStats.withSummary}/{sources.length}</strong></span>
                      </span>
                    </div>
                    <div className="catalog-coverage-meter" aria-hidden="true">
                      {activeScopeCounts.full > 0 && <span className="meter-seg scope-full" style={{ width: pct(activeScopeCounts.full) }} />}
                      {activeScopeCounts.abstract > 0 && <span className="meter-seg scope-abstract" style={{ width: pct(activeScopeCounts.abstract) }} />}
                      {activeScopeCounts.metadata > 0 && <span className="meter-seg scope-metadata" style={{ width: pct(activeScopeCounts.metadata) }} />}
                      {activeScopeCounts.unknown > 0 && <span className="meter-seg scope-unknown" style={{ width: pct(activeScopeCounts.unknown) }} />}
                    </div>
                    <div className="catalog-scope-filters" role="group" aria-label={t("catalogFilterByScope")}>
                      {scopeButtons.filter(([tone, , count]) => count > 0 || selectedScope === tone).map(([tone, label, count]) => (
                        <button
                          key={tone}
                          type="button"
                          className={`scope-pill scope-${tone}`}
                          aria-pressed={selectedScope === tone}
                          onClick={() => setSelectedScope((prev) => (prev === tone ? "" : tone))}
                        >
                          <span>{label}</span>{" "}
                          <span className="pill-count">{count}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="catalog-health-pipeline" role="group" aria-label={t("catalogHealthPipeline")}>
                    <span className="catalog-health-label">{t("catalogHealthPipeline")}</span>
                    <div className="catalog-pipeline-dots">
                      <DestinationBrandChip
                        brand="obsidian"
                        state={dest.obsidian}
                        statusText={destStatusText(dest.obsidian)}
                        onClick={onOpenSetup}
                      />
                      <DestinationBrandChip
                        brand="zotero"
                        state={dest.zotero}
                        statusText={destStatusText(dest.zotero)}
                        onClick={onOpenSetup}
                      />
                      <DestinationBrandChip
                        brand="notebooklm"
                        state={dest.notebooklm}
                        statusText={destStatusText(dest.notebooklm)}
                        onClick={onOpenSetup}
                      />
                    </div>
                  </div>
                </div>
              </details>
            );
          })()}
          {allTags.length > 0 && (
            <details className={`catalog-disclosure catalog-tags-disclosure${selectedTags.length > 0 ? " has-active" : ""}`}>
              <summary className="catalog-disclosure-pill">
                <span>{t("catalogLabelsHeading")}</span>
                <span className="catalog-disclosure-meta">
                  {selectedTags.length > 0 ? `${selectedTags.length}/${allTags.length}` : allTags.length}
                </span>
              </summary>
              <div className="catalog-label-bar" role="group" aria-label={t("catalogFilterByTag")}>
                <span className="catalog-label-heading">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                    <path d="M12 2H2v10l9.29 9.29a1 1 0 0 0 1.42 0l8.58-8.58a1 1 0 0 0 0-1.42L12 2Z" />
                    <circle cx="7" cy="7" r="1.5" />
                  </svg>
                  <span>{t("catalogLabelsHeading")}</span>
                </span>
                {visibleTagChips.map(({ label, count }) => {
                  const pressed = isTagSelected(label);
                  const tone = classifyLabelTone(label);
                  return (
                    <button
                      key={label}
                      type="button"
                      className={`tag-chip tag-chip-btn label-tone-${tone}`}
                      aria-pressed={pressed}
                      onClick={() => toggleTag(label)}
                    >
                      <GitHubLabelText label={label} />{" "}
                      <span className="pill-count">{count}</span>
                    </button>
                  );
                })}
                {allTags.length > 8 && (
                  <button
                    type="button"
                    className="button text-button small"
                    onClick={() => setShowAllTags((open) => !open)}
                  >
                    {showAllTags ? t("catalogFewerTags") : `${t("catalogMoreTags")} (+${allTags.length - 8})`}
                  </button>
                )}
              </div>
            </details>
          )}
          <div className="catalog-heading-primary-group">
            {onAddSource && (
              <button
                ref={quickAddTriggerRef}
                type="button"
                className="button primary small catalog-quick-add-trigger"
                aria-expanded={quickAddOpen}
                aria-controls={quickAddOpen ? quickAddDrawerId : undefined}
                onClick={() => setQuickAddOpen((open) => !open)}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" aria-hidden="true" focusable="false">
                  <path d="M12 5v14" />
                  <path d="M5 12h14" />
                </svg>
                <span>{t("catalogQuickAdd")}</span>
              </button>
            )}
            <button
              type="button"
              className="button secondary small catalog-handoff-trigger"
              disabled={!sortedVisible.length}
              onClick={() => {
                setHandoffScope("filtered");
                setHandoffOpen(true);
              }}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                <path d="M22 2 11 13" />
                <path d="m22 2-7 20-4-9-9-4Z" />
              </svg>
              <span>{t("handoffOpenButton")}</span>
            </button>
            <div className="catalog-view-switch" role="group" aria-label={t("catalogViewMode")}>
              <button
                type="button"
                aria-pressed={viewMode === "split"}
                data-tooltip={t("catalogViewSplitTip")}
                data-tooltip-pos="bottom-end"
                onClick={() => setViewMode("split")}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                  <rect x="3" y="4" width="18" height="16" rx="2" />
                  <line x1="10" y1="4" x2="10" y2="20" />
                </svg>
                <span>{t("catalogViewSplit")}</span>
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "table"}
                data-tooltip={t("catalogViewTableTip")}
                data-tooltip-pos="bottom-end"
                onClick={() => setViewMode("table")}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                  <rect x="3" y="4" width="18" height="16" rx="2" />
                  <line x1="3" y1="10" x2="21" y2="10" />
                  <line x1="3" y1="15" x2="21" y2="15" />
                  <line x1="10" y1="10" x2="10" y2="20" />
                </svg>
                <span>{t("catalogViewTable")}</span>
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "matrix"}
                data-tooltip={t("catalogViewMatrixTip")}
                data-tooltip-pos="bottom-end"
                onClick={() => setViewMode("matrix")}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                  <rect x="3" y="4" width="18" height="16" rx="2" />
                  <circle cx="8" cy="10" r="1.4" fill="currentColor" stroke="none" />
                  <circle cx="14" cy="10" r="1.4" fill="currentColor" stroke="none" />
                  <circle cx="8" cy="15" r="1.4" fill="currentColor" stroke="none" />
                  <circle cx="18" cy="15" r="1.4" fill="currentColor" stroke="none" />
                </svg>
                <span>{t("catalogViewMatrix")}</span>
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "timeline"}
                data-tooltip={t("catalogViewTimelineTip")}
                data-tooltip-pos="bottom-end"
                onClick={() => setViewMode("timeline")}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                  <rect x="4" y="5" width="4" height="14" rx="1" />
                  <rect x="10" y="9" width="4" height="10" rx="1" />
                  <rect x="16" y="4" width="4" height="15" rx="1" />
                </svg>
                <span>{t("catalogViewTimeline")}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
      {quickAddOpen && onAddSource && (
        <QuickAddSourceDrawer
          drawerId={quickAddDrawerId}
          projectId={projectId}
          categories={categories}
          t={t}
          onAdd={onAddSource}
          onClose={closeQuickAdd}
        />
      )}
      <div className="catalog-control-bar">
        <div className="catalog-organize" role="group" aria-label={t("catalogOrganize")}>
          {organizationViews.map(([value, label]) => {
            const count = organizationCounts[value];
            return (
              <button
                key={value}
                type="button"
                className="button secondary"
                aria-pressed={organization === value}
                onClick={() => setOrganization(value)}
              >
                {t(label)} ({count})
              </button>
            );
          })}
        </div>
        <div className="catalog-toolbar">
          <label className="catalog-search">
            <span className="sr-only">{t("catalogSearch")}</span>
            <svg className="catalog-search-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
            <input ref={searchInput} type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t("catalogSearchHint")} />
          </label>
          <label className="catalog-category-select"><span className="sr-only">{t("catalogCategory")}</span>
            <select ref={categorySelect} aria-label={t("catalogCategory")} value={selectedCategory} onChange={(event) => setSelectedCategory(event.target.value)}>
              <option value="">{t("catalogAllCategories")}</option>
              {categories.map((value) => <option key={value} value={value}>{categoryName(value, t)} ({categoryCountMap.get(value) ?? 0})</option>)}
            </select>
          </label>
          {(distinctYears.length > 1 || Boolean(selectedYear)) && (
            <label className="catalog-year-select">
              <span className="sr-only">{t("catalogFilterYear")}</span>
              <select
                aria-label={t("catalogFilterYear")}
                value={selectedYear}
                onChange={(event) => setSelectedYear(event.target.value)}
              >
                <option value="">{t("catalogAllYears")}</option>
                {distinctYears.map((yr) => (
                  <option key={yr} value={yr}>
                    {yr} ({yearCountMap.get(yr) ?? 0})
                  </option>
                ))}
              </select>
            </label>
          )}
          <p className="catalog-match" role="status">{visible.length} / {poolSources.length} {t("catalogItems")}</p>
          {(query || selectedCategory || selectedScope || selectedTags.length > 0 || selectedYear || organization !== "all") && (
            <button
              type="button"
              className="button text-button small icon-btn"
              aria-label={t("catalogClearFilters")}
              data-tooltip={t("catalogClearFilters")}
              data-tooltip-pos="bottom-end"
              onClick={() => {setQuery(""); setSelectedCategory(""); setSelectedScope(""); setSelectedTags([]); setSelectedYear(""); setOrganization("all"); searchInput.current?.focus();}}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" aria-hidden="true" focusable="false">
                <path d="M18 6 6 18" />
                <path d="m6 6 12 12" />
              </svg>
            </button>
          )}
        </div>
      </div>
      {selectionMissing && <p role="status">{t("catalogSelectionMissing")}</p>}
      </div>
      {bannerDraftRecords.length > 0 && (
        <div className="catalog-unsaved-drafts" role="status">
          <span>{t("catalogUnsavedDrafts")}</span>
          {bannerDraftRecords.map((draftRecord) => (
            <button
              key={draftRecord.id}
              type="button"
              className="button secondary small"
              onClick={() => {
                if (libraryScope === "obsidian") {
                  onReturnToWorkspaceScope?.();
                }
                if (!visible.some((item) => item.id === draftRecord.id)) {
                  setQuery("");
                  setSelectedCategory("");
                  setSelectedScope("");
                  setSelectedTags([]);
                  setSelectedYear("");
                  setOrganization(draftRecord.data.archived === true ? "archived" : "all");
                }
                setSelectionMissing(false);
                setSelectedId(draftRecord.id);
                setReaderOpen(true);
                focusRequested.current = true;
                setViewMode("split");
              }}
            >
              {t("catalogReturnDraft")}: {text(draftRecord.data.title)}
            </button>
          ))}
        </div>
      )}
      {viewMode === "table" && (
        <div className="catalog-master-view">
          {summaryStats.groups.length > 0 && (
            <div className="catalog-category-strip" role="group" aria-label={t("catalogTableCategorySummary")}>
              <button
                type="button"
                className="catalog-category-card"
                aria-pressed={!selectedCategory && organization !== "unclassified"}
                onClick={() => {
                  setSelectedCategory("");
                  if (organization === "unclassified") setOrganization("all");
                }}
              >
                <span className="catalog-category-card-top">
                  <strong>{t("catalogAllCategories")}</strong>
                  <span className="count">{summaryStats.total}</span>
                </span>
                <span className="catalog-category-card-meta">
                  {t("catalogTableIncluded")} {summaryStats.included} · {t("catalogTableAwaiting")} {summaryStats.awaiting}
                </span>
              </button>
              {summaryStats.groups.map((group) => {
                const pressed = group.isUnclassified
                  ? organization === "unclassified" && !selectedCategory
                  : selectedCategory === group.key;
                return (
                  <button
                    type="button"
                    key={group.key}
                    className="catalog-category-card"
                    aria-pressed={pressed}
                    onClick={() => {
                      if (group.isUnclassified) {
                        setSelectedCategory("");
                        setOrganization("unclassified");
                      } else {
                        setSelectedCategory(group.key);
                        if (organization === "unclassified") setOrganization("all");
                      }
                    }}
                  >
                    <span className="catalog-category-card-top">
                      <strong>{group.isUnclassified ? t("catalogUnclassified") : categoryName(group.key, t)}</strong>
                      <span className="count">{group.total}</span>
                    </span>
                    <span className="catalog-category-card-meta">
                      {t("catalogTableIncluded")} {group.included} · {t("catalogTableAwaiting")} {group.awaiting}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
          <div className="catalog-master-bar">
            <span className="catalog-master-label">{t("catalogViewTableTip")}</span>
            <div className="catalog-master-actions">
              {exportNotice && (
                <span role="status" className={exportNotice.tone === "good" ? "small good-text" : "small bad-text"}>
                  {exportNotice.text}
                </span>
              )}
              <button
                type="button"
                className="button secondary small"
                disabled={!sortedVisible.length}
                onClick={() => {
                  setHandoffScope("filtered");
                  setHandoffOpen(true);
                }}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                  <path d="M22 2 11 13" />
                  <path d="m22 2-7 20-4-9-9-4Z" />
                </svg>
                <span>{t("handoffOpenButton")}</span>
              </button>
              <button
                type="button"
                className="button secondary small icon-btn"
                disabled={!sortedVisible.length}
                onClick={() => void copyMasterMarkdown()}
                aria-label={t("catalogTableCopyMd")}
                data-tooltip={exportNotice?.tone === "good" ? exportNotice.text : t("catalogTableCopyMd")}
                data-tooltip-pos="bottom-end"
              >
                {exportNotice?.tone === "good" ? (
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#0d6846" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                    <path d="M20 6 9 17l-5-5" />
                  </svg>
                ) : (
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                    <rect x="9" y="9" width="13" height="13" rx="2" />
                    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                  </svg>
                )}
              </button>
              <button
                type="button"
                className="button secondary small icon-btn"
                disabled={!sortedVisible.length}
                onClick={() => exportMasterCsv()}
                aria-label={t("catalogTableExportCsv")}
                data-tooltip={t("catalogTableExportCsv")}
                data-tooltip-pos="bottom-end"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                  <polyline points="7 10 12 15 17 10" />
                  <line x1="12" y1="15" x2="12" y2="3" />
                </svg>
              </button>
            </div>
          </div>
          {sortedVisible.length ? (
            <>
              <div className="catalog-master-wrap">
                <table className="catalog-master-table">
                  <thead>
                    <tr>
                      <th scope="col" className="col-key">{t("catalogKeyCol")}</th>
                      <th scope="col">
                        <button
                          type="button"
                          className="catalog-master-sort"
                          aria-pressed={sortBy === "title-asc"}
                          onClick={() => setSortBy(sortBy === "title-asc" ? "default" : "title-asc")}
                        >
                          {t("title")} {sortBy === "title-asc" ? "↑" : ""}
                        </button>
                      </th>
                      <th scope="col">
                        <button
                          type="button"
                          className="catalog-master-sort"
                          aria-pressed={sortBy === "category-asc"}
                          onClick={() => setSortBy(sortBy === "category-asc" ? "default" : "category-asc")}
                        >
                          {t("catalogCategory")} {sortBy === "category-asc" ? "↑" : ""}
                        </button>
                      </th>
                      <th scope="col">
                        <button
                          type="button"
                          className="catalog-master-sort"
                          aria-pressed={sortBy === "year-desc" || sortBy === "year-asc"}
                          onClick={() => setSortBy(sortBy === "year-desc" ? "year-asc" : "year-desc")}
                        >
                          {t("catalogYear")} {sortBy === "year-desc" ? "↓" : sortBy === "year-asc" ? "↑" : ""}
                        </button>
                      </th>
                      <th scope="col">{t("catalogCoverage")}</th>
                      <th scope="col">{t("catalogTableScreening")}</th>
                      <th scope="col">{t("catalogTableSummary")}</th>
                      <th scope="col">{t("catalogTableLink")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {displayedTable.map((record) => {
                    const authors = formatAuthors(record.data.authors);
                    const venue = text(record.data.venue) || text(record.data.journal);
                    const decision = screenedDecision(record);
                    const safeUrl = record.data.locator_kind !== "local-copy" ? safeSourceUrl(record.data.locator) : null;
                    return (
                      <tr key={record.id} data-source-id={record.id} className={selected?.id === record.id ? "is-selected" : undefined}>
                        <td>
                          <span
                            className={`cite-key-chip${readingScopeTone(record) === "full" ? " is-fulltext" : ""}`}
                          >
                            {formatShortCiteKey(record, shortCiteKeyMap)}
                          </span>
                        </td>
                        <td>
                          <button
                            type="button"
                            className="catalog-master-title"
                            data-tooltip={t("catalogTableOpenPaper")}
                            data-tooltip-pos="top-start"
                            onClick={() => selectFromNonSplitView(record)}
                          >
                            {text(record.data.title)}
                          </button>
                          {(() => {
                            const rowTags = sourceTags(record);
                            const visibleRowTags = rowTags.slice(0, 3).map((tag) => `#${tag.replace(/^#+/, "")}`);
                            const moreCount = rowTags.length - visibleRowTags.length;
                            const tagSummary = moreCount > 0 ? `${visibleRowTags.join(" · ")} · +${moreCount}` : visibleRowTags.join(" · ");
                            if (!authors && !venue && record.kind !== "library-note" && !tagSummary) return null;
                            return (
                              <span className="catalog-submeta">
                                {authors && <span>{authors}</span>}
                                {authors && (venue || record.kind === "library-note" || tagSummary) && " · "}
                                {venue && <em className="catalog-venue">{venue}</em>}
                                {venue && (record.kind === "library-note" || tagSummary) && " · "}
                                {record.kind === "library-note" && <span>{t("libraryNoteOrigin")}</span>}
                                {record.kind === "library-note" && tagSummary && " · "}
                                {tagSummary && <span className="catalog-row-tags-inline">{tagSummary}</span>}
                              </span>
                            );
                          })()}
                        </td>
                        <td>
                          <span className={`catalog-cat-pill label-tone-${classifyLabelTone(category(record))}`}>
                            <span className="gh-label-dot" aria-hidden="true" />
                            <span>{categoryName(category(record), t)}</span>
                          </span>
                        </td>
                        <td className="catalog-master-year">{text(record.data.year) || "—"}</td>
                        <td>
                          <button
                            type="button"
                            className={`scope-pill scope-${readingScopeTone(record)}`}
                            aria-pressed={selectedScope === readingScopeTone(record)}
                            data-tooltip={readingScopeTip(record, t)}
                            data-tooltip-pos="top-start"
                            onClick={() => setSelectedScope((prev) => (prev === readingScopeTone(record) ? "" : readingScopeTone(record)))}
                          >
                            {readingScope(record, t)}
                          </button>
                        </td>
                        <td>
                          {record.kind === "source" ? (
                            decision === "include" ? <span className="badge good">✓ {t("include")}</span>
                              : decision === "exclude" ? <span className="badge danger">✕ {t("exclude")}</span>
                                : <span className="badge warn">{t("catalogNeedsScreening")}</span>
                          ) : (
                            <span className="badge neutral">{t("catalogReadOnlyItem")}</span>
                          )}
                        </td>
                        <td>
                          {registeredNativeSummary(record) ? (
                            <span className="catalog-indicator good">{t("catalogNativeRegistered")}</span>
                          ) : !missingSummary(record) ? (
                            <span className="catalog-indicator accent">{t("catalogTableHasSummary")}</span>
                          ) : (
                            <span className="catalog-indicator muted">{t("catalogNeedsSummary")}</span>
                          )}
                        </td>
                        <td>
                          {safeUrl ? (
                            <a
                              className="catalog-ext-link"
                              href={safeUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              aria-label={`${t("catalogOriginalSource")}: ${text(record.data.title)}`}
                              data-tooltip={t("catalogOriginalSource")}
                              data-tooltip-pos="bottom-end"
                            >
                              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                                <path d="M15 3h6v6" />
                                <path d="M10 14 21 3" />
                                <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
                              </svg>
                            </a>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  </tbody>
                </table>
              </div>
              {sortedVisible.length > tableLimit && (
                <div className="catalog-window-footer">
                  <span className="catalog-window-count">
                    {windowCopy.showingCount(Math.min(tableLimit, sortedVisible.length), sortedVisible.length)}
                  </span>
                  <div className="catalog-window-actions">
                    <button
                      type="button"
                      className="button secondary small"
                      onClick={() =>
                        setTableLimit((limit) => Math.min(sortedVisible.length, limit + PAGE_SIZE))
                      }
                    >
                      {windowCopy.showMore(Math.min(PAGE_SIZE, sortedVisible.length - Math.min(tableLimit, sortedVisible.length)))}
                    </button>
                    <button
                      type="button"
                      className="button secondary small"
                      onClick={() => setTableLimit(sortedVisible.length)}
                    >
                      {windowCopy.showAll(sortedVisible.length)}
                    </button>
                  </div>
                </div>
              )}
            </>
          ) : (
            <div className="catalog-empty-state">
              <p className="catalog-empty">{poolSources.length ? t("catalogNoMatches") : t("noSources")}</p>
              {!allCuratedSources.length && onOpenAddTools && (
                <button type="button" className="button primary" onClick={onOpenAddTools}>
                  {t("catalogAddFirstSource")}
                </button>
              )}
            </div>
          )}
        </div>
      )}
      {viewMode === "matrix" && (
        <SynthesisMatrix
          sources={sortedVisible}
          screenings={screenings}
          claims={claims}
          locale={locale}
          selectedId={selected?.id}
          selectedTags={selectedTags}
          onToggleTag={toggleTag}
          onSelectPaper={selectFromNonSplitView}
        />
      )}
      {viewMode === "timeline" && (
        sortedVisible.length > 0 ? (
          <YearCategoryBrickChart
            records={sortedVisible}
            screenings={screenings}
            locale={locale}
            title={t("catalogTimelineTitle")}
            subtitle={t("catalogTimelineSubtitle")}
            noYearLabel={t("catalogTimelineNoYear")}
            uncategorizedLabel={t("catalogUnclassified")}
            selectedId={selected?.id ?? null}
            shortCiteKeyMap={shortCiteKeyMap}
            colorBy={timelineColorBy}
            onColorByChange={setTimelineColorBy}
            onSelectRecord={selectFromNonSplitView}
          />
        ) : (
          <div className="catalog-empty-state">
            <p className="catalog-empty">{poolSources.length ? t("catalogNoMatches") : t("noSources")}</p>
          </div>
        )
      )}
      {viewMode !== "split" &&
        selected &&
        (!inspectorDockedOpen ||
          selected.kind === "library-note" ||
          selected.data.archived === true) && (
        <section className="catalog-inline-preview" aria-label={t("catalogPreviewHint")}>
          <div className="catalog-inline-preview-head">
            <div className="catalog-inline-preview-meta">
              <span className="catalog-inline-preview-kicker">{t("catalogPreviewHint")}</span>
              <span className={`cite-key-chip${readingScopeTone(selected) === "full" ? " is-fulltext" : ""}`}>
                {formatShortCiteKey(selected, shortCiteKeyMap)}
              </span>
              <span className={`scope-pill scope-${readingScopeTone(selected)}`}>
                {readingScope(selected, t)}
              </span>
            </div>
            <button
              type="button"
              className="button secondary small"
              onClick={() => {
                setSelectionMissing(false);
                setSelectedId(selected.id);
                setReaderOpen(true);
                focusRequested.current = true;
                setViewMode("split");
              }}
            >
              {t("catalogOpenInSplit")}
            </button>
          </div>
          <h3 ref={previewHeading} tabIndex={-1}>{text(selected.data.title)}</h3>
          {(selectedAuthors || text(selected.data.year).trim() || selectedVenue) && (
            <p className="catalog-authors-line">
              {[selectedAuthors, text(selected.data.year).trim(), selectedVenue].filter(Boolean).join(" · ")}
            </p>
          )}
          {(() => {
            const excerptSource = savedSummary(selected) || workingSummary(selected)?.text || "";
            const excerpt = excerptSource.length > 280 ? `${excerptSource.slice(0, 280).trimEnd()}…` : excerptSource;
            return excerpt ? (
              <p className="catalog-inline-preview-excerpt">{excerpt}</p>
            ) : (
              <p className="small muted">{t("catalogNoSummary")}</p>
            );
          })()}
        </section>
      )}
      {viewMode === "split" && <div className="catalog-workspace">
        {!categoryHost && categoryFilters}
        <div className="catalog-list" ref={list} hidden={compact && readerOpen}>
          {visible.length ? (
            <>
              <table>
                <thead><tr><th scope="col">{t("title")}</th><th scope="col">{t("catalogYear")}</th><th scope="col">{t("catalogCategory")}</th><th scope="col">{t("catalogCoverage")}</th></tr></thead>
                <tbody>{displayedSplit.map((record, index) => {
                const authors = formatAuthors(record.data.authors);
                const venue = text(record.data.venue) || text(record.data.journal);
                const decision = screenedDecision(record);
                return (
                <tr key={record.id} data-source-id={record.id} className={selected?.id === record.id ? "is-selected" : undefined}>
                  <td><button ref={selected?.id === record.id ? selectedButton : undefined} className="catalog-title" aria-controls={detailId} aria-describedby={registeredDrafts.has(record.id) ? `${detailId}-draft-${index}` : undefined} aria-pressed={selected?.id === record.id} onClick={() => {
                    returnPosition.current = {page: window.scrollY, list: list.current?.scrollTop ?? 0};
                    setSelectionMissing(false); setReaderOpen(true); openDraftRequested.current = true;
                    if (selectedId === record.id && readerOpen) { detailHeading.current?.focus(); openDrafts(false); openDraftRequested.current = false; }
                    else { focusRequested.current = true; setSelectedId(record.id); }
                  }}>{text(record.data.title)}</button>
                    {Boolean(authors || venue || record.kind === "library-note" || matches?.get(record.id)?.length) && (
                      <span className="catalog-submeta">
                        {[authors, venue, record.kind === "library-note" ? t("libraryNoteOrigin") : null, matches?.get(record.id)?.length ? t("libraryIdentityMatch") : null].filter(Boolean).join(" · ")}
                      </span>
                    )}
                    {registeredDrafts.has(record.id) && <span id={`${detailId}-draft-${index}`} className="catalog-draft-tag">{t("catalogDraftRegistered")}</span>}</td>
                  <td className="catalog-list-year">{text(record.data.year) || "—"}</td>
                  <td><span className="catalog-list-cat" title={categoryName(category(record), t)}>{categoryName(category(record), t)}</span></td>
                  <td>
                    <span className={`cite-key-chip${readingScopeTone(record) === "full" ? " is-fulltext" : ""}`}>
                      {formatShortCiteKey(record, shortCiteKeyMap)}
                    </span>
                    <span className={`catalog-scope-text is-${readingScopeTone(record)}`}>{readingScope(record, t)}</span>
                    {record.kind === "source" && (
                      decision === "include" ? <span className="badge good catalog-item-state">✓ {t("include")}</span>
                        : decision === "exclude" ? <span className="badge danger catalog-item-state">✕ {t("exclude")}</span>
                          : <span className="badge warn catalog-item-state">{t("catalogNeedsScreening")}</span>
                    )}
                    {registeredNativeSummary(record) && <span className="catalog-indicator good">{t("catalogNativeRegistered")}</span>}
                    {missingSummary(record) && <span className="catalog-indicator muted">{t("catalogNeedsSummary")}</span>}
                  </td>
                </tr>
              );})}</tbody>
              </table>
              {visible.length > splitLimit && (
                <div className="catalog-window-footer is-split">
                  <span className="catalog-window-count">
                    {windowCopy.showingCount(Math.min(splitLimit, visible.length), visible.length)}
                  </span>
                  <div className="catalog-window-actions">
                    <button
                      type="button"
                      className="button secondary small"
                      onClick={() =>
                        setSplitLimit((limit) => Math.min(visible.length, limit + PAGE_SIZE))
                      }
                    >
                      {windowCopy.showMore(Math.min(PAGE_SIZE, visible.length - Math.min(splitLimit, visible.length)))}
                    </button>
                    <button
                      type="button"
                      className="button secondary small"
                      onClick={() => setSplitLimit(visible.length)}
                    >
                      {windowCopy.showAll(visible.length)}
                    </button>
                  </div>
                </div>
              )}
            </>
          ) : (
            <div className="catalog-empty-state">
              <p className="catalog-empty">{poolSources.length ? t("catalogNoMatches") : t("noSources")}</p>
              {!allCuratedSources.length && onOpenAddTools && (
                <button type="button" className="button primary" onClick={onOpenAddTools}>
                  {t("catalogAddFirstSource")}
                </button>
              )}
            </div>
          )}
        </div>
        <aside id={detailId} ref={reader} className="catalog-detail" aria-label={t("catalogDetail")} hidden={compact && !readerOpen}
          onKeyDown={event => {
            if (compact && event.key === "Escape" && !(event.target as Element).closest('[role="dialog"]')) {
              event.stopPropagation(); returnRequested.current = true; setReaderOpen(false);
            }
          }}>
          {selected ? <div key={selected.id} className="catalog-detail-body">
            <div className="catalog-detail-header">
            <div className="catalog-detail-top">
              {(() => {
                const identityStatus = text(selected.data.identity_status) || "unverified";
                const isUnverified = identityStatus === "unverified";
                return (
                  <div className="catalog-meta">
                    <span className={`cite-key-chip${readingScopeTone(selected) === "full" ? " is-fulltext" : ""}`}>
                      {formatShortCiteKey(selected, shortCiteKeyMap)}
                    </span>
                    <span
                      className={`scope-pill scope-${readingScopeTone(selected)} tooltip-rich`}
                      tabIndex={0}
                      data-tooltip={readingScopeTip(selected, t)}
                      data-tooltip-pos="bottom-start"
                    >
                      {readingScope(selected, t)}
                    </span>
                    <span className="catalog-meta-inline">
                      <span>{text(selected.data.year) || "—"}</span>
                      <span aria-hidden="true"> · </span>
                      <span>{categoryName(category(selected), t)}</span>
                      <span aria-hidden="true"> · </span>
                      <span
                        className={isUnverified ? "tooltip-rich" : undefined}
                        tabIndex={isUnverified ? 0 : undefined}
                        data-tooltip={isUnverified ? t("unverifiedTip") : undefined}
                        data-tooltip-pos={isUnverified ? "bottom-end" : undefined}
                      >
                        {statusLabel(identityStatus, t)}
                      </span>
                    </span>
                  </div>
                );
              })()}
              <div className="catalog-detail-actions">
                {onCurate && !note && selected.data.archived !== true && (
                  <button
                    type="button"
                    className="button text-button small icon-btn catalog-archive-btn"
                    aria-label={t("catalogArchiveSource")}
                    data-tooltip={t("catalogArchiveSource")}
                    data-tooltip-pos="bottom-end"
                    disabled={Boolean(curationState[selected.id]?.saving)}
                    onClick={() => {
                      void runArchiveToggle(selected.id, true);
                    }}
                  >
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                      <polyline points="3 6 5 6 21 6" />
                      <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                    </svg>
                  </button>
                )}
                <button
                  type="button"
                  className="button secondary small"
                  onClick={() => {
                    setHandoffScope("selected");
                    setHandoffOpen(true);
                  }}
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                    <path d="M22 2 11 13" />
                    <path d="m22 2-7 20-4-9-9-4Z" />
                  </svg>
                  <span>{t("handoffOpenPaperButton")}</span>
                </button>
                <button
                  type="button"
                  className="button text-button small icon-btn catalog-back"
                  aria-label={t("catalogBackToList")}
                  data-tooltip={t("catalogBackToList")}
                  data-tooltip-pos="bottom-end"
                  onClick={() => {
                    if (compact) { returnRequested.current = true; setReaderOpen(false); }
                    else { selectedButton.current?.focus(); }
                  }}
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                    <path d="m15 18-6-6 6-6" />
                  </svg>
                </button>
              </div>
            </div>
            <h3 ref={detailHeading} tabIndex={-1}>{text(selected.data.title)}</h3>
            {(selectedAuthors || selectedVenue || selected.data.locator_kind !== "local-copy") && (
              <p className="catalog-authors-line">
                {[selectedAuthors, selectedVenue].filter(Boolean).join(" · ")}
                {(selectedAuthors || selectedVenue) && selected.data.locator_kind !== "local-copy" && selected.data.locator ? " · " : ""}
                {selected.data.locator_kind !== "local-copy" && <SourceLink locator={selected.data.locator} title={t("catalogOriginalSource")} />}
              </p>
            )}
            {projectId && !note && !pageSuspended && libraryScope !== "obsidian" && (
              <DoiComparison projectId={projectId} source={selected} locale={locale} />
            )}
            {(sourceTags(selected).length > 0 || (onCurate && !note)) && (
              <div className="catalog-detail-tags">
                {sourceTags(selected).map((tag) => (
                  <button
                    key={tag}
                    type="button"
                    className={`tag-chip tag-chip-btn label-tone-${classifyLabelTone(tag)}`}
                    aria-pressed={isTagSelected(tag)}
                    onClick={() => toggleTag(tag)}
                  >
                    <GitHubLabelText label={tag} />
                  </button>
                ))}
                {onCurate && !note && (
                  <button
                    type="button"
                    className="tag-edit-link"
                    onClick={() => setCurationOpen(true)}
                  >
                    + {t("catalogEditLabels")}
                  </button>
                )}
              </div>
            )}
            {(() => {
              const selectedCiteKey = citeKeyMap.get(selected.id) ?? makeCiteKey(selected, 0);
              return (
                <div className="catalog-cite-bar" role="group" aria-label={t("citeQuickLabel")}>
                  <span className="catalog-cite-kicker">
                    {t("citeQuickLabel")}: <code>{formatInTextCitation(selected)}</code>
                  </span>
                  <div className="catalog-cite-actions">
                    <button
                      type="button"
                      className="cite-bar-btn"
                      onClick={() => void copyCitationText(selected.id, "apa", formatApaReference(selected))}
                    >
                      {citeCopiedText === `${selected.id}:apa` ? `✓ ${t("citeCopied")}` : t("citeCopyApa")}
                    </button>
                    <button
                      type="button"
                      className="cite-bar-btn"
                      onClick={() => void copyCitationText(selected.id, "bib", buildBibtexExport([selected], citeKeyMap))}
                    >
                      {citeCopiedText === `${selected.id}:bib` ? `✓ ${t("citeCopied")}` : t("citeCopyBib")}
                    </button>
                    <button
                      type="button"
                      className="cite-bar-btn"
                      onClick={() => void copyCitationText(selected.id, "key", formatPandocCite(selected, 0, selectedCiteKey))}
                    >
                      {citeCopiedText === `${selected.id}:key` ? `✓ ${t("citeCopied")}` : t("citeCopyKey")}
                    </button>
                    <details className="cite-export-disclosure">
                      <summary>{t("citeExportMenu")}</summary>
                      <div className="cite-export-menu">
                        <button
                          type="button"
                          className="cite-bar-btn"
                          onClick={() => {
                            const blob = new Blob([buildBibtexExport([selected], citeKeyMap)], { type: "application/x-bibtex;charset=utf-8" });
                            const url = URL.createObjectURL(blob);
                            const a = document.createElement("a");
                            a.href = url;
                            a.download = `${selectedCiteKey.replace(/[^a-z0-9_-]/gi, "") || "citation"}.bib`;
                            document.body.appendChild(a);
                            a.click();
                            a.remove();
                            setTimeout(() => URL.revokeObjectURL(url), 1000);
                          }}
                        >
                          ↓ {t("citeDownloadBib")}
                        </button>
                        <button
                          type="button"
                          className="cite-bar-btn"
                          onClick={() => {
                            const blob = new Blob([buildRisExport([selected])], { type: "application/x-research-info-systems;charset=utf-8" });
                            const url = URL.createObjectURL(blob);
                            const a = document.createElement("a");
                            a.href = url;
                            a.download = `${selectedCiteKey.replace(/[^a-z0-9_-]/gi, "") || "citation"}.ris`;
                            document.body.appendChild(a);
                            a.click();
                            a.remove();
                            setTimeout(() => URL.revokeObjectURL(url), 1000);
                          }}
                        >
                          ↓ {t("citeDownloadRis")}
                        </button>
                      </div>
                    </details>
                    {note && (() => {
                      const vName = resolveObsidianVaultName(
                        workspace,
                        liveIntegrations,
                        snapshotVaultLabel !== undefined ? snapshotVaultLabel : text(selected.data.vault_label) || null,
                      );
                      const uri = buildObsidianUri(vName, text(selected.data.note_path));
                      return uri ? (
                        <a className="cite-bar-btn" href={uri} rel="noopener noreferrer">
                          {t("obsidianOpenApp")} ↗
                        </a>
                      ) : null;
                    })()}
                  </div>
                  {citeCopyError && (
                    <span role="alert" className="small bad-text">
                      {citeCopyError}
                    </span>
                  )}
                </div>
              );
            })()}
            {!curationOpen && curationState[selected.id]?.error !== undefined && curationState[selected.id]?.error !== null && (
              <ErrorMessage error={curationState[selected.id]!.error} t={t} />
            )}
            </div>
            {selected.data.archived === true && onCurate && (
              <div className="catalog-unsaved-drafts" role="status">
                <span>{t("catalogArchivedNotice")}</span>
                <button
                  type="button"
                  className="button primary small"
                  disabled={Boolean(curationState[selected.id]?.saving)}
                  onClick={() => {
                    void runArchiveToggle(selected.id, false);
                  }}
                >
                  {t("catalogRestoreSource")}
                </button>
              </div>
            )}
            {note && <p className="catalog-missing">{t("libraryReadOnly")}</p>}
            {!note && <div className="catalog-triage-bar">
              <details className="catalog-screening">
                <summary title={t("catalogScreeningHelp")}>
                  <span>{t("catalogScreening")}</span>
                  <span className={`badge ${selectedDecision === "include" ? "good" : selectedDecision === "exclude" ? "danger" : "warn"}`}>
                    {selectedDecision === "include" ? `✓ ${t("include")}` : selectedDecision === "exclude" ? `✕ ${t("exclude")}` : t("catalogNeedsScreening")}
                  </span>
                </summary>
                {latest && <div className="catalog-saved-screening" role="status"><strong>{statusLabel(text(latest.data.decision), t)}</strong><ReadText value={text(latest.data.rationale)} /></div>}
                <MutationForm key={selected.id} t={t} submit={t("catalogSaveScreening")} fields={[
                  {name:"decision",label:t("decision"),options:[{value:"include",label:t("include")},{value:"exclude",label:t("exclude")}]},
                  {name:"rationale",label:t("rationale"),textarea:true},
                ]} onSubmit={(data) => onScreen(selected.id, String(data.get("decision")), String(data.get("rationale")))} />
              </details>
              {onCurate && (() => {
                const sourceId = selected.id;
                const entry = curationState[sourceId];
                const selectedDraft = entry?.draft ?? baseCurationDraft(selected);
                const selectedDraftDirty = isDraftDirty(entry?.draft);
                const selectedSaving = Boolean(entry?.saving);
                return (
                <details className="catalog-screening catalog-curation" open={curationOpen}>
                  <summary
                    onClick={(event) => {
                      event.preventDefault();
                      setCurationOpen((open) => !open);
                    }}
                  >
                    <span>{t("catalogEditMeta")}</span>
                    <span className="catalog-curation-badges">
                      {selectedDraftDirty && <span className="badge warn">{t("catalogMetaUnsaved")}</span>}
                      <span className={`catalog-cat-pill label-tone-${classifyLabelTone(category(selected))}`}>
                        <span className="gh-label-dot" aria-hidden="true" />
                        <span>{categoryName(category(selected), t)}</span>
                      </span>
                    </span>
                  </summary>
                  {curationOpen && (
                    <SourceCurationForm
                        key={sourceId}
                        draft={selectedDraft}
                        dirty={selectedDraftDirty}
                        busy={selectedSaving}
                        saved={Boolean(entry?.saved) && !selectedDraftDirty}
                        error={entry?.error}
                        categories={categories}
                        t={t}
                        onChange={(next) => {
                          setCurationState((prev) => {
                            if (prev[sourceId]?.saving) return prev;
                            return {
                              ...prev,
                              [sourceId]: { ...prev[sourceId], draft: next, saved: false, error: undefined },
                            };
                          });
                        }}
                        onDiscard={() => {
                          setCurationState((prev) => {
                            const current = prev[sourceId];
                            if (current?.saving) return prev;
                            const { [sourceId]: _, ...rest } = prev;
                            return rest;
                          });
                        }}
                        onSave={async (payload) => {
                          if (entry?.saving) return;
                          const submittedDraft = entry?.draft;
                          setCurationState((prev) => ({
                            ...prev,
                            [sourceId]: { ...prev[sourceId], saving: true, saved: false, error: undefined },
                          }));
                          try {
                            await onCurate(sourceId, payload);
                            setCurationState((prev) => {
                              const current = prev[sourceId];
                              if (current?.draft === submittedDraft) {
                                return { ...prev, [sourceId]: { saving: false, saved: true } };
                              }
                              return { ...prev, [sourceId]: { ...current, saving: false, saved: false } };
                            });
                          } catch (failure) {
                            setCurationState((prev) => ({
                              ...prev,
                              [sourceId]: { ...prev[sourceId], saving: false, saved: false, error: failure },
                            }));
                          }
                        }}
                      />
                  )}
                </details>
                );
              })()}
            {projectId && selected.kind === "source" && (() => {
              const targetSourceId = selected.id;
              const currentLinkPath = linkPathsBySource[targetSourceId] ?? "";
              const targetBusy = Boolean(linkBusyBySource[targetSourceId]);
              const targetDone = Boolean(linkDoneBySource[targetSourceId]);
              const targetError = Object.hasOwn(linkErrorsBySource, targetSourceId)
                ? linkErrorsBySource[targetSourceId]
                : null;
              return (
              <div className="catalog-screening catalog-link-evidence">
                <button
                  type="button"
                  className="catalog-advanced-toggle"
                  aria-expanded={linkOpen}
                  onClick={() => setLinkOpen((open) => !open)}
                >
                  {t("linkFullTextTitle")}
                </button>
                {linkOpen && (
                  <form
                    className="catalog-advanced-body"
                    onSubmit={async (event) => {
                      event.preventDefault();
                      if (targetBusy) return;
                      const trimmed = currentLinkPath.trim();
                      if (!/\.(md|txt|pdf)$/i.test(trimmed)) {
                        setLinkErrorsBySource((prev) => ({
                          ...prev,
                          [targetSourceId]: t("linkFullTextBadExt"),
                        }));
                        setLinkDoneBySource((prev) => ({
                          ...prev,
                          [targetSourceId]: false,
                        }));
                        return;
                      }
                      setLinkBusyBySource((prev) => ({ ...prev, [targetSourceId]: true }));
                      setLinkErrorsBySource((prev) => {
                        if (!Object.hasOwn(prev, targetSourceId)) return prev;
                        const next = { ...prev };
                        delete next[targetSourceId];
                        return next;
                      });
                      setLinkDoneBySource((prev) => ({ ...prev, [targetSourceId]: false }));
                      try {
                        await api(`/projects/${segment(projectId)}/artifacts`, {
                          path: trimmed,
                          role: "evidence",
                          source_record_id: targetSourceId,
                        });
                        setLinkPathsBySource((prev) => {
                          const next = { ...prev };
                          delete next[targetSourceId];
                          return next;
                        });
                        setLinkDoneBySource((prev) => ({ ...prev, [targetSourceId]: true }));
                        await onEvidenceLinked?.();
                      } catch (failure) {
                        setLinkErrorsBySource((prev) => ({
                          ...prev,
                          [targetSourceId]: failure,
                        }));
                      } finally {
                        setLinkBusyBySource((prev) => ({ ...prev, [targetSourceId]: false }));
                      }
                    }}
                  >
                    <p className="small muted">{t("linkFullTextHelp")}</p>
                    <div className="field">
                      <label htmlFor={`link-ev-${detailId}-${targetSourceId}`}>
                        {t("linkFullTextPath")}
                      </label>
                      <input
                        id={`link-ev-${detailId}-${targetSourceId}`}
                        type="text"
                        placeholder="sources/paper.md"
                        value={currentLinkPath}
                        onChange={(event) => {
                          const val = event.target.value;
                          setLinkPathsBySource((prev) => ({ ...prev, [targetSourceId]: val }));
                          setLinkErrorsBySource((prev) => {
                            if (!Object.hasOwn(prev, targetSourceId)) return prev;
                            const next = { ...prev };
                            delete next[targetSourceId];
                            return next;
                          });
                          setLinkDoneBySource((prev) => ({ ...prev, [targetSourceId]: false }));
                        }}
                      />
                    </div>
                    <div className="button-row">
                      <button
                        type="submit"
                        className="button secondary small"
                        disabled={targetBusy || !currentLinkPath.trim()}
                      >
                        {targetBusy ? t("linkFullTextSaving") : t("linkFullTextAction")}
                      </button>
                    </div>
                    {targetError !== null &&
                      (typeof targetError === "string" ? (
                        <p role="alert" className="error">{targetError}</p>
                      ) : (
                        <ErrorMessage error={targetError} t={t} />
                      ))}
                    {targetDone && (
                      <p role="status" className="saved-note">
                        ✓ {t("linkFullTextDone")}
                      </p>
                    )}
                  </form>
                )}
              </div>
              );
            })()}
            </div>}
            {!note && registeredNativeSummary(selected) && (
              <NativeSummaryReader record={rawSourceById.get(selected.id) ?? selected} scope={draftScope ? {...draftScope, active: draftScope.active && viewMode === "split" && (!compact || readerOpen)} : undefined} t={t} exportable />
            )}
            {(() => {
              const absText = typeof selected.data.abstract === "string" ? selected.data.abstract.trim() : "";
              const notesText = typeof selected.data.summary === "string" ? selected.data.summary.trim() : "";
              if (absText && notesText && absText !== notesText) {
                return (
                  <>
                    <section>
                      <h4>{t("catalogMyNotes")}</h4>
                      <ReadText value={notesText} />
                    </section>
                    <section className="catalog-original-abstract-toggle">
                      <button
                        type="button"
                        className="button secondary small"
                        aria-expanded={showOriginalAbstract}
                        onClick={() => setShowOriginalAbstract((v) => !v)}
                      >
                        {t("librarySavedAbstract")}
                      </button>
                      {showOriginalAbstract && <ReadText value={absText} />}
                    </section>
                  </>
                );
              }
              const headingKey = note || (absText && !notesText)
                ? "librarySavedAbstract"
                : notesText
                  ? "catalogMyNotes"
                  : "catalogSavedSummary";
              return (
                <section>
                  <h4>{t(headingKey)}</h4>
                  {summary ? <ReadText value={summary} /> : <p className="catalog-missing">{t(registeredNativeSummary(selected) ? "catalogNoSeparateSummary" : "catalogNoSummary")}</p>}
                </section>
              );
            })()}
            <SavedWorkingSummary record={rawSourceById.get(selected.id) ?? selected} t={t}/>
            {selected.kind === "source" && onCurate && !registeredDrafts.has(selected.id) && (() => {
              const sourceId = selected.id;
              const draftVal = Object.hasOwn(manualNotesDrafts, sourceId)
                ? manualNotesDrafts[sourceId]
                : savedSummary(selected);
              const isSaving = Boolean(manualNotesSaving[sourceId]);
              const isSaved = Boolean(manualNotesSaved[sourceId]) && !Object.hasOwn(manualNotesDrafts, sourceId);
              const noteErr = manualNotesError[sourceId];
              return (
                <div className="catalog-manual-notes">
                  <button
                    type="button"
                    className="button secondary small"
                    aria-expanded={manualNotesOpen}
                    onClick={() => setManualNotesOpen((open) => !open)}
                  >
                    {t("catalogEditNotes")}
                  </button>
                  {manualNotesOpen && (
                    <div className="catalog-manual-notes-body">
                      <textarea
                        aria-label={t("catalogEditNotes")}
                        placeholder={t("catalogNotesPlaceholder")}
                        rows={4}
                        maxLength={20000}
                        disabled={isSaving}
                        value={draftVal}
                        onChange={(e) => {
                          const nextVal = e.target.value;
                          setManualNotesDrafts((prev) => ({ ...prev, [sourceId]: nextVal }));
                          setManualNotesSaved((prev) => ({ ...prev, [sourceId]: false }));
                          setManualNotesError((prev) => ({ ...prev, [sourceId]: undefined }));
                        }}
                      />
                      <div className="catalog-curation-actions">
                        <button
                          type="button"
                          className="button primary small"
                          disabled={isSaving}
                          onClick={async () => {
                            if (isSaving) return;
                            setManualNotesSaving((prev) => ({ ...prev, [sourceId]: true }));
                            setManualNotesSaved((prev) => ({ ...prev, [sourceId]: false }));
                            setManualNotesError((prev) => ({ ...prev, [sourceId]: undefined }));
                            try {
                              await onCurate(sourceId, { summary: draftVal });
                              setManualNotesDrafts((prev) => {
                                const { [sourceId]: _, ...rest } = prev;
                                return rest;
                              });
                              setManualNotesSaving((prev) => ({ ...prev, [sourceId]: false }));
                              setManualNotesSaved((prev) => ({ ...prev, [sourceId]: true }));
                            } catch (failure) {
                              setManualNotesSaving((prev) => ({ ...prev, [sourceId]: false }));
                              setManualNotesError((prev) => ({ ...prev, [sourceId]: failure }));
                            }
                          }}
                        >
                          {isSaving ? t("saving") : t("catalogSaveNotes")}
                        </button>
                      </div>
                      {noteErr !== undefined && noteErr !== null && <ErrorMessage error={noteErr} t={t} />}
                      {isSaved && (
                        <p role="status" className="saved-note">
                          ✓ {t("saved")}
                        </p>
                      )}
                    </div>
                  )}
                </div>
              );
            })()}
            {registeredDrafts.has(selected.id) && <div className="catalog-draft-entry"><p className="small">{t("catalogDraftHelp")}</p>
              <button type="button" className="button secondary small" onClick={() => openDrafts()}>{t("catalogOpenDrafts")}</button></div>}
            {!note && <div ref={observationReader}>{observationText ? <SourceObservations record={rawSourceById.get(selected.id) ?? selected} context={observationText} t={t} /> :
              <ObservationPreview record={rawSourceById.get(selected.id) ?? selected} scope={observationRead ? {...observationRead, active: observationRead.active && viewMode === "split" && (!compact || readerOpen)} : undefined} t={t} />}</div>}
            <section><h4>{t("catalogRelevance")}</h4>{text(selected.data.relevance) ? <ReadText value={text(selected.data.relevance)} /> : <p className="small muted">{t("catalogNoRelevance")}</p>}</section>
            <section aria-label={t("catalogOrganizationState")}>
              <h4>{t("catalogOrganizationState")}</h4>
              <ul className="catalog-state-pills">
                {!category(selected) && <li className="badge warn">{t("catalogNeedsCategory")}</li>}
                {registeredNativeSummary(selected) && <li className="badge good">{t("catalogNativeRegistered")}</li>}
                {missingSummary(selected) && <li className="badge neutral">{t("catalogNeedsSummary")}</li>}
                <li className="badge neutral">{note ? t("catalogReadOnlyItem") : screened(selected) ? t("catalogScreeningRecorded") : t("catalogNeedsScreening")}</li>
              </ul>
            </section>
            <section><h4>{t("catalogSource")}</h4>
              <p className="small muted">{text(selected.data.reading_level_note) || t("catalogScopeHelp")}</p>
              {selected.data.locator_kind === "local-copy" && <p className="small">{t("intakeLocalLocator")}</p>}
              {text(selected.data.doi) && <p className="small">DOI: <code className="catalog-doi-code">{text(selected.data.doi)}</code></p>}
              {note && <><p className="small">{t("libraryNotePath")}: <code>{text(selected.data.note_path)}</code></p><p className="small">{t("libraryMetadataStatus")}: {selected.data.metadata_status === "available" ? t("libraryAvailable") : t("libraryUnavailableMetadata")}</p>{text(selected.data.saved_reading_status) && <p className="small">{t("librarySavedStatus")}: {text(selected.data.saved_reading_status)}</p>}</>}
              {Boolean(matches?.get(selected.id)?.length) && <div className="catalog-missing"><strong>{t("libraryIdentityMatch")}</strong><p>{t("libraryMatchHelp")}</p><ul>{matches!.get(selected.id)!.map((other) => <li key={other.id}>{text(other.data.title)} · {other.kind === "library-note" ? t("libraryNoteOrigin") : t("libraryWorkspaceOrigin")}{other.kind === "library-note" && <><br /><code>{text(other.data.note_path)}</code></>}</li>)}</ul></div>}
              {text(selected.data.publication_version) && <p className="small">{text(selected.data.publication_version)}</p>}
              <details className="catalog-provenance"><summary>{t("catalogProvenance")}</summary><p>{note ? t("libraryNoteOrigin") : text(selected.data.batch_id) || t("catalogUnknownOrigin")}</p>{Array.isArray(selected.data.prior_batch_matches) && selected.data.prior_batch_matches.length > 0 && <p>{t("catalogPriorMatch")}</p>}</details>
            </section>
            <details className="catalog-tool-use"><summary>{t("catalogToolUse")}</summary><dl>
              <dt>Zotero</dt><dd>{(() => {
                const probe = liveIntegrations?.zotero;
                if (probe) {
                  return t(
                    probe.status === "connected_local_and_web"
                      ? "integrationZoteroConnectedBoth"
                      : probe.status === "connected_web"
                        ? "integrationZoteroConnectedWeb"
                        : probe.status === "connected_local"
                          ? "integrationZoteroConnectedLocal"
                          : probe.status === "auth_failed"
                            ? "integrationZoteroAuthFailed"
                            : probe.status === "missing_credentials"
                              ? "integrationZoteroMissingCreds"
                              : "integrationZoteroUnreachable",
                  );
                }
                const localCap = liveIntegrations?.credentials ?? workspace?.capabilities?.local_integrations;
                return t(localCap?.zotero_configured ? "catalogZoteroConfigured" : "catalogZoteroUnavailable");
              })()}</dd>
              <dt>Obsidian</dt><dd>{(() => {
                if (note) return t("catalogObsidianReadOnly");
                if (liveIntegrations?.obsidian) {
                  return obsidianStatusLabel(liveIntegrations.obsidian, t);
                }
                return t(
                  workspace?.capabilities?.obsidian_validation?.status === "available"
                    ? "catalogObsidianConfigured"
                    : "catalogObsidianUnavailable",
                );
              })()}</dd>
              <dt>NotebookLM</dt><dd>{(() => {
                const probe = liveIntegrations?.notebooklm;
                if (probe) {
                  return t(
                    probe.status === "authenticated"
                      ? "catalogNlmAuthenticated"
                      : probe.status === "expired"
                        ? "catalogNlmExpired"
                        : "catalogNlmUnavailable",
                  );
                }
                const localCap = liveIntegrations?.credentials ?? workspace?.capabilities?.local_integrations;
                return t(localCap?.nlm_state_present ? "catalogNlmStatePresent" : "catalogNlmUnavailable");
              })()}</dd>
            </dl></details>
            {!note && <button className="button secondary small catalog-source-tools" onClick={() => onPrepare(rawSourceById.get(selected.id) ?? selected)}>{t("catalogSourceTools")}</button>}
          </div> : <p>{t("catalogSelectSource")}</p>}
        </aside>
      </div>}
      {editorRecords.length > 0 && (
        <div
          className="catalog-working-summaries"
          hidden={viewMode !== "split" || (compact && !readerOpen)}
        >
          {editorRecords.map((rec) => {
            const rawRec = rawSourceById.get(rec.id) ?? rawWorkspaceSourceById.get(rec.id) ?? rec;
            const isCurrent = rec.id === selected?.id;
            const editorActive = Boolean(draftScope?.active && viewMode === "split" && (!compact || readerOpen) && isCurrent);
            const editorSuspended = Boolean(
              !isCurrent ||
                ((!compact || readerOpen) &&
                  (viewMode !== "split" || (pageSuspended && draftScope?.active === false))),
            );
            return (
              <div key={rec.id} hidden={!isCurrent}>
                <WorkingSummaryEditor
                  record={rawRec}
                  scope={draftScope ? { ...draftScope, active: editorActive } : undefined}
                  suspended={editorSuspended}
                  observationDrafts={observationDrafts}
                  onObservationDraftChange={handleObservationDraftChange}
                  onOpen={() => {
                    setSelectedId(rec.id);
                    handleSummarySessionChange(true, rec.id);
                    setReaderOpen(true);
                  }}
                  onSessionChange={handleSummarySessionChange}
                  t={t}
                  onSaved={onWorkingSummarySaved}
                />
              </div>
            );
          })}
        </div>
      )}
      {handoffOpen && !pageSuspended && (
        <AgentHandoffModal
          open={handoffOpen}
          initialScope={handoffScope}
          selectedRecord={selected}
          filteredRecords={sortedVisible}
          screenings={new Map(allCuratedSources.map((record) => [record.id, screenedDecision(record)]))}
          screeningRecords={screenings}
          projectId={projectId}
          projectTitle={projectTitle}
          projectRevision={projectRevision}
          workspace={workspace}
          liveIntegrations={liveIntegrations}
          citeKeyMap={citeKeyMap}
          locale={locale}
          t={t}
          onClose={() => setHandoffOpen(false)}
          onCreateHandoffTask={onCreateHandoffTask}
          onNavigateReview={onNavigateReview}
          onOpenSetup={onOpenSetup}
          onCopyMasterMarkdown={copyMasterMarkdown}
          onExportMasterCsv={exportMasterCsv}
        />
      )}
    </section>
  );
}
