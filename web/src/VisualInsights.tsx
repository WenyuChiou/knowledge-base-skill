import { useState } from "react";
import { pickLocale } from "./i18n";
import {
  latestScreeningMap,
  readingScopeTone,
  screeningDecisionFor,
  type ScopeTone,
} from "./LiteratureLibrary";
import type {
  Artifact,
  ClaimReviewEntry,
  DeliveryAction,
  Locale,
  Page,
  ResearchRecord,
  StageGatesSummary,
  StaleImpactSummary,
  Task,
} from "./types";
import { workingSummary } from "./WorkingSummaryEditor";

export type StageLedState = "ok" | "active" | "idle";
export type RiskSeverity = "ok" | "warn" | "danger";

const asText = (value: unknown): string =>
  typeof value === "string" || typeof value === "number" ? String(value) : "";

function resolveScreeningMap(screenings: ResearchRecord[]): Map<string, ResearchRecord> {
  return latestScreeningMap(screenings);
}

export function effectiveScreeningDecision(
  source: ResearchRecord,
  screeningMap: Map<string, ResearchRecord>,
): "include" | "exclude" | null {
  return screeningDecisionFor(source, screeningMap);
}

export function hasSavedSummaryOrAbstract(source: ResearchRecord): boolean {
  const summary = source.data.summary;
  if (typeof summary === "string" && summary.trim().length > 0) return true;
  const abstract = source.data.abstract;
  if (typeof abstract === "string" && abstract.trim().length > 0) return true;
  if (workingSummary(source)) return true;
  if (
    source.kind === "source" &&
    "native_summary_available" in source &&
    (source as unknown as Record<string, unknown>).native_summary_available === true
  ) {
    return true;
  }
  return false;
}

export function hasSavedDoi(source: ResearchRecord): boolean {
  return typeof source.data.doi === "string" && source.data.doi.trim().length > 0;
}

function claimSourceIdList(claim: ResearchRecord): string[] {
  if (!Array.isArray(claim.data.source_ids)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of claim.data.source_ids) {
    const id = asText(raw).trim();
    if (id && !seen.has(id)) {
      seen.add(id);
      out.push(id);
    }
  }
  return out;
}

// A screening decision, a link and even a full-text file are not claim assessments.
// Only explicit, current support can advance the evidence bar.
export function claimEvidenceProgress(
  claims: ResearchRecord[],
  sources: ResearchRecord[],
  staleImpact?: StaleImpactSummary | null,
  stageGates?: StageGatesSummary | null,
  reviews?: ReadonlyMap<string, ClaimReviewEntry>,
  screenings: ResearchRecord[] = [],
) {
  const byId = eligibleClaimSources(sources, resolveScreeningMap(screenings));
  const invalid = new Set([
    ...(staleImpact?.stale_claim_ids ?? []),
    ...(staleImpact?.stale_nodes ?? []).filter((n) => n.kind === "claim").map((n) => n.id),
    ...(stageGates?.claim_grounding?.violations ?? []).map((v) => v.claim_id),
  ]);
  let linked = 0;
  let supported = 0;
  let firstReviewId: string | undefined;
  let conflictId: string | undefined;
  let manualSupport = 0;
  for (const claim of claims) {
    const ids = claimSourceIdList(claim);
    const resolved = ids.map((id) => byId.get(id)).filter((s): s is ResearchRecord => !!s);
    if (resolved.length) linked++;
    const hasTextScope = resolved.some((source) => {
      const scope = readingScopeTone(source);
      return scope === "abstract" || scope === "full";
    });
    const assessments = ids.map((id) => reviews?.get(claim.id + "/" + id));
    const contested = assessments.some((a) => a?.current && a.verdict === "contradicted");
    if (contested) conflictId ??= claim.id;
    const manual = ids.length > 0 && assessments.every((a) => a?.current && a.verdict === "supported");
    const blocked = invalid.has(claim.id) || resolved.length !== ids.length;
    if (!blocked && manual) manualSupport++;
    if (blocked || assessments.some((a) => a && (!a.current || a.verdict !== "supported"))) {
      firstReviewId ??= claim.id;
      continue;
    }
    if (!hasTextScope) {
      if (!manual) firstReviewId ??= claim.id;
      continue;
    }
    if (claim.data.verification_status === "supported" &&
        resolved.every((source) => source.data.identity_status === "verified")) {
      supported++;
    } else if (!manual && (assessments.some(Boolean) || resolved.some((s) =>
      Boolean(s.data.intake) || (typeof s.data.abstract === "string" && s.data.abstract.trim())))) {
      firstReviewId ??= claim.id;
    }
  }
  return { linked, supported, manualSupport, firstReviewId: conflictId ?? firstReviewId };
}

export function eligibleClaimSources(sources: ResearchRecord[], decisions: Map<string, ResearchRecord>) {
  return new Map(sources.filter((s) =>
    s.data.archived !== true && effectiveScreeningDecision(s, decisions) !== "exclude"
  ).map((s) => [s.id, s]));
}

export interface ResearchBlindSpots {
  unlinkedClaims: ResearchRecord[];
  abstractOnlyClaims: ResearchRecord[];
  singleSourceClaims: ResearchRecord[];
  uncitedIncludedSources: ResearchRecord[];
  metadataGapSources: ResearchRecord[];
  totalClaims: number;
  includedSourceCount: number;
  robustnessScore: number;
}

/**
 * Pure zero-fetch computation of high-leverage research synthesis blind spots:
 * 1. No declared full text (including metadata-only and unknown scopes)
 * 2. Single-source fragility (claims backed by exactly 1 source)
 * 3. Uncited included cohort (sources screened as include but cited by 0 claims)
 * 4. Metadata / DOI gaps (included sources missing summary/abstract or missing DOI)
 */
