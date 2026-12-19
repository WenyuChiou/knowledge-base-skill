import { searchModifier } from "./WorkspaceIcon";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { buildBibtexExport } from "./AgentHandoffModal";
import { classifyLabelTone, GitHubLabelText } from "./BrandIcons";
import {
  buildApaBibliography,
  buildCiteKeyMap,
  buildShortCiteKeyMap,
  formatApaReference,
  formatPandocCite,
  formatShortCiteKey,
  makeCiteKey,
} from "./citations";
import { acquireModalBackgroundLock } from "./CommandPalette";
import { SourceLink } from "./components";
import type { Translate } from "./i18n";
import {
  applySourceCurations,
  categoryName,
  latestScreeningMap,
  readingScopeTone,
  screeningDecisionFor,
  sourceCategory,
  sourceTags,
} from "./LiteratureLibrary";
import type { Locale, Page, ProjectDetail, ResearchRecord } from "./types";
import { computeResearchBlindSpots } from "./VisualInsights";
import { workingSummary } from "./WorkingSummaryEditor";
import "./inspectorRail.css";

export type InspectorTab = "focus" | "pinboard" | "pulse";

const asText = (value: unknown): string =>
  typeof value === "string" || typeof value === "number" ? String(value) : "";

function savedSummaryText(record: ResearchRecord): string {
  const inline = [record.data.summary, record.data.abstract].find(
    (v): v is string => typeof v === "string" && Boolean(v.trim()),
  );
  return inline || workingSummary(record)?.text || "";
}

function scopeLabel(record: ResearchRecord, t: Translate): string {
  const tone = readingScopeTone(record);
  if (tone === "full") return t("catalogFullTextDeclared");
  if (tone === "abstract") return t("catalogAbstractOnly");
  if (tone === "metadata") return t("catalogMetadataOnly");
  return t("catalogUnknownScope");
}

export interface WorkstationInspectorRailProps {
  open: boolean;
  docked?: boolean;
  readerPaneActive?: boolean;
  onSwitchToTable?: () => void;
  projectId: string;
  detail: ProjectDetail | null;
  focusedSourceId: string | null;
  onSelectSource: (sourceId: string) => void;
  pinnedSourceIds: string[];
  onTogglePin: (sourceId: string) => void;
  onClearPins: () => void;
  onQuickScreen: (
    sourceId: string,
    decision: "include" | "exclude" | "unscreened",
    rationale: string,
  ) => Promise<void>;
  onOpenInReader: (record: ResearchRecord) => void;
  onNavigate: (page: Page, focusId?: string) => void;
  onOpenShortcuts?: () => void;
  onClose: () => void;
  hiddenByFilter?: boolean;
  onRevealSource?: (sourceId: string) => void;
  locale?: Locale;
  t: Translate;
}

