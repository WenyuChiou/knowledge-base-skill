import { useId, useMemo, useRef, useState } from "react";
import { buildShortCiteKeyMap } from "./citations";
import { pickLocale } from "./i18n";
import {
  asChartText,
  effectiveDecision,
  exportSvgElement,
  latestScreeningDecisionMap,
  localizedCategoryLabel,
  recordCategoryKey,
  recordScopeTone,
} from "./chartHelpers";
import { type ScopeTone } from "./LiteratureLibrary";
import { deferPanel } from "./deferPanel";
import { LiteratureVisualCharts } from "./VisualInsights";
import { YearCategoryBrickChart } from "./YearCategoryBrickChart";
import type { Locale, Page, ResearchRecord } from "./types";

const ResearchFlowSankey = deferPanel(
  () => import("./ResearchFlowSankey").then((module) => module.ResearchFlowSankey),
);

export interface PrismaFlowDiagramProps {
  allSources: ResearchRecord[];
  screenings: ResearchRecord[];
  claims: ResearchRecord[];
  locale?: Locale;
}

interface PrismaCopy {
  title: string;
  sub: string;
  exportSvg: string;
  exportAria: string;
  copyMd: string;
  copied: string;
  copyFailed: string;
  recordsIdentified: (n: number) => string;
  notesSeparated: (n: number) => string;
  curatedSources: (n: number) => string;
  screenedTotal: (n: number, pending: number) => string;
  excludedTotal: (n: number) => string;
  includedTotal: (n: number, full: number) => string;
  citedTotal: (n: number) => string;
  topReasonsLabel: string;
  archivedNote: (n: number) => string;
  mdStage: string;
  mdCount: string;
}

const PRISMA_COPY: Record<Locale, PrismaCopy> = {
  "zh-TW": {
    title: "PRISMA 系統性篩選流程自動統計",
    sub: "依工作區收錄文獻與篩選紀錄即時計算各階段數量。",
    exportSvg: "匯出 SVG",
    exportAria: "匯出 PRISMA 篩選流程圖 SVG",
    copyMd: "複製 Markdown",
    copied: "已複製！",
    copyFailed: "複製失敗",
    recordsIdentified: (n: number) => `工作區收錄總數：${n}`,
    notesSeparated: (n: number) => `閱讀筆記：${n}`,
    curatedSources: (n: number) => `待審精選來源：${n}`,
    screenedTotal: (n: number, pending: number) => `已完成篩選：${n}（待審 ${pending}）`,
    excludedTotal: (n: number) => `已排除：${n}`,
    includedTotal: (n: number, full: number) => `納入合成：${n}（全文 ${full}）`,
    citedTotal: (n: number) => `納入證據主張：${n}`,
    topReasonsLabel: "主要排除原因",
    archivedNote: (n: number) => `已封存：${n}`,
    mdStage: "階段",
    mdCount: "篇數",
  },
  "zh-CN": {
    title: "PRISMA 系统筛选流程自动统计",
    sub: "根据工作区收录文献与筛选记录实时计算各阶段数量。",
    exportSvg: "导出 SVG",
    exportAria: "导出 PRISMA 筛选流程图 SVG",
    copyMd: "复制 Markdown",
    copied: "已复制！",
    copyFailed: "复制失败",
    recordsIdentified: (n: number) => `工作区收录总数：${n}`,
    notesSeparated: (n: number) => `阅读笔记：${n}`,
    curatedSources: (n: number) => `待审精选文献：${n}`,
    screenedTotal: (n: number, pending: number) => `已完成筛选：${n}（待审 ${pending}）`,
    excludedTotal: (n: number) => `已排除：${n}`,
    includedTotal: (n: number, full: number) => `纳入合成：${n}（全文 ${full}）`,
    citedTotal: (n: number) => `关联证据主张：${n}`,
    topReasonsLabel: "主要排除原因",
    archivedNote: (n: number) => `已归档：${n}`,
    mdStage: "阶段",
    mdCount: "篇数",
  },
  en: {
    title: "PRISMA Screening & Synthesis Flow",
    sub: "Automatically tallied from workspace sources, triage decisions, and cited claims.",
    exportSvg: "Export SVG",
    exportAria: "Export PRISMA Flow Diagram SVG",
    copyMd: "Copy Markdown",
    copied: "Copied!",
    copyFailed: "Copy failed",
    recordsIdentified: (n: number) => `Workspace records: ${n}`,
    notesSeparated: (n: number) => `Library notes: ${n}`,
    curatedSources: (n: number) => `Curated sources assessed: ${n}`,
    screenedTotal: (n: number, pending: number) => `Screened: ${n} (${pending} awaiting)`,
    excludedTotal: (n: number) => `Excluded: ${n}`,
    includedTotal: (n: number, full: number) => `Included in synthesis: ${n} (${full} full-text)`,
    citedTotal: (n: number) => `Grounded in Evidence claims: ${n}`,
    topReasonsLabel: "Top exclusion rationales",
    archivedNote: (n: number) => `Archived: ${n}`,
    mdStage: "Stage",
    mdCount: "Count",
  },
};