export function computeResearchBlindSpots(
  sources: ResearchRecord[],
  screenings: ResearchRecord[],
  claims: ResearchRecord[],
): ResearchBlindSpots {
  const activeSources = sources.filter((s) => s.data.archived !== true);
  const screeningMap = resolveScreeningMap(screenings);
  const sourceById = eligibleClaimSources(sources, screeningMap);

  const includedSources = activeSources.filter(
    (s) => effectiveScreeningDecision(s, screeningMap) === "include",
  );

  const unlinkedClaims: ResearchRecord[] = [];
  const abstractOnlyClaims: ResearchRecord[] = [];
  const singleSourceClaims: ResearchRecord[] = [];
  const citedSourceIds = new Set<string>();

  for (const claim of claims) {
    const ids = claimSourceIdList(claim);
    const linkedSources = ids
      .map((id) => sourceById.get(id))
      .filter((s): s is ResearchRecord => Boolean(s));
    for (const id of ids) {
      citedSourceIds.add(id);
    }
    if (linkedSources.length === 0) {
      unlinkedClaims.push(claim);
      continue;
    }
    if (linkedSources.length === 1) {
      singleSourceClaims.push(claim);
    }
    const hasFullText = linkedSources.some((linked) => readingScopeTone(linked) === "full");
    if (!hasFullText) {
      abstractOnlyClaims.push(claim);
    }
  }

  const uncitedIncludedSources = includedSources.filter((s) => !citedSourceIds.has(s.id));
  const metadataGapSources = includedSources.filter(
    (s) => !hasSavedSummaryOrAbstract(s) || !hasSavedDoi(s),
  );

  let robustnessScore = 0;
  if (claims.length > 0) {
    const rUnlinked = claims.length > 0 ? unlinkedClaims.length / claims.length : 0;
    const rAbstract = claims.length > 0 ? abstractOnlyClaims.length / claims.length : 0;
    const rSingle = claims.length > 0 ? singleSourceClaims.length / claims.length : 0;
    const rUncited =
      includedSources.length > 0 ? uncitedIncludedSources.length / includedSources.length : 0;
    const rMeta =
      includedSources.length > 0 ? metadataGapSources.length / includedSources.length : 0;

    const penalty =
      rUnlinked * 65 + rAbstract * 35 + rSingle * 20 + rUncited * 25 + rMeta * 20;
    robustnessScore = Math.max(0, Math.min(100, Math.round(100 - penalty)));
  }

  return {
    unlinkedClaims,
    abstractOnlyClaims,
    singleSourceClaims,
    uncitedIncludedSources,
    metadataGapSources,
    totalClaims: claims.length,
    includedSourceCount: includedSources.length,
    robustnessScore,
  };
}

interface VisualInsightsCopy {
  stepperAria: string;
  stage1: string;
  stage1Sub: string;
  stage2: string;
  stage2Sub: string;
  stage3: string;
  stage3Sub: string;
  stage4: string;
  stage4Sub: string;
  papersUnit: (n: number) => string;
  fullTextSub: (n: number) => string;
  includedRatio: (inc: number, total: number) => string;
  claimsRatio: (linked: number, total: number) => string;
  manuscriptReady: string;
  manuscriptRegistered: string;
  manuscriptAuthorityBound: string;
  manuscriptNeedsReview: string;
  manuscriptStaleAfterDelivery: string;
  manuscriptSections: (n: number) => string;
  manuscriptPending: string;
  chartsAria: string;
  yearChartTitle: string;
  yearChartHint: string;
  legendFull: string;
  legendPartial: string;
  undatedBadge: (n: number) => string;
  noYearData: string;
  yearBarAria: (year: string, total: number, full: number) => string;
  donutTitle: string;
  donutCenterLabel: string;
  scopeFull: string;
  scopeAbstract: string;
  scopeMeta: string;
  scopeUnknown: string;
  triageIncluded: string;
  triagePending: string;
  triageExcluded: string;
  noSourcesYet: string;
  radarTitle: string;
  radarSub: string;
  robustnessLabel: string;
  statusHealthy: string;
  statusCaution: (n: number) => string;
  statusHighRisk: (n: number) => string;
  qUnlinkedTitle: string;
  qUnlinkedDesc: string;
  qAbstractTitle: string;
  qAbstractDesc: string;
  qSingleTitle: string;
  qSingleDesc: string;
  qUncitedTitle: string;
  qUncitedDesc: string;
  qMetaTitle: string;
  qMetaDesc: string;
  jumpEvidence: string;
  jumpLiterature: string;
  allClearItem: string;
  healthyToggleShow: (n: number) => string;
  healthyToggleHide: string;
  compactHighRiskPill: (n: number) => string;
  compactCautionPill: (n: number) => string;
  compactClearPill: string;
  compactDetailsShow: string;
  compactDetailsHide: string;
  compactRiskDetailsLabel: string;
}