export function WorkstationInspectorRail({
  open,
  docked = false,
  readerPaneActive = false,
  onSwitchToTable,
  projectId,
  detail,
  focusedSourceId,
  onSelectSource,
  pinnedSourceIds,
  onTogglePin,
  onClearPins,
  onQuickScreen,
  onOpenInReader,
  onNavigate,
  onOpenShortcuts,
  onClose,
  hiddenByFilter = false,
  onRevealSource,
  locale = "en",
  t,
}: WorkstationInspectorRailProps) {
  const [activeTab, setActiveTab] = useState<InspectorTab>("focus");
  const [screeningBusy, setScreeningBusy] = useState(false);
  const [copyStatus, setCopyStatus] = useState<string | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);

  const titleId = useId();
  const sheetRef = useRef<HTMLElement | null>(null);
  const backdropRef = useRef<HTMLDivElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const prevOpenRef = useRef(false);
  const tabRefs = useRef<Record<InspectorTab, HTMLButtonElement | null>>({
    focus: null,
    pinboard: null,
    pulse: null,
  });

  const allCuratedSources = useMemo<ResearchRecord[]>(() => {
    if (!detail || detail.project.id !== projectId) return [];
    const raw = detail.records.filter((r) => r.kind === "source");
    const cur = detail.records.filter((r) => r.kind === "source_curation");
    return applySourceCurations(raw, cur);
  }, [detail, projectId]);

  const activeSources = useMemo<ResearchRecord[]>(
    () => allCuratedSources.filter((r) => r.data.archived !== true),
    [allCuratedSources],
  );

  const screenings = useMemo(
    () => (detail?.records ?? []).filter((r) => r.kind === "screening"),
    [detail],
  );
  const claims = useMemo(
    () => (detail?.records ?? []).filter((r) => r.kind === "claim"),
    [detail],
  );

  const citeKeyMap = useMemo(() => buildCiteKeyMap(allCuratedSources), [allCuratedSources]);
  const shortKeyMap = useMemo(() => buildShortCiteKeyMap(allCuratedSources), [allCuratedSources]);
  const screeningMap = useMemo(() => latestScreeningMap(screenings), [screenings]);
  const sourceById = useMemo(
    () => new Map(activeSources.map((s) => [s.id, s])),
    [activeSources],
  );

  const focusedSource = useMemo<ResearchRecord | null>(() => {
    if (focusedSourceId === null) return null;
    return sourceById.get(focusedSourceId) ?? null;
  }, [focusedSourceId, sourceById]);

  const pinnedRecords = useMemo(
    () =>
      pinnedSourceIds
        .map((id) => sourceById.get(id))
        .filter((item): item is ResearchRecord => Boolean(item)),
    [pinnedSourceIds, sourceById],
  );

  const linkedClaims = useMemo(() => {
    if (!focusedSource) return [];
    return claims.filter(
      (c) =>
        Array.isArray(c.data.source_ids) &&
        c.data.source_ids.some((sid) => String(sid) === focusedSource.id),
    );
  }, [claims, focusedSource]);

  const blindSpots = useMemo(
    () => computeResearchBlindSpots(activeSources, screenings, claims),
    [activeSources, screenings, claims],
  );

  const staleCount = useMemo(() => {
    const staleSummary = detail?.stale_impact;
    if (!staleSummary?.has_stale) return 0;
    return staleSummary.stale_count;
  }, [detail?.stale_impact]);

  // Manage modal lifecycle and focus restoration only when rendered as modal sheet.
  useEffect(() => {
    const isSheetOpen = open && !docked;
    if (isSheetOpen && !prevOpenRef.current) {
      previousFocusRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
    } else if (!isSheetOpen && prevOpenRef.current) {
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && prev.isConnected) {
        queueMicrotask(() => {
          if (prev.isConnected) prev.focus();
        });
      }
    }
    prevOpenRef.current = isSheetOpen;
  }, [open, docked]);

  useEffect(() => {
    if (!open || docked) return;
    const release = acquireModalBackgroundLock(backdropRef.current);
    const frame = requestAnimationFrame(() => closeBtnRef.current?.focus());
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        const dialogs = document.querySelectorAll('[role="dialog"]');
        if (dialogs.length > 1 && dialogs[dialogs.length - 1] !== sheetRef.current) {
          return;
        }
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("keydown", onKeyDown, true);
      release();
    };
  }, [open, docked, onClose]);

  useEffect(() => {
    setCopyStatus(null);
    setCopyError(null);
  }, [projectId, focusedSource?.id, activeTab]);

  if (!open) return null;

  async function copyValue(token: string, value: string) {
    setCopyError(null);
    if (!navigator.clipboard?.writeText) {
      setCopyError(t("handoffCopyFailed"));
      return;
    }
    try {
      await navigator.clipboard.writeText(value);
      setCopyStatus(token);
      window.setTimeout(() => {
        setCopyStatus((cur) => (cur === token ? null : cur));
      }, 1800);
    } catch {
      setCopyError(t("handoffCopyFailed"));
    }
  }

  async function triggerQuickScreen(
    sourceId: string,
    decision: "include" | "exclude" | "unscreened",
    rationale: string,
  ) {
    if (screeningBusy) return;
    setScreeningBusy(true);
    try {
      await onQuickScreen(sourceId, decision, rationale);
    } finally {
      setScreeningBusy(false);
    }
  }

  const tabs: { id: InspectorTab; label: string; count?: number }[] = [
    { id: "focus", label: t("inspectorTabFocus") },
    { id: "pinboard", label: t("inspectorTabPinboard"), count: pinnedRecords.length },
    {
      id: "pulse",
      label: t("inspectorTabPulse"),
      count:
        blindSpots.abstractOnlyClaims.length +
        blindSpots.uncitedIncludedSources.length +
        staleCount,
    },
  ];

  const handleTabKeyDown = (event: React.KeyboardEvent, idx: number) => {
    let nextIdx = idx;
    if (event.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
    else if (event.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
    else if (event.key === "Home") nextIdx = 0;
    else if (event.key === "End") nextIdx = tabs.length - 1;
    else return;
    event.preventDefault();
    const target = tabs[nextIdx].id;
    setActiveTab(target);
    tabRefs.current[target]?.focus();
  };

  const focusedDecision = focusedSource
    ? screeningDecisionFor(focusedSource, screeningMap)
    : null;
  const focusedPinned = focusedSource ? pinnedSourceIds.includes(focusedSource.id) : false;
  const focusedShortKey = focusedSource ? formatShortCiteKey(focusedSource, shortKeyMap) : "";
  const focusedFullKey = focusedSource
    ? citeKeyMap.get(focusedSource.id) ?? makeCiteKey(focusedSource, 0)
    : "";
  const focusedCategory = focusedSource ? sourceCategory(focusedSource) : "";
  const focusedSummary = focusedSource ? savedSummaryText(focusedSource) : "";
  const focusedScope = focusedSource ? readingScopeTone(focusedSource) : "unknown";

  const multiPandocCites = pinnedRecords.length
    ? `[${pinnedRecords
        .map((rec, idx) => `@${citeKeyMap.get(rec.id) ?? makeCiteKey(rec, idx)}`)
        .join("; ")}]`
    : "";

  const linkedClaimsSection = (
    <section className="inspector-section">
      <h4>{t("inspectorLinkedClaims")}</h4>
      {linkedClaims.length > 0 ? (
        <ul className="inspector-link-list">
          {linkedClaims.map((claim) => (
            <li key={claim.id}>
              <button
                type="button"
                className="inspector-link-btn"
                onClick={() => {
                  if (!docked) onClose();
                  onNavigate("evidence", `record-${claim.id}`);
                }}
              >
                <span className="inspector-link-text">
                  {asText(claim.data.text) || claim.id}
                </span>
                <span aria-hidden="true">→</span>
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="small muted">{t("inspectorNoLinkedClaims")}</p>
      )}
    </section>
  );

  const content = (
    <>
      <header className="inspector-header">
        <div className="inspector-title-group">
          <span className="inspector-dot" aria-hidden="true" />
          <h2 id={titleId} className="inspector-title">
            {t("inspectorTitle")}
          </h2>
        </div>
        <div className="inspector-header-actions">
          {onOpenShortcuts && (
            <button
              type="button"
              className="button text-button small icon-btn"
              onClick={onOpenShortcuts}
              aria-label={t("shortcutsOpen")}
              data-tooltip={t("shortcutsOpen")}
              data-tooltip-pos="bottom-end"
            >
              ?
            </button>
          )}
          <button
            ref={closeBtnRef}
            type="button"
            className="button text-button small icon-btn"
            onClick={onClose}
            aria-label={t("inspectorClose")}
            data-tooltip={t("inspectorClose")}
            data-tooltip-pos="bottom-end"
          >
            ✕
          </button>
        </div>
      </header>

      <div className="inspector-tablist" role="tablist" aria-label={t("inspectorTitle")}>
        {tabs.map((tab, idx) => {
          const selected = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              ref={(el) => {
                tabRefs.current[tab.id] = el;
              }}
              type="button"
              role="tab"
              aria-selected={selected}
              tabIndex={selected ? 0 : -1}
              className={`inspector-tab${selected ? " is-active" : ""}`}
              onClick={() => setActiveTab(tab.id)}
              onKeyDown={(e) => handleTabKeyDown(e, idx)}
            >
              <span>{tab.label}</span>
              {typeof tab.count === "number" && tab.count > 0 && (
                <span className="inspector-tab-count">{tab.count}</span>
              )}
            </button>
          );
        })}
      </div>

      <div className="inspector-body" lang={locale}>
        {activeTab === "focus" && (
          <div role="tabpanel" aria-label={t("inspectorTabFocus")} className="inspector-pane">
            {focusedSource ? (
              <>
                {hiddenByFilter && (
                  <div className="notice" role="status">
                    <span>{t("inspectorHiddenByFilter")}</span>
                    {onRevealSource && (
                      <button
                        type="button"
                        className="button secondary small"
                        onClick={() => onRevealSource(focusedSource.id)}
                      >
                        {t("inspectorShowInReader")}
                      </button>
                    )}
                  </div>
                )}
                {docked && readerPaneActive ? (
                <>
                  <div className="inspector-reader-sync">
                    <p className="inspector-reader-sync-title">{t("inspectorReaderSyncTitle")}</p>
                    <p className="inspector-reader-sync-body">{t("inspectorReaderSyncBody")}</p>
                    <div className="inspector-reader-sync-actions">
                      <button
                        type="button"
                        className={`button small inspector-pin-btn${focusedPinned ? " is-pinned" : " secondary"}`}
                        aria-pressed={focusedPinned}
                        onClick={() => onTogglePin(focusedSource.id)}
                      >
                        {focusedPinned ? `★ ${t("inspectorPinned")}` : `☆ ${t("inspectorPin")}`}{" "}
                        <kbd className="inspector-kbd" aria-hidden="true">p</kbd>
                      </button>
                      {onSwitchToTable && (
                        <button
                          type="button"
                          className="button secondary small"
                          onClick={onSwitchToTable}
                        >
                          {t("inspectorSwitchToTable")}
                        </button>
                      )}
                    </div>
                  </div>
                  {linkedClaimsSection}
                </>
              ) : (
                <>
                  <div className="inspector-triage-sticky" role="group" aria-label={t("catalogScreening")}>
                  <button
                    type="button"
                    className={`button small${focusedDecision === "include" ? " primary" : " secondary"}`}
                    disabled={screeningBusy || hiddenByFilter}
                    aria-pressed={focusedDecision === "include"}
                    onClick={() =>
                      void triggerQuickScreen(
                        focusedSource.id,
                        "include",
                        "Inspector quick triage: include",
                      )
                    }
                  >
                    <span aria-hidden="true">✓ </span>{t("include")} <kbd className="inspector-kbd" aria-hidden="true">i</kbd>
                  </button>
                  <button
                    type="button"
                    className={`button small${focusedDecision === "exclude" ? " primary" : " secondary"}`}
                    disabled={screeningBusy || hiddenByFilter}
                    aria-pressed={focusedDecision === "exclude"}
                    onClick={() =>
                      void triggerQuickScreen(
                        focusedSource.id,
                        "exclude",
                        "Inspector quick triage: exclude",
                      )
                    }
                  >
                    <span aria-hidden="true">✕ </span>{t("exclude")} <kbd className="inspector-kbd" aria-hidden="true">x</kbd>
                  </button>
                  {focusedDecision !== null && (
                    <button
                      type="button"
                      className="button text-button small"
                      disabled={screeningBusy || hiddenByFilter}
                      onClick={() =>
                        void triggerQuickScreen(
                          focusedSource.id,
                          "unscreened",
                          "Inspector triage reset",
                        )
                      }
                    >
                      ↺ {t("inspectorResetScreening")}
                    </button>
                  )}
                  <button
                    type="button"
                    className={`button small inspector-pin-btn${focusedPinned ? " is-pinned" : " secondary"}`}
                    aria-pressed={focusedPinned}
                    onClick={() => onTogglePin(focusedSource.id)}
                  >
                    {focusedPinned ? `★ ${t("inspectorPinned")}` : `☆ ${t("inspectorPin")}`}{" "}
                    <kbd className="inspector-kbd" aria-hidden="true">p</kbd>
                  </button>
                </div>

                <div className="inspector-paper-card">
                  <div className="inspector-meta-row">
                    <span
                      className={`cite-key-chip${focusedScope === "full" ? " is-fulltext" : ""}`}
                      dir="ltr"
                    >
                      {focusedShortKey}
                    </span>
                    <span className="catalog-year-pill">
                      {asText(focusedSource.data.year) || "—"}
                    </span>
                    <span className={`scope-pill scope-${focusedScope}`}>
                      {scopeLabel(focusedSource, t)}
                    </span>
                    {focusedCategory && (
                      <span
                        className={`catalog-cat-pill label-tone-${classifyLabelTone(focusedCategory)}`}
                      >
                        <span className="gh-label-dot" aria-hidden="true" />
                        <span>{categoryName(focusedCategory, t)}</span>
                      </span>
                    )}
                  </div>

                  <h3 className="inspector-paper-title">
                    {asText(focusedSource.data.title) || t("screeningSourceUntitled")}
                  </h3>

                  {(asText(focusedSource.data.authors) ||
                    Array.isArray(focusedSource.data.authors) ||
                    asText(focusedSource.data.venue) ||
                    asText(focusedSource.data.journal)) && (
                    <p className="inspector-paper-sub">
                      {[
                        Array.isArray(focusedSource.data.authors)
                          ? focusedSource.data.authors
                              .map((a) =>
                                typeof a === "string"
                                  ? a
                                  : asText((a as Record<string, unknown>)?.name ||
                                      (a as Record<string, unknown>)?.family),
                              )
                              .filter(Boolean)
                              .slice(0, 4)
                              .join(", ")
                          : asText(focusedSource.data.authors),
                        asText(focusedSource.data.venue) || asText(focusedSource.data.journal),
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                  )}

                  {sourceTags(focusedSource).length > 0 && (
                    <div className="inspector-tags">
                      {sourceTags(focusedSource).slice(0, 8).map((tag) => (
                        <span
                          key={tag}
                          className={`tag-chip label-tone-${classifyLabelTone(tag)}`}
                        >
                          <GitHubLabelText label={tag} />
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="inspector-cite-strip" role="group" aria-label={t("citeQuickLabel")}>
                    <button
                      type="button"
                      className="cite-bar-btn"
                      onClick={() =>
                        void copyValue(
                          `key:${focusedSource.id}`,
                          formatPandocCite(focusedSource, 0, focusedFullKey),
                        )
                      }
                    >
                      {copyStatus === `key:${focusedSource.id}`
                        ? `✓ ${t("citeCopied")}`
                        : t("citeCopyKey")}
                    </button>
                    <button
                      type="button"
                      className="cite-bar-btn"
                      onClick={() =>
                        void copyValue(`apa:${focusedSource.id}`, formatApaReference(focusedSource))
                      }
                    >
                      {copyStatus === `apa:${focusedSource.id}`
                        ? `✓ ${t("citeCopied")}`
                        : t("citeCopyApa")}
                    </button>
                    <button
                      type="button"
                      className="cite-bar-btn"
                      onClick={() =>
                        void copyValue(
                          `bib:${focusedSource.id}`,
                          buildBibtexExport([focusedSource], citeKeyMap),
                        )
                      }
                    >
                      {copyStatus === `bib:${focusedSource.id}`
                        ? `✓ ${t("citeCopied")}`
                        : t("citeCopyBib")}
                    </button>
                  </div>
                  {copyError && (
                    <p role="alert" className="small bad-text" style={{ margin: "4px 0 0" }}>
                      {copyError}
                    </p>
                  )}

                  <div className="inspector-reader-actions">
                    <button
                      type="button"
                      className="button secondary small"
                      onClick={() => {
                        if (!docked) onClose();
                        onOpenInReader(focusedSource);
                      }}
                    >
                      {t("inspectorOpenReader")} →
                    </button>
                    {focusedSource.data.locator_kind !== "local-copy" &&
                      asText(focusedSource.data.locator) && (
                        <SourceLink
                          locator={focusedSource.data.locator}
                          title={t("catalogOriginalSource")}
                        />
                      )}
                  </div>
                </div>

                {linkedClaimsSection}

                <section className="inspector-section inspector-prose-measure">
                  <h4>{t("catalogSavedSummary")}</h4>
                  {focusedSummary ? (
                    <p className="inspector-summary-copy">{focusedSummary}</p>
                  ) : (
                    <p className="small muted">{t("catalogNoSummary")}</p>
                  )}
                </section>
              </>
              )}
              </>
            ) : (
              <p className="small muted inspector-empty-note">{t("inspectorEmptyFocus")}</p>
            )}
          </div>
        )}

        {activeTab === "pinboard" && (
          <div role="tabpanel" aria-label={t("inspectorTabPinboard")} className="inspector-pane">
            {pinnedRecords.length > 0 ? (
              <>
                <div className="inspector-pin-toolbar">
                  <button
                    type="button"
                    className="button primary small"
                    onClick={() => void copyValue("pin-multi", multiPandocCites)}
                  >
                    {copyStatus === "pin-multi"
                      ? `✓ ${t("citeCopied")}`
                      : t("inspectorCopyMultiKey")}
                  </button>
                  <button
                    type="button"
                    className="button secondary small"
                    onClick={() =>
                      void copyValue("pin-bib", buildBibtexExport(pinnedRecords, citeKeyMap))
                    }
                  >
                    {copyStatus === "pin-bib"
                      ? `✓ ${t("citeCopied")}`
                      : t("inspectorCopyAllBib")}
                  </button>
                  <button
                    type="button"
                    className="button secondary small"
                    onClick={() => void copyValue("pin-apa", buildApaBibliography(pinnedRecords))}
                  >
                    {copyStatus === "pin-apa"
                      ? `✓ ${t("citeCopied")}`
                      : t("inspectorCopyAllApa")}
                  </button>
                  <button
                    type="button"
                    className="button text-button small"
                    onClick={onClearPins}
                  >
                    {t("inspectorClearPins")}
                  </button>
                </div>
                {copyError && (
                  <p role="alert" className="small bad-text">
                    {copyError}
                  </p>
                )}
                <ul className="inspector-pin-list">
                  {pinnedRecords.map((rec) => {
                    const isFocused = focusedSource?.id === rec.id;
                    const scope = readingScopeTone(rec);
                    return (
                      <li key={rec.id} className={`inspector-pin-item${isFocused ? " is-selected" : ""}`}>
                        <button
                          type="button"
                          className="inspector-pin-select"
                          onClick={() => {
                            onSelectSource(rec.id);
                            setActiveTab("focus");
                          }}
                        >
                          <span
                            className={`cite-key-chip${scope === "full" ? " is-fulltext" : ""}`}
                            dir="ltr"
                          >
                            {formatShortCiteKey(rec, shortKeyMap)}
                          </span>
                          <span className="inspector-pin-title">{asText(rec.data.title)}</span>
                        </button>
                        <button
                          type="button"
                          className="button text-button small icon-btn"
                          aria-label={`${t("inspectorPinned")}: ${asText(rec.data.title)}`}
                          onClick={() => onTogglePin(rec.id)}
                        >
                          ✕
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </>
            ) : (
              <p className="small muted inspector-empty-note">{t("inspectorPinEmpty")}</p>
            )}
          </div>
        )}

        {activeTab === "pulse" && (
          <div role="tabpanel" aria-label={t("inspectorTabPulse")} className="inspector-pane">
            <div className="inspector-pulse-kpis">
              <div className="inspector-pulse-kpi">
                <span className="small muted">{t("inspectorPulseScore")}</span>
                <strong>{blindSpots.robustnessScore}%</strong>
              </div>
              <div className="inspector-pulse-kpi">
                <span className="small muted">{t("inspectorPulseStale")}</span>
                <strong>{staleCount}</strong>
              </div>
            </div>

            <section className="inspector-section">
              <h4>
                {t("inspectorPulseUncited")} ({blindSpots.uncitedIncludedSources.length})
              </h4>
              {blindSpots.uncitedIncludedSources.length > 0 ? (
                <ul className="inspector-link-list">
                  {blindSpots.uncitedIncludedSources.slice(0, 6).map((src) => (
                    <li key={src.id}>
                      <button
                        type="button"
                        className="inspector-link-btn"
                        onClick={() => {
                          onSelectSource(src.id);
                          setActiveTab("focus");
                        }}
                      >
                        <span className="cite-key-chip" dir="ltr">
                          {formatShortCiteKey(src, shortKeyMap)}
                        </span>
                        <span className="inspector-link-text">{asText(src.data.title)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="small muted">{t("inspectorPulseNone")}</p>
              )}
            </section>

            <section className="inspector-section">
              <h4>
                {t("inspectorPulseAbstractClaims")} ({blindSpots.abstractOnlyClaims.length}) ·{" "}
                {t("inspectorPulseSingleClaims")} ({blindSpots.singleSourceClaims.length})
              </h4>
              {blindSpots.abstractOnlyClaims.length + blindSpots.singleSourceClaims.length > 0 ? (
                <ul className="inspector-link-list">
                  {[...blindSpots.abstractOnlyClaims, ...blindSpots.singleSourceClaims]
                    .filter((item, index, arr) => arr.findIndex((x) => x.id === item.id) === index)
                    .slice(0, 6)
                    .map((claim) => (
                      <li key={claim.id}>
                        <button
                          type="button"
                          className="inspector-link-btn"
                          onClick={() => {
                            if (!docked) onClose();
                            onNavigate("evidence", `record-${claim.id}`);
                          }}
                        >
                          <span className="inspector-link-text">
                            {asText(claim.data.text) || claim.id}
                          </span>
                          <span aria-hidden="true">→</span>
                        </button>
                      </li>
                    ))}
                </ul>
              ) : (
                <p className="small muted">{t("inspectorPulseNone")}</p>
              )}
            </section>
          </div>
        )}
      </div>
    </>
  );

  if (docked) {
    return (
      <aside className="inspector-rail is-docked" aria-label={t("inspectorAria")}>
        {content}
      </aside>
    );
  }

  return createPortal(
    <div
      ref={backdropRef}
      className="inspector-backdrop"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section
        ref={sheetRef}
        className="inspector-rail is-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        {content}
      </section>
    </div>,
    document.body,
  );
}

export interface KeyboardShortcutsModalProps {
  open: boolean;
  onClose: () => void;
  t: Translate;
}

export function KeyboardShortcutsModal({ open, onClose, t }: KeyboardShortcutsModalProps) {
  const titleId = useId();
  const backdropRef = useRef<HTMLDivElement | null>(null);
  const modalRef = useRef<HTMLElement | null>(null);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const wasOpen = useRef(false);

  useEffect(() => {
    if (open && !wasOpen.current) {
      previousFocusRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
    } else if (!open && wasOpen.current) {
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && prev.isConnected) {
        queueMicrotask(() => {
          if (prev.isConnected) prev.focus();
        });
      }
    }
    wasOpen.current = open;
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const release = acquireModalBackgroundLock(backdropRef.current);
    const frame = requestAnimationFrame(() => closeRef.current?.focus());
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" || event.key === "?") {
        const dialogs = document.querySelectorAll('[role="dialog"]');
        if (dialogs.length > 1 && dialogs[dialogs.length - 1] !== modalRef.current) {
          return;
        }
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("keydown", onKeyDown, true);
      release();
    };
  }, [open, onClose]);

  if (!open) return null;

  return createPortal(
    <div
      ref={backdropRef}
      className="shortcuts-backdrop"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section
        ref={modalRef}
        className="shortcuts-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <header className="shortcuts-modal-header">
          <h2 id={titleId}>{t("shortcutsTitle")}</h2>
          <button
            ref={closeRef}
            type="button"
            className="button text-button small icon-btn"
            aria-label={t("inspectorClose")}
            onClick={onClose}
          >
            ✕
          </button>
        </header>
        <div className="shortcuts-modal-grid">
          <div>
            <h3>{t("shortcutsGroupTriage")}</h3>
            <dl className="shortcuts-dl">
              <div>
                <dt><kbd>j</kbd> / <kbd>k</kbd></dt>
                <dd>{t("shortcutsMoveDesc")}</dd>
              </div>
              <div>
                <dt><kbd>i</kbd></dt>
                <dd>{t("shortcutsIncludeDesc")}</dd>
              </div>
              <div>
                <dt><kbd>x</kbd></dt>
                <dd>{t("shortcutsExcludeDesc")}</dd>
              </div>
              <div>
                <dt><kbd>p</kbd></dt>
                <dd>{t("shortcutsPinDesc")}</dd>
              </div>
              <div>
                <dt><kbd>c</kbd></dt>
                <dd>{t("shortcutsCopyKeyDesc")}</dd>
              </div>
            </dl>
          </div>
          <div>
            <h3>{t("shortcutsGroupNav")}</h3>
            <dl className="shortcuts-dl">
              <div>
                <dt><kbd>]</kbd></dt>
                <dd>{t("shortcutsInspectorDesc")}</dd>
              </div>
              <div>
                <dt><kbd>{searchModifier()}</kbd>+<kbd>K</kbd></dt>
                <dd>{t("shortcutsPaletteDesc")}</dd>
              </div>
              <div>
                <dt><kbd>?</kbd></dt>
                <dd>{t("shortcutsHelpDesc")}</dd>
              </div>
            </dl>
          </div>
        </div>
      </section>
    </div>,
    document.body,
  );
}