export function PrismaFlowDiagram({
  allSources,
  screenings,
  claims,
  locale = "en",
}: PrismaFlowDiagramProps) {
  const c = pickLocale(locale, PRISMA_COPY);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [copyStatus, setCopyStatus] = useState<"idle" | "copied" | "failed">("idle");

  const stats = useMemo(() => {
    const active = allSources.filter((s) => s.data.archived !== true);
    const archivedCount = allSources.length - active.length;
    const notesCount = active.filter((s) => s.kind !== "source").length;
    const curatedSources = active.filter((s) => s.kind === "source");
    const screeningMap = latestScreeningDecisionMap(screenings);

    let included = 0;
    let includedFull = 0;
    let excluded = 0;
    let awaiting = 0;
    const reasonCounts = new Map<string, number>();

    for (const s of curatedSources) {
      const dec = effectiveDecision(s, screeningMap);
      if (dec === "include") {
        included++;
        if (recordScopeTone(s) === "full") includedFull++;
      } else if (dec === "exclude") {
        excluded++;
        const reason = asChartText(screeningMap.get(s.id)?.data.rationale).trim();
        if (reason) reasonCounts.set(reason, (reasonCounts.get(reason) ?? 0) + 1);
      } else {
        awaiting++;
      }
    }

    const citedIds = new Set<string>();
    for (const claim of claims) {
      if (Array.isArray(claim.data.source_ids)) {
        for (const sid of claim.data.source_ids) {
          const id = asChartText(sid).trim();
          if (id) citedIds.add(id);
        }
      }
    }
    const citedIncluded = curatedSources.filter(
      (s) => effectiveDecision(s, screeningMap) === "include" && citedIds.has(s.id),
    ).length;

    const topReasons = [...reasonCounts.entries()]
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .slice(0, 2);

    return {
      totalActive: active.length,
      archivedCount,
      notesCount,
      sourcesCount: curatedSources.length,
      decidedCount: included + excluded,
      awaiting,
      included,
      includedFull,
      excluded,
      citedIncluded,
      topReasons,
    };
  }, [allSources, screenings, claims]);

  const copyMarkdownSummary = async () => {
    const md = [
      `## ${c.title}`,
      "",
      `| ${c.mdStage} | ${c.mdCount} |`,
      `| --- | ---: |`,
      `| ${c.recordsIdentified(stats.totalActive)} | ${stats.totalActive} |`,
      `| ${c.curatedSources(stats.sourcesCount)} | ${stats.sourcesCount} |`,
      `| ${c.screenedTotal(stats.decidedCount, stats.awaiting)} | ${stats.decidedCount} |`,
      `| ${c.excludedTotal(stats.excluded)} | ${stats.excluded} |`,
      `| ${c.includedTotal(stats.included, stats.includedFull)} | ${stats.included} |`,
      `| ${c.citedTotal(stats.citedIncluded)} | ${stats.citedIncluded} |`,
    ].join("\n");
    try {
      if (typeof navigator.clipboard?.writeText !== "function") {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(md);
      setCopyStatus("copied");
      window.setTimeout(() => setCopyStatus("idle"), 1800);
    } catch {
      setCopyStatus("failed");
      window.setTimeout(() => setCopyStatus("idle"), 2400);
    }
  };

  return (
    <section className="prisma-shell" aria-label={c.title}>
      <div className="sankey-header">
        <div>
          <h3>{c.title}</h3>
          <p className="sankey-sub">{c.sub}</p>
        </div>
        <div className="sankey-controls">
          <button
            type="button"
            className="button secondary small"
            onClick={() => void copyMarkdownSummary()}
          >
            {copyStatus === "copied" ? c.copied : copyStatus === "failed" ? c.copyFailed : c.copyMd}
          </button>
          <button
            type="button"
            className="button secondary small"
            aria-label={c.exportAria}
            onClick={() =>
              exportSvgElement(svgRef.current, "research-hub-prisma-flow.svg")
            }
          >
            {c.exportSvg}
          </button>
        </div>
      </div>

      <div className="prisma-canvas-wrap">
        <svg
          ref={svgRef}
          className="prisma-svg"
          viewBox="0 0 820 278"
          role="img"
          aria-label={c.title}
        >
          {/* Box 1: Identified */}
          <rect x="20" y="16" width="360" height="44" rx="8" className="prisma-box is-neutral" />
          <text x="36" y="43" className="prisma-box-text">
            {c.recordsIdentified(stats.totalActive)}
          </text>

          <line x1="200" y1="60" x2="200" y2="82" className="prisma-arrow" />
          <line x1="380" y1="38" x2="440" y2="38" className="prisma-arrow" />

          {/* Side Box 1: Notes + Archived */}
          <rect x="440" y="16" width="360" height="44" rx="8" className="prisma-box is-muted" />
          <text x="456" y="43" className="prisma-box-text">
            {`${c.notesSeparated(stats.notesCount)}${
              stats.archivedCount > 0 ? ` · ${c.archivedNote(stats.archivedCount)}` : ""
            }`}
          </text>

          {/* Box 2: Assessed */}
          <rect x="20" y="82" width="360" height="44" rx="8" className="prisma-box is-accent" />
          <text x="36" y="109" className="prisma-box-text">
            {c.screenedTotal(stats.decidedCount, stats.awaiting)}
          </text>

          <line x1="200" y1="126" x2="200" y2="148" className="prisma-arrow" />
          <line x1="380" y1="104" x2="440" y2="104" className="prisma-arrow" />

          {/* Side Box 2: Excluded */}
          <rect x="440" y="82" width="360" height="62" rx="8" className="prisma-box is-danger" />
          <text x="456" y="106" className="prisma-box-text">
            {c.excludedTotal(stats.excluded)}
          </text>
          <text x="456" y="128" className="prisma-box-sub">
            {stats.topReasons.length > 0
              ? `${c.topReasonsLabel}: ${stats.topReasons
                  .map(([r, n]) => `${r.length > 22 ? `${r.slice(0, 21)}…` : r} (${n})`)
                  .join("; ")}`
              : "—"}
          </text>

          {/* Box 3: Included */}
          <rect x="20" y="148" width="360" height="44" rx="8" className="prisma-box is-good" />
          <text x="36" y="175" className="prisma-box-text">
            {c.includedTotal(stats.included, stats.includedFull)}
          </text>

          <line x1="200" y1="192" x2="200" y2="214" className="prisma-arrow" />

          {/* Box 4: Grounded in Claims */}
          <rect x="20" y="214" width="360" height="44" rx="8" className="prisma-box is-primary" />
          <text x="36" y="241" className="prisma-box-text">
            {c.citedTotal(stats.citedIncluded)}
          </text>
        </svg>
      </div>
    </section>
  );
}

export interface TopicLandscapeChartProps {
  allSources: ResearchRecord[];
  screenings: ResearchRecord[];
  claims: ResearchRecord[];
  locale?: Locale;
  onSelectCategory?: (category: string) => void;
}

interface LandscapeCopy {
  title: string;
  sub: string;
  colTopic: string;
  colTotal: string;
  colFull: string;
  colCited: string;
  colStatus: string;
  gapTag: string;
  healthyTag: string;
  empty: string;
}

const LANDSCAPE_COPY: Record<Locale, LandscapeCopy> = {
  "zh-TW": {
    title: "主題涵蓋矩陣與證據空白偵測",
    sub: "圓點大小反映該主題文獻數；醒目標註「證據空白區」代表文獻已收錄 2 篇以上，卻尚無全文解讀或證據主張引用。",
    colTopic: "研究主題",
    colTotal: "收錄總數",
    colFull: "全文解讀",
    colCited: "已連結主張",
    colStatus: "狀態",
    gapTag: "證據空白區",
    healthyTag: "支撐完整",
    empty: "尚無主題資料可供繪製矩陣。",
  },
  "zh-CN": {
    title: "主题覆盖矩阵与证据空白检测",
    sub: "圆点大小反映该主题文献数量；高亮标注「证据空白区」表示已收录至少 2 篇文献，但尚无全文精读或证据主张引用。",
    colTopic: "研究主题",
    colTotal: "收录总数",
    colFull: "全文精读",
    colCited: "已关联主张",
    colStatus: "状态",
    gapTag: "证据空白区",
    healthyTag: "支撑完整",
    empty: "暂无主题数据可用于绘制覆盖矩阵。",
  },
  en: {
    title: "Topic Coverage & Evidence White-Space Matrix",
    sub: "Bubble size tracks cohort volume; highlighted rows flag topics with >= 2 papers that lack full-text reading or Evidence claim grounding.",
    colTopic: "Topic",
    colTotal: "Papers",
    colFull: "Full-text",
    colCited: "Cited",
    colStatus: "Status",
    gapTag: "Evidence gap",
    healthyTag: "Grounded",
    empty: "Add sources to inspect topic coverage gaps.",
  },
};

export function TopicLandscapeChart({
  allSources,
  screenings,
  claims,
  locale = "en",
  onSelectCategory,
}: TopicLandscapeChartProps) {
  const c = pickLocale(locale, LANDSCAPE_COPY);

  const rows = useMemo(() => {
    const active = allSources.filter((s) => s.data.archived !== true);
    const screeningMap = latestScreeningDecisionMap(screenings);
    const citedIds = new Set<string>();
    for (const claim of claims) {
      if (Array.isArray(claim.data.source_ids)) {
        for (const sid of claim.data.source_ids) {
          const id = asChartText(sid).trim();
          if (id) citedIds.add(id);
        }
      }
    }

    const byCat = new Map<
      string,
      { key: string; label: string; total: number; full: number; cited: number; included: number }
    >();
    for (const r of active) {
      const rawCat = recordCategoryKey(r) || "__unclassified__";
      let entry = byCat.get(rawCat);
      if (!entry) {
        entry = {
          key: rawCat,
          label: localizedCategoryLabel(rawCat, locale),
          total: 0,
          full: 0,
          cited: 0,
          included: 0,
        };
        byCat.set(rawCat, entry);
      }
      entry.total++;
      if (recordScopeTone(r) === "full") entry.full++;
      if (citedIds.has(r.id)) entry.cited++;
      if (effectiveDecision(r, screeningMap) === "include") entry.included++;
    }

    return [...byCat.values()]
      .sort((a, b) => {
        if (a.key === "__unclassified__") return 1;
        if (b.key === "__unclassified__") return -1;
        return b.total - a.total || a.label.localeCompare(b.label);
      })
      .slice(0, 8);
  }, [allSources, screenings, claims, locale]);

  const maxCount = Math.max(1, ...rows.map((r) => r.total));

  return (
    <section className="landscape-shell" aria-label={c.title}>
      <div className="sankey-header">
        <div>
          <h3>{c.title}</h3>
          <p className="sankey-sub">{c.sub}</p>
        </div>
      </div>

      {rows.length > 0 ? (
        <div className="vr-matrix-wrap">
          <table className="vr-matrix-table landscape-table">
            <thead>
              <tr>
                <th scope="col" className="vr-matrix-col-paper">
                  {c.colTopic}
                </th>
                <th scope="col" className="vr-matrix-col-center">
                  {c.colTotal}
                </th>
                <th scope="col" className="vr-matrix-col-center">
                  {c.colFull}
                </th>
                <th scope="col" className="vr-matrix-col-center">
                  {c.colCited}
                </th>
                <th scope="col" className="vr-matrix-col-center">
                  {c.colStatus}
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const isGap = row.total >= 2 && (row.full === 0 || row.cited === 0);
                const radius = (count: number) =>
                  count <= 0 ? 4 : Math.round(7 + Math.sqrt(count / maxCount) * 11);
                return (
                  <tr key={row.key} className={isGap ? "is-whitespace-gap" : undefined}>
                    <td>
                      <button
                        type="button"
                        className="vr-matrix-paper-btn"
                        onClick={() => onSelectCategory?.(row.key)}
                      >
                        {row.label}
                      </button>
                    </td>
                    <td className="vr-matrix-col-center">
                      <span
                        className="landscape-bubble is-total"
                        style={{
                          width: `${radius(row.total) * 2}px`,
                          height: `${radius(row.total) * 2}px`,
                        }}
                        title={`${row.label}: ${row.total}`}
                      >
                        {row.total}
                      </span>
                    </td>
                    <td className="vr-matrix-col-center">
                      <span
                        className={`landscape-bubble${row.full === 0 ? " is-zero" : " is-full"}`}
                        style={{
                          width: `${radius(row.full) * 2}px`,
                          height: `${radius(row.full) * 2}px`,
                        }}
                      >
                        {row.full}
                      </span>
                    </td>
                    <td className="vr-matrix-col-center">
                      <span
                        className={`landscape-bubble${row.cited === 0 ? " is-zero" : " is-cited"}`}
                        style={{
                          width: `${radius(row.cited) * 2}px`,
                          height: `${radius(row.cited) * 2}px`,
                        }}
                      >
                        {row.cited}
                      </span>
                    </td>
                    <td className="vr-matrix-col-center">
                      <span className={`vr-risk-badge ${isGap ? "is-warn" : "is-ok"}`}>
                        {isGap ? c.gapTag : c.healthyTag}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="brick-empty-note">{c.empty}</p>
      )}
    </section>
  );
}

export interface SmartVisualStudioProps {
  sources: ResearchRecord[];
  allSources: ResearchRecord[];
  screenings: ResearchRecord[];
  claims: ResearchRecord[];
  outlines: ResearchRecord[];
  locale?: Locale;
  selectedYear?: string;
  onSelectYear: (year: string) => void;
  onSelectScope: (scope?: ScopeTone, organization?: "included" | "excluded" | "unscreened") => void;
  onSelectCategory?: (category: string) => void;
  onNavigateLiterature: () => void;
  onNavigate: (page: Page) => void;
  onSelectPaper?: (source: ResearchRecord) => void;
}

type StudioTab = "overview" | "bricks" | "sankey" | "prisma";

interface StudioCopy {
  studioLabel: string;
  tabOverview: string;
  tabBricks: string;
  tabSankey: string;
  tabPrisma: string;
}

const STUDIO_COPY: Record<Locale, StudioCopy> = {
  "zh-TW": {
    studioLabel: "智慧研究圖表工作室",
    tabOverview: "年份與篩選總覽",
    tabBricks: "年份主題積木牆",
    tabSankey: "證據流向圖 (Sankey)",
    tabPrisma: "PRISMA 與空白矩陣",
  },
  "zh-CN": {
    studioLabel: "智能研究图表工作台",
    tabOverview: "年份与筛选总览",
    tabBricks: "年份主题积木墙",
    tabSankey: "研究流向图 (Sankey)",
    tabPrisma: "PRISMA 与空白矩阵",
  },
  en: {
    studioLabel: "Smart Research Visual Studio",
    tabOverview: "Overview & Coverage",
    tabBricks: "Year x Category Bricks",
    tabSankey: "Evidence Flow (Sankey)",
    tabPrisma: "PRISMA & Topic Matrix",
  },
};

export function SmartVisualStudio({
  sources,
  allSources,
  screenings,
  claims,
  outlines,
  locale = "en",
  selectedYear,
  onSelectYear,
  onSelectScope,
  onSelectCategory,
  onNavigateLiterature,
  onNavigate,
  onSelectPaper,
}: SmartVisualStudioProps) {
  const c = pickLocale(locale, STUDIO_COPY);
  const [activeTab, setActiveTab] = useState<StudioTab>("overview");
  const baseId = useId();
  const tabOrder: readonly StudioTab[] = ["overview", "bricks", "sankey", "prisma"];
  const studioShortCiteKeyMap = useMemo(
    () => buildShortCiteKeyMap(allSources.length ? allSources : sources),
    [allSources, sources],
  );

  return (
    <section className="vr-studio-shell" aria-label={c.studioLabel}>
      <div className="vr-studio-header">
        <span className="vr-studio-eyebrow">{c.studioLabel}</span>
        <div className="vr-studio-tabs" role="tablist" aria-label={c.studioLabel}>
          {(
            [
              ["overview", c.tabOverview],
              ["bricks", c.tabBricks],
              ["sankey", c.tabSankey],
              ["prisma", c.tabPrisma],
            ] as const
          ).map(([tabKey, label], idx) => (
            <button
              key={tabKey}
              id={`${baseId}-tab-${tabKey}`}
              type="button"
              role="tab"
              aria-selected={activeTab === tabKey}
              aria-controls={`${baseId}-panel-${tabKey}`}
              tabIndex={activeTab === tabKey ? 0 : -1}
              className={`vr-studio-tab${activeTab === tabKey ? " is-active" : ""}`}
              onClick={() => setActiveTab(tabKey)}
              onKeyDown={(ev) => {
                if (ev.key === "ArrowRight") {
                  ev.preventDefault();
                  const next = tabOrder[(idx + 1) % tabOrder.length];
                  setActiveTab(next);
                  document.getElementById(`${baseId}-tab-${next}`)?.focus();
                } else if (ev.key === "ArrowLeft") {
                  ev.preventDefault();
                  const prev = tabOrder[(idx - 1 + tabOrder.length) % tabOrder.length];
                  setActiveTab(prev);
                  document.getElementById(`${baseId}-tab-${prev}`)?.focus();
                }
              }}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {activeTab === "overview" && (
        <div
          id={`${baseId}-panel-overview`}
          role="tabpanel"
          aria-labelledby={`${baseId}-tab-overview`}
        >
          <LiteratureVisualCharts
            sources={sources}
            screenings={screenings}
            locale={locale}
            selectedYear={selectedYear}
            onSelectYear={onSelectYear}
            onSelectScope={onSelectScope}
            onNavigateLiterature={onNavigateLiterature}
          />
        </div>
      )}

      {activeTab === "bricks" && (
        <div
          id={`${baseId}-panel-bricks`}
          role="tabpanel"
          aria-labelledby={`${baseId}-tab-bricks`}
          className="vr-studio-panel"
        >
          <YearCategoryBrickChart
            records={sources}
            screenings={screenings}
            locale={locale}
            shortCiteKeyMap={studioShortCiteKeyMap}
            onSelectRecord={(rec) => {
              if (onSelectPaper) onSelectPaper(rec);
              else onNavigateLiterature();
            }}
          />
        </div>
      )}

      {activeTab === "sankey" && (
        <div
          id={`${baseId}-panel-sankey`}
          role="tabpanel"
          aria-labelledby={`${baseId}-tab-sankey`}
          className="vr-studio-panel"
        >
          <ResearchFlowSankey
            allSources={allSources}
            screenings={screenings}
            claims={claims}
            outlines={outlines}
            locale={locale}
            onSelectCategory={onSelectCategory}
            onSelectScope={onSelectScope}
            onNavigate={onNavigate}
          />
        </div>
      )}

      {activeTab === "prisma" && (
        <div
          id={`${baseId}-panel-prisma`}
          role="tabpanel"
          aria-labelledby={`${baseId}-tab-prisma`}
          className="vr-studio-panel vr-studio-prisma-stack"
        >
          <PrismaFlowDiagram
            allSources={allSources}
            screenings={screenings}
            claims={claims}
            locale={locale}
          />
          <TopicLandscapeChart
            allSources={allSources}
            screenings={screenings}
            claims={claims}
            locale={locale}
            onSelectCategory={onSelectCategory}
          />
        </div>
      )}
    </section>
  );
}