const COPY: Record<Locale, VisualInsightsCopy> = {
  "zh-TW": {
    stepperAria: "研究工作流階段進度",
    stage1: "1. 文獻蒐集",
    stage1Sub: "檢索蒐集",
    stage2: "2. 篩選納入",
    stage2Sub: "納排篩選",
    stage3: "3. 證據主張",
    stage3Sub: "已確認支持",
    stage4: "4. 文稿交付",
    stage4Sub: "撰寫交付",
    papersUnit: (n: number) => `${n} 篇`,
    fullTextSub: (n: number) => `全文 ${n}`,
    includedRatio: (inc: number, total: number) => `納入 ${inc}/${total}`,
    claimsRatio: (linked: number, total: number) => `已連結 ${linked}/${total}`,
    manuscriptReady: "已就緒",
    manuscriptRegistered: "已登錄文稿",
    manuscriptAuthorityBound: "已綁定權威",
    manuscriptNeedsReview: "權威待檢核",
    manuscriptStaleAfterDelivery: "交付後已有變更",
    manuscriptSections: (n: number) => `${n} 節大綱`,
    manuscriptPending: "待起草",
    chartsAria: "文獻年份與覆蓋率視覺分析",
    yearChartTitle: "出版年份分佈",
    yearChartHint: "點擊年份柱可篩選文獻庫",
    legendFull: "全文",
    legendPartial: "未聲明全文",
    undatedBadge: (n: number) => `未標年份 ${n}`,
    noYearData: "尚無年份資料",
    yearBarAria: (year: string, total: number, full: number) =>
      `${year} 年：共 ${total} 篇（全文 ${full} 篇），點擊篩選`,
    donutTitle: "閱讀範圍與篩選覆蓋",
    donutCenterLabel: "已納入",
    scopeFull: "全文",
    scopeAbstract: "僅摘要",
    scopeMeta: "僅書目",
    scopeUnknown: "未知範圍",
    triageIncluded: "納入",
    triagePending: "待審",
    triageExcluded: "排除",
    noSourcesYet: "尚無文獻可繪製視覺圖表",
    radarTitle: "證據風險與研究盲點雷達",
    radarSub: "檢查來源範圍、連結與書目缺漏。分數不能證明主張成立。",
    robustnessLabel: "紀錄完整度估計",
    statusHealthy: "0 項",
    statusCaution: (n: number) => `${n} 項需留意`,
    statusHighRisk: (n: number) => `${n} 項高風險`,
    qUnlinkedTitle: "無來源支撐主張",
    qUnlinkedDesc: "主張尚未關聯任何文獻來源，缺乏可追溯證據",
    qAbstractTitle: "未連結已聲明全文的來源",
    qAbstractDesc: "連結來源僅有部分內文、書目或範圍未知。引用前請核對原文。",
    qSingleTitle: "單一文獻脆弱主張",
    qSingleDesc: "僅仰賴 1 篇文獻支撐，建議補充交叉證據",
    qUncitedTitle: "已納入卻未引用文獻",
    qUncitedDesc: "已篩選納入但尚未連結至任何證據主張的孤兒文獻",
    qMetaTitle: "核心文獻缺摘要或 DOI",
    qMetaDesc: "已納入文獻缺少摘要或 DOI，影響引用與驗證完整性",
    jumpEvidence: "檢視證據",
    jumpLiterature: "開啟文獻",
    allClearItem: "目前無此類風險項目",
    healthyToggleShow: (n: number) => `+ ${n} 項無風險`,
    healthyToggleHide: "收合無風險",
    compactHighRiskPill: (n: number) => `${n} 高風險`,
    compactCautionPill: (n: number) => `${n} 需留意`,
    compactClearPill: "工作區紀錄未見缺漏",
    compactDetailsShow: "展開詳情",
    compactDetailsHide: "收合",
    compactRiskDetailsLabel: "風險明細",
  },
  "zh-CN": {
    stepperAria: "研究工作流阶段进度",
    stage1: "1. 文献收集",
    stage1Sub: "检索收集",
    stage2: "2. 筛选纳入",
    stage2Sub: "纳排筛选",
    stage3: "3. 证据主张",
    stage3Sub: "已确认支持",
    stage4: "4. 文稿交付",
    stage4Sub: "撰写交付",
    papersUnit: (n: number) => `${n} 篇`,
    fullTextSub: (n: number) => `全文 ${n}`,
    includedRatio: (inc: number, total: number) => `纳入 ${inc}/${total}`,
    claimsRatio: (linked: number, total: number) => `已关联 ${linked}/${total}`,
    manuscriptReady: "已就绪",
    manuscriptRegistered: "已登记文稿",
    manuscriptAuthorityBound: "已绑定权威状态",
    manuscriptNeedsReview: "权威状态待核查",
    manuscriptStaleAfterDelivery: "交付后已有变更",
    manuscriptSections: (n: number) => `${n} 节大纲`,
    manuscriptPending: "待起草",
    chartsAria: "文献年份与覆盖率可视化分析",
    yearChartTitle: "出版年份分布",
    yearChartHint: "点击年份柱可筛选文献库",
    legendFull: "全文",
    legendPartial: "未声明全文",
    undatedBadge: (n: number) => `年份未详 ${n}`,
    noYearData: "暂无年份数据",
    yearBarAria: (year: string, total: number, full: number) =>
      `${year} 年：共 ${total} 篇（全文 ${full} 篇），点击筛选`,
    donutTitle: "阅读范围与筛选覆盖率",
    donutCenterLabel: "已纳入",
    scopeFull: "全文",
    scopeAbstract: "仅摘要",
    scopeMeta: "仅元数据",
    scopeUnknown: "未知范围",
    triageIncluded: "纳入",
    triagePending: "待审",
    triageExcluded: "排除",
    noSourcesYet: "暂无文献可用于绘制可视化图表",
    radarTitle: "证据风险与研究盲点雷达",
    radarSub: "检查来源范围、关联与书目缺漏。分数不能证明论点成立。",
    robustnessLabel: "记录完整度估计",
    statusHealthy: "0 项",
    statusCaution: (n: number) => `${n} 项需留意`,
    statusHighRisk: (n: number) => `${n} 项高风险`,
    qUnlinkedTitle: "无来源支撑论点",
    qUnlinkedDesc: "论点尚未关联任何文献来源，缺乏可追溯证据",
    qAbstractTitle: "未关联已声明全文的来源",
    qAbstractDesc: "关联来源仅有部分正文、元数据或范围未知。引用前请核对原文。",
    qSingleTitle: "单一文献脆弱主张",
    qSingleDesc: "仅依赖 1 篇文献支撑，建议补充交叉证据",
    qUncitedTitle: "已纳入却未引用文献",
    qUncitedDesc: "已筛选纳入但尚未关联到任何证据主张的孤立文献",
    qMetaTitle: "核心文献缺摘要或 DOI",
    qMetaDesc: "已纳入文献缺少摘要或 DOI，影响引用与核验完整性",
    jumpEvidence: "查看证据",
    jumpLiterature: "打开文献",
    allClearItem: "当前无此类风险项目",
    healthyToggleShow: (n: number) => `+ ${n} 项无风险`,
    healthyToggleHide: "收起无风险",
    compactHighRiskPill: (n: number) => `${n} 高风险`,
    compactCautionPill: (n: number) => `${n} 需留意`,
    compactClearPill: "工作区记录未见缺漏",
    compactDetailsShow: "展开详情",
    compactDetailsHide: "收起",
    compactRiskDetailsLabel: "风险明细",
  },
  en: {
    stepperAria: "Research workflow stage progress",
    stage1: "1. Literature",
    stage1Sub: "Collection",
    stage2: "2. Screening",
    stage2Sub: "Inclusion",
    stage3: "3. Evidence",
    stage3Sub: "Supported",
    stage4: "4. Manuscript",
    stage4Sub: "Delivery",
    papersUnit: (n: number) => `${n} papers`,
    fullTextSub: (n: number) => `${n} full-text`,
    includedRatio: (inc: number, total: number) => `${inc}/${total} in`,
    claimsRatio: (linked: number, total: number) => `${linked}/${total} linked`,
    manuscriptReady: "Ready",
    manuscriptRegistered: "Draft registered",
    manuscriptAuthorityBound: "Authority bound",
    manuscriptNeedsReview: "Needs review",
    manuscriptStaleAfterDelivery: "Stale after delivery",
    manuscriptSections: (n: number) => `${n} sections`,
    manuscriptPending: "Pending",
    chartsAria: "Literature publication year and coverage analytics",
    yearChartTitle: "Publication Year Distribution",
    yearChartHint: "Click any year bar to filter Literature",
    legendFull: "Full-text",
    legendPartial: "No full text declared",
    undatedBadge: (n: number) => `${n} undated`,
    noYearData: "No publication years recorded yet",
    yearBarAria: (year: string, total: number, full: number) =>
      `Year ${year}: ${total} papers (${full} full-text). Click to filter`,
    donutTitle: "Coverage & Screening Triage",
    donutCenterLabel: "Included",
    scopeFull: "Full-text",
    scopeAbstract: "Abstract",
    scopeMeta: "Metadata",
    scopeUnknown: "Unknown",
    triageIncluded: "Included",
    triagePending: "Awaiting",
    triageExcluded: "Excluded",
    noSourcesYet: "Add sources to visualize year distribution and scope coverage",
    radarTitle: "Evidence Risk & Blind-Spot Radar",
    radarSub: "Checks source scope, links and missing metadata. The score does not verify claims.",
    robustnessLabel: "Record health estimate",
    statusHealthy: "0 items",
    statusCaution: (n: number) => `${n} caution`,
    statusHighRisk: (n: number) => `${n} high risk`,
    qUnlinkedTitle: "Unsupported Claims",
    qUnlinkedDesc: "Claims with zero linked supporting sources",
    qAbstractTitle: "No linked full text declared",
    qAbstractDesc: "Linked sources have partial text, metadata or unknown scope. Check the original passages before citing.",
    qSingleTitle: "Single-Source Fragility",
    qSingleDesc: "Claims relying on a single source without triangulation",
    qUncitedTitle: "Uncited Included Cohort",
    qUncitedDesc: "Included papers referenced by 0 Evidence claims",
    qMetaTitle: "Core Metadata / DOI Gaps",
    qMetaDesc: "Included papers missing a saved summary/abstract or DOI",
    jumpEvidence: "Inspect Evidence",
    jumpLiterature: "Open Literature",
    allClearItem: "No blind spots detected in this quadrant",
    healthyToggleShow: (n: number) => `+ ${n} clear`,
    healthyToggleHide: "Hide clear",
    compactHighRiskPill: (n: number) => `${n} high risk`,
    compactCautionPill: (n: number) => `${n} caution`,
    compactClearPill: "No workspace record gaps flagged",
    compactDetailsShow: "Details",
    compactDetailsHide: "Hide",
    compactRiskDetailsLabel: "Risk details",
  },
};

export interface ResearchStageStepperProps {
  sources: ResearchRecord[];
  screenings: ResearchRecord[];
  claims: ResearchRecord[];
  outlines?: ResearchRecord[];
  manuscript?: Record<string, unknown> | null;
  artifacts?: Artifact[];
  warnings?: string[];
  actions?: DeliveryAction[];
  tasks?: Task[];
  staleImpact?: StaleImpactSummary | null;
  stageGates?: StageGatesSummary | null;
  progress?: ReturnType<typeof claimEvidenceProgress>;
  currentPage?: Page;
  locale?: Locale;
  onNavigate: (page: Page) => void;
}

const MANUSCRIPT_ROLES = new Set(["main_manuscript", "supplement", "reviewer_response"]);
const STAGE4_ARTIFACT_ROLES = new Set(["main_manuscript", "supplement", "reviewer_response", "figure", "table"]);

export function ResearchStageStepper({
  sources,
  screenings,
  claims,
  outlines = [],
  manuscript = null,
  artifacts,
  warnings = [],
  actions = [],
  tasks = [],
  staleImpact = null,
  stageGates = null,
  progress,
  currentPage,
  locale = "en",
  onNavigate,
}: ResearchStageStepperProps) {
  const c = pickLocale(locale, COPY);
  const activeSources = sources.filter((s) => s.data.archived !== true);
  const screeningMap = resolveScreeningMap(screenings);

  const totalSources = activeSources.length;
  const fullTextCount = activeSources.filter((s) => readingScopeTone(s) === "full").length;
  const readySources = activeSources.filter(
    (s) => readingScopeTone(s) === "full" || hasSavedSummaryOrAbstract(s),
  ).length;

  const screenableSources = activeSources.filter((s) => s.kind === "source");
  const screenableTotal = screenableSources.length || totalSources;
  let includedCount = 0;
  let excludedCount = 0;
  for (const src of screenableSources.length ? screenableSources : activeSources) {
    const dec = effectiveScreeningDecision(src, screeningMap);
    if (dec === "include") includedCount++;
    else if (dec === "exclude") excludedCount++;
  }
  const decidedCount = includedCount + excludedCount;

  const totalClaims = claims.length;
  const { linked, supported, manualSupport } = progress ?? claimEvidenceProgress(claims, sources, staleImpact, stageGates, undefined, screenings);

  const hasBoundState = Boolean(manuscript && Object.keys(manuscript).length > 0);
  const authorityStale = warnings.some((w) =>
    w.startsWith("Manuscript authority needs review:"),
  );
  const manuscriptArtifactStale = Boolean(
    artifacts?.some((a) => STAGE4_ARTIFACT_ROLES.has(a.role) && a.current === false),
  );
  const authorityBound = hasBoundState && !authorityStale;
  const activeManuscriptArtifacts = artifacts
    ? artifacts.filter((a) => MANUSCRIPT_ROLES.has(a.role) && a.current !== false).length
    : Array.isArray(manuscript?.artifacts)
      ? manuscript.artifacts.filter(
          (a) =>
            Boolean(
              a &&
                typeof a === "object" &&
                (a as Record<string, unknown>).status === "ACTIVE",
            ),
        ).length
      : 0;
  const completedActions = actions.filter((a) => a.status === "completed");
  const completedDeliveries = completedActions.length;
  const inProgressDeliveries = actions.filter(
    (a) =>
      a.status === "approved" ||
      a.status === "pending_external_action" ||
      a.status === "awaiting_human",
  ).length;
  const draftTasks = tasks.filter((tk) =>
    ["outline", "draft", "revise"].includes(tk.operation),
  ).length;
  const taskById = new Map(tasks.map((tk) => [tk.id, tk]));
  const isCompletedDeliveryOutdated = (act: DeliveryAction): boolean => {
    const pkt =
      act.packet && typeof act.packet === "object"
        ? (act.packet as Record<string, unknown>)
        : null;
    if (!pkt || !Array.isArray(pkt.tasks) || pkt.tasks.length === 0) {
      return false;
    }
    return pkt.tasks.some((item) => {
      const refId =
        typeof item === "string"
          ? item
          : item && typeof item === "object"
            ? asText((item as Record<string, unknown>).id || (item as Record<string, unknown>).task_id)
            : "";
      if (refId) {
        const current = taskById.get(refId);
        if (current) {
          if (current.freshness?.status === "stale" || current.acceptance_current === false) {
            return true;
          }
          if (
            item &&
            typeof item === "object" &&
            typeof (item as Record<string, unknown>).action_hash === "string" &&
            current.action_hash !== (item as Record<string, unknown>).action_hash
          ) {
            return true;
          }
        }
      }
      if (item && typeof item === "object") {
        const rec = item as Record<string, unknown>;
        const freshness = rec.freshness as { status?: string } | undefined;
        if (freshness?.status === "stale" || rec.acceptance_current === false) {
          return true;
        }
      }
      return false;
    });
  };
  const freshCompletedDeliveries = completedActions.filter((a) => !isCompletedDeliveryOutdated(a));
  const allCompletedDeliveriesOutdated =
    completedActions.length > 0 && freshCompletedDeliveries.length === 0;
  const parseTimestampMs = (value?: string): number | null => {
    if (!value) return null;
    const ms = Date.parse(value);
    return Number.isFinite(ms) ? ms : null;
  };
  const completedWritingTasks = tasks.filter(
    (tk) => ["draft", "revise", "review"].includes(tk.operation) && tk.status === "completed",
  );
  const currentWritingTasks = completedWritingTasks.filter((tk) => tk.freshness?.status !== "stale");
  const latestCurrentWritingMs = currentWritingTasks.reduce<number | null>((acc, tk) => {
    const ms = parseTimestampMs(tk.updated_at);
    return ms !== null && (acc === null || ms > acc) ? ms : acc;
  }, null);
  const latestFreshDeliveryMs = freshCompletedDeliveries.reduce<number | null>((acc, act) => {
    const ms = parseTimestampMs(act.updated_at || act.receipt?.verified_at || act.decided_at || act.created_at);
    return ms !== null && (acc === null || ms > acc) ? ms : acc;
  }, null);
  const supersededBeforeMs =
    latestCurrentWritingMs !== null && latestFreshDeliveryMs !== null
      ? Math.max(latestCurrentWritingMs, latestFreshDeliveryMs)
      : latestCurrentWritingMs ?? latestFreshDeliveryMs;
  const hasUnsupersededStaleWritingTask = completedWritingTasks.some((tk) => {
    if (tk.freshness?.status !== "stale") return false;
    const tkMs = parseTimestampMs(tk.updated_at);
    if (tkMs !== null && supersededBeforeMs !== null) {
      return tkMs > supersededBeforeMs;
    }
    if (freshCompletedDeliveries.length > 0 && tkMs === null) {
      return false;
    }
    if (currentWritingTasks.some((cur) => cur.operation === tk.operation)) {
      return false;
    }
    return true;
  });
  const hasStaleDependency = Boolean(staleImpact?.has_stale);
  const hasClaimGateOrStale =
    Boolean(staleImpact?.stale_claim_ids?.length) ||
    stageGates?.claim_grounding?.status === "block";
  const manuscriptNeedsAttention =
    authorityStale ||
    manuscriptArtifactStale ||
    hasUnsupersededStaleWritingTask ||
    allCompletedDeliveriesOutdated ||
    hasStaleDependency;
  const stage4NeedsAttention = authorityStale || manuscriptNeedsAttention;

  const stage1Led: StageLedState =
    totalSources === 0 ? "active" : readySources > 0 || decidedCount > 0 ? "ok" : "active";
  const stage1Progress =
    totalSources === 0
      ? 0
      : Math.max(18, Math.min(100, Math.round((readySources / totalSources) * 100)));

  const stage2Led: StageLedState =
    screenableTotal === 0
      ? "idle"
      : includedCount > 0 && decidedCount === screenableTotal
        ? "ok"
        : decidedCount > 0 || totalSources > 0
          ? "active"
          : "idle";
  const stage2Progress =
    screenableTotal === 0 ? 0 : Math.min(100, Math.round((decidedCount / screenableTotal) * 100));

  const stage3Led: StageLedState =
    hasClaimGateOrStale
      ? "active"
      : totalClaims > 0 && supported === totalClaims
        ? "ok"
        : totalClaims > 0 || includedCount > 0
          ? "active"
          : "idle";
  const stage3Progress =
    totalClaims === 0 ? 0 : Math.min(100, Math.round((supported / totalClaims) * 100));

  const stage4Led: StageLedState = stage4NeedsAttention
    ? "active"
    : completedDeliveries > 0
      ? "ok"
      : inProgressDeliveries > 0 ||
          activeManuscriptArtifacts > 0 ||
          hasBoundState ||
          outlines.length > 0 ||
          draftTasks > 0 ||
          supported > 0
        ? "active"
        : "idle";
  const stage4Progress = stage4NeedsAttention
    ? activeManuscriptArtifacts > 0
      ? 60
      : 25
    : completedDeliveries > 0
      ? 100
      : inProgressDeliveries > 0
        ? 85
        : activeManuscriptArtifacts > 0 && authorityBound
          ? 80
          : activeManuscriptArtifacts > 0
            ? 65
            : authorityBound
              ? 50
              : outlines.length > 0
                ? 40
                : draftTasks > 0
                  ? 25
                  : 0;
  const stage4Pill = stage4NeedsAttention
    ? completedDeliveries > 0
      ? c.manuscriptStaleAfterDelivery
      : c.manuscriptNeedsReview
    : completedDeliveries > 0
      ? c.manuscriptReady
      : activeManuscriptArtifacts > 0
        ? c.manuscriptRegistered
        : authorityBound
          ? c.manuscriptAuthorityBound
          : outlines.length > 0
            ? c.manuscriptSections(outlines.length)
            : c.manuscriptPending;

  const stages: {
    key: string;
    page: Page;
    title: string;
    sub: string;
    pill: string;
    detail: string;
    led: StageLedState;
    progress: number;
  }[] = [
    {
      key: "literature",
      page: "literature",
      title: c.stage1,
      sub: c.stage1Sub,
      pill: c.papersUnit(totalSources),
      detail: c.fullTextSub(fullTextCount),
      led: stage1Led,
      progress: stage1Progress,
    },
    {
      key: "screening",
      page: "literature",
      title: c.stage2,
      sub: c.stage2Sub,
      pill: c.includedRatio(includedCount, screenableTotal),
      detail: `${stage2Progress}%`,
      led: stage2Led,
      progress: stage2Progress,
    },
    {
      key: "evidence",
      page: "evidence",
      title: c.stage3,
      sub: c.stage3Sub,
      pill: c.claimsRatio(linked, totalClaims),
      detail: `${supported}/${totalClaims}`,
      led: stage3Led,
      progress: stage3Progress,
    },
    {
      key: "manuscript",
      page: "manuscript",
      title: c.stage4,
      sub: c.stage4Sub,
      pill: stage4Pill,
      detail: `${stage4Progress}%`,
      led: stage4Led,
      progress: stage4Progress,
    },
  ];

  return (
    <section className="vr-stage-stepper" role="group" aria-label={c.stepperAria}>
      {stages.map((stage, idx) => {
        const isCurrent = currentPage === stage.page && idx !== 1;
        return (
          <button
            key={stage.key}
            type="button"
            className={`vr-stage-step is-${stage.led}${isCurrent ? " is-current" : ""}`}
            onClick={() => onNavigate(stage.page)}
          >
            <div className="vr-stage-top">
              <span className="vr-stage-title-wrap">
                <span className={`vr-led is-${stage.led}`} aria-hidden="true" />
                <span className="vr-stage-title">{stage.title}</span>
              </span>
              <span className="vr-stage-pill">{stage.pill}</span>
            </div>
            <div className="vr-stage-bar" aria-hidden="true">
              <span
                className={`vr-stage-bar-fill is-${stage.led}`}
                style={{ width: `${stage.progress}%` }}
              />
            </div>
            <div className="vr-stage-meta">
              <span>{stage.sub}</span>
              <span className="vr-stage-pct">{stage.detail}</span>
            </div>
            {stage.key === "evidence" && manualSupport > 0 && (
              <div className="vr-stage-meta">
                <span>{pickLocale(locale, { en: "Reader support", "zh-TW": "人工判讀支持", "zh-CN": "人工判断支持" })}</span>
                <span>{manualSupport}/{totalClaims}</span>
              </div>
            )}
          </button>
        );
      })}
    </section>
  );
}

export interface LiteratureVisualChartsProps {
  sources: ResearchRecord[];
  screenings: ResearchRecord[];
  locale?: Locale;
  selectedYear?: string;
  onSelectYear?: (year: string) => void;
  onSelectScope?: (scope: ScopeTone) => void;
  onNavigateLiterature?: () => void;
}

interface YearBucket {
  year: string;
  total: number;
  full: number;
  partial: number;
}

export function LiteratureVisualCharts({
  sources,
  screenings,
  locale = "en",
  selectedYear,
  onSelectYear,
  onSelectScope,
  onNavigateLiterature,
}: LiteratureVisualChartsProps) {
  const c = pickLocale(locale, COPY);
  const [activeScopeSlice, setActiveScopeSlice] = useState<ScopeTone | null>(
    null,
  );
  const activeSources = sources.filter((s) => s.data.archived !== true);
  const screeningMap = resolveScreeningMap(screenings);

  if (activeSources.length === 0) {
    return (
      <section className="vr-charts-empty" aria-label={c.chartsAria}>
        <p className="vr-empty-note">{c.noSourcesYet}</p>
      </section>
    );
  }

  const byYear = new Map<string, YearBucket>();
  let undatedCount = 0;
  let fullCount = 0;
  let abstractCount = 0;
  let metaCount = 0;
  let unknownCount = 0;
  let includedCount = 0;
  let excludedCount = 0;
  let awaitingCount = 0;

  for (const src of activeSources) {
    const tone = readingScopeTone(src);
    if (tone === "full") fullCount++;
    else if (tone === "abstract") abstractCount++;
    else if (tone === "metadata") metaCount++;
    else unknownCount++;

    const dec = effectiveScreeningDecision(src, screeningMap);
    if (dec === "include") includedCount++;
    else if (dec === "exclude") excludedCount++;
    else awaitingCount++;

    const yr = asText(src.data.year).trim();
    if (/^\d{4}$/.test(yr)) {
      let bucket = byYear.get(yr);
      if (!bucket) {
        bucket = { year: yr, total: 0, full: 0, partial: 0 };
        byYear.set(yr, bucket);
      }
      bucket.total++;
      if (tone === "full") bucket.full++;
      else bucket.partial++;
    } else {
      undatedCount++;
    }
  }

  const sortedYears = [...byYear.values()]
    .sort((a, b) => Number(a.year) - Number(b.year))
    .slice(-10);
  const maxYearCount = Math.max(1, ...sortedYears.map((b) => b.total));

  const total = activeSources.length;
  const radius = 44;
  const circumference = 2 * Math.PI * radius;

  const segments: {
    key: ScopeTone;
    label: string;
    count: number;
    strokeVar: string;
  }[] = [
    { key: "full", label: c.scopeFull, count: fullCount, strokeVar: "var(--scope-full-dot)" },
    {
      key: "abstract",
      label: c.scopeAbstract,
      count: abstractCount,
      strokeVar: "var(--scope-abstract-dot)",
    },
    { key: "metadata", label: c.scopeMeta, count: metaCount, strokeVar: "var(--scope-meta-dot)" },
    ...(unknownCount > 0
      ? [
          {
            key: "unknown" as const,
            label: c.scopeUnknown,
            count: unknownCount,
            strokeVar: "var(--scope-unknown-dot)",
          },
        ]
      : []),
  ];

  let cumulativeLength = 0;
  const arcs = segments.map((seg) => {
    const segLength = total > 0 ? (seg.count / total) * circumference : 0;
    const offset = cumulativeLength;
    cumulativeLength += segLength;
    return { ...seg, segLength, offset };
  });

  return (
    <section className="vr-charts-grid" aria-label={c.chartsAria}>
      <article className="vr-chart-card">
        <header className="vr-chart-header">
          <div>
            <h3 className="vr-chart-title">{c.yearChartTitle}</h3>
            <p className="vr-chart-sub">{c.yearChartHint}</p>
          </div>
          <div className="vr-chart-legend-inline">
            <span className="vr-inline-key">
              <span className="vr-key-dot is-full" aria-hidden="true" />
              {c.legendFull}
            </span>
            <span className="vr-inline-key">
              <span className="vr-key-dot is-partial" aria-hidden="true" />
              {c.legendPartial}
            </span>
            {undatedCount > 0 && (
              <span className="vr-undated-chip">{c.undatedBadge(undatedCount)}</span>
            )}
          </div>
        </header>

        {sortedYears.length > 0 ? (
          <div className="vr-histogram" role="group" aria-label={c.yearChartTitle}>
            {sortedYears.map((bucket) => {
              const fullPct = Math.round((bucket.full / maxYearCount) * 100);
              const partialPct = Math.round((bucket.partial / maxYearCount) * 100);
              const isSelected = selectedYear === bucket.year;
              return (
                <button
                  key={bucket.year}
                  type="button"
                  className={`vr-year-col${isSelected ? " is-selected" : ""}`}
                  aria-pressed={isSelected}
                  aria-label={c.yearBarAria(bucket.year, bucket.total, bucket.full)}
                  onClick={() => onSelectYear?.(bucket.year)}
                >
                  <span className="vr-year-count">{bucket.total}</span>
                  <span className="vr-year-bar-track" aria-hidden="true">
                    {bucket.full > 0 && (
                      <span
                        className="vr-year-seg is-full"
                        style={{ height: `${Math.max(8, fullPct)}%` }}
                      />
                    )}
                    {bucket.partial > 0 && (
                      <span
                        className="vr-year-seg is-partial"
                        style={{ height: `${Math.max(8, partialPct)}%` }}
                      />
                    )}
                  </span>
                  <span className="vr-year-label">{bucket.year}</span>
                </button>
              );
            })}
          </div>
        ) : (
          <p className="vr-empty-note">{c.noYearData}</p>
        )}
      </article>

      <article className="vr-chart-card">
        <header className="vr-chart-header">
          <div>
            <h3 className="vr-chart-title">{c.donutTitle}</h3>
          </div>
          <div className="vr-triage-pills">
            <span className="vr-triage-pill is-ok">
              ✓ {c.triageIncluded} {includedCount}
            </span>
            <span className="vr-triage-pill is-idle">
              · {c.triagePending} {awaitingCount}
            </span>
            {excludedCount > 0 && (
              <span className="vr-triage-pill is-muted">
                ✕ {c.triageExcluded} {excludedCount}
              </span>
            )}
          </div>
        </header>

        <div className="vr-donut-layout">
          <div className="vr-donut-wrap">
            <svg
              className="vr-donut-svg"
              viewBox="0 0 120 120"
              role="img"
              aria-label={`${c.donutTitle}: ${c.donutCenterLabel} ${includedCount}/${total}`}
            >
              <circle
                cx="60"
                cy="60"
                r={radius}
                fill="none"
                stroke="var(--wash)"
                strokeWidth="13"
              />
              {arcs.map((arc) =>
                arc.segLength > 0 ? (
                  <circle
                    key={arc.key}
                    cx="60"
                    cy="60"
                    r={radius}
                    fill="none"
                    stroke={arc.strokeVar}
                    strokeWidth={activeScopeSlice === arc.key ? "15.5" : "13"}
                    strokeDasharray={`${arc.segLength} ${Math.max(0, circumference - arc.segLength)}`}
                    strokeDashoffset={-arc.offset}
                    transform="rotate(-90 60 60)"
                    className="vr-donut-arc"
                  />
                ) : null,
              )}
            </svg>
            <div className="vr-donut-center" aria-hidden="true">
              <span className="vr-donut-center-sub">{c.donutCenterLabel}</span>
              <strong className="vr-donut-center-kpi">
                {includedCount}/{total}
              </strong>
            </div>
          </div>

          <div className="vr-donut-legend" role="group" aria-label={c.donutTitle}>
            {arcs.map((arc) => {
              const pct = total > 0 ? Math.round((arc.count / total) * 100) : 0;
              const isHighlighted = activeScopeSlice === arc.key;
              return (
                <button
                  key={arc.key}
                  type="button"
                  className={`vr-donut-legend-btn scope-${arc.key}${isHighlighted ? " is-active" : ""}`}
                  aria-pressed={isHighlighted}
                  onMouseEnter={() => setActiveScopeSlice(arc.key)}
                  onMouseLeave={() => setActiveScopeSlice(null)}
                  onClick={() => {
                    setActiveScopeSlice((prev) => (prev === arc.key ? null : arc.key));
                    if (onSelectScope) onSelectScope(arc.key);
                    else onNavigateLiterature?.();
                  }}
                >
                  <span className={`vr-scope-dot is-${arc.key}`} aria-hidden="true" />
                  <span className="vr-donut-legend-name">{arc.label}</span>
                  <span className="vr-donut-legend-nums">
                    <strong>{arc.count}</strong>
                    <span>({pct}%)</span>
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      </article>
    </section>
  );
}

export interface EvidenceBlindSpotRadarProps {
  sources: ResearchRecord[];
  screenings: ResearchRecord[];
  claims: ResearchRecord[];
  locale?: Locale;
  compact?: boolean;
  currentPage?: Page;
  hideEvidenceLink?: boolean;
  onNavigate?: (page: Page, focusId?: string) => void;
  onOpenPaper?: (source: ResearchRecord) => void;
}

function classifyQuadrantSeverity(count: number, highRiskOnAny = false): RiskSeverity {
  if (count === 0) return "ok";
  if (highRiskOnAny || count >= 3) return "danger";
  return "warn";
}

function previewText(record: ResearchRecord): string {
  const raw = asText(record.data.title || record.data.text || record.id).trim();
  return raw.length > 52 ? `${raw.slice(0, 50)}…` : raw;
}

export function EvidenceBlindSpotRadar({
  sources,
  screenings,
  claims,
  locale = "en",
  compact = false,
  currentPage,
  hideEvidenceLink = false,
  onNavigate,
  onOpenPaper,
}: EvidenceBlindSpotRadarProps) {
  const c = pickLocale(locale, COPY);
  const [compactExpanded, setCompactExpanded] = useState(false);
  const [showHealthyInCompact, setShowHealthyInCompact] = useState(false);
  const report = computeResearchBlindSpots(sources, screenings, claims);
  const canScore = report.totalClaims > 0;
  const unassessed = pickLocale(locale, {
    en: "No workspace claims to assess",
    "zh-TW": "尚無工作區主張可評估",
    "zh-CN": "暂无工作区论点可评估",
  });
  const suppressEvidenceLink = hideEvidenceLink || currentPage === "evidence";

  const scoreState: RiskSeverity =
    report.robustnessScore >= 80 ? "ok" : report.robustnessScore >= 50 ? "warn" : "danger";

  const statusBadgeText = (severity: RiskSeverity, count: number): string => {
    if (severity === "ok") return c.statusHealthy;
    if (severity === "danger") return c.statusHighRisk(count);
    return c.statusCaution(count);
  };

  const quadrants: {
    key: string;
    title: string;
    desc: string;
    items: ResearchRecord[];
    severity: RiskSeverity;
    actionLabel: string;
    onAction: () => void;
  }[] = [
    ...(report.unlinkedClaims.length > 0
      ? [
          {
            key: "unlinked-claims",
            title: c.qUnlinkedTitle,
            desc: c.qUnlinkedDesc,
            items: report.unlinkedClaims,
            severity: classifyQuadrantSeverity(report.unlinkedClaims.length, true),
            actionLabel: c.jumpEvidence,
            onAction: () => {
              const first = report.unlinkedClaims[0];
              onNavigate?.("evidence", first ? `record-${first.id}` : undefined);
            },
          },
        ]
      : []),
    {
      key: "abstract-only",
      title: c.qAbstractTitle,
      desc: c.qAbstractDesc,
      items: report.abstractOnlyClaims,
      severity: classifyQuadrantSeverity(report.abstractOnlyClaims.length, true),
      actionLabel: c.jumpEvidence,
      onAction: () => {
        const first = report.abstractOnlyClaims[0];
        onNavigate?.("evidence", first ? `record-${first.id}` : undefined);
      },
    },
    {
      key: "single-source",
      title: c.qSingleTitle,
      desc: c.qSingleDesc,
      items: report.singleSourceClaims,
      severity: classifyQuadrantSeverity(report.singleSourceClaims.length),
      actionLabel: c.jumpEvidence,
      onAction: () => {
        const first = report.singleSourceClaims[0];
        onNavigate?.("evidence", first ? `record-${first.id}` : undefined);
      },
    },
    {
      key: "uncited-included",
      title: c.qUncitedTitle,
      desc: c.qUncitedDesc,
      items: report.uncitedIncludedSources,
      severity: classifyQuadrantSeverity(report.uncitedIncludedSources.length),
      actionLabel: c.jumpLiterature,
      onAction: () => {
        const first = report.uncitedIncludedSources[0];
        if (first && onOpenPaper) onOpenPaper(first);
        else onNavigate?.("literature", first ? `record-${first.id}` : undefined);
      },
    },
    {
      key: "metadata-gaps",
      title: c.qMetaTitle,
      desc: c.qMetaDesc,
      items: report.metadataGapSources,
      severity: classifyQuadrantSeverity(report.metadataGapSources.length),
      actionLabel: c.jumpLiterature,
      onAction: () => {
        const first = report.metadataGapSources[0];
        if (first && onOpenPaper) onOpenPaper(first);
        else onNavigate?.("literature", first ? `record-${first.id}` : undefined);
      },
    },
  ];

  const nonZeroQuadrants = quadrants.filter((q) => q.items.length > 0);
  const healthyCount = quadrants.length - nonZeroQuadrants.length;
  const highRiskQuadrantCount = nonZeroQuadrants.filter(
    (q) => q.severity === "danger",
  ).length;
  const cautionQuadrantCount = nonZeroQuadrants.filter(
    (q) => q.severity === "warn",
  ).length;
  const compactGridQuadrants =
    nonZeroQuadrants.length > 0 && !showHealthyInCompact
      ? nonZeroQuadrants
      : quadrants;
  const visibleQuadrants = compact ? compactGridQuadrants : quadrants;
  const showGrid = !compact || compactExpanded;

  return (
    <section
      className={`vr-radar-panel${
        compact
          ? ` is-compact vr-radar-compact${compactExpanded ? " is-expanded" : " is-collapsed"}`
          : ""
      }`}
      aria-label={c.radarTitle}
    >
      <header className="vr-radar-header">
        <div className="vr-radar-heading-text">
          <h3 className="vr-radar-title">{c.radarTitle}</h3>
          {!compact && <p className="vr-radar-sub">{c.radarSub}</p>}
        </div>
        <div className="vr-radar-header-actions">
          {compact ? (
            <>
              <div
                className="vr-radar-summary-pills"
                role="group"
                aria-label={c.compactRiskDetailsLabel}
              >
                {highRiskQuadrantCount > 0 && (
                  <button
                    type="button"
                    className="vr-radar-summary-pill is-danger"
                    aria-expanded={compactExpanded}
                    onClick={() => setCompactExpanded((v) => !v)}
                  >
                    <span className="vr-led is-danger" aria-hidden="true" />
                    <span>{c.compactHighRiskPill(highRiskQuadrantCount)}</span>
                  </button>
                )}
                {highRiskQuadrantCount > 0 && cautionQuadrantCount > 0 && (
                  <span className="vr-radar-summary-sep" aria-hidden="true">
                    ·
                  </span>
                )}
                {cautionQuadrantCount > 0 && (
                  <button
                    type="button"
                    className="vr-radar-summary-pill is-warn"
                    aria-expanded={compactExpanded}
                    onClick={() => setCompactExpanded((v) => !v)}
                  >
                    <span className="vr-led is-warn" aria-hidden="true" />
                    <span>{c.compactCautionPill(cautionQuadrantCount)}</span>
                  </button>
                )}
                {canScore && highRiskQuadrantCount === 0 &&
                  cautionQuadrantCount === 0 &&
                  report.unlinkedClaims.length === 0 && (
                  <button
                    type="button"
                    className="vr-radar-summary-pill is-ok"
                    aria-expanded={compactExpanded}
                    onClick={() => setCompactExpanded((v) => !v)}
                  >
                    <span className="vr-led is-ok" aria-hidden="true" />
                    <span>{c.compactClearPill}</span>
                  </button>
                )}
              </div>
              {!canScore ? <span className="small muted">{unassessed}</span> : <span
                className={`vr-radar-score-pill is-${scoreState}`}
                aria-label={`${c.robustnessLabel} ${report.robustnessScore}%`}
              >
                <span className={`vr-led is-${scoreState}`} aria-hidden="true" />
                <span className="vr-radar-score-label">{c.robustnessLabel}</span>
                <strong className="vr-radar-health-score">
                  {report.robustnessScore}%
                </strong>
              </span>}
              <button
                type="button"
                className="button secondary small vr-radar-compact-toggle"
                aria-expanded={compactExpanded}
                onClick={() => setCompactExpanded((v) => !v)}
              >
                {compactExpanded ? c.compactDetailsHide : c.compactDetailsShow}
              </button>
            </>
          ) : !canScore ? <span className="small muted">{unassessed}</span> : (
            <div className="vr-radar-health">
              <div className="vr-radar-health-top">
                <span className={`vr-led is-${scoreState}`} aria-hidden="true" />
                <span className="vr-radar-health-label">{c.robustnessLabel}</span>
                <strong className="vr-radar-health-score">
                  {report.robustnessScore}%
                </strong>
              </div>
              <div className="vr-radar-health-bar" aria-hidden="true">
                <span
                  className={`vr-radar-health-fill is-${scoreState}`}
                  style={{ width: `${report.robustnessScore}%` }}
                />
              </div>
            </div>
          )}
        </div>
      </header>

      {showGrid && visibleQuadrants.length > 0 && (
        <div
          className="vr-radar-grid"
          role={compact ? "group" : undefined}
          aria-label={compact ? c.compactRiskDetailsLabel : undefined}
        >
          {visibleQuadrants.map((q) => {
            const isSelfEvidenceAction =
              q.key === "unlinked-claims" ||
              q.key === "abstract-only" ||
              q.key === "single-source";
            const showActionBtn =
              Boolean(onNavigate || onOpenPaper) &&
              !(suppressEvidenceLink && isSelfEvidenceAction);
            return (
              <article key={q.key} className={`vr-radar-card is-${q.severity}`}>
                <div className="vr-radar-card-top">
                  <span className="vr-radar-card-title-wrap">
                    <span className={`vr-led is-${q.severity}`} aria-hidden="true" />
                    <h4 className="vr-radar-card-title">{q.title}</h4>
                  </span>
                  <span className={`vr-risk-badge is-${q.severity}`}>
                    {statusBadgeText(q.severity, q.items.length)}
                  </span>
                </div>

                {!compact && <p className="vr-radar-card-desc">{q.desc}</p>}

                {!compact && (
                  <div className="vr-radar-preview">
                    {q.items.length > 0 ? (
                      q.items.slice(0, 2).map((item) => (
                        <span key={item.id} className="vr-radar-item-chip">
                          {previewText(item)}
                        </span>
                      ))
                    ) : (
                      <span className="vr-radar-clear-note">{c.allClearItem}</span>
                    )}
                  </div>
                )}

                {showActionBtn && (
                  <div className="vr-radar-card-footer">
                    <button
                      type="button"
                      className="button secondary small vr-radar-jump-btn"
                      onClick={q.onAction}
                    >
                      {q.actionLabel} <span aria-hidden="true">→</span>
                    </button>
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
      {compact && compactExpanded && healthyCount > 0 && nonZeroQuadrants.length > 0 && (
        <div className="vr-radar-compact-details-bar">
          <button
            type="button"
            className="button text-button small vr-radar-healthy-toggle"
            aria-expanded={showHealthyInCompact}
            onClick={() => setShowHealthyInCompact((v) => !v)}
          >
            {showHealthyInCompact
              ? c.healthyToggleHide
              : c.healthyToggleShow(healthyCount)}
          </button>
        </div>
      )}
    </section>
  );
}
